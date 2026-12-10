"""
Testes automatizados — Correção Complementar: Ordem de Carregamento do Ambiente (v2.7.6)

Cobre obrigatoriamente os cenários A, B, C, D e E:
A. `.env` contendo DATABASE_URL de produção e `.env.homolog` contendo SQLite isolado:
   - Iniciar em FACTORY_ENV=homologation.
   - Comprovar que a configuração efetiva é exclusivamente a de homologação.
   - Comprovar que nenhuma conexão com o banco de produção é iniciada.
B. Variáveis de sistema operacional previamente definidas:
   - Comprovar a precedência documentada (OS env > arquivo de ambiente selecionado quando override=False).
   - Comprovar que valores incompatíveis provocam bloqueio seguro (EnvironmentIsolationError).
C. Importação de GlobalScheduler:
   - Comprovar que importar o módulo não carrega `.env` implicitamente.
D. Inicialização de Factory Service:
   - Comprovar que o ambiente é carregado antes da criação do engine.
   - Comprovar que uma configuração inválida bloqueia o startup.
E. Processos filhos:
   - Comprovar que recebem a configuração de homologação correta.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from shared.env_loader import (
    EnvironmentIsolationError,
    get_active_env_summary,
    load_environment,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _write_prod_and_homolog_env_files(base_dir: Path) -> tuple[Path, Path, Path]:
    """
    Cria em `base_dir`:
      - `.env` com DATABASE_URL e segredos de PRODUÇÃO (PostgreSQL remoto)
      - `.env.homolog` com SQLite isolado e flags de homologação seguras
    Retorna (prod_env_path, homolog_env_path, sqlite_db_path).
    """
    prod_env = base_dir / ".env"
    prod_env.write_text(
        "\n".join([
            "FACTORY_ENV=production",
            "DATABASE_URL=postgresql://prod_user:prod_secret@prod-db.neon.tech:5432/dark_channel_prod",
            "CLOUD_HUB_URL=https://dark-channel-factory.vercel.app",
            "OUTPUT_DIR=videos_finais",
            "LOGS_DIR=output/logs",
            "DRY_RUN=false",
            "SKIP_UPLOAD=false",
            "MOCK_LLM=false",
            "YOUTUBE_CLIENT_SECRETS_FILE=client_secret_1.json",
            "YOUTUBE_TOKEN_FILE=credentials/youtube_token.json",
            "PROD_ONLY_MARKER=SHOULD_NEVER_BE_LOADED_IN_HOMOLOG",
        ]) + "\n",
        encoding="utf-8",
    )

    homolog_dir = base_dir / "homolog_data"
    (homolog_dir / "output").mkdir(parents=True, exist_ok=True)
    (homolog_dir / "logs").mkdir(parents=True, exist_ok=True)
    (homolog_dir / "credentials").mkdir(parents=True, exist_ok=True)
    sqlite_db_path = homolog_dir / "factory_homolog.db"

    homolog_env = base_dir / ".env.homolog"
    homolog_env.write_text(
        "\n".join([
            "FACTORY_ENV=homologation",
            f"DATABASE_URL=sqlite:///{sqlite_db_path.as_posix()}",
            "CLOUD_HUB_URL=http://127.0.0.1:8000",
            f"OUTPUT_DIR={(homolog_dir / 'output').as_posix()}",
            f"LOGS_DIR={(homolog_dir / 'logs').as_posix()}",
            "DRY_RUN=true",
            "SKIP_UPLOAD=true",
            "MOCK_LLM=true",
            f"YOUTUBE_CLIENT_SECRETS_FILE={(homolog_dir / 'credentials' / 'client_secrets.homolog.json').as_posix()}",
            f"YOUTUBE_TOKEN_FILE={(homolog_dir / 'credentials' / 'youtube_token.homolog.json').as_posix()}",
            "HOMOLOG_ONLY_MARKER=EXCLUSIVE_HOMOLOG_CONFIG_OK",
        ]) + "\n",
        encoding="utf-8",
    )
    return prod_env, homolog_env, sqlite_db_path


def _clean_subproc_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """
    Cria um ambiente limpo de variáveis operacionais do projeto para testar o bootstrap real
    em subprocesso sem interferência da sessão atual do pytest.
    """
    keys_to_strip = {
        "FACTORY_ENV",
        "FACTORY_ENV_FILE",
        "DATABASE_URL",
        "CLOUD_HUB_URL",
        "OUTPUT_DIR",
        "LOGS_DIR",
        "DRY_RUN",
        "SKIP_UPLOAD",
        "MOCK_LLM",
        "YOUTUBE_CLIENT_SECRETS_FILE",
        "YOUTUBE_TOKEN_FILE",
        "YOUTUBE_TOKEN_FILE_DE",
        "YOUTUBE_TOKEN_FILE_ES",
        "YOUTUBE_TOKEN_FILE_FR",
        "CREDENTIALS_DIR",
        "PROD_ONLY_MARKER",
        "HOMOLOG_ONLY_MARKER",
    }
    env = {k: v for k, v in os.environ.items() if k not in keys_to_strip}
    existing_py_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(REPO_ROOT) + (os.pathsep + existing_py_path if existing_py_path else "")
    if extra:
        env.update(extra)
    return env


# =============================================================================
# TESTE A — .env (produção) + .env.homolog (SQLite isolado) em FACTORY_ENV=homologation
# =============================================================================
def test_a_homologation_uses_exclusively_homolog_env_and_never_connects_to_prod(tmp_path: Path):
    """
    Cenário A:
    - `.env` no diretório de trabalho contém DATABASE_URL de produção (PostgreSQL) e PROD_ONLY_MARKER.
    - `.env.homolog` contém SQLite isolado e HOMOLOG_ONLY_MARKER.
    - Inicia em FACTORY_ENV=homologation (mesmo importando GlobalScheduler antes ou via factory_service).
    - Comprova que a configuração efetiva é exclusivamente a de homologação.
    - Comprova que nenhuma conexão com o banco de produção é iniciada (hook em sqlalchemy.create_engine
      e socket.connect).
    """
    _, _, sqlite_db = _write_prod_and_homolog_env_files(tmp_path)

    probe_script = tmp_path / "probe_test_a.py"
    probe_script.write_text(
        "import json, os, socket, sys\n"
        "import sqlalchemy\n"
        "created_urls = []\n"
        "orig_create_engine = sqlalchemy.create_engine\n"
        "def tracked_create_engine(url, *args, **kwargs):\n"
        "    url_str = str(url)\n"
        "    created_urls.append(url_str)\n"
        "    if 'postgres' in url_str.lower() or 'neon.tech' in url_str.lower():\n"
        "        raise AssertionError(f'Tentativa de criar engine de produção detectada: {url_str}')\n"
        "    return orig_create_engine(url, *args, **kwargs)\n"
        "sqlalchemy.create_engine = tracked_create_engine\n"
        "import sqlmodel\n"
        "sqlmodel.create_engine = tracked_create_engine\n"
        "\n"
        "orig_connect = socket.socket.connect\n"
        "def guard_socket_connect(self, address):\n"
        "    host = address[0] if isinstance(address, tuple) else str(address)\n"
        "    if 'neon.tech' in str(host) or '5432' in str(address):\n"
        "        raise AssertionError(f'Conexão de rede para banco de produção detectada: {address}')\n"
        "    return orig_connect(self, address)\n"
        "socket.socket.connect = guard_socket_connect\n"
        "\n"
        "# Importa GlobalScheduler e depois carrega ambiente via shared.env_loader\n"
        "from agents.orchestrator.global_scheduler import GlobalScheduler\n"
        "from shared.env_loader import load_environment, get_active_env_summary\n"
        "from pathlib import Path\n"
        "state = load_environment(base_dir=Path.cwd())\n"
        "eng = sqlmodel.create_engine(os.environ['DATABASE_URL'])\n"
        "sched = GlobalScheduler(eng)\n"
        "with eng.connect() as conn:\n"
        "    pass\n"
        "eng.dispose()\n"
        "out = {\n"
        "    'environment': state.environment,\n"
        "    'env_file': Path(state.env_file).name if state.env_file else None,\n"
        "    'database_url': os.environ.get('DATABASE_URL'),\n"
        "    'prod_marker': os.environ.get('PROD_ONLY_MARKER'),\n"
        "    'homolog_marker': os.environ.get('HOMOLOG_ONLY_MARKER'),\n"
        "    'dry_run': os.environ.get('DRY_RUN'),\n"
        "    'skip_upload': os.environ.get('SKIP_UPLOAD'),\n"
        "    'mock_llm': os.environ.get('MOCK_LLM'),\n"
        "    'created_urls': created_urls,\n"
        "    'summary': get_active_env_summary(),\n"
        "}\n"
        "print('TEST_A_JSON=' + json.dumps(out))\n",
        encoding="utf-8",
    )

    env = _clean_subproc_env({"FACTORY_ENV": "homologation"})
    proc = subprocess.run(
        [sys.executable, str(probe_script)],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert proc.returncode == 0, f"Subprocess failed:\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}"
    line = next(l for l in proc.stdout.splitlines() if l.startswith("TEST_A_JSON="))
    payload = json.loads(line.split("TEST_A_JSON=", 1)[1])

    assert payload["environment"] == "homologation"
    assert payload["env_file"] == ".env.homolog"
    assert payload["database_url"] == f"sqlite:///{sqlite_db.as_posix()}"
    assert payload["prod_marker"] is None, "Variável de .env (produção) jamais pode ser carregada em homologation!"
    assert payload["homolog_marker"] == "EXCLUSIVE_HOMOLOG_CONFIG_OK"
    assert payload["dry_run"] == "true"
    assert payload["skip_upload"] == "true"
    assert payload["mock_llm"] == "true"
    assert payload["created_urls"] == [f"sqlite:///{sqlite_db.as_posix()}"]


# =============================================================================
# TESTE B — Variáveis de sistema operacional previamente definidas
# =============================================================================
def test_b_os_env_precedence_preserved_and_incompatible_os_values_block_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """
    Cenário B:
    1. Precedência documentada: variáveis já definidas no sistema operacional NÃO são sobrescritas
       indiscriminadamente por `load_environment()` (override=False por padrão).
       Se o OS definir um caminho SQLite de homologação customizado e válido, ele prevalece sobre o
       valor do arquivo `.env.homolog`.
    2. Bloqueio seguro: se o OS tiver variáveis previamente definidas com valores incompatíveis com
       homologation (ex.: DATABASE_URL de produção PostgreSQL, DRY_RUN=false, CLOUD_HUB_URL externo,
       credencial de produção), `load_environment()` não faz override silencioso e BLOQUEIA a
       inicialização com `EnvironmentIsolationError`.
    """
    _, homolog_env, _ = _write_prod_and_homolog_env_files(tmp_path)

    for var in (
        "FACTORY_ENV", "FACTORY_ENV_FILE", "DATABASE_URL", "CLOUD_HUB_URL",
        "OUTPUT_DIR", "LOGS_DIR", "DRY_RUN", "SKIP_UPLOAD", "MOCK_LLM",
        "YOUTUBE_CLIENT_SECRETS_FILE", "YOUTUBE_TOKEN_FILE", "CUSTOM_OS_VAR",
    ):
        monkeypatch.delenv(var, raising=False)

    # B.1: Variável do SO compatível com homologation tem precedência sobre .env.homolog (override=False)
    custom_os_db = f"sqlite:///{(tmp_path / 'homolog_data' / 'os_override_homolog.db').as_posix()}"
    monkeypatch.setenv("FACTORY_ENV", "homologation")
    monkeypatch.setenv("DATABASE_URL", custom_os_db)
    monkeypatch.setenv("CUSTOM_OS_VAR", "from_os_environment")

    state = load_environment(base_dir=tmp_path)
    assert state.environment == "homologation"
    assert state.env_file == homolog_env.resolve()
    assert os.environ["DATABASE_URL"] == custom_os_db
    assert os.environ["CUSTOM_OS_VAR"] == "from_os_environment"

    # B.2: Variável do SO incompatível (DATABASE_URL de produção) -> bloqueio seguro!
    monkeypatch.setenv("DATABASE_URL", "postgresql://prod_user:secret@prod.neon.tech/prod_db")
    with pytest.raises(EnvironmentIsolationError, match="DATABASE_URL em homologation"):
        load_environment(base_dir=tmp_path)

    # B.3: Variável do SO incompatível (SKIP_UPLOAD=false pré-definida no SO) -> bloqueio seguro!
    monkeypatch.setenv("DATABASE_URL", custom_os_db)
    monkeypatch.setenv("SKIP_UPLOAD", "false")
    with pytest.raises(EnvironmentIsolationError, match="SKIP_UPLOAD"):
        load_environment(base_dir=tmp_path)

    # B.4: Variável do SO incompatível (CLOUD_HUB_URL remoto pré-definido no SO) -> bloqueio seguro!
    monkeypatch.setenv("SKIP_UPLOAD", "true")
    monkeypatch.setenv("CLOUD_HUB_URL", "https://dark-channel-factory.vercel.app")
    with pytest.raises(EnvironmentIsolationError, match="CLOUD_HUB_URL"):
        load_environment(base_dir=tmp_path)


# =============================================================================
# TESTE C — Importação de GlobalScheduler e módulos de runtime não carrega .env
# =============================================================================
def test_c_importing_global_scheduler_and_runtime_modules_does_not_load_dotenv(tmp_path: Path):
    """
    Cenário C:
    - Coloca um `.env` com marcadores e DATABASE_URL de produção no diretório atual (`cwd = tmp_path`).
    - Importa `agents.orchestrator.global_scheduler`, `migrate_db`, `shared.llm_client`,
      `shared.storage` e `orchestrator.queue_manager` em um processo Python limpo SEM chamar
      `load_environment()`.
    - Comprova que nenhum desses módulos carrega `.env` implicitamente no `import`.
    """
    _write_prod_and_homolog_env_files(tmp_path)

    probe_script = tmp_path / "probe_test_c.py"
    probe_script.write_text(
        "import json, os\n"
        "import agents.orchestrator.global_scheduler as gs\n"
        "import migrate_db\n"
        "import shared.llm_client\n"
        "import shared.ai_orchestrator\n"
        "import shared.storage\n"
        "import orchestrator.queue_manager\n"
        "import saas_manager\n"
        "import viral_scout\n"
        "import agents.media.audio_scout\n"
        "out = {\n"
        "    'DATABASE_URL': os.environ.get('DATABASE_URL'),\n"
        "    'PROD_ONLY_MARKER': os.environ.get('PROD_ONLY_MARKER'),\n"
        "    'HOMOLOG_ONLY_MARKER': os.environ.get('HOMOLOG_ONLY_MARKER'),\n"
        "    'CLOUD_HUB_URL': os.environ.get('CLOUD_HUB_URL'),\n"
        "}\n"
        "print('TEST_C_JSON=' + json.dumps(out))\n",
        encoding="utf-8",
    )

    env = _clean_subproc_env()
    proc = subprocess.run(
        [sys.executable, str(probe_script)],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert proc.returncode == 0, f"Subprocess failed:\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}"
    line = next(l for l in proc.stdout.splitlines() if l.startswith("TEST_C_JSON="))
    payload = json.loads(line.split("TEST_C_JSON=", 1)[1])

    assert payload["DATABASE_URL"] is None
    assert payload["PROD_ONLY_MARKER"] is None
    assert payload["HOMOLOG_ONLY_MARKER"] is None
    assert payload["CLOUD_HUB_URL"] is None


def test_c_static_audit_no_runtime_module_calls_load_dotenv_directly():
    """
    Auditoria estática AST: comprova que apenas `shared/env_loader.py` importa/chama `load_dotenv`
    entre todos os módulos de runtime revisados.
    """
    reviewed_modules = [
        "factory_service.py",
        "agents/orchestrator/global_scheduler.py",
        "migrate_db.py",
        "cloud_hub/main.py",
        "desktop_node.py",
        "shared/llm_client.py",
        "shared/ai_orchestrator.py",
        "shared/storage.py",
        "orchestrator/queue_manager.py",
        "orchestrator/main.py",
        "orchestrator/config.py",
        "database/db_manager.py",
        "setup_auth.py",
        "saas_manager.py",
        "viral_scout.py",
        "agents/media/audio_scout.py",
        "agents/copywriter/affiliate_links.py",
        "agents/monetization/amazon_scout.py",
        "agents/monetization/clickbank_scout.py",
        "agents/scout_miner/agent.py",
        "agents/scout_miner/youtube_trends.py",
        "agents/analyst_learning/agent.py",
        "agents/manager_analyst/agent.py",
        "agents/manager_analyst/analytics_monitor.py",
        "agents/manager_analyst/youtube_uploader.py",
        "agents/shorts_agent/agent.py",
        "agents/video_editor/agent.py",
        "agents/video_editor/media_fetcher.py",
        "desktop_worker/main.py",
        "channel_setup/channel_configurator.py",
    ]
    for rel_path in reviewed_modules:
        full_path = REPO_ROOT / rel_path
        source = full_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=rel_path)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "dotenv":
                pytest.fail(f"{rel_path} ainda importa de 'dotenv' na linha {node.lineno}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "load_dotenv":
                pytest.fail(f"{rel_path} ainda chama 'load_dotenv()' na linha {node.lineno}")


# =============================================================================
# TESTE D — Inicialização de Factory Service (ordem de bootstrap e bloqueio)
# =============================================================================
def test_d_factory_service_loads_env_before_imports_and_engine_and_blocks_invalid_config(tmp_path: Path):
    """
    Cenário D:
    1. Verifica na AST de `factory_service.py` que `load_environment()` é chamado ANTES de
       importar `GlobalScheduler`, `sqlmodel.create_engine` e antes de `engine = create_engine(...)`.
    2. Com `.env` (produção PostgreSQL) e `.env.homolog` (SQLite isolado) presentes, importar
       `factory_service` em `FACTORY_ENV=homologation` carrega `.env.homolog` antes de criar o
       `engine`, resultando em um engine SQLite isolado.
    3. Se a configuração de homologação for inválida (ex.: `.env.homolog` apontando para banco
       de produção ou flag `DRY_RUN=false`), o startup de `factory_service` é bloqueado
       imediatamente com erro (`returncode != 0`) ANTES de criar o engine.
    """
    # D.1: Verificação estrutural da ordem em factory_service.py
    fs_source = (REPO_ROOT / "factory_service.py").read_text(encoding="utf-8")
    tree = ast.parse(fs_source, filename="factory_service.py")

    load_env_line = None
    scheduler_import_line = None
    create_engine_call_line = None

    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            func = node.value.func
            if isinstance(func, ast.Name) and func.id == "load_environment":
                load_env_line = node.lineno
        elif isinstance(node, ast.ImportFrom) and node.module == "agents.orchestrator.global_scheduler":
            scheduler_import_line = node.lineno
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "engine":
                    create_engine_call_line = node.lineno

    assert load_env_line is not None, "load_environment() não encontrado no topo de factory_service.py"
    assert scheduler_import_line is not None
    assert create_engine_call_line is not None
    assert load_env_line < scheduler_import_line, (
        f"load_environment() (linha {load_env_line}) deve executar ANTES de importar GlobalScheduler (linha {scheduler_import_line})"
    )
    assert load_env_line < create_engine_call_line, (
        f"load_environment() (linha {load_env_line}) deve executar ANTES de create_engine (linha {create_engine_call_line})"
    )

    # D.2: Inicialização real de factory_service com .env (prod) e .env.homolog (SQLite)
    _, homolog_env, sqlite_db = _write_prod_and_homolog_env_files(tmp_path)

    probe_valid = tmp_path / "probe_factory_valid.py"
    probe_valid.write_text(
        "import json, os\n"
        "import factory_service\n"
        "out = {\n"
        "    'engine_url': str(factory_service.engine.url),\n"
        "    'dialect': factory_service.engine.dialect.name,\n"
        "    'factory_env': os.environ.get('FACTORY_ENV'),\n"
        "    'factory_env_file': os.environ.get('FACTORY_ENV_FILE'),\n"
        "    'prod_marker': os.environ.get('PROD_ONLY_MARKER'),\n"
        "}\n"
        "factory_service.engine.dispose()\n"
        "print('FACTORY_VALID_JSON=' + json.dumps(out))\n",
        encoding="utf-8",
    )

    env_valid = _clean_subproc_env({
        "FACTORY_ENV": "homologation",
        "FACTORY_ENV_FILE": str(homolog_env),
    })
    proc_valid = subprocess.run(
        [sys.executable, str(probe_valid)],
        cwd=str(tmp_path),
        env=env_valid,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc_valid.returncode == 0, f"STDERR={proc_valid.stderr}\nSTDOUT={proc_valid.stdout}"
    line = next(l for l in proc_valid.stdout.splitlines() if l.startswith("FACTORY_VALID_JSON="))
    data = json.loads(line.split("FACTORY_VALID_JSON=", 1)[1])
    assert data["dialect"] == "sqlite"
    assert data["engine_url"].replace("%3A", ":").replace("%3a", ":") == f"sqlite:///{sqlite_db.as_posix()}"
    assert data["factory_env"] == "homologation"
    assert data["prod_marker"] is None

    # D.3: Configuração inválida em .env.homolog bloqueia o startup ANTES de create_engine
    bad_homolog_env = tmp_path / ".env.homolog.invalid"
    bad_homolog_env.write_text(
        "\n".join([
            "FACTORY_ENV=homologation",
            "DATABASE_URL=postgresql://prod:secret@prod.neon.tech/prod",
            "CLOUD_HUB_URL=http://127.0.0.1:8000",
            f"OUTPUT_DIR={(tmp_path / 'homolog_data' / 'output').as_posix()}",
            f"LOGS_DIR={(tmp_path / 'homolog_data' / 'logs').as_posix()}",
            "DRY_RUN=true",
            "SKIP_UPLOAD=true",
            "MOCK_LLM=true",
        ]) + "\n",
        encoding="utf-8",
    )

    probe_invalid = tmp_path / "probe_factory_invalid.py"
    probe_invalid.write_text(
        "import sqlalchemy\n"
        "def _ forbid_engine(*a, **kw):\n"
        "    print('ENGINE_CREATED_UNEXPECTEDLY')\n"
        "    raise RuntimeError('create_engine should never be reached')\n"
        ,
        encoding="utf-8",
    )
    probe_invalid.write_text(
        "import sqlalchemy, sqlmodel\n"
        "def _forbid_engine(*a, **kw):\n"
        "    print('ENGINE_CREATED_UNEXPECTEDLY')\n"
        "    raise RuntimeError('create_engine should never be reached')\n"
        "sqlalchemy.create_engine = _forbid_engine\n"
        "sqlmodel.create_engine = _forbid_engine\n"
        "import factory_service\n",
        encoding="utf-8",
    )

    env_invalid = _clean_subproc_env({
        "FACTORY_ENV": "homologation",
        "FACTORY_ENV_FILE": str(bad_homolog_env),
    })
    proc_invalid = subprocess.run(
        [sys.executable, str(probe_invalid)],
        cwd=str(tmp_path),
        env=env_invalid,
        capture_output=True,
        text=True,
        timeout=30,
    )
    combined = (proc_invalid.stdout or "") + "\n" + (proc_invalid.stderr or "")
    assert proc_invalid.returncode != 0
    assert "EnvironmentIsolationError" in combined
    assert "ENGINE_CREATED_UNEXPECTEDLY" not in combined


# =============================================================================
# TESTE E — Processos filhos herdam e mantêm a configuração de homologação
# =============================================================================
def test_e_child_processes_inherit_and_keep_homologation_configuration(tmp_path: Path):
    """
    Cenário E:
    - O processo pai inicia em `FACTORY_ENV=homologation` no diretório `tmp_path` (onde existem
      tanto `.env` de produção quanto `.env.homolog` de homologação) e chama `load_environment()`.
    - O processo pai cria um processo filho (`subprocess.run`) que executa em OUTRO diretório de
      trabalho (onde existe um `.env` de produção) e também chama `load_environment()`.
    - Comprova que o processo filho recebe `FACTORY_ENV=homologation`, `FACTORY_ENV_FILE` apontando
      para o `.env.homolog` resolvido pelo pai e todas as variáveis de homologação intactas, sem
      contaminar-se pelo `.env` de produção.
    """
    _, homolog_env, sqlite_db = _write_prod_and_homolog_env_files(tmp_path)

    # Diretório separado para o processo filho com um .env de produção "armadilha"
    child_cwd = tmp_path / "child_workdir"
    child_cwd.mkdir()
    (child_cwd / ".env").write_text(
        "DATABASE_URL=postgresql://trap:trap@trap.prod/db\n"
        "PROD_ONLY_MARKER=CHILD_TRAP_TRIGGERED\n",
        encoding="utf-8",
    )

    child_script = child_cwd / "child_worker.py"
    child_script.write_text(
        "import json, os\n"
        "from shared.env_loader import load_environment, get_active_env_summary\n"
        "from agents.orchestrator.global_scheduler import GlobalScheduler\n"
        "state = load_environment()\n"
        "out = {\n"
        "    'child_env': state.environment,\n"
        "    'child_env_file': str(state.env_file),\n"
        "    'FACTORY_ENV': os.environ.get('FACTORY_ENV'),\n"
        "    'FACTORY_ENV_FILE': os.environ.get('FACTORY_ENV_FILE'),\n"
        "    'DATABASE_URL': os.environ.get('DATABASE_URL'),\n"
        "    'CLOUD_HUB_URL': os.environ.get('CLOUD_HUB_URL'),\n"
        "    'DRY_RUN': os.environ.get('DRY_RUN'),\n"
        "    'SKIP_UPLOAD': os.environ.get('SKIP_UPLOAD'),\n"
        "    'MOCK_LLM': os.environ.get('MOCK_LLM'),\n"
        "    'HOMOLOG_ONLY_MARKER': os.environ.get('HOMOLOG_ONLY_MARKER'),\n"
        "    'PROD_ONLY_MARKER': os.environ.get('PROD_ONLY_MARKER'),\n"
        "    'summary': get_active_env_summary(),\n"
        "}\n"
        "print('CHILD_JSON=' + json.dumps(out))\n",
        encoding="utf-8",
    )

    parent_script = tmp_path / "parent_runner.py"
    parent_script.write_text(
        "import subprocess, sys\n"
        "from pathlib import Path\n"
        "from shared.env_loader import load_environment\n"
        "load_environment(base_dir=Path.cwd())\n"
        f"res = subprocess.run([sys.executable, {str(child_script)!r}], cwd={str(child_cwd)!r}, capture_output=True, text=True, check=True)\n"
        "print(res.stdout)\n",
        encoding="utf-8",
    )

    env = _clean_subproc_env({"FACTORY_ENV": "homologation"})
    proc = subprocess.run(
        [sys.executable, str(parent_script)],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert proc.returncode == 0, f"Parent/child failed:\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}"
    line = next(l for l in proc.stdout.splitlines() if l.startswith("CHILD_JSON="))
    child_data = json.loads(line.split("CHILD_JSON=", 1)[1])

    assert child_data["child_env"] == "homologation"
    assert Path(child_data["child_env_file"]).resolve() == homolog_env.resolve()
    assert child_data["FACTORY_ENV"] == "homologation"
    assert Path(child_data["FACTORY_ENV_FILE"]).resolve() == homolog_env.resolve()
    assert child_data["DATABASE_URL"] == f"sqlite:///{sqlite_db.as_posix()}"
    assert child_data["CLOUD_HUB_URL"] == "http://127.0.0.1:8000"
    assert child_data["DRY_RUN"] == "true"
    assert child_data["SKIP_UPLOAD"] == "true"
    assert child_data["MOCK_LLM"] == "true"
    assert child_data["HOMOLOG_ONLY_MARKER"] == "EXCLUSIVE_HOMOLOG_CONFIG_OK"
    assert child_data["PROD_ONLY_MARKER"] is None
