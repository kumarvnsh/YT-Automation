"""Routing rules: local Qwen and Antigravity Neon High first, Claude/Codex only when both are out.
Engines are stand-ins: tests must never reach the real Antigravity app."""
import importlib.util
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from src import ai_router as ar


def out(*_args, **_kwargs):
    raise ar.Unavailable('out of quota')


def cloud(prompt):
    return 'cloud report'


def test_research_uses_neon_first():
    with patch.object(ar, 'neon', lambda p, **k: 'neon report'), patch.object(ar, 'qwen', lambda p, **k: 'qwen report'):
        assert ar.research('task', cloud).startswith('neon report')


def test_research_falls_back_to_qwen_then_cloud():
    with patch.object(ar, 'neon', out), patch.object(ar, 'qwen', lambda p, **k: 'qwen report'):
        text = ar.research('task', cloud)
        assert text.startswith('qwen report') and ar.UNVERIFIED in text
    with patch.object(ar, 'neon', out), patch.object(ar, 'qwen', out):
        assert ar.research('task', cloud).startswith('cloud report')


def test_checked_jobs_are_drafted_by_qwen_and_checked_by_neon():
    seen = []
    with patch.object(ar, 'qwen', lambda p, **k: 'draft'), patch.object(ar, 'neon', lambda p, **k: seen.append(p) or 'final'):
        text = ar.checked('assignment', cloud)
    assert text.startswith('final') and ar.UNVERIFIED not in text
    assert '=== DRAFT ===\ndraft' in seen[0] and 'assignment' in seen[0]


def test_checked_jobs_with_one_engine_out():
    with patch.object(ar, 'qwen', lambda p, **k: 'draft'), patch.object(ar, 'neon', out):
        held = ar.checked('assignment', cloud)
    assert held.startswith('draft') and ar.UNVERIFIED in held
    with patch.object(ar, 'qwen', out), patch.object(ar, 'neon', lambda p, **k: 'neon alone'):
        assert ar.checked('assignment', cloud).startswith('neon alone')


def test_claude_and_codex_only_when_both_engines_are_out():
    calls = []
    with patch.object(ar, 'qwen', out), patch.object(ar, 'neon', out):
        assert ar.checked('assignment', lambda p: calls.append(p) or 'cloud').startswith('cloud')
    assert calls == ['assignment']
    with patch.object(ar, 'qwen', lambda p, **k: 'draft'), patch.object(ar, 'neon', lambda p, **k: 'final'):
        ar.checked('assignment', lambda p: calls.append('should not run'))
    assert calls == ['assignment']


def test_all_engines_out_names_the_local_reasons():
    def capped(prompt):
        raise RuntimeError('No AI available: Claude and Codex capped')
    with patch.object(ar, 'qwen', out), patch.object(ar, 'neon', out):
        for job in (ar.research, ar.checked):
            with pytest.raises(RuntimeError) as failure:
                job('task', capped)
            assert 'Claude and Codex capped' in str(failure.value) and '[local: out of quota; out of quota]' in str(failure.value)


def _operator():
    spec = importlib.util.spec_from_file_location('operator_tick_test', Path(__file__).resolve().parents[1] / 'scripts/operator_tick.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_operator_applies_a_neon_patch_in_its_own_clone(tmp_path):
    tick = _operator()
    repo = tmp_path / 'repo'
    repo.mkdir()
    subprocess.run(['git', 'init', '-q'], cwd=repo, check=True)
    (repo / 'app.py').write_text('def total(a, b):\n    return a - b\n', encoding='utf-8')
    subprocess.run(['git', 'add', '-A'], cwd=repo, check=True)
    subprocess.run(['git', '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-qm', 'init'], cwd=repo, check=True)
    reply = ('Fix the sign.\n```diff\ndiff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n'
             ' def total(a, b):\n-    return a - b\n+    return a + b\n```\n'
             '{"status": "fixed", "root_cause": "wrong sign", "summary": "add instead of subtract", "owner_action": ""}')
    with patch.object(tick, 'STATE', tmp_path / 'state'):
        assert tick.apply_patch(repo, reply) == ''
        assert 'a + b' in (repo / 'app.py').read_text(encoding='utf-8')
        assert tick.apply_patch(repo, 'no diff here') == 'no diff in the reply'


def test_operator_uses_claude_code_only_when_qwen_and_neon_are_out(tmp_path):
    tick = _operator()
    with patch.object(tick, 'ask_neon', out), patch.object(tick, 'ask_claude', lambda *a: ({'status': 'fixed'}, 1.5)):
        assert tick.ask_fixer('issue', tmp_path, 'histold') == ({'status': 'fixed'}, 1.5)
    with patch.object(tick, 'ask_neon', lambda *a: {'status': 'no_code_fix'}), \
            patch.object(tick, 'ask_claude', lambda *a: pytest.fail('Claude Code must not run')):
        assert tick.ask_fixer('issue', tmp_path, 'histold') == ({'status': 'no_code_fix'}, None)


def test_the_checker_sees_the_whole_assignment():
    long_prompt = 'instructions ' * 15000 + 'EVIDENCE-END\nASSIGNMENT: verify all platforms'
    assert 'EVIDENCE-END' in ar.check_prompt(long_prompt, 'draft')
    assert long_prompt in ar.check_prompt(long_prompt, 'draft')
