"""Privacy projection, phone hashing, and geo-masking utilities for PACT v2 gateway."""

from __future__ import annotations

import copy
import hashlib
import hmac
import os
import re
from decimal import Decimal
from typing import Any

DEFAULT_HMAC_SECRET_PARAM_PATH: str = "/pact-v2/staging/HMAC_SECRET"

RAW_PHONE_FIELDS: frozenset[str] = frozenset(
    {
        "phone",
        "phone_number",
        "sender_phone",
        "victim_phone",
        "from_number",
        "msisdn",
        "raw_phone",
    }
)

_PHONE_STRIP_RE = re.compile(r"[\s\-\.\(\)]+")
_PHONE_VALID_RE = re.compile(r"^\+?\d{7,15}$")

_hmac_secret_cache: dict[str, str] = {}


def clear_hmac_cache() -> None:
    """Clear the module-level HMAC secret cache (intended for unit tests)."""
    _hmac_secret_cache.clear()


def normalize_phone(raw_phone: str) -> str:
    """Normalize a phone string while preserving leading `+` and digits."""
    if not isinstance(raw_phone, str):
        raise ValueError("Phone number must be a string")
    cleaned = _PHONE_STRIP_RE.sub("", raw_phone.strip())
    if not _PHONE_VALID_RE.fullmatch(cleaned):
        raise ValueError("Invalid phone number format")
    return cleaned


def compute_sender_hash(raw_phone: str, hmac_secret: str) -> str:
    """Compute deterministic lowercase hex HMAC-SHA256 of a normalized phone number."""
    if not isinstance(hmac_secret, str) or not hmac_secret:
        raise ValueError("HMAC secret must be a non-empty string")
    normalized = normalize_phone(raw_phone)
    return hmac.new(
        hmac_secret.encode("utf-8"),
        normalized.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def get_hmac_secret(param_name: str | None = None, *, ssm_client: Any = None) -> str:
    """Fetch HMAC secret from SSM SecureString with in-memory module caching."""
    resolved_param = (
        param_name
        or os.environ.get("HMAC_SECRET_PARAM_PATH")
        or DEFAULT_HMAC_SECRET_PARAM_PATH
    )
    if resolved_param in _hmac_secret_cache:
        return _hmac_secret_cache[resolved_param]

    client = ssm_client
    if client is None:
        import boto3  # Local import keeps cold-start/unit-test footprint lean

        client = boto3.client("ssm")

    response = client.get_parameter(Name=resolved_param, WithDecryption=True)
    secret = response["Parameter"]["Value"]
    if not isinstance(secret, str) or not secret:
        raise RuntimeError("SSM parameter returned an empty HMAC secret")
    _hmac_secret_cache[resolved_param] = secret
    return secret


def _strip_pii_in_place(obj: Any) -> Any:
    if isinstance(obj, dict):
        for key in list(obj.keys()):
            if key in RAW_PHONE_FIELDS:
                del obj[key]
            else:
                obj[key] = _strip_pii_in_place(obj[key])
        return obj
    if isinstance(obj, list):
        return [_strip_pii_in_place(item) for item in obj]
    return obj


def strip_raw_pii(record: dict[str, Any]) -> dict[str, Any]:
    """Deep-copy a record and recursively remove all raw phone number fields."""
    return _strip_pii_in_place(copy.deepcopy(record))


def _to_number(value: Any) -> float:
    if isinstance(value, Decimal):
        return float(value)
    return float(value)


def mask_coord(value: float | Decimal) -> float:
    """Round a coordinate to 2 decimal places (~1.1 km grid)."""
    return round(_to_number(value), 2)


def mask_coordinates(lat: float | Decimal, lon: float | Decimal) -> tuple[float, float]:
    """Return a 2-decimal masked `(lat, lon)` tuple."""
    return mask_coord(lat), mask_coord(lon)


def _apply_geo_projection(container: dict[str, Any], *, revealed: bool) -> None:
    has_exact_lat = "exact_lat" in container and container["exact_lat"] is not None
    has_exact_lon = "exact_lon" in container and container["exact_lon"] is not None

    if revealed:
        if has_exact_lat:
            container["lat"] = _to_number(container["exact_lat"])
        elif "lat" in container and isinstance(container["lat"], Decimal):
            container["lat"] = float(container["lat"])
        if has_exact_lon:
            container["lon"] = _to_number(container["exact_lon"])
        elif "lon" in container and isinstance(container["lon"], Decimal):
            container["lon"] = float(container["lon"])
    else:
        container.pop("exact_lat", None)
        container.pop("exact_lon", None)
        if "lat" in container and container["lat"] is not None:
            container["lat"] = mask_coord(container["lat"])
        if "lon" in container and container["lon"] is not None:
            container["lon"] = mask_coord(container["lon"])


def project_record(record: dict[str, Any], *, revealed: bool = False) -> dict[str, Any]:
    """Project a DynamoDB record safely for API responses.

    Always removes raw phone fields while preserving `sender_hash`.
    Masks coordinates to 2 decimals and sets `geo_masked: True` unless `revealed=True`.
    """
    projected = strip_raw_pii(record)
    _apply_geo_projection(projected, revealed=revealed)

    for nested_key in ("geo", "location"):
        nested = projected.get(nested_key)
        if isinstance(nested, dict):
            _apply_geo_projection(nested, revealed=revealed)

    projected["geo_masked"] = not revealed
    return projected
