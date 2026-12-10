# SPRINT_STABILIZATION_02_FINAL_HARDENING.md

**Projeto:** Dark Channel Factory v2.7.6  
**Sprint / Prompt:** Prompt 3 — Complemento Final de Hardening (Segurança e Confiabilidade)  
**Ambiente:** Windows 11 64-bit | Python 3.11.9 64-bit (`.venv_homolog\Scripts\python.exe`)  
**Banco de Homologação:** SQLite isolado (sem modificação de produção)  
**Política de Publicação:** Controlada (aprovação humana obrigatória — nenhuma publicação real no YouTube)

---

## 1. Escopo das Correções Aplicadas

Foram corrigidos exclusivamente os quatro pontos apontados na auditoria independente do ZIP `dark-channel-factory-source(20261124-120644).zip`, sem reimplementar componentes previamente homologados:

### 1.1 Herança Segura de Handles — Windows API (`desktop_worker/watchdog/job_object.py`)
- Substituída a herança irrestrita de handles (`bInheritHandles=True` com `STARTUPINFOW`) por **`STARTUPINFOEXW`** + **`PROC_THREAD_ATTRIBUTE_HANDLE_LIST`** (`EXTENDED_STARTUPINFO_PRESENT = 0x00080000`, `PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002`).
- Somente os handles explicitamente necessários para `stdin`/`stdout`/`stderr` são incluídos na lista de herança; quando nenhum handle padrão é fornecido, o processo é criado com `bInheritHandles=False`.
- Mantida total compatibilidade com `CREATE_SUSPENDED` e proibição estrita de `CREATE_BREAKAWAY_FROM_JOB`.
- Verificação explícita do retorno de `set_handle_inheritable()` tanto em `Win32Api.create_process_suspended()` quanto em `RenderAttemptJobGuard.launch_process_suspended()`; em caso de falha, o processo não é iniciado.
- Liberação garantida da `PROC_THREAD_ATTRIBUTE_LIST` via `DeleteProcThreadAttributeList` em bloco `finally` em todos os caminhos de execução.

### 1.2 Evidência Correta de Terminação (`desktop_worker/heartbeat_manager.py`)
- Removida a atribuição incondicional de `watchdog_terminated = True` após chamada a `terminate()`.
- `JobHeartbeatManager._terminate_local_execution()` agora interpreta o retorno booleano de `RenderAttemptJobGuard.terminate()` **e** consulta `last_termination_evidence`.
- Distingue explicitamente `TERMINATION_REQUESTED`, `TERMINATION_ACCEPTED`, `PROCESS_TREE_TERMINATED` e `PROCESS_TREE_TERMINATION_INCONCLUSIVE`.
- `watchdog_terminated` só é marcado `True` quando `terminate()` retorna `True` **e** `last_termination_evidence["final_status"] == "PROCESS_TREE_TERMINATED"`.
- Em qualquer cenário inconclusivo, recusado, sem evidência comprobatória ou com exceção da API Win32, `watchdog_terminated` permanece `False`, `containment_failure` é definido como `True` com motivo registrado e `[CONTAINMENT FAILURE]` é logado em nível `ERROR`.

### 1.3 Cancelamento de Serviços Externos (`agents/video_editor/elevenlabs_tts.py` e `desktop_node.py`)
- **`agents/video_editor/elevenlabs_tts.py`:**
  - Adicionado suporte retrocompatível a `cancel_event`, `ownership_check`, `timeout` explícito (connect + read) e `http_post` injetável.
  - Gravação em arquivo temporário (`.part`) com verificação de cancelamento/ownership antes da requisição, durante o streaming de chunks e antes de `os.replace(tmp_path, output_path)`. Em caso de perda de fencing/cancelamento, o artefato final não é gravado e o `.part` é removido.
  - Fechamento determinístico de `response.close()` em `finally` e redação de credenciais (`xi-api-key`, `Bearer`, `api_key`, etc.) em todos os logs de erro.
- **`desktop_node.py` (`run_voice_gen` / Edge-TTS e `generate_voice_master` / ElevenLabs / XTTS):**
  - `run_voice_gen` agora grava em `.part`, cancela cooperativamente a task `asyncio` via `call_soon_threadsafe(task.cancel)`, aguarda o término limpo da thread (`t.join(timeout=2.0)`) sem deixar threads abandonadas, revalida `check_render_cancellation()` antes de `os.replace()` e remove `.part` em `finally`.
  - `generate_voice_master` propaga `cancel_event` e `ownership_check` ao ElevenLabs e propaga `RenderCancelledError` imediatamente sem cair para fallback de Edge-TTS após perda de ownership.
  - Confirmado que as demais chamadas `requests.get`/`requests.post` de mídia durante a renderização possuem `timeout` explícito e checkpoints `check_render_cancellation()`.

### 1.4 Limpeza Global no Lançamento Suspenso e `termination_in_progress` (`desktop_worker/render_job_guard.py`)
- Revisado `launch_process_suspended()`: todo o fluxo após `CreateProcessW` retornar sucesso é protegido por bloco `try ... except Exception` global que garante encerramento do processo suspenso, espera pelo término (`WaitForSingleObject`), fechamento de `hThread` e `hProcess`, fechamento de pipes, remoção de `_tracked_identities`, registro de evidência (`stage="unexpected_launch_exception"`) e impedimento de execução caso `ResumeThread` ainda não tenha ocorrido.
- Adicionado estado irreversível `termination_in_progress` (`RenderAttemptJobGuard.termination_in_progress`), ativado imediatamente na primeira solicitação de `terminate()`.
- Após a primeira solicitação de terminação, `launch_process_suspended()` e `assign_subprocess()` recusam novos lançamentos mesmo que a verificação da árvore de processos tenha resultado inconclusiva.

---

## 2. Preservação de Componentes Homologados

Não foram modificados: Atomic Claim, Job Lifecycle, Fencing Token, State Machine, Multi-tenant authentication, State Store, Outbox, Política de aprovação humana e Política AUTO-SEED. Nenhuma publicação real no YouTube foi realizada.

---

## 3. Testes Executados (Windows 11 / Python 3.11.9 / SQLite Isolado)

### 3.1 Novos Testes de Hardening Final (`tests/test_final_hardening_prompt3.py`)
- `test_restricted_handle_inheritance_blocks_unauthorized_parent_handle` — **PASSED**
- `test_set_handle_inheritable_failure_aborts_before_create_process` — **PASSED**
- `test_termination_evidence_A_confirmed` — **PASSED**
- `test_termination_evidence_B_accepted_but_inconclusive` — **PASSED**
- `test_termination_evidence_C_refused` — **PASSED**
- `test_termination_evidence_D_win32_api_exception` — **PASSED**
- `test_elevenlabs_cancellation_prevents_artifact_and_redacts_secret` — **PASSED**
- `test_edge_tts_cancellation_prevents_artifact_and_joins_thread` — **PASSED**
- `test_unexpected_exception_after_create_process_cleans_up_suspended_process_and_handles` — **PASSED**
- `test_termination_in_progress_blocks_new_launches_even_when_inconclusive` — **PASSED**

### 3.2 Regressão Completa em Python 3.11.9
1. **Prompt 3 + Prompts 1–2/Migrations + Processo Suspenso + Renderizador + Hardening Final:**
   - Comando: `.\.venv_homolog\Scripts\python.exe -m pytest tests/test_final_hardening_prompt3.py tests/test_process_launch_suspended_containment.py tests/test_watchdog_render_integration.py tests/test_job_lifecycle_integration_fixes.py tests/test_job_lifecycle_concurrency.py tests/test_migrations.py tests/test_scheduler_idempotency.py tests/test_scheduler_viral_theme.py tests/test_security_and_baseline.py tests/test_admin_auth_security.py -q`
   - Resultado: **`105 passed, 2 skipped (PostgreSQL staging), 0 failed`** em 109.40s.
2. **Watchdog Tasks 1–6:**
   - Comando: `PYTHONPATH=.venv_homolog\Lib\site-packages C:\Users\User\AppData\Local\Programs\Python\Python311\python.exe -m pytest tests/unit/ tests/integration/ -q`
   - Resultado: **`289 passed, 0 failed`** em 39.64s.

**Total Consolidado:** **`394 passed, 0 failed, 2 skipped (PostgreSQL staging)`**.

---

## 4. Limitações e Próximos Passos

- **PostgreSQL staging real:** os 2 testes de PostgreSQL permanecem `skipped` por indisponibilidade de instância PostgreSQL staging dedicada no ambiente local; **PostgreSQL não é declarado homologado** sem staging real.
- **Prompt 4 não iniciado:** aguardando auditoria independente e autorização explícita.


---

## 5. Correção Residual — Windows Handle Lifetime e Cleanup Pós-Resume (2026-11-24)

1. **Restauração do estado original de herança dos handles (`desktop_worker/watchdog/job_object.py`):**
   - `Win32Api.get_handle_inheritable()` via `GetHandleInformation` consulta e armazena o estado original de `HANDLE_FLAG_INHERIT` antes de qualquer alteração.
   - `create_process_suspended()` habilita `HANDLE_FLAG_INHERIT` temporariamente apenas nos handles necessários, mantendo `STARTUPINFOEXW` + `PROC_THREAD_ATTRIBUTE_HANDLE_LIST`, e restaura o estado original de todos os handles válidos em `finally` (inclusive em falhas de `set_handle_inheritable`, `InitializeProcThreadAttributeList`, `UpdateProcThreadAttribute`, `CreateProcessW` ou exceções inesperadas), sem restaurar handles fechados/invalidados.
   - Operação sincronizada com `_HANDLE_INHERITANCE_LOCK` (`threading.Lock`) para evitar race conditions entre lançamentos concorrentes.

2. **Cleanup após `ResumeThread` (`desktop_worker/render_job_guard.py`):**
   - Quando `resumed=False`: encerra processo suspenso, aguarda término, fecha handles/pipes e registra evidência.
   - Quando `resumed=True`: solicita terminação da árvore completa via `TerminateJobObject` (`_terminate_job_tree_after_resume_locked()`), verifica `BasicAccountingInformation` e lista de PIDs ativos, preserva evidência (`PROCESS_TREE_TERMINATED` ou `PROCESS_TREE_TERMINATION_INCONCLUSIVE`) e fecha handles/pipes sem deixar descendentes desprotegidos.

3. **Testes obrigatórios A–F (`tests/integration/test_win_handle_lifetime_and_post_resume.py`):**
   - `6/6 PASSED` com primitivas reais Win32.

---

## Atualização — Correção Final: Handle Inheritance Atômica e Regressão Limpa (v2.7.6 — Prompt 3)

### Alterações Implementadas
1. **`desktop_worker/render_job_guard.py`**:
   - Removidas as chamadas redundantes `self._api.set_handle_inheritable(stdout_handle, True)` e `self._api.set_handle_inheritable(stderr_handle, True)` em `launch_process_suspended()`.
   - A consulta, habilitação temporária e restauração de `HANDLE_FLAG_INHERIT` pertencem exclusivamente a `Win32Api.create_process_suspended()` sob `_HANDLE_INHERITANCE_LOCK`, preservando `PROC_THREAD_ATTRIBUTE_HANDLE_LIST`.
2. **`desktop_worker/watchdog/job_object.py`**:
   - No `finally` de `create_process_suspended()`:
     - Verifica o retorno de cada restauração com `set_handle_inheritable()`.
     - Registra falha e código Win32 (`get_last_error()`).
     - Continua tentando restaurar todos os handles mesmo após a primeira falha.
     - Se `CreateProcessW` já criou o processo e a restauração falhar: encerra o processo ainda suspenso (`terminate_process`), aguarda encerramento (`wait_for_single_object`), fecha `hProcess` e `hThread` (`close_handle`), não chama `ResumeThread`, e retorna `None` (falha controlada sem mascarar o erro).
3. **`agents/orchestrator/global_scheduler.py`**:
   - Investigado `sqlite3.OperationalError: database is locked` em `test_C_lease_loss_during_real_subprocess_terminates_entire_tree`: `_set_sqlite_pragmas()` executava `PRAGMA journal_mode=WAL;` antes de `PRAGMA busy_timeout=15000;`. Invertida a ordem para configurar `busy_timeout=15000` antes de `journal_mode=WAL`.
4. **`tests/integration/test_handle_lifetime_windows.py`**:
   - Adicionados testes Windows reais (A, B, C, D, E) cobrindo não-habilitação prévia, restauração do estado original, falha de restauração pós-`CreateProcessW`, falha múltipla de restauração e regressão do teste F.

### Resultados da Regressão Sequencial (sem paralelismo entre suítes)
1. **Handle Lifetime** (`tests/integration/test_handle_lifetime_windows.py`, `tests/integration/test_win_handle_lifetime_and_post_resume.py`): **11 passed** (0 failed, 0 skipped).
2. **Hardening Final** (`tests/test_final_hardening_prompt3.py`): **10 passed** (0 failed, 0 skipped).
3. **Processo Suspenso e Renderizador** (`tests/test_process_launch_suspended_containment.py`): **8 passed** (0 failed, 0 skipped).
4. **Integração Watchdog + Render** (`tests/test_watchdog_render_integration.py`): **7 passed** (0 failed, 0 skipped).
5. **Job Lifecycle e Migrations** (`tests/test_job_lifecycle_concurrency.py`, `tests/test_job_lifecycle_integration_fixes.py`, `tests/test_migrations.py`): **41 passed, 2 skipped** (0 failed).
6. **Prompts 1–2** (`tests/unit/test_ipc_integration_and_authorization.py`, `tests/unit/test_reauthorization_fail_closed.py`, `tests/unit/test_strict_launcher_identity_and_ipc_shutdown.py`, `tests/unit/test_unregister_handle_concurrency.py`): **42 passed** (0 failed, 0 skipped).
7. **Watchdog Tasks 1–6** (`tests/unit/test_watchdog_identity.py`, `tests/unit/test_win_job_object.py`, `tests/unit/test_watchdog_state_store.py`, `tests/unit/test_watchdog_outbox.py`, `tests/unit/test_termination_engine.py`, `tests/unit/test_watchdog_daemon.py`): **216 passed** (0 failed, 0 skipped).
