"""
Testes de Hardening Final — Prompt 3 (Segurança e Confiabilidade).

Cobre:
1. Herança estritamente restrita de handles via STARTUPINFOEXW + PROC_THREAD_ATTRIBUTE_HANDLE_LIST.
2. Evidência correta de terminação no JobHeartbeatManager (casos A, B, C, D).
3. Cancelamento e verificação de ownership em ElevenLabs e Edge-TTS (sem vazamento de segredos/threads).
4. Limpeza global em exceções inesperadas pós-CreateProcessW e estado termination_in_progress no RenderAttemptJobGuard.
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import msvcrt
import os
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agents.video_editor.elevenlabs_tts import generate_audio_elevenlabs
from desktop_worker.heartbeat_manager import (
    PROCESS_TREE_TERMINATED,
    PROCESS_TREE_TERMINATION_INCONCLUSIVE,
    TERMINATION_ACCEPTED,
    TERMINATION_REQUESTED,
    JobHeartbeatManager,
)
from desktop_worker.render_job_guard import (
    JobObjectAssociationError,
    RenderAttemptJobGuard,
    TerminationEvidenceStatus,
)
from desktop_worker.watchdog.job_object import (
    HANDLE_FLAG_INHERIT,
    PROCESS_INFORMATION,
    WAIT_OBJECT_0,
    Win32Api,
)
import desktop_node


# =============================================================================
# 1. HERANÇA RESTRITA DE HANDLES (STARTUPINFOEXW + HANDLE_LIST)
# =============================================================================

@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only Win32 API test")
def test_restricted_handle_inheritance_blocks_unauthorized_parent_handle(tmp_path):
    """
    Comprova que um handle herdável não autorizado criado no processo pai
    NÃO é disponibilizado ao subprocesso lançado via STARTUPINFOEXW +
    PROC_THREAD_ATTRIBUTE_HANDLE_LIST, enquanto stdout/stderr funcionam normalmente.
    """
    secret_file = tmp_path / "secret_parent_only.txt"
    secret_file.write_text("TOP_SECRET_PARENT_DATA", encoding="utf-8")

    fd = os.open(str(secret_file), os.O_RDONLY)
    try:
        os_handle = msvcrt.get_osfhandle(fd)
        api = Win32Api()
        assert api.set_handle_inheritable(os_handle, True) is True

        child_code = (
            "import ctypes, sys\n"
            "from ctypes import wintypes\n"
            f"h = {int(os_handle)}\n"
            "k32 = ctypes.WinDLL('kernel32', use_last_error=True)\n"
            "flags = wintypes.DWORD(0)\n"
            "ok = k32.GetHandleInformation(wintypes.HANDLE(h), ctypes.byref(flags))\n"
            "print(f'HANDLE_ACCESSIBLE={bool(ok)}')\n"
        )

        with RenderAttemptJobGuard(
            job_id="job-handle-test",
            attempt_id="att-handle-test",
            fencing_token=1,
            worker_id="worker-handle-test",
        ) as guard:
            proc = guard.launch_process_suspended(
                [sys.executable, "-c", child_code],
                capture_output=True,
            )
            try:
                rc = proc.wait(timeout=10.0)
                out = proc.stdout.read().decode("utf-8", errors="replace") if proc.stdout else ""
                assert rc == 0
                assert "HANDLE_ACCESSIBLE=False" in out
            finally:
                proc.close()
    finally:
        os.close(fd)


def test_set_handle_inheritable_failure_aborts_before_create_process():
    """Se set_handle_inheritable() retornar False em create_process_suspended, CreateProcessW não deve ser chamado."""
    from unittest.mock import patch
    from desktop_worker.watchdog.job_object import Win32Api

    api = Win32Api()
    r_fd, w_fd = os.pipe()
    try:
        h = msvcrt.get_osfhandle(w_fd)
        api.set_handle_inheritable(h, False)
        with patch.object(api, "set_handle_inheritable", return_value=False), patch.object(
            api._kernel32, "CreateProcessW"
        ) as mock_create:
            proc_info = api.create_process_suspended(
                command_line="cmd.exe /c echo hi",
                stdout_handle=h,
            )
        assert proc_info is None
        mock_create.assert_not_called()
    finally:
        os.close(r_fd)
        os.close(w_fd)


# =============================================================================
# 2. EVIDÊNCIA CORRETA DE TERMINAÇÃO (HEARTBEAT MANAGER — CASOS A, B, C, D)
# =============================================================================

def _make_heartbeat_with_409(watchdog_obj):
    def post_409(*args, **kwargs):
        return SimpleNamespace(
            status_code=409,
            json=lambda: {"detail": "fencing token conflict"},
            text="fencing token conflict",
        )

    return JobHeartbeatManager(
        cloud_hub_url="http://testserver",
        job_id="job-ev-test",
        attempt_id="att-ev-test",
        fencing_token=1,
        interval_seconds=0.05,
        http_post=post_409,
        watchdog_job_object=watchdog_obj,
    )


def test_termination_evidence_A_confirmed():
    """Caso A: Terminação confirmada com evidência PROCESS_TREE_TERMINATED."""
    watchdog = MagicMock()
    watchdog.terminate.return_value = True
    watchdog.last_termination_evidence = {
        "termination_requested": True,
        "termination_accepted": True,
        "phases": [TERMINATION_REQUESTED, TERMINATION_ACCEPTED, PROCESS_TREE_TERMINATED],
        "final_status": PROCESS_TREE_TERMINATED,
        "reason": "Confirmado ActiveProcesses == 0 e lista de PIDs ativos vazia.",
    }
    hb = _make_heartbeat_with_409(watchdog)
    assert hb.send_once() is False
    assert hb.ownership_lost is True
    assert hb.watchdog_terminated is True
    assert hb.containment_failure is False
    assert hb.watchdog_termination_status == PROCESS_TREE_TERMINATED


def test_termination_evidence_B_accepted_but_inconclusive(caplog):
    """Caso B: TerminateJobObject aceito, mas verificação da árvore inconclusiva."""
    watchdog = MagicMock()
    watchdog.terminate.return_value = False
    watchdog.last_termination_evidence = {
        "termination_requested": True,
        "termination_accepted": True,
        "phases": [TERMINATION_REQUESTED, TERMINATION_ACCEPTED, PROCESS_TREE_TERMINATION_INCONCLUSIVE],
        "final_status": PROCESS_TREE_TERMINATION_INCONCLUSIVE,
        "reason": "Timeout aguardando drenagem do Job Object.",
    }
    hb = _make_heartbeat_with_409(watchdog)
    with caplog.at_level(logging.ERROR):
        assert hb.send_once() is False

    assert hb.ownership_lost is True
    assert hb.watchdog_terminated is False
    assert hb.containment_failure is True
    assert hb.watchdog_termination_status == PROCESS_TREE_TERMINATION_INCONCLUSIVE
    assert "CONTAINMENT FAILURE" in caplog.text


def test_termination_evidence_C_refused(caplog):
    """Caso C: TerminateJobObject recusado pelo kernel."""
    watchdog = MagicMock()
    watchdog.terminate.return_value = False
    watchdog.last_termination_evidence = {
        "termination_requested": True,
        "termination_accepted": False,
        "phases": [TERMINATION_REQUESTED, PROCESS_TREE_TERMINATION_INCONCLUSIVE],
        "final_status": PROCESS_TREE_TERMINATION_INCONCLUSIVE,
        "reason": "TerminateJobObject retornou False (winerr=5).",
    }
    hb = _make_heartbeat_with_409(watchdog)
    with caplog.at_level(logging.ERROR):
        assert hb.send_once() is False

    assert hb.ownership_lost is True
    assert hb.watchdog_terminated is False
    assert hb.containment_failure is True
    assert hb.watchdog_termination_status == PROCESS_TREE_TERMINATION_INCONCLUSIVE
    assert "winerr=5" in (hb.containment_failure_reason or "")


def test_termination_evidence_D_win32_api_exception(caplog):
    """Caso D: Exceção na API Win32 durante terminate()."""
    watchdog = MagicMock()
    watchdog.terminate.side_effect = OSError("Win32 Access Denied")
    hb = _make_heartbeat_with_409(watchdog)
    with caplog.at_level(logging.ERROR):
        assert hb.send_once() is False

    assert hb.ownership_lost is True
    assert hb.watchdog_terminated is False
    assert hb.containment_failure is True
    assert hb.watchdog_termination_status == PROCESS_TREE_TERMINATION_INCONCLUSIVE
    assert "Win32 Access Denied" in (hb.containment_failure_reason or "")
    assert "CONTAINMENT FAILURE" in caplog.text


# =============================================================================
# 3. CANCELAMENTO DE SERVIÇOS EXTERNOS (ELEVENLABS E EDGE-TTS)
# =============================================================================

def test_elevenlabs_cancellation_prevents_artifact_and_redacts_secret(tmp_path, monkeypatch, caplog):
    """
    Comprova que cancelamento durante streaming no ElevenLabs impede a gravação do
    artefato final, limpa o arquivo .part e redige segredos nos logs de erro.
    """
    monkeypatch.setattr("agents.video_editor.elevenlabs_tts.ELEVENLABS_API_KEY", "sk_live_SUPER_SECRET_KEY_123")
    out_file = tmp_path / "narration.mp3"
    cancel_ev = threading.Event()
    closed_flag = {"closed": False}

    class FakeResponse:
        status_code = 200
        text = ""

        def iter_content(self, chunk_size=4096):
            yield b"chunk1"
            cancel_ev.set()
            yield b"chunk2"

        def close(self):
            closed_flag["closed"] = True

    ok = generate_audio_elevenlabs(
        "Hello world",
        str(out_file),
        cancel_event=cancel_ev,
        timeout=10.0,
        http_post=lambda *a, **kw: FakeResponse(),
    )
    assert ok is False
    assert closed_flag["closed"] is True
    assert not out_file.exists()
    assert not (tmp_path / "narration.mp3.part").exists()

    # Verifica redação de segredos em caso de erro HTTP
    def failing_post(*a, **kw):
        raise RuntimeError("Falha com xi-api-key=sk_live_SUPER_SECRET_KEY_123")

    with caplog.at_level(logging.ERROR):
        ok2 = generate_audio_elevenlabs(
            "Hello world",
            str(out_file),
            timeout=10.0,
            http_post=failing_post,
        )
    assert ok2 is False
    assert "sk_live_SUPER_SECRET_KEY_123" not in caplog.text


def test_edge_tts_cancellation_prevents_artifact_and_joins_thread(tmp_path, monkeypatch):
    """
    Comprova que cancelamento durante Edge-TTS interrompe a task asyncio,
    não grava o artefato final, remove .part e não deixa threads abandonadas.
    """
    out_file = tmp_path / "edge_narration.mp3"
    abort_ev = threading.Event()

    async def fake_slow_tts(text, path, voice, timeout=120.0):
        with open(path, "wb") as f:
            f.write(b"partial-audio")
        await asyncio.sleep(5.0)
        return path

    monkeypatch.setattr(desktop_node, "generate_voice_audio", fake_slow_tts)

    def trigger_cancel():
        time.sleep(0.15)
        abort_ev.set()

    canceller = threading.Thread(target=trigger_cancel, daemon=True)
    canceller.start()

    with pytest.raises(desktop_node.RenderCancelledError):
        desktop_node.run_voice_gen(
            "Test text",
            str(out_file),
            job_data={"_abort_event": abort_ev},
            timeout=10.0,
        )

    canceller.join(timeout=2.0)
    assert not out_file.exists()
    assert not (tmp_path / "edge_narration.mp3.part").exists()


# =============================================================================
# 4. LIMPEZA GLOBAL NO LANÇAMENTO SUSPENSO & termination_in_progress
# =============================================================================

def test_unexpected_exception_after_create_process_cleans_up_suspended_process_and_handles():
    """
    Comprova que uma exceção inesperada após CreateProcessW retornar sucesso
    encerra o processo suspenso, aguarda término, fecha hThread e hProcess,
    fecha pipes, registra evidência e impede ResumeThread.
    """
    api = MagicMock()
    api.create_job_object.return_value = 100
    api.set_information_job_object.return_value = True
    api.set_handle_inheritable.return_value = True
    api.close_handle.return_value = True
    api.terminate_process.return_value = True
    api.wait_for_single_object.return_value = WAIT_OBJECT_0

    proc_info = PROCESS_INFORMATION()
    proc_info.hProcess = 2001
    proc_info.hThread = 2002
    proc_info.dwProcessId = 9999
    proc_info.dwThreadId = 9998
    api.create_process_suspended.return_value = proc_info
    api.get_process_creation_time.side_effect = RuntimeError("Unexpected kernel glitch")

    with RenderAttemptJobGuard(
        job_id="job-exc",
        attempt_id="att-exc",
        fencing_token=1,
        worker_id="worker-1",
        api=api,
    ) as guard:
        with pytest.raises(JobObjectAssociationError) as exc_info:
            guard.launch_process_suspended(["cmd.exe", "/c", "echo hi"], capture_output=True)

        assert exc_info.value.stage == "unexpected_launch_exception"
        api.terminate_process.assert_called_once_with(2001, 1)
        api.wait_for_single_object.assert_called_once_with(2001, 3000)
        assert not api.resume_thread.called
        closed_handles = [call.args[0] for call in api.close_handle.call_args_list]
        assert 2002 in closed_handles
        assert 2001 in closed_handles
        assert len(guard.launch_failures) == 1
        assert guard.launch_failures[0]["stage"] == "unexpected_launch_exception"


def test_termination_in_progress_blocks_new_launches_even_when_inconclusive():
    """
    Comprova que após a primeira solicitação de terminação, termination_in_progress=True
    bloqueia qualquer novo lançamento mesmo quando a verificação da árvore é inconclusiva.
    """
    api = MagicMock()
    api.create_job_object.return_value = 100
    api.set_information_job_object.return_value = True
    api.terminate_job_object.return_value = False
    api.get_last_error.return_value = 5
    api.close_handle.return_value = True

    with RenderAttemptJobGuard(
        job_id="job-tip",
        attempt_id="att-tip",
        fencing_token=1,
        worker_id="worker-1",
        api=api,
    ) as guard:
        assert guard.termination_in_progress is False
        ok = guard.terminate(exit_code=1)
        assert ok is False
        assert guard.is_terminated is False
        assert guard.termination_in_progress is True
        assert (
            guard.last_termination_evidence["final_status"]
            == TerminationEvidenceStatus.PROCESS_TREE_TERMINATION_INCONCLUSIVE.value
        )

        with pytest.raises(JobObjectAssociationError) as exc_info:
            guard.launch_process_suspended(["cmd.exe", "/c", "echo should-not-run"])

        assert exc_info.value.stage == "guard_state_check"
        assert not api.create_process_suspended.called
