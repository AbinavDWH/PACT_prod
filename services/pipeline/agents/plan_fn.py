"""Plans one attempt, from A2 Triage to A7 Redactor.

Input:  {"run_id", "request_id", "attempt", "excluded_provider_ids"?, "pinned_provider_id"?,
         "triage"?}. On a replan, pass `triage` back in so it is not repeated.
Output: the input plus {"outcome", "triage", "candidates"}. `outcome` is "planned" or
        "no_match". When planned, also {"options", "recommended_option_id", "reasoning",
        "review"}: `options` is for commit_fn, `review` is what the admin may see.

Step Functions keeps inputs and outputs in its history, so they carry no exact coordinates,
phone data or notes.
"""
import asyncio
import json
import os
from decimal import Decimal

import boto3

from agents import llm as llm_module
from agents import tools
from agents.advocates import run_advocates
from agents.arbiter import run_arbiter
from agents.event_broadcaster import EventBroadcaster
from agents.geo_matcher import run_geo_match
from agents.redactor import run_redactor
from agents.solver import run_solver
from agents.triage import run_triage


def _scan(table) -> list[dict]:
    items, page = [], table.scan()
    items += page["Items"]
    while "LastEvaluatedKey" in page:
        page = table.scan(ExclusiveStartKey=page["LastEvaluatedKey"])
        items += page["Items"]
    return items


class Planner:
    def __init__(self, *, requests, offers, broadcaster, http_client, groq_client):
        """`http_client` and `groq_client` are factories: async clients belong to one run."""
        self._requests = requests
        self._offers = offers
        self._broadcaster = broadcaster
        self._http_client = http_client
        self._groq_client = groq_client

    @classmethod
    def from_env(cls) -> "Planner":
        dynamodb = boto3.resource("dynamodb")
        return cls(
            requests=dynamodb.Table(os.environ["REQUESTS_TABLE"]),
            offers=dynamodb.Table(os.environ["OFFERS_TABLE"]),
            broadcaster=EventBroadcaster.from_env,
            http_client=tools.new_client,
            groq_client=lambda: llm_module.new_client(llm_module.load_api_key()),
        )

    async def plan(self, event: dict) -> dict:
        run_id, attempt = event["run_id"], event["attempt"]
        events = self._broadcaster(run_id)
        request = self._requests.get_item(
            Key={"request_id": event["request_id"]}, ConsistentRead=True).get("Item")
        if request is None or request["run_id"] != run_id:
            raise LookupError(f"request {event['request_id']} not found for {run_id}")
        excluded = set(event.get("excluded_provider_ids", []))
        destination = float(request["lat"]), float(request["lon"])

        groq = self._groq_client()
        try:
            async with self._http_client() as http:
                llm = llm_module.Llm(groq)
                triage = event.get("triage") or await run_triage(
                    request, attempt=attempt, http=http, llm=llm, events=events)
                candidates = await run_geo_match(
                    _scan(self._offers), triage["needs"], destination, attempt=attempt,
                    excluded_provider_ids=excluded, http=http, events=events)
                result = {**event, "triage": triage, "candidates": candidates}
                if not candidates:
                    await events.emit_safely("A3", "run.completed", {
                        "outcome": "no_match", "match_id": None,
                        "error": "No depot has what is needed"})
                    return {**result, "outcome": "no_match"}
                await run_advocates(
                    candidates, triage["needs"], triage["priority"], attempt=attempt, llm=llm,
                    events=events)
                options = await run_solver(
                    triage["needs"], candidates, attempt=attempt, events=events,
                    pinned_provider_id=event.get("pinned_provider_id"))
                recommendation = await run_arbiter(
                    options, triage, attempt=attempt, llm=llm, events=events)
                review = await run_redactor(
                    request, triage, options, recommendation, attempt=attempt, events=events)
                return {**result, "outcome": "planned", "options": options, **recommendation,
                        "review": review}
        finally:
            if groq is not None:
                await groq.close()


_planner: Planner | None = None


def _plain(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(type(value).__name__)


def handler(event: dict, context) -> dict:
    global _planner
    if _planner is None:
        _planner = Planner.from_env()
    return json.loads(json.dumps(asyncio.run(_planner.plan(event)), default=_plain))
