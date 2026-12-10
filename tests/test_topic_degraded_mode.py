from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Tuple

from topic_intelligence.engine import TopicIntelligenceEngine
from topic_intelligence.history_store import TopicHistoryStore
from topic_intelligence.models import (
    ChannelEditorialProfile,
    GoogleTrendsEvidence,
    SourceStatus,
    TrendTrajectory,
    YouTubeVideoRecord,
)
from topic_intelligence.trends_cache import TrendsCacheStore
from topic_intelligence.trends_client import GoogleTrendsClient
from topic_intelligence.trends_provider import (
    GoogleTrendsProvider,
    TrendsProviderError,
    TrendsProviderStatus,
)
from topic_intelligence.trends_rate_limiter import TrendsRateLimiter


def _make_profile() -> ChannelEditorialProfile:
    return ChannelEditorialProfile(
        channel_id="test_br",
        channel_name="Test BR",
        primary_niche="AI",
        language="pt-BR",
        country="BR",
    )


def _make_video(vid: str, title: str, views: int = 50000) -> YouTubeVideoRecord:
    return YouTubeVideoRecord(
        video_id=vid,
        title=title,
        channel_id="ch1",
        channel_title="Canal 1",
        published_at=datetime.now(timezone.utc) - timedelta(days=2),
        views=views,
        likes=2000,
        comments=150,
    )


class _StubYouTube:
    def __init__(self, videos: List[YouTubeVideoRecord], available: bool = True):
        self._videos = videos
        self._available = available

    def search_niche_videos(self, profile):
        if not self._available:
            return [], SourceStatus("youtube", False, "UNAVAILABLE", "YouTube down")
        return self._videos, SourceStatus("youtube", True, "AVAILABLE", "OK")


class _StubTrendsAvailable:
    def check_availability(self):
        return SourceStatus("google_trends", True, "AVAILABLE", "OK")

    def fetch_topic_trends(self, query, profile):
        ev = GoogleTrendsEvidence(
            query=query,
            country=profile.country,
            language=profile.language,
            interest_7d=80.0,
            interest_30d=40.0,
            interest_90d=25.0,
            interest_12m=20.0,
            growth_pct=100.0,
            trajectory=TrendTrajectory.EMERGING,
        )
        return ev, SourceStatus("google_trends", True, "AVAILABLE", "OK")


class _StubTrends429:
    def check_availability(self):
        return SourceStatus("google_trends", False, "HTTP 429", status_code="RATE_LIMITED")

    def fetch_topic_trends(self, query, profile):
        return None, SourceStatus("google_trends", False, "HTTP 429", status_code="RATE_LIMITED")


def test_1_full_mode_when_both_available(tmp_path: Path):
    eng = TopicIntelligenceEngine(
        youtube_client=_StubYouTube([_make_video("v1", "Agentes Autonomos de IA")]),
        trends_client=_StubTrendsAvailable(),
        history_store=TopicHistoryStore(tmp_path / "hist.db"),
    )
    rep = eng.select_best_topic(_make_profile(), allow_degraded_mode=False)
    assert rep.selection_mode == "FULL"
    assert rep.is_provisional is False
    assert rep.chosen_topic is not None
    assert rep.google_trends_score is not None
    assert rep.sources_used == ["youtube", "google_trends"]


def test_2_degraded_mode_on_429_when_enabled(tmp_path: Path):
    eng = TopicIntelligenceEngine(
        youtube_client=_StubYouTube([_make_video("v1", "Agentes Autonomos de IA")]),
        trends_client=_StubTrends429(),
        history_store=TopicHistoryStore(tmp_path / "hist.db"),
    )
    rep = eng.select_best_topic(_make_profile(), allow_degraded_mode=True)
    assert rep.selection_mode == "DEGRADED"
    assert rep.selection_label == "PROVISIONAL_YOUTUBE_ONLY"
    assert rep.is_provisional is True
    assert rep.google_trends_status == "RATE_LIMITED"
    assert rep.chosen_topic is not None


def test_3_strict_block_on_429_when_degraded_disabled(tmp_path: Path):
    eng = TopicIntelligenceEngine(
        youtube_client=_StubYouTube([_make_video("v1", "Agentes Autonomos de IA")]),
        trends_client=_StubTrends429(),
        history_store=TopicHistoryStore(tmp_path / "hist.db"),
    )
    rep = eng.select_best_topic(_make_profile(), allow_degraded_mode=False)
    assert rep.selection_mode == "BLOCKED"
    assert rep.chosen_topic is None
    assert rep.google_trends_status == "RATE_LIMITED"


def test_4_valid_cache_avoids_external_call(tmp_path: Path):
    calls = {"n": 0}

    class _CountingProvider(GoogleTrendsProvider):
        def check_availability(self):
            return SourceStatus("google_trends", True, "OK", status_code="AVAILABLE")

        def get_provider_status(self):
            return {"status": "AVAILABLE"}

        def fetch_interest_by_region(self, query, geo, timeframe="today 12-m", hl="en-US"):
            return None

        def fetch_related_queries(self, query, geo, timeframe="today 12-m", hl="en-US"):
            return [], []

        def fetch_interest_over_time(self, *args, **kwargs):
            calls["n"] += 1
            return {"IA Generativa": [{"date": "2026-12-01T00:00:00+00:00", "value": 55.0}]}

    cache = TrendsCacheStore(tmp_path / "cache.db")
    limiter = TrendsRateLimiter(min_interval_seconds=0.0)
    client = GoogleTrendsClient(provider=_CountingProvider(), cache_store=cache, rate_limiter=limiter)
    prof = _make_profile()
    ev1, st1 = client.fetch_topic_trends("IA Generativa", prof)
    ev2, st2 = client.fetch_topic_trends("IA Generativa", prof)
    assert st1.available and st2.available
    assert ev1 is not None and ev2 is not None
    assert calls["n"] == 1


def test_5_active_cooldown_blocks_external_call(tmp_path: Path):
    calls = {"n": 0}

    class _Provider429(GoogleTrendsProvider):
        def check_availability(self):
            return SourceStatus("google_trends", False, "HTTP 429", status_code="RATE_LIMITED")

        def get_provider_status(self):
            return {"status": "RATE_LIMITED"}

        def fetch_interest_by_region(self, query, geo, timeframe="today 12-m", hl="en-US"):
            return None

        def fetch_related_queries(self, query, geo, timeframe="today 12-m", hl="en-US"):
            return [], []

        def fetch_interest_over_time(self, query, geo, timeframe="today 12-m", hl="en-US"):
            calls["n"] += 1
            raise TrendsProviderError(TrendsProviderStatus.RATE_LIMITED, "HTTP 429")

    cache = TrendsCacheStore(tmp_path / "cache.db")
    limiter = TrendsRateLimiter(min_interval_seconds=0.0, circuit_breaker_cooldown_seconds=600.0)
    client = GoogleTrendsClient(provider=_Provider429(), cache_store=cache, rate_limiter=limiter)
    prof = _make_profile()
    _, st1 = client.fetch_topic_trends("Tema A", prof)
    _, st2 = client.fetch_topic_trends("Tema B", prof)
    assert st1.status_code == "RATE_LIMITED"
    assert st2.status_code == "RATE_LIMITED"
    assert calls["n"] == 0


def test_6_history_blocks_repeated_topic_even_in_degraded(tmp_path: Path):
    hs = TopicHistoryStore(tmp_path / "hist.db")
    hs.record_topic(
        channel_id="test_br",
        topic="Agentes Autonomos de IA",
        editorial_angle="angulo",
        youtube_score=80.0,
        trends_score=0.0,
        final_score=80.0,
        reference_videos=[],
        trends_data={},
    )
    eng = TopicIntelligenceEngine(
        youtube_client=_StubYouTube([
            _make_video("v1", "Agentes Autonomos de IA"),
            _make_video("v2", "Computacao Quantica Aplicada", views=40000),
        ]),
        trends_client=_StubTrends429(),
        history_store=hs,
    )
    rep = eng.select_best_topic(_make_profile(), allow_degraded_mode=True)
    assert rep.candidates_blocked_by_history >= 1
    assert rep.chosen_topic != "Agentes Autonomos de IA"


def test_7_no_fresh_candidate_returns_explicit_reason(tmp_path: Path):
    hs = TopicHistoryStore(tmp_path / "hist.db")
    hs.record_topic(
        channel_id="test_br",
        topic="Agentes Autonomos de IA",
        editorial_angle="angulo",
        youtube_score=80.0,
        trends_score=0.0,
        final_score=80.0,
        reference_videos=[],
        trends_data={},
    )
    eng = TopicIntelligenceEngine(
        youtube_client=_StubYouTube([_make_video("v1", "Agentes Autonomos de IA")]),
        trends_client=_StubTrends429(),
        history_store=hs,
    )
    rep = eng.select_best_topic(_make_profile(), allow_degraded_mode=True)
    assert rep.chosen_topic is None
    assert rep.blocked_reason == "NO_FRESH_CANDIDATE"


def test_8_youtube_failure_blocks_selection(tmp_path: Path):
    eng = TopicIntelligenceEngine(
        youtube_client=_StubYouTube([], available=False),
        trends_client=_StubTrendsAvailable(),
        history_store=TopicHistoryStore(tmp_path / "hist.db"),
    )
    rep = eng.select_best_topic(_make_profile(), allow_degraded_mode=True)
    assert rep.chosen_topic is None
    assert rep.selection_mode == "BLOCKED"


def test_9_degraded_score_has_no_fake_trends_score(tmp_path: Path):
    eng = TopicIntelligenceEngine(
        youtube_client=_StubYouTube([_make_video("v1", "Nova Arquitetura Neural")]),
        trends_client=_StubTrends429(),
        history_store=TopicHistoryStore(tmp_path / "hist.db"),
    )
    rep = eng.select_best_topic(_make_profile(), allow_degraded_mode=True)
    assert rep.google_trends_score is None
    assert rep.sources_used == ["youtube"]


def test_10_pipeline_allows_only_approved_topic(tmp_path: Path):
    eng = TopicIntelligenceEngine(
        youtube_client=_StubYouTube([_make_video("v1", "Nova Arquitetura Neural")]),
        trends_client=_StubTrends429(),
        history_store=TopicHistoryStore(tmp_path / "hist.db"),
    )
    blocked = eng.select_best_topic(_make_profile(), allow_degraded_mode=False)
    assert blocked.chosen_topic is None
    approved = eng.select_best_topic(_make_profile(), allow_degraded_mode=True)
    assert approved.chosen_topic == "Nova Arquitetura Neural"
