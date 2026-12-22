"""The state machine, gate and replanning, run end to end (ADH-09).

`Machine` below runs the parts of Amazon States Language that pipeline.asl.json uses, with
the real planner, gate and committer behind it.
"""
import asyncio
import copy
import json
from decimal import Decimal
from pathlib import Path

import boto3
import httpx
import pytest

from agents.commit_fn import Committer
from agents.event_broadcaster import EventBroadcaster
from agents.gate_fn import Gate
from agents.plan_fn import Planner, _plain

ASL = json.loads((Path(__file__).parents[1] / "state_machine" / "pipeline.asl.json")
                 .read_text(encoding="utf-8"))
RUN = "run_01JFQ8Z6M3K9T2V7X4B5N6P8RD"
START = {"run_id": RUN, "request_id": "REQ1", "attempt": 1}
APPROVE, REJECT = {"action": "approve"}, {"action": "reject", "reject_reason": "Road closed"}


class TaskError(Exception):
    pass


def lookup(path, data):
    for key in path.removeprefix("$").strip(".").split("."):
        data = data[key] if key else data
    return data


def fill(template, data):
    if not isinstance(template, dict):
        return template
    return {k.removesuffix(".$"): ("token" if v == "$$.Task.Token" else lookup(v, data))
            if k.endswith(".$") else fill(v, data) for k, v in template.items()}


class Machine:
    def __init__(self, lambdas, decisions):
        self.lambdas, self.decisions, self.visited = lambdas, iter(decisions), []

    def run(self, data):
        name = ASL["StartAt"]
        while True:
            state = ASL["States"][name]
            self.visited.append(name)
            assert len(json.dumps(data)) < 256 * 1024
            if state["Type"] in ("Succeed", "Fail"):
                return state["Type"], data
            if state["Type"] == "Choice":
                name = next((c["Next"] for c in state["Choices"] if self.matches(c, data)),
                            state["Default"])
                continue
            try:
                result = state["Result"] if state["Type"] == "Pass" else self.task(state, data)
            except TaskError as err:
                catch = next(c for c in state["Catch"]
                             if c["ErrorEquals"][0] in ("States.ALL", str(err)))
                data = self.put(data, catch.get("ResultPath", "$"), {"Error": str(err)})
                name = catch["Next"]
                continue
            data = self.put(data, state.get("ResultPath", "$"), result)
            data = lookup(state.get("OutputPath", "$"), data)
            name = state["Next"]

    @staticmethod
    def matches(choice, data):
        value = lookup(choice["Variable"], data)
        return (value == choice["StringEquals"] if "StringEquals" in choice
                else value < choice["NumericLessThan"])

    @staticmethod
    def put(data, path, result):
        return result if path == "$" else {**data, path.removeprefix("$."): result}

    def task(self, state, data):
        call = json.loads(json.dumps(fill(state["Parameters"], data)))
        try:
            result = self.lambdas[call["FunctionName"]](call["Payload"])
        except Exception as err:
            raise TaskError(type(err).__name__) from err
        if state["Resource"].endswith(".waitForTaskToken"):
            assert lookup(state["TimeoutSecondsPath"], data) == 120
            decision = next(self.decisions)
            if decision == "timeout":
                raise TaskError("States.Timeout")
            return decision
        return {"Payload": json.loads(json.dumps(result, default=_plain))}


@pytest.fixture
def pipeline(tables):
    tables["RequestsTable"].put_item(Item={
        "request_id": "REQ1", "run_id": RUN, "uid": "7F3K", "transport": "online",
        "status": "still_waiting", "situation": "flood", "headcount_estimate": 3,
        "injury": "minor", "mobility": "rooftop", "urgency": "high", "vulnerabilities": [],
        "lat": Decimal("13.08271"), "lon": Decimal("80.27074"),
        "needs": [{"resource": "W", "quantity": 6}]})
    dynamodb = boto3.resource("dynamodb")
    outside = {"groq": None}

    def events(run_id):
        return EventBroadcaster(run_id, events_table=tables["AgentEventsTable"],
                                connections_table=tables["WsConnectionsTable"], ws_client=None)
    planner = Planner(
        requests=tables["RequestsTable"], offers=tables["OffersTable"], broadcaster=events,
        http_client=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(503))),
        groq_client=lambda: outside["groq"])
    gate = Gate(decisions=tables["PendingDecisionsTable"], broadcaster=events)
    committer = Committer(
        dynamodb=dynamodb, requests=tables["RequestsTable"], offers=tables["OffersTable"],
        matches=tables["MatchesTable"], outbox=tables["OutboundSmsTable"],
        gateways=tables["GatewaysTable"], reply_routes=tables["SmsReplyRoutesTable"],
        broadcaster=events, gateway_ws=None, groq_client=lambda: outside["groq"])

    def run_gate(event):
        return asyncio.run({
            "park": lambda: gate.park(event["state"], event["task_token"]),
            "replan": lambda: gate.replan(event["state"]),
            "finish": lambda: gate.finish(event["state"], event["outcome"])}[event["step"]]())

    def run(*decisions, depots=("A", "B", "C", "D", "E"), groq=None, **replaced):
        outside["groq"] = groq
        for i, name in enumerate(depots):
            tables["OffersTable"].put_item(Item={
                "offer_id": f"OFF_{name}", "provider_id": name, "availability": "available",
                "lat": Decimal("13.07") + Decimal(i) / 10, "lon": Decimal("80.26"),
                "inventory": {"W": 50}})
        machine = Machine({
            "${PlanFunctionArn}": lambda e: asyncio.run(planner.plan(e)),
            "${GateFunctionArn}": run_gate,
            "${CommitFunctionArn}": lambda e: asyncio.run(committer.commit(e)),
            **{f"${{{name}FunctionArn}}": fn for name, fn in replaced.items()}}, decisions)
        ended, data = machine.run(copy.deepcopy(START))
        return ended, data, machine.visited
    return run


def rows(table):
    return table.scan()["Items"]


def payloads(tables, event_type):
    return [e["payload"] for e in rows(tables["AgentEventsTable"]) if e["type"] == event_type]


def test_approve(pipeline, tables, caplog):
    ended, data, visited = pipeline(APPROVE)
    assert ended == "Succeed" and data["commit"]["Payload"]["outcome"] == "committed"
    assert visited == ["Settings", "Plan", "Any Plan?", "Wait For Admin", "Decision", "Commit",
                       "Committed?", "Done"]
    [row] = rows(tables["PendingDecisionsTable"])
    assert (row["status"], row["task_token"], row["run_id"]) == ("pending", "token", RUN)
    assert row["review"]["request"]["location"] == {"lat": Decimal("13.08"), "lon": Decimal("80.27")}
    [waiting] = payloads(tables, "awaiting_admin")
    assert waiting["decision_id"] == row["decision_id"]
    assert "token" not in json.dumps(waiting, default=str)
    assert "event not sent" not in caplog.text


def test_autopilot_approves_on_timeout(pipeline, tables):
    ended, _, visited = pipeline("timeout")
    assert ended == "Succeed" and "Autopilot" in visited
    assert payloads(tables, "decision.committed")[0]["decided_by"] == "autopilot"


def test_reject_replans_without_that_provider(pipeline, tables, caplog):
    _, data, visited = pipeline(REJECT, APPROVE)
    assert visited.count("Plan") == 2 and data["attempt"] == 2
    [replan] = payloads(tables, "replan.triggered")
    assert (replan["excluded_provider_ids"], replan["reason"], replan["attempt"]) == (
        ["A"], "Road closed", 2)
    assert [m["provider_id"] for m in rows(tables["MatchesTable"])] == ["B"]
    triage_runs = [e for e in rows(tables["AgentEventsTable"])
                   if (e["agent"], e["type"]) == ("A2", "agent.entered")]
    assert len(triage_runs) == 1
    assert "event not sent" not in caplog.text


def test_only_three_replans(pipeline, tables):
    ended, data, visited = pipeline(REJECT, REJECT, REJECT, REJECT)
    assert ended == "Succeed" and visited.count("Plan") == 4 and visited[-2] == "Report Rejected"
    assert [p["outcome"] for p in payloads(tables, "run.completed")] == ["rejected"]
    assert rows(tables["MatchesTable"]) == []
    assert len(rows(tables["PendingDecisionsTable"])) == 4


def test_no_depot_left_ends_the_run(pipeline, tables):
    ended, _, visited = pipeline(REJECT, depots=("A",))
    assert ended == "Succeed" and visited[-3:] == ["Plan", "Any Plan?", "Done"]
    assert payloads(tables, "run.completed")[-1]["outcome"] == "no_match"


def test_stock_gone_at_commit_replans_with_the_same_depots(pipeline, tables):
    results = iter([{"outcome": "stock_changed", "reason": "A depot no longer has it"},
                    {"outcome": "committed", "match_id": "M", "match_ids": ["M"], "outbox_ids": []}])
    _, data, visited = pipeline(APPROVE, "timeout", Commit=lambda e: next(results))
    assert visited.count("Commit") == 2 and data["excluded_provider_ids"] == []
    assert payloads(tables, "replan.triggered")[0]["reason"] == "A depot no longer has it"


@pytest.mark.parametrize("broken", ["Plan", "Commit"])
def test_a_crash_is_reported(pipeline, tables, broken):
    def crash(event):
        raise RuntimeError("secret detail")
    ended, _, visited = pipeline(APPROVE, **{broken: crash})
    assert ended == "Fail" and visited[-2:] == ["Report Failure", "Failed"]
    [done] = payloads(tables, "run.completed")
    assert done["outcome"] == "failed" and "secret" not in done["error"]


class BrokenGroq:
    """Every call fails, as when Groq is down or the daily limit is used up."""
    def __init__(self):
        self.calls = 0
        self.chat = self.completions = self

    async def create(self, **kwargs):
        self.calls += 1
        raise ConnectionError("Groq is down")

    async def close(self):
        pass


def test_groq_outage_does_not_stop_a_run(pipeline, tables):
    groq = BrokenGroq()
    ended, data, _ = pipeline(APPROVE, groq=groq)
    assert groq.calls > 0
    assert ended == "Succeed" and data["commit"]["Payload"]["outcome"] == "committed"
    done = {e["agent"]: e["payload"]["simulated"] for e in rows(tables["AgentEventsTable"])
            if e["type"] == "agent.completed"}
    assert done["A2"] and done["A4"] and done["A9"]


def test_autopilot_timeout_is_never_retried():
    first = ASL["States"]["Wait For Admin"]["Retry"][0]
    assert first == {"ErrorEquals": ["States.Timeout"], "MaxAttempts": 0}


def test_every_state_is_reachable_and_exists():
    linked = {ASL["StartAt"]}
    for state in ASL["States"].values():
        linked |= {state.get("Next"), state.get("Default")} - {None}
        linked |= {c["Next"] for c in state.get("Choices", []) + state.get("Catch", [])}
    assert linked == set(ASL["States"])
