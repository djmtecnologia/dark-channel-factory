# SECURITY AND BASELINE V2 — Dark Channel Factory v2.7.6
**Complemento de Homologação — Prompt 1**

Data: 2026-11-20  
Ambiente validado: Windows 64-bit (`AMD64`) — `.venv_homolog\Scripts\python.exe` (**Python 3.11.9 64-bit**)  
Status geral: **APROVADO PARA FECHAMENTO DO PROMPT 1** (aguardando autorização explícita para Prompt 2)

---

## 1. Resumo das Correções Aplicadas

### 1.1 Isolamento Real do Ambiente de Homologação
- Criado módulo centralizado `shared/env_loader.py` com:
  - Seleção explícita via `FACTORY_ENV` (`homologation` | `development` | `production`) ou `FACTORY_ENV_FILE`.
  - Proibição de fallback silencioso para `.env` quando `FACTORY_ENV=homologation` (levanta `EnvironmentIsolationError` se `.env.homolog` não existir).
  - Validação obrigatória pré-inicialização de `DATABASE_URL`, `CLOUD_HUB_URL`, `OUTPUT_DIR`, `LOGS_DIR`, `DRY_RUN`, `SKIP_UPLOAD` e `MOCK_LLM`.
  - Bloqueio de inicialização caso `DATABASE_URL`, `OUTPUT_DIR`, `LOGS_DIR` ou caminhos de credenciais apontem para produção (`postgresql://`, `app_data/jobs.db`, `output/`, `credentials/`, `client_secret_*.json`, `youtube_token.json`).
  - Função `get_active_env_summary()` que expõe qual arquivo `.env` foi carregado e os parâmetros operacionais ativos sem vazar segredos.
- Entrypoints integrados ao `load_environment()`:
  - `orchestrator/config.py`
  - `setup_auth.py` (com bloqueio explícito de `setup_youtube_auth()` quando `FACTORY_ENV=homologation`)
  - `cloud_hub/main.py`
  - `factory_service.py`
  - `desktop_node.py`
  - `orchestrator/main.py`
  - `database/db_manager.py`

### 1.2 Padronização Obrigatória do Python 3.11 (64-bit)
- `scripts/windows_diagnostics.py`:
  - Em `--mode homologation`, `check_python_and_arch(mode="homologation")` exige exatamente **Python 3.11 64-bit**.
  - Execução em Python 3.13.7 comprovadamente retorna `STATUS : FAIL` e `EXIT_CODE=1`.
  - Execução em `.venv_homolog\Scripts\python.exe` (Python 3.11.9 64-bit) retorna `STATUS : PASS` e `EXIT_CODE=0`.
- `scripts/setup_homolog_windows.ps1`:
  - Valida existência de Python 3.11 64-bit antes de prosseguir (falha com `exit 1` se ausente).
  - Cria `.venv_homolog` com `py -3.11 -m venv .venv_homolog`.
  - Instala `pytest` e dependências obrigatórias dentro de `.venv_homolog`.
  - Executa o diagnóstico Windows usando `.\.venv_homolog\Scripts\python.exe`.

### 1.3 Limpeza de Credenciais Rastreadas no Índice Git
- Removidos do índice Git via `git rm --cached` (preservando arquivos locais apenas em caminhos ignorados pelo `.gitignore`):
  - `client_secret_1.json` .. `client_secret_4.json`
  - `token_en-US_secret_1.json` .. `token_en-US_secret_4.json`
  - `youtube_token.json`
  - `app_data/jobs.db`
  - `bot_profile/` (recursivo, incluindo cookies, bancos SQLite locais e caches)
  - `factory_console_.log.bak`
- Verificação pós-limpeza (`git ls-files` filtrado por padrões sensíveis): **0 ocorrências**.
- **Aviso crítico sobre histórico Git**:
  - `git rm --cached` remove os arquivos apenas do índice atual e dos próximos commits; **não remove segredos já gravados em commits anteriores** (`43ec26f`, `97f2994`).
  - Nenhuma reescrita de histórico compartilhado foi executada sem autorização.
  - **Procedimento preparado para limpeza de histórico (executar somente mediante autorização explícita e coordenação da equipe)**:
    ```powershell
    # 1. Backup espelho do repositório antes da reescrita
    git clone --mirror <REPO_URL> dark-channel-factory-backup.git

    # 2. Reescrita do histórico com git-filter-repo
    git filter-repo --invert-paths `
      --path client_secret_1.json --path client_secret_2.json `
      --path client_secret_3.json --path client_secret_4.json `
      --path token_en-US_secret_1.json --path token_en-US_secret_2.json `
      --path token_en-US_secret_3.json --path token_en-US_secret_4.json `
      --path youtube_token.json --path app_data/jobs.db `
      --path bot_profile/ --path factory_console_.log.bak

    # 3. Push forçado coordenado (apenas após aprovação)
    git push --force --all
    git push --force --tags
    ```
- **Ação operacional humana pendente (NÃO concluída pelo Antigravity)**:
  - A revogação e rotação das credenciais OAuth (Client Secrets e Refresh/Access Tokens) no **Google Cloud Console** é uma ação operacional humana obrigatória e permanece pendente até execução pelo responsável.

### 1.4 Fortalecimento do `SecretRedactingFilter`
- Atualizado `shared/logger.py` para sanitizar antes da gravação em qualquer handler (`FileHandler`, `StreamHandler`, `RichHandler` e root logger):
  - Mensagens formatadas (`record.msg` + `record.args`).
  - Exceções e tracebacks (`record.exc_info` / `record.exc_text`), preservando o stack trace técnico útil (`Traceback`, função, tipo da exceção) enquanto mascara segredos.
  - Campos extras de `LogRecord` (recursivamente em strings, dicts, listas e tuplas).
  - Padrões cobertos: Tokens OAuth (`ya29.*`), Refresh tokens (`1//*`), Google OAuth Client Secrets (`GOCSPX-*`), API keys (`sk-*`, `AIza*`, `hf_*`, `gsk_*`), Cookies e sessões (`Cookie:`, `Set-Cookie:`, `SID=`, `HSID=`, `SSID=`, `APISID=`, `SAPISID=`, `sessionid=`), URLs com credenciais embutidas (`scheme://user:pass@host`) e query params sensíveis (`?api_key=`, `&token=`, `&refresh_token=`, `&client_secret=`), e JSON serializado.

### 1.5 Verificação do Empacotador (`create_zip.py`)
- Inspecionado e reforçado `create_zip.py`:
  - Exclui tokens, client secrets, `.env` reais (incluindo `.env.homolog` e `.env.local`), bancos (`*.db`, `*.sqlite*`, `*.db-journal`), cookies/perfis (`bot_profile`, `chrome_profiles`, `browser_profiles`), logs/backups (`*.log`, `*.bak`) e `homolog_data/`.
  - Inspeciona recursivamente o conteúdo de arquivos `.json` em busca de chaves sensíveis (`client_secret`, `refresh_token`, `access_token`, `private_key`, etc.).
  - Comportamento **fail-closed**: JSONs ilegíveis, corrompidos ou inválidos são automaticamente excluídos do pacote.
- **ZIP de teste real gerado e inspecionado**:
  - Total de arquivos incluídos: `273` (`897.15 KB`).
  - `create_zip.py` presente no pacote: `True`.
  - Arquivos sensíveis encontrados no pacote: `[]` (zero).

---

## 2. Evidências de Execução (Python 3.11.9 64-bit — `.venv_homolog`)

### 2.1 Bateria de Testes (`pytest`)
Comando executado:
```powershell
.\.venv_homolog\Scripts\python.exe -m pytest -v tests/test_security_and_baseline.py
```
Resultado:
- Interpretador: `Python 3.11.9` (`C:\Users\User\.gemini\antigravity\scratch\dark-channel-factory\.venv_homolog\Scripts\python.exe`)
- Total: **13 passed in 1.22s**
  1. `test_package_excludes_all_credential_and_session_artifacts` — **PASSED**
  2. `test_gitignore_blocks_sensitive_patterns` — **PASSED**
  3. `test_env_example_has_no_real_secret_prefixes` — **PASSED**
  4. `test_config_loads_configurable_credential_paths` — **PASSED**
  5. `test_missing_and_placeholder_required_env_vars_fail_without_leaking_values` — **PASSED**
  6. `test_windows_paths_normalization_and_directory_permissions` — **PASSED**
  7. `test_logs_redact_tokens_passwords_cookies_and_refresh_tokens` — **PASSED**
  8. `test_homologation_env_loads_explicit_file_without_fallback` — **PASSED**
  9. `test_homologation_blocks_production_db_dirs_flags_and_youtube_creds` — **PASSED**
  10. `test_setup_auth_blocked_in_homologation` — **PASSED**
  11. `test_diagnostics_requires_python_311_in_homologation` — **PASSED**
  12. `test_logger_redacts_exceptions_tracebacks_urls_json_and_extra_fields` — **PASSED**
  13. `test_packager_fail_closed_on_suspicious_and_invalid_json` — **PASSED**

### 2.2 Diagnóstico Windows
- Com `.venv_homolog\Scripts\python.exe` (**Python 3.11.9 64-bit**): `STATUS : PASS`, `EXIT_CODE=0`.
- Com `py -3.13` (**Python 3.13.7 64-bit**): `[ERROR] python_version | Python 3.13.7 (obrigatório em homologation: Python 3.11 64-bit)` → `STATUS : FAIL`, `EXIT_CODE=1`.

---

## 3. Lista de Arquivos Criados / Alterados

- **Criados**:
  - `shared/env_loader.py`
  - `SECURITY_AND_BASELINE_V2.md`
- **Alterados**:
  - `orchestrator/config.py`
  - `setup_auth.py`
  - `cloud_hub/main.py`
  - `factory_service.py`
  - `desktop_node.py`
  - `orchestrator/main.py`
  - `database/db_manager.py`
  - `shared/logger.py`
  - `scripts/windows_diagnostics.py`
  - `scripts/setup_homolog_windows.ps1`
  - `create_zip.py`
  - `tests/test_security_and_baseline.py`
- **Removidos do índice Git (`git rm --cached`)**:
  - `client_secret_1.json` .. `client_secret_4.json`, `token_en-US_secret_1.json` .. `token_en-US_secret_4.json`, `youtube_token.json`, `app_data/jobs.db`, `bot_profile/*`, `factory_console_.log.bak`.

---

## 4. Inventário Final de Riscos

| ID | Risco | Severidade | Status | Ação / Mitigação |
|---|---|---|---|---|
| R-01 | Credenciais OAuth antigas presentes em commits históricos (`43ec26f`, `97f2994`) | **CRÍTICO** | **Aberto (Ação Humana)** | Revogar e rotacionar credenciais no Google Cloud Console; executar `git filter-repo` mediante autorização explícita. |
| R-02 | Scripts auxiliares legados (fora dos entrypoints principais) ainda chamam `load_dotenv()` | Médio | Monitorado | Entrypoints principais (`cloud_hub`, `factory_service`, `desktop_node`, `orchestrator`, `setup_auth`, `database`) já isolados via `shared/env_loader.py`. |
| R-03 | Dependências opcionais de mídia (`edge_tts`, `playwright`, `PIL`, `tenacity`) ausentes em `.venv_homolog` | Baixo | Aceito para Prompt 1 | Instalar sob demanda nos prompts de pipeline de mídia/renderização. |
