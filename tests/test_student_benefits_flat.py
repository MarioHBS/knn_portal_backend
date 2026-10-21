"""Leitura de benefícios do aluno e rotas admin sobre o esquema plano (stage 007)."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from src.api.admin_benefit import delete_benefit
from src.api.student import list_benefits
from src.auth import JWTPayload

TENANT = "knn-dev-tenant"


def _user(role="student"):
    now = datetime.now(UTC)
    return JWTPayload(
        sub="uid-test",
        role=role,
        tenant=TENANT,
        exp=int((now + timedelta(hours=1)).timestamp()),
        iat=int(now.timestamp()),
        entity_id="STD_4D8FQ2M6V0ZC",
    )


def _benefit(doc_id, partner_id, *, status="active", audience=("student", "employee"),
             category=None, title="Desconto"):
    now = datetime.now(UTC)
    return {
        "id": doc_id,
        "partner_id": partner_id,
        "tenant_id": TENANT,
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
        "audience": list(audience),
        **({"category": category} if category else {}),
    }


def _fs(partners, benefits):
    async def query_documents(collection, **kwargs):
        # O FirestoreClient real devolve uma lista de documentos (com "id")
        return partners if collection == "partners" else benefits

    fs = AsyncMock()
    fs.query_documents = AsyncMock(side_effect=query_documents)
    return fs


@pytest.mark.asyncio
async def test_student_sees_active_benefits_of_active_partners():
    partners = [{"id": "PTN_AAAAAAAAAAAA"}]
    benefits = [
        _benefit("BNF_000000000001", "PTN_AAAAAAAAAAAA"),
        _benefit("BNF_000000000002", "PTN_AAAAAAAAAAAA", status="inactive"),
        _benefit("BNF_000000000003", "PTN_AAAAAAAAAAAA", audience=("employee",)),
        _benefit("BNF_000000000004", "PTN_BBBBBBBBBBBB"),
    ]
    with patch("src.api.student.firestore_client", _fs(partners, benefits)):
        result = await list_benefits(cat=None, limit=50, offset=0, current_user=_user())

    assert [b.id for b in result.data] == ["BNF_000000000001"]
    assert result.data[0].partner_id == "PTN_AAAAAAAAAAAA"


@pytest.mark.asyncio
async def test_student_benefits_are_paginated_and_tenant_scoped():
    partners = [{"id": "PTN_AAAAAAAAAAAA"}]
    benefits = [_benefit(f"BNF_00000000000{i}", "PTN_AAAAAAAAAAAA") for i in range(1, 5)]
    fs = _fs(partners, benefits)
    with patch("src.api.student.firestore_client", fs):
        result = await list_benefits(cat=None, limit=2, offset=1, current_user=_user())

    assert [b.id for b in result.data] == ["BNF_000000000002", "BNF_000000000003"]
    for call in fs.query_documents.await_args_list:
        assert call.kwargs["tenant_id"] == TENANT


@pytest.mark.asyncio
async def test_student_benefits_skip_unparseable_documents():
    partners = [{"id": "PTN_AAAAAAAAAAAA"}]
    broken = {"id": "BNF_000000000009", "partner_id": "PTN_AAAAAAAAAAAA",
              "status": "active", "audience": ["student"]}
    benefits = [broken, _benefit("BNF_000000000001", "PTN_AAAAAAAAAAAA")]
    with patch("src.api.student.firestore_client", _fs(partners, benefits)):
        result = await list_benefits(cat=None, limit=50, offset=0, current_user=_user())

    assert [b.id for b in result.data] == ["BNF_000000000001"]


def test_benefit_dto_accepts_legacy_text_audience():
    from src.models.benefit import BenefitFirestoreDTO

    for text, expected in [
        ("student", ["student"]),
        ("students", ["student"]),
        ("employee", ["employee"]),
        ("all", ["student", "employee"]),
    ]:
        doc = _benefit("BNF_000000000001", "PTN_AAAAAAAAAAAA", audience=())
        doc["audience"] = text
        model = BenefitFirestoreDTO(**doc).to_model(id="BNF_000000000001")
        assert list(model.audience) == expected


@pytest.mark.asyncio
async def test_student_benefits_accept_text_audience_from_firestore():
    partners = [{"id": "PTN_AAAAAAAAAAAA"}]
    legacy = _benefit("BNF_000000000001", "PTN_AAAAAAAAAAAA", audience=())
    legacy["audience"] = "student"
    with patch("src.api.student.firestore_client", _fs(partners, [legacy])):
        result = await list_benefits(cat=None, limit=50, offset=0, current_user=_user())

    assert [b.id for b in result.data] == ["BNF_000000000001"]


@pytest.mark.asyncio
async def test_student_benefits_filter_by_category():
    partners = [{"id": "PTN_AAAAAAAAAAAA"}]
    benefits = [
        _benefit("BNF_000000000001", "PTN_AAAAAAAAAAAA", category="Food"),
        _benefit("BNF_000000000002", "PTN_AAAAAAAAAAAA", category="Beauty"),
    ]
    with patch("src.api.student.firestore_client", _fs(partners, benefits)):
        result = await list_benefits(cat="food", limit=50, offset=0, current_user=_user())

    assert [b.id for b in result.data] == ["BNF_000000000001"]


@pytest.mark.asyncio
async def test_admin_delete_removes_flat_document():
    doc = _benefit("BNF_000000000001", "PTN_AAAAAAAAAAAA")
    with (
        patch("src.api.admin_benefit.firestore_client") as fs,
        patch("src.api.admin_benefit.metrics_service_instance") as metrics,
    ):
        fs.get_document = AsyncMock(return_value=doc)
        fs.delete_document = AsyncMock()
        metrics.update_metadata_on_crud = AsyncMock()

        result = await delete_benefit(
            partner_id="PTN_AAAAAAAAAAAA",
            benefit_id="BNF_000000000001",
            current_user=_user("admin"),
        )

    fs.delete_document.assert_awaited_once()
    assert result.msg


@pytest.mark.asyncio
async def test_admin_delete_with_wrong_partner_is_404_and_deletes_nothing():
    doc = _benefit("BNF_000000000001", "PTN_AAAAAAAAAAAA")
    with (
        patch("src.api.admin_benefit.firestore_client") as fs,
        patch("src.api.admin_benefit.metrics_service_instance") as metrics,
    ):
        fs.get_document = AsyncMock(return_value=doc)
        fs.delete_document = AsyncMock()
        metrics.update_metadata_on_crud = AsyncMock()

        with pytest.raises(HTTPException) as exc:
            await delete_benefit(
                partner_id="PTN_BBBBBBBBBBBB",
                benefit_id="BNF_000000000001",
                current_user=_user("admin"),
            )

    assert exc.value.status_code == 404
    fs.delete_document.assert_not_awaited()
