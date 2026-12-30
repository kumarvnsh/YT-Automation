"""Answers a word people comment under a Debug and Chill reel on Instagram, such as TAG, with a private message.

Only posts whose queue row has comment_reply are watched: {"word": "TAG", "message": the private message,
"public": the answer under the comment if Instagram refuses the private one}. Each comment is answered once."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone

from . import debugandchill as dnc
from .config import Config

WATCH_DAYS = 30
ANSWER_DAYS = 6.5  # Instagram allows a private reply for 7 days
PER_RUN = 25


def asks(text: str, word: str) -> bool:
    """'TAG', 'tag!!' or 'Tag please', but not a sentence that happens to have the word in it."""
    words = re.findall(r"[^\W_]+", text.casefold())
    return word.casefold() in words and len(words) <= 3


def _load(path) -> dict:
    """What was answered. A file that cannot be read stops the run: starting over would answer everyone twice."""
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def _save(path, done: dict) -> None:
    temporary = path.with_name(f'{path.stem}.{os.getpid()}.tmp')
    temporary.write_text(json.dumps(done, indent=1), encoding='utf-8')
    os.replace(temporary, path)


def _time(value) -> datetime | None:
    try:
        return datetime.fromisoformat(re.sub(r'([+-]\d\d)(\d\d)$', r'\1:\2', str(value).replace('Z', '+00:00')))
    except ValueError:
        return None


def run(cfg: Config, log=print, when: datetime | None = None) -> dict:
    import requests
    from .meta_uploader import GRAPH, _raise_graph
    when = when or datetime.now(timezone.utc)
    count = {'private': 0, 'public': 0, 'failed': 0}
    rows = []
    for row in dnc.load_queue():
        posted = _time(row.get('posted_at'))
        if row.get('comment_reply') and row.get('instagram_id') and posted:
            posted = posted if posted.tzinfo else posted.replace(tzinfo=timezone.utc)
            if when - posted < timedelta(days=WATCH_DAYS):
                rows.append(row)
    if not rows:
        return count
    path = dnc.POSTS / 'comment-replies.json'
    done = _load(path)
    t, v = dnc.token(), dnc.ver(cfg)
    ig_user = dnc.resolve_ids(cfg, t)['ig_user_id']
    for row in rows:
        reply = row['comment_reply']
        url, params = f"{GRAPH}/{v}/{row['instagram_id']}/comments", {'fields': 'id,text,username,timestamp', 'limit': 50, 'access_token': t}
        comments = []
        try:
            for _ in range(4):  # newest first; 200 an hour is plenty here
                r = requests.get(url, params=params, timeout=30)
                _raise_graph(r, 'IG comments')
                comments += r.json().get('data') or []
                after = ((r.json().get('paging') or {}).get('cursors') or {}).get('after')
                if not after or not (r.json().get('paging') or {}).get('next'):
                    break
                params = {**params, 'after': after}
        except Exception as exc:  # noqa: BLE001 - one post's trouble must not stop the others
            log('comments not read:', row['id'], str(exc).replace(t, '***')[:200])
        for comment in comments:
            at = _time(comment.get('timestamp'))
            if comment['id'] in done or '@' + str(comment.get('username') or '').casefold() == dnc.HANDLE \
                    or not asks(str(comment.get('text') or ''), reply['word']) or not at or when - at > timedelta(days=ANSWER_DAYS):
                continue
            if sum(count.values()) >= PER_RUN:
                return count
            done[comment['id']] = 'trying'  # written first, so a crash never answers the same person twice
            _save(path, done)
            result = 'failed'
            for kind, target, body in (
                    ('private', f'{ig_user}/messages', {'recipient': {'comment_id': comment['id']}, 'message': {'text': reply['message']}}),
                    ('public', f"{comment['id']}/replies", {'message': reply['public']})):
                try:
                    r = requests.post(f'{GRAPH}/{v}/{target}', params={'access_token': t}, json=body, timeout=30)
                    _raise_graph(r, f'IG {kind} reply')
                    result = kind
                    break
                except requests.Timeout:  # it may have gone out
                    result = 'failed'
                    log(f'{kind} reply timed out:', row['id'])
                    break
                except Exception as exc:  # noqa: BLE001
                    log(f'{kind} reply refused:', row['id'], str(exc).replace(t, '***')[:300])
            done[comment['id']] = result
            count[result] += 1
            _save(path, done)
    return count
