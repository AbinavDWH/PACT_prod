"""Loads shared/taxonomy.json.

In the Lambda layer, taxonomy.json is copied next to this file. In the repo it is read
from shared/, so there is only one copy to edit.
"""
import json
from pathlib import Path

_HERE = Path(__file__).resolve()


def _load() -> dict:
    bundled = _HERE.with_name("taxonomy.json")
    path = bundled if bundled.exists() else _HERE.parents[3] / "shared" / "taxonomy.json"
    return json.loads(path.read_text(encoding="utf-8"))


TAXONOMY = _load()


def by_code(table: str) -> dict[str, dict]:
    return {entry["code"]: entry for entry in TAXONOMY[table]}


RESOURCES = by_code("resources")
LOCATIONS = by_code("locations")
