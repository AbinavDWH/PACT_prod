"""Lambda handler for GET /api/v1/requests and GET /api/v1/requests/by-org/{org}."""

from __future__ import annotations

import logging
import os
from typing import Any

from boto3.dynamodb.conditions import Key

from lib.cognito_auth import AuthError, authenticate_event, require_org_scope, require_roles
from lib.http_utils import (
    error_response,
    get_dynamodb_table,
    get_path_param,
    get_query_param,
    get_request_id,
    json_response,
)
from lib.privacy_projection import project_record

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

DEFAULT_LIMIT = 50
MAX_LIMIT = 100


def _get_requests_table() -> Any:
    return get_dynamodb_table(os.environ["REQUESTS_TABLE"])


def _get_matches_table() -> Any:
    return get_dynamodb_table(os.environ["MATCHES_TABLE"])


def _parse_limit(raw: str | None) -> int:
    if raw is None or not raw.strip():
        return DEFAULT_LIMIT
    try:
        val = int(raw)
    except ValueError as exc:
        raise ValueError("Query parameter 'limit' must be an integer") from exc
    return max(1, min(val, MAX_LIMIT))


def _project_request(item: dict[str, Any], match_summary: dict[str, Any] | None = None) -> dict[str, Any]:
    projected = project_record(item, revealed=False)
    if match_summary is not None:
        projected["match"] = match_summary
    return projected


def _find_match_summary(matches_table: Any, uid: str | None) -> dict[str, Any] | None:
    if not uid:
        return None
    resp = matches_table.query(
        IndexName="uid-index",
        KeyConditionExpression=Key("uid").eq(uid),
        ScanIndexForward=False,
        Limit=1,
    )
    items = resp.get("Items") or []
    if not items:
        return None
    m = items[0]
    summary: dict[str, Any] = {
        "match_id": m.get("match_id"),
        "provider_id": m.get("provider_id"),
        "status": m.get("status"),
        "status_code": m.get("status_code"),
    }
    if m.get("status_seq") is not None:
        summary["status_seq"] = m["status_seq"]
    return summary


def _handle_list_all(event: dict[str, Any], req_id: str | None) -> dict[str, Any]:
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, {"admin", "dispatcher"})
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    try:
        limit = _parse_limit(get_query_param(event, "limit"))
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    status_filter = get_query_param(event, "status")
    urgency_filter = get_query_param(event, "urgency")

    resp = _get_requests_table().scan(Limit=max(limit, 100))
    items = resp.get("Items") or []
    if status_filter:
        items = [i for i in items if i.get("status") == status_filter]
    if urgency_filter:
        items = [i for i in items if i.get("urgency") == urgency_filter]

    items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    projected = [_project_request(i) for i in items[:limit]]
    return json_response(200, {"items": projected, "next_cursor": None})


def _handle_by_org(event: dict[str, Any], org: str, req_id: str | None) -> dict[str, Any]:
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, {"admin", "dispatcher", "provider"})
        require_org_scope(ctx, org)
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    try:
        limit = _parse_limit(get_query_param(event, "limit"))
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    status_filter = get_query_param(event, "status")
    urgency_filter = get_query_param(event, "urgency")

    resp = _get_requests_table().query(
        IndexName="org-id-index",
        KeyConditionExpression=Key("org_id").eq(org),
        ScanIndexForward=False,
        Limit=limit,
    )
    items = resp.get("Items") or []
    if status_filter:
        items = [i for i in items if i.get("status") == status_filter]
    if urgency_filter:
        items = [i for i in items if i.get("urgency") == urgency_filter]

    matches_table = _get_matches_table()
    projected = [
        _project_request(i, match_summary=_find_match_summary(matches_table, i.get("uid")))
        for i in items[:limit]
    ]
    return json_response(200, {"items": projected, "next_cursor": None})


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Dispatch GET /api/v1/requests and GET /api/v1/requests/by-org/{org}."""
    req_id = get_request_id(event)
    org = get_path_param(event, "org")
    if org is not None:
        cleaned = org.strip()
        if not cleaned:
            return error_response(400, "BAD_REQUEST", "Missing org path parameter", request_id=req_id)
        return _handle_by_org(event, cleaned, req_id)
    return _handle_list_all(event, req_id)
