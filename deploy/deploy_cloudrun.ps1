# Deploy do backend no Cloud Run por Cloud Build (sem Docker local) - stage 010.
#
# Cria uma NOVA REVISÃO do serviço portal-beneficios-api SEM TRÁFEGO, com a tag
# "candidate" (URL própria). Não troca o tráfego: veja deploy/README.md para o
# E2E na candidata, a troca (update-traffic --to-revisions) e a volta.
#
# Executar de knn_portal_journey_club_backend/. Nenhum segredo, string de conexão
# ou sal passa por aqui; --update-env-vars preserva as variáveis que já existem
# no serviço (nunca use --set-env-vars: ele substitui todas).
$ErrorActionPreference = "Stop"

$ProjectId = "knn-benefits"
$ServiceName = "portal-beneficios-api"
$Region = "us-central1"
$CandidateTag = "candidate"
$CorsPreviewScope = "mariohbs-projects"

gcloud auth print-access-token *> $null
if ($LASTEXITCODE -ne 0) { throw "gcloud não autenticado. Execute 'gcloud auth login' primeiro." }

# 1. O upload não pode levar segredo, dado pessoal nem o histórico do Git.
Write-Host "Conferindo a lista de arquivos que seriam enviados..."
$uploadList = (gcloud meta list-files-for-upload . ) | ForEach-Object { $_ -replace '\', '/' }
$forbiddenPattern = '(^|/)(\.git|\.idea|\.vscode|\.trae|\.pytest_cache|\.ruff_cache|\.venv|credentials|data)(/|$)|(^|/)\.env(\.|$)'
$forbidden = $uploadList | Where-Object { $_ -match $forbiddenPattern -and $_ -notmatch '\.env\.example$' }
if ($forbidden) {
    $forbidden | Select-Object -First 5 | ForEach-Object { Write-Host $_ -ForegroundColor Red }
    throw "O upload incluiria arquivos proibidos (confira o .gcloudignore)."
}
foreach ($required in @("Dockerfile", "requirements.txt", "src/main.py")) {
    if ($uploadList -notcontains $required) { throw "$required não está no upload." }
}
Write-Host "Upload conferido: $($uploadList.Count) arquivos."

# 2. Nova revisão sem tráfego, com a tag candidate.
gcloud run deploy $ServiceName `
    --project $ProjectId `
    --region $Region `
    --source . `
    --no-traffic `
    --tag $CandidateTag `
    --update-env-vars "ENVIRONMENT=production,CORS_VERCEL_PREVIEW_SCOPE=$CorsPreviewScope"
if ($LASTEXITCODE -ne 0) { throw "gcloud run deploy falhou." }

Write-Host ""
Write-Host "Revisões e tráfego atuais:"
gcloud run services describe $ServiceName --project $ProjectId --region $Region --format='value(status.traffic)'
Write-Host "A candidata está SEM tráfego. Próximos passos em deploy/README.md."
