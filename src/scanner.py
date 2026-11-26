"""Incremental 2-stage forum scanner with tail-page watermarks and adaptive pagination."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal, Optional

from src.db import StateDB, TopicState, utc_now_iso
from src.fetcher import BaseFetcher
from src.selectors import (
    DEFAULT_SELECTORS,
    PostItem,
    PunBBSelectors,
    TopicSummary,
    extract_total_pages,
    parse_forum_listing,
    parse_topic_posts,
)

TopicStatus = Literal["NEW", "UPDATED", "UNCHANGED"]


@dataclass(slots=True)
class TopicUpdateRecord:
    """Deferred DB state update for a scanned topic."""

    topic_id: int
    forum_id: int
    title: str
    reply_count: int
    last_post_id: Optional[int]
    last_post_at: Optional[str]
    last_poster: Optional[str]
    last_seen_post_id: int
    op_post_id: Optional[int] = None
    op_last_edited: Optional[str] = None
    op_content_hash: Optional[str] = None


@dataclass(slots=True)
class ScannedTopic:
    """Result of scanning a new or updated topic."""

    status: Literal["NEW", "UPDATED"]
    summary: TopicSummary
    op_post: Optional[PostItem]
    op_edited: bool
    new_posts: list[PostItem] = field(default_factory=list)
    total_pages: int = 1
    first_new_post_id: Optional[int] = None
    previous_running_context: str = ""
    pending_update: Optional[TopicUpdateRecord] = None


@dataclass(slots=True)
class ForumScanResult:
    """Aggregated scan output for a single forum board."""

    forum_id: int
    forum_name: str
    is_seed_run: bool
    pages_scanned: int
    topics_unchanged: int
    scanned_topics: list[ScannedTopic] = field(default_factory=list)
    scan_started_at: str = ""


class ForumScanner:
    """Coordinates listing comparison, adaptive 3-page scan, and tail-page watermarking."""

    def __init__(
        self,
        *,
        base_url: str,
        fetcher: BaseFetcher,
        db: StateDB,
        max_pages_per_forum: int = 3,
        selectors: PunBBSelectors = DEFAULT_SELECTORS,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.fetcher = fetcher
        self.db = db
        self.max_pages_per_forum = max_pages_per_forum
        self.selectors = selectors

    def forum_page_url(
        self,
        forum_id: int,
        page: int = 1,
        *,
        forum_url: Optional[str] = None,
    ) -> str:
        """Build a PunBB viewforum URL (clean URL when forum_url is provided)."""
        if forum_url:
            clean = forum_url.rstrip("/")
            if page <= 1:
                return f"{clean}/"
            return f"{clean}/page/{page}/"
        if page <= 1:
            return f"{self.base_url}/viewforum.php?id={forum_id}"
        return f"{self.base_url}/viewforum.php?id={forum_id}&p={page}"

    def topic_page_url(
        self,
        topic_id: int,
        page: int = 1,
        *,
        topic_url: Optional[str] = None,
    ) -> str:
        """Build a PunBB viewtopic URL (clean URL when topic_url is provided)."""
        if topic_url:
            clean = topic_url.rstrip("/")
            if page <= 1:
                return f"{clean}/"
            return f"{clean}/page/{page}/"
        if page <= 1:
            return f"{self.base_url}/viewtopic.php?id={topic_id}"
        return f"{self.base_url}/viewtopic.php?id={topic_id}&p={page}"

    @staticmethod
    def classify_topic(summary: TopicSummary, stored: Optional[TopicState]) -> TopicStatus:
        """Classify a topic from listing metadata without fetching its body."""
        if stored is None:
            return "NEW"

        if (
            summary.last_post_id is not None
            and stored.last_post_id is not None
            and summary.last_post_id > stored.last_post_id
        ):
            return "UPDATED"

        if summary.reply_count != stored.reply_count:
            return "UPDATED"

        current_ts = summary.last_post_at_iso or summary.last_post_at_raw
        if current_ts and stored.last_post_at and current_ts != stored.last_post_at:
            return "UPDATED"

        return "UNCHANGED"

    @staticmethod
    def _is_older_than_checkpoint(summary: TopicSummary, checkpoint_iso: str) -> bool:
        """Return True when a non-sticky topic is strictly older than the last check time."""
        if summary.is_sticky or not summary.last_post_at_iso:
            return False
        try:
            topic_dt = datetime.fromisoformat(summary.last_post_at_iso)
            check_dt = datetime.fromisoformat(checkpoint_iso)
            return topic_dt < check_dt
        except ValueError:
            return False

    def _collect_listing_summaries(
        self,
        forum_id: int,
        *,
        forum_url: Optional[str] = None,
        is_seed_run: bool,
        last_checked_at: Optional[str],
        now: Optional[datetime],
    ) -> tuple[list[TopicSummary], int]:
        """Adaptive 1..3 page listing scan."""
        collected: list[TopicSummary] = []
        seen_topic_ids: set[int] = set()
        pages_scanned = 0

        for page in range(1, self.max_pages_per_forum + 1):
            html = self.fetcher.fetch(
                self.forum_page_url(forum_id, page, forum_url=forum_url)
            )
            pages_scanned += 1
            rows = parse_forum_listing(
                html,
                forum_id,
                base_url=self.base_url,
                selectors=self.selectors,
                now=now,
            )
            if not rows:
                break

            reached_older_topic = False
            for row in rows:
                if row.topic_id not in seen_topic_ids:
                    seen_topic_ids.add(row.topic_id)
                    collected.append(row)

                if (
                    not is_seed_run
                    and last_checked_at is not None
                    and self._is_older_than_checkpoint(row, last_checked_at)
                ):
                    reached_older_topic = True

            if reached_older_topic:
                break

            total_pages = extract_total_pages(html, selectors=self.selectors)
            if page >= total_pages:
                break

        return collected, pages_scanned

    @staticmethod
    def _detect_op_edit(op_post: Optional[PostItem], stored: Optional[TopicState]) -> bool:
        """Detect OP edit by comparing Last edited timestamp or normalized body hash."""
        if op_post is None or stored is None:
            return False
        # Listing-only seed runs leave OP baseline fields unset; establish baseline first.
        if stored.op_last_edited is None and stored.op_content_hash is None:
            return False
        if op_post.last_edited and op_post.last_edited != stored.op_last_edited:
            return True
        if stored.op_content_hash and op_post.body_hash != stored.op_content_hash:
            return True
        return False

    def _fetch_new_topic_details(
        self,
        summary: TopicSummary,
        *,
        is_seed_run: bool = False,
        now: Optional[datetime],
    ) -> ScannedTopic:
        """Fetch page 1 (OP) and at most the last tail page for a brand-new topic."""
        page1_html = self.fetcher.fetch(
            self.topic_page_url(summary.topic_id, 1, topic_url=summary.topic_url)
        )
        total_pages = extract_total_pages(page1_html, selectors=self.selectors)
        page1_posts = parse_topic_posts(
            page1_html,
            summary.topic_id,
            page_number=1,
            selectors=self.selectors,
            now=now,
        )
        op_post = page1_posts[0] if page1_posts else None

        collected_posts: list[PostItem] = list(page1_posts)
        if not is_seed_run and total_pages > 1:
            html = self.fetcher.fetch(
                self.topic_page_url(summary.topic_id, total_pages, topic_url=summary.topic_url)
            )
            tail_posts = parse_topic_posts(
                html,
                summary.topic_id,
                page_number=total_pages,
                selectors=self.selectors,
                now=now,
            )
            seen_ids = {p.post_id for p in collected_posts}
            for post in tail_posts:
                if post.post_id not in seen_ids:
                    collected_posts.append(post)
                    seen_ids.add(post.post_id)

        collected_posts.sort(key=lambda p: p.post_id)
        max_post_id = max(
            [summary.last_post_id or 0, *(p.post_id for p in collected_posts)]
        )
        first_new_id = collected_posts[0].post_id if collected_posts else summary.last_post_id

        pending_update = TopicUpdateRecord(
            topic_id=summary.topic_id,
            forum_id=summary.forum_id,
            title=summary.title,
            reply_count=summary.reply_count,
            last_post_id=summary.last_post_id or max_post_id,
            last_post_at=summary.last_post_at_iso or summary.last_post_at_raw,
            last_poster=summary.last_poster,
            last_seen_post_id=max_post_id,
            op_post_id=op_post.post_id if op_post else None,
            op_last_edited=op_post.last_edited if op_post else None,
            op_content_hash=op_post.body_hash if op_post else None,
        )

        return ScannedTopic(
            status="NEW",
            summary=summary,
            op_post=op_post,
            op_edited=False,
            new_posts=collected_posts,
            total_pages=total_pages,
            first_new_post_id=first_new_id,
            previous_running_context="",
            pending_update=pending_update,
        )

    def _fetch_updated_topic_details(
        self,
        summary: TopicSummary,
        stored: TopicState,
        *,
        now: Optional[datetime],
    ) -> ScannedTopic:
        """Fetch page 1 for OP edit detection and scan tail pages backward until watermark."""
        page1_html = self.fetcher.fetch(
            self.topic_page_url(summary.topic_id, 1, topic_url=summary.topic_url)
        )
        total_pages = extract_total_pages(page1_html, selectors=self.selectors)
        page1_posts = parse_topic_posts(
            page1_html,
            summary.topic_id,
            page_number=1,
            selectors=self.selectors,
            now=now,
        )
        op_post = page1_posts[0] if page1_posts else None
        op_edited = self._detect_op_edit(op_post, stored)

        new_posts: list[PostItem] = []
        watermark = stored.last_seen_post_id

        if total_pages == 1:
            new_posts = [p for p in page1_posts if p.post_id > watermark]
        else:
            for page in range(total_pages, 1, -1):
                html = self.fetcher.fetch(
                    self.topic_page_url(summary.topic_id, page, topic_url=summary.topic_url)
                )
                posts = parse_topic_posts(
                    html,
                    summary.topic_id,
                    page_number=page,
                    selectors=self.selectors,
                    now=now,
                )
                if not posts:
                    continue

                page_new = [p for p in posts if p.post_id > watermark]
                new_posts.extend(page_new)

                oldest_post_id_on_page = min(p.post_id for p in posts)
                if oldest_post_id_on_page <= watermark:
                    break
            else:
                new_posts.extend(p for p in page1_posts if p.post_id > watermark)

        new_posts.sort(key=lambda p: p.post_id)
        max_seen = max([watermark, *(p.post_id for p in new_posts)])
        first_new_id = new_posts[0].post_id if new_posts else None

        pending_update = TopicUpdateRecord(
            topic_id=summary.topic_id,
            forum_id=summary.forum_id,
            title=summary.title,
            reply_count=summary.reply_count,
            last_post_id=summary.last_post_id or max_seen,
            last_post_at=summary.last_post_at_iso or summary.last_post_at_raw,
            last_poster=summary.last_poster,
            last_seen_post_id=max_seen,
            op_post_id=op_post.post_id if op_post else stored.op_post_id,
            op_last_edited=op_post.last_edited if op_post else stored.op_last_edited,
            op_content_hash=op_post.body_hash if op_post else stored.op_content_hash,
        )

        return ScannedTopic(
            status="UPDATED",
            summary=summary,
            op_post=op_post,
            op_edited=op_edited,
            new_posts=new_posts,
            total_pages=total_pages,
            first_new_post_id=first_new_id,
            previous_running_context=stored.running_context,
            pending_update=pending_update,
        )

    def commit_scan_result(self, result: ForumScanResult) -> None:
        """Persist topic watermarks and forum checkpoint for a completed scan."""
        for topic in result.scanned_topics:
            if topic.pending_update is None:
                continue
            upd = topic.pending_update
            self.db.upsert_topic(
                topic_id=upd.topic_id,
                forum_id=upd.forum_id,
                title=upd.title,
                reply_count=upd.reply_count,
                last_post_id=upd.last_post_id,
                last_post_at=upd.last_post_at,
                last_poster=upd.last_poster,
                last_seen_post_id=upd.last_seen_post_id,
                op_post_id=upd.op_post_id,
                op_last_edited=upd.op_last_edited,
                op_content_hash=upd.op_content_hash,
            )
        self.db.update_forum_state(
            forum_id=result.forum_id,
            last_checked_at=result.scan_started_at or utc_now_iso(),
            seeded=True,
        )

    def scan_forum(
        self,
        forum_id: int,
        forum_name: str,
        *,
        forum_url: Optional[str] = None,
        force_seed: bool = False,
        commit: bool = True,
        now: Optional[datetime] = None,
    ) -> ForumScanResult:
        """Scan a forum board incrementally and optionally commit SQLite state."""
        scan_started_at = (now or datetime.now(timezone.utc)).isoformat()
        forum_state = self.db.get_forum_state(forum_id)
        is_seed_run = force_seed or not forum_state.seeded

        summaries, pages_scanned = self._collect_listing_summaries(
            forum_id,
            forum_url=forum_url,
            is_seed_run=is_seed_run,
            last_checked_at=forum_state.last_checked_at,
            now=now,
        )

        scanned_topics: list[ScannedTopic] = []
        topics_unchanged = 0

        for summary in summaries:
            stored = self.db.get_topic(summary.topic_id)
            status = self.classify_topic(summary, stored)

            if status == "UNCHANGED":
                topics_unchanged += 1
                continue

            if status == "NEW":
                if is_seed_run:
                    pending_update = TopicUpdateRecord(
                        topic_id=summary.topic_id,
                        forum_id=summary.forum_id,
                        title=summary.title,
                        reply_count=summary.reply_count,
                        last_post_id=summary.last_post_id,
                        last_post_at=summary.last_post_at_iso or summary.last_post_at_raw,
                        last_poster=summary.last_poster,
                        last_seen_post_id=summary.last_post_id or 0,
                    )
                    scanned_topics.append(
                        ScannedTopic(
                            status="NEW",
                            summary=summary,
                            op_post=None,
                            op_edited=False,
                            new_posts=[],
                            total_pages=1,
                            first_new_post_id=summary.last_post_id,
                            previous_running_context="",
                            pending_update=pending_update,
                        )
                    )
                else:
                    scanned_topics.append(
                        self._fetch_new_topic_details(
                            summary, is_seed_run=is_seed_run, now=now
                        )
                    )
            else:
                assert stored is not None
                scanned_topics.append(
                    self._fetch_updated_topic_details(summary, stored, now=now)
                )

        result = ForumScanResult(
            forum_id=forum_id,
            forum_name=forum_name,
            is_seed_run=is_seed_run,
            pages_scanned=pages_scanned,
            topics_unchanged=topics_unchanged,
            scanned_topics=scanned_topics,
            scan_started_at=scan_started_at,
        )
        if commit:
            self.commit_scan_result(result)
        return result
