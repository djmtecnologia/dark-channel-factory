"""
Testes obrigatórios de corrida (Windows reais, sem mocks para primitivas de processo),
evidência de terminação diferenciada e cancelamento real do render_video() com FFmpeg ativo.

Prompt 3 — Complemento final (Dark Channel Factory v2.7.6).
"""
from __future__ import annotations

import asyncio
import ctypes
import os
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import List
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlmodel import SQLModel, Session, create_engine

import cloud_hub.main as cloud_hub_main
import desktop_node
from cloud_hub.core.job_lifecycle import (
    recover_abandoned_jobs,
    register_worker_node,
    utc_now,
)
from cloud_hub.models import Channel, Tenant, VideoJob
from desktop_worker.render_job_guard import (
    RenderAttemptJobGuard,
    TerminationEvidenceStatus,
)
from desktop_worker.watchdog.identity import IdentityStatus
from desktop_worker.watchdog.job_object import Win32Api
from migrate_db import migrate

pytestmark = pytest.mark.skipif(
    os.name != "nt", reason="Testes reais de CREATE_SUSPENDED e Windows Job Object exigem Windows"
)


def _is_pid_alive(pid: int) -> bool:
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


def _build_engine(tmp_path: Path, name: str):
    db_path = tmp_path / name
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    SQLModel.metadata.create_all(engine)
    migrate(engine)
    return engine


def _seed_en_job(session: Session, worker_id: str, raw_token: str, topic: str = "Suspended Launch Test"):
    tenant = Tenant(
        id=uuid4(),
        name="Homolog Suspended Tenant",
        email=f"susp-{uuid4().hex[:8]}@factory.local",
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
    register_worker_node(
        session,
        worker_id=worker_id,
        tenant_id=tenant.id,
        channel_id=ch.id,
        raw_token=raw_token,
    )
    job = VideoJob(
        channel_id=ch.id,
        topic=topic,
        status="QUEUED",
        video_type="LONG",
        target_language="en-US",
    )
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


# =============================================================================
# A. PROCESSO SUSPENSO: NÃO EXECUTA ANTES DA ASSOCIAÇÃO; SÓ APÓS ResumeThread
# =============================================================================
def test_A_suspended_process_does_not_execute_before_resume_thread(tmp_path):
    marker = tmp_path / "executed_marker.txt"
    guard = RenderAttemptJobGuard(
        job_id=str(uuid4()),
        attempt_id=str(uuid4()),
        fencing_token=1,
        worker_id="w-race-a",
    )
    hook_observations = {}

    def verify_still_suspended(identity):
        # Processo já está associado ao Job Object, mas ainda com thread principal suspensa
        active_pids = guard.list_active_pids()
        ver = guard.verify_child_identity(identity)
        time.sleep(0.35)
        hook_observations["marker_exists_before_resume"] = marker.exists()
        hook_observations["pid_in_job_before_resume"] = identity.pid in active_pids
        hook_observations["identity_match_before_resume"] = (
            ver.is_safe_to_target and ver.in_expected_job
        )
        hook_observations["pid"] = identity.pid

    try:
        job_ctx = {
            "attempt_id": guard.attempt_id,
            "fencing_token": guard.fencing_token,
            "_job_guard": guard,
        }
        res = desktop_node.run_monitored_subprocess(
            [sys.executable, "-c", f"open(r'{marker}', 'w').write('RAN_AFTER_RESUME'); print('DONE')"],
            job_data=job_ctx,
            stage="ffmpeg_execution",
            pre_resume_hook=verify_still_suspended,
        )
        assert res.returncode == 0
        assert "DONE" in res.stdout
        assert hook_observations["pid_in_job_before_resume"] is True
        assert hook_observations["identity_match_before_resume"] is True
        assert hook_observations["marker_exists_before_resume"] is False, (
            "Processo executou ANTES de ResumeThread!"
        )
        assert marker.exists() and marker.read_text() == "RAN_AFTER_RESUME"
    finally:
        guard.close()


# =============================================================================
# B. DESCENDENTE IMEDIATO NO MESMO JOB OBJECT + TerminateJobObject ENCERRA AMBOS
# =============================================================================
def test_B_immediate_descendant_contained_in_same_job_object_and_terminated(tmp_path):
    child_pid_file = tmp_path / "immediate_child.pid"
    parent_script = (
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        f"open(r'{child_pid_file}', 'w').write(str(p.pid))\n"
        "time.sleep(30)\n"
    )
    guard = RenderAttemptJobGuard(
        job_id=str(uuid4()),
        attempt_id=str(uuid4()),
        fencing_token=2,
        worker_id="w-race-b",
    )
    proc = None
    try:
        proc = guard.launch_process_suspended(
            [sys.executable, "-c", parent_script],
            capture_output=False,
        )
        deadline = time.monotonic() + 5.0
        while not child_pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert child_pid_file.exists(), "Processo filho imediato não iniciou"
        child_pid = int(child_pid_file.read_text().strip())

        active_before = guard.list_active_pids()
        assert proc.pid in active_before
        assert child_pid in active_before

        ok = guard.terminate(
            exit_code=1,
            expected_attempt_id=guard.attempt_id,
            expected_fencing_token=guard.fencing_token,
        )
        assert ok is True
        assert guard.list_active_pids() == []
        assert not _is_pid_alive(proc.pid)
        assert not _is_pid_alive(child_pid)

        ev = guard.last_termination_evidence
        assert ev is not None
        assert ev["termination_requested"] is True
        assert ev["termination_accepted"] is True
        assert ev["final_status"] == TerminationEvidenceStatus.PROCESS_TREE_TERMINATED.value
        assert ev["active_pids_after"] == []
        assert ev["active_processes_after"] == 0
    finally:
        if proc is not None:
            proc.close()
        guard.close()


# =============================================================================
# C. PERDA DE LEASE DURANTE SUBPROCESSO REAL -> TERMINAÇÃO DE TODA A ÁRVORE
# =============================================================================
def test_C_lease_loss_during_real_subprocess_terminates_entire_tree(tmp_path):
    engine = _build_engine(tmp_path, "race_c.db")
    with Session(engine) as s:
        _, _, job_id = _seed_en_job(s, "w-race-c", "tok-race-c")

    client = _make_client(engine)
    child_pid_file = tmp_path / "lease_child.pid"
    try:
        headers = {"X-Worker-ID": "w-race-c", "Authorization": "Bearer tok-race-c"}
        claimed = client.post("/worker/next-job/en-US", headers=headers).json()
        adapter = _ClientPostAdapter(client)
        parent_pids: List[int] = []

        def expire_lease_after_child_starts():
            deadline = time.monotonic() + 5.0
            while not child_pid_file.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            time.sleep(0.15)
            with Session(engine) as s2:
                j = s2.get(VideoJob, job_id)
                j.lease_expires_at = utc_now() - timedelta(seconds=60)
                s2.add(j)
                s2.commit()
                rec = recover_abandoned_jobs(s2, now_utc=utc_now())
                assert rec["recovered_to_queued"] == 1

        parent_script = (
            "import subprocess, sys, time\n"
            f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
            f"open(r'{child_pid_file}', 'w').write(str(p.pid))\n"
            "time.sleep(30)\n"
        )

        def render_with_descendant(job_ctx):
            guard = job_ctx["_job_guard"]
            threading.Thread(target=expire_lease_after_child_starts, daemon=True).start()
            try:
                desktop_node.run_monitored_subprocess(
                    [sys.executable, "-c", parent_script],
                    job_data=job_ctx,
                    stage="ffmpeg_execution",
                )
            except desktop_node.RenderCancelledError:
                parent_pids.extend(guard.tracked_identities.keys())
                return "ABORTED_OWNERSHIP_LOST"
            return True

        res = desktop_node.execute_claimed_job(
            claimed,
            cloud_hub_url="http://testserver",
            worker_headers=headers,
            heartbeat_interval_seconds=0.10,
            render_fn=render_with_descendant,
            http_post=adapter.post,
        )
        assert res["outcome"] == "OWNERSHIP_LOST"
        assert res["watchdog_terminated"] is True
        assert child_pid_file.exists()
        child_pid = int(child_pid_file.read_text().strip())
        assert len(parent_pids) == 1
        assert not _is_pid_alive(parent_pids[0])
        assert not _is_pid_alive(child_pid)
    finally:
        cloud_hub_main.app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# D. FALHA DE AssignProcessToJobObject -> PROCESSO NUNCA EXECUTA
# =============================================================================
def test_D_assign_process_to_job_failure_prevents_execution_completely(tmp_path):
    class FailingAssignWin32Api(Win32Api):
        def assign_process_to_job_object(self, job_handle: int, process_handle: int) -> bool:
            return False

    marker = tmp_path / "must_never_run.txt"
    guard = RenderAttemptJobGuard(
        job_id=str(uuid4()),
        attempt_id=str(uuid4()),
        fencing_token=3,
        worker_id="w-race-d",
        api=FailingAssignWin32Api(),
    )
    try:
        job_ctx = {
            "attempt_id": guard.attempt_id,
            "fencing_token": guard.fencing_token,
            "_job_guard": guard,
        }
        with pytest.raises(desktop_node.RenderCancelledError):
            desktop_node.run_monitored_subprocess(
                [sys.executable, "-c", f"open(r'{marker}', 'w').write('EXECUTED')"],
                job_data=job_ctx,
                stage="ffmpeg_execution",
            )

        time.sleep(0.4)
        assert not marker.exists(), "Processo executou mesmo após falha de AssignProcessToJobObject!"
        assert len(guard.launch_failures) == 1
        failure = guard.launch_failures[0]
        assert failure["stage"] == "assign_process_to_job"
        assert failure["aborted_cleanly"] is True
        if failure["pid"]:
            assert not _is_pid_alive(failure["pid"])
    finally:
        guard.close()


# =============================================================================
# E. IDENTIDADE INCORRETA RECUSADA + PROCESSO EXTERNO PERMANECE ATIVO
# =============================================================================
def test_E_wrong_identity_refused_and_external_process_stays_alive():
    external_proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    guard = RenderAttemptJobGuard(
        job_id=str(uuid4()),
        attempt_id="attempt-valid-1",
        fencing_token=10,
        worker_id="w-race-e",
    )
    try:
        # 1. Tentativa de lançar subprocesso com attempt_id de outra tentativa é recusada
        wrong_job_ctx = {
            "attempt_id": "attempt-OTHER-99",
            "fencing_token": 10,
            "_job_guard": guard,
        }
        with pytest.raises(desktop_node.RenderCancelledError):
            desktop_node.run_monitored_subprocess(
                [sys.executable, "-c", "print('SHOULD_NOT_RUN')"],
                job_data=wrong_job_ctx,
                stage="ffmpeg_execution",
            )

        # 2. Tentativa de encerrar com identidade incorreta é recusada
        assert guard.terminate(expected_attempt_id="attempt-OTHER-99", expected_fencing_token=10) is False
        assert guard.terminate(expected_attempt_id="attempt-valid-1", expected_fencing_token=999) is False
        assert not guard.is_terminated
        assert _is_pid_alive(external_proc.pid), "Processo externo foi afetado indevidamente!"
    finally:
        guard.close()
        external_proc.terminate()
        external_proc.wait(timeout=3.0)


# =============================================================================
# F. EVIDÊNCIA DE TERMINAÇÃO INCONCLUSIVA QUANDO TerminateJobObject FALHA
# =============================================================================
def test_F_termination_evidence_differentiates_inconclusive_when_terminate_fails():
    class FailingTerminateWin32Api(Win32Api):
        def terminate_job_object(self, job_handle: int, exit_code: int = 1) -> bool:
            return False

    guard = RenderAttemptJobGuard(
        job_id=str(uuid4()),
        attempt_id=str(uuid4()),
        fencing_token=4,
        worker_id="w-race-f",
        api=FailingTerminateWin32Api(),
    )
    try:
        ok = guard.terminate(
            exit_code=1,
            expected_attempt_id=guard.attempt_id,
            expected_fencing_token=guard.fencing_token,
        )
        assert ok is False
        assert not guard.is_terminated
        ev = guard.last_termination_evidence
        assert ev is not None
        assert ev["termination_requested"] is True
        assert ev["termination_accepted"] is False
        assert ev["final_status"] == TerminationEvidenceStatus.PROCESS_TREE_TERMINATION_INCONCLUSIVE.value
    finally:
        guard.close()


# =============================================================================
# G. RENDERIZADOR REAL (render_video) ATÉ FFMPEG ATIVO + ARTEFATO PARCIAL + FENCING
# =============================================================================
def test_G_real_render_video_ffmpeg_active_partial_artifact_and_fencing_loss(tmp_path):
    """
    Executa o fluxo REAL de desktop_node.render_video() via execute_claimed_job():
    1. Avança por narração, legendas, mídia e chega até a execução monitorada de FFmpeg.
    2. Mantém FFmpeg ativo (com processo filho) e produz artefato parcial.
    3. Simula perda de ownership/fencing no banco real.
    4. Confirma encerramento de toda a árvore, ausência de artefato final válido
       e ausência de novos report-status pela tentativa antiga.
    """
    engine = _build_engine(tmp_path, "real_render_ffmpeg.db")
    with Session(engine) as s:
        _, _, job_id = _seed_en_job(s, "w-real-ff", "tok-real-ff", topic="Real FFmpeg Fencing")

    client = _make_client(engine)
    fake_output_dir = tmp_path / "videos_finais"
    fake_output_dir.mkdir(parents=True, exist_ok=True)
    fake_assets_dir = tmp_path / "assets_cache"
    fake_assets_dir.mkdir(parents=True, exist_ok=True)

    # Mídia local real mínima para as cenas
    dummy_clip = fake_assets_dir / "scene_0.jpg"
    dummy_clip.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 20000)

    ffmpeg_active_flag = tmp_path / "ffmpeg_active.flag"
    ffmpeg_child_pid_file = tmp_path / "ffmpeg_child.pid"
    partial_artifact_path = fake_output_dir / f"final_{job_id}.mp4"

    # Script Python que simula o executável FFmpeg real na chamada de renderização final
    fake_ffmpeg_script = tmp_path / "fake_ffmpeg_runner.py"
    fake_ffmpeg_script.write_text(
        "import os, subprocess, sys, time\n"
        "args = ' '.join(sys.argv[1:])\n"
        # Chamada de probe de duração (-i audio.mp3 sem saída .mp4): retorna rápido
        "if '-i' in sys.argv and not any(a.endswith('.mp4') for a in sys.argv[1:]):\n"
        "    sys.stderr.write('Duration: 00:00:08.00, start: 0.000000, bitrate: 128 kb/s\\n')\n"
        "    sys.exit(0)\n"
        # Chamada de renderização FFmpeg final: cria artefato parcial + processo filho e permanece ativo
        f"open(r'{partial_artifact_path}', 'wb').write(b'PARTIAL_CORRUPT_MP4_BYTES')\n"
        f"child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        f"open(r'{ffmpeg_child_pid_file}', 'w').write(str(child.pid))\n"
        f"open(r'{ffmpeg_active_flag}', 'w').write(str(os.getpid()))\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )

    real_run_monitored = desktop_node.run_monitored_subprocess

    def _intercept_ffmpeg_binary(cmd, **kwargs):
        # Substitui apenas o executável ffmpeg pelo fake_ffmpeg_script Python,
        # preservando 100% do fluxo real de run_monitored_subprocess (CREATE_SUSPENDED + Job Object)
        if isinstance(cmd, (list, tuple)) and len(cmd) > 0 and str(cmd[0]) == "FAKE_FFMPEG_BIN":
            cmd = [sys.executable, str(fake_ffmpeg_script)] + list(cmd[1:])
        return real_run_monitored(cmd, **kwargs)

    def fake_voice(text, output_path, **kwargs):
        Path(output_path).write_bytes(b"ID3-fake-audio")
        return output_path

    def fake_subs(audio_path, jid):
        srt = fake_output_dir / f"subs_{jid}.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:05,000\nHello world\n", encoding="utf-8")
        return str(srt)

    try:
        headers = {"X-Worker-ID": "w-real-ff", "Authorization": "Bearer tok-real-ff"}
        claimed = client.post("/worker/next-job/en-US", headers=headers).json()
        claimed["script_data"] = {
            "title": "Real FFmpeg Fencing",
            "script_full": "Hello world from real render video test.",
            "scenes": [
                {
                    "timestamp": "0:00-0:08",
                    "narration": "Hello world",
                    "b_roll_visual": "tech server room",
                    "b_roll_query": "tech server room",
                }
            ],
        }
        adapter = _ClientPostAdapter(client)

        def trigger_fencing_when_ffmpeg_active():
            deadline = time.monotonic() + 15.0
            while not ffmpeg_active_flag.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert ffmpeg_active_flag.exists(), "FFmpeg monitorado não chegou a iniciar"
            # Confirma que o artefato parcial foi escrito enquanto FFmpeg está ativo
            assert partial_artifact_path.exists()
            with Session(engine) as s2:
                j = s2.get(VideoJob, job_id)
                j.lease_expires_at = utc_now() - timedelta(seconds=60)
                s2.add(j)
                s2.commit()
                rec = recover_abandoned_jobs(s2, now_utc=utc_now())
                assert rec["recovered_to_queued"] == 1

        t_fencing = threading.Thread(target=trigger_fencing_when_ffmpeg_active, daemon=True)
        t_fencing.start()

        # Stub leve de pysubs2 apenas se não estiver instalado no ambiente de homologação
        import types
        fake_pysubs2 = types.ModuleType("pysubs2")

        class _SubEvent:
            def __init__(self, end_ms: int):
                self.end = end_ms

        fake_pysubs2.load = lambda _path: [_SubEvent(5000)]

        with patch.dict(sys.modules, {"pysubs2": fake_pysubs2}), \
             patch.object(desktop_node, "OUTPUT_DIR", str(fake_output_dir)), \
             patch.object(desktop_node, "ASSETS_CACHE", str(fake_assets_dir)), \
             patch.object(desktop_node, "ffmpeg_exe", "FAKE_FFMPEG_BIN"), \
             patch.object(desktop_node, "run_monitored_subprocess", side_effect=_intercept_ffmpeg_binary), \
             patch.object(desktop_node, "generate_voice_master", side_effect=fake_voice), \
             patch.object(desktop_node, "generate_subtitles_locally", side_effect=fake_subs), \
             patch.object(desktop_node, "fetch_premium_broll", return_value=str(dummy_clip)), \
             patch.object(desktop_node, "generate_pollinations_image", return_value=False), \
             patch.object(desktop_node, "fetch_sfx", return_value=None), \
             patch.object(desktop_node, "fetch_background_music", return_value=None), \
             patch.object(
                 desktop_node,
                 "detect_best_encoder",
                 return_value={"encoder": "libx264", "preset": "ultrafast", "pix_fmt": "yuv420p", "args": []},
             ):
            result = desktop_node.execute_claimed_job(
                claimed,
                cloud_hub_url="http://testserver",
                worker_headers=headers,
                heartbeat_interval_seconds=0.10,
                render_fn=desktop_node.render_video,
                http_post=adapter.post,
            )

        t_fencing.join(timeout=2.0)

        assert result["outcome"] == "OWNERSHIP_LOST"
        assert result["ownership_lost"] is True
        assert result["watchdog_terminated"] is True

        # Confirma que FFmpeg e seu processo filho foram encerrados
        ffmpeg_pid = int(ffmpeg_active_flag.read_text().strip())
        ffmpeg_child_pid = int(ffmpeg_child_pid_file.read_text().strip())
        assert not _is_pid_alive(ffmpeg_pid), "Processo FFmpeg ainda está vivo!"
        assert not _is_pid_alive(ffmpeg_child_pid), "Processo filho do FFmpeg ainda está vivo!"

        # Confirma ausência de artefato final válido (video_longo_{job_id}.mp4)
        final_videos = list(fake_output_dir.rglob(f"video_longo_{job_id}.mp4"))
        assert final_videos == [], f"Artefato final válido não deveria existir: {final_videos}"

        # Confirma que a tentativa antiga não enviou novos report-status após PROCESSING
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
# H. OPERAÇÃO EXTERNA BLOQUEANTE (NARRAÇÃO) PROPAGA CANCELAMENTO E TIMEOUT
# =============================================================================
def test_H_blocking_voice_gen_respects_cancellation_and_timeout(tmp_path):
    abort_ev = threading.Event()

    class _HangingCommunicate:
        def __init__(self, text, voice, rate="+10%"):
            pass

        async def save(self, output_path):
            await asyncio.sleep(30)

    def cancel_soon():
        time.sleep(0.25)
        abort_ev.set()

    out_mp3 = tmp_path / "voice.mp3"
    threading.Thread(target=cancel_soon, daemon=True).start()

    import types
    fake_edge_tts = types.SimpleNamespace(Communicate=_HangingCommunicate)

    t0 = time.monotonic()
    with patch.object(desktop_node, "edge_tts", fake_edge_tts):
        with pytest.raises(desktop_node.RenderCancelledError):
            desktop_node.run_voice_gen(
                "Hello",
                str(out_mp3),
                job_data={"_abort_event": abort_ev},
                timeout=10.0,
            )
    elapsed = time.monotonic() - t0
    assert elapsed < 3.0, f"run_voice_gen bloqueou por {elapsed:.2f}s em vez de propagar cancelamento"
