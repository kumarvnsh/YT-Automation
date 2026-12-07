import json
import os
import time
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from scripts import dispatch
from scripts import run_local_publish as runner
from src.config import Config


def proc(stdout='', returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr='')


class Dispatch(unittest.TestCase):
    def setUp(self):
        switch = mock.patch.object(dispatch, 'SWITCH_FILE', Path(tempfile.gettempdir()) / 'histold-no-switch.json')
        switch.start()
        self.addCleanup(switch.stop)

    def test_studio_hq_switch_overrides_config(self):
        with tempfile.TemporaryDirectory() as raw:
            switch = Path(raw) / 'switch.json'
            switch.write_text(json.dumps({'enabled': True}))
            with mock.patch.object(dispatch, 'SWITCH_FILE', switch):
                self.assertTrue(dispatch.local_enabled({'enabled': False}))
                switch.write_text(json.dumps({'enabled': False}))
                self.assertFalse(dispatch.local_enabled({'enabled': True}))
        self.assertTrue(dispatch.local_enabled({'enabled': True}))

    def test_cloud_when_local_production_is_off(self):
        with mock.patch.object(dispatch, 'load_config', return_value=Config({'local_production': {'enabled': False}})):
            self.assertFalse(dispatch.local_publish('short', '2026-11-22T11', False))

    def test_local_runner_started_with_the_slot(self):
        with tempfile.NamedTemporaryFile(suffix='.exe', delete=False) as python:
            cfg = Config({'local_production': {'enabled': True, 'python': python.name}})
        with mock.patch.object(dispatch, 'load_config', return_value=cfg), mock.patch.object(dispatch.subprocess, 'Popen') as popen:
            self.assertTrue(dispatch.local_publish('short', '2026-11-22T11', False))
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[0], python.name)
        self.assertEqual(cmd[-4:], ['--format', 'short', '--slot', '2026-11-22T11'])
        Path(python.name).unlink()

    def test_missing_local_python_uses_the_cloud(self):
        cfg = Config({'local_production': {'enabled': True, 'python': r'D:\nowhere\python.exe'}})
        with mock.patch.object(dispatch, 'load_config', return_value=cfg):
            self.assertFalse(dispatch.local_publish('short', '2026-11-22T11', False))


class Runner(unittest.TestCase):
    def test_silent_step_times_out_and_stops_its_children(self):
        with tempfile.TemporaryDirectory() as raw:
            marker = Path(raw) / 'orphan.txt'
            child = f"import time; from pathlib import Path; time.sleep(3); Path({str(marker)!r}).write_text('orphan')"
            command = [sys.executable, '-c',
                       f"import subprocess,sys,time; subprocess.Popen([sys.executable, '-c', {child!r}]); "
                       "print('render started', flush=True); time.sleep(60)"]
            started = time.monotonic()
            result = runner.stream(command, dict(os.environ), 1, Path(raw) / 'run.log')
            self.assertLess(time.monotonic() - started, 10)
            self.assertEqual(result.returncode, 124)
            self.assertIn('STATUS: TIMEOUT', result.stdout)
            time.sleep(3)
            self.assertFalse(marker.exists())

    def test_stream_preserves_output_and_exit_status(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / 'run.log'
            result = runner.stream([sys.executable, '-c', "print('finished'); raise SystemExit(7)"],
                                   dict(os.environ), 10, path)
            self.assertEqual(result.returncode, 7)
            self.assertEqual(result.stdout, 'finished\n')
            self.assertEqual(path.read_text(), 'finished\n')

    def test_an_upload_timeout_cannot_start_a_replacement_publish(self):
        with tempfile.TemporaryDirectory() as raw:
            result = runner.stream([sys.executable, '-c',
                                    "import time; print('  → step: upload', flush=True); time.sleep(60)"],
                                   {**os.environ, 'PYTHONUTF8': '1'}, 1, Path(raw) / 'run.log')
        with mock.patch.object(runner, 'run') as run, mock.patch.object(runner, 'drop_carry'):
            self.assertEqual(runner.finish(self.args(), 'TIMEOUT', result.stdout, 'reserved', {}), 1)
            run.assert_not_called()
        self.assertIn('unconfirmed', result.stdout)

    def test_timeout_is_not_reported_as_a_success_or_retried(self):
        with mock.patch.object(runner, 'stream', return_value=proc('STATUS: DONE\nSTATUS: TIMEOUT', 124)) as stream:
            self.assertEqual(runner.step_loop(self.args(), {})[0], 'TIMEOUT')
            stream.assert_called_once()

    def args(self, **extra):
        return SimpleNamespace(format='short', slot='2026-11-22T11', dry_run=False, no_upload=False,
                               no_fallback=False, stamp='T', **extra)

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.logs = mock.patch.object(runner, 'LOG_DIR', Path(self.folder.name))
        self.logs.start()
        self.notify = mock.patch.object(runner, 'notify')
        self.sent = self.notify.start()

    def tearDown(self):
        self.notify.stop()
        self.logs.stop()
        self.folder.cleanup()

    def test_fallback_releases_the_claim_then_starts_the_paid_cloud_run(self):
        calls = []
        with mock.patch.object(runner, 'run', side_effect=lambda cmd, **kw: calls.append(cmd) or proc()), \
                mock.patch.object(runner, 'newest_stage', return_value=None):
            self.assertEqual(runner.fall_back(self.args(), 'plans capped', 'slot-2026-11-22T11', {}), 0)
        self.assertEqual(calls[0][1:4], ['scripts/claim_histold_publish.py', '--release', 'slot-2026-11-22T11'])
        self.assertEqual(calls[1][1:3], ['workflow', 'run'])
        self.assertIn('format=short', calls[1])
        self.assertNotIn('scheduled=true', ' '.join(calls[1]))  # a late fallback must not hit the slot-hour gate
        self.assertIn('paid cloud run', self.sent.call_args.args[0])

    def test_previews_never_fall_back(self):
        with mock.patch.object(runner, 'run', return_value=proc()) as run, mock.patch.object(runner, 'newest_stage', return_value=None):
            preview = SimpleNamespace(**{**vars(self.args()), 'no_upload': True})
            self.assertEqual(runner.fall_back(preview, 'x'), 1)
        run.assert_not_called()

    def test_pre_upload_failure_is_retried_but_upload_is_not(self):
        outputs = iter([proc("  !! step 'render' failed: boom\nSTATUS: ERROR boom", 1), proc('STATUS: DONE  url')])
        with mock.patch.object(runner, 'stream', side_effect=lambda *a, **k: next(outputs)), mock.patch.object(runner.time, 'sleep'):
            self.assertEqual(runner.step_loop(self.args(), {})[0], 'DONE')
        outputs = iter([proc("  !! step 'upload' failed: boom\nSTATUS: ERROR boom", 1)])
        with mock.patch.object(runner, 'stream', side_effect=lambda *a, **k: next(outputs)), mock.patch.object(runner.time, 'sleep'):
            self.assertEqual(runner.step_loop(self.args(), {})[0], 'ERROR')

    def test_an_upload_that_never_connected_waits_for_the_internet_and_retries(self):
        dns = ("  !! step 'upload' failed: HTTPSConnectionPool(host='api.github.com', port=443): Max retries exceeded with "
               "url: /repos/x/releases/tags/auto-media (Caused by NameResolutionError(\"Failed to resolve 'api.github.com'\"))\n"
               "STATUS: ERROR x")
        outputs = iter([proc(dns, 1), proc('STATUS: DONE  url')])
        with mock.patch.object(runner, 'stream', side_effect=lambda *a, **k: next(outputs)), \
                mock.patch.object(runner, 'wait_for_internet', return_value=True) as wait:
            self.assertEqual(runner.step_loop(self.args(), {})[0], 'DONE')
        wait.assert_called_once()

    def test_an_upload_cut_off_mid_request_is_never_retried(self):
        cut = "  !! step 'upload' failed: ('Connection aborted.', RemoteDisconnected('closed'))\nSTATUS: ERROR x"
        outputs = iter([proc(cut, 1)])
        with mock.patch.object(runner, 'stream', side_effect=lambda *a, **k: next(outputs)), \
                mock.patch.object(runner, 'wait_for_internet', return_value=True) as wait:
            self.assertEqual(runner.step_loop(self.args(), {})[0], 'ERROR')
        wait.assert_not_called()

    def test_offline_retries_stop_after_the_limit(self):
        dns = "  !! step 'upload' failed: getaddrinfo failed\nSTATUS: ERROR x"
        with mock.patch.object(runner, 'stream', return_value=proc(dns, 1)) as stream, \
                mock.patch.object(runner, 'wait_for_internet', return_value=True):
            self.assertEqual(runner.step_loop(self.args(), {})[0], 'ERROR')
        self.assertEqual(stream.call_count, runner.OFFLINE_UPLOAD_RETRIES + 1)

    def test_exhausted_plans_are_not_retried_locally(self):
        outputs = iter([proc("  !! step 'script' failed: No plan provider could do script\nSTATUS: ERROR x", 1)])
        with mock.patch.object(runner, 'stream', side_effect=lambda *a, **k: next(outputs)), mock.patch.object(runner.time, 'sleep') as sleep:
            self.assertEqual(runner.step_loop(self.args(), {})[0], 'ERROR')
        sleep.assert_not_called()


class CarryOver(unittest.TestCase):
    """Owner's rule (29 Nov): a video whose upload failed only because the laptop was offline goes out at the
    next run of its format instead of a new video, and never when the upload may have reached a platform."""
    DNS = "  !! step 'upload' failed: getaddrinfo failed\nSTATUS: ERROR x"

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        root = Path(self.folder.name)
        self.patches = [mock.patch.object(runner, 'LOG_DIR', root / 'logs'), mock.patch.object(runner, 'ROOT', root),
                        mock.patch.object(runner, 'CARRY', root / 'carry.json'), mock.patch.object(runner, 'notify'),
                        mock.patch.object(runner, 'run', return_value=proc())]
        started = [p.start() for p in self.patches]
        self.sent, self.run = started[3], started[4]

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.folder.cleanup()

    def stage(self, name='20261129_143008_312258_short', **state):
        path = runner.ROOT / 'output' / name
        path.mkdir(parents=True)
        (path / 'video.mp4').write_bytes(b'x')
        base = {'complete': False, 'no_upload': False, 'video': 'video.mp4',
                'target_steps': ['research', 'quality', 'thumbnail', 'upload'], 'done': ['research', 'quality', 'thumbnail']}
        (path / 'state.json').write_text(json.dumps({**base, **state}))
        return name

    def args(self, **extra):
        return SimpleNamespace(**{'format': 'short', 'slot': '2026-11-29T11', 'dry_run': False, 'no_upload': False,
                                  'no_fallback': False, 'stamp': 'T', 'stage': None, **extra})

    def test_offline_upload_is_carried_to_the_next_run_of_its_format_and_the_slot_given_back(self):
        name = self.stage()
        self.assertEqual(runner.finish(self.args(stage=name), 'ERROR', self.DNS, 'slot-2026-11-29T11', {}), 1)
        self.assertEqual(self.run.call_args.args[0][1:4], ['scripts/claim_histold_publish.py', '--release', 'slot-2026-11-29T11'])
        self.assertIn('next Histold short slot', self.sent.call_args.args[0])
        self.assertEqual(runner.next_carried('short'), name)
        self.assertIsNone(runner.next_carried('long'))

    def test_an_upload_that_may_have_posted_is_never_carried(self):
        name = self.stage()
        runner.carry_over(name, 'short', '2026-11-29T11')
        cut = "  !! step 'upload' failed: ('Connection aborted.', RemoteDisconnected('closed'))\nSTATUS: ERROR x"
        runner.finish(self.args(stage=name), 'ERROR', cut, 'k', {})
        self.assertIsNone(runner.next_carried('short'))
        self.assertIn('avoid a double post', self.sent.call_args.args[0])

    def test_a_carried_video_that_went_out_another_way_is_forgotten(self):
        name = self.stage(youtube_id='abc')
        runner.carry_over(name, 'short', None)
        self.assertIsNone(runner.next_carried('short'))
        self.assertEqual(runner.read_carry(), [])

    def test_a_successful_upload_clears_the_carry_over(self):
        name = self.stage()
        runner.carry_over(name, 'short', None)
        with mock.patch.object(runner, 'record_state', return_value='recorded'):
            self.assertEqual(runner.finish(self.args(stage=name), 'DONE', 'STATUS: DONE', 'k', {}), 0)
        self.assertEqual(runner.read_carry(), [])

    def test_made_ahead_run_uploads_the_carried_video_instead_of_making_one(self):
        name = self.stage()
        runner.carry_over(name, 'short', '2026-11-29T11')
        watcher = mock.Mock(ok=True, key='slot-2026-11-29T18', **{'is_alive.return_value': False})
        with mock.patch.object(runner, 'claim_worktree', return_value=Path('.')), \
                mock.patch.object(runner, 'SlotClaim', return_value=watcher), \
                mock.patch.object(runner, 'write_ahead'), \
                mock.patch.object(runner, 'produce_ahead') as produce, \
                mock.patch.object(runner, 'step_loop', return_value=('DONE', 'STATUS: DONE')) as upload, \
                mock.patch.object(runner, 'record_state', return_value='recorded'):
            self.assertEqual(runner.make_ahead(self.args(slot='2026-11-29T18'), {}, carried=name), 0)
        produce.assert_not_called()
        self.assertEqual(upload.call_args.args[0].stage, name)
        self.assertEqual(runner.read_carry(), [])


if __name__ == '__main__':
    unittest.main()


class WaitForReset(unittest.TestCase):
    """Owner's rule (22 Nov): when Claude and Codex are out of limits, wait for the reset, never paid credits."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        root = Path(self.folder.name)
        self.patches = [mock.patch.object(runner, 'LOG_DIR', root), mock.patch.object(runner, 'RETRY', root / 'retry.json'),
                        mock.patch.object(dispatch, 'RETRY_FILE', root / 'retry.json'),
                        mock.patch.object(dispatch, 'SWITCH_FILE', root / 'no-switch.json'), mock.patch.object(runner, 'notify')]
        self.sent = [p.start() for p in self.patches][-1]

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.folder.cleanup()

    def test_used_up_plans_release_the_slot_and_wait_without_paid_credits(self):
        args = SimpleNamespace(format='short', slot='2026-11-22T11', dry_run=False, no_upload=False, no_fallback=False, stamp='T')
        calls = []
        with mock.patch.object(runner, 'run', side_effect=lambda cmd, **kw: calls.append(cmd) or proc()), \
                mock.patch.object(runner, 'newest_stage', return_value=None), \
                mock.patch('src.plan_ai.next_ready_at', return_value=1_900_000_000.0):
            self.assertEqual(runner.defer(args, 'plans capped', 'slot-2026-11-22T11', {}), 0)
        self.assertEqual(calls[0][1:3], ['scripts/claim_histold_publish.py', '--release'])
        self.assertFalse(any('workflow' in cmd for cmd in calls))  # no paid cloud run
        waiting = json.loads(runner.RETRY.read_text())
        self.assertEqual((waiting['format'], waiting['retry_at'], waiting['attempts']), ('short', 1_900_000_000.0, 1))
        self.assertIn('No paid credits', self.sent.call_args.args[0])

    def test_dispatcher_retries_only_after_the_reset(self):
        runner.RETRY.write_text(json.dumps({'format': 'short', 'retry_at': 2000}))
        with tempfile.NamedTemporaryFile(suffix='.exe', delete=False) as python:
            cfg = Config({'local_production': {'enabled': True, 'python': python.name}})
        with mock.patch.object(dispatch, 'load_config', return_value=cfg), mock.patch.object(dispatch.subprocess, 'Popen') as popen:
            self.assertFalse(dispatch.retry_waiting_video(False, now=1000))
            self.assertTrue(dispatch.retry_waiting_video(False, now=3000))
        self.assertIn('--retry', popen.call_args.args[0])
        Path(python.name).unlink()


class ResetTime(unittest.TestCase):
    def test_reset_is_the_earlier_of_claude_and_codex(self):
        from src import plan_ai
        now = 100_000.0
        state = {'usage': {'claude': [now - 100, now - 50]}, 'cooldown': {'codex': now + 900}, 'last_error': {}}
        cfg = Config({'local_ai': {'claude': {'per_5h': 2, 'per_week': 100}}})
        with mock.patch.object(plan_ai, '_load', return_value=state):
            self.assertEqual(plan_ai.next_ready_at(cfg, now), now + 900)          # Codex rests 15 min
            state['cooldown'] = {'codex': now + 99_999}
            self.assertEqual(plan_ai.next_ready_at(cfg, now), now - 100 + 5 * 3600)  # Claude's oldest call ages out


class StaleLocks(unittest.TestCase):
    def test_only_old_locks_on_unfinished_videos_are_cleared(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            for name, complete in (('old_unfinished', False), ('old_finished', True), ('fresh', False)):
                stage = root / 'output' / name
                (stage / '.studio-hq-media-lock').mkdir(parents=True)
                (stage / 'state.json').write_text(json.dumps({'complete': complete}))
            old = time.time() - 3600
            for name in ('old_unfinished', 'old_finished'):
                os.utime(root / 'output' / name / '.studio-hq-media-lock', (old, old))
            with mock.patch.object(runner, 'ROOT', root), mock.patch.object(runner, 'log'):
                runner.clear_stale_locks()
            self.assertFalse((root / 'output' / 'old_unfinished' / '.studio-hq-media-lock').exists())
            self.assertTrue((root / 'output' / 'old_finished' / '.studio-hq-media-lock').exists())
            self.assertTrue((root / 'output' / 'fresh' / '.studio-hq-media-lock').exists())


class PublishPreview(unittest.TestCase):
    def test_only_a_finished_quality_passed_preview_is_accepted(self):
        with tempfile.TemporaryDirectory() as raw:
            root, source = Path(raw) / 'repo', Path(raw) / 'preview' / '20261122_105811_039795_short'
            source.mkdir(parents=True)
            (source / 'state.json').write_text(json.dumps({'complete': True, 'no_upload': True}))
            (source / 'quality.json').write_text(json.dumps({'passed': True}))
            with mock.patch.object(runner, 'ROOT', root), mock.patch.object(runner, 'log'):
                self.assertEqual(runner.prepare_preview(source), source.name)
                self.assertTrue((root / 'output' / source.name / 'state.json').is_file())
                (source / 'quality.json').write_text(json.dumps({'passed': False}))
                with self.assertRaises(SystemExit):
                    runner.prepare_preview(source)
                (source / 'quality.json').write_text(json.dumps({'passed': True}))
                (source / 'state.json').write_text(json.dumps({'complete': True, 'no_upload': True, 'youtube_id': 'x'}))
                with self.assertRaises(SystemExit):
                    runner.prepare_preview(source)

    def test_publish_runs_only_the_upload_of_that_stage(self):
        args = SimpleNamespace(format='short', dry_run=False, no_upload=False, stamp='T', stage='20261122_105811_039795_short')
        with tempfile.TemporaryDirectory() as raw, mock.patch.object(runner, 'LOG_DIR', Path(raw)), \
                mock.patch.object(runner, 'stream', return_value=proc('STATUS: DONE  url')) as stream:
            self.assertEqual(runner.step_loop(args, {})[0], 'DONE')
        self.assertEqual(stream.call_args.args[0][-4:], ['--stage', args.stage, '--force-upload', '--step'])


class EncodeQuality(unittest.TestCase):
    def test_laptop_gets_higher_quality_and_cloud_keeps_its_defaults(self):
        from src import video_builder as vb
        cfg = Config({'local_production': {'encode': {'preset': 'slow', 'crf': 17, 'frame_quality': 97}}})
        clean = {k: v for k, v in os.environ.items() if k not in ('FFMPEG_PRESET', 'FFMPEG_CRF', 'FRAME_JPEG_QUALITY')}
        with mock.patch.dict(os.environ, clean, clear=True):
            self.assertEqual(vb._crf_args(), [])  # cloud: x264 default, exactly as before
            self.assertEqual(vb.frame_quality(), 90)
            self.assertEqual(vb._encode_settings(Config({})), ('veryfast', '23'))
            with mock.patch.object(runner, 'run', return_value=proc('tok')), \
                    mock.patch.object(runner, 'secret_text', return_value='x'):
                env, _ = runner.tool_env(cfg)
            self.assertEqual((env['FFMPEG_PRESET'], env['FFMPEG_CRF'], env['FRAME_JPEG_QUALITY']), ('slow', '17', '97'))
            with mock.patch.dict(os.environ, env):
                self.assertEqual(vb._crf_args(), ['-crf', '17'])
                self.assertEqual(vb.frame_quality(), 97)
                self.assertEqual(vb._encode_settings(Config({})), ('slow', '17'))
