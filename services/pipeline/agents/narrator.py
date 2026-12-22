"""A9 Narrator: a short bulletin about a plan that has already been committed."""
from agents.event_broadcaster import EventBroadcaster
from agents.llm import Llm
from codec.taxonomy import RESOURCES


async def run_narrator(option: dict, priority: str, *, attempt: int, llm: Llm,
                       events: EventBroadcaster) -> str:
    await events.emit_safely("A9", "agent.entered", {"attempt": attempt})
    totals: dict[str, int] = {}
    for a in option["allocations"]:
        totals[a["resource"]] = totals.get(a["resource"], 0) + a["quantity"]
    items = ", ".join(f"{q} {RESOURCES[code]['label']}" for code, q in totals.items())
    providers = ", ".join(sorted({a["provider_id"] for a in option["allocations"]}))
    text, simulated = await llm.write(
        role="You write dispatch bulletins for a disaster relief control room. Say what is "
             "being sent, by whom and when it should all have arrived.",
        facts=f"Priority: {priority}\nProviders: {providers}\nItems: {items}\n"
              f"Everything arrives within: {option['eta_min']} min\n"
              f"Share of needs covered: {round(option['coverage_ratio'] * 100)}%",
        fallback=f"{priority} dispatch committed. {providers} will deliver {items} within "
                 f"{option['eta_min']} min.")
    await events.emit_safely("A9", "agent.token", {"stream_id": f"A9-{attempt}", "text": text})
    await events.emit_safely("A9", "agent.completed", {
        "attempt": attempt, "summary": "Bulletin ready", "simulated": simulated})
    return text
