"""Cache persistente SQLite para resultados do Google Trends."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class CachedTrendsEntry:
    term: str
    country: str
    timeframe: str
    category: int
    search_type: str
    provider_version: str
    raw_series: List[Dict[str, Any]]
    geo_relevance: Optional[float]
    related_queries: List[str]
    rising_queries: List[str]
    collected_at: datetime
    source: str
    status: str
    cache_state: str  # "valid" | "expired" | "failure"


class TrendsCacheStore:
    """
    Armazena séries do Google Trends em SQLite com TTL configurável.
    Diferencia cache válido, expirado e falha; nunca armazena falhas como resultado válido.
    """

    def __init__(
        self,
        db_path: str | Path = "data/trends_cache.sqlite",
        ttl_seconds: int = 21600,  # 6 horas padrão
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.ttl_seconds = max(1, int(ttl_seconds))
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trends_cache (
                    term TEXT NOT NULL,
                    country TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    category INTEGER NOT NULL,
                    search_type TEXT NOT NULL,
                    provider_version TEXT NOT NULL,
                    raw_series_json TEXT NOT NULL,
                    geo_relevance REAL,
                    related_queries_json TEXT NOT NULL,
                    rising_queries_json TEXT NOT NULL,
                    collected_at TEXT NOT NULL,
                    source TEXT NOT NULL,
                    status TEXT NOT NULL,
                    PRIMARY KEY (term, country, timeframe, category, search_type, provider_version)
                )
                """
            )

    @staticmethod
    def _normalize_key(
        term: str,
        country: str,
        timeframe: str,
        category: int,
        search_type: str,
        provider_version: str,
    ) -> tuple[str, str, str, int, str, str]:
        return (
            term.strip().lower(),
            (country or "BR").strip().upper(),
            timeframe.strip(),
            int(category),
            (search_type or "web").strip().lower(),
            provider_version.strip(),
        )

    def get(
        self,
        term: str,
        country: str,
        timeframe: str = "today 12-m",
        category: int = 0,
        search_type: str = "web",
        provider_version: str = "pytrends:4.9.2",
        now: Optional[datetime] = None,
    ) -> Optional[CachedTrendsEntry]:
        key = self._normalize_key(term, country, timeframe, category, search_type, provider_version)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT raw_series_json, geo_relevance, related_queries_json, rising_queries_json,
                       collected_at, source, status
                FROM trends_cache
                WHERE term = ? AND country = ? AND timeframe = ?
                  AND category = ? AND search_type = ? AND provider_version = ?
                """,
                key,
            ).fetchone()

        if row is None:
            return None

        raw_series = json.loads(row[0])
        geo_rel = row[1]
        related = json.loads(row[2])
        rising = json.loads(row[3])
        collected_at = datetime.fromisoformat(row[4])
        if collected_at.tzinfo is None:
            collected_at = collected_at.replace(tzinfo=timezone.utc)
        source = row[5]
        status = row[6]

        if status != "AVAILABLE" or not raw_series:
            state = "failure"
        else:
            now_dt = now or datetime.now(timezone.utc)
            if now_dt - collected_at > timedelta(seconds=self.ttl_seconds):
                state = "expired"
            else:
                state = "valid"

        return CachedTrendsEntry(
            term=key[0],
            country=key[1],
            timeframe=key[2],
            category=key[3],
            search_type=key[4],
            provider_version=key[5],
            raw_series=raw_series,
            geo_relevance=geo_rel,
            related_queries=related,
            rising_queries=rising,
            collected_at=collected_at,
            source=source,
            status=status,
            cache_state=state,
        )

    def put_valid(
        self,
        term: str,
        country: str,
        raw_series: List[Dict[str, Any]],
        source: str,
        provider_version: str,
        timeframe: str = "today 12-m",
        category: int = 0,
        search_type: str = "web",
        geo_relevance: Optional[float] = None,
        related_queries: Optional[List[str]] = None,
        rising_queries: Optional[List[str]] = None,
        collected_at: Optional[datetime] = None,
    ) -> None:
        """Persiste apenas resultados válidos com série temporal não vazia."""
        if not raw_series:
            return
        key = self._normalize_key(term, country, timeframe, category, search_type, provider_version)
        ts = (collected_at or datetime.now(timezone.utc)).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO trends_cache (
                    term, country, timeframe, category, search_type, provider_version,
                    raw_series_json, geo_relevance, related_queries_json, rising_queries_json,
                    collected_at, source, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'AVAILABLE')
                ON CONFLICT(term, country, timeframe, category, search_type, provider_version)
                DO UPDATE SET
                    raw_series_json = excluded.raw_series_json,
                    geo_relevance = excluded.geo_relevance,
                    related_queries_json = excluded.related_queries_json,
                    rising_queries_json = excluded.rising_queries_json,
                    collected_at = excluded.collected_at,
                    source = excluded.source,
                    status = 'AVAILABLE'
                """,
                (
                    *key,
                    json.dumps(raw_series),
                    geo_relevance,
                    json.dumps(related_queries or []),
                    json.dumps(rising_queries or []),
                    ts,
                    source,
                ),
            )
