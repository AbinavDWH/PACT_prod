"""WebSocket ping keep-alive and $default fallback handler."""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from botocore.exceptions import ClientError

from lib.http_utils import (
    error_response,
    get_dynamodb_table,
    json_response,
    utc_now,
    utc_now_iso,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

DEFAULT_TTL_SECONDS = 900


def _get_ws_table() -> Any:
    return get_dynamodb_table(os.environ["WS_CONNECTIONS_TABLE"])


def _get_gateways_table() -> Any:
    return get_dynamodb_table(os.environ["GATEWAYS_TABLE"])


def _get_mgmt_client(endpoint_url: str) -> Any:
    import boto3

    return boto3.client("apigatewaymanagementapi", endpoint_url=endpoint_url)


def _get_ttl_seconds() -> int:
    raw = os.environ.get("WS_CONNECTION_TTL_SECONDS")
    if raw is None or not raw.strip():
        return DEFAULT_TTL_SECONDS
    try:
        val = int(raw)
        return val if val > 0 else DEFAULT_TTL_SECONDS
    except ValueError:
        return DEFAULT_TTL_SECONDS


def _parse_optional_body(event: dict[str, Any]) -> dict[str, Any]:
    raw = event.get("body")
    if raw is None or raw == "":
        return {}
    if not isinstance(raw, str):
        raise ValueError("WebSocket message body must be a JSON string")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("Invalid JSON message body") from exc
    if not isinstance(parsed, dict):
        raise ValueError("WebSocket message body must be a JSON object")
    return parsed


def _validate_ping_telemetry(body: dict[str, Any]) -> dict[str, Any]:
    updates: dict[str, Any] = {}

    if "battery_pct" in body and body["battery_pct"] is not None:
        val = body["battery_pct"]
        if isinstance(val, bool) or not isinstance(val, int) or val < 0 or val > 100:
            raise ValueError("Field 'battery_pct' must be an integer between 0 and 100")
        updates["battery_pct"] = val

    if "network_type" in body and body["network_type"] is not None:
        val = body["network_type"]
        if not isinstance(val, str) or not val.strip() or len(val.strip()) > 32:
            raise ValueError("Field 'network_type' must be a non-empty string up to 32 chars")
        updates["network_type"] = val.strip()

    if "signal_dbm" in body and body["signal_dbm"] is not None:
        val = body["signal_dbm"]
        if isinstance(val, bool) or not isinstance(val, int):
            raise ValueError("Field 'signal_dbm' must be an integer")
        updates["signal_dbm"] = val

    for counter in ("inbound_count", "outbound_count"):
        if counter in body and body[counter] is not None:
            val = body[counter]
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                raise ValueError(f"Field '{counter}' must be a non-negative integer")
            updates[counter] = val

    return updates


def _force_disconnect(connection_id: str) -> None:
    endpoint = os.environ.get("GATEWAY_WS_MANAGEMENT_ENDPOINT") or os.environ.get(
        "WS_MANAGEMENT_ENDPOINT", ""
    )
    if not endpoint:
        return
    client = _get_mgmt_client(endpoint)
    try:
        client.delete_connection(ConnectionId=connection_id)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        if code != "GoneException":
            raise


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Refresh 15-min TTL on ping and disconnect suspended volunteer gateways."""
    rc = event.get("requestContext") or {}
    route_key = rc.get("routeKey")
    connection_id = rc.get("connectionId")

    if route_key == "$default":
        return json_response(
            400,
            {
                "type": "error",
                "code": "BAD_REQUEST",
                "message": "Unsupported WebSocket action",
            },
        )

    if not isinstance(connection_id, str) or not connection_id.strip():
        return error_response(400, "BAD_REQUEST", "Missing connectionId")
    connection_id = connection_id.strip()

    ws_table = _get_ws_table()
    ws_resp = ws_table.get_item(Key={"connection_id": connection_id})
    ws_item = ws_resp.get("Item")
    if not ws_item:
        logger.info("ws_ping unknown_connection connection_id=%s status_code=401", connection_id)
        return error_response(401, "UNAUTHORIZED", "Connection is not registered")

    try:
        body = _parse_optional_body(event)
        telemetry = _validate_ping_telemetry(body)
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc))

    now = utc_now()
    now_iso = utc_now_iso(now)
    ttl_seconds = _get_ttl_seconds()
    expires_at = int(now.timestamp()) + ttl_seconds
    channel = ws_item.get("channel")
    gateway_id = ws_item.get("gateway_id")

    if channel == "gateway":
        gateways_table = _get_gateways_table()
        if not gateway_id:
            ws_table.delete_item(Key={"connection_id": connection_id})
            _force_disconnect(connection_id)
            return error_response(403, "FORBIDDEN", "Gateway registration missing")

        gw_resp = gateways_table.get_item(Key={"gateway_id": str(gateway_id)})
        gw_item = gw_resp.get("Item")
        if not gw_item or gw_item.get("gateway_status") != "active":
            ws_table.delete_item(Key={"connection_id": connection_id})
            _force_disconnect(connection_id)
            logger.info(
                "ws_ping kicked_inactive connection_id=%s channel=gateway gateway_id=%s status_code=403",
                connection_id,
                gateway_id,
            )
            return error_response(403, "FORBIDDEN", "Gateway is no longer active")

        update_parts = [
            "#on = :true_val",
            "connection_state = :online",
            "last_ping_at = :now",
            "updated_at = :now",
        ]
        expr_names = {"#on": "online"}
        expr_values: dict[str, Any] = {
            ":true_val": True,
            ":online": "online",
            ":now": now_iso,
        }
        for field, value in telemetry.items():
            placeholder = f":{field}"
            update_parts.append(f"{field} = {placeholder}")
            expr_values[placeholder] = value

        gateways_table.update_item(
            Key={"gateway_id": str(gateway_id)},
            UpdateExpression="SET " + ", ".join(update_parts),
            ExpressionAttributeNames=expr_names,
            ExpressionAttributeValues=expr_values,
        )

    ws_table.update_item(
        Key={"connection_id": connection_id},
        UpdateExpression="SET last_ping_at = :now, expires_at = :exp",
        ExpressionAttributeValues={":now": now_iso, ":exp": expires_at},
    )

    logger.info(
        "ws_ping ok connection_id=%s channel=%s gateway_id=%s status_code=200",
        connection_id,
        channel or "-",
        gateway_id or "-",
    )
    return json_response(
        200,
        {
            "type": "pong",
            "ts": now_iso,
            "ttl_seconds": ttl_seconds,
        },
    )
