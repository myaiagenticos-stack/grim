"""Chief fix D tests: browser_hands + web_intel hardening.

is_sensitive card/OTP/order/checkout, hard-refuse password/OTP
fill/type, verified-tab paste + clipboard restore, no --no-sandbox,
service_workers block, env allowlist, download cap/ext/O_EXCL,
web_intel host-guard parity, local Chromium discovery, redact_url
widen/IPv6/errors, proxy only GRIM_PROXY, yt fullscreen/pause intent
+ Infinity, stale yt results. All offline/mocked.
Run: python3 -m pytest tests/test_chief_browser.py -q
"""
import asyncio
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("GRIM_BROWSER_DNS_CHECK", "0")

from hands import browser_hands as B
from hands import web_intel as W
from hands import x11_hands as X

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SensitiveTest(unittest.TestCase):
    def test_card_otp_order_checkout_variants(self):
        for label in ("Check-out", "checkout", "Proceed to checkout",
                      "Order now", "Place your order", "Complete order",
                      "Review order", "Add credit card", "Cardholder name",
                      "cardNumber", "card_number", "CC number", "CVC",
                      "One-time code", "one time passcode", "OTP",
                      "Verification code", "Security code", "2FA code",
                      "Two-factor authentication", "MM/YY", "Billing address",
                      "IBAN", "Pay with card", "Ｃｈｅｃｋｏｕｔ",
                      "check\u200bout"):
            self.assertTrue(B.is_sensitive("click_text", label), label)
            self.assertTrue(B.is_sensitive("fill", label, "x"), label)

    def test_no_false_positives(self):
        for label in ("Read more", "Discard draft", "Shipping info",
                      "Track order", "Order history", "Pinned posts",
                      "Next page", "Search"):
            self.assertFalse(B.is_sensitive("click_text", label), label)

    def test_card_number_value_sensitive(self):
        self.assertTrue(B.is_sensitive(
            "fill", "Name", "4111 1111 1111 1111"))
        self.assertTrue(B.is_sensitive(
            "type", "4111111111111111", ""))
        self.assertFalse(B.is_sensitive(
            "fill", "Name", "4111 1111 1111 1112"))  # Luhn-invalid


class FakeKeyboard:
    def __init__(self):
        self.typed, self.pressed = [], []

    async def type(self, text):
        self.typed.append(text)

    async def press(self, key):
        self.pressed.append(key)


class FakeLocator:
    def __init__(self, page, attrs=None, exists=True):
        self.page, self.attrs, self.exists = page, attrs or {}, exists
        self.filled = []

    @property
    def first(self):
        return self

    async def wait_for(self, state=None, timeout=None):
        if not self.exists:
            raise TimeoutError("no element")

    async def evaluate(self, js, timeout=None):
        return self.attrs

    async def fill(self, text, timeout=None):
        self.filled.append(text)


class FakePage:
    def __init__(self, url="https://example.com/"):
        self.url = url
        self.keyboard = FakeKeyboard()
        self.goto_urls = []
        self.locator_attrs = {"type": "text", "name": "q"}
        self.active_attrs = {"type": "text", "name": "q"}
        self.extract_results = []
        self.fs_state = False
        self.paused = False
        self._closed = False

    def is_closed(self):
        return self._closed

    def on(self, event, cb):
        pass

    async def title(self):
        return "Fake"

    async def goto(self, url, **k):
        self.goto_urls.append(url)
        self.url = url

    async def bring_to_front(self):
        pass

    async def close(self):
        self._closed = True

    async def wait_for_timeout(self, ms):
        pass

    async def wait_for_selector(self, sel, **k):
        pass

    async def wait_for_url(self, pattern, timeout=None):
        pass

    def get_by_role(self, role, name=None):
        return FakeLocator(self, self.locator_attrs)

    def get_by_label(self, label):
        return FakeLocator(self, self.locator_attrs, exists=False)

    def get_by_placeholder(self, label):
        return FakeLocator(self, self.locator_attrs, exists=False)

    async def evaluate(self, js, arg=None):
        if js == B._ACTIVE_FIELD_JS:
            return self.active_attrs
        if js == B._YT_EXTRACT_JS:
            return self.extract_results
        if isinstance(arg, dict) and arg.get("op") == "seek":
            return {"before": {"t": 100.0}, "t": 130.0, "duration": 0,
                    "live": True, "volume": 0.5, "paused": False,
                    "muted": False}
        if "fullscreenElement" in str(js) and arg is not None or \
                (isinstance(arg, bool) and "fullscreen" in str(js)):
            want = arg
            self.fs_state = (not self.fs_state) if want is None else want
            return self.fs_state
        if "wantPaused" in str(js):
            want = arg
            self.paused = (not self.paused) if want is None else want
            return {"paused": self.paused, "t": 42.0}
        if "fullscreenElement" in str(js):
            return self.fs_state
        return None


class FakeCtx:
    def __init__(self, pages):
        self.pages = pages

    async def new_page(self):
        p = FakePage("about:blank")
        self.pages.append(p)
        return p

    async def close(self):
        pass


class BrowserActionTest(unittest.TestCase):
    def setUp(self):
        self.page = FakePage()
        self.ctx = FakeCtx([self.page])
        B._ctx, B._page, B._pw = self.ctx, self.page, object()
        B._ref_labels.clear()
        B._clear_yt_results()

    def tearDown(self):
        B._ctx = B._page = B._pw = None
        B._clear_yt_results()

    def run_action(self, *args):
        return asyncio.run(B.action(*args))

    def test_fill_password_label_hard_refused(self):
        for label in ("Password", "One-time code", "OTP", "PIN",
                      "Verification code"):
            out = self.run_action("fill", label, "secret123")
            self.assertIn("refused", out, label)

    def test_fill_password_element_hard_refused(self):
        # Benign label, password element underneath.
        self.page.locator_attrs = {"type": "password", "name": "field1"}
        out = self.run_action("fill", "Code", "secret123")
        self.assertIn("refused", out)
        self.page.locator_attrs = {"type": "text",
                                   "autocomplete": "one-time-code"}
        out = self.run_action("fill", "Code", "123456")
        self.assertIn("refused", out)

    def test_fill_normal_field_ok(self):
        out = self.run_action("fill", "Search", "debian")
        self.assertEqual(out, "Filled 'Search'.")

    def test_type_into_password_focus_hard_refused(self):
        self.page.active_attrs = {"type": "password", "name": "pw"}
        out = self.run_action("type", "", "hunter2")
        self.assertIn("refused", out)
        self.assertEqual(self.page.keyboard.typed, [])
        self.page.active_attrs = {"type": "text",
                                  "autocomplete": "one-time-code"}
        out = self.run_action("type", "", "123456")
        self.assertIn("refused", out)
        self.assertEqual(self.page.keyboard.typed, [])

    def test_type_normal_ok(self):
        out = self.run_action("type", "", "hello")
        self.assertEqual(out, "Typed.")
        self.assertEqual(self.page.keyboard.typed, ["hello"])

    def test_stale_yt_results_cleared_on_open(self):
        B._yt_results = [{"title": "old",
                          "href": "https://www.youtube.com/watch?v=old"}]
        out = self.run_action("open", "example.org")
        self.assertTrue(out.startswith("Opened"), out)
        self.assertEqual(B._yt_results, [])

    def test_yt_play_stale_search_reextracts(self):
        self.page.url = ("https://www.youtube.com/results"
                         "?search_query=new")
        B._yt_results = [{"title": "old",
                          "href": "https://www.youtube.com/watch?v=old"}]
        B._yt_results_url = B._yt_results_key(
            "https://www.youtube.com/results?search_query=old")
        self.page.extract_results = [
            {"title": "new",
             "href": "https://www.youtube.com/watch?v=new"}]
        with mock.patch.object(B, "_arm_auto_skip", lambda page: None):
            out = self.run_action("yt_play", "1")
        self.assertIn("Playing #1", out)
        self.assertEqual(self.page.goto_urls,
                         ["https://www.youtube.com/watch?v=new"])

    def test_yt_fullscreen_intent(self):
        self.page.url = "https://www.youtube.com/watch?v=x"
        self.page.fs_state = False
        out = self.run_action("yt_fullscreen", "exit fullscreen")
        self.assertIn("off", out)
        self.assertFalse(self.page.fs_state)  # did not turn ON
        out = self.run_action("yt_fullscreen", "fullscreen on")
        self.assertIn("on", out)
        self.assertTrue(self.page.fs_state)
        out = self.run_action("yt_fullscreen", "fullscreen on")
        self.assertTrue(self.page.fs_state)  # stays on, no toggle off
        out = self.run_action("yt_fullscreen", "exit")
        self.assertFalse(self.page.fs_state)

    def test_yt_pause_intent(self):
        self.page.url = "https://www.youtube.com/watch?v=x"
        self.page.paused = True
        out = self.run_action("yt_pause", "pause")
        self.assertIn("paused", out)
        self.assertTrue(self.page.paused)  # did not start playing
        out = self.run_action("yt_pause", "play")
        self.assertIn("playing", out)
        self.assertFalse(self.page.paused)
        out = self.run_action("yt_pause", "resume")
        self.assertFalse(self.page.paused)
        out = self.run_action("yt_pause", "pause")
        self.assertTrue(self.page.paused)

    def test_yt_seek_live_infinity(self):
        self.page.url = "https://www.youtube.com/watch?v=live"
        out = self.run_action("yt_seek", "+30")
        self.assertIn("live", out)
        self.assertEqual(B._fmt_time(float("inf")), "live")
        self.assertEqual(B._fmt_time(float("nan")), "0:00")
        self.assertIn("Number.isFinite", B._VIDEO_JS)




class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        patcher = mock.patch.object(B, "DOWNLOADS", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_download(self, name, data=b"hello", tmp_size=None):
        tmpfile = os.path.join(self.tmp, "pw-temp")
        with open(tmpfile, "wb") as f:
            f.write(b"x" * (tmp_size if tmp_size is not None else len(data)))

        class DL:
            suggested_filename = name
            deleted = False

            async def path(self):
                return tmpfile

            async def save_as(self, dest):
                with open(dest, "wb") as f:
                    f.write(data)

            async def delete(self):
                DL.deleted = True
        return DL()

    def test_blocked_extensions(self):
        for name in ("evil.exe", "invoice.pdf.exe", "invoice.exe.pdf",
                     "run.sh", "x.desktop", "page.html", "img.svg",
                     ".bashrc", "setup.msi", "a.appimage"):
            self.assertIsNotNone(B._download_block_reason(name), name)
            out = asyncio.run(B._save_download(self.fake_download(name)))
            self.assertIn("refused", out, name)
        self.assertIsNone(B._download_block_reason("report.pdf"))
        self.assertIsNone(B._download_block_reason("photo.jpg"))

    def test_size_cap(self):
        with mock.patch.dict(os.environ,
                             {"GRIM_DOWNLOAD_MAX_BYTES": "1000000"}):
            out = asyncio.run(B._save_download(
                self.fake_download("big.zip", tmp_size=2_000_000)))
            self.assertIn("refused", out)
            self.assertIn("size", out)
            self.assertFalse(os.path.exists(
                os.path.join(self.tmp, "big.zip")))

    def test_unique_o_excl_never_overwrites_or_follows_symlink(self):
        existing = os.path.join(self.tmp, "report.pdf")
        with open(existing, "w") as f:
            f.write("original")
        out = asyncio.run(B._save_download(
            self.fake_download("report.pdf", b"newdata")))
        self.assertTrue(out.endswith("report (1).pdf"), out)
        with open(existing) as f:
            self.assertEqual(f.read(), "original")
        # Pre-planted symlink at the target name is not followed.
        target = os.path.join(self.tmp, "victim.txt")
        with open(target, "w") as f:
            f.write("victim")
        os.symlink(target, os.path.join(self.tmp, "notes.txt"))
        out = asyncio.run(B._save_download(
            self.fake_download("notes.txt", b"payload")))
        self.assertTrue(out.endswith("notes (1).txt"), out)
        with open(target) as f:
            self.assertEqual(f.read(), "victim")
        self.assertEqual(oct(os.stat(out).st_mode)[-3:], "600")


class EnvAndLaunchTest(unittest.TestCase):
    def test_env_allowlist_browser(self):
        env = B._launch_env({"PATH": "/bin", "HOME": "/h",
                             "DISPLAY": ":1", "LC_ALL": "C",
                             "GEMINI_API_KEY": "secret",
                             "HTTPS_PROXY": "http://evil",
                             "GRIM_PROXY": "http://evil"})
        self.assertEqual(env["DISPLAY"], ":1")
        self.assertEqual(env["LC_ALL"], "C")
        for leaked in ("GEMINI_API_KEY", "HTTPS_PROXY", "GRIM_PROXY"):
            self.assertNotIn(leaked, env)

    def test_env_allowlist_web_intel(self):
        env = W._launch_env({"PATH": "/bin", "HOME": "/h",
                             "API_KEY": "secret",
                             "ALL_PROXY": "http://evil"})
        self.assertNotIn("API_KEY", env)
        self.assertNotIn("ALL_PROXY", env)

    def test_no_no_sandbox_and_service_workers_blocked(self):
        for rel in ("hands/browser_hands.py", "hands/web_intel.py"):
            with open(os.path.join(ROOT, rel)) as f:
                src = f.read()
            self.assertNotIn('"--no-sandbox"', src, rel)
            self.assertIn('service_workers="block"', src, rel)
            self.assertIn("chromium_sandbox", src, rel)


class WebIntelGuardTest(unittest.TestCase):
    def test_host_parity_blocked(self):
        for bad in ("https://ｌｏｃａｌｈｏｓｔ/", "https://%6cocalhost/",
                    "https://nas.lan/", "https://printer.home/",
                    "https://intranet/", "intranet:8080/admin",
                    "https://sub.localhost/", "http://[fe80::1%25eth0]/",
                    "https://example。lan/", "https://nas.internal/",
                    "http://100.64.0.1/", "http://[64:ff9b:1::1]/"):
            with self.assertRaises(ValueError, msg=bad):
                W.validate_url(bad, resolve=False)

    def test_host_parity_allowed_normalized(self):
        self.assertEqual(W.validate_url("example.com", resolve=False),
                         "https://example.com")
        self.assertEqual(
            W.validate_url("https://EXAMPLE.com./x", resolve=False),
            "https://example.com/x")
        self.assertEqual(
            W.validate_url("https://münchen.de/", resolve=False),
            "https://xn--mnchen-3ya.de/")
        self.assertEqual(
            W.validate_url("http://[2606:4700:4700::1111]/x",
                           resolve=False),
            "http://[2606:4700:4700::1111]/x")

    def test_local_chromium_discovery_no_brave(self):
        self.assertNotIn("brave", " ".join(W._BROWSER_BIN_NAMES))
        with mock.patch.object(B, "chromium_path",
                               return_value="/tmp/chrome-linux64/chrome"):
            self.assertEqual(W._browser_executable(),
                             "/tmp/chrome-linux64/chrome")

    def test_proxy_only_grim_proxy(self):
        env = {"HTTPS_PROXY": "http://evil", "https_proxy": "http://evil",
                "ALL_PROXY": "http://evil", "all_proxy": "http://evil"}
        self.assertIsNone(W._proxy_from_env(None, env))
        env["GRIM_PROXY"] = "http://127.0.0.1:8080"
        self.assertEqual(W._proxy_from_env(None, env),
                         "http://127.0.0.1:8080")
        self.assertEqual(W._proxy_from_env("http://explicit", env),
                         "http://explicit")

    def test_redact_widen_ipv6_errors(self):
        self.assertEqual(
            W.redact_url("https://user:pass@x.com/p?token=abc&q=1"),
            "https://x.com/p?token=***&q=1")
        self.assertEqual(
            W.redact_url("https://[::1]:8080/p?api_key=zzz&x=1&x=2"),
            "https://[::1]:8080/p?api_key=***&x=1&x=2")
        self.assertNotIn("abc", W.redact_url(
            "https://x.com:99999/p?session=abc"))
        out = W.redact_url(
            "https://x.com/reset/SECRET/done?code=oauth&next=/home")
        self.assertNotIn("SECRET", out)
        self.assertNotIn("oauth", out)
        self.assertNotIn("leak", W.redact_url(
            "https://x.com/cb#access_token=leak"))
        err = W.redact_url(
            "fetch https://user:pass@x.com/p?token=abc failed; "
            "password=hunter2 Bearer xyz.123")
        for leaked in ("pass@", "token=abc", "hunter2", "xyz.123"):
            self.assertNotIn(leaked, err)
        # Non-secret params survive.
        self.assertIn("monkey=banana", W.redact_url(
            "https://x.com/p?monkey=banana&q=1"))


class FetchJsLaunchTest(unittest.TestCase):
    def test_launch_kwargs_sandbox_env_sw(self):
        captured = {}

        class FakePage:
            url = "https://example.com/"

            async def goto(self, url, **k):
                class R:
                    status = 200
                return R()

            async def wait_for_load_state(self, *a, **k):
                pass

            async def mouse_wheel(self, *a):
                pass

            class mouse:
                @staticmethod
                async def wheel(x, y):
                    pass

            async def wait_for_timeout(self, ms):
                pass

            async def content(self):
                return "<html><body>ok</body></html>"

        class FakeCtx:
            async def new_page(self):
                return FakePage()

            async def route(self, pattern, handler):
                captured["route"] = pattern

            async def close(self):
                pass

        class FakeBrowser:
            def is_connected(self):
                return True

            async def new_context(self, **kw):
                captured["context"] = kw
                return FakeCtx()

            async def close(self):
                pass

        class FakeChromium:
            async def launch(self, **kw):
                captured["launch"] = kw
                return FakeBrowser()

        class FakePw:
            chromium = FakeChromium()

            async def stop(self):
                pass

        async def fake_start():
            return FakePw()

        fake_api = types.ModuleType("playwright.async_api")
        fake_api.async_playwright = lambda: types.SimpleNamespace(
            start=fake_start)
        fake_pkg = types.ModuleType("playwright")
        fake_pkg.async_api = fake_api
        holder = {}
        with mock.patch.dict(sys.modules,
                             {"playwright": fake_pkg,
                              "playwright.async_api": fake_api}), \
                mock.patch.object(W, "validate_url",
                                  side_effect=lambda u: u), \
                mock.patch.object(W, "_browser_executable",
                                  return_value="/tmp/chrome-linux64/chrome"), \
                mock.patch.dict(os.environ,
                                {"SECRET_KEY": "leak",
                                 "HTTPS_PROXY": "http://evil"}):
            status, final, html, _ = asyncio.run(W._fetch_js(
                "https://example.com/", 5, None, None, None, holder))
        self.assertEqual(status, 200)
        launch = captured["launch"]
        self.assertTrue(launch["chromium_sandbox"])
        self.assertNotIn("--no-sandbox", launch["args"])
        self.assertEqual(launch["executable_path"],
                         "/tmp/chrome-linux64/chrome")
        self.assertNotIn("SECRET_KEY", launch["env"])
        self.assertNotIn("HTTPS_PROXY", launch["env"])
        self.assertEqual(captured["context"]["service_workers"], "block")
        self.assertFalse(captured["context"]["accept_downloads"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
