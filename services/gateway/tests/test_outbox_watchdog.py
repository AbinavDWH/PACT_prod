"""Offline unit tests for ABI-10 OutboxWatchdogFn DynamoDB Stream handler."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from handlers import outbox_watchdog  # noqa: E402


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OUTBOX_FAILOVER_FN_ARN", "arn:aws:lambda:ap-south-1:123:function:failover")
    monkeypatch.setenv("OUTBOX_SCHEDULER_ROLE_ARN", "arn:aws:iam::123:role/scheduler-role")


def _stream_record(event_name: str, outbox_id: str, status: str, attempts: int = 0) -> dict:
    return {
        "eventName": event_name,
        "dynamodb": {
            "NewImage": {
                "outbox_id": {"S": outbox_id},
                "status": {"S": status},
                "attempts": {"N": str(attempts)},
            }
        },
    }


def test_watchdog_immediate_failover_scheduled_oneshot_and_terminal_noop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixed_now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
    lam = MagicMock()
    sched = MagicMock()
    monkeypatch.setattr(outbox_watchdog, "_get_lambda_client", lambda: lam)
    monkeypatch.setattr(outbox_watchdog, "_get_scheduler_client", lambda: sched)
    monkeypatch.setattr(outbox_watchdog, "_utc_now", lambda: fixed_now)

    event = {
        "Records": [
            _stream_record("INSERT", "OUT_PEND", "pending_retry", 0),
            _stream_record("MODIFY", "OUT_FAIL", "failed", 1),
            _stream_record("MODIFY", "OUT_DISP", "dispatched", 1),
            _stream_record("MODIFY", "OUT_SENT", "sent", 1),
            _stream_record("MODIFY", "OUT_DELIV", "delivered", 1),
            _stream_record("MODIFY", "OUT_PERM", "failed_permanent", 3),
            _stream_record("REMOVE", "OUT_REM", "failed", 1),
        ]
    }
    res = outbox_watchdog.handler(event)
    assert res == {"immediate": 2, "scheduled": 1, "ignored": 4}

    assert lam.invoke.call_count == 2
    invoked_ids = [
        json.loads(c.kwargs["Payload"].decode("utf-8"))["outbox_id"]
        for c in lam.invoke.call_args_list
    ]
    assert invoked_ids == ["OUT_PEND", "OUT_FAIL"]
    assert lam.invoke.call_args_list[0].kwargs["InvocationType"] == "Event"

    sched.create_schedule.assert_called_once()
    skw = sched.create_schedule.call_args.kwargs
    assert skw["Name"] == "pact-fo-OUT_DISP-a1"
    assert skw["ScheduleExpression"] == "at(2026-12-22T12:01:00)"
    assert skw["ScheduleExpressionTimezone"] == "UTC"
    assert skw["FlexibleTimeWindow"] == {"Mode": "OFF"}
    assert skw["ActionAfterCompletion"] == "DELETE"
    assert json.loads(skw["Target"]["Input"]) == {"outbox_id": "OUT_DISP"}


def test_watchdog_conflict_exception_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    sched = MagicMock()
    sched.create_schedule.side_effect = ClientError(
        {"Error": {"Code": "ConflictException", "Message": "Already exists"}},
        "CreateSchedule",
    )
    monkeypatch.setattr(outbox_watchdog, "_get_scheduler_client", lambda: sched)
    res = outbox_watchdog.handler(
        {"Records": [_stream_record("MODIFY", "OUT_DUP", "dispatched", 1)]}
    )
    assert res == {"immediate": 0, "scheduled": 1, "ignored": 0}
