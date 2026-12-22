"""Splits one request into one need item per resource."""
import math

from .errors import FrameError
from .taxonomy import RESOURCES

MAX_QUANTITY = 99_999


def _estimate(rule: dict, people: int, vulnerabilities: list[str]) -> int:
    extra = rule.get("if_vulnerable")
    factor = extra["multiplier"] if extra and extra["key"] in vulnerabilities else 1
    if rule["mode"] == "fixed":
        return rule["quantity"] * factor
    return max(rule["min"], math.ceil(people * rule["ratio"] * factor))


def _exact(quantities: dict[str, int]) -> dict[str, int]:
    out = {}
    for name, quantity in quantities.items():
        code = next((c for c, r in RESOURCES.items() if name in (c, r["key"])), None)
        if code is None or code in out:
            raise FrameError("BAD_FIELD", "resource")
        if type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY:
            raise FrameError("BAD_FIELD", "quantity")
        out[code] = quantity
    return out


def fan_out(request: dict, quantities: dict[str, int] | None = None) -> list[dict]:
    """Return need items in taxonomy order for a decoded Q or N request.

    A Q frame has no room for quantities, so they are estimated from the headcount. Online
    `/needs` callers pass the amounts the user typed in `quantities`, keyed by resource key
    or code. Those are kept exactly, and a resource listed only there is still included.
    """
    if request["type"] == "N":
        exact, needs = {request["resource"]: request["quantity"]}, [request["resource"]]
    elif request["type"] == "Q":
        exact, needs = _exact(quantities or {}), request["needs"]
    else:
        raise ValueError(f"{request['type']} frames do not describe needs")
    return [
        {
            "resource": code,
            "resource_key": resource["key"],
            "unit": resource["unit"],
            "quantity": exact[code] if code in exact else _estimate(
                resource["fanout"], request["headcount_estimate"], request["vulnerabilities"]),
            "quantity_source": "exact" if code in exact else "estimated",
        }
        for code, resource in RESOURCES.items() if code in exact or code in needs
    ]
