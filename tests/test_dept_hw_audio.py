"""hardware + audio_bt tests: mocked _runner/_reader/_listdir only,
no real hardware, audio server or Bluetooth touched.
Run: python3 -m unittest tests.test_dept_hw_audio (from project root)
or python3 tests/test_dept_hw_audio.py"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hands import audio_bt as AB  # noqa: E402
from hands import hardware as HW  # noqa: E402

MAC = "AA:BB:CC:DD:EE:FF"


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

    def cmds(self):
        return [c for c, _t in self.calls]


def run_hw(routes, action, target="", text="", files=None, dirs=None):
    fake = FakeRunner(routes)
    files, dirs = files or {}, dirs or {}
    with mock.patch.object(HW, "_runner", fake), \
            mock.patch.object(HW, "_reader",
                              lambda p: files.get(p)), \
            mock.patch.object(HW, "_listdir",
                              lambda p: list(dirs.get(p, []))):
        out = HW.action(action, target, text)
    return out, fake


def run_ab(routes, action, target="", text=""):
    fake = FakeRunner(routes)
    with mock.patch.object(AB, "_runner", fake):
        out = AB.action(action, target, text)
    return out, fake


class TestClassification(unittest.TestCase):
    def test_hardware_all_read_only_no_confirm(self):
        self.assertEqual(len(HW.ACTIONS), 22)
        self.assertEqual(len(set(HW.ACTIONS)), 22)
        self.assertEqual(HW.READ_ONLY, frozenset(HW.ACTIONS))
        self.assertEqual(HW.CONFIRM_ACTIONS, frozenset())
        for a in HW.ACTIONS:
            self.assertFalse(HW.needs_confirm(a), a)
        for a in ("hw_summary", "cpu_info", "gpu_info", "ram_info",
                  "board_info", "firmware_info", "pci_list", "usb_list",
                  "storage_list", "audio_hw", "camera_list", "mic_list",
                  "display_hw", "input_hw", "fingerprint_status",
                  "battery_info", "thermal_info", "sensors_info",
                  "driver_list", "firmware_updates", "power_devices",
                  "peripherals"):
            self.assertIn(a, HW.ACTIONS)

    def test_audio_bt_classification(self):
        self.assertEqual(len(AB.ACTIONS), 20)
        self.assertEqual(len(set(AB.ACTIONS)), 20)
        self.assertEqual(AB.CONFIRM_ACTIONS,
                         frozenset({"bt_pair", "bt_untrust"}))
        for a in ("bt_pair", "bt_untrust"):
            self.assertTrue(AB.needs_confirm(a), a)
            self.assertNotIn(a, AB.READ_ONLY)
        self.assertTrue(AB.needs_confirm(" BT_PAIR "))
        for a in ("audio_status", "sinks_list", "sources_list",
                  "app_volume_list", "bt_status", "bt_devices",
                  "audio_test_info", "record_audio_note"):
            self.assertIn(a, AB.READ_ONLY)
            self.assertFalse(AB.needs_confirm(a), a)
        for a in ("sink_volume", "source_volume", "app_volume_set",
                  "audio_route", "mic_mute", "mic_unmute", "bt_scan",
                  "bt_connect", "bt_disconnect", "bt_trust"):
            self.assertNotIn(a, AB.READ_ONLY, a)
            self.assertFalse(AB.needs_confirm(a), a)

    def test_unknown_action_error_no_runner(self):
        for mod, run in ((HW, run_hw), (AB, run_ab)):
            out, fake = run([], "rm_rf_everything")
            self.assertTrue(out.startswith("ERROR"), out)
            self.assertEqual(fake.calls, [])


class TestHardwareAbsent(unittest.TestCase):
    def test_every_action_absent_is_skip_not_fake(self):
        # No tools, no /proc, no /sys: every read-only action SKIPs.
        for a in HW.ACTIONS:
            out, _ = run_hw([], a)
            self.assertTrue(out.startswith("SKIP:"), (a, out))
            self.assertIn("not available", out, a)
            self.assertLessEqual(len(out), 1200, a)

    def test_dmidecode_root_gated_note_no_sudo(self):
        routes = [(("dmidecode",),
                   (1, "", "dmidecode: Permission denied"))]
        for a in ("board_info", "firmware_info"):
            out, fake = run_hw(routes, a)
            self.assertTrue(out.startswith("SKIP:"), out)
            self.assertIn("root-gated", out)
            self.assertNotIn("sudo", [c[0] for c in fake.cmds()])


class TestHardwareRouting(unittest.TestCase):
    def test_cpu_ram_gpu(self):
        routes = [
            (("lscpu",), (0, "Architecture: x86_64\nModel name: "
                             "Intel i5-11500H\nCPU(s): 12\n", "")),
            (("free",), (0, "               total used free shared "
                            "buff/cache available\n"
                            "Mem: 15Gi 6Gi 2Gi 0Gi 7Gi 9Gi\n"
                            "Swap: 2Gi 0Gi 2Gi\n", "")),
            (("lspci",), (0, "00:02.0 VGA compatible controller: "
                             "Intel UHD Graphics\n"
                             "00:1f.3 Audio device: Intel Audio\n", "")),
        ]
        out, _ = run_hw(routes, "cpu_info")
        self.assertIn("i5-11500H", out)
        out, _ = run_hw(routes, "ram_info")
        self.assertIn("15Gi total", out)
        self.assertIn("9Gi available", out)
        out, _ = run_hw(routes, "gpu_info")
        self.assertIn("Intel UHD", out)
        out, _ = run_hw(routes, "pci_list")
        self.assertIn("PCI devices (2)", out)
        out, _ = run_hw(routes, "audio_hw")
        self.assertIn("Intel Audio", out)  # lspci fallback, no ALSA

    def test_proc_sysfs_fallbacks(self):
        files = {
            "/proc/cpuinfo": "processor : 0\nmodel name : Ryzen X\n"
                             "processor : 1\nmodel name : Ryzen X\n",
            "/proc/meminfo": "MemTotal: 16777216 kB\n"
                             "MemAvailable: 8388608 kB\n"
                             "MemFree: 2097152 kB\nSwapTotal: 0 kB\n",
            "/proc/asound/cards": " 0 [PCH ]: HDA-Intel - HDA Intel PCH\n",
            "/proc/bus/input/devices":
                'I: Bus=0011\nN: Name="AT Translated Keyboard"\n',
            "/sys/devices/virtual/dmi/id/board_vendor": "Dell Inc.",
            "/sys/devices/virtual/dmi/id/board_name": "0ABC",
            "/sys/devices/virtual/dmi/id/bios_version": "1.47.0",
            "/sys/devices/virtual/dmi/id/product_name": "Latitude 5421",
            "/sys/devices/virtual/dmi/id/sys_vendor": "Dell Inc.",
            "/sys/class/thermal/thermal_zone0/temp": "55000",
            "/sys/class/thermal/thermal_zone0/type": "x86_pkg_temp",
            "/sys/class/power_supply/BAT0/type": "Battery",
            "/sys/class/power_supply/BAT0/capacity": "87",
            "/sys/class/power_supply/BAT0/status": "Discharging",
            "/sys/class/power_supply/AC/type": "Mains",
            "/sys/class/power_supply/AC/online": "1",
            "/sys/class/drm/card0-eDP-1/status": "connected",
            "/sys/class/drm/card0-eDP-1/modes": "1920x1080\n",
            "/sys/class/video4linux/video0/name": "Integrated Camera",
        }
        dirs = {"/sys/class/thermal": ["thermal_zone0"],
                "/sys/class/power_supply": ["AC", "BAT0"],
                "/sys/class/drm": ["card0", "card0-eDP-1"],
                "/sys/class/video4linux": ["video0"],
                "/sys/firmware": ["efi"]}
        checks = {"cpu_info": "Ryzen X", "ram_info": "16.0 GiB",
                  "board_info": "Dell Inc.", "firmware_info": "UEFI",
                  "audio_hw": "HDA-Intel", "input_hw": "Keyboard",
                  "thermal_info": "55.0°C", "battery_info": "87%",
                  "power_devices": "BAT0", "display_hw": "eDP-1",
                  "camera_list": "Integrated Camera",
                  "hw_summary": "Latitude 5421",
                  "peripherals": "Integrated Camera"}
        for a, needle in checks.items():
            out, _ = run_hw([], a, files=files, dirs=dirs)
            self.assertIn(needle, out, (a, out))
            self.assertFalse(out.startswith("SKIP"), (a, out))

    def test_usb_storage_mic_drivers_fw_fingerprint(self):
        routes = [
            (("lsusb",), (0, "Bus 001 Device 002: ID 046d:c52b "
                             "Logitech Receiver\n", "")),
            (("lsblk",), (0, "nvme0n1 238.5G disk Samsung SSD nvme\n"
                             "loop0 100M loop\n", "")),
            (("arecord",), (0, "card 0: PCH [HDA Intel PCH], device 0: "
                               "ALC3204 Analog [ALC3204 Analog]\n", "")),
            (("lsmod",), (0, "Module Size Used by\ni915 100 3\n"
                             "snd_hda_intel 50 1\n", "")),
            (("dkms", "status"), (0, "nvidia/535: installed\n", "")),
            (("fwupdmgr",), (1, "", "No updates available")),
            (("fprintd-list",), (0, "found 1 devices\nDevice at "
                                    "/x\nFingerprints for user mirza:\n"
                                    " - #0: right-index-finger\n", "")),
            (("sensors",), (0, "coretemp-isa-0000\nCore 0: +55.0°C\n"
                               "fan1: 2400 RPM\n", "")),
            (("upower", "-e"), (0, "/org/freedesktop/UPower/devices/"
                                   "battery_BAT0\n", "")),
            (("upower", "-i"), (0, "  state: discharging\n"
                                   "  percentage: 87%\n"
                                   "  capacity: 92%\n", "")),
        ]
        with mock.patch.dict(os.environ, {"USER": "mirza"}):
            checks = {"usb_list": "Logitech", "storage_list": "Samsung",
                      "mic_list": "ALC3204", "driver_list": "DKMS",
                      "firmware_updates": "no updates",
                      "fingerprint_status": "right-index-finger",
                      "sensors_info": "2400 RPM",
                      "battery_info": "87%"}
            for a, needle in checks.items():
                out, _ = run_hw(routes, a)
                self.assertIn(needle, out, (a, out))
        out, fake = run_hw(routes, "driver_list")
        self.assertIn(["dkms", "status"], fake.cmds())


class TestAudioAbsent(unittest.TestCase):
    def test_read_only_absent_skip_mutating_absent_error(self):
        targets = {"sink_volume": ("", "50"), "source_volume": ("", "50"),
                   "app_volume_set": ("42", "50"),
                   "audio_route": ("alsa_output.pci.analog-stereo", ""),
                   "bt_pair": (MAC, ""), "bt_connect": (MAC, ""),
                   "bt_disconnect": (MAC, ""), "bt_trust": (MAC, ""),
                   "bt_untrust": (MAC, "")}
        for a in AB.ACTIONS:
            if a == "record_audio_note":
                continue  # info-only: no tool needed, never SKIP
            t, text = targets.get(a, ("", ""))
            out, _ = run_ab([], a, t, text)
            if a in AB.READ_ONLY:
                self.assertTrue(out.startswith("SKIP:"), (a, out))
            else:
                self.assertTrue(out.startswith("ERROR:"), (a, out))
            self.assertIn("not available", out, a)

    def test_record_note_info_only_no_runner(self):
        out, fake = run_ab([], "record_audio_note")
        self.assertIn("system record", out)
        self.assertIn("Nothing was recorded", out)
        self.assertEqual(fake.calls, [])


PACTL_INFO = ("Server Name: PulseAudio (on PipeWire)\n"
              "Default Sink: alsa_output.pci.analog-stereo\n"
              "Default Source: alsa_input.pci.analog-stereo\n")


class TestAudioRouting(unittest.TestCase):
    def test_status_and_lists(self):
        routes = [
            (("pactl", "info"), (0, PACTL_INFO, "")),
            (("pactl", "list", "short", "sinks"),
             (0, "51\talsa_output.pci.analog-stereo\tPipeWire\t"
                 "s16le\tRUNNING\n", "")),
            (("pactl", "list", "short", "sources"),
             (0, "52\talsa_input.pci.analog-stereo\tPipeWire\t"
                 "s16le\tSUSPENDED\n", "")),
        ]
        out, _ = run_ab(routes, "audio_status")
        self.assertIn("default sink: alsa_output", out)
        out, _ = run_ab(routes, "sinks_list")
        self.assertIn("(default)", out)
        self.assertIn("RUNNING", out)
        out, _ = run_ab(routes, "sources_list")
        self.assertIn("alsa_input", out)
        out, _ = run_ab(routes, "audio_test_info")
        self.assertIn("does not blast", out)

    def test_sink_volume_verified_and_mismatch(self):
        routes = [(("pactl", "set-sink-volume"), (0, "", "")),
                  (("pactl", "get-sink-volume"),
                   (0, "Volume: front-left: 32768 / 50% / -18 dB\n", ""))]
        out, fake = run_ab(routes, "sink_volume", "", "50%")
        self.assertIn("50% (verified)", out)
        self.assertEqual(fake.cmds()[0],
                         ["pactl", "set-sink-volume", "@DEFAULT_SINK@",
                          "50%"])
        routes[1] = (("pactl", "get-sink-volume"),
                     (0, "Volume: front-left: 6553 / 10% / -60 dB\n", ""))
        out, _ = run_ab(routes, "sink_volume", "my.sink", "50")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("did not stick", out)

    def test_wpctl_fallback_default_only(self):
        routes = [(("wpctl", "set-volume"), (0, "", "")),
                  (("wpctl", "get-volume"), (0, "Volume: 0.50\n", ""))]
        out, _ = run_ab(routes, "sink_volume", "", "50")
        self.assertIn("verified via wpctl", out)
        # Named sink + no pactl: honest ERROR, wpctl not misused.
        out, fake = run_ab(routes, "sink_volume", "some.sink", "50")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertNotIn("wpctl", [c[0] for c in fake.cmds()])

    def test_app_volume_and_route_and_mute(self):
        sink_inputs = ("Sink Input #42\n\tVolume: front-left: 1 / "
                       "40% / -24 dB\n\tProperties:\n\t\t"
                       "application.name = \"Firefox\"\n")
        routes = [
            (("pactl", "list", "sink-inputs"), (0, sink_inputs, "")),
            (("pactl", "set-sink-input-volume"), (0, "", "")),
            (("pactl", "set-default-sink"), (0, "", "")),
            (("pactl", "list", "short", "sink-inputs"),
             (0, "42\t51\tPipeWire\n", "")),
            (("pactl", "move-sink-input"), (0, "", "")),
            (("pactl", "info"), (0, "Default Sink: bluez_output.AA\n",
                                 "")),
            (("pactl", "set-source-mute"), (0, "", "")),
            (("pactl", "get-source-mute"), (0, "Mute: yes\n", "")),
        ]
        out, _ = run_ab(routes, "app_volume_list")
        self.assertIn("Firefox — 40%", out)
        self.assertIn("stream 42", out)
        # app_volume_set read-back still says 40% -> mismatch ERROR
        out, _ = run_ab(routes, "app_volume_set", "42", "80")
        self.assertTrue(out.startswith("ERROR"), out)
        out, fake = run_ab(routes, "audio_route", "bluez_output.AA")
        self.assertIn("routed to bluez_output.AA", out)
        self.assertIn("moved 1", out)
        self.assertIn(["pactl", "move-sink-input", "42",
                       "bluez_output.AA"], fake.cmds())
        out, _ = run_ab(routes, "mic_mute")
        self.assertIn("muted (verified)", out)


class TestBluetooth(unittest.TestCase):
    def test_status_devices_scan(self):
        routes = [
            (("bluetoothctl", "show"),
             (0, f"Controller {MAC} (public)\n\tName: mirza-pc\n"
                 "\tPowered: yes\n\tDiscoverable: no\n", "")),
            (("bluetoothctl", "devices", "Paired"),
             (0, f"Device {MAC} Headphones\n", "")),
            (("bluetoothctl", "devices"),
             (0, f"Device {MAC} Headphones\n"
                 "Device 11:22:33:44:55:66 Mouse\n", "")),
            (("bluetoothctl", "--timeout", "8", "scan", "on"),
             (0, f"[NEW] Device {MAC} Headphones\n", "")),
        ]
        out, _ = run_ab(routes, "bt_status")
        self.assertIn("powered: yes", out)
        self.assertIn(MAC, out)
        out, _ = run_ab(routes, "bt_devices")
        self.assertIn("Headphones", out)
        self.assertIn("(paired)", out)
        out, _ = run_ab(routes, "bt_scan")
        self.assertIn("scan found (1)", out)

    def test_pair_connect_trust_verified(self):
        for action, verb, field in (
                ("bt_pair", "pair", "Paired"),
                ("bt_connect", "connect", "Connected"),
                ("bt_trust", "trust", "Trusted")):
            routes = [(("bluetoothctl", verb),
                       (0, f"{verb} successful\n", "")),
                      (("bluetoothctl", "info"),
                       (0, f"Device {MAC}\n\t{field}: yes\n", ""))]
            out, fake = run_ab(routes, action, MAC.lower())
            self.assertIn("(verified)", out, (action, out))
            self.assertEqual(fake.cmds()[0],
                             ["bluetoothctl", verb, MAC])  # normalized
        for action, verb, field in (
                ("bt_disconnect", "disconnect", "Connected"),
                ("bt_untrust", "untrust", "Trusted")):
            routes = [(("bluetoothctl", verb), (0, "done\n", "")),
                      (("bluetoothctl", "info"),
                       (0, f"\t{field}: no\n", ""))]
            out, _ = run_ab(routes, action, MAC)
            self.assertIn("(verified)", out, (action, out))

    def test_bt_failure_not_fake_success(self):
        routes = [(("bluetoothctl", "connect"),
                   (0, "Failed to connect: org.bluez.Error.Failed\n",
                    ""))]
        out, _ = run_ab(routes, "bt_connect", MAC)
        self.assertTrue(out.startswith("ERROR"), out)
        # Read-back contradicts the verb: ERROR, never "connected".
        routes = [(("bluetoothctl", "connect"),
                   (0, "Connection successful\n", "")),
                  (("bluetoothctl", "info"),
                   (0, "\tConnected: no\n", ""))]
        out, _ = run_ab(routes, "bt_connect", MAC)
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("did not stick", out)


class TestValidation(unittest.TestCase):
    def test_mac_validation_no_runner(self):
        for bad in ("", "AA:BB:CC:DD:EE", "AA:BB:CC:DD:EE:FF:00",
                    "ZZ:BB:CC:DD:EE:FF", f"{MAC}; reboot",
                    "$(reboot)", "AA-BB-CC-DD-EE-FF"):
            for a in ("bt_pair", "bt_connect", "bt_disconnect",
                      "bt_trust", "bt_untrust"):
                out, fake = run_ab([], a, bad)
                self.assertTrue(out.startswith("ERROR: invalid"), out)
                self.assertEqual(fake.calls, [], (a, bad))

    def test_volume_validation_no_runner(self):
        for bad in ("", "101", "-5", "abc", "50; reboot", "5.5",
                    "99999999999999999999"):
            for a, t in (("sink_volume", ""), ("source_volume", ""),
                         ("app_volume_set", "42")):
                out, fake = run_ab([], a, t, bad)
                self.assertTrue(out.startswith("ERROR: invalid"),
                                (a, bad, out))
                self.assertEqual(fake.calls, [], (a, bad))
        for good in ("0", "100", "50%"):
            out, fake = run_ab([], "sink_volume", "", good)
            self.assertNotIn("invalid", out)
            self.assertTrue(fake.calls)

    def test_device_stream_route_validation_no_runner(self):
        cases = [("sink_volume", "a;reboot", "50"),
                 ("sink_volume", "$(reboot)", "50"),
                 ("source_volume", "../etc/passwd", "50"),
                 ("mic_mute", "a|b", ""), ("mic_unmute", "a b", ""),
                 ("app_volume_set", "42;reboot", "50"),
                 ("app_volume_set", "Firefox", "50"),
                 ("app_volume_set", "", "50"),
                 ("audio_route", "", ""), ("audio_route", "a;reboot", ""),
                 ("audio_route", "@DEFAULT_SINK@", "")]
        for a, t, text in cases:
            out, fake = run_ab([], a, t, text)
            self.assertTrue(out.startswith("ERROR: invalid"),
                            (a, t, out))
            self.assertEqual(fake.calls, [], (a, t))

    def test_hardware_target_never_reaches_command(self):
        # Inventory ignores caller target/text entirely: no injection.
        out, fake = run_hw([], "cpu_info", "; reboot #", "$(reboot)")
        self.assertTrue(out.startswith("SKIP:"), out)
        for cmd in fake.cmds():
            self.assertNotIn("reboot", " ".join(cmd))

    def test_output_cap_1200(self):
        many = "\n".join(f"Bus 001 Device {i:03d}: ID 046d:c52b "
                         + "X" * 80 for i in range(60))
        out, _ = run_hw([(("lsusb",), (0, many, ""))], "usb_list")
        self.assertLessEqual(len(out), 1200)
        devs = "\n".join(f"Device AA:BB:CC:DD:EE:{i:02X} "
                         + "Y" * 80 for i in range(60))
        out, _ = run_ab([(("bluetoothctl", "devices"), (0, devs, "")),
                         (("bluetoothctl", "devices", "Paired"),
                          (0, "", ""))], "bt_devices")
        self.assertLessEqual(len(out), 1200)


if __name__ == "__main__":
    unittest.main()
