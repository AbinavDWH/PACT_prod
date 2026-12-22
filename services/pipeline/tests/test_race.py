"""Many runs committing at the same moment against one depot (ADH-10)."""
import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import boto3
import botocore.client

from agents.commit_fn import Committer
from agents.event_broadcaster import EventBroadcaster
from agents.solver import solve

RUNS, EACH, STOCK = 10, 10, 55


def test_simultaneous_commits_never_share_stock(tables, monkeypatch):
    # DynamoDB runs each call on its own, which moto does not promise between threads. The
    # lock covers single calls only, so the runs still overlap between reading and writing.
    lock, real = threading.Lock(), botocore.client.BaseClient._make_api_call
    everyone_has_read = threading.Barrier(RUNS)
    waited = threading.local()

    def one_at_a_time(self, operation, kwargs):
        if operation == "TransactWriteItems" and not getattr(waited, "done", False):
            waited.done = True
            everyone_has_read.wait(timeout=20)
        with lock:
            return real(self, operation, kwargs)

    monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", one_at_a_time)
    tables["OffersTable"].put_item(Item={
        "offer_id": "O1", "provider_id": "NGO", "availability": "available",
        "inventory": {"W": STOCK}, "resources": [{"resource": "W", "quantity": STOCK}]})
    needs = [{"resource": "W", "quantity": EACH}]
    candidates = [{"offer_id": "O1", "provider_id": "NGO", "eta_min": 5, "stock": {"W": STOCK}}]
    for i in range(RUNS):
        tables["RequestsTable"].put_item(Item={
            "request_id": f"REQ{i}", "run_id": f"run_{i:026d}", "uid": f"U{i}",
            "transport": "online", "status": "still_waiting", "lat": Decimal(13),
            "lon": Decimal(80)})

    def commit(i):
        dynamodb = boto3.session.Session().resource("dynamodb")
        committer = Committer(
            dynamodb=dynamodb, groq_client=lambda: None, gateway_ws=None,
            broadcaster=lambda run_id: EventBroadcaster(
                run_id, events_table=dynamodb.Table("AgentEventsTable"),
                connections_table=dynamodb.Table("WsConnectionsTable"), ws_client=None),
            **{name: dynamodb.Table(table) for name, table in {
                "requests": "RequestsTable", "offers": "OffersTable", "matches": "MatchesTable",
                "outbox": "OutboundSmsTable", "gateways": "GatewaysTable",
                "reply_routes": "SmsReplyRoutesTable"}.items()})
        return asyncio.run(committer.commit({
            "run_id": f"run_{i:026d}", "request_id": f"REQ{i}", "attempt": 1,
            "triage": {"priority": "P1", "needs": needs}, "candidates": candidates,
            "options": solve(needs, candidates), "recommended_option_id": "fastest",
            "decision": {"action": "approve"}}))["outcome"]

    with ThreadPoolExecutor(RUNS) as pool:
        outcomes = list(pool.map(commit, range(RUNS)))
    assert sorted(outcomes) == ["committed"] * 5 + ["stock_changed"] * 5
    [offer] = tables["OffersTable"].scan()["Items"]
    assert offer["inventory"]["W"] == offer["resources"][0]["quantity"] == 5
    assert len(tables["MatchesTable"].scan()["Items"]) == 5
