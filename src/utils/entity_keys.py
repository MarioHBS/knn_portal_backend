"""Chaves de unicidade de negócio e erros da criação atômica (stage 005).

O ID da entidade é aleatório, então nada nele impede dois cadastros da mesma
pessoa ou do mesmo parceiro. A unicidade de negócio vive em documentos da coleção
`unique_keys`, criados no mesmo `WriteBatch` que a entidade:

- aluno e funcionário: e-mail (por tenant);
- parceiro: CNPJ completo, 14 dígitos (por tenant).

O ID do documento da chave é o SHA-256 de `tipo|tenant|valor normalizado`, para
que e-mail e CNPJ não apareçam em ID de documento, log ou URL.
"""

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

UNIQUE_KEYS_COLLECTION = "unique_keys"

# coleção -> (tipo da chave, caminho do campo no documento armazenado)
_KEY_SPECS = {
    "students": ("student_email", ("contact", "email")),
    "employees": ("employee_email", ("email",)),
    "partners": ("partner_cnpj", ("cnpj",)),
}


class DuplicateEntityError(Exception):
    """Já existe uma entidade com a mesma chave de negócio (e-mail ou CNPJ)."""

    def __init__(self, kind: str):
        super().__init__(f"Chave de unicidade já existente: {kind}")
        self.kind = kind


class IdCollisionError(Exception):
    """O ID sorteado já pertence a outro documento da coleção."""


class IdGenerationError(Exception):
    """Esgotadas as tentativas de gerar um ID livre."""


@dataclass(frozen=True)
class UniqueKey:
    """Chave de unicidade: tipo e ID do documento em `unique_keys`."""

    kind: str
    doc_id: str


def normalize_value(kind: str, value: str) -> str:
    """Normaliza o valor da chave (e-mail em minúsculas; CNPJ só dígitos)."""
    text = (value or "").strip()
    if kind == "partner_cnpj":
        return re.sub(r"\D", "", text)
    return text.lower()


def make_unique_key(kind: str, tenant_id: str, value: str) -> UniqueKey:
    """Cria a chave de unicidade de um valor num tenant."""
    normalized = normalize_value(kind, value)
    digest = hashlib.sha256(f"{kind}|{tenant_id}|{normalized}".encode()).hexdigest()
    return UniqueKey(kind=kind, doc_id=digest)


def _collection_name(collection: Any) -> str:
    return str(getattr(collection, "value", collection))


def key_kind_for_collection(collection: Any) -> str | None:
    """Tipo de chave de unicidade da coleção, ou None se ela não tem."""
    spec = _KEY_SPECS.get(_collection_name(collection))
    return spec[0] if spec else None


def key_field_path(collection: Any) -> tuple[str, ...] | None:
    """Caminho do campo que alimenta a chave no documento armazenado."""
    spec = _KEY_SPECS.get(_collection_name(collection))
    return spec[1] if spec else None


def value_from_document(collection: Any, document: dict[str, Any]) -> str | None:
    """Lê do documento armazenado o valor que alimenta a chave da coleção."""
    path = key_field_path(collection)
    if path is None:
        return None
    node: Any = document
    for part in path:
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node if isinstance(node, str) and node.strip() else None


def unique_keys_for_document(
    collection: Any, document: dict[str, Any]
) -> list[UniqueKey]:
    """Chaves de unicidade que um documento armazenado deveria ter."""
    kind = key_kind_for_collection(collection)
    value = value_from_document(collection, document)
    tenant_id = document.get("tenant_id")
    if kind is None or value is None or not tenant_id:
        return []
    return [make_unique_key(kind, tenant_id, value)]


def unique_key_document(
    key: UniqueKey, tenant_id: str, collection: Any, entity_id: str
) -> dict:
    """Conteúdo do documento da chave (sem o valor de e-mail/CNPJ)."""
    return {
        "kind": key.kind,
        "tenant_id": tenant_id,
        "entity_collection": _collection_name(collection),
        "entity_id": entity_id,
        "created_at": datetime.now(UTC),
    }
