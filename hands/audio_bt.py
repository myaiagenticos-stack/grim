"""Grim audio + Bluetooth hands 🔊🔵 PipeWire/Pulse + BlueZ, text-only.

One entry point: action(action, target="", text="") -> str.
Sinks/sources/volumes/per-app streams/routing/mic mute via pactl
(wpctl fallback for default-device volume/mute when pactl is
absent); Bluetooth status/scan/devices/pair/connect/disconnect/
trust/untrust via bluetoothctl.

Contract (same as system_api):
- READ_ONLY actions never mutate; CONFIRM_ACTIONS (bt_pair,
  bt_untrust) must be confirmed by Grim's single permission gate
  first -- needs_confirm(action) says which. Volume/route/mute/
  connect/disconnect/trust/scan are reversible, no confirm.
- Absent tool/service: read-only -> "SKIP: ... not available ...",
  mutating -> "ERROR: ... not available ...". Never a fake success:
  mutations verify by read-back where feasible (volume %, default
  sink, mute state, Paired/Connected/Trusted) and say plainly
  when a read-back was not possible.
- Every command is an argv list, no shell. Sink/source names,
  stream indexes, volumes (0-100) and Bluetooth MACs are strictly
  validated BEFORE any command runs; injection is rejected.
- record_audio_note is info-only: it records nothing and points
  at the system record path. audio_test_info likewise only
  reports the default devices a test would use.
- Outputs are parsed to a short human summary, capped at 1200.
- _runner(cmd, timeout) -> (rc, out, err) is module-level and
  patchable for tests; default is subprocess, list-only, timeout,
  DISPLAY env.
"""
import os
import re
import subprocess

ACTIONS = (
    "audio_status", "sinks_list", "sources_list",
    "sink_volume", "source_volume",
    "app_volume_list", "app_volume_set", "audio_route",
    "mic_mute", "mic_unmute",
    "bt_status", "bt_scan", "bt_devices",
    "bt_pair", "bt_connect", "bt_disconnect",
    "bt_trust", "bt_untrust",
    "audio_test_info", "record_audio_note",
)

READ_ONLY = frozenset({
    "audio_status", "sinks_list", "sources_list", "app_volume_list",
    "bt_status", "bt_devices", "audio_test_info", "record_audio_note",
})

# Caller must confirm (Grim gate) before running these.
CONFIRM_ACTIONS = frozenset({"bt_pair", "bt_untrust"})

_MAX_LEN = 1200
_MAX_ITEMS = 20


def needs_confirm(action) -> bool:
    """True if the caller must get user confirmation first."""
    return str(action or "").strip().lower() in CONFIRM_ACTIONS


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
    r"command not found|no such file or directory|"
    r"connection refused|connection failure|failed to connect|"
    r"unable to connect|server is not running|no such entity|"
    r"no default controller|bluetooth.*not available|"
    r"org\.bluez\.error\.notready|not powered",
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
    return f"ERROR: invalid {kind} {target!r} (rejected, nothing run)"


# --- validation --------------------------------------------------------
_DEVICE = re.compile(
    r"(?:@DEFAULT_(?:SINK|SOURCE)@|[0-9]{1,6}|"
    r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,127})")
_MAC = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")
_STREAM = re.compile(r"[0-9]{1,9}")


def _device(target, default):
    """Validated sink/source name/index, '' -> default, else None."""
    t = str(target or "").strip()
    if not t:
        return default
    return t if _DEVICE.fullmatch(t) else None


def _mac(target):
    t = str(target or "").strip()
    return t.upper() if _MAC.fullmatch(t) else None


def _volume(text):
    """'50' / '50%' -> 50 (0-100), else None."""
    t = str(text or "").strip().rstrip("%").strip()
    if not re.fullmatch(r"[0-9]{1,3}", t):
        return None
    v = int(t)
    return v if 0 <= v <= 100 else None


# --- pactl parsing -----------------------------------------------------
def _pactl_info():
    rc, out, err = _run(["pactl", "info"])
    if rc != 0:
        return None, (rc, out, err)
    info = {}
    for line in out.splitlines():
        key, _, val = line.partition(":")
        if val.strip():
            info[key.strip()] = val.strip()
    return info, None


def _short_devices(kind):
    """pactl list short sinks|sources -> [(index, name, state)]."""
    rc, out, err = _run(["pactl", "list", "short", kind])
    if rc != 0:
        return None, (rc, out, err)
    rows = []
    for line in out.splitlines():
        f = line.split("\t")
        if len(f) >= 2 and f[0].strip().isdigit():
            rows.append((f[0].strip(), f[1].strip(),
                         f[-1].strip() if len(f) >= 5 else ""))
    return rows, None


def _audio_status():
    info, fail = _pactl_info()
    if info is None:
        return _fail("audio server (pactl)", *fail, read_only=True)
    parts = []
    if info.get("Server Name"):
        parts.append(f"server: {info['Server Name']}")
    if info.get("Default Sink"):
        parts.append(f"default sink: {info['Default Sink']}")
    if info.get("Default Source"):
        parts.append(f"default source: {info['Default Source']}")
    sinks, _f = _short_devices("sinks")
    sources, _f = _short_devices("sources")
    if sinks is not None:
        parts.append(f"{len(sinks)} sink(s)")
    if sources is not None:
        parts.append(f"{len(sources)} source(s)")
    if not parts:
        return ("SKIP: audio status not available on this system "
                "(pactl info was empty)")
    return _cap("🔊 Audio — " + "; ".join(parts))


def _devices_list(kind, icon, label):
    rows, fail = _short_devices(kind)
    if rows is None:
        return _fail(f"{label} (pactl)", *fail, read_only=True)
    info, _f = _pactl_info()
    default = (info or {}).get(
        "Default Sink" if kind == "sinks" else "Default Source", "")
    if not rows:
        return f"SKIP: {label} not available on this system " \
               f"(pactl reports no {kind})"
    lines = [f"{name}" + (" (default)" if name == default else "")
             + (f" — {state}" if state else "")
             + f" [#{idx}]" for idx, name, state in rows]
    return _cap(f"{icon} {label} ({len(rows)}):\n" + _items(lines))


# --- volumes -----------------------------------------------------------
def _wpctl_volume(kind, vol):
    """wpctl fallback, default device only. Returns str or None."""
    dev = "@DEFAULT_AUDIO_SINK@" if kind == "sink" \
        else "@DEFAULT_AUDIO_SOURCE@"
    rc, out, err = _run(["wpctl", "set-volume", dev, f"{vol / 100:.2f}"])
    if rc != 0:
        return None
    rc2, out2, _e = _run(["wpctl", "get-volume", dev])
    m = re.search(r"Volume:\s*([\d.]+)", out2)
    if rc2 == 0 and m:
        got = round(float(m.group(1)) * 100)
        if abs(got - vol) > 2:
            return (f"ERROR: {kind} volume did not stick — wanted "
                    f"{vol}%, wpctl reads back {got}%.")
        return f"🔊 {kind.capitalize()} volume set to {got}% " \
               "(verified via wpctl)."
    return f"🔊 {kind.capitalize()} volume set to {vol}% via wpctl " \
           "(read-back unavailable, unverified)."


def _set_volume(kind, target, text):
    vol = _volume(text)
    if vol is None:
        return _bad(f"{kind} volume (0-100)", text)
    dev = _device(target, f"@DEFAULT_{kind.upper()}@")
    if dev is None:
        return _bad(f"{kind} name", target)
    rc, out, err = _run(["pactl", f"set-{kind}-volume", dev, f"{vol}%"])
    if rc != 0:
        if _is_absent(rc, out, err) and dev.startswith("@DEFAULT"):
            fallback = _wpctl_volume(kind, vol)
            if fallback:
                return fallback
        return _fail(f"pactl set {kind} volume", rc, out, err,
                     read_only=False)
    rc2, out2, _e = _run(["pactl", f"get-{kind}-volume", dev])
    m = re.search(r"(\d+)%", out2)
    icon = "🔊" if kind == "sink" else "🎙️"
    if rc2 == 0 and m:
        got = int(m.group(1))
        if abs(got - vol) > 2:
            return (f"ERROR: {kind} volume for {dev} did not stick "
                    f"— wanted {vol}%, pactl reads back {got}%.")
        return f"{icon} {kind.capitalize()} volume ({dev}) set to " \
               f"{got}% (verified)."
    return (f"{icon} {kind.capitalize()} volume ({dev}) set to "
            f"{vol}% (read-back unavailable, unverified).")


def _sink_inputs():
    """pactl list sink-inputs -> [{index, name, volume}]."""
    rc, out, err = _run(["pactl", "list", "sink-inputs"], timeout=20)
    if rc != 0:
        return None, (rc, out, err)
    apps, current = [], None
    for line in out.splitlines():
        m = re.match(r"Sink Input #(\d+)", line.strip())
        if m:
            current = {"index": m.group(1), "name": "?", "volume": None}
            apps.append(current)
            continue
        if current is None:
            continue
        m = re.search(r'application\.name\s*=\s*"([^"]+)"', line)
        if m:
            current["name"] = m.group(1)
        m = re.match(r"\s*Volume:.*?(\d+)%", line)
        if m and current["volume"] is None:
            current["volume"] = int(m.group(1))
    return apps, None


def _app_volume_list():
    apps, fail = _sink_inputs()
    if apps is None:
        return _fail("app volumes (pactl)", *fail, read_only=True)
    if not apps:
        return "🔊 App volumes: no app is playing audio right now."
    lines = [f"{a['name']} — "
             + (f"{a['volume']}%" if a["volume"] is not None else "?")
             + f" [stream {a['index']}]" for a in apps]
    return _cap(f"🔊 App volumes ({len(apps)} stream(s)):\n"
                + _items(lines))


def _app_volume_set(target, text):
    stream = str(target or "").strip()
    if not _STREAM.fullmatch(stream):
        return _bad("app stream index (number from app_volume_list)",
                    target)
    vol = _volume(text)
    if vol is None:
        return _bad("app volume (0-100)", text)
    rc, out, err = _run(["pactl", "set-sink-input-volume", stream,
                         f"{vol}%"])
    if rc != 0:
        return _fail(f"pactl set app volume stream {stream}", rc, out,
                     err, read_only=False)
    apps, _f = _sink_inputs()  # verify read-back
    if apps is not None:
        match = next((a for a in apps if a["index"] == stream), None)
        if match is None:
            return (f"🔊 App stream {stream} volume set to {vol}%, "
                    "but the stream ended before read-back "
                    "(unverified).")
        if match["volume"] is not None \
                and abs(match["volume"] - vol) > 2:
            return (f"ERROR: app volume for stream {stream} did not "
                    f"stick — wanted {vol}%, pactl reads back "
                    f"{match['volume']}%.")
        return (f"🔊 App volume ({match['name']}, stream {stream}) "
                f"set to {vol}% (verified).")
    return (f"🔊 App stream {stream} volume set to {vol}% "
            "(read-back unavailable, unverified).")


def _audio_route(target):
    sink = _device(target, "")
    if not sink or sink.startswith("@DEFAULT"):
        return _bad("sink name (from sinks_list)", target)
    rc, out, err = _run(["pactl", "set-default-sink", sink])
    if rc != 0:
        return _fail(f"pactl set default sink {sink}", rc, out, err,
                     read_only=False)
    moved, failed = 0, 0  # move live streams so sound actually moves
    rc2, out2, _e = _run(["pactl", "list", "short", "sink-inputs"])
    if rc2 == 0:
        for line in out2.splitlines():
            idx = line.split("\t")[0].strip()
            if idx.isdigit():
                rc3, _o, _e3 = _run(["pactl", "move-sink-input", idx,
                                     sink])
                moved, failed = (moved + 1, failed) if rc3 == 0 \
                    else (moved, failed + 1)
    info, _f = _pactl_info()  # verify read-back
    if info is not None and info.get("Default Sink") \
            and info["Default Sink"] != sink:
        return (f"ERROR: default sink did not stick — wanted {sink}, "
                f"pactl reports {info['Default Sink']}.")
    note = f"; moved {moved} playing stream(s)" if moved else ""
    if failed:
        note += f"; {failed} stream(s) could not be moved"
    verified = " (verified)" if info is not None else \
        " (read-back unavailable, unverified)"
    return _cap(f"🔊 Audio routed to {sink}{note}{verified}.")


def _mic_mute(mute, target):
    dev = _device(target, "@DEFAULT_SOURCE@")
    if dev is None:
        return _bad("source name", target)
    verb = "mute" if mute else "unmute"
    rc, out, err = _run(["pactl", "set-source-mute", dev,
                         "1" if mute else "0"])
    if rc != 0:
        if _is_absent(rc, out, err) and dev.startswith("@DEFAULT"):
            rcw, _ow, _ew = _run(["wpctl", "set-mute",
                                  "@DEFAULT_AUDIO_SOURCE@",
                                  "1" if mute else "0"])
            if rcw == 0:
                rc2, out2, _e = _run(["wpctl", "get-volume",
                                      "@DEFAULT_AUDIO_SOURCE@"])
                state = "MUTED" in out2.upper()
                if rc2 == 0 and state != mute:
                    return (f"ERROR: mic {verb} did not stick — wpctl "
                            f"still reports muted={state}.")
                return (f"🎙️ Microphone {verb}d via wpctl"
                        + (" (verified)." if rc2 == 0 else
                           " (read-back unavailable, unverified)."))
        return _fail(f"pactl mic {verb}", rc, out, err, read_only=False)
    rc2, out2, _e = _run(["pactl", "get-source-mute", dev])
    m = re.search(r"Mute:\s*(yes|no)", out2, re.I)
    if rc2 == 0 and m:
        state = m.group(1).lower() == "yes"
        if state != mute:
            return (f"ERROR: mic {verb} did not stick — pactl still "
                    f"reports Mute: {m.group(1)}.")
        return f"🎙️ Microphone ({dev}) {verb}d (verified)."
    return (f"🎙️ Microphone ({dev}) {verb}d "
            "(read-back unavailable, unverified).")


# --- Bluetooth ---------------------------------------------------------
def _bt_devices_parse(out):
    devs = []
    for line in out.splitlines():
        # 'Device MAC Name', scan adds '[NEW] '/'[CHG] ' prefixes.
        m = re.match(r"(?:\[(?:NEW|CHG|DEL)\]\s*)?Device\s+"
                     r"((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})"
                     r"\s*(.*)", line.strip())
        if m:
            devs.append((m.group(1).upper(), m.group(2).strip()))
    return devs


def _bt_status():
    rc, out, err = _run(["bluetoothctl", "show"], timeout=20)
    if rc != 0 or "No default controller" in f"{out}{err}":
        return _fail("Bluetooth (bluetoothctl)", rc or 1, out, err,
                     read_only=True)
    def field(name):
        m = re.search(rf"^\s*{name}:\s*(.+)$", out, re.M)
        return m.group(1).strip() if m else None
    ctrl = re.search(r"^Controller\s+((?:[0-9A-Fa-f]{2}:){5}"
                     r"[0-9A-Fa-f]{2})", out, re.M)
    parts = [p for p in (
        f"name: {field('Name')}" if field("Name") else None,
        f"address: {ctrl.group(1).upper()}" if ctrl else None,
        f"powered: {field('Powered')}" if field("Powered") else None,
        f"discoverable: {field('Discoverable')}"
        if field("Discoverable") else None,
        f"discovering: {field('Discovering')}"
        if field("Discovering") else None) if p]
    if not parts:
        return ("SKIP: Bluetooth not available on this system "
                "(bluetoothctl show gave no controller info)")
    return _cap("🔵 Bluetooth — " + "; ".join(parts))


def _bt_devices():
    rc, out, err = _run(["bluetoothctl", "devices"], timeout=20)
    if rc != 0:
        return _fail("Bluetooth devices (bluetoothctl)", rc, out, err,
                     read_only=True)
    devs = _bt_devices_parse(out)
    if not devs:
        return ("🔵 Bluetooth devices: none known yet "
                "(run bt_scan to discover).")
    rc2, paired_out, _e = _run(["bluetoothctl", "devices", "Paired"],
                               timeout=20)
    paired = {mac for mac, _n in _bt_devices_parse(paired_out)} \
        if rc2 == 0 else set()
    lines = [f"{name or 'unknown'} [{mac}]"
             + (" (paired)" if mac in paired else "")
             for mac, name in devs]
    return _cap(f"🔵 Bluetooth devices ({len(devs)}):\n"
                + _items(lines))


def _bt_scan():
    rc, out, err = _run(["bluetoothctl", "--timeout", "8", "scan", "on"],
                        timeout=30)
    text = f"{out}\n{err}"
    if rc != 0 and not _bt_devices_parse(out):
        return _fail("Bluetooth scan (bluetoothctl)", rc, out, err,
                     read_only=False)
    found = _bt_devices_parse(out)
    if not found:  # scan output shape varies; list what is known now
        rc2, out2, _e = _run(["bluetoothctl", "devices"], timeout=20)
        found = _bt_devices_parse(out2) if rc2 == 0 else []
    if not found:
        return ("🔵 Bluetooth scan finished (8s): no devices found "
                "nearby.")
    lines = [f"{name or 'unknown'} [{mac}]" for mac, name in found]
    return _cap(f"🔵 Bluetooth scan found ({len(found)}):\n"
                + _items(lines))


_BT_VERIFY = {"pair": ("Paired", "paired"),
              "connect": ("Connected", "connected"),
              "disconnect": ("Connected", "disconnected"),
              "trust": ("Trusted", "trusted"),
              "untrust": ("Trusted", "untrusted")}


def _bt_change(verb, target):
    mac = _mac(target)
    if mac is None:
        return _bad("Bluetooth MAC (AA:BB:CC:DD:EE:FF)", target)
    timeout = 60 if verb in ("pair", "connect") else 30
    rc, out, err = _run(["bluetoothctl", verb, mac], timeout=timeout)
    text = f"{out}\n{err}"
    already = re.search(r"already (paired|connected|trusted)",
                        text, re.I)
    failed = re.search(r"failed|error|not available|"
                       r"org\.bluez\.error", text, re.I)
    if (rc != 0 or failed) and not already:
        return _fail(f"Bluetooth {verb} {mac}", rc or 1, out, err,
                     read_only=False)
    field, done = _BT_VERIFY[verb]
    want_yes = verb not in ("disconnect", "untrust")
    rc2, info, _e = _run(["bluetoothctl", "info", mac], timeout=20)
    m = re.search(rf"^\s*{field}:\s*(yes|no)", info, re.M | re.I)
    if rc2 == 0 and m:
        state = m.group(1).lower() == "yes"
        if state != want_yes:
            return (f"ERROR: Bluetooth {verb} {mac} did not stick — "
                    f"{field}: {m.group(1)}.")
        return f"🔵 Bluetooth device {mac} {done} (verified)."
    return (f"🔵 Bluetooth {verb} sent for {mac} "
            "(read-back unavailable, unverified).")


# --- info-only ---------------------------------------------------------
def _audio_test_info():
    info, fail = _pactl_info()
    if info is None:
        return _fail("audio test info (pactl)", *fail, read_only=True)
    sink = info.get("Default Sink", "unknown")
    source = info.get("Default Source", "unknown")
    return _cap(
        f"🔊 Audio test info — default sink: {sink}; default source: "
        f"{source}. Grim does not blast a test tone unasked: say "
        "'test speakers' and the system hands run speaker-test on "
        "that sink, or 'test mic' to record a few seconds from that "
        "source and play it back.")


def _record_audio_note():
    # Info only by design: recording belongs to the system record
    # path (with its own duration/consent handling), never here.
    return ("🎙️ Recording is handled by the system record action, "
            "not audio_bt: ask Grim to 'record audio' (system hands, "
            "parecord/arecord with a set duration and a saved file "
            "path). Nothing was recorded by this note.")


# --- dispatch ----------------------------------------------------------
def action(action, target="", text="") -> str:
    a = str(action or "").strip().lower()
    t = str(target or "").strip()
    if a == "audio_status":
        return _audio_status()
    if a == "sinks_list":
        return _devices_list("sinks", "🔊", "Output sinks")
    if a == "sources_list":
        return _devices_list("sources", "🎙️", "Input sources")
    if a == "sink_volume":
        return _set_volume("sink", t, text)
    if a == "source_volume":
        return _set_volume("source", t, text)
    if a == "app_volume_list":
        return _app_volume_list()
    if a == "app_volume_set":
        return _app_volume_set(t, text)
    if a == "audio_route":
        return _audio_route(t)
    if a == "mic_mute":
        return _mic_mute(True, t)
    if a == "mic_unmute":
        return _mic_mute(False, t)
    if a == "bt_status":
        return _bt_status()
    if a == "bt_scan":
        return _bt_scan()
    if a == "bt_devices":
        return _bt_devices()
    if a == "bt_pair":
        return _bt_change("pair", t)
    if a == "bt_connect":
        return _bt_change("connect", t)
    if a == "bt_disconnect":
        return _bt_change("disconnect", t)
    if a == "bt_trust":
        return _bt_change("trust", t)
    if a == "bt_untrust":
        return _bt_change("untrust", t)
    if a == "audio_test_info":
        return _audio_test_info()
    if a == "record_audio_note":
        return _record_audio_note()
    return (f"ERROR: unknown audio_bt action {a!r}. Use: "
            + "/".join(ACTIONS))
