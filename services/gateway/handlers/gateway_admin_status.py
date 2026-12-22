"""Lambda handler for POST /api/v1/admin/gateways/{id}/status."""

from __future__ import annotations

import os
import uuid
from typing import Any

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

ALLOWED_ROLES = frozenset({"admin"})
ALLOWED_TARGET_STATUSES = frozenset({"active", "suspended"})


def _get_gateways_table() -> Any:
    return get_dynamodb_table(os.environ["GATEWAYS_TABLE"])


def _get_admin_actions_table() -> Any:
    return get_dynamodb_table(os.environ["ADMIN_ACTIONS_TABLE"])


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Approve (`active`) or suspend (`suspended`) a volunteer SMS gateway."""
    req_id = get_request_id(event)
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, ALLOWED_ROLES)
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    gateway_id = get_path_param(event, "id")
    if not gateway_id or not gateway_id.strip():
        return error_response(400, "BAD_REQUEST", "Missing gateway id path parameter", request_id=req_id)
    gateway_id = gateway_id.strip()

    try:
        body = parse_json_body(event)
        new_status = body.get("gateway_status")
        if new_status is None:
            new_status = body.get("status")
        if not isinstance(new_status, str) or new_status not in ALLOWED_TARGET_STATUSES:
            raise ValueError("Status must be 'active' or 'suspended'")

        raw_reason = body.get("reason")
        reason: str | None = None
        if raw_reason is not None:
            if not isinstance(raw_reason, str):
                raise ValueError("Field 'reason' must be a string")
            cleaned = raw_reason.strip()
            if len(cleaned) > 500:
                raise ValueError("Field 'reason' exceeds maximum length 500")
            reason = cleaned or None
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    gateways_table = _get_gateways_table()
    existing_resp = gateways_table.get_item(Key={"gateway_id": gateway_id})
    existing = existing_resp.get("Item")
    if not existing:
        return error_response(404, "NOT_FOUND", "Gateway not found", request_id=req_id)
    previous_status = existing.get("gateway_status")

    now_iso = utc_now_iso()
    update_parts = [
        "#gs = :new_status",
        "reviewed_by = :actor",
        "updated_at = :now",
    ]
    expr_names = {"#gs": "gateway_status"}
    expr_values: dict[str, Any] = {
        ":new_status": new_status,
        ":actor": ctx.uid,
        ":now": now_iso,
    }
    if reason is not None:
        update_parts.append("review_reason = :reason")
        update_parts.append("#rsn = :reason")
        expr_names["#rsn"] = "reason"
        expr_values[":reason"] = reason
    if new_status == "suspended":
        update_parts.append("#on = :offline_bool")
        update_parts.append("connection_state = :offline_str")
        expr_names["#on"] = "online"
        expr_values[":offline_bool"] = False
        expr_values[":offline_str"] = "offline"

    try:
        updated_resp = gateways_table.update_item(
            Key={"gateway_id": gateway_id},
            UpdateExpression="SET " + ", ".join(update_parts),
            ConditionExpression="attribute_exists(gateway_id)",
            ExpressionAttributeNames=expr_names,
            ExpressionAttributeValues=expr_values,
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        if code == "ConditionalCheckFailedException":
            return error_response(404, "NOT_FOUND", "Gateway not found", request_id=req_id)
        raise

    updated = updated_resp.get("Attributes") or {}

    audit_record: dict[str, Any] = {
        "action_id": f"ACT_{uuid.uuid4().hex[:16].upper()}",
        "action_type": "gateway_status_change",
        "target_gateway_id": gateway_id,
        "previous_status": previous_status,
        "new_status": new_status,
        "actor_sub": ctx.uid,
        "created_at": now_iso,
    }
    if reason is not None:
        audit_record["reason"] = reason
    _get_admin_actions_table().put_item(Item=audit_record)

    response_body: dict[str, Any] = {
        "gateway_id": updated.get("gateway_id", gateway_id),
        "uid": updated.get("uid"),
        "region": updated.get("region"),
        "phone_e164": updated.get("phone_e164"),
        "device_label": updated.get("device_label"),
        "gateway_status": updated.get("gateway_status", new_status),
        "connection_state": updated.get("connection_state", "offline"),
        "battery_pct": updated.get("battery_pct"),
        "inbound_count": updated.get("inbound_count", 0),
        "outbound_count": updated.get("outbound_count", 0),
        "failed_count": updated.get("failed_count", 0),
        "last_ping_at": updated.get("last_ping_at"),
        "reason": updated.get("reason"),
        "created_at": updated.get("created_at"),
        "updated_at": updated.get("updated_at", now_iso),
    }
    if updated.get("carrier") is not None:
        response_body["carrier"] = updated["carrier"]

    return json_response(200, response_body)
