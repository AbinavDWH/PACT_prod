"""Offline unit tests for GET /api/v1/admin/gateways."""

from __future__ import annotations

import base64
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from handlers import gateway_admin_list  # noqa: E402


class FakeGatewaysTable:
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.rows = [dict(i) for i in items]

    def scan(
        self,
        Limit: int | None = None,
        FilterExpression: Any = None,
        ExclusiveStartKey: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rows = sorted(self.rows, key=lambda r: str(r["gateway_id"]))
        start_idx = 0
        if ExclusiveStartKey is not None:
            target = str(ExclusiveStartKey["gateway_id"])
            for idx, row in enumerate(rows):
                if str(row["gateway_id"]) == target:
                    start_idx = idx + 1
                    break
        window = rows[start_idx:]
        if Limit is not None:
            page = window[:Limit]
            has_more = len(window) > Limit
        else:
            page = window
            has_more = False
        result: dict[str, Any] = {"Items": [dict(i) for i in page]}
        if has_more and page:
            result["LastEvaluatedKey"] = {"gateway_id": str(page[-1]["gateway_id"])}
        return result

    def query(
        self,
        IndexName: str,
        KeyConditionExpression: Any,
        ScanIndexForward: bool = False,
        Limit: int | None = None,
        ExclusiveStartKey: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        assert IndexName == "gateway-status-index"
        expr = KeyConditionExpression.get_expression()
        expected_status = expr["values"][1]
        rows = [r for r in self.rows if r.get("gateway_status") == expected_status]
        rows.sort(
            key=lambda r: (str(r.get("last_ping_at") or ""), str(r["gateway_id"])),
            reverse=not ScanIndexForward,
        )
        start_idx = 0
        if ExclusiveStartKey is not None:
            target_id = str(ExclusiveStartKey["gateway_id"])
            for idx, row in enumerate(rows):
                if str(row["gateway_id"]) == target_id:
                    start_idx = idx + 1
                    break
        window = rows[start_idx:]
        if Limit is not None:
            page = window[:Limit]
            has_more = len(window) > Limit
        else:
            page = window
            has_more = False
        result: dict[str, Any] = {"Items": [dict(i) for i in page]}
        if has_more and page:
            last = page[-1]
            result["LastEvaluatedKey"] = {
                "gateway_id": str(last["gateway_id"]),
                "gateway_status": str(last["gateway_status"]),
                "last_ping_at": str(last.get("last_ping_at") or ""),
            }
        return result


def _ev(
    *,
    groups: str = "[admin]",
    query: dict[str, str] | None = None,
    authenticated: bool = True,
) -> dict[str, Any]:
    event: dict[str, Any] = {"requestContext": {"requestId": "req-gw-list"}}
    if authenticated:
        event["requestContext"]["authorizer"] = {
            "jwt": {"claims": {"sub": "adm-1", "cognito:groups": groups}}
        }
    if query is not None:
        event["queryStringParameters"] = query
    return event


def _sample_gateways() -> list[dict[str, Any]]:
    return [
        {
            "gateway_id": "GW_01",
            "uid": "USR_01",
            "region": "tamil_nadu",
            "device_label": "Relay One",
            "carrier": "Jio",
            "gateway_status": "active",
            "connection_state": "online",
            "online": True,
            "battery_pct": Decimal("88"),
            "inbound_count": Decimal("12"),
            "outbound_count": Decimal("9"),
            "failed_count": Decimal("1"),
            "last_ping_at": "2026-12-22T12:00:00.000Z",
            "created_at": "2026-12-21T08:00:00.000Z",
            "updated_at": "2026-12-22T12:00:00.000Z",
            "phone_e164": "+919840000001",
            "phone_hash": "deadbeef" * 8,
            "connection_id": "conn-secret-1",
            "token": "jwt-secret",
        },
        {
            "gateway_id": "GW_02",
            "uid": "USR_02",
            "region": "tamil_nadu",
            "device_label": "Relay Two",
            "gateway_status": "pending",
            "connection_state": "offline",
            "online": False,
            "battery_pct": Decimal("55"),
            "inbound_count": Decimal("0"),
            "outbound_count": Decimal("0"),
            "failed_count": Decimal("0"),
            "last_ping_at": None,
            "created_at": "2026-12-22T09:00:00.000Z",
            "updated_at": "2026-12-22T09:00:00.000Z",
            "phone_e164": "+919840000002",
            "phone_hash": "cafebabe" * 8,
        },
        {
            "gateway_id": "GW_03",
            "uid": "USR_03",
            "region": "bhopal",
            "device_label": "Relay Three",
            "gateway_status": "suspended",
            "connection_state": "offline",
            "online": False,
            "battery_pct": None,
            "inbound_count": Decimal("5"),
            "outbound_count": Decimal("2"),
            "failed_count": Decimal("3"),
            "last_ping_at": "2026-12-20T10:00:00.000Z",
            "reason": "High drop rate",
            "created_at": "2026-12-19T10:00:00.000Z",
            "updated_at": "2026-12-20T10:05:00.000Z",
            "phone_e164": "+919840000003",
        },
        {
            "gateway_id": "GW_04",
            "uid": "USR_04",
            "region": "bhopal",
            "device_label": "Relay Four",
            "gateway_status": "active",
            "connection_state": "offline",
            "online": False,
            "battery_pct": Decimal("40"),
            "inbound_count": Decimal("3"),
            "outbound_count": Decimal("4"),
            "failed_count": Decimal("0"),
            "last_ping_at": "2026-12-22T11:30:00.000Z",
            "created_at": "2026-12-20T08:00:00.000Z",
            "updated_at": "2026-12-22T11:30:00.000Z",
            "phone_e164": "+919840000004",
            "connection_id": "conn-stale-4",
        },
    ]


def test_admin_gateways_rbac_and_sensitive_fields_stripped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = FakeGatewaysTable(_sample_gateways())
    monkeypatch.setattr(gateway_admin_list, "_get_gateways_table", lambda: table)

    assert gateway_admin_list.handler(_ev(authenticated=False))["statusCode"] == 401

    for denied_role in ("field", "provider", "volunteer_gw"):
        resp = gateway_admin_list.handler(_ev(groups=f"[{denied_role}]"))
        assert resp["statusCode"] == 403

    for allowed_role in ("admin", "dispatcher"):
        resp = gateway_admin_list.handler(_ev(groups=f"[{allowed_role}]"))
        assert resp["statusCode"] == 200
        body = json.loads(resp["body"])
        assert body["count"] == 4
        assert len(body["items"]) == 4
        assert body["next_cursor"] is None
        for item in body["items"]:
            assert "phone_e164" not in item
            assert "phone_hash" not in item
            assert "connection_id" not in item
            assert "token" not in item
            assert "+91" not in json.dumps(item)


def test_admin_gateways_status_filters_and_aliases(monkeypatch: pytest.MonkeyPatch) -> None:
    table = FakeGatewaysTable(_sample_gateways())
    monkeypatch.setattr(gateway_admin_list, "_get_gateways_table", lambda: table)

    r_pending = gateway_admin_list.handler(_ev(query={"status": "pending"}))
    assert r_pending["statusCode"] == 200
    assert [i["gateway_id"] for i in json.loads(r_pending["body"])["items"]] == ["GW_02"]

    r_approved = gateway_admin_list.handler(_ev(query={"status": "approved"}))
    assert r_approved["statusCode"] == 200
    assert [i["gateway_id"] for i in json.loads(r_approved["body"])["items"]] == ["GW_01", "GW_04"]

    r_active = gateway_admin_list.handler(_ev(query={"status": "active"}))
    assert r_active["statusCode"] == 200
    assert [i["gateway_id"] for i in json.loads(r_active["body"])["items"]] == ["GW_01", "GW_04"]

    r_suspended = gateway_admin_list.handler(_ev(query={"status": "suspended"}))
    assert r_suspended["statusCode"] == 200
    assert [i["gateway_id"] for i in json.loads(r_suspended["body"])["items"]] == ["GW_03"]

    r_offline = gateway_admin_list.handler(_ev(query={"status": "offline"}))
    assert r_offline["statusCode"] == 200
    assert [i["gateway_id"] for i in json.loads(r_offline["body"])["items"]] == [
        "GW_02",
        "GW_03",
        "GW_04",
    ]

    assert gateway_admin_list.handler(_ev(query={"status": "bogus"}))["statusCode"] == 400


def test_admin_gateways_pagination_and_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    table = FakeGatewaysTable(_sample_gateways())
    monkeypatch.setattr(gateway_admin_list, "_get_gateways_table", lambda: table)

    seen_ids: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        query = {"limit": "2"}
        if cursor:
            query["cursor"] = cursor
        resp = gateway_admin_list.handler(_ev(query=query))
        assert resp["statusCode"] == 200
        body = json.loads(resp["body"])
        seen_ids.extend(i["gateway_id"] for i in body["items"])
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert pages == 2
    assert seen_ids == ["GW_01", "GW_02", "GW_03", "GW_04"]
    assert len(set(seen_ids)) == 4

    # Invalid limits
    for bad_limit in ("0", "-1", "201", "abc"):
        assert gateway_admin_list.handler(_ev(query={"limit": bad_limit}))["statusCode"] == 400

    # Malformed cursors
    bad_empty = base64.urlsafe_b64encode(b"{}").decode("ascii").rstrip("=")
    assert gateway_admin_list.handler(_ev(query={"cursor": "not-json!!!"}))["statusCode"] == 400
    assert gateway_admin_list.handler(_ev(query={"cursor": bad_empty}))["statusCode"] == 400

    # Cursor status mismatch
    p1 = json.loads(
        gateway_admin_list.handler(_ev(query={"status": "active", "limit": "1"}))["body"]
    )
    assert p1["next_cursor"] is not None
    mismatch = gateway_admin_list.handler(
        _ev(query={"status": "suspended", "cursor": p1["next_cursor"]})
    )
    assert mismatch["statusCode"] == 400

    # Offline filter pagination returns disjoint pages with no empty trailing page
    off_p1 = json.loads(
        gateway_admin_list.handler(_ev(query={"status": "offline", "limit": "2"}))["body"]
    )
    assert [i["gateway_id"] for i in off_p1["items"]] == ["GW_02", "GW_03"]
    assert off_p1["next_cursor"] is not None
    off_p2 = json.loads(
        gateway_admin_list.handler(
            _ev(query={"status": "offline", "limit": "2", "cursor": off_p1["next_cursor"]})
        )["body"]
    )
    assert [i["gateway_id"] for i in off_p2["items"]] == ["GW_04"]
    assert off_p2["next_cursor"] is None
