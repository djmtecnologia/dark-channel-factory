"""
Job Lifecycle, Atomic Claim, Leases, Heartbeats, Fencing Tokens, State Machine,
Abandoned Job Recovery and Multi-Tenant Worker Security — Dark Channel Factory v2.7.6 (Prompt 3).
"""
from __future__ import annotations

import hashlib
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlmodel import Session, select

from agents.orchestrator.global_scheduler import configure_engine_for_scheduler
from cloud_hub.models import Channel, Tenant, VideoJob, VideoJobAttempt, WorkerNode
from shared.logger import get_logger

logger = get_logger("JobLifecycle")

# =============================================================================
# 1. CONFIGURAÇÃO DE LEASES E HEARTBEATS (DOCUMENTADA COM DEFAULTS)
# =============================================================================
DEFAULT_RENDER_LEASE_SECONDS = 900       # 15 minutos padrão para renderização/processamento
DEFAULT_UPLOAD_LEASE_SECONDS = 600       # 10 minutos padrão para upload
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 30  # 30 segundos entre heartbeats
DEFAULT_RECOVERY_BATCH_LIMIT = 50        # Limite de jobs verificados por ciclo de recuperação


def get_render_lease_seconds() -> int:
    raw = (os.getenv("JOB_RENDER_LEASE_SECONDS") or "").strip()
    if raw:
        val = int(raw)
        if val > 0:
            return val
    return DEFAULT_RENDER_LEASE_SECONDS


def get_upload_lease_seconds() -> int:
    raw = (os.getenv("JOB_UPLOAD_LEASE_SECONDS") or "").strip()
    if raw:
        val = int(raw)
        if val > 0:
            return val
    return DEFAULT_UPLOAD_LEASE_SECONDS


def get_heartbeat_interval_seconds() -> int:
    raw = (os.getenv("JOB_HEARTBEAT_INTERVAL_SECONDS") or "").strip()
    if raw:
        val = int(raw)
        if val > 0:
            return val
    return DEFAULT_HEARTBEAT_INTERVAL_SECONDS


def utc_now() -> datetime:
    """Retorna datetime UTC timezone-aware."""
    return datetime.now(timezone.utc)


def ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Garante que um datetime lido do SQLite ou PostgreSQL seja timezone-aware em UTC."""
    if dt is None:
        return None
    if isinstance(dt, str):
        norm = dt.strip().replace("Z", "+00:00")
        parsed = datetime.fromisoformat(norm)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _uuid_db_param(val: Optional[UUID | str], dialect_name: str) -> Optional[str]:
    """Formata UUID para bind parameter em SQL textual de acordo com a convenção do dialeto/SQLModel."""
    if val is None:
        return None
    u = val if isinstance(val, UUID) else UUID(str(val))
    if dialect_name == "sqlite":
        return u.hex
    return str(u)


# =============================================================================
# 2. STATE MACHINE CENTRALIZADA
# =============================================================================
class JobState(str, Enum):
    QUEUED = "QUEUED"
    CLAIMED = "CLAIMED"
    PROCESSING = "PROCESSING"
    RENDERED = "RENDERED"
    QC_PENDING = "QC_PENDING"
    QC_APPROVED = "QC_APPROVED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED_FOR_PUBLISH = "APPROVED_FOR_PUBLISH"
    UPLOADING = "UPLOADING"
    PUBLISHED = "PUBLISHED"
    UPLOAD_UNKNOWN = "UPLOAD_UNKNOWN"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


# Mapeamento de estados legados para os estados canônicos da State Machine
LEGACY_STATE_ALIASES: Dict[str, str] = {
    "PENDING": JobState.QUEUED.value,
    "THINKING": JobState.QUEUED.value,
    "DRAFTED": JobState.QUEUED.value,
    "APPROVED": JobState.QUEUED.value,
    "READY_FOR_EDIT": JobState.QUEUED.value,
    "PENDING_TRANSLATION": JobState.QUEUED.value,
    "RENDERING": JobState.PROCESSING.value,
    "PENDING_UPLOAD": JobState.APPROVED_FOR_PUBLISH.value,
    "FAILED_QC": JobState.FAILED.value,
    "FAILED_UPLOAD": JobState.FAILED.value,
}

# Estados elegíveis no banco para aquisição inicial (claim de render/processamento)
CLAIMABLE_RENDER_DB_STATUSES: Tuple[str, ...] = (
    JobState.QUEUED.value,
    "READY_FOR_EDIT",
    "APPROVED",
    "DRAFTED",
)

# Estados elegíveis no banco para aquisição de upload (somente após aprovação humana)
CLAIMABLE_UPLOAD_DB_STATUSES: Tuple[str, ...] = (
    JobState.APPROVED_FOR_PUBLISH.value,
    "PENDING_UPLOAD",
)

# Estados em que um worker detém tentativa ativa e pode enviar heartbeats
ACTIVE_WORKER_STATES: Set[str] = {
    JobState.CLAIMED.value,
    JobState.PROCESSING.value,
    JobState.RENDERED.value,
    JobState.QC_PENDING.value,
    JobState.QC_APPROVED.value,
    JobState.UPLOADING.value,
}

# Estados terminais (não podem ser reabertos arbitrariamente)
TERMINAL_STATES: Set[str] = {
    JobState.PUBLISHED.value,
    JobState.FAILED.value,
    JobState.CANCELLED.value,
}

# Grafo estrito de transições permitidas (sobre estados normalizados)
# Regra crítica: QC_APPROVED -> AWAITING_APPROVAL -> APPROVED_FOR_PUBLISH -> UPLOADING -> PUBLISHED.
# NUNCA permite saltar de RENDERED / QC_APPROVED direto para UPLOADING ou PUBLISHED sem aprovação humana.
# NUNCA permite retry automático a partir de UPLOAD_UNKNOWN.
ALLOWED_STATE_TRANSITIONS: Dict[str, Set[str]] = {
    JobState.QUEUED.value: {
        JobState.CLAIMED.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.CLAIMED.value: {
        JobState.PROCESSING.value,
        JobState.UPLOADING.value,
        JobState.QUEUED.value,  # Recuperação segura de claim antes de upload
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.PROCESSING.value: {
        JobState.RENDERED.value,
        JobState.QUEUED.value,  # Recuperação segura de render abandonado
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.RENDERED.value: {
        JobState.QC_PENDING.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.QC_PENDING.value: {
        JobState.QC_APPROVED.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.QC_APPROVED.value: {
        JobState.AWAITING_APPROVAL.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.AWAITING_APPROVAL.value: {
        JobState.APPROVED_FOR_PUBLISH.value,  # Exige aprovação humana/administrativa explícita
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.APPROVED_FOR_PUBLISH.value: {
        JobState.CLAIMED.value,
        JobState.UPLOADING.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.UPLOADING.value: {
        JobState.PUBLISHED.value,       # Exige published_url externa válida
        JobState.UPLOAD_UNKNOWN.value,  # Queda/expiração/erro inconclusivo durante upload
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.UPLOAD_UNKNOWN.value: {
        # Bloqueado contra retry automático! Só sai mediante reconciliação explícita + prova Watchdog
        JobState.PUBLISHED.value,
        JobState.APPROVED_FOR_PUBLISH.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.PUBLISHED.value: set(),  # Terminal estrito
    JobState.FAILED.value: set(),     # Terminal estrito
    JobState.CANCELLED.value: set(),  # Terminal estrito
}


# =============================================================================
# 3. EXCEÇÕES DE DOMÍNIO DO CICLO DE VIDA
# =============================================================================
class JobLifecycleError(RuntimeError):
    """Exceção base do ciclo de vida de jobs."""
    status_code: int = 400


class WorkerAuthenticationError(JobLifecycleError):
    """Falha de autenticação do worker (401)."""
    status_code: int = 401


class WorkerAuthorizationError(JobLifecycleError):
    """Falha de permissão/isolamento multi-tenant ou canal (403)."""
    status_code: int = 403


class JobNotFoundError(JobLifecycleError):
    """Job ou tentativa não encontrada (404)."""
    status_code: int = 404


class FencingTokenConflictError(JobLifecycleError):
    """Fencing token antigo, attempt_id divergente ou lease perdido (409)."""
    status_code: int = 409


class InvalidStateTransitionError(JobLifecycleError):
    """Transição inválida na máquina de estados ou publicação sem aprovação (409/422)."""
    status_code: int = 409


def normalize_job_state(raw_status: Optional[str]) -> str:
    """Normaliza status legado ou canônico para o estado correspondente da State Machine."""
    s = (raw_status or "").strip().upper()
    if not s:
        return JobState.QUEUED.value
    if s in LEGACY_STATE_ALIASES:
        return LEGACY_STATE_ALIASES[s]
    return s


def validate_state_transition(
    current_status: Optional[str],
    target_status: str,
    *,
    is_human_approval: bool = False,
    is_reconciliation_verified: bool = False,
    published_url: Optional[str] = None,
) -> str:
    """
    Valida de forma centralizada qualquer transição de estado do VideoJob.
    Retorna o target_status canônico validado ou levanta InvalidStateTransitionError.
    """
    raw_target = (target_status or "").strip().upper()
    # Bloqueia estados completamente desconhecidos
    valid_canonical = {st.value for st in JobState}
    if raw_target in LEGACY_STATE_ALIASES:
        canonical_target = LEGACY_STATE_ALIASES[raw_target]
    elif raw_target in valid_canonical:
        canonical_target = raw_target
    else:
        raise InvalidStateTransitionError(f"Estado de destino inválido ou desconhecido: '{target_status}'")

    canonical_current = normalize_job_state(current_status)

    # 1. Estado terminal nunca pode ser reaberto
    if canonical_current in TERMINAL_STATES:
        raise InvalidStateTransitionError(
            f"Estado terminal '{canonical_current}' não pode transicionar para '{canonical_target}'"
        )

    # 2. UPLOAD_UNKNOWN nunca permite retry ou mudança por worker comum sem reconciliação verificada
    if canonical_current == JobState.UPLOAD_UNKNOWN.value and not is_reconciliation_verified:
        raise InvalidStateTransitionError(
            "Job em UPLOAD_UNKNOWN está bloqueado contra retry ou alteração sem reconciliação verificada"
        )

    # 3. Aprovação para publicação exige ação humana/administrativa explícita (workers não podem auto-aprovar)
    if canonical_target == JobState.APPROVED_FOR_PUBLISH.value and not (is_human_approval or is_reconciliation_verified):
        raise InvalidStateTransitionError(
            "Transição para APPROVED_FOR_PUBLISH exige aprovação humana explícita"
        )

    # 4. PUBLISHED exige a partir de UPLOADING (ou reconciliação de UPLOAD_UNKNOWN) + URL externa válida
    if canonical_target == JobState.PUBLISHED.value:
        if canonical_current not in {JobState.UPLOADING.value, JobState.UPLOAD_UNKNOWN.value}:
            raise InvalidStateTransitionError(
                f"Proibido publicar diretamente a partir de '{canonical_current}' sem passar pelo fluxo de aprovação e upload"
            )
        clean_url = (published_url or "").strip()
        if not clean_url or not (
            clean_url.startswith("https://youtube.com/")
            or clean_url.startswith("https://www.youtube.com/")
            or clean_url.startswith("https://youtu.be/")
        ):
            raise InvalidStateTransitionError(
                "Estado PUBLISHED exige confirmação externa válida (published_url do YouTube)"
            )

    # 5. Verifica grafo de transições permitidas
    allowed = ALLOWED_STATE_TRANSITIONS.get(canonical_current, set())
    if canonical_target not in allowed:
        raise InvalidStateTransitionError(
            f"Transição de estado inválida: '{canonical_current}' -> '{canonical_target}'"
        )

    return canonical_target


# =============================================================================
# 4. AUTENTICAÇÃO E AUTORIZAÇÃO MULTI-TENANT DE WORKERS
# =============================================================================
def hash_worker_token(raw_token: str) -> str:
    """Gera hash SHA-256 determinístico para token de worker (nunca armazena ou loga o token em claro)."""
    if not raw_token or not isinstance(raw_token, str) or not raw_token.strip():
        raise ValueError("Token de worker inválido")
    return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()


def register_worker_node(
    session: Session,
    *,
    worker_id: str,
    tenant_id: UUID,
    raw_token: str,
    channel_id: Optional[UUID] = None,
    active: bool = True,
) -> WorkerNode:
    """Registra ou atualiza credenciais de um worker vinculado a um tenant (e opcionalmente a um canal)."""
    clean_wid = (worker_id or "").strip()
    if not clean_wid:
        raise ValueError("worker_id obrigatório")

    if channel_id is not None:
        channel = session.get(Channel, channel_id)
        if not channel or channel.tenant_id != tenant_id:
            raise WorkerAuthorizationError(
                "Canal especificado para o worker não pertence ao tenant informado"
            )

    token_digest = hash_worker_token(raw_token)
    existing = session.exec(select(WorkerNode).where(WorkerNode.worker_id == clean_wid)).first()
    if existing:
        existing.tenant_id = tenant_id
        existing.channel_id = channel_id
        existing.token_hash = token_digest
        existing.active = active
        session.add(existing)
        session.commit()
        session.refresh(existing)
        return existing

    node = WorkerNode(
        worker_id=clean_wid,
        tenant_id=tenant_id,
        channel_id=channel_id,
        token_hash=token_digest,
        active=active,
    )
    session.add(node)
    session.commit()
    session.refresh(node)
    return node


def authenticate_worker(
    session: Session,
    *,
    worker_id: Optional[str],
    raw_token: Optional[str],
) -> WorkerNode:
    """
    Autentica um worker validando worker_id + token no servidor.
    Não expõe tokens em mensagens de erro nem logs.
    """
    clean_wid = (worker_id or "").strip()
    clean_tok = (raw_token or "").strip()
    if not clean_wid or not clean_tok:
        raise WorkerAuthenticationError("Credenciais de worker ausentes (X-Worker-ID e Authorization/X-Worker-Token obrigatórios)")

    node = session.exec(select(WorkerNode).where(WorkerNode.worker_id == clean_wid)).first()
    if not node:
        raise WorkerAuthenticationError("Worker não autenticado ou credenciais inválidas")

    expected_hash = node.token_hash or ""
    actual_hash = hash_worker_token(clean_tok)
    if not secrets.compare_digest(expected_hash, actual_hash):
        raise WorkerAuthenticationError("Worker não autenticado ou credenciais inválidas")

    if not node.active:
        raise WorkerAuthorizationError("Worker inativo ou revogado")

    return node


# =============================================================================
# 5. ATOMIC CLAIM, LEASE, HEARTBEAT, FENCING & RECOVERY
# =============================================================================
@dataclass(frozen=True)
class ClaimedJobBundle:
    """Resultado imutável de um claim atômico bem-sucedido."""
    job_id: UUID
    attempt_id: UUID
    worker_id: str
    tenant_id: UUID
    channel_id: UUID
    attempt_number: int
    fencing_token: int
    status: str
    claimed_at: datetime
    lease_expires_at: datetime
    topic: Optional[str]
    video_type: str
    production_profile: Optional[str]
    target_language: str
    niche: str
    script_data: Dict[str, Any]
    thumbnail_data: Dict[str, Any]
    injected_affiliate_url: Optional[str]
    scheduled_at: Optional[datetime]

    def to_api_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "job_id": str(self.job_id),
            "attempt_id": str(self.attempt_id),
            "worker_id": self.worker_id,
            "tenant_id": str(self.tenant_id),
            "channel_id": str(self.channel_id),
            "attempt_number": self.attempt_number,
            "fencing_token": self.fencing_token,
            "claimed_at": self.claimed_at.isoformat(),
            "lease_expires_at": self.lease_expires_at.isoformat(),
            "topic": self.topic,
            "niche": self.niche,
            "language": self.target_language,
            "script_data": self.script_data,
            "thumbnail_data": self.thumbnail_data,
            "injected_url": self.injected_affiliate_url,
            "scheduled_at": self.scheduled_at.isoformat() if self.scheduled_at else None,
            "video_type": self.video_type,
            "production_profile": self.production_profile,
        }


def _begin_atomic_write_transaction(session: Session) -> str:
    """
    Inicia transação de escrita com bloqueio apropriado por dialeto:
    - SQLite: verifica o estado transacional real da conexão DBAPI (raw sqlite3)
      antes de emitir BEGIN IMMEDIATE, garantindo aquisição do lock RESERVED
      antes de qualquer leitura de candidatos — contornando o autobegin da
      camada SQLAlchemy (que já marca conn.in_transaction() como True antes
      do pysqlite iniciar a transação física).
    - PostgreSQL: transação padrão (combinada com FOR UPDATE SKIP LOCKED / UPDATE condicional).
    """
    bind = session.get_bind()
    dialect_name = bind.dialect.name if bind is not None else "sqlite"
    if dialect_name == "sqlite":
        configure_engine_for_scheduler(bind)
        conn = session.connection()
        raw_dbapi = getattr(conn.connection, "dbapi_connection", None) or getattr(
            conn.connection, "driver_connection", None
        )
        raw_in_tx = bool(getattr(raw_dbapi, "in_transaction", False)) if raw_dbapi is not None else False
        if not raw_in_tx:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
    return dialect_name


# =============================================================================
# 4.5 NORMALIZAÇÃO E VALIDAÇÃO REGIONAL (MARKET_REGION)
# =============================================================================
MARKET_REGION_ALIASES: Dict[str, str] = {
    "EN": "EN",
    "EN-US": "EN",
    "EN-GB": "EN",
    "US": "EN",
    "USA": "EN",
    "UK": "EN",
    "NORTH AMERICA": "EN",
    "NORTH-AMERICA": "EN",
    "FR": "FR",
    "FR-FR": "FR",
    "FRANCE": "FR",
    "ES": "ES",
    "ES-ES": "ES",
    "SPAIN": "ES",
    "LATAM": "ES",
    "DE": "DE",
    "DE-DE": "DE",
    "GERMANY": "DE",
    "PT": "PT",
    "PT-BR": "PT",
    "BR": "PT",
    "BRAZIL": "PT",
    "BRASIL": "PT",
}

MULTI_REGION_TOKENS: Set[str] = {"ALL", "MULTI", "GLOBAL", "*"}


def normalize_market_region(raw_region: Optional[str]) -> Optional[str]:
    """
    Normaliza uma string de market_region / idioma para código regional canônico
    (EN, FR, ES, DE, PT) ou 'MULTI' para escopo explícito multi-região.
    Retorna None se vazio/None. Levanta WorkerAuthorizationError se desconhecido.
    """
    if raw_region is None:
        return None
    cleaned = " ".join(str(raw_region).strip().replace("_", "-").upper().split())
    if not cleaned:
        return None
    if cleaned in MULTI_REGION_TOKENS:
        return "MULTI"
    if cleaned in MARKET_REGION_ALIASES:
        return MARKET_REGION_ALIASES[cleaned]
    prefix = cleaned.split("-")[0]
    if prefix in MARKET_REGION_ALIASES:
        return MARKET_REGION_ALIASES[prefix]
    raise WorkerAuthorizationError(f"market_region inválido ou não suportado: '{raw_region}'")


def resolve_channel_canonical_region(channel: Channel) -> Optional[str]:
    """Deriva a região canônica (EN, FR, ES, DE, PT) de um canal a partir de language/identifier/market_region."""
    for candidate in (
        getattr(channel, "language", None),
        getattr(channel, "identifier", None),
        getattr(channel, "market_region", None),
    ):
        if not candidate:
            continue
        try:
            norm = normalize_market_region(candidate)
            if norm and norm != "MULTI":
                return norm
        except WorkerAuthorizationError:
            continue
    return None


def claim_next_job_atomic(
    session: Session,
    *,
    worker: WorkerNode,
    requested_channel_id: Optional[UUID] = None,
    requested_tenant_id: Optional[UUID] = None,
    requested_market_region: Optional[str] = None,
    allow_multi_region: bool = False,
    claim_phase: str = "RENDER",
    lease_seconds: Optional[int] = None,
    now_utc: Optional[datetime] = None,
) -> Optional[ClaimedJobBundle]:
    """
    Adquire atomicamente o próximo job elegível para o worker autenticado.

    Invariantes garantidas na MESMA transação do banco:
    1. Valida que o worker está ativo e pertence ao tenant autorizado.
    2. Rejeita tentativa de acessar outro tenant ou outro canal fora do escopo do worker.
    3. Não faz SELECT seguido de liberação de transação: a seleção e o UPDATE condicional
       com incremento monotônico de fencing_token e inserção de VideoJobAttempt ocorrem
       dentro da mesma transação atômica.
    4. Verifica ausência de outra tentativa ativa (active_attempt_id IS NULL e índice parcial UNIQUE).
    5. Verifica que lease anterior é inexistente ou expirado.
    """
    if not worker.active:
        raise WorkerAuthorizationError("Worker inativo não pode adquirir jobs")

    # Proíbe cliente de forçar tenant_id diferente do worker autenticado
    if requested_tenant_id is not None and requested_tenant_id != worker.tenant_id:
        raise WorkerAuthorizationError(
            "Violação de isolamento multi-tenant: worker não pode requisitar jobs de outro tenant"
        )

    # Validação estrita de escopo de canal e região (no servidor)
    normalized_region = normalize_market_region(requested_market_region)
    effective_channel_id: Optional[UUID] = worker.channel_id
    worker_bound_channel: Optional[Channel] = None

    if worker.channel_id is not None:
        worker_bound_channel = session.get(Channel, worker.channel_id)
        if not worker_bound_channel or worker_bound_channel.tenant_id != worker.tenant_id:
            raise WorkerAuthorizationError(
                "Violação de isolamento de canal: canal vinculado ao worker inválido ou de outro tenant"
            )
        if normalized_region is not None:
            bound_region = resolve_channel_canonical_region(worker_bound_channel)
            if normalized_region == "MULTI":
                raise WorkerAuthorizationError(
                    "Violação de escopo regional: worker vinculado a canal único não possui autorização multi-região"
                )
            if bound_region is not None and normalized_region != bound_region:
                raise WorkerAuthorizationError(
                    f"Violação de escopo regional: worker autorizado para '{bound_region}' não pode reivindicar '{normalized_region}'"
                )

    if requested_channel_id is not None:
        if worker.channel_id is not None and requested_channel_id != worker.channel_id:
            raise WorkerAuthorizationError(
                "Violação de escopo de canal: worker está vinculado exclusivamente a outro canal"
            )
        ch = session.get(Channel, requested_channel_id)
        if not ch or ch.tenant_id != worker.tenant_id:
            raise WorkerAuthorizationError(
                "Violação de isolamento de canal: canal não pertence ao tenant do worker autenticado"
            )
        if normalized_region is not None and normalized_region != "MULTI":
            ch_region = resolve_channel_canonical_region(ch)
            if ch_region is not None and ch_region != normalized_region:
                raise WorkerAuthorizationError(
                    f"Violação de escopo regional: canal '{ch.identifier}' ({ch_region}) diverge de market_region='{normalized_region}'"
                )
        effective_channel_id = requested_channel_id

    if normalized_region == "MULTI" and not allow_multi_region:
        raise WorkerAuthorizationError(
            "Escopo multi-região não autorizado explicitamente para este worker"
        )

    phase_upper = (claim_phase or "RENDER").strip().upper()
    if phase_upper == "UPLOAD":
        eligible_statuses = CLAIMABLE_UPLOAD_DB_STATUSES
        effective_lease_sec = lease_seconds if (lease_seconds and lease_seconds > 0) else get_upload_lease_seconds()
    else:
        eligible_statuses = CLAIMABLE_RENDER_DB_STATUSES
        effective_lease_sec = lease_seconds if (lease_seconds and lease_seconds > 0) else get_render_lease_seconds()

    ref_now = ensure_utc(now_utc) or utc_now()
    lease_exp = ref_now + timedelta(seconds=effective_lease_sec)

    dialect_name = _begin_atomic_write_transaction(session)

    # Verifica no banco que o worker continua ativo na mesma transação
    db_worker = session.exec(
        select(WorkerNode).where(
            WorkerNode.worker_id == worker.worker_id,
            WorkerNode.tenant_id == worker.tenant_id,
            WorkerNode.active == True,
        )
    ).first()
    if not db_worker:
        raise WorkerAuthorizationError("Worker não encontrado ou desativado")

    # Resolve canais autorizados para a região solicitada (quando aplicável)
    allowed_region_channel_ids: Optional[List[UUID]] = None
    if normalized_region is not None and normalized_region != "MULTI":
        tenant_channels = session.exec(
            select(Channel).where(
                Channel.tenant_id == worker.tenant_id,
                Channel.active == True,
            )
        ).all()
        allowed_region_channel_ids = [
            c.id for c in tenant_channels if resolve_channel_canonical_region(c) == normalized_region
        ]
        if not allowed_region_channel_ids:
            session.commit()
            return None

    # Monta query de candidatos elegíveis restrita ao tenant (e canal/região, se aplicável) do worker
    stmt = (
        select(VideoJob, Channel)
        .join(Channel, VideoJob.channel_id == Channel.id)
        .where(
            Channel.tenant_id == worker.tenant_id,
            Channel.active == True,
            VideoJob.status.in_(eligible_statuses),
            VideoJob.active_attempt_id.is_(None),
        )
        .order_by(VideoJob.created_at.asc())
    )
    if effective_channel_id is not None:
        stmt = stmt.where(VideoJob.channel_id == effective_channel_id)
    if allowed_region_channel_ids is not None:
        stmt = stmt.where(VideoJob.channel_id.in_(allowed_region_channel_ids))

    if dialect_name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)

    candidates = session.exec(stmt.limit(5)).all()
    if not candidates:
        session.commit()
        return None

    for candidate_job, candidate_channel in candidates:
        # Verifica lease anterior expirado ou inexistente
        existing_lease = ensure_utc(candidate_job.lease_expires_at)
        if existing_lease is not None and existing_lease > ref_now:
            continue

        # Verifica ausência de qualquer tentativa ativa na tabela video_job_attempts
        active_attempt_exists = session.exec(
            select(VideoJobAttempt.attempt_id).where(
                VideoJobAttempt.job_id == candidate_job.id,
                VideoJobAttempt.is_active == True,
            )
        ).first()
        if active_attempt_exists is not None:
            continue

        new_attempt_id = uuid4()
        prev_fencing = int(candidate_job.fencing_token or 0)
        prev_attempts = int(candidate_job.attempt_count or 0)
        new_fencing = prev_fencing + 1
        new_attempt_number = prev_attempts + 1

        # UPDATE condicional atômico no banco validando estado, active_attempt_id IS NULL e fencing_token anterior
        status_placeholders = ", ".join(f":st_{idx}" for idx in range(len(eligible_statuses)))
        status_params = {f"st_{idx}": st_val for idx, st_val in enumerate(eligible_statuses)}

        update_sql = text(
            f"""
            UPDATE video_jobs
            SET status = :new_status,
                worker_id = :worker_id,
                active_attempt_id = :active_attempt_id,
                attempt_count = COALESCE(attempt_count, 0) + 1,
                fencing_token = COALESCE(fencing_token, 0) + 1,
                heartbeat_at = :now_ts,
                lease_expires_at = :lease_exp,
                updated_at = :now_ts
            WHERE id = :job_id
              AND channel_id = :channel_id
              AND status IN ({status_placeholders})
              AND active_attempt_id IS NULL
              AND COALESCE(fencing_token, 0) = :expected_prev_fencing
              AND (lease_expires_at IS NULL OR lease_expires_at <= :now_ts)
            """
        )

        params: Dict[str, Any] = {
            "new_status": JobState.CLAIMED.value,
            "worker_id": worker.worker_id,
            "active_attempt_id": _uuid_db_param(new_attempt_id, dialect_name),
            "now_ts": ref_now,
            "lease_exp": lease_exp,
            "job_id": _uuid_db_param(candidate_job.id, dialect_name),
            "channel_id": _uuid_db_param(candidate_channel.id, dialect_name),
            "expected_prev_fencing": prev_fencing,
            **status_params,
        }

        res = session.execute(update_sql, params)
        if not res.rowcount or res.rowcount != 1:
            # Outro worker conquistou este candidato simultaneamente; tenta o próximo
            continue

        # Cria o registro persistente da tentativa na mesma transação
        attempt = VideoJobAttempt(
            attempt_id=new_attempt_id,
            job_id=candidate_job.id,
            worker_id=worker.worker_id,
            tenant_id=worker.tenant_id,
            channel_id=candidate_channel.id,
            attempt_number=new_attempt_number,
            fencing_token=new_fencing,
            status=JobState.CLAIMED.value,
            is_active=True,
            claimed_at=ref_now,
            started_at=None,
            heartbeat_at=ref_now,
            lease_expires_at=lease_exp,
            finished_at=None,
            error_message=None,
        )
        session.add(attempt)
        db_worker.last_seen_at = ref_now
        session.add(db_worker)

        try:
            session.commit()
        except (IntegrityError, OperationalError) as exc:
            session.rollback()
            logger.warning("Conflito transacional durante atomic claim para job %s: %s", candidate_job.id, exc)
            return None

        return ClaimedJobBundle(
            job_id=candidate_job.id,
            attempt_id=new_attempt_id,
            worker_id=worker.worker_id,
            tenant_id=worker.tenant_id,
            channel_id=candidate_channel.id,
            attempt_number=new_attempt_number,
            fencing_token=new_fencing,
            status=JobState.CLAIMED.value,
            claimed_at=ref_now,
            lease_expires_at=lease_exp,
            topic=candidate_job.topic,
            video_type=candidate_job.video_type,
            production_profile=candidate_job.production_profile,
            target_language=candidate_job.target_language or candidate_channel.language,
            niche=candidate_channel.niche,
            script_data=candidate_job.script_data or {},
            thumbnail_data=candidate_job.thumbnail_data or {},
            injected_affiliate_url=candidate_job.injected_affiliate_url,
            scheduled_at=ensure_utc(candidate_job.scheduled_at),
        )

    session.commit()
    return None


def renew_attempt_heartbeat(
    session: Session,
    *,
    worker: WorkerNode,
    job_id: UUID,
    attempt_id: UUID,
    fencing_token: int,
    lease_seconds: Optional[int] = None,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Renova atomicamente o lease (heartbeat) de uma tentativa em execução.
    Valida no banco, na mesma transação:
    - job_id
    - attempt_id
    - worker_id
    - fencing_token
    - tenant_id
    - channel_id
    - status atual (deve ser estado ativo de worker)
    - lease atual não expirado (ou não assumido por outra tentativa)
    """
    if fencing_token <= 0:
        raise FencingTokenConflictError("fencing_token inválido ou ausente")

    ref_now = ensure_utc(now_utc) or utc_now()
    dialect_name = _begin_atomic_write_transaction(session)

    job = session.get(VideoJob, job_id)
    if not job:
        session.rollback()
        raise JobNotFoundError(f"Job {job_id} não encontrado")

    channel = session.get(Channel, job.channel_id)
    if not channel or channel.tenant_id != worker.tenant_id:
        session.rollback()
        raise WorkerAuthorizationError("Não autorizado: job pertence a outro tenant")

    if worker.channel_id is not None and channel.id != worker.channel_id:
        session.rollback()
        raise WorkerAuthorizationError("Não autorizado: job pertence a outro canal fora do escopo do worker")

    attempt = session.get(VideoJobAttempt, attempt_id)
    if not attempt or attempt.job_id != job.id:
        session.rollback()
        raise FencingTokenConflictError("attempt_id inválido ou não pertence ao job informado")

    if attempt.tenant_id != worker.tenant_id or attempt.channel_id != channel.id:
        session.rollback()
        raise WorkerAuthorizationError("Inconsistência de tenant/channel na tentativa")

    if attempt.worker_id != worker.worker_id or job.worker_id != worker.worker_id:
        session.rollback()
        raise WorkerAuthorizationError("Worker não é o proprietário desta tentativa")

    if int(job.fencing_token or 0) != int(fencing_token) or int(attempt.fencing_token) != int(fencing_token):
        session.rollback()
        raise FencingTokenConflictError(
            f"Fencing token obsoleto ou inválido: recebido={fencing_token}, atual={job.fencing_token}"
        )

    if job.active_attempt_id != attempt.attempt_id or not attempt.is_active:
        session.rollback()
        raise FencingTokenConflictError("Tentativa não está mais ativa")

    norm_status = normalize_job_state(job.status)
    if norm_status not in ACTIVE_WORKER_STATES:
        session.rollback()
        raise FencingTokenConflictError(
            f"Heartbeat rejeitado: job está no estado '{job.status}' (não permite renovação de lease)"
        )

    current_exp = ensure_utc(job.lease_expires_at) or ensure_utc(attempt.lease_expires_at)
    if current_exp is not None and current_exp <= ref_now:
        session.rollback()
        raise FencingTokenConflictError("Lease já expirou; renovação via heartbeat rejeitada")

    if norm_status == JobState.UPLOADING.value:
        eff_lease_sec = lease_seconds if (lease_seconds and lease_seconds > 0) else get_upload_lease_seconds()
    else:
        eff_lease_sec = lease_seconds if (lease_seconds and lease_seconds > 0) else get_render_lease_seconds()

    new_exp = ref_now + timedelta(seconds=eff_lease_sec)

    # UPDATE atômico validando fencing_token, active_attempt_id, worker_id, channel_id e lease_expires_at > now
    job_upd = session.execute(
        text(
            """
            UPDATE video_jobs
            SET heartbeat_at = :now_ts,
                lease_expires_at = :new_exp,
                updated_at = :now_ts
            WHERE id = :job_id
              AND channel_id = :channel_id
              AND worker_id = :worker_id
              AND active_attempt_id = :attempt_id
              AND fencing_token = :fencing_token
              AND status = :current_raw_status
              AND lease_expires_at > :now_ts
            """
        ),
        {
            "now_ts": ref_now,
            "new_exp": new_exp,
            "job_id": _uuid_db_param(job.id, dialect_name),
            "channel_id": _uuid_db_param(channel.id, dialect_name),
            "worker_id": worker.worker_id,
            "attempt_id": _uuid_db_param(attempt.attempt_id, dialect_name),
            "fencing_token": int(fencing_token),
            "current_raw_status": job.status,
        },
    )
    if not job_upd.rowcount or job_upd.rowcount != 1:
        session.rollback()
        raise FencingTokenConflictError("Conflito concorrente ao validar fencing token/lease no banco")

    att_upd = session.execute(
        text(
            """
            UPDATE video_job_attempts
            SET heartbeat_at = :now_ts,
                lease_expires_at = :new_exp
            WHERE attempt_id = :attempt_id
              AND job_id = :job_id
              AND worker_id = :worker_id
              AND tenant_id = :tenant_id
              AND channel_id = :channel_id
              AND fencing_token = :fencing_token
              AND is_active = :active_true
            """
        ),
        {
            "now_ts": ref_now,
            "new_exp": new_exp,
            "attempt_id": _uuid_db_param(attempt.attempt_id, dialect_name),
            "job_id": _uuid_db_param(job.id, dialect_name),
            "worker_id": worker.worker_id,
            "tenant_id": _uuid_db_param(worker.tenant_id, dialect_name),
            "channel_id": _uuid_db_param(channel.id, dialect_name),
            "fencing_token": int(fencing_token),
            "active_true": True if dialect_name == "postgresql" else 1,
        },
    )
    if not att_upd.rowcount or att_upd.rowcount != 1:
        session.rollback()
        raise FencingTokenConflictError("Conflito ao atualizar heartbeat da tentativa no banco")

    session.commit()
    return {
        "status": "ok",
        "job_id": str(job.id),
        "attempt_id": str(attempt.attempt_id),
        "fencing_token": int(fencing_token),
        "job_status": job.status,
        "heartbeat_at": ref_now.isoformat(),
        "lease_expires_at": new_exp.isoformat(),
    }


def transition_job_state_fenced(
    session: Session,
    *,
    worker: WorkerNode,
    job_id: UUID,
    attempt_id: UUID,
    fencing_token: int,
    target_status: str,
    error_message: Optional[str] = None,
    published_url: Optional[str] = None,
    execution_id: Optional[str] = None,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Executa transição de estado autenticada e protegida por fencing_token no banco.
    Toda atualização crítica (PROCESSING, RENDERED, QC_PENDING, QC_APPROVED,
    AWAITING_APPROVAL, UPLOADING, UPLOAD_UNKNOWN, PUBLISHED, FAILED) passa por aqui.
    """
    if fencing_token <= 0:
        raise FencingTokenConflictError("fencing_token inválido ou ausente")

    ref_now = ensure_utc(now_utc) or utc_now()
    dialect_name = _begin_atomic_write_transaction(session)

    job = session.get(VideoJob, job_id)
    if not job:
        session.rollback()
        raise JobNotFoundError(f"Job {job_id} não encontrado")

    channel = session.get(Channel, job.channel_id)
    if not channel or channel.tenant_id != worker.tenant_id:
        session.rollback()
        raise WorkerAuthorizationError("Não autorizado: job pertence a outro tenant")

    if worker.channel_id is not None and channel.id != worker.channel_id:
        session.rollback()
        raise WorkerAuthorizationError("Não autorizado: job pertence a outro canal fora do escopo do worker")

    attempt = session.get(VideoJobAttempt, attempt_id)
    if not attempt or attempt.job_id != job.id:
        session.rollback()
        raise FencingTokenConflictError("attempt_id inválido ou não pertence ao job")

    if attempt.tenant_id != worker.tenant_id or attempt.channel_id != channel.id:
        session.rollback()
        raise WorkerAuthorizationError("Inconsistência de tenant/channel na tentativa")

    if attempt.worker_id != worker.worker_id or job.worker_id != worker.worker_id:
        session.rollback()
        raise WorkerAuthorizationError("Worker não é o proprietário desta tentativa")

    if int(job.fencing_token or 0) != int(fencing_token) or int(attempt.fencing_token) != int(fencing_token):
        session.rollback()
        raise FencingTokenConflictError(
            f"Operação rejeitada: fencing_token obsoleto ({fencing_token} != {job.fencing_token})"
        )

    if job.active_attempt_id != attempt.attempt_id or not attempt.is_active:
        session.rollback()
        raise FencingTokenConflictError("Operação rejeitada: tentativa não está mais ativa")

    current_exp = ensure_utc(job.lease_expires_at) or ensure_utc(attempt.lease_expires_at)
    if current_exp is not None and current_exp <= ref_now:
        session.rollback()
        raise FencingTokenConflictError("Operação rejeitada: lease da tentativa já expirou")

    # Valida transição na State Machine centralizada (workers NUNCA têm is_human_approval=True)
    validated_target = validate_state_transition(
        job.status,
        target_status,
        is_human_approval=False,
        is_reconciliation_verified=False,
        published_url=published_url,
    )

    # Determina se a tentativa se encerra nesta transição
    # - AWAITING_APPROVAL: tentativa de renderização/QC concluiu com sucesso; job aguarda aprovação humana
    # - UPLOAD_UNKNOWN: tentativa de upload entrou em estado inconclusivo e perdeu lease ativo
    # - PUBLISHED / FAILED / CANCELLED: estados terminais
    closes_attempt = validated_target in {
        JobState.AWAITING_APPROVAL.value,
        JobState.UPLOAD_UNKNOWN.value,
        JobState.PUBLISHED.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    }

    sets_started_at = validated_target in {
        JobState.PROCESSING.value,
        JobState.UPLOADING.value,
    } and attempt.started_at is None

    if validated_target == JobState.UPLOADING.value:
        new_lease_exp = ref_now + timedelta(seconds=get_upload_lease_seconds())
    elif closes_attempt:
        new_lease_exp = ref_now
    else:
        new_lease_exp = ref_now + timedelta(seconds=get_render_lease_seconds())

    next_active_attempt_param = None if closes_attempt else _uuid_db_param(attempt.attempt_id, dialect_name)
    pub_url_val = (published_url or "").strip() if validated_target == JobState.PUBLISHED.value else job.published_url
    pub_at_val = ref_now if validated_target == JobState.PUBLISHED.value else job.published_at
    err_val = error_message if error_message is not None else job.error_message

    # Reavalia o relógio no momento do UPDATE para rejeitar lease expirado entre a leitura e a escrita
    lease_check_now = ensure_utc(now_utc) or utc_now()

    job_upd = session.execute(
        text(
            """
            UPDATE video_jobs
            SET status = :new_status,
                active_attempt_id = :next_active_attempt_id,
                heartbeat_at = :now_ts,
                lease_expires_at = :new_lease_exp,
                error_message = :err_msg,
                published_url = :pub_url,
                published_at = :pub_at,
                updated_at = :now_ts
            WHERE id = :job_id
              AND channel_id = :channel_id
              AND worker_id = :worker_id
              AND active_attempt_id = :expected_attempt_id
              AND fencing_token = :fencing_token
              AND status = :expected_current_status
              AND lease_expires_at IS NOT NULL
              AND lease_expires_at > :lease_check_now
            """
        ),
        {
            "new_status": validated_target,
            "next_active_attempt_id": next_active_attempt_param,
            "now_ts": ref_now,
            "lease_check_now": lease_check_now,
            "new_lease_exp": None if closes_attempt else new_lease_exp,
            "err_msg": err_val,
            "pub_url": pub_url_val,
            "pub_at": pub_at_val,
            "job_id": _uuid_db_param(job.id, dialect_name),
            "channel_id": _uuid_db_param(channel.id, dialect_name),
            "worker_id": worker.worker_id,
            "expected_attempt_id": _uuid_db_param(attempt.attempt_id, dialect_name),
            "fencing_token": int(fencing_token),
            "expected_current_status": job.status,
        },
    )
    if not job_upd.rowcount or job_upd.rowcount != 1:
        session.rollback()
        raise FencingTokenConflictError(
            "Conflito atômico no banco: lease expirado, fencing_token obsoleto, attempt_id/worker divergente ou estado alterado concorrentemente"
        )

    started_at_val = ref_now if sets_started_at else attempt.started_at
    finished_at_val = ref_now if closes_attempt else None
    new_is_active = False if closes_attempt else True

    att_upd = session.execute(
        text(
            """
            UPDATE video_job_attempts
            SET status = :new_status,
                is_active = :new_is_active,
                started_at = :started_at_val,
                heartbeat_at = :now_ts,
                lease_expires_at = :new_lease_exp,
                finished_at = :finished_at_val,
                error_message = :err_msg,
                execution_id = COALESCE(:exec_id, execution_id)
            WHERE attempt_id = :attempt_id
              AND job_id = :job_id
              AND worker_id = :worker_id
              AND fencing_token = :fencing_token
              AND is_active = :active_true
            """
        ),
        {
            "new_status": validated_target,
            "new_is_active": (new_is_active if dialect_name == "postgresql" else (1 if new_is_active else 0)),
            "started_at_val": started_at_val,
            "now_ts": ref_now,
            "new_lease_exp": new_lease_exp,
            "finished_at_val": finished_at_val,
            "err_msg": error_message if error_message is not None else attempt.error_message,
            "exec_id": execution_id,
            "attempt_id": _uuid_db_param(attempt.attempt_id, dialect_name),
            "job_id": _uuid_db_param(job.id, dialect_name),
            "worker_id": worker.worker_id,
            "fencing_token": int(fencing_token),
            "active_true": True if dialect_name == "postgresql" else 1,
        },
    )
    if not att_upd.rowcount or att_upd.rowcount != 1:
        session.rollback()
        raise FencingTokenConflictError("Conflito ao atualizar estado da tentativa no banco")

    session.commit()
    return {
        "status": "ok",
        "job_id": str(job.id),
        "attempt_id": str(attempt.attempt_id),
        "fencing_token": int(fencing_token),
        "new_status": validated_target,
        "attempt_active": new_is_active,
        "published_url": pub_url_val,
    }


def approve_job_for_publish(
    session: Session,
    *,
    job_id: UUID,
    tenant_id: UUID,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Aprovação humana explícita para publicação controlada:
    Transiciona de AWAITING_APPROVAL para APPROVED_FOR_PUBLISH validando isolamento do tenant.
    """
    ref_now = ensure_utc(now_utc) or utc_now()
    dialect_name = _begin_atomic_write_transaction(session)

    job = session.get(VideoJob, job_id)
    if not job:
        session.rollback()
        raise JobNotFoundError(f"Job {job_id} não encontrado")

    channel = session.get(Channel, job.channel_id)
    if not channel or channel.tenant_id != tenant_id:
        session.rollback()
        raise WorkerAuthorizationError("Não autorizado: o job pertence a outro tenant")

    validated_target = validate_state_transition(
        job.status,
        JobState.APPROVED_FOR_PUBLISH.value,
        is_human_approval=True,
    )

    res = session.execute(
        text(
            """
            UPDATE video_jobs
            SET status = :new_status,
                active_attempt_id = NULL,
                lease_expires_at = NULL,
                updated_at = :now_ts
            WHERE id = :job_id
              AND status = :expected_status
            """
        ),
        {
            "new_status": validated_target,
            "now_ts": ref_now,
            "job_id": _uuid_db_param(job.id, dialect_name),
            "expected_status": job.status,
        },
    )
    if not res.rowcount or res.rowcount != 1:
        session.rollback()
        raise FencingTokenConflictError("Conflito ao aprovar job para publicação")

    session.commit()
    return {
        "status": "ok",
        "job_id": str(job.id),
        "new_status": validated_target,
    }


def cancel_job_atomic(
    session: Session,
    *,
    job_id: UUID,
    tenant_id: UUID,
    reason: Optional[str] = "Cancelled by user/operator",
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Cancela um job de forma atômica, invalidando o fencing token de qualquer tentativa ativa
    e preservando integralmente o histórico das tentativas.
    """
    ref_now = ensure_utc(now_utc) or utc_now()
    dialect_name = _begin_atomic_write_transaction(session)

    job = session.get(VideoJob, job_id)
    if not job:
        session.rollback()
        raise JobNotFoundError(f"Job {job_id} não encontrado")

    channel = session.get(Channel, job.channel_id)
    if not channel or channel.tenant_id != tenant_id:
        session.rollback()
        raise WorkerAuthorizationError("Não autorizado: job pertence a outro tenant")

    validated_target = validate_state_transition(job.status, JobState.CANCELLED.value)
    prev_fencing = int(job.fencing_token or 0)

    # Incrementa fencing_token para invalidar imediatamente qualquer worker antigo em voo
    res = session.execute(
        text(
            """
            UPDATE video_jobs
            SET status = :cancelled_status,
                active_attempt_id = NULL,
                lease_expires_at = NULL,
                fencing_token = COALESCE(fencing_token, 0) + 1,
                error_message = :reason,
                updated_at = :now_ts
            WHERE id = :job_id
              AND COALESCE(fencing_token, 0) = :prev_fencing
              AND status = :prev_status
            """
        ),
        {
            "cancelled_status": validated_target,
            "reason": reason,
            "now_ts": ref_now,
            "job_id": _uuid_db_param(job.id, dialect_name),
            "prev_fencing": prev_fencing,
            "prev_status": job.status,
        },
    )
    if not res.rowcount or res.rowcount != 1:
        session.rollback()
        raise FencingTokenConflictError("Conflito concorrente ao cancelar job")

    # Encerra eventual tentativa ativa preservando seu registro no histórico
    session.execute(
        text(
            """
            UPDATE video_job_attempts
            SET is_active = :active_false,
                status = :cancelled_status,
                finished_at = :now_ts,
                error_message = COALESCE(error_message, :reason)
            WHERE job_id = :job_id
              AND is_active = :active_true
            """
        ),
        {
            "active_false": False if dialect_name == "postgresql" else 0,
            "cancelled_status": JobState.CANCELLED.value,
            "now_ts": ref_now,
            "reason": reason,
            "job_id": _uuid_db_param(job.id, dialect_name),
            "active_true": True if dialect_name == "postgresql" else 1,
        },
    )

    session.commit()
    return {
        "status": "ok",
        "job_id": str(job.id),
        "new_status": validated_target,
        "fencing_token": prev_fencing + 1,
    }


# =============================================================================
# 6. SERVIÇO DE RECUPERAÇÃO DE JOBS ABANDONADOS E INTEGRAÇÃO WATCHDOG (TASKS 1-6)
# =============================================================================
SAFE_WATCHDOG_TERMINATION_VERIFICATIONS: Set[str] = {
    "TREE_TERMINATED",
    "EXECUTION_ISOLATED",
}


def recover_abandoned_jobs(
    session: Session,
    *,
    now_utc: Optional[datetime] = None,
    max_retries: int = 3,
    batch_limit: int = DEFAULT_RECOVERY_BATCH_LIMIT,
) -> Dict[str, Any]:
    """
    Serviço transacional de recuperação de jobs abandonados.

    Identifica:
    - lease expirado (lease_expires_at <= now_utc)
    - tentativa interrompida / heartbeat ausente
    - inconsistência entre job e tentativa

    Regras críticas (Prompt 3 §8 e §10):
    1. Proteção contra duas recuperações simultâneas via UPDATE condicional atômico
       que incrementa `fencing_token` e valida `fencing_token = :prev_fencing`.
    2. Se o job estava em fase pré-upload (`CLAIMED`, `PROCESSING`, `RENDERING`, `RENDERED`, `QC_PENDING`),
       invalida o fencing_token anterior, fecha a tentativa expirada (`EXPIRED`) preservando o histórico
       e retorna o job para `QUEUED` (ou `APPROVED_FOR_PUBLISH` se foi um `CLAIMED` de upload onde
       `started_at IS NULL` — isto é, o upload externo nunca iniciou).
    3. REGRA CRÍTICA DE UPLOAD: Se o job estava em `UPLOADING` (ou a tentativa possui `started_at` em upload),
       a expiração do lease NUNCA autoriza retry automático de upload! O job é movido atomicamente
       para `UPLOAD_UNKNOWN`, o fencing_token anterior é invalidado, e a recuperação automática fica
       BLOQUEADA até reconciliação + evidência do Watchdog (`TREE_TERMINATED` / `EXECUTION_ISOLATED`
       + `CONFIRMED_ABSENT`).
    """
    ref_now = ensure_utc(now_utc) or utc_now()
    dialect_name = _begin_atomic_write_transaction(session)

    summary: Dict[str, Any] = {
        "scanned": 0,
        "recovered_to_queued": 0,
        "recovered_to_approved_for_publish": 0,
        "moved_to_upload_unknown": 0,
        "marked_failed_max_retries": 0,
        "reconciled_inconsistencies": 0,
        "skipped_concurrent": 0,
        "job_ids_recovered": [],
        "job_ids_upload_unknown": [],
    }

    # 1. Busca jobs com lease expirado ou em estados ativos de worker sem lease válido
    active_raw_statuses = list(ACTIVE_WORKER_STATES) + ["RENDERING"]
    candidates = session.exec(
        select(VideoJob)
        .where(VideoJob.status.in_(active_raw_statuses))
        .order_by(VideoJob.updated_at.asc())
        .limit(batch_limit)
    ).all()

    for job in candidates:
        lease_exp = ensure_utc(job.lease_expires_at)
        attempt = session.get(VideoJobAttempt, job.active_attempt_id) if job.active_attempt_id else None
        att_lease_exp = ensure_utc(attempt.lease_expires_at) if attempt else None
        effective_exp = lease_exp or att_lease_exp

        # Verifica se está expirado ou inconsistente (ex: job em PROCESSING mas sem active_attempt_id ou tentativa já inativa)
        is_inconsistent = (attempt is None) or (not attempt.is_active)
        is_expired = (effective_exp is not None and effective_exp <= ref_now)

        if not is_expired and not is_inconsistent:
            continue

        summary["scanned"] += 1
        prev_fencing = int(job.fencing_token or 0)
        new_fencing = prev_fencing + 1
        norm_state = normalize_job_state(job.status)
        curr_attempts = int(job.attempt_count or 0)

        # Determina se uma operação externa de upload pode ter iniciado
        upload_may_have_started = (
            norm_state == JobState.UPLOADING.value
            or (attempt is not None and normalize_job_state(attempt.status) == JobState.UPLOADING.value)
        )

        if upload_may_have_started:
            next_job_status = JobState.UPLOAD_UNKNOWN.value
            att_final_status = JobState.UPLOAD_UNKNOWN.value
            reason = "Upload lease expired or interrupted; blocked in UPLOAD_UNKNOWN awaiting Watchdog evidence and YouTube reconciliation"
        elif curr_attempts >= max_retries:
            next_job_status = JobState.FAILED.value
            att_final_status = "EXPIRED"
            reason = f"Abandoned job exceeded max_retries ({curr_attempts}/{max_retries})"
        else:
            next_job_status = JobState.QUEUED.value
            att_final_status = "EXPIRED"
            reason = "Render/processing lease expired; fencing token invalidated and returned to QUEUED"

        # UPDATE condicional atômico no banco: garante que duas recuperações simultâneas não processem o mesmo job
        upd_res = session.execute(
            text(
                """
                UPDATE video_jobs
                SET status = :next_status,
                    active_attempt_id = NULL,
                    lease_expires_at = NULL,
                    fencing_token = COALESCE(fencing_token, 0) + 1,
                    error_message = :reason,
                    updated_at = :now_ts
                WHERE id = :job_id
                  AND status = :expected_status
                  AND COALESCE(fencing_token, 0) = :prev_fencing
                """
            ),
            {
                "next_status": next_job_status,
                "reason": reason,
                "now_ts": ref_now,
                "job_id": _uuid_db_param(job.id, dialect_name),
                "expected_status": job.status,
                "prev_fencing": prev_fencing,
            },
        )
        if not upd_res.rowcount or upd_res.rowcount != 1:
            summary["skipped_concurrent"] += 1
            continue

        # Fecha qualquer tentativa ativa vinculada ao job preservando o histórico
        session.execute(
            text(
                """
                UPDATE video_job_attempts
                SET is_active = :active_false,
                    status = :att_status,
                    finished_at = COALESCE(finished_at, :now_ts),
                    error_message = COALESCE(error_message, :reason)
                WHERE job_id = :job_id
                  AND is_active = :active_true
                """
            ),
            {
                "active_false": False if dialect_name == "postgresql" else 0,
                "att_status": att_final_status,
                "now_ts": ref_now,
                "reason": reason,
                "job_id": _uuid_db_param(job.id, dialect_name),
                "active_true": True if dialect_name == "postgresql" else 1,
            },
        )

        if is_inconsistent:
            summary["reconciled_inconsistencies"] += 1

        if next_job_status == JobState.UPLOAD_UNKNOWN.value:
            summary["moved_to_upload_unknown"] += 1
            summary["job_ids_upload_unknown"].append(str(job.id))
        elif next_job_status == JobState.FAILED.value:
            summary["marked_failed_max_retries"] += 1
        else:
            summary["recovered_to_queued"] += 1
            summary["job_ids_recovered"].append(str(job.id))

    session.commit()
    return summary


def resolve_upload_unknown_with_watchdog_and_reconciliation(
    session: Session,
    *,
    job_id: UUID,
    attempt_id: UUID,
    fencing_token: int,
    termination_verification: str,
    reconciliation_status: str,
    published_url: Optional[str] = None,
    execution_id: Optional[str] = None,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Integra o ciclo de vida com as evidências das Watchdog Tasks 1-6 (`TerminationVerificationResult`)
    e a reconciliação externa:
    - Se `reconciliation_status == 'FOUND_PUBLISHED'` com `published_url` válida:
      transiciona `UPLOAD_UNKNOWN -> PUBLISHED`.
    - Se `reconciliation_status == 'CONFIRMED_ABSENT'` E `termination_verification` in
      `{'TREE_TERMINATED', 'EXECUTION_ISOLATED'}`:
      marca a tentativa anterior como `TERMINATED`, invalida o fencing_token anterior e libera o job
      para `APPROVED_FOR_PUBLISH` (permitindo nova tentativa segura).
    - Em qualquer cenário inconclusivo (`INCONCLUSIVE`, `TERMINATION_TIMEOUT`, `CHECK_FAILED`,
      `MULTIPLE_CANDIDATES`), mantém o job BLOQUEADO em `UPLOAD_UNKNOWN` e registra a pendência.
    """
    ref_now = ensure_utc(now_utc) or utc_now()
    dialect_name = _begin_atomic_write_transaction(session)

    job = session.get(VideoJob, job_id)
    if not job:
        session.rollback()
        raise JobNotFoundError(f"Job {job_id} não encontrado")

    if normalize_job_state(job.status) != JobState.UPLOAD_UNKNOWN.value:
        session.rollback()
        raise InvalidStateTransitionError(
            f"Reconciliação de UPLOAD_UNKNOWN inválida para job no estado '{job.status}'"
        )

    attempt = session.get(VideoJobAttempt, attempt_id)
    if not attempt or attempt.job_id != job.id:
        session.rollback()
        raise JobNotFoundError("Tentativa informada não pertence ao job")

    if int(attempt.fencing_token) > int(job.fencing_token or 0):
        session.rollback()
        raise FencingTokenConflictError("Fencing token da tentativa inválido")

    term_ver = (termination_verification or "").strip().upper()
    rec_stat = (reconciliation_status or "").strip().upper()

    attempt.termination_verification = term_ver
    attempt.reconciliation_status = rec_stat
    if execution_id:
        attempt.execution_id = execution_id

    # Caso 1: Vídeo encontrado publicado no YouTube durante a reconciliação
    if rec_stat == "FOUND_PUBLISHED":
        validated_target = validate_state_transition(
            JobState.UPLOAD_UNKNOWN.value,
            JobState.PUBLISHED.value,
            is_reconciliation_verified=True,
            published_url=published_url,
        )
        job.status = validated_target
        job.published_url = (published_url or "").strip()
        job.published_at = ref_now
        job.active_attempt_id = None
        job.lease_expires_at = None
        job.fencing_token = int(job.fencing_token or 0) + 1
        job.updated_at = ref_now

        attempt.status = JobState.PUBLISHED.value
        attempt.is_active = False
        attempt.finished_at = attempt.finished_at or ref_now
        session.add(job)
        session.add(attempt)
        session.commit()
        return {
            "status": "resolved_published",
            "job_id": str(job.id),
            "new_status": validated_target,
            "retry_authorized": False,
        }

    # Caso 2: Ausência confirmada no YouTube + Árvore de processos comprovadamente encerrada pelo Watchdog
    if rec_stat == "CONFIRMED_ABSENT" and term_ver in SAFE_WATCHDOG_TERMINATION_VERIFICATIONS:
        validated_target = validate_state_transition(
            JobState.UPLOAD_UNKNOWN.value,
            JobState.APPROVED_FOR_PUBLISH.value,
            is_reconciliation_verified=True,
        )
        prev_fencing = int(job.fencing_token or 0)
        upd = session.execute(
            text(
                """
                UPDATE video_jobs
                SET status = :new_status,
                    active_attempt_id = NULL,
                    lease_expires_at = NULL,
                    fencing_token = COALESCE(fencing_token, 0) + 1,
                    error_message = :msg,
                    updated_at = :now_ts
                WHERE id = :job_id
                  AND status = :expected_status
                  AND COALESCE(fencing_token, 0) = :prev_fencing
                """
            ),
            {
                "new_status": validated_target,
                "msg": f"Upload recovery authorized: reconciliation={rec_stat}, watchdog={term_ver}",
                "now_ts": ref_now,
                "job_id": _uuid_db_param(job.id, dialect_name),
                "expected_status": job.status,
                "prev_fencing": prev_fencing,
            },
        )
        if not upd.rowcount or upd.rowcount != 1:
            session.rollback()
            raise FencingTokenConflictError("Conflito concorrente ao autorizar recuperação de upload")

        attempt.status = "TERMINATED"
        attempt.is_active = False
        attempt.finished_at = attempt.finished_at or ref_now
        session.add(attempt)
        session.commit()
        return {
            "status": "recovery_authorized",
            "job_id": str(job.id),
            "new_status": validated_target,
            "retry_authorized": True,
        }

    # Caso 3: Situação inconclusiva — bloqueia recuperação automática e registra pendência
    job.error_message = (
        f"Automatic recovery BLOCKED (inconclusive): reconciliation={rec_stat or 'UNKNOWN'}, "
        f"watchdog={term_ver or 'UNKNOWN'}"
    )
    job.updated_at = ref_now
    attempt.is_active = False
    session.add(job)
    session.add(attempt)
    session.commit()
    return {
        "status": "blocked_inconclusive",
        "job_id": str(job.id),
        "new_status": JobState.UPLOAD_UNKNOWN.value,
        "retry_authorized": False,
        "reason": job.error_message,
    }
