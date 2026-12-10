# Migração de IDs (stage 005)

Scripts para limpar e repovoar um banco Firestore com os IDs novos (opacos,
aleatórios e imutáveis: `STD_`, `EMP_`, `PTN_` ou `BNF_` mais 12 caracteres) e
para conferir o resultado. Rodar a partir da raiz do backend, com o `.venv`.

Nenhum script imprime valor de campo, e-mail ou UID: só contagens, formas de ID
e IDs truncados. Os backups em `data/backups/` contêm dados pessoais de teste e
são ignorados pelo Git.

## O que é compartilhado com produção

O projeto Firebase `knn-benefits` é um só para dev e produção. Por isso:

- o **Firebase Auth** é compartilhado: nenhum script daqui escreve nele;
- o **bucket de Storage** é compartilhado: logos são **copiados** para os nomes
  novos e os nomes antigos **nunca** são apagados por estes scripts;
- o Firestore tem dois bancos: `(default)` (dev) e `knn-benefits` (produção).
  Os scripts da stage 005 (abaixo) só **escrevem** em `(default)`. Os da virada de produção
  (stage 010) escrevem em `knn-benefits` só com `--apply` e as confirmações de cada um.

## Scripts

| Script | O que faz | Escreve? |
| --- | --- | --- |
| `survey_firestore_readonly.py` | Contagens por coleção, formas de ID, campos e tenants | não |
| `verify_id_integrity.py` | Formato dos IDs, órfãos, chaves de unicidade; sai com código 1 se houver problema | não |
| `backup_firestore.py` | Exporta todas as coleções com `manifest.json` (contagens e SHA-256) e relê para conferir | só em `data/backups/` |
| `reseed_ids.py` | Plano (padrão) ou aplicação da limpeza e do repovoamento em `(default)` | só com `--apply` |
| `restore_firestore.py` | Restaura um backup verificado em `(default)` (dry-run por padrão) | só com `--apply` |

## Repovoar o dev (`(default)`)

```bash
python scripts/migration/survey_firestore_readonly.py --database "(default)"
python scripts/migration/backup_firestore.py --database "(default)"
python scripts/migration/reseed_ids.py --database "(default)"
```

O último comando só mostra o plano e grava `data/backups/plans/reseed-plan-<data>.json`.
Revise as contagens e os avisos. Para executar:

```bash
python scripts/migration/reseed_ids.py --database "(default)" --apply \
  --backup data/backups/<pasta-do-backup> --confirm-database "(default)"
python scripts/migration/verify_id_integrity.py --database "(default)"
```

Exigências do `--apply`: backup verificado, do mesmo banco e com menos de 24 h;
confirmação do nome do banco; banco `(default)`. Para copiar os logos acrescente
`--confirm-copy-logos`. Para voltar atrás: `restore_firestore.py --backup <pasta> --apply
--confirm-database "(default)"`.

O que o `--apply` faz: apaga `students`, `employees`, `partners`, `benefits`,
`students_fav`, `validation_codes`, `partner_benefits_index` e `unique_keys`;
recria alunos e funcionários (os documentos atuais, reidentificados) e parceiros
e benefícios (a partir de um snapshot de leitura do `knn-benefits`); preserva
`courses`, `tenants` e `users` (nos usuários que não são admin só remove o campo
`entity_id`); recalcula os totais de `metadata`. Registros com e-mail ou CNPJ
repetido no tenant não são semeados e aparecem no relatório (só contagens).

## Virada de produção (executada na stage 010, 2026-11-16 a 2026-12-10)

A produção **não** foi repovoada com `reseed_ids.py`: recebeu por cópia o dev já validado.
Ordem usada, cada escrita com confirmação do responsável:

1. `backup_firestore.py --database knn-benefits` (backup verificado).
2. Deploy da revisão candidata sem tráfego (`deploy/README.md`) e índices compostos do dev.
3. `promote_dev_to_production.py` (dry-run, depois `--apply`) e `verify_id_integrity.py`.
4. `link_auth_claims.py` (liga contas do Auth às entidades por e-mail; `--grant-employee-role`
   dá o papel a uma conta sem papel).
5. E2E na candidata, troca de tráfego, preview da Vercel e validação dos quatro perfis.
6. `promote_courses.py`: os cursos preservados estavam no formato antigo e derrubavam
   `GET /v1/courses/`.

**Voltar atrás** (dry-run primeiro, depois `--apply`): tráfego para a revisão
`portal-beneficios-api-00003-zfp` (`deploy/README.md`); `restore_firestore.py --database
knn-benefits --allow-production --confirm-database knn-benefits --backup
data/backups/knn-benefits-20261116T142219Z`; `link_auth_claims.py --restore
data/backups/auth-claims-<data>.json` (dois arquivos, do mais novo para o mais antigo).
Voltar só o código não devolve os dados.
