"""Rotas do parceiro: ``GET /me``, ``POST /redeem`` e ``GET /reports`` (stage 009).

Usa o ``firestore_client`` e o ``UnifiedDatabaseClient`` de verdade sobre um Firestore
falso em memória; a autenticação é trocada por um ``JWTPayload`` montado à mão.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fake_firestore import FakeDatabase
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.partner import router
from src.auth import JWTPayload, get_current_user
from src.db import firestore_client
from src.utils import limiter

TENANT = "knn-dev-tenant"
OTHER_TENANT = "outro-tenant"
PARTNER = "PTN_AAAAAAAAAAAA"
OTHER_PARTNER = "PTN_BBBBBBBBBBBB"
STUDENT = "STD_4D8FQ2M6V0ZC"
EMPLOYEE = "EMP_4D8FQ2M6V0ZC"
CNPJ = "12.345.678/0001-95"


def _user(role="partner", entity_id=PARTNER, tenant=TENANT):
    now = datetime.now(UTC)
    return JWTPayload(
        sub="uid-test",
        role=role,
        tenant=tenant,
        exp=int((now + timedelta(hours=1)).timestamp()),
        iat=int(now.timestamp()),
        entity_id=entity_id,
    )


def _code(
    *,
    partner=PARTNER,
    student=STUDENT,
    employee=None,
    expires=None,
    used_at=None,
    created_at="2026-03-10T12:00:00",
    tenant=TENANT,
):
    return {
        "student_id": None if employee else student,
        "employee_id": employee,
        "partner_id": partner,
        "tenant_id": tenant,
        "created_at": created_at,
        "expires": expires or (datetime.now(UTC) + timedelta(minutes=10)).isoformat(),
        "used_at": used_at,
    }


@pytest.fixture(autouse=True)
def _no_rate_limit():
    limiter.enabled = False
    yield
    limiter.enabled = True


@pytest.fixture
def database():
    db = FakeDatabase(
        {
            "partners": {
                PARTNER: {
                    "tenant_id": TENANT,
                    "trade_name": "Café Teste",
                    "cnpj": CNPJ,
                    "category": "Alimentação",
                    "logo_url": "https://example.test/logo.png",
                    "active": True,
                    "created_at": "2025-06-15T10:00:00+00:00",
                    "contact": {"phone": "1133334444", "email": "contato@example.test"},
                    "address": {"zip": "01001-000", "city": "São Paulo", "state": "SP"},
                    "social_networks": {"instagram": "@cafeteste"},
                },
                OTHER_PARTNER: {
                    "tenant_id": TENANT,
                    "trade_name": "Outro",
                    "cnpj": "11.222.333/0001-81",
                },
            },
            "students": {STUDENT: {"tenant_id": TENANT, "name": "Ana Aluna"}},
            "employees": {EMPLOYEE: {"tenant_id": TENANT, "name": "Eli Funcionário"}},
            "benefits": {
                "BNF_000000000001": {
                    "tenant_id": TENANT,
                    "partner_id": PARTNER,
                    "title": "Zeta",
                    "status": "active",
                },
                "BNF_000000000002": {
                    "tenant_id": TENANT,
                    "partner_id": PARTNER,
                    "title": "alfa",
                    "status": "inactive",
                },
                "BNF_000000000003": {
                    "tenant_id": TENANT,
                    "partner_id": PARTNER,
                    "title": "Beta",
                    "status": "active",
                },
                "BNF_000000000004": {
                    "tenant_id": TENANT,
                    "partner_id": OTHER_PARTNER,
                    "title": "De outro",
                    "status": "active",
                },
                "BNF_000000000005": {
                    "tenant_id": OTHER_TENANT,
                    "partner_id": PARTNER,
                    "title": "Outro tenant",
                    "status": "active",
                },
            },
            "validation_codes": {},
        }
    )
    with patch("src.db.firestore.db", db):
        yield db


def _client(user):
    app = FastAPI()
    app.include_router(router, prefix="/partner")
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


@pytest.fixture
def client(database):
    return _client(_user())


def _error(response):
    return response.json()["detail"]["error"]


# ---------------------------------------------------------------- GET /me


def test_me_returns_the_partner_of_the_token(client):
    response = client.get("/partner/me")

    assert response.status_code == 200
    assert response.json() == {
        "id": PARTNER,
        "trade_name": "Café Teste",
        "cnpj": CNPJ,
        "category": "Alimentação",
        "logo_url": "https://example.test/logo.png",
        "active": True,
        "contact": {
            "phone": "1133334444",
            "whatsapp": None,
            "email": "contato@example.test",
        },
        "address": {
            "zip": "01001-000",
            "street": None,
            "neighborhood": None,
            "city": "São Paulo",
            "state": "SP",
        },
        "social_networks": {
            "instagram": "@cafeteste",
            "facebook": None,
            "website": None,
        },
        "created_at": "2025-06-15T10:00:00+00:00",
        "active_benefits_count": 2,
    }


def test_me_counts_only_active_benefits_of_this_partner_and_tenant(client, database):
    database.data["benefits"]["BNF_000000000003"]["status"] = "inactive"

    assert client.get("/partner/me").json()["active_benefits_count"] == 1


def test_me_tolerates_an_incomplete_document(database):
    database.data["partners"][PARTNER] = {
        "tenant_id": TENANT,
        "trade_name": "Só o nome",
        "address": {"zip": "123"},  # CEP malformado: PartnerModel rejeitaria
        "contact": None,
    }
    database.data["benefits"].clear()

    response = _client(_user()).get("/partner/me")

    assert response.status_code == 200
    body = response.json()
    assert body["trade_name"] == "Só o nome"
    assert (
        body["cnpj"] is None and body["active"] is None and body["created_at"] is None
    )
    assert body["address"]["zip"] == "123"
    assert body["contact"] == {"phone": None, "whatsapp": None, "email": None}
    assert body["active_benefits_count"] == 0


def test_me_is_404_when_the_document_does_not_exist(database):
    response = _client(_user(entity_id="PTN_ZZZZZZZZZZZZ")).get("/partner/me")

    assert response.status_code == 404
    assert _error(response)["code"] == "NOT_FOUND"


def test_me_does_not_read_a_partner_of_another_tenant(database):
    response = _client(_user(tenant=OTHER_TENANT)).get("/partner/me")

    assert response.status_code == 404


def test_me_without_entity_id_is_403(database):
    response = _client(_user(entity_id=None)).get("/partner/me")

    assert response.status_code == 403
    assert _error(response)["code"] == "MISSING_ENTITY_ID"


# ------------------------------------------------------------ POST /redeem


def test_redeem_student_code_without_cnpj(client, database):
    database.data["validation_codes"]["123456"] = _code()
    before = datetime.now(UTC)

    response = client.post("/partner/redeem", json={"code": "123456"})

    assert response.status_code == 200
    body = response.json()
    assert body["msg"] == "ok"
    assert set(body["data"]) == {"user_name", "user_type", "redeemed_at"}
    assert body["data"]["user_name"] == "Ana Aluna"
    assert body["data"]["user_type"] == "student"
    assert datetime.fromisoformat(body["data"]["redeemed_at"]) >= before
    assert "123456" not in response.text and STUDENT not in response.text
    stored = database.data["validation_codes"]["123456"]
    assert stored["used_at"] is not None
    assert stored["redeemed_by_partner_id"] == PARTNER


def test_redeem_employee_code(client, database):
    database.data["validation_codes"]["654321"] = _code(employee=EMPLOYEE)

    response = client.post("/partner/redeem", json={"code": "654321"})

    assert response.status_code == 200
    assert response.json()["data"]["user_name"] == "Eli Funcionário"
    assert response.json()["data"]["user_type"] == "employee"
    assert EMPLOYEE not in response.text
    assert database.data["validation_codes"]["654321"]["used_at"] is not None


def test_redeem_name_falls_back_when_the_user_document_is_gone(client, database):
    database.data["validation_codes"]["123456"] = _code()
    del database.data["students"][STUDENT]

    response = client.post("/partner/redeem", json={"code": "123456"})

    assert response.status_code == 200
    assert response.json()["data"]["user_name"] == "Nome não disponível"


@pytest.mark.parametrize("cnpj", [CNPJ, "12345678000195"])
def test_redeem_accepts_a_matching_cnpj_formatted_or_not(client, database, cnpj):
    database.data["validation_codes"]["123456"] = _code()

    response = client.post("/partner/redeem", json={"code": "123456", "cnpj": cnpj})

    assert response.status_code == 200


def test_redeem_with_a_different_cnpj_is_403_and_keeps_the_code(client, database):
    database.data["validation_codes"]["123456"] = _code()

    response = client.post(
        "/partner/redeem", json={"code": "123456", "cnpj": "11.222.333/0001-81"}
    )

    assert response.status_code == 403
    assert _error(response)["msg"] == "CNPJ não corresponde ao parceiro autenticado."
    assert database.data["validation_codes"]["123456"]["used_at"] is None


def test_redeem_with_a_malformed_cnpj_is_422(client, database):
    response = client.post("/partner/redeem", json={"code": "123456", "cnpj": "123"})

    assert response.status_code == 422


def test_redeem_unknown_other_partner_and_other_tenant_give_the_same_404(
    client, database
):
    database.data["validation_codes"]["222222"] = _code(partner=OTHER_PARTNER)
    database.data["validation_codes"]["333333"] = _code(tenant=OTHER_TENANT)

    responses = [
        client.post("/partner/redeem", json={"code": code})
        for code in ("111111", "222222", "333333")
    ]

    assert [r.status_code for r in responses] == [404, 404, 404]
    assert len({r.text for r in responses}) == 1
    assert _error(responses[0])["msg"] == "Código não encontrado."
    assert database.data["validation_codes"]["222222"]["used_at"] is None
    assert database.data["validation_codes"]["333333"]["used_at"] is None


def test_redeem_already_used_is_409(client, database):
    database.data["validation_codes"]["123456"] = _code(
        used_at="2026-03-10T12:30:00+00:00"
    )

    response = client.post("/partner/redeem", json={"code": "123456"})

    assert response.status_code == 409
    assert _error(response)["code"] == "CODE_ALREADY_USED"


def test_redeeming_twice_gives_200_then_409(client, database):
    database.data["validation_codes"]["123456"] = _code()

    first = client.post("/partner/redeem", json={"code": "123456"})
    second = client.post("/partner/redeem", json={"code": "123456"})

    assert (first.status_code, second.status_code) == (200, 409)


def _past(minutes=1):
    return datetime.now(UTC) - timedelta(minutes=minutes)


@pytest.mark.parametrize(
    "expires",
    [
        pytest.param(_past().isoformat(), id="texto-com-fuso"),
        pytest.param(_past().replace(tzinfo=None).isoformat(), id="texto-sem-fuso"),
        pytest.param(_past(), id="datetime-com-fuso"),
        pytest.param(_past().replace(tzinfo=None), id="datetime-sem-fuso"),
        pytest.param(None, id="ausente"),
        pytest.param("não é data", id="ilegivel"),
    ],
)
def test_redeem_expired_is_410_and_the_code_stays_unused(client, database, expires):
    code = _code()
    code["expires"] = expires
    database.data["validation_codes"]["123456"] = code

    response = client.post("/partner/redeem", json={"code": "123456"})

    assert response.status_code == 410
    assert _error(response)["code"] == "CODE_EXPIRED"
    assert database.data["validation_codes"]["123456"]["used_at"] is None
    assert "redeemed_by_partner_id" not in database.data["validation_codes"]["123456"]


def test_redeem_unexpired_naive_datetime_counts_as_utc(client, database):
    future = (datetime.now(UTC) + timedelta(minutes=5)).replace(tzinfo=None)
    database.data["validation_codes"]["123456"] = _code(expires=future.isoformat())

    assert client.post("/partner/redeem", json={"code": "123456"}).status_code == 200


@pytest.mark.parametrize(
    "code", ["abc", "12345", "1234567", "12 456", "../x", "", "１２３４５６"]
)
def test_redeem_code_outside_six_digits_is_422(client, code):
    assert client.post("/partner/redeem", json={"code": code}).status_code == 422


def test_redeem_without_code_is_422(client):
    assert client.post("/partner/redeem", json={}).status_code == 422


# ----------------------------------------------------------- GET /reports

MARCH = "2026-03"


def _spy_queries(monkeypatch):
    calls = []
    original = firestore_client.query_documents

    async def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return await original(*args, **kwargs)

    monkeypatch.setattr(firestore_client, "query_documents", spy)
    return calls


def test_report_counts_codes_by_created_at_and_redemptions_by_used_at(client, database):
    database.data["validation_codes"].update(
        {
            "100001": _code(
                created_at="2026-03-10T12:00:00", used_at="2026-03-10T12:05:00+00:00"
            ),
            "100002": _code(created_at="2026-03-20T12:00:00+00:00"),
            # criado em fevereiro, usado em março: conta só como resgate de março
            "100003": _code(
                created_at="2026-02-27T12:00:00", used_at="2026-03-02T12:00:00"
            ),
            # criado em março, usado em abril: conta só como código de março
            "100004": _code(
                created_at="2026-03-31T12:00:00", used_at="2026-04-02T12:00:00"
            ),
            "100005": _code(partner=OTHER_PARTNER, created_at="2026-03-10T12:00:00"),
            "100006": _code(tenant=OTHER_TENANT, created_at="2026-03-10T12:00:00"),
        }
    )

    response = client.get("/partner/reports", params={"range": MARCH})

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["period"] == MARCH
    assert data["total_codes"] == 3
    assert data["total_redemptions"] == 2


@pytest.mark.parametrize(
    ("created_at", "inside"),
    [
        ("2026-03-01T02:59:59+00:00", False),  # 28/02 23:59:59 em -03:00
        ("2026-03-01T03:00:00+00:00", True),  # 01/03 00:00:00 em -03:00
        ("2026-04-01T02:59:59+00:00", True),  # 31/03 23:59:59 em -03:00
        ("2026-04-01T03:00:00+00:00", False),  # 01/04 00:00:00 em -03:00
        ("2026-03-01T00:30:00-03:00", True),
        ("2026-03-01T00:00:00", False),  # sem fuso = UTC = 28/02 21:00 em -03:00
    ],
)
def test_report_month_window_is_cut_at_minus_three(
    client, database, created_at, inside
):
    database.data["validation_codes"]["100001"] = _code(created_at=created_at)

    data = client.get("/partner/reports", params={"range": MARCH}).json()["data"]

    assert data["total_codes"] == (1 if inside else 0)


def test_report_reads_datetime_values_with_and_without_timezone(client, database):
    database.data["validation_codes"].update(
        {
            "100001": _code(
                created_at=datetime(2026, 3, 10, 12, 0),  # sem fuso
                used_at=datetime(2026, 3, 10, 13, 0, tzinfo=UTC),
            ),
            "100002": _code(created_at=datetime(2026, 3, 11, 12, 0, tzinfo=UTC)),
        }
    )

    data = client.get("/partner/reports", params={"range": MARCH}).json()["data"]

    assert (data["total_codes"], data["total_redemptions"]) == (2, 1)


def test_report_ignores_missing_or_unreadable_dates(client, database):
    database.data["validation_codes"].update(
        {
            "100001": _code(created_at="ontem", used_at="amanhã"),
            "100002": {**_code(), "created_at": None},
            "100003": _code(created_at="2026-03-10T12:00:00"),
        }
    )

    response = client.get("/partner/reports", params={"range": MARCH})

    assert response.status_code == 200
    data = response.json()["data"]
    assert (data["total_codes"], data["total_redemptions"]) == (1, 0)


def test_report_lists_benefits_without_usage_counts_sorted_by_title(client):
    data = client.get("/partner/reports", params={"range": MARCH}).json()["data"]

    assert data["benefits"] == [
        {"id": "BNF_000000000002", "title": "alfa", "status": "inactive"},
        {"id": "BNF_000000000003", "title": "Beta", "status": "active"},
        {"id": "BNF_000000000001", "title": "Zeta", "status": "active"},
    ]


def test_report_for_a_partner_without_data_is_all_zeros(database):
    response = _client(_user(entity_id="PTN_ZZZZZZZZZZZZ")).get(
        "/partner/reports", params={"range": MARCH}
    )

    assert response.status_code == 200
    assert response.json()["data"] == {
        "period": MARCH,
        "total_codes": 0,
        "total_redemptions": 0,
        "benefits": [],
    }


def test_report_uses_entity_id_not_the_firebase_uid(database):
    database.data["validation_codes"]["100001"] = _code(
        created_at="2026-03-10T12:00:00"
    )
    user = _user()
    assert user.sub != PARTNER

    data = _client(user).get("/partner/reports", params={"range": MARCH}).json()["data"]

    assert data["total_codes"] == 1


def test_report_december_window_ends_on_january_first(client, database):
    database.data["validation_codes"]["100001"] = _code(
        created_at="2026-12-31T20:00:00"
    )
    database.data["validation_codes"]["100002"] = _code(
        created_at="2027-01-01T03:00:00"
    )

    data = client.get("/partner/reports", params={"range": "2026-12"}).json()["data"]

    assert data["total_codes"] == 1


@pytest.mark.parametrize(
    "bad",
    ["2026-13", "2026-00", "abc", "2026-3", "2026-03-01", "0000-01", "２０２６-03", ""],
)
def test_report_invalid_range_is_422(client, bad):
    response = client.get("/partner/reports", params={"range": bad})

    assert response.status_code == 422
    assert _error(response)["code"] == "INVALID_RANGE"


def test_report_without_range_is_422(client):
    assert client.get("/partner/reports").status_code == 422


def test_report_only_queries_by_equality_without_ordering(
    client, database, monkeypatch
):
    calls = _spy_queries(monkeypatch)

    client.get("/partner/reports", params={"range": MARCH})
    client.get("/partner/me")

    assert calls
    for _args, kwargs in calls:
        assert kwargs.get("tenant_id") == TENANT
        assert not kwargs.get("order_by")
        assert all(operator == "==" for _, operator, _ in kwargs["filters"])


def test_report_without_entity_id_is_403(database):
    response = _client(_user(entity_id=None)).get(
        "/partner/reports", params={"range": MARCH}
    )

    assert response.status_code == 403


# ------------------------------------------------------------ papéis (403)

ROUTES = [
    ("get", "/partner/me", None),
    ("post", "/partner/redeem", {"code": "123456"}),
    ("get", f"/partner/reports?range={MARCH}", None),
]


@pytest.mark.parametrize("role", ["student", "employee", "admin"])
@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_other_roles_are_forbidden_on_every_partner_route(
    database, role, method, path, body
):
    client = _client(_user(role=role, entity_id=STUDENT))

    response = getattr(client, method)(path, **({"json": body} if body else {}))

    assert response.status_code == 403
    assert _error(response)["code"] == "FORBIDDEN"
