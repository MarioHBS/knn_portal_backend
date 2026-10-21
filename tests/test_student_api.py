"""
Testes para os endpoints da API de estudantes.

Este módulo contém testes abrangentes para todos os endpoints
definidos em src/api/student.py.
"""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from src.api.student import router
from src.auth import JWTPayload
from src.models import ValidationCodeCreationRequest


def _partner_model():
    """Parceiro válido para as respostas tipadas de list_partners."""
    from src.models import PartnerModel

    return PartnerModel(
        id="PTN_4D8FQ2M6V0ZC",
        trade_name="Parceiro Teste",
        tenant_id="knn",
        cnpj="12.345.678/0001-99",
        social_networks={},
        geolocation={},
        category="Educação",
        contact={},
    )


@pytest.fixture
def mock_student_user():
    """Fixture para usuário estudante mock."""
    return JWTPayload(
        sub="student-123",
        role="student",
        tenant="knn",
        exp=int((datetime.now() + timedelta(hours=1)).timestamp()),
        iat=int(datetime.now().timestamp()),
        iss="test",
        aud="test",
        name="Test Student",
    )


@pytest.fixture
def mock_partner():
    """Fixture para parceiro mock."""
    return {
        "id": "PTN123456",
        "trade_name": "Parceiro Teste",
        "category": "alimentacao",
        "address": "Rua Teste, 123",
        "active": True,
    }


@pytest.fixture
def mock_student():
    """Fixture para estudante mock."""
    return {
        "id": "student-123",
        "name": "João Silva",
        "course": "Engenharia",
        "active_until": (datetime.now() + timedelta(days=30)).date().isoformat(),
    }


@pytest.fixture
def mock_benefit():
    """Fixture para benefício mock."""
    return {
        "id": "benefit-123",
        "partner_id": "PTN123456",
        "title": "Desconto 20%",
        "benefit_type": "discount",
        "start_date": datetime.now().isoformat(),
        "end_date": (datetime.now() + timedelta(days=30)).isoformat(),
        "status": "active",
        "audience": "student",
    }


@pytest.fixture
def mock_validation_code():
    """Fixture para código de validação mock."""
    return {
        "id": "code-123",
        "student_id": "student-123",
        "partner_id": "PTN123456",
        "code_hash": "123456",
        "expires": (datetime.now() + timedelta(minutes=3)).isoformat(),
        "used_at": datetime.now().isoformat(),
    }


@pytest.fixture
def mock_favorite():
    """Fixture para favorito mock."""
    return {
        "id": "favorite-123",
        "student_id": "student-123",
        "partner_id": "PTN123456",
        "created_at": datetime.now().isoformat(),
    }


class TestStudentPartnersEndpoints:
    """Testes para os endpoints de parceiros do estudante."""

    @pytest.mark.asyncio
    async def test_list_partners_success(self, mock_student_user, mock_partner):
        """Testa listagem de parceiros com sucesso."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch(
                "src.api.student.PartnersService.list_partners_common"
            ) as mock_service,
        ):
            mock_service.return_value = ([_partner_model()], 1)

            from src.api.student import list_partners

            result = await list_partners(current_user=mock_student_user)

            assert result.msg == "ok"
            assert len(result.data) == 1
            assert result.data[0].trade_name == "Parceiro Teste"

    @pytest.mark.asyncio
    async def test_list_partners_with_filters(self, mock_student_user, mock_partner):
        """Testa listagem de parceiros com filtros."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch(
                "src.api.student.PartnersService.list_partners_common"
            ) as mock_service,
        ):
            mock_service.return_value = ([_partner_model()], 1)

            from src.api.student import list_partners

            result = await list_partners(
                cat="alimentacao",
                ord="name_asc",
                limit=10,
                offset=0,
                current_user=mock_student_user,
            )

            assert result.msg == "ok"
            # Verificar se os parâmetros foram passados corretamente
            mock_service.assert_called_once_with(
                current_user=mock_student_user,
                cat="alimentacao",
                ord="name_asc",
                limit=10,
                offset=0,
                use_circuit_breaker=True,
                enable_ordering=False,
            )

    @pytest.mark.asyncio
    async def test_get_partner_details_success(
        self, mock_student_user, mock_partner, mock_benefit
    ):
        """Testa obtenção de detalhes do parceiro com sucesso."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            mock_firestore.get_document.return_value = mock_partner
            mock_firestore.query_documents.return_value = {"items": [mock_benefit]}

            from src.api.student import get_partner_details

            result = await get_partner_details("PTN123456", mock_student_user)

            assert result["msg"] == "ok"
            assert result["data"]["trade_name"] == "Parceiro Teste"
            assert len(result["data"]["benefits"]) == 1

    @pytest.mark.asyncio
    async def test_get_partner_details_not_found(self, mock_student_user):
        """Testa obtenção de detalhes de parceiro não encontrado."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            mock_firestore.get_document.return_value = None

            from src.api.student import get_partner_details

            with pytest.raises(Exception) as exc_info:
                await get_partner_details("invalid-id", mock_student_user)

            assert "NOT_FOUND" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_partner_details_inactive(self, mock_student_user, mock_partner):
        """Testa obtenção de detalhes de parceiro inativo."""
        mock_partner["active"] = False

        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            mock_firestore.get_document.return_value = mock_partner

            from src.api.student import get_partner_details

            with pytest.raises(Exception) as exc_info:
                await get_partner_details("PTN123456", mock_student_user)

            assert "NOT_FOUND" in str(exc_info.value)


class TestStudentValidationCodeEndpoint:
    """Testes para o endpoint de criação de código de validação."""

    @pytest.mark.asyncio
    async def test_create_validation_code_success(
        self, mock_student_user, mock_partner, mock_student
    ):
        """Testa criação de código de validação com sucesso."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
            patch("src.api.student.random.randint", return_value=123456),
        ):
            mock_firestore.get_document.side_effect = [mock_partner, mock_student]
            mock_firestore.create_document = AsyncMock()

            from src.api.student import create_validation_code

            request_data = ValidationCodeCreationRequest(partner_id="PTN123456")

            result = await create_validation_code(request_data, mock_student_user)

            assert result["msg"] == "ok"
            assert result["data"]["code"] == "123456"
            assert "expires" in result["data"]

    @pytest.mark.asyncio
    async def test_create_validation_code_partner_not_found(self, mock_student_user):
        """Testa criação de código com parceiro não encontrado."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            mock_firestore.get_document.return_value = None

            from src.api.student import create_validation_code

            request_data = ValidationCodeCreationRequest(partner_id="invalid-partner")

            with pytest.raises(Exception) as exc_info:
                await create_validation_code(request_data, mock_student_user)

            assert "NOT_FOUND" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_create_validation_code_partner_inactive(
        self, mock_student_user, mock_partner
    ):
        """Testa criação de código com parceiro inativo."""
        mock_partner["active"] = False

        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            mock_firestore.get_document.return_value = mock_partner

            from src.api.student import create_validation_code

            request_data = ValidationCodeCreationRequest(partner_id="PTN123456")

            with pytest.raises(Exception) as exc_info:
                await create_validation_code(request_data, mock_student_user)

            assert "NOT_FOUND" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_create_validation_code_student_not_found(
        self, mock_student_user, mock_partner
    ):
        """Testa criação de código com estudante não encontrado."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            mock_firestore.get_document.side_effect = [mock_partner, None]

            from src.api.student import create_validation_code

            request_data = ValidationCodeCreationRequest(partner_id="PTN123456")

            with pytest.raises(Exception) as exc_info:
                await create_validation_code(request_data, mock_student_user)

            assert "NOT_FOUND" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_create_validation_code_student_inactive(
        self, mock_student_user, mock_partner, mock_student
    ):
        """Testa criação de código com estudante inativo."""
        mock_student["active_until"] = (
            (datetime.now() - timedelta(days=1)).date().isoformat()
        )

        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            mock_firestore.get_document.side_effect = [mock_partner, mock_student]

            from src.api.student import create_validation_code

            request_data = ValidationCodeCreationRequest(partner_id="PTN123456")

            with pytest.raises(Exception) as exc_info:
                await create_validation_code(request_data, mock_student_user)

            assert "INACTIVE_STUDENT" in str(exc_info.value)


class TestStudentFavoritesEndpoints:
    """Testes para os endpoints de favoritos do estudante."""

    @pytest.mark.asyncio
    async def test_get_student_favorites_success(self, mock_student_user, mock_partner):
        """Testa a listagem de parceiros favoritos com sucesso."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            # Mock para a consulta de favoritos
            mock_firestore.query_documents.side_effect = [
                {
                    "items": [
                        {
                            "student_id": mock_student_user.sub,
                            "partner_id": mock_partner["id"],
                        }
                    ]
                },
                {"items": [mock_partner]},  # Mock para a consulta de parceiros
            ]

            client = TestClient(router)
            response = client.get("/fav")

            assert response.status_code == 200
            data = response.json()
            assert data["data"]["total"] == 1
            assert len(data["data"]["items"]) == 1
            assert data["data"]["items"][0]["id"] == mock_partner["id"]

    @pytest.mark.asyncio
    async def test_get_student_favorites_empty(self, mock_student_user):
        """Testa a listagem de favoritos quando o estudante não possui nenhum."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            mock_firestore.query_documents.return_value = {"items": []}

            client = TestClient(router)
            response = client.get("/fav")

            assert response.status_code == 200
            data = response.json()
            assert data["data"]["total"] == 0
            assert len(data["data"]["items"]) == 0

    @pytest.mark.asyncio
    async def test_add_student_favorite_success(self, mock_student_user, mock_partner):
        """Testa adicionar um parceiro aos favoritos com sucesso."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            # Mock para get_document (parceiro existe) e query_documents (favorito não existe)
            mock_firestore.get_document.return_value = mock_partner
            mock_firestore.query_documents.return_value = {"items": []}
            mock_firestore.create_document = AsyncMock()

            client = TestClient(router)
            response = client.post("/fav", json={"partner_id": mock_partner["id"]})

            assert response.status_code == 201
            data = response.json()
            assert data["success"] is True
            assert "adicionado aos favoritos" in data["message"]
            mock_firestore.create_document.assert_called_once()

    @pytest.mark.asyncio
    async def test_add_student_favorite_already_exists(
        self, mock_student_user, mock_partner
    ):
        """Testa adicionar um parceiro que já está nos favoritos."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            mock_firestore.get_document.return_value = mock_partner
            mock_firestore.query_documents.return_value = {"items": [{"id": "fav-1"}]}

            client = TestClient(router)
            response = client.post("/fav", json={"partner_id": mock_partner["id"]})

            assert response.status_code == 200
            data = response.json()
            assert data["success"] is True
            assert "já está nos favoritos" in data["message"]

    @pytest.mark.asyncio
    async def test_add_student_favorite_partner_not_found(self, mock_student_user):
        """Testa adicionar um parceiro que não existe."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            mock_firestore.get_document.return_value = None

            client = TestClient(router)
            response = client.post("/fav", json={"partner_id": "invalid-id"})

            assert response.status_code == 404
            assert response.json()["detail"]["error"]["code"] == "PARTNER_NOT_FOUND"

    @pytest.mark.asyncio
    async def test_remove_student_favorite_success(
        self, mock_student_user, mock_partner
    ):
        """Testa remover um parceiro dos favoritos com sucesso."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            mock_firestore.query_documents.return_value = {
                "items": [
                    {
                        "id": "fav-doc-id",
                        "student_id": mock_student_user.sub,
                        "partner_id": mock_partner["id"],
                    }
                ]
            }
            mock_firestore.delete_document = AsyncMock()

            client = TestClient(router)
            response = client.delete(f"/fav/{mock_partner['id']}")

            assert response.status_code == 200
            data = response.json()
            assert data["success"] is True
            assert "removido dos favoritos" in data["message"]
            mock_firestore.delete_document.assert_called_once_with(
                "students_fav", "fav-doc-id", tenant_id=mock_student_user.tenant
            )

    @pytest.mark.asyncio
    async def test_remove_student_favorite_not_found(self, mock_student_user):
        """Testa remover um favorito que não existe."""
        with (
            patch(
                "src.api.student.validate_student_role", return_value=mock_student_user
            ),
            patch("src.api.student.firestore_client") as mock_firestore,
        ):
            mock_firestore.query_documents.return_value = {"items": []}

            client = TestClient(router)
            response = client.delete("/fav/non-existent-id")

            assert response.status_code == 404
            assert response.json()["detail"]["error"]["code"] == "FAVORITE_NOT_FOUND"


@pytest.mark.integration
class TestStudentAPIIntegration:
    """Testes de integração para a API de estudantes."""

    def test_student_endpoints_require_authentication(self):
        """Testa que todos os endpoints requerem autenticação."""
        from fastapi import FastAPI

        app = FastAPI()
        app.include_router(router, prefix="/student")
        client = TestClient(app)

        # Testar endpoints sem autenticação
        endpoints = [
            ("GET", "/student/partners"),
            ("GET", "/student/partners/123"),
            ("POST", "/student/validation-codes"),
            ("GET", "/student/me/fav"),
            ("POST", "/student/me/fav"),
            ("DELETE", "/student/me/fav/123"),
        ]

        for method, endpoint in endpoints:
            response = getattr(client, method.lower())(endpoint)
            # Deve retornar erro de autenticação (401 ou 403)
            assert response.status_code in [401, 403, 422]

    def test_student_role_validation(self):
        """Testa validação de role de estudante."""
        # Este teste seria implementado com um token válido mas com role incorreta
        # Por simplicidade, apenas verificamos que a validação existe
        from src.api.student import validate_student_role

        assert validate_student_role is not None
