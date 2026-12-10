import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from topic_intelligence.engine import TopicIntelligenceEngine
from topic_intelligence.history_store import TopicHistoryStore
from topic_intelligence.models import (
    ChannelEditorialProfile,
    SourceStatus,
    TrendTrajectory,
    GoogleTrendsEvidence,
    YouTubeVideoRecord,
)


def _make_profile() -> ChannelEditorialProfile:
    return ChannelEditorialProfile(
        channel_id="dark_channel_us",
        channel_name="Dark Channel US",
        primary_niche="artificial intelligence and technology",
        language="en-US",
        country="US",
        target_audience="tech enthusiasts and builders",
    )


def _make_yt_videos(topic: str = "AI Agents"):
    now = datetime.now(timezone.utc)
    return [
        YouTubeVideoRecord(
            video_id="vid_1",
            title=f"{topic} Explained",
            channel_id="ch_1",
            channel_title="TechLab",
            views=120000,
            likes=5000,
            comments=320,
            published_at=now,
            url="https://youtube.com/watch?v=vid_1",
        ),
        YouTubeVideoRecord(
            video_id="vid_2",
            title=f"Why {topic} Matter",
            channel_id="ch_2",
            channel_title="FutureCode",
            views=85000,
            likes=3100,
            comments=210,
            published_at=now,
            url="https://youtube.com/watch?v=vid_2",
        ),
    ]


def test_1_5_8_9_degraded_script_brief_status_and_history(tmp_path: Path):
    db_path = tmp_path / "history.db"
    store = TopicHistoryStore(db_path)

    yt_client = MagicMock()
    yt_client.search_niche_videos.return_value = (
        _make_yt_videos("AI Agents"),
        SourceStatus(source_name="youtube", available=True, status_code="AVAILABLE", reason="OK"),
    )

    tr_client = MagicMock()
    tr_client.fetch_topic_trends.return_value = (
        None,
        SourceStatus(source_name="google_trends", available=False, status_code="RATE_LIMITED", reason="HTTP 429"),
    )

    engine = TopicIntelligenceEngine(
        youtube_client=yt_client,
        trends_client=tr_client,
        history_store=store,
    )
    report = engine.select_best_topic(_make_profile(), persist_selection=True, allow_degraded_mode=True)

    # 1. ScriptBrief gerado em modo DEGRADED
    assert report.selection_mode == "DEGRADED"
    assert report.script_brief is not None
    assert report.script_brief.chosen_topic == report.chosen_topic
    assert report.script_brief.trends_score is None
    assert report.script_brief.youtube_score == report.youtube_score
    assert report.script_brief.final_score == report.final_topic_score
    assert len(report.script_brief.reference_videos) >= 1
    assert report.script_brief.trends_evidences["status"] == "RATE_LIMITED"
    assert report.script_brief.target_audience == "tech enthusiasts and builders"
    assert report.script_brief.recommended_angle
    assert report.script_brief.differentiation
    assert report.script_brief.content_objective

    # 8. Status RATE_LIMITED preservado
    assert report.google_trends_status == "RATE_LIMITED"
    # 9. sources_used contém somente YouTube
    assert report.sources_used == ["youtube"]

    # 5. trends_score permanece None no histórico DEGRADED
    rows = store.get_channel_history("dark_channel_us")
    assert len(rows) == 1
    assert rows[0]["trends_score"] is None
    trends_json = json.loads(rows[0]["trends_json"])
    assert trends_json["status"] == "RATE_LIMITED"


def test_6_sqlite_migration_preserves_existing_records(tmp_path: Path):
    db_path = tmp_path / "legacy.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """
            CREATE TABLE topic_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id TEXT NOT NULL,
                topic TEXT NOT NULL,
                editorial_angle TEXT NOT NULL,
                researched_at TEXT NOT NULL,
                selected_at TEXT,
                produced_at TEXT,
                youtube_score REAL NOT NULL,
                trends_score REAL NOT NULL,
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
            INSERT INTO topic_history (
                channel_id, topic, editorial_angle, researched_at,
                youtube_score, trends_score, final_score,
                reference_videos_json, trends_json, status
            ) VALUES ('ch1', 'Old Topic', 'Angle', '2026-01-01T00:00:00Z', 80.0, 55.0, 70.0, '[]', '{}', 'selected')
            """
        )

    store = TopicHistoryStore(db_path)
    store.record_topic(
        channel_id="ch1",
        topic="New Degraded Topic",
        editorial_angle="Angle 2",
        youtube_score=82.0,
        trends_score=None,
        final_score=82.0,
        reference_videos=[],
        trends_data={"status": "UNAVAILABLE"},
        status="provisional_youtube_only",
    )

    rows = store.get_channel_history("ch1")
    assert len(rows) == 2
    topics = {r["topic"]: r["trends_score"] for r in rows}
    assert topics["Old Topic"] == 55.0
    assert topics["New Degraded Topic"] is None


def test_2_3_4_7_script_brief_serialized_forwarded_and_used(tmp_path: Path, monkeypatch):
    import scripts.produce_topic_videos_5min as prod

    report_path = tmp_path / "topic_selection_report.json"
    db_path = tmp_path / "history.db"
    out_root = tmp_path / "out"
    monkeypatch.setattr(prod, "TOPIC_REPORT_PATH", report_path)
    monkeypatch.setattr(prod, "TOPIC_HISTORY_DB", db_path)
    monkeypatch.setattr(prod, "OUT_ROOT", out_root)
    monkeypatch.setenv("TOPIC_ALLOW_DEGRADED_MODE", "true")

    yt_client = MagicMock()
    yt_client.search_niche_videos.return_value = (
        _make_yt_videos("Autonomous Agents"),
        SourceStatus(source_name="youtube", available=True, status_code="AVAILABLE", reason="OK"),
    )
    tr_client = MagicMock()
    tr_client.fetch_topic_trends.return_value = (
        None,
        SourceStatus(source_name="google_trends", available=False, status_code="RATE_LIMITED", reason="HTTP 429"),
    )

    store = TopicHistoryStore(db_path)
    fake_engine = TopicIntelligenceEngine(
        youtube_client=yt_client,
        trends_client=tr_client,
        history_store=store,
    )
    with patch.object(prod, "TopicIntelligenceEngine", return_value=fake_engine):
        selected = prod._select_fresh_topics(store)

    # 2. ScriptBrief serializado no JSON
    saved_json = json.loads(report_path.read_text(encoding="utf-8"))
    assert saved_json["US"]["script_brief"] is not None
    assert saved_json["US"]["script_brief"]["trends_score"] is None
    assert saved_json["US"]["google_trends_status"] == "RATE_LIMITED"
    assert saved_json["US"]["sources_used"] == ["youtube"]

    # 4. Roteiro recebe objetivo, público e ângulo do ScriptBrief
    captured_prompts = []
    monkeypatch.setattr(prod, "get_completion", lambda p: captured_prompts.append(p) or "Spoken script text.")
    script_text = prod.generate_5min_script(
        selected["US"]["chosen_topic"],
        selected["US"]["editorial_angle"],
        "en-US",
        script_brief=selected["US"]["script_brief"],
    )
    assert script_text == "Spoken script text."
    assert selected["US"]["script_brief"]["content_objective"] in captured_prompts[0]
    assert selected["US"]["script_brief"]["target_audience"] in captured_prompts[0]
    assert selected["US"]["script_brief"]["recommended_angle"] in captured_prompts[0]

    # 3. ScriptBrief encaminhado a produce_country_video (sem rodar TTS/render)
    called_briefs = []
    with patch.object(prod, "generate_5min_script", side_effect=lambda t, a, l, script_brief=None: called_briefs.append(script_brief) or "ok"), patch.object(
        prod, "SceneIntelligenceEngine"
    ) as mock_sie, patch.object(prod, "validate_script_facts") as mock_vsf:
        mock_sie.return_value.analyze_script.return_value = []
        mock_vsf.return_value = MagicMock(blocked=True, block_reason="stop_after_fact_check", to_dict=lambda: {})
        with pytest.raises(RuntimeError, match="stop_after_fact_check"):
            prod.produce_country_video("US", "en-US", selected["US"])
    assert called_briefs[0] == selected["US"]["script_brief"]

    # 7. Produção não converte None para 0.0
    store.record_topic(
        channel_id="dark_channel_us",
        topic=selected["US"]["chosen_topic"],
        editorial_angle=selected["US"]["editorial_angle"],
        youtube_score=float(selected["US"]["youtube_score"]),
        trends_score=selected["US"]["google_trends_score"],
        final_score=float(selected["US"]["final_topic_score"]),
        reference_videos=selected["US"]["script_brief"]["reference_videos"],
        trends_data=selected["US"]["script_brief"]["trends_evidences"],
        status="produced",
        selected=True,
        produced=True,
    )
    produced_rows = [r for r in store.get_channel_history("dark_channel_us") if r["status"] == "produced"]
    assert produced_rows[0]["trends_score"] is None


def test_10_full_mode_no_regression(tmp_path: Path):
    store = TopicHistoryStore(tmp_path / "full.db")
    yt_client = MagicMock()
    yt_client.search_niche_videos.return_value = (
        _make_yt_videos("Quantum Chips"),
        SourceStatus(source_name="youtube", available=True, status_code="AVAILABLE", reason="OK"),
    )
    tr_client = MagicMock()
    tr_client.fetch_topic_trends.return_value = (
        GoogleTrendsEvidence(
            query="Quantum Chips",
            country="US",
            language="en-US",
            interest_30d=78.0,
            growth_pct=45.0,
            trajectory=TrendTrajectory.ACCELERATING,
        ),
        SourceStatus(source_name="google_trends", available=True, status_code="AVAILABLE", reason="OK"),
    )
    engine = TopicIntelligenceEngine(youtube_client=yt_client, trends_client=tr_client, history_store=store)
    report = engine.select_best_topic(_make_profile(), persist_selection=True, allow_degraded_mode=True)
    assert report.selection_mode == "FULL"
    assert report.google_trends_status == "AVAILABLE"
    assert report.sources_used == ["youtube", "google_trends"]
    assert report.script_brief is not None
    assert report.script_brief.trends_score is not None
