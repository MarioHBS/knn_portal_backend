"""Filtros `search` e `course` da lista admin de alunos (stage 007)."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from src.api.admin_student import get_student_list
from src.auth import JWTPayload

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


def _student(doc_id, name, email, book):
    now = datetime.now(UTC)
    return {
        "id": doc_id,
        "name": name,
        "tenant_id": TENANT,
        "book": book,
        "contact": {"email": email, "phone": None},
        "active_until": now + timedelta(days=30),
        "created_at": now,
        "updated_at": now,
    }


DOCS = [
    _student("STD_000000000001", "Ana Souza", "ana@example.com", "Book 1"),
    _student("STD_000000000002", "Bruno Lima", "bruno@example.com", "Book 2"),
    _student("STD_000000000003", "Joana Alves", "contato@example.com", "Book 1"),
]


async def _call(**kwargs):
    with patch("src.api.admin_student.firestore_client") as fs:
        fs.query_documents = AsyncMock(return_value=list(DOCS))
        fs.get_collection_count = AsyncMock(return_value=len(DOCS))
        result = await get_student_list(
            limit=kwargs.pop("limit", 10),
            offset=kwargs.pop("offset", 0),
            search=kwargs.pop("search", None),
            course=kwargs.pop("course", None),
            current_user=_admin(),
        )
    return result, fs


@pytest.mark.asyncio
async def test_without_filters_uses_database_pagination():
    result, fs = await _call(limit=2, offset=1)

    kwargs = fs.query_documents.await_args.kwargs
    assert kwargs["limit"] == 2 and kwargs["offset"] == 1
    assert result.total == len(DOCS)


@pytest.mark.asyncio
async def test_search_matches_name_or_email_case_insensitive():
    result, _ = await _call(search="ANA")

    assert [s.id for s in result.items] == ["STD_000000000001", "STD_000000000003"]
    assert result.total == 2


@pytest.mark.asyncio
async def test_course_filter_and_pagination_apply_to_filtered_set():
    result, _ = await _call(course="Book 1", limit=1, offset=1)

    assert [s.id for s in result.items] == ["STD_000000000003"]
    assert result.total == 2
    assert result.pages == 2
    assert result.page == 2


@pytest.mark.asyncio
async def test_search_without_match_returns_empty_page():
    result, _ = await _call(search="zzz")

    assert result.items == []
    assert result.total == 0


@pytest.mark.asyncio
async def test_invalid_student_document_is_skipped_not_fatal():
    broken = {"id": "STD_000000000009", "name": "Sem dados", "tenant_id": TENANT}
    with patch("src.api.admin_student.firestore_client") as fs:
        fs.query_documents = AsyncMock(return_value=[broken, DOCS[0]])
        fs.get_collection_count = AsyncMock(return_value=2)

        result = await get_student_list(
            limit=10, offset=0, search=None, course=None, current_user=_admin()
        )

    assert [s.id for s in result.items] == ["STD_000000000001"]
