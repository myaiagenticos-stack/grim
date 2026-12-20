"""Chief Fix C regressions: desktop hands guards.

Raw-coord proof (input/small), stricter click source proof,
dialog active-app scoping, close_all_folders WM_CLASS, focus
verify + tab refusal, negative-monitor centres, key-normalizer
parity, hold auto-release, scroll focus abort, launch arg
case/schemes, clipboard readback. Hermetic: runners mocked.
Run: python3 -m unittest tests.test_chief_desktop
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hands import input_hands as IH  # noqa: E402
from hands import rust_hands as RH  # noqa: E402
from hands import small_controls as SC  # noqa: E402
from hands import x11_hands as X  # noqa: E402

OK = (0, "", "")


def el(name, role="push button", bx=100, by=100, w=80, h=40,
       active=True, app="Mousepad", states=()):
    return {"role": role, "name": name, "bx": bx, "by": by, "w": w,
            "h": h, "x": bx + w // 2, "y": by + h // 2, "node": None,
            "active": active, "app": app, "states": list(states)}


class X11ClickProof(unittest.TestCase):
    def run_click(self, *args, **kwargs):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(list(cmd))
            if "getmouselocation" in cmd:
                return f"X={args[0]}\nY={args[1]}"
            return ""

        with mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X, "list_monitors", return_value=[]), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            out = X.click(*args, **kwargs)
        clicked = any(c[:2] in (["xdotool", "click"], ["xdotool", "mousedown"]) for c in calls)
        return out, clicked

    def test_exact_source_formats_accepted(self):
        for kwargs in ({"source": "snapshot @e3"},
                       {"source": "snapshot @e3 bounds 460,260 80x80"},
                       {"source": "snapshot bounds 460,260,80,80"},
                       {"source": "Mirza said 500,300"},
                       {"ref": "@e3"},
                       {"source": "atspi:Save",
                        "bounds": (460, 260, 80, 80)}):
            out, clicked = self.run_click(500, 300, **kwargs)
            self.assertTrue(out.startswith("Clicked"), (kwargs, out))
            self.assertTrue(clicked, kwargs)

    def test_loose_source_formats_refused(self):
        for kwargs in ({"source": "blah @e3"},
                       {"source": "snapshot @e3 guessed"},
                       {"source": "snapshot center 500,300"},
                       {"source": "500,300"},
                       {"source": "atspi:Save"},          # no bounds
                       {"source": "bounds 460,260 80x80"},
                       {"source": "Mirza said 1,2"},      # mismatch
                       {"source": "snapshot bounds 0,0 80x80"},
                       {"ref": "e3"},                     # not @eN
                       {"ref": "@e3", "source": "the save button"}):
            out, clicked = self.run_click(500, 300, **kwargs)
            self.assertTrue(out.startswith("ERROR"), (kwargs, out))
            self.assertFalse(clicked, kwargs)

    def test_bounds_size_cap(self):
        out, clicked = self.run_click(
            5000, 5000, bounds=(0, 0, 10000, 10000))
        self.assertIn("oversized", out)
        self.assertFalse(clicked)
        out, clicked = self.run_click(
            500, 300, source="snapshot bounds -500,-300 2000x1200")
        self.assertTrue(out.startswith("ERROR"), out)  # oversized
        self.assertFalse(clicked)
        centre, err = X._bounds_center((0, 0, 1601, 40))
        self.assertIsNone(centre)
        self.assertIn("oversized", err)

    def test_negative_monitor_bounds_centre(self):
        # Left monitor at x=-1920: element bounds origin negative,
        # centre -1860,120 is legit and must validate on-monitor.
        self.assertEqual(
            X.element_center({"bx": -1900, "by": 100, "w": 80,
                              "h": 40}), (-1860, 120))
        mons = [{"name": "DP1", "w": 1920, "h": 1080, "x": -1920,
                 "y": 0, "primary": False},
                {"name": "eDP", "w": 1920, "h": 1080, "x": 0, "y": 0,
                 "primary": True}]
        with mock.patch.object(X, "list_monitors", return_value=mons):
            self.assertEqual(X._check_on_screen(-1860, 120), "")
            self.assertIn("outside", X._check_on_screen(-2000, 120))
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(list(cmd))
            if "getmouselocation" in cmd:
                return "X=-1860\nY=120"
            return ""

        with mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X, "list_monitors",
                                  return_value=mons), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            out = X.click(bounds=(-1900, 100, 80, 40))
        self.assertIn("Clicked at -1860,120", out)


class X11DialogAndFolders(unittest.TestCase):
    def test_lone_background_dialog_button_never_selected(self):
        win = {"id": "0x01", "title": "notes.txt - Mousepad"}
        lone_bg = [el("Don't Save", active=False, app="Other")]
        self.assertIsNone(X._save_dialog_button(lone_bg, win))
        self.assertIsNone(X._save_dialog_button(lone_bg, None))
        # Unique active candidate wins; several active = ambiguous.
        self.assertIsNotNone(X._save_dialog_button(
            [el("Don't Save")], win))
        self.assertIsNone(X._save_dialog_button(
            [el("Don't Save"), el("Discard", bx=300)], win))
        # Unique closing-app candidate is scoped enough.
        cand = X._save_dialog_button(
            [el("Don't Save", active=False, app="Other"),
             el("_Don't Save", bx=300, active=False, app="Mousepad")],
            win)
        self.assertEqual(cand["app"], "Mousepad")

    def test_save_dialog_selection_active_only(self):
        bg = [el("Save", active=False, app="Other"),
              el("Name", role="entry", w=300, active=False,
                 app="Other")]
        entry, save_btn, _loc = X._select_save_dialog(bg)
        self.assertIsNone(entry)
        self.assertIsNone(save_btn)
        fg = [el("Save"), el("Name", role="entry", w=300)]
        entry, save_btn, _loc = X._select_save_dialog(fg)
        self.assertIsNotNone(entry)
        self.assertIsNotNone(save_btn)
        # Two active Save buttons: ambiguous, refuse.
        dup = [el("Save"), el("Save", bx=300),
               el("Name", role="entry", w=300)]
        self.assertIsNone(X._select_save_dialog(dup)[1])

    def test_close_all_folders_class_required(self):
        # Title-only 'Downloads' from a browser is not a folder.
        w = {"id": "0x01", "title": "Downloads", "x": 0, "y": 0,
             "w": 800, "h": 600}
        self.assertFalse(X._is_folder_window(
            w, {"0x01": "brave-browser.Brave-browser"}))
        self.assertFalse(X._is_folder_window(w, {}))
        self.assertTrue(X._is_folder_window(
            w, {"0x01": "org.gnome.Nautilus"}))
        self.assertFalse(X._is_folder_window(
            w, {"0x01": "notnautilus.evil"}))  # substring != class
        # Unknown class for any window: fail closed, close nothing.
        with mock.patch.object(X, "windows_result",
                               return_value=([w], "")), \
                mock.patch.object(X, "_window_classes",
                                  return_value={}), \
                mock.patch.object(X, "_close_window_id") as close:
            out = X.close_all_folders()
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("WM_CLASS", out)
        close.assert_not_called()


class X11FocusTabsScroll(unittest.TestCase):
    def test_type_tab_refused_and_focus_unverifiable(self):
        with mock.patch.object(X, "_run", return_value="0x01"), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            out = X.type_text("a\tb")
        self.assertIn("tab", out)
        # Empty active-window id = focus not verified, nothing sent.
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(list(cmd))
            return ""

        with mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            out = X.press_key("ctrl+s")
            out2 = X.type_text("hello")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertTrue(out2.startswith("ERROR"), out2)
        self.assertFalse(any(c[1:2] in (["key"], ["type"])
                             for c in calls))

    def test_scroll_focus_abort_and_negative_centre(self):
        win = {"id": "0x01", "title": "Settings", "x": -1800,
               "y": 50, "w": 1200, "h": 800, "desktop": 0}
        mons = [{"name": "DP1", "w": 1920, "h": 1080, "x": -1920,
                 "y": 0, "primary": False}]
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(list(cmd))
            if "getmouselocation" in cmd:
                return "X=-1200\nY=450"
            if cmd[:2] == ["xdotool", "getactivewindow"]:
                return "0x01"
            return ""

        # Focus not verified -> abort, no wheel.
        with mock.patch.object(X, "windows_result",
                               return_value=([win], "")), \
                mock.patch.object(X, "_focus_verified",
                                  return_value=False), \
                mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            out = X.scroll("Settings", "down")
        self.assertIn("scroll aborted", out)
        self.assertFalse(any(c[:2] == ["xdotool", "click"]
                             for c in calls))
        # Verified focus on negative monitor: centre -1200,450
        # (not clamped to 0) and wheel sent.
        calls.clear()
        with mock.patch.object(X, "windows_result",
                               return_value=([win], "")), \
                mock.patch.object(X, "_focus_verified",
                                  return_value=True), \
                mock.patch.object(X, "list_monitors",
                                  return_value=mons), \
                mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            out = X.scroll("Settings", "down")
        self.assertIn("Scrolled down", out)
        self.assertIn(["xdotool", "mousemove", "--",
                       "-1200", "450"], calls)


class X11LaunchClipboard(unittest.TestCase):
    def test_launch_arg_case_preserved_schemes_blocked(self):
        spawned = []
        with mock.patch.object(X.shutil, "which",
                               return_value="/usr/bin/mousepad"), \
                mock.patch.object(
                    X, "_spawn",
                    side_effect=lambda argv, label:
                    spawned.append(argv) or f"Launched: {label}"):
            out = X.launch_app("mousepad Notes.TXT")
        self.assertIn("Launched", out)
        self.assertEqual(spawned, [["mousepad", "Notes.TXT"]])
        for bad in ("brave JaVaScRiPt:alert(1)",
                    "brave data:text/html,x",
                    "brave --incognito",
                    "mousepad FILE:///home/mirza/.ssh/id_rsa"):
            with mock.patch.object(X, "_spawn") as spawn:
                out = X.launch_app(bad)
            self.assertTrue(out.startswith("ERROR"), (bad, out))
            spawn.assert_not_called()

    def test_parse_exec_env_case_and_schemes(self):
        self.assertIsNone(X.parse_exec("ENV -S evil"))
        self.assertIsNone(X.parse_exec("xdg-open FILE:///home/x/.env"))
        self.assertIsNone(X.parse_exec("xdg-open javascript:alert(1)"))
        self.assertEqual(X.parse_exec("brave https://Example.com/P"),
                         ["brave", "https://Example.com/P"])

    def test_clipboard_get_exact_and_set_readback(self):
        def fake_run(cmd, **kw):
            return mock.Mock(returncode=0, stdout=b"  padded  \n",
                             stderr=b"")

        with mock.patch.object(X.shutil, "which",
                               return_value="/usr/bin/xclip"), \
                mock.patch.object(X.subprocess, "run", fake_run):
            self.assertEqual(X.clipboard_get(), "  padded  \n")


# --- input_hands ---------------------------------------------------------
class FakeTimer:
    instances = []

    def __init__(self, interval, fn, args=()):
        self.interval, self.fn, self.args = interval, fn, args
        self.daemon = False
        self.cancelled = False
        FakeTimer.instances.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True

    def fire(self):
        self.fn(*self.args)


class InputBase(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.clipboard = {"value": "old clipboard"}
        FakeTimer.instances = []

        def runner(cmd, timeout, input_text=None):
            self.calls.append((list(cmd), input_text))
            if cmd[:2] == ["xdotool", "getactivewindow"]:
                return 0, "111\n", ""
            if cmd[0] == "xclip" and cmd[-1] == "-o":
                return 0, self.clipboard["value"], ""
            if cmd[0] == "xclip":
                self.clipboard["value"] = input_text or ""
                return OK
            if cmd[0] == "xdotool":
                return OK
            return 127, "", "not found"

        self.runner = runner
        for patcher in (
                mock.patch.object(IH, "_runner", runner),
                mock.patch.object(IH, "_sleep", lambda *_: None),
                mock.patch.object(IH, "_timer_factory", FakeTimer)):
            patcher.start()
            self.addCleanup(patcher.stop)
        IH._reset_guards()
        self.addCleanup(IH._reset_guards)

    @property
    def cmds(self):
        return [c for c, _ in self.calls]


class InputProofFocusKeys(InputBase):
    def test_raw_click_drag_scroll_refused_proof_accepted(self):
        for act, target, text in (
                ("click", "500,300", ""),
                ("click", "", ""),
                ("double_click", "500,300", "the save button"),
                ("drag", "0,0,100,100", "4"),
                ("scroll", "down:5@500,300", ""),
                ("mouse_down", "500,300", "left")):
            IH._reset_guards()
            self.calls.clear()
            out = IH.action(act, target, text)
            self.assertTrue(out.startswith("ERROR"), (act, out))
            self.assertIn("bounds", out, act)
            self.assertFalse(
                any(c[1:2] in (["click"], ["mousedown"])
                    for c in self.cmds), act)
        IH._reset_guards()
        out = IH.action("click", "500,300", "bounds:460,260,80,80")
        self.assertIn("Clicked at 500,300", out)
        IH._reset_guards()
        out = IH.action(
            "drag", "140,220,340,320",
            "4|bounds:100,200,80,40;bounds:300,300,80,40")
        self.assertIn("Dragged", out)
        IH._reset_guards()
        out = IH.action("scroll", "down:5@500,300",
                        "snapshot @e3 bounds:460,260,80,80")
        self.assertIn("Scrolled down", out)
        # Oversized bounds prove nothing.
        IH._reset_guards()
        out = IH.action("click", "5000,5000",
                        "bounds:0,0,10000,10000")
        self.assertTrue(out.startswith("ERROR"), out)

    def test_key_parity_ctrl_n_lowercase(self):
        self.assertEqual(IH._normalize_combo("Ctrl+N")[0], "ctrl+n")
        self.assertEqual(IH._normalize_combo("Ctrl+Shift+T")[0],
                         "ctrl+shift+t")
        self.assertEqual(IH._normalize_combo("A")[0], "shift+a")
        self.assertEqual(IH._normalize_combo("Super+L")[0], "super+l")
        self.assertTrue(IH.needs_confirm("key_combo", text="Super+L"))
        # Parity with x11 normalizer semantics.
        self.assertEqual(X.normalize_key("Ctrl+N")[0], "Control_L+n")

    def test_focus_verify_and_tab_refusal(self):
        def no_focus(cmd, timeout, input_text=None):
            self.calls.append((list(cmd), input_text))
            return (0, "", "") if cmd[0] == "xdotool" else OK

        with mock.patch.object(IH, "_runner", no_focus):
            out = IH.action("key_combo", text="ctrl+s")
            IH._reset_guards()
            out2 = IH.action("type_text", text="hello")
            IH._reset_guards()
            out3 = IH.action("scroll", "down")
        for out in (out, out2, out3):
            self.assertTrue(out.startswith("ERROR"), out)
            self.assertIn("verify the active window", out)
        self.assertFalse(any(c[1:2] in (["key"], ["type"], ["click"])
                             for c in self.cmds))
        IH._reset_guards()
        out = IH.action("type_text", text="a\tb")
        self.assertIn("tab", out)

    def test_paste_readback_mismatch_aborts(self):
        urdu = "اردو"
        real_runner = self.runner

        def lying_clipboard(cmd, timeout, input_text=None):
            if cmd[0] == "xclip" and cmd[-1] != "-o":
                self.calls.append((list(cmd), input_text))
                return OK          # set silently does nothing
            return real_runner(cmd, timeout, input_text)

        with mock.patch.object(IH, "_runner", lying_clipboard):
            out = IH.action("type_text", text=urdu)
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("readback", out)
        self.assertFalse(any(c[1:2] in (["key"], ["keydown"],
                                        ["keyup"])
                             for c in self.cmds))

    def test_paste_readback_verified_and_restored(self):
        out = IH.action("type_text", text="اردو")
        self.assertIn("readback verified", out)
        self.assertEqual(self.clipboard["value"], "old clipboard")
        # Ctrl+V is a human-dwell keydown/keyup pair now.
        self.assertTrue(any(c[1:2] == ["keydown"] and
                            c[-1] == "ctrl+v" for c in self.cmds),
                        self.cmds)
        self.assertTrue(any(c[1:2] == ["keyup"] and
                            c[-1] == "ctrl+v" for c in self.cmds),
                        self.cmds)

    def test_hold_registry_auto_release(self):
        out = IH.action("key_down", text="ctrl")
        self.assertIn("keydown", out)
        self.assertEqual(len(FakeTimer.instances), 1)
        timer = FakeTimer.instances[0]
        self.assertEqual(timer.interval, IH._HOLD_AUTO_RELEASE)
        self.calls.clear()
        timer.fire()                       # auto-release fires
        self.assertIn(["xdotool", "keyup", "--clearmodifiers", "--",
                       "ctrl"], self.cmds)
        self.assertEqual(IH._holds, {})
        # key_up unregisters (timer cancelled, no double release).
        IH._reset_guards()
        IH.action("key_down", text="shift")
        timer2 = FakeTimer.instances[-1]
        IH.action("key_up", text="shift")
        self.assertTrue(timer2.cancelled)
        self.assertEqual(IH._holds, {})
        # mouse_down with proof registers; reset releases it.
        IH._reset_guards()
        out = IH.action("mouse_down", "500,300",
                        "left|bounds:460,260,80,80")
        self.assertIn("auto-release", out)
        self.calls.clear()
        IH._reset_guards()
        self.assertIn(["xdotool", "mouseup", "1"], self.cmds)


# --- small_controls -------------------------------------------------------
class SmallBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"HOME": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.calls = []
        self.clipboard = {"value": ""}

        def runner(cmd, timeout):
            self.calls.append(list(cmd))
            if cmd[:2] == ["xdotool", "getactivewindow"]:
                return 0, "222\n", ""
            if cmd[0] == "xclip" and cmd[-1] == "-o":
                return 0, self.clipboard["value"], ""
            if cmd[0] == "xclip":
                self.clipboard["value"] = Path(cmd[-1]).read_text()
                return OK
            if cmd[0] == "xdotool":
                return OK
            return 127, "", "not found"

        patcher = mock.patch.object(SC, "_runner", runner)
        patcher.start()
        self.addCleanup(patcher.stop)


class SmallProofFocusClipboard(SmallBase):
    def test_drag_drop_proof_required(self):
        out = SC.action("drag_drop", "140,220,340,320")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("bounds", out)
        self.assertEqual(self.calls, [])
        out = SC.action("drag_drop", "140,220,340,320",
                        "bounds:100,200,80,40;bounds:300,300,80,40")
        self.assertIn("Dragged", out)

    def test_text_key_and_find_replace_focus_and_tabs(self):
        out = SC.action("find_replace", "", "a\tb|c")
        self.assertIn("tab", out)
        self.assertEqual(self.calls, [])

        def no_focus(cmd, timeout):
            self.calls.append(list(cmd))
            return 0, "", ""

        with mock.patch.object(SC, "_runner", no_focus):
            out = SC.action("text_paste")
            out2 = SC.action("find_replace", "", "foo|bar")
        self.assertIn("verify the active window", out)
        self.assertIn("verify the active window", out2)
        self.assertFalse(any(c[1:2] in (["key"], ["type"])
                             for c in self.calls))
        self.calls.clear()
        out = SC.action("find_replace", "", "foo|bar")
        self.assertIn("Best effort", out)

    def test_clipboard_paste_readback(self):
        SC.action("clipboard_remember", "", "hello entry")
        out = SC.action("clipboard_paste_nth", "1")
        self.assertIn("readback verified", out)
        self.assertTrue(any(c[1:2] == ["key"] for c in self.calls))
        # Lying clipboard: set does not stick -> no Ctrl+V.
        def lying(cmd, timeout):
            self.calls.append(list(cmd))
            if cmd[:2] == ["xdotool", "getactivewindow"]:
                return 0, "222\n", ""
            if cmd[0] == "xclip" and cmd[-1] == "-o":
                return 0, "something else", ""
            return OK

        self.calls.clear()
        with mock.patch.object(SC, "_runner", lying):
            out = SC.action("clipboard_paste_nth", "1")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("readback", out)
        self.assertFalse(any(c[1:2] == ["key"] for c in self.calls))
        # Tab entry refused before any command.
        SC.action("clipboard_remember", "", "a\tb")
        self.calls.clear()
        out = SC.action("clipboard_paste_nth", "1")
        self.assertIn("tab", out)
        self.assertEqual(self.calls, [])


# --- rust_hands ------------------------------------------------------------
class RustGuards(unittest.TestCase):
    def test_clipboard_get_python_guarded_not_rust(self):
        with mock.patch.object(RH, "available", return_value=True), \
                mock.patch.object(RH, "_rust") as rust, \
                mock.patch.object(X, "clipboard_get",
                                  return_value="exact  \n"):
            out = RH.action("clipboard_get")
        self.assertEqual(out, "exact  \n")
        rust.assert_not_called()

    def test_click_bounds_and_scroll_dispatch_passthrough(self):
        with mock.patch.object(X, "click",
                               return_value="Clicked") as click:
            RH.action("click_xy", "", "", 500, 300,
                      source="snapshot @e3", bounds=(460, 260, 80, 80))
        click.assert_called_once_with(
            500, 300, source="snapshot @e3", bounds=(460, 260, 80, 80))
        with mock.patch.object(X, "scroll",
                               return_value="Scrolled") as scroll:
            RH.action("scroll", "Settings", "up")
        scroll.assert_called_once_with("up", target="Settings",
                                       window="")


if __name__ == "__main__":
    unittest.main()
