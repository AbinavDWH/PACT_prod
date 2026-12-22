"""Offline unit tests for ABI-09 requests, offers, and taxonomy bitfield helper."""

from __future__ import annotations

import json
import re
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVICE_ROOT.parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from handlers import offers_api, requests_api  # noqa: E402
from lib import taxonomy  # noqa: E402


class FakeDynamoTable:
    def __init__(self, key_name: str, items: list[dict[str, Any]] | None = None) -> None:
        self.key_name = key_name
        self.items: dict[str, dict[str, Any]] = {}
        for item in items or []:
            self.items[str(item[key_name])] = dict(item)

    def get_item(self, Key: dict[str, Any]) -> dict[str, Any]:
        item = self.items.get(str(Key[self.key_name]))
        return {"Item": dict(item)} if item is not None else {}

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
        matched.sort(key=lambda x: str(x.get("created_at") or ""), reverse=not ScanIndexForward)
        return {"Items": matched[:Limit] if Limit else matched}

    def update_item(
        self,
        Key: dict[str, Any],
        UpdateExpression: str,
        ExpressionAttributeValues: dict[str, Any] | None = None,
        ExpressionAttributeNames: dict[str, str] | None = None,
        ReturnValues: str = "NONE",
    ) -> dict[str, Any]:
        pk = str(Key[self.key_name])
        item = dict(self.items.get(pk) or {self.key_name: pk})
        names = ExpressionAttributeNames or {}
        vals = ExpressionAttributeValues or {}
        expr = UpdateExpression.strip()
        assert expr.startswith("SET ")
        for clause in re.split(r",(?![^(]*\))", expr[4:]):
            lhs, rhs = [p.strip() for p in clause.split("=", 1)]
            attr = names.get(lhs, lhs)
            if rhs.startswith("if_not_exists("):
                _, default_ref = [x.strip() for x in rhs[len("if_not_exists(") : -1].split(",")]
                if attr not in item:
                    item[attr] = vals[default_ref]
            else:
                item[attr] = vals[rhs]
        self.items[pk] = item
        return {"Attributes": dict(item)} if ReturnValues == "ALL_NEW" else {}


def _auth_event(
    *,
    method: str = "GET",
    sub: str = "u1",
    groups: str = "[admin]",
    org_id: str | None = None,
    query: dict[str, str] | None = None,
    path: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    claims: dict[str, Any] = {"sub": sub, "cognito:groups": groups, "token_use": "id"}
    if org_id:
        claims["custom:org_id"] = org_id
    ev: dict[str, Any] = {
        "requestContext": {
            "requestId": "r1",
            "http": {"method": method},
            "authorizer": {"jwt": {"claims": claims}},
        }
    }
    if query:
        ev["queryStringParameters"] = query
    if path:
        ev["pathParameters"] = path
    if body is not None:
        ev["body"] = json.dumps(body)
    return ev


def test_taxonomy_fallback_matches_shared_taxonomy_json() -> None:
    shared_tax = json.loads((REPO_ROOT / "shared" / "taxonomy.json").read_text(encoding="utf-8"))
    expected_bits = {r["code"]: r["bit"] for r in shared_tax["resources"]}
    expected_keys = {r["key"]: r["code"] for r in shared_tax["resources"]}
    expected_statuses = {s["code"]: s["key"] for s in shared_tax["statuses"]}

    assert taxonomy._FALLBACK_RESOURCE_BITS == expected_bits
    assert taxonomy._FALLBACK_RESOURCE_KEY_TO_CODE == expected_keys
    assert taxonomy._FALLBACK_STATUS_CODE_TO_KEY == expected_statuses

    # Compute bitfield for W (bit 1), M (bit 2), V (bit 7), F=0 (not set)
    bf = taxonomy.compute_resource_bitfield({"W": 10, "medical_kits": 2, "V": 1, "F": 0})
    assert bf == ((1 << 1) | (1 << 2) | (1 << 7))
    assert taxonomy.bitfield_to_base36(bf) == "03Q"

    with pytest.raises(ValueError, match="Unknown resource"):
        taxonomy.compute_resource_bitfield({"Z": 5})
    with pytest.raises(ValueError, match="Negative"):
        taxonomy.compute_resource_bitfield({"W": -1})


def test_requests_list_and_by_org_scoping_and_privacy(monkeypatch: pytest.MonkeyPatch) -> None:
    req_table = FakeDynamoTable(
        "request_id",
        items=[
            {
                "request_id": "REQ_1",
                "uid": "VIC_1",
                "org_id": "NGO_A",
                "sender_phone": "+919840012345",
                "sender_hash": "a" * 64,
                "situation": "flood",
                "urgency": "critical",
                "status": "still_waiting",
                "lat": Decimal("13.08274"),
                "lon": Decimal("80.27076"),
                "exact_lat": Decimal("13.08274"),
                "exact_lon": Decimal("80.27076"),
                "created_at": "2026-12-22T10:00:00.000Z",
            },
            {
                "request_id": "REQ_2",
                "uid": "VIC_2",
                "org_id": "NGO_B",
                "sender_hash": "b" * 64,
                "situation": "fire",
                "urgency": "high",
                "status": "assigned",
                "lat": Decimal("23.25991"),
                "lon": Decimal("77.41263"),
                "created_at": "2026-12-22T11:00:00.000Z",
            },
        ],
    )
    matches_table = FakeDynamoTable(
        "match_id",
        items=[
            {
                "match_id": "M_1",
                "uid": "VIC_1",
                "provider_id": "NGO_A",
                "status": "in_transit",
                "status_code": "2",
                "status_seq": Decimal("3"),
                "created_at": "2026-12-22T10:05:00.000Z",
            }
        ],
    )
    monkeypatch.setattr(requests_api, "_get_requests_table", lambda: req_table)
    monkeypatch.setattr(requests_api, "_get_matches_table", lambda: matches_table)

    # field/provider denied on GET /requests
    for role in ("field", "provider"):
        assert requests_api.handler(_auth_event(groups=f"[{role}]"))["statusCode"] == 403

    # dispatcher sees masked records with zero raw phone
    r_all = requests_api.handler(_auth_event(groups="[dispatcher]", query={"urgency": "critical"}))
    assert r_all["statusCode"] == 200
    items = json.loads(r_all["body"])["items"]
    assert len(items) == 1
    assert items[0]["geo_masked"] is True
    assert items[0]["lat"] == 13.08
    assert items[0]["lon"] == 80.27
    assert "sender_phone" not in items[0]
    assert "exact_lat" not in items[0]

    # provider cross-org rejected (403)
    assert (
        requests_api.handler(
            _auth_event(groups="[provider]", org_id="NGO_A", path={"org": "NGO_B"})
        )["statusCode"]
        == 403
    )

    # provider own-org enriched with canonical status/status_code/status_seq (not delivery_status)
    r_org = requests_api.handler(
        _auth_event(groups="[provider]", org_id="NGO_A", path={"org": "NGO_A"})
    )
    assert r_org["statusCode"] == 200
    org_items = json.loads(r_org["body"])["items"]
    assert len(org_items) == 1
    assert org_items[0]["match"] == {
        "match_id": "M_1",
        "provider_id": "NGO_A",
        "status": "in_transit",
        "status_code": "2",
        "status_seq": 3,
    }
    assert "delivery_status" not in org_items[0]["match"]


def test_offers_upsert_computes_bitfield_and_enforces_org_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    offers_table = FakeDynamoTable("offer_id")
    monkeypatch.setattr(offers_api, "_get_offers_table", lambda: offers_table)

    # Provider trying to edit another org's depot -> 403
    r403 = offers_api.handler(
        _auth_event(
            method="POST",
            groups="[provider]",
            org_id="NGO_A",
            body={
                "provider_id": "NGO_B",
                "org_type": "ngo",
                "resources": [{"resource": "W", "quantity": 10}],
                "availability": "available",
            },
        )
    )
    assert r403["statusCode"] == 403

    # Negative qty & unknown key -> 400
    assert (
        offers_api.handler(
            _auth_event(
                method="POST",
                groups="[admin]",
                body={
                    "provider_id": "NGO_A",
                    "org_type": "ngo",
                    "inventory": {"W": -5},
                },
            )
        )["statusCode"]
        == 400
    )
    assert (
        offers_api.handler(
            _auth_event(
                method="POST",
                groups="[admin]",
                body={
                    "provider_id": "NGO_A",
                    "org_type": "ngo",
                    "inventory": {"UNKNOWN_KEY": 5},
                },
            )
        )["statusCode"]
        == 400
    )

    # Invalid provider_id (not CompactId) -> 400
    assert (
        offers_api.handler(
            _auth_event(
                method="POST",
                groups="[admin]",
                body={
                    "provider_id": "ngo-lowercase!",
                    "org_type": "ngo",
                    "resources": [{"resource": "W", "quantity": 10}],
                    "availability": "available",
                },
            )
        )["statusCode"]
        == 400
    )

    # Happy path creates offer with exact computed resource_bitfield + stores phone_e164
    r201 = offers_api.handler(
        _auth_event(
            method="POST",
            groups="[provider]",
            org_id="NGO_A",
            body={
                "offer_id": "OFF_1",
                "provider_id": "NGO_A",
                "phone_e164": "+91 (98400)-12345",
                "org_type": "ngo",
                "inventory": {"F": 20, "W": 50, "D": 1},
                "lat": 13.08,
                "lon": 80.27,
                "radius_km": 25,
                "availability": "available",
            },
        )
    )
    assert r201["statusCode"] == 201
    created = json.loads(r201["body"])
    expected_bf = (1 << 0) | (1 << 1) | (1 << 10)
    assert created["resource_bitfield"] == expected_bf
    assert created["resource_bitfield_code"] == taxonomy.bitfield_to_base36(expected_bf)
    assert "phone_e164" not in created
    # Stored normalized in DynamoDB for commit_fn / intake_fn
    assert offers_table.items["OFF_1"]["phone_e164"] == "+919840012345"

    # GET /offers strictly strips phone_e164
    r_get = offers_api.handler(_auth_event(method="GET", groups="[admin]"))
    assert r_get["statusCode"] == 200
    listed = json.loads(r_get["body"])["items"]
    assert len(listed) == 1
    assert "phone_e164" not in listed[0]

    # Update preserves original created_at (200 OK)
    orig_created = created["created_at"]
    r200 = offers_api.handler(
        _auth_event(
            method="POST",
            groups="[admin]",
            body={
                "offer_id": "OFF_1",
                "provider_id": "NGO_A",
                "org_type": "ngo",
                "resources": [{"resource": "W", "quantity": 100}],
                "availability": "limited",
            },
        )
    )
    assert r200["statusCode"] == 200
    updated = json.loads(r200["body"])
    assert updated["created_at"] == orig_created
    assert updated["resource_bitfield"] == (1 << 1)
