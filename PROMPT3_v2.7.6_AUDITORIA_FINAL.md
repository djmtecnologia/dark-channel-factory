# Relatório de Auditoria Final — Prompt 3 Hardening v2.7.6

**Data:** 2026-11-24  
**Escopo:** Último hardening do Prompt 3 (sem iniciar Prompt 4, sem publicar vídeos, preservando a arquitetura homologada).

---

## 1. Contenção no Shutdown Definitivo

### `desktop_worker/render_job_guard.py` (`UnconfirmedTerminationReconciler`)
- Adicionado estado operacional explícito (`_operational_failure`, `_last_shutdown_result`, `get_operational_state()`).
- `shutdown(timeout=5.0, max_attempts=None)` agora:
  - Sinaliza parada do loop periódico e aguarda a thread não-daemon com `join(timeout)`.
  - Caso `thread_alive=True` (ex.: chamada Win32 excedeu timeout), preserva a thread e os handles sem iniciar segunda reconciliação concorrente, marcando `operational_failure=True` e `containment_status="RECONCILER_THREAD_TIMEOUT"`.
  - Caso a thread tenha encerrado e ainda existam APIs adotadas, executa até `max_attempts` (padrão `3`, controlado, sem loop infinito) tentativas de `reconcile_once()`.
  - Nunca considera `clean=True` enquanto houver `remaining_pids` ou `thread_alive=True`.
  - Nunca fecha handles necessários à contenção antes da confirmação de término (`handles_preserved=True`).
  - Mantém `operational_failure=True` até que todas as pendências sejam reconciliadas.

### `desktop_node.py`
- Extraída a função `shutdown_worker_reconciler(reconciler=None, timeout=5.0)` e o estado explícito `WORKER_OPERATIONAL_STATE`.
- Removido o uso de `sys.exit(1)` no `finally:` como substituto para contenção do processo filho.

---

## 2. Teste de Integração Windows Real

- **Arquivo:** `tests/integration/test_reconciler_shutdown_windows.py`
- **Cenário validado com processo real (`CREATE_SUSPENDED`) e Win32 APIs reais:**
  1. Criação de processo filho real suspenso (`subprocess.Popen` com `CREATE_SUSPENDED` e `proc._handle.Detach()`).
  2. Simulação de falha de `TerminateProcess` e `WaitForSingleObject` retornando `WAIT_TIMEOUT`.
  3. Execução de `reconciler.shutdown(timeout=1.0, max_attempts=2)`.
  4. Verificação de processo vivo via `GetExitCodeProcess` (`STILL_ACTIVE == 259`).
  5. Verificação de preservação de handles (`close_calls == []`, `handles_preserved=True`).
  6. Verificação do estado operacional (`clean=False`, `operational_failure=True`, `containment_status="PROCESS_TREE_TERMINATION_INCONCLUSIVE"`).
  7. Execução da estratégia de recuperação (`reconcile_once()`) após restaurar `TerminateProcess` e `WaitForSingleObject` reais, comprovando encerramento real e `operational_failure=False`.
  8. Confirmação de ausência de double-close (`len(close_calls) == len(set(close_calls))`) e nenhuma chamada a `ResumeThread` (`resume_calls == []`).

---

## 3. Regressão e Contagem Reconciliada de Testes

Execução sequencial em Windows (`python -m pytest`):
- `tests/test_final_hardening_prompt3.py`
- `tests/integration/test_reconciler_shutdown_windows.py`
- `tests/integration/test_handle_lifetime_windows.py`
- `tests/integration/test_win_job_object_integration.py`

**Resultado:** `20 passed, 1 warning in 14.94s`.

---

## 4. ZIP Source-Only

- **Arquivo:** `dark-channel-factory-v2.7.6-source-only.zip` (`1,966,860 bytes`)
- **Incluídos:** `319` arquivos (somente código, testes, documentação e configurações).
- **Excluídos:** `143` entradas/diretórios (`venv_clonagem/`, `.venv/`, `venv/`, `__pycache__/`, `.pytest_cache/`, `.git/`, `assets_cache/`, `videos_finais/`, `bot_profile/`, `chrome_profiles/`, `output/`, `logs/`, `media/`, binários, bancos de dados, mídias, logs e credenciais).
- **Manifesto completo:** disponível em `zip_manifest.txt` nos artefatos da sessão.
