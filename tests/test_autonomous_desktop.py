"""Autonomous desktop fix (2026-12-19): menu open on Zorin
(ShowApplications / Activities / Super hold uinput+xdotool /
ArcMenu+Zorin-menu extension probe / AT-SPI Show Apps bounds,
snapshot-change verified, honest methods list), Settings panel
map + direct panel + sidebar-click fallback, and save/click
ladders (AT-SPI dialog bounds, click state-change verify,
Ctrl+S / Ctrl+Shift+S / Alt+F4 / Don't Save).

Mocked runners/elements only -- no real desktop, no installs.
Run: python3 -m unittest tests.test_autonomous_desktop"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hands import input_hands as IH  # noqa: E402
from hands import small_controls as SC  # noqa: E402
from hands import system_hands as S  # noqa: E402
from hands import x11_hands as X  # noqa: E402

NO_SLEEP = lambda _s: None  # noqa: E731


def el(name, role="push button", app="gnome-shell", states=(),
       bx=10, by=900, w=48, h=48, active=False):
    return {"name": name, "role": role, "app": app,
            "states": list(states), "bx": bx, "by": by,
            "w": w, "h": h, "active": active, "node": None}


DOCK = [el("Show Applications"), el("Activities", bx=10, by=10)]
OPEN = DOCK + [el("Type to search", role="entry", bx=700, by=60,
                  w=400, h=40)]


def menu(runner, snapshots, click_fn=None, super_fn=None):
    seq = {"i": 0}

    def elements():
        i = min(seq["i"], len(snapshots) - 1)
        seq["i"] += 1
        return snapshots[i]

    return X.open_menu(runner=runner, elements_fn=elements,
                       windows_fn=lambda: [], click_fn=click_fn,
                       sleep_fn=NO_SLEEP, super_fn=super_fn)


class TestOpenMenuRobust(unittest.TestCase):
    def test_extension_probe_picks_zorin_button(self):
        calls = []

        def runner(cmd):
            calls.append(list(cmd))
            joined = " ".join(cmd)
            if "GetExtensionInfo" in joined:
                if "zorin-menu@zorinos.com" in joined:
                    return ("({'enabled': <true>, 'state': <1>, "
                            "'name': <'Zorin Menu'>},)")
                return "ERROR: gdbus exited 1: unknown extension"
            return "ERROR: gdbus exited 1" if cmd[0] == "gdbus" \
                else "ERROR: xdotool exited 1"

        dock = [el("Show Applications"),
                el("Zorin Menu", bx=60, by=900)]
        opened = dock + [el("Search", role="entry", bx=100, by=700,
                            w=300, h=36)]
        clicks = []

        def click_fn(cx, cy, btn):
            clicks.append((cx, cy, btn["name"]))
            return "Clicked"

        # before, pre-click, after-click (gdbus/super failures and
        # the probe take no snapshot)
        out = menu(runner, [dock, dock, opened], click_fn=click_fn)
        self.assertIn("opened via Show Apps button 'Zorin Menu'",
                      out)
        # Enabled extension's button preferred over Show Apps.
        self.assertEqual(clicks, [(84, 924, "Zorin Menu")])
        probes = [c for c in calls if "GetExtensionInfo" in c[-2]
                  or "GetExtensionInfo" in " ".join(c)]
        self.assertEqual(len(probes), 2)
        self.assertTrue(any("zorin-menu@zorinos.com" in c
                            for c in probes))
        self.assertTrue(any("arcmenu@arcmenu.com" in c
                            for c in probes))

    def test_super_fn_uinput_path_and_honest_failure_list(self):
        def runner(cmd):
            return "ERROR: gdbus exited 1: no such method"

        held = []

        def super_fn(secs):
            held.append(secs)
            return "⌨️ Held Super_L for 0.15s (released, uinput)"

        out = menu(runner, [DOCK, OPEN], super_fn=super_fn)
        self.assertIn("opened via held Super key", out)
        self.assertEqual(held, [0.15])

        # Nothing opens: every method named, nothing claimed.
        out = menu(runner, [DOCK], click_fn=lambda *a: "Clicked",
                   super_fn=lambda s: "ERROR: no input backend")
        self.assertTrue(out.startswith("ERROR:"), out)
        for label in ("ShowApplications", "OverviewActive",
                      "Super_L hold", "zorin-menu@zorinos.com",
                      "arcmenu@arcmenu.com",
                      "export no D-Bus toggle",
                      "Show Apps AT-SPI click"):
            self.assertIn(label, out)

    def test_snapshot_change_without_marker_not_success(self):
        changed = DOCK + [el("12:00", bx=900, by=10)]  # clock only
        out = menu(lambda cmd: "" if cmd[0] == "xdotool"
                   else "ERROR: gdbus exited 1",
                   [DOCK, changed, DOCK, DOCK],
                   click_fn=lambda *a: "Clicked")
        self.assertTrue(out.startswith("ERROR:"), out)
        self.assertIn("snapshot changed but no menu marker", out)
        self.assertIn("not claimed open", out)

    def test_hold_super_key_uinput_and_xdotool_keysym(self):
        events = []

        class Dev:
            backend_name = "uinput"

            def key(self, codes, pressed):
                events.append((list(codes), pressed))

        with mock.patch.object(IH, "_get_uinput",
                               return_value=Dev()), \
                mock.patch.object(IH, "_sleep", NO_SLEEP):
            out = IH.hold_super_key(0.15)
        self.assertIn("Held Super_L", out)
        self.assertIn("uinput", out)
        self.assertEqual(events, [([125], True), ([125], False)])

        # xdotool rung sends the real keysym Super_L, not 'super'.
        cmds = []

        def fake_run(cmd, timeout=15, input_text=None):
            cmds.append(list(cmd))
            return 0, "", ""

        with mock.patch.object(IH, "_get_uinput", return_value=None), \
                mock.patch.object(IH, "_ydotool_ready",
                                  return_value=False), \
                mock.patch.object(IH, "_backend_pref",
                                  return_value="xdotool"), \
                mock.patch.object(IH, "_runner", fake_run), \
                mock.patch.object(IH, "_sleep", NO_SLEEP):
            out = IH.hold_super_key(0.15)
        self.assertIn("xdotool", out)
        self.assertEqual(cmds[0][-1], "Super_L")
        self.assertEqual(cmds[1][-1], "Super_L")


class TestSettingsPanels(unittest.TestCase):
    REQUIRED = ("multitasking", "about", "power", "sound",
                "display", "wifi", "bluetooth", "appearance",
                "notifications", "accessibility", "users",
                "system")

    def test_map_complete_with_sidebar_labels(self):
        for panel in self.REQUIRED:
            self.assertIn(panel, S.SETTINGS_PANELS)
            candidates, labels = S.SETTINGS_PANELS[panel]
            self.assertTrue(candidates, panel)
            self.assertTrue(labels, panel)

    def _open(self, panel, available, snapshots, sidebar=None):
        popens = []
        seq = {"i": 0}

        def elements():
            i = min(seq["i"], len(snapshots) - 1)
            seq["i"] += 1
            return snapshots[i]

        out = S.open_settings(
            panel,
            popen_fn=lambda cmd, **kw: popens.append(list(cmd)),
            run_fn=lambda cmd: "\n".join(sorted(available)),
            sidebar_fn=sidebar or (lambda labels:
                                   "ERROR: sidebar not called"),
            state_fn=X.settings_sidebar_state,
            elements_fn=elements,
            windows_fn=lambda: [{"title": "Settings"}],
            sleep_fn=NO_SLEEP,
            which_fn=lambda t: None if t == "zorin-appearance"
            else "/usr/bin/" + t)
        return out, popens

    def test_direct_panel_verified_selected(self):
        rows = [el("Power", role="list item", app="Settings",
                   states=("selected",), bx=10, by=300, w=200, h=36,
                   active=True)]
        out, popens = self._open(
            "power", {"power", "sound", "display"}, [rows])
        self.assertEqual(popens, [["gnome-control-center", "power"]])
        self.assertIn("verified: sidebar 'Power' selected", out)

    def test_version_candidates_about_users_datetime_region(self):
        # Newer GNOME: system/datetime/region ids.
        avail = {"system", "datetime", "region", "wifi",
                 "multitasking", "universal-access"}
        for panel, want in (("about", "system"),
                            ("users", "system"),
                            ("date-time", "datetime"),
                            ("region", "region"),
                            ("accessibility", "universal-access")):
            rows = [el(S.SETTINGS_PANELS[panel][1][-1],
                       role="list item", app="Settings",
                       states=("selected",), bx=10, by=300, w=200,
                       h=36, active=True)]
            out, popens = self._open(panel, avail, [rows])
            self.assertEqual(
                popens, [["gnome-control-center", want]],
                (panel, out))
        # Older GNOME: about/user-accounts ids win when present.
        avail = {"about", "user-accounts"}
        rows = [el("About", role="list item", app="Settings",
                   states=("selected",), bx=10, by=300, w=200, h=36,
                   active=True)]
        _out, popens = self._open("about", avail, [rows])
        self.assertEqual(popens, [["gnome-control-center", "about"]])

    def test_sidebar_fallback_clicks_bounds_by_name(self):
        rows = [el("Sound", role="list item", app="Settings",
                   bx=10, by=200, w=200, h=36, active=True),
                el("Power", role="list item", app="Settings",
                   states=("selected",), bx=10, by=300, w=200, h=36,
                   active=True)]
        clicked = []

        def sidebar(labels):
            return X.click_settings_sidebar(
                labels,
                elements_fn=lambda: rows if not clicked else [
                    dict(rows[0], states=["selected"]), rows[1]],
                click_fn=lambda cx, cy, row: clicked.append(
                    (cx, cy, row["name"])) or "Clicked",
                sleep_fn=NO_SLEEP)

        out, popens = self._open("sound", {"sound", "power"},
                                 [rows], sidebar=sidebar)
        self.assertEqual(popens, [["gnome-control-center", "sound"]])
        self.assertEqual(clicked, [(110, 218, "Sound")])
        self.assertIn("sidebar fallback", out)
        self.assertIn("verified: 'Sound' selected", out)

    def test_unverified_and_not_a_panel_are_honest(self):
        popens = []
        out = S.open_settings(
            "wifi",
            popen_fn=lambda cmd, **kw: popens.append(list(cmd)),
            run_fn=lambda cmd: "wifi\nnetwork",
            state_fn=X.settings_sidebar_state,
            sidebar_fn=lambda labels: "ERROR: no row",
            elements_fn=lambda: [],
            windows_fn=lambda: [],
            sleep_fn=NO_SLEEP,
            which_fn=lambda t: "/usr/bin/" + t)
        self.assertEqual(popens, [["gnome-control-center", "wifi"]])
        self.assertIn("UNVERIFIED", out)
        self.assertNotIn("verified:", out)

        popens = []
        out = S.open_settings(
            "software",
            popen_fn=lambda cmd, **kw: popens.append(list(cmd)),
            run_fn=lambda cmd: "wifi\npower",
            sleep_fn=NO_SLEEP,
            which_fn=lambda t: "/usr/bin/" + t)
        self.assertTrue(out.startswith("ERROR:"), out)
        self.assertIn("not a panel", out)
        self.assertEqual(popens, [])  # nothing fake-launched

        out = S.open_settings("banana",
                              which_fn=lambda t: "/usr/bin/" + t)
        self.assertTrue(out.startswith("ERROR:"), out)
        self.assertIn("multitasking", out)

    def test_sidebar_row_other_app_never_clicked(self):
        rows = [el("Sound", role="list item", app="OtherApp",
                   bx=10, by=200, w=200, h=36, active=False)]
        out = X.click_settings_sidebar(
            ("Sound",), elements_fn=lambda: rows,
            click_fn=lambda *a: "Clicked", sleep_fn=NO_SLEEP)
        self.assertTrue(out.startswith("ERROR:"), out)
        self.assertIn("click NOT sent", out)


class TestSaveClickLadders(unittest.TestCase):
    def test_click_bounds_jitter_is_not_state_change(self):
        before = [el("Save", app="Editor", bx=100, by=200, w=80,
                     h=40, active=True)]
        jitter = [dict(before[0], bx=101)]  # bounds only
        seq = [before, jitter]
        with mock.patch.object(
                X, "_atspi_elements",
                side_effect=lambda limit=300: seq.pop(0)), \
                mock.patch.object(X, "click",
                                  return_value="Clicked at 140,220"), \
                mock.patch.object(X, "list_monitors",
                                  return_value=[]), \
                mock.patch.object(X, "active_window",
                                  return_value="0x01 Editor"), \
                mock.patch.object(X.time, "sleep", NO_SLEEP):
            out = X.click_by_name("Save", require_active=True)
        self.assertTrue(out.startswith("ERROR:"), out)
        self.assertIn("NO post-click change", out)

    def test_click_state_change_verified(self):
        before = [el("Wi-Fi", role="toggle button", app="Settings",
                     bx=100, by=200, w=80, h=40, active=True)]
        after = [dict(before[0], states=["checked"])]
        seq = [before, after]
        with mock.patch.object(
                X, "_atspi_elements",
                side_effect=lambda limit=300: seq.pop(0)), \
                mock.patch.object(X, "click",
                                  return_value="Clicked at 140,220"), \
                mock.patch.object(X, "list_monitors",
                                  return_value=[]), \
                mock.patch.object(X, "active_window",
                                  return_value="0x01 Settings"), \
                mock.patch.object(X.time, "sleep", NO_SLEEP):
            out = X.click_by_name("Wi-Fi", require_active=True)
        self.assertIn("Clicked toggle button: Wi-Fi", out)
        self.assertIn("state changed", out)

    def test_save_ctrl_s_verified_on_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "note.txt")
            Path(target).write_text("old")
            presses = []

            def press(combo, window=""):
                presses.append(combo)
                Path(target).write_text("new content")
                return f"Pressed {combo}"

            out = X.save_document(
                target, window="note.txt - Mousepad",
                elements_fn=lambda: [], press_fn=press,
                sleep_fn=NO_SLEEP)
            self.assertIn("Saved via Ctrl+S", out)
            self.assertIn("verified fresh", out)
            self.assertEqual(presses, ["Ctrl+s"])

    def test_save_dialog_needs_path_then_save_as_ladder(self):
        entry = el("Name", role="entry", app="Mousepad", bx=100,
                   by=120, w=300, h=30, active=True)
        save = el("Save", app="Mousepad", bx=500, by=120, w=80,
                  h=40, active=True)
        out = X.save_document(
            "", elements_fn=lambda: [entry, save],
            press_fn=lambda combo, window="": f"Pressed {combo}",
            sleep_fn=NO_SLEEP)
        self.assertTrue(out.startswith("UNVERIFIED:"), out)
        self.assertIn("Save-As dialog", out)

        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "note.txt")
            dialogs = []

            def dialog(path, window=""):
                dialogs.append(path)
                Path(path).write_text("x")
                return f"Saved via save dialog: {path}"

            # Ctrl+S finds no dialog/file, then Ctrl+Shift+S rung.
            out = X.save_document(
                target, elements_fn=lambda: [],
                press_fn=lambda combo, window="": f"Pressed {combo}",
                dialog_fn=dialog, sleep_fn=NO_SLEEP)
            self.assertIn("Saved via save dialog", out)
            self.assertEqual(dialogs, [target])

    def test_save_atspi_button_and_dont_save_never_matches(self):
        save = el("_Save", app="Editor", bx=100, by=100, w=80,
                  h=40, active=True)
        dont = el("Don't Save", app="Editor", bx=300, by=100, w=80,
                  h=40, active=True)
        clicked = []
        out = X.save_document(
            "", elements_fn=lambda: [save, dont],
            press_fn=lambda combo, window="": "ERROR: no key",
            click_name_fn=lambda name, require_active=False:
                clicked.append(name) or f"Clicked push button: {name}",
            sleep_fn=NO_SLEEP)
        self.assertIn("Saved via AT-SPI Save button", out)
        self.assertEqual(clicked, ["_Save"])

    def test_close_without_saving_alt_f4_dont_save_verified(self):
        win = {"id": "0x01", "title": "Untitled - Mousepad",
               "x": 0, "y": 0, "w": 800, "h": 600}
        state = {"open": True}
        presses = []

        def handle(w):
            state["open"] = False
            return "Don't Save"

        out = X.close_without_saving(
            "Mousepad", windows_fn=lambda: [win],
            press_fn=lambda combo, window="":
                presses.append(combo) or f"Pressed {combo}",
            handle_fn=handle,
            still_open_fn=lambda wid: state["open"],
            focus_fn=lambda w: True, sleep_fn=NO_SLEEP)
        self.assertIn("Closed without saving", out)
        self.assertIn("via Don't Save", out)
        self.assertIn("verified: gone", out)
        self.assertEqual(presses, ["Alt+F4"])

        # Focus unverified: Alt+F4 must NOT be sent.
        presses.clear()
        out = X.close_without_saving(
            "Mousepad", windows_fn=lambda: [win],
            press_fn=lambda combo, window="":
                presses.append(combo) or "Pressed",
            handle_fn=handle, still_open_fn=lambda wid: True,
            focus_fn=lambda w: False, sleep_fn=NO_SLEEP)
        self.assertTrue(out.startswith("ERROR:"), out)
        self.assertEqual(presses, [])

    def test_small_controls_save_shortcuts_honest(self):
        self.assertTrue(SC.needs_confirm("window_close_alt_f4"))
        for action, key in (("text_save", "ctrl+s"),
                            ("text_save_as", "ctrl+shift+s"),
                            ("window_close_alt_f4", "alt+F4")):
            cmds = []

            def fake_runner(cmd, timeout):
                cmds.append(list(cmd))
                if "getactivewindow" in cmd:
                    return 0, "12345", ""
                return 0, "", ""

            with mock.patch.object(SC, "_runner", fake_runner):
                out = SC.action(action)
            self.assertFalse(out.startswith("ERROR"), (action, out))
            self.assertIn(["xdotool", "key", "--clearmodifiers", key],
                          cmds)
            if action == "text_save":
                self.assertIn("UNVERIFIED", out)
            if action == "window_close_alt_f4":
                self.assertIn("Don't Save", out)


if __name__ == "__main__":
    unittest.main()
