"""Offline unit tests for ABI-09 matches list, two-party reveal, and status updates."""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from handlers import matches_api  # noqa: E402


class FakeDynamoTable:
    def __init__(self, key_name: str, items: list[dict[str, Any]] | None = None) -> None:
        self.key_name = key_name
        self.items: dict[str, dict[str, Any]] = {}
        for item in items or []:
            self.items[str(item[key_name])] = dict(item)

    def get_item(self, Key: dict[str, Any]) -> dict[str, Any]:
        item = self.items.get(str(Key[self.key_name]))
        return {"Item": dict(item)} if item is not None else {}

    def put_item(self, Item: dict[str, Any]) -> dict[str, Any]:
        self.items[str(Item[self.key_name])] = dict(Item)
        return {}

    def scan(self, Limit: int | None = None) -> dict[str, Any]:
        vals = [dict(i) for i in self.items.values()]
        return {"Items": vals[:Limit] if Limit else vals}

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
        old = dict(self.items.get(pk) or {})
        names = ExpressionAttributeNames or {}
        vals = ExpressionAttributeValues or {}
        if ConditionExpression and "status_seq < :seq" in ConditionExpression:
            if not old:
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
            if "status_seq" in old and int(old["status_seq"]) >= int(vals[":seq"]):
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")

        new_item = dict(old)
        expr = UpdateExpression.strip()
        assert expr.startswith("SET ")
        for clause in expr[4:].split(","):
            lhs, rhs = [p.strip() for p in clause.split("=", 1)]
            new_item[names.get(lhs, lhs)] = vals[rhs]
        self.items[pk] = new_item
        if ReturnValues == "ALL_NEW":
            return {"Attributes": dict(new_item)}
        if ReturnValues == "ALL_OLD":
            return {"Attributes": old}
        return {}


def _ev(
    *,
    raw_path: str,
    sub: str = "u1",
    groups: str = "[dispatcher]",
    org_id: str | None = None,
    path: dict[str, str] | None = None,
    query: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    claims: dict[str, Any] = {"sub": sub, "cognito:groups": groups, "token_use": "id"}
    if org_id:
        claims["custom:org_id"] = org_id
    ev: dict[str, Any] = {
        "rawPath": raw_path,
        "requestContext": {
            "requestId": "req-m",
            "authorizer": {"jwt": {"claims": claims}},
        },
    }
    if path:
        ev["pathParameters"] = path
    if query:
        ev["queryStringParameters"] = query
    if body is not None:
        ev["body"] = json.dumps(body)
    return ev


def _fixture_tables() -> tuple[FakeDynamoTable, FakeDynamoTable, FakeDynamoTable]:
    matches = FakeDynamoTable(
        "match_id",
        items=[
            {
                "match_id": "M_1",
                "request_id": "REQ_1",
                "uid": "VIC_1",
                "provider_id": "NGO_A",
                "allocations": [{"provider_id": "NGO_A", "resource": "W", "quantity": 6}],
                "status": "assigned",
                "status_code": "0",
                "status_seq": Decimal("1"),
                "revealed": False,
                "victim_phone": "+919840011111",
            },
            {
                "match_id": "M_2",
                "request_id": "REQ_2",
                "uid": "VIC_2",
                "provider_id": "NGO_B",
                "allocations": [{"provider_id": "NGO_B", "resource": "F", "quantity": 4}],
                "status": "dispatched",
                "status_code": "1",
                "status_seq": Decimal("1"),
                "revealed": False,
            },
        ],
    )
    reqs = FakeDynamoTable(
        "request_id",
        items=[
            {
                "request_id": "REQ_1",
                "situation": "flood",
                "urgency": "critical",
                "headcount_estimate": 3,
                "lat": Decimal("13.08274"),
                "lon": Decimal("80.27076"),
                "exact_lat": Decimal("13.08274"),
                "exact_lon": Decimal("80.27076"),
                "sender_phone": "+919840099999",
            },
            {
                "request_id": "REQ_2",
                "situation": "fire",
                "urgency": "high",
                "headcount_estimate": 2,
                "lat": Decimal("23.25991"),
                "lon": Decimal("77.41263"),
            },
        ],
    )
    audit = FakeDynamoTable("action_id")
    return matches, reqs, audit


def test_list_matches_scopes_provider_strictly(monkeypatch: pytest.MonkeyPatch) -> None:
    matches, reqs, audit = _fixture_tables()
    monkeypatch.setattr(matches_api, "_get_matches_table", lambda: matches)
    monkeypatch.setattr(matches_api, "_get_requests_table", lambda: reqs)
    monkeypatch.setattr(matches_api, "_get_admin_actions_table", lambda: audit)

    # Provider cannot query another provider_id
    r403 = matches_api.handler(
        _ev(raw_path="/api/v1/matches", groups="[provider]", org_id="NGO_A", query={"provider_id": "NGO_B"})
    )
    assert r403["statusCode"] == 403

    # Provider only receives own matches, masked, zero raw phone
    r_ok = matches_api.handler(
        _ev(raw_path="/api/v1/matches", groups="[provider]", org_id="NGO_A")
    )
    assert r_ok["statusCode"] == 200
    items = json.loads(r_ok["body"])["items"]
    assert [i["match_id"] for i in items] == ["M_1"]
    assert items[0]["geo_masked"] is True
    assert items[0]["lat"] == 13.08
    assert items[0]["status"] == "assigned"
    assert items[0]["status_code"] == "0"
    assert items[0]["status_seq"] == 1
    assert "victim_phone" not in items[0]
    assert "sender_phone" not in items[0]


def test_two_party_reveal_dispatcher_then_provider_and_reverse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    matches, reqs, audit = _fixture_tables()
    monkeypatch.setattr(matches_api, "_get_matches_table", lambda: matches)
    monkeypatch.setattr(matches_api, "_get_requests_table", lambda: reqs)
    monkeypatch.setattr(matches_api, "_get_admin_actions_table", lambda: audit)

    # Missing match -> 404
    assert (
        matches_api.handler(
            _ev(raw_path="/api/v1/matches/NOPE/reveal", groups="[dispatcher]", path={"id": "NOPE"})
        )["statusCode"]
        == 404
    )

    # Unauthorized roles / unallocated provider -> 403
    for role, org in (("field", None), ("volunteer_gw", None), ("provider", "NGO_B")):
        assert (
            matches_api.handler(
                _ev(raw_path="/api/v1/matches/M_1/reveal", groups=f"[{role}]", org_id=org, path={"id": "M_1"})
            )["statusCode"]
            == 403
        )

    # Step 1: dispatcher alone approves -> still masked, awaiting_party == "provider"
    r1 = matches_api.handler(
        _ev(raw_path="/api/v1/matches/M_1/reveal", sub="disp-1", groups="[dispatcher]", path={"id": "M_1"})
    )
    assert r1["statusCode"] == 200
    b1 = json.loads(r1["body"])
    assert b1["geo_masked"] is True
    assert b1["lat"] == 13.08
    assert b1["awaiting_party"] == "provider"
    assert matches.items["M_1"]["revealed"] is False
    assert "victim_phone" not in b1

    # Step 2: allocated provider approves -> revealed flips True, exact coords returned, phone STILL stripped
    r2 = matches_api.handler(
        _ev(raw_path="/api/v1/matches/M_1/reveal", sub="prov-1", groups="[provider]", org_id="NGO_A", path={"id": "M_1"})
    )
    assert r2["statusCode"] == 200
    b2 = json.loads(r2["body"])
    assert b2["geo_masked"] is False
    assert b2["lat"] == 13.08274
    assert b2["lon"] == 80.27076
    assert b2["exact_location"]["lat"] == 13.08274
    assert "victim_phone" not in b2
    assert "sender_phone" not in b2
    assert len(audit.items) == 2

    # Idempotent repeat after reveal -> 200 without extra audit error
    r3 = matches_api.handler(
        _ev(raw_path="/api/v1/matches/M_1/reveal", sub="disp-1", groups="[dispatcher]", path={"id": "M_1"})
    )
    assert r3["statusCode"] == 200
    assert json.loads(r3["body"])["geo_masked"] is False

    # Reverse order on M_2: provider first, then dispatcher
    rp = matches_api.handler(
        _ev(raw_path="/api/v1/matches/M_2/reveal", sub="prov-2", groups="[provider]", org_id="NGO_B", path={"id": "M_2"})
    )
    assert json.loads(rp["body"])["awaiting_party"] == "dispatcher"
    assert json.loads(rp["body"])["geo_masked"] is True
    rd = matches_api.handler(
        _ev(raw_path="/api/v1/matches/M_2/reveal", sub="adm-1", groups="[admin]", path={"id": "M_2"})
    )
    assert json.loads(rd["body"])["geo_masked"] is False


def test_match_status_update_monotonic_seq(monkeypatch: pytest.MonkeyPatch) -> None:
    matches, reqs, audit = _fixture_tables()
    monkeypatch.setattr(matches_api, "_get_matches_table", lambda: matches)
    monkeypatch.setattr(matches_api, "_get_requests_table", lambda: reqs)
    monkeypatch.setattr(matches_api, "_get_admin_actions_table", lambda: audit)

    # Stale seq -> 409
    r409 = matches_api.handler(
        _ev(
            raw_path="/api/v1/matches/M_1/status",
            groups="[provider]",
            org_id="NGO_A",
            path={"id": "M_1"},
            body={"seq": 1, "source": "web", "status": "in_transit"},
        )
    )
    assert r409["statusCode"] == 409

    # Valid forward seq -> 200
    r200 = matches_api.handler(
        _ev(
            raw_path="/api/v1/matches/M_1/status",
            groups="[provider]",
            org_id="NGO_A",
            path={"id": "M_1"},
            body={"seq": 2, "source": "web", "status": "in_transit"},
        )
    )
    assert r200["statusCode"] == 200
    out = json.loads(r200["body"])
    assert out["status"] == "in_transit"
    assert out["status_code"] == "2"
    assert out["previous_status"] == "assigned"
    assert out["seq"] == 2


def test_new_match_omits_status_seq_and_accepts_first_update_seq_1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    matches = FakeDynamoTable(
        "match_id",
        items=[
            {
                "match_id": "M_NEW",
                "request_id": "REQ_1",
                "uid": "VIC_1",
                "provider_id": "NGO_A",
                "allocations": [{"provider_id": "NGO_A", "resource": "W", "quantity": 6}],
                "status": "assigned",
                "status_code": "0",
                # No status_seq yet (matches commit_fn.py)
                "revealed": False,
            }
        ],
    )
    reqs = FakeDynamoTable(
        "request_id",
        items=[{"request_id": "REQ_1", "lat": Decimal("13.08"), "lon": Decimal("80.27")}],
    )
    monkeypatch.setattr(matches_api, "_get_matches_table", lambda: matches)
    monkeypatch.setattr(matches_api, "_get_requests_table", lambda: reqs)

    r_list = matches_api.handler(_ev(raw_path="/api/v1/matches", groups="[admin]"))
    assert r_list["statusCode"] == 200
    item = json.loads(r_list["body"])["items"][0]
    assert "status_seq" not in item

    r_first = matches_api.handler(
        _ev(
            raw_path="/api/v1/matches/M_NEW/status",
            groups="[provider]",
            org_id="NGO_A",
            path={"id": "M_NEW"},
            body={"seq": 1, "source": "sms", "status": "1"},
        )
    )
    assert r_first["statusCode"] == 200
    assert json.loads(r_first["body"])["seq"] == 1
    assert json.loads(r_first["body"])["status"] == "dispatched"
