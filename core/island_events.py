"""Grim Island per-feature presentation taxonomy 💀🏝️

Mirza's fairness fix: 600+ actions must not share 9 generic Island
states. Every voice tool (35), every department (30 incl. the
architecture/orchestrator section), every department capability ID
(439) and every action category gets its own presentation:
icon + accent color + human title + subtitle/detail + animation kind
+ progress style + done/fail titles. Known tools NEVER fall back to
a generic presentation; inheritance is tool -> action rule ->
department, in that order.

Pure data + pure functions (no Qt, no harness import -> no cycles).
Detail privacy is identical to the old harness.island_for_tool:
typed/stored text, vault names and passwords are NEVER shown.
"""
import colorsys
import hashlib
import os
import re

ANIMATIONS = ("pulse", "spin", "progress", "shimmer", "wave",
              "check", "shake", "ring")
PROGRESS_STYLES = ("determinate", "indeterminate", "none")

# Every icon name the taxonomy may emit. frontend/bridge.py
# ALLOWED_ICONS and QML allowedIcons mirror this set; a test asserts
# all three agree and every icon file exists on disk.
ICONS = frozenset({
    # original set
    "app", "brightness", "check", "close", "convert", "error", "file",
    "folder", "globe", "lock", "mic", "mic-off", "play", "power",
    "reminder", "research", "routine", "send", "shield", "spinner",
    "stop", "system", "unlock", "vault", "volume",
    # per-feature set
    "wifi", "cpu", "git", "bluetooth", "printer", "docker", "backup",
    "camera", "youtube", "network", "speaker", "database", "terminal",
    "code", "calendar", "note", "media", "monitor", "battery", "disk",
    "usb", "keyboard", "mouse", "window", "grid", "search", "download",
    "upload", "trash", "archive", "brain", "book", "list", "flask",
    "undo", "clock", "moon", "image", "gear", "package", "activity",
    "temperature", "fingerprint", "scanner", "email", "contact",
    "table", "presentation", "remote", "recovery", "palette", "plug",
    "accessibility", "bot", "tab", "link", "form", "cookie", "puzzle",
    "bookmark", "history", "cloud", "key", "user", "users", "home",
    "music", "video", "edit", "zap", "heart", "star", "map", "phone",
    "message", "settings", "shield-check", "refresh", "layers", "box",
    "server", "hard-drive", "wifi-off", "waveform",
})

TOOL_NAMES = (
    "remember_fact", "recall_memory", "shell_task", "desktop_snapshot",
    "desktop_action", "browser_snapshot", "browser_action", "routine",
    "watchdog", "self_test", "auto_test", "clipboard_brain",
    "reminder", "reminders", "file_action", "write_file", "copy_many",
    "copy_all_images", "system_action", "system_api", "small_controls",
    "input_control", "web_research", "web_read", "vault_action",
    "convert_file", "diary_today", "diary_search", "forget_fact",
    "permission_status", "plan_task", "undo_last", "harness_status",
    "department_status", "department_action",
    "weather", "gmail_action",
)  # 37 — mirrors agent._TOOL_CATEGORIES (test asserts equality)

# tool -> (category, icon, accent, animation, progress_style,
#          running title, done title)
_TOOL = {
    "remember_fact": ("system", "brain", "#f472b6", "pulse", "none",
                      "Remembering fact", "Fact remembered"),
    "recall_memory": ("system", "brain", "#f472b6", "shimmer", "none",
                      "Recalling memory", "Memory recalled"),
    "forget_fact": ("system", "brain", "#fb7185", "pulse", "none",
                    "Forgetting fact", "Fact forgotten"),
    "diary_today": ("system", "book", "#fbbf24", "shimmer", "none",
                    "Reading today's diary", "Diary read"),
    "diary_search": ("system", "search", "#fbbf24", "shimmer", "none",
                     "Searching diary", "Diary searched"),
    "shell_task": ("system", "terminal", "#34d399", "spin",
                   "indeterminate", "Running system task", "Task done"),
    "desktop_snapshot": ("app", "window", "#38bdf8", "shimmer", "none",
                         "Reading screen (text)", "Screen read"),
    "desktop_action": ("app", "mouse", "#38bdf8", "pulse",
                       "indeterminate", "Desktop action", "Desktop done"),
    "browser_snapshot": ("web", "globe", "#38bdf8", "shimmer", "none",
                         "Reading Grim browser page", "Page read"),
    "browser_action": ("web", "globe", "#38bdf8", "pulse",
                       "indeterminate", "Browsing in Grim browser", "Browser done"),
    "routine": ("system", "routine", "#a78bfa", "progress",
                "indeterminate", "Running routine", "Routine done"),
    "watchdog": ("system", "heart", "#34d399", "pulse", "none",
                 "Checking system health", "Health checked"),
    "self_test": ("system", "flask", "#34d399", "progress",
                  "indeterminate", "Self-test", "Self-test done"),
    "auto_test": ("system", "flask", "#34d399", "progress",
                  "determinate", "Auto-test", "Auto-test done"),
    "clipboard_brain": ("system", "clipboard", "#f472b6", "shimmer",
                        "none", "Clipboard brain", "Clipboard done"),
    "reminder": ("reminder", "reminder", "#fbbf24", "ring", "none",
                 "Setting reminder", "Reminder set"),
    "reminders": ("reminder", "clock", "#fbbf24", "pulse", "none",
                  "Listing reminders", "Reminders listed"),
    "file_action": ("file", "folder", "#fbbf24", "pulse",
                    "indeterminate", "File action", "File done"),
    "write_file": ("file", "edit", "#fbbf24", "progress",
                   "indeterminate", "Writing file", "File written"),
    "copy_many": ("file", "layers", "#fbbf24", "progress",
                  "determinate", "Copying files", "Files copied"),
    "copy_all_images": ("file", "image", "#fbbf24", "progress",
                        "determinate", "Copying images", "Images copied"),
    "system_action": ("system", "settings", "#a78bfa", "pulse",
                      "indeterminate", "System action", "System done"),
    "system_api": ("system", "plug", "#a78bfa", "pulse",
                   "indeterminate", "System API", "System API done"),
    "small_controls": ("app", "zap", "#38bdf8", "pulse",
                       "indeterminate", "Small control", "Control done"),
    "input_control": ("app", "keyboard", "#38bdf8", "pulse",
                      "indeterminate", "Input control", "Input done"),
    "web_research": ("web", "research", "#38bdf8", "shimmer",
                     "determinate", "Searching the web", "Research done"),
    "web_read": ("web", "globe", "#38bdf8", "shimmer", "indeterminate",
                 "Reading website", "Website read"),
    "vault_action": ("vault", "vault", "#f472b6", "ring", "none",
                     "Vault", "Vault done"),
    "convert_file": ("convert", "convert", "#fb923c", "progress",
                     "indeterminate", "Converting file", "Converted"),
    "permission_status": ("permission", "shield", "#fbbf24", "pulse",
                          "none", "Permission status",
                          "Permission status"),
    "plan_task": ("system", "list", "#a78bfa", "progress",
                  "determinate", "Planning task", "Plan done"),
    "undo_last": ("file", "undo", "#fb7185", "pulse", "none",
                  "Undoing last action", "Undone"),
    "harness_status": ("system", "bot", "#a78bfa", "pulse", "none",
                       "Harness status", "Harness checked"),
    "department_status": ("system", "layers", "#a78bfa", "shimmer",
                          "none", "Department status",
                          "Departments checked"),
    "department_action": ("system", "layers", "#a78bfa", "pulse",
                          "indeterminate", "Department action",
                          "Department done"),
    "weather": ("web", "temperature", "#38bdf8", "shimmer",
                "indeterminate", "Weather check kar raha hoon",
                "Weather mil gaya"),
    "gmail_action": ("web", "email", "#f472b6", "pulse",
                     "indeterminate", "Gmail check kar raha hoon",
                     "Gmail done"),
}
# clipboard icon is not a file; reuse note glyph name kept honest:
_TOOL["clipboard_brain"] = ("system", "note", "#f472b6", "shimmer",
                            "none", "Clipboard brain", "Clipboard done")

# prefix -> (name, icon, accent, animation, progress_style)
_DEPT = {
    "OS": ("Operating System Core", "gear", "#a78bfa", "pulse", "none"),
    "GUI": ("Desktop Environment and GUI", "window", "#38bdf8", "pulse",
            "none"),
    "INPUT": ("Keyboard, Mouse and Input", "keyboard", "#38bdf8",
              "pulse", "none"),
    "FS": ("Filesystem and Storage", "hard-drive", "#fbbf24", "pulse",
           "indeterminate"),
    "APP": ("Applications and Software", "package", "#fb923c", "progress",
            "indeterminate"),
    "NET": ("Network and Internet", "network", "#38bdf8", "pulse",
            "indeterminate"),
    "HW": ("Hardware and Devices", "cpu", "#34d399", "pulse", "none"),
    "AUD": ("Audio and Voice", "speaker", "#f472b6", "wave", "none"),
    "BT": ("Bluetooth Peripherals", "bluetooth", "#60a5fa", "pulse",
           "indeterminate"),
    "SEC": ("Security and Permissions", "shield", "#fb7185", "ring",
            "none"),
    "PWR": ("Power and Battery", "battery", "#34d399", "pulse", "none"),
    "DSP": ("Display and Graphics", "monitor", "#38bdf8", "pulse",
            "none"),
    "PRN": ("Printers and Scanners", "printer", "#a78bfa", "progress",
            "indeterminate"),
    "USR": ("User, Accounts and Identity", "user", "#f472b6", "pulse",
            "none"),
    "ZOR": ("GNOME and Zorin Services", "home", "#34d399", "pulse",
            "none"),
    "WEB": ("Web Browser and Internet Apps", "globe", "#38bdf8",
            "shimmer", "indeterminate"),
    "DEV": ("Development Environment", "code", "#34d399", "spin",
            "indeterminate"),
    "VM": ("Containers and Virtualization", "docker", "#60a5fa",
           "progress", "indeterminate"),
    "DB": ("Database and Data", "database", "#fbbf24", "pulse", "none"),
    "PRO": ("Productivity and Office", "note", "#fb923c", "pulse",
            "none"),
    "MED": ("Multimedia and Creative", "media", "#f472b6", "wave",
            "indeterminate"),
    "ACC": ("Accessibility and Semantics", "accessibility", "#38bdf8",
            "shimmer", "none"),
    "AG": ("Agent Runtime", "bot", "#a78bfa", "pulse", "determinate"),
    "REM": ("Remote Access and Devices", "remote", "#60a5fa", "pulse",
            "indeterminate"),
    "REC": ("Maintenance and Recovery", "recovery", "#34d399",
            "progress", "indeterminate"),
    "MON": ("Monitoring and Diagnostics", "activity", "#34d399",
            "pulse", "none"),
    "CUS": ("Customization", "palette", "#f472b6", "pulse", "none"),
    "INS": ("Installation and Bootable Media", "usb", "#fb923c",
            "progress", "determinate"),
    "IPC": ("Integration and IPC", "plug", "#a78bfa", "pulse", "none"),
    # 30th section of Mirza's directory: the architecture itself.
    "ARCH": ("Central Orchestrator", "bot", "#a78bfa", "pulse",
             "determinate"),
}

# Ordered action-keyword rules: (keywords, icon, animation,
# progress_style, verb-ing, verb-done). First match wins; this is how
# 600+ sub-actions inherit a specific presentation, not a generic one.
_ACTION_RULES = [
    (("wifi_scan", "bt_scan", "scan"), "wifi", "pulse", "indeterminate",
     "Scanning", "Scanned"),
    (("wifi",), "wifi", "pulse", "indeterminate", "Wi-Fi", "Wi-Fi done"),
    (("bluetooth", "bt_"), "bluetooth", "pulse", "indeterminate",
     "Bluetooth", "Bluetooth done"),
    (("youtube", "yt_"), "youtube", "wave", "none", "YouTube",
     "YouTube done"),
    (("screenshot", "portal_screenshot"), "camera", "pulse", "none",
     "Taking screenshot", "Screenshot taken"),
    (("record_screen", "screen_record"), "video", "wave", "none",
     "Recording screen", "Recording saved"),
    (("record_audio",), "mic", "wave", "none", "Recording audio",
     "Audio recorded"),
    (("brightness",), "brightness", "pulse", "determinate", "Brightness",
     "Brightness set"),
    (("volume", "sinks", "sources", "audio", "speaker"), "speaker",
     "wave", "determinate", "Audio", "Audio done"),
    (("mic",), "mic", "wave", "none", "Microphone", "Microphone done"),
    (("git",), "git", "spin", "indeterminate", "Git", "Git done"),
    (("docker", "podman", "compose", "container"), "docker", "progress",
     "indeterminate", "Container", "Container done"),
    (("virsh", "virtual", "vm_"), "monitor", "progress", "indeterminate",
     "Virtual machine", "VM done"),
    (("backup",), "backup", "progress", "determinate", "Backing up",
     "Backup done"),
    (("restore",), "recovery", "progress", "determinate", "Restoring",
     "Restored"),
    (("cups", "print"), "printer", "progress", "indeterminate",
     "Printer", "Printer done"),
    (("scan", "scanner"), "scanner", "pulse", "indeterminate",
     "Scanner", "Scanner done"),
    (("cpu", "processor"), "cpu", "pulse", "none", "Checking CPU",
     "CPU checked"),
    (("gpu", "graphics", "display", "monitor", "mutter", "colord",
      "night_light", "wallpaper"), "monitor", "pulse", "none",
     "Display", "Display done"),
    (("battery", "power", "thermal", "temperature", "sensors"),
     "battery", "pulse", "none", "Power", "Power checked"),
    (("usb", "bootable", "iso"), "usb", "progress", "determinate",
     "USB / ISO", "USB / ISO done"),
    (("udisks", "disk", "storage", "mount", "partition", "smart"),
     "hard-drive", "pulse", "indeterminate", "Drive", "Drive done"),
    (("package", "apt", "flatpak", "snap", "install", "remove"),
     "package", "progress", "indeterminate", "Package", "Package done"),
    (("fwupd", "firmware"), "refresh", "progress", "indeterminate",
     "Firmware", "Firmware done"),
    (("fprint", "fingerprint"), "fingerprint", "ring", "none",
     "Fingerprint", "Fingerprint done"),
    (("vault", "lock", "unlock", "keyring", "secret"), "vault", "ring",
     "none", "Vault", "Vault done"),
    (("security", "apparmor", "secureboot", "polkit", "privacy",
      "firewall", "luks", "audit"), "shield", "ring", "none",
     "Security", "Security checked"),
    (("ssh", "sftp", "remote"), "remote", "pulse", "indeterminate",
     "Remote", "Remote done"),
    (("network", "net_", "dns", "route", "ping", "traceroute", "ports",
      "interfaces", "ethernet", "vpn", "proxy", "hotspot", "mac_",
      "bandwidth", "ip_"), "network", "pulse", "indeterminate",
     "Network", "Network done"),
    (("database", "sqlite", "sql", "db_", "csv", "json"), "database",
     "pulse", "none", "Database", "Database done"),
    (("calendar",), "calendar", "pulse", "none", "Calendar",
     "Calendar done"),
    (("note", "tasks", "doc", "pdf", "office", "presentation",
      "spreadsheet"), "note", "pulse", "none", "Document",
     "Document done"),
    (("media", "music", "playlist", "video", "image", "photo"),
     "media", "wave", "indeterminate", "Media", "Media done"),
    (("convert",), "convert", "progress", "indeterminate",
     "Converting", "Converted"),
    (("zip", "unzip", "archive"), "archive", "progress", "determinate",
     "Archive", "Archive done"),
    (("trash", "delete", "cleanup"), "trash", "pulse", "indeterminate",
     "Trash", "Trash done"),
    (("download",), "download", "progress", "determinate",
     "Downloading", "Downloaded"),
    (("upload",), "upload", "progress", "determinate", "Uploading",
     "Uploaded"),
    (("copy", "duplicate", "clone"), "layers", "progress", "determinate",
     "Copying", "Copied"),
    (("move", "rename"), "edit", "pulse", "none", "Moving / renaming",
     "Done"),
    (("mkdir", "folder", "directory"), "folder", "pulse", "none",
     "Folder", "Folder done"),
    (("write", "create", "add", "new_"), "edit", "progress",
     "indeterminate", "Creating", "Created"),
    (("keyboard", "key_", "type", "shortcut", "layout"), "keyboard",
     "pulse", "none", "Keyboard", "Keyboard done"),
    (("mouse", "click", "drag", "scroll", "hover", "pointer",
      "touchpad", "xinput"), "mouse", "pulse", "none", "Mouse / input",
     "Input done"),
    (("window", "workspace", "tile", "snap", "focus", "close",
      "minimize", "maximize"), "window", "pulse", "none", "Window",
     "Window done"),
    (("launch", "open", "app", "search_apps"), "app", "pulse",
     "indeterminate", "App", "App done"),
    (("browser", "tab", "page", "url", "bookmark", "history", "cookie",
      "form", "fill"), "globe", "shimmer", "indeterminate", "Grim browser",
     "Browser done"),
    (("web", "research", "search"), "research", "shimmer",
     "determinate", "Searching", "Search done"),
    (("clipboard", "paste"), "note", "pulse", "none", "Clipboard",
     "Clipboard done"),
    (("reminder", "timer", "cron", "schedule", "clock"), "clock",
     "ring", "none", "Reminder / timer", "Reminder done"),
    (("theme", "icon_theme", "cursor", "font", "palette", "appearance",
      "dock", "animation", "custom"), "palette", "pulse", "none",
     "Appearance", "Appearance done"),
    (("user", "account", "group", "password"), "user", "pulse", "none",
     "Account", "Account done"),
    (("service", "systemd", "journal", "log", "kernel", "boot",
      "process", "resource", "health", "diagnostics", "metrics",
      "monitor", "alert", "watchdog"), "activity", "pulse", "none",
     "System check", "System checked"),
    (("dbus", "portal", "ipc", "socket", "pipe"), "plug", "pulse",
     "none", "D-Bus / IPC", "IPC done"),
    (("build", "test_run", "dev", "code", "python", "rust", "node",
      "java", "gcc", "go_info", "project"), "code", "spin",
     "indeterminate", "Development", "Development done"),
    (("shell", "terminal", "command"), "terminal", "spin",
     "indeterminate", "Terminal", "Terminal done"),
    (("plan", "routine", "macro", "trigger", "automation"), "list",
     "progress", "determinate", "Plan / routine", "Plan done"),
    (("memory", "remember", "recall", "forget"), "brain", "shimmer",
     "none", "Memory", "Memory done"),
    (("diary",), "book", "shimmer", "none", "Diary", "Diary done"),
    (("undo",), "undo", "pulse", "none", "Undoing", "Undone"),
    (("notification", "notify", "message", "email"), "message",
     "pulse", "none", "Notification", "Notification done"),
    (("camera", "webcam"), "camera", "pulse", "none", "Camera",
     "Camera checked"),
    (("hardware", "hw_", "pci", "driver", "board", "ram", "peripheral"),
     "cpu", "pulse", "none", "Hardware", "Hardware checked"),
    (("settings", "config", "locale", "timezone", "env"), "settings",
     "pulse", "none", "Settings", "Settings done"),
]

# Exact human titles for headline capabilities (running, done).
_CAP_TITLES = {
    "NET-02": ("Scanning Wi-Fi", "Wi-Fi scan done"),
    "HW-02": ("Checking CPU", "CPU checked"),
    "DEV-11": ("Checking Git status", "Git status read"),
    "BT-03": ("Pairing Bluetooth device", "Bluetooth paired"),
    "PRN-03": ("Checking print queue", "Print queue read"),
    "VM-05": ("Checking Docker containers", "Docker checked"),
    "FS-18": ("Backing up files", "Backup done"),
    "DSP-07": ("Setting brightness", "Brightness set"),
    "WEB-19": ("Playing media in Grim browser", "Media playing"),
    "GUI-12": ("Reading accessibility tree", "Screen read (text)"),
    "ACC-02": ("Reading accessibility tree", "Screen read (text)"),
    "INS-03": ("Creating bootable USB", "Bootable USB done"),
    "INS-06": ("Verifying ISO checksum", "ISO verified"),
    "SEC-10": ("Checking AppArmor", "AppArmor checked"),
    "PWR-02": ("Checking battery", "Battery checked"),
    "AUD-04": ("Setting volume", "Volume set"),
    "MON-01": ("Monitoring CPU", "CPU monitored"),
    "AG-20": ("Running self-diagnostics", "Diagnostics done"),
}

# ---------------------------------------------------------------- phase
# Mirza: EVERY feature gets its OWN animation phase — 439 capability
# IDs + 35 tools = 474 features, 474 distinct phase signatures, not
# 12 features sharing 3-5 faces. The signature is derived
# deterministically from hash(feature_id): same feature always shows
# the same face (stable identity), different features differ in hue
# variant, timing, easing, motion pattern + parameters, badge
# composition (base icon + department glyph + dot pattern) and
# waveform bar pattern. A registry built in fixed order resolves
# any tuple collision by advancing that feature's salt, so
# distinctness of the 474 is guaranteed, not probabilistic.
PATTERNS = ("orbit", "pulse-ring", "wave-bars", "spin",
            "shimmer-sweep", "check-draw", "ring-fill", "bounce")
EASINGS = ("out-cubic", "out-quart", "in-out-sine", "out-back",
           "in-out-cubic", "out-expo", "in-out-quart", "out-quint")


def _hex_to_hls(hex_color):
    h = str(hex_color or "#a78bfa").lstrip("#")
    if len(h) != 6:
        h = "a78bfa"
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return colorsys.rgb_to_hls(r, g, b)


def _hls_to_hex(h, l, s):
    r, g, b = colorsys.hls_to_rgb(h % 1.0, min(0.85, max(0.2, l)),
                                  min(1.0, max(0.15, s)))
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255),
                              round(b * 255))


def _phase_raw(feature_id, salt, base_accent, dept_prefix):
    """One deterministic phase candidate for (feature_id, salt)."""
    digest = hashlib.sha256(
        f"grim-island-phase:v1:{salt}:{feature_id}".encode()).digest()
    n = [int.from_bytes(digest[i:i + 4], "big")
         for i in range(0, 32, 4)]            # 8 uint32 lanes
    hue_shift = (n[0] % 23 - 11) * 5         # -55..+55 deg, 5deg steps
    sat_shift = (n[1] % 9 - 4) * 0.05        # -0.20..+0.20
    light_shift = (n[2] % 7 - 3) * 0.03      # -0.09..+0.09
    h, l, sat = _hex_to_hls(base_accent)
    accent_variant = _hls_to_hex(h + hue_shift / 360.0,
                                 l + light_shift, sat + sat_shift)
    duration_ms = 720 + (n[3] % 35) * 48     # 720..2352 ms
    delay_ms = (n[4] % 25) * 15              # 0..360 ms
    offset = n[5] % 1000                     # phase offset permille
    pattern = PATTERNS[n[6] % len(PATTERNS)]
    easing = EASINGS[(n[6] >> 8) % len(EASINGS)]
    amplitude = round(0.06 + (n[7] % 13) * 0.02, 2)   # 0.06..0.30
    frequency = round(0.6 + ((n[7] >> 8) % 19) * 0.1, 1)  # 0.6..2.4
    direction = 1 if (n[7] >> 16) & 1 else -1
    dash_count = 3 + ((n[1] >> 8) % 10)     # ring dash segments 3..12
    dash_gap = 2 + ((n[2] >> 8) % 6)        # ring dash gap 2..7
    dot_bits = digest[16] | (digest[17] << 8)
    dot_pattern = "".join("1" if (dot_bits >> i) & 1 else "0"
                          for i in range(9))  # 3x3 badge dot pattern
    if dot_pattern == "000000000":
        dot_pattern = "100000001"
    wave_seed = n[0] ^ n[5]
    # 18 waveform bar heights (permille) from the hash stream: each
    # feature's bars have their own skyline.
    wave_bars = [250 + (digest[18 + (i % 14)] * (i + 3) % 700)
                 for i in range(18)]
    dept_glyph = _DEPT.get(dept_prefix, (None, "layers"))[1] \
        if dept_prefix else "layers"
    phase = {
        "feature_id": feature_id,
        "salt": salt,
        "hue_shift": hue_shift,
        "accent_variant": accent_variant,
        "duration_ms": duration_ms,
        "delay_ms": delay_ms,
        "offset": offset,
        "pattern": pattern,
        "easing": easing,
        "amplitude": amplitude,
        "frequency": frequency,
        "direction": direction,
        "ring_dash": [dash_count, dash_gap],
        "dept_glyph": dept_glyph,
        "dot_pattern": dot_pattern,
        "wave_seed": wave_seed,
        "wave_bars": wave_bars,
    }
    phase["signature"] = _signature_tuple(phase)
    return phase


def _signature_tuple(phase):
    """The visible-identity tuple: two features with the same tuple
    would look identical, so the registry guarantees these differ."""
    return (phase["accent_variant"], phase["hue_shift"],
            phase["duration_ms"], phase["delay_ms"], phase["offset"],
            phase["pattern"], phase["easing"], phase["amplitude"],
            phase["frequency"], phase["direction"],
            tuple(phase["ring_dash"]), phase["dept_glyph"],
            phase["dot_pattern"], tuple(phase["wave_bars"]))


_PHASE_REGISTRY = None


def _known_features():
    """(feature_id, base_accent, dept_prefix) for the 474 guaranteed
    features, in fixed registry order: 35 tools, then 439 caps."""
    out = [(f"tool:{t}", _TOOL[t][2], "") for t in TOOL_NAMES]
    try:
        from core import departments as _d
        for cid in sorted(_d.CAPABILITIES):
            prefix = cid.split("-")[0]
            out.append((cid, _DEPT.get(prefix, (None, None, "#a78bfa"))[2],
                        prefix))
    except Exception:
        pass
    return out


def _phase_registry():
    global _PHASE_REGISTRY
    if _PHASE_REGISTRY is None:
        registry, seen = {}, set()
        for fid, accent, prefix in _known_features():
            salt = 0
            phase = _phase_raw(fid, salt, accent, prefix)
            while phase["signature"] in seen:   # collision: re-salt
                salt += 1
                phase = _phase_raw(fid, salt, accent, prefix)
            seen.add(phase["signature"])
            registry[fid] = phase
        _PHASE_REGISTRY = registry
    return _PHASE_REGISTRY


def phase_signature(feature_id, base_accent="#a78bfa", dept_prefix=""):
    """Unique, stable animation phase for one feature.

    Known features (35 tools + 439 capability IDs) come from the
    collision-resolved registry. Any other feature (tool sub-action,
    department, module action) derives deterministically and is
    salt-checked against the registry, so it never copies a known
    feature's face either."""
    fid = str(feature_id or "tool:unknown")
    registry = _phase_registry()
    if fid in registry:
        return dict(registry[fid])
    seen = {p["signature"] for p in registry.values()}
    salt = 0
    phase = _phase_raw(fid, salt, base_accent, dept_prefix)
    while phase["signature"] in seen:
        salt += 1
        phase = _phase_raw(fid, salt, base_accent, dept_prefix)
    return phase


def all_phase_signatures():
    """{feature_id: signature tuple} for the 474 guaranteed faces."""
    return {fid: p["signature"]
            for fid, p in _phase_registry().items()}


def _scrub(value, limit=120):
    text = str(value if value is not None else "").strip()
    text = re.sub(r"(?i)\b(password|passphrase|secret|token|api[_-]?key|"
                  r"otp)\b\s*[:=]\s*\S+", r"\1=***", text)
    try:
        from core.diary import redact
        text = redact(text)
    except Exception:
        pass
    return text[:limit] + ("…" if len(text) > limit else "")


def _basename(path):
    return os.path.basename(str(path or "").rstrip("/")) or str(path or "")


def _pres(category, title, detail, value, icon, accent, animation,
          progress_style, done_title, dept="", feature_id=""):
    if icon not in ICONS:
        icon = "system"
    if animation not in ANIMATIONS:
        animation = "pulse"
    if progress_style not in PROGRESS_STYLES:
        progress_style = "indeterminate"
    return {"category": category, "title": title,
            "detail": _scrub(detail, 140), "value": _scrub(value, 40),
            "icon": icon, "accent": accent, "animation": animation,
            "progress_style": progress_style,
            "done_title": done_title,
            "fail_title": title + " failed",
            "dept": dept,
            "phase": phase_signature(
                feature_id or f"tool:{category}", accent, dept)}


def action_rule(action):
    """First matching action-keyword rule or None."""
    a = str(action or "").strip().lower()
    if not a:
        return None
    for rule in _ACTION_RULES:
        if any(k in a for k in rule[0]):
            return rule
    return None


def department_presentation(prefix):
    p = str(prefix or "").strip().upper()
    name, icon, accent, anim, prog = _DEPT.get(
        p, (p or "Department", "layers", "#a78bfa", "pulse",
            "indeterminate"))
    return _pres("system", name, p, "", icon, accent, anim, prog,
                 name + " done", dept=p, feature_id=f"dept:{p}")


def capability_presentation(cap_id, target=""):
    """One presentation per capability ID (439), inheriting the
    department accent and the route-action icon/animation."""
    cid = str(cap_id or "").strip().upper()
    prefix = cid.split("-")[0] if "-" in cid else cid
    dept = department_presentation(prefix)
    title = cid or "Department action"
    done = (cid + " done") if cid else "Department done"
    detail = _scrub(target, 80)
    icon, anim, prog = dept["icon"], dept["animation"], \
        dept["progress_style"]
    try:
        from core import departments as _d
        cap = _d.CAPABILITIES.get(cid)
    except Exception:
        cap = None
    if cap:
        route_action = cap["route"].partition(":")[2]
        rule = action_rule(route_action) or action_rule(cap["title"])
        if rule:
            _, icon, anim, prog, verb, verb_done = rule
            if verb.endswith(("ing",)) or verb in (
                    "Scanning", "Backing up", "Restoring", "Converting",
                    "Downloading", "Uploading", "Copying", "Creating",
                    "Searching", "Undoing", "Recording screen",
                    "Recording audio", "Taking screenshot"):
                title = f"{verb} — {cap['title']}" \
                    if verb.lower() not in cap["title"].lower() else verb
                done = verb_done
            else:
                title = f"{verb}: {cap['title']}"
                done = verb_done
        else:
            title = f"Checking {cap['title']}"
            done = f"{cap['title']} checked"
        detail = detail or f"{cid} · {cap['dept_name']}"
    if cid in _CAP_TITLES:
        title, done = _CAP_TITLES[cid]
    return _pres("system", title, detail, "", icon, dept["accent"],
                 anim, prog, done, dept=prefix,
                 feature_id=cid or "dept:unknown")


def presentation_for_action(module, action, target=""):
    """hands-module sub-action -> presentation (action-prefix layer)."""
    rule = action_rule(action) or action_rule(module)
    human = str(action or module or "action").replace("_", " ").title()
    if rule:
        _, icon, anim, prog, verb, done = rule
        title = verb if verb.lower() in human.lower() else \
            f"{verb}: {human}"
        return _pres("system", title, _scrub(target, 80), "", icon,
                     "#a78bfa", anim, prog, done,
                     feature_id=f"action:{module}/{action}")
    return _pres("system", human, _scrub(target, 80), "", "system",
                 "#a78bfa", "pulse", "indeterminate", human + " done",
                 feature_id=f"action:{module}/{action}")


def presentation_for_tool(tool, args=None):
    """Voice tool + args -> full Island presentation. Known tools
    always get their own icon/accent/animation; sub-actions refine
    title/icon via the action rules. Detail privacy as before."""
    a = args if isinstance(args, dict) else {}
    action = str(a.get("action") or "").strip().lower()
    target = _scrub(a.get("target") or "", 80)
    dest = _scrub(a.get("dest") or "", 80)
    # Legacy tool aliases (old events.jsonl rows) -> canonical tool.
    _ALIASES = {"research": ("web_research", ""), "web_search":
                ("web_research", ""), "browser_search": ("web_research", ""),
                "mkdir": ("file_action", "mkdir"),
                "rename_file": ("file_action", "rename"),
                "copy_file": ("file_action", "copy"),
                "move_file": ("file_action", "move"),
                "launch_app": ("desktop_action", "launch"),
                "close_window": ("desktop_action", "close"),
                "vault_lock": ("vault_action", "lock"),
                "vault_unlock": ("vault_action", "unlock"),
                "set_reminder": ("reminder", "")}
    if tool in _ALIASES:
        canon, act = _ALIASES[tool]
        return presentation_for_tool(
            canon, {**a, "action": act or action})
    if tool == "system_action" and not action:
        blob = f"{target} {a.get('text') or ''}".lower()
        for kw in ("volume", "brightness"):
            if kw in blob:
                a = {**a, "action": kw,
                     "target": target or blob.split(kw, 1)[1].strip()}
                return presentation_for_tool(tool, a)
    base = _TOOL.get(tool)
    if base is None:
        # Unknown tool: action-rule presentation, never a crash.
        p = presentation_for_action(tool, action, target)
        p["title"] = str(tool or "tool").replace("_", " ").title()
        return p
    cat, icon, accent, anim, prog, title, done = base
    detail, value, dept = "", "", ""

    def refine(rule_action, keep_title=True):
        nonlocal icon, anim, prog
        rule = action_rule(rule_action)
        if rule:
            _, icon, anim, prog = rule[0], rule[1], rule[2], rule[3]

    if tool == "department_action":
        cap_id = str(a.get("dept_id") or a.get("department")
                     or a.get("id") or "").strip().upper()
        p = capability_presentation(cap_id, target)
        if action:
            rule = action_rule(action)
            if rule:
                p["icon"], p["animation"], p["progress_style"] = \
                    rule[1], rule[2], rule[3]
        return p
    if tool == "department_status":
        q = str(a.get("dept") or a.get("department") or "").strip()
        if q.upper() in _DEPT:
            p = department_presentation(q)
            p["title"] = f"{q.upper()} department status"
            p["detail"] = p["detail"] or q.upper()
            return p
        if "-" in q:
            return capability_presentation(q, target)
        detail = q or "30 departments · 439 capabilities"
    elif tool == "web_research":
        detail = a.get("query") or ""
    elif tool == "web_read":
        detail = re.sub(r"^https?://", "",
                        str(a.get("url") or "")).split("/")[0]
    elif tool in ("browser_action", "browser_snapshot"):
        titles = {"open": "Opening page", "search": "Searching in Grim browser",
                  "yt_search": "Searching YouTube",
                  "yt_play": "Playing YouTube video",
                  "yt_pause": "Pausing video", "yt_seek": "Seeking video",
                  "yt_volume": "YouTube volume",
                  "yt_fullscreen": "YouTube fullscreen",
                  "yt_quality": "YouTube quality",
                  "yt_skip": "Skipping ad",
                  "close_browser": "Closing Grim browser",
                  "read_text": "Reading page", "new_tab": "Opening new tab",
                  "new_window": "Opening new window",
                  "close_tab": "Closing tab", "switch_tab": "Switching tab",
                  "back": "Going back", "forward": "Going forward",
                  "reload": "Reloading page", "scroll": "Scrolling page",
                  "click_ref": "Clicking page element",
                  "click_text": "Clicking page text",
                  "fill": "Filling form", "type": "Typing in Grim browser",
                  "press": "Pressing key in Grim browser",
                  "upload": "Uploading file", "download": "Downloading",
                  "snapshot": "Reading Grim browser page"}
        title = titles.get(action, title)
        done = title.replace("Opening", "Opened").replace(
            "Searching", "Searched").replace("Playing", "Playing")
        refine(action or "browser")
        if action.startswith("yt_"):
            icon, anim = "youtube", "wave"
        detail = target if action not in ("fill", "type", "upload") \
            else action
    elif tool == "file_action":
        titles = {"rename": "Renaming", "move": "Moving",
                  "copy": "Copying", "trash": "Trashing file",
                  "delete": "Trashing file", "open": "Opening folder",
                  "list": "Listing folder", "mkdir": "Creating folder",
                  "find": "Finding file", "zip_make": "Zipping file",
                  "unzip": "Unzipping file", "zip_list": "Listing zip",
                  "zip_read": "Reading inside zip",
                  "counts": "Counting files", "by_type": "Files by type",
                  "biggest": "Finding biggest file",
                  "smallest": "Finding smallest file",
                  "duplicates": "Finding duplicates",
                  "recent": "Recent files", "empty_trash": "Emptying trash",
                  "info": "File info"}
        title = titles.get(action, title)
        done = {"mkdir": "Folder created", "rename": "Renamed",
                "copy": "Copied", "move": "Moved",
                "trash": "Moved to trash", "delete": "Moved to trash",
                "zip_make": "Zipped", "unzip": "Unzipped",
                "empty_trash": "Trash emptied"}.get(action, done)
        refine(action)
        detail = (f"{_basename(target)} → {_basename(dest)}"
                  if action in ("rename", "move", "copy") and dest
                  else _basename(target) or target)
    elif tool == "write_file":
        detail = _basename(a.get("path") or "")
    elif tool in ("copy_many", "copy_all_images"):
        detail = _basename(dest) or dest
    elif tool in ("desktop_action", "desktop_snapshot"):
        key_combo = _scrub(a.get("key_combo") or "", 40)
        target_window = _scrub(a.get("target_window") or "", 80)
        if action == "launch":
            title, done, detail = "Opening app", "App opened", target
            icon = "app"
        elif action in ("close", "close_all_folders", "close_folders"):
            title = "Closing folder windows" if "folder" in action \
                else "Closing window"
            done, detail, icon = "Window closed", \
                target or target_window, "window"
        elif action == "focus":
            title, done, detail, icon = "Focusing window", \
                "Window focused", target or target_window, "window"
        elif action == "volume":
            cat, title, done, detail, value, icon = \
                "system", "Volume", "Volume set", target, target, "volume"
            prog = "determinate"
        elif action == "click_name":
            title, done, detail, icon = "Clicking", "Clicked", target, \
                "mouse"
        elif action == "key":
            title, done, icon = "Pressing key", "Key pressed", "keyboard"
            detail = value = key_combo or target
        elif action in ("type", "clipboard_set", "copy_to_clipboard",
                        "copy_text"):
            typed = a.get("text_to_type") or a.get("text") or ""
            title = "Typing" if action == "type" else "Copying text"
            done = "Typed" if action == "type" else "Text copied"
            icon = "keyboard" if action == "type" else "note"
            detail = f"{len(str(typed))} chars" + (
                f" into {target_window}" if target_window else "")
        elif action in ("save_file", "verify_save"):
            cat, title, done, icon = "file", "Saving file (verified)", \
                "File saved", "edit"
            detail = _basename(target or target_window)
        elif action in ("new_tab", "new_window"):
            cat, icon = "web", "tab"
            title = "Opening new tab" if action == "new_tab" \
                else "Opening new window"
            done, detail = "Tab opened" if action == "new_tab" \
                else "Window opened", "Grim browser"
        elif action == "snapshot" or tool == "desktop_snapshot":
            title, done, icon = "Reading screen (text)", "Screen read", \
                "window"
            detail = target or target_window
        else:
            refine(action)
            title = action.replace("_", " ").title() if action else title
            detail = target or target_window
    elif tool == "system_action":
        titles = {"brightness": ("Brightness", "brightness"),
                  "volume": ("Volume", "volume"),
                  "wallpaper_set": ("Setting wallpaper", "image"),
                  "wallpaper_list": ("Listing wallpapers", "image"),
                  "theme": ("Theme", "palette"),
                  "accent": ("Accent colour", "palette"),
                  "wifi": ("Wi-Fi", "wifi"),
                  "bluetooth": ("Bluetooth", "bluetooth"),
                  "airplane": ("Airplane mode", "wifi-off"),
                  "night_light": ("Night light", "moon"),
                  "power_mode": ("Power mode", "battery"),
                  "battery": ("Battery", "battery"),
                  "settings": ("Opening Settings", "settings"),
                  "screenshot": ("Taking screenshot", "camera"),
                  "record_screen": ("Recording screen", "video"),
                  "record_audio": ("Recording audio", "mic"),
                  "workspace": ("Switching workspace", "grid"),
                  "dnd": ("Do Not Disturb", "moon"),
                  "notifications": ("Notifications", "message"),
                  "update_check": ("Checking updates", "refresh"),
                  "system_info": ("System info", "gear"),
                  "display_info": ("Display info", "monitor"),
                  "zorin_appearance": ("Zorin Appearance", "palette"),
                  "search_apps": ("Searching apps", "search")}
        if action in titles:
            title, icon = titles[action]
            done = {"brightness": "Brightness set", "volume": "Volume set",
                    "screenshot": "Screenshot taken",
                    "record_screen": "Recording saved",
                    "record_audio": "Audio recorded",
                    "settings": "Settings opened",
                    "wallpaper_set": "Wallpaper set",
                    "night_light": "Night light set",
                    "power_mode": "Power mode set",
                    "theme": "Theme set", "accent": "Accent set",
                    "workspace": "Workspace switched",
                    "update_check": "Updates checked"}.get(
                        action, title.replace("Setting ", "").replace(
                            "Opening ", "").replace("Listing ", "")
                        .replace("Searching ", "").replace(
                            "Switching ", "") + " done")
        else:
            refine(action)
        detail = target
        if action in ("brightness", "volume", "theme", "power_mode"):
            value = target
            prog = "determinate" if action in ("brightness", "volume") else prog
    elif tool in ("system_api", "small_controls", "input_control"):
        rule = action_rule(action)
        if rule:
            _, icon, anim, prog, verb, verb_done = rule
            human = action.replace("_", " ").title()
            title = verb if verb.lower() in human.lower() else \
                f"{verb}: {human}" if verb.endswith("ing") else human
            done = verb_done
        elif action:
            title = action.replace("_", " ").title()
            done = title + " done"
        detail = target  # text never shown
        if action in ("brightness", "volume", "pointer_speed"):
            value = target
    elif tool == "convert_file":
        fmt = _scrub(a.get("target_format") or "", 20)
        detail = f"{_basename(a.get('path') or '')} → {fmt}"
        value = fmt
    elif tool == "vault_action":
        titles = {"unlock": ("Unlocking vault", "unlock", "Vault unlocked"),
                  "lock": ("Locking vault", "lock", "Vault locked"),
                  "put": ("Storing in vault", "vault", "Stored in vault"),
                  "put_text": ("Storing secret", "key", "Secret stored"),
                  "get": ("Retrieving from vault", "vault", "Retrieved"),
                  "list": ("Listing vault", "list", "Vault listed"),
                  "delete": ("Deleting from vault", "trash",
                             "Deleted from vault"),
                  "setup": ("Setting up vault", "shield", "Vault ready"),
                  "status": ("Vault status", "vault", "Vault checked")}
        if action in titles:
            title, icon, done = titles[action]
        detail = action or "status"  # never name/text/password
    elif tool in ("reminder", "reminders"):
        detail = a.get("text") or action
        value = a.get("when") or ""
    elif tool == "routine":
        detail = a.get("name") or ""
        title = f"Routine: {detail}" if detail else title
    elif tool == "shell_task":
        detail = a.get("task") or ""
    elif tool in ("remember_fact", "recall_memory", "forget_fact",
                  "diary_today", "diary_search"):
        detail = a.get("key") or a.get("query") or ""
        if tool == "forget_fact":
            icon = "trash"
    elif tool == "plan_task":
        detail = a.get("goal") or ""
    elif tool == "auto_test":
        detail = "Grim tests himself"
    elif tool == "clipboard_brain":
        detail = action or "summarise"
    return _pres(cat, title, detail, value, icon, accent, anim, prog,
                 done, dept=dept,
                 feature_id=f"tool:{tool}/{action}" if action
                 else f"tool:{tool}")


def permission_presentation(detail=""):
    return _pres("permission", "Permission needed", detail, "",
                 "shield", "#fbbf24", "ring", "none",
                 "Permission granted", feature_id="tool:permission")


def error_presentation(title, detail=""):
    return _pres("error", title, detail, "", "error", "#f87171",
                 "shake", "none", title, feature_id="tool:error")


def counts():
    """Presentation counts for reports/tests."""
    try:
        from core import departments as _d
        caps = len(_d.CAPABILITIES)
    except Exception:
        caps = 0
    return {"tools": len(_TOOL), "departments": len(_DEPT),
            "capabilities": caps, "action_rules": len(_ACTION_RULES),
            "icons": len(ICONS),
            "presentations": len(_TOOL) + len(_DEPT) + caps,
            "phase_signatures": len(set(all_phase_signatures()
                                        .values())),
            "patterns": len(PATTERNS)}


# ---------------------------------------------------------------- data card
# Mirza live bug: he asked Grim to SHOW fetched data in the Dynamic
# Island visual animation and Grim denied the Island exists ("speech
# only"). The Island IS Grim's UI: fetched data (network/IP/DNS/
# routes, research top results, ...) renders as a data card — title +
# up to 8 key:value rows — in the expanded pill, with the same
# per-feature icon/accent/phase face as every other event. Rows are
# capped and secret-redacted here AND re-validated in the bridge
# (events.jsonl is untrusted input to the frontend).
DATA_CARD_MAX_ROWS = 8
DATA_CARD_KEY_MAX = 24
DATA_CARD_VALUE_MAX = 80
_DATA_CATEGORIES = ("web", "file", "app", "system", "convert", "vault",
                    "reminder", "permission", "error", "state")
_SECRET_KEY = re.compile(
    r"(?i)password|passphrase|passcode|secret|token|api[_-]?key|"
    r"credential|otp|private[_-]?key|auth")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _data_clean(value, limit):
    """One row cell: control chars stripped, whitespace collapsed,
    secrets redacted (existing _scrub = secret regex + diary.redact),
    hard-capped. Never raises on untrusted input."""
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (dict, list, tuple)):
        return ""
    text = _CONTROL.sub(" ", str(value))
    text = " ".join(text.split())
    return _scrub(text, limit)[:limit]  # ellipsis must not overflow


def sanitize_data_rows(rows, max_rows=DATA_CARD_MAX_ROWS):
    """Untrusted rows -> [{key, value}] capped/redacted.

    Accepts [(key, value), ...], [{"key":..,"value":..}, ...] or a
    {key: value} mapping. Max 8 rows, key <=24 chars, value <=80,
    control chars stripped, secret-looking keys show "***" (the
    value itself would not match a redaction pattern alone), empty
    cells and exact duplicate (key, value) rows dropped — the
    same key MAY repeat with different values (one news source,
    several headlines)."""
    if isinstance(rows, dict):
        rows = list(rows.items())
    if not isinstance(rows, (list, tuple)):
        return []
    out, seen = [], set()
    for row in rows:
        if len(out) >= max(0, int(max_rows)):
            break
        if isinstance(row, dict):
            key, value = row.get("key"), row.get("value")
        elif isinstance(row, (list, tuple)) and len(row) >= 2:
            key, value = row[0], row[1]
        else:
            continue
        key = _data_clean(key, DATA_CARD_KEY_MAX)
        if not key:
            continue
        value = "***" if _SECRET_KEY.search(key) else \
            _data_clean(value, DATA_CARD_VALUE_MAX)
        if not value or (key.lower(), value.lower()) in seen:
            continue
        seen.add((key.lower(), value.lower()))
        out.append({"key": key, "value": value})
    return out


def _strip_decor(line):
    """Drop leading emoji/symbols/bullets from a result line."""
    text = _CONTROL.sub(" ", str(line or "")).strip()
    text = re.sub(r"^[\U0001F000-\U0001FAFF☀-➿️\s]+", "", text)
    return text.strip()


def parse_data_rows(text, tool="", max_rows=DATA_CARD_MAX_ROWS):
    """Generic result text -> data-card rows.

    Understands the shapes Grim's hands actually return:
    * "Key: value" lines (IP interfaces, DNS, system info)
    * numbered research lines "1. Title — snippet [https://host/..]"
      -> key = source host, value = title (top results)
    * bullet lines without a colon ("• default via 192.168.1.1 dev
      wlan0" routes) -> key = first token, value = the rest
    * web_read: first line = Title row, "[source: url]" = Source row
    Priority: research tools prefer numbered top-results (a stray
    "Full JSON: path" colon line must not become the card); other
    tools prefer Key: value lines. Header lines ending in ':' with
    no value, URLs alone and '… and N more' footers are skipped."""
    lines = [ln.strip() for ln in str(text or "").splitlines()]
    lines = [ln for ln in lines if ln]
    if tool == "web_read":
        rows = []
        for ln in lines:
            m = re.search(r"\[source:\s*(https?://[^\]\s]+)\]", ln)
            if m:
                host = re.sub(r"^https?://", "", m.group(1)) \
                    .split("/")[0]
                rows.append(("Source", host))
            elif not rows:
                rows.append(("Title", _strip_decor(ln)))
        return sanitize_data_rows(rows, max_rows)

    colon_rows, numbered_rows, bullet_rows, plain_rows, kv_rows = [], [], [], [], []
    headline_rows, current_source = [], ""
    after_header = False
    for ln in lines:
        clean = _strip_decor(ln)
        if not clean or clean.startswith(("…", "...")) \
                or re.search(r"\band \d+ more\b", clean):
            continue
        m = re.match(r"^(\d{1,2})[.)]\s+(.+)$", clean)
        if m:
            body = m.group(2).strip()
            url = re.search(r"\[(https?://[^\]\s]+)\]", body)
            host = re.sub(r"^https?://", "", url.group(1)) \
                .split("/")[0] if url else ""
            title = re.sub(r"\s*\[[^\]]*\]\s*$", "", body)
            title = title.split(" — ")[0].strip() or body
            numbered_rows.append((host or f"#{m.group(1)}", title))
            # News summary shape: "1. BBC News [url]" then indented
            # "- headline [url]" bullets. The numbered line names
            # the source; the bullets are the actual headlines the
            # card must show (not just a list of site names).
            current_source = title if len(title) <= 40 else \
                (host or title)
            continue
        bullet = re.match(r"^[•\-*]\s+(.+)$", clean)
        body = bullet.group(1).strip() if bullet else clean
        if bullet and current_source and tool in ("web_research", ""):
            headline = re.sub(r"\s*\[[^\]]*\]\s*$", "", body).strip()
            if len(headline) >= 12:
                headline_rows.append((current_source, headline))
                continue
        # key=value token lines (network hands: interface=wlan0
        # state=up ipv4=... / dst=default gateway=... dev=...)
        kv = re.findall(r"(\w+)=([^\s]+)", body)
        if kv and body.split("=",1)[0].strip().isidentifier():
            d = dict(kv)
            label = d.get("interface") or d.get("dst") or kv[0][0]
            rest = " ".join(f"{k}={v}" for k, v in kv
                            if not (k in ("interface","dst") and v == label))
            kv_rows.append((label, rest or kv[0][1]))
            continue
        if re.search(r"\(source:[^)]*\):?$", body):
            continue  # "(source: ip):" header, not data
        if ":" in body:
            key, _, value = body.partition(":")
            key, value = key.strip(), value.strip()
            # A URL's scheme colon is not a key; a long "key" is a
            # sentence, not a label.
            if value and key and len(key) <= 40 \
                    and not key.lower().endswith(("http", "https")) \
                    and "://" not in key:
                colon_rows.append((key, value))
                continue
        if bullet:
            parts = body.split(None, 1)
            if len(parts) == 2 and len(parts[0]) <= DATA_CARD_KEY_MAX:
                bullet_rows.append((parts[0], parts[1]))
            continue
        if body.endswith(":") and ":" not in body[:-1]:
            after_header = True      # "Routes (2):" section header
            continue
        if after_header:
            # Plain section lines (routes: "default via 192.168.1.1
            # dev wlan0", "192.168.1.0/24 dev wlan0 scope link"):
            # key = first token, only when it looks like a label
            # (route/IP/interface), never a prose sentence.
            parts = body.split(None, 1)
            if len(parts) == 2 and len(parts[0]) <= DATA_CARD_KEY_MAX \
                    and re.fullmatch(r"[\w./-]+", parts[0]) \
                    and (any(c.isdigit() for c in parts[0])
                         or parts[0] in ("default", "local", "broadcast")):
                plain_rows.append((parts[0], parts[1]))
    if headline_rows:
        chosen = headline_rows
    elif tool in ("web_research", "web_read") and numbered_rows:
        chosen = numbered_rows
    elif kv_rows:
        chosen = kv_rows
    elif len(colon_rows) >= 2:
        chosen = colon_rows
    elif numbered_rows:
        chosen = numbered_rows
    elif colon_rows:
        chosen = colon_rows
    elif bullet_rows:
        chosen = bullet_rows
    else:
        chosen = plain_rows
    return sanitize_data_rows(chosen, max_rows)


def build_data_card(title, rows, category="", icon="", accent="",
                    tool="", args=None, dept="", feature_id="",
                    call_id="", detail="", presentation=None):
    """Data-card island event dict (kind="data_card").

    Category/icon/accent/animation/phase come from the taxonomy:
    explicit presentation > capability (dept="NET-04") > tool >
    department prefix > network-ish defaults. Rows are sanitized;
    an empty row set still builds (callers decide whether to emit),
    so tests can assert the cap/redaction contract directly."""
    pres = presentation if isinstance(presentation, dict) else None
    if pres is None and dept and "-" in str(dept):
        pres = capability_presentation(str(dept).upper())
    if pres is None and tool:
        pres = presentation_for_tool(tool, args or {})
    if pres is None and dept:
        pres = department_presentation(str(dept).upper())
    pres = pres or {}
    cat = category or pres.get("category") or "system"
    if cat not in _DATA_CATEGORIES:
        cat = "system"
    ic = icon or pres.get("icon") or "network"
    if ic not in ICONS:
        ic = "network"
    acc = accent or pres.get("accent") or "#38bdf8"
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(acc)):
        acc = "#38bdf8"
    phase = pres.get("phase")
    if not isinstance(phase, dict) or not phase:
        phase = phase_signature(
            feature_id or (f"tool:{tool}" if tool else "tool:data_card"),
            acc, str(dept or "").split("-")[0])
    return {
        "type": "island", "kind": "data_card", "category": cat,
        "title": _data_clean(title, 64) or "Data",
        "detail": _data_clean(detail, 140), "state": "done",
        "progress": 100, "done": 1, "total": 1, "value": "",
        "call_id": str(call_id or "")[:128],
        "tool": _data_clean(tool, 48), "duration_ms": -1,
        "icon": ic, "accent": acc,
        "animation": pres.get("animation")
                     if pres.get("animation") in ANIMATIONS else "pulse",
        "progress_style": pres.get("progress_style")
                          if pres.get("progress_style")
                          in PROGRESS_STYLES else "none",
        "done_title": _data_clean(pres.get("done_title"), 64),
        "fail_title": _data_clean(pres.get("fail_title"), 64),
        "dept": _data_clean(dept or pres.get("dept"), 16),
        "phase": phase,
        "rows": sanitize_data_rows(rows),
    }
