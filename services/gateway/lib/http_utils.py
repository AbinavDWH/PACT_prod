"""Shared HTTP API v2 response, JSON, ETag, and timestamp helpers."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any


class DecimalEncoder(json.JSONEncoder):
    """JSON encoder that safely converts DynamoDB Decimal values."""

    def default(self, obj: Any) -> Any:
        if isinstance(obj, Decimal):
            if obj == obj.to_integral_value():
                return int(obj)
            return float(obj)
        return super().default(obj)


def dumps_json(payload: Any, *, canonical: bool = False) -> str:
    """Serialize payload to JSON with DynamoDB Decimal safety."""
    if canonical:
        return json.dumps(
            payload,
            cls=DecimalEncoder,
            sort_keys=True,
            separators=(",", ":"),
        )
    return json.dumps(payload, cls=DecimalEncoder)


def json_response(
    status_code: int,
    body: Any,
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Return an API Gateway HTTP API v2 JSON response."""
    merged = {"Content-Type": "application/json"}
    if headers:
        merged.update(headers)
    return {
        "statusCode": status_code,
        "headers": merged,
        "body": dumps_json(body),
    }


def empty_response(
    status_code: int,
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Return an API Gateway HTTP API v2 empty-body response (e.g. 304)."""
    return {
        "statusCode": status_code,
        "headers": dict(headers) if headers else {},
        "body": "",
    }


def error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Return an error response matching OpenAPI ErrorResponse."""
    payload: dict[str, Any] = {"code": code, "message": message}
    if request_id:
        payload["request_id"] = request_id
    return json_response(status_code, payload)


def parse_json_body(event: dict[str, Any]) -> dict[str, Any]:
    """Parse JSON request body into a dict, raising ValueError on failure."""
    raw = event.get("body")
    if raw is None or raw == "":
        raise ValueError("Request body is required")
    if event.get("isBase64Encoded"):
        try:
            raw = base64.b64decode(raw).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError("Invalid base64 request body") from exc
    if not isinstance(raw, str):
        raise ValueError("Request body must be a JSON string")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("Invalid JSON body") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Request body must be a JSON object")
    return parsed


def get_header(event: dict[str, Any], name: str) -> str | None:
    """Case-insensitive lookup of an HTTP header."""
    headers = event.get("headers")
    if not isinstance(headers, dict):
        return None
    target = name.lower()
    for key, value in headers.items():
        if isinstance(key, str) and key.lower() == target and value is not None:
            return str(value)
    return None


def get_query_param(event: dict[str, Any], name: str) -> str | None:
    """Safe lookup of an HTTP query string parameter."""
    params = event.get("queryStringParameters")
    if not isinstance(params, dict):
        return None
    value = params.get(name)
    return str(value) if value is not None else None


def get_path_param(event: dict[str, Any], name: str) -> str | None:
    """Safe lookup of an HTTP path parameter."""
    params = event.get("pathParameters")
    if not isinstance(params, dict):
        return None
    value = params.get(name)
    return str(value) if value is not None else None


def get_request_id(event: dict[str, Any]) -> str | None:
    """Extract API Gateway requestId when present."""
    rc = event.get("requestContext")
    if isinstance(rc, dict):
        req_id = rc.get("requestId")
        if isinstance(req_id, str) and req_id:
            return req_id
    return None


def utc_now() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(timezone.utc)


def utc_now_iso(now: datetime | None = None) -> str:
    """Format a UTC datetime matching OpenAPI Timestamp (`YYYY-MM-DDTHH:MM:SS.fffZ`)."""
    dt = (now or utc_now()).astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def parse_iso_utc(value: Any) -> float | None:
    """Parse an ISO 8601 UTC timestamp string to Unix epoch seconds."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def compute_etag(payload: Any) -> str:
    """Compute a deterministic quoted strong ETag over canonical JSON."""
    digest = hashlib.sha256(dumps_json(payload, canonical=True).encode("utf-8")).hexdigest()
    return f'"{digest[:16]}"'


def _strip_weak_prefix(tag: str) -> str:
    cleaned = tag.strip()
    if cleaned.startswith("W/") or cleaned.startswith("w/"):
        cleaned = cleaned[2:].strip()
    return cleaned


def etag_matches(if_none_match: str | None, current_etag: str) -> bool:
    """Check whether an If-None-Match header matches the current ETag."""
    if not if_none_match or not if_none_match.strip():
        return False
    target = _strip_weak_prefix(current_etag)
    for part in if_none_match.split(","):
        candidate = part.strip()
        if candidate == "*":
            return True
        if _strip_weak_prefix(candidate) == target:
            return True
    return False


def encode_cursor(last_key: dict[str, Any] | None) -> str | None:
    """Encode a DynamoDB LastEvaluatedKey dict into an opaque base64url token."""
    if not last_key:
        return None
    raw = dumps_json(last_key, canonical=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(token: str | None) -> dict[str, Any] | None:
    """Decode an opaque base64url JSON cursor into a DynamoDB ExclusiveStartKey."""
    if token is None or token.strip() == "":
        return None
    cleaned = token.strip()
    if len(cleaned) > 512:
        raise ValueError("Query parameter 'cursor' exceeds maximum length")
    padded = cleaned + "=" * (-len(cleaned) % 4)
    try:
        decoded_bytes = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed = json.loads(decoded_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid pagination cursor") from exc
    if not isinstance(parsed, dict) or not parsed:
        raise ValueError("Invalid pagination cursor")
    return parsed


def get_dynamodb_table(table_name: str) -> Any:
    """Instantiate a boto3 DynamoDB Table resource lazily."""
    import boto3

    return boto3.resource("dynamodb").Table(table_name)
