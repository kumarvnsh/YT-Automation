import importlib.util
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src import debugandchill as dnc, telegram_control
from src.config import Config

ROOT = Path(__file__).resolve().parent.parent


def _load_runner():
    spec = importlib.util.spec_from_file_location('run_debugandchill_test_mod', ROOT / 'scripts' / 'run_debugandchill.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _isolate(monkeypatch, tmp_path):
    posts = tmp_path / 'posts'
    monkeypatch.setattr(dnc, 'POSTS', posts)
    monkeypatch.setattr(dnc, 'QUEUE', posts / 'queue.json')
    monkeypatch.setattr(dnc, 'CONTROL', tmp_path / 'control' / 'debugandchill.json')
    return posts


def test_recover_stuck_making_settles_stale_entry_and_keeps_fresh_entry(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    when = datetime(2026, 12, 19, 8, 59, 18, tzinfo=timezone.utc)
    dnc.save_queue([
        {
            'id': '20261218_003036_ccc2ae',
            'pillar': 'news',
            'format': 'image',
            'for_slot': '2026-12-18T07',
            'created': '2026-12-17T19:00:36Z',
            'status': 'making',
            'posted_at': None,
        },
        {
            'id': 'fresh_making',
            'pillar': 'tip',
            'format': 'image',
            'for_slot': '2026-12-19T10',
            'created': '2026-12-19T08:40:00+00:00',
            'status': 'making',
        },
        {
            'id': 'ready_row',
            'pillar': 'repo',
            'format': 'image',
            'for_slot': '2026-12-19T13',
            'created': '2026-12-19T07:00:00+00:00',
            'status': 'approved',
        },
    ])

    recovered = dnc.recover_stuck_making(when=when)

    assert [row['id'] for row in recovered] == ['20261218_003036_ccc2ae']
    rows = {row['id']: row for row in dnc.load_queue()}
    assert rows['20261218_003036_ccc2ae']['status'] == 'failed'
    assert rows['20261218_003036_ccc2ae']['posted_at'] is None
    assert 'interrupted' in rows['20261218_003036_ccc2ae']['error'].lower()
    assert rows['20261218_003036_ccc2ae']['updated'] == when.isoformat()
    assert rows['fresh_making']['status'] == 'making'
    assert rows['ready_row']['status'] == 'approved'


def test_recover_stuck_making_frees_blocked_upcoming_slot(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    cfg = Config({})
    when = datetime(2026, 12, 18, 5, 0, tzinfo=timezone.utc)
    slot = dnc.next_to_make(cfg, when=when)
    assert slot is not None

    dnc.save_queue([
        {
            'id': 'stuck_for_slot',
            'pillar': 'news',
            'format': 'image',
            'for_slot': slot,
            'created': (when - timedelta(hours=2)).isoformat(),
            'status': 'making',
        },
    ])
    assert dnc.next_to_make(cfg, when=when) != slot

    dnc.recover_stuck_making(when=when)

    assert dnc.next_to_make(cfg, when=when) == slot


def test_runner_startup_recovers_stuck_making_and_clears_stale_lock(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    runner = _load_runner()
    control = tmp_path / 'control'
    control.mkdir(parents=True, exist_ok=True)
    lock = control / 'debugandchill.lock'
    monkeypatch.setattr(runner, 'HOME', tmp_path)
    monkeypatch.setattr(runner, 'LOCK', lock)
    monkeypatch.setattr(runner, 'LOG', control / 'debugandchill.log')
    monkeypatch.setattr(runner, 'environment', lambda cfg: None)
    monkeypatch.setattr(runner, 'prepare', lambda cfg: 0)
    monkeypatch.setattr(dnc, 'write_schedule', lambda cfg: {})
    monkeypatch.setattr('src.config.load_config', lambda: Config({}))
    monkeypatch.setattr(sys, 'argv', ['run_debugandchill.py', '--prepare'])

    # Case 1: normal startup settles a >1h old 'making' row.
    dnc.save_queue([
        {
            'id': '20261218_003036_ccc2ae',
            'pillar': 'news',
            'format': 'image',
            'for_slot': '2026-12-18T07',
            'created': '2026-12-17T19:00:36Z',
            'status': 'making',
        },
    ])
    assert runner.main() == 0
    assert dnc.find('20261218_003036_ccc2ae')['status'] == 'failed'

    # Case 2: stale lock cleared settles even a recently created 'making' row left by the killed run.
    recent = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
    dnc.save_queue([
        {
            'id': 'mid_batch_hung',
            'pillar': 'news',
            'format': 'image',
            'for_slot': '2026-12-19T10',
            'created': recent,
            'status': 'making',
        },
    ])
    lock.write_text('', encoding='utf-8')
    old = time.time() - 7200
    os.utime(lock, (old, old))

    assert runner.main() == 0
    assert dnc.find('mid_batch_hung')['status'] == 'failed'
    assert not lock.exists()


def test_runner_make_settles_unhandled_making_row_on_error(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    runner = _load_runner()
    monkeypatch.setattr(runner, 'LOG', tmp_path / 'control' / 'debugandchill.log')
    # 29 Dec: without this the failure alert state went to HISTOLD_HOME's default, a relative
    # "D:\histold/control/..." path inside the repo on Linux CI, which got committed and broke
    # every Windows checkout (the laptop's hourly git reset) for four hours.
    alerts = tmp_path / 'control' / 'debugandchill-alerts.json'
    monkeypatch.setattr(runner, 'ALERTS', alerts)
    monkeypatch.setattr(telegram_control, 'notify', lambda *args, **kwargs: None)

    def broken_make_post(cfg, slot='', pillar='', fmt='', resume=None):
        dnc.save_queue([
            {
                'id': 'crashed_making',
                'pillar': 'news',
                'format': 'image',
                'for_slot': slot,
                'created': dnc.now(),
                'status': 'making',
            },
        ])
        raise RuntimeError('renderer crashed')

    monkeypatch.setattr(dnc, 'make_post', broken_make_post)

    assert runner.make(Config({}), slot='2026-12-18T07') == 1
    row = dnc.find('crashed_making')
    assert row['status'] == 'failed'
    assert 'RuntimeError: renderer crashed' in row['error']
    assert alerts.is_file()  # the alert state stayed in the test's own folder
