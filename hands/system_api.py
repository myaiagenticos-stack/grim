"""Grim system API hands 🖥️🔌 Deep Linux service control, text-only.

One entry point: action(action, target="", text="") -> str.
Covers xdg-desktop-portal, UDisks2, fwupd, CUPS, colord,
AccountsService, Mutter, xinput, fprintd, apt, ModemManager,
GeoClue2, systemd and the journal via gdbus / native CLIs.

Contract (same spirit as system_hands):
- READ_ONLY actions never mutate; CONFIRM_ACTIONS are destructive
  or hard to undo and the caller (Grim's single permission gate)
  must confirm first -- needs_confirm(action) says which.
- Absent service/tool is graceful: read-only -> "SKIP: ... not
  available ...", destructive -> "ERROR: ... not available ...".
  Never a fake success.
- Every command is an argv list, no shell. Targets are validated
  by strict regex (device / printer / unit / package / job /
  xinput names) BEFORE any command runs; injection is rejected.
- Outputs are parsed to a short human summary, length-capped.
- Destructive actions verify where feasible (unmount/eject state,
  cancelled job gone, default printer read back, accel speed and
  device-enabled read back).
- _runner(cmd, timeout) -> (rc, out, err) is module-level and
  patchable for tests; the default is subprocess, list-only,
  timeout, DISPLAY env.
"""
import difflib
import getpass
import os
import re
import subprocess

ACTIONS = (
    "portal_screenshot", "portal_notify", "portal_settings",
    "portal_file_chooser",
    "udisks_list", "udisks_mount", "udisks_unmount", "udisks_eject",
    "udisks_smart",
    "fwupd_list", "fwupd_updates", "fwupd_install",
    "cups_list", "cups_jobs", "cups_cancel", "cups_default",
    "colord_list", "account_info",
    "mutter_display", "mutter_workspaces",
    "xinput_list", "xinput_disable", "xinput_enable", "pointer_speed",
    "fprintd_status", "fprintd_verify",
    "package_updates", "package_held", "package_install",
    "package_remove", "package_count", "package_search_installed",
    "package_search", "package_info",
    "open_menu",
    "modem_status", "geoclue_status",
    "systemd_failed", "systemd_timers", "service_restart",
    "journal_errors",
)

READ_ONLY = frozenset({
    "portal_settings", "portal_file_chooser",
    "udisks_list", "udisks_smart",
    "fwupd_list", "fwupd_updates",
    "cups_list", "cups_jobs",
    "colord_list", "account_info",
    "mutter_display", "mutter_workspaces",
    "xinput_list", "fprintd_status",
    "package_updates", "package_held", "package_count",
    "package_search_installed", "package_search", "package_info",
    "modem_status", "geoclue_status",
    "systemd_failed", "systemd_timers", "journal_errors",
})

# Caller must confirm (Grim gate) before running these.
CONFIRM_ACTIONS = frozenset({
    "udisks_unmount", "udisks_eject", "fwupd_install",
    "xinput_disable", "package_install", "package_remove",
    "service_restart",
})

HELPER_PATH = "/usr/local/bin/grim-helper"
_MAX_LEN = 1200
_MAX_ITEMS = 20


_ALIASES = {
    "install_package": "package_install",
    "uninstall_package": "package_remove",
    "remove_package": "package_remove",
    "search_package": "package_search",
    "package_search_available": "package_search",
    "find_package": "package_search",
}


def _canon(action) -> str:
    a = str(action or "").strip().lower().replace("-", "_") \
        .replace(" ", "_")
    return _ALIASES.get(a, a)


def needs_confirm(action) -> bool:
    """True if the caller must get user confirmation first."""
    return _canon(action) in CONFIRM_ACTIONS


# --- injectable runner -------------------------------------------------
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


# --- helpers -----------------------------------------------------------
def _cap(s, limit=_MAX_LEN):
    s = (s or "").strip()
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


_ABSENT = re.compile(
    r"command not found|no such file or directory|namehasnoowner|"
    r"serviceunknown|not activatable|no such interface|"
    r"failed to connect|connection refused|the name .* was not "
    r"provided|unknown interface|object does not exist|"
    r"no such object path|not supported|no devices? (were )?found|"
    r"no modems? (were )?found|cannot find any device|"
    r"unable to connect to server|is the server running",
    re.I)


def _is_absent(rc, out, err):
    return rc == 127 or bool(_ABSENT.search(f"{out}\n{err}"))


def _fail(label, rc, out, err, read_only):
    """Absent service: SKIP for read-only, ERROR for destructive.
    Any other failure: ERROR with the tool's own message."""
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


# --- target validation (no injection, ever) ----------------------------
_DEVICE = re.compile(
    r"(?:/dev/)?(?:sd[a-z]+[0-9]*|hd[a-z]+[0-9]*|vd[a-z]+[0-9]*|"
    r"xvd[a-z]+[0-9]*|nvme[0-9]+n[0-9]+(?:p[0-9]+)?|"
    r"mmcblk[0-9]+(?:p[0-9]+)?|sr[0-9]+|loop[0-9]+(?:p[0-9]+)?)")


def _device(target):
    """'/dev/sdb1' / 'sdb1' -> '/dev/sdb1', else None."""
    t = str(target or "").strip()
    if not _DEVICE.fullmatch(t):
        return None
    return t if t.startswith("/dev/") else "/dev/" + t


_PRINTER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}")
_JOB = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}-)?[0-9]{1,9}")
_PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.\-]{0,80}")
_UNIT = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9_.@:\\\-]{0,127}"
    r"(?:\.(?:service|socket|timer|mount|target|path|slice|scope))?")
_XINPUT = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.\-()]{0,80}")
_USERNAME = re.compile(r"[a-z_][a-z0-9_\-]{0,31}")
_FW_DEVICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-]{7,63}")


def _bad(kind, target):
    return f"ERROR: invalid {kind} target {target!r} (rejected, nothing run)"


def _username():
    name = os.environ.get("USER") or ""
    if not _USERNAME.fullmatch(name):
        try:
            name = getpass.getuser()
        except Exception:
            name = ""
    return name if _USERNAME.fullmatch(name or "") else ""


def _gdbus(bus, dest, path, method, *args, timeout=15):
    return _run(["gdbus", "call", bus, "--dest", dest,
                 "--object-path", path, "--method", method, *args],
                timeout=timeout)


_PORTAL_DEST = "org.freedesktop.portal.Desktop"
_PORTAL_PATH = "/org/freedesktop/portal/desktop"


def _gvariant_str(s):
    """Escape a string for a GVariant text-format single-quoted str."""
    s = re.sub(r"[\x00-\x1f\x7f]", " ", str(s))[:500]
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


# --- portal ------------------------------------------------------------
def _portal_screenshot():
    rc, out, err = _gdbus("--session", _PORTAL_DEST, _PORTAL_PATH,
                          "org.freedesktop.portal.Screenshot.Screenshot",
                          "", "{'interactive': <false>}", timeout=30)
    if rc != 0:
        return _fail("screenshot portal", rc, out, err, read_only=False)
    handle = out.strip().strip("(),")
    return _cap("📸 Screenshot requested via xdg-desktop-portal"
                + (f" (request {handle})" if handle else "")
                + ". The portal may ask permission; the image URI "
                  "arrives on its async Response signal, so Grim "
                  "cannot confirm the saved path from here.")


def _portal_notify(text):
    body = str(text or "").strip()
    if not body:
        return "ERROR: portal_notify needs text to show"
    payload = ("{'title': <'Grim'>, 'body': <"
               + _gvariant_str(body) + ">}")
    rc, out, err = _gdbus(
        "--session", _PORTAL_DEST, _PORTAL_PATH,
        "org.freedesktop.portal.Notification.AddNotification",
        "grim", payload)
    if rc != 0:
        return _fail("notification portal", rc, out, err, read_only=False)
    return f"🔔 Notification sent via portal: {body[:120]}"


def _portal_settings():
    rc, out, err = _gdbus(
        "--session", _PORTAL_DEST, _PORTAL_PATH,
        "org.freedesktop.portal.Settings.ReadAll",
        "['org.freedesktop.appearance']")
    if rc != 0:
        return _fail("settings portal", rc, out, err, read_only=True)
    scheme = re.search(r"'color-scheme':\s*<uint32\s+(\d+)>", out)
    names = {"0": "no preference", "1": "prefer dark", "2": "prefer light"}
    accent = re.search(r"'accent-color':\s*<\(([\d.]+),\s*([\d.]+),"
                       r"\s*([\d.]+)\)>", out)
    parts = []
    if scheme:
        parts.append("color scheme: "
                     + names.get(scheme.group(1), scheme.group(1)))
    if accent:
        rgb = ", ".join(str(round(float(v) * 255))
                        for v in accent.groups())
        parts.append(f"accent color: rgb({rgb})")
    return "🎨 Portal appearance settings: " + (
        "; ".join(parts) if parts else _cap(out, 300) or "(empty)")


def _portal_file_chooser():
    # Availability only: opening the dialog is interactive and would
    # block waiting for the user, so never launch it from here.
    rc, out, err = _gdbus(
        "--session", _PORTAL_DEST, _PORTAL_PATH,
        "org.freedesktop.DBus.Properties.Get",
        "org.freedesktop.portal.FileChooser", "version")
    if rc != 0:
        return _fail("file-chooser portal", rc, out, err, read_only=True)
    ver = re.search(r"uint32\s+(\d+)", out)
    return ("🗂️ File-chooser portal available"
            + (f" (interface version {ver.group(1)})" if ver else "")
            + ". It is interactive (opens a picker dialog for the "
              "user), so Grim does not open it headlessly.")


# --- UDisks2 -----------------------------------------------------------
def _udisks_list():
    rc, out, err = _run(["udisksctl", "status"])
    if rc != 0:
        return _fail("UDisks2 (udisksctl)", rc, out, err, read_only=True)
    rows = []
    for line in out.splitlines():
        m = re.match(r"(.+?)\s{2,}\S+\s{2,}\S+\s{2,}(\S+)\s*$", line)
        if m and not line.startswith(("MODEL", "-")):
            rows.append(f"{m.group(2)} — {m.group(1).strip()}")
    if not rows:
        return "💽 UDisks2: no drives reported."
    return _cap(f"💽 Drives ({len(rows)}):\n" + _items(rows))


def _udisks_info(dev):
    return _run(["udisksctl", "info", "-b", dev])


def _mount_points(info_out):
    m = re.search(r"MountPoints:\s*(.*)", info_out or "")
    return m.group(1).strip() if m else ""


def _udisks_mount(target):
    dev = _device(target)
    if not dev:
        return _bad("device", target)
    rc, out, err = _run(["udisksctl", "mount", "-b", dev], timeout=60)
    if rc != 0:
        if "already mounted" in f"{out}{err}".lower():
            return _cap(f"💽 {dev} already mounted: "
                        f"{(out or err).strip()}")
        return _fail(f"UDisks2 mount {dev}", rc, out, err,
                     read_only=False)
    m = re.search(r"Mounted\s+\S+\s+at\s+(\S+)", out)
    return f"💽 Mounted {dev}" + (f" at {m.group(1)}" if m else "") + "."


def _udisks_unmount(target):
    dev = _device(target)
    if not dev:
        return _bad("device", target)
    rc, out, err = _run(["udisksctl", "unmount", "-b", dev], timeout=60)
    if rc != 0:
        if "not mounted" in f"{out}{err}".lower():
            return f"💽 {dev} was not mounted; nothing to unmount."
        return _fail(f"UDisks2 unmount {dev}", rc, out, err,
                     read_only=False)
    rc2, info, _ = _udisks_info(dev)  # verify: no mount points left
    if rc2 == 0 and _mount_points(info):
        return (f"ERROR: unmount of {dev} did not stick — still "
                f"mounted at {_mount_points(info)}")
    return f"💽 Unmounted {dev} (verified: no mount points)."


def _udisks_eject(target):
    dev = _device(target)
    if not dev:
        return _bad("device", target)
    # udisksctl has no 'eject'; power-off is the safe-remove/eject verb.
    rc, out, err = _run(["udisksctl", "power-off", "-b", dev],
                        timeout=60)
    if rc != 0:
        return _fail(f"UDisks2 eject {dev}", rc, out, err,
                     read_only=False)
    rc2, info, err2 = _udisks_info(dev)  # verify: device gone
    if rc2 == 0 and dev in info:
        return (f"💽 Eject/power-off sent for {dev}, but it is still "
                "visible to UDisks2 — check before unplugging.")
    return f"💽 Ejected {dev} (verified: device no longer present)."


def _udisks_smart(target):
    dev = _device(target)
    if not dev:
        return _bad("device", target)
    rc, out, err = _udisks_info(dev)
    if rc != 0:
        return _fail(f"UDisks2 SMART for {dev}", rc, out, err,
                     read_only=True)
    def field(name):
        m = re.search(rf"{name}:\s*(\S+)", out)
        return m.group(1) if m else None
    if field("SmartEnabled") in (None, "false"):
        return f"💽 SMART not enabled/available for {dev}."
    parts = [f"failing: {field('SmartFailing') or '?'}"]
    temp = field("SmartTemperature")
    if temp:
        try:  # UDisks2 reports Kelvin
            parts.append(f"temp: {float(temp) - 273.15:.0f}°C")
        except ValueError:
            parts.append(f"temp: {temp}")
    if field("SmartPowerOnSeconds"):
        hrs = int(float(field("SmartPowerOnSeconds"))) // 3600
        parts.append(f"power-on: {hrs} h")
    if field("SmartNumAttributesFailing"):
        parts.append("failing attributes: "
                     + field("SmartNumAttributesFailing"))
    if field("SmartNumBadSectors"):
        parts.append("bad sectors: " + field("SmartNumBadSectors"))
    health = "⚠️ FAILING" if field("SmartFailing") == "true" else "healthy"
    return _cap(f"💽 SMART {dev}: {health} ({'; '.join(parts)})")


# --- fwupd -------------------------------------------------------------
def _fwupd_parse(out):
    """Device names (+versions) from fwupdmgr tree output."""
    devices, current = [], None
    for line in out.splitlines():
        m = re.match(r"[│├└─\s]*[├└]─(.+?):\s*$", line)
        if m:
            current = {"name": m.group(1).strip()}
            devices.append(current)
            continue
        if current is not None:
            v = re.search(r"(?:Current version|New version):\s*(\S+)",
                          line)
            if v and "version" not in current:
                current["version"] = v.group(1)
    return [d["name"] + (f" ({d['version']})" if d.get("version")
                         else "") for d in devices]


def _fwupd_list():
    rc, out, err = _run(["fwupdmgr", "get-devices"], timeout=60)
    if rc != 0:
        return _fail("fwupd (fwupdmgr)", rc, out, err, read_only=True)
    devs = _fwupd_parse(out)
    if not devs:
        return "🔌 fwupd: no firmware-updatable devices reported."
    return _cap(f"🔌 Firmware devices ({len(devs)}):\n" + _items(devs))


def _fwupd_updates():
    rc, out, err = _run(["fwupdmgr", "get-updates"], timeout=120)
    text = f"{out}\n{err}"
    if re.search(r"no updates|no updatable|up to date", text, re.I):
        return "🔌 Firmware: no updates available (all up to date)."
    if rc != 0:
        return _fail("fwupd updates", rc, out, err, read_only=True)
    devs = _fwupd_parse(out)
    if not devs:
        return _cap("🔌 Firmware updates:\n" + _items(
            [l.strip() for l in out.splitlines() if l.strip()]))
    return _cap(f"🔌 Firmware updates available ({len(devs)}):\n"
                + _items(devs))


def _fwupd_install(target):
    dev = str(target or "").strip()
    if dev and not _FW_DEVICE.fullmatch(dev):
        return _bad("fwupd device id", target)
    cmd = ["fwupdmgr", "update", "-y"] + ([dev] if dev else [])
    rc, out, err = _run(cmd, timeout=900)
    text = f"{out}\n{err}"
    if re.search(r"no updates|no updatable|up to date", text, re.I):
        return "🔌 Firmware: nothing to install (already up to date)."
    if rc != 0:
        return _fail("fwupd install", rc, out, err, read_only=False)
    tail = [l.strip() for l in out.splitlines() if l.strip()][-3:]
    return _cap("🔌 Firmware update installed"
                + (f" for {dev}" if dev else "")
                + (". " + " ".join(tail) if tail else ".")
                + " A reboot may be required to apply it.")


# --- CUPS --------------------------------------------------------------
def _cups_list():
    rc, out, err = _run(["lpstat", "-p", "-d"])
    if re.search(r"no destinations|no printers", f"{out}{err}", re.I):
        return "🖨️ CUPS: no printers configured."
    if rc != 0:
        return _fail("CUPS (lpstat)", rc, out, err, read_only=True)
    printers = []
    for line in out.splitlines():
        m = re.match(r"printer\s+(\S+)\s+(.*)", line)
        if m:
            state = ("disabled" if "disabled" in m.group(2)
                     else "idle" if "idle" in m.group(2)
                     else "printing" if "printing" in m.group(2)
                     else m.group(2).strip())
            printers.append(f"{m.group(1)} — {state}")
    default = re.search(r"system default destination:\s*(\S+)", out)
    head = f"🖨️ Printers ({len(printers)})"
    if default:
        head += f", default: {default.group(1)}"
    return _cap(head + ":\n" + _items(printers)) if printers \
        else "🖨️ CUPS: no printers configured."


def _cups_jobs():
    rc, out, err = _run(["lpstat", "-o"])
    if rc != 0:
        return _fail("CUPS jobs (lpstat)", rc, out, err, read_only=True)
    jobs = []
    for line in out.splitlines():
        m = re.match(r"(\S+)\s+(\S+)\s+(\d+)\s+(.*)", line)
        if m:
            jobs.append(f"{m.group(1)} — user {m.group(2)}, "
                        f"{int(m.group(3)) // 1024} KB, "
                        f"{m.group(4).strip()}")
    if not jobs:
        return "🖨️ Print queue: empty, no jobs."
    return _cap(f"🖨️ Print jobs ({len(jobs)}):\n" + _items(jobs))


def _cups_cancel(target):
    job = str(target or "").strip()
    if not _JOB.fullmatch(job):
        return _bad("print job id", target)
    rc, out, err = _run(["cancel", job])
    if rc != 0:
        return _fail(f"CUPS cancel {job}", rc, out, err,
                     read_only=False)
    rc2, jobs, _ = _run(["lpstat", "-o"])  # verify: job gone
    if rc2 == 0 and re.search(rf"^{re.escape(job)}\s", jobs, re.M):
        return f"ERROR: cancel sent but job {job} is still in the queue."
    return f"🖨️ Print job {job} cancelled (verified: queue checked)."


def _cups_default(target):
    printer = str(target or "").strip()
    if not _PRINTER.fullmatch(printer):
        return _bad("printer name", target)
    rc, out, err = _run(["lpadmin", "-d", printer])
    if rc != 0:
        return _fail(f"CUPS set default {printer}", rc, out, err,
                     read_only=False)
    rc2, listing, _ = _run(["lpstat", "-d"])  # verify read-back
    m = re.search(r"system default destination:\s*(\S+)", listing)
    if rc2 == 0 and m and m.group(1) != printer:
        return (f"ERROR: default printer did not stick — wanted "
                f"{printer}, CUPS reports {m.group(1)}.")
    return f"🖨️ Default printer set to {printer} (verified)."


# --- colord / AccountsService / Mutter ---------------------------------
def _colord_list():
    rc, out, err = _run(["colormgr", "get-devices"])
    if rc != 0:
        return _fail("colord (colormgr)", rc, out, err, read_only=True)
    devices = []
    for block in re.split(r"\n\s*\n", out):
        model = re.search(r"Model:\s*(.+)", block)
        dev_id = re.search(r"Device ID:\s*(\S+)", block)
        if model or dev_id:
            devices.append((model.group(1).strip() if model
                            else dev_id.group(1)))
    if not devices:
        return "🎨 colord: no color devices reported."
    return _cap(f"🎨 Color devices ({len(devices)}):\n"
                + _items(devices))


def _account_info():
    user = _username()
    if not user:
        return "ERROR: cannot determine current username"
    rc, out, err = _gdbus("--system", "org.freedesktop.Accounts",
                          "/org/freedesktop/Accounts",
                          "org.freedesktop.Accounts.FindUserByName",
                          user)
    if rc != 0:
        return _fail("AccountsService", rc, out, err, read_only=True)
    m = re.search(r"objectpath\s+'([^']+)'", out)
    if not m or not re.fullmatch(r"/org/freedesktop/Accounts/User[0-9]+",
                                 m.group(1)):
        return f"ERROR: AccountsService returned no user path for {user}"
    rc, out, err = _gdbus("--system", "org.freedesktop.Accounts",
                          m.group(1),
                          "org.freedesktop.DBus.Properties.GetAll",
                          "org.freedesktop.Accounts.User")
    if rc != 0:
        return _fail("AccountsService user", rc, out, err,
                     read_only=True)
    def prop(name):
        mm = re.search(rf"'{name}':\s*<(?:'([^']*)'|(true|false|\d+))>",
                       out)
        return (mm.group(1) or mm.group(2)) if mm else None
    kind = {"0": "standard", "1": "administrator"}.get(
        prop("AccountType"), prop("AccountType") or "?")
    parts = [f"user: {prop('UserName') or user}",
             f"name: {prop('RealName') or '-'}",
             f"type: {kind}",
             f"locked: {prop('Locked') or '?'}",
             f"auto-login: {prop('AutomaticLogin') or '?'}"]
    return "👤 Account — " + "; ".join(parts)


def _mutter_display():
    rc, out, err = _gdbus("--session", "org.gnome.Mutter.DisplayConfig",
                          "/org/gnome/Mutter/DisplayConfig",
                          "org.gnome.Mutter.DisplayConfig.GetCurrentState",
                          timeout=20)
    if rc != 0:
        return _fail("Mutter DisplayConfig", rc, out, err,
                     read_only=True)
    connectors = []
    for name in re.findall(r"'((?:eDP|DP|HDMI|VGA|DVI|USB-C|Virtual)"
                           r"[^']*)'", out):
        if name not in connectors:
            connectors.append(name)
    modes = []
    for w, h, hz in re.findall(r"'(\d+)x(\d+)@([\d.]+)'", out):
        label = f"{w}x{h}@{float(hz):.0f}Hz"
        if label not in modes:
            modes.append(label)
    if not connectors and not modes:
        return _cap("🖥️ Mutter display state: " + out, 400)
    return _cap("🖥️ Displays: " + (", ".join(connectors) or "?")
                + ("; modes: " + ", ".join(modes[:6]) if modes else ""))


def _mutter_workspaces():
    rc, out, err = _gdbus(
        "--session", "org.gnome.Shell", "/org/gnome/Shell",
        "org.gnome.Shell.Eval",
        "global.workspace_manager.n_workspaces + '/' + "
        "(global.workspace_manager.get_active_workspace_index() + 1)")
    m = re.search(r"\(true,\s*'(\d+)/(\d+)'\)", out or "")
    if rc == 0 and m:
        return (f"🧩 Workspaces: {m.group(1)} "
                f"(active: {m.group(2)})")
    rc2, out2, err2 = _run(["wmctrl", "-d"])  # X11 fallback
    if rc2 == 0 and out2.strip():
        lines = [l for l in out2.splitlines() if l.strip()]
        active = next((i + 1 for i, l in enumerate(lines)
                       if re.match(r"\d+\s+\*", l)), None)
        return (f"🧩 Workspaces: {len(lines)}"
                + (f" (active: {active})" if active else "")
                + " [via wmctrl]")
    return _fail("Mutter/GNOME Shell workspaces", rc, out, err,
                 read_only=True)


# --- xinput ------------------------------------------------------------
def _xinput_list():
    rc, out, err = _run(["xinput", "list", "--short"])
    if rc != 0:
        return _fail("xinput", rc, out, err, read_only=True)
    devices = []
    for line in out.splitlines():
        m = re.search(r"[↳⎡⎣]\s*(.+?)\s+id=(\d+)\s+\[(.+?)\]", line)
        if m:
            devices.append(f"{m.group(1).strip()} (id {m.group(2)}, "
                           f"{m.group(3).strip()})")
    if not devices:
        return "🖱️ xinput: no input devices reported."
    return _cap(f"🖱️ Input devices ({len(devices)}):\n"
                + _items(devices))


def _xinput_device(target):
    t = str(target or "").strip()
    return t if _XINPUT.fullmatch(t) else None


def _xinput_enabled(dev):
    """True/False from list-props, None if unreadable."""
    rc, out, _ = _run(["xinput", "list-props", dev])
    m = re.search(r"Device Enabled \(\d+\):\s*([01])", out or "")
    return (m.group(1) == "1") if (rc == 0 and m) else None


def _xinput_set_enabled(target, enable):
    dev = _xinput_device(target)
    if not dev:
        return _bad("xinput device", target)
    verb = "enable" if enable else "disable"
    rc, out, err = _run(["xinput", verb, dev])
    if rc != 0:
        return _fail(f"xinput {verb} {dev}", rc, out, err,
                     read_only=False)
    state = _xinput_enabled(dev)  # verify read-back
    if state is not None and state != enable:
        return (f"ERROR: xinput {verb} {dev} did not stick — "
                f"Device Enabled is still {int(state)}.")
    return (f"🖱️ Input device {dev} {verb}d"
            + (" (verified)." if state is not None else "."))


def _pointer_speed(target, text):
    """target=device id/name; text='' -> get, text='0.5' -> set
    libinput Accel Speed (-1.0..1.0), read-back verified."""
    dev = _xinput_device(target)
    if not dev:
        return _bad("xinput device", target)
    value = str(text or "").strip()
    if value:
        try:
            speed = float(value)
        except ValueError:
            return _bad("pointer speed (number -1..1)", text)
        if not -1.0 <= speed <= 1.0:
            return _bad("pointer speed (number -1..1)", text)
        rc, out, err = _run(["xinput", "set-prop", dev,
                             "libinput Accel Speed", f"{speed:.3f}"])
        if rc != 0:
            return _fail(f"xinput set pointer speed {dev}", rc, out,
                         err, read_only=False)
    rc, out, err = _run(["xinput", "list-props", dev])
    if rc != 0:
        return _fail(f"xinput pointer speed {dev}", rc, out, err,
                     read_only=not value)
    m = re.search(r"libinput Accel Speed \(\d+\):\s*(-?[\d.]+)", out)
    if not m:
        return (f"SKIP: pointer speed not available for {dev} "
                "(no libinput Accel Speed property)")
    current = float(m.group(1))
    if value and abs(current - speed) > 0.01:
        return (f"ERROR: pointer speed for {dev} did not stick — "
                f"wanted {speed}, read back {current}.")
    return (f"🖱️ Pointer speed for {dev}: {current:g}"
            + (" (set, verified)" if value else "")
            + " [libinput Accel Speed, -1..1]")


# --- fprintd -----------------------------------------------------------
def _fprintd_status():
    user = _username()
    if not user:
        return "ERROR: cannot determine current username"
    rc, out, err = _run(["fprintd-list", user], timeout=30)
    text = f"{out}\n{err}"
    if re.search(r"no devices|no fingerprint", text, re.I):
        return ("SKIP: fingerprint reader (fprintd) not available "
                "on this system (no device)")
    if rc != 0:
        return _fail("fprintd", rc, out, err, read_only=True)
    fingers = re.findall(r"-\s*#\d+:\s*(\S+)", out)
    if re.search(r"no fingers enrolled|has no fingers", text, re.I) \
            or not fingers:
        return f"👆 Fingerprint: reader present, no fingers enrolled for {user}."
    return _cap(f"👆 Fingerprint: {len(fingers)} enrolled for {user} "
                f"({', '.join(fingers)}).")


def _fprintd_verify():
    # Interactive: blocks until a finger is presented (timeout 30s).
    rc, out, err = _run(["fprintd-verify"], timeout=30)
    text = f"{out}\n{err}"
    if re.search(r"verify-match|Verify result: verify-match", text):
        return "👆 Fingerprint verified: match."
    if re.search(r"verify-no-match", text):
        return "👆 Fingerprint verified: NO match."
    if re.search(r"no devices|no fingerprint|verify-disconnected",
                 text, re.I):
        return ("ERROR: fingerprint reader (fprintd) not available "
                "on this system (no device)")
    if rc == 124:
        return ("ERROR: fingerprint verify timed out after 30s "
                "(no finger presented?)")
    if rc != 0:
        return _fail("fprintd verify", rc, out, err, read_only=False)
    return _cap("👆 Fingerprint verify: " + (out.strip() or "done"))


# --- packages ----------------------------------------------------------
def _package_updates():
    rc, out, err = _run(["apt", "list", "--upgradable"], timeout=60)
    if rc != 0:
        # Structured fallback: simulated upgrade, parse Inst lines.
        rc2, out2, err2 = _run(["apt-get", "-s", "upgrade"],
                               timeout=60)
        if rc2 == 0:
            inst = [l.split()[1] for l in out2.splitlines()
                    if l.startswith("Inst ")
                    and len(l.split()) > 1]
            if not inst:
                return ("📦 Packages: everything up to date, no "
                        "updates pending (apt-get -s upgrade).")
            return _cap(f"📦 Package updates pending ({len(inst)}, "
                        "via apt-get -s upgrade):\n" + _items(inst))
        return _fail("apt upgradable list (apt/apt-get)", rc, out,
                     err, read_only=True)
    pkgs = []
    for line in out.splitlines():
        m = re.match(r"([^/\s]+)/\S+\s+(\S+)", line)
        if m and "Listing" not in line:
            pkgs.append(f"{m.group(1)} {m.group(2)}")
    if not pkgs:
        return "📦 Packages: everything up to date, no updates pending."
    return _cap(f"📦 Package updates pending ({len(pkgs)}):\n"
                + _items(pkgs))


def _package_held():
    rc, out, err = _run(["apt-mark", "showhold"], timeout=30)
    if rc != 0:
        rc2, out2, _e2 = _run(["dpkg", "--get-selections"],
                              timeout=60)
        if rc2 == 0:
            held = [l.split()[0] for l in out2.splitlines()
                    if l.split()[-1:] == ["hold"]]
            return ("📦 Held packages: none." if not held else
                    _cap(f"📦 Held packages ({len(held)}):\n"
                         + _items(held)))
        return _fail("apt-mark showhold (apt-mark/dpkg)", rc, out,
                     err, read_only=True)
    held = [l.strip() for l in out.splitlines() if l.strip()]
    if not held:
        return "📦 Held packages: none."
    return _cap(f"📦 Held packages ({len(held)}):\n" + _items(held))


def _parse_dpkg_query(out):
    """dpkg-query -W -f='${Package} ${Version} ${db:Status-Status}'
    lines -> [(name, version)] for status=installed only."""
    pkgs = []
    for line in (out or "").splitlines():
        f = line.split()
        if len(f) >= 3 and f[-1] == "installed" \
                and _PACKAGE.fullmatch(f[0].split(":")[0]):
            pkgs.append((f[0].split(":")[0], f[1]))
        elif len(f) == 2 and _PACKAGE.fullmatch(f[0].split(":")[0]):
            pkgs.append((f[0].split(":")[0], f[1]))
    return pkgs


def _parse_dpkg_list(out):
    """`dpkg -l` text -> [(name, version)] for 'ii' rows only."""
    pkgs = []
    for line in (out or "").splitlines():
        m = re.match(r"ii\s+([a-z0-9][a-z0-9+.\-]*)(?::\S+)?\s+(\S+)",
                     line)
        if m:
            pkgs.append((m.group(1), m.group(2)))
    return pkgs


def _installed_packages(pattern=None):
    """([(name, version)], source, error) — structured, no pipe.
    dpkg-query -W [pattern] first, `dpkg -l` fallback. error is a
    SKIP string when neither tool is available."""
    fmt = "${Package} ${Version} ${db:Status-Status}\\n"
    cmd = ["dpkg-query", "-W", f"-f={fmt}"]
    if pattern:
        cmd.append(pattern)
    rc, out, err = _run(cmd, timeout=60)
    if rc == 0:
        return _parse_dpkg_query(out), "dpkg-query -W", ""
    if pattern and rc == 1 and not _is_absent(rc, out, err):
        return [], "dpkg-query -W", ""  # pattern matched nothing
    rc2, out2, err2 = _run(["dpkg", "-l"], timeout=60)
    if rc2 == 0:
        pkgs = _parse_dpkg_list(out2)
        if pattern:
            core = pattern.strip("*").lower()
            pkgs = [(n, v) for n, v in pkgs if core in n]
        return pkgs, "dpkg -l", ""
    return [], "", _fail("installed package list (dpkg-query/dpkg)",
                         rc2, out2, err2, read_only=True)


def _package_count():
    """Installed-package count without a shell pipe (live bug:
    'dpkg -l | wc -l' was blocked, correctly — this is the
    structured replacement)."""
    pkgs, source, err = _installed_packages()
    if err:
        return err
    return _cap(f"📦 package_count: {len(pkgs)} installed packages "
                f"(source: {source}, status=installed, no pipe)")


def _pkg_key(name):
    return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())


def _package_candidates(query, pkgs, limit=8):
    """Fuzzy-rank installed packages for a spoken/typed variant:
    'nupo', 'nupo dashboard' and even 'nuboboot' must surface
    'nupo-dashboard'. -> [(score, name, version)] best first."""
    q = _pkg_key(query)
    if not q:
        return []
    scored = []
    for name, version in pkgs:
        key = _pkg_key(name)
        if key == q:
            score = 1.0
        elif key.startswith(q) or q.startswith(key):
            score = 0.9
        elif q in key or key in q:
            score = 0.85
        else:
            score = difflib.SequenceMatcher(None, q, key).ratio()
            # Spoken variants share a short prefix + most letters
            # ('nuboboot' vs 'nupodashboard' ratio is only ~0.38).
            if q[:2] == key[:2] and score >= 0.35:
                score = max(score, 0.55)
        if score >= 0.5:
            scored.append((score, name, version))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return scored[:limit]


def _package_search_installed(target):
    query = str(target or "").strip()
    if not query:
        # No name given: report the installed count (SKIP when
        # dpkg tools are absent) instead of a bare invalid error.
        pkgs, source, err = _installed_packages()
        if err:
            return err
        return _cap(f"📦 package_search_installed: give a package "
                    f"name to search ({len(pkgs)} installed "
                    f"packages via {source})")
    if len(query) > 80 \
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 +.\-_]*",
                                query):
        return _bad("package search text", target)
    core = re.sub(r"[^a-z0-9]", "", query.lower())
    # Fast path: dpkg-query -W pattern; fuzzy fallback over the
    # full installed list when the pattern finds nothing (spoken
    # variants like nuboboot match no literal pattern).
    pkgs, source, err = _installed_packages(f"*{core}*")
    if err:
        return err
    exact = [(n, v) for n, v in pkgs if n == query.lower()]
    if not pkgs:
        pkgs, source, err = _installed_packages()
        if err:
            return err
    cands = _package_candidates(query, pkgs)
    if exact:
        n, v = exact[0]
        return _cap(f"📦 package_search_installed: exact match "
                    f"{n} {v} is installed (source: {source})")
    if not cands:
        return _cap(f"📦 package_search_installed: no installed "
                    f"package matches {query!r} (searched via "
                    f"{source}; not installed under a similar name)")
    rows = [f"{n} {v}" for _s, n, v in cands]
    return _cap(f"📦 package_search_installed: {query!r} is not an "
                f"exact installed package; similar installed "
                f"packages: " + ", ".join(rows)
                + ". Ask Mirza which exact one he means.")


def _available_packages(query):
    """([(name, detail)], source, error) available (not just
    installed) packages matching a spoken variant, structured:
    apt-cache search --names-only -> apt search -> apt-cache
    pkgnames. error='' when a source answered (even with 0 rows)."""
    core = re.sub(r"[^a-z0-9]", "", str(query or "").lower())
    if not core:
        return [], "", "empty query"
    terms = [t for t in re.split(r"[^a-z0-9]+",
                                 str(query).lower()) if t]
    rc, out, err = _run(["apt-cache", "search", "--names-only",
                         core], timeout=60)
    if rc == 0:
        rows = []
        for line in out.splitlines():
            m = re.match(r"([a-z0-9][a-z0-9+.\-]*)\s+-\s+(.*)", line)
            if m:
                rows.append((m.group(1), m.group(2).strip()[:80]))
        if rows:
            return rows, "apt-cache search", ""
    rc2, out2, err2 = _run(["apt", "search", core], timeout=60)
    if rc2 == 0:
        rows = []
        for line in out2.splitlines():
            m = re.match(r"([a-z0-9][a-z0-9+.\-]*)/\S+\s+(\S+)",
                         line)
            if m:
                rows.append((m.group(1), m.group(2)))
        if rows:
            return rows, "apt search", ""
    # Prefix listing catches spoken truncations apt search misses.
    rc3, out3, err3 = _run(["apt-cache", "pkgnames",
                            terms[0][:4] if terms else core],
                           timeout=60)
    if rc3 == 0 and out3.strip():
        rows = [(n.strip(), "") for n in out3.splitlines()
                if _PACKAGE.fullmatch(n.strip())]
        if rows:
            return rows, "apt-cache pkgnames", ""
    if rc == 0 or rc2 == 0 or rc3 == 0:
        return [], "apt-cache/apt search", ""
    return [], "", _fail("available package search "
                         "(apt-cache/apt)", rc3, out3, err3,
                         read_only=True)


def _exact_candidate(query, cands):
    """The ONE exact candidate to act on, or None: key-equal name
    (spoken 'nupo dashboard' == nupo-dashboard), else a unique
    clear winner (score>=0.85 and no rival within 0.15)."""
    if not cands:
        return None
    q = _pkg_key(query)
    for _score, name, _v in cands:
        if _pkg_key(name) == q:
            return name
    top = cands[0]
    if top[0] >= 0.85 and (len(cands) == 1
                           or cands[1][0] <= top[0] - 0.15):
        return top[1]
    return None


def _package_search(target):
    """Fuzzy search installed + available; always names the exact
    candidate(s) so install/remove never guesses a variant."""
    query = str(target or "").strip()
    if not query:
        return ("SKIP: package search not available without a "
                "package name (give e.g. 'nupo dashboard')")
    if len(query) > 80 or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9 +.\-_]*", query):
        return _bad("package search text", target)
    lines = [f"📦 package_search {query!r}:"]
    inst, isrc, ierr = _installed_packages()
    icands = [] if ierr else _package_candidates(query, inst)
    exact_inst = [n for n, _v in inst if n == query.lower()]
    if exact_inst:
        lines.append(f"installed=yes exact_candidate={exact_inst[0]}")
    elif icands:
        lines.append("installed=similar candidates="
                     + ",".join(n for _s, n, _v in icands))
    elif not ierr:
        lines.append("installed=no")
    avail, asrc, aerr = _available_packages(query)
    if aerr:
        lines.append(f"available=unknown ({aerr})")
    else:
        acands = _package_candidates(query, avail)
        exact = _exact_candidate(query, acands) or (
            query.lower() if any(n == query.lower()
                                 for n, _d in avail) else None)
        if exact:
            lines.append(f"available=yes exact_candidate={exact} "
                         f"source={asrc}")
            lines.append(f"To install it: package_install "
                         f"target={exact!r} (exact name).")
        elif acands:
            rows = ", ".join(f"{n}" + (f" ({d})" if d else "")
                             for _s, n, d in acands)
            lines.append(f"available=similar source={asrc} "
                         f"candidates: {rows}")
            lines.append("Ask Mirza which exact candidate; "
                         "install only that exact name.")
        else:
            lines.append(f"available=no match source={asrc}")
    return _cap("\n".join(lines))


def _package_info(target):
    pkg = str(target or "").strip().lower()
    if not _PACKAGE.fullmatch(pkg):
        return _package_search(target)
    rc, out, err = _run(["apt-cache", "show", pkg], timeout=60)
    if rc != 0 or not out.strip():
        rc, out, err = _run(["apt", "show", pkg], timeout=60)
    if rc != 0 or not out.strip():
        return _package_search(target)
    keep = [l.strip()[:160] for l in out.splitlines()
            if re.match(r"(Package|Version|Installed-Size|"
                        r"Description-en|Description):", l)][:6]
    inst = _package_search_installed(pkg)
    return _cap(f"📦 package_info {pkg}:\n" + "\n".join(keep)
                + f"\n{inst}")



def _package_remove_fuzzy(pkg):
    """None = exact package installed (or checker unavailable:
    proceed gated as before); else an ERROR string listing
    similar installed candidates — a guessed name is NEVER
    removed."""
    pkgs, _source, err = _installed_packages()
    if err:
        return None  # dpkg tools absent; helper path errors honest
    if any(n == pkg for n, _v in pkgs):
        return None
    cands = _package_candidates(pkg, pkgs)
    if cands:
        rows = ", ".join(f"{n} {v}" for _s, n, v in cands)
        return (f"ERROR: package {pkg!r} is not installed; similar "
                f"installed packages: {rows}. Nothing removed — "
                "ask Mirza which exact package to remove.")
    return (f"ERROR: package {pkg!r} is not installed and no "
            "similar installed package was found. Nothing removed.")


def _package_change(target, verb, label):
    raw = str(target or "").strip()
    spoken = bool(re.search(r"\s", raw))
    if not spoken and raw != raw.lower():
        return _bad("package name", target)
    pkg = raw.lower()
    resolved_note = ""
    if spoken:
        # Spoken name ('nupo dashboard'): resolve to the exact
        # candidate first; helper verbs only ever see exact names.
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 +.\-_]*", raw) \
                or len(raw) > 80:
            return _bad("package name", target)
        if verb == "apt-remove":
            pkgs, _src, err = _installed_packages()
            if err:
                return err
            cands = _package_candidates(raw, pkgs)
            exact = next((n for _s, n, _v in cands
                          if _pkg_key(n) == _pkg_key(raw)), None)
            if not exact:
                rows = ", ".join(n for _s, n, _v in cands)
                return _cap(
                    f"ERROR: {raw!r} is not an exact installed "
                    f"package; exact candidates: "
                    f"{rows or 'none found'}. Nothing removed — "
                    "ask Mirza which exact package to remove.")
            pkg, resolved_note = exact, f" (resolved {raw!r} -> {exact})"
        else:
            avail, _src, err = _available_packages(raw)
            if err:
                return err
            cands = _package_candidates(raw, avail)
            exact = _exact_candidate(raw, cands)
            if not exact:
                rows = ", ".join(n for _s, n, _d in cands)
                return _cap(
                    f"ERROR: {raw!r} is not an exact package; "
                    f"exact candidates: {rows or 'none found'}. "
                    "Nothing installed — ask Mirza which exact "
                    "candidate to install.")
            pkg, resolved_note = exact, f" (resolved {raw!r} -> {exact})"
    if not _PACKAGE.fullmatch(pkg) or pkg.endswith(("+", "-")) \
            or ".." in pkg:
        return _bad("package name", target)
    if verb == "apt-remove" and not resolved_note:
        # Exact-name gate: a spoken variant (nupo/nuboboot for
        # nupo-dashboard) returns candidates, never a guessed
        # removal. Exact installed match proceeds gated as before.
        fuzzy = _package_remove_fuzzy(pkg)
        if fuzzy:
            return _cap(fuzzy)
    if verb == "apt-install" and not resolved_note:
        # Fuzzy install: if apt knows no exact package by this name
        # but one clear exact candidate exists, install THAT and
        # say so; several candidates -> ask, never guess. Checker
        # unavailable -> helper path errors honestly as before.
        avail, _src, err = _available_packages(pkg)
        if not err and avail and not any(n == pkg for n, _d in avail):
            cands = _package_candidates(pkg, avail)
            exact = _exact_candidate(pkg, cands)
            if exact:
                resolved_note = f" (resolved {pkg!r} -> {exact})"
                pkg = exact
            elif cands:
                rows = ", ".join(n for _s, n, _d in cands)
                return _cap(
                    f"ERROR: package {pkg!r} not found exactly; "
                    f"exact candidates: {rows}. Nothing installed "
                    "— ask Mirza which exact candidate.")
    # Privileged path is ONLY the root-owned allowlisted helper via
    # sudo -n (NOPASSWD), verbs apt-install/apt-remove; never apt
    # directly, never a password.
    rc, out, err = _run(["sudo", "-n", HELPER_PATH, verb, pkg],
                        timeout=600)
    text = f"{out}\n{err}".strip()
    if rc != 0:
        if re.search(r"password is required|not allowed|"
                     r"no such file|command not found", text, re.I):
            return (f"ERROR: grim-helper not available for package "
                    f"{label} {pkg}{resolved_note} (sudo -n "
                    "refused). Run ./scripts/install-helper.sh "
                    "once, then retry.")
        return _fail(f"package {label} {pkg} via grim-helper", rc,
                     out, err, read_only=False)
    tail = [l.strip() for l in text.splitlines() if l.strip()][-2:]
    return _cap(f"📦 Package {label} done: {pkg}{resolved_note}"
                + (". " + " ".join(tail) if tail else "."))


# --- modem / geoclue ---------------------------------------------------
def _modem_status():
    rc, out, err = _run(["mmcli", "-L"], timeout=30)
    if re.search(r"no modems", f"{out}{err}", re.I):
        return ("SKIP: modem (ModemManager) not available on this "
                "system (no modem found)")
    if rc != 0:
        return _fail("ModemManager (mmcli)", rc, out, err,
                     read_only=True)
    m = re.search(r"/org/freedesktop/ModemManager1/Modem/(\d+)", out)
    if not m:
        return "📡 ModemManager running, no modem reported."
    rc, out, err = _run(["mmcli", "-m", m.group(1)], timeout=30)
    if rc != 0:
        return _fail("mmcli modem info", rc, out, err, read_only=True)
    def field(name):
        mm = re.search(rf"{name}:\s*(.+)", out)
        return mm.group(1).strip() if mm else None
    parts = [f"state: {field('state') or '?'}"]
    if field("signal quality"):
        parts.append(f"signal: {field('signal quality')}")
    if field("operator name"):
        parts.append(f"operator: {field('operator name')}")
    if field("model"):
        parts.append(f"model: {field('model')}")
    return _cap("📡 Modem — " + "; ".join(parts))


def _geoclue_status():
    rc, out, err = _gdbus(
        "--system", "org.freedesktop.GeoClue2",
        "/org/freedesktop/GeoClue2/Manager",
        "org.freedesktop.DBus.Properties.GetAll",
        "org.freedesktop.GeoClue2.Manager")
    if rc != 0:
        return _fail("GeoClue2", rc, out, err, read_only=True)
    in_use = re.search(r"'InUse':\s*<(true|false)>", out)
    level = re.search(r"'AvailableAccuracyLevel':\s*<uint32\s+(\d+)>",
                      out)
    levels = {"0": "none", "1": "country", "4": "city", "5": "neighborhood",
              "6": "street", "8": "exact"}
    return ("📍 GeoClue2 location service available; in use: "
            + (in_use.group(1) if in_use else "?")
            + "; accuracy available: "
            + (levels.get(level.group(1), level.group(1))
               if level else "?"))


# --- systemd / journal -------------------------------------------------
def _systemd_failed():
    rc, out, err = _run(["systemctl", "--failed", "--no-legend",
                         "--plain"], timeout=30)
    if rc != 0:
        return _fail("systemctl --failed", rc, out, err,
                     read_only=True)
    units = []
    for line in out.splitlines():
        m = re.match(r"●?\s*(\S+\.\w+)\s+loaded\s+failed\s+\S+\s+(.*)",
                     line.strip())
        if m:
            units.append(f"{m.group(1)} — {m.group(2).strip()}")
    if not units:
        return "✅ systemd: no failed units."
    return _cap(f"⚠️ Failed systemd units ({len(units)}):\n"
                + _items(units))


def _systemd_timers():
    rc, out, err = _run(["systemctl", "list-timers", "--no-legend",
                         "--plain", "--all"], timeout=30)
    if rc != 0:
        return _fail("systemctl list-timers", rc, out, err,
                     read_only=True)
    timers = []
    for line in out.splitlines():
        m = re.search(r"(\S+\.timer)\s+(\S+\.service)?\s*$",
                      line.strip())
        if m:
            nxt = line.strip().split("  ")[0]
            timers.append(f"{m.group(1)} — next: {nxt}")
    if not timers:
        return "⏰ systemd timers: none reported."
    return _cap(f"⏰ systemd timers ({len(timers)}):\n"
                + _items(timers))


def _service_restart(target):
    unit = str(target or "").strip()
    if not _UNIT.fullmatch(unit) or ".." in unit:
        return _bad("systemd unit name", target)
    if "." not in unit:
        unit += ".service"
    # grim-helper has no service-restart verb (dead surface by
    # design), so go through systemctl; polkit decides, and
    # --no-ask-password keeps it non-interactive (no hang, no
    # password ever handled by Grim).
    rc, out, err = _run(["systemctl", "--no-ask-password",
                         "restart", unit], timeout=120)
    if rc != 0:
        if re.search(r"interactive authentication|access denied|"
                     r"not authorized", f"{out}{err}", re.I):
            return (f"ERROR: restarting {unit} needs admin "
                    "authentication, which Grim cannot provide. "
                    f"Run: sudo systemctl restart {unit}")
        return _fail(f"systemctl restart {unit}", rc, out, err,
                     read_only=False)
    rc2, state, _ = _run(["systemctl", "is-active", unit], timeout=30)
    state = state.strip()
    if rc2 == 0 and state == "active":
        return f"🔄 Service {unit} restarted (verified: active)."
    return (f"🔄 Service {unit} restart sent; state now: "
            f"{state or 'unknown'} — check journal_errors if it "
            "should be running.")


def _journal_errors():
    rc, out, err = _run(["journalctl", "-p", "err", "-b",
                         "--no-pager", "-n", "20", "-o", "short"],
                        timeout=30)
    if rc != 0:
        if re.search(r"permission|not.*group", f"{out}{err}", re.I):
            return ("ERROR: journal not readable (permission). Add "
                    "the user to the systemd-journal group.")
        return _fail("journalctl", rc, out, err, read_only=True)
    lines = [l.strip() for l in out.splitlines()
             if l.strip() and not l.startswith("--")]
    if not lines or "no entries" in out.lower():
        return "📜 Journal: no error-priority entries this boot."
    return _cap(f"📜 Journal errors this boot (latest {len(lines)}):\n"
                + _items([l[:160] for l in lines]))


# --- dispatch ----------------------------------------------------------
def action(action, target="", text="") -> str:
    a = _canon(action)
    t = str(target or "").strip()
    if a == "portal_screenshot":
        return _portal_screenshot()
    if a == "portal_notify":
        return _portal_notify(text or t)
    if a == "portal_settings":
        return _portal_settings()
    if a == "portal_file_chooser":
        return _portal_file_chooser()
    if a == "udisks_list":
        return _udisks_list()
    if a == "udisks_mount":
        return _udisks_mount(t)
    if a == "udisks_unmount":
        return _udisks_unmount(t)
    if a == "udisks_eject":
        return _udisks_eject(t)
    if a == "udisks_smart":
        return _udisks_smart(t)
    if a == "fwupd_list":
        return _fwupd_list()
    if a == "fwupd_updates":
        return _fwupd_updates()
    if a == "fwupd_install":
        return _fwupd_install(t)
    if a == "cups_list":
        return _cups_list()
    if a == "cups_jobs":
        return _cups_jobs()
    if a == "cups_cancel":
        return _cups_cancel(t)
    if a == "cups_default":
        return _cups_default(t)
    if a == "colord_list":
        return _colord_list()
    if a == "account_info":
        return _account_info()
    if a == "mutter_display":
        return _mutter_display()
    if a == "mutter_workspaces":
        return _mutter_workspaces()
    if a == "xinput_list":
        return _xinput_list()
    if a == "xinput_disable":
        return _xinput_set_enabled(t, False)
    if a == "xinput_enable":
        return _xinput_set_enabled(t, True)
    if a == "pointer_speed":
        return _pointer_speed(t, text)
    if a == "fprintd_status":
        return _fprintd_status()
    if a == "fprintd_verify":
        return _fprintd_verify()
    if a == "package_updates":
        return _package_updates()
    if a == "package_held":
        return _package_held()
    if a == "package_install":
        return _package_change(t, "apt-install", "install")
    if a == "package_remove":
        return _package_change(t, "apt-remove", "remove")
    if a == "package_count":
        return _package_count()
    if a == "package_search_installed":
        return _package_search_installed(t or text)
    if a == "package_search":
        return _package_search(t or text)
    if a == "package_info":
        return _package_info(t or text)
    if a == "open_menu":
        # Application menu lives in x11_hands (D-Bus -> held Super
        # -> Show Apps bounds, verified); exposed here so the
        # system_api voice tool can reach it. Normal gate applies
        # (not READ_ONLY, not CONFIRM).
        try:
            from hands import x11_hands
        except Exception as e:
            return f"ERROR: open_menu unavailable (x11_hands: {e})"
        return str(x11_hands.open_menu())
    if a == "modem_status":
        return _modem_status()
    if a == "geoclue_status":
        return _geoclue_status()
    if a == "systemd_failed":
        return _systemd_failed()
    if a == "systemd_timers":
        return _systemd_timers()
    if a == "service_restart":
        return _service_restart(t)
    if a == "journal_errors":
        return _journal_errors()
    return (f"ERROR: unknown system_api action {a!r}. Use: "
            + "/".join(ACTIONS))
