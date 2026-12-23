"""Guestline adapter.

Guestline DBM booking pages (booking.eu.guestline.app) are public React SPAs that embed property metadata in
window.dbmData and fetch room rates client-side from stay-search.eu.guestline.app. This adapter reads embedded
JSON first and a labelled price summary in the HTML second. When prices are loaded only by JavaScript, it
returns JS_RENDERED_NO_PRICES while preserving hotelName, country and currency from window.dbmData.
"""
from __future__ import annotations

from .base import EngineAdapter


class GuestlineAdapter(EngineAdapter):
    engine_id = "guestline"
    dynamic_markers = (
        "guestline-tag",
        "tag.guestline.net",
        'id="root"',
        "id='root'",
        "window.__guestline",
        "window.dbmdata",
        "window.env_data",
        "stay-search.eu.guestline.app",
        "gxp-storage-prod-cdn",
    )
