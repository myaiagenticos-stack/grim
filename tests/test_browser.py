"""Browser hands unit tests — offline, fake Playwright pages.
Run: .venv/bin/python tests/test_browser.py"""
import sys as _sys, os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import asyncio, os, tempfile
from unittest import mock
from hands import browser_hands as B

# ---- local Chromium only: Brave never selected ----
assert not hasattr(B, "brave_path")
assert not hasattr(B, "desktop_brave_new_tab_or_window")
assert "browser-profile" in B.PROFILE
assert "brave" not in B.PROFILE.lower()
assert "Brave not used" in B.browser_status() or "brave" in B.browser_status().lower()

# ---- private-IP / localhost / .local guard ----
for bad in ("http://127.0.0.1/admin", "http://192.168.1.1/", "10.0.0.5",
            "localhost", "localhost:8080/admin", "printer.local",
            "http://nas.local/", "http://[::1]/", "http://[64:ff9b::7f00:1]/",
            "2130706433", "http://100.64.0.1/", "http://169.254.1.1/"):
    try:
        B.normalize_url(bad); raise AssertionError(bad)
    except ValueError:
        pass
    assert B.is_sensitive("open", bad), bad
    assert B.is_sensitive("new_tab", bad), bad
assert B.normalize_url("example.com") == "https://example.com"
assert "duckduckgo.com" in B.normalize_url("linux news today")
assert B.url_block_reason("https://example.com/") is None

# ---- sensitive synonyms ----
for label in ("Send money", "Submit", "Confirm", "Donate now",
              "Subscribe", "Card", "Expiry date", "PIN", "Pay now"):
    assert B.is_sensitive("click_text", label), label
assert B.is_sensitive("fill", "Card expiry", "12/28")
assert B.is_sensitive("press", "Return")
assert B.is_sensitive("press", "Enter")
assert B.is_sensitive("press", "Control+Enter")
assert not B.is_sensitive("click_text", "Read more")
assert not B.is_sensitive("click_text", "Discard draft")  # card != discard
assert not B.is_sensitive("press", "Escape")

# ---- seek parsing ----
assert B.parse_seek("2:30") == ("abs", 150)
assert B.parse_seek("at 1:02:03") == ("abs", 3723)
assert B.parse_seek("7s") == ("rel", 7)
assert B.parse_seek("+30") == ("rel", 30)
assert B.parse_seek("-20") == ("rel", -20)
assert B.parse_seek("back 10 seconds") == ("rel", -10)
assert B.parse_seek("1m30s") == ("rel", 90)
assert B.parse_seek("2 minutes") == ("rel", 120)
assert B.parse_seek("+2:30") == ("rel", 150)
assert B.parse_seek("banana") is None

# ---- WM_CLASS focus matching (Grim Chromium, never Brave/title) ----
assert B._is_grim_browser_wm_class("grim-browser.Grim-browser")
assert B._is_grim_browser_wm_class("chromium.Chromium")
assert not B._is_grim_browser_wm_class("brave-browser.Brave-browser")
assert not B._is_grim_browser_wm_class("com.brave.Browser")
assert not B._is_grim_browser_wm_class("firefox.Firefox")
wmctrl = ("0x03a00003  0 firefox.Firefox  host Grim new world - Mozilla\n"
          "0x03a00004  0 grim-browser.Grim-browser  host YouTube - Grim\n")
wins = B.parse_wmctrl_lx(wmctrl)
assert [w["id"] for w in wins] == ["0x03a00003", "0x03a00004"]
assert B.focus_grim_browser_window(wmctrl) is True
assert B.focus_grim_browser_window(wmctrl.splitlines()[0]) is False

# ---- launch env fallbacks ----
with mock.patch.dict(os.environ, {}, clear=True):
    env = B._launch_env()
    assert env["DISPLAY"] == ":0"
with mock.patch.dict(os.environ, {"DISPLAY": ":1",
                                  "XAUTHORITY": "/tmp/xauth"}):
    env = B._launch_env()
    assert env["DISPLAY"] == ":1" and env["XAUTHORITY"] == "/tmp/xauth"

# ---- fake page/context action tests ----
class FakeKeyboard:
    async def press(self, key): pass
    async def type(self, text): pass

class FakePage:
    def __init__(self, url="about:blank"):
        self.url = url
        self._closed = False
        self.keyboard = FakeKeyboard()
        self.goto_urls = []
    def is_closed(self): return self._closed
    async def title(self): return "Fake"
    async def goto(self, url, **k):
        self.goto_urls.append(url); self.url = url
    async def bring_to_front(self): pass
    async def close(self): self._closed = True
    def on(self, event, cb): pass
    async def wait_for_timeout(self, ms): pass
    async def wait_for_url(self, pattern, timeout=None): pass
    async def wait_for_selector(self, sel, **k): pass
    async def evaluate(self, js, arg=None):
        if isinstance(arg, dict) and arg.get("op") == "seek":
            return {"before": {"t": 10.0}, "t": float(arg["secs"])
                    if arg["mode"] == "abs" else 10.0 + arg["secs"],
                    "duration": 600.0, "volume": 0.5, "paused": False,
                    "muted": False}
        return None

class FakeCtx:
    def __init__(self, pages): self.pages = pages
    async def new_page(self):
        p = FakePage(); self.pages.append(p); return p
    async def close(self): pass

async def _actions():
    page = FakePage("https://example.com/")
    ctx = FakeCtx([page])
    B._ctx, B._page, B._pw = ctx, page, object()
    B._ref_labels.update({"e1": "button Pay now [ref=e1]"})
    assert B.is_sensitive("click_ref", "e1")
    # open private: hard blocked, no navigation
    out = await B.action("open", "http://192.168.1.1/admin")
    assert out.startswith("ERROR") and "blocked" in out, out
    assert page.url == "https://example.com/"
    # open ok: clears stale ref labels
    out = await B.action("open", "example.org")
    assert out.startswith("Opened"), out
    assert B._ref_labels == {}, B._ref_labels
    assert not B.is_sensitive("click_ref", "e1")  # chief rule: unknown/stale ref = gui, backend rejects w/o clicking; only KNOWN pay label is sensitive
    # search private + new_tab private blocked
    assert "ERROR" in await B.action("search", "localhost:8080")
    assert "ERROR" in await B.action("new_tab", "http://10.0.0.1/")
    assert len(ctx.pages) == 1
    # post-nav redirect to private: undone to about:blank
    page.url = "http://127.0.0.1/secret"
    blocked = await B._post_nav_guard(page)
    assert blocked and "blocked" in blocked and page.url == "about:blank"
    # switch_tab bounds
    assert "ERROR" in await B.action("switch_tab", "5")
    assert "ERROR" in await B.action("switch_tab", "-1")
    assert "ERROR" in await B.action("switch_tab", "banana")
    out = await B.action("switch_tab", "@t0")
    assert out.startswith("Tab 0"), out
    # yt_skip only on YouTube host (lookalike host rejected too)
    page.url = "https://example.com/watch"
    assert "only works on a YouTube" in await B.action("yt_skip")
    page.url = "https://youtube.evil.com/watch?v=x"
    assert "only works on a YouTube" in await B.action("yt_skip")
    assert B.is_youtube_url("https://www.youtube.com/watch?v=x")
    assert not B.is_youtube_url("https://youtube.evil.com/")
    # yt_seek absolute 2:30 verified via JS state
    page.url = "https://www.youtube.com/watch?v=x"
    out = await B.action("yt_seek", "2:30")
    assert "2:30" in out, out
    out = await B.action("yt_seek", "7s")
    assert "0:17" in out, out
    # dead page adopt: current closed, survivor adopted
    survivor = FakePage("https://example.net/")
    ctx.pages = [page, survivor]
    page._closed = True
    B._page = page
    adopted = await B._adopt_or_reset()
    assert adopted is survivor and B._page is survivor
    # all pages dead but ctx alive: fresh page
    survivor._closed = True
    ctx.pages = [survivor]
    fresh = await B._adopt_or_reset()
    assert fresh is not None and not fresh.is_closed()
    # auto-skip pileup: arming twice cancels the first watcher
    yt = FakePage("https://www.youtube.com/watch?v=x")
    t1 = B._arm_auto_skip(yt)
    t2 = B._arm_auto_skip(yt)
    await asyncio.sleep(0.05)
    assert t1.cancelled() or t1.done()
    assert not t2.done()
    B._cancel_auto_skip()
    await asyncio.sleep(0.05)
    assert t2.cancelled() or t2.done()
    B._ctx = B._page = B._pw = None

asyncio.run(_actions())
print("BROWSER TESTS PASSED ✅")
