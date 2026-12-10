"""Controle global de frequência, backoff, Retry-After e circuit breaker para Google Trends."""
from __future__ import annotations

import random
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Dict, Optional


class TrendsRateLimiter:
    """
    Rate limiter global compartilhado entre países e candidatos.
    Garante execução sequencial, backoff exponencial com jitter,
    respeito a Retry-After e circuit breaker após HTTP 429.
    """

    def __init__(
        self,
        min_interval_seconds: float = 2.0,
        base_backoff_seconds: float = 5.0,
        max_backoff_seconds: float = 300.0,
        circuit_breaker_cooldown_seconds: float = 900.0,
        jitter_ratio: float = 0.2,
    ) -> None:
        self.min_interval_seconds = max(0.0, min_interval_seconds)
        self.base_backoff_seconds = max(0.1, base_backoff_seconds)
        self.max_backoff_seconds = max(self.base_backoff_seconds, max_backoff_seconds)
        self.circuit_breaker_cooldown_seconds = max(1.0, circuit_breaker_cooldown_seconds)
        self.jitter_ratio = max(0.0, min(1.0, jitter_ratio))

        self._lock = threading.Lock()
        self._last_request_monotonic: Optional[float] = None
        self._consecutive_failures: int = 0
        self._circuit_open_until: Optional[datetime] = None

        self.last_success_at: Optional[datetime] = None
        self.last_failure_at: Optional[datetime] = None
        self.last_error_status: Optional[str] = None
        self.total_requests: int = 0
        self.requests_by_country: Dict[str, int] = {}

    @property
    def lock(self) -> threading.Lock:
        """Lock global para proibir consultas paralelas ao Google Trends."""
        return self._lock

    def is_circuit_open(self, now: Optional[datetime] = None) -> bool:
        now_dt = now or datetime.now(timezone.utc)
        if self._circuit_open_until is None:
            return False
        if now_dt >= self._circuit_open_until:
            self._circuit_open_until = None
            return False
        return True

    def circuit_remaining_seconds(self, now: Optional[datetime] = None) -> float:
        now_dt = now or datetime.now(timezone.utc)
        if self._circuit_open_until is None:
            return 0.0
        remaining = (self._circuit_open_until - now_dt).total_seconds()
        return max(0.0, remaining)

    @staticmethod
    def parse_retry_after(retry_after: Optional[str], now: Optional[datetime] = None) -> Optional[float]:
        if not retry_after:
            return None
        raw = str(retry_after).strip()
        if not raw:
            return None
        try:
            seconds = float(raw)
            return max(0.0, seconds)
        except ValueError:
            pass
        try:
            target = parsedate_to_datetime(raw)
            if target.tzinfo is None:
                target = target.replace(tzinfo=timezone.utc)
            now_dt = now or datetime.now(timezone.utc)
            return max(0.0, (target - now_dt).total_seconds())
        except Exception:
            return None

    def compute_backoff_seconds(self, attempt: int, retry_after: Optional[str] = None) -> float:
        parsed_ra = self.parse_retry_after(retry_after)
        exp = min(self.max_backoff_seconds, self.base_backoff_seconds * (2 ** max(0, attempt)))
        jitter = exp * self.jitter_ratio * random.random()
        computed = exp + jitter
        if parsed_ra is not None:
            return max(computed, parsed_ra)
        return computed

    def wait_for_slot(self, country: str = "") -> None:
        """Aguarda intervalo mínimo sequencial e registra a requisição."""
        if self.is_circuit_open():
            remaining = self.circuit_remaining_seconds()
            raise RuntimeError(f"CIRCUIT_OPEN: Google Trends bloqueado por mais {remaining:.1f}s.")

        if self._last_request_monotonic is not None and self.min_interval_seconds > 0:
            elapsed = time.monotonic() - self._last_request_monotonic
            if elapsed < self.min_interval_seconds:
                time.sleep(self.min_interval_seconds - elapsed)

        self._last_request_monotonic = time.monotonic()
        self.total_requests += 1
        c_key = (country or "UNKNOWN").upper()
        self.requests_by_country[c_key] = self.requests_by_country.get(c_key, 0) + 1

    def record_success(self, now: Optional[datetime] = None) -> None:
        self.last_success_at = now or datetime.now(timezone.utc)
        self._consecutive_failures = 0
        self.last_error_status = None
        self._circuit_open_until = None

    def record_failure(
        self,
        status: str,
        is_rate_limit: bool = False,
        retry_after: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> float:
        now_dt = now or datetime.now(timezone.utc)
        self.last_failure_at = now_dt
        self.last_error_status = status
        self._consecutive_failures += 1

        if is_rate_limit:
            ra_seconds = self.parse_retry_after(retry_after, now=now_dt)
            cooldown = max(self.circuit_breaker_cooldown_seconds, ra_seconds or 0.0)
            self._circuit_open_until = now_dt + timedelta(seconds=cooldown)
            return cooldown

        return self.compute_backoff_seconds(self._consecutive_failures - 1, retry_after=retry_after)

    def get_metrics(self) -> Dict[str, object]:
        return {
            "total_requests": self.total_requests,
            "requests_by_country": dict(self.requests_by_country),
            "last_success_at": self.last_success_at.isoformat() if self.last_success_at else None,
            "last_failure_at": self.last_failure_at.isoformat() if self.last_failure_at else None,
            "last_error_status": self.last_error_status,
            "circuit_open": self.is_circuit_open(),
            "circuit_remaining_seconds": round(self.circuit_remaining_seconds(), 2),
        }
