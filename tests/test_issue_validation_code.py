"""Emissão de código de validação por aluno e funcionário (stage 008).

Usa o ``firestore_client`` de verdade sobre um Firestore falso em memória.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fake_firestore import FakeDatabase
from fastapi import HTTPException

from src.api.employee import create_validation_code as employee_create
from src.api.student import create_validation_code as student_create
from src.auth import JWTPayload
from src.models import ValidationCodeCreationRequest

TENANT = "knn-dev-tenant"
PARTNER = "PTN_AAAAAAAAAAAA"


def _user(role, entity_id):
    now = datetime.now(UTC)
    return JWTPayload(
        sub="uid-test",
        role=role,
        tenant=TENANT,
        exp=int((now + timedelta(hours=1)).timestamp()),
        iat=int(now.timestamp()),
        entity_id=entity_id,
    )


def _partner(*, active=True, tenant=TENANT):
    return {"trade_name": "Parceiro Teste", "tenant_id": tenant, "active": active}


@pytest.fixture
def database():
    db = FakeDatabase(
        {
            "partners": {
                PARTNER: _partner(),
                "PTN_INACTIVE0000": _partner(active=False),
                "PTN_OTHERTENANT0": _partner(tenant="outro-tenant"),
            }
        }
    )
    with patch("src.db.firestore.db", db):
        yield db


@pytest.mark.asyncio
async def test_student_gets_six_digit_code_valid_for_ten_minutes(database):
    before = datetime.now(UTC)

    result = await student_create(
        ValidationCodeCreationRequest(partner_id=PARTNER),
        current_user=_user("student", "STD_4D8FQ2M6V0ZC"),
    )

    assert set(result) == {"code", "expires"}
    assert len(result["code"]) == 6 and result["code"].isdigit()
    expires = datetime.fromisoformat(result["expires"])
    assert expires.tzinfo is not None
    assert timedelta(minutes=9, seconds=55) < expires - before < timedelta(minutes=10, seconds=5)

    stored = database.data["validation_codes"][result["code"]]
    assert stored["student_id"] == "STD_4D8FQ2M6V0ZC"
    assert stored["employee_id"] is None
    assert stored["partner_id"] == PARTNER
    assert stored["tenant_id"] == TENANT
    assert stored["used_at"] is None


@pytest.mark.asyncio
async def test_employee_code_is_tied_to_the_employee(database):
    result = await employee_create(
        ValidationCodeCreationRequest(partner_id=PARTNER),
        current_user=_user("employee", "EMP_4D8FQ2M6V0ZC"),
    )

    stored = database.data["validation_codes"][result["code"]]
    assert stored["employee_id"] == "EMP_4D8FQ2M6V0ZC"
    assert stored["student_id"] is None


@pytest.mark.asyncio
async def test_collision_never_overwrites_a_live_code_and_draws_another(database):
    database.data["validation_codes"] = {"111111": {"partner_id": "PTN_ZZZZZZZZZZZZ"}}
    draws = iter(["111111", "111111", "222222"])

    with patch("src.utils.validation_codes._new_code", lambda: next(draws)):
        result = await student_create(
            ValidationCodeCreationRequest(partner_id=PARTNER),
            current_user=_user("student", "STD_4D8FQ2M6V0ZC"),
        )

    assert result["code"] == "222222"
    assert database.data["validation_codes"]["111111"] == {
        "partner_id": "PTN_ZZZZZZZZZZZZ"
    }
    assert database.data["validation_codes"]["222222"]["partner_id"] == PARTNER


@pytest.mark.asyncio
async def test_gives_up_with_500_after_five_collisions(database):
    database.data["validation_codes"] = {"111111": {"partner_id": "PTN_ZZZZZZZZZZZZ"}}
    calls = []

    def always_taken():
        calls.append(1)
        return "111111"

    with (
        patch("src.utils.validation_codes._new_code", always_taken),
        pytest.raises(HTTPException) as exc,
    ):
        await employee_create(
            ValidationCodeCreationRequest(partner_id=PARTNER),
            current_user=_user("employee", "EMP_4D8FQ2M6V0ZC"),
        )

    assert len(calls) == 5
    assert exc.value.status_code == 500
    assert exc.value.detail["error"]["code"] == "VALIDATION_CODE_CREATION_FAILED"
    assert list(database.data["validation_codes"]) == ["111111"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "partner_id", ["PTN_INACTIVE0000", "PTN_OTHERTENANT0", "PTN_DOESNOTEXIST"]
)
async def test_unknown_inactive_or_foreign_partner_is_404(database, partner_id):
    with pytest.raises(HTTPException) as exc:
        await student_create(
            ValidationCodeCreationRequest(partner_id=partner_id),
            current_user=_user("student", "STD_4D8FQ2M6V0ZC"),
        )

    assert exc.value.status_code == 404
    assert "validation_codes" not in database.data


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("create", "role"), [(student_create, "student"), (employee_create, "employee")]
)
async def test_token_without_entity_id_is_403(database, create, role):
    with pytest.raises(HTTPException) as exc:
        await create(
            ValidationCodeCreationRequest(partner_id=PARTNER),
            current_user=_user(role, None),
        )

    assert exc.value.status_code == 403
    assert "validation_codes" not in database.data
