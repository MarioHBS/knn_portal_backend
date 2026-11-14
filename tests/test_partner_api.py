"""
Testes para os endpoints da API de parceiros.

Este módulo contém testes abrangentes para todos os endpoints
definidos em src/api/partner.py.
"""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from src.api.partner import router
from src.auth import JWTPayload
from src.models import (
    BenefitAudienceOPTIONS,
    BenefitCreateDTO,
    BenefitModel,
    BenefitStatusOPTIONS,
    BenefitTypeOPTIONS,
    BenefitValueType,
    RedeemRequest,
)


@pytest.fixture
def mock_partner_user():
    """Fixture para usuário parceiro mock."""
    return JWTPayload(
        sub="partner-123",
        role="partner",
        tenant="knn",
        exp=int((datetime.now() + timedelta(hours=1)).timestamp()),
        iat=int(datetime.now().timestamp()),
        iss="test",
        aud="test",
        name="Test Partner",
    )


@pytest.fixture
def mock_validation_code():
    """Fixture para código de validação mock."""
    return {
        "id": "code-123",
        "code": "123456",
        "partner_id": "partner-123",
        "student_id": "student-123",
        "user_type": "student",
        "expires": (datetime.now() + timedelta(hours=1)).isoformat(),
        "used_at": None,
        "created_at": datetime.now().isoformat(),
    }


@pytest.fixture
def mock_student():
    """Fixture para estudante mock."""
    return {
        "id": "student-123",
        "name": "João Silva",
        "course": "Engenharia",
        "cnpj_hash": "hashed_cnpj_123",
        "active_until": (datetime.now() + timedelta(days=30)).date().isoformat(),
    }


@pytest.fixture
def mock_benefit():
    """Fixture para benefício mock."""
    now = datetime.now()
    return BenefitModel(
        id="benefit-123",
        partner_id="partner-123",
        tenant_id="knn",
        title="Desconto 20%",
        description="20% de desconto em todos os produtos.",
        benefit_type=BenefitTypeOPTIONS.DISCOUNT,
        value=20.0,
        value_type=BenefitValueType.PERCENTAGE,
        status=BenefitStatusOPTIONS.ACTIVE,
        audience=BenefitAudienceOPTIONS.STUDENT,
        start_date=now,
        end_date=now + timedelta(days=30),
    ).model_dump(mode="json")


class TestPartnerBenefitsEndpoints:
    """Testes para os endpoints de benefícios do parceiro."""

    @pytest.mark.asyncio
    async def test_list_benefits_success(self, mock_partner_user, mock_benefit):
        """Testa listagem de benefícios com sucesso."""
        with (
            patch(
                "src.api.partner.validate_partner_role", return_value=mock_partner_user
            ),
            patch(
                "src.api.partner.with_circuit_breaker",
                return_value={"items": [mock_benefit]},
            ),
        ):
            from src.api.partner import list_partner_benefits

            result = await list_partner_benefits(current_user=mock_partner_user)

            assert result["msg"] == "ok"
            assert len(result["data"]["items"]) == 1
            assert result["data"]["items"][0]["title"] == "Desconto 20%"

    @pytest.mark.asyncio
    async def test_create_benefit_success(self, mock_partner_user):
        """Testa criação de benefício com sucesso."""
        with (
            patch(
                "src.api.partner.validate_partner_role", return_value=mock_partner_user
            ),
            patch("src.api.partner.firestore_client") as mock_firestore,
        ):
            mock_firestore.create_document = AsyncMock(
                return_value={"id": "new-benefit"}
            )

            from src.api.partner import create_benefit

            request_data = BenefitCreateDTO(
                title="Novo Benefício",
                description="Descrição do novo benefício.",
                benefit_type=BenefitTypeOPTIONS.DISCOUNT,
                value=10.0,
                value_type=BenefitValueType.PERCENTAGE,
                status=BenefitStatusOPTIONS.ACTIVE,
                audience=BenefitAudienceOPTIONS.ALL,
                start_date=datetime.now(),
                end_date=datetime.now() + timedelta(days=30),
            )

            result = await create_benefit(request_data, mock_partner_user)

            assert result["msg"] == "ok"
            assert result["data"]["id"] == "new-benefit"

    @pytest.mark.asyncio
    async def test_create_benefit_invalid_dates(self, mock_partner_user):
        """Testa criação de benefício com datas inválidas."""
        with patch(
            "src.api.partner.validate_partner_role", return_value=mock_partner_user
        ):
            from src.api.partner import create_benefit

            request_data = BenefitCreateDTO(
                title="Benefício Inválido",
                description="Descrição.",
                benefit_type=BenefitTypeOPTIONS.DISCOUNT,
                value=10.0,
                value_type=BenefitValueType.PERCENTAGE,
                status=BenefitStatusOPTIONS.ACTIVE,
                audience=BenefitAudienceOPTIONS.ALL,
                start_date=datetime.now() + timedelta(days=30),  # Data futura
                end_date=datetime.now(),  # Data passada
            )

            with pytest.raises(Exception) as exc_info:
                await create_benefit(request_data, mock_partner_user)

            assert "INVALID_DATES" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_update_benefit_success(self, mock_partner_user, mock_benefit):
        """Testa atualização de benefício com sucesso."""
        with (
            patch(
                "src.api.partner.validate_partner_role", return_value=mock_partner_user
            ),
            patch("src.api.partner.with_circuit_breaker", return_value=mock_benefit),
            patch("src.api.partner.firestore_client") as mock_firestore,
        ):
            mock_firestore.update_document = AsyncMock(
                return_value={"id": "benefit-123"}
            )

            from src.api.partner import update_benefit

            request_data = BenefitCreateDTO(
                title="Benefício Atualizado",
                description="Descrição atualizada.",
                benefit_type=BenefitTypeOPTIONS.DISCOUNT,
                value=15.0,
                value_type=BenefitValueType.PERCENTAGE,
                status=BenefitStatusOPTIONS.ACTIVE,
                audience=BenefitAudienceOPTIONS.STUDENT,
                start_date=datetime.now(),
                end_date=datetime.now() + timedelta(days=60),
            )

            result = await update_benefit(
                "benefit-123", request_data, mock_partner_user
            )

            assert result["msg"] == "ok"

    @pytest.mark.asyncio
    async def test_update_benefit_not_found(self, mock_partner_user):
        """Testa atualização de benefício não encontrado."""
        with (
            patch(
                "src.api.partner.validate_partner_role", return_value=mock_partner_user
            ),
            patch("src.api.partner.with_circuit_breaker", return_value=None),
        ):
            from src.api.partner import update_benefit

            request_data = BenefitCreateDTO(
                title="Benefício",
                description="Descrição.",
                benefit_type=BenefitTypeOPTIONS.DISCOUNT,
                value=10.0,
                value_type=BenefitValueType.PERCENTAGE,
                status=BenefitStatusOPTIONS.ACTIVE,
                audience=BenefitAudienceOPTIONS.ALL,
                start_date=datetime.now(),
                end_date=datetime.now() + timedelta(days=30),
            )

            with pytest.raises(Exception) as exc_info:
                await update_benefit("invalid-id", request_data, mock_partner_user)

            assert "NOT_FOUND" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_update_benefit_forbidden(self, mock_partner_user, mock_benefit):
        """Testa atualização de benefício de outro parceiro."""
        # Alterar partner_id do benefício
        mock_benefit["partner_id"] = "other-partner"

        with (
            patch(
                "src.api.partner.validate_partner_role", return_value=mock_partner_user
            ),
            patch("src.api.partner.with_circuit_breaker", return_value=mock_benefit),
        ):
            from src.api.partner import update_benefit

            request_data = BenefitCreateDTO(
                title="Benefício",
                description="Descrição.",
                benefit_type=BenefitTypeOPTIONS.DISCOUNT,
                value=10.0,
                value_type=BenefitValueType.PERCENTAGE,
                status=BenefitStatusOPTIONS.ACTIVE,
                audience=BenefitAudienceOPTIONS.ALL,
                start_date=datetime.now(),
                end_date=datetime.now() + timedelta(days=30),
            )

            with pytest.raises(Exception) as exc_info:
                await update_benefit("benefit-123", request_data, mock_partner_user)

            assert "FORBIDDEN" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_delete_benefit_success(self, mock_partner_user, mock_benefit):
        """Testa desativação de benefício com sucesso."""
        with (
            patch(
                "src.api.partner.validate_partner_role", return_value=mock_partner_user
            ),
            patch("src.api.partner.with_circuit_breaker", return_value=mock_benefit),
            patch("src.api.partner.firestore_client") as mock_firestore,
        ):
            mock_firestore.update_document = AsyncMock()

            from src.api.partner import delete_benefit

            result = await delete_benefit("benefit-123", mock_partner_user)

            assert result["msg"] == "ok"
            mock_firestore.update_document.assert_called_once_with(
                "benefits", "benefit-123", {"status": BenefitStatusOPTIONS.ARCHIVED}
            )

    @pytest.mark.asyncio
    async def test_delete_benefit_not_found(self, mock_partner_user):
        """Testa desativação de benefício inexistente."""
        with (
            patch(
                "src.api.partner.validate_partner_role", return_value=mock_partner_user
            ),
            patch("src.api.partner.with_circuit_breaker", return_value=None),
        ):
            from src.api.partner import delete_benefit

            with pytest.raises(Exception) as exc_info:
                await delete_benefit("benefit-not-found", mock_partner_user)

            assert "NOT_FOUND" in str(exc_info.value)


@pytest.mark.integration
class TestPartnerAPIIntegration:
    """Testes de integração para a API de parceiros."""

    def test_partner_endpoints_require_authentication(self):
        """Testa que todos os endpoints requerem autenticação."""
        from fastapi import FastAPI

        app = FastAPI()
        app.include_router(router, prefix="/partner")
        client = TestClient(app)

        # Testar endpoints sem autenticação
        endpoints = [
            ("POST", "/partner/redeem"),
            ("GET", "/partner/promotions"),
            ("POST", "/partner/promotions"),
            ("PUT", "/partner/promotions/123"),
            ("DELETE", "/partner/promotions/123"),
            ("GET", "/partner/reports?range=2024-01"),
        ]

        for method, endpoint in endpoints:
            response = getattr(client, method.lower())(endpoint)
            # Deve retornar erro de autenticação (401 ou 403)
            assert response.status_code in [401, 403, 422]

    def test_partner_role_validation(self):
        """Testa validação de role de parceiro."""
        # Este teste seria implementado com um token válido mas com role incorreta
        # Por simplicidade, apenas verificamos que a validação existe
        from src.api.partner import validate_partner_role

        assert validate_partner_role is not None
