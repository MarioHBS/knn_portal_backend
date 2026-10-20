"""Scripts de migração de IDs (stage 005): backup, plano, aplicação, restauração e verificador.

Usam um Firestore falso em memória: nenhum teste toca banco real.
"""

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fake_firestore import FakeDatabase

from scripts.migration.backup_firestore import (
    BackupError,
    backup_database,
    verify_backup,
    verify_recent_backup,
)
from scripts.migration.reseed_ids import (
    ReseedRefused,
    apply_plan,
    check_apply_preconditions,
    copy_logos,
    plan_logo_copies,
    plan_reseed,
    require_dev_database,
)
from scripts.migration.restore_firestore import restore_backup
from scripts.migration.survey_firestore_readonly import survey_database
from scripts.migration.verify_id_integrity import check_integrity

DEV = "(default)"
SECRET_EMAIL = "pessoa.secreta@example.com"
NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)


def _student(email, name="Aluno", old_tenant="knn-dev-tenant"):
    return {
        "name": name,
        "tenant_id": old_tenant,
        "contact": {"email": email},
        "created_at": NOW,
    }


def make_dev_database() -> FakeDatabase:
    return FakeDatabase(
        {
            "students": {
                "STD_A3S21321_K1": _student(SECRET_EMAIL),
                "STD_A1S21321_K1": _student("irma@example.com"),
                "STD_DUPLICADO_K1": _student(SECRET_EMAIL.upper()),
            },
            "employees": {
                "EMP_A1B2C3D4_PR": {
                    "name": "Bia",
                    "email": "bia@example.com",
                    "tenant_id": "knn-dev-tenant",
                }
            },
            "partners": {
                "PTN_OLD0001_AUT": {"cnpj": "00.000.000/0001-00", "tenant_id": "x"}
            },
            "benefits": {
                "BNF_OLD_00_DC": {"partner_id": "PTN_OLD0001_AUT", "tenant_id": "x"}
            },
            "students_fav": {
                "f1": {"student_id": "STD_A3S21321_K1", "partner_id": "PTN_OLD0001_AUT"}
            },
            "validation_codes": {"123456": {"student_id": "STD_NOPE"}},
            "partner_benefits_index": {"PTN_OLD0001_AUT": {"total_benefits": 1}},
            "courses": {"course_001": {"code": "K1"}},
            "tenants": {"knn-dev-tenant": {"n": 1}},
            "users": {
                "uid-admin-0001": {"role": "admin", "tenant_id": "knn-dev-tenant"},
                "uid-student-01": {
                    "role": "student",
                    "entity_id": "STD_A3S21321_K1",
                    "tenant_id": "knn-dev-tenant",
                },
            },
        }
    )


def make_production_snapshot() -> FakeDatabase:
    def partner(cnpj):
        return {
            "trade_name": "Parceiro",
            "cnpj": cnpj,
            "tenant_id": "knn_ma_sjr_cohatrac",
            "logo_url": "https://old.example/logo",
            "benefits_count": 99,
        }

    return FakeDatabase(
        {
            "partners": {
                "PTN_AAA0001_EDU": partner("12.345.678/0001-90"),
                "PTN_BBB0002_EDU": partner("12.345.678/0002-71"),  # filial: coexiste
                "PTN_CCC0003_EDU": partner("12.345.678/0001-90"),  # CNPJ repetido
            },
            "benefits": {
                "BNF_A_00_DC": {
                    "partner_id": "PTN_AAA0001_EDU",
                    "status": "active",
                    "tenant_id": "t",
                },
                "BNF_B_00_DC": {
                    "partner_id": "PTN_BBB0002_EDU",
                    "status": "inactive",
                    "tenant_id": "t",
                },
                "BNF_C_00_DC": {
                    "partner_id": "PTN_ZZZ9999_EDU",
                    "status": "active",
                    "tenant_id": "t",
                },
            },
        }
    )


# ---------------------------------------------------------------- salvaguardas


def test_production_database_is_always_refused():
    with pytest.raises(ReseedRefused):
        require_dev_database("knn-benefits")
    with pytest.raises(ReseedRefused):
        require_dev_database("outro")
    require_dev_database(DEV)


def test_apply_requires_backup_and_confirmation(tmp_path):
    with pytest.raises(ReseedRefused, match="backup"):
        check_apply_preconditions(
            database_name=DEV, backup_folder=None, confirm_database=DEV
        )

    folder = backup_database(make_dev_database(), DEV, tmp_path, now=NOW)
    with pytest.raises(ReseedRefused, match="Confirmação"):
        check_apply_preconditions(
            database_name=DEV, backup_folder=folder, confirm_database=None, now=NOW
        )
    with pytest.raises(ReseedRefused, match="Confirmação"):
        check_apply_preconditions(
            database_name=DEV, backup_folder=folder, confirm_database="outro", now=NOW
        )
    check_apply_preconditions(
        database_name=DEV, backup_folder=folder, confirm_database=DEV, now=NOW
    )


def test_apply_refuses_old_missing_or_tampered_backup(tmp_path):
    folder = backup_database(make_dev_database(), DEV, tmp_path, now=NOW)
    with pytest.raises(ReseedRefused, match="Backup"):
        check_apply_preconditions(
            database_name=DEV,
            backup_folder=folder,
            confirm_database=DEV,
            now=NOW + timedelta(hours=25),
        )
    with pytest.raises(ReseedRefused, match="Backup"):
        check_apply_preconditions(
            database_name=DEV,
            backup_folder=tmp_path / "nao-existe",
            confirm_database=DEV,
            now=NOW,
        )
    (folder / "students.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ReseedRefused, match="Backup"):
        check_apply_preconditions(
            database_name=DEV, backup_folder=folder, confirm_database=DEV, now=NOW
        )


# ----------------------------------------------------------------------- backup


def test_backup_has_manifest_counts_and_hashes(tmp_path):
    database = make_dev_database()
    folder = backup_database(database, DEV, tmp_path, now=NOW)
    manifest = verify_backup(folder)
    assert manifest["database"] == DEV
    assert manifest["collections"]["students"]["count"] == 3
    assert len(manifest["collections"]["students"]["sha256"]) == 64
    assert database.writes == 0  # backup nunca escreve no banco


def test_backup_of_another_database_is_not_accepted(tmp_path):
    folder = backup_database(make_dev_database(), "knn-benefits", tmp_path, now=NOW)
    with pytest.raises(BackupError):
        verify_recent_backup(folder, DEV, now=NOW)


# ------------------------------------------------------------------------ plano


def test_plan_writes_nothing_and_reports_what_it_would_do():
    target = make_dev_database()
    source = make_production_snapshot()
    plan = plan_reseed(target, source)
    assert target.writes == 0 and source.writes == 0
    assert plan.deletes["students"] == 3
    assert plan.creates["students"] == 2  # o e-mail repetido não é semeado
    assert plan.creates["employees"] == 1
    assert plan.creates["partners"] == 2  # matriz + filial; CNPJ repetido fora
    assert plan.creates["benefits"] == 2  # o órfão fica de fora
    assert plan.report["students:chave_duplicada_nao_semeada"] == 1
    assert plan.report["partners:chave_duplicada_nao_semeada"] == 1
    assert plan.report["benefits:parceiro_inexistente_ou_nao_semeado"] == 1


def test_plan_gives_new_opaque_ids_in_dev_tenant():
    plan = plan_reseed(make_dev_database(), make_production_snapshot())
    for entity in plan.entities:
        assert entity.new_id != entity.old_id
        assert entity.data["tenant_id"] == "knn-dev-tenant"
        assert "logo_url" not in entity.data
    partner_ids = {e.new_id for e in plan.entities if e.collection == "partners"}
    benefit_partner_ids = {
        e.data["partner_id"] for e in plan.entities if e.collection == "benefits"
    }
    assert benefit_partner_ids <= partner_ids


def test_plan_recomputes_partner_benefit_counters():
    plan = plan_reseed(make_dev_database(), make_production_snapshot())
    partners = {e.old_id: e for e in plan.entities if e.collection == "partners"}
    assert partners["PTN_AAA0001_EDU"].data["benefits_count"] == 1
    assert partners["PTN_AAA0001_EDU"].data["has_active_benefits"] is True
    assert partners["PTN_BBB0002_EDU"].data["has_active_benefits"] is False


# --------------------------------------------------------------------- aplicação


def applied_database(tmp_path):
    target = make_dev_database()
    source = make_production_snapshot()
    plan = plan_reseed(target, source)
    apply_plan(target, plan, now=NOW)
    return target, source, plan


def test_apply_leaves_a_consistent_database(tmp_path):
    target, _, _ = applied_database(tmp_path)
    result = check_integrity(target)
    assert result["problems"] == []
    assert result["counts"]["students"] == 2
    assert result["counts"]["partners"] == 2
    assert result["counts"]["benefits"] == 2
    assert result["counts"]["unique_keys"] == 2 + 1 + 2


def test_apply_clears_test_data_and_keeps_courses_tenants_and_users(tmp_path):
    target, _, _ = applied_database(tmp_path)
    assert target.data["students_fav"] == {}
    assert target.data["validation_codes"] == {}
    assert target.data["partner_benefits_index"] == {}
    assert "course_001" in target.data["courses"]
    assert "knn-dev-tenant" in target.data["tenants"]
    users = target.data["users"]
    assert users["uid-admin-0001"]["role"] == "admin"
    assert "entity_id" not in users["uid-student-01"]
    assert users["uid-student-01"]["role"] == "student"


def test_apply_recomputes_metadata_totals(tmp_path):
    target, _, _ = applied_database(tmp_path)
    metadata = target.data["metadata"]
    assert metadata["knn-dev-tenant_student_info"]["total"] == 2
    assert metadata["knn-dev-tenant_partner_info"]["total"] == 2
    assert metadata["knn-dev-tenant_benefit_info"]["total"] == 2


def test_production_snapshot_is_never_written(tmp_path):
    _, source, _ = applied_database(tmp_path)
    assert source.writes == 0


def test_restore_returns_to_the_backed_up_state(tmp_path):
    target = make_dev_database()
    before = json.loads(json.dumps(target.data, default=str))
    folder = backup_database(target, DEV, tmp_path, now=NOW)
    apply_plan(target, plan_reseed(target, make_production_snapshot()), now=NOW)
    assert json.loads(json.dumps(target.data, default=str)) != before
    # a restauração valida a idade do backup contra o relógio real: reescreve a data
    manifest_path = folder / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["created_at"] = datetime.now(UTC).isoformat()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    restore_backup(target, folder)
    restored = json.loads(json.dumps(target.data, default=str))
    for collection in ("students", "employees", "partners", "benefits", "users"):
        assert restored[collection] == before[collection]


# ------------------------------------------------------------------------ logos


class FakeBlob:
    def __init__(self, bucket, name):
        self.bucket = bucket
        self.name = name
        self.metadata = None

    def exists(self):
        return self.name in self.bucket.objects

    def patch(self):
        pass


class FakeBucket:
    def __init__(self, names):
        self.objects = set(names)
        self.deleted = []

    def blob(self, name):
        return FakeBlob(self, name)

    def copy_blob(self, blob, destination_bucket, new_name):
        self.objects.add(new_name)


def test_logos_are_copied_never_deleted_or_overwritten(tmp_path):
    target, _, plan = applied_database(tmp_path)
    old = "PTN_AAA0001_EDU"
    bucket = FakeBucket(
        {f"partners/logos/{old}.png", "partners/logos/PTN_OUTRO_AUT.png"}
    )
    pairs = plan_logo_copies(bucket, plan)
    assert len(pairs) == 1
    source, destination, new_partner_id = pairs[0]
    assert source == f"partners/logos/{old}.png"
    assert destination == f"partners/logos/{new_partner_id}.png"

    result = copy_logos(bucket, target, pairs, "knn-benefits.firebasestorage.app")
    assert result["copiados"] == 1
    assert source in bucket.objects and destination in bucket.objects  # origem intacta
    assert bucket.deleted == []
    logo_url = target.data["partners"][new_partner_id]["logo_url"]
    assert logo_url.startswith("https://firebasestorage.googleapis.com/")
    assert new_partner_id in logo_url

    again = copy_logos(bucket, target, pairs, "knn-benefits.firebasestorage.app")
    assert again["ja_existia_nao_sobrescrito"] == 1  # nunca sobrescreve


# --------------------------------------------------------------------- verificador


def test_integrity_check_detects_legacy_ids_orphans_and_missing_keys():
    database = make_dev_database()
    database.data["benefits"]["BNF_ORFAO_00_DC"] = {"partner_id": "PTN_NAO_EXISTE"}
    result = check_integrity(database)
    joined = " | ".join(result["problems"])
    assert "fora do formato atual" in joined
    assert "sem parceiro existente" in joined
    assert "sem chave de unicidade" in joined
    assert "entidade inexistente" in joined


def test_integrity_check_detects_stray_unique_key(tmp_path):
    target, _, _ = applied_database(tmp_path)
    target.data["unique_keys"]["f" * 64] = {
        "kind": "partner_cnpj",
        "entity_id": "PTN_X",
    }
    assert any("sem entidade" in p for p in check_integrity(target)["problems"])


# ----------------------------------------------------------------------- privacidade


def test_survey_prints_no_field_values():
    out = io.StringIO()
    survey_database(make_dev_database(), DEV, out)
    text = out.getvalue()
    assert "students" in text and "n=3" in text
    assert SECRET_EMAIL not in text and "irma@example.com" not in text


def test_plan_file_has_no_field_values():
    plan = plan_reseed(make_dev_database(), make_production_snapshot())
    dumped = json.dumps(plan.to_json(DEV, NOW))
    assert SECRET_EMAIL not in dumped and "12.345.678" not in dumped
    assert Path  # silencia import não usado em ambientes sem tmp_path
