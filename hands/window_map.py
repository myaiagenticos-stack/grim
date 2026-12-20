"""Window <-> process mapping + reliable focus verification.

Mirza live feedback 2026-12-19: window title, `ps` and systemd
often disagree, and focus verification failed on specific windows.
Title text is therefore NEVER identity proof here.  Identity comes
from the X window id -> _NET_WM_PID (xprop / xdotool getwindowpid)
-> /proc/<pid>/{exe,cmdline,cgroup} -> systemd unit + desktop file
(StartupWMClass / Exec basename), cross-checked against WM_CLASS.

Focus is verified by several independent readers (xdotool
getactivewindow, xprop -root _NET_ACTIVE_WINDOW, AT-SPI focused
app) and attempted by several methods (wmctrl -i -a, xdotool
windowactivate/windowfocus/windowraise) with a bounded 2s poll.
Every external command has a <=3s timeout; popups must never stall
input for 15s again.
"""
import glob
import os
import re
import shutil
import subprocess
import time

CMD_TIMEOUT = 3.0
FOCUS_POLL_SECONDS = 2.0

_runner = None      # patchable: (cmd, timeout) -> (rc, out, err)
_sleep = time.sleep
_now = time.monotonic
_proc_root = "/proc"
_desktop_dirs = None  # patchable list of dirs


def _default_runner(cmd, timeout):
    env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")}
    try:
        r = subprocess.run(list(cmd), capture_output=True, text=True,
                           timeout=min(float(timeout), CMD_TIMEOUT),
                           env=env)
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: command not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{cmd[0]}: timed out after {timeout}s"
    except OSError as e:
        return 126, "", f"{cmd[0]}: {e}"
    return r.returncode, r.stdout or "", r.stderr or ""


def run(cmd, timeout=CMD_TIMEOUT):
    """(rc, out, err); timeout hard-capped at 3s for input paths."""
    timeout = max(0.1, min(float(timeout), CMD_TIMEOUT))
    fn = _runner or _default_runner
    try:
        rc, out, err = fn(list(cmd), timeout)
    except TypeError:
        rc, out, err = fn(list(cmd))
    return int(rc), out or "", err or ""


def win_id_int(value):
    try:
        return int(str(value).strip(), 0)
    except (TypeError, ValueError):
        return None


def _parse_xprop_window_id(out):
    """'_NET_ACTIVE_WINDOW(WINDOW): window id # 0x3a00007' -> int."""
    m = re.search(r"window id #\s*(0x[0-9a-fA-F]+|\d+)", out or "")
    if not m:
        m = re.search(r"=\s*(0x[0-9a-fA-F]+|\d+)", out or "")
    return win_id_int(m.group(1)) if m else None


def active_window_candidates(atspi_focused_app=""):
    """{method: window_id} from every reader that answered.

    xdotool and xprop are independent X clients; AT-SPI cannot give
    a window id, so it is reported separately by the caller.  A
    reader that errors/times out simply abstains -- it never
    fabricates an id."""
    found = {}
    rc, out, _ = run(["xdotool", "getactivewindow"], timeout=2)
    if rc == 0 and out.split():
        wid = win_id_int(out.split()[0])
        if wid:
            found["xdotool"] = wid
    rc, out, _ = run(["xprop", "-root", "_NET_ACTIVE_WINDOW"],
                     timeout=2)
    if rc == 0:
        wid = _parse_xprop_window_id(out)
        if wid:
            found["xprop"] = wid
    return found


def active_window_id(atspi_focused_app=""):
    """Consensus active id: xdotool/xprop agreement wins; a single
    reader is accepted; disagreement returns the xprop value (the
    EWMH root property the WM itself maintains) -- callers that
    need certainty use focus_state() and see both."""
    found = active_window_candidates(atspi_focused_app)
    vals = set(found.values())
    if len(vals) == 1:
        return vals.pop()
    if not vals:
        return None
    return found.get("xprop") or found.get("xdotool")


def focus_state(want_id, atspi_focused_app=""):
    """(verified_bool, detail). Verified when at least one X reader
    reports want_id AND no reader reports a different id.  AT-SPI
    focused-app name is supporting evidence in the detail only."""
    want = win_id_int(want_id)
    found = active_window_candidates(atspi_focused_app)
    vals = set(found.values())
    detail = ", ".join(f"{k}=0x{v:x}" for k, v in sorted(found.items()))
    if atspi_focused_app:
        detail += f", atspi_focused={atspi_focused_app}"
    if want is not None and vals == {want}:
        return True, f"active verified ({detail})"
    if want is not None and want in vals:
        return False, (f"readers disagree ({detail}); "
                       f"target 0x{want:x} not proven active")
    return False, (f"active is {detail or 'unknown'}, "
                   f"target 0x{want:x}" if want is not None
                   else f"active is {detail or 'unknown'}")


def focus_verified(win, atspi_focused_app="",
                   poll_seconds=FOCUS_POLL_SECONDS):
    """Focus win {id,title} trying every method, polling <=2s.

    Returns (ok, detail).  Already-focused short-circuits.  Each
    method is followed by multi-reader verification; the detail
    names the method that worked or the exact active-vs-target
    state on failure."""
    wid = str(win.get("id") if isinstance(win, dict) else win or "")
    want = win_id_int(wid)
    if want is None:
        return False, f"bad window id {wid!r}"
    ok, detail = focus_state(want, atspi_focused_app)
    if ok:
        return True, f"already focused ({detail})"
    methods = (
        ["wmctrl", "-i", "-a", wid],
        ["xdotool", "windowactivate", wid],
        ["xdotool", "windowfocus", wid],
        ["xdotool", "windowraise", wid],
        ["wmctrl", "-i", "-r", wid, "-b", "add,above"],
        ["wmctrl", "-i", "-a", wid],
    )
    deadline = _now() + max(0.2, min(float(poll_seconds), 2.0))
    tried = []
    for cmd in methods:
        if _now() > deadline:
            break
        rc, _out, err = run(cmd, timeout=2)
        tried.append(" ".join(cmd[:2]) + ("" if rc == 0
                                           else f" rc={rc}"))
        # Poll briefly after each method; WM focus is async.
        while True:
            ok, detail = focus_state(want, atspi_focused_app)
            if ok:
                return True, (f"focused via {' '.join(cmd[:2])} "
                              f"({detail})")
            if _now() >= deadline:
                break
            _sleep(0.08)
            # One quick re-check per method is enough before trying
            # the next method; the deadline bounds the whole loop.
            ok, detail = focus_state(want, atspi_focused_app)
            if ok:
                return True, (f"focused via {' '.join(cmd[:2])} "
                              f"({detail})")
            break
    ok, detail = focus_state(want, atspi_focused_app)
    if ok:
        return True, f"focused ({detail})"
    return False, (f"focus NOT verified for '{(win or {}).get('title', wid)}' "
                   f"(target {wid}; {detail}; tried: "
                   f"{', '.join(tried) or 'none'})")


# --- process identity -------------------------------------------------------

def window_pid(win_id):
    """PID owning a window via _NET_WM_PID, xdotool fallback."""
    wid = str(win_id or "")
    if not wid:
        return None
    rc, out, _ = run(["xprop", "-id", wid, "_NET_WM_PID"], timeout=2)
    if rc == 0:
        m = re.search(r"=\s*(\d+)", out or "")
        if m and int(m.group(1)) > 0:
            return int(m.group(1))
    rc, out, _ = run(["xdotool", "getwindowpid", wid], timeout=2)
    if rc == 0 and out.strip().isdigit() and int(out.strip()) > 0:
        return int(out.strip())
    return None


def window_class(win_id):
    """WM_CLASS instance.class via xprop, '' when unavailable."""
    rc, out, _ = run(["xprop", "-id", str(win_id or ""), "WM_CLASS"],
                     timeout=2)
    if rc != 0:
        return ""
    parts = re.findall(r'"([^"]*)"', out or "")
    return ".".join(p for p in parts if p).lower()


def _read(path, binary=False):
    try:
        with open(path, "rb" if binary else "r",
                  **({} if binary else {"errors": "replace"})) as f:
            return f.read()
    except OSError:
        return "" if not binary else b""


def process_info(pid):
    """{pid, ppid, exe, cmdline, unit, comm} from /proc.

    cgroup path carries the systemd unit (app-*.scope /
    *.service) even when the process renamed itself -- that is
    the cross-check ps/title cannot give."""
    info = {"pid": pid, "ppid": None, "exe": "", "cmdline": "",
            "unit": "", "comm": ""}
    if not pid:
        return info
    base = os.path.join(_proc_root, str(pid))
    try:
        info["exe"] = os.readlink(os.path.join(base, "exe"))
    except OSError:
        pass
    raw = _read(os.path.join(base, "cmdline"), binary=True)
    if raw:
        info["cmdline"] = raw.replace(b"\x00", b" ").decode(
            "utf-8", "replace").strip()
    info["comm"] = _read(os.path.join(base, "comm")).strip()
    status = _read(os.path.join(base, "status"))
    m = re.search(r"^PPid:\s*(\d+)", status, re.M)
    if m:
        info["ppid"] = int(m.group(1))
    cgroup = _read(os.path.join(base, "cgroup"))
    units = re.findall(r"([\w@.\-]+\.(?:service|scope))", cgroup)
    # Prefer the leaf app scope/service over session slices.
    leaf = [u for u in units if not u.startswith(
        ("user@", "session-", "init.scope"))]
    info["unit"] = (leaf[-1] if leaf else
                    (units[-1] if units else ""))
    return info


def process_tree(pid, depth=4):
    """[info, parent, grandparent...] bounded, cycle-safe."""
    out, seen, cur = [], set(), pid
    while cur and cur not in seen and len(out) < depth:
        seen.add(cur)
        info = process_info(cur)
        out.append(info)
        cur = info.get("ppid")
        if cur in (0, 1):
            if cur == 1 and len(out) < depth:
                out.append(process_info(1))
            break
    return out


def _desktop_index():
    """{startup_wm_class_lower: file, exec_basename_lower: file}."""
    dirs = _desktop_dirs or [
        os.path.expanduser("~/.local/share/applications"),
        "/usr/share/applications",
        "/var/lib/flatpak/exports/share/applications",
        "/var/lib/snapd/desktop/applications",
    ]
    by_class, by_exec = {}, {}
    for d in dirs:
        for path in glob.glob(os.path.join(d, "*.desktop")):
            text = _read(path)
            m = re.search(r"^StartupWMClass=(.+)$", text, re.M)
            if m:
                by_class.setdefault(m.group(1).strip().lower(), path)
            m = re.search(r"^Exec=(\S+)", text, re.M)
            if m:
                exe = os.path.basename(m.group(1).strip('"')).lower()
                by_exec.setdefault(exe, path)
            by_class.setdefault(
                os.path.splitext(os.path.basename(path))[0].lower(),
                path)
    return by_class, by_exec


def map_window(win, desktop_index=None):
    """One window -> accurate identity dict with evidence.

    confidence: high = PID+exe known; medium = class/desktop
    matched without PID; low = title only (never trusted alone).
    """
    wid = str(win.get("id") if isinstance(win, dict) else win or "")
    pid = window_pid(wid)
    info = process_info(pid) if pid else {}
    cls = (win or {}).get("class") or window_class(wid)
    by_class, by_exec = desktop_index or _desktop_index()
    desktop = ""
    evidence = []
    if pid:
        evidence.append(f"_NET_WM_PID={pid}")
    if info.get("exe"):
        evidence.append(f"exe={info['exe']}")
    if info.get("unit"):
        evidence.append(f"systemd={info['unit']}")
    if cls:
        evidence.append(f"WM_CLASS={cls}")
        for token in re.split(r"[.\s]+", cls.lower()):
            if token in by_class:
                desktop = by_class[token]
                break
        if not desktop and cls.lower() in by_class:
            desktop = by_class[cls.lower()]
    if not desktop and info.get("exe"):
        desktop = by_exec.get(
            os.path.basename(info["exe"]).lower(), "")
    if desktop:
        evidence.append(f"desktop={os.path.basename(desktop)}")
    tree = process_tree(pid) if pid else []
    confidence = ("high" if pid and info.get("exe") else
                  "medium" if (cls or desktop) else "low")
    return {
        "id": wid, "title": (win or {}).get("title", ""),
        "desktop_no": (win or {}).get("desktop"),
        "class": cls, "pid": pid, "exe": info.get("exe", ""),
        "cmdline": info.get("cmdline", ""),
        "comm": info.get("comm", ""), "unit": info.get("unit", ""),
        "desktop_file": desktop, "confidence": confidence,
        "evidence": evidence,
        "tree": [{"pid": t["pid"], "exe": t["exe"],
                  "unit": t["unit"]} for t in tree],
    }


def window_process_map(windows):
    """Map every window; returns list of identity dicts."""
    index = _desktop_index()
    return [map_window(w, index) for w in (windows or [])]


def format_map(mapped):
    lines = ["🪟 Window → process map (PID/class/systemd, "
             "title is NOT identity):"]
    for m in mapped:
        lines.append(
            f"- {m['id']} '{m['title']}' class={m['class'] or '?'} "
            f"pid={m['pid'] or '?'} exe={m['exe'] or '?'} "
            f"unit={m['unit'] or '?'} "
            f"desktop={os.path.basename(m['desktop_file']) or '?'} "
            f"[{m['confidence']}]")
        if m["cmdline"]:
            lines.append(f"    cmd: {m['cmdline'][:160]}")
    if not mapped:
        lines.append("- (no windows)")
    return "\n".join(lines)
