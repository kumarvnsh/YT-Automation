import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('run_debugandchill', ROOT / 'scripts' / 'run_debugandchill.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

from src import debugandchill as dnc


class StaleLockTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.lock = Path(self.dir.name) / 'debugandchill.lock'
        self.lock.write_text('4242', encoding='utf-8')
        patches = [mock.patch.object(runner, 'LOCK', self.lock), mock.patch.object(runner, 'log'),
                   mock.patch.object(runner.time, 'sleep'),
                   mock.patch.object(runner, '_fallback_stale_pids', return_value=[])]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.dir.cleanup()

    def test_a_lock_nobody_holds_is_just_removed(self):
        with mock.patch.object(runner.os, 'kill') as kill:
            self.assertTrue(runner.clear_stale_lock())
        kill.assert_not_called()
        self.assertFalse(self.lock.exists())

    def test_a_hung_run_holding_the_lock_is_stopped_first(self):
        real_unlink = Path.unlink
        calls = []

        def unlink(path, missing_ok=False):
            calls.append(path)
            if len(calls) == 1:
                raise PermissionError('in use')
            real_unlink(path, missing_ok=missing_ok)

        with mock.patch.object(Path, 'unlink', unlink), \
                mock.patch.object(runner.os, 'name', 'nt'), \
                mock.patch.object(runner.subprocess, 'run') as run:
            self.assertTrue(runner.clear_stale_lock())
        self.assertEqual(run.call_args[0][0], ['taskkill', '/F', '/T', '/PID', '4242'])
        self.assertFalse(self.lock.exists())

    def test_gives_up_and_says_so_when_the_lock_cannot_be_freed(self):
        with mock.patch.object(Path, 'unlink', side_effect=PermissionError('in use')), \
                mock.patch.object(runner.os, 'kill'):
            self.assertFalse(runner.clear_stale_lock())
        self.assertIn('could not be stopped', ' '.join(str(a) for a in runner.log.call_args[0]))


class StaleLockFallbackTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.lock = self.root / 'debugandchill.lock'
        self.posts = self.root / 'posts'
        self.posts.mkdir()
        patches = [mock.patch.object(runner, 'LOCK', self.lock), mock.patch.object(runner, 'log'),
                   mock.patch.object(runner.time, 'sleep'), mock.patch.object(dnc, 'POSTS', self.posts)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.dir.cleanup()

    def test_empty_lock_stops_stale_pid_from_live_state(self):
        self.lock.write_text('', encoding='utf-8')
        stale = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
        (self.posts / 'live.json').write_text(json.dumps({'phase': 'researching', 'pid': 7777, 'heartbeat': stale}),
                                              encoding='utf-8')
        real_unlink = Path.unlink
        calls = []

        def unlink(path, missing_ok=False):
            calls.append(path)
            if len(calls) == 1:
                raise PermissionError('in use')
            real_unlink(path, missing_ok=missing_ok)

        with mock.patch.object(Path, 'unlink', unlink), \
                mock.patch.object(runner.os, 'name', 'nt'), \
                mock.patch.object(runner, '_stale_windows_runner_pids', return_value=[]), \
                mock.patch.object(runner.subprocess, 'run',
                                  return_value=subprocess.CompletedProcess([], 0, 'SUCCESS', '')) as run:
            self.assertTrue(runner.clear_stale_lock())
        self.assertEqual(run.call_args[0][0], ['taskkill', '/F', '/T', '/PID', '7777'])
        self.assertFalse(self.lock.exists())

    def test_live_state_ignores_fresh_or_idle_pid(self):
        fresh = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        (self.posts / 'live.json').write_text(json.dumps({'phase': 'researching', 'pid': 7777, 'heartbeat': fresh}),
                                              encoding='utf-8')
        self.assertEqual(runner._live_stale_pid(), 0)
        stale = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
        (self.posts / 'live.json').write_text(json.dumps({'phase': 'idle', 'pid': 7777, 'heartbeat': stale}),
                                              encoding='utf-8')
        self.assertEqual(runner._live_stale_pid(), 0)

    def test_empty_lock_falls_back_to_stale_windows_runner_process(self):
        self.lock.write_text('', encoding='utf-8')
        real_unlink = Path.unlink
        killed = False

        def fake_run(cmd, **kwargs):
            nonlocal killed
            if cmd[0] == 'powershell':
                return subprocess.CompletedProcess(cmd, 0, '8888\n', '')
            if cmd[:4] == ['taskkill', '/F', '/T', '/PID'] and cmd[4] == '8888':
                killed = True
                return subprocess.CompletedProcess(cmd, 0, 'SUCCESS', '')
            raise AssertionError(f'unexpected command: {cmd}')

        def unlink(path, missing_ok=False):
            if not killed:
                raise PermissionError('in use')
            real_unlink(path, missing_ok=missing_ok)

        with mock.patch.object(Path, 'unlink', unlink), \
                mock.patch.object(runner.os, 'name', 'nt'), \
                mock.patch.object(runner.subprocess, 'run', side_effect=fake_run):
            self.assertTrue(runner.clear_stale_lock())
        self.assertTrue(killed)
        self.assertFalse(self.lock.exists())

    def test_dead_lock_pid_falls_back_to_actual_runner_and_retries_unlink(self):
        self.lock.write_text('1111', encoding='utf-8')
        real_unlink = Path.unlink
        killed_actual = False
        after_kill = 0

        def fake_run(cmd, **kwargs):
            nonlocal killed_actual
            if cmd[0] == 'taskkill' and cmd[-1] == '1111':
                return subprocess.CompletedProcess(cmd, 128, '', 'ERROR: The process "1111" not found.')
            if cmd[0] == 'powershell':
                return subprocess.CompletedProcess(cmd, 0, '8888\n', '')
            if cmd[0] == 'taskkill' and cmd[-1] == '8888':
                killed_actual = True
                return subprocess.CompletedProcess(cmd, 0, 'SUCCESS', '')
            raise AssertionError(f'unexpected command: {cmd}')

        def unlink(path, missing_ok=False):
            nonlocal after_kill
            if not killed_actual:
                raise PermissionError('in use')
            after_kill += 1
            if after_kill == 1:
                raise PermissionError('handle still closing')
            real_unlink(path, missing_ok=missing_ok)

        with mock.patch.object(Path, 'unlink', unlink), \
                mock.patch.object(runner.os, 'name', 'nt'), \
                mock.patch.object(runner.subprocess, 'run', side_effect=fake_run):
            self.assertTrue(runner.clear_stale_lock())
        self.assertEqual(after_kill, 2)
        self.assertFalse(self.lock.exists())

    def test_logs_taskkill_error_when_stuck_runner_cannot_be_stopped(self):
        self.lock.write_text('4242', encoding='utf-8')

        def fake_run(cmd, **kwargs):
            if cmd[0] == 'taskkill':
                return subprocess.CompletedProcess(cmd, 1, '', 'ERROR: Access is denied.')
            return subprocess.CompletedProcess(cmd, 0, '', '')

        with mock.patch.object(Path, 'unlink', side_effect=PermissionError('in use')), \
                mock.patch.object(runner.os, 'name', 'nt'), \
                mock.patch.object(runner.subprocess, 'run', side_effect=fake_run):
            self.assertFalse(runner.clear_stale_lock())
        final_log = ' '.join(str(a) for a in runner.log.call_args[0])
        self.assertIn('could not be stopped', final_log)
        self.assertIn('Access is denied', final_log)


if __name__ == '__main__':
    unittest.main()
