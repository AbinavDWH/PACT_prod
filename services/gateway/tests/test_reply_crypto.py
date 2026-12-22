"""Offline unit tests for AES-256-GCM SMS reply phone encryption."""

from __future__ import annotations

import base64
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from lib.reply_crypto import (  # noqa: E402
    clear_reply_key_cache,
    decrypt_reply_phone,
    encrypt_reply_phone,
    get_reply_enc_key,
)


@pytest.fixture(autouse=True)
def _reset_key_cache() -> None:
    clear_reply_key_cache()
    yield
    clear_reply_key_cache()


def test_roundtrip_base64_and_hex_ssm_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    key_bytes = os.urandom(32)
    b64_key = base64.b64encode(key_bytes).decode("ascii")
    hex_key = key_bytes.hex()

    ssm_b64 = MagicMock()
    ssm_b64.get_parameter.return_value = {"Parameter": {"Value": b64_key}}
    monkeypatch.setenv("REPLY_ENC_KEY_PARAM_PATH", "/pact-v2/staging/REPLY_ENC_KEY")

    loaded_1 = get_reply_enc_key(ssm_client=ssm_b64)
    loaded_2 = get_reply_enc_key(ssm_client=ssm_b64)
    assert loaded_1 == key_bytes
    assert loaded_2 == key_bytes
    ssm_b64.get_parameter.assert_called_once_with(
        Name="/pact-v2/staging/REPLY_ENC_KEY",
        WithDecryption=True,
    )

    clear_reply_key_cache()
    ssm_hex = MagicMock()
    ssm_hex.get_parameter.return_value = {"Parameter": {"Value": hex_key}}
    loaded_hex = get_reply_enc_key(ssm_client=ssm_hex)
    assert loaded_hex == key_bytes

    run_id = "run_01JFQ8Z6M3K9T2V7X4B5N6P8RD"
    token = encrypt_reply_phone("+91 (98400)-12345", run_id, key=loaded_hex)
    assert decrypt_reply_phone(token, run_id, key=loaded_1) == "+919840012345"


def test_nonce_uniqueness() -> None:
    key = os.urandom(32)
    run_id = "run_01JFQ8Z6M3K9T2V7X4B5N6P8RD"
    t1 = encrypt_reply_phone("+919840012345", run_id, key=key)
    t2 = encrypt_reply_phone("+919840012345", run_id, key=key)
    assert t1 != t2
    assert decrypt_reply_phone(t1, run_id, key=key) == "+919840012345"
    assert decrypt_reply_phone(t2, run_id, key=key) == "+919840012345"


def test_aad_mismatch_tampered_and_truncated_payload_fail() -> None:
    key = os.urandom(32)
    run_a = "run_01JFQ8Z6M3K9T2V7X4B5N6P8RA"
    run_b = "run_01JFQ8Z6M3K9T2V7X4B5N6P8RB"
    token = encrypt_reply_phone("+919840012345", run_a, key=key)

    # Wrong run_id AAD
    with pytest.raises(ValueError, match="authentication failed"):
        decrypt_reply_phone(token, run_b, key=key)

    # Tampered ciphertext byte
    raw = bytearray(base64.b64decode(token))
    raw[-1] ^= 0xFF
    tampered = base64.b64encode(bytes(raw)).decode("ascii")
    with pytest.raises(ValueError, match="authentication failed"):
        decrypt_reply_phone(tampered, run_a, key=key)

    # Truncated payload (< 29 bytes)
    short = base64.b64encode(b"0" * 28).decode("ascii")
    with pytest.raises(ValueError, match="too short"):
        decrypt_reply_phone(short, run_a, key=key)

    # Invalid base64 & empty inputs
    for bad in ("", "!!!not-base64!!!"):
        with pytest.raises(ValueError):
            decrypt_reply_phone(bad, run_a, key=key)
    with pytest.raises(ValueError):
        encrypt_reply_phone("", run_a, key=key)
    with pytest.raises(ValueError):
        encrypt_reply_phone("+919840012345", "", key=key)


def test_invalid_ssm_key_length_raises_value_error() -> None:
    short_b64 = base64.b64encode(b"x" * 16).decode("ascii")
    ssm = MagicMock()
    ssm.get_parameter.return_value = {"Parameter": {"Value": short_b64}}
    with pytest.raises(ValueError, match="32 bytes"):
        get_reply_enc_key(ssm_client=ssm)

    clear_reply_key_cache()
    ssm.get_parameter.return_value = {"Parameter": {"Value": "ab" * 16}}
    with pytest.raises(ValueError, match="valid base64 or 64-char hex|32 bytes"):
        get_reply_enc_key(ssm_client=ssm)
