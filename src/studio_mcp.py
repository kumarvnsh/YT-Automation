"""Read-only Studio HQ data for Claude Code and Codex, served as a local MCP server over stdio.

The dashboard assistant already pastes a trimmed DATA block into every prompt. This server lets the model pull
more detail when a question needs it (Shotsnip's pipeline, Debug and Chill's queue, a log tail, login health)
instead of guessing from the trimmed block.

Safety, enforced here rather than trusted to the model:

* every tool only reads local files; nothing writes, posts, calls a platform API or runs a command;
* logs come from a fixed allow list of names, never from a path the model supplies;
* token files are only checked for existence and age; their contents are never opened;
* every reply passes through redact(), which masks anything shaped like a token, key or password.

Run it with the dashboard's own Python (no extra packages):
    python -m src.studio_mcp --data-root D:\\histold\\YT-Automation --home D:\\histold
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER_NAME = 'studio'
VERSION = '1.0.0'
PROTOCOLS = ('2025-06-18', '2025-03-26', '2024-11-05')
MAX_REPLY = 60_000
MAX_LOG_LINES = 200

SECRET_PATTERNS = [
    re.compile(r'EAA[A-Za-z0-9]{20,}'),                               # Meta access tokens
    re.compile(r'ya29\.[\w-]{20,}'),                                   # Google access tokens
    re.compile(r'1//[\w-]{20,}'),                                      # Google refresh tokens
    re.compile(r'\b(?:sk|pk|rk)-[A-Za-z0-9_-]{20,}'),                   # OpenAI / Anthropic style keys
    re.compile(r'\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}'),
    re.compile(r'\b\d{6,12}:[A-Za-z0-9_-]{30,}'),                      # Telegram bot tokens
    re.compile(r'AIza[0-9A-Za-z_-]{30,}'),                             # Google API keys
    re.compile(r'(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{12,}'),
    re.compile(r'(?i)((?:access_token|refresh_token|client_secret|api_key|apikey|password|passwd|secret|token)'
               r'["\']?\s*[:=]\s*["\']?)[^\s"\'&,}]{6,}'),
]


def redact(text: str) -> str:
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(lambda m: (m.group(1) if m.lastindex else '') + '[redacted]', text)
    return text


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return default


def pick(data, keys):
    return {k: data.get(k) for k in keys} if isinstance(data, dict) else {}


def age_hours(path: Path) -> float | None:
    try:
        return round((time.time() - path.stat().st_mtime) / 3600, 1)
    except OSError:
        return None


def tail(path: Path, lines: int) -> list[str]:
    """Last lines of a log without loading a multi-megabyte file."""
    try:
        with path.open('rb') as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 256 * 1024))
            text = f.read().decode('utf-8', errors='replace')
    except OSError:
        return []
    return text.splitlines()[-lines:]


@dataclass
class Paths:
    data_root: Path      # Histold clone with the exports, e.g. D:\histold\YT-Automation
    home: Path           # D:\histold (logs, control files, operator state)
    shotsnip: Path       # D:\YT-Cliping-Automation
    dnc_posts: Path      # Debug and Chill drafts folder

    @classmethod
    def from_env(cls, data_root=None, home=None, shotsnip=None, dnc_posts=None) -> 'Paths':
        home = Path(home or os.environ.get('HISTOLD_HOME', r'D:\histold'))
        return cls(data_root=Path(data_root or os.environ.get('STUDIO_DATA_ROOT') or home / 'YT-Automation'),
                   home=home,
                   shotsnip=Path(shotsnip or os.environ.get('SHOTSNIP_ROOT', r'D:\YT-Cliping-Automation')),
                   dnc_posts=Path(dnc_posts or os.environ.get('DNC_POSTS', r'D:\StudioHQ\private\drafts\debugandchill')))

    def logs(self) -> dict[str, tuple[Path, str]]:
        return {
            'dashboard_errors': (self.home / 'dashboard-server.err', 'Dashboard server errors (check first when the dashboard or ops monitor fails)'),
            'dashboard': (self.home / 'dashboard-server.log', 'Dashboard server output'),
            'strategist': (self.home / 'strategist.log', 'Histold laptop runner: renders, publishes, exports'),
            'operations': (self.home / 'operations.log', 'Hourly Operations monitor'),
            'operator': (self.home / 'operator' / 'operator.log', 'Operator self-repair ticks'),
            'debugandchill': (self.home / 'control' / 'debugandchill.log', 'Debug and Chill producer (local IST times)'),
            'shotsnip_scheduler': (self.shotsnip / 'work' / 'dashboard' / 'scheduler.log', 'Shotsnip scheduled clip ticks (look for invalid_grant first)'),
            'shotsnip_worker': (self.shotsnip / 'work' / 'dashboard' / 'worker.log', 'Shotsnip manual clip worker'),
        }


# ---------- tools ----------

def histold_status(paths: Paths, limit: int = 12) -> dict:
    """Histold: data freshness, runner health, ops alerts, growth trial and the newest videos with their numbers."""
    for p in (str(ROOT), str(ROOT / 'scripts')):
        if p not in sys.path:
            sys.path.insert(0, p)
    import build_dashboard  # noqa: E402 - file reads only, no network
    d = build_dashboard.collect(datetime.now(timezone.utc), paths.home / 'strategist.log', paths.data_root)
    keep = ('at', 'title', 'format', 'series', 'region', 'length', 'fb', 'fb_likes', 'fb_watch_seconds',
            'ig', 'ig_likes', 'ig_skip', 'yt', 'yt_likes', 'yt_pct', 'score')
    return {'channel': 'histold', 'built': d.get('built'),
            'note': 'Views are lifetime totals per upload. None means the platform did not return the metric, not zero.',
            'freshness': d.get('freshness'), 'health': d.get('health'), 'operations': d.get('operations'),
            'posts_per_day': d.get('posts_per_day'), 'hours_utc': d.get('hours'),
            'growth_trial': d.get('growth_trial'), 'metric_gaps': d.get('gaps'),
            'videos': [pick(v, keep) for v in (d.get('videos') or [])[:max(1, min(int(limit), 60))]]}


def shotsnip_status(paths: Paths, limit: int = 12) -> dict:
    """Shotsnip: pipeline phase, recent uploads and their FB/IG cross-posts, and platform analytics."""
    root = paths.shotsnip
    work = root / 'work' / 'dashboard'
    state = read_json(root / 'work' / 'scheduler' / 'state.json', {}) or {}
    yt = read_json(work / 'analytics.json', {}) or {}
    fb = read_json(work / 'facebook-analytics.json', {}) or {}
    ig = read_json(work / 'instagram-analytics.json', {}) or {}
    n = max(1, min(int(limit), 40))
    return {'channel': 'shotsnip',
            'pipeline': pick(state, ('phase', 'note', 'last_upload_at', 'last_cycle_at')),
            'scheduler_config': read_json(root / 'scheduler.json', {}),
            'uploads': [pick(u, ('status', 'video_id', 'title', 'rejection_reason', 'started_at', 'finished_at',
                                 'facebook', 'instagram')) for u in (state.get('uploads') or [])[-n:]],
            'youtube': {'checked_at': yt.get('checked_at'), 'videos': (yt.get('videos') or [])[:n]},
            'facebook': pick(fb, ('status', 'checked_at', 'followers', 'page_likes', 'video_views', 'window_views',
                                  'reel_plays_total', 'measured_videos', 'coverage', 'errors')),
            'instagram': pick(ig, ('status', 'username', 'checked_at', 'followers', 'posts', 'insights_status',
                                   'totals', 'coverage', 'errors')),
            'instagram_health': read_json(work / 'instagram-health.json', {}),
            'growth_experiment': read_json(work / 'growth-experiment.json', {})}


def debugandchill_status(paths: Paths, limit: int = 15) -> dict:
    """Debug and Chill: posting schedule, latest posts with platform proof and stats, account totals, log tail."""
    queue = read_json(paths.dnc_posts / 'queue.json', []) or []
    stats = read_json(paths.dnc_posts / 'analytics.json', {}) or {}
    per_post = stats.get('posts') if isinstance(stats.get('posts'), dict) else {}
    n = max(1, min(int(limit), 40))
    posts = []
    for r in (queue if isinstance(queue, list) else [])[-n:]:
        if not isinstance(r, dict):
            continue
        posts.append({**pick(r, ('id', 'pillar', 'format', 'status', 'for_slot', 'headline', 'created', 'posted_at',
                                 'error', 'instagram_story_error', 'facebook_story_error')),
                      'on_facebook': bool(r.get('facebook_id')), 'on_instagram': bool(r.get('instagram_id')),
                      'stories': {'facebook': bool(r.get('facebook_story_id')), 'instagram': bool(r.get('instagram_story_id'))}
                      if r.get('format') == 'reel' else None,
                      'stats': per_post.get(r.get('id'))})
    return {'channel': 'debugandchill', 'note': 'Times are UTC except the log tail, which is IST.',
            'accounts': pick(stats, ('at', 'facebook', 'instagram', 'errors')),
            'schedule': read_json(paths.dnc_posts / 'schedule.json', {}),
            'posts': posts, 'log_tail': tail(paths.home / 'control' / 'debugandchill.log', 30)}


def login_status(paths: Paths) -> dict:
    """Which logins exist and how old they are. Token contents are never read."""
    def file(path: Path) -> dict:
        return {'present': path.exists(), 'age_hours': age_hours(path)}
    shot_auth = read_json(paths.shotsnip / 'work' / 'dashboard' / 'youtube-auth.json', {}) or {}
    upload_identity = read_json(paths.shotsnip / 'work' / 'dashboard' / 'upload-identity.json', {}) or {}
    return {
        'histold_youtube_token': file(paths.data_root / 'secrets' / 'token.json'),
        'histold_earnings_token': file(paths.data_root / 'secrets' / 'earnings-token.json'),
        'shotsnip_youtube_token': file(paths.shotsnip / 'token.json'),
        'shotsnip_last_auth_alert': pick(shot_auth, ('status', 'error', 'at', 'alerted_at', 'last_error')),
        'shotsnip_upload_identity': pick(upload_identity, ('status', 'checked_at', 'channel_title')),
        'shotsnip_facebook_status': (read_json(paths.shotsnip / 'work' / 'dashboard' / 'facebook-analytics.json', {}) or {}).get('status'),
        'shotsnip_instagram_status': (read_json(paths.shotsnip / 'work' / 'dashboard' / 'instagram-health.json', {}) or {}).get('status'),
        'note': 'The Meta tokens live in Windows secret storage and are not visible here; a failing FB/IG sync '
                'status is the signal. Shotsnip YouTube re-login: run get_token.py on the laptop.',
    }


def list_logs(paths: Paths) -> dict:
    return {name: {'about': about, 'present': path.exists(), 'age_hours': age_hours(path)}
            for name, (path, about) in paths.logs().items()}


def read_log(paths: Paths, name: str, lines: int = 80, contains: str | None = None) -> dict:
    logs = paths.logs()
    if name not in logs:
        raise ValueError(f'Unknown log {name!r}. Use one of: {", ".join(logs)}')
    path, about = logs[name]
    n = max(1, min(int(lines), MAX_LOG_LINES))
    rows = tail(path, MAX_LOG_LINES * 5 if contains else n)
    if contains:
        rows = [r for r in rows if contains.lower() in r.lower()][-n:]
    return {'log': name, 'about': about, 'present': path.exists(), 'age_hours': age_hours(path), 'lines': rows}


def overview(paths: Paths) -> dict:
    """One call that answers "is everything OK?" across all three brands."""
    out: dict = {'checked_at': datetime.now(timezone.utc).isoformat()}
    for key, fn in (('histold', lambda: histold_status(paths, 3)), ('shotsnip', lambda: shotsnip_status(paths, 3)),
                    ('debugandchill', lambda: debugandchill_status(paths, 3))):
        try:
            data = fn()
        except Exception as exc:  # noqa: BLE001 - one brand's broken file must not hide the others
            out[key] = {'error': f'{type(exc).__name__}: {exc}'[:300]}
            continue
        if key == 'histold':
            out[key] = pick(data, ('freshness', 'health', 'operations', 'videos'))
        elif key == 'shotsnip':
            out[key] = {'pipeline': data['pipeline'], 'last_uploads': data['uploads'],
                        'facebook_status': data['facebook'].get('status'), 'instagram_status': data['instagram'].get('status')}
        else:
            out[key] = {'accounts': data['accounts'], 'last_posts': data['posts']}
    out['logins'] = login_status(paths)
    out['logs'] = list_logs(paths)
    return out


LIMIT = {'type': 'integer', 'minimum': 1, 'maximum': 60, 'description': 'How many recent items to return'}
TOOLS = [
    {'name': 'overview', 'title': 'Studio overview',
     'description': 'Start here. Health of Histold, Shotsnip and Debug and Chill in one call: data freshness, '
                    'pipeline state, latest posts, login status and which logs exist.',
     'inputSchema': {'type': 'object', 'properties': {}}, 'run': lambda p, a: overview(p)},
    {'name': 'histold_status', 'title': 'Histold status',
     'description': 'Histold history channel: export freshness, runner health, ops alerts, growth trial and the '
                    'newest videos with YouTube, Facebook and Instagram numbers.',
     'inputSchema': {'type': 'object', 'properties': {'limit': LIMIT}}, 'run': lambda p, a: histold_status(p, a.get('limit', 12))},
    {'name': 'shotsnip_status', 'title': 'Shotsnip status',
     'description': 'Shotsnip clipper channel: scheduler phase, recent uploads with their FB/IG cross-posts and rejections, '
                    'and YouTube, Facebook and Instagram analytics.',
     'inputSchema': {'type': 'object', 'properties': {'limit': LIMIT}}, 'run': lambda p, a: shotsnip_status(p, a.get('limit', 12))},
    {'name': 'debugandchill_status', 'title': 'Debug and Chill status',
     'description': 'Debug and Chill tech page: posting schedule, latest posts with Facebook/Instagram/Story proof '
                    'and stats, account totals and the producer log tail.',
     'inputSchema': {'type': 'object', 'properties': {'limit': LIMIT}}, 'run': lambda p, a: debugandchill_status(p, a.get('limit', 15))},
    {'name': 'login_status', 'title': 'Login status',
     'description': 'Whether the YouTube logins exist and how old they are, plus the last Shotsnip auth alert. '
                    'Never returns token contents.',
     'inputSchema': {'type': 'object', 'properties': {}}, 'run': lambda p, a: login_status(p)},
    {'name': 'read_log', 'title': 'Read a log',
     'description': 'Tail of one known log, optionally filtered to lines containing some text. Names: dashboard_errors, '
                    'dashboard, strategist, operations, operator, debugandchill, shotsnip_scheduler, shotsnip_worker.',
     'inputSchema': {'type': 'object', 'required': ['name'], 'properties': {
         'name': {'type': 'string', 'enum': ['dashboard_errors', 'dashboard', 'strategist', 'operations', 'operator',
                                             'debugandchill', 'shotsnip_scheduler', 'shotsnip_worker']},
         'lines': {'type': 'integer', 'minimum': 1, 'maximum': MAX_LOG_LINES},
         'contains': {'type': 'string', 'maxLength': 80, 'description': 'Only lines containing this text (case-insensitive)'}}},
     'run': lambda p, a: read_log(p, a.get('name', ''), a.get('lines', 80), a.get('contains'))},
]
for _tool in TOOLS:
    _tool['annotations'] = {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False}


# ---------- MCP over stdio (newline-delimited JSON-RPC 2.0) ----------

def _result(msg_id, result):
    return {'jsonrpc': '2.0', 'id': msg_id, 'result': result}


def _error(msg_id, code, message):
    return {'jsonrpc': '2.0', 'id': msg_id, 'error': {'code': code, 'message': message}}


def handle(message: dict, paths: Paths) -> dict | None:
    """One JSON-RPC message in, one reply out (None for notifications)."""
    if not isinstance(message, dict):
        return _error(None, -32600, 'Invalid request')
    method, msg_id = message.get('method'), message.get('id')
    if msg_id is None:
        return None  # notifications/initialized, notifications/cancelled, ...
    params = message.get('params') or {}
    if method == 'initialize':
        asked = params.get('protocolVersion')
        return _result(msg_id, {'protocolVersion': asked if asked in PROTOCOLS else PROTOCOLS[0],
                                'capabilities': {'tools': {'listChanged': False}},
                                'serverInfo': {'name': SERVER_NAME, 'title': 'Studio HQ (read-only)', 'version': VERSION},
                                'instructions': 'Read-only live data for Histold, Shotsnip and Debug and Chill. '
                                                'Call overview first, then a channel tool or read_log for detail.'})
    if method == 'ping':
        return _result(msg_id, {})
    if method == 'tools/list':
        return _result(msg_id, {'tools': [{k: v for k, v in t.items() if k != 'run'} for t in TOOLS]})
    if method == 'tools/call':
        tool = next((t for t in TOOLS if t['name'] == params.get('name')), None)
        if tool is None:
            return _error(msg_id, -32602, f'Unknown tool: {params.get("name")}')
        args = params.get('arguments') or {}
        try:
            text = json.dumps(tool['run'](paths, args if isinstance(args, dict) else {}), default=str, ensure_ascii=False)
            is_error = False
        except Exception as exc:  # noqa: BLE001 - report to the model, keep serving
            text, is_error = f'{type(exc).__name__}: {exc}'[:500], True
        text = redact(text)
        if len(text) > MAX_REPLY:
            text = text[:MAX_REPLY] + ' ...[cut: ask for a smaller limit]'
        return _result(msg_id, {'content': [{'type': 'text', 'text': text}], 'isError': is_error})
    return _error(msg_id, -32601, f'Method not found: {method}')


def serve(paths: Paths, stdin=None, stdout=None) -> None:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            reply = _error(None, -32700, 'Parse error')
        else:
            reply = handle(message, paths)
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + '\n')
            stdout.flush()


# ---------- how the dashboard launches it ----------

def launch_spec(python: str, data_root: Path, home: Path) -> dict:
    """Command line Claude Code and Codex use to start this server."""
    return {'command': python, 'args': ['-m', 'src.studio_mcp', '--data-root', str(data_root), '--home', str(home)],
            'cwd': str(ROOT), 'env': {'PYTHONUTF8': '1', 'PYTHONPATH': str(ROOT)}}


def claude_config(spec: dict) -> dict:
    return {'mcpServers': {SERVER_NAME: {'type': 'stdio', 'command': spec['command'], 'args': spec['args'], 'env': spec['env']}}}


def codex_overrides(spec: dict) -> list[str]:
    """`-c key=value` pairs; values are TOML, and JSON strings/arrays are valid TOML here."""
    base = f'mcp_servers.{SERVER_NAME}'
    pairs = [(f'{base}.command', json.dumps(spec['command'])), (f'{base}.args', json.dumps(spec['args'])),
             (f'{base}.cwd', json.dumps(spec['cwd'])),
             (f'{base}.env', '{' + ', '.join(f'{k} = {json.dumps(v)}' for k, v in spec['env'].items()) + '}'),
             (f'{base}.startup_timeout_sec', '20'), (f'{base}.tool_timeout_sec', '60'),
             (f'{base}.default_tools_approval_mode', '"approve"')]
    out: list[str] = []
    for key, value in pairs:
        out += ['-c', f'{key}={value}']
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--data-root', type=Path, help=r'Histold data clone (default D:\histold\YT-Automation)')
    ap.add_argument('--home', type=Path, help=r'Histold home with logs (default D:\histold)')
    ap.add_argument('--shotsnip-root', type=Path, help=r'Shotsnip checkout (default D:\YT-Cliping-Automation)')
    ap.add_argument('--dnc-posts', type=Path, help='Debug and Chill drafts folder')
    ap.add_argument('--check', action='store_true', help='Print the overview once and exit (manual test on the laptop)')
    args = ap.parse_args(argv)
    paths = Paths.from_env(args.data_root, args.home, args.shotsnip_root, args.dnc_posts)
    if args.check:
        print(redact(json.dumps(overview(paths), indent=2, default=str, ensure_ascii=False)))
        return 0
    serve(paths)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
