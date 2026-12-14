# Produção piloto de oportunidade aprovada (sem publicar)

Aprovada por Derik em 2026-12-14 para a oportunidade #1 aprovada
(`The True Cost of Making Money with AI`, score 77,93, cenas
licenciadas 7/7, perfil `us_aibusinessus`). Liga a oportunidade ao
pipeline de render existente **sem publicar**: não há flag de upload
neste caminho e nenhuma chamada de publish/upload é feita.

## Comando (pós-merge, no notebook do Derik)

Primeiro o plano (segundos, somente-leitura, sem job/render/gasto):

```powershell
python -m cloud_hub.opportunity_engine --profile us_aibusinessus --produce-approved-rank 1 --dry-run --output-file resultado-piloto-plano.txt
```

Depois a produção piloto (estimativa do plano: ~15–27 min de render
1080p30 local + roteiro LLM local opcional; orçamento de tempo
default 90 min, retomável):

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
`--production-time-budget-seconds N` (default 5400).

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
  determinístico (~1.200 palavras p/ o plano de 525s) se o LLM
  estiver indisponível/rejeitado. Nenhum número/resultado inventado;
  a "prova" é método de verificação + conta de custos.
- Cenas: somente os assets licenciados selecionados (proveniência,
  licença e SHA256 no job e no relatório; dedup SHA256 entre cenas).
  Download só da `download_url` registrada em host de fonte
  licenciada (redirect validado salto a salto, anti-SSRF), com
  fallback p/ o preview licenciado do pacote só conferindo o
  SHA256 dos bytes avaliados. Cena licenciada ausente no render
  aborta sem substituto; SFX/TTS pago (ElevenLabs) não entram. O render piloto usa o arquivo local: **não**
  busca b-roll novo, não gera hook externo, não injeta cena de
  quiz/CTA/inscrição.
- Thumbnail: variante A/B/C aprovada por Derik no pacote VCI é usada;
  pendente gera variantes locais originais (Pillow sobre cena
  licenciada, sem copiar referência, sem OpenRouter/HF) marcadas
  `pending_derik` sem bloquear o render (variante A provisória só
  p/ o ValidatorAgent, que exige arquivo de thumbnail).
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

- Produto/link de afiliado por país: pendente (`affiliate_pending`).
- Thumbnail final A/B/C: `pending_derik` até Derik escolher.
- OpenRouter: teto 0 (nenhuma chamada neste caminho).
- OAuth/publicação: fora de escopo; publicar exige aprovação
  separada de Derik depois da revisão do piloto.
- Render real só no notebook do Derik; testes são fixtures/mocks
  sem rede/quota/custo.
