# SPRINT_STABILIZATION_02_JOB_LIFECYCLE.md

**Projeto:** Dark Channel Factory v2.7.6  
**Sprint / Prompt:** Prompt 3 — Job Lifecycle, Atomic Claim and Concurrency  
**Ambiente:** Windows 11 64-bit | Python 3.11.9 64-bit (`.venv_homolog\Scripts\python.exe`)  
**Banco de Homologação:** SQLite isolado (`sqlite:///./homolog_data/factory_homolog.db`, WAL + `busy_timeout=15000ms` + `foreign_keys=ON`)  
**Política de Publicação:** Controlada (aprovação humana obrigatória — nenhuma publicação automática habilitada)

---

## 1. Diagnóstico Original

Na auditoria inicial de `cloud_hub/main.py`, `cloud_hub/models.py`, `desktop_node.py`, `desktop_worker/main.py`, `factory_service.py`, `migrate_db.py` e módulos do Watchdog (Tasks 1–6), foram comprovadas as seguintes falhas críticas de ciclo de vida, concorrência e segurança:

1. **Claim não-atômico em `GET /worker/next-job/{market_region}`:** executava apenas `SELECT ... .first()` sem lock transacional, sem alterar o `status` do job, sem gravar `worker_id` e sem criar registro de tentativa (`attempt_id`). Múltiplos workers concorrentes recebiam o **mesmo** `job_id`.
2. **Fallback global inseguro por e-mail fixo:** quando não encontrava job na região, `get_next_job` fazia fallback para `Tenant.email == "derikmoretti@gmail.com"`, violando isolamento multi-tenant. O mesmo e-mail fixo estava hardcoded em `/jobs/create` (`is_super_admin`) e `/admin/init-super-admin`.
3. **Ausência de autenticação e autorização nos endpoints de worker:** `/worker/next-job/{market_region}` e `/worker/report-status/{job_id}` eram públicos (sem validação de identidade do worker, tenant ou canal).
4. **Ausência de histórico de tentativas, leases, heartbeats e fencing tokens:** `VideoJob` não possuía `active_attempt_id`, `attempt_count`, `fencing_token`, `lease_expires_at` ou `heartbeat_at`, e não existia a tabela `video_job_attempts`. Qualquer worker antigo ou requisição arbitrária sobrescrevia o `status` de qualquer job.
5. **Ausência de State Machine centralizada:** `POST /worker/report-status/{job_id}` aceitava qualquer string arbitrária em `status`, permitindo pular direto para `PUBLISHED` sem aprovação humana e sem `published_url` válida, ou reabrir estados terminais.
6. **Bug de publicação prematura e endpoint inexistente no `desktop_node.py`:** `start_worker()` reportava `PUBLISHED` imediatamente após `render_video()` retornar `True` (antes do upload) e `upload_worker_loop()` / QC chamavam `/worker/job-status` inexistente.
7. **Ausência de serviço de recuperação de jobs abandonados:** jobs travados em processamento ou upload permaneciam indefinidamente sem detecção de lease expirado nem proteção contra retry inseguro de upload (`UPLOAD_UNKNOWN`).

---

## 2. Causa Raiz

A causa raiz era a ausência de uma camada transacional unificada de controle de execução no banco de dados:
- O modelo de dados rastreava apenas um campo `status` mutável em `video_jobs`, sem entidade de tentativa (`VideoJobAttempt`), sem restrição única para tentativa ativa e sem `fencing_token` monotônico.
- Os endpoints de worker confiavam em parâmetros livres do cliente sem autenticação de `WorkerNode` no servidor.
- Não havia validação centralizada de transições de estado nem separação entre recuperação de renderização (reversível) e recuperação de upload externo (irreversível, sujeito a `UPLOAD_UNKNOWN` + Watchdog Tasks 1–6).

---

## 3. Arquitetura Anterior vs. Nova Arquitetura

| Dimensão | Arquitetura Anterior | Nova Arquitetura (Prompt 3) |
|---|---|---|
| **Aquisição de Job** | `SELECT ... .first()` sem lock, sem mutação de estado | `claim_next_job_atomic()` em transação única (`BEGIN IMMEDIATE` no SQLite / `FOR UPDATE SKIP LOCKED` no PostgreSQL) + `UPDATE` condicional + `INSERT` em `video_job_attempts` |
| **Tentativas** | Inexistente | Tabela `video_job_attempts` com histórico completo + índice parcial `UNIQUE (job_id) WHERE is_active = TRUE` |
| **Fencing Token** | Inexistente | `fencing_token` monotônico por job validado no banco dentro da mesma transação em todo heartbeat, transição e cancelamento |
| **Lease e Heartbeat** | Inexistente | `lease_expires_at` (UTC) configurável + `POST /worker/heartbeat/{job_id}` validando tupla completa |
| **State Machine** | String livre em `report_status` | `JobState` + `validate_state_transition()` centralizados, bloqueando transições inválidas, estados terminais, `UPLOAD_UNKNOWN` e publicação sem aprovação humana |
| **Recuperação** | Inexistente | `recover_abandoned_jobs()` atômico (impede dupla recuperação) + integração com Watchdog Tasks 1–6 (`resolve_upload_unknown_with_watchdog_and_reconciliation`) |
| **Segurança Worker** | Sem auth + fallback `derikmoretti@gmail.com` | Tabela `worker_nodes` com token hash SHA-256 (`X-Worker-ID` + `Authorization: Bearer`), escopo de tenant/canal derivado no servidor, zero fallbacks globais |

---

## 4. Diagrama de Aquisição, Execução e Recuperação

```mermaid
flowchart TD
    Q["QUEUED"] -->|"claim_next_job_atomic()<br/>(BEGIN IMMEDIATE / SKIP LOCKED)<br/>fencing_token += 1"| C["CLAIMED"]
    C -->|"Worker autenticado + fencing_token"| P["PROCESSING"]
    P -->|"POST /worker/heartbeat<br/>(estende lease_expires_at UTC)"| P
    P -->|"Lease expira -> recover_abandoned_jobs()<br/>invalida fencing_token"| Q
    P --> R["RENDERED"]
    R --> QCP["QC_PENDING"]
    QCP --> QCA["QC_APPROVED"]
    QCA -->|"Encerra tentativa de render"| AW["AWAITING_APPROVAL"]
    AW -->|"Aprovação Humana Explícita<br/>POST /jobs/{id}/approve-publish"| AFP["APPROVED_FOR_PUBLISH"]
    AFP -->|"claim_next_job_atomic(phase=UPLOAD)<br/>fencing_token += 1"| UP["UPLOADING"]
    UP -->|"URL YouTube válida + fencing_token"| PUB["PUBLISHED (Terminal)"]
    UP -->|"Lease expira / Crash / Erro rede"| UNK["UPLOAD_UNKNOWN (Bloqueado)"]
    UNK -->|"Watchdog TREE_TERMINATED/EXECUTION_ISOLATED<br/>+ Reconciliação CONFIRMED_ABSENT"| AFP
    UNK -->|"Reconciliação FOUND_PUBLISHED + URL"| PUB
    Q & C & P & R & QCP & QCA & AW & AFP & UP -->|"cancel_job_atomic()<br/>fencing_token += 1"| CAN["CANCELLED (Terminal)"]
```

---

## 5. Modelo de Dados

Alterações implementadas em `cloud_hub/models.py`:

### 5.1 Extensão aditiva em `VideoJob` (`video_jobs`)
- `active_attempt_id: Optional[UUID]` (indexado)
- `attempt_count: int` (default `0`)
- `fencing_token: int` (default `0`, monotônico por `job_id`)
- `lease_expires_at: Optional[datetime]` (UTC, indexado)
- `heartbeat_at: Optional[datetime]` (UTC)
- Relacionamento `attempts: List[VideoJobAttempt]`

### 5.2 Nova tabela `VideoJobAttempt` (`video_job_attempts`)
- `attempt_id` (PK, UUID)
- `job_id` (FK `video_jobs.id`, indexado)
- `worker_id` (VARCHAR 128, indexado)
- `tenant_id` (FK `tenants.id`, indexado)
- `channel_id` (FK `channels.id`, indexado)
- `attempt_number` (INTEGER)
- `fencing_token` (BIGINT/INTEGER, indexado)
- `status` (VARCHAR 64, indexado)
- `is_active` (BOOLEAN, indexado)
- `claimed_at`, `started_at`, `heartbeat_at`, `lease_expires_at`, `finished_at` (UTC)
- `error_message` (TEXT)
- `execution_id`, `termination_verification`, `reconciliation_status` (correlação direta com Watchdog Tasks 1–6)

**Restrições de integridade no banco:**
- `uq_video_job_attempts_one_active`: índice único parcial em `(job_id) WHERE is_active = TRUE` (SQLite `WHERE is_active = 1`) — garante no nível do banco no máximo 1 tentativa ativa por job.
- `uq_video_job_attempts_job_fencing`: `UNIQUE (job_id, fencing_token)`.
- `uq_video_job_attempts_job_number`: `UNIQUE (job_id, attempt_number)`.

### 5.3 Nova tabela `WorkerNode` (`worker_nodes`)
- `id` (PK, UUID), `worker_id` (UNIQUE), `tenant_id` (FK `tenants.id`), `channel_id` (FK `channels.id`, nullable para workers multi-canal do mesmo tenant), `token_hash` (SHA-256), `active` (BOOLEAN), `created_at`, `last_seen_at`.

---

## 6. Migrations (`migrate_db.py` — Migration 010)

- **Idempotente** tanto em SQLite quanto em PostgreSQL (`IF NOT EXISTS` + checagem de colunas em SQLite).
- **Preservação de dados históricos:** jobs existentes em `video_jobs` mantêm seus dados intactos com `fencing_token = 0`, `attempt_count = 0` e `active_attempt_id = NULL`.
- **Bloqueio de startup em falha:** `factory_service.py` executa `migrate(engine)` diretamente (sem usar `create_all()` como substituto) e encerra com `sys.exit(1)` em caso de erro.
- **Execução em homologação:** executada 2x consecutivas sobre `sqlite:///./homolog_data/factory_homolog.db` via `.venv_homolog\Scripts\python.exe` com saída `HOMOLOG_MIGRATION_010_OK`.
- **Rollback documentado (`migrate_db.downgrade`):** remove índices parciais/únicos, dropa `video_job_attempts` e `worker_nodes`, e remove as 5 colunas aditivas de `video_jobs` preservando integralmente os jobs históricos (validado em `test_migration_010_job_lifecycle_upgrade_idempotency_and_downgrade`).

---

## 7. Implementação de Atomic Claim

Implementado em `cloud_hub/core/job_lifecycle.py::claim_next_job_atomic()`:
- **SQLite:** inicia transação de escrita com `BEGIN IMMEDIATE` (WAL + `busy_timeout=15000ms`), serializando escritores concorrentes entre threads e processos OS.
- **PostgreSQL:** utiliza `SELECT ... FOR UPDATE SKIP LOCKED` na seleção de candidatos.
- **Ambos os dialetos:** executam `UPDATE video_jobs SET status='CLAIMED', worker_id=..., active_attempt_id=..., attempt_count=attempt_count+1, fencing_token=fencing_token+1, ... WHERE id=:job_id AND channel_id=:channel_id AND status IN (...) AND active_attempt_id IS NULL AND COALESCE(fencing_token, 0)=:expected_prev_fencing AND (lease_expires_at IS NULL OR lease_expires_at <= :now_ts)` validando `rowcount == 1`, seguido do `INSERT` em `video_job_attempts` na **mesma transação**. Falha em qualquer etapa executa `ROLLBACK` completo.

---

## 8. Implementação de Lease

- **Prazos configuráveis via ambiente (com defaults documentados):**
  - `JOB_RENDER_LEASE_SECONDS`: padrão `900` (15 minutos).
  - `JOB_UPLOAD_LEASE_SECONDS`: padrão `600` (10 minutos).
- Todas as datas (`claimed_at`, `started_at`, `heartbeat_at`, `lease_expires_at`, `finished_at`) são persistidas em **UTC**.
- Proteção contra dupla recuperação via `UPDATE` condicional validando `fencing_token = :prev_fencing` e incrementando `fencing_token` atomicamente.

---

## 9. Implementação de Heartbeat

- Endpoint: `POST /worker/heartbeat/{job_id}` (e `POST /worker/heartbeat`).
- Intervalo configurável: `JOB_HEARTBEAT_INTERVAL_SECONDS` (padrão `30` segundos).
- Valida no banco, dentro da mesma transação: `job_id`, `attempt_id`, `worker_id`, `fencing_token`, `tenant_id`, `channel_id`, `status` ativo de worker e `lease_expires_at > now_utc`.
- Heartbeats de tentativas antigas, com `attempt_id` incorreto, `fencing_token` obsoleto ou lease já expirado são rejeitados com HTTP `409 Conflict`.

---

## 10. Implementação de Fencing Token

- Monotônico por `job_id` (`fencing_token = COALESCE(fencing_token, 0) + 1`), nunca decrementado.
- Validado diretamente no `WHERE` das instruções `UPDATE` no banco de dados em:
  - `renew_attempt_heartbeat()`
  - `transition_job_state_fenced()`
  - `cancel_job_atomic()`
  - `recover_abandoned_jobs()`
- Qualquer operação com token antigo ou tentativa substituída recebe `FencingTokenConflictError` (HTTP `409 Conflict`) sem mutar o banco.

---

## 11. State Machine

Implementada em `cloud_hub/core/job_lifecycle.py` (`JobState`, `ALLOWED_STATE_TRANSITIONS`, `validate_state_transition()`):
- **Estados canônicos suportados:** `QUEUED`, `CLAIMED`, `PROCESSING`, `RENDERED`, `QC_PENDING`, `QC_APPROVED`, `AWAITING_APPROVAL`, `APPROVED_FOR_PUBLISH`, `UPLOADING`, `PUBLISHED`, `UPLOAD_UNKNOWN`, `FAILED`, `CANCELLED`.
- **Regras aplicadas:**
  - Transições inválidas são rejeitadas com `InvalidStateTransitionError` (HTTP `409`).
  - Estados terminais (`PUBLISHED`, `FAILED`, `CANCELLED`) não podem ser reabertos.
  - `APPROVED_FOR_PUBLISH` exige aprovação humana explícita (`POST /jobs/{job_id}/approve-publish`); workers são bloqueados de auto-aprovar ou pular para `UPLOADING`/`PUBLISHED`.
  - `PUBLISHED` exige origem em `UPLOADING` (ou reconciliação verificada de `UPLOAD_UNKNOWN`) **e** `published_url` válida do YouTube.
  - `UPLOAD_UNKNOWN` bloqueia retry automático.

---

## 12. Recuperação de Jobs Abandonados

Implementada em `recover_abandoned_jobs()` (integrada também ao loop periódico de `factory_service.py` e exposta via `POST /admin/recover-abandoned-jobs`):
- Detecta leases expirados (`lease_expires_at <= now_utc`) e inconsistências entre `video_jobs` e `video_job_attempts`.
- **Fase pré-upload (`CLAIMED`, `PROCESSING`, `RENDERED`, `QC_PENDING`):** invalida o `fencing_token` anterior (`+1`), marca a tentativa como `EXPIRED` preservando o histórico e devolve o job para `QUEUED` (ou `FAILED` se `attempt_count >= max_retries`).
- **Fase de upload (`UPLOADING`):** **nunca** autoriza retry apenas por expiração de lease. Move o job atomicamente para `UPLOAD_UNKNOWN`, invalida o `fencing_token` anterior e bloqueia novos claims.
- **Resolução de `UPLOAD_UNKNOWN` (`resolve_upload_unknown_with_watchdog_and_reconciliation`):** somente autoriza nova tentativa (`APPROVED_FOR_PUBLISH`) quando há **ambas** as comprovações: `reconciliation_status == 'CONFIRMED_ABSENT'` **E** evidência do Watchdog em `{'TREE_TERMINATED', 'EXECUTION_ISOLATED'}`. Cenários inconclusivos (`INCONCLUSIVE`, `CHECK_FAILED`, `MULTIPLE_CANDIDATES`) mantêm o job bloqueado em `UPLOAD_UNKNOWN`.

---

## 13. Segurança Multi-Tenant

- Todos os endpoints de worker (`/worker/next-job`, `/worker/next-job/{market_region}`, `/worker/heartbeat/{job_id}`, `/worker/report-status/{job_id}`, `/worker/job-status`) exigem autenticação via `get_current_worker` (`X-Worker-ID` + `Authorization: Bearer <token>` ou `X-Worker-Token`).
- Tokens são armazenados exclusivamente como hash SHA-256 (`worker_nodes.token_hash`), comparados com `secrets.compare_digest` e nunca expostos em logs ou respostas HTTP.
- Removido o fallback global de `derikmoretti@gmail.com` em `cloud_hub/main.py` (`/worker/next-job`, `/jobs/create`, `/admin/init-super-admin`).
- Endpoints administrativos (`/admin/init-super-admin`, `/admin/all-jobs`, `/admin/recover-abandoned-jobs`, `/api/cron/trigger-master`) protegidos por `authenticate_admin`.
- Tentativas de acessar outro `tenant_id` ou `channel_id` fora do escopo do worker autenticado retornam HTTP `403 Forbidden`.

---

## 14. Testes e Evidências

Executados exclusivamente com `.venv_homolog\Scripts\python.exe` (Python 3.11.9 64-bit) contra banco SQLite real em disco (sem mocks de banco):

### 14.1 Suíte Obrigatória do Prompt 3 (`tests/test_job_lifecycle_concurrency.py`)
Comando: `.\.venv_homolog\Scripts\python.exe -m pytest tests/test_job_lifecycle_concurrency.py -v`  
**Resultado:** **`24 passed, 0 failed` em 20.62s**

| # | Cenário Obrigatório | Teste | Status |
|---|---|---|---|
| 1 | Claim por um único worker | `test_01_single_worker_atomic_claim` | PASSED |
| 2 | Dois workers concorrentes pelo mesmo job | `test_02_two_concurrent_workers_same_job` | PASSED |
| 3 | Dez workers concorrentes | `test_03_ten_concurrent_workers_same_job` | PASSED |
| 4 | Heartbeat válido | `test_04_valid_heartbeat_extends_lease` | PASSED |
| 5 | Heartbeat com `attempt_id` incorreto | `test_05_heartbeat_with_wrong_attempt_id_rejected` | PASSED |
| 6 | Heartbeat com fencing token antigo | `test_06_heartbeat_with_stale_fencing_token_rejected` | PASSED |
| 7 | Lease expirado | `test_07_expired_lease_rejects_late_heartbeat_and_recovers` | PASSED |
| 8 | Recuperação concorrente (2 processos OS) | `test_08_concurrent_recovery_proteced_against_double_recovery` | PASSED |
| 9 | Worker antigo tentando atualizar status | `test_09_stale_worker_status_update_rejected` | PASSED |
| 10 | Tentativa antiga tentando finalizar job | `test_10_stale_attempt_same_worker_cannot_finalize_job` | PASSED |
| 11 | Tenant incorreto | `test_11_wrong_tenant_blocked_on_claim_heartbeat_and_status` | PASSED |
| 12 | `channel_id` incorreto | `test_12_wrong_channel_id_blocked` | PASSED |
| 13 | Worker sem autenticação | `test_13_unauthenticated_worker_rejected_and_no_token_leak` | PASSED |
| 14 | Worker sem permissão (inativo) | `test_14_inactive_or_unauthorized_worker_rejected` | PASSED |
| 15 | Falha do banco durante claim (trigger SQLite + rollback) | `test_15_database_failure_during_claim_rolls_back_cleanly` | PASSED |
| 16 | Reinicialização durante processamento | `test_16_restart_during_processing_persists_state_consistently` | PASSED |
| 17 | Recuperação após falha | `test_17_recovery_after_worker_crash_and_completion_by_second_worker` | PASSED |
| 18 | Job cancelado | `test_18_cancelled_job_invalidates_token_and_preserves_attempt_history` | PASSED |
| 19 | Job terminal | `test_19_terminal_states_cannot_be_reopened` | PASSED |
| 20 | Estado `UPLOAD_UNKNOWN` + Watchdog | `test_20_upload_unknown_blocks_unsafe_retry_and_integrates_watchdog_evidence` | PASSED |
| 21 | Publicação sem aprovação | `test_21_publish_without_human_approval_strictly_blocked` | PASSED |
| 22 | Preservação das tentativas anteriores | `test_22_previous_attempts_history_fully_preserved` | PASSED |
| 23 | Isolamento entre quatro canais | `test_23_four_channels_strict_isolation` | PASSED |
| 24 | Concorrência entre processos OS independentes (4 processos `spawn`) | `test_24_concurrency_across_independent_os_processes` | PASSED |

### 14.2 Regressão Prompts 1–2 e Migrations
Comando: `.\.venv_homolog\Scripts\python.exe -m pytest tests/test_migrations.py tests/test_scheduler_idempotency.py tests/test_scheduler_viral_theme.py tests/test_security_and_baseline.py tests/test_admin_auth_security.py -v`  
**Resultado:** **`48 passed, 2 skipped (PostgreSQL staging), 0 failed` em 24.24s** (inclui `test_migration_010_job_lifecycle_upgrade_idempotency_and_downgrade` — PASSED).

---

## 15. Regressão Watchdog (Tasks 1–6)

Nenhum arquivo de `desktop_worker/watchdog/` foi modificado.  
Comando executado com Python 3.11.9 64-bit base + `PYTHONPATH=.venv_homolog\Lib\site-packages` (evitando o launcher shim de venv no Windows Job Object, conforme documentado em `SPRINT_STABILIZATION_01_SCHEDULER.md` §10.2):  
`C:\Users\User\AppData\Local\Programs\Python\Python311\python.exe -m pytest tests/unit/ tests/integration/ -q`  
**Resultado:** **`289 passed, 0 failed` em 18.14s**.

---

## 16. Limitações PostgreSQL

- **Ambiente PostgreSQL de staging indisponível** na máquina local (sem serviço PostgreSQL ativo, sem Docker Desktop rodando e sem `TEST_DATABASE_URL` configurada).
- Conforme regra de homologação, **não foi utilizada conexão com produção** e **não se afirma homologação em PostgreSQL real**.
- Os comandos DDL da Migration 010 (incluindo índice parcial `uq_video_job_attempts_one_active`) e o uso de `FOR UPDATE SKIP LOCKED` foram implementados com compatibilidade sintática PostgreSQL, permanecendo pendentes de validação em instância PostgreSQL staging dedicada.

---

## 17. Riscos Remanescentes

1. **Validação em PostgreSQL staging real:** pendente de provisionamento de instância PostgreSQL isolada (`TEST_DATABASE_URL` + `ALLOW_DESTRUCTIVE_DB_TESTS=1`) para validar `FOR UPDATE SKIP LOCKED` e Migration 010 no catálogo do PostgreSQL.
2. **Provisionamento de credenciais de workers:** operadores devem registrar cada worker em `worker_nodes` (via `register_worker_node`) e configurar `WORKER_ID` + `WORKER_AUTH_TOKEN` no ambiente local do worker antes de operar contra o Cloud Hub.
3. **Dependências adicionadas ao `.venv_homolog`:** `argon2-cffi`, `httpx`, `jinja2` e `python-multipart` foram instaladas no `.venv_homolog` para execução dos testes de API FastAPI.

---

## 18. Decisão Final

**APROVADO COM RESTRIÇÕES (COMPLEMENTO DE INTEGRAÇÃO HOMOLOGADO)**

- **Aprovado integralmente em SQLite de homologação:**
  - `10/10 PASSED` na suíte de Hardening Final — Herança Restrita de Handles (`STARTUPINFOEXW` + `PROC_THREAD_ATTRIBUTE_HANDLE_LIST`), Evidência de Terminação no `JobHeartbeatManager`, Cancelamento de Serviços Externos (ElevenLabs/Edge-TTS) e Limpeza Global + `termination_in_progress` no `RenderAttemptJobGuard` (`tests/test_final_hardening_prompt3.py` — detalhes em `SPRINT_STABILIZATION_02_FINAL_HARDENING.md`);
  - `8/8 PASSED` na suíte do Complemento Final de Processo Suspenso (`CREATE_SUSPENDED`), Contenção de Descendentes, Evidência de Terminação e `render_video()` Real com FFmpeg Ativo (`tests/test_process_launch_suspended_containment.py` — detalhes em `SPRINT_STABILIZATION_02_PROCESS_LAUNCH_HOMOLOGATION.md`);
  - `7/7 PASSED` na suíte de integração operacional real Watchdog + Cancelamento do Render (`tests/test_watchdog_render_integration.py` — detalhes em `SPRINT_STABILIZATION_02_WATCHDOG_RENDER_INTEGRATION.md`);
  - `8/8 PASSED` na suíte do Complemento de Integração (`tests/test_job_lifecycle_integration_fixes.py` — detalhes em `SPRINT_STABILIZATION_02_INTEGRATION_FIXES.md`);
  - `24/24 PASSED` nos testes de Job Lifecycle (`tests/test_job_lifecycle_concurrency.py`);
  - `48/48 PASSED` (`2 skipped` PostgreSQL staging) em Migrations (incl. Migration 010) e Prompts 1–2;
  - `289/289 PASSED` na regressão completa do Watchdog Tasks 1–6.
  - **Total consolidado:** `394 passed, 0 failed, 2 skipped (PostgreSQL staging)`.
- **Restrição explícita registrada:** homologação em PostgreSQL staging real permanece pendente por indisponibilidade de instância PostgreSQL dedicada neste ambiente (produção intocada). Prompt 4 não iniciado — aguardando auditoria independente e autorização explícita.

- **Correção Residual Prompt 3 (2026-11-24):**
  - `desktop_worker/watchdog/job_object.py`: restauração explícita de `HANDLE_FLAG_INHERIT` em `finally` com sincronização (`_HANDLE_INHERITANCE_LOCK`) e verificação de validade do handle.
  - `desktop_worker/render_job_guard.py`: cleanup pós-`ResumeThread` via `TerminateJobObject` com verificação da árvore e preservação de evidência (`PROCESS_TREE_TERMINATED` / `PROCESS_TREE_TERMINATION_INCONCLUSIVE`).
  - `6/6 PASSED` em `tests/integration/test_win_handle_lifetime_and_post_resume.py` (cenários A–F com primitivas reais Win32).

---

## Atualização — Regressão Limpa e Correção de SQLite Lock (v2.7.6 — Prompt 3)

- Corrigida a ordem de PRAGMAs em `agents/orchestrator/global_scheduler.py` (`PRAGMA busy_timeout=15000;` antes de `PRAGMA journal_mode=WAL;`), eliminando `sqlite3.OperationalError: database is locked` durante conexões concorrentes.
- Regressão de Job Lifecycle e Migrations (`tests/test_job_lifecycle_concurrency.py`, `tests/test_job_lifecycle_integration_fixes.py`, `tests/test_migrations.py`) executada sequencialmente: **41 passed, 2 skipped, 0 failed**.


---

## Prompt 3 — Correção de Pendências da Auditoria Independente (v2.7.6)

- **Hardening de terminação pós-falha de restauração** (`desktop_worker/watchdog/job_object.py`, `Win32Api.create_process_suspended()`):
  - Verificação explícita do retorno booleano de `terminate_process()` e do resultado de `wait_for_single_object()` (confirmação apenas com `WAIT_OBJECT_0`, erro explícito em `WAIT_TIMEOUT` ou outro código).
  - Isolamento individual de exceções por operação (`get_handle_inheritable`/`set_handle_inheritable`, `terminate_process`, `wait_for_single_object`, `close_handle(hProcess)`, `close_handle(hThread)`) com log de falhas e códigos Win32.
  - Garantia de tentativa de fechamento de `hProcess` e `hThread` mesmo quando outra operação falha; nunca retorna `PROCESS_INFORMATION` nem chama `ResumeThread` após falha de restauração.
- **Fortalecimento dos testes C, C2, D e E** (`tests/integration/test_handle_lifetime_windows.py`):
  - **C / C2**: Confirmação de criação suspensa sem execução prévia ao abort, terminação real, `WAIT_OBJECT_0`, fechamento dos handles, ausência de `ResumeThread`, e cenários de falha em `TerminateProcess` e timeout em `WaitForSingleObject`.
  - **D**: Falha de restauração nos dois handles, processamento de ambos, encerramento, espera `WAIT_OBJECT_0`, fechamento de `hProcess`/`hThread`, ausência de `ResumeThread` e logs de ambas as falhas.
  - **E**: Evidência efetiva em `last_termination_evidence` (`final_status == "PROCESS_TREE_TERMINATED"`, `active_processes_after == 0`, `active_pids_after == []`).
- **Regressão sequencial**:
  - Handle Lifetime: 6 passed
  - Hardening Final: 10 passed
  - Processo Suspenso e Renderizador: 8 passed
  - Integração Watchdog + Render: 7 passed
  - Job Lifecycle e Migrations: 41 passed, 2 skipped
  - Prompts 1–2: 6 passed
  - Watchdog Tasks 1–6: 216 passed
