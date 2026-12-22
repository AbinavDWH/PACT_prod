"""Codec behaviour against the golden vectors, plus builders (ADH-01)."""
import json
import random
from pathlib import Path

import pytest

import codec
from codec import FrameError, build_a_frame, build_c_frame, build_frame, parse_sms
from codec.frames import ACK_STATES, LAYOUTS, MAX_SEPTETS

GOLD = json.loads((Path(__file__).resolve().parents[3] / "shared" / "golden_vectors.json")
                  .read_text(encoding="utf-8"))
KEY = GOLD["test_hmac_key"]
VECTORS = GOLD["vectors"]
MATCH = "01JFQ8Z6M3K9T2V7X4B5N6P8RD"


@pytest.mark.parametrize("v", VECTORS, ids=[v["id"] for v in VECTORS])
def test_golden_vector(v):
    if v["valid"]:
        assert parse_sms(v["frame"], KEY) == v["decoded"]
        assert codec.gsm7_septets(v["frame"]) == v["septets"]
        return
    with pytest.raises(FrameError) as err:
        parse_sms(v["frame"], KEY)
    assert (err.value.code, err.value.field) == (v["error"], v.get("field"))


def test_constants_match_spec():
    spec = GOLD["spec"]
    assert {k: list(f) for k, f in LAYOUTS.items()} == spec["layouts"]
    assert list(ACK_STATES) == spec["fields"]["state"]
    assert MAX_SEPTETS == spec["max_septets"]


def test_primitives():
    p = GOLD["primitives"]
    for c in p["base36"]:
        assert codec.base36_encode(c["value"], c["width"]) == c["encoded"]
        assert codec.base36_decode(c["encoded"]) == c["value"]
    for c in p["crc16"]:
        assert codec.crc16(c["text"]) == c["crc"]
    for c in p["pack10"]:
        assert codec.pack10_encode(c["lat"], c["lon"]) == c["encoded"]
        assert codec.pack10_decode(c["encoded"]) == (c["lat"], c["lon"], None)
    for c in p["gsm7"]:
        assert codec.gsm7_septets(c["text"]) == c["septets"]


@pytest.mark.parametrize("token", ["", "a", " 1", "+1", "1_0", "-1"])
def test_base36_decode_is_strict(token):
    with pytest.raises(ValueError):
        codec.base36_decode(token)


@pytest.mark.parametrize("lat,lon", [(90.1, 0), (0, -180.1), (float("nan"), 0)])
def test_pack10_rejects_bad_coordinates(lat, lon):
    with pytest.raises(ValueError):
        codec.pack10_encode(lat, lon)


@pytest.mark.parametrize("key,code", [
    ("medical_team", "D"), ("evac_transport", "V"), ("heavy_equipment", "E"), ("M", "M")])
def test_a_frame_uses_taxonomy_codes(key, code):
    frame = build_a_frame(seq="003", match_id=MATCH, org_id="NGO01", resource=key, quantity=2,
                          location=(13.0827, 80.2707), eta_min=45)
    decoded = parse_sms(frame)
    assert (decoded["resource"], decoded["lat"], decoded["lon"]) == (code, 13.0827, 80.2707)


def test_builders_reproduce_golden_frames():
    frames = {v["id"]: v["frame"] for v in VECTORS}
    assert build_a_frame(seq="003", match_id="PLAN101", org_id="NGO_TN_RED_CROSS",
                         resource="food_kits", quantity=200, location="RA",
                         eta_min=45) == frames["a-food-location-code"]
    assert build_c_frame(seq="001", uid="7F3K", match_id=MATCH, state="OK",
                         eta_min=36) == frames["c-ok"]
    assert build_c_frame(seq="001", uid="7F3K", state="DUP") == frames["c-duplicate"]
    assert build_frame("S", "006", MATCH, 1, hmac_key=KEY) == frames["s-with-hmac"]


@pytest.mark.parametrize("change,field", [
    ({"resource": "medical"}, "resource"), ({"quantity": 0}, "quantity"),
    ({"quantity": 1.5}, "quantity"), ({"location": (91, 0)}, "location"),
    ({"location": "NOWHERE"}, "location"), ({"org_id": "ngo 1"}, "org_id")])
def test_a_frame_rejects_bad_values(change, field):
    good = dict(seq="003", match_id=MATCH, org_id="NGO01", resource="F", quantity=2,
                location="RA", eta_min=45)
    with pytest.raises(FrameError) as err:
        build_a_frame(**{**good, **change})
    assert (err.value.code, err.value.field) == ("BAD_FIELD", field)


def test_hmac_is_only_verified_with_a_key():
    forged = next(v["frame"] for v in VECTORS if v["id"] == "bad-hmac-forged")
    assert parse_sms(forged)["hmac"] == "AAAAAA"
    with pytest.raises(FrameError):
        parse_sms(forged, "")


def test_random_input_only_raises_frame_error():
    rng = random.Random(1)
    alphabet = "QGNASCM|0123456789ABZaz-.,;_<é€\n"
    frames = [v["frame"] for v in VECTORS if v["valid"]]
    for _ in range(20_000):
        fields = rng.choice(frames).split("|")[:-1]
        i = rng.randrange(1, len(fields))
        fields[i] = "".join(rng.choices(alphabet, k=rng.randrange(0, 13)))
        body = "|".join(fields)
        try:
            parse_sms(f"{body}|{codec.crc16(body)}", KEY)
        except FrameError:
            pass
