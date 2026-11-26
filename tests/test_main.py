"""End-to-end tests for the full digest pipeline in src/main.py."""

import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.db import StateDB
from src.fetcher import FixtureFetcher
from src.mailer import MemoryMailer
from src.main import run_digest
from src.summarizer import FakeSummarizer

FIXTURES = Path(__file__).parent / "fixtures"
BASE_URL = "https://forum.audiogames.net"


def _fx(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class TestMainPipeline(unittest.TestCase):
    def test_seed_then_incremental_digest_e2e(self) -> None:
        config = {
            "forum": {"base_url": BASE_URL, "max_pages_per_forum": 3},
            "watchlist": ["iOS", "RPG", "NVDA"],
            "forums": [{"id": 27, "key": "new_releases", "name": "New Releases Room"}],
        }

        simple_topic = """
        <html><body>
          <div class="pagelink">Pages: <strong>1</strong></div>
          <div id="p999" class="blockpost">
            <h2><a href="viewtopic.php?pid=999#p999">2026-11-20 12:00:00</a></h2>
            <div class="postleft"><dl><dt><strong>User</strong></dt></dl></div>
            <div class="postmsg"><p>Sample</p></div>
          </div>
        </body></html>
        """

        seed_fetcher = FixtureFetcher(
            {
                f"{BASE_URL}/viewforum.php?id=27": _fx("forum_page1.html"),
                f"{BASE_URL}/viewforum.php?id=27&p=2": _fx("forum_page2.html"),
                f"{BASE_URL}/viewforum.php?id=27&p=3": _fx("forum_page3.html"),
                f"{BASE_URL}/viewtopic.php?id=100": simple_topic,
                f"{BASE_URL}/viewtopic.php?id=501": _fx("topic_501_p1.html"),
                f"{BASE_URL}/viewtopic.php?id=502": simple_topic,
                f"{BASE_URL}/viewtopic.php?id=490": simple_topic,
                f"{BASE_URL}/viewtopic.php?id=480": simple_topic,
            }
        )

        mailer = MemoryMailer()
        summarizer = FakeSummarizer()

        with StateDB(":memory:") as db:
            # 1) Initial seed run: saves baseline, sends NO email
            seed_result = run_digest(
                config=config,
                db=db,
                fetcher=seed_fetcher,
                summarizer=summarizer,
                mailer=mailer,
                now=datetime(2026, 11, 26, 10, 30, 0, tzinfo=timezone.utc),
            )
            self.assertIsNone(seed_result)
            self.assertEqual(len(mailer.sent_digests), 0)
            self.assertTrue(db.get_forum_state(27).seeded)

            # 2) Incremental run: topic 501 updated -> summarizes, updates running_context, sends email
            updated_listing = """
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
            update_fetcher = FixtureFetcher(
                {
                    f"{BASE_URL}/viewforum.php?id=27": updated_listing,
                    f"{BASE_URL}/viewtopic.php?id=501": _fx("topic_501_p1_edited.html"),
                    f"{BASE_URL}/viewtopic.php?id=501&p=3": _fx("topic_501_p3.html"),
                }
            )
            rendered = run_digest(
                config=config,
                db=db,
                fetcher=update_fetcher,
                summarizer=summarizer,
                mailer=mailer,
                now=datetime(2026, 11, 26, 12, 10, 0, tzinfo=timezone.utc),
            )
            self.assertIsNotNone(rendered)
            self.assertEqual(len(mailer.sent_digests), 1)
            assert rendered is not None
            self.assertIn("Blind Quest RPG v1.3", rendered.html_body)
            self.assertIn("#p5015", rendered.html_body)

            stored = db.get_topic(501)
            assert stored is not None
            self.assertNotEqual(stored.running_context, "")
            self.assertEqual(stored.last_seen_post_id, 5016)


if __name__ == "__main__":
    unittest.main()
