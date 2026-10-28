"""Leitura de benefícios por público (aluno ou funcionário), no esquema plano."""

from typing import Any

from src.models import BenefitModel
from src.models.benefit import BenefitFirestoreDTO
from src.utils import logger

STUDENT_AUDIENCES = frozenset({"student", "students", "all"})
EMPLOYEE_AUDIENCES = frozenset({"employee", "employees", "all"})


def audience_includes(audience: Any, accepted: frozenset[str]) -> bool:
    """Indica se o público do benefício (texto ou lista) inclui um dos aceitos."""
    if isinstance(audience, list):
        return any(item in accepted for item in audience)
    if isinstance(audience, str):
        return audience in accepted
    return False


async def read_benefits(
    client: Any,
    *,
    tenant_id: str,
    accepted_audiences: frozenset[str],
    cat: str | None,
    limit: int,
    offset: int,
    log_prefix: str,
) -> list[BenefitModel]:
    """Benefícios ativos de parceiros ativos do tenant para o público informado.

    Regras: parceiro ativo; benefício com ``status == "active"``; ``audience``
    contendo um dos públicos aceitos; categoria opcional; paginação em memória.
    Um documento inválido é registrado e ignorado, sem derrubar a lista.
    """
    partners = await client.query_documents(
        "partners",
        tenant_id=tenant_id,
        filters=[("active", "==", True)],
        limit=500,
        offset=0,
    )
    active_partner_ids = {p.get("id") for p in partners if p.get("id")}
    if not active_partner_ids:
        logger.warning(f"[{log_prefix}] Nenhum parceiro ativo encontrado para o tenant")

    benefits_docs = await client.query_documents(
        "benefits", tenant_id=tenant_id, limit=1000, offset=0
    )

    collected: list[BenefitModel] = []
    for doc in benefits_docs:
        doc_id = doc.get("id")
        if not doc_id or doc.get("partner_id") not in active_partner_ids:
            continue
        if doc.get("status") != "active":
            continue
        if not audience_includes(doc.get("audience"), accepted_audiences):
            continue
        if cat and str(doc.get("category") or "").lower() != cat.lower():
            continue
        try:
            collected.append(BenefitFirestoreDTO(**doc).to_model(id=doc_id))
        except Exception as e:
            logger.error(f"Erro ao converter benefício {doc_id}: {str(e)}")

    logger.info(
        f"[{log_prefix}] parceiros ativos={len(active_partner_ids)} | "
        f"documentos={len(benefits_docs)} | elegíveis={len(collected)}"
    )
    return collected[offset : offset + limit]
