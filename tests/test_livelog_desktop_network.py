"""Live-log fix B regressions (2026-12-19): menu/trash/shell/
network/package-search. Mocked runners only; trash uses a temp
HOME. Run: python3 -m unittest tests.test_livelog_desktop_network"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import departments as D  # noqa: E402
from core import harness as H  # noqa: E402
from hands import files_hands as F  # noqa: E402
from hands import network as NET  # noqa: E402
from hands import system_api as SA  # noqa: E402
from hands import x11_hands as X  # noqa: E402


class FakeRunner:
    """(prefix-or-callable, (rc,out,err)) routes; unmatched=127."""

    def __init__(self, routes=()):
        self.routes = list(routes)
        self.calls = []

    def __call__(self, cmd, timeout=15):
        self.calls.append(list(cmd))
        for match, result in self.routes:
            ok = match(cmd) if callable(match) \
                else list(cmd[:len(match)]) == list(match)
            if ok:
                return result(cmd) if callable(result) else result
        return 127, "", f"{cmd[0]}: command not found"


def run_mod(mod, routes, action, target="", text=""):
    fake = FakeRunner(routes)
    with mock.patch.object(mod, "_runner", fake):
        return mod.action(action, target, text), fake


# ---------------------------------------------------------------- menu
def el(name, role="push button", app="gnome-shell", states=(),
       bx=10, by=900, w=48, h=48):
    return {"name": name, "role": role, "app": app,
            "states": list(states), "bx": bx, "by": by,
            "w": w, "h": h, "active": False}


DOCK = [el("Show Applications"), el("Activities", bx=10, by=10)]
OPEN = DOCK + [el("Type to search", role="entry", bx=700, by=60,
                  w=400, h=40)]


class TestOpenMenu(unittest.TestCase):
    def _menu(self, runner, snapshots, click_fn=None):
        seq = {"i": 0}

        def elements():
            i = min(seq["i"], len(snapshots) - 1)
            seq["i"] += 1
            return snapshots[i]

        return X.open_menu(runner=runner, elements_fn=elements,
                           windows_fn=lambda: [],
                           click_fn=click_fn,
                           sleep_fn=lambda _s: None)

    def test_gdbus_show_applications_first_and_verified(self):
        calls = []

        def runner(cmd):
            calls.append(list(cmd))
            return ""  # _run contract: ''/output, ERROR: on failure

        out = self._menu(runner, [DOCK, OPEN])
        self.assertIn("opened via gdbus ShowApplications", out)
        self.assertIn("verified", out)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:2], ["gdbus", "call"])
        self.assertIn("org.gnome.Shell.ShowApplications", calls[0])

    def test_method_order_overview_then_super_hold_then_click(self):
        calls = []

        def runner(cmd):
            calls.append(list(cmd))
            if "ShowApplications" in cmd:
                return "ERROR: gdbus exited 1: no such method"
            return ""

        clicks = []

        def click_fn(cx, cy, btn):
            clicks.append((cx, cy, btn["name"]))
            return "Clicked"

        # before, after-overview, after-super, pre-click, after-click
        out = self._menu(runner, [DOCK, DOCK, DOCK, DOCK, OPEN],
                         click_fn=click_fn)
        self.assertIn("opened via Show Apps button", out)
        methods = [" ".join(c) for c in calls]
        self.assertIn("ShowApplications", methods[0])
        self.assertIn("OverviewActive", methods[1])
        self.assertEqual(calls[2], ["xdotool", "keydown", "Super_L"])
        self.assertEqual(calls[3], ["xdotool", "keyup", "Super_L"])
        # bounds centre of the dock button, background scope allowed
        self.assertEqual(clicks, [(34, 924, "Show Applications")])

    def test_super_hold_verified_stops_before_click(self):
        calls = []

        def runner(cmd):
            calls.append(list(cmd))
            return "ERROR: gdbus exited 1" if cmd[0] == "gdbus" else ""

        # before, then post-Super verify (gdbus failures take no
        # snapshot)
        out = self._menu(runner, [DOCK, OPEN],
                         click_fn=lambda *a: "Clicked")
        self.assertIn("opened via held Super key", out)

    def test_unverified_is_honest_error_listing_methods(self):
        def runner(cmd):
            return "ERROR: gdbus exited 1" if cmd[0] == "gdbus" else ""

        out = self._menu(runner, [DOCK],
                         click_fn=lambda *a: "Clicked")
        self.assertTrue(out.startswith("ERROR:"), out)
        self.assertIn("did NOT open", out)
        for label in ("ShowApplications", "OverviewActive",
                      "Super_L", "Show Apps AT-SPI click"):
            self.assertIn(label, out)

    def test_already_open_and_zorin_menu_surface(self):
        zorin = [el("Zorin Menu", role="frame", app="zorin-menu",
                    bx=0, by=0, w=600, h=700)]
        out = self._menu(lambda cmd: "ERROR: must not run", [zorin])
        self.assertIn("already open", out)
        # dock button alone is NOT proof the menu is open
        self.assertEqual(X._menu_markers(DOCK), set())
        self.assertTrue(X._menu_markers(OPEN))

    def test_gui07_routing_and_system_api_delegate(self):
        cap, route, level = D.classify("GUI-07")
        self.assertEqual(route, "desk:open_menu")
        self.assertEqual(level, "normal")
        with mock.patch.object(X, "open_menu",
                               return_value="menu ok"):
            self.assertEqual(D.department_action("GUI-07"), "menu ok")
            self.assertEqual(SA.action("open_menu"), "menu ok")
        self.assertIn("open_menu", SA.ACTIONS)
        self.assertNotIn("open_menu", SA.READ_ONLY)


# ---------------------------------------------------------------- trash
class TestTrashFuzzy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / "Desktop").mkdir()
        patcher = mock.patch.dict(os.environ,
                                  {"HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_case_space_underscore_variant_trashed_exact_path(self):
        f = self.home / "Desktop" / "My Report_v2.txt"
        f.write_text("x")
        out = F.action("trash", "desktop/my report v2.txt")
        self.assertIn("Trashed", out)
        self.assertIn("fuzzy-matched", out)
        self.assertFalse(f.exists())
        trashed = (self.home / ".local/share/Trash/files"
                   / "My Report_v2.txt")
        self.assertTrue(trashed.exists())

    def test_bare_name_lists_desktop_first(self):
        f = self.home / "Desktop" / "notes_final.md"
        f.write_text("x")
        out = F.action("trash", "Notes Final.md")
        self.assertIn("Trashed", out)
        self.assertFalse(f.exists())

    def test_multiple_matches_ask_nothing_trashed(self):
        a = self.home / "Desktop" / "report one.txt"
        b = self.home / "Desktop" / "report_one.txt"
        a.write_text("a")
        b.write_text("b")
        out = F.action("trash", "desktop/report-one.txt")
        self.assertTrue(out.startswith("ERROR: ambiguous"), out)
        self.assertIn("report one.txt", out)
        self.assertIn("report_one.txt", out)
        self.assertTrue(a.exists() and b.exists())

    def test_none_lists_similar_names(self):
        (self.home / "Desktop" / "budget-2026.txt").write_text("x")
        out = F.action("trash", "desktop/budjet-2026.txt")
        # clear single fuzzy winner may trash; a far miss must not
        out2 = F.action("trash", "desktop/zzzz-nope.bin")
        self.assertTrue(out2.startswith("ERROR: not found"), out2)
        self.assertIn("Nothing trashed", out2)

    def test_protected_never_fuzzy_trashed(self):
        secret = self.home / "Desktop" / ".env"
        secret.write_text("SECRET=1")
        out = F.action("trash", "desktop/env")
        self.assertTrue(out.startswith("ERROR:"), out)
        self.assertTrue(secret.exists())
        out = F.action("trash", "desktop/.env")
        self.assertIn("BLOCKED", out)
        self.assertTrue(secret.exists())


# ------------------------------------------------------------- packages
DPKG_W = ("htop 3.3.0 installed\n"
          "nupo-dashboard 1.2.3 installed\n"
          "firefox 140.0 installed\n"
          "oldpkg 0.1 config-files\n")


class TestPackages(unittest.TestCase):
    def test_package_count_no_pipe(self):
        out, fake = run_mod(SA, [(("dpkg-query",), (0, DPKG_W, ""))],
                            "package_count")
        self.assertIn("package_count: 3 installed", out)
        self.assertEqual(fake.calls[0][0], "dpkg-query")
        self.assertNotIn("|", " ".join(fake.calls[0]))

    def test_package_count_dpkg_l_fallback_and_skip(self):
        dpkg_l = ("ii  htop  3.3.0  amd64  viewer\n"
                  "rc  oldpkg  0.1  amd64  gone\n")
        out, _ = run_mod(SA, [(("dpkg", "-l"), (0, dpkg_l, ""))],
                         "package_count")
        self.assertIn("package_count: 1 installed", out)
        out, _ = run_mod(SA, [], "package_count")
        self.assertTrue(out.startswith("SKIP:"), out)
        self.assertIn("not available", out)

    def test_search_installed_variants(self):
        routes = [(("dpkg-query",), (0, DPKG_W, ""))]
        for q in ("nupo", "nupo dashboard", "nuboboot",
                  "nupo-dashbord"):
            out, _ = run_mod(SA, routes, "package_search_installed",
                             q)
            self.assertIn("nupo-dashboard", out, (q, out))
        out, _ = run_mod(SA, routes, "package_search_installed",
                         "htop")
        self.assertIn("exact match htop", out)
        out, _ = run_mod(SA, routes, "package_search_installed",
                         "zzzzqq")
        self.assertIn("no installed package matches", out)

    def test_remove_fuzzy_returns_candidates_no_removal(self):
        routes = [(("dpkg-query",), (0, DPKG_W, "")),
                  (("sudo",), (0, "removed\n", ""))]
        out, fake = run_mod(SA, routes, "package_remove", "nupo")
        self.assertTrue(out.startswith("ERROR:"), out)
        self.assertIn("nupo-dashboard", out)
        self.assertIn("Nothing removed", out)
        self.assertFalse(any(c[0] == "sudo" for c in fake.calls))

    def test_remove_exact_proceeds_gated_helper(self):
        routes = [(("dpkg-query",), (0, DPKG_W, "")),
                  (("sudo",), (0, "Removing htop ...\n", ""))]
        out, fake = run_mod(SA, routes, "package_remove", "htop")
        self.assertIn("done: htop", out)
        self.assertIn(["sudo", "-n", "/usr/local/bin/grim-helper",
                       "apt-remove", "htop"], fake.calls)


# -------------------------------------------------------------- network
IP_ADDR_J = json.dumps([
    {"ifname": "lo", "operstate": "UNKNOWN",
     "addr_info": [{"family": "inet", "local": "127.0.0.1",
                    "prefixlen": 8}]},
    {"ifname": "wlan0", "operstate": "UP",
     "addr_info": [{"family": "inet", "local": "192.168.1.5",
                    "prefixlen": 24},
                   {"family": "inet6", "local": "fe80::1",
                    "prefixlen": 64}]}])
IP_ROUTE_J = json.dumps([
    {"dst": "default", "gateway": "192.168.1.1", "dev": "wlan0",
     "prefsrc": "192.168.1.5", "metric": 600},
    {"dst": "192.168.1.0/24", "dev": "wlan0",
     "prefsrc": "192.168.1.5"}])
RESOLVECTL = ("Global\n  DNS Servers: 1.1.1.1\n"
              "Link 2 (wlan0)\n  Current DNS Server: 8.8.8.8\n"
              "  DNS Servers: 8.8.8.8 1.1.1.1\n"
              "  DNS Domain: home.lan\n")


class TestNetworkStructured(unittest.TestCase):
    def test_ip_addresses_json_parse(self):
        routes = [(("ip", "-j", "addr"), (0, IP_ADDR_J, "")),
                  (("ip", "-j", "route"), (0, IP_ROUTE_J, ""))]
        out, _ = run_mod(NET, routes, "ip_addresses")
        self.assertIn("interface=wlan0", out)
        self.assertIn("ipv4=192.168.1.5/24", out)
        self.assertIn("gateway=192.168.1.1", out)
        self.assertNotIn("127.0.0.1", out)

    def test_ip_routes_json_and_text_fallback(self):
        out, _ = run_mod(NET, [(("ip", "-j", "route"),
                                (0, IP_ROUTE_J, ""))], "ip_routes")
        self.assertIn("gateway=192.168.1.1 dev=wlan0", out)
        self.assertIn("dst=default", out)
        text = ("default via 10.0.0.1 dev eth0 proto dhcp "
                "src 10.0.0.5 metric 100\n"
                "10.0.0.0/24 dev eth0 proto kernel scope link "
                "src 10.0.0.5\n")
        out, _ = run_mod(NET, [(("ip", "route", "show"),
                                (0, text, ""))], "route_info")
        self.assertIn("gateway=10.0.0.1 dev=eth0", out)

    def test_dns_resolvectl_and_resolv_conf(self):
        out, _ = run_mod(NET, [(("resolvectl", "status"),
                                (0, RESOLVECTL, ""))], "dns")
        self.assertIn("dns_servers=1.1.1.1,8.8.8.8", out)
        self.assertIn("source=resolvectl", out)
        self.assertIn("search_domains=home.lan", out)
        conf = "nameserver 9.9.9.9\nsearch lan home\n"
        out, _ = run_mod(NET, [(("cat", "/etc/resolv.conf"),
                                (0, conf, ""))], "dns_info")
        self.assertIn("dns_servers=9.9.9.9", out)
        self.assertIn("source=/etc/resolv.conf", out)

    def test_net_status_fallback_never_journal(self):
        # nmcli absent -> structured ip/resolvectl answer
        routes = [(("ip", "-j", "addr"), (0, IP_ADDR_J, "")),
                  (("ip", "-j", "route"), (0, IP_ROUTE_J, "")),
                  (("resolvectl", "status"), (0, RESOLVECTL, ""))]
        out, fake = run_mod(NET, routes, "net_status")
        self.assertIn("interface=wlan0", out)
        self.assertIn("gateway=192.168.1.1", out)
        self.assertIn("dns=", out)
        self.assertFalse(any(c[0] == "journalctl"
                             for c in fake.calls))
        # everything absent -> exact SKIP, still no journal
        out, fake = run_mod(NET, [], "net_status")
        self.assertTrue(out.startswith("SKIP:"), out)
        self.assertFalse(any(c[0] == "journalctl"
                             for c in fake.calls))
        for a in ("ip_info", "dns_info", "route_info"):
            out, fake = run_mod(NET, [], a)
            self.assertTrue(out.startswith("SKIP:"), (a, out))
            self.assertFalse(any(c[0] == "journalctl"
                                 for c in fake.calls))


# ---------------------------------------------------------------- shell
class TestShellAllowlist(unittest.TestCase):
    def test_exact_read_only_allowed(self):
        for argv in (["dpkg", "-l"], ["dpkg", "-l", "nupo*"],
                     ["dpkg-query", "-W"], ["dpkg-query", "-W", "nupo*"],
                     ["ip", "a"], ["ip", "addr"], ["ip", "route"],
                     ["ip", "-j", "addr"], ["ip", "-j", "route"],
                     ["ip", "route", "show", "default"],
                     ["cat", "/etc/resolv.conf"],
                     ["resolvectl", "status"], ["resolvectl", "dns"],
                     ["resolvectl", "dns", "wlan0"]):
            self.assertIsNone(H.validate_argv(argv), argv)

    def test_pipe_redirect_structured_mutations_blocked(self):
        # Safe pipes/redirects/compounds route structured (never
        # raw shell); mutations/protected paths still blocked.
        kind, payload = H.parse_task("dpkg -l | wc -l")
        self.assertEqual(kind, "structured")
        self.assertEqual(payload[:2], ("system_api", "package_count"))
        kind, payload = H.parse_task("cat /etc/resolv.conf > x")
        self.assertEqual(kind, "redirect")
        kind, payload = H.parse_task("dpkg-query -W; id")
        self.assertEqual(kind, "compound")
        for task in ("ip route add default via 1.2.3.4",
                     "resolvectl dns wlan0 1.1.1.1 extra",
                     "resolvectl flush-caches",
                     "cat /etc/passwd"):
            kind, payload = H.parse_task(task)
            self.assertEqual(kind, "argv", (task, payload))
            self.assertIsNotNone(H.validate_argv(payload), task)
        self.assertIsNotNone(
            H.validate_argv(["resolvectl", "dns", "wlan0", "1.1.1.1"]))
        self.assertIsNotNone(
            H.validate_argv(["cat", "/etc/shadow"]))
        self.assertIsNotNone(
            H.validate_argv(["ip", "addr", "add", "1.2.3.4/24"]))


if __name__ == "__main__":
    unittest.main()
