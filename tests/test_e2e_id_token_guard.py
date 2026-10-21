"""O E2E de ID token nunca roda contra o Firebase Auth real por acidente (stage 007)."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "testing"
    / "e2e"
    / "id_token_auth_test.py"
)


def _load():
    spec = importlib.util.spec_from_file_location("id_token_auth_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_refuses_without_emulator_or_explicit_opt_in(monkeypatch):
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    monkeypatch.delenv("E2E_ALLOW_REAL_AUTH", raising=False)

    with pytest.raises(SystemExit):
        _load().ensure_safe_environment()


def test_emulator_mode_is_allowed(monkeypatch):
    monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", "127.0.0.1:9099")

    assert _load().ensure_safe_environment() is True


def test_real_auth_needs_the_explicit_flag(monkeypatch):
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    monkeypatch.setenv("E2E_ALLOW_REAL_AUTH", "true")

    assert _load().ensure_safe_environment() is False
