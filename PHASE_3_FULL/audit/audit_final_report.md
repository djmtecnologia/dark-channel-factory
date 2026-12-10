# Relatório Final de Auditoria — Dark Channel Factory (PHASE 3 FULL)

## Veredito Final: **B — APROVADO COM RESSALVAS**

- **Arquivo Auditado:** `PHASE_3_FULL/output/dcf_ia_trabalho_12min.mp4`
- **Validação Técnica:** Aprovada (`1920x1080`, `30 fps`, `h264 High`, `yuv420p`, `aac LC 22050 Hz`, `617.0s`, `0` erros de decodificação integral, delta A/V `0.046s`).
- **Áudio (Técnico):** `-16.0 LUFS`, `LRA 3.5 LU`. Avaliação perceptiva: `NOT_VERIFIED` (ambiente headless).
- **Inspeção Visual:** 60 frames extraídos (`contact_sheet_60_frames.jpg`) + inspeção individual de `frame_01.jpg`, `frame_30.jpg`, `frame_60.jpg`. Zero cartões procedurais, zero barras pretas, legendas amarelas 52 px legíveis.
- **Ressalvas:**
  1. Avaliação perceptiva do áudio Piper TTS permanece `NOT_VERIFIED` (requer audição humana).
  2. Duração de `10m17s` está no limite inferior da meta de 12 min (tolerância 10–15 min).
  3. `AudiovisualQualityGate` automático marcou `63/100` por `rendered_visual_overlap: NOT_VERIFIED`.
