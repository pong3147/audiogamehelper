"""Screen-reader-friendly 4-tier semantic HTML and plain-text digest renderer."""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from src.preprocessor import TopicSignalResult
from src.summarizer import TopicSummaryOutput


@dataclass(slots=True)
class DigestTopicEntry:
    """A summarized high-signal topic ready for rendering."""

    forum_id: int
    forum_key: str
    forum_name: str
    signal: TopicSignalResult
    summary_output: TopicSummaryOutput
    matched_keywords: list[str] = field(default_factory=list)


@dataclass(slots=True)
class LowSignalEntry:
    """A low-signal reaction-only topic update."""

    forum_name: str
    signal: TopicSignalResult


@dataclass(slots=True)
class DigestBoardSection:
    """Topics grouped under a single forum board."""

    forum_id: int
    forum_name: str
    entries: list[DigestTopicEntry] = field(default_factory=list)


@dataclass(slots=True)
class RenderedDigest:
    """Final email subject, semantic HTML, plain text, and TTS-ready script."""

    subject: str
    html_body: str
    text_body: str
    audio_script_text: str


def build_topic_url(base_url: str, topic_id: int, topic_url: Optional[str] = None) -> str:
    """Build the URL to the start of a forum thread."""
    if topic_url:
        return topic_url
    return f"{base_url.rstrip('/')}/viewtopic.php?id={topic_id}"


def build_post_url(base_url: str, post_id: int, topic_url: Optional[str] = None) -> str:
    """Build a direct deep-link URL to a specific post ID."""
    if topic_url:
        return f"{base_url.rstrip('/')}/post/{post_id}/#p{post_id}"
    return f"{base_url.rstrip('/')}/viewtopic.php?pid={post_id}#p{post_id}"


def _format_status_badge(signal: TopicSignalResult) -> str:
    scanned = signal.scanned
    if scanned.status == "NEW":
        return "[신규]"
    new_count = len(scanned.new_posts)
    if scanned.op_edited and new_count > 0:
        return f"[갱신 +{new_count}개, 원글 수정]"
    if scanned.op_edited:
        return "[갱신, 원글 수정]"
    return f"[갱신 +{new_count}개]"


def _build_briefing_items(
    boards: list[DigestBoardSection],
    watchlist_hits: list[DigestTopicEntry],
    low_signal_items: list[LowSignalEntry],
) -> list[str]:
    """Generate 3-5 concise top-level briefing lines."""
    total_topics = sum(len(b.entries) for b in boards)
    new_count = sum(
        1 for b in boards for e in b.entries if e.signal.scanned.status == "NEW"
    )
    updated_count = total_topics - new_count

    items: list[str] = [
        f"오늘 주요 업데이트는 총 {total_topics}건(신규 {new_count}건, 갱신 {updated_count}건)이며, 단순 반응 {len(low_signal_items)}건이 분리되었습니다."
    ]
    if watchlist_hits:
        kw_names = ", ".join(
            sorted({kw for entry in watchlist_hits for kw in entry.matched_keywords})
        )
        items.append(
            f"관심 키워드 매칭은 {len(watchlist_hits)}건입니다 ({kw_names})."
        )

    for board in boards:
        for entry in board.entries:
            if len(items) >= 5:
                break
            badge = _format_status_badge(entry.signal)
            items.append(
                f"{board.forum_name} {badge} {entry.signal.scanned.summary.title}: "
                f"{entry.summary_output.delta_summary}"
            )
        if len(items) >= 5:
            break

    return items[:5]


def render_digest(
    *,
    base_url: str,
    boards: list[DigestBoardSection],
    low_signal_items: list[LowSignalEntry],
    generated_at: Optional[datetime] = None,
) -> RenderedDigest:
    """Render a 4-tier accessible HTML + plain-text email digest."""
    now_dt = generated_at or datetime.now().astimezone()
    date_label = now_dt.strftime("%Y-%m-%d")

    non_empty_boards = [b for b in boards if b.entries]
    watchlist_hits = [
        entry
        for board in non_empty_boards
        for entry in board.entries
        if entry.matched_keywords
    ]
    briefing_items = _build_briefing_items(
        non_empty_boards, watchlist_hits, low_signal_items
    )

    total_signal = sum(len(b.entries) for b in non_empty_boards)
    if watchlist_hits:
        subject = f"[AudioGames 다이제스트] {date_label} (주요 {total_signal}건, 관심 {len(watchlist_hits)}건)"
    else:
        subject = f"[AudioGames 다이제스트] {date_label} (주요 {total_signal}건)"

    section_num = 2

    # Build semantic HTML (strictly no <table>, no === / ---, no excessive emojis)
    h: list[str] = [
        "<!DOCTYPE html>",
        '<html lang="ko">',
        "<head>",
        '<meta charset="utf-8">',
        f"<title>{html.escape(subject)}</title>",
        "</head>",
        "<body>",
        f"<h1>AudioGames 포럼 접근성 다이제스트 ({html.escape(date_label)})</h1>",
        "<h2>1. 오늘의 핵심 브리핑</h2>",
        "<ul>",
    ]
    for item in briefing_items:
        h.append(f"<li>{html.escape(item)}</li>")
    h.append("</ul>")

    if watchlist_hits:
        h.append(f"<h2>{section_num}. 관심 키워드 매칭 알림</h2>")
        section_num += 1
        h.append("<ul>")
        for entry in watchlist_hits:
            scanned = entry.signal.scanned
            title = scanned.summary.title
            badge = _format_status_badge(entry.signal)
            kws = ", ".join(entry.matched_keywords)
            topic_url = build_topic_url(
                base_url, scanned.summary.topic_id, scanned.summary.topic_url
            )
            h.append("<li>")
            h.append(
                f"<strong>[{html.escape(kws)}]</strong> "
                f"{html.escape(badge)} {html.escape(title)} "
                f"({html.escape(entry.forum_name)}): "
                f"{html.escape(entry.summary_output.delta_summary)} "
                f'<a href="{html.escape(topic_url)}">스레드 처음부터</a>'
            )
            if scanned.status == "UPDATED" and scanned.first_new_post_id is not None:
                post_url = build_post_url(
                    base_url, scanned.first_new_post_id, scanned.summary.topic_url
                )
                h.append(
                    f' | <a href="{html.escape(post_url)}">'
                    f"새로 달린 첫 댓글(#p{scanned.first_new_post_id})로 바로 이동</a>"
                )
            h.append("</li>")
        h.append("</ul>")

    h.append(f"<h2>{section_num}. 게시판별 상세 내역</h2>")
    section_num += 1
    if non_empty_boards:
        for board in non_empty_boards:
            h.append(f"<h3>{html.escape(board.forum_name)}</h3>")
            for entry in board.entries:
                scanned = entry.signal.scanned
                topic_id = scanned.summary.topic_id
                title = scanned.summary.title
                badge = _format_status_badge(entry.signal)
                topic_url = build_topic_url(base_url, topic_id, scanned.summary.topic_url)

                h.append(f"<h4>{html.escape(badge)} {html.escape(title)}</h4>")
                h.append(f"<p>{html.escape(entry.summary_output.delta_summary)}</p>")
                h.append("<ul>")
                h.append(
                    f'<li><a href="{html.escape(topic_url)}">스레드 처음부터</a></li>'
                )
                if scanned.status == "UPDATED" and scanned.first_new_post_id is not None:
                    post_url = build_post_url(
                        base_url, scanned.first_new_post_id, scanned.summary.topic_url
                    )
                    h.append(
                        f'<li><a href="{html.escape(post_url)}">'
                        f"새로 달린 첫 댓글(#p{scanned.first_new_post_id})로 바로 이동</a></li>"
                    )
                h.append("</ul>")
    else:
        h.append("<p>오늘 새로 요약할 주요 스레드가 없습니다.</p>")

    h.append(f"<h2>{section_num}. 단순 반응 및 저중요도 갱신</h2>")
    if low_signal_items:
        h.append("<ul>")
        for low in low_signal_items:
            scanned = low.signal.scanned
            topic_url = build_topic_url(
                base_url, scanned.summary.topic_id, scanned.summary.topic_url
            )
            h.append(
                f"<li>{html.escape(low.forum_name)} | "
                f"{html.escape(scanned.summary.title)} "
                f"({html.escape(low.signal.low_signal_reason)}) "
                f'<a href="{html.escape(topic_url)}">스레드 바로가기</a></li>'
            )
        h.append("</ul>")
    else:
        h.append("<p>단순 반응만 달린 스레드가 없습니다.</p>")

    h.extend(["</body>", "</html>"])
    html_body = "\n".join(h)

    # Build clean plain-text body (no === or --- decorative lines)
    t: list[str] = [
        f"AudioGames 포럼 접근성 다이제스트 ({date_label})",
        "",
        "1. 오늘의 핵심 브리핑",
    ]
    for item in briefing_items:
        t.append(f"* {item}")

    text_section_num = 2
    if watchlist_hits:
        t.extend(["", f"{text_section_num}. 관심 키워드 매칭 알림"])
        text_section_num += 1
        for entry in watchlist_hits:
            scanned = entry.signal.scanned
            badge = _format_status_badge(entry.signal)
            kws = ", ".join(entry.matched_keywords)
            topic_url = build_topic_url(
                base_url, scanned.summary.topic_id, scanned.summary.topic_url
            )
            line = (
                f"* [{kws}] {badge} {scanned.summary.title} ({entry.forum_name}): "
                f"{entry.summary_output.delta_summary} | 스레드 처음부터: {topic_url}"
            )
            if scanned.status == "UPDATED" and scanned.first_new_post_id is not None:
                post_url = build_post_url(
                    base_url, scanned.first_new_post_id, scanned.summary.topic_url
                )
                line += (
                    f" | 새로 달린 첫 댓글(#p{scanned.first_new_post_id})로 바로 이동: {post_url}"
                )
            t.append(line)

    t.extend(["", f"{text_section_num}. 게시판별 상세 내역"])
    text_section_num += 1
    if non_empty_boards:
        for board in non_empty_boards:
            t.extend(["", f"[{board.forum_name}]"])
            for entry in board.entries:
                scanned = entry.signal.scanned
                badge = _format_status_badge(entry.signal)
                topic_url = build_topic_url(
                    base_url, scanned.summary.topic_id, scanned.summary.topic_url
                )
                t.append(f"{badge} {scanned.summary.title}")
                t.append(entry.summary_output.delta_summary)
                t.append(f"* 스레드 처음부터: {topic_url}")
                if scanned.status == "UPDATED" and scanned.first_new_post_id is not None:
                    post_url = build_post_url(
                        base_url, scanned.first_new_post_id, scanned.summary.topic_url
                    )
                    t.append(
                        f"* 새로 달린 첫 댓글(#p{scanned.first_new_post_id})로 바로 이동: {post_url}"
                    )
    else:
        t.append("오늘 새로 요약할 주요 스레드가 없습니다.")

    t.extend(["", f"{text_section_num}. 단순 반응 및 저중요도 갱신"])
    if low_signal_items:
        for low in low_signal_items:
            scanned = low.signal.scanned
            topic_url = build_topic_url(
                base_url, scanned.summary.topic_id, scanned.summary.topic_url
            )
            t.append(
                f"* {low.forum_name} | {scanned.summary.title} "
                f"({low.signal.low_signal_reason}) | 바로가기: {topic_url}"
            )
    else:
        t.append("단순 반응만 달린 스레드가 없습니다.")

    text_body = "\n".join(t)

    # Audio-friendly script (clean spoken summary without URLs) for future MP3 TTS attachment
    audio_lines: list[str] = [f"{date_label} AudioGames 포럼 브리핑입니다."]
    audio_lines.extend(briefing_items)
    for board in non_empty_boards:
        audio_lines.append(f"{board.forum_name} 게시판 소식입니다.")
        for entry in board.entries:
            badge = _format_status_badge(entry.signal)
            audio_lines.append(
                f"{badge} {entry.signal.scanned.summary.title}. {entry.summary_output.delta_summary}"
            )
    audio_script_text = "\n".join(audio_lines)

    return RenderedDigest(
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        audio_script_text=audio_script_text,
    )
