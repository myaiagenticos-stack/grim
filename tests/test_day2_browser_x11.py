"""Day-2 regression tests: X11 key/type/scroll/click/clipboard
validation, fuzzy launch. All mocked — no real X11 needed.
Run: python3 -m pytest tests/test_day2_browser_x11.py -q
     python3 -m unittest tests.test_day2_browser_x11
"""
import asyncio
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hands import browser_hands as B
from hands import x11_hands as X

BRAVE_ORIGIN_TITLE = "(1) Chat — MIrzacyberhub - Brave Origin"


def write_desktop(dirpath, filename, name, exec_line, extra=""):
    with open(os.path.join(dirpath, filename), "w") as f:
        f.write(f"[Desktop Entry]\nType=Application\nName={name}\n"
                f"Exec={exec_line}\n{extra}")




class KeyValidationTest(unittest.TestCase):
    def sent_keys(self, combo, window=""):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(list(cmd))
            if cmd[:2] == ["xdotool", "getactivewindow"]:
                return "0x01"
            return ""

        with mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            out = X.press_key(combo, window=window)
        keys = [c[-1] for c in calls if c[:2] == ["xdotool", "key"]]
        return out, keys

    def test_titles_and_spaces_rejected_with_hint(self):
        for bad in ("*Untitled 1 - Mousepad", "Save As",
                    BRAVE_ORIGIN_TITLE, "Ctrl + s", "hello world",
                    "banana", "ctrl+banana", "ctrl++c", ""):
            out, keys = self.sent_keys(bad)
            self.assertTrue(out.startswith("ERROR"), (bad, out))
            self.assertIn("Ctrl+s", out, bad)
            self.assertIn("Enter", out, bad)
            self.assertEqual(keys, [], bad)  # nothing sent

    def test_normalization_ctrl_never_shift(self):
        cases = {"Ctrl+s": "Control_L+s", "Ctrl+T": "Control_L+t",
                 "Ctrl+N": "Control_L+n",  # NEVER Control_L+Shift_L+n
                 "ctrl+n": "Control_L+n",
                 "Ctrl+Shift+T": "Control_L+Shift_L+t",
                 "Control_L+c": "Control_L+c", "Enter": "Return",
                 "Alt+F4": "Alt_L+F4", "Super": "Super_L",
                 "Escape": "Escape", "ctrl-c": "Control_L+c"}
        for combo, want in cases.items():
            out, keys = self.sent_keys(combo)
            self.assertEqual(keys, [want], combo)
            self.assertIn(f"Pressed {combo}", out)
        _out, keys = self.sent_keys("Ctrl+N")
        self.assertNotIn("Shift", keys[0])

    def test_duplicate_modifier_rejected(self):
        out, keys = self.sent_keys("ctrl+control_l+c")
        self.assertTrue(out.startswith("ERROR"))
        self.assertEqual(keys, [])

    def test_key_focuses_target_window_first(self):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(list(cmd))
            if cmd[:2] == ["wmctrl", "-lG"]:
                return f"0x0a 0 0 0 1200 800 host {BRAVE_ORIGIN_TITLE}"
            if cmd[:2] == ["xdotool", "getactivewindow"]:
                return "0x0a"
            return ""

        with mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            out = X.press_key("Ctrl+t", window=BRAVE_ORIGIN_TITLE)
        self.assertIn("Pressed Ctrl+t", out)
        focus_at = calls.index(["wmctrl", "-i", "-a", "0x0a"])
        key_at = [i for i, c in enumerate(calls)
                  if c[:2] == ["xdotool", "key"]][0]
        self.assertLess(focus_at, key_at)


class TypeTextTest(unittest.TestCase):
    def fake_wm(self, active="0x01"):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(list(cmd))
            if cmd[:2] == ["wmctrl", "-lG"]:
                return "0x01 0 0 0 800 600 host notes - Mousepad"
            if cmd[:2] == ["xdotool", "getactivewindow"]:
                return active
            return ""

        return calls, fake_run

    def test_legit_title_like_text_typed_by_default(self):
        calls, fake_run = self.fake_wm()
        logs = []
        with mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X, "_log", logs.append), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            out = X.type_text("Save As", window="Mousepad")
        self.assertIn("Typed 7 chars", out)
        self.assertTrue(any(c[:2] == ["xdotool", "type"] for c in calls))
        # log carries length only, never the content
        self.assertTrue(any("len=7" in line for line in logs))
        self.assertFalse(any("Save As" in line for line in logs))

    def test_guard_title_rejects_snapshot_titles(self):
        calls, fake_run = self.fake_wm()
        with mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            for bad in ("*Untitled 1 - Mousepad", "Save As",
                        BRAVE_ORIGIN_TITLE):
                out = X.type_text(bad, guard_title=True)
                self.assertTrue(out.startswith("ERROR"), bad)
        self.assertFalse(any(c[:2] == ["xdotool", "type"] for c in calls))

    def test_focus_unverified_nothing_typed(self):
        calls, fake_run = self.fake_wm(active="0x99")
        with mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            out = X.type_text("hello", window="Mousepad")
        self.assertTrue(out.startswith("ERROR"))
        self.assertFalse(any(c[:2] == ["xdotool", "type"] for c in calls))


class ScrollTest(unittest.TestCase):
    def fake_wm(self, wheel_error=False):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(list(cmd))
            if cmd[:2] == ["wmctrl", "-lG"]:
                return "0x01 0 100 50 1200 800 host Settings"
            if cmd[:2] == ["xdotool", "getactivewindow"]:
                return "0x01"
            if "getmouselocation" in cmd:
                return "X=700\nY=450"
            if wheel_error and cmd[:2] == ["xdotool", "click"]:
                return "ERROR: xdotool exited 1: boom"
            return ""

        return calls, fake_run

    def test_scroll_settings_window_exists(self):
        # Diary failure: 'scroll Settings' must not fail.
        for args, kwargs, btn, amt in (
                (("Settings",), {}, "5", "5"),
                (("Settings", "down", 5), {}, "5", "5"),
                (("Settings", "up", 3), {}, "4", "3"),
                (("down", 5), {"target": "Settings"}, "5", "5"),
                (("Settings down",), {}, "5", "5")):
            calls, fake_run = self.fake_wm()
            with mock.patch.object(X, "_run", fake_run), \
                    mock.patch.object(X.time, "sleep", lambda *_: None):
                out = X.scroll(*args, **kwargs)
            self.assertTrue(out.startswith("Scrolled"), (args, out))
            self.assertIn("Settings", out)
            self.assertIn(["xdotool", "mousemove", "--sync", "--",
                           "700", "450"], calls)  # window center
            self.assertIn(["xdotool", "click", "--repeat", amt,
                           "--delay", "60", btn], calls)

    def test_scroll_no_target_and_missing_window(self):
        calls, fake_run = self.fake_wm()
        with mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            self.assertEqual(X.scroll("down"), "Scrolled down x5")
            out = X.scroll("NoSuchWindow")
        self.assertTrue(out.startswith("ERROR"))
        self.assertIn("Settings", out)  # lists open windows

    def test_scroll_wheel_failure_page_down_fallback(self):
        calls, fake_run = self.fake_wm(wheel_error=True)
        with mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            out = X.scroll("Settings", "down")
        self.assertIn("Page_Down fallback", out)
        self.assertIn(["xdotool", "key", "--clearmodifiers", "--",
                       "Page_Down"], calls)


class ClickGuardTest(unittest.TestCase):
    def run_click(self, fn, *args, **kwargs):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(list(cmd))
            if "getmouselocation" in cmd:
                return f"X={args[0] if args else 140}\nY={args[1] if len(args) > 1 else 220}"
            return ""

        with mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X, "list_monitors", return_value=[]), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            out = fn(*args, **kwargs)
        clicked = any(c[:2] == ["xdotool", "click"] for c in calls)
        return out, clicked

    def test_descriptive_source_refused(self):
        for src in ("Zorin Appearance window layout area",
                    "Mousepad menu File", "the save button", ""):
            out, clicked = self.run_click(X.click, 500, 300, source=src)
            self.assertTrue(out.startswith("ERROR"), src)
            self.assertIn("desktop_snapshot then click_name", out)
            self.assertFalse(clicked, src)
        out, clicked = self.run_click(
            X.double_click, 500, 300, source="Mousepad menu File")
        self.assertTrue(out.startswith("ERROR"))
        self.assertFalse(clicked)

    def test_snapshot_sources_accepted(self):
        for kwargs in ({"source": "snapshot @e3"},
                       {"ref": "@e3"},
                       {"source": "Mirza said 500,300"},
                       {"source": "snapshot bounds 460,260 80x80"}):
            out, clicked = self.run_click(X.click, 500, 300, **kwargs)
            self.assertTrue(out.startswith("Clicked at 500,300"),
                            (kwargs, out))
            self.assertTrue(clicked)

    def test_bounds_tuple_center(self):
        out, clicked = self.run_click(X.click_xy, bounds=(100, 200, 80, 40))
        self.assertIn("Clicked at 140,220", out)
        self.assertTrue(clicked)
        # x,y disagreeing with bounds center = guessed/stale: refuse
        out, clicked = self.run_click(X.click, 999, 999,
                                      bounds=(100, 200, 80, 40))
        self.assertTrue(out.startswith("ERROR"))
        self.assertFalse(clicked)
        # descriptive string as x: refuse with the correct route
        out, clicked = self.run_click(
            X.click, "Zorin Appearance window layout area", 300,
            source="snapshot @e1")
        self.assertTrue(out.startswith("ERROR"))
        self.assertIn("click_name", out)
        self.assertFalse(clicked)


class ClipboardTest(unittest.TestCase):
    def run_clip(self, text, readback, readback_rc=0):
        logs = []

        def fake_run(cmd, **kwargs):
            if cmd[-1] == "-o":
                return mock.Mock(returncode=readback_rc,
                                 stdout=readback.encode())
            return mock.Mock(returncode=0, stdout=b"")

        with mock.patch.object(X.shutil, "which",
                               return_value="/usr/bin/xclip"), \
                mock.patch.object(X.subprocess, "run", fake_run), \
                mock.patch.object(X, "_log", logs.append):
            out = X.clipboard_set(text)
        return out, logs

    def test_verified_readback(self):
        out, logs = self.run_clip("hello  ", "hello  ")  # exact, unstripped
        self.assertIn("verified by readback", out)
        self.assertFalse(any("hello" in line for line in logs))

    def test_mismatch_and_readback_failure_unverified(self):
        out, _ = self.run_clip("hello", "different")
        self.assertTrue(out.startswith("ERROR"))
        self.assertIn("UNVERIFIED", out)
        out, _ = self.run_clip("hello", "", readback_rc=1)
        self.assertTrue(out.startswith("ERROR"))
        self.assertIn("UNVERIFIED", out)


class FuzzyLaunchTest(unittest.TestCase):
    def make_apps(self, tmp, apps):
        for filename, name, exec_line, extra in apps:
            write_desktop(tmp, filename, name, exec_line, extra)

    def test_download_manager_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make_apps(tmp, [
                ("uget.desktop", "uGet", "uget %U",
                 "GenericName=Download Manager\n"),
                ("abdm.desktop", "AB Download Manager",
                 "ab-download-manager %U", ""),
                ("persepolis.desktop", "Persepolis Download Manager",
                 "persepolis %U", ""),
                ("xdm.desktop", "Xtreme Download Manager", "xdman %U", ""),
                ("vlc.desktop", "VLC media player", "vlc %U", ""),
            ])
            cands = X.find_app_candidates("download manager", dirs=[tmp])
            names = [c["name"] for c in cands]
            for want in ("uGet", "AB Download Manager",
                         "Persepolis Download Manager",
                         "Xtreme Download Manager"):
                self.assertIn(want, names)
            self.assertNotIn("VLC media player", names)
            self.assertTrue(all(c["score"] >= 75 for c in cands[:4]))

    def test_download_manager_ambiguous_lists_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make_apps(tmp, [
                ("abdm.desktop", "AB Download Manager",
                 "ab-download-manager %U", ""),
                ("persepolis.desktop", "Persepolis Download Manager",
                 "persepolis %U", ""),
            ])
            with mock.patch.dict(os.environ,
                                 {"GRIM_DESKTOP_DIRS": tmp}), \
                    mock.patch.object(X.shutil, "which",
                                      return_value=None), \
                    mock.patch.object(X.subprocess, "Popen") as popen:
                out = X.launch_app("download manager")
            self.assertTrue(out.startswith("AMBIGUOUS"), out)
            self.assertIn("AB Download Manager", out)
            self.assertIn("Persepolis Download Manager", out)
            popen.assert_not_called()

    def test_download_manager_single_candidate_launches(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make_apps(tmp, [
                ("uget.desktop", "uGet", "uget %U",
                 "GenericName=Download Manager\n"),
            ])
            proc = mock.Mock()
            proc.poll.return_value = None
            with mock.patch.dict(os.environ,
                                 {"GRIM_DESKTOP_DIRS": tmp}), \
                    mock.patch.object(
                        X.shutil, "which",
                        side_effect=lambda n: "/usr/bin/uget"
                        if n == "uget" else None), \
                    mock.patch.object(X.subprocess, "Popen",
                                      return_value=proc) as popen, \
                    mock.patch.object(X.time, "sleep", lambda *_: None):
                out = X.launch_app("download manager")
            self.assertIn("Launched: uGet", out)
            self.assertEqual(popen.call_args[0][0], ["uget"])

    def test_no_match_error_lists_closest_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make_apps(tmp, [
                ("uget.desktop", "uGet", "uget %U",
                 "GenericName=Download Manager\n"),
            ])
            with mock.patch.dict(os.environ,
                                 {"GRIM_DESKTOP_DIRS": tmp}), \
                    mock.patch.object(X.shutil, "which",
                                      return_value=None):
                out = X.launch_app("download xyz")
            self.assertTrue(out.startswith("ERROR"), out)
            self.assertIn("Closest candidates:", out)
            self.assertIn("uGet", out)

    def test_launch_brave_origin_redirects_grim_browser(self):
        with mock.patch.object(X, "_grim_browser_launcher",
                               return_value="/tmp/grim-browser"), \
                mock.patch.object(X, "_spawn",
                                  return_value="Launched: Grim Browser") as spawn:
            out = X.launch_app("brave origin")
        self.assertIn("Grim Browser", out)
        self.assertIn("Brave not used", out)
        spawn.assert_called_once_with(["/tmp/grim-browser"], "Grim Browser")



class LocalBrowserContractTest(unittest.TestCase):
    def test_no_brave_desktop_fallback(self):
        self.assertFalse(hasattr(B, "brave_path"))
        self.assertFalse(hasattr(B, "desktop_brave_new_tab_or_window"))
        self.assertIn("browser-profile", B.PROFILE)
        self.assertTrue(B.is_sensitive("new_window", "http://10.0.0.1/"))
        out = asyncio.run(B.action("new_tab", "http://10.0.0.1/"))
        self.assertTrue(out.startswith("ERROR"), out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
