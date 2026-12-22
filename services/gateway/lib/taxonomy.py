"""Lightweight taxonomy loader and resource bitfield encoder for PACT v2 gateway."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

# Mirror of shared/taxonomy.json v2.0.0 resource bit assignments for Lambda ZIP fallback.
# Unit tests assert byte-for-byte parity with shared/taxonomy.json.
_FALLBACK_RESOURCE_BITS: dict[str, int] = {
    "F": 0,
    "W": 1,
    "M": 2,
    "T": 3,
    "B": 4,
    "H": 5,
    "X": 6,
    "V": 7,
    "P": 8,
    "I": 9,
    "D": 10,
    "E": 11,
}

_FALLBACK_RESOURCE_KEY_TO_CODE: dict[str, str] = {
    "food_kits": "F",
    "water_kits": "W",
    "medical_kits": "M",
    "tents": "T",
    "blankets": "B",
    "hygiene_kits": "H",
    "rescue_team": "X",
    "evac_transport": "V",
    "power_kits": "P",
    "infant_kits": "I",
    "medical_team": "D",
    "heavy_equipment": "E",
}

_FALLBACK_STATUS_CODE_TO_KEY: dict[str, str] = {
    "0": "assigned",
    "1": "dispatched",
    "2": "in_transit",
    "3": "delivered",
    "4": "blocked",
    "5": "cancelled",
    "6": "self_resolved",
    "7": "still_waiting",
}

_cached_taxonomy: dict[str, Any] | None = None


def load_taxonomy() -> dict[str, Any]:
    """Load shared/taxonomy.json when present (repo or bundled), else built-in v2.0.0 mirror."""
    global _cached_taxonomy
    if _cached_taxonomy is not None:
        return _cached_taxonomy

    here = Path(__file__).resolve()
    candidates = (
        here.with_name("taxonomy.json"),
        here.parents[3] / "shared" / "taxonomy.json" if len(here.parents) > 3 else None,
    )
    for path in candidates:
        if path is not None and path.is_file():
            _cached_taxonomy = json.loads(path.read_text(encoding="utf-8"))
            return _cached_taxonomy

    _cached_taxonomy = {
        "version": "2.0.0",
        "resources": [
            {"bit": bit, "code": code, "key": key}
            for key, code in _FALLBACK_RESOURCE_KEY_TO_CODE.items()
            for bit in (_FALLBACK_RESOURCE_BITS[code],)
        ],
        "statuses": [
            {"code": code, "key": key} for code, key in _FALLBACK_STATUS_CODE_TO_KEY.items()
        ],
    }
    return _cached_taxonomy


def get_resource_bits() -> tuple[dict[str, int], dict[str, str]]:
    """Return (code->bit, key->code) maps derived from taxonomy."""
    tax = load_taxonomy()
    code_to_bit: dict[str, int] = {}
    key_to_code: dict[str, str] = {}
    for entry in tax["resources"]:
        code = str(entry["code"])
        key = str(entry["key"])
        code_to_bit[code] = int(entry["bit"])
        key_to_code[key] = code
    return code_to_bit, key_to_code


def get_status_maps() -> tuple[dict[str, str], dict[str, str]]:
    """Return (code->key, key->code) status maps derived from taxonomy."""
    tax = load_taxonomy()
    code_to_key = {str(s["code"]): str(s["key"]) for s in tax["statuses"]}
    key_to_code = {str(s["key"]): str(s["code"]) for s in tax["statuses"]}
    return code_to_key, key_to_code


def resolve_resource_code(name: str) -> str:
    """Resolve either a 1-char resource code or canonical taxonomy key to its 1-char code."""
    code_to_bit, key_to_code = get_resource_bits()
    if name in code_to_bit:
        return name
    if name in key_to_code:
        return key_to_code[name]
    raise ValueError(f"Unknown resource '{name}'")


def compute_resource_bitfield(inventory: dict[str, int | float | Decimal]) -> int:
    """Compute integer bitmask (1 << bit_index) for every resource with quantity > 0.

    Accepts either 1-character resource codes (e.g. 'W') or taxonomy keys (e.g. 'water_kits').
    Rejects unknown resource keys and negative quantities with ValueError.
    """
    if not isinstance(inventory, dict):
        raise ValueError("Inventory must be an object mapping resource keys to quantities")

    code_to_bit, key_to_code = get_resource_bits()
    bitfield = 0
    for raw_key, raw_qty in inventory.items():
        if not isinstance(raw_key, str):
            raise ValueError("Resource key must be a string")
        if raw_key in code_to_bit:
            code = raw_key
        elif raw_key in key_to_code:
            code = key_to_code[raw_key]
        else:
            raise ValueError(f"Unknown resource key '{raw_key}'")

        if isinstance(raw_qty, bool) or not isinstance(raw_qty, (int, float, Decimal)):
            raise ValueError(f"Invalid quantity for resource '{raw_key}'")
        if raw_qty < 0:
            raise ValueError(f"Negative quantity not allowed for resource '{raw_key}'")
        if raw_qty > 0:
            bitfield |= 1 << code_to_bit[code]
    return bitfield


def bitfield_to_base36(bitfield: int) -> str:
    """Encode an integer bitfield (0..4095) as a 3-char uppercase base36 string."""
    if bitfield < 0:
        raise ValueError("Bitfield must be non-negative")
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    if bitfield == 0:
        return "000"
    chars: list[str] = []
    n = bitfield
    while n > 0:
        n, rem = divmod(n, 36)
        chars.append(alphabet[rem])
    return "".join(reversed(chars)).rjust(3, "0")
