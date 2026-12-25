import sys
import threading
import types
from pathlib import Path

from src import claude_motion


class _HangingBrowser:
    def new_page(self, **kwargs):
        return object()

    def close(self):
        threading.Event().wait()  # Chromium that never finishes closing


class _Playwright:
    def __enter__(self):
        return types.SimpleNamespace(chromium=types.SimpleNamespace(launch=lambda: _HangingBrowser()))

    def __exit__(self, *exc):
        return False


def test_render_pool_moves_on_when_a_worker_never_closes(monkeypatch, tmp_path):
    fake = types.ModuleType('playwright.sync_api')
    fake.sync_playwright = _Playwright
    monkeypatch.setitem(sys.modules, 'playwright.sync_api', fake)
    monkeypatch.setattr(claude_motion, '_render_scene', lambda page, html, seconds, fps, dest, preset: Path(dest))
    monkeypatch.setattr(claude_motion, 'RENDER_POOL_CLOSE_GRACE', 0.2)
    jobs = [(i, '<html></html>', 1.0, tmp_path / f'scene_{i}.mp4') for i in range(3)]
    done = {}
    runner = threading.Thread(target=lambda: done.update(claude_motion._render_parallel(jobs, 30, 'fast', (100, 100), 2)),
                              daemon=True)
    runner.start()
    runner.join(timeout=10)
    assert not runner.is_alive()
    assert sorted(done) == [0, 1, 2]
