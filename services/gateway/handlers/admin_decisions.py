"""Lambda handler for POST /api/v1/admin/decisions/{id}/action (A8 Review Gate)."""

from __future__ import annotations

import json
import logging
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

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

ALLOWED_ROLES = frozenset({"admin"})
VALID_ACTIONS = frozenset({"approve", "override", "reject"})
VALID_OPTIONS = frozenset({"fastest", "max_coverage", "least_depleting"})
STALE_TOKEN_ERRORS = frozenset({"TaskTimedOut", "TaskDoesNotExist", "InvalidToken"})


def _get_decisions_table() -> Any:
    return get_dynamodb_table(os.environ["PENDING_DECISIONS_TABLE"])


def _get_admin_actions_table() -> Any:
    return get_dynamodb_table(os.environ["ADMIN_ACTIONS_TABLE"])


def _get_sfn_client() -> Any:
    import boto3

    return boto3.client("stepfunctions")


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Resolve an A8 pending decision via Step Functions send_task_success."""
    req_id = get_request_id(event)
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, ALLOWED_ROLES)
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    decision_id = get_path_param(event, "id")
    if not decision_id or not decision_id.strip():
        return error_response(400, "BAD_REQUEST", "Missing decision id", request_id=req_id)
    decision_id = decision_id.strip()

    try:
        body = parse_json_body(event)
        action = body.get("action")
        if action not in VALID_ACTIONS:
            raise ValueError("Field 'action' must be 'approve', 'override', or 'reject'")

        override_option = body.get("selected_option_id") or body.get("override_option_id")
        if override_option is not None and override_option not in VALID_OPTIONS:
            raise ValueError("Invalid option id")

        pinned_provider = body.get("pinned_provider_id")
        if pinned_provider is not None and (not isinstance(pinned_provider, str) or not pinned_provider.strip()):
            raise ValueError("Field 'pinned_provider_id' must be a non-empty string")
        pinned_provider = pinned_provider.strip() if isinstance(pinned_provider, str) else None

        if action == "override" and not override_option and not pinned_provider:
            raise ValueError("Override requires 'selected_option_id' or 'pinned_provider_id'")

        reason = body.get("reason") or body.get("reject_reason")
        if reason is not None:
            if not isinstance(reason, str) or len(reason.strip()) > 500:
                raise ValueError("Field 'reason' must be a string up to 500 chars")
            reason = reason.strip() or None
        notes = body.get("dispatcher_notes")
        if notes is not None and (not isinstance(notes, str) or len(notes.strip()) > 500):
            raise ValueError("Field 'dispatcher_notes' must be a string up to 500 chars")
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    decisions_table = _get_decisions_table()
    item = decisions_table.get_item(Key={"decision_id": decision_id}).get("Item")
    if not item:
        return error_response(404, "NOT_FOUND", "Decision not found", request_id=req_id)
    if item.get("status") != "pending":
        return error_response(409, "CONFLICT", "Decision is already resolved or expired", request_id=req_id)

    task_token = item.get("task_token")
    if not isinstance(task_token, str) or not task_token:
        return error_response(409, "CONFLICT", "Decision task token is missing", request_id=req_id)

    now_iso = utc_now_iso()
    sfn_output: dict[str, Any] = {
        "decision_id": decision_id,
        "action": action,
        "override_option_id": override_option,
        "pinned_provider_id": pinned_provider,
        "reject_reason": reason if action == "reject" else None,
        "dispatcher_notes": notes.strip() if isinstance(notes, str) else None,
        "actor_sub": ctx.uid,
        "decided_at": now_iso,
    }

    sfn = _get_sfn_client()
    try:
        sfn.send_task_success(taskToken=task_token, output=json.dumps(sfn_output))
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in STALE_TOKEN_ERRORS:
            try:
                decisions_table.update_item(
                    Key={"decision_id": decision_id},
                    UpdateExpression="SET #st = :exp, updated_at = :now REMOVE task_token",
                    ConditionExpression="#st = :pending",
                    ExpressionAttributeNames={"#st": "status"},
                    ExpressionAttributeValues={
                        ":exp": "expired",
                        ":pending": "pending",
                        ":now": now_iso,
                    },
                )
            except ClientError:
                pass
            return error_response(409, "CONFLICT", "Decision task has expired or is invalid", request_id=req_id)
        raise

    try:
        decisions_table.update_item(
            Key={"decision_id": decision_id},
            UpdateExpression=(
                "SET #st = :resolved, #act = :action, resolved_by = :actor, "
                "resolved_at = :now, updated_at = :now REMOVE task_token"
            ),
            ConditionExpression="#st = :pending",
            ExpressionAttributeNames={"#st": "status", "#act": "action"},
            ExpressionAttributeValues={
                ":resolved": "resolved",
                ":pending": "pending",
                ":action": action,
                ":actor": ctx.uid,
                ":now": now_iso,
            },
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return error_response(409, "CONFLICT", "Decision was concurrently resolved", request_id=req_id)
        raise

    action_id = f"ACT_{uuid.uuid4().hex[:16].upper()}"
    audit_item: dict[str, Any] = {
        "action_id": action_id,
        "action_type": "admin_gate_decision",
        "decision_id": decision_id,
        "run_id": item.get("run_id"),
        "decision_action": action,
        "actor_sub": ctx.uid,
        "created_at": now_iso,
    }
    if override_option:
        audit_item["override_option_id"] = override_option
    if pinned_provider:
        audit_item["pinned_provider_id"] = pinned_provider
    if reason:
        audit_item["reject_reason"] = reason
    _get_admin_actions_table().put_item(Item=audit_item)

    response_body: dict[str, Any] = {
        "action_id": action_id,
        "decision_id": decision_id,
        "action": action,
        "signal": "send_task_success",
        "created_at": now_iso,
    }
    if override_option:
        response_body["selected_option_id"] = override_option
    if pinned_provider:
        response_body["pinned_provider_id"] = pinned_provider
    return json_response(200, response_body)
