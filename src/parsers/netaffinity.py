"""Net Affinity adapter.

The Net Affinity booking panel (app.netaffinity.io launchpad) is usually injected by JavaScript. This adapter
parses prices only when they are present in the HTML or embedded JSON. Otherwise it reports
JS_RENDERED_NO_PRICES instead of guessing. Fixtures in tests/ are synthetic.
"""
from __future__ import annotations

from .base import EngineAdapter


class NetAffinityAdapter(EngineAdapter):
    engine_id = "netaffinity"
    dynamic_markers = ("launchpad-bookings", "launchpad.min.js", "app.netaffinity.io")
