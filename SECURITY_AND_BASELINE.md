# SECURITY_AND_BASELINE.md — Dark Channel Factory v2.7.6

**Etapa:** Prompt 1 — Segurança, Configuração e Baseline  
**Plataforma de execução:** Windows 11 64-bit (`Windows-11-10.0.26300-SP0`, AMD64)  
**Python disponível:** Python 3.13.7 (64-bit, padrão no PATH) e Python 3.11 (64-bit, via `py -3.11`)  
**Arquitetura:** Pipeline B existente (sem migração para Pipeline A, Docker, Redis obrigatório ou RQ)

---

## 1. Diagnóstico Inicial e Alerta de Segurança

> **ATENÇÃO — DISTRIBUIÇÃO DE PACOTES INTERROMPIDA:**  
> Durante a auditoria foram encontrados arquivos contendo credenciais OAuth reais, tokens de acesso/refresh, banco SQLite local, backup de log e perfil de navegador rastreados no índice Git e/ou presentes em arquivos `.zip` de distribuição anteriores. **Nenhum pacote `.zip` existente deve ser distribuído** até a revogação/rotação das credenciais e regeneração limpa via `create_zip.py`.

### Inventário de Arquivos Sensíveis Encontrados (somente caminho e categoria — nenhum conteúdo secreto foi exposto)

| Caminho | Categoria | Rastreado no Git? | Presente em ZIP auditado? | Ação recomendada |
|---|---|---|---|---|
| `client_secret_1.json` .. `client_secret_4.json` | OAuth 2.0 Client Secret (Google/YouTube) | **Sim** | Não (`source.zip` / `v2.7.6_clean.zip`) | Revogar/rotacionar no Google Cloud Console; remover do índice (`git rm --cached`) |
| `token_en-US_secret_1.json` .. `token_en-US_secret_4.json` | OAuth 2.0 Access/Refresh Token | **Sim** | **Sim** (`dark-channel-factory_v2.7.6-task6-homologated_clean.zip`) | **Revogar imediatamente**; descartar ZIP antigo; remover do índice (`git rm --cached`) |
| `youtube_token.json` | OAuth 2.0 Token (YouTube) | **Sim** | Não | Revogar/rotacionar; remover do índice (`git rm --cached`) |
| `.env`, `.env.local` | Variáveis de ambiente / API keys | Não | Não | Manter fora do Git e dos ZIPs; rotacionar chaves expostas em logs antigos |
| `credentials/client_secrets.json` | Credencial OAuth (0 bytes) | Não | Não | Manter diretório `credentials/` ignorado |
| `bot_profile/` | Perfil de navegador (cookies, `Local State`, `Web Data`, `trusted_vault.pb`) | **Sim** | Não | Remover do índice (`git rm -r --cached bot_profile`); encerrar sessões ativas |
| `chrome_profiles/` | Perfis de navegador / sessões | Não | Não | Manter ignorado no `.gitignore` e `create_zip.py` |
| `app_data/jobs.db` | Banco SQLite local | **Sim** | Não | Remover do índice (`git rm --cached app_data/jobs.db`) |
| `output/logs/factory.db` | Banco SQLite local | Não | Não | Manter ignorado |
| `factory_console.log`, `output/logs/pipeline.log` | Logs operacionais | Não | Não | Manter ignorados; rotacionar/truncar |
| `factory_console_.log.bak` | Backup de log | **Sim** | **Sim** (`dark-channel-factory_v2.7.6-task6-homologated_clean.zip`) | Remover do índice (`git rm --cached`); descartar ZIP antigo |
| `*.zip` (múltiplos arquivos na raiz) | Pacotes de distribuição antigos | Não | N/A | Não distribuir; remover arquivos legados com credenciais |

---

## 2. Arquivos Analisados

- `.gitignore`
- `.env.example`
- `create_zip.py`
- `orchestrator/config.py`
- `setup_auth.py`
- `shared/logger.py`
- `health_check.py`
- `SETUP.bat`, `RUN_FACTORY.bat`
- `tests/test_create_zip.py`
- Varredura estática de variáveis de ambiente (`os.getenv` / `os.environ`) em todo o código-fonte (99 variáveis identificadas)

---

## 3. Arquivos Alterados e Criados

| Arquivo | Tipo | Justificativa técnica |
|---|---|---|
| `.gitignore` | Alterado | Adicionadas regras explícitas para `client_secret*.json`, `token_*.json`, `*_token.json`, `youtube_token.json`, `.env.*` (exceto `.env.example` e `.env.homolog.example`), `bot_profile/`, `browser_profiles/`, `sessions/`, `app_data/`, `homolog_data/`, `*.db*`, `*.sqlite*`, `*.bak`, `*.pem`, `*.key`, `*.cookie*`, `*.session*`, `.venv_homolog/`, `venv_clonagem/`. |
| `.env.example` | Alterado | Atualizado com todas as variáveis essenciais de banco, Cloud Hub, autenticação admin, LLMs, APIs de mídia, caminhos configuráveis de credenciais YouTube multi-canal e paths Windows — sem nenhum valor real. |
| `.env.homolog.example` | Criado | Perfil de ambiente isolado para homologação (`FACTORY_ENV=homologation`, `DRY_RUN=true`, `SKIP_UPLOAD=true`, `MOCK_LLM=true`, SQLite isolado em `homolog_data/factory_homolog.db`). |
| `orchestrator/config.py` | Alterado | Caminhos de `youtube_token_file` dos 4 canais (`US`, `DE`, `ES`, `FR`) passaram a ser configuráveis via `YOUTUBE_TOKEN_FILE`, `YOUTUBE_TOKEN_FILE_DE`, `YOUTUBE_TOKEN_FILE_ES`, `YOUTUBE_TOKEN_FILE_FR`. |
| `setup_auth.py` | Alterado | Removidos e-mails pessoais hardcoded; padronizado carregamento via `YOUTUBE_CLIENT_SECRETS_FILE` e `YOUTUBE_TOKEN_FILE` apontando por padrão para `credentials/`. |
| `shared/logger.py` | Alterado | Implementado `SecretRedactingFilter` e `redact_secrets()` acoplados a todos os handlers de log para mascarar Bearer tokens, API keys, refresh tokens, senhas e cookies antes da gravação. |
| `scripts/windows_diagnostics.py` | Criado | Script de diagnóstico Windows validando Python, arquitetura 64-bit, FFmpeg, dependências, variáveis obrigatórias (sem expor valores), permissões de diretórios e conectividade TCP não-destrutiva. |
| `scripts/setup_homolog_windows.ps1` | Criado | Padronização do ambiente virtual isolado Windows com Python 3.11 64-bit (`.venv_homolog`) e estrutura `homolog_data/`. |
| `tests/test_security_and_baseline.py` | Criado | Suíte automatizada cobrindo exclusão de credenciais no pacote, regras do `.gitignore`, carregamento de configuração, variáveis obrigatórias ausentes, caminhos Windows e redação de segredos em logs. |

---

## 4. Variáveis de Ambiente Necessárias

- **Execução / Homologação isolada:** `FACTORY_ENV`, `PYTHONIOENCODING`, `LOG_LEVEL`, `DRY_RUN`, `SKIP_UPLOAD`, `MOCK_LLM`, `DATABASE_URL`, `SQLITE_PATH`, `CLOUD_HUB_URL`, `OUTPUT_DIR`, `LOGS_DIR`.
- **Autenticação Cloud Hub:** `ADMIN_USER`, `ADMIN_PASS` (e opcionalmente `ENABLE_ADMIN_BOOTSTRAP`, `BOOTSTRAP_ADMIN_EMAIL`, `BOOTSTRAP_ADMIN_PASSWORD`).
- **Credenciais YouTube (caminhos configuráveis):** `CREDENTIALS_DIR`, `YOUTUBE_CLIENT_SECRETS_FILE`, `YOUTUBE_TOKEN_FILE`, `YOUTUBE_TOKEN_FILE_DE`, `YOUTUBE_TOKEN_FILE_ES`, `YOUTUBE_TOKEN_FILE_FR`, `YOUTUBE_API_KEY`.
- **IA / Mídia (conforme perfil ativo):** `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `GEMINI_API_KEY`, `OPENAI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `HF_TOKEN`, `PEXELS_API_KEY`, `PIXABAY_API_KEY`.

---

## 5. Instruções para Gerar Credenciais Localmente (sem commitar)

1. Crie um projeto no Google Cloud Console e habilite **YouTube Data API v3** e **YouTube Analytics API**.
2. Em **APIs & Services → Credentials**, crie um **OAuth 2.0 Client ID** do tipo **Desktop app**.
3. Baixe o JSON e salve localmente em `credentials/client_secrets.json` (ou outro caminho definido em `YOUTUBE_CLIENT_SECRETS_FILE`).
4. Copie `.env.example` para `.env` (ou `.env.homolog.example` para `.env.homolog` em homologação) e preencha apenas localmente.
5. Para autenticar um canal localmente, execute:
   ```powershell
   $env:YOUTUBE_CLIENT_SECRETS_FILE="credentials/client_secrets.json"
   $env:YOUTUBE_TOKEN_FILE="credentials/youtube_token.json"
   py -3.11 setup_auth.py
   ```
6. Nunca adicione `credentials/`, `.env*` reais ou `token_*.json` ao controle de versão.

---

## 6. Testes Criados, Executados e Resultado Real

**Plataforma:** Windows 11 64-bit (`win32`, Python 3.13.7 64-bit, pytest 8.4.2)

### 6.1 Suíte de Testes (`pytest`)
Comando:
```powershell
python -m pytest tests/test_security_and_baseline.py tests/test_create_zip.py -v
```
Resultado real: **10 passed in 0.33s** (0 failed, 0 skipped):
- `test_package_excludes_all_credential_and_session_artifacts` — PASSED
- `test_gitignore_blocks_sensitive_patterns` — PASSED
- `test_env_example_has_no_real_secret_prefixes` — PASSED
- `test_config_loads_configurable_credential_paths` — PASSED
- `test_missing_and_placeholder_required_env_vars_fail_without_leaking_values` — PASSED
- `test_windows_paths_normalization_and_directory_permissions` — PASSED
- `test_logs_redact_tokens_passwords_cookies_and_refresh_tokens` — PASSED
- `test_create_project_zip_excludes_sensitive_files_root_and_subdirs` — PASSED
- `test_create_project_zip_inspects_json_content_and_excludes_sensitive_keys` — PASSED
- `test_create_project_zip_fail_closed_on_malformed_and_invalid_encoding_json` — PASSED

### 6.2 Diagnóstico Windows (`scripts/windows_diagnostics.py`)
Comando:
```powershell
python scripts/windows_diagnostics.py --mode homologation --env-file .env.homolog.example --check-network
```
Resultado real: **STATUS: PASS**
- Python 3.13.7 (64-bit, AMD64) — OK (alerta informativo recomendando Python 3.11 64-bit, já instalado via `py -3.11`)
- FFmpeg `8.1.1-full_build` — OK
- Dependências críticas e opcionais (`dotenv`, `pydantic`, `requests`, `sqlmodel`, `fastapi`, `edge_tts`, `tenacity`, `rich`, `playwright`, `PIL`) — OK
- Variáveis obrigatórias de homologação — OK (valores ocultos)
- Permissões de diretórios (`homolog_data/`, `logs/`, `credentials/`) — OK
- Conectividade TCP 443 (`www.googleapis.com`, `api.pexels.com`, `pixabay.com`) — OK

---

## 7. Limitações do Ambiente e Riscos Remanescentes

- **Limitações do ambiente:** O Python 3.11 64-bit global (`py -3.11`) está instalado, mas ainda sem `pytest` nem as dependências do `requirements.txt` instaladas no ambiente virtual `.venv_homolog` (o script `scripts/setup_homolog_windows.ps1` prepara `.venv_homolog`, bastando instalar `requirements.txt` dentro dele). Os testes acima rodaram em Windows 11 64-bit com Python 3.13.7.
- **Riscos remanescentes:**
  1. **Histórico Git e índice atual:** Arquivos sensíveis (`client_secret_1..4.json`, `token_en-US_secret_1..4.json`, `youtube_token.json`, `bot_profile/`, `app_data/jobs.db`, `factory_console_.log.bak`) ainda estão rastreados no índice Git e no histórico de commits anteriores.
  2. **Credenciais expostas:** Os tokens presentes em `dark-channel-factory_v2.7.6-task6-homologated_clean.zip` e no histórico Git devem ser considerados comprometidos até revogação e rotação.
  3. **Logs via `print()`:** O filtro `SecretRedactingFilter` protege `logging` via `shared/logger.py`; módulos que ainda imprimam objetos brutos com `print()` devem ser revisados nas etapas seguintes.

---

## 8. Lista de Pendências (Ação Humana / Operacional)

1. **Revogar e rotacionar** no Google Cloud Console os OAuth Client Secrets (`client_secret_1..4.json`) e tokens (`token_en-US_secret_1..4.json`, `youtube_token.json`).
2. **Descartar** o arquivo `dark-channel-factory_v2.7.6-task6-homologated_clean.zip` (e demais `.zip` legados que contenham credenciais).
3. **Remover do índice Git** os arquivos sensíveis rastreados (sem apagar seus backups locais se ainda necessários):
   ```powershell
   git rm --cached client_secret_*.json token_en-US_secret_*.json youtube_token.json app_data/jobs.db factory_console_.log.bak
   git rm -r --cached bot_profile
   ```
4. **Provisionar `.venv_homolog`** com Python 3.11 64-bit executando `.\scripts\setup_homolog_windows.ps1` e instalando `requirements.txt` + `pytest` no ambiente virtual isolado.
