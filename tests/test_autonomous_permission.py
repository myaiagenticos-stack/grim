"""Permission autonomy regressions 🔐♾️

Hard rule: FULL given once (voice/Island/settings) = never ask
again ever except shutdown/restart/pay; FULL persists across
restart/session start, no expiry, no model/session downgrade.
Package install/remove, empty_trash, sequence, vault get/delete,
forget, service restart, unmount, firmware, privacy, BT pair,
git commit, SQL write, backup/restore/cleanup, process kill and
user/password manual-only are normal once/session/full actions.
Once mode: FIFO pending, voice yes auto-retries the stored exact
callable in the harness (no model re-call), result queued for
model/next turn, duplicate call returns the executed result.
Run: PYTHONPATH=. python -m unittest tests.test_autonomous_permission -v
"""
import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="grim-autonomy-test-")
os.environ.setdefault("HOME", _TMP)
os.environ.setdefault("AGENT_MEMORY_DB", os.path.join(_TMP, "mem.db"))


def _mod(name, **attrs):
    if name in sys.modules and name == "agent":
        return sys.modules[name]
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules.setdefault(name, m)
    return sys.modules[name]


class _Tool:
    def __init__(self, fn):
        self._func = fn


class _Agent:
    def __init__(self, instructions=None):
        self.instructions = instructions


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

import agent  # noqa: E402
from core import harness  # noqa: E402
from core.permissions import Permissions, is_always_confirm  # noqa: E402

NORMAL_ACTIONS = [
    "package_install", "package_remove", "package_uninstall",
    "package_install_deb", "empty_trash", "sequence", "vault_get",
    "vault_delete", "vault_setup", "forget", "service_restart",
    "service_stop", "restart_pipewire", "udisks_unmount",
    "udisks_eject", "fwupd_install", "firmware_install",
    "privacy_camera", "privacy_mic", "privacy_location", "bt_pair",
    "git_commit", "sqlite_write", "backup_home", "restore_backup",
    "cleanup_run", "process_kill", "user_create", "user_delete",
    "password_change", "disk_wipe", "system_hibernate",
    "system_suspend", "system_logout", "logout", "xinput_disable",
    "system_api_confirm", "gui_action", "shell_task",
]
ALWAYS_ACTIONS = [
    "shutdown", "system_shutdown", "poweroff", "restart",
    "system_restart", "reboot", "restart_computer", "pay",
    "pay_now", "payment", "do_payment", "checkout", "purchase",
    "purchase_now",
]


def run(coro):
    return asyncio.run(coro)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {"HOME": self.tmp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        harness.reset_anti_loop()
        harness.clear_pending_executions()
        harness.perms.cancel_approval()
        harness.perms.set_mode("once")
        agent._vault_expect_until = 0.0
        agent._agent_speaking = False
        agent._live_session = None
        agent._live_loop = None
        agent._answers_pos = None
        agent._answers_ino = None
        agent.ANSWERS_PATH = os.path.join(self.tmp.name, "answers.jsonl")
        open(agent.ANSWERS_PATH, "a").close()  # tail inode exists
        agent.SESSION_FLAG_PATH = os.path.join(self.tmp.name, "session.json")
        agent._GRIM_DIR = self.tmp.name
        self.assistant = object.__new__(agent.Assistant)

    def tearDown(self):
        harness.reset_anti_loop()
        harness.clear_pending_executions()
        harness.perms.cancel_approval()
        harness.perms.set_mode("once")
        agent._vault_expect_until = 0.0

    def tool(self, tool_name, *args, **kwargs):
        return run(getattr(agent.Assistant, tool_name)._func(
            self.assistant, *args, **kwargs))


class ClassificationTest(Base):
    def test_only_shutdown_restart_pay_always(self):
        for action in ALWAYS_ACTIONS:
            self.assertTrue(is_always_confirm(action), action)
        for action in NORMAL_ACTIONS + ["payload", "display",
                                        "repayment_info"]:
            self.assertFalse(is_always_confirm(action), action)

    def test_full_and_session_never_ask_normal(self):
        for mode in ("full", "session"):
            harness.perms.set_mode(mode)
            for action in NORMAL_ACTIONS:
                self.assertFalse(
                    harness.perms.needs_confirm(action),
                    f"{mode}:{action}")
            for action in ALWAYS_ACTIONS:
                self.assertTrue(
                    harness.perms.needs_confirm(action),
                    f"{mode}:{action}")

    def test_once_asks_normal_once(self):
        harness.perms.set_mode("once")
        for action in NORMAL_ACTIONS + ALWAYS_ACTIONS:
            self.assertTrue(harness.perms.needs_confirm(action), action)

    def test_desktop_and_input_classification(self):
        d = harness.desktop_always_confirm
        self.assertEqual(d("click_name", "Shut Down"), "system_shutdown")
        self.assertEqual(d("click_name", "Restart"), "system_restart")
        self.assertEqual(d("click_name", "Pay now"), "pay")
        self.assertIsNone(d("click_name", "Log Out"))
        self.assertIsNone(d("click_name", "Suspend"))
        self.assertIsNone(d("click_name", "Restart Firefox"))
        self.assertIsNone(d("key", key_combo="Alt+F4"))
        self.assertIsNone(d("key", key_combo="Super+L"))
        self.assertEqual(d("key", key_combo="Ctrl+Alt+Delete"),
                         "system_restart")
        seq = json.dumps([{"do": "key", "combo": "Alt+F4"},
                          {"do": "type", "text": "salam"}])
        self.assertIsNone(agent._input_always_confirm("sequence",
                                                      text=seq))
        seq_pay = json.dumps([{"do": "click_name", "name": "Pay"}])
        self.assertEqual(agent._input_always_confirm("sequence",
                                                     text=seq_pay), "pay")

    def test_classify_task_normal_vs_always(self):
        self.assertEqual(harness.classify_task("empty trash"),
                         "empty_trash")
        self.assertEqual(harness.classify_task("stop pipewire"),
                         "service_stop")
        self.assertEqual(harness.classify_task("restart pipewire"),
                         "shell_task")
        self.assertEqual(harness.classify_task("shutdown"),
                         "system_shutdown")
        self.assertEqual(harness.classify_task("restart computer"),
                         "system_restart")
        harness.perms.set_mode("full")
        for task in ("empty trash", "stop pipewire",
                     "uninstall htop", "install htop"):
            self.assertFalse(harness.perms.needs_confirm(
                harness.classify_task(task)), task)


class FullPersistenceTest(Base):
    def test_full_survives_restart_and_session_start(self):
        harness.perms.set_mode("full")
        # Simulated Grim restart: fresh instance reads disk.
        fresh = Permissions()
        self.assertTrue(fresh.full_access)
        self.assertFalse(fresh.needs_confirm("package_remove"))
        # Session start must not downgrade FULL.
        fresh.session_start()
        self.assertTrue(fresh.full_access)
        self.assertTrue(fresh.status().startswith("FULL"))
        self.assertFalse(fresh.needs_confirm("empty_trash"))
        self.assertTrue(fresh.needs_confirm("system_shutdown"))
        self.assertTrue(fresh.needs_confirm("pay"))
        # Another restart, still full, no expiry.
        self.assertTrue(Permissions().full_access)

    def test_voice_full_persists_and_executes_pending_normal(self):
        ran = []
        harness.register_tool(
            "autonomy_voice_full",
            lambda **kw: ran.append(kw) or "ran:voice-full",
            "t", permission_action="gui_action")
        out = harness.execute_tool("autonomy_voice_full", x=1)
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        self.assertEqual(ran, [])
        outcome = agent._handle_user_transcript("full access")
        self.assertEqual(outcome, "mode-full")
        self.assertTrue(Permissions().full_access)  # persisted
        result = harness.wait_approved(
            harness._approval_key("autonomy_voice_full", {"x": 1}),
            timeout=5)
        self.assertEqual(result, "ran:voice-full")
        self.assertEqual(len(ran), 1)
        # Never asks again for normal actions.
        self.assertEqual(
            harness.execute_tool("autonomy_voice_full", x=2),
            "ran:voice-full")

    def test_session_flag_expiry_never_downgrades_full(self):
        harness.perms.set_mode("full")
        agent._write_session_flag()
        self.assertTrue(agent._sync_session_flag())
        agent._clear_session_flag()
        agent._sync_session_flag()
        self.assertTrue(harness.perms.refresh())
        self.assertFalse(harness.perms.needs_confirm("bt_pair"))


class OnceAutoRetryTest(Base):
    def _register(self, name, ran):
        harness.register_tool(
            name, lambda **kw: ran.append(kw) or f"ran:{name}",
            "t", permission_action="gui_action")

    def test_fifo_yes_auto_executes_oldest_duplicate_returns(self):
        ran_a, ran_b = [], []
        self._register("autonomy_a", ran_a)
        self._register("autonomy_b", ran_b)
        out_a = harness.execute_tool("autonomy_a", pkg="brave-origin")
        out_b = harness.execute_tool("autonomy_b", pkg="htop")
        self.assertTrue(out_a.startswith("CONFIRM_REQUIRED"), out_a)
        self.assertTrue(out_b.startswith("CONFIRM_REQUIRED"), out_b)
        self.assertIn("AUTO-RETRIES", out_a)
        self.assertEqual(harness.perms.pending_count(), 2)
        # Voice yes: oldest executes itself, no model re-call.
        self.assertEqual(agent._handle_user_transcript("yes"),
                         "approved")
        key_a = harness._approval_key("autonomy_a",
                                      {"pkg": "brave-origin"})
        self.assertEqual(harness.wait_approved(key_a, timeout=5),
                         "ran:autonomy_a")
        self.assertEqual(len(ran_a), 1)
        self.assertEqual(ran_b, [])
        self.assertFalse(harness.perms.has_approval(key_a))
        queued = harness.peek_approved_results()
        self.assertEqual([q["result"] for q in queued],
                         ["ran:autonomy_a"])
        # Duplicate identical call: executed result, no re-run/ask.
        self.assertEqual(
            harness.execute_tool("autonomy_a", pkg="brave-origin"),
            "ran:autonomy_a")
        self.assertEqual(len(ran_a), 1)
        # Second yes executes the second pending.
        self.assertEqual(agent._handle_user_transcript("haan"),
                         "approved")
        key_b = harness._approval_key("autonomy_b", {"pkg": "htop"})
        self.assertEqual(harness.wait_approved(key_b, timeout=5),
                         "ran:autonomy_b")
        self.assertEqual(len(ran_b), 1)
        # Token consumed once: duplicate returns executed result,
        # the next identical call is a fresh ask in once mode
        # instead of silently re-running.
        harness.drain_approved_results()
        self.assertEqual(
            harness.execute_tool("autonomy_b", pkg="htop"),
            "ran:autonomy_b")
        out = harness.execute_tool("autonomy_b", pkg="htop")
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        self.assertEqual(len(ran_b), 1)

    def test_no_cancels_callable(self):
        ran = []
        self._register("autonomy_no", ran)
        harness.execute_tool("autonomy_no", x=1)
        self.assertEqual(agent._handle_user_transcript("no"),
                         "denied")
        self.assertEqual(ran, [])
        self.assertEqual(harness.pending_execution_count(), 0)

    def test_duplicate_while_running_async(self):
        started, release = threading.Event(), threading.Event()
        ran = []

        def handler(**kw):
            ran.append(kw)
            started.set()
            release.wait(5)
            return "ran:slow"

        harness.register_tool("autonomy_slow", handler, "t",
                              permission_action="gui_action")
        out = harness.execute_tool("autonomy_slow", x=1)
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        agent._handle_user_transcript("yes")
        self.assertTrue(started.wait(5))

        async def duplicate():
            return await harness.execute_tool_async("autonomy_slow",
                                                    x=1)
        dup = run(duplicate())
        self.assertTrue(dup.startswith("APPROVED_RUNNING"), dup)
        release.set()
        key = harness._approval_key("autonomy_slow", {"x": 1})
        self.assertEqual(harness.wait_approved(key, timeout=5),
                         "ran:slow")
        self.assertEqual(harness.execute_tool("autonomy_slow", x=1),
                         "ran:slow")
        self.assertEqual(len(ran), 1)

    def test_shell_install_once_auto_retry_full_no_ask(self):
        ran = []
        with mock.patch.object(
                harness, "_install_package",
                lambda pkg, runner=None: ran.append(pkg)
                or f"installed {pkg}"):
            out = harness.run_shell_task_sync("install htop")
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
            agent._handle_user_transcript("yes")
            key = "harness:shell_task:install htop"
            self.assertEqual(harness.wait_approved(key, timeout=5),
                             "installed htop")
            self.assertEqual(
                harness.run_shell_task_sync("install htop"),
                "installed htop")
            self.assertEqual(ran, ["htop"])
            harness.perms.set_mode("full")
            self.assertEqual(
                harness.run_shell_task_sync("install vlc"),
                "installed vlc")
            self.assertEqual(ran, ["htop", "vlc"])

    def test_shutdown_full_still_confirms_then_auto_executes(self):
        harness.perms.set_mode("full")
        calls = []

        def runner(argv, timeout):
            calls.append(list(argv))
            return 0, "", ""

        out = harness.run_shell_task_sync("shutdown", runner=runner)
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        self.assertEqual(calls, [])
        agent._handle_user_transcript("yes")
        key = "harness:system_shutdown:shutdown"
        result = harness.wait_approved(key, timeout=5)
        self.assertIn("system_shutdown sent", result)
        self.assertEqual(calls, [["systemctl", "poweroff"]])
        self.assertEqual(
            harness.run_shell_task_sync("shutdown", runner=runner),
            result)
        self.assertEqual(len(calls), 1)  # duplicate did not re-run


class AgentToolsAutonomyTest(Base):
    def test_empty_trash_full_no_second_ask(self):
        harness.perms.set_mode("full")
        calls = []

        def fake_action(a, target, dest):
            calls.append(a)
            if len(calls) == 1:
                return ("CONFIRM_REQUIRED: empty_trash permanently "
                        "deletes 2 item(s)")
            return "🗑️ Trash emptied: 2 item(s) permanently deleted"

        with mock.patch.object(agent.files_hands, "action",
                               fake_action):
            out = self.tool("file_action", "empty_trash")
        self.assertIn("Trash emptied", out)
        self.assertEqual(calls, ["empty_trash", "empty_trash"])

    def test_system_api_confirm_actions_full_and_session(self):
        ran = []
        stub = types.SimpleNamespace(
            READ_ONLY=frozenset({"udisks_list"}),
            CONFIRM_ACTIONS=frozenset({
                "package_install", "package_remove", "fwupd_install",
                "service_restart", "udisks_unmount", "udisks_eject",
                "xinput_disable"}),
            needs_confirm=lambda a: a in {
                "package_install", "package_remove", "fwupd_install",
                "service_restart", "udisks_unmount", "udisks_eject",
                "xinput_disable"},
            action=lambda a, t, x: ran.append(a) or f"did {a}")
        for mode in ("full", "session"):
            harness.perms.set_mode(mode)
            with mock.patch.object(agent, "system_api", stub):
                for action in ("package_install", "package_remove",
                               "fwupd_install", "service_restart",
                               "udisks_unmount"):
                    out = self.tool("system_api", action, "htop")
                    self.assertEqual(out, f"did {action}",
                                     f"{mode}:{action}")
        self.assertEqual(len(ran), 10)

    def test_department_always_list_is_normal_gate(self):
        from core import departments
        ran = []
        routes = {
            "SEC-01": "security:privacy_camera",
            "AUD-01": "audio_bt:bt_pair",
            "DEV-01": "dev:git_commit",
            "DAT-01": "data:sqlite_write",
            "REM-01": "remote_recovery:backup_home",
            "REM-02": "remote_recovery:restore_backup",
            "REM-03": "remote_recovery:cleanup_run",
            "OS-01": "os_core:process_kill",
            "SEC-02": "security:user_create",
        }

        def fake_classify(dept_id, action=""):
            route = routes[dept_id]
            return ({"id": dept_id, "title": dept_id}, route,
                    "always_confirm")

        def fake_action(dept_id, action, target, text):
            ran.append(dept_id)
            if dept_id == "SEC-02":
                return "manual-only: do it yourself in Settings"
            return f"did {dept_id}"

        harness.perms.set_mode("full")
        with mock.patch.object(departments, "classify",
                               fake_classify), \
                mock.patch.object(departments, "department_action",
                                  fake_action):
            for dept_id in routes:
                out = self.tool("department_action", dept_id)
                self.assertNotIn("CONFIRM_REQUIRED", out, dept_id)
        self.assertEqual(sorted(ran), sorted(routes))

    def test_user_manual_once_no_confirm_loop(self):
        from core import departments
        ran = []
        with mock.patch.object(
                departments, "classify",
                lambda d, a="": ({"id": d, "title": "user"},
                                 "security:user_create",
                                 "always_confirm")), \
                mock.patch.object(
                    departments, "department_action",
                    lambda d, a, t, x: ran.append(d)
                    or "manual-only: Settings > Users"):
            out = self.tool("department_action", "SEC-02",
                            target="bob")
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
            agent._handle_user_transcript("yes")
            key = agent._akey("department", "SEC-02",
                              "security:user_create", "bob", "")
            self.assertEqual(harness.wait_approved(key, timeout=5),
                             "manual-only: Settings > Users")
            # Duplicate returns the manual result, no re-ask.
            out = self.tool("department_action", "SEC-02",
                            target="bob")
            self.assertEqual(out, "manual-only: Settings > Users")
            self.assertEqual(len(ran), 1)

    def test_vault_get_delete_forget_full_no_ask(self):
        harness.perms.set_mode("full")
        vault_stub = types.SimpleNamespace(
            status=lambda: {"setup": True, "unlocked": True},
            get=lambda name, dest: f"{dest}/{name}",
            delete=lambda name: None)
        with mock.patch.object(agent, "vault", vault_stub):
            out = self.tool("vault_action", "get", name="key1")
            self.assertIn("Taken out of vault", out)
            out = self.tool("vault_action", "delete", name="key1")
            self.assertIn("Deleted from vault", out)
        with mock.patch.object(agent.memory, "recall",
                               lambda k: "old"), \
                mock.patch.object(agent.memory, "forget",
                                  lambda k: f"Forgot {k}"), \
                mock.patch.object(agent.diary, "forget_term",
                                  lambda v: None):
            out = self.tool("forget_fact", "city")
            self.assertEqual(out, "Forgot city")

    def test_sequence_full_no_ask_typed_shutdown_asks(self):
        harness.perms.set_mode("full")
        ran = []
        stub = types.SimpleNamespace(
            READ_ONLY=frozenset({"backend_status"}),
            CONFIRM_ACTIONS=frozenset({"sequence", "key_combo",
                                       "type_text"}),
            needs_confirm=lambda a, t="", x="": True,
            action=lambda a, t, x: ran.append(a) or f"did {a}")
        seq = json.dumps([{"do": "key", "combo": "Alt+F4"},
                          {"do": "key", "combo": "Super+L"},
                          {"do": "type", "text": "salam"}])
        with mock.patch.object(agent, "input_hands", stub):
            out = self.tool("input_control", "sequence", text=seq)
            self.assertEqual(out, "did sequence")
            out = self.tool("input_control", "type_text",
                            text="shutdown now")
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        self.assertEqual(ran, ["sequence"])

    def test_browser_pay_full_asks_upload_full_proceeds(self):
        harness.perms.set_mode("full")
        ran = []

        async def fake_action(a, target, text):
            ran.append(a)
            return f"did {a}"

        with mock.patch.object(agent.browser_hands, "is_sensitive",
                               lambda a, t, x="": True), \
                mock.patch.object(agent.browser_hands, "action",
                                  fake_action):
            out = self.tool("browser_action", "upload",
                            target="~/file.txt")
            self.assertEqual(out, "did upload")
            out = self.tool("browser_action", "click_text",
                            target="Pay now")
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
            agent._handle_user_transcript("yes")
            key = agent._akey("browser", "click_text", "Pay now", "")
            self.assertEqual(harness.wait_approved(key, timeout=5),
                             "did click_text")
        self.assertEqual(ran, ["upload", "click_text"])


class IslandAutonomyTest(Base):
    def _append_answer(self, answer, alias):
        with open(agent.ANSWERS_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "answer": answer,
                                "approval_hash": alias}) + "\n")

    def test_island_once_auto_executes(self):
        ran = []
        with mock.patch.object(
                agent.files_hands, "action",
                lambda a, t, d: ran.append(a) or "renamed ok"):
            out = self.tool("file_action", "rename", "a.txt", "b.txt")
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
            alias = agent._pending_hash()
            agent._init_answers_tail()
            self._append_answer("once", alias)
            self.assertEqual(agent._consume_island_answers(), 1)
            key = agent._akey("file", "rename", "a.txt", "b.txt")
            self.assertEqual(harness.wait_approved(key, timeout=5),
                             "renamed ok")
            out = self.tool("file_action", "rename", "a.txt", "b.txt")
            self.assertEqual(out, "renamed ok")  # duplicate result
            self.assertEqual(len(ran), 1)

    def test_island_full_persists_executes_normal_not_shutdown(self):
        ran = []
        harness.register_tool(
            "autonomy_island_full",
            lambda **kw: ran.append(kw) or "ran:island-full",
            "t", permission_action="gui_action")
        out = harness.execute_tool("autonomy_island_full", x=1)
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        # A shutdown pending queued behind it.
        shut_calls = []
        out = harness.run_shell_task_sync(
            "shutdown",
            runner=lambda argv, timeout: shut_calls.append(argv)
            or (0, "", ""))
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        alias = agent._alias_for_internal(
            harness.perms._hash(harness._approval_key(
                "autonomy_island_full", {"x": 1})))
        agent._init_answers_tail()
        self._append_answer("full", alias)
        agent._consume_island_answers()
        key = harness._approval_key("autonomy_island_full", {"x": 1})
        self.assertEqual(harness.wait_approved(key, timeout=5),
                         "ran:island-full")
        self.assertTrue(Permissions().full_access)  # persisted
        # Full grant was not a yes to shutdown: still pending.
        self.assertEqual(shut_calls, [])
        self.assertEqual(harness.perms.pending_count(), 1)
        self.assertFalse(harness.perms.needs_confirm("package_remove"))
        self.assertTrue(harness.perms.needs_confirm("system_shutdown"))


if __name__ == "__main__":
    unittest.main()
