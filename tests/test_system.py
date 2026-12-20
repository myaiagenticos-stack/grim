"""FIX ROUND D regressions: system_hands + extras (mocked, no real
gsettings/nmcli/bluetooth/ffmpeg touched). Run with venv python."""
import datetime
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import deps  # noqa: E402
from hands import extras, system_hands as S  # noqa: E402


class TestBrightness(unittest.TestCase):
    def test_relative_parse_down_up(self):
        self.assertEqual(S._parse_brightness_target("down 20"), ("rel", -20))
        self.assertEqual(S._parse_brightness_target("up"), ("rel", 10))
        self.assertEqual(S._parse_brightness_target("dim by 15%"), ("rel", -15))
        self.assertEqual(S._parse_brightness_target("-5"), ("rel", -5))
        self.assertEqual(S._parse_brightness_target("+5"), ("rel", 5))
        self.assertEqual(S._parse_brightness_target("75%"), ("abs", 75))
        self.assertIsNone(S._parse_brightness_target(""))
        self.assertEqual(S._parse_brightness_target("banana")[0], "error")

    def test_relative_down_applies_to_current(self):
        with mock.patch.object(S, "_read_backlight",
                               side_effect=[("intel", 500, 1000),
                                            ("intel", 500, 1000),
                                            ("intel", 300, 1000)]), \
             mock.patch.object(S.shutil, "which", return_value="/usr/bin/gdbus"), \
             mock.patch.object(S.subprocess, "run",
                               return_value=mock.Mock(returncode=0)) as run:
            out = S.action("brightness", "down 20")
        self.assertIn("30%", out)
        self.assertEqual(run.call_args[0][0][-1], "300")

    def test_clamp_documented_in_result(self):
        with mock.patch.object(S, "_read_backlight",
                               return_value=("intel", 1000, 1000)), \
             mock.patch.object(S.shutil, "which", return_value="/usr/bin/gdbus"), \
             mock.patch.object(S.subprocess, "run",
                               return_value=mock.Mock(returncode=0)):
            out = S._set_brightness(150)
        self.assertIn("100%", out)
        self.assertIn("clamped", out)
        self.assertIn("5-100", S._set_brightness.__doc__)

    def test_readback_mismatch_is_error_not_success(self):
        # logind accepts, sysfs never changes, brightnessctl also lies
        with mock.patch.object(S, "_read_backlight",
                               return_value=("intel", 500, 1000)), \
             mock.patch.object(S.shutil, "which", return_value="/usr/bin/gdbus"), \
             mock.patch.object(S.subprocess, "run",
                               return_value=mock.Mock(returncode=0)), \
             mock.patch.object(S, "_run", return_value="") as run:
            out = S._set_brightness(75)
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("did not stick", out)
        run.assert_not_called()  # no unverified second path papering over


class TestVerifyAfterWrite(unittest.TestCase):
    def _gsettings(self, store, fail_keys=()):
        def fake_run(cmd, timeout=15):
            if cmd[:2] == ["gsettings", "set"]:
                if cmd[3] in fail_keys:
                    return "ERROR: schema missing"
                store[(cmd[2], cmd[3])] = cmd[4]
                return ""
            if cmd[:2] == ["gsettings", "get"]:
                return "'" + store.get((cmd[2], cmd[3]), "") + "'"
            return ""
        return fake_run

    def test_wallpaper_second_gset_failure(self):
        store = {}
        with tempfile.TemporaryDirectory() as td:
            pic = Path(td) / "w.jpg"; pic.write_bytes(b"x")
            with mock.patch.object(S, "_run",
                                   side_effect=self._gsettings(
                                       store, fail_keys=("picture-uri-dark",))):
                out = S.action("wallpaper_set", str(pic))
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("dark", out)

    def test_wallpaper_both_verified(self):
        store = {}
        with tempfile.TemporaryDirectory() as td:
            pic = Path(td) / "w.jpg"; pic.write_bytes(b"x")
            with mock.patch.object(S, "_run",
                                   side_effect=self._gsettings(store)):
                out = S.action("wallpaper_set", str(pic))
        self.assertIn("Wallpaper set", out)
        self.assertEqual(len(store), 2)

    def test_gset_verify_mismatch(self):
        store = {}
        def lying(cmd, timeout=15):
            if cmd[:2] == ["gsettings", "get"]:
                return "'prefer-light'"
            return ""
        with mock.patch.object(S, "_run", side_effect=lying):
            out = S.action("theme", "dark")
        self.assertTrue(out.startswith("ERROR"), out)

    def test_power_wifi_bluetooth_invalid_is_error_not_status(self):
        with mock.patch.object(S, "_run") as run:
            for a in ("power_mode", "wifi", "bluetooth"):
                out = S.action(a, "banana")
                self.assertTrue(out.startswith("ERROR"), (a, out))
            run.assert_not_called()

    def test_bluetooth_failed_text_is_error(self):
        with mock.patch.object(S, "_run",
                               return_value="Failed to set power on: "
                                            "org.bluez.Error.Failed"):
            out = S.action("bluetooth", "on")
        self.assertTrue(out.startswith("ERROR"), out)

    def test_wifi_verify_mismatch(self):
        def fake(cmd, timeout=15):
            return "disabled" if "general" in cmd else ""
        with mock.patch.object(S, "_run", side_effect=fake):
            out = S.action("wifi", "on")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("did not stick", out)

    def test_power_verify_ok(self):
        def fake(cmd, timeout=15):
            return "balanced" if cmd[-1] == "get" else ""
        with mock.patch.object(S, "_run", side_effect=fake):
            out = S.action("power_mode", "balanced")
        self.assertIn("verified", out)


class TestWallpaperListStable(unittest.TestCase):
    def test_sort_stable_dedupe(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            for name in ("b.jpg", "A.png", "a.jpg", "C.JPG", "x.txt"):
                (d / name).write_bytes(b"x")
            with mock.patch.object(S, "WALL_DIRS", [str(d), str(d)]):
                first = S.wallpapers()
                second = S.wallpapers()
        self.assertEqual(first, second)
        self.assertEqual([Path(p).name for p in first],
                         ["a.jpg", "A.png", "b.jpg", "C.JPG"])


class TestScreenshotFresh(unittest.TestCase):
    def test_stale_file_rejected_fresh_accepted(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            dest = home / "shot.png"
            dest.write_bytes(b"old")
            old = time.time() - 3600
            os.utime(dest, (old, old))
            with mock.patch.dict(os.environ, {"HOME": str(home)}), \
                 mock.patch.object(S.shutil, "which",
                                   side_effect=lambda t: "/usr/bin/" + t
                                   if t in S.SCREENSHOT_CHAIN else None), \
                 mock.patch.object(deps, "ensure_pip",
                                   return_value=(False, "no pip")), \
                 mock.patch.object(S, "_capture_imagegrab",
                                   side_effect=RuntimeError("no display")), \
                 mock.patch.object(S, "_run", return_value=""):
                out = S.action("screenshot", "~/shot.png")
            self.assertTrue(out.startswith("ERROR"), out)
            self.assertIn("stale", out)

            def write_fresh(cmd, timeout=15):
                dest.write_bytes(b"new-png")
                return ""
            with mock.patch.dict(os.environ, {"HOME": str(home)}), \
                 mock.patch.object(S.shutil, "which",
                                   return_value="/usr/bin/gnome-screenshot"), \
                 mock.patch.object(S, "_run", side_effect=write_fresh):
                out = S.action("screenshot", "~/shot.png")
            self.assertIn("Screenshot saved", out)


class TestSettingsPanels(unittest.TestCase):
    def test_privacy_panel(self):
        with mock.patch.object(S.shutil, "which",
                               return_value="/usr/bin/gnome-control-center"), \
             mock.patch.object(S.subprocess, "Popen") as popen:
            out = S.action("settings", "privacy")
        self.assertIn("privacy", out)
        self.assertEqual(popen.call_args[0][0],
                         ["gnome-control-center", "privacy"])

    def test_appearance_fallback_zorin_then_background(self):
        with mock.patch.object(S.shutil, "which",
                               side_effect=lambda t: "/usr/bin/" + t), \
             mock.patch.object(S.subprocess, "Popen") as popen:
            out = S.action("settings", "appearance")
        self.assertIn("Zorin Appearance", out)
        self.assertEqual(popen.call_args[0][0], ["zorin-appearance"])

        def which(t):
            return None if t == "zorin-appearance" else "/usr/bin/" + t
        with mock.patch.object(S.shutil, "which", side_effect=which), \
             mock.patch.object(S.subprocess, "Popen") as popen:
            out = S.action("settings", "appearance")
        self.assertIn("background", out)
        self.assertEqual(popen.call_args[0][0],
                         ["gnome-control-center", "background"])


class _FakeProc:
    def __init__(self, dest, rc=None, write=True):
        self._rc = rc
        if write:
            Path(dest).write_bytes(b"video-bytes")
    def poll(self):
        return self._rc


class TestRecord(unittest.TestCase):
    def test_xrandr_size_pix_fmt_log_duration_minutes(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            captured = {}
            def fake_popen(cmd, **kw):
                captured["cmd"] = cmd
                kw["stderr"].write(b"ffmpeg log line\n")
                return _FakeProc(cmd[-1])
            def fake_run(cmd, timeout=15):
                if cmd[0] == "xrandr":
                    return ("Screen 0: current 1366 x 768, maximum 16384 x 16384\n"
                            "eDP-1 connected 1366x768+0+0\n"
                            "   1366x768     60.00*+\n")
                return ""
            with mock.patch.dict(os.environ, {"HOME": str(home)}), \
                 mock.patch.object(S.shutil, "which",
                                   return_value="/usr/bin/ffmpeg"), \
                 mock.patch.object(S, "_run", side_effect=fake_run), \
                 mock.patch.object(S.subprocess, "Popen",
                                   side_effect=fake_popen):
                out = S.action("record_screen", "2 minutes")
            cmd = captured["cmd"]
            self.assertIn("1366x768", cmd)
            self.assertEqual(cmd[cmd.index("-t") + 1], "120")
            self.assertEqual(cmd[cmd.index("-pix_fmt") + 1], "yuv420p")
            self.assertIn("Recording 120s", out)
            log = Path(cmd[-1] + ".log")
            self.assertTrue(log.is_file())
            self.assertIn("ffmpeg log", log.read_text())

    def test_record_immediate_death_is_error_with_stderr(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            def fake_popen(cmd, **kw):
                kw["stderr"].write(b"x11grab: Cannot open display\n")
                return _FakeProc(cmd[-1], rc=1, write=False)
            with mock.patch.dict(os.environ, {"HOME": str(home)}), \
                 mock.patch.object(S.shutil, "which",
                                   return_value="/usr/bin/ffmpeg"), \
                 mock.patch.object(S, "_run", return_value=""), \
                 mock.patch.object(S.subprocess, "Popen",
                                   side_effect=fake_popen):
                out = S.action("record_screen", "10")
            self.assertTrue(out.startswith("ERROR"), out)
            self.assertIn("Cannot open display", out)

    def test_record_seconds(self):
        self.assertEqual(S._record_seconds("30"), 30)
        self.assertEqual(S._record_seconds("2 minutes"), 120)
        self.assertEqual(S._record_seconds("1m30s"), 90)
        self.assertEqual(S._record_seconds(""), 10)


class TestRoutines(unittest.TestCase):
    def _run_routine(self, name, nmcli=""):
        from hands import rust_hands
        calls = []
        with mock.patch.object(rust_hands, "action",
                               side_effect=lambda a, t="": calls.append((a, t)) or "ok"), \
             mock.patch.object(S, "action",
                               side_effect=lambda a, t="": calls.append((a, t)) or "ok"), \
             mock.patch.object(extras, "_run", return_value=nmcli):
            out = extras.routine(name)
        return out, calls

    def test_movie_night_alias_dnd_dim(self):
        out, calls = self._run_routine("movie night")
        self.assertIn(("dnd", "on"), calls)
        self.assertIn(("brightness", "30"), calls)
        self.assertIn("DND on", out)

    def test_night_dnd_dim(self):
        out, calls = self._run_routine("night")
        self.assertIn(("dnd", "on"), calls)
        self.assertIn(("brightness", "10"), calls)

    def test_vpn_honest_when_no_tunnel(self):
        out, _ = self._run_routine("work", nmcli="802-3-ethernet:Wired")
        self.assertIn("NO active VPN tunnel verified", out)
        out, _ = self._run_routine("work", nmcli="wireguard:Proton")
        self.assertIn("VPN active", out)


class TestSelfTestHelpers(unittest.TestCase):
    def test_mic_any_source_not_first_monitor(self):
        out = ("1\talsa_output.pci.analog-stereo.monitor\tmodule\tRUNNING\n"
               "2\talsa_input.pci.analog-stereo\tmodule\tRUNNING\n")
        self.assertTrue(extras._mic_present(out))
        self.assertIn("alsa_input", extras._mic_name(out))
        self.assertFalse(extras._mic_present(
            "1\talsa_output.monitor\tmodule\tRUNNING\n"))
        self.assertFalse(extras._mic_present("ERROR: no pactl"))

    def test_deps_list_complete_no_brightnessctl_required(self):
        for pkg in ("libportaudio2", "portaudio19-dev", "python3-pyatspi",
                    "at-spi2-core", "python3-venv", "xdotool", "wmctrl",
                    "xclip", "ffmpeg", "pulseaudio-utils", "playerctl",
                    "libnotify-bin", "gnome-screenshot"):
            self.assertIn(pkg, extras.SYSTEM_APT_DEPS)
        self.assertNotIn("brightnessctl", extras.SYSTEM_APT_DEPS)


class TestReminders(unittest.TestCase):
    def test_parse_duration_forms(self):
        self.assertEqual(extras.parse_duration("1h30m"), 5400)
        self.assertEqual(extras.parse_duration("half hour"), 1800)
        self.assertEqual(extras.parse_duration("half an hour"), 1800)
        self.assertEqual(extras.parse_duration("an hour"), 3600)
        self.assertEqual(extras.parse_duration("five minutes"), 300)

    def test_parse_when_at_3_and_tomorrow(self):
        due = datetime.datetime.fromtimestamp(extras.parse_when("tomorrow at 3"))
        self.assertEqual((due.hour, due.minute), (15, 0))
        self.assertEqual(due.date(),
                         datetime.date.today() + datetime.timedelta(days=1))
        due = datetime.datetime.fromtimestamp(extras.parse_when("at 3"))
        self.assertIn(due.hour, (3, 15))
        self.assertGreater(extras.parse_when("at 3"), time.time())
        due = datetime.datetime.fromtimestamp(extras.parse_when("tomorrow"))
        self.assertEqual(due.hour, 9)

    def test_remind_confirms_full_date(self):
        with mock.patch.object(extras, "_save"), \
             mock.patch.object(extras, "_arm"):
            out = extras.remind("chai", "tomorrow at 3")
        self.assertRegex(out, r"\d{4}-\d{2}-\d{2} 03:00 PM")
        extras._reminders.clear()

    def test_overdue_stagger_on_restore(self):
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "reminders.json"
            now = time.time()
            store.write_text(json.dumps([
                {"id": 1, "text": "a", "at": now - 100},
                {"id": 2, "text": "b", "at": now - 50},
                {"id": 3, "text": "c", "at": now + 3600},
            ]))
            delays = {}
            extras._reminders.clear()
            with mock.patch.object(extras, "_STORE", str(store)), \
                 mock.patch.object(extras, "_arm",
                                   side_effect=lambda rid, extra_delay=0:
                                   delays.update({rid: extra_delay})):
                out = extras.restore_reminders()
            extras._reminders.clear()
        self.assertEqual(delays, {1: 0.0, 2: 5.0, 3: 0.0})
        self.assertIn("staggered", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
