"""Offline unit tests for ABI-09 events replay and A8 admin decisions APIs."""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from handlers import admin_decisions, events_api  # noqa: E402


class FakeDynamoTable:
    def __init__(self, key_name: str, items: list[dict[str, Any]] | None = None) -> None:
        self.key_name = key_name
        self.items: dict[str, dict[str, Any]] = {}
        self.all_rows: list[dict[str, Any]] = []
        for item in items or []:
            self.all_rows.append(dict(item))
            self.items[str(item[key_name])] = dict(item)

    def get_item(self, Key: dict[str, Any]) -> dict[str, Any]:
        item = self.items.get(str(Key[self.key_name]))
        return {"Item": dict(item)} if item is not None else {}

    def put_item(self, Item: dict[str, Any]) -> dict[str, Any]:
        self.items[str(Item[self.key_name])] = dict(Item)
        return {}

    def scan(self, Limit: int | None = None) -> dict[str, Any]:
        rows = [dict(i) for i in self.all_rows]
        return {"Items": rows[:Limit] if Limit else rows}

    def query(
        self,
        KeyConditionExpression: Any = None,
        ScanIndexForward: bool = True,
        Limit: int | None = None,
    ) -> dict[str, Any]:
        # Support Key("run_id").eq(x) & Key("seq").gt(y)
        rows = [dict(i) for i in self.all_rows]
        expr = KeyConditionExpression.get_expression()
        if expr["operator"] == "AND":
            for part in expr["values"]:
                sub = part.get_expression()
                attr, val = sub["values"][0].name, sub["values"][1]
                if sub["operator"] == "=":
                    rows = [r for r in rows if r.get(attr) == val]
                elif sub["operator"] == ">":
                    rows = [r for r in rows if int(r.get(attr, 0)) > int(val)]
        rows.sort(key=lambda r: int(r.get("seq", 0)), reverse=not ScanIndexForward)
        return {"Items": rows[:Limit] if Limit else rows}

    def update_item(
        self,
        Key: dict[str, Any],
        UpdateExpression: str,
        ConditionExpression: str | None = None,
        ExpressionAttributeNames: dict[str, str] | None = None,
        ExpressionAttributeValues: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pk = str(Key[self.key_name])
        item = dict(self.items.get(pk) or {})
        names = ExpressionAttributeNames or {}
        vals = ExpressionAttributeValues or {}
        if ConditionExpression and "#st = :pending" in ConditionExpression:
            if item.get("status") != vals[":pending"]:
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")

        expr = UpdateExpression.strip()
        rest = expr[4:]
        if " REMOVE " in rest:
            set_part, rem_part = rest.split(" REMOVE ", 1)
        else:
            set_part, rem_part = rest, ""
        for clause in set_part.split(","):
            lhs, rhs = [p.strip() for p in clause.split("=", 1)]
            item[names.get(lhs, lhs)] = vals[rhs]
        if rem_part:
            for field in rem_part.split(","):
                item.pop(names.get(field.strip(), field.strip()), None)
        self.items[pk] = item
        return {"Attributes": dict(item)}


def _ev(
    *,
    sub: str = "adm-1",
    groups: str = "[admin]",
    query: dict[str, str] | None = None,
    path: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ev: dict[str, Any] = {
        "requestContext": {
            "requestId": "req-e",
            "authorizer": {"jwt": {"claims": {"sub": sub, "cognito:groups": groups}}},
        }
    }
    if query:
        ev["queryStringParameters"] = query
    if path:
        ev["pathParameters"] = path
    if body is not None:
        ev["body"] = json.dumps(body)
    return ev


def test_events_replay_rbac_ordering_and_pii_strip(monkeypatch: pytest.MonkeyPatch) -> None:
    ev_table = FakeDynamoTable(
        "run_id",
        items=[
            {
                "run_id": "run_1",
                "seq": Decimal("3"),
                "type": "debate.turn",
                "created_at": "2026-12-22T10:00:03.000Z",
                "expires_at": Decimal("9999999999"),
                "payload": {"text": "turn 3", "phone_number": "+919840011111"},
            },
            {
                "run_id": "run_1",
                "seq": Decimal("1"),
                "type": "run.started",
                "created_at": "2026-12-22T10:00:01.000Z",
                "expires_at": Decimal("9999999999"),
                "payload": {"uid": "7F3K"},
            },
            {
                "run_id": "run_1",
                "seq": Decimal("2"),
                "type": "agent.token",
                "created_at": "2026-12-22T10:00:02.000Z",
                "expires_at": Decimal("9999999999"),
                "payload": {"text": "tok"},
            },
        ],
    )
    monkeypatch.setattr(events_api, "_get_events_table", lambda: ev_table)

    for role in ("provider", "field", "volunteer_gw"):
        assert events_api.handler(_ev(groups=f"[{role}]"))["statusCode"] == 403

    r_ok = events_api.handler(_ev(groups="[dispatcher]", query={"run_id": "run_1", "since": "1"}))
    assert r_ok["statusCode"] == 200
    items = json.loads(r_ok["body"])["items"]
    assert [i["seq"] for i in items] == [2, 3]
    assert "expires_at" not in items[0]
    assert "phone_number" not in items[1]["payload"]


def test_admin_decisions_approve_override_reject_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dec_table = FakeDynamoTable(
        "decision_id",
        items=[
            {"decision_id": "DEC_APP", "run_id": "run_1", "status": "pending", "task_token": "tok-app"},
            {"decision_id": "DEC_OVR", "run_id": "run_2", "status": "pending", "task_token": "tok-ovr"},
            {"decision_id": "DEC_REJ", "run_id": "run_3", "status": "pending", "task_token": "tok-rej"},
            {"decision_id": "DEC_DONE", "run_id": "run_4", "status": "resolved"},
            {"decision_id": "DEC_EXP", "run_id": "run_5", "status": "pending", "task_token": "tok-exp"},
        ],
    )
    audit_table = FakeDynamoTable("action_id")
    sfn = MagicMock()

    def _send_task_success(taskToken: str, output: str) -> None:
        if taskToken == "tok-exp":
            raise ClientError({"Error": {"Code": "TaskTimedOut", "Message": "Timed out"}}, "SendTaskSuccess")

    sfn.send_task_success.side_effect = _send_task_success

    monkeypatch.setattr(admin_decisions, "_get_decisions_table", lambda: dec_table)
    monkeypatch.setattr(admin_decisions, "_get_admin_actions_table", lambda: audit_table)
    monkeypatch.setattr(admin_decisions, "_get_sfn_client", lambda: sfn)

    # Non-admin denied (403)
    for role in ("field", "provider", "dispatcher", "volunteer_gw"):
        assert (
            admin_decisions.handler(
                _ev(groups=f"[{role}]", path={"id": "DEC_APP"}, body={"action": "approve"})
            )["statusCode"]
            == 403
        )

    # Invalid action & override missing target -> 400
    assert (
        admin_decisions.handler(_ev(path={"id": "DEC_APP"}, body={"action": "bogus"}))["statusCode"]
        == 400
    )
    assert (
        admin_decisions.handler(_ev(path={"id": "DEC_OVR"}, body={"action": "override"}))["statusCode"]
        == 400
    )

    # Missing -> 404, already resolved -> 409
    assert (
        admin_decisions.handler(_ev(path={"id": "DEC_NONE"}, body={"action": "approve"}))["statusCode"]
        == 404
    )
    assert (
        admin_decisions.handler(_ev(path={"id": "DEC_DONE"}, body={"action": "approve"}))["statusCode"]
        == 409
    )

    # Approve, Override, Reject -> 200, task_token removed, audited
    r_app = admin_decisions.handler(_ev(path={"id": "DEC_APP"}, body={"action": "approve"}))
    assert r_app["statusCode"] == 200
    assert dec_table.items["DEC_APP"]["status"] == "resolved"
    assert "task_token" not in dec_table.items["DEC_APP"]

    r_ovr = admin_decisions.handler(
        _ev(
            path={"id": "DEC_OVR"},
            body={"action": "override", "selected_option_id": "max_coverage", "pinned_provider_id": "NGO_A"},
        )
    )
    assert r_ovr["statusCode"] == 200
    assert json.loads(r_ovr["body"])["selected_option_id"] == "max_coverage"

    r_rej = admin_decisions.handler(
        _ev(path={"id": "DEC_REJ"}, body={"action": "reject", "reason": "Bridge collapsed"})
    )
    assert r_rej["statusCode"] == 200
    assert len(audit_table.items) == 3

    # Step Functions TaskTimedOut -> 409 and token removed
    r_exp = admin_decisions.handler(_ev(path={"id": "DEC_EXP"}, body={"action": "approve"}))
    assert r_exp["statusCode"] == 409
    assert dec_table.items["DEC_EXP"]["status"] == "expired"
    assert "task_token" not in dec_table.items["DEC_EXP"]
