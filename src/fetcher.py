"""Pluggable HTTP fetching interfaces with polite rate limiting."""

from __future__ import annotations

import random
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable, Mapping, Optional

import requests


class BaseFetcher(ABC):
    """Abstract HTML fetcher interface so HTTP transport can be swapped or mocked."""

    @abstractmethod
    def fetch(self, url: str) -> str:
        """Fetch and return the HTML text for a given URL."""


class PoliteHttpFetcher(BaseFetcher):
    """Requests-based fetcher enforcing a polite 3-5 second delay between requests."""

    def __init__(
        self,
        *,
        min_delay_seconds: float = 3.0,
        max_delay_seconds: float = 5.0,
        timeout_seconds: float = 20.0,
        user_agent: str = "AudiogamesPersonalDigest/1.0 (Personal Accessibility Reader)",
        session: Optional[requests.Session] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        rng: Optional[random.Random] = None,
    ) -> None:
        if min_delay_seconds < 0 or max_delay_seconds < min_delay_seconds:
            raise ValueError("Invalid delay bounds: ensure 0 <= min_delay_seconds <= max_delay_seconds.")
        self.min_delay_seconds = min_delay_seconds
        self.max_delay_seconds = max_delay_seconds
        self.timeout_seconds = timeout_seconds
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent})
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn
        self._rng = rng or random.Random()
        self._last_request_at: Optional[float] = None

    def _wait_politely(self) -> None:
        if self._last_request_at is None:
            return
        target_delay = self._rng.uniform(self.min_delay_seconds, self.max_delay_seconds)
        elapsed = self._monotonic() - self._last_request_at
        remaining = target_delay - elapsed
        if remaining > 0:
            self._sleep(remaining)

    def fetch(self, url: str) -> str:
        self._wait_politely()
        response = self.session.get(url, timeout=self.timeout_seconds)
        self._last_request_at = self._monotonic()
        response.raise_for_status()
        if not response.encoding:
            response.encoding = response.apparent_encoding or "utf-8"
        return response.text


class FixtureFetcher(BaseFetcher):
    """In-memory or file-backed fetcher for deterministic tests and offline runs."""

    def __init__(self, mapping: Mapping[str, str | Path]) -> None:
        self._mapping = dict(mapping)
        self.requested_urls: list[str] = []

    def fetch(self, url: str) -> str:
        self.requested_urls.append(url)
        if url not in self._mapping:
            raise KeyError(f"Fixture URL not registered: {url}")
        target = self._mapping[url]
        if isinstance(target, Path):
            return target.read_text(encoding="utf-8")
        return target
