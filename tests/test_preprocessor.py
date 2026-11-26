"""Unit tests for quote preprocessing and signal-to-noise classification."""

import unittest

from src.preprocessor import (
    classify_topic_signal,
    is_low_signal_text,
    preprocess_post_html,
)
from src.scanner import ScannedTopic
from src.selectors import PostItem, TopicSummary, compute_content_hash


def _make_post(post_id: int, author: str, body_html: str, body_text: str, *, is_op: bool = False) -> PostItem:
    return PostItem(
        post_id=post_id,
        topic_id=501,
        author=author,
        posted_at_raw="2026-11-26 12:00:00",
        posted_at_iso="2026-11-26T12:00:00+00:00",
        body_html=body_html,
        body_text=body_text,
        body_hash=compute_content_hash(body_text),
        is_op=is_op,
    )


def _make_summary(topic_id: int = 501) -> TopicSummary:
    return TopicSummary(
        topic_id=topic_id,
        forum_id=27,
        title="Blind Quest RPG v1.2",
        reply_count=3,
        last_post_id=5015,
        last_post_at_raw="2026-11-26 12:00:00",
        last_post_at_iso="2026-11-26T12:00:00+00:00",
        last_poster="Tester",
    )


class TestPreprocessor(unittest.TestCase):
    def test_condenses_punbb_quotebox_and_separates_new_text(self) -> None:
        html = (
            '<div class="quotebox"><cite>DevAlex wrote:</cite>'
            '<blockquote><p>Released Blind Quest RPG v1.2 for iOS and Windows with full VoiceOver support and combat cues.</p></blockquote>'
            '</div><p>Works great on iOS 18!</p>'
        )
        quotes, clean_text = preprocess_post_html(html, max_quote_chars=40)

        self.assertEqual(len(quotes), 1)
        self.assertTrue(quotes[0].startswith('[인용: @DevAlex "Released Blind Quest RPG'))
        self.assertTrue(quotes[0].endswith('..."]'))
        self.assertEqual(clean_text, "Works great on iOS 18!")

    def test_noise_detection_on_trivial_reactions_even_with_quote(self) -> None:
        self.assertTrue(is_low_signal_text("Thanks!"))
        self.assertTrue(is_low_signal_text("Following."))
        self.assertTrue(is_low_signal_text("+1"))
        self.assertTrue(is_low_signal_text("Bump!"))
        self.assertFalse(is_low_signal_text("Fixed the NVDA crash in v1.3: https://example.com/1.3"))

        quoted_thanks = _make_post(
            5015,
            "FanUser",
            '<div class="quotebox"><cite>DevAlex wrote:</cite><blockquote><p>Long patch notes here...</p></blockquote></div><p>Thanks!</p>',
            "DevAlex wrote: Long patch notes here... Thanks!",
        )
        scanned = ScannedTopic(
            status="UPDATED",
            summary=_make_summary(),
            op_post=None,
            op_edited=False,
            new_posts=[quoted_thanks],
        )
        result = classify_topic_signal(scanned)
        self.assertTrue(result.is_low_signal)
        self.assertIn("Thanks!", result.low_signal_reason)

    def test_op_edit_or_mixed_signal_is_never_filtered_as_noise(self) -> None:
        thanks_post = _make_post(5015, "FanUser", "<p>Thanks!</p>", "Thanks!")
        real_post = _make_post(5016, "BetaUser", "<p>Crash happens on inventory screen.</p>", "Crash happens on inventory screen.")

        mixed_scanned = ScannedTopic(
            status="UPDATED",
            summary=_make_summary(),
            op_post=None,
            op_edited=False,
            new_posts=[thanks_post, real_post],
        )
        self.assertFalse(classify_topic_signal(mixed_scanned).is_low_signal)

        op_edited_scanned = ScannedTopic(
            status="UPDATED",
            summary=_make_summary(),
            op_post=None,
            op_edited=True,
            new_posts=[thanks_post],
        )
        self.assertFalse(classify_topic_signal(op_edited_scanned).is_low_signal)


if __name__ == "__main__":
    unittest.main()
