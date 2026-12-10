"""Testes obrigatórios do Topic Intelligence Engine (seção 13)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Tuple

import pytest

from topic_intelligence import (
    ChannelEditorialProfile,
    ConfidenceLevel,
    GoogleTrendsEvidence,
    OpportunityClassification,
    SourceStatus,
    TopicHistoryStore,
    TopicIntelligenceEngine,
    TrendTrajectory,
    YouTubeVideoRecord,
)
from topic_intelligence.clustering import cluster_videos_by_topic
from topic_intelligence.scoring import (
    build_score_breakdown,
    calculate_google_trends_score,
    calculate_youtube_viral_score,
)
from topic_intelligence.trends_client import GoogleTrendsClient
from topic_intelligence.youtube_client import YouTubeResearchClient

NOW = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)


class StubYouTubeClient(YouTubeResearchClient):
    def __init__(self, videos: List[YouTubeVideoRecord], available: bool = True, reason: str = "ok") -> None:
        super().__init__(api_key="stub-key" if available else "")
        self._videos = videos
        self._available = available
        self._reason = reason

    def check_availability(self) -> SourceStatus:
        return SourceStatus("youtube_data_api", self._available, self._reason)

    def search_niche_videos(self, profile: ChannelEditorialProfile, **kwargs) -> Tuple[List[YouTubeVideoRecord], SourceStatus]:
        if not self._available:
            return [], SourceStatus("youtube_data_api", False, self._reason, required_credentials=["YOUTUBE_API_KEY"])
        return self._videos, SourceStatus("youtube_data_api", True, "ok", last_valid_collection=NOW.isoformat())


def _make_video(
    vid: str,
    title: str,
    hours_ago: float,
    views: int,
    likes: Optional[int] = 5000,
    comments: Optional[int] = 600,
    channel_avg: Optional[float] = 20000.0,
    is_evergreen: bool = False,
) -> YouTubeVideoRecord:
    return YouTubeVideoRecord(
        video_id=vid,
        channel_id="ch_1",
        channel_title="Canal Teste",
        title=title,
        published_at=NOW - timedelta(hours=hours_ago),
        views=views,
        likes=likes,
        comments=comments,
        duration_seconds=600,
        identified_niche="geral",
        main_topic=title,
        collected_at=NOW,
        channel_avg_views=channel_avg,
        is_evergreen=is_evergreen,
    )


def _make_trends(
    query: str,
    i7: float = 80.0,
    i30: float = 50.0,
    i90: float = 40.0,
    i12m: float = 35.0,
    growth: float = 60.0,
    trajectory: TrendTrajectory = TrendTrajectory.ACCELERATING,
) -> GoogleTrendsEvidence:
    return GoogleTrendsEvidence(
        query=query,
        country="BR",
        language="pt-BR",
        collected_at=NOW,
        interest_7d=i7,
        interest_30d=i30,
        interest_90d=i90,
        interest_12m=i12m,
        growth_pct=growth,
        geo_relevance=i30,
        rising_queries=[f"{query} 2026", f"como funciona {query}"],
        trajectory=trajectory,
    )


@pytest.mark.parametrize(
    "niche,sub_niches,title",
    [
        ("tecnologia", ["IA", "automação"], "Como agentes de IA estão mudando o trabalho"),
        ("história", ["impérios antigos", "Roma"], "A verdadeira causa da queda de Roma"),
        ("educação", ["técnicas de estudo", "memória"], "Como aprender qualquer assunto 3x mais rápido"),
        ("entretenimento", ["cinema", "bastidores"], "O segredo oculto nos filmes de ficção científica"),
    ],
)
def test_multi_niche_autonomous_selection(niche: str, sub_niches: List[str], title: str, tmp_path: Path) -> None:
    profile = ChannelEditorialProfile(
        channel_id=f"ch_{niche}",
        channel_name=f"Canal {niche}",
        primary_niche=niche,
        sub_niches=sub_niches,
    )
    videos = [_make_video("v1", title, hours_ago=12, views=90000)]
    yt = StubYouTubeClient(videos)
    tr = GoogleTrendsClient(provider=lambda q, c, l: _make_trends(q))
    store = TopicHistoryStore(tmp_path / "hist.db")
    engine = TopicIntelligenceEngine(yt, tr, store)

    report = engine.select_best_topic(profile, reference_time=NOW)
    assert report.chosen_topic == title
    assert report.final_topic_score is not None and 0 <= report.final_topic_score <= 100
    assert report.script_brief is not None
    assert report.confidence == ConfidenceLevel.MEDIUM or report.confidence == ConfidenceLevel.HIGH


def test_recent_viral_beats_old_popular() -> None:
    recent_viral = [_make_video("v_new", "Tema Viral Recente", hours_ago=10, views=80000, channel_avg=10000)]
    old_popular = [_make_video("v_old", "Tema Antigo Popular", hours_ago=24 * 120, views=500000, channel_avg=400000)]

    s_new, *_ = calculate_youtube_viral_score(recent_viral, reference_time=NOW)
    s_old, *_ = calculate_youtube_viral_score(old_popular, reference_time=NOW)
    assert s_new > s_old


def test_score_combinations_and_formula() -> None:
    high_yt_videos = [_make_video("v1", "Alto YT", hours_ago=8, views=120000, likes=9000, comments=1200, channel_avg=15000)]
    low_yt_videos = [_make_video("v2", "Baixo YT", hours_ago=500, views=400, likes=5, comments=0, channel_avg=10000)]

    high_tr = _make_trends("Alto Trends", i7=95, i30=60, i90=45, growth=85, trajectory=TrendTrajectory.ACCELERATING)
    low_tr = _make_trends("Baixo Trends", i7=10, i30=30, i90=50, growth=-45, trajectory=TrendTrajectory.DECLINING)

    # Alto YT + Baixo Trends
    b1 = build_score_breakdown(high_yt_videos, low_tr, reference_time=NOW)
    assert b1.youtube_viral_score > 70
    assert b1.google_trends_score < 40
    assert b1.final_topic_score == pytest.approx(round(b1.youtube_viral_score * 0.60 + b1.google_trends_score * 0.40, 2), abs=0.02)

    # Baixo YT + Alto Trends
    b2 = build_score_breakdown(low_yt_videos, high_tr, reference_time=NOW)
    assert b2.youtube_viral_score < 45
    assert b2.google_trends_score > 70

    # Alto nas duas fontes
    b3 = build_score_breakdown(high_yt_videos, high_tr, reference_time=NOW)
    assert b3.final_topic_score >= 80
    assert b3.classification in (OpportunityClassification.VERY_HIGH, OpportunityClassification.EXCEPTIONAL)


def test_growing_vs_declining_trend() -> None:
    growing, *_ = calculate_google_trends_score(_make_trends("crescendo", growth=70, trajectory=TrendTrajectory.ACCELERATING))
    declining, *_ = calculate_google_trends_score(_make_trends("caindo", i7=15, i30=40, growth=-50, trajectory=TrendTrajectory.DECLINING))
    assert growing > declining


def test_semantic_clustering_and_duplicate_prevention(tmp_path: Path) -> None:
    profile = ChannelEditorialProfile(
        channel_id="ch_dup",
        channel_name="Canal Dup",
        primary_niche="tecnologia",
        produced_topics=["IA está substituindo empregos?"],
    )
    videos = [
        _make_video("v1", "Profissões ameaçadas pela inteligência artificial", hours_ago=12, views=50000),
        _make_video("v2", "Computação quântica explicada em 10 minutos", hours_ago=12, views=45000),
    ]
    clusters = cluster_videos_by_topic(
        [
            _make_video("a", "IA está substituindo empregos?", 10, 10000),
            _make_video("b", "Profissões ameaçadas pela inteligência artificial", 10, 12000),
        ],
        profile,
    )
    assert len(clusters) == 1

    store = TopicHistoryStore(tmp_path / "hist.db")
    engine = TopicIntelligenceEngine(
        StubYouTubeClient(videos),
        GoogleTrendsClient(provider=lambda q, c, l: _make_trends(q)),
        store,
    )
    report = engine.select_best_topic(profile, reference_time=NOW)
    assert report.chosen_topic == "Computação quântica explicada em 10 minutos"


def test_unavailable_source_and_missing_credentials() -> None:
    profile = ChannelEditorialProfile(channel_id="ch1", channel_name="Canal 1", primary_niche="história")
    yt_real_missing = YouTubeResearchClient(api_key="")
    tr_missing = GoogleTrendsClient(provider=None)
    engine = TopicIntelligenceEngine(yt_real_missing, tr_missing)

    report = engine.select_best_topic(profile, reference_time=NOW)
    assert report.chosen_topic is None
    assert report.final_topic_score is None
    assert report.blocked_reason is not None
    assert any(not s.available and "YOUTUBE_API_KEY" in s.required_credentials for s in report.source_statuses)


def test_incomplete_data_and_missing_channel_history() -> None:
    videos = [
        _make_video("v1", "Tema sem likes", hours_ago=24, views=30000, likes=None, comments=None, channel_avg=None),
        _make_video("v2", "Tema com dados", hours_ago=24, views=25000, likes=1200, comments=150, channel_avg=None),
    ]
    yt_score, *_ = calculate_youtube_viral_score(videos, reference_time=NOW)
    assert 0.0 <= yt_score <= 100.0
