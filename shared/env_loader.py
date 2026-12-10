"""
Carregador centralizado e isolado de ambiente — Dark Channel Factory v2.7.6

Regras de isolamento:
- Seleção explícita via FACTORY_ENV (homologation | development | production) ou FACTORY_ENV_FILE.
- Quando FACTORY_ENV=homologation:
  * Exige .env.homolog (ou FACTORY_ENV_FILE explícito), SEM fallback silencioso para .env.
  * Valida DATABASE_URL, CLOUD_HUB_URL, OUTPUT_DIR, LOGS_DIR, DRY_RUN, SKIP_UPLOAD e MOCK_LLM.
  * Bloqueia inicialização se apontar para banco/diretórios/credenciais de produção.
  * Garante que credenciais reais do YouTube não sejam utilizadas em homologação.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent

HOMOLOG_REQUIRED_VARS = (
    "DATABASE_URL",
    "CLOUD_HUB_URL",
    "OUTPUT_DIR",
    "LOGS_DIR",
    "DRY_RUN",
    "SKIP_UPLOAD",
    "MOCK_LLM",
)

HOMOLOG_SAFE_BOOL_VARS = ("DRY_RUN", "SKIP_UPLOAD", "MOCK_LLM")

PRODUCTION_DIR_MARKERS = (
    "app_data",
    "videos_finais",
    "bot_profile",
)

PRODUCTION_CREDENTIAL_MARKERS = (
    "client_secret_1.json",
    "client_secret_2.json",
    "client_secret_3.json",
    "client_secret_4.json",
    "token_en-us_secret_",
)


class EnvironmentIsolationError(RuntimeError):
    """Erro levantado quando o isolamento do ambiente de homologação é violado."""


@dataclass(frozen=True)
class LoadedEnvironment:
    environment: str
    env_file: Path | None
    loaded: bool


_LAST_LOADED: LoadedEnvironment | None = None


def _is_truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _normalize_path_str(raw: str) -> str:
    return raw.strip().strip('"').strip("'").replace("\\", "/").lower()


def _is_isolated_homolog_path(raw: str) -> bool:
    norm = _normalize_path_str(raw)
    if not norm:
        return False
    # Permite caminhos sob homolog_data, diretórios temporários de teste (pytest/tmp/temp)
    if any(marker in norm for marker in ("homolog_data", "homolog", "/tmp/", "/temp/", "pytest", "appdata/local/temp")):
        return True
    return False


def validate_homologation_isolation(env: Mapping[str, str] | None = None) -> None:
    """Valida que o ambiente de homologação está completamente isolado de produção."""
    source = os.environ if env is None else env

    # 1. Variáveis obrigatórias presentes e não vazias
    missing = [var for var in HOMOLOG_REQUIRED_VARS if not (source.get(var) or "").strip()]
    if missing:
        raise EnvironmentIsolationError(
            f"Variáveis obrigatórias ausentes em homologation: {', '.join(missing)}"
        )

    # 2. Flags de segurança obrigatórias
    for flag in HOMOLOG_SAFE_BOOL_VARS:
        if not _is_truthy(source.get(flag)):
            raise EnvironmentIsolationError(
                f"Em homologation, {flag} deve ser 'true' (valor atual inválido)."
            )

    # 3. DATABASE_URL não pode apontar para banco de produção
    db_url = (source.get("DATABASE_URL") or "").strip()
    db_lower = db_url.lower()
    if db_lower.startswith(("postgres://", "postgresql://", "mysql://", "mssql://")):
        raise EnvironmentIsolationError(
            "DATABASE_URL em homologation não pode apontar para banco remoto/produção."
        )
    if db_lower.startswith("sqlite"):
        sqlite_target = db_lower.split(":///", 1)[-1] if ":///" in db_lower else db_lower
        if ":memory:" not in sqlite_target:
            if any(prod in sqlite_target for prod in PRODUCTION_DIR_MARKERS) or not _is_isolated_homolog_path(sqlite_target):
                raise EnvironmentIsolationError(
                    "DATABASE_URL SQLite em homologation deve apontar para diretório isolado (ex: homolog_data/)."
                )
    else:
        raise EnvironmentIsolationError(
            "DATABASE_URL em homologation deve usar SQLite isolado."
        )

    # 4. CLOUD_HUB_URL deve ser local
    hub_url = (source.get("CLOUD_HUB_URL") or "").strip()
    parsed = urlparse(hub_url)
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise EnvironmentIsolationError(
            "CLOUD_HUB_URL em homologation deve apontar apenas para localhost/127.0.0.1."
        )

    # 5. Diretórios de saída e logs isolados
    for dir_var in ("OUTPUT_DIR", "LOGS_DIR"):
        raw_dir = (source.get(dir_var) or "").strip()
        norm_dir = _normalize_path_str(raw_dir)
        if any(prod in norm_dir for prod in PRODUCTION_DIR_MARKERS) or norm_dir in {"output", "./output", "output/logs", "./output/logs"}:
            raise EnvironmentIsolationError(
                f"{dir_var} em homologation não pode apontar para diretório de produção."
            )
        if not _is_isolated_homolog_path(raw_dir):
            raise EnvironmentIsolationError(
                f"{dir_var} em homologation deve estar dentro de diretório isolado (ex: homolog_data/)."
            )

    # 6. Credenciais do YouTube não podem apontar para credenciais reais de produção
    cred_vars = (
        "YOUTUBE_CLIENT_SECRETS_FILE",
        "YOUTUBE_TOKEN_FILE",
        "YOUTUBE_TOKEN_FILE_DE",
        "YOUTUBE_TOKEN_FILE_ES",
        "YOUTUBE_TOKEN_FILE_FR",
        "CREDENTIALS_DIR",
    )
    for var in cred_vars:
        val = (source.get(var) or "").strip()
        if not val:
            continue
        norm = _normalize_path_str(val)
        if any(marker in norm for marker in PRODUCTION_CREDENTIAL_MARKERS):
            raise EnvironmentIsolationError(
                f"{var} aponta para credencial real de produção, proibido em homologation."
            )
        if norm.startswith(("credentials/", "./credentials/", "youtube_token.json", "./youtube_token.json")):
            raise EnvironmentIsolationError(
                f"{var} aponta para diretório/arquivo de credenciais de produção."
            )
        if not _is_isolated_homolog_path(val):
            raise EnvironmentIsolationError(
                f"{var} em homologation deve estar dentro de diretório isolado (ex: homolog_data/credentials/)."
            )


def resolve_env_file(
    env_name: str | None = None,
    env_file: str | Path | None = None,
    base_dir: Path | None = None,
) -> tuple[str, Path]:
    """Resolve o ambiente ativo e o caminho do arquivo .env correspondente."""
    root = (base_dir or REPO_ROOT).resolve()
    active_env = (env_name or os.getenv("FACTORY_ENV") or "development").strip().lower()
    if active_env == "homolog":
        active_env = "homologation"

    if active_env not in {"homologation", "development", "production"}:
        raise EnvironmentIsolationError(
            f"FACTORY_ENV inválido: '{active_env}'. Valores permitidos: homologation, development, production."
        )

    explicit_file = env_file or os.getenv("FACTORY_ENV_FILE")
    if explicit_file:
        path = Path(explicit_file)
        if not path.is_absolute():
            path = root / path
        return active_env, path.resolve()

    if active_env == "homologation":
        return active_env, (root / ".env.homolog").resolve()

    return active_env, (root / ".env").resolve()


def load_environment(
    env_name: str | None = None,
    env_file: str | Path | None = None,
    *,
    base_dir: Path | None = None,
    override: bool = False,
    validate: bool = True,
) -> LoadedEnvironment:
    """
    Carrega explicitamente o arquivo de ambiente selecionado.
    Em modo homologation:
      - Não faz fallback silencioso para .env.
      - Falha se .env.homolog (ou FACTORY_ENV_FILE) não existir.
      - Propaga FACTORY_ENV e FACTORY_ENV_FILE para processos filhos.
      - Valida isolamento de homologação antes de retornar.
    """
    global _LAST_LOADED
    active_env, target_file = resolve_env_file(env_name=env_name, env_file=env_file, base_dir=base_dir)

    if active_env == "homologation":
        if not target_file.exists():
            raise EnvironmentIsolationError(
                f"Arquivo de ambiente de homologação não encontrado: {target_file}. "
                "Fallback silencioso para .env é proibido quando FACTORY_ENV=homologation."
            )
        loaded = bool(load_dotenv(dotenv_path=target_file, override=override))
        os.environ["FACTORY_ENV"] = "homologation"
        os.environ["FACTORY_ENV_FILE"] = str(target_file)
        if validate:
            validate_homologation_isolation(os.environ)
        state = LoadedEnvironment(environment=active_env, env_file=target_file, loaded=loaded)
        _LAST_LOADED = state
        return state

    if active_env == "production" and not target_file.exists():
        raise EnvironmentIsolationError(
            f"Arquivo de ambiente de produção não encontrado: {target_file}. "
            "Fallback silencioso é proibido quando FACTORY_ENV=production."
        )

    loaded = False
    if target_file.exists():
        loaded = bool(load_dotenv(dotenv_path=target_file, override=override))
        os.environ.setdefault("FACTORY_ENV", active_env)
        os.environ.setdefault("FACTORY_ENV_FILE", str(target_file))
    state = LoadedEnvironment(
        environment=active_env,
        env_file=target_file if target_file.exists() else None,
        loaded=loaded,
    )
    _LAST_LOADED = state
    return state


def get_active_env_summary() -> dict[str, str]:
    """Retorna resumo seguro (sem segredos) do ambiente carregado e variáveis operacionais."""
    loaded_file = str(_LAST_LOADED.env_file) if (_LAST_LOADED and _LAST_LOADED.env_file) else "none"
    return {
        "FACTORY_ENV": os.getenv("FACTORY_ENV", "development"),
        "LOADED_ENV_FILE": loaded_file,
        "DATABASE_URL": "sqlite (isolated)" if "sqlite" in (os.getenv("DATABASE_URL", "").lower()) else "configured (redacted)",
        "CLOUD_HUB_URL": os.getenv("CLOUD_HUB_URL", ""),
        "OUTPUT_DIR": os.getenv("OUTPUT_DIR", ""),
        "LOGS_DIR": os.getenv("LOGS_DIR", ""),
        "DRY_RUN": os.getenv("DRY_RUN", ""),
        "SKIP_UPLOAD": os.getenv("SKIP_UPLOAD", ""),
        "MOCK_LLM": os.getenv("MOCK_LLM", ""),
    }
