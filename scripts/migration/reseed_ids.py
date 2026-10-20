#!/usr/bin/env python3
"""Limpeza e repovoamento do banco de DESENVOLVIMENTO com os IDs novos (stage 005).

Só trabalha no Firestore ``(default)``. O banco de produção (``knn-benefits``) é
apenas LIDO, como fonte de parceiros e benefícios; este script não tem nenhuma
opção para escrever nele. O Firebase Auth e o bucket de Storage são compartilhados
com produção: o Auth nunca é escrito e o Storage só recebe CÓPIAS (nada é apagado
nem sobrescrito).

Fluxo:

1. ``backup_firestore.py --database "(default)"`` gera e verifica o backup;
2. ``reseed_ids.py`` (sem ``--apply``) mostra o plano e grava ``plan.json``;
3. depois de revisar o plano com o responsável:
   ``reseed_ids.py --apply --backup <pasta> --confirm-database "(default)"``;
4. opcional, ``--confirm-copy-logos`` copia os logos para os nomes novos.

O que o ``--apply`` faz em ``(default)``: apaga ``students``, ``employees``,
``partners``, ``benefits``, ``students_fav``, ``validation_codes``,
``partner_benefits_index`` e ``unique_keys`` e recria as quatro primeiras com IDs
novos (alunos e funcionários são os documentos atuais, reidentificados; parceiros
e benefícios vêm de um snapshot de leitura do ``knn-benefits``). Preserva
``courses``, ``tenants`` e ``users`` (nos usuários que não são admin só remove o
campo ``entity_id``) e recalcula os totais de ``metadata``.

Nunca imprime valor de campo, e-mail ou UID: só contagens, formas e IDs truncados.
"""

import argparse
import json
import sys
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

sys.path.append(str(Path(__file__).parents[2]))
sys.path.append(str(Path(__file__).parent))

from backup_firestore import BackupError, verify_recent_backup  # noqa: E402
from id_tools import (  # noqa: E402
    BACKUP_ROOT,
    DEV_DATABASE,
    DEV_TENANT,
    PRODUCTION_DATABASE,
    short_id,
    utc_now,
)

from src.db.firestore import create_entity_sync  # noqa: E402
from src.utils.entity_keys import (  # noqa: E402
    UniqueKey,
    unique_keys_for_document,
)
from src.utils.id_generators import IDGenerators  # noqa: E402

COLLECTIONS_TO_CLEAR = (
    "students",
    "employees",
    "partners",
    "benefits",
    "students_fav",
    "validation_codes",
    "partner_benefits_index",
    "unique_keys",
)
METADATA_NAMES = {
    "students": "student_info",
    "employees": "employee_info",
    "partners": "partner_info",
    "benefits": "benefit_info",
}
LOGO_PREFIX = "partners/logos/"
LOGO_EXTENSIONS = ("png", "jpg", "jpeg", "webp", "svg")
_GENERATORS = {
    "students": IDGenerators.generate_student_id,
    "employees": IDGenerators.generate_employee_id,
    "partners": IDGenerators.generate_partner_id,
    "benefits": IDGenerators.generate_benefit_id,
}


class ReseedRefused(Exception):  # noqa: N818
    """Uma salvaguarda impediu a operação."""


@dataclass
class PlannedEntity:
    collection: str
    old_id: str
    new_id: str
    data: dict[str, Any]
    keys: list[UniqueKey] = field(default_factory=list)


@dataclass
class Plan:
    entities: list[PlannedEntity] = field(default_factory=list)
    deletes: dict[str, int] = field(default_factory=dict)
    report: Counter = field(default_factory=Counter)
    logo_copies: list[tuple[str, str, str]] = field(default_factory=list)

    @property
    def creates(self) -> dict[str, int]:
        return dict(Counter(e.collection for e in self.entities))

    @property
    def idmap(self) -> dict[str, dict[str, str]]:
        result: dict[str, dict[str, str]] = {}
        for entity in self.entities:
            result.setdefault(entity.collection, {})[entity.old_id] = entity.new_id
        return result

    def to_json(self, database: str, now: datetime) -> dict[str, Any]:
        return {
            "database": database,
            "created_at": now.isoformat(),
            "deletes": self.deletes,
            "creates": self.creates,
            "report": dict(self.report),
            "idmap": self.idmap,
            "logo_copies": [list(pair) for pair in self.logo_copies],
        }


# ------------------------------------------------------------------ salvaguardas


def require_dev_database(database_name: str) -> None:
    """Recusa qualquer banco que não seja o de desenvolvimento."""
    if database_name == PRODUCTION_DATABASE:
        raise ReseedRefused(
            "O banco de produção nunca é alterado por este script "
            "(a virada de produção é outra operação, planejada na integração)."
        )
    if database_name != DEV_DATABASE:
        raise ReseedRefused(f"Banco não permitido: {database_name!r}")


def check_apply_preconditions(
    *,
    database_name: str,
    backup_folder: Path | None,
    confirm_database: str | None,
    now: datetime | None = None,
) -> None:
    """Todas as exigências do ``--apply``; levanta ReseedRefused se faltar alguma."""
    require_dev_database(database_name)
    if backup_folder is None:
        raise ReseedRefused(
            "--apply exige --backup com a pasta de um backup verificado"
        )
    try:
        verify_recent_backup(Path(backup_folder), database_name, now=now)
    except (BackupError, FileNotFoundError, KeyError, ValueError) as exc:
        raise ReseedRefused(f"Backup não aceito: {exc}") from exc
    if confirm_database != database_name:
        raise ReseedRefused(
            "Confirmação ausente: digite o nome do banco para continuar "
            f"({database_name!r})."
        )


# ------------------------------------------------------------------------ plano


def _documents(database: Any, name: str) -> dict[str, dict[str, Any]]:
    return {d.id: d.to_dict() or {} for d in database.collection(name).stream()}


def _fresh_id(collection: str, used: set[str]) -> str:
    while True:
        candidate = _GENERATORS[collection]()
        if candidate not in used:
            used.add(candidate)
            return candidate


def plan_reseed(target_db: Any, source_db: Any, *, tenant: str = DEV_TENANT) -> Plan:
    """Calcula o que seria apagado e criado, sem escrever nada."""
    plan = Plan()
    used: set[str] = set()
    seen_keys: set[str] = set()

    for collection in COLLECTIONS_TO_CLEAR:
        plan.deletes[collection] = len(_documents(target_db, collection))

    def add(collection: str, old_id: str, data: dict[str, Any]) -> PlannedEntity | None:
        data = dict(data)
        data["tenant_id"] = tenant
        keys = unique_keys_for_document(collection, data)
        if collection in ("students", "employees", "partners") and not keys:
            plan.report[f"{collection}:sem_chave_de_unicidade"] += 1
        if any(k.doc_id in seen_keys for k in keys):
            plan.report[f"{collection}:chave_duplicada_nao_semeada"] += 1
            return None
        seen_keys.update(k.doc_id for k in keys)
        entity = PlannedEntity(
            collection=collection,
            old_id=old_id,
            new_id=_fresh_id(collection, used),
            data=data,
            keys=keys,
        )
        plan.entities.append(entity)
        return entity

    # Alunos e funcionários: os documentos atuais do próprio banco, reidentificados.
    for collection in ("students", "employees"):
        for old_id, data in sorted(_documents(target_db, collection).items()):
            add(collection, old_id, data)

    # Parceiros e benefícios: snapshot de leitura do banco de produção.
    partner_map: dict[str, PlannedEntity] = {}
    for old_id, data in sorted(_documents(source_db, "partners").items()):
        data = {
            k: v for k, v in data.items() if k not in ("logo_url", "logo_updated_at")
        }
        entity = add("partners", old_id, data)
        if entity is not None:
            partner_map[old_id] = entity

    benefit_counts: Counter = Counter()
    active_partners: set[str] = set()
    for old_id, data in sorted(_documents(source_db, "benefits").items()):
        partner = partner_map.get(data.get("partner_id"))
        if partner is None:
            plan.report["benefits:parceiro_inexistente_ou_nao_semeado"] += 1
            continue
        data = dict(data)
        data["partner_id"] = partner.new_id
        entity = add("benefits", old_id, data)
        if entity is not None:
            benefit_counts[partner.new_id] += 1
            if str(data.get("status", "")).lower() == "active":
                active_partners.add(partner.new_id)

    for partner in partner_map.values():
        partner.data["benefits_count"] = benefit_counts[partner.new_id]
        partner.data["has_active_benefits"] = partner.new_id in active_partners

    return plan


def plan_logo_copies(bucket: Any, plan: Plan) -> list[tuple[str, str, str]]:
    """Pares (objeto antigo, objeto novo, novo ID do parceiro) a copiar."""
    pairs = []
    for old_id, new_id in sorted(plan.idmap.get("partners", {}).items()):
        for extension in LOGO_EXTENSIONS:
            source = f"{LOGO_PREFIX}{old_id}.{extension}"
            if bucket.blob(source).exists():
                pairs.append((source, f"{LOGO_PREFIX}{new_id}.{extension}", new_id))
                break
    return pairs


# ---------------------------------------------------------------------- execução


def _delete_collection(database: Any, name: str) -> int:
    deleted = 0
    while True:
        batch = database.batch()
        references = [
            d.reference for d in database.collection(name).limit(400).stream()
        ]
        if not references:
            return deleted
        for reference in references:
            batch.delete(reference)
        batch.commit()
        deleted += len(references)


def apply_plan(database: Any, plan: Plan, *, now: datetime | None = None) -> Counter:
    """Executa o plano em ``database`` (que já passou por ``check_apply_preconditions``)."""
    from google.cloud.firestore import DELETE_FIELD

    now = now or utc_now()
    result: Counter = Counter()

    for name in COLLECTIONS_TO_CLEAR:
        result[f"apagados:{name}"] = _delete_collection(database, name)

    for entity in plan.entities:
        create_entity_sync(
            database, entity.collection, entity.new_id, entity.data, entity.keys
        )
        result[f"criados:{entity.collection}"] += 1

    for snapshot in database.collection("users").stream():
        data = snapshot.to_dict() or {}
        if data.get("role") != "admin" and "entity_id" in data:
            snapshot.reference.update({"entity_id": DELETE_FIELD})
            result["users:entity_id_removido"] += 1

    for collection, doc_name in METADATA_NAMES.items():
        database.collection("metadata").document(f"{DEV_TENANT}_{doc_name}").set(
            {
                "tenant_id": DEV_TENANT,
                "total": result[f"criados:{collection}"],
                "last_updated": now.isoformat(),
            },
            merge=True,
        )
    return result


def copy_logos(
    bucket: Any, database: Any, pairs: list[tuple[str, str, str]], bucket_name: str
) -> Counter:
    """Copia (nunca apaga nem sobrescreve) os logos para os nomes novos."""
    result: Counter = Counter()
    for source, destination, new_partner_id in pairs:
        target = bucket.blob(destination)
        if target.exists():
            result["ja_existia_nao_sobrescrito"] += 1
            continue
        bucket.copy_blob(bucket.blob(source), bucket, destination)
        copied = bucket.blob(destination)
        token = str(uuid.uuid4())
        copied.metadata = {"firebaseStorageDownloadTokens": token}
        copied.patch()
        url = (
            f"https://firebasestorage.googleapis.com/v0/b/{bucket_name}"
            f"/o/{quote(destination, safe='')}?alt=media&token={token}"
        )
        database.collection("partners").document(new_partner_id).update(
            {"logo_url": url, "logo_updated_at": utc_now().isoformat()}
        )
        result["copiados"] += 1
    return result


# --------------------------------------------------------------------------- CLI


def _print_plan(plan: Plan) -> None:
    print("PLANO (nada foi escrito)")
    print(f"  apagaria: {plan.deletes}")
    print(f"  criaria:  {plan.creates}")
    print(f"  logos a copiar: {len(plan.logo_copies)}")
    if plan.report:
        print(f"  itens fora do repovoamento / avisos: {dict(plan.report)}")
    for collection, mapping in plan.idmap.items():
        sample = next(iter(mapping.items()), None)
        if sample:
            print(
                f"  exemplo {collection}: {short_id(sample[0])} -> {short_id(sample[1])}"
            )


def main() -> int:
    from id_tools import open_database

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=DEV_DATABASE)
    parser.add_argument("--source-database", default=PRODUCTION_DATABASE)
    parser.add_argument("--apply", action="store_true", help="executa o plano")
    parser.add_argument("--backup", type=Path, help="pasta de um backup verificado")
    parser.add_argument(
        "--confirm-database", help="repita o nome do banco para confirmar"
    )
    parser.add_argument("--confirm-copy-logos", action="store_true")
    parser.add_argument("--plan-out", type=Path)
    args = parser.parse_args()

    try:
        require_dev_database(args.database)
        target = open_database(args.database)
        source = open_database(args.source_database)

        plan = plan_reseed(target, source)

        from src.config import FIREBASE_STORAGE_BUCKET
        from src.db.storage import get_bucket

        bucket = get_bucket()
        plan.logo_copies = plan_logo_copies(bucket, plan)

        now = utc_now()
        out = args.plan_out or (
            BACKUP_ROOT / "plans" / f"reseed-plan-{now:%Y%m%dT%H%M%SZ}.json"
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(plan.to_json(args.database, now), indent=1), encoding="utf-8"
        )
        _print_plan(plan)
        print(f"  plano gravado em {out}")

        if not args.apply:
            if args.confirm_copy_logos:
                raise ReseedRefused("--confirm-copy-logos só vale junto com --apply")
            return 0

        confirm = args.confirm_database
        if confirm is None:
            confirm = input(
                f"Digite o nome do banco ({args.database}) para confirmar: "
            ).strip()
        check_apply_preconditions(
            database_name=args.database,
            backup_folder=args.backup,
            confirm_database=confirm,
        )
        result = apply_plan(target, plan)
        print(f"APLICADO: {dict(result)}")
        (args.backup / "idmap.json").write_text(
            json.dumps(plan.idmap, indent=1), encoding="utf-8"
        )
        if args.confirm_copy_logos:
            logos = copy_logos(
                bucket, target, plan.logo_copies, FIREBASE_STORAGE_BUCKET
            )
            print(f"logos: {dict(logos)}")
        else:
            print("logos NÃO copiados (use --confirm-copy-logos).")
        return 0
    except ReseedRefused as exc:
        print(f"RECUSADO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
