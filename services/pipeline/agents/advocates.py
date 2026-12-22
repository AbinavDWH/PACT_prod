"""A4 Advocates: the nearest depots each make their case, in parallel.

This is for the dashboard only; the solver ignores it. There is one round, because Groq's free
plan allows 10 requests a minute and each run also needs triage, arbiter and narrator calls.
"""
import asyncio

from agents.event_broadcaster import EventBroadcaster
from agents.llm import Llm
from codec.taxonomy import RESOURCES

ADVOCATES = 3


def _offer_text(candidate: dict, needs: list[dict]) -> str:
    return ", ".join(
        f"{candidate['stock'][n['resource']]} {RESOURCES[n['resource']]['label']} in stock "
        f"({n['quantity']} needed)" for n in needs if n["resource"] in candidate["stock"])


async def run_advocates(candidates: list[dict], needs: list[dict], priority: str, *,
                        attempt: int, llm: Llm, events: EventBroadcaster) -> list[dict]:
    await events.emit_safely("A4", "agent.entered", {"attempt": attempt})

    async def argue(candidate: dict) -> tuple[dict, bool]:
        stock = _offer_text(candidate, needs)
        travel = f"{candidate['distance_km']} km away, about {candidate['eta_min']} min by road"
        text, simulated = await llm.write(
            role="You speak for one relief depot in a dispatch meeting. Say honestly, in the "
                 "first person plural, how well your depot fits this request.",
            facts=f"Request priority: {priority}\nTravel: {travel}\nStock: {stock}",
            fallback=f"We are {travel}. We have {stock}.")
        turn = {"provider_id": candidate["provider_id"], "text": text}
        await events.emit_safely("A4", "debate.turn", {"attempt": attempt, "round": 1, **turn})
        return turn, simulated

    results = await asyncio.gather(*(argue(c) for c in candidates[:ADVOCATES]))
    await events.emit_safely("A4", "agent.completed", {
        "attempt": attempt, "summary": f"{len(results)} depots made their case",
        "simulated": any(simulated for _, simulated in results)})
    return [turn for turn, _ in results]
