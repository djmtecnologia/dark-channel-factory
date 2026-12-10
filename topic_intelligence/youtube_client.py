"""Cliente oficial da YouTube Data API v3 para o Topic Intelligence Engine."""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from shared.logger import get_logger
from topic_intelligence.models import (
    ChannelEditorialProfile,
    SourceStatus,
    YouTubeVideoRecord,
)

logger = get_logger(__name__)
YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"


def _parse_iso8601_duration(duration_str: str) -> Optional[int]:
    """Converte duração ISO 8601 (ex: PT12M30S) em segundos."""
    if not duration_str:
        return None
    match = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duration_str)
    if not match:
        return None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    seconds = int(match.group(3) or 0)
    return hours * 3600 + minutes * 60 + seconds


class YouTubeResearchClient:
    """Pesquisa vídeos reais via YouTube Data API v3 sem scraping proibido."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        http_get: Optional[Callable[..., Any]] = None,
        timeout: int = 15,
    ) -> None:
        self._api_key = api_key if api_key is not None else os.getenv("YOUTUBE_API_KEY", "").strip()
        self._http_get = http_get or requests.get
        self._timeout = timeout

    def check_availability(self) -> SourceStatus:
        if not self._api_key or self._api_key.startswith("your_"):
            return SourceStatus(
                source_name="youtube_data_api",
                available=False,
                reason="Credencial YOUTUBE_API_KEY ausente ou não configurada.",
                required_credentials=["YOUTUBE_API_KEY"],
            )
        return SourceStatus(source_name="youtube_data_api", available=True, reason="ok")

    def search_niche_videos(
        self,
        profile: ChannelEditorialProfile,
        max_results_per_keyword: int = 10,
        published_days_back: int = 30,
    ) -> Tuple[List[YouTubeVideoRecord], SourceStatus]:
        """Pesquisa vídeos recentes e relevantes para o nicho e subnichos do canal."""
        status = self.check_availability()
        if not status.available:
            return [], status

        published_after = (
            datetime.now(timezone.utc) - timedelta(days=published_days_back)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")

        lang_code = profile.language.split("-")[0] if profile.language else "pt"
        region_code = profile.country or "BR"
        collected_at = datetime.now(timezone.utc)

        video_ids: List[str] = []
        seen_ids: set[str] = set()
        keyword_by_vid: Dict[str, str] = {}

        for kw in profile.search_keywords[:4]:
            try:
                resp = self._http_get(
                    f"{YOUTUBE_API_BASE}/search",
                    params={
                        "part": "snippet",
                        "q": kw,
                        "type": "video",
                        "order": "viewCount",
                        "publishedAfter": published_after,
                        "relevanceLanguage": lang_code,
                        "regionCode": region_code,
                        "maxResults": min(max_results_per_keyword, 25),
                        "key": self._api_key,
                    },
                    timeout=self._timeout,
                )
                resp.raise_for_status()
                items = resp.json().get("items", [])
                for item in items:
                    vid = item.get("id", {}).get("videoId")
                    if vid and vid not in seen_ids:
                        seen_ids.add(vid)
                        video_ids.append(vid)
                        keyword_by_vid[vid] = kw
            except Exception as exc:
                logger.warning(f"YouTube search failed for keyword '{kw}': {type(exc).__name__}")
                return [], SourceStatus(
                    source_name="youtube_data_api",
                    available=False,
                    reason=f"Erro ao consultar YouTube Data API: {type(exc).__name__}",
                    required_credentials=["YOUTUBE_API_KEY"],
                )

        if not video_ids:
            return [], SourceStatus(
                source_name="youtube_data_api",
                available=True,
                reason="ok (0 vídeos retornados)",
                last_valid_collection=collected_at.isoformat(),
            )

        records: List[YouTubeVideoRecord] = []
        for i in range(0, len(video_ids), 50):
            batch = video_ids[i : i + 50]
            try:
                resp = self._http_get(
                    f"{YOUTUBE_API_BASE}/videos",
                    params={
                        "part": "snippet,statistics,contentDetails",
                        "id": ",".join(batch),
                        "key": self._api_key,
                    },
                    timeout=self._timeout,
                )
                resp.raise_for_status()
                for item in resp.json().get("items", []):
                    vid = item.get("id", "")
                    snippet = item.get("snippet", {})
                    stats = item.get("statistics", {})
                    details = item.get("contentDetails", {})
                    pub_raw = snippet.get("publishedAt", "")
                    pub_dt = (
                        datetime.fromisoformat(pub_raw.replace("Z", "+00:00"))
                        if pub_raw
                        else collected_at
                    )
                    views = int(stats.get("viewCount", 0))
                    likes = int(stats["likeCount"]) if "likeCount" in stats else None
                    comments = int(stats["commentCount"]) if "commentCount" in stats else None
                    records.append(
                        YouTubeVideoRecord(
                            video_id=vid,
                            channel_id=snippet.get("channelId", ""),
                            channel_title=snippet.get("channelTitle", ""),
                            title=snippet.get("title", ""),
                            published_at=pub_dt,
                            views=views,
                            likes=likes,
                            comments=comments,
                            duration_seconds=_parse_iso8601_duration(details.get("duration", "")),
                            identified_niche=profile.primary_niche,
                            main_topic=keyword_by_vid.get(vid, profile.primary_niche),
                            collected_at=collected_at,
                        )
                    )
            except Exception as exc:
                logger.warning(f"YouTube videos.list failed: {type(exc).__name__}")
                return [], SourceStatus(
                    source_name="youtube_data_api",
                    available=False,
                    reason=f"Erro ao obter detalhes de vídeos: {type(exc).__name__}",
                    required_credentials=["YOUTUBE_API_KEY"],
                )

        # Coleta baseline real do canal via channels.list (exige >= 2 vídeos no canal)
        channel_ids = list({r.channel_id for r in records if r.channel_id})
        if channel_ids:
            channel_avgs: Dict[str, float] = {}
            for i in range(0, len(channel_ids), 50):
                ch_batch = channel_ids[i : i + 50]
                try:
                    ch_resp = self._http_get(
                        f"{YOUTUBE_API_BASE}/channels",
                        params={
                            "part": "statistics",
                            "id": ",".join(ch_batch),
                            "key": self._api_key,
                        },
                        timeout=self._timeout,
                    )
                    ch_resp.raise_for_status()
                    for ch_item in ch_resp.json().get("items", []):
                        cid = ch_item.get("id", "")
                        ch_stats = ch_item.get("statistics", {})
                        v_count = int(ch_stats.get("videoCount", 0))
                        t_views = int(ch_stats.get("viewCount", 0))
                        if cid and v_count >= 2 and t_views > 0:
                            channel_avgs[cid] = t_views / float(v_count)
                except Exception as exc:
                    logger.debug(f"Channel baseline lookup skipped: {type(exc).__name__}")
            for r in records:
                if r.channel_id in channel_avgs:
                    r.channel_avg_views = channel_avgs[r.channel_id]

        return records, SourceStatus(
            source_name="youtube_data_api",
            available=True,
            reason="ok",
            last_valid_collection=collected_at.isoformat(),
        )
