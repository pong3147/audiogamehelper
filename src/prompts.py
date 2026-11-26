"""Board-specific prompt templates and rolling-context Diff prompt builder."""

from __future__ import annotations

from src.preprocessor import TopicSignalResult

SYSTEM_INSTRUCTION = (
    "당신은 시각장애인 사용자가 스크린 리더(NVDA, 센스리더, VoiceOver)로 읽을 "
    "AudioGames.net 포럼 이메일 다이제스트를 작성하는 어시스턴트입니다. "
    "과도한 이모지, ASCII 장식 기호(===, ---), 마크다운 표를 쓰지 말고, "
    "명확하고 간결한 한국어 문장으로 핵심만 전달하세요. "
    "댓글 속 '[인용: @작성자 ...]' 표기는 이전 발언을 참조한 것이므로, "
    "인용된 내용을 새로 발생한 사실이나 신규 의견으로 착각하지 마세요."
)

BOARD_GUIDELINES: dict[str, str] = {
    "new_releases": (
        "[New Releases Room 추출 포인트]\n"
        "- 신규 스레드: 게임명, 장르, 지원 OS, 유/무료 여부, 다운로드 또는 스토어 링크를 빠짐없이 추출하세요.\n"
        "- 기존 글 갱신: 새 버전 번호, 주요 변경점(패치노트), 원글(OP) 링크·정보 수정 여부와 플레이어 초기 반응을 정리하세요."
    ),
    "playtesting": (
        "[Playtesting 추출 포인트]\n"
        "- 테스트 대상 게임/빌드, 참여 방법(신청 링크·초대 방식) 및 테스트 마감 기한을 정리하세요.\n"
        "- 테스터가 보고한 주요 버그와 개발자의 확인·수정 여부를 구분해 요약하세요."
    ),
    "developers": (
        "[Developers Room 추출 포인트]\n"
        "- 사용된 언어, 엔진, 도구(Python, NVGT, Unity, TTS/스크린 리더 API 등)를 명시하세요.\n"
        "- 질문이나 논의의 핵심과 새로 제시된 해결책, 라이브러리, 접근성 구현 팁을 정리하세요."
    ),
    "general": (
        "[General Game Discussion 추출 포인트]\n"
        "- 논의의 핵심 화두와 주요 의견 흐름(찬반·공감 지점)을 정리하세요.\n"
        "- 대화 중 추천된 게임이나 외부 자료·링크가 있다면 함께 추출하세요."
    ),
}

DEFAULT_BOARD_GUIDELINE = (
    "[일반 게시판 추출 포인트]\n"
    "- 스레드의 핵심 주제와 새로 추가된 주요 정보, 링크, 결론을 간결히 정리하세요."
)


def get_board_guideline(forum_key: str) -> str:
    """Return board-specific extraction instructions for a forum key."""
    return BOARD_GUIDELINES.get(forum_key, DEFAULT_BOARD_GUIDELINE)


def build_topic_prompt(forum_key: str, signal: TopicSignalResult) -> str:
    """Build a rolling-context Diff prompt for a NEW or UPDATED topic."""
    scanned = signal.scanned
    summary = scanned.summary
    guideline = get_board_guideline(forum_key)

    parts: list[str] = [
        f"스레드 제목: {summary.title}",
        f"상태: {scanned.status}" + (" (원글 OP 수정됨)" if scanned.op_edited else ""),
        guideline,
    ]

    if scanned.status == "NEW":
        parts.append(
            "[작업 지시]\n"
            "1) delta_summary: 메일에 실을 한국어 핵심 요약 (2~4문장, 위 게시판 추출 포인트 반영).\n"
            "2) updated_running_context: 다음 갱신 시 맥락으로 쓸 원글·초기 논의 핵심 2~3문장."
        )
        if signal.preprocessed_op is not None:
            parts.append(
                f"[원글 (작성자: {signal.preprocessed_op.author}, {signal.preprocessed_op.posted_at_raw})]\n"
                f"{signal.preprocessed_op.formatted_for_llm}"
            )
        replies = [p for p in signal.preprocessed_new_posts if not p.is_op]
        if replies:
            reply_lines = [
                f"- {p.author} ({p.posted_at_raw}): {p.formatted_for_llm}"
                for p in replies
            ]
            parts.append("[초기 댓글]\n" + "\n".join(reply_lines))
    else:
        prev_ctx = scanned.previous_running_context.strip() or "(이전 맥락 없음)"
        parts.append(
            "[작업 지시]\n"
            "이전 맥락을 반복 설명하지 말고, 새로 추가된 변화(Diff) 중심으로만 요약하세요.\n"
            "1) delta_summary: 메일에 실을 이번 갱신 변화 요약 (한국어 2~4문장).\n"
            "2) updated_running_context: 기존 맥락과 이번 변화를 통합해 DB에 덮어쓸 최신 2~3문장 맥락."
        )
        parts.append(f"[기존 3줄 맥락]\n{prev_ctx}")

        if scanned.op_edited and signal.preprocessed_op is not None:
            parts.append(
                f"[원글(OP) 수정 내용 (최종 수정: {scanned.op_post.last_edited if scanned.op_post else '알 수 없음'})]\n"
                f"{signal.preprocessed_op.formatted_for_llm}"
            )

        if signal.preprocessed_new_posts:
            new_lines = [
                f"- {p.author} ({p.posted_at_raw}): {p.formatted_for_llm}"
                for p in signal.preprocessed_new_posts
            ]
            parts.append("[새로 달린 댓글들]\n" + "\n".join(new_lines))
        else:
            parts.append("[새로 달린 댓글들]\n(새 댓글 없음 - 원글 수정만 감지됨)")

    return "\n\n".join(parts)
