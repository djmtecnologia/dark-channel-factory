# Produção piloto de oportunidade aprovada (sem publicar)

Aprovada por Derik em 2026-12-14 para a oportunidade #1 aprovada
(`The True Cost of Making Money with AI`, score 77,93, cenas
licenciadas 7/7, perfil `us_aibusinessus`). Liga a oportunidade ao
pipeline de render existente **sem publicar**: não há flag de upload
neste caminho e nenhuma chamada de publish/upload é feita.

## Comando (pós-merge, no notebook do Derik)

Primeiro o plano (segundos, somente-leitura, sem job/render/gasto —
o dry-run mostra a estimativa da thumbnail e gasta US$ 0):

```powershell
$env:OPP_AFFILIATE_JSON='{"US":{"category":"AI automation software","product_name":"Make","url":"https://www.make.com/en/register?pc=derikmoretti"}}'
python -m cloud_hub.opportunity_engine --profile us_aibusinessus --produce-approved-rank 1 --dry-run --output-file resultado-piloto-plano.txt --overwrite-output
```

O `OPP_AFFILIATE_JSON` acima é o afiliado Make cadastrado p/ o perfil
`us_aibusinessus` (chave = país `US`); é exemplo de comando local,
não hardcode — sem ele, o piloto fica `affiliate_pending` sem link.
Com ele, descrição/comentário fixado ganham o link + disclosure de
afiliado. Confira no plano: `affiliate.status=product_configured`,
`thumbnail.openrouter.estimated_cost_usd=0.12` e `cap_usd=1.0`.

Depois a produção piloto (estimativa do plano: ~15–27 min de render
1080p30 local + roteiro LLM local opcional + thumbnail OpenRouter
~1–2 min p/ 3 variantes sequenciais; custo esperado da thumbnail
US$ 0.12, pior caso reservado com retries US$ 0.24, teto duro
US$ 1.00/vídeo; orçamento de tempo default 90 min, retomável):

```powershell
python -m cloud_hub.opportunity_engine --profile us_aibusinessus --produce-approved-rank 1 --output-file resultado-piloto.txt
```

Ou pela opção **13** do `RUN_FACTORY.bat` (dry-run → confirmação →
produção rank 1). A opção 12 continua sendo o fluxo antigo
trend/nicho com `--force` e **não** conhece a oportunidade aprovada.

Flags: `--produce-approved <id>`, `--allow-partial-production`
(cenas parciais, só as licenciadas resolvidas), `--job-only`
(job+roteiro/cenas/metadata sem render), `--force-render`
(re-renderiza job já em `AWAITING_APPROVAL` sem duplicar),
`--script-llm-max-calls N` (default 2; 0 = template honesto),
`--production-time-budget-seconds N` (default 5400),
`--thumbnail-max-cost-usd USD` (default 1.00; teto DURO — acima de
1.00 é clampado, 0 desliga p/ variantes locais),
`--thumbnail-model MODELO` (default `bytedance-seed/seedream-4.5`),
`--thumbnail-max-attempts-per-variant N` (default 2, máx. 3).

## Guardas

- Só oportunidade `approved` produz. `pending_derik`/`rejected`/
  `adjust_requested` recusam sem override. Parcial só com
  `--allow-partial-production`, declarado no relatório.
- Idempotente: `VideoJob.idempotency_key = opp-pilot:<id>`. Repetir
  não duplica job, não regasta roteiro (cache no `script_data`), não
  rebaixa cena materializada (cache em
  `<pacote>/production/assets/` com SHA256, vinculado ao asset
  selecionado) e job já em `AWAITING_APPROVAL` é no-op sem
  `--force-render`, preservando o relatório anterior. Execução
  concorrente do mesmo piloto é recusada (claim atômico
  `PROCESSING`); travado há mais de 4h, retoma.
- `--dry-run` de produção lê o banco real em modo plano: não cria
  job/tabela, não baixa asset, não chama LLM/render, quota/custo 0.
  Reexecutar com o mesmo `--output-file` exige `--overwrite-output`
  (a opção 13 do .bat já passa).
- Roteiro hook/desenvolvimento/prova/CTA do brief/demanda: LLM local
  estruturado (Ollama `qwen2.5:3b`, teto do comando explícito,
  schema→json→text) validado (sem promessa garantida, sem link
  inventado, disclosure de IA/custo) ou template honesto
  determinístico expandido se o LLM estiver indisponível/rejeitado.
  Calibração real 2026-12-14: ~1.207 palavras narradas (Edge
  en-US-GuyNeural +10%) renderam 384s (~3,14 palavras/s) e o QC
  STANDARD_10MIN reprovou abaixo de 480s; o roteiro agora mira
  ~570s estimados a 3,15 palavras/s (~1.800 palavras, template
  ~1.860 ≈ 590s) com custos itemizados, exemplo numérico
  hipotético rotulado, erros comuns, checklist e compromisso de
  parte 2. Estimativa abaixo de 540s (mínimo do QC + 12,5% de margem p/ variação de TTS/voz/idioma) é
  bloqueada antes do render; o dry-run mostra alvo/mínimo e a
  retomada de job FAILED_QC regenera roteiro curto em cache sem
  regastar cenas/thumbnail, redistribuindo as cenas na nova
  duração. Nenhum número/resultado inventado; a "prova" é método
  de verificação + conta de custos.
- Cenas: somente os assets licenciados selecionados (proveniência,
  licença e SHA256 no job e no relatório; dedup SHA256 entre cenas).
  Download só da `download_url` registrada em host de fonte
  licenciada (redirect validado salto a salto, anti-SSRF), com
  fallback p/ o preview licenciado do pacote só conferindo o
  SHA256 dos bytes avaliados. Cena licenciada ausente no render
  aborta sem substituto; SFX/TTS pago (ElevenLabs) não entram. O render piloto usa o arquivo local: **não**
  busca b-roll novo, não gera hook externo, não injeta cena de
  quiz/CTA/inscrição.
- Thumbnail automática via OpenRouter (exigência de Derik; manual/
  local só se falhar): variante A/B/C já aprovada por Derik no
  pacote VCI é usada sem gasto. Pendente, gera A/B/C 1280x720 pela
  Images API dedicada (`POST https://openrouter.ai/api/v1/images`,
  doc oficial OpenRouter consultada 2026-12-14) a partir da
  estratégia remodelada do pacote VCI — **sem anexar a imagem de
  referência** (sem `input_references`), sem copiar rosto/logo/
  texto original, texto exato curto único, gate de legibilidade
  320x180 + 168x94 (contraste/bordas, não é OCR; aprovação visual
  continua de Derik). Modelo default custo-benefício:
  `bytedance-seed/seedream-4.5`, US$ 0.04/imagem flat na página
  oficial do modelo (3 variantes = US$ 0.12 esperados). Teto DURO
  aprovado por Derik: **US$ 1.00/vídeo** (ele corrigiu o clique em
  US$ 5; config/env/CLI só reduzem ou desligam). Reserva do custo
  estimado antes de cada tentativa; retries, falhas e reexecuções
  contam (manifest guarda o comprometido e variantes em cache não
  regastam); custo real de `usage.cost` é registrado quando a API
  devolve. Sem `OPENROUTER_API_KEY`, teto 0, modelo sem custo
  estimado conhecido ou falha/teto atingido: variantes locais
  originais (Pillow) completam o pacote com parcial honesto
  declarado (`partial`, motivo no manifest/relatório), marcadas
  `pending_derik` sem bloquear o render (variante provisória
  marcada, não é seleção). Modelo customizado sem preço conhecido
  exige `OPP_THUMBNAIL_ESTIMATED_COST_USD_PER_CALL` — sem reserva
  não há chamada paga.
- Afiliado: sem produto em `OPP_AFFILIATE_JSON`, `affiliate_pending`
  e descrição sem link algum. Com produto configurado por país,
  injeta link na descrição/comentário fixado com disclosure e QR
  local se `qrcode`/`segno` estiver instalado (senão `qr_pending`
  declarado). Nenhum link/preço/comissão inventado.
- Saída: vídeo + `metadata.txt` + `production-report.json` em
  `<pacote>/production/`, job em `AWAITING_APPROVAL` (status
  existente do lifecycle) com `review_status=pending_derik_review`.
  QC reprovado = `FAILED_QC` (exit 3 no CLI), nunca sucesso.

## Reaproveitamento do pipeline real (auditado)

`desktop_node.render_video` + `assemble_production`: narração TTS,
legendas Whisper amarelas burn-in, montagem FFmpeg 30fps, loudnorm
`I=-14 TP=-1.5` (true-peak), Quality Gate cena-preta/legenda
duplicada + `ValidatorAgent`, metadata .txt p/ revisão humana e fila
de upload desabilitada. Ajustes mínimos do piloto, sem mudar o
default legado: resolução 1920x1080 quando o job pede (whitelist;
default segue 1280x720), `skip_shorts` (piloto é só o longo
aprovado, sem Shorts derivados nem thumbnail externa deles), cenas
piloto diretas com `local_asset_path`, thumbnail sem chamada
externa e sem música de fundo sem proveniência registrada
(só narração + loudnorm). `elite_production_test.py` (opção 12) não é usado: é o
fluxo trend/nicho antigo.

## Pendências explícitas (não inventadas)

- Afiliado Make (US) cadastrado por Derik; entra só via
  `OPP_AFFILIATE_JSON` no comando local (exemplo acima), sem
  hardcode por perfil. Outros países: `affiliate_pending`.
- Thumbnail final A/B/C: `pending_derik` até Derik escolher —
  geração automática não é aprovação. Composição local v2
  (2026-12-16, Derik: anterior genérica): still licenciado em tela
  cheia extraído do plano (frame de vídeo incluído; gradiente só
  sem still), texto de curiosidade por variante (STOP WASTING $$$ /
  REAL COST? / 7 WAYS), badge/seta, legível em 168x94; pacote
  manual `thumbnail/prompt.md` + `prompt.json` como plano B.
- OpenRouter thumbnail: teto duro US$ 1.00/vídeo; primeira chamada
  live só na produção real no notebook (testes são mocks).
- OAuth/publicação: fora de escopo; publicar exige aprovação
  separada de Derik depois da revisão do piloto.
- Render real só no notebook do Derik; testes são fixtures/mocks
  sem rede/quota/custo.

## Falha real de render 2026-12-14 e retomada

O primeiro render real falhou no FFmpeg: sem música de fundo, a
cadeia de áudio era `[voice]copy[a_final]` — `copy` é filtro de
vídeo ligado à saída de áudio do loudnorm ("Media type mismatch
Parsed_loudnorm/Parsed_copy"), no QSV e de novo no fallback CPU.
Correção: `[voice]aresample=48000,acopy[a_final]` (loudnorm sai a
192kHz; AAC final a 48kHz), validação de tipos do
`filter_complex` antes do render, fallback de encoder sem repetir
erro de grafo e `failure_stage`/`failure_detail` no relatório.

Na mesma execução a thumbnail OpenRouter falhou com HTTP 402
(reserva US$ 0.04 comprometida, custo real desconhecido, fallback
local A/B/C). A retomada do job `FAILED` reusa roteiro em cache,
cenas materializadas e **não faz nova chamada paga de thumbnail**
por padrão; só tenta de novo com
`OPP_THUMBNAIL_RETRY_AFTER_HTTP_ERROR=1` após corrigir a causa.

## Manual "7 maneiras" + cenas dinâmicas (2026-12-15)

Derik assistiu ao piloto de 591s (QC técnico aprovado) e rejeitou:
cenas repetindo, vídeo chato — 7 assets/~84s cada. Pedido dele:
conteúdo que agregue na vida da pessoa, transformar o viral num
manual "7 maneiras de resolver seu problema". Este corte NÃO publica.

- Título manual `7 Ways to [problema] Without [dor]` (ex.: "7 Ways
  to Make Money With AI Without Burning Money on Tools"), sem
  copiar o viral.
- Roteiro (LLM local ou template honesto): hook/problema → 7
  maneiras numeradas (passo a passo, exemplo, custo, erro a
  evitar) → checklist aplicável hoje → CTA com disclosure
  IA/afiliado. Sem promessa garantida; exemplo numérico rotulado
  hipotético. Duração calibrada 540-600s estimados.
- Cenas dinâmicas: corte a cada 5-8s, 80-100 planos únicos
  licenciados (Pexels/Pixabay/Coverr, vídeo primeiro, foto ≤20%),
  busca em lote por batida semântica (teto
  `OPP_DYNAMIC_SEARCH_MAX_CALLS`, default 40), dedup duro
  source_asset_id+SHA256, teto por tema visual (caderno <=3,
  P0.20) com queries de demonstração de ferramenta/automação/
  relatório, vetagem Ollama em folha de contato LIGADA por
  padrão por batida (teto `OPP_DYNAMIC_VISION_MAX_CALLS`,
  default 6, timeout 180s, aviso de minutos; desligar só com
  `OPP_DYNAMIC_VISION_VETTING=0`), card WAY como lower-third
  sobre a cena licenciada vizinha, texto na tela por maneira.
  Homologação da prova grava `script-audit*.json`,
  `script-full*.txt`, `contact-sheet*.jpg` e o bloco
  `homologation` no relatório (mapa cena/narração, inspeção
  visual, validação automática vs humana pendente). Thumbnail
  v4 sem valores fictícios/decorativos, rosto descoberto. Cache em `production/dynamic/` p/ retomada sem
  regastar busca/download/thumbnail/afiliado.
- Gate de ritmo antes do render: plano >10s, asset repetido ou
  foto >20% reprova com motivo; sem candidato único suficiente,
  recusa honesta — nunca repete cena nem usa asset sem licença.
- Prova de 60s (`--proof-seconds 60`): renderiza só o início com
  cenas dinâmicas p/ Derik aprovar o ritmo antes do render cheio
  (18-30 min). Job separado `opp-pilot-proof:<id>`, status
  `proof_ready_for_derik`, sem QC de duração, upload desligado.
  Só depois da aprovação dele roda a produção completa.

## Contrato thumb-request (Pipa web, 2026-12-21)

Derik já paga Gemini/ChatGPT web; API de imagem cobrada não é o
caminho principal. Ao produzir/provar, a factory grava
`production/thumb-request.json` + `thumb-request.md` (título, tema,
hook, idioma, país, texto da thumb, prompt completo, caminho
esperado, `video_job_id`, timestamps, status `pending_pipa`, sem
secrets). A Pipa gera no Gemini/ChatGPT web no Chrome do Derik e
salva `production/thumb-gerada.jpg`; na rerun a factory valida
(1280x720, legibilidade) e usa com proveniência `pipa_gemini_web`.
Sem arquivo válido: fallback local de base limpa (nunca still do
hook com texto queimado) + `thumb_request_status=pending_pipa`.
API paga (OpenRouter) só com `OPP_THUMBNAIL_PAID_API=1`, teto duro
US$ 1/vídeo preservado.

## Cenas ultra realistas + trilha via Pipa (Gemini/ChatGPT web)

Mesmo contrato do thumb-request, sem API paga (Derik ja paga
Gemini/ChatGPT web; Pipa gera no Chrome dele):

- `scene-requests.json/.md` em `production/`: um pedido por plano
  licenciado (hook + ways) com titulo, tema, narracao, intencao
  visual e prompt ultra realista fotografico 16:9 sem texto/logo/
  rosto conhecido. Pipa salva `production/pipa-scenes/scene-<beat>-<n>.jpg`
  (ou `.mp4` Veo); valida >=960x540 ~16:9 (mp4 com ftyp), usa com
  prioridade sobre banco licenciado, proveniencia
  `pipa_gemini_web_scene`, still com Ken Burns forte (nao conta
  foto parada no gate de ritmo). Ausente/invalida: fallback banco
  licenciado, prova nao bloqueia. Render longo segue fail-closed
  na vetagem visual (cena Pipa nao inventa aprovacao).
- `music-request.json/.md`: prompt de trilha instrumental sem voz
  nem melodia com copyright. Pipa salva `production/trilha-gerada.mp3`
  (ou `.wav`); factory mixa sob a narracao com ducking sidechain,
  volume baixo e master loudnorm I=-14 TP=-1.5, proveniencia
  `pipa_gemini_web_music`. Ausente: sem trilha, declarado no
  relatorio (`pending_pipa_no_music`).


## Cenas em vídeo + trilha audível (2026-12-22)

Pedido de cena é **vídeo cinematográfico** (Veo no Gemini web,
mp4 5-8s, movimento de câmera e ação contínua; prompt em
`scene-requests.json` v2, esperado `pipa-scenes/scene-<beat>-<n>.mp4`).
JPG estático é só `static_fallback` declarado: não satisfaz o
pedido, status segue `pending_pipa`, e só é usado se o asset
licenciado não for vídeo. Gate/relatório contam
`video_scenes` vs `static_scenes`. Render de mp4: loop + trim
por plano, scale/crop 1920x1080, fps=30 (sem congelar).
Trilha Pipa: mix audível volume 0.28 (-11.1 dB), ducking
sidechain suave (threshold 0.06, ratio 3), master loudnorm
I=-14 TP=-1.5; volume registrado no relatório (`music.mix`).

## Mix anti-monotonia (2026-12-22)

Mesclar tipos em vez de 10 cenas Veo (quota ~3/dia): prova de
11 planos = 1-2 cenas Veo geradas de destaque (hook + primeira
way), 1 imagem gerada, resto video/imagem publica licenciada
(Ken Burns variado zoom in/out e pan L/R nas imagens) e
1 grafico/card. `scene-requests` v3-mix so pede os planos
designados `generated_video`/`generated_image`; resto e
licenciado sem pedido. JPG cumpre `generated_image`; em
`generated_video` segue `static_fallback` declarado. Gate de
ritmo reprova monotonia (<3 tipos visuais), >2 estaticas em
sequencia e `generated_video` acima do teto de quota
(2 por bloco de 11 planos); relatorio traz `mix_counts`,
`visual_types`, `camera_motions` e `theme_counts`. Trilha
audivel (volume 0.28, ducking suave) mantida.
