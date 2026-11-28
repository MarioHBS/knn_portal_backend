"""Scripts da virada de produção (stage 010): promoção, volta e ligação de claims.

Usam Firestore e Auth falsos em memória: nenhum teste toca banco, Auth ou Storage reais.
Os nomes de erro e de função vêm dos próprios módulos testados (os scripts importam
os utilitários pelo nome de topo, não por ``scripts.migration``).
"""

import io
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fake_firestore import FakeBatch, FakeDatabase, FakeDocumentReference

from scripts.migration import link_auth_claims as claims_mod
from scripts.migration import promote_dev_to_production as promote
from scripts.migration import restore_firestore as restore
from scripts.migration.backup_firestore import backup_database
from scripts.migration.verify_id_integrity import check_integrity
from src.utils.entity_keys import UNIQUE_KEYS_COLLECTION, unique_keys_for_document
from src.utils.id_generators import IDGenerators

TENANT = "knn-dev-tenant"
NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
SECRET_EMAIL = "pessoa.secreta@example.com"


def fake(name: str, data=None, project: str = "knn-benefits") -> FakeDatabase:
    database = FakeDatabase(data)
    database.project = project
    database._database = name
    return database


def _add_keys(data: dict) -> dict:
    keys = data.setdefault(UNIQUE_KEYS_COLLECTION, {})
    for collection in ("students", "employees", "partners"):
        for entity_id, document in data.get(collection, {}).items():
            for key in unique_keys_for_document(collection, document):
                keys[key.doc_id] = {
                    "entity_id": entity_id,
                    "kind": key.kind,
                    "tenant_id": TENANT,
                }
    return data


def dev_data() -> dict:
    student = IDGenerators.generate_student_id()
    employee = IDGenerators.generate_employee_id()
    partner = IDGenerators.generate_partner_id()
    benefit = IDGenerators.generate_benefit_id()
    return _add_keys(
        {
            "students": {
                student: {
                    "name": "Aluno",
                    "tenant_id": TENANT,
                    "contact": {"email": SECRET_EMAIL},
                }
            },
            "employees": {
                employee: {
                    "name": "Func",
                    "tenant_id": TENANT,
                    "email": "func@example.com",
                }
            },
            "partners": {
                partner: {
                    "trade_name": "Parceiro",
                    "tenant_id": TENANT,
                    "cnpj": "12.345.678/0001-90",
                    "contact": {"email": "parceiro@example.com"},
                }
            },
            "benefits": {
                benefit: {
                    "partner_id": partner,
                    "tenant_id": TENANT,
                    "audience": ["student"],
                }
            },
            "metadata": {f"{TENANT}_student_info": {"total": 1}},
            "tenants": {TENANT: {"n": 1}},
            "courses": {"course_dev": {"code": "DEV"}},
            "users": {"uid-dev-0001": {"role": "admin"}},
        }
    )


def production_data() -> dict:
    return {
        "students": {"STD_OLD_AA": {"tenant_id": "old", "name": "Velho"}},
        "employees": {"EMP_OLD_AA": {"tenant_id": "old", "nome": "Velho"}},
        "partners": {"PTN_OLD_AA": {"tenant_id": "old"}},
        "benefits": {"BNF_OLD_AA": {"tenant_id": "old", "audience": "texto"}},
        "students_fav": {"fav-1": {"student_id": "STD_OLD_AA"}},
        "courses": {"course_prod": {"code": "PROD"}},
        "partners_to_fix": {"fix-1": {"note": "x"}},
        "outra_colecao": {"o1": {"v": 1}},
    }


@pytest.fixture
def source() -> FakeDatabase:
    return fake("(default)", dev_data())


@pytest.fixture
def target() -> FakeDatabase:
    return fake("knn-benefits", production_data())


_backup_counter = iter(range(1000))


def verified_backup(target: FakeDatabase, tmp_path, now=None):
    root = tmp_path / f"b{next(_backup_counter)}"
    root.mkdir()
    return backup_database(target, "knn-benefits", root, now=now or NOW)


# ------------------------------------------------------------------ identidade


def test_identity_accepts_the_real_pair(source, target):
    promote.check_source_and_target(source, target)


def test_identity_refuses_a_target_that_fell_back_to_the_main_database(source):
    # get_database("knn-benefits") devolve em silêncio o banco principal ("(default)")
    fallback = fake("(default)", {})
    with pytest.raises(promote.DatabaseIdentityError):
        promote.check_source_and_target(source, fallback)


def test_identity_refuses_other_project_and_same_object(source, target):
    with pytest.raises(promote.DatabaseIdentityError):
        promote.check_source_and_target(
            source, fake("knn-benefits", {}, project="outro-projeto")
        )
    with pytest.raises(promote.DatabaseIdentityError):
        promote.check_source_and_target(source, source)


def test_shell_override_of_the_database_list_is_refused():
    with pytest.raises(promote.DatabaseIdentityError):
        promote.reject_shell_database_override({"FIRESTORE_DATABASES": "a,b"})
    promote.reject_shell_database_override({})


def test_shell_override_uses_the_value_captured_before_the_repo_env_is_loaded(
    monkeypatch,
):
    from scripts.migration import id_tools

    # o .env do repositório define FIRESTORE_DATABASES; só o valor do shell conta
    monkeypatch.setattr(id_tools, "_SHELL_FIRESTORE_DATABASES", None)
    monkeypatch.setenv("FIRESTORE_DATABASES", '["(default)","knn-benefits"]')
    id_tools.reject_shell_database_override()
    monkeypatch.setattr(id_tools, "_SHELL_FIRESTORE_DATABASES", '["x"]')
    with pytest.raises(id_tools.DatabaseIdentityError):
        id_tools.reject_shell_database_override()


def test_main_refuses_other_databases(capsys):
    assert promote.main(["--source", "knn-benefits", "--target", "(default)"]) == 2
    assert "RECUSADO" in capsys.readouterr().err


# ------------------------------------------------------------- verificação da fonte


def test_valid_source_has_no_problems(source):
    assert promote.verify_source(source, TENANT) == []


def test_source_failures_are_reported(source):
    partner_id = next(iter(source.data["partners"]))
    student_id = next(iter(source.data["students"]))
    source.data["students"]["STD_LEGADO_K1"] = {"tenant_id": TENANT}  # ID legado
    source.data["partners"][partner_id]["tenant_id"] = "outro"  # tenant diferente
    benefit_id = next(iter(source.data["benefits"]))
    source.data["benefits"][benefit_id]["audience"] = "texto"  # não é lista
    source.data["benefits"]["BNF_ORFAO12345X"] = {
        "partner_id": "PTN_INEXISTENTE",
        "tenant_id": TENANT,
        "audience": [],
    }  # órfão
    del source.data[UNIQUE_KEYS_COLLECTION][
        next(
            k
            for k, v in source.data[UNIQUE_KEYS_COLLECTION].items()
            if v["entity_id"] == student_id
        )
    ]  # entidade sem chave
    source.data[UNIQUE_KEYS_COLLECTION]["chave-orfa"] = {
        "entity_id": "STD_NAO_EXISTE",
        "kind": "student_email",
    }  # chave órfã
    text = " | ".join(promote.verify_source(source, TENANT))
    assert "fora do formato" in text
    assert "tenant_id diferente" in text
    assert "audience" in text
    assert "sem parceiro" in text
    assert "sem chave" in text
    assert "sem entidade" in text


# ----------------------------------------------------------------------- plano


def test_plan_has_counts_warnings_and_no_values(source, target, tmp_path):
    source.data["students_fav"] = {"f": {"student_id": "x"}}
    plan = promote.build_plan(source, target, tenant=TENANT, now=NOW)
    assert plan["replace"]["students"] == {"target_loses": 1, "target_receives": 1}
    assert plan["replace"]["unique_keys"]["target_loses"] == 0
    assert plan["clear"]["students_fav"]["target_loses"] == 1
    assert plan["preserved_in_target"] == [
        "courses",
        "outra_colecao",
        "partners_to_fix",
    ]
    assert plan["subcollections_under_deleted"] == 0
    warnings = " ".join(plan["warnings"])
    assert "students_fav" in warnings and "users" in warnings
    path = promote.write_plan(plan, NOW, tmp_path)
    saved = path.read_text(encoding="utf-8")
    assert SECRET_EMAIL not in saved and "Velho" not in saved
    assert source.writes == 0 and target.writes == 0


def test_plan_warns_when_employees_fav_has_documents(source, target):
    target.data["employees_fav"] = {"e": {"employee_id": "EMP_OLD_AA"}}
    plan = promote.build_plan(source, target, tenant=TENANT, now=NOW)
    assert plan["clear"]["employees_fav"]["target_loses"] == 1
    assert any("employees_fav" in w for w in plan["warnings"])


def test_plan_counts_subcollections(source, target, monkeypatch):
    monkeypatch.setattr(
        FakeDocumentReference, "collections", lambda self: iter([object()])
    )
    plan = promote.build_plan(source, target, tenant=TENANT, now=NOW)
    assert plan["subcollections_under_deleted"] > 0


# -------------------------------------------------------------- salvaguardas do apply


def apply_kwargs(plan, source, tmp_path, target, **override):
    kwargs = {
        "plan": plan,
        "source": source,
        "allow_production": True,
        "confirm_database": "knn-benefits",
        "backup_folder": verified_backup(target, tmp_path),
        "now": NOW,
    }
    kwargs.update(override)
    return kwargs


def test_apply_accepts_when_everything_is_in_order(source, target, tmp_path):
    plan = promote.build_plan(source, target, tenant=TENANT, now=NOW)
    promote.check_apply_preconditions(**apply_kwargs(plan, source, tmp_path, target))


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"allow_production": False}, "--allow-production"),
        ({"confirm_database": None}, "Confirmação ausente"),
        ({"confirm_database": "(default)"}, "Confirmação ausente"),
        ({"backup_folder": None}, "--backup"),
    ],
)
def test_apply_refuses_each_missing_flag(source, target, tmp_path, override, message):
    plan = promote.build_plan(source, target, tenant=TENANT, now=NOW)
    kwargs = apply_kwargs(plan, source, tmp_path, target, **override)
    with pytest.raises(promote.PromotionRefused, match=message):
        promote.check_apply_preconditions(**kwargs)


def test_apply_refuses_a_backup_of_another_database_or_too_old(
    source, target, tmp_path
):
    plan = promote.build_plan(source, target, tenant=TENANT, now=NOW)
    other_root = tmp_path / "dev"
    other_root.mkdir()
    other = backup_database(
        fake("(default)", dev_data()), "(default)", other_root, now=NOW
    )
    with pytest.raises(promote.PromotionRefused, match="Backup não aceito"):
        promote.check_apply_preconditions(
            **apply_kwargs(plan, source, tmp_path, target, backup_folder=other)
        )
    with pytest.raises(promote.PromotionRefused, match="Backup não aceito"):
        promote.check_apply_preconditions(
            **apply_kwargs(
                plan, source, tmp_path, target, now=NOW + timedelta(hours=25)
            )
        )


def test_apply_refuses_a_tampered_backup(source, target, tmp_path):
    plan = promote.build_plan(source, target, tenant=TENANT, now=NOW)
    folder = verified_backup(target, tmp_path)
    next(folder.glob("students*.json")).write_text("{}", encoding="utf-8")
    with pytest.raises(promote.PromotionRefused, match="Backup não aceito"):
        promote.check_apply_preconditions(
            **apply_kwargs(plan, source, tmp_path, target, backup_folder=folder)
        )


def test_apply_refuses_a_bad_source_subcollections_or_a_source_that_changed(
    source, target, tmp_path, monkeypatch
):
    plan = promote.build_plan(source, target, tenant=TENANT, now=NOW)
    kwargs = apply_kwargs(plan, source, tmp_path, target)

    bad = dict(plan, source_problems=["algo"])
    with pytest.raises(promote.PromotionRefused, match="fonte falhou"):
        promote.check_apply_preconditions(**dict(kwargs, plan=bad))

    sub = dict(plan, subcollections_under_deleted=2)
    with pytest.raises(promote.PromotionRefused, match="subcoleções"):
        promote.check_apply_preconditions(**dict(kwargs, plan=sub))

    source.data["students"]["STD_NOVO000000X"] = {"tenant_id": TENANT}
    with pytest.raises(promote.PromotionRefused, match="fonte mudou"):
        promote.check_apply_preconditions(**kwargs)


# ----------------------------------------------------------------------- execução


def test_dry_run_writes_nothing(source, target, tmp_path):
    promote.build_plan(source, target, tenant=TENANT, now=NOW)
    assert source.writes == 0 and target.writes == 0


def test_apply_replaces_clears_and_preserves(source, target, monkeypatch):
    original_source = json.dumps(source.data, sort_keys=True, default=str)
    preserved = {
        name: json.dumps(target.data[name], sort_keys=True)
        for name in ("courses", "partners_to_fix", "outra_colecao")
    }
    target.data["employees_fav"] = {"e": {"employee_id": "EMP_OLD_AA"}}
    target.data["validation_codes"] = {"123456": {"x": 1}}
    target.data["partner_benefits_index"] = {"p": {"x": 1}}
    plan = promote.build_plan(source, target, tenant=TENANT, now=NOW)

    # create (nunca set): o set do lote falharia o teste
    monkeypatch.setattr(
        FakeBatch, "set", lambda *a, **k: pytest.fail("set não é permitido")
    )
    result = promote.apply_promotion(source, target, plan)

    assert result == {"ok": True, "differences": []}
    for name in promote.REPLACED_COLLECTIONS:
        assert target.data[name] == source.data[name]  # mesmos IDs, mesmo conteúdo
    for name in promote.CLEARED_COLLECTIONS:
        assert not target.data.get(name)
    for name, snapshot in preserved.items():
        assert json.dumps(target.data[name], sort_keys=True) == snapshot
    assert "users" not in target.data  # coleção só da fonte não é promovida
    assert json.dumps(source.data, sort_keys=True, default=str) == original_source
    assert source.writes == 0  # nada escrito em (default)
    assert check_integrity(target)["problems"] == []


def test_apply_reports_a_difference_found_when_rereading(source, target, monkeypatch):
    plan = promote.build_plan(source, target, tenant=TENANT, now=NOW)
    real_copy = promote._copy_collection

    def lossy(src, dst, name):
        count = real_copy(src, dst, name)
        if name == "students":
            dst.data["students"].pop(next(iter(dst.data["students"])))
        return count

    monkeypatch.setattr(promote, "_copy_collection", lossy)
    result = promote.apply_promotion(source, target, plan)
    assert result["ok"] is False
    assert any(d.startswith("students") for d in result["differences"])


# ------------------------------------------------------------------ restore (volta)


def test_restore_production_requires_every_flag(target, tmp_path):
    folder = verified_backup(target, tmp_path)
    check = restore.check_restore_preconditions
    refused = restore.ReseedRefused
    with pytest.raises(refused, match="--allow-production"):
        check(
            database_name="knn-benefits",
            backup_folder=folder,
            confirm_database="knn-benefits",
        )
    with pytest.raises(refused, match="--backup"):
        check(
            database_name="knn-benefits",
            backup_folder=None,
            confirm_database="knn-benefits",
            allow_production=True,
        )
    with pytest.raises(refused, match="Confirmação ausente"):
        check(
            database_name="knn-benefits",
            backup_folder=folder,
            confirm_database=None,
            allow_production=True,
        )
    dev_root = tmp_path / "dev"
    dev_root.mkdir()
    dev_backup = backup_database(fake("(default)", {}), "(default)", dev_root, now=NOW)
    with pytest.raises(refused, match="Backup não aceito"):
        check(
            database_name="knn-benefits",
            backup_folder=dev_backup,
            confirm_database="knn-benefits",
            allow_production=True,
        )
    check(
        database_name="knn-benefits",
        backup_folder=folder,
        confirm_database="knn-benefits",
        allow_production=True,
    )  # a idade de 24 h não vale na volta: o backup é de NOW, validado sem relógio


def test_restore_default_database_is_unchanged(tmp_path):
    dev = fake("(default)", {"students": {"STD_A": {"n": 1}}})
    folder = backup_database(dev, "(default)", tmp_path)  # backup de agora
    dev.data["students"]["STD_B"] = {"n": 2}
    dev.data["extra"] = {"x": {"v": 1}}
    result = restore.restore_backup(dev, folder, "(default)")
    assert set(dev.data["students"]) == {"STD_A"}
    assert dev.data["extra"] == {"x": {"v": 1}}  # fora do manifesto: intocada
    assert not any(key.startswith("esvaziados") for key in result)
    assert restore.plan_restore(folder, "(default)")["empty"] == []


def test_restore_after_promotion_undoes_everything(source, target, tmp_path):
    before = json.loads(json.dumps(target.data, default=str))
    folder = verified_backup(target, tmp_path)
    plan = promote.build_plan(source, target, tenant=TENANT, now=NOW)
    promote.apply_promotion(source, target, plan)
    assert target.data.get(UNIQUE_KEYS_COLLECTION)  # a promoção criou chaves

    dry = restore.plan_restore(folder, "knn-benefits")
    assert set(dry["empty"]) == {
        "unique_keys",
        "metadata",
        "tenants",
        "employees_fav",
        "validation_codes",
        "partner_benefits_index",
    }
    assert dry["restore"]["students"] == 1

    restore.restore_backup(target, folder, "knn-benefits")
    assert not target.data.get(UNIQUE_KEYS_COLLECTION)  # as chaves da promoção somem
    assert not target.data.get("metadata") and not target.data.get("tenants")
    for name, documents in before.items():
        assert json.loads(json.dumps(target.data[name], default=str)) == documents


def test_restore_dry_run_does_not_write(target, tmp_path):
    folder = verified_backup(target, tmp_path)
    restore.plan_restore(folder, "knn-benefits")
    assert target.writes == 0


# ------------------------------------------------------------------ claims do Auth


class FakeAuth:
    def __init__(self, users, state_file=None):
        self.users = users
        self.set_calls: list[tuple[str, dict]] = []
        self.state_file = state_file
        self.state_existed_at_first_write = None

    def list_users(self):
        return SimpleNamespace(iterate_all=lambda: iter(self.users))

    def set_custom_user_claims(self, uid, claims):
        if self.state_existed_at_first_write is None and self.state_file is not None:
            self.state_existed_at_first_write = self.state_file.exists()
        self.set_calls.append((uid, claims))


EXTRA = {"created_by": "admin", "entity_type": "student", "is_temp": True}


def account(uid, email, **claims):
    return SimpleNamespace(uid=uid, email=email, custom_claims=claims or None)


@pytest.fixture
def production_for_claims() -> FakeDatabase:
    return fake(
        "knn-benefits",
        {
            "students": {
                "STD_AAAAAAAAAAAA": {
                    "tenant_id": TENANT,
                    "contact": {"email": " Aluno@Example.com "},
                },
                "STD_BBBBBBBBBBBB": {
                    "tenant_id": TENANT,
                    "contact": {"email": "dup@example.com"},
                },
                "STD_CCCCCCCCCCCC": {
                    "tenant_id": TENANT,
                    "contact": {"email": "DUP@example.com"},
                },
                "STD_OUTROTENANT1": {
                    "tenant_id": "outro",
                    "contact": {"email": "so-no-outro@example.com"},
                },
            },
            "employees": {
                "EMP_AAAAAAAAAAAA": {"tenant_id": TENANT, "email": "func@example.com"}
            },
            "partners": {
                "PTN_AAAAAAAAAAAA": {
                    "tenant_id": TENANT,
                    "contact": {"email": "parceiro@example.com"},
                }
            },
        },
    )


def run_plan(users, database):
    index = claims_mod.build_email_index(database, TENANT)
    return claims_mod.plan_links(users, index, TENANT)


def test_links_exactly_one_match_and_preserves_extra_claims(production_for_claims):
    users = [
        account(
            "uid-student-0001",
            "aluno@example.com",
            role="student",
            tenant=TENANT,
            **EXTRA,
        ),
        account(
            "uid-employee-001",
            "FUNC@example.com ",
            role="employee",
            tenant=TENANT,
            **EXTRA,
        ),
        account(
            "uid-partner-0001",
            "parceiro@example.com",
            role="partner",
            tenant=TENANT,
            **EXTRA,
        ),
    ]
    changes, counts = run_plan(users, production_for_claims)
    assert (
        counts["ligar:student"]
        == counts["ligar:employee"]
        == counts["ligar:partner"]
        == 1
    )
    by_uid = {c.uid: c for c in changes}
    student = by_uid["uid-student-0001"]
    assert student.new == {
        "role": "student",
        "tenant": TENANT,
        "entity_id": "STD_AAAAAAAAAAAA",
        **EXTRA,
    }
    assert student.previous == {"role": "student", "tenant": TENANT, **EXTRA}
    assert by_uid["uid-employee-001"].new["entity_id"] == "EMP_AAAAAAAAAAAA"
    assert by_uid["uid-partner-0001"].new["entity_id"] == "PTN_AAAAAAAAAAAA"


def test_zero_or_many_matches_and_other_tenants_are_not_changed(production_for_claims):
    users = [
        account(
            "uid-no-match-001", "ninguem@example.com", role="student", tenant=TENANT
        ),
        account("uid-ambiguous-01", "dup@example.com", role="student", tenant=TENANT),
        account(
            "uid-other-tenant", "so-no-outro@example.com", role="student", tenant=TENANT
        ),
    ]
    changes, counts = run_plan(users, production_for_claims)
    assert changes == []
    assert (
        counts["sem_correspondencia:student"] == 2
    )  # inclui a entidade de outro tenant
    assert counts["ambiguas:student"] == 1


def test_admin_accounts_without_role_and_other_tenant_are_untouched(
    production_for_claims,
):
    users = [
        account("uid-admin-000001", "aluno@example.com", role="admin", tenant=TENANT),
        account("uid-norole-00001", "aluno@example.com"),
        SimpleNamespace(
            uid="uid-empty-claims", email="aluno@example.com", custom_claims={}
        ),
        account(
            "uid-tenant-other1", "aluno@example.com", role="student", tenant="outro"
        ),
        account("uid-weird-role-01", "aluno@example.com", role="Aluno", tenant=TENANT),
    ]
    changes, counts = run_plan(users, production_for_claims)
    assert changes == []
    assert counts["intocadas:admin_ou_sem_papel"] == 4
    assert counts["intocadas:tenant_diferente:student"] == 1


def test_already_linked_and_conflicting_accounts_are_not_written(production_for_claims):
    users = [
        account(
            "uid-linked-00001",
            "aluno@example.com",
            role="student",
            tenant=TENANT,
            entity_id="STD_AAAAAAAAAAAA",
        ),
        account(
            "uid-conflict-001",
            "aluno@example.com",
            role="student",
            tenant=TENANT,
            entity_id="STD_ZZZZZZZZZZZZ",
        ),
    ]
    changes, counts = run_plan(users, production_for_claims)
    assert changes == []
    assert counts["ja_ligadas:student"] == 1 and counts["conflito:student"] == 1


def test_previous_state_is_written_before_the_first_write_and_has_no_email(
    production_for_claims, tmp_path
):
    users = [
        account(
            "uid-student-0001",
            "aluno@example.com",
            role="student",
            tenant=TENANT,
            **EXTRA,
        )
    ]
    changes, _ = run_plan(users, production_for_claims)
    state_file = tmp_path / "auth-claims.json"
    auth = FakeAuth(users, state_file)

    claims_mod.write_previous_state(changes, state_file, NOW)
    assert claims_mod.apply_changes(auth, changes) == 1
    assert auth.state_existed_at_first_write is True
    saved = state_file.read_text(encoding="utf-8")
    assert "aluno@example.com" not in saved
    assert json.loads(saved)["accounts"] == [
        {
            "uid": "uid-student-0001",
            "claims": {"role": "student", "tenant": TENANT, **EXTRA},
        }
    ]


def test_restore_gives_back_the_previous_claims(production_for_claims, tmp_path):
    users = [
        account(
            "uid-student-0001",
            "aluno@example.com",
            role="student",
            tenant=TENANT,
            **EXTRA,
        )
    ]
    changes, _ = run_plan(users, production_for_claims)
    state_file = claims_mod.write_previous_state(changes, tmp_path / "estado.json", NOW)

    auth = FakeAuth(users)
    dry = claims_mod.restore_claims(auth, state_file, apply=False)
    assert dry == {"contas": 1, "restauradas": 0} and auth.set_calls == []
    done = claims_mod.restore_claims(auth, state_file, apply=True)
    assert done == {"contas": 1, "restauradas": 1}
    assert auth.set_calls == [
        ("uid-student-0001", {"role": "student", "tenant": TENANT, **EXTRA})
    ]


def test_restore_refuses_a_state_file_of_another_project(tmp_path):
    state_file = tmp_path / "estado.json"
    state_file.write_text(json.dumps({"project": "outro", "accounts": []}))
    with pytest.raises(claims_mod.LinkRefused):
        claims_mod.restore_claims(FakeAuth([]), state_file, apply=True)


def test_project_and_confirmation_guards():
    claims_mod.check_project("knn-benefits")
    with pytest.raises(claims_mod.LinkRefused):
        claims_mod.check_project("outro-projeto")
    with pytest.raises(claims_mod.LinkRefused):
        claims_mod.check_project(None)
    claims_mod.check_apply_preconditions("knn-benefits")
    for wrong in (None, "", "(default)"):
        with pytest.raises(claims_mod.LinkRefused):
            claims_mod.check_apply_preconditions(wrong)


def test_output_never_shows_emails_or_full_uids(production_for_claims):
    users = [
        account(
            "uid-student-0001-complete",
            "aluno@example.com",
            role="student",
            tenant=TENANT,
        )
    ]
    changes, counts = run_plan(users, production_for_claims)
    out = io.StringIO()
    claims_mod.print_counts(counts, changes, out)
    text = out.getvalue()
    assert "aluno@example.com" not in text
    assert "uid-student-0001-complete" not in text
    assert "STD_AAAAAAAAAAAA" not in text
    assert "ligar:student: 1" in text


# ------------------------------------------------- emenda 3: papel de funcionário


def candidates_for(users, database):
    index = claims_mod.build_email_index(database, TENANT)
    return claims_mod.find_employee_candidates(users, index, TENANT)


def test_candidates_are_role_less_accounts_with_exactly_one_free_employee(
    production_for_claims,
):
    users = [
        account("uid-zzz-sem-papel-1", "func@example.com"),
        account("uid-aaa-admin-0001", "func@example.com", role="admin", tenant=TENANT),
        account(
            "uid-bbb-aluno-0001", "func@example.com", role="student", tenant=TENANT
        ),
        account("uid-ccc-sem-match-1", "ninguem@example.com"),
        account("uid-ddd-outro-tenant", "func@example.com", tenant="outro"),
    ]
    found = candidates_for(users, production_for_claims)
    assert [c.uid for c in found] == ["uid-zzz-sem-papel-1"]
    assert found[0].employee_id == "EMP_AAAAAAAAAAAA"


def test_candidates_exclude_employees_already_linked_and_disabled_accounts(
    production_for_claims,
):
    linked = [
        account(
            "uid-aaa-ja-ligada-1", "outra@example.com", entity_id="EMP_AAAAAAAAAAAA"
        ),
        account("uid-bbb-sem-papel-1", "func@example.com"),
    ]
    assert candidates_for(linked, production_for_claims) == []
    disabled = account("uid-ccc-desligada-1", "func@example.com")
    disabled.disabled = True
    assert candidates_for([disabled], production_for_claims) == []


def test_candidates_are_sorted_by_uid_and_the_number_picks_one(production_for_claims):
    production_for_claims.collection("employees").document("EMP_BBBBBBBBBBBB").set(
        {"tenant_id": TENANT, "email": "func2@example.com"}
    )
    users = [
        account("uid-zzz-sem-papel-1", "func@example.com"),
        account("uid-aaa-sem-papel-1", "func2@example.com"),
    ]
    found = candidates_for(users, production_for_claims)
    assert [c.uid for c in found] == ["uid-aaa-sem-papel-1", "uid-zzz-sem-papel-1"]
    assert claims_mod.select_candidate(found, 2).uid == "uid-zzz-sem-papel-1"
    for wrong in (None, 0, 3, -1):
        with pytest.raises(claims_mod.LinkRefused):
            claims_mod.select_candidate(found, wrong)


def test_grant_merges_claims_and_restore_returns_the_account_to_no_role(
    production_for_claims, tmp_path
):
    users = [account("uid-zzz-sem-papel-1", "func@example.com", note="x")]
    candidate = candidates_for(users, production_for_claims)[0]
    change = claims_mod.grant_employee_change(candidate, TENANT)
    assert change.new == {
        "note": "x",
        "role": "employee",
        "tenant": TENANT,
        "entity_id": "EMP_AAAAAAAAAAAA",
    }
    assert change.previous == {"note": "x"}

    state_file = tmp_path / "estado.json"
    auth = FakeAuth(users, state_file)
    claims_mod.write_previous_state([change], state_file, NOW)
    assert claims_mod.apply_changes(auth, [change]) == 1
    assert auth.state_existed_at_first_write is True

    claims_mod.restore_claims(auth, state_file, apply=True)
    assert auth.set_calls[-1] == ("uid-zzz-sem-papel-1", {"note": "x"})


def test_restore_of_an_account_that_had_no_claims_removes_them(
    production_for_claims, tmp_path
):
    users = [account("uid-zzz-sem-papel-1", "func@example.com")]
    candidate = candidates_for(users, production_for_claims)[0]
    change = claims_mod.grant_employee_change(candidate, TENANT)
    state_file = claims_mod.write_previous_state([change], tmp_path / "e.json", NOW)
    auth = FakeAuth(users)
    claims_mod.restore_claims(auth, state_file, apply=True)
    assert auth.set_calls == [("uid-zzz-sem-papel-1", None)]


def test_candidate_listing_masks_emails_and_hides_full_ids(production_for_claims):
    users = [account("uid-zzz-sem-papel-complete", "func@example.com")]
    out = io.StringIO()
    claims_mod.print_candidates(candidates_for(users, production_for_claims), out)
    text = out.getvalue()
    assert "func@example.com" not in text
    assert "f***c@example.com" in text
    assert "uid-zzz-sem-papel-complete" not in text
    assert "EMP_AAAAAAAAAAAA" not in text
    assert "[1]" in text


def test_mask_email_handles_odd_values():
    assert claims_mod.mask_email("a@x.com") == "a***@x.com"
    assert claims_mod.mask_email("sem-arroba") == "***"
    assert claims_mod.mask_email(None) == "***"


# ---------------------------------------------------------------- E2E estendido


def test_e2e_requires_entity_id_for_student_employee_and_partner_but_not_admin():
    from scripts.testing.e2e.id_token_auth_test import CHECKS, claims_problems

    for role in ("student", "employee", "partner"):
        assert claims_problems(role, {"role": role, "tenant": TENANT}) == [
            "entity_id ausente"
        ]
        assert (
            claims_problems(role, {"role": role, "tenant": TENANT, "entity_id": "X"})
            == []
        )
    assert claims_problems("admin", {"role": "admin", "tenant": TENANT}) == []
    assert claims_problems(
        "student", {"role": "admin", "tenant": TENANT, "entity_id": "X"}
    ) == ["role diferente do esperado"]
    # a tabela só tem GET e os caminhos novos da stage 010
    paths = {(role, path) for role, path, _ in CHECKS}
    assert ("partner", "/partner/me") in paths and ("employee", "/partner/me") in paths
    assert ("student", "/student/partners") in paths and (
        "employee",
        "/employee/benefits",
    ) in paths
    assert ("admin", "/admin/partners?limit=1") in paths and (
        "admin",
        "/admin/benefits?limit=1",
    ) in paths
