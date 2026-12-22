"""A5 Solver: three plans worked out by arithmetic only.

fastest          Only depots arriving within 30 minutes of the first one. May be partial.
max_coverage     As much as stock allows, from the quickest depots that have it.
least_depleting  As much as stock allows, from the depots with the most of each item.
"""
import math

from agents.event_broadcaster import EventBroadcaster

OPTION_IDS = ("fastest", "max_coverage", "least_depleting")
FASTEST_WINDOW_MIN = 30


def _build(option_id: str, needs: list[dict], candidates: list[dict], order) -> dict:
    allocations, used, ratios = [], set(), []
    for need in needs:
        code, missing = need["resource"], need["quantity"]
        for candidate in sorted(candidates, key=lambda c: order(c, code)):
            quantity = min(missing, candidate["stock"].get(code, 0))
            if quantity > 0:
                allocations.append({
                    "offer_id": candidate["offer_id"], "provider_id": candidate["provider_id"],
                    "resource": code, "quantity": quantity})
                used.add(candidate["offer_id"])
                missing -= quantity
        ratios.append(1 - missing / need["quantity"])
    return {
        "option_id": option_id,
        "allocations": allocations,
        # Averaged per need, so 100 litres of water cannot hide a missing doctor. Rounded
        # down, so only a complete plan shows 1.0.
        "coverage_ratio": math.floor(sum(ratios) / len(ratios) * 100 + 1e-9) / 100,
        "eta_min": max(c["eta_min"] for c in candidates if c["offer_id"] in used),
    }


def solve(needs: list[dict], candidates: list[dict],
          pinned_provider_id: str | None = None) -> list[dict]:
    """Return the three options in OPTION_IDS order. A pinned provider is used first in each."""
    if not needs or not candidates:
        raise ValueError("the solver needs at least one need and one candidate")
    if pinned_provider_id and all(c["provider_id"] != pinned_provider_id for c in candidates):
        raise ValueError("the pinned provider is not a candidate")

    def pinned_last(candidate: dict) -> bool:
        return candidate["provider_id"] != pinned_provider_id  # False sorts first

    def quickest(candidate: dict, code: str) -> tuple:
        return pinned_last(candidate), candidate["eta_min"], candidate["offer_id"]

    def biggest(candidate: dict, code: str) -> tuple:
        return (pinned_last(candidate), -candidate["stock"].get(code, 0), candidate["eta_min"],
                candidate["offer_id"])

    deadline = min(c["eta_min"] for c in candidates) + FASTEST_WINDOW_MIN
    quick = [c for c in candidates if c["eta_min"] <= deadline or not pinned_last(c)]
    return [_build("fastest", needs, quick, quickest),
            _build("max_coverage", needs, candidates, quickest),
            _build("least_depleting", needs, candidates, biggest)]


def public_option(option: dict) -> dict:
    """The event-contract shape: no offer ids, one line per provider and resource."""
    totals: dict[tuple[str, str], int] = {}
    for a in option["allocations"]:
        key = a["provider_id"], a["resource"]
        totals[key] = totals.get(key, 0) + a["quantity"]
    return {**option, "allocations": [
        {"provider_id": provider, "resource": code, "quantity": quantity}
        for (provider, code), quantity in totals.items()]}


async def run_solver(needs: list[dict], candidates: list[dict], *, attempt: int,
                     pinned_provider_id: str | None, events: EventBroadcaster) -> list[dict]:
    await events.emit_safely("A5", "agent.entered", {"attempt": attempt})
    options = solve(needs, candidates, pinned_provider_id)
    await events.emit_safely("A5", "options.proposed", {
        "attempt": attempt, "options": [public_option(o) for o in options]})
    best = max(o["coverage_ratio"] for o in options)
    await events.emit_safely("A5", "agent.completed", {
        "attempt": attempt, "simulated": False,
        "summary": f"3 plans ready; best coverage {math.floor(best * 100 + 1e-9)}%"})
    return options
