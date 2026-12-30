from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

from src import debugandchill as dnc
from src.config import Config


def _load_runner():
    path = Path(__file__).resolve().parent.parent / 'scripts' / 'run_debugandchill.py'
    spec = importlib.util.spec_from_file_location('run_debugandchill_recovery_test', path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _setup_queue(tmp_path: Path, monkeypatch, rows: list[dict]) -> None:
    monkeypatch.setattr(dnc, 'POSTS', tmp_path)
    monkeypatch.setattr(dnc, 'QUEUE', tmp_path / 'queue.json')
    monkeypatch.setattr(dnc, 'CONTROL', tmp_path / 'control.json')
    dnc.save_queue(rows)


def test_recover_stuck_posting_settles_stale_rows_and_keeps_active_ones(tmp_path, monkeypatch):
    reel_file = tmp_path / 'reel.mp4'
    reel_file.write_bytes(b'mp4')
    rows = [
        {
            'id': '20261216_183047_ccf12d',
            'for_slot': '2026-12-16T23',
            'publish_slot': '2026-12-16T23',
            'format': 'reel',
            'files': [str(reel_file)],
            'caption': 'Reel 1',
            'status': 'posting',
            'posted_at': None,
            'error': None,
            'facebook_id': None,
            'instagram_id': None,
            'updated': '2026-12-16T23:02:00+00:00',
        },
        {
            'id': '20261216_203015_fdfb61',
            'for_slot': '2026-12-17T02',
            'publish_slot': '2026-12-17T02',
            'format': 'reel',
            'files': [str(reel_file)],
            'caption': 'Reel 2',
            'status': 'posting',
            'posted_at': None,
            'error': None,
            'facebook_id': None,
            'instagram_id': None,
            'updated': '2026-12-17T02:01:00+00:00',
        },
        {
            'id': 'stale_partly',
            'for_slot': '2026-12-17T06',
            'format': 'reel',
            'status': 'posting',
            'facebook_id': 'fb_123',
            'instagram_id': None,
            'updated': '2026-12-17T06:01:00+00:00',
        },
        {
            'id': 'stale_both',
            'for_slot': '2026-12-17T10',
            'format': 'reel',
            'status': 'posting',
            'posted_at': None,
            'facebook_id': 'fb_456',
            'instagram_id': 'ig_456',
            'updated': '2026-12-17T10:01:00+00:00',
        },
        {
            'id': 'active_now',
            'for_slot': '2026-12-22T04',
            'format': 'reel',
            'status': 'posting',
            'facebook_id': None,
            'instagram_id': None,
            'updated': '2026-12-22T03:55:00+00:00',
        },
    ]
    _setup_queue(tmp_path, monkeypatch, rows)
    now = datetime(2026, 12, 22, 4, 0, 6, tzinfo=timezone.utc)

    recovered = dnc.recover_stuck_posting(when=now)
    assert [r['id'] for r in recovered] == [
        '20261216_183047_ccf12d',
        '20261216_203015_fdfb61',
        'stale_partly',
        'stale_both',
    ]

    saved = {r['id']: r for r in json.loads((tmp_path / 'queue.json').read_text(encoding='utf-8'))}
    for stuck_id in ('20261216_183047_ccf12d', '20261216_203015_fdfb61'):
        assert saved[stuck_id]['status'] == 'failed'
        assert saved[stuck_id]['error']
    assert saved['stale_partly']['status'] == 'partly_posted'
    assert saved['stale_partly']['error']
    assert saved['stale_both']['status'] == 'posted'
    assert saved['stale_both']['posted_at'] == now.isoformat()
    assert saved['stale_both']['error'] is None
    assert saved['active_now']['status'] == 'posting'

    # Recovered failed Reels are never auto-reposted on a later slot.
    assert dnc.claim_slot(Config({}), '2026-12-22T06', when=datetime(2026, 12, 22, 6, 5, tzinfo=timezone.utc)) is None


def test_recover_stuck_posting_falls_back_to_slot_timestamp(tmp_path, monkeypatch):
    _setup_queue(tmp_path, monkeypatch, [
        {
            'id': 'no_updated_row',
            'for_slot': '2026-12-16T23',
            'publish_slot': '2026-12-16T23',
            'status': 'posting',
            'facebook_id': None,
            'instagram_id': None,
        },
    ])
    now = datetime(2026, 12, 22, 4, 0, 6, tzinfo=timezone.utc)
    recovered = dnc.recover_stuck_posting(when=now)
    assert len(recovered) == 1
    assert recovered[0]['status'] == 'failed'


def test_runner_post_settles_posting_row_when_publish_raises(tmp_path, monkeypatch):
    _setup_queue(tmp_path, monkeypatch, [
        {
            'id': 'crash_reel',
            'headline': 'Stuck Reel',
            'format': 'reel',
            'status': 'approved',
            'facebook_id': None,
            'instagram_id': None,
        },
    ])
    runner = _load_runner()
    monkeypatch.setattr(runner, 'LOG', tmp_path / 'debugandchill.log')

    def fake_publish(cfg, post_id):
        dnc.update(post_id, status='posting', error=None)
        raise RuntimeError('meta upload timed out')

    sent = []
    monkeypatch.setattr(dnc, 'publish', fake_publish)
    monkeypatch.setattr(dnc, 'can_repost', lambda entry: True)
    monkeypatch.setattr('src.telegram_control.notify', lambda text, buttons=None: sent.append((text, buttons)))

    assert runner.post(Config({}), 'crash_reel') == 1
    row = dnc.find('crash_reel')
    assert row is not None
    assert row['status'] == 'failed'
    assert 'meta upload timed out' in (row.get('error') or '')
    assert len(sent) == 1
    assert 'Stuck Reel' in sent[0][0]
    assert sent[0][1] == runner.retry_button('crash_reel')


def test_reel_can_bring_its_own_instagram_cut(tmp_path, monkeypatch):
    from src import meta_uploader
    plain, own = tmp_path / 'reel.mp4', tmp_path / 'reel-ig.mp4'
    plain.write_bytes(b'a'), own.write_bytes(b'b')
    row = {'format': 'reel', 'status': 'approved', 'files': [str(plain)], 'caption': 'fb', 'caption_ig': 'ig'}
    _setup_queue(tmp_path, monkeypatch, [{'id': 'both', 'video_ig': str(own), **row}, {'id': 'one', 'video_ig': str(tmp_path / 'gone.mp4'), **row}])
    sent, removed = [], []
    monkeypatch.setattr(meta_uploader, '_host_video', lambda f: (f.name, lambda: removed.append(f.name)))
    monkeypatch.setattr(meta_uploader, '_publish_facebook_reel', lambda t, p, url, text, v, title='': sent.append(('fb', url)) or 'f')
    monkeypatch.setattr(meta_uploader, '_publish_instagram', lambda t, i, url, text, v: sent.append(('ig', url)) or 'i')
    monkeypatch.setattr(dnc, 'share_stories', lambda t, p, i, v, url, *a: sent.append(('story', url)))
    monkeypatch.setattr(dnc, 'token', lambda: 't')
    monkeypatch.setattr(dnc, 'phase', lambda *a, **k: None)
    monkeypatch.setattr(dnc, 'resolve_ids', lambda cfg, t: {'page_id': 'p', 'ig_user_id': 'i'})

    assert dnc.publish(Config({}), 'both')['status'] == 'posted'
    assert sent == [('fb', 'reel.mp4'), ('ig', 'reel-ig.mp4'), ('story', 'reel.mp4')]
    assert removed == ['reel.mp4', 'reel-ig.mp4']
    sent.clear()
    assert dnc.publish(Config({}), 'one')['status'] == 'posted'
    assert ('ig', 'reel.mp4') in sent
