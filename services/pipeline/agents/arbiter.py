"""A6 Arbiter: recommends one of the solver's plans.

The AI may only name one of the three option ids. It never sees or returns a quantity to
allocate, and any other answer is replaced by the rule in `rule_choice`.
"""
from agents.event_broadcaster import EventBroadcaster
from agents.llm import Llm
from agents.solver import OPTION_IDS

# Below this, the quickest plan leaves too much out, even for a P1.
MIN_FAST_COVERAGE = 0.5


def rule_choice(options: list[dict], priority: str) -> tuple[str, str]:
    by_id = {o["option_id"]: o for o in options}
    if priority == "P1":
        if by_id["fastest"]["coverage_ratio"] >= MIN_FAST_COVERAGE:
            return "fastest", "This is a P1 request, so the quickest help comes first."
        return "max_coverage", ("This is a P1 request, but the quickest plan leaves too much "
                                "out, so the fullest plan is better.")
    if priority == "P2":
        return "max_coverage", "This is a P2 request, so covering all the needs comes first."
    return "least_depleting", (f"This is a {priority} request, so it should draw on the depots "
                               "with the most stock.")


async def run_arbiter(options: list[dict], triage: dict, *, attempt: int, llm: Llm,
                      events: EventBroadcaster) -> dict:
    await events.emit_safely("A6", "agent.entered", {"attempt": attempt})
    option_id, reasoning = rule_choice(options, triage["priority"])
    simulated = False
    if all(o["allocations"] == options[0]["allocations"] for o in options):
        reasoning = "All three plans use the same depots and stock, so there is nothing to weigh."
    else:
        facts = "\n".join(
            [f"Request priority: {triage['priority']}, risk score {triage['risk_score']} out of 10",
             f"Flood risk: {triage['weather']['flood_risk']}"]
            + [f"Plan {o['option_id']}: covers {round(o['coverage_ratio'] * 100)}% of needs, all "
               f"delivered in {o['eta_min']} min, "
               f"{len({a['offer_id'] for a in o['allocations']})} depots" for o in options])
        option_id, reasoning, simulated = await llm.choose(
            role="You advise a disaster relief dispatcher. Recommend one plan. For P1, favour "
                 "speed unless it leaves out most needs. For P2, favour coverage. For P3 and "
                 "P4, favour sparing depot stock.",
            facts=facts, choices=OPTION_IDS, fallback=(option_id, reasoning))
    await events.emit_safely("A6", "agent.token", {"stream_id": f"A6-{attempt}", "text": reasoning})
    await events.emit_safely("A6", "agent.completed", {
        "attempt": attempt, "summary": f"Recommends {option_id}", "simulated": simulated})
    return {"recommended_option_id": option_id, "reasoning": reasoning}
