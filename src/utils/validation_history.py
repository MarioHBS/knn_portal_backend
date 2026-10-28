"""Histórico de códigos de validação já usados por um aluno ou funcionário."""

from typing import Any

from src.db import firestore_client

HISTORY_LIMIT = 50
UNKNOWN_PARTNER = "Parceiro não encontrado"


def _sortable(value: Any) -> str:
    """Chave de ordenação estável para datetime (com ou sem fuso) ou texto ISO."""
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


async def list_used_codes(
    *, tenant_id: str, owner_field: str, owner_id: str
) -> dict[str, Any]:
    """Códigos usados do dono, do mais recente para o mais antigo (máximo 50).

    A consulta é só por igualdade (``tenant_id`` e ``owner_field``); o filtro por
    ``used_at``, a ordenação e o corte são em memória, para não exigir índice composto
    no Firestore. O código em si nunca é devolvido.

    Args:
        owner_field: ``student_id`` ou ``employee_id``.
    """
    codes = await firestore_client.query_documents(
        "validation_codes",
        tenant_id=tenant_id,
        filters=[(owner_field, "==", owner_id)],
        limit=1000,
    )
    used = sorted(
        (code for code in codes if code.get("used_at")),
        key=lambda code: _sortable(code["used_at"]),
        reverse=True,
    )[:HISTORY_LIMIT]

    partner_names: dict[str, str] = {}
    history = []
    for code in used:
        partner_id = code.get("partner_id")
        if partner_id not in partner_names:
            partner = await firestore_client.get_document(
                "partners", partner_id, tenant_id=tenant_id
            )
            partner_names[partner_id] = (
                (partner or {}).get("trade_name") or UNKNOWN_PARTNER
            )
        history.append(
            {
                "used_at": code["used_at"],
                "partner": {"id": partner_id, "name": partner_names[partner_id]},
            }
        )

    return {"data": {"history": history, "total": len(history)}, "msg": "ok"}
