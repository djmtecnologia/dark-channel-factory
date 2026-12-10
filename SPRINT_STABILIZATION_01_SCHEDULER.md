# SPRINT_STABILIZATION_01_SCHEDULER.md

**Projeto:** Dark Channel Factory v2.7.6  
**Sprint / Prompt:** Prompt 2 — Scheduler e Idempotência  
**Ambiente:** Windows 11 64-bit | Python 3.11.9 64-bit (`.venv_homolog\Scripts\python.exe`)  
**Banco de Homologação:** SQLite isolado (`sqlite:///./homolog_data/factory_homolog.db`, modo WAL + `busy_timeout=15000ms`)  
**Variáveis de Homologação (sem segredos):**
- `FACTORY_ENV=homologation`
- `DATABASE_URL=sqlite:///./homolog_data/factory_homolog.db`
- `CLOUD_HUB_URL=http://127.0.0.1:8000`
- `OUTPUT_DIR=homolog_data/output`
- `LOGS_DIR=homolog_data/logs`
- `DRY_RUN=true`
- `SKIP_UPLOAD=true`
- `MOCK_LLM=true`

---

## 1. Diagnóstico Original

Na inspeção inicial de `factory_service.py`, `agents/orchestrator/global_scheduler.py`, `cloud_hub/models.py` e `migrate_db.py`, foram identificados os seguintes problemas críticos:

1. **Loop periódico sem idempotência persistente:** `factory_service.py` executava `scheduler.run_daily_cycle()` a cada 10 minutos (`if now_ts - last_creation_check > 600:`) usando apenas `last_creation_check = 0` em memória. A cada execução de 10 minutos ou reinicialização do serviço, o scheduler criava novos 12 jobs por canal (3 LONG + 9 SHORT), gerando duplicação massiva.
2. **Ausência de chave de idempotência e restrição de unicidade no banco:** `VideoJob` não possuía `idempotency_key`, `scheduled_date_local` nem `slot_index`, e não havia índice `UNIQUE` impedindo duplicatas.
3. **Inserção não-atômica e vulnerável a concorrência:** Tanto `run_daily_cycle()` quanto `_replicate_to_global()` utilizavam inserções diretas ou o padrão inseguro `SELECT` seguido de `INSERT` sem proteção transacional/atômica.
4. **Cálculo de data/horário sem fuso horário real:** `get_adaptive_time()` calculava `datetime.now(timezone.utc).date() + timedelta(days=1)` e aplicava `.replace(tzinfo=timezone.utc)` sobre horários locais das janelas (`POST_WINDOWS`), ignorando o timezone IANA de cada canal e transições de horário de verão (DST).
5. **Ausência de isolamento transacional por canal:** Todos os canais eram processados em uma única transação (`session.commit()` ao final do loop). Uma falha em um canal revertia o agendamento de todos os outros.

---

## 2. Causa Raiz Encontrada

A causa raiz da duplicação de jobs era a combinação de:
- Controle exclusivamente em memória (`last_creation_check` em `factory_service.py`);
- Ausência de chave de idempotência determinística persistida em `video_jobs`;
- Ausência de restrição `UNIQUE` no banco de dados e de inserção atômica (`ON CONFLICT DO NOTHING`);
- Cálculo de agendamento em UTC fixo em vez da data local no fuso horário IANA de cada canal.

---

## 3. Arquivos Alterados

- `cloud_hub/models.py`
- `migrate_db.py`
- `agents/orchestrator/global_scheduler.py`
- `factory_service.py`
- `tests/test_scheduler_idempotency.py` (novo — 14 cenários obrigatórios)
- `SPRINT_STABILIZATION_01_SCHEDULER.md` (este relatório)

Nenhum arquivo das Tasks 1–6 do Watchdog, Job Handle Transfer, Termination Evidence Engine, Outbox, Windows Job Object, Upload Worker, publicação controlada ou Pipeline B foi alterado.

---

## 4. Descrição das Alterações

### `cloud_hub/models.py`
- Adicionados em `Channel`: `timezone: Optional[str]` (IANA, ex.: `America/New_York`, `Europe/Paris`) e `production_profile: Optional[str]` (ex.: `STANDARD_10MIN`, `PILOT_5MIN`, `DOCUMENTARY_20MIN`).
- Adicionados em `VideoJob`:
  - `scheduled_date_local: Optional[str]` (`YYYY-MM-DD` no timezone local do canal, indexado);
  - `slot_index: Optional[int]` (índice determinístico do slot diário);
  - `idempotency_key: Optional[str]` (`max_length=128`, `unique=True`, `index=True`, nullable para preservar jobs históricos legados).

### `agents/orchestrator/global_scheduler.py`
- **Chave determinística (`build_idempotency_key`):** SHA-256 (64 chars) sobre `channel_id`, `video_type`, `production_profile`, `scheduled_date_local`, `slot_index` e `topic_hash` (quando aplicável, como em replicações `_replicate_to_global`).
- **Inserção atômica (`_atomic_insert_video_job`):** utiliza `ON CONFLICT (idempotency_key) DO NOTHING` nativo por dialeto (`sqlalchemy.dialects.sqlite.insert` em SQLite e `sqlalchemy.dialects.postgresql.insert` em PostgreSQL), eliminando o antipadrão `SELECT` + `INSERT`.
- **Fuso horário e DST (`get_channel_timezone`, `get_adaptive_schedule`):** resolve timezone IANA via `zoneinfo.ZoneInfo` (com `tzdata` instalado no `.venv_homolog`), calcula a data local do canal sem fallback para outros canais e persiste `scheduled_at` em UTC.
- **Isolamento por canal e concorrência:** cada canal é agendado em transação isolada (`_schedule_channel`), com configuração automática de SQLite `PRAGMA journal_mode=WAL` e `PRAGMA busy_timeout=15000` (`configure_engine_for_scheduler`).
- **Jobs cancelados e retomada:** jobs com status `CANCELLED` mantêm sua `idempotency_key` na tabela, impedindo recriação automática; falhas parciais são retomadas criando apenas os slots faltantes.

### `factory_service.py`
- Passa a aplicar `configure_engine_for_scheduler(engine)` e `migrate(engine)` na inicialização.

---

## 5. Migration e Estratégia de Rollback

### Upgrade (Migration 009 — `migrate_db.py`)
Compatível com **PostgreSQL** e **SQLite** (homologação), 100% idempotente:
- `channels.timezone VARCHAR(64)`
- `channels.production_profile VARCHAR(50)`
- `video_jobs.scheduled_date_local VARCHAR(16)` + índice `ix_video_jobs_scheduled_date_local`
- `video_jobs.slot_index INTEGER`
- `video_jobs.idempotency_key VARCHAR(128)` + índice único `uq_video_jobs_idempotency_key`

Jobs históricos existentes permanecem preservados com `idempotency_key = NULL` (permitido em índices `UNIQUE` tanto em PostgreSQL quanto em SQLite).

### Execução em Homologação
Executada 2x consecutivas sobre `sqlite:///./homolog_data/factory_homolog.db` via `.venv_homolog\Scripts\python.exe` com sucesso e idempotência confirmada (`HOMOLOG_MIGRATION_OK`).

### Rollback (`migrate_db.downgrade`)
Remove de forma ordenada:
1. `DROP INDEX IF EXISTS uq_video_jobs_idempotency_key`
2. `DROP INDEX IF EXISTS ix_video_jobs_scheduled_date_local`
3. `ALTER TABLE video_jobs DROP COLUMN idempotency_key`
4. `ALTER TABLE video_jobs DROP COLUMN slot_index`
5. `ALTER TABLE video_jobs DROP COLUMN scheduled_date_local`
6. `ALTER TABLE channels DROP COLUMN production_profile`
7. `ALTER TABLE channels DROP COLUMN timezone`

Validado integralmente em `test_14_migration_integrity_upgrade_and_downgrade` sem perda de registros.

---

## 6. Evidências de Idempotência

- **1 execução (`test_01_run_daily_cycle_once`):** 12 jobs criados (3 LONG + 9 SHORT), todos com `idempotency_key` preenchida e `scheduled_date_local` coerente.
- **10 execuções no mesmo dia (`test_02_run_daily_cycle_ten_times_same_day`):** 1ª execução cria 12; execuções 2 a 10 criam 0 e pulam 12 cada. Total final: exatamente 12 jobs.
- **Reinicialização do Factory Service (`test_05_factory_service_restart_no_duplicates`):** nova instância de engine + `GlobalScheduler` no mesmo banco gera 0 duplicatas.
- **Interrupção no meio da criação (`test_04_interruption_during_job_creation_and_resume`):** queda após 5 jobs; retomada cria exatamente os 7 faltantes, totalizando 12.
- **Jobs cancelados (`test_11_cancelled_jobs_not_recreated`):** 2 jobs marcados `CANCELLED` não são recriados nas execuções seguintes.
- **Jobs legados (`test_12_existing_and_legacy_jobs_preserved`):** 2 jobs históricos com `idempotency_key=NULL` permanecem intactos junto aos 12 novos (total 14).

---

## 7. Testes de Concorrência

Executados em `test_03_two_concurrent_instances_threads_and_processes` contra banco SQLite real em disco (WAL + `busy_timeout=15000ms`), sem mocks de banco:
1. **2 threads simultâneas** sincronizadas por `threading.Barrier(2)` sobre 2 canais: soma exata de 24 jobs criados, 0 erros, 0 duplicatas.
2. **2 processos OS independentes** (`multiprocessing.get_context("spawn")`) sobre 2 canais no dia seguinte: ambos encerram com `exitcode=0`, soma exata de 24 novos jobs, total de 48 jobs no banco, 0 duplicatas.

---

## 8. Resultados da Suíte

Executado exclusivamente com `.venv_homolog\Scripts\python.exe` (Python 3.11.9 64-bit):

### 8.1 Suíte Scheduler + Migrations + Security/Baseline
Comando: `.\.venv_homolog\Scripts\python.exe -m pytest tests/test_scheduler_idempotency.py tests/test_migrations.py tests/test_security_and_baseline.py -v`
- **Resultado:** `34 passed, 2 skipped` em 13.38s (0 falhas).
- **14/14 testes obrigatórios do Scheduler:** TODOS `PASSED`:
  1. `test_01_run_daily_cycle_once` — PASSED
  2. `test_02_run_daily_cycle_ten_times_same_day` — PASSED
  3. `test_03_two_concurrent_instances_threads_and_processes` — PASSED
  4. `test_04_interruption_during_job_creation_and_resume` — PASSED
  5. `test_05_factory_service_restart_no_duplicates` — PASSED
  6. `test_06_scheduler_next_day_creates_new_cycle` — PASSED
  7. `test_07_two_channels_isolated` — PASSED
  8. `test_08_four_channels_multichannel` — PASSED
  9. `test_09_different_timezones_day_boundary_and_dst` — PASSED
  10. `test_10_database_failure_during_transaction_isolated` — PASSED
  11. `test_11_cancelled_jobs_not_recreated` — PASSED
  12. `test_12_existing_and_legacy_jobs_preserved` — PASSED
  13. `test_13_idempotency_after_recovery` — PASSED
  14. `test_14_migration_integrity_upgrade_and_downgrade` — PASSED
- **2 skipped em `test_migrations.py`:** testes exclusivos de PostgreSQL real que exigem `TEST_DATABASE_URL` + `ALLOW_DESTRUCTIVE_DB_TESTS=1` (não executados contra produção conforme regra de isolamento).

### 8.2 Suíte de Regressão Watchdog Tasks 1–6
Comando: `.\.venv_homolog\Scripts\python.exe -m pytest tests/unit/ tests/integration/ -q`
- **Resultado:** `282 passed, 7 failed` em 21.42s.
- **Análise transparente das 7 falhas pré-existentes de ambiente venv no Windows:**
  - 6 falhas em `tests/integration/test_termination_engine_windows.py` (`assert active_processes == 1` recebeu `2`): o executável `.venv_homolog\Scripts\python.exe` no Windows é um *launcher shim* que dispara o `python.exe` base como processo filho dentro do mesmo Windows Job Object (1 shim + 1 processo Python = 2 processos ativos).
  - 1 falha em `tests/integration/test_watchdog_daemon_windows.py::test_windows_daemon_spawn_fails_explicitly_when_parent_job_denies_breakaway` (comportamento de breakaway de Job Object aninhado no ambiente Windows atual).
  - Nenhuma dessas 7 falhas tem relação com o scheduler ou banco de dados; todos os 282 demais testes de Watchdog, IPC, Outbox, StateStore e Identity passaram integralmente.

---

## 9. Riscos Remanescentes

1. **Validação da Migration 009 em PostgreSQL real de staging:** a sintaxe PostgreSQL foi escrita e revisada em `migrate_db.py`, mas a execução em PostgreSQL real permanece pendente de um banco `TEST_DATABASE_URL` dedicado (fora de produção).
2. **Dependências adicionadas ao `.venv_homolog`:** `tzdata` (necessária para `zoneinfo.ZoneInfo` no Windows), `tenacity` e `openai` (exigidas no import chain de `agents/__init__.py`) foram instaladas no `.venv_homolog` e devem constar no `requirements.txt` / script de setup de homologação caso o ambiente seja recriado.
3. **Execução dos 7 testes Windows Job Object sob venv shim:** recomenda-se usar `sys._base_executable` ou executar esses testes específicos com o interpretador Python 3.11 base quando validar o Watchdog no Windows.

---

## 10. Complemento de Homologação — Auditoria Independente (`dark-channel-factory-source(7).zip`)

### 10.1 Bloqueio de Inicialização em Falha de Migration (`factory_service.py`)
- **Correção aplicada:** removido o fallback no bloco `except` de `run_service_loop()` que continuava com `SQLModel.metadata.create_all(engine)` após falha de `migrate(engine)`.
- **Comportamento atual:** em caso de falha na migration, `factory_service.py` sanitiza credenciais/segredos no traceback (`_sanitize_secrets`), registra o erro em log e encerra imediatamente com `sys.exit(1)`, sem instanciar `GlobalScheduler`, sem processar jobs e sem modificar ou apagar dados existentes.
- **Evidência de teste:** `tests/test_migrations.py::test_factory_service_blocks_startup_on_migration_009_failure` — **PASSED** (processo encerra com código != 0, `MODO SERVIÇO 24/7` ausente, senha redigida no log, 0 jobs novos criados e job histórico preservado).

### 10.2 Investigação das 7 Falhas da Regressão Watchdog (Tasks 1–6)
- **Interpretador utilizado:** Python `3.11.9` 64-bit (`WindowsPE`).
- **Diagnóstico reproduzível (Windows Job Object):**
  - `sys.executable`: `C:\Users\User\.gemini\antigravity\scratch\dark-channel-factory\.venv_homolog\Scripts\python.exe` (venv launcher shim)
  - `sys._base_executable`: `C:\Users\User\AppData\Local\Programs\Python\Python311\python.exe` (interpretador base)
  - Processo pai fora de Job Object (`IsProcessInJob = False`).
  - Sob `venv_shim` (`sys.executable`): `Popen.pid=17732` → processo filho real `pid=20044, ppid=17732` → `Job.TotalProcesses=2`, `Job.ActiveProcesses=2`.
  - Sob `base_python` (`sys._base_executable`): `Popen.pid=17796` → processo filho real `pid=17796, ppid=21988` → `Job.TotalProcesses=1`, `Job.ActiveProcesses=1`.
- **Reexecução dos 18 testes Windows (`test_termination_engine_windows.py` + `test_watchdog_daemon_windows.py`):**
  - Com `.venv_homolog\Scripts\python.exe` (launcher shim): `7 failed, 11 passed` em 12.49s (6 falhas por `ActiveProcesses=2 != 1` devido ao processo shim+filho no mesmo Job Object; 1 falha em `test_windows_daemon_spawn_fails_explicitly_when_parent_job_denies_breakaway` pelo mesmo comportamento de cadeia de processo do shim).
  - Com `C:\Users\User\AppData\Local\Programs\Python\Python311\python.exe` + `PYTHONPATH=.venv_homolog\Lib\site-packages`: **`18 passed, 0 failed` em 7.66s**.
- **Reexecução da suíte completa de regressão Watchdog (`tests/unit/ tests/integration/`):**
  - Com `C:\Users\User\AppData\Local\Programs\Python\Python311\python.exe` + `PYTHONPATH=.venv_homolog\Lib\site-packages`: **`289 passed, 0 failed` em 15.18s**.
- **Conclusão:** causa 100% ambiental (launcher shim de venv no Windows). Nenhum código das Tasks 1–6 foi alterado.

### 10.3 Validação PostgreSQL em Staging Isolado — PENDÊNCIA EXPLÍCITA
- **Status:** **PENDENTE** (ambiente PostgreSQL de staging indisponível nesta máquina).
- **Verificação realizada:**
  - `psql` / `postgres`: não instalados.
  - Serviço Windows `*postgres*`: nenhum encontrado.
  - `docker ps`: Docker Desktop daemon offline (`open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified`).
  - `TEST_DATABASE_URL`: não configurada.
- Conforme regra de homologação, **não foi utilizado banco de produção** e **PostgreSQL não foi simulado com SQLite**. Os 2 testes PostgreSQL em `tests/test_migrations.py` permanecem `SKIPPED` aguardando provisionamento de uma instância PostgreSQL de staging dedicada (`TEST_DATABASE_URL` + `ALLOW_DESTRUCTIVE_DB_TESTS=1`).

### 10.4 Validação do Cenário `ViralTheme` Ativo (`tests/test_scheduler_viral_theme.py`)
- **Regra de negócio documentada (política preservada sem alterações):**
  - **Sem `ViralTheme` ativo:** 3 longos + 9 Shorts = **12 jobs/canal/dia**.
  - **Com `ViralTheme` ativo:** 6 longos + 18 Shorts = **24 jobs/canal/dia**.
- **Resultados (`.\.venv_homolog\Scripts\python.exe -m pytest tests/test_scheduler_viral_theme.py -v`):** **`6 passed` em 7.66s**:
  1. `test_viral_theme_active_creates_24_jobs_6_long_18_short` — PASSED
  2. `test_viral_theme_ten_executions_no_duplicates` — PASSED
  3. `test_viral_theme_concurrent_processes_no_duplicates` — PASSED (2 processos OS via `spawn`, 24 jobs totais, 0 duplicatas)
  4. `test_viral_theme_partial_recovery` — PASSED (queda após 10 jobs, retomada cria exatamente os 14 faltantes)
  5. `test_viral_theme_channel_isolation` — PASSED (Tenant A com ViralTheme = 24 jobs; Tenant B sem ViralTheme = 12 jobs; sem vazamento)
  6. `test_viral_theme_idempotency_keys_persisted_and_deterministic` — PASSED (24 chaves SHA-256 determinísticas persistidas + 0 duplicatas após reinicialização)

---

## 11. Decisão Final

**APROVADO COM PENDÊNCIA EXPLÍCITA DE POSTGRESQL STAGING**

- Falha de migration bloqueia inicialização de `factory_service.py` (código de saída != 0, sem fallback, sem vazamento de segredos): **CONCLUÍDO**;
- Regressão Watchdog Tasks 1–6 esclarecida com evidências reproduzíveis (**289 passed, 0 failed** sob Python 3.11.9 64-bit base): **CONCLUÍDO**;
- Cenário `ViralTheme` ativo validado integralmente (**6/6 passed**): **CONCLUÍDO**;
- Idempotência original preservada (**14/14 passed** em `test_scheduler_idempotency.py`): **CONCLUÍDO**;
- Validação em PostgreSQL real de staging: **PENDENTE** de ambiente PostgreSQL dedicado (não simulado em SQLite, produção intocada).
