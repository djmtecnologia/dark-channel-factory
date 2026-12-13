# Audience Comment Intelligence — Sprint 3 (modo sombra)

Minera comentários públicos dos vídeos elegíveis legítimos de maior score
do Global Viral Scout para descobrir o que a audiência pede — a linha B
(demanda da audiência) do futuro Opportunity Engine. Nada é produzido nem
publicado, nenhum `VideoJob` é criado e comentários de terceiros nunca são
republicados como conteúdo próprio.

## O que faz

1. Seleciona o top N vídeos elegíveis **legítimos** do Scout (dedupe por
   vídeo entre países-alvo; suspeito de engajamento anômalo, inelegível ou
   vencido nunca é minerado; `--video-id` específico é validado e recusado
   com motivo).
2. Coleta comentários via YouTube Data API v3 oficial
   (`commentThreads.list`, 1 unidade/chamada, paginado; respostas inline
   com `--include-replies` e `comments.list` extra dentro do teto de
   chamadas de resposta). Comentários desativados ou erro por vídeo viram
   estado explícito (`comments_disabled`/`error`), nunca ausência
   silenciosa nem derrubam a execução.
3. Classifica em duas camadas (**classificador v2**, calibrado na
   primeira coleta real de 600 comentários): determinística com
   confiança e sinais (regras multilíngues en + base de/es/fr/pt;
   elogio que menciona tutorial não vira pedido, pergunta retórica de
   ceticismo vira objeção, parte 2 explícita vence tutorial, junk não
   vira pergunta) e lote LLM local opcional só para os ambíguos
   (`other`, confiança baixa ou demanda de tema geral), mais curtidos
   primeiro, saída JSON validada contra intenções/temas permitidos.
   Temas específicos incluem custo/créditos, transparência/ética
   (influenciador fake, AI slop, promo disfarçada), Claude vs ChatGPT,
   skills/agentes e ferramentas de vídeo. Spam/bots óbvios e quase
   duplicados são filtrados com motivo e ficam fora do volume.
4. Agrupa demandas em clusters intenção×tema (Claude, ChatGPT, agentes,
   automação, prompts, ferramentas, ganhar dinheiro, iniciantes, custo,
   setup/código, canal faceless, afiliado, clientes/vendas, geral) e
   calcula o **Audience Demand Score** explicável (0–100):
   volume 25 + intensidade do pedido 20 + likes nos comentários 15 +
   recorrência entre vídeos 15 + recência 10 + diversidade de
   comentaristas 15 − penalidade de spam/duplicado até 10 − teto de tema
   `general` (score máximo 72, para tema genérico não dominar o topo só
   por volume+likes). Componentes auditáveis somam o total e são
   exibidos no painel; exemplos são escolhidos por aderência ao cluster
   (confiança) antes de likes, para provarem a demanda.
5. Sugere um ângulo de conteúdo original por demanda (nunca cópia de
   comentário), específico por intenção×tema (custo real com números,
   teste honesto com transparência, Claude vs ChatGPT, parte 2 com
   resultado). LLM local opcional (`ACI_OLLAMA_MODEL`, default leve
   `qwen2.5:3b`; `qwen2.5:14b` configurável) dentro do teto
   `ACI_LLM_MAX_CALLS_PER_RUN` (default 6, clamp 0–20) **por provedor**,
   compartilhado entre classificação em lote
   (`ACI_LLM_BATCH_SIZE`, default 5) e ângulos, com saída
   estruturada oficial do Ollama (`ACI_LLM_STRUCTURED_OUTPUT=schema`:
   JSON schema estrito com enums de intenção/tema; fallback automático
   para `format=json` quando o provedor recusa schema (HTTP 400 só no
   modo schema), contando no teto; `text` é modo manual com parse
   tolerante; temperatura 0; JSON inválido ganha
   um único reparo contando no teto e depois o provedor para na run);
   health-check do modelo
   roda antes e não consome teto. OpenRouter só com
   `ACI_OPENROUTER_MAX_CALLS_PER_RUN > 0` (default 0 = desligado). Sem
   LLM, o determinístico é usado e marcado como tal; falha parcial marca
   `llm_status=partial/unavailable` sem inventar demanda.
6. Integração leve com a Sprint 2: a análise de título/thumbnail
   referencia a demanda nº 1 do vídeo (`audience_demand`) quando existir,
   e o brief rascunho incorpora o ângulo de maior demanda em vez do
   genérico, marcado como derivado de comentários. Pacote antigo e
   `--persist-package` continuam funcionando sem o campo.

## Defaults e custo de quota

| Config | Env | Default | Clamp |
|---|---|---|---|
| Vídeos por execução | `ACI_TOP_VIDEOS` | 3 | 1–10 |
| Comentários/vídeo | `ACI_COMMENTS_PER_VIDEO` | 200 | 10–500 |
| Ordenação | `ACI_ORDER` | `relevance` | `relevance`/`time` |
| Respostas | `ACI_INCLUDE_REPLIES` | 0 | 0/1 |
| Chamadas de resposta/run | `ACI_MAX_REPLY_CALLS_PER_RUN` | 10 | 0–30 |
| Teto unidades/run | `ACI_RUN_UNITS_BUDGET` | 30 | 1–200 |
| Teto unidades/dia | `ACI_DAILY_UNITS_CAP` | 100 | 1–1000 |
| Chamadas LLM local/run | `ACI_LLM_MAX_CALLS_PER_RUN` | 6 | 0–20 |
| Comentários/lote LLM | `ACI_LLM_BATCH_SIZE` | 5 | 1–20 |
| Saída estruturada LLM | `ACI_LLM_STRUCTURED_OUTPUT` | `schema` | `schema`/`json`/`text` |
| Modelo texto local | `ACI_OLLAMA_MODEL` | `qwen2.5:3b` | — |
| Timeout Ollama (s) | `ACI_OLLAMA_TIMEOUT_SECONDS` | 120 | 5–600 |
| Chamadas OpenRouter/run | `ACI_OPENROUTER_MAX_CALLS_PER_RUN` | 0 | 0–5 |

Primeira execução live com defaults: 3 vídeos × 200 comentários ÷ 100 por
página = **6 unidades** de quota (sem respostas), dentro do teto de 30/run
e do ledger diário do Scout (o teto efetivo é o menor entre Scout e ACI).
Retry transitório conta quota; `quotaExceeded`/auth interrompe a execução
com estado explícito. Rerun idêntico sem `--force` vem do cache e não
regasta quota nem provedor.

## Privacidade e retenção

- Nome, handle, foto e channelId do comentarista **não são persistidos**.
  Guardamos texto, likes, data e id do comentário. A diversidade de
  comentaristas é contada em memória com chave efêmera e só o agregado
  (`distinct_authors`) é persistido.
- O payload bruto da API não é cacheado (o cache do Scout guardaria autor).
- Retenção de 30 dias (política YouTube) com expurgo automático na
  execução e via `--purge-expired`; painel/lista só mostram dados vigentes.
- Exemplos exibidos são evidência interna do operador (painel admin),
  truncados, nunca conteúdo republicado.

## Como rodar

Na sessão PowerShell com o `.env` carregado (`DATABASE_URL` e
`YOUTUBE_API_KEY` presentes; o CLI lê o ambiente do processo, não o `.env`
sozinho). Dry-run primeiro — fixture sintética, sem rede/quota/provedor:

```powershell
git pull
python -m cloud_hub.audience_comment_intelligence --dry-run
python -m cloud_hub.audience_comment_intelligence
python -m cloud_hub.audience_comment_intelligence --panel-json
```

A segunda chamada é a live (uma vez; ~6 unidades com defaults). Para
recoletar de propósito: `--force`. Painel admin somente leitura:
`GET /audience-comment-intelligence`.

### Reclassificar sem gastar quota

Comentários já coletados podem ser reclassificados com o classificador
atual sem chamar o YouTube (**quota 0**), gerando run nova
(`run_kind=reclassify`) e preservando a original para comparação.
Idempotente por versão do classificador+config; a retenção de 30 dias
não é estendida. Aqueça o modelo leve antes para o lote LLM não pagar o
carregamento frio:

```powershell
git pull
ollama run qwen2.5:3b "Responda apenas: ok"
python -m cloud_hub.audience_comment_intelligence --reclassify --force-llm
python -m cloud_hub.audience_comment_intelligence --panel-json
```

`--force-llm` refaz uma run parcial por falha de LLM (ex.: JSON inválido
do modelo local) sem gastar quota; run completa continua idempotente e
não é duplicada. Mudar a config do LLM (modelo, lote, modo de saída)
também muda o `config_hash` e permite nova tentativa sem a flag.

`--run-id <id>` reclassifica uma coleta específica. Rodar a análise
comum sem `--force` com coleta vigente dos mesmos vídeos também
reclassifica em vez de recoletar.

## Limites honestos

- A API não informa país do comentarista; país-alvo é o da busca do Scout,
  nunca origem do vídeo nem da audiência.
- Comentários ordenados por relevância são uma amostra enviesada (o
  YouTube prioriza engajamento), não a audiência inteira; `--order time`
  mostra os recentes. Vídeos com comentários desativados não geram demanda.
- Classificação determinística é por regras: sarcasmo, gíria e idiomas
  fora da base podem cair em `other`; o lote LLM cobre só os ambíguos
  dentro do teto (mais curtidos primeiro), então parte do `other` pode
  continuar `other` — honestamente, sem demanda inventada. No conjunto
  de avaliação rotulado (53 comentários parafraseados dos padrões
  reais), a v2 mede intenção 53/53 e tema 29/29 contra 43/53 e 12/29
  da v1; é conjunto de regressão, não garantia em dado novo.
- Metadados/comentários expiram em 30 dias; demanda antiga some do painel
  se não for recoletada.

## O que fica para a Sprint 4

Opportunity Engine A/B: cruzar a linha A (replicar estratégia viral do
Scout/VCI) com a linha B (demanda desta Sprint) num ranking único de
oportunidades com brief editorial — ainda em modo sombra, sem produção
automática.
