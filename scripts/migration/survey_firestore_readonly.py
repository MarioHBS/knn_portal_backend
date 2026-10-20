#!/usr/bin/env python3
"""Levantamento SOMENTE LEITURA de um banco Firestore.

Imprime contagens por coleção, formas de ID, nomes de campos e tenants. Nunca
imprime valores de campos, e-mails, UIDs ou tokens. Serve de linha de base antes
e depois de qualquer migração.

Uso: ``python scripts/migration/survey_firestore_readonly.py --database "(default)"``
"""

import argparse
import sys
from collections import Counter
from pathlib import Path
from typing import Any, TextIO

sys.path.append(str(Path(__file__).parents[2]))
sys.path.append(str(Path(__file__).parent))

from id_tools import DEV_DATABASE, shape  # noqa: E402


def survey_database(
    database: Any, name: str, out: TextIO = sys.stdout
) -> dict[str, int]:
    """Imprime o levantamento de ``database`` e devolve ``{coleção: contagem}``."""
    counts: dict[str, int] = {}
    print(f"######## database {name}", file=out)
    for collection in sorted(database.collections(), key=lambda c: c.id):
        documents = list(collection.stream())
        counts[collection.id] = len(documents)
        shapes = Counter(shape(d.id) for d in documents)
        prefixes = Counter(
            d.id.split("_")[0] if "_" in d.id else "(sem _)" for d in documents
        )
        fields: Counter[str] = Counter()
        tenants: Counter[str] = Counter()
        for document in documents:
            data = document.to_dict() or {}
            fields.update(data.keys())
            tenant = data.get("tenant_id") or data.get("tenant")
            if isinstance(tenant, str):
                tenants[tenant] += 1
        print(f"\n[{collection.id}] n={len(documents)}", file=out)
        print(f"  prefixos: {dict(prefixes.most_common(6))}", file=out)
        print(f"  formas de id (top5): {dict(shapes.most_common(5))}", file=out)
        print(f"  campos (top 20): {dict(fields.most_common(20))}", file=out)
        print(f"  tenants: {dict(tenants)}", file=out)
    return counts


def main() -> int:
    from id_tools import open_database

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=DEV_DATABASE, help="nome do banco")
    args = parser.parse_args()
    survey_database(open_database(args.database), args.database)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
