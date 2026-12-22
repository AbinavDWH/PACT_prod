"""WebSocket $disconnect handler for /ws/agents and /ws/gateway."""

from __future__ import annotations

import logging
import os
from typing import Any

from botocore.exceptions import ClientError

from lib.http_utils import get_dynamodb_table, utc_now_iso

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def _get_ws_table() -> Any:
    return get_dynamodb_table(os.environ["WS_CONNECTIONS_TABLE"])


def _get_gateways_table() -> Any:
    return get_dynamodb_table(os.environ["GATEWAYS_TABLE"])


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Remove WS connection and conditionally mark volunteer gateway offline."""
    rc = event.get("requestContext") or {}
    connection_id = rc.get("connectionId")
    if not isinstance(connection_id, str) or not connection_id.strip():
        return {"statusCode": 200}
    connection_id = connection_id.strip()

    ws_table = _get_ws_table()
    resp = ws_table.get_item(Key={"connection_id": connection_id})
    existing = resp.get("Item")
    ws_table.delete_item(Key={"connection_id": connection_id})

    if not existing:
        logger.info("ws_disconnect missing connection_id=%s status_code=200", connection_id)
        return {"statusCode": 200}

    channel = existing.get("channel", "-")
    gateway_id = existing.get("gateway_id")
    if gateway_id:
        now_iso = utc_now_iso()
        gateways_table = _get_gateways_table()
        try:
            gateways_table.update_item(
                Key={"gateway_id": str(gateway_id)},
                UpdateExpression=(
                    "SET #on = :false_val, connection_state = :offline, "
                    "updated_at = :now REMOVE connection_id"
                ),
                ConditionExpression="connection_id = :conn_id",
                ExpressionAttributeNames={"#on": "online"},
                ExpressionAttributeValues={
                    ":false_val": False,
                    ":offline": "offline",
                    ":now": now_iso,
                    ":conn_id": connection_id,
                },
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code != "ConditionalCheckFailedException":
                raise
            logger.info(
                "ws_disconnect stale_skipped connection_id=%s gateway_id=%s status_code=200",
                connection_id,
                gateway_id,
            )
            return {"statusCode": 200}

    logger.info(
        "ws_disconnect ok connection_id=%s channel=%s gateway_id=%s status_code=200",
        connection_id,
        channel,
        gateway_id or "-",
    )
    return {"statusCode": 200}
