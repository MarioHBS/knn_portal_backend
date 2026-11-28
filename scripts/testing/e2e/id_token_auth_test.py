#!/usr/bin/env python3
"""Teste E2E de autenticação por ID token do Firebase (stage 007, D-012).

Faz login com e-mail e senha, pega o ID token e chama a API direto com
``Authorization: Bearer`` (sem /users/login, sem JWT local). Por papel confere:
``/v1/users/me`` com as claims esperadas (aluno, funcionário e parceiro também com
``entity_id`` não vazio), rotas permitidas, rotas de outro papel (403) e a recusa
sem token. Só faz GET: nada grava na API.

Por padrão só roda contra o emulador do Firebase Auth (as contas vêm de
``scripts/development/seed_auth_emulator.py``); recusa rodar sem
``FIREBASE_AUTH_EMULATOR_HOST``. Contra o Firebase real (compartilhado com
produção) só com ``E2E_ALLOW_REAL_AUTH=true``, ``FB_API_KEY`` e as credenciais
em ``E2E_<PAPEL>_EMAIL`` / ``E2E_<PAPEL>_PASSWORD``. Nada sensível é impresso.

Contra a API implantada (stage 010, quem digita as credenciais é o responsável;
nunca em arquivo, só no ambiente do próprio terminal)::

    E2E_ALLOW_REAL_AUTH=true FB_API_KEY=<chave web>     E2E_ADMIN_EMAIL=... E2E_ADMIN_PASSWORD=...     E2E_EMPLOYEE_EMAIL=... E2E_EMPLOYEE_PASSWORD=...     E2E_PARTNER_EMAIL=... E2E_PARTNER_PASSWORD=...     E2E_STUDENT_EMAIL=... E2E_STUDENT_PASSWORD=...         python scripts/testing/e2e/id_token_auth_test.py         --api https://<serviço ou URL da tag>/v1

Se o login por senha falhar fora do navegador, a chave web pode ter restrição de
referrer: pare e decida com o responsável (não afrouxe a restrição por conta própria).

Uso (backend local no ar, emulador no ar, seed feito):

    FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9099 \
        python scripts/testing/e2e/id_token_auth_test.py
"""

import argparse
import json
import os
import sys
from pathlib import Path

import requests

DEFAULT_API = "http://localhost:8000/v1"
DEFAULT_ACCOUNTS = Path("data/emulator/accounts.json")
ROLES = ("admin", "employee", "partner", "student")
# papéis cujo token tem de trazer entity_id (o admin não precisa)
ROLES_WITH_ENTITY = ("employee", "partner", "student")

# (papel, caminho, status esperados)
CHECKS = [
    ("admin", "/users/me", {200}),
    ("admin", "/admin/students?limit=1", {200}),
    ("admin", "/admin/partners?limit=1", {200}),
    ("admin", "/admin/benefits?limit=1", {200}),
    ("admin", "/student/me", {403}),
    ("employee", "/users/me", {200}),
    ("employee", "/employee/me", {200}),
    ("employee", "/employee/benefits", {200}),
    ("employee", "/admin/students?limit=1", {403}),
    ("employee", "/partner/me", {403}),
    ("partner", "/users/me", {200}),
    ("partner", "/partner/me", {200}),
    ("partner", "/employee/me", {403}),
    ("partner", "/admin/students?limit=1", {403}),
    ("partner", "/student/me", {403}),
    ("student", "/users/me", {200}),
    ("student", "/student/me", {200}),
    ("student", "/student/benefits", {200}),
    ("student", "/student/partners", {200}),
    ("student", "/admin/students?limit=1", {403}),
    ("student", "/employee/me", {403}),
]


def claims_problems(role: str, claims: dict) -> list[str]:
    """Problemas de ``/users/me`` para ``role`` (vazio = ok); nunca devolve valores."""
    problems = []
    if claims.get("role") != role:
        problems.append("role diferente do esperado")
    if not claims.get("tenant"):
        problems.append("tenant ausente")
    if role in ROLES_WITH_ENTITY and not claims.get("entity_id"):
        problems.append("entity_id ausente")
    return problems


def ensure_safe_environment() -> bool:
    """Recusa rodar contra o Firebase real sem pedido explícito. Devolve True se for emulador."""
    if os.environ.get("FIREBASE_AUTH_EMULATOR_HOST"):
        return True
    if os.environ.get("E2E_ALLOW_REAL_AUTH", "").lower() == "true":
        return False
    raise SystemExit(
        "FIREBASE_AUTH_EMULATOR_HOST não definido e E2E_ALLOW_REAL_AUTH != true: "
        "recusando rodar contra o Firebase Auth real (compartilhado com produção)."
    )


def load_accounts(use_emulator: bool, accounts_file: Path) -> dict[str, dict[str, str]]:
    if use_emulator:
        return json.loads(accounts_file.read_text(encoding="utf-8"))
    accounts = {}
    for role in ROLES:
        email = os.environ.get(f"E2E_{role.upper()}_EMAIL")
        password = os.environ.get(f"E2E_{role.upper()}_PASSWORD")
        if not email or not password:
            raise SystemExit(
                f"Defina E2E_{role.upper()}_EMAIL e E2E_{role.upper()}_PASSWORD."
            )
        accounts[role] = {"email": email, "password": password}
    return accounts


def sign_in(use_emulator: bool, email: str, password: str) -> str:
    if use_emulator:
        host = os.environ["FIREBASE_AUTH_EMULATOR_HOST"]
        url = f"http://{host}/identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=fake"
    else:
        key = os.environ.get("FB_API_KEY")
        if not key:
            raise SystemExit("Defina FB_API_KEY para o modo real.")
        url = f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={key}"
    response = requests.post(
        url,
        json={"email": email, "password": password, "returnSecureToken": True},
        timeout=20,
    )
    response.raise_for_status()
    return response.json()["idToken"]


def run(api: str, accounts_file: Path) -> int:
    use_emulator = ensure_safe_environment()
    accounts = load_accounts(use_emulator, accounts_file)
    tokens = {
        role: sign_in(use_emulator, a["email"], a["password"])
        for role, a in accounts.items()
    }

    failures = 0

    def report(label: str, got: int, expected: set[int]) -> None:
        nonlocal failures
        ok = got in expected
        failures += 0 if ok else 1
        print(
            f"{'PASS' if ok else 'FAIL'}  {label}  -> {got} (esperado {sorted(expected)})"
        )

    for role, path, expected in CHECKS:
        response = requests.get(
            f"{api}{path}",
            headers={"Authorization": f"Bearer {tokens[role]}"},
            timeout=30,
        )
        report(f"{role:8} GET {path}", response.status_code, expected)
        if path == "/users/me" and response.status_code == 200:
            problems = claims_problems(role, response.json())
            failures += 1 if problems else 0
            detail = "" if not problems else f" ({', '.join(problems)})"
            print(
                f"{'PASS' if not problems else 'FAIL'}  {role:8} "
                f"claims role/tenant/entity_id coerentes{detail}"
            )

    no_token = requests.get(f"{api}/users/me", timeout=30)
    report("sem token GET /users/me", no_token.status_code, {401, 403})

    print(f"\n{'OK' if failures == 0 else 'FALHOU'}: {failures} falha(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--api", default=DEFAULT_API)
    parser.add_argument("--accounts", type=Path, default=DEFAULT_ACCOUNTS)
    args = parser.parse_args(argv)
    return run(args.api, args.accounts)


if __name__ == "__main__":
    sys.exit(main())
