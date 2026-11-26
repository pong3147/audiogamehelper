"""Unit tests for fetcher abstractions and polite rate limiting."""

import random
import unittest

from src.fetcher import FixtureFetcher, PoliteHttpFetcher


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

    def get(self, url: str, timeout: float = 20.0) -> _FakeResponse:
        self.urls.append(url)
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


if __name__ == "__main__":
    unittest.main()
