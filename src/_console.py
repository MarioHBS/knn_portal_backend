"""Saída de console em UTF-8.

No Windows o console usa cp1252 e qualquer ``print``/log com emoji levantava
``UnicodeEncodeError``, derrubando a rota que o emitia (500). Sem depender de
``PYTHONUTF8=1``, forçamos UTF-8 (trocando o que não couber por ``?``).
"""

import contextlib
import sys


def ensure_utf8_streams(*streams) -> None:
    """Reconfigura os streams de texto para UTF-8, ignorando os que não suportam."""
    for stream in streams:
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue  # por exemplo, o stream de captura do pytest
        with contextlib.suppress(ValueError, OSError):
            reconfigure(encoding="utf-8", errors="replace")


ensure_utf8_streams(sys.stdout, sys.stderr)
