"""SQLite state persistence for the Audiogames accessibility digest."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class TopicState:
    """Stored state for a single forum topic."""

    topic_id: int
    forum_id: int
    title: str
    reply_count: int
    last_post_id: Optional[int]
    last_post_at: Optional[str]
    last_poster: Optional[str]
    last_seen_post_id: int
    op_post_id: Optional[int]
    op_last_edited: Optional[str]
    op_content_hash: Optional[str]
    running_context: str
    updated_at: str


@dataclass(slots=True)
class ForumState:
    """Stored scan state for a forum board."""

    forum_id: int
    last_checked_at: Optional[str]
    seeded: bool


class StateDB:
    """SQLite wrapper managing topic watermarks, OP hashes, and forum checkpoints."""

    def __init__(self, db_path: str | Path = "data/state.db") -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def __enter__(self) -> StateDB:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self.conn.close()

    def _init_schema(self) -> None:
        with self.conn:
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS forum_state (
                    forum_id INTEGER PRIMARY KEY,
                    last_checked_at TEXT,
                    seeded INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS topics (
                    topic_id INTEGER PRIMARY KEY,
                    forum_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    reply_count INTEGER NOT NULL DEFAULT 0,
                    last_post_id INTEGER,
                    last_post_at TEXT,
                    last_poster TEXT,
                    last_seen_post_id INTEGER NOT NULL DEFAULT 0,
                    op_post_id INTEGER,
                    op_last_edited TEXT,
                    op_content_hash TEXT,
                    running_context TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                )
                """
            )
            self.conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_topics_forum_id ON topics (forum_id)"
            )

    def get_forum_state(self, forum_id: int) -> ForumState:
        """Return the stored state for a forum, or an unseeded default."""
        row = self.conn.execute(
            "SELECT forum_id, last_checked_at, seeded FROM forum_state WHERE forum_id = ?",
            (forum_id,),
        ).fetchone()
        if row is None:
            return ForumState(forum_id=forum_id, last_checked_at=None, seeded=False)
        return ForumState(
            forum_id=int(row["forum_id"]),
            last_checked_at=row["last_checked_at"],
            seeded=bool(row["seeded"]),
        )

    def update_forum_state(
        self,
        forum_id: int,
        last_checked_at: str,
        seeded: bool = True,
    ) -> None:
        """Insert or update the scan checkpoint for a forum."""
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO forum_state (forum_id, last_checked_at, seeded)
                VALUES (?, ?, ?)
                ON CONFLICT(forum_id) DO UPDATE SET
                    last_checked_at = excluded.last_checked_at,
                    seeded = excluded.seeded
                """,
                (forum_id, last_checked_at, int(seeded)),
            )

    def is_any_forum_seeded(self) -> bool:
        """Return True if at least one forum has completed initial seeding."""
        row = self.conn.execute(
            "SELECT 1 FROM forum_state WHERE seeded = 1 LIMIT 1"
        ).fetchone()
        return row is not None

    def get_topic(self, topic_id: int) -> Optional[TopicState]:
        """Fetch stored state for a topic by ID, or None if unseen."""
        row = self.conn.execute(
            """
            SELECT topic_id, forum_id, title, reply_count, last_post_id,
                   last_post_at, last_poster, last_seen_post_id,
                   op_post_id, op_last_edited, op_content_hash,
                   running_context, updated_at
            FROM topics
            WHERE topic_id = ?
            """,
            (topic_id,),
        ).fetchone()
        if row is None:
            return None
        return TopicState(
            topic_id=int(row["topic_id"]),
            forum_id=int(row["forum_id"]),
            title=str(row["title"]),
            reply_count=int(row["reply_count"]),
            last_post_id=int(row["last_post_id"]) if row["last_post_id"] is not None else None,
            last_post_at=row["last_post_at"],
            last_poster=row["last_poster"],
            last_seen_post_id=int(row["last_seen_post_id"]),
            op_post_id=int(row["op_post_id"]) if row["op_post_id"] is not None else None,
            op_last_edited=row["op_last_edited"],
            op_content_hash=row["op_content_hash"],
            running_context=str(row["running_context"]),
            updated_at=str(row["updated_at"]),
        )

    def upsert_topic(
        self,
        *,
        topic_id: int,
        forum_id: int,
        title: str,
        reply_count: int,
        last_post_id: Optional[int],
        last_post_at: Optional[str],
        last_poster: Optional[str],
        last_seen_post_id: int,
        op_post_id: Optional[int] = None,
        op_last_edited: Optional[str] = None,
        op_content_hash: Optional[str] = None,
        running_context: Optional[str] = None,
    ) -> None:
        """Insert or update topic state while preserving existing OP/context fields when omitted."""
        existing = self.get_topic(topic_id)
        resolved_op_id = op_post_id if op_post_id is not None else (existing.op_post_id if existing else None)
        resolved_op_edited = (
            op_last_edited if op_last_edited is not None else (existing.op_last_edited if existing else None)
        )
        resolved_op_hash = (
            op_content_hash if op_content_hash is not None else (existing.op_content_hash if existing else None)
        )
        resolved_context = (
            running_context if running_context is not None else (existing.running_context if existing else "")
        )
        now_iso = utc_now_iso()

        with self.conn:
            self.conn.execute(
                """
                INSERT INTO topics (
                    topic_id, forum_id, title, reply_count, last_post_id,
                    last_post_at, last_poster, last_seen_post_id,
                    op_post_id, op_last_edited, op_content_hash,
                    running_context, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(topic_id) DO UPDATE SET
                    forum_id = excluded.forum_id,
                    title = excluded.title,
                    reply_count = excluded.reply_count,
                    last_post_id = excluded.last_post_id,
                    last_post_at = excluded.last_post_at,
                    last_poster = excluded.last_poster,
                    last_seen_post_id = excluded.last_seen_post_id,
                    op_post_id = excluded.op_post_id,
                    op_last_edited = excluded.op_last_edited,
                    op_content_hash = excluded.op_content_hash,
                    running_context = excluded.running_context,
                    updated_at = excluded.updated_at
                """,
                (
                    topic_id,
                    forum_id,
                    title,
                    reply_count,
                    last_post_id,
                    last_post_at,
                    last_poster,
                    last_seen_post_id,
                    resolved_op_id,
                    resolved_op_edited,
                    resolved_op_hash,
                    resolved_context,
                    now_iso,
                ),
            )

    def update_running_context(self, topic_id: int, running_context: str) -> None:
        """Update only the rolling summary context for an existing topic."""
        with self.conn:
            self.conn.execute(
                "UPDATE topics SET running_context = ?, updated_at = ? WHERE topic_id = ?",
                (running_context, utc_now_iso(), topic_id),
            )
