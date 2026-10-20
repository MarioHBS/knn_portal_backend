"""Criação atômica, chaves de unicidade e rotas admin (stage 005, evals E-003 a E-009)."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from google.api_core.exceptions import AlreadyExists

from src.db import firestore as firestore_module
from src.utils.entity_keys import (
    UNIQUE_KEYS_COLLECTION,
    DuplicateEntityError,
    IdCollisionError,
    make_unique_key,
    unique_keys_for_document,
)

TENANT = "tenant-a"


# ---------------------------------------------------------------- chaves ----


def test_unique_key_id_is_hash_without_personal_value():
    key = make_unique_key("student_email", TENANT, "  Ana@Example.COM ")
    assert key.kind == "student_email"
    assert "ana" not in key.doc_id.lower()
    assert "@" not in key.doc_id
    assert len(key.doc_id) == 64


def test_unique_key_normalizes_email_and_cnpj():
    assert (
        make_unique_key("student_email", TENANT, "ANA@x.com").doc_id
        == make_unique_key("student_email", TENANT, " ana@x.com").doc_id
    )
    assert (
        make_unique_key("partner_cnpj", TENANT, "12.345.678/0001-90").doc_id
        == make_unique_key("partner_cnpj", TENANT, "12345678000190").doc_id
    )


def test_same_value_in_other_tenant_is_a_different_key():
    assert (
        make_unique_key("student_email", "tenant-a", "a@x.com").doc_id
        != make_unique_key("student_email", "tenant-b", "a@x.com").doc_id
    )


def test_branches_with_same_cnpj_base_have_distinct_keys():
    matriz = make_unique_key("partner_cnpj", TENANT, "12.345.678/0001-90")
    filial = make_unique_key("partner_cnpj", TENANT, "12.345.678/0002-71")
    assert matriz.doc_id != filial.doc_id


def test_keys_extracted_from_stored_documents():
    student = {"tenant_id": TENANT, "contact": {"email": "a@x.com"}}
    employee = {"tenant_id": TENANT, "email": "e@x.com"}
    partner = {"tenant_id": TENANT, "cnpj": "12.345.678/0001-90"}
    assert [k.kind for k in unique_keys_for_document("students", student)] == [
        "student_email"
    ]
    assert [k.kind for k in unique_keys_for_document("employees", employee)] == [
        "employee_email"
    ]
    assert [k.kind for k in unique_keys_for_document("partners", partner)] == [
        "partner_cnpj"
    ]
    assert unique_keys_for_document("benefits", {"tenant_id": TENANT}) == []


# --------------------------------------------------------- create_entity ----


def _fake_db(commit_error=None, entity_exists=False):
    batch = MagicMock()
    if commit_error:
        batch.commit.side_effect = commit_error
    snapshot = SimpleNamespace(exists=entity_exists)
    database = MagicMock()
    database.batch.return_value = batch
    database.collection.return_value.document.return_value.get.return_value = snapshot
    return database, batch


def test_create_entity_uses_create_never_set():
    database, batch = _fake_db()
    key = make_unique_key("student_email", TENANT, "a@x.com")
    with patch.object(firestore_module, "db", database):
        asyncio.run(
            firestore_module.FirestoreClient.create_entity(
                "students", "STD_0123456789AB", {"tenant_id": TENANT}, [key]
            )
        )
    assert batch.create.call_count == 2  # entidade + chave
    batch.set.assert_not_called()
    batch.commit.assert_called_once()
    used = [c.args[0] for c in database.collection.call_args_list]
    assert "students" in used and UNIQUE_KEYS_COLLECTION in used


def test_create_entity_raises_id_collision_when_document_exists():
    database, _ = _fake_db(commit_error=AlreadyExists("x"), entity_exists=True)
    with (
        patch.object(firestore_module, "db", database),
        pytest.raises(IdCollisionError),
    ):
        asyncio.run(
            firestore_module.FirestoreClient.create_entity(
                "students", "STD_0123456789AB", {"tenant_id": TENANT}, []
            )
        )


def test_create_entity_raises_duplicate_when_only_key_exists():
    database, _ = _fake_db(commit_error=AlreadyExists("x"), entity_exists=False)
    key = make_unique_key("partner_cnpj", TENANT, "12345678000190")
    with (
        patch.object(firestore_module, "db", database),
        pytest.raises(DuplicateEntityError) as error,
    ):
        asyncio.run(
            firestore_module.FirestoreClient.create_entity(
                "partners", "PTN_0123456789AB", {"tenant_id": TENANT}, [key]
            )
        )
    assert error.value.kind == "partner_cnpj"


def test_delete_entity_removes_document_and_its_keys():
    database, batch = _fake_db(entity_exists=True)
    stored = {
        "tenant_id": TENANT,
        "contact": {"email": "a@x.com"},
        "entity_id": "STD_0123456789AB",
    }
    database.collection.return_value.document.return_value.get.return_value = (
        SimpleNamespace(exists=True, to_dict=lambda: stored)
    )
    with patch.object(firestore_module, "db", database):
        asyncio.run(
            firestore_module.FirestoreClient.delete_entity(
                "students", "STD_0123456789AB"
            )
        )
    assert batch.delete.call_count == 2
    batch.commit.assert_called_once()


# ------------------------------------------------- create_new_entity (retry) --


def test_collision_retries_with_a_new_id_and_never_overwrites():
    from src.api import admin as admin_module

    ids = iter(["STD_AAAAAAAAAAAA", "STD_BBBBBBBBBBBB"])
    create = AsyncMock(side_effect=[IdCollisionError("dup"), None])
    with patch.object(admin_module.firestore_client, "create_entity", create):
        result = asyncio.run(
            admin_module.create_new_entity(
                "students", lambda: next(ids), {"tenant_id": TENANT}, []
            )
        )
    assert result == "STD_BBBBBBBBBBBB"
    assert [c.args[1] for c in create.call_args_list] == [
        "STD_AAAAAAAAAAAA",
        "STD_BBBBBBBBBBBB",
    ]


def test_five_collisions_end_in_id_generation_failed():
    from src.api import admin as admin_module

    create = AsyncMock(side_effect=IdCollisionError("dup"))
    with (
        patch.object(admin_module.firestore_client, "create_entity", create),
        pytest.raises(HTTPException) as error,
    ):
        asyncio.run(
            admin_module.create_new_entity(
                "students", lambda: "STD_AAAAAAAAAAAA", {"tenant_id": TENANT}, []
            )
        )
    assert error.value.status_code == 500
    assert error.value.detail["error"]["code"] == "ID_GENERATION_FAILED"
    assert create.call_count == 5


def test_duplicate_key_becomes_409_without_echoing_the_value():
    from src.api import admin as admin_module

    create = AsyncMock(side_effect=DuplicateEntityError("student_email"))
    with (
        patch.object(admin_module.firestore_client, "create_entity", create),
        pytest.raises(HTTPException) as error,
    ):
        asyncio.run(
            admin_module.create_new_entity(
                "students", lambda: "STD_AAAAAAAAAAAA", {"tenant_id": TENANT}, []
            )
        )
    assert error.value.status_code == 409
    assert error.value.detail["error"]["code"] == "DUPLICATE_ENTITY"
    assert create.call_count == 1  # duplicidade de negócio não repete tentativa


# ----------------------------------------------------------- rotas admin ----


def _admin_user():
    return SimpleNamespace(tenant=TENANT, role="admin", entity_id=None)


def test_create_partner_works_for_a_new_partner(monkeypatch):
    """Antes: verify_existence(should_exist=True) devolvia 404 para parceiro novo."""
    from src.api import admin_partner
    from src.models.partner import PartnerCreateDTO

    payload = PartnerCreateDTO(
        trade_name="Padaria Boa",
        tenant_id=TENANT,
        cnpj="12.345.678/0001-90",
        add_zip="65110-000",
        add_street="Rua A",
        add_number="1",
        add_neighborhood="Centro",
        add_city="São José de Ribamar",
        add_state="MA",
        social_networks={},
        geolocation={},
        category="Alimentação",
        phone="98999990000",
        whatsapp="98999990000",
        email="contato@padaria.example",
    )
    created = AsyncMock(return_value="PTN_0123456789AB")
    monkeypatch.setattr(admin_partner, "create_new_entity", created)
    monkeypatch.setattr(admin_partner, "create_firebase_user", AsyncMock())
    monkeypatch.setattr(
        admin_partner.metrics_service_instance, "update_metadata_on_crud", AsyncMock()
    )
    response = asyncio.run(admin_partner.create_partner(payload, _admin_user()))
    assert response.data.id == "PTN_0123456789AB"
    keys = created.call_args.args[3]
    assert [k.kind for k in keys] == ["partner_cnpj"]


def test_create_benefit_no_longer_raises_type_error(monkeypatch):
    """Antes: generate_benefit_id(iniciais_parceiro=...) levantava TypeError sempre."""
    from src.api import admin_benefit
    from src.models.benefit import BenefitCreateDTO
    from src.utils.id_generators import IDGenerators

    payload = BenefitCreateDTO(
        title="10% de desconto",
        description="Desconto para alunos",
        tags=["desconto", "alunos", "parceiro"],
        value=10,
        partner_id="PTN_7K3M9Q2XH4RB",
    )
    created = AsyncMock(return_value="BNF_0123456789AB")
    verify = AsyncMock()
    monkeypatch.setattr(admin_benefit, "create_new_entity", created)
    monkeypatch.setattr(admin_benefit, "verify_existence", verify)
    monkeypatch.setattr(
        admin_benefit.metrics_service_instance, "update_metadata_on_crud", AsyncMock()
    )
    response = asyncio.run(admin_benefit.create_benefit(payload, _admin_user()))
    assert response.data.id == "BNF_0123456789AB"
    # o ID vem de um gerador sem argumentos, independente do ID do parceiro
    assert created.call_args.args[1] == IDGenerators.generate_benefit_id
    verify.assert_awaited_once()


def test_create_benefit_for_unknown_partner_is_404(monkeypatch):
    from src.api import admin_benefit
    from src.models.benefit import BenefitCreateDTO

    payload = BenefitCreateDTO(
        title="10% de desconto", value=10, partner_id="PTN_7K3M9Q2XH4RB"
    )
    not_found = HTTPException(status_code=404, detail={"error": {"code": "NOT_FOUND"}})
    monkeypatch.setattr(
        admin_benefit, "verify_existence", AsyncMock(side_effect=not_found)
    )
    created = AsyncMock()
    monkeypatch.setattr(admin_benefit, "create_new_entity", created)
    with pytest.raises(HTTPException) as error:
        asyncio.run(admin_benefit.create_benefit(payload, _admin_user()))
    assert error.value.status_code == 404
    created.assert_not_called()


def test_create_student_and_employee_use_atomic_creation_with_email_key(monkeypatch):
    from datetime import date

    from src.api import admin_employee, admin_student
    from src.models.employee import EmployeeCreateDTO
    from src.models.student import StudentCreateDTO

    student = StudentCreateDTO(
        name="Ana Souza",
        email="ana@example.com",
        book="KIDS 1",
        active_until=date(2027, 1, 1),
    )
    created = AsyncMock(return_value="STD_0123456789AB")
    monkeypatch.setattr(admin_student, "create_new_entity", created)
    monkeypatch.setattr(admin_student, "create_firebase_user", AsyncMock())
    monkeypatch.setattr(
        admin_student.metrics_service_instance, "update_metadata_on_crud", AsyncMock()
    )
    response = asyncio.run(admin_student.create_student(student, _admin_user()))
    assert response.data.id == "STD_0123456789AB"
    assert [k.kind for k in created.call_args.args[3]] == ["student_email"]

    employee = EmployeeCreateDTO(
        name="Bia Lima", email="bia@example.com", role="PROFESSOR"
    )
    created_emp = AsyncMock(return_value="EMP_0123456789AB")
    monkeypatch.setattr(admin_employee, "create_new_entity", created_emp)
    monkeypatch.setattr(admin_employee, "create_firebase_user", AsyncMock())
    monkeypatch.setattr(
        admin_employee.metrics_service_instance, "update_metadata_on_crud", AsyncMock()
    )
    response = asyncio.run(admin_employee.create_employee(employee, _admin_user()))
    assert response.data.id == "EMP_0123456789AB"
    assert [k.kind for k in created_emp.call_args.args[3]] == ["employee_email"]


def test_firebase_user_failure_removes_entity_and_keys(monkeypatch):
    from src.api import admin as admin_module
    from src.models import EntityType

    delete_entity = AsyncMock()
    monkeypatch.setattr(admin_module.firestore_client, "delete_entity", delete_entity)

    class BrokenAuthService:
        def create_user_with_temp_password(self, **kwargs):
            raise RuntimeError("falha simulada")

    monkeypatch.setattr(admin_module, "AuthService", BrokenAuthService)
    with pytest.raises(HTTPException):
        asyncio.run(
            admin_module.create_firebase_user(
                entity=EntityType.STUDENT,
                entity_name="Ana",
                entity_email="a@x.com",
                entity_id="STD_0123456789AB",
                tenant_id=TENANT,
            )
        )
    delete_entity.assert_awaited_once_with("students", "STD_0123456789AB")


def test_update_moving_email_moves_the_key(monkeypatch):
    from src.api import admin as admin_module
    from src.models import CollectionType
    from src.models.employee import EmployeeUpdateDTO

    stored = {"tenant_id": TENANT, "email": "old@x.com", "name": "Bia"}
    monkeypatch.setattr(
        admin_module.firestore_client, "get_document", AsyncMock(return_value=stored)
    )
    update_with_keys = AsyncMock(return_value={"id": "EMP_0123456789AB"})
    monkeypatch.setattr(
        admin_module.firestore_client, "update_entity", update_with_keys
    )
    asyncio.run(
        admin_module.update_entity(
            "EMP_0123456789AB",
            EmployeeUpdateDTO(email="new@x.com"),
            CollectionType.EMPLOYEE,
            TENANT,
        )
    )
    call = update_with_keys.call_args
    assert (
        call.kwargs["old_key"].doc_id
        == make_unique_key("employee_email", TENANT, "old@x.com").doc_id
    )
    assert (
        call.kwargs["new_key"].doc_id
        == make_unique_key("employee_email", TENANT, "new@x.com").doc_id
    )


def test_update_never_changes_the_id_field(monkeypatch):
    from src.api import admin as admin_module
    from src.models import CollectionType
    from src.models.employee import EmployeeUpdateDTO

    monkeypatch.setattr(
        admin_module.firestore_client,
        "get_document",
        AsyncMock(return_value={"tenant_id": TENANT, "email": "a@x.com"}),
    )
    update_document = AsyncMock(return_value={"id": "EMP_0123456789AB"})
    monkeypatch.setattr(
        admin_module.firestore_client, "update_document", update_document
    )
    asyncio.run(
        admin_module.update_entity(
            "EMP_0123456789AB",
            EmployeeUpdateDTO(role="PROFESSOR"),
            CollectionType.EMPLOYEE,
            TENANT,
        )
    )
    written = update_document.call_args.args[2]
    assert "id" not in written
    assert written["role"] == "PROFESSOR"
