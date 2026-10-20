#!/usr/bin/env python3
"""Backup verificado de um banco Firestore (somente leitura no banco).

Exporta todas as coleções para ``data/backups/<banco>-<timestamp>/`` (um JSON por
coleção, mais ``manifest.json`` com contagens e SHA-256) e, ao final, RELÊ os
arquivos e confere contagens e hashes. O backup contém dados pessoais (de teste)
e é ignorado pelo Git.

Uso: ``python scripts/migration/backup_firestore.py --database "(default)"``
"""

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).parents[2]))
sys.path.append(str(Path(__file__).parent))

from id_tools import (  # noqa: E402
    BACKUP_ROOT,
    DEV_DATABASE,
    MAX_BACKUP_AGE,
    dump_json,
    sha256_file,
    utc_now,
)

MANIFEST = "manifest.json"


class BackupError(Exception):
    """O backup não existe, está velho ou não confere com o manifesto."""


def _folder_name(database_name: str, now: datetime) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]", "", database_name) or "default"
    return f"{safe}-{now.strftime('%Y%m%dT%H%M%SZ')}"


def backup_database(
    database: Any,
    database_name: str,
    destination_root: Path = BACKUP_ROOT,
    *,
    now: datetime | None = None,
) -> Path:
    """Exporta ``database`` e devolve a pasta do backup já verificada."""
    now = now or utc_now()
    folder = destination_root / _folder_name(database_name, now)
    folder.mkdir(parents=True, exist_ok=False)

    collections: dict[str, dict[str, Any]] = {}
    subcollections: list[str] = []
    for collection in database.collections():
        documents: dict[str, Any] = {}
        for snapshot in collection.stream():
            documents[snapshot.id] = snapshot.to_dict() or {}
            if any(True for _ in snapshot.reference.collections()):
                subcollections.append(f"{collection.id}/{snapshot.id}")
        path = folder / f"{collection.id}.json"
        path.write_text(dump_json(documents), encoding="utf-8")
        collections[collection.id] = {
            "file": path.name,
            "count": len(documents),
            "sha256": sha256_file(path),
        }

    manifest = {
        "database": database_name,
        "created_at": now.isoformat(),
        "collections": collections,
        "subcollections_not_backed_up": sorted(subcollections),
    }
    (folder / MANIFEST).write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    verify_backup(folder)
    return folder


def verify_backup(folder: Path) -> dict[str, Any]:
    """Relê os arquivos e confere contagens e hashes contra o manifesto."""
    manifest_path = folder / MANIFEST
    if not manifest_path.is_file():
        raise BackupError(f"Manifesto ausente em {folder.name}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name, expected in manifest["collections"].items():
        path = folder / expected["file"]
        if not path.is_file():
            raise BackupError(f"Arquivo ausente: {expected['file']}")
        if sha256_file(path) != expected["sha256"]:
            raise BackupError(f"SHA-256 diverge em {expected['file']}")
        count = len(json.loads(path.read_text(encoding="utf-8")))
        if count != expected["count"]:
            raise BackupError(
                f"Contagem diverge em {name}: {count} != {expected['count']}"
            )
    return manifest


def verify_recent_backup(
    folder: Path,
    database_name: str,
    *,
    now: datetime | None = None,
    max_age=MAX_BACKUP_AGE,
) -> dict[str, Any]:
    """Backup verificado, do banco certo e com no máximo ``max_age`` de idade."""
    manifest = verify_backup(folder)
    if manifest["database"] != database_name:
        raise BackupError(
            f"O backup é do banco {manifest['database']!r}, não de {database_name!r}"
        )
    created = datetime.fromisoformat(manifest["created_at"])
    if (now or utc_now()) - created > max_age:
        raise BackupError(f"Backup com mais de {max_age} de idade")
    return manifest


def main() -> int:
    from id_tools import open_database

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=DEV_DATABASE)
    args = parser.parse_args()
    folder = backup_database(open_database(args.database), args.database)
    manifest = verify_backup(folder)
    print(f"backup verificado: {folder}")
    for name, info in sorted(manifest["collections"].items()):
        print(f"  {name}: {info['count']} documentos")
    if manifest["subcollections_not_backed_up"]:
        print(
            f"  AVISO: {len(manifest['subcollections_not_backed_up'])} documentos têm "
            "subcoleções que NÃO entraram no backup"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
