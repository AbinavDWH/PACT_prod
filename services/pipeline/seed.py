"""Add the demo depots to the offers table. Safe to run at any time.

    python services/pipeline/seed.py --table pact-v2-offers-staging [--phones phones.json]

Depots that already exist are never changed, so live stock is not reset. No phone numbers are
included, because dispatch texts would reach whoever owns them. To test those texts, pass a
file you do not commit: {"NGO_TN_RED_CROSS": "+91..."}. It only sets the phone numbers.
"""
import argparse
import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

from codec import base36_encode
from codec.taxonomy import RESOURCES

# provider_id, name, org type, lat, lon, delivery radius in km, stock by resource code
DEPOTS = [
    ("HOSPITAL_CHENNAI_RGGGH", "Chennai Central Medical Hub", "hospital", "13.0827", "80.2707",
     40, {"M": 1200, "I": 400, "D": 10, "V": 12, "H": 800}),
    ("NGO_TN_RED_CROSS", "Egmore Emergency Depot", "red_cross", "13.0732", "80.2609",
     50, {"F": 2500, "W": 5000, "B": 1800, "T": 250, "H": 1000, "V": 8}),
    ("TNDRF_ARAKKONAM_CHENNAI", "TNDRF Coastal and Flood Rescue Base", "government", "13.04",
     "80.22", 150, {"X": 15, "V": 25, "E": 10, "P": 20, "D": 6}),
    ("CSR_TATA_SOUTH_HUB", "Guindy Industrial Warehouse", "csr", "13.0067", "80.2025",
     80, {"F": 8000, "W": 15000, "T": 800, "B": 4000, "P": 50, "V": 20}),
    ("COIMBATORE_GHAT_RESCUE", "Coimbatore Logistics Hub", "ngo", "11.0168", "76.9558",
     100, {"F": 1500, "W": 3000, "T": 200, "B": 1000, "M": 500, "X": 6}),
    ("MADURAI_TRAUMA_HUB", "Madurai Medical Logistics Center", "hospital", "9.9252", "78.1198",
     90, {"M": 900, "F": 1200, "W": 2500, "D": 5, "V": 6}),
    ("NGO_ALPHA", "Bhopal North Camp Depot", "red_cross", "23.265", "77.405",
     30, {"F": 650, "W": 1200, "M": 250, "B": 400, "H": 300, "V": 5}),
    ("CSR_BETA", "Bhopal South Logistics Park", "csr", "23.22", "77.44",
     60, {"F": 3500, "W": 7000, "T": 300, "B": 1200, "P": 25, "V": 12}),
    ("NDRF_SQUAD_07", "Bhopal North Airbase", "government", "23.28", "77.39",
     120, {"X": 8, "V": 15, "D": 4, "E": 6, "P": 10}),
    ("HOSPITAL_APEX", "Bhopal Central Medical Enclave", "hospital", "23.255", "77.418",
     25, {"M": 800, "I": 250, "D": 6, "V": 8, "H": 500}),
    ("VOLUNTEER_CORPS", "Bhopal Community Center", "volunteer", "23.235", "77.43",
     20, {"F": 400, "W": 900, "B": 600, "H": 350, "I": 80}),
]
_E164 = re.compile(r"\+[1-9]\d{7,14}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def depot_items() -> list[dict]:
    """The depots as POST /offers stores them. offer_id is the provider_id, so it is stable."""
    items, now = [], _now()
    for provider_id, name, org_type, lat, lon, radius_km, stock in DEPOTS:
        bitfield = sum(1 << RESOURCES[code]["bit"] for code in stock)
        items.append({
            "offer_id": provider_id, "provider_id": provider_id, "name": name,
            "org_type": org_type, "lat": Decimal(lat), "lon": Decimal(lon),
            "radius_km": radius_km, "inventory": dict(stock),
            "resources": [{"resource": c, "quantity": q} for c, q in stock.items()],
            "resource_bitfield": bitfield, "resource_bitfield_code": base36_encode(bitfield, 3),
            "availability": "available", "created_at": now, "updated_at": now})
    return items


def seed(table) -> tuple[list[str], list[str]]:
    """Returns the ids that were (added, already there)."""
    added, kept = [], []
    for item in depot_items():
        try:
            table.put_item(Item=item, ConditionExpression="attribute_not_exists(offer_id)")
            added.append(item["offer_id"])
        except ClientError as err:
            if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            kept.append(item["offer_id"])
    return added, kept


def set_phones(table, phones: dict[str, str]) -> None:
    known = {depot[0] for depot in DEPOTS}
    for provider_id, phone in phones.items():
        if provider_id not in known or not _E164.fullmatch(phone):
            raise ValueError(f"{provider_id}: unknown depot, or its phone is not like +91...")
    for provider_id, phone in phones.items():
        table.update_item(
            Key={"offer_id": provider_id},
            UpdateExpression="SET phone_e164 = :p, updated_at = :now",
            ConditionExpression="attribute_exists(offer_id)",
            ExpressionAttributeValues={":p": phone, ":now": _now()})


def main() -> None:
    parser = argparse.ArgumentParser(description="Add the demo depots without touching live stock.")
    parser.add_argument("--table", required=True, help="offers table name")
    parser.add_argument("--region", default="ap-south-1")
    parser.add_argument("--phones", type=Path, help="JSON file of provider_id to phone number")
    args = parser.parse_args()
    table = boto3.resource("dynamodb", region_name=args.region).Table(args.table)
    added, kept = seed(table)
    print(f"Added {len(added)} depots, left {len(kept)} existing ones unchanged.")
    if args.phones:
        phones = json.loads(args.phones.read_text(encoding="utf-8"))
        set_phones(table, phones)
        print(f"Set {len(phones)} phone numbers.")


if __name__ == "__main__":
    main()
