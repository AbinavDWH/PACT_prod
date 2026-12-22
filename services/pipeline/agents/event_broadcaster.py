"""Validates pipeline events, stores them for 24 hours and pushes them to admins."""
import asyncio
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from jsonschema import Draft202012Validator

log = logging.getLogger(__name__)

EVENT_TTL_SECONDS = 24 * 3600
AUDIENCE = ("admin", "dispatcher")
_MAX_SEQ_TRIES = 10


def _load_schema() -> dict:
    """The Lambda build copies events_schema.json next to this file; the repo uses shared/."""
    here = Path(__file__).resolve()
    bundled = here.with_name("events_schema.json")
    path = bundled if bundled.exists() else here.parents[3] / "shared" / "events_schema.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _validators(schema: dict) -> dict[str, Draft202012Validator]:
    """One validator per event type, so an error names the field and not just 'oneOf'."""
    out = {}
    for branch in schema["oneOf"]:
        definition = schema["$defs"][branch["$ref"].rsplit("/", 1)[1]]
        out[definition["properties"]["type"]["const"]] = Draft202012Validator(
            {"$ref": branch["$ref"], "$defs": schema["$defs"]})
    return out


_VALIDATORS = _validators(_load_schema())


class EventError(ValueError):
    """An event that breaks the contract. The message never includes payload values."""


def validate_event(event: dict) -> None:
    validator = _VALIDATORS.get(event["type"])
    if validator is None:
        raise EventError(f"unknown event type: {event['type']}")
    problems = sorted(
        f"{'.'.join(map(str, e.absolute_path)) or 'event'} ({e.validator})"
        for e in validator.iter_errors(event))
    if problems:
        raise EventError(f"{event['type']}: {', '.join(problems)}")


def _mask_location(payload: dict) -> dict:
    location = payload.get("location")
    if not isinstance(location, dict):
        return payload
    return {**payload, "location": {
        k: round(v, 2) if isinstance(v, float) else v for k, v in location.items()}}


class EventBroadcaster:
    """Emits the events of one run, in order. Safe to share between threads."""

    def __init__(self, run_id: str, *, events_table, connections_table, ws_client):
        self.run_id = run_id
        self._events = events_table
        self._connections = connections_table
        self._ws = ws_client
        self._last_seq: int | None = None
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls, run_id: str) -> "EventBroadcaster":
        """WS_API_ENDPOINT is the https:// callback URL including the stage, not wss://."""
        dynamodb = boto3.resource("dynamodb")
        return cls(
            run_id,
            events_table=dynamodb.Table(os.environ["AGENT_EVENTS_TABLE"]),
            connections_table=dynamodb.Table(os.environ["WS_CONNECTIONS_TABLE"]),
            ws_client=boto3.client(
                "apigatewaymanagementapi", endpoint_url=os.environ["WS_API_ENDPOINT"],
                config=Config(connect_timeout=2, read_timeout=3,
                              retries={"total_max_attempts": 2})),
        )

    def emit(self, agent: str, event_type: str, payload: dict) -> dict:
        """Store and push one event, and return it.

        Raises EventError for a bad event and ClientError if it cannot be stored. A failed
        push is only logged: clients catch up through GET /events.
        """
        event = {
            "v": 2,
            "run_id": self.run_id,
            "seq": 1,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "agent": agent,
            "type": event_type,
            "payload": _mask_location(payload),
        }
        validate_event(event)
        with self._lock:
            self._store(event)
            try:
                self._push(event)
            except (BotoCoreError, ClientError) as err:
                log.warning("event push failed: run=%s seq=%s error=%s",
                            self.run_id, event["seq"], type(err).__name__)
        return event

    async def emit_async(self, agent: str, event_type: str, payload: dict) -> dict:
        return await asyncio.to_thread(self.emit, agent, event_type, payload)

    async def emit_safely(self, agent: str, event_type: str, payload: dict) -> None:
        """Like emit_async, but a dashboard failure is logged instead of stopping an SOS."""
        try:
            await self.emit_async(agent, event_type, payload)
        except Exception as err:
            log.error("event not sent: run=%s type=%s error=%s",
                      self.run_id, event_type, type(err).__name__)

    def _store(self, event: dict) -> None:
        """Take the next free seq. The conditional put keeps it unique across Lambdas."""
        item = json.loads(json.dumps(event), parse_float=Decimal)
        item["expires_at"] = int(time.time()) + EVENT_TTL_SECONDS
        for _ in range(_MAX_SEQ_TRIES):
            if self._last_seq is None:
                self._last_seq = self._read_last_seq()
            item["seq"] = self._last_seq + 1
            try:
                self._events.put_item(
                    Item=item, ConditionExpression=Attr("run_id").not_exists())
            except ClientError as err:
                if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
                self._last_seq = None
                continue
            self._last_seq = event["seq"] = item["seq"]
            return
        raise RuntimeError(f"could not get an event seq for {self.run_id}")

    def _read_last_seq(self) -> int:
        items = self._events.query(
            KeyConditionExpression=Key("run_id").eq(self.run_id), ScanIndexForward=False,
            Limit=1, ConsistentRead=True, ProjectionExpression="seq")["Items"]
        return int(items[0]["seq"]) if items else 0

    def _connection_ids(self) -> list[str]:
        # TTL deletion can lag by days, so expired rows are skipped here.
        found = []
        for role in AUDIENCE:
            query = {
                "IndexName": "role-index",
                "KeyConditionExpression": Key("role").eq(role),
                "FilterExpression": Attr("expires_at").gt(int(time.time())),
            }
            while True:
                page = self._connections.query(**query)
                found += [item["connection_id"] for item in page["Items"]]
                if "LastEvaluatedKey" not in page:
                    break
                query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return found

    def _push(self, event: dict) -> None:
        data = json.dumps(event, ensure_ascii=False).encode("utf-8")
        for connection_id in self._connection_ids():
            try:
                self._ws.post_to_connection(ConnectionId=connection_id, Data=data)
            except ClientError as err:
                if err.response["ResponseMetadata"].get("HTTPStatusCode") == 410:
                    self._connections.delete_item(Key={"connection_id": connection_id})
                else:
                    log.warning("event push failed: connection=%s error=%s",
                                connection_id, err.response["Error"]["Code"])
            except BotoCoreError as err:
                log.warning("event push failed: connection=%s error=%s",
                            connection_id, type(err).__name__)
