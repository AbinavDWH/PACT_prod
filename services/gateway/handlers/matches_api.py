"""Lambda handler for GET /matches, POST /matches/{id}/reveal, and POST /matches/{id}/status."""

from __future__ import annotations

import logging
import os
import re
import uuid
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from lib.cognito_auth import AuthError, authenticate_event, require_roles
from lib.http_utils import (
    error_response,
    get_dynamodb_table,
    get_path_param,
    get_query_param,
    get_request_id,
    json_response,
    parse_json_body,
    utc_now_iso,
)
from lib.privacy_projection import project_record
from lib.taxonomy import get_status_maps

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
_S_FRAME_RE = re.compile(r"^S\|([0-9]{3,4})\|([A-Z0-9_]{1,26})\|([0-7])\|([0-9A-F]{4})$")


def _get_matches_table() -> Any:
    return get_dynamodb_table(os.environ["MATCHES_TABLE"])


def _get_requests_table() -> Any:
    return get_dynamodb_table(os.environ["REQUESTS_TABLE"])


def _get_admin_actions_table() -> Any:
    return get_dynamodb_table(os.environ["ADMIN_ACTIONS_TABLE"])


def _crc16_ccitt_false(data: bytes) -> str:
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = (((crc << 1) ^ 0x1021) if (crc & 0x8000) else (crc << 1)) & 0xFFFF
    return f"{crc:04X}"


def _allocated_providers(match: dict[str, Any]) -> set[str]:
    providers: set[str] = set()
    primary = match.get("provider_id")
    if isinstance(primary, str) and primary:
        providers.add(primary)
    for alloc in match.get("allocations") or []:
        if isinstance(alloc, dict) and isinstance(alloc.get("provider_id"), str):
            providers.add(alloc["provider_id"])
    return providers


def _enrich_match(match: dict[str, Any], requests_table: Any) -> dict[str, Any]:
    record = dict(match)
    request_id = match.get("request_id")
    if isinstance(request_id, str) and request_id:
        req = requests_table.get_item(Key={"request_id": request_id}).get("Item")
        if req:
            for field in ("situation", "urgency", "headcount_estimate", "lat", "lon", "exact_lat", "exact_lon"):
                if field not in record and field in req:
                    record[field] = req[field]
    projected = project_record(record, revealed=bool(match.get("revealed")))
    if projected.get("status_seq") is None:
        projected.pop("status_seq", None)
    return projected


def _handle_list_matches(event: dict[str, Any], req_id: str | None) -> dict[str, Any]:
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, {"admin", "dispatcher", "provider", "field"})
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    raw_limit = get_query_param(event, "limit")
    try:
        limit = max(1, min(int(raw_limit), MAX_LIMIT)) if raw_limit else DEFAULT_LIMIT
    except ValueError:
        return error_response(400, "BAD_REQUEST", "Invalid 'limit' parameter", request_id=req_id)

    requested_provider = get_query_param(event, "provider_id")
    requested_uid = get_query_param(event, "uid")
    status_filter = get_query_param(event, "status")

    is_admin_or_disp = not ctx.groups.isdisjoint({"admin", "dispatcher"})
    is_provider = "provider" in ctx.groups
    is_field = "field" in ctx.groups

    matches_table = _get_matches_table()
    if is_admin_or_disp:
        if requested_provider:
            resp = matches_table.query(
                IndexName="provider-id-index",
                KeyConditionExpression=Key("provider_id").eq(requested_provider),
                ScanIndexForward=False,
                Limit=limit,
            )
        elif requested_uid:
            resp = matches_table.query(
                IndexName="uid-index",
                KeyConditionExpression=Key("uid").eq(requested_uid),
                ScanIndexForward=False,
                Limit=limit,
            )
        else:
            resp = matches_table.scan(Limit=limit)
    elif is_provider:
        if requested_provider and requested_provider != ctx.org_id:
            return error_response(403, "FORBIDDEN", "Access denied for requested provider", request_id=req_id)
        if not ctx.org_id:
            return error_response(403, "FORBIDDEN", "Provider org_id missing", request_id=req_id)
        resp = matches_table.query(
            IndexName="provider-id-index",
            KeyConditionExpression=Key("provider_id").eq(ctx.org_id),
            ScanIndexForward=False,
            Limit=limit,
        )
    elif is_field:
        if requested_uid and requested_uid != ctx.uid:
            return error_response(403, "FORBIDDEN", "Access denied for requested uid", request_id=req_id)
        resp = matches_table.query(
            IndexName="uid-index",
            KeyConditionExpression=Key("uid").eq(ctx.uid),
            ScanIndexForward=False,
            Limit=limit,
        )
    else:
        return error_response(403, "FORBIDDEN", "Insufficient role permissions", request_id=req_id)

    items = resp.get("Items") or []
    if status_filter:
        items = [i for i in items if i.get("status") == status_filter]

    requests_table = _get_requests_table()
    projected = [_enrich_match(m, requests_table) for m in items[:limit]]
    return json_response(200, {"items": projected, "next_cursor": None})


def _handle_reveal(event: dict[str, Any], match_id: str, req_id: str | None) -> dict[str, Any]:
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, {"admin", "dispatcher", "provider"})
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    matches_table = _get_matches_table()
    match = matches_table.get_item(Key={"match_id": match_id}).get("Item")
    if not match:
        return error_response(404, "NOT_FOUND", "Match not found", request_id=req_id)

    is_disp = not ctx.groups.isdisjoint({"admin", "dispatcher"})
    is_provider = "provider" in ctx.groups
    allocated = _allocated_providers(match)

    if not is_disp:
        if not (is_provider and ctx.org_id and ctx.org_id in allocated):
            return error_response(
                403, "FORBIDDEN", "Caller is not an authorized party to reveal this match", request_id=req_id
            )

    now_iso = utc_now_iso()
    disp_approved = bool(match.get("dispatcher_reveal_approved"))
    prov_approved = bool(match.get("provider_reveal_approved"))
    already_revealed = bool(match.get("revealed"))

    if is_disp:
        disp_approved = True
        actor_role = "admin" if "admin" in ctx.groups else "dispatcher"
    else:
        prov_approved = True
        actor_role = "provider"

    both_approved = disp_approved and prov_approved
    should_reveal = already_revealed or both_approved

    if not already_revealed:
        update_parts = [
            "updated_at = :now",
            "revealed = :rev",
        ]
        expr_values: dict[str, Any] = {
            ":now": now_iso,
            ":rev": should_reveal,
        }
        if is_disp:
            update_parts.extend([
                "dispatcher_reveal_approved = :true_val",
                "dispatcher_reveal_by = :actor",
                "dispatcher_reveal_at = :now",
            ])
            expr_values[":true_val"] = True
            expr_values[":actor"] = ctx.uid
        else:
            update_parts.extend([
                "provider_reveal_approved = :true_val",
                "provider_reveal_by = :actor",
                "provider_reveal_at = :now",
            ])
            expr_values[":true_val"] = True
            expr_values[":actor"] = ctx.uid

        if should_reveal:
            update_parts.extend(["revealed_at = :now", "revealed_by = :actor"])

        updated = matches_table.update_item(
            Key={"match_id": match_id},
            UpdateExpression="SET " + ", ".join(update_parts),
            ExpressionAttributeValues=expr_values,
            ReturnValues="ALL_NEW",
        ).get("Attributes") or match

        audit_item: dict[str, Any] = {
            "action_id": f"ACT_{uuid.uuid4().hex[:16].upper()}",
            "action_type": "match_revealed" if should_reveal else "match_reveal_consent",
            "match_id": match_id,
            "actor_sub": ctx.uid,
            "actor_role": actor_role,
            "revealed": should_reveal,
            "created_at": now_iso,
        }
        if ctx.org_id:
            audit_item["org_id"] = ctx.org_id
        _get_admin_actions_table().put_item(Item=audit_item)
    else:
        updated = match

    projected = _enrich_match(updated, _get_requests_table())
    if not should_reveal:
        projected["awaiting_party"] = "provider" if disp_approved else "dispatcher"
    else:
        projected["exact_location"] = {
            "lat": projected.get("lat"),
            "lon": projected.get("lon"),
            "accuracy_m": projected.get("accuracy_m"),
        }
    return json_response(200, projected)


def _handle_status_update(event: dict[str, Any], match_id: str, req_id: str | None) -> dict[str, Any]:
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, {"provider", "field", "dispatcher", "admin"})
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    try:
        body = parse_json_body(event)
        seq = body.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
            raise ValueError("Field 'seq' must be a positive integer")
        source = body.get("source")
        if source not in ("sms", "web", "app"):
            raise ValueError("Field 'source' must be 'sms', 'web', or 'app'")

        code_to_key, key_to_code = get_status_maps()
        s_frame = body.get("s_frame")
        if s_frame is not None:
            if not isinstance(s_frame, str):
                raise ValueError("Field 's_frame' must be a string")
            m = _S_FRAME_RE.fullmatch(s_frame.strip())
            if not m:
                raise ValueError("Invalid S-frame format")
            body_part, crc = s_frame.strip().rsplit("|", 1)
            if _crc16_ccitt_false(body_part.encode("ascii")) != crc:
                raise ValueError("Invalid S-frame CRC-16")
            status_code = m.group(3)
            status_key = code_to_key[status_code]
        elif body.get("status") is not None:
            raw_status = str(body["status"])
            if raw_status in code_to_key:
                status_code, status_key = raw_status, code_to_key[raw_status]
            elif raw_status in key_to_code:
                status_key, status_code = raw_status, key_to_code[raw_status]
            else:
                raise ValueError(f"Unknown status '{raw_status}'")
        else:
            raise ValueError("Either 'status' or 's_frame' is required")
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    matches_table = _get_matches_table()
    existing = matches_table.get_item(Key={"match_id": match_id}).get("Item")
    if not existing:
        return error_response(404, "NOT_FOUND", "Match not found", request_id=req_id)

    if ctx.groups.isdisjoint({"admin", "dispatcher", "field"}):
        if not (ctx.org_id and ctx.org_id in _allocated_providers(existing)):
            return error_response(403, "FORBIDDEN", "Provider not assigned to match", request_id=req_id)

    now_iso = utc_now_iso()
    try:
        updated_resp = matches_table.update_item(
            Key={"match_id": match_id},
            UpdateExpression="SET #st = :status, status_code = :code, status_seq = :seq, updated_at = :now",
            ConditionExpression="attribute_exists(match_id) AND (attribute_not_exists(status_seq) OR status_seq < :seq)",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={
                ":status": status_key,
                ":code": status_code,
                ":seq": seq,
                ":now": now_iso,
            },
            ReturnValues="ALL_OLD",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return error_response(409, "CONFLICT", "Stale or conflicting status sequence", request_id=req_id)
        raise

    prev_status = (updated_resp.get("Attributes") or {}).get("status", "assigned")
    return json_response(
        200,
        {
            "match_id": match_id,
            "status": status_key,
            "previous_status": prev_status,
            "status_code": status_code,
            "seq": seq,
            "updated_at": now_iso,
        },
    )


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Dispatch GET /matches, POST /matches/{id}/reveal, and POST /matches/{id}/status."""
    req_id = get_request_id(event)
    match_id = get_path_param(event, "id")
    raw_path = str(event.get("rawPath") or event.get("path") or "")

    if match_id:
        cleaned_id = match_id.strip()
        if raw_path.endswith("/reveal"):
            return _handle_reveal(event, cleaned_id, req_id)
        if raw_path.endswith("/status"):
            return _handle_status_update(event, cleaned_id, req_id)
        return error_response(404, "NOT_FOUND", "Unsupported match action", request_id=req_id)
    return _handle_list_matches(event, req_id)
