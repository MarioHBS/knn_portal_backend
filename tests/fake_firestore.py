"""Firestore falso, em memória, para testar scripts de migração e a criação atômica.

Implementa só o que o código do projeto usa: ``collection().document()``, ``where``,
``order_by``, ``offset``,
``get/set/update/delete``, ``stream()``, ``limit()``, ``batch()`` com ``create``,
``delete``, ``update`` e ``set`` (``create`` falha no ``commit`` com
``AlreadyExists``, sem aplicar nada) e ``collections()``.
"""

import copy
from typing import Any

from google.api_core.exceptions import AlreadyExists
from google.cloud.firestore import DELETE_FIELD


class FakeSnapshot:
    def __init__(self, reference: "FakeDocumentReference", data: dict | None):
        self.reference = reference
        self.id = reference.id
        self.exists = data is not None
        self._data = data

    def to_dict(self) -> dict | None:
        return copy.deepcopy(self._data)


class FakeDocumentReference:
    def __init__(self, database: "FakeDatabase", collection: str, doc_id: str):
        self._database = database
        self.collection_name = collection
        self.id = doc_id
        self.path = f"{collection}/{doc_id}"

    def get(self) -> FakeSnapshot:
        return FakeSnapshot(
            self, self._database.data.get(self.collection_name, {}).get(self.id)
        )

    def set(self, data: dict, merge: bool = False) -> None:
        self._database.writes += 1
        store = self._database.data.setdefault(self.collection_name, {})
        if merge and self.id in store:
            store[self.id].update(copy.deepcopy(data))
        else:
            store[self.id] = copy.deepcopy(data)

    def update(self, data: dict) -> None:
        self._database.writes += 1
        store = self._database.data.setdefault(self.collection_name, {})
        if self.id not in store:
            raise KeyError(self.path)
        for key, value in data.items():
            if value is DELETE_FIELD:
                store[self.id].pop(key, None)
            elif "." in key:
                node = store[self.id]
                *parents, leaf = key.split(".")
                for part in parents:
                    node = node.setdefault(part, {})
                node[leaf] = copy.deepcopy(value)
            else:
                store[self.id][key] = copy.deepcopy(value)

    def delete(self) -> None:
        self._database.writes += 1
        self._database.data.get(self.collection_name, {}).pop(self.id, None)

    def collections(self):
        return iter(())


class FakeCollection:
    """Coleção/consulta falsa; ``where``, ``order_by``, ``limit`` e ``offset`` se encadeiam."""

    _OPERATORS = {
        "==": lambda a, b: a == b,
        "!=": lambda a, b: a != b,
        ">": lambda a, b: a is not None and a > b,
        ">=": lambda a, b: a is not None and a >= b,
        "<": lambda a, b: a is not None and a < b,
        "<=": lambda a, b: a is not None and a <= b,
        "in": lambda a, b: a in b,
    }

    def __init__(
        self,
        database: "FakeDatabase",
        name: str,
        limit: int | None = None,
        wheres: tuple = (),
        orders: tuple = (),
        offset: int = 0,
    ):
        self._database = database
        self.id = name
        self._limit = limit
        self._wheres = wheres
        self._orders = orders
        self._offset = offset

    def _derive(self, **changes) -> "FakeCollection":
        state = {
            "limit": self._limit,
            "wheres": self._wheres,
            "orders": self._orders,
            "offset": self._offset,
        }
        state.update(changes)
        return FakeCollection(self._database, self.id, **state)

    def document(self, doc_id: str) -> FakeDocumentReference:
        return FakeDocumentReference(self._database, self.id, doc_id)

    def where(self, field: str, op: str, value: Any) -> "FakeCollection":
        return self._derive(wheres=(*self._wheres, (field, op, value)))

    def order_by(self, field: str, direction: str = "ASCENDING") -> "FakeCollection":
        return self._derive(orders=(*self._orders, (field, direction)))

    def limit(self, amount: int) -> "FakeCollection":
        return self._derive(limit=amount)

    def offset(self, amount: int) -> "FakeCollection":
        return self._derive(offset=amount)

    def stream(self):
        items = list(self._database.data.get(self.id, {}).items())
        for field, op, value in self._wheres:
            # Como o Firestore: documento sem o campo nunca casa com ``!=``.
            items = [
                (i, d)
                for i, d in items
                if field in d and self._OPERATORS[op](d.get(field), value)
            ]
        for field, direction in reversed(self._orders):
            items.sort(
                key=lambda item, f=field: (item[1].get(f) is None, item[1].get(f)),
                reverse=str(direction).upper().startswith("DESC"),
            )
        items = items[self._offset :]
        if self._limit is not None:
            items = items[: self._limit]
        return iter([FakeSnapshot(self.document(i), d) for i, d in items])


class FakeBatch:
    def __init__(self, database: "FakeDatabase"):
        self._database = database
        self._operations: list[tuple[str, FakeDocumentReference, Any]] = []

    def create(self, reference, data):
        self._operations.append(("create", reference, data))

    def set(self, reference, data, merge=False):
        self._operations.append(("set", reference, data))

    def update(self, reference, data):
        self._operations.append(("update", reference, data))

    def delete(self, reference):
        self._operations.append(("delete", reference, None))

    def commit(self):
        for kind, reference, _ in self._operations:
            if kind == "create" and reference.get().exists:
                raise AlreadyExists(f"{reference.path} já existe")
        for kind, reference, data in self._operations:
            getattr(reference, "set" if kind == "create" else kind)(
                *([data] if kind != "delete" else [])
            )
        self._operations = []


class FakeDatabase:
    """Banco falso; ``writes`` conta as escritas efetivas (para provar o dry-run)."""

    def __init__(self, data: dict[str, dict[str, dict]] | None = None):
        self.data = copy.deepcopy(data or {})
        self.writes = 0

    def collection(self, name: str) -> FakeCollection:
        return FakeCollection(self, name)

    def collections(self):
        return [
            FakeCollection(self, name) for name in sorted(self.data) if self.data[name]
        ]

    def batch(self) -> FakeBatch:
        return FakeBatch(self)

    def document(self, path: str) -> FakeDocumentReference:
        collection, doc_id = path.split("/", 1)
        return FakeDocumentReference(self, collection, doc_id)
