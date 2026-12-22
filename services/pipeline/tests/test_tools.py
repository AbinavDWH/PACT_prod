"""Weather and route lookups (ADH-05). Answers copy the shape of real ones; no network."""
import asyncio
import logging
import time

import httpx
import pytest

from agents import tools

CHENNAI = (13.08271, 80.27074)
DEPOTS = {"NEAR": (13.07321, 80.26091), "MADURAI": (9.92521, 78.11981)}
HOURS = [f"2026-12-{21 + (9 + i) // 24}T{(9 + i) % 24:02d}:00" for i in range(48)]


def weather(past=0.0, ahead=0.0, gust=20.0, code=1):
    return {"current": {"time": "2026-12-22T08:15", "precipitation": 0.0,
                        "wind_speed_10m": 12.8, "wind_gusts_10m": gust, "weather_code": code},
            "hourly": {"time": HOURS, "precipitation": [past / 24] * 24 + [ahead / 24] * 24}}


def square(past, ahead):
    return {"daily": {"river_discharge": [past] * 30 + [ahead] * 3}}


def river(past=100.0, ahead=100.0):
    """A river in one of the 9 squares, with the point itself on dry land."""
    return [square(None, None)] * 4 + [square(0.4, 0.5)] + [square(past, ahead)] * 4


def table(durations=((145.9,), (22099.7,)), snaps=(4, 1), victim_snap=77, code="Ok"):
    return {"code": code, "destinations": [{"distance": victim_snap}],
            "sources": [{"distance": s} for s in snaps],
            "distances": [[1546], [453314.1]], "durations": [list(d) for d in durations]}


class Web:
    """Answers by host. A value may be JSON, a status code or an exception."""

    def __init__(self, **answers):
        self.answers, self.requests = answers, []

    def __call__(self, request):
        self.requests.append(request)
        host = request.url.host
        name = "flood" if "flood" in host else "weather" if "meteo" in host else "osrm"
        answer = self.answers[name]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer)
        if isinstance(answer, str):
            return httpx.Response(200, text=answer)
        return httpx.Response(200, json=answer)


def run(web, call):
    async def main():
        async with httpx.AsyncClient(transport=httpx.MockTransport(web)) as client:
            return await call(client)
    return asyncio.run(main())


def risk(web):
    return run(web, lambda c: tools.get_weather_and_flood_risk(c, *CHENNAI))


def routes(web, origins=DEPOTS):
    return run(web, lambda c: tools.get_road_routes(c, origins, CHENNAI))


def test_calm_weather():
    assert risk(Web(weather=weather(past=2.4), flood=river())) == {
        "rain_past_24h_mm": 2.4, "rain_next_24h_mm": 0.0, "wind_kmh": 12.8, "gust_kmh": 20.0,
        "river_rise": 1.0, "hazards": [], "flood_risk": "low", "simulated": False}


@pytest.mark.parametrize("past,ahead,flow,expected", [
    (64.4, 0, 100, "low"), (64.6, 0, 100, "moderate"), (0, 116, 100, "high"),
    (210, 0, 100, "severe"), (0, 0, 160, "moderate"), (0, 0, 300, "high"),
    (210, 0, 160, "severe")])
def test_flood_risk_takes_the_worse_of_rain_and_river(past, ahead, flow, expected):
    assert risk(Web(weather=weather(past, ahead), flood=river(ahead=flow)))[
        "flood_risk"] == expected


def test_rivers_in_neighbouring_squares_are_checked():
    web = Web(weather=weather(), flood=[square(50, 60)] * 8 + [square(1000, 3500)])
    assert risk(web)["river_rise"] == 3.5
    [params] = [r.url.params for r in web.requests if "flood" in r.url.host]
    lats, lons = params["latitude"].split(","), params["longitude"].split(",")
    assert len(set(zip(lats, lons, strict=True))) == 9
    assert (min(lats), max(lats), min(lons), max(lons)) == ("13.03", "13.13", "80.22", "80.32")


def test_hazards():
    result = risk(Web(weather=weather(past=120, gust=90, code=95), flood=river(ahead=400)))
    assert result["hazards"] == ["heavy_rain", "strong_wind", "thunderstorm", "river_rising"]


@pytest.mark.parametrize("flood", [
    river(None, None), river(ahead=None), river(0.5, 5.0), [{"daily": {}}], {}, 500])
def test_missing_or_tiny_river_is_unknown_not_safe(flood):
    result = risk(Web(weather=weather(past=70), flood=flood))
    assert (result["river_rise"], result["flood_risk"], result["simulated"]) == (
        None, "moderate", False)


@pytest.mark.parametrize("bad", [
    503, "not json", {}, {"current": None}, httpx.ConnectError("x"), httpx.ReadTimeout("x")])
def test_weather_failure_is_labelled_and_invents_nothing(bad):
    result = risk(Web(weather=bad, flood=river()))
    assert (result["simulated"], result["flood_risk"]) == (True, "unknown")
    assert result["rain_past_24h_mm"] is result["wind_kmh"] is None
    assert risk(Web(weather=bad, flood=river(ahead=300)))["flood_risk"] == "high"


def test_real_routes_come_from_one_request():
    web = Web(osrm=table())
    assert routes(web) == {
        "NEAR": {"distance_km": 1.5, "eta_min": 3, "simulated": False},
        "MADURAI": {"distance_km": 453.3, "eta_min": 369, "simulated": False}}
    [request] = web.requests
    assert request.url.path == "/table/v1/driving/80.27,13.08;80.26,13.07;78.12,9.93"
    assert dict(request.url.params) == {
        "sources": "1;2", "destinations": "0", "annotations": "duration,distance"}


@pytest.mark.parametrize("answer", [
    table(durations=((145.9,), (None,))), table(snaps=(4, 563_263))])
def test_unroutable_depot_is_estimated_and_the_rest_stay_real(answer):
    result = routes(Web(osrm=answer))
    assert result["NEAR"]["simulated"] is False
    assert result["MADURAI"]["simulated"] is True
    assert 550 < result["MADURAI"]["distance_km"] < 650


@pytest.mark.parametrize("bad", [
    table(victim_snap=563_263), {"code": "NoTable"}, {"code": "Ok"}, 429, "x",
    httpx.ConnectError("x")])
def test_route_failure_estimates_every_depot(bad):
    result = routes(Web(osrm=bad))
    assert list(result) == list(DEPOTS)
    assert all(r["simulated"] and r["eta_min"] >= 1 for r in result.values())
    assert result["NEAR"]["eta_min"] < result["MADURAI"]["eta_min"]
    assert result == routes(Web(osrm=bad))


def test_no_depots_makes_no_request():
    web = Web(osrm=table())
    assert routes(web, {}) == {} and web.requests == []


def test_slow_services_are_cut_off(monkeypatch):
    monkeypatch.setattr(tools, "TIMEOUT_SECONDS", 0.05)

    async def slow(request):
        await asyncio.sleep(5)

    started = time.monotonic()
    assert risk(slow)["simulated"] is True
    assert all(r["simulated"] for r in routes(slow).values())
    assert time.monotonic() - started < 1


def test_exact_coordinates_are_never_sent_or_logged(caplog):
    caplog.set_level(logging.DEBUG)
    web = Web(weather=500, flood=500, osrm=500)
    risk(web)
    routes(web)
    sent = " ".join(str(r.url) for r in web.requests)
    assert len(web.requests) == 3 and "13.08" in sent
    ours = " ".join(r.getMessage() for r in caplog.records if r.name.startswith(("agents", "httpx")))
    for exact in ("13.0827", "80.2707", "13.0732"):
        assert exact not in sent + ours
    assert "80.27" not in ours


def test_osrm_server_is_configurable(monkeypatch):
    monkeypatch.setenv("OSRM_URL", "https://osrm.example/")
    web = Web(osrm=table())
    routes(web)
    assert str(web.requests[0].url).startswith("https://osrm.example/table/v1/driving/")


def test_haversine():
    assert tools.haversine_km((13.0827, 80.2707), (9.9252, 78.1198)) == pytest.approx(422, abs=3)
    assert tools.haversine_km(CHENNAI, CHENNAI) == 0
