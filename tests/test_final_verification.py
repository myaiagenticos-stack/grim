import os, tempfile, unittest
from unittest import mock

class FinalVerification(unittest.TestCase):
    def test_pay_and_turn_off_always_confirm(self):
        from core.harness import desktop_always_confirm
        for name in ("Buy", "Donate", "Send money", "Subscribe",
                     "Withdraw", "Order now"):
            self.assertEqual(desktop_always_confirm("click_name", name), "pay", name)
        self.assertEqual(desktop_always_confirm("click_name", "Turn Off"),
                         "system_shutdown")
        self.assertEqual(desktop_always_confirm("click_name", "Switch off"),
                         "system_shutdown")

    def test_protected_paths_in_data_and_remote(self):
        with tempfile.TemporaryDirectory() as home:
            with mock.patch.dict(os.environ, {"HOME": home}):
                ssh = os.path.join(home, ".ssh"); os.makedirs(ssh)
                key = os.path.join(ssh, "id_rsa")
                open(key, "w").write("x")
                from hands import data, remote_recovery
                p, err = data._home_path(key)
                self.assertIsNone(p); self.assertIn("protected", err)
                self.assertIsNone(remote_recovery._in_home(ssh))

    def test_autotest_skips_preexisting_windows(self):
        from core import autotest
        class Ctx: windows_before = ["notes - Mousepad", "Settings"]
        with self.assertRaises(autotest.SkipStep):
            autotest.step05_mousepad(Ctx())
        with self.assertRaises(autotest.SkipStep):
            autotest.step06_settings(Ctx())

    def test_coord_scale_click_resolution(self):
        from hands import x11_hands
        with mock.patch.dict(os.environ, {"GRIM_COORD_SCALE": "1.25"}):
            bounds = (100, 100, 100, 40)  # centre 150,120 -> 188,150
            for xy in ((150, 120), (188, 150), (-1, -1)):
                x, y, err = x11_hands._resolve_click_xy(
                    xy[0], xy[1], "snapshot bounds 100,100,100,40", bounds, "", "click")
                self.assertEqual((x, y, err), (188, 150, ""), xy)

if __name__ == "__main__":
    unittest.main()
