"""Lambda handler for POST /api/v1/gateways/register."""

from __future__ import annotations

import os
import re
import uuid
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from lib.cognito_auth import AuthError, authenticate_event, require_roles
from lib.http_utils import (
    error_response,
    get_dynamodb_table,
    get_request_id,
    json_response,
    parse_json_body,
    utc_now_iso,
)
from lib.privacy_projection import compute_sender_hash, get_hmac_secret, normalize_phone

ALLOWED_ROLES = frozenset({"volunteer_gw", "field"})
VALID_REGIONS = frozenset({"tamil_nadu", "bhopal"})
E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")


def _get_table() -> Any:
    return get_dynamodb_table(os.environ["GATEWAYS_TABLE"])


def _validate_bounded_str(
    body: dict[str, Any],
    field: str,
    *,
    required: bool,
    max_len: int,
) -> str | None:
    raw = body.get(field)
    if raw is None:
        if required:
            raise ValueError(f"Missing required field '{field}'")
        return None
    if not isinstance(raw, str):
        raise ValueError(f"Field '{field}' must be a string")
    cleaned = raw.strip()
    if not cleaned:
        if required:
            raise ValueError(f"Field '{field}' must not be empty")
        return None
    if len(cleaned) > max_len:
        raise ValueError(f"Field '{field}' exceeds maximum length {max_len}")
    return cleaned


def _validate_battery(raw: Any) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError("Field 'battery_pct' must be an integer between 0 and 100")
    if raw < 0 or raw > 100:
        raise ValueError("Field 'battery_pct' must be between 0 and 100")
    return raw


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Register the caller's device as a pending volunteer SMS gateway."""
    req_id = get_request_id(event)
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, ALLOWED_ROLES)
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    try:
        body = parse_json_body(event)
        raw_phone = body.get("phone_e164")
        if not isinstance(raw_phone, str):
            raise ValueError("Missing required field 'phone_e164'")
        phone_e164 = normalize_phone(raw_phone)
        if not E164_RE.fullmatch(phone_e164):
            raise ValueError("Field 'phone_e164' must be a valid E.164 phone number")

        region = _validate_bounded_str(body, "region", required=True, max_len=32)
        assert region is not None
        region_key = region.lower()
        if region_key not in VALID_REGIONS:
            raise ValueError(f"Field 'region' must be one of {sorted(VALID_REGIONS)}")

        device_label = _validate_bounded_str(body, "device_label", required=True, max_len=80)
        carrier = _validate_bounded_str(body, "carrier", required=False, max_len=40)
        battery_pct = _validate_battery(body.get("battery_pct"))
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    table = _get_table()
    existing_resp = table.query(
        IndexName="uid-index",
        KeyConditionExpression=Key("uid").eq(ctx.uid),
        Limit=5,
    )
    existing_items = existing_resp.get("Items") or []
    for item in existing_items:
        status = item.get("gateway_status")
        if status == "suspended":
            return error_response(
                403,
                "FORBIDDEN",
                "Suspended gateway cannot self-reactivate",
                request_id=req_id,
            )
        if status in ("pending", "active"):
            return error_response(
                409,
                "CONFLICT",
                "Gateway is already registered for this user",
                request_id=req_id,
            )

    hmac_secret = get_hmac_secret()
    phone_hash = compute_sender_hash(phone_e164, hmac_secret)
    gateway_id = f"GW_{uuid.uuid4().hex[:16].upper()}"
    now_iso = utc_now_iso()

    # Client-supplied status/online/stats fields are strictly ignored.
    record: dict[str, Any] = {
        "gateway_id": gateway_id,
        "uid": ctx.uid,
        "phone_e164": phone_e164,
        "phone_hash": phone_hash,
        "region": region_key,
        "device_label": device_label,
        "gateway_status": "pending",
        "connection_state": "offline",
        "online": False,
        "battery_pct": battery_pct,
        "inbound_count": 0,
        "outbound_count": 0,
        "failed_count": 0,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    if carrier is not None:
        record["carrier"] = carrier

    try:
        table.put_item(
            Item=record,
            ConditionExpression="attribute_not_exists(gateway_id)",
        )
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        if code == "ConditionalCheckFailedException":
            return error_response(
                409,
                "CONFLICT",
                "Gateway ID conflict; please retry",
                request_id=req_id,
            )
        raise

    response_body: dict[str, Any] = {
        "gateway_id": gateway_id,
        "uid": ctx.uid,
        "region": region_key,
        "phone_e164": phone_e164,
        "device_label": device_label,
        "gateway_status": "pending",
        "connection_state": "offline",
        "battery_pct": battery_pct,
        "inbound_count": 0,
        "outbound_count": 0,
        "failed_count": 0,
        "last_ping_at": None,
        "reason": None,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    if carrier is not None:
        response_body["carrier"] = carrier

    return json_response(201, response_body)
