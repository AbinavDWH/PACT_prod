"""Guards the WebSocket event contract (C-03)."""
import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

SHARED = Path(__file__).resolve().parents[3] / "shared"
SCHEMA = json.loads((SHARED / "events_schema.json").read_text(encoding="utf-8"))
TAX = json.loads((SHARED / "taxonomy.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)
DEFS = SCHEMA["$defs"]
EVENTS = {}
for branch in SCHEMA["oneOf"]:
    definition = DEFS[branch["$ref"].rsplit("/", 1)[1]]
    EVENTS[definition["properties"]["type"]["const"]] = definition
PLANNED = {
    "run.started", "agent.token", "debate.turn", "options.proposed", "awaiting_admin",
    "decision.committed", "notify.sent", "replan.triggered", "match.status_updated",
}
each_event = pytest.mark.parametrize("name", EVENTS)


def example(name):
    return copy.deepcopy(EVENTS[name]["examples"][0])


def payload_schema(name):
    return EVENTS[name]["properties"]["payload"]["properties"]


def test_schema_is_valid_and_has_every_planned_event():
    Draft202012Validator.check_schema(SCHEMA)
    assert set(EVENTS) == PLANNED | {"agent.entered", "agent.completed", "run.completed"}


@each_event
def test_example_is_valid(name):
    VALIDATOR.validate(example(name))


@each_event
def test_every_field_is_required(name):
    for field in example(name):
        event = example(name)
        del event[field]
        assert not VALIDATOR.is_valid(event), field
    for field in example(name)["payload"]:
        event = example(name)
        del event["payload"][field]
        assert not VALIDATOR.is_valid(event), field


@each_event
@pytest.mark.parametrize("field", ["phone", "sender", "sender_hash", "raw_frame", "task_token"])
def test_private_fields_are_rejected(name, field):
    event = example(name)
    event["payload"][field] = "x"
    assert not VALIDATOR.is_valid(event)
    event = example(name)
    event[field] = "x"
    assert not VALIDATOR.is_valid(event)


@pytest.mark.parametrize("change", [
    {"type": "solver.computed"}, {"type": "admin.gate_required"}, {"seq": 0}, {"v": 1},
    {"agent": "A12"}, {"run_id": "run_1"}, {"created_at": "2026-12-22 09:00"},
])
def test_bad_envelope_is_rejected(change):
    assert not VALIDATOR.is_valid({**example("agent.entered"), **change})


def test_enums_match_taxonomy():
    keys = lambda name: [e["key"] for e in TAX[name]]
    assert DEFS["resource_code"]["enum"] == [r["code"] for r in TAX["resources"]]
    assert payload_schema("run.started")["situation"]["enum"] == keys("situations")
    assert payload_schema("run.started")["urgency"]["enum"] == keys("urgencies")
    for field in ("status", "previous_status"):
        assert payload_schema("match.status_updated")[field]["enum"] == keys("statuses")


def test_example_location_is_masked():
    location = example("run.started")["payload"]["location"]
    assert all(round(v, 2) == v for v in location.values())
