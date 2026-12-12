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
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import (
    Boolean, Column, DateTime, Float, Index, Integer, MetaData, String,
    Table, Text, UniqueConstraint, create_engine, delete, inspect, select,
)
from sqlalchemy.engine import Engine

# Mesma base oficial usada por topic_intelligence/youtube_client.py.
# (Sem importar o pacote topic_intelligence aqui: o __init__ dele carrega o
# engine completo, e migration/painel precisam de import leve.)
YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"


def _parse_iso8601_duration(duration_str: str) -> Optional[int]:
    """Converte duração ISO 8601 (ex: PT12M30S) em segundos."""
    match = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duration_str or "")
    if not match:
        return None
    return int(match.group(1) or 0) * 3600 + int(match.group(2) or 0) * 60 \
        + int(match.group(3) or 0)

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
    primary_keywords: List[str] = field(default_factory=lambda: [
        "AI business", "AI tools", "AI automation",
    ])
    secondary_keywords: List[str] = field(default_factory=lambda: [
        "ChatGPT", "artificial intelligence", "AI agents", "make money with AI",
    ])
    exclusion_keywords: List[str] = field(default_factory=list)
    target_countries: List[str] = field(default_factory=lambda: ["US", "GB", "CA"])
    window_days: int = 90
    min_views: int = 1_000_000
    max_eligible_per_country: int = 20
    max_candidates_per_country: int = 100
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

    def keywords(self) -> List[str]:
        seen, out = set(), []
        for kw in list(self.primary_keywords) + list(self.secondary_keywords):
            k = kw.strip()
            if k and k.lower() not in seen:
                seen.add(k.lower()); out.append(k)
        return out

    def search_keywords(self) -> List[str]:
        """Só primárias vão para search.list (quota); secundárias servem
        à compatibilidade de nicho na avaliação local."""
        return [k.strip() for k in self.primary_keywords if k.strip()]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MonitoringProfile":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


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
    Column("views", Integer),
    Column("likes", Integer),
    Column("comments", Integer),
    Column("duration_seconds", Integer),
    Column("declared_language", String(16)),
    Column("url", String(255)),
    Column("query_keyword", Text),
    Column("eligible", Boolean, default=False, index=True),
    Column("ineligibility_reasons", Text),
    Column("score", Float, index=True),
    Column("score_components_json", Text),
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
    Column("views", Integer), Column("likes", Integer), Column("comments", Integer),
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

GVS_TABLES = [gvs_profiles, gvs_runs, gvs_country_results, gvs_videos,
              gvs_snapshots, gvs_quota_ledger, gvs_api_cache]


def upgrade(engine: Engine) -> None:
    """Migration aditiva: cria somente tabelas gvs_* (idempotente)."""
    metadata.create_all(engine, tables=GVS_TABLES, checkfirst=True)


def downgrade(engine: Engine) -> None:
    """Reverte a migration: remove somente tabelas gvs_*."""
    metadata.drop_all(engine, tables=list(reversed(GVS_TABLES)), checkfirst=True)


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------
# Store / quota ledger / cache / retenção
# --------------------------------------------------------------------------

class ScoutStore:
    def __init__(self, engine: Engine):
        self.engine = engine
        upgrade(engine)

    # perfis -------------------------------------------------------------
    def upsert_profile(self, profile: MonitoringProfile, now: datetime) -> None:
        with self.engine.begin() as conn:
            exists = conn.execute(select(gvs_profiles.c.profile_key).where(
                gvs_profiles.c.profile_key == profile.profile_key)).first()
            values = dict(channel_handle=profile.channel_handle, active=profile.active,
                          config_json=json.dumps(profile.to_dict()), updated_at=now)
            if exists:
                conn.execute(gvs_profiles.update().where(
                    gvs_profiles.c.profile_key == profile.profile_key).values(**values))
            else:
                conn.execute(gvs_profiles.insert().values(
                    profile_key=profile.profile_key, **values))

    def seed_default_profiles(self, now: datetime) -> None:
        for p in default_profiles():
            self.upsert_profile(p, now)

    def get_profile(self, profile_key: str) -> Optional[MonitoringProfile]:
        with self.engine.connect() as conn:
            row = conn.execute(select(gvs_profiles).where(
                gvs_profiles.c.profile_key == profile_key)).mappings().first()
        return MonitoringProfile.from_dict(json.loads(row["config_json"])) if row else None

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
        is_search = method == "search.list"
        if is_search and run_search_used + 1 > profile.run_search_budget:
            return False
        if run_units_used + units > profile.run_units_budget:
            return False
        day = self.quota_day(now)
        with self.engine.begin() as conn:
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
                              queries: List[str], reason: str, now: datetime) -> None:
        with self.engine.begin() as conn:
            conn.execute(gvs_country_results.insert().values(
                id=str(uuid.uuid4()), run_id=run_id, profile_key=profile.profile_key,
                target_country=country, candidates_found=found,
                candidates_evaluated=evaluated, eligible_count=eligible,
                absence=(eligible == 0), reason=reason,
                queries_json=json.dumps(queries), window_days=profile.window_days,
                min_views=profile.min_views, collected_at=now))

    def upsert_video(self, run_id: str, profile: MonitoringProfile, country: str,
                     video: Dict[str, Any], now: datetime) -> None:
        """Idempotente: mesmo (perfil, vídeo, país-alvo) não duplica;
        snapshot por execução guarda o histórico de métricas."""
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
                query_keyword=video["query_keyword"], eligible=video["eligible"],
                ineligibility_reasons=json.dumps(video["reasons"]),
                score=video["score"],
                score_components_json=json.dumps(video["score_components"]),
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
            res = conn.execute(delete(gvs_api_cache).where(gvs_api_cache.c.expires_at < now))
            counts["cache"] = res.rowcount or 0
        return counts

    # leitura p/ painel ------------------------------------------------------
    def ranking(self, profile_key: str, limit_per_country: int = 20) -> Dict[str, List[dict]]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(gvs_videos).where(
                gvs_videos.c.profile_key == profile_key,
                gvs_videos.c.eligible.is_(True)).order_by(
                gvs_videos.c.target_country, gvs_videos.c.score.desc())).mappings().all()
        out: Dict[str, List[dict]] = {}
        for r in rows:
            bucket = out.setdefault(r["target_country"], [])
            if len(bucket) < limit_per_country:
                bucket.append(dict(r))
        return out

    def panel_data(self, profile_key: str, now: datetime) -> Dict[str, Any]:
        with self.engine.connect() as conn:
            last_run = conn.execute(select(gvs_runs).where(
                gvs_runs.c.profile_key == profile_key).order_by(
                gvs_runs.c.started_at.desc())).mappings().first()
            absences = []
            if last_run:
                absences = [dict(r) for r in conn.execute(
                    select(gvs_country_results).where(
                        gvs_country_results.c.run_id == last_run["id"],
                        gvs_country_results.c.absence.is_(True))).mappings().all()]
        return {
            "profile_key": profile_key,
            "ranking": self.ranking(profile_key),
            "absences": absences,
            "last_run": dict(last_run) if last_run else None,
            "quota_today": self.quota_usage(now),
            "shadow_mode": True,
        }


# --------------------------------------------------------------------------
# Elegibilidade + score explicável
# --------------------------------------------------------------------------

def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def niche_matches(profile: MonitoringProfile, title: str, description: str,
                  tags: Sequence[str]) -> List[str]:
    haystack = _norm(" ".join([title or "", description or "", " ".join(tags or [])]))
    matched = []
    for kw in profile.keywords() + [profile.niche] + list(profile.sub_niches):
        k = _norm(kw)
        if k and k in haystack and kw not in matched:
            matched.append(kw)
    return matched


def evaluate_video(profile: MonitoringProfile, item: dict, query_keyword: str,
                   now: datetime) -> Dict[str, Any]:
    snippet = item.get("snippet", {}) or {}
    stats = item.get("statistics", {}) or {}
    details = item.get("contentDetails", {}) or {}
    pub_raw = snippet.get("publishedAt", "")
    try:
        published = datetime.fromisoformat(pub_raw.replace("Z", "+00:00")) if pub_raw else None
    except ValueError:
        published = None
    views = int(stats.get("viewCount", 0) or 0)
    likes = int(stats["likeCount"]) if "likeCount" in stats else None
    comments = int(stats["commentCount"]) if "commentCount" in stats else None
    declared = snippet.get("defaultAudioLanguage") or snippet.get("defaultLanguage")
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
    haystack = _norm(snippet.get("title", "") + " " + snippet.get("description", ""))
    if any(_norm(x) in haystack for x in profile.exclusion_keywords if x.strip()):
        reasons.append("termo_excluido")
    if declared and not declared.lower().startswith(profile.language.lower()):
        reasons.append(f"idioma_declarado_{declared}")

    age_days = max((now - published).total_seconds() / 86400.0, 0.0) if published else 0.0
    velocity = views / max(age_days, 1.0)  # proxy views/dia (rotulado)
    engagement = ((likes or 0) + (comments or 0)) / views if views else 0.0
    components = {
        "views_log": round(min(math.log10(max(views, 1)) / 7.0, 1.0) * 40, 2),
        "velocity_proxy": round(min(velocity / 100_000.0, 1.0) * 30, 2),
        "engagement": round(min(engagement / 0.05, 1.0) * 15, 2),
        "recency": round(max(1.0 - age_days / max(profile.window_days, 1), 0.0) * 10, 2),
        "niche_match": round(min(len(matches) / 3.0, 1.0) * 5, 2),
    }
    return {
        "video_id": item.get("id", ""), "title": snippet.get("title", ""),
        "channel_id": snippet.get("channelId", ""),
        "channel_title": snippet.get("channelTitle", ""),
        "published_at": published, "views": views, "likes": likes,
        "comments": comments,
        "duration_seconds": _parse_iso8601_duration(details.get("duration", "")),
        "declared_language": declared,
        "url": f"https://www.youtube.com/watch?v={item.get('id', '')}",
        "query_keyword": query_keyword, "eligible": not reasons, "reasons": reasons,
        "age_days": round(age_days, 2), "velocity_views_per_day_proxy": round(velocity, 2),
        "engagement_rate": round(engagement, 6), "niche_matches": matches,
        "score": round(sum(components.values()), 2), "score_components": components,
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
        if use_cache and not self._fixture_mode:
            cached = self.store.cache_get(method, params, now)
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
                    self.store.cache_put(method, params, payload, now, profile.cache_ttl_hours)
                return payload
            reason = _error_reason(payload)
            if reason in {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"} \
                    and status in (403, 429) and reason != "rateLimitExceeded":
                raise YouTubeApiStop("quota", f"YouTube quotaExceeded em {method}")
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
            mode: str = "live") -> Dict[str, Any]:
        now = now or datetime.now(timezone.utc)
        self.search_used = 0; self.units_used = 0
        self._fixture_mode = (mode == "dry_run")
        self.store.upsert_profile(profile, now)
        self.store.purge_expired(now, profile.retention_days)
        run_id = str(uuid.uuid4())
        self.store.start_run(run_id, profile, mode, now)
        published_after = (now - timedelta(days=profile.window_days)).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        status, error = "completed", None
        per_country: Dict[str, Any] = {}
        try:
            for country in profile.target_countries:
                per_country[country] = self._scan_country(
                    profile, country, run_id, now, published_after)
        except QuotaBudgetExceeded as exc:
            status, error = "partial", str(exc)
        except YouTubeApiStop as exc:
            status = "stopped_quota" if exc.kind == "quota" else \
                "stopped_auth" if exc.kind == "auth" else "failed"
            error = str(exc)
        self.store.finish_run(run_id, status, datetime.now(timezone.utc)
                              if mode == "live" else now,
                              self.search_used, self.units_used, error)
        return {"run_id": run_id, "status": status, "error": error, "mode": mode,
                "shadow_mode": True, "quota_search_calls": self.search_used,
                "quota_units": self.units_used, "countries": per_country,
                "ranking": {c: [self._public(v) for v in vs]
                            for c, vs in self.store.ranking(profile.profile_key).items()}}

    @staticmethod
    def _public(row: dict) -> dict:
        out = dict(row)
        for k in ("published_at", "first_seen_at", "last_seen_at"):
            if isinstance(out.get(k), datetime):
                out[k] = _aware(out[k]).isoformat()
        return out

    def _scan_country(self, profile: MonitoringProfile, country: str, run_id: str,
                      now: datetime, published_after: str) -> Dict[str, Any]:
        queries: List[str] = []
        candidate_ids: List[str] = []
        keyword_by_id: Dict[str, str] = {}
        eligible: List[Dict[str, Any]] = []
        evaluated = 0
        stop_reason = None
        try:
            for kw in profile.search_keywords():
                if len(eligible) >= profile.max_eligible_per_country:
                    break
                page_token = None
                for _page in range(profile.max_pages_per_keyword):
                    if len(candidate_ids) >= profile.max_candidates_per_country:
                        break
                    params: Dict[str, Any] = {
                        "part": "snippet", "q": kw, "type": "video",
                        "order": "viewCount", "publishedAfter": published_after,
                        "relevanceLanguage": profile.language, "regionCode": country,
                        "maxResults": min(profile.search_page_size, 50),
                    }
                    if page_token:
                        params["pageToken"] = page_token
                    queries.append(kw)
                    payload = self._call(profile, "search.list", "search", params, 1, now)
                    new_ids = []
                    for item in payload.get("items", []):
                        vid = (item.get("id") or {}).get("videoId")
                        if vid and vid not in keyword_by_id:
                            keyword_by_id[vid] = kw
                            candidate_ids.append(vid); new_ids.append(vid)
                    if new_ids:
                        evaluated += self._evaluate_batch(
                            profile, country, run_id, now, new_ids, keyword_by_id, eligible)
                    page_token = payload.get("nextPageToken")
                    if not page_token or len(eligible) >= profile.max_eligible_per_country:
                        break
        except (QuotaBudgetExceeded, YouTubeApiStop) as exc:
            stop_reason = str(exc)
            self._record_country(profile, country, run_id, now, candidate_ids,
                                 evaluated, eligible, queries, stop_reason)
            raise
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
                        evaluated, eligible, queries, reason) -> None:
        self.store.record_country_result(
            run_id, profile, country, len(candidate_ids), evaluated,
            len(eligible), sorted(set(queries)), reason, now)

    def _evaluate_batch(self, profile, country, run_id, now, video_ids,
                        keyword_by_id, eligible) -> int:
        evaluated = 0
        for i in range(0, len(video_ids), 50):
            batch = video_ids[i:i + 50]
            payload = self._call(profile, "videos.list", "videos", {
                "part": "snippet,statistics,contentDetails",
                "id": ",".join(batch)}, 1, now)
            for item in payload.get("items", []):
                video = evaluate_video(profile, item,
                                       keyword_by_id.get(item.get("id", ""), ""), now)
                self.store.upsert_video(run_id, profile, country, video, now)
                evaluated += 1
                if video["eligible"] and len(eligible) < profile.max_eligible_per_country:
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
                                    "tags": ["AI business"]},
                        "statistics": {"viewCount": str(views), "likeCount": "50000",
                                       "commentCount": "2000"},
                        "contentDetails": {"duration": "PT10M"}})
            return 200, {"items": items}
        return 404, {}
    return transport


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _engine_from_env(db_url: Optional[str]) -> Engine:
    url = db_url or os.getenv("DATABASE_URL") or "sqlite:///global_viral_scout.db"
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args)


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
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    store = ScoutStore(_engine_from_env(args.db_url))
    if args.seed_profiles:
        store.seed_default_profiles(now)
    if args.purge_expired:
        print(json.dumps(store.purge_expired(now), ensure_ascii=False)); return 0
    profile = store.get_profile(args.profile) or MonitoringProfile()
    if args.panel_json:
        print(json.dumps(store.panel_data(profile.profile_key, now),
                         ensure_ascii=False, default=str)); return 0
    if args.dry_run:
        scout = GlobalViralScout(store, api_key=None, transport=fixture_transport(now))
        result = scout.run(profile, now=now, mode="dry_run")
    else:
        api_key = os.getenv("YOUTUBE_API_KEY")
        if not api_key:
            print(json.dumps({"status": "blocked",
                              "error": "YOUTUBE_API_KEY ausente; use --dry-run ou "
                                       "configure a chave (leitura pública não exige OAuth)"},
                             ensure_ascii=False))
            return 2
        result = GlobalViralScout(store, api_key=api_key).run(profile, now=now, mode="live")
    print(json.dumps(result, ensure_ascii=False, default=str, indent=2))
    return 0 if result["status"] in {"completed", "partial"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
