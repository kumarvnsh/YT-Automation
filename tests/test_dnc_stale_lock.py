import importlib.util
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('run_debugandchill', ROOT / 'scripts' / 'run_debugandchill.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class StaleLockTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.lock = Path(self.dir.name) / 'debugandchill.lock'
        self.lock.write_text('4242', encoding='utf-8')
        patches = [mock.patch.object(runner, 'LOCK', self.lock), mock.patch.object(runner, 'log'),
                   mock.patch.object(runner.time, 'sleep')]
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


if __name__ == '__main__':
    unittest.main()
