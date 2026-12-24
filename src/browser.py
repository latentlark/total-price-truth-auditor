"""Read-only headless/headed browser fallback for JavaScript-rendered booking pages.

Scope guard: the browser only opens the public availability results for the requested dates and, on Guestline,
clicks the first rate's "Select" button to open the "Your Booking" summary panel (the same view a guest sees
before entering any details). It never clicks "Continue Booking", "Book", "Add", never fills guest details,
never logs in and never reaches a payment page. Requests that look like checkout or payment steps are aborted.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlsplit

BLOCKED_URL_RE = re.compile(r"(checkout|payment|guest-?details|confirm(ation)?|/pay\b|stripe|adyen|worldpay|3ds)", re.I)
CHALLENGE_MARKERS = ("just a moment", "performing security verification", "cf-chl", "verify you are not a bot",
                     "attention required", "access denied")
RESULT_MARKERS = ("total for stay", "total price", "per night", "price: low to high")
NO_AVAIL_MARKERS = ("no available rooms", "no availability", "no rooms available", "there are no available")

DESKTOP_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/140.0.0.0 Safari/537.36")


@dataclass
class RenderResult:
    ok: bool = False
    status: int = 0
    final_url: str = ""
    html: str = ""
    text: str = ""
    summary_text: str = ""
    responses: List[Dict[str, Any]] = field(default_factory=list)  # {"url", "body"} JSON responses from the page
    error_code: Optional[str] = None
    hint: str = ""
    challenged: bool = False


def _chrome_path() -> Optional[str]:
    env = os.environ.get("TPA_CHROME_PATH")
    if env and os.path.exists(env):
        return env
    for p in ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable"):
        if os.path.exists(p):
            return p
    return None


def guestline_results_url(url: str, check_in: Optional[date], nights: int, adults: int) -> str:
    parts = urlsplit(url)
    segs = [s for s in parts.path.split("/") if s]
    code = segs[0] if segs else ""
    q = parse_qs(parts.query)
    arrival = (q.get("arrival") or [None])[0]
    departure = (q.get("departure") or [None])[0]
    if not arrival and check_in:
        arrival = check_in.isoformat()
    if not departure and arrival:
        try:
            departure = (date.fromisoformat(arrival) + timedelta(days=max(1, nights))).isoformat()
        except ValueError:
            departure = None
    params = []
    if q.get("hotel"):
        params.append(f"hotel={q['hotel'][0]}")
    if arrival:
        params.append(f"arrival={arrival}")
    if departure:
        params.append(f"departure={departure}")
    params.append(f"adults={(q.get('adults') or [str(adults)])[0]}")
    path = f"/{code}/availability" if code else parts.path
    return f"{parts.scheme}://{parts.netloc}{path}?{'&'.join(params)}"


def netaffinity_results_url(url: str, check_in: Optional[date], nights: int) -> str:
    parts = urlsplit(url)
    if "search/date/" in (parts.fragment or ""):
        return url
    if not check_in:
        return url
    dep = check_in + timedelta(days=max(1, nights))
    base = f"{parts.scheme}://{parts.netloc}{parts.path}"
    if parts.query:
        base += f"?{parts.query}"
    return f"{base}#!/accommodation/search/date/{check_in.isoformat()}/{dep.isoformat()}"


class BrowserRenderer:
    """One Chromium instance per run, shared by all URLs, with bounded page concurrency."""

    def __init__(self, *, headed: Optional[bool] = None, concurrency: int = 2, log=None) -> None:
        if headed is None:
            headed = os.environ.get("TPA_HEADED", "1" if os.environ.get("DISPLAY") else "0") == "1"
        self.headed = headed
        self._sem = asyncio.Semaphore(max(1, concurrency))
        self._pw = None
        self._browser = None
        self._context = None
        self._lock = asyncio.Lock()
        self._start_error: Optional[str] = None
        self.log = log
        self.pages_rendered = 0

    async def start(self) -> bool:
        async with self._lock:
            if self._browser is not None:
                return True
            if self._start_error:
                return False
            try:
                from playwright.async_api import async_playwright
                self._pw = await async_playwright().start()
                args = ["--disable-dev-shm-usage", "--no-sandbox", "--disable-gpu",
                        "--disable-blink-features=AutomationControlled"]
                exe = _chrome_path()
                kw: Dict[str, Any] = {"headless": not self.headed, "args": args}
                if exe:
                    kw["executable_path"] = exe
                self._browser = await self._pw.chromium.launch(**kw)
                self._context = await self._browser.new_context(
                    locale="en-GB", viewport={"width": 1280, "height": 900}, user_agent=DESKTOP_UA)
                await self._context.route("**/*", self._route)
                return True
            except Exception as exc:  # browser missing or crashed: caller writes a readable row
                self._start_error = type(exc).__name__
                if self.log:
                    self.log.warning("Browser could not start (%s)", self._start_error)
                await self._shutdown()
                return False

    async def _route(self, route) -> None:
        req = route.request
        try:
            if req.resource_type in ("image", "media", "font"):
                await route.abort()
                return
            if BLOCKED_URL_RE.search(req.url) and req.resource_type in ("document", "xhr", "fetch"):
                await route.abort()
                return
            await route.continue_()
        except Exception:
            pass

    async def _shutdown(self) -> None:
        for obj, meth in ((self._context, "close"), (self._browser, "close"), (self._pw, "stop")):
            if obj is not None:
                try:
                    await getattr(obj, meth)()
                except Exception:
                    pass
        self._context = self._browser = self._pw = None

    async def close(self) -> None:
        async with self._lock:
            await self._shutdown()

    async def render(self, url: str, engine: Optional[str], *, check_in: Optional[date], nights: int, adults: int,
                     timeout: float) -> RenderResult:
        if not await self.start():
            return RenderResult(error_code="BROWSER_UNAVAILABLE",
                                hint=f"The browser fallback could not start ({self._start_error}).")
        async with self._sem:
            try:
                return await asyncio.wait_for(
                    self._render(url, engine, check_in, nights, adults, timeout), timeout=max(5.0, timeout))
            except asyncio.TimeoutError:
                return RenderResult(error_code="TIMEOUT",
                                    hint="The booking page did not finish rendering in time.")
            except Exception as exc:
                return RenderResult(error_code="BROWSER_ERROR",
                                    hint=f"The browser fallback failed ({type(exc).__name__}).")

    async def _render(self, url: str, engine: Optional[str], check_in: Optional[date], nights: int, adults: int,
                      timeout: float) -> RenderResult:
        res = RenderResult()
        t0 = asyncio.get_running_loop().time()
        stage = ["ctx"]
        def mark(x):
            stage[0] = x
            if self.log:
                self.log.info("render %s %s %.1fs", url[-40:], x, asyncio.get_running_loop().time() - t0)
        if engine == "guestline" and "guestline.app" in (urlsplit(url).hostname or ""):
            target = guestline_results_url(url, check_in, nights, adults)
        elif engine == "netaffinity":
            target = netaffinity_results_url(url, check_in, nights)
        else:
            target = url
        # Fresh context per URL: no cookies, sessions or baskets carried over from earlier URLs
        # (a shared Guestline basket made later booking summaries show the wrong total at scale).
        mark("new_context")
        context = await self._browser.new_context(
            locale="en-GB", viewport={"width": 1280, "height": 900}, user_agent=DESKTOP_UA)
        await context.route("**/*", self._route)
        page = await context.new_page()
        pending: List[Any] = []

        async def grab(resp) -> None:
            try:
                ct = (resp.headers or {}).get("content-type", "")
                if "json" in ct and resp.status == 200:
                    body = await resp.text()
                    if len(body) < 1_500_000:
                        res.responses.append({"url": resp.url, "body": body})
            except Exception:
                pass

        page.on("response", lambda r: pending.append(asyncio.ensure_future(grab(r))))
        try:
            nav_timeout = int(min(timeout, 30.0) * 1000)
            mark("goto")
            resp = await page.goto(target, wait_until="domcontentloaded", timeout=nav_timeout)
            res.status = resp.status if resp else 0
            mark("challenge_loop")
            # Cloudflare and similar interstitials can clear themselves after a few seconds in a real browser.
            for _ in range(6):
                title = (await page.title() or "").lower()
                if not any(m in title for m in ("just a moment", "attention required")):
                    break
                await page.wait_for_timeout(2000)
            try:
                await page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            # Only result-specific signals end the wait. Hotel marketing text can contain prices such as
            # "£55 dinner credit", which used to end the wait before the room prices had loaded.
            mark("marker_wait")
            deadline = asyncio.get_running_loop().time() + min(20.0, max(5.0, timeout / 2))
            while asyncio.get_running_loop().time() < deadline:
                txt = await page.inner_text("body")
                low = txt.lower()
                if any(m in low for m in RESULT_MARKERS) or any(m in low for m in NO_AVAIL_MARKERS):
                    break
                await page.wait_for_timeout(800)
            await page.wait_for_timeout(700)
            if engine == "netaffinity" and "search/date/" in target:
                # The widget sometimes stays on its packages view when the dated results route is not picked up.
                # Re-apply the route once (client-side navigation, still read-only).
                try:
                    low = (await page.inner_text("body")).lower()
                    want = target.split("#!", 1)[1]
                    if "total price" not in low and not any(m in low for m in NO_AVAIL_MARKERS):
                        await page.evaluate("h => { window.location.hash = h; }", "!" + want)
                        for _ in range(15):
                            await page.wait_for_timeout(800)
                            low = (await page.inner_text("body")).lower()
                            if "total price" in low or any(m in low for m in NO_AVAIL_MARKERS):
                                break
                except Exception:
                    pass
            mark("read_text")
            res.final_url = page.url
            res.text = await page.inner_text("body")
            res.html = await page.content()
            head = (res.text[:3000] + " " + (await page.title() or "")).lower()
            if any(m in head for m in CHALLENGE_MARKERS) and not re.search(r"[\u00a3$\u20ac]\s?\d", res.text):
                res.challenged = True
                res.error_code = "BLOCKED"
                res.hint = ("The booking site showed a bot-protection challenge to the browser. "
                            "Try again later or ask your booking-engine vendor about allow-listing the audit.")
                return res
            if engine == "guestline":
                res.summary_text = await self._guestline_summary(page)
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            res.ok = True
            self.pages_rendered += 1
            return res
        finally:
            mark("close from " + stage[0])
            try:
                await asyncio.wait_for(context.close(), timeout=5)
            except Exception:
                pass

    async def _guestline_summary(self, page) -> str:
        """Click the first rate's Select to open the 'Your Booking' summary. Never continues to checkout."""
        try:
            btn = page.get_by_role("button", name=re.compile(r"^\s*select\s*$", re.I))
            if await btn.count() == 0:
                return ""
            await btn.first.evaluate("e => e.click()")
            for _ in range(10):
                await page.wait_for_timeout(700)
                txt = await page.inner_text("body")
                if "your booking" in txt.lower() and re.search(r"\btotal\b", txt, re.I):
                    await page.wait_for_timeout(800)
                    return await page.inner_text("body")
            return ""
        except Exception:
            return ""


def have_display() -> bool:
    return bool(os.environ.get("DISPLAY")) or shutil.which("Xvfb") is not None
