"""Triage, geo matching and advocates (ADH-06)."""
import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from agents import llm as llm_module
from agents import plan_fn
from agents.event_broadcaster import EventBroadcaster
from agents.geo_matcher import MAX_CANDIDATES, NEAREST, select_offers
from agents.llm import Llm
from agents.plan_fn import Planner
from agents.triage import needs_to_plan, priority, risk_score

RUN = "run_01JFQ8Z6M3K9T2V7X4B5N6P8RD"
REQ = "01JFQ8Z6M3K9T2V7X4B5N6P8RD"
VICTIM = (13.08271, 80.27074)
EVENT = {"run_id": RUN, "request_id": REQ, "attempt": 1}
REQUEST = {
    "request_id": REQ, "run_id": RUN, "uid": "SECRETUID", "sender_hash": "ab" * 32,
    "situation": "flood", "headcount_estimate": 3, "injury": "minor", "mobility": "rooftop",
    "urgency": "high", "vulnerabilities": ["infants"], "lat": Decimal("13.08271"),
    "lon": Decimal("80.27074"), "notes": "call Ravi 9876543210",
    "needs": [{"resource": "W", "quantity": 6}, {"resource": "M", "quantity": 2}]}


def offer(name, lat=13.07, lon=80.26, stock=None, **extra):
    return {"offer_id": f"OFF_{name}", "provider_id": name, "lat": Decimal(str(lat)),
            "lon": Decimal(str(lon)), "inventory": {"W": 50, "M": 10} if stock is None else stock,
            "availability": "available", **extra}


class FakeGroq:
    def __init__(self, answer="Water is the main danger.", finish="stop"):
        self.answer, self.finish, self.calls, self.closed = answer, finish, [], False
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.calls.append(kwargs)
        await asyncio.sleep(0)
        if isinstance(self.answer, Exception):
            raise self.answer
        message = SimpleNamespace(content=self.answer)
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=self.finish)])

    async def close(self):
        self.closed = True


@pytest.fixture
def plan(tables):
    """Runs one plan with all outside services down, unless a Groq client is given."""
    tables["RequestsTable"].put_item(Item=REQUEST)

    def run(event=EVENT, offers=(), groq=None):
        for item in offers:
            tables["OffersTable"].put_item(Item=item)
        planner = Planner(
            requests=tables["RequestsTable"], offers=tables["OffersTable"],
            broadcaster=lambda run_id: EventBroadcaster(
                run_id, events_table=tables["AgentEventsTable"],
                connections_table=tables["WsConnectionsTable"], ws_client=None),
            http_client=lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(lambda request: httpx.Response(503))),
            groq_client=lambda: groq)
        return asyncio.run(planner.plan(event))
    return run


def emitted(tables):
    return [(e["agent"], e["type"]) for e in tables["AgentEventsTable"].scan()["Items"]]


# A2

@pytest.mark.parametrize("changes,flood,score,level", [
    ({}, "low", 8.7, "P1"),
    ({"mobility": "mobile", "vulnerabilities": []}, "low", 6.5, "P2"),
    ({"urgency": "medium", "mobility": "mobile", "vulnerabilities": []}, "unknown", 4.0, "P3"),
    ({"urgency": "low", "mobility": "mobile", "vulnerabilities": []}, "low", 2.0, "P4"),
    ({"urgency": "low", "injury": "critical", "mobility": "mobile", "vulnerabilities": []},
     "low", 8.0, "P1"),
    ({"mobility": "mobile", "vulnerabilities": []}, "severe", 7.5, "P2"),
    ({"situation": "building_collapse", "urgency": "critical", "mobility": "trapped"},
     "severe", 10.0, "P1"),
])
def test_risk_score(changes, flood, score, level):
    assert risk_score({**REQUEST, **changes}, flood) == score
    assert priority(score) == level


def test_sos_without_needs_sends_a_team():
    assert needs_to_plan({**REQUEST, "needs": []}) == ([{"resource": "X", "quantity": 1}], True)
    codes = [n["resource"] for n in needs_to_plan({**REQUEST, "needs": [], "injury": "critical"})[0]]
    assert codes == ["X", "D"]


# A3

def pick(offers, needs=REQUEST["needs"], excluded=()):
    return [o["provider_id"] for o in select_offers(offers, needs, VICTIM, set(excluded))]


def test_only_useful_available_depots_match():
    assert pick([
        offer("GOOD"), offer("FOOD_ONLY", stock={"F": 100}), offer("EMPTY", stock={"W": 0}),
        offer("CLOSED", availability="unavailable"), offer("CLOSED2", availability="U"),
        offer("REJECTED"), offer("bad name"), offer("NOWHERE", lat=0) | {"lat": None},
    ], excluded=["REJECTED"]) == ["GOOD"]


def test_stale_bitfield_is_ignored():
    assert pick([offer("USED_UP", stock={"W": 0, "M": 0}, resource_bitfield=4095)]) == []


def test_location_code_is_enough():
    coded = {k: v for k, v in offer("CODED", location_code="RA").items() if k not in ("lat", "lon")}
    assert pick([coded]) == ["CODED"]


def test_depot_outside_its_radius_is_a_last_resort():
    near = offer("NEAR", radius_km=50)
    far = offer("FAR", lat=9.92, lon=78.12, radius_km=100)
    assert pick([far, near]) == ["NEAR"]
    assert pick([far]) == ["FAR"]
    assert pick([far, offer("NEAR", stock={"W": 6}, radius_km=50)]) == ["NEAR", "FAR"]


def test_missing_stock_brings_in_depots_beyond_the_nearest():
    near = [offer(f"N{i}", stock={"W": 1}) for i in range(NEAREST)]
    medical = offer("MEDICAL", lat=13.5, stock={"M": 5})
    assert pick([medical, offer("SPARE", lat=13.4, stock={"W": 1}), *near]) == [
        *(f"N{i}" for i in range(NEAREST)), "MEDICAL"]
    many = [offer(f"D{i:02d}", stock={"W": 1}) for i in range(40)]
    assert len(pick(many, [{"resource": "W", "quantity": 999}])) == MAX_CANDIDATES


# A4 and the whole step

def test_plan_without_any_outside_service(plan, tables, caplog):
    result = plan(offers=[offer("NEAR"), offer("FAR", lat=11.75, lon=79.77)])
    assert result["outcome"] == "planned"
    assert (result["triage"]["priority"], result["triage"]["weather"]["simulated"]) == ("P1", True)
    assert [c["provider_id"] for c in result["candidates"]] == ["NEAR", "FAR"]
    assert result["candidates"][0]["stock"] == {"W": 50, "M": 10}
    types = emitted(tables)
    assert [a for a, t in types if t == "agent.completed"] == ["A2", "A3", "A4", "A5", "A6", "A7"]
    assert types.count(("A4", "debate.turn")) == 2
    assert ("A5", "options.proposed") in types and ("A6", "agent.token") in types
    assert "event not sent" not in caplog.text
    assert (result["recommended_option_id"], len(result["options"])) == ("fastest", 3)


def test_ai_text_is_used_with_few_calls(plan, tables):
    groq = FakeGroq()
    result = plan(offers=[offer(f"D{i}") for i in range(5)], groq=groq)
    assert result["triage"]["summary"] == "Water is the main danger."
    assert emitted(tables).count(("A4", "debate.turn")) == 3
    assert len(groq.calls) <= 5 and groq.closed
    tokens = [e["payload"]["text"] for e in tables["AgentEventsTable"].scan()["Items"]
              if e["type"] == "agent.token" and e["agent"] == "A2"]
    assert "".join(tokens) == "Water is the main danger."


def test_nothing_private_reaches_the_ai_or_the_step_output(plan):
    groq = FakeGroq()
    result = plan(offers=[offer("NEAR")], groq=groq)
    for text in (json.dumps(groq.calls), json.dumps(result)):
        for secret in ("SECRETUID", "13.0827", "80.2707", "13.07", "Ravi", "9876543210", "abab"):
            assert secret not in text
    assert "13.08" not in json.dumps(groq.calls)
    assert result["review"]["request"]["location"] == {"lat": 13.08, "lon": 80.27}


def test_replan_reuses_triage_and_skips_rejected_providers(plan):
    first = plan(offers=[offer("ONE"), offer("TWO")])
    groq = FakeGroq()
    second = plan({**EVENT, "attempt": 2, "excluded_provider_ids": ["ONE"],
                   "triage": first["triage"]}, groq=groq)
    assert [c["provider_id"] for c in second["candidates"]] == ["TWO"]
    assert second["triage"] == first["triage"] and len(groq.calls) == 1


def test_no_match_ends_the_run(plan, tables):
    result = plan(offers=[offer("FOOD_ONLY", stock={"F": 5})])
    assert (result["outcome"], result["candidates"]) == ("no_match", [])
    assert emitted(tables)[-1] == ("A3", "run.completed")


def test_event_failure_does_not_stop_planning(plan, tables):
    tables["AgentEventsTable"].delete()
    assert plan(offers=[offer("NEAR")])["outcome"] == "planned"


def test_unknown_request_fails(plan):
    with pytest.raises(LookupError):
        plan({**EVENT, "request_id": "NOPE"})


# The AI wrapper

@pytest.mark.parametrize("groq", [
    None, FakeGroq(RuntimeError("429")), FakeGroq(""), FakeGroq(None),
    FakeGroq("Cut off", finish="length"), FakeGroq("x" * 1001),
    FakeGroq("We have 500 kits."), FakeGroq("Only 1.55 km away.")])
def test_bad_ai_answers_use_the_fallback(groq):
    result = asyncio.run(Llm(groq).write(role="r", facts="5 kits, 1.5 km", fallback="safe"))
    assert result == ("safe", True)


def test_ai_may_repeat_given_numbers():
    groq = FakeGroq("We have 5 kits,\n 1.5 km away.")
    assert asyncio.run(Llm(groq).write(role="r", facts="5 kits, 1.5 km", fallback="safe")) == (
        "We have 5 kits, 1.5 km away.", False)
    assert groq.calls[0]["include_reasoning"] is False


def test_slow_ai_is_cut_off(monkeypatch):
    monkeypatch.setattr(llm_module, "TIMEOUT_SECONDS", 0.02)
    groq = FakeGroq()

    async def slow(**_):
        await asyncio.sleep(5)

    groq.chat.completions.create = slow
    assert asyncio.run(Llm(groq).write(role="r", facts="", fallback="safe")) == ("safe", True)


def test_api_key_comes_from_ssm(tables, monkeypatch):
    import boto3
    monkeypatch.delenv("GROQ_API_KEY_PARAM_PATH", raising=False)
    assert llm_module.load_api_key() is None
    monkeypatch.setenv("GROQ_API_KEY_PARAM_PATH", "/pact-v2/staging/GROQ_API_KEY")
    assert llm_module.load_api_key() is None
    for value, expected in (("REPLACE_ME", None), ("gsk_test", "gsk_test")):
        boto3.client("ssm").put_parameter(
            Name="/pact-v2/staging/GROQ_API_KEY", Value=value, Type="SecureString", Overwrite=True)
        assert llm_module.load_api_key() == expected
    assert llm_module.new_client(None) is None


def test_handler(tables, monkeypatch):
    tables["RequestsTable"].put_item(Item=REQUEST)
    for name, value in {
            "REQUESTS_TABLE": "RequestsTable", "OFFERS_TABLE": "OffersTable",
            "AGENT_EVENTS_TABLE": "AgentEventsTable", "WS_CONNECTIONS_TABLE": "WsConnectionsTable",
            "WS_API_ENDPOINT": "https://example.invalid/staging"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(plan_fn, "_planner", None)
    monkeypatch.setattr(plan_fn.tools, "new_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(503))))
    assert plan_fn.handler(EVENT, None)["outcome"] == "no_match"
