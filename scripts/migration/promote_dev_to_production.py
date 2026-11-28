#!/usr/bin/env python3
"""Promove o Firestore de DESENVOLVIMENTO validado para a PRODUÇÃO (stage 010).

Fonte fixa ``(default)``, destino fixo ``knn-benefits``. Substitui por cópia
literal (mesmos IDs, mesmo conteúdo) ``students``, ``employees``, ``partners``,
``benefits``, ``unique_keys``, ``metadata`` e ``tenants``; esvazia ``students_fav``,
``employees_fav``, ``validation_codes`` e ``partner_benefits_index``; preserva
``courses``, ``partners_to_fix`` e qualquer outra coleção do destino. Não escreve
em ``(default)``, no Auth nem no Storage.

Dry-run por padrão: imprime e grava o plano (só contagens). O ``--apply`` exige
``--allow-production``, ``--confirm-database knn-benefits``, ``--backup`` de um
backup VERIFICADO do destino com menos de 24 h, e a fonte relida com as mesmas
contagens do plano. A reversão é ``restore_firestore.py`` sobre esse backup.

Nunca imprime valor de campo, e-mail ou ID completo.

Uso::

    python scripts/migration/promote_dev_to_production.py
    python scripts/migration/promote_dev_to_production.py --apply \\
        --allow-production --confirm-database knn-benefits --backup <pasta>
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).parents[2]))
sys.path.append(str(Path(__file__).parent))

from backup_firestore import BackupError, verify_recent_backup  # noqa: E402
from id_tools import (  # noqa: E402
    BACKUP_ROOT,
    DEV_DATABASE,
    DEV_TENANT,
    PRODUCTION_DATABASE,
    DatabaseIdentityError,
    check_source_and_target,
    reject_shell_database_override,
    utc_now,
)
from verify_id_integrity import check_integrity  # noqa: E402

REPLACED_COLLECTIONS = (
    "students",
    "employees",
    "partners",
    "benefits",
    "unique_keys",
    "metadata",
    "tenants",
)
CLEARED_COLLECTIONS = (
    "students_fav",
    "employees_fav",
    "validation_codes",
    "partner_benefits_index",
)
ENTITY_COLLECTIONS = ("students", "employees", "partners", "benefits")
BATCH_SIZE = 400


class PromotionRefused(Exception):  # noqa: N818
    """Uma salvaguarda impediu a operação."""


# ------------------------------------------------------------------------ leitura


def _documents(database: Any, name: str) -> dict[str, dict[str, Any]]:
    return {d.id: d.to_dict() or {} for d in database.collection(name).stream()}


def _count(database: Any, name: str) -> int:
    return sum(1 for _ in database.collection(name).stream())


def _collection_names(database: Any) -> list[str]:
    return sorted(c.id for c in database.collections())


def count_subcollections(database: Any, names: tuple[str, ...]) -> int:
    """Subcoleções sob os documentos das coleções ``names`` (não entram no backup)."""
    found = 0
    for name in names:
        for document in database.collection(name).stream():
            found += sum(1 for _ in document.reference.collections())
    return found


def verify_source(source: Any, tenant: str) -> list[str]:
    """Problemas da fonte, sem valores: ID legado, tenant, audience, órfãos, chaves."""
    problems = list(check_integrity(source)["problems"])
    for name in ENTITY_COLLECTIONS:
        wrong = sum(
            1
            for doc in _documents(source, name).values()
            if doc.get("tenant_id") != tenant
        )
        if wrong:
            problems.append(
                f"{name}: {wrong} documento(s) com tenant_id diferente do esperado"
            )
    not_list = sum(
        1
        for doc in _documents(source, "benefits").values()
        if not isinstance(doc.get("audience"), list)
    )
    if not_list:
        problems.append(
            f"benefits: {not_list} benefício(s) com audience que não é lista"
        )
    return problems


# ------------------------------------------------------------------------- plano


def build_plan(
    source: Any, target: Any, *, tenant: str, now: datetime
) -> dict[str, Any]:
    """Plano da promoção (somente contagens e nomes de coleção)."""
    source_names = _collection_names(source)
    target_names = _collection_names(target)
    known = set(REPLACED_COLLECTIONS) | set(CLEARED_COLLECTIONS)
    warnings: list[str] = []

    replace = {
        name: {
            "target_loses": _count(target, name),
            "target_receives": _count(source, name),
        }
        for name in REPLACED_COLLECTIONS
    }
    clear = {
        name: {"target_loses": _count(target, name)} for name in CLEARED_COLLECTIONS
    }
    for name in CLEARED_COLLECTIONS:
        in_source = _count(source, name)
        if in_source:
            warnings.append(
                f"{name}: a fonte tem {in_source} documento(s) de teste que NÃO serão copiados"
            )
        if clear[name]["target_loses"]:
            warnings.append(
                f"{name}: o destino tem {clear[name]['target_loses']} documento(s) que serão apagados"
            )
    preserved = sorted(set(target_names) - known)
    ignored_in_source = sorted(set(source_names) - known)
    if ignored_in_source:
        warnings.append(
            f"coleções da fonte que NÃO são promovidas: {ignored_in_source}"
        )

    return {
        "source": DEV_DATABASE,
        "target": PRODUCTION_DATABASE,
        "tenant": tenant,
        "created_at": now.isoformat(),
        "replace": replace,
        "clear": clear,
        "preserved_in_target": preserved,
        "subcollections_under_deleted": count_subcollections(
            target, REPLACED_COLLECTIONS + CLEARED_COLLECTIONS
        ),
        "source_problems": verify_source(source, tenant),
        "warnings": warnings,
    }


def write_plan(plan: dict[str, Any], now: datetime, folder: Path | None = None) -> Path:
    folder = folder or BACKUP_ROOT / "plans"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"promote-plan-{now:%Y%m%dT%H%M%SZ}.json"
    path.write_text(json.dumps(plan, indent=1, sort_keys=True), encoding="utf-8")
    return path


def print_plan(plan: dict[str, Any], out=sys.stdout) -> None:
    print(
        f"fonte {plan['source']} -> destino {plan['target']} (tenant {plan['tenant']})",
        file=out,
    )
    for name, info in plan["replace"].items():
        print(
            f"  substitui {name}: destino perde {info['target_loses']}, recebe {info['target_receives']}",
            file=out,
        )
    for name, info in plan["clear"].items():
        print(f"  esvazia {name}: destino perde {info['target_loses']}", file=out)
    print(f"  preservadas no destino: {plan['preserved_in_target']}", file=out)
    print(
        f"  subcoleções sob documentos a apagar: {plan['subcollections_under_deleted']}",
        file=out,
    )
    for warning in plan["warnings"]:
        print(f"  AVISO: {warning}", file=out)
    for problem in plan["source_problems"]:
        print(f"  PROBLEMA NA FONTE: {problem}", file=out)


# --------------------------------------------------------------------- salvaguardas


def check_apply_preconditions(
    *,
    plan: dict[str, Any],
    source: Any,
    allow_production: bool,
    confirm_database: str | None,
    backup_folder: Path | None,
    now: datetime | None = None,
) -> None:
    """Todas as exigências do ``--apply``; levanta PromotionRefused se faltar alguma."""
    if not allow_production:
        raise PromotionRefused("--apply exige --allow-production")
    if confirm_database != PRODUCTION_DATABASE:
        raise PromotionRefused(
            f"Confirmação ausente: digite o nome do banco ({PRODUCTION_DATABASE!r})."
        )
    if backup_folder is None:
        raise PromotionRefused(
            "--apply exige --backup com a pasta de um backup verificado do destino"
        )
    try:
        verify_recent_backup(Path(backup_folder), PRODUCTION_DATABASE, now=now)
    except (BackupError, FileNotFoundError, KeyError, ValueError) as exc:
        raise PromotionRefused(f"Backup não aceito: {exc}") from exc
    if plan["source_problems"]:
        raise PromotionRefused(
            f"A fonte falhou na verificação ({len(plan['source_problems'])} problema(s))"
        )
    if plan["subcollections_under_deleted"]:
        raise PromotionRefused(
            "Há subcoleções sob documentos que seriam apagados (não entram no backup)"
        )
    for name, info in plan["replace"].items():
        if _count(source, name) != info["target_receives"]:
            raise PromotionRefused(
                f"A fonte mudou desde o plano ({name}); gere o plano de novo"
            )


# ---------------------------------------------------------------------- execução


def _delete_collection(database: Any, name: str) -> int:
    deleted = 0
    while True:
        references = [
            d.reference for d in database.collection(name).limit(BATCH_SIZE).stream()
        ]
        if not references:
            return deleted
        batch = database.batch()
        for reference in references:
            batch.delete(reference)
        batch.commit()
        deleted += len(references)


def _copy_collection(source: Any, target: Any, name: str) -> int:
    created = 0
    batch = target.batch()
    pending = 0
    for document in source.collection(name).stream():
        batch.create(
            target.collection(name).document(document.id), document.to_dict() or {}
        )
        pending += 1
        created += 1
        if pending == BATCH_SIZE:
            batch.commit()
            batch = target.batch()
            pending = 0
    if pending:
        batch.commit()
    return created


def apply_promotion(source: Any, target: Any, plan: dict[str, Any]) -> dict[str, Any]:
    """Executa o plano e relê o destino. Devolve ``{"ok": bool, "differences": [...]}``."""
    for name in REPLACED_COLLECTIONS:
        _delete_collection(target, name)
        _copy_collection(source, target, name)
    for name in CLEARED_COLLECTIONS:
        _delete_collection(target, name)

    differences: list[str] = []
    for name in REPLACED_COLLECTIONS:
        expected = plan["replace"][name]["target_receives"]
        source_ids = set(_documents(source, name))
        target_ids = set(_documents(target, name))
        if len(target_ids) != expected or target_ids != source_ids:
            differences.append(
                f"{name}: esperado {expected}, destino {len(target_ids)}"
            )
    for name in CLEARED_COLLECTIONS:
        remaining = _count(target, name)
        if remaining:
            differences.append(f"{name}: esperado 0, destino {remaining}")
    return {"ok": not differences, "differences": differences}


# --------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    from id_tools import open_database

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=DEV_DATABASE)
    parser.add_argument("--target", default=PRODUCTION_DATABASE)
    parser.add_argument("--tenant", default=DEV_TENANT)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--allow-production", action="store_true")
    parser.add_argument("--confirm-database")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args(argv)

    try:
        if args.source != DEV_DATABASE or args.target != PRODUCTION_DATABASE:
            raise PromotionRefused(
                f"Só a promoção {DEV_DATABASE!r} -> {PRODUCTION_DATABASE!r} é permitida."
            )
        reject_shell_database_override()
        source = open_database(args.source)
        target = open_database(args.target)
        check_source_and_target(source, target)

        now = utc_now()
        plan = build_plan(source, target, tenant=args.tenant, now=now)
        print_plan(plan)
        print(f"plano gravado em: {write_plan(plan, now)}")
        if not args.apply:
            print("dry-run: nada foi escrito")
            return 1 if plan["source_problems"] else 0

        confirm = (
            args.confirm_database
            or input(
                f"Digite o nome do banco ({PRODUCTION_DATABASE}) para confirmar: "
            ).strip()
        )
        check_apply_preconditions(
            plan=plan,
            source=source,
            allow_production=args.allow_production,
            confirm_database=confirm,
            backup_folder=args.backup,
        )
        result = apply_promotion(source, target, plan)
        if not result["ok"]:
            print(
                "FALHA NA RELEITURA: "
                + "; ".join(result["differences"])
                + " -> restaure o backup (restore_firestore.py) antes de qualquer outra coisa",
                file=sys.stderr,
            )
            return 1
        print("PROMOVIDO: contagens do destino conferem com o plano")
        return 0
    except (PromotionRefused, DatabaseIdentityError) as exc:
        print(f"RECUSADO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
