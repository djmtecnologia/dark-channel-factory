"""Persistência de histórico e prevenção de repetição temática."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from topic_intelligence.clustering import semantic_similarity


class TopicHistoryStore:
    """Armazena oportunidades pesquisadas e temas produzidos em SQLite."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS topic_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    editorial_angle TEXT NOT NULL,
                    researched_at TEXT NOT NULL,
                    selected_at TEXT,
                    produced_at TEXT,
                    youtube_score REAL NOT NULL,
                    trends_score REAL,
                    final_score REAL NOT NULL,
                    reference_videos_json TEXT NOT NULL,
                    trends_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    editorial_result TEXT
                )
                """
            )
            cols = conn.execute("PRAGMA table_info(topic_history)").fetchall()
            trends_col = next((c for c in cols if c[1] == "trends_score"), None)
            if trends_col is not None and trends_col[3] == 1:
                conn.execute(
                    """
                    CREATE TABLE topic_history_new (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        channel_id TEXT NOT NULL,
                        topic TEXT NOT NULL,
                        editorial_angle TEXT NOT NULL,
                        researched_at TEXT NOT NULL,
                        selected_at TEXT,
                        produced_at TEXT,
                        youtube_score REAL NOT NULL,
                        trends_score REAL,
                        final_score REAL NOT NULL,
                        reference_videos_json TEXT NOT NULL,
                        trends_json TEXT NOT NULL,
                        status TEXT NOT NULL,
                        editorial_result TEXT
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO topic_history_new (
                        id, channel_id, topic, editorial_angle, researched_at,
                        selected_at, produced_at, youtube_score, trends_score,
                        final_score, reference_videos_json, trends_json,
                        status, editorial_result
                    )
                    SELECT
                        id, channel_id, topic, editorial_angle, researched_at,
                        selected_at, produced_at, youtube_score, trends_score,
                        final_score, reference_videos_json, trends_json,
                        status, editorial_result
                    FROM topic_history
                    """
                )
                conn.execute("DROP TABLE topic_history")
                conn.execute("ALTER TABLE topic_history_new RENAME TO topic_history")

    def record_topic(
        self,
        channel_id: str,
        topic: str,
        editorial_angle: str,
        youtube_score: float,
        trends_score: Optional[float],
        final_score: float,
        reference_videos: List[Dict[str, Any]],
        trends_data: Dict[str, Any],
        status: str = "selected",
        selected: bool = True,
        produced: bool = False,
        editorial_result: Optional[str] = None,
    ) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO topic_history (
                    channel_id, topic, editorial_angle, researched_at,
                    selected_at, produced_at, youtube_score, trends_score,
                    final_score, reference_videos_json, trends_json,
                    status, editorial_result
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    channel_id,
                    topic,
                    editorial_angle,
                    now,
                    now if selected else None,
                    now if produced else None,
                    youtube_score,
                    trends_score,
                    final_score,
                    json.dumps(reference_videos, ensure_ascii=False),
                    json.dumps(trends_data, ensure_ascii=False),
                    status,
                    editorial_result,
                ),
            )
            return int(cur.lastrowid)

    def get_channel_history(self, channel_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT * FROM topic_history
                WHERE channel_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (channel_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def is_duplicate_topic(
        self,
        channel_id: str,
        candidate_topic: str,
        candidate_angle: str = "",
        extra_produced_topics: Optional[List[str]] = None,
        similarity_threshold: float = 0.35,
        allow_revisit_on_new_trend: bool = False,
        current_final_score: float = 0.0,
    ) -> bool:
        """
        Verifica duplicidade lexical considerando canal, tema e ângulo editorial.
        Uma nova tendência só libera o tema se houver mudança relevante de ângulo.
        """
        history_rows = self.get_channel_history(channel_id)
        existing: List[tuple[str, str]] = [
            (r["topic"], r.get("editorial_angle", "")) for r in history_rows
        ]
        if extra_produced_topics:
            existing.extend((t, "") for t in extra_produced_topics)

        for prev_topic, prev_angle in existing:
            sim = semantic_similarity(candidate_topic, prev_topic)
            if sim >= similarity_threshold:
                if allow_revisit_on_new_trend and current_final_score >= 88.0:
                    if candidate_angle and prev_angle:
                        angle_sim = semantic_similarity(candidate_angle, prev_angle)
                        if angle_sim < 0.5:
                            return False
                return True
        return False
