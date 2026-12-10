#!/usr/bin/env python3
"""Copia ``courses`` do Firestore de desenvolvimento para a produção (stage 010, emenda 5).

A promoção preservou os ``courses`` de produção, que estavam no formato antigo
(``name``, sem ``book`` e ``updated_at``), e ``GET /v1/courses/`` respondia 500.
Fonte fixa ``(default)``, destino fixo ``knn-benefits``; só a coleção ``courses``
é escrita. Exige os mesmos IDs nos dois bancos.

Dry-run por padrão. O ``--apply`` exige ``--allow-production``,
``--confirm-database knn-benefits`` e ``--backup`` de um backup VERIFICADO do
destino com menos de 24 h. A reversão é ``restore_firestore.py`` sobre esse backup.

Uso::

    python scripts/migration/promote_courses.py
    python scripts/migration/promote_courses.py --apply \\
        --allow-production --confirm-database knn-benefits --backup <pasta>
"""

import argparse
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).parents[2]))
sys.path.append(str(Path(__file__).parent))

from backup_firestore import BackupError, verify_recent_backup  # noqa: E402
from id_tools import (  # noqa: E402
    DEV_DATABASE,
    PRODUCTION_DATABASE,
    DatabaseIdentityError,
    check_source_and_target,
    reject_shell_database_override,
)
from promote_dev_to_production import (  # noqa: E402
    PromotionRefused,
    _copy_collection,
    _delete_collection,
    _documents,
    count_subcollections,
)

from src.models.course import CourseDTO  # noqa: E402

COLLECTION = "courses"


def source_problems(source: Any, target: Any) -> list[str]:
    """Motivos para não copiar (sem valores de campo)."""
    courses = _documents(source, COLLECTION)
    problems = []
    if not courses:
        problems.append("a fonte não tem cursos")
    invalid = 0
    for document in courses.values():
        try:
            CourseDTO(**document)
        except ValueError:
            invalid += 1
    if invalid:
        problems.append(f"{invalid} curso(s) da fonte fora do formato do CourseDTO")
    if set(courses) != set(_documents(target, COLLECTION)):
        problems.append("os IDs dos cursos diferem entre a fonte e o destino")
    if count_subcollections(target, (COLLECTION,)):
        problems.append("há subcoleções sob cursos do destino (não entram no backup)")
    return problems


def apply_courses(
    source: Any,
    target: Any,
    *,
    allow_production: bool,
    confirm_database: str | None,
    backup_folder: Path | None,
    now: Any = None,
) -> int:
    """Substitui ``courses`` do destino e relê. Levanta PromotionRefused se recusar."""
    if not allow_production:
        raise PromotionRefused("--apply exige --allow-production")
    if confirm_database != PRODUCTION_DATABASE:
        raise PromotionRefused(
            f"--apply exige --confirm-database {PRODUCTION_DATABASE}"
        )
    if backup_folder is None:
        raise PromotionRefused("--apply exige --backup do destino")
    try:
        verify_recent_backup(Path(backup_folder), PRODUCTION_DATABASE, now=now)
    except (BackupError, FileNotFoundError, KeyError, ValueError) as exc:
        raise PromotionRefused(f"Backup não aceito: {exc}") from exc
    problems = source_problems(source, target)
    if problems:
        raise PromotionRefused("; ".join(problems))

    _delete_collection(target, COLLECTION)
    created = _copy_collection(source, target, COLLECTION)
    if _documents(target, COLLECTION) != _documents(source, COLLECTION):
        raise PromotionRefused(
            "FALHA NA RELEITURA: destino difere da fonte -> restaure o backup"
        )
    return created


def main(argv: list[str] | None = None) -> int:
    from id_tools import open_database

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--allow-production", action="store_true")
    parser.add_argument("--confirm-database")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args(argv)

    try:
        reject_shell_database_override()
        source = open_database(DEV_DATABASE)
        target = open_database(PRODUCTION_DATABASE)
        check_source_and_target(source, target)

        problems = source_problems(source, target)
        print(
            f"{COLLECTION}: destino perde {len(_documents(target, COLLECTION))}, "
            f"recebe {len(_documents(source, COLLECTION))}"
        )
        for problem in problems:
            print(f"  PROBLEMA: {problem}")
        if not args.apply:
            print("dry-run: nada foi escrito")
            return 1 if problems else 0

        created = apply_courses(
            source,
            target,
            allow_production=args.allow_production,
            confirm_database=args.confirm_database,
            backup_folder=args.backup,
        )
        print(f"COPIADOS: {created} cursos; releitura igual à fonte")
        return 0
    except (PromotionRefused, DatabaseIdentityError) as exc:
        print(f"RECUSADO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
