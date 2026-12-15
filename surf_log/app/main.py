"""Surf-Log: Sessions loggen, bewerten, ähnliche Bedingungen finden."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db, ha, matching, openmeteo as om, spots as spotlib

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("surf")

STATIC = Path(__file__).parent / "static"
WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

# ---------------------------------------------------------------- models

class SpotIn(BaseModel):
    name: str
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    region: str | None = None
    notes: str | None = None
    active: bool = True


class SessionIn(BaseModel):
    spot_id: int
    start: str                        # 'YYYY-MM-DDTHH:MM' lokale Zeit
    end: str | None = None
    duration_min: int | None = None
    rating: int | None = Field(default=None, ge=1, le=5)
    board: str | None = None
    notes: str | None = None


class SessionPatch(BaseModel):
    rating: int | None = Field(default=None, ge=1, le=5)
    board: str | None = None
    notes: str | None = None
    start: str | None = None
    end: str | None = None
    spot_id: int | None = None


# ---------------------------------------------------------------- helpers

_forecast_cache: dict[int, tuple[float, dict]] = {}
FORECAST_TTL = 3 * 3600  # Open-Meteo schonen (24 Spots)


def _spot(spot_id: int) -> dict[str, Any]:
    s = db.row("SELECT * FROM spots WHERE id = ?", (spot_id,))
    if not s:
        raise HTTPException(404, "Spot nicht gefunden")
    return s


async def _fill_conditions(session_id: int) -> dict[str, Any]:
    s = db.row("SELECT * FROM sessions WHERE id = ?", (session_id,))
    spot = _spot(s["spot_id"])
    summary, hours = await om.conditions_for_window(spot["lat"], spot["lon"], s["start"], s["end"])
    cols = [f for f in db.CONDITION_FIELDS]
    sets = ", ".join(f"{c} = ?" for c in cols) + ", conditions_json = ?"
    db.execute(f"UPDATE sessions SET {sets} WHERE id = ?",
               tuple(summary.get(c) for c in cols) + (json.dumps(hours), session_id))
    return summary


async def _forecast(spot: dict[str, Any], force: bool = False) -> dict[str, Any]:
    cached = _forecast_cache.get(spot["id"])
    if cached and not force and time.time() - cached[0] < FORECAST_TTL:
        return cached[1]
    opts = ha.options()
    data = await om.fetch_hourly(spot["lat"], spot["lon"], forecast_days=int(opts["forecast_days"]))
    now = om.hour_floor(om.now_local())
    data["hourly"] = [h for h in data["hourly"] if om.parse_local(h["time"]) >= now]
    _forecast_cache[spot["id"]] = (time.time(), data)
    return data


def _sessions_for(spot_id: int) -> list[dict[str, Any]]:
    return db.rows("SELECT * FROM sessions WHERE spot_id = ? AND wave_height IS NOT NULL", (spot_id,))


async def scored_forecast(spot: dict[str, Any], force: bool = False) -> dict[str, Any]:
    opts = ha.options()
    data = await _forecast(spot, force)
    scored = matching.score_hours(data["hourly"], _sessions_for(spot["id"]),
                                  good_rating=int(opts["good_rating"]))
    prof = spotlib.profile(spot)
    for h in scored:
        h["potential"] = spotlib.rule_score(h, prof)
    day = matching.daylight_filter(scored, data["daylight"])
    wins = matching.windows(day, float(opts["similarity_threshold"]), int(opts["min_window_hours"]))
    return {"spot": spot, "hourly": scored, "daylight": data["daylight"], "windows": wins}


def _fmt_window(spot: dict, w: dict) -> str:
    s, e = om.parse_local(w["start"]), om.parse_local(w["end"]) + timedelta(hours=1)
    p = w["peak"]
    ref = ""
    if p.get("match_start"):
        ms = om.parse_local(p["match_start"])
        ref = f" – ähnlich wie deine {p['match_rating']}★-Session vom {ms:%d.%m.%Y}"
    cond = (f"{p.get('wave_height') or 0:.1f} m @ {p.get('wave_period') or 0:.0f} s, "
            f"Wind {p.get('wind_speed') or 0:.0f} kn")
    return f"{spot['name']}: {WEEKDAYS[s.weekday()]} {s:%d.%m.} {s:%H}–{e:%H} Uhr ({cond}, {round(w['score']*100)} %){ref}"


async def collect_alerts(force: bool = False) -> list[dict[str, Any]]:
    out = []
    for spot in db.rows("SELECT * FROM spots WHERE active = 1"):
        try:
            res = await scored_forecast(spot, force)
        except Exception as e:  # noqa: BLE001
            log.warning("Forecast für %s fehlgeschlagen: %s", spot["name"], e)
            continue
        for w in res["windows"]:
            out.append({**w, "spot_id": spot["id"], "spot": spot["name"], "text": _fmt_window(spot, w)})
    out.sort(key=lambda w: w["start"])
    return out


async def publish_sensors(alerts: list[dict[str, Any]]) -> None:
    best = max(alerts, key=lambda a: a["score"], default=None)
    await ha.set_state("sensor.surf_alerts", len(alerts), {
        "friendly_name": "Surf: passende Zeitfenster",
        "icon": "mdi:surfing",
        "unit_of_measurement": "Fenster",
        "windows": [{k: a[k] for k in ("spot", "start", "end", "score", "text")} for a in alerts[:20]],
        "best": best["text"] if best else None,
    })
    last = db.row("SELECT s.*, p.name AS spot FROM sessions s JOIN spots p ON p.id = s.spot_id "
                  "ORDER BY start DESC LIMIT 1")
    count = db.row("SELECT COUNT(*) AS n FROM sessions")["n"]
    await ha.set_state("sensor.surf_sessions", count, {
        "friendly_name": "Surf: Sessions",
        "icon": "mdi:waves",
        "unit_of_measurement": "Sessions",
        "last_spot": last["spot"] if last else None,
        "last_start": last["start"] if last else None,
        "last_rating": last["rating"] if last else None,
    })


async def notify_new(alerts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Push windows not yet announced (per spot and day, or clearly better)."""
    sent = []
    by_day: dict[tuple[int, str], dict] = {}
    for a in alerts:
        k = (a["spot_id"], a["start"][:10])
        if k not in by_day or a["score"] > by_day[k]["score"]:
            by_day[k] = a
    url = await ha.ingress_url()
    for (spot_id, day), a in sorted(by_day.items(), key=lambda kv: kv[1]["start"]):
        prev = db.row("SELECT score FROM alerts_sent WHERE spot_id = ? AND day = ?", (spot_id, day))
        if prev and a["score"] < prev["score"] + 0.1:
            continue
        await ha.notify("🏄 Gute Bedingungen in Sicht", a["text"], url)
        db.execute("INSERT OR REPLACE INTO alerts_sent (spot_id, day, score) VALUES (?, ?, ?)",
                   (spot_id, day, a["score"]))
        sent.append(a)
    return sent


async def scheduler() -> None:
    """Hourly: refresh forecasts + HA sensors. At alert_hour: push."""
    while True:
        try:
            opts = ha.options()
            alert_now = om.now_local().hour == int(opts["alert_hour"])
            alerts = await collect_alerts(force=alert_now)
            await publish_sensors(alerts)
            if alert_now:
                sent = await notify_new(alerts)
                log.info("Alert-Check: %d Fenster, %d Pushes", len(alerts), len(sent))
        except Exception:  # noqa: BLE001
            log.exception("Scheduler-Fehler")
        now = datetime.now()
        nxt = (now + timedelta(hours=1)).replace(minute=2, second=0, microsecond=0)
        await asyncio.sleep(max(60, (nxt - now).total_seconds()))


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    spotlib.seed()
    task = asyncio.create_task(scheduler())
    yield
    task.cancel()


app = FastAPI(title="Surf-Log", lifespan=lifespan)

# ---------------------------------------------------------------- spots

@app.get("/api/spots")
def list_spots():
    out = db.rows("SELECT p.*, COUNT(s.id) AS sessions, ROUND(AVG(s.rating), 1) AS avg_rating "
                  "FROM spots p LEFT JOIN sessions s ON s.spot_id = p.id GROUP BY p.id ORDER BY p.region DESC, p.name")
    for o in out:
        o["profile"] = spotlib.profile(o)
        o.pop("profile_json", None)
    return out


@app.post("/api/spots", status_code=201)
def create_spot(s: SpotIn):
    sid = db.execute("INSERT INTO spots (name, lat, lon, region, notes, active) VALUES (?,?,?,?,?,?)",
                     (s.name, s.lat, s.lon, s.region, s.notes, int(s.active)))
    return _spot(sid)


@app.put("/api/spots/{spot_id}")
def update_spot(spot_id: int, s: SpotIn):
    _spot(spot_id)
    db.execute("UPDATE spots SET name=?, lat=?, lon=?, region=?, notes=?, active=? WHERE id=?",
               (s.name, s.lat, s.lon, s.region, s.notes, int(s.active), spot_id))
    _forecast_cache.pop(spot_id, None)
    return _spot(spot_id)


@app.delete("/api/spots/{spot_id}", status_code=204)
def delete_spot(spot_id: int):
    n = db.row("SELECT COUNT(*) AS n FROM sessions WHERE spot_id = ?", (spot_id,))["n"]
    if n:
        raise HTTPException(409, f"Spot hat {n} Sessions – stattdessen deaktivieren")
    db.execute("DELETE FROM spots WHERE id = ?", (spot_id,))


# ---------------------------------------------------------------- sessions

@app.get("/api/sessions")
def list_sessions(spot_id: int | None = None, limit: int = 200):
    q = "SELECT s.*, p.name AS spot FROM sessions s JOIN spots p ON p.id = s.spot_id"
    args: tuple = ()
    if spot_id:
        q += " WHERE s.spot_id = ?"
        args = (spot_id,)
    q += " ORDER BY s.start DESC LIMIT ?"
    return [db.session_out(r) for r in db.rows(q, args + (limit,))]


@app.post("/api/sessions", status_code=201)
async def create_session(s: SessionIn):
    _spot(s.spot_id)
    start = om.parse_local(s.start)
    if s.end:
        end = om.parse_local(s.end)
    else:
        end = start + timedelta(minutes=s.duration_min or 90)
    if end <= start:
        raise HTTPException(422, "Ende muss nach dem Start liegen")
    sid = db.execute("INSERT INTO sessions (spot_id, start, end, rating, board, notes) VALUES (?,?,?,?,?,?)",
                     (s.spot_id, start.isoformat(timespec="minutes"), end.isoformat(timespec="minutes"),
                      s.rating, s.board, s.notes))
    warning = None
    try:
        await _fill_conditions(sid)
    except Exception as e:  # noqa: BLE001
        log.warning("Bedingungen für Session %s nicht geladen: %s", sid, e)
        warning = "Bedingungen konnten nicht geladen werden – später 'Neu laden' tippen."
    out = db.session_out(db.row("SELECT s.*, p.name AS spot FROM sessions s JOIN spots p "
                                "ON p.id = s.spot_id WHERE s.id = ?", (sid,)))
    out["warning"] = warning
    return out


@app.patch("/api/sessions/{session_id}")
async def patch_session(session_id: int, p: SessionPatch):
    s = db.row("SELECT * FROM sessions WHERE id = ?", (session_id,))
    if not s:
        raise HTTPException(404, "Session nicht gefunden")
    changes = p.model_dump(exclude_unset=True)
    if changes:
        db.execute(f"UPDATE sessions SET {', '.join(f'{k} = ?' for k in changes)} WHERE id = ?",
                   tuple(changes.values()) + (session_id,))
    if {"start", "end", "spot_id"} & changes.keys():
        await _fill_conditions(session_id)
    return db.session_out(db.row("SELECT * FROM sessions WHERE id = ?", (session_id,)))


@app.post("/api/sessions/{session_id}/refresh")
async def refresh_session(session_id: int):
    if not db.row("SELECT id FROM sessions WHERE id = ?", (session_id,)):
        raise HTTPException(404, "Session nicht gefunden")
    return await _fill_conditions(session_id)


@app.delete("/api/sessions/{session_id}", status_code=204)
def delete_session(session_id: int):
    db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))


# ---------------------------------------------------------------- forecast & alerts

@app.get("/api/forecast/{spot_id}")
async def forecast(spot_id: int, force: bool = False):
    return await scored_forecast(_spot(spot_id), force)


@app.get("/api/alerts")
async def alerts():
    return await collect_alerts()


@app.post("/api/check")
async def check(notify: bool = False):
    a = await collect_alerts(force=True)
    await publish_sensors(a)
    sent = await notify_new(a) if notify else []
    return {"windows": a, "notified": len(sent)}


@app.get("/api/export")
def export():
    return {"spots": db.rows("SELECT * FROM spots"),
            "sessions": [db.session_out(r) for r in db.rows("SELECT * FROM sessions")]}


@app.get("/api/config")
def config():
    return ha.options()


# ---------------------------------------------------------------- UI

app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
