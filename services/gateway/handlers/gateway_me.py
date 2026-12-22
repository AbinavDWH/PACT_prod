"""Lambda handler for GET /api/v1/gateways/me."""

from __future__ import annotations

import os
from typing import Any

from boto3.dynamodb.conditions import Key

from lib.cognito_auth import AuthError, authenticate_event, require_roles
from lib.http_utils import get_dynamodb_table, get_request_id, json_response

ALLOWED_ROLES = frozenset({"volunteer_gw", "field", "admin"})


def _get_table() -> Any:
    return get_dynamodb_table(os.environ["GATEWAYS_TABLE"])


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Return the caller's volunteer gateway registration and telemetry."""
    req_id = get_request_id(event)
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, ALLOWED_ROLES)
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    table = _get_table()
    resp = table.query(
        IndexName="uid-index",
        KeyConditionExpression=Key("uid").eq(ctx.uid),
        Limit=1,
    )
    items = resp.get("Items") or []
    if not items:
        return json_response(200, {"registered": False, "status": "unregistered"})

    item = items[0]
    status = item.get("gateway_status", "pending")
    connection_state = item.get("connection_state") or ("online" if item.get("online") else "offline")
    online = bool(item.get("online")) if "online" in item else connection_state == "online"
    inbound_count = item.get("inbound_count", 0)
    outbound_count = item.get("outbound_count", 0)
    failed_count = item.get("failed_count", 0)
    last_ping_at = item.get("last_ping_at") or item.get("last_seen")

    payload: dict[str, Any] = {
        "registered": True,
        "gateway_id": item["gateway_id"],
        "uid": item.get("uid", ctx.uid),
        "region": item.get("region"),
        "phone_e164": item.get("phone_e164"),
        "device_label": item.get("device_label"),
        "gateway_status": status,
        "status": status,
        "connection_state": connection_state,
        "online": online,
        "battery_pct": item.get("battery_pct"),
        "inbound_count": inbound_count,
        "outbound_count": outbound_count,
        "failed_count": failed_count,
        "last_ping_at": last_ping_at,
        "last_seen": last_ping_at,
        "stats": {
            "inbound_count": inbound_count,
            "outbound_count": outbound_count,
            "failed_count": failed_count,
        },
        "reason": item.get("reason"),
        "created_at": item.get("created_at"),
        "updated_at": item.get("updated_at"),
    }
    if item.get("carrier") is not None:
        payload["carrier"] = item["carrier"]

    return json_response(200, payload)
