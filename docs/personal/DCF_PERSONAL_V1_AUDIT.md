# Dark Channel Factory — Auditoria Personal v1

**Data:** 2026-11-28  
**Branch:** `main`  
**Commit base:** `3edbd88`  
**Escopo:** Auditoria do estado atual para viabilizar `DCF_MODE=personal` reutilizando a arquitetura existente sem reescrita e sem dependência obrigatória de Redis, PostgreSQL ou Cloud Hub.

---

## 1. Estado do Repositório e Testes Existentes

- Repositório em `c:\Users\User\.gemini\antigravity\scratch\dark-channel-factory` (branch `main`, commit `3edbd88`).
- Há modificações em andamento herdadas da estabilização do Prompt 3 (hardening de `job_object`, `render_job_guard`, `heartbeat_manager`, `env_loader`, `job_lifecycle`, além de remoção de artefatos locais de `bot_profile/` e `app_data/jobs.db`).
- Suíte de testes existente cobre:
  - AI Video Director (`tests/test_ai_video_director_engine.py`, `tests/test_narrative_analyzer_and_visual_director.py`, `tests/test_director_camera_engine.py`).
  - Segurança e isolamento (`tests/test_security_and_baseline.py`, `tests/test_environment_bootstrap_order.py`).
  - Hardening de worker/processos Windows (`tests/unit/test_job_object_handle_close_ownership.py`, `tests/test_watchdog_render_integration.py`, `tests/test_final_hardening_prompt3.py`).

---

## 2. Componentes Reutilizáveis Diretamente

| Componente | Arquivo Principal | Papel no Personal Mode |
| :--- | :--- | :--- |
| **AI Video Director** | `agents/video_director/director_engine.py` | Reutilizar `AIVideoDirector.create_master_plan()` com `NarrativeAnalyzer`, `VisualDirector`, `ScenePlanner` e validações canônicas intactas. |
| **Pipeline Adapter** | `agents/video_director/pipeline_adapter.py` | Reutilizar `MasterPlanAdapter` para converter `MasterAVPlan` para o contrato do Pipeline B sem perda de dados. |
| **Copywriter** | `agents/copywriter/agent.py` | Reutilizar `generate_matrix_script()` (Ollama/LLM local) para gerar roteiro e cenas iniciais. |
| **TTS** | `agents/video_editor/tts_engine.py` | Reutilizar `generate_full_narration()` e `get_voice_for_language()` (prioridade `edge-tts` gratuito). |
| **Media Fetcher** | `agents/video_editor/media_fetcher.py` | Reutilizar `fetch_all_broll()` (cache local, Pexels, Pixabay, Wikimedia, etc.). |
| **Subtitle Generator** | `agents/video_editor/subtitle_generator.py` | Reutilizar `generate_hormozi_subtitles()` e `get_audio_duration()`. |
| **Video Assembler / Render** | `agents/video_editor/video_assembler.py`, `desktop_node.py`, `desktop_worker/renderer/video_engine.py` | Reutilizar `assemble_video()` e `desktop_node.py::render_video()` para gerar o MP4 final via FFmpeg. |
| **Env Loader** | `shared/env_loader.py` | Reutilizar `load_environment()` mantendo isolamento de ambiente. |

---

## 3. Componentes com Dependências Externas (Redis / PostgreSQL / Cloud Hub / SaaS)

1. **`orchestrator/main.py` e `orchestrator/queue_manager.py`**:
   - Dependem de `Redis` (RQ) para enfileirar `QUEUE_SCOUT`, `QUEUE_VIDEO`, `QUEUE_UPLOAD`, `QUEUE_ANALYTICS` e de `APScheduler`.
2. **`agents/video_editor/agent.py` (`run_video_editor_agent`)**:
   - Linha 72-76 usa `redis.from_url(redis_url).lock(...)` diretamente para lock de B-roll, e no final enfileira para `QUEUE_UPLOAD` via `get_queue_manager()`.
3. **`agents/copywriter/agent.py`**:
   - Ao final do fluxo de produção padrão, enfileira para `QUEUE_DESIGNER` / `QUEUE_VIDEO` via `get_queue_manager()`.
4. **`desktop_worker/main.py`**:
   - Faz polling HTTP em `CLOUD_HUB_URL` (`/worker/next-job`, `/worker/heartbeat`, `/worker/report-status`).
5. **`desktop_node.py` (`_ensure_runtime_initialized`)**:
   - Chama `saas_manager.check_access()` e `_dm.check_and_download_dependencies()`, acoplado ao fluxo SaaS quando executado como daemon.
6. **`agents/orchestrator/global_scheduler.py`**:
   - Usa `SQLModel` / `cloud_hub.models` com foco em agendamento multi-canal e janelas de postagem.

---

## 4. Funcionalidades Quebradas ou Incompletas para Uso Pessoal Local

- **Ausência de entrypoint local único (`DCF_MODE=personal`)**: não há um orquestrador local sequencial que execute Copywriter -> AI Video Director -> TTS -> Media -> Subtitles -> Render -> `AWAITING_APPROVAL` sem Redis/Cloud Hub.
- **Lock de B-roll acoplado ao Redis** em `agents/video_editor/agent.py`: impede rodar o editor localmente sem Redis ativo.
- **Persistência local de projetos pessoais**: `app_data/jobs.db` foi removido no git status atual e o schema do Cloud Hub é voltado a multi-tenant/SaaS. Falta um store local simples e atômico para projetos pessoais, custos e retomada por etapa.
- **Controle de custos por projeto**: não há registro unificado de provedor, modelo, chamadas, tokens e limite de gasto por vídeo.

---

## 5. Caminho Mínimo para Gerar um MP4 no Personal Mode

1. Criar projeto local (`project_id`, `job_id`, tema, idioma, duração, estilo, público-alvo) persistido em SQLite local.
2. Gerar roteiro via Copywriter (`generate_matrix_script` / LLM configurado) e salvar `script_path`.
3. Gerar `MasterAVPlan` via `AIVideoDirector.create_master_plan()` e adaptar via `MasterPlanAdapter`, salvando `master_plan_path`.
4. Gerar narração via `generate_full_narration()` (`edge-tts`) e validar duração real do áudio (`get_audio_duration()`).
5. Obter mídia por cena via `fetch_all_broll()` sem lock Redis (usando lock local de arquivo/processo no Personal Mode).
6. Gerar legendas via `generate_hormozi_subtitles()` e validar arquivo/codificação/duração.
7. Renderizar MP4 via `assemble_video()` / `desktop_node.py::render_video()` (1920x1080, 30 FPS, H.264, AAC) e validar arquivo final.
8. Transicionar projeto para `AWAITING_APPROVAL` (sem qualquer chamada de upload/publicação).

---

## 6. Riscos Técnicos

- **Execução duplicada / corrupção de estado**: mitigado com lock exclusivo por `project_id` / `job_id` no store local e gravações atômicas.
- **Chamadas pagas acidentais**: mitigado com gate explícito de custo/orçamento e registro por provedor antes de cada operação.
- **Perda de progresso em falhas**: mitigado salvando cada etapa concluída (`script_path`, `master_plan_path`, `audio_path`, `assets_path`, `subtitles_path`, `final_video_path`) para retomada segura.
- **Regressão no modo original**: mitigado isolando `DCF_MODE=personal` em pacote próprio (`personal_mode/`) sem alterar contratos canônicos nem remover módulos existentes.

---

## 7. Plano de Implementação (Sprints)

- **Sprint P1 (atual):** Configuração `DCF_MODE=personal`, persistência local SQLite (`personal_mode/store.py`), controle de custos (`personal_mode/cost_tracker.py`), CLI local (`personal_mode/cli.py`), testes unitários da Sprint P1.
- **Sprint P2:** Orquestrador local end-to-end conectando Copywriter, AI Video Director, Pipeline Adapter, TTS, Media Fetcher (sem Redis), Subtitle Generator e Renderização.
- **Sprint P3:** Retomada de falhas, histórico, logs resumidos, revisão e aprovação humana (`AWAITING_APPROVAL` -> `APPROVED`/`REJECTED`).
- **Sprint P4:** Homologação real com produção de vídeos MP4 completos, medição de tempo/qualidade/custos e empacotamento final.
