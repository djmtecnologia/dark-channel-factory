"""Abstração de providers do Google Trends para o Topic Intelligence Engine."""
from __future__ import annotations

import re
import traceback
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from shared.logger import get_logger
from topic_intelligence.models import SourceStatus

logger = get_logger(__name__)

# Status oficial da Google Trends API (alpha fechada: https://developers.google.com/search/apis/trends)
OFFICIAL_GOOGLE_TRENDS_API = "UNAVAILABLE"


class TrendsProviderStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    RATE_LIMITED = "RATE_LIMITED"
    PROVIDER_ERROR = "PROVIDER_ERROR"
    AUTHENTICATION_ERROR = "AUTHENTICATION_ERROR"
    INVALID_RESPONSE = "INVALID_RESPONSE"
    EMPTY_DATA = "EMPTY_DATA"
    UNAVAILABLE = "UNAVAILABLE"


def sanitize_response_text(text: Optional[str], max_len: int = 400) -> str:
    """Remove cookies, tokens e informações sensíveis antes de registrar resposta HTTP."""
    if not text:
        return ""
    cleaned = re.sub(r"(?i)(cookie|set-cookie|authorization|token|nid|sid|hsid|ssid)=[^;\s&\"']+", r"\1=[REDACTED]", text)
    cleaned = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9\-_\.]+", r"\1[REDACTED]", cleaned)
    return cleaned[:max_len]


def extract_error_diagnostics(exc: BaseException) -> Dict[str, Any]:
    """Captura traceback integral (arquivo, linha, método, tipo do objeto e resposta HTTP sanitizada)."""
    tb = traceback.extract_tb(exc.__traceback__)
    last_frame = tb[-1] if tb else None
    resp = getattr(exc, "response", None)
    http_status = getattr(resp, "status_code", None) if resp is not None else None
    headers = getattr(resp, "headers", {}) if resp is not None else {}
    retry_after = headers.get("Retry-After") if hasattr(headers, "get") else None
    raw_body = getattr(resp, "text", None) if resp is not None else None

    return {
        "exception_type": type(exc).__name__,
        "exception_message": str(exc),
        "file": last_frame.filename if last_frame else None,
        "line": last_frame.lineno if last_frame else None,
        "method": last_frame.name if last_frame else None,
        "traceback": traceback.format_exc(),
        "http_status": http_status,
        "retry_after": retry_after,
        "sanitized_body": sanitize_response_text(raw_body),
    }


class TrendsProviderError(RuntimeError):
    """Erro estruturado de provider Google Trends com rastreabilidade completa."""

    def __init__(
        self,
        status: TrendsProviderStatus,
        message: str,
        diagnostics: Optional[Dict[str, Any]] = None,
        retry_after: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.diagnostics = diagnostics or {}
        self.retry_after = retry_after


class GoogleTrendsProvider(ABC):
    """Contrato abstrato para providers de Google Trends."""

    provider_name: str = "base"
    provider_version: str = "1.0"

    @abstractmethod
    def check_availability(self) -> SourceStatus:
        """Verifica se o provider está disponível e configurado."""

    @abstractmethod
    def fetch_interest_over_time(
        self,
        queries: List[str],
        country: str,
        language: str,
        timeframe: str = "today 12-m",
        cat: int = 0,
        gprop: str = "",
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Retorna série temporal por termo: {query: [{date, value}, ...]}."""

    @abstractmethod
    def fetch_interest_by_region(
        self,
        query: str,
        country: str,
        language: str,
        timeframe: str = "today 12-m",
        cat: int = 0,
        gprop: str = "",
    ) -> Optional[float]:
        """Retorna relevância geográfica agregada para o termo, ou None."""

    @abstractmethod
    def fetch_related_queries(
        self,
        query: str,
        country: str,
        language: str,
        timeframe: str = "today 12-m",
        cat: int = 0,
        gprop: str = "",
    ) -> Tuple[List[str], List[str]]:
        """Retorna (top_queries, rising_queries)."""

    @abstractmethod
    def get_provider_status(self) -> Dict[str, Any]:
        """Retorna estado atual e metadados do provider."""


class PytrendsProvider(GoogleTrendsProvider):
    """Implementação baseada em pytrends com reutilização de sessão e diagnóstico integral."""

    provider_name = "pytrends"

    def __init__(self, timeout: Tuple[int, int] = (10, 25)) -> None:
        self.timeout = timeout
        self._sessions: Dict[str, Any] = {}
        self._last_status: TrendsProviderStatus = TrendsProviderStatus.AVAILABLE
        self._last_error: Optional[str] = None
        try:
            from importlib.metadata import version
            self.provider_version = f"pytrends:{version('pytrends')}"
        except Exception:
            self.provider_version = "pytrends:unknown"

    def check_availability(self) -> SourceStatus:
        try:
            import pytrends  # noqa: F401
            return SourceStatus(
                source_name="google_trends",
                available=True,
                reason="ok",
                status_code=TrendsProviderStatus.AVAILABLE.value,
            )
        except ImportError:
            self._last_status = TrendsProviderStatus.UNAVAILABLE
            return SourceStatus(
                source_name="google_trends",
                available=False,
                reason="Biblioteca pytrends não instalada no ambiente.",
                required_credentials=["pytrends (pip install pytrends)"],
                status_code=TrendsProviderStatus.UNAVAILABLE.value,
            )

    def _get_session(self, language: str) -> Any:
        hl = language or "pt-BR"
        if hl not in self._sessions:
            from pytrends.request import TrendReq
            self._sessions[hl] = TrendReq(hl=hl, tz=0, timeout=self.timeout)
        return self._sessions[hl]

    def _handle_exception(self, exc: BaseException, context: str) -> TrendsProviderError:
        diag = extract_error_diagnostics(exc)
        exc_name = type(exc).__name__
        http_status = diag.get("http_status")
        retry_after = diag.get("retry_after")

        if http_status == 429 or "TooManyRequestsError" in exc_name or "429" in str(exc):
            status = TrendsProviderStatus.RATE_LIMITED
            msg = f"HTTP 429 Rate Limited em {context}."
        elif isinstance(exc, AttributeError):
            status = TrendsProviderStatus.PROVIDER_ERROR
            msg = (
                f"AttributeError em {context} ({diag.get('file')}:{diag.get('line')} "
                f"em {diag.get('method')}): {exc}"
            )
            logger.error(f"{msg}\n{diag.get('traceback')}")
        elif http_status is not None and http_status >= 400:
            status = TrendsProviderStatus.INVALID_RESPONSE
            msg = f"Resposta HTTP inválida ({http_status}) em {context}: {exc_name}"
        else:
            status = TrendsProviderStatus.PROVIDER_ERROR
            msg = f"Erro no provider pytrends em {context}: {exc_name}: {exc}"

        self._last_status = status
        self._last_error = msg
        return TrendsProviderError(status=status, message=msg, diagnostics=diag, retry_after=retry_after)

    def fetch_interest_over_time(
        self,
        queries: List[str],
        country: str,
        language: str,
        timeframe: str = "today 12-m",
        cat: int = 0,
        gprop: str = "",
    ) -> Dict[str, List[Dict[str, Any]]]:
        clean_queries = [q.strip() for q in queries if q and q.strip()][:5]
        if not clean_queries:
            return {}
        try:
            pt = self._get_session(language)
            pt.build_payload(clean_queries, cat=cat, timeframe=timeframe, geo=country or "BR", gprop=gprop)
            df = pt.interest_over_time()
            if df is None or getattr(df, "empty", True):
                self._last_status = TrendsProviderStatus.EMPTY_DATA
                return {}

            result: Dict[str, List[Dict[str, Any]]] = {}
            for q in clean_queries:
                if q not in df.columns:
                    continue
                series = df[q].dropna()
                if series.empty:
                    continue
                result[q] = [
                    {
                        "date": idx.isoformat() if hasattr(idx, "isoformat") else str(idx),
                        "value": float(val),
                    }
                    for idx, val in series.items()
                ]
            if not result:
                self._last_status = TrendsProviderStatus.EMPTY_DATA
            else:
                self._last_status = TrendsProviderStatus.AVAILABLE
                self._last_error = None
            return result
        except TrendsProviderError:
            raise
        except Exception as exc:
            raise self._handle_exception(exc, "fetch_interest_over_time") from exc

    def fetch_interest_by_region(
        self,
        query: str,
        country: str,
        language: str,
        timeframe: str = "today 12-m",
        cat: int = 0,
        gprop: str = "",
    ) -> Optional[float]:
        try:
            pt = self._get_session(language)
            pt.build_payload([query], cat=cat, timeframe=timeframe, geo=country or "BR", gprop=gprop)
            geo_df = pt.interest_by_region(resolution="REGION", inc_low_vol=True)
            if geo_df is None or getattr(geo_df, "empty", True) or query not in geo_df.columns:
                return None
            vals = geo_df[query].dropna()
            if vals.empty or float(vals.max()) <= 0:
                return None
            return float(vals.mean())
        except Exception as exc:
            raise self._handle_exception(exc, "fetch_interest_by_region") from exc

    def fetch_related_queries(
        self,
        query: str,
        country: str,
        language: str,
        timeframe: str = "today 12-m",
        cat: int = 0,
        gprop: str = "",
    ) -> Tuple[List[str], List[str]]:
        try:
            pt = self._get_session(language)
            pt.build_payload([query], cat=cat, timeframe=timeframe, geo=country or "BR", gprop=gprop)
            raw_rel = pt.related_queries()
            if not isinstance(raw_rel, dict):
                return [], []
            rel = raw_rel.get(query) or {}
            top_list: List[str] = []
            rising_list: List[str] = []
            top_df = rel.get("top")
            rising_df = rel.get("rising")
            if top_df is not None and not getattr(top_df, "empty", True):
                top_list = top_df.head(5)["query"].tolist()
            if rising_df is not None and not getattr(rising_df, "empty", True):
                rising_list = rising_df.head(5)["query"].tolist()
            return top_list, rising_list
        except Exception as exc:
            raise self._handle_exception(exc, "fetch_related_queries") from exc

    def get_provider_status(self) -> Dict[str, Any]:
        return {
            "provider_name": self.provider_name,
            "provider_version": self.provider_version,
            "status": self._last_status.value,
            "last_error": self._last_error,
            "active_sessions": list(self._sessions.keys()),
            "official_api_status": OFFICIAL_GOOGLE_TRENDS_API,
        }


class OfficialGoogleTrendsProvider(GoogleTrendsProvider):
    """
    Placeholder arquitetural para a Google Trends API oficial (programa alpha).
    Documentação: https://developers.google.com/search/apis/trends
    Não simula respostas quando não há credencial/autorização.
    """

    provider_name = "official_google_trends_api"
    provider_version = "official_alpha:unavailable"

    def __init__(self, api_key: Optional[str] = None) -> None:
        self.api_key = api_key

    def check_availability(self) -> SourceStatus:
        return SourceStatus(
            source_name="google_trends",
            available=False,
            reason=f"OFFICIAL_GOOGLE_TRENDS_API = {OFFICIAL_GOOGLE_TRENDS_API} (acesso alpha não autorizado/configurado).",
            required_credentials=["GOOGLE_TRENDS_OFFICIAL_API_KEY (Alpha Program)"],
            status_code=TrendsProviderStatus.AUTHENTICATION_ERROR.value,
        )

    def fetch_interest_over_time(self, queries: List[str], country: str, language: str, timeframe: str = "today 12-m", cat: int = 0, gprop: str = "") -> Dict[str, List[Dict[str, Any]]]:
        raise TrendsProviderError(
            status=TrendsProviderStatus.AUTHENTICATION_ERROR,
            message=f"OFFICIAL_GOOGLE_TRENDS_API = {OFFICIAL_GOOGLE_TRENDS_API}",
        )

    def fetch_interest_by_region(self, query: str, country: str, language: str, timeframe: str = "today 12-m", cat: int = 0, gprop: str = "") -> Optional[float]:
        raise TrendsProviderError(
            status=TrendsProviderStatus.AUTHENTICATION_ERROR,
            message=f"OFFICIAL_GOOGLE_TRENDS_API = {OFFICIAL_GOOGLE_TRENDS_API}",
        )

    def fetch_related_queries(self, query: str, country: str, language: str, timeframe: str = "today 12-m", cat: int = 0, gprop: str = "") -> Tuple[List[str], List[str]]:
        raise TrendsProviderError(
            status=TrendsProviderStatus.AUTHENTICATION_ERROR,
            message=f"OFFICIAL_GOOGLE_TRENDS_API = {OFFICIAL_GOOGLE_TRENDS_API}",
        )

    def get_provider_status(self) -> Dict[str, Any]:
        return {
            "provider_name": self.provider_name,
            "provider_version": self.provider_version,
            "status": TrendsProviderStatus.AUTHENTICATION_ERROR.value,
            "official_api_status": OFFICIAL_GOOGLE_TRENDS_API,
        }


class ManualImportTrendsProvider(GoogleTrendsProvider):
    """Provider para importação manual de séries do Google Trends previamente exportadas."""

    provider_name = "manual_import"
    provider_version = "manual:1.0"

    def __init__(self, imported_data: Optional[Dict[str, Dict[str, Any]]] = None) -> None:
        self._data = imported_data or {}

    def check_availability(self) -> SourceStatus:
        return SourceStatus(
            source_name="google_trends",
            available=bool(self._data),
            reason="ok" if self._data else "Nenhum dado manual importado.",
            status_code=TrendsProviderStatus.AVAILABLE.value if self._data else TrendsProviderStatus.EMPTY_DATA.value,
        )

    def fetch_interest_over_time(self, queries: List[str], country: str, language: str, timeframe: str = "today 12-m", cat: int = 0, gprop: str = "") -> Dict[str, List[Dict[str, Any]]]:
        out: Dict[str, List[Dict[str, Any]]] = {}
        for q in queries:
            entry = self._data.get(q)
            if entry and entry.get("raw_series"):
                out[q] = entry["raw_series"]
        return out

    def fetch_interest_by_region(self, query: str, country: str, language: str, timeframe: str = "today 12-m", cat: int = 0, gprop: str = "") -> Optional[float]:
        return (self._data.get(query) or {}).get("geo_relevance")

    def fetch_related_queries(self, query: str, country: str, language: str, timeframe: str = "today 12-m", cat: int = 0, gprop: str = "") -> Tuple[List[str], List[str]]:
        entry = self._data.get(query) or {}
        return entry.get("related_queries", []), entry.get("rising_queries", [])

    def get_provider_status(self) -> Dict[str, Any]:
        return {
            "provider_name": self.provider_name,
            "provider_version": self.provider_version,
            "status": TrendsProviderStatus.AVAILABLE.value if self._data else TrendsProviderStatus.EMPTY_DATA.value,
            "imported_terms": len(self._data),
        }
