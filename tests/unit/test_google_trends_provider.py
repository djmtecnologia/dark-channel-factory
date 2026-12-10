"""Testes unitários e com mocks para GoogleTrendsProvider, RateLimiter, Cache e Engine."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import MagicMock, patch

import pytest

from topic_intelligence.engine import TopicIntelligenceEngine
from topic_intelligence.models import (
    ChannelEditorialProfile,
    SourceStatus,
    YouTubeVideoRecord,
)
from topic_intelligence.trends_cache import TrendsCacheStore
from topic_intelligence.trends_client import GoogleTrendsClient
from topic_intelligence.trends_provider import (
    OFFICIAL_GOOGLE_TRENDS_API,
    GoogleTrendsProvider,
    OfficialGoogleTrendsProvider,
    PytrendsProvider,
    TrendsProviderError,
    TrendsProviderStatus,
)
from topic_intelligence.trends_rate_limiter import TrendsRateLimiter


def _make_profile(country: str = "BR", language: str = "pt-BR") -> ChannelEditorialProfile:
    return ChannelEditorialProfile(
        channel_id="ch_test",
        channel_name="Canal Teste",
        primary_niche="finanças",
        target_audience="investidores",
        country=country,
        language=language,
    )


def _sample_series(days: int = 30) -> List[Dict[str, Any]]:
    now = datetime.now(timezone.utc)
    return [
        {"date": (now - timedelta(days=days - i)).isoformat(), "value": float(40 + (i % 20))}
        for i in range(days)
    ]


class _FakeProvider(GoogleTrendsProvider):
    provider_name = "fake_provider"
    provider_version = "fake:1.0"

    def __init__(self, series_fn=None) -> None:
        self.calls = 0
        self.series_fn = series_fn

    def check_availability(self) -> SourceStatus:
        return SourceStatus(source_name="google_trends", available=True, reason="ok", status_code="AVAILABLE")

    def fetch_interest_over_time(
        self, queries: List[str], country: str, language: str, timeframe: str = "today 12-m", cat: int = 0, gprop: str = ""
    ) -> Dict[str, List[Dict[str, Any]]]:
        self.calls += 1
        if self.series_fn:
            return self.series_fn(queries, country, language)
        return {q: _sample_series() for q in queries}

    def fetch_interest_by_region(self, query: str, country: str, language: str, timeframe: str = "today 12-m", cat: int = 0, gprop: str = "") -> Optional[float]:
        return 55.0

    def fetch_related_queries(self, query: str, country: str, language: str, timeframe: str = "today 12-m", cat: int = 0, gprop: str = "") -> Tuple[List[str], List[str]]:
        return ["q1"], ["r1"]

    def get_provider_status(self) -> Dict[str, Any]:
        return {"provider_name": self.provider_name, "calls": self.calls}


def test_1_http_429_opens_circuit_breaker(tmp_path: Path) -> None:
    def _raise_429(queries, country, language):
        raise TrendsProviderError(TrendsProviderStatus.RATE_LIMITED, "HTTP 429 Too Many Requests", retry_after="120")

    limiter = TrendsRateLimiter(min_interval_seconds=0.0, circuit_breaker_cooldown_seconds=60.0)
    cache = TrendsCacheStore(db_path=tmp_path / "cache.sqlite")
    client = GoogleTrendsClient(provider=_FakeProvider(_raise_429), rate_limiter=limiter, cache_store=cache)

    ev, status = client.fetch_topic_trends("selic", _make_profile())
    assert ev is None
    assert not status.available
    assert status.status_code == "RATE_LIMITED"
    assert limiter.is_circuit_open()


def test_2_retry_after_parsing() -> None:
    limiter = TrendsRateLimiter(min_interval_seconds=0.0, circuit_breaker_cooldown_seconds=30.0)
    assert limiter.parse_retry_after("180") == 180.0
    cooldown = limiter.record_failure("RATE_LIMITED", is_rate_limit=True, retry_after="180")
    assert cooldown >= 180.0


def test_3_exponential_backoff_with_jitter() -> None:
    limiter = TrendsRateLimiter(base_backoff_seconds=2.0, max_backoff_seconds=20.0, jitter_ratio=0.1)
    b0 = limiter.compute_backoff_seconds(0)
    b1 = limiter.compute_backoff_seconds(1)
    b2 = limiter.compute_backoff_seconds(2)
    assert 2.0 <= b0 <= 2.2
    assert 4.0 <= b1 <= 4.4
    assert 8.0 <= b2 <= 8.8


def test_4_circuit_breaker_blocks_subsequent_calls(tmp_path: Path) -> None:
    provider = _FakeProvider()
    limiter = TrendsRateLimiter(min_interval_seconds=0.0, circuit_breaker_cooldown_seconds=120.0)
    limiter.record_failure("RATE_LIMITED", is_rate_limit=True)
    cache = TrendsCacheStore(db_path=tmp_path / "cache.sqlite")
    client = GoogleTrendsClient(provider=provider, rate_limiter=limiter, cache_store=cache)

    ev, status = client.fetch_topic_trends("bitcoin", _make_profile())
    assert ev is None
    assert not status.available
    assert status.status_code == "RATE_LIMITED"
    assert provider.calls == 0


def test_5_attribute_error_captures_traceback_without_masking() -> None:
    pt_provider = PytrendsProvider()
    mock_session = MagicMock()
    mock_session.build_payload.return_value = None
    mock_session.interest_over_time.side_effect = AttributeError("'NoneType' object has no attribute 'get'")
    pt_provider._sessions["pt-BR"] = mock_session

    with pytest.raises(TrendsProviderError) as exc_info:
        pt_provider.fetch_interest_over_time(["python"], "BR", "pt-BR")

    err = exc_info.value
    assert err.status == TrendsProviderStatus.PROVIDER_ERROR
    assert "AttributeError" in err.message
    assert err.diagnostics.get("exception_type") == "AttributeError"
    assert "traceback" in err.diagnostics and "AttributeError" in err.diagnostics["traceback"]


def test_6_invalid_http_response_status() -> None:
    pt_provider = PytrendsProvider()
    resp = MagicMock()
    resp.status_code = 502
    resp.headers = {}
    resp.text = "Bad Gateway Cookie=secret123"
    err_exc = RuntimeError("Bad Gateway")
    err_exc.response = resp

    mock_session = MagicMock()
    mock_session.interest_over_time.side_effect = err_exc
    pt_provider._sessions["pt-BR"] = mock_session

    with pytest.raises(TrendsProviderError) as exc_info:
        pt_provider.fetch_interest_over_time(["python"], "BR", "pt-BR")

    assert exc_info.value.status == TrendsProviderStatus.INVALID_RESPONSE
    assert "[REDACTED]" in exc_info.value.diagnostics.get("sanitized_body", "")


def test_7_cache_hit_avoids_provider_call(tmp_path: Path) -> None:
    provider = _FakeProvider()
    limiter = TrendsRateLimiter(min_interval_seconds=0.0)
    cache = TrendsCacheStore(db_path=tmp_path / "cache.sqlite", ttl_seconds=3600)
    client = GoogleTrendsClient(provider=provider, rate_limiter=limiter, cache_store=cache)

    ev1, st1 = client.fetch_topic_trends("tesouro direto", _make_profile())
    ev2, st2 = client.fetch_topic_trends("tesouro direto", _make_profile())
    assert ev1 is not None and st1.available
    assert ev2 is not None and st2.available
    assert "cache" in st2.reason
    assert provider.calls == 1


def test_8_cache_expired_refetches(tmp_path: Path) -> None:
    provider = _FakeProvider()
    limiter = TrendsRateLimiter(min_interval_seconds=0.0)
    cache = TrendsCacheStore(db_path=tmp_path / "cache.sqlite", ttl_seconds=60)
    old_ts = datetime.now(timezone.utc) - timedelta(seconds=120)
    cache.put_valid("cdb", "BR", _sample_series(), "fake_provider", "fake:1.0", collected_at=old_ts)

    client = GoogleTrendsClient(provider=provider, rate_limiter=limiter, cache_store=cache)
    ev, st = client.fetch_topic_trends("cdb", _make_profile())
    assert ev is not None and st.available
    assert provider.calls == 1


def test_9_cache_reused_across_executions(tmp_path: Path) -> None:
    db_file = tmp_path / "shared_cache.sqlite"
    p1 = _FakeProvider()
    c1 = GoogleTrendsClient(provider=p1, rate_limiter=TrendsRateLimiter(0.0), cache_store=TrendsCacheStore(db_file))
    c1.fetch_topic_trends("ações", _make_profile("BR"))

    p2 = _FakeProvider()
    c2 = GoogleTrendsClient(provider=p2, rate_limiter=TrendsRateLimiter(0.0), cache_store=TrendsCacheStore(db_file))
    ev2, st2 = c2.fetch_topic_trends("ações", _make_profile("BR"))
    assert ev2 is not None and st2.available
    assert p1.calls == 1
    assert p2.calls == 0


def test_10_five_countries_sequential_no_parallel_calls(tmp_path: Path) -> None:
    active = 0
    max_active = 0
    lock = threading.Lock()

    def _slow_series(queries, country, language):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return {q: _sample_series() for q in queries}

    provider = _FakeProvider(_slow_series)
    limiter = TrendsRateLimiter(min_interval_seconds=0.0)
    cache = TrendsCacheStore(db_path=tmp_path / "cache.sqlite")
    client = GoogleTrendsClient(provider=provider, rate_limiter=limiter, cache_store=cache)

    countries = ["BR", "US", "PT", "ES", "MX"]
    threads = [
        threading.Thread(target=client.fetch_topic_trends, args=("ia", _make_profile(country=c)))
        for c in countries
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert max_active == 1
    assert provider.calls == 5


def test_11_session_reuse_in_pytrends_provider() -> None:
    pt_provider = PytrendsProvider()
    with patch("pytrends.request.TrendReq") as mock_trend_req:
        s1 = pt_provider._get_session("pt-BR")
        s2 = pt_provider._get_session("pt-BR")
        assert s1 is s2
        assert mock_trend_req.call_count == 1


def test_12_failure_does_not_corrupt_valid_cache(tmp_path: Path) -> None:
    db_file = tmp_path / "cache.sqlite"
    cache = TrendsCacheStore(db_path=db_file, ttl_seconds=3600)
    cache.put_valid("ouro", "BR", _sample_series(), "fake_provider", "fake:1.0")

    def _fail(queries, country, language):
        raise TrendsProviderError(TrendsProviderStatus.PROVIDER_ERROR, "Falha simulada")

    # Mesmo com provider falhando, cache válido permanece intacto
    c_fail = GoogleTrendsClient(provider=_FakeProvider(_fail), rate_limiter=TrendsRateLimiter(0.0), cache_store=cache)
    ev, st = c_fail.fetch_topic_trends("ouro", _make_profile("BR"))
    assert ev is not None and st.available
    assert cache.get("ouro", "BR", provider_version="fake:1.0").cache_state == "valid"


def test_13_recovery_after_cooldown_period(tmp_path: Path) -> None:
    limiter = TrendsRateLimiter(min_interval_seconds=0.0, circuit_breaker_cooldown_seconds=1.0)
    past = datetime.now(timezone.utc) - timedelta(seconds=5)
    limiter._circuit_open_until = past
    assert not limiter.is_circuit_open()

    provider = _FakeProvider()
    client = GoogleTrendsClient(provider=provider, rate_limiter=limiter, cache_store=TrendsCacheStore(tmp_path / "c.sqlite"))
    ev, st = client.fetch_topic_trends("dólar", _make_profile("BR"))
    assert ev is not None and st.available
    assert provider.calls == 1


def test_14_engine_and_scoring_compatibility(tmp_path: Path) -> None:
    now = datetime.now(timezone.utc)
    yt_mock = MagicMock()
    yt_mock.search_niche_videos.return_value = (
        [
            YouTubeVideoRecord(
                video_id="v1",
                channel_id="c1",
                channel_title="Canal 1",
                title="Como investir no Tesouro Direto em 2026",
                published_at=now - timedelta(days=2),
                views=50000,
                likes=3000,
                comments=200,
                main_topic="Tesouro Direto",
            ),
            YouTubeVideoRecord(
                video_id="v2",
                channel_id="c2",
                channel_title="Canal 2",
                title="Tesouro Direto vale a pena hoje",
                published_at=now - timedelta(days=3),
                views=40000,
                likes=2500,
                comments=150,
                main_topic="Tesouro Direto",
            ),
        ],
        SourceStatus(source_name="youtube_data_api", available=True, reason="ok"),
    )

    tr_client = GoogleTrendsClient(
        provider=_FakeProvider(),
        rate_limiter=TrendsRateLimiter(min_interval_seconds=0.0),
        cache_store=TrendsCacheStore(tmp_path / "engine_cache.sqlite"),
    )
    engine = TopicIntelligenceEngine(youtube_client=yt_mock, trends_client=tr_client)
    report = engine.select_best_topic(_make_profile("BR"), reference_time=now)

    assert report.chosen_topic is not None
    assert report.final_topic_score is not None
    assert report.blocked_reason is None
    assert OFFICIAL_GOOGLE_TRENDS_API == "UNAVAILABLE"
    assert OfficialGoogleTrendsProvider().check_availability().status_code == "AUTHENTICATION_ERROR"
