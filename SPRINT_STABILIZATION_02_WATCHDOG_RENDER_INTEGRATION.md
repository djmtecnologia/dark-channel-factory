# SPRINT_STABILIZATION_02_WATCHDOG_RENDER_INTEGRATION.md

**Projeto:** Dark Channel Factory v2.7.6  
**Sprint / Prompt:** Correção Final — Watchdog e Cancelamento Real do Render (Prompt 3 — Integração Operacional)  
**Ambiente:** Windows 11 64-bit | Python 3.11.9 64-bit (homologação isolada)  
**Banco de Homologação:** SQLite isolado (`WAL + busy_timeout=15000ms + foreign_keys=ON`)  
**PostgreSQL:** Pendente até existir staging dedicado (nenhuma publicação real ou credencial YouTube utilizada)

---

## 1. Integração Real do Windows Job Object ao Worker (`desktop_node.py`)

- Criado [render_job_guard.py](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/desktop_worker/render_job_guard.py) (`RenderAttemptJobGuard`) utilizando diretamente as primitivas reais do Watchdog Tasks 1–6 (`Win32Api`, `JobObjectProcessManager.build_limit_flags()`, `CanonicalExecutionIdentity`, `IdentityValidator`) — sem reimplementar o Watchdog nem alterar `desktop_worker/watchdog/`.
- Em `desktop_node.execute_claimed_job()` (chamado diretamente por `start_worker()`):
  - Instancia automaticamente um `RenderAttemptJobGuard` real no Windows (`CreateJobObjectW(None)` + `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, sem breakaway) vinculado à tentativa atual (`job_id`, `attempt_id`, `fencing_token`, `worker_id`, `tenant_id`, `channel_id`, `execution_id`).
  - Passa o objeto real para `JobHeartbeatManager(watchdog_job_object=active_job_guard)` e injeta `job_ctx["_job_guard"]` no contexto de `render_video()`.
  - Antes de qualquer terminação, valida `expected_attempt_id`, `expected_fencing_token` e a identidade canônica via `IdentityValidator.verify()` (PID + Win32 FILETIME + `IsProcessInJob`), impedindo que identidade incorreta encerre processos externos.
  - Libera o handle no `finally` de forma idempotente e sem vazamento.

---

## 2. Cancelamento Centralizado em `render_video()` e Subprocessos Monitorados

- Criados em [desktop_node.py](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/desktop_node.py):
  - `RenderCancelledError`
  - `check_render_cancellation(job_data, stage=...)`: verifica `_abort_event` e `_heartbeat_manager.ownership_lost`, aciona `job_guard.terminate(...)` quando necessário e levanta `RenderCancelledError`.
  - `run_monitored_subprocess(...)`: substitui as chamadas `subprocess.run(...)` em `assemble_production()` e `render_video()`, injetando variáveis canônicas (`DCF_EXECUTION_ID`, `DCF_ATTEMPT_ID`, `DCF_JOB_ID`, `DCF_WORKER_ID`, `DCF_FENCING_TOKEN`), associando cada subprocesso real ao `RenderAttemptJobGuard` (`AssignProcessToJobObject` + `IsProcessInJob`) e ao `JobHeartbeatManager`, monitorando término/cancelamento/timeout em loop contínuo e aplicando redação de segredos em stdout/stderr.
- Checkpoints inseridos em todas as 7 etapas do renderizador:
  1. Geração de narração (`narration`)
  2. Geração de legendas (`subtitles`)
  3. Busca e download de mídia (`media_download`)
  4. Processamento de cenas (`scene_processing`)
  5. Execução de FFmpeg (`ffmpeg_execution`)
  6. Montagem final (`final_assembly`)
  7. QC (`qc` / `qc_post`)
- No bloco `except RenderCancelledError:` de `render_video()`: remove qualquer artefato parcial (`final_video_path`, `temp_long`) garantindo ausência de artefato final válido, preserva logs/evidências e retorna `"ABORTED_OWNERSHIP_LOST"` sem enviar `RENDERED`, `QC_PENDING`, `QC_APPROVED` ou `AWAITING_APPROVAL`.

---

## 3. Auditoria do Bloco `AUTO-SEED` em `start_worker()`

Na auditoria de `desktop_node.py::start_worker()` (linhas 3042–3080), foram identificados **4 riscos arquiteturais** na criação direta de `VideoJob`:

1. **Contorna o scheduler idempotente (Prompt 2):** insere `VideoJob(status="PENDING", ...)` diretamente via `session.add(new_job)` sem calcular `scheduled_date_local`, `idempotency_key` ou respeitar o controle de janela diária de `agents/orchestrator/global_scheduler.py`.
2. **Risco de duplicidades:** sem `idempotency_key` e sem lock transacional do scheduler, múltiplos workers concorrentes ou reinicializações podem criar jobs duplicados para o mesmo dia/canal.
3. **Ignora `WORKER_REGION`:** seleciona `select(Channel).where(Channel.active == True).first()`, podendo criar jobs para um canal de região incompatível com o `WORKER_REGION` configurado no worker.
4. **Viola isolamento multi-canal/multi-tenant:** consulta `func.count(VideoJob.id)` globalmente sem filtrar por `tenant_id` ou `channel_id`, misturando cotas de canais independentes.

**Recomendação (preservando a política de negócio atual sem alteração não autorizada):**
- Desacoplar o `AUTO-SEED` do `desktop_node.py` e delegar a geração de jobs exclusivamente ao `GlobalScheduler` idempotente (`agents/orchestrator/global_scheduler.py` / `factory_service.py`), ou — caso mantido em modo standalone — acionar a função idempotente do scheduler filtrada pelo `tenant_id`/`channel_id`/`WORKER_REGION` do worker autenticado, com testes dedicados antes de qualquer alteração de política.

---

## 4. Resultados Reais dos Testes

### 4.1 Nova Suíte de Integração Real Watchdog + Render (`tests/test_watchdog_render_integration.py`)
Comando: `$env:PYTHONPATH=".venv_homolog\Lib\site-packages"; C:\Users\User\AppData\Local\Programs\Python\Python311\python.exe -m pytest tests/test_watchdog_render_integration.py -v`  
**Resultado:** **`7 passed, 0 failed, 0 skipped` em 7.01s**

| # | Cenários Obrigatórios Cobertos | Teste | Status |
|---|---|---|---|
| 1 | Renderização longa com heartbeat + Windows Job Object real | `test_01_long_render_with_real_windows_job_object_and_heartbeat` | PASSED |
| 2 | Fencing durante render + FFmpeg ativo + sem report-status + tentativa antiga interrompida | `test_02_fencing_during_active_ffmpeg_kills_real_process_and_blocks_reports` | PASSED |
| 3 | Perda de conexão durante render -> terminação real via Windows Job Object | `test_03_connection_loss_during_render_terminates_real_subprocess` | PASSED |
| 4 | Encerramento de toda a árvore de processos descendentes (pai + neto) | `test_04_windows_job_object_terminates_entire_descendant_process_tree` | PASSED |
| 5 | Ausência de artefato final válido após cancelamento no `render_video()` real | `test_05_real_render_video_cancellation_leaves_no_valid_final_artifact` | PASSED |
| 6 | Segunda tentativa após recuperação conclui em `AWAITING_APPROVAL` sem interferência da antiga | `test_06_second_attempt_after_recovery_completes_cleanly` | PASSED |
| 7 | Identidade incorreta não pode encerrar processo externo | `test_07_wrong_identity_cannot_terminate_external_process` | PASSED |

### 4.2 Regressão Completa
- **8 testes do complemento anterior + 24 testes Job Lifecycle + 48 testes Prompts 1–2 e Migrations:**  
  `80 passed, 0 failed, 2 skipped (PostgreSQL staging)` em 54.54s
- **289 testes Watchdog Tasks 1–6 (`tests/unit/` + `tests/integration/`):**  
  `289 passed, 0 failed, 0 skipped` em 24.11s

### 4.3 Total Consolidado
- **`376 passed, 0 failed, 2 skipped (PostgreSQL staging)`**
- **Prompt 4:** Não iniciado — aguardando autorização explícita.
