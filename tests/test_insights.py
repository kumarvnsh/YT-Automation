import unittest
from datetime import datetime, timedelta, timezone

from src.insights import evidence

NOW = datetime(2026, 11, 16, tzinfo=timezone.utc)


def video(n, region='europe', fb=200, fb_likes=0, ig=None, ig_likes=None, age=72, **extra):
    return {'title': f'Video {n}', 'region': region, 'series': 'decisions', 'length': 'concise',
            'fb': fb, 'fb_likes': fb_likes, 'ig': ig, 'ig_likes': ig_likes, 'yt': None, 'yt_likes': None,
            'yt_pct': None, 'ig_skip': None, 'at': (NOW - timedelta(hours=age)).isoformat(), **extra}


class InsightsTests(unittest.TestCase):
    def test_recent_uploads_and_unmeasured_videos_are_left_out(self):
        report = evidence([video(1, fb_likes=1), video(2, fb=None, fb_likes=None), video(3, age=2)], NOW)
        self.assertEqual(report['mature_videos'], 2)
        self.assertEqual(report['coverage'], 1)
        self.assertEqual(report['metric'], 'like_lift')
        self.assertEqual(report['working'], [])

    def test_zero_likes_no_longer_make_the_baseline_zero(self):
        # The old Facebook-only like rate had a median of 0 here, so nothing could be compared.
        videos = ([video(n, fb=300, fb_likes=0) for n in range(6)]
                  + [video(n + 10, region='japan', fb=50, fb_likes=0) for n in range(6)]
                  + [video(20, region='japan', fb=100, fb_likes=2)])
        report = evidence(videos, NOW)
        self.assertGreater(report['baseline_median'], 0)
        groups = {g['id']: g for g in report['groups']}
        # 0 likes from 300 views is stronger evidence of a low rate than 0 likes from 50 views.
        self.assertGreater(groups['region:japan']['median'], groups['region:europe']['median'])
        self.assertEqual([g['id'] for g in report['not_working']], ['region:europe'])

    def test_small_samples_cannot_be_declared_winners(self):
        videos = [video(n, fb_likes=n % 2) for n in range(12)] + [video(20, region='japan', fb_likes=40)]
        report = evidence(videos, NOW)
        japan = next(g for g in report['groups'] if g['id'] == 'region:japan')
        self.assertFalse(japan['enough_data'])
        self.assertNotIn('region:japan', [g['id'] for g in report['working']])

    def test_instagram_likes_count_against_instagram_norms(self):
        videos = ([video(n, fb=100, fb_likes=0, ig=100, ig_likes=3) for n in range(6)]
                  + [video(n + 10, region='japan', fb=100, fb_likes=1, ig=100, ig_likes=3) for n in range(6)])
        report = evidence(videos, NOW)
        self.assertEqual(report['channel_like_rates']['ig'], 0.03)
        self.assertEqual(report['working'][0]['id'], 'region:japan')
        self.assertTrue(all('like_lift' in v for v in report['best_videos']))

    def test_long_videos_are_excluded(self):
        report = evidence([video(1, fb_likes=1, format='long'), video(2, fb_likes=1)], NOW)
        self.assertEqual(report['mature_videos'], 1)


if __name__ == '__main__':
    unittest.main()
