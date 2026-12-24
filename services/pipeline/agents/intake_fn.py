"""A0 Intake and A1 Dedupe: the entry point for every request.

The gateway handlers invoke this Lambda synchronously and use its answer as the HTTP
response. It returns quickly because planning runs in Step Functions afterwards.

Input, SMS:    {"transport": "sms", "frame", "sender_hash", "gateway_id"}
Input, online: {"transport": "http", "need": CreateNeedRequest, "sender_hash", "org_id"?}

The caller hashes the phone number (or Cognito sub) first; a raw number must never be sent
here. Output is {"status_code", "status", "run_id", "request_id"?} or {"status_code",
"error", "field"?}. When "ack_frame" is present the caller should text it to the sender.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from agents.event_broadcaster import EventBroadcaster
from agents.ids import new_ulid
from agents.online_need import normalize_need
from agents.phones import sender_hash as phone_hash
from agents.secrets_store import read_secret
from codec import FrameError, build_c_frame, fan_out, parse_sms
from codec.taxonomy import TAXONOMY

log = logging.getLogger(__name__)

DEDUPE_TTL_SECONDS = 24 * 3600
FLOOD_WINDOW_SECONDS = 60
FLOOD_LIMIT = 6
REQUESTER_STATUSES = ("self_resolved", "still_waiting")
_ID = re.compile(r"[A-Z0-9_]{1,26}")
_SENDER_HASH = re.compile(r"[a-f0-9]{16,64}")
_STATUS_CODES = {s["key"]: s["code"] for s in TAXONOMY["statuses"]}
# An N frame carries one resource and nothing about the people, so these are neutral values.
_N_DEFAULTS = {"situation": "general", "headcount_estimate": 1, "injury": "none",
               "mobility": "mobile", "vulnerabilities": []}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _dynamo(item: dict) -> dict:
    """DynamoDB needs Decimal, and index keys must be absent rather than null."""
    clean = {k: v for k, v in item.items() if v is not None}
    return json.loads(json.dumps(clean), parse_float=Decimal)


def _condition_failed(err: ClientError) -> bool:
    return err.response["Error"]["Code"] == "ConditionalCheckFailedException"


def _reject(status_code: int, error: str, field: str | None = None, **extra) -> dict:
    return {"status_code": status_code, "error": error,
            **({"field": field} if field else {}), **extra}


class Intake:
    def __init__(self, *, requests, matches, offers, dedupe, stepfunctions, state_machine_arn,
                 broadcaster):
        self._requests = requests
        self._matches = matches
        self._offers = offers
        self._dedupe = dedupe
        self._stepfunctions = stepfunctions
        self._state_machine_arn = state_machine_arn
        self._broadcaster = broadcaster

    @classmethod
    def from_env(cls) -> "Intake":
        dynamodb = boto3.resource("dynamodb")
        return cls(
            requests=dynamodb.Table(os.environ["REQUESTS_TABLE"]),
            matches=dynamodb.Table(os.environ["MATCHES_TABLE"]),
            offers=dynamodb.Table(os.environ["OFFERS_TABLE"]),
            dedupe=dynamodb.Table(os.environ["SMS_DEDUPE_TABLE"]),
            stepfunctions=boto3.client("stepfunctions"),
            state_machine_arn=os.environ["STATE_MACHINE_ARN"],
            broadcaster=EventBroadcaster.from_env,
        )

    def handle(self, event: dict) -> dict:
        try:
            message = self._read(event)
        except FrameError as err:
            return _reject(400, err.code, err.field)

        claim = self._claim(message)
        if claim["done"]:
            return {"status_code": 202, "status": "duplicate", "run_id": claim["run_id"],
                    **({"request_id": claim["request_id"]} if "request_id" in claim else {}),
                    **self._ack(message, "DUP")}
        count = self._count_message(message["sender_hash"])
        if count > FLOOD_LIMIT:
            # Text back only once per window, so a flood cannot drain the volunteer's SMS.
            ack = self._ack(message, "SPAM") if count == FLOOD_LIMIT + 1 else {}
            return _reject(429, "RATE_LIMITED", **ack)
        if message["request"]["type"] == "S":
            return self._update_status(message)
        return self._start_run(message, claim)

    # A0: decode and normalize

    def _read(self, event: dict) -> dict:
        if not _SENDER_HASH.fullmatch(str(event.get("sender_hash"))):
            raise FrameError("BAD_FIELD", "sender_hash")
        transport = event.get("transport")
        if transport == "sms":
            message = self._read_sms(event)
        elif transport == "http":
            message = self._read_online(event)
        else:
            raise FrameError("BAD_FIELD", "transport")
        return {"transport": transport, "sender_hash": event["sender_hash"], **message}

    @staticmethod
    def _read_sms(event: dict) -> dict:
        frame = event.get("frame")
        if not isinstance(frame, str):
            raise FrameError("BAD_FIELD", "frame")
        # An HMAC is not checked here: devices have no registered keys yet.
        request = parse_sms(frame)
        if request["type"] not in ("Q", "N", "S"):
            raise FrameError("UNSUPPORTED_TYPE")
        if request["type"] == "N":
            request = {**_N_DEFAULTS, "uid": request["org_id"], **request}
        return {
            "request": {"location_code": None, **request},  # Q frames carry only GPS
            "quantities": None, "fingerprint": frame,
            "seq": request["seq"], "uid": request.get("uid"), "org_id": request.get("org_id"),
            "gateway_id": event.get("gateway_id"), "notes": None,
        }

    @staticmethod
    def _read_online(event: dict) -> dict:
        need = event.get("need")
        if not isinstance(need, dict):
            raise FrameError("BAD_FIELD", "need")
        for field, value in (("uid", need.get("uid")), ("org_id", event.get("org_id"))):
            if (value is not None or field == "uid") and not (
                    isinstance(value, str) and _ID.fullmatch(value)):
                raise FrameError("BAD_FIELD", field)
        seq = need.get("seq")
        if seq is not None and (type(seq) is not int or not 1 <= seq <= 9999):
            raise FrameError("BAD_FIELD", "seq")
        notes = need.get("notes")
        if notes is not None and not (isinstance(notes, str) and len(notes) <= 500):
            raise FrameError("BAD_FIELD", "notes")
        request, quantities = normalize_need(need)
        fan_out(request, quantities)  # reject bad quantities before anything is stored
        return {
            "request": request, "quantities": quantities,
            "fingerprint": json.dumps(need, sort_keys=True),
            "seq": None if seq is None else f"{seq:03d}", "uid": need["uid"],
            "org_id": event.get("org_id"), "gateway_id": None, "notes": notes,
        }

    # A1: dedupe and flood limit

    def _claim(self, message: dict) -> dict:
        """Reserve this message, or return the reservation made by an earlier copy.

        A copy counts as a duplicate only once the first one is `done`. If that attempt
        crashed, the resend finishes it with the same ids, so an SOS is never lost.

        The key includes the message content. A phone whose counter restarts (reinstall,
        reset) would otherwise have a new SOS dropped as a duplicate of an old one.
        """
        ids = {"run_id": f"run_{new_ulid()}", "request_id": new_ulid()}
        if message["seq"] is None:
            message["dedupe_key"] = None
            return {**ids, "done": False}
        digest = hashlib.sha256(message["fingerprint"].encode("utf-8")).hexdigest()[:16]
        key = f"msg#{message['sender_hash']}#{message['seq']}#{digest}"
        message["dedupe_key"] = key
        now = int(time.time())
        try:
            self._dedupe.put_item(
                Item={"dedupe_key": key, **ids, "done": False,
                      "expires_at": now + DEDUPE_TTL_SECONDS},
                ConditionExpression=Attr("dedupe_key").not_exists() | Attr("expires_at").lt(now))
        except ClientError as err:
            if not _condition_failed(err):
                raise
            return self._dedupe.get_item(
                Key={"dedupe_key": key}, ConsistentRead=True)["Item"]
        return {**ids, "done": False}

    def _finish(self, message: dict, run_id: str) -> None:
        if message["dedupe_key"]:
            self._dedupe.update_item(
                Key={"dedupe_key": message["dedupe_key"]},
                UpdateExpression="SET done = :true, run_id = :run",
                ExpressionAttributeValues={":true": True, ":run": run_id})

    def _count_message(self, sender_hash: str) -> int:
        now = int(time.time())
        window = now // FLOOD_WINDOW_SECONDS
        return int(self._dedupe.update_item(
            Key={"dedupe_key": f"flood#{sender_hash}#{window}"},
            UpdateExpression="ADD hits :one SET expires_at = :ttl",
            ExpressionAttributeValues={":one": 1, ":ttl": now + 2 * FLOOD_WINDOW_SECONDS},
            ReturnValues="UPDATED_NEW")["Attributes"]["hits"])

    @staticmethod
    def _ack(message: dict, state: str, uid: str | None = None,
             match_id: str | None = None) -> dict:
        uid = uid or message["uid"]
        if message["transport"] != "sms" or not uid:
            return {}
        return {"ack_frame": build_c_frame(
            seq=message["seq"], uid=uid, state=state, match_id=match_id)}

    # S frames: update the match, no pipeline run

    def _update_status(self, message: dict) -> dict:
        frame = message["request"]
        match_id, status, seq = frame["match_id"], frame["status"], int(frame["seq"])
        match = self._matches.get_item(Key={"match_id": match_id}, ConsistentRead=True).get("Item")
        if match is None:
            return _reject(404, "MATCH_NOT_FOUND")
        if not self._may_update(match, status, message["sender_hash"]):
            log.warning("status update refused: wrong sender, match=%s", match_id)
            return _reject(404, "MATCH_NOT_FOUND")  # a stranger learns nothing
        try:
            old = self._matches.update_item(
                Key={"match_id": match_id},
                UpdateExpression="SET #s = :status, status_code = :code, status_seq = :seq, "
                                 "status_sender_hash = :sender, updated_at = :now",
                ConditionExpression="attribute_exists(match_id) AND "
                                    "(attribute_not_exists(status_seq) OR status_seq < :seq)",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":status": status, ":code": _STATUS_CODES[status], ":seq": seq,
                    ":sender": message["sender_hash"], ":now": _now()},
                ReturnValues="ALL_OLD")["Attributes"]
        except ClientError as err:
            if not _condition_failed(err):
                raise
            old = self._matches.get_item(
                Key={"match_id": match_id}, ConsistentRead=True)["Item"]
            if (old["status_seq"], old["status"]) != (seq, status):
                return _reject(409, "STALE_STATUS")
            # Same update again: an earlier attempt stopped after writing it.
        self._emit(old["run_id"], "A0", "match.status_updated", {
            "match_id": match_id, "status": status, "previous_status": old["status"],
            "source": "sms"})
        self._finish(message, old["run_id"])
        return {"status_code": 202, "status": "accepted", "run_id": old["run_id"],
                **self._ack(message, "ACK", uid=old["provider_id"], match_id=match_id)}

    def _may_update(self, match: dict, status: str, sender_hash: str) -> bool:
        """The requester reports self_resolved or still_waiting; the provider all the rest.

        A provider with no phone number on file cannot report by SMS.
        """
        if status in REQUESTER_STATUSES:
            request = self._requests.get_item(Key={"request_id": match["request_id"]}).get("Item")
            allowed = [(request or {}).get("sender_hash")]
        else:
            offers = self._offers.query(
                IndexName="provider-id-index",
                KeyConditionExpression=Key("provider_id").eq(match["provider_id"]))["Items"]
            allowed = [phone_hash(o["phone_e164"], read_secret("HMAC_SECRET_PARAM_PATH"))
                       for o in offers if o.get("phone_e164")]
        return any(h is not None and hmac.compare_digest(h, sender_hash) for h in allowed)

    # Q, N and online needs: save the request and start the pipeline

    def _start_run(self, message: dict, claim: dict) -> dict:
        run_id, request_id = claim["run_id"], claim["request_id"]
        request = message["request"]
        needs = fan_out(request, message["quantities"])
        item = _dynamo({
            "request_id": request_id,
            "run_id": run_id,
            "created_at": _now(),
            "status": "still_waiting",
            **{k: message[k] for k in
               ("uid", "org_id", "seq", "transport", "sender_hash", "gateway_id", "notes")},
            **{k: request[k] for k in
               ("situation", "headcount_estimate", "injury", "mobility", "urgency",
                "vulnerabilities", "location_code", "lat", "lon", "accuracy_m")},
            "needs": [{"resource": n["resource"], "quantity": n["quantity"]} for n in needs],
            "needs_estimated": any(n["quantity_source"] == "estimated" for n in needs),
        })
        try:
            self._requests.put_item(
                Item=item, ConditionExpression=Attr("request_id").not_exists())
        except ClientError as err:
            if not _condition_failed(err):
                raise

        a1_summary = (
            "Unique request verified; within rate limit"
            if message["dedupe_key"]
            else "No sequence number; dedupe skipped; within rate limit"
        )
        try:
            events = self._broadcaster(run_id)
        except Exception as err:
            log.error("event not sent: run=%s type=run.started error=%s",
                      run_id, type(err).__name__)
            events = None
        if (
            events is not None
            and self._emit(run_id, "A0", "run.started", {
                **{k: request[k] for k in ("situation", "urgency", "headcount_estimate")},
                "uid": message["uid"], "transport": message["transport"],
                "needs": [n["resource"] for n in needs],
                "location": {"lat": request["lat"], "lon": request["lon"]}},
                broadcaster=events)
            and self._emit(run_id, "A1", "agent.entered", {"attempt": 1}, broadcaster=events)
        ):
            self._emit(run_id, "A1", "agent.completed", {
                "attempt": 1, "summary": a1_summary, "simulated": False},
                broadcaster=events)
        try:
            # Same name and input on a retry, so AWS will not start a second run.
            self._stepfunctions.start_execution(
                stateMachineArn=self._state_machine_arn, name=run_id,
                input=json.dumps({"run_id": run_id, "request_id": request_id, "attempt": 1}))
        except ClientError as err:
            if err.response["Error"]["Code"] != "ExecutionAlreadyExists":
                raise
        self._finish(message, run_id)
        return {"status_code": 202, "status": "accepted", "run_id": run_id,
                "request_id": request_id, **self._ack(message, "ACK")}

    def _emit(self, run_id: str, agent: str, event_type: str, payload: dict,
              broadcaster=None) -> bool:
        """The dashboard must never stop an SOS, so event failures are only logged."""
        try:
            (broadcaster or self._broadcaster(run_id)).emit(agent, event_type, payload)
            return True
        except Exception as err:
            log.error("event not sent: run=%s type=%s error=%s",
                      run_id, event_type, type(err).__name__)
            return False


_intake: Intake | None = None


def handler(event: dict, context) -> dict:
    global _intake
    if _intake is None:
        _intake = Intake.from_env()
    return _intake.handle(event)
