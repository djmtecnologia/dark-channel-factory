# Relatório Técnico — Fase 3 (Dark Channel Factory)

## 1. Resumo Executivo
O vídeo experimental piloto foi produzido integralmente utilizando a arquitetura homologada P1.1 do Dark Channel Factory (`Personal Mode`, `SceneIntelligenceEngine`, `select_best_asset_for_scene`, `LocalVisualComposer`, `generate_hormozi_subtitles`, `assemble_video`, `probe_video_ffprobe` e `AudiovisualQualityGate`), sem modificação dos componentes homologados e com custo externo zero (`$0.00`).

## 2. Especificações Técnicas Validadas (`ffprobe`)
| Parâmetro | Valor Observado | Requisito Fase 3 | Status |
|---|---|---|---|
| Arquivo | `PHASE_3/output/dark_channel_factory_pilot.mp4` | MP4 reproduzível | OK |
| Duração | `299.7s` (4m 59.7s) | 3 a 5 minutos (180s–300s) | OK |
| Resolução | `1920x1080` (16:9) | 1920x1080 | OK |
| FPS | `30/1` (30 fps) | 30 fps | OK |
| Codec Vídeo | `h264` (High) | H.264 | OK |
| Pixel Format | `yuv420p` | `yuv420p` | OK |
| Codec Áudio | `aac` (LC, 22050 Hz, mono) | AAC | OK |
| Tamanho | `26.12 MB` (`27,386,013 bytes`) | — | OK |

## 3. Comportamento dos Componentes
- **Scene Intelligence:** Construiu 15 contratos `SceneContract` com identidade visual consistente.
- **TTS Engine:** `edge-tts` (`pt-BR-ValerioNeural`) retornou HTTP 403 no ambiente atual; o fallback automático para Windows SAPI5 (`sapi5_pt_br`) sintetizou todas as 15 cenas sem falhas.
- **Asset Matcher & LocalVisualComposer:** Como `test_assets/` contém apenas 7 imagens genéricas de teste, o `LocalVisualComposer` gerou composições visuais locais em `PHASE_3/project/composed_assets/` para todas as cenas.
- **Subtitle Generator:** Gerou `subtitles.srt` sincronizado com as durações reais de áudio de cada cena.
- **Quality Gate:** Aprovado com score `89.4/100` (mínimo exigido: `80.0`), `0` bloqueios, e 1 aviso esperado (`rendered_visual_overlap: NOT_VERIFIED` — somente geometria do `SceneContract` verificada automaticamente).
