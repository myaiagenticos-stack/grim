"""Grim monitor + customization hands 📊🎨 System snapshot, metrics,
alerts, GNOME themes/fonts/wallpaper/dock/layout/shortcuts.

One entry point: action(action, target="", text="") -> str.

Contract (same spirit as hands/system_api.py):
- READ_ONLY actions never mutate; CONFIRM_ACTIONS (shortcut_add --
  it stores a command GNOME will run later) must be confirmed by
  Grim's single permission gate first -- needs_confirm(action).
  Theme/font/animation changes are reversible gsettings writes,
  verified by read-back, so they need no confirmation.
- Absent tool/schema: read-only -> "SKIP: ... not available ...",
  mutating -> "ERROR: ... not available ...". Never a fake success.
- Every command is an argv list, no shell. Theme/icon/cursor names
  must match an installed theme directory; font names and shortcut
  bindings/commands are strict-regex validated before anything runs.
- Outputs capped at 1200 chars. _runner(cmd, timeout) -> (rc,out,err)
  is module-level and patchable for tests.
"""
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

ACTIONS = (
    "monitor_snapshot", "metrics_history", "alerts_list",
    "theme_info", "theme_set", "icon_theme_set", "cursor_theme_set",
    "font_set", "wallpaper_info", "layout_info", "dock_info",
    "shortcut_list", "shortcut_add", "animation_toggle",
    "custom_status",
)

READ_ONLY = frozenset({
    "monitor_snapshot", "alerts_list", "theme_info",
    "wallpaper_info", "layout_info", "dock_info", "shortcut_list",
    "custom_status",
})

CONFIRM_ACTIONS = frozenset({"shortcut_add"})

_MAX_LEN = 1200
_MAX_ITEMS = 20
_HISTORY_KEEP = 100

# Patchable in tests; searched in order for installed themes/icons.
_THEME_DIRS = ("~/.themes", "~/.local/share/themes", "/usr/share/themes")
_ICON_DIRS = ("~/.icons", "~/.local/share/icons", "/usr/share/icons")

_IFACE = "org.gnome.desktop.interface"
_BG = "org.gnome.desktop.background"
_WM = "org.gnome.desktop.wm.preferences"
_SHELL = "org.gnome.shell"
_MEDIA_KEYS = "org.gnome.settings-daemon.plugins.media-keys"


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
    r"command not found|no such schema|no such key|"
    r"no such file or directory|failed to connect|"
    r"the name .* was not provided|serviceunknown|"
    r"unable to connect to server|is the server running",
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


# --- gsettings -----------------------------------------------------------
def _gget(schema, key):
    """(value_str_or_None, (rc,out,err)). Strips one quote layer."""
    rc, out, err = _run(["gsettings", "get", schema, key])
    if rc != 0:
        return None, (rc, out, err)
    value = out.strip()
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        value = value[1:-1]
    return value, (rc, out, err)


def _gset_verified(schema, key, value, label):
    """gsettings set + read-back. Returns success line or ERROR."""
    rc, out, err = _run(["gsettings", "set", schema, key, value])
    if rc != 0:
        return _fail(f"{label} set (gsettings)", rc, out, err,
                     read_only=False)
    current, (rc2, out2, err2) = _gget(schema, key)
    if current is None:
        return _fail(f"{label} read-back (gsettings)", rc2, out2,
                     err2, read_only=False)
    if current != value:
        return (f"ERROR: {label} did not stick — wanted {value!r}, "
                f"gsettings reads back {current!r}.")
    return None  # verified OK; caller formats the success line


# --- monitor -------------------------------------------------------------
def _meminfo():
    info = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            m = re.match(r"(\w+):\s+(\d+)\s*kB", line)
            if m:
                info[m.group(1)] = int(m.group(2)) * 1024
    except OSError:
        pass
    return info


def _net_totals():
    rx = tx = 0
    try:
        for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
            name, _, rest = line.partition(":")
            if name.strip() == "lo":
                continue
            fields = rest.split()
            if len(fields) >= 9:
                rx += int(fields[0])
                tx += int(fields[8])
    except (OSError, ValueError):
        pass
    return rx, tx


def _metrics():
    mem = _meminfo()
    total = mem.get("MemTotal", 0)
    avail = mem.get("MemAvailable", 0)
    try:
        load1 = os.getloadavg()[0]
    except OSError:
        load1 = 0.0
    try:
        du = shutil.disk_usage(_home())
        disk_pct = round(100 * du.used / du.total) if du.total else 0
        disk_free = du.free
    except OSError:
        disk_pct, disk_free = 0, 0
    rx, tx = _net_totals()
    return {
        "ts": int(time.time()),
        "load1": round(load1, 2),
        "cores": os.cpu_count() or 1,
        "mem_total": total,
        "mem_avail": avail,
        "mem_used_pct": round(100 * (total - avail) / total)
        if total else 0,
        "disk_used_pct": disk_pct,
        "disk_free": disk_free,
        "net_rx": rx,
        "net_tx": tx,
    }


def _top_processes():
    rc, out, err = _run(
        ["ps", "-eo", "pid,comm,%cpu,%mem", "--sort=-%cpu"],
        timeout=20)
    if rc != 0:
        return None, (rc, out, err)
    rows = []
    for line in out.splitlines()[1:]:
        m = re.match(r"\s*(\d+)\s+(\S+)\s+([\d.]+)\s+([\d.]+)", line)
        if m:
            rows.append(f"{m.group(2)} (pid {m.group(1)}, "
                        f"cpu {m.group(3)}%, mem {m.group(4)}%)")
        if len(rows) >= 5:
            break
    return rows, (rc, out, err)


def _monitor_snapshot():
    m = _metrics()
    lines = [
        f"📊 CPU load {m['load1']} on {m['cores']} core(s); "
        f"memory {m['mem_used_pct']}% used "
        f"({_human(m['mem_avail'])} available of "
        f"{_human(m['mem_total'])}); home disk "
        f"{m['disk_used_pct']}% used ({_human(m['disk_free'])} free); "
        f"net totals rx {_human(m['net_rx'])} / tx "
        f"{_human(m['net_tx'])} (since boot).",
    ]
    rows, (rc, out, err) = _top_processes()
    if rows:
        lines.append("Top processes:\n" + "\n".join(rows))
    elif rows is None:
        lines.append("Top processes: unavailable "
                     f"({_cap((err or out).strip(), 100)})")
    return _cap("\n".join(lines))


def _history_path():
    return _home() / ".cache" / "grim" / "metrics.jsonl"


def _metrics_history(target):
    mode = str(target or "").strip().lower()
    if mode not in ("", "record", "last"):
        return _bad("metrics_history mode (record|last)", target)
    path = _history_path()
    entries = []
    if path.is_file() and not path.is_symlink():
        try:
            for line in path.read_text(
                    encoding="utf-8", errors="replace").splitlines():
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    continue
        except OSError:
            entries = []
    if mode != "last":
        if path.is_symlink() or path.parent.is_symlink():
            return ("ERROR: metrics history path is symlinked -- "
                    "refusing to write through a symlink")
        entries.append(_metrics())
        entries = entries[-_HISTORY_KEEP:]
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                "".join(json.dumps(e) + "\n" for e in entries),
                encoding="utf-8")
        except OSError as e:
            return f"ERROR: cannot write metrics history: {e}"
    if not entries:
        return ("📊 Metrics history: empty (record a snapshot with "
                "metrics_history first).")
    rows = []
    for e in entries[-5:]:
        stamp = time.strftime("%H:%M:%S", time.localtime(e.get("ts", 0)))
        rows.append(f"{stamp} load {e.get('load1', '?')}, "
                    f"mem {e.get('mem_used_pct', '?')}%, "
                    f"disk {e.get('disk_used_pct', '?')}%")
    verb = "recorded; last" if mode != "last" else "last"
    return _cap(f"📊 Metrics history ({verb} {len(rows)} of "
                f"{len(entries)}):\n" + "\n".join(rows))


def _alerts_list():
    m = _metrics()
    alerts = []
    if m["disk_used_pct"] >= 90:
        alerts.append(f"home disk {m['disk_used_pct']}% used "
                      f"({_human(m['disk_free'])} free)")
    if m["mem_total"] and m["mem_avail"] < m["mem_total"] * 0.10:
        alerts.append(f"memory low: {_human(m['mem_avail'])} "
                      "available")
    if m["load1"] > m["cores"] * 2:
        alerts.append(f"load {m['load1']} on {m['cores']} core(s)")
    # CPU temperature where the kernel exposes it.
    try:
        for zone in sorted(Path("/sys/class/thermal").glob(
                "thermal_zone*/temp")):
            milli = int(zone.read_text().strip())
            if milli > 85000:
                alerts.append(f"temperature {milli // 1000}°C "
                              f"({zone.parent.name})")
            break
    except (OSError, ValueError):
        pass
    rc, out, err = _run(["systemctl", "--failed", "--no-legend",
                         "--plain"], timeout=30)
    systemd_note = ""
    if rc != 0:
        systemd_note = " (systemd failed-unit check unavailable)"
    else:
        failed = [l.split()[0].lstrip("●") for l in out.splitlines()
                  if l.strip()]
        if failed:
            alerts.append(f"failed units: {', '.join(failed[:6])}")
    if not alerts:
        return f"✅ Alerts: none right now.{systemd_note}"
    return _cap(f"⚠️ Alerts ({len(alerts)}):\n"
                + _items(alerts) + systemd_note)


# --- themes / fonts / wallpaper ------------------------------------------
_THEME_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\- ]{0,63}")


def _find_theme(name, dirs, marker=None):
    """Installed dir for name under dirs, or None. Name is already
    regex-validated (no slash), so this cannot escape the roots."""
    for base in dirs:
        candidate = Path(os.path.expanduser(base)) / name
        if candidate.is_dir() and (
                marker is None or (candidate / marker).exists()
                or any(candidate.iterdir())):
            return candidate
    return None


def _theme_info():
    values, first_err = {}, None
    for key in ("gtk-theme", "color-scheme", "icon-theme",
                "cursor-theme", "font-name", "enable-animations"):
        value, err = _gget(_IFACE, key)
        values[key] = value
        if value is None and first_err is None:
            first_err = err
    if all(v is None for v in values.values()):
        return _fail("GNOME interface settings (gsettings)",
                     *first_err, read_only=True)
    shell_theme, _ = _gget(
        "org.gnome.shell.extensions.user-theme", "name")
    parts = [f"GTK theme: {values['gtk-theme'] or '?'}",
             f"color scheme: {values['color-scheme'] or '?'}",
             f"icons: {values['icon-theme'] or '?'}",
             f"cursor: {values['cursor-theme'] or '?'}",
             f"font: {values['font-name'] or '?'}",
             f"animations: {values['enable-animations'] or '?'}"]
    if shell_theme:
        parts.append(f"shell theme: {shell_theme}")
    return _cap("🎨 " + "; ".join(parts))


def _theme_set(target):
    name = str(target or "").strip()
    if name in ("prefer-dark", "prefer-light", "default"):
        err = _gset_verified(_IFACE, "color-scheme", name,
                             "color scheme")
        return err or f"🎨 Color scheme set to {name} (verified)."
    if not _THEME_NAME.fullmatch(name):
        return _bad("GTK theme name", target)
    if _find_theme(name, _THEME_DIRS) is None:
        return (f"ERROR: GTK theme {name!r} is not installed "
                "(not found in ~/.themes, ~/.local/share/themes or "
                "/usr/share/themes); nothing changed")
    err = _gset_verified(_IFACE, "gtk-theme", name, "GTK theme")
    return err or f"🎨 GTK theme set to {name} (verified)."


def _icon_theme_set(target):
    name = str(target or "").strip()
    if not _THEME_NAME.fullmatch(name):
        return _bad("icon theme name", target)
    if _find_theme(name, _ICON_DIRS, marker="index.theme") is None:
        return (f"ERROR: icon theme {name!r} is not installed "
                "(not found in ~/.icons, ~/.local/share/icons or "
                "/usr/share/icons); nothing changed")
    err = _gset_verified(_IFACE, "icon-theme", name, "icon theme")
    return err or f"🎨 Icon theme set to {name} (verified)."


def _cursor_theme_set(target):
    name = str(target or "").strip()
    if not _THEME_NAME.fullmatch(name):
        return _bad("cursor theme name", target)
    if _find_theme(name, _ICON_DIRS, marker="cursors") is None:
        return (f"ERROR: cursor theme {name!r} is not installed "
                "(no cursors/ under ~/.icons, ~/.local/share/icons "
                "or /usr/share/icons); nothing changed")
    err = _gset_verified(_IFACE, "cursor-theme", name, "cursor theme")
    return err or f"🎨 Cursor theme set to {name} (verified)."


_FONT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 \-_]{0,63}")


def _font_set(target, text):
    """target=family ('Ubuntu'), text=size ('11') -- or target may
    already be 'Ubuntu 11'."""
    raw = str(target or "").strip()
    size_raw = str(text or "").strip()
    m = re.match(r"^(.*\S)\s+(\d{1,2})$", raw)
    if m and not size_raw:
        raw, size_raw = m.group(1), m.group(2)
    if not _FONT_NAME.fullmatch(raw):
        return _bad("font family name", target)
    size = 11
    if size_raw:
        if not size_raw.isdigit() or not 6 <= int(size_raw) <= 32:
            return _bad("font size (6-32)", text)
        size = int(size_raw)
    # Verify the family exists when fontconfig is available.
    rc, out, err = _run(["fc-list", ":", "family"], timeout=30)
    if rc == 0:
        families = {f.strip().lower()
                    for line in out.splitlines()
                    for f in line.split(",")}
        if raw.lower() not in families:
            return (f"ERROR: font family {raw!r} is not installed "
                    "(fc-list does not list it); nothing changed")
    elif not _is_absent(rc, out, err):
        return _fail("fc-list font check", rc, out, err,
                     read_only=False)
    value = f"{raw} {size}"
    err = _gset_verified(_IFACE, "font-name", value, "interface font")
    if err:
        return err
    note = "" if rc == 0 else " (fc-list unavailable, family unverified)"
    return f"🎨 Interface font set to {value} (verified).{note}"


def _wallpaper_info():
    uri, err = _gget(_BG, "picture-uri")
    if uri is None:
        return _fail("GNOME background settings (gsettings)", *err,
                     read_only=True)
    dark, _ = _gget(_BG, "picture-uri-dark")
    def describe(u):
        if not u:
            return "(unset)"
        path = u[7:] if u.startswith("file://") else u
        exists = Path(path).is_file()
        return f"{path}" + ("" if exists else " (file missing!)")
    msg = f"🖼️ Wallpaper: {describe(uri)}"
    if dark and dark != uri:
        msg += f"; dark variant: {describe(dark)}"
    return _cap(msg)


def _layout_info():
    ext, err = _gget(_SHELL, "enabled-extensions")
    if ext is None:
        return _fail("GNOME Shell settings (gsettings)", *err,
                     read_only=True)
    names = re.findall(r"'([^']+)'", ext)
    buttons, _ = _gget(_WM, "button-layout")
    clock, _ = _gget(_IFACE, "clock-show-weekday")
    parts = [f"enabled extensions ({len(names)}): "
             + (", ".join(names[:8]) or "none"),
             f"window buttons: {buttons or '?'}",
             f"clock weekday: {clock or '?'}"]
    rc, out, _ = _run(["wmctrl", "-d"], timeout=15)
    if rc == 0 and out.strip():
        lines = [l for l in out.splitlines() if l.strip()]
        active = next((i + 1 for i, l in enumerate(lines)
                       if re.match(r"\d+\s+\*", l)), None)
        parts.append(f"workspaces: {len(lines)}"
                     + (f" (active {active})" if active else ""))
    return _cap("🧩 Layout — " + "; ".join(parts))


def _dock_info():
    schemas = [
        ("dash-to-dock", "org.gnome.shell.extensions.dash-to-dock",
         ("dock-position", "dock-fixed", "autohide", "intellihide")),
        ("zorin-taskbar", "org.gnome.shell.extensions.zorin-taskbar",
         ("taskbar-position", "show-apps-button")),
        ("ubuntu-dock", "org.gnome.shell.extensions.ubuntu-dock",
         ("dock-position", "dock-fixed")),
    ]
    found, first_err = [], None
    for label, schema, keys in schemas:
        values = []
        for key in keys:
            value, err = _gget(schema, key)
            if value is None:
                if first_err is None:
                    first_err = err
                continue
            values.append(f"{key}={value}")
        if values:
            found.append(f"{label}: " + ", ".join(values))
    if not found:
        return _fail("dock settings (gsettings)", *first_err,
                     read_only=True)
    return _cap("🧩 Dock — " + "; ".join(found))


# --- shortcuts -------------------------------------------------------------
_BINDING = re.compile(
    r"(?:<(?:Super|Control|Ctrl|Alt|Shift|Primary|Meta)>){0,4}"
    r"[A-Za-z0-9_]{1,20}")
_COMMAND = re.compile(r"[A-Za-z0-9/][A-Za-z0-9/._\- ]{0,199}")
_SHORTCUT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.\-]{0,63}")
_CUSTOM_PREFIX = ("/org/gnome/settings-daemon/plugins/media-keys/"
                  "custom-keybindings/")


def _custom_bindings():
    """(paths_list, error_tuple_or_None)"""
    value, err = _gget(_MEDIA_KEYS, "custom-keybindings")
    if value is None:
        return None, err
    return re.findall(r"'([^']+)'", value), None


def _shortcut_list():
    paths, err = _custom_bindings()
    if paths is None:
        return _fail("GNOME media-keys settings (gsettings)", *err,
                     read_only=True)
    if not paths:
        return "⌨️ Custom shortcuts: none defined."
    rows = []
    for path in paths[:10]:
        if not re.fullmatch(r"[A-Za-z0-9/_\-]+", path):
            continue
        schema = f"{_MEDIA_KEYS}.custom-keybinding:{path}"
        name, _ = _gget(schema, "name")
        binding, _ = _gget(schema, "binding")
        command, _ = _gget(schema, "command")
        rows.append(f"{name or '?'} [{binding or '?'}] -> "
                    f"{command or '?'}")
    return _cap(f"⌨️ Custom shortcuts ({len(paths)}):\n"
                + _items(rows, total=len(paths)))


def _shortcut_add(target, text):
    """target=name, text='<binding>|<command>' e.g.
    '<Super>t|gnome-terminal'. CONFIRM: GNOME will run the command
    whenever the binding is pressed."""
    name = str(target or "").strip()
    if not _SHORTCUT_NAME.fullmatch(name):
        return _bad("shortcut name", target)
    binding, sep, command = str(text or "").partition("|")
    binding, command = binding.strip(), command.strip()
    if not sep or not _BINDING.fullmatch(binding):
        return _bad("shortcut binding (e.g. <Super>t)", text)
    if not _COMMAND.fullmatch(command) or ".." in command.split("/"):
        return _bad("shortcut command (plain program + args, "
                    "no shell syntax)", text)
    paths, err = _custom_bindings()
    if paths is None:
        return _fail("GNOME media-keys settings (gsettings)", *err,
                     read_only=False)
    used = {p for p in paths}
    n = 0
    while f"{_CUSTOM_PREFIX}grim{n}/" in used:
        n += 1
    path = f"{_CUSTOM_PREFIX}grim{n}/"
    schema = f"{_MEDIA_KEYS}.custom-keybinding:{path}"
    for key, value in (("name", name), ("command", command),
                       ("binding", binding)):
        rc, out, err_out = _run(["gsettings", "set", schema, key,
                                 value])
        if rc != 0:
            return _fail(f"shortcut {key} set (gsettings)", rc, out,
                         err_out, read_only=False)
    new_list = "[" + ", ".join(f"'{p}'" for p in paths + [path]) + "]"
    rc, out, err_out = _run(["gsettings", "set", _MEDIA_KEYS,
                             "custom-keybindings", new_list])
    if rc != 0:
        return _fail("shortcut list set (gsettings)", rc, out,
                     err_out, read_only=False)
    # Verify read-back of name + binding + list membership.
    got_name, _ = _gget(schema, "name")
    got_binding, _ = _gget(schema, "binding")
    got_paths, _ = _custom_bindings()
    if got_name != name or got_binding != binding \
            or not got_paths or path not in got_paths:
        return ("ERROR: shortcut did not stick — read back "
                f"name={got_name!r} binding={got_binding!r}.")
    return (f"⌨️ Shortcut added (verified): {name} [{binding}] -> "
            f"{command}")


def _animation_toggle(target):
    mode = str(target or "").strip().lower()
    if mode not in ("", "toggle", "on", "off", "true", "false"):
        return _bad("animation mode (on|off|toggle)", target)
    if mode in ("", "toggle"):
        current, err = _gget(_IFACE, "enable-animations")
        if current is None:
            return _fail("animation setting (gsettings)", *err,
                         read_only=False)
        want = "false" if current == "true" else "true"
    else:
        want = "true" if mode in ("on", "true") else "false"
    err = _gset_verified(_IFACE, "enable-animations", want,
                         "animations")
    if err:
        return err
    return f"🎨 Animations {'ON' if want == 'true' else 'OFF'} (verified)."


def _custom_status():
    lines = [_theme_info(), _wallpaper_info()]
    dock = _dock_info()
    lines.append(dock if not dock.startswith("SKIP:")
                 else "🧩 Dock: no dock extension settings found.")
    paths, err = _custom_bindings()
    lines.append("⌨️ Custom shortcuts: "
                 + (str(len(paths)) if paths is not None
                    else "settings unavailable"))
    return _cap("\n".join(lines))


# --- dispatch ----------------------------------------------------------
def action(action, target="", text="") -> str:
    a = str(action or "").strip().lower()
    t = str(target or "").strip()
    if a == "monitor_snapshot":
        return _monitor_snapshot()
    if a == "metrics_history":
        return _metrics_history(t)
    if a == "alerts_list":
        return _alerts_list()
    if a == "theme_info":
        return _theme_info()
    if a == "theme_set":
        return _theme_set(t)
    if a == "icon_theme_set":
        return _icon_theme_set(t)
    if a == "cursor_theme_set":
        return _cursor_theme_set(t)
    if a == "font_set":
        return _font_set(t, text)
    if a == "wallpaper_info":
        return _wallpaper_info()
    if a == "layout_info":
        return _layout_info()
    if a == "dock_info":
        return _dock_info()
    if a == "shortcut_list":
        return _shortcut_list()
    if a == "shortcut_add":
        return _shortcut_add(t, text)
    if a == "animation_toggle":
        return _animation_toggle(t)
    if a == "custom_status":
        return _custom_status()
    return (f"ERROR: unknown monitor_custom action {a!r}. Use: "
            + "/".join(ACTIONS))
