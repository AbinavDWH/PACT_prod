"""A8 Admin gate and A11 Replan, called by state_machine/pipeline.asl.json.

Input is {"step", "state", ...}, where `state` is the run so far:
park    also takes "task_token". Saves the decision and announces it. Step Functions then
        waits, at no cost, for services/gateway/handlers/admin_decisions.py or the timeout.
replan  Returns the input for the next attempt, leaving out the rejected plan's providers.
finish  also takes "outcome", "rejected" or "failed". Tells the portal the run has ended.
"""
import asyncio
import json
import os
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3

from agents.event_broadcaster import EventBroadcaster
from agents.redactor import remove_phone_numbers

ROW_TTL_SECONDS = 24 * 3600
_ERRORS = {"rejected": "Every plan was rejected or no longer had the stock",
           "failed": "The run stopped because of a technical problem"}


def _iso(at: datetime) -> str:
    return at.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def decision_id(state: dict) -> str:
    return f"dec_{state['run_id'].removeprefix('run_')}_{state['attempt']}"


class Gate:
    def __init__(self, *, decisions, broadcaster):
        self._decisions = decisions
        self._broadcaster = broadcaster

    @classmethod
    def from_env(cls) -> "Gate":
        table = boto3.resource("dynamodb").Table(os.environ["PENDING_DECISIONS_TABLE"])
        return cls(decisions=table, broadcaster=EventBroadcaster.from_env)

    async def park(self, state: dict, task_token: str) -> None:
        now = datetime.now(timezone.utc)
        autopilot_at = _iso(now + timedelta(seconds=state["gate_seconds"]))
        shown = {"attempt": state["attempt"], "reasoning": state["reasoning"],
                 "recommended_option_id": state["recommended_option_id"]}
        # A retry replaces the row, because only the newest token still works.
        self._decisions.put_item(Item=json.loads(json.dumps({
            "decision_id": decision_id(state), "status": "pending", "task_token": task_token,
            "run_id": state["run_id"], "request_id": state["request_id"], **shown,
            "review": state["review"], "autopilot_at": autopilot_at, "created_at": _iso(now),
            "expires_at": int(time.time()) + ROW_TTL_SECONDS}), parse_float=Decimal))
        await self._broadcaster(state["run_id"]).emit_safely("A8", "awaiting_admin", {
            "decision_id": decision_id(state), **shown, "autopilot": True,
            "expires_at": autopilot_at})

    async def replan(self, state: dict) -> dict:
        excluded = set(state.get("excluded_provider_ids", []))
        if state["decision"]["action"] == "reject":
            rejected = next(o for o in state["options"]
                            if o["option_id"] == state["recommended_option_id"])
            excluded |= {a["provider_id"] for a in rejected["allocations"]}
            reason = state["decision"].get("reject_reason") or "Rejected by an admin"
        else:  # The commit found the stock gone. The same depots may still help with less.
            reason = state["commit"]["Payload"]["reason"]
        following = {
            "run_id": state["run_id"], "request_id": state["request_id"],
            "attempt": state["attempt"] + 1, "excluded_provider_ids": sorted(excluded),
            "triage": state["triage"], "gate_seconds": state["gate_seconds"]}
        await self._broadcaster(state["run_id"]).emit_safely("A11", "replan.triggered", {
            "decision_id": decision_id(state), "attempt": following["attempt"],
            "excluded_provider_ids": following["excluded_provider_ids"],
            "reason": remove_phone_numbers(reason)[:500]})
        return following

    async def finish(self, state: dict, outcome: str) -> None:
        await self._broadcaster(state["run_id"]).emit_safely("A11", "run.completed", {
            "outcome": outcome, "match_id": None, "error": _ERRORS[outcome]})


_gate: Gate | None = None


def handler(event: dict, context) -> dict | None:
    global _gate
    if _gate is None:
        _gate = Gate.from_env()
    if event["step"] == "park":
        return asyncio.run(_gate.park(event["state"], event["task_token"]))
    if event["step"] == "replan":
        return asyncio.run(_gate.replan(event["state"]))
    if event["step"] == "finish":
        return asyncio.run(_gate.finish(event["state"], event["outcome"]))
    raise ValueError(f"unknown step {event['step']!r}")
