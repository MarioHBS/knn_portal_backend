# Deploy do backend (Cloud Run, por Cloud Build)

Serviço de produção: `portal-beneficios-api`, projeto `knn-benefits`, região
`us-central1`. Não há Docker nesta máquina: `gcloud run deploy --source` envia o
diretório ao Cloud Build, que constrói a imagem com o `Dockerfile` do backend.

> **Nunca** use `--set-env-vars` neste serviço: ele **substitui todas** as variáveis
> (perderia `CORS_VERCEL_PREVIEW_SCOPE` e `MODE`). Use sempre `--update-env-vars`.
> O workflow `.github/workflows/cd.yml` usa `--set-env-vars` e dispara a cada push na
> branch `master`; até ser corrigido (etapa `cicd-e-observabilidade`), **não faça push
> do backend em `master`**.

## 1. Criar a revisão candidata (sem tráfego)

De `knn_portal_journey_club_backend/`:

```bash
bash deploy/deploy_cloudrun.sh      # ou: pwsh deploy/deploy_cloudrun.ps1
```

O script confere a lista de upload (`gcloud meta list-files-for-upload .`, que respeita
o `.gcloudignore`): recusa se aparecer `.git/`, diretórios de IDE ou cache, `credentials/`,
`.env*` (exceto `.env.example`), `data/` ou `.venv`, e exige `Dockerfile`,
`requirements.txt` e `src/main.py`. Depois roda:

```text
gcloud run deploy portal-beneficios-api --project knn-benefits --region us-central1 \
  --source . --no-traffic --tag candidate \
  --update-env-vars ENVIRONMENT=production,CORS_VERCEL_PREVIEW_SCOPE=mariohbs-projects
```

A nova revisão nasce **sem tráfego**, com a tag `candidate` (URL própria, no formato
`https://candidate---portal-beneficios-api-<id>-uc.a.run.app`; confira com
`gcloud run services describe`). O tráfego continua na revisão anterior.

Valide pela URL da tag: `GET /v1/health` (200, `"environment":"production"`), o log da
revisão sem erro de partida, a sonda de CORS de `docs/deploy-frontend.md` e
`GET /v1/users/me` sem token (401/403).

## 2. E2E na candidata (antes de trocar o tráfego)

Com os dados promovidos, os índices criados e as claims emitidas
(`scripts/migration/README.md`), o responsável roda, com as credenciais só no ambiente
do terminal dele (nunca em arquivo):

```bash
E2E_ALLOW_REAL_AUTH=true FB_API_KEY=... \
E2E_ADMIN_EMAIL=... E2E_ADMIN_PASSWORD=... (idem EMPLOYEE, PARTNER, STUDENT) \
  python scripts/testing/e2e/id_token_auth_test.py \
  --api https://candidate---portal-beneficios-api-<id>-uc.a.run.app/v1
```

Esperado: `OK: 0 falha(s)`.

## 3. Trocar o tráfego

```bash
gcloud run services update-traffic portal-beneficios-api \
  --project knn-benefits --region us-central1 --to-revisions <revisão candidata>=100
```

Use `--to-revisions`, **não** `--to-latest` (que devolveria o serviço ao modo "última
revisão" e faria qualquer deploy futuro receber 100%). Confira com
`gcloud run services describe` que a candidata tem 100% e que `/v1/health` responde. A tag
`candidate` continua existindo depois da troca.

## 4. Voltar

Só o código:

```bash
gcloud run services update-traffic portal-beneficios-api \
  --project knn-benefits --region us-central1 --to-revisions portal-beneficios-api-00003-zfp=100
```

Isso **não** devolve os dados. A volta completa é este comando **mais**
`restore_firestore.py --database knn-benefits --allow-production ...` (sobre o backup
verificado feito antes da promoção) e `link_auth_claims.py --restore <arquivo>`. As
revisões `00001` a `00003` não são apagadas.

## Outros scripts

- `deploy_cloudrun_no_docker.ps1` mira o serviço `knn-portal-backend` (não é o serviço de
  produção da API) e fica só como registro.
