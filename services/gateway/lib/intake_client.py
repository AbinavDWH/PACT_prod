"""Synchronous Lambda client and error mapper for Adhi's intake_fn (PR #10)."""

from __future__ import annotations

import json
import os
from typing import Any

_CODEC_MESSAGES: dict[str, str] = {
    "EMPTY": "SMS frame is empty",
    "NOT_GSM7": "SMS frame contains non-GSM-7 characters",
    "TOO_LONG": "SMS frame exceeds maximum GSM-7 length",
    "UNKNOWN_TYPE": "Unsupported SMS frame type",
    "FIELD_COUNT": "SMS frame has an invalid number of fields",
    "BAD_CRC": "SMS frame CRC-16 checksum verification failed",
    "BAD_FIELD": "Invalid field in intake payload",
    "BAD_HMAC": "SMS frame HMAC verification failed",
    "UNSUPPORTED_TYPE": "Unsupported SMS frame type",
    "INVALID_FRAME": "Invalid SMS frame",
    "MATCH_NOT_FOUND": "Referenced match was not found",
    "STALE_STATUS": "Status update sequence is stale",
    "RATE_LIMITED": "Rate limit exceeded for sender",
}


class IntakeInvocationError(Exception):
    """Raised when intake_fn is unconfigured or fails at the transport layer."""

    def __init__(self, status_code: int, error_code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.message = message


def _get_lambda_client() -> Any:
    import boto3

    return boto3.client("lambda")


def invoke_intake(payload: dict[str, Any], *, lambda_client: Any = None) -> dict[str, Any]:
    """Synchronously invoke intake_fn via AWS Lambda RequestResponse."""
    fn_arn = os.environ.get("INTAKE_FN_ARN", "").strip()
    if not fn_arn:
        raise IntakeInvocationError(
            503, "SERVICE_UNAVAILABLE", "Intake service is not configured"
        )

    client = lambda_client if lambda_client is not None else _get_lambda_client()
    response = client.invoke(
        FunctionName=fn_arn,
        InvocationType="RequestResponse",
        Payload=json.dumps(payload).encode("utf-8"),
    )
    if response.get("FunctionError"):
        raise IntakeInvocationError(
            502, "BAD_GATEWAY", "Intake service execution failed"
        )

    raw_payload = response.get("Payload")
    try:
        data_bytes = raw_payload.read() if hasattr(raw_payload, "read") else raw_payload
        if isinstance(data_bytes, (bytes, bytearray)):
            data_text = data_bytes.decode("utf-8")
        elif isinstance(data_bytes, str):
            data_text = data_bytes
        else:
            raise ValueError("Unsupported payload stream type")
        parsed = json.loads(data_text)
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        raise IntakeInvocationError(
            502, "BAD_GATEWAY", "Invalid intake service response"
        ) from exc

    if not isinstance(parsed, dict):
        raise IntakeInvocationError(
            502, "BAD_GATEWAY", "Invalid intake service response"
        )
    return parsed


def map_intake_error(
    status_code: int,
    intake_code: str | None = None,
    field: str | None = None,
) -> tuple[int, str, str]:
    """Map intake_fn status and codec error codes to OpenAPI ErrorResponse tuples."""
    code_key = (intake_code or "").strip().upper()
    base_msg = _CODEC_MESSAGES.get(code_key) or "Request rejected by intake"
    if field and isinstance(field, str) and field.strip():
        message = f"{base_msg}: {field.strip()}"
    else:
        message = base_msg

    if status_code == 400:
        return 400, "BAD_REQUEST", message
    if status_code == 404:
        return 404, "NOT_FOUND", message
    if status_code == 409:
        return 409, "CONFLICT", message
    if status_code == 422:
        return 422, "UNPROCESSABLE_ENTITY", message
    if status_code == 429:
        return 429, "RATE_LIMITED", message
    return 502, "INTERNAL_ERROR", "Upstream intake error"
