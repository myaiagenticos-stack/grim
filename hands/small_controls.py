"""Grim small controls 🖱️⌨️ The long tail of desktop actions, text-only.

One entry point: action(action, target="", text="") -> str.
Covers drag-drop, window tiling/workspace/monitor moves, clipboard
history, text-edit keys, find/replace, macros, triggers, file
watches, notifications (best effort), region/window screenshots,
magnifier, keyboard layout, Caps/Num lock state and GNOME mouse /
idle / lock timers.

Contract (same spirit as system_api / system_hands):
- READ_ONLY actions never (intentionally) mutate the desktop;
  trigger_check / file_watch_check are checks: they only report
  (file_watch_check refreshes its own snapshot and may notify-send
  about new files; trigger_check never executes the stored "do").
- CONFIRM_ACTIONS must be confirmed by the caller (Grim's single
  permission gate) first -- needs_confirm(action) says which.
  Only macro_replay: it replays arbitrary stored desktop actions.
  Window ops and storage adds/deletes are not confirm-gated here.
- Get-or-set actions (mouse_speed, double_click_time, idle_timer,
  lock_timer, keyboard_layout, magnifier_toggle): empty target/text
  (or target="get"/"list") reads; a value writes and is verified by
  read-back where the tool allows it. They are therefore in neither
  READ_ONLY nor CONFIRM_ACTIONS.
- Absent tool/service is graceful: read -> "SKIP: ... not
  available ...", write -> "ERROR: ... not available ...".
  Never a fake success; unverifiable results say so.
- Every command is an argv list, no shell. Coordinates, names,
  numbers and paths are validated BEFORE any command runs;
  injection is rejected with nothing executed.
- State lives under ~/.local/share/grim/ (clipboard-history.json,
  macros.json, triggers.json, file-watches.json), written
  atomically with 0600 permissions in a 0700 directory.
- _runner(cmd, timeout) -> (rc, out, err) is module-level and
  patchable for tests; the default is subprocess, list-only,
  timeout, DISPLAY env. Paths resolve via Path.home() per call,
  so tests can point HOME at a temp dir.

Argument conventions:
- drag_drop            target="x1,y1,x2,y2",
                       text="bounds:bx,by,w,h;bounds:bx,by,w,h"
                       explicit snapshot bounds proof, centres ==
                       endpoints, size capped; raw/guessed coords
                       refused (chief fix)
- window_move_workspace target="2" (1-based workspace)
- window_move_monitor  target="next"|"prev"|"2" (1-based, default next)
- window_always_on_top target="on"|"off"|"toggle" (default toggle)
- clipboard_remember   text=<text to remember> (newest first, cap 20)
- clipboard_paste_nth  target="1" (1 = most recent); focus
                       verified + clipboard readback verified
                       before Ctrl+V; tab-containing entries refused
- find_replace         text="find|replace" (best effort, see handler);
                       focus verified, tabs refused
- macro_record_start   target=<name>; then every successful
                       non-macro action() call is collected until
                       macro_record_stop. macro_add_step (only while
                       recording) adds one explicit step:
                       text='{"action": "...", "target": "...",
                              "text": "..."}'
- macro_replay/delete  target=<name>
- trigger_add          text="when|do"; when is one of
                       battery_below:N, battery_above:N,
                       time:HH:MM, app_open:NAME, app_closed:NAME.
                       trigger_check reports fired triggers and
                       their "do" text; it does NOT execute them.
                       Optional target="HH:MM" checks that time
                       instead of now (manual/test override).
- trigger_delete       target=<1-based index from trigger_list>
- file_watch_add/delete target=<directory>; check reports new files
- notifications_clear  target=<notification id> (no clear-all API)
- screenshot_region    target="x,y,w,h", text=optional filename.png
- screenshot_window    target=optional filename.png
                       (saved under ~/Pictures)
- keyboard_layout      target=""|"list"|"next"|"us"|"pk+urdu"
- mouse_speed          text/target="-1".."1" or empty to read
- double_click_time    text/target=milliseconds or empty to read
- idle_timer           text/target=seconds (0=never) or empty
- lock_timer           text/target=seconds or empty
"""
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

ACTIONS = (
    "drag_drop",
    "window_tile_left", "window_tile_right", "window_maximize",
    "window_minimize", "window_always_on_top",
    "window_move_workspace", "window_move_monitor",
    "clipboard_history", "clipboard_remember", "clipboard_paste_nth",
    "text_select_all", "text_copy", "text_cut", "text_paste",
    "text_undo", "text_redo", "text_save", "text_save_as",
    "window_close_alt_f4", "find_replace",
    "macro_record_start", "macro_record_stop", "macro_add_step",
    "macro_list", "macro_replay", "macro_delete",
    "trigger_add", "trigger_list", "trigger_delete", "trigger_check",
    "file_watch_add", "file_watch_list", "file_watch_check",
    "file_watch_delete",
    "notifications_list", "notifications_clear",
    "screenshot_region", "screenshot_window",
    "magnifier_toggle", "keyboard_layout", "lock_state",
    "mouse_speed", "double_click_time", "idle_timer", "lock_timer",
)

READ_ONLY = frozenset({
    "clipboard_history", "macro_list", "trigger_list",
    "trigger_check", "file_watch_list", "file_watch_check",
    "notifications_list", "lock_state",
})

# Caller must confirm (Grim gate) before running these.
# window_close_alt_f4 can surface a Don't Save dialog / discard
# work, so it is confirm-gated like input_hands alt+F4.
CONFIRM_ACTIONS = frozenset({"macro_replay", "window_close_alt_f4"})

_MAX_LEN = 1200
_MAX_ITEMS = 20
_CLIP_CAP = 20
_MACRO_STEP_CAP = 100
_COORD_MAX = 16384
_BOUNDS_MAX_W = 1600        # drag-proof bounds cap (parity x11/input)
_BOUNDS_MAX_H = 1200
_lock = threading.Lock()
_recording = None   # {"name": str, "steps": [step, ...]} or None
_replaying = False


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


def _run(cmd, timeout=3):
    timeout=min(float(timeout or 3),3.0)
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
    r"no such object path|not supported|no such schema|"
    r"unable to connect to server|is the server running|"
    r"can't open display|cannot open display",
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


_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.\-]{0,63}")
_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,80}\.png")


def _name(target):
    t = str(target or "").strip()
    return t if _NAME.fullmatch(t) and ".." not in t else None


def _int_in(target, lo, hi):
    t = str(target or "").strip()
    if not re.fullmatch(r"-?\d{1,9}", t):
        return None
    v = int(t)
    return v if lo <= v <= hi else None


def _coords(target, count):
    """'x1, y1, x2, y2' -> [ints] each -_COORD_MAX.._COORD_MAX
    (negative = monitor left of/above primary), else None."""
    t = str(target or "").strip()
    if not re.fullmatch(r"-?\d{1,5}(?:\s*,\s*-?\d{1,5}){%d}"
                        % (count - 1), t):
        return None
    vals = [int(p) for p in t.split(",")]
    return vals if all(abs(v) <= _COORD_MAX for v in vals) else None


# --- bounds proof / focus verify (chief fix, parity input_hands) -------
_BOUNDS_PROOF_RE = re.compile(
    r"(?:snapshot\s+@e\d+\s+)?bounds:(-?\d+),(-?\d+),(\d+),(\d+)"
    r"(?:;bounds:(-?\d+),(-?\d+),(\d+),(\d+))?")

def _bounds_proof_centres(proof, count):
    """[centre, ...] from exact bounds proof text, or None.
    Size capped; negative origin = left/top monitor."""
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

def _active_id():
    rc, out, _ = _run(["xdotool", "getactivewindow"])
    if rc != 0:
        return None
    try:
        return int(out.strip().split()[0], 0)
    except (ValueError, IndexError):
        return None

def _verify_focus(label):
    """(active_id|None, error): focus must be readable before
    key/paste/find-replace input is sent. xdotool ABSENT (127)
    returns -1: downstream absent handling reports honestly and
    nothing is sent."""
    rc, out, _ = _run(["xdotool", "getactivewindow"])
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


# --- JSON state under ~/.local/share/grim (0600, atomic) ---------------
def _data_dir():
    return Path.home() / ".local" / "share" / "grim"


def _load_json(filename, default):
    path = _data_dir() / filename
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (ValueError, OSError):
        # Corrupt/unreadable: keep a copy aside, start clean rather
        # than crash or silently overwrite the only copy.
        try:
            path.replace(path.with_name(
                f"{filename}.corrupt-{int(time.time())}"))
        except OSError:
            pass
        return default
    return data if isinstance(data, type(default)) else default


def _save_json(filename, data):
    """Atomic write, 0600 file in a 0700 dir. Returns error str/None."""
    try:
        d = _data_dir()
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        tmp = d / f".{filename}.tmp-{os.getpid()}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, json.dumps(data, ensure_ascii=False,
                                    indent=1).encode("utf-8"))
        finally:
            os.close(fd)
        os.replace(tmp, d / filename)
        os.chmod(d / filename, 0o600)
    except OSError as e:
        return f"ERROR: could not save {filename}: {e}"
    return None


# --- drag & drop -------------------------------------------------------
def _drag_drop(target, proof=""):
    vals = _coords(target, 4)
    if vals is None:
        return _bad("drag_drop coordinates 'x1,y1,x2,y2'", target)
    x1, y1, x2, y2 = vals
    if (x1, y1) == (x2, y2):
        return _bad("drag_drop coordinates (start == end)", target)
    centres = _bounds_proof_centres(proof, 2)
    if centres != [(x1, y1), (x2, y2)]:
        return (f"ERROR: drag_drop refused: raw coordinates "
                f"({x1},{y1})->({x2},{y2}) without explicit "
                "snapshot bounds proof. Pass "
                "text='bounds:bx,by,w,h;bounds:bx,by,w,h' with "
                "centres == endpoints, from a desktop_snapshot. "
                "Never guess coordinates.")
    mx, my = (x1 + x2) // 2, (y1 + y2) // 2
    # uinput PRIMARY virtual mouse (input_hands ladder), no xdotool
    # sync chain (popup timeouts). Midpoint motion starts drags.
    try:
        from hands import input_hands as _ih
    except Exception:
        import input_hands as _ih
    backend = ""
    for fn, args in ((_ih._dispatch_move,(x1,y1)),
                     (_ih._dispatch_button,(1,True)),
                     (_ih._dispatch_move,(mx,my)),
                     (_ih._dispatch_move,(x2,y2)),
                     (_ih._dispatch_button,(1,False))):
        ok, backend, err = fn(*args)
        if not ok:
            _ih._dispatch_button(1, False)
            cmd = ["xdotool", "mousemove", str(x1), str(y1),
                   "mousedown", "1", "sleep", "0.25", "mousemove",
                   str(mx), str(my), "sleep", "0.15", "mousemove",
                   str(x2), str(y2), "sleep", "0.25", "mouseup", "1"]
            rc, out, err2 = _run(cmd, timeout=3)
            if rc != 0:
                return _fail("drag_drop", rc, out, err2, read_only=False)
            backend = "xdotool (uinput unavailable)"
            break
    return (f"🖱️ Dragged from ({x1},{y1}) to ({x2},{y2}) via "
            f"{backend}. Verify the drop landed where intended.")


# --- window ops (wmctrl / xdotool, active window) ----------------------
def _wmctrl(*args, label="window op"):
    rc, out, err = _run(["wmctrl", "-r", ":ACTIVE:", *args])
    if rc != 0:
        return _fail(f"{label} (wmctrl)", rc, out, err, read_only=False)
    return None


def _tile(side):
    rc, out, err = _run(["xdotool", "getdisplaygeometry"])
    m = re.fullmatch(r"\s*(\d{3,5})\s+(\d{3,5})\s*", out or "")
    if rc != 0 or not m:
        if rc != 0:
            return _fail("display geometry (xdotool)", rc, out, err,
                         read_only=False)
        return f"ERROR: could not parse display geometry {out!r}"
    w, h = int(m.group(1)), int(m.group(2))
    half = w // 2
    x = 0 if side == "left" else w - half
    err_s = _wmctrl("-b", "remove,maximized_vert,maximized_horz",
                    label=f"tile {side} (unmaximize)")
    if err_s:
        return err_s
    err_s = _wmctrl("-e", f"0,{x},0,{half},{h}", label=f"tile {side}")
    if err_s:
        return err_s
    return (f"🪟 Active window tiled {side} "
            f"({half}x{h} at x={x}; full display height, "
            "panel may overlap).")


def _window_op(a, target):
    if a == "window_tile_left":
        return _tile("left")
    if a == "window_tile_right":
        return _tile("right")
    if a == "window_maximize":
        return _wmctrl("-b", "add,maximized_vert,maximized_horz",
                       label="maximize") or "🪟 Active window maximized."
    if a == "window_minimize":
        rc, out, err = _run(["xdotool", "getactivewindow",
                             "windowminimize"])
        if rc != 0:
            return _fail("minimize (xdotool)", rc, out, err,
                         read_only=False)
        return "🪟 Active window minimized."
    if a == "window_always_on_top":
        mode = str(target or "").strip().lower() or "toggle"
        if mode not in ("on", "off", "toggle"):
            return _bad("always_on_top mode (on/off/toggle)", target)
        verb = {"on": "add", "off": "remove", "toggle": "toggle"}[mode]
        return _wmctrl("-b", f"{verb},above",
                       label="always on top") or \
            f"🪟 Active window always-on-top: {mode}."
    if a == "window_move_workspace":
        n = _int_in(target, 1, 20)
        if n is None:
            return _bad("workspace number (1-20)", target)
        # wmctrl -t is 0-based; the user-facing number is 1-based.
        return _wmctrl("-t", str(n - 1),
                       label="move to workspace") or \
            f"🪟 Active window moved to workspace {n}."
    if a == "window_move_monitor":
        return _move_monitor(target)
    return _bad("window action", a)


def _move_monitor(target):
    mode = str(target or "").strip().lower() or "next"
    if mode not in ("next", "prev", "previous") \
            and _int_in(mode, 1, 16) is None:
        return _bad("monitor (next/prev/1-16)", target)
    rc, out, err = _run(["xrandr", "--listmonitors"])
    if rc != 0:
        return _fail("monitor list (xrandr)", rc, out, err,
                     read_only=False)
    monitors = []
    for line in out.splitlines():
        m = re.match(r"\s*(\d+):\s+\S+\s+(\d+)/\d+x(\d+)/\d+"
                     r"\+(-?\d+)\+(-?\d+)", line)
        if m:
            monitors.append({"idx": int(m.group(1)),
                             "w": int(m.group(2)), "h": int(m.group(3)),
                             "x": int(m.group(4)), "y": int(m.group(5))})
    if not monitors:
        return "ERROR: xrandr reported no monitors"
    if len(monitors) == 1:
        return "🖥️ Only one monitor connected; nothing to move to."
    rc, out, err = _run(["xdotool", "getactivewindow",
                         "getwindowgeometry", "--shell"])
    geo = dict(re.findall(r"(X|Y|WIDTH|HEIGHT)=(-?\d+)", out or ""))
    if rc != 0 or len(geo) < 4:
        if rc != 0:
            return _fail("active window geometry (xdotool)", rc, out,
                         err, read_only=False)
        return f"ERROR: could not parse window geometry {out!r}"
    wx, wy = int(geo["X"]), int(geo["Y"])
    ww, wh = int(geo["WIDTH"]), int(geo["HEIGHT"])
    cx, cy = wx + ww // 2, wy + wh // 2
    cur = next((i for i, mon in enumerate(monitors)
                if mon["x"] <= cx < mon["x"] + mon["w"]
                and mon["y"] <= cy < mon["y"] + mon["h"]), 0)
    if mode == "next":
        dest_i = (cur + 1) % len(monitors)
    elif mode in ("prev", "previous"):
        dest_i = (cur - 1) % len(monitors)
    else:
        dest_i = int(mode) - 1
        if dest_i >= len(monitors):
            return (f"ERROR: monitor {mode} does not exist "
                    f"({len(monitors)} connected)")
    src, dst = monitors[cur], monitors[dest_i]
    nx = dst["x"] + min(max(wx - src["x"], 0), max(dst["w"] - ww, 0))
    ny = dst["y"] + min(max(wy - src["y"], 0), max(dst["h"] - wh, 0))
    err_s = _wmctrl("-e", f"0,{nx},{ny},-1,-1",
                    label="move to monitor")
    if err_s:
        return err_s
    return (f"🖥️ Active window moved to monitor {dest_i + 1} "
            f"at ({nx},{ny}).")


# --- clipboard history ---------------------------------------------------
def _clipboard():
    data = _load_json("clipboard-history.json", [])
    return [str(x) for x in data if isinstance(x, str)][:_CLIP_CAP]


def _clipboard_history():
    items = _clipboard()
    if not items:
        return "📋 Clipboard history: empty (nothing remembered yet)."
    lines = [f"{i}. {_cap(x.replace(chr(10), ' ⏎ '), 100)}"
             for i, x in enumerate(items, 1)]
    return _cap(f"📋 Clipboard history ({len(items)}, newest first):\n"
                + _items(lines))


def _clipboard_remember(text):
    body = str(text or "")
    if not body.strip():
        return "ERROR: clipboard_remember needs text to remember"
    items = [x for x in _clipboard() if x != body]
    items.insert(0, body)
    err_s = _save_json("clipboard-history.json", items[:_CLIP_CAP])
    if err_s:
        return err_s
    return (f"📋 Remembered in clipboard history "
            f"({min(len(items), _CLIP_CAP)}/{_CLIP_CAP} entries): "
            f"{_cap(body, 100)}")


def _clipboard_paste_nth(target):
    n = _int_in(target, 1, _CLIP_CAP)
    if n is None:
        return _bad(f"clipboard index (1-{_CLIP_CAP})", target)
    items = _clipboard()
    if n > len(items):
        return (f"ERROR: clipboard history has {len(items)} "
                f"entr{'y' if len(items) == 1 else 'ies'}; "
                f"no entry {n}")
    body = items[n - 1]
    if "\t" in body:
        return ("ERROR: clipboard_paste_nth refused: entry "
                "contains a tab (focus traversal risk).")
    # _runner has no stdin, so hand xclip a 0600 temp file (xclip
    # reads files named on its argv, then forks to own the
    # selection), paste with Ctrl+V, then remove the temp file.
    d = _data_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        tmp = d / f".clipboard-paste-{os.getpid()}.txt"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, body.encode("utf-8"))
        finally:
            os.close(fd)
    except OSError as e:
        return f"ERROR: could not stage clipboard text: {e}"
    try:
        rc, out, err = _run(["xclip", "-selection", "clipboard",
                             "-i", str(tmp)])
        if rc != 0:
            return _fail("clipboard set (xclip)", rc, out, err,
                         read_only=False)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    # Readback verify (chief fix): never Ctrl+V a clipboard that
    # does not read back as exactly this entry.
    rc, back, err = _run(["xclip", "-selection", "clipboard",
                          "-t", "UTF8_STRING", "-o"])
    if rc != 0 or back != body:
        return ("ERROR: clipboard_paste_nth aborted: clipboard "
                "readback does not match the entry "
                f"(entry {len(body)} chars, read back "
                f"{len(back) if rc == 0 else 'unreadable'}); "
                "Ctrl+V NOT sent.")
    focus_id, err_s = _verify_focus("clipboard_paste_nth")
    if err_s:
        return err_s
    rc, out, err = _run(["xdotool", "key", "--clearmodifiers",
                         "ctrl+v"])
    if rc != 0:
        return _fail("paste key (xdotool)", rc, out, err,
                     read_only=False)
    return (f"📋 Pasted clipboard entry {n}: {_cap(body, 100)} "
            "(readback verified; now also the current clipboard).")


# --- text-edit keys / find-replace ---------------------------------------
_TEXT_KEYS = {
    "text_select_all": ("ctrl+a", "Selected all text (Ctrl+A)."),
    "text_copy": ("ctrl+c", "Copied selection (Ctrl+C)."),
    "text_cut": ("ctrl+x", "Cut selection (Ctrl+X)."),
    "text_paste": ("ctrl+v", "Pasted (Ctrl+V)."),
    "text_undo": ("ctrl+z", "Undo sent (Ctrl+Z)."),
    "text_redo": ("ctrl+shift+z", "Redo sent (Ctrl+Shift+Z)."),
    # Save shortcuts are sent, not proof of saving: a Save-As
    # dialog may appear instead. Wording must never claim saved;
    # x11_hands.save_document is the verified ladder.
    "text_save": ("ctrl+s",
                  "Save shortcut sent (Ctrl+S) -- UNVERIFIED: "
                  "snapshot to check for a Save-As dialog / "
                  "modified marker before claiming it saved."),
    "text_save_as": ("ctrl+shift+s",
                     "Save-As shortcut sent (Ctrl+Shift+S) -- "
                     "snapshot for the dialog, type the filename, "
                     "click Save by name, verify on disk."),
    "window_close_alt_f4": ("alt+F4",
                            "Close shortcut sent (Alt+F4) -- "
                            "snapshot: an unsaved-changes dialog "
                            "may be waiting (click Don't Save / "
                            "Save by exact name); verify the "
                            "window is gone before claiming closed."),
}


def _text_key(a):
    key, msg = _TEXT_KEYS[a]
    _focus_id, err_s = _verify_focus(a)
    if err_s:
        return err_s
    rc, out, err = _run(["xdotool", "key", "--clearmodifiers", key])
    if rc != 0:
        return _fail(f"{a} (xdotool)", rc, out, err, read_only=False)
    return "⌨️ " + msg


def _find_replace(text):
    raw = str(text or "")
    if "|" not in raw:
        return _bad("find_replace text 'find|replace'", text)
    find, replace = raw.split("|", 1)
    if not find.strip():
        return _bad("find_replace text (empty find)", text)
    if "\t" in raw:
        return ("ERROR: find_replace refused: text contains a "
                "tab (would traverse dialog focus).")
    if any(ord(c) < 32 for c in raw):
        return _bad("find_replace text (control characters)", text)
    _focus_id, err_s = _verify_focus("find_replace")
    if err_s:
        return err_s
    # Best effort: Ctrl+H dialog layout differs per app. Sequence is
    # open dialog -> type find -> Tab (usually the replace field)
    # -> type replace -> Enter (Replace / Replace All / Find Next,
    # app-dependent). Never claim the replacement happened.
    steps = [
        ["xdotool", "key", "--clearmodifiers", "ctrl+h"],
        ["xdotool", "sleep", "0.4"],
        ["xdotool", "type", "--clearmodifiers", "--", find],
        ["xdotool", "key", "--clearmodifiers", "Tab"],
        ["xdotool", "type", "--clearmodifiers", "--", replace],
        ["xdotool", "key", "--clearmodifiers", "Return"],
    ]
    for cmd in steps:
        # The dialog is a new active window, so require a readable
        # active id before each typing/key step, not the same id.
        if cmd[1] in ("type", "key") and _active_id() is None:
            return ("ERROR: find_replace aborted: cannot verify "
                    "the active window; remaining steps NOT sent. "
                    "The find dialog may be left open.")
        rc, out, err = _run(cmd, timeout=20)
        if rc != 0:
            return _fail("find_replace (xdotool)", rc, out, err,
                         read_only=False) + \
                " The find dialog may be left open."
    return (f"🔎 Find/replace sent: {_cap(find, 60)!r} → "
            f"{_cap(replace, 60)!r} (Ctrl+H, Tab, Enter). "
            "Best effort only — dialog layout and what Enter "
            "triggers vary by app, so verify the result on screen.")


# --- macros ---------------------------------------------------------------
def _macros():
    data = _load_json("macros.json", {})
    out = {}
    for name, val in data.items():
        steps = val.get("steps") if isinstance(val, dict) else val
        if isinstance(steps, list):
            out[str(name)] = {"steps": [s for s in steps
                                        if isinstance(s, dict)]}
    return out


def _valid_step(step):
    if not isinstance(step, dict):
        return None
    a = str(step.get("action") or "").strip().lower()
    if a not in ACTIONS or a.startswith("macro_"):
        return None
    t, x = str(step.get("target") or ""), str(step.get("text") or "")
    if len(t) > 1000 or len(x) > 10000:
        return None
    return {"action": a, "target": t, "text": x}


def _macro_record_start(target):
    global _recording
    name = _name(target)
    if not name:
        return _bad("macro name", target)
    with _lock:
        if _recording is not None:
            return (f"ERROR: already recording macro "
                    f"{_recording['name']!r}; stop it first")
        if _replaying:
            return "ERROR: cannot record while a macro is replaying"
        _recording = {"name": name, "steps": []}
    exists = name in _macros()
    return (f"⏺️ Recording macro {name!r}"
            + (" (will overwrite the existing one)" if exists else "")
            + ". Successful actions are collected until "
              "macro_record_stop.")


def _macro_record_stop():
    global _recording
    with _lock:
        rec, _recording = _recording, None
    if rec is None:
        return "ERROR: no macro recording in progress"
    macros = _macros()
    macros[rec["name"]] = {"steps": rec["steps"][:_MACRO_STEP_CAP]}
    err_s = _save_json("macros.json", macros)
    if err_s:
        return err_s
    return (f"⏹️ Macro {rec['name']!r} saved with "
            f"{len(rec['steps'])} step(s). Replay needs confirmation.")


def _macro_add_step(text):
    try:
        step = _valid_step(json.loads(str(text or "")))
    except ValueError:
        step = None
    if step is None:
        return _bad('macro step JSON {"action": ..., "target": ..., '
                    '"text": ...} (non-macro action)', text)
    with _lock:
        if _recording is None:
            return ("ERROR: macro_add_step needs an active recording "
                    "(macro_record_start first)")
        if len(_recording["steps"]) >= _MACRO_STEP_CAP:
            return f"ERROR: macro step cap ({_MACRO_STEP_CAP}) reached"
        _recording["steps"].append(step)
        n = len(_recording["steps"])
    return f"⏺️ Step {n} added: {step['action']}"


def _macro_list():
    macros = _macros()
    with _lock:
        rec = _recording["name"] if _recording else None
    if not macros:
        return ("🎬 Macros: none saved."
                + (f" Currently recording {rec!r}." if rec else ""))
    lines = [f"{name} — {len(v['steps'])} step(s): "
             + ", ".join(s.get("action", "?") for s in v["steps"][:8])
             for name, v in sorted(macros.items())]
    return _cap(f"🎬 Macros ({len(macros)}):\n" + _items(lines)
                + (f"\n⏺️ Currently recording {rec!r}." if rec else ""))


def _macro_delete(target):
    name = _name(target)
    if not name:
        return _bad("macro name", target)
    macros = _macros()
    if name not in macros:
        return f"ERROR: no macro named {name!r} (see macro_list)"
    del macros[name]
    return _save_json("macros.json", macros) or \
        f"🎬 Macro {name!r} deleted."


def _macro_replay(target):
    """Caller (Grim gate) must have confirmed: needs_confirm()."""
    global _replaying
    name = _name(target)
    if not name:
        return _bad("macro name", target)
    macros = _macros()
    if name not in macros:
        return f"ERROR: no macro named {name!r} (see macro_list)"
    steps = macros[name]["steps"][:_MACRO_STEP_CAP]
    if not steps:
        return f"🎬 Macro {name!r} has no steps; nothing replayed."
    with _lock:
        if _recording is not None:
            return "ERROR: stop the current recording before replaying"
        if _replaying:
            return "ERROR: a macro replay is already running"
        _replaying = True
    results = []
    try:
        for i, raw in enumerate(steps, 1):
            step = _valid_step(raw)
            if step is None:
                results.append(f"{i}. ERROR: invalid stored step "
                               f"{raw!r}; replay stopped")
                break
            res = action(step["action"], step["target"], step["text"])
            results.append(f"{i}. {step['action']}: "
                           f"{_cap(res, 140)}")
            if res.startswith("ERROR"):
                results.append("Replay stopped at the failed step.")
                break
    finally:
        with _lock:
            _replaying = False
    done = sum(1 for r in results if re.match(r"\d+\. ", r))
    return _cap(f"🎬 Macro {name!r} replayed {done}/{len(steps)} "
                f"step(s):\n" + "\n".join(results))


# --- triggers (stored, checked, never auto-executed here) ----------------
_TRIGGER_WHEN = re.compile(
    r"(?:battery_(?:below|above):\d{1,3}|time:(?:[01]\d|2[0-3]):[0-5]\d|"
    r"app_(?:open|closed):[A-Za-z0-9][A-Za-z0-9 _.\-]{0,63})")


def _triggers():
    data = _load_json("triggers.json", [])
    return [{"when": str(t["when"]), "do": str(t["do"])}
            for t in data if isinstance(t, dict)
            and "when" in t and "do" in t]


def _trigger_add(text):
    raw = str(text or "")
    if "|" not in raw:
        return _bad("trigger text 'when|do'", text)
    when, do = (p.strip() for p in raw.split("|", 1))
    if not _TRIGGER_WHEN.fullmatch(when):
        return _bad("trigger condition (battery_below:N / "
                    "battery_above:N / time:HH:MM / app_open:NAME / "
                    "app_closed:NAME)", when)
    if when.startswith("battery_") \
            and not 0 <= int(when.rsplit(":", 1)[1]) <= 100:
        return _bad("battery percent (0-100)", when)
    if not do or len(do) > 500:
        return _bad("trigger action text (1-500 chars)", do)
    triggers = _triggers()
    if {"when": when, "do": do} in triggers:
        return f"⏰ Trigger already stored: {when} → {do}"
    triggers.append({"when": when, "do": do})
    return _save_json("triggers.json", triggers) or (
        f"⏰ Trigger stored (#{len(triggers)}): {when} → {do}. "
        "trigger_check only reports it; nothing runs automatically.")


def _trigger_list():
    triggers = _triggers()
    if not triggers:
        return "⏰ Triggers: none stored."
    lines = [f"{i}. {t['when']} → {t['do']}"
             for i, t in enumerate(triggers, 1)]
    return _cap(f"⏰ Triggers ({len(triggers)}):\n" + _items(lines))


def _trigger_delete(target):
    n = _int_in(target, 1, 10000)
    if n is None:
        return _bad("trigger index (from trigger_list)", target)
    triggers = _triggers()
    if n > len(triggers):
        return f"ERROR: only {len(triggers)} trigger(s) stored"
    gone = triggers.pop(n - 1)
    return _save_json("triggers.json", triggers) or \
        f"⏰ Trigger deleted: {gone['when']} → {gone['do']}"


def _battery_percent():
    """(percent|None, note) via upower, falling back to acpi."""
    rc, out, err = _run(["upower", "-e"])
    if rc == 0:
        dev = next((l.strip() for l in out.splitlines()
                    if re.fullmatch(
                        r"/org/freedesktop/UPower/devices/"
                        r"battery_[A-Za-z0-9_\-]+", l.strip())), None)
        if dev:
            rc2, info, _ = _run(["upower", "-i", dev])
            m = re.search(r"percentage:\s*(\d{1,3})%", info or "")
            if rc2 == 0 and m:
                return int(m.group(1)), "upower"
    rc, out, err = _run(["acpi", "-b"])
    m = re.search(r"Battery \d+:.*?(\d{1,3})%", out or "")
    if rc == 0 and m:
        return int(m.group(1)), "acpi"
    return None, "battery level unavailable (upower/acpi)"


def _trigger_check(target):
    override = str(target or "").strip()
    if override and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",
                                     override):
        return _bad("trigger_check time override HH:MM", target)
    triggers = _triggers()
    if not triggers:
        return "⏰ Triggers: none stored, nothing to check."
    now_hhmm = override or datetime.now().strftime("%H:%M")
    battery = windows = None
    notes = []
    if any(t["when"].startswith("battery_") for t in triggers):
        battery, note = _battery_percent()
        if battery is None:
            notes.append(note)
    if any(t["when"].startswith("app_") for t in triggers):
        rc, out, err = _run(["wmctrl", "-lx"])
        if rc == 0:
            windows = out.lower()
        else:
            notes.append("window list unavailable (wmctrl)")
    fired = []
    for i, t in enumerate(triggers, 1):
        when = t["when"]
        hit = False
        if when.startswith("battery_") and battery is not None:
            level = int(when.rsplit(":", 1)[1])
            hit = battery < level if when.startswith("battery_below") \
                else battery > level
        elif when.startswith("time:"):
            hit = when[5:] == now_hhmm
        elif when.startswith("app_") and windows is not None:
            present = when.split(":", 1)[1].lower() in windows
            hit = present if when.startswith("app_open") \
                else not present
        if hit:
            fired.append(f"{i}. {when} → {t['do']}")
    head = (f"⏰ Trigger check at {now_hhmm}"
            + (f", battery {battery}%" if battery is not None else "")
            + ": ")
    if fired:
        body = head + f"{len(fired)} fired:\n" + _items(fired) + \
            "\n(Reported only — trigger_check does not execute them.)"
    else:
        body = head + "none fired."
    if notes:
        body += "\nSKIP: " + "; ".join(sorted(set(notes)))
    return _cap(body)


# --- file watches ---------------------------------------------------------
def _watch_path(target):
    t = str(target or "").strip()
    if not t or any(ord(c) < 32 for c in t) or len(t) > 500:
        return None
    p = Path(t).expanduser()
    return p if p.is_absolute() else None


def _snapshot(directory, cap=1000):
    snap = {}
    for root, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs
                   if not os.path.islink(os.path.join(root, d))]
        for name in files:
            full = os.path.join(root, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            rel = os.path.relpath(full, directory)
            snap[rel] = [st.st_mtime_ns, st.st_size]
            if len(snap) >= cap:
                return snap
    return snap


def _watches():
    data = _load_json("file-watches.json", {})
    return {str(k): v for k, v in data.items()
            if isinstance(v, dict)}


def _file_watch_add(target):
    p = _watch_path(target)
    if p is None:
        return _bad("watch directory (absolute or ~/ path)", target)
    if not p.is_dir():
        return f"ERROR: watch directory does not exist: {p}"
    watches = _watches()
    already = str(p) in watches
    watches[str(p)] = _snapshot(str(p))
    return _save_json("file-watches.json", watches) or (
        f"👀 {'Re-baselined' if already else 'Watching'} {p} "
        f"({len(watches[str(p)])} file(s) in snapshot). "
        "file_watch_check reports new files.")


def _file_watch_list():
    watches = _watches()
    if not watches:
        return "👀 File watches: none."
    lines = [f"{p} — {len(snap)} file(s) in snapshot"
             for p, snap in sorted(watches.items())]
    return _cap(f"👀 File watches ({len(watches)}):\n" + _items(lines))


def _file_watch_delete(target):
    p = _watch_path(target)
    if p is None:
        return _bad("watch directory (absolute or ~/ path)", target)
    watches = _watches()
    if str(p) not in watches:
        return f"ERROR: {p} is not being watched (see file_watch_list)"
    del watches[str(p)]
    return _save_json("file-watches.json", watches) or \
        f"👀 Stopped watching {p}."


def _file_watch_check():
    watches = _watches()
    if not watches:
        return "👀 File watches: none, nothing to check."
    reports, changed = [], False
    for path in sorted(watches):
        if not Path(path).is_dir():
            reports.append(f"{path}: directory missing/unreadable")
            continue
        old = watches[path]
        new_snap = _snapshot(path)
        added = sorted(set(new_snap) - set(old))
        removed = sorted(set(old) - set(new_snap))
        modified = sorted(k for k in set(old) & set(new_snap)
                          if old[k] != new_snap[k])
        if added or removed or modified:
            changed = True
            watches[path] = new_snap
        if added:
            body = ", ".join(added[:10]) + \
                (f" (+{len(added) - 10} more)" if len(added) > 10
                 else "")
            rc, out, err = _run(["notify-send", "Grim file watch",
                                 f"New in {path}: {body}"])
            note = "" if rc == 0 else " (notify-send unavailable)"
            reports.append(f"{path}: {len(added)} new file(s): "
                           f"{body}{note}")
        if modified:
            reports.append(f"{path}: {len(modified)} modified: "
                           + ", ".join(modified[:10]))
        if removed:
            reports.append(f"{path}: {len(removed)} removed: "
                           + ", ".join(removed[:10]))
    if changed:
        err_s = _save_json("file-watches.json", watches)
        if err_s:
            reports.append(err_s)
    if not reports:
        return (f"👀 File watch check: no changes in "
                f"{len(watches)} watched director"
                f"{'y' if len(watches) == 1 else 'ies'}.")
    return _cap("👀 File watch check:\n" + _items(reports))


# --- notifications (best effort: no list/clear-all in the API) -----------
_NOTIF_DEST = "org.freedesktop.Notifications"
_NOTIF_PATH = "/org/freedesktop/Notifications"


def _notifications_list():
    rc, out, err = _run(
        ["gdbus", "call", "--session", "--dest", _NOTIF_DEST,
         "--object-path", _NOTIF_PATH, "--method",
         "org.freedesktop.Notifications.GetServerInformation"])
    if rc != 0:
        return _fail("notifications server (gdbus)", rc, out, err,
                     read_only=True)
    m = re.search(r"\(\s*'([^']*)'", out or "")
    server = m.group(1) if m else "unknown"
    return (f"SKIP: notification history not available — server "
            f"{server!r} is running, but the freedesktop "
            "Notifications API has no list/history method, so Grim "
            "cannot enumerate past notifications.")


def _notifications_clear(target):
    nid = _int_in(target, 0, 2 ** 31 - 1)
    if nid is None:
        return ("ERROR: notifications_clear needs a notification id "
                "(target=<id>); the freedesktop API has no "
                "clear-all, and Grim cannot list ids to guess from")
    rc, out, err = _run(
        ["gdbus", "call", "--session", "--dest", _NOTIF_DEST,
         "--object-path", _NOTIF_PATH, "--method",
         "org.freedesktop.Notifications.CloseNotification", str(nid)])
    if rc != 0:
        return _fail("close notification (gdbus)", rc, out, err,
                     read_only=False)
    return f"🔔 Notification {nid} closed."


# --- screenshots ------------------------------------------------------------
def _shot_path(filename, kind):
    name = str(filename or "").strip()
    if name:
        if not _FILENAME.fullmatch(name) or ".." in name:
            return None
    else:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        name = f"grim-{kind}-{stamp}.png"
    pictures = Path.home() / "Pictures"
    try:
        pictures.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return pictures / name


def _shot_verify(path, label):
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    if size <= 0:
        return (f"ERROR: {label} reported success but {path} is "
                "missing/empty — not saved")
    return f"📸 {label} saved: {path} ({size // 1024} KB)"


def _screenshot_region(target, text):
    vals = _coords(target, 4)
    if vals is None:
        return _bad("screenshot region 'x,y,w,h'", target)
    x, y, w, h = vals
    if w < 1 or h < 1:
        return _bad("screenshot region (w,h must be >= 1)", target)
    path = _shot_path(text, "region")
    if path is None:
        return _bad("screenshot filename (name.png)", text)
    attempts = [
        ("ImageMagick import",
         ["import", "-window", "root", "-crop",
          f"{w}x{h}+{x}+{y}", "+repage", str(path)]),
        ("scrot", ["scrot", "-a", f"{x},{y},{w},{h}", str(path)]),
        ("maim", ["maim", "-g", f"{w}x{h}+{x}+{y}", str(path)]),
    ]
    last = None
    for label, cmd in attempts:
        rc, out, err = _run(cmd, timeout=30)
        if rc == 0:
            return _shot_verify(path, f"Region screenshot {w}x{h}")
        last = (label, rc, out, err)
        if not _is_absent(rc, out, err):
            break  # tool exists but failed: don't mask it
    label, rc, out, err = last
    return _fail(f"region screenshot ({label}; tried import/scrot/"
                 "maim)", rc, out, err, read_only=False)


def _screenshot_window(target):
    path = _shot_path(target, "window")
    if path is None:
        return _bad("screenshot filename (name.png)", target)
    rc, out, err = _run(["gnome-screenshot", "-w", "-f", str(path)],
                        timeout=30)
    if rc == 0:
        return _shot_verify(path, "Window screenshot")
    if not _is_absent(rc, out, err):
        return _fail("window screenshot (gnome-screenshot)", rc, out,
                     err, read_only=False)
    rc, out, err = _run(["xdotool", "getactivewindow"])
    wid = (out or "").strip()
    if rc == 0 and re.fullmatch(r"\d{1,12}", wid):
        rc, out, err = _run(["import", "-window", wid, str(path)],
                            timeout=30)
        if rc == 0:
            return _shot_verify(path, "Window screenshot")
        if not _is_absent(rc, out, err):
            return _fail("window screenshot (import)", rc, out, err,
                         read_only=False)
    rc, out, err = _run(["scrot", "-u", str(path)], timeout=30)
    if rc == 0:
        return _shot_verify(path, "Window screenshot")
    return _fail("window screenshot (tried gnome-screenshot/import/"
                 "scrot)", rc, out, err, read_only=False)


# --- gsettings-backed controls ---------------------------------------------
def _gget(schema, key):
    return _run(["gsettings", "get", schema, key])


def _gset(schema, key, value):
    return _run(["gsettings", "set", schema, key, value])


def _magnifier_toggle(target):
    schema, key = ("org.gnome.desktop.a11y.applications",
                   "screen-magnifier-enabled")
    mode = str(target or "").strip().lower() or "toggle"
    if mode not in ("on", "off", "toggle", "get"):
        return _bad("magnifier mode (on/off/toggle/get)", target)
    rc, out, err = _gget(schema, key)
    if rc != 0:
        return _fail("magnifier setting (gsettings)", rc, out, err,
                     read_only=(mode == "get"))
    current = (out or "").strip().lower() == "true"
    if mode == "get":
        return f"🔍 Screen magnifier: {'on' if current else 'off'}."
    want = (not current) if mode == "toggle" else mode == "on"
    rc, out, err = _gset(schema, key, "true" if want else "false")
    if rc != 0:
        return _fail("magnifier set (gsettings)", rc, out, err,
                     read_only=False)
    rc2, out2, _ = _gget(schema, key)
    if rc2 == 0 and ((out2 or "").strip().lower() == "true") != want:
        return (f"ERROR: magnifier did not stick — wanted "
                f"{'on' if want else 'off'}, read back "
                f"{(out2 or '').strip()!r}")
    return (f"🔍 Screen magnifier {'on' if want else 'off'}"
            + (" (verified)." if rc2 == 0 else "."))


_LAYOUT = re.compile(r"[a-z]{2,3}(?:\+[a-z0-9_]{1,30})?")


def _layout_sources():
    """([layouts], current|None, error_str|None) from gsettings."""
    schema = "org.gnome.desktop.input-sources"
    rc, out, err = _gget(schema, "sources")
    if rc != 0:
        return [], None, (rc, out, err)
    layouts = re.findall(r"\('xkb',\s*'([^']+)'\)", out or "")
    current = layouts[0] if layouts else None
    rc2, mru, _ = _gget(schema, "mru-sources")
    if rc2 == 0:
        m = re.search(r"\('xkb',\s*'([^']+)'\)", mru or "")
        if m:
            current = m.group(1)
    return layouts, current, None


def _set_layout(layout):
    if not _LAYOUT.fullmatch(layout):
        return _bad("keyboard layout (e.g. us, pk+urdu)", layout)
    base, _, variant = layout.partition("+")
    cmd = ["setxkbmap", base] + ([variant] if variant else [])
    rc, out, err = _run(cmd)
    if rc != 0:
        return _fail(f"keyboard layout {layout} (setxkbmap)", rc, out,
                     err, read_only=False)
    rc2, query, _ = _run(["setxkbmap", "-query"])
    m = re.search(r"layout:\s*(\S+)", query or "")
    if rc2 == 0 and m and m.group(1) != base:
        return (f"ERROR: keyboard layout did not stick — wanted "
                f"{base}, setxkbmap reports {m.group(1)} "
                "(GNOME may be overriding it)")
    return (f"⌨️ Keyboard layout set to {layout}"
            + (" (verified)." if rc2 == 0 and m else
               " (unverified: setxkbmap -query unavailable).")
            + " GNOME input sources may re-apply their own layout.")


def _keyboard_layout(target):
    mode = str(target or "").strip().lower()
    if mode in ("", "list", "get"):
        layouts, current, error = _layout_sources()
        if error is not None:
            rc, out, err = _run(["setxkbmap", "-query"])
            m = re.search(r"layout:\s*(\S+)", out or "")
            if rc == 0 and m:
                variant = re.search(r"variant:\s*(\S+)", out or "")
                return (f"⌨️ Keyboard layout: {m.group(1)}"
                        + (f"+{variant.group(1)}" if variant else "")
                        + " (via setxkbmap; GNOME sources unreadable)")
            return _fail("keyboard layout (gsettings)", *error,
                         read_only=True)
        if not layouts:
            return "⌨️ Keyboard layouts: none configured in GNOME sources."
        lines = [f"{l}{' ← current' if l == current else ''}"
                 for l in layouts]
        return _cap(f"⌨️ Keyboard layouts ({len(layouts)}):\n"
                    + _items(lines))
    if mode == "next":
        layouts, current, error = _layout_sources()
        if error is not None:
            return _fail("keyboard layout (gsettings)", *error,
                         read_only=False)
        if len(layouts) < 2:
            return ("⌨️ Only one keyboard layout configured; "
                    "nothing to switch to.")
        nxt = layouts[(layouts.index(current) + 1) % len(layouts)] \
            if current in layouts else layouts[0]
        return _set_layout(nxt)
    return _set_layout(mode)


def _lock_state():
    rc, out, err = _run(["xset", "q"])
    if rc != 0:
        return _fail("lock state (xset q)", rc, out, err,
                     read_only=True)
    states = {}
    for name in ("Caps Lock", "Num Lock", "Scroll Lock"):
        m = re.search(rf"{name}:\s*(on|off)", out or "")
        if m:
            states[name] = m.group(1)
    if not states:
        return f"ERROR: could not parse lock state from xset q: " \
               f"{_cap(out, 200)!r}"
    icons = {"Caps Lock": "⇪", "Num Lock": "🔢", "Scroll Lock": "📜"}
    return "⌨️ " + "; ".join(
        f"{icons.get(k, '')} {k}: {v}".strip()
        for k, v in states.items()) + "."


def _numeric_setting(label, schema, key, target, text, lo, hi,
                     parse, fmt, unit=""):
    """Get-or-set a gsettings numeric key, read-back verified."""
    raw = str(text or "").strip() or str(target or "").strip()
    if raw.lower() in ("get", "list"):
        raw = ""
    want = None
    if raw:
        try:
            want = parse(raw)
        except (ValueError, TypeError):
            want = None
        if want is None or not lo <= want <= hi:
            return _bad(f"{label} ({lo}..{hi}{unit})", raw)
        rc, out, err = _gset(schema, key, fmt(want))
        if rc != 0:
            return _fail(f"{label} set (gsettings)", rc, out, err,
                         read_only=False)
    rc, out, err = _gget(schema, key)
    if rc != 0:
        return _fail(f"{label} (gsettings)", rc, out, err,
                     read_only=want is None)
    # (?<![A-Za-z]) so "uint32 0" parses as 0, not 32.
    nums = re.findall(r"(?<![A-Za-z])-?\d+(?:\.\d+)?", out or "")
    if not nums:
        return f"ERROR: could not parse {label} value {out!r}"
    current = parse(nums[-1])
    if want is not None and abs(current - want) > 1e-9:
        return (f"ERROR: {label} did not stick — wanted "
                f"{fmt(want)}{unit}, read back {fmt(current)}{unit}")
    return (f"⚙️ {label}: {fmt(current)}{unit}"
            + (" (set, verified)" if want is not None else ""))


def _idle_or_lock(a, target, text):
    if a == "idle_timer":
        res = _numeric_setting(
            "Idle timer (blank screen after)", "org.gnome.desktop.session",
            "idle-delay", target, text, 0, 86400, int, str, "s")
    else:
        res = _numeric_setting(
            "Lock timer (lock after blank)",
            "org.gnome.desktop.screensaver", "lock-delay",
            target, text, 0, 86400, int, str, "s")
    if res.endswith("0s") or " 0s" in res:
        res += " (0 = never)" if a == "idle_timer" \
            else " (0 = lock immediately on blank)"
    if a == "lock_timer" and not res.startswith(("ERROR", "SKIP")) \
            and not (str(text or "").strip()
                     or str(target or "").strip()):
        rc, out, _ = _gget("org.gnome.desktop.screensaver",
                           "lock-enabled")
        if rc == 0:
            res += f"; screen lock enabled: {(out or '').strip()}"
    return res


# --- dispatch ---------------------------------------------------------------
def _dispatch(a, target, text):
    if a == "drag_drop":
        return _drag_drop(target, proof=text)
    if a in _TEXT_KEYS:
        # Before window_*: window_close_alt_f4 is a text key, not
        # a wmctrl window op.
        return _text_key(a)
    if a.startswith("window_"):
        return _window_op(a, target)
    if a == "clipboard_history":
        return _clipboard_history()
    if a == "clipboard_remember":
        return _clipboard_remember(text or target)
    if a == "clipboard_paste_nth":
        return _clipboard_paste_nth(target or text)
    if a == "find_replace":
        return _find_replace(text or target)
    if a == "macro_record_start":
        return _macro_record_start(target or text)
    if a == "macro_record_stop":
        return _macro_record_stop()
    if a == "macro_add_step":
        return _macro_add_step(text or target)
    if a == "macro_list":
        return _macro_list()
    if a == "macro_replay":
        return _macro_replay(target or text)
    if a == "macro_delete":
        return _macro_delete(target or text)
    if a == "trigger_add":
        return _trigger_add(text or target)
    if a == "trigger_list":
        return _trigger_list()
    if a == "trigger_delete":
        return _trigger_delete(target or text)
    if a == "trigger_check":
        return _trigger_check(target)
    if a == "file_watch_add":
        return _file_watch_add(target or text)
    if a == "file_watch_list":
        return _file_watch_list()
    if a == "file_watch_check":
        return _file_watch_check()
    if a == "file_watch_delete":
        return _file_watch_delete(target or text)
    if a == "notifications_list":
        return _notifications_list()
    if a == "notifications_clear":
        return _notifications_clear(target or text)
    if a == "screenshot_region":
        return _screenshot_region(target, text)
    if a == "screenshot_window":
        return _screenshot_window(target or text)
    if a == "magnifier_toggle":
        return _magnifier_toggle(target or text)
    if a == "keyboard_layout":
        return _keyboard_layout(target or text)
    if a == "lock_state":
        return _lock_state()
    if a == "mouse_speed":
        return _numeric_setting(
            "Mouse speed", "org.gnome.desktop.peripherals.mouse",
            "speed", target, text, -1.0, 1.0, float,
            lambda v: f"{v:g}")
    if a == "double_click_time":
        return _numeric_setting(
            "Double-click time", "org.gnome.desktop.peripherals.mouse",
            "double-click", target, text, 50, 5000, int, str, "ms")
    if a in ("idle_timer", "lock_timer"):
        return _idle_or_lock(a, target, text)
    return (f"ERROR: unknown small_controls action {a!r}. Use: "
            + "/".join(ACTIONS))


def action(action, target="", text="") -> str:
    a = str(action or "").strip().lower()
    t = str(target or "")
    x = str(text or "")
    if a not in ACTIONS:
        return (f"ERROR: unknown small_controls action {a!r}. Use: "
                + "/".join(ACTIONS))
    if len(t) > 1000 or len(x) > 10000:
        return "ERROR: target/text too long (rejected, nothing run)"
    result = _dispatch(a, t.strip(), x)
    # Macro recording: collect successful non-macro actions. Replay
    # goes through action() too but must not record itself.
    with _lock:
        recording = _recording
        replaying = _replaying
    if recording is not None and not replaying \
            and not a.startswith("macro_") \
            and not result.startswith("ERROR") \
            and len(recording["steps"]) < _MACRO_STEP_CAP:
        with _lock:
            if _recording is recording:
                recording["steps"].append(
                    {"action": a, "target": t.strip(), "text": x})
    return result
