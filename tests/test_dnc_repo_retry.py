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


def test_failed_repo_is_remembered_when_no_other_repo_is_left(monkeypatch):
    """30 Dec: a run that rejected a repo and then found no other candidate raised a plain RuntimeError, so the
    rejected repo was not stored and the next hour picked it again."""
    import pytest
    repo = {'full_name': 'someone/tequila', 'url': 'u', 'readme': 'r', 'description': 'd',
            'language': 'Python', 'license': 'MIT', 'stars': 900}

    def fake_find(cfg, posted):
        if repo['full_name'] in posted:
            raise RuntimeError('No new repo passed the checks (someone/tequila: already posted)')
        return repo

    monkeypatch.setattr(dnc, 'find_repo', fake_find)
    monkeypatch.setattr(dnc, 'repo_post', lambda cfg, r, fmt: {'headline': 'h'})
    monkeypatch.setattr(dnc, '_checked', lambda cfg, post, passages, reasons: reasons.append('overstated') or None)
    monkeypatch.setattr(dnc, 'phase', lambda *a, **k: None)
    with pytest.raises(dnc.PostNotVerified) as failure:
        dnc.make_repo(None, 'image', set())
    assert failure.value.tried == ['someone/tequila']


def test_no_repo_at_all_still_raises_the_plain_error(monkeypatch):
    import pytest

    def fake_find(cfg, posted):
        raise RuntimeError('No new repo passed the checks ()')

    monkeypatch.setattr(dnc, 'find_repo', fake_find)
    monkeypatch.setattr(dnc, 'phase', lambda *a, **k: None)
    with pytest.raises(RuntimeError) as failure:
        dnc.make_repo(None, 'image', set())
    assert not isinstance(failure.value, dnc.PostNotVerified)
