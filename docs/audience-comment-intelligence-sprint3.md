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
3. Classifica deterministicamente (regras multilíngues en + base
   de/es/fr/pt): pergunta não respondida, pedido de tutorial, pedido de
   ferramenta/link, objeção/ceticismo, relato de resultado, pedido de
   parte 2, reclamação, elogio genérico, spam/off-topic e outro.
   Spam/bots óbvios e quase duplicados são filtrados com motivo registrado
   e ficam fora do volume de demanda.
4. Agrupa demandas em clusters intenção×tema (Claude, ChatGPT, agentes,
   automação, prompts, ferramentas, ganhar dinheiro, iniciantes, custo,
   setup/código, canal faceless, afiliado, clientes/vendas, geral) e
   calcula o **Audience Demand Score** explicável (0–100):
   volume 25 + intensidade do pedido 20 + likes nos comentários 15 +
   recorrência entre vídeos 15 + recência 10 + diversidade de
   comentaristas 15 − penalidade de spam/duplicado até 10. Componentes
   auditáveis são persistidos e exibidos no painel, com contagem e
   exemplos curtos como evidência interna.
5. Sugere um ângulo de conteúdo original por demanda (nunca cópia de
   comentário). Enriquecimento opcional via Ollama local
   (`ACI_OLLAMA_MODEL`, default `qwen2.5:14b`) dentro do teto
   `ACI_LLM_MAX_CALLS_PER_RUN` (default 3, clamp 0–5); OpenRouter só com
   `ACI_OPENROUTER_MAX_CALLS_PER_RUN > 0` (default 0 = desligado). Sem
   LLM, o ângulo determinístico é usado e marcado como tal; falha de LLM
   marca `llm_status=unavailable` e a análise parcial, sem inventar
   demanda.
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
| Chamadas LLM local/run | `ACI_LLM_MAX_CALLS_PER_RUN` | 3 | 0–5 |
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

## Limites honestos

- A API não informa país do comentarista; país-alvo é o da busca do Scout,
  nunca origem do vídeo nem da audiência.
- Comentários ordenados por relevância são uma amostra enviesada (o
  YouTube prioriza engajamento), não a audiência inteira; `--order time`
  mostra os recentes. Vídeos com comentários desativados não geram demanda.
- Classificação determinística é por regras: sarcasmo, gíria e idiomas
  fora da base podem cair em `other`. O LLM só melhora o ângulo sugerido,
  não reclassifica nem cria cluster.
- Metadados/comentários expiram em 30 dias; demanda antiga some do painel
  se não for recoletada.

## O que fica para a Sprint 4

Opportunity Engine A/B: cruzar a linha A (replicar estratégia viral do
Scout/VCI) com a linha B (demanda desta Sprint) num ranking único de
oportunidades com brief editorial — ainda em modo sombra, sem produção
automática.
