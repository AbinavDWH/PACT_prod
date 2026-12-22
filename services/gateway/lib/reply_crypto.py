"""AES-256-GCM helper for encrypted temporary SMS reply routing (sms_reply_routes).

Canonical envelope specification (shared between ABI-08 encrypt and ADH-08 decrypt):
- Cipher: AES-256-GCM (`cryptography.hazmat.primitives.ciphers.aead.AESGCM`)
- Key: 32 bytes loaded from SSM SecureString at `REPLY_ENC_KEY_PARAM_PATH`
  (default `/pact-v2/staging/REPLY_ENC_KEY`), encoded as either standard base64
  (decoding to 32 bytes) or 64-character hex (decoding to 32 bytes).
- Nonce: 12 cryptographically random bytes (`os.urandom(12)`).
- AAD (Associated Authenticated Data): `run_id.encode("utf-8")` so ciphertext is
  cryptographically bound to its `run_id` row and cannot be swapped across runs.
- Plaintext: normalized E.164 phone number encoded as UTF-8 bytes.
- Serialized token: `base64.b64encode(nonce_12B + ciphertext_and_tag).decode("ascii")`
  where `ciphertext_and_tag` is the raw output of `AESGCM.encrypt`
  (`ciphertext || tag_16B`). Minimum decoded byte length is `12 + 16 + 1 = 29`.
"""

from __future__ import annotations

import base64
import binascii
import os
import re
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .privacy_projection import normalize_phone

DEFAULT_REPLY_ENC_KEY_PARAM_PATH: str = "/pact-v2/staging/REPLY_ENC_KEY"
KEY_BYTES: int = 32
NONCE_BYTES: int = 12
TAG_BYTES: int = 16
MIN_PAYLOAD_BYTES: int = NONCE_BYTES + TAG_BYTES + 1

_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_reply_key_cache: dict[str, bytes] = {}


def clear_reply_key_cache() -> None:
    """Clear the module-level reply encryption key cache (intended for unit tests)."""
    _reply_key_cache.clear()


def _decode_key_material(raw_value: str) -> bytes:
    """Decode a 32-byte key from either 64-char hex or standard base64."""
    if not isinstance(raw_value, str):
        raise ValueError("Reply encryption key must be a string")
    text = raw_value.strip()
    if not text:
        raise ValueError("Reply encryption key must not be empty")

    if _HEX64_RE.fullmatch(text):
        key = bytes.fromhex(text)
    else:
        try:
            key = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Reply encryption key must be valid base64 or 64-char hex") from exc

    if len(key) != KEY_BYTES:
        raise ValueError(f"Reply encryption key must decode to exactly {KEY_BYTES} bytes")
    return key


def _validate_key_bytes(key: bytes) -> bytes:
    if not isinstance(key, (bytes, bytearray)) or len(key) != KEY_BYTES:
        raise ValueError(f"Reply encryption key must be exactly {KEY_BYTES} bytes")
    return bytes(key)


def get_reply_enc_key(param_path: str | None = None, *, ssm_client: Any = None) -> bytes:
    """Fetch the 32-byte AES-256-GCM key from SSM SecureString with module caching."""
    resolved_param = (
        param_path
        or os.environ.get("REPLY_ENC_KEY_PARAM_PATH")
        or DEFAULT_REPLY_ENC_KEY_PARAM_PATH
    )
    if resolved_param in _reply_key_cache:
        return _reply_key_cache[resolved_param]

    client = ssm_client
    if client is None:
        import boto3

        client = boto3.client("ssm")

    response = client.get_parameter(Name=resolved_param, WithDecryption=True)
    raw_value = response["Parameter"]["Value"]
    key = _decode_key_material(raw_value)
    _reply_key_cache[resolved_param] = key
    return key


def encrypt_reply_phone(phone_e164: str, run_id: str, key: bytes | None = None) -> str:
    """Encrypt a normalized E.164 reply phone number bound to `run_id` via AAD."""
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id must be a non-empty string")
    if not isinstance(phone_e164, str) or not phone_e164.strip():
        raise ValueError("phone_e164 must be a non-empty string")

    normalized = normalize_phone(phone_e164)
    resolved_key = _validate_key_bytes(key) if key is not None else get_reply_enc_key()
    nonce = os.urandom(NONCE_BYTES)
    aad = run_id.encode("utf-8")
    ct_and_tag = AESGCM(resolved_key).encrypt(nonce, normalized.encode("utf-8"), aad)
    return base64.b64encode(nonce + ct_and_tag).decode("ascii")


def decrypt_reply_phone(token: str, run_id: str, key: bytes | None = None) -> str:
    """Decrypt and authenticate a base64 AES-256-GCM reply phone envelope."""
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id must be a non-empty string")
    if not isinstance(token, str) or not token.strip():
        raise ValueError("token must be a non-empty string")

    try:
        raw = base64.b64decode(token.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid base64 reply token") from exc

    if len(raw) < MIN_PAYLOAD_BYTES:
        raise ValueError(
            f"Reply token payload too short: expected at least {MIN_PAYLOAD_BYTES} bytes"
        )

    resolved_key = _validate_key_bytes(key) if key is not None else get_reply_enc_key()
    nonce = raw[:NONCE_BYTES]
    ct_and_tag = raw[NONCE_BYTES:]
    aad = run_id.encode("utf-8")

    try:
        plaintext = AESGCM(resolved_key).decrypt(nonce, ct_and_tag, aad)
    except InvalidTag as exc:
        raise ValueError("Reply token authentication failed") from exc

    try:
        return plaintext.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Decrypted reply phone is not valid UTF-8") from exc
