"""GET /v1/employee/benefits e o leitor de benefícios compartilhado (stage 008).

Usa o ``firestore_client`` de verdade sobre um Firestore falso em memória.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fake_firestore import FakeDatabase

from src.api.employee import list_benefits as employee_benefits
from src.api.student import list_benefits as student_benefits
from src.auth import JWTPayload
from src.utils.benefits_reader import (
    EMPLOYEE_AUDIENCES,
    STUDENT_AUDIENCES,
    audience_includes,
)

TENANT = "knn-dev-tenant"


def _user(role):
    now = datetime.now(UTC)
    return JWTPayload(
        sub="uid-do-firebase",
        role=role,
        tenant=TENANT,
        exp=int((now + timedelta(hours=1)).timestamp()),
        iat=int(now.timestamp()),
        entity_id="EMP_4D8FQ2M6V0ZC" if role == "employee" else "STD_4D8FQ2M6V0ZC",
    )


def _benefit(partner_id, *, status="active", audience=("student", "employee"),
             category=None, title="Desconto", tenant=TENANT):
    now = datetime.now(UTC)
    return {
        "partner_id": partner_id,
        "tenant_id": tenant,
        "title": title,
        "description": "Descrição do benefício",
        "configuration": {"value": 10, "value_type": "percentage"},
        "tags": ["a", "b", "c"],
        "valid_from": now - timedelta(days=1),
        "valid_until": now + timedelta(days=30),
        "created_at": now,
        "updated_at": now,
        "status": status,
        "type": "discount",
        "audience": list(audience) if not isinstance(audience, str) else audience,
        **({"category": category} if category else {}),
    }


@pytest.fixture
def database():
    db = FakeDatabase(
        {
            "partners": {
                "PTN_ACTIVE000000": {"active": True, "tenant_id": TENANT},
                "PTN_INACTIVE0000": {"active": False, "tenant_id": TENANT},
            },
            "benefits": {
                "BNF_BOTH00000000": _benefit("PTN_ACTIVE000000", title="Para os dois"),
                "BNF_EMPLOYEE0000": _benefit(
                    "PTN_ACTIVE000000", audience=("employee",), title="Só funcionário"
                ),
                "BNF_STUDENT00000": _benefit(
                    "PTN_ACTIVE000000", audience=("student",), title="Só aluno"
                ),
                "BNF_ALL000000000": _benefit(
                    "PTN_ACTIVE000000", audience="all", title="Todos", category="Saúde"
                ),
                "BNF_INACTIVE0000": _benefit(
                    "PTN_ACTIVE000000", status="inactive", title="Inativo"
                ),
                "BNF_DEADPARTNER0": _benefit("PTN_INACTIVE0000", title="Parceiro inativo"),
                "BNF_OTHERTENANT0": _benefit(
                    "PTN_ACTIVE000000", tenant="outro-tenant", title="Outro tenant"
                ),
            },
        }
    )
    with patch("src.db.firestore.db", db):
        yield db


def _titles(response):
    return sorted(b.title for b in response.data)


@pytest.mark.asyncio
async def test_employee_sees_employee_and_all_audience_only(database):
    response = await employee_benefits(
        cat=None, limit=50, offset=0, current_user=_user("employee")
    )

    assert _titles(response) == ["Para os dois", "Só funcionário", "Todos"]


@pytest.mark.asyncio
async def test_student_route_keeps_its_audience_through_the_shared_reader(database):
    response = await student_benefits(
        cat=None, limit=50, offset=0, current_user=_user("student")
    )

    assert _titles(response) == ["Para os dois", "Só aluno", "Todos"]


@pytest.mark.asyncio
async def test_category_filter_is_case_insensitive(database):
    response = await employee_benefits(
        cat="saúde", limit=50, offset=0, current_user=_user("employee")
    )

    assert _titles(response) == ["Todos"]


@pytest.mark.asyncio
async def test_pagination_is_applied_after_filtering(database):
    page = await employee_benefits(
        cat=None, limit=2, offset=2, current_user=_user("employee")
    )
    first = await employee_benefits(
        cat=None, limit=2, offset=0, current_user=_user("employee")
    )

    assert len(first.data) == 2
    assert len(page.data) == 1
    assert {b.id for b in first.data}.isdisjoint({b.id for b in page.data})


@pytest.mark.asyncio
async def test_no_active_partner_gives_empty_list(database):
    database.data["partners"]["PTN_ACTIVE000000"]["active"] = False

    response = await employee_benefits(
        cat=None, limit=50, offset=0, current_user=_user("employee")
    )

    assert response.data == []


@pytest.mark.parametrize(
    ("audience", "accepted", "expected"),
    [
        ("all", EMPLOYEE_AUDIENCES, True),
        (["employees"], EMPLOYEE_AUDIENCES, True),
        (["student"], EMPLOYEE_AUDIENCES, False),
        ("employee", STUDENT_AUDIENCES, False),
        (None, STUDENT_AUDIENCES, False),
        (42, STUDENT_AUDIENCES, False),
    ],
)
def test_audience_includes(audience, accepted, expected):
    assert audience_includes(audience, accepted) is expected
