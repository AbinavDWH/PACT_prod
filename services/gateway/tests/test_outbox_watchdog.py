"""Offline unit and closed-loop tests for OutboxWatchdogFn <-> OutboxFailoverFn."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from handlers import outbox_failover, outbox_watchdog  # noqa: E402
from lib.reply_crypto import clear_reply_key_cache, encrypt_reply_phone  # noqa: E402

TEST_REPLY_KEY = os.urandom(32)


class FakeDynamoTable:
    def __init__(self, key_name: str, items: list[dict[str, Any]] | None = None) -> None:
        self.key_name = key_name
        self.items: dict[str, dict[str, Any]] = {}
        for item in items or []:
            self.items[str(item[key_name])] = dict(item)

    def get_item(self, Key: dict[str, Any]) -> dict[str, Any]:
        item = self.items.get(str(Key[self.key_name]))
        return {"Item": dict(item)} if item is not None else {}

    def update_item(
        self,
        Key: dict[str, Any],
        UpdateExpression: str,
        ConditionExpression: str | None = None,
        ExpressionAttributeNames: dict[str, str] | None = None,
        ExpressionAttributeValues: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pk = str(Key[self.key_name])
        names = ExpressionAttributeNames or {}
        values = ExpressionAttributeValues or {}
        item = dict(self.items.get(pk) or {self.key_name: pk})

        if ConditionExpression == "connection_id = :conn_id":
            if item.get("connection_id") != values[":conn_id"]:
                raise ClientError(
                    {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Mismatch"}},
                    "UpdateItem",
                )

        expr = UpdateExpression.strip()
        rest = expr[4:]
        if " REMOVE " in rest:
            set_part, remove_part = rest.split(" REMOVE ", 1)
        else:
            set_part, remove_part = rest, ""
        for clause in set_part.split(","):
            lhs, rhs = [p.strip() for p in clause.split("=", 1)]
            item[names.get(lhs, lhs)] = values[rhs]
        if remove_part:
            for field in remove_part.split(","):
                item.pop(names.get(field.strip(), field.strip()), None)
        self.items[pk] = item
        return {"Attributes": dict(item)}

    def query(
        self,
        IndexName: str | None = None,
        KeyConditionExpression: Any = None,
        ScanIndexForward: bool = True,
        Limit: int | None = None,
    ) -> dict[str, Any]:
        expr = KeyConditionExpression.get_expression()
        attr = expr["values"][0].name
        expected = expr["values"][1]
        matched = [dict(i) for i in self.items.values() if i.get(attr) == expected]
        return {"Items": matched[:Limit] if Limit else matched}


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_reply_key_cache()
    monkeypatch.setenv("OUTBOX_FAILOVER_FN_ARN", "arn:aws:lambda:ap-south-1:123:function:failover")
    monkeypatch.setenv("OUTBOX_SCHEDULER_ROLE_ARN", "arn:aws:iam::123:role/scheduler-role")
    monkeypatch.setenv("GATEWAY_WS_MANAGEMENT_ENDPOINT", "https://ws.example/staging")
    monkeypatch.setenv("GATEWAY_STALE_SECONDS", "900")
    monkeypatch.setenv("MAX_OUTBOX_ATTEMPTS", "6")
    monkeypatch.setattr("lib.reply_crypto.get_reply_enc_key", lambda: TEST_REPLY_KEY)
    yield
    clear_reply_key_cache()


def _stream_record(event_name: str, outbox_id: str, status: str, attempts: int = 0) -> dict[str, Any]:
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


def _fresh(now: datetime, mins_ago: int = 1) -> str:
    return (now - timedelta(minutes=mins_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def test_watchdog_routing_distinct_names_backoff_and_cap(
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
            _stream_record("MODIFY", "OUT_FAIL", "failed", 1),
            _stream_record("INSERT", "OUT_PEND_1", "pending_retry", 1),
            _stream_record("MODIFY", "OUT_PEND_2", "pending_retry", 2),
            _stream_record("MODIFY", "OUT_PEND_3", "pending_retry", 3),
            _stream_record("MODIFY", "OUT_PEND_4", "pending_retry", 4),
            _stream_record("MODIFY", "OUT_DISP", "dispatched", 1),
            _stream_record("MODIFY", "OUT_CAP", "failed", 6),
            _stream_record("MODIFY", "OUT_SENT", "sent", 1),
            _stream_record("MODIFY", "OUT_DELIV", "delivered", 1),
            _stream_record("MODIFY", "OUT_PERM", "failed_permanent", 6),
            _stream_record("REMOVE", "OUT_REM", "failed", 1),
        ]
    }
    res = outbox_watchdog.handler(event)
    assert res == {"immediate": 1, "scheduled": 5, "ignored": 5}

    # ONLY status == "failed" (with attempts < 6) invokes immediately
    lam.invoke.assert_called_once()
    assert json.loads(lam.invoke.call_args.kwargs["Payload"].decode("utf-8")) == {"outbox_id": "OUT_FAIL"}
    assert lam.invoke.call_args.kwargs["InvocationType"] == "Event"

    # Schedules carry distinct -p- / -d- prefixes and stepped backoffs (60, 120, 180, 300, 60)
    calls = [(c.kwargs["Name"], c.kwargs["ScheduleExpression"], c.kwargs["ActionAfterCompletion"]) for c in sched.create_schedule.call_args_list]
    assert calls == [
        ("pact-fo-OUT_PEND_1-p-a1", "at(2026-12-22T12:01:00)", "DELETE"),
        ("pact-fo-OUT_PEND_2-p-a2", "at(2026-12-22T12:02:00)", "DELETE"),
        ("pact-fo-OUT_PEND_3-p-a3", "at(2026-12-22T12:03:00)", "DELETE"),
        ("pact-fo-OUT_PEND_4-p-a4", "at(2026-12-22T12:05:00)", "DELETE"),
        ("pact-fo-OUT_DISP-d-a1", "at(2026-12-22T12:01:00)", "DELETE"),
    ]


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


def test_closed_loop_zero_online_gateways_terminates_at_6(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
    outbox_table = FakeDynamoTable(
        "outbox_id",
        items=[
            {
                "outbox_id": "OUT_LOOP0",
                "status": "pending_retry",
                "attempts": 0,
                "tried_gateway_ids": [],
                "frame_type": "C",
                "run_id": "run_LOOP0",
            }
        ],
    )
    gw_table = FakeDynamoTable("gateway_id")  # zero online gateways
    lam = MagicMock()
    scheduled_delays: list[str] = []
    sched = MagicMock()
    sched.create_schedule.side_effect = lambda **kw: scheduled_delays.append(kw["ScheduleExpression"])

    monkeypatch.setattr(outbox_failover, "_get_outbox_table", lambda: outbox_table)
    monkeypatch.setattr(outbox_failover, "_get_gateways_table", lambda: gw_table)
    monkeypatch.setattr(outbox_failover, "utc_now", lambda: now)
    monkeypatch.setattr(outbox_watchdog, "_get_lambda_client", lambda: lam)
    monkeypatch.setattr(outbox_watchdog, "_get_scheduler_client", lambda: sched)
    monkeypatch.setattr(outbox_watchdog, "_utc_now", lambda: now)

    # Initial INSERT from commit_fn (pending_retry, attempts=0) -> scheduled, NOT immediate
    w0 = outbox_watchdog.handler({"Records": [_stream_record("INSERT", "OUT_LOOP0", "pending_retry", 0)]})
    assert w0 == {"immediate": 0, "scheduled": 1, "ignored": 0}
    assert lam.invoke.call_count == 0

    runs = 0
    while outbox_table.items["OUT_LOOP0"]["status"] != "failed_permanent":
        runs += 1
        assert runs <= 6, "Failover loop exceeded MAX_OUTBOX_ATTEMPTS!"
        outbox_failover.handler({"outbox_id": "OUT_LOOP0"})
        cur = outbox_table.items["OUT_LOOP0"]
        outbox_watchdog.handler(
            {"Records": [_stream_record("MODIFY", "OUT_LOOP0", cur["status"], cur["attempts"])]}
        )

    assert runs == 6
    assert outbox_table.items["OUT_LOOP0"]["attempts"] == 6
    assert outbox_table.items["OUT_LOOP0"]["status"] == "failed_permanent"
    assert lam.invoke.call_count == 0
    assert scheduled_delays == [
        "at(2026-12-22T12:01:00)",  # initial attempt=0 -> 60s
        "at(2026-12-22T12:01:00)",  # attempt=1 -> 60s
        "at(2026-12-22T12:02:00)",  # attempt=2 -> 120s
        "at(2026-12-22T12:03:00)",  # attempt=3 -> 180s
        "at(2026-12-22T12:05:00)",  # attempt=4 -> 300s
        "at(2026-12-22T12:05:00)",  # attempt=5 -> 300s
    ]


def test_closed_loop_all_410_gone_and_volunteer_reconnect_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
    victim_phone = "+919840077777"
    run_id = "run_01JFQ8Z6M3K9T2V7X4B5N6P8RC"
    enc_phone = encrypt_reply_phone(victim_phone, run_id, key=TEST_REPLY_KEY)

    # Part A: All candidates persistently 410 Gone -> terminates at failed_permanent in 6 runs
    outbox_gone = FakeDynamoTable(
        "outbox_id",
        items=[
            {
                "outbox_id": "OUT_410",
                "status": "dispatched",
                "attempts": 0,
                "tried_gateway_ids": [],
                "frame_type": "C",
                "run_id": run_id,
                "frame": "C|001|7F3K|M1|OK|30|ABCD",
            }
        ],
    )
    gw_gone = FakeDynamoTable(
        "gateway_id",
        items=[
            {
                "gateway_id": "GW_1",
                "gateway_status": "active",
                "online": True,
                "connection_id": "c-1",
                "last_ping_at": _fresh(now, 1),
            }
        ],
    )
    reply_table = FakeDynamoTable("run_id", items=[{"run_id": run_id, "encrypted_phone": enc_phone}])
    mgmt = MagicMock()
    mgmt.post_to_connection.side_effect = ClientError(
        {"Error": {"Code": "GoneException", "Message": "Gone"}}, "PostToConnection"
    )
    monkeypatch.setattr(outbox_failover, "_get_outbox_table", lambda: outbox_gone)
    monkeypatch.setattr(outbox_failover, "_get_gateways_table", lambda: gw_gone)
    monkeypatch.setattr(outbox_failover, "_get_reply_routes_table", lambda: reply_table)
    monkeypatch.setattr(outbox_failover, "_get_mgmt_client", lambda ep: mgmt)
    monkeypatch.setattr(outbox_failover, "utc_now", lambda: now)

    r1 = outbox_failover.handler({"outbox_id": "OUT_410"})
    assert r1 == {"action": "no_healthy_gateway", "outbox_id": "OUT_410", "attempts": 1}
    assert outbox_gone.items["OUT_410"]["tried_gateway_ids"] == []
    assert gw_gone.items["GW_1"]["online"] is False

    # Keep running until terminal
    while outbox_gone.items["OUT_410"]["status"] != "failed_permanent":
        outbox_failover.handler({"outbox_id": "OUT_410"})
    assert outbox_gone.items["OUT_410"]["attempts"] == 6

    # Part B: Reconnect recovery — GW_1 throws 410 on attempt 1, reconnects before attempt 2 -> dispatched!
    outbox_rec = FakeDynamoTable(
        "outbox_id",
        items=[
            {
                "outbox_id": "OUT_REC",
                "status": "dispatched",
                "attempts": 0,
                "tried_gateway_ids": [],
                "frame_type": "C",
                "run_id": run_id,
                "frame": "C|001|7F3K|M1|OK|30|ABCD",
            }
        ],
    )
    gw_rec = FakeDynamoTable(
        "gateway_id",
        items=[
            {
                "gateway_id": "GW_1",
                "gateway_status": "active",
                "online": True,
                "connection_id": "c-stale",
                "last_ping_at": _fresh(now, 1),
            }
        ],
    )
    monkeypatch.setattr(outbox_failover, "_get_outbox_table", lambda: outbox_rec)
    monkeypatch.setattr(outbox_failover, "_get_gateways_table", lambda: gw_rec)

    a1 = outbox_failover.handler({"outbox_id": "OUT_REC"})
    assert a1 == {"action": "no_healthy_gateway", "outbox_id": "OUT_REC", "attempts": 1}
    assert outbox_rec.items["OUT_REC"]["tried_gateway_ids"] == []

    # Same volunteer reconnects with a fresh connection_id
    gw_rec.items["GW_1"]["online"] = True
    gw_rec.items["GW_1"]["connection_id"] = "c-fresh"
    mgmt.post_to_connection.side_effect = None

    a2 = outbox_failover.handler({"outbox_id": "OUT_REC"})
    assert a2 == {"action": "reassigned", "outbox_id": "OUT_REC", "gateway_id": "GW_1"}
    assert outbox_rec.items["OUT_REC"]["status"] == "dispatched"
    assert outbox_rec.items["OUT_REC"]["attempts"] == 2
    assert victim_phone not in json.dumps(outbox_rec.items["OUT_REC"])
