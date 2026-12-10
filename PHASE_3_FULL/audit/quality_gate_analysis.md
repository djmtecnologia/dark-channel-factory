# Análise do Quality Gate — PHASE 3 FULL

- **Score Automático:** `63.0 / 100` (`approved: false`)
- **Motivo:** `rendered_visual_overlap: NOT_VERIFIED (somente geometria do SceneContract foi verificada)`

## Respostas às Questões da Auditoria
1. **O Quality Gate está corretamente configurado?** Sim, ele exige verificação de sobreposição visual renderizada quando `require_cinematic_coverage=True`.
2. **A reprovação representa um problema real ou limitação de verificação?** Limitação de verificação automática (o gate não faz OCR/visão computacional nos frames renderizados).
3. **Critérios avaliados automaticamente:** Resolução, FPS, codec H.264, `yuv420p`, áudio AAC, duração, cobertura de mídia (100%) e geometria dos `SceneContract`.
4. **Critérios sem evidência automática:** Sobreposição visual real pós-render (`rendered_visual_overlap`), naturalidade perceptiva do áudio.
5. **O sistema verifica sobreposição real?** Não automaticamente; a inspeção visual dos 60 frames confirmou que não há sobreposição prejudicial.
6. **A nota 63 representa a qualidade real?** Não; é uma penalização conservadora por `NOT_VERIFIED`.
