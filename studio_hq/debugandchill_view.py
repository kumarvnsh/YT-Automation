"""Studio HQ view and controls for Debug and Chill tech posts (src/debugandchill.py does the work).

The queue, slides and reels live in Studio HQ's private drafts folder, so previews use the existing media route.
Controls write the same queue and switch files the laptop runner and dispatcher use.
"""
from __future__ import annotations

import os
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .archive import atomic_json, read_json
from .histold_live import clone, configured, control
from .media import media_id

ACTIONS = ('dnc_decide', 'dnc_make', 'dnc_schedule', 'dnc_remove', 'dnc_retry', 'dnc_settings')
INTERVALS = (2, 3, 4, 6, 8, 12, 24)
POST_ID = re.compile(r'\d{8}_\d{6}_[0-9a-f]{6}')
PILLARS = {'repo': 'Repo of the day', 'news': 'Tech news', 'dyk': 'Did you know', 'tip': 'Dev tip', 'meme': 'Meme'}
FORMATS = ('image', 'carousel', 'reel')
STATUS = {'making': 'Being made', 'awaiting_approval': 'Waiting for your OK', 'approved': 'Ready for its slot', 'posting': 'Posting',
          'posted': 'Posted', 'partly_posted': 'Partly posted', 'skipped': 'Skipped', 'failed': 'Failed',
          'waiting_plans': 'Waiting for plan limits', 'removed': 'Removed'}


def folder(config) -> Path:
    return Path(config['dashboard_private_snapshot']).parent / 'drafts' / 'debugandchill'


def queue(config) -> list[dict]:
    path = folder(config) / 'queue.json'
    rows = read_json(path) if path.is_file() else []
    return rows if isinstance(rows, list) else []


def _section(config) -> str:
    try:
        text = (clone(config) / 'config.yaml').read_text(encoding='utf-8')
    except OSError:
        return ''
    found = re.search(r'^debugandchill:\s*\n((?:[ \t]+.*\n|\s*\n)+)', text + '\n', re.M)
    return found.group(1) if found else ''


def _value(section: str, key: str):
    found = re.search(rf'^  {key}:\s*([^#\n]+)', section, re.M)
    return found.group(1).strip().strip('"\'') if found else None


def schedule(config) -> dict:
    """The switch, plus the upcoming posts the laptop runner last worked out (it knows the ramp and both streams)."""
    section = _section(config)
    switch = control(config) / 'debugandchill.json'
    data = read_json(switch) if switch.is_file() else None
    data = data if isinstance(data, dict) else {}
    plan = read_json(folder(config) / 'schedule.json') if (folder(config) / 'schedule.json').is_file() else {}
    plan = plan if isinstance(plan, dict) else {}
    enabled = data['enabled'] if isinstance(data.get('enabled'), bool) else _value(section, 'enabled') == 'true'
    slots = [s for s in plan.get('slots') or [] if isinstance(s, dict) and isinstance(s.get('slot'), str)
             and datetime.strptime(s['slot'], '%Y-%m-%dT%H').replace(tzinfo=timezone.utc) > datetime.now(timezone.utc) - timedelta(minutes=20)]
    hours = [h for h in plan.get('hours_today') or [] if isinstance(h, int)]
    return {'enabled': enabled, 'hours_utc': hours, 'approve_until': plan.get('approve_until') or _value(section, 'approve_until'),
            'changed_at': data.get('at'), 'image_every_hours': plan.get('image_every_hours'), 'reel_every_hours': plan.get('reel_every_hours'),
            'images_paused': bool(plan.get('images_paused')), 'reels_paused': bool(plan.get('reels_paused')),
            'stories': plan.get('stories', True) is not False, 'ai_art': plan.get('ai_art', True) is not False, 'approve_news': plan.get('approve_news', True) is not False,
            'ramp_until': plan.get('ramp_until') or None, 'owner_set': [k for k in plan.get('owner_set') or [] if isinstance(k, str)],
            'slots': [{k: s.get(k) for k in ('slot', 'stream', 'pillar', 'format')} for s in slots[:12]],
            'planned_at': plan.get('at')}


def _media(path: str, media: dict | None, root: Path) -> str | None:
    file = Path(str(path or ''))
    if media is None or not file.is_file() or not file.resolve().is_relative_to(root.resolve()):
        return None
    key = media_id(file)
    media[key] = str(file.resolve())
    return key


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def snapshot(config, media: dict | None) -> dict | None:
    if not config.get('dashboard_private_snapshot'):
        return None
    root = folder(config)
    stats = read_json(root / 'analytics.json') if (root / 'analytics.json').is_file() else {}
    stats = stats if isinstance(stats, dict) else {}
    per_post = stats.get('posts') if isinstance(stats.get('posts'), dict) else {}
    rows = []
    for row in queue(config)[-60:][::-1]:
        if not isinstance(row, dict) or not POST_ID.fullmatch(str(row.get('id'))) or row.get('status') == 'removed':
            continue
        files = [f for f in row.get('files') or [] if isinstance(f, str)]
        fmt = row.get('format') if row.get('format') in FORMATS else 'image'
        video = _media(files[0], media, root) if fmt == 'reel' and files else None
        images = [_media(f, media, root) for f in (files[1:2] if fmt == 'reel' else files[:10])]
        facebook = row.get('facebook_id')
        numbers = per_post.get(row['id']) if isinstance(per_post.get(row['id']), dict) else {}
        repo = row.get('repo') if isinstance(row.get('repo'), dict) else {}
        rows.append({'id': row['id'], 'status': row.get('status'), 'label': STATUS.get(row.get('status'), row.get('status')),
                     'pillar': row.get('pillar'), 'pillar_label': PILLARS.get(row.get('pillar'), 'Post'), 'format': fmt,
                     'for_slot': row.get('for_slot'), 'headline': row.get('headline'), 'body': row.get('body'),
                     'images': [i for i in images if i], 'video': video,
                     'sources': [{'publisher': s.get('publisher'), 'url': s.get('url')} for s in row.get('sources') or [] if isinstance(s, dict)],
                     'repo_url': repo.get('url') if isinstance(repo.get('url'), str) and repo['url'].startswith('https://github.com/') else None,
                     'created': row.get('created'), 'posted_at': row.get('posted_at'), 'error': row.get('error'),
                     'facebook_url': f'https://www.facebook.com/{facebook}' if isinstance(facebook, str) and re.fullmatch(r'[\d_]+', facebook) else None,
                     'instagram': bool(row.get('instagram_id')), 'repost': repostable(row),
                     'stats': {k: _num(numbers.get(k)) for k in ('ig_reach', 'ig_saved', 'ig_likes', 'ig_comments', 'ig_shares', 'ig_views',
                                                                 'fb_reactions', 'fb_comments', 'fb_shares')}})
    today = datetime.now(timezone.utc).date().isoformat()
    facebook, instagram = stats.get('facebook') or {}, stats.get('instagram') or {}
    return {'schedule': schedule(config), 'posts': rows, 'live': live(config),
            'posted_today': sum(1 for r in queue(config) if str(r.get('posted_at') or '').startswith(today)),
            'running': (control(config) / 'debugandchill.lock').is_file(),
            'accounts': {'facebook_followers': _num(facebook.get('followers')), 'instagram_followers': _num(instagram.get('followers')),
                         'instagram_posts': _num(instagram.get('posts')), 'synced_at': stats.get('at') if isinstance(stats.get('at'), str) else None,
                         'errors': [str(e)[:120] for e in stats.get('errors') or []][:4]}}


def live(config) -> dict:
    """What the laptop runner is doing now, the queue's health and its recent events."""
    data = read_json(folder(config) / 'live.json') if (folder(config) / 'live.json').is_file() else {}
    data = data if isinstance(data, dict) else {}
    rows = [r for r in queue(config) if isinstance(r, dict)]
    day_ago = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    ready = [r for r in rows if r.get('status') == 'approved' and not r.get('posted_at')]
    lock = control(config) / 'debugandchill.lock'
    running = lock.is_file() and time.time() - lock.stat().st_mtime < 3600
    phase = data.get('phase') if running else 'idle'
    heartbeat = data.get('heartbeat') if isinstance(data.get('heartbeat'), str) else None
    stale = bool(running and heartbeat and datetime.now(timezone.utc) - datetime.fromisoformat(heartbeat) > timedelta(minutes=25))
    return {'phase': phase or 'idle', 'label': (data.get('label') if running else 'Idle') or 'Idle',
            'detail': str(data.get('detail') or '')[:200] if running else '', 'post_id': data.get('post_id') if running else None,
            'pillar': data.get('pillar') if running else None, 'format': data.get('format') if running else None,
            'stage_started': data.get('stage_started') if running else None, 'heartbeat': heartbeat, 'stale': stale,
            'ready_images': sum(1 for r in ready if r.get('format') != 'reel'), 'ready_reels': sum(1 for r in ready if r.get('format') == 'reel'),
            'waiting_approval': sum(1 for r in rows if r.get('status') == 'awaiting_approval'),
            'failed_24h': sum(1 for r in rows if r.get('status') == 'failed' and str(r.get('updated') or '') >= day_ago),
            'posted_24h': sum(1 for r in rows if str(r.get('posted_at') or '') >= day_ago),
            'stories_24h': sum(1 for r in rows if r.get('instagram_story_id') and str(r.get('posted_at') or '') >= day_ago),
            'events': [{'at': e.get('at'), 'kind': e.get('kind') if e.get('kind') in ('info', 'good', 'error') else 'info',
                        'text': str(e.get('text') or '')[:300]} for e in data.get('events') or [] if isinstance(e, dict)][:30]}


def repostable(row: dict) -> bool:
    status = row.get('status')
    files = [f for f in row.get('files') or [] if isinstance(f, str)]
    return status == 'partly_posted' or (status == 'failed' and bool(row.get('publish_attempted'))
                                         and bool(files) and all(Path(f).is_file() for f in files))


def check(body) -> str:
    action = body.get('action')
    if action == 'dnc_decide':
        if not POST_ID.fullmatch(str(body.get('id'))) or body.get('choice') not in ('approve', 'skip'):
            raise ValueError('Choose a post and whether to post or skip it.')
        return body['id'] + ':' + body['choice']
    if action == 'dnc_schedule':
        if type(body.get('enabled')) is not bool:
            raise ValueError('Choose whether Debug and Chill posts run on schedule.')
        return str(body['enabled'])
    if action == 'dnc_make':
        pillar, fmt = body.get('pillar') or '', body.get('format') or ''
        if pillar not in ('', *PILLARS) or fmt not in ('', *FORMATS):
            raise ValueError('Choose a pillar and a format.')
        return f'{pillar or "planned"}:{fmt or "planned"}'
    if action == 'dnc_retry':
        if not POST_ID.fullmatch(str(body.get('id'))):
            raise ValueError('Choose a failed post to retry.')
        return str(body['id'])
    if action == 'dnc_settings':
        settings = body.get('settings')
        if not isinstance(settings, dict) or not settings:
            raise ValueError('Choose a setting to change.')
        for key, value in settings.items():
            if key in ('image_every_hours', 'reel_every_hours'):
                if type(value) is not int or value not in INTERVALS:
                    raise ValueError('Choose an interval of 2, 3, 4, 6, 8, 12 or 24 hours.')
            elif key in ('images_paused', 'reels_paused', 'stories', 'approve_news', 'ai_art'):
                if type(value) is not bool:
                    raise ValueError('Choose on or off.')
            elif key == 'approve_until':
                if not isinstance(value, str) or (value and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value)):
                    raise ValueError('Choose a date, or none.')
            else:
                raise ValueError('That setting cannot be changed here.')
        return ','.join(f'{k}={v}' for k, v in sorted(settings.items()))
    if action == 'dnc_remove':
        if body.get('id') != 'failed' and not POST_ID.fullmatch(str(body.get('id'))):
            raise ValueError('Choose a failed post to remove.')
        return str(body['id'])
    raise ValueError('Unknown Debug and Chill action.')


def _runner(config, args: list[str]) -> None:
    python = Path(configured(config)['python'])
    if not python.is_file():
        raise ValueError('The local production tools are not installed on this PC.')
    flags = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == 'nt' else 0
    subprocess.Popen([str(python), str(clone(config) / 'scripts' / 'run_debugandchill.py'), *args], cwd=clone(config),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)


def _save_control(config, changes: dict) -> None:
    """One file holds the on/off switch and the owner's settings; a change keeps every other value."""
    path = control(config) / 'debugandchill.json'
    current = read_json(path) if path.is_file() else {}
    current = current if isinstance(current, dict) else {}
    control(config).mkdir(parents=True, exist_ok=True)
    atomic_json(path, {**current, **changes, 'by': 'studio_hq', 'at': datetime.now(timezone.utc).isoformat()})


def _busy(config) -> bool:
    lock = control(config) / 'debugandchill.lock'
    return lock.is_file() and time.time() - lock.stat().st_mtime < 3600


def perform(config, body) -> str:
    action = body['action']
    if action == 'dnc_schedule':
        _save_control(config, {'enabled': body['enabled']})
        return 'Debug and Chill posts now run on schedule.' if body['enabled'] else 'Scheduled Debug and Chill posts are paused.'
    if action == 'dnc_settings':
        _save_control(config, body['settings'])
        try:
            _runner(config, ['--schedule'])  # refresh the upcoming list shown here
        except ValueError:
            pass
        return 'Saved. The upcoming posts update in a few seconds; posts already made keep their slot.'
    if action == 'dnc_make':
        if _busy(config):
            raise ValueError('A Debug and Chill post is already being made.')
        args = ['--make'] + (['--pillar', body['pillar']] if body.get('pillar') else []) + (['--format', body['format']] if body.get('format') else [])
        _runner(config, args)
        return 'Making a Debug and Chill post now. It appears here, and in Telegram for your OK, in about 5 to 10 minutes.'
    rows = queue(config)
    if action == 'dnc_retry':
        entry = next((r for r in rows if isinstance(r, dict) and r.get('id') == body['id']), None)
        if not entry or entry.get('status') not in ('failed', 'waiting_plans', 'partly_posted'):
            raise ValueError('Only a failed, waiting or partly posted post can be retried.')
        if repostable(entry):
            _runner(config, ['--post', body['id']])
            return 'Posting it again to the platform that missed it. Check back in a minute.'
        if _busy(config):
            raise ValueError('A post is being made right now; retry when it finishes.')
        _runner(config, ['--retry-post', body['id']])
        return 'Retrying it. The new version appears here, and in Telegram for your OK, in about 5 to 10 minutes.'
    if action == 'dnc_remove':
        targets = [r for r in rows if isinstance(r, dict) and r.get('status') == 'failed' and body['id'] in ('failed', r.get('id'))]
        if not targets:
            raise ValueError('There is no failed post to remove.')
        stamp = datetime.now(timezone.utc).isoformat()
        for row in targets:
            row.update(status='removed', removed_at=stamp, updated=stamp)
        atomic_json(folder(config) / 'queue.json', rows)
        return 'Removed the failed post.' if len(targets) == 1 else f'Removed {len(targets)} failed posts.'
    entry = next((r for r in rows if isinstance(r, dict) and r.get('id') == body['id']), None)
    if not entry:
        raise ValueError('That post no longer exists.')
    if entry.get('status') != 'awaiting_approval':
        raise ValueError('That post is no longer waiting for approval.')
    stamp = datetime.now(timezone.utc)
    if body['choice'] == 'skip':
        entry.update(status='skipped', updated=stamp.isoformat())
        atomic_json(folder(config) / 'queue.json', rows)
        return 'Skipped. It will not be posted.'
    entry.update(status='approved', approved_at=stamp.isoformat(), updated=stamp.isoformat())
    atomic_json(folder(config) / 'queue.json', rows)
    slot = entry.get('for_slot')
    if isinstance(slot, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}', slot) and \
            datetime.strptime(slot, '%Y-%m-%dT%H').replace(tzinfo=timezone.utc) > stamp + timedelta(minutes=30):
        return 'Approved. It goes out at its planned slot.'
    _runner(config, ['--post', body['id']])
    return 'Approved. Posting it to Facebook and Instagram now.'
