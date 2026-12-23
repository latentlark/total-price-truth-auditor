"""Real fetcher exercised through httpx.MockTransport: no sockets, no DNS."""
import asyncio

import httpx
import pytest

from src import fetcher
from src.fetcher import httpx_fetch


@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    async def public(host):
        return not host.startswith("private-")
    monkeypatch.setattr(fetcher, "_resolves_public", public)


def client_for(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False,
                             headers={"User-Agent": fetcher.USER_AGENT})


def fetch(handler, url="https://booking.eu.guestline.app/X/"):
    async def go():
        async with client_for(handler) as c:
            return await httpx_fetch(url, 5, client=c)
    return asyncio.run(go())


def test_ok_html():
    r = fetch(lambda req: httpx.Response(200, text="<html>hi</html>", headers={"content-type": "text/html"}))
    assert r.error_code is None and "hi" in r.text


def test_sends_identifying_user_agent_and_single_get():
    seen = []

    def h(req):
        seen.append((req.method, req.headers["user-agent"]))
        return httpx.Response(200, text="x", headers={"content-type": "text/html"})
    fetch(h)
    assert seen == [("GET", fetcher.USER_AGENT)] and "LatentLark" in seen[0][1]


def test_403_and_429_are_blocked():
    assert fetch(lambda req: httpx.Response(403, text="no")).error_code == "BLOCKED"
    assert fetch(lambda req: httpx.Response(429, text="slow down")).error_code == "BLOCKED"


def test_timeout_and_network_errors_are_codes_not_exceptions():
    def boom(req):
        raise httpx.ReadTimeout("slow", request=req)
    assert fetch(boom).error_code == "TIMEOUT"

    def down(req):
        raise httpx.ConnectError("refused", request=req)
    r = fetch(down)
    assert r.error_code == "NETWORK_ERROR" and "ConnectError" in r.hint


def test_follows_public_redirect_but_not_private_one():
    def h(req):
        if req.url.path == "/start":
            return httpx.Response(302, headers={"location": "/final"})
        return httpx.Response(200, text="done", headers={"content-type": "text/html"})
    assert fetch(h, "https://hotel.example.com/start").text == "done"

    def evil(req):
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})
    assert fetch(evil, "https://hotel.example.com/start").error_code == "URL_NOT_ALLOWED"

    def evil2(req):
        return httpx.Response(302, headers={"location": "https://private-host.example.com/"})
    r = fetch(evil2, "https://hotel.example.com/start")
    assert r.error_code == "URL_NOT_ALLOWED"


def test_redirect_loop_is_bounded():
    r = fetch(lambda req: httpx.Response(302, headers={"location": "/again"}), "https://hotel.example.com/a")
    assert r.error_code == "HTTP_ERROR" and "redirect" in r.hint.lower()


def test_private_resolving_host_not_contacted():
    called = []
    r = fetch(lambda req: called.append(1) or httpx.Response(200, text="x"), "https://private-box.example.com/")
    assert r.error_code == "URL_NOT_ALLOWED" and not called


def test_response_size_is_capped():
    big = "a" * (fetcher.MAX_BYTES + 500_000)
    r = fetch(lambda req: httpx.Response(200, text=big, headers={"content-type": "text/html"}))
    assert r.error_code is None and len(r.text) <= fetcher.MAX_BYTES + 70000


def test_non_html_content_type():
    r = fetch(lambda req: httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"}))
    assert r.error_code == "UNEXPECTED_CONTENT_TYPE"
