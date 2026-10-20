"""Testes do gerador de IDs opacos (stage 005, D-004 emendada).

O ID é prefixo + 12 caracteres aleatórios (base32 Crockford). Nenhum dado do
cadastro entra nele; unicidade é garantida pelo banco, não pelo algoritmo.
"""

import re

import pytest

from src.utils.id_generators import IDGenerators

CROCKFORD = set("0123456789ABCDEFGHJKMNPQRSTVWXYZ")
PATTERNS = {
    "student": (r"^STD_[0-9A-HJKMNP-TV-Z]{12}$", IDGenerators.generate_student_id),
    "employee": (r"^EMP_[0-9A-HJKMNP-TV-Z]{12}$", IDGenerators.generate_employee_id),
    "partner": (r"^PTN_[0-9A-HJKMNP-TV-Z]{12}$", IDGenerators.generate_partner_id),
    "benefit": (r"^BNF_[0-9A-HJKMNP-TV-Z]{12}$", IDGenerators.generate_benefit_id),
}


@pytest.mark.parametrize("id_type", sorted(PATTERNS))
def test_generated_id_matches_format(id_type):
    pattern, generator = PATTERNS[id_type]
    for _ in range(500):
        generated = generator()
        assert re.match(pattern, generated)
        assert len(generated) == 16
        assert set(generated.split("_", 1)[1]) <= CROCKFORD
        assert IDGenerators.validate_id_format(generated, id_type)


@pytest.mark.parametrize("id_type", sorted(PATTERNS))
def test_generators_take_no_registration_data(id_type):
    _, generator = PATTERNS[id_type]
    with pytest.raises(TypeError):
        generator("Ana Souza")


def test_ids_do_not_repeat_for_identical_inputs():
    """Irmãos e filiais que colidiam no esquema antigo agora recebem IDs distintos."""
    generated = {IDGenerators.generate_student_id() for _ in range(5000)}
    assert len(generated) == 5000


def test_new_id_rejects_unknown_prefix():
    with pytest.raises(ValueError):
        IDGenerators.new_id("XXX")


@pytest.mark.parametrize(
    "legacy_id",
    [
        "STD_A3S21321_K1",
        "EMP_A1B2C3D4_PR",
        "PTN_A1E3018_AUT",
        "BNF_TL_1A2B3_DC",
    ],
)
def test_legacy_format_is_rejected(legacy_id):
    prefix = {"STD": "student", "EMP": "employee", "PTN": "partner", "BNF": "benefit"}
    assert not IDGenerators.validate_id_format(legacy_id, prefix[legacy_id[:3]])


@pytest.mark.parametrize(
    "invalid_id",
    [
        "",
        "STD_",
        "STD_ABCDEFGHIJKL",  # contém I, L (fora do alfabeto)
        "STD_0123456789AB0",  # 13 caracteres
        "std_0123456789AB",  # minúsculo
        "PTN_0123456789AB",  # prefixo errado para o tipo pedido
    ],
)
def test_invalid_ids_are_rejected(invalid_id):
    assert not IDGenerators.validate_id_format(invalid_id, "student")


def test_validate_rejects_unknown_type():
    assert not IDGenerators.validate_id_format("STD_0123456789AB", "unknown")
