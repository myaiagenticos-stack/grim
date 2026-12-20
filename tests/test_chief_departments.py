"""Chief fix F: departments fail-closed routing/gates/honesty 💀

Covers: rejected sys/file/desk/browser/core action overrides,
unknown-action unavailable, always-confirm reclassification,
core informational downgrade/SKIP, power route no confirm loop,
helper-verb-missing Partial + status notes, 29 departments,
Partial route=none relabelled Missing/manual, browser
fill/upload always-confirm + snapshot/download route fix.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

from core import departments as d


class FakeBrowser:
    DOWNLOADS = "~/grim-downloads"
    _last_download = ""

    def __init__(self):
        self.calls = []

    def browser_status(self):
        return ("Grim Browser: local agent-browser Chromium "
                "/tmp/chrome-linux64/chrome; Brave not used")

    async def snapshot(self):
        self.calls.append(("snapshot", "", ""))
        return "URL: https://example.com\n- button \"Go\""

    async def action(self, action, target="", text=""):
        self.calls.append((action, target, text))
        return f"browser {action}"


class TestCountsAndWording(unittest.TestCase):
    def test_coverage_counts_exact(self):
        self.assertEqual(
            d.coverage_counts(),
            {"Tested": 27, "Implemented": 174, "Partial": 172,
             "Missing": 65, "Unsupported": 1, "total": 439,
             "departments": 29})

    def test_29_departments_wording(self):
        status = d.department_status()
        self.assertIn("29 departments", status)
        self.assertIn("439 capabilities", status)
        self.assertNotIn("architecture", status)
        md = d.render_markdown()
        self.assertIn("29-Department", md)
        self.assertIn("**29 departments · 439 capabilities**", md)
        self.assertNotIn("30-Department", md)
        self.assertNotIn("architecture section", md)

    def test_no_partial_route_none(self):
        for cap in d.CAPABILITIES.values():
            if cap["route"] == "none":
                self.assertIn(cap["status"],
                              ("Missing", "Unsupported"), cap)
                self.assertIn("missing/manual", cap["note"], cap)
            if cap["status"] == "Partial":
                self.assertNotEqual(cap["route"], "none", cap)

    def test_every_default_classifies_honestly(self):
        for cap in d.CAPABILITIES.values():
            level = d.classify(cap["id"])[2]
            if cap["status"] in ("Missing", "Unsupported"):
                self.assertEqual(level, "unavailable", cap)
            else:
                self.assertNotEqual(level, "unavailable", cap)


class TestRejectedOverrides(unittest.TestCase):
    # (capability, differing override that used to be ignored
    # while the default ran)
    CASES = [("OS-14", "shutdown"),      # sys:power_mode
             ("FS-01", "delete"),        # file:open
             ("GUI-01", "close"),        # desk:snapshot
             ("WEB-05", "fill"),         # browser:snapshot
             ("AG-01", "shell"),         # core:harness_status
             ("FS-05", "chmod")]         # none

    def test_differing_override_unavailable(self):
        for cid, action in self.CASES:
            cap, route, level = d.classify(cid, action)
            self.assertEqual(level, "unavailable", (cid, action))
            self.assertEqual(route, cap["route"], (cid, action))
            self.assertFalse(d.needs_confirm(cid, action))
            self.assertFalse(d.is_read_only(cid, action))

    def test_differing_override_runs_nothing(self):
        for cid, action in self.CASES:
            out = d.department_action(cid, action, "x", "y")
            self.assertTrue(out.startswith("ERROR:"), (cid, out))
            self.assertIn("Nothing was run", out, (cid, out))

    def test_explicit_default_override_allowed(self):
        for cid in ("OS-14", "FS-01", "GUI-01", "WEB-05", "AG-01"):
            act = d.CAPABILITIES[cid]["route"].partition(":")[2]
            self.assertNotEqual(d.classify(cid, act)[2],
                                "unavailable", cid)
            # normalization: case / separators still the default
            self.assertNotEqual(
                d.classify(cid, act.upper().replace("_", "-"))[2],
                "unavailable", cid)

    def test_unknown_hands_action_fail_closed(self):
        for cid, action in (("OS-01", "bogus_action"),
                            ("NET-02", "network:wifi_connect"),
                            ("OS-01", "!!!"),
                            ("HW-02", "process_kill")):
            self.assertEqual(d.classify(cid, action)[2],
                             "unavailable", (cid, action))
            out = d.department_action(cid, action)
            self.assertTrue(out.startswith("ERROR:"), out)
            self.assertIn("Nothing was run", out)

    def test_known_same_module_override_still_works(self):
        cap, route, level = d.classify("NET-02", "wifi_scan")
        self.assertEqual((route, level),
                         ("network:wifi_scan", "read_only"))


class TestAlwaysConfirmReclassification(unittest.TestCase):
    CASES = [("OS-06", "service_enable"),
             ("OS-06", "service_disable"),
             ("NET-02", "wifi_connect"),
             ("NET-02", "wifi_disconnect"),
             ("NET-09", "vpn_down"),
             ("BT-08", ""),                    # bt_trust default
             ("PRN-03", "cups_cancel"),
             ("PRN-01", "fprintd_verify"),     # system_api module
             ("APP-10", "portal_screenshot"),
             ("AG-10", "macro_record_start"),
             ("AG-10", "macro_record_stop"),
             ("AG-10", "macro_add_step"),
             ("AG-10", "macro_delete"),
             ("AG-10", "macro_replay"),
             ("AG-10", "trigger_add"),
             ("AG-10", "trigger_delete"),
             ("FS-19", "file_watch_add"),
             ("FS-19", "file_watch_delete"),
             ("WEB-07", ""),                   # browser fill
             ("WEB-09", "")]                   # browser upload

    def test_always_confirm(self):
        for cid, action in self.CASES:
            self.assertEqual(d.classify(cid, action)[2],
                             "always_confirm", (cid, action))
            self.assertTrue(d.needs_confirm(cid, action),
                            (cid, action))
            self.assertFalse(d.is_read_only(cid, action),
                             (cid, action))

    def test_routes_registered(self):
        for route in ("os_core:service_enable",
                      "os_core:service_disable",
                      "network:wifi_connect",
                      "network:wifi_disconnect", "network:vpn_down",
                      "audio_bt:bt_trust", "system_api:cups_cancel",
                      "system_api:fprintd_verify",
                      "system_api:portal_screenshot",
                      "small_controls:macro_delete",
                      "small_controls:trigger_add",
                      "small_controls:file_watch_add",
                      "browser:fill", "browser:upload"):
            self.assertIn(route, d.ALWAYS_CONFIRM_ROUTES)


class TestCoreInformational(unittest.TestCase):
    IDS = ("AUD-12", "AG-02", "AG-18",          # voice
           "DEV-04",                            # shell
           "PRO-10", "MED-05", "MED-10",        # convert
           "AG-05", "AG-06", "AG-08", "AG-13",  # plan/reminder/mem
           "AG-11", "AG-20",                    # auto_test
           "AG-15", "AG-16")                    # diary/undo

    def test_downgraded_partial_with_note(self):
        for cid in self.IDS:
            cap = d.CAPABILITIES[cid]
            self.assertEqual(cap["status"], "Partial", cap)
            self.assertIn("informational route only", cap["note"],
                          cap)
            self.assertIn("informational",
                          d.department_status(cid), cid)

    def test_action_is_honest_skip(self):
        for cid in self.IDS:
            out = d.department_action(cid)
            self.assertTrue(out.startswith("SKIP:"), (cid, out))
            self.assertIn("No action was run", out, (cid, out))


class TestPowerRoute(unittest.TestCase):
    CASES = [("PWR-04", "core:suspend", "suspend"),
             ("PWR-06", "core:shutdown", "shut down"),
             ("PWR-07", "core:restart", "restart")]

    def test_distinct_always_confirm_routes(self):
        for cid, route, _say in self.CASES:
            self.assertEqual(d.CAPABILITIES[cid]["route"], route)
            self.assertEqual(d.CAPABILITIES[cid]["status"],
                             "Partial")
            self.assertEqual(d.classify(cid)[2], "always_confirm")
            self.assertFalse(d.is_read_only(cid))

    def test_no_confirm_loop_terminal_skip(self):
        for cid, _route, say in self.CASES:
            out = d.department_action(cid)
            self.assertTrue(out.startswith("SKIP:"), out)
            self.assertNotIn("CONFIRM_REQUIRED", out)
            self.assertIn(f"Say '{say}'", out)

    def test_mismatched_power_target_rejected(self):
        out = d.department_action("PWR-06", "", "restart")
        self.assertTrue(out.startswith("ERROR:"), out)


class TestHelperVerbMissing(unittest.TestCase):
    def test_partial_with_status_text(self):
        for cid, frag in (("INS-03", "no bootable-create verb"),
                          ("NET-08", "no ufw-status"),
                          ("SEC-06", "no ufw verb"),
                          ("SEC-02", "apt-install")):
            cap = d.CAPABILITIES[cid]
            self.assertEqual(cap["status"], "Partial", cap)
            self.assertIn(frag, cap["note"], cap)
            self.assertIn(frag, d.department_status(cid), cid)
            self.assertIn(frag, d.render_markdown(), cid)

    def test_helper_action_lists_real_verbs(self):
        out = d.department_action("SEC-02")
        self.assertIn("apt-remove", out)
        self.assertIn("no service/firewall/hostname/bootable",
                      out)


class TestBrowserRoutes(unittest.TestCase):
    def setUp(self):
        self.fake = FakeBrowser()
        d._MODULES["browser_hands"] = self.fake

    def tearDown(self):
        d._MODULES.pop("browser_hands", None)

    def test_snapshot_uses_snapshot_entry_point(self):
        self.assertEqual(d.classify("WEB-05")[2], "read_only")
        out = d.department_action("WEB-05")
        self.assertIn("example.com", out)
        self.assertEqual(self.fake.calls[0][0], "snapshot")

    def test_download_reports_not_starts(self):
        self.assertEqual(d.classify("WEB-08")[2], "read_only")
        out = d.department_action("WEB-08")
        self.assertIn("auto-save", out)
        self.assertIn("does not start a download", out)
        self.assertIn("none this session", out)
        self.fake._last_download = "~/grim-downloads/a.pdf"
        self.assertIn("a.pdf", d.department_action("WEB-08"))
        self.assertEqual(self.fake.calls, [])  # no action() call

    def test_status_local_browser_check(self):
        out = d.department_action("WEB-01")
        self.assertIn("local agent-browser Chromium", out)
        self.assertIn("Brave not used", out)

    def test_fill_upload_dispatch_after_gate(self):
        self.assertEqual(d.department_action("WEB-07", "", "q", "x"),
                         "browser fill")
        self.assertEqual(
            d.department_action("WEB-09", "", "~/Documents/a.pdf"),
            "browser upload")


if __name__ == "__main__":
    unittest.main()
