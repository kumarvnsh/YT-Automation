import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from src.config import Config
from src.tts import Voiceover, WordTiming, synthesize

class KokoroTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'voice.mp3'
        self.cfg = Config({'tts': {'provider': 'kokoro'}, 'production': {'strict_timing': True}})

    def test_selected_provider(self):
        voice = Voiceover(self.path, 1, [WordTiming('hello', .1, .6)], 'native')
        with patch('src.tts._synthesize_kokoro', return_value=voice), patch('src.tts._synthesize_edge') as edge:
            self.assertIs(synthesize(self.cfg, 'hello', self.path), voice)
            edge.assert_not_called()

    def test_worker_failure_falls_back_to_edge(self):
        voice = Voiceover(self.path, 1, [WordTiming('hello', .1, .6)], 'native')
        with patch('src.tts._synthesize_kokoro', side_effect=TimeoutError('worker timeout')), patch('src.tts._synthesize_edge', return_value=voice):
            self.assertIs(synthesize(self.cfg, 'hello', self.path), voice)

    def test_bad_native_timing_falls_back(self):
        bad = Voiceover(self.path, 1, [WordTiming('wrong', .1, .6)], 'native')
        good = Voiceover(self.path, 1, [WordTiming('hello', .1, .6)], 'native')
        with patch('src.tts._synthesize_kokoro', return_value=bad), patch('src.tts._synthesize_edge', return_value=good):
            self.assertIs(synthesize(self.cfg, 'hello', self.path), good)

    def test_chunk_offset_and_punctuation(self):
        from types import SimpleNamespace as Token
        from src.kokoro_voice import token_timings
        words = token_timings([Token(text='Hello', start_ts=.1, end_ts=.4), Token(text='!',start_ts=None,end_ts=None)], 2.0)
        self.assertEqual(words, [{'word': 'Hello', 'start': 2.1, 'end': 2.4}])

    def test_untimed_spoken_token_is_rejected(self):
        from types import SimpleNamespace as Token
        from src.kokoro_voice import token_timings
        with self.assertRaises(ValueError):
            token_timings([Token(text='hello', start_ts=None, end_ts=None)], 0)


class ChatterboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'voice.mp3'
        self.cfg = Config({'tts': {'provider': 'chatterbox'}, 'production': {'strict_timing': True}})
        self.good = Voiceover(self.path, 1, [WordTiming('hello', .1, .6)], 'forced_aligned')

    def test_selected_provider(self):
        with patch('src.tts._synthesize_chatterbox', return_value=self.good), patch('src.tts._synthesize_kokoro') as kokoro:
            voice = synthesize(self.cfg, 'hello', self.path)
            self.assertIs(voice, self.good)
            self.assertEqual(voice.provider, 'chatterbox')
            kokoro.assert_not_called()

    def test_failure_falls_back_to_kokoro(self):
        kokoro = Voiceover(self.path, 1, [WordTiming('hello', .1, .6)], 'native')
        with patch('src.tts._synthesize_chatterbox', side_effect=RuntimeError('cuda out of memory')), \
                patch('src.tts._synthesize_kokoro', return_value=kokoro), patch('src.tts._synthesize_edge') as edge:
            voice = synthesize(self.cfg, 'hello', self.path)
            self.assertEqual(voice.provider, 'kokoro')
            edge.assert_not_called()

    def test_misaligned_take_falls_back(self):
        bad = Voiceover(self.path, 1, [WordTiming('wrong', .1, .6)], 'forced_aligned')
        kokoro = Voiceover(self.path, 1, [WordTiming('hello', .1, .6)], 'native')
        with patch('src.tts._synthesize_chatterbox', return_value=bad), patch('src.tts._synthesize_kokoro', return_value=kokoro):
            self.assertEqual(synthesize(self.cfg, 'hello', self.path).provider, 'kokoro')

    def test_both_local_voices_fail_to_edge(self):
        edge = Voiceover(self.path, 1, [WordTiming('hello', .1, .6)], 'native')
        with patch('src.tts._synthesize_chatterbox', side_effect=OSError), patch('src.tts._synthesize_kokoro', side_effect=OSError), \
                patch('src.tts._synthesize_edge', return_value=edge):
            self.assertEqual(synthesize(self.cfg, 'hello', self.path).provider, 'edge')

    def test_chunks_keep_whole_sentences_under_limit(self):
        from src.chatterbox_voice import chunks
        text = 'Short one. ' * 30 + 'And a final question?'
        pieces = chunks(text, 60)
        self.assertTrue(all(len(p) <= 60 for p in pieces))
        self.assertEqual(' '.join(pieces), ' '.join(text.split()))
        self.assertTrue(all(p.endswith(('.', '?')) for p in pieces))

    def test_rushed_take_is_slowed_to_the_pace_cap(self):
        import shutil, subprocess
        from src.tts import _cap_pace, _ffprobe_duration
        if not shutil.which('ffmpeg'):
            self.skipTest('ffmpeg missing')
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'sine=d=4', '-ar', '24000', str(self.path)], check=True)
        cfg = Config({'tts': {'max_words_per_minute': 150}})
        slowed = _cap_pace(cfg, ' '.join(['word'] * 12), self.path, _ffprobe_duration(self.path))  # 180 wpm
        self.assertAlmostEqual(slowed, 4.8, delta=0.15)
        self.assertEqual(_cap_pace(cfg, 'two words', self.path, slowed), slowed)  # already slow: untouched

    def test_storyteller_plan_lifts_reveals_and_holds_before_them(self):
        from src.chatterbox_voice import plan
        steps = plan('Carver filed three federal patents at the National Archives over the years. '
                     'So what did he patent? A face cream. Ok.', 0.55)
        self.assertEqual([s['text'] for s in steps][-1], 'A face cream. Ok.')  # tiny fragment joined, not voiced alone
        setup, question, reveal = steps
        self.assertLess(setup['exaggeration'], reveal['exaggeration'])
        self.assertEqual(setup['pause'], 0.4)      # held breath before the short question
        self.assertEqual(question['pause'], 0.5)   # let the question hang
        self.assertEqual(reveal['pause'], 0.0)     # nothing after the last line
