"""Lambda handler for GET /api/v1/offers and POST /api/v1/offers."""

from __future__ import annotations

import logging
import os
import re
import uuid
from decimal import Decimal
from typing import Any

from boto3.dynamodb.conditions import Key

from lib.cognito_auth import AuthError, authenticate_event, require_org_scope, require_roles
from lib.http_utils import (
    error_response,
    get_dynamodb_table,
    get_query_param,
    get_request_id,
    json_response,
    parse_json_body,
    utc_now_iso,
)
from lib.privacy_projection import normalize_phone, strip_raw_pii
from lib.taxonomy import bitfield_to_base36, compute_resource_bitfield, resolve_resource_code

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
_COMPACT_ID_RE = re.compile(r"^[A-Z0-9_]{1,26}$")
_E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")
_OFFER_PRIVATE_FIELDS = ("phone_e164", "contact_phone", "phone_hash")


def _sanitize_offer(item: dict[str, Any]) -> dict[str, Any]:
    cleaned = strip_raw_pii(item)
    for field in _OFFER_PRIVATE_FIELDS:
        cleaned.pop(field, None)
    return cleaned


def _get_offers_table() -> Any:
    return get_dynamodb_table(os.environ["OFFERS_TABLE"])


def _parse_limit(raw: str | None) -> int:
    if raw is None or not raw.strip():
        return DEFAULT_LIMIT
    try:
        val = int(raw)
    except ValueError as exc:
        raise ValueError("Query parameter 'limit' must be an integer") from exc
    return max(1, min(val, MAX_LIMIT))


def _normalize_inventory_and_resources(body: dict[str, Any]) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """Support both OpenAPI `resources: [{resource, quantity}]` and dict `inventory`."""
    inventory: dict[str, int] = {}
    resources_out: list[dict[str, Any]] = []

    if "inventory" in body and body["inventory"] is not None:
        raw_inv = body["inventory"]
        if not isinstance(raw_inv, dict):
            raise ValueError("Field 'inventory' must be an object")
        for key, qty in raw_inv.items():
            if not isinstance(key, str):
                raise ValueError("Inventory resource key must be a string")
            if isinstance(qty, bool) or not isinstance(qty, int) or qty < 0:
                raise ValueError(f"Quantity for '{key}' must be a non-negative integer")
            code = resolve_resource_code(key)
            inventory[code] = qty
            if qty > 0:
                resources_out.append({"resource": code, "quantity": qty})
    elif "resources" in body and body["resources"] is not None:
        raw_res = body["resources"]
        if not isinstance(raw_res, list) or not raw_res:
            raise ValueError("Field 'resources' must be a non-empty list")
        for item in raw_res:
            if not isinstance(item, dict):
                raise ValueError("Each resource item must be an object")
            raw_code = item.get("resource")
            qty = item.get("quantity")
            if not isinstance(raw_code, str):
                raise ValueError("Resource item missing 'resource'")
            if isinstance(qty, bool) or not isinstance(qty, int) or qty < 0:
                raise ValueError(f"Quantity for '{raw_code}' must be a non-negative integer")
            code = resolve_resource_code(raw_code)
            inventory[code] = qty
            resources_out.append({"resource": code, "quantity": qty})
    else:
        raise ValueError("Either 'resources' or 'inventory' is required")

    return inventory, resources_out


def _validate_coord(body: dict[str, Any], field: str, low: float, high: float) -> float | None:
    if field not in body or body[field] is None:
        return None
    val = body[field]
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not (low <= val <= high):
        raise ValueError(f"Field '{field}' must be between {low} and {high}")
    return float(val)


def _handle_list(event: dict[str, Any], req_id: str | None) -> dict[str, Any]:
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, {"admin", "dispatcher", "provider"})
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    try:
        limit = _parse_limit(get_query_param(event, "limit"))
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    requested_provider = get_query_param(event, "provider_id")
    if "provider" in ctx.groups and ctx.groups.isdisjoint({"admin", "dispatcher"}):
        if requested_provider and requested_provider != ctx.org_id:
            return error_response(
                403, "FORBIDDEN", "Access denied for requested provider", request_id=req_id
            )
        if not ctx.org_id:
            return error_response(403, "FORBIDDEN", "Provider org_id missing", request_id=req_id)
        requested_provider = ctx.org_id

    table = _get_offers_table()
    if requested_provider:
        resp = table.query(
            IndexName="provider-id-index",
            KeyConditionExpression=Key("provider_id").eq(requested_provider),
            Limit=limit,
        )
    else:
        resp = table.scan(Limit=limit)
    items = resp.get("Items") or []

    resource_filter = get_query_param(event, "resource")
    avail_filter = get_query_param(event, "availability")
    if resource_filter:
        items = [
            i for i in items
            if any(r.get("resource") == resource_filter for r in (i.get("resources") or []))
            or (i.get("inventory") or {}).get(resource_filter, 0) > 0
        ]
    if avail_filter:
        items = [i for i in items if i.get("availability") == avail_filter]

    return json_response(200, {"items": [_sanitize_offer(i) for i in items[:limit]], "next_cursor": None})


def _handle_upsert(event: dict[str, Any], req_id: str | None) -> dict[str, Any]:
    try:
        ctx = authenticate_event(event)
        require_roles(ctx, {"provider", "admin"})
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)

    try:
        body = parse_json_body(event)
        provider_id = body.get("provider_id")
        if not isinstance(provider_id, str) or not provider_id.strip():
            raise ValueError("Missing required field 'provider_id'")
        provider_id = provider_id.strip()
        if not _COMPACT_ID_RE.fullmatch(provider_id):
            raise ValueError("Field 'provider_id' must match CompactId ^[A-Z0-9_]{1,26}$")

        require_org_scope(ctx, provider_id)

        phone_e164: str | None = None
        if body.get("phone_e164") is not None:
            raw_phone = body["phone_e164"]
            if not isinstance(raw_phone, str):
                raise ValueError("Field 'phone_e164' must be a string")
            normalized_phone = normalize_phone(raw_phone)
            if not _E164_RE.fullmatch(normalized_phone):
                raise ValueError("Field 'phone_e164' must be a valid E.164 phone number")
            phone_e164 = normalized_phone

        org_type = body.get("org_type")
        if not isinstance(org_type, str) or not org_type.strip():
            raise ValueError("Missing required field 'org_type'")

        inventory, resources_out = _normalize_inventory_and_resources(body)
        resource_bitfield = compute_resource_bitfield(inventory)

        lat = _validate_coord(body, "lat", -90.0, 90.0)
        lon = _validate_coord(body, "lon", -180.0, 180.0)

        radius_km = body.get("radius_km")
        if radius_km is not None:
            if isinstance(radius_km, bool) or not isinstance(radius_km, (int, float)) or radius_km <= 0:
                raise ValueError("Field 'radius_km' must be > 0")
            radius_km = Decimal(str(radius_km))

        eta_hours = body.get("eta_hours")
        if eta_hours is not None:
            if isinstance(eta_hours, bool) or not isinstance(eta_hours, (int, float)) or eta_hours <= 0:
                raise ValueError("Field 'eta_hours' must be > 0")
            eta_hours = Decimal(str(eta_hours))
    except AuthError as exc:
        return exc.to_http_response(request_id=req_id)
    except ValueError as exc:
        return error_response(400, "BAD_REQUEST", str(exc), request_id=req_id)

    offer_id_raw = body.get("offer_id")
    offer_id = (
        str(offer_id_raw).strip()
        if isinstance(offer_id_raw, str) and offer_id_raw.strip()
        else f"OFF_{uuid.uuid4().hex[:16].upper()}"
    )
    now_iso = utc_now_iso()

    table = _get_offers_table()
    existed = bool(table.get_item(Key={"offer_id": offer_id}).get("Item"))

    update_parts = [
        "provider_id = :pid",
        "org_type = :ot",
        "resources = :res",
        "inventory = :inv",
        "resource_bitfield = :bf",
        "resource_bitfield_code = :bfc",
        "availability = :av",
        "created_at = if_not_exists(created_at, :now)",
        "updated_at = :now",
    ]
    expr_values: dict[str, Any] = {
        ":pid": provider_id,
        ":ot": org_type.strip(),
        ":res": resources_out,
        ":inv": inventory,
        ":bf": resource_bitfield,
        ":bfc": bitfield_to_base36(resource_bitfield),
        ":av": body.get("availability", "available"),
        ":now": now_iso,
    }
    expr_names: dict[str, str] = {}

    if body.get("name") is not None:
        update_parts.append("#nm = :nm")
        expr_names["#nm"] = "name"
        expr_values[":nm"] = str(body["name"]).strip()
    if body.get("capacity_bucket") is not None:
        update_parts.append("capacity_bucket = :cb")
        expr_values[":cb"] = str(body["capacity_bucket"])
    if body.get("location_code") is not None:
        update_parts.append("location_code = :lc")
        expr_values[":lc"] = str(body["location_code"])
    if radius_km is not None:
        update_parts.append("radius_km = :rk")
        expr_values[":rk"] = radius_km
    if eta_hours is not None:
        update_parts.append("eta_hours = :eh")
        expr_values[":eh"] = eta_hours
    if lat is not None:
        update_parts.append("lat = :lat")
        expr_values[":lat"] = Decimal(str(lat))
    if lon is not None:
        update_parts.append("lon = :lon")
        expr_values[":lon"] = Decimal(str(lon))
    if phone_e164 is not None:
        update_parts.append("phone_e164 = :ph")
        expr_values[":ph"] = phone_e164

    kwargs: dict[str, Any] = {
        "Key": {"offer_id": offer_id},
        "UpdateExpression": "SET " + ", ".join(update_parts),
        "ExpressionAttributeValues": expr_values,
        "ReturnValues": "ALL_NEW",
    }
    if expr_names:
        kwargs["ExpressionAttributeNames"] = expr_names

    updated = table.update_item(**kwargs).get("Attributes") or {}
    return json_response(200 if existed else 201, _sanitize_offer(updated))


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Dispatch GET /api/v1/offers and POST /api/v1/offers."""
    req_id = get_request_id(event)
    method = (
        ((event.get("requestContext") or {}).get("http") or {}).get("method")
        or event.get("httpMethod")
        or "GET"
    ).upper()
    if method == "POST":
        return _handle_upsert(event, req_id)
    return _handle_list(event, req_id)
