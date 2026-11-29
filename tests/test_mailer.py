"""Unit tests for multipart email construction and MemoryMailer."""

import unittest

from src.mailer import MemoryMailer, build_mime_message
from src.renderer import RenderedDigest


class TestMailer(unittest.TestCase):
    def test_build_mime_message_creates_plain_and_html_multipart(self) -> None:
        digest = RenderedDigest(
            subject="[AudioGames 다이제스트] 2026-11-26",
            html_body="<html><body><h1>제목</h1></body></html>",
            text_body="제목\n본문",
            audio_script_text="오디오 스크립트",
        )
        msg = build_mime_message(
            from_email="sender@example.com",
            to_email="reader@example.com",
            digest=digest,
        )
        self.assertEqual(msg["Subject"], digest.subject)
        self.assertTrue(msg.is_multipart())
        content_types = [part.get_content_type() for part in msg.walk()]
        self.assertIn("text/plain", content_types)
        self.assertIn("text/html", content_types)

    def test_build_mime_message_normalizes_multiple_recipients(self) -> None:
        digest = RenderedDigest(
            subject="Multi",
            html_body="<p>Hi</p>",
            text_body="Hi",
            audio_script_text="Hi",
        )
        msg = build_mime_message(
            from_email="sender@example.com",
            to_email="reader1@example.com, reader2@example.com ",
            digest=digest,
        )
        self.assertEqual(msg["To"], "reader1@example.com, reader2@example.com")

    def test_memory_mailer_records_sent_digests(self) -> None:
        mailer = MemoryMailer()
        digest = RenderedDigest(
            subject="Test",
            html_body="<p>Hi</p>",
            text_body="Hi",
            audio_script_text="Hi",
        )
        mailer.send(digest)
        self.assertEqual(len(mailer.sent_digests), 1)
        self.assertEqual(mailer.sent_digests[0].subject, "Test")


if __name__ == "__main__":
    unittest.main()
