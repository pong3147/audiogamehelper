"""Watchlist keyword matching for forum topics and summaries."""

from __future__ import annotations

import re
from typing import Iterable

from src.preprocessor import TopicSignalResult


def _compile_keyword_pattern(keyword: str) -> re.Pattern[str]:
    stripped = keyword.strip()
    escaped = re.escape(stripped)
    if stripped.isascii() and stripped.isalnum():
        return re.compile(rf"\b{escaped}\b", re.IGNORECASE)
    return re.compile(escaped, re.IGNORECASE)


def match_watchlist(
    watchlist: Iterable[str],
    signal: TopicSignalResult,
    delta_summary: str = "",
) -> list[str]:
    """Return watchlist keywords matched in a topic's title, posts, or summary."""
    haystack_parts: list[str] = [signal.scanned.summary.title]
    if signal.preprocessed_op is not None:
        haystack_parts.append(signal.preprocessed_op.clean_new_text)
    for post in signal.preprocessed_new_posts:
        haystack_parts.append(post.clean_new_text)
    if delta_summary:
        haystack_parts.append(delta_summary)

    haystack = "\n".join(part for part in haystack_parts if part)
    matched: list[str] = []
    for kw in watchlist:
        kw_clean = kw.strip()
        if not kw_clean:
            continue
        if _compile_keyword_pattern(kw_clean).search(haystack):
            matched.append(kw_clean)
    return matched
