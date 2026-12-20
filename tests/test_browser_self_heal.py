"""Browser self-heal regressions (live report 2026-12-19 23:29):
Chromium executable missing -> Grim installs itself + retries;
'patchright install' shell route mapped to venv module form;
anti-loop resets on Mirza repeat / self-heal / 60s, never permanent.
"""
import asyncio
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from core import deps, harness
from hands import agent_browser as AB
from hands import browser_hands as BH


class TestEnsureBrowserChromium(unittest.TestCase):
    def test_missing_exe_installs_via_venv_module_and_verifies(self):
        with tempfile.TemporaryDirectory() as home:
            exe_dir = os.path.join(
                home, ".cache/ms-playwright/chromium-1248/chrome-linux64")
            calls = []

            def runner(argv, timeout):
                calls.append(list(argv))
                os.makedirs(exe_dir)
                exe = os.path.join(exe_dir, "chrome")
                open(exe, "w").close()
                os.chmod(exe, 0o755)
                return subprocess.CompletedProcess(argv, 0, "ok", "")

            progress = []
            with mock.patch.dict(os.environ, {"HOME": home}), \
                    mock.patch.object(deps, "_ensure_pip_locked",
                                      return_value=(True, "ready")):
                ok, msg, exe = deps.ensure_browser_chromium(
                    "patchright", runner=runner,
                    progress=lambda t, d, p: progress.append((t, d, p)))
            self.assertTrue(ok, msg)
            self.assertTrue(exe.endswith("chrome-linux64/chrome"))
            # venv module form, never bare `patchright` CLI
            self.assertEqual(calls[0][1:], ["-m", "patchright",
                                            "install", "chromium"])
            self.assertEqual(calls[0][0], sys.executable)
            self.assertTrue(progress)  # Island progress emitted

    def test_existing_exe_no_install(self):
        with tempfile.TemporaryDirectory() as home:
            exe_dir = os.path.join(
                home, ".cache/ms-playwright/chromium-1248/chrome-linux64")
            os.makedirs(exe_dir)
            exe = os.path.join(exe_dir, "chrome")
            open(exe, "w").close()
            os.chmod(exe, 0o755)
            with mock.patch.dict(os.environ, {"HOME": home}):
                ok, _msg, found = deps.ensure_browser_chromium(
                    runner=lambda a, t: self.fail("install must not run"))
            self.assertTrue(ok)
            self.assertEqual(found, exe)


class TestShellRoute(unittest.TestCase):
    def test_patchright_install_routes_structured(self):
        for task in ("patchright install", "patchright install chromium",
                     "playwright install chromium",
                     "agent-browser install",
                     ".venv/bin/patchright install chromium"):
            kind, payload = harness.parse_task(task)
            self.assertEqual(kind, "browser_install", task)
            self.assertIn(payload, ("patchright", "playwright",
                                    "agent-browser"))

    def test_shell_task_patchright_install_self_heals_and_resets_loop(self):
        harness.reset_anti_loop()
        # Arm the anti-loop streak like the live failure did.
        args = {"action": "open", "target": "youtube.com", "text": ""}
        harness.anti_loop_record("browser_action", args, "ERROR: boom")
        harness.anti_loop_record("browser_action", args, "ERROR: boom")
        self.assertIsNotNone(harness.anti_loop_check("browser_action", args))
        with mock.patch.object(
                deps, "ensure_browser_chromium",
                return_value=(True, "Chromium installed", "/x/chrome")):
            out = harness.run_shell_task_sync("patchright install",
                                              approved=True)
        self.assertIn("✅", out)
        # Self-heal success cleared the block: retry allowed.
        self.assertIsNone(harness.anti_loop_check("browser_action", args))


class TestAntiLoopReset(unittest.TestCase):
    def setUp(self):
        harness.reset_anti_loop()
        self.args = {"action": "open", "target": "youtube.com", "text": ""}

    def tearDown(self):
        harness.reset_anti_loop()

    def _arm(self):
        harness.anti_loop_record("browser_action", self.args, "ERROR: x")
        harness.anti_loop_record("browser_action", self.args, "ERROR: x")
        self.assertIsNotNone(
            harness.anti_loop_check("browser_action", self.args))

    def test_user_repeat_resets(self):
        self._arm()
        harness.note_user_request()  # Mirza: "YouTube open karo" again
        self.assertIsNone(harness.anti_loop_check("browser_action", self.args))

    def test_window_is_60s_not_permanent(self):
        self.assertEqual(harness._ANTI_LOOP_WINDOW, 60.0)
        self._arm()
        with harness._anti_lock:
            for entry in harness._anti_streaks.values():
                entry["at"] -= 61.0
        self.assertIsNone(harness.anti_loop_check("browser_action", self.args))

    def test_block_message_names_self_fix(self):
        self._arm()
        msg = harness.anti_loop_check("browser_action", self.args)
        self.assertIn("self-heal", msg)
        self.assertIn("60s", msg)


class TestMissingExeHealRetry(unittest.TestCase):
    def test_missing_executable_detection(self):
        self.assertTrue(BH._missing_executable(
            "BrowserType.launch_persistent_context: Executable doesn't "
            "exist at /home/agent/.cache/ms-playwright/chromium-1248/"
            "chrome-linux64/chrome"))
        self.assertFalse(BH._missing_executable("net::ERR_NAME_NOT_RESOLVED"))

    def test_open_timeout_cap_20s(self):
        self.assertEqual(BH.OPEN_TIMEOUT, 20.0)

        async def slow(*a, **k):
            await asyncio.sleep(5)
            return "late"

        with mock.patch.object(BH, "_action_inner", slow), \
                mock.patch.object(BH, "chromium_path",
                                  return_value="/x/chrome"), \
                mock.patch.object(BH, "OPEN_TIMEOUT", 0.05):
            out = asyncio.run(BH.action("open", "youtube.com"))
        self.assertIn("20s", out)
        self.assertIn("anti-loop block nahi", out)

    def test_agent_browser_attempt_reset(self):
        AB._install_attempted = True
        AB._chromium_attempted = True
        AB.reset_install_attempts()
        self.assertFalse(AB._install_attempted)
        self.assertFalse(AB._chromium_attempted)


if __name__ == "__main__":
    unittest.main()
