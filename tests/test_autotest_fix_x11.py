"""Autotest live-fix regressions: volume backends (pactl -> wpctl
-> amixer), save-as dialog driving, unsaved-dialog Don't Save with
underscore mnemonics. Hermetic: _run/_atspi_elements/click mocked.
Run: PYTHONPATH=. python -m unittest tests.test_autotest_fix_x11 -v"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hands import x11_hands as X


def el(name, role="push button", bx=100, by=100, w=80, h=40,
       active=True, app="Mousepad", states=()):
    return {"role": role, "name": name, "bx": bx, "by": by, "w": w,
            "h": h, "x": bx + w // 2, "y": by + h // 2, "node": None,
            "active": active, "app": app, "states": list(states)}


def no_sleep():
    return mock.patch.object(X.time, "sleep", lambda *_: None)


class VolumeParseTest(unittest.TestCase):
    def test_wpctl_parse(self):
        self.assertEqual(X._parse_wpctl_volume("Volume: 0.65"), 65)
        self.assertEqual(X._parse_wpctl_volume("Volume: 0.65 [MUTED]"), 65)
        self.assertEqual(X._parse_wpctl_volume("Volume: 1.00"), 100)
        self.assertEqual(X._parse_wpctl_volume("Volume: 0.00"), 0)
        self.assertIsNone(X._parse_wpctl_volume("ERROR: wpctl not installed"))
        self.assertIsNone(X._parse_wpctl_volume("garbage"))

    def test_amixer_parse(self):
        out = ("Simple mixer control 'Master',0\n"
                "  Front Left: Playback 42598 [65%] [-11.25dB] [on]\n"
                "  Front Right: Playback 42598 [65%] [-11.25dB] [on]")
        self.assertEqual(X._parse_amixer_volume(out), 65)
        self.assertIsNone(X._parse_amixer_volume("ERROR: amixer failed"))
        self.assertIsNone(X._parse_amixer_volume("no percent here"))


class VolumeBackendTest(unittest.TestCase):
    def test_current_tries_wpctl_then_amixer(self):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            if cmd[0] == "pactl":
                return "ERROR: pactl not installed"
            if cmd[0] == "wpctl":
                return "Volume: 0.65"
            return "ERROR: amixer should not be reached"

        with mock.patch.object(X, "_run", fake_run):
            self.assertEqual(X._current_volume_percent(), 65)
        self.assertIn(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], calls)
        self.assertFalse(any(c[0] == "amixer" for c in calls))

        def fake_run2(cmd, timeout=15):
            if cmd[0] in ("pactl", "wpctl"):
                return f"ERROR: {cmd[0]} unavailable"
            return "Front Left: Playback 42598 [40%] [on]"

        with mock.patch.object(X, "_run", fake_run2):
            self.assertEqual(X._current_volume_percent(), 40)

    def test_pactl_success_never_falls_back(self):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            return "Volume: front-left: 32768 / 50% / -18.06 dB" \
                if "get-sink-volume" in cmd else ""

        with mock.patch.object(X, "_run", fake_run):
            out = X.volume("42")
        self.assertIn("Volume 42%. Now 50%.", out)
        self.assertFalse(any(c[0] in ("wpctl", "amixer") for c in calls))

    def test_wpctl_absolute_set_after_pactl_error(self):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            if cmd[0] == "pactl":
                return "ERROR: pactl exited 1: Connection refused"
            if cmd[:2] == ["wpctl", "get-volume"]:
                return "Volume: 0.42"
            return ""

        with mock.patch.object(X, "_run", fake_run):
            out = X.volume("42")
        self.assertIn(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@",
                       "0.42"], calls)
        self.assertIn("Volume 42% via wpctl. Now 42%.", out)

    def test_wpctl_relative_capped_at_100(self):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            if cmd[0] == "pactl":
                return "ERROR: pactl unavailable"
            if cmd[:2] == ["wpctl", "get-volume"]:
                return "Volume: 0.80"
            return ""

        with mock.patch.object(X, "_run", fake_run):
            out = X.volume("+50%")  # 80 + 50 capped -> +20
        self.assertIn(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@",
                       "20%+"], calls)
        self.assertIn("Volume +20% via wpctl", out)

    def test_amixer_relative_and_mute_fallback(self):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            if cmd[0] in ("pactl", "wpctl"):
                return f"ERROR: {cmd[0]} unavailable"
            if cmd[:2] == ["amixer", "get"]:
                return "Front Left: Playback 32768 [50%] [on]"
            return ""

        with mock.patch.object(X, "_run", fake_run):
            out = X.volume("-5%")
            self.assertIn(["amixer", "set", "Master", "5%-"], calls)
            self.assertIn("via amixer", out)
            X.volume("mute")
            X.volume("unmute")
            X.volume("toggle")
        self.assertIn(["amixer", "set", "Master", "mute"], calls)
        self.assertIn(["amixer", "set", "Master", "unmute"], calls)
        self.assertIn(["amixer", "set", "Master", "toggle"], calls)

    def test_wpctl_mute_sets_1_not_toggle(self):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            if cmd[0] == "pactl":
                return "ERROR: pactl unavailable"
            if cmd[:2] == ["wpctl", "get-volume"]:
                return "Volume: 0.50 [MUTED]"
            return ""

        with mock.patch.object(X, "_run", fake_run):
            X.volume("mute")
            X.volume("unmute")
        self.assertIn(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"],
                      calls)
        self.assertIn(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"],
                      calls)

    def test_all_backends_fail_is_error(self):
        with mock.patch.object(
                X, "_run",
                lambda cmd, timeout=15: f"ERROR: {cmd[0]} unavailable"):
            out = X.volume("50")
            out_mute = X.volume("mute")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("pactl", out)
        self.assertIn("wpctl", out)
        self.assertIn("amixer", out)
        self.assertTrue(out_mute.startswith("ERROR"), out_mute)


class SaveDialogSelectTest(unittest.TestCase):
    def test_entry_save_location_selection(self):
        els = [el("Don't Save", bx=300), el("Save As", bx=400),
               el("_Save", bx=500),
               el("Search", role="entry", bx=100, by=50,
                  states=("focused",)),
               el("Location", role="entry", bx=100, by=80),
               el("Name", role="entry", bx=100, by=120, w=300)]
        entry, save_btn, location = X._select_save_dialog(els)
        self.assertEqual(entry["name"], "Name")
        self.assertEqual(save_btn["name"], "_Save")
        self.assertEqual(location["name"], "Location")

    def test_unnamed_focused_entry_and_file_name_hint(self):
        els = [el("", role="entry", bx=100, by=120, w=300),
               el("", role="text", bx=100, by=160, w=300,
                  states=("focused",)),
               el("Save", bx=500)]
        entry, save_btn, _loc = X._select_save_dialog(els)
        self.assertEqual(entry["by"], 160)  # focused one, not the other
        els = [el("File name", role="text", bx=100, by=120, w=300),
               el("Save", bx=500)]
        entry, _s, _l = X._select_save_dialog(els)
        self.assertEqual(entry["name"], "File name")

    def test_save_needs_bounds_and_exact_name(self):
        els = [el("Don't Save"), el("Save", bx=-1, by=-1, w=0, h=0),
               el("Name", role="entry", w=300)]
        _entry, save_btn, _loc = X._select_save_dialog(els)
        self.assertIsNone(save_btn)

    def test_multiple_save_buttons_active_wins_else_ambiguous(self):
        els = [el("Save", active=False, app="Other"),
               el("Save", bx=300, active=False, app="Mousepad"),
               el("Name", role="entry", w=300)]
        _e, save_btn, _l = X._select_save_dialog(els)
        self.assertIsNone(save_btn)
        els[1]["active"] = True
        _e, save_btn, _l = X._select_save_dialog(els)
        self.assertEqual(save_btn["bx"], 300)


class SaveFileDialogTest(unittest.TestCase):
    def _dialog_els(self, default_dir=None):
        els = [el("Cancel", bx=400), el("_Save", bx=500),
               el("Name", role="entry", bx=100, by=120, w=300, h=30)]
        if default_dir:
            els.append(el(default_dir, role="combo box", bx=100, by=60,
                          w=300, h=30))
        return els

    def test_basename_when_dialog_in_target_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "note.txt")
            els = self._dialog_els(default_dir=tmp)

            def fake_click_by_name(name, require_active=False):
                with open(target, "w") as f:
                    f.write("hello")
                return f"Clicked push button: {name}"

            with mock.patch.object(X, "_atspi_elements",
                                   return_value=els), \
                    mock.patch.object(X, "press_key",
                                      return_value="Pressed") as key, \
                    mock.patch.object(X, "click",
                                      return_value="Clicked at 250,135") as click, \
                    mock.patch.object(X, "type_text",
                                      return_value="Typed 8 chars") as typ, \
                    mock.patch.object(X, "click_by_name",
                                      side_effect=fake_click_by_name) as cbn, \
                    no_sleep():
                out = X.save_file_dialog(target, window="Untitled - Mousepad")
            self.assertIn("Saved via save dialog", out)
            self.assertIn("verified fresh", out)
            key.assert_any_call("Ctrl+Shift+s",
                                window="Untitled - Mousepad")
            key.assert_any_call("Ctrl+a")
            # Entry bounds center 100+300/2, 120+30/2; bounds passed.
            click.assert_called_once_with(
                250, 135, source="atspi:Name", bounds=(100, 120, 300, 30))
            typ.assert_called_once_with("note.txt")  # basename only
            cbn.assert_called_once_with("_Save", require_active=True)

    def test_full_path_and_center_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "note.txt")
            els = self._dialog_els()  # no default dir shown
            click_calls = []

            def fake_click(x, y, source="", bounds=None, **kw):
                click_calls.append((x, y, source, bounds))
                if source == "atspi:_Save":
                    with open(target, "w") as f:
                        f.write("hello")
                return f"Clicked at {x},{y}"

            with mock.patch.object(X, "_atspi_elements",
                                   return_value=els), \
                    mock.patch.object(X, "press_key",
                                      return_value="Pressed"), \
                    mock.patch.object(X, "click",
                                      side_effect=fake_click), \
                    mock.patch.object(X, "type_text",
                                      return_value="Typed") as typ, \
                    mock.patch.object(
                        X, "click_by_name",
                        return_value="No element matching: _Save"), \
                    no_sleep():
                out = X.save_file_dialog(target)
            self.assertIn("Saved via save dialog", out)
            self.assertIn("bounds center", out)
            typ.assert_called_once_with(target)  # full path: dir differs
            # Save bounds center clicked, from bounds (500,100,80,40).
            self.assertIn((540, 120, "atspi:_Save", (500, 100, 80, 40)),
                          click_calls)

    def test_dialog_appears_on_poll(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "note.txt")
            els = self._dialog_els(default_dir=tmp)
            seq = [[], [el("Cancel")], els]

            def fake_click_by_name(name, require_active=False):
                with open(target, "w") as f:
                    f.write("x")
                return "Clicked push button: Save"

            with mock.patch.object(
                    X, "_atspi_elements",
                    side_effect=lambda limit=300: seq.pop(0) if seq else els), \
                    mock.patch.object(X, "press_key",
                                      return_value="Pressed"), \
                    mock.patch.object(X, "click",
                                      return_value="Clicked at 1,1"), \
                    mock.patch.object(X, "type_text",
                                      return_value="Typed"), \
                    mock.patch.object(X, "click_by_name",
                                      side_effect=fake_click_by_name), \
                    no_sleep():
                out = X.save_file_dialog(target, window="Mousepad")
            self.assertIn("Saved via save dialog", out)

    def test_incomplete_dialog_errors_lists_buttons_types_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "note.txt")
            els = [el("Cancel", bx=400), el("Don't Save", bx=500)]
            with mock.patch.object(X, "_atspi_elements",
                                   return_value=els), \
                    mock.patch.object(X, "press_key",
                                      return_value="Pressed"), \
                    mock.patch.object(X, "click") as click, \
                    mock.patch.object(X, "type_text") as typ, \
                    no_sleep():
                out = X.save_file_dialog(target, window="Mousepad")
            self.assertTrue(out.startswith("ERROR"), out)
            self.assertIn("Visible buttons: Cancel, Don't Save", out)
            click.assert_not_called()
            typ.assert_not_called()
            self.assertFalse(os.path.exists(target))

    def test_unverified_save_is_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "note.txt")
            els = self._dialog_els(default_dir=tmp)
            with mock.patch.object(X, "_atspi_elements",
                                   return_value=els), \
                    mock.patch.object(X, "press_key",
                                      return_value="Pressed"), \
                    mock.patch.object(X, "click",
                                      return_value="Clicked at 1,1"), \
                    mock.patch.object(X, "type_text",
                                      return_value="Typed"), \
                    mock.patch.object(
                        X, "click_by_name",
                        return_value="Clicked push button: _Save"), \
                    no_sleep():
                out = X.save_file_dialog(target)
            self.assertTrue(out.startswith("ERROR"), out)
            self.assertIn("save NOT verified", out)


class DontSaveDialogTest(unittest.TestCase):
    def test_underscore_mnemonic_normalization(self):
        self.assertEqual(X._norm_element_name("_Don't Save"), "don't save")
        self.assertEqual(X._norm_element_name("Don't _Save"), "don't save")
        self.assertEqual(X._norm_element_name("_Save"), "save")
        els = [el("_Don't Save"), el("Cancel", bx=300)]
        matches, kind = X._element_matches("Don't Save", els)
        self.assertEqual([e["name"] for e in matches], ["_Don't Save"])
        self.assertEqual(kind, "exact")
        # ...and plain Save still never matches Don't Save.
        matches, _kind = X._element_matches("Save", els)
        self.assertEqual(matches, [])

    def test_click_by_name_underscore_dont_save_center(self):
        els = [el("_Don't Save", bx=200, by=300), el("Cancel", bx=400)]
        seq = [els, []]  # dialog gone after click = post-change
        with mock.patch.object(
                X, "_atspi_elements",
                side_effect=lambda limit=300: seq.pop(0) if seq else []), \
                mock.patch.object(X, "click",
                                  return_value="Clicked at 240,320") as click, \
                mock.patch.object(X, "list_monitors", return_value=[]), \
                mock.patch.object(X, "active_window",
                                  return_value="0x01 Mousepad"), \
                no_sleep():
            out = X.click_by_name("Don't Save", require_active=True)
        self.assertIn("Clicked push button: _Don't Save", out)
        click.assert_called_once_with(
            240, 320, source="atspi:_Don't Save",
            bounds=(200, 300, 80, 40))

    def test_handle_polls_then_require_active_then_bounds(self):
        seq = [[el("Cancel")], [el("_Don't Save")]]
        calls = []

        def fake_click_by_name(name, require_active=False):
            calls.append((name, require_active))
            return "No element matching: _Don't Save"

        with mock.patch.object(
                X, "_atspi_elements",
                side_effect=lambda limit=300: seq.pop(0) if seq else []), \
                mock.patch.object(X, "click_by_name",
                                  side_effect=fake_click_by_name), \
                mock.patch.object(X, "click",
                                  return_value="Clicked at 140,120") as click, \
                mock.patch.object(X, "list_monitors", return_value=[]), \
                no_sleep():
            out = X._handle_save_dialog(
                {"id": "0x01", "title": "Untitled - Mousepad"})
        self.assertEqual(out, "Don't Save")
        # Chief contract: require_active ONLY (never a background-
        # scoped second attempt); fallback is the bounds centre.
        self.assertEqual(calls, [("_Don't Save", True)])
        click.assert_called_once_with(
            140, 120, source="atspi:_Don't Save",
            bounds=(100, 100, 80, 40))

    def test_handle_center_fallback(self):
        els = [el("_Don't Save", bx=200, by=300)]
        with mock.patch.object(X, "_atspi_elements", return_value=els), \
                mock.patch.object(X, "click_by_name",
                                  return_value="No element matching"), \
                mock.patch.object(X, "click",
                                  return_value="Clicked at 240,320") as click, \
                mock.patch.object(X, "list_monitors", return_value=[]), \
                no_sleep():
            out = X._handle_save_dialog(
                {"id": "0x01", "title": "Untitled - Mousepad"})
        self.assertEqual(out, "Don't Save")
        click.assert_called_once_with(
            240, 320, source="atspi:_Don't Save",
            bounds=(200, 300, 80, 40))

    def test_handle_app_match_and_ambiguous_background(self):
        win = {"id": "0x01", "title": "notes.txt - Mousepad"}
        els = [el("Don't Save", active=False, app="Other"),
               el("_Don't Save", bx=300, active=False, app="Mousepad")]
        cand = X._save_dialog_button(els, win)
        self.assertEqual(cand["app"], "Mousepad")
        # No active/app match + several candidates: never guess.
        els = [el("Don't Save", active=False, app="Other"),
               el("Discard", bx=300, active=False, app="Elsewhere")]
        self.assertIsNone(X._save_dialog_button(els, win))
        with mock.patch.object(X, "_atspi_elements", return_value=els), \
                mock.patch.object(X, "click_by_name") as cbn, \
                no_sleep():
            out = X._handle_save_dialog(win)
        self.assertEqual(out, "")
        cbn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
