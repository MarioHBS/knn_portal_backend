# KNN Portal Journey Club — Backend

API REST (FastAPI, Python 3.11+) do clube de benefícios da KNN. Alunos e funcionários consultam
parceiros e benefícios, geram códigos de validação e mantêm favoritos; parceiros resgatam os
códigos; administradores gerenciam entidades e acompanham métricas.

## Arquitetura

- **Persistência**: todo acesso passa por `src/db/unified_client.py` (`UnifiedDatabaseClient`).
  Firestore é o primário; PostgreSQL é contingência (`POSTGRES_ENABLED`), acionado por circuit
  breaker (`src/db/circuit_breaker.py`, limiar e timeout via `CIRCUIT_BREAKER_*`). Routers e
  services nunca chamam `firestore.py` ou `postgres.py` diretamente.
- **Multi-tenant**: toda operação recebe `tenant_id`, e os dados são marcados com ele. O tenant
  efetivo vem do claim `tenant` do ID token verificado; `X-Tenant-ID` é ignorado.
- **Multi-database Firestore**: `FIRESTORE_DATABASES_LIST` (padrão `["(default)", "knn-benefits"]`)
  e `CURRENT_FIRESTORE_DATABASE` em `src/config.py`. Confira qual está ativo ao depurar.
- **Configuração**: centralizada em `src/config.py`. Não leia variáveis de ambiente fora dele.
- **Logs**: structlog, com CPF mascarado. Rate limit com slowapi (100 req/min por padrão;
  `RATE_LIMIT_REDEEM` = `5/minute` no resgate).

### Autenticação (D-012)

Apenas Firebase ID token, verificado com `firebase_admin.auth.verify_id_token`. Não há JWT local,
JWKS nem `/users/login`, `/users/refresh` ou `/users/validate`.

- Cliente envia `Authorization: Bearer <firebase_id_token>`.
- Claims obrigatórios: `role` (`admin`, `employee`, `student`, `partner`) e `tenant`;
  `entity_id` é opcional para admin. Claim ausente ou inválido retorna 403, sem defaults.
- Rotas admin verificam revogação (`check_revoked=True`).
- `TESTING_MODE` é falso por padrão e é rejeitado em produção ou Cloud Run; no Cloud Run,
  `ENVIRONMENT` precisa ser explícito.

Contrato completo: `.sdd/stages/004-decisao-modelo-autenticacao/spec.md`.

### IDs

Gerados só pelo backend (`src/utils/id_generators.py`): `STD_<code>_<suffix>`,
`EMP_<code>_<suffix>`, `PTN_<code>_<suffix>`. O frontend não gera nem valida esses IDs.

## Endpoints

Prefixo `/v1`. Swagger em `/v1/docs`, ReDoc em `/v1/redoc`; especificação em `openapi.yaml`.

| Router | Prefixo | Consumidor |
| --- | --- | --- |
| `student.py` | `/student` | Parceiros, benefícios, códigos de validação, favoritos, perfil |
| `employee.py` | `/employee` | Equivalente ao aluno, para funcionários |
| `partner.py` | `/partner` | Resgate de códigos (`/redeem`) e relatórios |
| `admin*.py` | `/admin` | CRUD de benefícios, funcionários, parceiros e alunos; métricas |
| `courses.py` | `/courses` | Cursos |
| `users.py` | `/users` | `/me`, `/set-password` |
| `logos.py` | `/logos` | Logos de parceiros |
| `sync.py` | `/sync` | Sincronização de dados |

Um router novo só funciona depois de `include_router` em `src/main.py`. Hoje `exclude_benefit.py`
e `utils.py` existem mas **não estão ligados** (ver `.sdd/stages/001-auditoria-estado-atual/report.md`).

## Regras de negócio

- Código de validação: 6 dígitos numéricos, expira em 3 minutos, uso único.
- Só gera código quem tem matrícula ativa.
- Resgate limitado a 5 por minuto por IP.
- CPF validado e armazenado apenas como hash SHA-256 (`CPF_HASH_SALT`; CNPJ usa `CNPJ_HASH_SALT`).

## Setup

```bash
python -m venv .venv && .venv\Scripts\activate   # ou source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                              # preencha os valores
python scripts/run_server.py                      # ou: uvicorn src.main:app --reload
```

Principais variáveis do `.env` (lista completa em `.env.example`): `ENVIRONMENT`, `TESTING_MODE`,
`PORT`, `FIRESTORE_PROJECT`, `POSTGRES_ENABLED`, `POSTGRES_CONNECTION_STRING`,
`GOOGLE_APPLICATION_CREDENTIALS` (só local), `FIREBASE_STORAGE_BUCKET`, `CPF_HASH_SALT`,
`CNPJ_HASH_SALT`, `CIRCUIT_BREAKER_THRESHOLD`, `CIRCUIT_BREAKER_TIMEOUT`, `MODE`
(`normal` = Firestore primário, `degraded` = PostgreSQL primário) e `EMAIL_*`.

## Qualidade

```bash
ruff check .
ruff format .
pytest tests/                    # suíte completa
pytest tests/test_x.py::test_y -v
pytest -m "not slow"
pytest --cov=src                 # instale pytest-cov antes
```

A suíte tem falhas conhecidas (94 failed / 76 passed / 4 errors na última medição, com fixtures
antigas em `test_models_integration.py`). Detalhes em `.sdd/stages/003-limpeza-dados-infra/report.md`
— não assuma números de docs antigos.

## Deploy

Cloud Run, via scripts em `deploy/`: `deploy_cloudrun.sh`, `deploy_cloudrun.ps1` e
`deploy_cloudrun_no_docker.ps1`. Workflow de CI: `docs/GITHUB_ACTIONS_SETUP.md`.

## Scripts (`scripts/`)

Scripts ad hoc por finalidade: `development/` (seed, geração de dados e tokens de teste),
`maintenance/` (importações, limpeza de códigos expirados, reset do circuit breaker, criação de
admin), `migration/` (ajustes de schema/tenant/claims), `debug/` e `testing/`. Veja
[scripts/README.md](scripts/README.md). Vários alteram dados reais: confira o `FIRESTORE_DATABASE`
ativo antes de rodar.

## Referências

Uma boa parte de `docs/` é histórica e pode contradizer o código. Ordem de confiança: código,
`.sdd/constitution.md`, specs em `.sdd/stages/`, depois `docs/`. Úteis:
[MULTI_DATABASE_FIRESTORE.md](docs/MULTI_DATABASE_FIRESTORE.md),
[FIRESTORE_SECURITY_RULES_PRODUCTION.md](docs/FIRESTORE_SECURITY_RULES_PRODUCTION.md),
[METRICS_IMPLEMENTATION_GUIDE.md](docs/METRICS_IMPLEMENTATION_GUIDE.md).

> `credentials/` e `.env*` contêm segredos reais. Nunca imprima, comite ou copie o conteúdo.
