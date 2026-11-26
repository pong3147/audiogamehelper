"""Unit tests for watchlist keyword matching."""

import unittest

from src.preprocessor import classify_topic_signal
from src.scanner import ScannedTopic
from src.selectors import PostItem, TopicSummary, compute_content_hash
from src.watchlist import match_watchlist


class TestWatchlist(unittest.TestCase):
    def test_matches_case_insensitive_word_boundaries_and_korean(self) -> None:
        op = PostItem(
            post_id=5010,
            topic_id=501,
            author="DevAlex",
            posted_at_raw="2026-11-26 08:00:00",
            posted_at_iso="2026-11-26T08:00:00+00:00",
            body_html="<p>Built with NVGT and supports iOS VoiceOver.</p>",
            body_text="Built with NVGT and supports iOS VoiceOver.",
            body_hash=compute_content_hash("Built with NVGT and supports iOS VoiceOver."),
            is_op=True,
        )
        scanned = ScannedTopic(
            status="NEW",
            summary=TopicSummary(
                topic_id=501,
                forum_id=27,
                title="Blind Quest RPG",
                reply_count=0,
                last_post_id=5010,
                last_post_at_raw="2026-11-26 08:00:00",
                last_post_at_iso="2026-11-26T08:00:00+00:00",
                last_poster="DevAlex",
            ),
            op_post=op,
            op_edited=False,
            new_posts=[op],
        )
        signal = classify_topic_signal(scanned)
        matched = match_watchlist(
            ["iOS", "RPG", "NVGT", "Korean", "한국어"],
            signal,
            delta_summary="한국어 지원 예정인 RPG 신작입니다.",
        )
        self.assertEqual(matched, ["iOS", "RPG", "NVGT", "한국어"])


if __name__ == "__main__":
    unittest.main()
