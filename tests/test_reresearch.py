import unittest

from src import pipeline


class ReresearchTest(unittest.TestCase):
    def fail(self):
        return ValueError('duplicate topic rejected: Napoleon find (same story as 2026-11-09: The Stone)')

    def test_a_repeated_story_sends_the_stage_back_to_research(self):
        st = {'done': ['research'], 'research': {'topic': 'x'}}
        pipeline._queue_reresearch(st, 'script', self.fail())
        self.assertEqual(st['done'], [])
        self.assertNotIn('research', st)
        self.assertEqual(st['rejected_stories'], ['Napoleon find (same story as 2026-11-09: The Stone)'])

    def test_at_most_two_fresh_researches(self):
        st = {'done': ['research'], 'research': {}}
        for _ in range(3):
            st['done'] = ['research']
            pipeline._queue_reresearch(st, 'script', self.fail())
        self.assertEqual(st['reresearches'], 2)
        self.assertEqual(st['done'], ['research'])

    def test_other_failures_and_chosen_topics_are_left_alone(self):
        st = {'done': ['research'], 'research': {}}
        pipeline._queue_reresearch(st, 'script', ValueError('model timed out'))
        pipeline._queue_reresearch(st, 'voiceover', self.fail())
        self.assertEqual(st['done'], ['research'])
        st['overrides'] = {'topic': 'Rosetta'}
        pipeline._queue_reresearch(st, 'script', self.fail())
        self.assertEqual(st['done'], ['research'])


if __name__ == '__main__':
    unittest.main()
