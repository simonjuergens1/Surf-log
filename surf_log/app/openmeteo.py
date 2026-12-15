"""Open-Meteo client: marine (waves, swell, sea level) + weather (wind).

Free for non-commercial use. Attribution: Open-Meteo.com (CC BY 4.0),
DWD, ECMWF, Météo-France.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

TZ = "Europe/Berlin"
LOCAL = ZoneInfo(TZ)

MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
HIST_WEATHER_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"

MARINE_VARS = {
    "wave_height": "wave_height",
    "wave_period": "wave_period",
    "wave_direction": "wave_direction",
    "swell_wave_height": "swell_height",
    "swell_wave_period": "swell_period",
    "swell_wave_direction": "swell_direction",
    "wind_wave_height": "wind_wave_height",
    "sea_level_height_msl": "sea_level",
    "sea_surface_temperature": "water_temp",
}
WEATHER_VARS = {
    "wind_speed_10m": "wind_speed",
    "wind_gusts_10m": "wind_gusts",
    "wind_direction_10m": "wind_direction",
    "temperature_2m": "air_temp",
}
DIRECTION_FIELDS = {"wave_direction", "swell_direction", "wind_direction"}


async def _get(client: httpx.AsyncClient, url: str, params: dict[str, Any]) -> dict[str, Any]:
    r = await client.get(url, params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def _merge(marine: dict, weather: dict) -> list[dict[str, Any]]:
    """Merge both hourly blocks into one list of dicts keyed by our field names."""
    by_time: dict[str, dict[str, Any]] = {}
    for payload, mapping in ((marine, MARINE_VARS), (weather, WEATHER_VARS)):
        hourly = payload.get("hourly") or {}
        times = hourly.get("time") or []
        for i, t in enumerate(times):
            rec = by_time.setdefault(t, {"time": t})
            for src, dst in mapping.items():
                vals = hourly.get(src)
                if vals is not None and i < len(vals):
                    rec[dst] = vals[i]
    return [by_time[t] for t in sorted(by_time)]


async def fetch_hourly(
    lat: float,
    lon: float,
    *,
    start: date | None = None,
    end: date | None = None,
    forecast_days: int = 7,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Return {'hourly': [...], 'daylight': {date: (sunrise, sunset)}}.

    With start/end it fetches that (past) range, otherwise a forecast.
    """
    common = {"latitude": lat, "longitude": lon, "timezone": TZ}
    if start and end:
        rng = {"start_date": start.isoformat(), "end_date": end.isoformat()}
    else:
        rng = {"forecast_days": forecast_days}

    weather_url = WEATHER_URL
    if start and (date.today() - start).days > 80:
        weather_url = HIST_WEATHER_URL

    own = client is None
    client = client or httpx.AsyncClient()
    try:
        marine = await _get(client, MARINE_URL, {
            **common, **rng,
            "hourly": ",".join(MARINE_VARS),
            "cell_selection": "sea",
        })
        weather = await _get(client, weather_url, {
            **common, **rng,
            "hourly": ",".join(WEATHER_VARS),
            "daily": "sunrise,sunset",
            "wind_speed_unit": "kn",
        })
    finally:
        if own:
            await client.aclose()

    daily = weather.get("daily") or {}
    daylight = {
        d: (sr, ss)
        for d, sr, ss in zip(daily.get("time", []), daily.get("sunrise", []), daily.get("sunset", []))
    }
    return {"hourly": _merge(marine, weather), "daylight": daylight}


def circular_mean(values: list[float]) -> float | None:
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    s = sum(math.sin(math.radians(v)) for v in vals)
    c = sum(math.cos(math.radians(v)) for v in vals)
    return round((math.degrees(math.atan2(s, c)) + 360) % 360, 0)


def summarize(hours: list[dict[str, Any]]) -> dict[str, Any]:
    """Average a list of hourly records into one condition set."""
    out: dict[str, Any] = {}
    if not hours:
        return out
    keys = set().union(*[h.keys() for h in hours]) - {"time"}
    for k in keys:
        vals = [h.get(k) for h in hours if h.get(k) is not None]
        if not vals:
            out[k] = None
        elif k in DIRECTION_FIELDS:
            out[k] = circular_mean(vals)
        else:
            out[k] = round(sum(vals) / len(vals), 2)
    levels = [h.get("sea_level") for h in hours if h.get("sea_level") is not None]
    if len(levels) >= 2:
        diff = levels[-1] - levels[0]
        out["sea_level_trend"] = "steigend" if diff > 0.05 else "fallend" if diff < -0.05 else "gleich"
    else:
        out["sea_level_trend"] = None
    return out


def parse_local(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=None)


async def conditions_for_window(lat: float, lon: float, start: str, end: str) -> tuple[dict, list]:
    """Hindcast conditions for a session window (local ISO times)."""
    s, e = parse_local(start), parse_local(end)
    data = await fetch_hourly(lat, lon, start=s.date(), end=e.date())
    # include the hour the session started in up to the hour it ended
    lo = s.replace(minute=0)
    hours = [h for h in data["hourly"] if lo <= parse_local(h["time"]) <= e]
    if not hours:
        # e.g. 30-min session inside one hour: take nearest hour
        hours = [min(data["hourly"], key=lambda h: abs(parse_local(h["time"]) - s))]
    return summarize(hours), hours


def now_local() -> datetime:
    return datetime.now(LOCAL).replace(tzinfo=None)


def hour_floor(dt: datetime) -> datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


__all__ = [
    "fetch_hourly", "conditions_for_window", "summarize", "now_local",
    "parse_local", "hour_floor", "timedelta",
]
