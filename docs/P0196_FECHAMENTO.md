# P0.19.6 — fechamento (pendências sem o Derik)

## Visão real ligada
`agents/video_director/vision_classifier.py`: Gemini (`GEMINI_API_KEY`/
`GOOGLE_API_KEY`, modelo `DCF_VISION_MODEL`, padrão gemini-2.0-flash) ou
OpenAI (`OPENAI_API_KEY`, padrão gpt-4o-mini), via REST stdlib, sem SDK.
`DCF_VISION_PROVIDER=gemini|openai` força o provedor. O Quality Gate
pós-render usa `get_default_frame_classifier()` quando nenhum
classificador é injetado. Sem chave/erro de rede: fail-closed
(labels vazios, confiança 0 → cena rejeitada), nunca aprova por omissão.

## Piloto novo de validação
`scripts/pilot_visual_validation.py --self-test` (MP4 sintético, veto da
cena anacrônica, áudio só do MP4 final) e modo real
`--mp4 piloto.mp4 --scenes scenes.json` com a chave no ambiente.
Nada é publicado pelo piloto. Aceite humano do MP4 continua necessário
para fechar P0.19.6/P0.19.9.

## Segurança / raiz
- `.github/workflows/gitleaks.yml` corrigido (indentação/permissões/config).
  Se a integração GitHub não tiver permissão de workflows, criar o arquivo
  pela UI do GitHub colando este conteúdo.
- Raiz limpa de debug/scratch e WAVs de voz de referência/teste
  (privacidade + peso); `.gitignore` cobre os padrões.
- `requirements.lock` regenerado com pip-compile (ver cabeçalho do arquivo).

## Continua exclusivo do Derik (bloqueante p/ produção)
Rotacionar client secrets OAuth dos 4 projetos Google, revogar refresh
tokens e invalidar `bot_profile/` — segredos removidos do HEAD seguem no
histórico. Ver `docs/SECURITY_P0196.md`.
