"""os_core + network hands tests: mocked _runner only, nothing real
touched. Run: python3 -m unittest tests.test_dept_os_network
or python3 tests/test_dept_os_network.py"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hands import network as NET  # noqa: E402
from hands import os_core as OS  # noqa: E402


class FakeRunner:
    """Routes: list of (prefix_tuple_or_callable, (rc,out,err) or
    callable(cmd)->tuple). Unmatched = absent tool (127)."""
    def __init__(self, routes=()):
        self.routes = list(routes)
        self.calls = []

    def __call__(self, cmd, timeout):
        assert isinstance(cmd, list) and all(
            isinstance(c, str) for c in cmd), f"argv only: {cmd!r}"
        self.calls.append((list(cmd), timeout))
        for match, result in self.routes:
            ok = match(cmd) if callable(match) \
                else list(cmd[:len(match)]) == list(match)
            if ok:
                return result(cmd) if callable(result) else result
        return 127, "", f"{cmd[0]}: command not found"


def run(mod, routes, action, target="", text=""):
    fake = FakeRunner(routes)
    with mock.patch.object(mod, "_runner", fake):
        out = mod.action(action, target, text)
    return out, fake


class TestClassification(unittest.TestCase):
    def test_os_actions(self):
        self.assertEqual(len(OS.ACTIONS), 29)
        self.assertEqual(len(set(OS.ACTIONS)), 29)
        self.assertEqual(OS.CONFIRM_ACTIONS, frozenset({
            "service_stop", "process_kill", "set_timezone",
            "set_hostname"}))
        self.assertFalse(OS.READ_ONLY & OS.CONFIRM_ACTIONS)
        for a in ("os_info", "grub_info", "kernel_param_read",
                  "uefi_info", "health_status"):
            self.assertIn(a, OS.READ_ONLY)
        for a in ("service_start", "service_enable",
                  "service_disable"):
            self.assertNotIn(a, OS.READ_ONLY)
            self.assertFalse(OS.needs_confirm(a))
        self.assertTrue(OS.needs_confirm(" PROCESS_KILL "))
        self.assertFalse(OS.needs_confirm("nope"))

    def test_net_actions(self):
        self.assertEqual(len(NET.ACTIONS), 30)
        self.assertEqual(len(set(NET.ACTIONS)), 30)
        self.assertEqual(NET.CONFIRM_ACTIONS, frozenset({
            "dns_set", "firewall_allow", "firewall_deny", "vpn_up",
            "proxy_set"}))
        self.assertFalse(NET.READ_ONLY & NET.CONFIRM_ACTIONS)
        for a in ("wifi_scan", "ping", "firewall_status",
                  "hotspot_status", "ports_list"):
            self.assertIn(a, NET.READ_ONLY)
        for a in ("wifi_connect", "wifi_disconnect", "vpn_down"):
            self.assertNotIn(a, NET.READ_ONLY)
            self.assertFalse(NET.needs_confirm(a))
        self.assertTrue(NET.needs_confirm(" VPN_UP "))

    def test_every_action_classified(self):
        for mod in (OS, NET):
            for a in mod.ACTIONS:
                self.assertTrue(
                    a in mod.READ_ONLY or a in mod.CONFIRM_ACTIONS
                    or a in ("service_start", "service_enable",
                             "service_disable", "wifi_connect",
                             "wifi_disconnect", "vpn_down"), a)

    def test_unknown_action(self):
        for mod in (OS, NET):
            out, fake = run(mod, [], "rm_rf_everything")
            self.assertTrue(out.startswith("ERROR: unknown"), out)
            self.assertEqual(fake.calls, [])


class TestOsRouting(unittest.TestCase):
    def test_os_info_and_kernel(self):
        routes = [
            (("cat", "/etc/os-release"), (0,
             'PRETTY_NAME="Zorin OS 18.2"\nVERSION_ID="18"\n'
             'ID_LIKE="ubuntu debian"\n', "")),
            (("uname", "-m"), (0, "x86_64\n", "")),
            (("uname", "-s"), (0, "Linux 7.0.0-44-generic #1 x86_64 GNU/Linux\n", "")),
        ]
        out, _ = run(OS, routes, "os_info")
        self.assertIn("Zorin OS 18.2", out)
        self.assertIn("x86_64", out)
        out, _ = run(OS, routes, "kernel_info")
        self.assertIn("7.0.0-44-generic", out)

    def test_service_status_and_change_verify(self):
        show = (0, "Id=ssh.service\nDescription=OpenSSH server\n"
                   "LoadState=loaded\nActiveState=active\n"
                   "SubState=running\nUnitFileState=enabled\n"
                   "MainPID=1234\n", "")
        out, _ = run(OS, [(("systemctl", "show"), show)],
                     "service_status", "ssh")
        self.assertIn("active/running", out)
        self.assertIn("pid 1234", out)
        routes = [(("systemctl", "--no-ask-password", "start"),
                   (0, "", "")),
                  (("systemctl", "is-active"), (0, "active\n", ""))]
        out, fake = run(OS, routes, "service_start", "ssh")
        self.assertIn("verified: active", out)
        self.assertEqual(fake.calls[0][0][-1], "ssh.service")
        routes = [(("systemctl", "--no-ask-password", "stop"),
                   (0, "", "")),
                  (("systemctl", "is-active"), (0, "active\n", ""))]
        out, _ = run(OS, routes, "service_stop", "ssh")
        self.assertTrue(out.startswith("ERROR:"), out)
        self.assertIn("did not stick", out)

    def test_service_not_found_and_auth(self):
        out, _ = run(OS, [(("systemctl", "show"),
                           (0, "LoadState=not-found\n", ""))],
                     "service_status", "nosuch")
        self.assertIn("not found", out)
        routes = [(("systemctl", "--no-ask-password"),
                   (1, "", "Interactive authentication required."))]
        out, _ = run(OS, routes, "service_enable", "ssh")
        self.assertIn("sudo systemctl enable ssh.service", out)
        self.assertIn("no password", out)

    def test_process_list_info_resources(self):
        ps = (0, "  PID USER %CPU %MEM COMMAND\n"
                 "  100 mirza 55.0 4.0 firefox\n"
                 "  200 root 1.0 0.5 systemd\n", "")
        out, _ = run(OS, [(("ps", "-eo"), ps)], "process_list")
        self.assertIn("firefox", out)
        out, _ = run(OS, [(("ps", "-eo"), ps)], "process_list", "fire")
        self.assertNotIn("systemd", out)
        row = (0, " 100 1 mirza 5.0 4.0 01:02:03 Sl firefox\n", "")
        out, _ = run(OS, [(("ps", "-p"), row)], "process_info", "100")
        self.assertIn("pid 100 firefox", out)
        routes = [(("free",), (0, "Mem: 16Gi 8Gi 2Gi 0 1Gi 7Gi\n"
                                  "Swap: 2Gi 0B 2Gi\n", "")),
                  (("df",), (0, "Filesystem Size Used Avail Use% Mounted\n"
                                "/dev/sda 256G 100G 150G 40% /\n", "")),
                  (("cat", "/proc/loadavg"), (0, "1.0 0.5 0.2 1/100 9\n", ""))]
        out, _ = run(OS, routes, "resource_status")
        self.assertIn("RAM total 16Gi", out)
        self.assertIn("load avg 1.0/0.5/0.2", out)

    def test_grub_and_kernel_param_readonly(self):
        grub = (0, 'GRUB_DEFAULT=0\nGRUB_TIMEOUT=5\n'
                   'GRUB_CMDLINE_LINUX_DEFAULT="quiet splash"\n', "")
        out, fake = run(OS, [(("cat", "/etc/default/grub"), grub)],
                        "grub_info")
        self.assertIn("read-only", out)
        self.assertIn("quiet splash", out)
        self.assertEqual(len(fake.calls), 1)  # cat only, never a write
        out, _ = run(OS, [(("sysctl", "-n"), (0, "60\n", ""))],
                     "kernel_param_read", "vm.swappiness")
        self.assertIn("vm.swappiness = 60", out)

    def test_timezone_set_verify_and_reject_unknown(self):
        routes = [(("timedatectl", "list-timezones"),
                   (0, "Asia/Karachi\nUTC\nEurope/London\n", "")),
                  (("timedatectl", "--no-ask-password"),
                   (0, "", "")),
                  (("timedatectl", "show"), (0, "Asia/Karachi\n", ""))]
        out, _ = run(OS, routes, "set_timezone", "Asia/Karachi")
        self.assertIn("verified", out)
        out, fake = run(OS, routes, "set_timezone", "Asia/Nowhere")
        self.assertIn("not a known zone", out)
        self.assertFalse(any("set-timezone" in c[0]
                             for c in fake.calls))

    def test_set_hostname_helper_absent_exact_error(self):
        out, _ = run(OS, [], "set_hostname", "grim-box")
        self.assertTrue(out.startswith(
            "ERROR: set_hostname not available: grim-helper"), out)
        self.assertIn("NOT changed", out)
        self.assertIn("sudo hostnamectl set-hostname grim-box", out)
        routes = [(("sudo", "-n"), (0, "ok\n", "")),
                  (("hostname",), (0, "grim-box\n", ""))]
        out, fake = run(OS, routes, "set_hostname", "grim-box")
        self.assertIn("verified", out)
        self.assertEqual(fake.calls[0][0],
                         ["sudo", "-n", OS.HELPER_PATH,
                          "set-hostname", "grim-box"])

    def test_env_info_never_leaks_secrets(self):
        with mock.patch.dict(os.environ,
                             {"USER": "mirza", "LANG": "en_US.UTF-8",
                              "GEMINI_API_KEY": "supersecret123",
                              "MY_PASSWORD": "hunter2"}):
            out, fake = run(OS, [], "env_info")
        self.assertIn("USER=mirza", out)
        self.assertNotIn("supersecret123", out)
        self.assertNotIn("hunter2", out)
        self.assertEqual(fake.calls, [])

    def test_health_power_locale_sessions_logs(self):
        routes = [(("systemctl", "is-system-running"),
                   (0, "running\n", "")),
                  (("systemctl", "--failed"), (0, "", ""))]
        out, _ = run(OS, routes, "health_status")
        self.assertIn("no failed units", out)
        routes = [(("upower",), (0, "  state: discharging\n"
                                    "  percentage: 73%\n"
                                    "  on-battery: yes\n", "")),
                  (("powerprofilesctl",), (0, "balanced\n", ""))]
        out, _ = run(OS, routes, "power_status")
        self.assertIn("73%", out)
        self.assertIn("balanced", out)
        routes = [(("journalctl",), (0, "Jan 1 host app: boom\n", ""))]
        out, fake = run(OS, routes, "log_tail", "ssh", "5")
        self.assertIn("boom", out)
        self.assertIn("ssh.service", fake.calls[0][0])


class TestKillGuards(unittest.TestCase):
    ROW = staticmethod(lambda pid, comm, user="mirza":
                       (0, f" {pid} 1 {user} 1.0 1.0 00:10 Sl {comm}\n", ""))

    def test_refuse_pid1_and_self(self):
        for pid in ("0", "1", str(os.getpid()), str(os.getppid())):
            routes = [(("ps", "-p"), self.ROW(pid, "python3"))]
            out, fake = run(OS, routes, "process_kill", pid)
            self.assertTrue(out.startswith("ERROR: refusing"), out)
            self.assertFalse(any(c[0][0] == "kill" for c in fake.calls))

    def test_refuse_grim_by_cmdline(self):
        routes = [(lambda c: c[:2] == ["ps", "-p"] and "args=" in c,
                   (0, "python3 /home/mirza/grim/agent.py\n", "")),
                  (("ps", "-p"), self.ROW(4242, "python3"))]
        out, fake = run(OS, routes, "process_kill", "4242")
        self.assertIn("Grim itself", out)
        self.assertFalse(any(c[0][0] == "kill" for c in fake.calls))

    def test_kill_success_verified_and_still_running(self):
        state = {"alive": True}
        def ps(cmd):
            if "args=" in cmd:
                return 0, "firefox\n", ""
            return self.ROW(555, "firefox") if state["alive"] \
                else (1, "", "")
        def kill(cmd):
            state["alive"] = False
            return 0, "", ""
        out, _ = run(OS, [(("ps", "-p"), ps), (("kill",), kill)],
                     "process_kill", "555")
        self.assertIn("verified: process gone", out)
        out, _ = run(OS, [(("ps", "-p"), ps),
                          (("kill",), (0, "", ""))],
                     "process_kill", "555")
        # ps still reports alive (state flipped only in first run's
        # closure is False now, so force a fresh always-alive fake)
        state["alive"] = True
        out, _ = run(OS, [(("ps", "-p"), ps),
                          (("kill",), (0, "", ""))],
                     "process_kill", "555")
        self.assertIn("still running", out)
        self.assertNotIn("verified", out)

    def test_kill_by_name_multiple_refused(self):
        routes = [(("pgrep", "-x"), (0, "111\n222\n", ""))]
        out, fake = run(OS, routes, "process_kill", "firefox")
        self.assertIn("kill by exact pid", out)
        self.assertFalse(any(c[0][0] == "kill" for c in fake.calls))

    def test_kill_bad_signal_and_permission(self):
        out, fake = run(OS, [], "process_kill", "555", "STOP;rm")
        self.assertIn("invalid signal", out)
        self.assertEqual(fake.calls, [])
        routes = [(lambda c: "args=" in c, (0, "sshd\n", "")),
                  (("ps", "-p"), self.ROW(999, "sshd", "root")),
                  (("kill",), (1, "", "kill: (999) - Operation not permitted"))]
        out, _ = run(OS, routes, "process_kill", "999")
        self.assertIn("sudo kill -TERM 999", out)


class TestAbsentAndInjection(unittest.TestCase):
    def test_absent_readonly_skip_mutating_error(self):
        for a in ("os_info", "kernel_modules", "systemd_units",
                  "process_list", "cron_list", "uefi_info",
                  "grub_info", "timers_list", "session_list"):
            out, _ = run(OS, [], a)
            self.assertTrue(out.startswith("SKIP:"), (a, out))
        for a, t in (("service_start", "ssh"),
                     ("service_stop", "ssh"),
                     ("process_kill", "555"),
                     ("set_timezone", "Asia/Karachi")):
            # set_timezone: zone list absent -> still tries, fails
            out, _ = run(OS, [], a, t)
            self.assertTrue(out.startswith("ERROR:"), (a, out))
            self.assertNotIn("verified", out)
        for a in ("net_status", "wifi_scan", "wifi_list", "ip_info",
                  "route_info", "interfaces", "ports_list",
                  "mac_info", "bandwidth_info", "vpn_list"):
            out, _ = run(NET, [], a)
            self.assertTrue(out.startswith("SKIP:"), (a, out))
        for a, t, x in (("wifi_connect", "HomeNet", "pw123456"),
                        ("vpn_up", "Office VPN", ""),
                        ("proxy_set", "none", ""),
                        ("firewall_allow", "22/tcp", "")):
            out, _ = run(NET, [], a, t, x)
            self.assertTrue(out.startswith("ERROR:"), (a, out))

    def test_injection_rejected_nothing_run(self):
        cases = [
            (OS, "service_status", "ssh; rm -rf /", ""),
            (OS, "service_start", "$(reboot)", ""),
            (OS, "kernel_param_read", "vm.swappiness;id", ""),
            (OS, "kernel_param_read", "../../etc/passwd", ""),
            (OS, "kernel_modules", "snd;id", ""),
            (OS, "set_hostname", "box; reboot", ""),
            (OS, "set_hostname", "-evil", ""),
            (OS, "set_timezone", "Asia/Karachi;id", ""),
            (OS, "log_tail", "ssh && id", ""),
            (OS, "process_info", "1;id", ""),
            (NET, "ping", "example.com;id", ""),
            (NET, "ping", "-c", ""),
            (NET, "ping", "999.1.1.1", ""),
            (NET, "traceroute", "$(id).com", ""),
            (NET, "dns_lookup", "a b.com", ""),
            (NET, "wifi_connect", "Net;rm -rf", "pw123456"),
            (NET, "wifi_connect", "-evil-ssid", "pw123456"),
            (NET, "vpn_up", "VPN;id", ""),
            (NET, "firewall_allow", "22;id", ""),
            (NET, "firewall_allow", "99999", ""),
            (NET, "firewall_deny", "80/tcp", "not-an-ip"),
            (NET, "dns_set", "wlan0;id", "1.1.1.1"),
            (NET, "dns_set", "wlan0", "1.1.1.1;id"),
            (NET, "proxy_set", "host:notaport", ""),
            (NET, "mac_info", "wlan0;id", ""),
            (NET, "ports_list", "sctp;id", ""),
        ]
        for mod, a, t, x in cases:
            out, fake = run(mod, [], a, t, x)
            self.assertTrue(out.startswith("ERROR: invalid"),
                            (a, t, out))
            self.assertEqual(fake.calls, [], (a, t, fake.calls))

    def test_output_capped_1200(self):
        big = "\n".join(f"  {i} mirza 1.0 1.0 proc{i}"
                        for i in range(500))
        out, _ = run(OS, [(("ps", "-eo"),
                           (0, "PID USER %CPU %MEM COMMAND\n" + big, ""))],
                     "process_list")
        self.assertLessEqual(len(out), 1200)
        big_route = "\n".join(f"10.0.{i}.0/24 dev eth0 proto static "
                              + "x" * 100 for i in range(100))
        out, _ = run(NET, [(("ip", "route"), (0, big_route, ""))],
                     "route_info")
        self.assertLessEqual(len(out), 1200)


class TestNetworkRouting(unittest.TestCase):
    def test_wifi_scan_dedupe_and_saved(self):
        scan = (0, "HomeNet:80:WPA2\nHomeNet:40:WPA2\n"
                   "Cafe\\:5G:60:WPA3\n:99:WPA2\nOpenNet:30:\n", "")
        out, _ = run(NET, [(("nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY"),
                            scan)], "wifi_scan")
        self.assertIn("HomeNet — signal 80%", out)
        self.assertIn("Cafe:5G", out)
        self.assertEqual(out.count("HomeNet"), 1)
        saved = (0, "HomeNet:802-11-wireless\nWired:802-3-ethernet\n", "")
        out, _ = run(NET, [(("nmcli", "-t", "-f", "NAME,TYPE"),
                            saved)], "wifi_list")
        self.assertIn("HomeNet", out)
        self.assertNotIn("Wired", out)

    def test_wifi_connect_password_never_echoed(self):
        secret = "Tr0ub4dor&3-secret"
        routes = [(("nmcli", "--wait"),
                   (1, "", f"Error: secrets required, password "
                           f"{secret} rejected")),
                  (("nmcli", "-t"), (0, "", ""))]
        out, fake = run(NET, routes, "wifi_connect", "HomeNet", secret)
        self.assertNotIn(secret, out)
        self.assertIn("password not echoed", out)
        # password rides only in the nmcli argv, nowhere in output
        self.assertIn(secret, fake.calls[0][0])
        # success path also scrubbed even if nmcli echoes it
        routes = [(("nmcli", "--wait"),
                   (0, f"connected using {secret}\n", "")),
                  (("nmcli", "-t", "-f", "NAME,TYPE,DEVICE"),
                   (0, "HomeNet:802-11-wireless:wlan0\n", ""))]
        out, _ = run(NET, routes, "wifi_connect", "HomeNet", secret)
        self.assertNotIn(secret, out)
        self.assertIn("verified: active", out)
        # control-char password rejected, not echoed
        out, fake = run(NET, [], "wifi_connect", "HomeNet",
                        "bad\npassword")
        self.assertIn("never echoed", out)
        self.assertNotIn("bad", out)
        self.assertEqual(fake.calls, [])

    def test_wifi_connect_saved_profile_and_missing(self):
        routes = [(("nmcli", "--wait"), (0, "", "")),
                  (("nmcli", "-t", "-f", "NAME,TYPE,DEVICE"),
                   (0, "HomeNet:802-11-wireless:wlan0\n", ""))]
        out, fake = run(NET, routes, "wifi_connect", "HomeNet")
        self.assertIn("verified", out)
        self.assertEqual(fake.calls[0][0],
                         ["nmcli", "--wait", "45", "connection", "up",
                          "id", "HomeNet"])
        routes = [(("nmcli", "--wait"),
                   (1, "", "Error: unknown connection 'Nope'"))]
        out, _ = run(NET, routes, "wifi_connect", "Nope")
        self.assertIn("no saved Wi-Fi profile", out)

    def test_dns_info_set_verify(self):
        routes = [(("resolvectl", "status"),
                   (0, "Link 2 (wlan0)\n  Current DNS Server: 1.1.1.1\n"
                       "  DNS Servers: 1.1.1.1 8.8.8.8\n", ""))]
        out, _ = run(NET, routes, "dns_info")
        self.assertIn("1.1.1.1, 8.8.8.8", out)
        routes = [(lambda c: c[:2] == ["resolvectl", "dns"]
                   and len(c) > 3, (0, "", "")),
                  (("resolvectl", "dns"),
                   (0, "Link 2 (wlan0): 9.9.9.9 1.1.1.1\n", ""))]
        out, _ = run(NET, routes, "dns_set", "wlan0", "9.9.9.9,1.1.1.1")
        self.assertIn("verified", out)
        routes = [(("resolvectl", "dns"),
                   (1, "", "Failed: Access denied"))]
        out, _ = run(NET, routes, "dns_set", "wlan0", "9.9.9.9")
        self.assertIn("sudo resolvectl dns wlan0 9.9.9.9", out)

    def test_firewall_helper_paths(self):
        routes = [(("ufw", "status"),
                   (0, "Status: active\n22/tcp ALLOW Anywhere\n", ""))]
        out, _ = run(NET, routes, "firewall_status")
        self.assertIn("Status: active", out)
        # helper absent -> exact honest ERROR, rule not applied
        out, _ = run(NET, [], "firewall_allow", "8080/tcp")
        self.assertIn("Rule NOT applied", out)
        self.assertIn("sudo ufw allow 8080/tcp", out)
        # helper success + status verify
        routes = [(("sudo", "-n"), (0, "Rule added\n", "")),
                  (("ufw", "status"),
                   (0, "Status: active\n8080/tcp ALLOW Anywhere\n", ""))]
        out, fake = run(NET, routes, "firewall_allow", "8080/tcp",
                        "192.168.1.0/24")
        self.assertIn("verified in ufw status", out)
        self.assertEqual(fake.calls[0][0],
                         ["sudo", "-n", NET.HELPER_PATH, "ufw-allow",
                          "8080/tcp", "from", "192.168.1.0/24"])
        # status needs root, helper missing -> honest ERROR
        routes = [(("ufw", "status"),
                   (1, "", "ERROR: You need to be root to run this script"))]
        out, _ = run(NET, routes, "firewall_status")
        self.assertIn("sudo ufw status", out)

    def test_vpn_proxy_ping_lookup_ports(self):
        saved = (0, "Office VPN:vpn\nHomeNet:802-11-wireless\n", "")
        active = (0, "Office VPN:vpn:tun0\n", "")
        routes = [(("nmcli", "--wait"), (0, "", "")),
                  (("nmcli", "-t", "-f", "NAME,TYPE,DEVICE"), active)]
        out, _ = run(NET, routes, "vpn_up", "Office VPN")
        self.assertIn("verified", out)
        routes = [(("nmcli", "-t", "-f", "NAME,TYPE"), saved),
                  (("nmcli", "-t", "-f", "NAME,TYPE,DEVICE"), active)]
        out, _ = run(NET, routes, "vpn_list")
        self.assertIn("Office VPN (vpn) — ACTIVE", out)

        store = {"mode": "none", "host": "", "port": "0"}
        def gset(cmd):
            store[cmd[3]] = cmd[4]
            return 0, "", ""
        def gget(cmd):
            v = store[cmd[3]]
            return 0, (f"'{v}'\n" if cmd[3] != "port" else f"{v}\n"), ""
        routes = [(("gsettings", "set"), gset),
                  (("gsettings", "get"), gget)]
        out, _ = run(NET, routes, "proxy_set", "proxy.local:3128")
        self.assertIn("verified", out)
        out, _ = run(NET, routes, "proxy_set", "none")
        self.assertIn("mode set to none", out)

        ping = (0, "3 packets transmitted, 3 received, 0% packet loss\n"
                   "rtt min/avg/max/mdev = 1.0/2.5/4.0/0.5 ms\n", "")
        out, _ = run(NET, [(("ping",), ping)], "ping", "example.com")
        self.assertIn("avg 2.5 ms", out)
        out, _ = run(NET, [(("dig",), (0, "93.184.216.34\n", ""))],
                     "dns_lookup", "example.com")
        self.assertIn("93.184.216.34", out)
        ss = (0, 'Netid State Recv-Q Send-Q Local Address:Port '
                 'Peer Address:Port Process\n'
                 'tcp LISTEN 0 4096 0.0.0.0:22 0.0.0.0:* '
                 'users:(("sshd",pid=999,fd=3))\n', "")
        out, _ = run(NET, [(("ss",), ss)], "ports_list", "tcp")
        self.assertIn("0.0.0.0:22 (sshd pid 999)", out)

    def test_ip_mac_bandwidth_hotspot_ssh(self):
        routes = [(("ip", "-brief", "address"),
                   (0, "lo UNKNOWN 127.0.0.1/8\n"
                       "wlan0 UP 192.168.1.5/24\n", ""))]
        out, _ = run(NET, routes, "ip_info")
        self.assertIn("192.168.1.5/24", out)
        self.assertNotIn("127.0.0.1", out)
        link = (0, "2: wlan0: <BROADCAST,MULTICAST,UP> mtu 1500\n"
                   "    link/ether aa:bb:cc:dd:ee:ff brd ff:ff:ff:ff:ff:ff\n", "")
        out, _ = run(NET, [(("ip", "link"), link)], "mac_info")
        self.assertIn("aa:bb:cc:dd:ee:ff", out)
        stats = (0, "2: wlan0: <UP> mtu 1500\n"
                    "    RX: bytes packets errors dropped\n"
                    "    104857600 100 0 0\n"
                    "    TX: bytes packets errors dropped\n"
                    "    1048576 10 0 0\n", "")
        out, _ = run(NET, [(("ip", "-s"), stats)], "bandwidth_info")
        self.assertIn("down 100.0 MB", out)
        self.assertIn("up 1.0 MB", out)
        out, _ = run(NET, [(("iw", "dev"),
                            (0, "phy#0\n\tInterface wlan0\n\t\ttype AP\n", ""))],
                     "hotspot_status")
        self.assertIn("ACTIVE", out)
        routes = [(("systemctl", "is-active", "ssh"),
                   (0, "active\n", "")),
                  (("systemctl", "is-active", "sshd"),
                   (3, "inactive\n", "")),
                  (("ss",), (0, "tcp LISTEN 0 4096 0.0.0.0:22 "
                                "0.0.0.0:*\n", ""))]
        out, _ = run(NET, routes, "ssh_status")
        self.assertIn("running", out)
        self.assertIn("port 22 listening", out)

    def test_net_status_ethernet_disconnect(self):
        routes = [(("nmcli", "-t", "-f", "STATE,CONNECTIVITY"),
                   (0, "connected:full\n", "")),
                  (("nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION"),
                   (0, "wlan0:wifi:connected:HomeNet\n"
                       "eth0:ethernet:unavailable:--\n", ""))]
        out, _ = run(NET, routes, "net_status")
        self.assertIn("connectivity: full", out)
        self.assertIn("wlan0 (wifi) connected to HomeNet", out)
        out, _ = run(NET, routes, "ethernet_status")
        self.assertIn("eth0 — unavailable", out)
        seq = {"n": 0}
        def devices(cmd):
            seq["n"] += 1
            state = "connected" if seq["n"] == 1 else "disconnected"
            return 0, f"wlan0:wifi:{state}:HomeNet\n", ""
        routes = [(("nmcli", "-t"), devices),
                  (("nmcli", "device", "disconnect"), (0, "", ""))]
        out, _ = run(NET, routes, "wifi_disconnect")
        self.assertIn("verified: disconnected", out)


if __name__ == "__main__":
    unittest.main()
