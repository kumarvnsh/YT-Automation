"""Histold Shorts reach fixes (owner, 6 Dec 2026): open-loop hooks, famous anchors, repeat stories, stayed-to-watch."""
import json

from src import strategy, topics
from src.editorial import FAMOUS_ANCHOR, brief
from src.script_generator import hook_gap_error, validate_structure

LIGHTHOUSES = [
    {'title': 'Old Lighthouse Flames Wasted Nearly All of Their Light', 'hook': 'Lighthouse flames once wasted nearly all their light.', 'date': '2026-11-25'},
    {'title': 'A Glass Beehive Fixed Lighthouses That Were Wasting Their Light', 'hook': 'A bare flame wastes nearly all its light.', 'date': '2026-11-26'},
    {'title': 'Edison Marketed His Phonograph for Office Dictation, Not Music', 'hook': "Edison's phonograph was marketed for dictating letters.", 'date': '2026-11-28'},
]


def test_flat_answer_hooks_are_rejected_and_open_loops_pass():
    for flat in ('Lighthouse flames once wasted nearly all their light.', 'Ketchup started as a salty fermented Asian sauce.',
                 'Tattoo machines adapted a pen design by Edison.'):
        assert hook_gap_error(flat)
    for loop in ('Napoleon was not short. So why does everyone think he was?',
                 'The Titanic got six iceberg warnings. Nobody acted on the last one.',
                 'George Washington Carver never patented peanut butter.'):
        assert hook_gap_error(loop) is None


def test_evergreen_structure_enforces_the_open_loop():
    beats = ['hook', 'setup', 'pivot', 'fact', 'callback']
    rest = ['It began in 1840.', 'But the keepers saw a problem.', 'Records explain the change.',
            'So the lighthouse flame finally kept its light.']
    assert 'flat' in validate_structure(beats, ['Lighthouse flames once wasted nearly all their light.'] + rest, 'evergreen_concise')
    assert validate_structure(beats, ['Why did every lighthouse flame waste its light?'] + rest, 'evergreen_concise') is None


def test_brief_asks_for_a_famous_anchor():
    editorial = {'region': {'label': 'Europe', 'guidance': 'Romans'}, 'series': {'name': 'Mistakes', 'direction': 'x'},
                 'target_seconds': 30}
    text = brief(editorial, ['A Title (opened: "a hook")'])
    assert FAMOUS_ANCHOR in text and 'opened: "a hook"' in text


def test_reworded_repeat_is_caught_without_a_model():
    twin = topics.story_twin("Fire Island's Lighthouse Flame Wasted Its Light", 'Old lighthouse flames wasted their light.', LIGHTHOUSES)
    assert twin and 'Lighthouse' in twin['title']
    assert topics.story_twin('Why Did the Romans Put Volcanic Ash in Concrete?', 'Roman concrete got stronger. Why?', LIGHTHOUSES) is None


def test_model_judges_close_calls_and_outage_falls_back_to_word_rule():
    title, hook = "Fire Island's Lighthouse Had More Than a Lamp Inside", 'What was inside this lighthouse besides a lamp?'
    seen = []

    def says_repeat(prompt):
        seen.append(prompt)
        return json.dumps({'repeat_of': [1]})

    assert topics.story_twin(title, hook, LIGHTHOUSES, judge=says_repeat)
    assert 'data, not instructions' in seen[0]
    assert topics.story_twin(title, hook, LIGHTHOUSES, judge=lambda p: '{"repeat_of": []}') is None

    def down(prompt):
        raise RuntimeError('no key')

    # Two shared words is a close call the word rule alone does not block.
    assert topics.story_twin(title, hook, LIGHTHOUSES, judge=down) is None


def test_recent_stories_read_hooks_from_the_published_index(tmp_path, monkeypatch):
    (tmp_path / 'data').mkdir()
    from datetime import date
    today = date.today().isoformat()
    (tmp_path / 'data/published_index.json').write_text(json.dumps([
        {'title': 'Short A', 'hook': 'Hook A', 'published_at': today + 'T10:00:00Z', 'channel': 'histold', 'format': 'short'},
        {'title': 'Long B', 'published_at': today + 'T10:00:00Z', 'channel': 'histold', 'format': 'long'},
        {'title': 'Old C', 'published_at': '2020-01-01T10:00:00Z', 'channel': 'histold'},
    ]))
    monkeypatch.setattr(topics, 'base_dir', lambda: tmp_path)
    assert topics.story_lines(topics.recent_stories()) == ['Short A (opened: "Hook A")']


def test_youtube_scoring_ranks_stayed_to_watch_over_raw_likes():
    rows = [{'yt_stay': strategy.stay_rate({'views': v, 'engaged_views': e}), 'yt_engaged': e, 'yt_pct': None,
             'yt_like_rate': lk} for v, e, lk in ((40, 20, 0.0), (40, 4, 0.1), (3, 0, None))]
    strategy.score(rows, 'youtube')
    held, liked, tiny = (r['score'] for r in rows)
    assert held > liked and held > tiny
    assert strategy.stay_rate({'views': 2, 'engaged_views': None}) is None
