import hashlib
import os
import time
from datetime import datetime, time as dt_time, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import event
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlmodel import Session, select

from cloud_hub.models import Channel, VideoJob, ViralTheme
from shared.logger import get_logger

logger = get_logger("GlobalScheduler")

# Janelas de Postagem (3 Longos + 9 Shorts por Canal) — horários LOCAIS do canal
POST_WINDOWS = {
    "US": {
        "long": [dt_time(11, 0), dt_time(16, 0), dt_time(20, 0)],
        "shorts": [
            dt_time(9, 0), dt_time(12, 0), dt_time(14, 0),
            dt_time(15, 0), dt_time(17, 0), dt_time(18, 0),
            dt_time(21, 0), dt_time(22, 0), dt_time(23, 0),
        ],
    },
    "France": {
        "long": [dt_time(10, 0), dt_time(15, 0), dt_time(19, 0)],
        "shorts": [
            dt_time(8, 0), dt_time(11, 0), dt_time(13, 0),
            dt_time(14, 0), dt_time(16, 0), dt_time(17, 0),
            dt_time(20, 0), dt_time(21, 0), dt_time(22, 0),
        ],
    },
    "Spain": {
        "long": [dt_time(10, 0), dt_time(15, 0), dt_time(19, 0)],
        "shorts": [
            dt_time(8, 0), dt_time(11, 0), dt_time(13, 0),
            dt_time(14, 0), dt_time(16, 0), dt_time(17, 0),
            dt_time(20, 0), dt_time(21, 0), dt_time(22, 0),
        ],
    },
    "Germany": {
        "long": [dt_time(9, 0), dt_time(14, 0), dt_time(18, 0)],
        "shorts": [
            dt_time(7, 0), dt_time(10, 0), dt_time(12, 0),
            dt_time(13, 0), dt_time(15, 0), dt_time(16, 0),
            dt_time(19, 0), dt_time(20, 0), dt_time(21, 0),
        ],
    },
    "Brazil": {
        "long": [dt_time(11, 0), dt_time(16, 0), dt_time(20, 0)],
        "shorts": [
            dt_time(9, 0), dt_time(12, 0), dt_time(14, 0),
            dt_time(15, 0), dt_time(17, 0), dt_time(18, 0),
            dt_time(21, 0), dt_time(22, 0), dt_time(23, 0),
        ],
    },
}

REGION_TIMEZONES = {
    "US": "America/New_York",
    "France": "Europe/Paris",
    "Spain": "Europe/Madrid",
    "Germany": "Europe/Berlin",
    "Brazil": "America/Sao_Paulo",
    "UK": "Europe/London",
    "Japan": "Asia/Tokyo",
    "UTC": "UTC",
}

DEFAULT_LONG_PROFILE = "STANDARD_10MIN"
DEFAULT_SHORT_PROFILE = "SHORTS"


def configure_engine_for_scheduler(engine) -> None:
    """Configura pragmas de concorrência em SQLite (WAL + busy_timeout) de forma idempotente."""
    if engine.dialect.name != "sqlite":
        return
    if getattr(engine, "_scheduler_sqlite_configured", False):
        return

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA busy_timeout=15000;")
            cursor.execute("PRAGMA foreign_keys=ON;")
        finally:
            cursor.close()

    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA journal_mode=WAL;")

    setattr(engine, "_scheduler_sqlite_configured", True)


def get_channel_timezone(channel: Channel) -> ZoneInfo:
    """Resolve o fuso horário IANA do canal sem nunca usar outro canal como fallback."""
    explicit_tz = (getattr(channel, "timezone", None) or "").strip()
    if explicit_tz:
        try:
            return ZoneInfo(explicit_tz)
        except ZoneInfoNotFoundError:
            logger.warning(
                "Timezone inválido '%s' no canal %s; tentando fallback por market_region.",
                explicit_tz,
                channel.id,
            )

    region = (getattr(channel, "market_region", None) or "").strip()
    tz_name = REGION_TIMEZONES.get(region, "UTC")
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def compute_topic_hash(topic: Optional[str]) -> str:
    """Calcula hash determinístico curto de um tópico normalizado."""
    normalized = " ".join((topic or "").strip().lower().split())
    if not normalized:
        return ""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def build_idempotency_key(
    *,
    channel_id: UUID | str,
    video_type: str,
    production_profile: str,
    scheduled_date_local: str,
    slot_index: Optional[int] = None,
    topic_hash: Optional[str] = None,
) -> str:
    """
    Constrói chave de idempotência determinística (SHA-256 hex, 64 chars).

    Considera:
    - channel_id
    - video_type
    - production_profile
    - scheduled_date_local
    - slot_index (para slots diários) e/ou topic_hash (quando aplicável)
    """
    ch = str(channel_id).strip().lower()
    vt = (video_type or "LONG").strip().upper()
    pp = (production_profile or DEFAULT_LONG_PROFILE).strip().upper()
    dt = (scheduled_date_local or "").strip()
    slot = "" if slot_index is None else str(int(slot_index))
    th = (topic_hash or "").strip().lower()
    canonical = f"v1|ch:{ch}|vt:{vt}|pp:{pp}|dt:{dt}|slot:{slot}|th:{th}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _resolve_production_profile(channel: Channel, video_type: str) -> str:
    vt = (video_type or "LONG").strip().upper()
    if vt == "SHORT":
        return DEFAULT_SHORT_PROFILE
    explicit = (getattr(channel, "production_profile", None) or "").strip()
    return explicit.upper() if explicit else DEFAULT_LONG_PROFILE


def _default_performance_metrics() -> Dict[str, float]:
    return {
        "ctr": 0.0,
        "hook_retention": 0.0,
        "average_view_duration": 0.0,
        "views_24h": 0,
    }


def _atomic_insert_video_job(session: Session, values: Dict[str, Any]) -> bool:
    """
    Insere um VideoJob de forma atômica usando ON CONFLICT (idempotency_key) DO NOTHING.
    Retorna True se o registro foi inserido, False se já existia (conflito de idempotência).
    """
    dialect_name = session.bind.dialect.name if session.bind is not None else "sqlite"
    if dialect_name == "postgresql":
        stmt = (
            pg_insert(VideoJob)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
        )
    else:
        stmt = (
            sqlite_insert(VideoJob)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
        )
    result = session.execute(stmt)
    return bool(result.rowcount and result.rowcount > 0)


class GlobalScheduler:
    def __init__(self, engine):
        self.engine = engine
        configure_engine_for_scheduler(self.engine)

    def get_adaptive_schedule(
        self,
        channel: Channel,
        video_type: str,
        index: int,
        now_utc: Optional[datetime] = None,
    ) -> Tuple[datetime, str]:
        """
        Calcula o horário de agendamento (em UTC) e a data local (YYYY-MM-DD)
        respeitando o fuso horário IANA do canal e transições de horário de verão (DST).
        """
        ref_utc = now_utc or datetime.now(timezone.utc)
        if ref_utc.tzinfo is None:
            ref_utc = ref_utc.replace(tzinfo=timezone.utc)
        else:
            ref_utc = ref_utc.astimezone(timezone.utc)

        tz = get_channel_timezone(channel)
        now_local = ref_utc.astimezone(tz)
        target_date_local = now_local.date() + timedelta(days=1)

        slot_key = "long" if video_type.lower() == "long" else "shorts"
        slots = POST_WINDOWS.get(channel.market_region, POST_WINDOWS["US"])[slot_key]
        slot = slots[index % len(slots)]

        # Constrói o horário local no timezone do canal (fold=0 para ambiguidades de DST)
        # e converte para UTC para persistência consistente.
        local_dt = datetime.combine(target_date_local, slot, tzinfo=tz)
        scheduled_at_utc = local_dt.astimezone(timezone.utc)
        return scheduled_at_utc, target_date_local.isoformat()

    def get_adaptive_time(
        self,
        region: str,
        video_type: str,
        index: int,
        now_utc: Optional[datetime] = None,
    ) -> datetime:
        """Wrapper compatível com assinaturas legadas baseado em market_region."""
        ref_utc = now_utc or datetime.now(timezone.utc)
        if ref_utc.tzinfo is None:
            ref_utc = ref_utc.replace(tzinfo=timezone.utc)
        tz_name = REGION_TIMEZONES.get(region, "UTC")
        try:
            tz = ZoneInfo(tz_name)
        except ZoneInfoNotFoundError:
            tz = ZoneInfo("UTC")
        tomorrow_local = ref_utc.astimezone(tz).date() + timedelta(days=1)
        slot_key = "long" if video_type.lower() == "long" else "shorts"
        slots = POST_WINDOWS.get(region, POST_WINDOWS["US"])[slot_key]
        slot = slots[index % len(slots)]
        return datetime.combine(tomorrow_local, slot, tzinfo=tz).astimezone(timezone.utc)

    def _resolve_topic(
        self,
        session: Session,
        channel: Channel,
        viral_themes: List[ViralTheme],
        slot_idx: int,
    ) -> str:
        if viral_themes:
            return viral_themes[slot_idx % len(viral_themes)].topic

        # Em homologação/mock, evita chamadas externas de rede no ViralScout
        mock_llm = (os.getenv("MOCK_LLM") or "").strip().lower() in {"1", "true", "yes"}
        if not mock_llm:
            try:
                from viral_scout import ViralScout

                scout = ViralScout()
                trending = scout.get_viral_videos(niche=channel.niche, days=30)
                if trending:
                    topic = trending[slot_idx % len(trending)]["title"]
                    new_theme = ViralTheme(
                        tenant_id=channel.tenant_id,
                        topic=topic,
                        niche=channel.niche,
                    )
                    session.add(new_theme)
                    print(f"✨ [SCOUT] Novo tema viral descoberto: {topic}")
                    return topic
            except Exception as e:
                print(f"⚠️ Erro ao buscar virais: {e}")

        return f"Latest {channel.niche} trends and automation secrets"

    def _schedule_channel(
        self,
        channel_id: UUID,
        now_utc: datetime,
    ) -> Tuple[int, int]:
        """
        Agenda o ciclo diário de um único canal em transação isolada com inserção atômica.
        Retorna (created_count, skipped_count).
        """
        created = 0
        skipped = 0

        with Session(self.engine) as session:
            channel = session.get(Channel, channel_id)
            if not channel or not channel.active:
                return 0, 0

            viral_themes = session.exec(
                select(ViralTheme).where(
                    ViralTheme.is_active == True,
                    ViralTheme.tenant_id == channel.tenant_id,
                )
            ).all()

            long_limit = 6 if viral_themes else 3
            shorts_per_long = 3
            long_profile = _resolve_production_profile(channel, "LONG")
            short_profile = _resolve_production_profile(channel, "SHORT")

            for i in range(long_limit):
                topic = self._resolve_topic(session, channel, viral_themes, i)
                scheduled_at_utc, scheduled_date_local = self.get_adaptive_schedule(
                    channel, "long", i, now_utc=now_utc
                )
                long_key = build_idempotency_key(
                    channel_id=channel.id,
                    video_type="LONG",
                    production_profile=long_profile,
                    scheduled_date_local=scheduled_date_local,
                    slot_index=i,
                )

                long_values = {
                    "id": uuid4(),
                    "channel_id": channel.id,
                    "topic": topic,
                    "status": "PENDING",
                    "is_master": True,
                    "is_cloned": False,
                    "scheduled_at": scheduled_at_utc,
                    "scheduled_date_local": scheduled_date_local,
                    "slot_index": i,
                    "idempotency_key": long_key,
                    "video_type": "LONG",
                    "production_profile": long_profile,
                    "target_language": channel.language,
                    "script_data": {},
                    "thumbnail_data": {},
                    "performance_metrics": _default_performance_metrics(),
                    "created_at": now_utc,
                    "updated_at": now_utc,
                }
                if _atomic_insert_video_job(session, long_values):
                    created += 1
                else:
                    skipped += 1

                for j in range(shorts_per_long):
                    s_idx = (i * shorts_per_long) + j
                    s_time_utc, s_date_local = self.get_adaptive_schedule(
                        channel, "shorts", s_idx, now_utc=now_utc
                    )
                    short_key = build_idempotency_key(
                        channel_id=channel.id,
                        video_type="SHORT",
                        production_profile=short_profile,
                        scheduled_date_local=s_date_local,
                        slot_index=s_idx,
                    )
                    short_values = {
                        "id": uuid4(),
                        "channel_id": channel.id,
                        "topic": f"SHORT: {topic}",
                        "status": "PENDING",
                        "is_master": False,
                        "is_cloned": False,
                        "parent_job_id": None,
                        "scheduled_at": s_time_utc,
                        "scheduled_date_local": s_date_local,
                        "slot_index": s_idx,
                        "idempotency_key": short_key,
                        "video_type": "SHORT",
                        "production_profile": short_profile,
                        "target_language": channel.language,
                        "script_data": {},
                        "thumbnail_data": {},
                        "performance_metrics": _default_performance_metrics(),
                        "created_at": now_utc,
                        "updated_at": now_utc,
                    }
                    if _atomic_insert_video_job(session, short_values):
                        created += 1
                    else:
                        skipped += 1

            session.commit()

        return created, skipped

    def run_daily_cycle(self, now_utc: Optional[datetime] = None) -> Dict[str, Any]:
        """
        Dispara a criação idempotente de 12 vídeos por canal (3 Long + 9 Shorts),
        ou 24 (6 Long + 18 Shorts) quando há ViralTheme ativo.
        Cada canal é processado em transação isolada com inserção atômica.
        """
        ref_utc = now_utc or datetime.now(timezone.utc)
        if ref_utc.tzinfo is None:
            ref_utc = ref_utc.replace(tzinfo=timezone.utc)
        else:
            ref_utc = ref_utc.astimezone(timezone.utc)

        with Session(self.engine) as read_session:
            channel_ids = list(
                read_session.exec(
                    select(Channel.id).where(Channel.active == True)
                ).all()
            )

        summary: Dict[str, Any] = {
            "channels_processed": 0,
            "created": 0,
            "skipped": 0,
            "errors": [],
        }

        for ch_id in channel_ids:
            try:
                created, skipped = self._schedule_channel(ch_id, ref_utc)
                summary["channels_processed"] += 1
                summary["created"] += created
                summary["skipped"] += skipped
            except Exception as e:
                logger.error("Erro ao agendar canal %s: %s", ch_id, e)
                summary["errors"].append({"channel_id": str(ch_id), "error": str(e)})

        return summary

    def check_viral_and_replicate(self):
        """Julgamento de Performance e Replicação Global."""
        try:
            from agents.analyst.performance_analyst import PerformanceAnalyst
        except ImportError:
            print("⚠️ PerformanceAnalyst não encontrado, pulando análise viral")
            return

        with Session(self.engine) as session:
            analyst = PerformanceAnalyst(session)

            all_masters = session.exec(
                select(VideoJob).where(
                    VideoJob.is_master == True,
                    VideoJob.status == "PUBLISHED",
                )
            ).all()

            for job in all_masters:
                analyst.decide_action(job)

                if job.viral_score is None or job.viral_score >= 1:
                    print(f"🌍 [Global Sync] Escalonando '{job.topic}' para canais internacionais...")
                    self._replicate_to_global(session, job)

            session.commit()

    def _replicate_to_global(self, session: Session, master_job: VideoJob):
        """Replica um vídeo de sucesso para todos os canais ativos de forma idempotente e atômica."""
        all_channels = session.exec(select(Channel).where(Channel.active == True)).all()
        now_utc = datetime.now(timezone.utc)
        topic_hash = compute_topic_hash(master_job.topic)

        for channel in all_channels:
            if channel.id == master_job.channel_id:
                continue

            profile = _resolve_production_profile(channel, master_job.video_type)
            clone_key = build_idempotency_key(
                channel_id=channel.id,
                video_type=master_job.video_type,
                production_profile=profile,
                scheduled_date_local=f"clone:{master_job.id}",
                topic_hash=topic_hash,
            )

            clone_values = {
                "id": uuid4(),
                "channel_id": channel.id,
                "topic": master_job.topic,
                "status": "PENDING",
                "is_master": False,
                "is_cloned": True,
                "parent_job_id": master_job.id,
                "video_type": master_job.video_type,
                "production_profile": profile,
                "target_language": channel.language,
                "idempotency_key": clone_key,
                "script_data": master_job.script_data if master_job.script_data else {},
                "thumbnail_data": {},
                "performance_metrics": _default_performance_metrics(),
                "created_at": now_utc,
                "updated_at": now_utc,
            }
            if _atomic_insert_video_job(session, clone_values):
                print(f"  → Clonado para {channel.name} ({channel.language})")

    def process_pending_jobs(self):
        """Monitora e executa os jobs PENDING um por um com isolamento de sessão."""
        try:
            from cloud_hub.core.copywriter import run_copywriter_phase
        except ImportError:
            print("⚠️ Copywriter não encontrado, pulando processamento")
            return

        import asyncio

        with Session(self.engine) as lookup_session:
            job_id = lookup_session.exec(
                select(VideoJob.id).where(VideoJob.status == "PENDING")
            ).first()

        if job_id:
            with Session(self.engine) as session:
                job = session.get(VideoJob, job_id)
                if not job:
                    return

                if not job.script_data:
                    print(f"\n🎬 [PROCESSOR] Iniciando Copywriting: {job.topic}")
                    try:
                        job.status = "THINKING"
                        session.add(job)
                        session.commit()
                        session.refresh(job)

                        asyncio.run(run_copywriter_phase(session, job))

                        job.status = "READY_FOR_EDIT"
                        session.add(job)
                        session.commit()
                        print(f"✅ Roteiro e Monetização concluídos para: {job.topic}")
                    except Exception as e:
                        print(f"❌ Erro no Copywriter: {e}")
                        session.rollback()

                        try:
                            job = session.get(VideoJob, job_id)
                            if job:
                                job.status = "FAILED"
                                job.error_message = str(e)
                                session.add(job)
                                session.commit()
                        except Exception:
                            pass
