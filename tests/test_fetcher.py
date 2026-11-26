"""Unit tests for fetcher abstractions and polite rate limiting."""

import os
import random
import unittest
from unittest.mock import patch

from src.fetcher import (
    CurlCffiFetcher,
    FixtureFetcher,
    PoliteHttpFetcher,
    ProxyApiFetcher,
    create_fetcher,
)


class _FakeResponse:
    def __init__(self, text: str) -> None:
        self.text = text
        self.encoding = "utf-8"
        self.apparent_encoding = "utf-8"

    def raise_for_status(self) -> None:
        return None


class _FakeSession:
    def __init__(self) -> None:
        self.headers: dict[str, str] = {}
        self.urls: list[str] = []

    def get(self, url: str, params: object = None, timeout: float = 20.0) -> _FakeResponse:
        self.urls.append(url if params is None else f"{url}?params={params}")
        return _FakeResponse(f"<html>{url}</html>")


class TestFetchers(unittest.TestCase):
    def test_polite_http_fetcher_enforces_delay_between_requests(self) -> None:
        clock = [100.0]
        sleeps: list[float] = []

        def fake_monotonic() -> float:
            return clock[0]

        def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)
            clock[0] += seconds

        session = _FakeSession()
        fetcher = PoliteHttpFetcher(
            min_delay_seconds=3.0,
            max_delay_seconds=5.0,
            session=session,  # type: ignore[arg-type]
            sleep_fn=fake_sleep,
            monotonic_fn=fake_monotonic,
            rng=random.Random(42),
        )

        fetcher.fetch("https://forum.audiogames.net/viewforum.php?id=27")
        self.assertEqual(sleeps, [])

        fetcher.fetch("https://forum.audiogames.net/viewtopic.php?id=501")
        self.assertEqual(len(sleeps), 1)
        self.assertGreaterEqual(sleeps[0], 3.0)
        self.assertLessEqual(sleeps[0], 5.0)

    def test_fixture_fetcher_records_urls(self) -> None:
        fetcher = FixtureFetcher({"https://example.com/a": "<html>A</html>"})
        html = fetcher.fetch("https://example.com/a")
        self.assertEqual(html, "<html>A</html>")
        self.assertEqual(fetcher.requested_urls, ["https://example.com/a"])

    def test_curl_cffi_fetcher_uses_injected_session_and_delay(self) -> None:
        clock = [50.0]
        sleeps: list[float] = []
        session = _FakeSession()
        fetcher = CurlCffiFetcher(
            min_delay_seconds=3.0,
            max_delay_seconds=5.0,
            session=session,
            sleep_fn=lambda s: sleeps.append(s),
            monotonic_fn=lambda: clock[0],
            rng=random.Random(1),
        )
        html1 = fetcher.fetch("https://forum.audiogames.net/forum/25/new-releases-room/")
        self.assertIn("new-releases-room", html1)
        self.assertEqual(sleeps, [])

        fetcher.fetch("https://forum.audiogames.net/forum/31/play-testing/")
        self.assertEqual(len(sleeps), 1)
        self.assertGreaterEqual(sleeps[0], 3.0)

    def test_proxy_api_fetcher_and_create_fetcher_factory(self) -> None:
        session = _FakeSession()
        proxy_fetcher = ProxyApiFetcher(
            proxy_url_template="https://gateway.example.com/fetch?target={url}",
            session=session,  # type: ignore[arg-type]
        )
        proxy_fetcher.fetch("https://forum.audiogames.net/forum/25/new-releases-room/")
        self.assertEqual(
            session.urls[0],
            "https://gateway.example.com/fetch?target=https%3A%2F%2Fforum.audiogames.net%2Fforum%2F25%2Fnew-releases-room%2F",
        )

        with patch.dict(os.environ, {"FETCHER_TYPE": "requests"}):
            self.assertIsInstance(create_fetcher(), PoliteHttpFetcher)

        with patch.dict(
            os.environ,
            {"FETCHER_TYPE": "proxy_api", "FETCH_PROXY_URL": "https://gateway.example.com/fetch"},
        ):
            self.assertIsInstance(create_fetcher(), ProxyApiFetcher)


if __name__ == "__main__":
    unittest.main()
