import io
import json
from pathlib import Path
from unittest import mock

import pytest

from src import studio_mcp
from src.ai_providers import LimitError, Providers


def make_paths(tmp: Path) -> studio_mcp.Paths:
    home, shot, dnc = tmp / 'histold', tmp / 'shotsnip', tmp / 'dnc'
    (home / 'control').mkdir(parents=True)
    (shot / 'work' / 'scheduler').mkdir(parents=True)
    (shot / 'work' / 'dashboard').mkdir(parents=True)
    dnc.mkdir()
    (shot / 'work' / 'scheduler' / 'state.json').write_text(json.dumps({
        'phase': 'idle', 'last_upload_at': 1, 'uploads': [{'status': 'uploaded', 'video_id': 'v1', 'secret_field': 'x'}]}))
    (shot / 'token.json').write_text(json.dumps({'token': 'ya29.' + 'a' * 40, 'refresh_token': '1//' + 'b' * 40}))
    (dnc / 'queue.json').write_text(json.dumps([{'id': 'p1', 'format': 'reel', 'status': 'posted', 'facebook_id': '9',
                                                 'instagram_story_id': '7', 'access_token': 'EAA' + 'c' * 40}]))
    (home / 'dashboard-server.err').write_text('ok\nTraceback boom\nfetch https://graph.facebook.com/x?access_token=EAA'
                                               + 'd' * 40 + '\n')
    return studio_mcp.Paths(data_root=home / 'YT-Automation', home=home, shotsnip=shot, dnc_posts=dnc)


def call(paths, name, args=None):
    reply = studio_mcp.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                               'params': {'name': name, 'arguments': args or {}}}, paths)
    return reply['result']


def test_handshake_and_tool_list_are_read_only(tmp_path):
    paths = make_paths(tmp_path)
    init = studio_mcp.handle({'jsonrpc': '2.0', 'id': 0, 'method': 'initialize',
                              'params': {'protocolVersion': '2025-03-26', 'capabilities': {}}}, paths)
    assert init['result']['protocolVersion'] == '2025-03-26'
    assert studio_mcp.handle({'jsonrpc': '2.0', 'method': 'notifications/initialized'}, paths) is None
    tools = studio_mcp.handle({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}, paths)['result']['tools']
    assert {t['name'] for t in tools} == {'overview', 'histold_status', 'shotsnip_status', 'debugandchill_status',
                                          'login_status', 'read_log'}
    assert all(t['annotations']['readOnlyHint'] and 'run' not in t for t in tools)
    assert studio_mcp.handle({'jsonrpc': '2.0', 'id': 3, 'method': 'resources/write'}, paths)['error']['code'] == -32601


def test_serve_speaks_newline_json(tmp_path):
    paths = make_paths(tmp_path)
    out = io.StringIO()
    studio_mcp.serve(paths, io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\nnot json\n'), out)
    lines = [json.loads(x) for x in out.getvalue().splitlines()]
    assert lines[0] == {'jsonrpc': '2.0', 'id': 1, 'result': {}}
    assert lines[1]['error']['code'] == -32700


def test_login_status_never_reads_token_contents(tmp_path):
    paths = make_paths(tmp_path)
    text = call(paths, 'login_status')['content'][0]['text']
    assert 'ya29' not in text and '1//' not in text
    assert json.loads(text)['shotsnip_youtube_token']['present'] is True


def test_logs_are_allow_listed_and_redacted(tmp_path):
    paths = make_paths(tmp_path)
    result = call(paths, 'read_log', {'name': 'dashboard_errors', 'contains': 'token'})
    text = result['content'][0]['text']
    assert 'EAA' not in text and '[redacted]' in text and 'boom' not in text
    for bad in ('../../secrets/token.json', 'C:/Windows/win.ini'):
        assert call(paths, 'read_log', {'name': bad})['isError'] is True


def test_channel_tools_pick_fields_and_redact(tmp_path):
    paths = make_paths(tmp_path)
    shot = json.loads(call(paths, 'shotsnip_status')['content'][0]['text'])
    assert shot['uploads'] == [{'status': 'uploaded', 'video_id': 'v1', 'title': None, 'rejection_reason': None,
                                'started_at': None, 'finished_at': None, 'facebook': None, 'instagram': None}]
    dnc = call(paths, 'debugandchill_status')['content'][0]['text']
    assert 'EAA' not in dnc and json.loads(dnc)['posts'][0]['stories'] == {'facebook': False, 'instagram': True}


def test_overview_survives_a_broken_brand(tmp_path):
    paths = make_paths(tmp_path)
    with mock.patch.object(studio_mcp, 'histold_status', side_effect=RuntimeError('no exports')):
        data = json.loads(call(paths, 'overview')['content'][0]['text'])
    assert 'no exports' in data['histold']['error']
    assert data['shotsnip']['pipeline']['phase'] == 'idle'
    assert data['logs']['dashboard_errors']['present'] is True


@pytest.mark.parametrize('secret', ['EAA' + 'x' * 30, 'ya29.' + 'y' * 30, 'sk-ant-' + 'z' * 30, 'ghp_' + 'q' * 36,
                                    '123456789:' + 'A' * 35, 'Bearer abcdefghijklmnop'])
def test_redact_masks_known_secret_shapes(secret):
    assert secret not in studio_mcp.redact(f'before {secret} after')


def test_launch_configs():
    spec = studio_mcp.launch_spec(r'D:\histold\YT-Automation\.venv\Scripts\python.exe', Path(r'D:\histold\YT-Automation'),
                                  Path(r'D:\histold'))
    cfg = studio_mcp.claude_config(spec)['mcpServers']['studio']
    assert cfg['args'][:2] == ['-m', 'src.studio_mcp'] and cfg['command'].endswith('python.exe')
    flags = studio_mcp.codex_overrides(spec)
    assert flags.count('-c') == 7
    assert 'mcp_servers.studio.default_tools_approval_mode="approve"' in flags
    assert any(f.startswith('mcp_servers.studio.command="D:\\\\histold') for f in flags)


class Done:
    def __init__(self, stdout='', stderr='', returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


def providers(tmp_path):
    p = Providers(tmp_path / 'ai.json', sandbox=tmp_path)
    p._claude_flags = {'--tools', '--strict-mcp-config', '--mcp-config', '--setting-sources', '--no-session-persistence'}
    return p


def test_claude_gets_only_the_studio_server_when_enabled(tmp_path):
    p = providers(tmp_path)
    p.studio_mcp = studio_mcp.launch_spec('python', tmp_path, tmp_path)
    seen = []
    with mock.patch('src.ai_providers.find_claude', return_value='claude'), \
            mock.patch.object(p, '_run', side_effect=lambda cmd, prompt, timeout=150: seen.append((cmd, prompt)) or
                              Done(json.dumps({'result': 'All good'}))):
        assert p._ask('claude', 'SYS', [{'role': 'user', 'content': 'is shotsnip ok?'}]) == 'All good'
    cmd, prompt = seen[0]
    assert cmd[cmd.index('--tools') + 1] == '' and cmd[cmd.index('--allowedTools') + 1] == 'mcp__studio'
    assert '--strict-mcp-config' in cmd and cmd[cmd.index('--max-turns') + 1] == '8'
    assert json.loads(Path(cmd[cmd.index('--mcp-config') + 1]).read_text())['mcpServers']['studio']
    assert 'read-only "studio" tools' in prompt


def test_tool_failure_falls_back_to_plain_answer_but_limits_do_not(tmp_path):
    p = providers(tmp_path)
    p.studio_mcp = studio_mcp.launch_spec('python', tmp_path, tmp_path)
    calls = []

    def fake(prompt, tools=False):
        calls.append(tools)
        if tools:
            raise RuntimeError('mcp server failed to start')
        return 'plain'
    with mock.patch.object(p, '_claude', side_effect=fake):
        assert p._ask('claude', 'SYS', []) == 'plain'
    assert calls == [True, False]
    with mock.patch.object(p, '_claude', side_effect=LimitError('usage limit')):
        with pytest.raises(LimitError):
            p._ask('claude', 'SYS', [])


def test_without_studio_mcp_nothing_changes(tmp_path):
    p = providers(tmp_path)
    seen = []
    with mock.patch('src.ai_providers.find_claude', return_value='claude'), \
            mock.patch.object(p, '_run', side_effect=lambda cmd, prompt, timeout=150: seen.append((cmd, prompt)) or
                              Done(json.dumps({'result': 'ok'}))):
        p._ask('claude', 'SYS', [])
    cmd, prompt = seen[0]
    assert '--mcp-config' not in cmd and cmd[cmd.index('--max-turns') + 1] == '1'
    assert 'answer only from DATA above' in prompt
