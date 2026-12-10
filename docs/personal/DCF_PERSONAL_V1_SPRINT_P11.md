# Dark Channel Factory — Personal v1 — Sprint P1.1

## 1. Contexto e Objetivo

A Sprint P1.1 realizou o hardening do **Personal Mode** antes da integração do pipeline audiovisual (Sprint P2), corrigindo exclusivamente os quatro pontos identificados na auditoria independente da Sprint P1:

1. Recuperação segura de locks abandonados.
2. Controle de orçamento com reservas atômicas e bloqueio de custo desconhecido.
3. Centralização de defaults ambientais na CLI.
4. Máquina de estados explícita com histórico e controle de concorrência.

## 2. Problemas Encontrados, Causa Raiz e Soluções

### 2.1 Recuperação de Locks Abandonados (`personal_mode/store.py`)
- **Problema / Causa Raiz**: `acquire_lock()` registrava apenas `owner_token`, `pid` e `acquired_at`, sem validar se o processo continuava ativo ou se o PID havia sido reutilizado.
- **Solução**:
  - Schema `project_locks` estendido com `owner_pid`, `process_creation_time`, `hostname`, `heartbeat_at` e `lock_status` (com migração automática via `ALTER TABLE` para bancos existentes).
  - Verificação nativa de processo em Windows (`OpenProcess`, `GetExitCodeProcess`, `GetProcessTimes`) e POSIX (`os.kill(pid, 0)` + `/proc/<pid>/stat`), distinguindo `ALIVE`, `DEAD`, `REUSED`, `INACCESSIBLE` (`PermissionError` nunca tratado como morto) e `UNKNOWN`.
  - Verificação de `hostname` para impedir liberação automática de locks de outro host.
  - Tomada de posse atômica (`BEGIN IMMEDIATE`) apenas quando comprovadamente abandonado (`DEAD` ou `REUSED`).
  - Mecanismo administrativo explícito `force_release_lock()` e `heartbeat_lock()`.

### 2.2 Cost Tracker e Reserva de Orçamento (`personal_mode/cost_tracker.py`)
- **Problema / Causa Raiz**: Retorno antecipado quando `estimated_cost_usd` era `None` e janela de corrida entre `check_before_paid_operation()` e `record_usage()`.
- **Solução**:
  - Tabela `budget_reservations` com estados `RESERVED`, `COMMITTED`, `RELEASED`, `FAILED`.
  - `reserve_budget()` atômico (`BEGIN IMMEDIATE`) considerando `actual_cost + SUM(RESERVED) + estimated_cost_usd <= max_cost_usd`.
  - Bloqueio por padrão de `estimated_cost_usd=None` (`UnknownCostEstimateError`), permitindo apenas com `allow_unknown_cost=True` explícito e registro no histórico.
  - `commit_reservation()`, `release_reservation()` e `recover_abandoned_reservations()`, impedindo dupla contabilização (`DuplicateReservationError`).

### 2.3 Defaults da CLI (`personal_mode/config.py`, `personal_mode/cli.py`)
- **Problema / Causa Raiz**: `build_parser()` definia valores hardcoded (`default=0.50`, `default="pt-BR"`, etc.), ignorando `DCF_PERSONAL_MAX_COST_USD` e demais variáveis ambientais.
- **Solução**:
  - `PersonalModeConfig.from_env()` centraliza e valida `DCF_PERSONAL_DIR`, `DCF_PERSONAL_PROJECTS_DIR`, `DCF_PERSONAL_MAX_COST_USD`, `DCF_PERSONAL_LANGUAGE`, `DCF_PERSONAL_DURATION_S`, `DCF_PERSONAL_RESOLUTION`, `DCF_PERSONAL_FPS`, `DCF_PERSONAL_CODEC` e `DCF_PERSONAL_ALLOW_PAID`.
  - `cli.py` usa `default=None` nos argumentos e aplica prioridade: CLI explícito > variável de ambiente > default de `PersonalModeConfig`.
  - Adicionado subcomando `config` com `to_safe_dict()` (sem segredos/credenciais).

### 2.4 State Machine (`personal_mode/store.py`)
- **Problema / Causa Raiz**: `update_stage()` aceitava qualquer transição de estado sem validação.
- **Solução**:
  - Definição centralizada de `VALID_TRANSITIONS` e `FINAL_STATES` (`APPROVED`, `REJECTED`, `FAILED`, `CANCELLED`).
  - `update_stage()` valida transição (`InvalidStateTransitionError`), suporta controle otimista via `expected_status` (`ConcurrentStateUpdateError`) e registra histórico completo em `project_state_history` (`get_state_history()`).

## 3. Arquivos Modificados e Criados

- `personal_mode/store.py`
- `personal_mode/cost_tracker.py`
- `personal_mode/config.py`
- `personal_mode/cli.py`
- `tests/unit/test_personal_mode_p1.py`
- `tests/unit/test_personal_mode_p11.py`
- `docs/personal/DCF_PERSONAL_V1_SPRINT_P11.md`

## 4. Testes Executados e Resultados

Comando executado:
```bash
python -m pytest tests/unit/test_personal_mode_p1.py tests/unit/test_personal_mode_p11.py -v
```
- **Resultado**: `20 passed in 4.04s` (exit code `0`).
- **Cobertura**: 6 testes de regressão P1 + 14 testes de hardening P1.1 (locks em processos reais, PID reutilizado, `PermissionError`, hostname diferente, concorrência, reservas de orçamento, custo desconhecido, defaults CLI/env e state machine).

## 5. Riscos Remanescentes e Compatibilidade

- **Compatibilidade**: Modo original (`standard`), AI Video Director, Master AV Plan, Copywriter, TTS, Media Fetcher, Subtitle Generator, Video Assembler, FFmpeg, Desktop Worker, Job Lifecycle, Fencing Token, Heartbeat, Watchdogs, State Store, Outbox e Cloud Hub permaneceram intactos.
- **Risco remanescente**: Em sistemas POSIX sem `/proc/<pid>/stat` (ex.: macOS), a detecção de reutilização de PID depende de `os.kill(pid, 0)` (suficiente para `DEAD`/`INACCESSIBLE`, mas sem `process_creation_time`).
