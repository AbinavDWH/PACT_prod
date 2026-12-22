"""A7 Redactor: the only view of a request that a reviewer sees before the reveal.

It copies named fields instead of deleting private ones, so a field added to requests later
stays private until someone lists it here.
"""
import re

from agents.event_broadcaster import EventBroadcaster
from agents.solver import public_option

_REQUEST_FIELDS = ("request_id", "situation", "injury", "mobility", "urgency", "vulnerabilities",
                   "transport", "created_at")
_LONG_NUMBER = re.compile(r"\+?\d(?:[\s().-]?\d){6,}")


def _clean(text: str) -> str:
    """Remove anything that looks like a phone number."""
    return _LONG_NUMBER.sub("[removed]", text)


def redact(request: dict, triage: dict, options: list[dict], recommendation: dict) -> dict:
    return {
        "request": {
            **{k: request[k] for k in _REQUEST_FIELDS if k in request},
            "headcount_estimate": int(request["headcount_estimate"]),
            "location": {"lat": round(float(request["lat"]), 2),
                         "lon": round(float(request["lon"]), 2)},
        },
        "needs": triage["needs"],
        "needs_assumed": triage["needs_assumed"],
        "priority": triage["priority"],
        "risk_score": triage["risk_score"],
        "summary": _clean(triage["summary"]),
        "options": [public_option(o) for o in options],
        "recommended_option_id": recommendation["recommended_option_id"],
        "reasoning": _clean(recommendation["reasoning"]),
    }


async def run_redactor(request: dict, triage: dict, options: list[dict], recommendation: dict, *,
                       attempt: int, events: EventBroadcaster) -> dict:
    await events.emit_safely("A7", "agent.entered", {"attempt": attempt})
    review = redact(request, triage, options, recommendation)
    await events.emit_safely("A7", "agent.completed", {
        "attempt": attempt, "simulated": False,
        "summary": "Review prepared with the location rounded and private fields left out"})
    return review
