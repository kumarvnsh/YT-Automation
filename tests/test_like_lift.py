from datetime import timedelta

import pytest

from src import strategy
from tests.test_strategy import NOW, cfg


def row(yt=(0, 0), fb=(0, 0), ig=(0, 0), **extra):
    """(likes, views) per platform; views 0 means not measured there."""
    out = dict(extra)
    for key, (likes, views) in (('yt', yt), ('fb', fb), ('ig', ig)):
        out[f'{key}_likes_n'], out[f'{key}_views_n'] = (likes, views) if views else (None, None)
    return out


def test_zero_likes_from_many_views_ranks_below_zero_likes_from_few():
    videos = [row(yt=(0, 200)), row(yt=(0, 5)), row(yt=(4, 100))]
    strategy.score(videos, 'pooled', like_rate_only=True)
    many, few, liked = (v['score'] for v in videos)
    assert liked > few > many  # the old YouTube-only scoring tied the two zero-like videos


def test_platform_norms_are_respected():
    # Instagram likes run ~20x Facebook's; 3 Instagram likes on 100 views is average, not a win
    # over a video with 1 Facebook like on 100 views (10x the Facebook norm of 0.1%).
    videos = ([row(fb=(1, 1000)) for _ in range(9)] + [row(ig=(30, 1000)) for _ in range(9)]
              + [row(ig=(3, 100)), row(fb=(1, 100))])
    strategy.add_like_lift(videos)
    assert videos[-1]['like_lift'] > videos[-2]['like_lift']


def test_lift_is_one_at_channel_average_and_none_when_unmeasured():
    videos = [row(yt=(1, 100)), row(yt=(1, 100)), row()]
    rates = strategy.add_like_lift(videos)
    assert rates['yt'] == pytest.approx(0.01) and rates['fb'] is None
    assert videos[0]['like_lift'] == pytest.approx(1.0) and videos[2]['like_lift'] is None
    assert not strategy.scorable(videos[2], 'pooled') and strategy.scorable(videos[0], 'pooled')


def test_config_switches_scoring_without_touching_primary_platform():
    chosen = cfg()
    chosen.raw['editorial'].update(primary_platform='youtube', like_rate_only=True)
    assert strategy.scoring_platform(chosen) == 'youtube'
    chosen.raw['editorial']['like_rate_pool'] = 'all'
    assert strategy.scoring_platform(chosen) == 'pooled'


def test_build_with_pooled_scoring_uses_every_platform_and_reports_it():
    chosen = cfg()
    chosen.raw['editorial'].update(primary_platform='youtube', like_rate_only=True, like_rate_pool='all')
    index, best = [], {'yt': {}, 'ig': {}, 'fb': {}}
    for i in range(12):
        region = 'japan' if i < 6 else 'india'
        index.append({'video_id': f'v{i}', 'instagram_id': f'ig{i}', 'title': f'{region} {i}', 'editorial_slot': i,
                      'category': 'mistakes', 'editorial_region': region, 'duration_variant': 'concise',
                      'published_at': (NOW - timedelta(days=3)).isoformat()})
        best['yt'][f'v{i}'] = {'views': 15, 'likes': 0}  # YouTube alone cannot separate them
        best['ig'][f'ig{i}'] = {'views': 100, 'likes': 6 if region == 'japan' else 1}
    plan = strategy.build(chosen, index, best, NOW)
    assert plan['videos_scored'] == 12 and plan['primary_platform'] == 'youtube'
    assert plan['evaluation_metric'] == 'smoothed like lift, all platforms'
    assert plan['weights']['region']['japan'] > plan['weights']['region']['india']
