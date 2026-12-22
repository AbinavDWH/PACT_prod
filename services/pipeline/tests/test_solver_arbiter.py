"""Solver, arbiter and redactor (ADH-07)."""
import asyncio
import json
import random
from types import SimpleNamespace

import pytest

from agents.arbiter import rule_choice, run_arbiter
from agents.llm import Llm
from agents.redactor import redact
from agents.solver import OPTION_IDS, public_option, solve

NEEDS = [{"resource": "W", "quantity": 100}, {"resource": "D", "quantity": 1}]
TRIAGE = {"priority": "P2", "risk_score": 6.5, "weather": {"flood_risk": "high"}, "needs": NEEDS,
          "needs_assumed": False, "summary": "Two families, call +91 98765 43210 now."}


def depot(name, eta, **stock):
    return {"offer_id": f"OFF_{name}", "provider_id": name, "eta_min": eta, "stock": stock}


# Near has a little water; the big hub is far; the clinic has the only doctor.
DEPOTS = [depot("NEAR", 10, W=40), depot("MID", 35, W=70), depot("HUB", 90, W=5000),
          depot("CLINIC", 60, D=1)]


def by_id(options):
    return {o["option_id"]: o for o in options}


def taken(option):
    return [(a["provider_id"], a["resource"], a["quantity"]) for a in option["allocations"]]


def test_the_three_plans_differ_as_described():
    options = by_id(solve(NEEDS, DEPOTS))
    assert tuple(options) == OPTION_IDS
    assert taken(options["fastest"]) == [("NEAR", "W", 40), ("MID", "W", 60)]
    assert (options["fastest"]["eta_min"], options["fastest"]["coverage_ratio"]) == (35, 0.5)
    assert taken(options["max_coverage"]) == [
        ("NEAR", "W", 40), ("MID", "W", 60), ("CLINIC", "D", 1)]
    assert (options["max_coverage"]["eta_min"], options["max_coverage"]["coverage_ratio"]) == (60, 1)
    assert taken(options["least_depleting"]) == [("HUB", "W", 100), ("CLINIC", "D", 1)]
    assert options["least_depleting"]["eta_min"] == 90


def test_pinned_provider_comes_first_in_every_plan():
    for option in solve(NEEDS, DEPOTS, "HUB"):
        assert taken(option)[0] == ("HUB", "W", 100)
    with pytest.raises(ValueError):
        solve(NEEDS, DEPOTS, "STRANGER")


def test_nearly_complete_is_never_shown_as_complete():
    [option, *_] = solve([{"resource": "W", "quantity": 1000}], [depot("A", 5, W=999)])
    assert option["coverage_ratio"] == 0.99


def test_random_plans_never_break_the_rules():
    rng = random.Random(7)
    codes = "FWMTB"
    for _ in range(2000):
        needs = [{"resource": c, "quantity": rng.randint(1, 300)}
                 for c in rng.sample(codes, rng.randint(1, 5))]
        depots = [depot(f"P{i % 4}", rng.randint(1, 500),
                        **{c: rng.randint(1, 200) for c in rng.sample(codes, rng.randint(1, 5))})
                  | {"offer_id": f"O{i}"} for i in range(rng.randint(1, 8))]
        depots = [d for d in depots if any(n["resource"] in d["stock"] for n in needs)]
        if not depots:
            continue
        options = by_id(solve(needs, depots))
        stock = {(d["offer_id"], c): q for d in depots for c, q in d["stock"].items()}
        for option in options.values():
            pairs = [(a["offer_id"], a["resource"]) for a in option["allocations"]]
            assert pairs and len(pairs) == len(set(pairs))
            assert all(0 < a["quantity"] <= stock[a["offer_id"], a["resource"]]
                       for a in option["allocations"])
            for need in needs:
                got = sum(a["quantity"] for a in option["allocations"]
                          if a["resource"] == need["resource"])
                have = sum(q for (_, c), q in stock.items() if c == need["resource"])
                assert got <= need["quantity"]
                if option["option_id"] != "fastest":
                    assert got == min(need["quantity"], have)
        assert options["fastest"]["eta_min"] <= options["max_coverage"]["eta_min"]
        assert options["fastest"]["coverage_ratio"] <= options["max_coverage"]["coverage_ratio"]


def test_public_option_merges_offers_of_one_provider():
    option = {"option_id": "fastest", "coverage_ratio": 1.0, "eta_min": 5, "allocations": [
        {"offer_id": "O1", "provider_id": "NGO", "resource": "W", "quantity": 2},
        {"offer_id": "O2", "provider_id": "NGO", "resource": "W", "quantity": 3}]}
    assert public_option(option)["allocations"] == [
        {"provider_id": "NGO", "resource": "W", "quantity": 5}]


@pytest.mark.parametrize("priority,fast_coverage,expected", [
    ("P1", 0.5, "fastest"), ("P1", 0.4, "max_coverage"), ("P2", 1.0, "max_coverage"),
    ("P3", 1.0, "least_depleting"), ("P4", 1.0, "least_depleting")])
def test_rule_choice(priority, fast_coverage, expected):
    options = [{"option_id": o, "coverage_ratio": fast_coverage if o == "fastest" else 1.0}
               for o in OPTION_IDS]
    assert rule_choice(options, priority)[0] == expected


class Events:
    def __init__(self):
        self.sent = []

    async def emit_safely(self, agent, event_type, payload):
        self.sent.append((agent, event_type, payload))


class Groq:
    def __init__(self, content):
        self.content, self.calls = content, []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=self.content), finish_reason="stop")])


def arbitrate(content, depots=DEPOTS):
    groq, events = Groq(content), Events()
    result = asyncio.run(run_arbiter(
        solve(NEEDS, depots), TRIAGE, attempt=1, llm=Llm(groq), events=events))
    return result, groq, events


def test_ai_may_pick_a_listed_plan():
    result, groq, events = arbitrate('{"choice": "fastest", "reason": "Flood risk is high."}')
    assert result == {"recommended_option_id": "fastest", "reasoning": "Flood risk is high."}
    schema = groq.calls[0]["response_format"]["json_schema"]
    assert schema["strict"] is True
    assert schema["schema"]["properties"]["choice"]["enum"] == list(OPTION_IDS)
    assert events.sent[-1][2]["simulated"] is False


@pytest.mark.parametrize("content", [
    '{"choice": "send_everything", "reason": "ok"}', '{"choice": ["fastest"], "reason": "ok"}',
    '{"choice": "fastest"}', '{"choice": "fastest", "reason": ""}',
    '{"choice": "fastest", "reason": "It saves 777 people."}', '["fastest"]', "fastest", "", None])
def test_any_other_answer_falls_back_to_the_rule(content):
    result, _, events = arbitrate(content)
    assert result["recommended_option_id"] == "max_coverage"
    assert events.sent[-1][2]["simulated"] is True


def test_identical_plans_need_no_ai_call():
    result, groq, _ = arbitrate("", [depot("ONLY", 10, W=500, D=2)])
    assert groq.calls == [] and result["recommended_option_id"] == "max_coverage"


def test_review_only_contains_listed_fields():
    request = {
        "request_id": "R1", "run_id": "run", "uid": "SECRETUID", "sender_hash": "abab",
        "situation": "flood", "injury": "minor", "mobility": "mobile", "urgency": "high",
        "vulnerabilities": [], "transport": "sms", "created_at": "2026-12-22T09:00:00Z",
        "headcount_estimate": 3, "lat": 13.08271, "lon": 80.27074, "notes": "blue gate",
        "gateway_id": "GW1", "future_field": "private"}
    review = redact(request, TRIAGE, solve(NEEDS, DEPOTS),
                    {"recommended_option_id": "fastest", "reasoning": "ok"})
    text = json.dumps(review)
    for secret in ("SECRETUID", "abab", "13.0827", "80.2707", "blue gate", "GW1", "private",
                   "OFF_", "43210"):
        assert secret not in text
    assert review["summary"] == "Two families, call [removed] now."
    assert review["request"]["location"] == {"lat": 13.08, "lon": 80.27}
