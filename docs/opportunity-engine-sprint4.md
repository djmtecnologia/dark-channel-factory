# Opportunity Engine A/B + Motor Visual de Cenas — Sprint 4 (modo sombra)

Aprovada por Derik em 2026-12-13, com o ajuste: *"as cenas precisam ser
profissionais, não só buscar do Pixabay, mas usar Ollama, OpenRouter e a
internet para buscar vídeos e imagens conforme o roteiro"*.

**Modo sombra absoluto:** aprovar uma oportunidade **não produz, não
publica e não cria VideoJob**. Oportunidade aprovada só avança para a
sprint de produção futura. A primeira execução usa só dado já coletado
(Scout/VCI/ACI): **quota YouTube 0**.

## O que é gerado

- **Linha A (estratégia viral):** a partir de vídeos elegíveis legítimos
  do Scout (+ análise VCI quando existe), reaproveita o *padrão*
  (promessa, estrutura de título, estratégia de thumbnail) com conteúdo
  100% original. Suspeito/inelegível/vencido nunca é referência (filtro
  duro revalidado na leitura: janela de 90d, >1M views, retenção 30d).
- **Linha B (demanda da audiência):** a partir dos clusters ACI da run
  live vigente, com evidências (cluster, score, likes, exemplos sem
  autor — autor nunca é persistido).
- **Híbrida A+B:** quando o tema do cluster casa com o tema detectado no
  título da referência, vira **uma** oportunidade marcada `AB_hybrid`,
  sem duplicar cluster nem referência.
- **Opportunity Score 0–100 explicável**, componentes persistidos e
  somando o total: força viral 30, demanda 30, recorrência 14
  (países-alvo/vídeos), encaixe de afiliado 10, esforço de produção 8,
  bônus híbrida 8, penalidade de saturação até −15 (histórico de
  aprovadas/reprovadas do tema; sem histórico, neutro declarado) e teto
  de evidência fraca: tema `general` ou cluster com <3 comentários em
  linha B sozinha não passa de **55** — não lidera sem evidência forte.
  Linha única usa proxy declarado da outra evidência quando existe
  (demanda do VCI; score médio das referências do cluster, peso 0.6).
- **Brief editorial:** 3 títulos originais (quase-cópia da referência é
  recusada por similaridade), ângulo, promessa, público, estrutura
  (hook/desenvolvimento/prova/CTA afiliado), formato longo/Shorts/ambos,
  texto curto de thumbnail, categoria de afiliado, riscos (promessa
  financeira exige prova/disclaimer; transparência de IA).
- **Afiliado:** configurável por país via `OPP_AFFILIATE_JSON`
  (`{"US": {"category": "...", "product_name": "...", "url": "https://..."}}`).
  Sem produto configurado: categoria sugerida marcada
  `category_pending_product` — **nenhum link/preço/comissão inventado**.
- **Aprovação:** `pending_derik` / `approved` / `rejected` /
  `adjust_requested` com nota. Reprovar alimenta a anti-repetição
  (penalidade de saturação nas próximas do tema). Idempotência por
  fingerprint da entrada: mesma entrada não duplica nem regasta
  provedor; nova run do Scout/ACI gera novas sem apagar decisões.
- **Persistência aditiva/reversível:** tabelas `opp_runs`,
  `opp_opportunities`, `opp_assets` (downgrade remove só `opp_*`), lock
  por perfil/modo (mesmo padrão VCI/ACI), retry de conexão stale sem
  rechamar provedor/quota. Retenção 30 dias: pendente vencida é
  removida; decisão de Derik é preservada com a evidência expurgada
  (sem texto de comentário, sem título de referência).

## Motor visual de cenas (plano; renderização é sprint futura)

Plano de 7 cenas derivado da estrutura do brief. Cada cena: trecho
narrado, tempo estimado, descrição visual, enquadramento, movimento de
câmera, duração, texto na tela, emoção/ritmo, tipo de asset preferido
(vídeo/imagem/tela-animação/gráfico), query de busca licenciada e
**prompt de geração** salvo no pacote manual (`opportunities/`, fora do
git) para Derik regenerar em outra IA se não gostar do asset.

Estratégia de fonte por cena, ordem configurável
(`OPP_VISUAL_SOURCE_ORDER`), default:

1. **Geração sob medida via OpenRouter (imagem)** — **desligada por
   default, teto 0** (`OPP_GENERATION_MAX_CALLS_PER_RUN`). Vídeo gerado
   não é tentado: nenhum endpoint de vídeo suportado/documentado nesta
   sprint (cena de vídeo cai para busca licenciada). Custo só é
   registrado se o provedor reportar; senão `null` declarado.
2. **Busca em fontes licenciadas com API oficial** (abaixo). Sem chave
   configurada, a fonte fica **indisponível declarada** no plano —
   nunca scraping de site sem licença.
3. **Banco local** (`OPP_LOCAL_ASSET_DIR`) somente com manifesto
   `assets.json` declarando licença/proveniência por asset.

**Proibido:** baixar cena de YouTube/vídeo de terceiro, asset sem
licença registrada, rosto de pessoa conhecida, logo/marca em destaque,
conteúdo patrocinado, watermark, resolução abaixo de 1280×720.

Cada candidato carrega proveniência completa: fonte, URL/página,
licença (+URL), autor quando a fonte fornece, dimensões/duração,
**SHA256** (dos bytes do preview; sem bytes, hash da identidade na
fonte, declarado em `hash_basis`) para dedup entre vídeos/canais, custo
estimado (0 no licenciado gratuito).

**Avaliação visual:** Ollama local visão (`llava`) com nota por
critério (relevância cena×trecho, qualidade/composição, continuidade,
adequação 16:9/9:16) e veto duro (logo, texto de terceiro legível,
rosto conhecido, watermark, cena preta/vazia) ou overall abaixo do
limiar (`OPP_VISION_VETO_THRESHOLD`, default 60) — veto tenta o próximo
candidato/fonte dentro dos tetos. Vídeo é avaliado pelo frame de
preview (declarado). **Sem Ollama, parcial honesto:** candidato fica
`pending_evaluation`, nenhuma nota é inventada e asset não avaliado não
é selecionado. OpenRouter visão é só fallback orçado
(`OPP_OPENROUTER_VISION_MAX_CALLS_PER_RUN=0` default).

**Padrão profissional declarado no plano:** 1080p30 (1920×1080 e
1080×1920), color grading consistente, transições/zoom-pan suaves,
legendas amarelas, safe areas, dedup SHA256, Quality Gate existente
como veto final na produção futura, true-peak.

Resolução visual (busca+avaliação) roda nas top N oportunidades por
score (`OPP_VISUAL_RESOLVE_TOP_N=3`); as demais recebem plano+prompts
marcados `pending_resolution`.

### Fontes visuais e licenças (verificadas em 2026-12-13)

| Fonte | API oficial | Licença (resumo) | Chave |
|---|---|---|---|
| Pexels | sim (fotos e vídeos) | Pexels License: uso comercial gratuito, sem atribuição obrigatória (apreciada; apps via API creditam), edição permitida; proibido revender cópia inalterada, implicar endosso de pessoa/marca, usar como trademark. Marcas/logos retratados podem ter direitos próprios — nosso veto de logo cobre isso. | `PEXELS_API_KEY` |
| Pixabay | sim (imagens e vídeos) | Pixabay Content License: uso comercial gratuito sem atribuição obrigatória, edição permitida; proibido revender inalterado/standalone e uso comercial de marcas/logos reconhecíveis. Termos da API pedem cache de 24h e nada de mass download. | `PIXABAY_API_KEY` |
| Coverr | sim (vídeos; `x-api-key`) | Coverr License: uso comercial gratuito; downloads sem atribuição, apps no tier gratuito da API creditam Coverr (registramos atribuição como requerida); proibido revender/republicar arquivos, treinar IA; conteúdo patrocinado fora da licença (rejeitado). | `COVERR_API_KEY` |
| Openverse | sim (imagens; anônima ou OAuth) | Agrega obras Creative Commons; **cada item tem licença própria** e o Openverse não a verifica. Só aceitamos CC0/PDM/CC BY/CC BY-SA (filtro `license_type=commercial,modification`), com atribuição registrada quando exigida e nota para conferir a página de origem antes de publicar. NC/ND são rejeitados. | — |
| OpenRouter (geração) | sim (imagem via chat/completions `modalities=[image,text]`) | Direitos conforme termos do modelo/provedor; modelo e prompt ficam registrados na proveniência. | `OPENROUTER_API_KEY` + teto > 0 |
| Banco local | — | Licença declarada no manifesto `assets.json`; sem manifesto, indisponível. | — |

## Defaults e tetos (infuráveis, por execução)

| Variável | Default | Significado |
|---|---|---|
| `OPP_GENERATION_MAX_CALLS_PER_RUN` | **0** | geração OpenRouter desligada até Derik definir teto |
| `OPP_OPENROUTER_VISION_MAX_CALLS_PER_RUN` | **0** | visão paga desligada |
| `OPP_LLM_MAX_CALLS_PER_RUN` | **0** | títulos LLM na geração desligados (brief determinístico); subir = opt-in |
| `OPP_TITLE_LLM_MAX_CALLS_PER_RUN` | 6 | teto do comando explícito `--retitle-top` (Ollama local, custo 0) |
| `OLLAMA_MODEL_TITLE` | `qwen2.5:3b` | modelo local de títulos (`qwen2.5:14b` opcional, mais lento) |
| `OPP_TITLE_TIME_BUDGET_SECONDS` | 300 | orçamento de tempo do re-título (0 = sem limite) |
| `OPP_VISUAL_SEARCH_MAX_CALLS_PER_RUN` | 42 | buscas em fontes licenciadas gratuitas (2 fontes/cena em média p/ top 3 × 7 cenas) |
| `OPP_VISION_MAX_CALLS_PER_RUN` | 32 | avaliações Ollama local (~1,5/cena com pré-filtro; health-check antes de consumir) |
| `OPP_ASSET_DOWNLOAD_MAX_CALLS_PER_RUN` | 32 | downloads de preview p/ hash/avaliação (máx. 8 MB cada; só o preview que será avaliado) |
| `OPP_VISUAL_RESOLVE_TOP_N` | 3 | oportunidades com resolução visual por execução |
| `OPP_CANDIDATES_PER_SCENE` | 2 | candidatos por fonte/cena, avaliados um a um até aprovar |
| `OPP_MAX_EVALUATIONS_PER_SCENE` | 4 | avaliações de visão por cena (cena difícil não consome o resto) |
| `OPP_VISION_VETO_THRESHOLD` | 60 | overall mínimo p/ selecionar asset |
| `OPP_VISION_RELEVANCE_FLOOR` | 50 | piso de relevância: abaixo veta mesmo com overall alto |
| `OPP_VISION_QUALITY_FLOOR` | 40 | piso de qualidade: abaixo veta mesmo com overall alto |
| `OPP_VISION_TRANSIENT_MAX_FAILURES` | 3 | timeouts consecutivos de visão antes de declarar indisponível na run |
| `OPP_PACKAGE_DIR` | `opportunities` | pacotes manuais (fora do git) |

Env inválida não fura teto (clamp). Falha de provedor não é retentada
na mesma execução; retry/fallback também consome teto.

Orçamento visual justo/eficiente (fix pós-run real 2026-12-13, em que
a top 1 consumiu busca/download e top 2/3 ficaram com zero, com 64
downloads p/ 13 avaliações e uma cena aprovada com relevance=10):

- Resolução em **round-robin por cena** entre as top N (cena 1 de
  todas, depois cena 2...): nenhuma oportunidade consome o orçamento
  inteiro antes das outras avançarem.
- **Piso de relevância/qualidade** veta mesmo com overall alto; asset
  já selecionado abaixo do piso vira pendente de troca com motivo na
  reexecução, sem apagar a decisão de Derik.
- Candidato `pending_evaluation` é **retomado primeiro** na
  reexecução, sem nova busca e sem novo download quando o preview
  ficou salvo no pacote (`candidates/scene_XX_<hash>.jpg`);
  vetado/duplicado nunca é reavaliado.
- Avalia um candidato antes de baixar o próximo e para na primeira
  aprovação; sem visão utilizável (health/teto) não busca nem baixa;
  busca repetida (fonte+query+tipo) e download repetido (URL) reusam
  cache da execução sem consumir teto; fonte indisponível não consome
  teto de busca.
- `partial_reason` detalha cenas sem asset por oportunidade e qual
  teto estourou (busca visual, download de preview, visão local...).

## Comandos exatos

Dry-run com fixture (sem rede, sem quota, sem banco de produção —
SQLite em memória):

```powershell
python -m cloud_hub.opportunity_engine --dry-run --no-packages
```

Primeira execução real após o merge (só dado já coletado, **quota
YouTube 0**; geração/OpenRouter/LLM em 0; busca licenciada só se houver
chave configurada, dentro do teto; visão Ollama local se estiver no ar):

```powershell
python -m cloud_hub.opportunity_engine --profile us_aibusinessus
```

Para zero rede também na parte visual (só briefs, planos e prompts):

```powershell
python -m cloud_hub.opportunity_engine --profile us_aibusinessus --visual-search-max-calls 0 --vision-max-calls 0
```

Listar / painel JSON / decidir / expurgar:

```powershell
python -m cloud_hub.opportunity_engine --list
python -m cloud_hub.opportunity_engine --panel-json
python -m cloud_hub.opportunity_engine --approve <OPPORTUNITY_ID> --note "aprovada"
python -m cloud_hub.opportunity_engine --approve-rank 1 --title "<título candidato válido>" --output-file resultado-aprovacao.txt
python -m cloud_hub.opportunity_engine --reject <OPPORTUNITY_ID> --note "motivo"
python -m cloud_hub.opportunity_engine --adjust <OPPORTUNITY_ID> --note "o que ajustar"
python -m cloud_hub.opportunity_engine --purge-expired
```

Reexecução e re-resolução visual: rodar de novo com a mesma entrada
reutiliza as oportunidades (sem duplicar e sem apagar decisão), mas
cena `partial_unresolved`/`pending_resolution` das top N é
re-resolvida quando a fonte aparece — por exemplo, depois de carregar
`PEXELS_API_KEY`/`PIXABAY_API_KEY` na sessão (este CLI, como
Scout/VCI/ACI, não carrega `.env` sozinho; se faltar chave no ambiente
e existir `.env` no diretório, a saída traz `env_warning` sem ler nem
imprimir valor). Cena já resolvida não regasta busca/download/visão.
Para forçar a re-resolução até do já resolvido, dentro dos mesmos
tetos:

```powershell
python -m cloud_hub.opportunity_engine --profile us_aibusinessus --force-visual
```

O status da run é honesto: `completed` só sem parcial relevante
persistido; havendo oportunidade parcial, `status: partial` com
`partial_reason` agregado e `provider_calls` refletindo o gasto real
da re-resolução. O pacote manual de prompts é atualizado após a
re-resolução.

Painel admin: `GET /opportunity-engine` (Basic Auth admin, como os
demais painéis; sem sessão de tenant). Decisão via
`POST /admin/opportunity-engine/<id>/decision` com header
`X-OPP-Decision: 1` (anti-CSRF).

## Limites honestos

- Não produz, não publica, não cria VideoJob, não renderiza vídeo.
- Não coleta nada novo do YouTube (quota 0); depende de Scout/ACI já
  coletados e vigentes (retenção de 30 dias).
- Geração de imagem/vídeo e visão paga ficam desligadas até Derik
  definir teto (e, para vídeo gerado, até haver endpoint suportado e
  documentado).
- Sem chaves de Pexels/Pixabay/Coverr, essas fontes ficam indisponíveis
  declaradas; Openverse exige conferir a licença na origem antes de
  publicar. Sem Ollama, nenhum asset é selecionado (parcial honesto).
- Produto de afiliado por país ainda não definido: categoria pendente,
  sem link/preço/comissão.
- A thumbnail remodelada da Sprint 2 continua `pending_derik`; a
  oportunidade referencia a análise VCI sem regastar provedor.

## Garantias reforçadas no code review do PR #18

- `--dry-run` é sempre memória + fixture: `--db-url`/`DATABASE_URL` são
  ignorados no dry-run, que nunca semeia fixture em banco real.
- Download de preview anti-SSRF: allowlist de CDNs das fontes
  licenciadas, redirect validado salto a salto, content-type de imagem
  e teto de bytes; bytes que não são imagem válida nunca selecionam
  asset, e a visão recebe cópia reduzida (896px) sem alterar o original.
- Candidato exige dimensões comprovadas ≥1280×720, licença coerente
  com a fonte, atribuição + `license_url` em CC BY/BY-SA e URLs https
  sem credencial em qualquer fonte. Preview de vídeo Pixabay é o frame
  via `picture_id`, nunca o avatar do autor.
- Manifesto local com traversal é rejeitado; pacote manual recusa
  symlink em diretório/arquivo; caminho absoluto local não vai ao painel.
- Suspeita de engajamento em qualquer país-alvo exclui o vídeo como
  referência; run ACI interrompida/falha não apaga a última válida.
- Decisão só em oportunidade live vigente; evidência de decisão vencida
  é expurgada também na leitura, antes do `--purge-expired`.
- Título sugerido por LLM só entra se original (sem quase-cópia da
  referência) e sem promessa financeira garantida/link.


## Parada precoce visual (fix 2026-12-14)

Evidência real: `ReadTimeout` na 1ª avaliação (llava frio) marcava a
visão como morta e a run parava após 1 chamada, com orçamento sobrando
e sem motivo registrado. Correção: timeout é transitório — até
`OPP_VISION_TRANSIENT_MAX_FAILURES` (default 3) timeouts consecutivos,
cada tentativa reservando teto, sucesso zera o contador e o próximo
candidato/cena tenta de novo; só ao esgotar a visão é declarada
indisponível, com motivo em `vision_unavailable_reason`,
`partial_reason` e `pending_reason` por cena. Payload do Ollama leva
`keep_alive=10m` para não recarregar o modelo entre cenas. Candidato
`selected` abaixo do piso é rebaixado com motivo (sem fantasma),
pendente sem preview volta para busca nova, e a busca pede resultados
além dos candidatos já vistos na cena para o rerun não travar nos
mesmos primeiros resultados.


## Performance visual e saída em arquivo (fix 2026-12-14)

Evidência real: a execução levou ~3h no notebook (llava sequencial em
CPU, até 42 avaliações de minutos cada, imagem de 896px) e o JSON
completo quebrou ao copiar do PowerShell. Correções:

- `--output-file CAMINHO` (Opportunity, Scout, VCI e ACI): JSON
  completo em UTF-8 no arquivo, resumo curto no console. Arquivo
  existente nunca é sobrescrito sem `--overwrite-output` — a recusa
  acontece antes de gastar tempo/quota. Sem a opção, JSON completo no
  stdout como antes.
- Progresso no stderr com tempo decorrido (plano + estimativa antes de
  gastar, cena a cena, avaliação x/y e resultado); `--quiet` desliga.
- Orçamento de tempo `OPP_VISUAL_TIME_BUDGET_SECONDS` (default 900s,
  `--visual-time-budget-seconds`; 0 = sem limite): ao atingir, para
  graciosamente com parcial honesto, persiste o resolvido e a próxima
  execução retoma sem regastar cena resolvida/avaliação feita. Ctrl+C
  também persiste o progresso parcial.
- Pré-filtro barato ordena candidatos por tags/metadados da fonte
  (Pixabay `tags`, Pexels `alt`, Coverr/Openverse título/tags),
  orientação e resolução antes de baixar/avaliar; quem decide continua
  sendo a visão com pisos/vetos.
- Imagem de avaliação 512px (era 640px; a 640px o llava levou
  ~220s/avaliação e devolveu 3 respostas sem JSON em 2026-12-14),
  prompt curto com exemplo, `num_predict` 160, timeout Ollama default
  240s, avaliações/cena 6→4, tetos visão/download 42→32.
- Saída estruturada da visão (mesmo padrão do ACI/PR #17): schema
  estrito dos critérios via `format` do Ollama
  (`OPP_VISION_STRUCTURED_OUTPUT=schema`); schema recusado (HTTP 400)
  rebaixa schema→json→text, cada tentativa contando no teto. Parse
  tolerante a prosa/code fence, mas critério ausente, bool, NaN ou
  fora de 0..100 é inválido com motivo nomeado — nunca clampado.
  Erro de visão carrega causa específica (timeout, HTTP, modelo
  ausente, conexão, JSON inválido com trecho sanitizado) no progresso
  e no `partial_reason`; RuntimeError genérico é proibido nesse
  caminho. Cache de avaliação por hash do asset + cena (query+descrição+
  narração) + oportunidade + provedor/modelo, dentro e entre
  execuções, com limiar/pisos atuais reaplicados ao hit; cena,
  oportunidade ou modelo diferente nunca reusa nota. Falha ao
  gravar `--output-file` imprime erro no stderr e o JSON completo
  no stdout (resultado nunca se perde) e o CLI sai com código 2.
- Estimativa calibrada: o plano impresso usa a média móvel local
  persistida em `opportunities/.vision-latency.json` (fora do git;
  `OPP_VISION_LATENCY_FILE=off` desliga), alimentada por toda
  avaliação real — inclusive resposta inválida, que também custou
  minutos. Sem calibração, a premissa inicial é
  `OPP_VISION_SECONDS_PER_EVAL_ESTIMATE` (default 220, latência real
  medida em 2026-12-14; os antigos 30s eram otimistas). Guarda de
  tempo: se o restante do orçamento é menor que a latência histórica
  de uma avaliação, nenhuma avaliação nova inicia (cache hit custa
  zero e continua); a cena retoma na próxima execução. Com ~220s/
  avaliação e orçamento de 900s, cabem ~4 avaliações por execução —
  a retomada cena a cena é o caminho normal, não exceção.

Comando recomendado:

```powershell
ollama run llava "Responda apenas: ok"
python -m cloud_hub.opportunity_engine --profile us_aibusinessus --output-file resultado-opportunity.txt
```

## Títulos com LLM local estruturado (`--retitle-top`)

Os títulos determinísticos do brief são fracos (evidência real
2026-12-14: top 1 "making money with AI Explained Slowly and Clearly,
No Hype"). O comando explícito re-titula as top N existentes sem
regastar visual/quota e sem tocar decisão, cenas, evidência ou
retenção:

```powershell
ollama run qwen2.5:3b "Responda apenas: ok"
python -m cloud_hub.opportunity_engine --profile us_aibusinessus --retitle-top 3 --output-file resultado-titulos.txt
```

- Default menos surpreendente: a geração normal continua sem LLM
  (`OPP_LLM_MAX_CALLS_PER_RUN=0`); `--retitle-top` é o opt-in com
  teto próprio pequeno (6). OpenRouter continua fora (teto 0).
- Saída estruturada Ollama (schema estrito, fallback schema→json→text
  só em HTTP 400, cada tentativa contando no teto): 5 candidatos no
  idioma do perfil, com padrão nomeado (curiosity gap, número,
  contraste, teste honesto, custo real, passo a passo, erro, pergunta).
- Validação dura: quase-cópia da referência (similaridade ≥ 0,55),
  promessa garantida de renda/resultado, HTML/markdown/link, caixa
  alta/pontuação sensacionalista e comprimento fora de 20–100 são
  rejeitados com motivo registrado.
- Ranking explicável determinístico (clareza 30 + curiosidade 30 +
  especificidade 25 + coerência com a thumbnail 15); candidatos,
  scores e rejeições ficam no brief e no pacote manual para Derik
  escolher. O título sugerido só muda se o melhor candidato pontuar
  acima do atual — falha do LLM mantém o título, parcial honesto.
- Idempotente por config/modelo/brief (`--force-retitle` refaz);
  reprovada e pendente vencida são puladas. Progresso e estimativa
  antes de gastar; orçamento de tempo próprio (300s). Estimativa:
  qwen2.5:3b em CPU responde em segundos/dezenas de segundos por
  chamada (premissa 30s/chamada) — top 3 em ~1–2 min; qwen2.5:14b
  pode levar minutos por chamada, suba o orçamento se trocar.

## Aprovação com título escolhido (`--approve-rank` + `--title`)

Derik escolhe o título final entre os candidatos válidos do
`--retitle-top` ao aprovar (modo sombra: aprovar não produz, não
publica e não cria VideoJob; quota/custo 0, segundos):

```powershell
python -m cloud_hub.opportunity_engine --profile us_aibusinessus --approve-rank 1 --title "The True Cost of Making Money with AI" --output-file resultado-aprovacao.txt
# ou pelo id: --approve <OPPORTUNITY_ID> --title "..."
```

- `--approve-rank N` usa a mesma ordem do `--list` (score desc;
  pendente vencida fora). `--title` só é aceito ao aprovar.
- O título precisa casar (caixa/espaços insensíveis) com candidato
  **válido** de `brief.title_candidates`. Candidato gravado com
  prefixo de padrão vazado (`real_cost - The True Cost...`) é aceito
  pela forma limpa e gravado limpo; candidato novo nunca nasce com
  prefixo (strip na validação + prompt). Título fora dos candidatos,
  candidato rejeitado ou título atual sem candidato correspondente
  recusam com erro claro, sem alterar a decisão.
- Ao aprovar com título: `title_suggested` vira o título limpo
  escolhido e `brief.title_selected` registra
  `{title, pattern, source_candidate, source, decided_at}`,
  preservando candidatos, cenas, evidência, score e retenção; o
  pacote manual existente é regravado na mesma pasta. `--list`,
  painel e resumo do `--output-file` mostram `approved` + título
  final (`title_final`).
- Idempotente: repetir a mesma aprovação com o mesmo título é no-op
  (`decided_at`/nota/seleção preservados). Trocar o título de já
  aprovada exige `--change-title` explícito junto do novo `--title`;
  sem a flag, recusa. Re-título posterior não troca título já
  escolhido por Derik.
- Guardas do review: decisão é comando exclusivo (não combina com
  `--retitle-top`/`--list`/`--panel-json`/`--purge-expired`);
  repetir a mesma decisão é no-op mesmo sem `--title`; trocar uma
  decisão já registrada exige `--change-decision`; aprovar com
  cenas sem asset exige `--allow-partial-scenes`; decisão/título
  não mudam após o vencimento da retenção.

## Produção piloto (sprint seguinte, sem publicar)

A oportunidade aprovada avança pelo comando explícito
`--produce-approved-rank N` (dry-run = plano somente-leitura):
VideoJob idempotente, roteiro do brief/demanda, 7 cenas licenciadas,
render local existente 1080p30 + Quality Gate, terminando em
`AWAITING_APPROVAL` p/ revisão de Derik. Upload/publicação
desligados por construção. Detalhes em
`docs/opportunity-production-pilot.md`.
