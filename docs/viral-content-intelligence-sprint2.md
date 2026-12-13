# Viral Content Intelligence — Sprint 2 (modo sombra)

Aprovada por Derik em 12/12/2026. Analisa título e thumbnail do vídeo
viral **legítimo** de maior score do Global Viral Scout, remodela a
estratégia visual para um conteúdo novo e gera o pacote manual de prompt.
**Modo sombra:** não produz vídeo, não publica e nenhuma thumbnail vira
oficial sem aprovação de Derik (`pending_derik`).

## Arquitetura / contratos

- Módulo: `cloud_hub/viral_content_intelligence.py`, ancorado no Scout
  (`cloud_hub/global_viral_scout.py`, mesmo banco/quota ledger/painel).
  Nenhuma arquitetura nova; pipeline aprovado intocado.
- Seleção: elegível (`>1M` views/90d, filtro duro da Sprint 1) **sem**
  flag `suspicious_low_engagement`, maior score; `--video-id` escolhe um
  específico elegível legítimo. Só suspeitos/nenhum → bloqueia com motivo.
- Thumbnail: o Scout agora persiste `thumbnail_url` de
  `snippet.thumbnails` (maior resolução). Registro antigo sem URL:
  backfill via `videos.list` (1 unidade, contada no ledger do Scout) ou,
  sem chave, fallback documentado para a CDN pública
  `i.ytimg.com/vi/<id>/maxresdefault.jpg`. Download com allowlist de hosts
  do YouTube (`i.ytimg.com`, `i1`–`i4.ytimg.com`, `img.youtube.com`), só
  https, redirect validado salto a salto, limite de 2 MB, content-type de
  imagem e validação Pillow (anti-SSRF).
- Título: análise determinística (padrão, curiosity gap, promessa,
  números, urgência, emoção, contraste, clareza, compatibilidade
  título×thumbnail) + 5–10 sugestões originais. Enriquecimento LLM opcional
  (`VCI_LLM_TITLE_ENRICHMENT=1`), dentro dos mesmos tetos.
- Thumbnail (visão): composição, personagens, expressão, contraste, cores,
  tipografia, elementos, hierarquia, texto principal (OCR do modelo;
  `null` se ilegível — nunca inventado), curiosidade, foco e relação com o
  título. Sem provedor disponível: análise **parcial honesta** só com
  metadados Pillow (dimensões, cores dominantes, contraste), marcada
  `partial=true`.
- Roteiro/cenas de terceiros: **indisponível sem autorização** (ToS,
  diagnóstico §8.3). Nada de baixar vídeo/transcrição; só metadados
  públicos já coletados.
- Geração: variantes A/B/C originais 1280×720 (composição/pessoa/texto
  próprios; proibido rosto/logo/marca/texto do original), texto curto exato
  e gate de legibilidade em redução (320×180 e 168×94: contraste +
  densidade de bordas; métrica simples, não OCR). Default Pillow offline;
  imagem externa (OpenRouter/HF via designer existente) só com
  `VCI_IMAGE_PROVIDER=openrouter|hf` **e** `VCI_MAX_IMAGE_CALLS_PER_RUN>0`.
- Persistência: `vci_analyses` aditiva/reversível (migration ligada ao
  `migrate_db`), idempotente por perfil+vídeo+brief+modo (reanalisar não
  regasta provedor sem `--force`), retenção 30 dias dos metadados
  (`--purge-expired`; o pacote local não é apagado). Painel somente leitura
  admin em `GET /viral-content-intelligence`.

## Provedores, envs e tetos (só nomes; chaves nunca no código/log)

| Variável | Default | Papel |
|---|---|---|
| `VCI_VISION_PROVIDERS` | `ollama,openrouter` | ordem de fallback da visão |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama local (existente) |
| `OLLAMA_MODEL_VISION` | `llava` | modelo de visão local configurável |
| `VCI_OLLAMA_TIMEOUT_SECONDS` | `300` | timeout Ollama (120 estourou com llava frio) |
| `OPENROUTER_API_KEY` | — (existente) | chave OpenRouter |
| `OPENROUTER_VISION_MODEL` | `google/gemini-2.0-flash-001` | modelo de visão OpenRouter |
| `VCI_VISION_MAX_CALLS_PER_RUN` | `2` | teto total de chamadas de visão/execução |
| `VCI_OPENROUTER_MAX_CALLS_PER_RUN` | `0` | teto pago: 0 = desligado |
| `VCI_IMAGE_PROVIDER` | `pillow` | `pillow` \| `openrouter` \| `hf` |
| `VCI_MAX_IMAGE_CALLS_PER_RUN` | `0` | teto de imagem externa: 0 = desligado |
| `VCI_LLM_TITLE_ENRICHMENT` | `0` | sugestões de título via LLM |
| `VCI_PACKAGE_DIR` | `thumbnails` | base dos pacotes manuais |

Health check antes de chamar (Ollama: `/api/tags` + modelo instalado;
OpenRouter: teto > 0 + chave presente, sem gastar chamada), timeout,
logging sem segredo. Timeout NÃO é retentado (repetir a chamada longa
consumia o teto inteiro com modelo frio — bug real 2026-12-12); erro de
conexão/5xx tem 1 retry contando no teto. O modelo recebe cópia reduzida
da thumbnail (máx. 896px no maior lado, JPEG q85; texto grande de
thumbnail continua legível e a inferência em laptop fica bem mais
rápida) — `referencia_original.jpg` fica intacta em resolução cheia.
A paleta dominante dos prompts é a MEDIDA pelo Pillow; cores devolvidas
pelo modelo são validadas/deduplicadas e guardadas em
`model_dominant_colors` (modelo já devolveu `#FFC0C0` repetido 3x).
Assinatura ChatGPT não é API e não é automatizada. O Provider Manager
completo é a Sprint 5.

## Conexão com o banco (bug real 2026-12-13)

A análise dura minutos (Ollama) entre leituras e o persist final; a
conexão devolvida ao pool ficava idle e o Postgres/proxy a fechava —
o persist estourava `SSL connection has been closed unexpectedly` com a
análise boa já pronta e o pacote em disco. Correções: engine
compartilhada Scout/VCI com `pool_pre_ping=True` + `pool_recycle=300`
no Postgres (mesmo padrão do `cloud_hub/main.py`; SQLite sem args de
pool), nenhuma conexão/transação aberta durante download/provedor/
geração, persist com retry limitado em conexão stale (descarta o pool,
conexão nova, sem rechamar provedor/quota) e erro claro sem traceback
se o banco continuar fora.

Recuperação sem custo: se o pacote foi gerado mas o banco não
atualizou, reidrate a partir do pacote (sem provedor, sem quota;
também corrige paleta/prompts do pacote localmente):

```powershell
python -m cloud_hub.viral_content_intelligence --persist-package "thumbnails\<video_id>__<slug>"
```

A reidratação trata o `prompt.json` como dado não confiável: valida
tipos/tamanho, recusa symlink em qualquer componente do caminho,
recalcula o hash do brief, só aceita URL do YouTube e preserva a
aprovação anterior (inclusive o marcador `APROVADA.txt`). Rode na
sessão com `DATABASE_URL` carregada do `.env`; sem isso ela grava no
SQLite local padrão, não no banco do Scout.

## Pacote manual (obrigatório)

`thumbnails/<video_id_referencia>__<slug>/` (fora do git — `.gitignore`):

- `referencia_original.jpg` — thumbnail baixada (referência privada de
  estratégia; **não publicar**);
- `analise.md` — estratégia identificada e melhorias aplicadas;
- `prompt.md` — prompt pronto para colar em outra IA (ChatGPT, Gemini,
  Google Flow) anexando a referência: descrição da nova thumbnail, texto
  exato, 1280×720, área segura, negative prompt anti-cópia, variantes A/B/C;
- `prompt.json` — estruturado (referência, análise, prompts, texto,
  dimensões, provedor/modelo, score, URL de origem, datas);
- `geradas/variante_A.jpg|B|C` — variantes automáticas; após
  `--approve <id> --variant B`, surge `geradas/APROVADA.txt`.

## Como rodar (local, no PC de Derik)

```powershell
git pull
# 1) Sanidade sem rede/quota/custo (fixture):
python -m cloud_hub.viral_content_intelligence --dry-run
# 2) Análise real do topo legítimo (Ollama local se estiver rodando;
#    sem Ollama/OpenRouter, cai para análise parcial honesta):
python -m cloud_hub.viral_content_intelligence --brief-topic "AI business"
#    ou com brief completo:
python -m cloud_hub.viral_content_intelligence --brief-title "I Let AI Run My Business for 30 Days" --brief-topic "AI business" --brief-angle "experimento de 30 dias"
# 3) Se o banco falhou após gerar o pacote (recuperação custo zero):
python -m cloud_hub.viral_content_intelligence --persist-package "thumbnails\<video_id>__<slug>"
# 4) Listar / aprovar:
python -m cloud_hub.viral_content_intelligence --list
python -m cloud_hub.viral_content_intelligence --approve <ANALYSIS_ID> --variant A
```

O CLI lê variáveis de ambiente e não carrega o `.env` sozinho (mesmo
comportamento do Scout): carregue `YOUTUBE_API_KEY`/`DATABASE_URL` na
sessão se for usar backfill/banco externo. Sem brief, usa a sugestão de
título nº 1 marcada como rascunho. Reexecutar o mesmo brief devolve o
cache sem regastar provedor; `--force` reanalisa dentro dos tetos.

Para visão local de verdade: Ollama rodando + modelo de visão instalado
(ex.: `ollama pull llava`, ou ajuste `OLLAMA_MODEL_VISION` para o modelo
que você tiver). Para OpenRouter: defina
`VCI_OPENROUTER_MAX_CALLS_PER_RUN=1` (ou o teto que aceitar) — sem isso
ele não é chamado.

## Copyright / ToS

Remodelar estratégia, nunca reproduzir thumbnail, rosto, logo, marca ou
texto do criador original. A imagem de referência é material privado de
análise. Metadados da API seguem a retenção de 30 dias do Scout.

## Testes

`tests/unit/test_viral_content_intelligence.py` — seleção excluindo
suspeito, download allowlist/SSRF/tamanho/content-type/redirect, título +
sugestões sem copiar, visão Ollama/OpenRouter mockadas (sucesso, health,
timeout/retry, fallback, teto), parcial honesta sem provedor, variantes
A/B/C 1280×720 + legibilidade, pacote manual completo, idempotência sem
regastar, backfill contando quota, aprovação, migration up/down, dry-run
CLI e XSS do painel. Fixtures/mocks; nenhuma chamada real nos testes.

## Critério de aceite

Suspeito/inelegível nunca vira referência; download só de host oficial;
análise parcial nunca inventa elemento visual; variantes originais
1280×720 legíveis em redução; pacote manual completo; idempotência;
quota/custo dentro dos tetos; modo sombra sem produção/publicação.

## Pendências de Derik

1. Modelo de visão local instalado no Ollama? Qual (`OLLAMA_MODEL_VISION`)?
2. Teto OpenRouter aceitável (`VCI_OPENROUTER_MAX_CALLS_PER_RUN`) ou
   manter desligado e só usar o pacote manual quando não gostar?
3. Aprovar a thumbnail gerada (variante) após a primeira análise real.

## Correções do code review (PR #13)

- Tetos contam **tentativas HTTP reais**: retry de visão e fallback entre
  provedores consomem o mesmo orçamento; imagem externa é **uma** chamada
  por variante (sem cadeia de fallback paga do designer) e provedor
  injetado também respeita `VCI_MAX_IMAGE_CALLS_PER_RUN`.
- Variante externa reprovada no gate de legibilidade é descartada e o
  Pillow assume; `--approve` valida variante exata (A/B/C), existência do
  arquivo e legibilidade **antes** de gravar a aprovação. `--force`
  remove `APROVADA.txt` anterior (variantes novas voltam a
  `pending_derik`); retenção de 30d não apaga análise aprovada.
- Download recusa porta fora de 443 e imagem acima de 8,3 MP (bomba de
  descompressão); `video_id` fora do formato do YouTube é recusado
  (path do pacote); pacote via symlink é recusado.
- Título/brief são tratados como dado não confiável no prompt de visão e
  escapados no pacote markdown; sugestões quase-cópia do título viral
  (similaridade) são recusadas.
- Análises simultâneas do mesmo perfil são serializadas por lock no
  banco (`gvs_state`), sem gastar provedor/quota em dobro.
