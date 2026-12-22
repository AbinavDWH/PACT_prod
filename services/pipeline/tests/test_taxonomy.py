"""Guards the shared taxonomy contract (C-01)."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
TAX = json.loads((ROOT / "shared" / "taxonomy.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name,count", [
    ("situations", 12), ("headcounts", 11), ("injuries", 5), ("mobilities", 6),
    ("urgencies", 4), ("resources", 12), ("vulnerabilities", 5), ("statuses", 8),
])
def test_counts(name, count):
    assert len(TAX[name]) == count


@pytest.mark.parametrize("name", [k for k, v in TAX.items() if isinstance(v, list)])
@pytest.mark.parametrize("field", ["code", "key", "bit"])
def test_identifiers_are_unique(name, field):
    values = [e[field] for e in TAX[name] if field in e]
    assert len(values) == len(set(values))
    assert len(values) in (0, len(TAX[name]))


def test_wire_codes_are_one_uppercase_base36_char():
    for name in ("situations", "headcounts", "injuries", "mobilities",
                 "urgencies", "resources", "statuses", "org_types", "availabilities"):
        for entry in TAX[name]:
            assert len(entry["code"]) == 1
            assert entry["code"] in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


@pytest.mark.parametrize("name", ["resources", "vulnerabilities"])
def test_bits_are_contiguous(name):
    assert [e["bit"] for e in TAX[name]] == list(range(len(TAX[name])))


def test_headcount_buckets_have_no_gaps_or_overlaps():
    buckets = TAX["headcounts"]
    assert buckets[0]["min"] == 1
    assert buckets[-1]["max"] is None
    for a, b in zip(buckets, buckets[1:]):
        assert b["min"] == a["max"] + 1
    for b in buckets:
        assert b["min"] <= b["estimate"] <= (b["max"] or float("inf"))


def test_fanout_rules_are_usable():
    vulnerable = {v["key"] for v in TAX["vulnerabilities"]}
    for r in TAX["resources"]:
        rule = r["fanout"]
        if rule["mode"] == "per_person":
            assert rule["ratio"] > 0 and rule["min"] >= 1
        else:
            assert rule["mode"] == "fixed" and rule["quantity"] >= 1
        if "if_vulnerable" in rule:
            assert rule["if_vulnerable"]["key"] in vulnerable
            assert rule["if_vulnerable"]["multiplier"] > 1


def test_locations_match_their_region():
    boxes = {"tamil_nadu": (8.0, 13.6, 76.2, 80.4), "bhopal": (23.0, 23.5, 77.1, 77.7)}
    assert {loc["region"] for loc in TAX["locations"]} == set(boxes)
    for loc in TAX["locations"]:
        south, north, west, east = boxes[loc["region"]]
        assert south <= loc["lat"] <= north and west <= loc["lon"] <= east
