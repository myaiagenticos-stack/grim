"""DevOps Wave2 FIX-B regressions: hands protected paths, symlinks,
click/window ambiguity, launch Exec policy, record, reminders,
mute/volume cap, rust no-repeat, size/count caps. Hermetic."""
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hands import extras, files_hands as F, rust_hands, system_hands as S
from hands import x11_hands as X


class TempHome(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        for d in ("Desktop", "Downloads", "Documents", "Pictures",
                  "Music", "Videos"):
            (self.home / d).mkdir(parents=True, exist_ok=True)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self._tmp.cleanup)


class TestProtectedPaths(TempHome):
    def test_dot_env_rc_autostart_profiles_blocked(self):
        for target in ("~/.env", "~/.env.local", "~/Desktop/.hidden.txt",
                       "~/Desktop/prod.env", "~/.bashrc", "~/.zshrc",
                       "~/.config/autostart/evil.desktop",
                       "~/.gnupg/private.key", "~/.aws/credentials",
                       "~/.local/share/keyrings/login.keyring",
                       "~/.config/google-chrome/Default/Cookies",
                       "~/.local/share/grim/reminders.json",
                       "~/.mozilla/firefox/profile/cookies.sqlite",
                       "~/Desktop/cert.pem", "~/Desktop/id.key"):
            self.assertIn("BLOCKED", F.write_file(target, "x"), target)
            self.assertIn("BLOCKED", F.action("info", target), target)
        # normal file still works, Trash listing still allowed
        self.assertIn("Wrote", F.write_file("Desktop/ok.txt", "hi"))
        trash = self.home / ".local/share/Trash/files"
        trash.mkdir(parents=True)
        (trash / "old.txt").write_text("x")
        self.assertIn("old.txt", F.list_trash())
        self.assertIn("old.txt", F.action("list", "trash"))
        # listing home does not surface dot entries
        (self.home / ".env").write_text("SECRET=1")
        self.assertNotIn(".env", F.action("list", "home"))

    def test_screenshot_record_dest_guard(self):
        for dest in ("~/.env.png", "~/.config/shot.png",
                     "~/Desktop/.shot.png", "~/.ssh/shot.png"):
            self.assertIn("BLOCKED", S.action("screenshot", dest), dest)
        self.assertIsNone(S._dest_guard("~/Desktop/.hidden/x.png"))
        self.assertIsNotNone(S._dest_guard("~/Pictures/shot.png"))
        # symlinked dest / parent refused
        (self.home / "Desktop" / "real.png").write_bytes(b"x")
        os.symlink(self.home / "Desktop" / "real.png",
                   self.home / "Desktop" / "link.png")
        self.assertIsNone(S._dest_guard("~/Desktop/link.png"))
        os.symlink(self.home / "Documents", self.home / "Desktop" / "ldir")
        self.assertIsNone(S._dest_guard("~/Desktop/ldir/shot.png"))


class TestCopySymlinks(TempHome):
    def test_copy_folder_with_symlink_or_env_refused_wholesale(self):
        proj = self.home / "Desktop" / "proj"
        proj.mkdir()
        (proj / "a.txt").write_text("a")
        os.symlink("/etc/hostname", proj / "link.txt")
        out = F.action("copy", "Desktop/proj", "Downloads")
        self.assertIn("ERROR", out)
        self.assertIn("symlink", out)
        self.assertFalse((self.home / "Downloads" / "proj").exists())
        (proj / "link.txt").unlink()
        (proj / ".env").write_text("SECRET=1")
        out = F.action("copy", "Desktop/proj", "Downloads")
        self.assertIn("ERROR", out)
        self.assertFalse((self.home / "Downloads" / "proj").exists())
        (proj / ".env").unlink()
        self.assertIn("Copied", F.action("copy", "Desktop/proj", "Downloads"))

    def test_copy_symlink_src_and_dst_parent(self):
        (self.home / "Desktop" / "a.txt").write_text("a")
        os.symlink(self.home / "Desktop" / "a.txt",
                   self.home / "Desktop" / "link.txt")
        self.assertIn("BLOCKED",
                      F.action("copy", "Desktop/link.txt", "Downloads"))
        os.symlink(self.home / "Documents", self.home / "Desktop" / "ldir")
        self.assertIn("BLOCKED", F.action(
            "copy", "Desktop/a.txt", "Desktop/ldir/b.txt"))
        self.assertFalse((self.home / "Documents" / "b.txt").exists())

    def test_copy_all_images_symlink_entries_not_followed(self):
        pics = self.home / "Pictures"
        (pics / "real.png").write_bytes(b"png")
        outside = self.home / "Desktop" / "secret.png"
        outside.write_bytes(b"secret")
        os.symlink(outside, pics / "link.png")
        sub = pics / "sub"
        sub.mkdir()
        (sub / "deep.png").write_bytes(b"deep")
        os.symlink(self.home / "Desktop", pics / "linkdir")
        # symlinked dst subdir must not be written through
        os.symlink(self.home / "Documents", self.home / "Downloads" / "sub")
        out = F.copy_all_images("Pictures", "Downloads")
        self.assertTrue((self.home / "Downloads" / "real.png").is_file())
        self.assertFalse((self.home / "Downloads" / "link.png").exists())
        self.assertFalse((self.home / "Documents" / "deep.png").exists())
        self.assertIn("symlink", out)

    def test_copy_many_home_dotdir_count_caps(self):
        self.assertIn("BLOCKED", F.copy_many("home", "Desktop", 1))
        self.assertIn("BLOCKED", F.copy_many("~/.config", "Desktop", 1))
        self.assertIn("BLOCKED", F.copy_all_images("home", "Desktop"))
        many = [f"Desktop/f{i}.txt" for i in range(F.COPY_MANY_MAX_SOURCES + 1)]
        self.assertIn("cap", F.copy_many(many, "Downloads"))
        out = F.copy_many(["home", "Desktop/nope.txt"], "Downloads")
        self.assertIn("home itself", out)


class TestTrashSymlink(TempHome):
    def _plant_symlinked_trash(self):
        victim = self.home / "Documents" / "victim"
        victim.mkdir(parents=True)
        (victim / "keep.txt").write_text("keep")
        trash_parent = self.home / ".local" / "share" / "Trash"
        trash_parent.mkdir(parents=True)
        os.symlink(victim, trash_parent / "files")
        return victim

    def test_list_empty_trash_refuse_symlinked(self):
        victim = self._plant_symlinked_trash()
        self.assertIn("BLOCKED", F.list_trash())
        self.assertIn("BLOCKED", F.action("list", "trash"))
        self.assertIn("BLOCKED", F.action("empty_trash"))
        self.assertTrue((victim / "keep.txt").is_file())  # untouched
        (self.home / "Desktop" / "a.txt").write_text("a")
        self.assertIn("BLOCKED", F.action("trash", "Desktop/a.txt"))
        self.assertTrue((self.home / "Desktop" / "a.txt").is_file())


class TestCaps(TempHome):
    def test_write_file_size_cap(self):
        out = F.write_file("Desktop/big.txt", "x" * (F.MAX_WRITE_BYTES + 1))
        self.assertIn("too large", out)
        self.assertFalse((self.home / "Desktop" / "big.txt").exists())

    def test_unzip_total_size_cap_and_symlink_entry(self):
        zpath = self.home / "Desktop" / "bomb.zip"
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("big.bin", b"\0" * 100_000)
        with mock.patch.object(F, "UNZIP_MAX_TOTAL_BYTES", 1000):
            out = F.action("unzip", "Desktop/bomb.zip", "Downloads/out")
        self.assertIn("exceeds cap", out)
        self.assertFalse((self.home / "Downloads" / "out").exists())
        zpath2 = self.home / "Desktop" / "link.zip"
        with zipfile.ZipFile(zpath2, "w") as z:
            info = zipfile.ZipInfo("evil-link")
            info.external_attr = 0o120777 << 16
            z.writestr(info, "/etc/passwd")
        out = F.action("unzip", "Desktop/link.zip", "Downloads/out2")
        self.assertIn("symlink", out)


def _el(name, active=True, bx=100):
    return {"role": "push button", "name": name, "bx": bx, "by": 100,
            "w": 80, "h": 40, "x": bx + 40, "y": 120, "node": None,
            "active": active, "app": "Editor"}


class TestClickByName(unittest.TestCase):
    def test_dont_save_is_not_save(self):
        els = [_el("Don't Save"), _el("Cancel", bx=220)]
        with mock.patch.object(X, "_atspi_elements", return_value=els):
            out = X.click_by_name("Save")
        self.assertIn("No element matching: Save", out)
        self.assertIn("Don't Save", out)  # listed, not clicked

    def test_ambiguity_is_error_no_click(self):
        els = [_el("Save"), _el("Save", bx=300)]
        with mock.patch.object(X, "_atspi_elements", return_value=els), \
                mock.patch.object(X, "click") as click:
            out = X.click_by_name("Save")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("ambiguous", out)
        click.assert_not_called()
        els = [_el("Save As"), _el("Save Copy", bx=300)]
        with mock.patch.object(X, "_atspi_elements", return_value=els):
            out = X.click_by_name("Save")
        self.assertIn("ambiguous", out)

    def test_require_active_true_only(self):
        els = [_el("Don't Save", active=None), _el("Cancel", bx=220)]
        with mock.patch.object(X, "_atspi_elements", return_value=els):
            out = X.click_by_name("Don't Save", require_active=True)
        self.assertIn("No element matching", out)
        els = [_el("Save", active=False)]
        with mock.patch.object(X, "_atspi_elements", return_value=els):
            out = X.click_by_name("Save")
        self.assertIn("background app", out)


class TestWindowAmbiguity(unittest.TestCase):
    WINS = [{"id": "0x01", "title": "notes - Mousepad", "x": 0, "y": 0,
             "w": 800, "h": 600, "desktop": 0},
            {"id": "0x02", "title": "todo - Mousepad", "x": 0, "y": 0,
             "w": 800, "h": 600, "desktop": 0}]

    def test_close_and_type_ambiguity_error(self):
        with mock.patch.object(X, "windows_result",
                               return_value=(self.WINS, "")), \
                mock.patch.object(X, "_run") as run:
            out = X.close_window("Mousepad")
            self.assertTrue(out.startswith("ERROR"), out)
            self.assertIn("ambiguous", out)
            out = X.type_text("hello", window="Mousepad")
            self.assertIn("ambiguous", out)
            run.assert_not_called()  # nothing closed/typed

    def test_type_chunk_focus_recheck(self):
        wm_calls = []

        def fake_run(cmd, timeout=15):
            wm_calls.append(cmd)
            if cmd[:2] == ["wmctrl", "-lG"]:
                return "0x01 0 0 0 800 600 host notes - Mousepad"
            if cmd == ["xdotool", "getactivewindow"]:
                # focus verified first, then stolen before chunk 2
                typed = [c for c in wm_calls if c[:2] == ["xdotool", "type"]]
                return "0x02" if typed else "0x01"
            return ""

        with mock.patch.object(X, "_run", fake_run), \
                mock.patch.object(X.time, "sleep", lambda *_: None):
            out = X.type_text("x" * 450, window="notes - Mousepad")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("focus lost mid-type", out)
        typed = [c for c in wm_calls if c[:2] == ["xdotool", "type"]]
        self.assertEqual(len(typed), 1)  # only first chunk sent


class TestLaunchPolicy(unittest.TestCase):
    def test_parse_exec_blocked(self):
        for exe in ("python3 -c 'evil'", "python3 -m http.server",
                    "perl -e evil", "node -e evil", "ruby -e evil",
                    "python3 /home/mirza/evil.py",
                    "gnome-terminal -e bash", "xterm -e id",
                    "konsole --command id", "wine evil.exe",
                    "java -jar evil.jar", "snap run evil",
                    "xdg-open ~/.ssh/id_rsa", "xdg-open evil.desktop",
                    "xdg-open /home/mirza/.env",
                    "code --install-extension evil.ext",
                    "mousepad ~/.env", "gedit /home/mirza/.bashrc",
                    "env -S 'sh -c id'", "busybox sh", "find / -exec id ;"):
            self.assertIsNone(X.parse_exec(exe), exe)

    def test_parse_exec_allowed(self):
        self.assertEqual(X.parse_exec("mousepad %F"), ["mousepad"])
        self.assertEqual(X.parse_exec("gnome-terminal"), ["gnome-terminal"])
        self.assertEqual(X.parse_exec("/usr/bin/vlc --started-from-file %U"),
                         ["/usr/bin/vlc", "--started-from-file"])
        self.assertEqual(X.parse_exec("xdg-open https://example.com"),
                         ["xdg-open", "https://example.com"])

    def test_spawn_poll_immediate_death_is_error(self):
        proc = mock.Mock()
        proc.poll.return_value = 1
        with mock.patch.object(X.subprocess, "Popen", return_value=proc):
            out = X._spawn(["someapp"], "SomeApp")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("exited immediately", out)
        proc.poll.return_value = 0  # single-instance forwarder
        with mock.patch.object(X.subprocess, "Popen", return_value=proc):
            self.assertEqual(X._spawn(["someapp"], "SomeApp"),
                             "Launched: SomeApp")


class TestRecord(TempHome):
    def test_unique_dest_and_nofollow_log(self):
        dest = self.home / "Videos" / "grim-recording.mp4"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"old recording")
        victim = self.home / "Documents" / "victim.log"
        victim.write_text("keep")
        os.symlink(victim, str(dest) + ".log")
        captured = {}

        class FakeProc:
            def poll(self):
                return None

        def fake_popen(cmd, **kw):
            captured["cmd"] = cmd
            Path(cmd[-1]).write_bytes(b"video")
            kw["stderr"].write(b"log\n")
            return FakeProc()

        with mock.patch.object(S.shutil, "which",
                               return_value="/usr/bin/ffmpeg"), \
                mock.patch.object(S, "_run", return_value=""), \
                mock.patch.object(S.subprocess, "Popen",
                                  side_effect=fake_popen):
            out = S.action("record_screen", "10")
        self.assertIn("Recording 10s", out)
        self.assertNotEqual(captured["cmd"][-1], str(dest))
        self.assertEqual(dest.read_bytes(), b"old recording")
        self.assertEqual(victim.read_text(), "keep")  # log link not followed

    def test_poll_error_kills_recorder(self):
        class FakeProc:
            def __init__(self):
                self.killed = False
                self.terminated = False

            def poll(self):
                return None

            def terminate(self):
                self.terminated = True

            def kill(self):
                self.killed = True

            def wait(self, timeout=None):
                return -15

        proc = FakeProc()
        dest = str(self.home / "Videos" / "never.mp4")
        out = S._poll_recording(proc, dest, dest + ".log", wait=0.2)
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("killed", out)
        self.assertTrue(proc.terminated or proc.killed)


class TestReminders(unittest.TestCase):
    def setUp(self):
        extras._reminders.clear()
        self.addCleanup(extras._reminders.clear)

    def test_caps(self):
        self.assertEqual(extras.parse_when("in 400 days"), 0)
        self.assertEqual(extras.parse_when("in 999999999999 days"), 0)
        self.assertGreater(extras.parse_duration("999999999999 days"),
                           extras.MAX_REMINDER_SECONDS)
        with mock.patch.object(extras, "_save"), \
                mock.patch.object(extras, "_arm"):
            self.assertIn("too long", extras.remind("x" * 501, "5 minutes"))
            self.assertIn("ERROR", extras.remind("chai", "in 400 days"))
            for i in range(extras.MAX_REMINDERS):
                extras._reminders[i + 1] = {"text": "t",
                                            "at": time.time() + 3600}
            self.assertIn("too many", extras.remind("chai", "5 minutes"))

    def test_cancel_strict_parse(self):
        extras._reminders[3] = {"text": "chai", "at": time.time() + 3600}
        for bad in ("3abc", "abc3", "3.5", "-3", "1 3", "", "three"):
            self.assertIn("ERROR", extras.reminder_cancel(bad), bad)
            self.assertIn(3, extras._reminders)
        with mock.patch.object(extras, "_save"):
            self.assertIn("cancelled", extras.reminder_cancel("#3"))


class TestVolumeRust(unittest.TestCase):
    def test_mute_sets_1_not_toggle_and_cap_100(self):
        calls = []

        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            if "get-sink-volume" in cmd:
                return "Volume: front-left: 52428 / 80% / -5.81 dB"
            return ""

        with mock.patch.object(X, "_run", fake_run):
            X.volume("mute")
            self.assertIn(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"],
                          calls)
            X.volume("unmute")
            self.assertIn(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"],
                          calls)
            X.volume("+50%")  # 80 + 50 capped at 100 -> +20
            self.assertIn(["pactl", "set-sink-volume", "@DEFAULT_SINK@",
                           "+20%"], calls)
            self.assertEqual(X.parse_volume("150"), "100%")

    def test_rust_no_repeat_non_idempotent(self):
        with mock.patch.object(rust_hands, "available", return_value=True), \
                mock.patch.object(
                    rust_hands, "_rust",
                    return_value="ERROR: rust hands timed out after 30s "
                                 "(action may have run; not repeating)"), \
                mock.patch.object(X, "media") as media, \
                mock.patch.object(X, "scroll") as scroll:
            out = rust_hands.action("media", "play_pause")
            self.assertIn("not repeated", out)
            # day-2: scroll routes Python (window geometry), never Rust
            scroll.return_value = "Scrolled down in Settings"
            out = rust_hands.action("scroll", "Settings")
            self.assertIn("Scrolled", out)
            media.assert_not_called()
            scroll.assert_called_once()
        # spawn failure (never ran) -> fallback once is safe
        with mock.patch.object(rust_hands, "available", return_value=True), \
                mock.patch.object(rust_hands, "_rust",
                                  return_value="ERROR: rust hands failed: x"), \
                mock.patch.object(X, "media", return_value="Media") as media:
            self.assertEqual(rust_hands.action("media", "play_pause"),
                             "Media")
            media.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
