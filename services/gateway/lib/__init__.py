"""Reusable authentication and privacy projection libraries for PACT v2 gateway."""

from .cognito_auth import (
    VALID_ROLES,
    AuthContext,
    AuthError,
    authenticate_event,
    clear_jwks_cache,
    extract_token,
    normalize_groups,
    require_org_scope,
    require_roles,
)
from .privacy_projection import (
    RAW_PHONE_FIELDS,
    clear_hmac_cache,
    compute_sender_hash,
    get_hmac_secret,
    mask_coord,
    mask_coordinates,
    normalize_phone,
    project_record,
    strip_raw_pii,
)
from .reply_crypto import (
    clear_reply_key_cache,
    decrypt_reply_phone,
    encrypt_reply_phone,
    get_reply_enc_key,
)

__all__ = [
    "RAW_PHONE_FIELDS",
    "VALID_ROLES",
    "AuthContext",
    "AuthError",
    "authenticate_event",
    "clear_hmac_cache",
    "clear_jwks_cache",
    "clear_reply_key_cache",
    "compute_sender_hash",
    "decrypt_reply_phone",
    "encrypt_reply_phone",
    "extract_token",
    "get_hmac_secret",
    "get_reply_enc_key",
    "mask_coord",
    "mask_coordinates",
    "normalize_groups",
    "normalize_phone",
    "project_record",
    "require_org_scope",
    "require_roles",
    "strip_raw_pii",
]
