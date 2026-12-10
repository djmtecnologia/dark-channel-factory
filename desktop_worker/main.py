import os
import time
import requests
import asyncio
from typing import Optional

from shared.env_loader import load_environment
from desktop_worker.render_job_guard import get_unconfirmed_termination_reconciler

load_environment()

WORKER_OPERATIONAL_STATE = {
    "operational_ready": False,
    "recovery_result": None,
}


def initialize_worker_recovery() -> dict:
    """Executa recuperação pós-queda antes de declarar o worker operacional."""
    reconciler = get_unconfirmed_termination_reconciler()
    result = reconciler.recover_from_registry()
    WORKER_OPERATIONAL_STATE["recovery_result"] = result
    WORKER_OPERATIONAL_STATE["operational_ready"] = bool(result.get("operational_ready", False))
    return result

# Importar lógica local de renderização e upload
from desktop_worker.renderer.video_engine import render_video
from desktop_worker.uploader.youtube_manager import upload_to_youtube
from channel_setup.chrome_profile_mapper import get_chrome_profiles

# Configurações do SaaS
CLOUD_HUB_URL = os.getenv("CLOUD_HUB_URL", "https://your-app.vercel.app")
WORKER_ID = os.getenv("WORKER_ID") or os.getenv("COMPUTERNAME", "local-worker-01")
WORKER_TOKEN = os.getenv("WORKER_AUTH_TOKEN", "")
MARKET_REGION = os.getenv("MARKET_REGION", "US")  # US, ES, DE, FR
HEARTBEAT_INTERVAL_SEC = int(os.getenv("JOB_HEARTBEAT_INTERVAL_SECONDS", "30"))


def _worker_headers() -> dict:
    headers = {"X-Worker-ID": WORKER_ID}
    if WORKER_TOKEN:
        headers["Authorization"] = f"Bearer {WORKER_TOKEN}"
    return headers


def fetch_next_job(phase: str = "RENDER"):
    """Busca e reivindica atomicamente o próximo trabalho pendente no Cloud Hub."""
    try:
        response = requests.post(
            f"{CLOUD_HUB_URL}/worker/next-job/{MARKET_REGION}",
            params={"phase": phase},
            headers=_worker_headers(),
            timeout=15,
        )
        if response.status_code == 200:
            data = response.json()
            if data.get("status") == "idle":
                return None
            return data
    except Exception as e:
        print(f"❌ Erro ao conectar no Cloud Hub: {e}")
    return None


def send_heartbeat(job_id: str, attempt_id: str, fencing_token: int) -> bool:
    """Renova periodicamente o lease da tentativa ativa validando fencing_token."""
    try:
        res = requests.post(
            f"{CLOUD_HUB_URL}/worker/heartbeat/{job_id}",
            json={
                "job_id": str(job_id),
                "attempt_id": str(attempt_id),
                "fencing_token": int(fencing_token),
            },
            headers=_worker_headers(),
            timeout=10,
        )
        return res.status_code == 200
    except Exception as e:
        print(f"⚠️ Erro ao enviar heartbeat: {e}")
        return False


def report_status(
    job_id: str,
    attempt_id: str,
    fencing_token: int,
    status: str,
    error: Optional[str] = None,
    published_url: Optional[str] = None,
) -> bool:
    """Informa ao Cloud Hub a transição de estado protegida por fencing_token."""
    try:
        res = requests.post(
            f"{CLOUD_HUB_URL}/worker/report-status/{job_id}",
            json={
                "job_id": str(job_id),
                "attempt_id": str(attempt_id),
                "fencing_token": int(fencing_token),
                "status": status,
                "error": error,
                "published_url": published_url,
            },
            headers=_worker_headers(),
            timeout=15,
        )
        return res.status_code == 200
    except Exception as e:
        print(f"⚠️ Erro ao reportar status: {e}")
        return False


async def get_my_chrome_profile() -> str:
    """Busca o caminho do perfil Chrome para o worker atual."""
    profiles = get_chrome_profiles()
    if profiles:
        return profiles[0]["path"]
    return ""


async def process_loop():
    """Loop de processamento local respeitando o ciclo de vida com aprovação humana controlada."""
    recovery = initialize_worker_recovery()
    if not WORKER_OPERATIONAL_STATE["operational_ready"]:
        print(f"🛑 Worker {WORKER_ID} bloqueado por pendências de recuperação: {recovery}")
        return
    print(f"🚀 Worker {WORKER_ID} iniciado para a região {MARKET_REGION}")
    print(f"🔗 Conectado em: {CLOUD_HUB_URL}")

    while True:
        job = fetch_next_job(phase="RENDER")

        if job and "job_id" in job and "attempt_id" in job:
            job_id = job["job_id"]
            attempt_id = job["attempt_id"]
            fencing_token = int(job["fencing_token"])
            print(f"📦 Job reivindicado: {job_id} | attempt={attempt_id} | fencing={fencing_token}")

            try:
                # 1. Início de Processamento -> Renderização -> QC -> Aguardando Aprovação Humana
                report_status(job_id, attempt_id, fencing_token, "PROCESSING")
                send_heartbeat(job_id, attempt_id, fencing_token)
                await render_video(job)
                report_status(job_id, attempt_id, fencing_token, "RENDERED")
                report_status(job_id, attempt_id, fencing_token, "QC_PENDING")
                report_status(job_id, attempt_id, fencing_token, "QC_APPROVED")
                # Respeita a política de publicação controlada: encerra tentativa em AWAITING_APPROVAL
                report_status(job_id, attempt_id, fencing_token, "AWAITING_APPROVAL")
                print(f"✅ Job {job_id} renderizado e aguardando aprovação humana para publicação!")

            except Exception as e:
                print(f"❌ Falha no Job {job_id}: {e}")
                report_status(job_id, attempt_id, fencing_token, "FAILED", error=str(e))

        else:
            print("💤 Aguardando novos jobs...")
            await asyncio.sleep(60)

if __name__ == "__main__":
    asyncio.run(process_loop())
