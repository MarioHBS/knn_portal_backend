"""Script de domínios autorizados do Firebase Auth (stage 006, eval E-010)."""

import pytest

from scripts.maintenance.firebase_authorized_domains import (
    ALLOWED_DOMAIN,
    add_domain,
    list_domains,
    validate_domain,
)

PROJECT = "projeto-teste"
EXISTING = ["localhost", "projeto.firebaseapp.com", "projeto.web.app"]


class FakeClient:
    """Cliente HTTP falso com a mesma interface mínima do script."""

    def __init__(self, domains):
        self.domains = list(domains)
        self.patches = []

    def get(self, url):
        return {"authorizedDomains": list(self.domains)}

    def patch(self, url, params, body):
        self.patches.append((url, params, body))
        self.domains = list(body["authorizedDomains"])
        return {"authorizedDomains": list(self.domains)}


def test_list_is_read_only():
    client = FakeClient(EXISTING)
    assert list_domains(client, PROJECT) == EXISTING
    assert client.patches == []


def test_add_requires_confirmation():
    client = FakeClient(EXISTING)
    with pytest.raises(PermissionError):
        add_domain(client, PROJECT, ALLOWED_DOMAIN, confirm=False)
    assert client.patches == []


def test_add_preserves_existing_domains_and_masks_the_update():
    client = FakeClient(EXISTING)
    result = add_domain(client, PROJECT, ALLOWED_DOMAIN, confirm=True)
    assert result == [*EXISTING, ALLOWED_DOMAIN]
    (url, params, body) = client.patches[0]
    assert params == {"updateMask": "authorizedDomains"}
    assert url.endswith(f"/projects/{PROJECT}/config")
    assert body == {"authorizedDomains": [*EXISTING, ALLOWED_DOMAIN]}


def test_add_is_idempotent():
    client = FakeClient([*EXISTING, ALLOWED_DOMAIN])
    add_domain(client, PROJECT, ALLOWED_DOMAIN, confirm=True)
    assert client.patches == []


@pytest.mark.parametrize(
    "domain",
    [
        "*.vercel.app",
        "vercel.app",
        "outro.vercel.app",
        "knn-journeyclub-abc-mariohbs-projects.vercel.app",
        "knn-journeyclub.vercel.app.evil.com",
        "https://knn-journeyclub.vercel.app",
        "",
    ],
)
def test_other_domains_and_wildcards_are_refused(domain):
    client = FakeClient(EXISTING)
    with pytest.raises(ValueError):
        add_domain(client, PROJECT, domain, confirm=True)
    assert client.patches == []
    with pytest.raises(ValueError):
        validate_domain(domain)


def test_a_patch_that_drops_a_domain_is_detected():
    class LossyClient(FakeClient):
        def patch(self, url, params, body):
            self.patches.append((url, params, body))
            return {"authorizedDomains": [ALLOWED_DOMAIN]}  # perdeu os existentes

    with pytest.raises(RuntimeError):
        add_domain(LossyClient(EXISTING), PROJECT, ALLOWED_DOMAIN, confirm=True)
