"""End-to-end orchestration pipeline for the Audiogames accessibility digest."""

from __future__ import annotations

import argparse
import html
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import yaml

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - optional in environments with env vars preloaded
    def load_dotenv(*args: Any, **kwargs: Any) -> bool:
        return False

from src.db import StateDB
from src.fetcher import BaseFetcher, create_fetcher
from src.mailer import BaseMailer, SmtpMailer
from src.preprocessor import classify_topic_signal
from src.renderer import (
    DigestBoardSection,
    DigestTopicEntry,
    LowSignalEntry,
    RenderedDigest,
    render_digest,
)
from src.scanner import ForumScanner
from src.summarizer import BaseSummarizer, GeminiSummarizer
from src.watchlist import match_watchlist


def load_config(config_path: str | Path = "config.yaml") -> dict[str, Any]:
    """Load YAML configuration."""
    with Path(config_path).open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _is_access_error(exc: Exception) -> bool:
    """Return True if an exception indicates a 403 / anti-bot session block."""
    msg = str(exc).lower()
    if "403" in msg or "anti-bot" in msg or "just a moment" in msg or "forbidden" in msg:
        return True
    response = getattr(exc, "response", None)
    if response is not None and getattr(response, "status_code", None) in {401, 403}:
        return True
    return False


def _build_session_alert_digest(error: Exception) -> RenderedDigest:
    """Build a concise screen-reader-friendly alert email for expired Chrome sessions."""
    subject = "[AudioGames 알림] 크롬 세션 재확인이 필요합니다"
    err_text = str(error)
    recovery_cmd = "powershell -ExecutionPolicy Bypass -File scripts\\refresh_session.ps1"

    text_body = "\n".join(
        [
            "AudioGames 포럼 수집 중 접근이 차단되어 크롬 세션 재확인이 필요합니다.",
            "기존 DB 확인 위치(last_seen_post_id)는 변경하지 않고 안전하게 중단했습니다.",
            "",
            f"오류 내용: {err_text}",
            "",
            "복구 방법:",
            "1. 아래 복구 스크립트를 실행해 크롬 창에서 게시판을 1회 확인하세요.",
            f"   {recovery_cmd}",
            "2. 확인 후 터미널에서 Enter를 누르면 세션을 저장하고 다이제스트를 다시 실행합니다.",
        ]
    )

    html_body = "\n".join(
        [
            "<!DOCTYPE html>",
            '<html lang="ko">',
            "<head><meta charset=\"utf-8\"><title>" + html.escape(subject) + "</title></head>",
            "<body>",
            "<h1>크롬 세션 재확인이 필요합니다</h1>",
            "<p>AudioGames 포럼 수집 중 접근이 차단되어 작업을 중단했습니다. "
            "DB의 마지막 확인 위치는 변경되지 않았습니다.</p>",
            f"<p><strong>오류 내용:</strong> {html.escape(err_text)}</p>",
            "<h2>복구 방법</h2>",
            "<ol>",
            f"<li>복구 스크립트 실행: <code>{html.escape(recovery_cmd)}</code></li>",
            "<li>열리는 크롬 창에서 게시판 접속을 확인한 뒤 터미널에서 Enter를 눌러 저장하세요.</li>",
            "</ol>",
            "</body>",
            "</html>",
        ]
    )

    return RenderedDigest(
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        audio_script_text=text_body,
    )


def run_digest(
    *,
    config: dict[str, Any],
    db: StateDB,
    fetcher: BaseFetcher,
    summarizer: Optional[BaseSummarizer] = None,
    mailer: Optional[BaseMailer] = None,
    seed_mode: bool = False,
    dry_run: bool = False,
    now: Optional[datetime] = None,
) -> Optional[RenderedDigest]:
    """Execute scanning, preprocessing, LLM summarization, rendering, and email delivery."""
    forum_cfg = config.get("forum", {})
    base_url = str(forum_cfg.get("base_url", "https://forum.audiogames.net"))
    max_pages = int(forum_cfg.get("max_pages_per_forum", 3))
    watchlist = [str(k) for k in config.get("watchlist", [])]
    forums = config.get("forums", [])

    scanner = ForumScanner(
        base_url=base_url,
        fetcher=fetcher,
        db=db,
        max_pages_per_forum=max_pages,
    )

    is_initial_seed = seed_mode or not db.is_any_forum_seeded()
    board_sections: list[DigestBoardSection] = []
    low_signal_items: list[LowSignalEntry] = []
    pending_scan_results = []
    pending_context_updates: list[tuple[int, str]] = []

    for forum in forums:
        forum_id = int(forum["id"])
        forum_key = str(forum.get("key", "general"))
        forum_name = str(forum["name"])
        forum_url = forum.get("url")

        try:
            scan_result = scanner.scan_forum(
                forum_id,
                forum_name,
                forum_url=str(forum_url) if forum_url else None,
                force_seed=is_initial_seed,
                commit=is_initial_seed,
                now=now,
            )
        except Exception as exc:
            if _is_access_error(exc):
                if not dry_run and mailer is not None:
                    try:
                        mailer.send(_build_session_alert_digest(exc))
                        print("Sent session re-verification alert email.")
                    except Exception as mail_exc:  # pragma: no cover
                        print(f"Failed to send session alert email: {mail_exc}")
            raise

        if scan_result.is_seed_run:
            continue

        pending_scan_results.append(scan_result)
        section = DigestBoardSection(forum_id=forum_id, forum_name=forum_name)
        for scanned in scan_result.scanned_topics:
            signal = classify_topic_signal(scanned)
            if signal.is_low_signal:
                low_signal_items.append(
                    LowSignalEntry(forum_name=forum_name, signal=signal)
                )
                continue

            if summarizer is None:
                raise ValueError("A summarizer instance is required for non-seed runs.")

            summary_out = summarizer.summarize_topic(forum_key, signal)
            pending_context_updates.append(
                (scanned.summary.topic_id, summary_out.updated_running_context)
            )
            matched_kws = match_watchlist(
                watchlist, signal, delta_summary=summary_out.delta_summary
            )
            section.entries.append(
                DigestTopicEntry(
                    forum_id=forum_id,
                    forum_key=forum_key,
                    forum_name=forum_name,
                    signal=signal,
                    summary_output=summary_out,
                    matched_keywords=matched_kws,
                )
            )

        if section.entries:
            board_sections.append(section)

    if is_initial_seed:
        print("Seed mode completed: baseline saved to SQLite without sending email.")
        return None

    has_updates = bool(board_sections or low_signal_items)
    if not has_updates:
        for scan_result in pending_scan_results:
            scanner.commit_scan_result(scan_result)
        print("No new or updated topics found. Skipping email delivery.")
        return None

    rendered = render_digest(
        base_url=base_url,
        boards=board_sections,
        low_signal_items=low_signal_items,
        generated_at=now,
    )

    if dry_run:
        print(rendered.text_body)
        for scan_result in pending_scan_results:
            scanner.commit_scan_result(scan_result)
        for topic_id, running_context in pending_context_updates:
            db.update_running_context(topic_id, running_context)
        return rendered

    if mailer is None:
        raise ValueError("A mailer instance is required unless dry_run=True.")
    mailer.send(rendered)
    for scan_result in pending_scan_results:
        scanner.commit_scan_result(scan_result)
    for topic_id, running_context in pending_context_updates:
        db.update_running_context(topic_id, running_context)
    print(f"Digest email sent: {rendered.subject}")
    return rendered


def main(argv: Optional[list[str]] = None) -> int:
    """CLI entrypoint for local execution and GitHub Actions."""
    load_dotenv()
    parser = argparse.ArgumentParser(description="Audiogames Personal Accessibility Digest")
    parser.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    parser.add_argument(
        "--seed",
        action="store_true",
        help="Run in seed mode (save baseline without sending email)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print rendered text digest instead of sending email",
    )
    args = parser.parse_args(argv)

    env_seed = os.getenv("SEED_MODE", "false").strip().lower() in {"1", "true", "yes"}
    seed_mode = args.seed or env_seed

    config = load_config(args.config)
    forum_cfg = config.get("forum", {})
    db_path = config.get("database", {}).get("path", "data/state.db")

    with (
        create_fetcher(
            min_delay_seconds=float(forum_cfg.get("min_delay_seconds", 3.0)),
            max_delay_seconds=float(forum_cfg.get("max_delay_seconds", 5.0)),
            timeout_seconds=float(forum_cfg.get("timeout_seconds", 20.0)),
            user_agent=str(
                forum_cfg.get(
                    "user_agent",
                    "AudiogamesPersonalDigest/1.0 (Personal Accessibility Reader)",
                )
            ),
        ) as fetcher,
        StateDB(db_path) as db,
    ):
        is_initial_seed = seed_mode or not db.is_any_forum_seeded()
        summarizer = None if is_initial_seed else GeminiSummarizer()
        mailer: Optional[BaseMailer] = None
        if not args.dry_run:
            try:
                mailer = SmtpMailer()
            except ValueError:
                if not is_initial_seed:
                    raise

        run_digest(
            config=config,
            db=db,
            fetcher=fetcher,
            summarizer=summarizer,
            mailer=mailer,
            seed_mode=seed_mode,
            dry_run=args.dry_run,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
