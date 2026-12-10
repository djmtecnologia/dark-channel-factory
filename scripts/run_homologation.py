"""Script de homologação do Topic Intelligence Engine (offline com mocks e live single-query)."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from topic_intelligence.engine import TopicIntelligenceEngine
from topic_intelligence.history_store import TopicHistoryStore
from topic_intelligence.models import (
    ChannelEditorialProfile,
    SourceStatus,
    YouTubeVideoRecord,
)
from topic_intelligence.trends_cache import TrendsCacheStore
from topic_intelligence.trends_client import GoogleTrendsClient
from topic_intelligence.trends_provider import (
    GoogleTrendsProvider,
    TrendsProviderError,
    TrendsProviderStatus,
    sanitize_response_text,
)
from topic_intelligence.trends_rate_limiter import TrendsRateLimiter


def load_env_file(env_path: Path) -> None:
    """Carrega variáveis do .env na raiz do projeto sem sobrescrever variáveis já definidas."""
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(dotenv_path=env_path, override=False)
        return
    except ImportError:
        pass

    for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def _sample_series(days: int = 30) -> List[Dict[str, Any]]:
    now = datetime.now(timezone.utc)
    return [
        {"date": (now - timedelta(days=days - i)).date().isoformat(), "value": float(40 + (i % 25))}
        for i in range(days)
    ]


class _MockTrendsProvider(GoogleTrendsProvider):
    """Provider simulado para testes offline determinísticos."""

    provider_version = "mock:1.0"

    def __init__(self, fail_with_429: bool = False) -> None:
        self.fail_with_429 = fail_with_429
        self.calls: int = 0

    def get_provider_status(self):
        return TrendsProviderStatus.RATE_LIMITED if self.fail_with_429 else TrendsProviderStatus.AVAILABLE

    def check_availability(self):
        return SourceStatus(
            source_name="mock_provider",
            available=True,
            reason="Mock provider available",
            status_code="AVAILABLE",
        )

    def fetch_interest_over_time(self, *args: Any, **kwargs: Any) -> Dict[str, List[Dict[str, Any]]]:
        self.calls += 1
        if self.fail_with_429:
            raise TrendsProviderError(
                status=TrendsProviderStatus.RATE_LIMITED,
                message="Simulated HTTP 429 Too Many Requests",
                diagnostics={"http_status": 429, "retry_after": "60"},
                retry_after="60",
            )
        queries = kwargs.get("queries") or (args[0] if args else ["inteligencia artificial"])
        if isinstance(queries, str):
            queries = [queries]
        return {q: _sample_series(30) for q in queries}

    def fetch_interest_by_region(self, *args: Any, **kwargs: Any) -> Optional[float]:
        return 78.5

    def fetch_related_queries(self, *args: Any, **kwargs: Any):
        term = kwargs.get("term") or (args[0] if args else "ia")
        return [f"{term} tutorial", f"{term} 2026"], [f"{term} ferramentas"]


class _MockYouTubeClient:
    """Cliente YouTube simulado para teste de integração offline."""

    def __init__(self, available: bool = True) -> None:
        self.available = available
        self.calls = 0

    def search_niche_videos(self, profile: ChannelEditorialProfile):
        self.calls += 1
        if not self.available:
            return [], SourceStatus(
                source_name="youtube",
                available=False,
                reason="Mock YouTube unavailable",
                status_code="UNAVAILABLE",
            )
        now = datetime.now(timezone.utc)
        videos = [
            YouTubeVideoRecord(
                video_id=f"vid_{i}",
                title=f"Inteligência Artificial na Prática {i}",
                channel_id=f"ch_{i}",
                channel_title=f"Canal Tech {i}",
                published_at=now - timedelta(days=i + 1),
                views=50000 + i * 10000,
                likes=3000 + i * 200,
                comments=250 + i * 20,
                duration_seconds=620,
            )
            for i in range(4)
        ]
        return videos, SourceStatus(
            source_name="youtube",
            available=True,
            reason="Mock YouTube OK",
            status_code="AVAILABLE",
        )


def _run_persistence_subprocess_test(tmp_dir: Path) -> Dict[str, Any]:
    """Executa dois subprocessos independentes para validar persistência do cache SQLite."""
    db_path = tmp_dir / "persist_cache.sqlite"
    writer_code = f"""
import sys
sys.path.insert(0, {str(PROJECT_ROOT)!r})
from datetime import datetime, timezone
from topic_intelligence.trends_cache import TrendsCacheStore
store = TrendsCacheStore(db_path={str(db_path)!r}, ttl_seconds=3600)
store.put_valid(
    term="inteligencia artificial",
    country="BR",
    raw_series=[{{"date": "2026-11-30", "value": 75.0}}],
    source="mock",
    provider_version="pytrends:4.9.2",
    geo_relevance=80.0,
    related_queries=["ia"],
    rising_queries=["ia 2026"],
)
print("WRITTEN")
"""
    reader_code = f"""
import sys
sys.path.insert(0, {str(PROJECT_ROOT)!r})
from topic_intelligence.trends_cache import TrendsCacheStore
store = TrendsCacheStore(db_path={str(db_path)!r}, ttl_seconds=3600)
entry = store.get(term="inteligencia artificial", country="BR")
assert entry is not None, "Cache entry missing after restart"
assert entry.cache_state == "valid", f"Unexpected cache_state: {{entry.cache_state}}"
assert len(entry.raw_series) == 1
print("CACHE_HIT_AFTER_RESTART")
"""
    p1 = subprocess.run([sys.executable, "-c", writer_code], capture_output=True, text=True, check=False)
    p2 = subprocess.run([sys.executable, "-c", reader_code], capture_output=True, text=True, check=False)
    passed = (p1.returncode == 0 and "WRITTEN" in p1.stdout) and (
        p2.returncode == 0 and "CACHE_HIT_AFTER_RESTART" in p2.stdout
    )
    return {
        "passed": passed,
        "writer_rc": p1.returncode,
        "reader_rc": p2.returncode,
        "reader_stdout": p2.stdout.strip(),
        "reader_stderr": sanitize_response_text(p2.stderr.strip()),
    }


def run_offline_homologation() -> Dict[str, Any]:
    """Executa bateria completa de testes offline com mocks e zero requisições externas."""
    started = time.monotonic()
    errors: List[Dict[str, Any]] = []
    tests: Dict[str, Any] = {}
    cache_hits = 0
    cache_misses = 0
    cache_expired = 0
    simulated_requests = 0
    requests_avoided = 0

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp_path = Path(tmp)

        # 1. Cache mesmo processo (miss -> hit, zero nova requisição)
        cache_store = TrendsCacheStore(db_path=tmp_path / "same_proc.sqlite", ttl_seconds=3600)
        limiter = TrendsRateLimiter(min_interval_seconds=0.0, circuit_breaker_cooldown_seconds=60.0)
        provider = _MockTrendsProvider()
        client = GoogleTrendsClient(provider=provider, rate_limiter=limiter, cache_store=cache_store, use_cache=True)

        prof_br = ChannelEditorialProfile(
            channel_id="homolog_br",
            channel_name="Homolog BR",
            primary_niche="tecnologia e ia",
            country="BR",
            language="pt-BR",
        )
        ev1, st1 = client.fetch_topic_trends("inteligencia artificial", prof_br)
        if st1.available and ev1 is not None and provider.calls == 1:
            cache_misses += 1
        else:
            errors.append({"test": "cache_same_process_miss", "error": st1.reason})

        ev2, st2 = client.fetch_topic_trends("inteligencia artificial", prof_br)
        if st2.available and ev2 is not None and provider.calls == 1:
            cache_hits += 1
            requests_avoided += 1
        else:
            errors.append({"test": "cache_same_process_hit", "error": f"provider.calls={provider.calls}"})
        simulated_requests += provider.calls
        tests["cache_same_process"] = {"passed": provider.calls == 1 and st1.available and st2.available}

        # 2. Cache expirado
        exp_store = TrendsCacheStore(db_path=tmp_path / "expired.sqlite", ttl_seconds=1)
        exp_store.put_valid(
            term="energia solar",
            country="BR",
            raw_series=_sample_series(10),
            source="mock",
            provider_version="pytrends:4.9.2",
            geo_relevance=65.0,
            related_queries=[],
            rising_queries=[],
            collected_at=datetime.now(timezone.utc) - timedelta(seconds=10),
        )
        exp_entry = exp_store.get("energia solar", "BR")
        exp_ok = exp_entry is not None and exp_entry.cache_state == "expired"
        if exp_ok:
            cache_expired += 1
        else:
            errors.append({"test": "cache_expired", "error": "Expected expired state"})
        tests["cache_expired"] = {"passed": exp_ok}

        # 3. Persistência após reinício do processo
        persist_res = _run_persistence_subprocess_test(tmp_path)
        tests["cache_persistence_restart"] = persist_res
        if persist_res["passed"]:
            cache_hits += 1
            requests_avoided += 1
        else:
            errors.append({"test": "cache_persistence_restart", "error": persist_res.get("reader_stderr", "failed")})

        # 4. Rate limiter & Circuit breaker (HTTP 429 simulado)
        cb_limiter = TrendsRateLimiter(min_interval_seconds=0.0, circuit_breaker_cooldown_seconds=120.0)
        cb_provider = _MockTrendsProvider(fail_with_429=True)
        cb_cache = TrendsCacheStore(db_path=tmp_path / "cb.sqlite", ttl_seconds=3600)
        cb_client = GoogleTrendsClient(provider=cb_provider, rate_limiter=cb_limiter, cache_store=cb_cache, use_cache=True)

        ev_cb1, st_cb1 = cb_client.fetch_topic_trends("financas pessoais", prof_br)
        simulated_requests += cb_provider.calls
        ev_cb2, st_cb2 = cb_client.fetch_topic_trends("investimentos", prof_br)

        cb_ok = (
            (not st_cb1.available)
            and (st_cb1.status_code == "RATE_LIMITED")
            and cb_limiter.is_circuit_open()
            and (not st_cb2.available)
            and (cb_provider.calls == 1)
        )
        tests["circuit_breaker"] = {
            "passed": cb_ok,
            "provider_calls": cb_provider.calls,
            "circuit_open": cb_limiter.is_circuit_open(),
            "remaining_seconds": round(cb_limiter.circuit_remaining_seconds(), 2),
        }
        if not cb_ok:
            errors.append({"test": "circuit_breaker", "error": f"cb_provider.calls={cb_provider.calls}"})

        # 5. Integração completa com TopicIntelligenceEngine
        eng_cache = TrendsCacheStore(db_path=tmp_path / "engine.sqlite", ttl_seconds=3600)
        eng_limiter = TrendsRateLimiter(min_interval_seconds=0.0)
        eng_provider = _MockTrendsProvider(fail_with_429=False)
        eng_trends = GoogleTrendsClient(provider=eng_provider, rate_limiter=eng_limiter, cache_store=eng_cache)
        eng_yt = _MockYouTubeClient(available=True)
        history = TopicHistoryStore(db_path=tmp_path / "history.sqlite")
        engine = TopicIntelligenceEngine(youtube_client=eng_yt, trends_client=eng_trends, history_store=history)

        profile = ChannelEditorialProfile(
            channel_id="homolog_br",
            channel_name="Homolog BR",
            primary_niche="tecnologia e ia",
            country="BR",
            language="pt-BR",
        )
        report = engine.select_best_topic(profile, persist_selection=True)
        simulated_requests += eng_provider.calls
        eng_ok = report.chosen_topic is not None and report.script_brief is not None and len(report.top_5_ranking) >= 1
        tests["engine_integration_available"] = {
            "passed": eng_ok,
            "chosen_topic": report.chosen_topic,
            "candidates_count": len(report.top_5_ranking),
        }
        if not eng_ok:
            errors.append({"test": "engine_integration_available", "error": "No topic selected in mock integration"})

        # 6. Integração com Trends indisponível (RATE_LIMITED) -> não gera score oficial
        fail_provider = _MockTrendsProvider(fail_with_429=True)
        fail_trends = GoogleTrendsClient(
            provider=fail_provider,
            rate_limiter=TrendsRateLimiter(min_interval_seconds=0.0, circuit_breaker_cooldown_seconds=60.0),
            cache_store=TrendsCacheStore(db_path=tmp_path / "fail_eng.sqlite", ttl_seconds=3600),
        )
        fail_yt = _MockYouTubeClient(available=True)
        fail_engine = TopicIntelligenceEngine(youtube_client=fail_yt, trends_client=fail_trends)
        fail_report = fail_engine.select_best_topic(profile, persist_selection=False)
        simulated_requests += fail_provider.calls
        no_score_ok = fail_report.chosen_topic is None and fail_report.blocked_reason is not None and fail_yt.calls == 1
        tests["engine_unavailable_trends_blocks_selection"] = {
            "passed": no_score_ok,
            "chosen_topic": fail_report.chosen_topic,
            "youtube_calls": fail_yt.calls,
            "blocked_reason": fail_report.blocked_reason,
        }
        if not no_score_ok:
            errors.append({"test": "engine_unavailable_trends_blocks_selection", "error": "Expected blocked selection"})

    all_passed = all(bool(t.get("passed")) for t in tests.values())
    duration = round(time.monotonic() - started, 3)

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "mode": "offline",
        "country": "BR",
        "term": "inteligencia artificial",
        "source": "mock_provider",
        "youtube_api_key_configured": bool(os.getenv("YOUTUBE_API_KEY", "").strip()),
        "requests": {
            "real_requests": 0,
            "simulated_requests": simulated_requests,
            "requests_avoided_by_cache": requests_avoided,
        },
        "cache": {
            "hits": cache_hits,
            "misses": cache_misses,
            "expired": cache_expired,
            "persistence_after_restart": tests["cache_persistence_restart"]["passed"],
        },
        "duration_seconds": duration,
        "circuit_breaker": {
            "open": tests["circuit_breaker"]["circuit_open"],
            "remaining_seconds": tests["circuit_breaker"]["remaining_seconds"],
            "last_error_status": "RATE_LIMITED",
        },
        "result": {
            "status": "PASSED" if all_passed else "FAILED",
            "tests": tests,
        },
        "errors": errors,
    }


def run_live_homologation(country: str, term: str) -> Dict[str, Any]:
    """Executa uma única consulta real ao Google Trends (sem loop multinacional)."""
    started = time.monotonic()
    errors: List[Dict[str, Any]] = []
    cache_store = TrendsCacheStore(db_path=PROJECT_ROOT / "data" / "trends_cache.sqlite", ttl_seconds=21600)
    rate_limiter = TrendsRateLimiter()
    client = GoogleTrendsClient(rate_limiter=rate_limiter, cache_store=cache_store, use_cache=True)

    language = "pt-BR" if country.upper() == "BR" else "en-US"
    profile = ChannelEditorialProfile(
        channel_id=f"homolog_{country.lower()}",
        channel_name=f"Homolog {country.upper()}",
        primary_niche=term,
        country=country.upper(),
        language=language,
    )
    evidence, status = client.fetch_topic_trends(topic=term, profile=profile)
    metrics = client.get_metrics()

    if not status.available:
        errors.append(
            {
                "status_code": status.status_code,
                "reason": sanitize_response_text(status.reason),
            }
        )

    duration = round(time.monotonic() - started, 3)
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "mode": "live",
        "country": country.upper(),
        "term": term,
        "source": status.source_name,
        "youtube_api_key_configured": bool(os.getenv("YOUTUBE_API_KEY", "").strip()),
        "requests": {
            "real_requests": metrics.get("rate_limiter", {}).get("total_requests", 0),
            "simulated_requests": 0,
            "requests_avoided_by_cache": metrics.get("cache_hits", 0),
        },
        "cache": {
            "hits": metrics.get("cache_hits", 0),
            "misses": metrics.get("cache_misses", 0),
            "expired": metrics.get("cache_expired", 0),
        },
        "duration_seconds": duration,
        "circuit_breaker": {
            "open": rate_limiter.is_circuit_open(),
            "remaining_seconds": round(rate_limiter.circuit_remaining_seconds(), 2),
            "last_error_status": rate_limiter.last_error_status,
        },
        "result": {
            "status": "AVAILABLE" if status.available and evidence is not None else status.status_code,
            "available": status.available,
            "reason": sanitize_response_text(status.reason),
        },
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="DCF Homologation Runner")
    parser.add_argument("--mode", choices=["offline", "live"], default="offline")
    parser.add_argument("--country", default="BR")
    parser.add_argument("--term", default="inteligencia artificial")
    parser.add_argument("--output", default=str(PROJECT_ROOT / "homologation_results.json"))
    args = parser.parse_args()

    load_env_file(PROJECT_ROOT / ".env")

    if args.mode == "offline":
        report = run_offline_homologation()
        exit_code = 0 if report["result"]["status"] == "PASSED" else 1
    else:
        report = run_live_homologation(country=args.country, term=args.term)
        exit_code = 0 if report["result"]["available"] else 1

    out_path = Path(args.output)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Homologation mode={args.mode} status={report['result']['status']} -> {out_path}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
