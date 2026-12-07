import json
import threading
import time
from datetime import datetime, timezone

import pytest

from src import bot_findings as bf
from src import telegram_control as tc

OWNER = 111222333
TOKEN = '123456789:' + 'A' * 35


class FakeTelegram:
    def __init__(self):
        self.sent, self.answers, self.edits, self.cleared, self.photos = [], [], [], [], []

    def send(self, chat_id, text, buttons=None, html=False, keyboard=None, reply_to=None):
        self.sent.append((chat_id, text, buttons))
        self.reply_to = reply_to
        return {'message_id': len(self.sent), 'chat': {'id': chat_id}}

    def send_photo(self, chat_id, path, caption, buttons=None, html=False):
        self.photos.append((path, caption, buttons))

    def clear_buttons(self, chat_id, message_id):
        self.cleared.append(message_id)

    def answer(self, callback_id, text=''):
        self.answers.append(text)

    def edit(self, chat_id, message_id, text):
        self.edits.append(text)


def controller(tmp_path, owner=OWNER, **config):
    paths = {k: tmp_path / k for k in ('control', 'admin', 'operator', 'workspace')}
    cfg = {'token': TOKEN, **({'owner_id': owner} if owner else {}), **config}
    (tmp_path / 'telegram.json').write_text(json.dumps(cfg))
    c = tc.Controller(FakeTelegram(), cfg, config_path=tmp_path / 'telegram.json', control=paths['control'],
                      admin=paths['admin'], operator=paths['operator'], workspace=paths['workspace'])
    c.ran = []
    c.run = lambda cmd, timeout=180: c.ran.append(cmd) or (0, 'ok')
    c.sleep = lambda s: None
    return c


def message(text, sender=OWNER, chat_type='private'):
    return {'update_id': 1, 'message': {'text': text, 'from': {'id': sender}, 'chat': {'id': sender, 'type': chat_type}}}


def press(data, sender=OWNER):
    return {'update_id': 2, 'callback_query': {'id': 'cb', 'data': data, 'from': {'id': sender},
                                               'message': {'message_id': 5, 'chat': {'id': sender}, 'text': 'menu'}}}


def buttons(c):
    return [d for _, _, rows in c.telegram.sent if rows for row in rows for _, d in row]


def strategy_question(c):
    from src.bot_workspace import Workspace
    w = Workspace(c.workspace)
    task = w.enqueue({'channel': 'shotsnip', 'bot': 'shotsnip'})
    p = {'key': 'posting-slot-anchoring', 'title': 'Pin upload slots?', 'summary': 'Choose the scheduling test.',
         'success_metric': 'Compare matched-age views.', 'options': [
             {'id': 'pin-fixed-slots', 'label': 'Pin fixed slots', 'plan': 'Prepare the fixed-slot experiment.'},
             {'id': 'keep-drift', 'label': 'Keep drifting', 'plan': 'Keep the current cadence.'}]}
    w.record_decisions(w.task(task), [p])
    decision = w.decisions('shotsnip')[0]
    with w.db() as db:
        db.execute('UPDATE decisions SET updated=? WHERE id=?', (1796556301.6851625, decision['id']))
    return w, decision['id'], p


def test_debug_legacy_questions_are_not_sent_while_other_channels_still_ask(tmp_path):
    c=controller(tmp_path);w,identity,p=strategy_question(c)
    with w.db() as db:
        db.execute('INSERT INTO decisions(id,channel,bot,source_task,decision_key,payload,status,created,updated) '
                   'VALUES(?,?,?,?,?,?,?,?,?)',('debug-legacy','debugandchill','debugandchill','old-task',
                   'legacy-debug-choice',json.dumps(p),'pending',1,1))
    assert [q['id'] for q in tc.bot_questions(c.workspace)]==[identity]
    assert any(q['id']=='debug-legacy' for q in tc.bot_questions(c.workspace,pending_only=False))
    c.questions()
    assert len(c.telegram.sent)==1 and 'Shotsnip' in c.telegram.sent[0][1]


def test_telegram_question_answer_updates_shared_decision_exactly_once(tmp_path):
    c = controller(tmp_path)
    w, identity, _ = strategy_question(c)
    calls = []
    def post(path, body):
        calls.append((path, body))
        return w.decide(body)
    c.dashboard_post = post
    c.handle(message('/questions'))
    assert 'Pin upload slots?' in c.telegram.sent[-1][1]
    assert [len(row) for row in c.telegram.sent[-1][2]] == [1, 1]
    first, second = buttons(c)
    c.handle(press(first))
    stored = w.decisions('shotsnip')[0]
    assert stored['id'] == identity and stored['status'] == 'chosen' and stored['selected'] == 'pin-fixed-slots'
    assert calls[0][1]['version'] == 1796556301.6851625
    assert 'Answer saved: Pin fixed slots' in c.telegram.edits[-1]
    assert tc.bot_questions(c.workspace) == []
    c.handle(press(first))
    c.handle(press(second))  # An old sibling button cannot overwrite the first answer.
    assert len(calls) == 1 and len(w.snapshot('shotsnip')['tasks']) == 2
    assert w.decisions('shotsnip')[0]['selected'] == 'pin-fixed-slots'


def test_changed_telegram_question_requires_review_of_latest_options(tmp_path):
    c = controller(tmp_path)
    w, _, proposal = strategy_question(c)
    c.handle(message('/questions'))
    old = buttons(c)[0]
    proposal['options'][0]['plan'] = 'A materially changed fixed-slot experiment.'
    task = w.enqueue({'channel': 'shotsnip', 'bot': 'shotsnip'})
    w.record_decisions(w.task(task), [proposal])
    c.dashboard_post = lambda *_: pytest.fail('A stale answer must not reach the workspace')
    c.handle(press(old))
    assert 'question changed' in c.telegram.edits[-1]
    assert w.decisions('shotsnip')[0]['status'] == 'pending'


def test_new_question_notifications_are_deduplicated_and_answered_ones_are_omitted(tmp_path, monkeypatch):
    c = controller(tmp_path)
    w, identity, _ = strategy_question(c)
    monkeypatch.setattr(tc, 'Telegram', lambda *args: c.telegram)
    c.sync_questions(); c.sync_questions()
    assert len(c.telegram.sent) == 1
    assert c.approvals.question_messages(OWNER)[0]['version'] == '1796556301.6851625'
    w.decide({'channel': 'shotsnip', 'id': identity, 'option': 'pin-fixed-slots'})
    c.sync_questions()
    assert len(c.telegram.sent) == 1 and 'Answer saved: Pin fixed slots' in c.telegram.edits[-1]


def test_hq_answer_updates_all_telegram_copies_after_restart(tmp_path, monkeypatch):
    c = controller(tmp_path)
    w, identity, _ = strategy_question(c)
    monkeypatch.setattr(tc, 'Telegram', lambda *args: c.telegram)
    c.sync_questions()  # automatic notification
    c.questions()  # a second copy requested from Telegram
    assert len(c.approvals.question_messages(OWNER)) == 2
    w.decide({'channel': 'shotsnip', 'id': identity, 'option': 'keep-drift'})  # HQ's owner API
    restarted = tc.Controller(c.telegram, c.config, config_path=c.config_path,
                              control=c.approvals.path.parent, workspace=c.workspace)
    restarted.sync_questions()
    assert len(c.telegram.edits) == 2
    assert all('Pin upload slots?' in text and 'Answer saved: Keep drifting' in text for text in c.telegram.edits)
    restarted.sync_questions()
    assert len(c.telegram.edits) == 2 and len(c.telegram.sent) == 2
    assert len(w.snapshot('shotsnip')['tasks']) == 2  # Sync never re-executes the decision.


def test_telegram_edits_explicitly_remove_answer_buttons():
    telegram = tc.Telegram(TOKEN)
    calls = []
    telegram.call = lambda *args, **kwargs: calls.append((args, kwargs))
    telegram.edit(OWNER, 42, 'Answer saved')
    assert calls[0][0] == ('editMessageText',)
    assert calls[0][1]['reply_markup'] == {'inline_keyboard': []}


def test_telegram_network_errors_do_not_disclose_the_bot_token():
    class Offline:
        def post(self, url, **kwargs):
            raise tc.requests.ConnectTimeout('Could not connect to ' + url)
    with pytest.raises(RuntimeError) as error:
        tc.Telegram(TOKEN, Offline()).edit(OWNER, 42, 'Saved')
    assert str(error.value) == 'Telegram editMessageText request failed (ConnectTimeout)'
    assert TOKEN not in str(error.value)


def test_question_edit_retries_failure_and_only_updates_paired_owner(tmp_path, monkeypatch):
    c = controller(tmp_path)
    w, identity, _ = strategy_question(c)
    c.questions()
    question = tc.bot_questions(c.workspace)[0]
    _, offers = tc.question_card(question)
    c.approvals.remember_question(999, {'message_id': 98}, offers)
    w.decide({'channel': 'shotsnip', 'id': identity, 'action': 'dismiss_decision'})
    monkeypatch.setattr(c.telegram, 'edit', lambda *args: (_ for _ in ()).throw(RuntimeError('offline')))
    c.sync_questions()
    assert c.approvals.question_messages(OWNER)[0]['synced'] == ''
    edits = []
    monkeypatch.setattr(c.telegram, 'edit', lambda chat, mid, text: edits.append((chat, mid, text)))
    c.sync_questions(); c.sync_questions()
    assert len(edits) == 1 and edits[0][:2] == (OWNER, 1) and 'dismissed' in edits[0][2]
    assert c.approvals.question_messages(999)[0]['synced'] == ''


def test_revised_question_disables_old_telegram_card_and_sends_new_one(tmp_path, monkeypatch):
    c = controller(tmp_path)
    w, identity, proposal = strategy_question(c)
    monkeypatch.setattr(tc, 'Telegram', lambda *args: c.telegram)
    c.sync_questions()
    proposal['options'][0]['plan'] = 'A new experiment plan.'
    w.record_decisions(w.task(w.enqueue({'channel': 'shotsnip', 'bot': 'shotsnip'})), [proposal])
    c.sync_questions(); c.sync_questions()
    assert len(c.telegram.edits) == 1 and 'question has changed' in c.telegram.edits[0]
    assert len(c.telegram.sent) == 2
    w.decide({'channel': 'shotsnip', 'id': identity, 'option': 'pin-fixed-slots'})
    c.sync_questions()
    assert len(c.telegram.edits) == 3  # Both copies now show the final answer.


def test_legacy_question_gets_one_saved_answer_confirmation(tmp_path, monkeypatch):
    c = controller(tmp_path)
    w, identity, _ = strategy_question(c)
    state_path = c.approvals.path.parent / 'telegram-questions.json'
    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps({'decision:' + identity + ':1796556301.6851625': 'sent'}))
    w.decide({'channel': 'shotsnip', 'id': identity, 'option': 'pin-fixed-slots'})
    monkeypatch.setattr(tc, 'Telegram', lambda *args: c.telegram)
    c.sync_questions(); c.sync_questions()
    assert len(c.telegram.sent) == 1 and c.telegram.sent[0][2] is None
    assert 'Answer saved: Pin fixed slots' in c.telegram.sent[0][1]


def test_question_answers_are_owner_only_and_channel_scoped(tmp_path):
    c = controller(tmp_path)
    w, identity, _ = strategy_question(c)
    c.handle(message('/questions', sender=999))
    assert not c.telegram.sent
    c.handle(message('/questions'))
    c.handle(press(buttons(c)[0], sender=999))
    assert w.decisions('shotsnip')[0]['status'] == 'pending'
    ok, text = c.execute('bot_decision', {'channel': 'histold', 'id': identity,
                        'option': 'pin-fixed-slots', 'version': '1796556301.6851625'})
    assert not ok and 'no longer available' in text


def test_pairing_needs_the_one_time_code(tmp_path):
    c = controller(tmp_path, owner=None, pair_code='424242', pair_expires=time.time() + 600)
    c.handle(message('/pair 000000', sender=5))
    c.handle(message('/status', sender=5))
    assert not c.telegram.sent and 'owner_id' not in c.config
    c.handle(message('/pair 424242', sender=OWNER))
    saved = json.loads((tmp_path / 'telegram.json').read_text())
    assert saved['owner_id'] == OWNER and 'pair_code' not in saved and 'Connected' in c.telegram.sent[0][1]


def test_expired_pairing_code_is_ignored(tmp_path):
    c = controller(tmp_path, owner=None, pair_code='424242', pair_expires=time.time() - 1)
    c.handle(message('/pair 424242'))
    assert 'owner_id' not in c.config


def test_strangers_and_groups_are_ignored(tmp_path):
    c = controller(tmp_path)
    c.handle(message('/operator', sender=999))
    c.handle(message('/operator', chat_type='group'))
    assert not c.telegram.sent
    c.handle(message('/operator'))
    data = buttons(c)[0]
    c.handle(press(data, sender=999))          # someone else pressing the owner's button
    assert not c.ran and not c.telegram.answers


def test_buttons_run_fixed_actions_once(tmp_path):
    c = controller(tmp_path)
    c.handle(message('/operator'))
    run_button = buttons(c)[0]
    c.handle(press(run_button))
    assert c.ran == [['schtasks', '/Run', '/TN', 'Histold Operator']]
    assert c.telegram.sent[-1][1].startswith('✅ <b>Done.</b>')
    c.handle(press(run_button))               # replay
    assert len(c.ran) == 1 and c.telegram.answers[-1] == 'This button was already used'
    c.handle(press('a:' + 'f' * 16 + ':y'))   # forged id
    assert len(c.ran) == 1 and c.telegram.answers[-1] == 'Unknown request'


def test_pause_blocks_operator_and_resume_restores(tmp_path):
    c = controller(tmp_path)
    assert c.execute('operator_pause', {})[0] and (tmp_path / 'operator' / 'PAUSE').exists()
    ok, text = c.execute('operator_run', {})
    assert not ok and 'paused' in text and not c.ran
    c.execute('operator_resume', {})
    assert not (tmp_path / 'operator' / 'PAUSE').exists()


def test_fix_now_approves_the_open_problem_for_the_operator(tmp_path):
    c = controller(tmp_path)
    now = datetime.now(timezone.utc)
    bf.record(tmp_path / 'workspace', 'shotsnip', 'operations', 't',
              {'active_failures': [{'key': 'lock', 'title': 'Mythpat lock', 'evidence': ''}], 'suspect_metrics': []}, now)
    assert bf.persistent_failures(tmp_path / 'workspace', 'shotsnip', now) == []
    c.handle(message('/problems'))
    c.handle(press(buttons(c)[0]))
    assert [f['key'] for f in bf.persistent_failures(tmp_path / 'workspace', 'shotsnip')] == ['lock']
    assert c.ran == [['schtasks', '/Run', '/TN', 'Histold Operator']]
    # A later report keeps the approval.
    bf.record(tmp_path / 'workspace', 'shotsnip', 'operations', 't2',
              {'active_failures': [{'key': 'lock', 'title': 'Mythpat lock', 'evidence': ''}], 'suspect_metrics': []})
    assert bf.persistent_failures(tmp_path / 'workspace', 'shotsnip')
    with pytest.raises(ValueError):
        c.execute('fix_problem', {'channel': 'shotsnip', 'key': 'gone'})


def test_only_allowlisted_actions_and_arguments(tmp_path):
    a = tc.Approvals(tmp_path)
    for action, args in (('shell', {}), ('admin', {'name': 'format-c'}), ('review', {'channel': 'x; rm'}),
                         ('fix_problem', {'channel': 'shotsnip', 'key': 'a', 'extra': 1})):
        with pytest.raises(ValueError):
            a.create(action, args, 'x')
    identity = a.create('operator_run', {}, 'x', ttl=-1)
    with pytest.raises(ValueError, match='expired'):
        a.decide(identity, True)


def test_admin_request_round_trip_and_missing_runner(tmp_path):
    c = controller(tmp_path)
    assert not c.admin_request('ping')[0]                   # not installed
    (tmp_path / 'admin' / 'requests').mkdir(parents=True)
    (tmp_path / 'admin' / 'results').mkdir()
    (tmp_path / 'admin' / 'runner.ps1').write_text('#')

    def fake_runner():
        for _ in range(200):
            files = list((tmp_path / 'admin' / 'requests').glob('*.json'))
            if files:
                request = json.loads(files[0].read_text())
                assert set(request) == {'id', 'action', 'created'} and request['action'] == 'ping'
                (tmp_path / 'admin' / 'results' / files[0].name).write_text(json.dumps({'status': 'ok', 'output': 'elevated: True'}))
                return
            time.sleep(.01)
    thread = threading.Thread(target=fake_runner)
    thread.start()
    c.sleep = lambda s: time.sleep(.01)
    assert c.admin_request('ping') == (True, 'elevated: True')
    thread.join()
    with pytest.raises(ValueError):
        c.admin_request('del-everything')


def test_notify_without_pairing_and_token_never_in_errors(tmp_path):
    assert tc.notify('hi', config_path=tmp_path / 'missing.json') == 'not_configured'

    class Session:
        def post(self, url, json=None, timeout=None):
            class R:
                status_code = 401
                def json(self):
                    return {'ok': False, 'description': 'Unauthorized'}
            return R()
    with pytest.raises(RuntimeError) as err:
        tc.Telegram(TOKEN, Session()).send(1, 'x')
    assert TOKEN not in str(err.value)
    with pytest.raises(ValueError):
        tc.Telegram('not-a-token')


def test_late_button_answer_still_runs_the_action(tmp_path):
    c = controller(tmp_path)
    c.handle(message('/operator'))
    def too_late(callback_id, text=''):
        raise RuntimeError('Telegram answerCallbackQuery failed: query is too old')
    c.telegram.answer = too_late
    c.handle(press(buttons(c)[0]))
    assert c.ran == [['schtasks', '/Run', '/TN', 'Histold Operator']]
    assert c.telegram.sent[-1][1].startswith('✅ <b>Done.</b>')


def test_ipv4_only_is_scoped():
    import socket
    import urllib3.util.connection as connection
    before = connection.allowed_gai_family
    with tc.ipv4_only():
        assert connection.allowed_gai_family() == socket.AF_INET
    assert connection.allowed_gai_family is before


def test_messages_use_the_plain_explanation(tmp_path):
    c = controller(tmp_path)
    bf.record(tmp_path / 'workspace', 'shotsnip', 'operations', 't',
              {'active_failures': [{'key': 'lock', 'title': 'PermissionError on segments.csv',
                                    'plain': 'Recording of one streamer keeps stopping, so fewer clips get made.', 'evidence': ''}],
               'suspect_metrics': []})
    c.handle(message('/status'))
    c.handle(message('/problems'))
    status, problem = c.telegram.sent[0][1], c.telegram.sent[1][1]
    assert 'Recording of one streamer keeps stopping' in status and 'PermissionError' not in status
    assert 'problem</b>' in problem and 'Recording of one streamer' in problem and 'Spotted once' in problem


def test_run_returns_while_a_started_program_keeps_running(tmp_path):
    # 2026-11-22: start_dashboard.ps1 left the dashboard holding the output pipe and the bot hung for good.
    import sys
    child = tmp_path / 'child.py'
    child.write_text('import subprocess, sys\nsubprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])\nprint("started")\n')
    began = time.monotonic()
    code, out = tc.run([sys.executable, str(child)], timeout=20)
    assert (code, out) == (0, 'started')
    assert time.monotonic() - began < 15


def test_fact_post_choices_share_one_row_without_dismiss(tmp_path):
    rows = tc.offer_rows(tc.Approvals(tmp_path), [
        ('fact_post', {'id': '20261123_013913_38b899', 'choice': 'approve'}, '✅ Post it'),
        ('fact_post', {'id': '20261123_013913_38b899', 'choice': 'skip'}, '⏭ Skip'),
        ('operator_run', {}, 'Run')])
    assert [[label for label, _ in row] for row in rows] == [['✅ Post it', '⏭ Skip'], ['Run', 'Dismiss']]


def test_menu_keyboard_taps_run_their_commands_and_used_buttons_disappear(tmp_path, monkeypatch):
    from src import telegram_views as tv
    c = controller(tmp_path)
    monkeypatch.setattr(tv, 'today', lambda: 'TODAY')
    monkeypatch.setattr(tv, 'stats', lambda: 'STATS')
    for label, reply in (('📅 Today', 'TODAY'), ('📈 Stats', 'STATS'), ('⚙️ More', '/review')):
        c.handle(message(label))
        assert reply in c.telegram.sent[-1][1]
    c.handle(message('/operator'))
    c.handle(press(buttons(c)[0]))
    assert c.telegram.cleared == [5]  # the tapped message lost its buttons


def test_posts_sends_waiting_cards_with_post_and_skip(tmp_path, monkeypatch):
    from src import telegram_views as tv
    entry = {'id': '20261123_013913_38b899', 'status': 'awaiting_approval', 'headline': 'Flags <cut> & kept',
             'fact': 'A fact.', 'sources': [{'publisher': 'NPS'}], 'card': str(tmp_path / 'card.png')}
    monkeypatch.setattr(tv, '_fact_posts', lambda: [entry])
    c = controller(tmp_path)
    c.handle(message('/posts'))
    path, caption, rows = c.telegram.photos[-1]
    assert [label for label, _ in rows[0]] == ['✅ Post it', '⏭ Skip'] and len(rows) == 1
    assert 'Flags &lt;cut&gt; &amp; kept' in caption  # data is escaped for Telegram HTML


def test_today_and_stats_read_both_channels(tmp_path, monkeypatch):
    from datetime import timedelta
    from src import telegram_views as tv
    now = datetime(2026, 11, 23, 12, 0, tzinfo=tv.IST)
    data, clips = tmp_path / 'data', tmp_path / 'clips'
    (data).mkdir(); (clips / 'work' / 'dashboard').mkdir(parents=True); (clips / 'work' / 'scheduler').mkdir(parents=True)
    at = (now - timedelta(hours=2)).isoformat()
    (data / 'published_index.json').write_text(json.dumps([{'video_id': 'h1', 'title': 'Wolves <return>', 'published_at': at, 'channel': 'histold'}]))
    (data / 'analytics.json').write_text(json.dumps({'channels': {'histold': {'videos': [{'id': 'h1', 'views': 1500}]}}}))
    (clips / 'work' / 'scheduler' / 'state.json').write_text(json.dumps({'uploads': [
        {'status': 'uploaded', 'video_id': 's1', 'finished_at': (now - timedelta(days=2)).isoformat(), 'source': {'channel': 'Kai'}}]}))
    (clips / 'work' / 'dashboard' / 'analytics.json').write_text(json.dumps({'subscribers': 16, 'total_views': 28066,
                                                                            'videos': [{'id': 's1', 'title': 'Kai jumps', 'views': 40}]}))
    monkeypatch.setattr(tv, 'HISTOLD_DATA', data)
    monkeypatch.setattr(tv, 'SHOTSNIP', clips)
    monkeypatch.setattr(tv, '_fact_posts', lambda: [])
    today = tv.today(now)
    assert '1 upload' in today and 'Wolves &lt;return&gt;' in today and '👁 1.5k' in today
    assert 'Nothing yet today. Last upload 21 Nov' in today
    stats = tv.stats(now)
    assert '👥 16 subs' in stats and '👁 28.1k total' in stats and 'Kai jumps' in stats


def test_status_lists_ai_plans_and_when_images_come_back():
    from datetime import datetime
    from unittest import mock
    from src import plan_ai, telegram_views
    now = datetime(2026, 11, 23, 12, 0, tzinfo=telegram_views.IST)
    ready = {'claude': {'installed': True, 'ready': True, 'used_5h': 3, 'per_5h': 60, 'resting_until': None},
             'codex': {'installed': True, 'ready': False, 'resting_until': 1795627020.0},
             'antigravity': {'installed': True, 'ready': True, 'models': {
                 'claude-sonnet-5-5-high': {'left': .8, 'reset': 'x'},
                 'gemini-4-neon-high': {'left': 0.0, 'reset': '2026-11-23T09:38:50Z'}}}}
    with mock.patch.object(plan_ai, 'status', return_value=ready), \
            mock.patch.object(plan_ai, '_load', return_value={'cooldown': {'antigravity_image': 1795426766.0}}):
        lines = telegram_views.plans(now)
    text = '\n'.join(lines)
    assert '🟢 Claude · ready (3/60 used in 5h)' in text
    assert '🔴 Codex · resting until 25 Nov 22:47' in text
    assert 'Claude Sonnet 80% · Gemini Neon back 15:08' in text
    assert '🎨 Images · Gemini back 15:09 · Codex back 25 Nov 22:47' in text


def test_retry_button_remakes_the_post():
    from unittest import mock
    from src import fact_posts, telegram_control as tc
    with mock.patch.object(fact_posts, 'retry', return_value='Retrying it with the same fact now.') as retry:
        ok, text = tc.Controller.execute(mock.Mock(), 'fact_post_retry', {'id': '20261123_111253_7e5835'})
    assert ok and 'Retrying' in text
    retry.assert_called_once_with('20261123_111253_7e5835')


PICK = '20261130-004512-a1b2c3'


def test_shotsnip_pick_buttons_share_one_row_and_last_overnight(tmp_path):
    approvals = tc.Approvals(tmp_path)
    rows = tc.offer_rows(approvals, [('shotsnip_pick', {'id': PICK, 'choice': c}, label)
                                     for c, label in (('1', 'Post 1'), ('2', 'Post 2'), ('skip', 'Skip all'))])
    assert [[label for label, _ in row] for row in rows] == [['Post 1', 'Post 2', 'Skip all']]
    identity = rows[0][0][1].split(':')[1]
    with approvals.db() as db:
        row = db.execute('SELECT created, expires FROM approvals WHERE id=?', (identity,)).fetchone()
    assert row['expires'] - row['created'] == tc.PICK_TTL > tc.APPROVAL_TTL
    with pytest.raises(ValueError):
        tc.validate('shotsnip_pick', {'id': PICK, 'choice': '4'})
    with pytest.raises(ValueError):
        tc.validate('shotsnip_pick', {'id': '../../x', 'choice': '1'})


def test_a_shotsnip_choice_is_left_for_the_clipper_once(tmp_path):
    picks = tmp_path / 'work' / 'animals' / 'picks'
    ok, text = tc.decide_shotsnip_pick(PICK, '2', root=tmp_path)
    assert not ok and 'gone' in text
    picks.mkdir(parents=True)
    (picks / f'{PICK}.json').write_text('{}')
    ok, text = tc.decide_shotsnip_pick(PICK, '2', root=tmp_path)
    assert ok and text.startswith('✅ 2 goes out')
    assert json.loads((picks / f'{PICK}.choice.json').read_text())['choice'] == '2'
    ok, text = tc.decide_shotsnip_pick(PICK, 'skip', root=tmp_path)
    assert not ok and 'already' in text
    assert json.loads((picks / f'{PICK}.choice.json').read_text())['choice'] == '2'


def test_a_pick_is_one_album_and_one_button_message_under_it(tmp_path, monkeypatch):
    config = tmp_path / 'telegram.json'
    config.write_text(json.dumps({'token': TOKEN, 'owner_id': OWNER}))
    fake = FakeTelegram()
    fake.albums, fake.videos = [], []
    fake.send_album = lambda chat, videos, html=False: fake.albums.append(videos) or [{'message_id': 77}, {'message_id': 78}]
    fake.send_video = lambda chat, path, caption, html=False: fake.videos.append(caption) or {'message_id': 90}
    monkeypatch.setattr(tc, 'Telegram', lambda token, session=None: fake)
    offers = [('shotsnip_pick', {'id': PICK, 'choice': '1'}, '✅ 1'), ('shotsnip_pick', {'id': PICK, 'choice': 'skip'}, '⏭ Skip')]
    status = tc.notify_videos([(tmp_path / 'a.mp4', '1'), (tmp_path / 'b.mp4', '2')], 'Which one?', offers, config, tmp_path)
    assert status == 'sent'
    assert [c for _, c in fake.albums[0]] == ['1', '2'] and fake.videos == []
    assert fake.sent[-1][1] == 'Which one?' and fake.reply_to == 77
    assert [label for label, _ in fake.sent[-1][2][0]] == ['✅ 1', '⏭ Skip']
    # an album Telegram refuses: one video at a time, buttons still go out
    fake.send_album = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('too big'))
    assert tc.notify_videos([(tmp_path / 'a.mp4', '1'), (tmp_path / 'b.mp4', '2')], 'Again?', offers, config, tmp_path) == 'sent'
    assert fake.videos == ['1', '2'] and fake.reply_to is None
    assert tc.notify_videos([], 'x', None, tmp_path / 'missing.json', tmp_path) == 'not_configured'


def test_a_tapped_pick_turns_into_its_answer_without_a_new_message(tmp_path, monkeypatch):
    c = controller(tmp_path)
    c.telegram.edits = []
    c.telegram.edit = lambda chat, mid, text: c.telegram.edits.append((mid, text))
    monkeypatch.setattr(tc, 'decide_shotsnip_pick', lambda pick, choice: (True, f'✅ {choice} goes out in the next slot.'))
    identity = c.approvals.create('shotsnip_pick', {'id': PICK, 'choice': '2'}, '✅ 2', ttl=tc.PICK_TTL)
    before = len(c.telegram.sent)
    c.handle({'callback_query': {'id': 'q', 'from': {'id': OWNER}, 'data': f'a:{identity}:y',
                                 'message': {'chat': {'id': OWNER}, 'message_id': 55}}})
    assert c.telegram.edits == [(55, '🐾 Shotsnip pick · ✅ 2 goes out in the next slot.')]
    assert len(c.telegram.sent) == before


@pytest.mark.parametrize('stuck', ['Port 8799 is occupied by an unmanaged process.',
                                   'Dashboard (PID 48052) is verified but could not be stopped: Access is denied'])
def test_restart_unsticks_an_admin_rights_dashboard(tmp_path, stuck):
    c = controller(tmp_path)
    runs = iter([(1, stuck), (0, 'started')])
    c.run = lambda command, timeout=0: next(runs)
    asked = []
    c.admin_request = lambda name: asked.append(name) or (True, 'Stopped dashboard process(es): 48052')
    assert c.restart_dashboard() == (True, 'The dashboard is running again.')
    assert asked == ['stop-elevated-dashboard']
