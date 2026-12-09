import json
import sqlite3
from datetime import datetime, timezone

import pytest

from src import antigravity_ai, bot_findings
from src import telegram_antigravity as ag
from src.bot_workspace import Workspace


def _setup_workspace(tmp_path):
    workspace = tmp_path / 'workspace'
    operator_dir = tmp_path / 'operator'
    control_dir = tmp_path / 'control'
    workspace.mkdir(parents=True, exist_ok=True)
    operator_dir.mkdir(parents=True, exist_ok=True)
    control_dir.mkdir(parents=True, exist_ok=True)
    return workspace, operator_dir, control_dir


def _sample_question(channel='histold', qid='a' * 32):
    return {
        'id': qid,
        'channel': channel,
        'status': 'pending',
        'selected': None,
        'version': '1796556301.5',
        'proposal': {
            'key': 'hook-style-test',
            'title': 'Test tighter opening hooks?',
            'summary': 'Compare 3-second cold opens against title-card opens.',
            'evidence': 'Last 10 shorts with cold opens averaged 1.8x 72h views.',
            'success_metric': 'Median 72h YouTube views over 14 uploads.',
            'options': [
                {
                    'id': 'cold-open',
                    'label': 'Try cold opens',
                    'plan': 'Run a 7-day cold-open trial on the growth lane.',
                    'tradeoff': 'Slightly less branding in the first two seconds.',
                },
                {
                    'id': 'keep-current',
                    'label': 'Keep current style',
                    'plan': 'Keep existing title cards and wait for larger sample.',
                    'tradeoff': 'Slower learning.',
                },
            ],
        },
    }


def _sample_problem(key='upload-timeout', state='confirming', title='YouTube upload timed out'):
    return {
        'key': key,
        'title': title,
        'plain': 'Today upload timed out before finishing.',
        'evidence': 'scheduler.log shows HTTP 504 on upload step.',
        'streak': 1,
        'first_seen': '2026-12-08T10:00:00+00:00',
        'last_seen': '2026-12-08T11:00:00+00:00',
        'fix': {'state': state, 'label': 'Spotted once. Checking again within the hour.'},
    }


# ---------------------------------------------------------------- pause logic

def test_pause_flags_distinguish_operator_and_ag_pause(tmp_path):
    _, operator_dir, control_dir = _setup_workspace(tmp_path)

    assert ag.is_paused(control_dir, operator_dir) is False

    # Antigravity pause only
    ag.set_paused(control_dir, True)
    assert (control_dir / 'telegram-ag-pause').is_file()
    assert ag.is_paused(control_dir, operator_dir) is True

    # Resume clears Antigravity pause
    ag.set_paused(control_dir, False)
    assert not (control_dir / 'telegram-ag-pause').exists()
    assert ag.is_paused(control_dir, operator_dir) is False

    # Operator PAUSE kill-switch pauses autopilot even when ag-pause is off
    (operator_dir / 'PAUSE').write_text('manual pause', encoding='utf-8')
    assert ag.is_paused(control_dir, operator_dir) is True

    # Removing ag-pause does NOT remove operator PAUSE
    ag.set_paused(control_dir, False)
    assert ag.is_paused(control_dir, operator_dir) is True
    (operator_dir / 'PAUSE').unlink()
    assert ag.is_paused(control_dir, operator_dir) is False


# ---------------------------------------------------------------- StateStore

def test_state_store_persistence_dedup_and_event_cap(tmp_path):
    _, _, control_dir = _setup_workspace(tmp_path)

    store = ag.StateStore(control_dir)
    assert store.has('decision:1:1.0') is False
    assert store.recent_events() == []

    for i in range(65):
        store.mark(f'key:{i}', 'fixed', summary=f'Handled item {i}', channel='histold')

    # Reload from disk in a fresh instance to verify persistence
    reloaded = ag.StateStore(control_dir)
    assert reloaded.has('key:0') is True
    assert reloaded.has('key:64') is True
    assert reloaded.has('key:999') is False

    # Events list is capped at 50 and returned newest-first
    all_events = reloaded.recent_events(limit=100)
    assert len(all_events) == 50
    assert all_events[0]['key'] == 'key:64'
    assert all_events[-1]['key'] == 'key:15'
    assert len(reloaded.recent_events(limit=5)) == 5
    assert reloaded.recent_events(limit=0) == []


def test_state_store_recovers_from_corrupt_json(tmp_path):
    _, _, control_dir = _setup_workspace(tmp_path)
    (control_dir / 'telegram-ag-state.json').write_text('{not valid json', encoding='utf-8')

    store = ag.StateStore(control_dir)
    assert store.has('anything') is False
    assert store.recent_events() == []
    store.mark('ok:1', 'chosen', 'Recovered cleanly', 'shotsnip')
    assert store.has('ok:1') is True


# ---------------------------------------------------------------- status_summary

def test_status_summary_html_escaping_pause_modes_and_models(tmp_path, monkeypatch):
    _, operator_dir, control_dir = _setup_workspace(tmp_path)

    store = ag.StateStore(control_dir)
    store.mark('p1', 'fixed', summary='Fixed <script>alert(1)</script> & retry', channel='debugandchill')

    monkeypatch.setattr(
        antigravity_ai,
        'models',
        lambda fresh=False: {
            'gemini-4-neon-high': {'enum': 1, 'left': 0.82, 'reset': None, 'disabled': False},
            'claude-sonnet-5-5-high': {'enum': 2, 'left': 0.0, 'reset': '2026-12-09T10:00:00Z', 'disabled': False},
            'claude-opus-5-5-high': {'enum': 3, 'left': 0.5, 'reset': None, 'disabled': True},
        },
    )

    html_on = ag.status_summary(control_dir, operator_dir)
    assert '<b>ON</b>' in html_on
    assert 'Gemini Neon 82%' in html_on
    assert 'Claude Sonnet 0%' in html_on
    assert 'Claude Opus disabled' in html_on
    assert '&lt;script&gt;alert(1)&lt;/script&gt; &amp; retry' in html_on
    assert '<script>' not in html_on
    assert 'Debug and Chill' in html_on

    # Operator pause vs AG pause distinction
    (operator_dir / 'PAUSE').write_text('paused', encoding='utf-8')
    html_op = ag.status_summary(control_dir, operator_dir)
    assert 'Operator PAUSE' in html_op

    (operator_dir / 'PAUSE').unlink()
    ag.set_paused(control_dir, True)
    html_ag = ag.status_summary(control_dir, operator_dir)
    assert 'autopilot paused' in html_ag

    # Both paused
    (operator_dir / 'PAUSE').write_text('paused', encoding='utf-8')
    html_both = ag.status_summary(control_dir, operator_dir)
    assert 'Operator PAUSE + autopilot pause' in html_both


def test_status_summary_handles_antigravity_error_safely(tmp_path, monkeypatch):
    _, operator_dir, control_dir = _setup_workspace(tmp_path)

    def broken_models(fresh=False):
        raise antigravity_ai.Unavailable('Antigravity <closed> & offline')

    monkeypatch.setattr(antigravity_ai, 'models', broken_models)
    html = ag.status_summary(control_dir, operator_dir)
    assert 'unavailable' in html
    assert '&lt;closed&gt; &amp; offline' in html
    assert '<closed>' not in html


# ---------------------------------------------------------------- build_context

def test_build_context_missing_files_does_not_raise(tmp_path):
    workspace = tmp_path / 'does-not-exist-ws'
    operator_dir = tmp_path / 'does-not-exist-op'

    ctx = ag.build_context(workspace, operator_dir)
    assert 'Histold (histold)' in ctx
    assert 'Shotsnip (shotsnip)' in ctx
    assert 'Debug and Chill (debugandchill)' in ctx

    with pytest.raises(ValueError):
        ag.build_context(workspace, operator_dir, channel='unknown')


def test_build_context_reads_all_3_channels_db_problems_and_ledger(tmp_path):
    workspace, operator_dir, _ = _setup_workspace(tmp_path)
    now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)

    # Seed problems across all 3 channels
    for ch in ('histold', 'shotsnip', 'debugandchill'):
        bot_findings.record(
            workspace,
            ch,
            'operations',
            f'task-{ch}',
            {
                'active_failures': [{
                    'key': f'{ch}-issue',
                    'title': f'Active fault on {ch}',
                    'plain': f'Plain fault description for {ch}',
                    'evidence': f'Evidence for {ch}',
                }],
                'suspect_metrics': [],
            },
            now=now,
        )

    # Seed Bot Office tasks.sqlite (notes, pending + chosen decisions, completed report)
    w = Workspace(workspace)
    w.memory({'bot': 'histold', 'channel': 'histold', 'text': 'Prefer 45-second narrative shorts.'})
    w.memory({'bot': 'shotsnip', 'channel': 'shotsnip', 'text': 'Focus on cute animal clips.'})
    w.memory({'bot': 'debugandchill', 'channel': 'debugandchill', 'text': 'Keep memes crisp and original.'})

    tid = w.enqueue({'bot': 'debugandchill', 'channel': 'debugandchill'})
    w.update(tid, status='completed', result='Findings: Dev tip reels earned 2x saves this week.')

    q_tid = w.enqueue({'bot': 'shotsnip', 'channel': 'shotsnip'})
    w.record_decisions(w.task(q_tid), [{
        'key': 'slot-test',
        'title': 'Pin evening slot?',
        'summary': 'Evening uploads outperform morning.',
        'evidence': 'Matched-age views up 40%.',
        'success_metric': '72h median views.',
        'options': [
            {'id': 'pin', 'label': 'Pin 8pm slot', 'plan': 'Schedule daily at 8pm.'},
            {'id': 'keep', 'label': 'Keep current', 'plan': 'Do not change slots.'},
        ],
    }])

    # Seed operator ledger
    (operator_dir / 'ledger.json').write_text(json.dumps({
        'entries': [
            {
                'at': '2026-12-08T11:30:00Z',
                'channel': 'debugandchill',
                'kind': 'fix_attempt',
                'status': 'deployed',
                'issue': 'abc123',
                'summary': 'Fixed reel font fallback',
            }
        ]
    }), encoding='utf-8')

    full_ctx = ag.build_context(workspace, operator_dir)
    assert 'histold-issue' in full_ctx
    assert 'shotsnip-issue' in full_ctx
    assert 'debugandchill-issue' in full_ctx
    assert 'Prefer 45-second narrative shorts.' in full_ctx
    assert 'Focus on cute animal clips.' in full_ctx
    assert 'Keep memes crisp and original.' in full_ctx
    assert 'Dev tip reels earned 2x saves this week.' in full_ctx
    assert 'Pin evening slot?' in full_ctx
    assert 'Fixed reel font fallback' in full_ctx

    # Single-channel filter keeps focus on that channel
    dnc_ctx = ag.build_context(workspace, operator_dir, channel='debugandchill')
    assert 'debugandchill-issue' in dnc_ctx
    assert 'Keep memes crisp and original.' in dnc_ctx
    assert 'histold-issue' not in dnc_ctx
    assert 'shotsnip-issue' not in dnc_ctx


# ---------------------------------------------------------------- ask_antigravity

def test_ask_antigravity_mock_and_model_fallback_order(monkeypatch):
    # ask_fn short-circuits directly
    reply, model = ag.ask_antigravity('hello', ask_fn=lambda p: f'echo:{p}')
    assert reply == 'echo:hello'
    assert model == 'mock'

    # Model fallback order: first not ready, second fails, third succeeds
    seen_ready = []
    seen_text = []

    def fake_ready(m):
        seen_ready.append(m)
        return m != 'gemini-4-neon-high'

    def fake_text(prompt, m, timeout=180):
        seen_text.append((m, timeout))
        if m == 'claude-sonnet-5-5-high':
            raise antigravity_ai.Unavailable('quota exhausted')
        return '  answer from opus  '

    monkeypatch.setattr(antigravity_ai, 'ready', fake_ready)
    monkeypatch.setattr(antigravity_ai, 'text', fake_text)

    reply, model = ag.ask_antigravity('test prompt', timeout=45)
    assert reply == 'answer from opus'
    assert model == 'claude-opus-5-5-high'
    assert seen_ready == list(ag.MODELS)
    assert seen_text == [('claude-sonnet-5-5-high', 45), ('claude-opus-5-5-high', 45)]


def test_ask_antigravity_raises_when_all_models_unavailable(monkeypatch):
    monkeypatch.setattr(antigravity_ai, 'ready', lambda m: False)
    with pytest.raises(RuntimeError, match='No Antigravity model'):
        ag.ask_antigravity('hello')


# ---------------------------------------------------------------- decide_question

@pytest.mark.parametrize('channel', ['histold', 'shotsnip', 'debugandchill'])
def test_decide_question_valid_choice_across_all_channels(tmp_path, channel):
    workspace, operator_dir, _ = _setup_workspace(tmp_path)
    question = _sample_question(channel=channel)

    fenced = 'Sure, here is the decision:\n```json\n{"action": "choose", "option_id": "cold-open", "reason": "Cold opens beat title cards by 1.8x in recent data."}\n```'
    verdict = ag.decide_question(question, workspace, operator_dir, ask_fn=lambda p: fenced)

    assert verdict['action'] == 'choose'
    assert verdict['option_id'] == 'cold-open'
    assert '1.8x' in verdict['reason']
    assert verdict['model'] == 'mock'


def test_decide_question_explicit_escalate_keeps_model(tmp_path):
    workspace, operator_dir, _ = _setup_workspace(tmp_path)
    question = _sample_question('shotsnip')

    raw = json.dumps({'action': 'escalate', 'option_id': None, 'reason': 'Needs owner judgment on channel branding.'})
    verdict = ag.decide_question(question, workspace, operator_dir, ask_fn=lambda p: raw)

    assert verdict == {
        'action': 'escalate',
        'option_id': None,
        'reason': 'Needs owner judgment on channel branding.',
        'model': 'mock',
    }


def test_decide_question_rejects_unknown_option_id_and_invalid_json(tmp_path):
    workspace, operator_dir, _ = _setup_workspace(tmp_path)
    question = _sample_question('histold')

    # Unknown option_id -> fail safe to escalate with model=None
    bad_option = json.dumps({'action': 'choose', 'option_id': 'invented-option', 'reason': 'Hallucinated option.'})
    v1 = ag.decide_question(question, workspace, operator_dir, ask_fn=lambda p: bad_option)
    assert v1['action'] == 'escalate'
    assert v1['option_id'] is None
    assert v1['model'] is None

    # Non-JSON garbage -> fail safe to escalate with model=None
    v2 = ag.decide_question(question, workspace, operator_dir, ask_fn=lambda p: 'I think option A is nice!')
    assert v2['action'] == 'escalate'
    assert v2['option_id'] is None
    assert v2['model'] is None

    # Unsupported action -> fail safe to escalate with model=None
    bad_action = json.dumps({'action': 'run_shell', 'option_id': 'cold-open', 'reason': 'nope'})
    v3 = ag.decide_question(question, workspace, operator_dir, ask_fn=lambda p: bad_action)
    assert v3['action'] == 'escalate'
    assert v3['option_id'] is None
    assert v3['model'] is None

    # Antigravity offline -> fail safe to escalate with model=None
    def offline(_prompt):
        raise RuntimeError('Antigravity is closed')

    v4 = ag.decide_question(question, workspace, operator_dir, ask_fn=offline)
    assert v4['action'] == 'escalate'
    assert v4['option_id'] is None
    assert v4['model'] is None


# ---------------------------------------------------------------- triage_problem

@pytest.mark.parametrize('channel', ['histold', 'shotsnip', 'debugandchill'])
@pytest.mark.parametrize('action', ['fix', 'dismiss', 'escalate'])
def test_triage_problem_valid_actions_across_all_channels(tmp_path, channel, action):
    workspace, operator_dir, _ = _setup_workspace(tmp_path)
    problem = _sample_problem()

    raw = f'```json\n{{"action": "{action}", "reason": "Clear verdict for {channel}."}}\n```'
    verdict = ag.triage_problem(channel, problem, workspace, operator_dir, ask_fn=lambda p: raw)

    assert verdict['action'] == action
    assert channel in verdict['reason']
    assert verdict['model'] == 'mock'


def test_triage_problem_enforces_channel_and_escalated_safety_guard(tmp_path):
    workspace, operator_dir, _ = _setup_workspace(tmp_path)

    # Invalid channel raises ValueError
    with pytest.raises(ValueError):
        ag.triage_problem('invalid_channel', _sample_problem(), workspace, operator_dir, ask_fn=lambda p: '{}')

    # Already-escalated problem ALWAYS returns escalate without even invoking the model
    called = []

    def should_not_be_called(prompt):
        called.append(prompt)
        return json.dumps({'action': 'dismiss', 'reason': 'Should never run.'})

    escalated_problem = _sample_problem(state='escalated')
    verdict = ag.triage_problem('debugandchill', escalated_problem, workspace, operator_dir, ask_fn=should_not_be_called)
    assert verdict['action'] == 'escalate'
    assert verdict['model'] is None
    assert called == []


def test_triage_problem_fails_safe_on_bad_output_or_offline(tmp_path):
    workspace, operator_dir, _ = _setup_workspace(tmp_path)
    problem = _sample_problem()

    # Disallowed action
    v1 = ag.triage_problem(
        'histold',
        problem,
        workspace,
        operator_dir,
        ask_fn=lambda p: json.dumps({'action': 'delete_everything', 'reason': 'bad'}),
    )
    assert v1['action'] == 'escalate' and v1['model'] is None

    # Unparseable output
    v2 = ag.triage_problem('shotsnip', problem, workspace, operator_dir, ask_fn=lambda p: 'not json at all')
    assert v2['action'] == 'escalate' and v2['model'] is None

    # Offline Antigravity
    def offline(_prompt):
        raise antigravity_ai.Unavailable('closed')

    v3 = ag.triage_problem('debugandchill', problem, workspace, operator_dir, ask_fn=offline)
    assert v3['action'] == 'escalate' and v3['model'] is None


# ---------------------------------------------------------------- answer_chat

def test_answer_chat_memory_capped_at_4_and_allowlists_offers(tmp_path):
    workspace, operator_dir, control_dir = _setup_workspace(tmp_path)
    seen_prompts = []

    def fake_ask(prompt):
        seen_prompts.append(prompt)
        return json.dumps({
            'reply': f'Reply #{len(seen_prompts)}: All 3 channels checked.',
            'suggestions': [
                {'action': 'operator_run'},
                {'action': 'review', 'channel': 'debugandchill'},
                {'action': 'restart_dashboard'},
                # Disallowed or invalid offers must be stripped silently
                {'action': 'admin', 'name': 'ping'},
                {'action': 'fix_problem', 'channel': 'histold', 'key': 'foo'},
                {'action': 'review', 'channel': 'bogus_channel'},
                {'action': 'shell', 'cmd': 'rm -rf /'},
            ],
        })

    for i in range(6):
        reply, offers = ag.answer_chat(
            f'Question {i + 1}: how are Histold, Shotsnip, and Debug and Chill?',
            workspace,
            operator_dir,
            control_dir,
            ask_fn=fake_ask,
        )
        assert f'Reply #{i + 1}' in reply
        assert [a for a, _, _ in offers] == ['operator_run', 'review', 'restart_dashboard']
        assert offers[1][1] == {'channel': 'debugandchill'}

    # Chat history on disk keeps only the last 4 turns
    saved = json.loads((control_dir / 'telegram-ag-chat.json').read_text(encoding='utf-8'))
    assert len(saved) == 4
    assert saved[0]['user'].startswith('Question 3:')
    assert saved[-1]['user'].startswith('Question 6:')

    # Prompt on turn 6 included prior chat turns (turns 2..5), not turn 1
    assert 'Question 5:' in seen_prompts[-1]
    assert 'Question 1:' not in seen_prompts[-1]


def test_answer_chat_plain_text_fallback_and_offline_message(tmp_path):
    workspace, operator_dir, control_dir = _setup_workspace(tmp_path)

    # Plain-text response (non-JSON) is returned cleanly with no offers
    reply, offers = ag.answer_chat(
        'Any open problems on Shotsnip?',
        workspace,
        operator_dir,
        control_dir,
        ask_fn=lambda p: 'Shotsnip has no open problems right now.',
    )
    assert reply == 'Shotsnip has no open problems right now.'
    assert offers == []

    # Offline response returns helpful message mentioning /status or /problems and does not pollute history
    def offline(_prompt):
        raise RuntimeError('No Antigravity model is ready/available')

    reply2, offers2 = ag.answer_chat(
        'Check Histold stats',
        workspace,
        operator_dir,
        control_dir,
        ask_fn=offline,
    )
    assert 'Antigravity' in reply2
    assert '/status' in reply2 and '/problems' in reply2
    assert offers2 == []

    saved = json.loads((control_dir / 'telegram-ag-chat.json').read_text(encoding='utf-8'))
    assert len(saved) == 1
    assert saved[0]['user'] == 'Any open problems on Shotsnip?'
