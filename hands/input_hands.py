"""Grim input hands ⌨️🖱️ — low-level keyboard/mouse injection, text-only.

One entry point: action(action, target="", text="") -> str.

Backend ladder (first that can do the job wins):
  1. AT-SPI invoke — click_name delegates to hands.x11_hands
     click_by_name (element by name, no coordinates) if importable.
     Prefer this over raw coordinates whenever an element name exists.
  2. evdev/uinput — REAL virtual keyboard+mouse device
     ("Grim Virtual Input"): python-evdev when importable, else
     direct /dev/uinput ioctls + input_event structs via
     fcntl/struct (no dependency). ABS_X/Y + REL_X/Y + wheel,
     BTN_LEFT/RIGHT/MIDDLE, full KEY_* map, SYN_REPORT framing.
     Only when /dev/uinput is writable (install-input.sh udev
     rule + input group); creation failure falls through.
  3. ydotool — when its daemon socket is live (Wayland-capable).
  4. xdotool (XTest) — X11 fallback for everything, and still the
     focus/pointer probe (getactivewindow/getmouselocation).
  GRIM_INPUT_BACKEND=auto|uinput|ydotool|xdotool forces a rung.
  backend_status reports the ACTIVE backend.

Human motion: mouse paths are cubic-bezier curves with ease
in-out acceleration, Fitts-law duration by distance, decaying
micro-jitter and a small overshoot+correct on long moves; clicks
have dwell, drags follow the path held, scroll has inertia
(ease-out notch spacing), typing has variable inter-key delays
with punctuation/word pauses. All math is pure + seeded-RNG
injectable (_rng) so tests are deterministic.

Contract (same spirit as system_api / small_controls):
- READ_ONLY actions never mutate the desktop.
- CONFIRM_ACTIONS must be confirmed by the caller (Grim's single
  permission gate) first — needs_confirm(action, target, text) also
  flags confirm-class key combos (Alt+F4, Super+L) in any action.
- Absent tool: read -> "SKIP: ...", write -> "ERROR: ... not
  available ... Run ./scripts/install-input.sh". Never fake success.
- Every command is an argv list, no shell. Coordinates, combos,
  numbers and JSON are validated BEFORE any command runs.
- _runner(cmd, timeout, input_text=None) -> (rc, out, err) and
  _sleep(seconds) are module-level and patchable for tests. The
  input_text extension exists only for `xclip -i` (clipboard paste
  path); _run falls back to a strict 2-arg runner if needed.

Argument conventions:
- key_combo/key_down/key_up   text="ctrl+s" (combo in text; target
                              accepted as fallback if text empty)
- key_hold                    text=combo, target=seconds (cap 5,
                              always released, even on error)
- type_text                   text=<text>, target=speed cps
                              (optional; ASCII -> xdotool type,
                              non-ASCII/Urdu/symbols -> clipboard
                              paste + restore, best effort)
- mouse_move                  target="x,y"
- mouse_move_smooth           target="x,y", text=steps (default 20)
- click/double_click/
  right_click/middle_click    target="x,y", text=BOUNDS PROOF
                              "bounds:bx,by,w,h" (or "snapshot @eN
                              bounds:bx,by,w,h"); centre must equal
                              x,y, size capped. Raw/guessed coords
                              and click-at-current-position refused.
- mouse_down/mouse_up         mouse_down target="x,y",
                              text="left|bounds:bx,by,w,h";
                              mouse_up always releases (never
                              blocked), text=left|right|middle
- drag                        target="x1,y1,x2,y2",
                              text="steps|bounds:..;bounds:.."
                              (both endpoint centres proven)
- scroll                      target="down:5" / "up" /
                              "down:5@x,y" + text=bounds proof
                              when @x,y present; focus verified,
                              changed focus aborts before wheel
- hover                       target="x,y", text=seconds (cap 10)
- click_name                  target=<exact AT-SPI element name>
- sequence                    text=JSON list of steps:
                              [{"do":"key","combo":"ctrl+s"},
                               {"do":"type","text":"..."},
                               {"do":"click_name","name":"Save"},
                               {"do":"wait","seconds":0.5},
                               {"do":"move","target":"x,y"}]
                              Focus (active window id) is verified
                              before every step; a focus change
                              aborts unless the step sets
                              "allow_focus_change": true.
- focus_window                target=<exact full title or window
                              id 0x...>; verified by active id
- active_window               (read-only) id + title
- backend_status              (read-only) ladder availability

Safety:
- Typing secrets is refused: text matching password=/passwd:/otp:/
  pin=/secret=/token=/api_key= style labels, or a target naming a
  password/OTP field. Grim never types credentials.
- Shutdown/session combos are refused outright (Ctrl+Alt+Delete,
  Ctrl+Alt+BackSpace, Ctrl+Alt+F1..F12 TTY switch, Alt+SysRq).
  Alt+F4 / Super+L / Ctrl+Alt+L are confirm-class.
- Coordinates validated -10000..10000 (negative = left/top
  monitor). Click/drag/scroll@coords/mouse_down require explicit
  snapshot bounds proof (above) or are refused as guessed.
- Focus is verified (readable active window id, unchanged) before
  key/type/paste/scroll; key_up/mouse_up releases are never
  blocked. Tab characters in typed/pasted text are refused
  (focus traversal).
- key_down/mouse_down holds are registered and AUTO-RELEASED
  after _HOLD_AUTO_RELEASE seconds if no key_up/mouse_up arrives.
- Combos validated by keysym regex with lowercase normalization
  at parity with x11_hands.normalize_key: Ctrl+N -> ctrl+n
  (capital with Ctrl/Alt/Super does NOT add Shift); only a bare
  capital becomes shift+<lower>.
- Rate limit: mutating actions are spaced by a minimum interval
  (the caller is delayed via _sleep, not failed). Anti-loop: the
  same (action, target, text) more than _LOOP_CAP times inside
  _LOOP_WINDOW seconds is refused.
"""
import fcntl
import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import threading
import time

ACTIONS = (
    "key_combo", "key_down", "key_up", "key_hold",
    "type_text",
    "mouse_move", "mouse_move_smooth",
    "click", "double_click", "right_click", "middle_click",
    "mouse_down", "mouse_up", "drag", "scroll", "hover",
    "click_name", "sequence",
    "focus_window", "active_window", "backend_status",
    "click_current_position", "dialog_enter", "window_process_map",
    "mouse_position",
)

READ_ONLY = frozenset({"active_window", "backend_status",
                       "mouse_position", "window_process_map"})

# Caller must confirm (Grim gate) before running these: arbitrary
# step lists, and press-and-hold actions that can leave a key or
# button stuck down if anything downstream goes wrong.
CONFIRM_ACTIONS = frozenset(
    {"sequence", "key_down", "mouse_down", "key_hold"})

_INSTALL_HINT = "Run ./scripts/install-input.sh"
_COORD_MAX = 10000
_TEXT_CAP = 4000
_HOLD_CAP = 5.0
_HOVER_CAP = 10.0
_STEPS_CAP = 100
_SEQ_CAP = 50
_MIN_INTERVAL = 0.05        # seconds between mutating actions
_LOOP_CAP = 30              # same signature per window
_LOOP_WINDOW = 10.0         # seconds
_lock = threading.Lock()
_last_action_at = 0.0
_recent = []                # [(signature, timestamp), ...]
_BOUNDS_MAX_W = 1600        # click-proof bounds cap (parity x11)
_BOUNDS_MAX_H = 1200
_HOLD_AUTO_RELEASE = 15.0   # seconds before a held key/button
                            # is auto-released by the registry
_holds = {}                 # (kind, value) -> Timer
_holds_lock = threading.Lock()
_timer_factory = threading.Timer   # patchable in tests
_rng = random.Random()      # patchable/seedable in tests


def needs_confirm(action, target="", text="") -> bool:
    """True if the caller must get user confirmation first.

    Covers CONFIRM_ACTIONS plus confirm-class combos (Alt+F4,
    Super+L, Ctrl+Alt+L) wherever they appear: key actions and
    sequence steps. Refused combos (Ctrl+Alt+Delete etc.) are NOT
    confirmable — action() rejects them regardless."""
    a = str(action or "").strip().lower()
    if a in CONFIRM_ACTIONS:
        return True
    combos = []
    if a in ("key_combo", "key_down", "key_up", "key_hold"):
        combos.append(str(text or target or ""))
    elif a == "sequence":
        try:
            steps = json.loads(str(text or ""))
        except (ValueError, TypeError):
            steps = []
        if isinstance(steps, list):
            combos += [str(s.get("combo") or s.get("text") or "")
                       for s in steps
                       if isinstance(s, dict) and s.get("do") == "key"]
    for combo in combos:
        norm, err = _normalize_combo(combo)
        if not err and norm in _CONFIRM_COMBOS:
            return True
    return False


# --- injectable runner / sleep / probes (patchable in tests) ----------
def _default_runner(cmd, timeout, input_text=None):
    env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")}
    try:
        r = subprocess.run(list(cmd), capture_output=True, text=True,
                           timeout=timeout, env=env,
                           input=input_text)
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: command not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{cmd[0]}: timed out after {timeout}s"
    except OSError as e:
        return 126, "", f"{cmd[0]}: {e}"
    return r.returncode, r.stdout or "", r.stderr or ""


_runner = _default_runner   # patchable: _runner(cmd, timeout) -> (rc,out,err)
_sleep = time.sleep         # patchable
_now = time.monotonic       # patchable
_which = shutil.which       # patchable


def _run(cmd, timeout=3, input_text=None):
    timeout = min(float(timeout or 3), 3.0)  # key/input max 3s
    cmd = list(cmd)
    if input_text is None:
        rc, out, err = _runner(cmd, timeout)
    else:
        try:
            rc, out, err = _runner(cmd, timeout, input_text)
        except TypeError:
            # Strict 2-arg runner (the documented signature): the
            # command still runs; only stdin content is unavailable
            # to it. The real default runner always receives it.
            rc, out, err = _runner(cmd, timeout)
    return int(rc), out or "", err or ""


def _uinput_writable():
    return os.access("/dev/uinput", os.W_OK)


def _load_x11_hands():
    """hands.x11_hands module or None. Lazy: importing it must never
    break input_hands on a box without the AT-SPI stack."""
    try:
        from hands import x11_hands
        return x11_hands
    except Exception:
        try:
            import x11_hands  # direct-module layout fallback
            return x11_hands
        except Exception:
            return None


def _reset_guards():
    """Clear rate-limit / anti-loop state (tests, fresh sessions)
    and release every registered hold — a fresh session must
    never inherit a stuck key/button."""
    global _last_action_at, _recent
    _release_all_holds()
    _close_uinput()
    with _lock:
        _last_action_at = 0.0
        _recent = []


# --- helpers ------------------------------------------------------------
def _bad(kind, value):
    return f"ERROR: invalid {kind} {value!r} (rejected, nothing run)"


def _absent(label, read_only=False):
    kind = "SKIP" if read_only else "ERROR"
    return (f"{kind}: {label} not available on this system. "
            f"{_INSTALL_HINT}")


def _fail(label, rc, out, err, read_only=False):
    if rc == 127:
        return _absent(label, read_only)
    detail = ((err or out or "").strip().splitlines() or
              [f"exit {rc}"])[0][:300]
    kind = "SKIP" if read_only else "ERROR"
    return f"{kind}: {label} failed (exit {rc}): {detail}"


def _coords(target, count):
    """'x, y[, x2, y2]' -> [ints] each -_COORD_MAX.._COORD_MAX
    (negative = monitor left of/above primary), else None."""
    t = str(target or "").strip()
    if not re.fullmatch(r"-?\d{1,5}(?:\s*,\s*-?\d{1,5}){%d}"
                        % (count - 1), t):
        return None
    vals = [int(p) for p in t.split(",")]
    return vals if all(abs(v) <= _COORD_MAX for v in vals) else None


def _float_in(value, lo, hi):
    try:
        v = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    if v != v or v in (float("inf"), float("-inf")):
        return None
    return v if lo <= v <= hi else None


def _steps(value, default=20):
    if value is None or str(value).strip() == "":
        return default
    v = _float_in(value, 1, _STEPS_CAP)
    return int(v) if v is not None else None


# --- bounds proof / focus verify / hold registry (chief fix) -------------
_BOUNDS_PROOF_RE = re.compile(
    r"(?:snapshot\s+@e\d+\s+)?bounds:(-?\d+),(-?\d+),(\d+),(\d+)"
    r"(?:;bounds:(-?\d+),(-?\d+),(\d+),(\d+))?")

def _bounds_proof_centres(proof, count):
    """[centre, ...] from explicit bounds proof text, or None.
    Exact format only: 'bounds:bx,by,w,h' [';bounds:...'] with an
    optional 'snapshot @eN' prefix; size capped so screen-sized
    bounds prove nothing. Negative origin = left/top monitor."""
    m = _BOUNDS_PROOF_RE.fullmatch(str(proof or "").strip())
    if not m:
        return None
    centres = []
    for base in (1, 5):
        if m.group(base) is None:
            break
        bx, by, w, h = (int(m.group(base + i)) for i in range(4))
        if not (0 < w <= _BOUNDS_MAX_W and 0 < h <= _BOUNDS_MAX_H
                and abs(bx) <= _COORD_MAX and abs(by) <= _COORD_MAX):
            return None
        centres.append((bx + w // 2, by + h // 2))
    return centres if len(centres) == count else None

def _proof_error(label, points, proof):
    """'' if proof centres == points exactly, else refusal.
    Raw coordinates without snapshot bounds proof are guessed
    coordinates and are never clicked/dragged/scrolled to."""
    centres = _bounds_proof_centres(proof, len(points))
    if centres is not None and centres == list(points):
        return ""
    return (f"ERROR: {label} refused: raw coordinates {points} "
            "without explicit snapshot bounds proof. Pass "
            "text='bounds:bx,by,w,h' (drag: "
            "'steps|bounds:bx,by,w,h;bounds:bx,by,w,h') with "
            "centre == the coordinate, from a desktop_snapshot; "
            "or use click_name. Never guess coordinates.")

def _verify_focus(label):
    """(active_id|None, error). Focus must be readable before
    key/type/paste/scroll input is sent (chief fix). xdotool
    ABSENT (127) returns the -1 sentinel instead: nothing can be
    sent via xdotool anyway, and downstream absent/ydotool-
    fallback handling gives the honest backend message."""
    rc, out, _ = _xdotool(["getactivewindow"])
    if rc == 127:
        return -1, ""
    active = None
    if rc == 0:
        try:
            active = int(out.strip().split()[0], 0)
        except (ValueError, IndexError):
            active = None
    if active is None:
        return None, (f"ERROR: {label} aborted: cannot verify the "
                      "active window (xdotool getactivewindow); "
                      "input NOT sent. Snapshot/focus first.")
    return active, ""

def _focus_held(label, want_id):
    """Error string if focus changed away from want_id."""
    if want_id == -1:
        return ""  # xdotool absent sentinel (see _verify_focus)
    if _active_id() != want_id:
        return (f"ERROR: {label} aborted: focus changed "
                f"(active window is no longer {want_id}); "
                "remaining input NOT sent.")
    return ""

# Hold registry: key_down/mouse_down (and key_hold while held)
# register here; a timer auto-releases after _HOLD_AUTO_RELEASE
# seconds so a forgotten/crashed hold never leaves a stuck
# modifier/button. key_up/mouse_up unregister on success; a
# FAILED release stays registered so the timer retries it.
def _register_hold(kind, value):
    with _holds_lock:
        old = _holds.pop((kind, value), None)
        if old is not None:
            old.cancel()
        timer = _timer_factory(_HOLD_AUTO_RELEASE, _auto_release,
                               args=(kind, value))
        timer.daemon = True
        _holds[(kind, value)] = timer
        timer.start()

def _unregister_hold(kind, value):
    with _holds_lock:
        timer = _holds.pop((kind, value), None)
    if timer is not None:
        timer.cancel()


def _send_release(kind, value):
    """Release via the backend ladder (never blocked). Returns
    (rc, out, err) shape for legacy callers."""
    if kind == "key":
        ok, _b, err = _dispatch_key(value, False)
    else:
        ok, _b, err = _dispatch_button(int(value), False)
    return (0, "", "") if ok else (1, "", err)


def _auto_release(kind, value):
    with _holds_lock:
        _holds.pop((kind, value), None)
    try:
        _send_release(kind, value)
    except Exception:
        pass  # best effort; nothing else can be done from a timer

def _release_all_holds():
    with _holds_lock:
        holds = list(_holds.items())
        _holds.clear()
    for (kind, value), timer in holds:
        timer.cancel()
        try:
            _send_release(kind, value)
        except Exception:
            pass


# --- key combo normalization ---------------------------------------------
_MODIFIERS = {"ctrl": "ctrl", "control": "ctrl", "control_l": "ctrl",
              "control_r": "ctrl", "alt": "alt", "alt_l": "alt",
              "alt_r": "alt", "shift": "shift", "shift_l": "shift",
              "shift_r": "shift", "super": "super", "super_l": "super",
              "super_r": "super", "meta": "super", "mod4": "super",
              "mod1": "alt", "hyper": "hyper"}
_NAMED = {"return": "Return", "enter": "Return", "escape": "Escape",
          "esc": "Escape", "tab": "Tab", "space": "space",
          "backspace": "BackSpace", "delete": "Delete", "del": "Delete",
          "insert": "Insert", "home": "Home", "end": "End",
          "page_up": "Page_Up", "pageup": "Page_Up", "prior": "Prior",
          "page_down": "Page_Down", "pagedown": "Page_Down",
          "next": "Next", "up": "Up", "down": "Down", "left": "Left",
          "right": "Right", "print": "Print", "pause": "Pause",
          "menu": "Menu", "capslock": "Caps_Lock",
          "caps_lock": "Caps_Lock", "numlock": "Num_Lock",
          "num_lock": "Num_Lock", "scrolllock": "Scroll_Lock",
          "sysrq": "Sys_Req", "sys_req": "Sys_Req",
          "minus": "minus", "equal": "equal", "comma": "comma",
          "period": "period", "slash": "slash",
          "backslash": "backslash", "semicolon": "semicolon",
          "apostrophe": "apostrophe", "grave": "grave",
          "bracketleft": "bracketleft",
          "bracketright": "bracketright"}
_PUNCT = {".": "period", ",": "comma", "/": "slash", "\\": "backslash",
          ";": "semicolon", "'": "apostrophe", "[": "bracketleft",
          "]": "bracketright", "-": "minus", "=": "equal",
          "`": "grave"}
_SHIFTED = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6",
            "&": "7", "*": "8", "(": "9", ")": "0", "_": "minus",
            "+": "equal", "{": "bracketleft", "}": "bracketright",
            "|": "backslash", ":": "semicolon", '"': "apostrophe",
            "<": "comma", ">": "period", "?": "slash", "~": "grave"}
_KEY_HINT = ("combo must be Mod+keysym, e.g. ctrl+s, Enter, alt+F4, "
             "Escape, ctrl+shift+t")
# Normalized forms. Refused = never sent, confirmation or not.
_REFUSED_COMBOS = frozenset(
    {"ctrl+alt+Delete", "ctrl+alt+BackSpace", "alt+Sys_Req",
     "ctrl+alt+Sys_Req"} |
    {f"ctrl+alt+F{n}" for n in range(1, 13)})
_CONFIRM_COMBOS = frozenset({"alt+F4", "super+l", "ctrl+alt+l"})


def _normalize_combo(combo):
    """(normalized xdotool combo|None, error).

    Lowercase normalization at PARITY with
    x11_hands.normalize_key (chief fix): Ctrl+N -> ctrl+n — a
    capital letter with Ctrl/Alt/Super must NOT add Shift
    (Ctrl+Shift+N is a different shortcut; Super+L must stay
    super+l so the confirm gate sees it). Only a BARE capital
    becomes shift+<lower>; explicit Shift stays. Named keys keep
    X keysym case (Return, F4, Page_Down)."""
    raw = str(combo or "").strip()
    if not raw or len(raw) > 40:
        return None, _bad(f"key combo ({_KEY_HINT})", combo)
    compact = re.sub(r"\s*\+\s*", "+", raw)
    if any(c.isspace() for c in compact):
        return None, _bad(f"key combo ({_KEY_HINT})", combo)
    if not re.fullmatch(r"[A-Za-z0-9_.\-+/\\;'\[\]=`,~!@#$%^&*(){}|:\"<>?]+",
                        compact):
        return None, _bad(f"key combo ({_KEY_HINT})", combo)
    parts = compact.split("+")
    # '+' itself as the key: "ctrl++" splits with an empty part.
    if parts and parts[-1] == "" and len(parts) >= 2:
        parts = parts[:-2] + ["+"] if parts[-2] == "" else parts
    if not parts or len(parts) > 4 or any(p == "" for p in parts):
        return None, _bad(f"key combo ({_KEY_HINT})", combo)
    mods = []
    for part in parts[:-1]:
        canon = _MODIFIERS.get(part.lower())
        if canon is None:
            return None, _bad(f"key modifier ({_KEY_HINT})", part)
        if canon in mods:
            return None, f"ERROR: duplicate key modifier {part!r}"
        mods.append(canon)
    last = parts[-1]
    low = last.lower()
    if len(parts) == 1 and low in _MODIFIERS:
        key = _MODIFIERS[low]          # bare modifier press
    elif len(last) == 1 and last.isalnum():
        key = low
        if last.isupper() and not mods:
            mods.append("shift")       # bare capital only
    elif len(last) == 1 and last in _PUNCT:
        key = _PUNCT[last]
    elif len(last) == 1 and last in _SHIFTED:
        key = _SHIFTED[last]
        if "shift" not in mods:
            mods.append("shift")
    elif re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", low):
        key = low.upper()
    elif low in _NAMED:
        key = _NAMED[low]
    else:
        return None, _bad(f"key ({_KEY_HINT})", last)
    return "+".join(mods + [key]), ""


def _combo_or_error(combo):
    """(normalized|None, error) including the refused-combo gate."""
    norm, err = _normalize_combo(combo)
    if err:
        return None, err
    if norm in _REFUSED_COMBOS:
        return None, (f"ERROR: key combo {combo!r} ({norm}) refused: "
                      "session/shutdown combos are never sent by Grim.")
    return norm, ""


# --- secret-typing refusal -------------------------------------------------
_SECRET_LABEL = re.compile(
    r"(?i)\b(password|passwd|pwd|otp|one[-\s]?time\s*(code|password)|"
    r"pin|secret|token|api[_\-]?key|private[_\-]?key)\s*[:=]")
_SECRET_TARGET = re.compile(
    r"(?i)\b(password|passwd|otp|pin|secret|credential)s?\b")


def _secret_error(text, target=""):
    if _SECRET_LABEL.search(str(text or "")):
        return ("ERROR: typing refused: text looks like a labelled "
                "secret (password=/otp:/token=...). Grim never types "
                "credentials; type it yourself.")
    if _SECRET_TARGET.search(str(target or "")):
        return ("ERROR: typing refused: target names a password/OTP "
                "field. Grim never types credentials; type it "
                "yourself.")
    return ""


# --- human motion math (pure, seeded-RNG injectable) ------------------------
def _fitts_duration(distance, target_width=24.0):
    """Fitts's law movement time (seconds): a + b*log2(D/W + 1),
    clamped to a human range. Longer distance / smaller target =
    slower; a zero-distance move still takes a beat."""
    d = max(0.0, float(distance))
    w = max(4.0, float(target_width))
    return min(1.2, max(0.12, 0.08 + 0.13 * math.log2(d / w + 1.0)))


def _ease_in_out(t):
    """Smootherstep: zero velocity at both ends, monotonic in t."""
    t = min(1.0, max(0.0, float(t)))
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def _bezier_point(p0, p1, p2, p3, t):
    u = 1.0 - t
    a, b, c, d = u ** 3, 3 * u * u * t, 3 * u * t * t, t ** 3
    return (a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0],
            a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1])


def _human_path(start, end, steps=None, rng=None, overshoot=True):
    """[(x, y, delay_after), ...] human mouse path start->end.

    Cubic bezier with perpendicular control-point bow, ease
    in-out parameterisation (slow-fast-slow), micro-jitter that
    decays to zero at the target (bounded 2px), and on long
    moves a small overshoot past the target then correction
    back. Final point is EXACTLY end. Delays sum to the Fitts
    duration for the distance."""
    rng = rng or _rng
    sx, sy = float(start[0]), float(start[1])
    ex, ey = float(end[0]), float(end[1])
    dx, dy = ex - sx, ey - sy
    dist = math.hypot(dx, dy)
    duration = _fitts_duration(dist)
    if steps is None:
        steps = int(min(90, max(8, round(duration * 60))))
    steps = max(1, int(steps))
    if dist < 1.0:
        return [(round(ex), round(ey), 0.0)]
    ux, uy = dx / dist, dy / dist          # along-track unit
    px, py = -uy, ux                        # perpendicular unit
    bow = dist * rng.uniform(0.04, 0.14) * rng.choice((-1, 1))
    p0 = (sx, sy)
    p1 = (sx + dx * 0.3 + px * bow, sy + dy * 0.3 + py * bow)
    p2 = (sx + dx * 0.7 + px * bow * 0.6, sy + dy * 0.7 + py * bow * 0.6)
    # Overshoot: along-track bump peaking just before arrival,
    # decaying to zero at the exact target (pass + correct).
    over = min(12.0, dist * 0.03) if (overshoot and dist > 80) else 0.0
    p3 = (ex, ey)
    points = []
    for i in range(1, steps + 1):
        t = _ease_in_out(i / steps)
        x, y = _bezier_point(p0, p1, p2, p3, t)
        frac = i / steps
        if over and frac > 0.85 and i < steps:
            k = (frac - 0.85) / 0.15
            bump = over * math.sin(math.pi * k)
            x += ux * bump
            y += uy * bump
        # decaying micro-jitter, zero at both ends, bounded 2px
        amp = 2.0 * math.sin(math.pi * min(1.0, i / steps))
        if i < steps and amp > 0:
            x += px * rng.uniform(-amp, amp)
            y += py * rng.uniform(-amp, amp)
        points.append((round(x), round(y)))
    points[-1] = (round(ex), round(ey))     # exact landing
    # Per-step delays: roughly even in eased time, slight human
    # variation, normalised so they sum to the Fitts duration.
    raw = [rng.uniform(0.8, 1.2) for _ in range(steps)]
    scale = duration / sum(raw)
    return [(x, y, r * scale) for (x, y), r in zip(points, raw)]


def _scroll_inertia_delays(amount, rng=None):
    """Ease-out notch spacing: fast first notches, slowing tail
    (wheel inertia). Returns `amount` delays summing ~45ms/notch
    capped at 1.2s total."""
    rng = rng or _rng
    amount = max(1, int(amount))
    total = min(1.2, 0.045 * amount)
    weights = [1.0 + 1.6 * (i / max(1, amount - 1)) if amount > 1
               else 1.0 for i in range(amount)]
    weights = [w * rng.uniform(0.85, 1.15) for w in weights]
    scale = total / sum(weights)
    return [w * scale for w in weights]


def _click_dwell(rng=None):
    """Button down->up dwell, human range 45-110ms."""
    return (rng or _rng).uniform(0.045, 0.110)


def _typing_delays(text, cps=None, rng=None):
    """Variable inter-key delays (len(text)-1 entries): base rate
    from cps (default ~22cps human), faster inside words, pauses
    after space/punctuation/newline, occasional thinking pause.
    Every delay bounded 8ms..600ms."""
    rng = rng or _rng
    base = 1.0 / cps if cps else 0.055
    delays = []
    since_pause = 0
    for ch in str(text)[:-1]:
        d = base * rng.uniform(0.55, 1.5)
        if ch == " ":
            d += rng.uniform(0.02, 0.09)
        elif ch in ".!?":
            d += rng.uniform(0.12, 0.30)
        elif ch in ",;:":
            d += rng.uniform(0.05, 0.14)
        elif ch == "\n":
            d += rng.uniform(0.08, 0.20)
        since_pause += 1
        if since_pause >= rng.randint(10, 18):
            d += rng.uniform(0.08, 0.25)   # thinking pause
            since_pause = 0
        delays.append(min(0.6, max(0.008, d)))
    return delays


# --- backend ladder: AT-SPI > uinput > ydotool > xdotool ---------------------
# evdev KEY_* codes (linux/input-event-codes.h) for the full
# keyboard Grim can name, plus buttons/wheel/abs axes.
_EV_SYN, _EV_KEY, _EV_REL, _EV_ABS = 0, 1, 2, 3
_SYN_REPORT = 0
_REL_X, _REL_Y, _REL_HWHEEL, _REL_WHEEL = 0, 1, 6, 8
_ABS_X, _ABS_Y = 0, 1
_BTN_CODES = {1: 0x110, 2: 0x112, 3: 0x111}   # LEFT MIDDLE RIGHT
_KEY_CODES = {
    "esc": 1, "escape": 1,
    "1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8,
    "8": 9, "9": 10, "0": 11, "minus": 12, "equal": 13,
    "backspace": 14, "tab": 15,
    "q": 16, "w": 17, "e": 18, "r": 19, "t": 20, "y": 21,
    "u": 22, "i": 23, "o": 24, "p": 25, "bracketleft": 26,
    "bracketright": 27, "return": 28, "ctrl": 29,
    "a": 30, "s": 31, "d": 32, "f": 33, "g": 34, "h": 35,
    "j": 36, "k": 37, "l": 38, "semicolon": 39, "apostrophe": 40,
    "grave": 41, "shift": 42, "backslash": 43,
    "z": 44, "x": 45, "c": 46, "v": 47, "b": 48, "n": 49,
    "m": 50, "comma": 51, "period": 52, "slash": 53,
    "alt": 56, "space": 57, "caps_lock": 58,
    "f1": 59, "f2": 60, "f3": 61, "f4": 62, "f5": 63, "f6": 64,
    "f7": 65, "f8": 66, "f9": 67, "f10": 68,
    "num_lock": 69, "scroll_lock": 70,
    "home": 102, "up": 103, "page_up": 104, "left": 105,
    "right": 106, "end": 107, "down": 108, "page_down": 109,
    "insert": 110, "delete": 111, "pause": 119,
    "super": 125, "menu": 139, "print": 210, "hyper": 126,
    "f11": 87, "f12": 88,
    **{f"f{n}": 182 + n for n in range(13, 25)},   # F13..F24
}
# Normalized keysym name -> code lookup is case-insensitive on the
# _NAMED spellings (Return/Page_Down/Caps_Lock/...).
_KEY_CODES.update({k.lower(): v for k, v in list(_KEY_CODES.items())})


def _combo_key_codes(norm):
    """Normalized combo -> [evdev codes mods..., key] or None."""
    codes = []
    for part in str(norm).split("+"):
        code = _KEY_CODES.get(part.lower())
        if code is None:
            return None
        codes.append(code)
    return codes or None


_CHAR_KEYS = {}
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    _CHAR_KEYS[_c] = (_KEY_CODES[_c], False)
    if _c.isalpha():
        _CHAR_KEYS[_c.upper()] = (_KEY_CODES[_c], True)
for _sym, _base in _SHIFTED.items():
    _CHAR_KEYS[_sym] = (_KEY_CODES[_base], True)
for _sym, _name in _PUNCT.items():
    _CHAR_KEYS[_sym] = (_KEY_CODES[_name], False)
_CHAR_KEYS.update({" ": (_KEY_CODES["space"], False),
                   "\n": (_KEY_CODES["return"], False)})


def _char_key(ch):
    """(evdev code, needs_shift) for a typeable ASCII char/None."""
    return _CHAR_KEYS.get(ch)


# uinput ioctls: _IOW('U', nr, int) / _IO('U', nr)
def _iow(nr):
    return (1 << 30) | (4 << 16) | (0x55 << 8) | nr


_UI_DEV_CREATE = 0x5501
_UI_DEV_DESTROY = 0x5502
_UI_SET_EVBIT = _iow(100)
_UI_SET_KEYBIT = _iow(101)
_UI_SET_RELBIT = _iow(102)
_UI_SET_ABSBIT = _iow(103)
# struct input_event (64-bit): timeval + type + code + value
_EVENT_STRUCT = struct.Struct("llHHi")
# struct uinput_user_dev: name[80], id{4x u16}, ff_effects_max,
# absmax/absmin/absfuzz/absflat[64] each
_USER_DEV_STRUCT = struct.Struct("80s4HI64i64i64i64i")


def _pack_event(ev_type, code, value, sec=0, usec=0):
    return _EVENT_STRUCT.pack(sec, usec, ev_type, code, value)


def _pack_user_dev(name, width, height):
    absmax = [0] * 64
    absmax[_ABS_X] = max(1, int(width) - 1)
    absmax[_ABS_Y] = max(1, int(height) - 1)
    return _USER_DEV_STRUCT.pack(
        name.encode()[:79], 0x03, 0x1209, 0x4747, 1, 0,
        *absmax, *([0] * 64), *([0] * 64), *([0] * 64))


def _screen_size():
    """(width, height) via xdotool probe, else 1920x1080. Only
    sizes the ABS axis range; out-of-range moves use REL deltas."""
    rc, out, _ = _run(["xdotool", "getdisplaygeometry"], timeout=5)
    if rc == 0:
        m = re.match(r"\s*(\d+)\s+(\d+)", out or "")
        if m:
            return int(m.group(1)), int(m.group(2))
    return 1920, 1080


class _UInputDevice:
    """Real virtual keyboard+mouse. python-evdev when importable,
    else direct /dev/uinput ioctls. opener/ioctl/write/close are
    injectable so tests mock the kernel boundary exactly."""

    def __init__(self, opener=None, ioctl=None, write=None,
                 close=None, size=None, use_evdev=None):
        self._opener = opener or os.open
        self._ioctl = ioctl or fcntl.ioctl
        self._write = write or os.write
        self._close = close or os.close
        self.width, self.height = size or _screen_size()
        self._fd = None
        self._evdev_ui = None
        self._pos = None
        self.backend_name = "uinput"
        if use_evdev is None:
            use_evdev = self._try_evdev()
        if not use_evdev:
            self._create_ctypes()
            self.backend_name = "uinput (direct ioctl)"
        else:
            self.backend_name = "uinput (python-evdev)"

    def _try_evdev(self):
        try:
            from evdev import AbsInfo, UInput, ecodes
        except Exception:
            return False
        caps = {
            ecodes.EV_KEY: sorted(set(_KEY_CODES.values())
                                  | set(_BTN_CODES.values())),
            ecodes.EV_REL: [_REL_X, _REL_Y, _REL_WHEEL, _REL_HWHEEL],
            ecodes.EV_ABS: [
                (_ABS_X, AbsInfo(0, 0, self.width - 1, 0, 0, 0)),
                (_ABS_Y, AbsInfo(0, 0, self.height - 1, 0, 0, 0))],
        }
        self._evdev_ui = UInput(caps, name="Grim Virtual Input",
                                bustype=0x03, vendor=0x1209,
                                product=0x4747, version=1)
        return True

    def _create_ctypes(self):
        fd = self._opener("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        try:
            for ev in (_EV_KEY, _EV_REL, _EV_ABS):
                self._ioctl(fd, _UI_SET_EVBIT, ev)
            for code in sorted(set(_KEY_CODES.values())
                               | set(_BTN_CODES.values())):
                self._ioctl(fd, _UI_SET_KEYBIT, code)
            for code in (_REL_X, _REL_Y, _REL_WHEEL, _REL_HWHEEL):
                self._ioctl(fd, _UI_SET_RELBIT, code)
            for code in (_ABS_X, _ABS_Y):
                self._ioctl(fd, _UI_SET_ABSBIT, code)
            self._write(fd, _pack_user_dev("Grim Virtual Input",
                                           self.width, self.height))
            self._ioctl(fd, _UI_DEV_CREATE)
        except Exception:
            try:
                self._close(fd)
            except Exception:
                pass
            raise
        self._fd = fd

    def emit(self, ev_type, code, value):
        if self._evdev_ui is not None:
            self._evdev_ui.write(ev_type, code, value)
        else:
            self._write(self._fd, _pack_event(ev_type, code, value))

    def syn(self):
        if self._evdev_ui is not None:
            self._evdev_ui.syn()
        else:
            self.emit(_EV_SYN, _SYN_REPORT, 0)

    def key(self, codes, pressed):
        """Press/release a code list; release in reverse order.
        On failure mid-press, best-effort release everything."""
        seq = list(codes) if pressed else list(reversed(codes))
        try:
            for code in seq:
                self.emit(_EV_KEY, code, 1 if pressed else 0)
                self.syn()
        except Exception:
            if pressed:
                for code in reversed(codes):
                    try:
                        self.emit(_EV_KEY, code, 0)
                        self.syn()
                    except Exception:
                        pass
            raise

    def button(self, button, pressed):
        self.emit(_EV_KEY, _BTN_CODES[button], 1 if pressed else 0)
        self.syn()

    def move_abs(self, x, y):
        x, y = int(x), int(y)
        if 0 <= x < self.width and 0 <= y < self.height:
            self.emit(_EV_ABS, _ABS_X, x)
            self.emit(_EV_ABS, _ABS_Y, y)
            self.syn()
        elif self._pos is not None:
            # Negative / multi-monitor coords: relative delta.
            self.emit(_EV_REL, _REL_X, x - self._pos[0])
            self.emit(_EV_REL, _REL_Y, y - self._pos[1])
            self.syn()
        else:
            # Unknown origin + out of ABS range: clamp into range
            # so the pointer at least lands on the primary screen.
            self.emit(_EV_ABS, _ABS_X, min(max(x, 0), self.width - 1))
            self.emit(_EV_ABS, _ABS_Y, min(max(y, 0), self.height - 1))
            self.syn()
        self._pos = (x, y)

    def wheel(self, direction, amount=1):
        code = _REL_WHEEL if direction in ("up", "down") \
            else _REL_HWHEEL
        sign = 1 if direction in ("up", "right") else -1
        self.emit(_EV_REL, code, sign * int(amount))
        self.syn()

    def close(self):
        try:
            if self._evdev_ui is not None:
                self._evdev_ui.close()
                self._evdev_ui = None
            elif self._fd is not None:
                try:
                    self._ioctl(self._fd, _UI_DEV_DESTROY)
                finally:
                    self._close(self._fd)
                    self._fd = None
        except Exception:
            self._fd = None
            self._evdev_ui = None


_uinput_device = None
_uinput_failed_at = 0.0
_uinput_factory = None      # patchable: () -> device (tests)
_uinput_lock = threading.Lock()


def _backend_pref():
    pref = os.environ.get("GRIM_INPUT_BACKEND", "auto").strip().lower()
    return pref if pref in ("auto", "uinput", "ydotool",
                            "xdotool") else "auto"


def _ydotool_ready():
    """ydotool binary + live daemon socket (binary alone lies)."""
    if not _which("ydotool"):
        return False
    sock = os.environ.get("YDOTOOL_SOCKET", "/tmp/.ydotool_socket")
    return os.path.exists(sock)


def _get_uinput():
    """Singleton device or None. Creation failure is cached for
    60s so a broken /dev/uinput does not stall every action."""
    global _uinput_device, _uinput_failed_at
    if _backend_pref() in ("ydotool", "xdotool"):
        return None
    with _uinput_lock:
        if _uinput_device is not None:
            return _uinput_device
        if _uinput_failed_at and _now() - _uinput_failed_at < 60:
            return None
        if _uinput_factory is None and not _uinput_writable():
            return None
        try:
            _uinput_device = (_uinput_factory() if _uinput_factory
                              else _UInputDevice())
        except Exception:
            _uinput_device = None
            _uinput_failed_at = _now()
            return None
        return _uinput_device


def _close_uinput():
    global _uinput_device, _uinput_failed_at
    with _uinput_lock:
        dev, _uinput_device = _uinput_device, None
        _uinput_failed_at = 0.0
    if dev is not None:
        dev.close()


def _active_backend():
    """Name of the rung that will serve the next raw input."""
    pref = _backend_pref()
    if pref == "xdotool":
        return "xdotool" if _which("xdotool") else None
    if pref == "ydotool":
        return "ydotool" if _ydotool_ready() else None
    if _uinput_device is not None or _uinput_factory is not None \
            or _uinput_writable():
        if pref == "uinput" or True:
            return "uinput"
    if pref == "uinput":
        return None
    if _ydotool_ready():
        return "ydotool"
    if _which("xdotool"):
        return "xdotool"
    return None


def _backend_status():
    x11 = _load_x11_hands()
    active = _active_backend()
    lines = [
        "⌨️ Input backends (ladder order):",
        f"1. AT-SPI invoke (click_name via hands.x11_hands): "
        f"{'available' if x11 is not None else 'NOT importable'}",
        f"2. evdev/uinput (real virtual keyboard+mouse): "
        f"/dev/uinput {'writable' if _uinput_writable() else 'not writable'}"
        + (f", device created ({_uinput_device.backend_name})"
           if _uinput_device is not None else ", device on first use"),
        f"3. ydotool (needs ydotoold socket): "
        f"{_which('ydotool') or 'NOT installed'}"
        f"{' + daemon socket live' if _ydotool_ready() else ''}",
        f"4. xdotool (XTest fallback + focus/pointer probe): "
        f"{_which('xdotool') or 'NOT installed'}",
        f"   xclip (unicode paste): {_which('xclip') or 'NOT installed'}",
        f"   wmctrl (focus_window): {_which('wmctrl') or 'NOT installed'}",
        f"   held keys/buttons (auto-release "
        f"{_HOLD_AUTO_RELEASE:g}s): {len(_holds)}",
        f"▶ Active backend (uinput PRIMARY): {active or 'NONE — ' + _INSTALL_HINT}",
        ("   uinput setup: writable" if _uinput_writable() else
         "   uinput setup: NOT writable — run ./scripts/install-input.sh then logout/login; fallback reason: /dev/uinput permission"),
    ]
    return "\n".join(lines)


def _xdotool(args, timeout=3, label="xdotool"):
    """Run xdotool. Returns (rc, out, err)."""
    return _run(["xdotool", *args], timeout=timeout)


def _no_backend(label):
    return (f"ERROR: {label}: no input backend available "
            f"(uinput not writable, ydotool daemon absent, "
            f"xdotool missing). {_INSTALL_HINT}")


_BUTTONS = {"left": 1, "middle": 2, "right": 3,
            "1": 1, "2": 2, "3": 3}
_SCROLL_BUTTONS = {"up": 4, "down": 5, "left": 6, "right": 7}


# --- backend dispatch: uinput > ydotool > xdotool ---------------------------
# Each returns (ok, backend_name, error_string). A uinput failure
# closes the device and falls through to the next rung for THIS
# action; nothing is double-sent (key press failure releases).
def _dispatch_key(norm, pressed, xdotool_name=None):
    codes = _combo_key_codes(norm)
    dev = _get_uinput()
    if dev is not None and codes:
        try:
            dev.key(codes, pressed)
            return True, dev.backend_name, ""
        except Exception:
            _close_uinput()
    if _backend_pref() in ("auto", "ydotool") and _ydotool_ready() \
            and codes:
        seq = codes if pressed else list(reversed(codes))
        args = ["ydotool", "key"] + \
            [f"{c}:{1 if pressed else 0}" for c in seq]
        rc, out, err = _run(args)
        if rc == 0:
            return True, "ydotool", ""
        if _backend_pref() == "ydotool":
            return False, "ydotool", _fail("ydotool key", rc, out, err)
    if _backend_pref() in ("auto", "xdotool"):
        verb = "keydown" if pressed else "keyup"
        # xdotool_name: real X keysym for callers that need it
        # (hold_super_key sends Super_L; 'super' alone is not an
        # X keysym name). Default keeps the normalized form.
        rc, out, err = _xdotool([verb, "--clearmodifiers", "--",
                                 xdotool_name or norm])
        if rc == 0:
            return True, "xdotool", ""
        if rc != 127:
            return False, "xdotool", _fail(f"{verb} {norm}", rc, out, err)
    return False, "", _no_backend(f"key {norm}")


def _dispatch_key_tap(norm):
    ok, backend, err = _dispatch_key(norm, True)
    if not ok:
        return ok, backend, err
    try:
        _sleep(_rng.uniform(0.04, 0.09))   # human key dwell
    except Exception:
        pass
    ok2, backend2, err2 = _dispatch_key(norm, False)
    if not ok2:
        # Release via any rung before reporting.
        _send_release("key", norm)
        return False, backend2, err2
    return True, backend, ""


def _dispatch_move(x, y):
    dev = _get_uinput()
    if dev is not None:
        try:
            dev.move_abs(x, y)
            return True, dev.backend_name, ""
        except Exception:
            _close_uinput()
    if _backend_pref() in ("auto", "ydotool") and _ydotool_ready():
        rc, out, err = _run(["ydotool", "mousemove", "--absolute",
                             "-x", str(x), "-y", str(y)])
        if rc == 0:
            return True, "ydotool", ""
        if _backend_pref() == "ydotool":
            return False, "ydotool", _fail("ydotool move", rc, out, err)
    if _backend_pref() in ("auto", "xdotool"):
        rc, out, err = _xdotool(
            ["mousemove", "--", str(x), str(y)])
        if rc == 0:
            return True, "xdotool", ""
        if rc != 127:
            return False, "xdotool", _fail("mouse_move", rc, out, err)
    return False, "", _no_backend("mouse_move")


def _dispatch_button(button, pressed):
    dev = _get_uinput()
    if dev is not None:
        try:
            dev.button(button, pressed)
            return True, dev.backend_name, ""
        except Exception:
            _close_uinput()
    if _backend_pref() in ("auto", "ydotool") and _ydotool_ready() \
            and pressed:
        # ydotool click is press+release in one; hold semantics
        # need the raw codes: 0x40=down/0x80=up OR button index.
        code = 0x40 | (button - 1)
        rc, out, err = _run(["ydotool", "click", hex(code)])
        if rc == 0:
            return True, "ydotool", ""
        if _backend_pref() == "ydotool":
            return False, "ydotool", _fail("ydotool button", rc, out, err)
    if _backend_pref() in ("auto", "ydotool") and _ydotool_ready() \
            and not pressed:
        code = 0x80 | (button - 1)
        rc, out, err = _run(["ydotool", "click", hex(code)])
        if rc == 0:
            return True, "ydotool", ""
        if _backend_pref() == "ydotool":
            return False, "ydotool", _fail("ydotool button", rc, out, err)
    if _backend_pref() in ("auto", "xdotool"):
        verb = "mousedown" if pressed else "mouseup"
        rc, out, err = _xdotool([verb, str(button)])
        if rc == 0:
            return True, "xdotool", ""
        if rc != 127:
            return False, "xdotool", _fail(verb, rc, out, err)
    return False, "", _no_backend("mouse button")


def _dispatch_wheel(direction):
    """One wheel notch with inertia handled by the caller."""
    dev = _get_uinput()
    if dev is not None:
        try:
            dev.wheel(direction, 1)
            return True, dev.backend_name, ""
        except Exception:
            _close_uinput()
    if _backend_pref() in ("auto", "ydotool") and _ydotool_ready():
        delta = {"up": ("-y", "-1"), "down": ("-y", "1"),
                 "left": ("-x", "-1"), "right": ("-x", "1")}[direction]
        rc, out, err = _run(["ydotool", "mousemove", "--wheel",
                             delta[0], delta[1]])
        if rc == 0:
            return True, "ydotool", ""
        if _backend_pref() == "ydotool":
            return False, "ydotool", _fail("ydotool wheel", rc, out, err)
    if _backend_pref() in ("auto", "xdotool"):
        rc, out, err = _xdotool(
            ["click", str(_SCROLL_BUTTONS[direction])])
        if rc == 0:
            return True, "xdotool", ""
        if rc != 127:
            return False, "xdotool", _fail("scroll", rc, out, err)
    return False, "", _no_backend("scroll")


# --- keyboard ---------------------------------------------------------------

def _key_event(verb, combo, verified_id=None):
    """verb: key | keydown | keyup. Focus verified before key/
    keydown (verified_id = sequence baseline, already checked);
    keyup is a release and is NEVER blocked by focus. keydown
    registers an auto-release hold; keyup unregisters on success
    (a failed release stays registered for the timer retry)."""
    norm, err = _combo_or_error(combo)
    if err:
        return err
    if verb != "keyup" and verified_id is None:
        _active, err = _verify_focus(verb)
        if err:
            return err
    if verb == "key":
        ok, backend, err = _dispatch_key_tap(norm)
    else:
        ok, backend, err = _dispatch_key(norm, verb == "keydown")
    if not ok:
        return err
    if verb == "keydown":
        _register_hold("key", norm)
    elif verb == "keyup":
        _unregister_hold("key", norm)
    return f"⌨️ {verb} {norm} ({backend})"



def _key_hold(combo, target):
    norm, err = _combo_or_error(combo)
    if err:
        return err
    secs = 1.0 if str(target or "").strip() == "" \
        else _float_in(target, 0, 3600)
    if secs is None:
        return _bad("key_hold seconds", target)
    secs = min(secs, _HOLD_CAP)
    _active, err = _verify_focus("key_hold")
    if err:
        return err
    ok, backend, err = _dispatch_key(norm, True)
    if not ok:
        _dispatch_key(norm, False)   # never leave half-pressed
        return err
    _register_hold("key", norm)
    failure = ""
    try:
        _sleep(secs)
    except Exception as e:                     # release in finally
        failure = f"hold interrupted ({e})"
    finally:
        ok2, _b2, err2 = _dispatch_key(norm, False)
    if ok2:
        _unregister_hold("key", norm)
    # failed release: stays registered, auto-release retries it
    if failure:
        return f"ERROR: key_hold {norm} {failure}; key released."
    if not ok2:
        return (f"ERROR: key_hold {norm} held {secs:g}s but release "
                f"failed: {err2[:200]}. "
                "Tap the key manually if it feels stuck.")
    return f"⌨️ Held {norm} for {secs:g}s (released, {backend})"


def hold_super_key(seconds=0.15):
    """Hold Super_L ~150ms and release, for the shell application
    menu (Zorin Menu / ArcMenu / Activities bind the Super key).

    Deliberately NO focus verification: the menu belongs to
    gnome-shell, which is never the active window, and on an empty
    desktop there may be no active window at all -- _verify_focus
    would refuse exactly when the menu is needed. Backend order is
    the normal dispatch ladder (uinput > ydotool > xdotool), so a
    real virtual-keyboard Super_L is sent when uinput is writable.
    The key is always released (finally + auto-release registry);
    a failed release is reported, never hidden. Returns a status
    string naming the backend, or ERROR:... -- the caller must
    still verify the menu actually opened (snapshot change)."""
    try:
        secs = float(seconds)
    except (TypeError, ValueError):
        secs = 0.15
    secs = min(1.0, max(0.05, secs))
    ok, backend, err = _dispatch_key("super", True,
                                     xdotool_name="Super_L")
    if not ok:
        _dispatch_key("super", False,
                      xdotool_name="Super_L")  # never half-pressed
        return err or _no_backend("Super_L hold")
    _register_hold("key", "super")
    failure = ""
    try:
        _sleep(secs)
    except Exception as e:                     # release in finally
        failure = f"hold interrupted ({e})"
    finally:
        ok2, _b2, err2 = _dispatch_key("super", False,
                                       xdotool_name="Super_L")
    if ok2:
        _unregister_hold("key", "super")
    # failed release: stays registered, auto-release retries it
    if failure:
        return f"ERROR: Super_L hold {failure}; key released."
    if not ok2:
        return (f"ERROR: Super_L held {secs:g}s via {backend} but "
                f"release failed: {err2[:200]}. Tap Super manually "
                "if it feels stuck.")
    return (f"⌨️ Held Super_L for {secs:g}s (released, {backend})")


def _type_text(text, target, verified_id=None):
    text = str(text or "").replace("\x00", "")
    if not text:
        return "ERROR: nothing to type."
    if "\t" in text:
        return ("ERROR: type refused: text contains a tab "
                "(focus traversal/completion). Remove tabs.")
    if len(text) > _TEXT_CAP:
        return f"ERROR: text too long to type safely ({_TEXT_CAP} max)."
    # target is speed cps; a non-numeric target naming a password /
    # OTP field is the secret-typing refusal, anything else invalid.
    err = _secret_error(text, target if not _is_number(target) else "")
    if err:
        return err
    cps = None
    if str(target or "").strip() != "":
        cps = _float_in(target, 1, 500)
        if cps is None:
            return _bad("type_text speed cps (1-500)", target)
    focus_id = verified_id
    if focus_id is None:
        focus_id, err = _verify_focus("type_text")
        if err:
            return err
    if all(ord(c) < 128 for c in text):
        return _type_ascii_human(text, cps, focus_id)
    return _paste_text(text, focus_id)



def _type_ascii_human(text, cps, focus_id):
    """Human typing: variable inter-key delays, punctuation and
    thinking pauses, focus re-checked every ~40 chars. uinput
    sends real per-key events; ydotool/xdotool send per-word
    chunks with the same delay profile between chunks."""
    delays = _typing_delays(text, cps)
    dev = _get_uinput()
    if dev is not None:
        shift = _KEY_CODES["shift"]
        try:
            for i, ch in enumerate(text):
                if i and i % 40 == 0:
                    err = _focus_held("type_text", focus_id)
                    if err:
                        return (f"ERROR: focus lost mid-type after "
                                f"{i}/{len(text)} chars; remaining "
                                "text NOT sent.")
                code, need_shift = _char_key(ch)
                codes = [shift, code] if need_shift else [code]
                dev.key(codes, True)
                try:
                    _sleep(_rng.uniform(0.035, 0.085))  # key dwell
                finally:
                    dev.key(codes, False)
                if i < len(delays):
                    _sleep(delays[i])
            return (f"⌨️ Typed {len(text)} chars "
                    f"(human rhythm, {dev.backend_name})")
        except Exception:
            _close_uinput()   # fall through to CLI rungs below
    # CLI rungs: word-sized chunks, human delays between them.
    chunks = re.findall(r"\S+\s*|\s+", text) or [text]
    pos = 0
    backend = None
    for ci, chunk in enumerate(chunks):
        if ci:
            err = _focus_held("type_text", focus_id)
            if err:
                return (f"ERROR: focus lost mid-type after "
                        f"{pos}/{len(text)} chars; remaining "
                        "text NOT sent.")
            # mean delay of the chunk boundary region
            _sleep(sum(delays[pos:pos + len(chunk)]) or 0.05)
        if backend in (None, "ydotool") and \
                _backend_pref() in ("auto", "ydotool") and \
                _ydotool_ready():
            rc, out, err_s = _run(["ydotool", "type", "--", chunk],
                                  timeout=60)
            if rc == 0:
                backend = "ydotool"
                pos += len(chunk)
                continue
            if _backend_pref() == "ydotool":
                return _fail("type_text (ydotool)", rc, out, err_s)
        if _backend_pref() in ("auto", "xdotool"):
            mean_ms = max(1, round(1000 * (
                sum(delays[pos:pos + len(chunk)]) /
                max(1, len(chunk) - 1)) if len(chunk) > 1 else 30))
            rc, out, err_s = _xdotool(
                ["type", "--clearmodifiers", "--delay", str(mean_ms),
                 "--", chunk], timeout=60)
            if rc == 0:
                backend = "xdotool"
                pos += len(chunk)
                continue
            if rc != 127:
                return _fail("type_text", rc, out, err_s)
        return _no_backend("type_text")
    return (f"⌨️ Typed {len(text)} chars "
            f"(human rhythm, {backend})")


def _is_number(value):
    return _float_in(value, -1e9, 1e9) is not None


def _clipboard_readback():
    """(rc, exact_text). No stripping: readback must compare
    byte-for-byte with what was set (chief fix)."""
    rc, out, _ = _run(["xclip", "-selection", "clipboard",
                       "-t", "UTF8_STRING", "-o"])
    return rc, out


def _paste_text(text, focus_id):
    """Non-ASCII (Urdu, symbols): xdotool type mangles these, so go
    clipboard -> READBACK VERIFY -> focus re-check -> Ctrl+V ->
    restore previous clipboard -> readback verify restore. A
    clipboard that does not read back as the paste text is never
    pasted (it would paste whatever was there before)."""
    rc, old = _clipboard_readback()
    have_old = rc == 0
    rc, out, err_s = _run(["xclip", "-selection", "clipboard",
                           "-t", "UTF8_STRING", "-i"],
                          input_text=text)
    if rc != 0:
        return _absent("xclip (unicode paste)") if rc == 127 else \
            _fail("xclip set (unicode paste)", rc, out, err_s)
    rc_b, back = _clipboard_readback()
    if rc_b != 0 or back != text:
        # Restore the old clipboard, paste NOTHING.
        if have_old:
            _run(["xclip", "-selection", "clipboard",
                  "-t", "UTF8_STRING", "-i"], input_text=old)
        return ("ERROR: unicode paste aborted: clipboard readback "
                f"does not match the paste text (set {len(text)} "
                f"chars, read back {len(back) if rc_b == 0 else 'unreadable'}); "
                "Ctrl+V NOT sent.")
    err = _focus_held("paste", focus_id)
    if err:
        if have_old:
            _run(["xclip", "-selection", "clipboard",
                  "-t", "UTF8_STRING", "-i"], input_text=old)
        return err + " Clipboard restored; Ctrl+V NOT sent."
    pasted, _pb, _perr = _dispatch_key_tap("ctrl+v")
    rc, out, err_s = (0, "", "") if pasted else (1, "", _perr)
    try:
        _sleep(0.15)          # let the app read the selection
    except Exception:
        pass
    restore = old if have_old else ""
    rc_r, _, _ = _run(["xclip", "-selection", "clipboard",
                       "-t", "UTF8_STRING", "-i"], input_text=restore)
    rc_b, back = _clipboard_readback() if rc_r == 0 else (1, "")
    note = "clipboard restored (readback verified)" \
        if rc_r == 0 and rc_b == 0 and back == restore else \
        "clipboard restore UNVERIFIED (paste text may still be on it)"
    if not pasted:
        return (f"ERROR: unicode paste failed at Ctrl+V (exit {rc}): "
                f"{(err_s or out).strip()[:200]}; {note}.")
    return (f"⌨️ Pasted {len(text)} chars via clipboard "
            f"(non-ASCII/Urdu path, readback verified); {note}.")


# --- mouse ------------------------------------------------------------------

def _mouse_move(x, y):
    ok, backend, err = _dispatch_move(x, y)
    if ok:
        return f"🖱️ Mouse at {x},{y} ({backend})"
    return err


def _mouse_pos():
    rc, out, _ = _xdotool(["getmouselocation", "--shell"])
    if rc != 0:
        return None
    m = dict(re.findall(r"(X|Y)=(-?\d+)", out or ""))
    try:
        return int(m["X"]), int(m["Y"])
    except (KeyError, ValueError):
        return None



def _move_human(x, y, steps=None):
    """Bezier + Fitts + jitter + overshoot path to x,y.
    Returns (ok, backend, detail). Unknown start = single move."""
    start = _mouse_pos()
    if start is None:
        ok, backend, err = _dispatch_move(x, y)
        return ok, backend, (err if not ok else
                             "single move; start position unknown")
    if start == (x, y):
        return True, _active_backend() or "none", "already there"
    path = _human_path(start, (x, y), steps=steps)
    backend = ""
    for i, (px, py, delay) in enumerate(path):
        ok, backend, err = _dispatch_move(px, py)
        if not ok:
            return False, backend, err
        if i < len(path) - 1 and delay > 0:
            try:
                _sleep(delay)
            except Exception as e:
                return False, backend, \
                    f"ERROR: mouse move interrupted ({e})"
    return True, backend, f"{len(path)}-step human path"


def _move_smooth(x, y, steps):
    ok, backend, detail = _move_human(x, y, steps=steps)
    if not ok:
        return detail
    return (f"🖱️ Mouse moved smoothly to {x},{y} "
            f"({detail}, {backend})")



def _click(button, target, repeat=1, label="click", proof=""):
    # Bounds proof required (chief fix): raw coords, and clicking
    # at the unverified current pointer position, are refused.
    vals = _coords(target, 2)
    if vals is None:
        return (f"ERROR: {label} refused: target must be 'x,y' "
                "with text='bounds:bx,by,w,h' snapshot proof "
                "(centre == x,y), or use click_name. Clicking at "
                "the current position / guessed coords is refused.")
    err = _proof_error(label, [(vals[0], vals[1])], proof)
    if err:
        return err
    ok, backend, detail = _move_human(*vals)
    if not ok:
        return detail
    where = f" at {vals[0]},{vals[1]} (bounds-proven)"
    for n in range(repeat):
        ok, backend, err = _dispatch_button(button, True)
        if not ok:
            _dispatch_button(button, False)
            return err
        try:
            _sleep(_click_dwell())          # human press dwell
        except Exception:
            pass
        ok, backend, err = _dispatch_button(button, False)
        if not ok:
            return err
        if n < repeat - 1:
            try:
                _sleep(_rng.uniform(0.09, 0.16))
            except Exception:
                pass
    return f"🖱️ {label}{where} ({backend})"



def _mouse_button(verb, target, text):
    """verb: mousedown | mouseup. mousedown needs coords + bounds
    proof (text='left|bounds:bx,by,w,h') and registers an
    auto-release hold. mouseup is a release: never blocked by
    proof/focus, unregisters on success."""
    raw = str(text or "").strip()
    name, _, proof = raw.partition("|")
    name = name.strip().lower() or "left"
    button = _BUTTONS.get(name)
    if button is None:
        return _bad("mouse button (left/middle/right)", text)
    if verb == "mousedown":
        vals = _coords(target, 2)
        if vals is None:
            return ("ERROR: mouse_down refused: target must be "
                    "'x,y' with text='left|bounds:bx,by,w,h' "
                    "snapshot proof (centre == x,y).")
        err = _proof_error("mouse_down", [(vals[0], vals[1])], proof)
        if err:
            return err
        ok, _backend, detail = _move_human(*vals)
        if not ok:
            return detail
    ok, backend, err = _dispatch_button(button, verb == "mousedown")
    if not ok:
        return err
    if verb == "mousedown":
        _register_hold("mouse", button)
        return (f"🖱️ mousedown {name} ({backend}, auto-release in "
                f"{_HOLD_AUTO_RELEASE:g}s if no mouse_up)")
    _unregister_hold("mouse", button)
    return f"🖱️ {verb} {name} ({backend})"



def _drag(target, text):
    vals = _coords(target, 4)
    if vals is None:
        return _bad(f"drag coordinates 'x1,y1,x2,y2' (+/-{_COORD_MAX})",
                    target)
    x1, y1, x2, y2 = vals
    if (x1, y1) == (x2, y2):
        return _bad("drag coordinates (start == end)", target)
    raw_text = str(text or "").strip()
    steps_part, sep, proof = raw_text.partition("|")
    if not sep:
        steps_part, proof = "", raw_text
    steps = _steps(steps_part)
    if steps is None:
        return _bad(f"drag steps (1-{_STEPS_CAP})", text)
    err = _proof_error("drag", [(x1, y1), (x2, y2)], proof)
    if err:
        return err
    ok, backend, detail = _move_human(x1, y1)
    if not ok:
        return detail
    ok, backend, err = _dispatch_button(1, True)
    if not ok:
        _dispatch_button(1, False)   # never leave half-pressed
        return err
    _register_hold("mouse", 1)
    failure = ""
    try:
        _sleep(_rng.uniform(0.15, 0.30))   # grab registration
        path = _human_path((x1, y1), (x2, y2), steps=steps)
        for i, (px, py, delay) in enumerate(path):
            ok, backend, err = _dispatch_move(px, py)
            if not ok:
                failure = f"move step {i + 1}/{steps} failed: {err}"
                break
            if i < len(path) - 1 and delay > 0:
                _sleep(delay)
        if not failure:
            _sleep(_rng.uniform(0.15, 0.30))   # settle pre-drop
    except Exception as e:
        failure = f"interrupted ({e})"
    finally:
        ok2, _b2, err2 = _dispatch_button(1, False)
    if ok2:
        _unregister_hold("mouse", 1)
    if failure:
        return (f"ERROR: drag ({x1},{y1})->({x2},{y2}) {failure}; "
                "button released.")
    if not ok2:
        return (f"ERROR: drag reached ({x2},{y2}) but mouseup failed: "
                f"{err2[:200]}. Click once to release if stuck.")
    return (f"🖱️ Dragged ({x1},{y1})->({x2},{y2}) human path "
            f"{steps} steps ({backend}). Verify the drop landed.")


def _scroll(target, proof=""):
    t = str(target or "").strip().lower()
    m = re.fullmatch(
        r"(up|down|left|right)(?::(\d{1,3}))?"
        r"(?:@(-?\d{1,5}),(-?\d{1,5}))?",
        t)
    if not m:
        return _bad("scroll target 'direction[:amount][@x,y]' "
                    "(e.g. down:5@500,300)", target)
    direction = m.group(1)
    amount = int(m.group(2)) if m.group(2) else 5
    if not 1 <= amount <= 50:
        return _bad("scroll amount (1-50)", amount)
    # Focus abort (chief fix): unverifiable/changed focus means
    # the wheel would scroll an unknown window.
    focus_id, err = _verify_focus("scroll")
    if err:
        return err
    where = ""
    if m.group(3) is not None:
        x, y = int(m.group(3)), int(m.group(4))
        if abs(x) > _COORD_MAX or abs(y) > _COORD_MAX:
            return _bad(f"scroll coordinates (+/-{_COORD_MAX})", target)
        err = _proof_error("scroll", [(x, y)], proof)
        if err:
            return err
        ok, _b, detail = _move_human(x, y)
        if not ok:
            return detail
        err = _focus_held("scroll", focus_id)
        if err:
            return err
        where = f" at {x},{y} (bounds-proven)"
    backend = ""
    for i, delay in enumerate(_scroll_inertia_delays(amount)):
        ok, backend, err = _dispatch_wheel(direction)
        if not ok:
            return err
        if i < amount - 1:
            try:
                _sleep(delay)
            except Exception as e:
                return (f"ERROR: scroll interrupted after "
                        f"{i + 1}/{amount} notches ({e})")
    return f"🖱️ Scrolled {direction} x{amount}{where} ({backend})"



def _hover(target, text):
    vals = _coords(target, 2)
    if vals is None:
        return _bad(f"hover coordinates 'x,y' (+/-{_COORD_MAX})", target)
    secs = 1.0 if str(text or "").strip() == "" \
        else _float_in(text, 0, 3600)
    if secs is None:
        return _bad("hover seconds", text)
    secs = min(secs, _HOVER_CAP)
    ok, backend, detail = _move_human(*vals)
    if not ok:
        return detail
    try:
        _sleep(secs)
    except Exception as e:
        return f"ERROR: hover at {vals[0]},{vals[1]} interrupted ({e})"
    return f"🖱️ Hovered at {vals[0]},{vals[1]} for {secs:g}s ({backend})"


# --- AT-SPI click_name (ladder rung 1) ---------------------------------------
def _click_name(name):
    name = str(name or "").strip()
    if not name or len(name) > 200:
        return _bad("click_name element name", name)
    x11 = _load_x11_hands()
    fn = getattr(x11, "click_by_name", None) if x11 else None
    if not callable(fn):
        return ("ERROR: AT-SPI click_name unavailable "
                "(hands.x11_hands not importable). "
                "Run ./scripts/install-x11-hands.sh")
    try:
        return str(fn(name))
    except Exception as e:
        return f"ERROR: click_name {name!r} failed: {e}"


# --- windows ------------------------------------------------------------------
def _active_id():
    rc, out, _ = _xdotool(["getactivewindow"])
    if rc != 0:
        return None
    try:
        return int(out.strip().split()[0], 0)
    except (ValueError, IndexError):
        return None


def _active_window():
    rc, out, err_s = _xdotool(["getactivewindow"])
    if rc != 0:
        return _fail("active_window (xdotool)", rc, out, err_s,
                     read_only=True)
    wid = out.strip().split()[0] if out.strip() else "?"
    rc, name, _ = _xdotool(["getactivewindow", "getwindowname"])
    title = name.strip() if rc == 0 else ""
    return f"🪟 Active window: {wid}" + (f" {title}" if title else "")


def _focus_window(target):
    t = str(target or "").strip()
    if not t:
        return _bad("focus_window target (exact title or id)", target)
    if re.fullmatch(r"0x[0-9a-fA-F]+|\d+", t):
        want = int(t, 0)
        rc, out, err_s = _xdotool(
            ["windowactivate", str(want)])
        if rc != 0:
            return _no_backend("focus_window") if rc == 127 else \
                _fail("focus_window", rc, out, err_s)
        if _active_id() != want:
            return (f"ERROR: focus not verified for window {t} "
                    f"(active: {_active_window()}); not claiming "
                    "focused.")
        return f"🪟 Focused window {t} (verified active id)"
    rc, out, err_s = _run(["wmctrl", "-l"])
    if rc != 0:
        return _no_backend("focus_window (wmctrl)") if rc == 127 else \
            _fail("focus_window (wmctrl -l)", rc, out, err_s)
    wins = []
    for line in out.splitlines():
        m = re.match(r"(0x[0-9a-fA-F]+)\s+-?\d+\s+\S+\s+(.*)", line)
        if m:
            wins.append((m.group(1), m.group(2)))
    exact = [(i, title) for i, title in wins
             if title.casefold() == t.casefold()]
    if not exact:
        titles = ", ".join(title for _, title in wins[:8]) or "none"
        return (f"ERROR: no window with exact title {t!r} "
                f"(open: {titles}). Exact title required — "
                "substring focus is never guessed.")
    if len(exact) > 1:
        return (f"ERROR: {len(exact)} windows share exact title "
                f"{t!r}; focus by window id instead.")
    wid, title = exact[0]
    # Multi-method focus + multi-reader verify (window_map logic
    # via this module's runner so mocks/live agree).
    for cmd in (["wmctrl", "-i", "-a", wid],
                ["xdotool", "windowactivate", wid],
                ["xdotool", "windowfocus", wid],
                ["xdotool", "windowraise", wid],
                ["wmctrl", "-i", "-a", wid]):
        _run(cmd)
        if _active_id() == int(wid, 16):
            return f"🪟 Focused: {title} (verified active id {wid})"
    return (f"ERROR: focus not verified for {title!r} target {wid} "
            f"(active: {_active_window()}); not claiming focused.")


# --- sequence -------------------------------------------------------------------
def _validate_step(step):
    """(normalized_step|None, error). ALL steps are validated before
    ANY runs, so a bad/secret/dangerous step late in the list can
    never leave a half-executed sequence behind it."""
    if not isinstance(step, dict):
        return None, _bad("sequence step (object)", step)
    do = str(step.get("do") or "").strip().lower()
    allow = bool(step.get("allow_focus_change"))
    if do == "key":
        combo = step.get("combo") or step.get("text") or ""
        norm, err = _combo_or_error(combo)
        if err:
            return None, err
        return {"do": do, "combo": norm, "allow": allow}, ""
    if do == "type":
        text = str(step.get("text") or "")
        if not text or len(text) > _TEXT_CAP:
            return None, _bad("sequence type text", text[:40])
        if "\t" in text:
            return None, ("ERROR: sequence type text contains a "
                          "tab (focus traversal); refused.")
        err = _secret_error(text, step.get("target") or
                            step.get("name") or "")
        if err:
            return None, err
        return {"do": do, "text": text, "allow": allow}, ""
    if do == "click_name":
        name = str(step.get("name") or step.get("target") or "").strip()
        if not name:
            return None, _bad("sequence click_name name", name)
        return {"do": do, "name": name, "allow": allow}, ""
    if do == "wait":
        secs = _float_in(step.get("seconds", step.get("text",
                         step.get("target", ""))), 0, 3600)
        if secs is None:
            return None, _bad("sequence wait seconds", step)
        return {"do": do, "seconds": min(secs, _HOLD_CAP),
                "allow": allow}, ""
    if do == "move":
        target = step.get("target")
        if target is None and "x" in step and "y" in step:
            target = f"{step['x']},{step['y']}"
        vals = _coords(target, 2)
        if vals is None:
            return None, _bad("sequence move 'x,y'", target)
        return {"do": do, "x": vals[0], "y": vals[1],
                "allow": allow}, ""
    return None, _bad("sequence step do (key/type/click_name/wait/move)",
                      do)


def _sequence(text):
    try:
        raw = json.loads(str(text or ""))
    except (ValueError, TypeError):
        return "ERROR: sequence text is not valid JSON (nothing run)."
    if not isinstance(raw, list) or not raw:
        return _bad("sequence (non-empty JSON list of steps)", text)
    if len(raw) > _SEQ_CAP:
        return f"ERROR: sequence too long ({len(raw)} > {_SEQ_CAP} steps)."
    steps = []
    for i, step in enumerate(raw, 1):
        norm, err = _validate_step(step)
        if err:
            return f"ERROR: sequence step {i} invalid, nothing run. {err}"
        steps.append(norm)
    baseline = _active_id()
    if baseline is None:
        return ("ERROR: sequence aborted before step 1: cannot read "
                "the active window (xdotool getactivewindow) to "
                "verify focus. Nothing run.")
    done = []
    for i, step in enumerate(steps, 1):
        current = _active_id()
        if current != baseline:
            if not step["allow"]:
                return (f"ERROR: sequence aborted at step {i}/"
                        f"{len(steps)}: focus changed (active window "
                        f"{baseline} -> {current}); remaining steps "
                        f"NOT run. Completed: {', '.join(done) or 'none'}.")
            baseline = current
        do = step["do"]
        if do == "key":
            r = _key_event("key", step["combo"],
                           verified_id=baseline)
        elif do == "type":
            r = _type_text(step["text"], "", verified_id=baseline)
        elif do == "click_name":
            r = _click_name(step["name"])
        elif do == "wait":
            try:
                _sleep(step["seconds"])
                r = f"waited {step['seconds']:g}s"
            except Exception as e:
                r = f"ERROR: wait interrupted ({e})"
        else:  # move (human path)
            ok, _b, detail = _move_human(step["x"], step["y"])
            r = detail if not ok else \
                f"🖱️ Mouse at {step['x']},{step['y']}"
        if r.startswith(("ERROR", "SKIP")):
            return (f"ERROR: sequence failed at step {i}/"
                    f"{len(steps)} ({do}): {r} Completed: "
                    f"{', '.join(done) or 'none'}.")
        done.append(do)
        # A step may legitimately change focus (click_name opening
        # a dialog); only an UNEXPECTED change before the next step
        # aborts, and that next step can opt in with allow flag.
        if step["allow"]:
            baseline = _active_id()
    return (f"⌨️ Sequence complete: {len(steps)} steps "
            f"({', '.join(done)}), focus verified before each step.")


# --- rate limit / anti-loop ------------------------------------------------------
def _guard(signature):
    """'' to proceed, ERROR string to refuse. Rate limit delays via
    _sleep; anti-loop refuses. Read-only actions never reach here."""
    global _last_action_at
    now = _now()
    with _lock:
        _recent[:] = [(s, t) for s, t in _recent
                      if now - t < _LOOP_WINDOW]
        same = sum(1 for s, _ in _recent if s == signature)
        if same >= _LOOP_CAP:
            return (f"ERROR: anti-loop: same input action repeated "
                    f"{same} times in {_LOOP_WINDOW:g}s; refused. "
                    "Change the action or wait.")
        _recent.append((signature, now))
        wait = _MIN_INTERVAL - (now - _last_action_at)
        if wait > 0:
            _last_action_at = now + wait
        else:
            _last_action_at = now
            wait = 0.0
    if wait > 0:
        try:
            _sleep(wait)
        except Exception:
            pass
    return ""


# --- entry point -------------------------------------------------------------------
def action(action, target="", text="") -> str:
    a = str(action or "").strip().lower()
    target = "" if target is None else str(target)
    text = "" if text is None else str(text)
    if a not in ACTIONS:
        return (f"ERROR: unknown input action {action!r}. "
                f"Actions: {', '.join(ACTIONS)}")
    if a not in READ_ONLY:
        err = _guard((a, target, text))
        if err:
            return err
    if a == "backend_status":
        return _backend_status()
    if a == "active_window":
        return _active_window()
    if a == "mouse_position":
        pos = _mouse_pos()
        if pos is None:
            return ("SKIP: mouse position unreadable "
                    "(xdotool getmouselocation). " + _INSTALL_HINT)
        return f"🖱️ Mouse position: {pos[0]},{pos[1]}"
    if a in ("key_combo", "key_down", "key_up"):
        verb = {"key_combo": "key", "key_down": "keydown",
                "key_up": "keyup"}[a]
        return _key_event(verb, text or target)
    if a == "key_hold":
        return _key_hold(text, target)
    if a == "type_text":
        return _type_text(text, target)
    if a == "mouse_move":
        vals = _coords(target, 2)
        return _mouse_move(*vals) if vals else \
            _bad(f"mouse_move coordinates 'x,y' (+/-{_COORD_MAX})", target)
    if a == "mouse_move_smooth":
        vals = _coords(target, 2)
        if vals is None:
            return _bad(f"mouse_move_smooth 'x,y' (+/-{_COORD_MAX})",
                        target)
        steps = _steps(text)
        if steps is None:
            return _bad(f"mouse_move_smooth steps (1-{_STEPS_CAP})", text)
        return _move_smooth(vals[0], vals[1], steps)
    if a == "click":
        return _click(1, target, label="Clicked", proof=text)
    if a == "double_click":
        return _click(1, target, repeat=2, label="Double clicked",
                      proof=text)
    if a == "right_click":
        return _click(3, target, label="Right clicked", proof=text)
    if a == "middle_click":
        return _click(2, target, label="Middle clicked", proof=text)
    if a == "mouse_down":
        return _mouse_button("mousedown", target, text)
    if a == "mouse_up":
        return _mouse_button("mouseup", target, text)
    if a == "drag":
        return _drag(target, text)
    if a == "scroll":
        # target=spec, text=bounds proof for @x,y specs
        return _scroll(target, proof=text) if target else _scroll(text)
    if a == "hover":
        return _hover(target, text)
    if a == "click_name":
        return _click_name(target or text)
    if a == "sequence":
        return _sequence(text or target)
    if a in ("click_current_position", "dialog_enter",
             "window_process_map"):
        x11 = _load_x11_hands()
        if x11 is None:
            return "ERROR: x11_hands unavailable for " + a
        if a == "click_current_position":
            btn = _BUTTONS.get((target or text or "left").strip().lower(), 1)
            return str(x11.click_current_position(btn))
        if a == "dialog_enter":
            return str(x11.dialog_enter())
        return str(x11.window_process_map())
    if a == "focus_window":
        return _focus_window(target or text)
    return f"ERROR: unhandled input action {a!r}"  # unreachable
