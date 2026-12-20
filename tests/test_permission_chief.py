"""Chief permission regressions: FULL/AUTONOMOUS subtitle zero ask."""
import asyncio, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("HOME", tempfile.mkdtemp())

from core import harness
from core.permissions import Permissions
from hands import browser_hands as bh


class TestChiefPermission(unittest.TestCase):
    def test_unknown_click_ref_not_pay(self):
        bh._ref_labels.clear()
        self.assertFalse(bh.is_sensitive("click_ref", "f7e142"))
        import agent
        self.assertEqual(agent._browser_gate_action("click_ref", "f7e142"),
                         "gui_action")

    def test_known_pay_ref_still_pay(self):
        bh._ref_labels["e9"] = '- button "Pay now" [ref=e9]'
        import agent
        self.assertEqual(agent._browser_gate_action("click_ref", "e9"), "pay")
        bh._ref_labels.clear()

    def test_full_autonomous_no_confirm_subtitle(self):
        p = Permissions()
        p.set_mode("full")
        for action in ("gui_action", "browser", "click_ref"):
            self.assertFalse(p.needs_confirm(action))
        self.assertTrue(p.needs_confirm("pay"))
        self.assertTrue(p.needs_confirm("system_shutdown"))

    def test_kill_switch_no_grant_from_once(self):
        p = Permissions(); p.set_mode("once")
        out = p.kill_switch()
        self.assertIn("unchanged", out)
        self.assertFalse(p.is_full())

    def test_quality_status_parse(self):
        self.assertEqual(bh.parse_quality("status"), "status")
        self.assertEqual(bh.parse_quality("current quality"), "status")
        self.assertEqual(bh.parse_quality("available max"), "status")
        self.assertEqual(bh.parse_quality("max"), 2160)
        self.assertEqual(bh.parse_quality("1080p"), 1080)

    def test_desktop_false_positives(self):
        self.assertIsNone(harness.desktop_always_confirm(
            "click_name", "Subtitles", target_window="Shutdown settings"))
        self.assertIsNone(harness.desktop_always_confirm(
            "type", "", text="turn off subtitles"))
        self.assertEqual(harness.desktop_always_confirm(
            "click_name", "Shutdown"), "system_shutdown")
        self.assertEqual(harness.desktop_always_confirm(
            "click_name", "Pay now"), "pay")

    def test_anti_loop_stale_not_failure(self):
        harness.reset_anti_loop()
        for _ in range(3):
            harness.anti_loop_record(
                "browser_action", {"action": "click_ref", "target": "f7e142"},
                "ERROR: unknown/stale ref 'f7e142'")
        self.assertIsNone(harness.anti_loop_check(
            "browser_action", {"action": "click_ref", "target": "f7e142"}))

    def test_yt_subtitles_and_status_mock(self):
        async def fake_eval(name, param=None, timeout=30):
            if name == "yt_subtitles":
                return {"on": False, "want": False}
            if name == "yt_quality_get":
                return 720
            if name == "yt_quality_status":
                return {"current": "720p", "current_p": 720,
                        "avail": [144, 360, 720, 1080], "max": 1080}
            raise AssertionError(name)
        orig_eval, orig_url = bh._ab_eval, bh._ab_url
        orig_ensure, orig_tabs = bh._ab_ensure_session, bh._ab_tabs
        bh._ab_eval = fake_eval
        async def fake_url(): return "https://www.youtube.com/watch?v=x"
        async def fake_ensure(): return {"url": "https://www.youtube.com/watch?v=x"}
        async def fake_tabs(): return [{"url": "https://www.youtube.com/watch?v=x", "active": True}]
        bh._ab_url, bh._ab_ensure_session, bh._ab_tabs = fake_url, fake_ensure, fake_tabs
        try:
            out = asyncio.run(bh._ab_action("yt_subtitles", "off"))
            self.assertIn("subtitles off", out)
            out = asyncio.run(bh._ab_action("yt_quality", "status"))
            self.assertIn("current 720p", out)
            self.assertIn("available max 1080p", out)
        finally:
            bh._ab_eval, bh._ab_url = orig_eval, orig_url
            bh._ab_ensure_session, bh._ab_tabs = orig_ensure, orig_tabs


if __name__ == "__main__":
    unittest.main()
