"""Event storage and live push (ADH-03)."""
import asyncio
import json
import time

import pytest
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError, EndpointConnectionError

from agents import event_broadcaster
from agents.event_broadcaster import EventBroadcaster, EventError

RUN = "run_01JFQ8Z6M3K9T2V7X4B5N6P8RD"
ENTERED = ("A2", "agent.entered", {"attempt": 1})
STARTED = {
    "uid": "7F3K", "transport": "sms", "situation": "flood", "urgency": "critical",
    "headcount_estimate": 3, "needs": ["W"], "location": {"lat": 13.08271, "lon": 80.27074}}


class FakeWebSocket:
    def __init__(self):
        self.sent, self.failures = [], {}

    def post_to_connection(self, ConnectionId, Data):
        if ConnectionId in self.failures:
            raise self.failures[ConnectionId]
        self.sent.append((ConnectionId, json.loads(Data)))


def http_error(status, code):
    return ClientError({"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}},
                       "PostToConnection")


@pytest.fixture
def ws():
    return FakeWebSocket()


@pytest.fixture
def make(tables, ws):
    return lambda run_id=RUN: EventBroadcaster(
        run_id, events_table=tables["AgentEventsTable"],
        connections_table=tables["WsConnectionsTable"], ws_client=ws)


@pytest.fixture
def connect(tables):
    def add(connection_id, role="admin", ttl=900):
        tables["WsConnectionsTable"].put_item(Item={
            "connection_id": connection_id, "role": role, "expires_at": int(time.time()) + ttl})
    return add


def stored(tables, run_id=RUN):
    return tables["AgentEventsTable"].query(
        KeyConditionExpression=Key("run_id").eq(run_id))["Items"]


def test_event_is_stored_with_a_24_hour_ttl(make, tables):
    event = make().emit(*ENTERED)
    [item] = stored(tables)
    assert abs(int(item.pop("expires_at")) - time.time() - 86_400) < 5
    assert item == event and event["seq"] == 1


def test_seq_continues_in_another_lambda(make, tables):
    make().emit(*ENTERED)
    make().emit(*ENTERED)
    assert make("run_" + "0" * 26).emit(*ENTERED)["seq"] == 1
    assert [int(i["seq"]) for i in stored(tables)] == [1, 2]


def test_two_lambdas_taking_turns_never_overwrite(make, tables):
    first, second = make(), make()
    assert [b.emit(*ENTERED)["seq"] for b in (first, second, first, first, second)] == [1, 2, 3, 4, 5]
    assert len(stored(tables)) == 5


def test_parallel_agents_get_unique_ordered_events(make, tables, ws, connect):
    connect("c1")
    broadcaster = make()

    async def run():
        await asyncio.gather(*(broadcaster.emit_async(*ENTERED) for _ in range(20)))

    asyncio.run(run())
    assert [int(i["seq"]) for i in stored(tables)] == list(range(1, 21))
    assert [e["seq"] for _, e in ws.sent] == list(range(1, 21))


def test_push_reaches_only_live_admins_and_dispatchers(make, ws, connect):
    connect("admin1")
    connect("disp1", "dispatcher")
    connect("gw1", "volunteer_gw")
    connect("prov1", "provider")
    connect("expired", ttl=-1)
    event = make().emit(*ENTERED)
    assert sorted(ws.sent, key=lambda s: s[0]) == [("admin1", event), ("disp1", event)]
    assert "expires_at" not in ws.sent[0][1]


def test_gone_connection_is_removed_and_others_still_get_the_event(make, tables, ws, connect):
    for name in ("gone", "live"):
        connect(name)
    ws.failures["gone"] = http_error(410, "GoneException")
    make().emit(*ENTERED)
    assert [c for c, _ in ws.sent] == ["live"]
    assert [i["connection_id"] for i in tables["WsConnectionsTable"].scan()["Items"]] == ["live"]


@pytest.mark.parametrize("failure", [
    http_error(429, "LimitExceededException"), EndpointConnectionError(endpoint_url="https://x")])
def test_other_push_failures_keep_the_connection(make, tables, ws, connect, failure):
    for name in ("bad", "live"):
        connect(name)
    ws.failures["bad"] = failure
    make().emit(*ENTERED)
    assert [c for c, _ in ws.sent] == ["live"]
    assert tables["WsConnectionsTable"].scan()["Count"] == 2
    assert len(stored(tables)) == 1


def test_connection_lookup_failure_does_not_stop_the_run(make, tables):
    tables["WsConnectionsTable"].delete()
    assert make().emit(*ENTERED)["seq"] == 1
    assert len(stored(tables)) == 1


def test_storage_failure_is_raised(make, tables, ws, connect):
    connect("c1")
    tables["AgentEventsTable"].delete()
    with pytest.raises(ClientError):
        make().emit(*ENTERED)
    assert ws.sent == []


def test_exact_location_never_leaves(make, tables, ws, connect):
    connect("c1")
    make().emit("A0", "run.started", STARTED)
    assert ws.sent[0][1]["payload"]["location"] == {"lat": 13.08, "lon": 80.27}
    assert [float(v) for v in stored(tables)[0]["payload"]["location"].values()] == [13.08, 80.27]
    assert STARTED["location"]["lat"] == 13.08271


@pytest.mark.parametrize("agent,event_type,payload,expected", [
    ("A2", "solver.computed", {}, "unknown event type"),
    ("A2", "agent.entered", {"attempt": 9}, "payload.attempt"),
    ("A9", "debate.turn", {}, "agent"),
    ("A0", "run.started", {**STARTED, "phone": "+919876543210"}, "additionalProperties"),
    ("A0", "run.started", {**STARTED, "uid": "+919876543210"}, "payload.uid"),
])
def test_bad_event_is_rejected_without_leaking_values(
        make, tables, ws, connect, agent, event_type, payload, expected):
    connect("c1")
    with pytest.raises(EventError, match=expected) as err:
        make().emit(agent, event_type, payload)
    assert "9876543210" not in str(err.value)
    assert stored(tables) == [] and ws.sent == []


def test_from_env(tables, monkeypatch):
    monkeypatch.setenv("AGENT_EVENTS_TABLE", "AgentEventsTable")
    monkeypatch.setenv("WS_CONNECTIONS_TABLE", "WsConnectionsTable")
    monkeypatch.setenv("WS_API_ENDPOINT", "https://example.invalid/staging")
    assert EventBroadcaster.from_env(RUN).emit(*ENTERED)["seq"] == 1


def test_every_contract_event_can_be_emitted(make):
    schema = event_broadcaster._load_schema()
    broadcaster = make()
    for branch in schema["oneOf"]:
        example = schema["$defs"][branch["$ref"].rsplit("/", 1)[1]]["examples"][0]
        event = broadcaster.emit(example["agent"], example["type"], example["payload"])
        assert event["payload"] == example["payload"]
