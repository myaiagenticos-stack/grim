"""Grim installer + IPC hands 💿🔌 ISO/USB/bootloader inspection,
bootable-USB creation (guarded), D-Bus and portal introspection.

One entry point: action(action, target="", text="") -> str.

Contract (same spirit as hands/system_api.py):
- READ_ONLY actions never mutate. bootable_create ALWAYS needs
  confirmation (CONFIRM_ACTIONS) -- needs_confirm(action).
- Absent tool/service: read-only -> "SKIP: ... not available ...",
  bootable_create -> "ERROR: ...". Never a fake success.
- bootable_create refuses anything that is not a removable whole
  disk (lsblk-verified: type=disk, RM or USB transport, no system
  mountpoints on the disk or its children). Writing goes through
  the root-owned grim-helper 'bootable-create' verb IF it exists;
  otherwise Grim returns an ERROR with the exact manual dd command
  for the user to run -- it never runs dd itself, never asks for
  or handles a password.
- Every command is an argv list, no shell. ISO paths must live in
  home or removable-media mounts; device and D-Bus names are
  strict-regex validated before anything runs.
- Outputs capped at 1200 chars. _runner(cmd, timeout) -> (rc,out,err)
  is module-level and patchable for tests.
"""
import hashlib
import json
import os
import re
import shlex
import subprocess
from pathlib import Path

ACTIONS = (
    "iso_info", "iso_verify", "usb_list", "bootable_create",
    "partition_list", "bootloader_info", "external_os_list",
    "dbus_services", "dbus_introspect", "portal_info", "ipc_status",
)

READ_ONLY = frozenset({
    "iso_info", "iso_verify", "usb_list", "partition_list",
    "bootloader_info", "external_os_list", "dbus_services",
    "dbus_introspect", "portal_info", "ipc_status",
})

# bootable_create erases the target disk: ALWAYS confirm.
CONFIRM_ACTIONS = frozenset({"bootable_create"})

HELPER_PATH = "/usr/local/bin/grim-helper"
_MAX_LEN = 1200
_MAX_ITEMS = 20
_SYSTEM_MOUNTS = {"/", "/boot", "/boot/efi", "/home", "/usr", "/var",
                  "/etc", "[SWAP]"}


def needs_confirm(action) -> bool:
    """True if the caller must get user confirmation first."""
    return str(action or "").strip().lower() in CONFIRM_ACTIONS


# --- injectable runner -------------------------------------------------
def _default_runner(cmd, timeout):
    env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")}
    try:
        r = subprocess.run(list(cmd), capture_output=True, text=True,
                           timeout=timeout, env=env,
                           stdin=subprocess.DEVNULL)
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


# --- helpers -----------------------------------------------------------
def _cap(s, limit=_MAX_LEN):
    s = (s or "").strip()
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


_ABSENT = re.compile(
    r"command not found|no such file or directory|namehasnoowner|"
    r"serviceunknown|not activatable|failed to connect|"
    r"connection refused|the name .* was not provided|"
    r"unable to connect to server|is the server running|"
    r"efi variables are not supported",
    re.I)


def _is_absent(rc, out, err):
    return rc == 127 or bool(_ABSENT.search(f"{out}\n{err}"))


def _fail(label, rc, out, err, read_only):
    detail = _cap((err or out or "").strip().splitlines()[0]
                  if (err or out or "").strip() else f"exit {rc}", 300)
    if _is_absent(rc, out, err):
        if read_only:
            return f"SKIP: {label} not available on this system ({detail})"
        return f"ERROR: {label} not available on this system ({detail})"
    return f"ERROR: {label} failed (exit {rc}): {detail}"


def _items(lines, total=None):
    lines = list(lines)
    total = len(lines) if total is None else total
    body = "\n".join(lines[:_MAX_ITEMS])
    if total > _MAX_ITEMS:
        body += f"\n… and {total - _MAX_ITEMS} more"
    return body


def _bad(kind, target):
    return f"ERROR: invalid {kind} target {target!r} (rejected, nothing run)"


def _home():
    return Path(os.path.expanduser("~"))


def _human(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


# --- ISO -----------------------------------------------------------------
def _iso_path(target, must_exist=True):
    """Resolved ISO Path under home or a removable-media mount,
    else None. Symlinks rejected (the real file must be named)."""
    raw = str(target or "").strip()
    if not raw or "\n" in raw or "\x00" in raw \
            or not raw.lower().endswith(".iso"):
        return None
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        p = _home() / p
    if p.is_symlink():
        return None
    try:
        resolved = p.resolve()
    except OSError:
        return None
    home = _home().resolve()
    allowed = [home, Path("/media"), Path("/mnt"),
               Path("/run/media")]
    if not any(root == resolved or root in resolved.parents
               for root in allowed):
        return None
    if must_exist and not resolved.is_file():
        return None
    return resolved


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _iso_info(target):
    iso = _iso_path(target)
    if iso is None:
        return _bad("ISO path (existing .iso in home or /media)",
                    target)
    size = iso.stat().st_size
    parts = [f"💿 ISO: {iso}", f"size {_human(size)}"]
    rc, out, err = _run(["file", "-b", str(iso)], timeout=30)
    if rc == 0 and out.strip():
        parts.append("type: " + _cap(out.strip(), 200))
    else:
        parts.append("type: unknown (file tool unavailable)")
    return _cap("; ".join(parts))


_SHA256 = re.compile(r"[0-9a-fA-F]{64}")


def _iso_verify(target, text):
    iso = _iso_path(target)
    if iso is None:
        return _bad("ISO path (existing .iso in home or /media)",
                    target)
    expected = str(text or "").strip().lower()
    if not _SHA256.fullmatch(expected):
        return _bad("expected sha256 (64 hex chars)", text)
    try:
        actual = _sha256_file(iso)
    except OSError as e:
        return f"ERROR: cannot read ISO for hashing: {e}"
    if actual == expected:
        return (f"✅ ISO verified: sha256 matches for {iso.name} "
                f"({actual[:16]}…)")
    return (f"❌ ISO MISMATCH: {iso.name} sha256 is {actual}, "
            f"expected {expected}. Do not use this image.")


# --- lsblk -----------------------------------------------------------------
_LSBLK_COLS = "NAME,PATH,SIZE,TYPE,RM,TRAN,MODEL,FSTYPE,MOUNTPOINTS"


def _lsblk(device=None):
    """(blockdevices_list, error_str_or_None) via lsblk -b -J."""
    cmd = ["lsblk", "-b", "-J", "-o", _LSBLK_COLS]
    if device:
        cmd.append(device)
    rc, out, err = _run(cmd, timeout=30)
    if rc != 0:
        return None, _fail("lsblk", rc, out, err, read_only=True)
    try:
        data = json.loads(out)
    except ValueError:
        return None, "ERROR: lsblk returned unparseable output"
    return data.get("blockdevices", []), None


def _flatten(devices):
    rows = []
    for dev in devices or []:
        rows.append(dev)
        rows.extend(_flatten(dev.get("children")))
    return rows


def _mountpoints(dev):
    points = dev.get("mountpoints") or []
    if isinstance(points, str):
        points = [points]
    single = dev.get("mountpoint")
    if single:
        points = list(points) + [single]
    return [p for p in points if p]


def _is_removable(dev):
    rm = dev.get("rm")
    return rm in (True, 1, "1") \
        or str(dev.get("tran") or "").lower() == "usb"


def _usb_list():
    devices, err = _lsblk()
    if err:
        return err
    rows = []
    for dev in devices:
        if dev.get("type") == "disk" and _is_removable(dev):
            model = (dev.get("model") or "").strip()
            rows.append(f"{dev.get('path') or '/dev/' + dev['name']} "
                        f"— {_human(dev.get('size') or 0)}"
                        + (f", {model}" if model else "")
                        + f" ({dev.get('tran') or 'removable'})")
    if not rows:
        return "💽 USB/removable disks: none detected."
    return _cap(f"💽 USB/removable disks ({len(rows)}):\n"
                + _items(rows))


def _partition_list():
    devices, err = _lsblk()
    if err:
        return err
    rows = []
    for dev in _flatten(devices):
        if dev.get("type") not in ("disk", "part"):
            continue
        mounts = _mountpoints(dev)
        rows.append(
            f"{dev.get('path') or '/dev/' + dev['name']} "
            f"{dev.get('type')} {_human(dev.get('size') or 0)}"
            + (f" {dev['fstype']}" if dev.get("fstype") else "")
            + (" [removable]" if _is_removable(dev) else "")
            + (f" mounted at {', '.join(mounts)}" if mounts else ""))
    if not rows:
        return "💽 Partitions: none reported by lsblk."
    return _cap(f"💽 Disks/partitions ({len(rows)}):\n" + _items(rows))


# --- bootable USB ------------------------------------------------------------
_WHOLE_DISK = re.compile(
    r"/dev/(?:sd[a-z]+|hd[a-z]+|vd[a-z]+|xvd[a-z]+|"
    r"nvme[0-9]+n[0-9]+|mmcblk[0-9]+)")


def _read_prefix(path, count=1024 * 1024):
    """First bytes of a file/device; patchable in tests."""
    with open(path, "rb") as fh:
        return fh.read(count)


def _manual_dd(iso, device):
    return ("sudo dd if=" + shlex.quote(str(iso))
            + " of=" + shlex.quote(device)
            + " bs=4M status=progress oflag=sync")


def _bootable_create(target, text):
    """target=ISO path, text=/dev/sdX whole disk. CONFIRM always
    (caller gate). Refuses system/non-removable/mounted disks."""
    iso = _iso_path(target)
    if iso is None:
        return _bad("ISO path (existing .iso in home or /media)",
                    target)
    device = str(text or "").strip()
    if not _WHOLE_DISK.fullmatch(device):
        return _bad("target device (whole disk like /dev/sdb, "
                    "not a partition)", text)
    devices, err = _lsblk(device)
    if err:
        # lsblk unavailable/failing: cannot prove the disk is safe.
        return ("ERROR: cannot verify the target disk with lsblk, "
                "refusing to write blind. " + err)
    matches = [d for d in devices
               if (d.get("path") or "/dev/" + d.get("name", ""))
               == device]
    if not matches:
        return (f"ERROR: {device} not found by lsblk -- refusing "
                "(plug in the USB stick and check usb_list)")
    dev = matches[0]
    if dev.get("type") != "disk":
        return (f"ERROR: {device} is type {dev.get('type')!r}, not "
                "a whole disk -- refused, nothing written")
    mounts = [m for d in _flatten([dev]) for m in _mountpoints(d)]
    system = [m for m in mounts if m in _SYSTEM_MOUNTS]
    if system:
        return (f"ERROR: {device} carries system mount(s) "
                f"{', '.join(system)} -- this looks like the system "
                "disk; refused, nothing written")
    if not _is_removable(dev):
        return (f"ERROR: {device} is not removable/USB according to "
                "lsblk -- refused, nothing written (Grim only "
                "writes removable disks)")
    iso_size = iso.stat().st_size
    dev_size = dev.get("size") or 0
    if dev_size and iso_size > dev_size:
        return (f"ERROR: ISO ({_human(iso_size)}) is larger than "
                f"{device} ({_human(dev_size)}) -- refused")
    if mounts:
        return (f"ERROR: {device} is mounted at "
                f"{', '.join(mounts)} -- unmount it first "
                "(udisks_unmount), then retry; nothing written")
    manual = _manual_dd(iso, device)
    # Privileged write ONLY via the root-owned allowlisted helper.
    if not os.access(HELPER_PATH, os.X_OK):
        return _cap(
            f"ERROR: grim-helper not installed, so Grim cannot "
            f"write {device} itself. Verified target: removable "
            f"disk {_human(dev_size)}, ISO {_human(iso_size)}. "
            f"Run manually (ERASES {device}): {manual}")
    rc, out, err_out = _run(
        ["sudo", "-n", HELPER_PATH, "bootable-create",
         str(iso), device], timeout=1800)
    if rc != 0:
        detail = (err_out or out).strip().splitlines()
        return _cap(
            f"ERROR: grim-helper cannot write bootable USBs "
            f"({detail[0] if detail else 'exit ' + str(rc)}). "
            f"Verified target: removable disk {_human(dev_size)}, "
            f"ISO {_human(iso_size)}. Run manually (ERASES "
            f"{device}): {manual}")
    # Verify: first MiB of the device must match the ISO header.
    try:
        iso_head = _read_prefix(str(iso))
        dev_head = _read_prefix(device, len(iso_head))
    except OSError as e:
        return _cap(
            f"💿 Bootable USB written to {device} per grim-helper, "
            f"but Grim could not read it back to verify ({e}). "
            "Check the stick before relying on it.")
    if dev_head != iso_head:
        return (f"ERROR: write to {device} did NOT verify -- device "
                "header does not match the ISO. Do not boot from it.")
    return _cap(f"💿 Bootable USB created on {device} from "
                f"{iso.name} (verified: header matches ISO).")


# --- bootloader / external OS ------------------------------------------------
def _bootloader_info():
    uefi = Path("/sys/firmware/efi").is_dir()
    parts = [f"firmware mode: {'UEFI' if uefi else 'BIOS/legacy'}"]
    rc, out, err = _run(["efibootmgr", "-v"], timeout=30)
    if rc == 0 and out.strip():
        current = re.search(r"BootCurrent:\s*(\w+)", out)
        order = re.search(r"BootOrder:\s*([\w,]+)", out)
        entries = re.findall(r"Boot([0-9A-Fa-f]{4})\*?\s+(\S[^(\n]*)",
                             out)
        if current:
            parts.append(f"boot current: {current.group(1)}")
        if order:
            parts.append(f"boot order: {order.group(1)}")
        if entries:
            parts.append("entries: " + ", ".join(
                f"{num} {name.strip()}" for num, name in entries[:6]))
    elif uefi:
        parts.append("efibootmgr entries unavailable "
                     f"({_cap((err or out).strip(), 100)})")
    grub_cfg = Path("/boot/grub/grub.cfg")
    parts.append("GRUB config: "
                 + ("present" if grub_cfg.is_file()
                    else "not found at /boot/grub/grub.cfg"))
    return _cap("🥾 Bootloader — " + "; ".join(parts))


def _external_os_list():
    rc, out, err = _run(["os-prober"], timeout=120)
    found = []
    if rc == 0:
        for line in out.splitlines():
            fields = line.split(":")
            if len(fields) >= 4 and fields[0].startswith("/dev/"):
                found.append(f"{fields[1]} on {fields[0]} "
                             f"({fields[3]})")
    if found:
        return _cap(f"🥾 Other operating systems ({len(found)}):\n"
                    + _items(found))
    # os-prober absent/empty (often needs root): report partition
    # candidates honestly, not as confirmed OS installs.
    devices, ls_err = _lsblk()
    if ls_err:
        if rc != 0 and _is_absent(rc, out, err):
            return _fail("os-prober", rc, out, err, read_only=True)
        return ls_err
    candidates = []
    for dev in _flatten(devices):
        mounts = _mountpoints(dev)
        if dev.get("type") == "part" and dev.get("fstype") \
                and not any(m in _SYSTEM_MOUNTS for m in mounts) \
                and dev["fstype"] not in ("swap", "vfat"):
            candidates.append(
                f"{dev.get('path') or '/dev/' + dev['name']} "
                f"{dev['fstype']} {_human(dev.get('size') or 0)}")
    if not candidates:
        return ("🥾 Other operating systems: none detected "
                "(os-prober found nothing; no candidate partitions).")
    return _cap("🥾 Other operating systems: os-prober confirmed "
                "none; unmounted non-system partitions that could "
                f"hold another OS ({len(candidates)}):\n"
                + _items(candidates))


# --- D-Bus / portal / IPC -------------------------------------------------------
_DBUS_NAME = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
_DBUS_PATH = re.compile(r"/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]*")


def _valid_dbus_name(name):
    return bool(_DBUS_NAME.fullmatch(name or "")) \
        and len(name) <= 255 \
        and not any(part[0].isdigit() for part in name.split("."))


def _dbus_list_names(bus):
    rc, out, err = _run(
        ["gdbus", "call", bus, "--dest", "org.freedesktop.DBus",
         "--object-path", "/org/freedesktop/DBus", "--method",
         "org.freedesktop.DBus.ListNames"], timeout=20)
    if rc != 0:
        return None, (rc, out, err)
    names = [n for n in re.findall(r"'([^']+)'", out)
             if not n.startswith(":")]
    return names, (rc, out, err)


def _dbus_services(target):
    bus_name = str(target or "").strip().lower() or "session"
    if bus_name not in ("session", "system"):
        return _bad("bus (session|system)", target)
    names, err = _dbus_list_names("--" + bus_name)
    if names is None:
        return _fail(f"D-Bus {bus_name} bus (gdbus)", *err,
                     read_only=True)
    return _cap(f"🔌 D-Bus {bus_name} services ({len(names)}):\n"
                + _items(sorted(names)))


def _dbus_introspect(target, text):
    """target=service name; text='' | '/object/path' |
    'system' | 'system /object/path'."""
    service = str(target or "").strip()
    if not _valid_dbus_name(service):
        return _bad("D-Bus service name (e.g. org.freedesktop.DBus)",
                    target)
    bus, path = "--session", "/"
    rest = str(text or "").strip()
    if rest == "system" or rest.startswith("system "):
        bus = "--system"
        rest = rest[len("system"):].strip()
    if rest:
        if not _DBUS_PATH.fullmatch(rest):
            return _bad("D-Bus object path", text)
        path = rest
    rc, out, err = _run(
        ["gdbus", "introspect", bus, "--dest", service,
         "--object-path", path], timeout=20)
    if rc != 0:
        return _fail(f"D-Bus introspect {service}", rc, out, err,
                     read_only=True)
    interfaces = []
    for name in re.findall(r"interface\s+([\w.]+)\s*\{", out):
        if name not in interfaces:
            interfaces.append(name)
    if not interfaces:
        return _cap(f"🔌 {service} {path}: no interfaces reported.")
    return _cap(f"🔌 {service} {path} interfaces "
                f"({len(interfaces)}):\n" + _items(interfaces))


_PORTAL_DEST = "org.freedesktop.portal.Desktop"
_PORTAL_PATH = "/org/freedesktop/portal/desktop"


def _portal_info():
    rc, out, err = _run(
        ["gdbus", "introspect", "--session", "--dest", _PORTAL_DEST,
         "--object-path", _PORTAL_PATH], timeout=20)
    if rc != 0:
        return _fail("xdg-desktop-portal", rc, out, err,
                     read_only=True)
    interfaces = []
    for name in re.findall(r"interface\s+(org\.freedesktop\.portal"
                           r"\.[\w.]+)\s*\{", out):
        short = name.rsplit(".", 1)[-1]
        if short not in interfaces:
            interfaces.append(short)
    if not interfaces:
        return ("🔌 xdg-desktop-portal reachable but reports no "
                "portal interfaces.")
    return _cap(f"🔌 xdg-desktop-portal interfaces "
                f"({len(interfaces)}): " + ", ".join(interfaces))


def _ipc_status():
    lines = []
    for bus_name in ("session", "system"):
        names, err = _dbus_list_names("--" + bus_name)
        if names is None:
            detail = _cap((err[2] or err[1]).strip().splitlines()[0]
                          if (err[2] or err[1]).strip() else "error",
                          100)
            lines.append(f"🔌 D-Bus {bus_name}: unavailable "
                         f"({detail})")
        else:
            lines.append(f"🔌 D-Bus {bus_name}: reachable, "
                         f"{len(names)} named services")
    portal = _portal_info()
    lines.append(portal if not portal.startswith("SKIP:")
                 else "🔌 xdg-desktop-portal: not available")
    session_type = os.environ.get("XDG_SESSION_TYPE") or "unknown"
    display = os.environ.get("DISPLAY") or "-"
    wayland = os.environ.get("WAYLAND_DISPLAY") or "-"
    lines.append(f"🖥️ session type: {session_type}; "
                 f"DISPLAY={display}; WAYLAND_DISPLAY={wayland}; "
                 "session bus address: "
                 + ("set" if os.environ.get("DBUS_SESSION_BUS_ADDRESS")
                    else "unset"))
    return _cap("\n".join(lines))


# --- dispatch ----------------------------------------------------------
def action(action, target="", text="") -> str:
    a = str(action or "").strip().lower()
    t = str(target or "").strip()
    if a == "iso_info":
        return _iso_info(t)
    if a == "iso_verify":
        return _iso_verify(t, text)
    if a == "usb_list":
        return _usb_list()
    if a == "bootable_create":
        return _bootable_create(t, text)
    if a == "partition_list":
        return _partition_list()
    if a == "bootloader_info":
        return _bootloader_info()
    if a == "external_os_list":
        return _external_os_list()
    if a == "dbus_services":
        return _dbus_services(t)
    if a == "dbus_introspect":
        return _dbus_introspect(t, text)
    if a == "portal_info":
        return _portal_info()
    if a == "ipc_status":
        return _ipc_status()
    return (f"ERROR: unknown installer_ipc action {a!r}. Use: "
            + "/".join(ACTIONS))
