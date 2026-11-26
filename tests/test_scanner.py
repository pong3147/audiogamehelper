"""Unit tests for the incremental 2-stage scanner, watermarks, and adaptive pagination."""

import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.db import StateDB
from src.fetcher import FixtureFetcher
from src.scanner import ForumScanner

FIXTURES = Path(__file__).parent / "fixtures"
BASE_URL = "https://forum.audiogames.net"


def _fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class TestForumScanner(unittest.TestCase):
    def test_seed_mode_scans_all_three_pages(self) -> None:
        simple_topic = """
        <html><body>
          <div class="pagelink">Pages: <strong>1</strong></div>
          <div id="p999" class="blockpost">
            <h2><a href="viewtopic.php?pid=999#p999">2026-11-20 12:00:00</a></h2>
            <div class="postleft"><dl><dt><strong>User</strong></dt></dl></div>
            <div class="postmsg"><p>Sample post</p></div>
          </div>
        </body></html>
        """
        fetcher = FixtureFetcher(
            {
                f"{BASE_URL}/viewforum.php?id=27": _fixture_text("forum_page1.html"),
                f"{BASE_URL}/viewforum.php?id=27&p=2": _fixture_text("forum_page2.html"),
                f"{BASE_URL}/viewforum.php?id=27&p=3": _fixture_text("forum_page3.html"),
                f"{BASE_URL}/viewtopic.php?id=100": simple_topic,
                f"{BASE_URL}/viewtopic.php?id=501": _fixture_text("topic_501_p1.html"),
                f"{BASE_URL}/viewtopic.php?id=502": simple_topic,
                f"{BASE_URL}/viewtopic.php?id=490": simple_topic,
                f"{BASE_URL}/viewtopic.php?id=480": simple_topic,
            }
        )

        with StateDB(":memory:") as db:
            scanner = ForumScanner(base_url=BASE_URL, fetcher=fetcher, db=db)
            result = scanner.scan_forum(
                27,
                "New Releases Room",
                now=datetime(2026, 11, 26, 10, 30, 0, tzinfo=timezone.utc),
            )

            self.assertTrue(result.is_seed_run)
            self.assertEqual(result.pages_scanned, 3)
            self.assertEqual(len(result.scanned_topics), 5)
            self.assertTrue(db.get_forum_state(27).seeded)

    def test_adaptive_pagination_stops_on_older_non_sticky_topic(self) -> None:
        # Page 1 has sticky (2025) + 501 (10:00) + 502 (09:30).
        # With checkpoint at 09:45, 502 is older so page 2 should NOT be fetched.
        fetcher = FixtureFetcher(
            {
                f"{BASE_URL}/viewforum.php?id=27": _fixture_text("forum_page1.html"),
                f"{BASE_URL}/viewforum.php?id=27&p=2": _fixture_text("forum_page2.html"),
            }
        )

        with StateDB(":memory:") as db:
            db.update_forum_state(27, "2026-11-26T09:45:00+00:00", seeded=True)
            for tid, rcount, lpid, lpat in [
                (100, 4, 1005, "2025-01-10T09:00:00+00:00"),
                (501, 2, 5012, "2026-11-26T10:00:00+00:00"),
                (502, 1, 5021, "2026-11-26T09:30:00+00:00"),
            ]:
                db.upsert_topic(
                    topic_id=tid,
                    forum_id=27,
                    title=f"Topic {tid}",
                    reply_count=rcount,
                    last_post_id=lpid,
                    last_post_at=lpat,
                    last_poster="User",
                    last_seen_post_id=lpid,
                )

            scanner = ForumScanner(base_url=BASE_URL, fetcher=fetcher, db=db)
            result = scanner.scan_forum(
                27,
                "New Releases Room",
                now=datetime(2026, 11, 26, 11, 0, 0, tzinfo=timezone.utc),
            )

            self.assertFalse(result.is_seed_run)
            self.assertEqual(result.pages_scanned, 1)
            self.assertEqual(result.topics_unchanged, 3)
            self.assertEqual(len(result.scanned_topics), 0)
            # Unchanged topics must never trigger topic body fetches
            self.assertEqual(
                fetcher.requested_urls,
                [f"{BASE_URL}/viewforum.php?id=27"],
            )

    def test_tail_page_watermark_and_op_edit_detection(self) -> None:
        listing_updated = """
        <html><body>
          <div class="pagelink">Pages: <strong>1</strong></div>
          <div id="vf" class="blocktable"><table><tbody>
            <tr class="roweven">
              <td class="tcl"><a href="viewtopic.php?id=501">Blind Quest RPG v1.3</a></td>
              <td class="tc2">6</td>
              <td class="tcr"><a href="viewtopic.php?pid=5016#p5016">2026-11-26 12:00:00</a> <span class="byuser">by DevAlex</span></td>
            </tr>
          </tbody></table></div>
        </body></html>
        """
        fetcher = FixtureFetcher(
            {
                f"{BASE_URL}/viewforum.php?id=27": listing_updated,
                f"{BASE_URL}/viewtopic.php?id=501": _fixture_text("topic_501_p1_edited.html"),
                f"{BASE_URL}/viewtopic.php?id=501&p=3": _fixture_text("topic_501_p3.html"),
                # Note: page 2 is intentionally NOT registered; watermark on page 3 should stop backward scan.
            }
        )

        with StateDB(":memory:") as db:
            db.update_forum_state(27, "2026-11-26T10:30:00+00:00", seeded=True)
            db.upsert_topic(
                topic_id=501,
                forum_id=27,
                title="Blind Quest RPG v1.2",
                reply_count=2,
                last_post_id=5012,
                last_post_at="2026-11-26T10:00:00+00:00",
                last_poster="KoreanGamer",
                last_seen_post_id=5012,
                op_post_id=5010,
                op_last_edited=None,
                op_content_hash="old_hash",
                running_context="1.2 출시 소식과 VoiceOver 호환성 확인.",
            )

            scanner = ForumScanner(base_url=BASE_URL, fetcher=fetcher, db=db)
            result = scanner.scan_forum(
                27,
                "New Releases Room",
                now=datetime(2026, 11, 26, 12, 10, 0, tzinfo=timezone.utc),
            )

            self.assertEqual(len(result.scanned_topics), 1)
            scanned = result.scanned_topics[0]
            self.assertEqual(scanned.status, "UPDATED")
            self.assertTrue(scanned.op_edited)
            self.assertEqual([p.post_id for p in scanned.new_posts], [5015, 5016])
            self.assertEqual(scanned.first_new_post_id, 5015)
            self.assertEqual(
                scanned.previous_running_context,
                "1.2 출시 소식과 VoiceOver 호환성 확인.",
            )
            self.assertNotIn(f"{BASE_URL}/viewtopic.php?id=501&p=2", fetcher.requested_urls)

            stored_after = db.get_topic(501)
            assert stored_after is not None
            self.assertEqual(stored_after.last_seen_post_id, 5016)
            self.assertEqual(stored_after.op_last_edited, "2026-11-26 11:30:00")

    def test_seeded_topic_first_update_does_not_false_positive_op_edit(self) -> None:
        listing_updated = """
        <html><body>
          <div class="pagelink">Pages: <strong>1</strong></div>
          <div id="vf" class="blocktable"><table><tbody>
            <tr class="roweven">
              <td class="tcl"><a href="viewtopic.php?id=501">Blind Quest RPG v1.3</a></td>
              <td class="tc2">6</td>
              <td class="tcr"><a href="viewtopic.php?pid=5016#p5016">2026-11-26 12:00:00</a> <span class="byuser">by DevAlex</span></td>
            </tr>
          </tbody></table></div>
        </body></html>
        """
        fetcher = FixtureFetcher(
            {
                f"{BASE_URL}/viewforum.php?id=27": listing_updated,
                f"{BASE_URL}/viewtopic.php?id=501": _fixture_text("topic_501_p1_edited.html"),
                f"{BASE_URL}/viewtopic.php?id=501&p=3": _fixture_text("topic_501_p3.html"),
            }
        )

        with StateDB(":memory:") as db:
            db.update_forum_state(27, "2026-11-26T10:30:00+00:00", seeded=True)
            db.upsert_topic(
                topic_id=501,
                forum_id=27,
                title="Blind Quest RPG v1.2",
                reply_count=2,
                last_post_id=5012,
                last_post_at="2026-11-26T10:00:00+00:00",
                last_poster="KoreanGamer",
                last_seen_post_id=5012,
            )

            scanner = ForumScanner(base_url=BASE_URL, fetcher=fetcher, db=db)
            result = scanner.scan_forum(
                27,
                "New Releases Room",
                now=datetime(2026, 11, 26, 12, 10, 0, tzinfo=timezone.utc),
            )

            self.assertEqual(len(result.scanned_topics), 1)
            self.assertFalse(result.scanned_topics[0].op_edited)
            stored_after = db.get_topic(501)
            assert stored_after is not None
            self.assertEqual(stored_after.op_last_edited, "2026-11-26 11:30:00")
            self.assertIsNotNone(stored_after.op_content_hash)


if __name__ == "__main__":
    unittest.main()
