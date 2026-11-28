#!/bin/bash
# Deploy do backend no Cloud Run por Cloud Build (sem Docker local) - stage 010.
#
# Cria uma NOVA REVISÃO do serviço portal-beneficios-api SEM TRÁFEGO, com a tag
# "candidate" (URL própria). Não troca o tráfego: veja deploy/README.md para o
# E2E na candidata, a troca (update-traffic --to-revisions) e a volta.
#
# Executar de knn_portal_journey_club_backend/. Nenhum segredo, string de conexão
# ou sal passa por aqui; --update-env-vars preserva as variáveis que já existem
# no serviço (nunca use --set-env-vars: ele substitui todas).
set -euo pipefail

PROJECT_ID="knn-benefits"
SERVICE_NAME="portal-beneficios-api"
REGION="us-central1"
CANDIDATE_TAG="candidate"
CORS_PREVIEW_SCOPE="mariohbs-projects"

if ! gcloud auth print-access-token &>/dev/null; then
  echo "Erro: gcloud não autenticado. Execute 'gcloud auth login' primeiro." >&2
  exit 1
fi

# 1. O upload não pode levar segredo, dado pessoal nem o histórico do Git.
echo "Conferindo a lista de arquivos que seriam enviados..."
UPLOAD_LIST=$(gcloud meta list-files-for-upload . | sed 's#\\#/#g')
FORBIDDEN=$(echo "$UPLOAD_LIST" | grep -E '(^|/)(\.git|\.idea|\.vscode|\.trae|\.pytest_cache|\.ruff_cache|\.venv|credentials|data)(/|$)|(^|/)\.env(\.|$)' | grep -v '\.env\.example$' || true)
if [ -n "$FORBIDDEN" ]; then
  echo "Erro: o upload incluiria arquivos proibidos (confira o .gcloudignore):" >&2
  echo "$FORBIDDEN" | head -5 >&2
  exit 1
fi
for required in Dockerfile requirements.txt src/main.py; do
  echo "$UPLOAD_LIST" | grep -qx "$required" || { echo "Erro: $required não está no upload." >&2; exit 1; }
done
echo "Upload conferido: $(echo "$UPLOAD_LIST" | wc -l) arquivos."

# 2. Nova revisão sem tráfego, com a tag candidate.
gcloud run deploy "$SERVICE_NAME" \
  --project "$PROJECT_ID" \
  --region "$REGION" \
  --source . \
  --no-traffic \
  --tag "$CANDIDATE_TAG" \
  --update-env-vars "ENVIRONMENT=production,CORS_VERCEL_PREVIEW_SCOPE=${CORS_PREVIEW_SCOPE}"

echo
echo "Revisões e tráfego atuais:"
gcloud run services describe "$SERVICE_NAME" --project "$PROJECT_ID" --region "$REGION" \
  --format='value(status.traffic)'
echo "A candidata está SEM tráfego. Próximos passos em deploy/README.md."
