"""Quote preprocessing and signal-to-noise classification for PunBB posts."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, Tag

from src.scanner import ScannedTopic
from src.selectors import PostItem

_CITE_SUFFIX_RE = re.compile(r"\s*(?:wrote|said|님이\s*작성)\s*:?\s*$", re.IGNORECASE)
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_PUNCT_TRIM_RE = re.compile(r"^[\W_]+|[\W_]+$", re.UNICODE)

_NOISE_PHRASES = frozenset(
    {
        "thanks",
        "thanks!",
        "thank you",
        "thank you!",
        "thx",
        "ty",
        "tysm",
        "following",
        "subscribing",
        "subscribed",
        "watching",
        "+1",
        "bump",
        "up",
        "nice",
        "awesome",
        "cool",
        "great",
        "good",
        "agree",
        "agreed",
        "same",
        "same here",
        "me too",
        "lol",
        "ok",
        "okay",
        "noted",
        "감사합니다",
        "고맙습니다",
        "구독",
        "팔로우",
    }
)


@dataclass(slots=True)
class PreprocessedPost:
    """Post content with quote blocks condensed and separated from new remarks."""

    post_id: int
    author: str
    posted_at_raw: str
    quoted_snippets: list[str]
    clean_new_text: str
    formatted_for_llm: str
    is_noise: bool
    is_op: bool = False


@dataclass(slots=True)
class TopicSignalResult:
    """Preprocessed topic payload classified as high-signal or low-signal noise."""

    scanned: ScannedTopic
    preprocessed_op: PreprocessedPost | None
    preprocessed_new_posts: list[PreprocessedPost] = field(default_factory=list)
    is_low_signal: bool = False
    low_signal_reason: str = ""


def _extract_quote_author(quote_node: Tag) -> str:
    cite = quote_node.find("cite")
    if cite is None:
        return "이전 작성자"
    raw = " ".join(cite.get_text(" ", strip=True).split())
    author = _CITE_SUFFIX_RE.sub("", raw).strip()
    return author or "이전 작성자"


def _condense_quote_node(quote_node: Tag, max_quote_chars: int) -> str:
    author = _extract_quote_author(quote_node)
    cite = quote_node.find("cite")
    if cite is not None:
        cite.decompose()
    quoted_text = " ".join(quote_node.get_text(" ", strip=True).split())
    if len(quoted_text) > max_quote_chars:
        quoted_text = quoted_text[: max_quote_chars - 3].rstrip() + "..."
    if quoted_text:
        return f'[인용: @{author} "{quoted_text}"]'
    return f"[인용: @{author} 발언 일부]"


def preprocess_post_html(body_html: str, max_quote_chars: int = 80) -> tuple[list[str], str]:
    """Separate and condense PunBB quote boxes/blockquotes from newly written text."""
    soup = BeautifulSoup(body_html or "", "html.parser")
    quoted_snippets: list[str] = []

    # First handle PunBB's outer div.quotebox (which wraps <cite> + <blockquote>)
    for quotebox in list(soup.select("div.quotebox")):
        if quotebox.parent is None:
            continue
        quoted_snippets.append(_condense_quote_node(quotebox, max_quote_chars))
        quotebox.decompose()

    # Then handle any standalone <blockquote> not inside a quotebox
    for bq in list(soup.select("blockquote")):
        if bq.parent is None:
            continue
        quoted_snippets.append(_condense_quote_node(bq, max_quote_chars))
        bq.decompose()

    clean_new_text = "\n".join(
        line.strip() for line in soup.get_text("\n").splitlines() if line.strip()
    )
    return quoted_snippets, clean_new_text


def is_low_signal_text(clean_text: str) -> bool:
    """Return True if the non-quoted text is only a trivial reaction like 'Thanks!' or '+1'."""
    stripped = " ".join(clean_text.split()).strip()
    if not stripped:
        return True

    if _URL_RE.search(stripped):
        return False

    lowered = stripped.lower()
    if lowered in _NOISE_PHRASES:
        return True

    normalized = _PUNCT_TRIM_RE.sub("", lowered)
    if not normalized or normalized in _NOISE_PHRASES:
        return True

    # Very short 1-2 word applause/acknowledgement without numbers/technical content
    words = normalized.split()
    if len(words) <= 2 and all(w in _NOISE_PHRASES for w in words):
        return True

    return False


def preprocess_post(post: PostItem, *, max_quote_chars: int = 80) -> PreprocessedPost:
    """Convert a PostItem into a quote-separated, noise-tagged PreprocessedPost."""
    quoted_snippets, clean_new_text = preprocess_post_html(
        post.body_html, max_quote_chars=max_quote_chars
    )
    if not clean_new_text and not quoted_snippets and post.body_text:
        clean_new_text = post.body_text.strip()

    lines = list(quoted_snippets)
    if clean_new_text:
        lines.append(clean_new_text)
    formatted_for_llm = "\n".join(lines) if lines else "(내용 없음)"

    return PreprocessedPost(
        post_id=post.post_id,
        author=post.author,
        posted_at_raw=post.posted_at_raw,
        quoted_snippets=quoted_snippets,
        clean_new_text=clean_new_text,
        formatted_for_llm=formatted_for_llm,
        is_noise=is_low_signal_text(clean_new_text),
        is_op=post.is_op,
    )


def classify_topic_signal(
    scanned: ScannedTopic,
    *,
    max_quote_chars: int = 80,
) -> TopicSignalResult:
    """Preprocess a scanned topic's posts and separate pure-noise updates from real signal."""
    preprocessed_op = (
        preprocess_post(scanned.op_post, max_quote_chars=max_quote_chars)
        if scanned.op_post is not None
        else None
    )
    preprocessed_new = [
        preprocess_post(post, max_quote_chars=max_quote_chars)
        for post in scanned.new_posts
    ]

    if scanned.status == "NEW" or scanned.op_edited:
        return TopicSignalResult(
            scanned=scanned,
            preprocessed_op=preprocessed_op,
            preprocessed_new_posts=preprocessed_new,
            is_low_signal=False,
        )

    if preprocessed_new and all(post.is_noise for post in preprocessed_new):
        sample_reactions = ", ".join(
            f"{p.author}: {p.clean_new_text or '(빈 반응)'}" for p in preprocessed_new[:3]
        )
        return TopicSignalResult(
            scanned=scanned,
            preprocessed_op=preprocessed_op,
            preprocessed_new_posts=preprocessed_new,
            is_low_signal=True,
            low_signal_reason=f"단순 반응만 있음 ({sample_reactions})",
        )

    return TopicSignalResult(
        scanned=scanned,
        preprocessed_op=preprocessed_op,
        preprocessed_new_posts=preprocessed_new,
        is_low_signal=False,
    )
