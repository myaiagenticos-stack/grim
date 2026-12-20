"""Live-test fix regressions: paths/trash/write/copy/deps/brightness.

Run: python3 -m unittest test_livefix_files -v   (temp HOME, hermetic)
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hands import converter
from core import deps
from hands import files_hands as F
from hands import system_hands as S
class TempHome(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        for d in ("Desktop", "Downloads", "Documents", "Pictures/Screenshots",
                  "Music", "Videos"):
            (self.home / d).mkdir(parents=True, exist_ok=True)
        env = mock.patch.dict(os.environ, {
            "HOME": str(self.home), "GRIM_CONVERTER_NO_HEAL": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self._tmp.cleanup)


class TestNormalize(TempHome):
    def test_files_friendly_cases(self):
        want = str(self.home / "Desktop" / "x.txt")
        for p in ("Desktop/x.txt", "desktop/x.txt", "DESKTOP/x.txt",
                  "~/Desktop/x.txt", "~/desktop/x.txt", "Desktop//x.txt"):
            self.assertEqual(F.normalize_path(p), want, p)
        self.assertEqual(F.normalize_path("screenshots/a.png"),
                         str(self.home / "Pictures" / "Screenshots" / "a.png"))
        self.assertEqual(F.normalize_path("Pictures/Screenshots"),
                         str(self.home / "Pictures" / "Screenshots"))
        self.assertEqual(F.normalize_path("downloads"),
                         str(self.home / "Downloads"))
        self.assertEqual(F.normalize_path("documents/y"),
                         str(self.home / "Documents" / "y"))
        self.assertEqual(F.normalize_path("music"), str(self.home / "Music"))
        self.assertEqual(F.normalize_path("videos"), str(self.home / "Videos"))
        self.assertEqual(F.normalize_path("home"), str(self.home))
        self.assertEqual(F.normalize_path("~"), str(self.home))
        self.assertEqual(
            F.normalize_path("trash"),
            str(self.home / ".local" / "share" / "Trash" / "files"))
        # absolute under HOME with lowercase friendly segment (not existing)
        self.assertEqual(F.normalize_path(str(self.home / "desktop" / "n.txt")),
                         str(self.home / "Desktop" / "n.txt"))

    def test_converter_friendly_cases(self):
        want = self.home / "Desktop" / "x.csv"
        for p in ("Desktop/x.csv", "desktop/x.csv", "~/Desktop/x.csv",
                  "~/desktop/x.csv"):
            self.assertEqual(converter.normalize_path(p), want, p)
        self.assertEqual(converter.normalize_path("screenshots/a.png"),
                         self.home / "Pictures" / "Screenshots" / "a.png")


class TestTrashList(TempHome):
    def test_trash_files_listing(self):
        trash = self.home / ".local/share/Trash/files"
        trash.mkdir(parents=True)
        (trash / "old.txt").write_text("x")
        (trash / "pic.png").write_bytes(b"\x89PNG")
        with mock.patch.object(F, "_gio_trash_list",
                               return_value=["GIO-SENTINEL"]):
            out = F.action("list", "trash")
        self.assertIn("old.txt", out)
        self.assertIn("pic.png", out)
        self.assertIn(str(trash), out)
        self.assertNotIn("GIO-SENTINEL", out)  # primary listing wins

    def test_trash_gio_fallback_and_empty(self):
        with mock.patch.object(F, "_gio_trash_list",
                               return_value=["trash:///gone.txt"]):
            out = F.list_trash()
        self.assertIn("gone.txt", out)
        self.assertIn("gio trash --list", out)
        with mock.patch.object(F, "_gio_trash_list", return_value=[]):
            out = F.action("list_trash")
        self.assertIn("Trash is empty", out)


class TestWriteCopy(TempHome):
    def test_write_file_verify_and_guard(self):
        out = F.write_file("desktop/notes/hello.txt", "salam Mirza")
        dest = self.home / "Desktop" / "notes" / "hello.txt"
        self.assertIn(str(dest), out)
        self.assertEqual(dest.read_text(), "salam Mirza")
        out = F.action("write_file", "~/desktop/notes/hello.txt",
                       content="updated")
        self.assertEqual(dest.read_text(), "updated")
        self.assertIn("BLOCKED", F.write_file("~/.ssh/evil", "x"))
        self.assertIn("BLOCKED", F.write_file("/etc/evil", "x"))

    def test_mkdir_copy_move_verify_exact_paths(self):
        out = F.action("mkdir", "desktop/proj")
        self.assertTrue((self.home / "Desktop" / "proj").is_dir())
        self.assertIn(str(self.home / "Desktop" / "proj"), out)
        self.assertIn("already exists", F.action("mkdir", "Desktop/proj"))
        F.write_file("Desktop/proj/a.txt", "data")
        out = F.action("copy", "desktop/proj", "downloads")  # folder copy
        self.assertTrue((self.home / "Downloads" / "proj" / "a.txt").is_file())
        self.assertIn(str(self.home / "Downloads" / "proj"), out)
        out = F.action("copy", "desktop/proj/a.txt", "downloads")
        self.assertTrue((self.home / "Downloads" / "a.txt").is_file())
        out = F.action("copy", "desktop/proj/a.txt", "downloads")
        self.assertIn("already exists", out)  # honest, no overwrite
        out = F.action("move", "Desktop/proj/a.txt", "documents/b.txt")
        self.assertFalse((self.home / "Desktop" / "proj" / "a.txt").exists())
        self.assertTrue((self.home / "Documents" / "b.txt").is_file())
        self.assertIn(str(self.home / "Documents" / "b.txt"), out)
        out = F.action("rename", "documents/b.txt", "Desktop/b.txt")
        self.assertTrue((self.home / "Desktop" / "b.txt").is_file())
        self.assertIn("not found", F.action("copy", "desktop/nope.txt",
                                            "downloads"))

    def test_copy_many_3x(self):
        F.action("mkdir", "Desktop/proj")
        F.write_file("Desktop/proj/a.txt", "data")
        out = F.copy_many("desktop/proj", "desktop", 3)
        for n in (1, 2, 3):
            d = self.home / "Desktop" / f"proj ({n})"
            self.assertTrue((d / "a.txt").is_file(), d)
            self.assertIn(str(d), out)
        # numbering continues, never overwrites existing copies
        out = F.action("copy_many", "Desktop/proj", "desktop", count=1)
        self.assertTrue((self.home / "Desktop" / "proj (4)").is_dir())
        self.assertIn("ERROR", F.copy_many("desktop/proj", "desktop", 0))
        self.assertIn("not found", F.copy_many("desktop/nope", "desktop", 2))

    def test_copy_all_images(self):
        src = self.home / "Pictures"
        for name in ("a.jpg", "B.PNG", "c.webp", "d.gif", "e.tiff",
                     "f.bmp", "g.jpeg", "notes.txt", "song.mp3"):
            (src / name).write_bytes(b"x" * 10)
        out = F.copy_all_images("pictures", "desktop")
        for name in ("a.jpg", "B.PNG", "c.webp", "d.gif", "e.tiff",
                     "f.bmp", "g.jpeg"):
            self.assertTrue((self.home / "Desktop" / name).is_file(), name)
        self.assertFalse((self.home / "Desktop" / "notes.txt").exists())
        self.assertFalse((self.home / "Desktop" / "song.mp3").exists())
        self.assertIn("Copied 7 image(s)", out)
        self.assertIn(str(self.home / "Desktop"), out)
        out = F.action("copy_all_images", "screenshots", "downloads")
        self.assertIn("Copied 0 image(s)", out)

    def test_copy_many_list_form_and_nested_images(self):
        # agent.py form: copy_many([sources], dest_dir)
        F.write_file("Desktop/one.txt", "1")
        F.write_file("Desktop/two.txt", "2")
        out = F.copy_many(["desktop/one.txt", "~/Desktop/two.txt",
                           "desktop/missing.txt"], "downloads")
        self.assertTrue((self.home / "Downloads" / "one.txt").is_file())
        self.assertTrue((self.home / "Downloads" / "two.txt").is_file())
        self.assertIn("Copied 2 item(s)", out)
        self.assertIn("missing.txt", out)
        (self.home / "Pictures" / "Screenshots" / "deep.png").write_bytes(b"x")
        out = F.copy_all_images("pictures", "desktop")
        self.assertTrue((self.home / "Desktop" / "Screenshots"
                         / "deep.png").is_file())
        self.assertIn("Copied 1 image(s)", out)

    def test_list_pictures_screenshots(self):
        (self.home / "Pictures" / "Screenshots" / "shot.png").write_bytes(b"x")
        out = F.action("list", "screenshots")
        self.assertIn("shot.png", out)
        self.assertIn(str(self.home / "Pictures" / "Screenshots"), out)
        self.assertIn("Screenshots", F.action("list", "pictures"))


class TestConverterPaths(TempHome):
    def test_desktop_source_output_same_and_desktop(self):
        (self.home / "Desktop" / "data.csv").write_text("a,b\n1,2\n")
        r = converter.convert("Desktop/data.csv", "json", output_dir="same")
        self.assertTrue(r["ok"], r)
        self.assertEqual(Path(r["output"]),
                         self.home / "Desktop" / "data.json")
        self.assertTrue(Path(r["output"]).is_file())
        r = converter.convert("desktop/data.csv", "json",
                              output_dir="desktop")
        self.assertTrue(r["ok"], r)
        self.assertEqual(Path(r["output"]).parent, self.home / "Desktop")
        r = converter.convert_file("~/desktop/data.csv", "json",
                                   out_dir="downloads")
        self.assertTrue(r["ok"], r)
        self.assertEqual(Path(r["output"]).parent, self.home / "Downloads")
        r = converter.convert("desktop/missing.csv", "json",
                              output_dir="same")
        self.assertFalse(r["ok"])
        self.assertIn(str(self.home / "Desktop" / "missing.csv"), r["error"])


class TestDeps(TempHome):
    def test_helper_missing_exact_message_no_sudo_retry(self):
        with mock.patch.object(deps, "HELPER_PATH",
                               str(self.home / "no-grim-helper")), \
             mock.patch.object(deps.shutil, "which", return_value=None), \
             mock.patch.object(deps.subprocess, "run") as run:
            ok, msg = deps.ensure("ffmpeg")
        self.assertFalse(ok)
        self.assertIn("run ./scripts/install-helper.sh once", msg)
        self.assertIn("ffmpeg", msg)
        run.assert_not_called()  # no doomed sudo/apt retries

    def test_missing_system_deps(self):
        with mock.patch.object(deps.shutil, "which", return_value=None), \
             mock.patch.object(deps.ctypes.util, "find_library",
                               return_value=None), \
             mock.patch.object(deps.subprocess, "run",
                               return_value=mock.Mock(stdout="")):
            missing = deps.missing_system_deps()
        self.assertEqual(missing, ["libportaudio2", "xdotool", "wmctrl",
                                   "xclip", "ffmpeg", "brightnessctl"])
        with mock.patch.object(deps.shutil, "which",
                               side_effect=lambda t, path=None: f"/usr/bin/{t}"), \
             mock.patch.object(deps.ctypes.util, "find_library",
                               return_value="libportaudio.so.2"), \
             mock.patch.object(deps.os, "access", return_value=True):
            self.assertEqual(deps.missing_system_deps(), [])


class TestSystemHands(TempHome):
    def test_brightness_logind_command_construction(self):
        cmd = S._logind_brightness_cmd("intel_backlight", 750)
        self.assertEqual(cmd, [
            "gdbus", "call", "--system", "--dest",
            "org.freedesktop.login1", "--object-path",
            "/org/freedesktop/login1/session/auto", "--method",
            "org.freedesktop.login1.Session.SetBrightness",
            "backlight", "intel_backlight", "750"])

    def test_brightness_set_via_logind_mock(self):
        fake = mock.Mock(returncode=0, stdout="()", stderr="")
        with mock.patch.object(S, "_read_backlight",
                               return_value=("intel_backlight", 500, 1000)), \
             mock.patch.object(S.shutil, "which", return_value="/usr/bin/gdbus"), \
             mock.patch.object(S.subprocess, "run", return_value=fake) as run:
            out = S.action("brightness", "75")
        self.assertIn("75%", out)
        self.assertIn("logind", out)
        sent = run.call_args[0][0]
        self.assertEqual(sent[-1], "750")  # 75% of max 1000
        self.assertIn("org.freedesktop.login1.Session.SetBrightness", sent)

    def test_brightness_fallback_brightnessctl(self):
        fake = mock.Mock(returncode=1, stdout="", stderr="denied")
        with mock.patch.object(S, "_read_backlight",
                               return_value=("intel_backlight", 500, 1000)), \
             mock.patch.object(S.shutil, "which", return_value="/usr/bin/gdbus"), \
             mock.patch.object(S.subprocess, "run", return_value=fake), \
             mock.patch.object(S, "_run", return_value="") as run:
            out = S._set_brightness(40)
        run.assert_called_once_with(["brightnessctl", "set", "40%"])
        self.assertIn("40%", out)

    def test_brightness_get_from_sysfs(self):
        with mock.patch.object(S, "_read_backlight",
                               return_value=("intel_backlight", 250, 1000)):
            out = S.action("brightness")
        self.assertIn("25%", out)

    def test_record_screen_ffmpeg_missing_exact_fix_no_gui(self):
        with mock.patch.object(S.shutil, "which", return_value=None), \
             mock.patch.object(deps, "ensure",
                               return_value=(False, "helper missing")), \
             mock.patch.object(deps, "helper_installed", return_value=False), \
             mock.patch.object(S.subprocess, "Popen") as popen:
            out = S.action("record_screen", "10")
        self.assertIn("ffmpeg is missing", out)
        self.assertIn("run ./scripts/install-helper.sh once", out)
        self.assertNotIn("Settings", out)
        popen.assert_not_called()



class TestSymlinkItself(TempHome):
    def test_trash_rename_info_symlink_itself(self):
        outside = Path(self._tmp.name).parent / "outside-target.txt"
        # Link inside home -> outside home: link itself is operable.
        link = self.home / "Desktop" / "link.txt"
        os.symlink("/etc/hostname", link)
        out = F.action("info", "desktop/link.txt")
        self.assertIn("symlink", out)
        self.assertIn("/etc/hostname", out)
        out = F.action("rename", "desktop/link.txt", "renamed-link")
        self.assertIn("Renamed", out)
        renamed = self.home / "Desktop" / "renamed-link.txt"
        self.assertTrue(renamed.is_symlink())
        self.assertEqual(os.readlink(renamed), "/etc/hostname")
        out = F.action("trash", "desktop/renamed-link.txt")
        self.assertIn("Trashed", out)
        self.assertFalse(os.path.lexists(renamed))
        trashed = self.home / ".local/share/Trash/files/renamed-link.txt"
        self.assertTrue(trashed.is_symlink())

    def test_protected_target_itself_blocked(self):
        (self.home / ".ssh").mkdir()
        (self.home / ".config" / "grim").mkdir(parents=True)
        brave = self.home / ".local/share/grim/brave-profile"
        brave.mkdir(parents=True)
        for target in ("~/.ssh", "~/.config/grim",
                       "~/.local/share/grim/brave-profile",
                       "~/.ssh/id_rsa"):
            self.assertIn("BLOCKED", F.action("trash", target), target)
            self.assertIn("BLOCKED", F.action("info", target), target)
        self.assertTrue((self.home / ".ssh").is_dir())


class TestZipNoOverwrite(TempHome):
    def test_zip_make_and_unzip_no_silent_overwrite(self):
        import zipfile
        F.write_file("Desktop/a.txt", "hello")
        out = F.action("zip_make", "desktop/a.txt", "desktop/a.zip")
        self.assertIn("Zipped", out)
        before = (self.home / "Desktop" / "a.zip").read_bytes()
        out = F.action("zip_make", "desktop/a.txt", "desktop/a.zip")
        self.assertIn("already exists", out)
        self.assertEqual((self.home / "Desktop" / "a.zip").read_bytes(),
                         before)
        # unzip onto existing a.txt: refuse, extract nothing
        out = F.action("unzip", "desktop/a.zip", "desktop")
        self.assertIn("would overwrite", out)
        self.assertEqual((self.home / "Desktop" / "a.txt").read_text(),
                         "hello")
        out = F.action("unzip", "desktop/a.zip", "downloads/out")
        self.assertIn("Unzipped", out)
        self.assertEqual(
            (self.home / "Downloads" / "out" / "a.txt").read_text(),
            "hello")
        out = F.action("unzip", "desktop/a.zip", "downloads/out")
        self.assertIn("would overwrite", out)


class TestRustFindOnlyShield(TempHome):
    def test_unknown_and_dangerous_never_reach_rust(self):
        with mock.patch.object(F, "_rust_action",
                               return_value="RUST") as rust:
            self.assertIn("unknown file action",
                          F.action("frobnicate", "desktop"))
            rust.assert_not_called()
        for dangerous in ("trash", "rename", "move", "copy", "mkdir",
                          "open", "list", "info", "delete"):
            self.assertIn("find-only", F._rust_action(dangerous, "x"),
                          dangerous)
        # find is the only Rust route
        with mock.patch.object(F, "available", return_value=False):
            self.assertIn("grim-files Rust binary missing",
                          F.action("find", "notes"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
