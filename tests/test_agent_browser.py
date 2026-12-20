"""agent-browser backend tests — offline, mock subprocess CLI.
Run: python3 -m unittest tests.test_agent_browser
Covers: local-only Chromium/config (no Brave/cloud), argv/env/ban
contract, pinned CLI + local Chromium install, snapshot refs,
single-window tab manager duplicate prevention + focus verify,
YouTube tab reuse/nth/quality, exact emergency Patchright reason."""
import asyncio
import json
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("GRIM_BROWSER_DNS_CHECK", "0")

from hands import agent_browser as AB
from hands import browser_hands as B


class FakeCLI:
    """Scripted agent-browser CLI: records argv/env, returns the
    {success,data} JSON envelope like the real --json mode."""

    def __init__(self):
        self.calls = []          # (argv, env)
        self.tabs = [{"id": "t1", "label": "", "active": True,
                      "url": "https://www.youtube.com/watch?v=old",
                      "title": "Old video - YouTube"}]
        self.url = self.tabs[0]["url"]
        self.title = "Old video - YouTube"
        self.quality_cur = 720
        self.click_text_result = {"count": 1, "exact": True,
                                  "clicked": True, "labels": ["Go"]}
        self.snapshot_text = ('- button "Pay now" [ref=e1]\n'
                              '- textbox "Search" [ref=e2]\n'
                              '- link "Home" @e3')

    def _data(self, cmd):
        verb = cmd[0]
        if verb == "tab" and len(cmd) == 1:
            return {"tabs": [dict(t, active=(t["url"] == self.url))
                             for t in self.tabs]}
        if verb == "tab" and cmd[1] == "new":
            url = cmd[-1] if cmd[-1].startswith("http") else "about:blank"
            self.tabs.append({"id": f"t{len(self.tabs) + 1}",
                              "label": "", "url": url, "title": "",
                              "active": True})
            self.url = url
            return {"id": self.tabs[-1]["id"]}
        if verb == "tab" and cmd[1] == "close":
            self.tabs = [t for t in self.tabs if t["id"] != cmd[2]]
            self.url = self.tabs[-1]["url"] if self.tabs else "about:blank"
            return {}
        if verb == "tab":  # switch
            tab = next(t for t in self.tabs
                       if cmd[1] in (t["id"], t["label"]))
            self.url, self.title = tab["url"], tab["title"]
            return {}
        if verb == "open":
            self.url = cmd[1]
            for t in self.tabs:
                if t.get("active"):
                    t["url"] = self.url
            self.title = ("YouTube" if "youtube" in self.url
                          else "Fake page")
            return {"url": self.url}
        if verb == "snapshot":
            return {"snapshot": self.snapshot_text,
                    "refs": {"e1": {"role": "button", "name": "Pay now"}}}
        if verb == "get" and cmd[1] == "url":
            return {"url": self.url}
        if verb == "get" and cmd[1] == "title":
            return {"title": self.title}
        if verb == "eval":
            return {"result": self._eval(cmd[1])}
        return {}

    def _eval(self, js):
        if "a#video-title" in js:
            return [{"title": f"Video {i}",
                     "href": f"https://www.youtube.com/watch?v=v{i}"}
                    for i in (1, 2, 3)]
        if "setPlaybackQualityRange" in js:
            want = json.loads(js[js.rindex(")(") + 2:-1])
            return {"avail": [144, 360, 480, 720, 1080],
                    "now": "auto" if want == "auto" else f"{want}p"}
        if "getPlaybackQuality" in js:
            return self.quality_cur
        if "ytp-skip" in js:
            return True
        if "elementFromPoint" in js:
            return {"ok": True, "tag": "button"}
        if "insertText" in js:
            return {"ok": True}
        if "querySelectorAll('input" in js or "activeElement" in js:
            return {"type": "text", "name": "q", "autocomplete": ""}
        if "role=button" in js:
            return self.click_text_result
        if "innerText" in js:
            return "page body text"
        if "querySelector('video')" in js:
            return {"before": {"t": 10.0}, "t": 10.0, "duration": 600.0,
                    "volume": 0.5, "paused": False, "muted": False,
                    "live": False}
        return None

    def run(self, argv, capture_output=None, text=None, timeout=None,
            env=None):
        self.calls.append((list(argv), dict(env or {})))
        cmd = argv[argv.index("--json") + 1:]
        return types.SimpleNamespace(
            returncode=0, stderr="",
            stdout=json.dumps({"success": True, "data": self._data(cmd)}))

    def verbs(self):
        return [a[a.index("--json") + 1] for a, _ in self.calls]


class WrapperContractTest(unittest.TestCase):
    def setUp(self):
        AB.configure("/home/u/.agent-browser/browsers/chrome-1/chrome-linux64/chrome",
                         "/home/u/.local/share/grim/browser-profile",
                         "/tmp/grim-agent-browser-test.json")
        self.cli = FakeCLI()
        self.real_run = AB.run
        patcher = mock.patch.object(
            AB, "find_binary", return_value="/home/u/.local/bin/agent-browser")
        patcher.start(); self.addCleanup(patcher.stop)
        patcher = mock.patch.object(
            AB, "run",
            lambda cmd, timeout=30, runner=None:
                self.real_run(cmd, timeout, runner=self.cli.run))
        patcher.start(); self.addCleanup(patcher.stop)

    def test_argv_shape_and_scrubbed_env(self):
        with mock.patch.dict(os.environ, {
                "GEMINI_API_KEY": "secret", "HTTPS_PROXY": "http://x",
                "AGENT_BROWSER_PROVIDER": "cloud",
                "AGENT_BROWSER_CDP": "wss://example.invalid",
                "DISPLAY": ":0"}):
            AB.run(["open", "https://example.com/"])
        argv, env = self.cli.calls[-1]
        self.assertEqual(argv[0], "/home/u/.local/bin/agent-browser")
        self.assertEqual(argv[argv.index("--config") + 1],
                         "/tmp/grim-agent-browser-test.json")
        self.assertEqual(argv[argv.index("--session") + 1], "grim")
        self.assertIn("--headed", argv)
        self.assertIn("--class=grim-browser", argv[argv.index("--args") + 1])
        self.assertEqual(argv[argv.index("--executable-path") + 1],
                         "/home/u/.agent-browser/browsers/chrome-1/chrome-linux64/chrome")
        self.assertEqual(argv[argv.index("--profile") + 1],
                         "/home/u/.local/share/grim/browser-profile")
        self.assertNotIn("brave", " ".join(argv).lower())
        self.assertIn("--json", argv)
        self.assertNotIn("GEMINI_API_KEY", env)
        self.assertNotIn("HTTPS_PROXY", env)
        self.assertFalse(any(k.startswith("AGENT_BROWSER_") for k in env))

    def test_banned_commands_and_flags(self):
        for cmd in (["chat", "hi"], ["plugin", "x"], ["auth", "save"],
                    ["state", "save", "a.json"], ["screenshot"],
                    ["open", "https://x.example", "--state", "a.json"],
                    ["tab", "auth"]):
            with self.assertRaises(AB.AgentBrowserError, msg=str(cmd)):
                AB.run(cmd)
        self.assertEqual(self.cli.calls, [])  # nothing ever spawned

    def test_eval_fixed_only(self):
        with self.assertRaises(AB.AgentBrowserError):
            AB.eval_fixed("document.cookie")
        with self.assertRaises(AB.AgentBrowserError):
            AB.eval_fixed("yt_quality_set", 999)
        self.assertEqual(AB.eval_fixed("yt_quality_get"), 720)

    def test_snapshot_refs_compatible(self):
        text, labels = AB.snapshot()
        self.assertIn("[ref=e1]", text)
        self.assertIn("Pay now", labels["e1"])
        self.assertIn("Search", labels["e2"])
        self.assertIn("Home", labels["e3"])  # @e3 rewritten + labelled

    def test_youtube_tab_reuse_watch_vs_home(self):
        tabs = [{"id": "t1", "label": "",
                 "url": "https://www.youtube.com/watch?v=abc"}]
        cand = AB.reuse_candidate(
            tabs, "https://www.youtube.com/results?search_query=x",
            same_host=True)
        self.assertIsNotNone(cand)  # watch tab reused, no duplicate
        self.assertEqual(AB.url_key("https://www.youtube.com/")[0],
                         AB.url_key("https://youtu.be/abc")[0])
        self.assertNotEqual(
            AB.url_key("https://www.youtube.com/watch?v=a"),
            AB.url_key("https://www.youtube.com/watch?v=b"))


class AutoInstallTest(unittest.TestCase):
    def setUp(self):
        AB._install_attempted = False
        AB._install_reason = ""
        AB._chromium_attempted = False
        AB._chromium_reason = ""
        self.addCleanup(setattr, AB, "_install_attempted", False)
        self.addCleanup(setattr, AB, "_chromium_attempted", False)

    def test_pinned_user_prefix_install(self):
        seen = {}

        def fake_runner(argv, **kw):
            seen["argv"], seen["env"] = argv, kw.get("env") or {}
            return types.SimpleNamespace(returncode=0, stdout="",
                                         stderr="")

        with mock.patch.object(AB, "find_binary",
                               side_effect=[None, "/home/u/.local/bin/agent-browser"]), \
                mock.patch.object(AB, "find_local_chromium",
                                  return_value="/home/u/.agent-browser/browsers/chrome/chrome-linux64/chrome"), \
                mock.patch.object(AB.shutil, "which",
                                  return_value="/usr/bin/npm"), \
                mock.patch.dict(os.environ, {"API_KEY": "secret"}):
            os.environ.pop("GRIM_AGENT_BROWSER_AUTOINSTALL", None)
            binary, reason = AB.ensure_installed(runner=fake_runner)
        self.assertTrue(binary.endswith("agent-browser"))
        self.assertEqual(reason, "")
        self.assertEqual(seen["argv"][1:],
                         ["install", "-g", "--prefix", AB.INSTALL_PREFIX,
                          "--no-fund", "--no-audit",
                          f"agent-browser@{AB.PINNED_VERSION}"])
        self.assertNotIn("API_KEY", seen["env"])

    def test_no_npm_exact_reason_nonblocking(self):
        with mock.patch.object(AB, "find_binary", return_value=None), \
                mock.patch.object(AB.shutil, "which", return_value=None), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GRIM_AGENT_BROWSER_AUTOINSTALL", None)
            binary, reason = AB.ensure_installed()
        self.assertIsNone(binary)
        self.assertIn("npm is not installed", reason)


class DispatchTest(unittest.TestCase):
    def setUp(self):
        self.cli = FakeCLI()
        AB.configure("/tmp/chrome-linux64/chrome", "/tmp/grim-browser-profile",
                     "/tmp/grim-agent-browser-test.json")
        self.real_run = AB.run
        for patcher in (
                mock.patch.object(AB, "find_binary",
                                  return_value="/fake/agent-browser"),
                mock.patch.object(
                    AB, "run",
                    lambda cmd, timeout=30, runner=None:
                        self.real_run(cmd, timeout, runner=self.cli.run)),
                mock.patch.object(B, "chromium_path",
                                  return_value="/tmp/chrome-linux64/chrome"),
                mock.patch.object(AB, "ensure_installed",
                                  return_value=("/fake/agent-browser", "")),
                mock.patch.object(B, "PROFILE", "/tmp/grim-browser-profile"),
                mock.patch.object(B, "CONFIG",
                                  "/tmp/grim-agent-browser-test.json"),
                mock.patch.dict(os.environ,
                                {"GRIM_BROWSER_BACKEND": "agent-browser",
                                 "GRIM_BROWSER_DNS_CHECK": "0"})):
            patcher.start(); self.addCleanup(patcher.stop)
        B._ctx = B._page = B._pw = None
        B._ab_active = False
        B._ref_labels.clear(); B._clear_yt_results()
        self.addCleanup(self._reset)

    def _reset(self):
        B._cancel_ab_auto_skip()
        B._ctx = B._page = B._pw = None
        B._ab_active = False
        B._ref_labels.clear(); B._clear_yt_results()

    def act(self, *args):
        return asyncio.run(B.action(*args))

    def test_snapshot_refs_feed_is_sensitive(self):
        out = asyncio.run(B.snapshot())
        self.assertIn("BACKEND: agent-browser", out)
        self.assertIn("Pay now", B._ref_labels["e1"])
        self.assertTrue(B.is_sensitive("click_ref", "e1"))
        self.assertFalse(B.is_sensitive("click_ref", "e3"))

    def test_click_ref_stale_instant_reject(self):
        asyncio.run(B.snapshot())
        self.cli.calls.clear()
        out = self.act("click_ref", "@e99")
        self.assertIn("unknown/stale ref", out)
        self.assertNotIn("click", self.cli.verbs())  # never attempted
        out = self.act("click_ref", "e3")
        self.assertIn("Clicked ref e3", out)
        self.assertIn("click", self.cli.verbs())

    def test_click_text_ambiguity(self):
        self.cli.click_text_result = {
            "count": 3, "exact": True, "clicked": False,
            "labels": ["Delete", "Delete", "Delete"]}
        out = self.act("click_text", "Delete")
        self.assertIn("ambiguous: 3", out)
        self.cli.click_text_result = {"count": 0, "exact": False,
                                      "clicked": False, "labels": []}
        self.assertIn("no visible element", self.act("click_text", "Nope"))

    def test_open_private_blocked_no_spawn(self):
        out = self.act("open", "http://192.168.1.1/admin")
        self.assertIn("blocked", out)
        self.assertNotIn("open", self.cli.verbs())

    def test_yt_search_reuses_watch_tab_and_play_nth(self):
        out = self.act("yt_search", "lofi beats")
        self.assertIn("1. Video 1", out)
        self.assertIn("3. Video 3", out)
        # watch tab reused for results: no new tab was created
        tab_cmds = [a for a, _ in self.cli.calls
                    if a[a.index("--json") + 1:a.index("--json") + 3]
                    == ["tab", "new"]]
        self.assertEqual(tab_cmds, [])
        self.assertEqual(len(self.cli.tabs), 1)
        out = self.act("yt_play", "2")
        self.assertIn("Playing #2", out)
        self.assertTrue(self.cli.url.endswith("watch?v=v2"))
        out = self.act("yt_play", "9")
        self.assertIn("does not exist", out)

    def test_yt_quality_increase_decrease_exact(self):
        self.cli.url = "https://www.youtube.com/watch?v=v1"
        self.cli.quality_cur = 720
        self.assertIn("1080p", self.act("yt_quality", "increase"))
        self.cli.quality_cur = 720
        self.assertIn("480p", self.act("yt_quality", "decrease"))
        self.assertIn("360p", self.act("yt_quality", "360p"))
        self.assertIn("auto", self.act("yt_quality", "auto"))

    def test_new_tab_youtube_no_duplicate(self):
        out = self.act("new_tab", "https://www.youtube.com/watch?v=old")
        self.assertIn("Reused existing tab (no duplicate)", out)
        self.assertEqual(len(self.cli.tabs), 1)

    def test_new_window_single_window_same_host_reuse(self):
        out = self.act("new_window", "https://www.youtube.com/results?search_query=lofi")
        self.assertIn("Reused existing tab (no duplicate)", out)
        self.assertEqual(len(self.cli.tabs), 1)
        tab_new = [a for a, _ in self.cli.calls
                   if a[a.index("--json") + 1:a.index("--json") + 3]
                   == ["tab", "new"]]
        self.assertEqual(tab_new, [])

    def test_focus_verify_switches_from_old_tab(self):
        self.cli.tabs = [
            {"id": "t1", "label": "example.com", "active": True,
             "url": "https://example.com/", "title": "Example"},
            {"id": "t2", "label": "youtube.com", "active": False,
             "url": "https://www.youtube.com/watch?v=old",
             "title": "Old video - YouTube"},
        ]
        self.cli.url = "https://example.com/"
        self.cli.title = "Example"
        out = self.act("yt_quality", "1080p")
        self.assertIn("1080p", out)
        self.assertTrue(self.cli.url.startswith("https://www.youtube.com/"))

    def test_duplicate_grim_tabs_closed_on_open(self):
        AB._created_tab_ids.clear(); AB.mark_created("t2")
        self.cli.tabs = [
            {"id": "t1", "label": "youtube.com", "active": True,
             "url": "https://www.youtube.com/watch?v=old",
             "title": "Old video - YouTube"},
            {"id": "t2", "label": "youtube.com", "active": False,
             "url": "https://www.youtube.com/results?search_query=x",
             "title": "Results - YouTube"},
        ]
        out = self.act("open", "https://www.youtube.com/")
        self.assertIn("Opened https://www.youtube.com/", out)
        self.assertEqual([t["id"] for t in self.cli.tabs], ["t1"])
        AB._created_tab_ids.clear()

    def test_fallback_exact_reason(self):
        with mock.patch.dict(os.environ,
                             {"GRIM_BROWSER_BACKEND": "auto"}), \
                mock.patch.object(
                    AB, "ensure_installed",
                    return_value=(None, "agent-browser binary not found "
                                        "and npm is not installed")):
            backend = asyncio.run(B._select_backend())
        self.assertEqual(backend, "patchright")
        self.assertEqual(
            B._backend_reason,
            "agent-browser binary not found and npm is not installed; "
            "using emergency Patchright fallback")


class LocalOnlyBrowserTest(unittest.TestCase):
    def test_brave_executable_and_profile_refused(self):
        with self.assertRaises(AB.AgentBrowserError):
            AB.configure("/usr/bin/brave-browser", "/tmp/grim-browser-profile")
        with self.assertRaises(AB.AgentBrowserError):
            AB.configure("/tmp/chrome", "/home/u/.local/share/grim/brave-profile")

    def test_local_config_has_no_cloud_keys(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            cfg = os.path.join(td, "agent-browser.json")
            AB.configure("/tmp/chrome-linux64/chrome",
                         "/tmp/grim-browser-profile", cfg)
            with open(cfg) as fh:
                data = json.load(fh)
        self.assertEqual(set(data), {"headed", "session", "profile",
                                     "executablePath", "args"})
        self.assertTrue(data["headed"])
        self.assertNotIn("brave", json.dumps(data).lower())
        for banned in ("provider", "cdp", "proxy", "auth", "state"):
            self.assertNotIn(banned, data)

    def test_find_local_chromium_only_agent_browser_cache(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            exe = os.path.join(
                td, ".agent-browser", "browsers", "chrome-1",
                "chrome-linux64", "chrome")
            os.makedirs(os.path.dirname(exe))
            open(exe, "w").close(); os.chmod(exe, 0o755)
            self.assertEqual(AB.find_local_chromium({}, home=td), exe)
            self.assertIsNone(AB.find_local_chromium(
                {"GRIM_CHROMIUM_BIN": "/usr/bin/brave"}, home="/nonexistent"))

    def test_duplicate_extras_only_grim_created(self):
        AB._created_tab_ids.clear(); AB.mark_created("t2")
        tabs = [
            {"id": "t1", "label": "youtube.com", "active": True,
             "url": "https://www.youtube.com/watch?v=a"},
            {"id": "t2", "label": "youtube.com", "active": False,
             "url": "https://www.youtube.com/results?search_query=x"},
            {"id": "t3", "label": "", "active": False,
             "url": "https://www.youtube.com/watch?v=b"},
        ]
        extras = AB.duplicate_extras(tabs, keep_id="t1", host="youtube.com")
        self.assertEqual([t["id"] for t in extras], ["t2"])
        AB._created_tab_ids.clear()


class PatchrightFixTest(unittest.TestCase):
    """click_ref validation + click_text exact/count on Patchright."""

    def setUp(self):
        self.clicked = []

        outer = self

        class Loc:
            def __init__(self, n):
                self.n = n

            @property
            def first(self):
                return self

            async def count(self):
                return self.n

            async def all_inner_texts(self):
                return ["Delete"] * self.n

            async def click(self, **k):
                outer.clicked.append(self.n)

        class Page:
            url = "https://example.com/"

            def is_closed(self):
                return False

            def on(self, *a):
                pass

            async def title(self):
                return "Fake"

            def get_by_text(self, target, exact=False):
                return Loc(3 if exact else 5)

            def get_by_ref(self, ref):
                return Loc(1)

        class Ctx:
            def __init__(self, pages):
                self.pages = pages

        self.page = Page()
        B._ctx, B._page, B._pw = Ctx([self.page]), self.page, object()
        B._ref_labels.clear(); B._ref_labels["e1"] = 'button "Go" [ref=e1]'
        self.addCleanup(self._reset)

    def _reset(self):
        B._ctx = B._page = B._pw = None
        B._ref_labels.clear()

    def test_click_ref_stale_and_click_text_ambiguous(self):
        out = asyncio.run(B.action("click_ref", "e42"))
        self.assertIn("unknown/stale ref", out)
        self.assertEqual(self.clicked, [])
        out = asyncio.run(B.action("click_text", "Delete"))
        self.assertIn("ambiguous: 3", out)
        self.assertEqual(self.clicked, [])


if __name__ == "__main__":
    unittest.main()
