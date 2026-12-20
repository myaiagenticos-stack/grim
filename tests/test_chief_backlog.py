"""Chief backlog regressions (v2026.12.20.1): personality re-call,
vault Island, shell classifier FP, Island watcher, settings pending,
Gmail aliases, stale docs. Hard rule: Once asks once; Session no
repeat; Full/Autonomous NEVER ask except shutdown/restart/pay."""
import asyncio, json, os, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("HOME", tempfile.mkdtemp())

ROOT = os.path.join(os.path.dirname(__file__), "..")
import types
_TMP = tempfile.mkdtemp(prefix="grim-backlog-test-")
os.environ.setdefault("AGENT_MEMORY_DB", os.path.join(_TMP, "mem.db"))
def _mod(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items(): setattr(m, k, v)
    sys.modules.setdefault(name, m)
    return sys.modules[name]
class _Tool:
    def __init__(self, fn): self._func = fn
class _Agent:
    def __init__(self, instructions=None): self.instructions = instructions
if "agent" not in sys.modules:
    _mod("dotenv", load_dotenv=lambda *a, **k: None)
    _t = _mod("google.genai.types", ThinkingConfig=lambda **k: None)
    _mod("google.genai", types=_t)
    _mod("google", genai=sys.modules["google.genai"])
    _agents = _mod("livekit.agents", Agent=_Agent, AgentSession=object,
                   RoomInputOptions=object, function_tool=_Tool,
                   JobContext=object,
                   cli=types.SimpleNamespace(run_app=lambda *a, **k: None),
                   WorkerOptions=lambda **k: None)
    _plugins = _mod("livekit.plugins", google=types.SimpleNamespace(),
                    noise_cancellation=types.SimpleNamespace())
    _mod("livekit", agents=_agents, plugins=_plugins)
    _mod("hands.vault", status=lambda: {}, setup=lambda *a: {},
         unlock=lambda *a: True, lock=lambda: None, list=lambda: [],
         put=lambda *a: {}, put_bytes=lambda *a: {}, get=lambda *a: "",
         delete=lambda *a: None, unlock_fingerprint=lambda: False)

from core import harness
from core.permissions import Permissions, is_always_confirm
from core.autonomous import command_block_reason, critical_reason
from hands import gmail_hands


class PersonalityDocs(unittest.TestCase):
    def _read(self, p):
        with open(os.path.join(ROOT, p), encoding="utf-8") as f:
            return f.read()

    def test_no_recall_instruction(self):
        for p in ("personality/AGENTS.md", "personality/SOUL.md"):
            s = self._read(p)
            self.assertNotIn("re-call the EXACT", s, p)
            self.assertNotIn("re-call that exact", s, p)
            self.assertNotIn("yes = run", s, p)
            self.assertIn("auto-retries", s, p)
            self.assertIn("do NOT re-call", s, p)

    def test_docs_no_stale_always_confirm(self):
        for p in ("README.md", "docs/PERMISSIONS.md",
                  "docs/API-COVERAGE.md", "docs/DEPARTMENTS.md",
                  "docs/BROWSER.md", "docs/INPUT-CONTROL.md",
                  "docs/FRONTEND.md"):
            s = self._read(p)
            for bad in ("apt-remove/install-deb always confirm",
                        "destructive system_api actions",
                        "Disk wipe / user delete\n",
                        "pay/password/OTP/card always",
                        "Confirm-class:** `Alt+F4`",
                        "model's retry"):
                self.assertNotIn(bad, s, (p, bad))
        self.assertIn("NEVER ask permission except",
                      self._read("README.md"))
        self.assertIn("AUTONOMOUS", self._read("docs/PERMISSIONS.md"))


class ClassifierFP(unittest.TestCase):
    def test_normal_not_power_pay(self):
        for t in ("turn subtitles off", "turn wifi off",
                  "switch bluetooth off", "video band kar do",
                  "echo shutdown", "cat ~/shutdown-notes.txt",
                  "grep restart /var/log/syslog", "git checkout main",
                  "echo pay now", "halt the download",
                  "logout of gmail", "suspend the download",
                  "sign out of youtube", "put the video to sleep",
                  "delete user cache", "remove user data folder",
                  "grep mkfs ~/notes.txt", "ps aux | grep shutdown",
                  "don't shutdown", "pay the bill reminder",
                  "show checkout page", "format the disk image file",
                  "restart firefox now", "power off the monitor"):
            self.assertEqual(harness.classify_task(t), "shell_task", t)

    def test_real_power_pay_still_confirm_class(self):
        cases = {"shutdown": "system_shutdown",
                 "shut down the computer": "system_shutdown",
                 "turn computer off": "system_shutdown",
                 "switch off the laptop": "system_shutdown",
                 "band kar do": "system_shutdown",
                 "sudo shutdown -h now": "system_shutdown",
                 "systemctl poweroff": "system_shutdown",
                 "restart computer": "system_restart",
                 "restart now": "system_restart",
                 "systemctl reboot": "system_restart",
                 "pay now": "pay", "checkout": "pay",
                 "pay the bill": "pay",
                 "wipe the disk": "disk_wipe",
                 "mkfs.ext4 /dev/sda1": "disk_wipe",
                 "delete user mirza": "user_delete",
                 "check disk then shutdown": "system_shutdown"}
        for t, want in cases.items():
            self.assertEqual(harness.classify_task(t), want, t)

    def test_always_confirm_read_forms(self):
        for a in ("payment_history", "cancel_shutdown",
                  "shutdown_timer", "checkout_status", "payload"):
            self.assertFalse(is_always_confirm(a), a)
        for a in ("pay_now", "buy_now", "system_shutdown",
                  "restart_computer", "purchase_now"):
            self.assertTrue(is_always_confirm(a), a)

    def test_autonomous_fp_vs_critical(self):
        for cmd in ("cat /etc/passwd", "echo shutdown",
                    "grep mkfs notes.txt",
                    "cp ~/a.txt ~/kernel-backup.txt",
                    "dd if=/dev/zero of=/dev/null"):
            self.assertEqual(command_block_reason(cmd), "", cmd)
        for cmd in ("mkfs.ext4 /dev/sda1", "shutdown now",
                    "echo x > /etc/passwd", "rm -rf /usr",
                    "dd if=x of=/dev/sda"):
            self.assertTrue(command_block_reason(cmd), cmd)
        self.assertEqual(critical_reason("/home/x/kernel-backup.txt"), "")
        self.assertTrue(critical_reason("/boot/vmlinuz"))
        self.assertTrue(critical_reason("/etc/shadow"))


class GmailAliases(unittest.TestCase):
    def test_canonical(self):
        cases = {"inbox": ("list", "inbox"), "spam": ("list", "spam"),
                 "junk": ("list", "spam"), "sent": ("list", "sent"),
                 "trash-list": ("list", "trash"),
                 "download_attachments": ("attachments", "inbox"),
                 "download-attachments": ("attachments", "inbox"),
                 "spam-move": ("spam_move", "inbox"),
                 "mark-read": ("mark_read", "inbox"),
                 "mark-unread": ("mark_unread", "inbox")}
        for a, want in cases.items():
            self.assertEqual(gmail_hands.canonical_action(a), want, a)

    def test_alias_gate_once_ask_full_direct(self):
        import agent
        agent.perms.set_mode("once")
        agent.perms.cancel_approval()
        harness.clear_pending_executions()
        for alias in ("inbox", "download-attachments", "spam-move",
                      "mark-read"):
            out = asyncio.run(agent.Assistant.gmail_action._func(
                None, alias, "101"))
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"),
                            (alias, out))
            agent.perms.cancel_approval()
            harness.clear_pending_executions()
        agent.perms.set_mode("full")
        # Full: gate passes; hands then reports setup/error, never ask.
        out = asyncio.run(agent.Assistant.gmail_action._func(
            None, "spam-move", "101"))
        self.assertFalse(out.startswith("CONFIRM_REQUIRED"), out)


class VaultIsland(unittest.TestCase):
    def test_password_required_not_permission(self):
        import agent
        events = []
        orig = harness.bus.emit_island
        harness.bus.emit_island = lambda *a, **k: events.append((a, k))
        try:
            agent._emit_tool_event(
                "vault_action", "", "done", 1, call_id="c1",
                parsed_args={"action": "get"},
                output="PASSWORD_REQUIRED: vault locked. Ask Mirza: password?")
        finally:
            harness.bus.emit_island = orig
        self.assertTrue(events)
        (cat, title, detail), kw = events[-1]
        self.assertEqual(cat, "vault")
        self.assertNotIn("Permission", title)
        self.assertNotIn("approval_hash", kw)


class WatcherPending(unittest.TestCase):
    def setUp(self):
        import agent
        self.agent = agent
        agent.perms.set_mode("once")
        agent.perms.cancel_approval()
        harness.clear_pending_executions()
        self.home = tempfile.mkdtemp()
        self.answers = os.path.join(self.home, "island-answers.jsonl")
        open(self.answers, "w").close()
        self._old = agent.ANSWERS_PATH
        agent.ANSWERS_PATH = self.answers
        agent._answers_pos = None
        agent._init_answers_tail()

    def tearDown(self):
        self.agent.ANSWERS_PATH = self._old
        self.agent._answers_pos = None
        self.agent.perms.cancel_approval()
        harness.clear_pending_executions()

    def _arm(self, key, action="gui_action"):
        ran = []
        msg = harness.confirm_message(
            key, "test action", retry=lambda: ran.append(key) or "done",
            tool="test", action_name=action)
        self.assertTrue(msg.startswith("CONFIRM_REQUIRED"), msg)
        return ran

    def _answer(self, row):
        with open(self.answers, "a") as f:
            f.write(json.dumps({"ts": time.time(), **row}) + "\n")

    def test_once_tap_watcher_auto_executes(self):
        ran = self._arm("watcher-once")
        alias = self.agent._approval_hash("watcher-once")
        self._answer({"answer": "once", "approval_hash": alias})
        self.agent._watch_tick()  # no model re-call, no next word
        deadline = time.time() + 5
        while not ran and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(ran, ["watcher-once"])

    def test_once_deny_no_hash_never_guess(self):
        ran = self._arm("watcher-nohash")
        self._answer({"answer": "once", "approval_hash": ""})
        self._answer({"answer": "deny", "approval_hash": ""})
        self.agent._watch_tick()
        time.sleep(0.2)
        self.assertEqual(ran, [])
        self.assertEqual(self.agent.perms.pending_count(), 1)

    def test_rotation_tap_still_lands(self):
        ran = self._arm("watcher-rotate")
        alias = self.agent._approval_hash("watcher-rotate")
        os.replace(self.answers, self.answers + ".1")  # rotate
        open(self.answers, "w").close()  # new inode
        self._answer({"answer": "once", "approval_hash": alias})
        self.agent._watch_tick()
        deadline = time.time() + 5
        while not ran and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(ran, ["watcher-rotate"])

    def test_session_tap_on_shutdown_ask_mode_only(self):
        ran_sd = self._arm("watcher-sd-session", "system_shutdown")
        alias = self.agent._approval_hash("watcher-sd-session")
        self.agent._write_session_flag()
        self._answer({"answer": "session", "approval_hash": alias})
        self.agent._watch_tick()
        time.sleep(0.2)
        self.assertEqual(ran_sd, [])  # shutdown ask stays pending
        self.assertEqual(self.agent.perms.pending_count(), 1)
        self.agent._clear_session_flag()

    def test_settings_session_resolves_normal_not_shutdown(self):
        ran = self._arm("watcher-normal")
        ran_sd = self._arm("watcher-shutdown", "system_shutdown")
        self._answer({"answer": "mode_session", "approval_hash": ""})
        self.agent._watch_tick()
        deadline = time.time() + 5
        while not ran and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(ran, ["watcher-normal"])
        self.assertEqual(ran_sd, [])  # mode grant != shutdown yes
        self.assertEqual(self.agent.perms.pending_count(), 1)

    def test_settings_once_revokes_armed(self):
        self._arm("watcher-revoke")
        self._answer({"answer": "mode_once", "approval_hash": ""})
        self.agent._watch_tick()
        self.assertEqual(self.agent.perms.pending_count(), 0)
        self.assertEqual(harness.pending_execution_count(), 0)


if __name__ == "__main__":
    unittest.main()
