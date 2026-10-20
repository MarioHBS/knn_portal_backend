#!/usr/bin/env python3
"""Verificador de integridade de IDs (somente leitura, qualquer banco).

Confere:

- todo ID de aluno, funcionário, parceiro e benefício está no formato atual;
- nenhum órfão: benefício -> parceiro, favorito -> aluno e parceiro, código de
  validação -> aluno/funcionário e parceiro;
- as chaves de unicidade (``unique_keys``) batem com as entidades: cada entidade
  com e-mail/CNPJ tem a sua chave, cada chave aponta para uma entidade existente
  e ninguém compartilha chave.

Sai com código diferente de zero se encontrar qualquer problema. Nunca imprime
valor de campo, e-mail ou ID completo: só contagens e formas de ID.

Uso: ``python scripts/migration/verify_id_integrity.py --database "(default)"``
"""

import argparse
import sys
from collections import Counter
from pathlib import Path
from typing import Any, TextIO

sys.path.append(str(Path(__file__).parents[2]))
sys.path.append(str(Path(__file__).parent))

from id_tools import DEV_DATABASE, shape  # noqa: E402

from src.utils.entity_keys import (  # noqa: E402
    UNIQUE_KEYS_COLLECTION,
    unique_keys_for_document,
)
from src.utils.id_generators import IDGenerators  # noqa: E402

_ID_TYPES = {
    "students": "student",
    "employees": "employee",
    "partners": "partner",
    "benefits": "benefit",
}


def _documents(database: Any, name: str) -> dict[str, dict[str, Any]]:
    return {d.id: d.to_dict() or {} for d in database.collection(name).stream()}


def check_integrity(database: Any) -> dict[str, Any]:
    """Devolve ``{"counts": {...}, "problems": [...]}``; sem problemas = íntegro."""
    problems: list[str] = []
    entities = {name: _documents(database, name) for name in _ID_TYPES}
    counts = {name: len(docs) for name, docs in entities.items()}

    # 1. formato dos IDs
    for name, id_type in _ID_TYPES.items():
        wrong = Counter(
            shape(doc_id)
            for doc_id in entities[name]
            if not IDGenerators.validate_id_format(doc_id, id_type)
        )
        for found_shape, amount in wrong.items():
            problems.append(
                f"{name}: {amount} ID(s) fora do formato atual ({found_shape})"
            )

    # 2. órfãos
    partners = entities["partners"]
    students = entities["students"]
    employees = entities["employees"]
    orphans = sum(
        1
        for doc in entities["benefits"].values()
        if doc.get("partner_id") not in partners
    )
    if orphans:
        problems.append(f"benefits: {orphans} benefício(s) sem parceiro existente")

    optional = {
        "students_fav": (("student_id", students), ("partner_id", partners)),
        "validation_codes": (
            ("partner_id", partners),
            ("student_id", students),
            ("employee_id", employees),
        ),
    }
    for collection, links in optional.items():
        for document in _documents(database, collection).values():
            for field, target in links:
                value = document.get(field)
                if value and value not in target:
                    problems.append(
                        f"{collection}: {field} aponta para entidade inexistente"
                    )

    # 3. chaves de unicidade
    stored_keys = _documents(database, UNIQUE_KEYS_COLLECTION)
    counts[UNIQUE_KEYS_COLLECTION] = len(stored_keys)
    expected: dict[str, str] = {}
    for collection in ("students", "employees", "partners"):
        for entity_id, document in entities[collection].items():
            for key in unique_keys_for_document(collection, document):
                owner = stored_keys.get(key.doc_id)
                if owner is None:
                    problems.append(
                        f"{collection}: entidade sem chave de unicidade ({key.kind})"
                    )
                elif owner.get("entity_id") != entity_id:
                    problems.append(
                        f"{collection}: chave de unicidade pertence a outra entidade ({key.kind})"
                    )
                expected[key.doc_id] = entity_id
    for key_id, document in stored_keys.items():
        if key_id not in expected:
            problems.append(
                f"{UNIQUE_KEYS_COLLECTION}: chave sem entidade correspondente ({document.get('kind')})"
            )

    return {"counts": counts, "problems": problems}


def report(result: dict[str, Any], out: TextIO = sys.stdout) -> None:
    print(f"contagens: {result['counts']}", file=out)
    if result["problems"]:
        print(f"{len(result['problems'])} problema(s):", file=out)
        for problem in sorted(set(result["problems"])):
            print(f"  - {problem}", file=out)
    else:
        print("íntegro: nenhum problema encontrado", file=out)


def main() -> int:
    from id_tools import open_database

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=DEV_DATABASE)
    args = parser.parse_args()
    result = check_integrity(open_database(args.database))
    report(result)
    return 1 if result["problems"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
