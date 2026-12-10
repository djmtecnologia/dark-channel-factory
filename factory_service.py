import re
import time
import os
import sys
import logging
import traceback
from logging.handlers import RotatingFileHandler
from datetime import datetime, timezone
import warnings
try:
    from requests.packages.urllib3.exceptions import DependencyWarning
    warnings.filterwarnings("ignore", category=DependencyWarning)
except: pass

from shared.env_loader import load_environment

load_environment()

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

log_file = open("factory_console.log", "a", encoding="utf-8")
sys.stdout = Tee(sys.stdout, log_file)
sys.stderr = Tee(sys.stderr, log_file)
from sqlmodel import Session, create_engine, SQLModel
from agents.orchestrator.global_scheduler import GlobalScheduler, configure_engine_for_scheduler

# --- CONFIGURAÇÃO DE LOGS COM ROTAÇÃO (Evita disco cheio) ---
LOG_FILE = os.path.join(os.path.abspath("."), "factory_errors.log")
rotating_handler = RotatingFileHandler(
    LOG_FILE, 
    maxBytes=5 * 1024 * 1024,  # 5MB por arquivo
    backupCount=3,              # Mantém 3 arquivos de backup
    encoding='utf-8'
)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s | %(levelname)s | %(message)s',
    handlers=[
        rotating_handler,
        logging.StreamHandler(sys.stdout)
    ]
)

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    logging.error("❌ CRÍTICO: DATABASE_URL não configurada no .env! O serviço não pode iniciar.")
    sys.exit(1)
engine = create_engine(DATABASE_URL)
configure_engine_for_scheduler(engine)

_SECRET_URL_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^/\s:@]+:)([^/\s@]+)(@)")
_SECRET_KEY_TOKENS = ("PASSWORD", "SECRET", "TOKEN", "API_KEY", "PRIVATE_KEY", "AUTH")


def _sanitize_secrets(text: str) -> str:
    """Remove credenciais de URLs e valores de variáveis sensíveis antes de registrar logs."""
    if not text:
        return text
    sanitized = _SECRET_URL_RE.sub(r"\1***\3", text)
    for key, val in os.environ.items():
        if not val or len(val) < 6:
            continue
        upper_key = key.upper()
        if any(tok in upper_key for tok in _SECRET_KEY_TOKENS):
            sanitized = sanitized.replace(val, "***REDACTED***")
    return sanitized


def run_service_loop():
    # Executa migrations obrigatórias (create_all não é usado como substituto de migration)
    logging.info("🗄️ Sincronizando banco de dados e executando migrations...")
    try:
        from migrate_db import migrate
        migrate(engine)
    except Exception:
        sanitized_tb = _sanitize_secrets(traceback.format_exc())
        logging.error(
            "❌ CRÍTICO: Falha ao executar migration do banco de dados. "
            "Inicialização bloqueada (nenhum fallback será aplicado).\n%s",
            sanitized_tb,
        )
        sys.exit(1)
    
    scheduler = GlobalScheduler(engine)
    
    # Inicializa o Agente de Áudio (Garante BGM/SFX antes de começar)
    try:
        from agents.media.audio_scout import AudioScout
        print("🎵 [Serviço] Preparando biblioteca de áudio sem direitos autorais...")
        scout = AudioScout()
        scout.download_theme_music()
    except Exception as e:
        print(f"⚠️ Alerta Audio Scout: {e}")

    print("=============================================")
    print("🛡️ DARK CHANNEL FACTORY - MODO SERVIÇO 24/7")
    print(f"📄 Logs de erro: {LOG_FILE}")
    print("=============================================")

    last_creation_check = 0
    
    while True:
        try:
            now_ts = time.time()
            
            # 1. Ciclo de Criação & Replicação (A cada 10 minutos - Pesado)
            if now_ts - last_creation_check > 600:
                logging.info("🕒 [Cron] Ciclo de criação e analytics (10min interval)...")
                scheduler.run_daily_cycle()
                scheduler.check_viral_and_replicate()
                last_creation_check = now_ts
            
            # 2. Recuperação de jobs abandonados + Processamento de IA (A cada 30 segundos - Leve)
            try:
                from cloud_hub.core.job_lifecycle import recover_abandoned_jobs
                with Session(engine) as rec_session:
                    recover_abandoned_jobs(rec_session)
            except Exception as rec_err:
                logging.warning(f"⚠️ Alerta na recuperação de jobs abandonados: {rec_err}")

            scheduler.process_pending_jobs()
            
            # Intervalo curto para o loop de IA ser ágil
            time.sleep(30) 

        except Exception as e:
            error_details = traceback.format_exc()
            logging.error(f"🚨 ERRO CRÍTICO NO SERVIÇO: {str(e)}")
            logging.error(f"Detalhes: \n{error_details}")
            
            # Espera um pouco antes de tentar reiniciar o loop
            time.sleep(60)

if __name__ == "__main__":
    try:
        run_service_loop()
    except KeyboardInterrupt:
        logging.info("🛑 Serviço encerrado manualmente.")
        sys.exit(0)
