#!/usr/bin/env python3
"""Liga cada conta do Firebase Auth à sua entidade pelo e-mail (stage 010).

Para cada conta com claim ``role`` de ``student``, ``employee`` ou ``partner`` e
``tenant`` igual ao ``--tenant``, procura no Firestore (``--database``, padrão
``knn-benefits``) a entidade da coleção do papel com o mesmo e-mail (minúsculas,
sem espaços nas pontas) dentro do tenant. Exatamente UMA entidade -> grava
``entity_id`` nas claims da conta, preservando as demais claims (as contas criadas
pela API de admin trazem ``created_by``, ``entity_type`` e ``is_temp``). Zero ou
mais de uma -> a conta não é alterada e entra na contagem. Contas ``admin`` e
contas sem ``role`` nunca são tocadas.

``auth.set_custom_user_claims`` SUBSTITUI todas as claims, por isso o script grava
a mescla ``{**claims_atuais, "entity_id": id}``. Antes da primeira escrita grava em
``data/backups/auth-claims-<data>.json`` (ignorado pelo Git) o estado anterior de
cada conta alterada (UID e todas as claims, sem e-mail). ``--restore <arquivo>``
devolve as claims anteriores.

Modo ``--grant-employee-role`` (emenda 3): quando a conta ``employee`` existente
não casa com nenhum funcionário, dá o papel ``employee`` a UMA conta que ainda não
tem papel. Sem ``--candidate`` só lista as candidatas (e-mail mascarado); com
``--candidate N --apply --confirm-project knn-benefits`` grava
``{**claims_atuais, role, tenant, entity_id}`` depois de salvar o estado anterior
(``--restore`` devolve a conta ao estado sem papel).

Dry-run por padrão; ``--apply`` exige ``--confirm-project knn-benefits``. Nunca
imprime e-mail inteiro nem UID inteiro: só contagens, UIDs truncados e e-mail
mascarado.

Uso::

    python scripts/migration/link_auth_claims.py
    python scripts/migration/link_auth_claims.py --apply --confirm-project knn-benefits
    python scripts/migration/link_auth_claims.py --restore data/backups/auth-claims-<data>.json
    python scripts/migration/link_auth_claims.py --grant-employee-role
    python scripts/migration/link_auth_claims.py --grant-employee-role --candidate 1 \
        --apply --confirm-project knn-benefits
"""

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).parents[2]))
sys.path.append(str(Path(__file__).parent))

from id_tools import (  # noqa: E402
    BACKUP_ROOT,
    DEV_TENANT,
    PRODUCTION_DATABASE,
    PROJECT,
    short_id,
    utc_now,
)

# papel -> (coleção, caminho do e-mail no documento armazenado)
ROLE_SOURCES = {
    "student": ("students", ("contact", "email")),
    "employee": ("employees", ("email",)),
    "partner": ("partners", ("contact", "email")),
}


class LinkRefused(Exception):  # noqa: N818
    """Uma salvaguarda impediu a operação."""


@dataclass
class Change:
    uid: str
    previous: dict[str, Any]
    new: dict[str, Any]
    role: str


def normalize_email(value: Any) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def _dig(document: dict[str, Any], path: tuple[str, ...]) -> Any:
    node: Any = document
    for key in path:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def build_email_index(database: Any, tenant: str) -> dict[str, dict[str, list[str]]]:
    """``{papel: {e-mail normalizado: [IDs de entidade]}}`` dentro do tenant."""
    index: dict[str, dict[str, list[str]]] = {}
    for role, (collection, path) in ROLE_SOURCES.items():
        by_email: dict[str, list[str]] = {}
        for document in database.collection(collection).stream():
            data = document.to_dict() or {}
            if data.get("tenant_id") != tenant:
                continue
            email = normalize_email(_dig(data, path))
            if email:
                by_email.setdefault(email, []).append(document.id)
        index[role] = by_email
    return index


def plan_links(
    users: Any, index: dict[str, dict[str, list[str]]], tenant: str
) -> tuple[list[Change], Counter]:
    """Decide, conta a conta, o que fazer. Devolve as mudanças e as contagens."""
    changes: list[Change] = []
    counts: Counter = Counter()
    for user in users:
        counts["contas"] += 1
        claims = dict(user.custom_claims or {})
        role = claims.get("role")
        if role not in ROLE_SOURCES:
            counts["intocadas:admin_ou_sem_papel"] += 1
            continue
        if claims.get("tenant") != tenant:
            counts[f"intocadas:tenant_diferente:{role}"] += 1
            continue
        matches = index.get(role, {}).get(normalize_email(user.email), [])
        if not matches:
            counts[f"sem_correspondencia:{role}"] += 1
        elif len(matches) > 1:
            counts[f"ambiguas:{role}"] += 1
        elif claims.get("entity_id") == matches[0]:
            counts[f"ja_ligadas:{role}"] += 1
        elif claims.get("entity_id"):
            counts[f"conflito:{role}"] += 1
        else:
            counts[f"ligar:{role}"] += 1
            changes.append(
                Change(
                    uid=user.uid,
                    previous=claims,
                    new={**claims, "entity_id": matches[0]},
                    role=role,
                )
            )
    return changes, counts


@dataclass
class Candidate:
    uid: str
    claims: dict[str, Any]
    employee_id: str
    masked_email: str


def mask_email(value: Any) -> str:
    """Primeira e última letra do trecho local e o domínio (nunca o e-mail inteiro)."""
    local, _, domain = normalize_email(value).partition("@")
    if not local or not domain:
        return "***"
    return f"{local[0]}***{local[-1] if len(local) > 1 else ''}@{domain}"


def find_employee_candidates(
    users: Any, index: dict[str, dict[str, list[str]]], tenant: str
) -> list[Candidate]:
    """Contas SEM ``role`` cujo e-mail casa com exatamente um funcionário ainda livre.

    Nunca ``admin`` nem conta com papel; o funcionário não pode já ser o ``entity_id``
    de outra conta. Ordenadas por UID (a numeração é estável entre execuções).
    """
    users = list(users)
    linked = {
        (user.custom_claims or {}).get("entity_id")
        for user in users
        if (user.custom_claims or {}).get("entity_id")
    }
    by_email = index.get("employee", {})
    candidates: list[Candidate] = []
    for user in users:
        claims = dict(user.custom_claims or {})
        if claims.get("role") or getattr(user, "disabled", False):
            continue
        if claims.get("tenant") not in (None, tenant):
            continue
        matches = by_email.get(normalize_email(user.email), [])
        if len(matches) != 1 or matches[0] in linked:
            continue
        candidates.append(
            Candidate(
                uid=user.uid,
                claims=claims,
                employee_id=matches[0],
                masked_email=mask_email(user.email),
            )
        )
    return sorted(candidates, key=lambda candidate: candidate.uid)


def grant_employee_change(candidate: Candidate, tenant: str) -> Change:
    return Change(
        uid=candidate.uid,
        previous=candidate.claims,
        new={
            **candidate.claims,
            "role": "employee",
            "tenant": tenant,
            "entity_id": candidate.employee_id,
        },
        role="employee",
    )


def select_candidate(candidates: list[Candidate], number: int | None) -> Candidate:
    if number is None:
        raise LinkRefused("--apply em --grant-employee-role exige --candidate N")
    if not 1 <= number <= len(candidates):
        raise LinkRefused(
            f"--candidate {number} não existe: há {len(candidates)} candidata(s)"
        )
    return candidates[number - 1]


def print_candidates(candidates: list[Candidate], out=sys.stdout) -> None:
    print(f"  candidatas a funcionário: {len(candidates)}", file=out)
    for number, candidate in enumerate(candidates, start=1):
        print(
            f"  [{number}] conta {short_id(candidate.uid)} "
            f"e-mail {candidate.masked_email} "
            f"-> funcionário {short_id(candidate.employee_id)}",
            file=out,
        )


def write_previous_state(changes: list[Change], path: Path, now: datetime) -> Path:
    """Estado anterior (UID e todas as claims, SEM e-mail), gravado antes de escrever."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "project": PROJECT,
        "created_at": now.isoformat(),
        "accounts": [{"uid": c.uid, "claims": c.previous} for c in changes],
    }
    path.write_text(json.dumps(payload, indent=1, sort_keys=True), encoding="utf-8")
    return path


def apply_changes(auth: Any, changes: list[Change]) -> int:
    for change in changes:
        auth.set_custom_user_claims(change.uid, change.new)
    return len(changes)


def restore_claims(auth: Any, state_file: Path, *, apply: bool) -> dict[str, int]:
    """Devolve as claims anteriores; sem ``apply`` só conta."""
    payload = json.loads(Path(state_file).read_text(encoding="utf-8"))
    if payload.get("project") != PROJECT:
        raise LinkRefused("O arquivo de estado anterior é de outro projeto")
    accounts = payload["accounts"]
    if apply:
        for account in accounts:
            # claims vazias (conta que não tinha papel) viram remoção de claims
            auth.set_custom_user_claims(account["uid"], account["claims"] or None)
    return {"contas": len(accounts), "restauradas": len(accounts) if apply else 0}


def check_project(app_project_id: str | None) -> None:
    if app_project_id != PROJECT:
        raise LinkRefused(
            f"O Admin SDK aponta para o projeto {app_project_id!r}; esperado {PROJECT!r}"
        )


def check_apply_preconditions(confirm_project: str | None) -> None:
    if confirm_project != PROJECT:
        raise LinkRefused(f"--apply exige --confirm-project {PROJECT}")


def print_counts(counts: Counter, changes: list[Change], out=sys.stdout) -> None:
    for key in sorted(counts):
        print(f"  {key}: {counts[key]}", file=out)
    for change in changes:
        print(
            f"  ligaria conta {short_id(change.uid)} ({change.role}) "
            f"-> entidade {short_id(change.new['entity_id'])}",
            file=out,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", default=DEV_TENANT)
    parser.add_argument("--database", default=PRODUCTION_DATABASE)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm-project")
    parser.add_argument("--restore", type=Path)
    parser.add_argument("--grant-employee-role", action="store_true")
    parser.add_argument("--candidate", type=int)
    args = parser.parse_args(argv)

    from firebase_admin import auth, get_app

    from src.auth import initialize_firebase

    try:
        initialize_firebase()
        check_project(get_app().project_id)
        if args.restore:
            if args.apply:
                check_apply_preconditions(args.confirm_project)
            result = restore_claims(auth, args.restore, apply=args.apply)
            print(f"{'RESTAURADO' if args.apply else 'dry-run'}: {result}")
            return 0

        from id_tools import check_database_identity, open_database

        database = open_database(args.database)
        check_database_identity(database, args.database)
        users = list(auth.list_users().iterate_all())
        index = build_email_index(database, args.tenant)
        print(f"projeto {PROJECT}, banco {args.database}, tenant {args.tenant}")
        if args.grant_employee_role:
            candidates = find_employee_candidates(users, index, args.tenant)
            print_candidates(candidates)
            if not args.apply:
                print("dry-run: nenhuma claim foi escrita")
                return 0
            check_apply_preconditions(args.confirm_project)
            chosen = select_candidate(candidates, args.candidate)
            changes = [grant_employee_change(chosen, args.tenant)]
        else:
            changes, counts = plan_links(users, index, args.tenant)
            print_counts(counts, changes)
            if not args.apply:
                print("dry-run: nenhuma claim foi escrita")
                return 0
            check_apply_preconditions(args.confirm_project)
        now = utc_now()
        state = write_previous_state(
            changes, BACKUP_ROOT / f"auth-claims-{now:%Y%m%dT%H%M%SZ}.json", now
        )
        print(f"estado anterior gravado em: {state}")
        print(f"ESCRITO: {apply_changes(auth, changes)} conta(s)")
        return 0
    except LinkRefused as exc:
        print(f"RECUSADO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
