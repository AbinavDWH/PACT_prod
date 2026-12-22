"""Lambda handler for GET /api/v1/gateways/active."""

from __future__ import annotations

import os
from typing import Any

from boto3.dynamodb.conditions import Key

from lib.cognito_auth import AuthError, authenticate_event, require_roles
from lib.http_utils import (
    compute_etag,
    empty_response,
    error_response,
    etag_matches,
    get_dynamodb_table,
    get_header,
    get_query_param,
    get_request_id,
    json_response,
    parse_iso_utc,
    utc_now,
    utc_now_iso,
)

ALLOWED_ROLES = frozenset({"field", "volunteer_gw", "dispatcher", "admin"})
DEFAULT_LIMIT = 5
MAX_LIMIT = 5
DEFAULT_STALE_SECONDS = 900
CACHE_CONTROL_HEADER = "private, max-age=60"


def _get_table() -> Any:
    return get_dynamodb_table(os.environ["GATEWAYS_TABLE"])


def _get_stale_seconds() -> int:
    raw = os.environ.get("GATEWAY_STALE_SECONDS")
    if raw is None or not raw.strip():
        return DEFAULT_STALE_SECONDS
    try:
        val = int(raw)
        return val if val > 0 else DEFAULT_STALE_SECONDS
    except ValueError:
        return DEFAULT_STALE_SECONDS


def _parse_limit(raw: str | None) -> int:
    if raw is None or not raw.strip():
        return DEFAULT_LIMIT
    try:
        val = int(raw)
    except ValueError as exc:
        raise ValueError("Query parameter 'limit' must be an integer") from exc
    if val < 1:
        return 1
    return min(val, MAX_LIMIT)


def _is_online(item: dict[str, Any]) -> bool:
    if item.get("online") is False or item.get("connection_state") == "offline":
        return False
    return item.get("online") is True or item.get("connection_state") == "online"


def _to_int(value: Any, default: int = 0) -> int:
    if value is None:
        return default
    return int(value)


def _query_all_active(table: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {
        "IndexName": "gateway-status-index",
        "KeyConditionExpression": Key("gateway_status").eq("active"),
        "ScanIndexForward": False,
    }
    while True:
        resp = table.query(**kwargs)
        items.extend(resp.get("Items") or [])
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        kwargs["ExclusiveStartKey"] = last_key
    return items


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Return top active healthy volunteer gateways with deterministic ETag caching."""
    req_id = get_request_id(event)
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, ALLOWED_ROLES)
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    try:
        limit = _parse_limit(get_query_param(event, "limit"))
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    region_param = get_query_param(event, "region")
    target_region = region_param.strip().lower() if region_param and region_param.strip() else None

    now = utc_now()
    now_epoch = now.timestamp()
    stale_seconds = _get_stale_seconds()

    table = _get_table()
    raw_items = _query_all_active(table)

    candidates: list[dict[str, Any]] = []
    for item in raw_items:
        if item.get("gateway_status") != "active":
            continue
        if not _is_online(item):
            continue
        last_ping_raw = item.get("last_ping_at") or item.get("last_seen")
        last_epoch = parse_iso_utc(last_ping_raw)
        if last_epoch is None or (now_epoch - last_epoch) > stale_seconds:
            continue

        outbound = max(0, _to_int(item.get("outbound_count"), 0))
        failed = max(0, _to_int(item.get("failed_count"), 0))
        success_rate = outbound / max(1, outbound + failed)
        battery_raw = item.get("battery_pct")
        battery_pct = _to_int(battery_raw) if battery_raw is not None else None
        region_val = str(item.get("region") or "")

        candidates.append(
            {
                "gateway_id": str(item["gateway_id"]),
                "region": region_val,
                "phone_e164": item.get("phone_e164"),
                "carrier": item.get("carrier"),
                "connection_state": "online",
                "battery_pct": battery_pct,
                "battery_sort": battery_pct if battery_pct is not None else 0,
                "success_rate": success_rate,
                "uptime_score": round(success_rate, 4),
                "last_ping_at": last_ping_raw,
                "last_epoch": last_epoch,
            }
        )

    candidates.sort(
        key=lambda row: (
            -(1 if target_region and row["region"].lower() == target_region else 0),
            -row["success_rate"],
            -row["battery_sort"],
            -row["last_epoch"],
            row["gateway_id"],
        )
    )

    projected: list[dict[str, Any]] = []
    for rank, row in enumerate(candidates[:limit], start=1):
        entry: dict[str, Any] = {
            "gateway_id": row["gateway_id"],
            "region": row["region"],
            "phone_e164": row["phone_e164"],
            "connection_state": row["connection_state"],
            "battery_pct": row["battery_pct"],
            "uptime_score": row["uptime_score"],
            "rank": rank,
            "last_ping_at": row["last_ping_at"],
        }
        if row["carrier"] is not None:
            entry["carrier"] = row["carrier"]
        projected.append(entry)

    etag = compute_etag(projected)
    headers = {
        "ETag": etag,
        "Cache-Control": CACHE_CONTROL_HEADER,
    }
    if etag_matches(get_header(event, "If-None-Match"), etag):
        return empty_response(304, headers=headers)

    return json_response(
        200,
        {
            "gateways": projected,
            "generated_at": utc_now_iso(now),
        },
        headers=headers,
    )
