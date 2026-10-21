"""Testes do endpoint GET /v1/employee/me (stage 007)."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from src.api.employee import get_employee_profile
from src.auth import JWTPayload, validate_employee_role


def _user(role: str = "employee", entity_id: str | None = "EMP_4D8FQ2M6V0ZC"):
    now = datetime.now(UTC)
    return JWTPayload(
        sub="uid-test",
        role=role,
        tenant="knn-dev-tenant",
        exp=int((now + timedelta(hours=1)).timestamp()),
        iat=int(now.timestamp()),
        entity_id=entity_id,
    )


def _employee_doc():
    now = datetime.now(UTC)
    return {
        "created_at": now,
        "updated_at": now,
        "tenant_id": "knn-dev-tenant",
        "email": "func@example.com",
        "phone": "11999990000",
        "active": True,
        "role": "teacher",
        "name": "Funcionária Teste",
        "zip": "01001000",
    }


@pytest.mark.asyncio
async def test_employee_me_returns_own_document():
    with patch("src.api.employee.firestore_client") as fs:
        fs.get_document = AsyncMock(return_value=_employee_doc())

        result = await get_employee_profile(current_user=_user())

    fs.get_document.assert_awaited_once_with(
        "employees", "EMP_4D8FQ2M6V0ZC", tenant_id="knn-dev-tenant"
    )
    assert result.id == "EMP_4D8FQ2M6V0ZC"
    assert result.name == "Funcionária Teste"
    assert result.contact.email == "func@example.com"


@pytest.mark.asyncio
async def test_employee_me_not_found_is_404():
    with patch("src.api.employee.firestore_client") as fs:
        fs.get_document = AsyncMock(return_value=None)

        with pytest.raises(HTTPException) as exc:
            await get_employee_profile(current_user=_user())

    assert exc.value.status_code == 404
    assert exc.value.detail["error"]["code"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_employee_me_without_entity_id_is_403():
    with patch("src.api.employee.firestore_client") as fs:
        fs.get_document = AsyncMock(return_value=_employee_doc())

        with pytest.raises(HTTPException) as exc:
            await get_employee_profile(current_user=_user(entity_id=None))

    assert exc.value.status_code == 403
    fs.get_document.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["student", "partner", "admin"])
async def test_employee_me_rejects_other_roles(role):
    with pytest.raises(HTTPException) as exc:
        await validate_employee_role(token=_user(role=role))

    assert exc.value.status_code == 403
