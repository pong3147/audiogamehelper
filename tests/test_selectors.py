"""Unit tests for PunBB HTML selectors and parsers."""

import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.selectors import (
    extract_total_pages,
    parse_forum_datetime,
    parse_forum_listing,
    parse_topic_posts,
)

FIXTURES = Path(__file__).parent / "fixtures"


class TestSelectors(unittest.TestCase):
    def test_parse_forum_listing(self) -> None:
        html = (FIXTURES / "forum_page1.html").read_text(encoding="utf-8")
        summaries = parse_forum_listing(html, forum_id=27)

        self.assertEqual(len(summaries), 3)
        self.assertTrue(summaries[0].is_sticky)
        self.assertEqual(summaries[0].topic_id, 100)
        self.assertEqual(summaries[0].last_poster, "Moderator")

        self.assertFalse(summaries[1].is_sticky)
        self.assertEqual(summaries[1].topic_id, 501)
        self.assertEqual(summaries[1].reply_count, 2)
        self.assertEqual(summaries[1].last_post_id, 5012)
        self.assertEqual(summaries[1].last_post_at_iso, "2026-11-26T10:00:00+00:00")
        self.assertEqual(summaries[1].last_poster, "DevAlex")

        self.assertEqual(extract_total_pages(html), 3)

    def test_parse_topic_posts_and_op_edit(self) -> None:
        html = (FIXTURES / "topic_501_p1.html").read_text(encoding="utf-8")
        posts = parse_topic_posts(html, topic_id=501, page_number=1)

        self.assertEqual(len(posts), 3)
        self.assertTrue(posts[0].is_op)
        self.assertEqual(posts[0].post_id, 5010)
        self.assertEqual(posts[0].author, "DevAlex")
        self.assertIsNone(posts[0].last_edited)

        self.assertFalse(posts[1].is_op)
        self.assertEqual(posts[1].post_id, 5011)

        edited_html = (FIXTURES / "topic_501_p1_edited.html").read_text(encoding="utf-8")
        edited_posts = parse_topic_posts(edited_html, topic_id=501, page_number=1)
        self.assertEqual(edited_posts[0].last_edited, "2026-11-26 11:30:00")
        self.assertNotEqual(posts[0].body_hash, edited_posts[0].body_hash)

    def test_parse_relative_punbb_dates(self) -> None:
        ref = datetime(2026, 11, 26, 15, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(
            parse_forum_datetime("Today 09:30:00", now=ref),
            "2026-11-26T09:30:00+00:00",
        )
        self.assertEqual(
            parse_forum_datetime("Yesterday 22:15:00", now=ref),
            "2026-11-25T22:15:00+00:00",
        )


if __name__ == "__main__":
    unittest.main()
