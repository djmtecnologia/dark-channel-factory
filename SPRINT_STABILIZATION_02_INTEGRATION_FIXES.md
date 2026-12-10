# SPRINT_STABILIZATION_02_INTEGRATION_FIXES.md

**Projeto:** Dark Channel Factory v2.7.6  
**Sprint / Prompt:** Complemento de Homologação — Prompt 3 (Integração Real do Job Lifecycle)  
**Ambiente:** Windows 11 64-bit | Python 3.11.9 64-bit (`.venv_homolog\Scripts\python.exe`)  
**Banco de Homologação:** SQLite isolado (`WAL + busy_timeout=15000ms + foreign_keys=ON`)  
**PostgreSQL:** Pendente até provisionamento de staging dedicado (nenhuma credencial real de produção ou YouTube utilizada)

---

## 1. Resumo das 5 Pendências Corrigidas

Todos os componentes previamente aprovados (Migration 010, `VideoJobAttempt`, `WorkerNode`, Atomic Claim, Fencing Token, State Machine, Recuperação de Jobs, Watchdog Tasks 1–6 e Prompts 1–2) foram preservados integralmente.

| # | Pendência da Auditoria | Correção Aplicada | Arquivos |
|---|---|---|---|
| 1 | Heartbeat ausente no worker real (`desktop_node.py`) | Criado `JobHeartbeatManager` em thread dedicada integrado a `desktop_node.execute_claimed_job()` e `start_worker()`, com encerramento seguro acoplado ao Watchdog (`WindowsJobObject.terminate()` / `close()` + `_abort_event`) em caso de HTTP 409 / perda de lease / falhas consecutivas, bloqueando novos `report-status` após perda de propriedade. | `desktop_worker/heartbeat_manager.py`, `desktop_node.py` |
| 2 | Caminho de upload automático via `ALLOW_CONTROLLED_UPLOAD_QUEUE` em `desktop_node.py` | Removida a inicialização automática da thread `upload_worker_loop`, desabilitada a função `upload_worker_loop()` (`UPLOAD_QUEUE_DISABLED_UNTIL_PROMPT_4 = True`) e removido o enfileiramento em `render_video()`. Mesmo com `ALLOW_CONTROLLED_UPLOAD_QUEUE=true`, nenhuma chamada a `publish_video_to_youtube` ocorre e o job encerra em `AWAITING_APPROVAL` com material preservado para revisão humana. | `desktop_node.py` |
| 3 | `market_region` ignorado em `get_next_job(market_region)` | Implementadas `normalize_market_region()` e `resolve_channel_canonical_region()` em `cloud_hub/core/job_lifecycle.py` e validação estrita no servidor em `claim_next_job_atomic()` + `cloud_hub/main.py`. Workers vinculados a uma região/canal (ex.: `en-US`) recebem HTTP `403 Forbidden` ao tentar reivindicar `fr-FR`, `es-ES`, `de-DE` ou `ALL`. Escopo multi-região só é aceito quando autorizado explicitamente no servidor (`MULTI_REGION_WORKER_IDS` + `worker.channel_id is None`). | `cloud_hub/core/job_lifecycle.py`, `cloud_hub/main.py` |
| 4 | `_begin_atomic_write_transaction()` não executava `BEGIN IMMEDIATE` no SQLite | Em SQLAlchemy 2.x + pysqlite, `session.connection()` inicia a transação lógica (`conn.in_transaction() == True`) antes do driver abrir a transação física (`dbapi_connection.in_transaction == False`). A verificação foi corrigida para inspecionar `raw_dbapi.in_transaction` e emitir `conn.exec_driver_sql("BEGIN IMMEDIATE")` antes da leitura de candidatos, adquirindo o lock `RESERVED` real sem quebrar rollback, índices únicos ou PostgreSQL. | `cloud_hub/core/job_lifecycle.py` |
| 5 | Falta de validação temporal do lease no próprio `UPDATE` de `transition_job_state_fenced()` | Adicionadas as cláusulas `AND lease_expires_at IS NOT NULL AND lease_expires_at > :lease_check_now` diretamente no `UPDATE video_jobs` dentro da mesma transação (com `lease_check_now` reavaliado no momento do `UPDATE`), rejeitando lease expirado entre a leitura inicial e a escrita com `FencingTokenConflictError` e rollback completo. | `cloud_hub/core/job_lifecycle.py` |

---

## 2. Evidências de Testes Executados

### 2.1 Nova Suíte de Integração do Complemento (`tests/test_job_lifecycle_integration_fixes.py`)
Comando: `.\.venv_homolog\Scripts\python.exe -m pytest tests/test_job_lifecycle_integration_fixes.py -v`  
**Resultado:** **`8 passed, 0 failed, 0 skipped` em 8.37s**

| # | Cenário Obrigatório | Teste | Status |
|---|---|---|---|
| 1 | Heartbeat real no `desktop_node.py` durante render > intervalo de heartbeat | `test_01_desktop_node_real_heartbeat_during_long_render` | PASSED |
| 2 | Renderização > 15 minutos (20 min) mantendo lease válido com heartbeats | `test_02_render_over_15_minutes_keeps_lease_valid_with_heartbeats` | PASSED |
| 3 | Fencing durante render + interrupção segura + Watchdog `terminate()` | `test_03_fencing_conflict_during_render_aborts_safely_with_watchdog` | PASSED |
| 4 | Perda de heartbeat por falha de rede -> aborto seguro + Watchdog | `test_04_heartbeat_network_loss_triggers_safe_abort` | PASSED |
| 5 | `ALLOW_CONTROLLED_UPLOAD_QUEUE=true` sem upload + publicação bloqueada + `AWAITING_APPROVAL` | `test_05_allow_controlled_upload_queue_true_never_uploads_and_stays_awaiting_approval` | PASSED |
| 6 | Isolamento de `market_region` com 4 canais independentes (`en-US`, `fr-FR`, `es-ES`, `de-DE`) | `test_06_market_region_isolation_across_four_channels` | PASSED |
| 7 | `BEGIN IMMEDIATE` efetivamente executado antes do `SELECT` + prova de lock `RESERVED` | `test_07_sqlite_begin_immediate_actually_executed_before_candidate_select` | PASSED |
| 8 | Lease expirando entre leitura inicial e `UPDATE` rejeitado na própria instrução SQL | `test_08_lease_expiring_between_initial_read_and_update_is_rejected_in_sql` | PASSED |

### 2.2 Regressão Completa — 24 Testes de Job Lifecycle + Prompts 1 e 2 + Migrations
Comando: `.\.venv_homolog\Scripts\python.exe -m pytest tests/test_job_lifecycle_concurrency.py tests/test_migrations.py tests/test_scheduler_idempotency.py tests/test_scheduler_viral_theme.py tests/test_security_and_baseline.py tests/test_admin_auth_security.py -v`  
**Resultado:** **`72 passed, 0 failed, 2 skipped` em 48.33s**
- `24/24 PASSED` em `tests/test_job_lifecycle_concurrency.py`
- `48/48 PASSED` em Migrations (incl. Migration 010) e Prompts 1–2
- `2 SKIPPED` exclusivamente testes PostgreSQL staging (`test_postgres_real_migration_upgrade_idempotency_and_downgrade` e `test_postgres_homonymous_constraint_in_other_schema_does_not_block_migration`)

### 2.3 Regressão Completa — Watchdog Tasks 1–6
Comando: `$env:PYTHONPATH=".venv_homolog\Lib\site-packages"; C:\Users\User\AppData\Local\Programs\Python\Python311\python.exe -m pytest tests/unit/ tests/integration/ -q`  
**Resultado:** **`289 passed, 0 failed, 0 skipped` em 24.50s**

---

## 3. Consolidação Final

- **Total Geral:** **`369 passed, 0 failed, 2 skipped (PostgreSQL staging)`**
- **Status:** Todas as 5 pendências da auditoria independente foram corrigidas e comprovadas com testes reais em SQLite de homologação.
- **Prompt 4:** Não iniciado — aguardando autorização explícita.
