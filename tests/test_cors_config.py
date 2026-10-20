"""CORS do backend para a Vercel (stage 006, evals E-002 a E-004).

Produção aceita só o alias estável da Vercel; os previews do projeto entram por
regex ancorado, e só se `CORS_VERCEL_PREVIEW_SCOPE` estiver definido.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from src.config import build_cors_settings

BACKEND_ROOT = Path(__file__).resolve().parents[1]
STABLE = "https://knn-journeyclub.vercel.app"
SCOPE = "mariohbs-projects"

ALLOWED_PREVIEWS = [
    f"https://knn-journeyclub-n4u2a0jdt-{SCOPE}.vercel.app",
    f"https://knn-journeyclub-git-chore-decisao-deploy-frontend-{SCOPE}.vercel.app",
    f"https://knn-journeyclub-git-new-structure-{SCOPE}.vercel.app",
]
DENIED = [
    "https://knn-journeyclub-n4u2a0jdt-outro-escopo.vercel.app",
    f"https://outro-projeto-n4u2a0jdt-{SCOPE}.vercel.app",
    f"https://evil-knn-journeyclub-x-{SCOPE}.vercel.app",
    f"https://knn-journeyclub-x-{SCOPE}.vercel.app.evil.com",
    f"https://xknn-journeyclub-x-{SCOPE}.vercel.app",
    f"http://knn-journeyclub-n4u2a0jdt-{SCOPE}.vercel.app",
    f"https://knn-journeyclub-n4u2a0jdt-{SCOPE}.vercel.app/",
    f"https://knn-journeyclub-n4u2a0jdt-{SCOPE}.vercel.app:8443",
    "https://knn-journeyclub.vercel.app/",
    "https://journeyclub.com.br",
    "https://journeyclub.com.br/",
    "https://www.journeyclub.com.br",
    "https://evil.example",
]


# ------------------------------------------------------------ configuração ----


def test_production_list_has_only_the_stable_alias():
    origins, _ = build_cors_settings(is_production=True, preview_scope="")
    assert origins == [STABLE]
    assert not any(o.endswith("/") for o in origins)
    assert not any("journeyclub.com.br" in o for o in origins)


def test_development_list_is_unchanged():
    origins, _ = build_cors_settings(is_production=False, preview_scope="")
    assert "http://localhost:5173" in origins
    assert "https://portal.knnidiomas.com.br" in origins
    assert STABLE not in origins


def test_empty_scope_has_no_regex():
    assert build_cors_settings(True, "")[1] is None
    assert build_cors_settings(False, "")[1] is None


def test_scope_builds_an_anchored_regex_in_both_environments():
    for production in (True, False):
        _, regex = build_cors_settings(production, SCOPE)
        assert regex.startswith("^https://knn-journeyclub")
        assert regex.endswith(r"\.vercel\.app$")
        assert SCOPE in regex


@pytest.mark.parametrize(
    "bad_scope",
    [
        "Maiusculas",
        "com.ponto",
        "com/barra",
        "-comeca",
        "termina-",
        "dois--hifens",
        "com espaco",
    ],
)
def test_invalid_scope_is_rejected(bad_scope):
    with pytest.raises(ValueError, match="CORS_VERCEL_PREVIEW_SCOPE"):
        build_cors_settings(True, bad_scope)


def test_invalid_scope_stops_the_import():
    code = """
import sys, types
dotenv = types.ModuleType("dotenv")
dotenv.load_dotenv = lambda *a, **k: None
sys.modules["dotenv"] = dotenv
import src.config
"""
    environment = os.environ.copy()
    for key in ("ENVIRONMENT", "TESTING_MODE", "K_SERVICE"):
        environment.pop(key, None)
    environment["CORS_VERCEL_PREVIEW_SCOPE"] = "Escopo Invalido"
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "CORS_VERCEL_PREVIEW_SCOPE" in result.stderr


# ---------------------------------------------------------- middleware real ----


def _client(is_production: bool, scope: str) -> TestClient:
    origins, regex = build_cors_settings(is_production, scope)
    app = FastAPI()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_origin_regex=regex,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/ping")
    def ping():
        return {"ok": True}

    return TestClient(app)


def _preflight(client: TestClient, origin: str):
    return client.options(
        "/ping",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )


@pytest.mark.parametrize("origin", [STABLE, *ALLOWED_PREVIEWS])
def test_preflight_accepts_stable_alias_and_scoped_previews(origin):
    response = _preflight(_client(True, SCOPE), origin)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin


@pytest.mark.parametrize("origin", DENIED)
def test_preflight_refuses_everything_else(origin):
    response = _preflight(_client(True, SCOPE), origin)
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_previews_are_refused_when_no_scope_is_configured():
    for origin in ALLOWED_PREVIEWS:
        assert _preflight(_client(True, ""), origin).status_code == 400
    assert _preflight(_client(True, ""), STABLE).status_code == 200


def test_localhost_is_accepted_only_in_development():
    assert _preflight(_client(False, ""), "http://localhost:5173").status_code == 200
    assert _preflight(_client(True, SCOPE), "http://localhost:5173").status_code == 400


def test_app_wires_the_regex_into_the_cors_middleware():
    from src import config
    from src.main import app

    cors = next(m for m in app.user_middleware if m.cls is CORSMiddleware)
    assert cors.kwargs["allow_origins"] == config.CORS_ORIGINS
    assert cors.kwargs["allow_origin_regex"] == config.CORS_ORIGIN_REGEX
