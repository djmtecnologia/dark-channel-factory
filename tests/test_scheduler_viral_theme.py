"""
Testes do cenário ViralTheme ativo no GlobalScheduler (Complemento de Homologação — Prompt 2).

Regra de negócio validada (sem alteração de política):
- Sem ViralTheme ativo: 12 jobs por canal/dia (3 LONG + 9 SHORT).
- Com ViralTheme ativo: 24 jobs por canal/dia (6 LONG + 18 SHORT).
"""

import multiprocessing
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from agents.orchestrator import global_scheduler as gs_mod
from agents.orchestrator.global_scheduler import (
    GlobalScheduler,
    build_idempotency_key,
    configure_engine_for_scheduler,
)
from cloud_hub.models import Channel, Tenant, VideoJob, ViralTheme


def _mp_viral_worker(db_url: str, now_iso: str, result_queue) -> None:
    os.environ["MOCK_LLM"] = "true"
    engine = create_engine(db_url)
    configure_engine_for_scheduler(engine)
    scheduler = GlobalScheduler(engine)
    now_utc = datetime.fromisoformat(now_iso)
    summary = scheduler.run_daily_cycle(now_utc=now_utc)
    engine.dispose()
    result_queue.put(summary)


def _make_engine(tmp_path, name: str = "viral_theme.db"):
    db_path = tmp_path / name
    db_url = f"sqlite:///{db_path.as_posix()}"
    engine = create_engine(db_url)
    configure_engine_for_scheduler(engine)
    SQLModel.metadata.create_all(engine)
    return engine, db_url


def _seed_tenant_and_channel(
    engine,
    *,
    tenant_name: str,
    email: str,
    channel_name: str,
    region: str = "US",
    tz: str = "America/New_York",
    with_viral_theme: bool = True,
    viral_topic: str = "AI Agents 2026 Breakthrough",
):
    with Session(engine) as session:
        tenant = Tenant(name=tenant_name, email=email)
        session.add(tenant)
        session.commit()
        session.refresh(tenant)

        channel = Channel(
            tenant_id=tenant.id,
            name=channel_name,
            identifier=f"ch-{uuid4().hex[:10]}",
            market_region=region,
            language="en-US",
            niche="Tech",
            timezone=tz,
            production_profile="STANDARD_10MIN",
            active=True,
        )
        session.add(channel)
        session.commit()
        session.refresh(channel)

        if with_viral_theme:
            vt = ViralTheme(
                tenant_id=tenant.id,
                topic=viral_topic,
                niche="Tech",
                is_active=True,
            )
            session.add(vt)
            session.commit()

        return tenant.id, channel.id


def test_viral_theme_active_creates_24_jobs_6_long_18_short(tmp_path, monkeypatch):
    monkeypatch.setenv("MOCK_LLM", "true")
    engine, _ = _make_engine(tmp_path, "viral_count.db")
    try:
        _, ch_id = _seed_tenant_and_channel(
            engine,
            tenant_name="Viral Tenant",
            email="viral1@test.local",
            channel_name="Viral Channel US",
            with_viral_theme=True,
            viral_topic="Quantum Computing Revolution",
        )
        now_utc = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)
        scheduler = GlobalScheduler(engine)
        summary = scheduler.run_daily_cycle(now_utc=now_utc)

        assert summary["channels_processed"] == 1
        assert summary["created"] == 24
        assert summary["skipped"] == 0
        assert summary["errors"] == []

        with Session(engine) as s:
            jobs = s.exec(select(VideoJob).where(VideoJob.channel_id == ch_id)).all()
            longs = [j for j in jobs if j.video_type == "LONG"]
            shorts = [j for j in jobs if j.video_type == "SHORT"]

            assert len(jobs) == 24
            assert len(longs) == 6
            assert len(shorts) == 18
            assert sorted(j.slot_index for j in longs) == list(range(6))
            assert sorted(j.slot_index for j in shorts) == list(range(18))
            assert all(j.topic == "Quantum Computing Revolution" for j in longs)
            assert all(j.topic == "SHORT: Quantum Computing Revolution" for j in shorts)
    finally:
        engine.dispose()


def test_viral_theme_ten_executions_no_duplicates(tmp_path, monkeypatch):
    monkeypatch.setenv("MOCK_LLM", "true")
    engine, _ = _make_engine(tmp_path, "viral_10x.db")
    try:
        _, ch_id = _seed_tenant_and_channel(
            engine,
            tenant_name="Viral 10x Tenant",
            email="viral10x@test.local",
            channel_name="Viral 10x Channel",
            with_viral_theme=True,
        )
        now_utc = datetime(2026, 6, 11, 14, 0, tzinfo=timezone.utc)
        scheduler = GlobalScheduler(engine)

        first = scheduler.run_daily_cycle(now_utc=now_utc)
        assert first["created"] == 24
        assert first["skipped"] == 0

        for run_idx in range(2, 11):
            res = scheduler.run_daily_cycle(now_utc=now_utc)
            assert res["created"] == 0, f"Run {run_idx} criou duplicatas: {res}"
            assert res["skipped"] == 24

        with Session(engine) as s:
            jobs = s.exec(select(VideoJob).where(VideoJob.channel_id == ch_id)).all()
            assert len(jobs) == 24
            keys = [j.idempotency_key for j in jobs]
            assert len(set(keys)) == 24
    finally:
        engine.dispose()


def test_viral_theme_concurrent_processes_no_duplicates(tmp_path, monkeypatch):
    monkeypatch.setenv("MOCK_LLM", "true")
    engine, db_url = _make_engine(tmp_path, "viral_mp.db")
    try:
        _, ch_id = _seed_tenant_and_channel(
            engine,
            tenant_name="Viral MP Tenant",
            email="viralmp@test.local",
            channel_name="Viral MP Channel",
            with_viral_theme=True,
        )
    finally:
        engine.dispose()

    now_iso = datetime(2026, 6, 12, 15, 0, tzinfo=timezone.utc).isoformat()
    ctx = multiprocessing.get_context("spawn")
    q = ctx.Queue()
    p1 = ctx.Process(target=_mp_viral_worker, args=(db_url, now_iso, q))
    p2 = ctx.Process(target=_mp_viral_worker, args=(db_url, now_iso, q))
    p1.start()
    p2.start()
    p1.join(timeout=30)
    p2.join(timeout=30)

    assert p1.exitcode == 0
    assert p2.exitcode == 0

    r1 = q.get(timeout=5)
    r2 = q.get(timeout=5)
    assert r1["errors"] == []
    assert r2["errors"] == []
    assert r1["created"] + r2["created"] == 24

    verify_engine = create_engine(db_url)
    try:
        with Session(verify_engine) as s:
            jobs = s.exec(select(VideoJob).where(VideoJob.channel_id == ch_id)).all()
            longs = [j for j in jobs if j.video_type == "LONG"]
            shorts = [j for j in jobs if j.video_type == "SHORT"]
            assert len(jobs) == 24
            assert len(longs) == 6
            assert len(shorts) == 18
            assert len({j.idempotency_key for j in jobs}) == 24
    finally:
        verify_engine.dispose()


def test_viral_theme_partial_recovery(tmp_path, monkeypatch):
    monkeypatch.setenv("MOCK_LLM", "true")
    engine, _ = _make_engine(tmp_path, "viral_partial.db")
    try:
        _, ch_id = _seed_tenant_and_channel(
            engine,
            tenant_name="Viral Partial Tenant",
            email="viralpartial@test.local",
            channel_name="Viral Partial Channel",
            with_viral_theme=True,
        )
        now_utc = datetime(2026, 6, 13, 10, 0, tzinfo=timezone.utc)
        scheduler = GlobalScheduler(engine)

        # Simula 10 jobs já persistidos antes de uma queda no meio do ciclo
        real_insert = gs_mod._atomic_insert_video_job
        inserted_so_far = {"count": 0}

        def _fail_after_10(session, values):
            if inserted_so_far["count"] >= 10:
                session.commit()
                raise RuntimeError("Simulated crash after 10 inserts")
            ok = real_insert(session, values)
            if ok:
                inserted_so_far["count"] += 1
            return ok

        monkeypatch.setattr(gs_mod, "_atomic_insert_video_job", _fail_after_10)
        partial_summary = scheduler.run_daily_cycle(now_utc=now_utc)
        assert len(partial_summary["errors"]) == 1

        with Session(engine) as s:
            assert len(s.exec(select(VideoJob).where(VideoJob.channel_id == ch_id)).all()) == 10

        # Retomada normal: deve criar exatamente os 14 slots faltantes
        monkeypatch.setattr(gs_mod, "_atomic_insert_video_job", real_insert)
        resume_summary = scheduler.run_daily_cycle(now_utc=now_utc)
        assert resume_summary["errors"] == []
        assert resume_summary["created"] == 14
        assert resume_summary["skipped"] == 10

        with Session(engine) as s:
            jobs = s.exec(select(VideoJob).where(VideoJob.channel_id == ch_id)).all()
            assert len(jobs) == 24
            assert len([j for j in jobs if j.video_type == "LONG"]) == 6
            assert len([j for j in jobs if j.video_type == "SHORT"]) == 18
    finally:
        engine.dispose()


def test_viral_theme_channel_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("MOCK_LLM", "true")
    engine, _ = _make_engine(tmp_path, "viral_isolation.db")
    try:
        # Tenant A COM ViralTheme ativo -> 24 jobs (6 LONG + 18 SHORT)
        _, ch_viral_id = _seed_tenant_and_channel(
            engine,
            tenant_name="Tenant A Viral",
            email="tenanta@test.local",
            channel_name="Channel A Viral",
            region="US",
            tz="America/New_York",
            with_viral_theme=True,
            viral_topic="Viral Topic A",
        )
        # Tenant B SEM ViralTheme ativo -> 12 jobs (3 LONG + 9 SHORT)
        _, ch_normal_id = _seed_tenant_and_channel(
            engine,
            tenant_name="Tenant B Normal",
            email="tenantb@test.local",
            channel_name="Channel B Normal",
            region="Brazil",
            tz="America/Sao_Paulo",
            with_viral_theme=False,
        )

        now_utc = datetime(2026, 6, 14, 12, 0, tzinfo=timezone.utc)
        scheduler = GlobalScheduler(engine)
        summary = scheduler.run_daily_cycle(now_utc=now_utc)

        assert summary["channels_processed"] == 2
        assert summary["created"] == 36
        assert summary["skipped"] == 0

        with Session(engine) as s:
            jobs_a = s.exec(select(VideoJob).where(VideoJob.channel_id == ch_viral_id)).all()
            jobs_b = s.exec(select(VideoJob).where(VideoJob.channel_id == ch_normal_id)).all()

            assert len(jobs_a) == 24
            assert len([j for j in jobs_a if j.video_type == "LONG"]) == 6
            assert len([j for j in jobs_a if j.video_type == "SHORT"]) == 18

            assert len(jobs_b) == 12
            assert len([j for j in jobs_b if j.video_type == "LONG"]) == 3
            assert len([j for j in jobs_b if j.video_type == "SHORT"]) == 9
            assert all("Viral Topic A" not in j.topic for j in jobs_b)
    finally:
        engine.dispose()


def test_viral_theme_idempotency_keys_persisted_and_deterministic(tmp_path, monkeypatch):
    monkeypatch.setenv("MOCK_LLM", "true")
    engine, db_url = _make_engine(tmp_path, "viral_keys.db")
    try:
        _, ch_id = _seed_tenant_and_channel(
            engine,
            tenant_name="Viral Keys Tenant",
            email="viralkeys@test.local",
            channel_name="Viral Keys Channel",
            with_viral_theme=True,
        )
        now_utc = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
        scheduler = GlobalScheduler(engine)
        scheduler.run_daily_cycle(now_utc=now_utc)

        with Session(engine) as s:
            jobs = s.exec(select(VideoJob).where(VideoJob.channel_id == ch_id)).all()
            assert len(jobs) == 24
            for job in jobs:
                assert job.idempotency_key is not None
                assert len(job.idempotency_key) == 64
                assert job.scheduled_date_local == "2026-06-16"
                assert job.slot_index is not None
                expected_key = build_idempotency_key(
                    channel_id=ch_id,
                    video_type=job.video_type,
                    production_profile=job.production_profile,
                    scheduled_date_local=job.scheduled_date_local,
                    slot_index=job.slot_index,
                )
                assert job.idempotency_key == expected_key
    finally:
        engine.dispose()

    # Nova engine / reinicialização do scheduler: 0 novos jobs
    engine2 = create_engine(db_url)
    configure_engine_for_scheduler(engine2)
    try:
        scheduler2 = GlobalScheduler(engine2)
        res = scheduler2.run_daily_cycle(now_utc=now_utc)
        assert res["created"] == 0
        assert res["skipped"] == 24
    finally:
        engine2.dispose()
