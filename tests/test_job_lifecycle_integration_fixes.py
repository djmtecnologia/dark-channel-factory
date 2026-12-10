"""
Testes obrigatórios do Complemento de Homologação — Prompt 3 (Integração Real do Job Lifecycle).
Executa contra banco SQLite real em disco (sem mocks de banco) e API FastAPI real.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlmodel import SQLModel, Session, create_engine, select

import cloud_hub.main as cloud_hub_main
import desktop_node
from cloud_hub.core.job_lifecycle import (
    FencingTokenConflictError,
    JobState,
    WorkerAuthorizationError,
    claim_next_job_atomic,
    ensure_utc,
    normalize_market_region,
    recover_abandoned_jobs,
    register_worker_node,
    renew_attempt_heartbeat,
    transition_job_state_fenced,
    utc_now,
)
from cloud_hub.models import Channel, Tenant, VideoJob, VideoJobAttempt, WorkerNode
from desktop_worker.heartbeat_manager import JobHeartbeatManager
from migrate_db import migrate


def _build_homolog_engine(tmp_path: Path, name: str = "homolog_fix.db"):
    db_path = tmp_path / name
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    SQLModel.metadata.create_all(engine)
    migrate(engine)
    return engine, db_path


def _seed_tenant_and_four_channels(session: Session) -> tuple[Tenant, Dict[str, Channel]]:
    tenant = Tenant(
        id=uuid4(),
        name="Homolog Tenant",
        email=f"homolog-{uuid4().hex[:8]}@factory.local",
        password_hash="not-used-in-worker-tests",
    )
    session.add(tenant)
    specs = [
        ("en-US", "US", "en-US"),
        ("fr-FR", "FR", "fr-FR"),
        ("es-ES", "ES", "es-ES"),
        ("de-DE", "DE", "de-DE"),
    ]
    channels: Dict[str, Channel] = {}
    for lang, region, ident in specs:
        ch = Channel(
            id=uuid4(),
            tenant_id=tenant.id,
            name=f"Channel {lang}",
            identifier=f"{ident}-{uuid4().hex[:6]}",
            niche="Tech",
            language=lang,
            market_region=region,
            active=True,
        )
        session.add(ch)
        channels[lang] = ch
    session.commit()
    return tenant, channels


def _make_api_client(engine):
    def _override_session():
        with Session(engine) as s:
            yield s

    cloud_hub_main.app.dependency_overrides[cloud_hub_main.get_session] = _override_session
    return TestClient(cloud_hub_main.app)


class _TestClientRequestsAdapter:
    """Adapta fastapi.testclient.TestClient para a assinatura requests.post(url, json=..., headers=..., timeout=...)."""

    def __init__(self, client: TestClient):
        self.client = client

    def post(self, url: str, *, json=None, headers=None, timeout=None):
        # Extrai apenas o path relativo (ex: http://testserver/worker/heartbeat/...)
        path = url.split("://", 1)[-1]
        if "/" in path:
            path = "/" + path.split("/", 1)[1]
        return self.client.post(path, json=json, headers=headers)


# =============================================================================
# 1. HEARTBEAT REAL NO desktop_node.py + RENDER > INTERVALO DE HEARTBEAT
# =============================================================================
def test_01_desktop_node_real_heartbeat_during_long_render(tmp_path):
    """
    Comprova que desktop_node.execute_claimed_job() inicia heartbeat real em thread
    dedicada após o claim, envia múltiplos heartbeats durante render_video() mais longo
    que o intervalo, mantém o lease válido e encerra o job em AWAITING_APPROVAL.
    """
    engine, _ = _build_homolog_engine(tmp_path, "hb_real.db")
    with Session(engine) as s:
        tenant, channels = _seed_tenant_and_four_channels(s)
        en_ch = channels["en-US"]
        raw_tok = "tok-hb-real-01"
        register_worker_node(s, worker_id="worker-en-01", tenant_id=tenant.id, channel_id=en_ch.id, raw_token=raw_tok)
        job = VideoJob(channel_id=en_ch.id, topic="Long Render Heartbeat Test", status="QUEUED", video_type="LONG")
        s.add(job)
        s.commit()
        job_id = job.id

    client = _make_api_client(engine)
    try:
        headers = {"X-Worker-ID": "worker-en-01", "Authorization": f"Bearer {raw_tok}"}
        claim_res = client.post("/worker/next-job/en-US", headers=headers)
        assert claim_res.status_code == 200
        claimed = claim_res.json()
        assert claimed["job_id"] == str(job_id)
        initial_lease = ensure_utc(claimed["lease_expires_at"])

        adapter = _TestClientRequestsAdapter(client)

        def simulated_long_render(job_ctx):
            # Dura ~0.85s com intervalo de heartbeat de 0.15s -> múltiplos heartbeats reais
            time.sleep(0.85)
            assert not job_ctx["_abort_event"].is_set()
            return True

        result = desktop_node.execute_claimed_job(
            claimed,
            cloud_hub_url="http://testserver",
            worker_headers=headers,
            heartbeat_interval_seconds=0.15,
            render_fn=simulated_long_render,
            http_post=adapter.post,
        )

        assert result["outcome"] == "AWAITING_APPROVAL"
        assert result["ownership_lost"] is False
        assert result["heartbeat_count"] >= 3
        assert result["reported_states"] == ["PROCESSING", "RENDERED", "QC_PENDING", "QC_APPROVED", "AWAITING_APPROVAL"]

        with Session(engine) as s:
            db_job = s.get(VideoJob, job_id)
            assert db_job.status == JobState.AWAITING_APPROVAL.value
            assert ensure_utc(db_job.heartbeat_at) > initial_lease - timedelta(seconds=900)
            att = s.exec(select(VideoJobAttempt).where(VideoJobAttempt.job_id == job_id)).first()
            assert att is not None
            assert att.is_active is False
            assert att.status == JobState.AWAITING_APPROVAL.value
    finally:
        cloud_hub_main.app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 2. RENDERIZAÇÃO SUPERIOR A 15 MINUTOS (>900s) COM HEARTBEAT
# =============================================================================
def test_02_render_over_15_minutes_keeps_lease_valid_with_heartbeats(tmp_path):
    """
    Simula uma renderização de 20 minutos (1200s > 900s default render lease)
    enviando heartbeats a cada 60s em relógio controlado. Comprova que o lease
    permanece válido durante toda a operação e o job conclui em AWAITING_APPROVAL.
    """
    engine, _ = _build_homolog_engine(tmp_path, "render_20min.db")
    t0 = datetime(2026, 11, 21, 12, 0, 0, tzinfo=timezone.utc)

    with Session(engine) as s:
        tenant, channels = _seed_tenant_and_four_channels(s)
        en_ch = channels["en-US"]
        worker = register_worker_node(
            s, worker_id="worker-long-20m", tenant_id=tenant.id, channel_id=en_ch.id, raw_token="tok-20m"
        )
        job = VideoJob(channel_id=en_ch.id, topic="20 Min Documentary", status="QUEUED", video_type="LONG")
        s.add(job)
        s.commit()

        claimed = claim_next_job_atomic(s, worker=worker, requested_market_region="en-US", lease_seconds=900, now_utc=t0)
        assert claimed is not None

        transition_job_state_fenced(
            s,
            worker=worker,
            job_id=claimed.job_id,
            attempt_id=claimed.attempt_id,
            fencing_token=claimed.fencing_token,
            target_status="PROCESSING",
            now_utc=t0 + timedelta(seconds=5),
        )

        # Simula 20 minutos (1200s) com heartbeats a cada 60s
        for minute in range(1, 21):
            t_hb = t0 + timedelta(minutes=minute)
            hb_res = renew_attempt_heartbeat(
                s,
                worker=worker,
                job_id=claimed.job_id,
                attempt_id=claimed.attempt_id,
                fencing_token=claimed.fencing_token,
                lease_seconds=900,
                now_utc=t_hb,
            )
            assert hb_res["status"] == "ok"
            # Mesmo após > 15 minutos, recover_abandoned_jobs não recupera o job pois o lease foi renovado
            rec = recover_abandoned_jobs(s, now_utc=t_hb + timedelta(seconds=10))
            assert rec["recovered_to_queued"] == 0
            assert rec["moved_to_upload_unknown"] == 0

        # Finaliza após 20 minutos e 10 segundos
        t_end = t0 + timedelta(minutes=20, seconds=10)
        for st in ("RENDERED", "QC_PENDING", "QC_APPROVED", "AWAITING_APPROVAL"):
            transition_job_state_fenced(
                s,
                worker=worker,
                job_id=claimed.job_id,
                attempt_id=claimed.attempt_id,
                fencing_token=claimed.fencing_token,
                target_status=st,
                now_utc=t_end,
            )

        final_job = s.get(VideoJob, claimed.job_id)
        assert final_job.status == JobState.AWAITING_APPROVAL.value
    engine.dispose()


# =============================================================================
# 3, 4 e 5. PERDA DE HEARTBEAT, FENCING DURANTE RENDER E INTERRUPÇÃO SEGURA + WATCHDOG
# =============================================================================
def test_03_fencing_conflict_during_render_aborts_safely_with_watchdog(tmp_path):
    """
    Comprova que se o job perder o lease / sofrer fencing durante render_video():
    - O heartbeat recebe HTTP 409;
    - O WindowsJobObject (Watchdog) tem terminate() e close() acionados;
    - O abort_event interrompe o render_video() imediatamente;
    - O worker NÃO reporta RENDERED, QC_PENDING, QC_APPROVED, AWAITING_APPROVAL nem FAILED.
    """
    engine, _ = _build_homolog_engine(tmp_path, "fencing_render.db")
    with Session(engine) as s:
        tenant, channels = _seed_tenant_and_four_channels(s)
        en_ch = channels["en-US"]
        raw_tok = "tok-fencing-01"
        register_worker_node(s, worker_id="worker-fence-1", tenant_id=tenant.id, channel_id=en_ch.id, raw_token=raw_tok)
        job = VideoJob(channel_id=en_ch.id, topic="Fencing Mid-Render", status="QUEUED", video_type="LONG")
        s.add(job)
        s.commit()
        job_id = job.id

    client = _make_api_client(engine)
    try:
        headers = {"X-Worker-ID": "worker-fence-1", "Authorization": f"Bearer {raw_tok}"}
        claimed = client.post("/worker/next-job/en-US", headers=headers).json()
        adapter = _TestClientRequestsAdapter(client)

        mock_watchdog_job_obj = MagicMock()
        mock_watchdog_job_obj.terminate.return_value = True
        mock_watchdog_job_obj.last_termination_evidence = {
            "final_status": "PROCESS_TREE_TERMINATED",
            "termination_requested": True,
            "termination_accepted": True,
        }
        lost_callbacks: List[str] = []
        render_aborted_early = threading.Event()

        def render_with_midflight_fencing(job_ctx):
            # Aguarda 1 heartbeat válido e então força expiração + recuperação no banco (incrementando fencing_token)
            time.sleep(0.20)
            with Session(engine) as s2:
                db_j = s2.get(VideoJob, job_id)
                db_j.lease_expires_at = utc_now() - timedelta(seconds=60)
                s2.add(db_j)
                s2.commit()
                rec = recover_abandoned_jobs(s2, now_utc=utc_now())
                assert rec["recovered_to_queued"] == 1

            # Aguarda o sinal de aborto disparado pelo heartbeat (HTTP 409)
            if job_ctx["_abort_event"].wait(timeout=3.0):
                render_aborted_early.set()
                return False
            return True

        result = desktop_node.execute_claimed_job(
            claimed,
            cloud_hub_url="http://testserver",
            worker_headers=headers,
            heartbeat_interval_seconds=0.10,
            render_fn=render_with_midflight_fencing,
            http_post=adapter.post,
            watchdog_job_object=mock_watchdog_job_obj,
            on_ownership_lost=lambda reason: lost_callbacks.append(reason),
        )

        assert render_aborted_early.is_set(), "render_video deveria ter sido interrompido após perda de fencing"
        assert result["outcome"] == "OWNERSHIP_LOST"
        assert result["ownership_lost"] is True
        assert result["watchdog_terminated"] is True
        assert mock_watchdog_job_obj.terminate.called
        assert mock_watchdog_job_obj.close.called
        assert len(lost_callbacks) == 1
        assert "409" in lost_callbacks[0]
        # Não reportou nenhum estado após PROCESSING
        assert result["reported_states"] == ["PROCESSING"]

        # Job no banco permanece QUEUED (recuperado), sem sobrescrita pelo worker antigo
        with Session(engine) as s:
            db_j = s.get(VideoJob, job_id)
            assert db_j.status == JobState.QUEUED.value
            assert db_j.fencing_token == 2
    finally:
        cloud_hub_main.app.dependency_overrides.clear()
        engine.dispose()


def test_04_heartbeat_network_loss_triggers_safe_abort():
    """
    Comprova que falhas consecutivas de heartbeat (perda de conectividade)
    acionam ownership_lost_event e interrompem a execução local com segurança.
    """
    mock_watchdog = MagicMock()
    mock_watchdog.terminate.return_value = True
    mock_watchdog.last_termination_evidence = {
        "final_status": "PROCESS_TREE_TERMINATED",
        "termination_requested": True,
        "termination_accepted": True,
    }
    reasons: List[str] = []

    def failing_post(*args, **kwargs):
        raise ConnectionError("Cloud Hub unreachable")

    hb = JobHeartbeatManager(
        cloud_hub_url="http://testserver",
        job_id=str(uuid4()),
        attempt_id=str(uuid4()),
        fencing_token=1,
        interval_seconds=0.05,
        max_consecutive_failures=2,
        http_post=failing_post,
        watchdog_job_object=mock_watchdog,
        on_ownership_lost=lambda r: reasons.append(r),
    )
    hb.start()
    try:
        assert hb.ownership_lost_event.wait(timeout=2.0)
        assert hb.ownership_lost is True
        assert hb.watchdog_terminated is True
        assert mock_watchdog.terminate.called
        assert len(reasons) == 1
    finally:
        hb.stop()


# =============================================================================
# 6 e 7. ALLOW_CONTROLLED_UPLOAD_QUEUE=true SEM UPLOAD + BLOQUEIO DE PUBLICAÇÃO
# =============================================================================
def test_05_allow_controlled_upload_queue_true_never_uploads_and_stays_awaiting_approval(tmp_path, monkeypatch):
    """
    Define ALLOW_CONTROLLED_UPLOAD_QUEUE=true, executa o fluxo de render do desktop_node,
    e comprova que:
    - publish_video_to_youtube NÃO é chamado;
    - upload_queue permanece vazia (nenhum upload iniciado);
    - upload_worker_loop() está desabilitada;
    - O job permanece em AWAITING_APPROVAL.
    """
    monkeypatch.setenv("ALLOW_CONTROLLED_UPLOAD_QUEUE", "true")

    engine, _ = _build_homolog_engine(tmp_path, "no_upload.db")
    with Session(engine) as s:
        tenant, channels = _seed_tenant_and_four_channels(s)
        en_ch = channels["en-US"]
        raw_tok = "tok-no-upload"
        register_worker_node(s, worker_id="worker-no-up", tenant_id=tenant.id, channel_id=en_ch.id, raw_token=raw_tok)
        job = VideoJob(channel_id=en_ch.id, topic="Controlled Publish Test", status="QUEUED", video_type="LONG")
        s.add(job)
        s.commit()
        job_id = job.id

    client = _make_api_client(engine)
    mock_publish = MagicMock()
    try:
        headers = {"X-Worker-ID": "worker-no-up", "Authorization": f"Bearer {raw_tok}"}
        claimed = client.post("/worker/next-job/en-US", headers=headers).json()
        adapter = _TestClientRequestsAdapter(client)

        import sys
        import types
        fake_uploader_mod = types.ModuleType("agents.publisher.playwright_uploader")
        fake_uploader_mod.publish_video_to_youtube = mock_publish

        with patch.dict(sys.modules, {"agents.publisher.playwright_uploader": fake_uploader_mod}):
            # Executa fluxo de renderização completo no desktop_node
            result = desktop_node.execute_claimed_job(
                claimed,
                cloud_hub_url="http://testserver",
                worker_headers=headers,
                heartbeat_interval_seconds=0.2,
                render_fn=lambda _j: True,
                http_post=adapter.post,
            )
            # Mesmo chamando upload_worker_loop() diretamente, ela retorna imediatamente sem publicar
            desktop_node.upload_worker_loop()

        assert result["outcome"] == "AWAITING_APPROVAL"
        assert desktop_node.UPLOAD_QUEUE_DISABLED_UNTIL_PROMPT_4 is True
        assert desktop_node.upload_queue.empty()
        mock_publish.assert_not_called()

        # Tentar reportar PUBLISHED sem aprovação humana também é bloqueado pela State Machine (409)
        pub_attempt = client.post(
            f"/worker/report-status/{job_id}",
            json={
                "job_id": str(job_id),
                "attempt_id": claimed["attempt_id"],
                "fencing_token": claimed["fencing_token"],
                "status": "PUBLISHED",
                "published_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            },
            headers=headers,
        )
        assert pub_attempt.status_code == 409

        with Session(engine) as s:
            db_j = s.get(VideoJob, job_id)
            assert db_j.status == JobState.AWAITING_APPROVAL.value
            assert db_j.published_url is None
    finally:
        cloud_hub_main.app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 8 e 9. ISOLAMENTO DE market_region COM QUATRO CANAIS (en-US, fr-FR, es-ES, de-DE)
# =============================================================================
def test_06_market_region_isolation_across_four_channels(tmp_path, monkeypatch):
    """
    Cria quatro canais independentes (en-US, fr-FR, es-ES, de-DE) e comprova:
    1. Cada worker vinculado a um canal/região só recebe jobs da sua região.
    2. Worker EN tentando requisitar FR, ES, DE ou ALL é rejeitado com HTTP 403.
    3. Worker multi-canal do tenant requisitando /worker/next-job/en-US só recebe job en-US.
    4. Worker multi-canal requisitando /worker/next-job/ALL sem MULTI_REGION_WORKER_IDS recebe HTTP 403;
       com autorização explícita no servidor, pode operar multi-região.
    """
    monkeypatch.delenv("MULTI_REGION_WORKER_IDS", raising=False)
    engine, _ = _build_homolog_engine(tmp_path, "regions_4ch.db")

    with Session(engine) as s:
        tenant, channels = _seed_tenant_and_four_channels(s)
        jobs_by_lang: Dict[str, UUID] = {}
        for lang, ch in channels.items():
            j = VideoJob(channel_id=ch.id, topic=f"Topic {lang}", status="QUEUED", video_type="LONG", target_language=lang)
            s.add(j)
            s.flush()
            jobs_by_lang[lang] = j.id

        # 4 workers vinculados cada um ao seu canal/região
        register_worker_node(s, worker_id="w-en", tenant_id=tenant.id, channel_id=channels["en-US"].id, raw_token="t-en")
        register_worker_node(s, worker_id="w-fr", tenant_id=tenant.id, channel_id=channels["fr-FR"].id, raw_token="t-fr")
        register_worker_node(s, worker_id="w-es", tenant_id=tenant.id, channel_id=channels["es-ES"].id, raw_token="t-es")
        register_worker_node(s, worker_id="w-de", tenant_id=tenant.id, channel_id=channels["de-DE"].id, raw_token="t-de")
        # 1 worker sem channel_id (tenant-wide, mas sem multi-região explícito ainda)
        register_worker_node(s, worker_id="w-multi", tenant_id=tenant.id, channel_id=None, raw_token="t-multi")
        s.commit()
        channel_ids = {lang: ch.id for lang, ch in channels.items()}

    client = _make_api_client(engine)
    try:
        # Normalização de aliases
        assert normalize_market_region("en-US") == "EN"
        assert normalize_market_region("US") == "EN"
        assert normalize_market_region("fr-FR") == "FR"
        assert normalize_market_region("es-ES") == "ES"
        assert normalize_market_region("de-DE") == "DE"

        # Worker EN não pode requisitar FR, ES, DE nem ALL
        h_en = {"X-Worker-ID": "w-en", "Authorization": "Bearer t-en"}
        for forbidden_region in ("fr-FR", "FR", "es-ES", "ES", "de-DE", "DE", "ALL", "MULTI"):
            r = client.post(f"/worker/next-job/{forbidden_region}", headers=h_en)
            assert r.status_code == 403, f"Esperado 403 para w-en em {forbidden_region}, veio {r.status_code}"

        # Worker multi-canal sem MULTI_REGION_WORKER_IDS não pode pedir ALL
        h_multi = {"X-Worker-ID": "w-multi", "Authorization": "Bearer t-multi"}
        r_all_denied = client.post("/worker/next-job/ALL", headers=h_multi)
        assert r_all_denied.status_code == 403

        # Cada worker regional recebe exclusivamente o job do seu canal
        for wid, tok, route_region, expected_lang in [
            ("w-en", "t-en", "US", "en-US"),
            ("w-fr", "t-fr", "fr-FR", "fr-FR"),
            ("w-es", "t-es", "ES", "es-ES"),
            ("w-de", "t-de", "de-DE", "de-DE"),
        ]:
            res = client.post(
                f"/worker/next-job/{route_region}",
                headers={"X-Worker-ID": wid, "Authorization": f"Bearer {tok}"},
            )
            assert res.status_code == 200
            data = res.json()
            assert data["job_id"] == str(jobs_by_lang[expected_lang])
            assert data["channel_id"] == str(channel_ids[expected_lang])

        # Agora cria 1 job FR e 1 job DE e testa w-multi requisitando apenas DE
        with Session(engine) as s:
            j_fr2 = VideoJob(channel_id=channel_ids["fr-FR"], topic="FR2", status="QUEUED", video_type="LONG")
            j_de2 = VideoJob(channel_id=channel_ids["de-DE"], topic="DE2", status="QUEUED", video_type="LONG")
            s.add(j_fr2)
            s.add(j_de2)
            s.commit()
            de2_id = j_de2.id
            fr2_id = j_fr2.id

        r_de = client.post("/worker/next-job/de-DE", headers=h_multi)
        assert r_de.status_code == 200
        assert r_de.json()["job_id"] == str(de2_id)

        # Com autorização explícita MULTI_REGION_WORKER_IDS no servidor, w-multi pode usar ALL
        monkeypatch.setenv("MULTI_REGION_WORKER_IDS", "w-multi")
        r_all_ok = client.post("/worker/next-job/ALL", headers=h_multi)
        assert r_all_ok.status_code == 200
        assert r_all_ok.json()["job_id"] == str(fr2_id)
    finally:
        cloud_hub_main.app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 10. COMPROVAÇÃO REAL DE BEGIN IMMEDIATE NO SQLITE
# =============================================================================
def test_07_sqlite_begin_immediate_actually_executed_before_candidate_select(tmp_path):
    """
    Observa as instruções SQL reais enviadas ao driver SQLite via event listener
    `before_cursor_execute` e comprova que:
    1. `BEGIN IMMEDIATE` é efetivamente executado ANTES do SELECT de candidatos em claim_next_job_atomic;
    2. Enquanto a transação BEGIN IMMEDIATE está aberta, uma segunda conexão SQLite
       com busy_timeout=0 recebe `database is locked` ao tentar adquirir BEGIN IMMEDIATE
       (provando aquisição real do lock RESERVED).
    """
    engine, db_path = _build_homolog_engine(tmp_path, "begin_imm.db")
    with Session(engine) as s:
        tenant, channels = _seed_tenant_and_four_channels(s)
        en_ch = channels["en-US"]
        worker = register_worker_node(s, worker_id="w-imm", tenant_id=tenant.id, channel_id=en_ch.id, raw_token="tok-imm")
        job = VideoJob(channel_id=en_ch.id, topic="SQLite Lock Test", status="QUEUED", video_type="LONG")
        s.add(job)
        s.commit()

    executed_sql: List[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _capture_sql(conn, cursor, statement, parameters, context, executemany):
        executed_sql.append(statement.strip())

    try:
        with Session(engine) as s:
            w_imm = s.exec(select(WorkerNode).where(WorkerNode.worker_id == "w-imm")).first()
            claimed = claim_next_job_atomic(s, worker=w_imm, requested_market_region="en-US")
            assert claimed is not None

        begin_indices = [i for i, stmt in enumerate(executed_sql) if stmt.upper() == "BEGIN IMMEDIATE"]
        select_job_indices = [
            i for i, stmt in enumerate(executed_sql)
            if "FROM video_jobs" in stmt and stmt.upper().startswith("SELECT")
        ]
        assert len(begin_indices) >= 1, f"BEGIN IMMEDIATE não foi executado! SQLs: {executed_sql[:10]}"
        assert len(select_job_indices) >= 1
        assert begin_indices[0] < select_job_indices[0], (
            f"BEGIN IMMEDIATE (idx={begin_indices[0]}) deve ocorrer ANTES do SELECT de candidatos (idx={select_job_indices[0]})"
        )

        # Prova física do lock RESERVED: segunda conexão não consegue BEGIN IMMEDIATE simultâneo
        with Session(engine) as s1:
            from cloud_hub.core.job_lifecycle import _begin_atomic_write_transaction
            _begin_atomic_write_transaction(s1)
            raw_conn2 = sqlite3.connect(str(db_path), timeout=0.0, isolation_level=None)
            try:
                raw_conn2.execute("PRAGMA busy_timeout=0;")
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    raw_conn2.execute("BEGIN IMMEDIATE")
            finally:
                raw_conn2.close()
                s1.rollback()
    finally:
        event.remove(engine, "before_cursor_execute", _capture_sql)
        engine.dispose()


# =============================================================================
# 11. LEASE EXPIRANDO ENTRE A LEITURA INICIAL E O UPDATE DE TRANSIÇÃO
# =============================================================================
def test_08_lease_expiring_between_initial_read_and_update_is_rejected_in_sql(tmp_path):
    """
    Testa especificamente a validação temporal dentro do próprio UPDATE SQL em
    transition_job_state_fenced():
    - Na leitura inicial (session.get), o lease ainda está válido (expira em +0.25s);
    - Antes da execução do UPDATE video_jobs, o tempo avança (sleep de 0.35s) de modo
      que o lease expira entre a leitura inicial e o UPDATE;
    - A cláusula `AND lease_expires_at > :lease_check_now` do UPDATE rejeita a operação
      com FencingTokenConflictError e executa rollback limpo.
    """
    engine, _ = _build_homolog_engine(tmp_path, "lease_race.db")
    with Session(engine) as s:
        tenant, channels = _seed_tenant_and_four_channels(s)
        en_ch = channels["en-US"]
        worker = register_worker_node(s, worker_id="w-race", tenant_id=tenant.id, channel_id=en_ch.id, raw_token="tok-race")
        job = VideoJob(channel_id=en_ch.id, topic="Lease Race Test", status="QUEUED", video_type="LONG")
        s.add(job)
        s.commit()

        claimed = claim_next_job_atomic(s, worker=worker, requested_market_region="en-US", lease_seconds=60)
        assert claimed is not None

        # Define lease para expirar em 0.25s no futuro
        db_job = s.get(VideoJob, claimed.job_id)
        db_job.lease_expires_at = utc_now() + timedelta(milliseconds=250)
        s.add(db_job)
        s.commit()

    # Injeta atraso entre validate_state_transition (após leitura inicial) e o UPDATE SQL
    from cloud_hub.core import job_lifecycle as jl_mod
    original_validate = jl_mod.validate_state_transition

    def delayed_validate(*args, **kwargs):
        res = original_validate(*args, **kwargs)
        # Dorme 0.40s para garantir que o lease expirou ANTES do UPDATE SQL
        time.sleep(0.40)
        return res

    with patch.object(jl_mod, "validate_state_transition", side_effect=delayed_validate):
        with Session(engine) as s:
            w_race = s.exec(select(WorkerNode).where(WorkerNode.worker_id == "w-race")).first()
            with pytest.raises(FencingTokenConflictError):
                transition_job_state_fenced(
                    s,
                    worker=w_race,
                    job_id=claimed.job_id,
                    attempt_id=claimed.attempt_id,
                    fencing_token=claimed.fencing_token,
                    target_status="PROCESSING",
                )

    # Confirma que o estado no banco NÃO foi alterado (rollback limpo)
    with Session(engine) as s:
        db_job = s.get(VideoJob, claimed.job_id)
        assert db_job.status == JobState.CLAIMED.value
    engine.dispose()
