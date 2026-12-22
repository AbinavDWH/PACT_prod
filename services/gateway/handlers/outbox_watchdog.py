"""DynamoDB Stream watchdog triggering 100% scale-to-zero outbox failover."""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

IMMEDIATE_FAILOVER_STATUS = "failed"
PENDING_RETRY_STATUS = "pending_retry"
DELAYED_ACK_TIMEOUT_STATUS = "dispatched"
ACK_TIMEOUT_SECONDS = 60
DEFAULT_MAX_ATTEMPTS = 6
PENDING_RETRY_BACKOFF_SECONDS: tuple[int, ...] = (60, 60, 120, 180, 300)
_SCHEDULE_SAFE_RE = re.compile(r"[^0-9A-Za-z._-]+")


def _get_lambda_client() -> Any:
    import boto3

    return boto3.client("lambda")


def _get_scheduler_client() -> Any:
    import boto3

    return boto3.client("scheduler")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _get_max_attempts() -> int:
    raw = os.environ.get("MAX_OUTBOX_ATTEMPTS")
    if raw is None or not raw.strip():
        return DEFAULT_MAX_ATTEMPTS
    try:
        val = int(raw)
        return val if val > 0 else DEFAULT_MAX_ATTEMPTS
    except ValueError:
        return DEFAULT_MAX_ATTEMPTS


def _pending_retry_delay_seconds(attempts: int) -> int:
    if attempts <= 1:
        return PENDING_RETRY_BACKOFF_SECONDS[1]
    if attempts == 2:
        return PENDING_RETRY_BACKOFF_SECONDS[2]
    if attempts == 3:
        return PENDING_RETRY_BACKOFF_SECONDS[3]
    return PENDING_RETRY_BACKOFF_SECONDS[4]


def _attr_str(image: dict[str, Any], name: str) -> str | None:
    raw = image.get(name)
    if isinstance(raw, dict) and "S" in raw:
        val = raw["S"]
        return str(val) if val is not None else None
    return None


def _attr_int(image: dict[str, Any], name: str, default: int = 0) -> int:
    raw = image.get(name)
    if isinstance(raw, dict) and "N" in raw:
        try:
            return int(raw["N"])
        except (TypeError, ValueError):
            return default
    return default


def _build_schedule_name(outbox_id: str, kind: str, attempts: int) -> str:
    safe_id = _SCHEDULE_SAFE_RE.sub("-", outbox_id[:40]).strip("-") or "item"
    return f"pact-fo-{safe_id}-{kind}-a{attempts}"[:64]


def _invoke_failover_async(outbox_id: str) -> None:
    fn_arn = os.environ["OUTBOX_FAILOVER_FN_ARN"]
    _get_lambda_client().invoke(
        FunctionName=fn_arn,
        InvocationType="Event",
        Payload=json.dumps({"outbox_id": outbox_id}).encode("utf-8"),
    )
    logger.info("outbox_watchdog immediate_failover outbox_id=%s", outbox_id)


def _schedule_one_shot_failover(
    outbox_id: str,
    *,
    kind: str,
    attempts: int,
    delay_seconds: int,
) -> None:
    fn_arn = os.environ["OUTBOX_FAILOVER_FN_ARN"]
    role_arn = os.environ["OUTBOX_SCHEDULER_ROLE_ARN"]
    name = _build_schedule_name(outbox_id, kind, attempts)
    run_at = (_utc_now() + timedelta(seconds=delay_seconds)).strftime("%Y-%m-%dT%H:%M:%S")
    try:
        _get_scheduler_client().create_schedule(
            Name=name,
            ScheduleExpression=f"at({run_at})",
            ScheduleExpressionTimezone="UTC",
            FlexibleTimeWindow={"Mode": "OFF"},
            ActionAfterCompletion="DELETE",
            Target={
                "Arn": fn_arn,
                "RoleArn": role_arn,
                "Input": json.dumps({"outbox_id": outbox_id}),
            },
        )
        logger.info(
            "outbox_watchdog scheduled outbox_id=%s kind=%s delay_s=%d name=%s",
            outbox_id,
            kind,
            delay_seconds,
            name,
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConflictException":
            logger.info("outbox_watchdog schedule_exists outbox_id=%s name=%s", outbox_id, name)
            return
        raise


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Process OutboundSmsTable DynamoDB Stream records for zero-cron failover."""
    max_attempts = _get_max_attempts()
    immediate = 0
    scheduled = 0
    ignored = 0

    for record in event.get("Records") or []:
        if record.get("eventName") not in ("INSERT", "MODIFY"):
            ignored += 1
            continue
        new_image = (record.get("dynamodb") or {}).get("NewImage") or {}
        outbox_id = _attr_str(new_image, "outbox_id")
        status = _attr_str(new_image, "status")
        attempts = _attr_int(new_image, "attempts", default=0)

        if not outbox_id or not status:
            ignored += 1
            continue
        if attempts >= max_attempts:
            logger.info(
                "outbox_watchdog max_attempts_reached outbox_id=%s attempts=%d status=%s",
                outbox_id,
                attempts,
                status,
            )
            ignored += 1
            continue

        if status == IMMEDIATE_FAILOVER_STATUS:
            _invoke_failover_async(outbox_id)
            immediate += 1
        elif status == PENDING_RETRY_STATUS:
            delay = _pending_retry_delay_seconds(attempts)
            _schedule_one_shot_failover(outbox_id, kind="p", attempts=attempts, delay_seconds=delay)
            scheduled += 1
        elif status == DELAYED_ACK_TIMEOUT_STATUS:
            _schedule_one_shot_failover(
                outbox_id, kind="d", attempts=attempts, delay_seconds=ACK_TIMEOUT_SECONDS
            )
            scheduled += 1
        else:
            ignored += 1

    return {"immediate": immediate, "scheduled": scheduled, "ignored": ignored}
