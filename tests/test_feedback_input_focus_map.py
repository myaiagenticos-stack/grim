import asyncio, json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import permissions as perm_mod
from hands import window_map, input_hands, browser_hands

class FullGate(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.old = perm_mod.STATE
        perm_mod.STATE = os.path.join(self.td.name, "permissions.json")
        self.p = perm_mod.Permissions(); self.p.set_mode("full")
    def tearDown(self):
        perm_mod.STATE = self.old; self.td.cleanup()
    def test_full_zero_permission(self):
        self.assertTrue(self.p.is_full())
        for a in ("gui_action", "network_check", "click", "department_action",
                  "package_install", "empty_trash"):
            self.assertFalse(self.p.needs_confirm(a), a)
        self.assertTrue(self.p.needs_confirm("shutdown"))
        self.assertTrue(self.p.needs_confirm("pay_now"))
    def test_personality_no_always_confirm_contradiction(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        txt = open(os.path.join(root, "personality/AGENTS.md")).read()
        self.assertNotIn("ALWAYS confirm even in full", txt)
        self.assertNotIn("Risky system actions need", txt)

class InputTimeout(unittest.TestCase):
    def test_timeout_cap_3s_and_no_sync(self):
        seen = []
        old = input_hands._runner
        input_hands._runner = lambda cmd, timeout, *a: (seen.append((cmd, timeout)) or (0, "", ""))
        try:
            input_hands._run(["xdotool", "key", "Return"], timeout=15)
            self.assertLessEqual(seen[0][1], 3)
        finally:
            input_hands._runner = old
        src = open(input_hands.__file__).read()
        self.assertNotIn('"mousemove", "--sync"', src)
        self.assertIn("click_current_position", input_hands.ACTIONS)
        self.assertIn("dialog_enter", input_hands.ACTIONS)
        self.assertIn("window_process_map", input_hands.ACTIONS)

class FocusMap(unittest.TestCase):
    def test_focus_disagreement_and_retry(self):
        calls = []
        def runner(cmd, timeout=3):
            calls.append(cmd)
            if cmd[:2] == ["xdotool", "getactivewindow"]:
                return 0, "100\n", ""
            if cmd[:2] == ["xprop", "-root"]:
                return 0, "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x64\n", ""
            return 0, "", ""
        window_map._runner = runner
        window_map._sleep = lambda s: None
        ok, detail = window_map.focus_verified(100)
        self.assertTrue(ok, detail)
    def test_process_map_proc(self):
        with tempfile.TemporaryDirectory() as td:
            pid = os.getpid()
            info = window_map.process_info(pid)
            self.assertEqual(info["pid"], pid)
            self.assertTrue(info["exe"] or info["comm"])

class SpokenShutdown(unittest.TestCase):
    def test_clean_and_async(self):
        try:
            import agent
        except ModuleNotFoundError:
            self.skipTest("agent deps not in system python")
        out = agent.clean_spoken_text(
            "internal_thought: secret plan\nBro ho gaya ```print(1)``` done")
        self.assertNotIn("internal_thought", out)
        self.assertNotIn("print", out)
        self.assertTrue(asyncio.iscoroutinefunction(agent._shutdown_flush_async))

class BrowserReuse(unittest.TestCase):
    def test_url_key_youtube(self):
        a = browser_hands._url_key("https://www.youtube.com/watch?v=abc&t=9")
        b = browser_hands._url_key("https://youtube.com/watch?v=abc")
        self.assertEqual(a, b)
    def test_no_viewport_maximized(self):
        src = open(browser_hands.__file__).read()
        self.assertIn("no_viewport=True", src)
        self.assertNotIn("viewport=None", src)
        self.assertIn("--start-maximized", src)
        self.assertIn("clearDeviceMetricsOverride", src)
        self.assertIn("Reused existing tab (no duplicate)", src)

if __name__ == "__main__":
    unittest.main()
