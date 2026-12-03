"""Content evidence for local AI: deduplicated mature videos, measured in code.

The measure is smoothed like lift over YouTube, Facebook and Instagram (src/strategy.add_like_lift):
likes against what each platform's channel-wide rate predicts for the video's views, so 1.0 is the
channel average. Facebook-only like rate was used until Dec 2026, but most Shorts had 0 Facebook
likes, the channel median was 0, and no group could be compared with it.
"""
from datetime import datetime, timedelta, timezone
from statistics import median

from .strategy import add_like_lift

MIN_SAMPLE = 6
METRIC = 'like_lift'
METRIC_LABEL = 'like lift (likes vs expected across YouTube, Facebook and Instagram; 1.00 = channel average)'
# Dashboard video rows: views and likes per platform.
DASHBOARD_COUNTS = {'yt': ('yt_likes', 'yt'), 'fb': ('fb_likes', 'fb'), 'ig': ('ig_likes', 'ig')}


def evidence(videos: list[dict], now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    mature = [{**v} for v in videos if v.get('format', 'short') == 'short' and
              timedelta(hours=48) <= now - datetime.fromisoformat(v['at']) <= timedelta(days=28)]
    rates = add_like_lift(mature, DASHBOARD_COUNTS)
    known = [v for v in mature if v.get(METRIC) is not None]
    baseline = median(v[METRIC] for v in known) if known else None
    groups = []
    for dim in ('region', 'series', 'length', 'design'):
        for option in sorted({v[dim] for v in mature if v.get(dim)}):
            rows = [v for v in mature if v.get(dim) == option]
            lifts = [v[METRIC] for v in rows if v.get(METRIC) is not None]
            yt = [v['yt_pct'] for v in rows if v.get('yt_pct') is not None]
            skip = [v['ig_skip'] for v in rows if v.get('ig_skip') is not None]
            med = round(median(lifts), 3) if lifts else None
            groups.append({'id': f'{dim}:{option}', 'dimension': dim, 'option': option,
                           'n': len(rows), 'measured_n': len(lifts), 'median': med,
                           'vs_baseline_pct': round((med / baseline - 1) * 100, 1) if baseline and med is not None else None,
                           'yt_viewed_median': round(median(yt), 1) if yt else None,
                           'ig_skip_median': round(median(skip), 1) if skip else None,
                           'enough_data': len(lifts) >= MIN_SAMPLE})
    proven = [g for g in groups if g['enough_data']]
    working = sorted([g for g in proven if (g['vs_baseline_pct'] or 0) > 0], key=lambda g: -g['vs_baseline_pct'])
    weak = sorted([g for g in proven if (g['vs_baseline_pct'] or 0) < 0], key=lambda g: g['vs_baseline_pct'])

    def row(v):
        return {k: v.get(k) for k in ('title', 'series', 'region', 'length', 'at', 'yt_id', 'design', METRIC)}

    ranked = sorted(known, key=lambda v: -v[METRIC])
    return {'window_days': 28, 'min_age_hours': 48, 'min_sample': MIN_SAMPLE,
            'mature_videos': len(mature), 'coverage': len(known),
            'baseline_median': round(baseline, 3) if baseline is not None else None,
            'metric': METRIC, 'metric_label': METRIC_LABEL,
            'channel_like_rates': {p: round(r, 5) for p, r in rates.items() if r is not None},
            'groups': groups, 'working': working, 'not_working': weak,
            'best_videos': [row(v) for v in ranked[:5]],
            'weak_videos': [row(v) for v in reversed(ranked[-5:])],
            'limitations': ['Like lift compares each video\'s likes on YouTube, Facebook and Instagram with what that '
                            'platform\'s channel-wide like rate predicts for its views; 1.00 is the channel average. Videos '
                            'with few views are pulled toward 1.00, so small gaps are not meaningful. Snapshot ages differ.',
                            'These are associations, not proof that a title, region or series caused performance.',
                            'Facebook per-video watch time, shares, followers and earnings are unavailable in the current performance exports. Page earnings, when present separately, cannot be attributed to videos.',
                            'No viewer geography or audience-active-hours data is available; targeting is not verified audience location.']}
