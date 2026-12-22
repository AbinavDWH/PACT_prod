"""Lambda handler for POST /api/v1/sms/inbound."""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from datetime import timedelta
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
    utc_now,
    utc_now_iso,
)
from lib.intake_client import IntakeInvocationError, invoke_intake, map_intake_error
from lib.privacy_projection import compute_sender_hash, get_hmac_secret, normalize_phone
from lib.reply_crypto import encrypt_reply_phone

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

ALLOWED_ROLES = frozenset({"volunteer_gw"})
ALLOWED_FRAME_RE = re.compile(r"^[QSN]\|.+\|[0-9A-F]{4}$")
REPLY_ROUTE_TTL_SECONDS = 24 * 3600
ACK_PUSH_TTL_SECONDS = 300


def _get_gateways_table() -> Any:
    return get_dynamodb_table(os.environ["GATEWAYS_TABLE"])


def _get_reply_routes_table() -> Any:
    return get_dynamodb_table(os.environ["SMS_REPLY_ROUTES_TABLE"])


def _get_mgmt_client(endpoint_url: str) -> Any:
    import boto3

    return boto3.client("apigatewaymanagementapi", endpoint_url=endpoint_url)


def _push_ack_frame(
    *,
    gateway: dict[str, Any],
    recipient_phone: str,
    ack_frame: str,
) -> None:
    conn_id = gateway.get("connection_id")
    is_online = gateway.get("online") is True or gateway.get("connection_state") == "online"
    endpoint = os.environ.get("GATEWAY_WS_MANAGEMENT_ENDPOINT", "")
    if not conn_id or not is_online or not endpoint:
        return

    now = utc_now()
    push_payload = {
        "type": "outbound_sms",
        "outbox_id": f"ACK_{uuid.uuid4().hex[:16].upper()}",
        "frame": ack_frame,
        "frame_type": "C",
        "recipient_phone": recipient_phone,
        "expires_at": utc_now_iso(now + timedelta(seconds=ACK_PUSH_TTL_SECONDS)),
    }
    client = _get_mgmt_client(endpoint)
    try:
        client.post_to_connection(
            ConnectionId=str(conn_id),
            Data=json.dumps(push_payload).encode("utf-8"),
        )
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        if code != "GoneException":
            raise
        logger.info("sms_inbound ack_push_gone gateway_id=%s", gateway.get("gateway_id", "-"))


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Relay inbound SMS frame from an active volunteer gateway with zero raw PII to intake_fn."""
    req_id = get_request_id(event)
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, ALLOWED_ROLES)
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    gateways_table = _get_gateways_table()
    gw_resp = gateways_table.query(
        IndexName="uid-index",
        KeyConditionExpression=Key("uid").eq(ctx.uid),
        Limit=1,
    )
    gw_items = gw_resp.get("Items") or []
    if not gw_items or gw_items[0].get("gateway_status") != "active":
        return error_response(
            403, "FORBIDDEN", "Active volunteer gateway required", request_id=req_id
        )
    gateway = gw_items[0]
    gateway_id = str(gateway["gateway_id"])

    try:
        body = parse_json_body(event)
        raw_phone = body.get("sender_phone")
        if not isinstance(raw_phone, str):
            raise ValueError("Missing required field 'sender_phone'")
        phone_e164 = normalize_phone(raw_phone)

        raw_frame = body.get("frame")
        if not isinstance(raw_frame, str):
            raise ValueError("Missing required field 'frame'")
        frame = raw_frame.strip()
        if not frame:
            raise ValueError("Field 'frame' must not be empty")
        if frame.startswith("G|"):
            return error_response(
                400,
                "BAD_REQUEST",
                "Unauthenticated G frames are unsupported; use POST /api/v1/offers",
                request_id=req_id,
            )
        if not ALLOWED_FRAME_RE.fullmatch(frame):
            raise ValueError("Field 'frame' must be a valid Q, S, or N frame with 4-hex CRC-16")
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    hmac_secret = get_hmac_secret()
    sender_hash = compute_sender_hash(phone_e164, hmac_secret)

    # Zero-PII handoff: NEVER send raw sender_phone to intake_fn.
    intake_payload = {
        "transport": "sms",
        "frame": frame,
        "sender_hash": sender_hash,
        "gateway_id": gateway_id,
    }
    try:
        intake_resp = invoke_intake(intake_payload)
    except IntakeInvocationError as exc:
        logger.info(
            "sms_inbound intake_unavailable gateway_id=%s sender_prefix=%s status_code=%d",
            gateway_id,
            sender_hash[:12],
            exc.status_code,
        )
        return error_response(exc.status_code, exc.error_code, exc.message, request_id=req_id)

    now = utc_now()
    now_iso = utc_now_iso(now)
    gateways_table.update_item(
        Key={"gateway_id": gateway_id},
        UpdateExpression="ADD inbound_count :one SET updated_at = :now",
        ExpressionAttributeValues={":one": 1, ":now": now_iso},
    )

    status_code = int(intake_resp.get("status_code", 502))
    run_id = intake_resp.get("run_id")
    request_id = intake_resp.get("request_id")
    intake_status = intake_resp.get("status")
    ack_frame = intake_resp.get("ack_frame")

    # Persist encrypted reply route ONLY for new active pipeline runs (Q/N with request_id).
    is_new_pipeline_run = (
        status_code == 202
        and intake_status == "accepted"
        and isinstance(run_id, str)
        and bool(run_id)
        and isinstance(request_id, str)
        and bool(request_id)
    )
    if is_new_pipeline_run:
        encrypted_phone = encrypt_reply_phone(phone_e164, run_id)
        _get_reply_routes_table().put_item(
            Item={
                "run_id": run_id,
                "encrypted_phone": encrypted_phone,
                "origin_gateway_id": gateway_id,
                "created_at": now_iso,
                "ttl": int(now.timestamp()) + REPLY_ROUTE_TTL_SECONDS,
            }
        )

    if isinstance(ack_frame, str) and ack_frame:
        _push_ack_frame(
            gateway=gateway,
            recipient_phone=phone_e164,
            ack_frame=ack_frame,
        )

    logger.info(
        "sms_inbound processed gateway_id=%s run_id=%s sender_prefix=%s status_code=%d",
        gateway_id,
        run_id or "-",
        sender_hash[:12],
        status_code,
    )

    if status_code >= 400:
        mapped_status, err_code, err_msg = map_intake_error(
            status_code,
            intake_resp.get("error"),
            intake_resp.get("field"),
        )
        return error_response(mapped_status, err_code, err_msg, request_id=req_id)

    body_out: dict[str, Any] = {
        "run_id": run_id,
        "status": intake_status or "accepted",
    }
    if isinstance(request_id, str) and request_id:
        body_out["request_id"] = request_id
    if isinstance(ack_frame, str) and ack_frame:
        body_out["ack_frame"] = ack_frame
    return json_response(status_code, body_out)
