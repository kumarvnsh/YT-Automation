from src import debugandchill as dnc


def test_failed_repo_is_reported_and_skipped(monkeypatch):
    repo = {'full_name': 'someone/muse-prompts', 'url': 'u', 'readme': 'r', 'description': 'd',
            'language': 'Python', 'license': 'MIT', 'stars': 900}
    picked = []

    def fake_find(cfg, posted):
        picked.append(set(posted))
        return repo

    monkeypatch.setattr(dnc, 'find_repo', fake_find)
    monkeypatch.setattr(dnc, 'repo_post', lambda cfg, r, fmt: {'headline': 'h'})
    monkeypatch.setattr(dnc, '_checked', lambda cfg, post, passages, reasons: reasons.append('overstated') or None)
    monkeypatch.setattr(dnc, 'phase', lambda *a, **k: None)
    try:
        dnc.make_repo(None, 'image', set())
    except dnc.PostNotVerified as exc:
        assert 'someone/muse-prompts' in exc.tried
    else:
        raise AssertionError('expected PostNotVerified')
    assert 'someone/muse-prompts' in picked[1]  # skipped within the run, as before

    from datetime import datetime, timezone
    rows = [{'pillar': 'repo', 'status': 'failed', 'updated': datetime.now(timezone.utc).isoformat(),
             'tried': ['Someone/Muse-Prompts']}]
    assert {t.lower() for t in dnc.failed_topics(rows, 'repo')} == {'someone/muse-prompts'}
