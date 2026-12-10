"""
Suite oficial de testes do Prompt 3 — Job Lifecycle, Atomic Claim and Concurrency.
Dark Channel Factory v2.7.6

Requisitos de execução:
- Python 3.11.9 64-bit (.venv_homolog\\Scripts\\python.exe)
- Banco SQLite isolado em arquivo com transações reais (WAL + busy_timeout + BEGIN IMMEDIATE)
- Sem mocks de banco de dados
- Cobre integralmente os 24 cenários obrigatórios do Prompt 3, incluindo concorrência
  com threads e processos OS independentes (multiprocessing spawn).
"""
from __future__ import annotations

import multiprocessing
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlmodel import Session, SQLModel, select

import migrate_db
from agents.orchestrator.global_scheduler import configure_engine_for_scheduler
from cloud_hub import main as cloud_hub_main
from cloud_hub.core.job_lifecycle import (
    FencingTokenConflictError,
    InvalidStateTransitionError,
    JobState,
    WorkerAuthenticationError,
    WorkerAuthorizationError,
    approve_job_for_publish,
    authenticate_worker,
    cancel_job_atomic,
    claim_next_job_atomic,
    recover_abandoned_jobs,
    register_worker_node,
    renew_attempt_heartbeat,
    resolve_upload_unknown_with_watchdog_and_reconciliation,
    transition_job_state_fenced,
)
from cloud_hub.models import Channel, Tenant, VideoJob, VideoJobAttempt, WorkerNode


@pytest.fixture(autouse=True)
def _force_safe_homolog_flags(monkeypatch):
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("SKIP_UPLOAD", "true")


def _create_lifecycle_engine(db_path: Path):
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    configure_engine_for_scheduler(engine)
    # Cria apenas tabelas base preexistentes e aplica a migration real idempotente
    SQLModel.metadata.create_all(engine)
    migrate_db.migrate(engine)
    return engine


def _seed_tenant_channel_worker_and_job(
    engine,
    *,
    tenant_name: str = "Tenant Alpha",
    channel_identifier: str = "ch-alpha-us",
    worker_id: str = "worker-alpha-01",
    worker_token: str = "tok-alpha-secret-01",
    bind_worker_to_channel: bool = False,
    job_status: str = JobState.QUEUED.value,
    job_topic: str = "Autonomous AI Factory Lifecycle",
) -> Tuple[Tenant, Channel, WorkerNode, VideoJob]:
    with Session(engine, expire_on_commit=False) as session:
        tenant = Tenant(
            name=tenant_name,
            email=f"{tenant_name.lower().replace(' ', '-')}-{uuid4().hex[:6]}@test.local",
        )
        session.add(tenant)
        session.commit()
        session.refresh(tenant)

        channel = Channel(
            tenant_id=tenant.id,
            name=f"Channel {channel_identifier}",
            identifier=f"{channel_identifier}-{uuid4().hex[:6]}",
            niche="AI + Money + Stories",
            language="en-US",
            market_region="US",
            timezone="America/New_York",
            production_profile="PILOT_5MIN",
            active=True,
        )
        session.add(channel)
        session.commit()
        session.refresh(channel)

        worker = register_worker_node(
            session,
            worker_id=worker_id,
            tenant_id=tenant.id,
            raw_token=worker_token,
            channel_id=channel.id if bind_worker_to_channel else None,
            active=True,
        )

        job = VideoJob(
            channel_id=channel.id,
            topic=job_topic,
            status=job_status,
            video_type="LONG",
            production_profile="PILOT_5MIN",
            target_language="en-US",
            script_data={"title": job_topic, "scenes": [{"narration": "Scene 1"}]},
        )
        session.add(job)
        session.commit()
        session.refresh(job)

        return tenant, channel, worker, job


def _build_test_client(engine) -> TestClient:
    def _override_get_session():
        with Session(engine) as s:
            yield s

    cloud_hub_main.app.dependency_overrides[cloud_hub_main.get_session] = _override_get_session
    return TestClient(cloud_hub_main.app)


# Funções top-level para multiprocessing ("spawn" no Windows)
def _os_process_claim_worker(
    db_url: str,
    worker_id: str,
    worker_token: str,
    start_event,
    result_queue,
):
    """Processo OS independente que autentica e disputa atomic claim no banco SQLite real."""
    eng = create_engine(db_url, connect_args={"check_same_thread": False, "timeout": 30})
    configure_engine_for_scheduler(eng)
    start_event.wait(timeout=15)
    try:
        with Session(eng) as session:
            worker = authenticate_worker(session, worker_id=worker_id, raw_token=worker_token)
            claimed = claim_next_job_atomic(session, worker=worker)
            if claimed is not None:
                result_queue.put(
                    {
                        "worker_id": worker_id,
                        "claimed": True,
                        "job_id": str(claimed.job_id),
                        "attempt_id": str(claimed.attempt_id),
                        "fencing_token": claimed.fencing_token,
                        "attempt_number": claimed.attempt_number,
                    }
                )
            else:
                result_queue.put({"worker_id": worker_id, "claimed": False})
    except Exception as exc:
        result_queue.put({"worker_id": worker_id, "claimed": False, "error": str(exc)})
    finally:
        eng.dispose()


def _os_process_recovery_worker(
    db_url: str,
    iso_now: str,
    start_event,
    result_queue,
):
    """Processo OS independente que executa recover_abandoned_jobs concorrentemente."""
    eng = create_engine(db_url, connect_args={"check_same_thread": False, "timeout": 30})
    configure_engine_for_scheduler(eng)
    now_dt = datetime.fromisoformat(iso_now)
    start_event.wait(timeout=15)
    try:
        with Session(eng) as session:
            summary = recover_abandoned_jobs(session, now_utc=now_dt)
            result_queue.put(summary)
    except Exception as exc:
        result_queue.put({"recovered_to_queued": 0, "moved_to_upload_unknown": 0, "error": str(exc)})
    finally:
        eng.dispose()


# =============================================================================
# 1. Claim por um único worker
# =============================================================================
def test_01_single_worker_atomic_claim(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t01.db")
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(engine)
    client = _build_test_client(engine)

    resp = client.post(
        "/worker/next-job",
        headers={"X-Worker-ID": worker.worker_id, "Authorization": "Bearer tok-alpha-secret-01"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == JobState.CLAIMED.value
    assert data["job_id"] == str(job.id)
    assert data["worker_id"] == worker.worker_id
    assert data["tenant_id"] == str(tenant.id)
    assert data["channel_id"] == str(channel.id)
    assert data["attempt_number"] == 1
    assert data["fencing_token"] == 1
    assert data["attempt_id"] is not None
    assert data["lease_expires_at"] is not None

    # Verifica persistência no banco
    with Session(engine) as session:
        db_job = session.get(VideoJob, job.id)
        assert db_job.status == JobState.CLAIMED.value
        assert db_job.worker_id == worker.worker_id
        assert db_job.fencing_token == 1
        assert db_job.attempt_count == 1
        assert str(db_job.active_attempt_id) == data["attempt_id"]

        attempts = session.exec(select(VideoJobAttempt).where(VideoJobAttempt.job_id == job.id)).all()
        assert len(attempts) == 1
        att = attempts[0]
        assert str(att.attempt_id) == data["attempt_id"]
        assert att.worker_id == worker.worker_id
        assert att.tenant_id == tenant.id
        assert att.channel_id == channel.id
        assert att.attempt_number == 1
        assert att.fencing_token == 1
        assert att.status == JobState.CLAIMED.value
        assert att.is_active is True
        assert att.claimed_at is not None
        assert att.heartbeat_at is not None
        assert att.lease_expires_at is not None
    engine.dispose()


# =============================================================================
# 2. Dois workers concorrentes pelo mesmo job
# =============================================================================
def test_02_two_concurrent_workers_same_job(tmp_path):
    db_path = tmp_path / "t02.db"
    engine = _create_lifecycle_engine(db_path)
    tenant, channel, w1, job = _seed_tenant_channel_worker_and_job(
        engine, worker_id="w-conc-1", worker_token="tok-conc-1"
    )
    with Session(engine) as session:
        register_worker_node(
            session, worker_id="w-conc-2", tenant_id=tenant.id, raw_token="tok-conc-2"
        )

    barrier = threading.Barrier(2)
    results: List[Any] = []

    def _claim_in_thread(wid: str, tok: str):
        eng = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False, "timeout": 30})
        configure_engine_for_scheduler(eng)
        try:
            with Session(eng) as s:
                w = authenticate_worker(s, worker_id=wid, raw_token=tok)
                barrier.wait(timeout=10)
                bundle = claim_next_job_atomic(s, worker=w)
                results.append(bundle)
        finally:
            eng.dispose()

    t1 = threading.Thread(target=_claim_in_thread, args=("w-conc-1", "tok-conc-1"))
    t2 = threading.Thread(target=_claim_in_thread, args=("w-conc-2", "tok-conc-2"))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    winners = [r for r in results if r is not None]
    losers = [r for r in results if r is None]
    assert len(winners) == 1
    assert len(losers) == 1
    assert winners[0].job_id == job.id
    assert winners[0].fencing_token == 1

    with Session(engine) as session:
        attempts = session.exec(select(VideoJobAttempt).where(VideoJobAttempt.job_id == job.id)).all()
        assert len(attempts) == 1
        assert attempts[0].is_active is True
    engine.dispose()


# =============================================================================
# 3. Dez workers concorrentes
# =============================================================================
def test_03_ten_concurrent_workers_same_job(tmp_path):
    db_path = tmp_path / "t03.db"
    engine = _create_lifecycle_engine(db_path)
    tenant, _, _, job = _seed_tenant_channel_worker_and_job(
        engine, worker_id="w-10-0", worker_token="tok-10-0"
    )
    with Session(engine) as session:
        for idx in range(1, 10):
            register_worker_node(
                session,
                worker_id=f"w-10-{idx}",
                tenant_id=tenant.id,
                raw_token=f"tok-10-{idx}",
            )

    barrier = threading.Barrier(10)
    results: List[Any] = []
    lock = threading.Lock()

    def _claim_worker(idx: int):
        eng = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False, "timeout": 30})
        configure_engine_for_scheduler(eng)
        try:
            with Session(eng) as s:
                w = authenticate_worker(s, worker_id=f"w-10-{idx}", raw_token=f"tok-10-{idx}")
                barrier.wait(timeout=15)
                bundle = claim_next_job_atomic(s, worker=w)
                with lock:
                    results.append(bundle)
        finally:
            eng.dispose()

    threads = [threading.Thread(target=_claim_worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    winners = [r for r in results if r is not None]
    assert len(winners) == 1
    assert winners[0].job_id == job.id
    assert winners[0].fencing_token == 1
    assert winners[0].attempt_number == 1

    with Session(engine) as session:
        attempts = session.exec(select(VideoJobAttempt).where(VideoJobAttempt.job_id == job.id)).all()
        assert len(attempts) == 1
        db_job = session.get(VideoJob, job.id)
        assert db_job.worker_id == winners[0].worker_id
        assert db_job.active_attempt_id == winners[0].attempt_id
    engine.dispose()


# =============================================================================
# 4. Heartbeat válido
# =============================================================================
def test_04_valid_heartbeat_extends_lease(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t04.db")
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(engine)
    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

    with Session(engine) as session:
        w = authenticate_worker(session, worker_id=worker.worker_id, raw_token="tok-alpha-secret-01")
        claimed = claim_next_job_atomic(session, worker=w, lease_seconds=300, now_utc=t0)
        assert claimed is not None
        initial_lease = claimed.lease_expires_at

        t1 = t0 + timedelta(seconds=120)
        hb_res = renew_attempt_heartbeat(
            session,
            worker=w,
            job_id=claimed.job_id,
            attempt_id=claimed.attempt_id,
            fencing_token=claimed.fencing_token,
            lease_seconds=300,
            now_utc=t1,
        )
        assert hb_res["status"] == "ok"
        new_lease = datetime.fromisoformat(hb_res["lease_expires_at"])
        assert new_lease > initial_lease
        assert new_lease == t1 + timedelta(seconds=300)

        db_job = session.get(VideoJob, job.id)
        db_att = session.get(VideoJobAttempt, claimed.attempt_id)
        assert db_job.lease_expires_at.replace(tzinfo=timezone.utc) == new_lease
        assert db_att.lease_expires_at.replace(tzinfo=timezone.utc) == new_lease
    engine.dispose()


# =============================================================================
# 5. Heartbeat com attempt_id incorreto
# =============================================================================
def test_05_heartbeat_with_wrong_attempt_id_rejected(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t05.db")
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(engine)
    client = _build_test_client(engine)
    headers = {"X-Worker-ID": worker.worker_id, "Authorization": "Bearer tok-alpha-secret-01"}

    claim_res = client.post("/worker/next-job", headers=headers).json()
    wrong_attempt_id = str(uuid4())

    hb_res = client.post(
        f"/worker/heartbeat/{job.id}",
        json={
            "job_id": str(job.id),
            "attempt_id": wrong_attempt_id,
            "fencing_token": claim_res["fencing_token"],
        },
        headers=headers,
    )
    assert hb_res.status_code == 409
    assert "attempt_id" in hb_res.json()["detail"]
    engine.dispose()


# =============================================================================
# 6. Heartbeat com fencing token antigo
# =============================================================================
def test_06_heartbeat_with_stale_fencing_token_rejected(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t06.db")
    tenant, channel, w1, job = _seed_tenant_channel_worker_and_job(
        engine, worker_id="w-hb-1", worker_token="tok-hb-1"
    )
    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

    with Session(engine) as session:
        w2 = register_worker_node(session, worker_id="w-hb-2", tenant_id=tenant.id, raw_token="tok-hb-2")
        c1 = claim_next_job_atomic(session, worker=w1, lease_seconds=60, now_utc=t0)
        assert c1.fencing_token == 1

        # Lease de w1 expira e job é recuperado e assumido por w2 (fencing_token = 3)
        t_expired = t0 + timedelta(seconds=120)
        recover_abandoned_jobs(session, now_utc=t_expired)
        c2 = claim_next_job_atomic(session, worker=w2, lease_seconds=300, now_utc=t_expired)
        assert c2 is not None
        assert c2.fencing_token > c1.fencing_token

        # w1 tenta enviar heartbeat com fencing_token antigo (1)
        with pytest.raises((FencingTokenConflictError, WorkerAuthorizationError)):
            renew_attempt_heartbeat(
                session,
                worker=w1,
                job_id=job.id,
                attempt_id=c1.attempt_id,
                fencing_token=c1.fencing_token,
                now_utc=t_expired + timedelta(seconds=5),
            )

        # Mesmo w2 enviando token antigo (1) para sua tentativa ativa deve ser rejeitado
        with pytest.raises(FencingTokenConflictError):
            renew_attempt_heartbeat(
                session,
                worker=w2,
                job_id=job.id,
                attempt_id=c2.attempt_id,
                fencing_token=1,
                now_utc=t_expired + timedelta(seconds=5),
            )
    engine.dispose()


# =============================================================================
# 7. Lease expirado
# =============================================================================
def test_07_expired_lease_rejects_late_heartbeat_and_recovers(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t07.db")
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(engine)
    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

    with Session(engine) as session:
        w = authenticate_worker(session, worker_id=worker.worker_id, raw_token="tok-alpha-secret-01")
        claimed = claim_next_job_atomic(session, worker=w, lease_seconds=60, now_utc=t0)
        assert claimed is not None

        # Avança relógio além do lease_expires_at
        t_late = t0 + timedelta(seconds=61)
        with pytest.raises(FencingTokenConflictError, match="expirou"):
            renew_attempt_heartbeat(
                session,
                worker=w,
                job_id=job.id,
                attempt_id=claimed.attempt_id,
                fencing_token=claimed.fencing_token,
                now_utc=t_late,
            )

        # Executa serviço de recuperação
        rec = recover_abandoned_jobs(session, now_utc=t_late)
        assert rec["recovered_to_queued"] == 1

        db_job = session.get(VideoJob, job.id)
        assert db_job.status == JobState.QUEUED.value
        assert db_job.active_attempt_id is None
        assert db_job.fencing_token == 2  # Token anterior (1) invalidado
    engine.dispose()


# =============================================================================
# 8. Recuperação concorrente
# =============================================================================
def test_08_concurrent_recovery_proteced_against_double_recovery(tmp_path):
    db_path = tmp_path / "t08.db"
    engine = _create_lifecycle_engine(db_path)
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(engine)
    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

    with Session(engine) as session:
        w = authenticate_worker(session, worker_id=worker.worker_id, raw_token="tok-alpha-secret-01")
        c1 = claim_next_job_atomic(session, worker=w, lease_seconds=30, now_utc=t0)
        transition_job_state_fenced(
            session,
            worker=w,
            job_id=job.id,
            attempt_id=c1.attempt_id,
            fencing_token=c1.fencing_token,
            target_status=JobState.PROCESSING.value,
            now_utc=t0 + timedelta(seconds=5),
        )

    t_expired = t0 + timedelta(minutes=20)
    ctx = multiprocessing.get_context("spawn")
    start_evt = ctx.Event()
    q = ctx.Queue()

    p1 = ctx.Process(
        target=_os_process_recovery_worker,
        args=(f"sqlite:///{db_path}", t_expired.isoformat(), start_evt, q),
    )
    p2 = ctx.Process(
        target=_os_process_recovery_worker,
        args=(f"sqlite:///{db_path}", t_expired.isoformat(), start_evt, q),
    )
    p1.start()
    p2.start()
    start_evt.set()
    p1.join(timeout=30)
    p2.join(timeout=30)
    assert p1.exitcode == 0
    assert p2.exitcode == 0

    r1 = q.get(timeout=5)
    r2 = q.get(timeout=5)
    total_recovered = r1.get("recovered_to_queued", 0) + r2.get("recovered_to_queued", 0)
    assert total_recovered == 1

    with Session(engine) as session:
        db_job = session.get(VideoJob, job.id)
        assert db_job.status == JobState.QUEUED.value
        assert db_job.fencing_token == 2  # Incrementado apenas UMA vez pela recuperação vencedora
    engine.dispose()


# =============================================================================
# 9. Worker antigo tentando atualizar status
# =============================================================================
def test_09_stale_worker_status_update_rejected(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t09.db")
    tenant, channel, w_old, job = _seed_tenant_channel_worker_and_job(
        engine, worker_id="worker-old", worker_token="tok-old"
    )
    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

    with Session(engine) as session:
        w_new = register_worker_node(session, worker_id="worker-new", tenant_id=tenant.id, raw_token="tok-new")
        c_old = claim_next_job_atomic(session, worker=w_old, lease_seconds=30, now_utc=t0)
        transition_job_state_fenced(
            session,
            worker=w_old,
            job_id=job.id,
            attempt_id=c_old.attempt_id,
            fencing_token=c_old.fencing_token,
            target_status=JobState.PROCESSING.value,
            now_utc=t0 + timedelta(seconds=2),
        )

        # Lease expira -> recuperação -> worker-new assume e avança para PROCESSING
        t_exp = t0 + timedelta(minutes=20)
        recover_abandoned_jobs(session, now_utc=t_exp)
        c_new = claim_next_job_atomic(session, worker=w_new, lease_seconds=300, now_utc=t_exp)
        assert c_new is not None
        transition_job_state_fenced(
            session,
            worker=w_new,
            job_id=job.id,
            attempt_id=c_new.attempt_id,
            fencing_token=c_new.fencing_token,
            target_status=JobState.PROCESSING.value,
            now_utc=t_exp + timedelta(seconds=1),
        )

    client = _build_test_client(engine)
    # Worker antigo acorda e tenta mudar status para RENDERED ou FAILED
    stale_resp = client.post(
        f"/worker/report-status/{job.id}",
        json={
            "job_id": str(job.id),
            "attempt_id": str(c_old.attempt_id),
            "fencing_token": c_old.fencing_token,
            "status": JobState.RENDERED.value,
        },
        headers={"X-Worker-ID": "worker-old", "Authorization": "Bearer tok-old"},
    )
    assert stale_resp.status_code in (403, 409)

    with Session(engine) as session:
        db_job = session.get(VideoJob, job.id)
        assert db_job.status == JobState.PROCESSING.value
        assert db_job.worker_id == "worker-new"
        assert db_job.active_attempt_id == c_new.attempt_id
    engine.dispose()


# =============================================================================
# 10. Tentativa antiga tentando finalizar job
# =============================================================================
def test_10_stale_attempt_same_worker_cannot_finalize_job(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t10.db")
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(engine)
    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

    with Session(engine) as session:
        w = authenticate_worker(session, worker_id=worker.worker_id, raw_token="tok-alpha-secret-01")
        # Tentativa 1 do mesmo worker
        att1 = claim_next_job_atomic(session, worker=w, lease_seconds=30, now_utc=t0)
        transition_job_state_fenced(
            session,
            worker=w,
            job_id=job.id,
            attempt_id=att1.attempt_id,
            fencing_token=att1.fencing_token,
            target_status=JobState.PROCESSING.value,
            now_utc=t0 + timedelta(seconds=5),
        )

        # Lease expira -> recuperação -> Tentativa 2 do MESMO worker
        t1 = t0 + timedelta(minutes=20)
        recover_abandoned_jobs(session, now_utc=t1)
        att2 = claim_next_job_atomic(session, worker=w, lease_seconds=300, now_utc=t1)
        assert att2 is not None
        assert att2.attempt_id != att1.attempt_id
        assert att2.fencing_token > att1.fencing_token

        # Tentativa 1 (antiga) tenta finalizar ou falhar o job usando att1.attempt_id / att1.fencing_token
        with pytest.raises(FencingTokenConflictError):
            transition_job_state_fenced(
                session,
                worker=w,
                job_id=job.id,
                attempt_id=att1.attempt_id,
                fencing_token=att1.fencing_token,
                target_status=JobState.FAILED.value,
                error_message="Late failure from attempt 1",
                now_utc=t1 + timedelta(seconds=10),
            )

        # Mesmo se tentar combinar att1.attempt_id com o novo fencing_token de att2 -> rejeitado no DB!
        with pytest.raises(FencingTokenConflictError):
            transition_job_state_fenced(
                session,
                worker=w,
                job_id=job.id,
                attempt_id=att1.attempt_id,
                fencing_token=att2.fencing_token,
                target_status=JobState.FAILED.value,
                now_utc=t1 + timedelta(seconds=10),
            )

        db_job = session.get(VideoJob, job.id)
        assert db_job.status == JobState.CLAIMED.value
        assert db_job.active_attempt_id == att2.attempt_id
    engine.dispose()


# =============================================================================
# 11. Tenant incorreto
# =============================================================================
def test_11_wrong_tenant_blocked_on_claim_heartbeat_and_status(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t11.db")
    tenant_a, ch_a, worker_a, job_a = _seed_tenant_channel_worker_and_job(
        engine, tenant_name="Tenant A", channel_identifier="ch-a", worker_id="w-tenant-a", worker_token="tok-a"
    )
    with Session(engine) as session:
        tenant_b = Tenant(name="Tenant B", email=f"tb-{uuid4().hex[:6]}@test.local")
        session.add(tenant_b)
        session.commit()
        session.refresh(tenant_b)
        ch_b = Channel(
            tenant_id=tenant_b.id,
            name="Channel B",
            identifier=f"ch-b-{uuid4().hex[:6]}",
            niche="Finance",
            language="en-US",
            market_region="US",
            active=True,
        )
        session.add(ch_b)
        session.commit()
        session.refresh(ch_b)
        register_worker_node(session, worker_id="w-tenant-b", tenant_id=tenant_b.id, raw_token="tok-b")

    client = _build_test_client(engine)
    headers_b = {"X-Worker-ID": "w-tenant-b", "Authorization": "Bearer tok-b"}

    # 1. Worker B tenta requisitar job enviando tenant_id de A
    res_cross_claim = client.post(
        "/worker/next-job",
        params={"tenant_id": str(tenant_a.id)},
        headers=headers_b,
    )
    assert res_cross_claim.status_code == 403

    # 2. Worker B faz claim normal: não deve enxergar o job de Tenant A (retorna idle)
    res_idle = client.post("/worker/next-job", headers=headers_b)
    assert res_idle.status_code == 200
    assert res_idle.json()["status"] == "idle"

    # 3. Worker A faz claim legítimo do job A; Worker B tenta enviar heartbeat ou atualizar status do job A
    headers_a = {"X-Worker-ID": "w-tenant-a", "Authorization": "Bearer tok-a"}
    claimed_a = client.post("/worker/next-job", headers=headers_a).json()
    assert claimed_a["job_id"] == str(job_a.id)

    hb_cross = client.post(
        f"/worker/heartbeat/{job_a.id}",
        json={
            "job_id": str(job_a.id),
            "attempt_id": claimed_a["attempt_id"],
            "fencing_token": claimed_a["fencing_token"],
        },
        headers=headers_b,
    )
    assert hb_cross.status_code == 403

    st_cross = client.post(
        f"/worker/report-status/{job_a.id}",
        json={
            "job_id": str(job_a.id),
            "attempt_id": claimed_a["attempt_id"],
            "fencing_token": claimed_a["fencing_token"],
            "status": JobState.PROCESSING.value,
        },
        headers=headers_b,
    )
    assert st_cross.status_code == 403
    engine.dispose()


# =============================================================================
# 12. Channel_id incorreto
# =============================================================================
def test_12_wrong_channel_id_blocked(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t12.db")
    tenant, ch1, w_ch1, job_ch1 = _seed_tenant_channel_worker_and_job(
        engine,
        worker_id="w-bound-ch1",
        worker_token="tok-ch1",
        bind_worker_to_channel=True,
    )
    with Session(engine) as session:
        ch2 = Channel(
            tenant_id=tenant.id,
            name="Channel 2 Same Tenant",
            identifier=f"ch2-{uuid4().hex[:6]}",
            niche="Crypto",
            language="en-US",
            market_region="US",
            active=True,
        )
        session.add(ch2)
        session.commit()
        session.refresh(ch2)
        job_ch2 = VideoJob(
            channel_id=ch2.id,
            topic="Job on Channel 2",
            status=JobState.QUEUED.value,
            video_type="LONG",
        )
        session.add(job_ch2)
        session.commit()
        session.refresh(job_ch2)
        ch2_id = ch2.id

    client = _build_test_client(engine)
    headers = {"X-Worker-ID": "w-bound-ch1", "Authorization": "Bearer tok-ch1"}

    # Worker vinculado a ch1 tenta fazer claim pedindo ch2
    res_wrong_ch = client.post(
        "/worker/next-job",
        params={"channel_id": str(ch2_id)},
        headers=headers,
    )
    assert res_wrong_ch.status_code == 403

    # Worker vinculado a ch1 faz claim legítimo de job_ch1, mas tenta enviar channel_id=ch2 no update
    claimed = client.post("/worker/next-job", headers=headers).json()
    assert claimed["job_id"] == str(job_ch1.id)

    res_tamper_ch = client.post(
        f"/worker/report-status/{job_ch1.id}",
        json={
            "job_id": str(job_ch1.id),
            "attempt_id": claimed["attempt_id"],
            "fencing_token": claimed["fencing_token"],
            "channel_id": str(ch2_id),
            "status": JobState.PROCESSING.value,
        },
        headers=headers,
    )
    assert res_tamper_ch.status_code == 403
    engine.dispose()


# =============================================================================
# 13. Worker sem autenticação
# =============================================================================
def test_13_unauthenticated_worker_rejected_and_no_token_leak(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t13.db")
    _, _, worker, job = _seed_tenant_channel_worker_and_job(
        engine, worker_id="w-auth", worker_token="SUPER_SECRET_WORKER_TOKEN_999"
    )
    client = _build_test_client(engine)

    # Sem headers
    r1 = client.get("/worker/next-job/US")
    assert r1.status_code == 401

    # Com token errado
    r2 = client.post(
        "/worker/next-job",
        headers={"X-Worker-ID": "w-auth", "Authorization": "Bearer WRONG_TOKEN"},
    )
    assert r2.status_code == 401
    assert "SUPER_SECRET_WORKER_TOKEN_999" not in r2.text
    assert "WRONG_TOKEN" not in r2.text

    # Report status sem credenciais
    r3 = client.post(f"/worker/report-status/{job.id}", params={"status": "PROCESSING"})
    assert r3.status_code == 401
    engine.dispose()


# =============================================================================
# 14. Worker sem permissão (inativo/revogado)
# =============================================================================
def test_14_inactive_or_unauthorized_worker_rejected(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t14.db")
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(
        engine, worker_id="w-revoked", worker_token="tok-revoked"
    )
    with Session(engine) as session:
        db_w = session.exec(select(WorkerNode).where(WorkerNode.worker_id == "w-revoked")).one()
        db_w.active = False
        session.add(db_w)
        session.commit()

    client = _build_test_client(engine)
    res = client.post(
        "/worker/next-job",
        headers={"X-Worker-ID": "w-revoked", "Authorization": "Bearer tok-revoked"},
    )
    assert res.status_code == 403
    assert "inativo" in res.json()["detail"].lower()
    engine.dispose()


# =============================================================================
# 15. Falha do banco durante claim
# =============================================================================
def test_15_database_failure_during_claim_rolls_back_cleanly(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t15.db")
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(engine)

    # Usa trigger SQLite real para abortar a inserção em video_job_attempts durante o claim,
    # comprovando que o UPDATE em video_jobs sofre rollback atômico na mesma transação!
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TRIGGER trg_fail_attempt_insert
                BEFORE INSERT ON video_job_attempts
                BEGIN
                    SELECT RAISE(ABORT, 'Simulated DB storage failure during attempt creation');
                END;
                """
            )
        )

    with Session(engine) as session:
        w = authenticate_worker(session, worker_id=worker.worker_id, raw_token="tok-alpha-secret-01")
        claimed = claim_next_job_atomic(session, worker=w)
        assert claimed is None

    # Verifica que o rollback reverteu o status, active_attempt_id e fencing_token do VideoJob
    with Session(engine) as session:
        db_job = session.get(VideoJob, job.id)
        assert db_job.status == JobState.QUEUED.value
        assert db_job.active_attempt_id is None
        assert db_job.fencing_token == 0
        assert db_job.attempt_count == 0
        attempts = session.exec(select(VideoJobAttempt)).all()
        assert len(attempts) == 0

    # Remove a falha simulada e confirma que o claim funciona normalmente
    with engine.begin() as conn:
        conn.execute(text("DROP TRIGGER trg_fail_attempt_insert;"))

    with Session(engine) as session:
        w = authenticate_worker(session, worker_id=worker.worker_id, raw_token="tok-alpha-secret-01")
        claimed_ok = claim_next_job_atomic(session, worker=w)
        assert claimed_ok is not None
        assert claimed_ok.fencing_token == 1
    engine.dispose()


# =============================================================================
# 16. Reinicialização durante processamento
# =============================================================================
def test_16_restart_during_processing_persists_state_consistently(tmp_path):
    db_path = tmp_path / "t16.db"
    engine1 = _create_lifecycle_engine(db_path)
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(engine1)
    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

    with Session(engine1) as session:
        w = authenticate_worker(session, worker_id=worker.worker_id, raw_token="tok-alpha-secret-01")
        claimed = claim_next_job_atomic(session, worker=w, lease_seconds=60, now_utc=t0)
        transition_job_state_fenced(
            session,
            worker=w,
            job_id=job.id,
            attempt_id=claimed.attempt_id,
            fencing_token=claimed.fencing_token,
            target_status=JobState.PROCESSING.value,
            now_utc=t0 + timedelta(seconds=5),
        )
        attempt_1_id = claimed.attempt_id
    # Simula queda/reinicialização completa do servidor e do banco (dispose engine1)
    engine1.dispose()

    # Reabre nova instância de engine
    engine2 = _create_lifecycle_engine(db_path)
    with Session(engine2) as session:
        db_job = session.get(VideoJob, job.id)
        db_att = session.get(VideoJobAttempt, attempt_1_id)
        assert db_job.status == JobState.PROCESSING.value
        assert db_job.active_attempt_id == attempt_1_id
        assert db_att.status == JobState.PROCESSING.value
        assert db_att.started_at is not None
        assert db_att.is_active is True
    engine2.dispose()


# =============================================================================
# 17. Recuperação após falha
# =============================================================================
def test_17_recovery_after_worker_crash_and_completion_by_second_worker(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t17.db")
    tenant, channel, w1, job = _seed_tenant_channel_worker_and_job(
        engine, worker_id="w-crash-1", worker_token="tok-crash-1"
    )
    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

    with Session(engine) as session:
        w2 = register_worker_node(session, worker_id="w-rescue-2", tenant_id=tenant.id, raw_token="tok-rescue-2")
        c1 = claim_next_job_atomic(session, worker=w1, lease_seconds=60, now_utc=t0)
        transition_job_state_fenced(
            session,
            worker=w1,
            job_id=job.id,
            attempt_id=c1.attempt_id,
            fencing_token=c1.fencing_token,
            target_status=JobState.PROCESSING.value,
            now_utc=t0 + timedelta(seconds=10),
        )

        # Worker 1 morre; lease expira; serviço de recuperação atua
        t_rec = t0 + timedelta(minutes=20)
        rec_summary = recover_abandoned_jobs(session, now_utc=t_rec)
        assert rec_summary["recovered_to_queued"] == 1

        # Worker 2 assume e leva até AWAITING_APPROVAL
        c2 = claim_next_job_atomic(session, worker=w2, lease_seconds=300, now_utc=t_rec + timedelta(seconds=1))
        assert c2 is not None
        assert c2.attempt_number == 2
        assert c2.fencing_token == 3  # 1 (c1) -> 2 (recovery invalidation) -> 3 (c2)

        for st in (
            JobState.PROCESSING.value,
            JobState.RENDERED.value,
            JobState.QC_PENDING.value,
            JobState.QC_APPROVED.value,
            JobState.AWAITING_APPROVAL.value,
        ):
            transition_job_state_fenced(
                session,
                worker=w2,
                job_id=job.id,
                attempt_id=c2.attempt_id,
                fencing_token=c2.fencing_token,
                target_status=st,
                now_utc=t_rec + timedelta(seconds=10),
            )

        db_job = session.get(VideoJob, job.id)
        assert db_job.status == JobState.AWAITING_APPROVAL.value
        assert db_job.active_attempt_id is None
    engine.dispose()


# =============================================================================
# 18. Job cancelado
# =============================================================================
def test_18_cancelled_job_invalidates_token_and_preserves_attempt_history(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t18.db")
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(engine)
    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

    with Session(engine) as session:
        w = authenticate_worker(session, worker_id=worker.worker_id, raw_token="tok-alpha-secret-01")
        claimed = claim_next_job_atomic(session, worker=w, lease_seconds=300, now_utc=t0)
        transition_job_state_fenced(
            session,
            worker=w,
            job_id=job.id,
            attempt_id=claimed.attempt_id,
            fencing_token=claimed.fencing_token,
            target_status=JobState.PROCESSING.value,
            now_utc=t0 + timedelta(seconds=5),
        )

        # Operador cancela o job enquanto estava em PROCESSING
        cancel_res = cancel_job_atomic(
            session,
            job_id=job.id,
            tenant_id=tenant.id,
            reason="Editorial cancellation",
            now_utc=t0 + timedelta(seconds=20),
        )
        assert cancel_res["new_status"] == JobState.CANCELLED.value
        assert cancel_res["fencing_token"] == 2

        # Worker em voo tenta enviar heartbeat ou mudar para RENDERED -> rejeitado!
        with pytest.raises(FencingTokenConflictError):
            renew_attempt_heartbeat(
                session,
                worker=w,
                job_id=job.id,
                attempt_id=claimed.attempt_id,
                fencing_token=claimed.fencing_token,
                now_utc=t0 + timedelta(seconds=25),
            )

        with pytest.raises(FencingTokenConflictError):
            transition_job_state_fenced(
                session,
                worker=w,
                job_id=job.id,
                attempt_id=claimed.attempt_id,
                fencing_token=claimed.fencing_token,
                target_status=JobState.RENDERED.value,
                now_utc=t0 + timedelta(seconds=25),
            )

        # Novo claim também não pode pegar job cancelado
        assert claim_next_job_atomic(session, worker=w, now_utc=t0 + timedelta(seconds=30)) is None

        # Histórico da tentativa permanece preservado
        att = session.get(VideoJobAttempt, claimed.attempt_id)
        assert att is not None
        assert att.is_active is False
        assert att.status == JobState.CANCELLED.value
        assert att.finished_at is not None
    engine.dispose()


# =============================================================================
# 19. Job terminal
# =============================================================================
def test_19_terminal_states_cannot_be_reopened(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t19.db")
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(engine)
    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

    with Session(engine) as session:
        w = authenticate_worker(session, worker_id=worker.worker_id, raw_token="tok-alpha-secret-01")
        c1 = claim_next_job_atomic(session, worker=w, lease_seconds=300, now_utc=t0)
        for st in (
            JobState.PROCESSING.value,
            JobState.RENDERED.value,
            JobState.QC_PENDING.value,
            JobState.QC_APPROVED.value,
            JobState.AWAITING_APPROVAL.value,
        ):
            transition_job_state_fenced(
                session,
                worker=w,
                job_id=job.id,
                attempt_id=c1.attempt_id,
                fencing_token=c1.fencing_token,
                target_status=st,
                now_utc=t0 + timedelta(seconds=5),
            )

        # Aprovação humana
        approve_job_for_publish(session, job_id=job.id, tenant_id=tenant.id, now_utc=t0 + timedelta(seconds=10))

        # Claim de upload e publicação com URL externa válida
        c_up = claim_next_job_atomic(
            session, worker=w, claim_phase="UPLOAD", lease_seconds=300, now_utc=t0 + timedelta(seconds=15)
        )
        assert c_up is not None
        transition_job_state_fenced(
            session,
            worker=w,
            job_id=job.id,
            attempt_id=c_up.attempt_id,
            fencing_token=c_up.fencing_token,
            target_status=JobState.UPLOADING.value,
            now_utc=t0 + timedelta(seconds=20),
        )
        transition_job_state_fenced(
            session,
            worker=w,
            job_id=job.id,
            attempt_id=c_up.attempt_id,
            fencing_token=c_up.fencing_token,
            target_status=JobState.PUBLISHED.value,
            published_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            now_utc=t0 + timedelta(seconds=30),
        )

        # Estado PUBLISHED é terminal: não pode ser cancelado, re-aprovado ou re-reivindicado
        with pytest.raises(InvalidStateTransitionError):
            cancel_job_atomic(session, job_id=job.id, tenant_id=tenant.id)

        with pytest.raises(InvalidStateTransitionError):
            approve_job_for_publish(session, job_id=job.id, tenant_id=tenant.id)

        assert claim_next_job_atomic(session, worker=w, claim_phase="UPLOAD") is None
    engine.dispose()


# =============================================================================
# 20. Estado UPLOAD_UNKNOWN (bloqueio de retry inseguro + integração Watchdog)
# =============================================================================
def test_20_upload_unknown_blocks_unsafe_retry_and_integrates_watchdog_evidence(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t20.db")
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(
        engine, job_status=JobState.APPROVED_FOR_PUBLISH.value
    )
    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

    with Session(engine) as session:
        w = authenticate_worker(session, worker_id=worker.worker_id, raw_token="tok-alpha-secret-01")
        c_up = claim_next_job_atomic(session, worker=w, claim_phase="UPLOAD", lease_seconds=60, now_utc=t0)
        assert c_up is not None

        transition_job_state_fenced(
            session,
            worker=w,
            job_id=job.id,
            attempt_id=c_up.attempt_id,
            fencing_token=c_up.fencing_token,
            target_status=JobState.UPLOADING.value,
            execution_id="exec-watchdog-001",
            now_utc=t0 + timedelta(seconds=5),
        )

        # Lease de upload expira!
        # Regra crítica (§8 e §10): expiração de lease de upload NÃO pode liberar retry! Deve ir para UPLOAD_UNKNOWN.
        t_exp = t0 + timedelta(minutes=15)
        rec = recover_abandoned_jobs(session, now_utc=t_exp)
        assert rec["moved_to_upload_unknown"] == 1
        assert rec["recovered_to_queued"] == 0

        db_job = session.get(VideoJob, job.id)
        assert db_job.status == JobState.UPLOAD_UNKNOWN.value

        # Nenhum worker pode fazer claim do job enquanto estiver em UPLOAD_UNKNOWN
        assert claim_next_job_atomic(session, worker=w, claim_phase="UPLOAD", now_utc=t_exp) is None
        assert claim_next_job_atomic(session, worker=w, claim_phase="RENDER", now_utc=t_exp) is None

        # Cenário inconclusivo (ex: Watchdog INCONCLUSIVE ou YouTube CHECK_FAILED) -> continua bloqueado!
        res_inc = resolve_upload_unknown_with_watchdog_and_reconciliation(
            session,
            job_id=job.id,
            attempt_id=c_up.attempt_id,
            fencing_token=c_up.fencing_token,
            termination_verification="INCONCLUSIVE",
            reconciliation_status="CONFIRMED_ABSENT",
            now_utc=t_exp + timedelta(seconds=10),
        )
        assert res_inc["retry_authorized"] is False
        assert session.get(VideoJob, job.id).status == JobState.UPLOAD_UNKNOWN.value

        # Somente quando Watchdog confirma TREE_TERMINATED + Reconciliação CONFIRMED_ABSENT o retry é liberado
        res_ok = resolve_upload_unknown_with_watchdog_and_reconciliation(
            session,
            job_id=job.id,
            attempt_id=c_up.attempt_id,
            fencing_token=c_up.fencing_token,
            termination_verification="TREE_TERMINATED",
            reconciliation_status="CONFIRMED_ABSENT",
            execution_id="exec-watchdog-001",
            now_utc=t_exp + timedelta(seconds=20),
        )
        assert res_ok["retry_authorized"] is True
        assert session.get(VideoJob, job.id).status == JobState.APPROVED_FOR_PUBLISH.value
    engine.dispose()


# =============================================================================
# 21. Publicação sem aprovação
# =============================================================================
def test_21_publish_without_human_approval_strictly_blocked(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t21.db")
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(engine)
    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

    with Session(engine) as session:
        w = authenticate_worker(session, worker_id=worker.worker_id, raw_token="tok-alpha-secret-01")
        claimed = claim_next_job_atomic(session, worker=w, lease_seconds=300, now_utc=t0)
        for st in (
            JobState.PROCESSING.value,
            JobState.RENDERED.value,
            JobState.QC_PENDING.value,
            JobState.QC_APPROVED.value,
        ):
            transition_job_state_fenced(
                session,
                worker=w,
                job_id=job.id,
                attempt_id=claimed.attempt_id,
                fencing_token=claimed.fencing_token,
                target_status=st,
                now_utc=t0 + timedelta(seconds=5),
            )

        # 1. Worker tenta pular de QC_APPROVED direto para APPROVED_FOR_PUBLISH -> BLOQUEADO!
        with pytest.raises(InvalidStateTransitionError, match="aprovação humana"):
            transition_job_state_fenced(
                session,
                worker=w,
                job_id=job.id,
                attempt_id=claimed.attempt_id,
                fencing_token=claimed.fencing_token,
                target_status=JobState.APPROVED_FOR_PUBLISH.value,
                now_utc=t0 + timedelta(seconds=10),
            )

        # 2. Worker tenta pular de QC_APPROVED direto para UPLOADING -> BLOQUEADO!
        with pytest.raises(InvalidStateTransitionError):
            transition_job_state_fenced(
                session,
                worker=w,
                job_id=job.id,
                attempt_id=claimed.attempt_id,
                fencing_token=claimed.fencing_token,
                target_status=JobState.UPLOADING.value,
                now_utc=t0 + timedelta(seconds=10),
            )

        # 3. Worker tenta pular de QC_APPROVED direto para PUBLISHED -> BLOQUEADO!
        with pytest.raises(InvalidStateTransitionError):
            transition_job_state_fenced(
                session,
                worker=w,
                job_id=job.id,
                attempt_id=claimed.attempt_id,
                fencing_token=claimed.fencing_token,
                target_status=JobState.PUBLISHED.value,
                published_url="https://www.youtube.com/watch?v=abc12345",
                now_utc=t0 + timedelta(seconds=10),
            )

        db_job = session.get(VideoJob, job.id)
        assert db_job.status == JobState.QC_APPROVED.value
    engine.dispose()


# =============================================================================
# 22. Preservação das tentativas anteriores
# =============================================================================
def test_22_previous_attempts_history_fully_preserved(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t22.db")
    tenant, channel, worker, job = _seed_tenant_channel_worker_and_job(engine)
    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

    with Session(engine) as session:
        w = authenticate_worker(session, worker_id=worker.worker_id, raw_token="tok-alpha-secret-01")

        # 3 ciclos consecutivos de claim -> processamento -> expiração -> recuperação -> novo claim
        for cycle in range(3):
            t_cycle = t0 + timedelta(hours=cycle)
            c = claim_next_job_atomic(session, worker=w, lease_seconds=60, now_utc=t_cycle)
            assert c is not None
            assert c.attempt_number == cycle + 1
            transition_job_state_fenced(
                session,
                worker=w,
                job_id=job.id,
                attempt_id=c.attempt_id,
                fencing_token=c.fencing_token,
                target_status=JobState.PROCESSING.value,
                now_utc=t_cycle + timedelta(seconds=5),
            )
            if cycle < 2:
                recover_abandoned_jobs(session, now_utc=t_cycle + timedelta(minutes=20), max_retries=5)

        attempts = session.exec(
            select(VideoJobAttempt)
            .where(VideoJobAttempt.job_id == job.id)
            .order_by(VideoJobAttempt.attempt_number.asc())
        ).all()
        assert len(attempts) == 3
        assert [a.attempt_number for a in attempts] == [1, 2, 3]
        assert attempts[0].fencing_token < attempts[1].fencing_token < attempts[2].fencing_token
        assert attempts[0].is_active is False
        assert attempts[1].is_active is False
        assert attempts[2].is_active is True
        assert attempts[0].status == "EXPIRED"
        assert attempts[1].status == "EXPIRED"
        assert attempts[2].status == JobState.PROCESSING.value
    engine.dispose()


# =============================================================================
# 23. Isolamento entre quatro canais
# =============================================================================
def test_23_four_channels_strict_isolation(tmp_path):
    engine = _create_lifecycle_engine(tmp_path / "t23.db")
    channel_specs = [
        ("US Channel", "ch-us", "en-US", "US"),
        ("FR Channel", "ch-fr", "fr-FR", "France"),
        ("ES Channel", "ch-es", "es-ES", "Spain"),
        ("DE Channel", "ch-de", "de-DE", "Germany"),
    ]
    seeded: List[Tuple[Channel, WorkerNode, VideoJob]] = []

    with Session(engine, expire_on_commit=False) as session:
        tenant = Tenant(name="MultiChannel Org", email=f"mc-{uuid4().hex[:6]}@test.local")
        session.add(tenant)
        session.commit()
        session.refresh(tenant)

        for idx, (cname, cid, lang, reg) in enumerate(channel_specs):
            ch = Channel(
                tenant_id=tenant.id,
                name=cname,
                identifier=f"{cid}-{uuid4().hex[:4]}",
                niche="AI + Tech",
                language=lang,
                market_region=reg,
                active=True,
            )
            session.add(ch)
            session.commit()
            session.refresh(ch)

            w = register_worker_node(
                session,
                worker_id=f"worker-ch-{idx}",
                tenant_id=tenant.id,
                raw_token=f"tok-ch-{idx}",
                channel_id=ch.id,
                active=True,
            )
            j = VideoJob(
                channel_id=ch.id,
                topic=f"Topic for {cname}",
                status=JobState.QUEUED.value,
                video_type="LONG",
                target_language=lang,
            )
            session.add(j)
            session.commit()
            session.refresh(j)
            seeded.append((ch, w, j))

    with Session(engine) as session:
        for idx, (ch, w, expected_job) in enumerate(seeded):
            other_ch = seeded[(idx + 1) % 4][0]
            auth_w = authenticate_worker(session, worker_id=w.worker_id, raw_token=f"tok-ch-{idx}")

            # Tentar requisitar outro canal é bloqueado com WorkerAuthorizationError
            with pytest.raises(WorkerAuthorizationError):
                claim_next_job_atomic(session, worker=auth_w, requested_channel_id=other_ch.id)

            # Claim no seu próprio canal retorna exatamente o job daquele canal
            claimed = claim_next_job_atomic(session, worker=auth_w)
            assert claimed is not None
            assert claimed.channel_id == ch.id
            assert claimed.job_id == expected_job.id
            assert claimed.target_language == ch.language

            # Segundo claim para o mesmo worker retorna None (não rouba jobs dos outros 3 canais!)
            assert claim_next_job_atomic(session, worker=auth_w) is None
    engine.dispose()


# =============================================================================
# 24. Concorrência entre processos OS independentes
# =============================================================================
def test_24_concurrency_across_independent_os_processes(tmp_path):
    db_path = tmp_path / "t24_multiprocess.db"
    engine = _create_lifecycle_engine(db_path)
    tenant, channel, _, job = _seed_tenant_channel_worker_and_job(
        engine, worker_id="w-os-0", worker_token="tok-os-0"
    )
    num_processes = 4
    with Session(engine) as session:
        for idx in range(1, num_processes):
            register_worker_node(
                session,
                worker_id=f"w-os-{idx}",
                tenant_id=tenant.id,
                raw_token=f"tok-os-{idx}",
            )

    ctx = multiprocessing.get_context("spawn")
    start_evt = ctx.Event()
    result_q = ctx.Queue()

    procs = [
        ctx.Process(
            target=_os_process_claim_worker,
            args=(f"sqlite:///{db_path}", f"w-os-{idx}", f"tok-os-{idx}", start_evt, result_q),
        )
        for idx in range(num_processes)
    ]
    for p in procs:
        p.start()

    # Libera todos os 4 processos simultaneamente contra o arquivo SQLite real
    start_evt.set()

    for p in procs:
        p.join(timeout=30)
        assert p.exitcode == 0

    outcomes = [result_q.get(timeout=5) for _ in range(num_processes)]
    winners = [o for o in outcomes if o.get("claimed") is True]
    losers = [o for o in outcomes if o.get("claimed") is False]

    assert len(winners) == 1
    assert len(losers) == num_processes - 1
    assert winners[0]["job_id"] == str(job.id)
    assert winners[0]["fencing_token"] == 1
    assert winners[0]["attempt_number"] == 1

    with Session(engine) as session:
        attempts = session.exec(select(VideoJobAttempt).where(VideoJobAttempt.job_id == job.id)).all()
        assert len(attempts) == 1
        assert str(attempts[0].attempt_id) == winners[0]["attempt_id"]
        assert attempts[0].worker_id == winners[0]["worker_id"]
        assert attempts[0].is_active is True
    engine.dispose()
