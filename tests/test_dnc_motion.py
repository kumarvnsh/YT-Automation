import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src import debugandchill as dnc
from src import dnc_motion as m
from src.config import Config


def word(start):
    return SimpleNamespace(word='w', start=start, end=start + .2)


class Motion(unittest.TestCase):
    def test_code_is_coloured_by_kind(self):
        kinds = dict((t, k) for t, k in m.tokens('public void Run() { var x = "hi"; // done\n}') if k != 'space')
        self.assertEqual(kinds['public'], 'keyword')
        self.assertEqual(kinds['Run'], 'call')
        self.assertEqual(kinds['"hi"'], 'string')
        self.assertEqual(kinds['// done'], 'comment')
        self.assertNotIn('<T>', m.highlight('List<T> items'))
        self.assertIn('&lt;', m.highlight('List<T> items'))

    def test_typing_runs_between_its_times_and_keeps_code_indented(self):
        html, times = m.typed('ab cd', 1.0, 2.0)
        self.assertEqual(len(times), 5)
        self.assertEqual(times[0], 1.0)
        self.assertLess(times[-1], 2.0)
        self.assertIn('class="wd"', html)
        code, _ = m.typed('if x:\n    go()', 0, 1, 'code')
        self.assertIn('<br>', code)
        self.assertEqual(code.count('class="wd"'), 3)  # if, x:, go()
        self.assertEqual(code.count('>&nbsp;<') + code.count('> <'), 5)  # the space after "if" and four of indent

    def test_scenes_start_when_their_line_is_spoken(self):
        lines = ['one two three', 'four five six', 'seven eight nine']
        words = [word(i * .5) for i in range(9)]
        windows = m.scene_windows(lines, words, 4.6)
        self.assertEqual(windows[0][0], 0.0)
        self.assertAlmostEqual(windows[1][0], 1.5 - .12)
        self.assertAlmostEqual(windows[-1][1], 4.6 + m.TAIL)
        squeezed = m.scene_windows(lines, [word(0)] * 9, 1.0)
        self.assertGreaterEqual(squeezed[1][0] - squeezed[0][0], 1.0)

    def test_caption_cards_stop_at_sentences_and_scene_changes(self):
        words = [SimpleNamespace(word=w, start=i * .3, end=i * .3 + .25) for i, w in enumerate('it costs nothing. Add one line and draw'.split())]
        groups = [' '.join(w.word for w in g) for g in m.caption_groups(words, [1.7])]
        self.assertEqual(groups, ['it costs nothing.', 'Add one line', 'and draw'])

    def test_every_scene_has_something_to_say(self):
        lines = m.spoken_lines({'narration': ['Hook.', ''], 'headline': 'h'}, [{'kind': 'cover'}, {'title': 'Star it'}, {}])
        self.assertEqual(lines, ['Hook.', 'Star it', 'h'])

    def test_scene_kinds(self):
        self.assertEqual(m.scene_kind({}, 0, 4), 'cover')
        self.assertEqual(m.scene_kind({'code': 'npm install -g tool'}, 1, 4), 'terminal')
        self.assertEqual(m.scene_kind({'code': 'x = 1\ny = 2'}, 1, 4), 'code')
        self.assertEqual(m.scene_kind({'text': 't'}, 2, 4), 'text')
        self.assertEqual(m.scene_kind({'text': 't'}, 3, 4), 'end')

    def test_scene_html_types_and_tracks_progress(self):
        html, clicks = m.scene_html({'headline': 'Hello world'}, 'tip', {'kind': 'cover'}, 0, 3, 4.0, accent='#f0883e',
                                    tab='dev_tip.cs', label='DEV TIP', fonts_css='', art_uri='data:x')
        self.assertEqual(len(clicks), len('Hello world'))
        self.assertEqual(html.count('class="seg '), 3)
        self.assertIn('seg now', html)
        self.assertIn("url('data:x')", html)

    def test_effects_track_is_quiet_and_as_long_as_the_reel(self):
        with tempfile.TemporaryDirectory() as folder:
            path = m.write_effects(Path(folder) / 'fx.wav', 3.0, [1.0, 2.0], [.5 + i * .02 for i in range(40)])
            with wave.open(str(path)) as w:
                self.assertAlmostEqual(w.getnframes() / w.getframerate(), 3.0, places=2)
                frames = w.readframes(w.getnframes())
            peak = max(abs(int.from_bytes(frames[i:i + 2], 'little', signed=True)) for i in range(0, len(frames), 2))
            self.assertLess(peak, 32767 * .15)

    def test_reel_settings_drop_histold_branding(self):
        cfg = m.reel_config(Config({'video': {'branding': {'enabled': True}, 'effects_file': 'x.wav'}, 'production': {'enabled': True}}))
        self.assertFalse(cfg.get('video.branding.enabled'))
        self.assertFalse(cfg.get('production.enabled'))
        self.assertIsNone(cfg.get('video.effects_file'))
        self.assertEqual(cfg.get('video.short.height'), 1920)


class Fallback(unittest.TestCase):
    def test_a_failed_animated_reel_falls_back_to_the_slideshow(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with mock.patch.object(dnc, 'POSTS', root), mock.patch.object(dnc, 'CONTROL', root / 'none.json'), \
                    mock.patch('src.dnc_motion.build_reel', side_effect=RuntimeError('no chromium')), \
                    mock.patch.object(dnc, 'render_slides', return_value=[root / 'frame01.jpg']) as slides, \
                    mock.patch.object(dnc, 'build_reel', return_value=root / 'reel.mp4'):
                files = dnc.make_reel(Config({}), {'slides': [{}]}, 'tip', root, None, 'p1')
            self.assertEqual(files, [root / 'reel.mp4', root / 'frame01.jpg'])
            slides.assert_called_once()
            self.assertIn('Animated reel failed', (root / 'live.json').read_text())


class CodeWrap(unittest.TestCase):
    def test_code_words_stay_whole_but_long_urls_may_break(self):
        from src import dnc_motion
        html, _ = dnc_motion.typed('Rigidbody body = GetComponent<Rigidbody>();', 0, 2, 'code')
        self.assertIn('<span class="wd">', html)
        self.assertEqual(html.count('<span class="wd">'), 4)  # Rigidbody, body, =, GetComponent<Rigidbody>();
        long, _ = dnc_motion.typed('https://github.com/someone/a-very-long-repository-name.git', 0, 2, 'code')
        self.assertNotIn('<span class="wd">', long)
