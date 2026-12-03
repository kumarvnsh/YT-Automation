#!/usr/bin/env python3
"""Operator tick: find production problems in both channels, fix them in code with Claude Code,
test, deploy, watch and auto-revert; run creative split tests (about every 3 days) for Histold.

Safety rules live in src/operator_agent.py. Create D:\\histold\\operator\\PAUSE to stop everything.
Usage: python scripts/operator_tick.py [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))
from src import operator_agent as op  # noqa: E402
from src import bot_findings  # noqa: E402
from src import telegram_control  # noqa: E402
from src import ai_router  # noqa: E402

HOME = Path(os.environ.get('HISTOLD_HOME', r'D:\histold'))
STATE = HOME / 'operator'
DATA_ROOT = HOME / 'YT-Automation'
REPOS = {
    'histold': {'slug': 'kumarvnsh/YT-Automation', 'label': 'Histold (history Shorts)',
                'venv': HOME / 'ci-tests'},  # the test env (pytest + deps); the runtime .venv has no pytest
    'shotsnip': {'slug': 'kumarvnsh/YT-Cliping-Automation', 'label': 'Shotsnip (funny animal and baby Shorts)',
                 'venv': Path(os.environ.get('SHOTSNIP_ROOT', r'D:\YT-Cliping-Automation')) / '.venv'},
}
CLAUDE_TIMEOUT = 45 * 60
TEST_TIMEOUT = 25 * 60


def log(*parts):
    print(datetime.now().strftime('%Y-%m-%d %H:%M:%S'), *parts, flush=True)


def run(cmd, cwd=None, timeout=300, env=None, stdin=None):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                           timeout=timeout, env=env, input=stdin)
        return r.returncode, (r.stdout or '') + (r.stderr or '')
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 124, f'{type(exc).__name__}: {exc}'


def tool_env(repo):
    env = dict(os.environ, PYTHONUTF8='1', GIT_TERMINAL_PROMPT='0')
    for key in ('TMP', 'TEMP'):
        env[key] = str(HOME / 'tmp')
    (HOME / 'tmp').mkdir(parents=True, exist_ok=True)
    scripts = REPOS[repo]['venv'] / 'Scripts'
    env['PATH'] = str(scripts) + os.pathsep + env.get('PATH', '')
    env['VIRTUAL_ENV'] = str(REPOS[repo]['venv'])
    return env


def channel_name(repo):
    return {'histold': 'Histold (history channel)', 'shotsnip': 'Shotsnip (funny animal and baby clips)'}.get(repo, repo)


def plain_problem(issue):
    """The everyday-words description when a bot supplied one, else the technical title."""
    return (issue.get('finding') or {}).get('plain') or issue.get('title', '')


def notify(text, key):
    # telegram_control.notify never raises, so a notification failure cannot stop repairs.
    log('telegram', key, telegram_control.notify_once(text, 'operator:' + key, STATE / 'telegram-notify-state.json'))


# ---------------------------------------------------------------- GitHub

def gh_json(args, timeout=60):
    code, out = run(['gh', *args], timeout=timeout)
    if code != 0:
        raise RuntimeError(out.strip()[-300:])
    return json.loads(out)


def recent_runs(slug, commit=None):
    args = ['run', 'list', '-R', slug, '--limit', '40', '--json',
            'databaseId,workflowName,displayTitle,status,conclusion,url,createdAt,headSha,event']
    if commit:
        args += ['--commit', commit]
    else:
        args += ['--branch', 'master']
    return gh_json(args)


def detect_issues(ledger, now):
    issues, errors = [], []
    for repo, info in REPOS.items():
        try:
            runs = [r for r in recent_runs(info['slug'])
                    if now - op.parse_time(r['createdAt']) < timedelta(days=3)]
            issues += op.failed_workflows(repo, runs)
        except Exception as exc:
            errors.append(f'{repo}: GitHub check failed ({exc})')
    report_path = DATA_ROOT / 'data/private/operations.json'
    try:
        report = json.loads(report_path.read_text(encoding='utf-8'))
        if now - op.parse_time(report['generated']) < timedelta(minutes=30):
            issues += op.persistent_alerts(ledger, report.get('alerts', []), now)
    except (OSError, ValueError, KeyError):
        errors.append('Jarvis operations report unavailable')
    try:
        found = {repo: bot_findings.persistent_failures(HOME / 'bot-workspace', repo, now) for repo in REPOS}
        # Debug and Chill's code lives in the Histold repo, so its problems are fixed there.
        found['histold'] = list(found.get('histold') or []) + [
            {**item, 'key': 'dnc-' + item['key'], 'title': 'Debug and Chill: ' + item['title']}
            for item in bot_findings.persistent_failures(HOME / 'bot-workspace', 'debugandchill', now) or []]
        issues += op.bot_finding_issues(found)
    except Exception as exc:  # findings are an extra signal; never block the other checks
        errors.append(f'Bot Office findings unavailable ({type(exc).__name__})')
    return issues, errors


def evidence_for(issue):
    if issue['kind'] == 'workflow':
        slug = REPOS[issue['repo']]['slug']
        _, out = run(['gh', 'run', 'view', str(issue['run_id']), '-R', slug, '--log-failed'], timeout=120)
        return f"Workflow: {issue['workflow']}\nRun: {issue.get('url')}\nCommit: {issue.get('sha')}\n\nFailed step logs:\n{out[-12000:]}"
    if issue['kind'] == 'bot_finding':
        f = issue['finding']
        runtime = ''
        if issue.get('repo') == 'shotsnip':
            from src.clipper_diagnostics import snapshot
            runtime = '\nCurrent clipping-computer evidence:\n' + snapshot(REPOS['shotsnip']['venv'].parent)
        return ("Lead from the Bot Office Operations monitor, an AI-written report over the dashboard snapshot. "
                "It is unverified: confirm it against this repository and real logs before changing anything, "
                "and report no_code_fix if it is not a code problem.\n"
                f"Finding: {f['title']}\nWhat the report cited: {f.get('evidence', '')}\n"
                f"Seen in {f.get('streak')} consecutive reports since {f.get('first_seen')}." + runtime)
    tail = ''
    try:
        tail = (HOME / 'operations.log').read_text(encoding='utf-8', errors='replace')[-4000:]
    except OSError:
        pass
    return f"Local health alert (from the Jarvis operations check):\n{json.dumps(issue['alert'], indent=1)}\n\noperations.log tail:\n{tail}"


# ---------------------------------------------------------------- clone, Claude, test, deploy

def clone(repo):
    path = STATE / 'repos' / repo
    slug = REPOS[repo]['slug']
    if not (path / '.git').exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        code, out = run(['git', 'clone', f'https://github.com/{slug}.git', str(path)], timeout=600)
        if code:
            raise RuntimeError('clone failed: ' + out[-300:])
        run(['git', 'config', 'credential.helper', 'manager'], cwd=path)
    for cmd in (['git', 'fetch', 'origin', 'master'], ['git', 'checkout', '-f', 'master'],
                ['git', 'reset', '--hard', 'origin/master'], ['git', 'clean', '-fd']):
        code, out = run(cmd, cwd=path, timeout=300)
        if code:
            raise RuntimeError(' '.join(cmd) + ' failed: ' + out[-300:])
    return path


def claude_exe():
    native = Path(os.environ.get('APPDATA', '')) / 'npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe'
    return str(native) if native.exists() else (shutil.which('claude') or 'claude')


def ask_claude(prompt, path, repo):
    cmd = [claude_exe(), '-p', '--output-format', 'json', '--permission-mode', 'acceptEdits',
           '--no-session-persistence',
           '--allowedTools', 'Read', 'Edit', 'Write', 'Glob', 'Grep', 'Bash(python -m pytest:*)',
           'Bash(git diff:*)', 'Bash(git status:*)', 'Bash(git log:*)', 'Bash(git show:*)',
           '--disallowedTools', 'Bash(git push:*)', 'Bash(git commit:*)', 'Bash(git reset:*)', 'WebFetch', 'WebSearch']
    try:
        proc = subprocess.run(cmd, cwd=path, capture_output=True, text=True, encoding='utf-8', errors='replace',
                              timeout=CLAUDE_TIMEOUT, env=tool_env(repo), input=prompt)
        code, out, err = proc.returncode, proc.stdout or '', proc.stderr or ''
    except (OSError, subprocess.TimeoutExpired) as exc:
        code, out, err = 124, '', f'{type(exc).__name__}: {exc}'
    runs = STATE / 'runs'
    runs.mkdir(parents=True, exist_ok=True)
    (runs / (datetime.now().strftime('%Y%m%d-%H%M%S') + f'-{repo}.json')).write_text(out + '\n' + err, encoding='utf-8')
    out = out or err
    try:
        payload = json.loads(out[out.index('{'):out.rindex('}') + 1])
        return op.parse_verdict(payload.get('result', '')), payload.get('total_cost_usd')
    except ValueError:
        return {'status': 'no_code_fix', 'root_cause': f'Claude Code did not run (exit {code}): {out.strip()[-200:]}',
                'summary': '', 'owner_action': 'Check that Claude Code is signed in on this PC.'}, None


CODE_SUFFIXES = ('.py', '.ps1', '.js', '.ts', '.tsx', '.html', '.css', '.yaml', '.yml', '.toml', '.md')
MAX_FILE_CHARS = 60000
MAX_CONTEXT_CHARS = 140000


def repo_files(path):
    code, out = run(['git', 'ls-files'], cwd=path)
    return [f for f in out.splitlines() if f.endswith(CODE_SUFFIXES) and not f.startswith(('data/', 'assets/', 'work/'))]


def pick_files(prompt, files):
    """Local Qwen names the files the fix needs (Neon High if Qwen is out). Returns known paths only."""
    ask = ('A code fix is needed. ISSUE:\n' + prompt[:6000] + '\n\nREPOSITORY FILES:\n' + '\n'.join(files[:1500])
           + '\n\nReply with ONLY a JSON list of up to 8 repository paths a careful engineer must read to fix it, '
           'most important first.')
    for engine in (ai_router.qwen, ai_router.neon):
        try:
            reply = engine(ask)
            chosen = json.loads(reply[reply.index('['):reply.rindex(']') + 1])
            known = [f for f in chosen if isinstance(f, str) and f in files][:8]
            if known:
                return known
        except (ai_router.Unavailable, ValueError):
            continue
    return []


def patch_prompt(prompt, path, chosen, error=''):
    parts, used = [], 0
    for name in chosen:
        try:
            text = (path / name).read_text(encoding='utf-8', errors='replace')[:MAX_FILE_CHARS]
        except OSError:
            continue
        if used + len(text) > MAX_CONTEXT_CHARS:
            break
        used += len(text)
        parts.append(f'=== FILE {name} ===\n{text}')
    retry = ('\n\nYOUR PREVIOUS PATCH DID NOT APPLY (git apply said: ' + error[:600] + '). Produce a corrected patch '
             'against the files exactly as shown.') if error else ''
    return (prompt + '\n\nYou cannot run tools or tests. Work only from the files below. If the fix needs code changes, '
            'return them as ONE unified diff (git format, paths like a/src/x.py and b/src/x.py, with correct @@ hunk '
            'headers and enough context lines) inside a ```diff fenced block. Then end with the verdict JSON line the '
            'instructions ask for. If no code change can fix it, return no diff and status no_code_fix.\n\n'
            + '\n\n'.join(parts) + retry)


def apply_patch(path, reply):
    """Apply the diff from a model reply in the Operator's own clone. Returns an error text, or '' when applied."""
    import re as _re
    found = _re.search(r'```(?:diff|patch)?\s*\n(.*?)```', reply, _re.S)
    diff = found.group(1) if found else ''
    if 'diff --git' not in diff and '--- a/' not in diff:
        return 'no diff in the reply'
    patch = STATE / 'runs' / 'neon.patch'
    patch.parent.mkdir(parents=True, exist_ok=True)
    patch.write_text(diff if diff.endswith('\n') else diff + '\n', encoding='utf-8')
    code, out = run(['git', 'apply', '--whitespace=fix', '--recount', str(patch)], cwd=path)
    return '' if code == 0 else (out.strip()[-600:] or 'git apply failed')


def ask_neon(prompt, path, repo):
    """Owner (4 Dec 2026): fixes are worked out by local Qwen (which files matter) and Antigravity Gemini Neon High
    (the patch), with no tools; the patch is applied here, then the usual diff checks, tests and auto-revert decide."""
    chosen = pick_files(prompt, repo_files(path))
    if not chosen:
        raise ai_router.Unavailable('no files chosen (Qwen and Neon High could not name them)')
    error = ''
    for attempt in range(2):
        reply = ai_router.neon(patch_prompt(prompt, path, chosen, error), timeout=1200)
        runs = STATE / 'runs'
        (runs / (datetime.now().strftime('%Y%m%d-%H%M%S') + f'-{repo}-neon.txt')).write_text(reply, encoding='utf-8')
        verdict = op.parse_verdict(reply)
        if verdict['status'] != 'fixed':
            return verdict
        error = apply_patch(path, reply)
        if not error:
            return verdict
        run(['git', 'checkout', '--', '.'], cwd=path)
    return {**verdict, 'status': 'no_code_fix', 'root_cause': verdict['root_cause'] + ' (the Neon High patch did not apply: '
            + error[:200] + ')'}


def ask_fixer(prompt, path, repo):
    """Qwen and Neon High first; Claude Code only when both are unavailable."""
    try:
        return ask_neon(prompt, path, repo), None
    except ai_router.Unavailable as exc:
        log('Qwen/Neon High unavailable for this fix (' + str(exc)[:160] + '); using Claude Code')
        return ask_claude(prompt, path, repo)


def run_tests(path, repo):
    """(usable, failing test ids, output tail). Exit 0/1 means the suite ran; anything else
    (collection error, crash, timeout) is unusable and blocks a deploy."""
    python = str(REPOS[repo]['venv'] / 'Scripts' / 'python.exe')  # Windows ignores env PATH when resolving
    code, out = run([python, '-m', 'pytest', '-q', '-rfE', '-p', 'no:cacheprovider'], cwd=path,
                    timeout=TEST_TIMEOUT, env=tool_env(repo))
    ran = re.search(r'\d+ (passed|failed)', out) is not None
    return code in (0, 1) and ran, op.failed_tests(out), out[-1500:]


def tests_ok(path, repo, baseline):
    usable, failed, tail = run_tests(path, repo)
    new = op.new_failures(baseline, failed)
    if not usable or new:
        return False, ('new failures: ' + ', '.join(sorted(new)) + '\n' if new else '') + tail
    return True, tail


def deploy(path, repo, message, baseline):
    """Commit and push to master; on a race, rebase once and retest."""
    run(['git', 'add', '-A'], cwd=path)
    code, out = run(['git', 'commit', '-m', message], cwd=path)
    if code:
        return None, 'commit failed: ' + out[-200:]
    for attempt in range(2):
        code, out = run(['git', 'push', 'origin', 'HEAD:master'], cwd=path, timeout=180, env=tool_env(repo))
        if code == 0:
            _, sha = run(['git', 'rev-parse', 'HEAD'], cwd=path)
            return sha.strip(), None
        if attempt == 0:
            code, rebase = run(['git', 'pull', '--rebase', 'origin', 'master'], cwd=path, timeout=180, env=tool_env(repo))
            if code:
                run(['git', 'rebase', '--abort'], cwd=path)
                return None, 'master moved and the change no longer applies cleanly'
            ok, tail = tests_ok(path, repo, baseline)
            if not ok:
                return None, 'tests failed after rebasing onto the new master:\n' + tail
    return None, 'push failed: ' + out[-300:]


def attempt_change(repo, prompt, allowed, dry_run):
    """Shared path for fixes and content experiments. Returns a ledger-ready dict."""
    if dry_run:
        return {'status': 'dry_run'}
    path = clone(repo)
    usable, baseline, tail = run_tests(path, repo)
    if not usable:
        return {'status': 'no_code_fix', 'root_cause': 'The test suite cannot run on this PC, so nothing can be verified.',
                'summary': '', 'owner_action': 'Check the test environment: ' + tail[-200:]}
    if baseline:
        prompt += '\n\nTests already failing before your change (ignore these):\n' + '\n'.join(sorted(baseline))
    verdict, cost = ask_fixer(prompt, path, repo)
    result = {**verdict, 'cost_usd': cost}
    run(['git', 'add', '-A'], cwd=path)
    _, diff = run(['git', 'diff', '--cached'], cwd=path)
    if verdict['status'] != 'fixed' or not diff.strip():
        return {**result, 'status': 'no_code_fix'}
    problems = op.check_diff(diff, allowed)
    if problems:
        return {**result, 'status': 'rejected', 'problems': problems}
    ok, tail = tests_ok(path, repo, baseline)
    if not ok:
        return {**result, 'status': 'tests_failed', 'tests': tail}
    files = op.changed_files(diff)
    message = (f"operator: {verdict['summary'] or 'automatic fix'}\n\nRoot cause / hypothesis: {verdict['root_cause']}\n"
               f"Files: {', '.join(files)}\nTests: passed locally before deploy. Auto-reverts if the problem returns.\n\n"
               "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>")
    sha, error = deploy(path, repo, message, baseline)
    if not sha:
        return {**result, 'status': 'deploy_failed', 'error': error}
    return {**result, 'status': 'deployed', 'commit': sha, 'files': files, 'deployed_at': op.now_utc().isoformat()}


def revert(entry, reason):
    repo = entry['repo']
    path = clone(repo)
    code, out = run(['git', 'revert', '--no-edit', entry['commit']], cwd=path)
    if code:
        run(['git', 'revert', '--abort'], cwd=path)
        return False, 'revert conflicts with newer changes: ' + out[-200:]
    run(['git', 'commit', '--amend', '-m',
         f"operator: revert {entry['commit'][:8]} ({reason})\n\n{entry.get('summary', '')}\n\n"
         "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"], cwd=path)
    code, out = run(['git', 'push', 'origin', 'HEAD:master'], cwd=path, timeout=180, env=tool_env(repo))
    return code == 0, out[-200:]


# ---------------------------------------------------------------- watch deployed changes

def watch_fixes(ledger, issues, now, dry_run):
    for entry in ledger.entries:
        if entry.get('kind') != 'fix_attempt' or entry.get('status') != 'deployed':
            continue
        try:
            ci = recent_runs(REPOS[entry['repo']]['slug'], entry['commit'])
        except Exception:
            continue
        reason = op.fix_regressed(entry, issues, ci, now)
        if reason and not dry_run:
            ok, detail = revert(entry, reason)
            entry['status'] = 'reverted' if ok else 'revert_failed'
            entry['revert_reason'] = reason if ok else detail
            notify(f"↩️ Sir, my earlier fix on {channel_name(entry['repo'])} did not work, so I undid it "
                   f"({reason}). I will try a different fix." if ok else
                   f"⚠️ Sir, my earlier fix on {channel_name(entry['repo'])} did not work and I could not undo it "
                   f"by myself ({detail}). Please have someone look at it.", 'revert:' + entry['commit'][:12])
        elif not reason and now - op.parse_time(entry['deployed_at']) > op.FIX_WATCH:
            entry['status'] = 'verified'


def creative_scores(test, now):
    """Return YouTube like rates for each creative arm and counts of its assignments."""
    from src.strategy import peaks, rows
    index = json.loads((DATA_ROOT / 'data/published_index.json').read_text(encoding='utf-8'))
    best = peaks(DATA_ROOT, (now - timedelta(days=40)).strftime('%Y-%m-%d'))
    window = [e for e in index if (e.get('creative_test') or {}).get('id') == test['id']]
    variant = rows([e for e in window if e['creative_test'].get('arm') == 'variant'], best, now)
    control = rows([e for e in window if e['creative_test'].get('arm') == 'control'], best, now)
    maturing = sum(1 for e in window if now - op.parse_time(e['published_at']) < timedelta(hours=48))
    return ([v['yt_like_rate'] for v in variant if v['yt_like_rate'] is not None],
            [v['yt_like_rate'] for v in control if v['yt_like_rate'] is not None], len(window), maturing)


def propose_instruction(guidance, strategy):
    """One new style instruction from Antigravity Neon High; Claude (no tools) only if Neon High is out.
    Returns (instruction, hypothesis) or None."""
    try:
        text = ai_router.neon(op.creative_prompt(strategy, guidance), timeout=600)
        for line in reversed(text.strip().splitlines()):
            line = line.strip().strip('`')
            if line.startswith('{') and line.endswith('}'):
                reply = json.loads(line)
                return str(reply.get('instruction', '')).strip(), str(reply.get('hypothesis', '')).strip()
        log('creative proposal from Neon High had no JSON line')
        return None
    except ai_router.Unavailable as exc:
        log('Neon High unavailable for the creative proposal (' + str(exc)[:120] + '); using Claude')
    except ValueError:
        log('creative proposal from Neon High was not valid JSON')
        return None
    cmd = [claude_exe(), '-p', '--output-format', 'json', '--no-session-persistence',
           '--disallowedTools', 'Bash', 'Edit', 'Write', 'Read', 'Glob', 'Grep', 'WebFetch', 'WebSearch']
    code, out = run(cmd, cwd=STATE, timeout=600, env=tool_env('histold'), stdin=op.creative_prompt(strategy, guidance))
    try:
        text = json.loads(out[out.index('{'):out.rindex('}') + 1]).get('result', '')
        for line in reversed(text.strip().splitlines()):
            line = line.strip().strip('`')
            if line.startswith('{') and line.endswith('}'):
                reply = json.loads(line)
                return str(reply.get('instruction', '')).strip(), str(reply.get('hypothesis', '')).strip()
    except ValueError:
        pass
    log('creative proposal unusable (exit', code, ')', out.strip()[-200:])
    return None


def push_data(path, message):
    """Commit and push a data-only change (no code), rebasing once if CI committed meanwhile."""
    run(['git', 'add', '-A'], cwd=path)
    code, out = run(['git', 'commit', '-m', message], cwd=path)
    if code:
        return False, out[-200:]
    for attempt in range(2):
        code, out = run(['git', 'push', 'origin', 'HEAD:master'], cwd=path, timeout=180, env=tool_env('histold'))
        if code == 0:
            return True, ''
        if attempt == 0 and run(['git', 'pull', '--rebase', 'origin', 'master'], cwd=path, timeout=180,
                                env=tool_env('histold'))[0]:
            run(['git', 'rebase', '--abort'], cwd=path)
            return False, 'rebase failed'
    return False, out[-200:]


def run_creative(ledger, now, dry_run):
    """Conclude finished creative tests, then start the next one when the current window is full."""
    from src import creative
    peek = creative.load(DATA_ROOT)
    index = json.loads((DATA_ROOT / 'data/published_index.json').read_text(encoding='utf-8'))
    latest = max((e.get('editorial_slot') or 0 for e in index), default=0)
    if not peek['measuring'] and not creative.window_full(peek, latest):
        return None
    path = DATA_ROOT if dry_run else clone('histold')
    guidance = creative.load(path)
    original = json.loads(json.dumps(guidance))
    notes, did = [], None

    if guidance['active'] and creative.window_full(guidance, latest):
        guidance['measuring'].append(guidance['active'])
        guidance['active'] = None
    for test in list(guidance['measuring']):
        try:
            variant, control, assigned, maturing = creative_scores(test, now)
        except Exception as exc:
            log('creative evaluation failed', exc)
            continue
        decision, lift = creative.judge(variant, control)
        age = now - op.parse_time(test['started'])
        if maturing or (decision == 'wait' and age < timedelta(days=12)):
            continue
        if decision == 'wait':
            decision = 'drop'  # too few comparable videos after 12 days: inconclusive, do not adopt
        stats = {'lift': lift, 'n_variant': len(variant), 'n_control': len(control), 'assigned': assigned}
        guidance = creative.conclude(guidance, test['id'], decision, stats, now)
        if not dry_run:
            did = ledger.add(kind='creative_test', status=decision, test=test['id'], summary=test['instruction'], **stats)
        notes.append(f"Sir, creative test result on Histold: '{test['instruction']}' "
                     + (f"improved mean like rate by {lift * 100:+.1f} percentage points and is now a permanent rule."
                        if decision == 'promote' else
                        f"missed the like-rate threshold ({f'{lift * 100:+.1f} percentage points' if lift is not None else 'too few videos'})."))

    if guidance['active'] is None:
        if manual_ab_test_running():
            log('creative test not started: the owner A/B test in config.yaml is still collecting posts')
        elif dry_run:
            log('would propose a new creative test starting at slot', latest + 3)
        else:
            try:
                strategy = json.loads((DATA_ROOT / 'data/strategy.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                strategy = {}
            proposal = propose_instruction(guidance, strategy) if strategy.get('videos_scored', 0) >= 20 else None
            problems = creative.validate_instruction(proposal[0], guidance) if proposal else ['no proposal']
            if problems:
                ledger.add(kind='creative_test', status='proposal_rejected', problems=problems,
                           summary=proposal[0] if proposal else '')
            else:
                guidance = creative.start_test(guidance, proposal[0], proposal[1], latest + 3, now)
                did = ledger.add(kind='creative_test', status='started', test=guidance['active']['id'],
                                 summary=proposal[0], hypothesis=proposal[1])
                notes.append(f"Sir, new creative test on Histold: '{proposal[0]}'. Half of the next "
                             f"{creative.POSTS} Shorts get it and half are the control; the winner becomes a permanent rule.")

    if dry_run:
        log('creative dry run:', notes or 'no conclusions', json.dumps({k: guidance[k] for k in ('active', 'measuring')}, default=str)[:300])
        return None
    if guidance != original:
        (path / creative.PATH).parent.mkdir(parents=True, exist_ok=True)
        (path / creative.PATH).write_text(json.dumps(guidance, indent=2), encoding='utf-8')
        ok, detail = push_data(path, 'operator: update creative split tests\n\n'
                               'Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>')
        if not ok:
            log('creative push failed', detail)
            return ledger.add(kind='creative_test', status='push_failed', error=detail)
        for i, note in enumerate(notes):
            notify(note, 'creative:' + now.strftime('%Y%m%d%H%M') + str(i))
    return did


def manual_ab_test_running():
    """True while config.yaml's ab_test window is open: prompt edits would contaminate it."""
    try:
        from src.config import load_config
        test = load_config(DATA_ROOT / 'config.yaml').get('ab_test') or {}
        if not test.get('enabled') or not isinstance(test.get('start_slot'), int):
            return False
        index = json.loads((DATA_ROOT / 'data/published_index.json').read_text(encoding='utf-8'))
        latest = max((e.get('editorial_slot') or 0 for e in index), default=0)
        return latest < test['start_slot'] + test.get('posts', 48)
    except Exception:
        return True  # unsure -> do not experiment


# ---------------------------------------------------------------- main

def tick(dry_run=False):
    now = op.now_utc()
    if (STATE / 'PAUSE').exists():
        log('paused by owner (PAUSE file present)')
        return {'status': 'paused'}
    ledger = op.Ledger(STATE / 'ledger.json')
    issues, errors = detect_issues(ledger, now)
    for error in errors:
        log(error)
    log(f'{len(issues)} open issue(s):', '; '.join(f"{i['repo']}: {i['title']}" for i in issues) or 'none')
    watch_fixes(ledger, issues, now, dry_run)

    issue, escalate = op.choose_issue(ledger, issues, now)
    for item in escalate:
        last = ledger.recent(now - op.ISSUE_COOLDOWN, kind='fix_attempt', issue=item['id'])[-1:]
        hint = (last[0].get('owner_action') or last[0].get('root_cause') or '') if last else ''
        notify(f"❌ Sir, I tried {op.MAX_ATTEMPTS_PER_ISSUE} times but could not fix this on {channel_name(item['repo'])}:\n"
               f"{plain_problem(item)}\n\n" + (f"What you can do: {hint}" if hint else 'It needs a person to look at it.'),
               'escalate:' + item['id'])
        if not dry_run:
            ledger.add(kind='escalation', issue=item['id'], repo=item['repo'], title=item['title'])

    did = None
    if issue:
        log('working on', issue['repo'], issue['title'], '(dry run)' if dry_run else '')
        evidence = evidence_for(issue)
        outcome = attempt_change(issue['repo'], op.fix_prompt(REPOS[issue['repo']]['label'], issue, evidence),
                                 None, dry_run)
        if not dry_run:
            did = ledger.add(kind='fix_attempt', issue=issue['id'], repo=issue['repo'], title=issue['title'], **outcome)
            if outcome['status'] == 'deployed':
                notify(f"✅ Fixed, sir, on {channel_name(issue['repo'])}.\n\nThe problem: {plain_problem(issue)}\n\n"
                       f"What I changed: {outcome['summary']}\n\nIt passed all checks. If the problem comes back, "
                       "I will undo the change by myself.", 'fix:' + outcome['commit'][:12])
            elif outcome.get('owner_action'):
                notify(f"⚠️ Review needed ({channel_name(issue['repo'])}):\n{plain_problem(issue)}\n\n"
                       f"No software fix was applied. Suggested next check: {outcome['owner_action']}",
                       'owner:' + issue['id'] + now.strftime('%Y%m%d'))
    if not issue:  # repairs come first; creative tests run on quiet ticks
        try:
            did = run_creative(ledger, now, dry_run) or did
        except Exception as exc:
            log('creative step failed', type(exc).__name__, exc)

    if not dry_run:
        ledger.save()
    status = {'checked': now.isoformat(), 'dry_run': dry_run, 'issues': issues, 'errors': errors,
              'action': did, 'recent': ledger.entries[-15:]}
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / ('status-dry-run.json' if dry_run else 'status.json')).write_text(
        json.dumps(status, indent=2, default=str), encoding='utf-8')
    log('action:', (did or {}).get('status', 'none'), (did or {}).get('summary', ''))
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', help='detect and plan only; no Claude, no pushes')
    args = parser.parse_args()
    STATE.mkdir(parents=True, exist_ok=True)
    lock_path = STATE / 'operator.lock'
    with lock_path.open('a+b') as lock:
        try:
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except (ImportError, OSError):
            if sys.platform == 'win32':
                log('another operator tick is running')
                return 0
        tick(args.dry_run)
    return 0


if __name__ == '__main__':
    sys.exit(main())
