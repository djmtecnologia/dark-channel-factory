# Métricas de Produção — Fase 3.1

- **Motor TTS**: Piper TTS neural local (`pt_BR-faber-medium.onnx`, CPU ONNX) — `edge-tts` indisponível (HTTP 403), SAPI5 preservado como fallback.
- **Tempo total de execução (`run_phase3_1.py`)**: ~8m33s (16 cenas: síntese Piper + preparação de 16 clipes com `zoompan` variado + renderização H.264 final).
- **Renderização FFmpeg**: ~7m (concentra a maior parte do tempo devido ao filtro `zoompan` em 1080p30).
- **Custo Externo**: **US$ 0,00** (100% local e offline).
