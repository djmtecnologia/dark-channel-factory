"""
Testes automatizados — Prompt 1: Segurança, Configuração e Baseline (v2.7.6)
Cobre:
1. Ausência de credenciais no pacote (.gitignore e create_zip.py)
2. Carregamento de configuração e caminhos configuráveis de credenciais
3. Variáveis obrigatórias ausentes (sem vazamento de valores)
4. Caminhos Windows (drive, espaços, barras invertidas e permissões)
5. Logs sem segredos (SecretRedactingFilter e redact_secrets)
"""
from __future__ import annotations

import importlib
import io
import json
import logging
import zipfile
from pathlib import Path

import pytest

from create_zip import create_project_zip
from scripts.windows_diagnostics import (
    DiagnosticReport,
    check_directory_permissions,
    check_python_and_arch,
    normalize_windows_path,
    validate_required_env,
)
from shared.env_loader import (
    EnvironmentIsolationError,
    get_active_env_summary,
    load_environment,
    validate_homologation_isolation,
)
from shared.logger import SecretRedactingFilter, redact_secrets

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_package_excludes_all_credential_and_session_artifacts(tmp_path: Path):
    """Garante que o empacotador ZIP exclui tokens, client_secrets, .env, DBs, logs e sessões."""
    src = tmp_path / "pkg"
    src.mkdir()
    (src / "app.py").write_text("print('ok')\n", encoding="utf-8")
    (src / ".env.example").write_text("FACTORY_ENV=development\n", encoding="utf-8")
    (src / ".env").write_text("GEMINI_API_KEY=AIzaDummySecretValue1234567890\n", encoding="utf-8")
    (src / ".env.local").write_text("ADMIN_PASS=super_secret\n", encoding="utf-8")
    (src / "client_secret_1.json").write_text(json.dumps({"installed": {"client_secret": "dummy"}}), encoding="utf-8")
    (src / "token_en-US_secret_1.json").write_text(json.dumps({"refresh_token": "1//dummy_refresh"}), encoding="utf-8")
    (src / "youtube_token.json").write_text(json.dumps({"access_token": "ya29.dummy"}), encoding="utf-8")
    (src / "factory_console.log").write_text("log line\n", encoding="utf-8")
    (src / "factory_console_.log.bak").write_text("bak line\n", encoding="utf-8")
    (src / "jobs.db").write_bytes(b"SQLite format 3\x00")

    bot_dir = src / "bot_profile" / "Default"
    bot_dir.mkdir(parents=True)
    (bot_dir / "Cookies").write_text("cookie-data", encoding="utf-8")

    out_zip = tmp_path / "dist.zip"
    create_project_zip(source_dir=str(src), output_filename=str(out_zip))

    with zipfile.ZipFile(out_zip, "r") as zf:
        names = {n.replace("\\", "/") for n in zf.namelist()}

    assert names == {".env.example", "app.py"}


def test_gitignore_blocks_sensitive_patterns():
    """Valida que .gitignore contém regras explícitas para credenciais, DBs, logs e perfis."""
    gitignore_text = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    required_patterns = [
        ".env",
        "client_secret*.json",
        "token_*.json",
        "youtube_token.json",
        "bot_profile/",
        "chrome_profiles/",
        "*.db",
        "*.bak",
        "*.log",
        "homolog_data/",
    ]
    for pattern in required_patterns:
        assert pattern in gitignore_text, f"Padrão ausente no .gitignore: {pattern}"


def test_env_example_has_no_real_secret_prefixes():
    """Garante que .env.example e .env.homolog.example não contêm segredos reais."""
    forbidden_markers = ("AIza", "ya29.", "1//", "gsk_", "sk-proj-")
    for filename in (".env.example", ".env.homolog.example"):
        content = (REPO_ROOT / filename).read_text(encoding="utf-8")
        for marker in forbidden_markers:
            assert marker not in content, f"Possível segredo real ({marker}) encontrado em {filename}"


def test_config_loads_configurable_credential_paths(monkeypatch: pytest.MonkeyPatch):
    """Valida carregamento de configuração com caminhos configuráveis de credenciais."""
    custom_us = r"C:\DCF Homolog\credentials\us_token.json"
    custom_de = r"C:\DCF Homolog\credentials\de_token.json"
    monkeypatch.setenv("YOUTUBE_TOKEN_FILE", custom_us)
    monkeypatch.setenv("YOUTUBE_TOKEN_FILE_DE", custom_de)

    import orchestrator.config as cfg

    reloaded = importlib.reload(cfg)
    try:
        ch_us = reloaded.get_channel("ai_tools_us")
        ch_de = reloaded.get_channel("ai_tools_de")
        assert ch_us is not None and ch_us.youtube_token_file == custom_us
        assert ch_de is not None and ch_de.youtube_token_file == custom_de
    finally:
        monkeypatch.delenv("YOUTUBE_TOKEN_FILE", raising=False)
        monkeypatch.delenv("YOUTUBE_TOKEN_FILE_DE", raising=False)
        importlib.reload(cfg)


def test_missing_and_placeholder_required_env_vars_fail_without_leaking_values():
    """Valida detecção de variáveis obrigatórias ausentes ou com placeholder sem expor valores."""
    fake_secret = "super_secret_do_not_print_999"
    results = validate_required_env(
        env={
            "DATABASE_URL": "sqlite:///./homolog_data/factory_homolog.db",
            "CLOUD_HUB_URL": "",
            "LOGS_DIR": "your_logs_dir",
            "OUTPUT_DIR": fake_secret,
        },
        mode="homologation",
    )
    by_name = {r.name: r for r in results}

    assert by_name["env:DATABASE_URL"].passed is True
    assert by_name["env:CLOUD_HUB_URL"].passed is False
    assert by_name["env:LOGS_DIR"].passed is False
    assert by_name["env:OUTPUT_DIR"].passed is True
    assert fake_secret not in by_name["env:OUTPUT_DIR"].detail


def test_windows_paths_normalization_and_directory_permissions(tmp_path: Path):
    """Valida normalização de caminhos Windows (espaços, barras invertidas) e permissões."""
    p_rel = normalize_windows_path(r"homolog_data\credentials\client_secrets.json", base_dir=tmp_path)
    assert p_rel == tmp_path / "homolog_data" / "credentials" / "client_secrets.json"

    p_spaced = normalize_windows_path(r'"C:\Program Files\Dark Channel Factory\logs"', base_dir=tmp_path)
    assert "Dark Channel Factory" in str(p_spaced)
    assert str(p_spaced).endswith("logs")

    target_dir = tmp_path / "Pasta Com Espacos" / "logs"
    perm_results = check_directory_permissions([target_dir])
    assert len(perm_results) == 1
    assert perm_results[0].passed is True
    assert target_dir.exists()


def test_logs_redact_tokens_passwords_cookies_and_refresh_tokens():
    """Garante que o filtro de log mascara tokens, senhas, cookies e refresh tokens."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(SecretRedactingFilter())

    test_logger = logging.getLogger("test.secret_redaction")
    test_logger.setLevel(logging.INFO)
    test_logger.propagate = False
    test_logger.handlers = [handler]

    secrets = [
        "ya29.a0AfH6SMB_FAKE_OAUTH_ACCESS_TOKEN_123456",
        "1//0gFAKE_REFRESH_TOKEN_ABCDEFGHIJKLMN",
        "AIzaSyFakeGoogleApiKey1234567890ABCDEF",
        "sk-or-v1-fakeopenrouterkey1234567890",
        "hf_FakeHuggingFaceToken1234567890",
        "MyUltraSecretPass123",
        "SID=fake_cookie_session_xyz",
    ]

    test_logger.info(
        "Auth Authorization: Bearer %s refresh_token=%s api_key=%s openrouter=%s hf=%s password=%s cookie=%s",
        *secrets,
    )

    output = stream.getvalue()
    for secret in secrets:
        assert secret not in output, f"Segredo vazou no log: {secret}"
    assert "[REDACTED" in output

    # Verifica também função utilitária direta
    raw = '{"client_secret": "GOCSPX-fake-secret", "refresh_token": "1//0gFakeRefreshTokenXYZ"}'
    cleaned = redact_secrets(raw)
    assert "GOCSPX-fake-secret" not in cleaned
    assert "1//0gFakeRefreshTokenXYZ" not in cleaned


def test_homologation_env_loads_explicit_file_without_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Prova qual arquivo .env foi carregado em homologation e impede fallback silencioso para .env."""
    # Cria apenas .env de produção (sem .env.homolog) -> deve falhar sem fallback
    (tmp_path / ".env").write_text("DATABASE_URL=postgresql://prod:secret@db.prod/app\n", encoding="utf-8")
    monkeypatch.setenv("FACTORY_ENV", "homologation")
    monkeypatch.delenv("FACTORY_ENV_FILE", raising=False)

    with pytest.raises(EnvironmentIsolationError, match="Fallback silencioso"):
        load_environment(env_name="homologation", base_dir=tmp_path, override=True)

    # Agora cria .env.homolog válido e prova que ele foi carregado com valores isolados
    homolog_env = tmp_path / ".env.homolog"
    homolog_env.write_text(
        "\n".join([
            "FACTORY_ENV=homologation",
            "DATABASE_URL=sqlite:///./homolog_data/factory_homolog.db",
            "CLOUD_HUB_URL=http://127.0.0.1:8000",
            "OUTPUT_DIR=homolog_data/output",
            "LOGS_DIR=homolog_data/logs",
            "DRY_RUN=true",
            "SKIP_UPLOAD=true",
            "MOCK_LLM=true",
            "YOUTUBE_CLIENT_SECRETS_FILE=homolog_data/credentials/client_secrets.json",
            "YOUTUBE_TOKEN_FILE=homolog_data/credentials/youtube_token.json",
            "ADMIN_PASS=super_secret_homolog_pass_do_not_expose",
        ]) + "\n",
        encoding="utf-8",
    )

    loaded = load_environment(env_name="homologation", base_dir=tmp_path, override=True)
    assert loaded.environment == "homologation"
    assert loaded.env_file == homolog_env

    summary = get_active_env_summary()
    assert summary["FACTORY_ENV"] == "homologation"
    assert summary["LOADED_ENV_FILE"].endswith(".env.homolog")
    assert summary["DRY_RUN"] == "true"
    assert summary["SKIP_UPLOAD"] == "true"
    assert summary["MOCK_LLM"] == "true"
    assert "super_secret_homolog_pass_do_not_expose" not in json.dumps(summary)


def test_homologation_blocks_production_db_dirs_flags_and_youtube_creds():
    """Bloqueia inicialização se homologation apontar para banco, diretórios ou credenciais de produção."""
    base_valid = {
        "DATABASE_URL": "sqlite:///./homolog_data/factory_homolog.db",
        "CLOUD_HUB_URL": "http://127.0.0.1:8000",
        "OUTPUT_DIR": "homolog_data/output",
        "LOGS_DIR": "homolog_data/logs",
        "DRY_RUN": "true",
        "SKIP_UPLOAD": "true",
        "MOCK_LLM": "true",
        "YOUTUBE_TOKEN_FILE": "homolog_data/credentials/youtube_token.json",
    }
    validate_homologation_isolation(base_valid)

    # Banco de produção
    with pytest.raises(EnvironmentIsolationError):
        validate_homologation_isolation({**base_valid, "DATABASE_URL": "postgresql://user:pass@prod.db/factory"})
    with pytest.raises(EnvironmentIsolationError):
        validate_homologation_isolation({**base_valid, "DATABASE_URL": "sqlite:///./app_data/jobs.db"})

    # Diretórios de produção
    with pytest.raises(EnvironmentIsolationError):
        validate_homologation_isolation({**base_valid, "OUTPUT_DIR": "output"})
    with pytest.raises(EnvironmentIsolationError):
        validate_homologation_isolation({**base_valid, "LOGS_DIR": "output/logs"})

    # Flags inseguras
    with pytest.raises(EnvironmentIsolationError):
        validate_homologation_isolation({**base_valid, "SKIP_UPLOAD": "false"})

    # Credenciais reais do YouTube
    with pytest.raises(EnvironmentIsolationError):
        validate_homologation_isolation({**base_valid, "YOUTUBE_TOKEN_FILE": "credentials/youtube_token.json"})
    with pytest.raises(EnvironmentIsolationError):
        validate_homologation_isolation({**base_valid, "YOUTUBE_CLIENT_SECRETS_FILE": "client_secret_1.json"})


def test_setup_auth_blocked_in_homologation(monkeypatch: pytest.MonkeyPatch):
    """Garante que setup_auth.py bloqueia fluxo OAuth real do YouTube em homologation."""
    import setup_auth

    monkeypatch.setenv("FACTORY_ENV", "homologation")
    with pytest.raises(EnvironmentIsolationError, match="proibida"):
        setup_auth.setup_youtube_auth()


def test_diagnostics_requires_python_311_in_homologation(monkeypatch: pytest.MonkeyPatch):
    """Em homologation, Python 3.13 deve falhar com ERROR e DiagnosticReport.ok == False."""
    import sys
    from types import SimpleNamespace

    fake_313 = SimpleNamespace(major=3, minor=13, micro=2)
    monkeypatch.setattr(sys, "version_info", fake_313)

    results = check_python_and_arch(mode="homologation")
    py_res = next(r for r in results if r.name == "python_version")
    assert py_res.passed is False
    assert py_res.severity == "ERROR"

    report = DiagnosticReport(platform_info="Windows", python_version="3.13.2", arch_bits=64, results=results)
    assert report.ok is False


def test_logger_redacts_exceptions_tracebacks_urls_json_and_extra_fields(tmp_path: Path):
    """Comprova redação em exceções/tracebacks, URLs, JSON e campos extras no arquivo e terminal."""
    log_file = tmp_path / "sanitized.log"
    terminal_stream = io.StringIO()

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    stream_handler = logging.StreamHandler(terminal_stream)
    secret_filter = SecretRedactingFilter()
    file_handler.addFilter(secret_filter)
    stream_handler.addFilter(secret_filter)

    formatter = logging.Formatter("%(levelname)s | %(message)s | extra=%(payload)s")
    file_handler.setFormatter(formatter)
    stream_handler.setFormatter(formatter)

    logger = logging.getLogger("test.exception_redaction")
    logger.setLevel(logging.ERROR)
    logger.propagate = False
    logger.handlers = [file_handler, stream_handler]

    simulated_secrets = [
        "ya29.a0AfH6SMB_SIMULATED_OAUTH_TOKEN_999",
        "1//0gSIMULATED_REFRESH_TOKEN_ABCDEF123",
        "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ET_777",
        "AIzaSySimulatedGoogleApiKey1234567890XYZ",
        "SID=simulated_cookie_val_888",
        "db_pass_simulated_555",
        "url_secret_param_444",
    ]

    def _failing_upload_step():
        payload_json = json.dumps({
            "access_token": simulated_secrets[0],
            "refresh_token": simulated_secrets[1],
            "client_secret": simulated_secrets[2],
        })
        raise RuntimeError(
            f"Upload error https://user:{simulated_secrets[5]}@api.example.com/v1?api_key={simulated_secrets[3]}&token={simulated_secrets[6]} "
            f"Cookie: {simulated_secrets[4]} body={payload_json}"
        )

    try:
        _failing_upload_step()
    except RuntimeError:
        logger.exception(
            "Falha crítica durante chamada externa",
            extra={
                "payload": {
                    "client_secret": simulated_secrets[2],
                    "note": f"refresh_token={simulated_secrets[1]}",
                }
            },
        )

    file_handler.flush()
    file_handler.close()

    file_output = log_file.read_text(encoding="utf-8")
    term_output = terminal_stream.getvalue()

    for output_name, output_text in (("file", file_output), ("terminal", term_output)):
        # Nenhum segredo pode vazar
        for secret in simulated_secrets:
            assert secret not in output_text, f"Segredo vazou no {output_name}: {secret}"
        # Traceback técnico útil deve ser preservado
        assert "Traceback (most recent call last):" in output_text
        assert "_failing_upload_step" in output_text
        assert "RuntimeError:" in output_text
        assert "[REDACTED" in output_text


def test_packager_fail_closed_on_suspicious_and_invalid_json(tmp_path: Path):
    """Confirma fail-closed no create_zip.py para JSONs com chaves sensíveis ou JSON inválido."""
    src = tmp_path / "pkg_fc"
    src.mkdir()
    (src / "safe_config.json").write_text(json.dumps({"app": "dcf", "version": "2.7.6"}), encoding="utf-8")
    (src / "hidden_creds.json").write_text(json.dumps({"nested": {"private_key": "dummy"}}), encoding="utf-8")
    (src / "corrupted.json").write_text("{invalid json content", encoding="utf-8")
    (src / ".env.homolog").write_text("ADMIN_PASS=homolog_secret\n", encoding="utf-8")
    homolog_dir = src / "homolog_data"
    homolog_dir.mkdir()
    (homolog_dir / "factory_homolog.db").write_bytes(b"SQLite format 3\x00")

    out_zip = tmp_path / "dist_fc.zip"
    create_project_zip(source_dir=str(src), output_filename=str(out_zip))

    with zipfile.ZipFile(out_zip, "r") as zf:
        names = {n.replace("\\", "/") for n in zf.namelist()}

    assert names == {"safe_config.json"}
