"""Surf-Log: Sessions loggen, bewerten, ähnliche Bedingungen finden."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import uuid
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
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
    country: str | None = None
    notes: str | None = None
    active: bool = True
    favorite: bool = False
    profile: dict[str, Any] | None = None


class SpotPatch(BaseModel):
    name: str | None = None
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    region: str | None = None
    country: str | None = None
    notes: str | None = None
    active: bool | None = None
    favorite: bool | None = None
    profile: dict[str, Any] | None = None


class NoteIn(BaseModel):
    text: str = Field(min_length=1)


class PhotoIn(BaseModel):
    data: str  # data URL oder base64 (JPEG/PNG/WebP), im Browser bereits verkleinert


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
    cond = (f"{p.get('wave_height') or 0:.1f} m @ {p.get('wave_period') or 0:.0f} s".replace(".", ",")
            + f", Wind {p.get('wind_speed') or 0:.0f} kn")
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

def _spot_out(o: dict[str, Any]) -> dict[str, Any]:
    o = dict(o)
    o["profile"] = spotlib.profile(o)
    o.pop("profile_json", None)
    o["favorite"] = bool(o.get("favorite"))
    o["active"] = bool(o.get("active"))
    return o


@app.get("/api/spots")
def list_spots():
    out = db.rows("SELECT p.*, COUNT(s.id) AS sessions, ROUND(AVG(s.rating), 1) AS avg_rating, "
                  "MAX(s.start) AS last_session, "
                  "(SELECT COUNT(*) FROM spot_notes n WHERE n.spot_id = p.id) AS note_count "
                  "FROM spots p LEFT JOIN sessions s ON s.spot_id = p.id GROUP BY p.id "
                  "ORDER BY p.favorite DESC, p.region, p.name")
    return [_spot_out(o) for o in out]


@app.get("/api/spots/{spot_id}")
def spot_detail(spot_id: int):
    s = _spot_out(_spot(spot_id))
    s["notes_list"] = db.rows("SELECT * FROM spot_notes WHERE spot_id = ? ORDER BY created_at DESC", (spot_id,))
    s["sessions_list"] = [_with_photos(db.session_out(r)) for r in db.rows(
        "SELECT s.*, p.name AS spot FROM sessions s JOIN spots p ON p.id = s.spot_id "
        "WHERE s.spot_id = ? ORDER BY s.start DESC LIMIT 50", (spot_id,))]
    s["photos"] = [r["id"] for r in db.rows("SELECT id FROM photos WHERE spot_id = ? ORDER BY id DESC", (spot_id,))]
    return s


def _save_spot(spot_id: int | None, data: dict[str, Any]) -> int:
    if "profile" in data:
        prof = spotlib.profile(_spot(spot_id)) if spot_id else {}
        prof.update({k: v for k, v in (data.pop("profile") or {}).items()})
        data["profile_json"] = json.dumps(prof, ensure_ascii=False)
    for b in ("active", "favorite"):
        if b in data and data[b] is not None:
            data[b] = int(data[b])
    if spot_id is None:
        cols = ", ".join(data)
        return db.execute(f"INSERT INTO spots ({cols}) VALUES ({', '.join('?' * len(data))})",
                          tuple(data.values()))
    if data:
        db.execute(f"UPDATE spots SET {', '.join(f'{k} = ?' for k in data)} WHERE id = ?",
                   tuple(data.values()) + (spot_id,))
    if {"lat", "lon", "profile_json"} & data.keys():
        _forecast_cache.pop(spot_id, None)
    return spot_id


@app.post("/api/spots", status_code=201)
def create_spot(s: SpotIn):
    if db.row("SELECT id FROM spots WHERE name = ?", (s.name,)):
        raise HTTPException(409, "Ein Spot mit diesem Namen existiert schon")
    return _spot_out(_spot(_save_spot(None, s.model_dump())))


@app.put("/api/spots/{spot_id}")
@app.patch("/api/spots/{spot_id}")
def update_spot(spot_id: int, s: SpotPatch):
    _spot(spot_id)
    _save_spot(spot_id, s.model_dump(exclude_unset=True))
    return _spot_out(_spot(spot_id))


@app.delete("/api/spots/{spot_id}", status_code=204)
def delete_spot(spot_id: int):
    n = db.row("SELECT COUNT(*) AS n FROM sessions WHERE spot_id = ?", (spot_id,))["n"]
    if n:
        raise HTTPException(409, f"Spot hat {n} Sessions – stattdessen deaktivieren")
    db.execute("DELETE FROM spots WHERE id = ?", (spot_id,))


@app.post("/api/spots/{spot_id}/notes", status_code=201)
def add_note(spot_id: int, n: NoteIn):
    _spot(spot_id)
    nid = db.execute("INSERT INTO spot_notes (spot_id, text) VALUES (?, ?)", (spot_id, n.text.strip()))
    return db.row("SELECT * FROM spot_notes WHERE id = ?", (nid,))


@app.delete("/api/notes/{note_id}", status_code=204)
def delete_note(note_id: int):
    db.execute("DELETE FROM spot_notes WHERE id = ?", (note_id,))


# ---------------------------------------------------------------- photos

PHOTO_DIR = Path(os.path.dirname(db.DB_PATH) or ".") / "photos"
MAX_PHOTO = 8 * 1024 * 1024
MIME = {b"\xff\xd8\xff": ("jpg", "image/jpeg"), b"\x89PN": ("png", "image/png"), b"RIF": ("webp", "image/webp")}


def _store_photo(data: str, *, session_id: int | None = None, spot_id: int | None = None) -> int:
    raw = data.split(",", 1)[1] if data.startswith("data:") else data
    try:
        blob = base64.b64decode(raw, validate=True)
    except Exception:  # noqa: BLE001
        raise HTTPException(422, "Bild konnte nicht gelesen werden")
    if len(blob) > MAX_PHOTO:
        raise HTTPException(413, "Bild zu groß (max. 8 MB)")
    kind = next((v for k, v in MIME.items() if blob.startswith(k)), None)
    if not kind:
        raise HTTPException(415, "Nur JPEG, PNG oder WebP")
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{kind[0]}"
    (PHOTO_DIR / name).write_bytes(blob)
    return db.execute("INSERT INTO photos (session_id, spot_id, filename) VALUES (?, ?, ?)",
                      (session_id, spot_id, name))


def _with_photos(s: dict[str, Any]) -> dict[str, Any]:
    s["photos"] = [r["id"] for r in db.rows("SELECT id FROM photos WHERE session_id = ? ORDER BY id", (s["id"],))]
    return s


@app.post("/api/sessions/{session_id}/photos", status_code=201)
def add_session_photo(session_id: int, p: PhotoIn):
    if not db.row("SELECT id FROM sessions WHERE id = ?", (session_id,)):
        raise HTTPException(404, "Session nicht gefunden")
    return {"id": _store_photo(p.data, session_id=session_id)}


@app.post("/api/spots/{spot_id}/photos", status_code=201)
def add_spot_photo(spot_id: int, p: PhotoIn):
    _spot(spot_id)
    return {"id": _store_photo(p.data, spot_id=spot_id)}


@app.get("/api/photos/{photo_id}")
def get_photo(photo_id: int):
    r = db.row("SELECT filename FROM photos WHERE id = ?", (photo_id,))
    if not r or not (PHOTO_DIR / r["filename"]).exists():
        raise HTTPException(404, "Foto nicht gefunden")
    ext = r["filename"].rsplit(".", 1)[-1]
    mime = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}[ext]
    return FileResponse(PHOTO_DIR / r["filename"], media_type=mime,
                        headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.delete("/api/photos/{photo_id}", status_code=204)
def delete_photo(photo_id: int):
    r = db.row("SELECT filename FROM photos WHERE id = ?", (photo_id,))
    if r:
        (PHOTO_DIR / r["filename"]).unlink(missing_ok=True)
        db.execute("DELETE FROM photos WHERE id = ?", (photo_id,))


# ---------------------------------------------------------------- sessions

@app.get("/api/sessions")
def list_sessions(spot_id: int | None = None, limit: int = 200):
    q = "SELECT s.*, p.name AS spot FROM sessions s JOIN spots p ON p.id = s.spot_id"
    args: tuple = ()
    if spot_id:
        q += " WHERE s.spot_id = ?"
        args = (spot_id,)
    q += " ORDER BY s.start DESC LIMIT ?"
    return [_with_photos(db.session_out(r)) for r in db.rows(q, args + (limit,))]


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
    return _with_photos(out)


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
    return _with_photos(db.session_out(db.row(
        "SELECT s.*, p.name AS spot FROM sessions s JOIN spots p ON p.id = s.spot_id WHERE s.id = ?",
        (session_id,))))


@app.get("/api/sessions/{session_id}")
def get_session(session_id: int):
    r = db.row("SELECT s.*, p.name AS spot FROM sessions s JOIN spots p ON p.id = s.spot_id WHERE s.id = ?",
               (session_id,))
    if not r:
        raise HTTPException(404, "Session nicht gefunden")
    return _with_photos(db.session_out(r))


@app.post("/api/sessions/{session_id}/refresh")
async def refresh_session(session_id: int):
    if not db.row("SELECT id FROM sessions WHERE id = ?", (session_id,)):
        raise HTTPException(404, "Session nicht gefunden")
    return await _fill_conditions(session_id)


@app.delete("/api/sessions/{session_id}", status_code=204)
def delete_session(session_id: int):
    for r in db.rows("SELECT id FROM photos WHERE session_id = ?", (session_id,)):
        delete_photo(r["id"])
    db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))


# ---------------------------------------------------------------- forecast & alerts

@app.get("/api/forecast/{spot_id}")
async def forecast(spot_id: int, force: bool = False):
    return await scored_forecast(_spot(spot_id), force)


def _daily_summary(res: dict[str, Any], days: int = 4) -> list[dict[str, Any]]:
    day_hours = matching.daylight_filter(res["hourly"], res["daylight"])
    out: dict[str, dict[str, Any]] = {}
    for h in day_hours:
        d = h["time"][:10]
        cur = out.setdefault(d, {"date": d, "potential": 0.0, "score": 0.0, "best": None})
        if (h.get("potential") or 0) >= cur["potential"]:
            cur["potential"] = h.get("potential") or 0.0
            cur["best"] = {k: h.get(k) for k in ("time", "wave_height", "wave_period", "wave_direction",
                                                  "wind_speed", "wind_direction")}
        cur["score"] = max(cur["score"], h.get("score") or 0.0)
    return list(out.values())[:days]


@app.get("/api/overview")
async def overview():
    favs = []
    for spot in db.rows("SELECT * FROM spots WHERE favorite = 1 AND active = 1 ORDER BY name"):
        item = _spot_out(spot)
        try:
            item["days"] = _daily_summary(await scored_forecast(spot))
        except Exception as e:  # noqa: BLE001
            item["days"], item["error"] = [], str(e)
        favs.append(item)
    stats = db.row("SELECT COUNT(*) AS sessions, ROUND(AVG(rating), 1) AS avg_rating, "
                   "ROUND(SUM((julianday(end) - julianday(start)) * 24), 1) AS hours FROM sessions") or {}
    year = om.now_local().year
    stats["sessions_year"] = db.row("SELECT COUNT(*) AS n FROM sessions WHERE start >= ?", (f"{year}-01-01",))["n"]
    return {"favorites": favs, "alerts": await collect_alerts(), "stats": stats}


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
    return {"spots": [_spot_out(r) for r in db.rows("SELECT * FROM spots")],
            "spot_notes": db.rows("SELECT * FROM spot_notes"),
            "sessions": [_with_photos(db.session_out(r)) for r in db.rows("SELECT * FROM sessions")]}


@app.get("/api/config")
def config():
    return ha.options()


# ---------------------------------------------------------------- map tiles
# Kartenkacheln über den Server holen und zwischenspeichern: der OSM-Tile-Server verlangt einen
# eindeutigen User-Agent und blockt Browser-Aufrufe aus dem HA-Ingress (kein Referer).
TILE_DIR = Path(os.path.dirname(db.DB_PATH) or ".") / "tiles"
TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
TILE_UA = "SurfLog-HomeAssistant-App/0.3 (private, non-commercial; +https://github.com/simonjuergens1/Surf-log)"
TILE_MAX_AGE = 14 * 86400
_tile_client: Any = None


@app.get("/api/tiles/{z}/{x}/{y}.png")
async def tile(z: int, x: int, y: int):
    global _tile_client
    if not (0 <= z <= 19 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404)
    path = TILE_DIR / str(z) / str(x) / f"{y}.png"
    if path.exists() and time.time() - path.stat().st_mtime < TILE_MAX_AGE:
        data = path.read_bytes()
    else:
        import httpx
        if _tile_client is None:
            _tile_client = httpx.AsyncClient(headers={"User-Agent": TILE_UA}, timeout=15)
        try:
            r = await _tile_client.get(TILE_URL.format(z=z, x=x, y=y))
            r.raise_for_status()
            data = r.content
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except Exception as e:  # noqa: BLE001
            if path.exists():
                data = path.read_bytes()  # alte Kachel besser als keine
            else:
                log.warning("Kachel %s/%s/%s: %s", z, x, y, e)
                raise HTTPException(502, "Kachel nicht verfügbar")
    return Response(data, media_type="image/png", headers={"Cache-Control": "private, max-age=604800"})


# ---------------------------------------------------------------- UI

app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _asset_version() -> str:
    import hashlib
    h = hashlib.sha1()
    for f in sorted(STATIC.glob("*.*")):
        h.update(f.read_bytes())
    return h.hexdigest()[:10]


ASSET_V = _asset_version()


@app.get("/")
def index():
    # Versionsparameter an CSS/JS hängen, damit die HA-App (iOS-WebView) keine alten Dateien nutzt
    html = (STATIC / "index.html").read_text()
    for name in ("app.js", "app.css"):
        html = html.replace(f"static/{name}", f"static/{name}?v={ASSET_V}")
    return Response(html, media_type="text/html",
                    headers={"Cache-Control": "no-cache, no-store, must-revalidate"})
