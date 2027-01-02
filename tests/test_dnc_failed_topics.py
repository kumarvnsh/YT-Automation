import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src import debugandchill as dnc

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
import run_debugandchill as runner  # noqa: E402


def test_failed_topics_are_avoided_next_time(monkeypatch):
    prompts = []

    def fake_complete(cfg, kind, prompt, web=False):
        prompts.append(prompt)
        return json.dumps({'headline': "Unity's PingPong bounces a value", 'sources': []}), 'claude'

    monkeypatch.setattr(dnc.plan_ai, 'complete', fake_complete)
    monkeypatch.setattr(dnc, 'phase', lambda *a, **k: None)
    monkeypatch.setattr(dnc, 'web_prompt', lambda cfg, pillar, fmt, avoid, note: '; '.join(avoid) + ' | ' + note)
    monkeypatch.setattr(dnc, 'verify_sources', lambda cfg, pillar, post, reasons: reasons.append('x') or [])
    with pytest.raises(dnc.PostNotVerified) as failure:
        dnc.find_web_post(None, 'tip', 'image', [], attempts=2)
    assert failure.value.tried == ["Unity's PingPong bounces a value"] * 2
    assert "PingPong" in prompts[1] and 'DIFFERENT subject' in prompts[1]

    recent = datetime.now(timezone.utc).isoformat()
    old = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
    rows = [{'pillar': 'tip', 'status': 'failed', 'updated': recent, 'tried': ['Mathf.PingPong']},
            {'pillar': 'tip', 'status': 'failed', 'updated': old, 'tried': ['Ancient tip']},
            {'pillar': 'news', 'status': 'failed', 'updated': recent, 'tried': ['Other pillar']}]
    assert dnc.failed_topics(rows, 'tip') == ['Mathf.PingPong']


def test_same_failure_alerts_once_per_window():
    first = RuntimeError("No tip post could be verified (docs.unity.com: quote not found; 'Unity's PingPong A': 0")
    second = RuntimeError("No tip post could be verified (docs.unity.com: quote not found; 'Mathf.PingPong B': 0")
    other = RuntimeError('No news post could be verified (theverge.com: page not fetched)')
    t = 1_798_000_000
    assert runner.failure_alert_id(first, t) == runner.failure_alert_id(second, t + 3600)
    assert runner.failure_alert_id(first, t) != runner.failure_alert_id(other, t)
    assert runner.failure_alert_id(first, t) != runner.failure_alert_id(first, t + 7 * 3600)


def test_a_reply_with_two_json_objects_is_retried(monkeypatch):
    replies = iter(['{"headline": "A"} {"headline": "B"}', json.dumps({'headline': 'Good one', 'sources': []})])
    prompts = []

    def fake_complete(cfg, kind, prompt, web=False):
        prompts.append(prompt)
        return next(replies), 'claude'

    monkeypatch.setattr(dnc.plan_ai, 'complete', fake_complete)
    monkeypatch.setattr(dnc, 'phase', lambda *a, **k: None)
    monkeypatch.setattr(dnc, 'web_prompt', lambda cfg, pillar, fmt, avoid, note: note)
    monkeypatch.setattr(dnc, 'verify_sources', lambda cfg, pillar, post, reasons: [{'context': 'c'}])
    monkeypatch.setattr(dnc, '_checked', lambda cfg, post, passages, reasons: dict(post))
    post = dnc.find_web_post(None, 'news', 'reel', [], attempts=2)
    assert post['headline'] == 'Good one'
    assert 'exactly ONE JSON' in prompts[1]
