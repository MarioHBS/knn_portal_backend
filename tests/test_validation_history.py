"""Histórico de códigos usados: GET /student/history e /employee/me/history (stage 008).

Usa o ``firestore_client`` de verdade sobre um Firestore falso em memória.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fake_firestore import FakeDatabase
from fastapi import HTTPException

from src.api.employee import get_employee_validation_history
from src.api.student import get_student_validation_history
from src.auth import JWTPayload

TENANT = "knn-dev-tenant"
STUDENT = "STD_4D8FQ2M6V0ZC"
EMPLOYEE = "EMP_4D8FQ2M6V0ZC"
NOW = datetime(2026, 10, 27, 12, 0, tzinfo=UTC)


def _user(role, entity_id, tenant=TENANT):
    now = datetime.now(UTC)
    return JWTPayload(
        sub="uid-do-firebase",
        role=role,
        tenant=tenant,
        exp=int((now + timedelta(hours=1)).timestamp()),
        iat=int(now.timestamp()),
        entity_id=entity_id,
    )


def _code(*, partner="PTN_AAAAAAAAAAAA", used_at=None, tenant=TENANT, **owner):
    return {
        "partner_id": partner,
        "tenant_id": tenant,
        "expires": NOW.isoformat(),
        "created_at": NOW.isoformat(),
        "used_at": used_at,
        **owner,
    }


@pytest.fixture
def database():
    db = FakeDatabase(
        {
            "partners": {
                "PTN_AAAAAAAAAAAA": {"trade_name": "Parceiro A", "tenant_id": TENANT},
                "PTN_BBBBBBBBBBBB": {"trade_name": "Parceiro B", "tenant_id": TENANT},
            },
            "validation_codes": {
                "111111": _code(student_id=STUDENT, used_at=NOW - timedelta(days=2)),
                "222222": _code(
                    student_id=STUDENT,
                    partner="PTN_BBBBBBBBBBBB",
                    used_at=NOW - timedelta(days=1),
                ),
                "333333": _code(student_id=STUDENT),  # gerado e nunca usado
                "444444": _code(student_id="STD_OTHERSTUDENT", used_at=NOW),
                "555555": _code(student_id=STUDENT, used_at=NOW, tenant="outro-tenant"),
                "666666": _code(
                    employee_id=EMPLOYEE,
                    partner="PTN_GONE00000000",
                    used_at=NOW - timedelta(hours=1),
                ),
                "777777": _code(employee_id="EMP_OTHEREMPLOYEE", used_at=NOW),
            },
        }
    )
    with patch("src.db.firestore.db", db):
        yield db


@pytest.mark.asyncio
async def test_student_history_has_only_own_used_codes_newest_first(database):
    result = await get_student_validation_history(
        current_user=_user("student", STUDENT)
    )

    assert result["msg"] == "ok"
    assert result["data"]["total"] == 2
    assert [(h["partner"]["id"], h["partner"]["name"]) for h in result["data"]["history"]] == [
        ("PTN_BBBBBBBBBBBB", "Parceiro B"),
        ("PTN_AAAAAAAAAAAA", "Parceiro A"),
    ]


@pytest.mark.asyncio
async def test_history_never_exposes_the_code(database):
    result = await get_student_validation_history(
        current_user=_user("student", STUDENT)
    )

    for entry in result["data"]["history"]:
        assert set(entry) == {"used_at", "partner"}
    assert "111111" not in str(result)


@pytest.mark.asyncio
async def test_employee_history_is_keyed_by_entity_id_and_names_missing_partner(database):
    result = await get_employee_validation_history(
        current_user=_user("employee", EMPLOYEE)
    )

    assert result["data"]["total"] == 1
    assert result["data"]["history"][0]["partner"] == {
        "id": "PTN_GONE00000000",
        "name": "Parceiro não encontrado",
    }


@pytest.mark.asyncio
async def test_history_is_empty_when_nothing_was_used(database):
    result = await get_student_validation_history(
        current_user=_user("student", "STD_NEVERUSED000")
    )

    assert result["data"] == {"history": [], "total": 0}


@pytest.mark.asyncio
async def test_history_is_capped_at_fifty_entries(database):
    for number in range(60):
        database.data["validation_codes"][f"9{number:05d}"] = _code(
            student_id="STD_HEAVYUSER000", used_at=NOW + timedelta(minutes=number)
        )

    result = await get_student_validation_history(
        current_user=_user("student", "STD_HEAVYUSER000")
    )

    assert result["data"]["total"] == 50


@pytest.mark.asyncio
async def test_history_does_not_leak_other_tenants(database):
    result = await get_student_validation_history(
        current_user=_user("student", STUDENT, tenant="outro-tenant")
    )

    assert result["data"]["total"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("route", "role"),
    [
        (get_student_validation_history, "student"),
        (get_employee_validation_history, "employee"),
    ],
)
async def test_token_without_entity_id_is_403(database, route, role):
    with pytest.raises(HTTPException) as exc:
        await route(current_user=_user(role, None))

    assert exc.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("route", "role"),
    [
        (get_student_validation_history, "student"),
        (get_employee_validation_history, "employee"),
    ],
)
async def test_database_failure_is_a_500_server_error(database, route, role):
    entity_id = STUDENT if role == "student" else EMPLOYEE
    with (
        patch(
            "src.utils.validation_history.firestore_client.query_documents",
            side_effect=Exception("Database error"),
        ),
        pytest.raises(HTTPException) as exc,
    ):
        await route(current_user=_user(role, entity_id))

    assert exc.value.status_code == 500
    assert exc.value.detail["error"]["code"] == "SERVER_ERROR"

