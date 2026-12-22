"""Depot seeder (ADH-10)."""
import json
import re
import sys

import pytest

import seed
from agents.geo_matcher import select_offers
from codec.taxonomy import LOCATIONS, RESOURCES, TAXONOMY


def rows(table):
    return {r["offer_id"]: r for r in table.scan()["Items"]}


def test_seeding_again_keeps_live_stock(tables):
    table = tables["OffersTable"]
    added, kept = seed.seed(table)
    assert (len(added), kept) == (11, [])
    table.update_item(Key={"offer_id": "NGO_ALPHA"}, UpdateExpression="SET inventory.W = :n",
                      ExpressionAttributeValues={":n": 3})
    table.delete_item(Key={"offer_id": "CSR_BETA"})
    before = rows(table)
    added, kept = seed.seed(table)
    assert (added, len(kept)) == (["CSR_BETA"], 10)
    after = rows(table)
    assert after["NGO_ALPHA"]["inventory"]["W"] == 3
    assert {k: v for k, v in after.items() if k != "CSR_BETA"} == before


def test_items_are_valid():
    for item in seed.depot_items():
        assert re.fullmatch(r"[A-Z0-9_]{1,26}", item["offer_id"])
        assert item["org_type"] in {o["key"] for o in TAXONOMY["org_types"]}
        assert set(item["inventory"]) <= set(RESOURCES)
        assert len(item["resource_bitfield_code"]) == 3
        assert "phone" not in json.dumps(item, default=str)


@pytest.mark.parametrize("place", LOCATIONS.values(), ids=LOCATIONS)
def test_every_resource_can_be_found_from_every_location(place):
    needs = [{"resource": code, "quantity": 1} for code in RESOURCES]
    chosen = select_offers(seed.depot_items(), needs, (place["lat"], place["lon"]), set())
    assert {code for c in chosen for code in c["stock"]} == set(RESOURCES)


def test_phones_change_nothing_else(tables, tmp_path, monkeypatch, capsys):
    phones = tmp_path / "phones.json"
    phones.write_text('{"NGO_ALPHA": "+15555550123"}')
    monkeypatch.setattr(sys, "argv", ["seed.py", "--table", "OffersTable", "--phones", str(phones)])
    seed.main()
    items = rows(tables["OffersTable"])
    assert items["NGO_ALPHA"]["phone_e164"] == "+15555550123"
    assert sum("phone_e164" in i for i in items.values()) == 1
    assert "+1555" not in capsys.readouterr().out
    for bad in ({"NOBODY": "+15555550123"}, {"NGO_ALPHA": "12345"}):
        with pytest.raises(ValueError):
            seed.set_phones(tables["OffersTable"], bad)
