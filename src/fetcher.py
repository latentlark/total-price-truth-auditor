"""HTTP fetching with hard limits. One plain GET per URL: no form posts, no login, no cookies kept between hosts."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

import httpx

USER_AGENT = "LatentLarkTotalPriceAuditor/0.1 (hotel self-audit; contact via Apify Store actor page)"
MAX_BYTES = 2_000_000
BLOCK_MARKERS = ("incapsula", "_incap_", "captcha", "cf-chl", "just a moment", "pardon our interruption",
                 "access denied", "attention required", "are you a robot", "px-captcha", "akamai")


@dataclass
class FetchResult:
    status: int = 0
    url: str = ""
    text: str = ""
    content_type: str = ""
    error_code: Optional[str] = None
    hint: str = ""


Fetcher = Callable[[str, float], Awaitable[FetchResult]]


def looks_blocked(text: str) -> bool:
    head = text[:6000].lower()
    return any(m in head for m in BLOCK_MARKERS) and len(text) < 60000


async def _resolves_public(host: str) -> bool:
    """Reject hosts whose DNS answer is a private or local address (guards redirects and odd DNS)."""
    import ipaddress
    import socket
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return True  # unresolvable hosts fail later as NETWORK_ERROR
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


async def httpx_fetch(url: str, timeout: float, client: Optional[httpx.AsyncClient] = None) -> FetchResult:
    from urllib.parse import urljoin, urlsplit
    from .inputs import normalize_url
    own = client is None
    client = client or httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/json;q=0.9,*/*;q=0.5",
                 "Accept-Language": "en-GB,en;q=0.9"},
        follow_redirects=False,
        timeout=httpx.Timeout(timeout, connect=min(timeout, 10.0)),
    )
    current = url
    try:
        for _hop in range(6):
            host = urlsplit(current).hostname or ""
            if not await _resolves_public(host):
                return FetchResult(0, current, error_code="URL_NOT_ALLOWED",
                                   hint="The host resolves to a private or local address and was not contacted.")
            async with client.stream("GET", current) as resp:
                if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                    nxt, err = normalize_url(urljoin(current, resp.headers["location"]))
                    if err or not nxt:
                        return FetchResult(resp.status_code, current, error_code="URL_NOT_ALLOWED",
                                           hint="The page redirected to an address that is not allowed.")
                    current = nxt
                    continue
                ctype = resp.headers.get("content-type", "")
                chunks = []
                size = 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        break
                    chunks.append(chunk)
                body = b"".join(chunks).decode(resp.encoding or "utf-8", errors="replace")
                return _classify(resp.status_code, str(resp.url), body, ctype)
        return FetchResult(0, current, error_code="HTTP_ERROR", hint="Too many redirects.")
    except httpx.TimeoutException:
        return FetchResult(0, current, error_code="TIMEOUT",
                           hint="The site did not answer in time. Try again later or raise timeoutSecs.")
    except httpx.HTTPError as exc:
        return FetchResult(0, current, error_code="NETWORK_ERROR",
                           hint="Could not connect (" + type(exc).__name__ + "). Check the address is reachable from the public internet.")
    finally:
        if own:
            await client.aclose()


def _classify(status: int, url: str, body: str, ctype: str) -> FetchResult:
    if status in (401, 403, 429) or (status == 503 and looks_blocked(body)):
        return FetchResult(status, url, body, ctype, "BLOCKED",
                           hint=f"The booking page answered HTTP {status}, which usually means bot protection or rate limiting. "
                                "Ask your engine vendor to allow-list the audit, or audit a URL the vendor permits.")
    if status == 404 or status == 410:
        return FetchResult(status, url, body, ctype, "NOT_FOUND", hint="The page was not found. Check the URL.")
    if status >= 400:
        return FetchResult(status, url, body, ctype, "HTTP_ERROR", hint=f"The site answered HTTP {status}.")
    lowtype = ctype.lower()
    if lowtype and not any(t in lowtype for t in ("html", "json", "xml", "text/plain")):
        return FetchResult(status, url, "", ctype, "UNEXPECTED_CONTENT_TYPE",
                           hint=f"Expected a web page but received {ctype.split(';')[0]}.")
    return FetchResult(status, url, body, ctype)
