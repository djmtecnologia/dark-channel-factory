# SPRINT_STABILIZATION_02_PROCESS_LAUNCH_HOMOLOGATION.md

**Projeto:** Dark Channel Factory v2.7.6  
**Sprint / Prompt:** Prompt 3 — Complemento Final (Process Launch `CREATE_SUSPENDED` e Garantia de Contenção)  
**Ambiente:** Windows 11 64-bit | Python 3.11.9 64-bit (`C:\Users\User\AppData\Local\Programs\Python\Python311\python.exe` + `.venv_homolog\Lib\site-packages`)  
**Banco de Homologação:** SQLite isolado (`WAL`, `busy_timeout=15000ms`, `foreign_keys=ON`)  
**Política de Publicação:** Controlada (aprovação humana obrigatória — nenhuma publicação real no YouTube)  
**Política de AUTO-SEED:** Mantida sem alteração; pendência preservada em auditoria.

---

## 1. Lacunas Corrigidas (Auditoria Independente)

1. **Eliminação da janela de corrida na criação de subprocessos (`desktop_node.py` + `desktop_worker/render_job_guard.py`):**
   - `run_monitored_subprocess()` deixou de usar `subprocess.Popen()` seguido de `assign_subprocess()`.
   - Passou a utilizar `RenderAttemptJobGuard.launch_process_suspended()`, que reutiliza diretamente `Win32Api` de `desktop_worker/watchdog/job_object.py` (sem segunda implementação de Job Object) para executar a sequência atômica:
     1. Rejeição estrita de `CREATE_BREAKAWAY_FROM_JOB` e validação prévia de `attempt_id` e `fencing_token`.
     2. Criação do processo com `CREATE_SUSPENDED` (`CreateProcessW`).
     3. Obtenção de `hProcess`, `hThread`, `PID` e `FILETIME` (`GetProcessTimes`).
     4. Associação ao Windows Job Object da tentativa (`AssignProcessToJobObject`).
     5. Confirmação via `IsProcessInJob`.
     6. Validação da identidade canônica (`PID`, `FILETIME`, `attempt_id`, `fencing_token`, `in_expected_job`).
     7. Execução de `ResumeThread` somente após todas as validações.
     8. Monitoramento contínuo até o encerramento, com drenagem de `stdout`/`stderr` e fechamento determinístico de handles.
   - Alteração mínima e retrocompatível em `desktop_worker/watchdog/job_object.py`: suporte opcional a `stdout_handle`/`stderr_handle`/`stdin_handle` em `Win32Api.create_process_suspended()` e `set_handle_inheritable()` para redirecionamento seguro de pipes sem alterar o comportamento padrão.

2. **Tratamento rigoroso de falha de associação (`AssignProcessToJobObject`):**
   - Em qualquer falha antes ou durante `ResumeThread`, o processo suspenso é encerrado (`TerminateProcess` + `WaitForSingleObject`), `hThread`/`hProcess`/pipes são fechados, `ResumeThread` nunca é chamado, a evidência técnica é registrada em `RenderAttemptJobGuard.launch_failures` e um erro controlado (`JobObjectAssociationError` -> `RenderCancelledError`) é retornado ao renderizador.

3. **Evidência diferenciada de terminação (`TerminationEvidenceStatus`):**
   - `RenderAttemptJobGuard.terminate()` agora diferencia explicitamente:
     - `TERMINATION_REQUESTED` (*Termination requested*)
     - `TERMINATION_ACCEPTED` (*Termination accepted* — retorno de `TerminateJobObject`)
     - `PROCESS_TREE_TERMINATED` (*Process tree terminated* — somente após confirmar `BasicAccountingInformation.ActiveProcesses == 0` **e** `QueryInformationJobObject(BasicProcessIdList)` sem truncamento retornando lista vazia)
     - `PROCESS_TREE_TERMINATION_INCONCLUSIVE` (*Process tree termination inconclusive*)
   - Nunca declara sucesso definitivo apenas pelo retorno booleano de `TerminateJobObject`; preserva toda a evidência em `last_termination_evidence` e `termination_evidences`.

4. **Auditoria e endurecimento de operações externas bloqueantes (`desktop_node.py`):**
   - Todas as chamadas `requests.get`/`requests.post` já possuíam timeouts explícitos (5s–60s).
   - `run_voice_gen()` e `generate_voice_audio()` (Edge-TTS) foram endurecidos com `asyncio.wait_for(..., timeout=120.0)` e loop de monitoramento com `t.join(timeout=0.2)` + `check_render_cancellation()`, impedindo bloqueio indefinido e threads abandonadas em caso de perda de ownership/lease.
   - A chamada `subprocess.run` do bridge XTTS em `generate_voice_master()` foi substituída por `run_monitored_subprocess(..., timeout=600.0, stage="narration")`, vinculando-a ao Job Object da tentativa e preservando cache e recuperação.

---

## 2. Evidências de Homologação (Testes Executados)

### 2.1 Novos Testes Obrigatórios de Corrida, Evidência e Renderizador Real (`tests/test_process_launch_suspended_containment.py`) + Integração Watchdog/Render (`tests/test_watchdog_render_integration.py`)
Comando:
```powershell
$env:PYTHONPATH=".venv_homolog\Lib\site-packages"; C:\Users\User\AppData\Local\Programs\Python\Python311\python.exe -m pytest tests/test_process_launch_suspended_containment.py tests/test_watchdog_render_integration.py -v
```
**Resultado:** **`15 passed, 0 failed, 0 skipped` em 9.56s**

| Cenário | Teste | Resultado |
|---|---|---|
| A. Processo suspenso (não executa antes de `ResumeThread`) | `test_A_suspended_process_does_not_execute_before_resume_thread` | PASSED |
| B. Descendente imediato no mesmo Job Object + `TerminateJobObject` + evidência | `test_B_immediate_descendant_contained_in_same_job_object_and_terminated` | PASSED |
| C. Perda de lease durante subprocesso real -> terminação de toda a árvore | `test_C_lease_loss_during_real_subprocess_terminates_entire_tree` | PASSED |
| D. Falha de `AssignProcessToJobObject` -> processo nunca executa | `test_D_assign_process_to_job_failure_prevents_execution_completely` | PASSED |
| E. Identidade incorreta recusada + processo externo permanece ativo | `test_E_wrong_identity_refused_and_external_process_stays_alive` | PASSED |
| F. Evidência diferenciada (`INCONCLUSIVE` quando `TerminateJobObject` falha) | `test_F_termination_evidence_differentiates_inconclusive_when_terminate_fails` | PASSED |
| G. `render_video()` real até FFmpeg ativo + artefato parcial + perda de fencing | `test_G_real_render_video_ffmpeg_active_partial_artifact_and_fencing_loss` | PASSED |
| H. Operação externa bloqueante (narração) propaga cancelamento/timeout | `test_H_blocking_voice_gen_respects_cancellation_and_timeout` | PASSED |
| Integração Watchdog + Renderizador (7 testes existentes) | `tests/test_watchdog_render_integration.py` (7/7) | PASSED |

### 2.2 Suíte Prompt 3, Complemento de Integração, Migrations e Prompts 1–2
Comando:
```powershell
.\.venv_homolog\Scripts\python.exe -m pytest tests/test_job_lifecycle_concurrency.py tests/test_job_lifecycle_integration_fixes.py tests/test_migrations.py tests/test_scheduler_idempotency.py tests/test_scheduler_viral_theme.py tests/test_security_and_baseline.py tests/test_admin_auth_security.py -q
```
**Resultado:** **`80 passed, 2 skipped (PostgreSQL staging), 0 failed` em 45.10s**

### 2.3 Regressão Completa Watchdog Tasks 1–6
Comando:
```powershell
$env:PYTHONPATH=".venv_homolog\Lib\site-packages"; C:\Users\User\AppData\Local\Programs\Python\Python311\python.exe -m pytest tests/unit/ tests/integration/ -q
```
**Resultado:** **`289 passed, 0 failed, 0 skipped` em 19.09s**

### 2.4 Consolidado Geral
- **Total executado com sucesso:** **`384 passed, 0 failed`**
- **Total ignorado (`skipped`):** **`2 skipped`** (exclusivamente testes de PostgreSQL staging em `tests/test_migrations.py`, por indisponibilidade de instância PostgreSQL dedicada neste ambiente).

---

## 3. Preservação Obrigatória e Limitações de Ambiente

- **Preservados integralmente (sem modificação):** Job Lifecycle (`cloud_hub/core/job_lifecycle.py`), Atomic Claim, State Machine, Fencing Token, Heartbeat API, Multi-tenant authentication, State Store, Outbox, política `AUTO-SEED`.
- **PostgreSQL staging:** não disponível localmente (sem serviço PostgreSQL ou Docker ativo). Nenhum teste PostgreSQL foi declarado aprovado; produção intocada.
- **Publicação no YouTube:** desabilitada; nenhuma publicação real executada.
- **Prompt 4:** não iniciado. Aguardando auditoria independente e autorização explícita.


---

## Prompt 3 — Correção de Pendências da Auditoria Independente (v2.7.6)

- **Hardening de terminação e restauração resiliente** em `desktop_worker/watchdog/job_object.py` (`Win32Api.create_process_suspended()`).
- **Testes C, C2, D e E** fortalecidos em `tests/integration/test_handle_lifetime_windows.py` (6/6 passed).
- **Regressão sequencial completa** executada sem falhas (294 passed, 2 skipped no conjunto das 7 suítes).
