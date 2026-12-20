"""Grim hardware hands 🧩🔍 Read-only machine inventory, text-only.

One entry point: action(action, target="", text="") -> str.
CPU/GPU/RAM/board/firmware/PCI/USB/storage/audio/camera/mic/display/
input/fingerprint/battery/thermal/sensors/drivers/power/peripherals
via lscpu/free/lspci/lsusb/lsblk/upower/sensors/lsmod/dkms/fwupdmgr/
v4l2-ctl/arecord/pactl/fprintd-list/xrandr/xinput and /proc + /sys
reads (DMI, thermal zones, power_supply, drm, video4linux).

Contract (same as system_api):
- ALL actions are READ_ONLY; CONFIRM_ACTIONS is empty and
  needs_confirm() is always False. Nothing here ever mutates.
- Absent tool/device -> "SKIP: ... not available ...", never a
  fake success and never invented hardware.
- Every command is an argv list, no shell. No caller-supplied
  target reaches a command (inventory needs none), so there is
  no injection surface; the one username used is regex-checked.
- dmidecode is used ONLY if it runs readable as this user; it is
  never run via sudo. If it is permission-gated, the reply is a
  SKIP with that gated note (sysfs DMI is tried first anyway).
- Outputs are parsed to a short human summary, capped at 1200.
- _runner(cmd, timeout) -> (rc, out, err), _reader(path) -> str|None
  and _listdir(path) -> list[str] are module-level and patchable
  for tests; defaults are subprocess (list-only, timeout, DISPLAY
  env) and plain file reads.
"""
import getpass
import os
import re
import subprocess

ACTIONS = (
    "hw_summary", "cpu_info", "gpu_info", "ram_info", "board_info",
    "firmware_info", "pci_list", "usb_list", "storage_list",
    "audio_hw", "camera_list", "mic_list", "display_hw", "input_hw",
    "fingerprint_status", "battery_info", "thermal_info",
    "sensors_info", "driver_list", "firmware_updates",
    "power_devices", "peripherals",
)

READ_ONLY = frozenset(ACTIONS)
CONFIRM_ACTIONS = frozenset()

_MAX_LEN = 1200
_MAX_ITEMS = 20
_DMI = "/sys/devices/virtual/dmi/id"


def needs_confirm(action) -> bool:
    """Always False: every hardware action is read-only."""
    return str(action or "").strip().lower() in CONFIRM_ACTIONS


# --- injectable runner / readers ---------------------------------------
def _default_runner(cmd, timeout):
    env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")}
    try:
        r = subprocess.run(list(cmd), capture_output=True, text=True,
                           timeout=timeout, env=env)
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: command not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{cmd[0]}: timed out after {timeout}s"
    except OSError as e:
        return 126, "", f"{cmd[0]}: {e}"
    return r.returncode, r.stdout or "", r.stderr or ""


_runner = _default_runner  # patchable in tests


def _run(cmd, timeout=15):
    rc, out, err = _runner(list(cmd), timeout)
    return int(rc), out or "", err or ""


def _default_reader(path):
    try:
        with open(path, "r", errors="replace") as f:
            return f.read(65536)
    except OSError:
        return None


_reader = _default_reader  # patchable in tests


def _default_listdir(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


_listdir = _default_listdir  # patchable in tests


def _read(path):
    """Stripped first-line-ish file content, or '' if unreadable."""
    data = _reader(path)
    return data.strip() if isinstance(data, str) else ""


# --- helpers -----------------------------------------------------------
def _cap(s, limit=_MAX_LEN):
    s = (s or "").strip()
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


_ABSENT = re.compile(
    r"command not found|no such file or directory|"
    r"failed to connect|connection refused|unable to connect|"
    r"no devices? (were )?found|no such device|not supported|"
    r"permission denied|operation not permitted|"
    r"no soundcards found|no audio|server is not running",
    re.I)


def _is_absent(rc, out, err):
    return rc == 127 or bool(_ABSENT.search(f"{out}\n{err}"))


def _skip(label, rc=127, out="", err=""):
    detail = _cap((err or out or "").strip().splitlines()[0]
                  if (err or out or "").strip() else f"exit {rc}", 300)
    return f"SKIP: {label} not available on this system ({detail})"


def _fail(label, rc, out, err):
    """All actions read-only: absent -> SKIP, other failure -> ERROR."""
    if _is_absent(rc, out, err):
        return _skip(label, rc, out, err)
    detail = _cap((err or out or "").strip().splitlines()[0]
                  if (err or out or "").strip() else f"exit {rc}", 300)
    return f"ERROR: {label} failed (exit {rc}): {detail}"


def _items(lines, total=None):
    lines = list(lines)
    total = len(lines) if total is None else total
    body = "\n".join(lines[:_MAX_ITEMS])
    if total > _MAX_ITEMS:
        body += f"\n… and {total - _MAX_ITEMS} more"
    return body


_USERNAME = re.compile(r"[a-z_][a-z0-9_\-]{0,31}")


def _username():
    name = os.environ.get("USER") or ""
    if not _USERNAME.fullmatch(name):
        try:
            name = getpass.getuser()
        except Exception:
            name = ""
    return name if _USERNAME.fullmatch(name or "") else ""


def _lspci_lines():
    rc, out, err = _run(["lspci"])
    if rc != 0:
        return None, (rc, out, err)
    return [l.strip() for l in out.splitlines() if l.strip()], None


def _pci_short(line):
    """'00:02.0 VGA compatible controller: Intel UHD' -> 'Intel UHD'."""
    m = re.match(r"\S+\s+[^:]+:\s*(.+)", line)
    return m.group(1).strip() if m else line


# --- cpu / ram / gpu ---------------------------------------------------
def _cpu_model():
    for line in (_reader("/proc/cpuinfo") or "").splitlines():
        if line.lower().startswith("model name"):
            return line.split(":", 1)[1].strip()
    return ""


def _cpu_info():
    rc, out, err = _run(["lscpu"])
    if rc == 0 and out.strip():
        want = ("Architecture", "Model name", "CPU(s)", "Thread(s) per core",
                "Core(s) per socket", "Socket(s)", "CPU max MHz",
                "CPU min MHz", "Vendor ID", "Virtualization")
        parts = []
        for line in out.splitlines():
            key, _, val = line.partition(":")
            if key.strip() in want and val.strip():
                parts.append(f"{key.strip()}: {val.strip()}")
        if parts:
            return _cap("🧠 CPU — " + "; ".join(parts))
    model = _cpu_model()  # /proc fallback
    count = len(re.findall(r"^processor\s*:", _reader("/proc/cpuinfo")
                           or "", re.M))
    if model or count:
        return _cap("🧠 CPU — " + (model or "unknown model")
                    + (f"; {count} logical CPUs" if count else "")
                    + " [via /proc/cpuinfo]")
    return _fail("CPU info (lscpu)", rc, out, err)


def _gpu_info():
    lines, fail = _lspci_lines()
    if lines is not None:
        gpus = [_pci_short(l) for l in lines
                if re.search(r"VGA compatible|3D controller|"
                             r"Display controller", l)]
        if gpus:
            return _cap(f"🎮 GPU ({len(gpus)}):\n" + _items(gpus))
    cards = [d for d in _listdir("/sys/class/drm")
             if re.fullmatch(r"card\d+", d)]
    if cards:
        return _cap("🎮 GPU: DRM card(s) " + ", ".join(cards)
                    + " (lspci gave no display device name)")
    if lines is not None:
        return "SKIP: GPU not available on this system (no display " \
               "device in lspci or /sys/class/drm)"
    return _fail("GPU info (lspci)", *fail)


def _meminfo():
    info = {}
    for line in (_reader("/proc/meminfo") or "").splitlines():
        m = re.match(r"(\w+):\s+(\d+)\s*kB", line)
        if m:
            info[m.group(1)] = int(m.group(2))
    return info


def _ram_info():
    rc, out, err = _run(["free", "-h"])
    if rc == 0:
        rows = {}
        for line in out.splitlines():
            m = re.match(r"(Mem|Swap):\s+(\S+)\s+(\S+)\s+(\S+)"
                         r"(?:\s+\S+\s+\S+\s+(\S+))?", line)
            if m:
                rows[m.group(1)] = m.groups()[1:]
        if "Mem" in rows:
            total, used, free, avail = rows["Mem"]
            text = (f"🧠 RAM: {total} total, {used} used, {free} free"
                    + (f", {avail} available" if avail else ""))
            if "Swap" in rows:
                text += (f"; swap {rows['Swap'][0]} total, "
                         f"{rows['Swap'][1]} used")
            return _cap(text)
    info = _meminfo()  # /proc fallback
    if info.get("MemTotal"):
        gib = lambda kb: f"{kb / 1048576:.1f} GiB"  # noqa: E731
        return _cap(f"🧠 RAM: {gib(info['MemTotal'])} total, "
                    f"{gib(info.get('MemAvailable', 0))} available, "
                    f"{gib(info.get('MemFree', 0))} free; swap "
                    f"{gib(info.get('SwapTotal', 0))} total "
                    "[via /proc/meminfo]")
    return _fail("RAM info (free)", rc, out, err)


# --- board / firmware (sysfs DMI first, dmidecode gated) ---------------
def _dmidecode(kind, label):
    """dmidecode ONLY if readable as this user; never sudo.
    Returns (text_or_None, gated_bool)."""
    rc, out, err = _run(["dmidecode", "-t", kind], timeout=20)
    if rc == 0 and out.strip() and "Permission denied" not in out:
        keep = [l.strip() for l in out.splitlines()
                if re.match(r"\s*(Manufacturer|Product Name|Version|"
                            r"Vendor|Release Date|Serial Number):", l)
                and not re.search(r"Not Specified|Unknown|None\s*$", l)]
        if keep:
            return "; ".join(keep), False
        return None, False
    gated = bool(re.search(r"permission denied|operation not permitted|"
                           r"must be root|are you root",
                           f"{out}\n{err}", re.I))
    return None, gated


def _board_info():
    fields = [("board vendor", "board_vendor"),
              ("board", "board_name"), ("board version", "board_version"),
              ("product", "product_name"),
              ("product version", "product_version"),
              ("chassis", "chassis_type"), ("system vendor", "sys_vendor")]
    parts = [f"{label}: {_read(f'{_DMI}/{name}')}"
             for label, name in fields if _read(f"{_DMI}/{name}")]
    if parts:
        return _cap("🧩 Board — " + "; ".join(parts) + " [via DMI sysfs]")
    text, gated = _dmidecode("baseboard", "board")
    if text:
        return _cap("🧩 Board — " + text + " [via dmidecode]")
    if gated:
        return ("SKIP: board info not available on this system "
                "(DMI sysfs empty and dmidecode is root-gated; Grim "
                "never runs it via sudo — run ./scripts/install-helper.sh "
                "or read it as root yourself)")
    return ("SKIP: board info not available on this system "
            "(no DMI sysfs data, dmidecode gave nothing readable)")


def _firmware_info():
    fields = [("BIOS vendor", "bios_vendor"),
              ("BIOS version", "bios_version"),
              ("BIOS date", "bios_date"),
              ("BIOS release", "bios_release")]
    parts = [f"{label}: {_read(f'{_DMI}/{name}')}"
             for label, name in fields if _read(f"{_DMI}/{name}")]
    efi = "UEFI" if "efi" in _listdir("/sys/firmware") else ""
    if parts or efi:
        return _cap("🔌 Firmware — " + "; ".join(parts)
                    + (f"; boot mode: {efi}" if efi else "")
                    + " [via DMI sysfs]")
    text, gated = _dmidecode("bios", "firmware")
    if text:
        return _cap("🔌 Firmware — " + text + " [via dmidecode]")
    if gated:
        return ("SKIP: firmware info not available on this system "
                "(DMI sysfs empty and dmidecode is root-gated; Grim "
                "never runs it via sudo)")
    return ("SKIP: firmware info not available on this system "
            "(no DMI sysfs data, dmidecode gave nothing readable)")


def _firmware_updates():
    # Check only: this module never installs firmware.
    rc, out, err = _run(["fwupdmgr", "get-updates"], timeout=120)
    text = f"{out}\n{err}"
    if re.search(r"no updates|no updatable|up to date", text, re.I):
        return "🔌 Firmware: no updates available (all up to date)."
    if rc != 0:
        return _fail("fwupd updates (fwupdmgr)", rc, out, err)
    names = []
    for line in out.splitlines():
        m = re.match(r"[│├└─\s]*[├└]─(.+?):\s*$", line)
        if m:
            names.append(m.group(1).strip())
    if not names:
        return _cap("🔌 Firmware updates:\n" + _items(
            [l.strip() for l in out.splitlines() if l.strip()]))
    return _cap(f"🔌 Firmware updates available ({len(names)}):\n"
                + _items(names))


# --- buses / storage ---------------------------------------------------
def _pci_list():
    lines, fail = _lspci_lines()
    if lines is None:
        return _fail("PCI list (lspci)", *fail)
    if not lines:
        return "SKIP: PCI devices not available on this system " \
               "(lspci reported none)"
    return _cap(f"🧩 PCI devices ({len(lines)}):\n"
                + _items([_pci_short(l) + f"  [{l.split()[0]}]"
                          for l in lines]))


def _usb_devices():
    rc, out, err = _run(["lsusb"])
    if rc != 0:
        return None, (rc, out, err)
    devs = []
    for line in out.splitlines():
        m = re.match(r"Bus \d+ Device \d+: ID ([0-9a-fA-F:]+)\s*(.*)",
                     line.strip())
        if m:
            devs.append((m.group(2).strip() or "unknown device")
                        + f" [{m.group(1)}]")
    return devs, None


def _usb_list():
    devs, fail = _usb_devices()
    if devs is None:
        return _fail("USB list (lsusb)", *fail)
    if not devs:
        return "SKIP: USB devices not available on this system " \
               "(lsusb reported none)"
    return _cap(f"🔌 USB devices ({len(devs)}):\n" + _items(devs))


def _storage_list():
    rc, out, err = _run(["lsblk", "-d", "-n", "-o",
                         "NAME,SIZE,TYPE,MODEL,TRAN"])
    if rc == 0 and out.strip():
        rows = []
        for line in out.splitlines():
            m = re.match(r"(\S+)\s+(\S+)\s+(\S+)\s*(.*?)\s*$", line)
            if m and m.group(3) in ("disk", "rom"):
                rows.append(f"/dev/{m.group(1)} — {m.group(2)}"
                            + (f", {m.group(4)}" if m.group(4) else ""))
        if rows:
            return _cap(f"💽 Storage devices ({len(rows)}):\n"
                        + _items(rows))
    parts = []  # /proc/partitions fallback (whole disks only)
    for line in (_reader("/proc/partitions") or "").splitlines():
        m = re.match(r"\s*\d+\s+\d+\s+(\d+)\s+"
                     r"(sd[a-z]+|nvme\d+n\d+|mmcblk\d+|vd[a-z]+)\s*$", line)
        if m:
            parts.append(f"/dev/{m.group(2)} — "
                         f"{int(m.group(1)) / 1048576:.1f} GiB")
    if parts:
        return _cap(f"💽 Storage devices ({len(parts)}):\n"
                    + _items(parts) + "\n[via /proc/partitions]")
    return _fail("storage list (lsblk)", rc, out, err)


# --- audio / camera / mic / display / input ----------------------------
def _audio_hw():
    cards = (_reader("/proc/asound/cards") or "").strip()
    if cards and "no soundcards" not in cards.lower():
        rows = [l.strip() for l in cards.splitlines()
                if re.match(r"\s*\d+\s+\[", l) or "]: " in l]
        rows = [re.sub(r"\s+", " ", r) for r in rows] or \
            [cards.splitlines()[0]]
        return _cap(f"🔊 Audio hardware ({len(rows)} card(s)):\n"
                    + _items(rows) + "\n[via /proc/asound/cards]")
    lines, fail = _lspci_lines()
    if lines is not None:
        audio = [_pci_short(l) for l in lines
                 if re.search(r"Audio device|Multimedia audio", l)]
        if audio:
            return _cap("🔊 Audio hardware:\n" + _items(audio)
                        + "\n[via lspci]")
        return ("SKIP: audio hardware not available on this system "
                "(no ALSA cards, no PCI audio device)")
    return _fail("audio hardware (lspci)", *fail)


def _camera_names():
    names = []
    for dev in _listdir("/sys/class/video4linux"):
        if re.fullmatch(r"video\d+", dev):
            name = _read(f"/sys/class/video4linux/{dev}/name")
            names.append(f"{name or 'camera'} (/dev/{dev})")
    return names


def _camera_list():
    rc, out, err = _run(["v4l2-ctl", "--list-devices"])
    if rc == 0 and out.strip():
        cams, current = [], None
        for line in out.splitlines():
            if line and not line[0].isspace():
                current = line.rstrip(":").strip()
            elif current and "/dev/video" in line:
                cams.append(f"{current} ({line.strip()})")
                current = None
        if cams:
            return _cap(f"📷 Cameras ({len(cams)}):\n" + _items(cams))
    names = _camera_names()  # sysfs fallback
    if names:
        return _cap(f"📷 Cameras ({len(names)}):\n" + _items(names)
                    + "\n[via /sys/class/video4linux]")
    if rc == 0:
        return ("SKIP: camera not available on this system "
                "(v4l2-ctl and sysfs report no video device)")
    return _fail("camera list (v4l2-ctl)", rc, out, err)


def _mic_list():
    rc, out, err = _run(["arecord", "-l"])
    if rc == 0:
        mics = []
        for line in out.splitlines():
            m = re.match(r"card (\d+):\s*(\S+)\s*\[(.+?)\], device (\d+):"
                         r"\s*(.+)", line.strip())
            if m:
                mics.append(f"{m.group(3)} — {m.group(5).strip()} "
                            f"(card {m.group(1)}, device {m.group(4)})")
        if mics:
            return _cap(f"🎙️ Microphones ({len(mics)}):\n"
                        + _items(mics))
    rc2, out2, err2 = _run(["pactl", "list", "short", "sources"])
    if rc2 == 0 and out2.strip():
        srcs = []
        for line in out2.splitlines():
            fields = line.split("\t")
            if len(fields) >= 2 and not fields[1].endswith(".monitor"):
                srcs.append(fields[1])
        if srcs:
            return _cap(f"🎙️ Microphones ({len(srcs)}):\n"
                        + _items(srcs) + "\n[via pactl sources]")
    if rc == 0 or rc2 == 0:
        return ("SKIP: microphone not available on this system "
                "(arecord/pactl report no capture device)")
    return _fail("microphone list (arecord)", rc, out, err)


def _display_hw():
    conns = []
    for dev in _listdir("/sys/class/drm"):
        if re.fullmatch(r"card\d+-[A-Za-z0-9\-]+", dev):
            status = _read(f"/sys/class/drm/{dev}/status")
            modes = (_reader(f"/sys/class/drm/{dev}/modes") or "") \
                .splitlines()
            label = dev.split("-", 1)[1]
            conns.append(f"{label} — {status or 'unknown'}"
                         + (f", {modes[0].strip()}" if modes
                            and status == "connected" else ""))
    if conns:
        return _cap(f"🖥️ Display connectors ({len(conns)}):\n"
                    + _items(conns) + "\n[via /sys/class/drm]")
    rc, out, err = _run(["xrandr", "--query"])  # X11 fallback
    if rc == 0 and out.strip():
        rows = []
        for line in out.splitlines():
            m = re.match(r"(\S+)\s+(connected|disconnected)\b"
                         r"(?:\s+primary)?\s*(\d+x\d+\+\d+\+\d+)?", line)
            if m:
                rows.append(f"{m.group(1)} — {m.group(2)}"
                            + (f", {m.group(3)}" if m.group(3) else ""))
        if rows:
            return _cap(f"🖥️ Displays ({len(rows)}):\n" + _items(rows)
                        + "\n[via xrandr]")
    return _fail("display hardware (/sys/class/drm, xrandr)",
                 rc, out, err)


def _input_names():
    names = []
    for line in (_reader("/proc/bus/input/devices") or "").splitlines():
        m = re.match(r'N: Name="(.+)"', line.strip())
        if m and m.group(1) not in names:
            names.append(m.group(1))
    return names


def _input_hw():
    names = _input_names()
    if names:
        return _cap(f"🖱️ Input devices ({len(names)}):\n"
                    + _items(names) + "\n[via /proc/bus/input/devices]")
    rc, out, err = _run(["xinput", "list", "--short"])
    if rc == 0 and out.strip():
        devs = []
        for line in out.splitlines():
            m = re.search(r"[↳⎡⎣]\s*(.+?)\s+id=(\d+)", line)
            if m:
                devs.append(f"{m.group(1).strip()} (id {m.group(2)})")
        if devs:
            return _cap(f"🖱️ Input devices ({len(devs)}):\n"
                        + _items(devs) + "\n[via xinput]")
    return _fail("input hardware (/proc/bus/input, xinput)",
                 rc, out, err)


def _fingerprint_status():
    user = _username()
    if not user:
        return "ERROR: cannot determine current username"
    rc, out, err = _run(["fprintd-list", user], timeout=30)
    text = f"{out}\n{err}"
    if re.search(r"no devices|no fingerprint", text, re.I):
        return ("SKIP: fingerprint reader (fprintd) not available "
                "on this system (no device)")
    if rc != 0:
        return _fail("fingerprint status (fprintd-list)", rc, out, err)
    fingers = re.findall(r"-\s*#\d+:\s*(\S+)", out)
    if re.search(r"no fingers enrolled|has no fingers", text, re.I) \
            or not fingers:
        return (f"👆 Fingerprint: reader present, no fingers "
                f"enrolled for {user}.")
    return _cap(f"👆 Fingerprint: {len(fingers)} enrolled for {user} "
                f"({', '.join(fingers)}).")


# --- battery / thermal / sensors / power -------------------------------
_UPOWER_PATH = re.compile(r"/org/freedesktop/UPower/devices/"
                          r"[A-Za-z0-9_]+")


def _power_supplies():
    rows = []
    for dev in _listdir("/sys/class/power_supply"):
        kind = _read(f"/sys/class/power_supply/{dev}/type")
        cap = _read(f"/sys/class/power_supply/{dev}/capacity")
        status = _read(f"/sys/class/power_supply/{dev}/status")
        online = _read(f"/sys/class/power_supply/{dev}/online")
        detail = status or ({"1": "online", "0": "offline"}.get(online)
                            or "")
        rows.append((dev, kind, cap, detail))
    return rows


def _battery_info():
    rc, out, err = _run(["upower", "-e"])
    if rc == 0:
        path = next((l.strip() for l in out.splitlines()
                     if "battery" in l.lower()
                     and _UPOWER_PATH.fullmatch(l.strip())), None)
        if path:
            rc2, info, err2 = _run(["upower", "-i", path], timeout=20)
            if rc2 == 0:
                def field(name):
                    m = re.search(rf"^\s*{name}:\s*(.+)$", info, re.M)
                    return m.group(1).strip() if m else None
                parts = [p for p in (
                    f"charge: {field('percentage')}"
                    if field("percentage") else None,
                    f"state: {field('state')}" if field("state") else None,
                    f"time to empty: {field('time to empty')}"
                    if field("time to empty") else None,
                    f"time to full: {field('time to full')}"
                    if field("time to full") else None,
                    f"health: {field('capacity')}"
                    if field("capacity") else None) if p]
                if parts:
                    return _cap("🔋 Battery — " + "; ".join(parts)
                                + " [via upower]")
    bats = [r for r in _power_supplies() if r[1] == "Battery"
            or r[0].startswith("BAT")]
    if bats:
        rows = [f"{dev}: {cap + '%' if cap else '?'}"
                + (f", {detail}" if detail else "")
                for dev, _k, cap, detail in bats]
        return _cap("🔋 Battery — " + "; ".join(rows)
                    + " [via /sys/class/power_supply]")
    if rc == 0:
        return ("SKIP: battery not available on this system "
                "(upower and sysfs report no battery — desktop?)")
    return _fail("battery info (upower)", rc, out, err)


def _thermal_zones():
    rows = []
    for dev in _listdir("/sys/class/thermal"):
        if re.fullmatch(r"thermal_zone\d+", dev):
            raw = _read(f"/sys/class/thermal/{dev}/temp")
            kind = _read(f"/sys/class/thermal/{dev}/type")
            try:
                temp = f"{int(raw) / 1000:.1f}°C"
            except (TypeError, ValueError):
                continue
            rows.append(f"{kind or dev}: {temp}")
    return rows


def _sensors_lines():
    rc, out, err = _run(["sensors"], timeout=20)
    if rc != 0:
        return None, (rc, out, err)
    rows = [re.sub(r"\s+", " ", l.strip()) for l in out.splitlines()
            if re.search(r"°C|RPM|:\s*[+-]?[\d.]+\s*V\b", l)]
    return rows, None


def _thermal_info():
    zones = _thermal_zones()
    if zones:
        return _cap(f"🌡️ Temperatures ({len(zones)} zone(s)):\n"
                    + _items(zones) + "\n[via /sys/class/thermal]")
    rows, fail = _sensors_lines()
    if rows:
        temps = [r for r in rows if "°C" in r]
        if temps:
            return _cap(f"🌡️ Temperatures ({len(temps)}):\n"
                        + _items(temps) + "\n[via sensors]")
    if rows is not None:
        return ("SKIP: thermal sensors not available on this system "
                "(no thermal zones, sensors reported no temperatures)")
    return _fail("thermal info (sensors)", *fail)


def _sensors_info():
    rows, fail = _sensors_lines()
    if rows:
        return _cap(f"🌡️ Sensors ({len(rows)} reading(s)):\n"
                    + _items(rows))
    zones = _thermal_zones()
    if zones:
        return _cap(f"🌡️ Sensors ({len(zones)} thermal zone(s)):\n"
                    + _items(zones) + "\n[via /sys/class/thermal]")
    if rows is not None:
        return ("SKIP: sensors not available on this system "
                "(lm-sensors reported no readings; try sensors-detect)")
    return _fail("sensors (lm-sensors)", *fail)


def _power_devices():
    rc, out, err = _run(["upower", "-e"])
    if rc == 0 and out.strip():
        devs = [l.strip().rsplit("/", 1)[-1] for l in out.splitlines()
                if _UPOWER_PATH.fullmatch(l.strip())]
        if devs:
            return _cap(f"🔋 Power devices ({len(devs)}):\n"
                        + _items(devs) + "\n[via upower]")
    rows = _power_supplies()
    if rows:
        return _cap(f"🔋 Power devices ({len(rows)}):\n" + _items(
            [f"{dev} ({kind or 'unknown'}"
             + (f", {cap}%" if cap else "")
             + (f", {detail}" if detail else "") + ")"
             for dev, kind, cap, detail in rows])
            + "\n[via /sys/class/power_supply]")
    if rc == 0:
        return ("SKIP: power devices not available on this system "
                "(upower and sysfs report none)")
    return _fail("power devices (upower)", rc, out, err)


# --- drivers / summary / peripherals -----------------------------------
def _driver_list():
    rc, out, err = _run(["lsmod"])
    modules = []
    if rc == 0:
        for line in out.splitlines()[1:]:
            m = re.match(r"(\S+)\s+\d+\s+(\d+)", line.strip())
            if m:
                modules.append(m.group(1))
    rc2, dkms_out, _e = _run(["dkms", "status"], timeout=30)
    dkms = [l.strip() for l in dkms_out.splitlines() if l.strip()] \
        if rc2 == 0 else []
    if not modules and not dkms:
        return _fail("driver list (lsmod)", rc, out, err)
    text = ""
    if modules:
        text += (f"🧩 Kernel modules loaded ({len(modules)}):\n"
                 + _items(modules))
    if dkms:
        text += ("\n" if text else "") + \
            f"🧩 DKMS modules ({len(dkms)}):\n" + _items(dkms)
    return _cap(text)


def _hw_summary():
    parts = []
    model = _cpu_model()
    count = len(re.findall(r"^processor\s*:", _reader("/proc/cpuinfo")
                           or "", re.M))
    if model:
        parts.append("CPU: " + model
                     + (f" ({count} threads)" if count else ""))
    info = _meminfo()
    if info.get("MemTotal"):
        parts.append(f"RAM: {info['MemTotal'] / 1048576:.1f} GiB")
    product = _read(f"{_DMI}/product_name")
    vendor = _read(f"{_DMI}/sys_vendor")
    if product or vendor:
        parts.append("Machine: " + " ".join(
            p for p in (vendor, product) if p))
    lines, _f = _lspci_lines()
    if lines:
        gpus = [_pci_short(l) for l in lines
                if re.search(r"VGA compatible|3D controller", l)]
        if gpus:
            parts.append("GPU: " + "; ".join(gpus))
    rc, out, _e = _run(["lsblk", "-d", "-n", "-o", "NAME,SIZE,TYPE"])
    if rc == 0:
        disks = [f"{m.group(1)} {m.group(2)}" for m in
                 (re.match(r"(\S+)\s+(\S+)\s+disk", l)
                  for l in out.splitlines()) if m]
        if disks:
            parts.append("Storage: " + ", ".join(disks))
    bats = [r for r in _power_supplies() if r[1] == "Battery"]
    if bats and bats[0][2]:
        parts.append(f"Battery: {bats[0][2]}%")
    if not parts:
        return ("SKIP: hardware summary not available on this system "
                "(/proc, DMI sysfs, lspci and lsblk all gave nothing)")
    return _cap("🧩 Hardware summary — " + "; ".join(parts))


def _peripherals():
    sections = []
    devs, _f = _usb_devices()
    if devs:
        sections.append(f"USB ({len(devs)}): " + "; ".join(devs[:8]))
    cams = _camera_names()
    if cams:
        sections.append("Cameras: " + "; ".join(cams))
    names = _input_names()
    if names:
        sections.append(f"Input ({len(names)}): "
                        + "; ".join(names[:8]))
    if not sections:
        return ("SKIP: peripherals not available on this system "
                "(lsusb, camera sysfs and input devices all empty)")
    return _cap("🔌 Peripherals — " + " | ".join(sections))


# --- dispatch ----------------------------------------------------------
_DISPATCH = {
    "hw_summary": _hw_summary, "cpu_info": _cpu_info,
    "gpu_info": _gpu_info, "ram_info": _ram_info,
    "board_info": _board_info, "firmware_info": _firmware_info,
    "pci_list": _pci_list, "usb_list": _usb_list,
    "storage_list": _storage_list, "audio_hw": _audio_hw,
    "camera_list": _camera_list, "mic_list": _mic_list,
    "display_hw": _display_hw, "input_hw": _input_hw,
    "fingerprint_status": _fingerprint_status,
    "battery_info": _battery_info, "thermal_info": _thermal_info,
    "sensors_info": _sensors_info, "driver_list": _driver_list,
    "firmware_updates": _firmware_updates,
    "power_devices": _power_devices, "peripherals": _peripherals,
}


def action(action, target="", text="") -> str:
    a = str(action or "").strip().lower()
    fn = _DISPATCH.get(a)
    if fn is None:
        return (f"ERROR: unknown hardware action {a!r}. Use: "
                + "/".join(ACTIONS))
    # Inventory needs no target; caller text never reaches a command.
    return fn()
