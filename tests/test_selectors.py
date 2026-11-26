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

    def test_parse_oxygen_live_topic_structure_and_exclude_signature(self) -> None:
        oxygen_html = """
        <div id="forum25" class="main-content main-topic">
          <div class="post odd firstpost topicpost">
            <div id="p1008967" class="posthead">
              <h3 class="hn post-ident">
                <span class="post-num"><a class="permalink" href="https://forum.audiogames.net/post/1008967/#p1008967">#1</a></span>
                <span class="post-byline"><span>Topic by </span><a href="https://forum.audiogames.net/user/266888/">mete</a></span>
                <span class="post-link">Yesterday 15:53:53</span>
                <span class="post-edit">(edited by mete Yesterday 16:02:17)</span>
              </h3>
            </div>
            <div class="postbody">
              <div class="post-author"><ul class="author-ident"><li class="username"><a href="https://forum.audiogames.net/user/266888/">mete</a></li></ul></div>
              <div class="post-entry"><div class="entry-content"><p>Audio Truck Simulator released!</p></div></div>
            </div>
          </div>
          <div class="post even replypost">
            <div id="p1008974" class="posthead">
              <h3 class="hn post-ident">
                <span class="post-num"><a class="permalink" href="https://forum.audiogames.net/post/1008974/#p1008974">#2</a></span>
                <span class="post-link">Yesterday 16:20:29</span>
              </h3>
            </div>
            <div class="postbody">
              <div class="post-author"><ul class="author-ident"><li class="username"><a href="https://forum.audiogames.net/user/19632/">jp</a></li></ul></div>
              <div class="post-entry"><div class="entry-content"><p>Great game!</p><div class="sig-content">My signature</div></div></div>
            </div>
          </div>
        </div>
        """
        ref = datetime(2026, 11, 27, 0, 0, 0, tzinfo=timezone.utc)
        posts = parse_topic_posts(oxygen_html, topic_id=61095, page_number=1, now=ref)

        self.assertEqual(len(posts), 2)
        self.assertTrue(posts[0].is_op)
        self.assertEqual(posts[0].post_id, 1008967)
        self.assertEqual(posts[0].author, "mete")
        self.assertEqual(posts[0].last_edited, "Yesterday 16:02:17")
        self.assertEqual(posts[0].posted_at_iso, "2026-11-26T15:53:53+00:00")

        self.assertEqual(posts[1].post_id, 1008974)
        self.assertEqual(posts[1].author, "jp")
        self.assertEqual(posts[1].body_text, "Great game!")
        self.assertNotIn("My signature", posts[1].body_text)

    def test_parse_oxygen_live_forum_listing_and_relative_topic_url(self) -> None:
        oxygen_listing = """
        <div class="main-forum">
          <div id="topic61095" class="main-item odd sticky">
            <div class="item-subject">
              <h3><a href="/topic/61095/audio-truck-simulator/">Audio Truck Simulator</a></h3>
            </div>
            <ul class="item-info">
              <li class="info-replies"><strong>12</strong> replies</li>
              <li class="info-lastpost">
                <a href="/post/1008974/#p1008974">Yesterday 16:20:29</a>
                <cite>by jp</cite>
              </li>
            </ul>
          </div>
        </div>
        """
        ref = datetime(2026, 11, 27, 0, 0, 0, tzinfo=timezone.utc)
        summaries = parse_forum_listing(
            oxygen_listing,
            forum_id=25,
            base_url="https://forum.audiogames.net",
            now=ref,
        )

        self.assertEqual(len(summaries), 1)
        item = summaries[0]
        self.assertEqual(item.topic_id, 61095)
        self.assertTrue(item.is_sticky)
        self.assertEqual(item.title, "Audio Truck Simulator")
        self.assertEqual(item.reply_count, 12)
        self.assertEqual(item.last_post_id, 1008974)
        self.assertEqual(item.last_poster, "jp")
        self.assertEqual(item.last_post_at_iso, "2026-11-26T16:20:29+00:00")
        self.assertEqual(
            item.topic_url,
            "https://forum.audiogames.net/topic/61095/audio-truck-simulator/",
        )


if __name__ == "__main__":
    unittest.main()
