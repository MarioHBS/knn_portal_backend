"""Um parceiro com dado inválido não derruba a listagem inteira (stage 007)."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from src.auth import JWTPayload
from src.models.partner import PartnerCategory
from src.utils.partners_service import PartnersService


def _user():
    now = datetime.now(UTC)
    return JWTPayload(
        sub="uid-test",
        role="student",
        tenant="knn-dev-tenant",
        exp=int((now + timedelta(hours=1)).timestamp()),
        iat=int(now.timestamp()),
        entity_id="STD_4D8FQ2M6V0ZC",
    )


def _partner(doc_id, category):
    return {
        "id": doc_id,
        "trade_name": "Parceiro Teste",
        "tenant_id": "knn-dev-tenant",
        "cnpj": "12.345.678/0001-99",
        "social_networks": {},
        "geolocation": {},
        "category": category,
        "contact": {},
    }


@pytest.mark.asyncio
async def test_invalid_partner_is_skipped_and_valid_ones_are_returned():
    docs = [
        _partner("PTN_AAAAAAAAAAAA", "Educação"),
        _partner("PTN_BBBBBBBBBBBB", "Categoria Inexistente"),
        _partner("PTN_CCCCCCCCCCCC", "Esporte"),
    ]
    with patch.object(
        PartnersService, "_query_with_circuit_breaker", AsyncMock(return_value=docs)
    ):
        partners, _total = await PartnersService.list_partners_common(
            current_user=_user(), limit=20, offset=0
        )

    assert [p.id for p in partners] == ["PTN_AAAAAAAAAAAA", "PTN_CCCCCCCCCCCC"]


def test_servicos_gerais_is_a_valid_category():
    assert PartnerCategory("Serviços Gerais") is PartnerCategory.SERVICOS_GERAIS
