"""WebSocket $connect handler for /ws/agents and /ws/gateway."""

from __future__ import annotations

import logging
import os
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from lib.cognito_auth import AuthError, authenticate_event, require_roles
from lib.http_utils import error_response, get_dynamodb_table, get_query_param, utc_now, utc_now_iso

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

AGENTS_ROLES = frozenset({"admin", "dispatcher"})
GATEWAY_ROLES = frozenset({"volunteer_gw"})
VALID_CHANNELS = frozenset({"agents", "gateway"})
DEFAULT_TTL_SECONDS = 900


def _get_ws_table() -> Any:
    return get_dynamodb_table(os.environ["WS_CONNECTIONS_TABLE"])


def _get_gateways_table() -> Any:
    return get_dynamodb_table(os.environ["GATEWAYS_TABLE"])


def _get_ttl_seconds() -> int:
    raw = os.environ.get("WS_CONNECTION_TTL_SECONDS")
    if raw is None or not raw.strip():
        return DEFAULT_TTL_SECONDS
    try:
        val = int(raw)
        return val if val > 0 else DEFAULT_TTL_SECONDS
    except ValueError:
        return DEFAULT_TTL_SECONDS


def _resolve_channel(event: dict[str, Any]) -> str | None:
    rc = event.get("requestContext") or {}
    api_id = rc.get("apiId")
    agents_api_id = os.environ.get("AGENTS_WS_API_ID", "")
    gateway_api_id = os.environ.get("GATEWAY_WS_API_ID", "")

    api_channel: str | None = None
    if api_id and agents_api_id and api_id == agents_api_id:
        api_channel = "agents"
    elif api_id and gateway_api_id and api_id == gateway_api_id:
        api_channel = "gateway"

    query_channel_raw = get_query_param(event, "channel")
    query_channel: str | None = None
    if query_channel_raw is not None:
        cleaned = query_channel_raw.strip().lower()
        if cleaned not in VALID_CHANNELS:
            return None
        query_channel = cleaned

    if api_channel and query_channel and api_channel != query_channel:
        return None
    return api_channel or query_channel


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Authenticate and register a WebSocket connection without logging tokens."""
    rc = event.get("requestContext") or {}
    connection_id = rc.get("connectionId")
    if not isinstance(connection_id, str) or not connection_id.strip():
        return error_response(400, "BAD_REQUEST", "Missing connectionId")
    connection_id = connection_id.strip()

    channel = _resolve_channel(event)
    if channel not in VALID_CHANNELS:
        logger.info("ws_connect rejected connection_id=%s status_code=400", connection_id)
        return error_response(400, "BAD_REQUEST", "Invalid or missing WebSocket channel")

    try:
        ctx = authenticate_event(event)
        if channel == "agents":
            require_roles(ctx, AGENTS_ROLES)
        else:
            require_roles(ctx, GATEWAY_ROLES)
    except AuthError as exc:
        logger.info(
            "ws_connect auth_failed connection_id=%s channel=%s status_code=%d",
            connection_id,
            channel,
            exc.status_code,
        )
        return exc.to_http_response()

    now = utc_now()
    now_iso = utc_now_iso(now)
    expires_at = int(now.timestamp()) + _get_ttl_seconds()

    gateway_id: str | None = None
    gateways_table = None
    if channel == "gateway":
        gateways_table = _get_gateways_table()
        gw_resp = gateways_table.query(
            IndexName="uid-index",
            KeyConditionExpression=Key("uid").eq(ctx.uid),
            Limit=1,
        )
        items = gw_resp.get("Items") or []
        if not items or items[0].get("gateway_status") != "active":
            logger.info(
                "ws_connect inactive_gateway connection_id=%s channel=gateway status_code=403",
                connection_id,
            )
            return error_response(403, "FORBIDDEN", "Active volunteer gateway required")
        gateway_id = str(items[0]["gateway_id"])

    roles_sorted = sorted(ctx.groups)
    ws_item: dict[str, Any] = {
        "connection_id": connection_id,
        "channel": channel,
        "user_sub": ctx.uid,
        "roles": roles_sorted,
        "role": roles_sorted[0] if roles_sorted else "unknown",
        "connected_at": now_iso,
        "last_ping_at": now_iso,
        "expires_at": expires_at,
    }
    if ctx.org_id:
        ws_item["org_id"] = ctx.org_id
    if gateway_id:
        ws_item["gateway_id"] = gateway_id

    ws_table = _get_ws_table()
    ws_table.put_item(Item=ws_item)

    if channel == "gateway" and gateways_table is not None and gateway_id is not None:
        try:
            gateways_table.update_item(
                Key={"gateway_id": gateway_id},
                UpdateExpression=(
                    "SET #on = :true_val, connection_state = :online, "
                    "connection_id = :conn_id, last_ping_at = :now, updated_at = :now"
                ),
                ConditionExpression="gateway_status = :active",
                ExpressionAttributeNames={"#on": "online"},
                ExpressionAttributeValues={
                    ":true_val": True,
                    ":online": "online",
                    ":conn_id": connection_id,
                    ":now": now_iso,
                    ":active": "active",
                },
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code == "ConditionalCheckFailedException":
                ws_table.delete_item(Key={"connection_id": connection_id})
                logger.info(
                    "ws_connect race_inactive connection_id=%s gateway_id=%s status_code=403",
                    connection_id,
                    gateway_id,
                )
                return error_response(403, "FORBIDDEN", "Active volunteer gateway required")
            raise

    logger.info(
        "ws_connect ok connection_id=%s channel=%s gateway_id=%s status_code=200",
        connection_id,
        channel,
        gateway_id or "-",
    )
    return {"statusCode": 200}
