"""Isolamento de papéis nas rotas de aluno e funcionário (stage 008).

Passa pelo HTTP de verdade (TestClient); só o ``get_current_user`` é trocado, para
entregar um token de cada papel. Uma rota do papel errado tem de dar 403 antes de
tocar no banco.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from src.auth import JWTPayload, get_current_user
from src.main import app

PARTNER_BODY = {"partner_id": "PTN_AAAAAAAAAAAA"}

STUDENT_ROUTES = [
    ("GET", "/v1/student/fav", None),
    ("POST", "/v1/student/fav", PARTNER_BODY),
    ("DELETE", "/v1/student/fav/PTN_AAAAAAAAAAAA", None),
    ("POST", "/v1/student/validation-codes", PARTNER_BODY),
    ("GET", "/v1/student/history", None),
    ("GET", "/v1/student/benefits", None),
]
EMPLOYEE_ROUTES = [
    ("GET", "/v1/employee/me/fav", None),
    ("POST", "/v1/employee/me/fav", PARTNER_BODY),
    ("DELETE", "/v1/employee/me/fav/PTN_AAAAAAAAAAAA", None),
    ("POST", "/v1/employee/validation-codes", PARTNER_BODY),
    ("GET", "/v1/employee/me/history", None),
    ("GET", "/v1/employee/benefits", None),
]


def _token(role):
    now = datetime.now(UTC)
    return JWTPayload(
        sub="uid-do-firebase",
        role=role,
        tenant="knn-dev-tenant",
        exp=int((now + timedelta(hours=1)).timestamp()),
        iat=int(now.timestamp()),
        entity_id=None if role == "admin" else "ENTITY_ID_NOT_USED",
    )


@pytest.fixture
def client_as():
    def make(role):
        app.dependency_overrides[get_current_user] = lambda: _token(role)
        return TestClient(app)

    yield make
    app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize(("method", "path", "body"), STUDENT_ROUTES)
@pytest.mark.parametrize("role", ["employee", "partner", "admin"])
def test_student_routes_refuse_other_roles(client_as, role, method, path, body):
    response = client_as(role).request(method, path, json=body)

    assert response.status_code == 403
    assert response.json()["detail"]["error"]["code"] == "FORBIDDEN"


@pytest.mark.parametrize(("method", "path", "body"), EMPLOYEE_ROUTES)
@pytest.mark.parametrize("role", ["student", "partner", "admin"])
def test_employee_routes_refuse_other_roles(client_as, role, method, path, body):
    response = client_as(role).request(method, path, json=body)

    assert response.status_code == 403
    assert response.json()["detail"]["error"]["code"] == "FORBIDDEN"


def test_removed_dead_route_is_gone_and_new_routes_exist():
    routes = {(m, r.path) for r in app.routes for m in getattr(r, "methods", ())}

    assert ("GET", "/v1/student/history") in routes
    assert ("GET", "/v1/employee/benefits") in routes
    assert ("GET", "/v1/employee/me/history") in routes
    # Só uma rota GET /me/fav no funcionário (a duplicada morta foi removida).
    fav_gets = [
        r for r in app.routes
        if getattr(r, "path", "") == "/v1/employee/me/fav" and "GET" in r.methods
    ]
    assert len(fav_gets) == 1
