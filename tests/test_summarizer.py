"""Unit tests for board-specific prompts and Gemini 4 Hydrogen summarizer."""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.preprocessor import classify_topic_signal
from src.prompts import build_topic_prompt
from src.scanner import ScannedTopic
from src.selectors import PostItem, TopicSummary, compute_content_hash
from src.summarizer import DEFAULT_GEMINI_MODEL, GeminiSummarizer, TopicSummaryOutput


class _MockModels:
    def __init__(self, output: TopicSummaryOutput) -> None:
        self.output = output
        self.calls: list[dict] = []

    def generate_content(self, *, model: str, contents: str, config: object) -> object:
        self.calls.append({"model": model, "contents": contents, "config": config})
        return SimpleNamespace(parsed=self.output, text=self.output.model_dump_json())


class _MockGenAIClient:
    def __init__(self, output: TopicSummaryOutput) -> None:
        self.models = _MockModels(output)


class TestSummarizer(unittest.TestCase):
    def _build_updated_signal(self) -> tuple[ScannedTopic, object]:
        op = PostItem(
            post_id=5010,
            topic_id=501,
            author="DevAlex",
            posted_at_raw="2026-11-26 08:00:00",
            posted_at_iso="2026-11-26T08:00:00+00:00",
            body_html="<p>Blind Quest RPG v1.3 hotfix released.</p>",
            body_text="Blind Quest RPG v1.3 hotfix released.",
            body_hash=compute_content_hash("Blind Quest RPG v1.3 hotfix released."),
            last_edited="2026-11-26 11:30:00",
            is_op=True,
        )
        reply = PostItem(
            post_id=5015,
            topic_id=501,
            author="BetaTester",
            posted_at_raw="2026-11-26 11:45:00",
            posted_at_iso="2026-11-26T11:45:00+00:00",
            body_html="<p>Confirmed v1.3 fixes the NVDA focus bug.</p>",
            body_text="Confirmed v1.3 fixes the NVDA focus bug.",
            body_hash=compute_content_hash("Confirmed v1.3 fixes the NVDA focus bug."),
        )
        scanned = ScannedTopic(
            status="UPDATED",
            summary=TopicSummary(
                topic_id=501,
                forum_id=27,
                title="Blind Quest RPG v1.3",
                reply_count=3,
                last_post_id=5015,
                last_post_at_raw="2026-11-26 11:45:00",
                last_post_at_iso="2026-11-26T11:45:00+00:00",
                last_poster="BetaTester",
            ),
            op_post=op,
            op_edited=True,
            new_posts=[reply],
            previous_running_context="v1.2 출시 및 iOS VoiceOver 호환성 확인.",
        )
        return scanned, classify_topic_signal(scanned)

    def test_board_prompts_include_board_specific_points_and_running_context(self) -> None:
        _, signal = self._build_updated_signal()

        prompt_nr = build_topic_prompt("new_releases", signal)
        self.assertIn("New Releases Room 추출 포인트", prompt_nr)
        self.assertIn("v1.2 출시 및 iOS VoiceOver 호환성 확인.", prompt_nr)
        self.assertIn("원글(OP) 수정 내용", prompt_nr)

        prompt_dev = build_topic_prompt("developers", signal)
        self.assertIn("Developers Room 추출 포인트", prompt_dev)
        self.assertIn("NVGT", prompt_dev)

        prompt_pt = build_topic_prompt("playtesting", signal)
        self.assertIn("Playtesting 추출 포인트", prompt_pt)

        prompt_gen = build_topic_prompt("general", signal)
        self.assertIn("General Game Discussion 추출 포인트", prompt_gen)

    def test_gemini_summarizer_uses_env_model_low_thinking_and_structured_json(self) -> None:
        _, signal = self._build_updated_signal()
        expected = TopicSummaryOutput(
            delta_summary="v1.3 핫픽스가 배포되어 NVDA 포커스 버그가 해결되었습니다.",
            updated_running_context="Blind Quest RPG v1.3이 출시되었고 iOS VoiceOver와 Windows NVDA 문제가 해결되었습니다.",
        )
        mock_client = _MockGenAIClient(expected)

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GEMINI_MODEL", None)
            summarizer = GeminiSummarizer(client=mock_client)
            self.assertEqual(summarizer.model, DEFAULT_GEMINI_MODEL)

            result = summarizer.summarize_topic("new_releases", signal)
            self.assertEqual(result.delta_summary, expected.delta_summary)
            self.assertEqual(result.updated_running_context, expected.updated_running_context)

            call = mock_client.models.calls[0]
            self.assertEqual(call["model"], "gemini-4-hydrogen")
            self.assertEqual(call["config"].response_mime_type, "application/json")
            from google.genai import types
            self.assertEqual(call["config"].thinking_config.thinking_level, types.ThinkingLevel.LOW)


if __name__ == "__main__":
    unittest.main()
