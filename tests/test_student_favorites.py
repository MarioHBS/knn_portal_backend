"""Favoritos do aluno: GET/POST/DELETE /v1/student/fav (stage 008).

Usa o ``firestore_client`` de verdade sobre um Firestore falso em memória: um mock
solto aceitaria chamadas com a assinatura errada, que foi justamente o defeito.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fake_firestore import FakeDatabase
from fastapi import HTTPException

from src.api.student import (
    add_student_favorite,
    list_student_favorites,
    remove_student_favorite,
)
from src.auth import JWTPayload
from src.models import FavoriteRequest

TENANT = "knn-dev-tenant"
STUDENT = "STD_4D8FQ2M6V0ZC"


def _user(entity_id=STUDENT, tenant=TENANT):
    now = datetime.now(UTC)
    return JWTPayload(
        sub="uid-test",
        role="student",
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
    result = await list_student_favorites(current_user=_user())

    assert result == {"data": [], "msg": "ok"}


@pytest.mark.asyncio
async def test_add_creates_one_document_per_favorite_with_tenant(database):
    response = await add_student_favorite(
        FavoriteRequest(partner_id="PTN_AAAAAAAAAAAA"), current_user=_user()
    )

    assert response.success is True
    assert response.favorites_count == 1
    doc = database.data["students_fav"][f"{STUDENT}_PTN_AAAAAAAAAAAA"]
    assert doc["student_id"] == STUDENT
    assert doc["partner_id"] == "PTN_AAAAAAAAAAAA"
    assert doc["tenant_id"] == TENANT


@pytest.mark.asyncio
async def test_add_twice_is_idempotent(database):
    request = FavoriteRequest(partner_id="PTN_AAAAAAAAAAAA")
    await add_student_favorite(request, current_user=_user())

    again = await add_student_favorite(request, current_user=_user())

    assert again.success is True
    assert again.favorites_count == 1
    assert len(database.data["students_fav"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "partner_id", ["PTN_INACTIVE0000", "PTN_OTHERTENANT0", "PTN_DOESNOTEXIST"]
)
async def test_add_unknown_inactive_or_foreign_partner_is_404(database, partner_id):
    with pytest.raises(HTTPException) as exc:
        await add_student_favorite(
            FavoriteRequest(partner_id=partner_id), current_user=_user()
        )

    assert exc.value.status_code == 404
    assert "students_fav" not in database.data


@pytest.mark.asyncio
async def test_list_returns_only_own_active_favorites(database):
    for partner_id in ("PTN_AAAAAAAAAAAA", "PTN_BBBBBBBBBBBB"):
        await add_student_favorite(
            FavoriteRequest(partner_id=partner_id), current_user=_user()
        )
    await add_student_favorite(
        FavoriteRequest(partner_id="PTN_AAAAAAAAAAAA"),
        current_user=_user(entity_id="STD_OTHERSTUDENT"),
    )
    # Parceiro que ficou inativo depois de favoritado não aparece.
    database.data["partners"]["PTN_BBBBBBBBBBBB"]["active"] = False

    result = await list_student_favorites(current_user=_user())

    assert [p.id for p in result["data"]] == ["PTN_AAAAAAAAAAAA"]


@pytest.mark.asyncio
async def test_list_does_not_leak_other_tenants(database):
    await add_student_favorite(
        FavoriteRequest(partner_id="PTN_AAAAAAAAAAAA"), current_user=_user()
    )

    result = await list_student_favorites(current_user=_user(tenant="outro-tenant"))

    assert result["data"] == []


@pytest.mark.asyncio
async def test_remove_deletes_and_updates_count(database):
    for partner_id in ("PTN_AAAAAAAAAAAA", "PTN_BBBBBBBBBBBB"):
        await add_student_favorite(
            FavoriteRequest(partner_id=partner_id), current_user=_user()
        )

    response = await remove_student_favorite(
        partner_id="PTN_AAAAAAAAAAAA", current_user=_user()
    )

    assert response.success is True
    assert response.favorites_count == 1
    assert list(database.data["students_fav"]) == [f"{STUDENT}_PTN_BBBBBBBBBBBB"]


@pytest.mark.asyncio
async def test_remove_missing_favorite_is_404(database):
    with pytest.raises(HTTPException) as exc:
        await remove_student_favorite(
            partner_id="PTN_AAAAAAAAAAAA", current_user=_user()
        )

    assert exc.value.status_code == 404
