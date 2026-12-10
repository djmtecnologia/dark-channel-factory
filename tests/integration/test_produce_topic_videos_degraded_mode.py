from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Tuple

import pytest

import scripts.produce_topic_videos_5min as prod_script
from topic_intelligence.history_store import TopicHistoryStore
from topic_intelligence.models import ChannelEditorialProfile, SourceStatus, YouTubeVideoRecord


def _make_fake_videos(country: str) -> List[YouTubeVideoRecord]:
    now = datetime.now(timezone.utc)
    if country == "US":
        title = "Autonomous AI Agents Explained in 2026"
        topic = "Autonomous AI Agents"
    else:
        title = "Agentes de IA Autonomos na Pratica em 2026"
        topic = "Agentes de IA Autonomos"
    return [
        YouTubeVideoRecord(
            video_id=f"vid_{country}_1",
            channel_id=f"ch_{country}_1",
            title=title,
            channel_title=f"Tech Channel {country}",
            views=180_000,
            likes=9_500,
            comments=620,
            published_at=now - timedelta(days=2),
            url=f"https://www.youtube.com/watch?v=vid_{country}_1",
            duration_seconds=420,
            main_topic=topic,
        ),
        YouTubeVideoRecord(
            video_id=f"vid_{country}_2",
            channel_id=f"ch_{country}_2",
            title=f"{topic}: Deep Dive",
            channel_title=f"AI Lab {country}",
            views=95_000,
            likes=4_200,
            comments=310,
            published_at=now - timedelta(days=3),
            url=f"https://www.youtube.com/watch?v=vid_{country}_2",
            duration_seconds=380,
            main_topic=topic,
        ),
    ]


class _FakeYouTubeAvailable:
    def search_niche_videos(
        self, profile: ChannelEditorialProfile
    ) -> Tuple[List[YouTubeVideoRecord], SourceStatus]:
        return _make_fake_videos(profile.country), SourceStatus(
            source_name="youtube",
            available=True,
            reason="OK (mock)",
            status_code="AVAILABLE",
        )


class _FakeYouTubeUnavailable:
    def search_niche_videos(
        self, profile: ChannelEditorialProfile
    ) -> Tuple[List[YouTubeVideoRecord], SourceStatus]:
        return [], SourceStatus(
            source_name="youtube",
            available=False,
            reason="YouTube API indisponivel (mock)",
            status_code="UNAVAILABLE",
        )


class _FakeTrendsRateLimited:
    def check_availability(self) -> SourceStatus:
        return SourceStatus(
            source_name="google_trends",
            available=False,
            reason="HTTP 429 Rate Limited em fetch_interest_over_time.",
            status_code="RATE_LIMITED",
        )

    def fetch_topic_trends(
        self, topic: str, profile: ChannelEditorialProfile
    ) -> Tuple[None, SourceStatus]:
        return None, self.check_availability()


def _patch_engine_clients(monkeypatch: pytest.MonkeyPatch, yt_cls, tr_cls) -> None:
    orig_init = prod_script.TopicIntelligenceEngine.__init__

    def _patched_init(self, history_store=None, **kwargs):
        orig_init(
            self,
            youtube_client=yt_cls(),
            trends_client=tr_cls(),
            history_store=history_store,
        )

    monkeypatch.setattr(prod_script.TopicIntelligenceEngine, "__init__", _patched_init)


def test_scenario_a_degraded_enabled_selects_provisional_topic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOPIC_ALLOW_DEGRADED_MODE", "true")
    monkeypatch.setattr(prod_script, "TOPIC_REPORT_PATH", tmp_path / "topic_selection_us_br.json")
    _patch_engine_clients(monkeypatch, _FakeYouTubeAvailable, _FakeTrendsRateLimited)

    store = TopicHistoryStore(tmp_path / "history.db")
    selected = prod_script._select_fresh_topics(store)

    for code in ("US", "BR"):
        assert selected[code]["chosen_topic"]
        assert selected[code]["selection_mode"] == "DEGRADED"
        assert selected[code]["is_provisional"] is True
        assert selected[code]["youtube_status"] == "AVAILABLE"
        assert selected[code]["google_trends_status"] == "RATE_LIMITED"
        assert selected[code]["google_trends_score"] is None
        assert selected[code]["script_brief"] is not None
        assert selected[code]["script_brief"]["trends_score"] is None


def test_scenario_b_degraded_disabled_blocks_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOPIC_ALLOW_DEGRADED_MODE", "false")
    monkeypatch.setattr(prod_script, "TOPIC_REPORT_PATH", tmp_path / "topic_selection_us_br.json")
    _patch_engine_clients(monkeypatch, _FakeYouTubeAvailable, _FakeTrendsRateLimited)

    store = TopicHistoryStore(tmp_path / "history.db")
    with pytest.raises(RuntimeError, match="Google Trends|Rate Limited|429"):
        prod_script._select_fresh_topics(store)


def test_scenario_c_youtube_unavailable_blocks_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOPIC_ALLOW_DEGRADED_MODE", "true")
    monkeypatch.setattr(prod_script, "TOPIC_REPORT_PATH", tmp_path / "topic_selection_us_br.json")
    _patch_engine_clients(monkeypatch, _FakeYouTubeUnavailable, _FakeTrendsRateLimited)

    store = TopicHistoryStore(tmp_path / "history.db")
    with pytest.raises(RuntimeError, match="YouTube API indisponivel"):
        prod_script._select_fresh_topics(store)
