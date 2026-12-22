"""Parses and builds Q, G, N, A, S, C and M frames."""
import hmac
import re

from .errors import FrameError
from .primitives import (
    base36_decode, crc16, gsm7_septets, hmac_tag, pack10_decode, pack10_encode,
)
from .taxonomy import LOCATIONS, RESOURCES, TAXONOMY, by_code

MAX_SEPTETS = 160
LAYOUTS = {
    "Q": ("seq", "uid", "payload", "geo"),
    "G": ("seq", "org_id", "payload", "geo"),
    "N": ("seq", "org_id", "location", "resource", "quantity", "urgency"),
    "A": ("seq", "match_id", "org_id", "resource", "quantity", "location", "eta_min"),
    "S": ("seq", "match_id", "status"),
    "C": ("seq", "uid", "match_id", "state", "eta_min"),
    "M": ("seq", "location", "marker_type", "severity", "data"),
}
ACK_STATES = ("OK", "DUP", "SPAM", "ACK")

_ID = r"[A-Z0-9_]{1,26}"
_COORD = r"-?[0-9]{1,3}(?:\.[0-9]{1,6})?"
_SITUATIONS, _HEADCOUNTS, _INJURIES, _MOBILITIES, _URGENCIES = (
    by_code(t) for t in ("situations", "headcounts", "injuries", "mobilities", "urgencies"))
_STATUSES, _MARKERS, _ORG_TYPES, _AVAILABILITIES = (
    by_code(t) for t in ("statuses", "marker_types", "org_types", "availabilities"))


def _match(pattern: str, raw: str) -> str:
    if not re.fullmatch(pattern, raw):
        raise ValueError(raw)
    return raw


def _bits(token: str, table: str) -> list[str]:
    value, entries = base36_decode(token), TAXONOMY[table]
    if value >= 1 << len(entries):
        raise ValueError("bitfield overflow")
    return [e.get("code", e["key"]) for e in entries if value >> e["bit"] & 1]


def _geo(raw: str) -> dict:
    lat, lon, accuracy = pack10_decode(raw)
    return {"lat": lat, "lon": lon, "accuracy_m": accuracy}


def _location(raw: str) -> dict:
    if raw in LOCATIONS:
        known = LOCATIONS[raw]
        return {"location_code": raw, "lat": known["lat"], "lon": known["lon"],
                "accuracy_m": None}
    if "," in raw:
        lat, lon = map(float, _match(f"{_COORD},{_COORD}", raw).split(","))
        if abs(lat) > 90 or abs(lon) > 180:
            raise ValueError("coordinates out of range")
        return {"location_code": None, "lat": lat, "lon": lon, "accuracy_m": None}
    return {"location_code": None, **_geo(raw)}


def _payload_q(raw: str) -> dict:
    if len(raw) != 10 or raw[0] != TAXONOMY["schema_char"]["Q"]:
        raise ValueError("Q payload")
    return {
        "situation": _SITUATIONS[raw[1]]["key"],
        "headcount_estimate": _HEADCOUNTS[raw[2]]["estimate"],
        "injury": _INJURIES[raw[3]]["key"],
        "mobility": _MOBILITIES[raw[4]]["key"],
        "urgency": _URGENCIES[raw[5]]["key"],
        "needs": _bits(raw[6:9], "resources"),
        "vulnerabilities": _bits(raw[9], "vulnerabilities"),
    }


def _payload_g(raw: str) -> dict:
    if len(raw) != 9 or raw[0] != TAXONOMY["schema_char"]["G"]:
        raise ValueError("G payload")
    return {
        "org_type": _ORG_TYPES[raw[1]]["key"],
        "resources": _bits(raw[2:5], "resources"),
        "capacity": TAXONOMY["capacity_buckets"][raw[5]],
        "radius_km": TAXONOMY["radius_km_buckets"][raw[6]],
        "eta_hours": TAXONOMY["eta_hours_buckets"][raw[7]],
        "availability": _AVAILABILITIES[raw[8]]["key"],
    }


def _data(raw: str) -> dict:
    out = {}
    for item in [] if raw == "-" else raw.split(";"):
        _match(r"[A-Z][1-9][0-9]{0,4}", item)
        if item[0] not in RESOURCES or item[0] in out:
            raise ValueError(item)
        out[item[0]] = int(item[1:])
    return out


def _state(raw: str) -> str:
    if raw not in ACK_STATES:
        raise ValueError(raw)
    return raw


_FIELDS = {
    "seq": lambda r: _match(r"(?!000$)[0-9]{3}|[1-9][0-9]{3}", r),
    "uid": lambda r: _match(_ID, r),
    "org_id": lambda r: _match(_ID, r),
    "match_id": lambda r: _match(_ID, r),
    "resource": lambda r: RESOURCES[r]["code"],
    "quantity": lambda r: int(_match(r"[1-9][0-9]{0,4}", r)),
    "eta_min": lambda r: int(_match(r"0|[1-9][0-9]{0,3}", r)),
    "severity": lambda r: int(_match(r"[1-9]|10", r)),
    "urgency": lambda r: _URGENCIES[r]["key"],
    "status": lambda r: _STATUSES[r]["key"],
    "marker_type": lambda r: _MARKERS[r]["key"],
    "state": _state,
    "data": _data,
}
_SPREAD = {"geo": _geo, "location": _location}


def _decode_field(kind: str, name: str, raw: str) -> dict:
    if name == "payload":
        return _payload_q(raw) if kind == "Q" else _payload_g(raw)
    if name in _SPREAD:
        return _SPREAD[name](raw)
    if kind == "C" and name == "match_id" and raw == "-":
        return {name: None}
    return {name: _FIELDS[name](raw)}


def parse_sms(frame: str, hmac_key: str | None = None) -> dict:
    """Decode a frame or raise FrameError with the first error in the spec's order.

    Without `hmac_key`, a signed frame decodes but its "hmac" value is NOT verified, so
    callers must not treat its presence as proof of the sender.
    """
    if not frame:
        raise FrameError("EMPTY")
    try:
        septets = gsm7_septets(frame)
    except ValueError:
        raise FrameError("NOT_GSM7") from None
    if septets > MAX_SEPTETS:
        raise FrameError("TOO_LONG")
    kind, *fields = frame.split("|")
    layout = LAYOUTS.get(kind)
    if layout is None:
        raise FrameError("UNKNOWN_TYPE")
    if len(fields) - 1 not in (len(layout), len(layout) + 1):
        raise FrameError("FIELD_COUNT")
    body, _, check = frame.rpartition("|")
    if check != crc16(body):
        raise FrameError("BAD_CRC")

    decoded = {"type": kind}
    for name, raw in zip(layout, fields):
        try:
            decoded.update(_decode_field(kind, name, raw))
        except (KeyError, ValueError):
            raise FrameError("BAD_FIELD", name) from None

    if len(fields) - 1 > len(layout):
        signed, _, tag = body.rpartition("|")
        if not re.fullmatch(r"[0-9A-Z]{6}", tag) or (
                hmac_key is not None and not hmac.compare_digest(tag, hmac_tag(signed, hmac_key))):
            raise FrameError("BAD_HMAC", "hmac")
        decoded["hmac"] = tag
    return decoded


def build_frame(kind: str, *fields, hmac_key: str | None = None) -> str:
    """Join raw wire fields, sign if a key is given, add the CRC and check the result."""
    body = "|".join([kind, *map(str, fields)])
    if hmac_key is not None:
        body += "|" + hmac_tag(body, hmac_key)
    frame = f"{body}|{crc16(body)}"
    parse_sms(frame, hmac_key)
    return frame


def build_a_frame(*, seq: str, match_id: str, org_id: str, resource: str, quantity: int,
                  location: str | tuple[float, float], eta_min: int,
                  hmac_key: str | None = None) -> str:
    """Allocation notice for a provider.

    `resource` is a taxonomy key ("medical_team") or code ("D"). v1 sent the key's first
    letter, which confused medical teams with medical kits.
    """
    code = next((c for c, r in RESOURCES.items() if resource in (c, r["key"])), None)
    if code is None:
        raise FrameError("BAD_FIELD", "resource")
    if not isinstance(location, str):
        try:
            location = pack10_encode(*location)
        except ValueError:
            raise FrameError("BAD_FIELD", "location") from None
    return build_frame("A", seq, match_id, org_id, code, quantity, location, eta_min,
                       hmac_key=hmac_key)


def build_c_frame(*, seq: str, uid: str, state: str, match_id: str | None = None,
                  eta_min: int = 0, hmac_key: str | None = None) -> str:
    """Acknowledgement for a field user. Omit match_id when there is no match."""
    return build_frame("C", seq, uid, "-" if match_id is None else match_id, state, eta_min,
                       hmac_key=hmac_key)
