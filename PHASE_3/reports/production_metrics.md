# Métricas de Produção — Fase 3

| Métrica | Valor Registrado |
|---|---|
| Tempo total de produção | `613.6s` (~10m 13.6s) |
| Tempo de geração do roteiro e Scene Intelligence | `0.0s` (pré-estruturado via storyboard + `SceneIntelligenceEngine`) |
| Tempo de geração da narração (TTS SAPI5, 15 cenas) | Registrado em `project_manifest.json` (`timings_s.tts_narration`) |
| Tempo de seleção visual e composição (`LocalVisualComposer`) | Registrado em `project_manifest.json` (`timings_s.visual_matching_and_composition`) |
| Tempo de geração de legendas (`.srt`) | Registrado em `project_manifest.json` (`timings_s.subtitles`) |
| Tempo de montagem e renderização FFmpeg (`1920x1080`, 30fps) | Registrado em `project_manifest.json` (`timings_s.render_and_assembly`) |
| Quantidade de cenas | `15` |
| Quantidade de assets/composições geradas | `15` (via `LocalVisualComposer`) |
| Duração final do vídeo | `299.7s` (4m 59.7s) |
| Tamanho do MP4 | `26.12 MB` (`27,386,013 bytes`) |
| Custo externo real | `$0.00` (100% local) |

## Gargalo Principal
A renderização FFmpeg (`assemble_video`) concentrou a maior parte do tempo total de produção (~10 minutos para 299.7s de vídeo 1080p em CPU).
