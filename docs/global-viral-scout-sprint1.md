# Global Viral Scout — Sprint 1 mínima (modo sombra)

Aprovada por Derik em 11/12/2026. Implementa somente a coleta/ranking de
vídeos virais elegíveis. **Modo sombra:** não produz vídeo, não publica,
não cria `VideoJob` e não substitui a fonte de temas em produção.

## Arquitetura / contratos

- Módulo: `cloud_hub/global_viral_scout.py`, ancorado no fluxo B
  (`cloud_hub`, mesmo banco/dashboard/auth) e no desenho do
  `topic_intelligence` existente (mesma base oficial da API de
  `youtube_client.py`, perfil editorial por canal). Fica no `cloud_hub`
  para migration/painel importarem leve, sem carregar o engine do
  `topic_intelligence`.
  Nenhuma arquitetura nova; workers RQ da arquitetura A não são reativados;
  pipeline aprovado (1080p30, legendas amarelas, true-peak, dedup,
  Quality Gate com veto de cenas pretas/`FAILED_QC`, breaker HF) intocado.
- `MonitoringProfile` — config por canal (nicho/subnichos, keywords
  primárias/secundárias, idioma, países-alvo, janela, limiar, limites,
  frequência, orçamento de quota, retenção).
- `GlobalViralScout.run(profile)` → dict com `run_id`, `status`
  (`completed|partial|stopped_quota|stopped_auth|failed`), consumo de
  quota, resultado por país (incl. ausência) e ranking. Falha de
  quota/auth para a execução; estouro de orçamento encerra gracioso
  (`partial`) **antes** de chamar a API.
- `ScoutStore` — persistência/migration/quota/cache/retenção/painel.
- Painel: `GET /global-viral-scout` (Basic Auth admin, somente leitura —
  é inteligência do operador, não dado de tenant) e disparo manual
  `POST /admin/trigger-global-viral-scout` (Basic Auth admin +
  header obrigatório `X-GVS-Trigger: 1`, anti-CSRF; `?dry_run=true`
  usa fixtures).

### Provedores de IA (desenho, sem implementação nesta sprint)

O Scout é coleta + filtro determinístico, **sem LLM**. Provedores
confirmados disponíveis para as próximas sprints: **Ollama local** e
**OpenRouter** (já usado como fallback em `shared/ai_orchestrator.py`;
variável existente `OPENROUTER_API_KEY`, além de `OLLAMA_*`). Nenhum
contrato desta sprint pressupõe Ollama como único provedor: o AI Provider
Manager da Sprint 5 fará seleção por tarefa (Ollama local + OpenRouter)
com custo/health. OpenRouter **não** é pendência/decisão — resta apenas,
na Sprint 5, definir teto de custo e modelos preferidos.

## Default da Sprint 1 (alterável por Derik)

| Campo | Default |
|---|---|
| Canal ativo | US `@AIBusinessUS`, idioma `en`, nicho AI/business |
| Países-alvo | `US`, `GB`, `CA` (mercados em inglês) |
| Janela | últimos 90 dias, borda inclusiva: `publicado >= agora-90d` |
| Views | estritamente `> 1.000.000` (1.000.000 exato é inelegível) |
| Elegíveis | até 20/país/execução |
| Keywords de busca | `AI business`, `make money with AI`, `AI agents business`, `AI side hustle`, `AI automation business`, `Claude AI business` (só primárias vão ao `search.list`; secundárias servem ao filtro de nicho). Default v2 da correção 2026-12-12; ver abaixo |
| Frequência | 24h (config; agendamento automático fora do escopo) |
| Orçamento | execução: 18 `search.list` + 100 unidades dos demais métodos; dia: 30 buscas + 1.000 unidades (bem abaixo do teto de 100 buscas/dia/projeto; `search.list` tem bucket próprio e não consome unidades) |

Os outros 3 canais (`@KIBusiness-AL`, `@NegociosconIA-ES`,
`@SecretsArgentIA`) existem como perfis-template **inativos**
(`--seed-profiles`), sem coleta.

## Como funciona

1. Alocação de keywords dentro do orçamento: as 18 buscas da execução
   são divididas igualmente entre os países (6/país) e cada país roda
   1 página de cada keyword planejada antes de qualquer 2ª página
   (rodadas intercaladas; diversidade antes de profundidade). Keywords
   são deduplicadas (case/espaço-insensível) e a mesma query nunca roda
   duas vezes no mesmo país/execução. Se há mais keywords que
   slots/país, uma janela rotativa persistida (`gvs_state`, cursor por
   perfil) cobre o conjunto ao longo das execuções sem repetir keyword
   antes de cobrir todas; a rotação só avança se algum país foi varrido.
   Por país-alvo e keyword: `search.list` oficial com
   `publishedAfter=agora-90d`, `regionCode=<país-alvo>`,
   `relevanceLanguage=en`, `order=viewCount`, teto de candidatos
   300/país (6 keywords x 50). Trade-off: 50 candidatos/keyword/país
   (sem 2ª página no default) em troca de cobertura de subnichos;
   `videos.list` fica em até ~18 unidades/execução, dentro do orçamento.
2. `videos.list` (lotes de 50) para `statistics/contentDetails/snippet`.
3. Filtro duro local: janela, views `>1M`, compatibilidade de nicho
   (keyword/nicho/subnicho em título/descrição/tags, sem termos
   excluídos) e idioma declarado quando presente.
4. Score de potencial editorial explicável (0–100): views (log) 40 +
   velocidade proxy views/dia 30 + engajamento 15 + recência 10 +
   match de nicho 5, com teto de sanidade de engajamento (abaixo);
   componentes persistidos, incluindo `engagement_sanity_penalty`
   (<=0), somando o score final. Não é Audience Demand.
5. Proveniência registrada: país-**alvo** da busca (a API não fornece
   país de origem; `regionCode` = pode ser assistido naquele país),
   idioma declarado, canal de origem (id/nome), datas, views/likes/
   comentários, duração, URL, query usada e timestamp de coleta.
6. País sem elegíveis gera registro explícito de ausência (país, janela,
   limiar, queries, candidatos avaliados, motivo) **sem baixar o limiar**.

Sem scraping, sem download de vídeo/transcrição de terceiros.

## Correção score/keywords (2026-12-12, pós-1ª execução live)

A 1ª execução live revelou dois problemas: (1) a query `AI business`
rodava duas vezes por país — a 1ª keyword consumia as 2 páginas e o
teto de 100 candidatos, e as demais keywords nunca rodavam; (2) o score
premiava views/velocidade e quase ignorava engajamento, ranqueando alto
vídeos com engajamento quase zero (provável view promovida/comprada).

### Sanidade de engajamento

Faixas calibradas nos dados reais da execução (legítimos com
likes/views de ~0,8–1,7%: Mark Tilbury 1,58% e 1,71%, Jay E 1,09%;
suspeitos com <=0,011%: 10,5M views/1.173 likes, 1,67M/1 like,
2,69M/121 likes):

| likes/views | Classificação | Efeito |
|---|---|---|
| `< 0,1%` | forte — `suspicious_low_engagement` | teto de score 35 (30 se duração <=60s) |
| `0,1–0,3%` | moderado — `low_engagement` | teto de score 55 |
| `>= 0,3%` | ok | sem ajuste |

- Vídeo anômalo **continua elegível** (filtro duro 90d/>1M intacto), mas
  é sinalizado (`engagement_flag`, motivo e ratios persistidos e
  visíveis no painel/JSON) e rebaixado pelo teto — nunca excluído ou
  apagado silenciosamente.
- Comentários quase zero (`comments/views < 0,01%`; legítimos
  observados >=0,03%) corroboram: faixa moderada sobe para forte.
  Comentários null/desativados sozinhos não condenam.
- Likes ocultos/ausentes = sanidade desconhecida: sem flag, sem
  penalidade, sem inventar zero. Likes=0 com >1M views é evidência.
  Estatística malformada (negativa, bool, NaN) também é desconhecido,
  nunca evidência nem componente negativo de score.
- Comentários altos (`comments/views >= 0,1%`) atenuam: vídeo polêmico
  legítimo com poucos likes e muita conversa não é esmagado — faixa
  moderada é limpa e forte cai para moderada. View comprada não gera
  conversa (suspeitos observados <=0,0009% comments/views).
- Duração curta só reforça o motivo de um sinal existente; Short com
  engajamento normal não é punido.
- `--rescore` reaplica a sanidade sobre os componentes base já
  persistidos, sem chamada à API (quota zero); snapshots históricos
  são preservados como coletados.

### Keywords diversas

Default v2 com 6 keywords primárias diversas (acima), alocação
6 keywords x 3 países x 1 página = 18 buscas (orçamento da execução,
teto diário 30 intacto), dedup de keywords (case/espaço/acento),
rotação persistida quando há mais keywords que slots/país (só avança
com todos os países varridos sem erro; falha parcial não pula keyword)
e proveniência pela 1ª keyword que
encontrou o vídeo (achado por duas keywords não duplica). O seed
atualiza o perfil US salvo somente se ele ainda for exatamente o
default antigo v1; customização nunca é sobrescrita.

## Quota, cache e retenção

- Ledger persistente `gvs_quota_ledger` por dia (reset meia-noite
  America/Los_Angeles) e método; pré-checagem + reserva serializada por
  linha-lock do dia antes de cada chamada (execuções concorrentes não
  furam o teto diário); retries só em erro transitório (429/5xx/rede),
  contando quota; `quotaExceeded`/auth param a execução sem retry.
  Erro parcial de um país não derruba os demais (status `partial`);
  país não executado é registrado como tal, nunca como ausência.
- Cache de respostas `gvs_api_cache` (TTL default 6h, chave sem a API
  key e sem `publishedAfter`); cache hit não consome quota.
- Retenção 30 dias (política YouTube): `purge_expired` remove
  metadados/snapshots/resultados por país vencidos e cache vencido;
  roda no início de cada execução live e via `--purge-expired`. O
  ranking também filtra metadado vencido mesmo sem expurgo. Runs e
  ledger de quota (agregados) permanecem.
- Perfil validado (`MonitoringProfile.validate`): config não consegue
  baixar as regras duras (janela >90d, limiar <1.000.000, >20
  elegíveis/país, teto diário de busca >100, retenção >30d são
  recusados). Perfil inativo não coleta sem opt-in explícito.
  `--seed-profiles` semeia defaults sem sobrescrever customizações —
  única exceção: perfil US ainda idêntico ao default antigo v1 (nunca
  customizado) é atualizado para o default v2.
- Dry-run usa fixtures e **não grava** vídeos/ausências/perfil nem
  expurga dados reais; só registra a execução (`mode=dry_run`), que o
  painel ignora. Fixture nunca aparece no ranking.

## Banco de dados

Tabelas novas aditivas `gvs_profiles`, `gvs_runs`,
`gvs_country_results`, `gvs_videos`, `gvs_snapshots`,
`gvs_quota_ledger`, `gvs_api_cache`, `gvs_state` (índices + uniques de
idempotência). Migration reversível: `upgrade(engine)` /
`downgrade(engine)` em `global_viral_scout.py`, ligadas ao
`migrate_db.migrate()/downgrade()` existentes. Nenhuma tabela existente
é alterada. Reprocessar o mesmo vídeo não duplica (unique
perfil+vídeo+país-alvo); cada execução grava snapshot de métricas.

## Como rodar

```bash
# Dry-run com fixtures sintéticas (sem chave, sem gastar quota,
# sem tocar o ledger real):
python -m cloud_hub.global_viral_scout --dry-run --seed-profiles

# Painel em JSON (somente leitura):
python -m cloud_hub.global_viral_scout --panel-json

# Expurgo de retenção:
python -m cloud_hub.global_viral_scout --purge-expired

# Live (usa DATABASE_URL do ambiente ou --db-url; exige YOUTUBE_API_KEY):
# ATENÇÃO: --seed-profiles sozinho já dispara a execução live na sequência.
python -m cloud_hub.global_viral_scout --seed-profiles

# Reavaliar score/flag dos vídeos já coletados SEM API/quota (aplica a
# correção de sanidade ao ranking atual; --seed-profiles aqui só atualiza
# o default antigo, NÃO dispara live porque --rescore retorna antes):
python -m cloud_hub.global_viral_scout --seed-profiles --rescore
python -m cloud_hub.global_viral_scout --panel-json
```

Leitura pública via API key **não exige OAuth** nem reautorização dos
canais; OAuth só é necessário para publicar/analytics dos canais
próprios. Variáveis: `YOUTUBE_API_KEY` e `DATABASE_URL` já existem no
`.env.example`; nenhuma variável nova foi necessária.

## Testes

`tests/unit/test_global_viral_scout.py` — cenários obrigatórios 1–5, 13,
14, bordas (1.000.000 exato, 90 dias exatos), quota (orçamento não
chama API, teto diário, `quotaExceeded`, auth, retry contando quota,
concorrência no ledger), paginação/tetos duros, migration up/down,
retenção 30d, dry-run sem quota real e sem poluir ranking/painel,
validação de perfil, payload malformado, cache entre execuções, erro
parcial por país e escape XSS do template. Correção 2026-12-12: os 6
exemplos reais da 1ª execução live (legítimos acima dos suspeitos),
bordas das faixas de likes/views, likes ausentes, comentários null,
Short legítimo, dedup/alocação/rotação de keywords dentro de 18 buscas,
seed atualizando default antigo sem tocar customização, rescore sem API
e migration de colunas em banco antigo. Fixtures sintéticas; nenhuma
chamada real nos testes.

## Critério de aceite

Nenhum inelegível no ranking; quota nunca excedida; ausência registrada
sem baixar limiar; idempotência; zero regressão no pipeline existente;
modo sombra sem produção/publicação automática.

## Pendências de Derik

1. Países US/GB/CA, keywords e chave confirmados em 11/12/2026; 1ª
   execução live feita em 12/12/2026 (6 buscas; elegíveis US 13/GB 15/
   CA 14, quase os mesmos vídeos nos 3 países).
2. Após o merge da correção score/keywords: `git pull` local e
   `python -m cloud_hub.global_viral_scout --seed-profiles --rescore`
   (quota zero) para o ranking atual refletir flag/teto; a próxima
   execução live já usa as keywords diversas.
3. Sprint 5 (futuro): teto de custo e modelos preferidos do OpenRouter/
   Ollama. Reautorização OAuth dos canais segue necessária só para
   publicação/analytics, não para este Scout.

## Sprint 2 (thumbnail_url)

O Scout passou a persistir `thumbnail_url` (maior resolução de
`snippet.thumbnails`) para a análise visual da Sprint 2 — ver
`docs/viral-content-intelligence-sprint2.md`. Registros antigos sem URL
usam backfill via `videos.list` contando quota, ou fallback documentado
para a CDN pública. A imagem de terceiro é referência privada de análise:
nunca publicar nem copiar.
