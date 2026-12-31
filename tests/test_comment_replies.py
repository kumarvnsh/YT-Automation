from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
import requests

from src import comment_replies as cr
from src import debugandchill as dnc
from src.config import Config

NOW = datetime(2027, 1, 2, tzinfo=timezone.utc)


class Answer:
    def __init__(self, data=None, ok=True):
        self.data, self.ok, self.status_code, self.text = data or {}, ok, 200 if ok else 400, 'refused'

    def json(self):
        return self.data


@pytest.fixture
def meta(tmp_path, monkeypatch):
    monkeypatch.setattr(dnc, 'POSTS', tmp_path)
    monkeypatch.setattr(dnc, 'QUEUE', tmp_path / 'queue.json')
    monkeypatch.setattr(dnc, 'token', lambda: 't')
    monkeypatch.setattr(dnc, 'resolve_ids', lambda cfg, t: {'page_id': 'p', 'ig_user_id': 'ig'})
    reply = {'word': 'TAG', 'message': 'link', 'public': 'search it'}
    row = {'status': 'posted', 'posted_at': (NOW - timedelta(days=1)).isoformat()}
    dnc.save_queue([{'id': 'a', 'instagram_id': 'm1', 'comment_reply': reply, **row}, {'id': 'b', 'instagram_id': 'm2', **row}])

    def comment(i, text, name='sam', days=0):
        return {'id': i, 'text': text, 'username': name, 'timestamp': (NOW - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%S+0000')}
    state = {'read': [], 'sent': [], 'refuse': ()}

    def get(url, **k):
        state['read'].append(url)
        return Answer({'data': [comment('1', 'TAG!'), comment('2', 'I love a good game of tag with friends'),
                                comment('3', 'tag', 'debugandchill'), comment('4', 'tag', days=8)]})

    def post(url, json=None, **k):
        state['sent'].append((url.split('/', 4)[4], json))
        return Answer(ok=not any(x in url for x in state['refuse']))
    monkeypatch.setattr(requests, 'get', get)
    monkeypatch.setattr(requests, 'post', post)
    return state


def test_only_the_word_is_answered_and_only_once(meta):
    assert cr.run(Config({}), when=NOW) == {'private': 1, 'public': 0, 'failed': 0}
    assert meta['sent'] == [('ig/messages', {'recipient': {'comment_id': '1'}, 'message': {'text': 'link'}})]
    assert len(meta['read']) == 1 and 'm1' in meta['read'][0]
    assert sum(cr.run(Config({}), when=NOW).values()) == 0 and len(meta['sent']) == 1


def test_a_refused_message_becomes_a_public_answer(meta):
    meta['refuse'] = ('/messages',)
    assert cr.run(Config({}), log=lambda *a: None, when=NOW)['public'] == 1
    assert meta['sent'][-1] == ('1/replies', {'message': 'search it'})
    meta['refuse'] = ()


def test_a_broken_record_stops_instead_of_answering_everyone_again(meta, tmp_path):
    (tmp_path / 'comment-replies.json').write_text('{', encoding='utf-8')
    with pytest.raises(json.JSONDecodeError):
        cr.run(Config({}), when=NOW)
    assert not meta['sent']
