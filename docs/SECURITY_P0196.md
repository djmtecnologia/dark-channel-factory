# Segurança P0.19.6 — pendência do Derik (bloqueante p/ produção)

Segredos OAuth foram removidos do HEAD em 09/12/2026, mas seguem no
histórico git e indexados. Remoção não invalida nada.

## Ação exclusiva do Derik (não automatizável aqui)
1. Rotacionar client secrets OAuth dos 4 projetos Google (client_secret_1..4).
2. Revogar refresh tokens (token_en-US_secret_1..4, youtube_token.json).
3. Invalidar sessões de bot_profile/ e trocar senhas se houve vazamento.
4. Guardar novos segredos fora do repo (cofre/.env local não versionado).

## No código (esta sprint)
- .gitignore: *secret*.json, *token*.json, bot_profile/, .env*, *.wav
- .gitleaks.toml + workflow .github/workflows/gitleaks.yml (push/PR, histórico)
- requirements.lock: pin das versões mínimas declaradas; regenerar com
  pip-compile no ambiente Windows de produção antes de travar deploy.
- NOTA: .github/workflows/gitleaks.yml não subiu nesta sprint (403 da
  integração GitHub sem permissão de workflows). Criar manualmente ou
  conceder permissão; .gitleaks.toml já está no repo.
