from __future__ import annotations

from typing import Dict, Optional

from .base import EngineAdapter
from .guestline import GuestlineAdapter
from .netaffinity import NetAffinityAdapter

ADAPTERS: Dict[str, EngineAdapter] = {
    "guestline": GuestlineAdapter(),
    "netaffinity": NetAffinityAdapter(),
}


def get_adapter(engine_id: str) -> Optional[EngineAdapter]:
    return ADAPTERS.get(engine_id)
