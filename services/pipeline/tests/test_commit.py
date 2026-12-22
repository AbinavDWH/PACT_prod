"""Commit, SMS dispatch and narrator (ADH-08)."""
import asyncio
import copy
import json
from decimal import Decimal

import boto3
import pytest
from botocore.exceptions import ClientError

from agents import commit_fn, secrets_store
from agents.commit_fn import Committer
from agents.event_broadcaster import EventBroadcaster
from agents.phones import decode_key, decrypt_reply_phone, sender_hash
from agents.solver import solve
from codec import parse_sms

RUN = "run_01JFQ8Z6M3K9T2V7X4B5N6P8RD"
REQ = "REQ1"
VICTIM = "+15555550123"
DEPOT_PHONE = "+15555550199"
# Made with services/gateway/lib/reply_crypto.py and privacy_projection.py.
KEY = bytes(range(32)).hex()
TOKEN = "yR7CXwlqFDPMk35Lc+GRe/oYajGw2oTVzjVLMN24yQ4dbVI8REreEA=="
VICTIM_HASH = "f17f79044ff42f76cefacde58ee039fc71cff39f2d584a91bb329c3fd3a43143"

NEEDS = [{"resource": "W", "quantity": 30}, {"resource": "M", "quantity": 2}]
CANDIDATES = [
    {"offer_id": "OFF_A", "provider_id": "NGO_A", "eta_min": 20, "stock": {"W": 20}},
    {"offer_id": "OFF_B", "provider_id": "NGO_B", "eta_min": 45, "stock": {"W": 50, "M": 5}}]
TRIAGE = {"priority": "P1", "needs": NEEDS}


def event(action="approve", **decision):
    return {"run_id": RUN, "request_id": REQ, "attempt": 1, "triage": TRIAGE,
            "candidates": CANDIDATES, "options": solve(NEEDS, CANDIDATES),
            "recommended_option_id": "max_coverage",
            "decision": {"action": action, **decision}}


class FakeSocket:
    def __init__(self):
        self.sent, self.error, self.before = [], None, None

    def post_to_connection(self, ConnectionId, Data):
        if self.before:
            self.before(json.loads(Data))
        if self.error:
            raise ClientError({"Error": {"Code": self.error}}, "PostToConnection")
        self.sent.append((ConnectionId, json.loads(Data)))


@pytest.fixture
def socket():
    return FakeSocket()


@pytest.fixture
def commit(tables, monkeypatch, socket):
    ssm = boto3.client("ssm")
    monkeypatch.setenv("REPLY_ENC_KEY_PARAM_PATH", "/key")
    ssm.put_parameter(Name="/key", Value=KEY, Type="SecureString")
    secrets_store._read.cache_clear()
    tables["RequestsTable"].put_item(Item={
        "request_id": REQ, "run_id": RUN, "uid": "7F3K", "seq": "001", "transport": "sms",
        "gateway_id": "GW1", "status": "still_waiting", "lat": Decimal("13.08271"),
        "lon": Decimal("80.27074")})
    tables["OffersTable"].put_item(Item={
        "offer_id": "OFF_A", "provider_id": "NGO_A", "availability": "available",
        "phone_e164": DEPOT_PHONE, "inventory": {"W": 20},
        "resources": [{"resource": "W", "quantity": 20}]})
    tables["OffersTable"].put_item(Item={
        "offer_id": "OFF_B", "provider_id": "NGO_B", "availability": "available",
        "inventory": {"W": 50, "M": 5}, "resources": [
            {"resource": "M", "quantity": 5}, {"resource": "W", "quantity": 50}]})
    tables["GatewaysTable"].put_item(Item={
        "gateway_id": "GW1", "gateway_status": "active", "online": True, "connection_id": "c1"})
    tables["SmsReplyRoutesTable"].put_item(Item={"run_id": RUN, "encrypted_phone": TOKEN})
    committer = Committer(
        dynamodb=boto3.resource("dynamodb"), requests=tables["RequestsTable"],
        offers=tables["OffersTable"], matches=tables["MatchesTable"],
        outbox=tables["OutboundSmsTable"], gateways=tables["GatewaysTable"],
        reply_routes=tables["SmsReplyRoutesTable"], gateway_ws=socket, groq_client=lambda: None,
        broadcaster=lambda run_id: EventBroadcaster(
            run_id, events_table=tables["AgentEventsTable"],
            connections_table=tables["WsConnectionsTable"], ws_client=None))

    def run(e=None):
        return asyncio.run(committer.commit(copy.deepcopy(e or event())))
    run.committer = committer
    yield run
    secrets_store._read.cache_clear()


def rows(table):
    return table.scan()["Items"]


def stock(tables):
    return {o["offer_id"]: {k: int(v) for k, v in o["inventory"].items()}
            for o in rows(tables["OffersTable"])}


def test_phone_helpers_match_the_gateway():
    assert decrypt_reply_phone(TOKEN, RUN, decode_key(KEY)) == VICTIM
    assert sender_hash(VICTIM, "test-secret") == VICTIM_HASH
    with pytest.raises(ValueError):
        decrypt_reply_phone(TOKEN, "run_OTHER", decode_key(KEY))


def test_commit_reserves_stock_and_saves_one_match_per_provider(commit, tables, caplog):
    result = commit()
    assert result["outcome"] == "committed"
    assert stock(tables) == {"OFF_A": {"W": 0}, "OFF_B": {"W": 40, "M": 3}}
    for offer in rows(tables["OffersTable"]):
        assert {r["resource"]: r["quantity"] for r in offer["resources"]} == offer["inventory"]
    matches = {m["provider_id"]: m for m in rows(tables["MatchesTable"])}
    assert set(matches) == {"NGO_A", "NGO_B"}
    assert matches["NGO_A"]["match_id"] == result["match_id"]
    assert (matches["NGO_A"]["eta_min"], matches["NGO_B"]["eta_min"]) == (20, 45)
    assert all("status_seq" not in m and m["revealed"] is False for m in matches.values())
    assert rows(tables["RequestsTable"])[0]["status"] == "assigned"
    assert "event not sent" not in caplog.text
    types = [e["type"] for e in rows(tables["AgentEventsTable"])]
    assert types.count("notify.sent") == 2 and types[-1] == "run.completed"
    assert "decision.committed" in types


def test_sms_goes_through_the_original_volunteer(commit, tables, socket):
    result = commit()
    sent = {data["frame_type"]: (conn, data) for conn, data in socket.sent}
    assert set(sent) == {"A", "C"}
    assert all(conn == "c1" and d["type"] == "outbound_sms" for conn, d in sent.values())
    assert sent["C"][1]["recipient_phone"] == VICTIM
    assert sent["A"][1]["recipient_phone"] == DEPOT_PHONE
    c, a = parse_sms(sent["C"][1]["frame"]), parse_sms(sent["A"][1]["frame"])
    assert (c["uid"], c["match_id"], c["state"], int(c["eta_min"])) == (
        "7F3K", result["match_id"], "OK", 20)
    assert (a["resource"], int(a["quantity"])) == ("W", 20)
    for row in rows(tables["OutboundSmsTable"]):
        assert (row["status"], row["attempts"], row["tried_gateway_ids"]) == (
            "dispatched", 1, ["GW1"])


def test_no_phone_number_or_exact_place_is_stored(commit, tables):
    commit()
    for name in ("MatchesTable", "OutboundSmsTable", "AgentEventsTable"):
        text = json.dumps(rows(tables[name]), default=str)
        for secret in ("5555550", "13.0827", "80.2707", TOKEN):
            assert secret not in text, (name, secret)


@pytest.mark.parametrize("problem", ["gone", "offline", "no route"])
def test_unsent_sms_waits_for_failover(commit, tables, socket, problem):
    if problem == "gone":
        socket.error = "GoneException"
    elif problem == "offline":
        tables["GatewaysTable"].put_item(Item={
            "gateway_id": "GW1", "gateway_status": "active", "online": False})
    else:
        tables["SmsReplyRoutesTable"].delete_item(Key={"run_id": RUN})
    assert commit()["outcome"] == "committed"
    row = next(r for r in rows(tables["OutboundSmsTable"]) if r["frame_type"] == "C")
    assert (row["status"], row["attempts"]) == ("pending_retry", 0)


def test_a_fast_confirmation_is_not_overwritten(commit, tables, socket):
    socket.before = lambda data: tables["OutboundSmsTable"].update_item(
        Key={"outbox_id": data["outbox_id"]}, UpdateExpression="SET #s = :d",
        ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":d": "delivered"})
    commit()
    assert {r["status"] for r in rows(tables["OutboundSmsTable"])} == {"delivered"}


def test_running_twice_changes_nothing_more(commit, tables, socket):
    first = commit()
    after = stock(tables)
    assert commit() == first
    assert stock(tables) == after
    assert len(rows(tables["MatchesTable"])) == 2 and len(socket.sent) == 2


def test_stock_that_ran_out_writes_nothing(commit, tables, socket):
    tables["OffersTable"].update_item(
        Key={"offer_id": "OFF_B"}, UpdateExpression="SET inventory.M = :n",
        ExpressionAttributeValues={":n": 1})
    before = stock(tables)
    assert commit()["outcome"] == "stock_changed"
    assert stock(tables) == before and socket.sent == []
    assert rows(tables["MatchesTable"]) == rows(tables["OutboundSmsTable"]) == []


def test_unavailable_depot_is_not_used(commit, tables):
    tables["OffersTable"].update_item(
        Key={"offer_id": "OFF_A"}, UpdateExpression="SET availability = :u",
        ExpressionAttributeValues={":u": "unavailable"})
    assert commit()["outcome"] == "stock_changed"


def test_two_runs_cannot_take_the_same_stock(commit, tables):
    """The second run read the old stock, so only the write's own condition can stop it."""
    client = commit.committer._client
    real, calls = client.transact_write_items, []

    def race(**kwargs):
        calls.append(1)
        if len(calls) == 1:
            tables["OffersTable"].update_item(
                Key={"offer_id": "OFF_A"}, UpdateExpression="SET inventory.W = :n",
                ExpressionAttributeValues={":n": 5})
        return real(**kwargs)

    client.transact_write_items = race
    assert commit()["outcome"] == "stock_changed"
    assert stock(tables) == {"OFF_A": {"W": 5}, "OFF_B": {"W": 50, "M": 5}}
    assert calls == [1] and rows(tables["MatchesTable"]) == []


def test_a_clash_that_leaves_enough_stock_is_retried(commit, tables):
    client = commit.committer._client
    real, calls = client.transact_write_items, []

    def clash_once(**kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise ClientError({"Error": {"Code": "TransactionCanceledException"}}, "Transact")
        return real(**kwargs)

    client.transact_write_items = clash_once
    assert commit()["outcome"] == "committed" and len(calls) == 2


def test_override_and_pin(commit, tables):
    result = commit(event("override", override_option_id="least_depleting",
                          pinned_provider_id="NGO_B"))
    assert result["outcome"] == "committed"
    [match] = rows(tables["MatchesTable"])
    assert (match["provider_id"], match["option_id"], match["decided_by"]) == (
        "NGO_B", "least_depleting", "admin")
    assert stock(tables) == {"OFF_A": {"W": 20}, "OFF_B": {"W": 20, "M": 3}}


def test_unknown_pin_and_autopilot(commit, tables):
    assert commit(event("override", pinned_provider_id="NOBODY"))["outcome"] == "stock_changed"
    assert commit(event("autopilot"))["outcome"] == "committed"
    assert {m["decided_by"] for m in rows(tables["MatchesTable"])} == {"autopilot"}


def test_online_request_gets_no_victim_sms(commit, tables):
    tables["RequestsTable"].put_item(Item={
        "request_id": REQ, "run_id": RUN, "uid": "7F3K", "transport": "online",
        "status": "still_waiting", "lat": Decimal("13.08271"), "lon": Decimal("80.27074")})
    assert commit()["outcome"] == "committed"
    [row] = rows(tables["OutboundSmsTable"])
    assert (row["frame_type"], row["status"]) == ("A", "pending_retry")


def test_handler_reads_its_environment(commit, tables, monkeypatch):
    for name, value in {
            "REQUESTS_TABLE": "RequestsTable", "OFFERS_TABLE": "OffersTable",
            "MATCHES_TABLE": "MatchesTable", "OUTBOUND_SMS_TABLE": "OutboundSmsTable",
            "GATEWAYS_TABLE": "GatewaysTable", "SMS_REPLY_ROUTES_TABLE": "SmsReplyRoutesTable",
            "AGENT_EVENTS_TABLE": "AgentEventsTable", "WS_CONNECTIONS_TABLE": "WsConnectionsTable",
            "WS_API_ENDPOINT": "https://example.invalid/agents",
            "GATEWAY_WS_MANAGEMENT_ENDPOINT": "https://example.invalid/gateway"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(commit_fn, "_committer", None)
    event_ = event("override", pinned_provider_id="NOBODY")
    assert commit_fn.handler(event_, None)["outcome"] == "stock_changed"
