"""PalGate app protocol, reconstructed from the owner's local application.

The keys below are public protocol constants, not account credentials.
Session tokens must only come from a successful login to the user's account.
"""

from __future__ import annotations

import re
import secrets
import time

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_VISIBLE_KEY = bytes.fromhex("6db318e32df36a39e4c7f784142a79a2")
_ENCRYPTED_KEY = bytes.fromhex("8e2347a21dea34f447c38de16a23a9e8")
_TOKEN_KEY = bytes.fromhex("fad3257281290000000000003ab45a65")


def _aes(block: bytes, key: bytes, *, decrypt: bool = False) -> bytes:
    if len(block) != 16 or len(key) != 16:
        raise ValueError("Expected a 16-byte protocol block")
    # Vendor-defined wire format encrypts exactly one block; changing the mode
    # breaks interoperability. This is not a general-purpose encryption API.
    cipher = Cipher(algorithms.AES(key), modes.ECB())  # nosec B305
    context = cipher.decryptor() if decrypt else cipher.encryptor()
    return context.update(block) + context.finalize()


def _login_key() -> bytes:
    return _aes(_aes(_ENCRYPTED_KEY, _VISIBLE_KEY, decrypt=True), _VISIBLE_KEY, decrypt=True)


def _time_block(timestamp: int, *, randomize: bool) -> bytes:
    block = bytearray(secrets.token_bytes(16) if randomize else bytes(16))
    block[1:3] = b"\x0a\x0a"
    block[10:14] = timestamp.to_bytes(4, "big")
    return bytes(block)


def normalize_phone(value: str) -> str:
    """Accept E.164, or an Israeli mobile number in local notation."""
    phone = re.sub(r"[\s()\-]", "", value.strip())
    if phone.startswith("+"):
        phone = phone[1:]
    elif phone.startswith("00"):
        phone = phone[2:]
    elif re.fullmatch(r"05\d{8}", phone):
        phone = "972" + phone[1:]
    if not re.fullmatch(r"[1-9][0-9]{7,14}", phone) or int(phone) >= 1 << 48:
        raise ValueError("Enter a phone number including its country calling code")
    return phone


def validate_session_token(value: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F]{32}", value):
        raise ValueError("Expected a 32-character session token")
    return value.upper()


def login_start_key(timestamp: int) -> str:
    """Native getAnglesOfRotation: timestamp block encrypted with T1."""
    return _aes(_time_block(timestamp, randomize=True), _login_key()).hex().upper()


def login_sms_key(server_key: str) -> str:
    """Native getT2: two AES encryptions with the decoded login key."""
    key = _login_key()
    return _aes(_aes(bytes.fromhex(server_key), key), key).hex().upper()


def login_verify_key(first_server_key: str, second_server_key: str) -> str:
    """Native getT3: server challenge encrypted with T1, then first challenge."""
    return (
        _aes(
            _aes(bytes.fromhex(second_server_key), _login_key()),
            bytes.fromhex(first_server_key),
        )
        .hex()
        .upper()
    )


def generate_token(session_token: str, phone: str, *, timestamp: int | None = None) -> str:
    """Generate a time-bound *SMS app session* token (type 0, prefix 0x01)."""
    session = bytes.fromhex(validate_session_token(session_token))
    number = int(normalize_phone(phone))
    key = bytearray(_TOKEN_KEY)
    key[6:12] = number.to_bytes(6, "big")
    derived_key = _aes(session, bytes(key), decrypt=True)
    now = int(time.time()) if timestamp is None else timestamp
    signature = _aes(_time_block(now, randomize=True), derived_key)
    return (b"\x01" + number.to_bytes(6, "big") + signature).hex().upper()
