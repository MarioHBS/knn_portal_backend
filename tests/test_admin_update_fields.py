"""Conversão do payload de atualização para o formato do Firestore (stage 007)."""

from datetime import UTC, date, datetime

from src.api.admin import _to_firestore_update_data
from src.models import CollectionType


def test_date_becomes_midnight_utc_datetime():
    result = _to_firestore_update_data(
        CollectionType.STUDENT, {"active_until": date(2030, 1, 1)}
    )

    assert result["active_until"] == datetime(2030, 1, 1, tzinfo=UTC)


def test_datetime_is_left_untouched():
    moment = datetime(2030, 1, 1, 10, 30, tzinfo=UTC)

    result = _to_firestore_update_data(CollectionType.STUDENT, {"active_until": moment})

    assert result["active_until"] is moment


def test_student_fields_map_to_nested_document_paths():
    result = _to_firestore_update_data(
        CollectionType.STUDENT,
        {
            "name": "Ana",
            "student_occupation": "Dev",
            "student_phone": "11999990000",
            "zip": "01001000",
            "add_neighbor": "Centro",
            "guardian_name": "Mãe",
        },
    )

    assert result == {
        "name": "Ana",
        "occupation": "Dev",
        "contact.phone": "11999990000",
        "address.zip": "01001000",
        "address.neighborhood": "Centro",
        "guardian.name": "Mãe",
    }


def test_other_collections_keep_their_keys():
    result = _to_firestore_update_data(
        CollectionType.EMPLOYEE, {"name": "Bia", "zip": "01001000"}
    )

    assert result == {"name": "Bia", "zip": "01001000"}
