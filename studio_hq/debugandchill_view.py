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

ACTIONS = ('dnc_decide', 'dnc_make', 'dnc_schedule', 'dnc_remove', 'dnc_retry')
POST_ID = re.compile(r'\d{8}_\d{6}_[0-9a-f]{6}')
PILLARS = {'repo': 'Repo of the day', 'news': 'Tech news', 'dyk': 'Did you know', 'tip': 'Dev tip'}
FORMATS = ('image', 'carousel', 'reel')
STATUS = {'making': 'Being made', 'awaiting_approval': 'Waiting for your OK', 'approved': 'Ready for its slot', 'posting': 'Posting',
          'posted': 'Posted', 'partly_posted': 'Partly posted', 'skipped': 'Skipped', 'failed': 'Failed',
          'waiting_plans': 'Waiting for plan limits', 'removed': 'Removed'}
DEFAULT_HOURS = [8, 16]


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
    section = _section(config)
    switch = control(config) / 'debugandchill.json'
    data = read_json(switch) if switch.is_file() else None
    hours = [int(h) for h in re.findall(r'\d+', _value(section, 'hours_utc') or '')] or DEFAULT_HOURS
    enabled = data['enabled'] if isinstance(data, dict) and isinstance(data.get('enabled'), bool) else _value(section, 'enabled') == 'true'
    return {'enabled': enabled, 'hours_utc': hours, 'approve_until': _value(section, 'approve_until'),
            'changed_at': data.get('at') if isinstance(data, dict) else None}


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
    return {'schedule': schedule(config), 'posts': rows,
            'posted_today': sum(1 for r in queue(config) if str(r.get('posted_at') or '').startswith(today)),
            'running': (control(config) / 'debugandchill.lock').is_file(),
            'accounts': {'facebook_followers': _num(facebook.get('followers')), 'instagram_followers': _num(instagram.get('followers')),
                         'instagram_posts': _num(instagram.get('posts')), 'synced_at': stats.get('at') if isinstance(stats.get('at'), str) else None,
                         'errors': [str(e)[:120] for e in stats.get('errors') or []][:4]},
            'next_slots': next_slots(config)}


def next_slots(config, count: int = 4) -> list[str]:
    hours = schedule(config)['hours_utc']
    now = datetime.now(timezone.utc)
    out = []
    for day in range(3):
        for hour in sorted(hours):
            at = now.replace(hour=hour, minute=0, second=0, microsecond=0) + timedelta(days=day)
            if at > now:
                out.append(at.isoformat())
    return out[:count]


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


def _busy(config) -> bool:
    lock = control(config) / 'debugandchill.lock'
    return lock.is_file() and time.time() - lock.stat().st_mtime < 3600


def perform(config, body) -> str:
    action = body['action']
    if action == 'dnc_schedule':
        control(config).mkdir(parents=True, exist_ok=True)
        atomic_json(control(config) / 'debugandchill.json', {'enabled': body['enabled'], 'by': 'studio_hq',
                                                             'at': datetime.now(timezone.utc).isoformat()})
        return 'Debug and Chill posts now run on schedule.' if body['enabled'] else 'Scheduled Debug and Chill posts are paused.'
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
