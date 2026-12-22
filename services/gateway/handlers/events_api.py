"""Lambda handler for GET /api/v1/events (24h replay from agent_events)."""

from __future__ import annotations

import logging
import os
from typing import Any

from boto3.dynamodb.conditions import Key

from lib.cognito_auth import AuthError, authenticate_event, require_roles
from lib.http_utils import error_response, get_dynamodb_table, get_query_param, get_request_id, json_response
from lib.privacy_projection import strip_raw_pii

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

ALLOWED_ROLES = frozenset({"admin", "dispatcher"})
DEFAULT_LIMIT = 100
MAX_LIMIT = 500


def _get_events_table() -> Any:
    return get_dynamodb_table(os.environ["AGENT_EVENTS_TABLE"])


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Replay agent events ascending by seq with raw PII stripped and TTL excluded."""
    req_id = get_request_id(event)
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, ALLOWED_ROLES)
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    try:
        raw_since = get_query_param(event, "since")
        since = int(raw_since) if raw_since is not None and raw_since.strip() != "" else 0
        if since < 0:
            raise ValueError("Query parameter 'since' must be >= 0")

        raw_limit = get_query_param(event, "limit")
        limit = int(raw_limit) if raw_limit is not None and raw_limit.strip() != "" else DEFAULT_LIMIT
        limit = max(1, min(limit, MAX_LIMIT))
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    run_id = get_query_param(event, "run_id")
    table = _get_events_table()
    if run_id and run_id.strip():
        resp = table.query(
            KeyConditionExpression=Key("run_id").eq(run_id.strip()) & Key("seq").gt(since),
            ScanIndexForward=True,
            Limit=limit,
        )
        items = resp.get("Items") or []
    else:
        resp = table.scan(Limit=max(limit, 200))
        items = [i for i in (resp.get("Items") or []) if int(i.get("seq", 0)) > since]
        items.sort(key=lambda x: (str(x.get("created_at") or ""), int(x.get("seq", 0))))
        items = items[:limit]

    sanitized: list[dict[str, Any]] = []
    for raw in items:
        clean = strip_raw_pii(raw)
        clean.pop("expires_at", None)
        sanitized.append(clean)

    return json_response(200, {"items": sanitized})
