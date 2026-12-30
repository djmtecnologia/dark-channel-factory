import sys
import os
from typing import Optional
from datetime import datetime, timedelta, timezone, date
import json
import subprocess
import time
import hashlib
import warnings
warnings.filterwarnings("ignore", module="urllib3")

from shared.env_loader import load_environment

# Carrega chaves de API e URLs (isolamento de ambiente explícito) ANTES de qualquer import de runtime
load_environment()
os.environ["COQUI_TOS_AGREED"] = "1"
os.environ["PYTHONIOENCODING"] = "utf-8"

# ══════════════════════════════════════════════════════════════
# BOOTSTRAPPER & SAAS — Inicializados sob demanda em runtime
# ══════════════════════════════════════════════════════════════
import dependency_manager as _dm
import saas_manager

_DEPS = {}
_RUNTIME_INITIALIZED = False

class Tee(object):
    def __init__(self, *files):
        self.files = files
    def write(self, obj):
        for f in self.files:
            f.write(obj)
            f.flush()
    def flush(self):
        for f in self.files:
            f.flush()

import requests
import random
try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None
import urllib.parse
import concurrent.futures
import threading
import asyncio
import re
import hashlib
from queue import Queue

try:
    import whisper
except ImportError:
    whisper = None
try:
    import edge_tts
except ImportError:
    edge_tts = None
try:
    from PIL import Image, ImageDraw, ImageFont, ImageFilter
except ImportError:
    Image = ImageDraw = ImageFont = ImageFilter = None
try:
    from yt_dlp import YoutubeDL
except ImportError:
    YoutubeDL = None
try:
    from pysubs2 import SSAFile, SSAEvent
except ImportError:
    SSAFile = SSAEvent = None

# ==========================================
# 0. INICIALIZAÇÃO DE MODELOS E FILAS
# ==========================================
model_whisper = None
_whisper_lock = threading.Lock()
# Serializa transcribe(): renders podem rodar em threads (asyncio.to_thread
# no video_engine) e o modelo compartilhado não é documentado como
# thread-safe; concorrência também dobra o pico de memória CPU/GPU.
_whisper_transcribe_lock = threading.Lock()
_runtime_init_lock = threading.Lock()
upload_queue = Queue()


def _get_whisper_model():
    """Carrega o Whisper uma única vez (thread-safe), sob demanda.

    Necessário porque nem todo caminho passa por start_worker()/
    _ensure_runtime_initialized() — ex.: Modo Elite por País (opção 12)
    renderiza direto e encontrava model_whisper=None.
    """
    global model_whisper
    if model_whisper is None:
        with _whisper_lock:
            if model_whisper is None:
                loaded = _dm.load_whisper_model()
                if loaded is None:
                    raise RuntimeError("load_whisper_model() retornou None")
                model_whisper = loaded
    return model_whisper


# Flag de segurança (Prompt 3): fila automática de upload DESABILITADA até homologação do Prompt 4
UPLOAD_QUEUE_DISABLED_UNTIL_PROMPT_4 = True


def _ensure_runtime_initialized():
    """Inicializa dependências, licença, log Tee e Whisper quando executado como worker operacional."""
    global _DEPS, _RUNTIME_INITIALIZED
    if _RUNTIME_INITIALIZED:
        return
    # Lock + double-check: chamadas concorrentes não podem checar deps/
    # licença duas vezes nem envolver stdout/stderr em Tee duplicado.
    with _runtime_init_lock:
        if _RUNTIME_INITIALIZED:
            return
        _DEPS = _dm.check_and_download_dependencies()
        authorized, msg = saas_manager.check_access()
        if not authorized:
            saas_manager.block_screen(msg)
        # Antes do Tee: se o load falhar, _RUNTIME_INITIALIZED segue False e uma
        # nova tentativa não envolve o stdout de novo (prints duplicados no log).
        _get_whisper_model()  # não recarrega se o lazy-load já carregou
        log_file = open("factory_console.log", "a", encoding="utf-8")
        sys.stdout = Tee(sys.stdout, log_file)
        sys.stderr = Tee(sys.stderr, log_file)
        _RUNTIME_INITIALIZED = True

# ==========================================
# 1. MOTOR DE UPLOAD (DESABILITADO ATÉ PROMPT 4)
# ==========================================
def upload_worker_loop():
    """
    DESABILITADO até implementação e homologação do Prompt 4 (aprovação humana).
    Nenhuma chamada a publish_video_to_youtube é permitida no fluxo de renderização.
    """
    print("🛑 [UPLOAD QUEUE] Fila de upload automático DESABILITADA (política de aprovação humana — Prompt 3).")
    return


# ==========================================
# 1.2 CANCELAMENTO CENTRALIZADO E SUBPROCESSOS MONITORADOS (WATCHDOG + JOB OBJECT)
# ==========================================
class RenderCancelledError(RuntimeError):
    """Levantada quando a propriedade do job é perdida (lease/fencing/heartbeat) durante o render."""

    def __init__(self, message: str, *, stage: str = "unknown") -> None:
        super().__init__(message)
        self.stage = stage


_SECRET_PATTERNS = [
    re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE),
    re.compile(r"(token|api[_-]?key|secret|password)\s*[=:]\s*([^\s'\"&]+)", re.IGNORECASE),
]


def _redact_subprocess_output(text: Optional[str]) -> str:
    """Remove possíveis segredos/tokens de stdout/stderr capturados de subprocessos."""
    if not text:
        return ""
    out = str(text)
    out = _SECRET_PATTERNS[0].sub(r"\1[REDACTED]", out)
    out = _SECRET_PATTERNS[1].sub(r"\1=[REDACTED]", out)
    return out


def check_render_cancellation(job_data: Optional[dict], *, stage: str = "render") -> None:
    """
    Função centralizada de verificação de cancelamento para todos os checkpoints de render_video().
    Se ownership_lost_event estiver sinalizado (ou heartbeat_manager.ownership_lost == True):
    - Aciona o encerramento seguro do JobHeartbeatManager / RenderAttemptJobGuard (Windows Job Object).
    - Levanta RenderCancelledError para impedir novas operações e evitar report-status indevido.
    """
    if not isinstance(job_data, dict):
        return
    abort_ev = job_data.get("_abort_event")
    hb = job_data.get("_heartbeat_manager")
    job_guard = job_data.get("_job_guard")

    lost = bool(
        (abort_ev is not None and abort_ev.is_set())
        or (hb is not None and getattr(hb, "ownership_lost", False))
    )
    if not lost:
        return

    reason = getattr(hb, "loss_reason", None) or "ownership_lost_event sinalizado"
    if job_guard is not None and not getattr(job_guard, "is_terminated", False):
        try:
            job_guard.terminate(
                exit_code=1,
                expected_attempt_id=str(job_data.get("attempt_id", "")) or None,
                expected_fencing_token=int(job_data["fencing_token"]) if job_data.get("fencing_token") is not None else None,
            )
        except Exception:
            pass
    raise RenderCancelledError(
        f"Renderização interrompida com segurança na etapa '{stage}': {reason}",
        stage=stage,
    )


def run_monitored_subprocess(
    cmd,
    *,
    job_data: Optional[dict] = None,
    timeout: Optional[float] = None,
    cwd: Optional[str] = None,
    env: Optional[dict] = None,
    capture_output: bool = True,
    text: bool = True,
    stage: str = "subprocess",
    pre_resume_hook=None,
) -> subprocess.CompletedProcess:
    """
    Executa um subprocesso real vinculado à identidade canônica da tentativa:
    - Verifica cancelamento antes de iniciar.
    - Quando RenderAttemptJobGuard está presente (Windows):
      1. Cria o processo com CREATE_SUSPENDED (sem CREATE_BREAKAWAY_FROM_JOB).
      2. Obtém handle e identidade canônica (PID + FILETIME).
      3. Associa ao Windows Job Object da tentativa e confirma IsProcessInJob.
      4. Valida PID, FILETIME, attempt_id e fencing_token.
      5. Somente então executa ResumeThread.
      Se qualquer etapa falhar, o processo suspenso é encerrado sem executar e um
      RenderCancelledError controlado é retornado ao renderizador.
    - Monitora término, cancelamento (abort_event) e timeout em loop contínuo.
    - Em caso de perda de lease/fencing, encerra toda a árvore do Job Object e levanta RenderCancelledError.
    - Captura stdout/stderr com redação de segredos.
    """
    check_render_cancellation(job_data, stage=stage)

    job_guard = job_data.get("_job_guard") if isinstance(job_data, dict) else None
    hb = job_data.get("_heartbeat_manager") if isinstance(job_data, dict) else None
    abort_ev = job_data.get("_abort_event") if isinstance(job_data, dict) else None

    expected_attempt_id = str(job_data.get("attempt_id", "")) or None if isinstance(job_data, dict) else None
    expected_fencing_token = (
        int(job_data["fencing_token"])
        if isinstance(job_data, dict) and job_data.get("fencing_token") is not None
        else None
    )

    if job_guard is not None:
        try:
            proc = job_guard.launch_process_suspended(
                cmd,
                cwd=cwd,
                env=env,
                capture_output=capture_output,
                pre_resume_hook=pre_resume_hook,
                expected_attempt_id=expected_attempt_id,
                expected_fencing_token=expected_fencing_token,
            )
        except Exception as exc:
            raise RenderCancelledError(
                f"Falha ao iniciar subprocesso suspenso no Windows Job Object na etapa '{stage}': {exc}",
                stage=stage,
            ) from exc
    else:
        stdout_pipe = subprocess.PIPE if capture_output else None
        stderr_pipe = subprocess.PIPE if capture_output else None
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdout=stdout_pipe,
            stderr=stderr_pipe,
            shell=False,
        )

    if hb is not None:
        hb.register_process(proc)

    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []

    def _drain(stream, bucket: list[bytes]) -> None:
        if stream is None:
            return
        try:
            data = stream.read()
            if data:
                bucket.append(data)
        except Exception:
            pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True) if capture_output else None
    t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True) if capture_output else None
    if t_out:
        t_out.start()
    if t_err:
        t_err.start()

    try:
        start_mono = time.monotonic()
        while True:
            rc = proc.poll()
            if rc is not None:
                break

            if (abort_ev is not None and abort_ev.is_set()) or (hb is not None and getattr(hb, "ownership_lost", False)):
                if job_guard is not None:
                    try:
                        job_guard.terminate(
                            exit_code=1,
                            expected_attempt_id=expected_attempt_id,
                            expected_fencing_token=expected_fencing_token,
                        )
                    except Exception:
                        pass
                try:
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=2.0)
                    except Exception:
                        pass
                if t_out:
                    t_out.join(timeout=1.0)
                if t_err:
                    t_err.join(timeout=1.0)
                check_render_cancellation(job_data, stage=stage)
                raise RenderCancelledError(f"Subprocesso cancelado na etapa '{stage}'", stage=stage)

            if timeout is not None and (time.monotonic() - start_mono) > float(timeout):
                if job_guard is not None:
                    try:
                        job_guard.terminate(
                            exit_code=1,
                            expected_attempt_id=expected_attempt_id,
                            expected_fencing_token=expected_fencing_token,
                        )
                    except Exception:
                        pass
                try:
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=2.0)
                    except Exception:
                        pass
                if t_out:
                    t_out.join(timeout=1.0)
                if t_err:
                    t_err.join(timeout=1.0)
                raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout)

            time.sleep(0.05)

        if t_out:
            t_out.join(timeout=2.0)
        if t_err:
            t_err.join(timeout=2.0)
    finally:
        if hasattr(proc, "close"):
            try:
                proc.close()
            except Exception:
                pass

    # Mesmo que o Windows Job Object tenha encerrado o processo antes da próxima iteração do poll(),
    # garante que o cancelamento seja propagado como RenderCancelledError.
    check_render_cancellation(job_data, stage=stage)

    raw_out = b"".join(stdout_chunks)
    raw_err = b"".join(stderr_chunks)
    if text:
        out_val = _redact_subprocess_output(raw_out.decode("utf-8", errors="replace"))
        err_val = _redact_subprocess_output(raw_err.decode("utf-8", errors="replace"))
    else:
        out_val = raw_out
        err_val = raw_err

    return subprocess.CompletedProcess(args=cmd, returncode=rc, stdout=out_val, stderr=err_val)

# ==========================================
# 1.5 MOTOR DE NARRAÇÃO AUTÔNOMO
# ==========================================
VOICE_DEFAULT = "en-US-GuyNeural" 

async def generate_voice_audio(text, output_path, voice=VOICE_DEFAULT, timeout: float = 120.0):
    print(f"🎙️ [EDGE-TTS] Gerando narração dinâmica (+10% speed) com a voz: {voice}")
    # Rate +10% garante o ritmo dinâmico nível 10/10
    try:
        from cloud_hub.professional_video_critic import tts_phonetic_text
        text = tts_phonetic_text(text, str(voice or "en")[:2])
    except Exception:
        pass
    communicate = edge_tts.Communicate(text, voice, rate="+10%")
    await asyncio.wait_for(communicate.save(output_path), timeout=float(timeout))
    return output_path

def run_voice_gen(text, output_path, voice=VOICE_DEFAULT, *, job_data=None, timeout: float = 120.0):
    check_render_cancellation(job_data, stage="narration")
    # Executa em thread isolada com timeout explícito, arquivo temporário (.part),
    # cancelamento cooperativo de task asyncio e verificação de ownership antes da persistência final.
    err_holder: list[BaseException] = []
    loop_holder: list[asyncio.AbstractEventLoop] = []
    task_holder: list[asyncio.Task] = []
    tmp_path = f"{output_path}.part"

    def run_in_thread():
        new_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(new_loop)
        loop_holder.append(new_loop)
        try:
            task = new_loop.create_task(generate_voice_audio(text, tmp_path, voice, timeout=timeout))
            task_holder.append(task)
            new_loop.run_until_complete(task)
        except asyncio.CancelledError:
            pass
        except BaseException as exc:
            err_holder.append(exc)
        finally:
            try:
                pending = asyncio.all_tasks(new_loop)
                for ptask in pending:
                    ptask.cancel()
                if pending:
                    new_loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            new_loop.close()

    def _cancel_async_task():
        if loop_holder and task_holder:
            try:
                loop_holder[0].call_soon_threadsafe(task_holder[0].cancel)
            except Exception:
                pass
        elif loop_holder:
            try:
                loop_holder[0].call_soon_threadsafe(loop_holder[0].stop)
            except Exception:
                pass

    t = threading.Thread(target=run_in_thread, name="edge-tts-voice-gen", daemon=True)
    t.start()
    deadline = time.monotonic() + float(timeout)
    try:
        while t.is_alive():
            t.join(timeout=0.1)
            if not t.is_alive():
                break
            try:
                check_render_cancellation(job_data, stage="narration")
            except RenderCancelledError:
                _cancel_async_task()
                t.join(timeout=2.0)
                raise
            if time.monotonic() >= deadline:
                _cancel_async_task()
                t.join(timeout=2.0)
                raise TimeoutError(f"Timeout ({timeout}s) na geração de narração Edge-TTS")

        # Verifica ownership novamente antes de aceitar ou persistir o artefato final
        check_render_cancellation(job_data, stage="narration")
        if err_holder:
            raise err_holder[0]
        if os.path.exists(tmp_path):
            os.replace(tmp_path, output_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

def generate_voice_master(text, output_path, voice=VOICE_DEFAULT, language="en-US", job_data=None):
    """Orquestrador de TTS: Respeita o TTS_ENGINE do .env, escolhendo o motor configurado."""
    import re
    check_render_cancellation(job_data, stage="narration")
    # Remove qualquer marcador de pausa ou locução entre colchetes (ex: [PAUSA], [PAUSA_LONGA], [excited], etc.)
    text = re.sub(r'\[.*?\]', ' ', text)
    # Remove espaços em branco consecutivos/duplos criados pela remoção
    text = re.sub(r'\s+', ' ', text).strip()

    engine = os.getenv("TTS_ENGINE", "edge").lower()
    if isinstance(job_data, dict) and job_data.get("opportunity_pilot") \
            and engine == "elevenlabs":
        # Piloto aprovado é custo 0: TTS pago nunca entra sem teto/
        # aprovação explícita, mesmo com TTS_ENGINE=elevenlabs no .env.
        print("🎙️ [PILOTO] ElevenLabs (pago) desligado neste caminho; usando Edge-TTS.")
        engine = "edge"
    print(f"🎙️ [TTS] Iniciando síntese de áudio. Motor configurado: '{engine}'")

    abort_ev = job_data.get("_abort_event") if isinstance(job_data, dict) else None
    hb = job_data.get("_heartbeat_manager") if isinstance(job_data, dict) else None

    def _still_owns_attempt() -> bool:
        if abort_ev is not None and abort_ev.is_set():
            return False
        if hb is not None and getattr(hb, "ownership_lost", False):
            return False
        return True

    # ── 1. MOTOR ELEVENLABS (Pago, via API) ──
    if engine == "elevenlabs":
        try:
            print("👑 [ELEVENLABS] Gerando áudio via API ElevenLabs...")
            from agents.video_editor.elevenlabs_tts import generate_audio_elevenlabs
            voice_id = os.getenv("ELEVENLABS_VOICE_ID", "pNInz6obpgDQGcFmaJcg")
            success = generate_audio_elevenlabs(
                text,
                output_path,
                voice_id=voice_id,
                cancel_event=abort_ev,
                ownership_check=_still_owns_attempt,
            )
            check_render_cancellation(job_data, stage="narration")
            if success and os.path.exists(output_path):
                print("✅ [ELEVENLABS] Áudio gerado com sucesso!")
                return output_path
            print("⚠️ [ELEVENLABS] Falha na geração. Caindo para Edge-TTS.")
        except RenderCancelledError:
            raise
        except Exception as e:
            print(f"❌ [ELEVENLABS] Erro: {_redact_subprocess_output(str(e))}. Caindo para Edge-TTS.")

    # ── 2. MOTOR XTTS (Clonagem Local XTTSv2 - Cid Moreira) ──
    elif engine == "xtts":
        master_reference = r"C:\Users\User\.gemini\antigravity\scratch\dark-channel-factory\cid_moreira_reference.wav"
        if not os.path.exists(master_reference):
            master_reference = r"C:\Users\User\.gemini\antigravity\scratch\dark-channel-factory\teste_cid_moreira.wav"
            
        ref_audio = master_reference
        ref_start = "00:00:00"
        ref_duration = "10"
        
        if job_data and job_data.get("use_voice_cloning", False):
            ref_audio = job_data.get("voice_reference_url", master_reference)
            ref_start = job_data.get("voice_reference_start", "00:00:00")
            ref_duration = job_data.get("voice_reference_duration", "10")
            
        if ref_audio:
            try:
                import torch
                # Diagnóstico amigável de CUDA
                if not torch.cuda.is_available():
                    print("\n" + "!" * 80)
                    print("⚠️  AVISO DE DESEMPENHO: O MOTOR XTTSv2 LOCAL ESTÁ RODANDO EM CPU!")
                    print("   Sua máquina não possui GPU NVIDIA compatível com CUDA ativa.")
                    print("   O processamento local na CPU levará quase 1 HORA por execução.")
                    print("   Se deseja velocidade instantânea (5 segundos), mude no seu .env:")
                    print("   -> Mude para: TTS_ENGINE=edge")
                    print("!" * 80 + "\n")

                from agents.video_editor.local_voice_cloner import download_reference_audio, generate_local_cloned_voice
                import hashlib
                
                ref_id = hashlib.md5(f"{ref_audio}_{ref_start}_{ref_duration}".encode()).hexdigest()[:8]
                ref_wav_path = os.path.join(ASSETS_CACHE, f"ref_{ref_id}.wav")
                
                ref_ready = True
                if not os.path.exists(ref_wav_path):
                    if ref_audio.startswith("http"):
                        ref_ready = download_reference_audio(ref_audio, ref_wav_path, start_time=ref_start, duration=ref_duration)
                    elif os.path.exists(ref_audio):
                        import shutil
                        shutil.copy2(ref_audio, ref_wav_path)
                        ref_ready = True
                    else:
                        ref_ready = False
                        
                if ref_ready:
                    import subprocess
                    root_dir = os.path.dirname(os.path.abspath(__file__))
                    venv_py = os.path.join(root_dir, "venv_clonagem", "Scripts", "python.exe")
                    script_path = os.path.join(root_dir, "agents", "video_editor", "local_voice_cloner.py")
                    
                    if not os.environ.get("DISABLE_XTTS") and os.path.exists(venv_py) and os.path.exists(script_path):
                        print(f"🔄 [Bridge] Usando venv_clonagem legado para XTTSv2 no Python 3.11...")
                        temp_txt_path = os.path.join(ASSETS_CACHE, f"temp_tts_text_{ref_id}.txt")
                        try:
                            with open(temp_txt_path, "w", encoding="utf-8") as temp_f:
                                temp_f.write(text)
                        except Exception as txt_err:
                            print(f"⚠️ [Clonagem Bridge] Falha ao criar arquivo de texto temporário: {txt_err}")
                            temp_txt_path = None
                        
                        if temp_txt_path and os.path.exists(temp_txt_path):
                            cmd = [
                                venv_py, script_path, 
                                "--text_file", temp_txt_path, 
                                "--lang", language, 
                                "--ref", ref_wav_path, 
                                "--out", output_path
                            ]
                        else:
                            cmd = [
                                venv_py, script_path, 
                                "--text", text[:4000], 
                                "--lang", language, 
                                "--ref", ref_wav_path, 
                                "--out", output_path
                            ]
                            
                        clean_env = os.environ.copy()
                        if "PYTHONPATH" in clean_env:
                            del clean_env["PYTHONPATH"]
                        result = run_monitored_subprocess(
                            cmd,
                            job_data=job_data,
                            env=clean_env,
                            capture_output=False,
                            timeout=600.0,
                            stage="narration",
                        )
                        
                        if temp_txt_path and os.path.exists(temp_txt_path):
                            try: os.remove(temp_txt_path)
                            except: pass
                            
                        if result.returncode == 0 and os.path.exists(output_path):
                            return output_path
                        else:
                            print(f"⚠️ [Clonagem Bridge] Erro do Subprocesso (código de retorno: {result.returncode}).")
                    else:
                        success = generate_local_cloned_voice(text, language, ref_wav_path, output_path)
                        if success:
                            return output_path
            except Exception as e:
                print(f"⚠️ [Clonagem] Falha na clonagem local XTTSv2, voltando ao Edge-TTS: {e}")

    # ── 3. MOTOR CHATTERBOX (Modelo dramático local - alternativo) ──
    elif engine == "chatterbox":
        try:
            from agents.video_editor.chatterbox_tts import (
                check_chatterbox_available, generate_chatterbox_audio,
                select_voice_profile, print_install_instructions
            )
            if check_chatterbox_available():
                voice_profile = select_voice_profile(job_data or {})
                ref_audio_for_chatterbox = None
                master_reference = r"C:\Users\User\.gemini\antigravity\scratch\dark-channel-factory\cid_moreira_reference.wav"
                if not os.path.exists(master_reference):
                    master_reference = r"C:\Users\User\.gemini\antigravity\scratch\dark-channel-factory\teste_cid_moreira.wav"
                if os.path.exists(master_reference):
                    ref_audio_for_chatterbox = master_reference
                
                success = generate_chatterbox_audio(
                    text=text,
                    output_path=output_path,
                    voice_profile=voice_profile,
                    reference_audio=ref_audio_for_chatterbox,
                    language=language,
                )
                if success:
                    return output_path
                print("⚠️ [CHATTERBOX] Falha na geração. Voltando ao Edge-TTS.")
            else:
                print_install_instructions()
        except Exception as e:
            print(f"⚠️ [CHATTERBOX] Erro: {e}. Voltando ao Edge-TTS.")

    # ── 4. MOTOR PADRÃO (EDGE-TTS - Microsoft Neural Voices) ──
    # Rápido, gratuito, vozes cinematográficas nativas com SSML supercharged
    check_render_cancellation(job_data, stage="narration")
    print(f"🎙️ [EDGE-TTS] Executando geração instantânea com a voz: {voice}")
    run_voice_gen(text, output_path, voice, job_data=job_data)
    return output_path

# ==========================================
# 2. CONFIGURAÇÕES E DIRETÓRIOS
# ==========================================
def get_resource_path(relative_path):
    if hasattr(sys, '_MEIPASS'): return os.path.join(sys._MEIPASS, relative_path)
    return os.path.join(os.path.abspath("."), relative_path)

ffmpeg_exe = _DEPS.get("ffmpeg_exe", "ffmpeg")

_BEST_ENCODER_CACHE = None

def detect_best_encoder():
    """
    Autodetecta o melhor codificador H.264 disponível no sistema.
    Testa dinamicamente a presença de aceleração de hardware:
    1. NVIDIA NVENC (h264_nvenc) - Máxima performance
    2. Intel QSV (h264_qsv) - Excelente aceleração Intel
    3. libx264 com preset ultrafast - Fallback de CPU ultra-rápido
    """
    global _BEST_ENCODER_CACHE
    if _BEST_ENCODER_CACHE is not None:
        return _BEST_ENCODER_CACHE

    print("🔍 [HARDWARE DETECTION] Testando suporte a codificação por hardware no FFmpeg...")
    import subprocess
    import tempfile
    
    # 1. Testando NVIDIA NVENC
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            test_out = os.path.join(temp_dir, "test_nvenc.mp4")
            test_cmd = [
                ffmpeg_exe, "-y", "-f", "lavfi", "-i", "color=c=blue:s=320x240",
                "-t", "0.1", "-c:v", "h264_nvenc", test_out
            ]
            res = subprocess.run(test_cmd, capture_output=True, text=True, timeout=5)
            if res.returncode == 0 and os.path.exists(test_out):
                print("🚀 [HARDWARE ACCEL] DETECTADO: Placa de vídeo NVIDIA com suporte a NVENC ativo!")
                _BEST_ENCODER_CACHE = {
                    "encoder": "h264_nvenc",
                    "preset": "fast",
                    "pix_fmt": "yuv420p",
                    "args": []
                }
                return _BEST_ENCODER_CACHE
    except Exception:
        pass

    # 2. Testando Intel QSV
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            test_out = os.path.join(temp_dir, "test_qsv.mp4")
            test_cmd = [
                ffmpeg_exe, "-y", "-f", "lavfi", "-i", "color=c=blue:s=320x240",
                "-t", "0.1", "-c:v", "h264_qsv", "-pix_fmt", "nv12", test_out
            ]
            res = subprocess.run(test_cmd, capture_output=True, text=True, timeout=5)
            if res.returncode == 0 and os.path.exists(test_out):
                print("⚡ [HARDWARE ACCEL] DETECTADO: Aceleração Intel QSV (Quick Sync Video) ativa!")
                _BEST_ENCODER_CACHE = {
                    "encoder": "h264_qsv",
                    "preset": "medium",
                    "pix_fmt": "nv12",
                    "args": ["-b:v", "8M", "-maxrate:v", "12M", "-bufsize:v", "16M"]
                }
                return _BEST_ENCODER_CACHE
    except Exception:
        pass

    # 3. Fallback de Software CPU (libx264) com preset otimizado
    print("🐌 [HARDWARE ACCEL] Nenhuma aceleração de hardware ativa. Usando renderização por CPU com preset otimizado (ultrafast)...")
    _BEST_ENCODER_CACHE = {
        "encoder": "libx264",
        "preset": "ultrafast",
        "pix_fmt": "yuv420p",
        "args": []
    }
    return _BEST_ENCODER_CACHE

CLOUD_HUB_URL = os.getenv("CLOUD_HUB_URL", "https://dark-channel-factory.vercel.app")
WORKER_REGION = "North America"
ASSETS_CACHE = get_resource_path("assets_cache")
# Legenda longa um pouco mais abaixo (Derik 2026-12-19): MarginV
# menor = mais perto da borda inferior; 30 nao corta (outline/shadow).
LONG_SUBTITLE_MARGIN_V = 30
OUTPUT_DIR = get_resource_path("videos_finais")
os.makedirs(ASSETS_CACHE, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

PEXELS_KEY = os.getenv("PEXELS_API_KEY")
PIXABAY_KEY = os.getenv("PIXABAY_API_KEY")
JAMENDO_KEY = os.getenv("JAMENDO_CLIENT_ID")
FREESOUND_KEY = os.getenv("FREESOUND_API_KEY")

PREMIUM_CACHE_DIR = os.path.join(ASSETS_CACHE, "premium_cache")
AUDIO_CACHE_DIR = os.path.join(ASSETS_CACHE, "audio_cache")
os.makedirs(PREMIUM_CACHE_DIR, exist_ok=True)
os.makedirs(AUDIO_CACHE_DIR, exist_ok=True)

def fetch_background_music(mood):
    """Busca trilha sonora no Pixabay ou Jamendo baseada no mood do roteiro."""
    if mood in ["suspense", "horror"]:
        mood = "scary dark horror suspense cinematic tension impact"
    local_path = os.path.join(AUDIO_CACHE_DIR, f"music_{mood}.mp3")
    if os.path.exists(local_path): return local_path
    
    # 1. Tenta Pixabay (Preferencial do Usuário)
    if PIXABAY_KEY:
        try:
            url = f"https://pixabay.com/api/music/?key={PIXABAY_KEY}&q={urllib.parse.quote(mood)}&per_page=3"
            res = requests.get(url, timeout=10).json()
            if res.get('hits'):
                audio_url = res['hits'][0]['audio']
                r = requests.get(audio_url, timeout=20)
                with open(local_path, "wb") as f: f.write(r.content)
                print(f"🎵 [MUSIC] Fonte: Pixabay API (Mood: {mood})")
                return local_path
        except: pass

    # 2. Tenta Jamendo (Fallback)
    if JAMENDO_KEY:
        try:
            url = f"https://api.jamendo.com/v3.0/tracks/?client_id={JAMENDO_KEY}&format=json&limit=1&fuzzytags={mood}&speed=medium"
            res = requests.get(url, timeout=10).json()
            if res.get('results'):
                audio_url = res['results'][0]['audio']
                r = requests.get(audio_url, timeout=20)
                with open(local_path, "wb") as f: f.write(r.content)
                print(f"🎵 [MUSIC] Fonte: Jamendo API (Mood: {mood})")
                return local_path
        except: pass
        
    return None

def fetch_sfx(cue):
    """Busca efeitos sonoros no Freesound baseada na deixa do roteiro."""
    if not FREESOUND_KEY or cue == "none": return None
    local_path = os.path.join(AUDIO_CACHE_DIR, f"sfx_{cue}.mp3")
    if os.path.exists(local_path): return local_path
    
    try:
        url = f"https://freesound.org/apiv2/search/text/?query={cue}&token={FREESOUND_KEY}&fields=id,previews&page_size=1"
        res = requests.get(url, timeout=10).json()
        if res.get('results'):
            audio_url = res['results'][0]['previews']['preview-hq-mp3']
            r = requests.get(audio_url, timeout=20)
            with open(local_path, "wb") as f: f.write(r.content)
            return local_path
    except: pass
    return None

def fetch_public_internet_video(query):
    """Busca vídeos públicos e livres (Creative Commons) no Wikimedia Commons para termos e pessoas famosas."""
    headers = {
        "User-Agent": "DarkChannelFactoryBot/1.0 (contact@canaldarkdjm.com) Python-Requests/2.0"
    }
    import urllib.parse
    import requests
    
    print(f"🎬 [INTERNET VIDEO] Buscando vídeo público livre na internet para: '{query}'...")
    # Wikimedia Commons API com gerador de busca filtrando por tipo de arquivo de vídeo
    url_commons = f"https://commons.wikimedia.org/w/api.php?action=query&generator=search&gsrsearch={urllib.parse.quote(query + ' filetype:video')}&gsrnamespace=6&prop=imageinfo&iiprop=url&format=json"
    
    try:
        r = requests.get(url_commons, headers=headers, timeout=12)
        if r.status_code == 200:
            data = r.json()
            pages = data.get("query", {}).get("pages", {})
            for page_id in pages:
                info = pages[page_id].get("imageinfo", [])
                if info:
                    direct_url = info[0].get("url")
                    if direct_url:
                        # Confere se a URL possui extensão de vídeo suportada
                        lower_url = direct_url.lower()
                        if any(ext in lower_url for ext in [".mp4", ".webm", ".ogv", ".mov"]):
                            print(f"   ✅ [INTERNET VIDEO] Vídeo público encontrado! URL: {direct_url}")
                            return direct_url
    except Exception as e:
        print(f"   ⚠️ [INTERNET VIDEO] Falha na busca do Commons: {e}")
        
    # Fallback 2: Busca sem filtro de tipo rígido, mas validando a extensão da URL de mídia
    url_commons_fallback = f"https://commons.wikimedia.org/w/api.php?action=query&generator=search&gsrsearch={urllib.parse.quote(query)}&gsrnamespace=6&prop=imageinfo&iiprop=url&format=json"
    try:
        r = requests.get(url_commons_fallback, headers=headers, timeout=12)
        if r.status_code == 200:
            data = r.json()
            pages = data.get("query", {}).get("pages", {})
            for page_id in pages:
                info = pages[page_id].get("imageinfo", [])
                if info:
                    direct_url = info[0].get("url")
                    if direct_url:
                        lower_url = direct_url.lower()
                        if any(ext in lower_url for ext in [".webm", ".ogv", ".mp4", ".mov"]):
                            print(f"   ✅ [INTERNET VIDEO FALLBACK] Vídeo público encontrado! URL: {direct_url}")
                            return direct_url
    except Exception as e:
        pass
        
    return None

def fetch_wiki_image(entity_name):
    """Busca imagens reais e públicas na Wikipedia/Commons para entidades específicas (Marcas, Pessoas, F1)."""
    headers = {
        "User-Agent": "DarkChannelFactoryBot/1.0 (contact@canaldarkdjm.com) Python-Requests/2.0"
    }
    import requests
    import urllib.parse
    print(f"🏛️ [WIKI] Buscando imagem real para: {entity_name}...")
    
    # 1. Busca Direta com Title Case e redirects
    entity_title = entity_name.title()
    entity_title = entity_title.replace("F1", "F1").replace("Gp", "GP")
    
    url_direct = f"https://en.wikipedia.org/w/api.php?action=query&titles={urllib.parse.quote(entity_title)}&prop=pageimages&format=json&pithumbsize=1280&redirects=1"
    try:
        r = requests.get(url_direct, headers=headers, timeout=5)
        if r.status_code == 200:
            pages = r.json().get("query", {}).get("pages", {})
            for page_id in pages:
                if page_id != "-1":
                    thumb = pages[page_id].get("thumbnail", {}).get("source")
                    if thumb:
                        print(f"✅ [WIKI DIRECT] Encontrada imagem direta para {entity_title}: {thumb}")
                        return thumb
    except Exception as e:
        pass
        
    # 2. Busca de texto (Search API) para achar o artigo mais relevante e obter a pageimage dele
    url_search = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={urllib.parse.quote(entity_name)}&utf8=&format=json"
    try:
        r = requests.get(url_search, headers=headers, timeout=5)
        if r.status_code == 200:
            search_results = r.json().get("query", {}).get("search", [])
            if search_results:
                best_title = search_results[0].get("title")
                url_img = f"https://en.wikipedia.org/w/api.php?action=query&titles={urllib.parse.quote(best_title)}&prop=pageimages&format=json&pithumbsize=1280&redirects=1"
                r2 = requests.get(url_img, headers=headers, timeout=5)
                if r2.status_code == 200:
                    pages = r2.json().get("query", {}).get("pages", {})
                    for page_id in pages:
                        thumb = pages[page_id].get("thumbnail", {}).get("source")
                        if thumb:
                            print(f"✅ [WIKI SEARCH] Encontrada imagem para '{best_title}': {thumb}")
                            return thumb
    except Exception as e:
        pass
        
    # 3. Fallback Final: Busca direta na WIKIMEDIA COMMONS
    url_commons = f"https://commons.wikimedia.org/w/api.php?action=query&generator=search&gsrsearch={urllib.parse.quote(entity_name)}&gsrnamespace=6&prop=imageinfo&iiprop=url&iiurlwidth=1280&format=json"
    try:
        r = requests.get(url_commons, headers=headers, timeout=5)
        if r.status_code == 200:
            data = r.json()
            pages = data.get("query", {}).get("pages", {})
            for page_id in pages:
                info = pages[page_id].get("imageinfo", [])
                if info:
                    thumb_url = info[0].get("thumburl")
                    if thumb_url:
                        print(f"✅ [WIKI COMMONS THUMB] Encontrada imagem no Commons: {thumb_url}")
                        return thumb_url
                    direct_url = info[0].get("url")
                    if direct_url:
                        print(f"✅ [WIKI COMMONS DIRECT] Encontrada imagem no Commons: {direct_url}")
                        return direct_url
    except Exception as e:
        print(f"⚠️ [WIKI COMMONS] Erro na busca do Commons: {e}")
        
    return None

def generate_pollinations_image(prompt, output_path):
    """Gera uma ilustração cyberpunk de altíssima qualidade via Pollinations.ai (gratuito e sem cota)."""
    import urllib.parse
    import requests
    import random
    
    print(f"🎨 [POLLINATIONS] Gerando imagem artística de IA para prompt: '{prompt}'...")
    try:
        # Enriquecer o prompt com estilo cyberpunk/cinematic de elite para Wow factor
        enriched_prompt = f"cinematic dark theme style illustration of {prompt}, technical details, neon cyan and purple accents, high contrast, clean vector render, 8k resolution, trending on artstation"
        url = f"https://image.pollinations.ai/prompt/{urllib.parse.quote(enriched_prompt)}?width=1280&height=720&nologo=true&seed={random.randint(1, 999999)}"
        
        r = requests.get(url, timeout=25)
        if r.status_code == 200 and len(r.content) > 15000:
            with open(output_path, "wb") as f:
                f.write(r.content)
            print(f"   ✅ [POLLINATIONS] Imagem gerada com sucesso! Tamanho: {len(r.content)/1024:.1f}KB")
            return True
    except Exception as e:
        print(f"   ⚠️ [POLLINATIONS] Falha ao gerar imagem: {e}")
    return False

def generate_code_image(output_path, code_idx=0, is_short=False):
    from PIL import Image, ImageDraw, ImageFont
    import os
    w, h = (720, 1280) if is_short else (1280, 720)
    img = Image.new("RGBA", (w, h), color=(34, 28, 62, 255))
    draw = ImageDraw.Draw(img)
    
    # Grade sutil
    grid_color = (25, 20, 45, 50)
    grid_size = 40
    for x in range(0, w, grid_size):
        draw.line([(x, 0), (x, h)], fill=grid_color, width=1)
    for y in range(0, h, grid_size):
        draw.line([(0, y), (w, y)], fill=grid_color, width=1)
        
    # Barra superior editor
    bar_h = 40
    draw.rectangle([(0, 0), (w, bar_h)], fill=(44, 36, 78, 255))
    draw.ellipse([(15, 13), (27, 25)], fill=(255, 95, 87, 255))
    draw.ellipse([(35, 13), (47, 25)], fill=(254, 188, 46, 255))
    draw.ellipse([(55, 13), (67, 25)], fill=(40, 200, 64, 255))
    
    titles = [
        "f1_telemetry_pipeline.py",
        "pneu_degradation_predictor.py",
        "pitstop_strategy_optimization.py",
        "overtake_probability_montecarlo.py"
    ]
    code_variants = [
        [
            "import fastf1",
            "import pandas as pd",
            "from sklearn.ensemble import RandomForestClassifier",
            "",
            "# 1. Initialize F1 telemetry API",
            "session = fastf1.get_session(2026, 'Monaco', 'Q')",
            "session.load()",
            "",
            "# 2. Feature Engineering: Speed Delta",
            "telemetry = session.laps.pick_fastest().get_telemetry()",
            "telemetry['accel'] = telemetry['Speed'].diff()",
            "",
            "# 3. Predict Acceleration using RandomForest",
            "model = RandomForestClassifier(n_estimators=100)",
            "X = telemetry[['Speed', 'Throttle', 'Brake']]",
            "y = telemetry['accel'] > 0",
            "model.fit(X, y)",
            "",
            "print('F1 Telemetry Integration: SUCCESS')"
        ],
        [
            "import numpy as np",
            "import tensorflow as tf",
            "from keras.models import Sequential",
            "",
            "# 1. Load tyre compound degradation data",
            "tyres = ['Soft', 'Medium', 'Hard']",
            "track_temp = 42.5 # Celsius degree",
            "",
            "# 2. Multi-layer Neural Network degradation prediction",
            "model = Sequential([",
            "    tf.keras.layers.Dense(64, activation='relu', input_shape=(4,)),",
            "    tf.keras.layers.Dense(32, activation='relu'),",
            "    tf.keras.layers.Dense(3, activation='softmax')",
            "])",
            "model.compile(optimizer='adam', loss='categorical_crossentropy')",
            "",
            "# 3. Predict degradation probability",
            "state = np.array([[track_temp, 12, 1.18, 0.95]]) # lap, G-force, wear",
            "degrad_prob = model.predict(state)",
            "print(f'Tyre wear probability (S, M, H): {degrad_prob}')"
        ],
        [
            "import scipy.optimize as opt",
            "import numpy as np",
            "",
            "# 1. Pitstop strategy dynamic programming solver",
            "def pitstop_cost_function(x, lap_time_loss, wear_rate):",
            "    laps_on_tyre = x[0]",
            "    wear_penalty = wear_rate * (laps_on_tyre ** 1.8)",
            "    return lap_time_loss + wear_penalty",
            "",
            "# 2. Linear constraints & bounds for 2026 Season",
            "bounds = [(10, 35)] # Minimum 10, maximum 35 laps per stint",
            "initial_guess = [20]",
            "",
            "# 3. Run SLSQP optimization",
            "result = opt.minimize(pitstop_cost_function, initial_guess,",
            "                      args=(23.5, 0.085), bounds=bounds)",
            "",
            "best_lap_to_pit = int(np.round(result.x[0]))",
            "print(f'Optimal lap for strategy pitstop: {best_lap_to_pit}')"
        ],
        [
            "import random",
            "",
            "# 1. Monte Carlo overtake simulation based on DRS and slipstream",
            "def simulate_overtake(drs_active, slipstream_coeff, gap_ms):",
            "    success_count = 0",
            "    simulations = 5000",
            "    ",
            "    for _ in range(simulations):",
            "        random_factor = random.normalvariate(0, 1.0)",
            "        overtake_index = (slipstream_coeff * 2.5) + (1.8 if drs_active else 0.0) - (gap_ms / 150.0) + random_factor",
            "        if overtake_index > 3.0:",
            "            success_count += 1",
            "            ",
            "    return success_count / simulations",
            "",
            "# 2. Overtaking probability at Silverstone Sector 3",
            "prob = simulate_overtake(drs_active=True, slipstream_coeff=1.2, gap_ms=180.0)",
            "print(f'Monte Carlo overtake success probability: {prob * 100:.2f}%')"
        ]
    ]
    
    title = titles[code_idx % len(titles)]
    code_lines = code_variants[code_idx % len(code_variants)]
    
    font_title = None
    for path in ["C:\\Windows\\Fonts\\consolab.ttf", "C:\\Windows\\Fonts\\consola.ttf", "arial.ttf"]:
        if os.path.exists(path):
            try:
                font_title = ImageFont.truetype(path, 14)
                break
            except: pass
    if not font_title:
        font_title = ImageFont.load_default()
        
    draw.text((85, 11), title, fill=(150, 140, 180, 255), font=font_title)
    
    font_code = None
    for path in ["C:\\Windows\\Fonts\\consolab.ttf", "C:\\Windows\\Fonts\\consola.ttf", "arial.ttf"]:
        if os.path.exists(path):
            try:
                font_code = ImageFont.truetype(path, 20 if not is_short else 15)
                break
            except: pass
    if not font_code:
        font_code = ImageFont.load_default()
        
    colors = {
        "keyword": (255, 121, 198, 255),  # Rosa
        "comment": (98, 114, 164, 255),  # Roxo acinzentado
        "string": (241, 250, 140, 255),   # Amarelo
        "import": (139, 233, 253, 255),   # Ciano
        "default": (248, 248, 242, 255),  # Branco
        "number": (189, 147, 249, 255)   # Roxo
    }
    
    start_y = 60
    for idx, line in enumerate(code_lines):
        line_y = start_y + idx * (28 if not is_short else 22)
        words = line.split(" ")
        draw_x = 30
        
        if line.strip().startswith("#"):
            draw.text((draw_x, line_y), line, fill=colors["comment"], font=font_code)
            continue
            
        for word in words:
            if not word:
                draw_x += 10
                continue
                
            clean_word = word.replace("(", "").replace(")", "").replace("[", "").replace("]", "").replace("'", "").replace('"', '').replace(",", "")
            
            w_color = colors["default"]
            if clean_word in ["import", "from", "as", "class", "def", "return", "if", "for", "in", "and", "or", "not"]:
                w_color = colors["keyword"]
            elif clean_word.isdigit():
                w_color = colors["number"]
            elif "'" in word or '"' in word:
                w_color = colors["string"]
            elif clean_word in ["fastf1", "pd", "RandomForestClassifier", "print", "telemetry", "model", "session", "X", "y", "np", "tf", "Sequential", "opt", "random"]:
                w_color = colors["import"]
                
            draw.text((draw_x, line_y), word + " ", fill=w_color, font=font_code)
            try:
                word_w = draw.textlength(word + " ", font=font_code)
            except AttributeError:
                word_w = len(word + " ") * (12 if not is_short else 9)
            draw_x += word_w
            
    img.save(output_path, "PNG")
    print(f"✅ [PIL] Code image generated programmatically: {output_path}")

def generate_flowchart_image(output_path, flow_idx=0, is_short=False):
    from PIL import Image, ImageDraw, ImageFont
    import os
    w, h = (720, 1280) if is_short else (1280, 720)
    img = Image.new("RGBA", (w, h), color=(34, 28, 62, 255))
    draw = ImageDraw.Draw(img)
    
    # Grade de fundo
    grid_color = (25, 20, 45, 50)
    grid_size = 40
    for x in range(0, w, grid_size):
        draw.line([(x, 0), (x, h)], fill=grid_color, width=1)
    for y in range(0, h, grid_size):
        draw.line([(0, y), (w, y)], fill=grid_color, width=1)
        
    # Barra superior
    bar_h = 40
    draw.rectangle([(0, 0), (w, bar_h)], fill=(44, 36, 78, 255))
    draw.ellipse([(15, 13), (27, 25)], fill=(255, 95, 87, 255))
    draw.ellipse([(35, 13), (47, 25)], fill=(254, 188, 46, 255))
    draw.ellipse([(55, 13), (67, 25)], fill=(40, 200, 64, 255))
    
    flow_titles = [
        "f1_realtime_flowchart.drawio",
        "pitstop_optimization_flowchart.drawio",
        "betting_arbitrage_flowchart.drawio"
    ]
    flow_variants = [
        [
            {"title": "F1 LIVE TELEMETRY API", "desc": "Ingests real-time speed & RPM", "color": (139, 92, 246, 255)},
            {"title": "DATA PREPROCESSING ENGINE", "desc": "Pre-processes telemetry delta", "color": (59, 130, 246, 255)},
            {"title": "AI PREDICTIVE MODEL", "desc": "Predicts live lap acceleration", "color": (236, 72, 153, 255)},
            {"title": "AUTOMATED TRIGGER QUEUE", "desc": "Triggers execution events", "color": (16, 185, 129, 255)}
        ],
        [
            {"title": "TRACK CONDITIONS MONITOR", "desc": "Real-time wet/dry track friction", "color": (59, 130, 246, 255)},
            {"title": "TYRE DEGRADATION MODEL", "desc": "Calculates compound soft/hard friction", "color": (236, 72, 153, 255)},
            {"title": "SLSQP DYNAMIC SOLVER", "desc": "Finds the mathematical optimal box lap", "color": (139, 92, 246, 255)},
            {"title": "PITSTOP EXECUTION DECISION", "desc": "Pushes stint update to garage", "color": (16, 185, 129, 255)}
        ],
        [
            {"title": "F1 ODDS SCRAPING ENGINE", "desc": "Scrapes dynamic betting bookmakers", "color": (139, 92, 246, 255)},
            {"title": "BETTING ARBITRAGE ALGORITHM", "desc": "Locates positive EV arbitrage bets", "color": (59, 130, 246, 255)},
            {"title": "NEURAL RISK ASSESSMENT", "desc": "Minimizes standard capital exposure", "color": (236, 72, 153, 255)},
            {"title": "AUTO BANKING TRANS", "desc": "Locks arbitrage returns instantly", "color": (16, 185, 129, 255)}
        ]
    ]
    
    title = flow_titles[flow_idx % len(flow_titles)]
    steps = flow_variants[flow_idx % len(flow_variants)]
    
    font_title = None
    for path in ["C:\\Windows\\Fonts\\consolab.ttf", "arial.ttf"]:
        if os.path.exists(path):
            try:
                font_title = ImageFont.truetype(path, 14)
                break
            except: pass
    if not font_title:
        font_title = ImageFont.load_default()
        
    draw.text((85, 11), title, fill=(150, 140, 180, 255), font=font_title)
    
    font_step_title = None
    font_step_desc = None
    for path in ["C:\\Windows\\Fonts\\consolab.ttf", "arial.ttf"]:
        if os.path.exists(path):
            try:
                font_step_title = ImageFont.truetype(path, 18 if not is_short else 14)
                font_step_desc = ImageFont.truetype(path, 13 if not is_short else 10)
                break
            except: pass
    if not font_step_title:
        font_step_title = ImageFont.load_default()
        font_step_desc = ImageFont.load_default()
        
    box_w = 380 if not is_short else 280
    box_h = 80 if not is_short else 65
    
    start_y = 80
    gap = 75 if not is_short else 130
    
    for idx, step in enumerate(steps):
        box_x = (w - box_w) // 2
        box_y = start_y + idx * (box_h + gap)
        
        draw.rectangle([(box_x, box_y), (box_x + box_w, box_y + box_h)], fill=(52, 44, 92, 220), outline=step["color"], width=3)
        draw.rectangle([(box_x - 1, box_y - 1), (box_x + box_w + 1, box_y + box_h + 1)], fill=None, outline=(*step["color"][:3], 100), width=1)
        
        draw.text((box_x + 15, box_y + 15), step["title"], fill=(255, 255, 255, 255), font=font_step_title)
        draw.text((box_x + 15, box_y + (45 if not is_short else 38)), step["desc"], fill=(180, 180, 210, 255), font=font_step_desc)
        
        if idx < len(steps) - 1:
            arrow_x = w // 2
            arrow_y_start = box_y + box_h
            arrow_y_end = arrow_y_start + gap
            draw.line([(arrow_x, arrow_y_start), (arrow_x, arrow_y_end)], fill=(120, 110, 150, 255), width=3)
            draw.polygon([
                (arrow_x - 8, arrow_y_end - 12),
                (arrow_x + 8, arrow_y_end - 12),
                (arrow_x, arrow_y_end)
            ], fill=(120, 110, 150, 255))
            
    img.save(output_path, "PNG")
    print(f"✅ [PIL] Flowchart generated programmatically: {output_path}")

def fetch_brand_logo(brand_name):
    """Busca o logo oficial de uma marca via Clearbit API (Gratuito)."""
    # Tenta prever o domínio para a Clearbit
    domains = {
        "blackrock": "blackrock.com",
        "jpmorgan": "jpmorganchase.com",
        "chase": "chase.com",
        "apple": "apple.com",
        "google": "google.com",
        "tesla": "tesla.com",
        "amazon": "amazon.com",
        "nvidia": "nvidia.com",
        "microsoft": "microsoft.com",
        "goldman sachs": "goldmansachs.com"
    }
    domain = domains.get(brand_name.lower())
    if domain:
        return f"https://logo.clearbit.com/{domain}"
    return None

def fetch_premium_broll(keyword, used_files=None):
    if used_files is None: used_files = set()
    import re
    import hashlib
    # 0. Limpeza e Extração de Palavras-Chave (Stop words expandidas)
    clean_keyword = re.sub(r'[^\w\s]', '', keyword.lower())
    
    # [NOVO] GERADOR PROGRAMÁTICO DE CÓDIGOS E FLUXOGRAMAS (PILLOW)
    tech_code_terms = ["code", "python", "script", "algorithm", "source code", "código", "program", "programação"]
    tech_flow_terms = ["flowchart", "diagram", "architecture", "diagrama", "fluxograma", "structure", "pipeline", "database", "telemetry"]
    
    is_code = any(term in clean_keyword for term in tech_code_terms)
    is_flow = any(term in clean_keyword for term in tech_flow_terms)
    
    if is_code or is_flow:
        safe_id = hashlib.md5(clean_keyword.encode()).hexdigest()[:12]
        img_name = f"tech_code_{safe_id}.png" if is_code else f"tech_flow_{safe_id}.png"
        local_path = os.path.join(ASSETS_CACHE, img_name)
        if not os.path.exists(local_path):
            is_short_img = "vertical" in clean_keyword or "short" in clean_keyword
            val_idx = int(safe_id, 16)
            if is_code:
                generate_code_image(local_path, code_idx=val_idx, is_short=is_short_img)
            else:
                generate_flowchart_image(local_path, flow_idx=val_idx, is_short=is_short_img)
        return local_path

    words = clean_keyword.split()
    
    # Palavras que não agregam valor à busca de imagem/vídeo
    stop_words = {
        "a", "an", "the", "and", "or", "but", "of", "with", "in", "on", "at", "to", "from", 
        "showing", "shows", "shown", "then", "cuts", "where", "highly", "detailed", "visual", 
        "query", "style", "cinematic", "4k", "8k", "ultra", "hd", "high", "resolution", 
        "background", "concept", "illustration", "animation", "footage", "stock", "video",
        "extreme", "close", "up", "wide", "shot", "angle", "view", "top", "bottom", "side",
        "looking", "at", "facing", "towards", "around"
    }
    
    important_words = [w for w in words if w not in stop_words and len(w) > 2]
    
    # 1. Busca no Cache Premium (Match por palavras-chave)
    best_match = None
    best_score = 0
    
    # [NOVO] DETECÇÃO DE ENTIDADES (Marcas, Empresas, F1 e Bilionários)
    # Se a keyword contém uma entidade famosa, tentamos buscar a imagem real primeiro!
    entities_to_watch = [
        "wall street", "white house", "stock market", "new york stock exchange", "pentagon", "nasa", "united nations",
        "scuderia ferrari", "red bull racing", "mercedes amg f1", "aston martin f1",
        "lewis hamilton", "max verstappen", "charles leclerc", "lando norris", "george russell",
        "oscar piastri", "carlos sainz", "fernando alonso", "sergio perez",
        "formula 1", "formula one", "grand prix", "silverstone", "monaco", "interlagos",
        "blackrock", "jpmorgan", "goldman sachs", "nvidia", "tesla", "apple", "google", "microsoft", "amazon", "chase",
        "elon musk", "jeff bezos", "bill gates", "mark zuckerberg", "warren buffett", "bernard arnault", "larry page", 
        "sergey brin", "larry ellison", "steve jobs", "sam altman", "jensen huang", "vitalik buterin", "f1", "ferrari", "red bull",
        "donald trump", "joe biden", "barack obama", "vladimir putin", "taylor swift", "mrbeast"
    ]
    detected_entity = next((e for e in entities_to_watch if e in clean_keyword), None)
    
    if detected_entity:
        print(f"🎯 [ENTITY] Entidade detectada: {detected_entity.upper()}. Buscando ativos reais...")
        
        # Prioridade 0: Vídeos Públicos da Internet (Wikimedia Commons)
        public_video_url = fetch_public_internet_video(detected_entity)
        if public_video_url:
            print(f"✅ [ENTITY] Vídeo público de internet encontrado: {public_video_url}")
            safe_id = hashlib.md5(public_video_url.encode()).hexdigest()[:12]
            
            # Detecta a extensão do vídeo original
            asset_ext = ".mp4"
            lower_url = public_video_url.lower()
            if ".webm" in lower_url: asset_ext = ".webm"
            elif ".ogv" in lower_url: asset_ext = ".ogv"
            elif ".mov" in lower_url: asset_ext = ".mov"
            
            local_path = os.path.join(ASSETS_CACHE, f"entity_vid_{safe_id}{asset_ext}")
            if not os.path.exists(local_path):
                try:
                    download_headers = {
                        "User-Agent": "DarkChannelFactoryBot/1.0 (contact@canaldarkdjm.com) Python-Requests/2.0"
                    }
                    r = requests.get(public_video_url, headers=download_headers, timeout=45)
                    r.raise_for_status()
                    with open(local_path, "wb") as f: f.write(r.content)
                    return local_path
                except Exception as e:
                    print(f"⚠️ [ENTITY] Falha ao baixar vídeo público {public_video_url}: {e}")
                    if os.path.exists(local_path):
                        try: os.remove(local_path)
                        except: pass
            else:
                return local_path
                
        # Prioridade 1: Wikipedia (Fotos Reais de Pessoas ou Sedes)
        entity_url = fetch_wiki_image(detected_entity)
        if entity_url:
            print(f"✅ [ENTITY] Imagem real encontrada via Wiki: {entity_url}")
            safe_id = hashlib.md5(entity_url.encode()).hexdigest()[:12]
            local_path = os.path.join(ASSETS_CACHE, f"entity_{safe_id}.jpg")
            if not os.path.exists(local_path):
                try:
                    download_headers = {
                        "User-Agent": "DarkChannelFactoryBot/1.0 (contact@canaldarkdjm.com) Python-Requests/2.0"
                    }
                    r = requests.get(entity_url, headers=download_headers, timeout=15)
                    r.raise_for_status()
                    with open(local_path, "wb") as f: f.write(r.content)
                    return local_path
                except Exception as e:
                    print(f"⚠️ [ENTITY] Falha ao baixar imagem Wiki {entity_url}: {e}")
                    if os.path.exists(local_path):
                        try: os.remove(local_path)
                        except: pass
            else:
                return local_path
        # Prioridade 2: Logo (Apenas para Marcas, se Wiki falhar)
        logo_url = fetch_brand_logo(detected_entity)
        if logo_url:
            print(f"🎨 [ENTITY] Logo oficial encontrado: {logo_url}")
            safe_id = hashlib.md5(logo_url.encode()).hexdigest()[:12]
            local_path = os.path.join(ASSETS_CACHE, f"logo_{safe_id}.png")
            if not os.path.exists(local_path):
                try:
                    download_headers = {
                        "User-Agent": "DarkChannelFactoryBot/1.0 (contact@canaldarkdjm.com) Python-Requests/2.0"
                    }
                    r = requests.get(logo_url, headers=download_headers, timeout=15)
                    r.raise_for_status()
                    with open(local_path, "wb") as f: f.write(r.content)
                    return local_path
                except Exception as e:
                    print(f"⚠️ [ENTITY] Falha ao baixar logo de {logo_url}: {e}")
                    if os.path.exists(local_path):
                        try: os.remove(local_path)
                        except: pass
            else:
                return local_path
    
    if os.path.exists(PREMIUM_CACHE_DIR):
        for filename in os.listdir(PREMIUM_CACHE_DIR):
            if filename.endswith(".mp4"):
                full_p = os.path.join(PREMIUM_CACHE_DIR, filename)
                if full_p in used_files: continue
                
                file_words = set(re.sub(r'[^\w\s]', ' ', filename.lower().replace(".mp4", "")).split())
                score = len(set(important_words).intersection(file_words))
                if score > best_score:
                    best_score = score
                    best_match = full_p
                    
    # Se encontrou pelo menos 2 palavras importantes em comum, usa do cache!
    if best_score >= 2 and best_match:
        print(f"⚡ [CACHE INTELIGENTE] Match: '{os.path.basename(best_match)}' (score: {best_score})")
        used_files.add(best_match)
        return best_match

    # Simplificar keyword para as APIs web (mais palavras para ser preciso, mas filtradas)
    base_query = " ".join(important_words[:7]) if important_words else "artificial intelligence technology"
    api_query = f"{base_query} bright 4k modern"
    
    safe_id = hashlib.md5(api_query.encode()).hexdigest()[:12]
    
    # [FIX] Verifica se já existe o arquivo exato no cache com qualquer das extensões válidas (.mp4, .jpg, .png, .jpeg)
    for ext_candidate in [".mp4", ".jpg", ".png", ".jpeg"]:
        local_path_candidate = os.path.join(ASSETS_CACHE, f"asset_{safe_id}{ext_candidate}")
        if os.path.exists(local_path_candidate) and local_path_candidate not in used_files:
            used_files.add(local_path_candidate)
            return local_path_candidate
            
    # Variável padrão local_path
    local_path = os.path.join(ASSETS_CACHE, f"asset_{safe_id}.mp4")
    
    # 1.1 NOVO: Busca Semântica no Cache Local (Se o arquivo exato não existe, procura por similaridade)
    # Isso evita chamadas desnecessárias à API e resolve o problema de 'Black Screen' se a internet falhar
    import glob
    print(f"🔍 [CACHE] Procurando similaridade local para: '{api_query}'...")
    all_cached = []
    for ext_glob in ["*.mp4", "*.jpg", "*.png", "*.jpeg"]:
        all_cached.extend(glob.glob(os.path.join(ASSETS_CACHE, ext_glob)))
        
    best_cache_match = None
    max_hits = 0
    for cached_file in all_cached[:500]: # Limita a 500 arquivos para performance
        if cached_file in used_files: continue
        filename = os.path.basename(cached_file).lower()
        hits = sum(1 for word in important_words if word in filename)
        if hits > max_hits:
            max_hits = hits
            best_cache_match = cached_file
    
    if max_hits >= 2: # Se bater 2+ palavras, aproveita o cache!
        # [FIX] Rename file if it exceeds 100 characters to prevent WinError 206 (MAX_PATH limit)
        if len(os.path.basename(best_cache_match)) > 100:
            try:
                new_name = f"asset_sem_{hashlib.md5(os.path.basename(best_cache_match).encode()).hexdigest()[:12]}.mp4"
                new_path = os.path.join(ASSETS_CACHE, new_name)
                os.rename(best_cache_match, new_path)
                best_cache_match = new_path
            except Exception:
                pass
                
        print(f"✅ [CACHE SEMÂNTICO] Reaproveitando: {os.path.basename(best_cache_match)} (Score: {max_hits})")
        used_files.add(best_cache_match)
        return best_cache_match

    print(f"🌐 [WEB] Buscando B-Roll API para: '{api_query}'...")
    asset_url = None
    source_name = None
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

    # 1. Pexels (Prioridade - Melhores Resultados)
    def try_pexels(q):
        try:
            # Pede 15 vídeos e escolhe um aleatório para evitar repetição massiva
            res_raw = requests.get(f"https://api.pexels.com/videos/search?query={urllib.parse.quote(q)}&per_page=15", 
                                   headers={"Authorization": PEXELS_KEY}, timeout=15)
            if res_raw.status_code == 200:
                res = res_raw.json()
                if res.get('videos'):
                    random.shuffle(res['videos']) # Aleatoriedade
                    for video in res['videos']:
                        link = video['video_files'][0]['link']
                        # Como não sabemos o path final ainda, guardamos o link original para conferir depois se quiser
                        # Mas por agora, apenas retornamos o primeiro aleatório
                        return link
            else:
                print(f"⚠️ [PEXELS] Erro HTTP {res_raw.status_code}")
        except Exception as e: 
            print(f"⚠️ [PEXELS] Falha na conexão: {e}")
        return None

    # 2. Pixabay
    def try_pixabay(q):
        try:
            # Pede 10 vídeos
            res_raw = requests.get(f"https://pixabay.com/api/videos/?key={PIXABAY_KEY}&q={urllib.parse.quote(q)}&per_page=10", timeout=15)
            if res_raw.status_code == 200:
                res = res_raw.json()
                if res.get('hits'):
                    random.shuffle(res['hits'])
                    return res['hits'][0]['videos']['medium']['url']
            else:
                print(f"⚠️ [PIXABAY] Erro HTTP {res_raw.status_code}")
        except Exception as e: 
            print(f"⚠️ [PIXABAY] Falha na conexão: {e}")
        return None

    # 3. Busca Aberta Wikipedia/Wikimedia
    def try_wikimedia(q):
        try:
            import urllib.parse
            res_raw = requests.get(f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={urllib.parse.quote(q)}&utf8=&format=json", timeout=10)
            if res_raw.status_code == 200:
                pages = res_raw.json().get("query", {}).get("search", [])
                for p in pages[:3]:
                    img = fetch_wiki_image(p["title"])
                    if img: return img
        except: pass
        return None

    if not asset_url:
        asset_url = try_pexels(api_query)
        if asset_url: source_name = "Pexels API"
        
    if not asset_url:
        asset_url = try_pixabay(api_query)
        if asset_url: source_name = "Pixabay API"
        
    if not asset_url:
        asset_url = try_wikimedia(api_query)
        if asset_url: source_name = "Wikimedia API"
        
    # FALLBACK DE BUSCA: Se a frase inteira falhou, tenta palavras importantes e termos de segurança
    if not asset_url:
        # Filtra palavras que não são úteis para busca (Stop words expandidas EN/PT)
        blacklist = {
            "from", "your", "over", "into", "across", "with", "shows", "shown", "where", "this", "that", "these", "those",
            "pelo", "pela", "pelos", "pelas", "numa", "num", "como", "para", "com", "uma", "uns", "umas", "mais", "menos",
            "sobre", "entre", "através", "esta", "este", "isto", "isso", "aquilo", "cada", "tudo", "todo", "toda"
        }
        # Filtra palavras curtas e stop-words
        valid_keywords = [w for w in important_words if len(w) >= 4 and w.lower() not in blacklist]
        
        # Se não sobrou nada, tenta palavras curtas mas que não estejam na blacklist
        if not valid_keywords:
            valid_keywords = [w for w in important_words if w.lower() not in blacklist and len(w) > 2]

        fallback_q = valid_keywords[0] if valid_keywords else (important_words[0] if important_words else "tech")
        print(f"🔄 Buscando com termo filtrado: '{fallback_q}'...")
        asset_url = try_pexels(fallback_q) or try_pixabay(fallback_q)
        
        # NOVO: Último recurso de vídeo — Termos de Segurança do Nicho
        if not asset_url:
            niche_fallbacks = ["technology", "innovation", "digital art", "abstract tech", "cyberpunk city", "artificial intelligence"]
            safe_q = random.choice(niche_fallbacks)
            print(f"🆘 [ULTRA FALLBACK] Tentando termo de segurança: '{safe_q}'")
            asset_url = try_pexels(safe_q) or try_pixabay(safe_q)
            
        if asset_url: source_name = "Fallback Filtrado/Segurança"

    if asset_url:
        # [FIX] Determina a extensão correta baseada no tipo real de arquivo
        asset_ext = ".mp4"
        lower_url = asset_url.lower()
        if any(e in lower_url for e in [".jpg", ".jpeg", ".webp"]):
            asset_ext = ".jpg"
        elif ".png" in lower_url:
            asset_ext = ".png"
            
        local_path = os.path.join(ASSETS_CACHE, f"asset_{safe_id}{asset_ext}")
        
        try:
            print(f"✅ [B-ROLL] Fonte: {source_name} | Baixando ({asset_ext})...")
            # Pexels pode ser lento. Aumentando o timeout para 60s.
            r = requests.get(asset_url, stream=True, headers=headers, timeout=60)
            if r.status_code == 200:
                with open(local_path, 'wb') as f:
                    for chunk in r.iter_content(chunk_size=1024*1024):
                        if chunk: f.write(chunk)
                
                # Validação pós-download: arquivos menores que 10KB são certamente HTML de erro ou vazios
                if os.path.exists(local_path):
                    file_size = os.path.getsize(local_path)
                    if file_size < 10240:
                        print(f"⚠️ [B-ROLL WARNING] Arquivo baixado muito pequeno ({file_size} bytes). Provavelmente corrompido ou erro do servidor. Removendo do cache...")
                        try: os.remove(local_path)
                        except: pass
                    else:
                        used_files.add(local_path)
                        return local_path
        except Exception as e: 
            print(f"❌ [B-ROLL ERRO] Falha ao baixar: {e}")
            if os.path.exists(local_path):
                try: os.remove(local_path)
                except: pass
    
    # 3.9 FALLBACK PREMIUM POR IA: Pollinations.ai (se o download de B-roll das APIs falhar)
    try:
        ia_path = os.path.join(ASSETS_CACHE, f"ia_{hashlib.md5(api_query.encode()).hexdigest()[:12]}.jpg")
        if generate_pollinations_image(keyword, ia_path):
            if os.path.exists(ia_path) and os.path.getsize(ia_path) > 10240:
                used_files.add(ia_path)
                return ia_path
    except Exception as e:
        print(f"⚠️ [IA FALLBACK ERRO] Falha ao tentar gerar com Pollinations: {e}")
    
    # 4. FALLBACK FINAL: Gerador de Quadro de Contexto "Elite" (Pillow com Gradiente e Grid)
    # Isso garante que mesmo sem internet o vídeo tenha um visual aceitável e supere os 45KB do QC.
    try:
        emergency_path = os.path.join(ASSETS_CACHE, f"emergency_frame_{hashlib.md5(api_query.encode()).hexdigest()[:8]}.jpg")
        
        # Cria um gradiente vibrante neon (Dracula/Cyberpunk theme)
        img = Image.new('RGB', (1280, 720), color=(15, 10, 25))
        draw = ImageDraw.Draw(img)
        
        # Adiciona gradiente diagonal vibrante (ciano/roxo)
        for y in range(720):
            r_c = 15 + int(y/18)
            g_c = 10 + int(y/30)
            b_c = 40 + int(y/12)
            draw.line([(0, y), (1280, y)], fill=(r_c, g_c, b_c))
            
        # Adiciona grade tecnológica néon sutil para cara de editor de dados
        grid_color = (0, 255, 204, 25)
        for x in range(0, 1280, 60):
            draw.line([(x, 0), (x, 720)], fill=grid_color, width=1)
        for y in range(0, 720, 60):
            draw.line([(0, y), (1280, y)], fill=grid_color, width=1)

        # Adiciona círculos de "bokeh" no fundo para dar profundidade
        for _ in range(8):
            x, y = random.randint(0, 1280), random.randint(0, 720)
            rad = random.randint(50, 150)
            draw.ellipse([x-rad, y-rad, x+rad, y+rad], fill=(20, 0, 50, 40))

        img = img.filter(ImageFilter.GaussianBlur(radius=8))
        draw = ImageDraw.Draw(img)
        
        # Caixa central tecnológica
        draw.rectangle([100, 120, 1180, 600], outline=(0, 255, 204), width=3)
        draw.line([(100, 200), (1180, 200)], fill=(0, 255, 204), width=2)
        
        # Título no topo da caixa
        try:
            font_header = ImageFont.truetype("C:/Windows/Fonts/consolab.ttf", 32)
            font_body = ImageFont.truetype("C:/Windows/Fonts/consolas.ttf", 26)
        except:
            font_header = ImageFont.load_default()
            font_body = ImageFont.load_default()
            
        draw.text((640, 160), "SYSTEM TELEMETRY PIPELINE", fill=(0, 255, 204), anchor="mm", font=font_header)
        
        # Desenha o texto da keyword em múltiplas linhas centralizado
        clean_desc = keyword.replace("cinematic", "").replace("4k", "").replace("8k", "").strip().upper()
        words = clean_desc.split()
        lines = [" ".join(words[i:i+6]) for i in range(0, len(words), 6)]
        
        y_text = 280
        for line in lines[:4]:
            draw.text((640, y_text), line, fill=(255, 255, 255), anchor="mm", font=font_body)
            y_text += 45
            
        img.save(emergency_path, "JPEG", quality=96)
        print(f"🎨 [DESIGN] Quadro de emergência premium gerado: {keyword}")
        return emergency_path
    except Exception as e:
        print(f"❌ [PIL ERROR] {e}")
        return None

def generate_quiz_frame(quiz_data, job_id, job_data=None):
    """Gera um frame visual para o Quiz usando PIL no idioma adequado."""
    try:
        quiz_path = os.path.join(OUTPUT_DIR, f"quiz_{job_id}.jpg")
        
        # Obter idioma do job
        lang = "en-US"
        if job_data:
            lang = job_data.get("language") or job_data.get("target_language") or "en-US"
            
        # Traduções
        header_by_lang = {
            "en-US": "🧠 QUICK BRAIN TEST",
            "pt-BR": "🧠 TESTE DE CÉREBRO RÁPIDO",
            "es-ES": "🧠 TEST DE CEREBRO RÁPIDO",
            "fr-FR": "🧠 TEST CÉRÉBRAL RAPIDE",
            "de-DE": "🧠 SCHNELLER GEHIRNTEST"
        }
        fallback_opts_by_lang = {
            "en-US": ["Option A", "Option B", "Option C", "Option D"],
            "pt-BR": ["Opção A", "Opção B", "Opção C", "Opção D"],
            "es-ES": ["Opción A", "Opción B", "Opción C", "Opción D"],
            "fr-FR": ["Option A", "Option B", "Option C", "Option D"],
            "de-DE": ["Option A", "Option B", "Option C", "Option D"]
        }
        
        header_text = header_by_lang.get(lang, header_by_lang["en-US"])
        
        # Fundo Cinematográfico Escuro com gradiente
        img = Image.new('RGB', (1280, 720), color=(10, 15, 25))
        draw = ImageDraw.Draw(img)
        
        for y in range(720):
            draw.line([(0, y), (1280, y)], fill=(10+int(y/20), 15+int(y/30), 25+int(y/40)))
        
        try:
            font_title = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 50)
            font_q = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 35)
            font_opt = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 28)
        except:
            font_title = font_q = font_opt = ImageFont.load_default()

        # Cabeçalho
        draw.text((640, 80), header_text, fill=(0, 255, 204), anchor="mm", font=font_title)
        draw.line([(300, 120), (980, 120)], fill=(0, 255, 204), width=3)

        # Pergunta
        question = quiz_data.get("question") or quiz_data.get("pergunta") or "What is the future of AI?"
        words = question.split()
        lines = [" ".join(words[i:i+8]) for i in range(0, len(words), 8)]
        y_text = 200
        for line in lines:
            draw.text((640, y_text), line, fill=(255, 255, 255), anchor="mm", font=font_q)
            y_text += 45

        # Opções/Respostas do roteiro
        options = quiz_data.get("answers") or quiz_data.get("options") or quiz_data.get("respostas")
        if not options or not isinstance(options, list):
            options = fallback_opts_by_lang.get(lang, fallback_opts_by_lang["en-US"])
            
        # Garante que temos pelo menos 3 opções
        options = list(options)
        while len(options) < 3:
            options.append(f"Option {chr(65+len(options))}")

        y_opt = 420
        colors = [(255, 215, 0), (0, 200, 255), (150, 255, 100), (255, 100, 100)]
        for i, opt in enumerate(options[:4]):
            # Caixa da opção
            draw.rectangle([200, y_opt-30, 1080, y_opt+30], outline=colors[i], width=2)
            draw.text((640, y_opt), f"{chr(65+i)}) {opt}", fill=colors[i], anchor="mm", font=font_opt)
            y_opt += 80

        img.save(quiz_path, "JPEG", quality=95)
        print(f"🧠 [QUIZ] Frame visual gerado para o Quiz em [{lang}].")
        return quiz_path
    except Exception as e:
        print(f"❌ [QUIZ ERROR] {e}")
        return None

def generate_subtitles_locally(audio_path, job_id, known_text=None):
    print(f"📝 [WHISPER] Transcrevendo áudio...")
    srt_path = os.path.join(OUTPUT_DIR, f"subs_{job_id}.srt")
    try:
        # Dentro do try: se o load falhar (whisper ausente/download),
        # retorna None como a falha de transcrição, sem derrubar o render.
        model = _get_whisper_model()
        with _whisper_transcribe_lock:
            result = model.transcribe(audio_path, verbose=False, fp16=False)
        # Whisper quebra marca/numero do hook ("Watch make
        # Finish 1...") mesmo com roteiro correto: corrigir com
        # o roteiro conhecido e falhar fechado se restar. Com
        # roteiro conhecido, import quebrado tambem falha
        # fechado (sem known_text, caminho legado segue).
        correct_subtitle_text = subtitle_hook_gate_reasons = None
        try:
            from cloud_hub.manual_dynamic import (
                correct_subtitle_text, subtitle_hook_gate_reasons)
        except ImportError:
            if known_text:
                raise
        subs = SSAFile()
        for segment in result['segments']:
            start = int(segment['start'] * 1000)
            end = int(segment['end'] * 1000)
            text = segment['text'].strip()
            if correct_subtitle_text is not None:
                text = correct_subtitle_text(text, known_text=known_text)
                if segment['start'] < 15 and \
                        subtitle_hook_gate_reasons(text):
                    raise RuntimeError(
                        'legenda do hook quebrada apos correcao: '
                        + text[:80])
            subs.append(SSAEvent(start=start, end=end, text=text))
        subs.save(srt_path)
        return srt_path
    except Exception as e:
        print(f"⚠️ Erro na transcrição: {e}")
        return None

def adapt_srt_for_shorts(original_srt_path: str, output_srt_path: str, max_chars_per_line: int = 24) -> str:
    """
    Lê o arquivo SRT original e gera uma versão otimizada para Shorts,
    garantindo que nenhuma linha de legenda ultrapasse max_chars_per_line.
    Insere quebras de linha de forma inteligente entre as palavras.
    """
    if not original_srt_path or not os.path.exists(original_srt_path):
        return original_srt_path
        
    try:
        with open(original_srt_path, "r", encoding="utf-8") as f:
            content = f.read()
            
        import re
        # Separa por blocos usando quebra de linha dupla (padrão SRT)
        blocks = re.split(r'\n\s*\n', content.strip())
        new_blocks = []
        
        for block in blocks:
            lines = block.split("\n")
            if len(lines) < 3:
                new_blocks.append(block)
                continue
                
            block_id = lines[0]
            timestamps = lines[1]
            text = " ".join(lines[2:]).strip()
            
            # Divide o texto em linhas curtas de no máximo max_chars_per_line
            words = text.split()
            formatted_lines = []
            current_line = ""
            
            for word in words:
                if len(word) >= max_chars_per_line:
                    if current_line:
                        formatted_lines.append(current_line)
                    formatted_lines.append(word)
                    current_line = ""
                elif len(current_line) + len(word) + 1 <= max_chars_per_line:
                    if current_line:
                        current_line += " " + word
                    else:
                        current_line = word
                else:
                    formatted_lines.append(current_line)
                    current_line = word
                    
            if current_line:
                formatted_lines.append(current_line)
                
            # Limita a no máximo 3 linhas por bloco nos Shorts
            formatted_lines = formatted_lines[:3]
            
            new_block = f"{block_id}\n{timestamps}\n" + "\n".join(formatted_lines)
            new_blocks.append(new_block)
            
        with open(output_srt_path, "w", encoding="utf-8") as f:
            f.write("\n\n".join(new_blocks) + "\n\n")
            
        print(f"📝 [Shorts SRT] Legenda otimizada para formato vertical 9:16 gerada em: {output_srt_path}")
        return output_srt_path
    except Exception as e:
        print(f"⚠️ [Shorts SRT Adaptation] Erro ao reformatar legenda para Shorts: {e}")
        return original_srt_path

# ==========================================
# 4. MONTAGEM FINAL
# ==========================================

def duplicate_subtitle_sidecar(video_path):
    """Sidecar .srt/.ass/.vtt com o mesmo nome do MP4 = player duplica a
    legenda (branca) sobre a queimada (amarela). Retorna o caminho ou None."""
    base, _ = os.path.splitext(video_path)
    for ext in (".srt", ".ass", ".vtt"):
        candidate = base + ext
        if os.path.exists(candidate):
            return candidate
    return None


def _frame_top_luma(video_path, at_sec):
    """(YAVG, YMAX) dos 70% superiores do frame (exclui legenda).

    YMAX distingue preto de verdade (sem conteúdo: média E pico baixos)
    de cena escura com conteúdo (dashboard/código PIL: média ~10 mas
    texto/gráficos brilhantes com pico alto) — só média vetava o segundo.
    """
    cmd = [
        ffmpeg_exe, "-v", "info", "-ss", f"{at_sec:.2f}", "-i", video_path,
        "-frames:v", "1",
        "-vf", "crop=iw:ih*0.7:0:0,signalstats,metadata=print",
        "-f", "null", "-",
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except Exception:
        return None
    err = res.stderr or ""
    avg = re.search(r"lavfi\.signalstats\.YAVG=([\d.]+)", err)
    if not avg:
        return None
    peak = re.search(r"lavfi\.signalstats\.YMAX=([\d.]+)", err)
    return float(avg.group(1)), float(peak.group(1)) if peak else float(avg.group(1))



SYNC_TOLERANCE_SECONDS = 0.5


def sync_gate(video_seconds, audio_seconds,
              tolerance=SYNC_TOLERANCE_SECONDS):
    """Gate de sincronia: video e audio terminam juntos.

    Auditoria piloto 60s: MP4 65,9s vs audio 59,2s passou no QC.
    Diferenca > tolerancia reprova (FAILED_QC), nunca sucesso
    silencioso. Duracao desconhecida tambem reprova."""
    try:
        v, a = float(video_seconds), float(audio_seconds)
    except (TypeError, ValueError):
        return False, "sync: duracao video/audio desconhecida"
    if v <= 0 or a <= 0:
        return False, f"sync: duracao invalida video={v:.2f}s audio={a:.2f}s"
    diff = abs(v - a)
    if diff > tolerance:
        return False, (f"sync: video {v:.2f}s vs audio {a:.2f}s "
                       f"(diferenca {diff:.2f}s > {tolerance:.1f}s)")
    return True, f"sync ok (video {v:.2f}s, audio {a:.2f}s)"


def probe_stream_durations(path):
    """(video_s, audio_s) via ffprobe; (None, None) se falhar."""
    import json as _json
    import subprocess as _sp
    ffprobe = shutil.which("ffprobe") if "shutil" in globals() else None
    try:
        import shutil as _sh
        ffprobe = ffprobe or _sh.which("ffprobe")
        if not ffprobe:
            return None, None
        res = _sp.run([ffprobe, "-v", "error", "-show_entries",
                       "stream=codec_type,duration", "-of", "json",
                       str(path)], capture_output=True, text=True,
                      timeout=60)
        data = _json.loads(res.stdout or "{}")
        video = audio = None
        for stream in data.get("streams") or []:
            try:
                dur = float(stream.get("duration"))
            except (TypeError, ValueError):
                continue
            if stream.get("codec_type") == "video":
                video = max(video or 0, dur)
            elif stream.get("codec_type") == "audio":
                audio = max(audio or 0, dur)
        return video, audio
    except Exception:
        return None, None


def quality_gate_black_and_subtitle(video_path, duration_sec=None):
    """Veta vídeo com cenas pretas ou legenda duplicada (sidecar).

    Amostra frames ao longo do vídeo (fora do fade inicial); veta se
    >25% das amostras forem pretas de verdade (YAVG<20 E YMAX<48, sem
    conteúdo visível) ou se houver sidecar
    de legenda ao lado do MP4. Retorna (ok, motivo).
    """
    sidecar = duplicate_subtitle_sidecar(video_path)
    if sidecar:
        return False, f"legenda duplicada: sidecar {os.path.basename(sidecar)} ao lado do MP4"
    if not duration_sec or duration_sec <= 0:
        duration_sec = 60.0
    samples = 24
    step = max(duration_sec / samples, 1.0)
    lumas = []
    t = min(2.0, duration_sec / 4)
    while t < duration_sec - 0.5 and len(lumas) < samples:
        luma = _frame_top_luma(video_path, t)
        if luma is not None:
            lumas.append(luma)
        t += step
    if not lumas:
        return False, "quality gate: nenhuma amostra de frame legível"
    black = sum(1 for avg, peak in lumas if avg < 20 and peak < 48)
    # Sem fade-to-black entre planos, preto amostrado e defeito:
    # tolera no maximo 1 amostra (cena legitimamente escura).
    if black > 1 or black / len(lumas) > 0.08:
        return False, (
            f"cenas pretas: {black}/{len(lumas)} amostras quase-pretas "
            f"(lumas={[(round(a), round(p)) for a, p in lumas]})"
        )
    return True, f"ok ({black}/{len(lumas)} amostras pretas)"



# ---------------------------------------------------------------------------
# Validação de tipos do filter_complex (falha real 2026-12-14)
# ---------------------------------------------------------------------------
# O piloto sem música gerava "[voice]copy[a_final]": ``copy`` é filtro
# de VÍDEO, então o FFmpeg recusava ligar a saída de áudio do loudnorm
# ("Media type mismatch ... Parsed_loudnorm ... Parsed_copy") tanto no
# QSV quanto no fallback CPU — o mesmo grafo inválido era repetido.
# Áudio usa ``acopy``. A validação abaixo roda ANTES do render longo e
# o fallback de encoder não repete erro de grafo.

_AUDIO_ONLY_FILTERS = {
    "acopy", "loudnorm", "amix", "volume", "aloop", "adelay",
    "aresample", "aformat", "atrim", "asetpts", "afade", "anull",
    "asplit",
}
_VIDEO_ONLY_FILTERS = {
    "copy", "scale", "crop", "fps", "trim", "setpts", "fade",
    "setsar", "setdar", "zoompan", "eq", "unsharp", "vignette",
    "noise", "format", "subtitles", "overlay", "null",
    "drawtext", "pad", "hstack", "vstack", "xfade", "split",
}


def _split_filter_graph(text, separator):
    """Divide respeitando aspas simples e escapes do FFmpeg.

    Sem isso, ``drawtext=text='a;b'`` ou ``force_style='A=2,B=12'``
    quebram a cadeia em pedaços e o validador rejeita grafo válido
    (ou lê palavra do texto como nome de filtro).
    """
    parts, current, quoted, escaped = [], [], False, False
    for char in str(text or ""):
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\":
            current.append(char)
            escaped = True
        elif char == "'":
            quoted = not quoted
            current.append(char)
        elif char == separator and not quoted:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return parts


def _filter_piece_type(piece):
    """(nome, tipo) de um filtro; concat depende de v=/a=."""
    name = piece.strip().split("=")[0].strip().split(":")[0].strip()
    if not name:
        return None, None
    if name == "concat":
        args = piece.strip()[len(name):]
        has_video = re.search(r"(?:^|:)v=1(?:$|:)", args)
        has_audio = re.search(r"(?:^|:)a=1(?:$|:)", args)
        if has_video and not has_audio:
            return name, "video"
        if has_audio and not has_video:
            return name, "audio"
        return name, None
    if name in _AUDIO_ONLY_FILTERS:
        return name, "audio"
    if name in _VIDEO_ONLY_FILTERS:
        return name, "video"
    return name, None


QR_OVERLAY_SIZE = 220
QR_OVERLAY_MARGIN = 48

def qr_windows_scaled(windows, planned_total, actual_total):
    """Escala janelas planejadas p/ duracao real do audio
    (clip_durations sao multiplicadas por total/planned)."""
    import math as _math
    try:
        planned, actual = float(planned_total), float(actual_total)
    except (TypeError, ValueError):
        return windows
    if not (_math.isfinite(planned) and _math.isfinite(actual)
            and planned > 0 and actual > 0):
        return windows
    ratio = actual / planned
    return [[round(float(w[0]) * ratio, 2),
             round(float(w[1]) * ratio, 2)]
            for w in windows or []]

QR_LABEL_WIDTH = 760
QR_LABEL_HEIGHT = 92
CHAMALEAD_LOGO_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "chamalead-logo.png")
CHAMALEAD_LOGO_B64_PATH = CHAMALEAD_LOGO_PATH + ".b64"

def ffmpeg_error_tail(stderr, limit=2000):
    """Tail real do FFmpeg sem banner/build que escondia o erro.

    A prova 26/12 gravou so o inicio (versao/libs/Fontconfig) porque
    o detalhe era cortado em 500 chars; aqui ficam as ultimas linhas
    uteis, com Fontconfig preservado se for o fim do log.
    """
    lines=[]
    for raw in str(stderr or "").replace("\r","\n").splitlines():
        line=raw.strip()
        if not line: continue
        if re.match(r"^(ffmpeg version|built with|configuration:|lib(av|sw|postproc))",line,re.I): continue
        if line.startswith("--enable-") or " --enable-" in line and len(line)>120: continue
        lines.append(line)
    tail="\n".join(lines[-24:])
    # Review #64: stderr pode ecoar URL/args; nunca gravar secret.
    tail=re.sub(r"(?i)(https?://[^\s'\"<>?]+)\?[^\s'\"<>]*",r"\1?[redacted]",tail)
    tail=re.sub(r"(?i)\b(api[_-]?key|token|secret|password|passwd|authorization|bearer)\b\s*[:=]?\s*[^\s'\",;]+",r"\1=[redacted]",tail)
    return tail[-int(limit):] if limit else tail

def _safe_relpath(path):
    try:
        return os.path.relpath(path)
    except (ValueError, OSError):
        return str(path or "")

def ffmpeg_filter_path_escape(path):
    """Escape de caminho p/ filtro subtitles no Windows.

    Barra invertida vira /, drive C: vira C\\:, e caracteres do
    parser de filtros sao escapados. Espacos ficam dentro das
    aspas simples do caller.
    """
    out=str(path or "").replace("\\","/")
    out=out.replace("'","\\'").replace(":","\\:")
    for ch in "[],;=":
        out=out.replace(ch,"\\"+ch)
    return out

def generate_qr_label_png(label, output_path):
    """Rotulo QR como PNG Pillow (sem drawtext/fontconfig).

    Retorna (ok, motivo). Falha nunca deve derrubar o video: o
    caller declara fallback sem rotulo e segue so com QR/legenda.
    """
    if not isinstance(label,dict): return False,"label ausente"
    def _clean(v):
        return re.sub(r"\s+"," ",str(v or "")).strip()[:64]
    lab,dis=_clean(label.get("label")),_clean(label.get("disclosure"))
    if not lab and not dis: return False,"label vazio"
    try:
        from PIL import Image,ImageDraw,ImageFont
        img=Image.new("RGBA",(QR_LABEL_WIDTH,QR_LABEL_HEIGHT),(0,0,0,0))
        draw=ImageDraw.Draw(img)
        def _font(size,bold=False):
            names=(["arialbd.ttf","DejaVuSans-Bold.ttf","LiberationSans-Bold.ttf"] if bold else ["arial.ttf","DejaVuSans.ttf","LiberationSans-Regular.ttf"])
            roots=[r"C:\Windows\Fonts","/usr/share/fonts/truetype/dejavu","/usr/share/fonts/truetype/liberation","/usr/share/fonts"]
            for root in roots:
                for name in names:
                    cand=os.path.join(root,name)
                    if os.path.isfile(cand):
                        try: return ImageFont.truetype(cand,size)
                        except Exception: pass
            try: return ImageFont.load_default(size=size)
            except TypeError: return ImageFont.load_default()
        # Logo ChamaLead (Derik 30/12) a esquerda do texto do CTA;
        # asset com alpha, trim pelo bbox; sem asset, so texto.
        _logo=None; _logo_w=0
        try:
            if os.path.isfile(CHAMALEAD_LOGO_PATH):
                _logo=Image.open(CHAMALEAD_LOGO_PATH).convert("RGBA")
            elif os.path.isfile(CHAMALEAD_LOGO_B64_PATH):
                import base64 as _b64, io as _io
                _raw=_b64.b64decode(open(CHAMALEAD_LOGO_B64_PATH).read())
                _logo=Image.open(_io.BytesIO(_raw)).convert("RGBA")
            if _logo is not None:
                _bbox=_logo.getbbox()
                if _bbox: _logo=_logo.crop(_bbox)
                _lh=QR_LABEL_HEIGHT-8
                _logo=_logo.resize((max(1,int(_logo.width*_lh/_logo.height)),_lh))
                _logo_w=_logo.width+14
        except Exception:
            _logo=None; _logo_w=0
        rows=[]
        if lab: rows.append((lab,_font(30,True)))
        if dis: rows.append((dis,_font(24,False)))
        # Encolhe fonte ate caber na largura util, sem cortar texto.
        fitted=[]
        for text,font in rows:
            size=30 if font is rows[0][1] and lab else 24
            while size>14:
                bbox=draw.textbbox((0,0),text,font=font)
                if bbox[2]-bbox[0]<=QR_LABEL_WIDTH-24-_logo_w: break
                size-=2; font=_font(size,text==lab)
            fitted.append((text,font))
        y=4
        for text,font in fitted:
            bbox=draw.textbbox((0,0),text,font=font); tw=bbox[2]-bbox[0]; th=bbox[3]-bbox[1]
            x=12+_logo_w
            draw.rounded_rectangle([x-10,y-2,x+tw+10,y+th+8],radius=6,fill=(0,0,0,190))
            draw.text((x,y-bbox[1]),text,font=font,fill=(255,255,255,255))
            y+=th+14
        if _logo is not None:
            img.alpha_composite(_logo,(4,(QR_LABEL_HEIGHT-_logo.height)//2))
        parent=os.path.dirname(os.path.abspath(output_path)); os.makedirs(parent,exist_ok=True)
        tmp=output_path+".part.png"; img.save(tmp,"PNG"); os.replace(tmp,output_path)
        return True,"generated_png"
    except Exception as exc:
        return False,f"{type(exc).__name__}: {exc}"[:200]


def qr_overlay_filter(qr_path, width=1920, height=1080, windows=None,
                      label=None, label_input_index=None,
                      end_card=False):
    """Filtro queima QR canto inferior direito seguro: pad
    termina y=800 em 1080p, acima da legenda (zona y>=820),
    sem cobrir card WAY (y648-784 x480-1440: QR x>=width-268).
    Sem PNG valido = None (nunca promete, nunca derruba burn)."""
    if not qr_path or os.path.islink(qr_path) or \
            not os.path.isfile(qr_path):
        return None
    _parent = os.path.dirname(os.path.abspath(qr_path))
    while True:
        if os.path.islink(_parent):
            return None
        _up = os.path.dirname(_parent)
        if _up == _parent:
            break
        _parent = _up
    try:
        if not 0 < os.path.getsize(qr_path) <= 2_000_000:
            return None
        with open(qr_path, "rb") as _f:
            _head = _f.read(24)
    except OSError:
        return None
    if len(_head) < 24 or _head[:8] != b"\x89PNG\r\n\x1a\n" or \
            _head[12:16] != b"IHDR" or \
            int.from_bytes(_head[16:20], "big") < 64 or \
            int.from_bytes(_head[20:24], "big") < 64:
        return None
    # Derik 30/12: QR sempre canto inferior esquerdo, acima da
    # legenda (termina y=800/1080), nunca centro sobre pessoa.
    size = (300 if end_card else QR_OVERLAY_SIZE) if height >= 1080 else 160
    x = QR_OVERLAY_MARGIN
    y = int(height * 800 / 1080) - size - 12
    enable = ""
    if windows is not None and not windows:
        return None
    if windows:
        parts = []
        for win in windows:
            try:
                start, end = float(win[0]), float(win[1])
            except Exception:
                continue
            import math as _math
            if _math.isfinite(start) and _math.isfinite(end) \
                    and end > start >= 0:
                parts.append(f"between(t,{start:.2f},{end:.2f})")
        if not parts:
            return None
        enable = ":enable='" + "+".join(parts) + "'"
    _label_fx = ""
    if isinstance(label, dict) and label_input_index is not None:
        # Rotulo PNG Pillow como input extra; drawtext/fontconfig
        # fora do grafo (falha Windows 26/12). Sem PNG, sem rotulo.
        try:
            _idx=int(label_input_index)
        except (TypeError,ValueError):
            _idx=-1
        if _idx>=2:
            _lx=min(width-QR_LABEL_WIDTH-24, x+size+36)
            _ly=max(0,y+size-QR_LABEL_HEIGHT)
            _label_fx=(f"[{_idx}:v]format=rgba,scale={QR_LABEL_WIDTH}:"
                       f"{QR_LABEL_HEIGHT}[qrlab];[vqr][qrlab]"
                       f"overlay={_lx}:{_ly}{enable}[vlab];[vlab]")
            return (f"[1:v]scale={size}:{size},pad={size+24}:{size+24}:"
                    f"12:12:white[qr];[0:v][qr]overlay={x-12}:{y-12}"
                    f"{enable}[vqr];{_label_fx}")
    return (f"[1:v]scale={size}:{size},pad={size+24}:{size+24}:"
            f"12:12:white[qr];[0:v][qr]overlay={x-12}:{y-12}"
            f"{enable}[vqr];[vqr]{_label_fx}")

def validate_filter_complex_media_types(filter_complex):
    """Valida tipos (vídeo/áudio) das cadeias do filter_complex.

    Retorna lista de erros (vazia = ok). Não substitui o parse do
    FFmpeg; pega a classe de erro que matou o piloto (filtro de vídeo
    em cadeia de áudio e vice-versa) antes de gastar minutos de
    render, e garante [v_final]/[a_final] produzidos uma única vez,
    sem entrada rotulada indefinida.
    """
    errors = []
    chains = []
    produced = {}
    for raw_chain in _split_filter_graph(filter_complex, ";"):
        chain = raw_chain.strip()
        if not chain:
            continue
        inputs = re.findall(r"^((?:\[[^\]]+\])+)\s*(.*)$", chain,
                            flags=re.DOTALL)
        if not inputs:
            errors.append(f"cadeia sem entrada rotulada: {chain[:60]}")
            continue
        in_labels = re.findall(r"\[([^\]]+)\]", inputs[0][0])
        rest = inputs[0][1]
        out_match = re.search(r"((?:\[[^\]]+\])+)\s*$", rest)
        out_labels = []
        filters_part = rest
        if out_match:
            out_labels = re.findall(r"\[([^\]]+)\]",
                                    out_match.group(1))
            filters_part = rest[:out_match.start()]
        for label in out_labels:
            if label in produced:
                errors.append(
                    f"label [{label}] produzido mais de uma vez")
            produced[label] = produced.get(label, 0) + 1
        chains.append((chain, in_labels, filters_part, out_labels))
    for chain, in_labels, _filters, _outs in chains:
        for label in in_labels:
            if re.fullmatch(r"\d+(?::[vas])?", label):
                continue  # stream de entrada: [0:a], [1:v]...
            if label not in produced:
                errors.append(
                    f"entrada [{label}] não é produzida pelo grafo: "
                    f"{chain[:80]}")
    label_types = {}
    # Propaga tipos até estabilizar (label pode ser definido depois
    # do uso); erros coletados uma única vez.
    seen_errors = set(errors)
    for _round in range(len(chains) + 1):
        changed = False
        for chain, in_labels, filters_part, out_labels in chains:
            in_types = set()
            for label in in_labels:
                if label.endswith(":v"):
                    in_types.add("video")
                elif label.endswith(":a"):
                    in_types.add("audio")
                elif label in label_types:
                    in_types.add(label_types[label])
            chain_type = None
            for piece in _split_filter_graph(filters_part, ","):
                name, ftype = _filter_piece_type(piece)
                if not name or ftype is None:
                    continue
                if chain_type is None:
                    chain_type = ftype
                    # Todas as entradas conhecidas precisam ser do
                    # tipo do filtro: amix com uma entrada de vídeo
                    # e outra de áudio também é mismatch.
                    if in_types and in_types != {ftype}:
                        msg = (f"filtro {name} ({ftype}) ligado a "
                               f"entrada {sorted(in_types)}: "
                               f"{chain[:80]}")
                        if msg not in seen_errors:
                            seen_errors.add(msg)
                            errors.append(msg)
                elif ftype != chain_type:
                    msg = (f"filtro {name} ({ftype}) em cadeia "
                           f"{chain_type}: {chain[:80]}")
                    if msg not in seen_errors:
                        seen_errors.add(msg)
                        errors.append(msg)
            if chain_type is None and len(in_types) == 1:
                chain_type = next(iter(in_types))
            for label in out_labels:
                if chain_type and label_types.get(label) != chain_type:
                    # Label duplicado com tipos diferentes já é erro
                    # acima; não sobrescrever silenciosamente.
                    if label not in label_types:
                        label_types[label] = chain_type
                        changed = True
        if not changed:
            break
    for required, rtype in (("v_final", "video"), ("a_final", "audio")):
        if required not in produced:
            errors.append(f"[{required}] não é produzido pelo grafo")
        elif label_types.get(required) not in (None, rtype):
            errors.append(
                f"[{required}] produzido como "
                f"{label_types.get(required)}, esperado {rtype}")
    return errors


def _is_filter_graph_error(stderr):
    # Só marcadores específicos de grafo. "Invalid argument" +
    # "filter" genérico classificava falha comum de encoder QSV
    # como erro de grafo (o stderr do FFmpeg 8 sempre traz a linha
    # "-filter_complex_script is deprecated...") e matava o
    # fallback CPU que salvaria o render.
    text = str(stderr or "")
    return any(marker in text for marker in (
        "Error linking filters", "Media type mismatch",
        "Error initializing complex filters",
        "Error parsing filtergraph", "No such filter",
        "matches no streams", "Error opening filters"))


_FILTER_COMPLEX_OPTION_CACHE = {}


def _filter_complex_file_option(exe=None):
    """Opção p/ ler o filter_complex de arquivo, antigo e novo.

    ``-filter_complex_script`` foi depreciado no FFmpeg 8 (aviso
    "use -/filter_complex <arquivo> instead") e REMOVIDO no
    FFmpeg 9 ("Unrecognized option"), que recusava o render
    inteiro. Já ``-/filter_complex`` não existe em FFmpeg antigo
    (< 7). Escolha por capacidade, com cache por executável:
    versão >= 8 usa a sintaxe nova; <= 6 mantém a antiga; 7.x ou
    build sem versão legível decide pelo ``-h full`` (se a opção
    antiga sumiu do help, só a nova pode funcionar). Probe que
    falha mantém o comportamento antigo.
    """
    exe = exe or ffmpeg_exe
    if exe in _FILTER_COMPLEX_OPTION_CACHE:
        return _FILTER_COMPLEX_OPTION_CACHE[exe]
    option = "-filter_complex_script"
    try:
        res = subprocess.run(
            [exe, "-version"], capture_output=True, text=True,
            timeout=10)
        text = (res.stdout or "") + (res.stderr or "")
    except Exception:
        text = ""
    match = re.search(r"ffmpeg version\s+n?(\d+)", text, re.IGNORECASE)
    major = int(match.group(1)) if match else None
    if major is not None and major >= 8:
        option = "-/filter_complex"
    elif major is None or major == 7:
        try:
            res = subprocess.run(
                [exe, "-hide_banner", "-h", "full"],
                capture_output=True, text=True, timeout=10)
            help_text = (res.stdout or "") + (res.stderr or "")
            if help_text and "-filter_complex_script" not in help_text:
                option = "-/filter_complex"
        except Exception:
            pass
    _FILTER_COMPLEX_OPTION_CACHE[exe] = option
    return option


def _record_render_failure(job_data, stage, detail):
    """Estágio honesto da falha p/ relatório do piloto (sem segredo)."""
    print(f"❌ [RENDER FAIL] estágio={stage}: {detail}")
    if isinstance((job_data or {}).get("_pilot_result"), dict):
        job_data["_pilot_result"].update({
            "error": f"{stage}: {detail}",
            "failure_stage": stage,
            "failure_detail": str(detail)[:2500]})


def assemble_production(job_id, video_paths, audio_path, srt_path, topic, clip_durations, total_audio_sec, job_data, is_short=False, music_mood="suspense", sfx_paths=[], thumb_path=None):
    def to_relative_args(args_list):
        base_dir = os.path.abspath(".")
        res = []
        for arg in args_list:
            if isinstance(arg, str) and os.path.isabs(arg) and arg.startswith(base_dir):
                res.append(os.path.relpath(arg, base_dir))
            else:
                res.append(arg)
        return res

    # Criar links ou cópias curtas para evitar o WinError 206 (limite de tamanho de linha de comando no Windows)
    temp_dir = os.path.join(OUTPUT_DIR, f"tmp_in_{job_id}")
    os.makedirs(temp_dir, exist_ok=True)
    
    import shutil
    
    def cleanup():
        try:
            shutil.rmtree(temp_dir)
        except:
            pass

    video_paths_original = video_paths.copy()
    sfx_paths_original = sfx_paths.copy()

    # NÃO deduplica caminhos de vídeo para evitar decodificação concorrente/reuso de streams no FFmpeg!
    # Cada cena/fragmento terá o seu próprio input físico exclusivo no comando do FFmpeg.
    scene_video_paths = []
    for idx, p in enumerate(video_paths):
        ext = os.path.splitext(p)[1] or (".png" if p.lower().endswith(('.jpg', '.jpeg', '.png', '.webp')) else ".mp4")
        short_path = os.path.join(temp_dir, f"v_scene_{idx}{ext}")
        try:
            if os.path.exists(short_path): os.remove(short_path)
            shutil.copy2(p, short_path)
        except Exception as e:
            print(f"⚠️ Erro ao copiar input temporário de cena {idx}: {e}")
            short_path = p
        scene_video_paths.append(short_path)

    # A lista de inputs únicos é exatamente a lista de cenas individuais
    unique_short_video_paths = scene_video_paths
    unique_video_paths = video_paths

    # Deduplicate SFX inputs
    unique_sfx_paths = []
    sfx_path_to_uniq_idx = {}
    for p in sfx_paths:
        if p and os.path.exists(p):
            if p not in sfx_path_to_uniq_idx:
                sfx_path_to_uniq_idx[p] = len(unique_sfx_paths)
                unique_sfx_paths.append(p)

    unique_short_sfx_paths = []
    for idx, p in enumerate(unique_sfx_paths):
        ext = os.path.splitext(p)[1] or ".mp3"
        short_path = os.path.join(temp_dir, f"sfx_uniq_{idx}{ext}")
        try:
            if os.path.exists(short_path): os.remove(short_path)
            shutil.copy2(p, short_path)
        except Exception as e:
            print(f"⚠️ Erro ao copiar sfx temporário: {e}")
            short_path = p
        unique_short_sfx_paths.append(short_path)

    # Map each scene's SFX path to its short path
    scene_sfx_paths = [unique_short_sfx_paths[sfx_path_to_uniq_idx[p]] if (p and os.path.exists(p)) else None for p in sfx_paths]

    # Encurtar audio_path
    if audio_path and os.path.exists(audio_path):
        short_audio = os.path.join(temp_dir, f"aud{os.path.splitext(audio_path)[1] or '.mp3'}")
        try:
            if os.path.exists(short_audio): os.remove(short_audio)
            shutil.copy2(audio_path, short_audio)
            audio_path = short_audio
        except: pass

    # Encurtar srt_path
    if srt_path and os.path.exists(srt_path):
        short_srt = os.path.join(temp_dir, f"srt{os.path.splitext(srt_path)[1] or '.srt'}")
        try:
            if os.path.exists(short_srt): os.remove(short_srt)
            shutil.copy2(srt_path, short_srt)
            srt_path = short_srt
        except: pass

    # Encurtar thumb_path
    if thumb_path and os.path.exists(thumb_path):
        short_thumb = os.path.join(temp_dir, f"th{os.path.splitext(thumb_path)[1] or '.jpg'}")
        try:
            if os.path.exists(short_thumb): os.remove(short_thumb)
            shutil.copy2(thumb_path, short_thumb)
            thumb_path = short_thumb
        except: pass

    print(f"⚡ [HARDWARE ACCEL] A utilizar Intel QSV para renderização {'VERTICAL' if is_short else 'HORIZONTAL'}...")
    # Piloto de oportunidade aprovada pede 1920x1080 (padrão
    # profissional da Sprint 4); default legado segue 1280x720.
    # Whitelist fechada: job_data não inventa resolução qualquer.
    try:
        _req_w = int((job_data or {}).get("render_width") or 0)
        _req_h = int((job_data or {}).get("render_height") or 0)
    except (TypeError, ValueError):
        _req_w = _req_h = 0  # legado/malformado: default 720p
    if is_short:
        res = "720x1280"
        w, h = (720, 1280)
    elif (_req_w, _req_h) == (1920, 1080):
        res = "1920x1080"
        w, h = (1920, 1080)
    else:
        res = "1280x720"
        w, h = (1280, 720)
    
    output_long = os.path.join(OUTPUT_DIR, f"final_{job_id}.mp4")
    output_long_clean = os.path.join(OUTPUT_DIR, f"clean_{job_id}.mp4") if not is_short else output_long
    output_shorts = os.path.join(OUTPUT_DIR, f"shorts_{job_id}.mp4")
    filter_script_path = os.path.join(OUTPUT_DIR, f"filter_{job_id}.txt")
    
    filter_complex = ""
    # 1. PROCESSAMENTO DE CADA CENA
    for i, dur in enumerate(clip_durations):
        v_path = scene_video_paths[i]
        is_image = v_path.lower().endswith(('.jpg', '.jpeg', '.png', '.webp'))
        num_frames = int(dur * 30) + 1
        
        # Base de processamento: Redimensionar e ajustar FPS
        # Importante: Para imagens, precisamos habilitar o loop ANTES de entrar no filter_complex
        # Mas como estamos usando entradas numeradas, vamos tratar via filtros
        
        # Efeito Visual de Acordo com Posição da Cena
        is_hook_scene = (i < 3 and not is_short) or (i == 0 and is_short)  # Hook de vídeo longo ou primeira cena do Short

        # Sprint 2.6 (Tarefa 3): Camera Engine para cenas dirigidas pelo MasterAVPlan
        scene_directions = job_data.get("_scene_directions", []) if job_data else []
        director_fx = None
        if i < len(scene_directions) and scene_directions[i] is not None:
            from desktop_worker.director_camera_engine import resolve_scene_camera_filter
            director_fx = resolve_scene_camera_filter(
                scene_directions[i], duration_sec=dur, width=w, height=h, fps=30, is_image=is_image
            )

        _scenes_txt = ((job_data or {}).get("scenes")
                       or ((job_data or {}).get("script_data")
                           or {}).get("scenes") or [])
        _scene_txt = (_scenes_txt[i] if i < len(_scenes_txt)
                      and isinstance(_scenes_txt[i], dict) else {})
        _text_bearing = bool(
            _scene_txt.get("kind") == "graphic"
            or _scene_txt.get("graphic_style")
            or _scene_txt.get("hook_overlay_burned")
            or _scene_txt.get("section") == "cta_affiliate"
            or str(_scene_txt.get("camera_motion") or "")
            == "static_text")
        _demo_txt = bool(
            _scene_txt.get("kind") == "demo"
            or _scene_txt.get("demo_first")
            or ((_scene_txt.get("selected_asset") or {})
                .get("source") == "demo_real"))
        if director_fx and not _text_bearing and not _demo_txt:
            visual_fx = director_fx
        elif is_image and _text_bearing:
            # Zoom so no fundo, nunca sobre texto: card estatico
            # inteiro dentro do frame (prova 28/12 22:21 texto
            # cortado nas laterais pelo Ken Burns 1.5-1.6x).
            visual_fx = (f"scale=w={w}:h={h}:"
                         "force_original_aspect_ratio=decrease,"
                         f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:"
                         "color=0x0d1120,setsar=1,fps=30,"
                         f"trim=duration={dur}")
        elif is_image:
            if is_hook_scene:
                # HOOK: Ken Burns acelerado (zoom-in rápido)
                visual_fx = f"scale=4000:-1,zoompan=z='min(zoom+0.004,1.6)':d={num_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps=30,trim=duration={dur}"
            else:
                # Ken Burns variado deterministico pelo camera_motion
                # do mix anti-monotonia (zoom in/out, pan L/R);
                # sem motion declarado, alterna pela posicao.
                _scenes = _scenes_txt
                _motion = ""
                if i < len(_scenes) and isinstance(_scenes[i], dict):
                    _motion = str(_scenes[i].get("camera_motion")
                                  or _scenes[i].get("motion") or "")
                if not _motion.startswith("ken_burns"):
                    _motion = ("ken_burns_zoom_in", "ken_burns_pan_left",
                               "ken_burns_zoom_out",
                               "ken_burns_pan_right")[i % 4]
                if _motion == "ken_burns_zoom_out":
                    z_val = "max(1.5-0.0018*on,1.0)"
                    x_val = y_val = None
                elif _motion == "ken_burns_pan_left":
                    z_val = "1.25"
                    x_val = f"(iw-iw/zoom)*(1-on/{max(1,num_frames-1)})"
                    y_val = "ih/2-(ih/zoom/2)"
                elif _motion == "ken_burns_pan_right":
                    z_val = "1.25"
                    x_val = f"(iw-iw/zoom)*(on/{max(1,num_frames-1)})"
                    y_val = "ih/2-(ih/zoom/2)"
                else:
                    z_val = "min(zoom+0.0018,1.5)"
                    x_val = y_val = None
                _x = x_val or "iw/2-(iw/zoom/2)"
                _y = y_val or "ih/2-(ih/zoom/2)"
                visual_fx = f"scale=4000:-1,zoompan=z='{z_val}':d={num_frames}:x='{_x}':y='{_y}':s={w}x{h},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps=30,trim=duration={dur}"
        else:
            # Para VÍDEOS: Usamos escala e crop estáticos e robustos, evitando resoluções dinâmicas que congelam o FFmpeg/QSV no Windows.
            # Como os vídeos de B-roll já possuem movimento natural, a escala estática mantém o fluxo 100% fluido e compatível.
            visual_fx = f"scale=w={w}:h={h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps=30,trim=duration={dur}"
            _scenes_demo = _scenes_txt
            _motion_demo = ""
            if i < len(_scenes_demo) and isinstance(_scenes_demo[i], dict):
                _motion_demo = str(_scenes_demo[i].get("camera_motion")
                                   or _scenes_demo[i].get("motion") or "")
            _is_demo_scene = bool(
                i < len(_scenes_demo)
                and isinstance(_scenes_demo[i], dict)
                and (_scenes_demo[i].get("kind") == "demo"
                     or _scenes_demo[i].get("demo_first")
                     or ((_scenes_demo[i].get("selected_asset")
                           or {}).get("source") == "demo_real")))
            if _is_demo_scene:
                # VSL inteiro sem crop lateral (menu/texto
                # intactos): fit+letterbox; faixa inferior
                # cortada remove legenda queimada do VSL (comeca ~68% da altura; 0.74 ainda vazava, prova 30/12 43s) p/
                # nao duplicar com a amarela (prova 28/12).
                visual_fx = (
                    "crop=iw:ih*0.66:0:0,"
                    f"scale=w={w}:h={h}:"
                    "force_original_aspect_ratio=decrease,"
                    f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x0d1120,"
                    f"setsar=1,fps=30,trim=duration={dur}")
            elif _motion_demo == "demo_zoom":
                # Zoom/pan suave na demo (crop progressivo, sem
                # zoompan que congela video): aproxima do centro
                # ao longo do plano, destaque sem cortar output.
                # Zoom leve (1.08) ancorado embaixo/centro: pan
                # ate a borda cortava modulos e Run once/output.
                _zw, _zh = int(w * 1.08), int(h * 1.08)
                visual_fx = (
                    f"scale=w={_zw}:h={_zh}:force_original_aspect_ratio=increase,"
                    f"crop={w}:{h}:x='(iw-{w})/2':y='ih-{h}',"
                    f"setsar=1,fps=30,trim=duration={dur}")
            if is_hook_scene and not _is_demo_scene:
                # HOOK: Usamos uma escala estática maior (zoom estático de 1.15x) para aproximar o centro e dar forte pacing
                visual_fx = f"scale=w={int(w*1.15)}:h={int(h*1.15)}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps=30,trim=duration={dur}"

        # Camada de Estilo Sênior: Color Grade Teal & Orange Profissional
        if is_hook_scene:
            # Hook: Look Blockbuster + Impact Flash Exponencial nos primeiros 0.4s + Granulado Analógico Estético de Alta Retenção
            style_fx = "eq=brightness='0.03+0.2*exp(-6*t)':contrast='1.1+0.5*exp(-6*t)':saturation=1.25,unsharp=5:5:1.5:5:5:0.5,vignette=angle=0.65,noise=alls=15:allf=t,format=yuv420p"
        else:
            # Padrão: Cinematic soft + B2B Premium
            style_fx = "eq=brightness=0.03:contrast=1.1:saturation=1.1,unsharp=3:3:0.8:3:3:0.4,vignette=angle=0.5,noise=alls=7:allf=t,format=yuv420p"
        
        # ── Retention Engine: apply visual_cue directive from script JSON ──
        # scene_visual_cues is built in render_video() and passed via job_data
        scene_cues_map = job_data.get("_scene_visual_cues", []) if job_data else []
        if i < len(scene_cues_map) and scene_cues_map[i] \
                and not _text_bearing and not _demo_txt:
            visual_fx = _apply_visual_cue_fx(visual_fx, scene_cues_map[i], dur, is_image=is_image, w=w, h=h)
        
        # Corte seco entre planos: fade in/out por cena gerava
        # frames pretos nas transicoes (QC 1/23 prova 26/12).
        trans_fx = ""
        
        input_idx = 1 + i
        # Teto duro por cena: nenhum FX (cue/director) pode expandir o
        # segmento além de dur — expansão pós-trim gera preto infinito no
        # concat. trim+setpts antes do fade ancora fade-in/out em [0, dur].
        _trans = f",{trans_fx}" if trans_fx else ""
        # Demo workflow: crop do topo remove banner/overlay de
        # agente sem cortar modulos/output (ratio validado 0..0.25).
        _crops = (job_data or {}).get("_scene_demo_crop") or []
        _ratio = _crops[i] if i < len(_crops) else None
        _demo_crop = ""
        _scenes_off = _scenes_txt
        _demo_kind = bool(i < len(_scenes_off)
                          and isinstance(_scenes_off[i], dict)
                          and _scenes_off[i].get("kind") == "demo")
        if not _demo_kind and not is_image and isinstance(_ratio, (int, float)) \
                and not isinstance(_ratio, bool) \
                and 0 < float(_ratio) <= 0.25:
            _demo_crop = (f"crop=iw:ih*(1-{float(_ratio):.4f}):0:"
                          f"ih*{float(_ratio):.4f},")
        _seg_off = 0.0
        if i < len(_scenes_off) and isinstance(_scenes_off[i], dict):
            try:
                _seg_off = max(0.0, float(
                    _scenes_off[i].get("demo_segment_offset_seconds")
                    or 0))
            except (TypeError, ValueError):
                _seg_off = 0.0
        _seg_trim = (f"trim=start={_seg_off:.3f},setpts=PTS-STARTPTS,"
                     if _seg_off > 0 and not is_image else "")
        filter_complex += f"[{input_idx}:v]{_seg_trim}{_demo_crop}{visual_fx},{style_fx},fps=30,trim=duration={dur},setpts=PTS-STARTPTS{_trans},setsar=1,setpts=PTS-STARTPTS[v{i}];"

    
    concat_nodes = "".join([f"[v{i}]" for i in range(len(video_paths))])

    # Combinar todos os nós de vídeo em um único stream
    safe_srt = ffmpeg_filter_path_escape(_safe_relpath(srt_path))
    
    # Pré-computa índice real da thumbnail (adicionada após música + SFX)
    # Índices: 0=audio, 1..N=vídeos, N+1=música, N+2..N+1+sfx=SFX, N+2+sfx=thumb
    num_uniq_videos = len(unique_short_video_paths)
    # Piloto: sem música de fundo buscada sem proveniência/licença
    # registrada (só narração + loudnorm true-peak).
    _skip_music = bool((job_data or {}).get("skip_background_music"))
    # Trilha Pipa (Gemini web): caminho explicito tem prioridade e
    # nunca busca musica sem proveniencia; ausente + skip = sem
    # trilha declarado (piloto).
    _pipa_music = (job_data or {}).get("pipa_music_path")
    if _pipa_music:
        # Caminho explicito da Pipa: valida de novo no render
        # (symlink/header/sufixo). Invalido/ausente NAO cai para
        # musica buscada sem proveniencia nem fallback local.
        _valid = False
        try:
            if not os.path.islink(_pipa_music) and \
                    os.path.isfile(_pipa_music):
                with open(_pipa_music, "rb") as _fh:
                    _head = _fh.read(16)
                _suf = str(_pipa_music).lower()
                _valid = ((_suf.endswith(".mp3") and
                           (_head.startswith(b"ID3") or
                            _head[:1] == b"\xff")) or
                          (_suf.endswith(".wav") and
                           _head.startswith(b"RIFF")))
        except OSError:
            _valid = False
        if _valid:
            _skip_music = False
            music_file = _pipa_music
        else:
            _pipa_music = None
            _skip_music = True
            music_file = None
    else:
        music_file = None if _skip_music else fetch_background_music(music_mood)
    has_music = music_file and os.path.exists(music_file)
    bg_music_fallback = get_resource_path("channel_setup/assets/audio/background_suspense.mp3")
    _has_any_music_input = (not _skip_music) and (
        has_music or (not _pipa_music and os.path.exists(bg_music_fallback)))
    
    music_input_idx = None
    if _has_any_music_input:
        music_input_idx = num_uniq_videos + 1
        
    sfx_start_idx = num_uniq_videos + (2 if _has_any_music_input else 1)
    num_uniq_sfx = len(unique_short_sfx_paths)
    thumb_input_idx = sfx_start_idx + num_uniq_sfx
    
    if is_short:
        if thumb_path and os.path.exists(thumb_path):
            # Short Principal: Legendas + Thumbnail nos primeiros 0.5s
            safe_thumb = thumb_path.replace('\\', '/').replace(':', '\\:')
            filter_complex += (
                f"{concat_nodes}concat=n={len(video_paths)}:v=1:a=0[concat_v];"
                f"[concat_v]subtitles='{safe_srt}':force_style='Alignment=2,FontSize=12,Outline=1,Shadow=1,MarginV=90,PrimaryColour=&H00FFFF&'[withsubs];"
                f"[{thumb_input_idx}:v]scale=720:1280,setsar=1[thumb_ov];"
                f"[withsubs][thumb_ov]overlay=0:0:enable='between(t,0,0.5)',setdar=9/16[v_final];"
            )
        else:
            # Short Principal sem thumb
            filter_complex += f"{concat_nodes}concat=n={len(video_paths)}:v=1:a=0[concat_v];[concat_v]subtitles='{safe_srt}':force_style='Alignment=2,FontSize=12,Outline=1,Shadow=1,MarginV=90,PrimaryColour=&H00FFFF&'[v_final];"
    else:
        # Vídeo Longo: Gerado de forma limpa, as legendas serão queimadas no estágio final para evitar legenda dupla nos Shorts!
        filter_complex += (
            f"{concat_nodes}concat=n={len(video_paths)}:v=1:a=0[v_final];"
        )
    
    # 2. MIXAGEM DE ÁUDIO DINÂMICA
    # loudnorm = Normalização EBU R128 (padrão YouTube/Spotify: I=-14 LUFS, TP=-1.5 dB)
    # Garante que a narração XTTSv2 (naturalmente baixa) saia em volume broadcast máximo
    filter_complex += f"[0:a]loudnorm=I=-14:TP=-1.5:LRA=11[voice];"
    
    if _skip_music:
        filter_complex += "[voice]aresample=48000,acopy[a_final]"
    elif has_music and _pipa_music:
        # Ducking: trilha abaixa sob a narracao (sidechain) e o
        # master fecha em loudnorm I=-14 TP=-1.5 (true-peak).
        music_idx = num_uniq_videos + 1
        filter_complex += "[voice]asplit=2[voice_mix][voice_key];"
        # Audivel (Derik 2026-12-22): 0.10+ratio8 sumia sob a
        # narracao. Ganho 0.28 (-11.1dB), ducking suave ratio 3;
        # master loudnorm I=-14 TP=-1.5 protege o true-peak.
        _mix = (job_data or {}).get("music_mix")
        if not isinstance(_mix, dict):
            _mix = {}

        def _mix_num(key, default, lo, hi):
            try:
                val = float(_mix.get(key, default))
            except (TypeError, ValueError):
                return default
            if val != val or val in (float("inf"), float("-inf")) \
                    or isinstance(_mix.get(key), bool):
                return default
            return min(hi, max(lo, val))

        _vol = _mix_num("volume", 0.28, 0.12, 0.45)
        _thr = _mix_num("sidechain_threshold", 0.06, 0.01, 0.5)
        _ratio = _mix_num("sidechain_ratio", 3, 1, 8)
        _atk = _mix_num("sidechain_attack_ms", 50, 1, 1000)
        _rel = _mix_num("sidechain_release_ms", 500, 10, 5000)
        filter_complex += f"[{music_idx}:a]volume={_vol:.2f},aloop=loop=-1:size=2e+09[bgm_raw];"
        filter_complex += (
            "[bgm_raw][voice_key]sidechaincompress="
            f"threshold={_thr:.3f}:ratio={_ratio:g}:"
            f"attack={_atk:g}:release={_rel:g}[bgm];")
        filter_complex += "[voice_mix][bgm]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a_final]"
    elif has_music:
        music_idx = num_uniq_videos + 1
        filter_complex += f"[{music_idx}:a]volume=0.04,aloop=loop=-1:size=2e+09[bgm];"
        
        # 3. MIXAGEM DE SFX (SE HOUVER)
        sfx_nodes = []
        current_time_ms = 0
        for i, sfx_p in enumerate(sfx_paths):
            if sfx_p and os.path.exists(sfx_p):
                uniq_sfx_idx = sfx_path_to_uniq_idx[sfx_paths_original[i]]
                sfx_idx = sfx_start_idx + uniq_sfx_idx
                # Atrasa o SFX para começar no início da cena
                filter_complex += f"[{sfx_idx}:a]adelay={int(current_time_ms)}|{int(current_time_ms)},volume=0.3[sfx{i}];"
                sfx_nodes.append(f"[sfx{i}]")
            
            if i < len(clip_durations):
                current_time_ms += clip_durations[i] * 1000
                
        if sfx_nodes:
            sfx_concat = "".join(sfx_nodes)
            filter_complex += f"[voice][bgm]{sfx_concat}amix=inputs={2+len(sfx_nodes)}:duration=first:normalize=0,aresample=48000[a_final]"
        else:
            filter_complex += "[voice][bgm]amix=inputs=2:duration=first:normalize=0,aresample=48000[a_final]"
    else:
        # Fallback para o arquivo local se a busca falhar
        bg_music_fallback = get_resource_path("channel_setup/assets/audio/background_suspense.mp3")
        if os.path.exists(bg_music_fallback):
            music_idx = num_uniq_videos + 1
            filter_complex += f"[{music_idx}:a]volume=0.04,aloop=loop=-1:size=2e+09[bgm];"
            filter_complex += "[voice][bgm]amix=inputs=2:duration=first:normalize=0,aresample=48000[a_final]"
        else:
            filter_complex += "[voice]aresample=48000,acopy[a_final]"

    graph_errors = validate_filter_complex_media_types(filter_complex)
    if graph_errors:
        _record_render_failure(
            job_data, "ffmpeg_filter_graph",
            "; ".join(graph_errors))
        cleanup(); return False

    with open(filter_script_path, "w", encoding="utf-8") as f:
        f.write(filter_complex)

    args_long = [ffmpeg_exe, "-i", audio_path]
    for idx, p in enumerate(unique_short_video_paths):
        orig_p = unique_video_paths[idx]
        is_image = p.lower().endswith(('.jpg', '.jpeg', '.png', '.webp'))
        if is_image:
            args_long.extend(["-loop", "1", "-framerate", "30", "-i", p])
        else:
            args_long.extend(["-stream_loop", "-1", "-i", p])
    
    # Adiciona a trilha sonora com loop infinito
    if _skip_music:
        pass
    elif has_music:
        args_long.extend(["-stream_loop", "-1", "-i", music_file])
    else:
        bg_music_fallback = get_resource_path("channel_setup/assets/audio/background_suspense.mp3")
        if os.path.exists(bg_music_fallback):
            args_long.extend(["-stream_loop", "-1", "-i", bg_music_fallback])

    # Adiciona os arquivos de SFX aos inputs do FFmpeg
    for p in unique_short_sfx_paths:
        args_long.extend(["-i", p])
    
    # Adiciona Thumbnail como input para o Short Principal (overlay nos primeiros 0.5s)
    if is_short and thumb_path and os.path.exists(thumb_path):
        args_long.extend(["-loop", "1", "-i", thumb_path])

    # Para Shorts: limita a 58 segundos (o YouTube rejeita Shorts > 60s)
    # Para Longos: usa a duração exata da narração
    output_duration = min(total_audio_sec, 58) if is_short else total_audio_sec
    
    # Autodetecta o melhor codificador H.264
    best_enc = detect_best_encoder()
    
    args_long.extend([
        _filter_complex_file_option(), filter_script_path,
        "-map", "[v_final]", "-map", "[a_final]",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-c:v", best_enc["encoder"],
        "-preset", best_enc["preset"],
        "-pix_fmt", best_enc["pix_fmt"]
    ])
    
    if best_enc["args"]:
        args_long.extend(best_enc["args"])
        
    args_long.extend([
        "-t", str(output_duration), "-shortest",
        output_long_clean, "-y"
    ])
    
    print(f"🎬 [FFMPEG] Renderizando com CINEMATIC FX e ÁUDIO DINÂMICO ({best_enc['encoder']} - {best_enc['preset']})...")
    check_render_cancellation(job_data, stage="ffmpeg_execution")
    res_long = run_monitored_subprocess(to_relative_args(args_long), job_data=job_data, capture_output=True, text=True, stage="ffmpeg_execution")
    
    if res_long.returncode != 0 and _is_filter_graph_error(
            getattr(res_long, "stderr", "")):
        # Erro de grafo não é erro de encoder: repetir o mesmo
        # filter_complex no CPU só queima tempo (piloto: QSV e CPU
        # falharam no mesmo loudnorm->copy).
        _record_render_failure(
            job_data, "ffmpeg_filter_graph",
            "FFmpeg recusou o filter_complex "
            f"({best_enc['encoder']}): "
            + ffmpeg_error_tail(getattr(res_long, "stderr", "")))
        cleanup(); return False
    if res_long.returncode != 0:
        print(f"⚠️ [RENDER FAIL] Falha na aceleração {best_enc['encoder']}. Tentando fallback universal de CPU (libx264 ultrafast)...")
        args_long_cpu = args_long.copy()
        
        # Encontra e substitui codecs e presets para o fallback de software universal
        try:
            # Substitui o encoder
            idx_cv = args_long_cpu.index("-c:v")
            args_long_cpu[idx_cv+1] = "libx264"
            
            # Substitui ou adiciona o preset
            if "-preset" in args_long_cpu:
                idx_pr = args_long_cpu.index("-preset")
                args_long_cpu[idx_pr+1] = "ultrafast"
            else:
                args_long_cpu.insert(idx_cv+2, "-preset")
                args_long_cpu.insert(idx_cv+3, "ultrafast")
                
            # Garante pix_fmt compatível
            if "-pix_fmt" in args_long_cpu:
                idx_pix = args_long_cpu.index("-pix_fmt")
                args_long_cpu[idx_pix+1] = "yuv420p"
            else:
                args_long_cpu.insert(idx_cv+4, "-pix_fmt")
                args_long_cpu[idx_cv+5] = "yuv420p"
                
            # Remove argumentos de QSV se existirem
            for arg_to_remove in ["-b:v", "8M", "-maxrate:v", "12M", "-bufsize:v", "16M"]:
                if arg_to_remove in args_long_cpu:
                    idx_r = args_long_cpu.index(arg_to_remove)
                    args_long_cpu.pop(idx_r)  # remove o nome do arg
                    args_long_cpu.pop(idx_r)  # remove o valor
        except Exception as e:
            print(f"⚠️ [Fallback Cmd Builder] Erro ao reajustar argumentos: {e}")
            
        res_long = run_monitored_subprocess(to_relative_args(args_long_cpu), job_data=job_data, capture_output=True, text=True, stage="ffmpeg_execution")
        if res_long.returncode != 0:
            _record_render_failure(
                job_data,
                "ffmpeg_filter_graph" if _is_filter_graph_error(
                    getattr(res_long, "stderr", ""))
                else "ffmpeg_render_cpu",
                "FFmpeg CPU falhou: "
                + ffmpeg_error_tail(getattr(res_long, "stderr", "")))
            cleanup(); return False

    if not is_short and (job_data or {}).get("skip_shorts"):
        # Piloto: sem Shorts derivados (e sem thumbnail externa dos
        # Shorts); só queima a legenda amarela no longo, como abaixo.
        print("🎬 [PILOTO] Shorts derivados pulados; queimando legendas no longo...")
        best_enc = detect_best_encoder()
        _planned_total = sum(
            float(sc.get("duration_seconds") or 0)
            for sc in (((job_data or {}).get("scenes")
                        or ((job_data or {}).get("script_data")
                            or {}).get("scenes") or []))
            if isinstance(sc, dict))
        _qr_windows = qr_windows_scaled(
            (job_data or {}).get("affiliate_qr_windows"),
            _planned_total, total_audio_sec)
        if _qr_windows and (job_data or {}).get(
                "affiliate_qr_end_card") and total_audio_sec:
            # End-card nunca branco: QR cobre ate o ultimo frame
            # real (janela planejada curta deixava caixa branca).
            _qr_windows = [[max(0.0, round(
                float(total_audio_sec) - 8.0, 2)),
                round(float(total_audio_sec), 2)]]
        _qr_label = (job_data or {}).get("affiliate_qr_label")
        _label_png = os.path.join(temp_dir, "affiliate_qr_label.png")
        _label_ok, _label_reason = (False, "sem QR/label")
        _qr_probe = qr_overlay_filter(
            (job_data or {}).get("affiliate_qr_path"), w, h,
            windows=_qr_windows,
            end_card=bool((job_data or {}).get(
                "affiliate_qr_end_card")))
        if _qr_probe and isinstance(_qr_label, dict):
            _label_ok, _label_reason = generate_qr_label_png(
                _qr_label, _label_png)
        def _declare_qr_status(status):
            print(f"🎬 [QR] {status}")
            if isinstance(job_data, dict):
                job_data["affiliate_qr_label_status"] = status
                if isinstance(job_data.get("_pilot_result"), dict):
                    job_data["_pilot_result"][
                        "affiliate_qr_label_status"] = status
        def _burn_args(with_label, with_qr, cpu=False):
            enc = "libx264" if cpu else best_enc["encoder"]
            preset = "ultrafast" if cpu else best_enc["preset"]
            pix = "yuv420p" if cpu else best_enc["pix_fmt"]
            style = (f"subtitles='{safe_srt}':force_style="
                     f"'Alignment=2,FontSize=18,Outline=2,Shadow=1,"
                     f"MarginV={LONG_SUBTITLE_MARGIN_V},"
                     "PrimaryColour=&H00FFFF&'")
            if with_qr:
                fx = qr_overlay_filter(
                    (job_data or {}).get("affiliate_qr_path"), w, h,
                    windows=_qr_windows, label=_qr_label,
                    end_card=bool((job_data or {}).get(
                        "affiliate_qr_end_card")),
                    label_input_index=2 if with_label else None)
                if not fx:
                    return None
                args = [ffmpeg_exe, "-i", output_long_clean,
                        "-loop", "1", "-i",
                        (job_data or {}).get("affiliate_qr_path")]
                if with_label:
                    args += ["-loop", "1", "-i", _label_png]
                args += ["-filter_complex", fx + style + "[vout]",
                         "-map", "[vout]", "-map", "0:a",
                         "-c:v", enc, "-preset", preset,
                         "-pix_fmt", pix, "-shortest"]
            else:
                args = [ffmpeg_exe, "-i", output_long_clean,
                        "-vf", style, "-c:v", enc,
                        "-preset", preset, "-pix_fmt", pix]
            if best_enc["args"] and not cpu:
                args.extend(best_enc["args"])
            args.extend(["-c:a", "copy", output_long, "-y"])
            return args
        # Escada honesta: label PNG -> QR sem label -> so legenda.
        # Rotulo/QR nunca derruba o video inteiro; fallback declarado.
        _attempts = []
        if _qr_probe and _label_ok:
            _attempts.append((True, True, "generated_png"))
        if _qr_probe:
            _attempts.append((False, True,
                              f"fallback_no_label: {_label_reason}"))
        _attempts.append((False, False, "fallback_no_qr_no_label" if _qr_probe else "no_qr_configured"))
        res_burn = None
        for _with_label, _with_qr, _status in _attempts:
            for _cpu in (False, True):
                _args = _burn_args(_with_label, _with_qr, cpu=_cpu)
                if not _args:
                    continue
                res_burn = run_monitored_subprocess(
                    to_relative_args(_args), job_data=job_data,
                    capture_output=True, text=True,
                    stage="ffmpeg_execution")
                if res_burn.returncode == 0:
                    _declare_qr_status(_status)
                    break
                _err = str(getattr(res_burn, "stderr", "") or "")
                if any(m in _err for m in (
                        "Error initializing filter", "No such filter",
                        "Unable to parse", "Error parsing")):
                    break  # CPU repetiria o mesmo grafo invalido
            if res_burn is not None and res_burn.returncode == 0:
                break
            if _status != _attempts[-1][2]:
                _declare_qr_status(
                    f"{_status} falhou; tentando fallback: "
                    + ffmpeg_error_tail(
                        getattr(res_burn, "stderr", ""), 500))
        if res_burn is None or res_burn.returncode != 0:
            _record_render_failure(
                job_data, "ffmpeg_subtitle_burn",
                "queima de legendas falhou: "
                + ffmpeg_error_tail(getattr(res_burn, "stderr", "")))
            cleanup(); return False
        try:
            if os.path.exists(output_long_clean):
                os.remove(output_long_clean)
        except:
            pass
    elif not is_short:
        print("📱 [SHORTS] Gerando 3 Shorts virais de 59 segundos...")
        
        # Adapta o arquivo SRT para formato vertical dos Shorts (max 24 caracteres por linha)
        short_srt_path = srt_path.replace(".srt", "_shorts.srt")
        adapt_srt_for_shorts(srt_path, short_srt_path, max_chars_per_line=24)
        safe_srt_shorts = ffmpeg_filter_path_escape(_safe_relpath(short_srt_path))
        
        # [NOVO] Gerar Thumbnail Vertical (9:16)
        short_thumb_path = None
        try:
            from agents.designer.thumbnail_generator import orchestrate_thumbnail_generation
            print("🎨 [SHORTS] Gerando Thumbnail Vertical (9:16)...")
            # Usamos o topic e o job_id disponíveis na assemble_production
            short_thumb_res = orchestrate_thumbnail_generation(
                job_id=job_id, title=topic, language="en-US",
                niche="Tech", video_file_path=output_long_clean, is_short=True
            )
            short_thumb_path = short_thumb_res.get("selected_thumbnail", {}).get("path")
        except Exception as e:
            print(f"⚠️ [SHORTS] Erro ao gerar thumb: {e}")

        encoder = best_enc["encoder"]
        pix_fmt = best_enc["pix_fmt"]
        preset_shorts = best_enc["preset"]

        for i in range(1, 4):
            # [NOVO] Thumbnail Única para cada Short
            current_short_thumb = None
            try:
                from agents.designer.thumbnail_generator import orchestrate_thumbnail_generation
                print(f"🎨 [SHORTS] Gerando Thumbnail Única para Parte {i}...")
                short_thumb_res = orchestrate_thumbnail_generation(
                    job_id=f"{job_id}_{i}", title=f"{topic} (Part {i})", 
                    language=job_data.get("language", "en-US"),
                    niche="Tech", video_file_path=output_long_clean, is_short=True
                )
                current_short_thumb = short_thumb_res.get("selected_thumbnail", {}).get("path")
            except Exception as e:
                print(f"⚠️ [SHORTS] Erro ao gerar thumb para parte {i}: {e}")

            out_short = os.path.join(OUTPUT_DIR, f"shorts_{i}_{job_id}.mp4")
            start_time = (i - 1) * 65  # Short 1 = 0s, Short 2 = 65s, Short 3 = 130s
            
            # Filtro dos Shorts (com legendas burn-in de alto impacto e crop central imersivo 9:16)
            if current_short_thumb and os.path.exists(current_short_thumb):
                filter_shorts = (
                    "[0:v]scale=-1:1280,crop=720:1280,eq=contrast=1.15:saturation=1.2,setsar=1[cropped];"
                    f"[cropped]subtitles='{safe_srt_shorts}':force_style='Alignment=2,FontSize=15,Outline=1.8,Shadow=1,MarginV=140,PrimaryColour=&H00FFFF&'[withsubs];"
                    "[1:v]scale=720:1280,setsar=1[thumb];[withsubs][thumb]overlay=0:0:enable='between(t,0,0.5)',setdar=9/16[outv]"
                )
                args_shorts = [
                    ffmpeg_exe, "-ss", str(start_time), "-i", output_long_clean, "-loop", "1", "-i", current_short_thumb, "-filter_complex", filter_shorts,
                    "-map", "[outv]", "-map", "0:a", "-c:v", encoder, "-preset", preset_shorts, "-pix_fmt", pix_fmt,
                    "-aspect", "9:16", "-t", "59", "-c:a", "copy", out_short, "-y"
                ]
            else:
                filter_shorts = (
                    "[0:v]scale=-1:1280,crop=720:1280,eq=contrast=1.15:saturation=1.2,setsar=1[cropped];"
                    f"[cropped]subtitles='{safe_srt_shorts}':force_style='Alignment=2,FontSize=15,Outline=1.8,Shadow=1,MarginV=140,PrimaryColour=&H00FFFF&'[outv]"
                )
                args_shorts = [
                    ffmpeg_exe, "-ss", str(start_time), "-i", output_long_clean, "-filter_complex", filter_shorts,
                    "-map", "[outv]", "-map", "0:a", "-c:v", encoder, "-preset", preset_shorts, "-pix_fmt", pix_fmt,
                    "-aspect", "9:16", "-t", "59", "-c:a", "copy", out_short, "-y"
                ]
            
            try:
                res_shorts = run_monitored_subprocess(to_relative_args(args_shorts), job_data=job_data, timeout=120, capture_output=True, text=True, stage="ffmpeg_execution")
                failed = res_shorts.returncode != 0
            except subprocess.TimeoutExpired:
                print(f"⏳ [TIMEOUT] Shorts {i} render timed out (QSV hang). Forcing CPU fallback...")
                failed = True
                
            if failed:
                print(f"❌ [FFMPEG ERROR] Falha no Shorts {i}.")
                # Se falhar usando o encoder configurado, tenta um último fallback de emergência usando libx264 ultrafast
                if encoder != "libx264":
                    print("⚠️ Tentando renderizar Short com software fallback (libx264 ultrafast)...")
                    args_shorts_cpu = args_shorts.copy()
                    try:
                        idx_cv_sh = args_shorts_cpu.index("-c:v")
                        args_shorts_cpu[idx_cv_sh+1] = "libx264"
                        
                        if "-preset" in args_shorts_cpu:
                            idx_pr_sh = args_shorts_cpu.index("-preset")
                            args_shorts_cpu[idx_pr_sh+1] = "ultrafast"
                        else:
                            args_shorts_cpu.insert(idx_cv_sh+2, "-preset")
                            args_shorts_cpu.insert(idx_cv_sh+3, "ultrafast")
                            
                        if "-pix_fmt" in args_shorts_cpu:
                            idx_px_sh = args_shorts_cpu.index("-pix_fmt")
                            args_shorts_cpu[idx_px_sh+1] = "yuv420p"
                        else:
                            args_shorts_cpu.insert(idx_cv_sh+4, "-pix_fmt")
                            args_shorts_cpu.insert(idx_cv_sh+5, "yuv420p"
                            )
                    except Exception as e:
                        print(f"⚠️ [Short Fallback Index Error] {e}")
                        
                    try:
                        res_shorts = run_monitored_subprocess(to_relative_args(args_shorts_cpu), job_data=job_data, timeout=120, capture_output=True, text=True, stage="ffmpeg_execution")
                        if res_shorts.returncode == 0:
                            print(f"✅ Short {i} recuperado via software fallback!")
                            continue
                    except subprocess.TimeoutExpired:
                        print(f"❌ [TIMEOUT] CPU fallback timed out too.")
                cleanup(); return False

        # Gravar legendas finais de vídeo longo no output_long real a partir do clean
        print("🎬 [FFMPEG] Gravando legendas definitivas no vídeo longo oficial...")
        best_enc = detect_best_encoder()
        args_burn = [
            ffmpeg_exe, "-i", output_long_clean,
            "-vf", f"subtitles='{safe_srt}':force_style='Alignment=2,FontSize=18,Outline=2,Shadow=1,MarginV={LONG_SUBTITLE_MARGIN_V},PrimaryColour=&H00FFFF&'",
            "-c:v", best_enc["encoder"], "-preset", best_enc["preset"],
            "-pix_fmt", best_enc["pix_fmt"]
        ]
        if best_enc["args"]:
            args_burn.extend(best_enc["args"])
        args_burn.extend(["-c:a", "copy", output_long, "-y"])
        
        res_burn = run_monitored_subprocess(to_relative_args(args_burn), job_data=job_data, capture_output=True, text=True, stage="ffmpeg_execution")
        if res_burn.returncode != 0:
            print("⚠️ Falha na gravação de legendas por hardware. Usando fallback CPU...")
            args_burn_cpu = [
                ffmpeg_exe, "-i", output_long_clean,
                "-vf", f"subtitles='{safe_srt}':force_style='Alignment=2,FontSize=18,Outline=2,Shadow=1,MarginV={LONG_SUBTITLE_MARGIN_V},PrimaryColour=&H00FFFF&'",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "copy", output_long, "-y"
            ]
            run_monitored_subprocess(to_relative_args(args_burn_cpu), job_data=job_data, capture_output=True, text=True, stage="ffmpeg_execution")
            
        # Deletar o arquivo temporário limpo do vídeo longo para liberar espaço
        try:
            if os.path.exists(output_long_clean):
                os.remove(output_long_clean)
        except:
            pass

    try: os.remove(filter_script_path)
    except: pass
    cleanup(); return True

# ==========================================
# 5. RENDER E START
# ==========================================

def _apply_visual_cue_fx(base_visual_fx: str, cues: list, dur: float, is_image: bool = False, w: int = 1280, h: int = 720) -> str:
    """
    Maps visual_cues from the Retention Engine JSON to FFmpeg filter modifiers.
    Called per-scene to inject dynamic micro-pacing into the filter_complex.
    cues = [{"t": 0, "type": "zoom_in", "target": "...", "text": "..."}, ...]
    """
    if not cues or not isinstance(cues, list):
        return base_visual_fx

    # Classify the dominant cue type for this scene
    cue_types = [c.get("type", "") for c in cues if isinstance(c, dict)]
    dominant = cue_types[0] if cue_types else ""

    # Para IMAGENS, o zoompan (Ken Burns) nativo funciona perfeitamente.
    # Para VÍDEOS, o zoompan nativo do FFmpeg congela o vídeo no primeiro frame.
    # Portanto, mapeamos zoom_in e zoom_out para cortes estáticos escalados estáveis.
    if is_image:
        # A base de imagem já é Ken Burns (zoompan + trim). Anexar um segundo
        # zoompan DEPOIS do trim expandia cada frame em dur*30 frames: o
        # fade-out apagava a cena e o concat nunca chegava à cena seguinte
        # (vídeo US 11/12/2026: preto após a 1ª cena). Zoom em imagem = base.
        zoom_in_modifier = ""
        zoom_out_modifier = ""
    else:
        zoom_in_modifier = f"crop=w='iw/1.15':h='ih/1.15':x='(iw-ow)/2':y='(ih-oh)/2',scale={w}:{h}"
        zoom_out_modifier = f"crop=w='iw/1.05':h='ih/1.05':x='(iw-ow)/2':y='(ih-oh)/2',scale={w}:{h}"

    fx_map = {
        "zoom_in":      zoom_in_modifier,
        "zoom_out":     zoom_out_modifier,
        "glitch":       "hue=h='sin(2*PI*t)*30':s='1+0.3*sin(2*PI*t*3)',noise=alls=15:allf=t",
        "slow_motion":  f"setpts=1.5*PTS,fps=30,trim=duration={dur}",
        "freeze_frame": f"trim=end_frame=1,setpts=PTS*{int(dur*30)},fps=30,trim=duration={dur}",
        "split_screen": "",   # handled at assembly level, skip here
        "cut":          "",   # just a cut, no filter modifier
        "graph_reveal": "eq=contrast=1.15:saturation=1.2",
        "text_overlay": "",   # text is handled by PIL, not FFmpeg filter
        "highlight_circle": "eq=brightness=0.05:contrast=1.1",
    }

    modifier = fx_map.get(dominant, "")
    if modifier and modifier not in base_visual_fx:
        return base_visual_fx + "," + modifier

    return base_visual_fx


def render_video(job_data):
    job_id = job_data.get("job_id")
    script_obj = job_data.get("script_data", {})
    topic = script_obj.get("title") or job_data.get("topic") or "AI Secrets"
    script_text = script_obj.get("script_full") or script_obj.get("script") or f"Welcome to our story about {topic}. Today we explore the secrets of AI."
    
    print(f"\n🚀 [PRODUÇÃO] Job: {topic}")
    
    try:
        final_video_path = None
        temp_long = None
        check_render_cancellation(job_data, stage="narration")
        audio_path = os.path.join(OUTPUT_DIR, f"audio_{job_id}.mp3")
        VOICE_MAP = {"en-US": "en-US-GuyNeural", "pt-BR": "pt-BR-AntonioNeural", "es-ES": "es-ES-AlvaroNeural", "fr-FR": "fr-FR-HenriNeural", "de-DE": "de-DE-ConradNeural"}
        voice_id = VOICE_MAP.get(job_data.get("language", "en-US"), VOICE_DEFAULT)
        generate_voice_master(script_text, audio_path, voice=voice_id, language=job_data.get("language", "en-US"), job_data=job_data)

        check_render_cancellation(job_data, stage="subtitles")
        srt_path = generate_subtitles_locally(audio_path, job_id, known_text=script_text)
        if not srt_path: return False
        check_render_cancellation(job_data, stage="media_download")

        cenas = []
        demo_crops = []
        clip_durations = []
        
        # Piloto de oportunidade aprovada: cenas já vêm com asset
        # licenciado local materializado (local_asset_path +
        # proveniência). Não normalizar (perderia o caminho) e não
        # buscar b-roll/hook externo: só o asset aprovado entra.
        is_pilot = bool(job_data.get("opportunity_pilot")
                        or script_obj.get("opportunity_pilot"))
        if is_pilot:
            _all_scenes = script_obj.get("scenes", [])
            scenes_list = [dict(sc) for sc in _all_scenes
                           if isinstance(sc, dict)
                           and sc.get("local_asset_path")]
            if len(scenes_list) != len(_all_scenes):
                print("❌ [PILOTO] Cena sem asset licenciado local no job; render recusado sem descartar cena em silêncio.")
                return False
            if not scenes_list:
                print("❌ [PILOTO] Nenhuma cena licenciada local no job; render recusado sem buscar substituto.")
                return False
        else:
            # Normalização universal do contrato de cenas (suporta b_roll_visual, b_roll_query, narration, text)
            from shared.scene_normalizer import normalize_scenes
            scenes_list = normalize_scenes(script_obj.get("scenes", []), fallback_topic=topic)

        # Sprint 2.6 (Tarefa 2): Interpretação única do MasterAVPlan por job (stateless e segura)
        from desktop_worker.director_media_router import (
            interpret_director_plan_safe,
            build_scene_direction_index,
            resolve_scene_direction,
            build_hook_prompt,
            select_media_with_direction,
        )
        director_plan = interpret_director_plan_safe(
            {} if is_pilot else script_obj)
        dir_by_scene_id, dir_by_order = build_scene_direction_index(director_plan)
        
        # Extract per-scene visual_cues from Retention Engine output for micro-pacing
        scene_visual_cues = []
        for s in scenes_list:
            cues = s.get("visual_cues") or s.get("micro_cues") or []
            scene_visual_cues.append(cues if isinstance(cues, list) else [])
        
        from pysubs2 import load
        subs = load(srt_path)
        
        # Obter a duração real do áudio usando o FFmpeg para evitar cortes prematuros
        def get_audio_duration_via_ffmpeg(path):
            import subprocess
            import re
            try:
                res = run_monitored_subprocess([ffmpeg_exe, "-i", path], job_data=job_data, capture_output=True, text=True, stage="media_download")
                match = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", res.stderr)
                if match:
                    hours, minutes, seconds = match.groups()
                    dur = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
                    print(f"🎵 [AUDIO DURATION] Duração real detectada: {dur:.2f}s")
                    return dur
            except Exception as e:
                print(f"⚠️ Erro ao obter duração do áudio: {e}")
            return 60.0

        real_audio_dur = get_audio_duration_via_ffmpeg(audio_path)
        last_sub_end = (subs[-1].end / 1000.0) + 1.5 if len(subs) > 0 else 0
        # Auditoria 2026-12-16: max(audio, legenda+1.5) esticou o
        # MP4 p/ 65,9s com narracao de 59,2s (6,7s mudos). A
        # narracao e o relogio mestre; legenda alem do audio nao
        # alonga o video.
        total_audio_sec = real_audio_dur

        print(f"🎬 [Worker] Sincronizando {len(scenes_list)} cenas...")
        if len(scenes_list) == 0:
            print("⚠️ Nenhuma cena encontrada no roteiro. Criando cena padrão...")
            scenes_list = [{"timestamp": "0:00-0:10", "narration": script_text[:500], "b_roll_visual": topic, "b_roll_query": topic}]

        assigned_paths = []
        used_assets = set()
        
        def download_assets(scene, scene_index=0):
            check_render_cancellation(job_data, stage="media_download")
            if is_pilot:
                local_path = scene.get("local_asset_path")
                if not local_path or not os.path.exists(local_path):
                    print(f"❌ [PILOTO] Cena {scene_index}: asset licenciado local ausente ({local_path}); sem busca substituta.")
                    return None, None
                used_assets.add(local_path)
                assigned_paths.append(local_path)
                return local_path, None
            # Prioridade de B-roll: 1. b_roll_visual, 2. b_roll_query, 3. fallback topic. Nunca 'AI technology' silencioso.
            visual_kw = (
                scene.get("b_roll_visual")
                or scene.get("b_roll_query")
                or (topic if topic else "cinematic documentary background")
            )
            sfx_cue = scene.get("sfx_cue", "none")
            scene_text = scene.get("narration") or scene.get("text", "")
            scene_direction = resolve_scene_direction(
                director_plan, dir_by_scene_id, dir_by_order, scene, scene_index
            )
            
            # ─── 1. HOOK QUALITY ENGINE: Cena 0 ultra impactante ───
            hook_prompt = None
            if scene_index == 0:
                if scene_direction is None:
                    print(f"🔥 [HOOK ENGINE] Gerando visual dramático sob medida para o gancho do vídeo (Tópico: '{topic}')")
                    legacy_hook_prompt, _ = build_hook_prompt(
                        topic=topic,
                        scene=scene,
                        scene_direction=None,
                        global_style=None,
                    )
                    safe_topic_id = hashlib.md5(topic.encode()).hexdigest()[:12]
                    hook_path = os.path.join(ASSETS_CACHE, f"hook_scene_{safe_topic_id}.jpg")

                    success = False
                    if os.path.exists(hook_path) and os.path.getsize(hook_path) > 15000:
                        success = True
                        print(f"✅ [HOOK ENGINE] Usando imagem do gancho já existente no cache: {hook_path}")
                    else:
                        success = generate_pollinations_image(legacy_hook_prompt, hook_path)

                    if success:
                        used_assets.add(hook_path)
                        p_sfx = fetch_sfx("cinematic impact") or fetch_sfx("impact")
                        assigned_paths.append(hook_path)
                        return hook_path, p_sfx
                    else:
                        print("⚠️ [HOOK ENGINE] Falha ao gerar via Pollinations. Caindo para busca padrão.")
                else:
                    # Director habilitado: constrói hook_prompt e delega ao roteador de mídia
                    # para respeitar visual_production_type e hierarquia de custo.
                    hook_prompt, _ = build_hook_prompt(
                        topic=topic,
                        scene=scene,
                        scene_direction=scene_direction,
                        global_style=director_plan.global_style if director_plan.enabled else None,
                    )

            # ─── 2. BUSCA NORMAL DE MÍDIA ───
            p_visual = None
            is_hook = (scene_index < 3 and not job_data.get("is_short", False))
            if scene_direction is not None:
                def _find_local_cache(kw, used_set):
                    import re
                    clean_kw_local = re.sub(r'[^\w\s]', '', kw.lower())
                    words_local = [w for w in clean_kw_local.split() if w not in {"a","an","the","and","or","of","with","in","on","at"}]
                    api_query_local = " ".join(words_local[:4]) if words_local else kw
                    safe_id_local = hashlib.md5(api_query_local.encode()).hexdigest()[:12]
                    cached_exact_local = os.path.join(ASSETS_CACHE, f"asset_{safe_id_local}.mp4")
                    if os.path.exists(cached_exact_local) and cached_exact_local not in used_set:
                        used_set.add(cached_exact_local)
                        return cached_exact_local
                    return None

                p_visual, _route_strategy = select_media_with_direction(
                    visual_kw=visual_kw,
                    scene_text=scene_text,
                    scene_index=scene_index,
                    scene_direction=scene_direction,
                    used_assets=used_assets,
                    assets_cache_dir=ASSETS_CACHE,
                    fetch_broll_fn=fetch_premium_broll,
                    generate_pollinations_fn=generate_pollinations_image,
                    find_local_cache_fn=_find_local_cache,
                    hook_prompt=hook_prompt,
                )
            elif is_hook:
                import re, glob
                clean_kw = re.sub(r'[^\w\s]', '', visual_kw.lower())
                words = [w for w in clean_kw.split() if w not in {"a","an","the","and","or","of","with","in","on","at"}]
                api_query = " ".join(words[:4]) if words else visual_kw
                safe_id = hashlib.md5(api_query.encode()).hexdigest()[:12]
                cached_exact = os.path.join(ASSETS_CACHE, f"asset_{safe_id}.mp4")
                if os.path.exists(cached_exact) and cached_exact not in used_assets:
                    used_assets.add(cached_exact)
                    p_visual = cached_exact
                else:
                    p_visual = fetch_premium_broll(visual_kw, set(used_assets))
            else:
                p_visual = fetch_premium_broll(visual_kw, used_assets)

            # ─── 3. CONVERT REPETITION LIMIT ENGINE (MÁXIMO 2 REPETIÇÕES CONSECUTIVAS) ───
            attempts = 0
            temp_banned = set()
            import re
            
            while p_visual and len(assigned_paths) >= 2 and assigned_paths[-1] == p_visual and assigned_paths[-2] == p_visual and attempts < 3:
                attempts += 1
                print(f"⚠️ [REPETIÇÃO DETECTADA] Cenas consecutivas repetindo a mesma mídia: {os.path.basename(p_visual)}")
                print(f"🔄 Forçando variação na cena {scene_index} (Tentativa {attempts})...")
                
                temp_banned.add(p_visual)
                combined_used = used_assets.union(temp_banned)
                
                # Tenta buscar uma variação com palavra-chave alternativa do próprio texto ou tema do vídeo
                words_in_text = [w for w in re.sub(r'[^\w\s]', '', scene_text.lower()).split() if len(w) > 4]
                alternative_kw = " ".join(words_in_text[:3]) if words_in_text else topic
                
                p_visual = fetch_premium_broll(alternative_kw, combined_used)
                
            # Se após as tentativas normais ainda for repetido,
            # ou se a mídia for nula, geramos uma imagem novinha por IA com o conteúdo da narração da cena
            if (p_visual and len(assigned_paths) >= 2 and assigned_paths[-1] == p_visual and assigned_paths[-2] == p_visual) or not p_visual:
                print(f"🧠 [WORKER VARIATION] Gerando imagem de IA para cena {scene_index} para evitar repetição!")
                
                words_clean = [w for w in re.sub(r'[^\w\s]', '', scene_text.lower()).split() if len(w) > 3 and w not in {"para", "como", "mais", "sobre", "with", "shows", "then", "cuts"}]
                scene_summary = " ".join(words_clean[:8]) if words_clean else visual_kw
                
                safe_scene_id = hashlib.md5(f"{scene_text}_{scene_index}".encode()).hexdigest()[:12]
                fallback_ia_path = os.path.join(ASSETS_CACHE, f"scene_var_{safe_scene_id}.jpg")
                
                success_var = False
                if os.path.exists(fallback_ia_path) and os.path.getsize(fallback_ia_path) > 15000:
                    success_var = True
                    print(f"✅ [WORKER VARIATION] Usando variação de imagem já existente: {fallback_ia_path}")
                else:
                    scene_prompt = f"cinematic detailed illustration of {scene_summary}, technical concept art, dramatic style, trending on artstation"
                    success_var = generate_pollinations_image(scene_prompt, fallback_ia_path)
                    
                if success_var:
                    p_visual = fallback_ia_path
                    print(f"   ✅ [WORKER VARIATION] Imagem gerada com sucesso: {fallback_ia_path}")
                else:
                    print("   ⚠️ [WORKER VARIATION] Falha ao gerar Pollinations. Mantendo mídia atual para segurança.")

            used_assets.add(p_visual)
            assigned_paths.append(p_visual)
            
            # Força SFX 'whoosh' para transição se for cena > 0 e o roteiro não definiu SFX específico!
            if scene_index > 0 and sfx_cue == "none":
                p_sfx = fetch_sfx("whoosh")
            else:
                p_sfx = fetch_sfx(sfx_cue) if sfx_cue != "none" else None
                
            return p_visual, p_sfx

        # Execução síncrona para garantir que 'used_assets' e 'assigned_paths' impeçam repetições
        downloaded_assets_list = [download_assets(s, idx) for idx, s in enumerate(scenes_list)]

        downloaded_paths = [a[0] for a in downloaded_assets_list]
        sfx_paths = [a[1] for a in downloaded_assets_list]
        
        # Injeção Inteligente de SFX de fallback para silêncios pós-transições
        # Piloto: sem SFX buscado fora (Freesound, licença/proveniência
        # não registrada) — só narração + cenas licenciadas.
        for idx in range(len(sfx_paths) if not is_pilot else 0):
            if sfx_paths[idx] is None:
                # Se ainda for None por algum motivo ou se for uma transição importante
                scene_text = str(scenes_list[idx].get("narration") or "").lower()
                is_transition_word = any(w in scene_text for w in ["mais", "criação", "entretanto", "porém", "mais voici", "cependant", "toutefois", "but", "however", "yet"])
                if idx > 0 and (idx % 3 == 0 or is_transition_word):
                    try:
                        sfx_paths[idx] = fetch_sfx("whoosh")
                        print(f"🎵 [SFX AUTO-INJECT] Injetando SFX 'whoosh' na cena {idx} para transição fluida.")
                    except Exception as e:
                        print(f"⚠️ Falha ao auto-injetar SFX whoosh: {e}")

        for i, (scene, p) in enumerate(zip(scenes_list, downloaded_paths)):
            # Calcula a duração da cena para o fallback
            try:
                ts_raw = scene.get("timestamp", "0:00-0:10")
                parts_ts = ts_raw.split("-")
                def _to_sec(t):
                    t = str(t).strip().replace("s", "")
                    if ":" in t:
                        m, s = t.split(":")
                        return int(m) * 60 + float(s)
                    return float(t)
                scene_dur = max(_to_sec(parts_ts[1]) - _to_sec(parts_ts[0]), 5)
            except:
                scene_dur = 5

            def _make_animated_fallback(dur, idx):
                """Gera vídeo de fallback animado via FFmpeg geq para evitar tela preta/estática."""
                fb_path = os.path.join(OUTPUT_DIR, f"fallback_anim_{job_id}_{idx}.mp4")
                if os.path.exists(fb_path):
                    return fb_path
                # Cores cyberpunk vibrantes (azul/ciano/roxo) com gradientes espaciais e temporais de alta entropia
                geq_r = "50+40*sin(T*1.2+X/60)"
                geq_g = "20+20*cos(T*1.5+Y/50)"
                geq_b = "160+90*sin(T*0.8+(X+Y)/100)"
                cmd = [
                    ffmpeg_exe, "-y",
                    "-f", "lavfi",
                    "-i", f"nullsrc=size=1280x720:rate=30:duration={dur}",
                    "-vf", f"geq=r='{geq_r}':g='{geq_g}':b='{geq_b}',format=yuv420p",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-an", fb_path
                ]
                try:
                    res = run_monitored_subprocess(cmd, job_data=job_data, capture_output=True, text=True, timeout=120, stage="scene_processing")
                    if res.returncode == 0:
                        return fb_path
                except Exception:
                    pass
                # Fallback-do-fallback: ruído analógico cinemático de alta intensidade sobre fundo roxo cyberpunk escuro
                cmd2 = [
                    ffmpeg_exe, "-y",
                    "-f", "lavfi",
                    "-i", f"color=c=0x1a153a:size=1280x720:rate=30:duration={dur}",
                    "-vf", "noise=alls=25:allf=t,format=yuv420p",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-an", fb_path
                ]
                try:
                    run_monitored_subprocess(cmd2, job_data=job_data, capture_output=True, text=True, timeout=120, stage="scene_processing")
                    return fb_path
                except Exception:
                    return None

            if not p and is_pilot:
                # Asset licenciado sumiu: aborta. Background animado
                # seria cena substituta sem licença/proveniência.
                print(f"❌ [PILOTO] Cena {i}: asset licenciado ausente; render abortado sem substituto.")
                return False
            if not p:
                print(f"🚨 [CENA {i}] B-roll não encontrado. Gerando background animado...")
                p = _make_animated_fallback(scene_dur, i)

            if not p or not os.path.exists(p):
                print(f"🚨 [CENA {i}] Gerando background animado (fallback final)...")
                p = _make_animated_fallback(scene_dur, i)

            if not p or not os.path.exists(p):
                print(f"⚠️ [CENA {i}] Todos os fallbacks falharam. Pulando cena.")
                continue

            cenas.append(p)
            _dcrop = scene.get('demo_crop_top_ratio') if isinstance(scene, dict) else None
            if _dcrop is None and isinstance(scene, dict) and (
                    (scene.get('selected_asset') or {}).get('source') == 'demo_real'
                    or scene.get('demo_first') or scene.get('proof_demo_excerpt')):
                # Demo sem ratio propagado: padrao seguro remove
                # barra/banner do topo (prova 21:26), nunca zero.
                _dcrop = 0.12
            demo_crops.append(_dcrop)
            try:
                ts = scene.get("timestamp", "0:00-0:10")
                parts = ts.split("-")
                def to_sec(t):
                    t = str(t).strip().replace("s", "")
                    if ":" in t:
                        m, s = t.split(":")
                        return int(m) * 60 + float(s)
                    return float(t)
                dur = to_sec(parts[1]) - to_sec(parts[0])
                clip_durations.append(max(dur, 2))
            except: clip_durations.append(5)
        
        if not cenas: 
            print("❌ [RENDER ABORTED] Nenhuma cena visual disponível.")
            return False
        
        # Definido aqui para estar disponível tanto no CTA quanto na renderização
        is_short_job = job_data.get("type") == "SHORT"
        
        # ⚡ INJEÇÃO DE CONTEÚDO FINAL (VÍDEOS LONGOS)
        # Piloto: nada injetado — as 7 cenas aprovadas (incl. CTA) são
        # o vídeo; afiliado vai na descrição/comentário, sem cena extra.
        if not is_short_job and not is_pilot:
            # 1. Injeção de QUIZ (se existir no roteiro)
            quiz_data = script_obj.get("quiz")
            if quiz_data and isinstance(quiz_data, dict):
                print(f"🧠 [Worker] Injetando cena de QUIZ no final...")
                quiz_frame = generate_quiz_frame(quiz_data, job_id, job_data)
                if quiz_frame:
                    cenas.append(quiz_frame)
                    demo_crops.append(None)
                    sfx_paths.append(fetch_sfx("ding") or None)
                    clip_durations.append(15) # 15 segundos para o quiz
            
            # 2. Injeção de CTA de AFILIADO
            injected_url = job_data.get("injected_affiliate_url") or job_data.get("injected_url") or ""
            if injected_url:
                print(f"💰 [Worker] Injetando CTA de Afiliado...")
                cta_affiliate_result = download_assets({
                    "b_roll_visual": "person pointing to computer screen smiling excited link in bio",
                    "sfx_cue": "whoosh"
                }, scene_index=999)
                if cta_affiliate_result and cta_affiliate_result[0]:
                    cenas.append(cta_affiliate_result[0])
                    demo_crops.append(None)
                    sfx_paths.append(cta_affiliate_result[1])
                    clip_durations.append(12)
            
            # 3. Injeção de CTA de INSCRIÇÃO (Garantia)
            last_scene_visual = str(scenes_list[-1].get("b_roll_visual") or "").lower() if scenes_list else ""
            if "subscribe" not in last_scene_visual and "inscri" not in last_scene_visual:
                print("📣 [CTA] Injetando cena de inscrição final...")
                cta_result = download_assets({
                    "b_roll_visual": "youtube subscribe like comment notification bell animation",
                    "sfx_cue": "notification"
                }, scene_index=1000)
                if cta_result and cta_result[0]:
                    cenas.append(cta_result[0])
                    demo_crops.append(None)
                    sfx_paths.append(cta_result[1])
                    clip_durations.append(10)
                    print("   ✅ Cenas finais injetadas com sucesso!")


        
        # Ajuste de tempo
        ratio = total_audio_sec / sum(clip_durations)
        clip_durations = [d * ratio for d in clip_durations]

        # Pacing Dinâmico: Corte estrito de 4.5s.
        # Planos dinâmicos do manual já vêm únicos de 5-8s: fatiar
        # em 4.5s repetiria o MESMO asset (causa do piloto chato),
        # então o teto aqui é 8s e nenhum plano é repetido.
        new_cenas = []
        new_durations = []
        new_sfx = []
        new_demo_crops = []
        # Dinâmico: NUNCA fatiar (repetiria o mesmo asset se o TTS
        # alongar o áudio); plano único fica como está.
        MAX_DUR = float("inf") if job_data.get("dynamic_shots") else 4.5
        for c, d, sfx, dcrop in zip(cenas, clip_durations, sfx_paths + [None]*(max(0, len(cenas)-len(sfx_paths))), demo_crops + [None]*(max(0, len(cenas)-len(demo_crops)))):
            while d > MAX_DUR:
                new_cenas.append(c)
                new_durations.append(MAX_DUR)
                new_sfx.append(sfx)
                new_demo_crops.append(dcrop)
                sfx = None  # Toca o sfx apenas na primeira parte do corte
                d -= MAX_DUR
            if d > 0:
                new_cenas.append(c)
                new_durations.append(d)
                new_sfx.append(sfx)
                new_demo_crops.append(dcrop)
        
        cenas = new_cenas
        clip_durations = new_durations
        sfx_paths = new_sfx
        demo_crops = new_demo_crops

        # 1. RENDERIZAÇÃO
        check_render_cancellation(job_data, stage="scene_processing")
        mood = script_obj.get("music_mood", "suspense")
        
        # Para SHORT principal: gera a thumb ANTES para injeta-la nos primeiros 0.5s
        short_thumb_path = None
        if is_short_job:
            try:
                from agents.designer.thumbnail_generator import orchestrate_thumbnail_generation
                print("🎨 [SHORT PRINCIPAL] Gerando Thumbnail 9:16 para cena inicial...")
                lang = job_data.get("language", "en-US")
                thumb_res = orchestrate_thumbnail_generation(
                    job_id=job_id, title=topic, language=lang,
                    niche="Tech", video_file_path=None, is_short=True
                )
                short_thumb_path = thumb_res.get("selected_thumbnail", {}).get("path") if thumb_res else None
                if short_thumb_path:
                    print(f"   ✅ Thumb gerada: {short_thumb_path}")
            except Exception as e:
                print(f"   ⚠️ Thumb do Short Principal não gerada: {e}")
        
        # Inject visual cues into job_data so assemble_production can read them
        # scene_visual_cues is aligned with cenas[] after pacing/dedup expansion
        job_data["_scene_visual_cues"] = scene_visual_cues
        # Alinhado com cenas[] apos skip/injecoes/pacing, nao com
        # scenes_list (crop na cena errada se algo for pulado).
        job_data["_scene_demo_crop"] = demo_crops

        # Sprint 2.6 (Tarefa 3): Injeta direções cinematográficas por cena (apenas quando Director ativo)
        if director_plan.enabled:
            job_data["_scene_directions"] = [
                resolve_scene_direction(director_plan, dir_by_scene_id, dir_by_order, s, idx)
                for idx, s in enumerate(scenes_list)
            ]

        if not assemble_production(
            job_id, cenas, audio_path, srt_path, topic, clip_durations, total_audio_sec,
            job_data=job_data,
            is_short=is_short_job, music_mood=mood, sfx_paths=sfx_paths,
            thumb_path=short_thumb_path
        ):
            if isinstance(job_data.get("_pilot_result"), dict) and \
                    not job_data["_pilot_result"].get("failure_stage"):
                _record_render_failure(
                    job_data, "assemble_production",
                    "montagem FFmpeg retornou falha")
            return False



        # 2. DEFINIÇÃO DA ESTRUTURA DE PASTAS (DATA / PAÍS)
        check_render_cancellation(job_data, stage="final_assembly")
        # Pega a data do agendamento ou por padrão: AMANHÃ
        # (O usuário solicitou para gerar os errados hoje e deixar o agendamento pra amanhã)
        pub_date = datetime.now() + timedelta(days=1)
        if job_data.get("scheduled_at"):
            try:
                iso_str = job_data.get("scheduled_at").replace('Z', '+00:00')
                pub_date = datetime.fromisoformat(iso_str)
            except: pass
        # Piloto/prova: hoje America/Sao_Paulo (nao amanha/UTC).
        from cloud_hub.manual_dynamic import output_date_folder
        date_folder = output_date_folder(job_data, is_pilot=is_pilot)
        
        # Mapeia idioma para pasta de país
        LANG_TO_COUNTRY = {"en-US": "US", "pt-BR": "BR", "es-ES": "ES", "fr-FR": "FR", "de-DE": "DE"}
        country_code = LANG_TO_COUNTRY.get(job_data.get("language", "en-US"), "US")
        
        # Caminho final: videos_finais/02-05-2026/US/
        final_dest_dir = os.path.join(OUTPUT_DIR, date_folder, country_code)
        os.makedirs(final_dest_dir, exist_ok=True)

        # Caminhos temporários (onde o assemble_production salvou)
        temp_long = os.path.join(OUTPUT_DIR, f"final_{job_id}.mp4")

        # Caminhos definitivos
        prefix = "video_short_principal" if is_short_job else "video_longo"
        final_video_path = os.path.join(final_dest_dir, f"{prefix}_{job_id}.mp4")
        # SRT NÃO fica ao lado do MP4 com o mesmo nome: players (VLC etc.)
        # auto-carregam o sidecar em branco por cima da legenda amarela já
        # queimada = legenda duplicada. Fica em legendas/ p/ upload/QC.
        srt_dest_dir = os.path.join(final_dest_dir, "legendas")
        os.makedirs(srt_dest_dir, exist_ok=True)
        final_srt_path = os.path.join(srt_dest_dir, f"{prefix}_{job_id}.srt")
        
        # Move os vídeos e legendas para a pasta organizada
        import shutil
        if os.path.exists(temp_long): shutil.move(temp_long, final_video_path)
        if os.path.exists(srt_path): shutil.move(srt_path, final_srt_path)
        
        shorts_paths = []
        if not is_short_job:
            for i in range(1, 4):
                temp_short = os.path.join(OUTPUT_DIR, f"shorts_{i}_{job_id}.mp4")
                final_short = os.path.join(final_dest_dir, f"video_short_{i}_{job_id}.mp4")
                if os.path.exists(temp_short):
                    shutil.move(temp_short, final_short)
                    shorts_paths.append((i, final_short))

        # 3. THUMBNAIL (Salva direto na pasta organizada)
        thumb_path = os.path.join(final_dest_dir, f"thumb_{job_id}.jpg")
        if is_pilot:
            # Piloto: thumbnail aprovada/variantes locais já vêm do
            # comando de produção; nenhuma chamada OpenRouter/HF aqui
            # (teto 0) e pendente não bloqueia o render.
            raw_thumb_path = job_data.get("thumbnail_path")
            if raw_thumb_path and os.path.exists(raw_thumb_path):
                shutil.copy2(raw_thumb_path, thumb_path)
            else:
                thumb_path = raw_thumb_path or thumb_path
                print("🎨 [PILOTO] Thumbnail pending_derik (variantes locais no pacote); render segue sem thumb selecionada.")
        else:
            from agents.designer.thumbnail_generator import orchestrate_thumbnail_generation
            print(f"🎨 [Worker] Gerando Thumbnail na pasta {country_code}...")
            thumb_results = orchestrate_thumbnail_generation(
                job_id=job_id, title=topic, language=job_data.get("language", "en-US"),
                niche=job_data.get("niche", "Money"), video_file_path=final_video_path
            )
            # Move a thumb para a pasta final se ela foi gerada em outro lugar
            raw_thumb_path = thumb_results.get("selected_thumbnail", {}).get("path")
            if raw_thumb_path and os.path.exists(raw_thumb_path):
                shutil.move(raw_thumb_path, thumb_path)
        
        # 4. DATA DE AGENDAMENTO (Para o Uploader)
        scheduled_at = pub_date if job_data.get("scheduled_at") else None
        # 4. AFILIADO (Busca profunda em todos os campos possíveis)
        injected_url = (
            job_data.get("injected_affiliate_url") or 
            job_data.get("injected_url") or 
            script_obj.get("cta_link") or 
            script_obj.get("affiliate_url") or 
            ""
        )
        
        pinned_comment = None
        if injected_url:
            print(f"💰 [MONETIZAÇÃO] Link de afiliado injetado: {injected_url}")
            pinned_comment = f"🚀 Start your AI Empire here: {injected_url}"
        else:
            print("⚠️ [AVISO] Nenhum link de afiliado encontrado para este trabalho.")

        # 3.4 QUALITY GATE: veta cenas pretas / legenda duplicada
        check_render_cancellation(job_data, stage="qc_black_subtitle")
        gate_ok, gate_reason = quality_gate_black_and_subtitle(
            final_video_path, duration_sec=total_audio_sec
        )
        if isinstance(job_data.get("_pilot_result"), dict):
            job_data["_pilot_result"].update({
                "final_video_path": final_video_path,
                "thumbnail_path": thumb_path if os.path.exists(thumb_path) else None,
                "qc_gate": gate_reason,
                "black_frame_samples": int(
                    (__import__("re").search(
                        r"(\d+)/(\d+) amostras", gate_reason)
                     or [0, 0])[1])})
        if not gate_ok:
            print(f"❌ [QUALITY GATE] Vídeo vetado: {gate_reason}")
            return "FAILED_QC"
        print(f"✅ [QUALITY GATE] {gate_reason}")
        _v_dur, _a_dur = probe_stream_durations(final_video_path)
        # Probe falhou = duracao desconhecida reprova; nunca
        # comparar o audio consigo mesmo (review PR #35).
        _sync_ok, _sync_reason = sync_gate(_v_dur, _a_dur)
        if isinstance(job_data.get("_pilot_result"), dict):
            job_data["_pilot_result"]["sync_gate"] = _sync_reason
            job_data["_pilot_result"]["video_seconds"] = _v_dur
            job_data["_pilot_result"]["audio_seconds"] = _a_dur
        if not _sync_ok:
            print(f"❌ [SYNC GATE] Vídeo vetado: {_sync_reason}")
            return "FAILED_QC"
        print(f"✅ [SYNC GATE] {_sync_reason}")

        # 3.5 CONTROLE DE QUALIDADE (QC LOCAL)
        # Prova de 60s do manual: só ritmo p/ Derik aprovar; QC de
        # duração STANDARD_10MIN não se aplica e nada publica.
        if job_data.get("proof_seconds"):
            print("🎬 [PROVA 60s] Ritmo pronto p/ revisão de Derik; "
                  "sem QC de duração, sem upload/publicação.")
            meta_path = os.path.join(final_dest_dir,
                                     f"metadata_{job_id}.txt")
            if isinstance(job_data.get("_pilot_result"), dict):
                job_data["_pilot_result"].update({
                    "metadata_path": meta_path,
                    "proof_seconds": job_data.get("proof_seconds")})
            try:
                with open(meta_path, "w", encoding="utf-8") as f:
                    f.write(f"TITLE: {topic}\nPROOF_SECONDS: "
                            f"{job_data.get('proof_seconds')}\n"
                            "UPLOAD: disabled (proof only)\n")
            except Exception:
                pass
            return True
        check_render_cancellation(job_data, stage="qc")
        from agents.validator.qc_agent import ValidatorAgent
        print("🔍 [Worker] Executando Agente Validador Local antes do Upload...")
        
        # Para jobs do tipo SHORT, validamos o primeiro short gerado
        check_path = final_video_path
        if job_data.get("type") == "SHORT" and shorts_paths:
            check_path = shorts_paths[0][1]
            
        validator = ValidatorAgent(
            session=None, 
            job=job_data, 
            video_path=check_path, 
            thumbnail_path=thumb_path,
            srt_path=final_srt_path if job_data.get("type") != "SHORT" else None,
            channel_language=job_data.get("language", "en-US"),
            production_profile=job_data.get("production_profile")
        )
        if not validator.execute_quality_control():
            print("❌ [Worker] Vídeo REPROVADO no controle de qualidade. Abortando upload.")
            try:
                if is_pilot:
                    raise RuntimeError("piloto local: sem report-status externo")
                worker_id_env = os.getenv("WORKER_ID") or os.getenv("COMPUTERNAME", "local-worker-01")
                worker_tok_env = os.getenv("WORKER_AUTH_TOKEN", "")
                headers = {"X-Worker-ID": worker_id_env}
                if worker_tok_env:
                    headers["Authorization"] = f"Bearer {worker_tok_env}"
                requests.post(
                    f"{CLOUD_HUB_URL}/worker/report-status/{job_id}",
                    json={
                        "job_id": str(job_id),
                        "attempt_id": str(job_data.get("attempt_id", "")),
                        "fencing_token": int(job_data.get("fencing_token", 0)),
                        "status": "FAILED",
                        "error": "Reprovado pelo Validator local.",
                    },
                    headers=headers,
                    timeout=10,
                )
            except: pass
            return "FAILED_QC"

        # 4. FILA DE UPLOAD DESABILITADA ATÉ HOMOLOGAÇÃO DO PROMPT 4
        # ALLOW_CONTROLLED_UPLOAD_QUEUE sozinho NÃO autoriza upload.
        # Nenhuma chamada a publish_video_to_youtube ocorre no fluxo de renderização.
        # O material final permanece disponível em final_dest_dir para revisão humana (AWAITING_APPROVAL).
        if os.getenv("ALLOW_CONTROLLED_UPLOAD_QUEUE", "").strip().lower() in {"1", "true"}:
            print(
                f"🛑 [UPLOAD BLOQUEADO] ALLOW_CONTROLLED_UPLOAD_QUEUE ignorado para job {job_id}: "
                "upload automático desabilitado até aprovação humana explícita (Prompt 4)."
            )
        
        # [NOVO] Escreve um arquivo de metadata para revisão/upload humano
        meta_path = os.path.join(final_dest_dir, f"metadata_{job_id}.txt")
        if isinstance(job_data.get("_pilot_result"), dict):
            job_data["_pilot_result"]["metadata_path"] = meta_path
        try:
            with open(meta_path, "w", encoding="utf-8") as f:
                f.write(f"TITLE: {topic}\n")
                f.write("="*40 + "\n")
                f.write(f"DESCRIPTION:\n{script_obj.get('description', '')}\n")
                f.write("="*40 + "\n")
                f.write(f"TAGS: {', '.join(script_obj.get('tags', []))}\n")
                f.write("="*40 + "\n")
                f.write(f"PINNED COMMENT:\n{pinned_comment}\n")
        except: pass
        
        # 5. LIMPEZA DE TEMPORÁRIOS
        try:
            if os.path.exists(audio_path): os.remove(audio_path)
            # Mantemos os vídeos finais e SRT pois a fila de upload ainda vai usá-los!
            # Mantemos os vídeos finais pois a fila de upload ainda vai usá-los!
            # Mas podemos limpar arquivos de filtro extras se sobraram
        except: pass
        
        check_render_cancellation(job_data, stage="qc_post")
        return True

    except RenderCancelledError as cancel_err:
        print(f"🛑 [RENDER CANCELADO] {cancel_err}")
        # Garante ausência de artefato final válido após cancelamento
        for partial_path in (final_video_path, temp_long):
            try:
                if partial_path and os.path.exists(partial_path):
                    os.remove(partial_path)
            except Exception:
                pass
        return "ABORTED_OWNERSHIP_LOST"

    except Exception as e:
        print(f"❌ [ERRO NO RENDER] {e}")
    return False

MAX_DAILY_VIDEOS = 24
QUOTA_FILE = "quota_tracker.json"

# Configurações de Escala para vídeos longos (>12 min)
MIN_SCENES = 60
MAX_SCENES = 200

def get_daily_quota():
    today = date.today().isoformat()
    if os.path.exists(QUOTA_FILE):
        try:
            with open(QUOTA_FILE, "r") as f:
                data = json.load(f)
                if data.get("date") == today:
                    return data.get("count", 0)
        except: pass
    return 0

def increment_daily_quota():
    today = date.today().isoformat()
    count = get_daily_quota() + 1
    with open(QUOTA_FILE, "w") as f:
        json.dump({"date": today, "count": count}, f)
    return count

def execute_claimed_job(
    job: dict,
    *,
    cloud_hub_url: Optional[str] = None,
    worker_headers: Optional[dict] = None,
    heartbeat_interval_seconds: Optional[float] = None,
    render_fn=None,
    http_post=None,
    watchdog_job_object=None,
    on_ownership_lost=None,
) -> dict:
    """
    Executa um job reivindicado com heartbeat real em thread dedicada (JobHeartbeatManager),
    proteção de fencing_token, interrupção segura integrada ao Watchdog em caso de perda
    de lease/fencing, e encerramento obrigatório em AWAITING_APPROVAL (sem upload).
    """
    from desktop_worker.heartbeat_manager import JobHeartbeatManager
    from desktop_worker.render_job_guard import RenderAttemptJobGuard

    hub_url = (cloud_hub_url or CLOUD_HUB_URL).rstrip("/")
    headers = dict(worker_headers or {})
    post_fn = http_post or requests.post
    renderer = render_fn or render_video

    jid = str(job["job_id"])
    aid = str(job["attempt_id"])
    ftok = int(job["fencing_token"])
    wid = str(job.get("worker_id") or headers.get("X-Worker-ID") or os.getenv("WORKER_ID") or "local-worker-01")
    tid = str(job.get("tenant_id") or "")
    cid = str(job.get("channel_id") or "")

    # Cria um Windows Job Object real vinculado à identidade canônica da tentativa
    # quando nenhum watchdog_job_object externo for injetado.
    owns_job_guard = False
    active_job_guard = watchdog_job_object
    if active_job_guard is None and os.name == "nt":
        active_job_guard = RenderAttemptJobGuard(
            job_id=jid,
            attempt_id=aid,
            fencing_token=ftok,
            worker_id=wid,
            tenant_id=tid,
            channel_id=cid,
        )
        owns_job_guard = True

    def _report(status_name: str, error: Optional[str] = None) -> tuple[bool, int]:
        if hb.ownership_lost:
            return False, 409
        payload = {
            "job_id": jid,
            "attempt_id": aid,
            "fencing_token": ftok,
            "status": status_name,
        }
        if error is not None:
            payload["error"] = error
        res = post_fn(
            f"{hub_url}/worker/report-status/{jid}",
            json=payload,
            headers=headers,
            timeout=15,
        )
        code = getattr(res, "status_code", 500)
        if code in {401, 403, 404, 409}:
            hb._trigger_ownership_loss(
                reason=f"report-status({status_name}) rejeitado (HTTP {code})",
                status_code=code,
            )
            return False, code
        return (code == 200), code

    hb = JobHeartbeatManager(
        cloud_hub_url=hub_url,
        job_id=jid,
        attempt_id=aid,
        fencing_token=ftok,
        headers=headers,
        interval_seconds=heartbeat_interval_seconds,
        http_post=post_fn,
        watchdog_job_object=active_job_guard,
        on_ownership_lost=on_ownership_lost,
    )

    reported_states = []
    hb.start()
    try:
        ok_proc, _ = _report("PROCESSING")
        if not ok_proc or hb.ownership_lost:
            return {
                "outcome": "OWNERSHIP_LOST",
                "heartbeat_count": hb.heartbeat_count,
                "ownership_lost": True,
                "loss_reason": hb.loss_reason,
                "watchdog_terminated": hb.watchdog_terminated,
                "reported_states": reported_states,
            }
        reported_states.append("PROCESSING")

        # Injeta sinais de aborto, heartbeat e Windows Job Object real no job para cancelamento seguro
        job_ctx = dict(job)
        job_ctx["_abort_event"] = hb.ownership_lost_event
        job_ctx["_heartbeat_manager"] = hb
        if isinstance(active_job_guard, RenderAttemptJobGuard):
            job_ctx["_job_guard"] = active_job_guard

        success = renderer(job_ctx)

        if hb.ownership_lost:
            print(
                f"🛑 [Worker] Propriedade do job {jid} perdida durante render ({hb.loss_reason}). "
                "Interrompendo sem reportar novos estados."
            )
            return {
                "outcome": "OWNERSHIP_LOST",
                "heartbeat_count": hb.heartbeat_count,
                "ownership_lost": True,
                "loss_reason": hb.loss_reason,
                "watchdog_terminated": hb.watchdog_terminated,
                "reported_states": reported_states,
            }

        if success is True:
            for next_st in ("RENDERED", "QC_PENDING", "QC_APPROVED", "AWAITING_APPROVAL"):
                ok_st, _ = _report(next_st)
                if not ok_st or hb.ownership_lost:
                    return {
                        "outcome": "OWNERSHIP_LOST",
                        "heartbeat_count": hb.heartbeat_count,
                        "ownership_lost": True,
                        "loss_reason": hb.loss_reason,
                        "watchdog_terminated": hb.watchdog_terminated,
                        "reported_states": reported_states,
                    }
                reported_states.append(next_st)
            print(f"📤 [Worker] Job {jid} concluído localmente e em AWAITING_APPROVAL (publicação controlada)")
            return {
                "outcome": "AWAITING_APPROVAL",
                "heartbeat_count": hb.heartbeat_count,
                "ownership_lost": False,
                "loss_reason": None,
                "watchdog_terminated": hb.watchdog_terminated,
                "reported_states": reported_states,
            }

        if success != "FAILED_QC" and not hb.ownership_lost:
            ok_fail, _ = _report("FAILED", error="Render failed")
            if ok_fail:
                reported_states.append("FAILED")
        return {
            "outcome": "FAILED",
            "heartbeat_count": hb.heartbeat_count,
            "ownership_lost": hb.ownership_lost,
            "loss_reason": hb.loss_reason,
            "watchdog_terminated": hb.watchdog_terminated,
            "reported_states": reported_states,
        }
    finally:
        hb.stop()
        if owns_job_guard and active_job_guard is not None:
            try:
                active_job_guard.close()
            except Exception:
                pass


def start_worker():
    _ensure_runtime_initialized()
    print("=============================================")
    print("=============================================")
    
    # [NOVO] Carrega metas do .env
    DAILY_TARGET = int(os.getenv("DAILY_LONG_TARGET", 3))
    
    while True:
        try:
            # 1. Verifica Cotas Diárias via DB (Modo Standalone)
            from sqlmodel import Session, create_engine, select, func
            from cloud_hub.models import VideoJob
            
            engine = create_engine(os.getenv("DATABASE_URL"))
            today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
            
            with Session(engine) as session:
                stmt = select(func.count(VideoJob.id)).where(
                    VideoJob.video_type == "LONG",
                    VideoJob.created_at >= today
                )
                long_count = session.exec(stmt).one()
                
                print(f"📊 [COTA] Progresso hoje: {long_count}/{DAILY_TARGET} vídeos longos.")
                
                if long_count < DAILY_TARGET:
                    print(f"⚡ [AUTO-SEED] Cota insuficiente. Gerando novos temas virais...")
                    from viral_scout import ViralScout
                    from cloud_hub.models import Channel
                    
                    # Pega o primeiro canal ativo
                    channel = session.exec(select(Channel).where(Channel.active == True)).first()
                    if channel:
                        scout = ViralScout()
                        region = channel.market_region or "US"
                        trends = scout.get_viral_videos(niche=channel.niche, region=region, days=7)
                        
                        # Cria os jobs faltantes
                        needed = DAILY_TARGET - long_count
                        for t in trends[:needed]:
                            new_job = VideoJob(
                                channel_id=channel.id,
                                tenant_id=channel.tenant_id,
                                topic=t["title"],
                                status="PENDING",
                                video_type="LONG",
                                target_language=channel.language
                            )
                            session.add(new_job)
                        session.commit()
                        print(f"✅ [AUTO-SEED] {needed} novos jobs de elite injetados na fila.")

            worker_id_env = os.getenv("WORKER_ID") or os.getenv("COMPUTERNAME", "local-worker-01")
            worker_tok_env = os.getenv("WORKER_AUTH_TOKEN", "")
            worker_headers = {"X-Worker-ID": worker_id_env}
            if worker_tok_env:
                worker_headers["Authorization"] = f"Bearer {worker_tok_env}"

            response = requests.post(
                f"{CLOUD_HUB_URL}/worker/next-job/{WORKER_REGION}",
                headers=worker_headers,
                timeout=30,
            )
            if response.status_code == 200:
                job = response.json()
                if job and "job_id" in job and "attempt_id" in job:
                    result = execute_claimed_job(
                        job,
                        cloud_hub_url=CLOUD_HUB_URL,
                        worker_headers=worker_headers,
                    )
                    if result.get("outcome") == "AWAITING_APPROVAL":
                        increment_daily_quota()
                        cooldown = random.randint(600, 900)
                        print(f"⏳ [THROTTLING] Resfriando CPU por {cooldown // 60} minutos...")
                        time.sleep(cooldown)

            elif response.status_code == 404:
                print(f"[{time.strftime('%H:%M:%S')}] 😴 Sem tarefas. Quota atual: {get_daily_quota()}/{MAX_DAILY_VIDEOS}")
        except Exception as e:
            print(f"⚠️ Erro: {e}")
        time.sleep(20)

WORKER_OPERATIONAL_STATE = {
    "operational_failure": False,
    "last_shutdown": None,
}


def shutdown_worker_reconciler(reconciler=None, timeout: float = 5.0) -> dict:
    """Executa o shutdown do reconciliador mantendo estado de falha operacional explícito."""
    if reconciler is None:
        from desktop_worker.render_job_guard import get_unconfirmed_termination_reconciler
        reconciler = get_unconfirmed_termination_reconciler()
    shutdown_res = reconciler.shutdown(timeout=timeout)
    clean = bool(shutdown_res.get("clean", False))
    WORKER_OPERATIONAL_STATE["operational_failure"] = not clean
    WORKER_OPERATIONAL_STATE["last_shutdown"] = shutdown_res
    if not clean:
        print(
            f"❌ [FALHA OPERACIONAL] Encerramento do worker com pendências de reconciliação: "
            f"status={shutdown_res.get('containment_status')} "
            f"remaining_pids={shutdown_res.get('remaining_pids')} "
            f"thread_alive={shutdown_res.get('thread_alive')}"
        )
    return shutdown_res


if __name__ == "__main__":
    try:
        start_worker()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            shutdown_worker_reconciler(timeout=5.0)
        except Exception as exc:
            WORKER_OPERATIONAL_STATE["operational_failure"] = True
            print(f"❌ [FALHA OPERACIONAL] Erro no shutdown do reconciliador: {exc}")