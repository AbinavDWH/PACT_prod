"""Offline unit tests for ABI-08 SMS inbound relay and /api/v1/needs handlers."""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from handlers import needs_create, sms_inbound  # noqa: E402
from lib.privacy_projection import clear_hmac_cache, compute_sender_hash  # noqa: E402
from lib.reply_crypto import clear_reply_key_cache, decrypt_reply_phone  # noqa: E402

TEST_HMAC_SECRET = "unit-test-hmac-secret-32-bytes-ok"
TEST_REPLY_KEY = os.urandom(32)


class FakeDynamoTable:
    def __init__(self, key_name: str, items: list[dict[str, Any]] | None = None) -> None:
        self.key_name = key_name
        self.items: dict[str, dict[str, Any]] = {}
        for item in items or []:
            self.items[str(item[key_name])] = dict(item)

    def put_item(self, Item: dict[str, Any]) -> dict[str, Any]:
        self.items[str(Item[self.key_name])] = dict(Item)
        return {}

    def update_item(
        self,
        Key: dict[str, Any],
        UpdateExpression: str,
        ExpressionAttributeValues: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pk = str(Key[self.key_name])
        vals = ExpressionAttributeValues or {}
        item = dict(self.items.get(pk) or {self.key_name: pk})
        if UpdateExpression.startswith("ADD "):
            rest = UpdateExpression[4:]
            add_part, set_part = rest.split(" SET ", 1)
            field, val_ref = add_part.strip().split()
            item[field] = int(item.get(field, 0)) + int(vals[val_ref])
            for clause in set_part.split(","):
                lhs, rhs = [p.strip() for p in clause.split("=", 1)]
                item[lhs] = vals[rhs]
        self.items[pk] = item
        return {"Attributes": dict(item)}

    def query(
        self,
        IndexName: str | None = None,
        KeyConditionExpression: Any = None,
        Limit: int | None = None,
    ) -> dict[str, Any]:
        expr = KeyConditionExpression.get_expression()
        attr = expr["values"][0].name
        expected = expr["values"][1]
        matched = [dict(i) for i in self.items.values() if i.get(attr) == expected]
        if Limit is not None:
            matched = matched[:Limit]
        return {"Items": matched}


def _auth_event(
    *,
    sub: str = "vol-active",
    groups: str = "[volunteer_gw]",
    org_id: str | None = None,
    body: dict[str, Any] | str | None = None,
) -> dict[str, Any]:
    claims: dict[str, Any] = {
        "sub": sub,
        "cognito:groups": groups,
        "token_use": "id",
    }
    if org_id:
        claims["custom:org_id"] = org_id
    event: dict[str, Any] = {
        "requestContext": {
            "requestId": "req-1",
            "authorizer": {"jwt": {"claims": claims}},
        }
    }
    if body is not None:
        event["body"] = body if isinstance(body, str) else json.dumps(body)
    return event


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_hmac_cache()
    clear_reply_key_cache()
    monkeypatch.setenv("GATEWAYS_TABLE", "pact-v2-gateways-staging")
    monkeypatch.setenv("SMS_REPLY_ROUTES_TABLE", "pact-v2-sms-reply-routes-staging")
    monkeypatch.setenv("GATEWAY_WS_MANAGEMENT_ENDPOINT", "https://ws.example/staging")
    monkeypatch.setenv("INTAKE_FN_ARN", "arn:aws:lambda:ap-south-1:123:function:intake")
    monkeypatch.setattr(sms_inbound, "get_hmac_secret", lambda: TEST_HMAC_SECRET)
    monkeypatch.setattr(needs_create, "get_hmac_secret", lambda: TEST_HMAC_SECRET)
    monkeypatch.setattr("lib.reply_crypto.get_reply_enc_key", lambda: TEST_REPLY_KEY)
    yield
    clear_hmac_cache()
    clear_reply_key_cache()


def test_sms_inbound_happy_path_zero_pii_and_reply_route_encrypted(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fixed_now = datetime(2026, 12, 22, 10, 0, 0, tzinfo=timezone.utc)
    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            {
                "gateway_id": "GW_ACTIVE",
                "uid": "vol-active",
                "gateway_status": "active",
                "connection_state": "online",
                "online": True,
                "connection_id": "conn-gw-1",
                "inbound_count": Decimal("3"),
            }
        ],
    )
    reply_table = FakeDynamoTable("run_id")
    captured_intake: list[dict[str, Any]] = []

    def _fake_invoke(payload: dict[str, Any]) -> dict[str, Any]:
        captured_intake.append(payload)
        return {
            "status_code": 202,
            "status": "accepted",
            "run_id": "run_01JFQ8Z6M3K9T2V7X4B5N6P8RD",
            "request_id": "01JFQ8Z6M3K9T2V7X4B5N6P8RE",
            "ack_frame": "C|001|7F3K|-|ACK|0|ABCD",
        }

    mgmt = MagicMock()
    monkeypatch.setattr(sms_inbound, "_get_gateways_table", lambda: gw_table)
    monkeypatch.setattr(sms_inbound, "_get_reply_routes_table", lambda: reply_table)
    monkeypatch.setattr(sms_inbound, "invoke_intake", _fake_invoke)
    monkeypatch.setattr(sms_inbound, "_get_mgmt_client", lambda url: mgmt)
    monkeypatch.setattr(sms_inbound, "utc_now", lambda: fixed_now)
    caplog.set_level(logging.INFO)

    raw_phone = "+919840012345"
    resp = sms_inbound.handler(
        _auth_event(
            body={
                "frame": "  Q|001|7F3K|15223C03Q0|6QR6VFBQ33|170E\r\n",
                "sender_phone": raw_phone,
                "received_at": "2026-12-22T10:00:00.000Z",
                "gateway_id": "GW_ACTIVE",
            }
        )
    )
    assert resp["statusCode"] == 202
    body = json.loads(resp["body"])
    assert body["run_id"] == "run_01JFQ8Z6M3K9T2V7X4B5N6P8RD"
    assert body["request_id"] == "01JFQ8Z6M3K9T2V7X4B5N6P8RE"
    assert body["status"] == "accepted"
    assert body["ack_frame"] == "C|001|7F3K|-|ACK|0|ABCD"

    # Zero-PII handoff: intake_fn received sender_hash only, trailing whitespace stripped
    assert len(captured_intake) == 1
    sent = captured_intake[0]
    assert sent["transport"] == "sms"
    assert sent["frame"] == "Q|001|7F3K|15223C03Q0|6QR6VFBQ33|170E"
    assert sent["sender_hash"] == compute_sender_hash(raw_phone, TEST_HMAC_SECRET)
    assert raw_phone not in json.dumps(sent)

    # inbound_count incremented
    assert gw_table.items["GW_ACTIVE"]["inbound_count"] == 4

    # Encrypted reply route stored with ~24h TTL and decrypts cleanly with run_id AAD
    route = reply_table.items["run_01JFQ8Z6M3K9T2V7X4B5N6P8RD"]
    assert route["origin_gateway_id"] == "GW_ACTIVE"
    assert route["ttl"] == int(fixed_now.timestamp()) + 86400
    assert raw_phone not in route["encrypted_phone"]
    assert (
        decrypt_reply_phone(
            route["encrypted_phone"],
            "run_01JFQ8Z6M3K9T2V7X4B5N6P8RD",
            key=TEST_REPLY_KEY,
        )
        == raw_phone
    )

    # Immediate ack_frame pushed to volunteer WS
    mgmt.post_to_connection.assert_called_once()
    push_data = json.loads(mgmt.post_to_connection.call_args.kwargs["Data"].decode("utf-8"))
    assert push_data["type"] == "outbound_sms"
    assert push_data["frame"] == "C|001|7F3K|-|ACK|0|ABCD"
    assert push_data["recipient_phone"] == raw_phone

    # Logs must never contain raw phone or encrypted_phone
    log_text = "\n".join(r.getMessage() for r in caplog.records)
    assert raw_phone not in log_text
    assert route["encrypted_phone"] not in log_text


def test_sms_inbound_ack_frame_dup_429_sframe_skip_reply_routes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            {
                "gateway_id": "GW_1",
                "uid": "vol-1",
                "gateway_status": "active",
                "online": True,
                "connection_id": "c-1",
                "inbound_count": 0,
            }
        ],
    )
    reply_table = FakeDynamoTable("run_id")
    mgmt = MagicMock()
    monkeypatch.setattr(sms_inbound, "_get_gateways_table", lambda: gw_table)
    monkeypatch.setattr(sms_inbound, "_get_reply_routes_table", lambda: reply_table)
    monkeypatch.setattr(sms_inbound, "_get_mgmt_client", lambda url: mgmt)

    cases = [
        (
            "Q|001|7F3K|15223C03Q0|6QR6VFBQ33|170E",
            {"status_code": 202, "status": "duplicate", "run_id": "run_DUP", "ack_frame": "C|001|7F3K|-|DUP|0|1234"},
            202,
        ),
        (
            "Q|002|7F3K|15223C03Q0|6QR6VFBQ33|170E",
            {"status_code": 429, "error": "RATE_LIMITED", "ack_frame": "C|002|7F3K|-|SPAM|0|5678"},
            429,
        ),
        (
            "S|003|M123|2|ABCD",
            {"status_code": 202, "status": "accepted", "run_id": "run_MATCH", "ack_frame": "C|003|P1|M123|ACK|0|9ABC"},
            202,
        ),
        (
            "Q|004|7F3K|15223C03Q0|6QR6VFBQ33|DEAD",
            {"status_code": 400, "error": "BAD_CRC"},
            400,
        ),
    ]
    for frame, fake_resp, expected_status in cases:
        monkeypatch.setattr(sms_inbound, "invoke_intake", lambda p, r=fake_resp: r)
        resp = sms_inbound.handler(
            _auth_event(
                sub="vol-1",
                body={
                    "frame": frame,
                    "sender_phone": "+919840099999",
                    "received_at": "2026-12-22T10:00:00.000Z",
                    "gateway_id": "GW_1",
                },
            )
        )
        assert resp["statusCode"] == expected_status

    # None of DUP, 429, S-frame, or BAD_CRC should write sms_reply_routes
    assert reply_table.items == {}
    # DUP, 429, S-frame pushed ack_frame over WS
    assert mgmt.post_to_connection.call_count == 3


def test_sms_inbound_guards_and_g_frame_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            {"gateway_id": "GW_PEND", "uid": "vol-p", "gateway_status": "pending"},
            {"gateway_id": "GW_ACT", "uid": "vol-a", "gateway_status": "active"},
        ],
    )
    monkeypatch.setattr(sms_inbound, "_get_gateways_table", lambda: gw_table)

    # Non-volunteer_gw role -> 403
    assert (
        sms_inbound.handler(_auth_event(sub="vol-a", groups="[field]", body={}))["statusCode"]
        == 403
    )
    # Pending or unregistered volunteer -> 403
    assert sms_inbound.handler(_auth_event(sub="vol-p", body={}))["statusCode"] == 403
    assert sms_inbound.handler(_auth_event(sub="vol-missing", body={}))["statusCode"] == 403

    # G| frame rejected with 400
    r_g = sms_inbound.handler(
        _auth_event(
            sub="vol-a",
            body={
                "frame": "G|001|NGO1|2N003111A|RA|ABCD",
                "sender_phone": "+919840011111",
                "received_at": "2026-12-22T10:00:00.000Z",
                "gateway_id": "GW_ACT",
            },
        )
    )
    assert r_g["statusCode"] == 400
    assert json.loads(r_g["body"])["code"] == "BAD_REQUEST"


def test_needs_create_preserves_quantities_hashes_sub_and_maps_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []

    def _fake_invoke(payload: dict[str, Any]) -> dict[str, Any]:
        captured.append(payload)
        return {
            "status_code": 202,
            "status": "accepted",
            "run_id": "run_01JFQ8Z6M3K9T2V7X4B5N6P8NN",
            "request_id": "REQ_EXACT_1",
        }

    monkeypatch.setattr(needs_create, "invoke_intake", _fake_invoke)

    # Unauthenticated -> 401
    assert needs_create.handler({"body": "{}"})["statusCode"] == 401

    need_body = {
        "uid": "FIELD_7F3K",
        "situation": "flood",
        "headcount": "3",
        "injury": "serious",
        "mobility": "waterbound",
        "urgency": "critical",
        "resources": [
            {"resource": "W", "quantity": 17},
            {"resource": "M", "quantity": 5},
        ],
        "location_code": "RA",
    }
    resp = needs_create.handler(
        _auth_event(sub="cognito-sub-uuid-99", groups="[field]", org_id="NGO_TN", body=need_body)
    )
    assert resp["statusCode"] == 202
    out = json.loads(resp["body"])
    assert out == {
        "run_id": "run_01JFQ8Z6M3K9T2V7X4B5N6P8NN",
        "request_id": "REQ_EXACT_1",
        "status": "accepted",
    }
    assert captured[0]["transport"] == "http"
    assert captured[0]["org_id"] == "NGO_TN"
    assert captured[0]["need"]["resources"] == [
        {"resource": "W", "quantity": 17},
        {"resource": "M", "quantity": 5},
    ]
    assert "cognito-sub-uuid-99" not in json.dumps(captured[0])
    assert len(captured[0]["sender_hash"]) == 64

    # Upstream error mapped cleanly
    monkeypatch.setattr(
        needs_create,
        "invoke_intake",
        lambda p: {"status_code": 400, "error": "BAD_FIELD", "field": "resources"},
    )
    r_err = needs_create.handler(_auth_event(sub="u1", groups="[dispatcher]", body=need_body))
    assert r_err["statusCode"] == 400
    assert json.loads(r_err["body"])["code"] == "BAD_REQUEST"
