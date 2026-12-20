"""Behavior deep-fix regressions 💀 verified close, rename, Brave
focus/not-found, island mapping, web headlines, AGENTS rules.
Run: PYTHONPATH=. python -m unittest tests.test_behavior -v"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import harness
from hands import files_hands, web_intel, x11_hands

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class FakeWM:
    """Stateful wmctrl/xdotool mock. close_mode: wmctrl|altf4|dialog|never"""

    def __init__(self, windows, close_mode="wmctrl"):
        # windows: [(id, title, wm_class)]
        self.windows = [list(w) for w in windows]
        self.close_mode = close_mode
        self.calls = []
        self.dialog_for = None
        self.active_id = windows[0][0] if windows else None

    def run(self, cmd, timeout=15):
        self.calls.append(list(cmd))
        if cmd[:2] == ["wmctrl", "-lG"]:
            return "\n".join(
                f"{w[0]}  0 0 0 800 600  pc {w[1]}" for w in self.windows)
        if cmd[:2] == ["wmctrl", "-lx"]:
            return "\n".join(
                f"{w[0]}  0 {w[2]} pc {w[1]}" for w in self.windows)
        if cmd[:3] == ["wmctrl", "-i", "-c"]:
            if self.close_mode == "wmctrl":
                self.windows = [w for w in self.windows if w[0] != cmd[3]]
            elif self.close_mode == "dialog":
                self.dialog_for = cmd[3]
            return ""
        if cmd[:3] == ["wmctrl", "-i", "-a"]:
            self.active_id = cmd[3]
            return ""
        if cmd[:2] == ["xdotool", "windowactivate"]:
            self.active_id = cmd[3]
            return ""
        if cmd == ["xdotool", "getactivewindow"]:
            return self.active_id or "ERROR: no active window"
        if cmd[:2] == ["xdotool", "getactivewindow"]:
            title = next((w[1] for w in self.windows
                          if w[0] == self.active_id), "")
            return title
        if cmd[:2] == ["xdotool", "key"] and "alt+F4" in cmd:
            if self.close_mode == "altf4" and self.windows:
                self.windows = [w for w in self.windows
                                if w[0] != self.active_id]
            elif self.close_mode == "dialog":
                self.dialog_for = self.windows[0][0] if self.windows else None
            return ""
        return ""

    def atspi_elements(self, limit=300):
        # Chief dialog scope: candidate must be an ACTIVE-app element
        # (or unique app match); a lone background button is refused.
        if not self.dialog_for:
            return []
        return [{"role": "push button", "name": "_Don't Save",
                 "bx": 200, "by": 300, "w": 80, "h": 40,
                 "x": 240, "y": 320, "node": None, "active": True,
                 "app": "Mousepad", "states": []}]

    def click_by_name(self, name, require_active=False):
        if self.dialog_for and name.replace("_", "") in \
                ("Don't Save", "Discard"):
            self.windows = [w for w in self.windows
                            if w[0] != self.dialog_for]
            self.dialog_for = None
            return f"Clicked push button: {name}"
        return f"No element matching: {name}"


def patched_wm(wm):
    return mock.patch.multiple(
        x11_hands, _run=wm.run, click_by_name=wm.click_by_name,
        _atspi_elements=wm.atspi_elements), \
        mock.patch.object(x11_hands.time, "sleep", lambda *_: None)


class CloseVerifiedTest(unittest.TestCase):
    def close(self, mode):
        wm = FakeWM([("0x01", "notes.txt - Mousepad", "mousepad")], mode)
        p1, p2 = patched_wm(wm)
        with p1, p2:
            return x11_hands.close_window("Mousepad"), wm

    def test_close_wmctrl_verified(self):
        out, wm = self.close("wmctrl")
        self.assertIn("Closed:", out)
        self.assertIn("verified", out)
        self.assertEqual(wm.windows, [])

    def test_close_retry_alt_f4(self):
        out, wm = self.close("altf4")
        self.assertIn("verified", out)
        self.assertTrue(any("alt+F4" in c for c in wm.calls))

    def test_close_save_dialog_dont_save(self):
        out, wm = self.close("dialog")
        self.assertIn("verified", out)
        self.assertIn("Don't Save", out)
        self.assertEqual(wm.windows, [])

    def test_close_never_claims_success(self):
        out, wm = self.close("never")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("still open", out)
        self.assertNotIn("Closed:", out)
        self.assertEqual(len(wm.windows), 1)

    def test_close_missing_window_exact(self):
        wm = FakeWM([("0x01", "VLC", "vlc")])
        p1, p2 = patched_wm(wm)
        with p1, p2:
            out = x11_hands.close_window("Brave")
        self.assertIn("No window matching: Brave", out)
        self.assertIn("VLC", out)

    def test_close_all_folders_only_folders_verified(self):
        wm = FakeWM([("0x01", "Home", "org.gnome.Nautilus"),
                     ("0x02", "Downloads", "org.gnome.Nautilus"),
                     ("0x03", "VLC media player", "vlc"),
                     ("0x04", "GitHub - Brave", "brave-browser")])
        p1, p2 = patched_wm(wm)
        with p1, p2:
            out = x11_hands.close_all_folders()
        self.assertIn("Closed 2 folder window(s), verified", out)
        self.assertEqual([w[1] for w in wm.windows],
                         ["VLC media player", "GitHub - Brave"])

    def test_close_all_folders_none(self):
        wm = FakeWM([("0x03", "VLC", "vlc")])
        p1, p2 = patched_wm(wm)
        with p1, p2:
            out = x11_hands.close_all_folders()
        self.assertIn("No folder windows open (verified", out)

    def test_close_all_folders_partial_is_error(self):
        wm = FakeWM([("0x01", "Home", "org.gnome.Nautilus")], "never")
        p1, p2 = patched_wm(wm)
        with p1, p2:
            out = x11_hands.close_all_folders()
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("Still open", out)


class RenameTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"HOME": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        os.makedirs(os.path.join(self.tmp.name, "Desktop"))
        os.makedirs(os.path.join(self.tmp.name, "Documents"))

    def _write(self, rel, text="x"):
        path = os.path.join(self.tmp.name, rel)
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_rename_beside_source_keeps_extension(self):
        self._write("Desktop/old.txt")
        out = files_hands.action("rename", "Desktop/old.txt", "new")
        self.assertIn("Renamed", out)
        self.assertIn("verified", out)
        self.assertTrue(os.path.isfile(
            os.path.join(self.tmp.name, "Desktop", "new.txt")))
        self.assertFalse(os.path.exists(
            os.path.join(self.tmp.name, "Desktop", "old.txt")))
        self.assertFalse(os.path.exists(
            os.path.join(self.tmp.name, "new.txt")))  # not home root

    def test_rename_bare_name_found_by_search(self):
        self._write("Documents/note.md")
        out = files_hands.rename("note.md", "renamed.md")
        self.assertIn("Renamed", out)
        self.assertTrue(os.path.isfile(
            os.path.join(self.tmp.name, "Documents", "renamed.md")))

    def test_rename_missing_exact_error_never_cant(self):
        out = files_hands.rename("Desktop/ghost.txt", "new.txt")
        self.assertTrue(out.startswith("ERROR: not found"), out)
        self.assertNotIn("can't", out.lower())

    def test_rename_collision_exact_error(self):
        self._write("Desktop/a.txt")
        self._write("Desktop/b.txt")
        out = files_hands.rename("Desktop/a.txt", "b.txt")
        self.assertIn("destination already exists", out)




class GrimBrowserLaunchTest(unittest.TestCase):
    def test_brave_name_redirects_to_grim_browser(self):
        with mock.patch.object(x11_hands, "_grim_browser_launcher",
                               return_value="/tmp/grim-browser"), \
                mock.patch.object(x11_hands, "_spawn",
                                  return_value="Launched: Grim Browser") as spawn:
            out = x11_hands.launch_app("brave")
        self.assertIn("Grim Browser", out)
        self.assertIn("Brave not used", out)
        spawn.assert_called_once_with(["/tmp/grim-browser"], "Grim Browser")

    def test_grim_browser_launcher_missing_exact_fix(self):
        with mock.patch.object(x11_hands, "_grim_browser_launcher",
                               return_value=None):
            out = x11_hands.launch_app("brave")
        self.assertIn("./scripts/install-browser.sh", out)


class IslandMappingTest(unittest.TestCase):
    def test_categories_per_tool(self):
        cases = [
            ("web_research", {"query": "linux news"}, "web"),
            ("web_read", {"url": "https://debian.org"}, "web"),
            ("browser_action", {"action": "yt_play", "target": "1"}, "web"),
            ("file_action", {"action": "rename", "target": "Desktop/a.txt",
                             "dest": "b.txt"}, "file"),
            ("write_file", {"path": "~/Desktop/n.txt", "content": "secret"},
             "file"),
            ("desktop_action", {"action": "launch", "target": "brave"}, "app"),
            ("desktop_action", {"action": "close_all_folders"}, "app"),
            ("system_action", {"action": "brightness", "target": "70"},
             "system"),
            ("convert_file", {"path": "a.png", "target_format": "webp"},
             "convert"),
            ("vault_action", {"action": "put_text", "name": "k",
                              "password": "hunter2", "text": "hunter2"},
             "vault"),
            ("reminder", {"text": "chai", "when": "5 minutes"}, "reminder"),
            ("permission_status", {}, "permission"),
            ("shell_task", {"task": "install htop"}, "system"),
        ]
        for tool, args, category in cases:
            with self.subTest(tool=tool, args=args):
                info = harness.island_for_tool(tool, args)
                self.assertEqual(info["category"], category)
                self.assertTrue(info["title"])
                self.assertNotIn("hunter2", str(info))
                self.assertNotIn("secret", info["detail"])

    def test_island_event_shape_and_permission_error(self):
        events = []
        bus = harness.EventBus()
        bus.subscribe(events.append)
        bus.emit_island("web", "Searching the web", "linux",
                        state="working", progress=50, done=2, total=4,
                        call_id="c1")
        bus.emit_island("permission", "Permission needed", "Close window",
                        state="waiting")
        bus.emit_island("error", "Renaming file failed", "a.txt",
                        state="error")
        self.assertEqual(events[0]["type"], "island")
        for key in ("category", "title", "detail", "state", "progress",
                    "done", "total", "value", "call_id"):
            self.assertIn(key, events[0])
        self.assertEqual((events[0]["done"], events[0]["total"]), (2, 4))
        self.assertEqual(events[1]["category"], "permission")
        self.assertEqual(events[2]["category"], "error")

    def test_agent_emits_island_and_keeps_legacy(self):
        src = open(os.path.join(HERE, "agent.py"), encoding="utf-8").read()
        for phrase in ('_emit_event("tool"', '_emit_event("research"',
                       "harness.bus.emit_island", "island_for_tool",
                       '"permission", "Permission needed"',
                       "close_all_folders", "harness.run_shell_task",
                       "news_seed_urls", "NEVER ARGUE"):
            self.assertIn(phrase, src)
        self.assertNotIn("goose", src.lower())


HN_HTML = """<html><head><title>Hacker News</title></head><body>
<nav><a href="/login">Login to your account right now please</a></nav>
<table>
<tr><td class="title"><span class="titleline">
<a href="https://example.com/rust">Rust 2.0 released with faster compiler builds</a></span></td></tr>
<tr><td class="title"><span class="titleline">
<a href="https://example.com/ai">Open model beats benchmarks on coding tasks</a></span></td></tr>
<tr><td class="title"><span class="titleline">
<a href="https://example.com/linux">Linux kernel 7.1 brings new scheduler work</a></span></td></tr>
</table>
<footer><a href="/privacy">Privacy policy and terms of service page</a></footer>
</body></html>"""

BBC_HTML = """<html><head><title>BBC News</title></head><body><main>
<article><h2><a href="/news/articles/1">Storm hits coast as warnings issued for region</a></h2></article>
<article><h2><a href="/news/articles/2">Markets rise after central bank holds rates steady</a></h2></article>
</main></body></html>"""


import importlib.util as _ilu
_BS4 = unittest.skipUnless(_ilu.find_spec("bs4"),
                           "beautifulsoup4 absent (env)")
class WebHeadlinesTest(unittest.TestCase):
    @_BS4
    def test_headline_extraction_hn_and_bbc(self):
        hn = web_intel.clean_html(HN_HTML, "https://news.ycombinator.com/")
        texts = [h["text"] for h in hn["headlines"]]
        self.assertIn("Rust 2.0 released with faster compiler builds", texts)
        self.assertIn("Linux kernel 7.1 brings new scheduler work", texts)
        self.assertFalse(any("Privacy" in t or "Login" in t for t in texts))
        bbc = web_intel.clean_html(BBC_HTML, "https://www.bbc.com/news")
        self.assertTrue(any("Storm hits coast" in h["text"]
                            for h in bbc["headlines"]))

    @_BS4
    def test_news_summary_has_real_headlines_and_sources(self):
        data = {"query": "top sites like hacker news latest news",
                "results": [
                    dict(web_intel.clean_html(
                        HN_HTML, "https://news.ycombinator.com/"),
                        url="https://news.ycombinator.com/", status="ok"),
                    dict(web_intel.clean_html(
                        BBC_HTML, "https://www.bbc.com/news"),
                        url="https://www.bbc.com/news", status="ok")],
                "errors": []}
        out = web_intel.summarize_for_voice(data)
        self.assertIn("Latest headlines", out)
        self.assertIn("Hacker News", out)
        self.assertIn("Rust 2.0 released", out)
        self.assertIn("BBC News", out)
        self.assertIn("Storm hits coast", out)
        self.assertIn("https://news.ycombinator.com/", out)

    def test_news_detection_and_seeds(self):
        self.assertTrue(web_intel.is_news_query(
            "top sites like hacker news and latest news"))
        self.assertFalse(web_intel.is_news_query("best debian distro"))
        seeds = web_intel.news_seed_urls("hacker news latest")
        self.assertIn("https://news.ycombinator.com/", seeds)


class RulesPresentTest(unittest.TestCase):
    def test_agents_and_soul_never_argue(self):
        agents = open(os.path.join(HERE, "personality", "AGENTS.md"),
                      encoding="utf-8").read()
        soul = open(os.path.join(HERE, "personality", "SOUL.md"),
                    encoding="utf-8").read()
        for phrase in ("NEVER argue", "trust him, verify",
                       "Phrase → tool map", "close_all_folders",
                       "never say can't rename", "core/harness.py",
                       "No excuses, no blaming the shell"):
            self.assertIn(phrase, agents)
        self.assertIn("NEVER argue with Mirza", soul)
        self.assertNotIn("goose", (agents + soul).lower())


class X11ClickTest(unittest.TestCase):
    def test_scale_and_offset_math(self):
        # Identity by default: AT-SPI == xdotool X11 root coords.
        self.assertEqual(x11_hands.to_x11_coords(100, 50, scale=1.0),
                         (100, 50))
        self.assertEqual(x11_hands.to_x11_coords(100, 50, scale=1.25),
                         (125, 62))
        self.assertEqual(
            x11_hands.to_x11_coords(100, 50, scale=2.0, offset=(1920, 0)),
            (2120, 100))
        with mock.patch.dict(os.environ, {"GDK_SCALE": "2"}):
            self.assertEqual(x11_hands.coord_scale(), 1.0)  # no double-scale

    def test_parse_xrandr_multimonitor_and_point(self):
        text = ("HDMI-1 connected primary 1920x1080+0+0 527mm x 296mm\n"
                "DP-1 connected 1920x1080+1920+0 527mm x 296mm\n"
                "VGA-1 disconnected\n")
        mons = x11_hands.parse_xrandr(text)
        self.assertEqual(len(mons), 2)
        self.assertEqual(mons[1]["x"], 1920)
        self.assertTrue(x11_hands.point_on_screen(2500, 500, mons))
        self.assertFalse(x11_hands.point_on_screen(5000, 500, mons))
        self.assertFalse(x11_hands.point_on_screen(-10, 500, mons))

    def test_element_center_from_bounds(self):
        e = {"bx": 100, "by": 200, "w": 80, "h": 40, "x": 1, "y": 1}
        self.assertEqual(x11_hands.element_center(e), (140, 220))

    def test_screen_summary_bounds_and_centers(self):
        out = x11_hands.screen_summary(
            windows=[{"title": "Files", "w": 900, "h": 600, "x": 10, "y": 20}],
            elements=[{"role": "push button", "name": "Save", "bx": 100,
                       "by": 200, "w": 80, "h": 40, "x": 140, "y": 220}],
            active="0x01 Files")
        self.assertIn("ACTIVE: 0x01 Files", out)
        self.assertIn('@w1 window "Files" 900x600 at 10,20', out)
        self.assertIn('bounds 100,200 80x40 center 140,220', out)

    def test_snapshot_empty_atspi_exact_cause(self):
        health = {"cause": "toolkit-accessibility is OFF",
                  "fix": "gsettings set ... true, then restart the app"}
        with mock.patch.object(x11_hands, "atspi_health",
                               return_value=health):
            out = x11_hands.screen_summary(windows=[], elements=[],
                                           active="none")
        self.assertIn("cause: toolkit-accessibility is OFF", out)
        self.assertIn("Fix:", out)

    def test_atspi_health_auto_enable(self):
        x11_hands._health_cache.update(at=0.0, value=None)
        calls = []
        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            if cmd[:2] == ["gsettings", "get"]:
                return "false"
            return ""
        with mock.patch.object(x11_hands, "_run", fake_run), \
                mock.patch.object(x11_hands.subprocess, "run",
                                  return_value=mock.Mock(returncode=0)), \
                mock.patch.dict(os.environ, {"AT_SPI_BUS": "unix:path=/x"}):
            health = x11_hands.atspi_health()
        self.assertTrue(health["auto_enabled"])
        self.assertIn(["gsettings", "set", "org.gnome.desktop.interface",
                       "toolkit-accessibility", "true"], calls)
        self.assertIn("restart the target app", health["fix"])
        x11_hands._health_cache.update(at=0.0, value=None)

    def test_click_by_name_center_verified_and_missing_lists(self):
        els = [{"role": "push button", "name": "Save", "bx": 100,
                "by": 200, "w": 80, "h": 40, "x": 140, "y": 220,
                "node": None},
               {"role": "push button", "name": "Cancel", "bx": 200,
                "by": 200, "w": 80, "h": 40, "x": 240, "y": 220,
                "node": None}]
        calls = []
        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            if "getmouselocation" in cmd:
                return "X=140\nY=220\n"
            if "getactivewindow" in cmd:
                return "0x01 Editor"
            return ""
        seq = [els, [els[1]], els]  # Save gone after click = post-change
        with mock.patch.object(x11_hands, "_atspi_elements",
                               side_effect=lambda limit=120: seq.pop(0)
                               if seq else [els[1]]), \
                mock.patch.object(x11_hands, "_run", fake_run), \
                mock.patch.object(x11_hands, "list_monitors",
                                  return_value=[]), \
                mock.patch.object(x11_hands.time, "sleep", lambda *_: None):
            out = x11_hands.click_by_name("Save")
            missing = x11_hands.click_by_name("Publish")
        self.assertIn("Clicked push button: Save via element center 140,220",
                      out)
        self.assertIn("post-click check", out)
        self.assertIn(["xdotool", "mousemove", "--sync", "--", "140", "220"],
                      calls)
        self.assertIn("No element matching: Publish", missing)
        self.assertIn("Visible buttons: Save, Cancel", missing)

    def test_click_mouse_miss_never_clicks(self):
        calls = []
        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            if "getmouselocation" in cmd:
                return "X=10\nY=10\n"
            return ""
        with mock.patch.object(x11_hands, "_run", fake_run), \
                mock.patch.object(x11_hands.time, "sleep", lambda *_: None):
            out = x11_hands.click(500, 300, source="snapshot @e1")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("click NOT sent", out)
        self.assertFalse(any(c[:2] == ["xdotool", "click"] for c in calls))

    def test_focus_verify_before_type(self):
        wm = FakeWM([("0x01", "notes.txt - Mousepad", "mousepad")])
        def fake_run(cmd, timeout=15):
            if "getactivewindow" in cmd:
                return "0x02 VLC"  # focus never lands
            return wm.run(cmd, timeout)
        with mock.patch.object(x11_hands, "_run", fake_run), \
                mock.patch.object(x11_hands.time, "sleep", lambda *_: None):
            out = x11_hands.type_text("hello", window="Mousepad")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("typing NOT sent", out)
        self.assertFalse(any(c[:2] == ["xdotool", "type"]
                             for c in wm.calls))

    def test_key_syntax_validation(self):
        self.assertIn("bad key modifier",
                      x11_hands.press_key("banana+c"))
        # Chief focus contract: getactivewindow must return an id.
        fake = lambda cmd, timeout=15: \
            "0x01" if cmd == ["xdotool", "getactivewindow"] else ""
        with mock.patch.object(x11_hands, "_run", fake), \
                mock.patch.object(x11_hands.time, "sleep", lambda *_: None):
            self.assertIn("Pressed ctrl+c", x11_hands.press_key("ctrl+c"))
            self.assertIn("Pressed alt+F4", x11_hands.press_key("alt+F4"))


class RoundBX11Test(unittest.TestCase):
    def test_click_int_coerce_reject_sentinel_and_offscreen(self):
        with mock.patch.object(x11_hands, "_run", return_value=""), \
                mock.patch.object(x11_hands, "list_monitors",
                                  return_value=[{"name": "eDP", "w": 1920,
                                                 "h": 1080, "x": 0, "y": 0,
                                                 "primary": True}]):
            self.assertIn("Clicked at 500,300", x11_hands.click(
                "500", 300.0, source="snapshot @e1"))
            self.assertIn("-1,-1", x11_hands.click(-1, -1, source="s"))
            self.assertIn("outside every monitor",
                          x11_hands.click(5000, 300, source="s"))
            self.assertIn("bad coordinates",
                          x11_hands.click("x", 300, source="s"))
            self.assertIn("bad coordinates",
                          x11_hands.click(True, 300, source="s"))

    def test_element_center_zero_negative_bounds_rejected(self):
        # Zero/negative SIZE is invalid; negative ORIGIN is a real
        # left/top monitor and its centre is legitimate (chief).
        for e in ({"bx": 10, "by": 10, "w": 0, "h": 20, "x": 50, "y": 50},
                  {"bx": 10, "by": 10, "w": 20, "h": -1, "x": 50, "y": 50}):
            self.assertIsNone(x11_hands.element_center(e), e)
        self.assertEqual(x11_hands.element_center(
            {"bx": -5, "by": 10, "w": 20, "h": 20, "x": 50, "y": 50}),
            (5, 20))
        self.assertEqual(x11_hands.element_center(
            {"bx": 10, "by": -5, "w": 20, "h": 20, "x": 50, "y": 50}),
            (20, 5))

    def test_list_windows_error_distinct_from_empty(self):
        with mock.patch.object(x11_hands, "_run",
                               return_value="ERROR: wmctrl exited 1: boom"):
            wins, err = x11_hands.windows_result()
            self.assertEqual(wins, [])
            self.assertIn("wmctrl", err)
            self.assertEqual(x11_hands.list_windows_error(), err)
            out = x11_hands.close_window("VLC")
            self.assertIn("cannot list windows", out)
            self.assertNotIn("No window matching", out)
        with mock.patch.object(x11_hands, "_run", return_value=""):
            wins, err = x11_hands.windows_result()
            self.assertEqual((wins, err), ([], ""))

    def test_close_altf4_skipped_when_focus_unverified(self):
        wm = FakeWM([("0x01", "notes - Mousepad", "mousepad"),
                     ("0x02", "VLC", "vlc")], "altf4")
        orig_run = wm.run
        def run(cmd, timeout=15):
            if cmd[:3] in (["wmctrl", "-i", "-a"],
                           ["xdotool", "windowactivate", "--sync"]):
                wm.calls.append(list(cmd))
                return ""  # focus never lands; active stays 0x01... set VLC
            return orig_run(cmd, timeout)
        wm.active_id = "0x02"
        with mock.patch.multiple(x11_hands, _run=run,
                                 click_by_name=wm.click_by_name), \
                mock.patch.object(x11_hands.time, "sleep", lambda *_: None):
            out = x11_hands.close_window("Mousepad")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("Alt+F4 skipped (focus not verified)", out)
        self.assertFalse(any("alt+F4" in c for c in wm.calls))
        self.assertEqual(len(wm.windows), 2)  # VLC not closed by mistake

    def test_focus_exact_id_verify_for_type(self):
        wm = FakeWM([("0x01", "notes - Mousepad", "mousepad"),
                     ("0x02", "Mousepad lookalike", "vlc")])
        wm.active_id = "0x02"
        # Title substring would match active lookalike; exact id must win.
        with mock.patch.object(x11_hands, "_run", wm.run), \
                mock.patch.object(x11_hands.time, "sleep", lambda *_: None):
            out = x11_hands.type_text("hello", window="notes - Mousepad")
        self.assertIn("Typed 5 chars", out)
        self.assertEqual(wm.active_id, "0x01")

    def test_key_validation_stricter(self):
        for bad in ("banana", "ctrl+banana", "ctrl+ctrl+c", "ctrl++c",
                    "shift+shift+a", "ctrl+alt+super+shift+x"):
            self.assertTrue(x11_hands.press_key(bad).startswith("ERROR"), bad)
        fake = lambda cmd, timeout=15: \
            "0x01" if cmd == ["xdotool", "getactivewindow"] else ""
        with mock.patch.object(x11_hands, "_run", fake), \
                mock.patch.object(x11_hands.time, "sleep", lambda *_: None):
            self.assertIn("Pressed ctrl-c", x11_hands.press_key("ctrl-c"))
            self.assertIn("Pressed super", x11_hands.press_key("super"))
            self.assertIn("Pressed F5", x11_hands.press_key("F5"))

    def test_atspi_health_error_unknown_and_short_cache(self):
        x11_hands._health_cache.update(at=0.0, value=None)
        self.assertLessEqual(x11_hands._HEALTH_CACHE_TTL, 10)
        with mock.patch.object(
                x11_hands, "_run",
                return_value="ERROR: gsettings exited 1: no schema"), \
                mock.patch.object(x11_hands.subprocess, "run",
                                  return_value=mock.Mock(returncode=0)):
            health = x11_hands.atspi_health()
        self.assertIsNone(health["accessibility"])
        self.assertTrue(health["error"].startswith("unknown"), health)
        self.assertIn("unknown", health["cause"])
        x11_hands._health_cache.update(at=0.0, value=None)

    def test_launch_alias_args_stripped(self):
        for query, argv in (("text editor", ["mousepad"]),
                            ("file manager", ["nautilus"]),
                            ("text editor notes.txt",
                             ["mousepad", "notes.txt"])):
            with mock.patch.object(x11_hands.subprocess, "Popen") as popen, \
                    mock.patch.object(x11_hands.shutil, "which",
                                      return_value="/usr/bin/x"):
                out = x11_hands.launch_app(query)
            self.assertIn("Launched:", out, query)
            self.assertEqual(popen.call_args[0][0], argv, query)

    def test_click_by_name_no_post_change_is_error(self):
        els = [{"role": "push button", "name": "Save", "bx": 100,
                "by": 200, "w": 80, "h": 40, "x": 140, "y": 220,
                "node": None, "active": True, "app": "Editor"}]
        def fake_run(cmd, timeout=15):
            if "getmouselocation" in cmd:
                return "X=140\nY=220\n"
            if "getactivewindow" in cmd:
                return "0x01 Editor"
            return ""
        with mock.patch.object(x11_hands, "_atspi_elements",
                               return_value=els), \
                mock.patch.object(x11_hands, "_run", fake_run), \
                mock.patch.object(x11_hands, "list_monitors",
                                  return_value=[]), \
                mock.patch.object(x11_hands.time, "sleep", lambda *_: None):
            out = x11_hands.click_by_name("Save")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("NO post-click change", out)

    def test_click_by_name_background_app_scoped_out(self):
        els = [{"role": "push button", "name": "Save", "bx": 100,
                "by": 200, "w": 80, "h": 40, "x": 140, "y": 220,
                "node": None, "active": False, "app": "Other"},
               {"role": "push button", "name": "Cancel", "bx": 200,
                "by": 200, "w": 80, "h": 40, "x": 240, "y": 220,
                "node": None, "active": True, "app": "Editor"}]
        with mock.patch.object(x11_hands, "_atspi_elements",
                               return_value=els):
            out = x11_hands.click_by_name("Save")
        self.assertIn("background app", out)
        self.assertIn("Visible buttons: Cancel", out)


if __name__ == "__main__":
    unittest.main()
