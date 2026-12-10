# Relatório Técnico — Fase 3.1

## 1. Validação do MP4 (`PHASE_3_1/output/dark_channel_factory_pilot_v2.mp4`)
- **Status**: `valid: true`
- **Resolução**: `1920x1080` (16:9)
- **FPS**: `30/1`
- **Codec de Vídeo**: `h264` (`yuv420p`)
- **Codec de Áudio**: `aac` (`has_audio: true`)
- **Tamanho**: `29.390.206` bytes (~28,0 MB)
- **Duração**: `160,57s` (2m40s — nota: a narração das 16 cenas em Piper foi mais rápida que os 240s–300s previstos; o vídeo é tecnicamente íntegro e completo).

## 2. Regressão
- Suíte P1/P1.1/P1.2 executada após as alterações finais.
- Arquitetura homologada (Personal Mode, State Machine, Fencing Token, Outbox, Watchdog, Quality Gate, Subtitle Generator, Video Assembler e fallback SAPI5) integralmente preservada.
