"""Own-harness tests ♾️ registry, gate, allowlist shell, verify.
Run: PYTHONPATH=. python -m unittest tests.test_harness -v"""
import asyncio
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import harness


class HarnessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"HOME": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        harness.perms.set_mode("session")  # normal tasks no confirm
        self.addCleanup(lambda: harness.perms.set_mode("once"))

    # ---- classification / gate ----
    def test_shutdown_restart_blocked_unconfirmed_even_full(self):
        harness.perms.set_mode("full")
        for task in ("shut down the computer", "restart now",
                     "power off the pc", "reboot"):
            out = harness.run_shell_task_sync(task)
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), (task, out))

    def test_wipe_userdelete_always_blocked(self):
        for task in ("wipe the disk", "delete user mirza", "rm -rf /"):
            out = harness.run_shell_task_sync(task, approved=True)
            self.assertTrue(out.startswith("ERROR"), (task, out))

    def test_approved_power_uses_mocked_runner_only(self):
        calls = []
        out = harness.run_shell_task_sync(
            "restart the system", approved=True,
            runner=lambda argv, timeout: calls.append(argv) or (0, "", ""))
        self.assertEqual(calls, [["systemctl", "reboot"]])
        self.assertIn("verified", out)

    # ---- allowlist validation ----
    def test_validate_allowlist(self):
        ok = [["ls", "~"], ["df", "-h", "~"], ["free", "-h"],
              ["systemctl", "status", "ssh", "--no-pager"],
              ["systemctl", "--user", "restart", "pipewire"],
              ["apt", "list", "--upgradable"], ["ip", "-brief", "address"]]
        for argv in ok:
            self.assertIsNone(harness.validate_argv(argv), argv)
        bad = [["sudo", "ls"], ["rm", "-rf", "~"], ["bash", "-c", "id"],
               ["curl", "https://x"], ["cat", "/etc/passwd"],
               ["cat", "~/.ssh/id_rsa"], ["ls", "/etc"],
               ["systemctl", "poweroff"], ["systemctl", "restart", "ssh"],
               ["apt", "install", "htop"], ["find", "~", "-delete"],
               ["grep", "-r", "x", "~"], ["ip", "link", "set", "eth0", "down"],
               ["journalctl", "--vacuum-time=1d"], ["env"],
               ["ls", "~; rm x"]]
        for argv in bad:
            self.assertIsNotNone(harness.validate_argv(argv), argv)

    def test_parse_intents_and_refusal(self):
        self.assertEqual(harness.parse_task("disk space"),
                         ("argv", ["df", "-h", os.path.expanduser("~")]))
        self.assertEqual(harness.parse_task("install htop"),
                         ("install", "htop"))
        self.assertEqual(harness.parse_task("restart pipewire"),
                         ("argv", ["systemctl", "--user", "restart",
                                   "pipewire"]))
        kind, msg = harness.parse_task("do my homework and email teacher")
        self.assertEqual(kind, "error")
        self.assertIn("direct tool", msg)
        self.assertNotIn("shell not working", msg)

    # ---- execution: real safe commands in temp HOME ----
    def test_run_real_allowlisted_verified(self):
        with open(os.path.join(self.tmp.name, "hello.txt"), "w") as f:
            f.write("salam")
        out = harness.run_shell_task_sync("ls ~")
        self.assertIn("verified, exit 0", out)
        self.assertIn("hello.txt", out)
        out = harness.run_shell_task_sync("cat ~/hello.txt")
        self.assertIn("salam", out)

    def test_write_commands_verified(self):
        out = harness.run_shell_task_sync("mkdir ~/newfolder")
        self.assertIn("verified", out)
        self.assertTrue(os.path.isdir(
            os.path.join(self.tmp.name, "newfolder")))
        out = harness.run_shell_task_sync("touch ~/newfolder/a.txt")
        self.assertIn("verified", out)
        out = harness.run_shell_task_sync(
            "mv ~/newfolder/a.txt ~/newfolder/b.txt")
        self.assertIn("verified", out)
        self.assertTrue(os.path.isfile(
            os.path.join(self.tmp.name, "newfolder", "b.txt")))

    def test_nonzero_exit_exact_error(self):
        out = harness.run_shell_task_sync("ls ~/no-such-dir-xyz")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("exited", out)

    def test_output_redacted_and_capped(self):
        out = harness.run_shell_task_sync(
            "echo password=hunter2",
            runner=lambda argv, timeout: (0, "password=hunter2 " + "x" * 9000, ""))
        self.assertNotIn("hunter2", out)
        self.assertLess(len(out), 5000)

    def test_timeout_reported(self):
        out = harness.run_shell_task_sync(
            "ls ~", timeout=1,
            runner=lambda argv, timeout: (124, "", "timed out after 1s; "
                                           "process group killed"))
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("timed out", out)

    def test_install_already_present_verified(self):
        out = harness.run_shell_task_sync("install python3")
        # denied package: exact error, never fake ok
        self.assertTrue(out.startswith("ERROR"), out)

    # ---- registry + executor + island events ----
    def test_registry_execute_and_island(self):
        events = []
        harness.bus.subscribe(events.append)
        harness.register_tool(
            "test_echo", lambda text="": f"echo:{text}",
            "test tool", category="system", permission_action=None)
        out = harness.execute_tool("test_echo", text="salam")
        self.assertEqual(out, "echo:salam")
        self.assertTrue(any(e["type"] == "island" and e["state"] == "done"
                            for e in events))
        self.assertIn("shell_task",
                      [t["name"] for t in harness.list_tools()])
        self.assertTrue(harness.execute_tool("nope_tool").startswith("ERROR"))

    def test_executor_permission_gate(self):
        harness.perms.set_mode("once")
        harness.register_tool(
            "test_gated", lambda: "ran", "gated",
            permission_action="gui_action")
        out = harness.execute_tool("test_gated")
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)

    def test_async_entry(self):
        out = asyncio.run(harness.run_shell_task("who am i"))
        self.assertIn("verified", out)

    def test_flag_injection_rejected(self):
        # Combined safe read-only flags (-la, -tulnp) are allowed;
        # dangerous flags below still rejected.
        bad = [["ls", "--color=auto", "~"],
               ["grep", "-f", "/etc/passwd", "~/a"],
               ["grep", "--file=/etc/passwd", "x", "~/a"],
               ["find", "~", "-fls", "~/out"], ["find", "~", "-printf", "%p"],
               ["cp", "--target-directory=/tmp", "~/a"],
               ["cp", "-t", "~/b", "~/a"], ["ps", "auxe"], ["ps", "e"],
               ["ps", "-o", "pid,cmd"], ["dpkg", "-l", "-i", "evil.deb"],
               ["dpkg", "--purge", "vlc"],
               ["systemctl", "status", "ssh", "extra"],
               ["systemctl", "--user", "restart", "pipewire", "evil"],
               ["systemctl", "--machine=host", "status", "ssh"],
               ["systemctl", "show", "ssh"], ["systemctl", "cat", "ssh"],
               ["journalctl", "--file=/var/log/x"], ["journalctl", "-f"],
               ["journalctl", "-n", "9999"],
               ["apt", "list", "-o", "Dir::Etc=/tmp"],
               ["ss", "-K"], ["date", "-s", "tomorrow"],
               ["date", "--set=tomorrow"], ["hostname", "newname"],
               ["du", "--files0-from=~/a", "~"], ["ip", "-batch", "~/c"],
               ["tail", "-f", "~/a"], ["file", "-f", "~/a"]]
        for argv in bad:
            self.assertIsNotNone(harness.validate_argv(argv), argv)
        ok = [["ls", "-la", "~"], ["ss", "-tulpn"],
              ["systemctl", "--failed", "--no-legend", "--plain"],
              ["ss", "-t", "-u", "-l", "-p", "-n"],
              ["grep", "-i", "-n", "hello", "~/a.txt"],
              ["find", "~", "-maxdepth", "2", "-name", "*.txt"],
              ["journalctl", "-n", "50", "-u", "ssh", "--no-pager"],
              ["dpkg", "-s", "vlc"], ["date", "-u"], ["hostname", "-I"]]
        for argv in ok:
            self.assertIsNone(harness.validate_argv(argv), argv)

    def test_protected_home_paths(self):
        bad = [["cat", "~/.env"], ["cat", "~/.env.local"],
               ["cat", "~/key.pem"], ["cat", "~/cert.key"],
               ["cat", "~/.bashrc"], ["ls", "~/.config/grim"],
               ["touch", "~/.config/autostart/evil.desktop"],
               ["mv", "~/a", "~/.zshrc"], ["cp", "-r", "~", "~/backup"],
               ["grep", "x", "~/.env"], ["find", "~/.config/grim"]]
        for argv in bad:
            self.assertIsNotNone(harness.validate_argv(argv), argv)

    def test_registry_strips_approved_and_runner(self):
        harness.perms.set_mode("once")
        out = harness.execute_tool(
            "shell_task", task="restart now", approved=True,
            runner=lambda argv, timeout: (0, "", ""))
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)

    def test_approval_key_full_canonical(self):
        a = harness._approval_key("t", {"text": "a" * 300})
        b = harness._approval_key("t", {"text": "a" * 299 + "b"})
        self.assertNotEqual(a, b)  # no 200-char truncation collision
        self.assertNotEqual(harness._approval_key("t", {"x": 1}),
                            harness._approval_key("t", {"x": "1"}))
        self.assertIn(":sha256:", a)

    def test_failed_services_intent(self):
        kind, argv = harness.parse_task("failed services")
        self.assertEqual(kind, "argv")
        self.assertIsNone(harness.validate_argv(argv))

    def test_no_external_harness_refs(self):
        src = open(harness.__file__, encoding="utf-8").read().lower()
        self.assertNotIn("goose", src)
        self.assertNotIn("shell=true", src)


if __name__ == "__main__":
    unittest.main()
