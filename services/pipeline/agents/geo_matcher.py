"""A3 Geo Matcher: which depots could help, nearest first."""
import logging
import re

import httpx

from agents import tools
from agents.event_broadcaster import EventBroadcaster
from codec.taxonomy import LOCATIONS, RESOURCES

log = logging.getLogger(__name__)

NEAREST = 6  # always considered
MAX_CANDIDATES = 15  # after adding depots further away to cover missing stock
_ID = re.compile(r"[A-Z0-9_]{1,26}")


def _position(offer: dict) -> tuple[float, float] | None:
    if offer.get("lat") is not None and offer.get("lon") is not None:
        return float(offer["lat"]), float(offer["lon"])
    known = LOCATIONS.get(offer.get("location_code"))
    return (known["lat"], known["lon"]) if known else None


def _bitfield(codes) -> int:
    return sum(1 << RESOURCES[c]["bit"] for c in codes)


def select_offers(offers: list[dict], needs: list[dict], destination: tuple[float, float],
                  excluded_provider_ids: set[str]) -> list[dict]:
    """The nearest useful depots, then more until each need is covered if stock exists.

    Depots outside their own delivery radius are used only for stock nobody closer has.
    Stock comes from `inventory`: the saved bitfield is not updated when stock is used.
    """
    wanted = _bitfield(n["resource"] for n in needs)
    inside, outside = [], []
    for offer in offers:
        stock = {code: int(quantity) for code, quantity in (offer.get("inventory") or {}).items()
                 if code in RESOURCES and quantity > 0}
        if (not _bitfield(stock) & wanted or offer["provider_id"] in excluded_provider_ids
                or offer.get("availability") in ("unavailable", "U")):
            continue
        position = _position(offer)
        if position is None or not _ID.fullmatch(offer["provider_id"]):
            log.warning("offer %s skipped: no location or bad provider_id", offer["offer_id"])
            continue
        km = tools.haversine_km(position, destination)
        radius = offer.get("radius_km")
        reachable = radius is None or km <= radius
        (inside if reachable else outside).append({
            "offer_id": offer["offer_id"], "provider_id": offer["provider_id"],
            "name": offer.get("name") or offer["provider_id"], "position": position, "km": km,
            "outside_radius": not reachable,
            "stock": {n["resource"]: stock[n["resource"]] for n in needs
                      if n["resource"] in stock}})
    for group in (inside, outside):
        group.sort(key=lambda o: (o["km"], o["offer_id"]))

    chosen, spare = inside[:NEAREST], inside[NEAREST:] + outside
    for need in needs:
        code = need["resource"]
        for offer in list(spare):
            have = sum(o["stock"].get(code, 0) for o in chosen)
            if have >= need["quantity"] or len(chosen) >= MAX_CANDIDATES:
                break
            if code in offer["stock"]:
                chosen.append(offer)
                spare.remove(offer)
    return chosen


async def run_geo_match(offers: list[dict], needs: list[dict], destination: tuple[float, float],
                        *, attempt: int, excluded_provider_ids: set[str],
                        http: httpx.AsyncClient, events: EventBroadcaster) -> list[dict]:
    """Candidates sorted by drive time. They carry no coordinates."""
    await events.emit_safely("A3", "agent.entered", {"attempt": attempt})
    chosen = select_offers(offers, needs, destination, excluded_provider_ids)
    routes = await tools.get_road_routes(
        http, {o["offer_id"]: o["position"] for o in chosen}, destination)
    candidates = sorted(
        ({k: o[k] for k in ("offer_id", "provider_id", "name", "stock", "outside_radius")}
         | {"distance_km": routes[o["offer_id"]]["distance_km"],
            "eta_min": routes[o["offer_id"]]["eta_min"],
            "eta_simulated": routes[o["offer_id"]]["simulated"]} for o in chosen),
        key=lambda c: (c["eta_min"], c["offer_id"]))
    if candidates:
        first = candidates[0]
        summary = (f"{len(candidates)} depots can help; nearest is {first['provider_id']}, "
                   f"{first['distance_km']} km, {first['eta_min']} min")
    else:
        summary = "No depot has what is needed"
    await events.emit_safely("A3", "agent.completed", {
        "attempt": attempt, "summary": summary,
        "simulated": any(c["eta_simulated"] for c in candidates)})
    return candidates
