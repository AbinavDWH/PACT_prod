"""Intake, dedupe, flood limit and S frames (ADH-04)."""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from botocore.exceptions import ClientError

from agents import intake_fn
from agents.event_broadcaster import EventBroadcaster
from agents.ids import new_ulid
from agents.intake_fn import FLOOD_LIMIT, Intake
from codec import build_frame, pack10_encode, parse_sms

SENDER = "ab" * 32
OTHER = "cd" * 32
MATCH = "01JFQ8Z6M3K9T2V7X4B5N6P8RD"
RUN = "run_01JFQ8Z6M3K9T2V7X4B5N6P8RD"
GEO = pack10_encode(13.08271, 80.27074)
Q = build_frame("Q", "001", "7F3K", "15223C03Q0", GEO)
NEED = {
    "uid": "U1", "seq": 7, "situation": "flood", "headcount": "2", "injury": "1",
    "mobility": "mobile", "urgency": "H", "resources": [{"resource": "F", "quantity": 300}],
    "vulnerabilities": ["infants"], "lat": 13.08271, "lon": 80.27074, "notes": "Blue gate"}


class FakeStepFunctions:
    def __init__(self):
        self.started, self.fail = {}, None

    def start_execution(self, stateMachineArn, name, input):
        if self.fail:
            raise ClientError({"Error": {"Code": self.fail}}, "StartExecution")
        if name in self.started:
            raise ClientError({"Error": {"Code": "ExecutionAlreadyExists"}}, "StartExecution")
        self.started[name] = json.loads(input)


class NoSockets:
    def post_to_connection(self, **_):
        raise AssertionError("no connections in these tests")


@pytest.fixture
def sfn():
    return FakeStepFunctions()


@pytest.fixture
def intake(tables, sfn):
    return Intake(
        requests=tables["RequestsTable"], matches=tables["MatchesTable"],
        offers=tables["OffersTable"], dedupe=tables["SmsDedupeTable"], stepfunctions=sfn, state_machine_arn="arn",
        broadcaster=lambda run_id: EventBroadcaster(
            run_id, events_table=tables["AgentEventsTable"],
            connections_table=tables["WsConnectionsTable"], ws_client=NoSockets()))


@pytest.fixture
def match(tables, monkeypatch):
    def fake_hash(phone, secret):
        assert (phone, secret) == ("+15555550199", "test-secret")
        return SENDER
    monkeypatch.setattr(intake_fn, "read_secret", lambda env_name: "test-secret")
    monkeypatch.setattr(intake_fn, "phone_hash", fake_hash)
    tables["OffersTable"].put_item(Item={
        "offer_id": "O1", "provider_id": "NGO01", "phone_e164": "+15555550199"})
    tables["OffersTable"].put_item(Item={"offer_id": "O2", "provider_id": "NGO01"})
    tables["MatchesTable"].put_item(Item={
        "match_id": MATCH, "run_id": RUN, "uid": "7F3K", "provider_id": "NGO01",
        "request_id": "REQ1",
        "status": "assigned", "created_at": "2026-12-22T09:00:00.000Z"})


def sms(frame, sender=SENDER):
    return {"transport": "sms", "frame": frame, "sender_hash": sender, "gateway_id": "GW1"}


def online(sender=SENDER, **changes):
    need = {k: v for k, v in {**NEED, **changes}.items() if v is not ...}
    return {"transport": "http", "need": need, "sender_hash": sender}


def rows(table):
    return table.scan()["Items"]


def test_sms_sos_is_saved_and_starts_a_run(intake, tables, sfn):
    result = intake.handle(sms(Q))
    assert (result["status_code"], result["status"]) == (202, "accepted")
    assert re.fullmatch(r"run_[0-9A-Z]{26}", result["run_id"])
    assert sfn.started == {result["run_id"]: {
        "run_id": result["run_id"], "request_id": result["request_id"], "attempt": 1}}
    [row] = rows(tables["RequestsTable"])
    assert row["needs"] == [{"resource": "W", "quantity": 6}, {"resource": "M", "quantity": 2},
                            {"resource": "V", "quantity": 1}]
    assert (row["status"], row["urgency"], row["needs_estimated"]) == (
        "still_waiting", "critical", True)
    assert (float(row["lat"]), float(row["lon"])) == (13.08271, 80.27074)
    ack = parse_sms(result["ack_frame"])
    assert (ack["uid"], ack["state"], ack["match_id"]) == ("7F3K", "ACK", None)


def test_run_started_event_hides_the_exact_location(intake, tables):
    intake.handle(sms(Q))
    events = sorted(rows(tables["AgentEventsTable"]), key=lambda e: int(e["seq"]))
    assert [(int(e["seq"]), e["agent"], e["type"]) for e in events] == [
        (1, "A0", "run.started"),
        (2, "A1", "agent.entered"),
        (3, "A1", "agent.completed"),
    ]
    assert float(events[0]["payload"]["location"]["lat"]) == 13.08
    assert events[1]["payload"] == {"attempt": 1}
    assert events[2]["payload"] == {
        "attempt": 1,
        "summary": "Unique request verified; within rate limit",
        "simulated": False,
    }


def test_online_need_without_seq_emits_a1_skip_summary(intake, tables):
    intake.handle(online(seq=...))
    events = sorted(rows(tables["AgentEventsTable"]), key=lambda e: int(e["seq"]))
    assert [(e["agent"], e["type"]) for e in events] == [
        ("A0", "run.started"),
        ("A1", "agent.entered"),
        ("A1", "agent.completed"),
    ]
    assert events[2]["payload"] == {
        "attempt": 1,
        "summary": "No sequence number; dedupe skipped; within rate limit",
        "simulated": False,
    }


def test_online_need_keeps_exact_values(intake, tables):
    result = intake.handle({**online(headcount_estimate=4), "org_id": "NGO01"})
    [row] = rows(tables["RequestsTable"])
    assert row["needs"] == [{"resource": "F", "quantity": 300}]
    assert (row["headcount_estimate"], row["needs_estimated"], row["org_id"]) == (4, False, "NGO01")
    assert (row["injury"], row["urgency"], row["notes"]) == ("minor", "high", "Blue gate")
    assert "ack_frame" not in result


def test_n_frame_keeps_its_quantity(intake, tables):
    assert intake.handle(sms(build_frame("N", "007", "NGO01", "RA", "F", 300, "H")))[
        "status"] == "accepted"
    [row] = rows(tables["RequestsTable"])
    assert (row["uid"], row["org_id"], row["location_code"]) == ("NGO01", "NGO01", "RA")
    assert row["needs"] == [{"resource": "F", "quantity": 300}]


@pytest.mark.parametrize("event", [sms(Q), online()])
def test_replay_is_a_duplicate_of_the_first_run(intake, tables, sfn, event):
    first, second = intake.handle(event), intake.handle(event)
    assert (second["status_code"], second["status"]) == (202, "duplicate")
    assert (second["run_id"], second["request_id"]) == (first["run_id"], first["request_id"])
    assert len(sfn.started) == len(rows(tables["RequestsTable"])) == 1
    if event["transport"] == "sms":
        assert parse_sms(second["ack_frame"])["state"] == "DUP"


def test_same_seq_is_not_a_duplicate_for_new_content_or_another_sender(intake, sfn):
    reset_counter = build_frame("Q", "001", "7F3K", "11500C0011", GEO)
    for event in (sms(Q), sms(reset_counter), sms(Q, OTHER)):
        assert intake.handle(event)["status"] == "accepted"
    assert len(sfn.started) == 3


def test_online_need_without_seq_is_never_a_duplicate(intake, sfn):
    for _ in range(2):
        assert intake.handle(online(seq=...))["status"] == "accepted"
    assert len(sfn.started) == 2


def test_resend_finishes_a_crashed_intake(intake, tables, sfn):
    sfn.fail = "ServiceUnavailable"
    with pytest.raises(ClientError):
        intake.handle(sms(Q))
    sfn.fail = None
    result = intake.handle(sms(Q))
    assert result["status"] == "accepted"
    [row] = rows(tables["RequestsTable"])
    assert list(sfn.started) == [result["run_id"]] == [row["run_id"]]
    assert intake.handle(sms(Q))["status"] == "duplicate"


def test_two_gateways_forwarding_at_once_start_one_run(intake, tables, sfn):
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(intake.handle, [sms(Q)] * 4))
    assert len({r["run_id"] for r in results}) == 1
    assert len(sfn.started) == len(rows(tables["RequestsTable"])) == 1


def test_expired_dedupe_row_does_not_block(intake, tables, sfn):
    intake.handle(sms(Q))
    for row in rows(tables["SmsDedupeTable"]):
        tables["SmsDedupeTable"].put_item(Item={**row, "expires_at": int(time.time()) - 5})
    assert intake.handle(sms(Q))["status"] == "accepted"
    assert len(sfn.started) == 2


def test_flood_is_limited_per_sender(intake, sfn, monkeypatch):
    monkeypatch.setattr(intake_fn.time, "time", lambda: 1_800_000_000.0)
    frames = [build_frame("Q", f"{i:03d}", "7F3K", "15223C03Q0", GEO) for i in range(1, 10)]
    results = [intake.handle(sms(f)) for f in frames]
    assert [r["status_code"] for r in results] == [202] * FLOOD_LIMIT + [429] * 3
    assert parse_sms(results[FLOOD_LIMIT]["ack_frame"])["state"] == "SPAM"
    assert "ack_frame" not in results[FLOOD_LIMIT + 1]
    assert intake.handle(sms(Q, OTHER))["status"] == "accepted"
    monkeypatch.setattr(intake_fn.time, "time", lambda: 1_800_000_060.0)
    assert intake.handle(sms(frames[-1]))["status"] == "accepted"


def test_s_frame_updates_the_match_without_a_run(intake, tables, sfn, match):
    result = intake.handle(sms(build_frame("S", "001", MATCH, 2)))
    assert (result["status"], result["run_id"]) == ("accepted", RUN)
    [row] = rows(tables["MatchesTable"])
    assert (row["status"], row["status_code"], row["status_seq"]) == ("in_transit", "2", 1)
    [event] = rows(tables["AgentEventsTable"])
    assert event["payload"] == {"match_id": MATCH, "status": "in_transit",
                                "previous_status": "assigned", "source": "sms"}
    ack = parse_sms(result["ack_frame"])
    assert (ack["uid"], ack["match_id"], ack["state"]) == ("NGO01", MATCH, "ACK")
    assert sfn.started == {} and rows(tables["RequestsTable"]) == []


@pytest.mark.parametrize("code,sender,allowed", [
    (3, SENDER, True), (3, OTHER, False), (5, OTHER, False),
    (6, OTHER, True), (7, OTHER, True), (6, SENDER, False), (3, "ef" * 32, False)])
def test_only_the_right_phone_may_update_a_status(intake, tables, match, code, sender, allowed):
    tables["RequestsTable"].put_item(Item={"request_id": "REQ1", "sender_hash": OTHER})
    result = intake.handle(sms(build_frame("S", "001", MATCH, code), sender))
    assert result["status_code"] == (202 if allowed else 404)
    if not allowed:
        assert "ack_frame" not in result
        assert rows(tables["MatchesTable"])[0]["status"] == "assigned"


def test_provider_without_a_phone_on_file_cannot_update_by_sms(intake, tables):
    tables["MatchesTable"].put_item(Item={
        "match_id": MATCH, "run_id": RUN, "request_id": "REQ1", "provider_id": "NGO01",
        "status": "assigned"})
    assert intake.handle(sms(build_frame("S", "001", MATCH, 3)))["status_code"] == 404


def test_late_s_frame_cannot_undo_a_newer_status(intake, tables, match):
    intake.handle(sms(build_frame("S", "005", MATCH, 3)))
    result = intake.handle(sms(build_frame("S", "004", MATCH, 2)))
    assert (result["status_code"], result["error"]) == (409, "STALE_STATUS")
    assert rows(tables["MatchesTable"])[0]["status"] == "delivered"


def test_s_frame_replay_and_unknown_match(intake, match):
    frame = build_frame("S", "001", MATCH, 2)
    intake.handle(sms(frame))
    again = intake.handle(sms(frame))
    assert (again["status"], again["run_id"]) == ("duplicate", RUN)
    missing = intake.handle(sms(build_frame("S", "002", "NOPE", 2)))
    assert (missing["status_code"], missing["error"]) == (404, "MATCH_NOT_FOUND")


@pytest.mark.parametrize("event,error,field", [
    (sms("Q|001|7F3K|15223C03Q0|6QR6VFBQ33|7F"), "BAD_CRC", None),
    (sms(""), "EMPTY", None),
    (sms(None), "BAD_FIELD", "frame"),
    (sms(build_frame("G", "001", "NGO1", "2N35R432A", GEO)), "UNSUPPORTED_TYPE", None),
    (sms(Q, "+919876543210"), "BAD_FIELD", "sender_hash"),
    ({"transport": "fax", "sender_hash": SENDER}, "BAD_FIELD", "transport"),
    (online(uid="a b"), "BAD_FIELD", "uid"),
    (online(seq=0), "BAD_FIELD", "seq"),
    (online(situation="war"), "BAD_FIELD", "situation"),
    (online(headcount="Z"), "BAD_FIELD", "headcount"),
    (online(headcount_estimate=0), "BAD_FIELD", "headcount_estimate"),
    (online(vulnerabilities=["tall"]), "BAD_FIELD", "vulnerabilities"),
    (online(vulnerabilities=[{}]), "BAD_FIELD", "vulnerabilities"),
    (online(resources=[]), "BAD_FIELD", "resources"),
    (online(resources=[{"resource": "F", "quantity": 0}]), "BAD_FIELD", "quantity"),
    (online(resources=[{"resource": "F", "quantity": 1}] * 2), "BAD_FIELD", "resource"),
    (online(lat=91), "BAD_FIELD", "lat"),
    (online(lon=...), "BAD_FIELD", "lon"),
    (online(lat=..., lon=...), "BAD_FIELD", "location"),
    (online(location_code="ZZ"), "BAD_FIELD", "location_code"),
    (online(notes="x" * 501), "BAD_FIELD", "notes"),
])
def test_bad_input_is_rejected_and_nothing_is_stored(intake, tables, sfn, event, error, field):
    result = intake.handle(event)
    assert (result["status_code"], result["error"], result.get("field")) == (400, error, field)
    assert sfn.started == {}
    assert all(rows(t) == [] for t in tables.values())


def test_event_failure_does_not_stop_an_sos(intake, tables, sfn):
    tables["AgentEventsTable"].delete()
    assert intake.handle(sms(Q))["status"] == "accepted"
    assert len(sfn.started) == 1


def test_handler_reads_its_environment(tables, monkeypatch):
    for name, value in {
            "REQUESTS_TABLE": "RequestsTable", "MATCHES_TABLE": "MatchesTable",
            "OFFERS_TABLE": "OffersTable", "SMS_DEDUPE_TABLE": "SmsDedupeTable",
            "AGENT_EVENTS_TABLE": "AgentEventsTable",
            "WS_CONNECTIONS_TABLE": "WsConnectionsTable", "STATE_MACHINE_ARN": "arn",
            "WS_API_ENDPOINT": "https://example.invalid/staging"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(intake_fn, "_intake", None)
    assert intake_fn.handler(sms("HELP"), None)["error"] == "UNKNOWN_TYPE"


def test_ulids_are_unique_and_sortable():
    ids = [new_ulid() for _ in range(1000)]
    assert len(set(ids)) == 1000 and all(re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{26}", i) for i in ids)
    time.sleep(0.002)
    assert new_ulid() > max(ids)
