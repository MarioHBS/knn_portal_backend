#!/usr/bin/env python3
"""Restaura um backup verificado no Firestore (``(default)`` ou, com porta, produção).

É o caminho de reversão do ``reseed_ids.py`` e do ``promote_dev_to_production.py``.
Dry-run por padrão: mostra, por coleção do backup, quantos documentos seriam
apagados e recriados. Com ``--apply`` apaga as coleções que estão no backup e
regrava os documentos como estavam. Não toca no Auth nem no Storage.

- ``(default)``: backup verificado e recente (24 h), confirmação do nome do banco.
- ``knn-benefits`` (produção, stage 010): exige TAMBÉM ``--allow-production``; o
  backup tem de ser do mesmo banco e ter manifesto verificado, mas a idade de 24 h
  NÃO vale (é a volta de uma virada já feita). A volta desfaz a promoção por
  inteiro: além de regravar as coleções do manifesto, ESVAZIA as coleções que a
  promoção toca e que não estão no backup (o manifesto só traz as não vazias).
  Coleções que a promoção preserva (``courses``, ``partners_to_fix``...) só são
  tocadas se o manifesto as contiver.

Uso: ``python scripts/migration/restore_firestore.py --backup <pasta>``
(adicione ``--apply --confirm-database "(default)"`` para executar; em produção:
``--database knn-benefits --allow-production --apply --confirm-database knn-benefits``).
"""

import argparse
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).parents[2]))
sys.path.append(str(Path(__file__).parent))

from backup_firestore import (  # noqa: E402
    BackupError,
    verify_backup,
    verify_recent_backup,
)
from id_tools import (  # noqa: E402
    DEV_DATABASE,
    PRODUCTION_DATABASE,
    DatabaseIdentityError,
    check_database_identity,
    load_json,
    reject_shell_database_override,
)
from promote_dev_to_production import (  # noqa: E402
    CLEARED_COLLECTIONS,
    REPLACED_COLLECTIONS,
)
from reseed_ids import (  # noqa: E402
    ReseedRefused,
    _delete_collection,
    check_apply_preconditions,
    require_dev_database,
)

PROMOTION_COLLECTIONS = tuple(REPLACED_COLLECTIONS) + tuple(CLEARED_COLLECTIONS)


def _restore_value(database: Any, value: Any) -> Any:
    """Reconstrói referências de documento gravadas como ``__reference_path__``."""
    if isinstance(value, dict):
        if set(value) == {"__reference_path__"}:
            return database.document(value["__reference_path__"])
        return {k: _restore_value(database, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_restore_value(database, v) for v in value]
    return value


def _manifest(folder: Path, database_name: str) -> dict[str, Any]:
    """Manifesto verificado. Em produção a idade do backup não é exigida."""
    if database_name == PRODUCTION_DATABASE:
        manifest = verify_backup(folder)
        if manifest["database"] != database_name:
            raise BackupError(
                f"O backup é do banco {manifest['database']!r}, não de {database_name!r}"
            )
        return manifest
    return verify_recent_backup(folder, database_name)


def collections_to_empty(database_name: str, manifest: dict[str, Any]) -> list[str]:
    """Coleções que a volta esvazia sem regravar (só em produção)."""
    if database_name != PRODUCTION_DATABASE:
        return []
    return [c for c in PROMOTION_COLLECTIONS if c not in manifest["collections"]]


def plan_restore(folder: Path, database_name: str) -> dict[str, Any]:
    manifest = _manifest(folder, database_name)
    return {
        "restore": {n: info["count"] for n, info in manifest["collections"].items()},
        "empty": collections_to_empty(database_name, manifest),
    }


def restore_backup(
    database: Any, folder: Path, database_name: str = DEV_DATABASE
) -> Counter:
    """Apaga as coleções do backup (e, em produção, as da promoção) e regrava."""
    manifest = _manifest(folder, database_name)
    result: Counter = Counter()
    for name in collections_to_empty(database_name, manifest):
        result[f"esvaziados:{name}"] = _delete_collection(database, name)
    for name, info in manifest["collections"].items():
        _delete_collection(database, name)
        documents = load_json((folder / info["file"]).read_text(encoding="utf-8"))
        for doc_id, data in documents.items():
            database.collection(name).document(doc_id).set(
                _restore_value(database, data)
            )
            result[f"restaurados:{name}"] += 1
    return result


def check_restore_preconditions(
    *,
    database_name: str,
    backup_folder: Path | None,
    confirm_database: str | None,
    allow_production: bool = False,
) -> None:
    """Todas as exigências do ``--apply``; levanta ReseedRefused se faltar alguma."""
    if database_name == PRODUCTION_DATABASE:
        if not allow_production:
            raise ReseedRefused("Restaurar produção exige --allow-production")
        if backup_folder is None:
            raise ReseedRefused(
                "--apply exige --backup com a pasta de um backup verificado"
            )
        try:
            _manifest(Path(backup_folder), database_name)
        except (BackupError, FileNotFoundError, KeyError, ValueError) as exc:
            raise ReseedRefused(f"Backup não aceito: {exc}") from exc
        if confirm_database != database_name:
            raise ReseedRefused(
                "Confirmação ausente: digite o nome do banco para continuar "
                f"({database_name!r})."
            )
        return
    check_apply_preconditions(
        database_name=database_name,
        backup_folder=backup_folder,
        confirm_database=confirm_database,
    )


def _require_allowed_database(database_name: str, allow_production: bool) -> None:
    if database_name == PRODUCTION_DATABASE:
        if not allow_production:
            raise ReseedRefused("Restaurar produção exige --allow-production")
        return
    require_dev_database(database_name)


def main() -> int:
    from id_tools import open_database

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=DEV_DATABASE)
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--allow-production", action="store_true")
    parser.add_argument("--confirm-database")
    args = parser.parse_args()
    try:
        _require_allowed_database(args.database, args.allow_production)
        if args.database == PRODUCTION_DATABASE:
            reject_shell_database_override()
        plan = plan_restore(args.backup, args.database)
        print(f"restauraria (apagando antes): {plan['restore']}")
        if plan["empty"]:
            print(f"esvaziaria (ausentes do backup): {plan['empty']}")
        if not args.apply:
            print("dry-run: nada foi escrito")
            return 0
        confirm = (
            args.confirm_database
            or input(
                f"Digite o nome do banco ({args.database}) para confirmar: "
            ).strip()
        )
        check_restore_preconditions(
            database_name=args.database,
            backup_folder=args.backup,
            confirm_database=confirm,
            allow_production=args.allow_production,
        )
        database = open_database(args.database)
        check_database_identity(database, args.database)
        print(
            "RESTAURADO: "
            f"{dict(restore_backup(database, args.backup, args.database))}"
        )
        return 0
    except (ReseedRefused, DatabaseIdentityError, BackupError) as exc:
        print(f"RECUSADO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
