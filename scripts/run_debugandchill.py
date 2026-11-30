#!/usr/bin/env python3
"""Make, post and check Debug and Chill tech posts on this laptop (see src/debugandchill.py).

  --check                       can the Histold poster publish to and read the Debug and Chill Page and Instagram?
  --make [--pillar P --format F] make one post now (repo, news, dyk, tip / image, carousel, reel)
  --prepare                     make the post for the next empty slot, ahead of time
  --scheduled --slot HOUR       publish the post for this slot
  --post ID                     post an approved post (again, for a partly posted one)
  --retry-post ID               remake a failed or waiting post, keeping its checked research
  --sync                        refresh followers and post stats for Studio HQ

Started by scripts/dispatch.py, the Telegram buttons and Studio HQ. On the laptop run it with
.\\.venv\\Scripts\\python.exe or the histold-local runtime, never plain python.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

HOME = Path(os.environ.get('HISTOLD_HOME', r'D:\histold'))
LOCK = HOME / 'control' / 'debugandchill.lock'
LOG = HOME / 'control' / 'debugandchill.log'


def log(*parts):
    line = datetime.now().strftime('%Y-%m-%d %H:%M:%S ') + ' '.join(str(p) for p in parts)
    print(line, flush=True)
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
        log('post failed:', type(exc).__name__, exc)
        failed = [r for r in dnc.load_queue() if r.get('status') == 'failed']
        telegram_control.notify(f'❌ Sir, a Debug and Chill post could not be made ({str(exc)[:160]}).',
                                retry_button(failed[-1]['id']) if failed else None)
        return 1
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
    slot = dnc.next_to_make(cfg)
    if not slot:
        log('every upcoming slot already has a post')
        return 0
    when = datetime.strptime(slot, '%Y-%m-%dT%H').replace(tzinfo=timezone.utc)
    if when - datetime.now(timezone.utc) > timedelta(hours=int(dnc.settings(cfg).get('make_ahead_hours', 30))):
        log('next empty slot is too far ahead:', slot)
        return 0
    return make(cfg, slot)


def scheduled(cfg, slot: str) -> int:
    from src import debugandchill as dnc, telegram_control
    entry = dnc.claim_slot(cfg, slot)
    if entry:
        return post(cfg, entry['id'])
    waiting = [r for r in dnc.load_queue() if r.get('for_slot') == slot and r.get('status') == 'awaiting_approval']
    if waiting:
        telegram_control.notify('⏰ Sir, the Debug and Chill post for now is still waiting for your OK. It goes out as soon as you tap Post it.')
    log('nothing to post for', slot)
    return 0


def post(cfg, post_id: str) -> int:
    from src import debugandchill as dnc, telegram_control
    entry = dnc.publish(cfg, post_id)
    log('post', post_id, entry['status'], entry.get('error') or '')
    if entry['status'] == 'posted':
        return 0
    again = ' Tap Retry to send it again.' if dnc.can_repost(entry) else ''
    telegram_control.notify(f"⚠️ Sir, the Debug and Chill post \"{entry.get('headline')}\" was "
                            f"{entry['status'].replace('_', ' ')}: {entry.get('error')}{again}",
                            retry_button(post_id) if again else None)
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = ap.add_mutually_exclusive_group(required=True)
    for flag in ('--check', '--make', '--prepare', '--scheduled', '--sync'):
        group.add_argument(flag, action='store_true')
    group.add_argument('--post')
    group.add_argument('--retry-post')
    ap.add_argument('--slot', default='')
    ap.add_argument('--pillar', default='', choices=('', 'repo', 'news', 'dyk', 'tip'))
    ap.add_argument('--format', default='', choices=('', 'image', 'carousel', 'reel'))
    args = ap.parse_args()
    from src.config import load_config
    cfg = load_config()
    environment(cfg)
    from src import debugandchill as dnc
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
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(90):  # one post is made at a time; a posting request waits its turn
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.time() - LOCK.stat().st_mtime > 3600:
                LOCK.unlink(missing_ok=True)
                continue
            if not (args.post or args.scheduled):
                log('another Debug and Chill post is being made')
                return 0
            time.sleep(10)
    else:
        return 1
    try:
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
        os.close(fd)
        LOCK.unlink(missing_ok=True)


if __name__ == '__main__':
    raise SystemExit(main())
