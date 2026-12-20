"""input_hands tests: mocked _runner/_sleep only, no real input sent.
Run: python3 -m unittest tests.test_input_hands (from project root)
or python3 tests/test_input_hands.py"""
import json
import math
import random
import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hands import input_hands as IH  # noqa: E402


class FakeRunner:
    """Routes: list of (prefix_tuple_or_callable, (rc,out,err)).
    Unmatched = absent tool (127). Records (cmd, input_text)."""
    def __init__(self, routes=()):
        self.routes = list(routes)
        self.calls = []

    def __call__(self, cmd, timeout, input_text=None):
        self.calls.append((list(cmd), input_text))
        for match, result in self.routes:
            ok = match(cmd) if callable(match) \
                else list(cmd[:len(match)]) == list(match)
            if ok:
                rc, out, err = result(cmd) if callable(result) else result
                # Chief focus contract: key/type/scroll verify the
                # active window first; a bare OK fake must still
                # answer getactivewindow with a real window id.
                if list(cmd) == ["xdotool", "getactivewindow"] \
                        and rc == 0 and not str(out).strip():
                    out = "12345\n"
                return rc, out, err
        return 127, "", f"{cmd[0]}: command not found"

    @property
    def cmds(self):
        # Input commands only; the getactivewindow focus probe is
        # asserted separately via .calls where it matters.
        return [c for c, _ in self.calls
                if c != ["xdotool", "getactivewindow"]]


OK = (0, "", "")


def xdotool_ok(cmd):
    return cmd[0] == "xdotool"


class Base(unittest.TestCase):
    def setUp(self):
        IH._reset_guards()
        self.sleeps = []
        patcher = mock.patch.object(IH, "_sleep", self.sleeps.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, val in (("_rng", random.Random(1234)),
                          ("_uinput_writable", lambda: False),
                          ("_ydotool_ready", lambda: False)):
            q = mock.patch.object(IH, name, val)
            q.start()
            self.addCleanup(q.stop)
        self.addCleanup(IH._reset_guards)

    def run_action(self, routes, action, target="", text=""):
        fake = FakeRunner(routes)
        with mock.patch.object(IH, "_runner", fake):
            out = IH.action(action, target, text)
        return out, fake


class TestClassification(Base):
    def test_actions_unique_and_complete(self):
        self.assertEqual(len(IH.ACTIONS), len(set(IH.ACTIONS)))
        for a in ("key_combo", "key_down", "key_up", "key_hold",
                  "type_text", "mouse_move", "mouse_move_smooth",
                  "click", "double_click", "right_click",
                  "middle_click", "mouse_down", "mouse_up", "drag",
                  "scroll", "hover", "click_name", "sequence",
                  "focus_window", "active_window", "backend_status"):
            self.assertIn(a, IH.ACTIONS)

    def test_read_only_and_confirm(self):
        self.assertEqual(IH.READ_ONLY,
                         frozenset({"active_window", "backend_status",
                                    "mouse_position",
                                    "window_process_map"}))
        for a in ("sequence", "key_down", "mouse_down", "key_hold"):
            self.assertTrue(IH.needs_confirm(a), a)
            self.assertNotIn(a, IH.READ_ONLY)
        for a in ("click", "type_text", "active_window",
                  "backend_status", "nope"):
            self.assertFalse(IH.needs_confirm(a), a)
        self.assertTrue(IH.needs_confirm(" SEQUENCE "))

    def test_confirm_class_combos(self):
        self.assertTrue(IH.needs_confirm("key_combo", text="Alt+F4"))
        self.assertTrue(IH.needs_confirm("key_combo", text="super+l"))
        self.assertFalse(IH.needs_confirm("key_combo", text="ctrl+s"))
        seq = json.dumps([{"do": "key", "combo": "alt+F4"}])
        self.assertTrue(IH.needs_confirm("sequence", text=seq))


class TestKeyCombo(Base):
    def test_argv_lowercase_normalization(self):
        out, fake = self.run_action(
            [(xdotool_ok, OK)], "key_combo", text="ctrl+s")
        self.assertIn("ctrl+s", out)
        self.assertEqual(fake.cmds, [["xdotool", "keydown",
                                      "--clearmodifiers", "--",
                                      "ctrl+s"],
                                     ["xdotool", "keyup",
                                      "--clearmodifiers", "--",
                                      "ctrl+s"]])

    def test_uppercase_letter_explicit_shift(self):
        # Chief: Ctrl+<capital> lowercases WITHOUT implicit Shift
        # (Ctrl+N must never become Ctrl+Shift+N private window);
        # only a bare capital implies shift, explicit Shift stays.
        _, fake = self.run_action(
            [(xdotool_ok, OK)], "key_combo", text="Ctrl+S")
        self.assertEqual(fake.cmds[0][-1], "ctrl+s")
        IH._reset_guards()
        _, fake = self.run_action(
            [(xdotool_ok, OK)], "key_combo", text="Ctrl+N")
        self.assertEqual(fake.cmds[0][-1], "ctrl+n")
        IH._reset_guards()
        _, fake = self.run_action(
            [(xdotool_ok, OK)], "key_combo", text="ctrl+shift+s")
        self.assertEqual(fake.cmds[0][-1], "ctrl+shift+s")
        IH._reset_guards()
        _, fake = self.run_action(
            [(xdotool_ok, OK)], "key_combo", text="A")
        self.assertEqual(fake.cmds[0][-1], "shift+a")

    def test_named_keys_and_modifiers(self):
        for combo, want in (("Enter", "Return"), ("esc", "Escape"),
                            ("Control+Page_Down", "ctrl+Page_Down"),
                            ("alt+F4", "alt+F4"), ("Super", "super")):
            IH._reset_guards()
            _, fake = self.run_action(
                [(xdotool_ok, OK)], "key_combo", text=combo)
            self.assertEqual(fake.cmds[0][-1], want, combo)

    def test_key_down_up_argv(self):
        _, fake = self.run_action(
            [(xdotool_ok, OK)], "key_down", text="shift")
        self.assertEqual(fake.cmds[0][1], "keydown")
        _, fake = self.run_action(
            [(xdotool_ok, OK)], "key_up", text="shift")
        self.assertEqual(fake.cmds[0][1], "keyup")

    def test_invalid_combos_run_nothing(self):
        for combo in ("", "ctrl+banana", "ctrl++s", "a b",
                      "ctrl+s; rm -rf /", "window title here",
                      "ctrl+ctrl+s", "hyper+meta+alt+ctrl+shift+s"):
            IH._reset_guards()
            out, fake = self.run_action(
                [(xdotool_ok, OK)], "key_combo", text=combo)
            self.assertTrue(out.startswith("ERROR"), (combo, out))
            self.assertEqual(fake.calls, [], combo)

    def test_shutdown_combos_refused(self):
        for combo in ("ctrl+alt+Delete", "Ctrl+Alt+BackSpace",
                      "ctrl+alt+F3", "alt+Sys_Req"):
            IH._reset_guards()
            out, fake = self.run_action(
                [(xdotool_ok, OK)], "key_combo", text=combo)
            self.assertIn("refused", out, combo)
            self.assertEqual(fake.calls, [], combo)


class TestKeyHold(Base):
    def test_hold_and_release_argv_and_cap(self):
        out, fake = self.run_action(
            [(xdotool_ok, OK)], "key_hold", target="99", text="ctrl")
        self.assertIn("Held ctrl for 5s", out)   # capped at 5
        self.assertEqual([c[1] for c in fake.cmds],
                         ["keydown", "keyup"])
        self.assertIn(5.0, self.sleeps)

    def test_release_on_sleep_exception(self):
        def boom(_secs):
            raise RuntimeError("interrupted")
        fake = FakeRunner([(xdotool_ok, OK)])
        with mock.patch.object(IH, "_runner", fake), \
                mock.patch.object(IH, "_sleep", boom):
            out = IH.action("key_hold", "2", "shift")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("released", out)
        self.assertEqual([c[1] for c in fake.cmds],
                         ["keydown", "keyup"])  # finally released

    def test_release_attempted_when_keydown_fails(self):
        out, fake = self.run_action(
            [(("xdotool", "getactivewindow"), (0, "12345\n", "")),
             (xdotool_ok, (1, "", "no display"))],
            "key_hold", target="1", text="ctrl")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual([c[1] for c in fake.cmds],
                         ["keydown", "keyup"])


class TestTypeText(Base):
    def test_ascii_argv_default_and_speed_delay(self):
        out, fake = self.run_action(
            [(xdotool_ok, OK)], "type_text", text="hello world")
        self.assertIn("Typed 11 chars", out)
        self.assertIn("human rhythm", out)
        typed = "".join(c[-1] for c in fake.cmds if c[1] == "type")
        self.assertEqual(typed, "hello world")   # chunks reassemble
        self.assertTrue(all(c[:3] == ["xdotool", "type",
                                      "--clearmodifiers"]
                            for c in fake.cmds))
        IH._reset_guards()
        _, fake = self.run_action(
            [(xdotool_ok, OK)], "type_text", target="50", text="hi")
        delay = int(fake.cmds[0][fake.cmds[0].index("--delay") + 1])
        self.assertTrue(5 <= delay <= 60, delay)  # ~1000/50 humanised

    def test_unicode_urdu_clipboard_paste_and_restore(self):
        urdu = "السلام علیکم"
        clip = {"text": "old clipboard", "sets": []}
        def xclip(cmd, timeout, input_text=None):
            raise AssertionError("use routes below")
        # Stateful clipboard: -i stores stdin, -o reads it back
        # (chief readback-verify before Ctrl+V and after restore).
        class ClipRunner(FakeRunner):
            def __call__(self, cmd, timeout, input_text=None):
                if cmd[0] == "xclip" and "-i" in cmd:
                    self.calls.append((list(cmd), input_text))
                    clip["text"] = input_text
                    clip["sets"].append(input_text)
                    return OK
                if cmd[0] == "xclip" and "-o" in cmd:
                    self.calls.append((list(cmd), input_text))
                    return 0, clip["text"], ""
                return super().__call__(cmd, timeout, input_text)
        fake = ClipRunner([(xdotool_ok, OK)])
        with mock.patch.object(IH, "_runner", fake):
            out = IH.action("type_text", "", urdu)
        self.assertIn("Pasted", out)
        self.assertIn("clipboard restored", out)
        # save -> set(urdu) -> readback -> ctrl+v -> restore(old)
        self.assertEqual(clip["sets"], [urdu, "old clipboard"])
        self.assertIn(["xdotool", "keydown", "--clearmodifiers",
                       "--", "ctrl+v"], fake.cmds)
        self.assertIn(["xdotool", "keyup", "--clearmodifiers",
                       "--", "ctrl+v"], fake.cmds)

    def test_unicode_without_xclip_errors_no_mangled_type(self):
        out, fake = self.run_action(
            [(xdotool_ok, OK)], "type_text", text="اردو")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("install-input", out)
        self.assertFalse(any(c[1:2] == ["type"] for c in fake.cmds))

    def test_secret_typing_refused(self):
        for text, target in (("password=hunter2", ""),
                             ("otp: 123456", ""),
                             ("api_key=abc", ""),
                             ("hunter2", "password field"),
                             ("123456", "OTP")):
            IH._reset_guards()
            out, fake = self.run_action(
                [(xdotool_ok, OK), (("xclip",), OK)],
                "type_text", target=target, text=text)
            self.assertIn("refused", out, (text, target))
            self.assertEqual(fake.calls, [], (text, target))

    def test_ydotool_fallback_when_xdotool_absent(self):
        routes = [(("ydotool",), OK)]
        with mock.patch.object(IH, "_which",
                               lambda n: "/usr/bin/" + n), \
                mock.patch.object(IH, "_ydotool_ready", lambda: True):
            out, fake = self.run_action(routes, "type_text",
                                        text="hello")
        self.assertIn("ydotool", out)
        self.assertEqual(fake.cmds[-1],
                         ["ydotool", "type", "--", "hello"])


class TestMouse(Base):
    def test_click_variants_argv(self):
        cases = (("click", "1"), ("right_click", "3"),
                 ("middle_click", "2"))
        for act, btn in cases:
            IH._reset_guards()
            _, fake = self.run_action(
                [(xdotool_ok, OK)], act, target="500,300",
                text="bounds:490,290,20,20")
            verbs = [c[1] for c in fake.cmds
                     if c[1] != "getmouselocation"]
            self.assertEqual(verbs[-2:], ["mousedown", "mouseup"], act)
            self.assertEqual(fake.cmds[-1][-1], btn, act)
        IH._reset_guards()
        _, fake = self.run_action(
            [(xdotool_ok, OK)], "double_click", target="500,300",
            text="bounds:490,290,20,20")
        verbs = [c[1] for c in fake.cmds
                 if c[1] != "getmouselocation"]
        self.assertEqual(verbs[-4:], ["mousedown", "mouseup",
                                      "mousedown", "mouseup"])
        # Raw coords without bounds proof are refused, nothing sent.
        IH._reset_guards()
        out, fake = self.run_action(
            [(xdotool_ok, OK)], "click", target="500,300")
        self.assertIn("bounds proof", out)
        self.assertEqual(fake.cmds, [])

    def test_coords_validated(self):
        for act, target in (("mouse_move", "10001,5"),
                            ("click", "x,y"),
                            ("drag", "0,0,99999,1"),
                            ("hover", "1"),
                            ("scroll", "down:5@10001,1")):
            IH._reset_guards()
            out, fake = self.run_action(
                [(xdotool_ok, OK)], act, target=target)
            self.assertTrue(out.startswith("ERROR"), (act, target, out))
            self.assertEqual(fake.cmds, [], (act, target))
        # Negative coords = left/top monitor, legitimate (chief).
        IH._reset_guards()
        out, _ = self.run_action([(xdotool_ok, OK)], "mouse_move",
                                 target="-1,5")
        self.assertIn("Mouse at -1,5", out)

    def test_smooth_move_steps_count(self):
        routes = [
            (("xdotool", "getmouselocation"),
             (0, "X=0\nY=0\nSCREEN=0\nWINDOW=1\n", "")),
            (xdotool_ok, OK),
        ]
        out, fake = self.run_action(
            routes, "mouse_move_smooth", target="100,50", text="10")
        self.assertIn("10-step human path", out)
        moves = [c for c in fake.cmds if c[1] == "mousemove"]
        self.assertEqual(len(moves), 10)
        self.assertEqual(moves[-1][-2:], ["100", "50"])  # exact end
        # ease-in: first step shorter than the linear 10,5 step
        self.assertLess(int(moves[0][-2]), 10)

    def test_drag_sequence(self):
        out, fake = self.run_action(
            [(xdotool_ok, OK)], "drag",
            target="0,0,100,100",
            text="4|bounds:-10,-10,20,20;bounds:90,90,20,20")
        self.assertIn("Dragged", out)
        verbs = [c[1] for c in fake.cmds
                 if c[1] != "getmouselocation"]
        self.assertEqual(verbs, ["mousemove", "mousedown",
                                 "mousemove", "mousemove",
                                 "mousemove", "mousemove", "mouseup"])
        self.assertEqual(fake.cmds[-2][-2:], ["100", "100"])

    def test_drag_releases_on_exception(self):
        def boom(_secs):
            raise RuntimeError("stop")
        fake = FakeRunner([(xdotool_ok, OK)])
        with mock.patch.object(IH, "_runner", fake), \
                mock.patch.object(IH, "_sleep", boom):
            out = IH.action(
                "drag", "0,0,100,100",
                "4|bounds:-10,-10,20,20;bounds:90,90,20,20")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.cmds[-1], ["xdotool", "mouseup", "1"])

    def test_scroll_parse(self):
        _, fake = self.run_action(
            [(xdotool_ok, OK)], "scroll", target="down:5@500,300",
            text="bounds:490,290,20,20")
        clicks = [c for c in fake.cmds if c[1] == "click"]
        self.assertEqual(clicks, [["xdotool", "click", "5"]] * 5)
        IH._reset_guards()
        _, fake = self.run_action(
            [(xdotool_ok, OK)], "scroll", target="up")
        clicks = [c for c in fake.cmds if c[1] == "click"]
        self.assertEqual(len(clicks), 5)      # default amount
        self.assertTrue(all(c[-1] == "4" for c in clicks))
        IH._reset_guards()
        out, fake = self.run_action(
            [(xdotool_ok, OK)], "scroll", target="sideways:99")
        self.assertTrue(out.startswith("ERROR"))
        self.assertEqual(fake.calls, [])

    def test_mouse_down_up_and_hover(self):
        _, fake = self.run_action(
            [(xdotool_ok, OK)], "mouse_down", target="10,10",
            text="right|bounds:0,0,20,20")
        self.assertEqual(fake.cmds[-1], ["xdotool", "mousedown", "3"])
        _, fake = self.run_action([(xdotool_ok, OK)], "mouse_up")
        self.assertEqual(fake.cmds, [["xdotool", "mouseup", "1"]])
        out, _ = self.run_action(
            [(xdotool_ok, OK)], "hover", target="10,10", text="99")
        self.assertIn("10s", out)   # hover capped


class TestClickNameAndWindows(Base):
    def test_click_name_delegates_to_x11_hands(self):
        seen = []

        class FakeX11:
            @staticmethod
            def click_by_name(name):
                seen.append(name)
                return f"Clicked '{name}'"
        with mock.patch.object(IH, "_load_x11_hands",
                               lambda: FakeX11):
            out, fake = self.run_action([], "click_name",
                                        target="Save")
        self.assertEqual(out, "Clicked 'Save'")
        self.assertEqual(seen, ["Save"])
        self.assertEqual(fake.calls, [])   # AT-SPI, no coordinates

    def test_click_name_unavailable(self):
        with mock.patch.object(IH, "_load_x11_hands", lambda: None):
            out, _ = self.run_action([], "click_name", target="Save")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("AT-SPI", out)

    def test_active_window_read_only(self):
        routes = [(("xdotool", "getactivewindow", "getwindowname"),
                   (0, "Settings\n", "")),
                  (("xdotool", "getactivewindow"), (0, "12345\n", ""))]
        out, _ = self.run_action(routes, "active_window")
        self.assertIn("12345", out)
        self.assertIn("Settings", out)

    def test_focus_window_exact_title_verified(self):
        routes = [
            (("wmctrl", "-l"),
             (0, "0x03a00007  0 host Settings\n"
                 "0x03a00009  0 host Settings - Advanced\n", "")),
            (("wmctrl", "-i", "-a"), OK),
            (("xdotool", "getactivewindow"),
             (0, f"{0x03a00007}\n", "")),
        ]
        out, fake = self.run_action(routes, "focus_window",
                                    target="Settings")
        self.assertIn("Focused: Settings", out)
        self.assertIn(["wmctrl", "-i", "-a", "0x03a00007"], fake.cmds)

    def test_focus_window_substring_refused(self):
        routes = [(("wmctrl", "-l"),
                   (0, "0x03a00009  0 host Settings - Advanced\n", ""))]
        out, fake = self.run_action(routes, "focus_window",
                                    target="Settings")
        self.assertIn("exact title", out)
        self.assertFalse(any(c[:3] == ["wmctrl", "-i", "-a"]
                             for c in fake.cmds))


class TestSequence(Base):
    def _routes(self, active_ids):
        ids = iter(active_ids)

        def active(cmd):
            return 0, f"{next(ids)}\n", ""
        return [(("xdotool", "getactivewindow"), active),
                (xdotool_ok, OK)]

    def test_sequence_success_focus_verified_each_step(self):
        steps = [{"do": "key", "combo": "ctrl+s"},
                 {"do": "wait", "seconds": 0.1},
                 {"do": "move", "target": "10,10"}]
        # baseline + one check per step
        out, fake = self.run_action(
            self._routes([111, 111, 111, 111]),
            "sequence", text=json.dumps(steps))
        self.assertIn("Sequence complete: 3 steps", out)
        checks = [c for c, _ in fake.calls
                  if c == ["xdotool", "getactivewindow"]]
        self.assertEqual(len(checks), 4)

    def test_sequence_aborts_on_focus_change(self):
        steps = [{"do": "key", "combo": "ctrl+s"},
                 {"do": "type", "text": "hello"}]
        out, fake = self.run_action(
            self._routes([111, 111, 222]),
            "sequence", text=json.dumps(steps))
        self.assertIn("aborted at step 2", out)
        self.assertIn("focus changed", out)
        # the type step never ran
        self.assertFalse(any(c[1:2] == ["type"] for c in fake.cmds))

    def test_sequence_allow_focus_change(self):
        steps = [{"do": "key", "combo": "ctrl+s"},
                 {"do": "type", "text": "hello",
                  "allow_focus_change": True}]
        # baseline, step1 check, step2 check (changed, allowed),
        # re-baseline read after the allowed step
        out, fake = self.run_action(
            self._routes([111, 111, 222, 222]),
            "sequence", text=json.dumps(steps))
        self.assertIn("Sequence complete", out)
        self.assertTrue(any(c[1:2] == ["type"] for c in fake.cmds))

    def test_sequence_validates_all_before_running_any(self):
        steps = [{"do": "key", "combo": "ctrl+s"},
                 {"do": "type", "text": "password=hunter2"}]
        out, fake = self.run_action(
            self._routes([111] * 5),
            "sequence", text=json.dumps(steps))
        self.assertIn("nothing run", out)
        self.assertEqual(fake.calls, [])

    def test_sequence_bad_json_and_dangerous_combo(self):
        out, fake = self.run_action([], "sequence", text="not json")
        self.assertTrue(out.startswith("ERROR"))
        self.assertEqual(fake.calls, [])
        IH._reset_guards()
        steps = [{"do": "key", "combo": "ctrl+alt+Delete"}]
        out, fake = self.run_action(
            [], "sequence", text=json.dumps(steps))
        self.assertIn("nothing run", out)
        self.assertEqual(fake.calls, [])


class TestGuardsAndBackends(Base):
    def test_rate_limit_delays_via_sleep(self):
        times = iter([1000.0, 1000.01])
        fake = FakeRunner([(xdotool_ok, OK)])
        with mock.patch.object(IH, "_runner", fake), \
                mock.patch.object(IH, "_now", lambda: next(times)):
            IH.action("click", "1,1", "bounds:-9,-9,20,20")
            self.sleeps.clear()
            IH.action("click", "2,2", "bounds:-8,-8,20,20")
        self.assertGreaterEqual(len(self.sleeps), 1)
        self.assertAlmostEqual(self.sleeps[0], 0.04, places=6)

    def test_anti_loop_cap(self):
        fake = FakeRunner([(xdotool_ok, OK)])
        with mock.patch.object(IH, "_runner", fake):
            outs = [IH.action("click", "5,5", "bounds:-5,-5,20,20")
                    for _ in range(IH._LOOP_CAP + 1)]
        self.assertTrue(all(o.startswith("🖱️") for o in outs[:-1]))
        self.assertIn("anti-loop", outs[-1])

    def test_backend_status_lists_ladder(self):
        present = {"xdotool": "/usr/bin/xdotool",
                   "xclip": "/usr/bin/xclip",
                   "wmctrl": "/usr/bin/wmctrl"}
        with mock.patch.object(IH, "_which", present.get), \
                mock.patch.object(IH, "_uinput_writable",
                                  lambda: True), \
                mock.patch.object(IH, "_ydotool_ready",
                                  lambda: False), \
                mock.patch.object(IH, "_load_x11_hands",
                                  lambda: object()):
            out, fake = self.run_action([], "backend_status")
        self.assertIn("AT-SPI invoke", out)
        self.assertIn("available", out)
        self.assertIn("/usr/bin/xdotool", out)
        self.assertIn("ydotool", out)
        self.assertIn("NOT installed", out)      # ydotool
        self.assertIn("/dev/uinput writable", out)
        self.assertIn("Active backend (uinput PRIMARY): uinput", out)
        self.assertEqual(fake.calls, [])          # read-only, no cmds

    def test_uinput_create_failure_falls_through_honestly(self):
        # /dev/uinput writable but device creation fails and no
        # other backend: honest ERROR with install hint, no fake.
        def boom():
            raise PermissionError("no uinput")
        with mock.patch.object(IH, "_which", lambda n: None), \
                mock.patch.object(IH, "_uinput_writable",
                                  lambda: True), \
                mock.patch.object(IH, "_uinput_factory", boom):
            out, _ = self.run_action([], "key_combo", text="ctrl+s")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("no input backend", out)
        self.assertIn("install-input", out)

    def test_unknown_action(self):
        out, fake = self.run_action([], "explode")
        self.assertTrue(out.startswith("ERROR"))
        self.assertEqual(fake.calls, [])



class TestHumanMotion(Base):
    def test_bezier_endpoints_and_ease_monotonic(self):
        p = [(0, 0), (30, 40), (70, -20), (100, 50)]
        self.assertEqual(IH._bezier_point(*p, 0.0), (0.0, 0.0))
        self.assertEqual(IH._bezier_point(*p, 1.0), (100.0, 50.0))
        ts = [IH._ease_in_out(i / 20) for i in range(21)]
        self.assertEqual(ts, sorted(ts))          # monotonic
        self.assertEqual((ts[0], ts[-1]), (0.0, 1.0))
        self.assertLess(ts[2], 0.1)               # slow start
        self.assertLess(1 - ts[-3], 0.1)          # slow end

    def test_human_path_exact_end_jitter_bounded(self):
        path = IH._human_path((0, 0), (400, 200),
                              rng=random.Random(7))
        self.assertEqual(path[-1][:2], (400, 200))     # exact
        # jitter+bow bounded: points stay near the straight line
        for x, y, _d in path:
            # distance from line through origin dir (2,1)/sqrt5
            perp = abs(2 * y - x) / math.sqrt(5)
            self.assertLess(perp, 70)
        delays = [d for _x, _y, d in path]
        self.assertTrue(all(d > 0 for d in delays))
        self.assertAlmostEqual(sum(delays),
                               IH._fitts_duration(math.hypot(400, 200)),
                               places=6)

    def test_human_path_progress_monotonic_no_overshoot(self):
        path = IH._human_path((0, 0), (300, 0), steps=30,
                              rng=random.Random(3), overshoot=False)
        xs = [x for x, _y, _d in path]
        self.assertEqual(xs, sorted(xs))          # monotonic x
        self.assertEqual(xs[-1], 300)

    def test_overshoot_bounded_then_corrects(self):
        path = IH._human_path((0, 0), (600, 0), steps=60,
                              rng=random.Random(11), overshoot=True)
        xs = [x for x, _y, _d in path]
        self.assertGreater(max(xs), 600)          # overshoots
        self.assertLessEqual(max(xs), 612)        # bounded 12px
        self.assertEqual(xs[-1], 600)             # corrected exact

    def test_fitts_duration_grows_and_clamps(self):
        self.assertLess(IH._fitts_duration(10),
                        IH._fitts_duration(200))
        self.assertLess(IH._fitts_duration(200),
                        IH._fitts_duration(2000))
        self.assertGreaterEqual(IH._fitts_duration(0), 0.12)
        self.assertLessEqual(IH._fitts_duration(100000), 1.2)
        # smaller target = slower at same distance
        self.assertGreater(IH._fitts_duration(400, 8),
                           IH._fitts_duration(400, 48))

    def test_scroll_inertia_ease_out(self):
        delays = IH._scroll_inertia_delays(10, rng=random.Random(5))
        self.assertEqual(len(delays), 10)
        self.assertLess(sum(delays[:3]), sum(delays[-3:]))
        self.assertLessEqual(sum(delays), 1.2)

    def test_typing_delays_variable_and_pauses(self):
        text = "hello world. Next sentence, please!"
        delays = IH._typing_delays(text, rng=random.Random(9))
        self.assertEqual(len(delays), len(text) - 1)
        self.assertTrue(all(0.008 <= d <= 0.6 for d in delays))
        self.assertGreater(len(set(round(d, 4) for d in delays)), 10)
        dot = text.index(".")
        self.assertGreater(delays[dot], 0.1)      # sentence pause
        fast = IH._typing_delays(text, cps=200,
                                 rng=random.Random(9))
        self.assertLess(sum(fast), sum(delays))


class TestKeyMapping(Base):
    def test_combo_codes(self):
        self.assertEqual(IH._combo_key_codes("ctrl+s"), [29, 31])
        self.assertEqual(IH._combo_key_codes("Return"), [28])
        self.assertEqual(IH._combo_key_codes("alt+F4"), [56, 62])
        self.assertEqual(IH._combo_key_codes("super+l"), [125, 38])
        self.assertEqual(IH._combo_key_codes("shift+a"), [42, 30])
        self.assertIsNone(IH._combo_key_codes("ctrl+banana"))

    def test_char_keys_full_ascii(self):
        for ch in "abcXYZ019 .,;:!?@#$%^&*()_+-=[]{}|/<>~`'\"\\":
            got = IH._char_key(ch)
            self.assertIsNotNone(got, ch)
        self.assertEqual(IH._char_key("A"), (30, True))
        self.assertEqual(IH._char_key("a"), (30, False))
        self.assertEqual(IH._char_key("!"), (2, True))
        self.assertEqual(IH._char_key(" "), (57, False))
        self.assertIsNone(IH._char_key("ا"))     # Urdu -> paste


class FakeUInput:
    """Kernel-boundary mock recording ioctl/write/close."""
    def __init__(self):
        self.ioctls = []
        self.writes = []
        self.closed = []
    def opener(self, path, flags):
        self.path, self.flags = path, flags
        return 99
    def ioctl(self, fd, req, arg=0):
        self.ioctls.append((fd, req, arg))
        return 0
    def write(self, fd, data):
        self.writes.append((fd, bytes(data)))
        return len(data)
    def close(self, fd):
        self.closed.append(fd)
    def device(self, size=(1920, 1080)):
        return IH._UInputDevice(opener=self.opener,
                                ioctl=self.ioctl, write=self.write,
                                close=self.close, size=size,
                                use_evdev=False)
    def events(self):
        return [IH._EVENT_STRUCT.unpack(d)
                for _fd, d in self.writes
                if len(d) == IH._EVENT_STRUCT.size]


class TestUInputDevice(Base):
    def test_struct_packing(self):
        ev = IH._pack_event(1, 30, 1, sec=5, usec=6)
        self.assertEqual(len(ev), IH._EVENT_STRUCT.size)
        self.assertEqual(struct.unpack("llHHi", ev), (5, 6, 1, 30, 1))
        ud = IH._pack_user_dev("Grim Virtual Input", 1920, 1080)
        self.assertEqual(len(ud), IH._USER_DEV_STRUCT.size)
        fields = IH._USER_DEV_STRUCT.unpack(ud)
        self.assertTrue(fields[0].startswith(b"Grim Virtual Input"))
        self.assertEqual(fields[6 + 0], 1919)     # absmax ABS_X
        self.assertEqual(fields[6 + 1], 1079)     # absmax ABS_Y

    def test_device_create_ioctls_and_destroy(self):
        fake = FakeUInput()
        dev = fake.device()
        reqs = [r for _fd, r, _a in fake.ioctls]
        self.assertIn(IH._UI_SET_EVBIT, reqs)
        self.assertIn(IH._UI_SET_KEYBIT, reqs)
        self.assertIn(IH._UI_SET_RELBIT, reqs)
        self.assertIn(IH._UI_SET_ABSBIT, reqs)
        self.assertEqual(reqs[-1], IH._UI_DEV_CREATE)
        keybits = [a for _fd, r, a in fake.ioctls
                   if r == IH._UI_SET_KEYBIT]
        for code in (29, 30, 57, 0x110, 0x111, 0x112):
            self.assertIn(code, keybits)
        dev.close()
        self.assertIn(IH._UI_DEV_DESTROY,
                      [r for _fd, r, _a in fake.ioctls])
        self.assertEqual(fake.closed, [99])

    def test_key_button_move_wheel_events_syn_framed(self):
        fake = FakeUInput()
        dev = fake.device()
        fake.writes.clear()
        dev.key([29, 31], True)                   # ctrl+s down
        dev.key([29, 31], False)
        dev.button(1, True)
        dev.button(1, False)
        dev.move_abs(500, 300)
        dev.wheel("down", 1)
        evs = [(t, c, v) for _s, _u, t, c, v in fake.events()]
        self.assertIn((1, 29, 1), evs)
        self.assertIn((1, 31, 1), evs)
        self.assertIn((1, 31, 0), evs)
        self.assertIn((1, 0x110, 1), evs)
        self.assertIn((1, 0x110, 0), evs)
        self.assertIn((3, 0, 500), evs)           # ABS_X
        self.assertIn((3, 1, 300), evs)           # ABS_Y
        self.assertIn((2, 8, -1), evs)            # REL_WHEEL down
        # every action SYN-framed
        self.assertGreaterEqual(evs.count((0, 0, 0)), 6)
        dev.close()

    def test_move_negative_uses_rel_delta(self):
        fake = FakeUInput()
        dev = fake.device()
        dev.move_abs(100, 100)
        fake.writes.clear()
        dev.move_abs(-50, 100)                     # left monitor
        evs = [(t, c, v) for _s, _u, t, c, v in fake.events()]
        self.assertIn((2, 0, -150), evs)          # REL_X delta
        dev.close()

    def test_uinput_preferred_over_xdotool(self):
        fake = FakeUInput()
        with mock.patch.object(IH, "_uinput_factory",
                               lambda: fake.device()):
            out, runner = self.run_action(
                [(xdotool_ok, OK)], "key_combo", text="ctrl+s")
        self.assertIn("uinput", out)
        # no xdotool key argv (focus probe only)
        self.assertFalse(any(c[1:2] in (["keydown"], ["keyup"])
                             for c in runner.cmds))
        evs = [(t, c, v) for _s, _u, t, c, v in fake.events()]
        self.assertIn((1, 29, 1), evs)

    def test_uinput_failure_falls_back_to_xdotool(self):
        class Broken:
            backend_name = "uinput"
            def key(self, codes, pressed):
                raise OSError("device gone")
            def close(self):
                pass
        with mock.patch.object(IH, "_uinput_factory", Broken):
            out, runner = self.run_action(
                [(xdotool_ok, OK)], "key_combo", text="ctrl+s")
        self.assertIn("xdotool", out)
        self.assertTrue(any(c[1:2] == ["keydown"]
                            for c in runner.cmds))

    def test_ydotool_preferred_over_xdotool_when_daemon_live(self):
        routes = [(("ydotool",), OK), (xdotool_ok, OK)]
        with mock.patch.object(IH, "_ydotool_ready", lambda: True):
            out, runner = self.run_action(routes, "key_combo",
                                          text="ctrl+s")
        self.assertIn("ydotool", out)
        ydo = [c for c in runner.cmds if c[0] == "ydotool"]
        self.assertEqual(ydo[0], ["ydotool", "key", "29:1", "31:1"])
        self.assertEqual(ydo[1], ["ydotool", "key", "31:0", "29:0"])

    def test_backend_status_reports_active(self):
        present = {"xdotool": "/usr/bin/xdotool"}
        with mock.patch.object(IH, "_which", present.get):
            out, _ = self.run_action([], "backend_status")
        self.assertIn("Active backend (uinput PRIMARY): xdotool", out)


if __name__ == "__main__":
    unittest.main()
