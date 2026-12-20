"""system_api tests: mocked _runner only, no real service touched.
Run: python3 -m unittest tests.test_system_api (from project root)
or python3 tests/test_system_api.py"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hands import system_api as SA  # noqa: E402


class FakeRunner:
    """Routes: list of (prefix_tuple_or_callable, (rc,out,err)).
    Unmatched commands = absent tool (127), like a missing binary."""
    def __init__(self, routes=()):
        self.routes = list(routes)
        self.calls = []

    def __call__(self, cmd, timeout):
        self.calls.append((list(cmd), timeout))
        for match, result in self.routes:
            ok = match(cmd) if callable(match) \
                else list(cmd[:len(match)]) == list(match)
            if ok:
                return result(cmd) if callable(result) else result
        return 127, "", f"{cmd[0]}: command not found"


def run(routes, action, target="", text=""):
    fake = FakeRunner(routes)
    with mock.patch.object(SA, "_runner", fake):
        out = SA.action(action, target, text)
    return out, fake


class TestClassification(unittest.TestCase):
    def test_actions_tuple_complete_and_unique(self):
        self.assertEqual(len(SA.ACTIONS), 41)
        self.assertEqual(len(set(SA.ACTIONS)), 41)
        for a in ("portal_screenshot", "udisks_eject", "fwupd_install",
                  "cups_cancel", "pointer_speed", "fprintd_verify",
                  "package_remove", "service_restart", "journal_errors",
                  "package_count", "package_search"):
            self.assertIn(a, SA.ACTIONS)

    def test_confirm_classification(self):
        for a in ("udisks_unmount", "udisks_eject", "fwupd_install",
                  "xinput_disable", "package_install",
                  "package_remove", "service_restart"):
            self.assertTrue(SA.needs_confirm(a), a)
            self.assertIn(a, SA.CONFIRM_ACTIONS)
            self.assertNotIn(a, SA.READ_ONLY)
        for a in ("udisks_list", "fwupd_updates", "cups_jobs",
                  "systemd_failed", "journal_errors", "xinput_list",
                  "package_updates", "portal_file_chooser"):
            self.assertFalse(SA.needs_confirm(a), a)
            self.assertIn(a, SA.READ_ONLY)
        self.assertFalse(SA.needs_confirm("nope"))
        self.assertTrue(SA.needs_confirm(" FWUPD_INSTALL "))

    def test_unknown_action_error_no_runner(self):
        out, fake = run([], "rm_rf_everything")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.calls, [])


class TestAbsentGraceful(unittest.TestCase):
    def test_read_only_absent_is_skip(self):
        targets = {"udisks_smart": "/dev/sda"}
        for a in sorted(SA.READ_ONLY):
            out, _ = run([], a, targets.get(a, ""))
            self.assertTrue(out.startswith("SKIP:"), (a, out))
            self.assertIn("not available", out, a)

    def test_destructive_absent_is_error_not_skip(self):
        targets = {"udisks_unmount": "/dev/sdb1",
                   "udisks_eject": "/dev/sdb",
                   "fwupd_install": "",
                   "xinput_disable": "12",
                   "package_install": "htop",
                   "package_remove": "htop",
                   "service_restart": "cups"}
        for a, t in targets.items():
            out, _ = run([], a, t)
            self.assertTrue(out.startswith("ERROR"), (a, out))
            self.assertNotIn("SKIP", out, a)

    def test_dbus_service_unknown_is_skip_for_read_only(self):
        err = ("Error: GDBus.Error:org.freedesktop.DBus.Error."
               "ServiceUnknown: The name org.freedesktop.GeoClue2 "
               "was not provided by any .service files")
        out, _ = run([(("gdbus",), (1, "", err))], "geoclue_status")
        self.assertTrue(out.startswith("SKIP:"), out)


class TestInjectionRejected(unittest.TestCase):
    def test_bad_targets_never_run(self):
        cases = [
            ("udisks_mount", "/dev/sdb1; rm -rf /"),
            ("udisks_unmount", "../../etc/passwd"),
            ("udisks_eject", "/dev/sda/../../etc"),
            ("udisks_smart", "sdb1 $(reboot)"),
            ("cups_cancel", "job-1; reboot"),
            ("cups_default", "-oProxyCommand=evil"),
            ("cups_default", "printer name"),
            ("package_install", "htop; rm -rf /"),
            ("package_install", "htop+"),
            ("package_remove", "--purge"),
            ("package_remove", "UPPER"),
            ("service_restart", "cups; reboot"),
            ("service_restart", "-.service"),
            ("service_restart", "../cups.service"),
            ("xinput_disable", "12; reboot"),
            ("xinput_enable", "$(id)"),
            ("pointer_speed", "12|cat"),
            ("fwupd_install", "abc; reboot"),
        ]
        for a, t in cases:
            out, fake = run([], a, t)
            self.assertTrue(out.startswith("ERROR"), (a, t, out))
            self.assertIn("invalid", out, (a, t, out))
            self.assertEqual(fake.calls, [], (a, t, fake.calls))

    def test_pointer_speed_bad_value(self):
        for v in ("fast", "2.5", "-9"):
            out, fake = run([], "pointer_speed", "12", v)
            self.assertTrue(out.startswith("ERROR"), out)
            self.assertEqual(fake.calls, [])


class TestPortal(unittest.TestCase):
    def test_screenshot_request_handle(self):
        out, fake = run([(("gdbus",), (0, "(objectpath "
                         "'/org/freedesktop/portal/desktop/request/"
                         "1_42',)\n", ""))], "portal_screenshot")
        self.assertIn("Screenshot requested", out)
        self.assertIn("1_42", out)
        cmd = fake.calls[0][0]
        self.assertIn("org.freedesktop.portal.Screenshot.Screenshot", cmd)

    def test_notify_escapes_gvariant(self):
        out, fake = run([(("gdbus",), (0, "()\n", ""))],
                        "portal_notify", "", "it's <b>done</b> \\ ok")
        self.assertIn("Notification sent", out)
        payload = fake.calls[0][0][-1]
        self.assertIn("it\\'s", payload)
        self.assertIn("\\\\ ok", payload)

    def test_notify_needs_text(self):
        out, fake = run([], "portal_notify")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.calls, [])

    def test_settings_parse(self):
        sample = ("({'org.freedesktop.appearance': {'color-scheme': "
                  "<uint32 1>, 'accent-color': <(0.2, 0.4, 1.0)>}},)\n")
        out, _ = run([(("gdbus",), (0, sample, ""))], "portal_settings")
        self.assertIn("prefer dark", out)
        self.assertIn("rgb(51, 102, 255)", out)

    def test_file_chooser_info_only_never_opens(self):
        out, fake = run([(("gdbus",), (0, "(<uint32 4>,)\n", ""))],
                        "portal_file_chooser")
        self.assertIn("available", out)
        self.assertIn("version 4", out)
        self.assertIn("interactive", out)
        self.assertNotIn("OpenFile", " ".join(fake.calls[0][0]))


class TestUdisks(unittest.TestCase):
    STATUS = ("MODEL                     REVISION  SERIAL       DEVICE\n"
              "SanDisk Ultra             1.00      4C530001     sdb\n"
              "Samsung SSD 980           3B4Q      S64DNF0      nvme0n1\n")

    def test_list_parse(self):
        out, _ = run([(("udisksctl", "status"), (0, self.STATUS, ""))],
                     "udisks_list")
        self.assertIn("Drives (2)", out)
        self.assertIn("sdb — SanDisk Ultra", out)
        self.assertIn("nvme0n1", out)

    def test_mount_bare_device_normalized(self):
        out, fake = run([(("udisksctl", "mount"),
                          (0, "Mounted /dev/sdb1 at "
                              "/media/mirza/USB.\n", ""))],
                        "udisks_mount", "sdb1")
        self.assertIn("Mounted /dev/sdb1 at /media/mirza/USB", out)
        self.assertEqual(fake.calls[0][0],
                         ["udisksctl", "mount", "-b", "/dev/sdb1"])

    def test_unmount_verified_and_still_mounted(self):
        routes = [(("udisksctl", "unmount"),
                   (0, "Unmounted /dev/sdb1.\n", "")),
                  (("udisksctl", "info"),
                   (0, "  MountPoints: \n", ""))]
        out, _ = run(routes, "udisks_unmount", "/dev/sdb1")
        self.assertIn("verified", out)
        routes[1] = (("udisksctl", "info"),
                     (0, "  MountPoints: /media/mirza/USB\n", ""))
        out, _ = run(routes, "udisks_unmount", "/dev/sdb1")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("did not stick", out)

    def test_eject_verified_gone(self):
        routes = [(("udisksctl", "power-off"), (0, "", "")),
                  (("udisksctl", "info"),
                   (1, "", "Error looking up object for device "
                           "/dev/sdb"))]
        out, fake = run(routes, "udisks_eject", "/dev/sdb")
        self.assertIn("Ejected /dev/sdb", out)
        self.assertIn("verified", out)
        self.assertEqual(fake.calls[0][0][1], "power-off")

    def test_smart_parse_kelvin_to_celsius(self):
        info = ("  SmartEnabled: true\n  SmartFailing: false\n"
                "  SmartTemperature: 313.15\n"
                "  SmartPowerOnSeconds: 360000\n"
                "  SmartNumAttributesFailing: 0\n"
                "  SmartNumBadSectors: 2\n")
        out, _ = run([(("udisksctl", "info"), (0, info, ""))],
                     "udisks_smart", "/dev/nvme0n1")
        self.assertIn("healthy", out)
        self.assertIn("40°C", out)
        self.assertIn("100 h", out)
        self.assertIn("bad sectors: 2", out)


class TestFwupd(unittest.TestCase):
    DEVICES = ("Devices:\n"
               "├─UEFI dbx:\n│   Device ID:          abc\n"
               "│   Current version:    371\n"
               "└─Samsung SSD 980:\n    Device ID:          def\n"
               "    Current version:    3B4QFXO7\n")

    def test_list_parse(self):
        out, _ = run([(("fwupdmgr", "get-devices"),
                       (0, self.DEVICES, ""))], "fwupd_list")
        self.assertIn("Firmware devices (2)", out)
        self.assertIn("UEFI dbx (371)", out)

    def test_updates_none_is_summary_not_skip(self):
        out, _ = run([(("fwupdmgr", "get-updates"),
                       (2, "No updates available\n", ""))],
                     "fwupd_updates")
        self.assertIn("no updates", out.lower())
        self.assertFalse(out.startswith("SKIP"), out)

    def test_install_all_and_device(self):
        out, fake = run([(("fwupdmgr", "update"),
                          (0, "Successfully installed firmware\n", ""))],
                        "fwupd_install")
        self.assertIn("installed", out)
        self.assertEqual(fake.calls[0][0],
                         ["fwupdmgr", "update", "-y"])
        out, fake = run([(("fwupdmgr", "update"), (0, "ok\n", ""))],
                        "fwupd_install", "a1b2c3d4e5")
        self.assertEqual(fake.calls[0][0][-1], "a1b2c3d4e5")


class TestCups(unittest.TestCase):
    def test_list_parse_default(self):
        sample = ("printer HP_LaserJet is idle.  enabled since Mon\n"
                  "printer PDF disabled since Tue - paused\n"
                  "system default destination: HP_LaserJet\n")
        out, _ = run([(("lpstat",), (0, sample, ""))], "cups_list")
        self.assertIn("Printers (2)", out)
        self.assertIn("default: HP_LaserJet", out)
        self.assertIn("PDF — disabled", out)

    def test_no_printers_summary(self):
        out, _ = run([(("lpstat",),
                       (1, "", "lpstat: No destinations added."))],
                     "cups_list")
        self.assertIn("no printers", out.lower())

    def test_jobs_parse_and_empty(self):
        sample = "HP_LaserJet-42  mirza  204800  Mon 19 Dec 2026\n"
        out, _ = run([(("lpstat", "-o"), (0, sample, ""))], "cups_jobs")
        self.assertIn("HP_LaserJet-42", out)
        self.assertIn("200 KB", out)
        out, _ = run([(("lpstat", "-o"), (0, "", ""))], "cups_jobs")
        self.assertIn("empty", out)

    def test_cancel_verified_gone_and_still_there(self):
        routes = [(("cancel",), (0, "", "")),
                  (("lpstat", "-o"), (0, "", ""))]
        out, _ = run(routes, "cups_cancel", "HP_LaserJet-42")
        self.assertIn("cancelled", out)
        routes[1] = (("lpstat", "-o"),
                     (0, "HP_LaserJet-42 mirza 1024 Mon\n", ""))
        out, _ = run(routes, "cups_cancel", "HP_LaserJet-42")
        self.assertTrue(out.startswith("ERROR"), out)

    def test_default_set_verified(self):
        routes = [(("lpadmin",), (0, "", "")),
                  (("lpstat", "-d"),
                   (0, "system default destination: PDF\n", ""))]
        out, fake = run(routes, "cups_default", "PDF")
        self.assertIn("Default printer set to PDF", out)
        self.assertEqual(fake.calls[0][0], ["lpadmin", "-d", "PDF"])


class TestColordAccountMutter(unittest.TestCase):
    def test_colord_parse(self):
        sample = ("Device ID:    xrandr-eDP-1\nModel:        eDP-1\n"
                  "Vendor:       Dell\n\n"
                  "Device ID:    cups-HP\nModel:        HP LaserJet\n")
        out, _ = run([(("colormgr",), (0, sample, ""))], "colord_list")
        self.assertIn("Color devices (2)", out)
        self.assertIn("HP LaserJet", out)

    def test_account_info_two_step(self):
        def gdbus(cmd):
            if "FindUserByName" in " ".join(cmd):
                return 0, "(objectpath " \
                          "'/org/freedesktop/Accounts/User1000',)\n", ""
            return 0, ("({'UserName': <'mirza'>, 'RealName': "
                       "<'Mirza'>, 'AccountType': <1>, 'Locked': "
                       "<false>, 'AutomaticLogin': <false>},)\n"), ""
        with mock.patch.dict(os.environ, {"USER": "mirza"}):
            out, fake = run([(("gdbus",), gdbus)], "account_info")
        self.assertIn("user: mirza", out)
        self.assertIn("administrator", out)
        self.assertIn("locked: false", out)
        self.assertEqual(len(fake.calls), 2)

    def test_mutter_display_parse(self):
        sample = ("(uint32 1, [('eDP-1', 'AUO', '0x123', 'serial', "
                  "[('1920x1080@60.001', 1920, 1080, 60.001, 1.0, "
                  "[1.0], {'is-current': <true>})], {})], [], {})")
        out, _ = run([(("gdbus",), (0, sample, ""))], "mutter_display")
        self.assertIn("eDP-1", out)
        self.assertIn("1920x1080@60Hz", out)

    def test_workspaces_eval_and_wmctrl_fallback(self):
        out, _ = run([(("gdbus",), (0, "(true, '4/2')\n", ""))],
                     "mutter_workspaces")
        self.assertIn("Workspaces: 4 (active: 2)", out)
        routes = [(("gdbus",), (0, "(false, '')\n", "")),
                  (("wmctrl",), (0, "0  - DG: 1920x1080  ws1\n"
                                 "1  * DG: 1920x1080  ws2\n", ""))]
        out, _ = run(routes, "mutter_workspaces")
        self.assertIn("Workspaces: 2 (active: 2)", out)


class TestXinput(unittest.TestCase):
    LIST = ("⎡ Virtual core pointer                     id=2  "
            "[master pointer  (3)]\n"
            "⎜   ↳ Logitech USB Mouse                   id=12 "
            "[slave  pointer  (2)]\n"
            "⎣ Virtual core keyboard                    id=3  "
            "[master keyboard (2)]\n"
            "    ↳ AT Translated Set 2 keyboard         id=14 "
            "[slave  keyboard (3)]\n")

    def test_list_parse(self):
        out, _ = run([(("xinput", "list"), (0, self.LIST, ""))],
                     "xinput_list")
        self.assertIn("Input devices (4)", out)
        self.assertIn("Logitech USB Mouse (id 12", out)

    def test_disable_enable_verified(self):
        props = {"v": "1"}
        def route(cmd):
            if cmd[1] in ("disable", "enable"):
                props["v"] = "0" if cmd[1] == "disable" else "1"
                return 0, "", ""
            return 0, f"\tDevice Enabled (140):\t{props['v']}\n", ""
        out, _ = run([(("xinput",), route)], "xinput_disable", "12")
        self.assertIn("disabled (verified)", out)
        out, _ = run([(("xinput",), route)], "xinput_enable",
                     "Logitech USB Mouse")
        self.assertIn("enabled (verified)", out)

    def test_pointer_speed_get_and_set(self):
        state = {"v": "0.000000"}
        def route(cmd):
            if cmd[1] == "set-prop":
                state["v"] = cmd[-1]
                return 0, "", ""
            return 0, ("\tlibinput Accel Speed (289):\t"
                       f"{state['v']}\n"), ""
        out, _ = run([(("xinput",), route)], "pointer_speed", "12")
        self.assertIn("Pointer speed for 12: 0", out)
        out, fake = run([(("xinput",), route)], "pointer_speed",
                        "12", "0.5")
        self.assertIn("0.5 (set, verified)", out)
        self.assertEqual(fake.calls[0][0][:2], ["xinput", "set-prop"])


class TestFprintdPackages(unittest.TestCase):
    def test_fprintd_status_enrolled_and_none(self):
        with mock.patch.dict(os.environ, {"USER": "mirza"}):
            out, _ = run([(("fprintd-list",),
                           (0, "found 1 devices\nDevice at "
                               "/net/reactivated/Fprint/Device/0\n"
                               "Using device ...\n"
                               "Fingerprints for user mirza on ...:\n"
                               " - #0: right-index-finger\n", ""))],
                         "fprintd_status")
            self.assertIn("1 enrolled", out)
            self.assertIn("right-index-finger", out)
            out, _ = run([(("fprintd-list",),
                           (1, "", "No devices available"))],
                         "fprintd_status")
            self.assertTrue(out.startswith("SKIP:"), out)

    def test_fprintd_verify_match_and_no_match(self):
        out, _ = run([(("fprintd-verify",),
                       (0, "Verify result: verify-match (done)\n", ""))],
                     "fprintd_verify")
        self.assertIn("match", out)
        self.assertNotIn("NO match", out)
        out, _ = run([(("fprintd-verify",),
                       (0, "Verify result: verify-no-match (done)\n",
                        ""))], "fprintd_verify")
        self.assertIn("NO match", out)

    def test_package_updates_and_held(self):
        sample = ("Listing... Done\n"
                  "firefox/noble-updates 140.0 amd64 "
                  "[upgradable from: 139.0]\n"
                  "htop/noble 3.3.0 amd64 [upgradable from: 3.2]\n")
        out, _ = run([(("apt", "list"), (0, sample, ""))],
                     "package_updates")
        self.assertIn("updates pending (2)", out)
        self.assertIn("firefox 140.0", out)
        out, _ = run([(("apt-mark",), (0, "linux-generic\n", ""))],
                     "package_held")
        self.assertIn("Held packages (1)", out)

    def test_package_install_remove_via_helper_only(self):
        for a, verb in (("package_install", "apt-install"),
                        ("package_remove", "apt-remove")):
            out, fake = run([(("sudo",),
                              (0, "Setting up htop ...\n", ""))],
                            a, "htop")
            self.assertIn("done: htop", out)
            # package_remove first pre-checks the exact installed name
            # (dpkg-query); the privileged call is the LAST one and
            # must be the grim-helper verb, nothing else sudo.
            sudo_calls = [c[0] for c in fake.calls
                          if c[0] and c[0][0] == "sudo"]
            self.assertEqual(sudo_calls,
                             [["sudo", "-n", "/usr/local/bin/grim-helper",
                               verb, "htop"]])

    def test_package_helper_absent_is_error_with_fix(self):
        out, _ = run([(("sudo",),
                       (1, "", "sudo: a password is required"))],
                     "package_install", "htop")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("install-helper.sh", out)


class TestModemGeoclueSystemdJournal(unittest.TestCase):
    def test_modem_parse_and_absent_skip(self):
        def mmcli(cmd):
            if cmd[1] == "-L":
                return 0, ("/org/freedesktop/ModemManager1/Modem/0 "
                           "[Qualcomm] X55\n"), ""
            return 0, ("  Status   |        state: connected\n"
                       "           | signal quality: 70% (recent)\n"
                       "  3GPP     | operator name: Jazz\n"
                       "  Hardware |        model: X55\n"), ""
        out, _ = run([(("mmcli",), mmcli)], "modem_status")
        self.assertIn("state: connected", out)
        self.assertIn("signal: 70%", out)
        out, _ = run([(("mmcli",),
                       (1, "No modems were found\n", ""))],
                     "modem_status")
        self.assertTrue(out.startswith("SKIP:"), out)

    def test_geoclue_parse(self):
        sample = ("({'InUse': <true>, 'AvailableAccuracyLevel': "
                  "<uint32 6>},)\n")
        out, _ = run([(("gdbus",), (0, sample, ""))], "geoclue_status")
        self.assertIn("in use: true", out)
        self.assertIn("street", out)

    def test_systemd_failed_and_none(self):
        sample = ("● cups.service loaded failed failed "
                  "CUPS Scheduler\n"
                  "● fwupd.service loaded failed failed "
                  "Firmware update daemon\n")
        out, _ = run([(("systemctl", "--failed"),
                       (0, sample, ""))], "systemd_failed")
        self.assertIn("Failed systemd units (2)", out)
        self.assertIn("cups.service", out)
        out, _ = run([(("systemctl", "--failed"), (0, "", ""))],
                     "systemd_failed")
        self.assertIn("no failed units", out)

    def test_systemd_timers_parse(self):
        sample = ("Mon 2026-12-21 00:00:00 PKT  1d left  Sun "
                  "2026-12-20 00:00:00 PKT  1h ago  "
                  "apt-daily.timer  apt-daily.service\n")
        out, _ = run([(("systemctl", "list-timers"),
                       (0, sample, ""))], "systemd_timers")
        self.assertIn("apt-daily.timer", out)

    def test_service_restart_verified_and_auth_error(self):
        def systemctl(cmd):
            if "is-active" in cmd:
                return 0, "active\n", ""
            return 0, "", ""
        out, fake = run([(("systemctl",), systemctl)],
                        "service_restart", "cups")
        self.assertIn("cups.service restarted (verified: active)", out)
        self.assertIn("--no-ask-password", fake.calls[0][0])
        out, _ = run([(("systemctl",),
                       (1, "", "Interactive authentication required."))],
                     "service_restart", "cups.service")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("sudo systemctl restart cups.service", out)

    def test_journal_errors_parse_and_empty(self):
        sample = ("-- Boot abc --\n"
                  "Dec 19 10:00:01 host kernel: EDAC error\n"
                  "Dec 19 10:01:02 host systemd[1]: cups failed\n")
        out, _ = run([(("journalctl",), (0, sample, ""))],
                     "journal_errors")
        self.assertIn("Journal errors", out)
        self.assertIn("EDAC", out)
        out, _ = run([(("journalctl",),
                       (0, "-- No entries --\n", ""))],
                     "journal_errors")
        self.assertIn("no error", out.lower())


class TestOutputCap(unittest.TestCase):
    def test_long_output_capped(self):
        sample = "\n".join(f"pkg{i}/noble 1.0 amd64" for i in range(200))
        out, _ = run([(("apt", "list"), (0, sample, ""))],
                     "package_updates")
        self.assertLessEqual(len(out), 1200)
        self.assertIn("more", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
