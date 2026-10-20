"""Nome do arquivo de logo depende só do ID do parceiro (stage 005, E-012)."""

import pytest
from fastapi import HTTPException

from src.utils.id_generators import IDGenerators
from src.utils.upload_service import UploadService


@pytest.fixture
def service():
    """Instância sem inicializar Storage: os métodos testados não usam o bucket."""
    return UploadService.__new__(UploadService)


def test_filename_is_partner_id_plus_extension(service):
    partner_id = IDGenerators.generate_partner_id()
    assert (
        service._generate_filename(partner_id, "EDU", "Logo.PNG") == f"{partner_id}.png"
    )


def test_category_does_not_enter_the_filename(service):
    partner_id = IDGenerators.generate_partner_id()
    first = service._generate_filename(partner_id, "EDU", "a.jpg")
    second = service._generate_filename(partner_id, "SAU", "a.jpg")
    assert first == second


def test_legacy_partner_id_is_rejected(service):
    with pytest.raises(HTTPException) as error:
        service._generate_filename("PTN_A1E3018_AUT", "AUT", "a.png")
    assert error.value.status_code == 400
