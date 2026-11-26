"""Gemini 4 Hydrogen rolling-context Diff summarizer using google-genai SDK."""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Any, Optional

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from src.preprocessor import TopicSignalResult
from src.prompts import SYSTEM_INSTRUCTION, build_topic_prompt

DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"


class TopicSummaryOutput(BaseModel):
    """Structured JSON output returned by the LLM for one topic."""

    delta_summary: str = Field(
        description="이메일 다이제스트에 표시할 한국어 변화 요약 (2~4문장)"
    )
    updated_running_context: str = Field(
        description="다음 실행을 위해 DB에 저장할 최신 2~3문장 롤링 맥락"
    )


class BaseSummarizer(ABC):
    """Abstract summarizer interface for swapping Gemini or test stubs."""

    @abstractmethod
    def summarize_topic(
        self,
        forum_key: str,
        signal: TopicSignalResult,
    ) -> TopicSummaryOutput:
        """Generate a delta summary and updated rolling context for a topic."""


class GeminiSummarizer(BaseSummarizer):
    """Google GenAI SDK summarizer configured for Gemini 4 Hydrogen with low thinking."""

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        thinking_level: str = "low",
        client: Optional[Any] = None,
    ) -> None:
        self.model = model or os.getenv("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
        self.thinking_level = thinking_level

        if client is not None:
            self.client = client
        else:
            resolved_key = api_key or os.getenv("GEMINI_API_KEY")
            if not resolved_key:
                raise ValueError("GEMINI_API_KEY environment variable is required.")
            self.client = genai.Client(api_key=resolved_key)

    def summarize_topic(
        self,
        forum_key: str,
        signal: TopicSignalResult,
    ) -> TopicSummaryOutput:
        prompt = build_topic_prompt(forum_key, signal)
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            thinking_config=types.ThinkingConfig(thinking_level=self.thinking_level),
            response_mime_type="application/json",
            response_schema=TopicSummaryOutput,
        )

        response = self.client.models.generate_content(
            model=self.model,
            contents=prompt,
            config=config,
        )

        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, TopicSummaryOutput):
            return parsed
        if parsed is not None:
            return TopicSummaryOutput.model_validate(parsed)
        if getattr(response, "text", None):
            return TopicSummaryOutput.model_validate_json(response.text)
        raise RuntimeError("Gemini response contained neither parsed output nor JSON text.")


class FakeSummarizer(BaseSummarizer):
    """Deterministic offline summarizer for testing without API calls."""

    def summarize_topic(
        self,
        forum_key: str,
        signal: TopicSignalResult,
    ) -> TopicSummaryOutput:
        title = signal.scanned.summary.title
        count = len(signal.preprocessed_new_posts)
        if signal.scanned.status == "NEW":
            return TopicSummaryOutput(
                delta_summary=f"[{forum_key}] '{title}' 새 스레드가 등록되었습니다 (게시글 {count}건).",
                updated_running_context=f"{title}에 대한 초기 논의가 시작되었습니다.",
            )
        return TopicSummaryOutput(
            delta_summary=f"[{forum_key}] '{title}'에 새 댓글 {count}건이 추가되었습니다.",
            updated_running_context=f"{signal.scanned.previous_running_context} 최근 댓글 {count}건이 반영되었습니다.".strip(),
        )
