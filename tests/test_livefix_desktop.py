"""Live-fix tests: desktop discovery, Brave, volume, click guard, rules.
Run: python3 -m pytest test_livefix_desktop.py -q  (or unittest)."""
import ast
import os
import py_compile
import tempfile
import unittest
from unittest import mock
import sys as _sys, os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

from hands import browser_hands
from hands import rust_hands
from hands import x11_hands
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # project root

DESKTOP_FILES = {
    "org.gnome.Calculator.desktop":
        "[Desktop Entry]\nType=Application\nName=Calculator\n"
        "Exec=gnome-calculator %U\nIcon=org.gnome.Calculator\n",
    "freebuff.desktop":
        "[Desktop Entry]\nType=Application\nName=Freebuff\n"
        "Exec=/opt/freebuff/freebuff %f\n",
    "org.xfce.mousepad.desktop":
        "[Desktop Entry]\nType=Application\nName=Mousepad\nExec=mousepad %F\n",
    "vlc.desktop":
        "[Desktop Entry]\nType=Application\nName=VLC media player\n"
        "Exec=/usr/bin/vlc --started-from-file %U\n",
    "brave-browser.desktop":
        "[Desktop Entry]\nType=Application\nName=Brave Web Browser\n"
        "Exec=/usr/bin/brave-browser-stable %U\n",
    "evil.desktop":
        "[Desktop Entry]\nType=Application\nName=Evil Tool\n"
        "Exec=sudo rm -rf / %U\n",
    "hidden.desktop":
        "[Desktop Entry]\nType=Application\nName=Hidden App\n"
        "Exec=hidden-app\nNoDisplay=true\n",
}


class DesktopDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        for fn, text in DESKTOP_FILES.items():
            with open(os.path.join(self.tmp.name, fn), "w") as f:
                f.write(text)
        env = mock.patch.dict(os.environ, {"GRIM_DESKTOP_DIRS": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_parse_strips_field_codes(self):
        app = x11_hands.parse_desktop_file(
            os.path.join(self.tmp.name, "org.gnome.Calculator.desktop"))
        self.assertEqual(app["name"], "Calculator")
        self.assertEqual(x11_hands.parse_exec(app["exec"]), ["gnome-calculator"])

    def test_hidden_skipped(self):
        ids = [a["id"] for a in x11_hands.discover_apps()]
        self.assertNotIn("hidden", ids)
        self.assertIn("freebuff", ids)

    def test_fuzzy_match(self):
        cases = {"calculator": "Calculator", "freebuff": "Freebuff",
                 "mousepad": "Mousepad", "vlc": "VLC media player",
                 "brave": "Brave Web Browser", "open calculator": "Calculator"}
        for query, name in cases.items():
            with self.subTest(query=query):
                app = x11_hands.find_app(query)
                self.assertIsNotNone(app, query)
                self.assertEqual(app["name"], name)

    def test_no_match(self):
        self.assertIsNone(x11_hands.find_app("zzz-no-such-app-qqq"))

    def test_launch_via_desktop(self):
        with mock.patch.object(x11_hands.subprocess, "Popen") as popen, \
                mock.patch.object(x11_hands.shutil, "which",
                                  return_value="/usr/bin/gnome-calculator"):
            result = x11_hands.launch_app("calculator")
        # alias fast path (gnome-calculator on PATH) or desktop name
        self.assertIn(result, ("Launched: Calculator",
                               "Launched: gnome-calculator"))
        self.assertEqual(popen.call_args[0][0], ["gnome-calculator"])

    def test_launch_dangerous_desktop_blocked(self):
        with mock.patch.object(x11_hands.subprocess, "Popen") as popen:
            result = x11_hands.launch_app("evil tool")
        self.assertIn("blocked", result)
        popen.assert_not_called()

    def test_launch_missing_exact_error(self):
        result = x11_hands.launch_app("zzz-no-such-app-qqq")
        self.assertIn("no installed app matches", result)
        self.assertIn("Fix:", result)


class DangerousExecTest(unittest.TestCase):
    def test_blocked(self):
        for exe in ("sudo gedit", "rm -rf /", "app; rm x", "app | tee x",
                    "app && evil", "app `evil`", "app $(evil)", "bash -c evil",
                    "sh -c evil", "pkexec app", "python3 -c 'evil'",
                    "flatpak run com.x; evil", "app > /tmp/x"):
            with self.subTest(exe=exe):
                self.assertIsNone(x11_hands.parse_exec(exe))

    def test_allowed(self):
        self.assertEqual(x11_hands.parse_exec("mousepad %F"), ["mousepad"])
        self.assertEqual(x11_hands.parse_exec("/usr/bin/vlc --started-from-file %U"),
                         ["/usr/bin/vlc", "--started-from-file"])
        self.assertEqual(
            x11_hands.parse_exec("flatpak run com.brave.Browser %U"),
            ["flatpak", "run", "com.brave.Browser"])
        self.assertEqual(x11_hands.parse_exec("env FOO=1 myapp %u"), ["myapp"])


class VolumeTest(unittest.TestCase):
    def test_parse_relative_absolute(self):
        cases = {"+5%": "+5%", "-5%": "-5%", "+5": "+5%", "-5": "-5%",
                 "50": "50%", "50%": "50%", "0": "0%", "100": "100%",
                 "150": "100%", "up": "+5%", "down": "-5%",
                 "volume +10%": "+10%", "up 10": "+10%", "down by 3": "-3%"}
        for action, expected in cases.items():
            with self.subTest(action=action):
                self.assertEqual(x11_hands.parse_volume(action), expected)
        self.assertIsNone(x11_hands.parse_volume("banana"))

    def test_volume_calls_pactl_relative(self):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            return "Volume: front-left: 32768 / 50% / -18.06 dB" \
                if "get-sink-volume" in cmd else ""

        with mock.patch.object(x11_hands, "_run", fake_run):
            result = x11_hands.volume("+5%")
            result2 = x11_hands.volume("42")
        self.assertIn(["pactl", "set-sink-volume", "@DEFAULT_SINK@", "+5%"], calls)
        self.assertIn(["pactl", "set-sink-volume", "@DEFAULT_SINK@", "42%"], calls)
        self.assertIn("Now 50%", result)
        self.assertIn("Volume 42%", result2)




class ClickGuardTest(unittest.TestCase):
    def test_click_xy_without_source_refused(self):
        self.assertIn("Never guess", x11_hands.click(500, 300))
        self.assertIn("Never guess", x11_hands.double_click(500, 300))

    def test_click_xy_with_source_ok(self):
        with mock.patch.object(x11_hands, "_run", return_value=""):
            self.assertTrue(x11_hands.click(
                500, 300, source="snapshot @e3").startswith("Clicked"))


class AgentAndRulesTest(unittest.TestCase):
    def test_agent_compiles_and_tools_registered(self):
        path = os.path.join(HERE, "agent.py")
        py_compile.compile(path, doraise=True)
        tree = ast.parse(open(path, encoding="utf-8").read())
        tools = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef):
                decos = [getattr(d, "id", getattr(d, "attr", ""))
                         for d in node.decorator_list]
                if "function_tool" in decos:
                    tools.add(node.name)
        for expected in ("write_file", "copy_many", "copy_all_images",
                         "browser_action", "desktop_action", "file_action"):
            self.assertIn(expected, tools)

    def test_agent_routing_rules_in_source(self):
        src = open(os.path.join(HERE, "agent.py"), encoding="utf-8").read()
        for phrase in ("Grim browser is local agent-browser + own Chromium",
                       "never used for browsing",
                       "URL typing/open/search via ",
                       "Never guess", "Don't Save",
                       "ONLY if Mirza explicitly asks for editor/Mousepad",
                       "files_hands.write_file", "launch_app", "x11_hands.volume"):
            self.assertIn(phrase, src)

    def test_agents_md_rules(self):
        text = open(os.path.join(HERE, "personality", "AGENTS.md"), encoding="utf-8").read()
        for phrase in ("Verify before claiming success",
                       "exact missing thing",
                       'Never vague "shell not working"',
                       "Retry one alternative route once",
                       "Direct tools before the harness",
                       "NEVER argue", "Phrase → tool map",
                       "close_all_folders", "never say can't rename",
                       "browser_action open/search — local Chromium",
                       "never Brave, never refuse",
                       "Never refuse URL/search",
                       "elevation by voice, island or settings",
                       "only shutdown/restart/pay always confirm",
                       "write_file directly",
                       "Don't Save",
                       "Never guess click_xy",
                       "system_action settings <panel>"):
            self.assertIn(phrase, text)



class RustHandsGuardRoutingTest(unittest.TestCase):
    """click/type/launch/volume/focus/key never bypass Python guards
    via the Rust binary; -/_ normalized; fallback passes source/window."""

    def test_guarded_actions_never_call_rust(self):
        with mock.patch.object(rust_hands, "available", return_value=True), \
                mock.patch.object(rust_hands, "_rust") as rust, \
                mock.patch.object(x11_hands, "click",
                                  return_value="Clicked") as click, \
                mock.patch.object(x11_hands, "type_text",
                                  return_value="Typed") as typ, \
                mock.patch.object(x11_hands, "press_key",
                                  return_value="Pressed") as key, \
                mock.patch.object(x11_hands, "launch_app",
                                  return_value="Launched") as launch, \
                mock.patch.object(x11_hands, "volume",
                                  return_value="Volume") as vol, \
                mock.patch.object(x11_hands, "focus_window",
                                  return_value="Focused") as focus:
            self.assertEqual(rust_hands.action(
                "click-xy", "snapshot @e1", "", 500, 300), "Clicked")
            click.assert_called_once_with(500, 300, source="snapshot @e1")
            rust_hands.action("type", "Mousepad", "hello")
            typ.assert_called_once_with("hello", window="Mousepad")
            rust_hands.action("key", "ctrl+c", "Mousepad")
            key.assert_called_once_with("ctrl+c", window="Mousepad")
            rust_hands.action("launch", "text editor")
            launch.assert_called_once_with("text editor")
            rust_hands.action("volume", "+5%")
            vol.assert_called_once_with("+5%")
            rust_hands.action("focus", "VLC")
            focus.assert_called_once_with("VLC")
            rust.assert_not_called()

    def test_normalize_dash_underscore_and_explicit_source_window(self):
        self.assertEqual(rust_hands._normalize_action("Click-XY"), "click_xy")
        self.assertEqual(rust_hands._normalize_action("close all-folders"),
                         "close_all_folders")
        with mock.patch.object(x11_hands, "click",
                               return_value="Clicked") as click:
            rust_hands.action("double-click", "", "", 10, 20,
                              source="Mirza said 10,20")
            # double_click routes to x11 double_click, not click
            click.assert_not_called()
        with mock.patch.object(x11_hands, "double_click",
                               return_value="Double") as dbl:
            rust_hands.action("double_click", "", "", 10, 20,
                              source="Mirza said 10,20")
            dbl.assert_called_once_with(10, 20, source="Mirza said 10,20")

    def test_rust_fallback_passes_source_window(self):
        with mock.patch.object(rust_hands, "available", return_value=True), \
                mock.patch.object(rust_hands, "_rust",
                                  return_value="ERROR: rust hands failed: x"), \
                mock.patch.object(x11_hands, "media",
                                  return_value="Media") as media:
            out = rust_hands.action("media", "play_pause",
                                    source="s", window="VLC")
        self.assertEqual(out, "Media")
        media.assert_called_once_with("play-pause")
        # action_python (fallback entry) passes source/window too
        with mock.patch.object(x11_hands, "type_text",
                               return_value="Typed") as typ:
            rust_hands.action_python("type", "", "hi", window="Editor")
            typ.assert_called_once_with("hi", window="Editor")


class _FakeState:
    def __init__(self, consts):
        self.consts = set(consts)
    def contains(self, const):
        return const in self.consts


class _FakeNode:
    def __init__(self, name, role="push button", children=(), states=(1, 2),
                 ext=(100, 100, 80, 40)):
        self.name = name
        self._role = role
        self._children = list(children)
        self._states = states
        self._ext = ext
    @property
    def childCount(self):
        return len(self._children)
    def getChildAtIndex(self, i):
        return self._children[i]
    def getRoleName(self):
        return self._role
    def getState(self):
        return _FakeState(self._states)
    def queryComponent(self):
        ext = self._ext
        class _C:
            def getExtents(self, _coords):
                class _E:
                    x, y, width, height = ext
                return _E()
        return _C()


class AtspiScopeTest(unittest.TestCase):
    def test_bridge_role_parity_and_state_filter(self):
        for role in ("page tab", "menu", "slider", "spin button",
                     "tree item"):
            self.assertIn(role, x11_hands._ATSPI_ROLES)
            self.assertIn(role, x11_hands._ATSPI_BRIDGE)
        self.assertIn("STATE_SHOWING", x11_hands._ATSPI_BRIDGE)
        self.assertIn("STATE_VISIBLE", x11_hands._ATSPI_BRIDGE)

    def test_active_app_first_cap_and_showing_visible(self):
        import types
        fake = types.SimpleNamespace(
            STATE_SHOWING=1, STATE_VISIBLE=2, STATE_FOCUSED=3,
            STATE_CHECKED=4, STATE_SELECTED=5, STATE_EXPANDED=6,
            STATE_PRESSED=7, STATE_ACTIVE=8, DESKTOP_COORDS=0)
        background = _FakeNode("Other", "application", children=[
            _FakeNode(f"Bg{i}") for i in range(5)])
        editor = _FakeNode("Editor", "application", children=[
            _FakeNode("Save"), _FakeNode("HiddenBtn", states=(1,)),
            _FakeNode("Tab1", role="page tab")])
        desktop = _FakeNode("desktop", "desktop",
                            children=[background, editor])
        fake.Registry = types.SimpleNamespace(
            getDesktop=lambda _i: desktop)
        with mock.patch.dict("sys.modules", {"pyatspi": fake}), \
                mock.patch.object(x11_hands, "active_window",
                                  return_value="0x01 Editor - notes"):
            els = x11_hands._atspi_elements(limit=2)
        # Cap spent on active app first; hidden (not VISIBLE) excluded.
        self.assertEqual([e["name"] for e in els], ["Save", "Tab1"])
        self.assertTrue(all(e["active"] for e in els))

    def test_doaction_name_and_bounds_checked(self):
        class _Action:
            nActions = 1
            def doAction(self, _i):
                raise AssertionError("doAction must not fire")
        node = _FakeNode("Renamed")
        node.queryAction = lambda: _Action()
        els = [{"role": "push button", "name": "Save", "bx": 100,
                "by": 100, "w": 80, "h": 40, "x": 140, "y": 120,
                "node": node, "active": True, "app": "Editor"}]
        with mock.patch.object(x11_hands, "_atspi_elements",
                               return_value=els):
            out = x11_hands.click_by_name("Save")
        self.assertIn("stale AT-SPI node", out)
        # Zero bounds: doAction refused even with matching name.
        node2 = _FakeNode("Save")
        node2.queryAction = lambda: _Action()
        els[0].update(node=node2, bx=-1, by=-1, w=0, h=0, x=-1, y=-1)
        with mock.patch.object(x11_hands, "_atspi_elements",
                               return_value=els):
            out = x11_hands.click_by_name("Save")
        self.assertIn("doAction refused", out)



class GrimBrowserDiscoveryTest(unittest.TestCase):
    def test_no_brave_discovery(self):
        self.assertFalse(hasattr(x11_hands, "brave_candidates"))
        self.assertFalse(hasattr(browser_hands, "brave_candidates"))
        self.assertEqual(x11_hands.APP_ALIASES["brave"], ["grim-browser"])
        self.assertIn("grim-browser", x11_hands.ALLOWED_APPS)
        self.assertNotIn("brave", x11_hands.ALLOWED_APPS)

    def test_profile_locked_message_clear(self):
        msg = browser_hands.profile_locked_message()
        self.assertIn("already in use", msg)
        self.assertIn("Close the Grim browser window", msg)
        self.assertIn("Brave is not used", msg)


if __name__ == "__main__":
    unittest.main()
