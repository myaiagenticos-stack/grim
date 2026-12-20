"""Grim extras 💀 Routines, Watchdog, Self-test, Reminders."""
import math, os, re, shutil, subprocess, threading, time

def _run(cmd, timeout=8):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")})
        if r.returncode != 0:
            return f"ERROR: {(r.stderr or r.stdout or '').strip()[:200]}"
        return (r.stdout or "").strip()
    except Exception as e:
        return f"ERROR: {e}"

# ---------- ⏰ Routines ----------
# dnd/brightness: movie + night really dim + silence banners (via
# system_hands, verified there). vpn: launching the Proton app is
# NOT a connected tunnel — routine() checks nmcli active VPN and
# says so honestly when it cannot verify one.
ROUTINES = {
    "work":   {"apps": ["protonvpn-app", "grim-browser", "gnome-terminal"],
               "volume": "50", "vpn": True,
               "say": "Work mode. Grim browser, terminal, VPN app. No mercy."},
    "movie":  {"apps": ["vlc"], "volume": "80", "dnd": True,
               "brightness": "30",
               "say": "Movie mode. Dim, Do Not Disturb, volume up."},
    "music":  {"apps": ["grim-browser"], "volume": "70",
               "say": "Music mode. Say the song name."},
    "study":  {"apps": ["grim-browser", "mousepad"], "volume": "30",
               "say": "Study mode. Quiet. Focus."},
    "night":  {"apps": [], "volume": "20", "dnd": True,
               "brightness": "10",
               "say": "Night mode. Dim, Do Not Disturb, soft volume. Sleep soon, mortal."},
    "hacking": {"apps": ["protonvpn-app", "gnome-terminal", "grim-browser"],
                "volume": "40", "vpn": True,
                "say": "Hacking mode. VPN app first. Stay legal, Mirza."},
}
_ROUTINE_ALIASES = {"movienight": "movie", "film": "movie",
                    "goodnight": "night", "sleep": "night",
                    "bedtime": "night"}

def _vpn_status() -> str:
    """Honest VPN state from NetworkManager active connections."""
    out = _run(["nmcli", "-t", "-f", "TYPE,NAME", "connection",
                "show", "--active"])
    if out.startswith("ERROR"):
        return "VPN NOT verified (nmcli check failed) — connect it in the Proton app"
    for line in out.splitlines():
        typ, _, name = line.partition(":")
        if typ.strip().lower() in ("vpn", "wireguard"):
            return f"VPN active: {name.strip() or typ.strip()} (nmcli verified)"
    return ("VPN app opened but NO active VPN tunnel verified — "
            "press Connect in Proton VPN")

def routine(name: str) -> str:
    key = re.sub(r"[^a-z]", "", (name or "").lower().replace("mode", ""))
    key = _ROUTINE_ALIASES.get(key, key)
    r = ROUTINES.get(key)
    if not r:
        return (f"ERROR: unknown routine '{name}'. Use: "
                f"{', '.join(ROUTINES)} (movie night = movie)")
    from hands import rust_hands, system_hands
    done = []
    for app in r["apps"]:
        try:
            out = rust_hands.action("launch", app)
        except Exception as e:
            out = f"ERROR: {e}"
        done.append(f"{app}: {'ok' if 'error' not in out.lower() else out[:60]}")
    if r.get("vpn"):
        done.append(_vpn_status())
    if r.get("dnd"):
        out = system_hands.action("dnd", "on")
        done.append("DND on" if not out.startswith("ERROR")
                    else f"DND FAILED {out[:60]}")
    if r.get("brightness"):
        out = system_hands.action("brightness", r["brightness"])
        done.append(f"brightness {r['brightness']}%"
                    if not out.startswith("ERROR")
                    else f"brightness FAILED {out[:60]}")
    vol = rust_hands.action("volume", r["volume"])
    done.append(f"volume {r['volume']}" + ("" if "error" not in vol.lower() else f" FAILED {vol[:40]}"))
    return r["say"] + " [" + "; ".join(done) + "]"

# ---------- 🔔 Watchdog ----------
def watchdog() -> str:
    warns = []
    # battery
    for bat in ("/sys/class/power_supply/BAT0", "/sys/class/power_supply/BAT1"):
        try:
            cap = int(open(f"{bat}/capacity").read())
            status = open(f"{bat}/status").read().strip()
            if cap <= 20 and status != "Charging":
                warns.append(f"🔋 Battery low: {cap}% ({status})")
        except Exception:
            continue
    # disk
    try:
        u = shutil.disk_usage(os.path.expanduser("~"))
        free_gb = u.free / 1e9
        if free_gb < 10:
            warns.append(f"💾 Disk low: {free_gb:.1f} GB free")
    except Exception:
        pass
    # failed services
    out = _run(["systemctl", "--failed", "--no-legend", "--plain"])
    if out.startswith("ERROR"):
        warns.append(f"⚠️ Service check failed: {out[:80]}")
    else:
        failed = [l.split()[0] for l in out.splitlines() if l.strip()]
        if failed:
            warns.append(f"⚠️ Failed services: {', '.join(failed[:5])}")
    # apt updates (cached list, no network)
    out = _run(["apt", "list", "--upgradable"], timeout=15)
    if out.startswith("ERROR"):
        warns.append(f"⚠️ Update check failed: {out[:80]}")
    else:
        n = len([l for l in out.splitlines() if "/" in l and "Listing" not in l])
        if n:
            warns.append(f"📦 Updates ready: {n} packages")
    return "\n".join(warns) if warns else "✅ All quiet. Battery, disk, services, updates fine."

# ---------- 🧪 Self-test ----------
# Complete apt list for Grim core + system hands (voice, AT-SPI,
# X11 hands, capture/record, radios/power, speech/notify).
# brightnessctl deliberately absent: logind is primary, it is an
# optional fallback. Converter engines (pandoc, libreoffice,
# imagemagick, poppler-utils, ghostscript) are optional extras.
SYSTEM_APT_DEPS = (
    "libportaudio2", "portaudio19-dev", "python3-venv",
    "python3-pyatspi", "at-spi2-core", "libegl1", "libxcb-cursor0",
    "xdotool", "wmctrl", "xclip", "x11-xserver-utils",
    "libglib2.0-bin", "gnome-screenshot", "scrot", "imagemagick", "ffmpeg",
    "pulseaudio-utils", "playerctl", "libnotify-bin",
    "speech-dispatcher", "espeak-ng", "network-manager", "bluez",
    "power-profiles-daemon", "upower",
)

def _mic_lines(pactl_out):
    # ANY real source counts: the first line is often a .monitor of
    # the speakers, with the actual mic listed after it.
    return [l for l in (pactl_out or "").splitlines()
            if l.strip() and "monitor" not in l.lower()
            and not l.startswith("ERROR")]

def _mic_present(pactl_out) -> bool:
    return bool(_mic_lines(pactl_out)) and \
        not (pactl_out or "").startswith("ERROR")

def _mic_name(pactl_out) -> str:
    lines = _mic_lines(pactl_out)
    parts = lines[0].split() if lines else []
    return parts[1] if len(parts) > 1 else ""

def self_test() -> str:
    checks = []
    def chk(name, ok, detail=""):
        checks.append(f"{'✅' if ok else '❌'} {name}" + (f" ({detail})" if detail else ""))
    try:
        from core import harness as _h
        chk("Grim harness", bool(_h.list_tools()),
            f"{len(_h.list_tools())} tool(s) registered, allowlist shell")
    except Exception as e:
        chk("Grim harness", False, str(e)[:60])
    from hands import rust_hands
    chk("Rust X11 hands", rust_hands.available())
    chk("xdotool/wmctrl", bool(shutil.which("xdotool") and shutil.which("wmctrl")))
    from hands import browser_hands
    chk("Grim local Chromium", bool(browser_hands.chromium_path()), "first browser use runs agent-browser install")
    try:
        import playwright  # noqa
        chk("Playwright", True)
    except ImportError:
        chk("Playwright", False, "Grim will auto-install on first browser use")
    mic = _run(["pactl", "list", "short", "sources"])
    chk("Microphone", _mic_present(mic), _mic_name(mic))
    try:
        from core.fast_memory import FastMemory
        m = FastMemory(os.path.expanduser("~/.local/share/grim/selftest.db"))
        m.remember("selftest", "alive"); ok = m.recall("selftest") == "alive"
        m.close(); chk("Fast memory", ok)
    except Exception as e:
        chk("Fast memory", False, str(e)[:60])
    try:
        from core import diary as _d
        os.makedirs(_d.BASE, mode=0o700, exist_ok=True)
        chk("Diary", os.access(_d.BASE, os.W_OK))
    except Exception as e:
        chk("Diary", False, str(e)[:60])
    try:
        from core import deps as _deps
        # brightnessctl is NOT required: logind SetBrightness is the
        # primary path; brightnessctl is only a fallback.
        missing = [m for m in _deps.missing_system_deps()
                   if m != "brightnessctl"]
        chk("System deps", not missing,
            "missing: " + ", ".join(missing) +
            " — sudo apt install -y " + " ".join(SYSTEM_APT_DEPS)
            if missing else
            "brightnessctl optional (logind brightness primary)")
        chk("grim-helper (self-heal)", _deps.helper_installed(), "" if _deps.helper_installed() else "run ./scripts/install-helper.sh once")
        cap = _deps.capture_tools_status()
        chk("Screenshot/record tools", bool(cap.get("screenshot_ready")),
            ", ".join(f"{k}={'yes' if v else 'no'}" for k, v in cap.items()
                      if k not in ("screenshot_ready", "record_ready")))
    except Exception as e:
        chk("System deps", False, str(e)[:60])
    bad = sum(1 for c in checks if c.startswith("❌"))
    tail = "All systems alive. Sadly. 💀" if bad == 0 else f"{bad} problem(s). Fix me, Mirza."
    return "\n".join(checks) + "\n" + tail

# ---------- 🗓️ Reminders + timers (exact time, persistent, speaks) ----------
import datetime, json
_reminders: dict[int, dict] = {}
_next_id = 1
MAX_REMINDER_SECONDS = 365 * 86400  # <= 1 year, hard cap
MAX_REMINDERS = 100
MAX_REMINDER_TEXT = 500
_lock = threading.Lock()
_STORE = os.path.expanduser("~/.local/share/grim/reminders.json")

_WORD_NUMS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
              "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
              "eleven": 11, "twelve": 12, "fifteen": 15,
              "twenty": 20, "thirty": 30, "forty": 40, "sixty": 60,
              "ninety": 90, "a": 1, "an": 1}

def parse_duration(text: str) -> int:
    """Seconds from '1h30m', '1 hour 30 minutes', 'half hour',
    'half an hour', 'an hour', 'five minutes', '90s'. Bare number
    = minutes (reminder convention). Negative -> 0."""
    t = (text or "").lower()
    if re.search(r"-\s*\d", t):
        return 0
    total = 0.0
    if re.search(r"half\s+(an\s+)?hour", t):
        total += 1800
        t = re.sub(r"half\s+(an\s+)?hour", " ", t)
    if re.search(r"quarter\s+(of\s+an\s+)?hour", t):
        total += 900
        t = re.sub(r"quarter\s+(of\s+an\s+)?hour", " ", t)
    for word, n in _WORD_NUMS.items():
        t = re.sub(rf"\b{word}\b(?=\s*(?:days?|weeks?|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)(?![a-z]))",
                   str(n), t)
    for num, unit in re.findall(
            r"(\d+(?:\.\d+)?)\s*(days?|weeks?|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)(?![a-z])", t):
        n = float(num)
        total += n * (86400 if unit.startswith(("day", "week")) else
                      3600 if unit.startswith("h") else
                      60 if unit.startswith("m") else 1) * (7 if unit.startswith("week") else 1)
    if total == 0 and t.strip().isdigit():
        total = int(t.strip()) * 60
    if not math.isfinite(total):
        return MAX_REMINDER_SECONDS + 1
    if total > MAX_REMINDER_SECONDS:
        # Sentinel above the cap: remind()/parse_when reject it,
        # record-duration callers clamp it down themselves.
        return MAX_REMINDER_SECONDS + 1
    return int(total)

def parse_when(text: str) -> float:
    """Epoch for 'in 1h30m' / 'half hour' / 'at 3' / 'at 3:30 pm' /
    'tomorrow at 3' / 'tomorrow 9am' / 'tomorrow' (09:00). 0 = bad.
    Bare 'at 3' = next 3 o'clock today (03:00 or 15:00, whichever
    comes first); if both passed, tomorrow 15:00 — remind() confirms
    the full date+time so a wrong guess is visible immediately."""
    t = (text or "").strip().lower()
    now = datetime.datetime.now()
    tomorrow = "tomorrow" in t
    m = re.search(r"(?:at\s+)?(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?\s*(am|pm)\b", t) or \
        re.search(r"at\s+(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?\b", t) or \
        re.fullmatch(r"(\d{1,2}):(\d{2})", t)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        sec = int(m.group(3) or 0) if m.lastindex and m.lastindex >= 3 else 0
        ampm = m.group(4) if m.lastindex and m.lastindex >= 4 else None
        if minute > 59 or sec > 59 or hour > 23 or (ampm and not 1 <= hour <= 12):
            return 0
        base = (now + datetime.timedelta(days=1)) if tomorrow else now
        if ampm:
            h = hour % 12 + (12 if ampm == "pm" else 0)
            due = base.replace(hour=h, minute=minute, second=sec,
                               microsecond=0)
            if not tomorrow and due <= now:
                due += datetime.timedelta(days=1)
            return due.timestamp()
        if hour > 12 or minute or sec:
            due = base.replace(hour=hour, minute=minute, second=sec,
                               microsecond=0)
            if not tomorrow and due <= now:
                due += datetime.timedelta(days=1)
            return due.timestamp()
        # bare 'at 3' / 'at 12': ambiguous AM/PM, pick next today
        candidates = [base.replace(hour=h, minute=0, second=0,
                                   microsecond=0)
                      for h in (hour % 12, hour % 12 + 12)]
        if tomorrow:
            return candidates[1].timestamp()  # 'tomorrow at 3' = 15:00
        for due in candidates:
            if due > now:
                return due.timestamp()
        return (candidates[1] + datetime.timedelta(days=1)).timestamp()
    if tomorrow:
        rest = t.replace("tomorrow", " ").strip(" ,")
        if not rest:
            due = (now + datetime.timedelta(days=1)).replace(
                hour=9, minute=0, second=0, microsecond=0)
            return due.timestamp()
        secs = parse_duration(rest)
        if 0 < secs <= MAX_REMINDER_SECONDS:
            base = (now + datetime.timedelta(days=1)).replace(
                hour=9, minute=0, second=0, microsecond=0)
            return base.timestamp() + secs
        return 0
    secs = parse_duration(t)
    if secs <= 0 or secs > MAX_REMINDER_SECONDS:
        return 0
    at = time.time() + secs
    return at if math.isfinite(at) else 0

def _save():
    os.makedirs(os.path.dirname(_STORE), mode=0o700, exist_ok=True)
    data = [{"id": i, "text": r["text"], "at": r["at"]}
            for i, r in _reminders.items()]
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(_STORE), suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, _STORE)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)

def _arm(rid, extra_delay=0.0):
    delay = max(0, _reminders[rid]["at"] - time.time()) + extra_delay
    delay = min(delay, MAX_REMINDER_SECONDS + 3600)
    timer = threading.Timer(delay, _fire, args=(rid,))
    timer.daemon = True
    _reminders[rid]["timer"] = timer
    timer.start()

def restore_reminders():
    """Call on Grim start: reload saved reminders, fire overdue ones."""
    global _next_id
    if os.path.islink(_STORE):
        return "No saved reminders (store is a symlink; refused)."
    try:
        with open(_STORE) as fh:
            data = json.load(fh)
        if not isinstance(data, list):
            return "No saved reminders."
    except Exception:
        return "No saved reminders."
    n = overdue = 0
    now = time.time()
    rows = []
    for r in data[:MAX_REMINDERS * 2]:
        try:
            at, rid, txt = float(r["at"]), int(r["id"]), str(r["text"])
        except Exception:
            continue
        if not math.isfinite(at) or rid <= 0 or not txt.strip() \
                or len(txt) > MAX_REMINDER_TEXT \
                or at > now + MAX_REMINDER_SECONDS:
            continue  # capped/invalid saved rows never arm a timer
        rows.append((at, rid, txt))
    with _lock:
        for at, rid, txt in sorted(rows):  # oldest due first
            if rid in _reminders or len(_reminders) >= MAX_REMINDERS:
                continue
            _reminders[rid] = {"text": txt, "at": at}
            _next_id = max(_next_id, rid + 1)
            # Overdue reminders STAGGER 5s apart instead of all
            # speaking/notifying in the same instant on startup.
            stagger = overdue * 5.0 if at <= now else 0.0
            if at <= now:
                overdue += 1
            _arm(rid, extra_delay=stagger); n += 1
    return (f"Restored {n} reminder(s)"
            + (f", {overdue} overdue (staggered 5s apart)." if overdue
               else "."))

def remind(text: str, when: str) -> str:
    global _next_id
    text = str(text or "").strip()
    if not text:
        return "ERROR: reminder text empty."
    if len(text) > MAX_REMINDER_TEXT:
        return (f"ERROR: reminder text too long "
                f"({len(text)} > {MAX_REMINDER_TEXT} chars).")
    at = parse_when(when)
    if not math.isfinite(at) or at <= time.time():
        return "ERROR: tell me when, e.g. '5 minutes later' or 'at 3:30 pm'."
    if at > time.time() + MAX_REMINDER_SECONDS:
        return "ERROR: reminder too far ahead (max 1 year)."
    with _lock:
        if len(_reminders) >= MAX_REMINDERS:
            return (f"ERROR: too many reminders "
                    f"({MAX_REMINDERS} max); cancel one first.")
        rid = _next_id; _next_id += 1
        _reminders[rid] = {"text": text, "at": at}
        try:
            _save()
        except OSError as e:
            _reminders.pop(rid, None)
            return f"ERROR: could not save reminder: {e}"
        _arm(rid)
    # Full date+time confirm: 'at 3' / 'tomorrow' guesses are
    # visible (and correctable) immediately, not just a clock time.
    clock = datetime.datetime.fromtimestamp(at).strftime(
        "%a %Y-%m-%d %I:%M %p")
    return (f"⏰ Reminder #{rid} set: '{text}' at {clock} "
            f"(in {(at-time.time())/60:.1f} min). I will speak + notify.")

def _speak(msg: str):
    for cmd in (["spd-say", msg], ["espeak-ng", msg], ["espeak", msg]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, timeout=15, env={**os.environ,
                    "DISPLAY": os.environ.get("DISPLAY", ":0")},
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except Exception:
                continue

def _fire(rid: int):
    with _lock:
        r = _reminders.pop(rid, None)
        if r:
            try: _save()
            except OSError: pass
    if not r:
        return
    msg = f"Hey bro, time is up. {r['text']}"
    _run(["notify-send", "-u", "critical", "-t", "0",
          "💀 Grim reminder", msg])  # stays until dismissed, beats DND
    _speak(msg)
    try:
        from core import diary
        diary.log("reminder", f"Fired: {r['text']}")
    except Exception:
        pass

def reminders_list() -> str:
    with _lock:
        if not _reminders:
            return "No reminders. Your funeral. 💀"
        now = time.time()
        rows = []
        for i, r in sorted(_reminders.items()):
            clock = datetime.datetime.fromtimestamp(r["at"]).strftime(
                "%a %Y-%m-%d %I:%M %p")
            rows.append(f"#{i}: '{r['text']}' at {clock} "
                        f"(in {max(0,(r['at']-now)/60):.1f} min)")
        return "\n".join(rows)

def reminder_cancel(rid: str) -> str:
    # Strict: '3' or '#3' only. '3abc'/'abc3'/'3.5'/'-1'/'1 2' must
    # never silently cancel a different reminder.
    if isinstance(rid, bool):
        return "ERROR: reminder id must be a number like 3 or #3."
    m = re.fullmatch(r"#?(\d+)", str(rid or "").strip())
    if not m:
        return "ERROR: reminder id must be a number like 3 or #3."
    n = int(m.group(1))
    with _lock:
        r = _reminders.pop(n, None)
        if r: _save()
    if not r:
        return f"ERROR: no reminder #{n}."
    if r.get("timer"): r["timer"].cancel()
    return f"Reminder #{n} cancelled."
