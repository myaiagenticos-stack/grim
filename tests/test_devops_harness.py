"""DevOps Wave2 FIX-A regressions 💀 harness/permissions/deps/agent.
Run: PYTHONPATH=. python -m unittest tests.test_devops_harness -v"""
import asyncio
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# --- stub voice-only deps so agent.py imports headless ---------------
_TMP = tempfile.mkdtemp(prefix="grim-devops-test-")
os.environ["HOME"] = _TMP
os.environ["AGENT_MEMORY_DB"] = os.path.join(_TMP, "mem.db")


def _mod(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


class _Tool:
    def __init__(self, fn):
        self._func = fn


class _Agent:
    def __init__(self, instructions=None):
        self.instructions = instructions


_mod("dotenv", load_dotenv=lambda *a, **k: None)
_genai_types = _mod("google.genai.types",
                    ThinkingConfig=lambda **k: None)
_mod("google.genai", types=_genai_types)
_mod("google", genai=sys.modules["google.genai"])
_agents = _mod("livekit.agents", Agent=_Agent, AgentSession=object,
               RoomInputOptions=object, function_tool=_Tool,
               JobContext=object, cli=types.SimpleNamespace(
                   run_app=lambda *a, **k: None),
               WorkerOptions=lambda **k: None)
_plugins = _mod("livekit.plugins",
                google=types.SimpleNamespace(),
                noise_cancellation=types.SimpleNamespace())
_mod("livekit", agents=_agents, plugins=_plugins)
# vault crypto deps are voice-machine only; agent tests mock vault.*
_mod("hands.vault", status=lambda: {}, setup=lambda *a: {},
     unlock=lambda *a: True, lock=lambda: None, list=lambda: [],
     put=lambda *a: {}, put_bytes=lambda *a: {}, get=lambda *a: "",
     delete=lambda *a: None, unlock_fingerprint=lambda: False)

import agent  # noqa: E402
from core import deps, harness  # noqa: E402
from core.permissions import Permissions  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {"HOME": self.tmp.name})
        self.env.start()
        harness.perms.cancel_approval()
        harness.perms.set_mode("session")

    def tearDown(self):
        harness.perms.cancel_approval()
        harness.perms.set_mode("once")
        self.env.stop()

    def approve_yes(self):
        self.assertTrue(
            harness.perms.approve_pending_from_transcript("yes"))


class ProtectedPathTest(Base):
    def test_shared_predicate(self):
        home = self.tmp.name
        bad = ["~/.local/share/grim/events.jsonl",
               "~/.local/share/grim/brave-profile/Default/Cookies",
               "~/.local/share/grim", "~/.config/grim/permissions.json",
               "~/.config/grim", "~/.ssh/id_rsa", "~/.gnupg/x",
               "~/.aws/credentials", "~/backup/.ssh/id_rsa",
               "~/.bashrc", "~/.zshrc", "~/.profile",
               "~/.config/autostart/evil.desktop", "~/.env",
               "~/proj/.env.local", "~/key.pem", "~/a/b/cert.key",
               "~/.config/BraveSoftware/Brave-Browser/Default/Cookies",
               "", None]
        for path in bad:
            self.assertTrue(harness.is_protected_path(path), path)
        good = ["~/Documents/note.txt", "~/Documents", "~/.config",
                "~/.local/share", "~/brave/file.txt", "~/env.txt",
                "~/key.pem.txt"]
        for path in good:
            self.assertFalse(harness.is_protected_path(path), path)
        # symlink into a protected tree is protected
        os.makedirs(os.path.join(home, ".ssh"))
        os.symlink(os.path.join(home, ".ssh"),
                   os.path.join(home, "link"))
        self.assertTrue(harness.is_protected_path("~/link/id_rsa"))
        # custom Brave profile via env
        with mock.patch.dict(os.environ,
                             {"GRIM_BRAVE_PROFILE": "~/my-brave"}):
            self.assertTrue(
                harness.is_protected_path("~/my-brave/Default/x"))
        self.assertIs(harness.protected_path, harness.is_protected_path)


class ExecuteToolTest(Base):
    def test_timeout_strip_clamp_validate(self):
        seen = []
        harness.register_tool(
            "devops_rec", lambda timeout=None: seen.append(timeout) or "ok",
            permission_action=None)
        self.assertEqual(
            harness.execute_tool("devops_rec", timeout=9999), "ok")
        self.assertEqual(seen, [600.0])
        harness.execute_tool("devops_rec", timeout=0)
        self.assertEqual(seen[-1], 1.0)
        for bad in ("5", True, float("nan"), float("inf"), [5]):
            out = harness.execute_tool("devops_rec", timeout=bad)
            self.assertTrue(out.startswith("ERROR"), (bad, out))
        self.assertEqual(len(seen), 2)  # invalid never ran handler
        # stripped for handlers that do not declare timeout
        harness.register_tool("devops_plain", lambda text="": text,
                              permission_action=None)
        self.assertEqual(harness.execute_tool(
            "devops_plain", text="hi", timeout=5), "hi")

    def test_sync_timeout_enforced(self):
        harness.register_tool(
            "devops_sleep", lambda: time.sleep(2) or "done",
            permission_action=None)
        start = time.monotonic()
        out = harness.execute_tool("devops_sleep", timeout=1)
        self.assertIn("timed out after 1s", out)
        self.assertLess(time.monotonic() - start, 1.8)

    def test_async_sync_handler_via_to_thread(self):
        main_id = threading.get_ident()
        seen = {}

        def sync_handler():
            seen["tid"] = threading.get_ident()
            return "sync-ok"
        harness.register_tool("devops_sync", sync_handler,
                              permission_action=None)
        out = asyncio.run(harness.execute_tool_async("devops_sync"))
        self.assertEqual(out, "sync-ok")
        self.assertNotEqual(seen["tid"], main_id)

        async def async_handler():
            return "async-ok"
        harness.register_tool("devops_async", async_handler,
                              permission_action=None)
        self.assertEqual(
            asyncio.run(harness.execute_tool_async("devops_async")),
            "async-ok")
        out = asyncio.run(
            harness.execute_tool_async("devops_sync", timeout="x"))
        self.assertTrue(out.startswith("ERROR"), out)

    def test_island_answers_consumed_by_registry_gate(self):
        harness.perms.set_mode("once")
        harness.register_tool("devops_gated", lambda: "ran",
                              permission_action="gui_action")
        saved = harness._island_answer_consumer

        def island_click():
            h = harness.perms.pending_hash()
            if h:
                harness.perms.approve_hash(h)
        harness.set_island_answer_consumer(island_click)
        try:
            out = harness.execute_tool("devops_gated")
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
            # island click lands; retry consumes it via harness gate
            self.assertEqual(harness.execute_tool("devops_gated"), "ran")
        finally:
            harness.set_island_answer_consumer(saved)

    def test_island_done_error_prefixes_shared(self):
        self.assertIs(agent._TOOL_ERROR_PREFIXES,
                      harness.ERROR_RESULT_PREFIXES)
        self.assertIs(agent._is_error_result, harness.is_error_result)
        events = []
        harness.bus.subscribe(events.append)
        for result in ("Vault error: x", "Conversion failed: x",
                       "Could not read", "FAILED: x", "None", None,
                       "ERROR: x", "BLOCKED: x"):
            harness.register_tool(
                "devops_result", lambda r=result: r,
                permission_action=None)
            events.clear()
            harness.reset_anti_loop()  # day-2 anti-loop: each case fresh
            out = harness.execute_tool("devops_result")
            states = [e["state"] for e in events if e["type"] == "island"]
            self.assertIn("error", states, (result, out, events))
            self.assertNotIn("done", states, (result, events))
            if result is None:
                self.assertTrue(out.startswith("ERROR"), out)


class DesktopAndServiceTest(Base):
    def test_desktop_always_confirm_classifier(self):
        # ONLY shutdown/restart (and pay) always-confirm; logout /
        # suspend / hibernate are normal once/session/full actions.
        cases = [
            ("click_name", "Restart", "", "system_restart"),
            ("click_name", "Log Out", "", None),
            ("click_name", "Suspend", "", None),
            ("click_name", "Power Off", "", "system_shutdown"),
            ("type", "", "init 0", "system_shutdown"),
            ("type", "", "telinit 6", "system_restart"),
            ("type", "", "loginctl terminate-session 2", None),
            ("key", "ctrl+alt+Delete", "", "system_restart"),
            ("key", "Control+Alt+Del", "", "system_restart"),
            ("click_name", "Save", "", None),
            ("type", "", "hello world", None),
            ("volume", "Restart", "", None),
        ]
        for action, target, text, want in cases:
            self.assertEqual(
                harness.desktop_always_confirm(action, target, text),
                want, (action, target, text))
            if want:
                harness.perms.set_mode("full")
                self.assertTrue(harness.perms.needs_confirm(want), want)

    def test_agent_desktop_gate_even_full(self):
        # FULL never asks except shutdown/restart/pay: Restart /
        # init 0 / Ctrl+Alt+Del confirm even in FULL; Log Out /
        # Suspend / Save proceed with no ask.
        harness.perms.set_mode("full")
        fake = types.SimpleNamespace(
            _desktop_action_sync=lambda *a: "desktop ok")
        fn = agent.Assistant.desktop_action._func
        for action, target, text in (
                ("click_name", "Restart", ""), ("type", "", "init 0"),
                ("key", "ctrl+alt+Delete", "")):
            out = asyncio.run(fn(fake, action, target, text))
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"),
                            (action, target, out))
            harness.perms.cancel_approval()
        for action, target, text in (
                ("click_name", "Log Out", ""),
                ("click_name", "Suspend", ""),
                ("click_name", "Save", "")):
            out = asyncio.run(fn(fake, action, target, text))
            self.assertEqual(out, "desktop ok", (action, target, out))

    def test_gnome_shell_removed_and_stop_full_no_ask(self):
        self.assertNotIn("gnome-shell", harness._USER_SERVICES)
        self.assertIsNotNone(harness.validate_argv(
            ["systemctl", "--user", "restart", "gnome-shell"]))
        self.assertIsNone(harness.validate_argv(
            ["systemctl", "--user", "stop", "pipewire"]))
        self.assertEqual(
            harness.classify_task("systemctl --user stop pipewire"),
            "service_stop")
        self.assertEqual(harness.classify_task("stop pipewire service"),
                         "service_stop")
        # ONCE asks once (runner never called); FULL runs it with
        # no ask -- service stop is not shutdown/restart/pay.
        calls = []
        runner = lambda argv, timeout: calls.append(argv) or (0, "", "")
        harness.perms.set_mode("once")
        out = harness.run_shell_task_sync(
            "systemctl --user stop pipewire", runner=runner)
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        self.assertEqual(calls, [])
        harness.perms.cancel_approval()
        harness.perms.set_mode("full")
        out = harness.run_shell_task_sync(
            "systemctl --user stop pipewire", runner=runner)
        self.assertFalse(out.startswith("CONFIRM_REQUIRED"), out)
        self.assertEqual(
            calls, [["systemctl", "--user", "stop", "pipewire"]])
        self.assertIn("verified", out)


class WriteFileAndVaultGateTest(Base):
    def test_write_file_approval_bound_to_content_hash_size(self):
        harness.perms.set_mode("once")
        fn = agent.Assistant.write_file._func
        def _fake_write(path, content):
            import os as _os
            real = _os.path.expanduser(path)
            with open(real, "w") as _f:
                _f.write(content)
            return "written"
        with mock.patch.object(agent.files_hands, "write_file",
                               side_effect=_fake_write) as wf, \
                mock.patch.object(agent.diary, "log"):
            out = asyncio.run(fn(None, "~/note.txt", "hello"))
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
            self.approve_yes()
            # same path, different content: yes does NOT carry over
            out = asyncio.run(fn(None, "~/note.txt", "HELLO!"))
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
            wf.assert_not_called()
            self.approve_yes()
            out = asyncio.run(fn(None, "~/note.txt", "HELLO!"))
            self.assertEqual(out, "written")
            wf.assert_called_once_with("~/note.txt", "HELLO!")

    def test_vault_setup_once_bound_to_password_full_no_ask(self):
        # Vault setup is not always-confirm: ONCE asks bound to the
        # exact password; FULL runs with no ask.
        harness.perms.set_mode("once")
        fn = agent.Assistant.vault_action._func
        with mock.patch.object(agent.vault, "setup",
                               return_value={"warning": ""}) as setup, \
                mock.patch.object(agent.vault, "unlock",
                                  return_value=True), \
                mock.patch.object(agent.diary, "log"):
            out = asyncio.run(fn(None, "setup", password="long-pass-one"))
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
            setup.assert_not_called()
            self.approve_yes()
            out = asyncio.run(fn(None, "setup", password="other-pass-two"))
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
            setup.assert_not_called()
            self.approve_yes()
            out = asyncio.run(fn(None, "setup", password="other-pass-two"))
            self.assertIn("Vault created", out)
            setup.assert_called_once()
            harness.perms.set_mode("full")
            out = asyncio.run(fn(None, "setup", password="other-pass-two"))
            self.assertFalse(out.startswith("CONFIRM_REQUIRED"), out)
            self.assertIn("Vault created", out)
            self.assertEqual(setup.call_count, 2)

    def test_vault_put_get_list_gated(self):
        harness.perms.set_mode("once")
        fn = agent.Assistant.vault_action._func
        with mock.patch.object(
                agent.vault, "status",
                return_value={"setup": True, "unlocked": True}), \
                mock.patch.object(agent.vault, "list",
                                  return_value=[{"name": "k",
                                                 "size": 3}]) as lst, \
                mock.patch.object(agent.vault, "put",
                                  return_value={"name": "k",
                                                "size": 3}) as put, \
                mock.patch.object(agent.vault, "get",
                                  return_value="/tmp/k") as get, \
                mock.patch.object(agent.diary, "log"):
            for kwargs, mock_fn in (
                    ({"action": "list"}, lst),
                    ({"action": "put", "path": "~/k.txt", "name": "k"},
                     put),
                    ({"action": "get", "name": "k"}, get)):
                out = asyncio.run(fn(None, **kwargs))
                self.assertTrue(out.startswith("CONFIRM_REQUIRED"),
                                (kwargs, out))
                mock_fn.assert_not_called()
                self.approve_yes()
                out = asyncio.run(fn(None, **kwargs))
                self.assertFalse(out.startswith("CONFIRM_REQUIRED"),
                                 (kwargs, out))
                mock_fn.assert_called_once()
        # session mode: unified gate passes without per-op confirm
        harness.perms.set_mode("session")
        with mock.patch.object(
                agent.vault, "status",
                return_value={"setup": True, "unlocked": True}), \
                mock.patch.object(agent.vault, "list", return_value=[]):
            out = asyncio.run(fn(None, "list"))
            self.assertIn("empty", out)


class PermissionsParallelTest(Base):
    def test_parallel_approvals_do_not_revoke(self):
        p = Permissions()
        p.request_approval("action-a")
        p.request_approval("action-b")
        self.assertEqual(len(p._pending), 2)
        # island approve A only; B still pending, then transcript yes
        self.assertTrue(p.approve_hash(p._hash("action-a")))
        self.assertEqual(p.pending_hash(), p._hash("action-b"))
        # new request must not revoke approved-but-unused A
        p.request_approval("action-c")
        self.assertTrue(p.consume_approval("action-a"))
        # transcript yes approves OLDEST pending (B, FIFO queue);
        # C remains pending for the next yes
        self.assertTrue(p.approve_pending_from_transcript("yes"))
        self.assertTrue(p.consume_approval("action-b"))
        self.assertEqual(p.pending_hash(), p._hash("action-c"))
        # voice no cancels only the oldest pending
        p.request_approval("action-d")
        self.assertFalse(p.approve_pending_from_transcript("no"))
        self.assertEqual(p.pending_hash(), p._hash("action-d"))
        p.request_approval("action-b")
        self.assertTrue(p.approve_pending_from_transcript("yes"))
        # voice cancel after yes revokes that approved-but-unused hash
        self.assertFalse(p.approve_pending_from_transcript("cancel"))
        self.assertFalse(p.consume_approval("action-b"))


class DepsProcessGroupTest(Base):
    def test_timeout_kills_whole_process_group(self):
        pidfile = os.path.join(self.tmp.name, "child.pid")
        code = ("import subprocess,sys,time;"
                "c=subprocess.Popen([sys.executable,'-c',"
                "'import time;time.sleep(30)']);"
                "open(sys.argv[1],'w').write(str(c.pid));"
                "time.sleep(30)")
        with self.assertRaises(Exception) as ctx:
            deps._run_capture([sys.executable, "-c", code, pidfile],
                              timeout=1)
        self.assertIn("timed out", str(ctx.exception).lower()
                      + type(ctx.exception).__name__.lower())
        with open(pidfile) as f:
            child = int(f.read())
        deadline = time.time() + 3
        while time.time() < deadline:
            try:
                with open(f"/proc/{child}/stat") as f:
                    state = f.read().rsplit(") ", 1)[-1].split()[0]
                if state in ("Z", "X"):
                    break
            except OSError:
                break
            time.sleep(0.05)
        else:
            self.fail(f"grandchild {child} survived group kill")
        with open(deps.__file__, encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("subprocess.run(", src)
        self.assertIn("start_new_session=True", src)
        self.assertIn("killpg", src)


class MaskingTest(Base):
    def test_event_arg_masking(self):
        cases = [
            ("remember_fact", '{"key":"city","value":"secret-city"}',
             "secret-city"),
            ("desktop_action", '{"action":"type","text":"typed-secret"}',
             "typed-secret"),
            ("web_research", '{"query":"private query words"}',
             "private query"),
            ("shell_task", '{"task":"echo private-task"}', "private-task"),
            ("write_file", '{"path":"~/n.txt","content":"note-secret"}',
             "note-secret"),
            ("vault_action", '{"action":"put_text","name":"k",'
             '"text":"api-secret"}', "api-secret"),
        ]
        for tool, args, secret in cases:
            summary = agent._summarize_tool_args(tool, args)
            self.assertNotIn(secret, summary, (tool, summary))
            self.assertIn("***", summary, (tool, summary))

    def test_diary_arg_masking(self):
        with mock.patch.object(agent.diary, "log") as log:
            agent._diary_result("shell", "shell_task task=echo secret",
                                "ok")
            agent._diary_result("memory", "Remembered k: value=secret",
                                "ok")
            agent._diary_result("web", "research query=secret words",
                                "ok")
        logged = " ".join(str(c) for c in log.call_args_list)
        self.assertNotIn("secret", logged)
        self.assertIn("***", logged)


if __name__ == "__main__":
    unittest.main()
