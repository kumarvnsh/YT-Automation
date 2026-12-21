import importlib.util
import sys
from pathlib import Path

from src import config as src_config
from src import debugandchill as dnc
from src import telegram_control
from src.config import Config


def _load_runner():
    path = Path(__file__).resolve().parent.parent / 'scripts' / 'run_debugandchill.py'
    spec = importlib.util.spec_from_file_location('run_debugandchill', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _isolate(monkeypatch, tmp_path):
    runner = _load_runner()
    monkeypatch.setattr(dnc, 'POSTS', tmp_path)
    monkeypatch.setattr(dnc, 'QUEUE', tmp_path / 'queue.json')
    monkeypatch.setattr(dnc, 'CONTROL', tmp_path / 'control.json')
    monkeypatch.setattr(runner, 'LOCK', tmp_path / 'debugandchill.lock')
    monkeypatch.setattr(runner, 'LOG', tmp_path / 'debugandchill.log')
    return runner


def test_recover_stuck_posting_reconciles_interrupted_entries(monkeypatch, tmp_path):
    runner = _isolate(monkeypatch, tmp_path)
    dnc.save_queue([
        {'id': '20261216_183047_ccf12d', 'format': 'reel', 'for_slot': '2026-12-16T23',
         'status': 'posting', 'posted_at': None, 'error': None, 'facebook_id': None, 'instagram_id': None},
        {'id': '20261216_203015_fdfb61', 'format': 'reel', 'for_slot': '2026-12-17T02',
         'status': 'posting', 'posted_at': None, 'error': None, 'facebook_id': None, 'instagram_id': None},
        {'id': 'partial_reel', 'format': 'reel', 'status': 'posting',
         'posted_at': None, 'error': None, 'facebook_id': 'fb_123', 'instagram_id': None},
        {'id': 'complete_reel', 'format': 'reel', 'status': 'posting',
         'posted_at': None, 'error': None, 'facebook_id': 'fb_456', 'instagram_id': 'ig_456'},
        {'id': 'waiting_post', 'format': 'image', 'status': 'approved',
         'posted_at': None, 'error': None, 'facebook_id': None, 'instagram_id': None},
    ])

    recovered = runner.recover_stuck_posting(dnc)

    assert [r['id'] for r in recovered] == [
        '20261216_183047_ccf12d', '20261216_203015_fdfb61', 'partial_reel', 'complete_reel'
    ]
    for post_id in ('20261216_183047_ccf12d', '20261216_203015_fdfb61'):
        row = dnc.find(post_id)
        assert row['status'] == 'failed'
        assert row['error']
        assert row['posted_at'] is None

    partial = dnc.find('partial_reel')
    assert partial['status'] == 'partly_posted'
    assert partial['error']

    complete = dnc.find('complete_reel')
    assert complete['status'] == 'posted'
    assert complete['posted_at']
    assert complete['error'] is None

    assert dnc.find('waiting_post')['status'] == 'approved'


def test_post_reconciles_stuck_posting_when_publish_raises(monkeypatch, tmp_path):
    runner = _isolate(monkeypatch, tmp_path)
    dnc.save_queue([
        {'id': '20261216_183047_ccf12d', 'headline': 'Git trick', 'format': 'reel',
         'status': 'approved', 'posted_at': None, 'error': None, 'facebook_id': None, 'instagram_id': None},
    ])

    def fake_publish(_cfg, post_id):
        dnc.update(post_id, status='posting')
        raise RuntimeError('Meta upload timed out')

    sent = []
    monkeypatch.setattr(dnc, 'publish', fake_publish, raising=False)
    monkeypatch.setattr(dnc, 'can_repost', lambda _entry: False, raising=False)
    monkeypatch.setattr(telegram_control, 'notify', lambda *args, **kwargs: sent.append((args, kwargs)))

    rc = runner.post(Config({}), '20261216_183047_ccf12d')

    assert rc == 1
    row = dnc.find('20261216_183047_ccf12d')
    assert row['status'] == 'failed'
    assert 'RuntimeError: Meta upload timed out' in row['error']
    assert len(sent) == 1


def test_post_reconciles_partly_posted_when_publish_raises_after_one_platform(monkeypatch, tmp_path):
    runner = _isolate(monkeypatch, tmp_path)
    dnc.save_queue([
        {'id': '20261216_203015_fdfb61', 'headline': 'Unity tip', 'format': 'reel',
         'status': 'approved', 'posted_at': None, 'error': None, 'facebook_id': None, 'instagram_id': None},
    ])

    def fake_publish(_cfg, post_id):
        dnc.update(post_id, status='posting', facebook_id='fb_reel_9')
        raise RuntimeError('Instagram container failed')

    sent = []
    monkeypatch.setattr(dnc, 'publish', fake_publish, raising=False)
    monkeypatch.setattr(dnc, 'can_repost', lambda _entry: True, raising=False)
    monkeypatch.setattr(telegram_control, 'notify', lambda *args, **kwargs: sent.append((args, kwargs)))

    rc = runner.post(Config({}), '20261216_203015_fdfb61')

    assert rc == 1
    row = dnc.find('20261216_203015_fdfb61')
    assert row['status'] == 'partly_posted'
    assert row['facebook_id'] == 'fb_reel_9'
    assert 'Instagram container failed' in row['error']
    assert len(sent) == 1
    assert sent[0][0][1] is not None


def test_post_reconciles_if_publish_returns_still_posting(monkeypatch, tmp_path):
    runner = _isolate(monkeypatch, tmp_path)
    dnc.save_queue([
        {'id': 'stuck_return', 'headline': 'Repo spotlight', 'format': 'reel',
         'status': 'approved', 'posted_at': None, 'error': None, 'facebook_id': None, 'instagram_id': None},
    ])

    monkeypatch.setattr(dnc, 'publish', lambda _cfg, post_id: dnc.update(post_id, status='posting'), raising=False)
    monkeypatch.setattr(dnc, 'can_repost', lambda _entry: False, raising=False)
    monkeypatch.setattr(telegram_control, 'notify', lambda *args, **kwargs: None)

    rc = runner.post(Config({}), 'stuck_return')

    assert rc == 1
    row = dnc.find('stuck_return')
    assert row['status'] == 'failed'
    assert row['error']


def test_main_recovers_stuck_posting_before_running(monkeypatch, tmp_path):
    runner = _isolate(monkeypatch, tmp_path)
    dnc.save_queue([
        {'id': '20261216_183047_ccf12d', 'format': 'reel', 'for_slot': '2026-12-16T23',
         'status': 'posting', 'posted_at': None, 'error': None, 'facebook_id': None, 'instagram_id': None},
    ])
    monkeypatch.setattr(sys, 'argv', ['run_debugandchill.py', '--prepare'])
    monkeypatch.setattr(src_config, 'load_config', lambda: Config({}))
    monkeypatch.setattr(runner, 'environment', lambda _cfg: None)
    monkeypatch.setattr(dnc, 'write_schedule', lambda _cfg: {})
    monkeypatch.setattr(dnc, 'settings', lambda _cfg: {'always_approve': True})
    monkeypatch.setattr(runner, 'prepare', lambda _cfg: 0)

    rc = runner.main()

    assert rc == 0
    assert not runner.LOCK.exists()
    row = dnc.find('20261216_183047_ccf12d')
    assert row['status'] == 'failed'
    assert row['error']
