"""Grim system hands 🖥️ Direct commands, fast.
Wallpaper/theme/workspace/power/wifi/bluetooth/brightness/settings/
screenshot/record/update-check. GUI fallback: desktop_snapshot+click.
"""
import os, re, shutil, subprocess, glob, time

ENV = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")}
def _run(cmd, timeout=15):
    from core import deps  # self-heal: missing tool -> auto-install -> retry
    return deps.run_with_heal(cmd, timeout=timeout, env=ENV)

def _gset(schema, key, value):
    return _run(["gsettings", "set", schema, key, value])
def _gget(schema, key):
    # gsettings prints strings single-quoted ('prefer-dark'); strip one
    # layer of quotes only, and ignore any self-heal prefix line.
    out = _run(["gsettings", "get", schema, key]).strip()
    if "\n" in out and not out.startswith("ERROR"):
        out = out.splitlines()[-1].strip()
    if len(out) >= 2 and out[0] == "'" and out[-1] == "'":
        out = out[1:-1]
    return out

def _gset_verify(schema, key, value):
    """gsettings set + read-back verify. None on verified success,
    else an ERROR string (set failed, or value did not stick)."""
    out = _gset(schema, key, value)
    if "ERROR" in out:
        return out if out.startswith("ERROR") else f"ERROR: {out}"
    got = _gget(schema, key)
    if got != str(value):
        return (f"ERROR: gsettings {schema} {key} did not stick: "
                f"wanted '{value}', read back '{got}'.")
    return None

def _failed_text(out):
    """Some tools (bluetoothctl) print 'Failed ...' yet exit 0."""
    return bool(re.search(r"\b(failed|failure|error)\b", out or "", re.I))

WALL_DIRS = ["/usr/share/backgrounds", os.path.expanduser("~/Pictures"),
             os.path.expanduser("~/.local/share/backgrounds")]
_WALL_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
def wallpapers():
    """Deterministic (stable) wallpaper list: user dirs first, then
    system; within a dir sorted case-insensitively by full path;
    duplicates (same real file via overlapping dirs) removed. The
    numbering wallpaper_list shows is the numbering wallpaper_set
    uses, identical across calls while the files do not change."""
    seen, files = set(), []
    for d in reversed(WALL_DIRS):  # user wallpapers first
        found = [p for p in glob.glob(os.path.join(d, "**", "*"),
                                      recursive=True)
                 if os.path.splitext(p)[1].lower() in _WALL_EXTS
                 and os.path.isfile(p)]
        for p in sorted(found, key=lambda p: (p.lower(), p)):
            real = os.path.realpath(p)
            if real not in seen:
                seen.add(real)
                files.append(p)
    return files[:60]

def _onoff(tl):
    if tl in ("on", "yes", "true", "enable"):
        return True
    if tl in ("off", "no", "false", "disable"):
        return False
    return None

_FRIENDLY = {"desktop": "Desktop", "downloads": "Downloads",
             "download": "Downloads", "documents": "Documents",
             "docs": "Documents", "pictures": "Pictures",
             "photos": "Pictures", "picture": "Pictures",
             "screenshots": os.path.join("Pictures", "Screenshots"),
             "screenshot": os.path.join("Pictures", "Screenshots"),
             "music": "Music", "songs": "Music", "videos": "Videos",
             "movies": "Videos", "video": "Videos", "home": ""}

def normalize_path(p) -> str:
    """Desktop/x == desktop/x == ~/Desktop/x == ~/desktop/x (fresh HOME)."""
    raw = str(p or "").strip().strip('"').strip("'").strip()
    home = os.path.expanduser("~")
    if raw in ("", "~", "."):
        return home
    raw = os.path.expandvars(raw)
    if raw.startswith("~/") or re.match(r"^~[A-Za-z0-9_.\-]+(/|$)", raw):
        # '~/x' / '~<anyone>/x' -> real home (hallucinated username)
        rest = raw.split("/", 1)[1] if "/" in raw else ""
        parts = [s for s in rest.split("/") if s not in ("", ".")]
    elif os.path.isabs(raw):
        cand = os.path.normpath(raw)
        home_n = os.path.normpath(home)
        if cand == home_n or cand.startswith(home_n + os.sep):
            rel = os.path.relpath(cand, home_n)
            parts = [s for s in rel.split(os.sep) if s not in ("", ".")]
            if parts and parts[0].lower() in _FRIENDLY \
                    and not os.path.lexists(cand):
                pass  # fall through to friendly mapping below
            else:
                return cand
        else:
            segs = [s for s in cand.split(os.sep) if s not in ("", ".")]
            if len(segs) >= 2 and segs[0].lower() in ("home", "users"):
                parts = segs[2:]  # /home/<anyone>/Desktop/x -> real home
            else:
                return cand
    else:
        parts = [s for s in raw.split("/") if s not in ("", ".")]
        if len(parts) >= 3 and parts[0].lower() in ("home", "users") \
                and parts[2].lower() in _FRIENDLY:
            parts = parts[2:]
    if not parts:
        return home
    mapped = _FRIENDLY.get(parts[0].lower())
    if mapped is None:
        return os.path.normpath(os.path.join(home, *parts))
    base = os.path.join(home, mapped) if mapped else home
    return os.path.normpath(os.path.join(base, *parts[1:])) \
        if len(parts) > 1 else base

# --- 🛡️ Protected dest guard (same policy as files_hands) ---
# Dotfiles/dotdirs blocked by default (Trash excepted), .env*,
# autostart, shell rc, .gnupg/.aws/keyrings, browser profiles,
# Grim data. Shared core.harness predicate OR-ed in when present.
_RC_FILES = {".bashrc", ".zshrc", ".profile", ".bash_profile",
             ".bash_login", ".bash_logout", ".zprofile", ".zshenv",
             ".zlogin", ".zlogout", ".inputrc", ".xprofile",
             ".xsessionrc", ".pam_environment", ".netrc", ".gitconfig"}
_BROWSER_PROFILE_PARTS = {"browser-profile", "brave-profile", "bravesoftware", "google-chrome",
                          "google-chrome-beta", "chromium", "firefox",
                          "mozilla", "vivaldi", "opera", "microsoft-edge",
                          "keyrings", "gnome-keyring"}

def _local_is_protected_rel(rel) -> bool:
    rel = [str(x) for x in (rel or []) if str(x) not in ("", ".")]
    if not rel:
        return False
    low = [x.lower() for x in rel]
    if low[:3] == [".local", "share", "trash"]:
        rel, low = rel[3:], low[3:]
        if not rel:
            return False
    if any(part.startswith(".") for part in rel):
        return True
    base = low[-1]
    if base.startswith(".env") or base.endswith(".env") or \
            base in _RC_FILES or \
            base.endswith((".pem", ".key", ".p12", ".pfx", ".keystore",
                           ".kdbx")):
        return True
    if any(part in _BROWSER_PROFILE_PARTS for part in low):
        return True
    if "autostart" in low[:3]:
        return True
    return False

def is_protected_rel(rel) -> bool:
    if _local_is_protected_rel(rel):
        return True
    try:
        from core import harness as _h
        for name in ("is_protected_rel", "_is_protected_rel"):
            fn = getattr(_h, name, None)
            if callable(fn):
                return bool(fn(list(rel)))
    except Exception:
        pass
    return False

def _has_symlink_component(path) -> bool:
    home = os.path.realpath(os.path.expanduser("~"))
    lexical = os.path.normpath(os.path.abspath(str(path)))
    for anchor in {home, os.path.normpath(os.path.abspath(
            os.path.expanduser("~")))}:
        if lexical.startswith(anchor + os.sep):
            cur = anchor
            for part in os.path.relpath(lexical, anchor).split(os.sep):
                cur = os.path.join(cur, part)
                if os.path.islink(cur):
                    return True
            return False
    return os.path.islink(lexical)

def _dest_guard(dest):
    """Screenshot/record destination: inside home, not protected/dot,
    no symlink component (dest or parents). Creates parent dir.
    Returns the real path or None (caller reports BLOCKED)."""
    lexical = os.path.normpath(os.path.abspath(normalize_path(dest)))
    home = os.path.realpath(os.path.expanduser("~"))
    real = os.path.realpath(lexical)
    if not real.startswith(home + os.sep):
        return None
    if is_protected_rel(os.path.relpath(real, home).split(os.sep)):
        return None
    for anchor in {home, os.path.normpath(os.path.abspath(
            os.path.expanduser("~")))}:
        if lexical.startswith(anchor + os.sep):
            if is_protected_rel(
                    os.path.relpath(lexical, anchor).split(os.sep)):
                return None
            break
    if _has_symlink_component(lexical):
        return None
    os.makedirs(os.path.dirname(real), exist_ok=True)
    if _has_symlink_component(lexical):
        return None
    return real

def _unique_dest(dest):
    """First non-existing variant: dest, 'stem (1).ext', ... also
    requiring dest+'.log' free, so a recording never overwrites an
    old file and its log is never a pre-planted symlink."""
    if not os.path.lexists(dest) and not os.path.lexists(dest + ".log"):
        return dest
    stem, ext = os.path.splitext(dest)
    for n in range(1, 1001):
        cand = f"{stem} ({n}){ext}"
        if not os.path.lexists(cand) and not os.path.lexists(cand + ".log"):
            return cand
    return None

def _open_record_log(log_path):
    """O_NOFOLLOW|O_EXCL log: a symlinked/existing log is refused,
    never followed/truncated."""
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                 | getattr(os, "O_NOFOLLOW", 0), 0o600)
    return os.fdopen(fd, "wb")

# --- 🔆 Brightness: logind D-Bus primary, brightnessctl fallback ---
# brightnessctl needs udev rules / group perms and may not even be
# installed; logind SetBrightness works for the active session with no
# extra package. /sys/class/backlight gives device + max + current.
BACKLIGHT_ROOT = "/sys/class/backlight"

def _read_backlight(root=None):
    """(device, current, max) from /sys/class/backlight, or None."""
    root = root or BACKLIGHT_ROOT
    try:
        devices = sorted(os.listdir(root),
                         key=lambda d: (not d.startswith("intel"), d))
    except OSError:
        return None
    for dev in devices:
        try:
            with open(os.path.join(root, dev, "brightness")) as fh:
                cur = int(fh.read().strip())
            with open(os.path.join(root, dev, "max_brightness")) as fh:
                mx = int(fh.read().strip())
        except (OSError, ValueError):
            continue
        if mx > 0:
            return dev, cur, mx
    return None

def _logind_brightness_cmd(device, value):
    """gdbus call for org.freedesktop.login1 Session.SetBrightness."""
    return ["gdbus", "call", "--system", "--dest",
            "org.freedesktop.login1", "--object-path",
            "/org/freedesktop/login1/session/auto", "--method",
            "org.freedesktop.login1.Session.SetBrightness",
            "backlight", str(device), str(int(value))]

def _brightness_percent(cur, mx):
    return round(cur * 100 / mx) if mx else 0

BRIGHTNESS_MIN, BRIGHTNESS_MAX = 5, 100  # clamp: never fully black

def _brightness_readback_ok(pct, after="unset"):
    """Verify-after-write from sysfs. True/False, or None when no
    backlight is readable (nothing to verify against). Tolerance
    covers coarse hardware steps / percent rounding."""
    if after == "unset":
        after = _read_backlight()
    if not after:
        return None
    _dev, cur, mx = after
    expected = max(1, round(mx * pct / 100))
    return abs(cur - expected) <= max(1, round(mx * 0.02))

def _set_brightness(percent) -> str:
    """Set brightness percent, CLAMPED to 5-100 (0/negative never
    blacks the screen, >100 caps at full). Read-back verified from
    /sys/class/backlight when readable; a value that does not stick
    is an ERROR, never a fake success."""
    requested = int(percent)
    pct = max(BRIGHTNESS_MIN, min(BRIGHTNESS_MAX, requested))
    clamp = (f" (requested {requested}%, clamped to "
             f"{BRIGHTNESS_MIN}-{BRIGHTNESS_MAX}%)") if pct != requested else ""
    info = _read_backlight()
    if info and shutil.which("gdbus"):
        dev, _cur, mx = info
        value = max(1, round(mx * pct / 100))
        cmd = _logind_brightness_cmd(dev, value)
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=10, env=ENV)
        except Exception:
            r = None
        if r is not None and r.returncode == 0:
            after = _read_backlight()
            ok = _brightness_readback_ok(pct, after)
            for _ in range(2):  # sysfs may lag a beat behind logind
                if ok is not False:
                    break
                time.sleep(0.05)
                after = _read_backlight()
                ok = _brightness_readback_ok(pct, after)
            seen = (f" (now {_brightness_percent(after[1], after[2])}%, "
                    f"{after[1]}/{after[2]})") if after else ""
            if ok is not False:
                return (f"🔆 Brightness set to {pct}% via logind "
                        f"({dev}){seen}{clamp}.")
            # logind claimed success but hardware disagrees: report
            # it, do not paper over with a second unverified path.
            return (f"ERROR: brightness set to {pct}% via logind "
                    f"({dev}) did not stick — read-back{seen}.")
        # logind refused -> brightnessctl fallback
    out = _run(["brightnessctl", "set", f"{pct}%"])
    if "ERROR" in out or _failed_text(out):
        return out if out.startswith("ERROR") else \
            f"ERROR: brightnessctl failed for {pct}%: {out[:200]}"
    after = _read_backlight()
    ok = _brightness_readback_ok(pct, after)
    seen = (f" (now {_brightness_percent(after[1], after[2])}%, "
            f"{after[1]}/{after[2]})") if after else ""
    if ok is False:
        return (f"ERROR: brightness set to {pct}% did not stick — "
                f"brightnessctl read-back{seen}. "
                f"Check the backlight device/permissions.")
    return f"🔆 Brightness set to {pct}% via brightnessctl{seen}{clamp}."

def _current_brightness_percent():
    """Current percent from sysfs, else brightnessctl -m, else None."""
    info = _read_backlight()
    if info:
        return _brightness_percent(info[1], info[2])
    out = _run(["brightnessctl", "-m"])
    # device,class,current,percent%,max
    m = re.search(r",(\d+)%", out or "")
    return int(m.group(1)) if m else None

_REL_WORDS = {"up": 1, "brighter": 1, "increase": 1, "raise": 1,
              "higher": 1, "down": -1, "dimmer": -1, "decrease": -1,
              "lower": -1, "dim": -1, "reduce": -1}
def _parse_brightness_target(t):
    """('abs', pct) | ('rel', delta) | None (status query) |
    ('error', msg). 'down 20'/'-20'/'dim by 10%' are RELATIVE,
    never absolute 20; bare '75'/'75%' is absolute (clamped 5-100
    in _set_brightness); bare up/down steps 10."""
    tl = (t or "").strip().lower()
    if tl in ("", "status", "get", "current", "now", "show"):
        return None
    m = re.fullmatch(r"([+-])\s*(\d+)\s*%?", tl)
    if m:
        return ("rel", int(m.group(2)) * (1 if m.group(1) == "+" else -1))
    words = re.findall(r"[a-z]+", tl)
    rel = next((_REL_WORDS[w] for w in words if w in _REL_WORDS), None)
    num = re.search(r"\d+", tl)
    if rel is not None:
        return ("rel", rel * (int(num.group()) if num else 10))
    if num and re.fullmatch(
            r"(set\s+)?(to\s+)?\d+\s*(%|percent)?", tl):
        return ("abs", int(num.group()))
    return ("error", f"ERROR: brightness '{t}' not understood. Use a "
            "percent 5-100 (clamped), 'up'/'down', or 'down 20'.")

def _get_brightness() -> str:
    info = _read_backlight()
    if info:
        dev, cur, mx = info
        return (f"🔆 Brightness: {_brightness_percent(cur, mx)}% "
                f"({dev}, {cur}/{mx})")
    return _run(["brightnessctl", "-m"])

def _xrandr_size():
    """Real screen size 'WxH' from xrandr --current (current mode,
    else the starred mode), or None. Recording must not hardcode
    1920x1080 on a 1366x768 / scaled panel."""
    out = _run(["xrandr", "--current"])
    if not out or "ERROR" in out:
        return None
    m = re.search(r"current\s+(\d+)\s*x\s*(\d+)", out)
    if not m:
        m = re.search(r"(\d+)x(\d+)[^\n]*\*", out)
    if not m:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    return f"{w}x{h}" if 320 <= w <= 16384 and 200 <= h <= 16384 else None

def _record_seconds(t, default=10):
    """Recording duration: bare number = seconds ('30' -> 30s, the
    historical meaning); anything with a unit goes through
    extras.parse_duration so '2 minutes'/'1m30s'/'half hour' are
    minutes/hours, NOT 2/130 seconds. Clamped 1-3600."""
    raw = (t or "").strip().lower()
    if not raw:
        return default
    if re.fullmatch(r"\d+", raw):
        secs = int(raw)
    else:
        from hands import extras
        secs = extras.parse_duration(raw)
        if secs <= 0:
            m = re.search(r"\d+", raw)
            secs = int(m.group()) if m else default
    return max(1, min(3600, secs))

def _kill_proc(proc):
    """Terminate a recorder we started; never leave ffmpeg/parecord
    running after reporting failure."""
    try:
        if proc.poll() is not None:
            return
    except Exception:
        pass
    for method in ("terminate", "kill"):
        try:
            getattr(proc, method)()
        except Exception:
            continue
        try:
            proc.wait(timeout=2)
            return
        except Exception:
            continue

def _poll_recording(proc, dest, log_path, wait=3.0):
    """Poll a just-started recorder: ERROR if it died immediately
    (stderr tail from its log) or produced no file; None if it is
    running (or finished cleanly) with a non-empty file. On ANY
    error path (incl. poll() raising) the recorder is killed."""
    deadline = time.time() + wait
    while True:
        try:
            rc = proc.poll()
        except Exception as e:
            _kill_proc(proc)
            return f"ERROR: recording poll failed ({e}); recorder killed."
        size = os.path.getsize(dest) if os.path.isfile(dest) else 0
        if rc is not None:
            if rc == 0 and size > 0:
                return None
            tail = ""
            try:
                with open(log_path, errors="replace") as fh:
                    tail = fh.read()[-400:].strip()
            except OSError:
                pass
            return (f"ERROR: recording failed (exit {rc}, "
                    f"{size} bytes): {tail or 'see log ' + log_path}")
        if size > 0:
            return None  # running and writing: verified
        if time.time() >= deadline:
            _kill_proc(proc)
            return (f"ERROR: recording started but no file appeared "
                    f"at {dest} within {wait:.0f}s; recorder killed; "
                    f"see {log_path}")
        time.sleep(0.1)

# --- 📸 Screenshot fallback chain + 🎬 play media + 📦 package queries ---
SCREENSHOT_CHAIN = ("gnome-screenshot", "scrot", "import", "ffmpeg")

def _screenshot_cmd(tool, dest):
    if tool == "gnome-screenshot":
        return ["gnome-screenshot", "-f", dest]
    if tool == "scrot":
        return ["scrot", dest]
    if tool == "import":
        return ["import", "-window", "root", dest]
    # ffmpeg x11grab single frame (last resort)
    size = _xrandr_size() or "1920x1080"
    return ["ffmpeg", "-y", "-f", "x11grab", "-video_size", size,
            "-i", ENV["DISPLAY"], "-frames:v", "1", dest]

def _capture_mss(dest):
    """mss X11 capture (pip package, no sudo/helper needed)."""
    os.environ.setdefault("DISPLAY", ENV["DISPLAY"])
    import mss
    import mss.tools
    with mss.mss() as sct:
        shot = sct.grab(sct.monitors[0])  # all monitors combined
        mss.tools.to_png(shot.rgb, shot.size, output=dest)

def _capture_imagegrab(dest):
    os.environ.setdefault("DISPLAY", ENV["DISPLAY"])
    from PIL import ImageGrab
    ImageGrab.grab().save(dest)

def _capture_xwd(dest):
    """xwd -root | convert xwd:- dest (both must exist)."""
    xwd = subprocess.Popen(["xwd", "-root", "-silent"], env=ENV,
                           stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
    try:
        conv = subprocess.run(["convert", "xwd:-", dest], env=ENV,
                              stdin=xwd.stdout, capture_output=True,
                              text=True, timeout=20)
        xwd.stdout.close()
        xwd.wait(timeout=5)
    except Exception:
        xwd.kill()
        raise
    if conv.returncode != 0 or xwd.returncode != 0:
        raise RuntimeError(
            f"xwd rc={xwd.returncode} convert rc={conv.returncode}: "
            f"{(conv.stderr or '')[:200]}")

def screenshot(dest="") -> str:
    """Screenshot via gnome-screenshot -> scrot -> ImageMagick import
    -> ffmpeg -> mss (pip self-heal into venv, NO sudo/helper) ->
    Pillow ImageGrab -> xwd+convert. Fresh-mtime verified (a stale
    file never passes). Else ERROR with exact apt + pip fix commands.
    Grim saves it for Mirza; Grim does not view it."""
    dest = _dest_guard(dest or "~/Pictures/grim-screenshot.png")
    if not dest:
        return "BLOCKED: screenshot path outside home / protected."
    started = time.time()
    def _fresh():
        try:
            return (os.path.isfile(dest) and os.path.getsize(dest) > 0
                    and os.path.getmtime(dest) >= started - 1.0)
        except OSError:
            return False
    def _try_chain():
        tried, last = [], ""
        for tool in SCREENSHOT_CHAIN:
            if not shutil.which(tool):
                continue
            tried.append(tool)
            last = _run(_screenshot_cmd(tool, dest))
            if "ERROR" not in last and _fresh():
                return (f"📸 Screenshot saved: {dest} via {tool} "
                        "(for you, Grim does not view it)")
        return tried, last
    result = _try_chain()
    if isinstance(result, str):
        return result
    tried, last = result
    # Python fallbacks need no sudo/helper: mss (pip self-heal into
    # the venv), Pillow ImageGrab, xwd+convert.
    from core import deps
    py_tried = []
    ok, msg = deps.ensure_pip("mss")
    if ok:
        py_tried.append("mss")
        try:
            _capture_mss(dest)
            if _fresh():
                return (f"📸 Screenshot saved: {dest} via mss "
                        "(for you, Grim does not view it)")
            last = "ERROR: mss wrote no fresh file"
        except Exception as e:
            last = f"ERROR: mss capture failed: {e}"
    else:
        last = msg
    py_tried.append("ImageGrab")
    try:
        _capture_imagegrab(dest)
        if _fresh():
            return (f"📸 Screenshot saved: {dest} via Pillow ImageGrab "
                    "(for you, Grim does not view it)")
        last = "ERROR: ImageGrab wrote no fresh file"
    except Exception as e:
        last = f"ERROR: ImageGrab capture failed: {e}"
    if shutil.which("xwd") and shutil.which("convert"):
        py_tried.append("xwd+convert")
        try:
            _capture_xwd(dest)
            if _fresh():
                return (f"📸 Screenshot saved: {dest} via xwd+convert "
                        "(for you, Grim does not view it)")
            last = "ERROR: xwd+convert wrote no fresh file"
        except Exception as e:
            last = f"ERROR: xwd+convert capture failed: {e}"
    tried = tried + py_tried
    return (f"ERROR: screenshot failed via {', '.join(tried)} "
            f"(no fresh file written; stale/missing rejected): "
            f"{str(last)[:300]} Fix with one command: "
            "sudo apt install -y gnome-screenshot ffmpeg "
            "or .venv/bin/pip install mss")

MEDIA_PLAYERS = {"vlc": "vlc", "mpv": "mpv", "totem": "totem",
                 "celluloid": "celluloid", "ffplay": "ffplay"}

def play_media(path, player="vlc") -> str:
    """Play a media file directly: vlc <file> (or mpv/totem/...).
    Path normalized (foreign-home remapped), home/protected/symlink
    guarded, player self-healed if missing, process verified alive
    (or clean hand-off exit). No GUI clicking."""
    name = str(player or "vlc").strip().lower()
    if name not in MEDIA_PLAYERS:
        return (f"ERROR: unknown player '{player}'. Use: "
                + ", ".join(sorted(MEDIA_PLAYERS)))
    binary = MEDIA_PLAYERS[name]
    p = normalize_path(path)
    if not str(path or "").strip():
        return "ERROR: play_media needs a media file path"
    if not os.path.isfile(p) or os.path.islink(p):
        return f"ERROR: media file not found: {p}"
    if not _dest_guard(p):
        return f"BLOCKED: media path outside home / protected / symlinked: {p}"
    if not shutil.which(binary):
        from core import deps
        ok, msg = deps.ensure(binary)
        if not ok or not shutil.which(binary):
            return (f"ERROR: {binary} is missing, cannot play {p}. "
                    f"{msg} Fix with one command: "
                    f"sudo apt install -y {binary}")
    try:
        proc = subprocess.Popen([binary, p], env=ENV,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    except OSError as e:
        return f"ERROR: {binary} failed to start for {p}: {e}"
    time.sleep(0.4)
    try:
        rc = proc.poll()
    except Exception:
        rc = None
    if rc is not None and rc != 0:
        return (f"ERROR: {binary} exited immediately (code {rc}) "
                f"playing {p}")
    pid = getattr(proc, "pid", "?")
    state = "handed off (exit 0)" if rc == 0 else f"running (pid {pid})"
    return f"🎬 Playing {p} with {binary} — {state}, verified."

def list_installed(pattern="") -> str:
    """Read-only: installed packages via dpkg-query (apt fallback).
    pattern = plain case-insensitive substring, never shell/regex."""
    pat = str(pattern or "").strip().lower()
    rows = []
    exe = shutil.which("dpkg-query")
    if exe:
        try:
            r = subprocess.run(
                [exe, "-W", "-f=${Package}\t${Version}\t${Status}\n"],
                capture_output=True, text=True, timeout=30)
        except Exception as e:
            return f"ERROR: dpkg-query failed: {e}"
        if r.returncode != 0:
            return f"ERROR: dpkg-query failed: {(r.stderr or '')[:200]}"
        for line in (r.stdout or "").splitlines():
            parts = line.split("\t")
            if len(parts) == 3 and "install ok installed" in parts[2]:
                rows.append((parts[0], parts[1]))
    elif shutil.which("apt"):
        out = _run(["apt", "list", "--installed"], timeout=30)
        if out.startswith("ERROR"):
            return out
        for line in out.splitlines():
            m = re.match(r"([^/\s]+)/\S+\s+(\S+)", line)
            if m:
                rows.append((m.group(1), m.group(2)))
    else:
        return "ERROR: neither dpkg-query nor apt found."
    if pat:
        rows = [(n, v) for n, v in rows if pat in n.lower()]
    head = (f"📦 Installed packages"
            + (f" matching '{pattern}'" if pat else "")
            + f": {len(rows)}")
    body = "\n".join(f"{n} {v}" for n, v in rows[:100])
    if len(rows) > 100:
        body += f"\n… and {len(rows) - 100} more (narrow the pattern)"
    return head + ("\n" + body if body else "\n(none)")

def which_app(name) -> str:
    """Read-only: where an app/binary lives + desktop entry + pkg."""
    app = str(name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+\-]*", app):
        return f"ERROR: bad app name {name!r}"
    found = shutil.which(app)
    lines = [f"🔎 {app}: {found}" if found
             else f"🔎 {app}: not found in PATH"]
    for d in ("/usr/share/applications",
              os.path.expanduser("~/.local/share/applications")):
        entry = os.path.join(d, app + ".desktop")
        if os.path.isfile(entry):
            lines.append(f"desktop entry: {entry}")
            break
    exe = shutil.which("dpkg-query")
    if exe:
        try:
            r = subprocess.run(
                [exe, "-W", "-f=${Package} ${Version} ${Status}", app],
                capture_output=True, text=True, timeout=15)
            if r.returncode == 0 and (r.stdout or "").strip():
                lines.append(f"package: {r.stdout.strip()}")
        except Exception:
            pass
    return "\n".join(lines)


# --- Settings panels ---------------------------------------------------
# alias -> (gnome-control-center panel-id candidates in preference
# order, sidebar row labels). Panel ids changed across GNOME
# versions (about/info-overview/info/system, datetime/date-time,
# region/region-language, user-accounts/users, appearance/
# background), so open_settings asks the installed binary what it
# supports (`gnome-control-center --list`) and picks the first
# candidate that exists, then verifies the sidebar row is
# selected, clicking it by AT-SPI bounds name if the direct panel
# launch did not land there. Labels are the sidebar spellings
# (Zorin/GNOME, incl. "Wi-Fi" and "Mouse & Touchpad").
SETTINGS_PANELS = {
    "multitasking": (("multitasking",), ("Multitasking",)),
    "about": (("about", "info-overview", "info", "system"),
              ("About", "About This Computer", "System")),
    "system": (("system", "about", "info-overview", "info"),
               ("System", "About")),
    "power": (("power",), ("Power",)),
    "battery": (("power",), ("Power",)),
    "sound": (("sound",), ("Sound",)),
    "audio": (("sound",), ("Sound",)),
    "display": (("display",), ("Display", "Displays")),
    "screen": (("display",), ("Display", "Displays")),
    "wifi": (("wifi", "network"), ("Wi-Fi", "WiFi", "Wireless")),
    "wi-fi": (("wifi", "network"), ("Wi-Fi", "WiFi", "Wireless")),
    "bluetooth": (("bluetooth",), ("Bluetooth",)),
    "appearance": (("appearance", "background"),
                   ("Appearance", "Background")),
    "background": (("background", "appearance"),
                   ("Background", "Appearance")),
    "wallpaper": (("background", "appearance"),
                  ("Background", "Appearance")),
    "notifications": (("notifications",), ("Notifications",)),
    "accessibility": (("universal-access", "accessibility"),
                      ("Accessibility", "Universal Access")),
    "universal-access": (("universal-access", "accessibility"),
                         ("Accessibility", "Universal Access")),
    "users": (("user-accounts", "users", "system"),
              ("Users", "User Accounts", "System")),
    "user": (("user-accounts", "users", "system"),
             ("Users", "User Accounts", "System")),
    "user-accounts": (("user-accounts", "users", "system"),
                      ("Users", "User Accounts", "System")),
    "accounts": (("user-accounts", "users", "system"),
                 ("Users", "User Accounts", "System")),
    "network": (("network", "wifi"), ("Network", "Wi-Fi")),
    "ethernet": (("network",), ("Network",)),
    "privacy": (("privacy",), ("Privacy & Security", "Privacy")),
    "security": (("privacy",), ("Privacy & Security", "Privacy")),
    "applications": (("applications",), ("Applications",)),
    "apps": (("applications",), ("Applications",)),
    "default-apps": (("applications",),
                     ("Applications", "Default Applications")),
    "default-applications": (("applications",),
                             ("Applications",
                              "Default Applications")),
    "mouse": (("mouse",), ("Mouse & Touchpad", "Mouse")),
    "touchpad": (("mouse",), ("Mouse & Touchpad", "Mouse")),
    "keyboard": (("keyboard",), ("Keyboard",)),
    "printers": (("printers",), ("Printers",)),
    "printer": (("printers",), ("Printers",)),
    "color": (("color",), ("Color", "Colour")),
    "colour": (("color",), ("Color", "Colour")),
    "colors": (("color",), ("Color", "Colour")),
    "online-accounts": (("online-accounts",),
                        ("Online Accounts",)),
    "sharing": (("sharing",), ("Sharing",)),
    "search": (("search",), ("Search",)),
    "date-time": (("datetime", "date-time", "system"),
                  ("Date & Time", "System")),
    "datetime": (("datetime", "date-time", "system"),
                 ("Date & Time", "System")),
    "date": (("datetime", "date-time", "system"),
             ("Date & Time", "System")),
    "time": (("datetime", "date-time", "system"),
             ("Date & Time", "System")),
    "region": (("region", "region-language", "system"),
               ("Region & Language", "System")),
    "language": (("region", "region-language", "system"),
                 ("Region & Language", "System")),
    "region-language": (("region", "region-language", "system"),
                        ("Region & Language", "System")),
    "removable-media": (("removable-media", "applications"),
                        ("Removable Media", "Applications")),
    "wacom": (("wacom",), ("Wacom Tablet", "Wacom")),
    "tablet": (("wacom",), ("Wacom Tablet", "Wacom")),
    "wwan": (("wwan", "network"), ("Mobile Broadband", "Network")),
    "wellbeing": (("wellbeing",), ("Wellbeing",)),
    # Not a gnome-control-center panel on stock GNOME: kept as an
    # alias so the answer is an honest "not a Settings panel"
    # (after --list discovery) instead of a fake launch claim.
    "software": (("software",), ("Software",)),
    "updates": (("software",), ("Software",)),
}


def _available_settings_panels(run_fn=None):
    """Set of panel ids from `gnome-control-center --list`, or
    None when discovery failed (binary absent/old). Lines are
    'panel-id' possibly followed by a description."""
    run = run_fn or _run
    try:
        out = str(run(["gnome-control-center", "--list"]) or "")
    except Exception:
        return None
    if out.startswith("ERROR") or not out.strip():
        return None
    panels = set()
    for line in out.splitlines():
        token = line.strip().split()[0].strip(":") \
            if line.strip() else ""
        if re.fullmatch(r"[a-z][a-z0-9\-]*", token):
            panels.add(token)
    return panels or None


def open_settings(panel: str = "", popen_fn=None, run_fn=None,
                  sidebar_fn=None, state_fn=None, elements_fn=None,
                  windows_fn=None, sleep_fn=None,
                  which_fn=None) -> str:
    """Open a Settings panel, verified where AT-SPI allows.

    Direct `gnome-control-center <panel>` first (panel id chosen
    from --list discovery across GNOME versions), then poll the
    AT-SPI sidebar: selected row = verified landed; row present
    but not selected = click it by name at its bounds centre and
    re-verify; no Settings elements/window at all = launched but
    UNVERIFIED (AT-SPI off / still starting), never claimed
    landed. `appearance` prefers Zorin Appearance when present
    (themes/layouts -- what Mirza actually wants there)."""
    which = which_fn or shutil.which
    popen = popen_fn or subprocess.Popen
    sleep = sleep_fn or time.sleep
    key = re.sub(r"[\s_]+", "-", str(panel or "").strip().lower())
    key = {"mouse-&-touchpad": "mouse", "privacy-&-security": "privacy",
           "date-&-time": "datetime", "region-&-language": "region",
           "mobile-broadband": "wwan", "wacom-tablet": "wacom",
           "about-this-computer": "about"}.get(key, key)
    if key and key not in SETTINGS_PANELS:
        return (f"ERROR: unknown settings panel '{key}'. Use: "
                + ", ".join(sorted(SETTINGS_PANELS)))
    if key == "appearance" and which("zorin-appearance"):
        popen(["zorin-appearance"], env=ENV,
              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return ("🎨 Zorin Appearance opened (appearance fallback: "
                "themes/layouts). Now desktop_snapshot, click "
                "layout/theme by name.")
    if not which("gnome-control-center"):
        return "ERROR: gnome-control-center not found."
    candidates, labels = SETTINGS_PANELS.get(key, ((), ()))
    available = _available_settings_panels(run_fn) if key else None
    chosen = ""
    if candidates:
        if available is None:
            # Discovery unavailable: best id, except appearance --
            # older GNOME has no appearance panel (launching it
            # silently opens the main window), background always
            # exists, and the sidebar fallback can still click an
            # Appearance row if one is showing.
            chosen = "background" if key == "appearance" \
                else candidates[0]
        else:
            chosen = next((c for c in candidates
                           if c in available), "")
            if not chosen:
                return (f"ERROR: '{key}' is not a panel of the "
                        f"installed gnome-control-center (candidates "
                        f"{'/'.join(candidates)} not in --list: "
                        f"{', '.join(sorted(available))}). Nothing "
                        "launched; do not claim it opened.")
    cmd = ["gnome-control-center"] + ([chosen] if chosen else [])
    popen(cmd, env=ENV, stdout=subprocess.DEVNULL,
          stderr=subprocess.DEVNULL)
    if not key:
        return ("⚙️ Settings opened: main. Now desktop_snapshot "
                "to see buttons, click by name/number like a human.")
    # Verify / sidebar fallback via x11_hands AT-SPI helpers.
    # Polling AT-SPI needs a real desktop session bus; without
    # one (headless/test harness) there is nothing truthful to
    # verify against, so say launched-UNVERIFIED instead of
    # spawning bridge/wmctrl probes into the void. Injected
    # element/state functions always verify (tests, callers with
    # their own snapshot source).
    injected = elements_fn is not None or state_fn is not None
    if not injected and not (os.environ.get("AT_SPI_BUS")
                             or os.environ.get(
                                 "DBUS_SESSION_BUS_ADDRESS")):
        return (f"⚙️ Settings launched: {chosen} (panel '{key}'; "
                "UNVERIFIED -- no session/AT-SPI bus to verify "
                "against). Now desktop_snapshot to confirm the "
                "panel before clicking anything.")
    if state_fn is None or sidebar_fn is None or \
            elements_fn is None:
        try:
            from hands import x11_hands as _x11
        except Exception:
            try:
                import x11_hands as _x11  # direct-module layout
            except Exception:
                _x11 = None
        if _x11 is not None:
            state_fn = state_fn or _x11.settings_sidebar_state
            sidebar_fn = sidebar_fn or _x11.click_settings_sidebar
            elements_fn = elements_fn or \
                (lambda: _x11._atspi_elements(limit=300))
            # windows_fn stays caller-injected only: the sidebar
            # row itself is the proof; a wmctrl title check adds
            # no truth and can only mislead.
    if state_fn is None or elements_fn is None:
        return (f"⚙️ Settings launched: {chosen} (panel '{key}'; "
                "UNVERIFIED -- AT-SPI helpers unavailable). Now "
                "desktop_snapshot to confirm the panel.")
    saw_settings = False
    for _attempt in range(8):  # ~2.8s for the window to appear
        sleep(0.35)
        try:
            els = elements_fn() or []
        except Exception:
            els = []
        state, label = state_fn(els, labels)
        if state == "selected":
            return (f"⚙️ Settings opened: {chosen} (verified: "
                    f"sidebar '{label}' selected). Now "
                    "desktop_snapshot, click by name.")
        if state == "present":
            saw_settings = True
            break
        if windows_fn is not None:
            try:
                wins = windows_fn() or []
            except Exception:
                wins = []
            if any("settings" in str(w.get("title", "")).casefold()
                   for w in wins):
                saw_settings = True
                # Window is up but the row is not in the snapshot
                # yet (sidebar still building): keep polling.
    if not saw_settings:
        return (f"⚙️ Settings launched: {chosen} (panel '{key}'; "
                "UNVERIFIED -- no Settings window/sidebar row in "
                "the AT-SPI snapshot yet; AT-SPI may be off or it "
                "is still starting). Now desktop_snapshot to "
                "confirm before clicking anything.")
    # Direct launch landed on the wrong panel: sidebar click by
    # name at its bounds centre, verified selected.
    if sidebar_fn is None:
        return (f"ERROR: Settings is open but panel '{key}' "
                f"({'/'.join(labels)}) is not selected and no "
                "sidebar click helper is available. Snapshot and "
                "click the sidebar row by name.")
    out = str(sidebar_fn(labels) or "")
    if out.startswith("ERROR"):
        return (f"ERROR: Settings opened (direct panel {chosen}) "
                f"but '{key}' did not land and the sidebar "
                f"fallback failed: {out} Methods tried: "
                f"gnome-control-center {chosen}; sidebar click "
                f"{'/'.join(labels)} by AT-SPI bounds.")
    return (f"⚙️ Settings opened: {key} via sidebar fallback "
            f"(direct panel {chosen} did not land). {out} Now "
            "desktop_snapshot, click by name.")


def action(action: str, target: str = "", text: str = "") -> str:
    a = (action or "").strip().lower()
    t = (target or "").strip()
    tl = t.lower()
    # --- appearance ---
    if a == "wallpaper_list":
        ws = wallpapers()
        cur = _gget("org.gnome.desktop.background", "picture-uri")
        listing = "\n".join(f"{i+1}. {os.path.basename(w)}" for i, w in enumerate(ws))
        return f"Current: {cur}\nWallpapers:\n{listing}"
    if a == "wallpaper_set":
        ws = wallpapers()
        if t.isdigit():
            n = int(t)
            if not (1 <= n <= len(ws)):
                return f"ERROR: wallpaper {n} not in list (1-{len(ws)}). List first."
            path = ws[n - 1]
        else:
            path = normalize_path(t)
            _home_real = os.path.realpath(os.path.expanduser("~"))
            _real = os.path.realpath(path)
            if _real.startswith(_home_real + os.sep) and is_protected_rel(
                    os.path.relpath(_real, _home_real).split(os.sep)):
                return f"BLOCKED: wallpaper path protected: {path}"
            if not os.path.isfile(path):
                return f"ERROR: wallpaper file not found: {path}"
        from urllib.request import pathname2url
        uri = "file://" + pathname2url(path)
        # BOTH keys verified: a picture-uri-dark failure is an ERROR,
        # not a half-applied wallpaper reported as success.
        err = _gset_verify("org.gnome.desktop.background", "picture-uri", uri)
        if err:
            return err
        err = _gset_verify("org.gnome.desktop.background",
                           "picture-uri-dark", uri)
        if err:
            return (f"ERROR: wallpaper light URI set but dark URI "
                    f"failed: {err}")
        return f"🖼️ Wallpaper set: {os.path.basename(path)}"
    if a == "theme":
        cur = _gget("org.gnome.desktop.interface", "gtk-theme")
        m = re.match(r"(Zorin[A-Za-z]+)-(Light|Dark)", cur or "")
        base = m.group(1) if m else "ZorinBlue"
        if tl in ("dark", "black", "light", "white"):
            dark = tl in ("dark", "black")
            scheme = "prefer-dark" if dark else "prefer-light"
            gtk = f"{base}-{'Dark' if dark else 'Light'}"
            err = _gset_verify("org.gnome.desktop.interface",
                               "color-scheme", scheme)
            if err: return err
            err = _gset_verify("org.gnome.desktop.interface",
                               "gtk-theme", gtk)
            if err:
                return (f"ERROR: color-scheme set to {scheme} but "
                        f"gtk-theme failed: {err}")
            return f"{'🌑 Dark' if dark else '☀️ Light'} theme set ({gtk})."
        if tl:
            return f"ERROR: theme '{t}' unknown. Use dark or light."
        return f"Theme now: {_gget('org.gnome.desktop.interface','color-scheme')} / {_gget('org.gnome.desktop.interface','gtk-theme')}"
    if a == "accent":
        colors = {"blue": "ZorinBlue", "green": "ZorinGreen", "grey": "ZorinGrey",
                  "gray": "ZorinGrey", "orange": "ZorinOrange",
                  "purple": "ZorinPurple", "red": "ZorinRed"}
        if tl not in colors:
            if tl:
                return (f"ERROR: accent '{t}' unknown. "
                        "Use blue/green/grey/orange/purple/red.")
            return f"Accent theme now: {_gget('org.gnome.desktop.interface','gtk-theme')}. Use blue/green/grey/orange/purple/red."
        cur = _gget("org.gnome.desktop.interface", "gtk-theme")
        mode = "Dark" if cur.endswith("-Dark") else "Light"
        err = _gset_verify("org.gnome.desktop.interface", "gtk-theme",
                           f"{colors[tl]}-{mode}")
        return err or f"🎨 Accent set: {tl} ({colors[tl]}-{mode})"
    if a == "zorin_appearance":
        if not shutil.which("zorin-appearance"):
            return "ERROR: zorin-appearance not found on this system."
        subprocess.Popen(["zorin-appearance"], env=ENV,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "Zorin Appearance opened — then desktop_snapshot, click layout/theme by number/name."
    # --- workspace / display ---
    if a == "workspace":
        n = max(1, min(12, int(re.sub(r"\D", "", t) or 1)))
        return _run(["wmctrl", "-s", str(n - 1)]) or f"Workspace {n}"
    if a == "brightness":
        parsed = _parse_brightness_target(t)
        if parsed is None:
            return _get_brightness()
        kind, value = parsed
        if kind == "error":
            return value
        if kind == "abs":
            return _set_brightness(value)
        cur_pct = _current_brightness_percent()
        if cur_pct is None:
            return ("ERROR: cannot read current brightness (no "
                    "/sys/class/backlight device, brightnessctl "
                    "unreadable); give an absolute percent 5-100.")
        return _set_brightness(cur_pct + value)
    if a == "display_info":
        scale = _gget("org.gnome.desktop.interface", "scaling-factor")
        text_scale = _gget("org.gnome.desktop.interface", "text-scaling-factor")
        res = _run(["xrandr", "--current"])
        cur = [l.strip() for l in res.splitlines() if "*" in l]
        return f"Scale factor: {scale} (1=100%, 2=200%)\nText scale: {text_scale}\nResolution: {cur}"
    if a == "night_light":
        on = _onoff(tl)
        if on is None: return "ERROR: night_light on or off?"
        err = _gset_verify("org.gnome.settings-daemon.plugins.color",
                           "night-light-enabled",
                           "true" if on else "false")
        return err or f"🌙 Night light {'on' if on else 'off'}."
    # --- power / radios (invalid value = ERROR, never status-as-success;
    # empty target = status query; every write is read-back verified) ---
    if a == "power_mode":
        modes = {"performance": "performance", "balanced": "balanced",
                 "power-saver": "power-saver", "saver": "power-saver",
                 "power saver": "power-saver"}
        if tl in modes:
            mode = modes[tl]
            out = _run(["powerprofilesctl", "set", mode])
            if "ERROR" in out or _failed_text(out):
                return out if out.startswith("ERROR") else \
                    f"ERROR: powerprofilesctl set {mode} failed: {out[:200]}"
            got = _run(["powerprofilesctl", "get"]).strip().splitlines()
            got = got[-1].strip() if got else ""
            if got != mode:
                return (f"ERROR: power mode did not stick: wanted "
                        f"{mode}, read back '{got}'.")
            return f"⚡ Power mode: {mode} (verified)"
        if tl:
            return (f"ERROR: power_mode '{t}' unknown. Use "
                    "performance, balanced, or power-saver.")
        return _run(["powerprofilesctl", "get"])
    if a == "battery":
        return _run(["upower", "-i", "/org/freedesktop/UPower/devices/battery_BAT0"])[:800] \
            if shutil.which("upower") else _run(["acpi", "-b"])
    if a == "wifi":
        on = _onoff(tl)
        if on is not None:
            want = "on" if on else "off"
            out = _run(["nmcli", "radio", "wifi", want])
            if "ERROR" in out or _failed_text(out):
                return out if out.startswith("ERROR") else \
                    f"ERROR: nmcli radio wifi {want} failed: {out[:200]}"
            state = _run(["nmcli", "-t", "-f", "WIFI", "general"]).strip()
            state = state.splitlines()[-1].strip().lower() if state else ""
            if state != ("enabled" if on else "disabled"):
                return (f"ERROR: Wi-Fi {want} did not stick: nmcli "
                        f"reports WIFI='{state}'.")
            return f"📶 Wi-Fi {want} (verified: {state})"
        if tl:
            return f"ERROR: wifi '{t}' unknown. Use on or off."
        return _run(["nmcli", "-t", "-f", "WIFI,STATE", "general"])
    if a == "bluetooth":
        on = _onoff(tl)
        if on is not None:
            want = "on" if on else "off"
            out = _run(["bluetoothctl", "power", want])
            # bluetoothctl prints 'Failed to set power ...' with rc 0
            if "ERROR" in out or _failed_text(out):
                return out if out.startswith("ERROR") else \
                    f"ERROR: bluetooth power {want} failed: {out[:200]}"
            show = _run(["bluetoothctl", "show"])
            m = re.search(r"Powered:\s*(yes|no)", show or "", re.I)
            if not m or (m.group(1).lower() == "yes") != on:
                return (f"ERROR: bluetooth {want} did not stick: "
                        f"{show[:200]}")
            return f"🔵 Bluetooth {want} (verified Powered: {m.group(1).lower()})"
        if tl:
            return f"ERROR: bluetooth '{t}' unknown. Use on or off."
        return _run(["bluetoothctl", "show"])[:500]
    if a == "airplane":
        on = _onoff(tl)
        if on is None: return "ERROR: airplane on or off?"
        out = _run(["nmcli", "radio", "all", "off" if on else "on"])
        if "ERROR" in out or _failed_text(out):
            return out if out.startswith("ERROR") else \
                f"ERROR: nmcli radio all failed: {out[:200]}"
        bt = _run(["bluetoothctl", "power", "off" if on else "on"])
        if "ERROR" in bt or _failed_text(bt):
            return (f"ERROR: airplane radios set but bluetooth "
                    f"{'off' if on else 'on'} failed: {bt[:200]}")
        state = _run(["nmcli", "-t", "-f", "WIFI", "general"]).strip()
        state = state.splitlines()[-1].strip().lower() if state else ""
        if state != ("disabled" if on else "enabled"):
            return (f"ERROR: airplane mode did not stick: nmcli "
                    f"reports WIFI='{state}'.")
        return f"✈️ Airplane mode {'on (wifi+bluetooth off)' if on else 'off'} (verified)."
    # --- settings GUI (direct panel + sidebar fallback) ---
    if a == "settings":
        return open_settings(tl)
    if a == "search_apps":
        # Verified menu ladder (ShowApplications/Activities/Super
        # hold/menu-button bounds), never a bare Super tap claimed
        # as opened -- that was a live failure.
        try:
            from hands import x11_hands as _x11
        except Exception:
            try:
                import x11_hands as _x11  # direct-module layout
            except Exception:
                _x11 = None
        if _x11 is None or not hasattr(_x11, "open_menu"):
            return ("ERROR: app search unavailable (x11_hands "
                    "open_menu missing); menu NOT opened.")
        out = str(_x11.open_menu() or "")
        if out.startswith("ERROR"):
            return out
        return (out + " Type the app name with desktop_action "
                "type, then click the exact result by name.")
    if a == "dnd":
        on = _onoff(tl)
        if on is None: return "ERROR: dnd on or off?"
        err = _gset_verify("org.gnome.desktop.notifications",
                           "show-banners", "false" if on else "true")
        return err or f"🔕 Do Not Disturb {'ON (banners hidden)' if on else 'OFF'}."
    if a == "notifications":
        return _run(["gdbus", "call", "--session", "--dest",
                     "org.freedesktop.Notifications", "--object-path",
                     "/org/freedesktop/Notifications", "--method",
                     "org.freedesktop.Notifications.GetCapabilities"])[:300] \
            + "\nTip: press Super+V or click clock for notification list."
    # --- capture / media / packages ---
    if a == "screenshot":
        return screenshot(t)
    if a in ("play_media", "play", "open_media"):
        return play_media(t, text or "vlc")
    if a in ("list_installed", "installed", "packages"):
        return list_installed(t)
    if a in ("which_app", "which"):
        return which_app(t)
    if a == "record_screen":
        # Preflight FIRST: no ffmpeg -> exact fix, never open Settings
        # or any GUI fallback pretending that records the screen.
        from core import deps
        if not shutil.which("ffmpeg"):
            ok, msg = deps.ensure("ffmpeg")
            if not ok:
                if not deps.helper_installed():
                    return ("ERROR: ffmpeg is missing, so screen recording "
                            "cannot start. Fix: run ./scripts/install-helper.sh "
                            "once in the grim-voice-agent folder, then ask "
                            "Grim to record again (Grim will auto-install "
                            "ffmpeg), or run one command: "
                            "sudo apt install -y ffmpeg")
                return (f"ERROR: ffmpeg is missing, so screen recording "
                        f"cannot start. {msg} Fix with one command: "
                        "sudo apt install -y ffmpeg")
        secs = _record_seconds(t)
        dest = _dest_guard(text or "~/Videos/grim-recording.mp4")
        if not dest:
            return "BLOCKED: recording path outside home / protected."
        dest = _unique_dest(dest)
        if not dest:
            return "ERROR: no free recording filename (1000 variants exist)."
        size = _xrandr_size() or "1920x1080"
        log_path = dest + ".log"
        try:
            log_fh = _open_record_log(log_path)
        except OSError as e:
            return f"ERROR: cannot open recording log {log_path}: {e}"
        try:
            proc = subprocess.Popen(
                ["ffmpeg", "-y", "-f", "x11grab", "-video_size", size,
                 "-framerate", "30", "-i", ENV["DISPLAY"],
                 "-t", str(secs), "-pix_fmt", "yuv420p", dest],
                env=ENV, stdout=subprocess.DEVNULL, stderr=log_fh)
        except OSError as e:
            log_fh.close()
            return f"ERROR: ffmpeg failed to start: {e}"
        log_fh.close()  # child holds its own fd
        err = _poll_recording(proc, dest, log_path)
        if err:
            return err
        return (f"🎥 Recording {secs}s ({size}, yuv420p) -> {dest} "
                f"(ffmpeg log: {log_path})")
    if a == "record_audio":
        secs = _record_seconds(t)
        dest = _dest_guard(text or "~/Music/grim-recording.wav")
        if not dest:
            return "BLOCKED: recording path outside home / protected."
        dest = _unique_dest(dest)
        if not dest:
            return "ERROR: no free recording filename (1000 variants exist)."
        from core import deps
        ok, msg = deps.ensure("parecord")
        if not ok:
            return msg
        log_path = dest + ".log"
        try:
            log_fh = _open_record_log(log_path)
        except OSError as e:
            return f"ERROR: cannot open recording log {log_path}: {e}"
        try:
            proc = subprocess.Popen(["timeout", str(secs), "parecord",
                                     "--file-format=wav", dest],
                                    env=ENV, stdout=subprocess.DEVNULL,
                                    stderr=log_fh)
        except OSError as e:
            log_fh.close()
            return f"ERROR: parecord failed to start: {e}"
        log_fh.close()
        err = _poll_recording(proc, dest, log_path)
        if err:
            return err
        return f"🎙️ Recording audio {secs}s -> {dest} (log: {log_path})"
    # --- updates / system ---
    if a == "update_check":
        out = _run(["apt", "list", "--upgradable"], timeout=20)
        if out.startswith("ERROR"):
            return f"Update check failed: {out}"
        pkgs = [l.split("/")[0] for l in out.splitlines() if "/" in l and "Listing" not in l]
        reboot = os.path.exists("/var/run/reboot-required")
        return (f"📦 Updates pending: {len(pkgs)}"
                + (f" ({', '.join(pkgs[:10])})" if pkgs else "")
                + f"\n🔄 Reboot pending: {'YES' if reboot else 'no'}")
    if a == "system_info":
        return (_run(["bash", "-c",
                      "hostnamectl 2>/dev/null | head -6; uname -r; "
                      "free -h | head -2; df -h / | tail -1"]))
    return (f"ERROR: unknown system action '{a}'. Use wallpaper_list/"
            "wallpaper_set/theme/accent/zorin_appearance/workspace/"
            "brightness/display_info/night_light/power_mode/battery/wifi/"
            "bluetooth/airplane/settings/search_apps/dnd/notifications/"
            "screenshot/record_screen/record_audio/play_media/"
            "list_installed/which_app/update_check/system_info")
