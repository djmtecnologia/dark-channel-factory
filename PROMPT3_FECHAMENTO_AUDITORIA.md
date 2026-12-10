# PROMPT 3 v2.7.6 — FECHAMENTO DE AUDITORIA

## 1. Persistência Real do Ownership (`desktop_worker/render_job_guard.py`)
- Implementado `default_registry_path(worker_id, tenant_id)` com isolamento por tenant/worker (`DCF_OWNERSHIP_REGISTRY_PATH` / `DCF_STATE_DIR` / `~/.dark_channel_factory/state`).
- `UnconfirmedTerminationReconciler.__init__` e `get_unconfirmed_termination_reconciler()` utilizam `default_registry_path()` por padrão quando `registry_path` não é informado.
- `_persist_registry_locked()` cria o diretório automaticamente, grava atomicamente via arquivo temporário + `os.fsync` + `os.replace`, e trata falhas de escrita/permissão como falhas operacionais explícitas (`_operational_failure = True` + exceção).
- Registros incluem `schema_version` (2), `pid`, `process_creation_time`, `canonical_identity`, `job_id`, `attempt_id`, `termination_state`, `reason`, `updated_at`, `handle_state` (`hProcess_open`, `hThread_open`), sem persistir valores crus de handles Windows como reutilizáveis.

## 2. Recuperação na Inicialização do Worker (`desktop_worker/main.py`)
- Adicionados `WORKER_OPERATIONAL_STATE` e `initialize_worker_recovery()`, chamados automaticamente no início de `process_loop()` antes de `fetch_next_job()`.
- Inicialização distingue `recovery_completed`, `already_exited`, `still_alive`, `access_denied`, `identity_mismatch`, `invalid_registry` e `recovery_failed`, bloqueando novos jobs quando `operational_ready` é `False`.

## 3. Eliminação do Risco de PID Reutilizado (`desktop_worker/render_job_guard.py`)
- `recover_from_registry()` abre o processo com `PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE`, consulta `GetProcessTimes` (`_query_win32_process_creation_time`) e valida `process_creation_time` antes de abrir `PROCESS_TERMINATE | SYNCHRONIZE`.
- Em divergência, registra `IDENTITY_MISMATCH` com alerta crítico, preserva o registro e **não** encerra o processo nem fecha handles de outra execução.
- `ERROR_ACCESS_DENIED` (5), `ERROR_INVALID_HANDLE` (6), `ERROR_INVALID_PARAMETER` (87), `WAIT_TIMEOUT` (0x00000102) e `WAIT_FAILED` (0xFFFFFFFF) são classificados explicitamente e nunca tratados genericamente como encerramento confirmado.

## 4. Testes de Recuperação (`tests/unit/test_reconciler_recovery_v276.py`)
- `pytest tests/unit/test_reconciler_recovery_v276.py -q`: **14 passed** em 34.50s (cobrindo os 15 cenários exigidos, incluindo processos reais Windows e simulação de erros Win32).

## 5. Regressão e Correções
- `tests/unit/test_win_job_object.py`: 3 asserções antigas que esperavam fechamento de `hProcess`/`hThread` em falhas inconclusivas foram atualizadas para `[1001]` (preservação de handles conforme hardening do Prompt 3). Reexecutado: **50 passed** em 0.97s.
- Suíte completa `pytest tests/ -q --tb=short`: **898 passed, 2 failed, 2 skipped** em 1096.67s (18m16s).
  - Falhas remanescentes na suíte completa:
    1. `tests/integration/test_reconciler_shutdown_windows.py::TestReconcilerShutdownWindowsIntegration::test_shutdown_inconclusive_containment_and_recovery_real_process`
    2. `tests/test_job_lifecycle_concurrency.py::test_24_concurrency_across_independent_os_processes`

## 6. Segurança de Credenciais
- Commits históricos identificados com credenciais: `97f29942fb38807d16863e5a034391a580a72a56`, `f82ef4f98870420ceaa15d3e9b72f436dbc392ea`, `164914c7ead37ae9c0bf5aa015747efaa82b7d53`.
- A revogação do refresh token e rotação do client secret no Google Cloud Console dependem de confirmação do responsável pela conta Google.

## 7. Pacote ZIP e Manifesto
- `dark-channel-factory-v2.7.6-clean.zip`: gerado e validado com `zipfile.testzip()` (`45296` arquivos, `15181758128` bytes), sem credenciais.
- `zip_manifest.txt`: gerado com caminho relativo, tamanho em bytes e SHA-256 de todos os arquivos do ZIP.
