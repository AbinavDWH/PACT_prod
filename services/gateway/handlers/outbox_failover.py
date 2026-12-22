"""On-demand outbox failover handler (100% scale-to-zero, no cron polling)."""

from __future__ import annotations

import json
import logging
import os
from datetime import timedelta
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from lib.http_utils import get_dynamodb_table, parse_iso_utc, utc_now, utc_now_iso
from lib.reply_crypto import decrypt_reply_phone

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

TERMINAL_STATUSES = frozenset({"sent", "delivered", "failed_permanent"})
DEFAULT_MAX_ATTEMPTS = 6
DEFAULT_STALE_SECONDS = 900
PUSH_TTL_SECONDS = 300


def _get_outbox_table() -> Any:
    return get_dynamodb_table(os.environ["OUTBOUND_SMS_TABLE"])


def _get_gateways_table() -> Any:
    return get_dynamodb_table(os.environ["GATEWAYS_TABLE"])


def _get_reply_routes_table() -> Any:
    return get_dynamodb_table(os.environ["SMS_REPLY_ROUTES_TABLE"])


def _get_offers_table() -> Any:
    return get_dynamodb_table(os.environ["OFFERS_TABLE"])


def _get_mgmt_client(endpoint_url: str) -> Any:
    import boto3

    return boto3.client("apigatewaymanagementapi", endpoint_url=endpoint_url)


def _get_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        val = int(raw)
        return val if val > 0 else default
    except ValueError:
        return default


def _query_all_active_gateways(table: Any) -> list[dict[str, Any]]:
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


def _rank_fallback_gateways(
    *,
    items: list[dict[str, Any]],
    excluded_ids: set[str],
    target_region: str | None,
    now_epoch: float,
    stale_seconds: int,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for item in items:
        gid = str(item.get("gateway_id") or "")
        if not gid or gid in excluded_ids:
            continue
        if item.get("gateway_status") != "active":
            continue
        if item.get("online") is not True:
            continue
        conn_id = item.get("connection_id")
        if not isinstance(conn_id, str) or not conn_id.strip():
            continue
        last_epoch = parse_iso_utc(item.get("last_ping_at") or item.get("last_seen"))
        if last_epoch is None or (now_epoch - last_epoch) > stale_seconds:
            continue

        outbound = max(0, int(item.get("outbound_count", 0) or 0))
        failed = max(0, int(item.get("failed_count", 0) or 0))
        success_rate = outbound / max(1, outbound + failed)
        battery = int(item["battery_pct"]) if item.get("battery_pct") is not None else 0
        region_val = str(item.get("region") or "").lower()
        candidates.append(
            {
                "gateway_id": gid,
                "connection_id": conn_id.strip(),
                "region_match": 1 if target_region and region_val == target_region else 0,
                "success_rate": success_rate,
                "battery": battery,
                "last_epoch": last_epoch,
            }
        )

    candidates.sort(
        key=lambda row: (
            -row["region_match"],
            -row["success_rate"],
            -row["battery"],
            -row["last_epoch"],
            row["gateway_id"],
        )
    )
    return candidates


def _resolve_recipient_phone(outbox_item: dict[str, Any]) -> str | None:
    """Resolve recipient phone in memory only; never persist plaintext in outbound_sms."""
    frame_type = outbox_item.get("frame_type")
    recipient_type = outbox_item.get("recipient_type")
    is_victim = frame_type == "C" or recipient_type == "victim"

    if is_victim:
        run_id = outbox_item.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            return None
        route_resp = _get_reply_routes_table().get_item(Key={"run_id": run_id})
        route_item = route_resp.get("Item")
        if not route_item or not route_item.get("encrypted_phone"):
            return None
        try:
            return decrypt_reply_phone(str(route_item["encrypted_phone"]), run_id)
        except ValueError:
            return None

    # Provider A| frame: look up from offers table without touching sms_reply_routes.
    offers_table = _get_offers_table()
    offer_id = outbox_item.get("offer_id")
    if isinstance(offer_id, str) and offer_id:
        offer_item = offers_table.get_item(Key={"offer_id": offer_id}).get("Item")
        if offer_item and offer_item.get("phone_e164"):
            return str(offer_item["phone_e164"])

    provider_id = outbox_item.get("provider_id")
    if isinstance(provider_id, str) and provider_id:
        resp = offers_table.query(
            IndexName="provider-id-index",
            KeyConditionExpression=Key("provider_id").eq(provider_id),
            Limit=1,
        )
        items = resp.get("Items") or []
        if items and items[0].get("phone_e164"):
            return str(items[0]["phone_e164"])

    return None


def _mark_gateway_offline_conditional(gateways_table: Any, gateway_id: str, conn_id: str, now_iso: str) -> None:
    try:
        gateways_table.update_item(
            Key={"gateway_id": gateway_id},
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
                ":conn_id": conn_id,
            },
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise


def _record_no_healthy_gateway(
    outbox_table: Any,
    outbox_id: str,
    current_attempts: int,
    max_attempts: int,
    now_iso: str,
) -> dict[str, Any]:
    """Increment attempts and either schedule another retry (resetting tried list) or fail permanently."""
    next_attempts = current_attempts + 1
    if next_attempts >= max_attempts:
        outbox_table.update_item(
            Key={"outbox_id": outbox_id},
            UpdateExpression="SET #st = :perm, attempts = :att, updated_at = :now",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={
                ":perm": "failed_permanent",
                ":att": next_attempts,
                ":now": now_iso,
            },
        )
        return {
            "action": "failed_permanent",
            "outbox_id": outbox_id,
            "attempts": next_attempts,
        }

    # Reset tried_gateway_ids so a volunteer who reconnects before the next scheduled retry is eligible.
    outbox_table.update_item(
        Key={"outbox_id": outbox_id},
        UpdateExpression=(
            "SET #st = :retry, attempts = :att, tried_gateway_ids = :empty, updated_at = :now"
        ),
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={
            ":retry": "pending_retry",
            ":att": next_attempts,
            ":empty": [],
            ":now": now_iso,
        },
    )
    return {
        "action": "no_healthy_gateway",
        "outbox_id": outbox_id,
        "attempts": next_attempts,
    }


def _process_single(outbox_id: str) -> dict[str, Any]:
    outbox_table = _get_outbox_table()
    resp = outbox_table.get_item(Key={"outbox_id": outbox_id})
    item = resp.get("Item")
    if not item or item.get("status") in TERMINAL_STATUSES:
        return {"action": "noop", "outbox_id": outbox_id}

    now = utc_now()
    now_iso = utc_now_iso(now)
    attempts = int(item.get("attempts", 0) or 0)
    max_attempts = _get_int_env("MAX_OUTBOX_ATTEMPTS", DEFAULT_MAX_ATTEMPTS)
    if attempts >= max_attempts:
        outbox_table.update_item(
            Key={"outbox_id": outbox_id},
            UpdateExpression="SET #st = :perm, updated_at = :now",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={":perm": "failed_permanent", ":now": now_iso},
        )
        return {"action": "failed_permanent", "outbox_id": outbox_id}

    tried: list[str] = [str(g) for g in (item.get("tried_gateway_ids") or []) if g]
    current_gw = item.get("gateway_id") or item.get("assigned_gateway_id")
    if current_gw and str(current_gw) not in tried:
        tried.append(str(current_gw))

    target_region_raw = item.get("region")
    target_region = str(target_region_raw).strip().lower() if target_region_raw else None
    stale_seconds = _get_int_env("GATEWAY_STALE_SECONDS", DEFAULT_STALE_SECONDS)

    gateways_table = _get_gateways_table()
    all_active = _query_all_active_gateways(gateways_table)
    candidates = _rank_fallback_gateways(
        items=all_active,
        excluded_ids=set(tried),
        target_region=target_region,
        now_epoch=now.timestamp(),
        stale_seconds=stale_seconds,
    )

    if not candidates:
        return _record_no_healthy_gateway(
            outbox_table, outbox_id, attempts, max_attempts, now_iso
        )

    recipient_phone = _resolve_recipient_phone(item)
    if not recipient_phone:
        outbox_table.update_item(
            Key={"outbox_id": outbox_id},
            UpdateExpression="SET #st = :perm, updated_at = :now",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={":perm": "failed_permanent", ":now": now_iso},
        )
        return {"action": "failed_permanent", "outbox_id": outbox_id}

    endpoint = os.environ.get("GATEWAY_WS_MANAGEMENT_ENDPOINT", "")
    mgmt = _get_mgmt_client(endpoint)
    push_payload = {
        "type": "outbound_sms",
        "outbox_id": outbox_id,
        "frame": item.get("frame", ""),
        "frame_type": item.get("frame_type", "C"),
        "recipient_phone": recipient_phone,
        "expires_at": utc_now_iso(now + timedelta(seconds=PUSH_TTL_SECONDS)),
    }
    encoded_push = json.dumps(push_payload).encode("utf-8")

    for candidate in candidates:
        gw_id = candidate["gateway_id"]
        conn_id = candidate["connection_id"]
        try:
            mgmt.post_to_connection(ConnectionId=conn_id, Data=encoded_push)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "GoneException":
                _mark_gateway_offline_conditional(gateways_table, gw_id, conn_id, now_iso)
                tried.append(gw_id)
                logger.info(
                    "outbox_failover gone outbox_id=%s gateway_id=%s",
                    outbox_id,
                    gw_id,
                )
                continue
            raise

        tried.append(gw_id)
        outbox_table.update_item(
            Key={"outbox_id": outbox_id},
            UpdateExpression=(
                "SET gateway_id = :gw, attempts = :att, tried_gateway_ids = :tried, "
                "#st = :disp, last_pushed_at = :now, updated_at = :now"
            ),
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={
                ":gw": gw_id,
                ":att": attempts + 1,
                ":tried": tried,
                ":disp": "dispatched",
                ":now": now_iso,
            },
        )
        logger.info(
            "outbox_failover reassigned outbox_id=%s gateway_id=%s attempts=%d",
            outbox_id,
            gw_id,
            attempts + 1,
        )
        return {"action": "reassigned", "outbox_id": outbox_id, "gateway_id": gw_id}

    return _record_no_healthy_gateway(
        outbox_table, outbox_id, attempts, max_attempts, now_iso
    )


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Handle direct {outbox_id} or SQS Records batch outbox failover."""
    records = event.get("Records")
    if isinstance(records, list):
        results = []
        for rec in records:
            body_raw = rec.get("body", "{}")
            body = json.loads(body_raw) if isinstance(body_raw, str) else body_raw
            oid = body.get("outbox_id")
            if isinstance(oid, str) and oid.strip():
                results.append(_process_single(oid.strip()))
        return {"results": results}

    outbox_id = event.get("outbox_id")
    if not isinstance(outbox_id, str) or not outbox_id.strip():
        return {"action": "noop", "reason": "missing_outbox_id"}
    return _process_single(outbox_id.strip())
