"""Geração e validação de IDs das entidades principais.

O ID é opaco, aleatório e imutável: prefixo da entidade + 12 caracteres
sorteados do alfabeto base32 de Crockford (sem I, L, O, U), 16 caracteres no
total. Nenhum dado do cadastro (nome, CEP, telefone, e-mail, CNPJ, curso, cargo,
categoria) entra no ID; esses valores ficam só como campos do documento.

Este módulo não garante unicidade: quem garante é a criação atômica no banco
(`FirestoreClient.create_entity`), que falha se o ID já existir, e a geração de
um novo ID em `create_new_entity`. A unicidade de negócio (e-mail, CNPJ) vive em
`src/utils/entity_keys.py`.
"""

import re
import secrets

ID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
ID_SUFFIX_LENGTH = 12

ID_PREFIXES = {
    "student": "STD",
    "employee": "EMP",
    "partner": "PTN",
    "benefit": "BNF",
}

_ID_PATTERNS = {
    id_type: re.compile(rf"^{prefix}_[0-9A-HJKMNP-TV-Z]{{{ID_SUFFIX_LENGTH}}}$")
    for id_type, prefix in ID_PREFIXES.items()
}


class IDGenerators:
    """Geradores de IDs opacos das entidades principais."""

    @classmethod
    def new_id(cls, prefix: str) -> str:
        """Gera `<prefixo>_<12 caracteres aleatórios>`.

        Args:
            prefix: um de STD, EMP, PTN ou BNF.

        Raises:
            ValueError: se o prefixo não for conhecido.
        """
        if prefix not in ID_PREFIXES.values():
            raise ValueError(f"Prefixo de ID desconhecido: {prefix!r}")
        suffix = "".join(secrets.choice(ID_ALPHABET) for _ in range(ID_SUFFIX_LENGTH))
        return f"{prefix}_{suffix}"

    @classmethod
    def generate_student_id(cls) -> str:
        """ID de aluno: `STD_` + 12 caracteres."""
        return cls.new_id(ID_PREFIXES["student"])

    @classmethod
    def generate_employee_id(cls) -> str:
        """ID de funcionário: `EMP_` + 12 caracteres."""
        return cls.new_id(ID_PREFIXES["employee"])

    @classmethod
    def generate_partner_id(cls) -> str:
        """ID de parceiro: `PTN_` + 12 caracteres."""
        return cls.new_id(ID_PREFIXES["partner"])

    @classmethod
    def generate_benefit_id(cls) -> str:
        """ID de benefício: `BNF_` + 12 caracteres, independente do parceiro."""
        return cls.new_id(ID_PREFIXES["benefit"])

    @classmethod
    def validate_id_format(cls, id_str: str, id_type: str) -> bool:
        """Valida se um ID está no formato atual.

        Args:
            id_str: ID a validar.
            id_type: 'student', 'employee', 'partner' ou 'benefit'.

        Returns:
            True se o formato estiver correto. IDs do esquema antigo (por exemplo
            `STD_A3S21321_K1`) são rejeitados.
        """
        pattern = _ID_PATTERNS.get(id_type)
        if pattern is None or not isinstance(id_str, str):
            return False
        return bool(pattern.match(id_str))


# Instância global para uso direto
id_generators = IDGenerators()
