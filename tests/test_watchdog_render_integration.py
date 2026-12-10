"""
Testes obrigatórios de integração real: Watchdog (Windows Job Object + Identidade Canônica)
e Cancelamento Real do Renderizador (desktop_node.py).

Executa contra processos reais do Windows, Windows Job Object real no kernel (sem MagicMock),
SQLite real em disco e API FastAPI real.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Dict, List
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlmodel import SQLModel, Session, create_engine, select

import cloud_hub.main as cloud_hub_main
import desktop_node
from cloud_hub.core.job_lifecycle import (
    JobState,
    recover_abandoned_jobs,
    register_worker_node,
    utc_now,
)
from cloud_hub.models import Channel, Tenant, VideoJob
from desktop_worker.render_job_guard import RenderAttemptJobGuard
from desktop_worker.watchdog.identity import CanonicalExecutionIdentity, IdentityStatus
from migrate_db import migrate

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Testes de Windows Job Object exigem Windows")


def _build_engine(tmp_path: Path, name: str):
    db_path = tmp_path / name
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    SQLModel.metadata.create_all(engine)
    migrate(engine)
    return engine


def _seed_en_job(session: Session, worker_id: str, raw_token: str, topic: str = "Watchdog Render Test"):
    tenant = Tenant(
        id=uuid4(),
        name="Homolog Watchdog Tenant",
        email=f"wd-{uuid4().hex[:8]}@factory.local",
        password_hash="unused",
    )
    session.add(tenant)
    ch = Channel(
        id=uuid4(),
        tenant_id=tenant.id,
        name="EN Channel",
        identifier=f"en-US-{uuid4().hex[:6]}",
        niche="Tech",
        language="en-US",
        market_region="US",
        active=True,
    )
    session.add(ch)
    session.flush()
    register_worker_node(session, worker_id=worker_id, tenant_id=tenant.id, channel_id=ch.id, raw_token=raw_token)
    job = VideoJob(channel_id=ch.id, topic=topic, status="QUEUED", video_type="LONG", target_language="en-US")
    session.add(job)
    session.commit()
    return tenant.id, ch.id, job.id


def _make_client(engine):
    def _override_session():
        with Session(engine) as s:
            yield s

    cloud_hub_main.app.dependency_overrides[cloud_hub_main.get_session] = _override_session
    return TestClient(cloud_hub_main.app)


class _ClientPostAdapter:
    def __init__(self, client: TestClient):
        self.client = client
        self.recorded_posts: List[tuple[str, dict]] = []
        self._lock = threading.Lock()

    def post(self, url: str, *, json=None, headers=None, timeout=None):
        path = url.split("://", 1)[-1]
        if "/" in path:
            path = "/" + path.split("/", 1)[1]
        with self._lock:
            self.recorded_posts.append((path, dict(json or {})))
        return self.client.post(path, json=json, headers=headers)


def _is_pid_alive(pid: int) -> bool:
    """Verifica no kernel Windows se um PID ainda está ativo."""
    import ctypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        code = ctypes.c_ulong(0)
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


# =============================================================================
# 1. RENDERIZAÇÃO LONGA COM HEARTBEAT E WINDOWS JOB OBJECT REAL
# =============================================================================
def test_01_long_render_with_real_windows_job_object_and_heartbeat(tmp_path):
    engine = _build_engine(tmp_path, "wd_01.db")
    with Session(engine) as s:
        _, _, job_id = _seed_en_job(s, "w-wd-01", "tok-wd-01")

    client = _make_client(engine)
    try:
        headers = {"X-Worker-ID": "w-wd-01", "Authorization": "Bearer tok-wd-01"}
        claimed = client.post("/worker/next-job/en-US", headers=headers).json()
        adapter = _ClientPostAdapter(client)
        observed_guard_pids: List[int] = []

        def real_subprocess_render(job_ctx):
            # Verifica que execute_claimed_job criou um RenderAttemptJobGuard real (Windows Job Object)
            guard = job_ctx.get("_job_guard")
            assert isinstance(guard, RenderAttemptJobGuard)
            assert guard.job_handle is not None

            # Executa subprocesso real monitorado por ~0.6s enquanto heartbeats rodam a cada 0.12s
            res = desktop_node.run_monitored_subprocess(
                [sys.executable, "-c", "import os, time; print('ID=' + os.environ.get('DCF_ATTEMPT_ID', '')); time.sleep(0.6)"],
                job_data=job_ctx,
                stage="ffmpeg_execution",
            )
            assert res.returncode == 0
            assert claimed["attempt_id"] in res.stdout
            observed_guard_pids.extend(guard.tracked_identities.keys())
            return True

        result = desktop_node.execute_claimed_job(
            claimed,
            cloud_hub_url="http://testserver",
            worker_headers=headers,
            heartbeat_interval_seconds=0.12,
            render_fn=real_subprocess_render,
            http_post=adapter.post,
        )

        assert result["outcome"] == "AWAITING_APPROVAL"
        assert result["heartbeat_count"] >= 3
        assert len(observed_guard_pids) == 1
        assert not _is_pid_alive(observed_guard_pids[0])
    finally:
        cloud_hub_main.app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 2, 4, 7 e 9. FENCING DURANTE RENDER COM FFMPEG ATIVO -> TERMINAÇÃO REAL + SEM REPORT-STATUS
# =============================================================================
def test_02_fencing_during_active_ffmpeg_kills_real_process_and_blocks_reports(tmp_path):
    engine = _build_engine(tmp_path, "wd_02.db")
    with Session(engine) as s:
        _, _, job_id = _seed_en_job(s, "w-wd-02", "tok-wd-02")

    client = _make_client(engine)
    marker_file = tmp_path / "should_never_be_written.txt"
    try:
        headers = {"X-Worker-ID": "w-wd-02", "Authorization": "Bearer tok-wd-02"}
        claimed = client.post("/worker/next-job/en-US", headers=headers).json()
        adapter = _ClientPostAdapter(client)
        spawned_pids: List[int] = []

        def trigger_fencing_after_delay():
            time.sleep(0.30)
            with Session(engine) as s2:
                db_j = s2.get(VideoJob, job_id)
                db_j.lease_expires_at = utc_now() - timedelta(seconds=60)
                s2.add(db_j)
                s2.commit()
                rec = recover_abandoned_jobs(s2, now_utc=utc_now())
                assert rec["recovered_to_queued"] == 1

        def active_ffmpeg_render(job_ctx):
            guard = job_ctx["_job_guard"]
            threading.Thread(target=trigger_fencing_after_delay, daemon=True).start()
            # Subprocesso real simulando FFmpeg ativo por 15s (escreveria marker_file se não fosse morto)
            script = (
                f"import time; time.sleep(15); "
                f"open(r'{marker_file}', 'w').write('LEAKED')"
            )
            try:
                desktop_node.run_monitored_subprocess(
                    [sys.executable, "-c", script],
                    job_data=job_ctx,
                    stage="ffmpeg_execution",
                )
            except desktop_node.RenderCancelledError:
                spawned_pids.extend(guard.tracked_identities.keys())
                return "ABORTED_OWNERSHIP_LOST"
            return True

        t0 = time.monotonic()
        result = desktop_node.execute_claimed_job(
            claimed,
            cloud_hub_url="http://testserver",
            worker_headers=headers,
            heartbeat_interval_seconds=0.10,
            render_fn=active_ffmpeg_render,
            http_post=adapter.post,
        )
        elapsed = time.monotonic() - t0

        assert elapsed < 5.0, f"Subprocesso deveria ter sido encerrado rapidamente, levou {elapsed:.2f}s"
        assert result["outcome"] == "OWNERSHIP_LOST"
        assert result["ownership_lost"] is True
        assert result["watchdog_terminated"] is True
        assert len(spawned_pids) == 1
        assert not _is_pid_alive(spawned_pids[0]), "Processo filho ainda está vivo após fencing!"
        assert not marker_file.exists(), "Tentativa antiga continuou executando e escreveu arquivo!"

        # Nenhum report-status após PROCESSING
        report_statuses = [
            body.get("status")
            for path, body in adapter.recorded_posts
            if "/worker/report-status/" in path
        ]
        assert report_statuses == ["PROCESSING"]
    finally:
        cloud_hub_main.app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 3. PERDA DE CONEXÃO DURANTE RENDER -> TERMINAÇÃO REAL VIA WINDOWS JOB OBJECT
# =============================================================================
def test_03_connection_loss_during_render_terminates_real_subprocess(tmp_path):
    engine = _build_engine(tmp_path, "wd_03.db")
    with Session(engine) as s:
        _, _, job_id = _seed_en_job(s, "w-wd-03", "tok-wd-03")

    client = _make_client(engine)
    try:
        headers = {"X-Worker-ID": "w-wd-03", "Authorization": "Bearer tok-wd-03"}
        claimed = client.post("/worker/next-job/en-US", headers=headers).json()
        adapter = _ClientPostAdapter(client)

        def flaky_post(url: str, *, json=None, headers=None, timeout=None):
            if "/worker/heartbeat/" in url:
                raise ConnectionError("Simulated network outage")
            return adapter.post(url, json=json, headers=headers, timeout=timeout)

        spawned_pids: List[int] = []

        def render_during_outage(job_ctx):
            guard = job_ctx["_job_guard"]
            try:
                desktop_node.run_monitored_subprocess(
                    [sys.executable, "-c", "import time; time.sleep(15)"],
                    job_data=job_ctx,
                    stage="ffmpeg_execution",
                )
            except desktop_node.RenderCancelledError:
                spawned_pids.extend(guard.tracked_identities.keys())
                return "ABORTED_OWNERSHIP_LOST"
            return True

        result = desktop_node.execute_claimed_job(
            claimed,
            cloud_hub_url="http://testserver",
            worker_headers=headers,
            heartbeat_interval_seconds=0.08,
            render_fn=render_during_outage,
            http_post=flaky_post,
        )

        assert result["outcome"] == "OWNERSHIP_LOST"
        assert result["watchdog_terminated"] is True
        assert len(spawned_pids) == 1
        assert not _is_pid_alive(spawned_pids[0])
    finally:
        cloud_hub_main.app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 5. ENCERRAMENTO DE TODOS OS PROCESSOS DESCENDENTES (ÁRVORE PAI + NETO)
# =============================================================================
def test_04_windows_job_object_terminates_entire_descendant_process_tree(tmp_path):
    """
    Cria um processo pai que gera um processo neto real (ambos em sleep 30s).
    Comprova que ambos entram no Windows Job Object real e que terminate() encerra
    TODA a árvore (pai e neto), deixando list_active_pids() == [].
    """
    grandchild_pid_file = tmp_path / "grandchild.pid"
    parent_script = (
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        f"open(r'{grandchild_pid_file}', 'w').write(str(p.pid))\n"
        "time.sleep(30)\n"
    )

    guard = RenderAttemptJobGuard(
        job_id=str(uuid4()),
        attempt_id=str(uuid4()),
        fencing_token=1,
        worker_id="w-tree",
    )
    try:
        proc = subprocess.Popen([sys.executable, "-c", parent_script])
        guard.assign_subprocess(proc)

        # Aguarda o neto nascer e registrar seu PID
        deadline = time.monotonic() + 5.0
        while not grandchild_pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert grandchild_pid_file.exists(), "Processo neto não foi iniciado"
        grandchild_pid = int(grandchild_pid_file.read_text().strip())

        active_before = guard.list_active_pids()
        assert proc.pid in active_before
        assert grandchild_pid in active_before

        # Encerra toda a árvore atomicamente via TerminateJobObject
        assert guard.terminate(exit_code=1, expected_attempt_id=guard.attempt_id, expected_fencing_token=1)
        assert guard.list_active_pids() == []
        assert not _is_pid_alive(proc.pid)
        assert not _is_pid_alive(grandchild_pid)
    finally:
        guard.close()


# =============================================================================
# 6. AUSÊNCIA DE ARTEFATO FINAL VÁLIDO APÓS CANCELAMENTO NO render_video() REAL
# =============================================================================
def test_05_real_render_video_cancellation_leaves_no_valid_final_artifact(tmp_path):
    """
    Executa o desktop_node.render_video() REAL com dependências externas controladas:
    - Sinaliza _abort_event durante a geração de legendas / antes da montagem final;
    - Comprova que render_video() retorna 'ABORTED_OWNERSHIP_LOST' e não deixa
      nenhum artefato final .mp4 válido em videos_finais/.
    """
    abort_ev = threading.Event()
    job_id = str(uuid4())
    fake_output_dir = tmp_path / "output"
    fake_output_dir.mkdir(parents=True, exist_ok=True)
    audio_file = fake_output_dir / f"audio_{job_id}.mp3"

    def fake_voice(text, output_path, **kwargs):
        Path(output_path).write_bytes(b"fake-mp3")

    def fake_subs(audio_path, jid):
        # Simula perda de lease durante geração de legendas
        abort_ev.set()
        srt = fake_output_dir / f"subs_{jid}.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
        return str(srt)

    job_data = {
        "job_id": job_id,
        "attempt_id": str(uuid4()),
        "fencing_token": 1,
        "topic": "Cancelled Video",
        "language": "en-US",
        "script_data": {"title": "Cancelled Video", "script_full": "Hello world", "scenes": []},
        "_abort_event": abort_ev,
    }

    with patch.object(desktop_node, "OUTPUT_DIR", str(fake_output_dir)), \
         patch.object(desktop_node, "generate_voice_master", side_effect=fake_voice), \
         patch.object(desktop_node, "generate_subtitles_locally", side_effect=fake_subs):
        outcome = desktop_node.render_video(job_data)

    assert outcome == "ABORTED_OWNERSHIP_LOST"
    assert not list(tmp_path.rglob(f"*{job_id}*.mp4")), "Não deve existir artefato final .mp4 após cancelamento"


# =============================================================================
# 8. SEGUNDA TENTATIVA APÓS RECUPERAÇÃO CONCLUI SEM INTERFERÊNCIA DA ANTIGA
# =============================================================================
def test_06_second_attempt_after_recovery_completes_cleanly(tmp_path):
    engine = _build_engine(tmp_path, "wd_06.db")
    with Session(engine) as s:
        tenant_id, ch_id, job_id = _seed_en_job(s, "w-old", "tok-old")
        register_worker_node(s, worker_id="w-new", tenant_id=tenant_id, channel_id=ch_id, raw_token="tok-new")

    client = _make_client(engine)
    try:
        h_old = {"X-Worker-ID": "w-old", "Authorization": "Bearer tok-old"}
        h_new = {"X-Worker-ID": "w-new", "Authorization": "Bearer tok-new"}
        adapter = _ClientPostAdapter(client)

        claimed1 = client.post("/worker/next-job/en-US", headers=h_old).json()
        assert claimed1["fencing_token"] == 1

        # Expira e recupera durante tentativa 1
        def expire_once():
            time.sleep(0.20)
            with Session(engine) as s2:
                j = s2.get(VideoJob, job_id)
                j.lease_expires_at = utc_now() - timedelta(seconds=60)
                s2.add(j)
                s2.commit()
                recover_abandoned_jobs(s2, now_utc=utc_now())

        def old_render(job_ctx):
            threading.Thread(target=expire_once, daemon=True).start()
            try:
                desktop_node.run_monitored_subprocess(
                    [sys.executable, "-c", "import time; time.sleep(15)"],
                    job_data=job_ctx,
                    stage="ffmpeg_execution",
                )
            except desktop_node.RenderCancelledError:
                return "ABORTED_OWNERSHIP_LOST"
            return True

        res1 = desktop_node.execute_claimed_job(
            claimed1,
            cloud_hub_url="http://testserver",
            worker_headers=h_old,
            heartbeat_interval_seconds=0.08,
            render_fn=old_render,
            http_post=adapter.post,
        )
        assert res1["outcome"] == "OWNERSHIP_LOST"

        # Worker 2 reivindica tentativa 2 (fencing_token == 3 pois recovery incrementou para 2)
        claimed2 = client.post("/worker/next-job/en-US", headers=h_new).json()
        assert claimed2["job_id"] == str(job_id)
        assert claimed2["fencing_token"] > claimed1["fencing_token"]

        res2 = desktop_node.execute_claimed_job(
            claimed2,
            cloud_hub_url="http://testserver",
            worker_headers=h_new,
            heartbeat_interval_seconds=0.15,
            render_fn=lambda _ctx: True,
            http_post=adapter.post,
        )
        assert res2["outcome"] == "AWAITING_APPROVAL"

        # Tentativa antiga tentando alterar status após conclusão é rejeitada com 409
        late_res = client.post(
            f"/worker/report-status/{job_id}",
            json={
                "job_id": str(job_id),
                "attempt_id": claimed1["attempt_id"],
                "fencing_token": claimed1["fencing_token"],
                "status": "FAILED",
            },
            headers=h_old,
        )
        assert late_res.status_code in {403, 409}

        with Session(engine) as s:
            final_j = s.get(VideoJob, job_id)
            assert final_j.status == JobState.AWAITING_APPROVAL.value
    finally:
        cloud_hub_main.app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 10. IDENTIDADE INCORRETA NÃO PODE ENCERRAR PROCESSO EXTERNO
# =============================================================================
def test_07_wrong_identity_cannot_terminate_external_process():
    """
    Inicia um processo externo real (fora do Job Object) e comprova que:
    1. verify_child_identity() rejeita identidade divergente (NOT_IN_JOB);
    2. guard.terminate() com attempt_id ou fencing_token incorretos retorna False
       e NÃO encerra o processo externo nem o Job Object.
    """
    external_proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"])
    guard = RenderAttemptJobGuard(
        job_id=str(uuid4()),
        attempt_id="attempt-real-01",
        fencing_token=5,
        worker_id="w-iso",
    )
    try:
        wrong_identity = CanonicalExecutionIdentity(
            execution_id=str(uuid4()),
            attempt_id="attempt-WRONG-99",
            job_id=guard.job_id,
            tenant_id=guard.tenant_id,
            channel_id=guard.channel_id,
            worker_id="w-iso",
            fencing_token=99,
            pid=external_proc.pid,
            process_create_time=123456789,
            job_object_name="Local\\WRONG",
            browser_user_data_dir="",
        )
        ver = guard.verify_child_identity(wrong_identity)
        assert ver.status == IdentityStatus.NOT_IN_JOB
        assert not ver.is_safe_to_target

        # Tentativa de terminação com attempt_id ou fencing_token divergente é recusada
        assert guard.terminate(expected_attempt_id="attempt-WRONG-99", expected_fencing_token=5) is False
        assert guard.terminate(expected_attempt_id="attempt-real-01", expected_fencing_token=99) is False
        assert not guard.is_terminated
        assert _is_pid_alive(external_proc.pid), "Processo externo não deveria ter sido afetado!"
    finally:
        guard.close()
        external_proc.terminate()
        external_proc.wait(timeout=3.0)
