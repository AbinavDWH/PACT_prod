"""Reply numbers and sender hashes, matching services/gateway/lib.

The gateway encrypts a victim's number when the SMS arrives (reply_crypto.py). It is decrypted
here only to hand it to the volunteer's phone, and is never stored or logged.
"""
import base64
import hashlib
import hmac
import re

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_NONCE_BYTES = 12


def decode_key(text: str) -> bytes:
    """A 32-byte key, written as 64 hex characters or base64."""
    key = (bytes.fromhex(text) if re.fullmatch(r"[0-9a-fA-F]{64}", text)
           else base64.b64decode(text, validate=True))
    if len(key) != 32:
        raise ValueError("the reply key must be 32 bytes")
    return key


def decrypt_reply_phone(token: str, run_id: str, key: bytes) -> str:
    """AES-256-GCM, bound to run_id. Raises ValueError if the token is wrong or was moved."""
    raw = base64.b64decode(token, validate=True)
    try:
        return AESGCM(key).decrypt(
            raw[:_NONCE_BYTES], raw[_NONCE_BYTES:], run_id.encode("utf-8")).decode("utf-8")
    except InvalidTag:
        raise ValueError("reply token authentication failed") from None


def sender_hash(phone_e164: str, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), phone_e164.encode("utf-8"), hashlib.sha256).hexdigest()
