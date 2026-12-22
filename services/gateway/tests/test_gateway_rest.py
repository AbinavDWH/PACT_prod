"""Offline unit tests for ABI-06 volunteer gateway REST API handlers."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from handlers import gateway_active, gateway_admin_status, gateway_me, gateway_register  # noqa: E402
from lib.privacy_projection import clear_hmac_cache  # noqa: E402


class FakeDynamoTable:
    """In-memory DynamoDB Table stand-in supporting get/put/update/query."""

    def __init__(self, key_name: str, items: list[dict[str, Any]] | None = None) -> None:
        self.key_name = key_name
        self.items: dict[str, dict[str, Any]] = {}
        for item in items or []:
            self.items[str(item[key_name])] = dict(item)

    def get_item(self, Key: dict[str, Any]) -> dict[str, Any]:
        pk = str(Key[self.key_name])
        item = self.items.get(pk)
        return {"Item": dict(item)} if item is not None else {}

    def put_item(
        self,
        Item: dict[str, Any],
        ConditionExpression: str | None = None,
    ) -> dict[str, Any]:
        pk = str(Item[self.key_name])
        if ConditionExpression == f"attribute_not_exists({self.key_name})" and pk in self.items:
            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Exists"}},
                "PutItem",
            )
        self.items[pk] = dict(Item)
        return {}

    def update_item(
        self,
        Key: dict[str, Any],
        UpdateExpression: str,
        ConditionExpression: str | None = None,
        ExpressionAttributeNames: dict[str, str] | None = None,
        ExpressionAttributeValues: dict[str, Any] | None = None,
        ReturnValues: str = "NONE",
    ) -> dict[str, Any]:
        pk = str(Key[self.key_name])
        if ConditionExpression == f"attribute_exists({self.key_name})" and pk not in self.items:
            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Missing"}},
                "UpdateItem",
            )
        item = dict(self.items[pk])
        names = ExpressionAttributeNames or {}
        values = ExpressionAttributeValues or {}
        expr = UpdateExpression.strip()
        assert expr.startswith("SET ")
        for clause in expr[4:].split(","):
            lhs, rhs = [p.strip() for p in clause.split("=", 1)]
            attr = names.get(lhs, lhs)
            item[attr] = values[rhs]
        self.items[pk] = item
        if ReturnValues == "ALL_NEW":
            return {"Attributes": dict(item)}
        return {}

    def query(
        self,
        IndexName: str | None = None,
        KeyConditionExpression: Any = None,
        Limit: int | None = None,
        ScanIndexForward: bool = True,
        ExclusiveStartKey: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        expr = KeyConditionExpression.get_expression()
        attr = expr["values"][0].name
        expected = expr["values"][1]
        matched = [dict(i) for i in self.items.values() if i.get(attr) == expected]
        if IndexName == "gateway-status-index":
            matched.sort(key=lambda x: str(x.get("last_ping_at") or ""), reverse=not ScanIndexForward)
        if Limit is not None:
            matched = matched[:Limit]
        return {"Items": matched}


class FakeSsmClient:
    def __init__(self, value: str = "test-hmac-secret-key") -> None:
        self.value = value
        self.calls = 0

    def get_parameter(self, Name: str, WithDecryption: bool = True) -> dict[str, Any]:
        self.calls += 1
        return {"Parameter": {"Value": self.value}}


def _auth_event(
    *,
    sub: str = "user-sub-1",
    groups: str | list[str] = "[volunteer_gw]",
    body: dict[str, Any] | str | None = None,
    query: dict[str, str] | None = None,
    path: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "requestContext": {
            "requestId": "req-test-1",
            "authorizer": {
                "jwt": {
                    "claims": {
                        "sub": sub,
                        "email": f"{sub}@example.org",
                        "cognito:groups": groups,
                        "token_use": "id",
                    }
                }
            },
        }
    }
    if body is not None:
        event["body"] = body if isinstance(body, str) else json.dumps(body)
    if query is not None:
        event["queryStringParameters"] = query
    if path is not None:
        event["pathParameters"] = path
    if headers is not None:
        event["headers"] = headers
    return event


@pytest.fixture(autouse=True)
def _env_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_hmac_cache()
    monkeypatch.setenv("GATEWAYS_TABLE", "pact-v2-gateways-staging")
    monkeypatch.setenv("ADMIN_ACTIONS_TABLE", "pact-v2-admin-actions-staging")
    monkeypatch.setenv("HMAC_SECRET_PARAM_PATH", "/pact-v2/staging/HMAC_SECRET")
    monkeypatch.setenv("GATEWAY_STALE_SECONDS", "900")
    yield
    clear_hmac_cache()


# ---------------------------------------------------------------------------
# POST /api/v1/gateways/register
# ---------------------------------------------------------------------------
def test_register_happy_path_ignores_client_status_and_forces_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gw_table = FakeDynamoTable("gateway_id")
    ssm = FakeSsmClient("secret-1")
    monkeypatch.setattr(gateway_register, "_get_table", lambda: gw_table)
    monkeypatch.setattr(
        gateway_register,
        "get_hmac_secret",
        lambda param_name=None, ssm_client=None: ssm.get_parameter("/pact-v2/staging/HMAC_SECRET")["Parameter"]["Value"],
    )

    event = _auth_event(
        sub="gw-owner-1",
        groups="[volunteer_gw]",
        body={
            "phone_e164": "+91 (98400)-12345",
            "region": "tamil_nadu",
            "carrier": "Jio",
            "device_label": "Moto G Chennai",
            "battery_pct": 87,
            # Attempted privilege escalation / spoofing must be ignored:
            "gateway_status": "active",
            "status": "active",
            "online": True,
            "connection_state": "online",
            "outbound_count": 999,
        },
    )
    resp = gateway_register.handler(event)
    assert resp["statusCode"] == 201
    body = json.loads(resp["body"])
    assert body["gateway_status"] == "pending"
    assert body["connection_state"] == "offline"
    assert body["phone_e164"] == "+919840012345"
    assert body["region"] == "tamil_nadu"
    assert body["carrier"] == "Jio"
    assert body["battery_pct"] == 87
    assert body["outbound_count"] == 0
    assert body["last_ping_at"] is None
    assert "phone_hash" not in body

    stored = gw_table.items[body["gateway_id"]]
    assert stored["gateway_status"] == "pending"
    assert stored["online"] is False
    assert stored["outbound_count"] == 0
    assert "last_ping_at" not in stored  # sparse GSI sort key
    assert len(stored["phone_hash"]) == 64


def test_register_invalid_phone_and_bad_json(monkeypatch: pytest.MonkeyPatch) -> None:
    gw_table = FakeDynamoTable("gateway_id")
    monkeypatch.setattr(gateway_register, "_get_table", lambda: gw_table)

    bad_phone_event = _auth_event(
        body={
            "phone_e164": "9840012345",  # missing leading '+' for E.164
            "region": "tamil_nadu",
            "device_label": "Test Phone",
        }
    )
    resp = gateway_register.handler(bad_phone_event)
    assert resp["statusCode"] == 400
    assert json.loads(resp["body"])["code"] == "BAD_REQUEST"

    bad_json_event = _auth_event(body="{not-json")
    resp2 = gateway_register.handler(bad_json_event)
    assert resp2["statusCode"] == 400
    assert json.loads(resp2["body"])["code"] == "BAD_REQUEST"

    bad_region_event = _auth_event(
        body={
            "phone_e164": "+919840012345",
            "region": "mars_base",
            "device_label": "Test Phone",
        }
    )
    resp3 = gateway_register.handler(bad_region_event)
    assert resp3["statusCode"] == 400


def test_register_duplicate_conflict_and_suspended_forbidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            {"gateway_id": "GW_ACTIVE", "uid": "u-active", "gateway_status": "active"},
            {"gateway_id": "GW_SUSP", "uid": "u-susp", "gateway_status": "suspended"},
        ],
    )
    monkeypatch.setattr(gateway_register, "_get_table", lambda: gw_table)

    dup_resp = gateway_register.handler(
        _auth_event(
            sub="u-active",
            body={
                "phone_e164": "+919840011111",
                "region": "bhopal",
                "device_label": "Duplicate",
            },
        )
    )
    assert dup_resp["statusCode"] == 409
    assert json.loads(dup_resp["body"])["code"] == "CONFLICT"

    susp_resp = gateway_register.handler(
        _auth_event(
            sub="u-susp",
            body={
                "phone_e164": "+919840022222",
                "region": "bhopal",
                "device_label": "Retry",
            },
        )
    )
    assert susp_resp["statusCode"] == 403
    assert json.loads(susp_resp["body"])["code"] == "FORBIDDEN"


# ---------------------------------------------------------------------------
# GET /api/v1/gateways/me
# ---------------------------------------------------------------------------
def test_me_unregistered_and_registered_decimal_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            {
                "gateway_id": "GW_ME_1",
                "uid": "u-reg",
                "region": "tamil_nadu",
                "phone_e164": "+919840099999",
                "phone_hash": "a" * 64,
                "carrier": "Airtel",
                "device_label": "Pixel 7",
                "gateway_status": "active",
                "connection_state": "online",
                "online": True,
                "battery_pct": Decimal("92"),
                "inbound_count": Decimal("14"),
                "outbound_count": Decimal("8"),
                "failed_count": Decimal("1"),
                "last_ping_at": "2026-12-22T09:00:00.000Z",
                "created_at": "2026-12-22T08:00:00.000Z",
                "updated_at": "2026-12-22T09:00:00.000Z",
            }
        ],
    )
    monkeypatch.setattr(gateway_me, "_get_table", lambda: gw_table)

    unreg_resp = gateway_me.handler(_auth_event(sub="u-none", groups="[field]"))
    assert unreg_resp["statusCode"] == 200
    assert json.loads(unreg_resp["body"]) == {"registered": False, "status": "unregistered"}

    reg_resp = gateway_me.handler(_auth_event(sub="u-reg", groups="[volunteer_gw]"))
    assert reg_resp["statusCode"] == 200
    body = json.loads(reg_resp["body"])
    assert body["registered"] is True
    assert body["gateway_id"] == "GW_ME_1"
    assert body["status"] == "active"
    assert body["gateway_status"] == "active"
    assert body["online"] is True
    assert body["battery_pct"] == 92
    assert body["stats"] == {"inbound_count": 14, "outbound_count": 8, "failed_count": 1}
    assert "phone_hash" not in body


# ---------------------------------------------------------------------------
# GET /api/v1/gateways/active
# ---------------------------------------------------------------------------
def test_active_filters_ranks_caps_privacy_and_etag_304(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixed_now = datetime(2026, 12, 22, 10, 0, 0, tzinfo=timezone.utc)
    fresh_recent = (fixed_now - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    fresh_older = (fixed_now - timedelta(minutes=8)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    stale_ping = (fixed_now - timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def _gw(
        gid: str,
        *,
        status: str = "active",
        online: bool = True,
        region: str = "bhopal",
        ping: str = fresh_recent,
        battery: int | Decimal | None = 50,
        outbound: int | Decimal = 10,
        failed: int | Decimal = 0,
    ) -> dict[str, Any]:
        return {
            "gateway_id": gid,
            "uid": f"secret-sub-{gid}",
            "connection_id": f"conn-{gid}",
            "phone_hash": "f" * 64,
            "reviewed_by": "admin-sub",
            "reason": "internal note",
            "phone_e164": f"+9198400000{gid[-2:]}",
            "region": region,
            "carrier": "Jio",
            "gateway_status": status,
            "connection_state": "online" if online else "offline",
            "online": online,
            "last_ping_at": ping,
            "battery_pct": battery,
            "outbound_count": outbound,
            "failed_count": failed,
        }

    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            # Excluded hosts:
            _gw("GW_90", status="pending"),
            _gw("GW_91", status="suspended"),
            _gw("GW_92", status="active", online=False),
            _gw("GW_93", status="active", ping=stale_ping),
            # Included healthy hosts (6 total -> must cap at 5):
            # 1st: region match tamil_nadu, 100% success, 90% batt
            _gw("GW_01", region="tamil_nadu", battery=Decimal("90"), outbound=Decimal("10"), failed=0),
            # 2nd: region match tamil_nadu, 50% success
            _gw("GW_02", region="tamil_nadu", battery=95, outbound=5, failed=5),
            # 3rd: non-match bhopal, 100% success, 80% batt, recent
            _gw("GW_03", region="bhopal", battery=80, outbound=8, failed=0, ping=fresh_recent),
            # 4th: non-match bhopal, 100% success, 80% batt, older
            _gw("GW_04", region="bhopal", battery=80, outbound=8, failed=0, ping=fresh_older),
            # 5th: non-match bhopal, 100% success, 60% batt
            _gw("GW_05", region="bhopal", battery=60, outbound=6, failed=0),
            # 6th: dropped by top-5 cap
            _gw("GW_06", region="bhopal", battery=None, outbound=1, failed=0),
        ],
    )
    monkeypatch.setattr(gateway_active, "_get_table", lambda: gw_table)
    monkeypatch.setattr(gateway_active, "utc_now", lambda: fixed_now)

    resp = gateway_active.handler(
        _auth_event(groups="[field]", query={"region": "tamil_nadu", "limit": "10"})
    )
    assert resp["statusCode"] == 200
    etag = resp["headers"]["ETag"]
    assert etag.startswith('"') and etag.endswith('"')
    assert resp["headers"]["Cache-Control"] == "private, max-age=60"

    body = json.loads(resp["body"])
    ids = [g["gateway_id"] for g in body["gateways"]]
    assert ids == ["GW_01", "GW_02", "GW_03", "GW_04", "GW_05"]
    assert [g["rank"] for g in body["gateways"]] == [1, 2, 3, 4, 5]
    assert body["gateways"][0]["uptime_score"] == 1.0
    assert body["gateways"][1]["uptime_score"] == 0.5
    assert body["gateways"][0]["battery_pct"] == 90

    for entry in body["gateways"]:
        for forbidden in ("uid", "user_sub", "connection_id", "phone_hash", "reviewed_by", "reason"):
            assert forbidden not in entry

    # Conditional If-None-Match (exact, weak W/, and comma-separated list) -> 304
    for inm in (etag, f"W/{etag}", f'"deadbeefdeadbeef", W/{etag}'):
        r304 = gateway_active.handler(
            _auth_event(
                groups="[dispatcher]",
                query={"region": "tamil_nadu"},
                headers={"if-none-match": inm},
            )
        )
        assert r304["statusCode"] == 304
        assert r304["body"] == ""
        assert r304["headers"]["ETag"] == etag
        assert r304["headers"]["Cache-Control"] == "private, max-age=60"


# ---------------------------------------------------------------------------
# POST /api/v1/admin/gateways/{id}/status
# ---------------------------------------------------------------------------
def test_admin_status_approve_suspend_audit_and_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gw_table = FakeDynamoTable(
        "gateway_id",
        items=[
            {
                "gateway_id": "GW_MOD_1",
                "uid": "vol-1",
                "region": "tamil_nadu",
                "phone_e164": "+919840055555",
                "device_label": "Chennai Relay",
                "gateway_status": "pending",
                "connection_state": "online",
                "online": True,
                "battery_pct": Decimal("75"),
                "inbound_count": Decimal("2"),
                "outbound_count": Decimal("1"),
                "failed_count": Decimal("0"),
                "created_at": "2026-12-22T08:00:00.000Z",
            }
        ],
    )
    audit_table = FakeDynamoTable("action_id")
    monkeypatch.setattr(gateway_admin_status, "_get_gateways_table", lambda: gw_table)
    monkeypatch.setattr(gateway_admin_status, "_get_admin_actions_table", lambda: audit_table)

    # Non-admin roles strictly forbidden (403)
    for role in ("field", "provider", "dispatcher", "volunteer_gw"):
        r403 = gateway_admin_status.handler(
            _auth_event(
                groups=f"[{role}]",
                path={"id": "GW_MOD_1"},
                body={"gateway_status": "active"},
            )
        )
        assert r403["statusCode"] == 403
        assert json.loads(r403["body"])["code"] == "FORBIDDEN"

    # Invalid status -> 400
    r400 = gateway_admin_status.handler(
        _auth_event(
            groups="[admin]",
            path={"id": "GW_MOD_1"},
            body={"gateway_status": "pending"},
        )
    )
    assert r400["statusCode"] == 400

    # Unknown gateway_id -> 404
    r404 = gateway_admin_status.handler(
        _auth_event(
            groups="[admin]",
            path={"id": "GW_MISSING"},
            body={"gateway_status": "active"},
        )
    )
    assert r404["statusCode"] == 404

    # Approve pending -> active
    r_approve = gateway_admin_status.handler(
        _auth_event(
            sub="admin-user-1",
            groups="[admin]",
            path={"id": "GW_MOD_1"},
            body={"gateway_status": "active", "reason": "Verified volunteer"},
        )
    )
    assert r_approve["statusCode"] == 200
    approved = json.loads(r_approve["body"])
    assert approved["gateway_status"] == "active"
    assert approved["reason"] == "Verified volunteer"
    assert approved["battery_pct"] == 75

    # Suspend active -> suspended (forces online=False and connection_state="offline")
    r_susp = gateway_admin_status.handler(
        _auth_event(
            sub="admin-user-2",
            groups="[admin]",
            path={"id": "GW_MOD_1"},
            body={"status": "suspended", "reason": "Abuse report"},
        )
    )
    assert r_susp["statusCode"] == 200
    suspended = json.loads(r_susp["body"])
    assert suspended["gateway_status"] == "suspended"
    assert suspended["connection_state"] == "offline"
    assert gw_table.items["GW_MOD_1"]["online"] is False
    assert gw_table.items["GW_MOD_1"]["reviewed_by"] == "admin-user-2"

    # Both actions logged to admin_actions
    assert len(audit_table.items) == 2
    entries = sorted(audit_table.items.values(), key=lambda x: x["actor_sub"])
    assert entries[0]["action_type"] == "gateway_status_change"
    assert entries[0]["previous_status"] == "pending"
    assert entries[0]["new_status"] == "active"
    assert entries[1]["previous_status"] == "active"
    assert entries[1]["new_status"] == "suspended"
    assert entries[1]["target_gateway_id"] == "GW_MOD_1"
