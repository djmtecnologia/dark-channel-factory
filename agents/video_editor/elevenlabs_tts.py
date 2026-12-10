import os
import re
import threading
from typing import Callable, Optional
import requests
from shared.logger import get_logger

logger = get_logger(__name__)

# Configurações ElevenLabs (Multilingual v2)
ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY")
# Se vazio, usa a voz padrão (ex: Marcus/Adam). Se o usuário clonar o Cid Moreira, ele coloca o Voice ID aqui.
ELEVENLABS_VOICE_ID = os.getenv("ELEVENLABS_VOICE_ID", "pNInz6obpgDQGcFmaJcg") # Exemplo: Adam

_SECRET_REDACT_RE = re.compile(
    r"(xi-api-key|api[_-]?key|bearer|token|secret)\s*[=:]\s*([^\s'\"&,;]+)",
    re.IGNORECASE,
)


def _redact_secrets(text: str, api_key: Optional[str] = None) -> str:
    out = str(text or "")
    if api_key:
        out = out.replace(api_key, "[REDACTED]")
    out = _SECRET_REDACT_RE.sub(r"\1=[REDACTED]", out)
    return out


def _is_cancelled(
    cancel_event: Optional[threading.Event],
    ownership_check: Optional[Callable[[], bool]],
) -> bool:
    if cancel_event is not None and cancel_event.is_set():
        return True
    if ownership_check is not None:
        try:
            if not ownership_check():
                return True
        except Exception:
            return True
    return False


def generate_audio_elevenlabs(
    text: str,
    output_path: str,
    voice_id: str = None,
    *,
    cancel_event: Optional[threading.Event] = None,
    ownership_check: Optional[Callable[[], bool]] = None,
    timeout: float = 120.0,
    http_post: Optional[Callable[..., requests.Response]] = None,
) -> bool:
    """
    Gera narração usando ElevenLabs (Suporta Vozes Clonadas e Multilíngue).
    Suporta timeout explícito, propagação de cancelamento, verificação de ownership
    antes de persistir o artefato final e redação de credenciais em logs.
    """
    api_key = ELEVENLABS_API_KEY or os.getenv("ELEVENLABS_API_KEY")
    if not api_key:
        logger.error("❌ ELEVENLABS_API_KEY não configurada no .env!")
        return False

    if _is_cancelled(cancel_event, ownership_check):
        logger.warning("⚠️ [ElevenLabs] Geração cancelada antes da chamada HTTP (ownership perdido).")
        return False

    vid = voice_id or ELEVENLABS_VOICE_ID
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{vid}"

    headers = {
        "Accept": "audio/mpeg",
        "Content-Type": "application/json",
        "xi-api-key": api_key
    }

    # Usando o modelo multilingual v2 para suportar PT, EN, FR, ES, DE com a mesma voz clonada
    data = {
        "text": text,
        "model_id": "eleven_multilingual_v2",
        "voice_settings": {
            "stability": 0.5,
            "similarity_boost": 0.75,
            "style": 0.0,
            "use_speaker_boost": True
        }
    }

    post_fn = http_post or requests.post
    tmp_path = f"{output_path}.part"
    response = None

    try:
        logger.info(f"🎙️ [ElevenLabs] Solicitando geração de áudio (Voice ID: {vid})...")
        response = post_fn(
            url,
            json=data,
            headers=headers,
            timeout=(min(15.0, float(timeout)), float(timeout)),
            stream=True,
        )

        if _is_cancelled(cancel_event, ownership_check):
            logger.warning("⚠️ [ElevenLabs] Cancelado após resposta HTTP; descartando resultado.")
            return False

        if response.status_code == 200:
            with open(tmp_path, "wb") as f:
                for chunk in response.iter_content(chunk_size=4096):
                    if _is_cancelled(cancel_event, ownership_check):
                        logger.warning("⚠️ [ElevenLabs] Cancelado durante streaming; removendo parcial.")
                        return False
                    if chunk:
                        f.write(chunk)

            if _is_cancelled(cancel_event, ownership_check):
                logger.warning("⚠️ [ElevenLabs] Ownership perdido antes da persistência final; descartando artefato.")
                return False

            os.replace(tmp_path, output_path)
            logger.info("✅ [ElevenLabs] Áudio gerado com sucesso!")
            return True
        else:
            safe_body = _redact_secrets(getattr(response, "text", ""), api_key)[:500]
            logger.error(f"❌ [ElevenLabs] Erro na API: {response.status_code} - {safe_body}")
            return False

    except Exception as e:
        safe_err = _redact_secrets(str(e), api_key)
        logger.error(f"❌ [ElevenLabs] Falha de conexão: {safe_err}")
        return False
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
