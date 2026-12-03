import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
import weekly_review  # noqa: E402


class _Cfg:
    def get(self, key, default=None):
        return {'editorial.series': [{'id': 'mistakes', 'name': 'Mistakes'}],
                'editorial.regions': [{'id': 'europe', 'label': 'Europe'}]}.get(key, default)


def test_examples_are_limited_to_exact_titles_shown_to_the_model():
    titles = ['A Real Title', 'Another Real Title', 'A Real Title']
    examples = weekly_review.schema(_Cfg(), titles)['properties']['working']['items']['properties']['examples']
    assert examples['items'] == {'type': 'string', 'enum': ['A Real Title', 'Another Real Title']}


def test_shown_rows_are_the_best_and_worst_slices():
    videos = [{'title': str(i)} for i in range(2 * weekly_review.EACH_END + 10)]
    rows = weekly_review.shown(videos)
    assert len(rows) == 2 * weekly_review.EACH_END
    assert rows[0] is videos[0] and rows[-1] is videos[-1]
    assert weekly_review.shown(videos[:5]) == videos[:5]
