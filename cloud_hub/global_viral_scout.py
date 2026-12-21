"""Global Viral Scout — Sprint 1 mínima (modo sombra).

Ancora no ``topic_intelligence`` existente e no banco do ``cloud_hub``
(fluxo B). Não cria arquitetura nova, não reativa workers RQ, não produz
nem publica vídeo e não substitui a fonte de temas em produção: apenas
coleta candidatos elegíveis, registra ausências e expõe ranking para
decisão humana.

Regras duras (sem redução silenciosa):
- janela: publicado em ``[agora - window_days, agora]`` (borda inclusiva);
- views: estritamente ``> min_views`` (1.000.000 exato NÃO é elegível);
- compatibilidade de nicho/idioma conforme o perfil do canal;
- ``regionCode`` é país-alvo da busca, NUNCA "país de origem" do vídeo;
- somente YouTube Data API v3 oficial; sem scraping/download/transcrição.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import time
import unicodedata
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import (
    BigInteger, Boolean, Column, DateTime, Float, Index, Integer, MetaData,
    String, Table, Text, UniqueConstraint, create_engine, delete, inspect,
    or_, select,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.engine import Engine

# Mesma base oficial usada por topic_intelligence/youtube_client.py.
# (Sem importar o pacote topic_intelligence aqui: o __init__ dele carrega o
# engine completo, e migration/painel precisam de import leve.)
YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"


_DURATION_RE = re.compile(
    r"^P(?:(\d+)W)?(?:(\d+)D)?"
    r"(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$")


def _parse_iso8601_duration(duration_str: str) -> Optional[int]:
    """Converte duração ISO 8601 (ex: PT12M30S, P1DT2H) em segundos.

    Retorna None para formato inválido/vazio (ex: "PT", "P", lixo)."""
    if not isinstance(duration_str, str) or not duration_str:
        return None
    match = _DURATION_RE.match(duration_str.strip())
    if not match or not any(match.groups()):
        return None
    if "T" in duration_str and not any(match.groups()[2:]):
        return None
    weeks, days, hours, minutes, seconds = match.groups()
    total = (int(weeks or 0) * 7 * 86400 + int(days or 0) * 86400
             + int(hours or 0) * 3600 + int(minutes or 0) * 60
             + float(seconds or 0))
    return int(total)

# --------------------------------------------------------------------------
# Perfil de monitoramento
# --------------------------------------------------------------------------

@dataclass
class MonitoringProfile:
    """Configuração por canal. Default Sprint 1: US @AIBusinessUS (ativo).

    Países US/GB/CA são default alterável por Derik (mercados em inglês).
    Os demais canais existem como template inativo (``active=False``).
    """
    profile_key: str = "us_aibusinessus"
    channel_handle: str = "@AIBusinessUS"
    channel_name: str = "AI Business US"
    language: str = "en"
    niche: str = "AI business"
    sub_niches: List[str] = field(default_factory=lambda: [
        "AI tools for business", "AI automation", "make money with AI",
    ])
    # Keywords diversas (correção pós-1ª execução live, 2026-12-12): a
    # query única "AI business" ocupava as 2 páginas e o teto de
    # candidatos, e as demais keywords nunca rodavam. Com a alocação por
    # país (ver GlobalViralScout._plan_keywords), 6 keywords x 3 países
    # x 1 página = 18 buscas = orçamento da execução.
    primary_keywords: List[str] = field(default_factory=lambda: [
        "AI business", "make money with AI", "AI agents business",
        "AI side hustle", "AI automation business", "Claude AI business",
    ])
    secondary_keywords: List[str] = field(default_factory=lambda: [
        "AI tools", "AI automation", "ChatGPT",
        "artificial intelligence", "AI agents", "AI tools for business",
    ])
    exclusion_keywords: List[str] = field(default_factory=list)
    target_countries: List[str] = field(default_factory=lambda: ["US", "GB", "CA"])
    window_days: int = 90
    min_views: int = 1_000_000
    max_eligible_per_country: int = 20
    # 300 = 6 keywords x 50 resultados/país na alocação default; o teto
    # antigo (100) era atingido pela 1ª keyword e matava a diversidade.
    max_candidates_per_country: int = 300
    # Versão do default de config: seed só atualiza perfil salvo se ele
    # ainda for exatamente o default antigo (v1); customização de Derik
    # nunca é sobrescrita.
    config_version: int = 2
    max_pages_per_keyword: int = 2
    search_page_size: int = 50
    frequency_hours: int = 24
    # Orçamento de quota (conservador; teto real search.list = 100/dia/projeto)
    run_search_budget: int = 18
    daily_search_cap: int = 30
    run_units_budget: int = 100
    daily_units_cap: int = 1_000
    cache_ttl_hours: int = 6
    retention_days: int = 30
    active: bool = True

    @staticmethod
    def _dedup_keywords(keywords: Sequence[str]) -> List[str]:
        """Dedup case/espaço-insensível preservando a 1ª forma e a ordem:
        a mesma query nunca roda duas vezes na mesma execução/país."""
        seen, out = set(), []
        for kw in keywords:
            if not isinstance(kw, str):
                continue
            k = re.sub(r"\s+", " ", kw).strip()
            # Chave sem acentos: "Inteligência Artificial" e
            # "inteligencia artificial" são a mesma query p/ quota.
            key = "".join(c for c in unicodedata.normalize("NFKD", k.casefold())
                          if not unicodedata.combining(c))
            if k and key not in seen:
                seen.add(key); out.append(k)
        return out

    def keywords(self) -> List[str]:
        return self._dedup_keywords(
            list(self.primary_keywords) + list(self.secondary_keywords))

    def search_keywords(self) -> List[str]:
        """Só primárias vão para search.list (quota); secundárias servem
        à compatibilidade de nicho na avaliação local."""
        return self._dedup_keywords(self.primary_keywords)

    def validate(self) -> "MonitoringProfile":
        """Valida e normaliza o perfil. Impede baixar silenciosamente as
        regras duras por config: janela <= 90d, limiar >= 1.000.000,
        elegíveis <= 20/país, teto diário de busca <= 100 (quota real),
        retenção <= 30 dias (política YouTube)."""
        def _int(name, value, lo, hi):
            if isinstance(value, bool) or not isinstance(value, int) \
                    or not lo <= value <= hi:
                raise ValueError(f"{name} inválido: {value!r} (esperado {lo}..{hi})")
            return value
        def _str_list(name, value, allow_empty=False):
            if not isinstance(value, list) or \
                    any(not isinstance(x, str) or not x.strip() for x in value) or \
                    (not value and not allow_empty):
                raise ValueError(f"{name} inválido: {value!r}")
            return [x.strip() for x in value]
        if not re.fullmatch(r"[a-z0-9_\-]{1,64}", self.profile_key or ""):
            raise ValueError(f"profile_key inválido: {self.profile_key!r}")
        self.language = (self.language or "").strip().lower()
        if not re.fullmatch(r"[a-z]{2,3}(-[a-z0-9]+)?", self.language):
            raise ValueError(f"language inválido: {self.language!r}")
        countries = _str_list("target_countries", self.target_countries)
        countries = list(dict.fromkeys(c.upper() for c in countries))
        if any(not re.fullmatch(r"[A-Z]{2}", c) for c in countries):
            raise ValueError(f"target_countries inválido: {self.target_countries!r}")
        self.target_countries = countries
        self.primary_keywords = _str_list("primary_keywords", self.primary_keywords)
        self.secondary_keywords = _str_list(
            "secondary_keywords", self.secondary_keywords, allow_empty=True)
        self.exclusion_keywords = _str_list(
            "exclusion_keywords", self.exclusion_keywords, allow_empty=True)
        self.sub_niches = _str_list("sub_niches", self.sub_niches, allow_empty=True)
        _int("window_days", self.window_days, 1, 90)
        _int("min_views", self.min_views, 1_000_000, 10**12)
        _int("max_eligible_per_country", self.max_eligible_per_country, 1, 20)
        _int("max_candidates_per_country", self.max_candidates_per_country,
             self.max_eligible_per_country, 500)
        _int("max_pages_per_keyword", self.max_pages_per_keyword, 1, 10)
        _int("search_page_size", self.search_page_size, 1, 50)
        _int("frequency_hours", self.frequency_hours, 1, 24 * 30)
        _int("run_search_budget", self.run_search_budget, 0, 100)
        _int("daily_search_cap", self.daily_search_cap, 0, 100)
        _int("run_units_budget", self.run_units_budget, 0, 10_000)
        _int("daily_units_cap", self.daily_units_cap, 0, 10_000)
        _int("cache_ttl_hours", self.cache_ttl_hours, 0, 24 * 30)
        _int("retention_days", self.retention_days, 1, 30)
        _int("config_version", self.config_version, 1, 100)
        if not isinstance(self.active, bool):
            raise ValueError(f"active inválido: {self.active!r}")
        return self

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MonitoringProfile":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        clean = {k: v for k, v in (data or {}).items() if k in known}
        if clean and "config_version" not in clean:
            clean["config_version"] = 1  # config salva antes do versionamento
        return cls(**clean)


def legacy_default_us_profile() -> MonitoringProfile:
    """Default US da Sprint 1 (v1), como ficou salvo no banco de Derik
    após a 1ª execução live. O seed compara o perfil salvo com este
    snapshot: só atualiza para o default novo se for idêntico (ou seja,
    nunca foi customizado)."""
    return MonitoringProfile(
        primary_keywords=["AI business", "AI tools", "AI automation"],
        secondary_keywords=["ChatGPT", "artificial intelligence",
                            "AI agents", "make money with AI"],
        max_candidates_per_country=100, config_version=1)


def default_profiles() -> List[MonitoringProfile]:
    """1 canal ativo (US) + templates inativos dos outros 3 canais."""
    us = MonitoringProfile()
    templates = [
        MonitoringProfile(
            profile_key="de_kibusiness", channel_handle="@KIBusiness-AL",
            channel_name="KI Business", language="de", niche="KI Business",
            sub_niches=[], primary_keywords=["KI Business", "KI Tools"],
            secondary_keywords=["künstliche Intelligenz", "ChatGPT"],
            target_countries=["DE", "AT", "CH"], active=False),
        MonitoringProfile(
            profile_key="es_negociosconia", channel_handle="@NegociosconIA-ES",
            channel_name="Negocios con IA", language="es", niche="negocios con IA",
            sub_niches=[], primary_keywords=["negocios con IA", "herramientas IA"],
            secondary_keywords=["inteligencia artificial", "ChatGPT"],
            target_countries=["ES", "MX", "AR"], active=False),
        MonitoringProfile(
            profile_key="fr_secretsargentia", channel_handle="@SecretsArgentIA",
            channel_name="Secrets Argent IA", language="fr", niche="business IA",
            sub_niches=[], primary_keywords=["business IA", "outils IA"],
            secondary_keywords=["intelligence artificielle", "ChatGPT"],
            target_countries=["FR", "BE", "CA"], active=False),
    ]
    return [us] + templates


# --------------------------------------------------------------------------
# Schema (aditivo, reversível) — tabelas gvs_*
# --------------------------------------------------------------------------

metadata = MetaData()

gvs_profiles = Table(
    "gvs_profiles", metadata,
    Column("profile_key", String(64), primary_key=True),
    Column("channel_handle", String(128)),
    Column("active", Boolean, default=False, index=True),
    Column("config_json", Text, nullable=False),
    Column("updated_at", DateTime(timezone=True)),
)
gvs_runs = Table(
    "gvs_runs", metadata,
    Column("id", String(36), primary_key=True),
    Column("profile_key", String(64), index=True),
    Column("mode", String(16)),  # live | dry_run
    Column("status", String(32), index=True),  # running|completed|partial|stopped_quota|stopped_auth|failed
    Column("started_at", DateTime(timezone=True), index=True),
    Column("finished_at", DateTime(timezone=True)),
    Column("quota_search_calls", Integer, default=0),
    Column("quota_units", Integer, default=0),
    Column("error", Text),
    Column("config_json", Text),
)
gvs_country_results = Table(
    "gvs_country_results", metadata,
    Column("id", String(36), primary_key=True),
    Column("run_id", String(36), index=True),
    Column("profile_key", String(64), index=True),
    Column("target_country", String(2), index=True),
    Column("candidates_found", Integer, default=0),
    Column("candidates_evaluated", Integer, default=0),
    Column("eligible_count", Integer, default=0),
    Column("absence", Boolean, default=False),
    Column("reason", Text),
    Column("queries_json", Text),
    Column("window_days", Integer),
    Column("min_views", Integer),
    Column("collected_at", DateTime(timezone=True)),
    UniqueConstraint("run_id", "target_country", name="uq_gvs_country_run"),
)
gvs_videos = Table(
    "gvs_videos", metadata,
    Column("id", String(36), primary_key=True),
    Column("profile_key", String(64), index=True),
    Column("video_id", String(32), index=True),
    Column("target_country", String(2), index=True),
    Column("title", Text),
    Column("channel_id", String(64)),
    Column("channel_title", Text),
    Column("published_at", DateTime(timezone=True), index=True),
    Column("views", BigInteger),
    Column("likes", BigInteger),
    Column("comments", BigInteger),
    Column("duration_seconds", Integer),
    Column("declared_language", String(16)),
    Column("url", String(255)),
    # Sprint 2: URL oficial da thumbnail (snippet.thumbnails) p/ análise
    # visual privada; nunca republicar a imagem de terceiro.
    Column("thumbnail_url", Text),
    Column("query_keyword", Text),
    Column("eligible", Boolean, default=False, index=True),
    Column("ineligibility_reasons", Text),
    Column("score", Float, index=True),
    Column("score_components_json", Text),
    # Sanidade de engajamento (correção 2026-12-12): flag/motivo/ratios
    # persistidos para o painel mostrar o sinal; vídeo anômalo continua
    # elegível, só é sinalizado e rebaixado no ranking.
    Column("suspicious_low_engagement", Boolean, default=False, index=True),
    Column("engagement_flag", String(64)),
    Column("engagement_flag_reason", Text),
    Column("likes_ratio", Float),
    Column("comments_ratio", Float),
    Column("first_seen_at", DateTime(timezone=True)),
    Column("last_seen_at", DateTime(timezone=True), index=True),
    UniqueConstraint("profile_key", "video_id", "target_country", name="uq_gvs_video"),
)
gvs_snapshots = Table(
    "gvs_snapshots", metadata,
    Column("id", String(36), primary_key=True),
    Column("run_id", String(36), index=True),
    Column("profile_key", String(64), index=True),
    Column("video_id", String(32), index=True),
    Column("target_country", String(2)),
    Column("collected_at", DateTime(timezone=True), index=True),
    Column("views", BigInteger), Column("likes", BigInteger), Column("comments", BigInteger),
    Column("score", Float),
    UniqueConstraint("run_id", "profile_key", "video_id", "target_country",
                     name="uq_gvs_snapshot_run"),
)
gvs_quota_ledger = Table(
    "gvs_quota_ledger", metadata,
    Column("id", String(36), primary_key=True),
    Column("quota_day", String(10), index=True),  # data America/Los_Angeles (reset PT)
    Column("method", String(32), index=True),
    Column("calls", Integer, default=0),
    Column("units", Integer, default=0),
    Column("updated_at", DateTime(timezone=True)),
    UniqueConstraint("quota_day", "method", name="uq_gvs_quota_day_method"),
)
gvs_api_cache = Table(
    "gvs_api_cache", metadata,
    Column("cache_key", String(64), primary_key=True),
    Column("method", String(32), index=True),
    Column("response_json", Text),
    Column("fetched_at", DateTime(timezone=True)),
    Column("expires_at", DateTime(timezone=True), index=True),
)
Index("ix_gvs_videos_ranking", gvs_videos.c.profile_key, gvs_videos.c.target_country,
      gvs_videos.c.eligible, gvs_videos.c.score)
# Estado operacional pequeno (ex.: cursor de rotação de keywords).
gvs_state = Table(
    "gvs_state", metadata,
    Column("key", String(128), primary_key=True),
    Column("value", Text),
    Column("updated_at", DateTime(timezone=True)),
)

GVS_TABLES = [gvs_profiles, gvs_runs, gvs_country_results, gvs_videos,
              gvs_snapshots, gvs_quota_ledger, gvs_api_cache, gvs_state]

# Colunas adicionadas depois da Sprint 1: create_all não altera tabela
# existente, então o upgrade completa o que faltar (SQLite/Postgres).
_GVS_VIDEO_ADDED_COLUMNS = {
    "suspicious_low_engagement": "BOOLEAN DEFAULT FALSE",
    "engagement_flag": "VARCHAR(64)",
    "engagement_flag_reason": "TEXT",
    "likes_ratio": "FLOAT",
    "comments_ratio": "FLOAT",
    "thumbnail_url": "TEXT",
}


def upgrade(engine: Engine) -> None:
    """Migration aditiva: cria somente tabelas gvs_* (idempotente) e
    adiciona colunas novas em gvs_videos quando o banco já existia."""
    metadata.create_all(engine, tables=GVS_TABLES, checkfirst=True)
    existing = {c["name"] for c in inspect(engine).get_columns("gvs_videos")}
    missing = {k: v for k, v in _GVS_VIDEO_ADDED_COLUMNS.items()
               if k not in existing}
    if missing:
        with engine.begin() as conn:
            for name, ddl_type in missing.items():
                conn.exec_driver_sql(
                    f"ALTER TABLE gvs_videos ADD COLUMN {name} {ddl_type}")


def downgrade(engine: Engine) -> None:
    """Reverte a migration: remove somente tabelas gvs_*."""
    metadata.drop_all(engine, tables=list(reversed(GVS_TABLES)), checkfirst=True)


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _valid_quota_units(method: str, units: Any) -> bool:
    """Units de quota validas p/ reservar.

    Auditoria adversarial: units negativo decrementava o ledger
    (e units_used), furando os tetos. Negativo/bool/nao-int nunca
    reserva; zero so p/ search.list, que tem bucket proprio
    (100/dia) e e contado por chamadas, nao por unidades — os
    demais metodos (videos.list, commentThreads.list do ACI,
    comments.list) custam >= 1 e zero seria chamada gratis.
    """
    if isinstance(units, bool) or not isinstance(units, int):
        return False
    if units < 0:
        return False
    return units > 0 or method == "search.list"


# --------------------------------------------------------------------------
# Store / quota ledger / cache / retenção
# --------------------------------------------------------------------------

class ScoutStore:
    def __init__(self, engine: Engine):
        self.engine = engine
        upgrade(engine)

    @staticmethod
    def _retry_on_conflict(fn):
        """Insert concorrente na mesma chave única: tenta de novo como update."""
        try:
            return fn()
        except IntegrityError:
            return fn()

    # perfis -------------------------------------------------------------
    def upsert_profile(self, profile: MonitoringProfile, now: datetime,
                       only_if_missing: bool = False) -> None:
        profile.validate()
        def _do():
            with self.engine.begin() as conn:
                exists = conn.execute(select(gvs_profiles.c.profile_key).where(
                    gvs_profiles.c.profile_key == profile.profile_key)).first()
                values = dict(channel_handle=profile.channel_handle, active=profile.active,
                              config_json=json.dumps(profile.to_dict()), updated_at=now)
                if exists:
                    if not only_if_missing:
                        conn.execute(gvs_profiles.update().where(
                            gvs_profiles.c.profile_key == profile.profile_key).values(**values))
                else:
                    conn.execute(gvs_profiles.insert().values(
                        profile_key=profile.profile_key, **values))
        self._retry_on_conflict(_do)

    def seed_default_profiles(self, now: datetime) -> None:
        """Semeia defaults SEM sobrescrever customizações já salvas.

        Única exceção: o perfil US salvo ainda idêntico ao default antigo
        (v1, nunca customizado) é atualizado para o default novo (v2,
        keywords diversas) — senão a correção nunca chegaria ao banco de
        quem já rodou a Sprint 1. Qualquer diferença = customização
        preservada."""
        for p in default_profiles():
            if p.profile_key == "us_aibusinessus":
                stored = self.get_profile(p.profile_key)
                if stored is not None and \
                        stored.to_dict() == legacy_default_us_profile().to_dict():
                    self.upsert_profile(p, now)
                    continue
            self.upsert_profile(p, now, only_if_missing=True)

    # estado operacional (cursor de rotação de keywords) ------------------
    def get_state(self, key: str) -> Optional[str]:
        with self.engine.connect() as conn:
            row = conn.execute(select(gvs_state.c.value).where(
                gvs_state.c.key == key)).first()
        return row[0] if row else None

    def set_state(self, key: str, value: str, now: datetime) -> None:
        def _do():
            with self.engine.begin() as conn:
                exists = conn.execute(select(gvs_state.c.key).where(
                    gvs_state.c.key == key)).first()
                if exists:
                    conn.execute(gvs_state.update().where(
                        gvs_state.c.key == key).values(
                        value=value, updated_at=now))
                else:
                    conn.execute(gvs_state.insert().values(
                        key=key, value=value, updated_at=now))
        self._retry_on_conflict(_do)

    def get_profile(self, profile_key: str) -> Optional[MonitoringProfile]:
        with self.engine.connect() as conn:
            row = conn.execute(select(gvs_profiles).where(
                gvs_profiles.c.profile_key == profile_key)).mappings().first()
        if not row:
            return None
        try:
            return MonitoringProfile.from_dict(
                json.loads(row["config_json"])).validate()
        except (ValueError, TypeError, json.JSONDecodeError):
            return None  # config corrompida/inválida não derruba painel/CLI

    # quota --------------------------------------------------------------
    @staticmethod
    def quota_day(now: datetime) -> str:
        return now.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()

    def quota_usage(self, now: datetime) -> Dict[str, int]:
        day = self.quota_day(now)
        with self.engine.connect() as conn:
            rows = conn.execute(select(gvs_quota_ledger).where(
                gvs_quota_ledger.c.quota_day == day)).mappings().all()
        return {
            "search_calls": sum(r["calls"] for r in rows if r["method"] == "search.list"),
            "units": sum(r["units"] for r in rows),
        }

    def reserve_quota(self, *, method: str, units: int, now: datetime,
                      run_search_used: int, run_units_used: int,
                      profile: MonitoringProfile) -> bool:
        """Pré-checagem + reserva atômica (transação). False = não chamar API."""
        if not _valid_quota_units(method, units):
            return False  # nunca decrementa o ledger
        is_search = method == "search.list"
        if is_search and run_search_used + 1 > profile.run_search_budget:
            return False
        if run_units_used + units > profile.run_units_budget:
            return False
        day = self.quota_day(now)
        # Linha-lock do dia: o UPDATE abaixo serializa reservas concorrentes
        # (lock de linha no Postgres; lock de escrita no SQLite), para duas
        # execuções simultâneas não furarem o teto diário nem perderem
        # incremento do ledger (read-check-update sem lock furava).
        try:
            with self.engine.begin() as conn:
                if not conn.execute(select(gvs_quota_ledger.c.id).where(
                        gvs_quota_ledger.c.quota_day == day,
                        gvs_quota_ledger.c.method == "__quota_lock__")).first():
                    conn.execute(gvs_quota_ledger.insert().values(
                        id=str(uuid.uuid4()), quota_day=day,
                        method="__quota_lock__", calls=0, units=0, updated_at=now))
        except IntegrityError:
            pass  # outra execução criou a linha-lock primeiro
        with self.engine.begin() as conn:
            conn.execute(gvs_quota_ledger.update().where(
                gvs_quota_ledger.c.quota_day == day,
                gvs_quota_ledger.c.method == "__quota_lock__").values(updated_at=now))
            rows = conn.execute(select(gvs_quota_ledger).where(
                gvs_quota_ledger.c.quota_day == day)).mappings().all()
            daily_search = sum(r["calls"] for r in rows if r["method"] == "search.list")
            daily_units = sum(r["units"] for r in rows)
            if is_search and daily_search + 1 > profile.daily_search_cap:
                return False
            if daily_units + units > profile.daily_units_cap:
                return False
            existing = [r for r in rows if r["method"] == method]
            if existing:
                conn.execute(gvs_quota_ledger.update().where(
                    gvs_quota_ledger.c.id == existing[0]["id"]).values(
                    calls=existing[0]["calls"] + 1,
                    units=existing[0]["units"] + units, updated_at=now))
            else:
                conn.execute(gvs_quota_ledger.insert().values(
                    id=str(uuid.uuid4()), quota_day=day, method=method,
                    calls=1, units=units, updated_at=now))
        return True

    # cache --------------------------------------------------------------
    @staticmethod
    def _cache_key(method: str, params: Dict[str, Any]) -> str:
        safe = {k: v for k, v in sorted(params.items()) if k != "key"}
        return hashlib.sha256(json.dumps([method, safe], sort_keys=True).encode()).hexdigest()

    def cache_get(self, method: str, params: Dict[str, Any], now: datetime) -> Optional[dict]:
        key = self._cache_key(method, params)
        with self.engine.connect() as conn:
            row = conn.execute(select(gvs_api_cache).where(
                gvs_api_cache.c.cache_key == key)).mappings().first()
        if row and _aware(row["expires_at"]) and _aware(row["expires_at"]) > now:
            return json.loads(row["response_json"])
        return None

    def cache_put(self, method: str, params: Dict[str, Any], payload: dict,
                  now: datetime, ttl_hours: int) -> None:
        key = self._cache_key(method, params)
        expires = now + timedelta(hours=min(ttl_hours, 24 * 30))
        self._retry_on_conflict(lambda: self._cache_put_once(key, method, payload, now, expires))

    def _cache_put_once(self, key, method, payload, now, expires) -> None:
        with self.engine.begin() as conn:
            exists = conn.execute(select(gvs_api_cache.c.cache_key).where(
                gvs_api_cache.c.cache_key == key)).first()
            values = dict(method=method, response_json=json.dumps(payload),
                          fetched_at=now, expires_at=expires)
            if exists:
                conn.execute(gvs_api_cache.update().where(
                    gvs_api_cache.c.cache_key == key).values(**values))
            else:
                conn.execute(gvs_api_cache.insert().values(cache_key=key, **values))

    # runs / resultados ----------------------------------------------------
    def start_run(self, run_id: str, profile: MonitoringProfile, mode: str, now: datetime) -> None:
        with self.engine.begin() as conn:
            conn.execute(gvs_runs.insert().values(
                id=run_id, profile_key=profile.profile_key, mode=mode, status="running",
                started_at=now, quota_search_calls=0, quota_units=0,
                config_json=json.dumps(profile.to_dict())))

    def finish_run(self, run_id: str, status: str, now: datetime,
                   search_calls: int, units: int, error: Optional[str] = None) -> None:
        with self.engine.begin() as conn:
            conn.execute(gvs_runs.update().where(gvs_runs.c.id == run_id).values(
                status=status, finished_at=now, quota_search_calls=search_calls,
                quota_units=units, error=error))

    def record_country_result(self, run_id: str, profile: MonitoringProfile, country: str,
                              found: int, evaluated: int, eligible: int,
                              queries: List[str], reason: str, now: datetime,
                              absence: Optional[bool] = None) -> None:
        # absence só é True quando o país foi varrido e nada elegível achou;
        # país não executado/com erro NÃO é ausência comprovada.
        if absence is None:
            absence = (eligible == 0)
        with self.engine.begin() as conn:
            conn.execute(gvs_country_results.insert().values(
                id=str(uuid.uuid4()), run_id=run_id, profile_key=profile.profile_key,
                target_country=country, candidates_found=found,
                candidates_evaluated=evaluated, eligible_count=eligible,
                absence=absence, reason=reason,
                queries_json=json.dumps(queries), window_days=profile.window_days,
                min_views=profile.min_views, collected_at=now))

    def upsert_video(self, run_id: str, profile: MonitoringProfile, country: str,
                     video: Dict[str, Any], now: datetime) -> None:
        """Idempotente: mesmo (perfil, vídeo, país-alvo) não duplica;
        snapshot por execução guarda o histórico de métricas."""
        self._retry_on_conflict(
            lambda: self._upsert_video_once(run_id, profile, country, video, now))

    def _upsert_video_once(self, run_id, profile, country, video, now) -> None:
        with self.engine.begin() as conn:
            row = conn.execute(select(gvs_videos).where(
                gvs_videos.c.profile_key == profile.profile_key,
                gvs_videos.c.video_id == video["video_id"],
                gvs_videos.c.target_country == country)).mappings().first()
            values = dict(
                title=video["title"], channel_id=video["channel_id"],
                channel_title=video["channel_title"], published_at=video["published_at"],
                views=video["views"], likes=video["likes"], comments=video["comments"],
                duration_seconds=video["duration_seconds"],
                declared_language=video["declared_language"], url=video["url"],
                thumbnail_url=video.get("thumbnail_url"),
                query_keyword=video["query_keyword"], eligible=video["eligible"],
                ineligibility_reasons=json.dumps(video["reasons"]),
                score=video["score"],
                score_components_json=json.dumps(video["score_components"]),
                suspicious_low_engagement=bool(
                    video.get("suspicious_low_engagement")),
                engagement_flag=video.get("engagement_flag"),
                engagement_flag_reason=video.get("engagement_flag_reason"),
                likes_ratio=video.get("likes_ratio"),
                comments_ratio=video.get("comments_ratio"),
                last_seen_at=now)
            if row:
                conn.execute(gvs_videos.update().where(
                    gvs_videos.c.id == row["id"]).values(**values))
            else:
                conn.execute(gvs_videos.insert().values(
                    id=str(uuid.uuid4()), profile_key=profile.profile_key,
                    video_id=video["video_id"], target_country=country,
                    first_seen_at=now, **values))
            snap = conn.execute(select(gvs_snapshots.c.id).where(
                gvs_snapshots.c.run_id == run_id,
                gvs_snapshots.c.profile_key == profile.profile_key,
                gvs_snapshots.c.video_id == video["video_id"],
                gvs_snapshots.c.target_country == country)).first()
            if not snap:
                conn.execute(gvs_snapshots.insert().values(
                    id=str(uuid.uuid4()), run_id=run_id, profile_key=profile.profile_key,
                    video_id=video["video_id"], target_country=country, collected_at=now,
                    views=video["views"], likes=video["likes"],
                    comments=video["comments"], score=video["score"]))

    # retenção 30 dias -----------------------------------------------------
    def purge_expired(self, now: datetime, retention_days: int = 30) -> Dict[str, int]:
        """Expurga metadados/snapshots/cache vencidos (política YouTube: 30d).

        Runs/quota (agregados sem metadados de terceiros) são mantidos.
        """
        cutoff = now - timedelta(days=retention_days)
        counts: Dict[str, int] = {}
        with self.engine.begin() as conn:
            for name, table, col in [
                ("videos", gvs_videos, gvs_videos.c.last_seen_at),
                ("snapshots", gvs_snapshots, gvs_snapshots.c.collected_at),
                ("country_results", gvs_country_results, gvs_country_results.c.collected_at),
            ]:
                res = conn.execute(delete(table).where(col < cutoff))
                counts[name] = res.rowcount or 0
            res = conn.execute(delete(gvs_api_cache).where(or_(
                gvs_api_cache.c.expires_at < now,
                gvs_api_cache.c.fetched_at < cutoff)))
            counts["cache"] = res.rowcount or 0
        return counts

    # leitura p/ painel ------------------------------------------------------
    def ranking(self, profile_key: str, limit_per_country: int = 20,
                now: Optional[datetime] = None,
                retention_days: int = 30) -> Dict[str, List[dict]]:
        stmt = select(gvs_videos).where(
            gvs_videos.c.profile_key == profile_key,
            gvs_videos.c.eligible.is_(True))
        if now is not None:
            # Não exibe metadado vencido (> retenção) mesmo se o expurgo
            # ainda não rodou (política YouTube de 30 dias).
            stmt = stmt.where(
                gvs_videos.c.last_seen_at >= now - timedelta(days=retention_days))
        with self.engine.connect() as conn:
            rows = conn.execute(stmt.order_by(
                gvs_videos.c.target_country, gvs_videos.c.score.desc(),
                gvs_videos.c.views.desc(),
                gvs_videos.c.published_at.desc())).mappings().all()
        out: Dict[str, List[dict]] = {}
        for r in rows:
            bucket = out.setdefault(r["target_country"], [])
            if len(bucket) < limit_per_country:
                bucket.append(dict(r))
        return out

    def panel_data(self, profile_key: str, now: datetime) -> Dict[str, Any]:
        with self.engine.connect() as conn:
            last_run = conn.execute(select(gvs_runs).where(
                gvs_runs.c.profile_key == profile_key,
                gvs_runs.c.mode == "live").order_by(
                gvs_runs.c.started_at.desc())).mappings().first()
            absences = []
            if last_run:
                absences = [dict(r) for r in conn.execute(
                    select(gvs_country_results).where(
                        gvs_country_results.c.run_id == last_run["id"],
                        gvs_country_results.c.absence.is_(True))).mappings().all()]
        return {
            "profile_key": profile_key,
            "ranking": self.ranking(profile_key, now=now),
            "absences": absences,
            "last_run": dict(last_run) if last_run else None,
            "quota_today": self.quota_usage(now),
            "shadow_mode": True,
        }

    def rescore_profile(self, profile_key: str) -> Dict[str, Any]:
        """Reavalia score/flag dos vídeos já coletados, SEM chamada à API
        (quota zero): reaplica a sanidade de engajamento sobre os
        componentes base já persistidos. Snapshots históricos são
        preservados como coletados; só o registro atual/ranking muda."""
        with self.engine.connect() as conn:
            rows = [dict(r) for r in conn.execute(select(gvs_videos).where(
                gvs_videos.c.profile_key == profile_key)).mappings().all()]
        updated = flagged = 0
        with self.engine.begin() as conn:
            for row in rows:
                try:
                    components = json.loads(row.get("score_components_json") or "{}")
                    if not isinstance(components, dict):
                        components = {}
                except (ValueError, TypeError):
                    components = {}
                components.pop("engagement_sanity_penalty", None)
                # Componente malformado (bool/string/NaN/inf) não entra
                # na base, não fica no JSON auditável nem derruba o
                # rescore inteiro.
                components = {k: float(v) for k, v in components.items()
                              if isinstance(v, (int, float))
                              and not isinstance(v, bool)
                              and math.isfinite(v)}
                numeric = list(components.values())
                if numeric:
                    base = round(min(max(sum(numeric), 0.0), 100.0), 2)
                else:
                    raw = row.get("score")
                    base = round(min(max(float(raw), 0.0), 100.0), 2) \
                        if isinstance(raw, (int, float)) \
                        and not isinstance(raw, bool) and math.isfinite(raw) \
                        else 0.0
                sanity = engagement_sanity(
                    int(row.get("views") or 0), row.get("likes"),
                    row.get("comments"), row.get("duration_seconds"))
                score, penalty = apply_engagement_sanity(base, sanity)
                components["engagement_sanity_penalty"] = penalty
                conn.execute(gvs_videos.update().where(
                    gvs_videos.c.id == row["id"]).values(
                    score=score,
                    score_components_json=json.dumps(components),
                    suspicious_low_engagement=(
                        sanity["flag"] == "suspicious_low_engagement"),
                    engagement_flag=sanity["flag"],
                    engagement_flag_reason=sanity["reason"]
                    if sanity["flag"] else None,
                    likes_ratio=sanity["likes_ratio"],
                    comments_ratio=sanity["comments_ratio"]))
                updated += 1
                flagged += 1 if sanity["flag"] else 0
        return {"profile_key": profile_key, "rescored": updated,
                "flagged": flagged, "quota_search_calls": 0,
                "quota_units": 0, "shadow_mode": True}


# --------------------------------------------------------------------------
# Elegibilidade + score explicável
# --------------------------------------------------------------------------

def _norm(text: Any) -> str:
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    return re.sub(r"\s+", " ", text.lower()).strip()


def _phrase_in(phrase: str, haystack: str) -> bool:
    """Match de frase com fronteira de palavra: keyword "AI" não casa
    dentro de "said"; "AI business" casa em "AI business tools"."""
    k = _norm(phrase)
    if not k:
        return False
    return re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])",
                     haystack) is not None


def niche_matches(profile: MonitoringProfile, title: str, description: str,
                  tags: Sequence[str]) -> List[str]:
    safe_tags = [t for t in tags if isinstance(t, str)] \
        if isinstance(tags, (list, tuple)) else []
    haystack = _norm(" ".join([_norm(title), _norm(description),
                               " ".join(safe_tags)]))
    matched = []
    for kw in profile.keywords() + [profile.niche] + list(profile.sub_niches):
        if kw and _phrase_in(kw, haystack) and kw not in matched:
            matched.append(kw)
    return matched


def _safe_int(value: Any) -> Optional[int]:
    """int tolerante: estatísticas da API vêm como string; valor ausente,
    oculto ou malformado vira None em vez de derrubar a execução."""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(str(value).strip())
    except (ValueError, TypeError):
        return None
    # Estatística negativa é malformada, não evidência: vira desconhecido
    # (senão likes=-500k gerava componente de engajamento -75 e score
    # absurdo com componentes que não somavam de forma auditável).
    return parsed if parsed >= 0 else None


_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _norm_title(value: Any) -> str:
    return value if isinstance(value, str) else ("" if value is None else str(value))


# Faixas de sanidade de engajamento, calibradas na 1ª execução live
# (2026-12-12): legítimos com likes/views de ~0,8–1,7% (Mark Tilbury
# 1,58% e 1,71%; Jay E 1,09%); suspeitos de view promovida/comprada com
# <=0,011% (10,5M views/1.173 likes; 1,67M/1 like; 2,69M/121 likes).
# Uma ordem de grandeza abaixo do legítimo mais fraco já é anômalo:
ENGAGEMENT_STRONG_MAX_LIKES_RATIO = 0.001   # <0,1% likes/views: forte
ENGAGEMENT_MODERATE_MAX_LIKES_RATIO = 0.003  # 0,1–0,3%: moderado
ENGAGEMENT_STRONG_SCORE_CAP = 35.0
ENGAGEMENT_MODERATE_SCORE_CAP = 55.0
# Comentários quase zero corroboram (legítimos >=0,03% comments/views;
# suspeitos <=0,0009%): só reforça faixa moderada -> forte, nunca condena
# sozinho (comentários desativados podem ser legítimos).
ENGAGEMENT_CORROBORATION_MAX_COMMENTS_RATIO = 0.0001  # <0,01%
# Comentários altos atenuam: vídeo polêmico legítimo pode ter poucos
# likes e muitos comentários (legítimos observados 0,03–0,13%
# comments/views; suspeitos <=0,0009%). >=0,1% comments/views rebaixa
# forte->moderado e limpa o moderado — view comprada não gera conversa.
ENGAGEMENT_RESCUE_MIN_COMMENTS_RATIO = 0.001  # >=0,1% comments/views


def _clean_count(value: Any) -> Optional[int]:
    """Contagem válida ou None: bool/negativo/NaN/inf/tipo estranho é
    desconhecido, nunca evidência de engajamento anômalo."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def engagement_sanity(views: int, likes: Optional[int],
                      comments: Optional[int],
                      duration_seconds: Optional[int] = None) -> Dict[str, Any]:
    """Classifica o engajamento sem mudar elegibilidade.

    Retorna flag/motivo/ratios e o teto de score aplicável. Likes
    ocultos/ausentes = desconhecido (sem punição nem invenção de zero);
    likes=0 com >1M views é evidência, não ausência. Duração curta só
    reforça o motivo de um sinal já existente — Short com engajamento
    normal não é punido."""
    views_c = _clean_count(views)
    likes = _clean_count(likes)
    comments = _clean_count(comments)
    duration_seconds = _clean_count(duration_seconds)
    likes_ratio = (likes / views_c) if (likes is not None and views_c) else None
    comments_ratio = (comments / views_c) \
        if (comments is not None and views_c) else None
    out: Dict[str, Any] = {
        "flag": None, "level": None, "reason": None, "score_cap": None,
        "likes_ratio": round(likes_ratio, 8) if likes_ratio is not None else None,
        "comments_ratio": round(comments_ratio, 8)
        if comments_ratio is not None else None,
    }
    if likes_ratio is None:
        out["level"] = "unknown"
        out["reason"] = "likes ocultos/ausentes: sanidade de engajamento desconhecida"
        return out
    pct = likes_ratio * 100
    rescued = comments_ratio is not None and \
        comments_ratio >= ENGAGEMENT_RESCUE_MIN_COMMENTS_RATIO
    if likes_ratio < ENGAGEMENT_STRONG_MAX_LIKES_RATIO:
        level, cap = "strong", ENGAGEMENT_STRONG_SCORE_CAP
        if rescued:
            level, cap = "moderate", ENGAGEMENT_MODERATE_SCORE_CAP
    elif likes_ratio < ENGAGEMENT_MODERATE_MAX_LIKES_RATIO:
        if rescued:
            out["level"] = "ok"
            out["reason"] = (f"likes/views {pct:.3f}% baixo, mas "
                             f"comments/views {comments_ratio * 100:.3f}% "
                             "indica conversa real (sem flag)")
            return out
        level, cap = "moderate", ENGAGEMENT_MODERATE_SCORE_CAP
        if comments_ratio is not None and \
                comments_ratio < ENGAGEMENT_CORROBORATION_MAX_COMMENTS_RATIO:
            level, cap = "strong", ENGAGEMENT_STRONG_SCORE_CAP
    else:
        out["level"] = "ok"
        return out
    reason = (f"likes/views {pct:.3f}% "
              f"({'forte' if level == 'strong' else 'moderado'}: "
              f"legítimos observados ~0,8–1,7%; provável view promovida)")
    if comments is None:
        reason += "; comentários indisponíveis/desativados"
    elif comments_ratio is not None and \
            comments_ratio < ENGAGEMENT_CORROBORATION_MAX_COMMENTS_RATIO:
        reason += f"; comments/views {comments_ratio * 100:.4f}% corrobora"
    if rescued:
        reason += (f"; comments/views {comments_ratio * 100:.3f}% altos "
                   "atenuam o sinal (forte->moderado)")
    if duration_seconds is not None and duration_seconds <= 60:
        reason += f"; duração curta ({duration_seconds}s) reforça o sinal"
        if level == "strong":
            cap = min(cap, 30.0)
    out.update({
        "flag": "suspicious_low_engagement" if level == "strong"
        else "low_engagement",
        "level": level, "reason": reason, "score_cap": cap,
    })
    return out


def apply_engagement_sanity(base_score: float,
                            sanity: Dict[str, Any]) -> Tuple[float, float]:
    """Aplica o teto de sanidade. Retorna (score_final, penalidade<=0)
    para o componente auditável ``engagement_sanity_penalty``."""
    if not isinstance(base_score, (int, float)) \
            or isinstance(base_score, bool) or not math.isfinite(base_score):
        base_score = 0.0
    base_score = min(max(float(base_score), 0.0), 100.0)
    cap = sanity.get("score_cap")
    if cap is None or base_score <= cap:
        return round(base_score, 2), 0.0
    return round(cap, 2), round(cap - base_score, 2)


def extract_thumbnail_url(snippet: Any) -> Optional[str]:
    """Maior thumbnail oficial de ``snippet.thumbnails`` (só https).

    A validação anti-SSRF completa (allowlist de hosts) fica no download
    da Sprint 2; aqui só persistimos a URL retornada pela API oficial.
    """
    if not isinstance(snippet, dict):
        return None
    thumbs = snippet.get("thumbnails")
    if not isinstance(thumbs, dict):
        return None
    for size in ("maxres", "standard", "high", "medium", "default"):
        entry = thumbs.get(size)
        if isinstance(entry, dict):
            url = entry.get("url")
            if isinstance(url, str) and url.startswith("https://"):
                return url[:1000]
    return None


def evaluate_video(profile: MonitoringProfile, item: dict, query_keyword: str,
                   now: datetime) -> Dict[str, Any]:
    if not isinstance(item, dict):
        item = {}
    snippet = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
    stats = item.get("statistics") if isinstance(item.get("statistics"), dict) else {}
    details = item.get("contentDetails") \
        if isinstance(item.get("contentDetails"), dict) else {}
    pub_raw = snippet.get("publishedAt", "")
    try:
        published = _aware(datetime.fromisoformat(
            pub_raw.replace("Z", "+00:00"))) \
            if isinstance(pub_raw, str) and pub_raw else None
    except ValueError:
        published = None
    views = _safe_int(stats.get("viewCount")) or 0
    likes = _safe_int(stats.get("likeCount"))
    comments = _safe_int(stats.get("commentCount"))
    declared = snippet.get("defaultAudioLanguage") or snippet.get("defaultLanguage")
    if not isinstance(declared, str) or not declared.strip():
        declared = None
    else:
        declared = declared.strip()[:16]
    reasons: List[str] = []

    cutoff = now - timedelta(days=profile.window_days)
    if published is None:
        reasons.append("published_at_ausente")
    elif published < cutoff:
        reasons.append(f"fora_da_janela_{profile.window_days}d")
    elif published > now:
        reasons.append("publicado_no_futuro")
    if views <= profile.min_views:  # estrito: 1.000.000 exato é inelegível
        reasons.append(f"views<={profile.min_views}")
    matches = niche_matches(profile, snippet.get("title", ""),
                            snippet.get("description", ""), snippet.get("tags", []))
    if not matches:
        reasons.append("nicho_incompativel")
    haystack = _norm(_norm(snippet.get("title", "")) + " "
                     + _norm(snippet.get("description", "")))
    if any(_phrase_in(x, haystack) for x in profile.exclusion_keywords if x.strip()):
        reasons.append("termo_excluido")
    if declared and declared.lower().split("-")[0].split("_")[0] \
            != profile.language.lower().split("-")[0]:
        reasons.append(f"idioma_declarado_{declared}")

    age_days = max((now - published).total_seconds() / 86400.0, 0.0) if published else 0.0
    velocity = views / max(age_days, 1.0)  # proxy views/dia (rotulado)
    engagement = ((likes or 0) + (comments or 0)) / views if views else 0.0
    duration_seconds = _parse_iso8601_duration(details.get("duration", ""))
    sanity = engagement_sanity(views, likes, comments, duration_seconds)
    components = {
        "views_log": round(min(math.log10(max(views, 1)) / 7.0, 1.0) * 40, 2),
        "velocity_proxy": round(min(velocity / 100_000.0, 1.0) * 30, 2),
        "engagement": round(max(min(engagement / 0.05, 1.0), 0.0) * 15, 2),
        "recency": round(max(1.0 - age_days / max(profile.window_days, 1), 0.0) * 10, 2),
        "niche_match": round(min(len(matches) / 3.0, 1.0) * 5, 2),
    }
    base_score = round(sum(components.values()), 2)
    score, penalty = apply_engagement_sanity(base_score, sanity)
    components["engagement_sanity_penalty"] = penalty
    video_id = item.get("id", "")
    if not isinstance(video_id, str) or not _VIDEO_ID_RE.match(video_id):
        reasons.append("video_id_invalido")
        video_id = video_id if isinstance(video_id, str) else ""
    return {
        "video_id": video_id, "title": _norm_title(snippet.get("title", "")),
        "channel_id": snippet.get("channelId", "")[:64]
        if isinstance(snippet.get("channelId"), str) else "",
        "channel_title": _norm_title(snippet.get("channelTitle", "")),
        "published_at": published, "views": views, "likes": likes,
        "comments": comments, "duration_seconds": duration_seconds,
        "declared_language": declared,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "thumbnail_url": extract_thumbnail_url(snippet),
        "query_keyword": query_keyword, "eligible": not reasons, "reasons": reasons,
        "age_days": round(age_days, 2), "velocity_views_per_day_proxy": round(velocity, 2),
        "engagement_rate": round(engagement, 6), "niche_matches": matches,
        "score": score, "score_components": components,
        "engagement_sanity": sanity,
        "suspicious_low_engagement": sanity["flag"] == "suspicious_low_engagement",
        "engagement_flag": sanity["flag"],
        "engagement_flag_reason": sanity["reason"] if sanity["flag"] else None,
        "likes_ratio": sanity["likes_ratio"],
        "comments_ratio": sanity["comments_ratio"],
    }


# --------------------------------------------------------------------------
# Cliente API com quota/cache/retry
# --------------------------------------------------------------------------

class QuotaBudgetExceeded(Exception):
    pass


class YouTubeApiStop(Exception):
    """Erro terminal da execução: quotaExceeded/auth (sem retry)."""
    def __init__(self, kind: str, message: str):
        super().__init__(message); self.kind = kind


# transport(url, params) -> (status_code, payload_dict)
Transport = Callable[[str, Dict[str, Any]], Tuple[int, dict]]


def _default_transport(url: str, params: Dict[str, Any]) -> Tuple[int, dict]:
    try:
        import requests  # dependência já existente no repo
        resp = requests.get(url, params=params, timeout=20)
        try:
            payload = resp.json()
        except ValueError:
            payload = {}
        return resp.status_code, payload
    except ImportError:  # pragma: no cover
        import urllib.parse, urllib.request, urllib.error
        full = url + "?" + urllib.parse.urlencode(params)
        try:
            with urllib.request.urlopen(full, timeout=20) as resp:  # noqa: S310 (API oficial)
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode())
            except Exception:
                return exc.code, {}


def _error_reason(payload: dict) -> str:
    try:
        return str(payload["error"]["errors"][0].get("reason", ""))
    except Exception:
        return ""


class GlobalViralScout:
    def __init__(self, store: ScoutStore, api_key: Optional[str] = None,
                 transport: Optional[Transport] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 max_retries: int = 2):
        self.store = store
        self._api_key = api_key
        self._transport = transport or _default_transport
        self._sleep = sleep
        self.max_retries = max_retries
        self.search_used = 0
        self.units_used = 0
        self._fixture_mode = False

    def _call(self, profile: MonitoringProfile, method: str, path: str,
              params: Dict[str, Any], units: int, now: datetime,
              use_cache: bool = True) -> dict:
        # Mesmo guard do reserve_quota, antes de cache/fixture:
        # caminho ACI (commentThreads/comments via scout._call) com
        # units <= 0 nao chama API nem decrementa units_used/ledger.
        if not _valid_quota_units(method, units):
            raise QuotaBudgetExceeded(
                f"units de quota invalidas p/ {method}: {units!r} "
                "(API não chamada)")
        # publishedAfter muda a cada execução; fora da chave de cache para o
        # TTL funcionar (o filtro duro local continua impondo a janela).
        cache_params = {k: v for k, v in params.items() if k != "publishedAfter"}
        if use_cache and not self._fixture_mode:
            cached = self.store.cache_get(method, cache_params, now)
            if cached is not None:
                return cached
        attempt = 0
        while True:
            if self._fixture_mode:
                # dry-run/fixtures: simula o orçamento da execução sem
                # tocar o ledger diário real nem gastar quota.
                if (method == "search.list" and self.search_used + 1 > profile.run_search_budget) \
                        or self.units_used + units > profile.run_units_budget:
                    raise QuotaBudgetExceeded(
                        f"orçamento de quota atingido antes de {method} (API não chamada)")
            elif not self.store.reserve_quota(
                    method=method, units=units, now=now,
                    run_search_used=self.search_used, run_units_used=self.units_used,
                    profile=profile):
                raise QuotaBudgetExceeded(
                    f"orçamento de quota atingido antes de {method} (API não chamada)")
            if method == "search.list":
                self.search_used += 1
            self.units_used += units
            call_params = dict(params)
            if self._api_key:
                call_params["key"] = self._api_key
            try:
                status, payload = self._transport(f"{YOUTUBE_API_BASE}/{path}", call_params)
            except Exception:
                status, payload = 0, {}
            if status == 200:
                if use_cache and not self._fixture_mode:
                    self.store.cache_put(method, cache_params, payload, now,
                                         profile.cache_ttl_hours)
                return payload
            reason = _error_reason(payload)
            if reason in {"quotaExceeded", "dailyLimitExceeded",
                          "userRateLimitExceeded"} and status in (403, 429):
                raise YouTubeApiStop("quota", f"YouTube {reason} em {method}")
            if status in (400, 401, 403) and reason in {
                    "keyInvalid", "authError", "forbidden", "accessNotConfigured"}:
                raise YouTubeApiStop("auth", f"YouTube auth/key inválida em {method}: {reason}")
            transient = status == 0 or status == 429 or status >= 500 \
                or reason == "rateLimitExceeded"
            if transient and attempt < self.max_retries:
                attempt += 1
                self._sleep(min(2 ** attempt, 8))
                continue
            raise YouTubeApiStop("api_error", f"YouTube {method} HTTP {status} {reason}".strip())

    def run(self, profile: MonitoringProfile, now: Optional[datetime] = None,
            mode: str = "live", allow_inactive: bool = False) -> Dict[str, Any]:
        profile.validate()
        if not profile.active and not allow_inactive:
            raise ValueError(
                f"perfil {profile.profile_key} inativo; coleta recusada "
                "(ative o perfil ou use allow_inactive explicitamente)")
        now = _aware(now) or datetime.now(timezone.utc)
        started_mono = time.monotonic()
        self.search_used = 0; self.units_used = 0
        self._fixture_mode = (mode == "dry_run")
        if not self._fixture_mode:
            # Dry-run não grava perfil/vídeos/ausências nem expurga dados
            # reais: só o registro de auditoria da execução (mode=dry_run),
            # que o painel ignora. Fixture nunca polui ranking/painel.
            self.store.upsert_profile(profile, now)
            self.store.purge_expired(now, profile.retention_days)
        run_id = str(uuid.uuid4())
        self.store.start_run(run_id, profile, mode, now)
        # -1s: publishedAfter é exclusivo na API; a borda de 90d é inclusiva
        # no filtro local, então a busca precisa incluir o instante do corte.
        published_after = (now - timedelta(days=profile.window_days, seconds=1)).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        status, error = "completed", None
        per_country: Dict[str, Any] = {}
        attempted = set()
        planned_keywords, slots_per_country, cursor, advance = \
            self._plan_keywords(profile)
        try:
            for idx, country in enumerate(profile.target_countries):
                attempted.add(country)
                result = self._scan_country(
                    profile, country, run_id, now, published_after,
                    planned_keywords, slots_per_country[idx])
                per_country[country] = result
                if result.get("error"):
                    status = "partial"
                    error = error or result["error"]
        except QuotaBudgetExceeded as exc:
            status, error = "partial", str(exc)
        except YouTubeApiStop as exc:
            status = "stopped_quota" if exc.kind == "quota" else \
                "stopped_auth" if exc.kind == "auth" else "failed"
            error = str(exc)
        except Exception as exc:  # falha inesperada não deixa run "running"
            status, error = "failed", f"{type(exc).__name__}: {exc}"
        if status != "completed" and not self._fixture_mode:
            for country in profile.target_countries:
                if country not in attempted:
                    try:
                        self.store.record_country_result(
                            run_id, profile, country, 0, 0, 0, [],
                            f"não executado: execução interrompida ({error})",
                            now, absence=False)
                    except Exception:
                        pass
        if not self._fixture_mode and advance and status == "completed" and \
                len(per_country) == len(profile.target_countries) and \
                all(not r.get("error") for r in per_country.values()):
            # Rotação só avança com TODOS os países varridos sem erro:
            # falha parcial (um país ok, outro com erro/quota) não pode
            # pular keywords que o país falho nunca cobriu.
            total = len(profile.search_keywords())
            if total:
                self.store.set_state(
                    f"keyword_cursor:{profile.profile_key}",
                    str((cursor + advance) % total), now)
        finished = now + timedelta(seconds=time.monotonic() - started_mono)
        try:
            self.store.finish_run(run_id, status, finished,
                                  self.search_used, self.units_used, error)
        except Exception:
            pass
        return {"run_id": run_id, "status": status, "error": error, "mode": mode,
                "shadow_mode": True, "quota_search_calls": self.search_used,
                "quota_units": self.units_used, "countries": per_country,
                "keywords_planned": planned_keywords,
                "search_slots_per_country": dict(
                    zip(profile.target_countries, slots_per_country)),
                "ranking": {c: [self._public(v) for v in vs]
                            for c, vs in self.store.ranking(
                                profile.profile_key, now=now,
                                retention_days=profile.retention_days).items()}}

    @staticmethod
    def _public(row: dict) -> dict:
        out = dict(row)
        for k in ("published_at", "first_seen_at", "last_seen_at"):
            if isinstance(out.get(k), datetime):
                out[k] = _aware(out[k]).isoformat()
        return out

    def _plan_keywords(self, profile: MonitoringProfile
                       ) -> Tuple[List[str], List[int], int, int]:
        """Alocação de buscas dentro do orçamento da execução.

        O orçamento (default 18) é dividido igualmente entre os países
        (default 6/país); cada país roda 1 página de cada keyword
        planejada antes de qualquer 2ª página — diversidade antes de
        profundidade. Se há mais keywords que slots/país, uma janela
        rotativa persistida (cursor em gvs_state) cobre o conjunto ao
        longo das execuções sem repetir keyword antes de cobrir todas.
        Default: 6 keywords x 3 países x 1 página = 18 buscas.
        Trade-off: menos profundidade por keyword (50 candidatos) em
        troca de cobertura de subnichos; 2ª página só com slots sobrando.
        Retorna (keywords planejadas, slots por país, cursor, avanço)."""
        keywords = profile.search_keywords()
        countries = max(len(profile.target_countries), 1)
        base, remainder = divmod(max(profile.run_search_budget, 0), countries)
        slots = [base + (1 if i < remainder else 0)
                 for i in range(len(profile.target_countries))]
        selection = min(len(keywords), max(slots) if slots else 0)
        cursor = 0
        if not self._fixture_mode and keywords:
            try:
                cursor = int(self.store.get_state(
                    f"keyword_cursor:{profile.profile_key}") or 0) % len(keywords)
            except (TypeError, ValueError):
                cursor = 0
        planned = [keywords[(cursor + i) % len(keywords)]
                   for i in range(selection)] if keywords else []
        # Avanço = menor slot entre países: com slots desiguais (ex. 3/2),
        # avançar pela seleção (3) pularia a 3ª keyword no país de 2
        # slots para sempre. Se todo país cobre o conjunto, não gira.
        min_slots = min(slots) if slots else 0
        advance = min_slots if len(keywords) > min_slots else 0
        return planned, slots, cursor, advance

    def _scan_country(self, profile: MonitoringProfile, country: str, run_id: str,
                      now: datetime, published_after: str,
                      planned_keywords: List[str],
                      max_searches: int) -> Dict[str, Any]:
        queries: List[str] = []
        candidate_ids: List[str] = []
        keyword_by_id: Dict[str, str] = {}
        eligible: List[Dict[str, Any]] = []
        evaluated = 0
        searches_done = 0
        page_tokens: Dict[str, Optional[str]] = {}
        exhausted = set()
        try:
            if max_searches <= 0 or not planned_keywords:
                raise QuotaBudgetExceeded(
                    "orçamento de quota atingido antes de search.list "
                    "(API não chamada)")
            # Rodadas intercaladas: página 1 de todas as keywords antes
            # da página 2 de qualquer uma (a 1ª keyword não monopoliza).
            for _round in range(profile.max_pages_per_keyword):
                for kw in planned_keywords:
                    if searches_done >= max_searches \
                            or len(eligible) >= profile.max_eligible_per_country \
                            or len(candidate_ids) >= profile.max_candidates_per_country:
                        break
                    if kw in exhausted:
                        continue
                    params: Dict[str, Any] = {
                        "part": "snippet", "q": kw, "type": "video",
                        "order": "viewCount", "publishedAfter": published_after,
                        "relevanceLanguage": profile.language, "regionCode": country,
                        "maxResults": min(profile.search_page_size, 50),
                    }
                    if page_tokens.get(kw):
                        params["pageToken"] = page_tokens[kw]
                    if kw not in queries:
                        queries.append(kw)
                    searches_done += 1
                    # search.list tem bucket próprio de quota (100/dia);
                    # não consome as unidades dos demais métodos.
                    payload = self._call(profile, "search.list", "search", params, 0, now)
                    if not isinstance(payload, dict):
                        payload = {}
                    new_ids = []
                    items = payload.get("items")
                    for item in items if isinstance(items, list) else []:
                        if len(candidate_ids) >= profile.max_candidates_per_country:
                            break
                        vid = (item.get("id") or {}).get("videoId") \
                            if isinstance(item, dict) else None
                        if isinstance(vid, str) and _VIDEO_ID_RE.match(vid) \
                                and vid not in keyword_by_id:
                            # Proveniência: 1ª keyword que encontrou;
                            # achado por outra keyword não duplica.
                            keyword_by_id[vid] = kw
                            candidate_ids.append(vid); new_ids.append(vid)
                    if new_ids:
                        evaluated += self._evaluate_batch(
                            profile, country, run_id, now, new_ids, keyword_by_id, eligible)
                    page_tokens[kw] = payload.get("nextPageToken")
                    if not page_tokens[kw]:
                        exhausted.add(kw)
                if searches_done >= max_searches \
                        or len(eligible) >= profile.max_eligible_per_country \
                        or len(candidate_ids) >= profile.max_candidates_per_country \
                        or len(exhausted) >= len(planned_keywords):
                    break
        except YouTubeApiStop as exc:
            if exc.kind == "api_error":
                # Falha parcial do país: registra e segue para os demais.
                reason = f"erro parcial no país-alvo {country}: {exc}"
                self._record_country(profile, country, run_id, now, candidate_ids,
                                     evaluated, eligible, queries, reason,
                                     absence=False)
                return {"target_country": country,
                        "candidates_found": len(candidate_ids),
                        "candidates_evaluated": evaluated,
                        "eligible": len(eligible), "absence": False,
                        "reason": reason, "queries": list(queries),
                        "error": reason}
            self._record_country(profile, country, run_id, now, candidate_ids,
                                 evaluated, eligible, queries, str(exc),
                                 absence=False)
            raise
        except QuotaBudgetExceeded as exc:
            self._record_country(profile, country, run_id, now, candidate_ids,
                                 evaluated, eligible, queries, str(exc),
                                 absence=False)
            raise
        except Exception as exc:
            reason = (f"erro parcial no país-alvo {country}: "
                      f"{type(exc).__name__}: {exc}")
            self._record_country(profile, country, run_id, now, candidate_ids,
                                 evaluated, eligible, queries, reason,
                                 absence=False)
            return {"target_country": country,
                    "candidates_found": len(candidate_ids),
                    "candidates_evaluated": evaluated,
                    "eligible": len(eligible), "absence": False,
                    "reason": reason, "queries": list(queries),
                    "error": reason}
        reason = ("elegíveis encontrados" if eligible else
                  f"ausência: nenhum vídeo >{profile.min_views} views em "
                  f"{profile.window_days}d compatível com o nicho no país-alvo "
                  f"{country} (limiar NÃO reduzido)")
        self._record_country(profile, country, run_id, now, candidate_ids,
                             evaluated, eligible, queries, reason)
        return {"target_country": country, "candidates_found": len(candidate_ids),
                "candidates_evaluated": evaluated, "eligible": len(eligible),
                "absence": len(eligible) == 0, "reason": reason, "queries": queries}

    def _record_country(self, profile, country, run_id, now, candidate_ids,
                        evaluated, eligible, queries, reason,
                        absence: Optional[bool] = None) -> None:
        if self._fixture_mode:
            return  # dry-run não grava ausência/resultado
        self.store.record_country_result(
            run_id, profile, country, len(candidate_ids), evaluated,
            len(eligible), list(queries), reason, now, absence=absence)

    def _evaluate_batch(self, profile, country, run_id, now, video_ids,
                        keyword_by_id, eligible) -> int:
        evaluated = 0
        for i in range(0, len(video_ids), 50):
            if len(eligible) >= profile.max_eligible_per_country:
                break  # teto atingido: não gasta unidade em lote novo
            batch = video_ids[i:i + 50]
            payload = self._call(profile, "videos.list", "videos", {
                "part": "snippet,statistics,contentDetails",
                "id": ",".join(batch)}, 1, now)
            items = payload.get("items") if isinstance(payload, dict) else []
            for item in items if isinstance(items, list) else []:
                if len(eligible) >= profile.max_eligible_per_country:
                    break  # teto de elegíveis/país é duro, inclusive no lote
                if not isinstance(item, dict):
                    continue
                video = evaluate_video(profile, item,
                                       keyword_by_id.get(item.get("id", ""), ""), now)
                if not video["video_id"]:
                    continue
                if not self._fixture_mode:
                    self.store.upsert_video(run_id, profile, country, video, now)
                evaluated += 1
                if video["eligible"]:
                    eligible.append(video)
        return evaluated


# --------------------------------------------------------------------------
# Dry-run com fixtures sintéticas (sem chave, sem quota)
# --------------------------------------------------------------------------

def fixture_transport(now: datetime) -> Transport:
    """Respostas sintéticas no formato da API — NÃO é chamada real."""
    def iso(days_ago: float) -> str:
        return (now - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    catalog = {
        "fixEligible1": ("AI business tools that print money", 2_000_000, 30),
        "fixLowViews1": ("AI tools review", 900_000, 10),
        "fixOldVideo1": ("AI automation masterclass", 2_000_000, 150),
    }
    def transport(url: str, params: Dict[str, Any]) -> Tuple[int, dict]:
        if url.endswith("/search"):
            if params.get("regionCode") != "US":
                return 200, {"items": []}
            return 200, {"items": [{"id": {"videoId": vid}} for vid in catalog]}
        if url.endswith("/videos"):
            items = []
            for vid in str(params.get("id", "")).split(","):
                if vid in catalog:
                    title, views, age = catalog[vid]
                    items.append({
                        "id": vid,
                        "snippet": {"title": title, "description": "AI business",
                                    "channelId": "UCfixture", "channelTitle": "Fixture",
                                    "publishedAt": iso(age), "defaultAudioLanguage": "en",
                                    "tags": ["AI business"],
                                    "thumbnails": {"high": {
                                        "url": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                                        "width": 480, "height": 360}}},
                        "statistics": {"viewCount": str(views), "likeCount": "50000",
                                       "commentCount": "2000"},
                        "contentDetails": {"duration": "PT10M"}})
            return 200, {"items": items}
        return 404, {}
    return transport


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def create_scout_engine(url: str) -> Engine:
    """Engine compartilhada Scout/VCI resiliente a conexão stale.

    O fluxo faz chamadas longas (API/Ollama) entre leituras e escritas
    curtas; a conexão devolvida ao pool fica idle e o Postgres/proxy
    (Neon etc.) pode fechá-la. Sem pool_pre_ping o checkout seguinte
    reusava a conexão morta e o persist estourava "SSL connection has
    been closed unexpectedly" (bug real 2026-12-13). pool_pre_ping
    valida no checkout e pool_recycle aposenta conexões velhas; é o
    mesmo padrão que cloud_hub/main.py já usa. SQLite local não recebe
    args de pool (não se aplicam e quebrariam o SingletonThreadPool).
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("DATABASE_URL ausente ou inválida; verifique o "
                         "ambiente (valor não exibido por segurança)")
    url = url.strip()
    scheme, sep, rest = url.partition("://")
    if not sep or not scheme:
        raise ValueError("DATABASE_URL inválida; verifique o ambiente "
                         "(valor não exibido por segurança)")
    # Dialetos do SQLAlchemy são minúsculos: "SQLITE://..." quebraria no
    # plugin e "Postgres://" não seria normalizado.
    scheme = scheme.lower()
    if scheme == "postgres":
        scheme = "postgresql"
    url = f"{scheme}://{rest}"
    try:
        if scheme.startswith("sqlite"):
            return create_engine(
                url, connect_args={"check_same_thread": False})
        return create_engine(url, pool_pre_ping=True, pool_recycle=300)
    except Exception as exc:
        # Nunca ecoar a URL (pode conter senha) em erro/log.
        raise ValueError(
            "DATABASE_URL inválida ou driver indisponível "
            f"({type(exc).__name__}); verifique o ambiente "
            "(valor não exibido por segurança)") from None


def _engine_from_env(db_url: Optional[str]) -> Engine:
    url = db_url or os.getenv("DATABASE_URL") or "sqlite:///global_viral_scout.db"
    return create_scout_engine(url)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Global Viral Scout (Sprint 1, modo sombra: não produz/publica)")
    parser.add_argument("--db-url", default=None, help="default: DATABASE_URL ou sqlite local")
    parser.add_argument("--profile", default="us_aibusinessus")
    parser.add_argument("--dry-run", action="store_true",
                        help="fixtures sintéticas, sem chave e sem gastar quota")
    parser.add_argument("--seed-profiles", action="store_true")
    parser.add_argument("--purge-expired", action="store_true")
    parser.add_argument("--panel-json", action="store_true")
    parser.add_argument("--rescore", action="store_true",
                        help="reavalia score/flag de engajamento dos vídeos "
                             "já coletados, sem API e sem gastar quota")
    from cloud_hub.cli_output import add_output_arguments
    add_output_arguments(parser)
    args = parser.parse_args(argv)
    from cloud_hub.cli_output import emit_result, validate_output_path
    output_error = validate_output_path(args.output_file,
                                        args.overwrite_output)
    if output_error:
        print(json.dumps({"status": "blocked", "error": output_error},
                         ensure_ascii=False))
        return 2
    now = datetime.now(timezone.utc)
    try:
        store = ScoutStore(_engine_from_env(args.db_url))
    except ValueError as exc:
        print(json.dumps({"status": "blocked", "error": str(exc)},
                         ensure_ascii=False))
        return 2
    if args.seed_profiles:
        store.seed_default_profiles(now)
    profile = store.get_profile(args.profile)
    if profile is None:
        if args.profile != MonitoringProfile().profile_key:
            print(json.dumps({"status": "blocked",
                              "error": f"perfil desconhecido: {args.profile} "
                                       "(use --seed-profiles ou um profile_key válido)"},
                             ensure_ascii=False))
            return 2
        profile = MonitoringProfile()
    if args.purge_expired:
        ok = emit_result(store.purge_expired(now,
                         profile.retention_days),
                         args.output_file, args.overwrite_output)
        return 0 if ok else 2
    if args.rescore:
        # Antes do live de propósito: --seed-profiles --rescore atualiza
        # o default antigo e reavalia o ranking sem chamar a API.
        ok = emit_result(store.rescore_profile(profile.profile_key),
                         args.output_file, args.overwrite_output)
        return 0 if ok else 2
    if args.panel_json:
        ok = emit_result(store.panel_data(profile.profile_key, now),
                         args.output_file, args.overwrite_output)
        return 0 if ok else 2
    if args.dry_run:
        scout = GlobalViralScout(store, api_key=None, transport=fixture_transport(now))
        result = scout.run(profile, now=now, mode="dry_run", allow_inactive=True)
    else:
        api_key = os.getenv("YOUTUBE_API_KEY")
        if not api_key:
            print(json.dumps({"status": "blocked",
                              "error": "YOUTUBE_API_KEY ausente; use --dry-run ou "
                                       "configure a chave (leitura pública não exige OAuth)"},
                             ensure_ascii=False))
            return 2
        try:
            result = GlobalViralScout(store, api_key=api_key).run(
                profile, now=now, mode="live")
        except ValueError as exc:
            print(json.dumps({"status": "blocked", "error": str(exc)},
                             ensure_ascii=False))
            return 2
    if not emit_result(result, args.output_file,
                       args.overwrite_output):
        return 2
    return 0 if result["status"] in {"completed", "partial"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
