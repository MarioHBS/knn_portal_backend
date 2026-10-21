"""Portal de Benefícios KNN - Módulo Principal

Este módulo contém a estrutura principal da aplicação backend do Portal de Benefícios.
"""

__version__ = "1.0.0"
__author__ = "KNN Team"

# Importar módulos principais para torná-los disponíveis.
# `_console` vem primeiro: força o console em UTF-8 antes de qualquer módulo imprimir
# (no Windows o padrão é cp1252 e emoji nos logs derrubava a rota).
from . import _console, api, models, utils

# Exportar módulos para uso externo
__all__ = ["_console", "api", "models", "utils"]
