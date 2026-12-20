"""Grim Dynamic Island bridge 💀 QObject exposed to QML as `grim`.

The pill is idle-compact (skull + waveform + Grim + mic + start/stop).
Real backend events expand it; there are no panels/chips/feature rows.
Event sources, all tailed from ~/.local/share/grim/events.jsonl:
  * {type:"island", category, title, detail, state, progress,
     done, total, value, call_id}            (new, preferred)
  * {type:"tool", tool, args, status, call_id}      (legacy, mapped)
  * {type:"research", done, total, message, ...}    (legacy, mapped)
  * {type:"backend"|"reminder"|..., message, state} (legacy, mapped)
Queue: running events update in place by call_id (backend/research
carry stable singleton call_ids, deduped across categories);
permission/confirm preempts and stays until answered or 110s pass
(backend pending approvals die at 120s, so the island expires first
with an explicit expired state; Esc denies/cancels). The queue cap
never drops a permission/confirm ask. Done auto-shrinks after 2.5s,
error after 5s. A waiting permission island carries the exact
approval_hash + call_id and the exact (secret-redacted, never
truncated/collapsed) detail; answers are appended to
~/.local/share/grim/island-answers.jsonl (rotated when oversized)
for the backend to consume
(Once = that exact pending action only, no mode change; Session =
session-allow.json flag with expiry the backend reads; Full = persisted
full access; Deny = backend clears the pending approval). A
permission_status event is a status island, never a permission ask:
kind="permission" only for state="waiting".
Secrets are redacted from every title/detail before QML ever sees them.
Data cards {type:"island", kind:"data_card", rows:[{key,value}]}
show fetched data (network/IP/research) in the expanded pill for
8s; rows are re-validated/capped/redacted here (untrusted input)
and exposed to QML as grim.currentRows.
"""
import json, os, re, subprocess, sys, threading, time, uuid
from pathlib import Path

from PySide6.QtCore import (QObject, Property, Signal, Slot, QTimer,
                            QRunnable, QThread, QThreadPool)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from frontend.backend_controller import (BackendController, EVENTS,  # noqa: E402
                                         append_private_line, events_file,
                                         parse_event_line, redact_text)
from core.island_events import (ANIMATIONS, DATA_CARD_KEY_MAX,  # noqa: E402
                                DATA_CARD_MAX_ROWS, DATA_CARD_VALUE_MAX,
                                EASINGS, ICONS, PATTERNS, PROGRESS_STYLES,
                                presentation_for_tool)

ANSWERS = EVENTS.parent / "island-answers.jsonl"
ANSWERS_MAX_BYTES = 256 * 1024   # rotate answers -> .jsonl.1 past this
SESSION_FLAG = EVENTS.parent / "session-allow.json"
SESSION_TTL = 12 * 3600  # session allow expires; backend enforces it
CONFIG = Path(os.path.expanduser("~/.config/grim/frontend.json"))
# Permission mode is read from FILES ONLY (full file + session flag):
# the frontend's own Permissions RAM never syncs with the backend's.
def _permissions_file():
    """Fresh $HOME every call -- import-time expanduser froze the
    HOME of whoever imported first (Lite AppImage mismatch)."""
    home = os.environ.get("HOME", "").strip() or os.path.expanduser("~")
    return Path(home) / ".config" / "grim" / "permissions.json"

class _PermissionsFileProxy:
    """Path-like proxy so existing PERMISSIONS_FILE uses (and test
    monkeypatches assigning a real Path) keep working."""
    def _p(self): return _permissions_file()
    def __getattr__(self, name): return getattr(self._p(), name)
    def __fspath__(self): return str(self._p())
    def __str__(self): return str(self._p())
    def __repr__(self): return repr(self._p())

PERMISSIONS_FILE = _PermissionsFileProxy()
AUTOSTART_FILE = Path(os.path.expanduser(
    "~/.config/autostart/grim.desktop"))
CATEGORIES = {"web", "file", "app", "system", "convert", "vault",
              "reminder", "permission", "error", "state"}
DONE_MS, ERROR_MS, STALE_MS = 2500, 5000, 90000
DATA_CARD_MS = 8000   # data cards stay readable longer
PERMISSION_EXPIRY_MS = 110_000   # backend pending dies at 120s; island first
QUEUE_CAP = 6                    # non-ask cap; asks are NEVER dropped
# Icon allowlist: event rows are untrusted input; an icon name must
# never become a path (../ traversal) or a missing-file blank badge.
ALLOWED_ICONS = set(ICONS)  # taxonomy allowlist (109)
_CATEGORY_ICON = {"web": "globe", "file": "folder", "app": "app",
                  "system": "system", "convert": "convert",
                  "vault": "vault", "reminder": "reminder",
                  "permission": "shield", "error": "error",
                  "state": "system"}
_EMOJI = re.compile(r"^[\U0001F000-\U0001FAFF☀-➿️\s]+")


def _run(cmd, timeout=10):
    """Run a helper; ANY failure (spawn error or nonzero rc) returns
    an "ERROR: ..." string so callers can never report false success
    (pactl/systemctl/xdg-open all fail with stderr + rc != 0)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        out = (r.stdout + r.stderr).strip()
        if r.returncode != 0:
            return f"ERROR: {cmd[0]} exited {r.returncode}" + \
                (f": {out}" if out else "")
        return out
    except Exception as e:
        return f"ERROR: {e}"


def clean(text, cap=170):
    """Redact (Bearer/JWT/sk-/key=value/URL query) then tidy for QML."""
    t = redact_text(_s(text))
    t = _EMOJI.sub("", " ".join(t.split()))
    return t[:cap]


def _s(value):
    """Coerce an untrusted event field to str: scalars pass through,
    dict/list become compact JSON, anything else becomes ''."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (dict, list)):
        try:
            return json.dumps(value, default=str)[:300]
        except (TypeError, ValueError):
            return ""
    return ""


def _num(v, lo, hi, default=-1):
    if isinstance(v, bool) or isinstance(v, (dict, list)):
        return default
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except (TypeError, ValueError, OverflowError):
        return default


_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_SECRET_ROW_KEY = re.compile(
    r"(?i)password|passphrase|passcode|secret|token|api[_-]?key|"
    r"credential|otp|private[_-]?key|auth")


def _data_rows(value):
    """Validate untrusted data-card rows from events.jsonl.

    Max 8 rows, key <=24 chars, value <=80, control chars stripped,
    secrets redacted (clean) and secret-looking keys masked whole.
    Accepts [{key,value}] or [[key,value]]; anything else drops."""
    if not isinstance(value, (list, tuple)):
        return []
    out, seen = [], set()
    for row in value:
        if len(out) >= DATA_CARD_MAX_ROWS:
            break
        if isinstance(row, dict):
            key, val = row.get("key"), row.get("value")
        elif isinstance(row, (list, tuple)) and len(row) >= 2:
            key, val = row[0], row[1]
        else:
            continue
        key = clean(_CONTROL_CHARS.sub(" ", _s(key)),
                    DATA_CARD_KEY_MAX)
        if not key:
            continue
        val = "***" if _SECRET_ROW_KEY.search(key) else clean(
            _CONTROL_CHARS.sub(" ", _s(val)), DATA_CARD_VALUE_MAX)
        # Exact-pair dedupe only: one news source legitimately
        # repeats as key across several headline rows.
        if not val or (key.lower(), val.lower()) in seen:
            continue
        seen.add((key.lower(), val.lower()))
        out.append({"key": key, "value": val})
    return out


def island(category, title, detail="", state="running", progress=-1,
           done=-1, total=-1, value=-1, call_id="", icon="", kind="event",
           approval_hash="", tool="", duration_ms=-1, accent="",
           animation="", progress_style="", dept="", done_title="",
           fail_title="", phase=None, rows=None):
    category, state, kind = _s(category), _s(state), _s(kind) or "event"
    if category not in CATEGORIES:
        category = "system"
    if state not in ("running", "done", "error"):
        state = "running"
    if kind not in ("event", "permission", "confirm", "data_card"):
        kind = "event"
    rows = _data_rows(rows) if kind == "data_card" else []
    if kind == "data_card" and not rows:
        kind = "event"   # a card with no valid rows is a plain event
    icon = _s(icon)
    if icon not in ALLOWED_ICONS:
        icon = _CATEGORY_ICON.get(category, "system")
    accent = _s(accent)
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", accent):
        accent = ""
    animation = _s(animation) if _s(animation) in ANIMATIONS else ""
    progress_style = _s(progress_style) \
        if _s(progress_style) in PROGRESS_STYLES else ""
    if progress < 0 and total > 0 and done >= 0:
        progress = round(done * 100 / total)
    if state == "done" and total > 0 and done < 0:
        done = total
    # Permission/confirm detail is the exact action Mirza approves:
    # pass it through verbatim (secret-redacted only) — never the
    # 170-char cap or whitespace collapse ordinary islands get, or
    # the approved text differs from the shown text. A generous
    # bound still stops an untrusted event flooding QML/answers.
    exact = kind in ("permission", "confirm")
    detail_text = redact_text(_s(detail))[:4000] if exact \
        else clean(detail)
    return {"category": category, "title": clean(title, 64) or "Grim",
            "detail": detail_text, "state": state,
            "progress": _num(progress, -1, 100), "done": _num(done, -1, 9999),
            "total": _num(total, -1, 9999), "value": _num(value, -1, 100),
            "call_id": _s(call_id)[:128], "icon": icon,
            "kind": kind, "tool": clean(tool, 48),
            "duration_ms": _num(duration_ms, -1, 86_400_000),
            "accent": accent, "animation": animation,
            "progress_style": progress_style, "dept": clean(dept, 16),
            "done_title": clean(done_title, 64),
            "fail_title": clean(fail_title, 64),
            "approval_hash": _s(approval_hash)[:64],
            "phase": _phase(phase), "rows": rows}


def _phase(value):
    """Validate/clamp an untrusted phase dict from events.jsonl.
    Every field is range-checked; anything malformed collapses to
    a safe default so QML can bind phase params blindly."""
    v = value if isinstance(value, dict) else {}
    accent = _s(v.get("accent_variant"))
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", accent):
        accent = ""
    dash = v.get("ring_dash")
    dash = dash if isinstance(dash, (list, tuple)) else []
    bars = v.get("wave_bars")
    bars = [_num(b, 0, 1000, 400) for b in bars[:18]] \
        if isinstance(bars, (list, tuple)) else []
    dots = _s(v.get("dot_pattern"))
    glyph = _s(v.get("dept_glyph"))
    return {
        "feature_id": clean(v.get("feature_id"), 64),
        "hue_shift": _num(v.get("hue_shift"), -180, 180, 0),
        "accent_variant": accent,
        "duration_ms": _num(v.get("duration_ms"), 300, 4000, 1400),
        "delay_ms": _num(v.get("delay_ms"), 0, 1000, 0),
        "offset": _num(v.get("offset"), 0, 999, 0),
        "pattern": _s(v.get("pattern")) if _s(v.get("pattern"))
                   in PATTERNS else "pulse-ring",
        "easing": _s(v.get("easing")) if _s(v.get("easing"))
                  in EASINGS else "out-cubic",
        "amplitude": max(0.0, min(0.5, float(v["amplitude"])))
                     if isinstance(v.get("amplitude"), (int, float))
                     and not isinstance(v.get("amplitude"), bool)
                     else 0.12,
        "frequency": max(0.2, min(4.0, float(v["frequency"])))
                     if isinstance(v.get("frequency"), (int, float))
                     and not isinstance(v.get("frequency"), bool)
                     else 1.0,
        "direction": -1 if v.get("direction") == -1 else 1,
        "ring_dash": [_num(dash[0], 1, 24, 6) if dash else 6,
                      _num(dash[1], 1, 16, 4) if len(dash) > 1 else 4],
        "dept_glyph": glyph if glyph in ALLOWED_ICONS else "layers",
        "dot_pattern": dots if re.fullmatch(r"[01]{9}", dots)
                       else "101010101",
        "wave_seed": _num(v.get("wave_seed"), 0, 2**31 - 1, 0),
        "wave_bars": bars,
    }


def _arg(args, *keys):
    for k in keys:
        m = re.search(rf"(?i)\b{k}\s*=\s*([^,)]+)", args or "")
        if m:
            return m.group(1).strip(" '\"")
    return ""


def _pathish(args):
    named = _arg(args, "path", "src", "source", "file", "dest", "target")
    if named:
        return named
    m = re.search(r"(~?/[\w.\-/]+)", args or "")
    return m.group(1).strip() if m else clean(args, 90)


def classify_tool(tool, args=""):
    """Legacy tool name -> (category, icon, running, done) via the
    per-feature taxonomy (core.island_events), never generic for a
    known tool. Args summary string: only action/target/query/path
    are parsed for presentation; secret values never reach titles."""
    tool, args = _s(tool) or "tool", _s(args)
    parsed = {"action": (_arg(args, "action").split() or [""])[0],
              "text": args,
              "target": _arg(args, "target", "app", "name", "window"),
              "query": _arg(args, "query", "q", "search"),
              "path": _pathish(args),
              "target_format": _arg(args, "format", "fmt", "to"),
              "dept_id": _arg(args, "dept_id", "department", "id"),
              "dept": _arg(args, "dept", "department")}
    pres = presentation_for_tool(tool, parsed)
    return pres["category"], pres["icon"], pres["title"], \
        pres["done_title"]

def map_tool_event(ev):
    if not isinstance(ev, dict):
        return None
    tool, args = _s(ev.get("tool")) or "tool", _s(ev.get("args"))
    status = _s(ev.get("status")) or "done"
    state = status if status in ("running", "done", "error") else "done"
    cat, icon, run_t, done_t = classify_tool(tool, args)
    if tool == "permission_status":
        cat = "system"  # status query, never a permission ask
    _pres = presentation_for_tool(tool, {
        "action": (_arg(args, "action").split() or [""])[0],
        "text": args,
        "target": _arg(args, "target", "app", "name", "window"),
        "query": _arg(args, "query", "q", "search"),
        "path": _pathish(args),
        "target_format": _arg(args, "format", "fmt", "to"),
        "dept_id": _arg(args, "dept_id", "department", "id"),
        "dept": _arg(args, "dept", "department")})
    _tax = {"accent": _pres["accent"], "animation": _pres["animation"],
            "progress_style": _pres["progress_style"],
            "dept": _pres["dept"], "done_title": _pres["done_title"],
            "fail_title": _pres["fail_title"], "phase": _pres["phase"]}
    detail = (_arg(args, "query", "q", "search") if cat == "web" else
              _arg(args, "app", "name", "window", "target") if cat == "app" else
              _pathish(args) if cat in ("file", "vault") else
              clean(args, 110))
    if cat == "convert":
        src, fmt = _pathish(args), _arg(args, "format", "fmt", "to", "target")
        detail = f"{Path(src).name} → {fmt}" if fmt else src
    value = -1
    if icon in ("volume", "brightness"):
        m = re.search(r"(\d{1,3})\s*%?", args)
        value = _num(m.group(1), 0, 100) if m else -1
        detail = f"{value}%" if value >= 0 else detail
    if state == "error":
        msg = clean(ev.get("message", ""))
        m = re.search(r"(?i)\bERROR\b(?!\s+after\b)[:\s]*(.+)", msg)
        fix = ("Fix: " + m.group(1)) if m and m.group(1) else \
            "Fix: open logs (tray → Open logs), then retry."
        return island(cat, _pres["fail_title"], fix,
                      "error", call_id=ev.get("call_id", ""), icon="error",
                      tool=tool, duration_ms=ev.get("duration_ms", -1),
                      **{**_tax, "accent": "#f87171",
                         "animation": "shake"})
    return island(cat, run_t if state == "running" else done_t, detail,
                  state, value=value, call_id=ev.get("call_id", ""), icon=icon,
                  tool=tool, duration_ms=ev.get("duration_ms", -1),
                  **({**_tax, "animation": "check"}
                     if state == "done" else _tax))


def map_research_event(ev):
    if not isinstance(ev, dict):
        return None
    done, total = _num(ev.get("done"), -1, 9999), _num(ev.get("total"), -1, 9999)
    cid = _s(ev.get("call_id")) or "__research__"
    status, msg = _s(ev.get("status")), clean(ev.get("message", ""))
    prog = _num(ev.get("progress"), -1, 100)
    if status == "timeout" or prog == -1 and status in ("error", "failed"):
        return island("web", "Research failed",
                      "Fix: check the connection, then ask again.",
                      "error", icon="error", call_id=cid)
    if status == "searching":
        return island("web", "Searching the web", msg or "Searching…",
                      "running", progress=max(prog, 2), icon="globe",
                      call_id=cid)
    if total > 0 and done >= total:
        return island("web", "Research done", f"{total} sites read",
                      "done", progress=100, done=done, total=total,
                      icon="research", accent="#38bdf8", animation="shimmer",
                      progress_style="determinate",
                      phase=presentation_for_tool("web_research", {})["phase"],
                      call_id=cid)
    if status in ("search_done", "queued") and total == 0:
        return island("web", "Research done", "No sites found", "done",
                      progress=100, done=0, total=0, icon="globe",
                      call_id=cid)
    host = re.sub(r"^https?://", "", _s(ev.get("url"))).split("/")[0]
    detail = msg or (f"Reading {host}" if host else "Reading sites…")
    return island("web", "Reading sites", detail, "running", progress=prog,
                  done=max(done, 0), total=total, icon="research", accent="#38bdf8", animation="shimmer",
                  progress_style="determinate", call_id=cid)


def map_event(ev):
    """Any events.jsonl row -> island dict, or None (state-only rows).
    Malformed rows (non-dict, wrong-typed fields) map to None or a
    coerced island, never an exception."""
    if not isinstance(ev, dict):
        return None
    kind = _s(ev.get("type"))
    if kind == "island":
        cat = _s(ev.get("category")) or "system"
        if cat == "state" or (_s(ev.get("call_id")) == "__state__"
                              and _s(ev.get("title")).lower() in
                              ("listening", "thinking", "speaking",
                               "working", "idle")):
            return None        # voice-state sync only, never an island
        state = _s(ev.get("state")) or "running"
        # island schema: state is running|done|error; a voice-state row
        # (listening/thinking/speaking) arrives as category "state".
        if state not in ("running", "done", "error"):
            state = "running"
        waiting = _s(ev.get("state")) == "waiting"
        _tool = _s(ev.get("tool"))
        _enrich = presentation_for_tool(_tool, {}) if _tool else {}
        isl = island(cat, ev.get("title", ""), ev.get("detail", ""), state,
                     progress=_num(ev.get("progress"), -1, 100),
                     done=_num(ev.get("done"), -1, 9999),
                     total=_num(ev.get("total"), -1, 9999),
                     value=_num(ev.get("value"), -1, 100),
                     call_id=ev.get("call_id", ""),
                     icon=ev.get("icon", "") or _enrich.get("icon", ""),
                     tool=_tool,
                     duration_ms=ev.get("duration_ms", -1),
                     accent=ev.get("accent", "") or _enrich.get("accent", ""),
                     animation=ev.get("animation", "")
                     or _enrich.get("animation", ""),
                     progress_style=ev.get("progress_style", "")
                     or _enrich.get("progress_style", ""),
                     dept=ev.get("dept", "") or _enrich.get("dept", ""),
                     done_title=ev.get("done_title", ""),
                     fail_title=ev.get("fail_title", ""),
                     phase=ev.get("phase") or _enrich.get("phase"),
                     approval_hash=ev.get("approval_hash", ""),
                     # ONLY a waiting ask gets Once/Session/Full buttons.
                     # permission_status (done/running) is a status island.
                     kind="confirm" if ev.get("confirm") and waiting else
                     "permission" if cat == "permission" and waiting
                     and len(_s(ev.get("approval_hash"))) == 64
                     and all(c in "0123456789abcdef"
                             for c in _s(ev.get("approval_hash")))
                     else "data_card" if _s(ev.get("kind")) == "data_card"
                     or _s(ev.get("island_kind")) == "data_card"
                     else "event",
                     rows=ev.get("rows"))
        if cat == "web" and isl["state"] == "done" and isl["total"] > 0 \
                and not isl["detail"]:
            isl["detail"] = f"{isl['total']} results"
        return isl
    if kind == "tool":
        return map_tool_event(ev)
    if kind == "research":
        return map_research_event(ev)
    if kind == "backend":
        # Stable singleton call_id: backend state islands dedupe in
        # place against the bridge's own Starting/Stopping islands
        # instead of queueing a second backend island behind them.
        st = _s(ev.get("state"))
        if st == "error":
            return island("error", "Grim backend crashed",
                          "Fix: press play to restart. Logs: tray → Open logs.",
                          "error", icon="error", call_id="__backend__")
        if st == "listening":
            return island("app", "Grim started", "Listening — say a command",
                          "done", icon="power", call_id="__backend__")
        if st == "off":
            return island("app", "Grim stopped", "", "done", icon="power",
                          call_id="__backend__")
        return None
    if kind in CATEGORIES:      # e.g. {type:"reminder", message:...}
        return island(kind, _s(ev.get("title")) or kind.capitalize(),
                      _s(ev.get("detail")) or _s(ev.get("message")),
                      _s(ev.get("state")) if _s(ev.get("state")) in
                      ("running", "done", "error") else "done",
                      value=_num(ev.get("value"), -1, 100),
                      call_id=ev.get("call_id", ""))
    if _s(ev.get("message")):
        return island("system", clean(ev["message"], 56), "", "done",
                      icon="system")
    return None


class _Job(QRunnable):
    def __init__(self, fn, done):
        super().__init__()
        self.fn, self.done = fn, done
    def run(self):
        try:
            self.done(True, self.fn())
        except Exception as e:
            self.done(False, f"{type(e).__name__}: {e}")


class GrimBridge(QObject):
    changed = Signal()
    # A permission/confirm ask became current: main.py shows, raises
    # and activates the window so the ask is seen and Esc can deny it
    # even if the pill was hidden behind other windows / in the tray.
    permissionRequested = Signal()
    _sig_push = Signal(object, bool)   # worker thread -> GUI thread
    _sig_log = Signal(str)
    _sig_state = Signal(bool, bool, int)   # running, crashed, generation

    def __init__(self, parent=None, preview=False):
        super().__init__(parent)
        self._pool = QThreadPool.globalInstance()
        self._state = "off"     # off/idle/listening/thinking/speaking/working/stopping/error/muted
        self._backend = False
        self._crashed = False
        self._state_generation = 0    # newest controller callback seen
        self._event_generation = 0    # newest backend event seen
        self._preview = bool(preview)
        # preview must not touch the real mic/backend/files at all
        self._mic_muted = False if self._preview else self._mic_state()
        self._current = None    # island dict shown now
        self._queue = []
        self._seq = 0           # increments per new island (shake trigger)
        self._status_open = False
        self._tray_available = True
        self._last_activity = "Grim is off. Press play."
        self._logs = []
        self._perms = None
        self._preview_perm = ""
        self._confirm_fns = {}   # call_id -> fn; one per confirm island
        self._latency_ms = -1    # last event emit->island latency
        self._mic_level = 0.0    # 0..1 pactl source volume (honest)
        self._mic_level_live = False
        self._tick_count = 0
        self._state_history = []  # sync-state transitions (tests/debug)
        self._shutdown_done = False
        self._env_open = False        # ENV dialog overlay in QML
        self._env_error = ""
        self._env_masked = {}
        self._drop = None             # last drop card (actions/path)
        self._reduced_motion = self._load_config()
        self._events_pos = 0
        self._events_ino = None
        self._events_fp = b""   # last bytes before _events_pos
        self._events_path = events_file()
        try:
            st = self._events_path.stat()
            self._events_pos, self._events_ino = st.st_size, st.st_ino
            with open(self._events_path, "rb") as f:
                f.seek(max(0, st.st_size - 64))
                self._events_fp = f.read()
        except OSError:
            pass
        self.controller = BackendController(
            on_log=self._on_backend_log, on_state=self._on_backend_state)
        self._expiry = QTimer(self)
        self._expiry.setSingleShot(True)
        self._expiry.timeout.connect(self._expire_current)
        self._sig_push.connect(self._push)
        self._sig_log.connect(self._on_backend_log)
        self._sig_state.connect(self._on_backend_state)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(250)   # elapsed/countdown/latency stay live

    # ---------- config ----------
    def _load_config(self):
        try:
            return bool(json.loads(CONFIG.read_text()).get("reducedMotion"))
        except Exception:
            return False

    def _save_config(self):
        try:
            CONFIG.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                         0o600)
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps({"reducedMotion": self._reduced_motion}))
        except OSError:
            pass

    # ---------- properties ----------
    state = Property(str, lambda s: s._state, notify=changed)
    backendRunning = Property(bool, lambda s: s._backend, notify=changed)
    backendStopping = Property(
        bool, lambda s: bool(getattr(s.controller, "stopping", False)),
        notify=changed)
    crashed = Property(bool, lambda s: s._crashed, notify=changed)
    micMuted = Property(bool, lambda s: s._mic_muted, notify=changed)
    reducedMotion = Property(bool, lambda s: s._reduced_motion, notify=changed)
    statusOpen = Property(bool, lambda s: s._status_open, notify=changed)
    trayAvailable = Property(bool, lambda s: s._tray_available,
                             notify=changed)
    lastActivity = Property(str, lambda s: s._last_activity, notify=changed)
    islandSeq = Property(int, lambda s: s._seq, notify=changed)
    island = Property("QVariantMap", lambda s: s._current or {}, notify=changed)
    islandExpanded = Property(bool, lambda s: s._current is not None,
                              notify=changed)
    # Data-card rows for QML (validated in _data_rows); [] otherwise.
    currentRows = Property(
        "QVariantList",
        lambda s: list((s._current or {}).get("rows") or [])
        if (s._current or {}).get("kind") == "data_card" else [],
        notify=changed)
    syncState = Property(str, lambda s: s._sync_state(), notify=changed)
    queueCount = Property(int, lambda s: len(s._queue), notify=changed)
    queueTitles = Property(
        "QVariantList",
        lambda s: [q["title"] for q in s._queue], notify=changed)
    latencyMs = Property(int, lambda s: s._latency_ms, notify=changed)
    micLevel = Property(float, lambda s: s._mic_level, notify=changed)
    micLevelLive = Property(bool, lambda s: s._mic_level_live,
                            notify=changed)
    islandElapsedMs = Property(int, lambda s: s._elapsed_ms(),
                               notify=changed)
    elapsedText = Property(str, lambda s: s._elapsed_text(),
                           notify=changed)
    toolName = Property(
        str, lambda s: (s._current or {}).get("tool", ""), notify=changed)
    permissionRemaining = Property(
        int, lambda s: s._permission_remaining(), notify=changed)
    permissionFraction = Property(
        float, lambda s: s._permission_fraction(), notify=changed)
    logs = Property("QVariantList", lambda s: s._logs[-6:], notify=changed)
    permissionMode = Property(str, lambda s: s._perm_mode(), notify=changed)
    autonomousElapsed = Property(int, lambda s: s._auto_elapsed(), notify=changed)
    def _auto_elapsed(self):
        try:
            from core.permissions import Permissions
            since=Permissions().autonomous_since()
            return int(time.time()-since) if since else 0
        except Exception: return 0
    envOpen = Property(bool, lambda s: s._env_open, notify=changed)
    envError = Property(str, lambda s: s._env_error, notify=changed)
    envMasked = Property("QVariantMap", lambda s: s._env_masked,
                         notify=changed)
    dropActions = Property(
        "QVariantList",
        lambda s: list((s._drop or {}).get("actions") or []),
        notify=changed)
    autostart = Property(bool, lambda s: s._autostart_enabled(),
                         notify=changed)

    def _sync_state(self):
        """One state machine for QML orb/glow/label, derived from the
        real backend state + the island on screen. Permission and
        error preempt; a running island is working; a done island
        flashes done; otherwise the voice state shows through."""
        cur = self._current
        if cur and cur["kind"] in ("permission", "confirm"):
            return "permission"
        if cur and cur["state"] == "error":
            return "error"
        if self._crashed:
            return "error"
        if cur and cur["state"] == "running":
            return "working"
        if cur and cur["state"] == "done":
            return "done"
        return self._state

    def _note_state(self):
        st = self._sync_state()
        if not self._state_history or self._state_history[-1] != st:
            self._state_history.append(st)
            del self._state_history[:-64]

    def _elapsed_ms(self):
        cur = self._current
        if not cur:
            return 0
        if cur.get("duration_ms", -1) >= 0 and cur["state"] != "running":
            return int(cur["duration_ms"])
        started = cur.get("_started_at")
        if started is None:
            return 0
        if cur["state"] != "running" and cur.get("_ended_at"):
            return int((cur["_ended_at"] - started) * 1000)
        return int((time.monotonic() - started) * 1000)

    def _elapsed_text(self):
        ms = self._elapsed_ms()
        if not self._current or ms < 100:
            return ""
        return f"{ms / 1000:.1f}s" if ms < 60_000 else \
            f"{ms // 60000}m {ms % 60000 // 1000:02d}s"

    def _permission_remaining(self):
        cur = self._current
        if not cur or cur["kind"] not in ("permission", "confirm"):
            return -1
        seen = cur.get("_seen_at")
        if seen is None:
            return PERMISSION_EXPIRY_MS // 1000
        left = PERMISSION_EXPIRY_MS / 1000 - (time.monotonic() - seen)
        return max(0, int(left + 0.999))

    def _permission_fraction(self):
        left = self._permission_remaining()
        if left < 0:
            return 0.0
        return max(0.0, min(1.0, left * 1000 / PERMISSION_EXPIRY_MS))

    def _perm(self):
        if self._perms is None:
            from core import permissions
            self._perms = permissions.Permissions()
        return self._perms

    def _session_flag_active(self):
        try:
            data = json.loads(SESSION_FLAG.read_text())
            return data.get("session_allow") is True and \
                float(data.get("expires_at", 0)) > time.time()
        except Exception:
            return False

    def _write_session_flag(self):
        try:
            SESSION_FLAG.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(SESSION_FLAG.parent, 0o700)
            tmp = SESSION_FLAG.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps(
                    {"session_allow": True, "granted_at": time.time(),
                     "expires_at": time.time() + SESSION_TTL}))
            os.replace(tmp, SESSION_FLAG)
            os.chmod(SESSION_FLAG, 0o600)
            return True
        except OSError:
            return False

    def _clear_session_flag(self):
        try:
            SESSION_FLAG.unlink()
        except OSError:
            pass

    def _full_access_file(self):
        """Full access from the file only, with the same trust checks
        core.permissions applies (no symlink, own uid, not group/
        world-writable, full_access exactly True)."""
        try:
            if PERMISSIONS_FILE.is_symlink() \
                    or not PERMISSIONS_FILE.is_file():
                return False
            st = PERMISSIONS_FILE.stat()
            if st.st_uid != os.getuid() or st.st_mode & 0o022:
                return False
            return json.loads(
                PERMISSIONS_FILE.read_text()).get("full_access") is True
        except Exception:
            return False

    def _perm_mode(self):
        """Mode from files ONLY: permissions.json (full) and the
        expiring session-allow flag (session). Never the frontend
        Permissions instance's RAM, which the backend never sees and
        which goes stale the moment the backend changes mode."""
        if self._preview_perm:
            return self._preview_perm
        try:
            af=_permissions_file().parent/"autonomous.json"
            if not af.is_symlink() and json.loads(af.read_text()).get("manual_island") is True:
                return "autonomous"
        except Exception: pass
        if self._full_access_file():
            return "full"
        if self._session_flag_active():
            return "session"
        return "once"

    def _sync_mode_files(self, mode):
        """Make the mode files match a SUCCESSFUL set_mode: full
        writes permissions.json (0600, atomic, symlink refused);
        once/session/off remove it. Raises OSError on failure so a
        mode change can never report success the files contradict."""
        if mode == "full":
            if self._full_access_file():
                return
            if PERMISSIONS_FILE.is_symlink():
                raise OSError("permissions.json is a symlink; refusing")
            PERMISSIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(PERMISSIONS_FILE.parent, 0o700)
            tmp = PERMISSIONS_FILE.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps({"full_access": True,
                                    "since": time.time()}))
                f.flush(); os.fsync(f.fileno())
            os.replace(tmp, PERMISSIONS_FILE)
            os.chmod(PERMISSIONS_FILE, 0o600)
        else:
            try:
                PERMISSIONS_FILE.unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def _desktop_exec(path):
        """Quote an Exec= program path per the Desktop Entry spec:
        double-quoted, with " ` $ \\ backslash-escaped inside, so a
        Grim folder with spaces/shell characters still autostarts."""
        esc = str(path).replace("\\", "\\\\").replace('"', '\\"') \
            .replace("`", "\\`").replace("$", "\\$")
        return f'"{esc}"'

    def _autostart_enabled(self):
        try:
            text = AUTOSTART_FILE.read_text()
        except OSError:
            return False
        low = text.lower()
        if "hidden=true" in low or \
                "x-gnome-autostart-enabled=false" in low:
            return False
        return any(line.startswith("Exec=") for line in text.splitlines())

    # ---------- island queue ----------
    def _schedule(self):
        self._expiry.stop()
        if self._preview or self._current is None:
            return
        if self._current["kind"] in ("permission", "confirm"):
            # No auto-shrink timer: the ask stays until answered or
            # the 110s ask expiry in _check_ask_expiry (tick-driven)
            # retires it before the backend pending dies at 120s.
            return
        if self._current["kind"] == "data_card":
            self._expiry.start(DATA_CARD_MS)   # time to read the rows
            return
        ms = {"done": DONE_MS, "error": ERROR_MS}.get(
            self._current["state"], STALE_MS)
        self._expiry.start(ms)

    def _show(self, isl):
        isl.setdefault("_started_at", time.monotonic())
        if isl["state"] != "running":
            isl.setdefault("_ended_at", time.monotonic())
        self._current = isl
        self._seq += 1
        self._status_open = False
        self._last_activity = isl["title"] + (
            f" — {isl['detail']}" if isl["detail"] else "")
        self._schedule()
        if isl["kind"] in ("permission", "confirm"):
            self.permissionRequested.emit()   # main: show/raise/activate
        self._note_state()
        self.changed.emit()

    def _push(self, isl, preempt=False):
        """preempt=True for direct user actions (mic/permission/logs):
        instant feedback wins over a running event, which re-queues."""
        if isl is None:
            return
        if QThread.currentThread() is not self.thread():
            self._sig_push.emit(isl, preempt)
            return
        cid = isl["call_id"]
        if isl["kind"] in ("permission", "confirm"):
            isl.setdefault("_seen_at", time.monotonic())
        # Dedupe by call_id ALONE (not category): the backend emits a
        # legacy tool row AND an island row per call, backend state
        # uses __backend__, research uses __research__ — same call,
        # one island, updated in place wherever it sits.
        for slot in [self._current] + self._queue:
            if slot is None or not cid or slot["call_id"] != cid:
                continue
            slot_ask = slot["kind"] in ("permission", "confirm")
            isl_ask = isl["kind"] in ("permission", "confirm")
            if slot_ask and isl_ask:
                # Same ask re-emitted (same kind + approval_hash):
                # refresh exact detail, keep the original 110s clock.
                # A DIFFERENT ask reusing the call_id queues separately
                # — an ask is never mutated into another action.
                if slot["kind"] == isl["kind"] and \
                        slot.get("approval_hash", "") == \
                        isl.get("approval_hash", ""):
                    seen = slot.get("_seen_at")
                    slot.update(isl)
                    if seen is not None:
                        slot["_seen_at"] = seen
                    self.changed.emit()
                    return
                continue
            seen = slot.get("_seen_at")
            started = slot.get("_started_at")
            slot.update(isl)    # resolved ask / ask supersedes tool /
            if started is not None:
                slot["_started_at"] = started
            elif isl["state"] == "running":
                slot["_started_at"] = time.monotonic()
            if isl["state"] != "running":
                slot["_ended_at"] = time.monotonic()
            else:
                slot.pop("_ended_at", None)
            #                     running->done: all update in place
            if isl_ask and seen is None:
                slot["_seen_at"] = isl["_seen_at"]
            elif not isl_ask:
                slot.pop("_seen_at", None)
                self._confirm_fns.pop(cid, None)
            if slot is self._current:
                self._last_activity = isl["title"] + (
                    f" — {isl['detail']}" if isl["detail"] else "")
                self._seq += 1  # re-trigger shake / expand animation
                self._schedule()
                if isl_ask:
                    self.permissionRequested.emit()
            self.changed.emit()
            return
        if self._current is None:
            self._show(isl)
        elif preempt and self._current["kind"] not in ("permission",
                                                       "confirm"):
            if self._current["state"] == "running":
                self._queue.insert(0, self._current)
            self._show(isl)
        elif isl["kind"] in ("permission", "confirm") \
                and self._current["kind"] not in ("permission", "confirm"):
            if self._current["state"] == "running":
                self._queue.insert(0, self._current)
            self._show(isl)
        elif self._current["kind"] in ("permission", "confirm",
                                       "data_card") \
                or self._current["state"] == "running":
            # data_card queues like a running event: the next tool
            # must not instantly replace the rows Mirza is reading
            # (asks above still preempt; direct taps still preempt).
            self._queue.append(isl)
            # Cap drops oldest NON-ask only. A permission/confirm ask
            # is NEVER dropped by the cap: a queue full of asks grows
            # past the cap until Mirza answers (or 110s expiry).
            while len(self._queue) > QUEUE_CAP:
                drop = next((q for q in self._queue
                             if q["kind"] not in ("permission", "confirm")),
                            None)
                if drop is None:
                    break
                self._queue.remove(drop)
            self.changed.emit()
        else:                               # done/error showing: replace
            self._show(isl)

    def _expire_current(self):
        self._current = None
        self._expiry.stop()
        if self._queue:
            self._show(self._queue.pop(0))
        else:
            self.changed.emit()

    def _ask_expired(self, isl, now=None):
        seen = isl.get("_seen_at") if isl else None
        return seen is not None and \
            ((time.monotonic() if now is None else now) - seen) * 1000 \
            >= PERMISSION_EXPIRY_MS

    def _expire_ask(self, isl):
        """Retire an unanswered ask at 110s with an explicit expired
        state (the backend pending approval dies at 120s; answering
        after that would silently do nothing while looking granted).
        No answer is written: nothing was approved."""
        self._confirm_fns.pop(isl["call_id"], None)
        what = "Confirm" if isl["kind"] == "confirm" else "Permission"
        self._show(island(
            "permission", f"{what} expired",
            "Not answered within 110 seconds — nothing was approved. "
            "Ask Grim again if you still want it.",
            "error", icon="error",
            call_id=f"__expired_{uuid.uuid4().hex[:8]}"))

    def _check_ask_expiry(self, now=None):
        """Tick-driven 110s expiry for current + queued asks. Queued
        asks age from when they were first seen, not from when they
        reach the front, matching the backend's 120s pending clock."""
        if self._preview:
            return
        now = time.monotonic() if now is None else now
        kept = []
        for q in self._queue:
            if q["kind"] in ("permission", "confirm") \
                    and self._ask_expired(q, now):
                self._confirm_fns.pop(q["call_id"], None)
                self._last_activity = "Permission expired (110s, " \
                    "not answered)"
            else:
                kept.append(q)
        if len(kept) != len(self._queue):
            self._queue = kept
            self.changed.emit()
        cur = self._current
        if cur and cur["kind"] in ("permission", "confirm") \
                and self._ask_expired(cur, now):
            self._expire_ask(cur)

    @Slot()
    def dismissIsland(self):
        if self._preview:
            return
        if self._current and self._current["kind"] == "permission":
            self.answerPermission("deny")
        elif self._current and self._current["kind"] == "confirm":
            self.answerConfirm(False)
        elif self._current:
            self._expire_current()

    # ---------- events ----------
    def _purge_state_islands(self):
        """Drop any legacy __state__ island (current/queued) so a
        voice row can never sit in front of queued tool events."""
        self._queue = [q for q in self._queue
                       if q.get("call_id") != "__state__"]
        if self._current and \
                self._current.get("call_id") == "__state__":
            self._current = None
            self._expiry.stop()
            if self._queue:
                self._show(self._queue.pop(0))

    def _on_event(self, ev):
        if not isinstance(ev, dict):
            return
        ts = ev.get("ts")
        if isinstance(ts, (int, float)) and not isinstance(ts, bool):
            delta = int((time.time() - ts) * 1000)
            if 0 <= delta < 60_000:
                self._latency_ms = delta
        if _s(ev.get("type")) == "backend":
            # Generation-tagged backend events: a stale stop/crash
            # event from a previous spawn must not clobber the
            # current backend's state/island.
            gen = _num(ev.get("generation"), 0, 10 ** 9, default=0)
            if gen and gen < self._event_generation:
                return
            self._event_generation = max(self._event_generation, gen)
        st = _s(ev.get("state"))
        # Voice-state rows: category "state" (current backend), or
        # the legacy shape an older backend emitted when the harness
        # coerced "state" -> "system" (call_id __state__, voice title).
        # Either way they sync orb/waveform/label ONLY — never queue
        # as islands, never overwrite/block a real tool event.
        _voice_title = _s(ev.get("title")).lower()
        if _s(ev.get("type")) == "island" and (
                _s(ev.get("category")) == "state"
                or (_s(ev.get("call_id")) == "__state__"
                    and _voice_title in ("listening", "thinking",
                                         "speaking", "working",
                                         "idle"))):
            if _voice_title in ("thinking", "speaking", "working"):
                self._state = _voice_title
            elif _voice_title in ("listening", "idle"):
                self._state = "listening" if self._backend else "off"
            self._purge_state_islands()
            self._note_state()
            self.changed.emit()
            return
        isl = map_event(ev)
        if st in ("listening", "thinking", "speaking", "working",
                    "idle", "off", "error", "muted"):
            # tool/research rows say "working"; their done row has no
            # state, so fall back to listening when the queue drains.
            if not (st == "working" and self._state == "speaking"):
                self._state = st
        if isl is not None:
            self._purge_state_islands()
            self._push(isl)
            if isl["state"] in ("done", "error") and self._backend \
                    and self._state == "working":
                self._state = "listening"
        self.changed.emit()

    def _tick(self):
        """Tail the island event file, partial-line safe: only
        complete (newline-terminated) lines are consumed; a
        half-written last line stays unread until its newline
        lands, never dropped. Robust to every file lifecycle:
        path re-resolved fresh each poll (GRIM_EVENTS_FILE / HOME
        shared with the backend), rotation (inode change),
        truncation (size shrink), delete+recreate, a rotate racing
        the read (fstat inode check), and huge backlogs (skip to a
        newline boundary, never mid-line). Each line is parsed in
        isolation; stale replayed rows (>5 min, e.g. a path switch
        to an old file) never resurrect dead islands."""
        if self._preview:
            return
        try:
            self._tick_count += 1
            self._check_ask_expiry()  # 110s expiry, even with no events
            if self._current and (self._current["state"] == "running"
                                  or self._current["kind"] in
                                  ("permission", "confirm")):
                self.changed.emit()   # elapsed / countdown ring tick
            if self._tick_count % 4 == 0 and self._backend:
                self._pool.start(_Job(self._read_mic_level,
                                      self._mic_level_done))
            path = events_file()
            if path != getattr(self, "_events_path", None):
                self._events_path = path
                self._events_pos, self._events_ino = 0, None
                self._events_fp = b""
            try:
                st = path.stat()
            except OSError:
                # Deleted / not created yet: forget position so the
                # recreated file is read from 0, not from a stale
                # offset into a different file.
                self._events_pos, self._events_ino = 0, None
                self._events_fp = b""
                return
            if st.st_ino != self._events_ino or \
                    st.st_size < self._events_pos:
                self._events_pos, self._events_ino = 0, st.st_ino
                self._events_fp = b""
            try:
                with open(path, "rb") as f:
                    fst = os.fstat(f.fileno())
                    if fst.st_ino != st.st_ino:
                        # Rotated between stat and open: re-tail
                        # the new file next poll.
                        self._events_pos, self._events_ino = 0, None
                        self._events_fp = b""
                        return
                    fp = getattr(self, "_events_fp", b"")
                    if self._events_pos and fp:
                        # Truncate+rewrite can regrow past the old
                        # offset on the same inode, looking exactly
                        # like an append. The bytes just before our
                        # offset must still match what we consumed;
                        # if not, this is a new file: restart at 0.
                        f.seek(self._events_pos - len(fp))
                        if f.read(len(fp)) != fp:
                            self._events_pos = 0
                            self._events_fp = b""
                    if fst.st_size == self._events_pos:
                        return
                    if fst.st_size - self._events_pos > 4 * 1024 * 1024:
                        self._events_pos = fst.st_size - 1024 * 1024
                        self._events_fp = b""
                    f.seek(self._events_pos)
                    data = f.read()
            except OSError:
                return
            prefix = b""
            if self._events_pos and data[:1] not in (b"", b"{", b"\n"):
                # Backlog skip landed mid-line: drop the partial
                # first line instead of feeding it to the parser.
                nl = data.find(b"\n")
                if nl < 0:
                    return
                prefix, data = data[:nl + 1], data[nl + 1:]
                self._events_pos += nl + 1
            cut = data.rfind(b"\n")
            if cut < 0:
                return                 # partial line only; wait
            self._events_pos += cut + 1
            self._events_ino = st.st_ino
            self._events_fp = (getattr(self, "_events_fp", b"")
                               + prefix + data[:cut + 1])[-64:]
            now = time.time()
            for line in data[:cut].split(b"\n"):
                try:
                    ev = parse_event_line(line)
                    if ev is None:
                        continue
                    ts = ev.get("ts")
                    if isinstance(ts, (int, float)) and \
                            not isinstance(ts, bool) and \
                            now - ts > 300:
                        continue       # stale replay, not live sync
                    self._on_event(ev)
                except Exception:
                    continue           # per-line isolation
        except Exception:
            pass                       # poll must never die

    # ---------- backend / mic / permission ----------
    def _on_backend_log(self, line):
        if QThread.currentThread() is not self.thread():
            self._sig_log.emit(line); return
        self._logs.append(clean(line, 140))
        del self._logs[:-200]
        self.changed.emit()

    def _on_backend_state(self, running, crashed, generation=0):
        if QThread.currentThread() is not self.thread():
            self._sig_state.emit(running, crashed, generation); return
        # Generation callback guard: a stale reader/stop callback
        # from a previous spawn must never clobber the current one.
        if generation and generation < self._state_generation:
            return
        self._state_generation = max(self._state_generation, generation)
        if running != self._backend and not self._preview:
            # session-allow is per backend session: a start or stop
            # transition clears it (duplicate callbacks do not, so a
            # grant made while running survives until the next stop)
            self._clear_session_flag()
        self._backend, self._crashed = running, crashed
        self._state = "listening" if running else ("error" if crashed else "off")
        self._last_activity = ("Listening — say a command" if running else
                               "Backend crashed" if crashed else "Grim is off")
        self.changed.emit()

    def _backend_result_island(self, ok, result, done_title,
                               fail_title="Grim backend failed"):
        """Stop/restart completion: success ONLY on a real success
        result — a stop timeout or exception is an error island,
        never a false "Grim stopped"."""
        r = _s(result)
        if ok and (r in ("", "stopped", "not running")
                   or r.startswith("started")):
            self._push(island("app", done_title, "", "done",
                              icon="power", call_id="__backend__"))
        else:
            self._push(island(
                "error", fail_title,
                clean(r, 140) or "Fix: open logs (tray → Open logs), "
                "then retry.", "error", icon="error",
                call_id="__backend__"))
        self.changed.emit()

    @Slot()
    def toggleBackend(self):
        if self._preview:
            return
        if getattr(self.controller, "stopping", False):
            # Stopping state: a start tap now must NOT spawn a
            # duplicate backend beside the one still terminating.
            self._state = "stopping"
            self._push(island("app", "Stopping Grim…",
                              "Wait for it to stop before starting again",
                              "running", icon="power",
                              call_id="__backend__"))
            self.changed.emit()
            return
        self._clear_session_flag()     # start AND stop end the session
        if self.controller.running:
            self._state = "stopping"
            self._push(island("app", "Stopping Grim…", "", "running",
                              icon="power", call_id="__backend__"))
            self.changed.emit()
            self._pool.start(_Job(
                self.controller.stop,
                lambda ok, r: self._backend_result_island(
                    ok, r, "Grim stopped", "Grim stop failed")))
        else:
            self._push(island("app", "Starting Grim…", "agent.py console",
                              "running", icon="power", call_id="__backend__"))
            result = _s(self.controller.start())
            if result == "stopping" or result.startswith("error"):
                self._backend_result_island(False, result, "Grim started",
                                            "Grim start failed")
            elif result == "already running":
                self._push(island("app", "Grim already running", "",
                                  "done", icon="power",
                                  call_id="__backend__"))

    @Slot()
    def restartBackend(self):
        if self._preview:
            return
        if getattr(self.controller, "stopping", False):
            self._push(island("app", "Stopping Grim…",
                              "Restart waits until the stop finishes",
                              "running", icon="power",
                              call_id="__backend__"))
            return
        self._clear_session_flag()
        self._state = "stopping" if self.controller.running else self._state
        self._pool.start(_Job(
            self.controller.restart,
            lambda ok, r: None if ok and _s(r).startswith(
                ("started", "restarted"))
            else self._backend_result_island(ok, r, "Grim restarted",
                                             "Grim restart failed")))

    def shutdown(self):
        """aboutToQuit hook: stop the backend so quitting the pill
        never orphans agent.py. Idempotent; preview never had one."""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._timer.stop()
        self._expiry.stop()
        if self._preview:
            return
        self._clear_session_flag()
        try:
            if self.controller.running:
                self.controller.stop(timeout=5)
        except Exception:
            pass

    @staticmethod
    def _parse_mic_level(out):
        """pactl get-source-volume -> 0..1 (first % wins), else None."""
        m = re.search(r"(\d{1,3})\s*%", out or "")
        if not m or (out or "").startswith("ERROR"):
            return None
        return max(0.0, min(1.0, int(m.group(1)) / 100.0))

    def _read_mic_level(self):
        return _run(["pactl", "get-source-volume", "@DEFAULT_SOURCE@"],
                    timeout=3)

    def _mic_level_done(self, ok, result):
        level = self._parse_mic_level(result) if ok else None
        self._mic_level_live = level is not None
        if level is not None:
            self._mic_level = level
        self.changed.emit()

    def _mic_state(self):
        return "yes" in _run(
            ["pactl", "get-source-mute", "@DEFAULT_SOURCE@"]).lower()

    @Slot()
    def toggleMic(self):
        if self._preview:
            return
        # rc-checked both ways: the set AND the readback must succeed
        # before claiming muted/unmuted (pactl failures carry rc != 0
        # and _run surfaces them as ERROR).
        out = _run(["pactl", "set-source-mute", "@DEFAULT_SOURCE@", "toggle"])
        readback = _run(["pactl", "get-source-mute", "@DEFAULT_SOURCE@"])
        if not readback.startswith("ERROR"):
            self._mic_muted = "yes" in readback.lower()
        if self._mic_muted:
            self._state = "muted"
        elif self._backend:
            self._state = "listening"
        if out.startswith("ERROR") or readback.startswith("ERROR"):
            self._push(island("error", "Mic toggle failed",
                              "Fix: check PipeWire/PulseAudio (pactl info), "
                              "then retry.", "error", icon="error"),
                       preempt=True)
        else:
            self._push(island("system",
                              "Mic muted" if self._mic_muted else "Mic on",
                              "", "done", icon="mic" if not self._mic_muted
                              else "mic-off"), preempt=True)
        self.changed.emit()

    @Slot(str)
    def setPermission(self, mode):
        if self._preview or mode not in ("once", "session", "full", "off", "autonomous"):
            return
        if mode == "autonomous":
            # Manual Island click + confirm dialog ONLY (Mirza).
            self._ask_confirm("🦾 AUTONOMOUS on karen? Free shell + root helper, "
                "OS-critical protected, shutdown/restart/pay phir bhi confirm. "
                "Kill switch: chota red dot / 'beast off'.",
                lambda: self._enable_autonomous())
            return
        try:
            self._set_permission(mode, announce=True,
                                 notify_backend=True)
        except Exception:
            self._push(island("error", "Permission change failed",
                              "Fix: check ~/.local/share/grim is "
                              "writable, then retry.", "error",
                              icon="error"), preempt=True)

    def _enable_autonomous(self):
        res=_s(self._perm().set_mode("autonomous", manual_island=True))
        if res.startswith("ERROR"): return res
        # Backend watcher resolves pending normal actions now.
        self._write_answer({"call_id": "", "answer": "mode_autonomous",
                            "approval_hash": "", "detail": ""})
        self.changed.emit(); return res
    @Slot()
    def killSwitch(self):
        if self._preview: return
        res=_s(self._perm().kill_switch())
        self._push(island("system","🛑 Kill switch",clean(res,90),"done",icon="shield"),preempt=True)
        self.changed.emit()
    def _set_permission(self, mode, announce, notify_backend=False):
        try: res = _s(self._perm().set_mode(mode, manual_island=(mode=="autonomous")))
        except TypeError: res = _s(self._perm().set_mode(mode))
        # Error check FIRST: core set_mode reports failure as an
        # "ERROR: ..." string, not an exception. On error, touch no
        # flag/file and announce no success — the mode did not change.
        if res.startswith("ERROR"):
            raise OSError(res)
        if mode == "session":
            if not self._write_session_flag():
                raise OSError("session flag write failed")
            self._sync_mode_files(mode)     # downgrade really downgrades
        elif mode == "full":
            self._sync_mode_files(mode)
            self._clear_session_flag()
        else:                               # once / off
            self._clear_session_flag()
            self._sync_mode_files(mode)
        # Verify from the files (the only mode truth): if they do not
        # show the requested mode, this was not a success.
        expected = "once" if mode == "off" else mode
        if self._perm_mode() != expected:
            raise OSError(f"permission mode files show "
                          f"{self._perm_mode()}, not {expected}")
        self._preview_perm = ""
        if notify_backend:
            # Settings/tray change: backend watcher applies it to
            # pending approvals immediately (session/full resolve
            # normal pendings, once revokes armed pendings) --
            # no stuck pending, no second yes.
            self._write_answer({"call_id": "",
                                "answer": f"mode_{mode}",
                                "approval_hash": "", "detail": ""})
        if announce:
            self._push(island("system", f"Permission: {mode.capitalize()}",
                              clean(res, 90), "done", icon="shield"),
                       preempt=True)
        self.changed.emit()
        return res

    # ---------- permission / confirm answers ----------
    def _rotate_answers(self):
        """Rotate island-answers.jsonl -> .jsonl.1 when oversized so
        it cannot grow without bound. The backend tail detects the
        shrink and re-reads from 0; answers are consumed promptly
        and stale answers never approve, so rotation loses nothing
        live. Best-effort: a rotation failure never blocks an answer."""
        try:
            if ANSWERS.stat().st_size <= ANSWERS_MAX_BYTES:
                return False
            ANSWERS.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(ANSWERS.parent, 0o700)
            os.replace(ANSWERS, ANSWERS.with_suffix(".jsonl.1"))
            fd = os.open(ANSWERS, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                         0o600)
            os.close(fd)
            return True
        except OSError:
            return False

    def _write_answer(self, answer):
        """Append to island-answers.jsonl (0600, rotated when
        oversized). The detail rides EXACTLY as shown on the island
        (already secret-redacted at island creation; no re-clean, no
        truncation). Returns success; callers must NOT expire the
        ask or apply side effects on failure — the backend never
        saw the answer."""
        self._rotate_answers()
        safe = {k: (redact_text(_s(v)) if k == "detail" else v)
                for k, v in answer.items()}
        return append_private_line(
            ANSWERS, json.dumps({"ts": time.time(), **safe}) + "\n")

    def _answer_failed(self, what):
        """Show an error island while RETAINING the unanswered ask
        queued behind it, so it returns for another try."""
        cur = self._current
        err = island("error", f"{what} failed",
                     "Fix: check ~/.local/share/grim is writable, "
                     "then answer again.", "error", icon="error",
                     call_id=f"__answer_error_{uuid.uuid4().hex[:8]}")
        if cur is not None:
            self._queue.insert(0, cur)
        self._show(err)

    @Slot(str)
    def answerPermission(self, mode):
        if self._preview:
            return
        cur = self._current
        if not cur or cur["kind"] != "permission":
            return
        if mode not in ("once", "session", "full", "deny"):
            return
        if self._ask_expired(cur):
            self._expire_ask(cur)   # 110s: never write a dead answer
            return
        # Once approves ONLY this exact pending hash (backend consumes
        # the answer); it must NOT change/downgrade the mode. Session
        # persists the expiring flag file the backend reads, without
        # clearing full access. Full persists via core.permissions.
        # Deny changes no mode; backend clears the pending approval.
        # Side effects first where they can fail; the answer write is
        # the commit point — on failure the ask stays, unexpired.
        # Session flag first (backend syncs it when consuming the
        # answer; rolled back if the answer write fails). Full is
        # persisted only AFTER the answer commits, so a failed write
        # can never leave a silent persistent full grant behind.
        if mode == "session" and not self._write_session_flag():
            self._answer_failed("Permission answer")
            return
        if not self._write_answer(
                {"call_id": cur["call_id"], "answer": mode,
                 "approval_hash": cur.get("approval_hash", ""),
                 "detail": cur["detail"]}):
            if mode == "session":
                self._clear_session_flag()   # roll back uncommitted grant
            self._answer_failed("Permission answer")
            return
        if mode == "full":
            try:
                self._set_permission("full", announce=False)
            except Exception:
                self._answer_failed("Full permission save")
                return
        self._last_activity = f"Permission: {mode}"
        self._expire_current()
        self.changed.emit()

    def _ask_confirm(self, label, fn, call_id=None):
        # Unique call_id per ask + fn bound to that id: a shutdown
        # confirm can never be mutated into a restart (or vice versa)
        # by a second request; the second queues behind the first.
        call_id = call_id or f"__confirm_{uuid.uuid4().hex[:12]}"
        self._confirm_fns[call_id] = fn
        self._push(island("permission", "Confirm", label, "running",
                          icon="shield", kind="confirm", call_id=call_id))
        return call_id

    @Slot(str)
    def requestSystemConfirm(self, action):
        if self._preview:
            return
        cmds = {"shutdown": (["systemctl", "poweroff"],
                             "Shutdown the system now?"),
                "restart": (["systemctl", "reboot"],
                            "Restart the system now?"),
                "pay": (None, "Confirm payment?")}
        if action in cmds:
            cmd, label = cmds[action]
            self._ask_confirm(label,
                              (lambda c=cmd: _run(c)) if cmd
                              else (lambda: "ok"))

    @Slot(bool)
    def answerConfirm(self, yes):
        if self._preview:
            return
        cur = self._current
        if not cur or cur["kind"] != "confirm":
            return
        if self._ask_expired(cur):
            self._expire_ask(cur)   # stale confirm never executes
            return
        if not self._write_answer(
                {"call_id": cur["call_id"],
                 "answer": "confirm" if yes else "cancel",
                 "detail": cur["detail"]}):
            self._answer_failed("Confirm answer")  # fn kept, ask kept
            return
        fn = self._confirm_fns.pop(cur["call_id"], None)
        label = cur["detail"]
        self._expire_current()
        if yes and fn is not None:
            run_id = f"__confirm_run_{uuid.uuid4().hex[:8]}"
            self._push(island("system", "Working…", label, "running",
                              icon="power", call_id=run_id),
                       preempt=True)   # direct user action: instant
            # rc check: _run returns "ERROR: ..." on nonzero exit, so
            # a failed systemctl is "Failed", never a false "Done".
            def _confirm_done(ok, r):
                failed = not ok or _s(r).startswith("ERROR")
                self._push(island(
                    "system", "Failed" if failed else "Done",
                    clean(r, 140) if r else label,
                    "error" if failed else "done",
                    icon="error" if failed else "power",
                    call_id=run_id), preempt=True)
            self._pool.start(_Job(fn, _confirm_done))

    @Slot(bool)
    def setTrayAvailable(self, available):
        """No system tray (GNOME without AppIndicator): the status panel
        shows the fallback note + actions instead of hiding them."""
        self._tray_available = bool(available)
        if not available:
            self._last_activity = ("Tray unavailable — click the pill "
                                   "for Grim actions")
        self.changed.emit()


    def _run_job(self, work, done, fail):
        """Worker-thread job; _push inside done/fail marshals back
        to the GUI thread via _sig_push."""
        self._pool.start(_Job(
            work, lambda ok, r: done(r) if ok else fail(r)))

    # ---------- ENV dialog (keys inside Grim, no folder paste) ----------
    @Slot()
    def openEnvSettings(self):
        """Gear / tray / long-press: masked status only, values
        never leave core.env_config unmasked into QML/logs."""
        try:
            from core.env_config import (config_env_path, masked_status,
                                         read_env_file)
            values = read_env_file(config_env_path())
            for k in ("LIVEKIT_URL", "LIVEKIT_API_KEY",
                      "LIVEKIT_API_SECRET", "GOOGLE_API_KEY",
                      "OPENWEATHER_API_KEY", "GMAIL_ADDRESS",
                      "GMAIL_APP_PASSWORD"):
                if os.environ.get(k, "").strip():
                    values[k] = os.environ[k]
            self._env_masked = masked_status(values)
        except Exception:
            self._env_masked = {}
        self._env_error = ""
        self._env_open = True
        self._status_open = False
        self.changed.emit()

    @Slot()
    def closeEnvSettings(self):
        self._env_open = False
        self._env_error = ""
        self.changed.emit()

    @Slot(str, str, str, str, str, str, str, bool)
    def saveEnv(self, url, api_key, api_secret, google_key,
                weather_key="", gmail_address="", gmail_password="",
                restart=False):
        """Save pasted keys to ~/.config/grim/.env (0600). Empty
        field = keep existing value (masked fields start blank)."""
        if self._preview:
            return
        try:
            from core.env_config import (config_env_path, read_env_file,
                                         save_env)
            values = read_env_file(config_env_path())
            for key, value in (("LIVEKIT_URL", url),
                               ("LIVEKIT_API_KEY", api_key),
                               ("LIVEKIT_API_SECRET", api_secret),
                               ("GOOGLE_API_KEY", google_key),
                               ("OPENWEATHER_API_KEY", weather_key),
                               ("GMAIL_ADDRESS", gmail_address),
                               ("GMAIL_APP_PASSWORD", gmail_password)):
                if str(value or "").strip():
                    values[key] = str(value).strip()
            save_env(values)
        except ValueError as e:
            self._env_error = clean(str(e), 200)
            self.changed.emit()
            return
        except Exception as e:
            self._env_error = clean(f"Save fail: {e}", 200)
            self.changed.emit()
            return
        self._env_open = False
        self._env_error = ""
        self._push(island("system", "ENV save ho gaya",
                          "~/.config/grim/.env (0600)", "done",
                          icon="shield"), preempt=True)
        if restart:
            self.restartBackend()

    # ---------- drag-drop onto the Island ----------
    @Slot("QVariantList", str)
    def handleDrop(self, urls, text):
        """File/link/text dropped on the pill: analyze in a worker,
        expand a data card, announce the Roman Urdu summary."""
        if self._preview:
            return
        url_list = [str(u) for u in (urls or [])]
        self._push(island("file", "Drop mil gaya, dekh raha hoon",
                          "", "running", icon="file",
                          call_id="__drop__"), preempt=True)

        def work():
            from core.drop_analyze import analyze_drop
            return analyze_drop(url_list, str(text or ""))

        def done(card):
            if not isinstance(card, dict):
                card = {"title": "Drop samajh nahi aaya", "rows": [],
                        "summary": "", "actions": [], "path": ""}
            self._drop = card
            rows = card.get("rows") or [
                {"key": "Summary", "value": card.get("summary", "")}]
            self._push(island("file", card.get("title") or "Drop",
                              card.get("summary", ""), "done",
                              icon="file", kind="data_card",
                              call_id="__drop__", rows=rows),
                       preempt=True)
            self._announce_drop(card)

        def fail(err):
            self._push(island("error", "Drop analyze fail",
                              clean(str(err), 140), "error",
                              icon="error", call_id="__drop__"),
                       preempt=True)
        self._run_job(work, done, fail)

    def _announce_drop(self, card):
        """Voice announce: backend event always; spd-say when the
        voice backend is off (it speaks for itself when running)."""
        summary = str(card.get("summary") or "")
        try:
            from frontend.backend_controller import emit_event
            emit_event("drop", summary, "done",
                       path=str(card.get("path") or ""),
                       kind=str(card.get("kind") or ""))
        except Exception:
            pass
        if summary and not self._backend:
            self._run_job(
                lambda: _run(["spd-say", "-r", "-10", summary[:220]],
                             timeout=15),
                lambda _r: None, lambda _e: None)

    @Slot(str)
    def dropAction(self, action):
        """Buttons inside the expanded drop card only."""
        if self._preview or not self._drop:
            return
        path = str(self._drop.get("path") or "")
        if action == "copy_path" and path:
            try:
                proc = subprocess.run(
                    ["xclip", "-selection", "clipboard"],
                    input=path, text=True, timeout=5)
                ok = proc.returncode == 0
            except Exception:
                ok = False
            self._push(island("file",
                              "Path copy ho gaya" if ok
                              else "Copy fail",
                              path, "done" if ok else "error",
                              icon="file"), preempt=True)
        elif action == "open" and path:
            out = _run(["xdg-open", path])
            ok = not out.startswith("ERROR")
            self._push(island("file",
                              "Open kar diya" if ok else "Open fail",
                              path, "done" if ok else "error",
                              icon="app"), preempt=True)
        elif action == "convert" and path:
            self._push(island(
                "convert", "Convert bolo Grim ko",
                f"Voice: 'is file ko png mein convert karo' — {path}",
                "done", icon="convert"), preempt=True)

    # ---------- status panel / tray helpers ----------
    @Slot()
    def toggleStatus(self):
        if self._current is not None:
            return                  # event owns the pill; click does nothing
        self._status_open = not self._status_open
        self.changed.emit()

    @Slot()
    def closeStatus(self):
        self._status_open = False
        self.changed.emit()

    @Slot(bool)
    def setReducedMotion(self, on):
        if self._preview:
            return
        self._reduced_motion = bool(on)
        self._save_config()
        self.changed.emit()

    @Slot(bool)
    def setAutostart(self, on):
        if self._preview:
            return
        p = AUTOSTART_FILE
        try:
            if on:
                p.parent.mkdir(parents=True, exist_ok=True)
                # Quoted Exec (spaces in the Grim path survive) +
                # --autostart-backend flag (login starts the backend,
                # not just an idle pill).
                p.write_text(
                    "[Desktop Entry]\nType=Application\nName=Grim\n"
                    f"Exec={self._desktop_exec(ROOT / 'run-grim.sh')} "
                    "--autostart-backend\n"
                    "X-GNOME-Autostart-enabled=true\n")
            elif p.exists():
                p.unlink()
        except OSError as e:
            self._push(island("error", "Autostart change failed",
                              clean(f"Fix: {e}", 140), "error",
                              icon="error"), preempt=True)
        self.changed.emit()

    @Slot()
    def openLogs(self):
        if self._preview:
            return
        log = EVENTS.parent / "frontend.log"
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(log.parent, 0o700)
            fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write("\n".join(self._logs[-200:]) or
                        "(no backend log lines yet)\n")
            os.chmod(log, 0o600)
        except OSError as e:
            # No false success: the log file was never written.
            self._push(island("error", "Logs failed",
                              clean(f"Fix: could not write {log}: {e}",
                                    140), "error", icon="error"),
                       preempt=True)
            return
        out = _run(["xdg-open", str(log)])
        if out.startswith("ERROR"):
            self._push(island("error", "Logs open failed",
                              clean(f"Fix: {out} — log is at {log}", 160),
                              "error", icon="error"), preempt=True)
            return
        self._push(island("file", "Logs opened", str(log), "done",
                          icon="file"), preempt=True)

    # ---------- preview seeds (screenshot only, no backend) ----------
    @staticmethod
    def _taxonomy_seed(tool, args, detail, state="running",
                       progress=-1, done=-1, total=-1, value=-1):
        pres = presentation_for_tool(tool, args)
        return island(pres["category"],
                      pres["done_title"] if state == "done"
                      else pres["title"], detail, state,
                      progress=progress, done=done, total=total,
                      value=value, icon=pres["icon"], tool=tool,
                      accent=pres["accent"], animation=pres["animation"],
                      progress_style=pres["progress_style"],
                      dept=pres["dept"], done_title=pres["done_title"],
                      fail_title=pres["fail_title"], phase=pres["phase"])

    def seed_preview(self, name):
        self._preview = True
        self._backend, self._mic_muted = True, False
        self._state = "listening"
        self._preview_perm = "session"
        self._last_activity = "Listening — say a command"
        self._logs = ["grim: session started", "grim: listening on mic",
                      "tool: research(query=best debian distro)"]
        self._latency_ms = 84
        self._mic_level, self._mic_level_live = 0.62, True
        if name in ("status", "autonomous"):
            self._status_open = True
            self._tray_available = True  # Mirza case: tray exists
            self._preview_perm = ("autonomous" if name == "autonomous"
                                  else "full")
        if name == "listening":
            self._state = "listening"
        elif name == "thinking":
            self._state = "thinking"
        seeds = {
            "idle": None,
            "listening": None,
            "thinking": island(
                "state", "Thinking", "Planning the next step…",
                "running", icon="system", tool="planner"),
            "plan": island(
                "system", "Plan wave 2 of 3",
                "Open VLC + set volume 40 — 2 steps running",
                "running", progress=66, done=2, total=3,
                icon="routine", tool="plan_task"),
            "done": island(
                "file", "Folder created", "~/Desktop/Grim-2026",
                "done", icon="folder", tool="file_action",
                duration_ms=420),
            "searching": island(
                "web", "Searching the web",
                "“best debian distro 2026” — 5 of 8 sites read",
                "running", progress=62, done=5, total=8, icon="globe"),
            "folder": island(
                "file", "Folder created", "~/Documents/Projects/Grim-2026",
                "done", icon="folder"),
            "permission": island(
                "permission", "Permission needed",
                "Grim wants to delete ~/Downloads/old-backup.zip",
                "running", icon="shield", kind="permission",
                call_id="preview", approval_hash="0" * 64),
            "error": island(
                "convert", "Convert failed",
                "Fix: install ffmpeg — sudo apt install ffmpeg — then retry.",
                "error", icon="error"),
            # per-feature taxonomy previews (12 varied states)
            "wifi": self._taxonomy_seed(
                "department_action", {"dept_id": "NET-02"},
                "NET-02 · 14 networks found nearby", progress=45),
            "cpu": self._taxonomy_seed(
                "department_action", {"dept_id": "HW-02"},
                "i5-11500H · 12 threads · 62°C"),
            "git": self._taxonomy_seed(
                "department_action", {"dept_id": "DEV-11"},
                "grim-voice-agent · 3 files changed"),
            "vault": self._taxonomy_seed(
                "vault_action", {"action": "unlock"},
                "unlock · fingerprint or password"),
            "convert": self._taxonomy_seed(
                "convert_file", {"path": "galaxy.jpg",
                                 "target_format": "png"},
                "galaxy.jpg → png", progress=70),
            "screenshot": self._taxonomy_seed(
                "system_action", {"action": "screenshot"},
                "~/grim-downloads/screenshot.png", state="done"),
            "bluetooth": self._taxonomy_seed(
                "department_action", {"dept_id": "BT-03"},
                "BT-03 · pairing headphones…"),
            "printer": self._taxonomy_seed(
                "department_action", {"dept_id": "PRN-03"},
                "PRN-03 · 2 jobs in queue", progress=50,
                done=1, total=2),
            "docker": self._taxonomy_seed(
                "department_action", {"dept_id": "VM-05"},
                "VM-05 · 4 containers running"),
            "backup": self._taxonomy_seed(
                "department_action", {"dept_id": "FS-18"},
                "FS-18 · ~/Documents → grim-backup", progress=38,
                done=38, total=100),
            "brightness": self._taxonomy_seed(
                "system_action", {"action": "brightness", "target": "70"},
                "70%", value=70),
            "youtube": self._taxonomy_seed(
                "browser_action", {"action": "yt_play",
                                   "target": "Karan Aujla — latest"},
                "Karan Aujla — latest · Grim browser"),
        }
        isl = seeds.get(name)
        if isl is None and ":" in name:
            # cap:NET-02 / tool:web_research — any of the 474 faces
            kind, _, fid = name.partition(":")
            if kind == "cap":
                isl = self._taxonomy_seed(
                    "department_action", {"dept_id": fid.upper()},
                    "", progress=55)
            elif kind == "tool":
                isl = self._taxonomy_seed(fid, {}, "", progress=55)
            if isl is not None:
                ph = isl["phase"]
                isl["detail"] = (f"{ph['feature_id']} · {ph['pattern']}"
                                 f" · {ph['duration_ms']}ms"
                                 f" · {ph['easing']}")
        if isl:
            if isl["kind"] in ("permission", "confirm"):
                isl["_seen_at"] = time.monotonic() - 18
            isl["_started_at"] = time.monotonic() - 2.4
            self._show(isl)
        self.changed.emit()
