# Auditoria do Motor Visual Existente — Fase 3.1

## 1. Fluxo Atual Identificado
1. **Identidade Visual**: `SceneIntelligenceEngine.build_scenes_for_topic` (`agents/video_director/scene_intelligence.py`) define `VisualIdentity` (paleta, tipografia, `camera_motions`, `transitions`, `recurring_elements`) e gera `SceneContract`s.
2. **Seleção de Assets**: `select_best_asset_for_scene` (`agents/video_director/asset_matcher.py`) avalia candidatos locais via `SemanticAssetMatcher.evaluate_asset` (0–60 pts semânticos + 0–40 pts técnicos; `min_score = 70.0`).
3. **Acionamento do `LocalVisualComposer`**: Sempre que nenhum asset candidato atinge `min_score = 70.0`, `LocalVisualComposer.compose_scene_image` gera uma imagem `1920x1080` em PNG.
4. **Causa Raiz da Repetição nas 15 Cenas da Fase 3**:
   - Em `PHASE_3/run_phase3.py` (linha 54), os `SceneContract`s foram criados com `required_visual_elements=[]`.
   - Em `LocalVisualComposer.compose_scene_image` (`asset_matcher.py`, linhas 172–182), a seleção do desenho central depende exclusivamente de palavras-chave em `scene.required_visual_elements`. Com a lista vazia, todas as 15 cenas caíram no ramo `else: self._draw_executive_closing(...)` (padrão geométrico concêntrico).
5. **Informações Semânticas no `SceneContract`**: `scene_id`, `narration_text`, `visual_description`, `visual_prompt`, `visual_category`, `required_visual_elements`, `forbidden_visual_elements`, `transition`, `camera_motion`, `visual_style` e regiões de layout (`safe_area`, `subtitle_region`, `primary_visual_region`, `text_region`).
6. **Adequação Narrativa**: `SemanticAssetMatcher` bloqueia termos de `forbidden_visual_elements` e pontua `required_visual_elements` + `visual_category` contra o nome do arquivo e tags.
7. **Formatos Suportados pelo `VideoAssembler`**: Imagens (`.jpg`, `.jpeg`, `.png`, `.webp`) com `-loop 1 -framerate 30` e vídeos (`.mp4`, etc.), normalizados para `1920x1080`, `30fps`, `libx264`, `yuv420p`, áudio `AAC`. Atualmente `_prepare_broll_clip` aplica apenas um `zoompan` fixo centralizado e concatenação seca, sem variar movimento por cena ou aplicar transições entre clipes.

## 2. Conclusão
Não é necessário reconstruir o pipeline. As melhorias devem ser localizadas em:
- `SceneIntelligenceEngine` / `SceneContract`: suporte a `visual_style_category` / `template_name` e inferência semântica a partir de `narration_text` + `visual_description` + `visual_category`.
- `LocalVisualComposer`: implementação de 8 templates distintos com composição, hierarquia, elementos gráficos e variação anti-repetição consecutiva.
- `VideoAssembler`: suporte a movimentos de câmera variados por cena (`slow_zoom_in`, `slow_zoom_out`, `pan_left`, `pan_right`, `pan_up`, `static_subtle`) e transições suaves (`xfade` / `fade`) sem comprometer a estabilidade.
