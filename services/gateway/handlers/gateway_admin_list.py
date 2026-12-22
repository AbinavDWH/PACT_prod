"""Lambda handler for GET /api/v1/admin/gateways."""

from __future__ import annotations

import os
from typing import Any

from boto3.dynamodb.conditions import Attr, Key

from lib.cognito_auth import AuthError, authenticate_event, require_roles
from lib.http_utils import (
    decode_cursor,
    encode_cursor,
    error_response,
    get_dynamodb_table,
    get_query_param,
    get_request_id,
    json_response,
)

ALLOWED_ROLES = frozenset({"admin", "dispatcher"})
STATUS_ALIASES: dict[str, str] = {
    "pending": "pending",
    "active": "active",
    "approved": "active",
    "suspended": "suspended",
}
VALID_STATUS_FILTERS = frozenset({"pending", "active", "approved", "suspended", "offline"})
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def _get_gateways_table() -> Any:
    return get_dynamodb_table(os.environ["GATEWAYS_TABLE"])


def _parse_limit(raw: str | None) -> int:
    if raw is None or raw.strip() == "":
        return DEFAULT_LIMIT
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError("Query parameter 'limit' must be an integer") from exc
    if value < 1 or value > MAX_LIMIT:
        raise ValueError(f"Query parameter 'limit' must be between 1 and {MAX_LIMIT}")
    return value


def _to_int(value: Any) -> int:
    if value is None:
        return 0
    return int(value)


def _project_gateway(item: dict[str, Any]) -> dict[str, Any]:
    """Allowlist-project non-sensitive gateway fields (never expose phones/tokens/connection IDs)."""
    row: dict[str, Any] = {
        "gateway_id": item.get("gateway_id"),
        "uid": item.get("uid"),
        "region": item.get("region"),
        "device_label": item.get("device_label"),
        "gateway_status": item.get("gateway_status"),
        "connection_state": item.get("connection_state") or "offline",
        "battery_pct": item.get("battery_pct"),
        "inbound_count": _to_int(item.get("inbound_count")),
        "outbound_count": _to_int(item.get("outbound_count")),
        "failed_count": _to_int(item.get("failed_count")),
        "last_ping_at": item.get("last_ping_at"),
        "reason": item.get("reason"),
        "created_at": item.get("created_at"),
        "updated_at": item.get("updated_at"),
    }
    if item.get("carrier") is not None:
        row["carrier"] = item["carrier"]
    return row


def _scan_offline_page(
    table: Any,
    limit: int,
    start_key: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Scan offline gateways up to `limit`, returning an opaque cursor if more remain."""
    collected: list[dict[str, Any]] = []
    scan_kwargs: dict[str, Any] = {
        "FilterExpression": Attr("connection_state").eq("offline") | Attr("online").eq(False),
        "Limit": limit + 1,
    }
    if start_key is not None:
        scan_kwargs["ExclusiveStartKey"] = start_key

    while len(collected) <= limit:
        resp = table.scan(**scan_kwargs)
        for item in resp.get("Items") or []:
            if item.get("connection_state") == "offline" or item.get("online") is False:
                collected.append(item)
                if len(collected) > limit:
                    break
        last_key = resp.get("LastEvaluatedKey")
        if not last_key or len(collected) > limit:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key

    has_more = len(collected) > limit
    page = collected[:limit]
    next_cursor = (
        encode_cursor({"gateway_id": str(page[-1]["gateway_id"])})
        if has_more and page and page[-1].get("gateway_id")
        else None
    )
    return page, next_cursor


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """List volunteer SMS gateways for admin/dispatcher oversight without sensitive fields."""
    req_id = get_request_id(event)
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, ALLOWED_ROLES)
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    try:
        limit = _parse_limit(get_query_param(event, "limit"))
        raw_status = get_query_param(event, "status")
        status_filter = raw_status.strip().lower() if raw_status and raw_status.strip() else None
        if status_filter is not None and status_filter not in VALID_STATUS_FILTERS:
            raise ValueError(
                f"Query parameter 'status' must be one of {sorted(VALID_STATUS_FILTERS)}"
            )

        start_key = decode_cursor(get_query_param(event, "cursor"))
        if start_key is not None:
            gw_id = start_key.get("gateway_id")
            if not isinstance(gw_id, str) or not gw_id:
                raise ValueError("Invalid pagination cursor")
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    table = _get_gateways_table()

    if status_filter in STATUS_ALIASES:
        canonical_status = STATUS_ALIASES[status_filter]
        query_kwargs: dict[str, Any] = {
            "IndexName": "gateway-status-index",
            "KeyConditionExpression": Key("gateway_status").eq(canonical_status),
            "ScanIndexForward": False,
            "Limit": limit,
        }
        if start_key is not None:
            if start_key.get("gateway_status") != canonical_status:
                return error_response(
                    400,
                    "BAD_REQUEST",
                    "Cursor does not match requested status filter",
                    request_id=req_id,
                )
            query_kwargs["ExclusiveStartKey"] = start_key
        resp = table.query(**query_kwargs)
        items = resp.get("Items") or []
        next_cursor = encode_cursor(resp.get("LastEvaluatedKey"))
    elif status_filter == "offline":
        items, next_cursor = _scan_offline_page(table, limit, start_key)
    else:
        scan_kwargs: dict[str, Any] = {"Limit": limit}
        if start_key is not None:
            scan_kwargs["ExclusiveStartKey"] = start_key
        resp = table.scan(**scan_kwargs)
        items = resp.get("Items") or []
        next_cursor = encode_cursor(resp.get("LastEvaluatedKey"))

    projected = [_project_gateway(item) for item in items]
    return json_response(
        200,
        {
            "items": projected,
            "count": len(projected),
            "next_cursor": next_cursor,
        },
    )
