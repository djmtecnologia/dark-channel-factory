"""Cliente Google Trends para o Topic Intelligence Engine."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from shared.logger import get_logger
from topic_intelligence.models import (
    ChannelEditorialProfile,
    GoogleTrendsEvidence,
    SourceStatus,
    TrendTrajectory,
)
from topic_intelligence.trends_cache import TrendsCacheStore
from topic_intelligence.trends_provider import (
    GoogleTrendsProvider,
    PytrendsProvider,
    TrendsProviderError,
    TrendsProviderStatus,
)
from topic_intelligence.trends_rate_limiter import TrendsRateLimiter

logger = get_logger(__name__)

_DEFAULT_RATE_LIMITER = TrendsRateLimiter()


def _series_to_evidence(
    query: str,
    country: str,
    language: str,
    raw_series: List[Dict[str, Any]],
    collected_at: datetime,
    geo_relevance: Optional[float] = None,
    related_queries: Optional[List[str]] = None,
    rising_queries: Optional[List[str]] = None,
    source_tag: str = "pytrends",
) -> Optional[GoogleTrendsEvidence]:
    """Constrói GoogleTrendsEvidence a partir de série temporal normalizada (0-100)."""
    if not raw_series:
        return None

    parsed_points: List[Tuple[datetime, float]] = []
    for item in raw_series:
        raw_dt = item.get("date")
        val = item.get("value")
        if raw_dt is None or val is None:
            continue
        try:
            dt = datetime.fromisoformat(str(raw_dt).replace("Z", "+00:00"))
        except ValueError:
            dt = collected_at
        parsed_points.append((dt, float(val)))

    if not parsed_points:
        return None

    parsed_points.sort(key=lambda x: x[0])
    latest_dt = parsed_points[-1][0]
    unavailable: List[str] = []
    metric_origins: Dict[str, str] = {}

    def _window_mean(days: int) -> Optional[float]:
        cutoff = latest_dt - timedelta(days=days)
        vals = [v for dt, v in parsed_points if dt >= cutoff]
        if not vals:
            return None
        return float(sum(vals) / len(vals))

    i7 = _window_mean(7)
    if i7 is None:
        i7 = parsed_points[-1][1]
        metric_origins["interest_7d"] = f"{source_tag}:today_12m:latest_point"
    else:
        metric_origins["interest_7d"] = f"{source_tag}:today_12m:last_7d_mean"

    i30 = _window_mean(30)
    i90 = _window_mean(90)
    i12m = float(sum(v for _, v in parsed_points) / len(parsed_points))

    metric_origins["interest_30d"] = f"{source_tag}:today_12m:last_30d_mean" if i30 is not None else "unavailable"
    metric_origins["interest_90d"] = f"{source_tag}:today_12m:last_90d_mean" if i90 is not None else "unavailable"
    metric_origins["interest_12m"] = f"{source_tag}:today_12m:full_12m_mean"

    if i30 is None:
        unavailable.append("interest_30d")
    if i90 is None:
        unavailable.append("interest_90d")

    growth_pct: Optional[float] = None
    if i7 is not None and i30 is not None and i30 > 0:
        growth_pct = ((i7 - i30) / i30) * 100.0
        metric_origins["growth_pct"] = "computed:same_scale_7d_vs_30d"
    elif i30 is not None and i90 is not None and i90 > 0:
        growth_pct = ((i30 - i90) / i90) * 100.0
        metric_origins["growth_pct"] = "computed:same_scale_30d_vs_90d"
    else:
        unavailable.append("growth_pct")
        metric_origins["growth_pct"] = "unavailable"

    if geo_relevance is not None:
        metric_origins["geo_relevance"] = f"{source_tag}:interest_by_region:mean"
    else:
        unavailable.append("geo_relevance")
        metric_origins["geo_relevance"] = "unavailable"

    seasonality_score: Optional[float] = None
    unavailable.append("seasonality_score")
    metric_origins["seasonality_score"] = "unavailable"

    rel_q = list(related_queries or [])
    ris_q = list(rising_queries or [])
    if not rel_q and not ris_q:
        unavailable.append("related_queries")

    trajectory = classify_trend_trajectory(i7, i30, i90, i12m, growth_pct)

    return GoogleTrendsEvidence(
        query=query,
        country=country,
        language=language,
        collected_at=collected_at,
        interest_7d=i7,
        interest_30d=i30,
        interest_90d=i90,
        interest_12m=i12m,
        growth_pct=growth_pct,
        geo_relevance=geo_relevance,
        seasonality_score=seasonality_score,
        related_queries=rel_q,
        rising_queries=ris_q,
        trajectory=trajectory,
        unavailable_metrics=unavailable,
        raw_series=raw_series,
        metric_origins=metric_origins,
    )


class GoogleTrendsClient:
    """
    Fachada compatível com o TopicIntelligenceEngine.
    Orquestra provider abstrato, rate limiter global e cache SQLite persistente.
    """

    def __init__(
        self,
        provider: Optional[
            Union[GoogleTrendsProvider, Callable[[str, str, str], GoogleTrendsEvidence]]
        ] = None,
        rate_limiter: Optional[TrendsRateLimiter] = None,
        cache_store: Optional[TrendsCacheStore] = None,
        collect_extended_metrics: bool = False,
        use_cache: bool = True,
    ) -> None:
        self._legacy_callable: Optional[Callable[[str, str, str], GoogleTrendsEvidence]] = None
        self._provider: Optional[GoogleTrendsProvider] = None

        if isinstance(provider, GoogleTrendsProvider):
            self._provider = provider
        elif callable(provider):
            self._legacy_callable = provider
        else:
            self._provider = PytrendsProvider()

        self.rate_limiter = rate_limiter or _DEFAULT_RATE_LIMITER
        self.collect_extended_metrics = collect_extended_metrics
        self.cache_store: Optional[TrendsCacheStore] = (
            cache_store if cache_store is not None else (TrendsCacheStore() if use_cache and self._provider else None)
        )

    def check_availability(self) -> SourceStatus:
        if self._legacy_callable is not None:
            return SourceStatus(
                source_name="google_trends",
                available=True,
                reason="ok",
                status_code=TrendsProviderStatus.AVAILABLE.value,
            )
        if self.rate_limiter.is_circuit_open():
            rem = self.rate_limiter.circuit_remaining_seconds()
            return SourceStatus(
                source_name="google_trends",
                available=False,
                reason=f"Circuit breaker ativo após HTTP 429 (aguardar {rem:.0f}s).",
                status_code=TrendsProviderStatus.RATE_LIMITED.value,
            )
        assert self._provider is not None
        return self._provider.check_availability()

    def get_metrics(self) -> Dict[str, Any]:
        return {
            "rate_limiter": self.rate_limiter.get_metrics(),
            "provider": self._provider.get_provider_status() if self._provider else {"provider_name": "legacy_callable"},
        }

    def fetch_topic_trends(
        self,
        query: str,
        profile: ChannelEditorialProfile,
    ) -> Tuple[Optional[GoogleTrendsEvidence], SourceStatus]:
        """Coleta métricas de interesse (7d, 30d, 90d, 12m) com cache, rate limit e circuit breaker."""
        collected_at = datetime.now(timezone.utc)

        if self._legacy_callable is not None:
            try:
                ev = self._legacy_callable(query, profile.country, profile.language)
                return ev, SourceStatus(
                    source_name="google_trends",
                    available=True,
                    reason="ok",
                    last_valid_collection=collected_at.isoformat(),
                    status_code=TrendsProviderStatus.AVAILABLE.value,
                )
            except Exception as exc:
                return None, SourceStatus(
                    source_name="google_trends",
                    available=False,
                    reason=f"Erro no provider Google Trends: {type(exc).__name__}",
                    status_code=TrendsProviderStatus.PROVIDER_ERROR.value,
                )

        assert self._provider is not None
        country = profile.country or "BR"
        language = profile.language or "pt-BR"

        # 1. Verifica cache persistente antes de qualquer chamada HTTP
        if self.cache_store is not None:
            cached = self.cache_store.get(
                term=query,
                country=country,
                timeframe="today 12-m",
                category=0,
                search_type="web",
                provider_version=self._provider.provider_version,
            )
            if cached is not None and cached.cache_state == "valid":
                ev = _series_to_evidence(
                    query=query,
                    country=country,
                    language=language,
                    raw_series=cached.raw_series,
                    collected_at=cached.collected_at,
                    geo_relevance=cached.geo_relevance,
                    related_queries=cached.related_queries,
                    rising_queries=cached.rising_queries,
                    source_tag=f"cache:{cached.source}",
                )
                if ev is not None:
                    return ev, SourceStatus(
                        source_name="google_trends",
                        available=True,
                        reason="ok (cache)",
                        last_valid_collection=cached.collected_at.isoformat(),
                        status_code=TrendsProviderStatus.AVAILABLE.value,
                    )

        # 2. Verifica disponibilidade e circuit breaker
        status = self.check_availability()
        if not status.available:
            return None, status

        # 3. Execução sequencial protegida por lock global e rate limiter
        with self.rate_limiter.lock:
            try:
                self.rate_limiter.wait_for_slot(country=country)
                series_map = self._provider.fetch_interest_over_time(
                    queries=[query],
                    country=country,
                    language=language,
                    timeframe="today 12-m",
                )
                raw_series = series_map.get(query, [])
                if not raw_series:
                    return None, SourceStatus(
                        source_name="google_trends",
                        available=False,
                        reason=f"Google Trends retornou série temporal vazia para '{query}'.",
                        status_code=TrendsProviderStatus.EMPTY_DATA.value,
                    )

                geo_rel: Optional[float] = None
                rel_q: List[str] = []
                ris_q: List[str] = []

                if self.collect_extended_metrics:
                    try:
                        self.rate_limiter.wait_for_slot(country=country)
                        geo_rel = self._provider.fetch_interest_by_region(query, country, language)
                    except TrendsProviderError:
                        geo_rel = None
                    try:
                        self.rate_limiter.wait_for_slot(country=country)
                        rel_q, ris_q = self._provider.fetch_related_queries(query, country, language)
                    except TrendsProviderError:
                        rel_q, ris_q = [], []

                self.rate_limiter.record_success(now=collected_at)

                if self.cache_store is not None:
                    self.cache_store.put_valid(
                        term=query,
                        country=country,
                        raw_series=raw_series,
                        source=self._provider.provider_name,
                        provider_version=self._provider.provider_version,
                        geo_relevance=geo_rel,
                        related_queries=rel_q,
                        rising_queries=ris_q,
                        collected_at=collected_at,
                    )

                ev = _series_to_evidence(
                    query=query,
                    country=country,
                    language=language,
                    raw_series=raw_series,
                    collected_at=collected_at,
                    geo_relevance=geo_rel,
                    related_queries=rel_q,
                    rising_queries=ris_q,
                    source_tag=self._provider.provider_name,
                )
                return ev, SourceStatus(
                    source_name="google_trends",
                    available=True,
                    reason="ok",
                    last_valid_collection=collected_at.isoformat(),
                    status_code=TrendsProviderStatus.AVAILABLE.value,
                )

            except TrendsProviderError as exc:
                is_rl = exc.status == TrendsProviderStatus.RATE_LIMITED
                self.rate_limiter.record_failure(
                    status=exc.status.value,
                    is_rate_limit=is_rl,
                    retry_after=exc.retry_after,
                )
                logger.warning(f"Google Trends failed for '{query}' [{exc.status.value}]: {exc.message}")
                return None, SourceStatus(
                    source_name="google_trends",
                    available=False,
                    reason=exc.message,
                    status_code=exc.status.value,
                )
            except Exception as exc:
                self.rate_limiter.record_failure(status=TrendsProviderStatus.PROVIDER_ERROR.value)
                logger.warning(f"Google Trends unexpected error for '{query}': {type(exc).__name__}: {exc}")
                return None, SourceStatus(
                    source_name="google_trends",
                    available=False,
                    reason=f"Google Trends indisponível: {type(exc).__name__}: {exc}",
                    status_code=TrendsProviderStatus.PROVIDER_ERROR.value,
                )


def classify_trend_trajectory(
    i7: Optional[float],
    i30: Optional[float],
    i90: Optional[float],
    i12m: Optional[float],
    growth_pct: Optional[float],
) -> TrendTrajectory:
    """Classifica a trajetória da tendência sem confundir alta pontual com tendência consolidada."""
    if i7 is None and i30 is None:
        return TrendTrajectory.UNKNOWN
    if growth_pct is not None:
        if growth_pct >= 35.0 and (i30 or 0) >= 25.0:
            return TrendTrajectory.ACCELERATING
        if growth_pct >= 15.0 and (i90 or 0) < 30.0:
            return TrendTrajectory.EMERGING
        if growth_pct <= -15.0:
            return TrendTrajectory.DECLINING
    if i30 is not None and i90 is not None and i30 >= 40.0 and i90 >= 40.0:
        return TrendTrajectory.SUSTAINED
    if i12m is not None and i30 is not None and abs(i30 - i12m) > 25.0:
        return TrendTrajectory.SEASONAL
    return TrendTrajectory.SUSTAINED
