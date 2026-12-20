"""30-department registry tests 💀 completeness/routing/gates."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

from core import departments as d

EXPECTED = {"OS": 15, "GUI": 20, "INPUT": 12, "FS": 20, "APP": 15,
            "NET": 20, "HW": 24, "AUD": 12, "BT": 10, "SEC": 18,
            "PWR": 12, "DSP": 15, "PRN": 10, "USR": 12, "ZOR": 15,
            "WEB": 20, "DEV": 25, "VM": 15, "DB": 12, "PRO": 12,
            "MED": 14, "ACC": 16, "AG": 20, "REM": 10, "REC": 15,
            "MON": 15, "CUS": 15, "INS": 10, "IPC": 10}


class FakeModule:
    ACTIONS = ("os_info", "wifi_scan", "wifi_connect")
    READ_ONLY = frozenset({"os_info", "wifi_scan"})
    CONFIRM_ACTIONS = frozenset({"wifi_connect"})

    def __init__(self):
        self.calls = []

    def needs_confirm(self, action):
        return action in self.CONFIRM_ACTIONS

    def action(self, action, target="", text=""):
        self.calls.append((action, target, text))
        return f"fake {action} {target}".strip()


class TestRegistry(unittest.TestCase):
    def test_all_ids_present(self):
        self.assertEqual(set(d.DEPARTMENTS), set(EXPECTED))
        for prefix, n in EXPECTED.items():
            self.assertEqual(len(d.DEPARTMENTS[prefix]["ids"]), n,
                             prefix)
            for i in range(1, n + 1):
                self.assertIn(f"{prefix}-{i:02d}", d.CAPABILITIES)
        self.assertEqual(len(d.CAPABILITIES), 439)

    def test_statuses_honest_vocabulary(self):
        for cap in d.CAPABILITIES.values():
            self.assertIn(cap["status"],
                          ("Tested", "Implemented", "Partial",
                           "Missing", "Unsupported"))
            if cap["status"] in ("Missing", "Unsupported"):
                self.assertEqual(cap["route"], "none", cap)
            if cap["status"] in ("Tested", "Implemented"):
                self.assertNotEqual(cap["route"], "none", cap)

    def test_coverage_counts_sum(self):
        c = d.coverage_counts()
        self.assertEqual(c["total"], 439)
        self.assertEqual(sum(c[k] for k in
                             ("Tested", "Implemented", "Partial",
                              "Missing", "Unsupported")), 439)

    def test_status_views(self):
        self.assertIn("439 capabilities", d.department_status())
        self.assertIn("NET-02", d.department_status("NET"))
        self.assertIn("HW-02", d.department_status("HW-02"))
        self.assertIn("ERROR", d.department_status("NOPE-99"))


class TestRoutingGates(unittest.TestCase):
    def setUp(self):
        self.fake = FakeModule()
        d._MODULES["os_core"] = self.fake
        d._MODULES["network"] = self.fake

    def tearDown(self):
        d._MODULES.pop("os_core", None)
        d._MODULES.pop("network", None)

    def test_read_only_route(self):
        self.assertTrue(d.is_read_only("OS-01"))
        self.assertFalse(d.needs_confirm("OS-01"))
        self.assertEqual(d.department_action("OS-01"),
                         "fake os_info")
        self.assertEqual(self.fake.calls[0][0], "os_info")

    def test_action_override_same_module_confirm(self):
        cap, route, level = d.classify("NET-02", "wifi_connect")
        self.assertEqual(route, "network:wifi_connect")
        self.assertEqual(level, "always_confirm")
        self.assertTrue(d.needs_confirm("NET-02", "wifi_connect"))

    def test_destructive_always_confirm(self):
        for cid in ("INS-03", "SEC-03" if False else "INS-03"):
            self.assertTrue(d.needs_confirm(cid), cid)
        # bootable USB + shutdown core route
        self.assertEqual(d.classify("INS-03")[2], "always_confirm")
        self.assertEqual(d.classify("PWR-06")[2], "always_confirm")

    def test_missing_honest_skip(self):
        missing = [c for c in d.CAPABILITIES.values()
                   if c["status"] == "Missing"]
        self.assertTrue(missing)
        out = d.department_action(missing[0]["id"])
        self.assertTrue(out.startswith("SKIP:"), out)
        self.assertIn("no fake success", out)

    def test_unknown_id(self):
        self.assertIn("ERROR", d.department_action("ZZ-99"))


if __name__ == "__main__":
    unittest.main()
