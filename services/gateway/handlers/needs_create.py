"""Lambda handler for POST /api/v1/needs."""

from __future__ import annotations

import logging
import re
from typing import Any

from lib.cognito_auth import AuthError, authenticate_event, require_roles
from lib.http_utils import (
    error_response,
    get_request_id,
    json_response,
    parse_json_body,
)
from lib.intake_client import IntakeInvocationError, invoke_intake, map_intake_error
from lib.privacy_projection import get_hmac_secret

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

ALLOWED_ROLES = frozenset({"field", "dispatcher", "admin"})
REQUIRED_NEED_FIELDS = (
    "uid",
    "situation",
    "headcount",
    "injury",
    "mobility",
    "urgency",
    "resources",
)
_COMPACT_ID_RE = re.compile(r"^[A-Z0-9_]{1,26}$")


def _hash_subject(sub: str, hmac_secret: str) -> str:
    """Compute lowercase HMAC-SHA256 hex digest of a Cognito sub."""
    import hashlib
    import hmac

    return hmac.new(
        hmac_secret.encode("utf-8"),
        sub.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _validate_need_body(body: dict[str, Any]) -> dict[str, Any]:
    for field in REQUIRED_NEED_FIELDS:
        if field not in body or body[field] is None:
            raise ValueError(f"Missing required field '{field}'")

    uid = body["uid"]
    if not isinstance(uid, str) or not _COMPACT_ID_RE.fullmatch(uid):
        raise ValueError("Field 'uid' must match ^[A-Z0-9_]{1,26}$")

    resources = body["resources"]
    if not isinstance(resources, list) or not resources:
        raise ValueError("Field 'resources' must be a non-empty list")
    validated_resources: list[dict[str, Any]] = []
    for item in resources:
        if not isinstance(item, dict):
            raise ValueError("Each resource entry must be an object")
        code = item.get("resource")
        qty = item.get("quantity")
        if not isinstance(code, str) or len(code) != 1:
            raise ValueError("Resource code must be a single character")
        if isinstance(qty, bool) or not isinstance(qty, int) or qty < 1 or qty > 99999:
            raise ValueError("Resource quantity must be an integer between 1 and 99999")
        validated_resources.append({"resource": code, "quantity": qty})

    need = dict(body)
    need["resources"] = validated_resources
    return need


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Validate online SOS request with exact resource quantities and forward to intake_fn."""
    req_id = get_request_id(event)
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, ALLOWED_ROLES)
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    try:
        body = parse_json_body(event)
        need = _validate_need_body(body)
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    hmac_secret = get_hmac_secret()
    sender_hash = _hash_subject(ctx.uid, hmac_secret)

    # Match services/pipeline/agents/intake_fn.py online contract verbatim.
    intake_payload: dict[str, Any] = {
        "transport": "http",
        "need": need,
        "sender_hash": sender_hash,
    }
    if ctx.org_id:
        intake_payload["org_id"] = ctx.org_id

    try:
        intake_resp = invoke_intake(intake_payload)
    except IntakeInvocationError as exc:
        logger.info("needs_create intake_unavailable status_code=%d", exc.status_code)
        return error_response(exc.status_code, exc.error_code, exc.message, request_id=req_id)

    status_code = int(intake_resp.get("status_code", 502))
    if status_code >= 400:
        mapped_status, err_code, err_msg = map_intake_error(
            status_code,
            intake_resp.get("error"),
            intake_resp.get("field"),
        )
        return error_response(mapped_status, err_code, err_msg, request_id=req_id)

    run_id = intake_resp.get("run_id")
    request_id = intake_resp.get("request_id")
    intake_status = intake_resp.get("status", "accepted")

    logger.info(
        "needs_create ok run_id=%s request_id=%s sender_prefix=%s status_code=%d",
        run_id or "-",
        request_id or "-",
        sender_hash[:12],
        status_code,
    )
    out: dict[str, Any] = {
        "run_id": run_id,
        "status": intake_status,
    }
    if isinstance(request_id, str) and request_id:
        out["request_id"] = request_id
    return json_response(status_code, out)
