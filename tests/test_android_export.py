import pytest

from scripts.export_android_session import validate_document


def test_android_export_only_retains_auth_fields():
    data = validate_document(
        {
            "ready": True,
            "phone": "972500000000",
            "session_token": "ab" * 16,
            "token_type": 0,
            "unrelated": "must not be exported",
        }
    )
    assert data == {
        "phone": "972500000000",
        "session_token": "AB" * 16,
        "token_type": 0,
    }


@pytest.mark.parametrize(
    "value",
    [
        None,
        {"ready": False},
        {"ready": True, "phone": "972500000000", "session_token": "ab" * 16, "token_type": 1},
        {"ready": True, "phone": "972500000000", "session_token": "ab" * 16, "token_type": False},
        {"ready": True, "phone": "invalid", "session_token": "ab" * 16, "token_type": 0},
        {"ready": True, "phone": "972500000000", "session_token": "invalid", "token_type": 0},
    ],
)
def test_android_export_rejects_invalid_or_linked_sessions(value):
    with pytest.raises(ValueError):
        validate_document(value)
