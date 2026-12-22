"""Turns a C-04 CreateNeedRequest into the same shape as a decoded Q frame."""
from codec import FrameError
from codec.taxonomy import LOCATIONS, TAXONOMY

_CHOICES = {"situation": "situations", "injury": "injuries", "mobility": "mobilities",
            "urgency": "urgencies"}
_VULNERABILITIES = {v["key"] for v in TAXONOMY["vulnerabilities"]}


def _number(value, field: str, low: float, high: float) -> float:
    if type(value) not in (int, float) or not low <= value <= high:
        raise FrameError("BAD_FIELD", field)
    return value


def _choice(need: dict, field: str) -> str:
    """C-04 allows either the one-character code or the key."""
    for entry in TAXONOMY[_CHOICES[field]]:
        if need.get(field) in (entry["code"], entry["key"]):
            return entry["key"]
    raise FrameError("BAD_FIELD", field)


def _headcount(need: dict) -> int:
    bucket = next((h for h in TAXONOMY["headcounts"] if h["code"] == need.get("headcount")), None)
    if bucket is None:
        raise FrameError("BAD_FIELD", "headcount")
    exact = need.get("headcount_estimate", bucket["estimate"])
    if type(exact) is not int or not 1 <= exact <= 10_000:
        raise FrameError("BAD_FIELD", "headcount_estimate")
    return exact


def _location(need: dict) -> dict:
    """GPS wins over a location code. Neither is an error: v1 guessed a city instead."""
    code = need.get("location_code")
    if code is not None and code not in LOCATIONS:
        raise FrameError("BAD_FIELD", "location_code")
    if need.get("lat") is not None or need.get("lon") is not None:
        lat = _number(need.get("lat"), "lat", -90, 90)
        lon = _number(need.get("lon"), "lon", -180, 180)
        accuracy = need.get("accuracy_m")
        if accuracy is not None:
            _number(accuracy, "accuracy_m", 0, 1e7)
        return {"location_code": code, "lat": lat, "lon": lon, "accuracy_m": accuracy}
    if code is None:
        raise FrameError("BAD_FIELD", "location")
    known = LOCATIONS[code]
    return {"location_code": code, "lat": known["lat"], "lon": known["lon"], "accuracy_m": None}


def normalize_need(need: dict) -> tuple[dict, dict[str, int]]:
    """Return (request, exact quantities by resource code)."""
    vulnerabilities = need.get("vulnerabilities", [])
    if not isinstance(vulnerabilities, list) or any(
            not isinstance(v, str) or v not in _VULNERABILITIES for v in vulnerabilities):
        raise FrameError("BAD_FIELD", "vulnerabilities")
    resources = need.get("resources")
    if not isinstance(resources, list) or not resources:
        raise FrameError("BAD_FIELD", "resources")
    quantities = {}
    for item in resources:
        if not isinstance(item, dict) or not isinstance(item.get("resource"), str) \
                or item["resource"] in quantities:
            raise FrameError("BAD_FIELD", "resource")
        quantities[item["resource"]] = item.get("quantity")
    request = {
        "type": "Q",
        **{field: _choice(need, field) for field in _CHOICES},
        "headcount_estimate": _headcount(need),
        "vulnerabilities": sorted(set(vulnerabilities)),
        "needs": [],
        **_location(need),
    }
    return request, quantities
