#!/usr/bin/env python3
"""Restaura um backup verificado no Firestore de DESENVOLVIMENTO ``(default)``.

É o caminho de reversão do ``reseed_ids.py``. Dry-run por padrão: mostra, por
coleção do backup, quantos documentos seriam apagados e recriados. Com
``--apply`` apaga as coleções que estão no backup e regrava os documentos como
estavam. Mesmas recusas do ``reseed_ids.py``: só ``(default)``, backup verificado
e recente, confirmação do nome do banco. Não toca no Auth nem no Storage.

Uso: ``python scripts/migration/restore_firestore.py --backup <pasta>``
(adicione ``--apply --confirm-database "(default)"`` para executar).
"""

import argparse
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).parents[2]))
sys.path.append(str(Path(__file__).parent))

from backup_firestore import verify_recent_backup  # noqa: E402
from id_tools import DEV_DATABASE, load_json  # noqa: E402
from reseed_ids import (  # noqa: E402
    ReseedRefused,
    _delete_collection,
    check_apply_preconditions,
    require_dev_database,
)


def _restore_value(database: Any, value: Any) -> Any:
    """Reconstrói referências de documento gravadas como ``__reference_path__``."""
    if isinstance(value, dict):
        if set(value) == {"__reference_path__"}:
            return database.document(value["__reference_path__"])
        return {k: _restore_value(database, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_restore_value(database, v) for v in value]
    return value


def plan_restore(folder: Path, database_name: str) -> dict[str, int]:
    manifest = verify_recent_backup(folder, database_name)
    return {name: info["count"] for name, info in manifest["collections"].items()}


def restore_backup(database: Any, folder: Path) -> Counter:
    """Apaga as coleções do backup e regrava os documentos (``set``)."""
    manifest = verify_recent_backup(folder, DEV_DATABASE)
    result: Counter = Counter()
    for name, info in manifest["collections"].items():
        _delete_collection(database, name)
        documents = load_json((folder / info["file"]).read_text(encoding="utf-8"))
        for doc_id, data in documents.items():
            database.collection(name).document(doc_id).set(
                _restore_value(database, data)
            )
            result[f"restaurados:{name}"] += 1
    return result


def main() -> int:
    from id_tools import open_database

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=DEV_DATABASE)
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm-database")
    args = parser.parse_args()
    try:
        require_dev_database(args.database)
        print(
            f"restauraria (apagando antes): {plan_restore(args.backup, args.database)}"
        )
        if not args.apply:
            print("dry-run: nada foi escrito")
            return 0
        confirm = (
            args.confirm_database
            or input(
                f"Digite o nome do banco ({args.database}) para confirmar: "
            ).strip()
        )
        check_apply_preconditions(
            database_name=args.database,
            backup_folder=args.backup,
            confirm_database=confirm,
        )
        print(
            f"RESTAURADO: {dict(restore_backup(open_database(args.database), args.backup))}"
        )
        return 0
    except ReseedRefused as exc:
        print(f"RECUSADO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
