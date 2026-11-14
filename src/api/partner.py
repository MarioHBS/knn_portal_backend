"""
Implementação dos endpoints para o perfil de parceiro (partner).

Todas as rotas usam ``current_user.entity_id`` (o ID ``PTN_...`` do documento em
``partners``) como chave do parceiro e restringem todo documento lido ao ``tenant``
da claim. O código de validação não guarda o benefício, só o parceiro (stage 008).
"""

import re
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from src.auth import JWTPayload, validate_partner_role
from src.config import RATE_LIMIT_REDEEM
from src.db import firestore_client
from src.db.unified_client import UnifiedDatabaseClient
from src.models import (
    RedeemResponse,
    ReportResponse,
)
from src.models.partner import (
    PartnerSelf,
    PartnerSelfAddress,
    PartnerSelfContact,
    PartnerSelfSocialNetworks,
)
from src.models.validation_code import ValidationCodeRedeemRequest
from src.utils import limiter, logger

# Criar router
router = APIRouter(tags=["partner"])

# O Brasil não tem horário de verão desde 2019, e o ambiente de dev não tem banco de
# fusos (``ZoneInfo("America/Sao_Paulo")`` falha): o corte do mês usa deslocamento fixo.
BRAZIL_TZ = timezone(timedelta(hours=-3))
# ``[0-9]`` e não ``\d``: este casa também dígitos Unicode (por exemplo, largura total).
RANGE_PATTERN = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")
# Consultas só por igualdade (sem índice composto); o resto é em memória.
QUERY_LIMIT = 10000
NAME_UNAVAILABLE = "Nome não disponível"
CODE_NOT_FOUND = "Código não encontrado."


def _error(status_code: int, code: str, msg: str) -> HTTPException:
    """``HTTPException`` no formato de erro das rotas de aluno e funcionário."""
    return HTTPException(
        status_code=status_code, detail={"error": {"code": code, "msg": msg}}
    )


def _partner_key(current_user: JWTPayload) -> str:
    """ID do parceiro autenticado (``entity_id``); sem ele a requisição é recusada."""
    if not current_user.entity_id:
        raise _error(
            status.HTTP_403_FORBIDDEN,
            "MISSING_ENTITY_ID",
            "O token não identifica o parceiro.",
        )
    return current_user.entity_id


def _parse_instant(value: Any) -> datetime | None:
    """Converte ``datetime`` ou texto ISO em ``datetime`` com fuso (sem fuso = UTC).

    Devolve ``None`` se o valor está ausente ou não é legível.
    """
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _text(value: Any) -> str | None:
    """Texto não vazio ou ``None`` (o documento de dev nem sempre tem o campo)."""
    if value is None or isinstance(value, dict | list):
        return None
    text = str(value).strip()
    return text or None


def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


@router.get("/me", response_model=PartnerSelf)
async def get_partner_profile(
    current_user: JWTPayload = Depends(validate_partner_role),
) -> PartnerSelf:
    """Dados do próprio parceiro, lidos de ``partners/<entity_id>`` no tenant do token."""
    partner_id = _partner_key(current_user)
    try:
        partner = await firestore_client.get_document(
            "partners", partner_id, tenant_id=current_user.tenant
        )
        if not partner:
            raise _error(
                status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Parceiro não encontrado."
            )

        benefits = await firestore_client.query_documents(
            "benefits",
            tenant_id=current_user.tenant,
            filters=[("partner_id", "==", partner_id)],
            limit=QUERY_LIMIT,
        )
        active_benefits = sum(1 for b in benefits if b.get("status") == "active")

        contact = _as_dict(partner.get("contact"))
        address = _as_dict(partner.get("address"))
        social = _as_dict(partner.get("social_networks"))
        created_at = _parse_instant(partner.get("created_at"))
        active = partner.get("active")

        return PartnerSelf(
            id=partner_id,
            trade_name=_text(partner.get("trade_name")),
            cnpj=_text(partner.get("cnpj")),
            category=_text(partner.get("category")),
            logo_url=_text(partner.get("logo_url")),
            active=active if isinstance(active, bool) else None,
            contact=PartnerSelfContact(
                phone=_text(contact.get("phone")),
                whatsapp=_text(contact.get("whatsapp")),
                email=_text(contact.get("email")),
            ),
            address=PartnerSelfAddress(
                zip=_text(address.get("zip")),
                street=_text(address.get("street")),
                neighborhood=_text(address.get("neighborhood")),
                city=_text(address.get("city")),
                state=_text(address.get("state")),
            ),
            social_networks=PartnerSelfSocialNetworks(
                instagram=_text(social.get("instagram")),
                facebook=_text(social.get("facebook")),
                website=_text(social.get("website")),
            ),
            created_at=created_at.isoformat() if created_at else None,
            active_benefits_count=active_benefits,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Erro ao obter perfil do parceiro: {e}", exc_info=True)
        raise _error(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "INTERNAL_ERROR",
            "Ocorreu um erro inesperado ao obter o perfil do parceiro",
        ) from e


@router.post("/redeem", response_model=RedeemResponse)
@limiter.limit(RATE_LIMIT_REDEEM)
async def redeem_code(
    request: Request,
    redeem_request: ValidationCodeRedeemRequest,
    current_user: JWTPayload = Depends(validate_partner_role),
):
    """
    Resgata um código de validação gerado por um aluno ou funcionário.

    Código inexistente, de outro parceiro ou de outro tenant dá o mesmo 404 (não vaza
    existência); já usado dá 409; expirado dá 410 e **não** é marcado como usado.
    Limitado por ``RATE_LIMIT_REDEEM`` por IP.
    """
    partner_id = _partner_key(current_user)
    tenant = current_user.tenant
    code = redeem_request.code
    try:
        db = UnifiedDatabaseClient()

        # 1. CNPJ opcional: se vier, compara só os dígitos com o do parceiro
        if redeem_request.cnpj is not None:
            partner_doc = await db.get_document(
                "partners", partner_id, tenant_id=tenant
            )
            if not partner_doc or _digits(partner_doc.get("cnpj")) != _digits(
                redeem_request.cnpj
            ):
                logger.warning(f"Resgate com CNPJ divergente. Parceiro: {partner_id}")
                raise _error(
                    status.HTTP_403_FORBIDDEN,
                    "CNPJ_MISMATCH",
                    "CNPJ não corresponde ao parceiro autenticado.",
                )

        # 2. O ID do documento é o próprio código; outro parceiro = mesmo 404
        code_data = await db.get_document("validation_codes", code, tenant_id=tenant)
        if not code_data or code_data.get("partner_id") != partner_id:
            logger.warning(
                f"Código '{code}' não encontrado ou de outro parceiro "
                f"(parceiro do token: {partner_id})."
            )
            raise _error(status.HTTP_404_NOT_FOUND, "CODE_NOT_FOUND", CODE_NOT_FOUND)

        if code_data.get("used_at"):
            logger.warning(f"Código '{code}' já foi resgatado.")
            raise _error(
                status.HTTP_409_CONFLICT,
                "CODE_ALREADY_USED",
                "Este código já foi utilizado.",
            )

        # 3. Expiração: ``expires`` (texto ISO ou datetime; sem fuso = UTC). Um valor
        # ausente ou ilegível é tratado como expirado (falha fechada).
        expires = _parse_instant(code_data.get("expires"))
        now = datetime.now(UTC)
        if expires is None or now > expires:
            logger.warning(f"Código '{code}' expirado ou sem validade legível.")
            raise _error(status.HTTP_410_GONE, "CODE_EXPIRED", "Este código expirou.")

        # 4. Quem gerou: aluno ou funcionário (nome do campo ``name``). Buscado antes
        # de marcar o uso, para uma falha aqui não consumir o código.
        if code_data.get("student_id"):
            user_type, collection, user_id = (
                "student",
                "students",
                code_data["student_id"],
            )
        else:
            user_type, collection, user_id = (
                "employee",
                "employees",
                code_data.get("employee_id"),
            )
        user_doc = (
            await db.get_document(collection, user_id, tenant_id=tenant)
            if user_id
            else None
        )
        user_name = _text((user_doc or {}).get("name")) or NAME_UNAVAILABLE

        # 5. Marcar como resgatado
        await db.update_document(
            collection="validation_codes",
            doc_id=code,
            data={"used_at": now, "redeemed_by_partner_id": partner_id},
            tenant_id=tenant,
        )

        logger.info(f"Código resgatado pelo parceiro {partner_id} ({user_type}).")

        return RedeemResponse(
            data={
                "user_name": user_name,
                "user_type": user_type,
                "redeemed_at": now.isoformat(),
            }
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Erro ao resgatar código: {e}", exc_info=True)
        raise _error(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "INTERNAL_ERROR",
            "Ocorreu um erro inesperado ao resgatar o código",
        ) from e


@router.get("/reports", response_model=ReportResponse)
async def get_partner_reports(
    range: str = Query(..., description="Período para relatório (formato YYYY-MM)"),
    current_user: JWTPayload = Depends(validate_partner_role),
):
    """
    Relatório mensal do parceiro: códigos gerados e resgatados no mês e seus benefícios.

    O mês vai de ``dia 1 00:00`` (inclusive) ao ``dia 1`` do mês seguinte (exclusive),
    em ``-03:00``. Os benefícios vêm sem contagem de uso: o código não guarda o benefício.
    """
    if not RANGE_PATTERN.match(range):
        raise _error(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "INVALID_RANGE",
            "Formato de período inválido, use YYYY-MM",
        )
    year, month = (int(part) for part in range.split("-"))
    try:
        start = datetime(year, month, 1, tzinfo=BRAZIL_TZ)
        end = (
            datetime(year + 1, 1, 1, tzinfo=BRAZIL_TZ)
            if month == 12
            else datetime(year, month + 1, 1, tzinfo=BRAZIL_TZ)
        )
    except ValueError as e:  # ano 0000, por exemplo
        raise _error(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "INVALID_RANGE",
            "Formato de período inválido, use YYYY-MM",
        ) from e

    partner_id = _partner_key(current_user)
    try:
        codes = await firestore_client.query_documents(
            "validation_codes",
            tenant_id=current_user.tenant,
            filters=[("partner_id", "==", partner_id)],
            limit=QUERY_LIMIT,
        )

        total_codes = 0
        total_redemptions = 0
        for code in codes:
            for field in ("created_at", "used_at"):
                raw = code.get(field)
                if raw is None:
                    continue  # ``used_at`` vazio até o resgate: o normal
                instant = _parse_instant(raw)
                if instant is None:
                    logger.warning(f"Campo {field} ilegível em código; ignorado.")
                    continue
                if start <= instant < end:
                    if field == "created_at":
                        total_codes += 1
                    else:
                        total_redemptions += 1

        benefits = await firestore_client.query_documents(
            "benefits",
            tenant_id=current_user.tenant,
            filters=[("partner_id", "==", partner_id)],
            limit=QUERY_LIMIT,
        )
        listed = sorted(
            (
                {
                    "id": b["id"],
                    "title": _text(b.get("title")) or "",
                    "status": _text(b.get("status")),
                }
                for b in benefits
            ),
            key=lambda item: item["title"].casefold(),
        )

        return {
            "data": {
                "period": range,
                "total_codes": total_codes,
                "total_redemptions": total_redemptions,
                "benefits": listed,
            },
            "msg": "ok",
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Erro ao gerar relatório: {e}", exc_info=True)
        raise _error(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "INTERNAL_ERROR",
            "Ocorreu um erro inesperado ao gerar o relatório",
        ) from e
