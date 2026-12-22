"""A2 Triage: a deterministic risk score, plus a short explanation for the dashboard."""
import httpx

from agents import tools
from agents.event_broadcaster import EventBroadcaster
from agents.llm import Llm
from codec.taxonomy import RESOURCES, TAXONOMY

URGENCY_SCORE = {"low": 2.0, "medium": 4.0, "high": 6.5, "critical": 8.0}
# Injuries set a floor: a critical patient is urgent whatever the sender picked.
INJURY_FLOOR = {"serious": 6.5, "critical": 8.0, "fatalities": 8.0}
CUT_OFF = {"trapped", "waterbound", "rooftop", "basement"}
PRIORITIES = ((8.0, "P1"), (6.0, "P2"), (4.0, "P3"), (0.0, "P4"))
_TOKEN_CHARS = 80
_LABELS = {table: {e["key"]: e["label"] for e in TAXONOMY[table]}
           for table in ("situations", "injuries", "mobilities", "urgencies", "vulnerabilities")}
_SEVERITY = {s["key"]: s["severity_base"] for s in TAXONOMY["situations"]}


def risk_score(request: dict, flood_risk: str) -> float:
    score = max(URGENCY_SCORE[request["urgency"]], INJURY_FLOOR.get(request["injury"], 0.0))
    if request["mobility"] in CUT_OFF:
        score += 1.5
    if _SEVERITY[request["situation"]] >= 9:
        score += 1.0
    if flood_risk in ("high", "severe"):
        score += 1.0
    score += min(2.0, 0.7 * len(request["vulnerabilities"]))
    return round(min(10.0, score), 1)


def priority(score: float) -> str:
    return next(name for floor, name in PRIORITIES if score >= floor)


def needs_to_plan(request: dict) -> tuple[list[dict], bool]:
    """Return (needs, assumed). An SOS that ticks no needs still gets a team sent to check."""
    if request["needs"]:
        return [{"resource": n["resource"], "quantity": int(n["quantity"])}
                for n in request["needs"]], False
    codes = ["X"] + (["D"] if request["injury"] in INJURY_FLOOR else [])
    return [{"resource": code, "quantity": 1} for code in codes], True


def _facts(request: dict, needs: list[dict], assumed: bool, weather: dict, level: str,
           score: float) -> str:
    """Categories only: no id, location or free-text notes leave for the AI service."""
    vulnerable = [_LABELS["vulnerabilities"][v] for v in request["vulnerabilities"]]
    rain = ("unknown" if weather["simulated"] else
            f"{weather['rain_past_24h_mm']} mm in the past 24 h, "
            f"{weather['rain_next_24h_mm']} mm expected in the next 24 h")
    return "\n".join([
        f"Priority: {level}, risk score {score} out of 10",
        f"Situation: {_LABELS['situations'][request['situation']]}",
        f"People: about {int(request['headcount_estimate'])}",
        f"Injuries: {_LABELS['injuries'][request['injury']]}",
        f"Mobility: {_LABELS['mobilities'][request['mobility']]}",
        f"Urgency: {_LABELS['urgencies'][request['urgency']]}",
        f"Vulnerable people: {', '.join(vulnerable) or 'none reported'}",
        "Needs: " + ("none listed, sending a team to assess" if assumed else
                     ", ".join(RESOURCES[n["resource"]]["label"] for n in needs)),
        f"Rain: {rain}",
        f"Flood risk: {weather['flood_risk']}",
    ])


async def run_triage(request: dict, *, attempt: int, http: httpx.AsyncClient, llm: Llm,
                     events: EventBroadcaster) -> dict:
    await events.emit_safely("A2", "agent.entered", {"attempt": attempt})
    weather = await tools.get_weather_and_flood_risk(
        http, float(request["lat"]), float(request["lon"]))
    score = risk_score(request, weather["flood_risk"])
    level = priority(score)
    needs, assumed = needs_to_plan(request)
    fallback = (f"{level}: {_LABELS['situations'][request['situation']]}, about "
                f"{int(request['headcount_estimate'])} people. "
                f"{_LABELS['injuries'][request['injury']]}; "
                f"{_LABELS['mobilities'][request['mobility']].lower()}. "
                f"Flood risk {weather['flood_risk']}.")
    text, simulated = await llm.write(
        role="You are the triage officer of a disaster relief team. Explain to the dispatcher "
             "why this request has its priority and what the main danger is.",
        facts=_facts(request, needs, assumed, weather, level, score), fallback=fallback)
    for start in range(0, len(text), _TOKEN_CHARS):
        await events.emit_safely("A2", "agent.token", {
            "stream_id": f"A2-{attempt}", "text": text[start:start + _TOKEN_CHARS]})
    summary = f"{level}, risk {score}/10, flood risk {weather['flood_risk']}"
    if assumed:
        summary += "; no needs listed, so a team is sent to assess"
    await events.emit_safely("A2", "agent.completed", {
        "attempt": attempt, "summary": summary, "simulated": simulated or weather["simulated"]})
    return {"priority": level, "risk_score": score, "summary": text, "weather": weather,
            "needs": needs, "needs_assumed": assumed}
