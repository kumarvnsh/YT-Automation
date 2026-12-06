import json
import time
from unittest.mock import patch
import pytest
from src.bot_workspace import Workspace


def test_channel_scope_persistence_and_notes(tmp_path):
    w=Workspace(tmp_path,evidence=lambda channel:{'channel':channel,'views':12})
    with pytest.raises(ValueError):w.enqueue({'bot':'histold','channel':'shotsnip'})
    identity=w.enqueue({'bot':'shotsnip','channel':'shotsnip','instruction':'Compare creators'})
    w.memory({'bot':'shotsnip','channel':'shotsnip','text':'Use matched upload ages'})
    task=w.claim();assert task['id']==identity
    assert 'Use matched upload ages' in w.prompt(task)
    assert Workspace(tmp_path).task(identity)['status']=='running'
    assert not w.snapshot('histold')['tasks']
    assert w.snapshot('shotsnip')['tasks'][0]['evidence_checked_at']
    with pytest.raises(ValueError):w.control({'id':identity,'channel':'histold','action':'cancel'})


def test_large_snapshot_preserves_recent_checkpoints_and_trailing_platforms(tmp_path):
    evidence = {
        'channel': 'shotsnip',
        'age_performance': {'videos': [
            {'id': str(i), 'title': 'A clip 🐸' * 30,
             'checkpoints': {'24': {'views': i}, '72': {'views': i + 1}}}
            for i in range(200)]},
        'facebook_analytics': {'status': 'connected', 'window_views': 15131},
        'instagram_analytics': {'status': 'connected'},
        'uploads': [{'video_id': 'newest', 'facebook': {'status': 'uploaded'}}],
        'pipeline': {'phase': 'watching'},
    }
    assert len(json.dumps(evidence)) > 45000
    w = Workspace(tmp_path, evidence=lambda channel: evidence)
    identity = w.enqueue({'bot': 'operations', 'channel': 'shotsnip', 'instruction': 'Verify reporting'})
    prompt = w.prompt(w.task(identity))
    raw = prompt.split('\nEVIDENCE SNAPSHOT: ', 1)[1]
    actual, end = json.JSONDecoder().raw_decode(raw)
    assert actual == evidence
    assert raw[end:].startswith('\nASSIGNMENT: Verify reporting')
    assert actual['age_performance']['videos'][-1]['checkpoints']['72']['views'] == 200
    with w.db() as db:
        saved = json.loads(db.execute('SELECT evidence FROM tasks WHERE id=?', (identity,)).fetchone()[0])
    assert saved['data'] == evidence


def test_disconnected_superbot_does_not_block_native_jobs(tmp_path):
    w=Workspace(tmp_path)
    remote=w.enqueue({'bot':'jarvis','channel':'histold','engine':'superbot'})
    native=w.enqueue({'bot':'jarvis','channel':'histold','engine':'analyst'})
    assert w.claim()['id']==native
    assert w.task(remote)['status']=='queued'
    assert not w.runtime()['ready']


def test_cancellation_retry_and_restrictions(tmp_path):
    w=Workspace(tmp_path)
    identity=w.enqueue({'bot':'jarvis','channel':'histold'})
    w.control({'id':identity,'channel':'histold','action':'cancel'})
    assert w.task(identity)['status']=='cancelled'
    with pytest.raises(ValueError):w.control({'id':identity,'channel':'histold','action':'retry'})
    with pytest.raises(ValueError):w.routine({'bot':'jarvis','channel':'histold','interval':1})
    with pytest.raises(ValueError):w.enqueue({'bot':'jarvis','channel':'histold','engine':'shell'})


def test_routines_do_not_stack_unfinished_assignments(tmp_path):
    w=Workspace(tmp_path)
    w.routine({'bot':'jarvis','channel':'histold','interval':3600})
    for _ in range(2):
        with w.db() as db:db.execute('UPDATE routines SET next_at=0')
        w.scheduled()
    assert len(w.snapshot('histold')['tasks'])==1


def test_runtime_requires_loopback_and_reviewed_adapter(tmp_path):
    w=Workspace(tmp_path);config=tmp_path/'superbot.json'
    config.write_text(json.dumps({'base_url':'http://example.com','password':'secret'}))
    with pytest.raises(ValueError):w.config()
    config.write_text(json.dumps({'base_url':'http://127.0.0.1:3007','password':'secret'}))
    with pytest.raises(RuntimeError):w.remote('GET','/api/state')
    assert 'secret' not in json.dumps(w.snapshot('histold'))


def test_superbot_submission_and_report_are_reconciled_by_message_id(tmp_path):
    w=Workspace(tmp_path);identity=w.enqueue({'bot':'jarvis','channel':'histold','engine':'superbot'});task=w.task(identity)
    calls=[]
    def remote(method,path,payload=None):
        calls.append((method,path,payload))
        if path=='/api/bots':return {'id':'bridgebot'}
        if path=='/api/state':return {'bots':[{'id':'bridgebot','working':False}]}
        if method=='POST':return {'id':10}
        return [{'id':10,'role':'user'}, {'id':12,'role':'bot','text':'Second'}, {'id':11,'role':'bot','text':'First'}]
    w.remote=remote
    assert w.run_remote(task,'Evidence and assignment')=='First\n\nSecond'
    assert w.task(identity)['remote_message']==10
    assert len([c for c in calls if c[0]=='POST' and c[1].endswith('/messages')])==1


def test_native_worker_finishes_advisory_report_without_actions(tmp_path):
    w=Workspace(tmp_path,evidence=lambda channel:{'views':4},analyst=lambda prompt:'Findings: gather more observations. No actions applied.')
    identity=w.enqueue({'bot':'jarvis','channel':'histold'})
    w.start()
    deadline=time.monotonic()+3
    while time.monotonic()<deadline and w.task(identity)['status']!='completed':time.sleep(.02)
    task=w.task(identity)
    assert task['status']=='completed'
    assert 'No actions applied' in task['result']


def test_remote_failure_falls_back_to_claude_then_local(tmp_path):
    calls=[]
    def analyst(prompt, **kwargs):
        calls.append(kwargs.get('order'))
        return 'Fallback report'
    w=Workspace(tmp_path,analyst=analyst)
    w.runtime=lambda:{'ready':True}
    def fail(*args):raise RuntimeError('Provider unavailable')
    w.run_remote=fail
    identity=w.enqueue({'bot':'jarvis','channel':'histold','engine':'superbot'})
    assert w.run_assignment(w.claim(),'Evidence')=='Fallback report'
    assert calls==[['claude','local']]
    assert 'Claude' in w.task(identity)['stage']


def test_offline_remote_uses_full_dashboard_chain(tmp_path):
    w=Workspace(tmp_path,analyst=lambda prompt:'Dashboard fallback')
    w.runtime=lambda:{'ready':False}
    identity=w.enqueue({'bot':'jarvis','channel':'histold','engine':'superbot'})
    task=w.claim()
    assert task['id']==identity
    assert w.run_assignment(task,'Evidence')=='Dashboard fallback'


def test_codex_usage_limit_is_named_and_falls_back(tmp_path):
    limit='You have hit your usage limit. Try again at 7:29 PM.'
    def remote(method,path,payload=None):
        if path=='/api/bots':return {'id':'bridgebot'}
        if path=='/api/state':return {'bots':[{'id':'bridgebot','working':False}]}
        if method=='POST':return {'id':10}
        return [{'id':10,'role':'user'},{'id':11,'role':'bot','text':limit,'error':True}]
    w=Workspace(tmp_path);w.remote=remote
    task=w.task(w.enqueue({'bot':'operations','channel':'shotsnip','engine':'superbot'}))
    with pytest.raises(RuntimeError,match='usage limit reached.*7:29 PM'):w.run_remote(task,'Evidence')
    calls=[]
    w=Workspace(tmp_path/'b',analyst=lambda prompt,**kw:calls.append(kw.get('order')) or 'Claude report')
    w.remote=remote;w.runtime=lambda:{'ready':True}
    w.enqueue({'bot':'operations','channel':'shotsnip','engine':'superbot'})
    assert w.run_assignment(w.claim(),'Evidence')=='Claude report'
    assert calls==[['claude','local']]


def test_research_bots_use_the_research_model_and_others_are_checked(tmp_path):
    w=Workspace(tmp_path,analyst=lambda prompt:'old path',research=lambda prompt:'neon report',checked=lambda prompt:'checked report')
    research=w.enqueue({'bot':'histold','channel':'histold'})
    assert w.run_assignment(w.claim(),'Evidence')=='neon report'
    assert 'Neon High' in w.task(research)['stage']
    w.update(research,status='completed')
    ops=w.enqueue({'bot':'operations','channel':'histold'})
    assert w.run_assignment(w.claim(),'Evidence')=='checked report'
    assert 'Qwen' in w.task(ops)['stage']


def test_unverified_reports_are_kept_but_never_act(tmp_path):
    from src.bot_workspace import UNVERIFIED
    shared=[]
    w=Workspace(tmp_path,checked=lambda prompt:'Report.\n'+UNVERIFIED+' (no checker available). Findings held.')
    w.share=lambda task,findings:shared.append(findings)
    identity=w.enqueue({'bot':'operations','channel':'histold'})
    w.start()
    deadline=time.monotonic()+3
    while time.monotonic()<deadline and w.task(identity)['status']!='completed':time.sleep(.02)
    assert w.task(identity)['status']=='completed'
    assert 'held' in w.task(identity)['stage'] and shared==[]


def test_hourly_research_rotates_focus_and_respects_the_daily_cap(tmp_path):
    from src import bot_workspace as bw
    w=Workspace(tmp_path)
    row={'bot':'histold','channel':'histold','engine':'analyst','instruction':next(b['mission'] for b in bw.BOTS if b['id']=='histold')}
    seen={w.research_instruction(row) for _ in range(1)}
    with patch('src.bot_workspace.time.time',return_value=3600*7):first=w.research_instruction(row)
    with patch('src.bot_workspace.time.time',return_value=3600*8):second=w.research_instruction(row)
    assert first.startswith('Research focus this hour:') and first!=second and seen
    owned=w.research_instruction({**row,'instruction':'Owner wrote this'})
    assert owned.startswith('Research focus this hour:') and owned.endswith('Standing instruction: Owner wrote this')
    with w.db() as db:
        db.execute("INSERT INTO routines VALUES('histold','histold','analyst',?,3600,0)",(row['instruction'],))
    with patch.object(bw,'DAILY_RESEARCH_CAP',0):w.scheduled()
    assert not w.snapshot('histold')['tasks']
    with w.db() as db:db.execute("UPDATE routines SET next_at=0")
    w.scheduled()
    assert w.snapshot('histold')['tasks'][0]['instruction'].startswith('Research focus this hour:')


def test_superbot_routines_also_run_on_qwen_and_neon_first(tmp_path):
    w=Workspace(tmp_path,research=lambda prompt:'neon report',checked=lambda prompt:'checked report')
    w.runtime=lambda:{'ready':True}
    w.run_remote=lambda task,prompt:'codex superbot'
    w.enqueue({'bot':'shotsnip','channel':'shotsnip','engine':'superbot'})
    assert w.run_assignment(w.claim(),'Evidence')=='neon report'
