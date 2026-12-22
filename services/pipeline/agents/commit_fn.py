"""A10 Commit and A9 Narrator: reserve the stock, save the matches and send the SMS.

Input:  plan_fn's output plus {"decision": {"action", "override_option_id"?,
        "pinned_provider_id"?}}. `action` is "approve", "override" or "autopilot".
Output: {"outcome": "committed", "match_id", "match_ids", "outbox_ids"}, or
        {"outcome": "stock_changed", "reason"} when the plan no longer fits and nothing was
        written.

Every id is derived from the run, so running this twice reserves stock only once and picks up
where the first attempt stopped.
"""
import asyncio
import hashlib
import json
import logging
import os
import random
import time
from datetime import datetime, timedelta, timezone

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from agents import llm as llm_module
from agents.event_broadcaster import EventBroadcaster
from agents.narrator import run_narrator
from agents.phones import decode_key, decrypt_reply_phone
from agents.secrets_store import read_secret
from agents.solver import public_option, solve
from codec import build_a_frame, build_c_frame, pack10_encode

log = logging.getLogger(__name__)

MAX_TRIES = 6
PUSH_TTL_SECONDS = 300
APPROXIMATE = "9"  # PACK10 accuracy bucket: 1000 m
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


class StockChanged(Exception):
    """The plan no longer fits what the depots have."""


def _iso(at: datetime) -> str:
    return at.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _now() -> str:
    return _iso(datetime.now(timezone.utc))


def _derived_id(*parts: str) -> str:
    """26 characters that are always the same for the same parts."""
    value = int.from_bytes(hashlib.sha256("#".join(parts).encode()).digest()[:17], "big")
    return "".join(_CROCKFORD[value >> shift & 31] for shift in range(125, -1, -5))


def choose_option(event: dict) -> dict:
    """The plan the admin or autopilot settled on. A pin means solving again around it."""
    decision = event["decision"]
    option_id = decision.get("override_option_id") or event["recommended_option_id"]
    options = event["options"]
    if decision.get("pinned_provider_id"):
        try:
            options = solve(event["triage"]["needs"], event["candidates"],
                            decision["pinned_provider_id"])
        except ValueError:
            raise StockChanged("The pinned provider cannot help with this request") from None
    return next(o for o in options if o["option_id"] == option_id)


class Committer:
    def __init__(self, *, dynamodb, requests, offers, matches, outbox, gateways, reply_routes,
                 broadcaster, gateway_ws, groq_client):
        self._client = dynamodb.meta.client
        self._requests = requests
        self._offers = offers
        self._matches = matches
        self._outbox = outbox
        self._gateways = gateways
        self._reply_routes = reply_routes
        self._broadcaster = broadcaster
        self._ws = gateway_ws
        self._groq_client = groq_client

    @classmethod
    def from_env(cls) -> "Committer":
        """GATEWAY_WS_MANAGEMENT_ENDPOINT is the volunteer socket, not the agents one."""
        dynamodb = boto3.resource("dynamodb")
        return cls(
            dynamodb=dynamodb,
            requests=dynamodb.Table(os.environ["REQUESTS_TABLE"]),
            offers=dynamodb.Table(os.environ["OFFERS_TABLE"]),
            matches=dynamodb.Table(os.environ["MATCHES_TABLE"]),
            outbox=dynamodb.Table(os.environ["OUTBOUND_SMS_TABLE"]),
            gateways=dynamodb.Table(os.environ["GATEWAYS_TABLE"]),
            reply_routes=dynamodb.Table(os.environ["SMS_REPLY_ROUTES_TABLE"]),
            broadcaster=EventBroadcaster.from_env,
            gateway_ws=boto3.client(
                "apigatewaymanagementapi",
                endpoint_url=os.environ["GATEWAY_WS_MANAGEMENT_ENDPOINT"],
                config=Config(connect_timeout=2, read_timeout=3,
                              retries={"total_max_attempts": 2})),
            groq_client=lambda: llm_module.new_client(llm_module.load_api_key()),
        )

    async def commit(self, event: dict) -> dict:
        run_id, attempt = event["run_id"], event["attempt"]
        events = self._broadcaster(run_id)
        request = self._requests.get_item(
            Key={"request_id": event["request_id"]}, ConsistentRead=True)["Item"]
        await events.emit_safely("A10", "agent.entered", {"attempt": attempt})
        try:
            option = choose_option(event)
            offers = self._reserve(event, request, option)
        except StockChanged as err:
            await events.emit_safely("A10", "agent.completed", {
                "attempt": attempt, "summary": str(err), "simulated": False})
            return {"outcome": "stock_changed", "reason": str(err)}

        # Stock is reserved. Tell people first; the bulletin can wait for the AI.
        matches = self._match_items(event, request, option)
        rows = self._queue_sms(request, matches, offers)
        for row in rows:
            delivery = "pushed" if self._push(row, offers) else "queued"
            await events.emit_safely("A10", "notify.sent", {
                "outbox_id": row["outbox_id"], "frame_type": row["frame_type"],
                "match_id": row["match_id"], "delivery": delivery,
                "recipient_id": row["provider_id"] if row["frame_type"] == "A" else row["uid"]})

        groq = self._groq_client()
        try:
            bulletin = await run_narrator(option, event["triage"]["priority"], attempt=attempt,
                                          llm=llm_module.Llm(groq), events=events)
        finally:
            if groq is not None:
                await groq.close()
        primary = matches[0]
        await events.emit_safely("A10", "decision.committed", {
            "match_id": primary["match_id"], "uid": primary["uid"],
            "option_id": option["option_id"], "decided_by": primary["decided_by"],
            "allocations": public_option(option)["allocations"], "eta_min": option["eta_min"],
            "bulletin": bulletin})
        await events.emit_safely("A10", "agent.completed", {
            "attempt": attempt, "simulated": False,
            "summary": f"Stock reserved with {len(matches)} provider(s)"})
        await events.emit_safely("A10", "run.completed", {
            "outcome": "committed", "match_id": primary["match_id"], "error": None})
        return {"outcome": "committed", "match_id": primary["match_id"],
                "match_ids": [m["match_id"] for m in matches],
                "outbox_ids": [r["outbox_id"] for r in rows]}

    # Reserve stock and save matches, all or nothing

    def _reserve(self, event: dict, request: dict, option: dict) -> dict[str, dict]:
        """Returns the offers by id, as they were read."""
        wanted: dict[str, dict[str, int]] = {}
        for a in option["allocations"]:
            wanted.setdefault(a["offer_id"], {})[a["resource"]] = a["quantity"]
        for attempt in range(MAX_TRIES):
            offers = {offer_id: self._offers.get_item(
                Key={"offer_id": offer_id}, ConsistentRead=True).get("Item") or {}
                for offer_id in wanted}
            matches = self._match_items(event, request, option)
            if self._matches.get_item(Key={"match_id": matches[0]["match_id"]},
                                      ConsistentRead=True).get("Item"):
                return offers  # an earlier attempt got this far
            for offer_id, items in wanted.items():
                offer = offers[offer_id]
                stock = offer.get("inventory") or {}
                if (offer.get("availability") in ("unavailable", "U")
                        or any(stock.get(code, 0) < q for code, q in items.items())):
                    raise StockChanged("A depot no longer has the planned stock")
            try:
                self._client.transact_write_items(TransactItems=[
                    *(self._stock_update(offers[offer_id], items)
                      for offer_id, items in wanted.items()),
                    *({"Put": {"TableName": self._matches.name, "Item": m,
                               "ConditionExpression": "attribute_not_exists(match_id)"}}
                      for m in matches),
                    {"Update": {
                        "TableName": self._requests.name,
                        "Key": {"request_id": request["request_id"]},
                        "UpdateExpression": "SET #s = :assigned, updated_at = :now",
                        "ConditionExpression": "attribute_exists(request_id)",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {":assigned": "assigned", ":now": _now()}}},
                ])
                return offers
            except ClientError as err:
                if err.response["Error"]["Code"] not in (
                        "TransactionCanceledException", "TransactionInProgressException"):
                    raise
                # Someone else changed the same stock. Look again and decide.
                time.sleep(random.uniform(0, 0.05 * 2 ** attempt))
        raise RuntimeError("the depots' stock is changing too fast to reserve it")

    def _stock_update(self, offer: dict, items: dict[str, int]) -> dict:
        """Take stock from `inventory`, and from the matching `resources` line shown to people."""
        names = {"#inv": "inventory", "#av": "availability"}
        values = {":now": _now(), ":no": "unavailable", ":nocode": "U"}
        changes = ["updated_at = :now"]
        conditions = ["attribute_exists(offer_id)", "#av <> :no", "#av <> :nocode"]
        # Lines that disagree with `inventory`, such as duplicates, are left alone.
        shown = [line.get("resource") if line.get("quantity") == offer["inventory"].get(
            line.get("resource")) else None for line in offer.get("resources") or []]
        for code, quantity in items.items():
            names[f"#{code}"], values[f":{code}"] = code, quantity
            changes.append(f"#inv.#{code} = #inv.#{code} - :{code}")
            conditions.append(f"#inv.#{code} >= :{code}")
            if code in shown:
                line = f"#res[{shown.index(code)}]"
                names |= {"#res": "resources", "#r": "resource", "#q": "quantity"}
                values[f":name{code}"] = code
                changes.append(f"{line}.#q = {line}.#q - :{code}")
                conditions.append(f"{line}.#r = :name{code}")
        return {"Update": {
            "TableName": self._offers.name, "Key": {"offer_id": offer["offer_id"]},
            "UpdateExpression": "SET " + ", ".join(changes),
            "ConditionExpression": " AND ".join(conditions),
            "ExpressionAttributeNames": names, "ExpressionAttributeValues": values}}

    @staticmethod
    def _match_items(event: dict, request: dict, option: dict) -> list[dict]:
        """One match per provider, so each sees and updates its own. Quickest first."""
        eta = {c["offer_id"]: c["eta_min"] for c in event["candidates"]}
        by_provider: dict[str, list[dict]] = {}
        for a in option["allocations"]:
            by_provider.setdefault(a["provider_id"], []).append(a)
        arrival = {p: max(eta[a["offer_id"]] for a in items) for p, items in by_provider.items()}
        order = sorted(by_provider, key=lambda p: (arrival[p], p))
        run_id, now = event["run_id"], _now()
        primary_id = _derived_id(run_id, order[0])
        shown = public_option(option)["allocations"]
        matches = []
        for provider in order:
            matches.append({
                "match_id": _derived_id(run_id, provider), "primary_match_id": primary_id,
                "run_id": run_id, "request_id": request["request_id"], "uid": request["uid"],
                "provider_id": provider, "option_id": option["option_id"],
                "allocations": [a for a in shown if a["provider_id"] == provider],
                "eta_min": arrival[provider],
                # No status_seq yet, so that a first update numbered 1 is accepted.
                "status": "assigned", "status_code": "0",
                "decided_by": ("autopilot" if event["decision"]["action"] == "autopilot"
                               else "admin"),
                "revealed": False, "created_at": now, "updated_at": now,
            })
        return matches

    # SMS

    def _queue_sms(self, request: dict, matches: list[dict], offers: dict) -> list[dict]:
        """Save each SMS before sending, so failover can take over. Returns all of them."""
        gateway_id = request.get("gateway_id")
        base = {"run_id": request["run_id"], "status": "queued", "attempts": 0,
                "tried_gateway_ids": [], "created_at": _now(),
                **({"gateway_id": gateway_id} if gateway_id else {})}
        primary, rows = matches[0], []
        if request["transport"] == "sms":
            rows.append({
                "frame_type": "C", "recipient_type": "victim", "uid": request["uid"],
                "match_id": primary["match_id"], "frame": build_c_frame(
                    seq=request["seq"], uid=request["uid"], state="OK",
                    match_id=primary["match_id"], eta_min=primary["eta_min"])})
        # Rounded: the exact place is only given out by the two-party reveal.
        near = pack10_encode(round(float(request["lat"]), 2), round(float(request["lon"]), 2),
                             APPROXIMATE)
        phones = {o["provider_id"]: o["offer_id"] for o in offers.values() if o.get("phone_e164")}
        number = 0
        for match in matches:
            for a in match["allocations"]:
                if match["provider_id"] not in phones:
                    continue  # no number on file; the provider portal still shows it
                number += 1
                rows.append({
                    "frame_type": "A", "recipient_type": "provider",
                    "provider_id": match["provider_id"], "match_id": match["match_id"],
                    "offer_id": phones[match["provider_id"]], "frame": build_a_frame(
                        seq=f"{number:03d}", match_id=match["match_id"],
                        org_id=match["provider_id"], resource=a["resource"],
                        quantity=a["quantity"], location=near, eta_min=match["eta_min"])})
        saved = []
        for row in rows:
            row = {**base, **row, "outbox_id": f"OUT_{_derived_id(row['frame'], base['run_id'])}"}
            try:
                self._outbox.put_item(
                    Item=row, ConditionExpression="attribute_not_exists(outbox_id)")
            except ClientError as err:
                if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
                row = self._outbox.get_item(
                    Key={"outbox_id": row["outbox_id"]}, ConsistentRead=True)["Item"]
            saved.append(row)
        return saved

    def _push(self, row: dict, offers: dict) -> bool:
        """Send through the volunteer who relayed the SOS. False leaves it to failover."""
        if row["status"] != "queued":
            return row["status"] != "pending_retry"  # sent by an earlier attempt
        sent = False
        try:
            gateway = self._gateways.get_item(
                Key={"gateway_id": row["gateway_id"]}).get("Item") if "gateway_id" in row else None
            if (gateway and gateway.get("gateway_status") == "active"
                    and gateway.get("online") is True and gateway.get("connection_id")):
                expires = datetime.now(timezone.utc) + timedelta(seconds=PUSH_TTL_SECONDS)
                self._ws.post_to_connection(
                    ConnectionId=gateway["connection_id"], Data=json.dumps({
                        "type": "outbound_sms", "outbox_id": row["outbox_id"],
                        "frame": row["frame"], "frame_type": row["frame_type"],
                        "recipient_phone": self._recipient(row, offers),
                        "expires_at": _iso(expires)}).encode("utf-8"))
                sent = True
        except (BotoCoreError, ClientError, LookupError, ValueError) as err:
            log.warning("SMS push failed: outbox=%s error=%s", row["outbox_id"], type(err).__name__)
        tried = [row["gateway_id"]] if "gateway_id" in row else []
        try:
            self._outbox.update_item(
                Key={"outbox_id": row["outbox_id"]},
                UpdateExpression="SET #s = :status, attempts = :n, tried_gateway_ids = :tried, "
                                 "updated_at = :now" + (", last_pushed_at = :now" if sent else ""),
                ConditionExpression="#s = :queued",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":status": "dispatched" if sent else "pending_retry", ":n": int(sent),
                    ":tried": tried, ":now": _now(), ":queued": "queued"})
        except ClientError as err:
            if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise  # otherwise the volunteer confirmed it before this line ran
        return sent

    def _recipient(self, row: dict, offers: dict) -> str:
        if row["frame_type"] == "A":
            return offers[row["offer_id"]]["phone_e164"]
        route = self._reply_routes.get_item(Key={"run_id": row["run_id"]}).get("Item")
        if route is None:
            raise LookupError("no reply route")
        return decrypt_reply_phone(route["encrypted_phone"], row["run_id"],
                                   decode_key(read_secret("REPLY_ENC_KEY_PARAM_PATH")))


_committer: Committer | None = None


def handler(event: dict, context) -> dict:
    global _committer
    if _committer is None:
        _committer = Committer.from_env()
    return asyncio.run(_committer.commit(event))
