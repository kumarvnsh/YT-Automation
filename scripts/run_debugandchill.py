#!/usr/bin/env python3
"""Make, post and check Debug and Chill tech posts on this laptop (see src/debugandchill.py).

  --check                       can the Histold poster publish to and read the Debug and Chill Page and Instagram?
  --make [--pillar P --format F] make one post now (repo, news, dyk, tip, meme / image, carousel, reel)
  --prepare                     make the post for the next empty slot, ahead of time
  --scheduled --slot HOUR       publish the post for this slot
  --post ID                     post an approved post (again, for a partly posted one)
  --retry-post ID               remake a failed or waiting post, keeping its checked research
  --sync                        refresh followers and post stats for Studio HQ
  --schedule                    rewrite the upcoming schedule Studio HQ shows (after a Controls change)

Started by scripts/dispatch.py, the Telegram buttons and Studio HQ. On the laptop run it with
.\\.venv\\Scripts\\python.exe or the histold-local runtime, never plain python.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

HOME = Path(os.environ.get('HISTOLD_HOME', r'D:\histold'))
LOCK = HOME / 'control' / 'debugandchill.lock'
LOG = HOME / 'control' / 'debugandchill.log'


def log(*parts, kind: str = 'info'):
    line = datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S %z ') + ' '.join(str(p) for p in parts)  # explicit offset: +0530 is IST, slots are UTC
    print(line, flush=True)
    try:  # the same line shows in Studio HQ's Live tab
        from src import debugandchill
        debugandchill.event(' '.join(str(p) for p in parts), kind)
    except Exception:  # noqa: BLE001
        pass
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open('a', encoding='utf-8') as handle:
            handle.write(line + '\n')
    except OSError:
        pass


def environment(cfg) -> None:
    """The same tools and sign-ins the Histold runner uses (Meta token, GitHub hosting, plans)."""
    try:
        from run_local_publish import tool_env
        env, _ = tool_env(cfg)
        os.environ.update({k: v for k, v in env.items() if isinstance(v, str)})
    except Exception as exc:  # noqa: BLE001 - --check still says what is missing
        log('tool environment not loaded:', type(exc).__name__, exc)


ALERTS = HOME / 'control' / 'debugandchill-alerts.json'
ALERT_HOURS = 6


def failure_alert_id(exc: BaseException, at: float | None = None) -> str:
    """One id per kind of failure per 6 hour window: the message up to its first quote or colon, so reworded
    headlines and changing counts don't count as new failures."""
    import re
    kind = re.split(r"[\':]", str(exc), maxsplit=1)[0].strip()[:80]
    window = int((at if at is not None else time.time()) // (ALERT_HOURS * 3600))
    return f'make-failed:{type(exc).__name__}:{kind}:{window}'


def retry_button(post_id: str) -> list:
    return [('dnc_retry', {'id': post_id}, '🔁 Retry')]


def notify_draft(entry: dict) -> None:
    from src import debugandchill as dnc, telegram_control
    buttons = [('dnc_post', {'id': entry['id'], 'choice': 'approve'}, '✅ Post it'),
               ('dnc_post', {'id': entry['id'], 'choice': 'skip'}, '⏭ Skip')]
    caption = dnc.telegram_caption(entry)
    files = [Path(f) for f in entry['files']]
    if entry['format'] == 'reel':
        status = telegram_control.notify_videos([(files[0], caption)], 'Post this Debug and Chill reel?', buttons)
    elif entry['format'] == 'carousel' and len(files) > 1:
        status = telegram_control.notify_photo(files[0], caption + f'\n\n{len(files)} slides, the cover is shown. All slides are in Studio HQ.', buttons, html=True)
    else:
        status = telegram_control.notify_photo(files[0], caption, buttons, html=True)
    log('approval request', entry['id'], status)


def make(cfg, slot: str = '', pillar: str = '', fmt: str = '', resume: str | None = None, quiet: bool = False) -> int:
    from src import debugandchill as dnc, plan_ai, telegram_control
    try:
        entry = dnc.make_post(cfg, slot, pillar, fmt, resume=resume)
    except plan_ai.PlanUnavailable as exc:
        log('waiting for the plans:', exc)
        if not quiet:
            telegram_control.notify('⏳ Sir, the Claude and Codex limits are used up, so a Debug and Chill post waits for them '
                                    'to reset. It is retried quietly.')
        return 0
    except Exception as exc:  # noqa: BLE001
        dnc.recover_stuck_making(max_age_seconds=0, reason=f'{type(exc).__name__}: {exc}')
        log('post failed:', type(exc).__name__, exc, kind='error')
        failed = [r for r in dnc.load_queue() if r.get('status') == 'failed']
        # The same failure used to arrive every hour (25 Dec: four "No tip post could be verified" alerts in an
        # evening). Send each kind of failure once per 6 hours; the log and Studio HQ still show every one.
        telegram_control.notify_once(f'❌ Sir, a Debug and Chill post could not be made ({str(exc)[:160]}).',
                                     failure_alert_id(exc), ALERTS, retry_button(failed[-1]['id']) if failed else None)
        return 1
    except BaseException as exc:
        dnc.recover_stuck_making(max_age_seconds=0, reason=f'Post creation was interrupted ({type(exc).__name__}).')
        raise
    log('made', entry['id'], entry['pillar'], entry['format'], entry['status'], '-', entry.get('headline'))
    if entry['status'] == 'awaiting_approval':
        notify_draft(entry)
    return 0


def prepare(cfg) -> int:
    from src import debugandchill as dnc
    rows = dnc.load_queue()
    due = [r for r in rows if r.get('status') == 'waiting_plans' and float(r.get('retry_at') or 0) <= time.time()]
    if due:
        return make(cfg, resume=due[0]['id'], quiet=True)
    if any(r.get('status') == 'waiting_plans' for r in rows):
        log('waiting for the plans to reset')
        return 0
    code, started = 0, time.time()
    for _ in range(3):  # at full rate there are up to 14 posts a day, so one run may make a few
        slot = dnc.next_to_make(cfg)
        if not slot:
            log('every slot in the next hours already has a post')
            break
        code = make(cfg, slot)
        if code or time.time() - started > 35 * 60:
            break
    return code


def scheduled(cfg, slot: str) -> int:
    from src import debugandchill as dnc, telegram_control
    entry = dnc.claim_slot(cfg, slot)
    if entry:
        code = post(cfg, entry['id'])
        prepare(cfg)  # posting hours are most hours at full rate, so make the next posts right after
        return code
    waiting = [r for r in dnc.load_queue() if r.get('for_slot') == slot and r.get('status') == 'awaiting_approval']
    if waiting:
        telegram_control.notify('⏰ Sir, the Debug and Chill post for now is still waiting for your OK. It goes out as soon as you tap Post it.')
    log('nothing to post for', slot)
    return prepare(cfg)


def post(cfg, post_id: str) -> int:
    from src import debugandchill as dnc, telegram_control
    try:
        entry = dnc.publish(cfg, post_id)
    except Exception as exc:  # noqa: BLE001
        entry = dnc.finish_interrupted_post(post_id, f'{type(exc).__name__}: {exc}')
        log('post failed:', post_id, type(exc).__name__, exc, kind='error')
        if entry and entry.get('status') in ('failed', 'partly_posted'):
            again = ' Tap Retry to send it again.' if dnc.can_repost(entry) else ''
            telegram_control.notify(f"⚠️ Sir, the Debug and Chill post \"{entry.get('headline')}\" was "
                                    f"{entry['status'].replace('_', ' ')}: {entry.get('error')}{again}",
                                    retry_button(post_id) if again else None)
        elif not entry or entry.get('status') != 'posted':
            label = entry.get('headline') if entry else post_id
            telegram_control.notify(f'⚠️ Sir, the Debug and Chill post "{label}" failed while posting: {str(exc)[:160]}')
        return 1
    log('posted' if entry['status'] == 'posted' else 'post', post_id, entry['status'], entry.get('error') or '',
        kind='good' if entry['status'] == 'posted' else 'error')
    if entry['status'] == 'posted':
        return 0
    again = ' Tap Retry to send it again.' if dnc.can_repost(entry) else ''
    telegram_control.notify(f"⚠️ Sir, the Debug and Chill post \"{entry.get('headline')}\" was "
                            f"{entry['status'].replace('_', ' ')}: {entry.get('error')}{again}",
                            retry_button(post_id) if again else None)
    return 1


STALE_LOCK_SECONDS = 3600


def _decode(value) -> str:
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace').strip()
    return value.strip() if isinstance(value, str) else ''


def _stop_pid(pid: int) -> tuple[bool, str]:
    log(f'stopping a Debug and Chill run (process {pid}) stuck for over an hour', kind='error')
    if os.name == 'nt':
        cmd = ['taskkill', '/F', '/T', '/PID', str(pid)]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except FileNotFoundError:
            exe = str(Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'taskkill.exe')
            try:
                result = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.SubprocessError) as exc:
                return False, str(exc)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        if isinstance(result.returncode, int) and result.returncode != 0:
            detail = _decode(result.stderr) or _decode(result.stdout) or f'exit {result.returncode}'
            return False, detail
        return True, ''
    try:
        os.kill(pid, 9)
        return True, ''
    except OSError as exc:
        return False, str(exc)


def _wait_unlink(delays: tuple[float, ...] = (3, 2, 2)) -> OSError | None:
    last_exc: OSError | None = None
    for delay in delays:
        time.sleep(delay)
        try:
            LOCK.unlink(missing_ok=True)
            return None
        except OSError as exc:
            last_exc = exc
    return last_exc


def _live_stale_pid(min_age_seconds: float = STALE_LOCK_SECONDS) -> int:
    try:
        from src import debugandchill as dnc
        data = json.loads((dnc.POSTS / 'live.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return 0
    if not isinstance(data, dict) or data.get('phase') in (None, '', 'idle'):
        return 0
    try:
        pid = int(data.get('pid') or 0)
    except (TypeError, ValueError):
        return 0
    if pid <= 0:
        return 0
    stamp = data.get('heartbeat') or data.get('stage_started')
    if not stamp:
        return 0
    try:
        dt = datetime.fromisoformat(str(stamp).replace('Z', '+00:00'))
    except ValueError:
        return 0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return pid if (datetime.now(timezone.utc) - dt).total_seconds() >= min_age_seconds else 0


def _stale_windows_runner_pids(min_age_seconds: float = STALE_LOCK_SECONDS) -> list[int]:
    if os.name != 'nt':
        return []
    ps_script = (
        f'$cutoff = (Get-Date).AddSeconds(-{int(min_age_seconds)}); '
        'Get-CimInstance Win32_Process | Where-Object { '
        "$_.Name -match '^pythonw?[\\d.]*\\.exe$' -and $_.CommandLine -match '\\brun_debugandchill\\.py\\b' "
        '-and $_.CreationDate -and $_.CreationDate -lt $cutoff '
        '} | Sort-Object CreationDate | ForEach-Object { $_.ProcessId }'
    )
    try:
        result = subprocess.run(
            ['powershell', '-NoProfile', '-NonInteractive', '-Command', ps_script],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if isinstance(result.returncode, int) and result.returncode != 0:
        return []
    pids: list[int] = []
    for line in _decode(result.stdout).splitlines():
        try:
            pid = int(line.strip())
        except ValueError:
            continue
        if pid > 0 and pid not in pids:
            pids.append(pid)
    return pids


def _fallback_stale_pids(exclude: set[int]) -> list[int]:
    pids: list[int] = []
    live_pid = _live_stale_pid()
    if live_pid and live_pid not in exclude:
        pids.append(live_pid)
    for pid in _stale_windows_runner_pids():
        if pid not in exclude and pid not in pids:
            pids.append(pid)
    return pids


def clear_stale_lock() -> bool:
    """Remove a lock older than an hour. On Windows a run that hung still holds the file open, so removing it
    fails and every later run used to crash silently (17 Dec: nothing posted for hours). Only then is the
    hung run, named by the PID in the lock (or discovered from live state / stale runner processes if the
    lock has no valid PID), stopped first."""
    try:
        LOCK.unlink(missing_ok=True)
        return True
    except OSError:
        pass
    try:
        pid = int(LOCK.read_text(encoding='utf-8').strip() or 0)
    except (OSError, ValueError):
        pid = 0
    exclude = {os.getpid(), os.getppid()}
    last_stop_error = ''
    if pid and pid not in exclude:
        exclude.add(pid)
        stopped, detail = _stop_pid(pid)
        if not stopped and detail:
            last_stop_error = detail
            log(f'could not stop Debug and Chill process {pid}: {detail}', kind='error')
        if _wait_unlink() is None:
            return True
    for fallback_pid in _fallback_stale_pids(exclude):
        exclude.add(fallback_pid)
        stopped, detail = _stop_pid(fallback_pid)
        if not stopped and detail:
            last_stop_error = detail
            log(f'could not stop Debug and Chill process {fallback_pid}: {detail}', kind='error')
        if _wait_unlink() is None:
            return True
    try:
        LOCK.unlink(missing_ok=True)
        return True
    except OSError as exc:
        if last_stop_error:
            log('a stuck Debug and Chill run holds the lock and could not be stopped:', exc, f'({last_stop_error})', kind='error')
        else:
            log('a stuck Debug and Chill run holds the lock and could not be stopped:', exc, kind='error')
        return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = ap.add_mutually_exclusive_group(required=True)
    for flag in ('--check', '--make', '--prepare', '--scheduled', '--sync', '--schedule', '--comments'):
        group.add_argument(flag, action='store_true')
    group.add_argument('--post')
    group.add_argument('--retry-post')
    ap.add_argument('--slot', default='')
    ap.add_argument('--pillar', default='', choices=('', 'repo', 'news', 'dyk', 'tip', 'meme'))
    ap.add_argument('--format', default='', choices=('', 'image', 'carousel', 'reel'))
    args = ap.parse_args()
    from src.config import load_config
    cfg = load_config()
    environment(cfg)
    from src import debugandchill as dnc
    try:  # Studio HQ shows the upcoming posts from this file
        dnc.write_schedule(cfg)
    except Exception as exc:  # noqa: BLE001
        log('schedule not written:', type(exc).__name__, exc)
    if args.schedule:
        return 0
    if args.check:
        lines = dnc.check(cfg)
        for ok, text in lines:
            print(('OK   ' if ok else 'FIX  ') + text)
        print('\nReady to post.' if all(ok for ok, _ in lines if not _.startswith('Analytics')) else '\nNot ready yet, see the FIX lines.')
        return 0 if all(ok for ok, _ in lines) else 1
    if args.sync:
        out = dnc.sync_analytics(cfg)
        print(f"Facebook {out['facebook']} · Instagram {out['instagram']} · {len(out['posts'])} posts · errors {out['errors']}")
        return 0
    if args.comments:  # answers people who comment a post's word, such as TAG
        from src.comment_replies import run as answer_comments
        out = answer_comments(cfg, log=lambda *parts: log(*parts, kind='warn'))
        if any(out.values()):
            log('comments answered:', f"{out['private']} by message, {out['public']} under the comment, {out['failed']} failed")
        if out['failed']:
            from src.telegram_control import notify
            notify('Debug and Chill: someone commented a post\'s word on Instagram and could not be answered. The log has the reason.')
        return 1 if out['failed'] else 0
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    stale_lock_cleared = False
    for _ in range(90):  # one post is made at a time; a posting request waits its turn
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())  # lets a later run stop this one if it hangs
            break
        except FileExistsError:
            try:
                lock_age = time.time() - LOCK.stat().st_mtime
            except FileNotFoundError:
                continue
            if lock_age > STALE_LOCK_SECONDS:
                if clear_stale_lock():
                    stale_lock_cleared = True
                    continue
                return 1
            if not (args.post or args.scheduled):
                log('another Debug and Chill post is being made')
                return 0
            time.sleep(10)
    else:
        log('gave up waiting for the post being made:', f'slot {args.slot}' if args.scheduled else f'post {args.post}',
            'was not published', kind='error')
        return 1
    try:
        for recovered in dnc.recover_stuck_posting():
            log('recovered stuck post:', recovered['id'], recovered['status'], recovered.get('error') or '', kind='warn')
        for recovered in dnc.recover_stuck_making(0 if stale_lock_cleared else dnc.STALE_MAKING_SECONDS):
            log('recovered stuck draft:', recovered['id'], recovered['status'], recovered.get('error') or '', kind='warn')
        if not dnc.settings(cfg).get('always_approve'):
            for row in dnc.load_queue():
                if row.get('status') == 'awaiting_approval' and not dnc.needs_approval(cfg, row.get('pillar', '')):
                    dnc.update(row['id'], status='approved', authorized_at=dnc.now())
        if args.scheduled:
            return scheduled(cfg, args.slot)
        if args.prepare:
            return prepare(cfg)
        if args.post:
            return post(cfg, args.post)
        if args.retry_post:
            return make(cfg, resume=args.retry_post)
        return make(cfg, args.slot, args.pillar, args.format)
    finally:
        dnc.phase('idle')
        os.close(fd)
        LOCK.unlink(missing_ok=True)


if __name__ == '__main__':
    raise SystemExit(main())
