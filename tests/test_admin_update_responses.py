"""PUT de aluno e de funcionário devolvem a entidade completa (stage 007)."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from src.api.admin_employee import set_employee_individual
from src.api.admin_student import set_student_individual
from src.auth import JWTPayload
from src.models import EntityResponse
from src.models.employee import EmployeeUpdateDTO
from src.models.student import StudentUpdateDTO

TENANT = "knn-dev-tenant"


def _admin():
    now = datetime.now(UTC)
    return JWTPayload(
        sub="uid-test",
        role="admin",
        tenant=TENANT,
        exp=int((now + timedelta(hours=1)).timestamp()),
        iat=int(now.timestamp()),
    )


@pytest.mark.asyncio
async def test_student_put_returns_full_student_model():
    now = datetime.now(UTC)
    stored = {
        "name": "Ana B",
        "tenant_id": TENANT,
        "book": "Book 1",
        "contact": {"email": "ana@example.com", "phone": "11999990000"},
        "active_until": now + timedelta(days=30),
        "created_at": now,
        "updated_at": now,
    }
    with (
        patch("src.api.admin_student.verify_existence", AsyncMock()),
        patch(
            "src.api.admin_student.update_entity",
            AsyncMock(return_value=EntityResponse(data={"name": "Ana B"}, msg="ok")),
        ),
        patch("src.api.admin_student.firestore_client") as fs,
    ):
        fs.get_document = AsyncMock(return_value=stored)

        result = await set_student_individual(
            id="STD_000000000001",
            data=StudentUpdateDTO(name="Ana B"),
            current_user=_admin(),
        )

    fs.get_document.assert_awaited_once_with(
        "students", "STD_000000000001", tenant_id=TENANT
    )
    assert result.data.id == "STD_000000000001"
    assert result.data.student_name == "Ana B"
    assert result.data.student_phone == "11999990000"


@pytest.mark.asyncio
async def test_employee_put_reads_documents_with_the_tenant():
    now = datetime.now(UTC)
    stored = {
        "created_at": now,
        "updated_at": now,
        "tenant_id": TENANT,
        "email": "func@example.com",
        "role": "teacher",
        "name": "Bia B",
    }
    with (
        patch("src.api.admin_employee.firestore_client") as fs,
        patch("src.api.admin_employee.update_entity", AsyncMock()) as update,
    ):
        fs.get_document = AsyncMock(return_value=stored)

        result = await set_employee_individual(
            id="EMP_000000000001",
            employee_data=EmployeeUpdateDTO(name="Bia B"),
            current_user=_admin(),
        )

    sent = update.await_args.kwargs["model"].model_dump(exclude_unset=True)
    assert sent == {"name": "Bia B"}
    assert fs.get_document.await_count == 2
    for call in fs.get_document.await_args_list:
        assert call.kwargs["tenant_id"] == TENANT
    assert result.data.name == "Bia B"
