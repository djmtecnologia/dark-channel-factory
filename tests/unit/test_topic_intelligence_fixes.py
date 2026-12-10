"""Testes obrigatórios de correção e homologação do Topic Intelligence Engine."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personal_mode.store import PersonalProjectStore
from topic_intelligence.clustering import (
    cluster_videos_by_topic,
    lexical_jaccard_similarity,
)
from topic_intelligence.engine import TopicIntelligenceEngine
from topic_intelligence.history_store import TopicHistoryStore
from topic_intelligence.models import (
    ChannelEditorialProfile,
    GoogleTrendsEvidence,
    ScriptBrief,
    SourceStatus,
    TrendTrajectory,
    YouTubeVideoRecord,
)
from topic_intelligence.scoring import (
    build_score_breakdown,
    calculate_google_trends_score,
    calculate_youtube_viral_score,
)
from topic_intelligence.trends_client import GoogleTrendsClient
from topic_intelligence.youtube_client import YouTubeResearchClient


def _profile(niche: str = "tecnologia") -> ChannelEditorialProfile:
    return ChannelEditorialProfile(
        channel_id="ch_test",
        channel_name="Canal Teste",
        primary_niche=niche,
        sub_niches=["ia"],
        target_audience="iniciantes",
        language="pt-BR",
        country="BR",
    )


def _video(
    vid: str,
    title: str,
    views: int = 10000,
    channel_id: str = "c1",
    channel_avg_views: float | None = 5000.0,
    days_ago: int = 2,
) -> YouTubeVideoRecord:
    now = datetime.now(timezone.utc)
    return YouTubeVideoRecord(
        video_id=vid,
        channel_id=channel_id,
        channel_title="Canal",
        title=title,
        published_at=now - timedelta(days=days_ago),
        views=views,
        likes=int(views * 0.05),
        comments=int(views * 0.005),
        duration_seconds=600,
        channel_avg_views=channel_avg_views,
    )


def test_1_google_trends_comparable_time_series():
    ev = GoogleTrendsEvidence(
        query="inteligencia artificial",
        country="BR",
        language="pt-BR",
        interest_7d=80.0,
        interest_30d=60.0,
        interest_90d=50.0,
        interest_12m=40.0,
        growth_pct=((80.0 - 60.0) / 60.0) * 100.0,
        raw_series=[{"date": "2026-11-01", "value": 60.0}, {"date": "2026-11-29", "value": 80.0}],
        metric_origins={"interest_7d": "pytrends:today_12m:last_7d_mean"},
    )
    assert len(ev.raw_series) == 2
    assert ev.metric_origins["interest_7d"] == "pytrends:today_12m:last_7d_mean"
    assert ev.interest_7d > ev.interest_30d > ev.interest_90d > ev.interest_12m


def test_2_real_growth_vs_real_decline():
    growing = GoogleTrendsEvidence(
        query="tema A",
        country="BR",
        language="pt-BR",
        interest_7d=80.0,
        interest_30d=40.0,
        interest_90d=30.0,
        growth_pct=100.0,
        trajectory=TrendTrajectory.ACCELERATING,
    )
    declining = GoogleTrendsEvidence(
        query="tema B",
        country="BR",
        language="pt-BR",
        interest_7d=20.0,
        interest_30d=60.0,
        interest_90d=70.0,
        growth_pct=-66.7,
        trajectory=TrendTrajectory.DECLINING,
    )
    g_score, g_growth, _, _, _ = calculate_google_trends_score(growing)
    d_score, d_growth, _, _, _ = calculate_google_trends_score(declining)
    assert g_growth > d_growth
    assert g_score > d_score


def test_3_missing_geo_data_not_fabricated():
    ev = GoogleTrendsEvidence(
        query="tema",
        country="BR",
        language="pt-BR",
        interest_7d=70.0,
        interest_30d=65.0,
        interest_90d=60.0,
        growth_pct=7.7,
        geo_relevance=None,
        unavailable_metrics=["geo_relevance"],
    )
    _, _, _, geo_score, _ = calculate_google_trends_score(ev)
    assert geo_score == 0.0


def test_4_seasonality_unavailable_not_rising_queries():
    ev = GoogleTrendsEvidence(
        query="tema",
        country="BR",
        language="pt-BR",
        interest_7d=70.0,
        interest_30d=65.0,
        interest_90d=60.0,
        growth_pct=7.7,
        seasonality_score=None,
        rising_queries=["q1", "q2", "q3", "q4"],
        unavailable_metrics=["seasonality_score"],
    )
    _, _, _, _, season_score = calculate_google_trends_score(ev)
    assert season_score == 0.0


def test_5_google_trends_unavailable_blocks_official_selection():
    yt = MagicMock(spec=YouTubeResearchClient)
    yt.search_niche_videos.return_value = (
        [_video("v1", "Como agentes de IA funcionam"), _video("v2", "Agentes de IA na prática")],
        SourceStatus(source_name="youtube_data_api", available=True, reason="ok"),
    )
    tr = MagicMock(spec=GoogleTrendsClient)
    tr.check_availability.return_value = SourceStatus(
        source_name="google_trends", available=False, reason="pytrends timeout"
    )
    tr.fetch_topic_trends.return_value = (
        None,
        SourceStatus(source_name="google_trends", available=False, reason="pytrends timeout"),
    )

    engine = TopicIntelligenceEngine(youtube_client=yt, trends_client=tr)
    report = engine.select_best_topic(_profile())
    assert report.chosen_topic is None
    assert report.blocked_reason is not None
    assert report.script_brief is None
    assert report.top_5_ranking == []


def test_6_youtube_unavailable_blocks_official_selection():
    yt = YouTubeResearchClient(api_key="")
    tr = MagicMock(spec=GoogleTrendsClient)
    tr.check_availability.return_value = SourceStatus(source_name="google_trends", available=True, reason="ok")
    engine = TopicIntelligenceEngine(youtube_client=yt, trends_client=tr)
    report = engine.select_best_topic(_profile())
    assert report.chosen_topic is None
    assert "YOUTUBE_API_KEY" in (report.blocked_reason or "")


def test_7_missing_channel_history_no_silent_median():
    v = _video("v1", "Teste sem baseline", views=50000, channel_avg_views=None)
    _, _, _, rel, _ = calculate_youtube_viral_score([v])
    assert rel == 0.0


def test_8_real_channel_baseline_requires_at_least_two_videos():
    def fake_get(url, params=None, timeout=15):
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        if "/search" in url:
            resp.json.return_value = {
                "items": [{"id": {"videoId": "v1"}}, {"id": {"videoId": "v2"}}]
            }
        elif "/videos" in url:
            resp.json.return_value = {
                "items": [
                    {
                        "id": "v1",
                        "snippet": {"channelId": "ch_multi", "channelTitle": "Multi", "title": "V1", "publishedAt": "2026-11-28T00:00:00Z"},
                        "statistics": {"viewCount": "20000"},
                        "contentDetails": {"duration": "PT5M"},
                    },
                    {
                        "id": "v2",
                        "snippet": {"channelId": "ch_single", "channelTitle": "Single", "title": "V2", "publishedAt": "2026-11-28T00:00:00Z"},
                        "statistics": {"viewCount": "10000"},
                        "contentDetails": {"duration": "PT5M"},
                    },
                ]
            }
        elif "/channels" in url:
            resp.json.return_value = {
                "items": [
                    {"id": "ch_multi", "statistics": {"videoCount": "10", "viewCount": "100000"}},
                    {"id": "ch_single", "statistics": {"videoCount": "1", "viewCount": "10000"}},
                ]
            }
        return resp

    yt = YouTubeResearchClient(api_key="AIzaFakeKeyForUnitTest", http_get=fake_get)
    records, status = yt.search_niche_videos(_profile())
    assert status.available is True
    by_id = {r.video_id: r for r in records}
    assert by_id["v1"].channel_avg_views == 10000.0
    assert by_id["v2"].channel_avg_views is None


def test_9_and_10_clustering_similar_and_different_topics():
    v1 = _video("v1", "Como agentes de IA estão mudando o trabalho")
    v2 = _video("v2", "Agentes de IA no mercado de trabalho")
    v3 = _video("v3", "A verdadeira causa da queda de Roma")
    clusters = cluster_videos_by_topic([v1, v2, v3], _profile())
    assert len(clusters) == 2
    assert lexical_jaccard_similarity(v1.title, v2.title) >= 0.25
    assert lexical_jaccard_similarity(v1.title, v3.title) < 0.25


def test_11_duplicate_topic_requires_different_angle_to_revisit(tmp_path: Path):
    store = TopicHistoryStore(tmp_path / "hist.db")
    store.record_topic(
        channel_id="ch1",
        topic="Como agentes de IA mudam o trabalho",
        editorial_angle="Análise prática para iniciantes sobre automação",
        youtube_score=80.0,
        trends_score=75.0,
        final_score=78.0,
        reference_videos=[],
        trends_data={},
    )
    # Mesmo ângulo -> bloqueia mesmo com score >= 88
    assert store.is_duplicate_topic(
        channel_id="ch1",
        candidate_topic="Como agentes de IA mudam o trabalho",
        candidate_angle="Análise prática para iniciantes sobre automação",
        allow_revisit_on_new_trend=True,
        current_final_score=92.0,
    ) is True
    # Ângulo claramente diferente + score >= 88 -> libera
    assert store.is_duplicate_topic(
        channel_id="ch1",
        candidate_topic="Como agentes de IA mudam o trabalho",
        candidate_angle="Impacto jurídico e regulação trabalhista na Europa em 2027",
        allow_revisit_on_new_trend=True,
        current_final_score=92.0,
    ) is False


def test_12_and_14_script_brief_persistence_and_old_project_compat(tmp_path: Path):
    db_path = tmp_path / "personal.db"
    # Simula banco antigo sem coluna script_brief_json
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """
            CREATE TABLE personal_projects (
                project_id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL UNIQUE,
                topic TEXT NOT NULL,
                language TEXT NOT NULL,
                duration INTEGER NOT NULL,
                video_type TEXT NOT NULL,
                visual_style TEXT NOT NULL,
                target_audience TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                current_stage TEXT NOT NULL,
                script_path TEXT,
                master_plan_path TEXT,
                audio_path TEXT,
                subtitles_path TEXT,
                assets_path TEXT,
                final_video_path TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                error_message TEXT,
                estimated_cost REAL NOT NULL DEFAULT 0.0,
                actual_cost REAL NOT NULL DEFAULT 0.0,
                max_cost_usd REAL NOT NULL DEFAULT 0.50
            );
            """
        )
        conn.execute(
            """
            INSERT INTO personal_projects (
                project_id, job_id, topic, language, duration,
                video_type, visual_style, target_audience, notes,
                status, current_stage, created_at, updated_at
            ) VALUES ('proj_old', 'job_old', 'Tema Antigo', 'pt-BR', 60, 'doc', 'cinematic', 'geral', '', 'CREATED', 'CREATED', '2026-01-01', '2026-01-01')
            """
        )

    store = PersonalProjectStore(db_path)
    old_proj = store.get_project("proj_old")
    assert old_proj is not None
    assert old_proj.script_brief_json is None

    brief = ScriptBrief(
        chosen_topic="Tema Novo",
        final_score=85.5,
        youtube_score=88.0,
        trends_score=81.75,
        reference_videos=[{"video_id": "v1", "title": "Ref"}],
        trends_evidences={"growth_pct": 50.0},
        target_audience="iniciantes",
        recommended_angle="Ângulo prático",
        differentiation="Exemplos reais",
        content_objective="Educar",
    )
    new_proj = store.create_project(topic="Tema Novo", script_brief=brief)
    loaded = store.get_project(new_proj.project_id)
    assert loaded is not None
    assert loaded.script_brief_json is not None
    parsed = json.loads(loaded.script_brief_json)
    assert parsed["chosen_topic"] == "Tema Novo"
    assert parsed["final_score"] == 85.5
    assert parsed["youtube_score"] == 88.0
    assert parsed["trends_score"] == 81.75
