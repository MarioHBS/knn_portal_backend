"""Emissão de códigos de validação (aluno e funcionário) para um parceiro."""

import secrets
import string
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status

from src.db import firestore_client
from src.models import ValidationCode
from src.utils import logger
from src.utils.entity_keys import IdCollisionError

CODE_LENGTH = 6
CODE_TTL = timedelta(minutes=10)
MAX_ATTEMPTS = 5
COLLECTION = "validation_codes"


def _new_code() -> str:
    return "".join(secrets.choice(string.digits) for _ in range(CODE_LENGTH))


async def issue_validation_code(
    *,
    tenant_id: str,
    partner_id: str,
    student_id: str | None = None,
    employee_id: str | None = None,
) -> dict[str, str]:
    """Gera e grava um código de 6 dígitos válido por 10 minutos.

    O código é o ID do documento em ``validation_codes``. A criação é atômica
    (``create_entity``): um código ainda ocupado nunca é sobrescrito, sorteia-se outro,
    até ``MAX_ATTEMPTS`` vezes.

    Raises:
        HTTPException: 404 se o parceiro não existe (ou está inativo) no tenant;
            500 se não houver código livre depois das tentativas.
    """
    partner = await firestore_client.get_document(
        "partners", partner_id, tenant_id=tenant_id
    )
    if not partner or not partner.get("active", False):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "NOT_FOUND", "msg": "Parceiro não encontrado"}},
        )

    expires_at = datetime.now(UTC) + CODE_TTL
    data = ValidationCode(
        tenant_id=tenant_id,
        partner_id=partner_id,
        student_id=student_id,
        employee_id=employee_id,
        expires=expires_at,
    ).model_dump(mode="json")

    for _ in range(MAX_ATTEMPTS):
        code = _new_code()
        try:
            await firestore_client.create_entity(COLLECTION, code, data)
        except IdCollisionError:
            continue
        return {"code": code, "expires": expires_at.isoformat()}

    logger.error(
        f"Sem código de validação livre depois de {MAX_ATTEMPTS} tentativas "
        f"(parceiro {partner_id})"
    )
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail={
            "error": {
                "code": "VALIDATION_CODE_CREATION_FAILED",
                "msg": "Não foi possível gerar o código de validação.",
            }
        },
    )
