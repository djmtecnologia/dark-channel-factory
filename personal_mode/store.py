"""Persistência local SQLite para projetos do Personal Mode."""
from __future__ import annotations

import ctypes
import os
import socket
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Iterator, Optional


class ProjectStatus(str, Enum):
    """Estados do ciclo de vida de um projeto no Personal Mode."""

    CREATED = "CREATED"
    SCRIPT_GENERATING = "SCRIPT_GENERATING"
    SCRIPT_READY = "SCRIPT_READY"
    PLAN_GENERATING = "PLAN_GENERATING"
    PLAN_READY = "PLAN_READY"
    NARRATION_GENERATING = "NARRATION_GENERATING"
    NARRATION_READY = "NARRATION_READY"
    AUDIO_READY = "AUDIO_READY"
    MEDIA_FETCHING = "MEDIA_FETCHING"
    MEDIA_READY = "MEDIA_READY"
    SUBTITLE_GENERATING = "SUBTITLE_GENERATING"
    SUBTITLE_READY = "SUBTITLE_READY"
    SUBTITLES_READY = "SUBTITLES_READY"
    RENDERING = "RENDERING"
    RENDERED = "RENDERED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


FINAL_STATES: frozenset[ProjectStatus] = frozenset({
    ProjectStatus.APPROVED,
    ProjectStatus.REJECTED,
    ProjectStatus.FAILED,
    ProjectStatus.CANCELLED,
})

VALID_TRANSITIONS: dict[ProjectStatus, frozenset[ProjectStatus]] = {
    ProjectStatus.CREATED: frozenset({
        ProjectStatus.SCRIPT_GENERATING,
        ProjectStatus.SCRIPT_READY,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.SCRIPT_GENERATING: frozenset({
        ProjectStatus.SCRIPT_READY,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.SCRIPT_READY: frozenset({
        ProjectStatus.PLAN_GENERATING,
        ProjectStatus.PLAN_READY,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.PLAN_GENERATING: frozenset({
        ProjectStatus.PLAN_READY,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.PLAN_READY: frozenset({
        ProjectStatus.NARRATION_GENERATING,
        ProjectStatus.NARRATION_READY,
        ProjectStatus.AUDIO_READY,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.NARRATION_GENERATING: frozenset({
        ProjectStatus.NARRATION_READY,
        ProjectStatus.AUDIO_READY,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.NARRATION_READY: frozenset({
        ProjectStatus.MEDIA_FETCHING,
        ProjectStatus.MEDIA_READY,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.AUDIO_READY: frozenset({
        ProjectStatus.MEDIA_FETCHING,
        ProjectStatus.MEDIA_READY,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.MEDIA_FETCHING: frozenset({
        ProjectStatus.MEDIA_READY,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.MEDIA_READY: frozenset({
        ProjectStatus.SUBTITLE_GENERATING,
        ProjectStatus.SUBTITLE_READY,
        ProjectStatus.SUBTITLES_READY,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.SUBTITLE_GENERATING: frozenset({
        ProjectStatus.SUBTITLE_READY,
        ProjectStatus.SUBTITLES_READY,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.SUBTITLE_READY: frozenset({
        ProjectStatus.RENDERING,
        ProjectStatus.RENDERED,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.SUBTITLES_READY: frozenset({
        ProjectStatus.RENDERING,
        ProjectStatus.RENDERED,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.RENDERING: frozenset({
        ProjectStatus.RENDERED,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.RENDERED: frozenset({
        ProjectStatus.AWAITING_APPROVAL,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.AWAITING_APPROVAL: frozenset({
        ProjectStatus.APPROVED,
        ProjectStatus.REJECTED,
        ProjectStatus.FAILED,
        ProjectStatus.CANCELLED,
    }),
    ProjectStatus.APPROVED: frozenset(),
    ProjectStatus.REJECTED: frozenset(),
    ProjectStatus.FAILED: frozenset(),
    ProjectStatus.CANCELLED: frozenset(),
}


class DuplicateExecutionError(RuntimeError):
    """Levantada quando outro worker/processo já detém o lock do projeto."""


class AutoPublishBlockedError(PermissionError):
    """Levantada se houver tentativa de publicação automática no Personal Mode."""


class InvalidStateTransitionError(ValueError):
    """Levantada quando uma transição de estado não é permitida pela máquina de estados."""


class ConcurrentStateUpdateError(RuntimeError):
    """Levantada quando há atualização concorrente baseada em estado desatualizado."""


@dataclass
class PersonalProject:
    """Representa um projeto local no Personal Mode."""

    project_id: str
    job_id: str
    topic: str
    language: str
    duration: int
    video_type: str
    visual_style: str
    target_audience: str
    notes: str
    status: str
    current_stage: str
    script_path: Optional[str]
    master_plan_path: Optional[str]
    audio_path: Optional[str]
    subtitles_path: Optional[str]
    assets_path: Optional[str]
    final_video_path: Optional[str]
    created_at: str
    updated_at: str
    error_message: Optional[str]
    estimated_cost: float
    actual_cost: float
    max_cost_usd: float
    script_brief_json: Optional[str] = None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_hostname() -> str:
    return socket.gethostname()


def _get_win32_kernel32():
    """Retorna kernel32 com argtypes e restype explícitos via ctypes.wintypes (compatível x64)."""
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE

    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    kernel32.GetProcessTimes.restype = wintypes.BOOL

    kernel32.GetExitCodeProcess.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL

    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    return kernel32


def _get_process_creation_time_from_handle(kernel32, handle) -> Optional[float]:
    """Obtém o timestamp de criação do processo a partir de um HANDLE já aberto."""
    from ctypes import wintypes

    creation = wintypes.FILETIME()
    exit_t = wintypes.FILETIME()
    kernel_t = wintypes.FILETIME()
    user_t = wintypes.FILETIME()
    if not kernel32.GetProcessTimes(
        handle,
        ctypes.byref(creation),
        ctypes.byref(exit_t),
        ctypes.byref(kernel_t),
        ctypes.byref(user_t),
    ):
        return None
    ft = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
    return float(ft)


def _get_process_creation_time(pid: int) -> Optional[float]:
    """Obtém o timestamp de criação do processo para detectar reutilização de PID."""
    if pid <= 0:
        return None
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = _get_win32_kernel32()
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return None
        try:
            return _get_process_creation_time_from_handle(kernel32, handle)
        finally:
            kernel32.CloseHandle(handle)
    else:
        stat_path = Path(f"/proc/{pid}/stat")
        if stat_path.exists():
            try:
                content = stat_path.read_text(encoding="utf-8", errors="ignore")
                rparen = content.rfind(")")
                if rparen != -1:
                    fields = content[rparen + 2 :].split()
                    if len(fields) > 19:
                        return float(fields[19])
            except OSError:
                return None
    return None


def _check_process_status(pid: int, expected_creation_time: Optional[float]) -> str:
    """Verifica identidade e estado do processo: ALIVE, DEAD, REUSED, INACCESSIBLE ou UNKNOWN."""
    if pid <= 0:
        return "DEAD"
    if os.name == "nt":
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_ACCESS_DENIED = 5
        ERROR_INVALID_PARAMETER = 87

        kernel32 = _get_win32_kernel32()
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            err = ctypes.get_last_error()
            if err == ERROR_INVALID_PARAMETER:
                return "DEAD"
            if err == ERROR_ACCESS_DENIED:
                return "INACCESSIBLE"
            return "UNKNOWN"
        try:
            exit_code = wintypes.DWORD()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                if exit_code.value != STILL_ACTIVE:
                    return "DEAD"
            actual_ct = _get_process_creation_time_from_handle(kernel32, handle)
            if expected_creation_time is not None and actual_ct is not None:
                if abs(actual_ct - expected_creation_time) > 1e-3:
                    return "REUSED"
            return "ALIVE"
        finally:
            kernel32.CloseHandle(handle)
    else:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return "DEAD"
        except PermissionError:
            return "INACCESSIBLE"
        except OSError:
            return "UNKNOWN"
        actual_ct = _get_process_creation_time(pid)
        if expected_creation_time is not None and actual_ct is not None:
            if abs(actual_ct - expected_creation_time) > 1e-3:
                return "REUSED"
        return "ALIVE"


class PersonalProjectStore:
    """Store SQLite local com gravações atômicas, lock de ownership e histórico de falhas."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("BEGIN;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS personal_projects (
                    project_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL UNIQUE,
                    topic TEXT NOT NULL,
                    language TEXT NOT NULL,
                    duration INTEGER NOT NULL,
                    video_type TEXT NOT NULL,
                    visual_style TEXT NOT NULL,
                    target_audience TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    current_stage TEXT NOT NULL,
                    script_path TEXT,
                    master_plan_path TEXT,
                    audio_path TEXT,
                    subtitles_path TEXT,
                    assets_path TEXT,
                    final_video_path TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    error_message TEXT,
                    estimated_cost REAL NOT NULL DEFAULT 0.0,
                    actual_cost REAL NOT NULL DEFAULT 0.0,
                    max_cost_usd REAL NOT NULL DEFAULT 0.50,
                    script_brief_json TEXT
                );
                """
            )
            cols = {
                row[1]
                for row in conn.execute("PRAGMA table_info(personal_projects);").fetchall()
            }
            if "script_brief_json" not in cols:
                conn.execute("ALTER TABLE personal_projects ADD COLUMN script_brief_json TEXT;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS project_locks (
                    project_id TEXT PRIMARY KEY,
                    owner_token TEXT NOT NULL,
                    pid INTEGER NOT NULL,
                    owner_pid INTEGER,
                    process_creation_time REAL,
                    hostname TEXT,
                    acquired_at TEXT NOT NULL,
                    heartbeat_at TEXT,
                    lock_status TEXT NOT NULL DEFAULT 'ACTIVE',
                    FOREIGN KEY(project_id) REFERENCES personal_projects(project_id) ON DELETE CASCADE
                );
                """
            )
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(project_locks);").fetchall()
            }
            lock_migrations = [
                ("owner_pid", "INTEGER"),
                ("process_creation_time", "REAL"),
                ("hostname", "TEXT"),
                ("heartbeat_at", "TEXT"),
                ("lock_status", "TEXT NOT NULL DEFAULT 'ACTIVE'"),
            ]
            for col_name, col_def in lock_migrations:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE project_locks ADD COLUMN {col_name} {col_def};")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lock_audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    previous_lock_token TEXT,
                    previous_pid INTEGER,
                    previous_process_creation_time REAL,
                    previous_hostname TEXT,
                    reason TEXT NOT NULL,
                    admin_identity TEXT,
                    result TEXT NOT NULL,
                    occurred_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS project_state_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    previous_status TEXT,
                    new_status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    reason TEXT,
                    transitioned_at TEXT NOT NULL,
                    FOREIGN KEY(project_id) REFERENCES personal_projects(project_id) ON DELETE CASCADE
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS project_failures (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    error_message TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    FOREIGN KEY(project_id) REFERENCES personal_projects(project_id) ON DELETE CASCADE
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS project_costs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    service TEXT NOT NULL,
                    model TEXT NOT NULL,
                    calls INTEGER NOT NULL DEFAULT 1,
                    tokens INTEGER,
                    estimated_cost_usd REAL,
                    actual_cost_usd REAL,
                    recorded_at TEXT NOT NULL,
                    FOREIGN KEY(project_id) REFERENCES personal_projects(project_id) ON DELETE CASCADE
                );
                """
            )
            conn.execute("COMMIT;")

    @staticmethod
    def _row_to_project(row: sqlite3.Row) -> PersonalProject:
        return PersonalProject(**dict(row))

    def create_project(
        self,
        *,
        topic: str,
        language: str = "pt-BR",
        duration: int = 180,
        video_type: str = "documentary",
        visual_style: str = "cinematic",
        target_audience: str = "general",
        notes: str = "",
        max_cost_usd: float = 0.50,
        script_brief: Optional[Any] = None,
    ) -> PersonalProject:
        """Cria e persiste um novo projeto local."""
        if not topic or not topic.strip():
            raise ValueError("topic não pode ser vazio")
        if duration <= 0:
            raise ValueError("duration deve ser maior que zero")

        script_brief_json: Optional[str] = None
        if script_brief is not None:
            import json
            if isinstance(script_brief, str):
                script_brief_json = script_brief
            elif hasattr(script_brief, "__dataclass_fields__"):
                from dataclasses import asdict
                script_brief_json = json.dumps(asdict(script_brief), ensure_ascii=False)
            else:
                script_brief_json = json.dumps(script_brief, ensure_ascii=False)

        project_id = f"proj_{uuid.uuid4().hex[:12]}"
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        now = _utc_now()

        with self._connect() as conn:
            conn.execute("BEGIN;")
            conn.execute(
                """
                INSERT INTO personal_projects (
                    project_id, job_id, topic, language, duration,
                    video_type, visual_style, target_audience, notes,
                    status, current_stage, created_at, updated_at,
                    estimated_cost, actual_cost, max_cost_usd, script_brief_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 0.0, ?, ?)
                """,
                (
                    project_id,
                    job_id,
                    topic.strip(),
                    language,
                    int(duration),
                    video_type,
                    visual_style,
                    target_audience,
                    notes,
                    ProjectStatus.CREATED.value,
                    "CREATED",
                    now,
                    now,
                    float(max_cost_usd),
                    script_brief_json,
                ),
            )
            conn.execute(
                """
                INSERT INTO project_state_history (
                    project_id, previous_status, new_status, stage, reason, transitioned_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (project_id, None, ProjectStatus.CREATED.value, "CREATED", "project_created", now),
            )
            conn.execute("COMMIT;")
        created = self.get_project(project_id)
        assert created is not None
        return created

    def get_project(self, project_id: str) -> Optional[PersonalProject]:
        """Recupera um projeto pelo ID."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM personal_projects WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        return self._row_to_project(row) if row else None

    def list_projects(self, limit: int = 20) -> list[PersonalProject]:
        """Lista projetos recentes ordenados por atualização."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM personal_projects ORDER BY updated_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [self._row_to_project(r) for r in rows]

    def update_stage(
        self,
        project_id: str,
        *,
        status: ProjectStatus,
        current_stage: str,
        script_path: Optional[str] = None,
        master_plan_path: Optional[str] = None,
        audio_path: Optional[str] = None,
        subtitles_path: Optional[str] = None,
        assets_path: Optional[str] = None,
        final_video_path: Optional[str] = None,
        error_message: Optional[str] = None,
        expected_status: Optional[ProjectStatus] = None,
        reason: Optional[str] = None,
    ) -> PersonalProject:
        """Atualiza atomicamente estado e artefatos de um projeto com validação da máquina de estados."""
        now = _utc_now()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            row = conn.execute(
                "SELECT status FROM personal_projects WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            if row is None:
                conn.execute("ROLLBACK;")
                raise KeyError(f"Projeto não encontrado: {project_id}")

            current_status = ProjectStatus(row["status"])
            if expected_status is not None and current_status != expected_status:
                conn.execute("ROLLBACK;")
                raise ConcurrentStateUpdateError(
                    f"Estado desatualizado para {project_id}: esperado={expected_status.value}, atual={current_status.value}"
                )

            allowed = VALID_TRANSITIONS.get(current_status, frozenset())
            if status != current_status and status not in allowed:
                conn.execute("ROLLBACK;")
                raise InvalidStateTransitionError(
                    f"Transição de estado inválida para {project_id}: {current_status.value} -> {status.value}"
                )

            cur = conn.execute(
                """
                UPDATE personal_projects
                SET status = ?,
                    current_stage = ?,
                    script_path = COALESCE(?, script_path),
                    master_plan_path = COALESCE(?, master_plan_path),
                    audio_path = COALESCE(?, audio_path),
                    subtitles_path = COALESCE(?, subtitles_path),
                    assets_path = COALESCE(?, assets_path),
                    final_video_path = COALESCE(?, final_video_path),
                    error_message = ?,
                    updated_at = ?
                WHERE project_id = ? AND status = ?
                """,
                (
                    status.value,
                    current_stage,
                    script_path,
                    master_plan_path,
                    audio_path,
                    subtitles_path,
                    assets_path,
                    final_video_path,
                    error_message,
                    now,
                    project_id,
                    current_status.value,
                ),
            )
            if cur.rowcount == 0:
                conn.execute("ROLLBACK;")
                raise ConcurrentStateUpdateError(
                    f"Atualização concorrente detectada para {project_id} a partir de {current_status.value}"
                )

            conn.execute(
                """
                INSERT INTO project_state_history (
                    project_id, previous_status, new_status, stage, reason, transitioned_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (project_id, current_status.value, status.value, current_stage, reason or error_message, now),
            )
            if status == ProjectStatus.FAILED and error_message:
                conn.execute(
                    """
                    INSERT INTO project_failures (project_id, stage, error_message, occurred_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (project_id, current_stage, error_message, now),
                )
            conn.execute("COMMIT;")

        updated = self.get_project(project_id)
        assert updated is not None
        return updated

    def approve_project(self, project_id: str) -> PersonalProject:
        """Aprova manualmente um projeto em AWAITING_APPROVAL (sem publicar)."""
        proj = self.get_project(project_id)
        if proj is None:
            raise KeyError(f"Projeto não encontrado: {project_id}")
        if proj.status != ProjectStatus.AWAITING_APPROVAL.value:
            raise ValueError(f"Projeto {project_id} não está em AWAITING_APPROVAL (atual: {proj.status})")
        return self.update_stage(
            project_id,
            status=ProjectStatus.APPROVED,
            current_stage="APPROVED",
            error_message=None,
        )

    def reject_project(self, project_id: str, reason: str = "") -> PersonalProject:
        """Rejeita manualmente um projeto em AWAITING_APPROVAL."""
        proj = self.get_project(project_id)
        if proj is None:
            raise KeyError(f"Projeto não encontrado: {project_id}")
        if proj.status != ProjectStatus.AWAITING_APPROVAL.value:
            raise ValueError(f"Projeto {project_id} não está em AWAITING_APPROVAL (atual: {proj.status})")
        return self.update_stage(
            project_id,
            status=ProjectStatus.REJECTED,
            current_stage="REJECTED",
            error_message=reason or "Rejeitado na revisão humana",
        )

    def assert_auto_publish_blocked(self) -> None:
        """Bloqueia qualquer tentativa de publicação automática no Personal Mode."""
        raise AutoPublishBlockedError(
            "Publicação automática é proibida no Personal Mode. A publicação é manual e separada."
        )

    def acquire_lock(self, project_id: str, owner_token: Optional[str] = None) -> str:
        """Adquire lock exclusivo local com recuperação segura de locks comprovadamente abandonados."""
        token = owner_token or uuid.uuid4().hex
        now = _utc_now()
        pid = os.getpid()
        creation_time = _get_process_creation_time(pid)
        hostname = _get_hostname()

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            row = conn.execute(
                """
                SELECT owner_token, pid, owner_pid, process_creation_time, hostname
                FROM project_locks
                WHERE project_id = ?
                """,
                (project_id,),
            ).fetchone()

            if row is not None and row["owner_token"] != token:
                existing_host = row["hostname"]
                if existing_host is not None and existing_host != hostname:
                    conn.execute("ROLLBACK;")
                    raise DuplicateExecutionError(
                        f"Projeto {project_id} bloqueado por outro host ({existing_host})."
                    )
                existing_pid = row["owner_pid"] if row["owner_pid"] is not None else row["pid"]
                proc_status = _check_process_status(int(existing_pid), row["process_creation_time"])
                if proc_status not in {"DEAD", "REUSED"}:
                    conn.execute("ROLLBACK;")
                    raise DuplicateExecutionError(
                        f"Projeto {project_id} já está em execução (pid={existing_pid}, status={proc_status})."
                    )

            conn.execute(
                """
                INSERT INTO project_locks (
                    project_id, owner_token, pid, owner_pid,
                    process_creation_time, hostname, acquired_at, heartbeat_at, lock_status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE')
                ON CONFLICT(project_id) DO UPDATE SET
                    owner_token = excluded.owner_token,
                    pid = excluded.pid,
                    owner_pid = excluded.owner_pid,
                    process_creation_time = excluded.process_creation_time,
                    hostname = excluded.hostname,
                    acquired_at = excluded.acquired_at,
                    heartbeat_at = excluded.heartbeat_at,
                    lock_status = 'ACTIVE'
                """,
                (project_id, token, pid, pid, creation_time, hostname, now, now),
            )
            conn.execute("COMMIT;")
        return token

    def heartbeat_lock(self, project_id: str, owner_token: str) -> bool:
        """Atualiza o heartbeat do lock apenas para o proprietário legítimo."""
        now = _utc_now()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            cur = conn.execute(
                "UPDATE project_locks SET heartbeat_at = ? WHERE project_id = ? AND owner_token = ?",
                (now, project_id, owner_token),
            )
            conn.execute("COMMIT;")
        return cur.rowcount > 0

    def release_lock(self, project_id: str, owner_token: str) -> bool:
        """Libera o lock apenas se o caller ainda detiver a posse (ownership)."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            cur = conn.execute(
                "DELETE FROM project_locks WHERE project_id = ? AND owner_token = ?",
                (project_id, owner_token),
            )
            conn.execute("COMMIT;")
        return cur.rowcount > 0

    def force_release_lock(
        self,
        project_id: str,
        reason: str = "administrative_recovery",
        admin_identity: Optional[str] = None,
    ) -> bool:
        """Mecanismo explícito de recuperação administrativa para locks inconclusivos com auditoria transacional."""
        now = _utc_now()
        executor = admin_identity or f"{_get_hostname()}:{os.getpid()}"
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            row = conn.execute(
                """
                SELECT owner_token, pid, owner_pid, process_creation_time, hostname
                FROM project_locks
                WHERE project_id = ?
                """,
                (project_id,),
            ).fetchone()
            cur = conn.execute(
                "DELETE FROM project_locks WHERE project_id = ?",
                (project_id,),
            )
            released = cur.rowcount > 0
            result_str = "SUCCESS" if released else "FAILED"
            prev_token = row["owner_token"] if row else None
            prev_pid = (row["owner_pid"] or row["pid"]) if row else None
            prev_ct = row["process_creation_time"] if row else None
            prev_host = row["hostname"] if row else None
            conn.execute(
                """
                INSERT INTO lock_audit_log (
                    project_id,
                    previous_lock_token,
                    previous_pid,
                    previous_process_creation_time,
                    previous_hostname,
                    reason,
                    admin_identity,
                    result,
                    occurred_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    prev_token,
                    prev_pid,
                    prev_ct,
                    prev_host,
                    reason,
                    executor,
                    result_str,
                    now,
                ),
            )
            conn.execute("COMMIT;")
        return released

    def get_lock_audit_history(self, project_id: str) -> list[dict]:
        """Retorna histórico de auditoria de liberações administrativas de lock."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    project_id,
                    previous_lock_token,
                    previous_pid,
                    previous_process_creation_time,
                    previous_hostname,
                    reason,
                    admin_identity,
                    result,
                    occurred_at
                FROM lock_audit_log
                WHERE project_id = ?
                ORDER BY id ASC
                """,
                (project_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_lock_info(self, project_id: str) -> Optional[dict]:
        """Retorna metadados atuais do lock de um projeto, se existir."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM project_locks WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        return dict(row) if row else None

    def get_state_history(self, project_id: str) -> list[dict]:
        """Retorna histórico de transições de estado do projeto."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT previous_status, new_status, stage, reason, transitioned_at
                FROM project_state_history
                WHERE project_id = ?
                ORDER BY id ASC
                """,
                (project_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_failures(self, project_id: str) -> list[dict]:
        """Retorna histórico de falhas do projeto."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT stage, error_message, occurred_at FROM project_failures WHERE project_id = ? ORDER BY id ASC",
                (project_id,),
            ).fetchall()
        return [dict(r) for r in rows]
