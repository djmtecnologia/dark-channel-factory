# Root Cause Report — Sprint P0.19.5 (Auditoria do Piloto v10)

**Data:** 2026-12-09  
**Escopo:** Auditoria de `video_BR_90s_pilot_v10.mp4`, artefatos em `output/videos_5min/homologation_p019_4_pilot/` e módulos do diretor audiovisual.

---

## 1. Abertura sobre empréstimo negado ilustrada por cartões de crédito, sem demonstrar a negativa
- **Evidência:** `scene_narration_mapping_v10.json` (`v10_s01`) usa a query `"bank loan denied credit card"` e selecionou `v10_s01_pexels_img_32641816.jpeg` (cartões de crédito sobre superfície).
- **Causa raiz:** `PILOT_V10_BEATS` usa query associada a substantivos (`credit card`) em vez da ação (`loan denial notification / credit score rejected`), e `validate_asset_for_scene()` recebe `asset_description=f"{query} {apath.name}"` em vez de inspecionar o conteúdo visual real do ativo.
- **Arquivo e função responsáveis:** `scripts/homologate_p0194_pilot.py` (`PILOT_V10_BEATS`, `main`), `agents/video_director/asset_validator_p0193.py` (`validate_asset_for_scene`), `agents/video_director/asset_matcher.py`.
- **Correção mínima:** Interpretar ação/entidade/objeto/ambiente/período da narração, rejeitar ativos sem evidência visual da ação (ex.: cartões de crédito para negativa de empréstimo) usando validação visual multimodal independente.
- **Teste de regressão:** Teste unitário garantindo que imagem/descrição de cartões de crédito seja rejeitada para narração de negativa de empréstimo.

## 2. Filtragem algorítmica de currículos ilustrada por uma entrevista de emprego
- **Evidência:** `scene_narration_mapping_v10.json` (`v10_s02`) usa a query `"job interview resume desk"` e selecionou `v10_s02_pexels_img_5668858.jpeg` (entrevista de emprego presencial).
- **Causa raiz:** Query baseada em palavras-chave genéricas de RH (`job interview`) e ausência de validação semântica entre ação narrada (filtragem automatizada sem humano) e conteúdo visual.
- **Arquivo e função responsáveis:** `scripts/homologate_p0194_pilot.py` (`PILOT_V10_BEATS`), `agents/video_director/asset_validator_p0193.py` (`validate_asset_for_scene`).
- **Correção mínima:** Exigir representação de triagem automatizada/interface de recrutamento/lista de candidatos e rejeitar explicitamente entrevistas presenciais para essa ação.
- **Teste de regressão:** Teste rejeitando entrevista de emprego para narração de filtragem algorítmica de currículos.

## 3. Technocracy Inc. ilustrada por equipamento fotográfico e desenhos técnicos genéricos
- **Evidência:** `scene_narration_mapping_v10.json` (`v10_s05`) usa `"1930s engineering blueprint map"` e selecionou `v10_s05_pexels_img_4174171.jpeg` (equipamento fotográfico sobre desenho técnico).
- **Causa raiz:** Falta de validação histórica/temática do conteúdo visual real; o nome/query `"blueprint"` retornou foto moderna de câmera sobre planta.
- **Arquivo e função responsáveis:** `scripts/homologate_p0194_pilot.py` (`main`), `agents/video_director/asset_validator_p0193.py` (`validate_asset_for_scene`).
- **Correção mínima:** Validar período histórico e contexto temático (ex.: arquivos da Grande Depressão / documentos / infraestrutura energética dos anos 1930) e rejeitar equipamentos fotográficos genéricos.
- **Teste de regressão:** Teste rejeitando equipamento fotográfico genérico para representar a Technocracy Inc.

## 4. Algoritmos de crédito ilustrados por telas genéricas de programação
- **Evidência:** `scene_narration_mapping_v10.json` (`v10_s08`) usa `"algorithm code monitor"` e selecionou `v10_s08_pexels_img_1102797.png` (código de programação genérico).
- **Causa raiz:** Associação direta de "algoritmo" com "código em monitor", sem representar classificação de pessoas ou decisão financeira.
- **Arquivo e função responsáveis:** `scripts/homologate_p0194_pilot.py`, `agents/video_director/asset_matcher.py`, `agents/video_director/asset_validator_p0193.py`.
- **Correção mínima:** Priorizar interfaces de score/classificação/análise de risco e rejeitar telas genéricas de código-fonte.
- **Teste de regressão:** Teste validando rejeição de código genérico para cenas de classificação algorítmica de pessoas.

## 5. Cenas predominantemente estáticas
- **Evidência:** `scripts/homologate_p0194_pilot.py` (linhas 97 e 178–193) força `prefer_video=False` na busca e aplica o mesmo `zoompan=z='min(zoom+0.0006,1.06)'` com `-loop 1` em todas as 10 imagens.
- **Causa raiz:** Pipeline de renderização do piloto desabilitou vídeos (`prefer_video=False`) e aplicou filtro único idêntico para todas as cenas.
- **Arquivo e função responsáveis:** `scripts/homologate_p0194_pilot.py` (`main`, loop de renderização).
- **Correção mínima:** Habilitar `prefer_video=True` quando houver vídeo documental adequado e variar movimentos de câmera (push-in, pull-out, pan horizontal, pan vertical) em imagens estáticas, controlando duração máxima estática.
- **Teste de regressão:** Teste detectando imagens estáticas excessivamente longas e verificando diversidade de movimentos/vídeos.

## 6. Narrativa excessivamente explicativa e superficial
- **Evidência:** `storytelling_brief_v10.json` e `scene_narration_mapping_v10.json` possuem apenas 10 frases curtas (~58,5s), sem desenvolver Grande Depressão, fundadores da Technocracy Inc., funcionamento dos créditos energéticos, ascensão/declínio e comparação analítica.
- **Causa raiz:** Roteiro do piloto v10 foi reduzido a 10 sentenças declarativas em `PILOT_V10_BEATS`, incluindo imprecisão factual/linguística (`"créditos energéticos expirados"`).
- **Arquivo e função responsáveis:** `scripts/homologate_p0194_pilot.py` (`PILOT_V10_BEATS`), `agents/video_director/storytelling_director.py`.
- **Correção mínima:** Estruturar roteiro completo (85–95s) cobrindo os 10 pontos históricos e analíticos com precisão factual (certificados de energia contabilizados por consumo/produção, sem confundir Technocracy Inc. com continuação direta dos algoritmos atuais).
- **Teste de regressão:** Teste de precisão histórica e progressão narrativa.

## 7. Comparação histórica com sistemas atuais sem aprofundamento suficiente
- **Evidência:** `v10_s07`–`v10_s09` apenas afirmam que a ideia sobreviveu e hoje empresas usam modelos opacos, sem contrastar planejamento estatal/técnico centralizado dos anos 1930 com modelos privados contemporâneos e ausência de contestação.
- **Causa raiz:** Falta de blocos dedicados à comparação analítica explícita no roteiro e no `storytelling_director.py`.
- **Arquivo e função responsáveis:** `agents/video_director/storytelling_director.py`, script de homologação.
- **Correção mínima:** Incluir seção explícita diferenciando a proposta da Technocracy Inc. (contabilidade energética pública/centralizada nos anos 1930) dos algoritmos privados atuais (score de crédito, triagem de currículos, opacidade e responsabilidade).
- **Teste de regressão:** Teste verificando presença de distinção histórica vs. comparação analítica.

## 8. Trilha musical sem homologação humana
- **Evidência:** `quality_gate_report_v10.json` registra `"music_human_validation_status": "NOT_HUMAN_VERIFIED"`, mas `"approved": true`.
- **Causa raiz:** `evaluate_p019_quality_gate()` aceita aprovação mesmo sem validação humana da trilha, e os parâmetros de qualidade musical são passados manualmente como `93.0`/`94.0`.
- **Arquivo e função responsáveis:** `agents/video_director/quality_gate_p019.py` (`evaluate_p019_quality_gate`).
- **Correção mínima:** Manter registro explícito `NOT_HUMAN_VERIFIED` quando não houver escuta humana real e não declarar aprovação auditiva automática.
- **Teste de regressão:** Teste verificando que `music_human_validation_status` permanece `NOT_HUMAN_VERIFIED` sem escuta humana.

## 9. Divergência entre os relatórios de áudio
- **Evidência:** `audio_mix_report_v10.json` informa `-1.5 dBTP` (medido no MP4 final), enquanto `sound_design_report` reportava `-0.4 dBTP` (medido antes do `loudnorm`).
- **Causa raiz:** `build_adaptive_sound_design` gera métricas sobre `raw_mixed`, antes da etapa final de `loudnorm=I=-16:TP=-1.5:LRA=7` aplicada em `homologate_p0194_pilot.py` e incorporada ao MP4.
- **Arquivo e função responsáveis:** `scripts/homologate_p0194_pilot.py` (linhas 157–170 e 230–233), `agents/video_editor/sound_design_engine.py`.
- **Correção mínima:** Medir True Peak e LUFS diretamente do áudio final incorporado ao MP4 e gravar o mesmo valor consistente tanto em `audio_mix_report_v11.json` quanto em `sound_design_report_v11.json`.
- **Teste de regressão:** Teste verificando consistência (`abs(tp_mix - tp_sd) <= 0.1`) e `final_mp4_true_peak <= -1.0`.

## 10. Piloto renderizado com 58,57 segundos, apesar de solicitado ~90 segundos
- **Evidência:** `quality_gate_report_v10.json` mostra `"duration_s": 58.57` e `"approved": true`.
- **Causa raiz:** Roteiro curto (10 frases curtas) sem controle de duração alvo (85–95s) no Quality Gate.
- **Arquivo e função responsáveis:** `scripts/homologate_p0194_pilot.py`, `agents/video_director/quality_gate_p019.py`.
- **Correção mínima:** Definir roteiro completo com duração natural entre 85s e 95s e adicionar validação obrigatória de `85.0 <= actual_video_duration <= 95.0` no Quality Gate para pilotos de 90s.
- **Teste de regressão:** Teste garantindo rejeição quando `duration_s` estiver fora de `[85.0, 95.0]`.
