"""Q -> N fan-out (ADH-02)."""
import json
from pathlib import Path

import pytest

from codec import FrameError, build_frame, fan_out, parse_sms

GOLD = json.loads((Path(__file__).resolve().parents[3] / "shared" / "golden_vectors.json")
                  .read_text(encoding="utf-8"))
FRAMES = {v["id"]: v for v in GOLD["vectors"]}
WITH_FANOUT = [v for v in GOLD["vectors"] if "fanout" in v]


def decoded(name):
    return parse_sms(FRAMES[name]["frame"])


def amounts(items):
    return {i["resource"]: i["quantity"] for i in items}


@pytest.mark.parametrize("v", WITH_FANOUT, ids=[v["id"] for v in WITH_FANOUT])
def test_golden_estimates(v):
    items = fan_out(parse_sms(v["frame"]))
    assert amounts(items) == v["fanout"]
    assert {i["quantity_source"] for i in items} == {"estimated"}


def test_online_quantity_is_not_recomputed_from_headcount():
    """v1 turned a request for 300 food kits into 3."""
    items = fan_out(decoded("q-flood-with-accuracy"), {"food_kits": 300})
    assert amounts(items) == {"F": 300, "W": 12}
    assert [i["quantity_source"] for i in items] == ["exact", "estimated"]


def test_resource_listed_only_in_quantities_is_included():
    assert amounts(fan_out(decoded("q-no-needs"), {"D": 2, "F": 7})) == {"F": 7, "D": 2}


def test_every_quantity_survives_an_n_frame_round_trip():
    exact = {"F": 1, "W": 99_999, "V": 250}
    for item in fan_out(decoded("q-no-needs"), exact):
        frame = build_frame("N", "001", "NGO01", "RA", item["resource"], item["quantity"], "H")
        again = fan_out(parse_sms(frame))
        assert amounts(again) == {item["resource"]: exact[item["resource"]]}
        assert again[0]["quantity_source"] == "exact"


def test_item_shape():
    assert fan_out(decoded("n-exact-quantity-300")) == [{
        "resource": "F", "resource_key": "food_kits", "unit": "kits", "quantity": 300,
        "quantity_source": "exact"}]


def test_no_needs_gives_no_items():
    assert fan_out(decoded("q-no-needs")) == []


@pytest.mark.parametrize("quantities,field", [
    ({"F": 0}, "quantity"), ({"F": -1}, "quantity"), ({"F": 100_000}, "quantity"),
    ({"F": 1.5}, "quantity"), ({"F": "3"}, "quantity"), ({"F": True}, "quantity"),
    ({"medical": 1}, "resource"), ({"F": 1, "food_kits": 2}, "resource")])
def test_bad_quantities_are_rejected(quantities, field):
    with pytest.raises(FrameError) as err:
        fan_out(decoded("q-no-needs"), quantities)
    assert (err.value.code, err.value.field) == ("BAD_FIELD", field)


def test_other_frames_are_rejected():
    with pytest.raises(ValueError):
        fan_out(decoded("s-delivered"))
