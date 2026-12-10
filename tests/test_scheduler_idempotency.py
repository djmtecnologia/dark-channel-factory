"""
Suite oficial de testes do Scheduler e Idempotência — Dark Channel Factory v2.7.6 (Prompt 2).

Executa contra banco SQLite isolado (compatível com homologação) com comportamento
transacional real (WAL + busy_timeout + UNIQUE index + ON CONFLICT DO NOTHING).
Cobre todos os 14 cenários obrigatórios do Prompt 2.
"""
from __future__ import annotations

import multiprocessing
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import List
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlmodel import Session, SQLModel, select

import migrate_db
from agents.orchestrator.global_scheduler import (
    GlobalScheduler,
    build_idempotency_key,
    configure_engine_for_scheduler,
    get_channel_timezone,
)
from cloud_hub.models import Channel, Tenant, VideoJob


def _create_homolog_engine(db_path: Path):
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    configure_engine_for_scheduler(engine)
    SQLModel.metadata.create_all(engine)
    migrate_db.migrate(engine)
    return engine


def _seed_tenant_and_channels(engine, specs: List[dict]) -> List[Channel]:
    created: List[Channel] = []
    with Session(engine) as session:
        tenant = Tenant(
            name="Homolog Tenant",
            email=f"homolog-{uuid4().hex[:8]}@example.test",
        )
        session.add(tenant)
        session.commit()
        session.refresh(tenant)

        for spec in specs:
            ch = Channel(
                tenant_id=tenant.id,
                name=spec["name"],
                identifier=spec["identifier"],
                niche=spec.get("niche", "tech"),
                language=spec.get("language", "en-US"),
                market_region=spec.get("market_region", "US"),
                timezone=spec.get("timezone"),
                production_profile=spec.get("production_profile"),
                active=spec.get("active", True),
            )
            session.add(ch)
            created.append(ch)
        session.commit()
        for ch in created:
            session.refresh(ch)
    return created


def _worker_run_daily_cycle_process(db_url: str, iso_now: str, result_queue):
    """Função top-level para teste de concorrência real entre dois processos OS."""
    os.environ["MOCK_LLM"] = "true"
    eng = create_engine(db_url, connect_args={"check_same_thread": False})
    scheduler = GlobalScheduler(eng)
    now_dt = datetime.fromisoformat(iso_now)
    summary = scheduler.run_daily_cycle(now_utc=now_dt)
    eng.dispose()
    result_queue.put(summary)


@pytest.fixture(autouse=True)
def _force_mock_llm(monkeypatch):
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("SKIP_UPLOAD", "true")


# 1. Executar run_daily_cycle() uma vez
def test_01_run_daily_cycle_once(tmp_path):
    engine = _create_homolog_engine(tmp_path / "t01.db")
    channels = _seed_tenant_and_channels(
        engine,
        [{"name": "US Main", "identifier": "us-main", "market_region": "US", "timezone": "America/New_York"}],
    )
    now_utc = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)
    scheduler = GlobalScheduler(engine)

    summary = scheduler.run_daily_cycle(now_utc=now_utc)
    assert summary["channels_processed"] == 1
    assert summary["created"] == 12  # 3 LONG + 9 SHORT
    assert summary["skipped"] == 0
    assert summary["errors"] == []

    with Session(engine) as session:
        jobs = session.exec(select(VideoJob).where(VideoJob.channel_id == channels[0].id)).all()
        assert len(jobs) == 12
        longs = [j for j in jobs if j.video_type == "LONG"]
        shorts = [j for j in jobs if j.video_type == "SHORT"]
        assert len(longs) == 3
        assert len(shorts) == 9
        assert all(j.idempotency_key is not None for j in jobs)
        assert all(j.scheduled_date_local == "2026-06-16" for j in jobs)
    engine.dispose()


# 2. Executar run_daily_cycle() dez vezes no mesmo dia
def test_02_run_daily_cycle_ten_times_same_day(tmp_path):
    engine = _create_homolog_engine(tmp_path / "t02.db")
    _seed_tenant_and_channels(
        engine,
        [{"name": "US Main", "identifier": "us-10x", "market_region": "US", "timezone": "America/New_York"}],
    )
    now_utc = datetime(2026, 6, 15, 15, 0, tzinfo=timezone.utc)
    scheduler = GlobalScheduler(engine)

    first = scheduler.run_daily_cycle(now_utc=now_utc)
    assert first["created"] == 12

    for _ in range(9):
        res = scheduler.run_daily_cycle(now_utc=now_utc)
        assert res["created"] == 0
        assert res["skipped"] == 12
        assert res["errors"] == []

    with Session(engine) as session:
        total = len(session.exec(select(VideoJob)).all())
        assert total == 12
    engine.dispose()


# 3. Executar duas instâncias concorrentes (threads + processos reais no banco)
def test_03_two_concurrent_instances_threads_and_processes(tmp_path):
    db_path = tmp_path / "t03_concurrent.db"
    engine = _create_homolog_engine(db_path)
    _seed_tenant_and_channels(
        engine,
        [
            {"name": "Ch A", "identifier": "ch-a", "market_region": "US", "timezone": "America/New_York"},
            {"name": "Ch B", "identifier": "ch-b", "market_region": "France", "timezone": "Europe/Paris"},
        ],
    )
    now_utc = datetime(2026, 6, 15, 16, 0, tzinfo=timezone.utc)
    barrier = threading.Barrier(2)
    results = []

    def _run_thread():
        eng = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
        sched = GlobalScheduler(eng)
        barrier.wait()
        results.append(sched.run_daily_cycle(now_utc=now_utc))
        eng.dispose()

    t1 = threading.Thread(target=_run_thread)
    t2 = threading.Thread(target=_run_thread)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert len(results) == 2
    assert sum(r["created"] for r in results) == 24
    assert all(r["errors"] == [] for r in results)

    # Agora testa duas instâncias em PROCESSOS separados no dia seguinte
    next_day = datetime(2026, 6, 16, 16, 0, tzinfo=timezone.utc)
    ctx = multiprocessing.get_context("spawn")
    q = ctx.Queue()
    p1 = ctx.Process(target=_worker_run_daily_cycle_process, args=(f"sqlite:///{db_path}", next_day.isoformat(), q))
    p2 = ctx.Process(target=_worker_run_daily_cycle_process, args=(f"sqlite:///{db_path}", next_day.isoformat(), q))
    p1.start()
    p2.start()
    p1.join(timeout=30)
    p2.join(timeout=30)
    assert p1.exitcode == 0
    assert p2.exitcode == 0

    proc_results = [q.get(timeout=5), q.get(timeout=5)]
    assert sum(r["created"] for r in proc_results) == 24
    assert all(r["errors"] == [] for r in proc_results)

    with Session(engine) as session:
        total = len(session.exec(select(VideoJob)).all())
        assert total == 48  # 24 do dia 1 + 24 do dia 2, ZERO duplicatas
    engine.dispose()


# 4. Simular interrupção durante a criação de jobs
def test_04_interruption_during_job_creation_and_resume(tmp_path, monkeypatch):
    engine = _create_homolog_engine(tmp_path / "t04.db")
    _seed_tenant_and_channels(
        engine,
        [{"name": "US Interrupt", "identifier": "us-int", "market_region": "US", "timezone": "America/New_York"}],
    )
    now_utc = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)
    scheduler = GlobalScheduler(engine)

    # Simula que 5 jobs já foram gravados antes de uma queda abrupta
    from agents.orchestrator import global_scheduler as gs_mod

    orig_insert = gs_mod._atomic_insert_video_job
    call_count = {"n": 0}

    def _failing_after_5(session, values):
        call_count["n"] += 1
        inserted = orig_insert(session, values)
        if call_count["n"] == 5:
            session.commit()  # persiste parcialmente antes da queda
            raise RuntimeError("Simulated crash mid-schedule")
        return inserted

    monkeypatch.setattr(gs_mod, "_atomic_insert_video_job", _failing_after_5)
    first = scheduler.run_daily_cycle(now_utc=now_utc)
    assert len(first["errors"]) == 1

    with Session(engine) as session:
        assert len(session.exec(select(VideoJob)).all()) == 5

    # Retomada normal: deve criar exatamente os 7 faltantes, totalizando 12 sem duplicar
    monkeypatch.setattr(gs_mod, "_atomic_insert_video_job", orig_insert)
    resumed = scheduler.run_daily_cycle(now_utc=now_utc)
    assert resumed["created"] == 7
    assert resumed["skipped"] == 5
    assert resumed["errors"] == []

    with Session(engine) as session:
        assert len(session.exec(select(VideoJob)).all()) == 12
    engine.dispose()


# 5. Reiniciar o Factory Service
def test_05_factory_service_restart_no_duplicates(tmp_path):
    db_path = tmp_path / "t05_restart.db"
    engine1 = _create_homolog_engine(db_path)
    _seed_tenant_and_channels(
        engine1,
        [{"name": "Restart Ch", "identifier": "restart-ch", "market_region": "US", "timezone": "America/New_York"}],
    )
    now_utc = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)

    # Instância 1 do Factory Service
    sched1 = GlobalScheduler(engine1)
    r1 = sched1.run_daily_cycle(now_utc=now_utc)
    assert r1["created"] == 12
    engine1.dispose()

    # Simula reinicialização completa do Factory Service (novo engine + novo GlobalScheduler)
    engine2 = _create_homolog_engine(db_path)
    sched2 = GlobalScheduler(engine2)
    r2 = sched2.run_daily_cycle(now_utc=now_utc)
    assert r2["created"] == 0
    assert r2["skipped"] == 12

    with Session(engine2) as session:
        assert len(session.exec(select(VideoJob)).all()) == 12
    engine2.dispose()


# 6. Executar o scheduler no dia seguinte
def test_06_scheduler_next_day_creates_new_cycle(tmp_path):
    engine = _create_homolog_engine(tmp_path / "t06.db")
    _seed_tenant_and_channels(
        engine,
        [{"name": "NextDay Ch", "identifier": "nextday-ch", "market_region": "US", "timezone": "America/New_York"}],
    )
    scheduler = GlobalScheduler(engine)

    day1 = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)
    day2 = datetime(2026, 6, 16, 14, 0, tzinfo=timezone.utc)

    r1 = scheduler.run_daily_cycle(now_utc=day1)
    r2 = scheduler.run_daily_cycle(now_utc=day2)
    assert r1["created"] == 12
    assert r2["created"] == 12

    with Session(engine) as session:
        jobs = session.exec(select(VideoJob)).all()
        assert len(jobs) == 24
        dates = {j.scheduled_date_local for j in jobs}
        assert dates == {"2026-06-16", "2026-06-17"}
    engine.dispose()


# 7. Criar programação para dois canais
def test_07_two_channels_isolated(tmp_path):
    engine = _create_homolog_engine(tmp_path / "t07.db")
    channels = _seed_tenant_and_channels(
        engine,
        [
            {"name": "US Tech", "identifier": "us-tech", "language": "en-US", "market_region": "US", "timezone": "America/New_York", "production_profile": "STANDARD_10MIN"},
            {"name": "BR Tech", "identifier": "br-tech", "language": "pt-BR", "market_region": "Brazil", "timezone": "America/Sao_Paulo", "production_profile": "PILOT_5MIN"},
        ],
    )
    scheduler = GlobalScheduler(engine)
    now_utc = datetime(2026, 6, 15, 15, 0, tzinfo=timezone.utc)

    res = scheduler.run_daily_cycle(now_utc=now_utc)
    assert res["channels_processed"] == 2
    assert res["created"] == 24

    with Session(engine) as session:
        us_jobs = session.exec(select(VideoJob).where(VideoJob.channel_id == channels[0].id)).all()
        br_jobs = session.exec(select(VideoJob).where(VideoJob.channel_id == channels[1].id)).all()
        assert len(us_jobs) == 12
        assert len(br_jobs) == 12
        assert all(j.target_language == "en-US" for j in us_jobs)
        assert all(j.target_language == "pt-BR" for j in br_jobs)
        assert all(j.production_profile == "STANDARD_10MIN" for j in us_jobs if j.video_type == "LONG")
        assert all(j.production_profile == "PILOT_5MIN" for j in br_jobs if j.video_type == "LONG")
    engine.dispose()


# 8. Criar programação para quatro canais
def test_08_four_channels_multichannel(tmp_path):
    engine = _create_homolog_engine(tmp_path / "t08.db")
    channels = _seed_tenant_and_channels(
        engine,
        [
            {"name": "US", "identifier": "ch-us", "language": "en-US", "market_region": "US", "timezone": "America/New_York", "production_profile": "STANDARD_10MIN"},
            {"name": "FR", "identifier": "ch-fr", "language": "fr-FR", "market_region": "France", "timezone": "Europe/Paris", "production_profile": "DOCUMENTARY_20MIN"},
            {"name": "ES", "identifier": "ch-es", "language": "es-ES", "market_region": "Spain", "timezone": "Europe/Madrid", "production_profile": "PILOT_5MIN"},
            {"name": "DE", "identifier": "ch-de", "language": "de-DE", "market_region": "Germany", "timezone": "Europe/Berlin", "production_profile": "STANDARD_10MIN"},
        ],
    )
    scheduler = GlobalScheduler(engine)
    now_utc = datetime(2026, 6, 15, 15, 0, tzinfo=timezone.utc)

    r1 = scheduler.run_daily_cycle(now_utc=now_utc)
    r2 = scheduler.run_daily_cycle(now_utc=now_utc)
    assert r1["channels_processed"] == 4
    assert r1["created"] == 48
    assert r2["created"] == 0
    assert r2["skipped"] == 48

    with Session(engine) as session:
        for ch in channels:
            ch_jobs = session.exec(select(VideoJob).where(VideoJob.channel_id == ch.id)).all()
            assert len(ch_jobs) == 12
            assert all(j.target_language == ch.language for j in ch_jobs)
    engine.dispose()


# 9. Testar timezones diferentes (mudança de dia e horário de verão / DST)
def test_09_different_timezones_day_boundary_and_dst(tmp_path):
    engine = _create_homolog_engine(tmp_path / "t09.db")
    channels = _seed_tenant_and_channels(
        engine,
        [
            {"name": "NY", "identifier": "tz-ny", "market_region": "US", "timezone": "America/New_York"},
            {"name": "Tokyo", "identifier": "tz-jp", "market_region": "Japan", "timezone": "Asia/Tokyo"},
        ],
    )
    scheduler = GlobalScheduler(engine)

    # 2026-06-15 20:00 UTC:
    # - Em America/New_York (UTC-4, DST ativo): 2026-06-15 16:00 -> amanhã local = 2026-06-16
    # - Em Asia/Tokyo (UTC+9): 2026-06-16 05:00 -> amanhã local = 2026-06-17
    now_utc = datetime(2026, 6, 15, 20, 0, tzinfo=timezone.utc)
    res = scheduler.run_daily_cycle(now_utc=now_utc)
    assert res["created"] == 24

    with Session(engine) as session:
        ny_jobs = session.exec(select(VideoJob).where(VideoJob.channel_id == channels[0].id)).all()
        jp_jobs = session.exec(select(VideoJob).where(VideoJob.channel_id == channels[1].id)).all()
        assert all(j.scheduled_date_local == "2026-06-16" for j in ny_jobs)
        assert all(j.scheduled_date_local == "2026-06-17" for j in jp_jobs)

        # Verifica conversão DST: em junho NY é UTC-4, então 11:00 local = 15:00 UTC
        ny_long0 = next(j for j in ny_jobs if j.video_type == "LONG" and j.slot_index == 0)
        assert ny_long0.scheduled_at.hour == 15

    # Verifica inverno (sem DST em NY: UTC-5 -> 11:00 local = 16:00 UTC)
    winter_utc = datetime(2026, 1, 15, 20, 0, tzinfo=timezone.utc)
    sched_utc, local_date = scheduler.get_adaptive_schedule(channels[0], "long", 0, now_utc=winter_utc)
    assert local_date == "2026-01-16"
    assert sched_utc.hour == 16
    engine.dispose()


# 10. Simular falha de banco durante a transação
def test_10_database_failure_during_transaction_isolated(tmp_path, monkeypatch):
    engine = _create_homolog_engine(tmp_path / "t10.db")
    channels = _seed_tenant_and_channels(
        engine,
        [
            {"name": "Fail Ch", "identifier": "fail-ch", "market_region": "US", "timezone": "America/New_York"},
            {"name": "Ok Ch", "identifier": "ok-ch", "market_region": "France", "timezone": "Europe/Paris"},
        ],
    )
    now_utc = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)
    scheduler = GlobalScheduler(engine)

    orig_schedule_channel = scheduler._schedule_channel

    def _fail_first_channel(ch_id, ref_utc):
        if ch_id == channels[0].id:
            raise OperationalError("INSERT", {}, Exception("Simulated DB failure"))
        return orig_schedule_channel(ch_id, ref_utc)

    monkeypatch.setattr(scheduler, "_schedule_channel", _fail_first_channel)
    res = scheduler.run_daily_cycle(now_utc=now_utc)
    assert res["channels_processed"] == 1
    assert res["created"] == 12
    assert len(res["errors"]) == 1

    # Recuperação: restaura método original e reexecuta
    monkeypatch.setattr(scheduler, "_schedule_channel", orig_schedule_channel)
    res2 = scheduler.run_daily_cycle(now_utc=now_utc)
    assert res2["channels_processed"] == 2
    assert res2["created"] == 12  # só o canal que falhou
    assert res2["skipped"] == 12  # o canal Ok não duplica
    assert res2["errors"] == []

    with Session(engine) as session:
        assert len(session.exec(select(VideoJob)).all()) == 24
    engine.dispose()


# 11. Verificar jobs cancelados
def test_11_cancelled_jobs_not_recreated(tmp_path):
    engine = _create_homolog_engine(tmp_path / "t11.db")
    channels = _seed_tenant_and_channels(
        engine,
        [{"name": "Cancel Ch", "identifier": "cancel-ch", "market_region": "US", "timezone": "America/New_York"}],
    )
    now_utc = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)
    scheduler = GlobalScheduler(engine)

    scheduler.run_daily_cycle(now_utc=now_utc)

    # Cancela 2 jobs
    with Session(engine) as session:
        jobs = session.exec(select(VideoJob).where(VideoJob.channel_id == channels[0].id)).all()
        jobs[0].status = "CANCELLED"
        jobs[1].status = "CANCELLED"
        session.add(jobs[0])
        session.add(jobs[1])
        session.commit()

    # Reexecuta scheduler: não deve recriar os jobs cancelados
    res = scheduler.run_daily_cycle(now_utc=now_utc)
    assert res["created"] == 0
    assert res["skipped"] == 12

    with Session(engine) as session:
        all_jobs = session.exec(select(VideoJob).where(VideoJob.channel_id == channels[0].id)).all()
        assert len(all_jobs) == 12
        cancelled = [j for j in all_jobs if j.status == "CANCELLED"]
        assert len(cancelled) == 2
    engine.dispose()


# 12. Verificar jobs já existentes (incluindo legados sem idempotency_key)
def test_12_existing_and_legacy_jobs_preserved(tmp_path):
    engine = _create_homolog_engine(tmp_path / "t12.db")
    channels = _seed_tenant_and_channels(
        engine,
        [{"name": "Legacy Ch", "identifier": "legacy-ch", "market_region": "US", "timezone": "America/New_York"}],
    )
    with Session(engine) as session:
        legacy1 = VideoJob(channel_id=channels[0].id, topic="Legacy 1", status="PUBLISHED", idempotency_key=None)
        legacy2 = VideoJob(channel_id=channels[0].id, topic="Legacy 2", status="READY_FOR_EDIT", idempotency_key=None)
        session.add(legacy1)
        session.add(legacy2)
        session.commit()

    scheduler = GlobalScheduler(engine)
    now_utc = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)
    r = scheduler.run_daily_cycle(now_utc=now_utc)
    assert r["created"] == 12

    with Session(engine) as session:
        all_jobs = session.exec(select(VideoJob)).all()
        assert len(all_jobs) == 14
        legacy_topics = {j.topic for j in all_jobs if j.idempotency_key is None}
        assert legacy_topics == {"Legacy 1", "Legacy 2"}
    engine.dispose()


# 13. Verificar idempotência após recuperação
def test_13_idempotency_after_recovery(tmp_path):
    engine = _create_homolog_engine(tmp_path / "t13.db")
    channels = _seed_tenant_and_channels(
        engine,
        [{"name": "Rec Ch", "identifier": "rec-ch", "market_region": "US", "timezone": "America/New_York"}],
    )
    now_utc = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)
    scheduler = GlobalScheduler(engine)

    # Pré-insere slot 0 manualmente como se tivesse sido criado antes de uma falha
    key0 = build_idempotency_key(
        channel_id=channels[0].id,
        video_type="LONG",
        production_profile="STANDARD_10MIN",
        scheduled_date_local="2026-06-16",
        slot_index=0,
    )
    with Session(engine) as session:
        session.add(
            VideoJob(
                channel_id=channels[0].id,
                topic="Pre-existing slot 0",
                status="READY_FOR_EDIT",
                video_type="LONG",
                production_profile="STANDARD_10MIN",
                scheduled_date_local="2026-06-16",
                slot_index=0,
                idempotency_key=key0,
            )
        )
        session.commit()

    r1 = scheduler.run_daily_cycle(now_utc=now_utc)
    assert r1["created"] == 11
    assert r1["skipped"] == 1

    r2 = scheduler.run_daily_cycle(now_utc=now_utc)
    assert r2["created"] == 0
    assert r2["skipped"] == 12

    with Session(engine) as session:
        slot0 = session.exec(select(VideoJob).where(VideoJob.idempotency_key == key0)).one()
        assert slot0.status == "READY_FOR_EDIT"
        assert slot0.topic == "Pre-existing slot 0"
    engine.dispose()


# 14. Verificar integridade da migration (upgrade + unique constraint + downgrade)
def test_14_migration_integrity_upgrade_and_downgrade(tmp_path):
    db_path = tmp_path / "t14_migration.db"
    engine = create_engine(f"sqlite:///{db_path}")

    # Cria tabelas legadas sem as colunas da Migration 009
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE channels (id TEXT PRIMARY KEY, name TEXT, market_region TEXT);"))
        conn.execute(text("CREATE TABLE video_jobs (id TEXT PRIMARY KEY, channel_id TEXT, topic TEXT);"))
        conn.execute(text("INSERT INTO channels (id, name, market_region) VALUES ('c1', 'Legacy', 'US');"))
        conn.execute(text("INSERT INTO video_jobs (id, channel_id, topic) VALUES ('j1', 'c1', 'Old Job 1');"))
        conn.execute(text("INSERT INTO video_jobs (id, channel_id, topic) VALUES ('j2', 'c1', 'Old Job 2');"))

    # Upgrade (executa 2x para provar idempotência da migration)
    migrate_db.migrate(engine)
    migrate_db.migrate(engine)

    with engine.begin() as conn:
        # Jobs históricos preservados com idempotency_key NULL
        rows = conn.execute(text("SELECT id, idempotency_key FROM video_jobs ORDER BY id;")).fetchall()
        assert rows == [("j1", None), ("j2", None)]

        # Insere job com chave única
        conn.execute(
            text("INSERT INTO video_jobs (id, channel_id, topic, idempotency_key) VALUES ('j3', 'c1', 'New', 'key-abc');")
        )

    # Tentativa de duplicar idempotency_key deve falhar com IntegrityError
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO video_jobs (id, channel_id, topic, idempotency_key) VALUES ('j4', 'c1', 'Dup', 'key-abc');")
            )

    # Downgrade remove índices e colunas da Migration 009 preservando registros
    migrate_db.downgrade(engine)
    with engine.begin() as conn:
        cols = [r[1] for r in conn.execute(text("PRAGMA table_info(video_jobs);")).fetchall()]
        assert "idempotency_key" not in cols
        assert "scheduled_date_local" not in cols
        assert "slot_index" not in cols
        count = conn.execute(text("SELECT count(*) FROM video_jobs;")).scalar()
        assert count == 3
    engine.dispose()
