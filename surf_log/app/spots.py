"""Spot profiles (from spots.yaml) and a rule-based potential score.

The rule score answers "does this spot work at all right now?" from the
spot profile alone. It is shown in the forecast view; push notifications
stay based on similarity to your own good sessions.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import yaml

from . import db

log = logging.getLogger("surf.spots")
SEED = Path(__file__).parent / "spots.yaml"
PROFILE_KEYS = ["facing", "swell_dir", "wind_offshore", "wind_ok", "tide", "min_wave_m",
                "min_period_s", "max_wind_kmh", "confidence", "hazards", "parking", "bottom", "level"]
KMH_PER_KN = 1.852


def region_label(r: str | None) -> str | None:
    if not r:
        return None
    for prefix, label in (("nordsee", "Nordsee"), ("ostsee", "Ostsee"), ("daenemark", "Dänemark")):
        if r.startswith(prefix):
            return label
    return r


def seed() -> int:
    """Insert spots from spots.yaml that are not in the DB yet (by slug)."""
    if not SEED.exists():
        return 0
    data = yaml.safe_load(SEED.read_text())
    defaults = data.get("defaults", {})
    added = 0
    for s in data.get("spots", []):
        if db.row("SELECT id FROM spots WHERE slug = ? OR name = ?", (s["id"], s["name"])):
            continue
        prof = {k: s.get(k, defaults.get(k)) for k in PROFILE_KEYS if s.get(k, defaults.get(k)) is not None}
        prof["region_detail"] = s.get("region")
        db.execute(
            "INSERT INTO spots (name, lat, lon, region, notes, slug, drive_min, profile_json, country) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (s["name"], s["lat"], s["lon"], region_label(s.get("region")), s.get("notes"),
             s["id"], s.get("drive_min_from_hamburg"), json.dumps(prof, ensure_ascii=False),
             s.get("country", "DE")),
        )
        added += 1
    if added:
        log.info("%d Spots aus spots.yaml angelegt", added)
    # Favoriten nur einmal pro Liste setzen, damit spätere Änderungen in der App bleiben
    favs = data.get("favorites") or []
    key = "favorites_seeded:" + ",".join(favs)
    if favs and not db.meta_get(key):
        for slug in favs:
            db.execute("UPDATE spots SET favorite = 1 WHERE slug = ?", (slug,))
        db.meta_set(key, "1")
    return added


def profile(spot: dict[str, Any]) -> dict[str, Any]:
    raw = spot.get("profile_json")
    return json.loads(raw) if raw else {}


def in_range(deg: float | None, rng: list[float] | None) -> bool:
    if deg is None or not rng:
        return False
    a, b = rng[0] % 360, rng[1] % 360
    d = deg % 360
    return a <= d <= b if a <= b else d >= a or d <= b


def dist_to_range(deg: float, rng: list[float]) -> float:
    if in_range(deg, rng):
        return 0.0
    def ad(x, y):
        d = abs(x - y) % 360
        return 360 - d if d > 180 else d
    return min(ad(deg, rng[0]), ad(deg, rng[1]))


def rule_score(hour: dict[str, Any], prof: dict[str, Any]) -> float | None:
    """0..1 potential of a spot for one forecast hour based on its profile."""
    if not prof:
        return None
    h, p = hour.get("wave_height"), hour.get("wave_period")
    wdir, ws = hour.get("wave_direction"), hour.get("wind_speed")
    wind_dir = hour.get("wind_direction")
    if h is None:
        return None
    min_h = float(prof.get("min_wave_m") or 0.6)
    min_p = float(prof.get("min_period_s") or 5)
    f_h = max(0.0, min(1.0, (h - 0.5 * min_h) / (0.5 * min_h)))
    f_p = 1.0 if p is None or p >= min_p else max(0.0, (p / min_p) ** 2)
    f_dir = 1.0
    if wdir is not None and prof.get("swell_dir"):
        f_dir = max(0.0, 1.0 - dist_to_range(wdir, prof["swell_dir"]) / 45.0)
    f_wind = 1.0
    if ws is not None and wind_dir is not None:
        max_kn = float(prof.get("max_wind_kmh") or 30) / KMH_PER_KN
        if in_range(wind_dir, prof.get("wind_offshore")):
            f_wind = 1.0 if ws <= max_kn * 1.3 else 0.5
        elif in_range(wind_dir, prof.get("wind_ok")):
            f_wind = 0.8 if ws <= 12 else 0.55
        else:  # auflandig
            f_wind = 0.8 if ws <= 6 else 0.5 if ws <= 12 else 0.25
        if ws > max_kn * 1.5:
            f_wind *= 0.5
    return round(f_h * f_p * f_dir * f_wind, 3)
