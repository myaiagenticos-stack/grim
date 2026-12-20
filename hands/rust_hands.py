"""Unified Rust hands entry 🦀 — ONE wrapper interface for both
tested Rust binaries, Python fallback per feature.

Language architecture (2026-12-18): agent.py + core/harness.py are
Python; desktop/files/system hands prefer Rust; browser/web/vault/
converter stay Python (rich ecosystems, no speed need).

GUARD RULE (Fix Round B + Chief C): click/click_name/double_click/
type/key/launch/volume/focus/close/scroll/clipboard ALWAYS route
through Python x11_hands guards (exact coord-source proof + bounds
cap, focus-before-type/key exact-id + tab refusal, strict key
validation, launch alias/discovery + scheme checks, relative
volume, verified focus/close, scroll focus-abort, clipboard
readback). The Rust binary must never bypass those guards, even
when present. Rust serves ONLY media (no Python guard to bypass);
if it fails, the Python fallback receives the same arguments.

MERGE PLAN (next Rust round, not this one — do not break tested
binaries): single crate rust/grim-hands with subcommands
`grim-hands desktop|files|system <action> ...`, internal modules
desktop.rs / files.rs / system.rs ported from grim-x11-hands +
grim-files, one build.sh, one prebuilt binary. Until then this
wrapper is the single interface: desktop_action()/snapshot() ->
Python guards (+ Rust media/scroll/clipboard), file_action() ->
files_hands (grim-files find only + Python), binaries() reports
both. Callers must use this wrapper, never binary paths directly."""
import os, shutil, subprocess
from hands import x11_hands
_HERE = os.path.dirname(os.path.abspath(__file__))
_CANDIDATES = [os.getenv("GRIM_X11_BIN"), shutil.which("grim-x11-hands"),
               os.path.expanduser("~/.local/bin/grim-x11-hands"),
               os.path.join(_HERE, "..", "rust", "grim-x11-hands", "grim-x11-hands-linux-x86_64"),
               os.path.join(_HERE, "..", "rust", "grim-x11-hands", "target", "release", "grim-x11-hands")]
BIN = next((c for c in _CANDIDATES if c and os.path.isfile(c) and os.access(c, os.X_OK)), None)

def available() -> bool:
    return bool(BIN and os.path.isfile(BIN) and os.access(BIN, os.X_OK))

def _rust(*args: str) -> str:
    env = dict(os.environ, DISPLAY=os.getenv("DISPLAY", ":0"))
    try:
        r = subprocess.run([BIN, *args], capture_output=True, text=True, timeout=30, env=env)
    except subprocess.TimeoutExpired:
        # It may already have acted (media toggle / scroll): the
        # caller must NOT repeat a non-idempotent action.
        return ("ERROR: rust hands timed out after 30s "
                "(action may have run; not repeating)")
    except OSError as e:
        # Spawn failure: binary never ran, Python fallback is safe.
        return f"ERROR: rust hands failed: {e}"
    out = (r.stdout or "").strip()
    if r.returncode != 0:
        return out if out.startswith("ERROR") else f"ERROR: rust hands exited {r.returncode}: {(r.stderr or out).strip()[:300]}"
    return out or (r.stderr or "").strip()

def snapshot() -> str:
    # Python snapshot carries AT-SPI bounds/centers + health cause;
    # the Rust binary's snapshot predates that and caused blind clicks.
    return x11_hands.snapshot()

def _normalize_action(action: str) -> str:
    """'click-xy' == 'click_xy' == 'Click XY' == 'click__xy'."""
    a = str(action or "").strip().lower().replace("-", "_").replace(" ", "_")
    while "__" in a:
        a = a.replace("__", "_")
    return a.strip("_")

# Actions that must go through Python guards, never the Rust binary.
_PYTHON_GUARDED = {"focus", "close", "close_all_folders", "close_folders",
                   "click_name", "click_xy", "click", "double_click",
                   "type", "key", "launch", "volume", "scroll",
                   "clipboard_set", "clipboard_get"}
# day-2/chief-C: scroll needs window geometry + focus abort,
# clipboard_set needs readback verify, clipboard_get needs exact
# unstripped text + truncation — Rust bypassed all three.
# Remaining Rust-served actions (Python fallback on binary failure).
_RUST_ACTIONS = {"media"}

def _scroll_dispatch(target, text, window):
    """scroll target=window title or direction; text may carry the
    direction ('up'/'down') or amount when target is the title.
    x11_hands.scroll does focus-abort + centre validation."""
    tgt = str(target or "").strip()
    txt = str(text or "").strip()
    if tgt.lower() in ("up", "down"):
        amount = int(txt) if txt.isdigit() else 5
        return x11_hands.scroll(tgt.lower(), amount, window=window)
    if txt.lower() in ("up", "down"):
        return x11_hands.scroll(txt.lower(), target=tgt, window=window)
    amount = int(txt) if txt.isdigit() else 5
    return x11_hands.scroll("down", amount, target=tgt, window=window)

def _python_dispatch(a, target, text, x, y, source, window,
                     bounds=None, ref=""):
    """Python x11_hands with source/window passed through.
    Conventions (agent.py): click target=coord source, type
    target=window title, key target=combo + text=window title.
    Explicit source=/window= kwargs win over those conventions."""
    click_source = source or target
    click_kw = {}
    if bounds is not None:
        click_kw["bounds"] = bounds
    if ref:
        click_kw["ref"] = ref
    type_window = window or target
    key_window = window or text
    fn = {"focus": lambda: x11_hands.focus_window(target),
          "close": lambda: x11_hands.close_window(target),
          "close_all_folders": lambda: x11_hands.close_all_folders(),
          "close_folders": lambda: x11_hands.close_all_folders(),
          "click_name": lambda: x11_hands.click_by_name(target),
          "click_xy": lambda: x11_hands.click(
              x, y, source=click_source, **click_kw),
          "click": lambda: x11_hands.click(
              x, y, source=click_source, **click_kw),
          "double_click": lambda: x11_hands.double_click(
              x, y, source=click_source, **click_kw),
          "type": lambda: x11_hands.type_text(text, window=type_window),
          "key": lambda: x11_hands.press_key(target, window=key_window),
          "launch": lambda: x11_hands.launch_app(target),
          "volume": lambda: x11_hands.volume(target),
          "media": lambda: x11_hands.media(
              _normalize_action(target).replace("_", "-")),
          "scroll": lambda: _scroll_dispatch(target, text, window),
          "clipboard_get": x11_hands.clipboard_get,
          "clipboard_set": lambda: x11_hands.clipboard_set(text)}.get(a)
    return fn() if fn else f"ERROR: unknown action {a}"

def action(action: str, target: str = "", text: str = "", x: int = -1,
           y: int = -1, source: str = "", window: str = "",
           bounds=None, ref: str = "") -> str:
    target, text = target or "", text or ""
    a = _normalize_action(action)
    if a in _PYTHON_GUARDED:
        return _python_dispatch(a, target, text, x, y, source, window,
                                bounds=bounds, ref=ref)
    if a not in _RUST_ACTIONS:
        return f"ERROR: unknown action {action}"
    # Validate before Rust so a bad target never reaches either path.
    if a == "media" and _normalize_action(target).replace("_", "-") \
            not in ("play-pause", "next", "previous", "stop"):
        return "ERROR: media action must be play-pause/next/previous/stop"
    if not available():
        return _python_dispatch(a, target, text, x, y, source, window)
    mapping = {"media": ["media", _normalize_action(target).replace("_", "-")]}
    args = [str(v).replace("\x00", "") for v in mapping[a]]
    out = _rust(*args)
    if out.startswith("ERROR"):
        # Fallback ONLY when safe: spawn failure (binary never ran)
        # or an idempotent action (clipboard get/set). Media
        # play-pause/next and scroll are non-idempotent — if Rust
        # timed out / exited nonzero it may already have acted, and
        # repeating would toggle/skip/scroll twice.
        spawn_failed = out.startswith("ERROR: rust hands failed")
        idempotent = False  # media only: never repeat a toggle/skip
        if spawn_failed or idempotent:
            return _python_dispatch(a, target, text, x, y, source, window)
        return out + " (not repeated via Python: non-idempotent action)"
    return out

def action_python(action, target="", text="", x=-1, y=-1,
                  source="", window="", bounds=None, ref=""):
    return _python_dispatch(_normalize_action(action), target or "",
                            text or "", x, y, source, window,
                            bounds=bounds, ref=ref)


# ---------- unified interface (single entry for all Rust hands) ----------
def desktop_action(action: str, target: str = "", text: str = "",
                   x: int = -1, y: int = -1, source: str = "",
                   window: str = "", bounds=None, ref: str = "") -> str:
    """Desktop/window action via Python guards (Rust only for
    media). bounds/ref carry the click coord proof through."""
    return globals()["action"](action, target, text, x, y,
                               source=source, window=window,
                               bounds=bounds, ref=ref)


def file_action(action_name: str, target: str = "", dest: str = "",
                **kw) -> str:
    """File action via files_hands (Python; grim-files find only)."""
    from hands import files_hands
    return files_hands.action(action_name, target, dest, **kw)


def binaries() -> dict:
    """Status of both Rust binaries behind this wrapper."""
    from hands import files_hands
    return {"grim-x11-hands": BIN if available() else None,
            "grim-files": files_hands.BIN if files_hands.available()
            else None,
            "merged_grim_hands": None}  # merge plan in module docstring
