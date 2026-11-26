"""Unit tests for SQLite state persistence."""

import unittest

from src.db import StateDB


class TestStateDB(unittest.TestCase):
    def test_forum_and_topic_state_lifecycle(self) -> None:
        with StateDB(":memory:") as db:
            self.assertFalse(db.is_any_forum_seeded())
            initial_forum = db.get_forum_state(27)
            self.assertFalse(initial_forum.seeded)
            self.assertIsNone(initial_forum.last_checked_at)

            db.upsert_topic(
                topic_id=501,
                forum_id=27,
                title="Blind Quest RPG",
                reply_count=2,
                last_post_id=5012,
                last_post_at="2026-11-26T10:00:00+00:00",
                last_poster="KoreanGamer",
                last_seen_post_id=5012,
                op_post_id=5010,
                op_last_edited=None,
                op_content_hash="abc123",
                running_context="초기 3줄 맥락",
            )

            topic = db.get_topic(501)
            self.assertIsNotNone(topic)
            assert topic is not None
            self.assertEqual(topic.last_seen_post_id, 5012)
            self.assertEqual(topic.running_context, "초기 3줄 맥락")

            # Omitting running_context / op_content_hash preserves existing values
            db.upsert_topic(
                topic_id=501,
                forum_id=27,
                title="Blind Quest RPG",
                reply_count=4,
                last_post_id=5016,
                last_post_at="2026-11-26T12:00:00+00:00",
                last_poster="DevAlex",
                last_seen_post_id=5016,
            )
            updated = db.get_topic(501)
            assert updated is not None
            self.assertEqual(updated.last_seen_post_id, 5016)
            self.assertEqual(updated.op_content_hash, "abc123")
            self.assertEqual(updated.running_context, "초기 3줄 맥락")

            db.update_forum_state(27, "2026-11-26T12:05:00+00:00", seeded=True)
            self.assertTrue(db.is_any_forum_seeded())
            seeded_forum = db.get_forum_state(27)
            self.assertTrue(seeded_forum.seeded)
            self.assertEqual(seeded_forum.last_checked_at, "2026-11-26T12:05:00+00:00")


if __name__ == "__main__":
    unittest.main()
