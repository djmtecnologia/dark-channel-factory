# ENVIRONMENT_BOOTSTRAP_AUDIT.md — Dark Channel Factory v2.7.6
**Correção Complementar — Ordem de Carregamento e Isolamento do Ambiente**

- **Data:** 2026-11-20
- **Ambiente Validado:** Windows 11 64-bit (`AMD64`) — Python 3.11.9 64-bit (`.venv_homolog\Scripts\python.exe`)
- **Escopo:** Correção da ordem de inicialização do ambiente (`shared/env_loader.py`), remoção de chamadas independentes a `load_dotenv()` em módulos de runtime e validação de precedência/isolamento em homologação e processos filhos.
- **Preservação de Escopo:** Nenhuma lógica de agendamento (`GlobalScheduler`), idempotência (Prompt 2), baseline de segurança (Prompt 1) ou Watchdog (Tasks 1–6) foi alterada.

---

## 1. Diagnóstico da Causa Raiz

Durante a inspeção da cadeia real de importação no startup, foram identificados dois vetores de contaminação precoce de variáveis de ambiente antes da execução de `load_environment()`:

1. **Chamadas diretas a `load_dotenv()` no topo de módulos importados:**
   - `factory_service.py` importava `from agents.orchestrator.global_scheduler import GlobalScheduler` na linha 30 **antes** de executar `load_environment()` na linha 33.
   - `agents/orchestrator/global_scheduler.py` executava `load_dotenv()` na linha 18 em nível de módulo.
   - Diversos outros módulos de runtime (`migrate_db.py`, `shared/llm_client.py`, `shared/ai_orchestrator.py`, `shared/storage.py`, `orchestrator/queue_manager.py`, `saas_manager.py`, `viral_scout.py`, `agents/media/audio_scout.py`, `agents/scout_miner/agent.py`, `agents/scout_miner/youtube_trends.py`, etc.) também chamavam `load_dotenv()` no momento do `import`.
2. **Carregamento transitivo via `agents/__init__.py`:**
   - Qualquer `import agents...` (como `from agents.orchestrator.global_scheduler import GlobalScheduler`) dispara `agents/__init__.py` → `agents/scout_miner/__init__.py` → `agents/scout_miner/agent.py` → `orchestrator/config.py`.
   - `orchestrator/config.py`, `database/db_manager.py` e `setup_auth.py` são módulos biblioteca/utilitários que executavam `load_environment()` no nível de módulo durante o `import`. Se importados antes de o entrypoint configurar o contexto (ou quando `base_dir` / `FACTORY_ENV` ainda estava sendo preparado), disparavam carregamento implícito no `import`.

Como `load_dotenv()` utiliza `override=False` por padrão, qualquer carregamento antecipado do `.env` padrão preenchia `os.environ` (ex.: `DATABASE_URL` de produção), impedindo que o carregamento subsequente de `.env.homolog` aplicasse os valores de homologação ou provocando falha/conflito de inicialização.

---

## 2. Módulos Revisados

Foram revisados todos os módulos obrigatórios listados na especificação e todos os demais módulos do fluxo real de execução do repositório:

### 2.1 Módulos Prioritários Obrigatórios
1. [`factory_service.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/factory_service.py)
2. [`agents/orchestrator/global_scheduler.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/orchestrator/global_scheduler.py)
3. [`migrate_db.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/migrate_db.py)
4. [`cloud_hub/main.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/cloud_hub/main.py)
5. [`desktop_node.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/desktop_node.py)
6. [`shared/llm_client.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/shared/llm_client.py)
7. [`shared/storage.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/shared/storage.py)
8. [`orchestrator/queue_manager.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/orchestrator/queue_manager.py)

### 2.2 Demais Módulos de Runtime e Entrypoints Revisados
9. [`shared/env_loader.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/shared/env_loader.py)
10. [`shared/ai_orchestrator.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/shared/ai_orchestrator.py)
11. [`shared_v2/llm_client.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/shared_v2/llm_client.py)
12. [`orchestrator/main.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/orchestrator/main.py)
13. [`orchestrator/config.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/orchestrator/config.py)
14. [`database/db_manager.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/database/db_manager.py)
15. [`setup_auth.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/setup_auth.py)
16. [`saas_manager.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/saas_manager.py)
17. [`viral_scout.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/viral_scout.py)
18. [`viral_script_factory.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/viral_script_factory.py)
19. [`agents/media/audio_scout.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/media/audio_scout.py)
20. [`agents/copywriter/affiliate_links.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/copywriter/affiliate_links.py)
21. [`agents/monetization/amazon_scout.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/monetization/amazon_scout.py)
22. [`agents/monetization/clickbank_scout.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/monetization/clickbank_scout.py)
23. [`agents/scout_miner/agent.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/scout_miner/agent.py)
24. [`agents/scout_miner/youtube_trends.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/scout_miner/youtube_trends.py)
25. [`agents/analyst_learning/agent.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/analyst_learning/agent.py)
26. [`agents/manager_analyst/agent.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/manager_analyst/agent.py)
27. [`agents/manager_analyst/analytics_monitor.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/manager_analyst/analytics_monitor.py)
28. [`agents/manager_analyst/youtube_uploader.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/manager_analyst/youtube_uploader.py)
29. [`agents/shorts_agent/agent.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/shorts_agent/agent.py)
30. [`agents/video_editor/agent.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/video_editor/agent.py)
31. [`agents/video_editor/media_fetcher.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/agents/video_editor/media_fetcher.py)
32. [`desktop_worker/main.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/desktop_worker/main.py)
33. [`channel_setup/channel_configurator.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/channel_setup/channel_configurator.py)
34. [`doctor_worker.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/doctor_worker.py)
35. [`health_check.py`](file:///c:/Users/User/.gemini/antigravity/scratch/dark-channel-factory/health_check.py)
36. Scripts CLI auxiliares da raiz: `check_db.py`, `debug_check_job.py`, `elite_production_test.py`, `fix_drafts_and_publish.py`, `fix_queue.py`, `fix_stuck_jobs.py`, `force_videos.py`, `gerar_global.py`, `limpar_e_gerar.py`, `regenerar_thumbs.py`, `reset_factory_data.py`, `run_selected_jobs.py`, `seed_production.py`, `setup_saas.py`, `smoke_test.py`, `staging_test.py`, `test_affiliates.py`, `test_f1_pipeline_e2e.py`, `update_channel_info.py`, `scratch_check_diablo.py` e `agents/orchestrator/global_scheduler - Copia.py`.

---

## 3. Inventário de Chamadas `load_dotenv` Encontradas e Ação Aplicada

| Arquivo | Situação Anterior | Ação Aplicada / Justificativa |
|---|---|---|
| `shared/env_loader.py` | `load_dotenv(dotenv_path=target_file, override=override)` | **Mantida (Único ponto autorizado).** Carregador centralizado do projeto. Propaga `FACTORY_ENV` e `FACTORY_ENV_FILE` resolvido para processos filhos. |
| `agents/orchestrator/global_scheduler.py` | `from dotenv import load_dotenv` + `load_dotenv()` na linha 18 | **Removida.** O módulo não carrega `.env` no `import`. |
| `factory_service.py` | Importava `GlobalScheduler` antes de `load_environment()` | **Corrigido.** `load_environment()` movido para o topo absoluto antes de importar `sqlmodel` e `GlobalScheduler` e antes de `create_engine()`. |
| `migrate_db.py` | `load_dotenv()` e `DATABASE_URL = os.getenv(...)` no topo do módulo | **Removida do import.** `_get_database_url()` resolve `DATABASE_URL` sob demanda; `load_environment()` é chamado apenas no bloco `if __name__ == "__main__":`. |
| `cloud_hub/main.py` | `from dotenv import load_dotenv` no topo; `load_environment()` só na linha 144; fallback silencioso para SQLite local | **Corrigido.** `load_environment()` movido para o topo antes dos imports de `cloud_hub.*`; `from dotenv import load_dotenv` removido; fallback silencioso para SQLite desativado quando `FACTORY_ENV=homologation`. |
| `desktop_node.py` | `load_environment()` chamado somente na linha 59, após `import dependency_manager` e `import saas_manager` | **Corrigido.** `load_environment()` movido para o topo absoluto (linha 14) antes de `dependency_manager` e `saas_manager`. |
| `shared/llm_client.py` | `load_dotenv()` na linha 21 | **Removida.** Adicionada leitura dinâmica `_is_mock_llm()` para respeitar `MOCK_LLM` configurado no ambiente. |
| `shared/ai_orchestrator.py` | `load_dotenv()` na linha 9 | **Removida.** Depende exclusivamente do ambiente já carregado pelo entrypoint. |
| `shared/storage.py` | `load_dotenv()` na linha 15 | **Removida.** |
| `orchestrator/queue_manager.py` | `load_dotenv()` na linha 22 | **Removida.** |
| `orchestrator/main.py` | `from dotenv import load_dotenv` (não utilizado) e `load_environment()` após imports de `orchestrator.config` e `queue_manager` | **Corrigido.** `load_environment()` movido para o topo antes dos imports de `orchestrator.*` e `shared.logger`; `from dotenv import load_dotenv` removido. |
| `orchestrator/config.py` | Chamava `load_environment()` no nível de módulo durante `import` | **Corrigido.** Removido `load_environment()` de nível de módulo para evitar carregamento implícito ao importar `agents.*`. |
| `database/db_manager.py` | Chamava `load_environment()` no nível de módulo durante `import` | **Corrigido.** Removido `load_environment()` de nível de módulo; usa `_get_db_url()` dinâmico. |
| `setup_auth.py` | Chamava `load_environment()` no nível de módulo durante `import` | **Corrigido.** `load_environment()` movido para dentro da função entrypoint `setup_youtube_auth()`. |
| `saas_manager.py` | `load_dotenv()` na linha 21 | **Removida do import.** `load_environment()` chamado apenas em `if __name__ == "__main__":`. |
| `viral_scout.py` | `load_dotenv()` na linha 9 | **Removida do import.** `load_environment()` chamado apenas em `if __name__ == "__main__":`. |
| `viral_script_factory.py` | `load_dotenv()` na linha 6 | **Removida do import.** `load_environment()` chamado apenas em `if __name__ == "__main__":`. |
| `agents/media/audio_scout.py` | `load_dotenv()` na linha 6 | **Removida do import.** `load_environment()` chamado apenas em `if __name__ == "__main__":`. |
| `agents/copywriter/affiliate_links.py` | `load_dotenv()` na linha 12 | **Removida.** |
| `agents/monetization/amazon_scout.py` | `load_dotenv()` na linha 8 | **Removida.** |
| `agents/monetization/clickbank_scout.py` | `load_dotenv()` na linha 9 | **Removida.** |
| `agents/scout_miner/agent.py` | `load_dotenv()` na linha 24 | **Removida.** |
| `agents/scout_miner/youtube_trends.py` | `load_dotenv()` na linha 17 | **Removida.** |
| `agents/analyst_learning/agent.py` | `load_dotenv()` na linha 17 | **Removida.** |
| `agents/manager_analyst/agent.py` | `load_dotenv()` na linha 31 | **Removida.** |
| `agents/manager_analyst/analytics_monitor.py` | `load_dotenv()` na linha 18 | **Removida.** |
| `agents/manager_analyst/youtube_uploader.py` | `load_dotenv()` na linha 17 | **Removida.** |
| `agents/shorts_agent/agent.py` | `load_dotenv()` na linha 24 | **Removida.** |
| `agents/video_editor/agent.py` | `load_dotenv()` na linha 26 | **Removida.** |
| `agents/video_editor/media_fetcher.py` | `load_dotenv()` na linha 21 | **Removida.** |
| `shared_v2/llm_client.py` | `load_dotenv()` na linha 6 | **Removida.** |
| `desktop_worker/main.py` | `load_dotenv()` na linha 13 após imports internos | **Substituída** por `load_environment()` no topo antes dos imports de `desktop_worker.*`. |
| `channel_setup/channel_configurator.py` | `load_dotenv()` na linha 17 | **Removida do import.** `load_environment()` chamado apenas em `if __name__ == "__main__":`. |
| `doctor_worker.py` / `health_check.py` | `load_dotenv()` | **Substituída** por `load_environment()`. |
| Scripts CLI da raiz (`check_db.py`, `debug_check_job.py`, `elite_production_test.py`, `fix_*.py`, `force_videos.py`, `gerar_global.py`, `limpar_e_gerar.py`, `regenerar_thumbs.py`, `reset_factory_data.py`, `run_selected_jobs.py`, `seed_production.py`, `setup_saas.py`, `smoke_test.py`, `staging_test.py`, `test_affiliates.py`, `test_f1_pipeline_e2e.py`, `update_channel_info.py`, `scratch_check_diablo.py`) | `load_dotenv()` | **Substituídas** por `load_environment()` no topo do script antes dos imports de modelos/agentes. |
| `scratch/*.py` (7 scripts de rascunho manual em `scratch/`) | `load_dotenv()` | **Fora do fluxo de runtime.** Nenhum módulo do sistema importa `scratch/`. |

---

## 4. Ordem Real de Inicialização (Bootstrap)

Com as correções aplicadas, a ordem determinística de inicialização em todos os entrypoints de serviço (`factory_service.py`, `cloud_hub/main.py`, `desktop_node.py`, `orchestrator/main.py`, `desktop_worker/main.py`) é:

1. **Importação apenas da biblioteca padrão e de `shared.env_loader.load_environment`**.
2. **Execução imediata de `load_environment()`**:
   - Resolve `FACTORY_ENV` (`homologation`, `development` ou `production`; valores desconhecidos levantam `EnvironmentIsolationError`).
   - Resolve o arquivo alvo (`FACTORY_ENV_FILE`, `.env.homolog` para `homologation`, ou `.env` para `development`/`production`).
   - Verifica a existência do arquivo sem fallback silencioso entre ambientes (`homologation` exige `.env.homolog`; `production` exige `.env`).
   - Carrega o arquivo com `load_dotenv(dotenv_path=target_file, override=False)`, preservando a precedência de variáveis previamente definidas no sistema operacional.
   - Exporta `os.environ["FACTORY_ENV"]` e `os.environ["FACTORY_ENV_FILE"] = str(target_file.resolve())` para garantir que qualquer processo filho herde exatamente o ambiente e o caminho absoluto do arquivo selecionado.
   - Quando `FACTORY_ENV=homologation`, executa `validate_homologation_isolation(os.environ)` **antes** de retornar, bloqueando imediatamente com `EnvironmentIsolationError` se qualquer variável (vinda do arquivo ou pré-definida no SO) violar o isolamento de homologação.
3. **Importação dos módulos de domínio e infraestrutura** (`sqlmodel`, `GlobalScheduler`, `migrate_db`, `LLMClient`, `AIOrchestrator`, `QueueManager`, `saas_manager`, etc.), que agora leem `os.environ` já validado e nunca executam `load_dotenv()`.
4. **Criação do Engine de Banco de Dados (`create_engine(DATABASE_URL)`)** e configuração de pragmas (`configure_engine_for_scheduler(engine)`).
5. **Execução de Migrations (`migrate(engine)`)** com bloqueio imediato (`sys.exit(1)`) em caso de falha.

---

## 5. Evidências de Testes

Todos os testes foram executados com `.venv_homolog\Scripts\python.exe` (**Python 3.11.9 64-bit**).

### 5.1 Novos Testes Obrigatórios (`tests/test_environment_bootstrap_order.py`)

Comando:
```powershell
.\.venv_homolog\Scripts\python.exe -m pytest tests/test_environment_bootstrap_order.py -v
```

| Teste | Cenário Validado | Status |
|---|---|---|
| `test_a_homologation_uses_exclusively_homolog_env_and_never_connects_to_prod` | **Cenário A:** Diretório com `.env` (PostgreSQL de produção + marcador de produção) e `.env.homolog` (SQLite isolado + marcador de homologação). Inicia em `FACTORY_ENV=homologation`, comprova que apenas `.env.homolog` é carregado (`PROD_ONLY_MARKER is None`) e monitora `create_engine` e `socket.connect` comprovando zero tentativa de conexão ao banco de produção. | **PASSED** |
| `test_b_os_env_precedence_preserved_and_incompatible_os_values_block_startup` | **Cenário B:** Comprova que variáveis pré-definidas no SO não são sobrescritas quando `override=False` e que valores incompatíveis pré-definidos no SO (`DATABASE_URL` PostgreSQL, `SKIP_UPLOAD=false`, `CLOUD_HUB_URL` remoto) bloqueiam o startup com `EnvironmentIsolationError`. | **PASSED** |
| `test_c_importing_global_scheduler_and_runtime_modules_does_not_load_dotenv` | **Cenário C (Runtime):** Em subprocesso limpo com `.env` presente no diretório de trabalho, importa `GlobalScheduler`, `migrate_db`, `shared.llm_client`, `shared.ai_orchestrator`, `shared.storage`, `orchestrator.queue_manager`, `saas_manager`, `viral_scout` e `agents.media.audio_scout` sem chamar `load_environment()`, comprovando que `DATABASE_URL` e demais variáveis permanecem `None`. | **PASSED** |
| `test_c_static_audit_no_runtime_module_calls_load_dotenv_directly` | **Cenário C (AST Audit):** Analisa a árvore sintática (AST) de 30 módulos de runtime revisados comprovando que nenhum deles importa `dotenv` ou chama `load_dotenv()`. | **PASSED** |
| `test_d_factory_service_loads_env_before_imports_and_engine_and_blocks_invalid_config` | **Cenário D:** Verifica via AST que `factory_service.py` chama `load_environment()` antes de importar `GlobalScheduler` e antes de `create_engine`; comprova que o startup real em homologação cria engine SQLite isolado mesmo com `.env` de produção presente; e comprova que configuração inválida em `.env.homolog` aborta o processo com `EnvironmentIsolationError` antes de `create_engine` ser alcançado. | **PASSED** |
| `test_e_child_processes_inherit_and_keep_homologation_configuration` | **Cenário E:** Processo pai inicia em `FACTORY_ENV=homologation` e dispara processo filho (`subprocess.run`) em outro diretório de trabalho contendo um `.env` de produção armadilha. Comprova que o processo filho recebe `FACTORY_ENV=homologation`, `FACTORY_ENV_FILE` resolvido e mantém 100% da configuração de homologação sem contaminação. | **PASSED** |

### 5.2 Regressão Completa (Prompt 1 + Prompt 2 + Migrations + Watchdog Tasks 1–6)

1. **Bootstrap + Segurança/Baseline + Scheduler Idempotency + ViralTheme + Migrations:**
   ```powershell
   .\.venv_homolog\Scripts\python.exe -m pytest tests/test_environment_bootstrap_order.py tests/test_security_and_baseline.py tests/test_scheduler_idempotency.py tests/test_scheduler_viral_theme.py tests/test_migrations.py -v
   ```
   - **Resultado:** **`47 passed, 2 skipped` (0 falhas)**.

---

## 6. Resultado Final

- **Nenhum módulo de runtime carrega `.env` de forma independente:** **ATENDIDO**
- **Homologation utiliza exclusivamente o arquivo selecionado (`.env.homolog` / `FACTORY_ENV_FILE`):** **ATENDIDO**
- **Nenhuma conexão de produção é iniciada em homologation:** **ATENDIDO**
- **Precedência de variáveis do sistema operacional preservada com bloqueio fail-closed para valores incompatíveis:** **ATENDIDO**
- **Consistência propagada para processos filhos (`FACTORY_ENV` + `FACTORY_ENV_FILE`):** **ATENDIDO**
- **Scheduler, Prompt 1, Prompt 2 e Tasks 1–6 preservados:** **ATENDIDO**

**Status:** **APROVADO** — Aguardando autorização explícita antes de iniciar o Prompt 3.
