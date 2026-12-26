import base64
from datetime import datetime, timezone

import pytest

from src import debugandchill as dnc
from src.config import Config


class _Resp:
    def __init__(self, payload, headers=None):
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        return self._payload


def _repo(full_name, *, stars=400, license_id='MIT', description='Helpful developer tool'):
    return {
        'full_name': full_name,
        'html_url': f'https://github.com/{full_name}',
        'description': description,
        'stargazers_count': stars,
        'forks_count': 12,
        'language': 'Python',
        'license': {'spdx_id': license_id} if license_id else None,
        'created_at': '2026-12-10T00:00:00Z',
        'owner': {'avatar_url': 'https://example.com/avatar.png'},
        'topics': ['developer-tools'],
        'fork': False,
        'archived': False,
        'disabled': False,
    }


def _readme_payload(text=None):
    body = text if text is not None else ('A clear open source developer utility with examples. ' * 25)
    return {'content': base64.b64encode(body.encode('utf-8')).decode('ascii')}


def test_find_repo_paginates_past_first_page(monkeypatch, tmp_path):
    monkeypatch.setattr(dnc, 'CONTROL', tmp_path / 'control.json')
    posted = {f'org/posted-{i}' for i in range(100)}
    page1 = [_repo(f'org/posted-{i}', stars=900 - i) for i in range(100)]
    page2 = [_repo('org/fresh-page2', stars=350)]
    pages_seen = []

    def fake_gh(path, **params):
        if path == '/search/repositories':
            page = params.get('page', 1)
            pages_seen.append((params['q'], page, params['per_page']))
            return _Resp({'items': page1 if page == 1 else page2})
        if path.endswith('/commits'):
            return _Resp([{}], headers={'Link': '<https://api.github.com/r?page=25>; rel="last"'})
        if path.endswith('/readme'):
            return _Resp(_readme_payload())
        raise AssertionError(path)

    monkeypatch.setattr(dnc, '_gh', fake_gh)
    found = dnc.find_repo(Config({}), posted)
    assert found['full_name'] == 'org/fresh-page2'
    assert pages_seen[0][1:] == (1, 100)
    assert pages_seen[1][1:] == (2, 100)


def test_find_repo_widens_window_when_primary_pool_exhausted(monkeypatch, tmp_path):
    monkeypatch.setattr(dnc, 'CONTROL', tmp_path / 'control.json')
    posted = {'org/already-one', 'org/already-two'}
    primary_items = [
        _repo('org/already-one', stars=1000),
        _repo('org/already-two', stars=800),
        _repo('org/no-license', stars=600, license_id=None),
        _repo('org/no-desc', stars=500, description=''),
        _repo('org/few-commits', stars=450),
    ]
    fallback_items = [_repo('org/few-commits', stars=450), _repo('org/good-fallback', stars=220)]
    queries_seen = []
    commit_calls = []

    def fake_gh(path, **params):
        if path == '/search/repositories':
            queries_seen.append(params['q'])
            if 'stars:>300' in params['q']:
                return _Resp({'items': primary_items})
            return _Resp({'items': fallback_items})
        if path.endswith('/commits'):
            commit_calls.append(path)
            count = 3 if 'few-commits' in path else 18
            return _Resp([{}], headers={'Link': f'<https://api.github.com/r?page={count}>; rel="last"'})
        if path.endswith('/readme'):
            return _Resp(_readme_payload())
        raise AssertionError(path)

    monkeypatch.setattr(dnc, '_gh', fake_gh)
    found = dnc.find_repo(Config({}), posted)
    assert found['full_name'] == 'org/good-fallback'
    assert len(queries_seen) == 2
    assert 'stars:>300' in queries_seen[0]
    assert 'stars:150..300' in queries_seen[1]
    # Duplicate candidate across windows is only checked once.
    assert commit_calls.count('/repos/org/few-commits/commits') == 1


def test_find_repo_raises_clear_error_when_all_windows_exhausted(monkeypatch, tmp_path):
    monkeypatch.setattr(dnc, 'CONTROL', tmp_path / 'control.json')
    posted = {'org/already-posted'}

    def fake_gh(path, **params):
        if path == '/search/repositories':
            return _Resp({'items': [_repo('org/already-posted'), _repo('org/no-licence', license_id=None)]})
        raise AssertionError(path)

    monkeypatch.setattr(dnc, '_gh', fake_gh)
    with pytest.raises(RuntimeError, match='No new repo passed the checks') as exc:
        dnc.find_repo(Config({}), posted)
    assert str(exc.value).count('org/already-posted: already posted') == 1
    assert str(exc.value).count('org/no-licence: no clear licence') == 1


def test_repo_queries_are_disjoint_and_ordered():
    queries = dnc._repo_queries(datetime(2026, 12, 26, 21, 0, tzinfo=timezone.utc), 30, 300)
    assert queries == [
        'created:>2026-11-26 stars:>300 archived:false fork:false',
        'created:>2026-11-26 stars:150..300 archived:false fork:false',
        'created:2026-09-27..2026-11-26 stars:>300 archived:false fork:false',
        'created:2026-09-27..2026-11-26 stars:150..300 archived:false fork:false',
        'created:2026-06-29..2026-09-27 stars:>300 archived:false fork:false',
        'created:2026-06-29..2026-09-27 stars:100..300 archived:false fork:false',
    ]
