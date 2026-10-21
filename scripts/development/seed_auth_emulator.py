#!/usr/bin/env python3
"""Cria quatro contas de teste (uma por papel) no emulador do Firebase Auth.

Recusa rodar sem ``FIREBASE_AUTH_EMULATOR_HOST``: nunca fala com o Firebase Auth
real (compartilhado com produção). O Firestore dev ``(default)`` é só lido,
para apontar ``entity_id`` de aluno, funcionário e parceiro a documentos reais.

As senhas são geradas aleatoriamente e gravadas só no arquivo de saída (padrão
``data/emulator/accounts.json``, ignorado pelo Git). Nada sensível é impresso.

Uso (a partir da raiz do backend, com o emulador no ar):

    FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9099 \
        python scripts/development/seed_auth_emulator.py
"""

import argparse
import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).parents[2]))

PROJECT_ID = "knn-benefits"
DEFAULT_OUTPUT = Path("data/emulator/accounts.json")
ROLES = ("admin", "employee", "partner", "student")


def _short(value: str) -> str:
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}...{value[-2:]}"


def pick_entities(db: Any) -> dict[str, str]:
    """Escolhe um aluno, um funcionário e um parceiro ativo do mesmo tenant (só leitura)."""
    student = next(iter(db.collection("students").limit(1).stream()), None)
    if student is None:
        raise SystemExit("Nenhum aluno encontrado no Firestore dev.")
    tenant = (student.to_dict() or {}).get("tenant_id")
    if not tenant:
        raise SystemExit("O aluno escolhido não tem tenant_id.")

    def first_of(collection: str, **filters: Any) -> str:
        query = db.collection(collection).where("tenant_id", "==", tenant)
        for field, value in filters.items():
            query = query.where(field, "==", value)
        doc = next(iter(query.limit(1).stream()), None)
        if doc is None:
            raise SystemExit(f"Nenhum documento de '{collection}' no tenant escolhido.")
        return doc.id

    return {
        "tenant": tenant,
        "student": student.id,
        "employee": first_of("employees"),
        "partner": first_of("partners", active=True),
    }


def seed(auth: Any, entities: dict[str, str], output: Path) -> dict[str, dict[str, str]]:
    """Cria (ou atualiza) as quatro contas e grava e-mail e senha só no arquivo."""
    accounts: dict[str, dict[str, str]] = {}
    for role in ROLES:
        email = f"{role}@example.test"
        password = secrets.token_urlsafe(14)
        try:
            uid = auth.get_user_by_email(email).uid
            auth.update_user(uid, password=password)
        except auth.UserNotFoundError:
            uid = auth.create_user(email=email, password=password, email_verified=True).uid

        claims = {"role": role, "tenant": entities["tenant"]}
        if role != "admin":
            claims["entity_id"] = entities[role]
        auth.set_custom_user_claims(uid, claims)

        accounts[role] = {"email": email, "password": password}
        entity = claims.get("entity_id", "-")
        print(f"conta {role}: uid {_short(uid)} · entity {_short(entity) if entity != '-' else '-'}")

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(accounts, indent=2), encoding="utf-8")
    print(f"{len(accounts)} contas gravadas em {output} (arquivo local, ignorado pelo Git)")
    return accounts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)

    if not os.environ.get("FIREBASE_AUTH_EMULATOR_HOST"):
        raise SystemExit(
            "FIREBASE_AUTH_EMULATOR_HOST não definido: recusando falar com o "
            "Firebase Auth real (compartilhado com produção)."
        )

    import firebase_admin
    from firebase_admin import auth

    from src.config import CURRENT_FIRESTORE_DATABASE
    from src.db.firestore import get_database

    if CURRENT_FIRESTORE_DATABASE != "(default)":
        raise SystemExit(
            f"O banco efetivo é '{CURRENT_FIRESTORE_DATABASE}', não '(default)': abortando."
        )

    if not firebase_admin._apps:
        firebase_admin.initialize_app(options={"projectId": PROJECT_ID})

    entities = pick_entities(get_database())
    print(f"tenant {_short(entities['tenant'])} · aluno {_short(entities['student'])}"
          f" · funcionário {_short(entities['employee'])} · parceiro {_short(entities['partner'])}")
    seed(auth, entities, args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
