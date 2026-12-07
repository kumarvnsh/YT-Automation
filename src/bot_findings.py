"""Structured findings from Bot Office reports, shared with the rest of the system.

Bots end each report with one ``FINDINGS_JSON:`` line. Only that line is machine-read;
the prose stays advisory. Everything here treats model output as untrusted data:
fields are validated, sanitized and capped, and each consumer re-checks what it uses.

Consumers:
- Telegram: a new active failure from an Operations monitor report alerts the owner.
- Operator agent: an active failure seen in two consecutive Operations reports becomes
  an issue lead (src/operator_agent.py guardrails still apply).
- Strategist and growth agent: suspect metrics are masked only when the numbers
  themselves confirm the anomaly (see ``mask_suspect_metrics``).
"""
from __future__ import annotations

from src import bot_decisions

import copy
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

MARKER = 'FINDINGS_JSON:'
FILE = 'findings.json'
CHANNELS = ('histold', 'shotsnip', 'debugandchill')
PLATFORMS = ('fb', 'ig', 'yt')
MAX_FAILURES = 5
MAX_SUSPECTS = 40
SUSPECT_TTL = timedelta(days=14)
# A problem settled as "not a problem" (by a data check or by the owner) stays out of the
# Problems list for this long, unless the data check later finds a real fault.
SETTLED_TTL = timedelta(days=14)
# A flagged platform metric is masked only if it is near zero while another platform
# shows real reach for the same video; otherwise the bot's suspicion is ignored.
SUSPECT_MAX_VIEWS = 10
OTHER_MIN_VIEWS = 50

PROMPT = (
    '\nAfter the report, add exactly one final line that starts with ' + MARKER + ' followed by compact JSON: '
    '{"active_failures":[{"key":"short-kebab-id","title":"one line","plain":"one short sentence in everyday words for a '
    'non-technical owner: what is going wrong and what it affects (no error names, file names or jargon)",'
    '"evidence":"what in the snapshot shows it"}],'
    '"suspect_metrics":[{"video_id":"the yt_id from the evidence","platform":"fb|ig|yt","reason":"one line"}]}. '
    'active_failures lists only problems the evidence shows are still happening now, not historical errors; '
    'use the same key for the same problem across reports. suspect_metrics lists per-video platform numbers '
    'that look like a pipeline or export fault rather than real audience response. Use [] when there are none.'
)


def _clean(value, limit: int) -> str:
    text = re.sub(r'[\x00-\x1f\x7f]+', ' ', str(value or ''))
    return ' '.join(text.split())[:limit]


def parse(text: str) -> tuple[str, dict | None]:
    """Split a report into (readable text, validated findings or None)."""
    lines = (text or '').rstrip().splitlines()
    for i in range(len(lines) - 1, -1, -1):
        line = lines[i].strip().strip('`').strip()
        if not line.startswith(MARKER):
            continue
        # Keep text after the marker too (the worker appends the provider line).
        body = '\n'.join(lines[:i] + lines[i + 1:]).rstrip()
        try:
            raw = json.loads(line[len(MARKER):].strip())
        except ValueError:
            return body, None
        return body, validate(raw)
    return text, None


def validate(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    failures, seen = [], set()
    for item in raw.get('active_failures') or []:
        if not isinstance(item, dict):
            continue
        key = re.sub(r'[^a-z0-9]+', '-', str(item.get('key') or item.get('title') or '').lower()).strip('-')[:60]
        title = _clean(item.get('title'), 120)
        if key and title and key not in seen:
            seen.add(key)
            failures.append({'key': key, 'title': title, 'plain': _clean(item.get('plain'), 200) or title,
                             'evidence': _clean(item.get('evidence'), 400)})
    suspects, pairs = [], set()
    for item in raw.get('suspect_metrics') or []:
        if not isinstance(item, dict):
            continue
        video, platform = str(item.get('video_id') or ''), str(item.get('platform') or '').lower()
        if re.fullmatch(r'[A-Za-z0-9_-]{6,20}', video) and platform in PLATFORMS and (video, platform) not in pairs:
            pairs.add((video, platform))
            suspects.append({'video_id': video, 'platform': platform, 'reason': _clean(item.get('reason'), 200)})
    return {'active_failures': failures[:MAX_FAILURES], 'suspect_metrics': suspects[:MAX_SUSPECTS],
            'decisions':bot_decisions.validate(raw.get('decisions'))}


def load(directory) -> dict:
    try:
        data = json.loads((Path(directory) / FILE).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(directory, data: dict) -> None:
    path = Path(directory) / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + str(os.getpid()) + '.tmp')
    temp.write_text(json.dumps(data, indent=2), encoding='utf-8')
    os.replace(temp, path)


def record(directory, channel: str, bot: str, task: str, findings: dict, now: datetime | None = None) -> list[dict]:
    """Store a report's findings. Returns active failures that are new in this report."""
    if channel not in CHANNELS:
        raise ValueError('Unknown channel')
    now = now or datetime.now(timezone.utc)
    stamp = now.isoformat()
    data = load(directory)
    state = data.setdefault('channels', {}).setdefault(channel, {})
    new = []
    if bot == 'operations':
        # The Operations monitor owns active failures: absent from its latest report means resolved.
        previous = state.get('active_failures') or {}
        current = {}
        quiet = settled_keys(state, now)
        for item in findings['active_failures']:
            if item['key'] in quiet:
                state['settled'][item['key']]['repeats'] = int(state['settled'][item['key']].get('repeats') or 0) + 1
                continue
            old = previous.get(item['key'])
            current[item['key']] = {**item, 'first_seen': old['first_seen'] if old else stamp, 'last_seen': stamp,
                                    'streak': old['streak'] + 1 if old else 1, 'task': task}
            if old and old.get('owner_approved'):
                current[item['key']]['owner_approved'] = old['owner_approved']
            if not old:
                new.append(current[item['key']])
        state['active_failures'] = current
        state['operations_report_at'] = stamp
    suspects = {(s['video_id'], s['platform']): s for s in state.get('suspect_metrics') or []
                if now - datetime.fromisoformat(s['reported']) < SUSPECT_TTL}
    for item in findings['suspect_metrics']:
        suspects[(item['video_id'], item['platform'])] = {**item, 'reported': stamp, 'bot': bot}
    state['suspect_metrics'] = sorted(suspects.values(), key=lambda s: s['reported'], reverse=True)[:MAX_SUSPECTS * 3]
    data['updated'] = stamp
    _save(directory, data)
    return new


def settled_keys(state: dict, now: datetime) -> set[str]:
    out = set()
    for key, item in list((state.get('settled') or {}).items()):
        try:
            if now - datetime.fromisoformat(item['at']) < SETTLED_TTL:
                out.add(key)
                continue
        except (KeyError, TypeError, ValueError):
            pass
        state['settled'].pop(key, None)
    return out


def settle(directory, channel: str, key: str, reason: str, by: str, title: str = '', now: datetime | None = None) -> None:
    """Close a problem as not a problem: it leaves the Problems list and repeat reports are ignored."""
    if channel not in CHANNELS:
        raise ValueError('Unknown channel')
    now = now or datetime.now(timezone.utc)
    data = load(directory)
    state = data.setdefault('channels', {}).setdefault(channel, {})
    old = (state.get('active_failures') or {}).pop(key, None) or {}
    state.setdefault('settled', {})[key] = {'at': now.isoformat(), 'by': by, 'reason': _clean(reason, 300),
                                            'title': _clean(title or old.get('title') or key, 120), 'repeats': 0}
    _save(directory, data)


def settled(directory, channel: str, now: datetime | None = None) -> list[dict]:
    state = (load(directory).get('channels') or {}).get(channel) or {}
    keys = settled_keys(state, now or datetime.now(timezone.utc))
    return [{'key': key, **state['settled'][key]} for key in sorted(keys)]


def issue_id(channel: str, key: str) -> str:
    """The Operator's issue id for a finding (same as operator_agent.fingerprint(channel, 'bot', key))."""
    return hashlib.sha1('|'.join((channel, 'bot', key)).encode()).hexdigest()[:12]


FIX_LABELS = {
    'recovery_pending': 'Repair applied. Waiting for the next scheduled upload to confirm recovery',
    'deployed': 'Fixed. Keeping an eye on it to make sure it stays fixed',
    'verified': 'Fixed, and it has stayed fixed',
    'reverted': 'The fix did not work, so it was undone. Trying again',
    'revert_failed': 'The fix did not work and could not be undone. You have been alerted',
    'no_code_fix': 'No software fix was applied; the cause still needs verification',
    'rejected': 'The first fix was not safe enough. Trying again',
    'tests_failed': 'The first fix did not pass checks. Trying again',
    'deploy_failed': 'The fix could not be put live. Trying again',
}


def fix_status(operator_dir, channel: str, item: dict) -> dict:
    """What the Operator has done about one active failure, from its ledger."""
    try:
        entries = json.loads((Path(operator_dir) / 'ledger.json').read_text(encoding='utf-8')).get('entries') or []
    except (OSError, ValueError, AttributeError):
        entries = []
    mine = [e for e in entries if isinstance(e, dict) and e.get('issue') == issue_id(channel, item['key'])]
    if any(e.get('kind') == 'escalation' for e in mine[-3:]):
        return {'state': 'escalated', 'label': 'Could not be fixed automatically after several tries. It needs you'}
    attempt = next((e for e in reversed(mine) if e.get('kind') in ('fix_attempt', 'recovery_update')), None)
    if attempt:
        state = attempt.get('status') or 'unknown'
        detail = attempt.get('owner_action') if state == 'no_code_fix' else attempt.get('summary')
        return {'state': state, 'label': FIX_LABELS.get(state, 'Fix attempt: ' + state),
                'detail': _clean(detail, 300), 'at': attempt.get('deployed_at') or attempt.get('at')}
    if _owner_approved(item, datetime.now(timezone.utc)):
        return {'state': 'queued', 'label': 'You asked for a fix. It is next in line'}
    if int(item.get('streak') or 0) >= 2:
        return {'state': 'queued', 'label': 'Confirmed. A fix is next in line'}
    return {'state': 'confirming', 'label': 'Spotted once. Checking again within the hour before fixing'}


def problems(directory, operator_dir, channel: str) -> list[dict]:
    """Open active failures with the Operator's progress, for Bot Office and bot prompts."""
    state = (load(directory).get('channels') or {}).get(channel) or {}
    return [{**item, 'fix': fix_status(operator_dir, channel, item)} for item in (state.get('active_failures') or {}).values()]


def known_keys(directory, channel: str, operator_dir=None, now: datetime | None = None) -> str:
    """Prompt suffix listing open failure keys and repair progress, so the bot keeps keys
    stable and can say whether a deployed fix actually worked."""
    items = [p['key'] + ' (' + p.get('title', '')[:80] + '; Operator: ' + p['fix']['label'] +
             (': ' + p['fix']['detail'][:160] if p['fix'].get('detail') else '') + ')'
             for p in problems(directory, operator_dir or Path(directory).parent / 'operator', channel)]
    text = (' Currently open failure keys, reuse them if the same problem is still active, and drop them if the '
            'evidence shows it is resolved (say so in the report): ' + '; '.join(items) + '.') if items else ''
    quiet = [s['key'] + ' (' + s['title'][:80] + ': ' + s['reason'][:160] + ')' for s in settled(directory, channel, now)]
    if quiet:
        text += (' Settled as not a problem; do not report these again unless the evidence shows a genuinely new fault: '
                 + '; '.join(quiet) + '.')
    return text


OWNER_APPROVAL_TTL = timedelta(hours=24)


def _owner_approved(item: dict, now: datetime) -> bool:
    try:
        return now - datetime.fromisoformat(item['owner_approved']) <= OWNER_APPROVAL_TTL
    except (KeyError, TypeError, ValueError):
        return False


def approve(directory, channel: str, key: str, now: datetime | None = None) -> dict:
    """The owner asked for this failure to be fixed now (from Telegram): skip the wait for a
    second confirming report. Only an open failure can be approved."""
    now = now or datetime.now(timezone.utc)
    data = load(directory)
    item = ((data.get('channels') or {}).get(channel) or {}).get('active_failures', {}).get(key)
    if not item:
        raise ValueError('That problem is no longer open')
    item['owner_approved'] = now.isoformat()
    _save(directory, data)
    return item


def persistent_failures(directory, channel: str, now: datetime | None = None,
                        min_streak: int = 2, max_age: timedelta = timedelta(hours=3)) -> list[dict]:
    """Active failures confirmed by consecutive Operations reports (or approved by the owner),
    from a recent report."""
    now = now or datetime.now(timezone.utc)
    state = (load(directory).get('channels') or {}).get(channel) or {}
    out = []
    for item in (state.get('active_failures') or {}).values():
        try:
            fresh = now - datetime.fromisoformat(item['last_seen']) <= max_age
        except (KeyError, TypeError, ValueError):
            continue
        if fresh and (int(item.get('streak') or 0) >= min_streak or _owner_approved(item, now)):
            out.append(item)
    return out


def mask_suspect_metrics(directory, channel: str, index: list[dict], best: dict,
                         now: datetime | None = None) -> tuple[dict, list[dict]]:
    """Copy of ``best`` with bot-flagged metrics removed where the data confirms the anomaly.

    A masked metric becomes missing (unavailable), never zero, so scoring falls back to the
    video's other platforms.
    """
    now = now or datetime.now(timezone.utc)
    state = (load(directory).get('channels') or {}).get(channel) or {}
    entries = {e.get('video_id'): e for e in index if e.get('video_id')}
    ids = {'yt': 'video_id', 'ig': 'instagram_id', 'fb': 'facebook_id'}
    out, masked = copy.deepcopy(best), []
    for item in state.get('suspect_metrics') or []:
        try:
            if now - datetime.fromisoformat(item['reported']) >= SUSPECT_TTL:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        entry, platform = entries.get(item.get('video_id')), item.get('platform')
        if not entry or platform not in PLATFORMS:
            continue
        key = str(entry.get(ids[platform]))
        views = (out.get(platform, {}).get(key) or {}).get('views')
        others = [(out.get(p, {}).get(str(entry.get(ids[p]))) or {}).get('views') for p in PLATFORMS if p != platform]
        if views is None or views > SUSPECT_MAX_VIEWS or max([o for o in others if o is not None], default=0) < OTHER_MIN_VIEWS:
            continue
        out[platform].pop(key, None)
        masked.append({'video_id': item['video_id'], 'platform': platform, 'views': views, 'reason': item.get('reason', '')})
    return out, masked
