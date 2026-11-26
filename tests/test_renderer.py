"""Unit tests for the 4-tier accessible HTML and plain-text digest renderer."""

import unittest
from datetime import datetime, timezone

from src.preprocessor import classify_topic_signal
from src.renderer import (
    DigestBoardSection,
    DigestTopicEntry,
    LowSignalEntry,
    render_digest,
)
from src.scanner import ScannedTopic
from src.selectors import PostItem, TopicSummary, compute_content_hash
from src.summarizer import TopicSummaryOutput

BASE_URL = "https://forum.audiogames.net"


class TestRenderer(unittest.TestCase):
    def test_four_tier_semantic_html_and_plain_text_accessibility(self) -> None:
        new_op = PostItem(
            post_id=6001,
            topic_id=600,
            author="IndieDev",
            posted_at_raw="2026-11-26 09:00:00",
            posted_at_iso="2026-11-26T09:00:00+00:00",
            body_html="<p>New iOS RPG audio game.</p>",
            body_text="New iOS RPG audio game.",
            body_hash=compute_content_hash("New iOS RPG audio game."),
            is_op=True,
        )
        new_signal = classify_topic_signal(
            ScannedTopic(
                status="NEW",
                summary=TopicSummary(
                    topic_id=600,
                    forum_id=27,
                    title="Echoes of Dawn",
                    reply_count=0,
                    last_post_id=6001,
                    last_post_at_raw="2026-11-26 09:00:00",
                    last_post_at_iso="2026-11-26T09:00:00+00:00",
                    last_poster="IndieDev",
                ),
                op_post=new_op,
                op_edited=False,
                new_posts=[new_op],
                first_new_post_id=6001,
            )
        )

        upd_reply = PostItem(
            post_id=5015,
            topic_id=501,
            author="BetaTester",
            posted_at_raw="2026-11-26 11:45:00",
            posted_at_iso="2026-11-26T11:45:00+00:00",
            body_html="<p>NVDA focus bug fixed.</p>",
            body_text="NVDA focus bug fixed.",
            body_hash=compute_content_hash("NVDA focus bug fixed."),
        )
        upd_signal = classify_topic_signal(
            ScannedTopic(
                status="UPDATED",
                summary=TopicSummary(
                    topic_id=501,
                    forum_id=27,
                    title="Blind Quest RPG",
                    reply_count=3,
                    last_post_id=5015,
                    last_post_at_raw="2026-11-26 11:45:00",
                    last_post_at_iso="2026-11-26T11:45:00+00:00",
                    last_poster="BetaTester",
                ),
                op_post=None,
                op_edited=False,
                new_posts=[upd_reply],
                first_new_post_id=5015,
            )
        )

        noise_reply = PostItem(
            post_id=7002,
            topic_id=700,
            author="Fan",
            posted_at_raw="2026-11-26 12:00:00",
            posted_at_iso="2026-11-26T12:00:00+00:00",
            body_html="<p>Thanks!</p>",
            body_text="Thanks!",
            body_hash=compute_content_hash("Thanks!"),
        )
        noise_signal = classify_topic_signal(
            ScannedTopic(
                status="UPDATED",
                summary=TopicSummary(
                    topic_id=700,
                    forum_id=1,
                    title="Weekly Audio Chat",
                    reply_count=5,
                    last_post_id=7002,
                    last_post_at_raw="2026-11-26 12:00:00",
                    last_post_at_iso="2026-11-26T12:00:00+00:00",
                    last_poster="Fan",
                ),
                op_post=None,
                op_edited=False,
                new_posts=[noise_reply],
                first_new_post_id=7002,
            )
        )

        boards = [
            DigestBoardSection(
                forum_id=27,
                forum_name="New Releases Room",
                entries=[
                    DigestTopicEntry(
                        forum_id=27,
                        forum_key="new_releases",
                        forum_name="New Releases Room",
                        signal=new_signal,
                        summary_output=TopicSummaryOutput(
                            delta_summary="iOS용 무료 오디오 RPG 신작이 공개되었습니다.",
                            updated_running_context="Echoes of Dawn 출시.",
                        ),
                        matched_keywords=["iOS", "RPG"],
                    ),
                    DigestTopicEntry(
                        forum_id=27,
                        forum_key="new_releases",
                        forum_name="New Releases Room",
                        signal=upd_signal,
                        summary_output=TopicSummaryOutput(
                            delta_summary="NVDA 포커스 버그가 수정되었습니다.",
                            updated_running_context="Blind Quest v1.3 수정 완료.",
                        ),
                        matched_keywords=[],
                    ),
                ],
            )
        ]

        rendered = render_digest(
            base_url=BASE_URL,
            boards=boards,
            low_signal_items=[LowSignalEntry(forum_name="General Discussion", signal=noise_signal)],
            generated_at=datetime(2026, 11, 26, 12, 30, 0, tzinfo=timezone.utc),
        )

        # Semantic structure & no decorative/table clutter
        self.assertIn("<h1>AudioGames 포럼 접근성 다이제스트 (2026-11-26)</h1>", rendered.html_body)
        self.assertIn("<h2>1. 오늘의 핵심 브리핑</h2>", rendered.html_body)
        self.assertIn("<h2>2. 관심 키워드 매칭 알림</h2>", rendered.html_body)
        self.assertIn("<h2>3. 게시판별 상세 내역</h2>", rendered.html_body)
        self.assertIn("<h3>New Releases Room</h3>", rendered.html_body)
        self.assertIn("<h2>4. 단순 반응 및 저중요도 갱신</h2>", rendered.html_body)
        self.assertIn("<h4>[신규] Echoes of Dawn</h4>", rendered.html_body)
        self.assertIn("<h4>[갱신 +1개] Blind Quest RPG</h4>", rendered.html_body)
        self.assertNotIn("<table", rendered.html_body)
        self.assertNotIn("===", rendered.text_body)
        self.assertNotIn("---", rendered.text_body)

        # Deep links for updated thread
        self.assertIn("https://forum.audiogames.net/viewtopic.php?id=501", rendered.html_body)
        self.assertIn("https://forum.audiogames.net/viewtopic.php?pid=5015#p5015", rendered.html_body)
        self.assertIn("새로 달린 첫 댓글(#p5015)로 바로 이동", rendered.text_body)

        # Audio script separated cleanly without raw URLs
        self.assertIn("Echoes of Dawn", rendered.audio_script_text)
        self.assertNotIn("https://", rendered.audio_script_text)

    def test_omits_watchlist_section_completely_when_no_matches(self) -> None:
        new_op = PostItem(
            post_id=6001,
            topic_id=600,
            author="IndieDev",
            posted_at_raw="2026-11-26 09:00:00",
            posted_at_iso="2026-11-26T09:00:00+00:00",
            body_html="<p>New audio game.</p>",
            body_text="New audio game.",
            body_hash=compute_content_hash("New audio game."),
            is_op=True,
        )
        new_signal = classify_topic_signal(
            ScannedTopic(
                status="NEW",
                summary=TopicSummary(
                    topic_id=600,
                    forum_id=27,
                    title="Echoes of Dawn",
                    reply_count=0,
                    last_post_id=6001,
                    last_post_at_raw="2026-11-26 09:00:00",
                    last_post_at_iso="2026-11-26T09:00:00+00:00",
                    last_poster="IndieDev",
                ),
                op_post=new_op,
                op_edited=False,
                new_posts=[new_op],
                first_new_post_id=6001,
            )
        )
        boards = [
            DigestBoardSection(
                forum_id=25,
                forum_name="New Releases Room",
                entries=[
                    DigestTopicEntry(
                        forum_id=25,
                        forum_key="new_releases",
                        forum_name="New Releases Room",
                        signal=new_signal,
                        summary_output=TopicSummaryOutput(
                            delta_summary="신작 오디오 게임이 공개되었습니다.",
                            updated_running_context="Echoes of Dawn 출시.",
                        ),
                        matched_keywords=[],
                    )
                ],
            )
        ]

        rendered = render_digest(
            base_url=BASE_URL,
            boards=boards,
            low_signal_items=[],
            generated_at=datetime(2026, 11, 26, 12, 30, 0, tzinfo=timezone.utc),
        )

        self.assertNotIn("관심 키워드", rendered.html_body)
        self.assertNotIn("관심 키워드", rendered.text_body)
        self.assertIn("<h2>2. 게시판별 상세 내역</h2>", rendered.html_body)
        self.assertIn("<h2>3. 단순 반응 및 저중요도 갱신</h2>", rendered.html_body)
        self.assertEqual(rendered.subject, "[AudioGames 다이제스트] 2026-11-26 (주요 1건)")

    def test_preserves_clean_topic_url_across_html_and_plain_text(self) -> None:
        clean_url = "https://forum.audiogames.net/topic/61095/audio-truck-simulator/"
        upd_reply = PostItem(
            post_id=1008974,
            topic_id=61095,
            author="jp",
            posted_at_raw="2026-11-26 11:45:00",
            posted_at_iso="2026-11-26T11:45:00+00:00",
            body_html="<p>NVDA works well.</p>",
            body_text="NVDA works well.",
            body_hash=compute_content_hash("NVDA works well."),
        )
        upd_signal = classify_topic_signal(
            ScannedTopic(
                status="UPDATED",
                summary=TopicSummary(
                    topic_id=61095,
                    forum_id=25,
                    title="Audio Truck Simulator",
                    reply_count=2,
                    last_post_id=1008974,
                    last_post_at_raw="2026-11-26 11:45:00",
                    last_post_at_iso="2026-11-26T11:45:00+00:00",
                    last_poster="jp",
                    topic_url=clean_url,
                ),
                op_post=None,
                op_edited=False,
                new_posts=[upd_reply],
                first_new_post_id=1008974,
            )
        )
        noise_reply = PostItem(
            post_id=1008980,
            topic_id=61096,
            author="Fan",
            posted_at_raw="2026-11-26 12:00:00",
            posted_at_iso="2026-11-26T12:00:00+00:00",
            body_html="<p>Thanks!</p>",
            body_text="Thanks!",
            body_hash=compute_content_hash("Thanks!"),
        )
        noise_clean_url = "https://forum.audiogames.net/topic/61096/weekly-chat/"
        noise_signal = classify_topic_signal(
            ScannedTopic(
                status="UPDATED",
                summary=TopicSummary(
                    topic_id=61096,
                    forum_id=6,
                    title="Weekly Chat",
                    reply_count=1,
                    last_post_id=1008980,
                    last_post_at_raw="2026-11-26 12:00:00",
                    last_post_at_iso="2026-11-26T12:00:00+00:00",
                    last_poster="Fan",
                    topic_url=noise_clean_url,
                ),
                op_post=None,
                op_edited=False,
                new_posts=[noise_reply],
                first_new_post_id=1008980,
            )
        )
        boards = [
            DigestBoardSection(
                forum_id=25,
                forum_name="New Releases Room",
                entries=[
                    DigestTopicEntry(
                        forum_id=25,
                        forum_key="new_releases",
                        forum_name="New Releases Room",
                        signal=upd_signal,
                        summary_output=TopicSummaryOutput(
                            delta_summary="NVDA 지원이 확인되었습니다.",
                            updated_running_context="Audio Truck Simulator 논의.",
                        ),
                        matched_keywords=["NVDA"],
                    )
                ],
            )
        ]

        rendered = render_digest(
            base_url=BASE_URL,
            boards=boards,
            low_signal_items=[LowSignalEntry(forum_name="General", signal=noise_signal)],
            generated_at=datetime(2026, 11, 26, 12, 30, 0, tzinfo=timezone.utc),
        )

        self.assertIn(clean_url, rendered.html_body)
        self.assertIn(clean_url, rendered.text_body)
        self.assertIn(noise_clean_url, rendered.html_body)
        self.assertIn(noise_clean_url, rendered.text_body)
        self.assertIn("https://forum.audiogames.net/post/1008974/#p1008974", rendered.text_body)


if __name__ == "__main__":
    unittest.main()
