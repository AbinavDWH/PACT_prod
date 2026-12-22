"""Outbox delivery ACK handler for REST and WebSocket `outbox_ack`."""

from __future__ import annotations

import logging
import os
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from lib.cognito_auth import AuthError, authenticate_event, require_roles
from lib.http_utils import (
    error_response,
    get_dynamodb_table,
    get_path_param,
    get_request_id,
    json_response,
    parse_json_body,
    utc_now_iso,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

ALLOWED_ROLES = frozenset({"volunteer_gw"})
SUCCESS_STATUSES = frozenset({"sent", "delivered"})
VALID_STATUSES = frozenset({"sent", "delivered", "failed"})


def _get_gateways_table() -> Any:
    return get_dynamodb_table(os.environ["GATEWAYS_TABLE"])


def _get_ws_table() -> Any:
    return get_dynamodb_table(os.environ["WS_CONNECTIONS_TABLE"])


def _get_outbox_table() -> Any:
    return get_dynamodb_table(os.environ["OUTBOUND_SMS_TABLE"])


def _get_reply_routes_table() -> Any:
    return get_dynamodb_table(os.environ["SMS_REPLY_ROUTES_TABLE"])


def _resolve_active_gateway_rest(event: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    req_id = get_request_id(event)
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, ALLOWED_ROLES)
    except AuthError as exc:
        return None, exc.to_http_response(request_id=req_id)

    gw_resp = _get_gateways_table().query(
        IndexName="uid-index",
        KeyConditionExpression=Key("uid").eq(ctx.uid),
        Limit=1,
    )
    items = gw_resp.get("Items") or []
    if not items or items[0].get("gateway_status") != "active":
        return None, error_response(
            403, "FORBIDDEN", "Active volunteer gateway required", request_id=req_id
        )
    return str(items[0]["gateway_id"]), None


def _resolve_active_gateway_ws(event: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    rc = event.get("requestContext") or {}
    connection_id = rc.get("connectionId")
    if not isinstance(connection_id, str) or not connection_id.strip():
        return None, error_response(400, "BAD_REQUEST", "Missing connectionId")

    ws_resp = _get_ws_table().get_item(Key={"connection_id": connection_id.strip()})
    ws_item = ws_resp.get("Item")
    if not ws_item:
        return None, error_response(401, "UNAUTHORIZED", "Connection is not registered")
    if ws_item.get("channel") != "gateway" or not ws_item.get("gateway_id"):
        return None, error_response(403, "FORBIDDEN", "Volunteer gateway channel required")

    gateway_id = str(ws_item["gateway_id"])
    gw_resp = _get_gateways_table().get_item(Key={"gateway_id": gateway_id})
    gw_item = gw_resp.get("Item")
    if not gw_item or gw_item.get("gateway_status") != "active":
        return None, error_response(403, "FORBIDDEN", "Active volunteer gateway required")
    return gateway_id, None


def _validate_ack_payload(
    event: dict[str, Any],
    *,
    is_ws: bool,
) -> tuple[str, dict[str, Any]]:
    body = parse_json_body(event)
    raw_id = body.get("outbox_id") if is_ws else get_path_param(event, "id")
    if not isinstance(raw_id, str) or not raw_id.strip() or len(raw_id.strip()) > 64:
        raise ValueError("Missing or invalid 'outbox_id'")
    outbox_id = raw_id.strip()

    status = body.get("status")
    if not isinstance(status, str) or status not in VALID_STATUSES:
        raise ValueError("Field 'status' must be one of 'sent', 'delivered', or 'failed'")

    parsed: dict[str, Any] = {"status": status}
    for field, max_len in (
        ("error_code", 64),
        ("error_message", 256),
        ("sent_at", 40),
        ("delivered_at", 40),
    ):
        val = body.get(field)
        if val is not None:
            if not isinstance(val, str) or len(val.strip()) > max_len:
                raise ValueError(f"Field '{field}' must be a string up to {max_len} chars")
            if val.strip():
                parsed[field] = val.strip()
    return outbox_id, parsed


def _is_victim_ack(outbox_item: dict[str, Any]) -> bool:
    return outbox_item.get("frame_type") == "C" or outbox_item.get("recipient_type") == "victim"


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Process outbound SMS ACK, update counters, and purge victim reply routes on delivery."""
    req_id = get_request_id(event)
    rc = event.get("requestContext") or {}
    is_ws = isinstance(rc.get("connectionId"), str) and bool(rc.get("connectionId").strip())

    if is_ws:
        gateway_id, err_resp = _resolve_active_gateway_ws(event)
    else:
        gateway_id, err_resp = _resolve_active_gateway_rest(event)
    if err_resp is not None or gateway_id is None:
        return err_resp or error_response(403, "FORBIDDEN", "Access denied", request_id=req_id)

    try:
        outbox_id, payload = _validate_ack_payload(event, is_ws=is_ws)
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    outbox_table = _get_outbox_table()
    item_resp = outbox_table.get_item(Key={"outbox_id": outbox_id})
    outbox_item = item_resp.get("Item")
    if not outbox_item:
        return error_response(404, "NOT_FOUND", "Outbox item not found", request_id=req_id)

    assigned_gw = outbox_item.get("gateway_id") or outbox_item.get("assigned_gateway_id")
    if str(assigned_gw or "") != gateway_id:
        return error_response(403, "FORBIDDEN", "Outbox item is not assigned to this gateway", request_id=req_id)

    now_iso = utc_now_iso()
    new_status = payload["status"]

    # Idempotent fast-path: already delivered/sent -> do not double-count.
    if outbox_item.get("status") in SUCCESS_STATUSES:
        return json_response(
            200,
            {
                "outbox_id": outbox_id,
                "status": outbox_item["status"],
                "acknowledged_at": outbox_item.get("acked_at", now_iso),
            },
        )

    update_parts = ["#st = :new_status", "acked_at = :now", "updated_at = :now"]
    expr_names = {"#st": "status"}
    expr_values: dict[str, Any] = {
        ":new_status": new_status,
        ":now": now_iso,
        ":sent": "sent",
        ":delivered": "delivered",
    }
    for field in ("error_code", "error_message", "sent_at", "delivered_at"):
        if field in payload:
            update_parts.append(f"{field} = :{field}")
            expr_values[f":{field}"] = payload[field]

    try:
        outbox_table.update_item(
            Key={"outbox_id": outbox_id},
            UpdateExpression="SET " + ", ".join(update_parts),
            ConditionExpression="attribute_exists(outbox_id) AND (#st <> :sent AND #st <> :delivered)",
            ExpressionAttributeNames=expr_names,
            ExpressionAttributeValues=expr_values,
        )
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        if code == "ConditionalCheckFailedException":
            return json_response(
                200,
                {
                    "outbox_id": outbox_id,
                    "status": outbox_item.get("status", new_status),
                    "acknowledged_at": outbox_item.get("acked_at", now_iso),
                },
            )
        raise

    # Failed status triggers OutboxWatchdogFn via the OutboundSmsTable DynamoDB Stream
    # so failover is initiated from a single source of truth without double invocation.
    counter_attr = "outbound_count" if new_status in SUCCESS_STATUSES else "failed_count"
    _get_gateways_table().update_item(
        Key={"gateway_id": gateway_id},
        UpdateExpression=f"ADD {counter_attr} :one SET updated_at = :now",
        ExpressionAttributeValues={":one": 1, ":now": now_iso},
    )

    # Privacy-by-design: immediately purge victim reply routing on confirmed C| delivery.
    run_id = outbox_item.get("run_id")
    if new_status in SUCCESS_STATUSES and _is_victim_ack(outbox_item) and run_id:
        _get_reply_routes_table().delete_item(Key={"run_id": str(run_id)})

    logger.info(
        "outbox_ack ok gateway_id=%s outbox_id=%s status=%s status_code=200",
        gateway_id,
        outbox_id,
        new_status,
    )
    return json_response(
        200,
        {
            "outbox_id": outbox_id,
            "status": new_status,
            "acknowledged_at": now_iso,
        },
    )
