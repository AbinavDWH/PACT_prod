"""Weather, flood-risk and road-travel lookups for the planning agents.

These call public services, so coordinates are rounded to 2 decimals (about 1 km) first.
Each lookup has 3 seconds in total. If it fails, the answer is a deterministic fallback with
`simulated: true`; lookups never raise, because a slow website must not hold up an SOS.
"""
import asyncio
import logging
import math
import os
from statistics import median

import httpx

log = logging.getLogger(__name__)
# httpx logs full URLs at INFO, and ours contain coordinates.
logging.getLogger("httpx").setLevel(logging.WARNING)

TIMEOUT_SECONDS = 3.0
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
FLOOD_URL = "https://flood-api.open-meteo.com/v1/flood"
# The public OSRM server is for light use only. Set OSRM_URL to use another one.
DEFAULT_OSRM_URL = "https://router.project-osrm.org"
HEADERS = {"User-Agent": "pact-v2-pipeline"}

RISK_LEVELS = ("low", "moderate", "high", "severe")
# India Meteorological Department 24-hour classes: heavy, very heavy, extremely heavy.
RAIN_MM_24H = (64.5, 115.6, 204.5)
# Rule of thumb: forecast river peak compared with the median of the last 30 days.
RIVER_RISE = (1.5, 3.0)
RIVER_MIN_M3S = 10.0  # below this, a stream can double without meaning anything
# River data comes in squares of about 5 km (0.05 degrees), and the square beside a big river
# shows almost no flow. So the 8 squares around the point are checked too.
RIVER_GRID = [(dy, dx) for dy in (-0.05, 0, 0.05) for dx in (-0.05, 0, 0.05)]
STRONG_GUST_KMH = 62.0  # gale force

# Fallback travel estimate: straight line, plus a detour, at a cautious road speed.
DETOUR_FACTOR = 1.4
FALLBACK_KMH = 30.0
# OSRM moves points to the nearest road, however far. Beyond this the route is meaningless.
MAX_SNAP_METRES = 2_000
MAX_ETA_MIN = 9_999

_BAD_ANSWER = (httpx.HTTPError, TimeoutError, KeyError, IndexError, TypeError, ValueError)


def new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(headers=HEADERS, timeout=TIMEOUT_SECONDS)


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


async def _get_json(client: httpx.AsyncClient, url: str, params: dict) -> dict | list:
    # httpx applies its timeout to each phase, so this caps the whole request.
    async with asyncio.timeout(TIMEOUT_SECONDS):
        response = await client.get(url, params=params)
        response.raise_for_status()
        return response.json()


async def _weather(client: httpx.AsyncClient, lat: float, lon: float) -> dict | None:
    try:
        data = await _get_json(client, WEATHER_URL, {
            "latitude": lat, "longitude": lon, "timezone": "UTC",
            "current": "precipitation,wind_speed_10m,wind_gusts_10m,weather_code",
            "hourly": "precipitation", "past_hours": 24, "forecast_hours": 24})
        now = data["current"]
        hours = list(zip(data["hourly"]["time"], data["hourly"]["precipitation"], strict=True))
        # UTC ISO times compare correctly as text.
        past = [mm for at, mm in hours if at <= now["time"]]
        ahead = [mm for at, mm in hours if at > now["time"]]
        return {
            "rain_past_24h_mm": round(sum(past), 1),
            "rain_next_24h_mm": round(sum(ahead), 1),
            "wind_kmh": float(now["wind_speed_10m"]),
            "gust_kmh": float(now["wind_gusts_10m"]),
            "thunderstorm": int(now["weather_code"]) >= 95,
        }
    except _BAD_ANSWER as err:
        log.warning("weather lookup failed: %s", type(err).__name__)
        return None


async def _river_rise(client: httpx.AsyncClient, lat: float, lon: float) -> float | None:
    """Forecast peak divided by the recent normal, for the fastest-rising river nearby.

    None if unknown or if there is no real river here.
    """
    try:
        squares = await _get_json(client, FLOOD_URL, {
            "latitude": ",".join(f"{lat + dy:.2f}" for dy, _ in RIVER_GRID),
            "longitude": ",".join(f"{lon + dx:.2f}" for _, dx in RIVER_GRID),
            "daily": "river_discharge", "past_days": 30, "forecast_days": 3})
        rises = []
        for square in squares:
            flow = square["daily"]["river_discharge"]
            past = [v for v in flow[:30] if v is not None]
            ahead = [v for v in flow[30:] if v is not None]
            if past and ahead and max(ahead) >= RIVER_MIN_M3S:
                rises.append(max(ahead) / max(median(past), 1.0))
        return round(max(rises), 2) if rises else None
    except _BAD_ANSWER as err:
        log.warning("river lookup failed: %s", type(err).__name__)
        return None


def _flood_risk(weather: dict | None, river_rise: float | None) -> str:
    level = 0
    if weather:
        rain = max(weather["rain_past_24h_mm"], weather["rain_next_24h_mm"])
        level = sum(rain >= limit for limit in RAIN_MM_24H)
    if river_rise is not None:
        level = max(level, sum(river_rise >= limit for limit in RIVER_RISE))
    if weather is None and level == 0:
        return "unknown"  # without rain data, a calm river does not prove low risk
    return RISK_LEVELS[level]


async def get_weather_and_flood_risk(
        client: httpx.AsyncClient, lat: float, lon: float) -> dict:
    """Weather around a point, a flood_risk of low/moderate/high/severe/unknown, and hazards.

    When the weather service fails its numbers are None: we do not invent rainfall.
    """
    lat, lon = round(lat, 2), round(lon, 2)
    weather, river_rise = await asyncio.gather(
        _weather(client, lat, lon), _river_rise(client, lat, lon))
    hazards = []
    if weather:
        if max(weather["rain_past_24h_mm"], weather["rain_next_24h_mm"]) >= RAIN_MM_24H[0]:
            hazards.append("heavy_rain")
        if weather["gust_kmh"] >= STRONG_GUST_KMH:
            hazards.append("strong_wind")
        if weather["thunderstorm"]:
            hazards.append("thunderstorm")
    if river_rise is not None and river_rise >= RIVER_RISE[0]:
        hazards.append("river_rising")
    blank = dict.fromkeys(("rain_past_24h_mm", "rain_next_24h_mm", "wind_kmh", "gust_kmh"))
    numbers = {k: weather[k] for k in blank} if weather else blank
    return {**numbers, "river_rise": river_rise, "hazards": hazards,
            "flood_risk": _flood_risk(weather, river_rise), "simulated": weather is None}


def _route(distance_km: float, minutes: float, simulated: bool) -> dict:
    return {"distance_km": round(distance_km, 1),
            "eta_min": min(MAX_ETA_MIN, max(1, math.ceil(minutes))), "simulated": simulated}


def _estimated_route(origin: tuple[float, float], destination: tuple[float, float]) -> dict:
    km = haversine_km(origin, destination) * DETOUR_FACTOR
    return _route(km, km / FALLBACK_KMH * 60, simulated=True)


async def get_road_routes(client: httpx.AsyncClient, origins: dict[str, tuple[float, float]],
                          destination: tuple[float, float]) -> dict[str, dict]:
    """Road distance and drive time from each depot to one place, in a single request.

    `origins` maps provider_id to (lat, lon). Depots OSRM cannot route from get an estimate
    marked `simulated`. OSRM knows nothing about flooded or blocked roads.
    """
    if not origins:
        return {}
    routes = {pid: _estimated_route(at, destination) for pid, at in origins.items()}
    points = ";".join(f"{lon:.2f},{lat:.2f}" for lat, lon in (destination, *origins.values()))
    base = os.environ.get("OSRM_URL", DEFAULT_OSRM_URL).rstrip("/")
    try:
        data = await _get_json(client, f"{base}/table/v1/driving/{points}", {
            "sources": ";".join(str(i) for i in range(1, len(origins) + 1)),
            "destinations": "0", "annotations": "duration,distance"})
        if data["code"] != "Ok" or data["destinations"][0]["distance"] > MAX_SNAP_METRES:
            return routes
        found = {}
        for pid, source, metres, seconds in zip(
                origins, data["sources"], data["distances"], data["durations"], strict=True):
            if source["distance"] <= MAX_SNAP_METRES and None not in (metres[0], seconds[0]):
                found[pid] = _route(metres[0] / 1000, seconds[0] / 60, simulated=False)
        return routes | found
    except _BAD_ANSWER as err:
        log.warning("route lookup failed: %s", type(err).__name__)
        return routes
