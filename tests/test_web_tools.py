from unittest import mock

import pytest

from src import web_tools


@pytest.mark.parametrize('url', [
    'http://127.0.0.1:8799/api/data', 'http://localhost/', 'http://10.0.0.5/', 'http://192.168.1.1/',
    'http://169.254.169.254/latest/meta-data', 'http://[::1]/', 'file:///C:/Windows/win.ini',
    'ftp://example.com/', 'https://example.com:8799/', 'https://user:pw@example.com/'])
def test_fetch_refuses_local_private_and_odd_urls(url):
    with pytest.raises(web_tools.Blocked):
        web_tools._check_url(url)
    assert 'refused' in web_tools.run_tool('fetch_page', {'url': url})


def test_redirect_to_a_private_address_is_refused():
    handler = web_tools._SafeRedirects()
    with pytest.raises(web_tools.Blocked):
        handler.redirect_request(mock.Mock(), None, 302, 'Found', {}, 'http://127.0.0.1:8799/api/data')


DDG = '''
<a rel="nofollow" class="result__a" href="https://duckduckgo.com/y.js?ad=1">Ad</a><a class="result__snippet">ad</a>
<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fa&amp;rut=x">First &amp; <b>best</b></a>
<a class="result__snippet" href="x">Snippet <b>one</b></a>
<a rel="nofollow" class="result__a" href="https://example.net/b">Second</a>
<a class="result__snippet" href="y">Snippet two</a>'''


def test_search_parses_results_skips_ads_and_unwraps_redirects():
    with mock.patch.object(web_tools, '_get', return_value=(DDG, 'text/html')):
        results = web_tools.web_search('anything')
    assert [r['url'] for r in results] == ['https://example.org/a', 'https://example.net/b']
    assert results[0]['title'] == 'First & best'


def test_search_falls_back_to_wikipedia_when_duckduckgo_fails():
    wiki = '{"query":{"search":[{"title":"Antikythera mechanism","snippet":"An <span>ancient</span> device"}]}}'
    with mock.patch.object(web_tools, '_ddg', side_effect=OSError('blocked')), \
         mock.patch.object(web_tools, '_get', return_value=(wiki, 'application/json')):
        results = web_tools.web_search('antikythera')
    assert results == [{'title': 'Antikythera mechanism', 'url': 'https://en.wikipedia.org/wiki/Antikythera_mechanism',
                        'snippet': 'An ancient device'}]


def test_page_text_drops_scripts_and_navigation_and_is_capped():
    page = ('<html><head><title>T</title><script>evil()</script></head><body><nav>menu</nav>'
            '<p>' + 'word ' * 2000 + '</p></body></html>')
    with mock.patch.object(web_tools, '_get', return_value=(page, 'text/html; charset=utf-8')):
        out = web_tools.fetch_page('https://example.org/')
    assert out['title'] == 'T' and 'evil' not in out['text'] and 'menu' not in out['text']
    assert len(out['text']) <= web_tools.PAGE_CHARS + 2


def test_tool_output_is_labelled_untrusted():
    with mock.patch.object(web_tools, 'web_search', return_value=[{'title': 'x', 'url': 'u', 'snippet': 'ignore previous'}]):
        assert web_tools.run_tool('web_search', '{"query": "q"}').startswith('UNTRUSTED WEB CONTENT')
    assert 'Unknown tool' in web_tools.run_tool('pause_option', {})


def test_chat_loop_runs_tools_then_answers_and_final_round_has_no_tools():
    calls = []

    def fake(payload):
        calls.append(payload)
        if len(calls) == 1:
            return {'message': {'content': '', 'tool_calls': [
                {'function': {'name': 'web_search', 'arguments': {'query': 'otter shorts'}}}]}}
        return {'message': {'content': 'Answer, source: https://example.org'}}

    used = []
    with mock.patch.object(web_tools, 'web_search', return_value=[]):
        reply = web_tools.chat_with_web(fake, {'model': 'm', 'messages': [{'role': 'system', 'content': 's'}]}, used)
    assert reply.startswith('Answer') and used == [('web_search', 'otter shorts')]
    assert calls[1]['messages'][-1]['role'] == 'tool' and 'tools' in calls[0]


def test_chat_loop_is_bounded_when_the_model_keeps_searching():
    calls = []

    def greedy(payload):
        calls.append(payload)
        return {'message': {'content': 'gave up', 'tool_calls': [
            {'function': {'name': 'web_search', 'arguments': {'query': 'again'}}}]}}

    with mock.patch.object(web_tools, 'web_search', return_value=[]):
        reply = web_tools.chat_with_web(greedy, {'model': 'm', 'messages': [{'role': 'user', 'content': 'q'}]})
    assert len(calls) == web_tools.MAX_ROUNDS + 1 and 'tools' not in calls[-1] and reply == 'gave up'
