"""remote_recovery + monitor_custom + installer_ipc tests.
Mocked _runner only; HOME is a temp dir. No real ssh/disk/gsettings.
Run: python3 -m unittest tests.test_dept_remote_mon_inst"""
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hands import installer_ipc as II  # noqa: E402
from hands import monitor_custom as MC  # noqa: E402
from hands import remote_recovery as RR  # noqa: E402


class FakeRunner:
    def __init__(self, routes=()):
        self.routes = list(routes)
        self.calls = []

    def __call__(self, cmd, timeout):
        self.calls.append((list(cmd), timeout))
        for match, result in self.routes:
            ok = match(cmd) if callable(match) \
                else list(cmd[:len(match)]) == list(match)
            if ok:
                return result(cmd) if callable(result) else result
        return 127, "", f"{cmd[0]}: command not found"


def run(mod, routes, action, target="", text=""):
    fake = FakeRunner(routes)
    with mock.patch.object(mod, "_runner", fake):
        out = mod.action(action, target, text)
    return out, fake


class DeptBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.env = mock.patch.dict(
            os.environ, {"HOME": str(self.home), "DISPLAY": ":0"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()


class TestClassification(DeptBase):
    def test_action_sets_and_confirm(self):
        self.assertEqual(len(RR.ACTIONS), 13)
        self.assertEqual(len(MC.ACTIONS), 15)
        self.assertEqual(len(II.ACTIONS), 11)
        for mod in (RR, MC, II):
            self.assertEqual(len(set(mod.ACTIONS)), len(mod.ACTIONS))
            self.assertTrue(mod.READ_ONLY <= set(mod.ACTIONS))
            self.assertTrue(mod.CONFIRM_ACTIONS <= set(mod.ACTIONS))
            self.assertFalse(mod.READ_ONLY & mod.CONFIRM_ACTIONS)
            for a in mod.CONFIRM_ACTIONS:
                self.assertTrue(mod.needs_confirm(a), a)
            for a in mod.READ_ONLY:
                self.assertFalse(mod.needs_confirm(a), a)
        self.assertEqual(RR.CONFIRM_ACTIONS, frozenset({
            "sftp_list", "cleanup_run", "backup_home",
            "restore_backup", "service_recovery"}))
        self.assertEqual(MC.CONFIRM_ACTIONS,
                         frozenset({"shortcut_add"}))
        # bootable_create ALWAYS confirms; nothing else here does.
        self.assertEqual(II.CONFIRM_ACTIONS,
                         frozenset({"bootable_create"}))
        self.assertTrue(II.needs_confirm(" BOOTABLE_CREATE "))

    def test_unknown_routing_no_runner(self):
        for mod in (RR, MC, II):
            out, fake = run(mod, [], "rm_rf_everything")
            self.assertTrue(out.startswith("ERROR"), out)
            self.assertEqual(fake.calls, [])

    def test_absent_skip_vs_error(self):
        for mod, a, t in ((RR, "updates_check", ""),
                          (RR, "crash_logs", ""),
                          (MC, "theme_info", ""),
                          (MC, "dock_info", ""),
                          (MC, "shortcut_list", ""),
                          (II, "usb_list", ""),
                          (II, "dbus_services", ""),
                          (II, "portal_info", "")):
            out, _ = run(mod, [], a, t)
            self.assertTrue(out.startswith("SKIP:"), (a, out))
        out, _ = run(RR, [], "service_recovery", "cups")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertNotIn("SKIP", out)


class TestRemoteSsh(DeptBase):
    def setUp(self):
        super().setUp()
        ssh = self.home / ".ssh"
        ssh.mkdir()
        (ssh / "config").write_text(
            "Host myserver\n  HostName secret.example.com\n"
            "  User hiddenuser\n  IdentityFile ~/.ssh/id_secret\n"
            "Host *.example.com\n  User wild\n"
            "Host backup-box\n  HostName 10.0.0.5\n")

    def test_hosts_names_only(self):
        out, fake = run(RR, [], "ssh_hosts")
        self.assertIn("myserver", out)
        self.assertIn("backup-box", out)
        for leaked in ("secret.example.com", "hiddenuser",
                       "id_secret", "10.0.0.5", "*.example.com"):
            self.assertNotIn(leaked, out)
        self.assertEqual(fake.calls, [])

    def test_ssh_test_batchmode_and_unknown_alias(self):
        out, fake = run(RR, [(("ssh",), (0, "grim-ok\n", ""))],
                        "ssh_test", "myserver")
        self.assertIn("reachable", out)
        self.assertIn("BatchMode=yes", fake.calls[0][0])
        out, fake = run(RR, [], "ssh_test", "evil.example.com")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.calls, [])
        out, fake = run(RR, [], "ssh_test", "myserver; reboot")
        self.assertIn("invalid", out)
        self.assertEqual(fake.calls, [])

    def test_sftp_list_batch_and_path_guard(self):
        seen = {}
        def sftp(cmd):
            seen["batch"] = Path(cmd[2]).read_text()
            seen["cmd"] = cmd
            return 0, "-rw-r--r-- 1 u g 10 Jan 1 file.txt\n", ""
        out, _ = run(RR, [(("sftp",), sftp)], "sftp_list",
                     "myserver:/home/user/docs")
        self.assertIn("file.txt", out)
        self.assertEqual(seen["batch"], "ls -la /home/user/docs\n")
        self.assertIn("BatchMode=yes", seen["cmd"])
        out, fake = run(RR, [], "sftp_list", "myserver:/x; rm -rf /")
        self.assertIn("invalid", out)
        self.assertEqual(fake.calls, [])

    def test_remote_status_local_and_remote(self):
        out, _ = run(RR, [], "remote_status")
        self.assertIn("load", out)
        out, fake = run(
            RR, [(("ssh",), (0, "srv1\nLinux 6.8\nup 3 days\n", ""))],
            "remote_status", "backup-box")
        self.assertIn("srv1", out)
        # remote command is a fixed constant, no user interpolation
        self.assertEqual(fake.calls[0][0][-1],
                         "hostname; uname -sr; uptime")


class TestRemoteRecovery(DeptBase):
    def test_updates_and_repair_check(self):
        out, _ = run(RR, [(("apt", "list"),
                           (0, "Listing... Done\n"
                               "htop/noble 3.3 amd64\n", ""))],
                     "updates_check")
        self.assertIn("Updates pending (1)", out)
        routes = [(("dpkg", "--audit"), (0, "", "")),
                  (("apt-get", "-s"), (0, "0 upgraded\n", ""))]
        out, _ = run(RR, routes, "package_repair_check")
        self.assertIn("health: OK", out)
        routes[0] = (("dpkg", "--audit"),
                     (0, "htop is only half configured\n", ""))
        out, _ = run(RR, routes, "package_repair_check")
        self.assertIn("needs attention", out)
        self.assertIn("no repair was run", out)

    def test_cleanup_safe_list_only(self):
        cache = self.home / ".cache" / "grim"
        cache.mkdir(parents=True)
        (cache / "junk.bin").write_bytes(b"x" * 2048)
        trash = self.home / ".local" / "share" / "Trash"
        (trash / "files").mkdir(parents=True)
        (trash / "info").mkdir(parents=True)
        old = trash / "files" / "old.txt"
        old.write_bytes(b"y" * 1024)
        (trash / "info" / "old.txt.trashinfo").write_text("x")
        recent = trash / "files" / "recent.txt"
        recent.write_bytes(b"z" * 512)
        old_time = time.time() - 40 * 86400
        os.utime(old, (old_time, old_time))
        keep = self.home / "keep.txt"
        keep.write_text("precious")

        out, _ = run(RR, [], "cleanup_scan")
        self.assertIn("reclaimable", out)
        self.assertTrue(old.exists())  # scan deletes nothing

        out, fake = run(RR, [], "cleanup_run", "/etc")
        self.assertIn("invalid cleanup scope", out)
        self.assertTrue(old.exists())

        out, _ = run(RR, [], "cleanup_run", "all")
        self.assertIn("freed", out)
        self.assertIn("verified", out)
        self.assertFalse(old.exists())
        self.assertFalse((trash / "info"
                          / "old.txt.trashinfo").exists())
        self.assertTrue(recent.exists())   # too new: kept
        self.assertTrue(keep.exists())     # outside safe list: kept
        self.assertEqual(list(cache.iterdir()), [])

    def test_backup_and_restore_roundtrip(self):
        proj = self.home / "proj"
        (proj / "sub").mkdir(parents=True)
        (proj / "a.txt").write_text("alpha")
        (proj / "sub" / "b.txt").write_text("beta")
        out, _ = run(RR, [], "backup_home", "proj")
        self.assertIn("Backup verified", out)
        archives = list((self.home / "grim-downloads").glob("*.tar.gz"))
        self.assertEqual(len(archives), 1)
        out, _ = run(RR, [], "restore_backup",
                     str(archives[0].relative_to(self.home)),
                     "restored")
        self.assertIn("Restore verified: 2 file(s)", out)
        self.assertEqual(
            (self.home / "restored" / "proj" / "a.txt").read_text(),
            "alpha")
        # second restore would overwrite -> refused
        out, _ = run(RR, [], "restore_backup",
                     str(archives[0].relative_to(self.home)),
                     "restored")
        self.assertIn("overwrite", out)

    def test_backup_outside_home_rejected(self):
        out, fake = run(RR, [], "backup_home", "/etc")
        self.assertIn("invalid", out)
        out, _ = run(RR, [], "backup_home", "../outside")
        self.assertIn("invalid", out)

    def _craft_archive(self, members):
        path = self.home / "evil.tar.gz"
        with tarfile.open(path, "w:gz") as tar:
            for name, data, link in members:
                info = tarfile.TarInfo(name)
                if link:
                    info.type = tarfile.SYMTYPE
                    info.linkname = link
                    tar.addfile(info)
                else:
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
        return path

    def test_restore_traversal_and_symlink_refused(self):
        self._craft_archive([("../evil.txt", b"pwn", None)])
        out, _ = run(RR, [], "restore_backup", "evil.tar.gz",
                     "dest1")
        self.assertIn("unsafe archive member", out)
        self.assertFalse((self.home / "evil.txt").exists())
        self.assertFalse((self.home / "dest1").exists())

        self._craft_archive([("link", b"", "/etc/passwd")])
        out, _ = run(RR, [], "restore_backup", "evil.tar.gz",
                     "dest2")
        self.assertIn("unsafe archive member", out)
        self.assertFalse((self.home / "dest2").exists())

        self._craft_archive([("/abs.txt", b"x", None)])
        out, _ = run(RR, [], "restore_backup", "evil.tar.gz",
                     "dest3")
        self.assertIn("unsafe archive member", out)

    def test_crash_logs_and_service_recovery(self):
        routes = [(("journalctl",),
                   (0, "Dec 19 host kernel: EDAC error\n", "")),
                  (("coredumpctl",),
                   (0, "Sat 2026-12-19 10:00:00 PKT 123 1000 "
                       "1000 SIGSEGV present /usr/bin/app\n", ""))]
        out, _ = run(RR, routes, "crash_logs")
        self.assertIn("EDAC", out)
        self.assertIn("coredumps", out)

        def systemctl(cmd):
            if "cat" in cmd:
                return 0, "[Service]\n", ""
            if "is-active" in cmd:
                return 0, "active\n", ""
            return 0, "", ""
        out, fake = run(RR, [(("systemctl",), systemctl)],
                        "service_recovery", "grim-agent")
        self.assertIn("grim-agent.service (user) restarted", out)
        self.assertIn("--user", fake.calls[1][0])
        out, fake = run(RR, [], "service_recovery", "x; reboot")
        self.assertIn("invalid", out)
        self.assertEqual(fake.calls, [])

    def test_diagnostics_full_aggregates(self):
        routes = [(("systemctl", "--failed"), (0, "", "")),
                  (("apt", "list"), (0, "Listing... Done\n", "")),
                  (("journalctl",), (0, "", ""))]
        out, _ = run(RR, routes, "diagnostics_full")
        self.assertIn("Diagnostics", out)
        self.assertIn("failed units: none", out)
        self.assertIn("updates pending: 0", out)
        self.assertLessEqual(len(out), 1200)


def gsettings_fake(home):
    """Stateful gsettings + fc-list + ps + systemctl fake."""
    wall = home / "wall.jpg"
    wall.write_bytes(b"jpg")
    state = {
        ("org.gnome.desktop.interface", "gtk-theme"): "'Yaru'",
        ("org.gnome.desktop.interface", "color-scheme"):
            "'prefer-dark'",
        ("org.gnome.desktop.interface", "icon-theme"): "'Yaru'",
        ("org.gnome.desktop.interface", "cursor-theme"): "'Yaru'",
        ("org.gnome.desktop.interface", "font-name"): "'Ubuntu 11'",
        ("org.gnome.desktop.interface", "enable-animations"): "true",
        ("org.gnome.desktop.background", "picture-uri"):
            f"'file://{wall}'",
        ("org.gnome.desktop.background", "picture-uri-dark"):
            f"'file://{wall}'",
        ("org.gnome.shell", "enabled-extensions"):
            "['dash-to-dock@micxgx.gmail.com']",
        ("org.gnome.desktop.wm.preferences", "button-layout"):
            "':minimize,maximize,close'",
        ("org.gnome.desktop.interface", "clock-show-weekday"): "true",
        ("org.gnome.shell.extensions.dash-to-dock",
         "dock-position"): "'LEFT'",
        ("org.gnome.shell.extensions.dash-to-dock",
         "dock-fixed"): "true",
        ("org.gnome.shell.extensions.dash-to-dock",
         "autohide"): "false",
        ("org.gnome.shell.extensions.dash-to-dock",
         "intellihide"): "true",
        ("org.gnome.settings-daemon.plugins.media-keys",
         "custom-keybindings"): "[]",
    }

    def route(cmd):
        if cmd[0] == "gsettings":
            verb, schema, key = cmd[1], cmd[2], cmd[3]
            if verb == "get":
                if (schema, key) in state:
                    return 0, state[(schema, key)] + "\n", ""
                return 1, "", f"No such schema {schema!r}"
            value = cmd[4]
            # gsettings stores strings quoted, bools/lists raw
            if value.startswith("[") or value in ("true", "false"):
                state[(schema, key)] = value
            else:
                state[(schema, key)] = f"'{value}'"
            return 0, "", ""
        if cmd[0] == "fc-list":
            return 0, "Ubuntu\nDejaVu Sans\n", ""
        if cmd[0] == "ps":
            return 0, ("  PID COMM %CPU %MEM\n"
                       "  123 gnome-shell 12.0 3.0\n"
                       "  456 firefox 5.0 8.0\n"), ""
        if cmd[0] == "systemctl":
            return 0, "", ""
        if cmd[0] == "wmctrl":
            return 0, "0  * DG: 1920x1080  ws1\n1  - DG: 1x1 ws2\n", ""
        return 127, "", f"{cmd[0]}: command not found"

    return route, state


class TestMonitor(DeptBase):
    def setUp(self):
        super().setUp()
        (self.home / ".themes" / "ZorinBlue").mkdir(parents=True)
        icons = self.home / ".icons"
        (icons / "Papirus").mkdir(parents=True)
        (icons / "Papirus" / "index.theme").write_text("[Icon Theme]")
        (icons / "Bibata" / "cursors").mkdir(parents=True)
        self.route, self.state = gsettings_fake(self.home)
        self.routes = [(lambda c: True, self.route)]

    def test_snapshot_and_alerts(self):
        out, _ = run(MC, self.routes, "monitor_snapshot")
        self.assertIn("CPU load", out)
        self.assertIn("gnome-shell", out)
        out, _ = run(MC, self.routes, "alerts_list")
        self.assertTrue(out.startswith("✅") or "Alerts" in out, out)

    def test_metrics_history_record_and_last(self):
        out, _ = run(MC, self.routes, "metrics_history")
        self.assertIn("recorded", out)
        out, _ = run(MC, self.routes, "metrics_history", "last")
        self.assertIn("last 1 of 1", out)
        out, _ = run(MC, self.routes, "metrics_history", "bogus")
        self.assertIn("invalid", out)

    def test_theme_icon_cursor_font_set_verified(self):
        out, _ = run(MC, self.routes, "theme_info")
        self.assertIn("GTK theme: Yaru", out)
        out, _ = run(MC, self.routes, "theme_set", "ZorinBlue")
        self.assertIn("GTK theme set to ZorinBlue (verified)", out)
        out, fake = run(MC, self.routes, "theme_set", "NotInstalled")
        self.assertIn("not installed", out)
        out, _ = run(MC, self.routes, "theme_set", "prefer-light")
        self.assertIn("Color scheme set to prefer-light", out)
        out, _ = run(MC, self.routes, "icon_theme_set", "Papirus")
        self.assertIn("Icon theme set to Papirus (verified)", out)
        out, _ = run(MC, self.routes, "cursor_theme_set", "Bibata")
        self.assertIn("Cursor theme set to Bibata (verified)", out)
        out, _ = run(MC, self.routes, "font_set", "DejaVu Sans", "12")
        self.assertIn("font set to DejaVu Sans 12 (verified)", out)
        out, _ = run(MC, self.routes, "font_set", "NoSuchFont", "12")
        self.assertIn("not installed", out)
        out, fake = run(MC, self.routes, "theme_set", "../etc")
        self.assertIn("invalid", out)
        self.assertEqual(fake.calls, [])

    def test_wallpaper_layout_dock_custom(self):
        out, _ = run(MC, self.routes, "wallpaper_info")
        self.assertIn("wall.jpg", out)
        out, _ = run(MC, self.routes, "layout_info")
        self.assertIn("dash-to-dock", out)
        self.assertIn("workspaces: 2", out)
        out, _ = run(MC, self.routes, "dock_info")
        self.assertIn("dash-to-dock", out)
        self.assertIn("dock-position=LEFT", out)
        out, _ = run(MC, self.routes, "custom_status")
        self.assertIn("Custom shortcuts: 0", out)
        self.assertLessEqual(len(out), 1200)

    def test_shortcut_add_list_and_guards(self):
        out, _ = run(MC, self.routes, "shortcut_list")
        self.assertIn("none defined", out)
        out, _ = run(MC, self.routes, "shortcut_add", "Terminal",
                     "<Super>t|gnome-terminal")
        self.assertIn("Shortcut added (verified)", out)
        out, _ = run(MC, self.routes, "shortcut_list")
        self.assertIn("Terminal [<Super>t] -> gnome-terminal", out)
        for target, text in (("Bad;Name", "<Super>x|gedit"),
                             ("Ok", "Super+x|gedit"),
                             ("Ok", "<Super>x|gedit; rm -rf /"),
                             ("Ok", "<Super>x|$(reboot)")):
            out, fake = run(MC, self.routes, "shortcut_add",
                            target, text)
            self.assertIn("invalid", out, (target, text, out))
            self.assertEqual(fake.calls, [])

    def test_animation_toggle(self):
        out, _ = run(MC, self.routes, "animation_toggle")
        self.assertIn("Animations OFF (verified)", out)
        out, _ = run(MC, self.routes, "animation_toggle", "on")
        self.assertIn("Animations ON (verified)", out)
        out, fake = run(MC, self.routes, "animation_toggle", "fast")
        self.assertIn("invalid", out)
        self.assertEqual(fake.calls, [])


def lsblk_json(devices):
    return json.dumps({"blockdevices": devices})


def disk(name, size=32_000_000_000, rm=True, tran="usb", mounts=None,
         children=None, model="SanDisk Ultra"):
    return {"name": name, "path": f"/dev/{name}", "size": size,
            "type": "disk", "rm": rm, "tran": tran, "model": model,
            "fstype": None, "mountpoints": mounts or [None],
            "children": children or []}


def part(name, fstype="vfat", mounts=None, size=500_000_000):
    return {"name": name, "path": f"/dev/{name}", "size": size,
            "type": "part", "rm": True, "tran": "usb", "model": None,
            "fstype": fstype, "mountpoints": mounts or [None]}


class TestInstallerIso(DeptBase):
    def setUp(self):
        super().setUp()
        self.iso = self.home / "zorin.iso"
        self.iso.write_bytes(b"ISOIMAGE" * 1000)
        self.digest = hashlib.sha256(
            self.iso.read_bytes()).hexdigest()

    def test_iso_info_and_verify_temp_file(self):
        out, _ = run(II, [(("file",),
                           (0, "ISO 9660 CD-ROM filesystem data\n",
                            ""))], "iso_info", "zorin.iso")
        self.assertIn("ISO:", out)
        self.assertIn("ISO 9660", out)
        out, _ = run(II, [], "iso_verify", "zorin.iso", self.digest)
        self.assertIn("sha256 matches", out)
        out, _ = run(II, [], "iso_verify", "zorin.iso", "0" * 64)
        self.assertIn("MISMATCH", out)
        out, fake = run(II, [], "iso_verify", "zorin.iso", "nothex")
        self.assertIn("invalid", out)
        out, _ = run(II, [], "iso_info", "/etc/passwd.iso")
        self.assertIn("invalid", out)

    def test_usb_and_partition_list(self):
        devices = [disk("sdb", children=[part("sdb1")]),
                   disk("nvme0n1", rm=False, tran="nvme",
                        children=[part("nvme0n1p2", "ext4", ["/"])])]
        routes = [(("lsblk",), (0, lsblk_json(devices), ""))]
        out, _ = run(II, routes, "usb_list")
        self.assertIn("/dev/sdb", out)
        self.assertNotIn("nvme0n1", out)
        out, _ = run(II, routes, "partition_list")
        self.assertIn("nvme0n1p2", out)
        self.assertIn("mounted at /", out)


class TestBootableGuards(DeptBase):
    def setUp(self):
        super().setUp()
        self.iso = self.home / "zorin.iso"
        self.iso.write_bytes(b"ISOIMAGE" * 1000)

    def _routes(self, devices):
        return [(("lsblk",), (0, lsblk_json(devices), ""))]

    def test_system_disk_refused(self):
        devices = [disk("sda", rm=False, tran="sata",
                        children=[part("sda2", "ext4", ["/"])])]
        out, _ = run(II, self._routes(devices), "bootable_create",
                     "zorin.iso", "/dev/sda")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("system", out)
        self.assertIn("refused", out)

    def test_non_removable_and_mounted_and_partition_refused(self):
        devices = [disk("sda", rm=False, tran="sata")]
        out, _ = run(II, self._routes(devices), "bootable_create",
                     "zorin.iso", "/dev/sda")
        self.assertIn("not removable", out)

        devices = [disk("sdb", children=[
            part("sdb1", "vfat", ["/media/user/USB"])])]
        out, _ = run(II, self._routes(devices), "bootable_create",
                     "zorin.iso", "/dev/sdb")
        self.assertIn("mounted", out)

        out, fake = run(II, [], "bootable_create", "zorin.iso",
                        "/dev/sdb1")
        self.assertIn("invalid", out)
        self.assertEqual(fake.calls, [])

        devices = [disk("sdb", size=1000)]
        out, _ = run(II, self._routes(devices), "bootable_create",
                     "zorin.iso", "/dev/sdb")
        self.assertIn("larger than", out)

    def test_no_helper_honest_manual_command(self):
        devices = [disk("sdb")]
        with mock.patch.object(II, "HELPER_PATH",
                               str(self.home / "no-helper")):
            out, fake = run(II, self._routes(devices),
                            "bootable_create", "zorin.iso", "/dev/sdb")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("sudo dd if=", out)
        self.assertIn("of=/dev/sdb", out)
        self.assertIn("ERASES /dev/sdb", out)
        # Grim itself never ran dd/sudo
        self.assertFalse(any(c[0][0] in ("dd", "sudo")
                             for c in fake.calls))

    def test_helper_blocked_verb_manual_command(self):
        helper = self.home / "grim-helper"
        helper.write_text("#!/bin/sh\n")
        helper.chmod(0o755)
        routes = self._routes([disk("sdb")]) + [
            (("sudo",), (3, "", "BLOCKED: action not allowlisted"))]
        with mock.patch.object(II, "HELPER_PATH", str(helper)):
            out, fake = run(II, routes, "bootable_create",
                            "zorin.iso", "/dev/sdb")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("sudo dd if=", out)
        sudo_cmd = [c[0] for c in fake.calls if c[0][0] == "sudo"][0]
        self.assertEqual(sudo_cmd[:3], ["sudo", "-n", str(helper)])
        self.assertEqual(sudo_cmd[3], "bootable-create")

    def test_helper_success_verified_and_mismatch(self):
        helper = self.home / "grim-helper"
        helper.write_text("#!/bin/sh\n")
        helper.chmod(0o755)
        routes = self._routes([disk("sdb")]) + [
            (("sudo",), (0, "written\n", ""))]
        with mock.patch.object(II, "HELPER_PATH", str(helper)), \
                mock.patch.object(II, "_read_prefix",
                                  lambda p, n=1048576: b"HEAD"):
            out, _ = run(II, routes, "bootable_create",
                         "zorin.iso", "/dev/sdb")
        self.assertIn("verified: header matches", out)

        def bad_prefix(path, n=1048576):
            return b"ISO!" if str(path).endswith(".iso") else b"JUNK"
        with mock.patch.object(II, "HELPER_PATH", str(helper)), \
                mock.patch.object(II, "_read_prefix", bad_prefix):
            out, _ = run(II, routes, "bootable_create",
                         "zorin.iso", "/dev/sdb")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("did NOT verify", out)

    def test_lsblk_absent_refuses_blind_write(self):
        out, _ = run(II, [], "bootable_create", "zorin.iso",
                     "/dev/sdb")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("refusing to write blind", out)


class TestInstallerIpc(DeptBase):
    def test_bootloader_and_external_os(self):
        sample = ("BootCurrent: 0001\nBootOrder: 0001,0002\n"
                  "Boot0001* zorin HD(1,GPT)/File(\\EFI\\zorin)\n"
                  "Boot0002* Windows Boot Manager HD(1,GPT)\n")
        out, _ = run(II, [(("efibootmgr",), (0, sample, ""))],
                     "bootloader_info")
        self.assertIn("boot current: 0001", out)
        self.assertIn("zorin", out)
        out, _ = run(II, [(("os-prober",),
                           (0, "/dev/sda3:Windows 11:Windows:chain\n",
                            ""))], "external_os_list")
        self.assertIn("Windows 11 on /dev/sda3", out)

    def test_dbus_name_validation(self):
        for bad in ("org.freedesktop", "1org.freedesktop.DBus",
                    "org.freedesktop.DBus; reboot", "no-dots",
                    "org..DBus", "-org.freedesktop.DBus",
                    "org.freedesktop.DBus$(id)"):
            if bad == "org.freedesktop":
                continue  # two elements: actually valid
            out, fake = run(II, [], "dbus_introspect", bad)
            self.assertIn("invalid", out, (bad, out))
            self.assertEqual(fake.calls, [], bad)
        self.assertTrue(II._valid_dbus_name("org.freedesktop.DBus"))
        self.assertFalse(II._valid_dbus_name("org.1bad.DBus"))

    def test_dbus_services_introspect_portal_ipc(self):
        def gdbus(cmd):
            joined = " ".join(cmd)
            if "ListNames" in joined:
                return 0, ("(['org.freedesktop.DBus', "
                           "'org.gnome.Shell', ':1.42'],)\n"), ""
            if "portal" in joined:
                return 0, ("node /org/freedesktop/portal/desktop {\n"
                           "  interface org.freedesktop.portal."
                           "Screenshot {\n  };\n"
                           "  interface org.freedesktop.portal."
                           "Notification {\n  };\n};\n"), ""
            return 0, ("node / {\n  interface org.freedesktop.DBus "
                       "{\n  };\n  interface org.freedesktop.DBus."
                       "Introspectable {\n  };\n};\n"), ""
        routes = [(("gdbus",), gdbus)]
        out, _ = run(II, routes, "dbus_services")
        self.assertIn("services (2)", out)
        self.assertNotIn(":1.42", out)
        out, _ = run(II, routes, "dbus_services", "bogus")
        self.assertIn("invalid", out)
        out, fake = run(II, routes, "dbus_introspect",
                        "org.freedesktop.DBus", "system /")
        self.assertIn("interfaces (2)", out)
        self.assertIn("--system", fake.calls[0][0])
        out, _ = run(II, routes, "portal_info")
        self.assertIn("Screenshot", out)
        self.assertIn("Notification", out)
        out, _ = run(II, routes, "ipc_status")
        self.assertIn("D-Bus session: reachable", out)
        self.assertIn("xdg-desktop-portal interfaces", out)
        self.assertLessEqual(len(out), 1200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
