import json
import tempfile
import time
import unittest
from pathlib import Path

from studio_hq import shotsnip_picks_view as view

PICK = '20261130-091500-a1b2c3'


def make(root: Path, options=3, created=None):
    picks = root / 'work' / 'animals' / 'picks'
    picks.mkdir(parents=True)
    rows = []
    for n in range(1, options + 1):
        clip = root / 'work' / 'animals' / f'clip{n}' / 'final.mp4'
        clip.parent.mkdir(parents=True)
        clip.write_bytes(b'mp4')
        (clip.parent / f'pick{n}.mp4').write_bytes(b'numbered')
        rows.append({'file': str(clip), 'preview': str(clip), 'title': f'Cat {n} falls',
                     'source': {'funny_score': 6 + n / 10, 'views': 1_200_000, 'laughs': {'laughing': 5, 'comments': 40, 'share': 0.12}}})
    (picks / f'{PICK}.json').write_text(json.dumps({'id': PICK, 'created_at': created or time.time(), 'options': rows}))
    return picks


class PicksView(unittest.TestCase):
    def test_lists_open_pick_with_numbered_previews_and_auto_time(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            make(root, created=1_764_490_000)
            media = {}
            rows = view.snapshot({'roots': {'shotsnip': str(root)}}, media)
            self.assertEqual(len(rows), 1)
            pick = rows[0]
            self.assertEqual([o['n'] for o in pick['options']], [1, 2, 3])
            self.assertTrue(media[pick['options'][1]['media']].endswith('pick2.mp4'))
            self.assertEqual(pick['options'][0]['laughing'], 5)
            self.assertIsNone(pick['choice'])
            self.assertEqual(view.wait_minutes({'roots': {'shotsnip': str(root)}}), 30)
            self.assertEqual(pick['auto_at'], '2025-11-30T08:36:40+00:00')

    def test_choice_writes_the_same_file_as_telegram_and_only_once(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            picks = make(root, options=2)
            config = {'roots': {'shotsnip': str(root)}}
            for body in ({'id': '../x', 'choice': '1'}, {'id': PICK, 'choice': '4'}, {'id': PICK, 'choice': 'yes'}):
                with self.assertRaises(ValueError):
                    view.check({'action': 'shotsnip_pick', **body})
            with self.assertRaises(ValueError):  # only two clips in this pick
                view.perform(config, {'action': 'shotsnip_pick', 'id': PICK, 'choice': '3'})
            self.assertIn('Clip 2', view.perform(config, {'action': 'shotsnip_pick', 'id': PICK, 'choice': '2'}))
            self.assertEqual(json.loads((picks / f'{PICK}.choice.json').read_text())['choice'], '2')
            with self.assertRaises(ValueError):  # Telegram or another tab already answered
                view.perform(config, {'action': 'shotsnip_pick', 'id': PICK, 'choice': 'skip'})
            self.assertEqual(view.snapshot(config, {})[0]['choice'], '2')

    def test_handled_pick_is_gone(self):
        with tempfile.TemporaryDirectory() as raw:
            config = {'roots': {'shotsnip': raw}}
            self.assertEqual(view.snapshot(config, {}), [])
            with self.assertRaises(ValueError):
                view.perform(config, {'action': 'shotsnip_pick', 'id': PICK, 'choice': '1'})

    def test_route_only_accepts_it_for_shotsnip(self):
        from studio_hq import dashboard_controls as dc
        with self.assertRaisesRegex(ValueError, 'belongs to Shotsnip'):
            dc.route({}, {'request_id': 'a' * 36, 'action': 'shotsnip_pick', 'channel': 'histold', 'id': PICK, 'choice': '1'})


if __name__ == '__main__':
    unittest.main()
