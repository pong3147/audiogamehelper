"""Pluggable HTTP fetching interfaces with polite rate limiting."""

from __future__ import annotations

import os
import random
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Mapping, Optional
from urllib.parse import quote

import requests


class BaseFetcher(ABC):
    """Abstract HTML fetcher interface so HTTP transport can be swapped or mocked."""

    @abstractmethod
    def fetch(self, url: str) -> str:
        """Fetch and return the HTML text for a given URL."""


class _PoliteRateLimiter:
    """Shared polite 3-5 second delay helper for HTTP fetchers."""

    def __init__(
        self,
        *,
        min_delay_seconds: float = 3.0,
        max_delay_seconds: float = 5.0,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        rng: Optional[random.Random] = None,
    ) -> None:
        if min_delay_seconds < 0 or max_delay_seconds < min_delay_seconds:
            raise ValueError("Invalid delay bounds: ensure 0 <= min_delay_seconds <= max_delay_seconds.")
        self.min_delay_seconds = min_delay_seconds
        self.max_delay_seconds = max_delay_seconds
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn
        self._rng = rng or random.Random()
        self._last_request_at: Optional[float] = None

    def wait_if_needed(self) -> None:
        if self._last_request_at is None:
            return
        target_delay = self._rng.uniform(self.min_delay_seconds, self.max_delay_seconds)
        elapsed = self._monotonic() - self._last_request_at
        remaining = target_delay - elapsed
        if remaining > 0:
            self._sleep(remaining)

    def mark_completed(self) -> None:
        self._last_request_at = self._monotonic()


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
        self.timeout_seconds = timeout_seconds
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent})
        self._limiter = _PoliteRateLimiter(
            min_delay_seconds=min_delay_seconds,
            max_delay_seconds=max_delay_seconds,
            sleep_fn=sleep_fn,
            monotonic_fn=monotonic_fn,
            rng=rng,
        )

    def fetch(self, url: str) -> str:
        self._limiter.wait_if_needed()
        response = self.session.get(url, timeout=self.timeout_seconds)
        self._limiter.mark_completed()
        response.raise_for_status()
        if not response.encoding:
            response.encoding = response.apparent_encoding or "utf-8"
        return response.text


class CurlCffiFetcher(BaseFetcher):
    """curl_cffi-based fetcher using standard Chrome TLS/header impersonation."""

    def __init__(
        self,
        *,
        impersonate: str = "chrome",
        min_delay_seconds: float = 3.0,
        max_delay_seconds: float = 5.0,
        timeout_seconds: float = 20.0,
        session: Optional[Any] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        rng: Optional[random.Random] = None,
    ) -> None:
        self.impersonate = impersonate
        self.timeout_seconds = timeout_seconds
        if session is not None:
            self.session = session
        else:
            from curl_cffi import requests as curl_requests

            self.session = curl_requests.Session(impersonate=impersonate)
        self._limiter = _PoliteRateLimiter(
            min_delay_seconds=min_delay_seconds,
            max_delay_seconds=max_delay_seconds,
            sleep_fn=sleep_fn,
            monotonic_fn=monotonic_fn,
            rng=rng,
        )

    def fetch(self, url: str) -> str:
        self._limiter.wait_if_needed()
        response = self.session.get(url, timeout=self.timeout_seconds)
        self._limiter.mark_completed()
        response.raise_for_status()
        return response.text


class ProxyApiFetcher(BaseFetcher):
    """External web-fetch gateway fetcher configured via FETCH_PROXY_URL."""

    def __init__(
        self,
        *,
        proxy_url_template: Optional[str] = None,
        min_delay_seconds: float = 3.0,
        max_delay_seconds: float = 5.0,
        timeout_seconds: float = 30.0,
        session: Optional[requests.Session] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        rng: Optional[random.Random] = None,
    ) -> None:
        resolved_template = (
            proxy_url_template
            if proxy_url_template is not None
            else os.getenv("FETCH_PROXY_URL", "")
        ).strip()
        if not resolved_template:
            raise ValueError(
                "FETCH_PROXY_URL environment variable is required when FETCHER_TYPE=proxy_api."
            )
        self.proxy_url_template = resolved_template
        self.timeout_seconds = timeout_seconds
        self.session = session or requests.Session()
        self._limiter = _PoliteRateLimiter(
            min_delay_seconds=min_delay_seconds,
            max_delay_seconds=max_delay_seconds,
            sleep_fn=sleep_fn,
            monotonic_fn=monotonic_fn,
            rng=rng,
        )

    def _build_gateway_request(self, target_url: str) -> tuple[str, Optional[dict[str, str]]]:
        if "{url}" in self.proxy_url_template:
            return self.proxy_url_template.replace("{url}", quote(target_url, safe="")), None
        return self.proxy_url_template, {"url": target_url}

    def fetch(self, url: str) -> str:
        gateway_url, params = self._build_gateway_request(url)
        self._limiter.wait_if_needed()
        response = self.session.get(gateway_url, params=params, timeout=self.timeout_seconds)
        self._limiter.mark_completed()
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


def create_fetcher(
    fetcher_type: Optional[str] = None,
    *,
    min_delay_seconds: float = 3.0,
    max_delay_seconds: float = 5.0,
    timeout_seconds: float = 20.0,
    user_agent: str = "AudiogamesPersonalDigest/1.0 (Personal Accessibility Reader)",
) -> BaseFetcher:
    """Instantiate a fetcher selected by FETCHER_TYPE (default: curl_cffi)."""
    selected = (fetcher_type or os.getenv("FETCHER_TYPE") or "curl_cffi").strip().lower()
    if selected == "curl_cffi":
        return CurlCffiFetcher(
            min_delay_seconds=min_delay_seconds,
            max_delay_seconds=max_delay_seconds,
            timeout_seconds=timeout_seconds,
        )
    if selected == "requests":
        return PoliteHttpFetcher(
            min_delay_seconds=min_delay_seconds,
            max_delay_seconds=max_delay_seconds,
            timeout_seconds=timeout_seconds,
            user_agent=user_agent,
        )
    if selected == "proxy_api":
        return ProxyApiFetcher(
            min_delay_seconds=min_delay_seconds,
            max_delay_seconds=max_delay_seconds,
            timeout_seconds=max(timeout_seconds, 30.0),
        )
    raise ValueError(
        f"Unsupported FETCHER_TYPE: {selected!r}. Expected 'curl_cffi', 'requests', or 'proxy_api'."
    )
