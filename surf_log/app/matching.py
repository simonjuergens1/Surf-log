"""Compare forecast hours with the conditions of rated sessions.

Each feature difference is scaled by a tolerance (what still "feels the
same" for a surfer). similarity = exp(-0.5 * weighted mean of squared
scaled differences): 1.0 = identical, ~0.6 = every feature one tolerance off.
"""
from __future__ import annotations

import math
from itertools import groupby
from typing import Any

from .openmeteo import parse_local

# feature -> (tolerance, weight)
FEATURES: dict[str, tuple[float, float]] = {
    "wave_height": (0.3, 2.0),      # m (scaled up for bigger waves, see below)
    "wave_period": (1.5, 1.5),      # s
    "wave_direction": (30.0, 1.0),  # deg
    "wind_speed": (6.0, 1.5),       # kn
    "wind_direction": (45.0, 1.0),  # deg, matters less when wind is light
}


def _angdiff(a: float, b: float) -> float:
    d = abs(a - b) % 360
    return 360 - d if d > 180 else d


def similarity(hour: dict[str, Any], ref: dict[str, Any]) -> float | None:
    num = 0.0
    den = 0.0
    for key, (tol, weight) in FEATURES.items():
        a, b = hour.get(key), ref.get(key)
        if a is None or b is None:
            continue
        if key.endswith("direction"):
            d = _angdiff(a, b) / tol
            if key == "wind_direction":
                ws = ref.get("wind_speed") or 0.0
                weight *= min(1.0, max(0.2, ws / 10.0))
        elif key == "wave_height":
            d = (a - b) / max(tol, 0.25 * b)
        else:
            d = (a - b) / tol
        num += weight * d * d
        den += weight
    if den == 0:
        return None
    return math.exp(-0.5 * num / den)


def score_hours(
    hours: list[dict[str, Any]],
    sessions: list[dict[str, Any]],
    *,
    good_rating: int = 4,
    bad_rating: int = 2,
) -> list[dict[str, Any]]:
    """Annotate each hour with best-matching good session and score."""
    good = [s for s in sessions if (s.get("rating") or 0) >= good_rating]
    bad = [s for s in sessions if s.get("rating") and s["rating"] <= bad_rating]
    out = []
    for h in hours:
        best, best_s = 0.0, None
        for s in good:
            sim = similarity(h, s)
            if sim is not None and sim > best:
                best, best_s = sim, s
        worst = max((similarity(h, s) or 0.0 for s in bad), default=0.0)
        # if the hour looks more like a bad session, damp the score
        score = best if best >= worst else best * 0.5
        out.append({
            **h,
            "score": round(score, 3),
            "match_session_id": best_s["id"] if best_s else None,
            "match_rating": best_s["rating"] if best_s else None,
            "match_start": best_s["start"] if best_s else None,
        })
    return out


def daylight_filter(hours: list[dict[str, Any]], daylight: dict[str, tuple[str, str]]) -> list[dict[str, Any]]:
    res = []
    for h in hours:
        t = parse_local(h["time"])
        sr_ss = daylight.get(t.date().isoformat())
        if not sr_ss:
            res.append(h)
            continue
        sr, ss = parse_local(sr_ss[0]), parse_local(sr_ss[1])
        if sr.replace(minute=0) <= t <= ss:
            res.append(h)
    return res


def windows(scored: list[dict[str, Any]], threshold: float, min_hours: int = 2) -> list[dict[str, Any]]:
    """Group consecutive hours above threshold into surf windows."""
    res = []
    idx = list(range(len(scored)))

    def key(i: int) -> bool:
        return scored[i]["score"] >= threshold

    for ok, grp in groupby(idx, key=key):
        grp = list(grp)
        if not ok:
            continue
        hrs = [scored[i] for i in grp]
        # break on gaps (e.g. night removed)
        chunk: list[dict] = []
        for h in hrs:
            if chunk and (parse_local(h["time"]) - parse_local(chunk[-1]["time"])).total_seconds() > 3600:
                res.append(chunk)
                chunk = []
            chunk.append(h)
        if chunk:
            res.append(chunk)
    out = []
    for chunk in res:
        if len(chunk) < min_hours:
            continue
        peak = max(chunk, key=lambda h: h["score"])
        out.append({
            "start": chunk[0]["time"],
            "end": chunk[-1]["time"],
            "hours": len(chunk),
            "score": peak["score"],
            "peak": peak,
        })
    return out
