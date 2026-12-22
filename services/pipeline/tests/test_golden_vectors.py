"""Checks shared/golden_vectors.json against its own spec (C-02).

Uses stdlib primitives (binascii CRC, int(x, 36)) instead of the codec package,
so a codec bug cannot hide a bad vector.
"""
import binascii
import hashlib
import hmac
import json
import math
from pathlib import Path

import pytest

SHARED = Path(__file__).resolve().parents[3] / "shared"
GOLD = json.loads((SHARED / "golden_vectors.json").read_text(encoding="utf-8"))
TAX = json.loads((SHARED / "taxonomy.json").read_text(encoding="utf-8"))
SPEC, VECTORS = GOLD["spec"], GOLD["vectors"]
VALID = [v for v in VECTORS if v["valid"]]
INVALID = [v for v in VECTORS if not v["valid"]]
BY_CODE = {n: {e["code"]: e for e in TAX[n]} for n in
           ("situations", "headcounts", "injuries", "mobilities", "urgencies", "resources",
            "statuses", "locations", "org_types", "availabilities", "marker_types")}


def ids(vectors):
    return [v["id"] for v in vectors]


def crc(text):
    return f"{binascii.crc_hqx(text.encode('ascii'), 0xFFFF):04X}"


def septets(text):
    return sum(2 if ch in "|^{}[]~\\€" else 1 for ch in text)


def bits(token, table):
    value = int(token, 36)
    assert value < 1 << len(TAX[table])
    return [e.get("code", e["key"]) for e in TAX[table] if value >> e["bit"] & 1]


def geo(token):
    assert len(token) in (10, 11)
    return {"lat": round(int(token[:5], 36) / 1e5 - 90, 5),
            "lon": round(int(token[5:10], 36) / 1e5 - 180, 5),
            "accuracy_m": TAX["accuracy_m_buckets"][token[10]] if len(token) == 11 else None}


def location(token):
    if token in BY_CODE["locations"]:
        loc = BY_CODE["locations"][token]
        return {"location_code": token, "lat": loc["lat"], "lon": loc["lon"], "accuracy_m": None}
    if "," in token:
        lat, lon = map(float, token.split(","))
        return {"location_code": None, "lat": lat, "lon": lon, "accuracy_m": None}
    return {"location_code": None, **geo(token)}


def decode(frame):
    kind, *fields = frame.split("|")[:-1]
    layout = SPEC["layouts"][kind]
    out = {"type": kind}
    if len(fields) == len(layout) + 1:
        out["hmac"] = fields.pop()
    for name, raw in zip(layout, fields, strict=True):
        if name == "geo":
            out.update(geo(raw))
        elif name == "location":
            out.update(location(raw))
        elif name == "payload" and kind == "Q":
            assert len(raw) == 10 and raw[0] == TAX["schema_char"]["Q"]
            out.update(situation=BY_CODE["situations"][raw[1]]["key"],
                       headcount_estimate=BY_CODE["headcounts"][raw[2]]["estimate"],
                       injury=BY_CODE["injuries"][raw[3]]["key"],
                       mobility=BY_CODE["mobilities"][raw[4]]["key"],
                       urgency=BY_CODE["urgencies"][raw[5]]["key"],
                       needs=bits(raw[6:9], "resources"),
                       vulnerabilities=bits(raw[9], "vulnerabilities"))
        elif name == "payload":
            assert len(raw) == 9 and raw[0] == TAX["schema_char"]["G"]
            out.update(org_type=BY_CODE["org_types"][raw[1]]["key"],
                       resources=bits(raw[2:5], "resources"),
                       capacity=TAX["capacity_buckets"][raw[5]],
                       radius_km=TAX["radius_km_buckets"][raw[6]],
                       eta_hours=TAX["eta_hours_buckets"][raw[7]],
                       availability=BY_CODE["availabilities"][raw[8]]["key"])
        elif name in ("quantity", "eta_min", "severity"):
            out[name] = int(raw)
        elif name == "urgency":
            out[name] = BY_CODE["urgencies"][raw]["key"]
        elif name == "status":
            out[name] = BY_CODE["statuses"][raw]["key"]
        elif name == "marker_type":
            out[name] = BY_CODE["marker_types"][raw]["key"]
        elif name == "data":
            out[name] = {} if raw == "-" else {p[0]: int(p[1:]) for p in raw.split(";")}
        elif name == "match_id":
            out[name] = None if raw == "-" else raw
        else:
            out[name] = raw
    return out


def quantity(resource, people, vulnerable):
    rule = resource["fanout"]
    extra = rule.get("if_vulnerable")
    factor = extra["multiplier"] if extra and extra["key"] in vulnerable else 1
    if rule["mode"] == "fixed":
        return rule["quantity"] * factor
    return max(rule["min"], math.ceil(people * rule["ratio"] * factor))


def test_coverage():
    assert len(VECTORS) >= 25
    assert len(set(ids(VECTORS))) == len(VECTORS)
    assert {v["frame"][0] for v in VALID} == set("QSCAGNM")
    assert {v["error"] for v in INVALID} == set(SPEC["error_order"])
    assert GOLD["taxonomy_version"] == TAX["version"]


@pytest.mark.parametrize("v", VALID, ids=ids(VALID))
def test_valid_vector(v):
    body, _, check = v["frame"].rpartition("|")
    assert check == crc(body)
    assert v["septets"] == septets(v["frame"]) <= SPEC["max_septets"]
    assert decode(v["frame"]) == v["decoded"]
    if "hmac" in v["decoded"]:
        signed, _, tag = body.rpartition("|")
        digest = hmac.new(GOLD["test_hmac_key"].encode(), signed.encode(), hashlib.sha256).digest()
        assert int(tag, 36) == int.from_bytes(digest[:7], "big") % 36**6 and len(tag) == 6
    if "fanout" in v:
        d = v["decoded"]
        assert v["fanout"] == {
            c: quantity(BY_CODE["resources"][c], d["headcount_estimate"], d["vulnerabilities"])
            for c in d["needs"]}


@pytest.mark.parametrize("v", INVALID, ids=ids(INVALID))
def test_invalid_vector_fails_only_where_stated(v):
    frame, error = v["frame"], v["error"]
    rank = SPEC["error_order"].index
    if error == "EMPTY":
        assert frame == ""
        return
    assert (error == "NOT_GSM7") == (not frame.isascii())
    if error == "NOT_GSM7":
        return
    assert (error == "TOO_LONG") == (septets(frame) > SPEC["max_septets"])
    if error == "TOO_LONG":
        return
    kind, *rest = frame.split("|")
    assert (error == "UNKNOWN_TYPE") == (kind not in SPEC["layouts"])
    if error == "UNKNOWN_TYPE":
        return
    layout = SPEC["layouts"][kind]
    assert (error == "FIELD_COUNT") == (len(rest) - 1 not in (len(layout), len(layout) + 1))
    if error == "FIELD_COUNT":
        return
    body, _, check = frame.rpartition("|")
    assert (error == "BAD_CRC") == (check != crc(body))
    if rank(error) > rank("BAD_CRC"):
        assert v["field"] in [*layout, "hmac"]


def test_primitives():
    p = GOLD["primitives"]
    assert p["crc16"][0] == {"text": "123456789", "crc": "29B1"}
    for c in p["crc16"]:
        assert crc(c["text"]) == c["crc"]
    for c in p["base36"]:
        assert int(c["encoded"], 36) == c["value"] and len(c["encoded"]) == c["width"]
    for c in p["pack10"]:
        assert geo(c["encoded"]) == {"lat": c["lat"], "lon": c["lon"], "accuracy_m": None}
    for c in p["gsm7"]:
        assert septets(c["text"]) == c["septets"]
