import pytest

from custom_components.palgate_app.client import AppSession
from custom_components.palgate_app.protocol import (
    _aes,
    _login_key,
    generate_token,
    login_start_key,
    normalize_phone,
    validate_session_token,
)

PHONE = "972500000000"
TOKEN = "000102030405060708090A0B0C0D0E0F"


@pytest.mark.parametrize("phone", ["0500000000", "+972500000000", "00972500000000", "972-50-000-0000"])
def test_normalize_phone(phone):
    assert normalize_phone(phone) == PHONE


@pytest.mark.parametrize("phone", ["", "hello", "054x000000", "+972/500000000", "9" * 16])
def test_reject_invalid_phone(phone):
    with pytest.raises(ValueError):
        normalize_phone(phone)


def test_nist_aes_vector():
    key = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    plaintext = bytes.fromhex("00112233445566778899aabbccddeeff")
    ciphertext = bytes.fromhex("69c4e0d86a7b0430d8cdb78070b4c55a")
    assert _aes(plaintext, key) == ciphertext
    assert _aes(ciphertext, key, decrypt=True) == plaintext


def test_native_login_timestamp_block():
    timestamp = 1700000000
    key = _login_key()
    assert key.hex() == "76b782c93ea9a94c1f0a6b5882f2fe3b"
    block = _aes(bytes.fromhex(login_start_key(timestamp)), key, decrypt=True)
    assert block[1:3] == b"\x0a\x0a"
    assert int.from_bytes(block[10:14], "big") == timestamp


def test_sms_session_token_is_type_zero_and_time_bound():
    timestamp = 1700000000
    result = bytes.fromhex(generate_token(TOKEN, PHONE, timestamp=timestamp))
    assert len(result) == 23
    assert result[0] == 1
    assert int.from_bytes(result[1:7], "big") == int(PHONE)
    assert generate_token(TOKEN, PHONE, timestamp=timestamp) != generate_token(
        TOKEN, PHONE, timestamp=timestamp + 1
    )


def test_sms_signature_matches_original_android_native_vector(monkeypatch):
    # Captured from the unmodified original getFacialLandmarks JNI method
    # using synthetic credentials, not calculated by this implementation.
    native_plaintext = bytes.fromhex("510a0aec29cdbaabf2fb6553f10054f8")
    monkeypatch.setattr(
        "custom_components.palgate_app.protocol.secrets.token_bytes", lambda size: native_plaintext
    )
    assert generate_token(TOKEN, PHONE, timestamp=1700000000) == (
        "0100E26D845D00477E5A0C41494FAF8FEAAF5712733544"
    )


@pytest.mark.parametrize("token", ["", "x" * 32, "ab" * 15, "ab" * 17])
def test_invalid_session(token):
    with pytest.raises(ValueError):
        validate_session_token(token)


def test_credentials_repr_never_contains_secrets():
    credentials = AppSession(PHONE, TOKEN)
    assert TOKEN not in repr(credentials)
    assert PHONE not in repr(credentials)
