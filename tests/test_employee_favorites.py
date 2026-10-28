"""Favoritos do funcionário: GET/POST/DELETE /v1/employee/me/fav (stage 008).

Usa o ``firestore_client`` de verdade sobre um Firestore falso em memória: um mock
solto aceitaria chamadas com a assinatura errada, que foi justamente o defeito.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fake_firestore import FakeDatabase
from fastapi import HTTPException

from src.api.employee import (
    add_employee_favorite,
    get_employee_favorites,
    remove_employee_favorite,
)
from src.auth import JWTPayload
from src.models import FavoriteRequest

TENANT = "knn-dev-tenant"
EMPLOYEE = "EMP_4D8FQ2M6V0ZC"


def _user(entity_id=EMPLOYEE, tenant=TENANT):
    now = datetime.now(UTC)
    return JWTPayload(
        sub="uid-do-firebase",
        role="employee",
        tenant=tenant,
        exp=int((now + timedelta(hours=1)).timestamp()),
        iat=int(now.timestamp()),
        entity_id=entity_id,
    )


def _partner(*, active=True, tenant=TENANT):
    return {
        "trade_name": "Parceiro Teste",
        "tenant_id": tenant,
        "cnpj": "12.345.678/0001-99",
        "social_networks": {},
        "geolocation": {},
        "category": "Educação",
        "contact": {},
        "active": active,
    }


@pytest.fixture
def database():
    db = FakeDatabase(
        {
            "partners": {
                "PTN_AAAAAAAAAAAA": _partner(),
                "PTN_BBBBBBBBBBBB": _partner(),
                "PTN_INACTIVE0000": _partner(active=False),
                "PTN_OTHERTENANT0": _partner(tenant="outro-tenant"),
            }
        }
    )
    with patch("src.db.firestore.db", db):
        yield db


@pytest.mark.asyncio
async def test_list_is_empty_without_favorites(database):
    result = await get_employee_favorites(current_user=_user())

    assert result == {"data": [], "msg": "ok"}


@pytest.mark.asyncio
async def test_add_creates_one_document_keyed_by_entity_id_not_firebase_uid(database):
    response = await add_employee_favorite(
        FavoriteRequest(partner_id="PTN_AAAAAAAAAAAA"), current_user=_user()
    )

    assert response.success is True
    assert response.favorites_count == 1
    assert list(database.data["employees_fav"]) == [f"{EMPLOYEE}_PTN_AAAAAAAAAAAA"]
    doc = database.data["employees_fav"][f"{EMPLOYEE}_PTN_AAAAAAAAAAAA"]
    assert doc["employee_id"] == EMPLOYEE
    assert doc["partner_id"] == "PTN_AAAAAAAAAAAA"
    assert doc["tenant_id"] == TENANT


@pytest.mark.asyncio
async def test_add_twice_is_idempotent(database):
    request = FavoriteRequest(partner_id="PTN_AAAAAAAAAAAA")
    await add_employee_favorite(request, current_user=_user())

    again = await add_employee_favorite(request, current_user=_user())

    assert again.success is True
    assert again.favorites_count == 1
    assert len(database.data["employees_fav"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "partner_id", ["PTN_INACTIVE0000", "PTN_OTHERTENANT0", "PTN_DOESNOTEXIST"]
)
async def test_add_unknown_inactive_or_foreign_partner_is_404(database, partner_id):
    with pytest.raises(HTTPException) as exc:
        await add_employee_favorite(
            FavoriteRequest(partner_id=partner_id), current_user=_user()
        )

    assert exc.value.status_code == 404
    assert "employees_fav" not in database.data


@pytest.mark.asyncio
async def test_list_returns_only_own_active_favorites(database):
    for partner_id in ("PTN_AAAAAAAAAAAA", "PTN_BBBBBBBBBBBB"):
        await add_employee_favorite(
            FavoriteRequest(partner_id=partner_id), current_user=_user()
        )
    await add_employee_favorite(
        FavoriteRequest(partner_id="PTN_AAAAAAAAAAAA"),
        current_user=_user(entity_id="EMP_OTHEREMPLOYEE"),
    )
    # Parceiro que ficou inativo depois de favoritado não aparece.
    database.data["partners"]["PTN_BBBBBBBBBBBB"]["active"] = False

    result = await get_employee_favorites(current_user=_user())

    assert [p.id for p in result["data"]] == ["PTN_AAAAAAAAAAAA"]


@pytest.mark.asyncio
async def test_list_does_not_leak_other_tenants(database):
    await add_employee_favorite(
        FavoriteRequest(partner_id="PTN_AAAAAAAAAAAA"), current_user=_user()
    )

    result = await get_employee_favorites(current_user=_user(tenant="outro-tenant"))

    assert result["data"] == []


@pytest.mark.asyncio
async def test_remove_deletes_and_updates_count(database):
    for partner_id in ("PTN_AAAAAAAAAAAA", "PTN_BBBBBBBBBBBB"):
        await add_employee_favorite(
            FavoriteRequest(partner_id=partner_id), current_user=_user()
        )

    response = await remove_employee_favorite(
        partner_id="PTN_AAAAAAAAAAAA", current_user=_user()
    )

    assert response.success is True
    assert response.favorites_count == 1
    assert list(database.data["employees_fav"]) == [f"{EMPLOYEE}_PTN_BBBBBBBBBBBB"]


@pytest.mark.asyncio
async def test_remove_missing_favorite_is_404(database):
    with pytest.raises(HTTPException) as exc:
        await remove_employee_favorite(
            partner_id="PTN_AAAAAAAAAAAA", current_user=_user()
        )

    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_token_without_entity_id_is_403_on_every_route(database):
    anonymous = _user(entity_id=None)

    for call in (
        get_employee_favorites(current_user=anonymous),
        add_employee_favorite(
            FavoriteRequest(partner_id="PTN_AAAAAAAAAAAA"), current_user=anonymous
        ),
        remove_employee_favorite(partner_id="PTN_AAAAAAAAAAAA", current_user=anonymous),
    ):
        with pytest.raises(HTTPException) as exc:
            await call
        assert exc.value.status_code == 403
