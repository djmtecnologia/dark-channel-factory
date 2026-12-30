# PVC Hardening & Visual Intelligence V2 — auditoria 30/12/2026

## Auditoria (main b4b1633, PR #100)
- `cloud_hub/professional_video_critic.py`: ja implementava (PRs #88/#89)
  ffprobe planned/rendered video/audio + drift + skew, dHash/similaridade
  visual alem de SHA, pattern interrupts com timestamp/tipo/evidencia
  (corte grafico->grafico semelhante nao conta), hook texto vs visual,
  FORMAT_LIMITS por formato (documentary/tutorial/proof/short, sem teto
  universal 40%), gates technical/visual/editorial, GO/CONDITIONAL GO/
  NO-GO com code/severity/gate/timestamp/evidence/criterion/correction,
  thumbnail de outro tema invalidada (LOST LEADS = LOST SALES), QR vazio,
  sync e black frames. Nenhum threshold foi baixado neste PR.
- `cloud_hub/opportunity_production.py`: PVC pre-render (missing_scene)
  e pos-render com video_path (ffprobe), qr/sync/black/vetagem; NO-GO
  bloqueia prova e longo. Contrato preservado.
- `cloud_hub/content_architect.py`: pilares/formatos alimentam o roteiro;
  PVC recebe proof/documentary. Tutorial so via editorial_format explicito.
- `desktop_node.py`: render/QC/sync/black frames; sem contrato PVC novo.
- Testes existentes: test_professional_video_critic_20261229 (5/5),
  test_pvc_hardening_v2_20261229 (8/8) — cobrem a lista obrigatoria da
  spec (duracao drift/ausente/validada+probe, graficos excesso vs
  tutorial, layouts similares hashes diferentes, interrupts reais vs
  falsos, thumbnail, hook, demo tardia, QR vazio, sync, black frames).

## Gaps reais corrigidos neste PR
- Hook: teto de palavras/ritmo em 5s por formato (HOOK_TOO_LONG) +
  evidencia visual do primeiro plano em checks.
- Visual: graficos nos primeiros 30s (FIRST30_GRAPHIC_EXCESS),
  diversidade de enquadramento quando medido, legenda ilegivel/fora da
  safe area por evidencia explicita, coerencia narracao-imagem por
  relevance_score, asset repetido >2 (demo isenta).
- Editorial: plano longo sem corte por formato (SHOT_TOO_LONG),
  promessa de renda garantida (UNPROVEN_PROMISE, critico), capitulos
  repetidos, retention_potential como indicador (nunca compensa issue).
- Pattern interrupts: declarados em lista sao registrados mas nao
  contam sem deteccao; tipo motion_change rotulado corretamente.
- Limites novos configuraveis por formato via FORMAT_LIMITS/limits.

## Testes
- Novos: tests/unit/test_pvc_visual_intelligence_gaps.py 4/4.
- Existentes PVC: 8/8 + 5/5 (execucao direta, checkout parcial sem
  pytest/sqlalchemy). Suite completa: rodar no PC antes do merge.
- Fixture boa continua GO; nenhum gate desabilitado.

## Riscos pendentes
- framing/relevance/subtitle so reprovam com evidencia explicita no
  plano/argumento; producao ainda nao popula framing/relevance_score
  nos planos materializados (checks registram a ausencia).
- editorial_format tutorial nao e derivado automaticamente do pilar.
- Similaridade dHash e composicao grosseira, nao semantica.

## Decisao
GO para revisao do PR (sem merge automatico). Render/publicacao: NO-GO
sem prova aprovada + palavra explicita do Derik (regra vigente).
