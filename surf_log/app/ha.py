"""Talk to Home Assistant through the Supervisor proxy (only inside the app).

Outside HA (local dev / later website) SUPERVISOR_TOKEN is missing and all
calls become no-ops that just log.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

import httpx

log = logging.getLogger("surf.ha")

TOKEN = os.environ.get("SUPERVISOR_TOKEN")
CORE = "http://supervisor/core/api"
OPTIONS_PATH = os.environ.get("SURF_OPTIONS", "/data/options.json")

DEFAULT_OPTIONS = {
    "notify_service": "notify.mobile_app_simons_iphone_neu",
    "alert_hour": 18,
    "similarity_threshold": 0.65,
    "good_rating": 4,
    "forecast_days": 7,
    "min_window_hours": 2,
}


def options() -> dict[str, Any]:
    opts = dict(DEFAULT_OPTIONS)
    try:
        with open(OPTIONS_PATH) as f:
            opts.update(json.load(f))
    except FileNotFoundError:
        pass
    return opts


async def _post(path: str, body: dict[str, Any]) -> None:
    if not TOKEN:
        log.info("HA (dev) POST %s %s", path, json.dumps(body)[:300])
        return
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{CORE}{path}", json=body,
                         headers={"Authorization": f"Bearer {TOKEN}"}, timeout=20)
        if r.status_code >= 400:
            log.warning("HA %s -> %s %s", path, r.status_code, r.text[:200])


async def set_state(entity_id: str, state: Any, attributes: dict[str, Any]) -> None:
    await _post(f"/states/{entity_id}", {"state": state, "attributes": attributes})


async def notify(title: str, message: str, url: str | None = None) -> None:
    service = options()["notify_service"]
    domain, _, name = service.partition(".")
    data: dict[str, Any] = {"title": title, "message": message}
    if url:
        data["data"] = {"url": url, "clickAction": url}
    await _post(f"/services/{domain}/{name}", data)


async def ingress_url() -> str | None:
    """Relative URL of this app's panel, for tap-to-open in notifications."""
    if not TOKEN:
        return None
    try:
        async with httpx.AsyncClient() as c:
            r = await c.get("http://supervisor/addons/self/info",
                            headers={"Authorization": f"Bearer {TOKEN}"}, timeout=10)
            slug = r.json()["data"]["slug"]
            return f"/hassio/ingress/{slug}"
    except Exception:  # noqa: BLE001
        return None
