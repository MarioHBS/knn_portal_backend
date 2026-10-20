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
  Estes scripts só **escrevem** em `(default)`; o `knn-benefits` é apenas lido.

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

## Plano de virada de produção (a executar na `integracao-real-backend-frontend`)

Não executado na stage 005. O código novo **rejeita IDs do esquema antigo**
(`PartnerModel`, `validate_id_format`), e a produção ainda os tem: o backend novo
não pode ser implantado contra um banco com IDs legados. Ordem:

1. Backup verificado do `knn-benefits` (`backup_firestore.py --database knn-benefits`),
   listagem do Auth (contagens e claims) e listagem do Storage.
2. Decidir o tenant dos alunos e funcionários (hoje `knn-dev-tenant` no banco de
   produção, enquanto parceiros e benefícios usam `knn_ma_sjr_cohatrac`).
3. Criar na integração uma permissão explícita e separada para o banco de produção
   no `reseed_ids.py` (hoje ele recusa `knn-benefits` sem exceção), com
   confirmação nominal do responsável, e rodar `verify_id_integrity.py` até sair
   limpo.
4. Copiar os logos para os nomes novos (já previsto no script); apagar os nomes
   antigos só depois do deploy e da conferência, com confirmação nominal.
5. Reemitir as claims `entity_id` dos usuários (o `backfill_custom_claims.py` da
   stage 004 é o ponto de partida) e só então fazer o redeploy do backend junto
   do frontend novo.
