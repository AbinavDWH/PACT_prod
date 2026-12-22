"""Offline unit tests for ABI-08 on-demand outbox failover handler."""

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

from handlers import outbox_failover  # noqa: E402
from lib.reply_crypto import clear_reply_key_cache, encrypt_reply_phone  # noqa: E402

TEST_REPLY_KEY = os.urandom(32)


class FakeDynamoTable:
    def __init__(self, key_name: str, items: list[dict[str, Any]] | None = None) -> None:
        self.key_name = key_name
        self.items: dict[str, dict[str, Any]] = {}
        self.get_calls: list[str] = []
        for item in items or []:
            self.items[str(item[key_name])] = dict(item)

    def get_item(self, Key: dict[str, Any]) -> dict[str, Any]:
        pk = str(Key[self.key_name])
        self.get_calls.append(pk)
        item = self.items.get(pk)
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
        assert expr.startswith("SET ")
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
        if Limit is not None:
            matched = matched[:Limit]
        return {"Items": matched}


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_reply_key_cache()
    monkeypatch.setenv("GATEWAY_WS_MANAGEMENT_ENDPOINT", "https://ws.example/staging")
    monkeypatch.setenv("GATEWAY_STALE_SECONDS", "900")
    monkeypatch.setenv("MAX_OUTBOX_ATTEMPTS", "6")
    monkeypatch.setattr("lib.reply_crypto.get_reply_enc_key", lambda: TEST_REPLY_KEY)
    yield
    clear_reply_key_cache()


def _fresh(now: datetime, mins_ago: int = 2) -> str:
    return (now - timedelta(minutes=mins_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def test_failover_reassigns_skips_410_and_never_persists_plaintext_phone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
    victim_phone = "+919840077777"
    run_id = "run_01JFQ8Z6M3K9T2V7X4B5N6P8F1"
    enc_phone = encrypt_reply_phone(victim_phone, run_id, key=TEST_REPLY_KEY)

    outbox_table = FakeDynamoTable(
        "outbox_id",
        items=[
            {
                "outbox_id": "OUT_1",
                "gateway_id": "GW_ORIG",
                "frame_type": "C",
                "recipient_type": "victim",
                "run_id": run_id,
                "frame": "C|001|7F3K|M1|OK|30|ABCD",
                "region": "tamil_nadu",
                "status": "dispatched",
                "attempts": 1,
                "tried_gateway_ids": ["GW_ORIG"],
            }
        ],
    )
    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            {
                "gateway_id": "GW_ORIG",
                "gateway_status": "active",
                "online": True,
                "connection_id": "c-orig",
                "region": "tamil_nadu",
                "battery_pct": 99,
                "outbound_count": 50,
                "failed_count": 0,
                "last_ping_at": _fresh(now, 1),
            },
            {
                "gateway_id": "GW_GONE",
                "gateway_status": "active",
                "online": True,
                "connection_id": "c-gone",
                "region": "tamil_nadu",
                "battery_pct": 95,
                "outbound_count": 10,
                "failed_count": 0,
                "last_ping_at": _fresh(now, 2),
            },
            {
                "gateway_id": "GW_GOOD",
                "gateway_status": "active",
                "online": True,
                "connection_id": "c-good",
                "region": "tamil_nadu",
                "battery_pct": 80,
                "outbound_count": 10,
                "failed_count": 0,
                "last_ping_at": _fresh(now, 3),
            },
        ],
    )
    reply_table = FakeDynamoTable(
        "run_id",
        items=[{"run_id": run_id, "encrypted_phone": enc_phone}],
    )
    offers_table = FakeDynamoTable("offer_id")

    mgmt = MagicMock()

    def _post(ConnectionId: str, Data: bytes) -> None:
        if ConnectionId == "c-gone":
            raise ClientError(
                {"Error": {"Code": "GoneException", "Message": "Gone"}},
                "PostToConnection",
            )

    mgmt.post_to_connection.side_effect = _post

    monkeypatch.setattr(outbox_failover, "_get_outbox_table", lambda: outbox_table)
    monkeypatch.setattr(outbox_failover, "_get_gateways_table", lambda: gw_table)
    monkeypatch.setattr(outbox_failover, "_get_reply_routes_table", lambda: reply_table)
    monkeypatch.setattr(outbox_failover, "_get_offers_table", lambda: offers_table)
    monkeypatch.setattr(outbox_failover, "_get_mgmt_client", lambda endpoint: mgmt)
    monkeypatch.setattr(outbox_failover, "utc_now", lambda: now)

    res = outbox_failover.handler({"outbox_id": "OUT_1"})
    assert res == {"action": "reassigned", "outbox_id": "OUT_1", "gateway_id": "GW_GOOD"}

    # Stale 410 host marked offline conditionally
    assert gw_table.items["GW_GONE"]["online"] is False
    assert "connection_id" not in gw_table.items["GW_GONE"]

    # Outbox reassigned, attempts incremented, plaintext phone NEVER saved
    updated = outbox_table.items["OUT_1"]
    assert updated["gateway_id"] == "GW_GOOD"
    assert updated["attempts"] == 2
    assert updated["tried_gateway_ids"] == ["GW_ORIG", "GW_GONE", "GW_GOOD"]
    assert victim_phone not in json.dumps(updated)

    # Pushed payload contained decrypted phone in memory only
    last_call = mgmt.post_to_connection.call_args_list[-1]
    assert last_call.kwargs["ConnectionId"] == "c-good"
    pushed = json.loads(last_call.kwargs["Data"].decode("utf-8"))
    assert pushed["recipient_phone"] == victim_phone


def test_failover_noop_max_attempts_expired_route_and_no_healthy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
    outbox_table = FakeDynamoTable(
        "outbox_id",
        items=[
            {"outbox_id": "OUT_DONE", "status": "delivered"},
            {"outbox_id": "OUT_MAX", "status": "dispatched", "attempts": 6},
            {
                "outbox_id": "OUT_NOROUTE",
                "gateway_id": "GW_ORIG",
                "frame_type": "C",
                "run_id": "run_EXPIRED",
                "status": "dispatched",
                "attempts": 1,
            },
            {
                "outbox_id": "OUT_ALONE",
                "gateway_id": "GW_ORIG",
                "frame_type": "C",
                "run_id": "run_OK",
                "status": "dispatched",
                "attempts": 1,
            },
        ],
    )
    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            {
                "gateway_id": "GW_FALLBACK",
                "gateway_status": "active",
                "online": True,
                "connection_id": "c-fb",
                "last_ping_at": _fresh(now, 1),
            }
        ],
    )
    reply_table = FakeDynamoTable("run_id")  # empty (expired)
    monkeypatch.setattr(outbox_failover, "_get_outbox_table", lambda: outbox_table)
    monkeypatch.setattr(outbox_failover, "_get_gateways_table", lambda: gw_table)
    monkeypatch.setattr(outbox_failover, "_get_reply_routes_table", lambda: reply_table)
    monkeypatch.setattr(outbox_failover, "utc_now", lambda: now)

    assert outbox_failover.handler({"outbox_id": "OUT_DONE"})["action"] == "noop"

    assert outbox_failover.handler({"outbox_id": "OUT_MAX"})["action"] == "failed_permanent"
    assert outbox_table.items["OUT_MAX"]["status"] == "failed_permanent"

    assert outbox_failover.handler({"outbox_id": "OUT_NOROUTE"})["action"] == "failed_permanent"
    assert outbox_table.items["OUT_NOROUTE"]["status"] == "failed_permanent"

    # Zero other online gateways -> pending_retry with attempts incremented & tried reset
    gw_table.items.clear()
    res_alone = outbox_failover.handler({"outbox_id": "OUT_ALONE"})
    assert res_alone["action"] == "no_healthy_gateway"
    assert res_alone["attempts"] == 2
    assert outbox_table.items["OUT_ALONE"]["status"] == "pending_retry"
    assert outbox_table.items["OUT_ALONE"]["attempts"] == 2
    assert outbox_table.items["OUT_ALONE"]["tried_gateway_ids"] == []


def test_failover_provider_a_frame_uses_offers_and_skips_reply_routes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
    outbox_table = FakeDynamoTable(
        "outbox_id",
        items=[
            {
                "outbox_id": "OUT_PROV",
                "gateway_id": "GW_ORIG",
                "frame_type": "A",
                "recipient_type": "provider",
                "provider_id": "NGO_TN_1",
                "offer_id": "OFF_1",
                "frame": "A|001|M1|NGO_TN_1|W|6|RA|30|ABCD",
                "status": "dispatched",
                "attempts": 0,
            }
        ],
    )
    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            {
                "gateway_id": "GW_FB",
                "gateway_status": "active",
                "online": True,
                "connection_id": "c-fb",
                "battery_pct": 70,
                "outbound_count": 5,
                "failed_count": 0,
                "last_ping_at": _fresh(now, 1),
            }
        ],
    )
    offers_table = FakeDynamoTable(
        "offer_id",
        items=[
            {
                "offer_id": "OFF_1",
                "provider_id": "NGO_TN_1",
                "phone_e164": "+919840088888",
            }
        ],
    )
    reply_table = FakeDynamoTable("run_id")
    mgmt = MagicMock()

    monkeypatch.setattr(outbox_failover, "_get_outbox_table", lambda: outbox_table)
    monkeypatch.setattr(outbox_failover, "_get_gateways_table", lambda: gw_table)
    monkeypatch.setattr(outbox_failover, "_get_offers_table", lambda: offers_table)
    monkeypatch.setattr(outbox_failover, "_get_reply_routes_table", lambda: reply_table)
    monkeypatch.setattr(outbox_failover, "_get_mgmt_client", lambda endpoint: mgmt)
    monkeypatch.setattr(outbox_failover, "utc_now", lambda: now)

    res = outbox_failover.handler({"Records": [{"body": json.dumps({"outbox_id": "OUT_PROV"})}]})
    assert res == {"results": [{"action": "reassigned", "outbox_id": "OUT_PROV", "gateway_id": "GW_FB"}]}
    assert reply_table.get_calls == []
    pushed = json.loads(mgmt.post_to_connection.call_args.kwargs["Data"].decode("utf-8"))
    assert pushed["recipient_phone"] == "+919840088888"
    assert pushed["frame_type"] == "A"
