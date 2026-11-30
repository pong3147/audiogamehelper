"""Unit tests for fetcher abstractions and polite rate limiting."""

import os
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.fetcher import (
    CurlCffiFetcher,
    FixtureFetcher,
    PlaywrightFetcher,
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

        with patch.dict(os.environ, {"FETCHER_TYPE": "playwright", "PLAYWRIGHT_HEADLESS": "false"}):
            pw_fetcher = create_fetcher()
            self.assertIsInstance(pw_fetcher, PlaywrightFetcher)
            assert isinstance(pw_fetcher, PlaywrightFetcher)
            self.assertFalse(pw_fetcher.headless)

    def test_playwright_fetcher_uses_persistent_context_and_blocks_on_challenge(self) -> None:
        launch_calls: list[dict] = []

        class _FakePage:
            def __init__(self, status: int, title: str, html: str) -> None:
                self._status = status
                self._title = title
                self._html = html

            def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 30000):
                return SimpleNamespace(status=self._status)

            def title(self) -> str:
                return self._title

            def content(self) -> str:
                return self._html

        class _FakeContext:
            def __init__(self, page: _FakePage) -> None:
                self.pages = [page]
                self.closed = False

            def close(self) -> None:
                self.closed = True

        def make_factory(status: int, title: str, html: str):
            class _FakePWCM:
                def __enter__(self):
                    page = _FakePage(status, title, html)
                    ctx = _FakeContext(page)

                    def launch_persistent_context(**kwargs):
                        launch_calls.append(kwargs)
                        return ctx

                    return SimpleNamespace(
                        chromium=SimpleNamespace(launch_persistent_context=launch_persistent_context)
                    )

                def __exit__(self, exc_type, exc_val, exc_tb):
                    return None

            return lambda: _FakePWCM()

        with tempfile.TemporaryDirectory() as tmpdir:
            profile_dir = Path(tmpdir) / "browser_profile"
            fetcher = PlaywrightFetcher(
                user_data_dir=profile_dir,
                headless=False,
                channel="msedge",
                playwright_factory=make_factory(200, "New Releases Room", "<html><body>OK</body></html>"),
            )
            html = fetcher.fetch("https://forum.audiogames.net/forum/25/new-releases-room/")
            self.assertIn("OK", html)
            self.assertEqual(launch_calls[0]["channel"], "msedge")
            self.assertFalse(launch_calls[0]["headless"])
            self.assertEqual(launch_calls[0]["user_data_dir"], str(profile_dir))

            blocked_fetcher = PlaywrightFetcher(
                user_data_dir=profile_dir,
                playwright_factory=make_factory(403, "Just a moment...", "<html>Challenge</html>"),
            )
            with self.assertRaises(RuntimeError):
                blocked_fetcher.fetch("https://forum.audiogames.net/forum/25/new-releases-room/")

    def test_playwright_fetcher_connects_over_cdp_when_env_set(self) -> None:
        cdp_calls: list[str] = []
        launch_calls: list[dict] = []

        class _FakePage:
            def __init__(self) -> None:
                self.closed = False

            def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 30000):
                return SimpleNamespace(status=200)

            def title(self) -> str:
                return "New Releases Room"

            def content(self) -> str:
                return "<html><body>CDP OK</body></html>"

            def close(self) -> None:
                self.closed = True

        fake_page = _FakePage()

        class _FakeContext:
            def new_page(self) -> _FakePage:
                return fake_page

        class _FakeBrowser:
            def __init__(self) -> None:
                self.contexts = [_FakeContext()]
                self.closed = False

            def close(self) -> None:
                self.closed = True

        fake_browser = _FakeBrowser()

        class _FakePWCM:
            def __enter__(self):
                def connect_over_cdp(url: str) -> _FakeBrowser:
                    cdp_calls.append(url)
                    return fake_browser

                def launch_persistent_context(**kwargs):
                    launch_calls.append(kwargs)
                    return None

                return SimpleNamespace(
                    chromium=SimpleNamespace(
                        connect_over_cdp=connect_over_cdp,
                        launch_persistent_context=launch_persistent_context,
                    )
                )

            def __exit__(self, exc_type, exc_val, exc_tb):
                return None

        with patch.dict(os.environ, {"PLAYWRIGHT_CDP_URL": "http://localhost:9222"}):
            fetcher = PlaywrightFetcher(playwright_factory=lambda: _FakePWCM())
            html = fetcher.fetch("https://forum.audiogames.net/forum/25/new-releases-room/")

        self.assertIn("CDP OK", html)
        self.assertEqual(cdp_calls, ["http://localhost:9222"])
        self.assertEqual(launch_calls, [])
        self.assertTrue(fake_page.closed)
        self.assertTrue(fake_browser.closed)

    def test_playwright_fetcher_reuses_context_when_used_as_context_manager(self) -> None:
        cdp_calls: list[str] = []
        created_pages: list[object] = []

        class _FakePage:
            def __init__(self) -> None:
                self.closed = False
                self.url = ""

            def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 30000):
                self.url = url
                return SimpleNamespace(status=200)

            def title(self) -> str:
                return "Forum"

            def content(self) -> str:
                return f"<html>{self.url}</html>"

            def close(self) -> None:
                self.closed = True

        class _FakeContext:
            def new_page(self) -> _FakePage:
                p = _FakePage()
                created_pages.append(p)
                return p

        class _FakeBrowser:
            def __init__(self) -> None:
                self.contexts = [_FakeContext()]
                self.closed = False

            def close(self) -> None:
                self.closed = True

        fake_browser = _FakeBrowser()

        class _FakePWCM:
            def __enter__(self):
                def connect_over_cdp(url: str) -> _FakeBrowser:
                    cdp_calls.append(url)
                    return fake_browser

                return SimpleNamespace(
                    chromium=SimpleNamespace(connect_over_cdp=connect_over_cdp)
                )

            def __exit__(self, exc_type, exc_val, exc_tb):
                return None

        fetcher = PlaywrightFetcher(
            cdp_url="http://localhost:9222",
            min_delay_seconds=0.0,
            max_delay_seconds=0.0,
            playwright_factory=lambda: _FakePWCM(),
        )
        with fetcher:
            html1 = fetcher.fetch("https://forum.audiogames.net/forum/25/new-releases-room/")
            html2 = fetcher.fetch("https://forum.audiogames.net/forum/31/play-testing/")

        self.assertIn("new-releases-room", html1)
        self.assertIn("play-testing", html2)
        self.assertEqual(len(cdp_calls), 1)
        self.assertEqual(len(created_pages), 1)
        self.assertTrue(fake_browser.closed)


if __name__ == "__main__":
    unittest.main()
