"""Lambda handler for GET /api/v1/events (24h paginated replay from agent_events)."""

from __future__ import annotations

import logging
import os
from typing import Any

from boto3.dynamodb.conditions import Attr, Key

from lib.cognito_auth import AuthError, authenticate_event, require_roles
from lib.http_utils import (
    decode_cursor,
    encode_cursor,
    error_response,
    get_dynamodb_table,
    get_query_param,
    get_request_id,
    json_response,
)
from lib.privacy_projection import strip_raw_pii

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

ALLOWED_ROLES = frozenset({"admin", "dispatcher"})
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def _get_events_table() -> Any:
    return get_dynamodb_table(os.environ["AGENT_EVENTS_TABLE"])


def _parse_limit(raw: str | None) -> int:
    if raw is None or raw.strip() == "":
        return DEFAULT_LIMIT
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError("Query parameter 'limit' must be an integer") from exc
    if value < 1 or value > MAX_LIMIT:
        raise ValueError(f"Query parameter 'limit' must be between 1 and {MAX_LIMIT}")
    return value


def _parse_events_cursor(raw: str | None) -> dict[str, Any] | None:
    parsed = decode_cursor(raw)
    if parsed is None:
        return None
    run_id_val = parsed.get("run_id")
    seq_val = parsed.get("seq")
    if (
        not isinstance(run_id_val, str)
        or not run_id_val
        or isinstance(seq_val, bool)
        or not isinstance(seq_val, int)
        or seq_val < 0
    ):
        raise ValueError("Invalid pagination cursor")
    return {"run_id": run_id_val, "seq": seq_val}


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Replay agent events with cursor pagination, raw PII stripped, and TTL excluded."""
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

        limit = _parse_limit(get_query_param(event, "limit"))
        exclusive_start_key = _parse_events_cursor(get_query_param(event, "cursor"))
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    run_id = get_query_param(event, "run_id")
    table = _get_events_table()
    if run_id and run_id.strip():
        run_id_clean = run_id.strip()
        if exclusive_start_key is not None and exclusive_start_key.get("run_id") != run_id_clean:
            return error_response(
                400,
                "BAD_REQUEST",
                "Cursor does not match requested run_id",
                request_id=req_id,
            )
        query_kwargs: dict[str, Any] = {
            "KeyConditionExpression": Key("run_id").eq(run_id_clean) & Key("seq").gt(since),
            "ScanIndexForward": True,
            "Limit": limit,
        }
        if exclusive_start_key is not None:
            query_kwargs["ExclusiveStartKey"] = exclusive_start_key
        resp = table.query(**query_kwargs)
        items = list(resp.get("Items") or [])
        next_cursor = encode_cursor(resp.get("LastEvaluatedKey"))
    else:
        scan_kwargs: dict[str, Any] = {"Limit": limit}
        if since > 0:
            scan_kwargs["FilterExpression"] = Attr("seq").gt(since)
        if exclusive_start_key is not None:
            scan_kwargs["ExclusiveStartKey"] = exclusive_start_key
        resp = table.scan(**scan_kwargs)
        items = list(resp.get("Items") or [])
        if since > 0:
            items = [i for i in items if int(i.get("seq", 0)) > since]
        items.sort(key=lambda x: (str(x.get("created_at") or ""), int(x.get("seq", 0))))
        next_cursor = encode_cursor(resp.get("LastEvaluatedKey"))

    sanitized: list[dict[str, Any]] = []
    for raw in items:
        clean = strip_raw_pii(raw)
        clean.pop("expires_at", None)
        sanitized.append(clean)

    return json_response(200, {"items": sanitized, "next_cursor": next_cursor})
