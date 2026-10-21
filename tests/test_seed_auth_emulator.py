"""Testes do script scripts/development/seed_auth_emulator.py (stage 007)."""

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "development"
    / "seed_auth_emulator.py"
)


def _load():
    spec = importlib.util.spec_from_file_location("seed_auth_emulator", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeAuth:
    """Substituto mínimo do firebase_admin.auth, só em memória."""

    class UserNotFoundError(Exception):
        pass

    def __init__(self):
        self.users: dict[str, dict] = {}
        self.claims: dict[str, dict] = {}

    def get_user_by_email(self, email):
        if email not in self.users:
            raise self.UserNotFoundError(email)
        return type("U", (), {"uid": self.users[email]["uid"]})()

    def create_user(self, **kwargs):
        uid = f"uid-{len(self.users) + 1:04d}-abcdef"
        self.users[kwargs["email"]] = {"uid": uid, **kwargs}
        return type("U", (), {"uid": uid})()

    def update_user(self, uid, **kwargs):
        for data in self.users.values():
            if data["uid"] == uid:
                data.update(kwargs)

    def set_custom_user_claims(self, uid, claims):
        self.claims[uid] = claims


def test_refuses_to_run_without_emulator_host(monkeypatch, tmp_path):
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    module = _load()

    with pytest.raises(SystemExit) as exc:
        module.main(["--output", str(tmp_path / "accounts.json")])

    assert exc.value.code != 0
    assert not (tmp_path / "accounts.json").exists()


def test_seed_creates_four_accounts_with_claims(tmp_path, capsys):
    module = _load()
    auth = FakeAuth()
    entities = {
        "tenant": "knn-dev-tenant",
        "student": "STD_4D8FQ2M6V0ZC",
        "employee": "EMP_4D8FQ2M6V0ZC",
        "partner": "PTN_4D8FQ2M6V0ZC",
    }
    out = tmp_path / "accounts.json"

    module.seed(auth, entities, out)

    assert len(auth.users) == 4
    by_role = {c["role"]: c for c in auth.claims.values()}
    assert set(by_role) == {"admin", "employee", "partner", "student"}
    assert all(c["tenant"] == "knn-dev-tenant" for c in by_role.values())
    assert "entity_id" not in by_role["admin"]
    assert by_role["student"]["entity_id"] == "STD_4D8FQ2M6V0ZC"
    assert by_role["partner"]["entity_id"] == "PTN_4D8FQ2M6V0ZC"

    saved = json.loads(out.read_text(encoding="utf-8"))
    assert set(saved) == {"admin", "employee", "partner", "student"}

    printed = capsys.readouterr().out
    for account in saved.values():
        assert account["password"] not in printed
        assert account["email"] not in printed
    for data in auth.users.values():
        assert data["uid"] not in printed


def test_seed_is_idempotent(tmp_path):
    module = _load()
    auth = FakeAuth()
    entities = {"tenant": "t", "student": "STD_1", "employee": "EMP_1", "partner": "PTN_1"}

    module.seed(auth, entities, tmp_path / "a.json")
    module.seed(auth, entities, tmp_path / "a.json")

    assert len(auth.users) == 4
