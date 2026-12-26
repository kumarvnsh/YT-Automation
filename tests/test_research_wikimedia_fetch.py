from unittest import mock

import requests

from src import research

PAGE = '<html><body><p>' + 'The first hard drive stored five megabytes. ' * 10 + '</p></body></html>'


class _Resp:
    def __init__(self, code, headers=None):
        self.status_code = code
        self.headers = {'Content-Type': 'text/html; charset=utf-8', **(headers or {})}
        self.encoding = 'utf-8'

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)

    def iter_content(self, size):
        yield PAGE.encode()


def test_wikipedia_gets_named_client_header():
    assert 'github.com' in research._fetch_headers('https://en.wikipedia.org/wiki/X')['User-Agent']
    assert research._fetch_headers('https://www.computerhistory.org/x') is research.FETCH_HEADERS
    assert research._fetch_headers('https://notwikipedia.org/x') is research.FETCH_HEADERS


def test_one_polite_retry_after_429():
    calls = [_Resp(429, {'Retry-After': '3'}), _Resp(200)]
    with mock.patch.object(research, '_authority', return_value=True), \
         mock.patch.object(research, '_ipv4_get', side_effect=calls) as get, \
         mock.patch.object(research.time, 'sleep') as sleep:
        page = research._fetch_page(object(), 'https://en.wikipedia.org/wiki/Hard_disk_drive', limit=None)
    assert 'five megabytes' in page['cited_text']
    assert get.call_count == 2
    sleep.assert_called_once_with(3.0)


def test_second_429_fails():
    with mock.patch.object(research, '_authority', return_value=True), \
         mock.patch.object(research, '_ipv4_get', side_effect=[_Resp(429), _Resp(429)]), \
         mock.patch.object(research.time, 'sleep'):
        try:
            research._fetch_page(object(), 'https://en.wikipedia.org/wiki/X')
        except requests.HTTPError as exc:
            assert research.fetch_error(exc) == '(HTTPError) 429'
        else:
            raise AssertionError('expected HTTPError')
