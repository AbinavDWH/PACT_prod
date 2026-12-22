"""Offline unit tests for ABI-07 WebSocket presence and outbox ACK handlers."""

from __future__ import annotations

import json
import logging
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import jwt
import pytest
from botocore.exceptions import ClientError
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from handlers import outbox_ack, ws_connect, ws_disconnect, ws_ping  # noqa: E402
from lib.cognito_auth import clear_jwks_cache  # noqa: E402

REGION = "ap-south-1"
USER_POOL_ID = "ap-south-1_WsPool123"
CLIENT_ID = "wsclientid123456"
ISSUER = f"https://cognito-idp.{REGION}.amazonaws.com/{USER_POOL_ID}"


class FakeDynamoTable:
    """In-memory DynamoDB Table supporting get/put/update/delete/query + ADD/REMOVE/conditions."""

    def __init__(self, key_name: str, items: list[dict[str, Any]] | None = None) -> None:
        self.key_name = key_name
        self.items: dict[str, dict[str, Any]] = {}
        self.deleted_keys: list[str] = []
        for item in items or []:
            self.items[str(item[key_name])] = dict(item)

    def get_item(self, Key: dict[str, Any]) -> dict[str, Any]:
        pk = str(Key[self.key_name])
        item = self.items.get(pk)
        return {"Item": dict(item)} if item is not None else {}

    def put_item(self, Item: dict[str, Any]) -> dict[str, Any]:
        self.items[str(Item[self.key_name])] = dict(Item)
        return {}

    def delete_item(self, Key: dict[str, Any]) -> dict[str, Any]:
        pk = str(Key[self.key_name])
        self.deleted_keys.append(pk)
        self.items.pop(pk, None)
        return {}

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
        item = self.items.get(pk)

        if ConditionExpression:
            if ConditionExpression == "gateway_status = :active":
                if not item or item.get("gateway_status") != values[":active"]:
                    raise ClientError(
                        {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Fail"}},
                        "UpdateItem",
                    )
            elif ConditionExpression == "connection_id = :conn_id":
                if not item or item.get("connection_id") != values[":conn_id"]:
                    raise ClientError(
                        {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Fail"}},
                        "UpdateItem",
                    )
            elif "attribute_exists(outbox_id)" in ConditionExpression:
                if not item or item.get("status") in (values.get(":sent"), values.get(":delivered")):
                    raise ClientError(
                        {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Fail"}},
                        "UpdateItem",
                    )

        target = dict(item) if item is not None else {self.key_name: pk}
        expr = UpdateExpression.strip()

        # Split ADD / SET / REMOVE sections cleanly
        add_part = ""
        set_part = ""
        remove_part = ""
        if expr.startswith("ADD "):
            rest = expr[4:]
            if " SET " in rest:
                add_part, set_part = rest.split(" SET ", 1)
            else:
                add_part = rest
        elif expr.startswith("SET "):
            rest = expr[4:]
            if " REMOVE " in rest:
                set_part, remove_part = rest.split(" REMOVE ", 1)
            else:
                set_part = rest

        if add_part:
            field, val_ref = add_part.strip().split()
            attr = names.get(field, field)
            cur = target.get(attr, 0)
            target[attr] = int(cur) + int(values[val_ref])
        if set_part:
            for clause in set_part.split(","):
                lhs, rhs = [p.strip() for p in clause.split("=", 1)]
                target[names.get(lhs, lhs)] = values[rhs]
        if remove_part:
            for field in remove_part.split(","):
                target.pop(names.get(field.strip(), field.strip()), None)

        self.items[pk] = target
        return {"Attributes": dict(target)}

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


@pytest.fixture(scope="module")
def rsa_keypair() -> tuple[rsa.RSAPrivateKey, dict[str, Any]]:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(priv.public_key()))
    jwk["kid"] = "ws-kid-1"
    jwk["use"] = "sig"
    jwk["alg"] = "RS256"
    return priv, jwk


def _make_jwt(
    priv: rsa.RSAPrivateKey,
    *,
    sub: str,
    groups: list[str],
    org_id: str | None = None,
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "sub": sub,
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "token_use": "id",
        "iat": now,
        "exp": now + 3600,
        "cognito:groups": groups,
    }
    if org_id:
        claims["custom:org_id"] = org_id
    return jwt.encode(claims, priv, algorithm="RS256", headers={"kid": "ws-kid-1"})


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_jwks_cache()
    monkeypatch.setenv("COGNITO_USER_POOL_ID", USER_POOL_ID)
    monkeypatch.setenv("COGNITO_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("AWS_REGION", REGION)
    monkeypatch.setenv("AGENTS_WS_API_ID", "api-agents")
    monkeypatch.setenv("GATEWAY_WS_API_ID", "api-gateway")
    monkeypatch.setenv("WS_CONNECTIONS_TABLE", "pact-v2-ws-connections-staging")
    monkeypatch.setenv("GATEWAYS_TABLE", "pact-v2-gateways-staging")
    monkeypatch.setenv("OUTBOUND_SMS_TABLE", "pact-v2-outbound-sms-staging")
    monkeypatch.setenv("SMS_REPLY_ROUTES_TABLE", "pact-v2-sms-reply-routes-staging")
    monkeypatch.setenv("GATEWAY_WS_MANAGEMENT_ENDPOINT", "https://api-gateway.example/staging")
    monkeypatch.setenv("WS_CONNECTION_TTL_SECONDS", "900")
    yield
    clear_jwks_cache()


# ---------------------------------------------------------------------------
# $connect
# ---------------------------------------------------------------------------
def test_ws_connect_agents_and_gateway_and_no_token_logging(
    monkeypatch: pytest.MonkeyPatch,
    rsa_keypair: tuple[rsa.RSAPrivateKey, dict[str, Any]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    priv, jwk = rsa_keypair
    ws_table = FakeDynamoTable("connection_id")
    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            {"gateway_id": "GW_ACTIVE", "uid": "vol-active", "gateway_status": "active"},
            {"gateway_id": "GW_PEND", "uid": "vol-pend", "gateway_status": "pending"},
            {"gateway_id": "GW_SUSP", "uid": "vol-susp", "gateway_status": "suspended"},
        ],
    )
    monkeypatch.setattr(ws_connect, "_get_ws_table", lambda: ws_table)
    monkeypatch.setattr(ws_connect, "_get_gateways_table", lambda: gw_table)
    caplog.set_level(logging.INFO)

    admin_tok = _make_jwt(priv, sub="adm-1", groups=["admin"])
    gw_tok = _make_jwt(priv, sub="vol-active", groups=["volunteer_gw"])
    pend_tok = _make_jwt(priv, sub="vol-pend", groups=["volunteer_gw"])
    susp_tok = _make_jwt(priv, sub="vol-susp", groups=["volunteer_gw"])
    unreg_tok = _make_jwt(priv, sub="vol-unreg", groups=["volunteer_gw"])

    with patch("lib.cognito_auth._fetch_jwks", return_value=[jwk]):
        r_admin = ws_connect.handler(
            {
                "requestContext": {"apiId": "api-agents", "connectionId": "conn-adm"},
                "queryStringParameters": {"token": admin_tok},
            }
        )
        assert r_admin["statusCode"] == 200
        assert ws_table.items["conn-adm"]["channel"] == "agents"
        assert ws_table.items["conn-adm"]["expires_at"] > int(time.time()) + 800

        r_gw = ws_connect.handler(
            {
                "requestContext": {"apiId": "api-gateway", "connectionId": "conn-gw"},
                "queryStringParameters": {"token": gw_tok},
            }
        )
        assert r_gw["statusCode"] == 200
        assert ws_table.items["conn-gw"]["gateway_id"] == "GW_ACTIVE"
        assert gw_table.items["GW_ACTIVE"]["online"] is True
        assert gw_table.items["GW_ACTIVE"]["connection_id"] == "conn-gw"

        for tok, cid in ((pend_tok, "c-p"), (susp_tok, "c-s"), (unreg_tok, "c-u")):
            r403 = ws_connect.handler(
                {
                    "requestContext": {"apiId": "api-gateway", "connectionId": cid},
                    "queryStringParameters": {"token": tok},
                }
            )
            assert r403["statusCode"] == 403

        r401 = ws_connect.handler(
            {
                "requestContext": {"apiId": "api-agents", "connectionId": "c-bad"},
                "queryStringParameters": {},
            }
        )
        assert r401["statusCode"] == 401

    # Verify raw JWT strings NEVER appear in any log record
    logs_text = "\n".join(rec.getMessage() for rec in caplog.records)
    for secret_tok in (admin_tok, gw_tok, pend_tok, susp_tok, unreg_tok):
        assert secret_tok not in logs_text


# ---------------------------------------------------------------------------
# $disconnect
# ---------------------------------------------------------------------------
def test_ws_disconnect_conditional_and_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    ws_table = FakeDynamoTable(
        "connection_id",
        items=[
            {"connection_id": "conn-old", "channel": "gateway", "gateway_id": "GW_1"},
            {"connection_id": "conn-cur", "channel": "gateway", "gateway_id": "GW_1"},
        ],
    )
    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            {
                "gateway_id": "GW_1",
                "gateway_status": "active",
                "online": True,
                "connection_state": "online",
                "connection_id": "conn-cur",
            }
        ],
    )
    monkeypatch.setattr(ws_disconnect, "_get_ws_table", lambda: ws_table)
    monkeypatch.setattr(ws_disconnect, "_get_gateways_table", lambda: gw_table)

    # Stale old socket disconnecting must NOT mark freshly reconnected GW offline
    r_old = ws_disconnect.handler({"requestContext": {"connectionId": "conn-old"}})
    assert r_old["statusCode"] == 200
    assert "conn-old" not in ws_table.items
    assert gw_table.items["GW_1"]["online"] is True
    assert gw_table.items["GW_1"]["connection_id"] == "conn-cur"

    # Current socket disconnecting marks GW offline and removes connection_id
    r_cur = ws_disconnect.handler({"requestContext": {"connectionId": "conn-cur"}})
    assert r_cur["statusCode"] == 200
    assert gw_table.items["GW_1"]["online"] is False
    assert gw_table.items["GW_1"]["connection_state"] == "offline"
    assert "connection_id" not in gw_table.items["GW_1"]

    # Missing connection is idempotent 200
    assert ws_disconnect.handler({"requestContext": {"connectionId": "conn-gone"}})["statusCode"] == 200


# ---------------------------------------------------------------------------
# ping & $default
# ---------------------------------------------------------------------------
def test_ws_ping_refreshes_ttl_validates_battery_and_kicks_suspended(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixed_now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
    ws_table = FakeDynamoTable(
        "connection_id",
        items=[
            {"connection_id": "conn-ok", "channel": "gateway", "gateway_id": "GW_OK"},
            {"connection_id": "conn-susp", "channel": "gateway", "gateway_id": "GW_SUSP"},
        ],
    )
    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            {"gateway_id": "GW_OK", "gateway_status": "active", "online": True},
            {"gateway_id": "GW_SUSP", "gateway_status": "suspended", "online": True},
        ],
    )
    mgmt = MagicMock()
    monkeypatch.setattr(ws_ping, "_get_ws_table", lambda: ws_table)
    monkeypatch.setattr(ws_ping, "_get_gateways_table", lambda: gw_table)
    monkeypatch.setattr(ws_ping, "_get_mgmt_client", lambda endpoint: mgmt)
    monkeypatch.setattr(ws_ping, "utc_now", lambda: fixed_now)

    # $default returns 400
    r_def = ws_ping.handler({"requestContext": {"routeKey": "$default", "connectionId": "conn-ok"}})
    assert r_def["statusCode"] == 400

    # Valid ping refreshes TTL and telemetry
    r_ok = ws_ping.handler(
        {
            "requestContext": {"routeKey": "ping", "connectionId": "conn-ok"},
            "body": json.dumps({"action": "ping", "battery_pct": 88, "network_type": "4G", "signal_dbm": -75}),
        }
    )
    assert r_ok["statusCode"] == 200
    pong = json.loads(r_ok["body"])
    assert pong["type"] == "pong"
    assert pong["ttl_seconds"] == 900
    assert ws_table.items["conn-ok"]["expires_at"] == int(fixed_now.timestamp()) + 900
    assert gw_table.items["GW_OK"]["battery_pct"] == 88
    assert gw_table.items["GW_OK"]["network_type"] == "4G"

    # Out-of-range battery rejected (400)
    r_bad = ws_ping.handler(
        {
            "requestContext": {"routeKey": "ping", "connectionId": "conn-ok"},
            "body": json.dumps({"action": "ping", "battery_pct": 150}),
        }
    )
    assert r_bad["statusCode"] == 400

    # Suspended gateway kicked immediately
    r_kick = ws_ping.handler(
        {
            "requestContext": {"routeKey": "ping", "connectionId": "conn-susp"},
            "body": json.dumps({"action": "ping", "battery_pct": 50}),
        }
    )
    assert r_kick["statusCode"] == 403
    assert "conn-susp" not in ws_table.items
    mgmt.delete_connection.assert_called_once_with(ConnectionId="conn-susp")


# ---------------------------------------------------------------------------
# outbox_ack (REST + WS)
# ---------------------------------------------------------------------------
def test_outbox_ack_victim_purge_provider_preserve_fail_and_idempotency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_table = FakeDynamoTable(
        "connection_id",
        items=[
            {"connection_id": "conn-gw1", "channel": "gateway", "gateway_id": "GW_1"},
        ],
    )
    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            {
                "gateway_id": "GW_1",
                "uid": "vol-1",
                "gateway_status": "active",
                "outbound_count": Decimal("2"),
                "failed_count": Decimal("1"),
            },
            {
                "gateway_id": "GW_2",
                "uid": "vol-2",
                "gateway_status": "active",
                "outbound_count": Decimal("0"),
                "failed_count": Decimal("0"),
            },
        ],
    )
    outbox_table = FakeDynamoTable(
        "outbox_id",
        items=[
            {
                "outbox_id": "OUT_VICTIM",
                "gateway_id": "GW_1",
                "frame_type": "C",
                "recipient_type": "victim",
                "run_id": "run_VICTIM",
                "status": "queued",
            },
            {
                "outbox_id": "OUT_PROV",
                "gateway_id": "GW_1",
                "frame_type": "A",
                "recipient_type": "provider",
                "run_id": "run_PROV",
                "status": "queued",
            },
            {
                "outbox_id": "OUT_FAIL",
                "gateway_id": "GW_1",
                "frame_type": "C",
                "recipient_type": "victim",
                "run_id": "run_FAIL",
                "status": "queued",
            },
        ],
    )
    reply_table = FakeDynamoTable(
        "run_id",
        items=[
            {"run_id": "run_VICTIM", "cipher_phone": "enc1"},
            {"run_id": "run_PROV", "cipher_phone": "enc2"},
            {"run_id": "run_FAIL", "cipher_phone": "enc3"},
        ],
    )
    monkeypatch.setattr(outbox_ack, "_get_ws_table", lambda: ws_table)
    monkeypatch.setattr(outbox_ack, "_get_gateways_table", lambda: gw_table)
    monkeypatch.setattr(outbox_ack, "_get_outbox_table", lambda: outbox_table)
    monkeypatch.setattr(outbox_ack, "_get_reply_routes_table", lambda: reply_table)

    def _rest_event(sub: str, oid: str, body: dict[str, Any]) -> dict[str, Any]:
        return {
            "pathParameters": {"id": oid},
            "body": json.dumps(body),
            "requestContext": {
                "requestId": "r1",
                "authorizer": {
                    "jwt": {"claims": {"sub": sub, "cognito:groups": "[volunteer_gw]"}}
                },
            },
        }

    # Missing outbox_id -> 404
    assert outbox_ack.handler(_rest_event("vol-1", "OUT_NONE", {"status": "delivered"}))["statusCode"] == 404

    # Wrong gateway -> 403
    assert outbox_ack.handler(_rest_event("vol-2", "OUT_VICTIM", {"status": "delivered"}))["statusCode"] == 403

    # Confirmed victim C| ACK via REST -> increments outbound_count + purges sms_reply_routes
    r_vic = outbox_ack.handler(_rest_event("vol-1", "OUT_VICTIM", {"status": "delivered"}))
    assert r_vic["statusCode"] == 200
    assert gw_table.items["GW_1"]["outbound_count"] == 3
    assert "run_VICTIM" not in reply_table.items
    assert "run_VICTIM" in reply_table.deleted_keys

    # Duplicate ACK on already-delivered item -> 200 without double-incrementing
    r_dup = outbox_ack.handler(_rest_event("vol-1", "OUT_VICTIM", {"status": "delivered"}))
    assert r_dup["statusCode"] == 200
    assert gw_table.items["GW_1"]["outbound_count"] == 3

    # Confirmed provider A| ACK via WS -> increments outbound_count, preserves sms_reply_routes
    r_prov = outbox_ack.handler(
        {
            "requestContext": {"connectionId": "conn-gw1", "routeKey": "outbox_ack"},
            "body": json.dumps({"action": "outbox_ack", "outbox_id": "OUT_PROV", "status": "sent"}),
        }
    )
    assert r_prov["statusCode"] == 200
    assert gw_table.items["GW_1"]["outbound_count"] == 4
    assert "run_PROV" in reply_table.items

    # Failed victim C| ACK via WS -> increments failed_count, preserves sms_reply_routes for failover
    r_fail = outbox_ack.handler(
        {
            "requestContext": {"connectionId": "conn-gw1", "routeKey": "outbox_ack"},
            "body": json.dumps(
                {
                    "action": "outbox_ack",
                    "outbox_id": "OUT_FAIL",
                    "status": "failed",
                    "error_code": "NO_SIGNAL",
                }
            ),
        }
    )
    assert r_fail["statusCode"] == 200
    assert gw_table.items["GW_1"]["failed_count"] == 2
    assert "run_FAIL" in reply_table.items
