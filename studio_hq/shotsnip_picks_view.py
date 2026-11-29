"""Studio HQ view and control for Shotsnip picks: the 2 or 3 clips the clipper was not sure are funny.

The clipper (animal_shorts.ask_owner) writes work/animals/picks/<id>.json and sends the same clips to Telegram.
Choosing here writes <id>.choice.json, exactly what the Telegram buttons write, so whichever answer lands first
wins and the other one is told it was already chosen. Nothing is uploaded from here: the clipper posts the chosen
clip in its normal slot. No answer within pick_wait_minutes means the clipper posts the funniest one itself.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .media import media_id

ACTIONS = ('shotsnip_pick',)
PICK_ID = re.compile(r'\d{8}-\d{6}-[0-9a-f]{6}')
CHOICE = re.compile(r'[1-3]|skip')
WAIT_MINUTES = 30  # animal_shorts DEFAULTS['pick_wait_minutes']


def folder(config) -> Path:
    return Path(config['roots']['shotsnip']).absolute() / 'work' / 'animals' / 'picks'


def wait_minutes(config) -> int:
    try:
        rules = json.loads((Path(config['roots']['shotsnip']) / 'scheduler.json').read_text(encoding='utf-8'))
        value = rules.get('animal_shorts', {}).get('pick_wait_minutes', WAIT_MINUTES)
        return int(value) if type(value) in (int, float) and value > 0 else WAIT_MINUTES
    except (OSError, ValueError, AttributeError):
        return WAIT_MINUTES


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def _stamp(seconds) -> str | None:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat() if type(seconds) in (int, float) else None


def _video(option: dict, n: int, root: Path) -> Path | None:
    """The numbered Telegram preview when it was made, else the plain preview, else the finished clip."""
    clip = Path(str(option.get('file') or ''))
    for path in (clip.parent / f'pick{n}.mp4', Path(str(option.get('preview') or '')), clip):
        try:
            if str(path) not in ('', '.') and path.is_file() and path.resolve().is_relative_to(root):
                return path
        except OSError:
            continue
    return None


def snapshot(config, media: dict | None) -> list[dict] | None:
    if not (config.get('roots') or {}).get('shotsnip'):
        return None
    picks, root = folder(config), Path(config['roots']['shotsnip']).resolve()
    if not picks.is_dir():
        return []
    wait, rows = wait_minutes(config), []
    for request in sorted(picks.glob('*.json'), reverse=True):
        if request.name.endswith('.choice.json') or not PICK_ID.fullmatch(request.stem):
            continue
        data = _read(request)
        if not isinstance(data, dict) or not isinstance(data.get('options'), list):
            continue
        answer = _read(picks / f'{request.stem}.choice.json')
        options = []
        for n, option in enumerate(data['options'][:3], 1):
            if not isinstance(option, dict):
                continue
            source = option.get('source') if isinstance(option.get('source'), dict) else {}
            laughs = source.get('laughs') if isinstance(source.get('laughs'), dict) else {}
            video = _video(option, n, root)
            key = None
            if video is not None and media is not None:
                key = media_id(video)
                media[key] = str(video.resolve())
            score = source.get('funny_score')
            options.append({'n': n, 'title': str(option.get('title') or f'Clip {n}')[:160], 'media': key,
                            'funny_score': score if type(score) in (int, float) else None,
                            'laughing': laughs.get('laughing') if type(laughs.get('laughing')) is int else None,
                            'comments': laughs.get('comments') if type(laughs.get('comments')) is int else None,
                            'views': source.get('views') if type(source.get('views')) is int else None,
                            'punchline': str(source.get('punchline') or '')[:200] or None})
        created = data.get('created_at')
        rows.append({'id': request.stem, 'asked_at': _stamp(created),
                     'auto_at': _stamp(created + wait * 60) if type(created) in (int, float) else None,
                     'wait_minutes': wait, 'options': options,
                     'choice': str(answer.get('choice')) if isinstance(answer, dict) and answer.get('choice') else None})
    return rows[:3]


def check(body) -> str:
    if not PICK_ID.fullmatch(str(body.get('id'))) or not CHOICE.fullmatch(str(body.get('choice'))):
        raise ValueError('Choose clip 1, 2 or 3, or skip them all.')
    return f"{body['id']}:{body['choice']}"


def perform(config, body) -> str:
    picks = folder(config)
    request = picks / f"{body['id']}.json"
    data = _read(request)
    if not isinstance(data, dict):
        raise ValueError('That pick is gone: it was already handled or the clipper moved on.')
    choice = str(body['choice'])
    if choice != 'skip' and int(choice) > len(data.get('options') or []):
        raise ValueError(f'This pick only has {len(data.get("options") or [])} clips.')
    answer = picks / f"{body['id']}.choice.json"
    try:  # 'x' fails when Telegram (or another tab) already answered, so the first answer always wins
        with answer.open('x', encoding='utf-8') as out:
            json.dump({'choice': choice, 'at': datetime.now(timezone.utc).isoformat(), 'by': 'studio_hq'}, out)
    except FileExistsError:
        raise ValueError('Already chosen for this one (here or in Telegram).') from None
    if choice == 'skip':
        return 'Skipped. Shotsnip keeps looking for a funnier clip.'
    return f'Clip {choice} goes out in the next Shotsnip slot (YouTube, Facebook, Instagram).'
