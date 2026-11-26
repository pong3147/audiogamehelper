"""PunBB HTML selectors and parsing helpers separated from fetching and scanning logic."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup, Tag


@dataclass(frozen=True, slots=True)
class PunBBSelectors:
    """CSS selectors supporting both live AudioGames.net (PunBB 1.4 Oxygen) and classic PunBB."""

    forum_table_rows: str = "div.main-forum div.main-item, #vf tbody tr"
    sticky_row_classes: tuple[str, ...] = ("sticky", "isticky")
    topic_link: str = "div.item-subject h3 a[href*='/topic/'], td.tcl a[href*='viewtopic.php']"
    reply_count_cell: str = "li.info-replies strong, td.tc2"
    last_post_link: str = "li.info-lastpost a[href*='/post/'], td.tcr a[href*='viewtopic.php']"
    last_poster_span: str = "li.info-lastpost cite, td.tcr span.byuser"

    pagination_links: str = "p.paging a, div.pagelink a, p.pagelink a"
    pagination_strong: str = "p.paging strong, div.pagelink strong, p.pagelink strong"

    post_blocks: str = "div.blockpost, div.main-topic div.post"
    post_head_id: str = "div.posthead[id]"
    post_header_link: str = "span.post-num a.permalink, h2 a[href*='#p']"
    post_timestamp: str = "span.post-link, h2 a[href*='#p']"
    post_author: str = "ul.author-ident li.username a, ul.author-ident li.username, span.post-byline a, div.postleft dt strong, div.postleft dt a"
    post_body: str = "div.entry-content, div.postmsg"
    post_signature: str = "div.sig-content"
    post_edit_note: str = "span.post-edit, p.postedit em, p.postedit"


DEFAULT_SELECTORS = PunBBSelectors()

_TOPIC_PATH_ID_RE = re.compile(r"/topic/(\d+)/")
_POST_ID_RE = re.compile(r"(?:pid=|/post/|#p|^p)(\d+)")
_PAGE_NUM_RE = re.compile(r"(?:[?&]p=|/page/)(\d+)")
_CLASSIC_EDITED_TIME_RE = re.compile(r"\(([^)]+)\)\s*$")
_OXYGEN_EDITED_RE = re.compile(r"^\(edited by .+?\s+(.+)\)$", re.IGNORECASE)


@dataclass(slots=True)
class TopicSummary:
    """Lightweight metadata extracted from a forum listing row."""

    topic_id: int
    forum_id: int
    title: str
    reply_count: int
    last_post_id: Optional[int]
    last_post_at_raw: Optional[str]
    last_post_at_iso: Optional[str]
    last_poster: Optional[str]
    is_sticky: bool = False
    topic_url: Optional[str] = None


@dataclass(slots=True)
class PostItem:
    """Parsed post extracted from a topic page."""

    post_id: int
    topic_id: int
    author: str
    posted_at_raw: str
    posted_at_iso: Optional[str]
    body_html: str
    body_text: str
    body_hash: str
    last_edited: Optional[str] = None
    is_op: bool = False


def compute_content_hash(text: str) -> str:
    """Compute a normalized SHA-256 hash of post text for OP edit detection."""
    normalized = " ".join(text.split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def parse_forum_datetime(
    raw: Optional[str],
    *,
    now: Optional[datetime] = None,
) -> Optional[str]:
    """Parse common PunBB timestamp strings into UTC ISO-8601 strings."""
    if not raw:
        return None
    cleaned = " ".join(raw.strip().split())
    ref_now = now or datetime.now(timezone.utc)

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d-%m-%Y %H:%M:%S"):
        try:
            dt = datetime.strptime(cleaned, fmt).replace(tzinfo=timezone.utc)
            return dt.isoformat()
        except ValueError:
            continue

    lowered = cleaned.lower()
    if lowered.startswith("today "):
        time_part = cleaned[6:].strip()
        for fmt in ("%H:%M:%S", "%H:%M"):
            try:
                parsed_t = datetime.strptime(time_part, fmt).time()
                dt = datetime.combine(ref_now.date(), parsed_t, tzinfo=timezone.utc)
                return dt.isoformat()
            except ValueError:
                continue

    if lowered.startswith("yesterday "):
        time_part = cleaned[10:].strip()
        for fmt in ("%H:%M:%S", "%H:%M"):
            try:
                parsed_t = datetime.strptime(time_part, fmt).time()
                dt = datetime.combine(
                    (ref_now - timedelta(days=1)).date(),
                    parsed_t,
                    tzinfo=timezone.utc,
                )
                return dt.isoformat()
            except ValueError:
                continue

    return None


def _extract_topic_id(href: str, row_id: str = "") -> Optional[int]:
    match = _TOPIC_PATH_ID_RE.search(href)
    if match:
        return int(match.group(1))
    parsed = urlparse(href)
    qs = parse_qs(parsed.query)
    if "id" in qs and qs["id"]:
        try:
            return int(qs["id"][0])
        except ValueError:
            return None
    if row_id.startswith("topic") and row_id[5:].isdigit():
        return int(row_id[5:])
    return None


def _extract_post_id(value: str) -> Optional[int]:
    match = _POST_ID_RE.search(value)
    if not match:
        return None
    return int(match.group(1))


def extract_total_pages(
    html: str,
    selectors: PunBBSelectors = DEFAULT_SELECTORS,
) -> int:
    """Return the highest page number found in PunBB pagination controls (default 1)."""
    soup = BeautifulSoup(html, "html.parser")
    max_page = 1

    for link in soup.select(selectors.pagination_links):
        href = link.get("href", "")
        match = _PAGE_NUM_RE.search(str(href))
        if match:
            max_page = max(max_page, int(match.group(1)))
        text = link.get_text(strip=True)
        if text.isdigit():
            max_page = max(max_page, int(text))

    for strong in soup.select(selectors.pagination_strong):
        text = strong.get_text(strip=True)
        if text.isdigit():
            max_page = max(max_page, int(text))

    return max_page


def parse_forum_listing(
    html: str,
    forum_id: int,
    *,
    base_url: Optional[str] = None,
    selectors: PunBBSelectors = DEFAULT_SELECTORS,
    now: Optional[datetime] = None,
) -> list[TopicSummary]:
    """Parse a PunBB viewforum page into lightweight TopicSummary items."""
    soup = BeautifulSoup(html, "html.parser")
    results: list[TopicSummary] = []

    for row in soup.select(selectors.forum_table_rows):
        topic_link = row.select_one(selectors.topic_link)
        if topic_link is None:
            continue

        href = str(topic_link.get("href", ""))
        row_id = str(row.get("id", ""))
        topic_id = _extract_topic_id(href, row_id=row_id)
        if topic_id is None:
            continue

        title = " ".join(topic_link.get_text(strip=True).split())
        classes = set(row.get("class") or [])
        is_sticky = any(cls in classes for cls in selectors.sticky_row_classes)

        reply_cell = row.select_one(selectors.reply_count_cell)
        reply_text = reply_cell.get_text(strip=True).replace(",", "") if reply_cell else "0"
        reply_count = int(reply_text) if reply_text.isdigit() else 0

        last_post_link = row.select_one(selectors.last_post_link)
        last_post_id: Optional[int] = None
        last_post_at_raw: Optional[str] = None
        if last_post_link is not None:
            last_href = str(last_post_link.get("href", ""))
            last_post_id = _extract_post_id(last_href)
            last_post_at_raw = " ".join(last_post_link.get_text(strip=True).split()) or None

        last_poster_el = row.select_one(selectors.last_poster_span)
        last_poster: Optional[str] = None
        if last_poster_el is not None:
            poster_text = " ".join(last_poster_el.get_text(strip=True).split())
            if poster_text.lower().startswith("by "):
                poster_text = poster_text[3:].strip()
            last_poster = poster_text or None

        resolved_topic_url: Optional[str] = None
        if href.startswith("http"):
            resolved_topic_url = href
        elif href.startswith("/") and base_url:
            resolved_topic_url = urljoin(base_url.rstrip("/") + "/", href)

        results.append(
            TopicSummary(
                topic_id=topic_id,
                forum_id=forum_id,
                title=title,
                reply_count=reply_count,
                last_post_id=last_post_id,
                last_post_at_raw=last_post_at_raw,
                last_post_at_iso=parse_forum_datetime(last_post_at_raw, now=now),
                last_poster=last_poster,
                is_sticky=is_sticky,
                topic_url=resolved_topic_url,
            )
        )

    return results


def _extract_edit_timestamp(block: Tag, selectors: PunBBSelectors) -> Optional[str]:
    edit_el = block.select_one(selectors.post_edit_note)
    if edit_el is None:
        return None
    text = " ".join(edit_el.get_text(strip=True).split())
    if not text:
        return None
    oxygen_match = _OXYGEN_EDITED_RE.match(text)
    if oxygen_match:
        return oxygen_match.group(1).strip()
    classic_match = _CLASSIC_EDITED_TIME_RE.search(text)
    if classic_match:
        return classic_match.group(1).strip()
    return text


def parse_topic_posts(
    html: str,
    topic_id: int,
    *,
    page_number: int = 1,
    selectors: PunBBSelectors = DEFAULT_SELECTORS,
    now: Optional[datetime] = None,
) -> list[PostItem]:
    """Parse all posts on a single PunBB viewtopic page."""
    soup = BeautifulSoup(html, "html.parser")
    posts: list[PostItem] = []

    blocks = soup.select(selectors.post_blocks)
    for idx, block in enumerate(blocks):
        block_id = str(block.get("id", ""))
        post_id = _extract_post_id(block_id)
        if post_id is None:
            head_el = block.select_one(selectors.post_head_id)
            if head_el is not None:
                post_id = _extract_post_id(str(head_el.get("id", "")))
        header_link = block.select_one(selectors.post_header_link)
        if post_id is None and header_link is not None:
            post_id = _extract_post_id(str(header_link.get("href", "")))
        if post_id is None:
            continue

        ts_el = block.select_one(selectors.post_timestamp)
        posted_at_raw = " ".join(ts_el.get_text(strip=True).split()) if ts_el is not None else ""
        posted_at_iso = parse_forum_datetime(posted_at_raw, now=now)

        author_el = block.select_one(selectors.post_author)
        author = " ".join(author_el.get_text(strip=True).split()) if author_el else "Unknown"

        body_el = block.select_one(selectors.post_body)
        if body_el is not None:
            body_copy = BeautifulSoup(body_el.decode_contents(), "html.parser")
            for sig in body_copy.select(selectors.post_signature):
                sig.decompose()
            body_html = body_copy.decode_contents()
            body_text = body_copy.get_text("\n", strip=True)
        else:
            body_html = ""
            body_text = ""

        posts.append(
            PostItem(
                post_id=post_id,
                topic_id=topic_id,
                author=author,
                posted_at_raw=posted_at_raw,
                posted_at_iso=posted_at_iso,
                body_html=body_html,
                body_text=body_text,
                body_hash=compute_content_hash(body_text),
                last_edited=_extract_edit_timestamp(block, selectors),
                is_op=(page_number == 1 and idx == 0),
            )
        )

    return posts
