from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from src import topics


class TopicReservationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        patcher = patch("src.topics.base_dir", return_value=self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_reservation_persists_slot_and_fingerprint(self) -> None:
        reservation = topics.reserve_topic(
            "The Forgotten Library of Alexandria", "short", "morning", "job-a"
        )

        self.assertEqual("job-a", reservation["job_id"])
        self.assertEqual("morning", reservation["slot"])
        self.assertTrue(reservation["fingerprint"])
        self.assertEqual(date.today().isoformat(), reservation["date"])
        self.assertEqual("reserved", reservation["status"])
        saved = json.loads((self.tmp / "data" / "topic_reservations.json").read_text())
        self.assertEqual([reservation], saved)

    def test_near_duplicate_topic_is_rejected(self) -> None:
        topics.reserve_topic(
            "The Forgotten Library of Alexandria", "short", "morning", "job-a"
        )

        with self.assertRaisesRegex(ValueError, "duplicate topic rejected"):
            topics.reserve_topic(
                "Forgotten Library Alexandria", "short", "evening", "job-b"
            )

    def test_reservation_is_idempotent_per_job(self) -> None:
        first = topics.reserve_topic("A Strange Roman Law", "short", "morning", "job-c")
        second = topics.reserve_topic("A Strange Roman Law", "short", "morning", "job-c")

        self.assertEqual(first, second)
        # The retry must return the original record before duplicate matching
        # runs, so an identical title never trips the duplicate rejection.
        entries = topics._load_reservations()
        self.assertEqual(1, len(entries))

    def test_distinct_topics_can_reserve_both_slots(self) -> None:
        morning = topics.reserve_topic(
            "The Forgotten Library of Alexandria", "short", "morning", "job-a"
        )
        evening = topics.reserve_topic(
            "How Rome Built Its Roads", "short", "evening", "job-d"
        )

        self.assertEqual("morning", morning["slot"])
        self.assertEqual("evening", evening["slot"])

    def test_duplicate_of_recorded_topic_title_is_rejected(self) -> None:
        topics.record_topic("The Forgotten Library of Alexandria", "short")

        with self.assertRaisesRegex(ValueError, "duplicate topic rejected"):
            topics.reserve_topic(
                "The Forgotten Library of Alexandria", "short", "evening", "job-e"
            )

    def test_fingerprint_normalizes_stopwords_and_order(self) -> None:
        self.assertEqual(
            topics.topic_fingerprint("The Forgotten Library of Alexandria"),
            topics.topic_fingerprint("Forgotten Library Alexandria"),
        )


if __name__ == "__main__":
    unittest.main()


LIGHTHOUSE_RUN = [
    "Old Lighthouse Flames Wasted Nearly All of Their Light",
    "A Glass Beehive Fixed Lighthouses That Were Wasting Their Light",
    "An Open Lighthouse Flame Lost Nearly 97% of Its Light",
    "Old Lighthouse Flames Wasted Nearly All Their Light",
    "A Bare Lighthouse Flame Wasted Nearly All of Its Light",
    "Old Lighthouses Wasted Most of Their Own Light",
]


class SameStoryTests(unittest.TestCase):
    def test_reworded_lighthouse_titles_are_the_same_story(self) -> None:
        for later in LIGHTHOUSE_RUN[1:]:
            self.assertTrue(topics.same_story(LIGHTHOUSE_RUN[0], later), later)

    def test_other_real_repeats_are_caught(self) -> None:
        self.assertTrue(topics.same_story("The Smithsonian Began as a Backup Plan in One Man's Will",
                                          "The Smithsonian Began With a Backup Clause in a Foreigner's Will"))
        self.assertTrue(topics.same_story("They Went to Sleep on September 2 — and Woke Up on the 14th",
                                          "Millions Went to Sleep — and Lost 10 Days Forever"))

    def test_different_stories_with_shared_words_are_allowed(self) -> None:
        pairs = [("Before Paper, What Were Ancient Egyptians Writing On?",
                  "How Did Ancient Egyptians Keep Time Once the Sun Went Down?"),
                 ("What Did Ancient Indian Cities Hide Under Their Streets?",
                  "Which Indian Board Game Hides Inside Your Childhood Ludo Set?"),
                 ("One Forecast Almost Cancelled D-Day | History's Almost Moments",
                  "One Alarm Almost Cancelled the Moon Landing | History's Almost Moments")]
        for left, right in pairs:
            self.assertFalse(topics.same_story(left, right), (left, right))

    def test_overused_subjects_skip_rotation_words(self) -> None:
        titles = LIGHTHOUSE_RUN[:3] + ["Japan's First Postal Stamp", "Japan Built a Bridge", "Japan Banned Guns"]
        found = topics.overused_subjects(titles)
        self.assertIn("lighthouse", found)
        self.assertIn("japan", found)
        self.assertNotIn("japan", topics.overused_subjects(titles, protected={"Japan"}))


class SameStoryReservationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = patch("src.topics.base_dir", return_value=Path(self._tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_reworded_repeat_is_rejected_at_reservation(self) -> None:
        topics.reserve_topic(LIGHTHOUSE_RUN[0], "short", "morning", "job-1")
        with self.assertRaisesRegex(ValueError, "same subject"):
            topics.reserve_topic(LIGHTHOUSE_RUN[1], "short", "evening", "job-2")
        topics.reserve_topic("Early Tin Cans Were Hand-Soldered at a Delaware Cannery", "short", "evening", "job-3")


class CooldownTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        patcher = patch("src.topics.base_dir", return_value=self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)
        (self.tmp / "data").mkdir()

    def _used(self, title: str, days_ago: int) -> dict:
        from datetime import timedelta
        return {"title": title, "format": "short", "date": (date.today() - timedelta(days=days_ago)).isoformat()}

    def test_same_subject_within_30_days_is_blocked_even_after_many_topics(self) -> None:
        filler = [self._used(f"Unrelated Story Number {i} About Canals", 2) for i in range(80)]
        used = [self._used(LIGHTHOUSE_RUN[0], 25)] + filler
        (self.tmp / "data" / "used_topics.json").write_text(json.dumps(used), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "same subject"):
            topics.reserve_topic(LIGHTHOUSE_RUN[1], "short", "morning", "job-1")

    def test_a_subject_older_than_30_days_may_return(self) -> None:
        used = [self._used(LIGHTHOUSE_RUN[0], 40)]
        (self.tmp / "data" / "used_topics.json").write_text(json.dumps(used), encoding="utf-8")
        topics.reserve_topic(LIGHTHOUSE_RUN[1], "short", "morning", "job-2")
