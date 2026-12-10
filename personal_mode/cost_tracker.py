"""Controle de custos e reserva atômica de orçamento por projeto no Personal Mode."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Callable, Optional, Union

from personal_mode.store import (
    PersonalProjectStore,
    _check_process_status,
    _get_hostname,
    _get_process_creation_time,
)


class CostBudgetExceededError(RuntimeError):
    """Levantada quando uma operação ultrapassaria o limite de gasto do vídeo."""


class PaidOperationNotAuthorizedError(PermissionError):
    """Levantada quando uma operação paga não está autorizada pela configuração."""


class UnknownCostEstimateError(ValueError):
    """Levantada quando estimated_cost_usd é None sem autorização explícita."""


class DuplicateReservationError(RuntimeError):
    """Levantada quando uma reserva já existe ou já foi contabilizada."""


class ReservationStatus(str, Enum):
    """Estados do ciclo de vida de uma reserva de orçamento."""

    RESERVED = "RESERVED"
    COMMITTED = "COMMITTED"
    RELEASED = "RELEASED"
    FAILED = "FAILED"


class RecoveryState(str, Enum):
    """Estados de verificação para recuperação segura de reservas."""

    ACTIVE = "ACTIVE"
    ABANDONED = "ABANDONED"
    UNKNOWN = "UNKNOWN"
    COMPLETED = "COMPLETED"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CostTracker:
    """Registra chamadas, reservas atômicas de orçamento e custos reais por projeto."""

    def __init__(self, store: PersonalProjectStore, allow_paid_calls: bool = False) -> None:
        self.store = store
        self.allow_paid_calls = allow_paid_calls
        self._init_schema()

    def _init_schema(self) -> None:
        with self.store._connect() as conn:
            conn.execute("BEGIN;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS budget_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    estimated_cost_usd REAL,
                    actual_cost_usd REAL,
                    status TEXT NOT NULL,
                    allow_unknown_cost INTEGER NOT NULL DEFAULT 0,
                    reason TEXT,
                    owner_pid INTEGER,
                    owner_process_creation_time REAL,
                    owner_hostname TEXT,
                    owner_token TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(project_id) REFERENCES personal_projects(project_id) ON DELETE CASCADE
                );
                """
            )
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(budget_reservations);").fetchall()
            }
            for col_name, col_def in [
                ("owner_pid", "INTEGER"),
                ("owner_process_creation_time", "REAL"),
                ("owner_hostname", "TEXT"),
                ("owner_token", "TEXT"),
            ]:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE budget_reservations ADD COLUMN {col_name} {col_def};")
            conn.execute("COMMIT;")

    def check_before_paid_operation(
        self,
        project_id: str,
        *,
        provider: str,
        operation: str,
        estimated_cost_usd: Optional[float],
        allow_unknown_cost: bool = False,
    ) -> None:
        """Valida autorização, estimativa e orçamento disponível antes de chamada paga."""
        if not self.allow_paid_calls:
            raise PaidOperationNotAuthorizedError(
                f"Operação paga bloqueada ({provider}/{operation}). Habilite allow_paid_calls para prosseguir."
            )
        if estimated_cost_usd is None and not allow_unknown_cost:
            raise UnknownCostEstimateError(
                f"Estimativa de custo ausente para {provider}/{operation}. "
                "Operações sem estimativa são bloqueadas por padrão."
            )

        with self.store._connect() as conn:
            proj_row = conn.execute(
                "SELECT actual_cost, max_cost_usd FROM personal_projects WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            if proj_row is None:
                raise KeyError(f"Projeto não encontrado: {project_id}")
            reserved_row = conn.execute(
                """
                SELECT COALESCE(SUM(estimated_cost_usd), 0.0) AS total_reserved
                FROM budget_reservations
                WHERE project_id = ? AND status = ?
                """,
                (project_id, ReservationStatus.RESERVED.value),
            ).fetchone()
            active_reserved = float(reserved_row["total_reserved"] or 0.0)
            est = float(estimated_cost_usd) if estimated_cost_usd is not None else 0.0
            if est < 0:
                raise ValueError("estimated_cost_usd não pode ser negativo")
            projected = float(proj_row["actual_cost"]) + active_reserved + est
            max_cost = float(proj_row["max_cost_usd"])
            if projected > max_cost or (estimated_cost_usd is None and projected >= max_cost):
                raise CostBudgetExceededError(
                    f"Orçamento excedido para {project_id}: projetado=${projected:.4f} > limite=${max_cost:.4f}"
                )

    def reserve_budget(
        self,
        project_id: str,
        *,
        provider: str,
        operation: str,
        estimated_cost_usd: Optional[float],
        reservation_id: Optional[str] = None,
        allow_unknown_cost: bool = False,
        reason: Optional[str] = None,
        owner_pid: Optional[int] = None,
        owner_process_creation_time: Optional[float] = None,
        owner_hostname: Optional[str] = None,
        owner_token: Optional[str] = None,
    ) -> str:
        """Reserva atomicamente o valor estimado antes de executar uma operação paga."""
        if not self.allow_paid_calls:
            raise PaidOperationNotAuthorizedError(
                f"Operação paga bloqueada ({provider}/{operation}). Habilite allow_paid_calls para prosseguir."
            )
        if estimated_cost_usd is None and not allow_unknown_cost:
            raise UnknownCostEstimateError(
                f"Estimativa de custo ausente para {provider}/{operation}. "
                "Operações sem estimativa são bloqueadas por padrão."
            )
        if estimated_cost_usd is not None and float(estimated_cost_usd) < 0:
            raise ValueError("estimated_cost_usd não pode ser negativo")

        res_id = reservation_id or f"res_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        est = float(estimated_cost_usd) if estimated_cost_usd is not None else None
        pid = owner_pid if owner_pid is not None else os.getpid()
        ct = (
            owner_process_creation_time
            if owner_process_creation_time is not None
            else _get_process_creation_time(pid)
        )
        host = owner_hostname if owner_hostname is not None else _get_hostname()
        token = owner_token or f"own_{uuid.uuid4().hex}"

        with self.store._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            dup = conn.execute(
                "SELECT reservation_id FROM budget_reservations WHERE reservation_id = ?",
                (res_id,),
            ).fetchone()
            if dup is not None:
                conn.execute("ROLLBACK;")
                raise DuplicateReservationError(f"Reserva duplicada: {res_id}")

            proj_row = conn.execute(
                "SELECT actual_cost, max_cost_usd FROM personal_projects WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            if proj_row is None:
                conn.execute("ROLLBACK;")
                raise KeyError(f"Projeto não encontrado: {project_id}")

            reserved_row = conn.execute(
                """
                SELECT COALESCE(SUM(estimated_cost_usd), 0.0) AS total_reserved
                FROM budget_reservations
                WHERE project_id = ? AND status = ?
                """,
                (project_id, ReservationStatus.RESERVED.value),
            ).fetchone()
            active_reserved = float(reserved_row["total_reserved"] or 0.0)
            projected = float(proj_row["actual_cost"]) + active_reserved + (est or 0.0)
            max_cost = float(proj_row["max_cost_usd"])
            if projected > max_cost or (est is None and projected >= max_cost):
                conn.execute("ROLLBACK;")
                raise CostBudgetExceededError(
                    f"Orçamento excedido para {project_id}: projetado=${projected:.4f} > limite=${max_cost:.4f}"
                )

            conn.execute(
                """
                INSERT INTO budget_reservations (
                    reservation_id, project_id, provider, operation,
                    estimated_cost_usd, actual_cost_usd, status,
                    allow_unknown_cost, reason,
                    owner_pid, owner_process_creation_time, owner_hostname, owner_token,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    res_id,
                    project_id,
                    provider,
                    operation,
                    est,
                    ReservationStatus.RESERVED.value,
                    1 if allow_unknown_cost else 0,
                    reason or ("unknown_cost_explicitly_allowed" if allow_unknown_cost and est is None else None),
                    pid,
                    ct,
                    host,
                    token,
                    now,
                    now,
                ),
            )
            conn.execute("COMMIT;")
        return res_id

    def commit_reservation(
        self,
        reservation_id: str,
        *,
        actual_cost_usd: float,
        service: Optional[str] = None,
        model: str = "default",
        calls: int = 1,
        tokens: Optional[int] = None,
    ) -> None:
        """Confirma uma reserva com o custo real e atualiza os totais do projeto."""
        act = float(actual_cost_usd)
        if act < 0:
            raise ValueError("actual_cost_usd não pode ser negativo")
        now = _utc_now()

        with self.store._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            row = conn.execute(
                "SELECT * FROM budget_reservations WHERE reservation_id = ?",
                (reservation_id,),
            ).fetchone()
            if row is None:
                conn.execute("ROLLBACK;")
                raise KeyError(f"Reserva não encontrada: {reservation_id}")
            if row["status"] != ReservationStatus.RESERVED.value:
                conn.execute("ROLLBACK;")
                raise DuplicateReservationError(
                    f"Reserva {reservation_id} já foi finalizada com status {row['status']}"
                )

            conn.execute(
                """
                UPDATE budget_reservations
                SET status = ?, actual_cost_usd = ?, updated_at = ?
                WHERE reservation_id = ? AND status = ?
                """,
                (
                    ReservationStatus.COMMITTED.value,
                    act,
                    now,
                    reservation_id,
                    ReservationStatus.RESERVED.value,
                ),
            )
            est = float(row["estimated_cost_usd"]) if row["estimated_cost_usd"] is not None else None
            conn.execute(
                """
                INSERT INTO project_costs (
                    project_id, provider, service, model, calls, tokens,
                    estimated_cost_usd, actual_cost_usd, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["project_id"],
                    row["provider"],
                    service or row["operation"],
                    model,
                    int(calls),
                    tokens,
                    est,
                    act,
                    now,
                ),
            )
            conn.execute(
                """
                UPDATE personal_projects
                SET estimated_cost = estimated_cost + ?,
                    actual_cost = actual_cost + ?,
                    updated_at = ?
                WHERE project_id = ?
                """,
                (est or 0.0, act, now, row["project_id"]),
            )
            conn.execute("COMMIT;")

    def release_reservation(
        self,
        reservation_id: str,
        *,
        status: ReservationStatus = ReservationStatus.RELEASED,
        reason: Optional[str] = None,
    ) -> bool:
        """Libera uma reserva em caso de falha ou cancelamento."""
        if status not in {ReservationStatus.RELEASED, ReservationStatus.FAILED}:
            raise ValueError(f"Status inválido para liberação: {status}")
        now = _utc_now()
        with self.store._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            cur = conn.execute(
                """
                UPDATE budget_reservations
                SET status = ?, reason = COALESCE(?, reason), updated_at = ?
                WHERE reservation_id = ? AND status = ?
                """,
                (status.value, reason, now, reservation_id, ReservationStatus.RESERVED.value),
            )
            conn.execute("COMMIT;")
        return cur.rowcount > 0

    def _verify_reservation_state(
        self,
        res_dict: dict,
        verify_fn: Optional[Callable[[dict], Union[RecoveryState, bool, str]]] = None,
    ) -> RecoveryState:
        """Verifica o estado da operação associada à reserva de forma conservadora."""
        if verify_fn is not None:
            try:
                result = verify_fn(res_dict)
            except Exception:
                return RecoveryState.UNKNOWN
            if isinstance(result, RecoveryState):
                return result
            if isinstance(result, str):
                try:
                    return RecoveryState(result.upper())
                except ValueError:
                    return RecoveryState.UNKNOWN
            if isinstance(result, bool):
                # Retrocompatibilidade: True significa operação concluída; False não prova abandono
                # sem verificação de processo.
                if result:
                    return RecoveryState.COMPLETED
            else:
                return RecoveryState.UNKNOWN

        owner_host = res_dict.get("owner_hostname")
        owner_pid = res_dict.get("owner_pid")
        owner_ct = res_dict.get("owner_process_creation_time")

        if not owner_host or owner_host != _get_hostname():
            return RecoveryState.UNKNOWN
        if owner_pid is None or int(owner_pid) <= 0:
            return RecoveryState.UNKNOWN

        try:
            proc_status = _check_process_status(int(owner_pid), owner_ct)
        except Exception:
            return RecoveryState.UNKNOWN

        if proc_status == "DEAD":
            return RecoveryState.ABANDONED
        if proc_status == "ALIVE":
            return RecoveryState.ACTIVE
        return RecoveryState.UNKNOWN

    def recover_abandoned_reservations(
        self,
        project_id: str,
        *,
        verify_fn: Optional[Callable[[dict], Union[RecoveryState, bool, str]]] = None,
    ) -> list[str]:
        """Recupera apenas reservas comprovadamente abandonadas ou reconcilia concluídas."""
        with self.store._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM budget_reservations
                WHERE project_id = ? AND status = ?
                ORDER BY created_at ASC
                """,
                (project_id, ReservationStatus.RESERVED.value),
            ).fetchall()

        recovered: list[str] = []
        for row in rows:
            res_dict = dict(row)
            state = self._verify_reservation_state(res_dict, verify_fn=verify_fn)
            if state == RecoveryState.ABANDONED:
                if self.release_reservation(
                    res_dict["reservation_id"],
                    status=ReservationStatus.FAILED,
                    reason="abandoned_reservation_recovered",
                ):
                    recovered.append(res_dict["reservation_id"])
            elif state == RecoveryState.COMPLETED:
                actual_cost = res_dict.get("actual_cost_usd")
                if actual_cost is None:
                    actual_cost = res_dict.get("estimated_cost_usd")
                if actual_cost is not None:
                    self.commit_reservation(
                        res_dict["reservation_id"],
                        actual_cost_usd=float(actual_cost),
                    )
                    recovered.append(res_dict["reservation_id"])
            # ACTIVE e UNKNOWN preservam a reserva bloqueada.
        return recovered

    def get_reservation(self, reservation_id: str) -> Optional[dict]:
        """Retorna os dados de uma reserva pelo ID."""
        with self.store._connect() as conn:
            row = conn.execute(
                "SELECT * FROM budget_reservations WHERE reservation_id = ?",
                (reservation_id,),
            ).fetchone()
        return dict(row) if row else None

    def record_usage(
        self,
        project_id: str,
        *,
        provider: str,
        service: str,
        model: str,
        calls: int = 1,
        tokens: Optional[int] = None,
        estimated_cost_usd: Optional[float] = 0.0,
        actual_cost_usd: Optional[float] = 0.0,
    ) -> None:
        """Registra uso e atualiza totais no projeto."""
        now = _utc_now()
        est = float(estimated_cost_usd) if estimated_cost_usd is not None else None
        act = float(actual_cost_usd) if actual_cost_usd is not None else None

        with self.store._connect() as conn:
            conn.execute("BEGIN;")
            conn.execute(
                """
                INSERT INTO project_costs (
                    project_id, provider, service, model, calls, tokens,
                    estimated_cost_usd, actual_cost_usd, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, provider, service, model, int(calls), tokens, est, act, now),
            )
            conn.execute(
                """
                UPDATE personal_projects
                SET estimated_cost = estimated_cost + ?,
                    actual_cost = actual_cost + ?,
                    updated_at = ?
                WHERE project_id = ?
                """,
                (est or 0.0, act or 0.0, now, project_id),
            )
            conn.execute("COMMIT;")

    def list_costs(self, project_id: str) -> list[dict]:
        """Lista todos os registros de custo de um projeto."""
        with self.store._connect() as conn:
            rows = conn.execute(
                """
                SELECT provider, service, model, calls, tokens,
                       estimated_cost_usd, actual_cost_usd, recorded_at
                FROM project_costs
                WHERE project_id = ?
                ORDER BY id ASC
                """,
                (project_id,),
            ).fetchall()
        return [dict(r) for r in rows]
