import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src import growth_lab as lab

NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
IMAGE = [['repo', 'image'], ['meme', 'image'], ['news', 'image'], ['tip', 'image'],
         ['meme', 'image'], ['dyk', 'image'], ['repo', 'image'], ['tip', 'image']]


def post(i, pillar='tip', fmt='image', days=5, growth=None):
    row = {'id': f'p{i}', 'pillar': pillar, 'format': fmt, 'posted_at': (NOW - timedelta(days=days, hours=i)).isoformat()}
    if growth:
        row['growth'] = growth
    return row


class GrowthLabTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        self.pause = self.folder / 'PAUSE'

    def tearDown(self):
        self.tmp.cleanup()

    def tick(self, rows, stats, **kw):
        kw.setdefault('now', NOW)
        return lab.tick('debugandchill', rows, stats, folder=self.folder, pause_file=self.pause, **kw)

    def state(self):
        return lab.load('debugandchill', self.folder)

    def test_new_test_starts_from_a_valid_proposal_and_alternates_arms(self):
        idea = json.dumps({'instruction': 'Open the headline with a concrete number or a surprising result.',
                           'hypothesis': 'Specific hooks earned the most saves.'})
        sent = []
        self.tick([], {}, analyst=lambda prompt: idea, notify=lambda text, key: sent.append(key))
        test = self.state()['style']['active']
        self.assertEqual(test['posts'], 30)  # owner, 7 Dec: Debug and Chill style tests run 30 posts
        self.assertEqual(len(sent), 1)
        rows = []
        for i in range(4):
            arm = lab.assign('debugandchill', rows, self.folder)
            rows.append({'id': str(i), 'growth': arm})
        self.assertEqual([r['growth']['arm'] for r in rows], ['variant', 'control', 'variant', 'control'])
        self.assertIn(test['instruction'], lab.prompt_note('debugandchill', rows[0]['growth'], self.folder))
        self.assertEqual(lab.prompt_note('debugandchill', rows[1]['growth'], self.folder), '')

    def test_unsafe_proposal_is_rejected_and_retried_later(self):
        bad = json.dumps({'instruction': 'Exaggerate the numbers so people comment YES and follow.', 'hypothesis': 'x'})
        self.tick([], {}, analyst=lambda prompt: bad)
        state = self.state()
        self.assertIsNone(state['style']['active'])
        self.assertTrue(state['propose_after'])
        calls = []
        self.tick([], {}, analyst=lambda prompt: calls.append(1) or bad, now=NOW + timedelta(hours=1))
        self.assertEqual(calls, [])

    def _running(self, instruction='Lead with the payoff in the first five words of the headline.'):
        state = lab.empty()
        state['style']['active'] = {'id': 'gs-1', 'instruction': instruction, 'hypothesis': '', 'start_slot': 0,
                                    'posts': lab.POSTS_PER_TEST, 'started': (NOW - timedelta(days=10)).isoformat()}
        lab.save('debugandchill', state, self.folder)

    def test_winner_is_promoted_into_every_prompt(self):
        self._running()
        rows, stats = [], {}
        for i in range(16):
            arm = 'variant' if i % 2 == 0 else 'control'
            rows.append(post(i, fmt='reel', growth={'test': 'gs-1', 'arm': arm}))
            stats[f'p{i}'] = {'ig_reach': 500 + i if arm == 'variant' else 10 + i}
        done = self.tick(rows, stats)
        state = self.state()
        self.assertEqual(state['style']['learned'][0]['id'], 'gs-1')
        self.assertIn('won', done[0])
        self.assertIn('payoff', lab.prompt_note('debugandchill', None, self.folder))

    def test_loser_is_dropped_early(self):
        self._running()
        rows, stats = [], {}
        for i in range(8):
            arm = 'variant' if i % 2 == 0 else 'control'
            rows.append(post(i, fmt='reel', growth={'test': 'gs-1', 'arm': arm}))
            stats[f'p{i}'] = {'ig_reach': 5 if arm == 'variant' else 300 + i}
        self.tick(rows, stats)
        state = self.state()
        self.assertEqual(state['style']['learned'], [])
        self.assertEqual(state['style']['history'][-1]['decision'], 'drop')

    def test_five_per_arm_or_images_alone_never_promote(self):
        # 7 Dec 2026: a rule was promoted on 5 vs 5 mixed posts; the owner's rule is 8 Reels per arm at 72h.
        self._running()
        rows, stats = [], {}
        for i in range(30):
            arm = 'variant' if i % 2 == 0 else 'control'
            fmt = 'reel' if i < 10 else 'image'
            rows.append(post(i, fmt=fmt, growth={'test': 'gs-1', 'arm': arm}))
            stats[f'p{i}'] = {'ig_reach': 500 + i if arm == 'variant' else 10 + i}
        self.tick(rows, stats)
        self.assertEqual(self.state()['style']['learned'], [])
        rows = [post(i, fmt='reel', days=2.5, growth={'test': 'gs-1', 'arm': 'variant' if i % 2 == 0 else 'control'})
                for i in range(16)]
        self.tick(rows, {f'p{i}': {'ig_reach': 500 if i % 2 == 0 else 10} for i in range(16)})
        self.assertEqual(self.state()['style']['learned'], [], 'posts younger than 72h must not decide')

    def test_young_posts_are_not_judged(self):
        self._running()
        rows = [post(i, days=1, growth={'test': 'gs-1', 'arm': 'variant' if i % 2 == 0 else 'control'}) for i in range(12)]
        stats = {f'p{i}': {'ig_reach': 100} for i in range(12)}
        self.tick(rows, stats)
        self.assertEqual(self.state()['style']['history'], [])

    def test_mix_change_waits_for_veto_window_then_applies(self):
        rows, stats = [], {}
        for i, pillar in enumerate(['tip'] * 5 + ['meme'] * 5 + ['repo'] * 4 + ['news'] * 4 + ['dyk'] * 4):
            rows.append(post(i, pillar=pillar))
            stats[f'p{i}'] = {'ig_reach': {'tip': 400, 'meme': 5, 'repo': 100, 'news': 90, 'dyk': 80}[pillar] + i}
        self.tick(rows, stats, base_rotations={'image': IMAGE})
        pending = self.state()['mix']['pending']
        self.assertEqual((pending['from'], pending['to']), ('meme', 'tip'))
        self.assertIsNone(self.state()['mix']['image_rotation'])
        self.tick(rows, stats, base_rotations={'image': IMAGE}, now=NOW + timedelta(hours=13))
        rotation = self.state()['mix']['image_rotation']
        self.assertEqual(sum(1 for r in rotation if r[0] == 'tip'), 3)
        self.assertEqual(sum(1 for r in rotation if r[0] == 'meme'), 1)
        self.assertEqual(lab.rotation('debugandchill', 'image', self.folder), rotation)

    def test_veto_cancels_the_planned_change(self):
        rows, stats = [], {}
        for i, pillar in enumerate(['tip'] * 5 + ['meme'] * 5):
            rows.append(post(i, pillar=pillar))
            stats[f'p{i}'] = {'ig_reach': 400 if pillar == 'tip' else 5}
        self.tick(rows, stats, base_rotations={'image': IMAGE})
        lab.owner_action('debugandchill', 'veto', self.folder, now=NOW)
        self.tick(rows, stats, base_rotations={'image': IMAGE}, now=NOW + timedelta(hours=13))
        state = self.state()
        self.assertIsNone(state['mix']['image_rotation'])
        self.assertEqual(state['mix']['history'][-1]['outcome'], 'vetoed')

    def test_mix_never_drops_a_pillar_or_exceeds_three_slots(self):
        scores = {'tip': {'median': .9, 'posts': 9}, 'dyk': {'median': .1, 'posts': 9}}
        self.assertIsNone(lab.propose_mix(IMAGE, scores))  # dyk has one slot only
        crowded = [['tip', 'image']] * 3 + [['meme', 'image']] * 3
        self.assertIsNone(lab.propose_mix(crowded, {'tip': {'median': .9, 'posts': 9}, 'meme': {'median': .1, 'posts': 9}}))

    def test_stored_reel_rotation_matches_the_planned_slots(self):
        # 15 Dec 2026: the lab stored [repo,tip,repo,tip,tip,dyk,news] while Reels were planned as
        # tip,repo,tip,repo,tip,dyk,news, so the stored mix showed tip/tip and disagreed with the schedule.
        reported = [[p, 'reel'] for p in ('repo', 'tip', 'repo', 'tip', 'tip', 'dyk', 'news')]
        planned = lab.spread_reels(reported, 6)
        self.assertEqual([p for p, _ in planned], ['tip', 'repo', 'tip', 'repo', 'tip', 'dyk', 'news'])
        self.assertEqual(lab.spread_reels(planned, 6), planned)  # a spaced-out deck keeps its order
        state = lab.empty()
        state['mix']['reel_rotation'] = reported
        lab.save('debugandchill', state, self.folder)
        self.tick([], {}, base_rotations={'image': IMAGE, 'reel': planned})
        self.assertEqual(self.state()['mix']['reel_rotation'], planned)

    def test_mix_change_does_not_put_the_same_pillar_back_to_back(self):
        deck = [[p, 'reel'] for p in ('repo', 'dyk', 'news', 'tip', 'dyk', 'tip', 'news')]
        idea = lab.propose_mix(deck, {'tip': {'median': .9, 'posts': 9}, 'dyk': {'median': .1, 'posts': 9}})
        pillars = [p for p, _ in idea['value']]
        self.assertTrue(all(pillars[i] != pillars[i - 1] for i in range(len(pillars))), pillars)
        self.assertEqual(lab.spread_reels(idea['value'], 6), idea['value'])

    def test_harmful_mix_change_is_undone(self):
        state = lab.empty()
        applied = NOW - timedelta(days=8)
        state['mix']['image_rotation'] = [['tip', 'image']] * 2
        state['mix']['last_change'] = {'id': 'x', 'stream': 'image', 'from': 'meme', 'to': 'tip', 'previous': IMAGE,
                                       'applied': applied.isoformat()}
        lab.save('debugandchill', state, self.folder)
        rows, stats = [], {}
        for i in range(10):
            at = applied - timedelta(days=3) + timedelta(hours=i) if i < 5 else applied + timedelta(days=2, hours=i)
            rows.append({'id': f'q{i}', 'pillar': 'tip', 'format': 'image', 'posted_at': at.isoformat()})
            stats[f'q{i}'] = {'ig_reach': 200 if i < 5 else 20}
        done = self.tick(rows, stats)
        self.assertEqual(self.state()['mix']['image_rotation'], IMAGE)
        self.assertTrue(any('undone' in text for text in done))

    def test_shotsnip_weights_move_one_step_and_never_to_zero(self):
        rows, stats = [], {}
        for i, group in enumerate(['animals'] * 8 + ['kids'] * 8 + ['fails'] * 8):
            rows.append({'id': f's{i}', 'pillar': group, 'format': 'short',
                         'posted_at': (NOW - timedelta(days=4, hours=i)).isoformat()})
            stats[f's{i}'] = {'views': {'animals': 9000, 'kids': 3000, 'fails': 100}[group] + i}
        sent = []
        lab.tick('shotsnip', rows, stats, base_weights={'animals': 1, 'kids': 1, 'fails': 1}, folder=self.folder,
                 pause_file=self.pause, now=NOW, notify=lambda text, key: sent.append(text))
        pending = lab.load('shotsnip', self.folder)['mix']['pending']
        self.assertEqual(pending['value'], {'animals': 2, 'kids': 1, 'fails': 1})
        self.assertTrue(sent[0].startswith('Growth lab · Shotsnip'))
        lab.tick('shotsnip', rows, stats, folder=self.folder, pause_file=self.pause, now=NOW + timedelta(hours=13))
        self.assertEqual(lab.weights('shotsnip', self.folder), {'animals': 2, 'kids': 1, 'fails': 1})
        few = {'animals': {'median': .9, 'posts': 9, 'raw': 20}, 'fails': {'median': .1, 'posts': 9, 'raw': 0}}
        self.assertIsNone(lab.propose_weights({'animals': 1, 'fails': 1}, few, 8, 50))  # too few views to act on
        self.assertIsNone(lab.propose_weights({'animals': 3, 'fails': 1},
                                              {'animals': {'median': .9, 'posts': 9}, 'fails': {'median': .1, 'posts': 9}}))
        self.assertEqual(lab.propose_weights({'animals': 1, 'fails': 2},
                                             {'animals': {'median': .9, 'posts': 9}, 'fails': {'median': .1, 'posts': 9}})['value'],
                         {'animals': 1, 'fails': 1})

    def test_half_posted_post_is_retried_once(self):
        rows = [{'id': 'a', 'status': 'partly_posted', 'updated': (NOW - timedelta(hours=2)).isoformat()},
                {'id': 'b', 'status': 'partly_posted', 'updated': (NOW - timedelta(minutes=5)).isoformat()},
                {'id': 'c', 'status': 'posted', 'updated': (NOW - timedelta(hours=2)).isoformat()}]
        calls = []
        self.tick(rows, {}, retry=lambda post_id: calls.append(post_id) or 'ok')
        self.tick(rows, {}, retry=lambda post_id: calls.append(post_id) or 'ok', now=NOW + timedelta(hours=1))
        self.assertEqual(calls, ['a', 'b'])

    def test_unknown_channel_is_refused(self):
        with self.assertRaises(ValueError):
            lab.tick('histold', [], {}, folder=self.folder)

    def test_pause_blocks_new_tests_and_changes(self):
        self.pause.write_text('')
        calls = []
        self.tick([], {}, analyst=lambda prompt: calls.append(1) or '{}')
        self.assertEqual(calls, [])
        self.pause.unlink()
        lab.owner_action('debugandchill', 'pause', self.folder, now=NOW)
        self.tick([], {}, analyst=lambda prompt: calls.append(1) or '{}')
        self.assertEqual(calls, [])
        self.assertTrue(lab.view('debugandchill', self.folder, self.pause)['paused'])


if __name__ == '__main__':
    unittest.main()
