"""O console precisa aceitar emoji mesmo com a codificação padrão do Windows (cp1252)."""

import io

from src._console import ensure_utf8_streams


def _cp1252_stream():
    return io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")


def test_cp1252_stream_rejects_emoji_before_the_fix():
    stream = _cp1252_stream()
    try:
        stream.write("❌ erro")
        stream.flush()
        raised = False
    except UnicodeEncodeError:
        raised = True
    assert raised


def test_ensure_utf8_streams_lets_emoji_through():
    stream = _cp1252_stream()

    ensure_utf8_streams(stream)
    stream.write("❌ \U0001f50d ok")
    stream.flush()

    assert stream.buffer.getvalue().decode("utf-8") == "❌ \U0001f50d ok"


def test_streams_without_reconfigure_are_ignored():
    ensure_utf8_streams(object(), None, io.StringIO())
