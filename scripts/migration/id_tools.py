"""Utilitários compartilhados pelos scripts de migração de IDs (stage 005).

Regras comuns a todos os scripts:

- nunca imprimir valor de campo, e-mail, UID ou token: só contagens, nomes de
  coleção, formas de ID (letras viram ``A`` e dígitos viram ``9``) e IDs truncados;
- o banco de desenvolvimento é o ``(default)``; o banco de produção
  (``knn-benefits``) só é lido;
- backups ficam em ``data/backups/`` (ignorado pelo Git, contém dados pessoais).
"""

import base64
import hashlib
import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

PROJECT = "knn-benefits"
DEV_DATABASE = "(default)"
PRODUCTION_DATABASE = "knn-benefits"
DEV_TENANT = "knn-dev-tenant"

BACKEND_ROOT = Path(__file__).resolve().parents[2]
BACKUP_ROOT = BACKEND_ROOT / "data" / "backups"
MAX_BACKUP_AGE = timedelta(hours=24)

ENTITY_COLLECTIONS = ("students", "employees", "partners", "benefits")


def shape(value: str) -> str:
    """Forma de um ID: letras viram ``A`` e dígitos viram ``9``."""
    return re.sub(r"[0-9]", "9", re.sub(r"[A-Za-z]", "A", str(value)))


def short_id(value: str) -> str:
    """ID truncado para saída segura."""
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}...{value[-2:]}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ------------------------------------------------------------- JSON <-> Firestore


def encode_value(value: Any) -> Any:
    """Converte tipos do Firestore em JSON reversível (``default`` do ``json``)."""
    if isinstance(value, datetime):
        return {"__firestore__": "datetime", "value": value.isoformat()}
    if isinstance(value, date):
        return {"__firestore__": "date", "value": value.isoformat()}
    if isinstance(value, bytes):
        return {"__firestore__": "bytes", "value": base64.b64encode(value).decode()}
    if hasattr(value, "latitude") and hasattr(value, "longitude"):
        return {
            "__firestore__": "geopoint",
            "latitude": value.latitude,
            "longitude": value.longitude,
        }
    if hasattr(value, "path") and hasattr(value, "id"):
        return {"__firestore__": "reference", "path": value.path}
    raise TypeError(f"Tipo não serializável no backup: {type(value).__name__}")


def decode_value(node: dict[str, Any]) -> Any:
    """Inverso de :func:`encode_value` (``object_hook`` do ``json``)."""
    kind = node.get("__firestore__")
    if kind is None:
        return node
    if kind == "datetime":
        return datetime.fromisoformat(node["value"])
    if kind == "date":
        return date.fromisoformat(node["value"])
    if kind == "bytes":
        return base64.b64decode(node["value"])
    if kind == "geopoint":
        from google.cloud.firestore import GeoPoint

        return GeoPoint(node["latitude"], node["longitude"])
    if kind == "reference":
        return {"__reference_path__": node["path"]}
    return node


def dump_json(data: Any) -> str:
    return json.dumps(
        data, default=encode_value, ensure_ascii=False, indent=1, sort_keys=True
    )


def load_json(text: str) -> Any:
    return json.loads(text, object_hook=decode_value)


# ----------------------------------------------------------------------- bancos


def utc_now() -> datetime:
    return datetime.now(UTC)


def open_database(name: str) -> Any:
    """Cliente do banco Firestore ``name`` já configurado pelo backend."""
    from src.db.firestore import get_database, list_available_databases

    if name not in list_available_databases():
        raise SystemExit(
            f"Banco desconhecido: {name!r}. Disponíveis: {list_available_databases()}"
        )
    return get_database(name)
