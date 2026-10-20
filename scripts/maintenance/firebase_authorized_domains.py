#!/usr/bin/env python3
"""Lista ou acrescenta domínios autorizados do Firebase Auth (stage 006).

O projeto Firebase é compartilhado entre dev e produção, então a operação é
restrita: ``--list`` (padrão) só lê, e ``--add`` só aceita o alias estável do
frontend (``knn-journeyclub.vercel.app``), exige ``--confirm`` e preserva todos os
domínios existentes. Curingas e outros domínios são recusados (o Firebase não
aceita curinga; previews da Vercel não podem ser autorizados e não precisam: o
login por e-mail e senha funciona em qualquer origem).

Uso::

    python scripts/maintenance/firebase_authorized_domains.py
    python scripts/maintenance/firebase_authorized_domains.py --add knn-journeyclub.vercel.app --confirm
"""

import argparse
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).parents[2]))

ALLOWED_DOMAIN = "knn-journeyclub.vercel.app"
API = "https://identitytoolkit.googleapis.com/admin/v2/projects/{project}/config"


class Client:
    """Cliente HTTP mínimo sobre ``google.auth.transport.requests.AuthorizedSession``."""

    def __init__(self, session: Any, project: str):
        self._session = session
        self._headers = {"x-goog-user-project": project}

    def get(self, url: str) -> dict[str, Any]:
        response = self._session.get(url, headers=self._headers)
        response.raise_for_status()
        return response.json()

    def patch(
        self, url: str, params: dict[str, str], body: dict[str, Any]
    ) -> dict[str, Any]:
        response = self._session.patch(
            url, params=params, json=body, headers=self._headers
        )
        response.raise_for_status()
        return response.json()


def validate_domain(domain: str) -> str:
    """Só o alias estável é aceito nesta stage; curingas e URLs são recusados."""
    if domain != ALLOWED_DOMAIN:
        raise ValueError(
            f"Domínio não permitido: {domain!r}. Só {ALLOWED_DOMAIN!r} pode ser adicionado."
        )
    return domain


def list_domains(client: Any, project: str) -> list[str]:
    return list(client.get(API.format(project=project)).get("authorizedDomains", []))


def add_domain(client: Any, project: str, domain: str, *, confirm: bool) -> list[str]:
    """Acrescenta ``domain`` preservando os existentes; devolve a lista final."""
    validate_domain(domain)
    if not confirm:
        raise PermissionError(
            "--add exige --confirm (o projeto é compartilhado com produção)"
        )

    existing = list_domains(client, project)
    if domain in existing:
        return existing

    desired = [*existing, domain]
    response = client.patch(
        API.format(project=project),
        {"updateMask": "authorizedDomains"},
        {"authorizedDomains": desired},
    )
    result = list(response.get("authorizedDomains", []))
    if not set(existing) <= set(result) or domain not in result:
        raise RuntimeError(
            "A atualização não preservou os domínios existentes; confira no console do Firebase"
        )
    return result


def main() -> int:
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="knn-benefits")
    parser.add_argument("--add", metavar="DOMINIO")
    parser.add_argument("--confirm", action="store_true")
    args = parser.parse_args()

    credentials, _ = google.auth.default(
        scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    client = Client(AuthorizedSession(credentials), args.project)

    try:
        if args.add:
            domains = add_domain(client, args.project, args.add, confirm=args.confirm)
            print(f"domínios autorizados agora: {domains}")
        else:
            print(f"domínios autorizados: {list_domains(client, args.project)}")
    except (ValueError, PermissionError, RuntimeError) as exc:
        print(f"RECUSADO: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
