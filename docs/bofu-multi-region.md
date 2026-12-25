# BoFu + monetização multi-região (dry-run)

Formatos: `comparison` (A vs B), `review`, `alternative`.
Regiões: en-US (USD), es-ES/fr-FR/de-DE (EUR), tom localizado.

## Config
`config/affiliates.json` — `default_product` + produtos com
`links`/`cta_hooks`/`disclosure` por região. Placeholder
`SEU_LINK_*` = pending: nunca publicado nem substituído por link
inventado. Link só entra se a ferramenta for apresentada no vídeo.
Make en-US já traz o link real cadastrado; demais regiões pending
até Derik cadastrar/passarem os links.

## Uso (sem publicar, sem render)
```powershell
python -m cloud_hub.bofu_engine --format comparison --region en-US --products semrush,make --affiliate make --output-file bofu-plan.json
```
Integração no plano de produção (opt-in, fluxo atual intacto sem env):
`OPP_BOFU_FORMAT=comparison`, `OPP_BOFU_PRODUCTS=semrush,make`,
`OPP_BOFU_AFFILIATE=make`, `OPP_BOFU_REGION=en-US` — o dry-run do
piloto passa a trazer `bofu` com roteiro, CTA narrada dedicada,
descrição/comentário fixado e plano de publicação.

## Regras
- Roteiro: valor, critérios iguais, vale/não vale, veredito
  condicional, próximo vídeo (retenção), sem promessa de renda.
- Preço só com evidência (fonte + data em `price_evidence`); sem
  evidência, linguagem condicional de conferir preço atual.
- Cena CTA dedicada narrada: link no comentário fixado + descrição
  (+ QR se houver lib), disclosure localizado.
- Prova de 60s antes do render cheio; vetagem fail-closed; mix,
  thumb e trilha preservados.

## Publicação / fixar comentário — NÃO executado nesta entrega
Só plano dry-run (`publish_plan`): upload via YouTube Data API v3
com OAuth do canal, descrição localizada, comentário via API e
fixar via fallback Playwright/manual auditado (a API não fixa
comentário). Execução real exige autorização explícita separada,
prova aprovada, vetagem ok e link configurado. Upload desligado
por padrão; nenhuma conta real é tocada aqui.
