"""GRIM DAY-2 regressions (Agent B): files/system/helper/deps.

Mirza live diary 2026-12-19 acceptance: hallucinated /home/mirza
write path, screenshot/record fallback + exact apt fix, apt-remove /
install-deb helper verbs, direct play_media, list_installed/which_app,
copy_many verify (converted output), repeat-unzip idempotent report.

Run: python3 -m unittest tests.test_day2_files_system -v
     (from grim-voice-agent root; temp HOME, mocked subprocess/which)
"""
import importlib.machinery
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import deps
from hands import files_hands as F
from hands import system_hands as S

ROOT = Path(__file__).resolve().parent.parent


def _load_helper():
    spec = importlib.util.spec_from_file_location(
        "grim_helper", ROOT / "scripts" / "grim-helper",
        loader=importlib.machinery.SourceFileLoader(
            "grim_helper", str(ROOT / "scripts" / "grim-helper")))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TempHome(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        for d in ("Desktop", "Downloads", "Documents", "Pictures",
                  "Music", "Videos", "grim-downloads/converted"):
            (self.home / d).mkdir(parents=True, exist_ok=True)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self._tmp.cleanup)


class TestForeignHomePaths(TempHome):
    def test_normalize_foreign_home_all_friendly(self):
        for folder in ("Desktop", "Documents", "Downloads",
                       "Pictures", "Music", "Videos"):
            self.assertEqual(
                F.normalize_path(f"/home/mirza/{folder}/x.txt"),
                str(self.home / folder / "x.txt"))
            self.assertEqual(
                F.normalize_path(f"/home/someone-else/{folder.lower()}/x.txt"),
                str(self.home / folder / "x.txt"))
        self.assertEqual(F.normalize_path("/home/mirza"),
                         str(self.home))
        self.assertEqual(F.normalize_path("~mirza/Desktop/a.txt"),
                         str(self.home / "Desktop" / "a.txt"))
        self.assertEqual(F.normalize_path("home/mirza/Desktop/a.txt"),
                         str(self.home / "Desktop" / "a.txt"))
        self.assertEqual(F.normalize_path("desktop/intro_file.txt"),
                         str(self.home / "Desktop" / "intro_file.txt"))
        # system_hands agrees; real system paths untouched
        self.assertEqual(S.normalize_path("/home/mirza/Desktop/x.mp4"),
                         str(self.home / "Desktop" / "x.mp4"))
        self.assertEqual(S.normalize_path("/usr/share/backgrounds/a.jpg"),
                         "/usr/share/backgrounds/a.jpg")
        self.assertEqual(F.normalize_path("/etc/passwd"), "/etc/passwd")

    def test_write_file_hallucinated_home_verified_exact_path(self):
        out = F.write_file("/home/mirza/Desktop/intro_file.txt",
                           "hello from grim")
        dest = self.home / "Desktop" / "intro_file.txt"
        self.assertIn("✅ Wrote 15 bytes", out)
        self.assertIn(str(dest), out)
        self.assertIn("path corrected", out)
        self.assertEqual(dest.read_text(), "hello from grim")
        self.assertEqual(dest.stat().st_size, 15)

    def test_write_file_friendly_and_protected_still_blocked(self):
        out = F.write_file("desktop/intro_file.txt", "hi")
        self.assertIn(str(self.home / "Desktop" / "intro_file.txt"), out)
        # remapped foreign path into protected territory stays blocked
        self.assertIn("BLOCKED",
                      F.write_file("/home/mirza/.ssh/authorized_keys", "x"))
        self.assertIn("BLOCKED", F.write_file("/home/mirza/.env", "x"))


class TestScreenshotChain(TempHome):
    def _which_only(self, present):
        return lambda t: f"/usr/bin/{t}" if t in present else None

    def test_chain_falls_through_to_scrot_import_ffmpeg(self):
        for present, winner in (
                ({"gnome-screenshot", "scrot"}, "gnome-screenshot"),
                ({"scrot", "import"}, "scrot"),
                ({"import", "ffmpeg"}, "import"),
                ({"ffmpeg"}, "ffmpeg")):
            dest = self.home / "Pictures" / f"shot-{winner}.png"
            cmds = []

            def fake_run(cmd, timeout=15):
                cmds.append(cmd)
                if cmd[0] == "xrandr":
                    return "Screen 0: current 1366 x 768\n"
                Path(cmd[-1]).write_bytes(b"png-bytes")
                return ""

            with mock.patch.object(S.shutil, "which",
                                   side_effect=self._which_only(present)), \
                 mock.patch.object(S, "_run", side_effect=fake_run):
                out = S.screenshot(str(dest))
            self.assertIn("Screenshot saved", out, out)
            self.assertIn(f"via {winner}", out)
            self.assertIn(str(dest), out)
            if winner == "ffmpeg":
                cmd = [c for c in cmds if c[0] == "ffmpeg"][0]
                self.assertIn("x11grab", cmd)
                self.assertIn("1366x768", cmd)
                self.assertEqual(cmd[cmd.index("-frames:v") + 1], "1")

    def test_failing_tool_falls_to_next(self):
        dest = self.home / "Pictures" / "shot.png"

        def fake_run(cmd, timeout=15):
            if cmd[0] == "gnome-screenshot":
                return "ERROR: cannot open display"
            Path(cmd[-1]).write_bytes(b"png")
            return ""

        with mock.patch.object(
                S.shutil, "which",
                side_effect=self._which_only({"gnome-screenshot", "scrot"})), \
             mock.patch.object(S, "_run", side_effect=fake_run):
            out = S.action("screenshot", "~/Pictures/shot.png")
        self.assertIn("via scrot", out)

    def test_none_present_pip_self_heal_then_exact_fixes(self):
        with mock.patch.object(S.shutil, "which", return_value=None), \
             mock.patch.object(deps, "ensure_pip",
                               return_value=(False, "pip failed")) as ens, \
             mock.patch.object(S, "_capture_imagegrab",
                               side_effect=RuntimeError("no display")):
            out = S.screenshot("~/Pictures/shot.png")
        ens.assert_called_once_with("mss")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("sudo apt install -y gnome-screenshot ffmpeg", out)
        self.assertIn(".venv/bin/pip install mss", out)

    def test_record_missing_ffmpeg_one_apt_command(self):
        with mock.patch.object(S.shutil, "which", return_value=None), \
             mock.patch.object(deps, "ensure",
                               return_value=(False, "helper missing")), \
             mock.patch.object(deps, "helper_installed",
                               return_value=False), \
             mock.patch.object(S.subprocess, "Popen") as popen:
            out = S.action("record_screen", "10")
        self.assertIn("ffmpeg is missing", out)
        self.assertEqual(out.count("sudo apt install"), 1, out)
        self.assertIn("sudo apt install -y ffmpeg", out)
        popen.assert_not_called()


class TestDepsCapture(TempHome):
    def test_tool_package_map_capture(self):
        self.assertEqual(deps.TOOL_PACKAGE["gnome-screenshot"],
                         "gnome-screenshot")
        self.assertEqual(deps.TOOL_PACKAGE["scrot"], "scrot")
        self.assertEqual(deps.TOOL_PACKAGE["import"], "imagemagick")
        self.assertEqual(deps.TOOL_PACKAGE["ffmpeg"], "ffmpeg")
        self.assertEqual(deps.apt_install_command("import"),
                         "sudo apt install -y imagemagick")

    def test_capture_tools_status_presence_each(self):
        with mock.patch.object(
                deps, "_which_trusted",
                side_effect=lambda t: "/usr/bin/" + t
                if t in ("scrot", "ffmpeg") else None):
            st = deps.capture_tools_status()
        self.assertEqual(st, {"gnome-screenshot": False, "scrot": True,
                              "import": False, "ffmpeg": True,
                              "screenshot_ready": True,
                              "record_ready": True})

    def test_helper_wrappers_validate(self):
        self.assertIn("not an exact package",
                      deps.helper_apt_remove("vlc; rm -rf /"))
        self.assertIn("BLOCKED",
                      deps.helper_install_deb("/etc/evil.deb"))
        self.assertIn("not a .deb",
                      deps.helper_install_deb("~/Desktop/x.txt"))
        deb = self.home / "Downloads" / "app.deb"
        deb.write_bytes(b"deb")
        with mock.patch.object(deps, "helper_installed",
                               return_value=True), \
             mock.patch.object(deps, "_run_capture") as run:
            run.return_value = subprocess.CompletedProcess(
                [], 0, "Installing app 1.0", "")
            out = deps.helper_install_deb(str(deb))
            self.assertIn("Installing app", out)
            self.assertEqual(run.call_args[0][0][-2:],
                             ["install-deb", str(deb)])
            out = deps.helper_apt_remove("vlc")
            self.assertEqual(run.call_args[0][0][-2:],
                             ["apt-remove", "vlc"])


class TestPlayMedia(TempHome):
    def test_play_vlc_direct_verified(self):
        media = self.home / "Videos" / "clip.mp4"
        media.write_bytes(b"video")
        proc = mock.Mock(pid=4242)
        proc.poll.return_value = None
        with mock.patch.object(S.shutil, "which",
                               return_value="/usr/bin/vlc"), \
             mock.patch.object(S.subprocess, "Popen",
                               return_value=proc) as popen, \
             mock.patch.object(S.time, "sleep"):
            out = S.play_media("/home/mirza/Videos/clip.mp4")
        self.assertEqual(popen.call_args[0][0], ["vlc", str(media)])
        self.assertIn("Playing", out)
        self.assertIn("pid 4242", out)
        self.assertIn(str(media), out)

    def test_play_media_guards(self):
        self.assertIn("not found", S.play_media("videos/nope.mp4"))
        self.assertIn("unknown player",
                      S.play_media("videos/x.mp4", "evilplayer"))
        secret = self.home / ".hidden.mp4"
        secret.write_bytes(b"x")
        self.assertIn("BLOCKED", S.play_media("~/.hidden.mp4"))

    def test_play_media_immediate_death_and_missing_player(self):
        media = self.home / "Music" / "song.mp3"
        media.write_bytes(b"audio")
        proc = mock.Mock(pid=1)
        proc.poll.return_value = 1
        with mock.patch.object(S.shutil, "which",
                               return_value="/usr/bin/vlc"), \
             mock.patch.object(S.subprocess, "Popen", return_value=proc), \
             mock.patch.object(S.time, "sleep"):
            self.assertIn("exited immediately",
                          S.action("play_media", "music/song.mp3"))
        with mock.patch.object(S.shutil, "which", return_value=None), \
             mock.patch.object(deps, "ensure",
                               return_value=(False, "no helper")):
            out = S.play_media("music/song.mp3")
        self.assertIn("sudo apt install -y vlc", out)


class TestPackageQueries(TempHome):
    def test_list_installed_pattern(self):
        fake = subprocess.CompletedProcess([], 0, (
            "vlc\t3.0.20\tinstall ok installed\n"
            "vlc-plugin-base\t3.0.20\tinstall ok installed\n"
            "oldpkg\t1.0\tdeinstall ok config-files\n"
            "htop\t3.2\tinstall ok installed\n"), "")
        with mock.patch.object(S.shutil, "which",
                               return_value="/usr/bin/dpkg-query"), \
             mock.patch.object(S.subprocess, "run",
                               return_value=fake) as run:
            out = S.list_installed("vlc")
            all_out = S.action("list_installed")
        self.assertIn("matching 'vlc': 2", out)
        self.assertIn("vlc 3.0.20", out)
        self.assertNotIn("oldpkg", all_out)
        self.assertIn(": 3", all_out)
        # no shell anywhere
        self.assertNotIn("shell", str(run.call_args))

    def test_which_app(self):
        fake = subprocess.CompletedProcess(
            [], 0, "vlc 3.0.20 install ok installed", "")
        with mock.patch.object(
                S.shutil, "which",
                side_effect=lambda t: f"/usr/bin/{t}"), \
             mock.patch.object(S.subprocess, "run", return_value=fake):
            out = S.which_app("vlc")
        self.assertIn("/usr/bin/vlc", out)
        self.assertIn("package: vlc 3.0.20", out)
        self.assertIn("bad app name", S.which_app("vlc; rm -rf /"))


class TestHelperVerbs(TempHome):
    def setUp(self):
        super().setUp()
        self.H = _load_helper()
        patcher = mock.patch.object(self.H.syslog, "syslog")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _sim(self, stdout, rc=0):
        return subprocess.CompletedProcess([], rc, stdout, "")

    def test_apt_remove_protected_and_nonexact_blocked(self):
        self.assertEqual(self.H.main(["h", "apt-remove", "sudo"]), 3)
        self.assertEqual(self.H.main(["h", "apt-remove", "systemd"]), 3)
        with mock.patch.object(self.H, "exact_package",
                               return_value=False):
            self.assertEqual(
                self.H.main(["h", "apt-remove", "vlc+"]), 3)

    def test_apt_remove_ok_and_not_installed(self):
        with mock.patch.object(self.H, "exact_package",
                               return_value=True), \
             mock.patch.object(
                 self.H, "_simulate",
                 return_value=self._sim("Remv vlc [3.0]\n"
                                        "Remv vlc-plugin-base [3.0]\n")), \
             mock.patch.object(self.H, "run", return_value=0) as run:
            self.assertEqual(self.H.apt_remove("vlc"), 0)
        self.assertEqual(run.call_args[0][0],
                         ["/usr/bin/apt-get", "remove", "-y", "--", "vlc"])
        with mock.patch.object(self.H, "exact_package",
                               return_value=True), \
             mock.patch.object(self.H, "_simulate",
                               return_value=self._sim("")):
            self.assertEqual(self.H.apt_remove("vlc"), 0)  # not installed

    def test_apt_remove_protected_cascade_blocked(self):
        with mock.patch.object(self.H, "exact_package",
                               return_value=True), \
             mock.patch.object(
                 self.H, "_simulate",
                 return_value=self._sim("Remv vlc [3.0]\n"
                                        "Remv network-manager [1.0]\n")), \
             mock.patch.object(self.H, "run") as run:
            self.assertEqual(self.H.apt_remove("vlc"), 3)
        run.assert_not_called()

    def test_install_deb_guards(self):
        deb = self.home / "Downloads" / "app.deb"
        deb.write_bytes(b"fake-deb")
        uid = os.getuid()
        caller = ("mirza", str(self.home), uid)
        # no caller / outside home / symlink all blocked
        with mock.patch.object(self.H, "_caller", return_value=None):
            self.assertEqual(self.H.install_deb(str(deb)), 3)
        with mock.patch.object(self.H, "_caller", return_value=caller):
            self.assertEqual(self.H.install_deb("/etc/app.deb"), 3)
            self.assertEqual(
                self.H.install_deb(str(self.home / "x.txt")), 3)
            link = self.home / "Downloads" / "link.deb"
            link.symlink_to(deb)
            self.assertEqual(self.H.install_deb(str(link)), 3)

    def test_install_deb_ok_and_protected_pkg_blocked(self):
        deb = self.home / "Downloads" / "app.deb"
        deb.write_bytes(b"fake-deb")
        caller = ("mirza", str(self.home), os.getuid())

        def fake_run(cmd, **kw):
            if cmd[0].endswith("dpkg-deb"):
                return subprocess.CompletedProcess(
                    cmd, 0, "Package: myapp\nVersion: 1.2\n"
                            "Architecture: amd64\n", "")
            raise AssertionError(cmd)

        with mock.patch.object(self.H, "_caller", return_value=caller), \
             mock.patch.object(self.H.subprocess, "run",
                               side_effect=fake_run), \
             mock.patch.object(self.H, "_simulate",
                               return_value=self._sim("Inst myapp\n")), \
             mock.patch.object(self.H, "run", return_value=0) as run:
            self.assertEqual(self.H.install_deb(str(deb)), 0)
        self.assertEqual(
            run.call_args[0][0],
            ["/usr/bin/apt-get", "install", "-y", "--no-remove",
             "--", str(deb)])

        def fake_run_protected(cmd, **kw):
            return subprocess.CompletedProcess(
                cmd, 0, "Package: sudo\nVersion: 9\nArchitecture: amd64\n",
                "")

        with mock.patch.object(self.H, "_caller", return_value=caller), \
             mock.patch.object(self.H.subprocess, "run",
                               side_effect=fake_run_protected), \
             mock.patch.object(self.H, "run") as run:
            self.assertEqual(self.H.install_deb(str(deb)), 3)
        run.assert_not_called()


class TestCopyMoveUnzip(TempHome):
    def test_copy_many_from_converted_verified(self):
        src = self.home / "grim-downloads" / "converted" / "song.mp3"
        src.write_bytes(b"converted-audio")
        out = F.copy_many([str(src)], "desktop")
        dest = self.home / "Desktop" / "song.mp3"
        self.assertIn("✅ Copied 1", out)
        self.assertEqual(dest.read_bytes(), b"converted-audio")
        # foreign-home source path also resolves
        out = F.copy_many(
            ["/home/mirza/grim-downloads/converted/song.mp3"],
            "documents")
        self.assertIn("✅ Copied 1", out)
        self.assertTrue((self.home / "Documents" / "song.mp3").is_file())

    def test_move_verified(self):
        src = self.home / "Desktop" / "a.txt"
        src.write_text("move me")
        out = F.action("move", "desktop/a.txt", "documents")
        self.assertIn("Moved", out)
        self.assertFalse(src.exists())
        self.assertEqual(
            (self.home / "Documents" / "a.txt").read_text(), "move me")

    def test_unzip_repeat_already_unzipped_honest(self):
        zpath = self.home / "Desktop" / "pack.zip"
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr("a.txt", "hello")
            z.writestr("sub/b.txt", "world")
        out1 = F.action("unzip", "desktop/pack.zip")
        self.assertIn("Unzipped ->", out1)
        out_dir = self.home / "Desktop" / "pack"
        self.assertEqual((out_dir / "a.txt").read_text(), "hello")
        # second unzip of the same zip: honest idempotent report
        out2 = F.action("unzip", "desktop/pack.zip")
        self.assertIn("Already unzipped", out2)
        self.assertIn(str(out_dir), out2)
        self.assertIn("would overwrite", out2)
        self.assertEqual((out_dir / "sub" / "b.txt").read_text(), "world")

    def test_unzip_conflicting_existing_still_refused(self):
        zpath = self.home / "Desktop" / "pack.zip"
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr("a.txt", "new content")
        out_dir = self.home / "Desktop" / "pack"
        out_dir.mkdir()
        (out_dir / "a.txt").write_text("different old content")
        out = F.action("unzip", "desktop/pack.zip")
        self.assertIn("would overwrite", out)
        self.assertNotIn("Already unzipped", out)
        self.assertEqual((out_dir / "a.txt").read_text(),
                         "different old content")


if __name__ == "__main__":
    unittest.main()
