"""small_controls tests: mocked _runner + tmp HOME only, no real
desktop touched.
Run: python3 -m unittest tests.test_small_controls (project root)
or python3 tests/test_small_controls.py"""
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hands import small_controls as SC  # noqa: E402


class FakeRunner:
    """Routes: list of (prefix_tuple_or_callable, (rc,out,err)).
    Unmatched commands = absent tool (127), like a missing binary."""
    def __init__(self, routes=()):
        self.routes = list(routes)
        self.calls = []

    def __call__(self, cmd, timeout):
        self.calls.append((list(cmd), timeout))
        for match, result in self.routes:
            ok = match(cmd) if callable(match) \
                else list(cmd[:len(match)]) == list(match)
            if ok:
                rc, out, err = result(cmd) if callable(result) else result
                # Chief focus contract: text keys/paste/find-replace
                # verify getactivewindow first; answer with a real id.
                if list(cmd) == ["xdotool", "getactivewindow"] \
                        and rc == 0 and not str(out).strip():
                    out = "12345\n"
                return rc, out, err
        return 127, "", f"{cmd[0]}: command not found"

    @property
    def cmds(self):
        return [c for c, _ in self.calls
                if c != ["xdotool", "getactivewindow"]]


class SmallControlsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.tmp.cleanup)
        SC._recording = None
        SC._replaying = False
        self.addCleanup(setattr, SC, "_recording", None)

    def run_action(self, routes, action, target="", text=""):
        fake = FakeRunner(routes)
        with mock.patch.object(SC, "_runner", fake):
            out = SC.action(action, target, text)
        return out, fake

    def data(self, name):
        return self.home / ".local" / "share" / "grim" / name


class TestClassification(SmallControlsTest):
    def test_actions_complete_unique(self):
        self.assertEqual(len(SC.ACTIONS), len(set(SC.ACTIONS)))
        for a in ("drag_drop", "window_tile_left", "window_move_monitor",
                  "clipboard_history", "clipboard_paste_nth",
                  "text_undo", "find_replace", "macro_replay",
                  "trigger_check", "file_watch_check",
                  "notifications_list", "screenshot_region",
                  "screenshot_window", "magnifier_toggle",
                  "keyboard_layout", "lock_state", "mouse_speed",
                  "double_click_time", "idle_timer", "lock_timer"):
            self.assertIn(a, SC.ACTIONS)

    def test_confirm_and_read_only(self):
        self.assertTrue(SC.needs_confirm("macro_replay"))
        self.assertTrue(SC.needs_confirm(" MACRO_REPLAY "))
        for a in ("trigger_add", "window_tile_left", "macro_delete",
                  "clipboard_history", "lock_state"):
            self.assertFalse(SC.needs_confirm(a), a)
        for a in ("clipboard_history", "macro_list", "trigger_list",
                  "trigger_check", "file_watch_list",
                  "file_watch_check", "notifications_list",
                  "lock_state"):
            self.assertIn(a, SC.READ_ONLY)
            self.assertNotIn(a, SC.CONFIRM_ACTIONS)
        # get-or-set actions are in neither set
        for a in ("mouse_speed", "keyboard_layout", "magnifier_toggle"):
            self.assertNotIn(a, SC.READ_ONLY)
            self.assertNotIn(a, SC.CONFIRM_ACTIONS)

    def test_unknown_action_no_runner(self):
        out, fake = self.run_action([], "rm_rf")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.calls, [])


class TestDragAndWindows(SmallControlsTest):
    def test_drag_single_xdotool_chain(self):
        out, fake = self.run_action(
            [(("xdotool",), (0, "", ""))], "drag_drop",
            "100,200,500,600",
            "bounds:90,190,20,20;bounds:490,590,20,20")
        self.assertIn("Dragged from (100,200) to (500,600)", out)
        self.assertEqual(len(fake.calls), 1)
        cmd = fake.calls[0][0]
        self.assertEqual(cmd[:7], ["xdotool", "mousemove", "100", "200",
                                   "mousedown", "1", "sleep"])
        self.assertEqual(cmd[-4:], ["sleep", "0.25", "mouseup", "1"])
        self.assertLess(cmd.index("mousedown"), cmd.index("mouseup"))

    def test_drag_coords_validation_injection_no_runner(self):
        for bad in ("100,200,500", "100,200,500,600; rm -rf /",
                    "$(reboot),2,3,4", "0,0,99999,10",
                    "10,10,10,10", "a,b,c,d", "", "1,2,3,4,5"):
            out, fake = self.run_action([], "drag_drop", bad)
            self.assertTrue(out.startswith("ERROR"), (bad, out))
            self.assertIn("invalid", out, bad)
            self.assertEqual(fake.calls, [], bad)
        # Negative endpoint = left/top monitor: valid WITH bounds
        # proof, refused without it (raw coords never guessed).
        out, fake = self.run_action([], "drag_drop", "-5,0,10,10")
        self.assertIn("bounds proof", out)
        self.assertEqual(fake.calls, [])
        out, _ = self.run_action(
            [(("xdotool",), (0, "", ""))], "drag_drop", "-5,0,10,10",
            "bounds:-15,-10,20,20;bounds:0,0,20,20")
        self.assertIn("Dragged from (-5,0) to (10,10)", out)

    def test_tile_left_right_wmctrl_args(self):
        routes = [(("xdotool", "getdisplaygeometry"),
                   (0, "1920 1080\n", "")),
                  (("wmctrl",), (0, "", ""))]
        out, fake = self.run_action(routes, "window_tile_left")
        self.assertIn("tiled left", out)
        self.assertIn(["wmctrl", "-r", ":ACTIVE:", "-e",
                       "0,0,0,960,1080"],
                      [c for c, _ in fake.calls])
        out, fake = self.run_action(routes, "window_tile_right")
        self.assertIn("tiled right", out)
        self.assertIn(["wmctrl", "-r", ":ACTIVE:", "-e",
                       "0,960,0,960,1080"],
                      [c for c, _ in fake.calls])

    def test_window_ops_args_and_validation(self):
        routes = [(("wmctrl",), (0, "", "")),
                  (("xdotool",), (0, "", ""))]
        out, fake = self.run_action(routes, "window_maximize")
        self.assertEqual(fake.calls[0][0],
                         ["wmctrl", "-r", ":ACTIVE:", "-b",
                          "add,maximized_vert,maximized_horz"])
        out, fake = self.run_action(routes, "window_always_on_top", "on")
        self.assertEqual(fake.calls[0][0][-1], "add,above")
        out, fake = self.run_action(routes, "window_move_workspace", "3")
        self.assertEqual(fake.calls[0][0],
                         ["wmctrl", "-r", ":ACTIVE:", "-t", "2"])
        out, fake = self.run_action(routes, "window_minimize")
        self.assertEqual(fake.calls[0][0],
                         ["xdotool", "getactivewindow",
                          "windowminimize"])
        for a, t in (("window_move_workspace", "0"),
                     ("window_move_workspace", "2; reboot"),
                     ("window_always_on_top", "maybe"),
                     ("window_move_monitor", "sideways")):
            out, fake = self.run_action([], a, t)
            self.assertTrue(out.startswith("ERROR"), (a, t, out))
            self.assertEqual(fake.calls, [], (a, t))

    def test_move_monitor_next(self):
        xrandr = ("Monitors: 2\n"
                  " 0: +*eDP-1 1920/344x1080/194+0+0  eDP-1\n"
                  " 1: +HDMI-1 1920/527x1080/296+1920+0  HDMI-1\n")
        routes = [(("xrandr",), (0, xrandr, "")),
                  (("xdotool",), (0, "WINDOW=1\nX=100\nY=50\n"
                                     "WIDTH=800\nHEIGHT=600\n", "")),
                  (("wmctrl",), (0, "", ""))]
        out, fake = self.run_action(routes, "window_move_monitor",
                                    "next")
        self.assertIn("monitor 2", out)
        self.assertIn(["wmctrl", "-r", ":ACTIVE:", "-e",
                       "0,2020,50,-1,-1"],
                      [c for c, _ in fake.calls])
        # one monitor: honest no-op
        routes[0] = (("xrandr",), (0, "Monitors: 1\n"
                                   " 0: +*eDP-1 1920/344x1080/194"
                                   "+0+0  eDP-1\n", ""))
        out, _ = self.run_action(routes, "window_move_monitor")
        self.assertIn("Only one monitor", out)


class TestClipboard(SmallControlsTest):
    def test_remember_cap20_dedupe_perms_history(self):
        for i in range(25):
            out, _ = self.run_action([], "clipboard_remember",
                                     "", f"item-{i}")
            self.assertIn("Remembered", out)
        stored = json.loads(
            self.data("clipboard-history.json").read_text())
        self.assertEqual(len(stored), 20)
        self.assertEqual(stored[0], "item-24")   # newest first
        self.assertEqual(stored[-1], "item-5")   # oldest dropped
        mode = stat.S_IMODE(
            self.data("clipboard-history.json").stat().st_mode)
        self.assertEqual(mode, 0o600)
        # re-remembering moves to front, no duplicate
        self.run_action([], "clipboard_remember", "", "item-10")
        stored = json.loads(
            self.data("clipboard-history.json").read_text())
        self.assertEqual(stored[0], "item-10")
        self.assertEqual(stored.count("item-10"), 1)
        out, _ = self.run_action([], "clipboard_history")
        self.assertIn("1. item-10", out)
        self.assertIn("20", out)

    def test_paste_nth_via_xclip_file_then_ctrl_v(self):
        self.run_action([], "clipboard_remember", "", "first")
        self.run_action([], "clipboard_remember", "", "second")
        seen = {}

        def xclip(cmd):
            if "-o" in cmd:  # chief readback verify
                return 0, seen.get("body", ""), ""
            seen["cmd"] = cmd
            seen["body"] = Path(cmd[-1]).read_text()
            seen["mode"] = stat.S_IMODE(Path(cmd[-1]).stat().st_mode)
            return 0, "", ""

        routes = [(("xclip",), xclip), (("xdotool",), (0, "", ""))]
        out, fake = self.run_action(routes, "clipboard_paste_nth", "2")
        self.assertIn("Pasted clipboard entry 2: first", out)
        self.assertEqual(seen["body"], "first")
        self.assertEqual(seen["mode"], 0o600)
        self.assertEqual(seen["cmd"][:4],
                         ["xclip", "-selection", "clipboard", "-i"])
        self.assertFalse(Path(seen["cmd"][-1]).exists())  # cleaned up
        self.assertEqual(fake.calls[-1][0],
                         ["xdotool", "key", "--clearmodifiers", "ctrl+v"])

    def test_paste_nth_out_of_range_and_absent_xclip(self):
        out, fake = self.run_action([], "clipboard_paste_nth", "1")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.calls, [])
        self.run_action([], "clipboard_remember", "", "x")
        out, _ = self.run_action([], "clipboard_paste_nth", "1")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("not available", out)
        for bad in ("0", "21", "1; reboot", "one"):
            out, fake = self.run_action([], "clipboard_paste_nth", bad)
            self.assertTrue(out.startswith("ERROR"), (bad, out))
            self.assertEqual(fake.calls, [], bad)


class TestTextKeysFindReplace(SmallControlsTest):
    def test_text_keys(self):
        expect = {"text_select_all": "ctrl+a", "text_copy": "ctrl+c",
                  "text_cut": "ctrl+x", "text_paste": "ctrl+v",
                  "text_undo": "ctrl+z", "text_redo": "ctrl+shift+z"}
        for a, key in expect.items():
            out, fake = self.run_action([(("xdotool",), (0, "", ""))], a)
            self.assertFalse(out.startswith("ERROR"), (a, out))
            self.assertEqual(fake.cmds[0],
                             ["xdotool", "key", "--clearmodifiers", key])

    def test_find_replace_sequence_best_effort_note(self):
        out, fake = self.run_action([(("xdotool",), (0, "", ""))],
                                    "find_replace", "", "foo|bar baz")
        self.assertIn("Best effort", out)
        self.assertIn("verify", out)
        cmds = fake.cmds
        self.assertEqual(cmds[0][-1], "ctrl+h")
        self.assertIn(["xdotool", "type", "--clearmodifiers", "--",
                       "foo"], cmds)
        self.assertIn(["xdotool", "type", "--clearmodifiers", "--",
                       "bar baz"], cmds)
        self.assertEqual(cmds[-1][-1], "Return")
        for bad in ("no-pipe", "|replace-only", ""):
            out, fake = self.run_action([], "find_replace", "", bad)
            self.assertTrue(out.startswith("ERROR"), (bad, out))
            self.assertEqual(fake.calls, [], bad)


class TestMacros(SmallControlsTest):
    def test_record_collects_actions_and_replay(self):
        routes = [(("xdotool",), (0, "", "")),
                  (("wmctrl",), (0, "", ""))]
        fake = FakeRunner(routes)
        with mock.patch.object(SC, "_runner", fake):
            self.assertIn("Recording",
                          SC.action("macro_record_start", "morning"))
            SC.action("text_select_all")
            SC.action("window_maximize")
            SC.action("clipboard_remember", "", "hello macro")
            out = SC.action("macro_record_stop")
        self.assertIn("saved with 3 step(s)", out)
        stored = json.loads(self.data("macros.json").read_text())
        self.assertEqual([s["action"] for s in
                          stored["morning"]["steps"]],
                         ["text_select_all", "window_maximize",
                          "clipboard_remember"])
        self.assertEqual(stat.S_IMODE(
            self.data("macros.json").stat().st_mode), 0o600)
        out, _ = self.run_action([], "macro_list")
        self.assertIn("morning — 3 step(s)", out)
        # replay executes steps again (fresh runner sees the keys)
        out, fake2 = self.run_action(routes, "macro_replay", "morning")
        self.assertIn("replayed 3/3", out)
        self.assertIn(["xdotool", "key", "--clearmodifiers", "ctrl+a"],
                      [c for c, _ in fake2.calls])
        out, _ = self.run_action([], "macro_delete", "morning")
        self.assertIn("deleted", out)
        out, _ = self.run_action(routes, "macro_replay", "morning")
        self.assertTrue(out.startswith("ERROR"), out)

    def test_record_errors_add_step_and_failed_not_recorded(self):
        out, _ = self.run_action([], "macro_record_stop")
        self.assertTrue(out.startswith("ERROR"), out)
        out, _ = self.run_action(
            [], "macro_add_step", "",
            '{"action": "text_copy"}')
        self.assertIn("active recording", out)
        routes = [(("xdotool",), (0, "", ""))]
        fake = FakeRunner(routes)
        with mock.patch.object(SC, "_runner", fake):
            SC.action("macro_record_start", "m1")
            out = SC.action("macro_record_start", "m2")
            self.assertIn("already recording", out)
            # failed action (bad coords) is not collected
            SC.action("drag_drop", "junk")
            # explicit step; nested macro step rejected
            out = SC.action("macro_add_step", "",
                            '{"action": "macro_replay",'
                            ' "target": "m1"}')
            self.assertTrue(out.startswith("ERROR"), out)
            out = SC.action("macro_add_step", "",
                            '{"action": "text_copy"}')
            self.assertIn("Step 1 added", out)
            out = SC.action("macro_record_stop")
        self.assertIn("saved with 1 step(s)", out)

    def test_macro_name_injection(self):
        for a in ("macro_record_start", "macro_replay", "macro_delete"):
            out, fake = self.run_action([], a, "../etc; reboot")
            self.assertTrue(out.startswith("ERROR"), (a, out))
            self.assertEqual(fake.calls, [], a)


class TestTriggers(SmallControlsTest):
    def test_add_list_delete_store(self):
        out, _ = self.run_action([], "trigger_add", "",
                                 "battery_below:20|warn me")
        self.assertIn("Trigger stored (#1)", out)
        out, _ = self.run_action([], "trigger_add", "",
                                 "battery_below:20|warn me")
        self.assertIn("already stored", out)
        self.run_action([], "trigger_add", "", "time:09:30|standup")
        stored = json.loads(self.data("triggers.json").read_text())
        self.assertEqual(len(stored), 2)
        self.assertEqual(stat.S_IMODE(
            self.data("triggers.json").stat().st_mode), 0o600)
        out, _ = self.run_action([], "trigger_list")
        self.assertIn("1. battery_below:20 → warn me", out)
        out, _ = self.run_action([], "trigger_delete", "1")
        self.assertIn("deleted", out)
        out, _ = self.run_action([], "trigger_list")
        self.assertIn("time:09:30", out)
        for bad in ("whenever|do x", "battery_below:999|x",
                    "time:25:00|x", "battery_below:20|", "no-pipe"):
            out, fake = self.run_action([], "trigger_add", "", bad)
            self.assertTrue(out.startswith("ERROR"), (bad, out))
            self.assertEqual(fake.calls, [], bad)

    def test_check_battery_time_app_never_executes(self):
        self.run_action([], "trigger_add", "",
                        "battery_below:20|plug in charger")
        self.run_action([], "trigger_add", "", "time:09:30|standup")
        self.run_action([], "trigger_add", "",
                        "app_open:Firefox|browser is open")
        self.run_action([], "trigger_add", "",
                        "battery_above:90|full enough")

        def upower(cmd):
            if cmd[1] == "-e":
                return 0, ("/org/freedesktop/UPower/devices/line_power_AC\n"
                           "/org/freedesktop/UPower/devices/"
                           "battery_BAT0\n"), ""
            return 0, "  state: discharging\n  percentage: 15%\n", ""

        routes = [(("upower",), upower),
                  (("wmctrl",), (0, "0x03 0 Navigator.Firefox host "
                                    "Mozilla Firefox\n", ""))]
        out, fake = self.run_action(routes, "trigger_check", "09:30")
        self.assertIn("battery 15%", out)
        self.assertIn("3 fired", out)
        self.assertIn("plug in charger", out)
        self.assertIn("standup", out)
        self.assertIn("browser is open", out)
        self.assertNotIn("full enough", out)
        self.assertIn("does not execute", out)
        # only read commands ran
        self.assertTrue(all(c[0] in ("upower", "wmctrl")
                            for c, _ in fake.calls))
        # different time + charged battery: only app trigger fires
        routes[0] = (("upower",), lambda cmd: (
            (0, "/org/freedesktop/UPower/devices/battery_BAT0\n", "")
            if cmd[1] == "-e" else
            (0, "  percentage: 95%\n", "")))
        out, _ = self.run_action(routes, "trigger_check", "10:00")
        self.assertIn("full enough", out)
        self.assertNotIn("plug in charger", out)

    def test_check_absent_tools_notes_skip(self):
        self.run_action([], "trigger_add", "",
                        "battery_below:20|warn")
        out, _ = self.run_action([], "trigger_check", "09:30")
        self.assertIn("none fired", out)
        self.assertIn("SKIP: battery level unavailable", out)


class TestFileWatch(SmallControlsTest):
    def test_add_check_new_file_notifies_delete(self):
        watched = self.home / "watched"
        watched.mkdir()
        (watched / "old.txt").write_text("old")
        out, _ = self.run_action([], "file_watch_add", str(watched))
        self.assertIn("Watching", out)
        out, _ = self.run_action([], "file_watch_list")
        self.assertIn(str(watched), out)
        out, fake = self.run_action([(("notify-send",), (0, "", ""))],
                                    "file_watch_check")
        self.assertIn("no changes", out)
        self.assertEqual(fake.calls, [])
        (watched / "new.txt").write_text("new")
        out, fake = self.run_action([(("notify-send",), (0, "", ""))],
                                    "file_watch_check")
        self.assertIn("1 new file(s): new.txt", out)
        self.assertEqual(fake.calls[0][0][:2],
                         ["notify-send", "Grim file watch"])
        # snapshot updated: second check is quiet
        out, _ = self.run_action([], "file_watch_check")
        self.assertIn("no changes", out)
        out, _ = self.run_action([], "file_watch_delete", str(watched))
        self.assertIn("Stopped watching", out)

    def test_watch_validation(self):
        for bad in ("relative/path", "", "/no/such/dir-xyz"):
            out, fake = self.run_action([], "file_watch_add", bad)
            self.assertTrue(out.startswith("ERROR"), (bad, out))
            self.assertEqual(fake.calls, [], bad)


class TestNotificationsScreenshots(SmallControlsTest):
    def test_notifications_list_skip_and_clear(self):
        out, _ = self.run_action([], "notifications_list")
        self.assertTrue(out.startswith("SKIP:"), out)
        sample = "('gnome-shell', 'GNOME', '46.0', '1.2')\n"
        out, _ = self.run_action([(("gdbus",), (0, sample, ""))],
                                 "notifications_list")
        self.assertTrue(out.startswith("SKIP:"), out)
        self.assertIn("gnome-shell", out)
        self.assertIn("no list/history", out)
        out, fake = self.run_action([(("gdbus",), (0, "()\n", ""))],
                                    "notifications_clear", "42")
        self.assertIn("Notification 42 closed", out)
        self.assertEqual(fake.calls[0][0][-1], "42")
        out, fake = self.run_action([], "notifications_clear")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("no clear-all", out)
        self.assertEqual(fake.calls, [])

    def test_screenshot_region_import_and_verify(self):
        def make_file(cmd):
            Path(cmd[-1]).write_bytes(b"\x89PNG" + b"x" * 2048)
            return 0, "", ""

        out, fake = self.run_action([(("import",), make_file)],
                                    "screenshot_region", "10,20,300,200",
                                    "region.png")
        self.assertIn("Region screenshot 300x200 saved", out)
        self.assertEqual(fake.calls[0][0],
                         ["import", "-window", "root", "-crop",
                          "300x200+10+20", "+repage",
                          str(self.home / "Pictures" / "region.png")])
        # tool claims success but writes nothing: honest ERROR
        out, _ = self.run_action([(("import",), (0, "", ""))],
                                 "screenshot_region", "0,0,10,10",
                                 "ghost.png")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("missing/empty", out)
        for bad in ("0,0,0,10", "0,0,10", "0,0,10,10; reboot"):
            out, fake = self.run_action([], "screenshot_region", bad)
            self.assertTrue(out.startswith("ERROR"), (bad, out))
            self.assertEqual(fake.calls, [], bad)
        out, fake = self.run_action([], "screenshot_region",
                                    "0,0,10,10", "../evil.png")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.calls, [])

    def test_screenshot_window_fallback_chain(self):
        def make_file(cmd):
            Path(cmd[-1]).write_bytes(b"\x89PNG" + b"x" * 1024)
            return 0, "", ""

        out, fake = self.run_action(
            [(("gnome-screenshot",), make_file)],
            "screenshot_window", "win.png")
        self.assertIn("Window screenshot saved", out)
        self.assertEqual(fake.calls[0][0][:3],
                         ["gnome-screenshot", "-w", "-f"])
        # gnome-screenshot absent -> xdotool id + import
        routes = [(("xdotool",), (0, "12345\n", "")),
                  (("import",), make_file)]
        out, fake = self.run_action(routes, "screenshot_window",
                                    "win2.png")
        self.assertIn("saved", out)
        self.assertIn(["import", "-window", "12345",
                       str(self.home / "Pictures" / "win2.png")],
                      [c for c, _ in fake.calls])


class TestSettings(SmallControlsTest):
    def gsettings_fake(self, store):
        def route(cmd):
            # cmd: gsettings get|set schema key [value]
            key = (cmd[2], cmd[3])
            if cmd[1] == "get":
                if key not in store:
                    return 1, "", "No such schema"
                return 0, store[key] + "\n", ""
            store[key] = cmd[4]
            return 0, "", ""
        return route

    def test_lock_state_parse(self):
        sample = ("Keyboard Control:\n  auto repeat:  on\n"
                  "  XKB indicators:\n    00: Caps Lock:   on    "
                  "01: Num Lock:    off\n    02: Scroll Lock: off\n")
        out, fake = self.run_action([(("xset",), (0, sample, ""))],
                                    "lock_state")
        self.assertIn("Caps Lock: on", out)
        self.assertIn("Num Lock: off", out)
        self.assertEqual(fake.calls[0][0], ["xset", "q"])
        out, _ = self.run_action([], "lock_state")
        self.assertTrue(out.startswith("SKIP:"), out)

    def test_magnifier_toggle_verified(self):
        store = {("org.gnome.desktop.a11y.applications",
                  "screen-magnifier-enabled"): "false"}
        routes = [(("gsettings",), self.gsettings_fake(store))]
        out, _ = self.run_action(routes, "magnifier_toggle")
        self.assertIn("magnifier on (verified)", out)
        out, _ = self.run_action(routes, "magnifier_toggle", "get")
        self.assertIn("magnifier: on", out)
        out, _ = self.run_action(routes, "magnifier_toggle", "off")
        self.assertIn("magnifier off", out)

    def test_keyboard_layout_list_switch_next(self):
        store = {("org.gnome.desktop.input-sources", "sources"):
                 "[('xkb', 'us'), ('xkb', 'pk+urdu')]",
                 ("org.gnome.desktop.input-sources", "mru-sources"):
                 "[('xkb', 'pk+urdu'), ('xkb', 'us')]"}

        def setxkbmap(cmd):
            if cmd[1:] == ["-query"]:
                return 0, "layout:     pk\nvariant:    urdu\n", ""
            return 0, "", ""

        routes = [(("gsettings",), self.gsettings_fake(store)),
                  (("setxkbmap",), setxkbmap)]
        out, _ = self.run_action(routes, "keyboard_layout")
        self.assertIn("us", out)
        self.assertIn("pk+urdu ← current", out)
        out, fake = self.run_action(routes, "keyboard_layout", "pk+urdu")
        self.assertIn("layout set to pk+urdu (verified)", out)
        self.assertIn(["setxkbmap", "pk", "urdu"],
                      [c for c, _ in fake.calls])
        out, fake = self.run_action(routes, "keyboard_layout",
                                    "us; reboot")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.calls, [])

    def test_numeric_settings_get_set_verify(self):
        store = {("org.gnome.desktop.peripherals.mouse", "speed"): "0.0",
                 ("org.gnome.desktop.peripherals.mouse",
                  "double-click"): "400",
                 ("org.gnome.desktop.session", "idle-delay"):
                 "uint32 300",
                 ("org.gnome.desktop.screensaver", "lock-delay"):
                 "uint32 0",
                 ("org.gnome.desktop.screensaver", "lock-enabled"):
                 "true"}
        routes = [(("gsettings",), self.gsettings_fake(store))]
        out, _ = self.run_action(routes, "mouse_speed")
        self.assertIn("Mouse speed: 0", out)
        out, fake = self.run_action(routes, "mouse_speed", "", "0.5")
        self.assertIn("Mouse speed: 0.5 (set, verified)", out)
        self.assertIn(["gsettings", "set",
                       "org.gnome.desktop.peripherals.mouse",
                       "speed", "0.5"], [c for c, _ in fake.calls])
        out, _ = self.run_action(routes, "double_click_time", "", "250")
        self.assertIn("250ms (set, verified)", out)
        out, _ = self.run_action(routes, "idle_timer", "", "600")
        self.assertIn("600s (set, verified)", out)
        out, _ = self.run_action(routes, "lock_timer")
        self.assertIn("0s", out)
        self.assertIn("screen lock enabled: true", out)
        for a, v in (("mouse_speed", "2"), ("mouse_speed", "fast"),
                     ("double_click_time", "10"),
                     ("idle_timer", "-5"), ("lock_timer", "999999")):
            out, fake = self.run_action([], a, "", v)
            self.assertTrue(out.startswith("ERROR"), (a, v, out))
            self.assertIn("invalid", out, (a, v))
            self.assertEqual(fake.calls, [], (a, v))

    def test_absent_gsettings_skip_read_error_write(self):
        out, _ = self.run_action([], "mouse_speed")
        self.assertTrue(out.startswith("SKIP:"), out)
        out, _ = self.run_action([], "mouse_speed", "", "0.5")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("not available", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
