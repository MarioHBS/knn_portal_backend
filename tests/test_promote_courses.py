"""Testes de ``scripts/migration/promote_courses.py`` (stage 010, emenda 5)."""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).parents[1] / "scripts" / "migration"))

import promote_courses  # noqa: E402
from promote_dev_to_production import PromotionRefused  # noqa: E402

from tests.fake_firestore import FakeDatabase  # noqa: E402

NEW = {
    "book": "KIDS 1",
    "code": "K1",
    "idiom": "english",
    "sequential_order": 1,
    "updated_at": datetime(2026, 1, 1, tzinfo=UTC),
}
OLD = {"name": "KIDS 1", "code": "K1", "idiom": "english", "sequential_order": 2}


def databases(source=None, target=None):
    return (
        FakeDatabase({"courses": source if source is not None else {"c1": NEW}}),
        FakeDatabase(
            {
                "courses": target if target is not None else {"c1": OLD},
                "students": {"s1": {"keep": True}},
            }
        ),
    )


@pytest.fixture
def accepted_backup(monkeypatch):
    monkeypatch.setattr(promote_courses, "verify_recent_backup", lambda *a, **k: None)


def apply(source, target, **overrides):
    arguments = {
        "allow_production": True,
        "confirm_database": "knn-benefits",
        "backup_folder": Path("backup"),
    }
    arguments.update(overrides)
    return promote_courses.apply_courses(source, target, **arguments)


def test_apply_replaces_only_courses(accepted_backup):
    source, target = databases()

    assert apply(source, target) == 1
    assert target.data["courses"] == {"c1": NEW}
    assert target.data["students"] == {"s1": {"keep": True}}
    assert source.writes == 0


@pytest.mark.parametrize(
    "override",
    [
        {"allow_production": False},
        {"confirm_database": None},
        {"backup_folder": None},
    ],
)
def test_apply_refuses_missing_flag(accepted_backup, override):
    source, target = databases()

    with pytest.raises(PromotionRefused):
        apply(source, target, **override)
    assert target.writes == 0


def test_apply_refuses_unverified_backup(tmp_path):
    source, target = databases()

    with pytest.raises(PromotionRefused):
        apply(source, target, backup_folder=tmp_path)
    assert target.writes == 0


@pytest.mark.parametrize(
    "source,target",
    [
        ({"c1": OLD}, {"c1": OLD}),
        ({"c1": NEW}, {"c2": OLD}),
        ({}, {}),
    ],
)
def test_apply_refuses_bad_source(accepted_backup, source, target):
    source_db, target_db = databases(source, target)

    with pytest.raises(PromotionRefused):
        apply(source_db, target_db)
    assert target_db.writes == 0
