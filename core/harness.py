"""Grim's own lightweight harness ♾️💀 — no external agent harness.

One deterministic core for everything that is not a direct hand:
- tool registry + executor (sync + async), permission-gate integrated
  (core.permissions is the ONLY gate; model cannot self-approve)
- event bus emitting island events {type:"island", category, title,
  detail, state, progress, done, total, value, call_id} for the UI
- direct shell executor: allowlisted argv only, never a shell,
  home cwd, env allowlist (no Grim secrets), timeout + process-group
  kill, output cap + redaction, post-condition verification.
  ONLY shutdown/restart/pay always confirm (even in FULL); FULL
  given once never asks again for anything else. A pending action
  stores its exact callable/args: Mirza's yes auto-retries it in
  the harness itself (no model re-call), the result is queued for
  the model/next turn + island/diary, and a duplicate call returns
  the executed result instead of re-asking or re-running.

Free-form natural language is NOT executed blindly: a task either maps
to a known safe intent / allowlisted command, or Grim says exactly
which direct tool to use instead. No blaming "the shell".
"""
import asyncio
import contextvars
import difflib
import copy
import hashlib
import inspect
import json
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time
import unicodedata

from core.permissions import Permissions, is_always_confirm
from core.state import context as _session_context
from core.state import metrics as _metrics
from core.state import resolve_friendly_path as _resolve_friendly_path
from core.state import undo_log as _undo_log

perms = Permissions()  # the single permission gate for the whole agent

OUTPUT_CAP = 4000
DEFAULT_TIMEOUT = 120

# ------------------------------------------------------------------ events
# "state" = voice-state sync rows (listening/thinking/speaking).
# It MUST stay a category of its own: when it was missing here,
# emit_island coerced voice rows to category "system", the bridge
# no longer recognised them as state-only, and a running
# Thinking/Listening island sat current for 90s while every real
# tool event queued (and was dropped) behind it — live bug:
# "only thinking/listening seen, tool animations never show".
ISLAND_CATEGORIES = ("web", "file", "app", "system", "convert", "vault",
                     "reminder", "permission", "error", "state")

_SECRET_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])((?:[A-Za-z0-9]+_)*"
    r"(?:API_KEY|APIKEY|SECRET_KEY|ACCESS_KEY|PRIVATE_KEY|SECRET|TOKEN|"
    r"PASSWORD|PASSWD|PASSPHRASE|PASSCODE|CREDENTIALS?|AUTH|OTP|PIN)"
    r"(?:_[A-Za-z0-9]+)*)\s*[:=]\s*\S+"
    r"|\b(password|passphrase|secret|token|api[_-]?key|otp)\b"
    r"\s*[:=]\s*\S+|\bBearer\s+\S+")


def scrub_text(value, limit=120) -> str:
    """Redact secret-looking values; truncate. Safe for UI/diary."""
    text = str(value if value is not None else "").strip()
    text = _SECRET_RE.sub(
        lambda m: ((m.group(1) or m.group(2)) + "=***")
        if (m.group(1) or m.group(2)) else "Bearer ***", text)
    try:
        from core.diary import redact
        text = redact(text)
    except Exception:
        pass
    return text[:limit] + ("…" if len(text) > limit else "")


def _basename(path) -> str:
    return os.path.basename(str(path or "").rstrip("/")) or str(path or "")


# Shared result-error classification: harness island-done AND agent
# tool/diary events MUST use this one tuple (agent imports it), so a
# "Vault error:"/"Conversion failed:"/"Could not..."/"FAILED..."/None
# result can never paint a green done island in one place and an
# error in another.
ERROR_RESULT_PREFIXES = (
    "ERROR", "BLOCKED", "FAILED", "❌", "SKIP:", "SKIP ",
    "PASSWORD_REQUIRED", "Vault error",
    "Vault not set up", "Web research failed", "Could not",
    "Conversion failed", "Wrong password",
    "Fingerprint unlock failed", "Unknown", "File not found",
    "Brave not found", "No window matching", "Update check failed",
    "Refused", "Nothing", "None")


def is_error_result(result) -> bool:
    """True for None and any ERROR_RESULT_PREFIXES result string."""
    if result is None:
        return True
    return str(result).strip().startswith(ERROR_RESULT_PREFIXES)


def island_for_tool(tool: str, args: dict | None = None) -> dict:
    """Tool call -> full Island presentation (core.island_events
    taxonomy: icon/accent/animation/progress_style/done+fail titles
    per tool, department and capability — no generic fallback for
    known tools). Detail privacy lives in the taxonomy."""
    from core.island_events import presentation_for_tool
    info = presentation_for_tool(tool, args or {})
    info["detail"] = scrub_text(info.get("detail") or "", 140)
    info["value"] = scrub_text(info.get("value") or "", 40)
    return info

class EventBus:
    """Tiny pub/sub. emitter(kind, message, state, progress, **extra)
    is the events.jsonl writer (agent injects frontend emit_event)."""

    def __init__(self, emitter=None):
        self.emitter = emitter
        self._subs = []
        self._lock = threading.Lock()

    def subscribe(self, fn):
        with self._lock:
            self._subs.append(fn)
        return fn

    def publish(self, event: dict) -> dict:
        with self._lock:
            subs = list(self._subs)
        for fn in subs:
            try:
                fn(event)
            except Exception:
                pass  # a broken listener must never break a tool
        return event

    def emit_island(self, category, title, detail="", state="working",
                    progress=-1, done=0, total=0, value="",
                    call_id="", tool="", duration_ms=-1, icon="",
                    accent="", animation="", progress_style="",
                    done_title="", fail_title="", dept="",
                    presentation=None, phase=None,
                    approval_hash="") -> dict:
        if presentation:  # taxonomy dict fills any unset field
            icon = icon or presentation.get("icon", "")
            accent = accent or presentation.get("accent", "")
            animation = animation or presentation.get("animation", "")
            progress_style = progress_style or \
                presentation.get("progress_style", "")
            done_title = done_title or presentation.get("done_title", "")
            fail_title = fail_title or presentation.get("fail_title", "")
            dept = dept or presentation.get("dept", "")
            phase = phase or presentation.get("phase")
        if category not in ISLAND_CATEGORIES:
            category = "system"
        # Canonical island states on the wire: running|done|error|
        # waiting. "working" was the old spelling — the bridge
        # coerced it, but every consumer had to know; emit running.
        state = {"working": "running", "started": "running",
                 "complete": "done", "completed": "done",
                 "failed": "error", "failure": "error"}.get(
                     str(state or "running").strip().lower(),
                     str(state or "running").strip().lower())
        if state not in ("running", "done", "error", "waiting"):
            state = "running"
        if tool and not (isinstance(phase, dict) and phase):
            # EVERY tool start/done/error carries its per-feature
            # phase, even when a caller forgot presentation=.
            try:
                pres = island_for_tool(tool, {})
                icon = icon or pres.get("icon", "")
                accent = accent or pres.get("accent", "")
                animation = animation or pres.get("animation", "")
                progress_style = progress_style or \
                    pres.get("progress_style", "")
                done_title = done_title or pres.get("done_title", "")
                fail_title = fail_title or pres.get("fail_title", "")
                dept = dept or pres.get("dept", "")
                phase = pres.get("phase")
            except Exception:
                pass
        if not (isinstance(phase, dict) and phase):
            try:
                from core.island_events import phase_signature
                phase = phase_signature(
                    f"tool:{tool}" if tool else f"category:{category}",
                    accent or "#a78bfa", dept)
            except Exception:
                phase = {}
        event = {"type": "island", "category": category,
                 "title": scrub_text(title, 80),
                 "detail": scrub_text(detail, 140), "state": state,
                 "progress": progress, "done": int(done or 0),
                 "total": int(total or 0), "value": scrub_text(value, 40),
                 "call_id": str(call_id or ""),
                 "tool": scrub_text(tool, 48),
                 "duration_ms": int(duration_ms),
                 "icon": scrub_text(icon, 32),
                 "accent": scrub_text(accent, 16),
                 "animation": scrub_text(animation, 16),
                 "progress_style": scrub_text(progress_style, 16),
                 "done_title": scrub_text(done_title, 80),
                 "fail_title": scrub_text(fail_title, 80),
                 "dept": scrub_text(dept, 16),
                 "phase": phase if isinstance(phase, dict) else {}}
        if approval_hash:
            # Exact pending hash (agent rewrites internal -> HMAC
            # alias); without it the island could bind the wrong
            # action when several approvals are queued.
            event["approval_hash"] = str(approval_hash)
        self.publish(event)
        if self.emitter is not None:
            try:
                extra = {"approval_hash": event["approval_hash"]} \
                    if event.get("approval_hash") else {}
                self.emitter("island", event["title"], state=state,
                             progress=progress, category=category,
                             title=event["title"], detail=event["detail"],
                             done=event["done"], total=event["total"],
                             value=event["value"], call_id=event["call_id"],
                             tool=event["tool"],
                             duration_ms=event["duration_ms"],
                             icon=event["icon"], accent=event["accent"],
                             animation=event["animation"],
                             progress_style=event["progress_style"],
                             done_title=event["done_title"],
                             fail_title=event["fail_title"],
                             dept=event["dept"],
                             phase=event["phase"], **extra)
            except Exception:
                pass
        return event

    def emit_island_data(self, title, rows, category="", icon="",
                         accent="", tool="", args=None, dept="",
                         feature_id="", call_id="", detail="",
                         presentation=None) -> dict | None:
        """Data-card island event {type:"island", kind:"data_card",
        rows:[{key,value}]} — fetched data SHOWN in the Dynamic
        Island pill, not only spoken (Mirza live bug: Grim denied
        the Island exists). Rows capped/redacted in
        core.island_events.build_data_card; category/icon/accent/
        phase from the taxonomy. Empty rows -> no event (None), so
        a card never renders blank."""
        from core.island_events import build_data_card
        event = build_data_card(
            title, rows, category=category, icon=icon, accent=accent,
            tool=tool, args=args, dept=dept, feature_id=feature_id,
            call_id=call_id, detail=detail, presentation=presentation)
        if not event["rows"]:
            return None
        self.publish(event)
        if self.emitter is not None:
            try:
                self.emitter(
                    "island", event["title"], state="done", progress=100,
                    category=event["category"], title=event["title"],
                    detail=event["detail"], done=1, total=1, value="",
                    call_id=event["call_id"], tool=event["tool"],
                    duration_ms=-1, icon=event["icon"],
                    accent=event["accent"], animation=event["animation"],
                    progress_style=event["progress_style"],
                    done_title=event["done_title"],
                    fail_title=event["fail_title"], dept=event["dept"],
                    phase=event["phase"], island_kind="data_card",
                    rows=event["rows"])
            except Exception:
                pass
        return event


bus = EventBus()


# ---------------------------------------------------------- data cards
# Auto-emit: network/IP/research results are SHOWN as an Island data
# card automatically, then spoken as a summary. Generic rule: a
# data-bearing tool whose result carries >=2 "Key: value" (or
# numbered/bullet) lines gets a card; NET-04/05/06 (IP/DNS/routes)
# need only 1 row (DNS is a single line). Errors/confirms never card.
DATA_CARD_TOOLS = ("department_action", "system_api", "web_research",
                   "web_read", "weather", "gmail_action")
_DATA_CARD_TITLES = {"NET-04": "IP addresses", "NET-05": "DNS servers",
                     "NET-06": "Routes / gateway",
                     "web_research": "Research results",
                     "web_read": "Page data",
                     "weather": "Weather", "gmail_action": "Gmail"}


def emit_island_data(title, rows, **kwargs) -> dict | None:
    """Module-level data-card emit on the shared bus (see
    EventBus.emit_island_data)."""
    return bus.emit_island_data(title, rows, **kwargs)


def maybe_emit_data_card(tool, args, result, call_id="") -> dict | None:
    """Result -> Island data card when it carries fetched data.

    Clean hook for both result paths: harness _island_done (registry
    tools) and agent._emit_tool_event (voice tools). Returns the
    emitted event or None; never raises into a tool result."""
    try:
        if tool not in DATA_CARD_TOOLS or result is None:
            return None
        text = str(result)
        if is_error_result(text) or text.startswith(
                ("CONFIRM_REQUIRED", "PASSWORD_REQUIRED")):
            return None
        a = args if isinstance(args, dict) else {}
        dept_id = str(a.get("dept_id") or a.get("department")
                      or a.get("id") or "").strip().upper()
        from core.island_events import parse_data_rows
        rows = parse_data_rows(text, tool=tool)
        minimum = 1 if dept_id in ("NET-04", "NET-05", "NET-06") else 2
        if len(rows) < minimum:
            return None
        info = island_for_tool(tool, a)
        title = _DATA_CARD_TITLES.get(dept_id) \
            or _DATA_CARD_TITLES.get(tool) \
            or info.get("done_title") or info.get("title") or "Data"
        if tool == "web_research" and text.lstrip().startswith(
                "Latest headlines"):
            title = "Latest headlines"
        return bus.emit_island_data(
            title, rows, tool=tool, args=a, dept=dept_id,
            presentation=info,
            call_id=f"{call_id}:data" if call_id else "")
    except Exception:
        return None  # a card must never break the tool result

# ------------------------------------------------------------------ registry
class ToolSpec:
    __slots__ = ("name", "description", "handler", "category",
                 "permission_action")

    def __init__(self, name, description, handler, category="system",
                 permission_action="gui_action"):
        self.name, self.description, self.handler = name, description, handler
        self.category, self.permission_action = category, permission_action


_registry: dict[str, ToolSpec] = {}
_registry_lock = threading.Lock()


def register_tool(name, handler, description="", category="system",
                  permission_action="gui_action") -> ToolSpec:
    spec = ToolSpec(name, description, handler, category, permission_action)
    with _registry_lock:
        _registry[name] = spec
    return spec


def get_tool(name):
    with _registry_lock:
        return _registry.get(name)


def list_tools() -> list[dict]:
    with _registry_lock:
        return [{"name": s.name, "description": s.description,
                 "category": s.category,
                 "permission_action": s.permission_action}
                for s in sorted(_registry.values(), key=lambda s: s.name)]


def _canonical(value) -> str:
    """Full, type-tagged canonical form. No truncation/masking: two
    different payloads must never share an approval (old key masked
    text/content and cut values at 200 chars -> collisions)."""
    if isinstance(value, dict):
        inner = ",".join(json.dumps(str(k)) + ":" + _canonical(value[k])
                         for k in sorted(value, key=str))
        return "{" + inner + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_canonical(v) for v in value) + "]"
    if isinstance(value, (set, frozenset)):
        return "{" + ",".join(sorted(_canonical(v) for v in value)) + "}"
    return type(value).__name__ + ":" + json.dumps(
        value, ensure_ascii=False, default=repr, sort_keys=True)


def _approval_key(name, kwargs) -> str:
    digest = hashlib.sha256(
        _canonical(kwargs or {}).encode("utf-8", "surrogatepass")
    ).hexdigest()
    return f"harness:{name}:sha256:{digest}"


# Model-supplied kwargs that must NEVER reach a handler through the
# registry: approved/runner would bypass the permission gate / inject
# a fake executor (e.g. shell_task approved=True runner=<evil>).
# timeout is stripped too: it is an executor control (validated +
# clamped below), forwarded only to handlers that declare it.
# approval_token is captured by the executor BEFORE cleaning and
# checked against Mirza's already-granted approval -- it is never
# forwarded to a handler that does not declare it, and alone (no
# voice yes / island tap) it grants nothing.
_RESERVED_KWARGS = {"approved", "runner", "call_id", "timeout",
                    "approval_token"}


def _clean_kwargs(kwargs) -> dict:
    return {k: v for k, v in (kwargs or {}).items()
            if k not in _RESERVED_KWARGS}


# ---------------------------------------------------------------- anti-loop
# Day-2 diary bug: scroll retried x14. Same tool + same args failing
# 2x -> the 3rd identical call is BLOCKED before it runs.
# Chief audit A: streaks are PER-KEY (alternating A/B/A/B failures
# still block; a different call no longer erases another key's
# streak), each key expires on its own window, and anti_loop_check
# is PURE — checking never mutates state (a check for key B must not
# reset key A, and repeated checks are idempotent).
# CONFIRM_REQUIRED / PASSWORD_REQUIRED are "waiting for Mirza",
# never failures. SKIP counts as a failure outcome (unavailable:
# identical retry cannot help). The registry executor and agent.py's
# direct tool wrappers share this one guard; _IN_EXECUTOR stops a
# registry-dispatched call from being counted twice.
_IN_EXECUTOR = contextvars.ContextVar("grim_in_executor", default=False)
_anti_lock = threading.Lock()
_anti_streaks: dict[str, dict] = {}   # key -> {"fails": int, "at": float}
_ANTI_LOOP_WINDOW = 60.0  # per-key streak expires fast; never permanent
_ANTI_LOOP_MAX_KEYS = 128


def anti_loop_active() -> bool:
    """True while the registry executor is running a handler."""
    return bool(_IN_EXECUTOR.get())


def _anti_loop_key(name, kwargs) -> str:
    kwargs = kwargs or {}
    if name == "shell_task" and set(kwargs) <= {"task"}:
        return "shell_task\x00" + str(kwargs.get("task") or "")
    return str(name) + "\x00" + _canonical(kwargs)


def anti_loop_check(name, kwargs=None) -> str | None:
    """BLOCKED message if this exact call already failed 2x within
    its window. Pure: reads only, never creates/resets a streak."""
    key = _anti_loop_key(name, kwargs)
    now = time.monotonic()
    with _anti_lock:
        entry = _anti_streaks.get(key)
        if not entry or now - entry["at"] > _ANTI_LOOP_WINDOW:
            return None
        if entry["fails"] >= 2:
            return (f"BLOCKED: {name} with the same arguments already "
                    "failed 2 times in a row. Stop retrying the identical "
                    "call in THIS turn. Next fix Grim will do itself: "
                    "self-heal the cause (missing dependency/browser "
                    "Chromium auto-installs on first use), then retry "
                    "once. Block auto-expires in 60s and resets the "
                    "moment Mirza repeats the request.")
        return None


def anti_loop_record(name, kwargs, result) -> None:
    """Record one executed call's outcome into ITS key's streak.
    Success clears only that key; other keys keep their streaks."""
    text = "" if result is None else str(result)
    if text.startswith(("CONFIRM_REQUIRED", "CONFIRM_LOOP",
                         "PASSWORD_REQUIRED", "APPROVED_RUNNING")):
        return  # waiting for Mirza / approved execution, not failure
    if "unknown/stale ref" in text or "stale ref" in text:
        return  # stale ref self-recovers via fresh snapshot; never
        # anti-loop block Mirza's repeated click intent
    if text.startswith("BLOCKED: ") and "Stop retrying" in text:
        return  # the anti-loop block itself keeps the streak armed
    key = _anti_loop_key(name, kwargs)
    now = time.monotonic()
    with _anti_lock:
        # Prune expired keys so the map stays bounded.
        expired = [k for k, v in _anti_streaks.items()
                   if now - v["at"] > _ANTI_LOOP_WINDOW]
        for k in expired:
            del _anti_streaks[k]
        if not is_error_result(result):
            _anti_streaks.pop(key, None)
            return
        entry = _anti_streaks.get(key)
        if entry is None:
            if len(_anti_streaks) >= _ANTI_LOOP_MAX_KEYS:
                oldest = min(_anti_streaks,
                             key=lambda k: _anti_streaks[k]["at"])
                del _anti_streaks[oldest]
            _anti_streaks[key] = {"fails": 1, "at": now}
        else:
            entry["fails"] += 1
            entry["at"] = now


def reset_anti_loop() -> None:
    with _anti_lock:
        _anti_streaks.clear()


def reset_anti_loop_key(name, kwargs=None) -> None:
    """One key cleared (self-heal fixed the cause -> retry allowed)."""
    with _anti_lock:
        _anti_streaks.pop(_anti_loop_key(name, kwargs), None)


def note_user_request() -> None:
    """Mirza spoke a NEW request: anti-loop streaks reset. The guard
    stops model loops inside one turn, never Mirza repeating himself
    (live bug: 'YouTube open karo' blocked after Chromium install)."""
    reset_anti_loop()


# ------------------------------------------------- desktop param validation
# Day-2 diary bug: model put window titles in the key field and
# '*Untitled...'/'Save As' dialog titles in the type field. The schema
# now names them plainly -- key_combo / text_to_type / target_window --
# legacy target/text are still accepted, mapped by action, and the
# confused forms are rejected with an instructive error.
_KEY_MODIFIERS = {"ctrl", "control", "alt", "shift", "super", "meta",
                  "mod4", "mod1"}
_KEY_NAMED = {"return", "enter", "escape", "esc", "tab", "space",
              "backspace", "delete", "insert", "home", "end",
              "page_up", "pageup", "prior", "page_down", "pagedown",
              "next", "up", "down", "left", "right", "print", "pause",
              "menu", "capslock", "minus", "equal", "comma", "period",
              "slash", "backslash", "semicolon", "apostrophe", "grave",
              "bracketleft", "bracketright"}
_PLACEHOLDER_TEXT_RE = re.compile(
    r"(?i)^\*?\s*(untitled(\s+\d+)?|save\s+as|save\s+file|open\s+file|"
    r"new\s+document)(\s*[-—:].*)?$")


def validate_key_combo(combo) -> str | None:
    """None = a real key combo ('Ctrl+T', 'Enter', 'Ctrl+s')."""
    raw = str(combo or "").strip()
    hint = ("key_combo must be ONLY a key combination like 'Ctrl+T', "
            "'Enter' or 'Ctrl+s' -- never a window title. Put the "
            "window title in target_window instead.")
    if not raw:
        return f"ERROR: key_combo is empty. {hint}"
    if any(c.isspace() for c in raw):
        return f"ERROR: key_combo {raw!r} contains spaces. {hint}"
    norm = raw
    m = re.fullmatch(r"(ctrl|control|alt|shift|super|meta)-(.+)",
                     norm, re.IGNORECASE)
    if m:
        norm = f"{m.group(1)}+{m.group(2)}"
    if not re.fullmatch(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*", norm):
        return f"ERROR: key_combo {raw!r} is not a key combination. {hint}"
    parts = norm.split("+")
    if len(parts) > 4:
        return f"ERROR: key_combo {raw!r} has too many parts. {hint}"
    mods = []
    for part in parts[:-1]:
        if part.lower() not in _KEY_MODIFIERS:
            return (f"ERROR: key_combo {raw!r}: '{part}' is not a "
                    f"modifier (Ctrl/Alt/Shift/Super). {hint}")
        if part.lower() in mods:
            return f"ERROR: key_combo {raw!r} repeats '{part}'. {hint}"
        mods.append(part.lower())
    last = parts[-1]
    if len(parts) == 1 and last.lower() in _KEY_MODIFIERS:
        return None  # bare Super/Ctrl press
    if len(last) == 1 and last.isalnum():
        return None
    if re.fullmatch(r"(?i)f([1-9]|1[0-9]|2[0-4])", last):
        return None
    if last.lower() in _KEY_NAMED:
        return None
    return f"ERROR: key_combo {raw!r}: unknown key '{last}'. {hint}"


def validate_text_to_type(text, target_window="") -> str | None:
    """None = real content to type. Rejects dialog-title placeholders
    and text that is just the target window's title (model confusion)."""
    raw = str(text or "")
    if not raw:
        return ("ERROR: text_to_type is empty. Pass the exact real text "
                "Mirza wants typed in text_to_type, and the window "
                "title (if any) in target_window.")
    stripped = raw.strip()
    window = str(target_window or "").strip()
    if window and stripped.lstrip("*").strip().lower() == \
            window.lstrip("*").strip().lower():
        return ("ERROR: text_to_type is just the target_window title "
                f"({window!r}), not real content. Pass the exact text "
                "Mirza dictated in text_to_type; the title belongs "
                "only in target_window.")
    if _PLACEHOLDER_TEXT_RE.fullmatch(stripped):
        return (f"ERROR: text_to_type {stripped!r} is a dialog/window "
                "placeholder title, not real content. Pass the exact "
                "text Mirza dictated in text_to_type (or use "
                "write_file with path='desktop/name.txt' and the real "
                "content). Never type '*Untitled' or 'Save As'.")
    return None


def normalize_desktop_args(action, target="", text="", key_combo="",
                           text_to_type="", target_window=""):
    """-> (canonical dict | None, error | None).

    Canonical: {action, target, text, key_combo, text_to_type,
    target_window}. Legacy mapping by action:
      key:            target=key combo, text=window title
      type/clipboard: text=content,     target=window title (type)
      everything else: target stays target, text stays text.
    New + legacy both set and different = instructive error."""
    a = str(action or "").strip().lower()
    target, text = str(target or ""), str(text or "")
    key_combo, text_to_type = str(key_combo or ""), str(text_to_type or "")
    target_window = str(target_window or "")

    def conflict(new, legacy, new_name, legacy_name):
        if new and legacy and new.strip() != legacy.strip():
            return (f"ERROR: both {new_name}={new!r} and legacy "
                    f"{legacy_name}={legacy!r} were given and they "
                    f"differ. Use only {new_name}.")
        return None

    if a == "key":
        err = conflict(key_combo, target, "key_combo", "target") or \
            conflict(target_window, text, "target_window", "text")
        if err:
            return None, err
        key_combo = key_combo or target
        target_window = target_window or text
        err = validate_key_combo(key_combo)
        if err:
            return None, err
        target, text = "", ""
    elif a in ("type", "clipboard_set", "copy_to_clipboard", "copy_text",
               "save_file", "verify_save"):
        err = conflict(text_to_type, text, "text_to_type", "text")
        if err:
            return None, err
        if a == "type":
            err = conflict(target_window, target, "target_window", "target")
            if err:
                return None, err
            target_window = target_window or target
            target = ""
        text_to_type = text_to_type or text
        text = text_to_type
        if a in ("type", "clipboard_set", "copy_to_clipboard", "copy_text"):
            err = validate_text_to_type(text_to_type, target_window)
            if err:
                return None, err
        elif text_to_type:  # save content, when given, must be real
            err = validate_text_to_type(text_to_type, target_window)
            if err:
                return None, err
    else:
        # focus/close/click_name/launch/...: target_window is an alias
        # for target when target itself was not given.
        if not target and target_window and a in (
                "focus", "close", "click_name", "launch"):
            target = target_window
        if text_to_type and not text:
            text = text_to_type
    return {"action": a, "target": target, "text": text,
            "key_combo": key_combo, "text_to_type": text_to_type,
            "target_window": target_window}, None


# ------------------------------------------- typed-text session + save proof
# Mousepad false-claim fix: remember what was actually typed this
# session; a GUI save is only "saved" once the file is verified on
# disk, otherwise write the captured content directly and say so.
_session_lock = threading.Lock()
_session_typed = {"text": "", "window": "", "at": 0.0}


def record_typed_text(text, window="") -> None:
    with _session_lock:
        _session_typed.update(text=str(text or ""),
                              window=str(window or ""),
                              at=time.time())


def last_typed_text() -> str:
    with _session_lock:
        return _session_typed["text"]


def session_typed_info() -> dict:
    with _session_lock:
        return dict(_session_typed)


def clear_session_typed_text() -> None:
    with _session_lock:
        _session_typed.update(text="", window="", at=0.0)


_FRIENDLY_WRITE_DIRS = {"desktop": "Desktop", "downloads": "Downloads",
                        "download": "Downloads", "documents": "Documents",
                        "docs": "Documents", "pictures": "Pictures",
                        "music": "Music", "videos": "Videos"}


def friendly_write_path(path, home=None) -> str:
    """Rewrite an invented /home/<wrong-user>/Desktop/name.txt to the
    friendly 'desktop/name.txt'. Real home paths pass through."""
    raw = str(path or "").strip()
    m = re.fullmatch(r"/home/([^/]+)/([^/]+)(/.*)?", raw)
    if not m:
        return raw
    home_real = os.path.realpath(os.path.expanduser(str(home))) \
        if home else _home()
    if m.group(1) == os.path.basename(home_real):
        return raw
    friendly = {"desktop": "desktop", "downloads": "downloads",
                "documents": "documents", "pictures": "pictures",
                "music": "music", "videos": "videos"}
    key = friendly.get(m.group(2).lower())
    if not key:
        return raw
    return key + (m.group(3) or "")


def _resolve_save_path(expected, home=None) -> str | None:
    """Bare name -> ~/Desktop/name; desktop/name -> ~/Desktop/name;
    ~/... and absolute home paths as-is. None = unsafe/outside."""
    raw = str(expected or "").strip().strip('"').strip("'")
    if not raw:
        return None
    home_real = os.path.realpath(os.path.expanduser(str(home))) \
        if home else _home()
    if "/" not in raw:
        candidate = os.path.join(home_real, "Desktop", raw)
    else:
        first, _, rest = raw.partition("/")
        friendly = _FRIENDLY_WRITE_DIRS.get(first.lower())
        if friendly and not raw.startswith(("/", "~")):
            candidate = os.path.join(home_real, friendly, rest)
        else:
            candidate = os.path.expanduser(raw)
            if not os.path.isabs(candidate):
                candidate = os.path.join(home_real, candidate)
    candidate = os.path.normpath(candidate)
    if candidate == home_real or not candidate.startswith(home_real + os.sep):
        return None
    if is_protected_path(candidate, home=home_real):
        return None
    return candidate


def verify_gui_save(expected, content=None, write_fn=None,
                    not_before=None, home=None) -> str:
    """Verify a GUI (Mousepad) save really landed on disk.

    expected: filename / 'desktop/name.txt' / home path.
    content:  exact content that should be in the file; None = the
              last text typed this session; '' = unknown.
    write_fn: files_hands.write_file-compatible (path, content)->str,
              used to write directly when the GUI save is unverified.
    Never claims saved without the file existing (and matching)."""
    path = _resolve_save_path(expected, home=home)
    if path is None:
        return (f"ERROR: save NOT verified: {expected!r} is not a safe "
                "file path inside home. Use write_file with "
                "path='desktop/name.txt' and the real content. "
                "Do not claim it was saved.")
    if content is None:
        content = last_typed_text()
    content = str(content or "")
    problem = ""
    if os.path.isfile(path) and not os.path.islink(path):
        try:
            size = os.path.getsize(path)
            mtime = os.path.getmtime(path)
            existing = ""
            if content and size <= 1_000_000:
                with open(path, encoding="utf-8", errors="replace") as f:
                    existing = f.read()
        except OSError as e:
            size, mtime, existing = 0, 0, ""
            problem = f"could not read {path}: {e}"
        if not problem:
            if not_before and mtime < float(not_before) - 2:
                problem = f"{path} exists but was not updated by this save"
            elif content and existing != content and content not in existing:
                problem = f"{path} exists but its content does not match"
            else:
                return (f"✅ Saved verified: {path} "
                        f"({size} bytes, exists on disk).")
    else:
        problem = f"{path} does not exist on disk"
    if content and write_fn is not None:
        try:
            result = str(write_fn(path, content))
        except Exception as e:
            result = f"ERROR: direct write failed: {e}"
        if not is_error_result(result) and os.path.isfile(path):
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    back = f.read()
            except OSError:
                back = None
            if back == content:
                return (f"⚠️ GUI save was NOT verified ({problem}); "
                        f"wrote the captured text directly instead. "
                        f"✅ Saved verified: {path} "
                        f"({len(content.encode('utf-8'))} bytes, "
                        "exists on disk).")
        return (f"ERROR: save NOT verified ({problem}) and the direct "
                f"write also failed: {result} Do not claim it was saved.")
    return (f"ERROR: save NOT verified: {problem}. Do not claim it was "
            "saved. Use write_file with path='desktop/"
            f"{os.path.basename(path)}' and the real content, or "
            "desktop_action save_file with that target.")


# Back-compat / discoverable alias.
verify_saved_file = verify_gui_save


def format_app_candidates(candidates, limit=6) -> str:
    """Format fuzzy app candidates from hands (list of dicts/strs)."""
    if isinstance(candidates, str):
        return candidates.strip()[:200]
    names = []
    for cand in candidates or []:
        if isinstance(cand, dict):
            value = cand.get("name") or cand.get("id") or cand.get("value")
            if isinstance(value, (list, tuple)):
                value = " ".join(str(v) for v in value)
            name = str(value or "").strip()
        else:
            name = str(cand or "").strip()
        if name and name not in names:
            names.append(name)
        if len(names) >= limit:
            break
    return ", ".join(names)


# Island answers (frontend Once/Session/Full/Deny clicks appended to
# island-answers.jsonl) are consumed by agent.py, which registers its
# tail-consumer here at import. EVERY gate check below (registry
# execute_tool and run_shell_task_sync) calls it before checking for
# an approval, so an island click approves + AUTO-EXECUTES the
# stored pending action through any entry point -- not only via
# agent._gate/transcript, and never via a model re-call.
# Without a registered consumer (unit tests, headless harness) only
# transcript approvals apply; that is deliberate and documented here.
_island_answer_consumer = None


def set_island_answer_consumer(fn):
    """Register agent's island-answers tail consumer (or None)."""
    global _island_answer_consumer
    _island_answer_consumer = fn
    return fn


def _consume_island_answers() -> None:
    fn = _island_answer_consumer
    if fn is not None:
        try:
            fn()
        except Exception:
            pass  # a broken answer tail must never break the gate


def _validate_timeout(timeout, default=600.0):
    """-> (seconds, error). None = executor default cap. Type is
    strict: bool/str/NaN/inf are rejected, never coerced; a real
    number is clamped to 1..600 seconds."""
    if timeout is None:
        return float(default), None
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        return None, (f"ERROR: timeout must be a number of seconds "
                      f"(1-600), got {type(timeout).__name__}")
    if not math.isfinite(timeout):
        return None, "ERROR: timeout must be finite (1-600 seconds)"
    return min(600.0, max(1.0, float(timeout))), None


def _handler_kwargs(spec, kwargs, timeout, explicit_timeout,
                    approval_token=""):
    """Forward executor controls only to handlers declaring them
    (shell_task: timeout + approval_token, whose own gate key
    differs from the registry key), so other handlers never see
    an unexpected kwarg."""
    try:
        params = inspect.signature(spec.handler).parameters
    except (TypeError, ValueError):
        return kwargs
    out = dict(kwargs)
    if explicit_timeout and "timeout" in params:
        out["timeout"] = timeout
    if approval_token and "approval_token" in params:
        out["approval_token"] = approval_token
    return out


# ------------------------------------------------- approved auto-retry
# Once mode (and shutdown/restart/pay in any mode): the pending
# action's exact callable/args are stored when the gate asks.
# Mirza's voice yes / Island Once/Session/Full approves the FIFO
# head and the harness EXECUTES that callable itself -- the model
# never has to re-call, so a forgotten/changed re-call can no
# longer strand an approved action in a re-ask loop. The approval
# token is consumed exactly once (claim is atomic: pending ->
# running -> done); a duplicate identical call while running waits
# (sync) / reports APPROVED_RUNNING (async), and after completion
# returns the executed result once instead of re-running/re-asking.
# Results queue for the model/next turn (drain_approved_results,
# agent callback) and land on island + diary immediately.
_EXECUTING = contextvars.ContextVar("grim_executing_approved",
                                    default=frozenset())
_exec_lock = threading.RLock()
_pending_exec: dict[str, dict] = {}    # hash -> entry (pending/running)
_executed_exec: dict[str, dict] = {}   # hash -> entry (done, duplicate)
_approved_result_queue: list[dict] = []
_approved_result_callback = None
_EXECUTED_TTL = 180.0  # duplicate window, not a stale-result cache
_PENDING_EXEC_TTL = 900.0


def set_approved_result_callback(fn):
    """Agent hook: fn(entry_dict) after an approved action executes
    (diary/model notify). Called on the runner thread."""
    global _approved_result_callback
    _approved_result_callback = fn
    return fn


def _prune_exec_locked() -> None:
    now = time.time()
    for h in [h for h, e in _executed_exec.items()
              if now - e["finished"] > _EXECUTED_TTL]:
        del _executed_exec[h]
    for h in [h for h, e in _pending_exec.items()
              if e["state"] == "pending"
              and now - e["created"] > _PENDING_EXEC_TTL
              and not perms.is_pending_hash(h)
              and not perms.has_approval_hash(h)]:
        del _pending_exec[h]


def register_pending_execution(key, label, retry, tool="",
                               action_name="", args=None,
                               emit_island=True, replace=False) -> str:
    """Store the exact callable for a pending approval key.
    First registration wins (a duplicate ask keeps the original
    callable/args); replace=True only for a strictly better
    continuation of the same hash. Returns the approval hash."""
    if not callable(retry):
        return ""
    h = perms._hash(str(key))
    return register_pending_execution_hash(
        h, label, retry, key=str(key), tool=tool,
        action_name=action_name, args=args,
        emit_island=emit_island, replace=replace)


def register_pending_execution_hash(h, label, retry, key="", tool="",
                                    action_name="", args=None,
                                    emit_island=True,
                                    replace=False) -> str:
    if not callable(retry) or not re.fullmatch(r"[0-9a-f]{64}",
                                               str(h or "")):
        return ""
    with _exec_lock:
        _prune_exec_locked()
        existing = _pending_exec.get(h)
        if existing and existing["state"] in ("pending", "running") \
                and not replace:
            return h
        if h in _executed_exec and not replace:
            return h
        _pending_exec[h] = {
            "hash": h, "key": str(key or ""),
            "label": scrub_text(label, 160), "retry": retry,
            "tool": str(tool or ""), "action_name": str(action_name or ""),
            "args": copy.deepcopy(args) if args is not None else None,
            "emit_island": bool(emit_island), "state": "pending",
            "created": time.time(), "finished": 0.0, "result": "",
            "approved_ready": False, "event": threading.Event()}
    return h


def cancel_pending_execution(h_or_key) -> bool:
    """Deny/expiry: drop a not-yet-running pending execution."""
    h = h_or_key if re.fullmatch(r"[0-9a-f]{64}", str(h_or_key or "")) \
        else perms._hash(str(h_or_key or ""))
    with _exec_lock:
        entry = _pending_exec.get(h)
        if entry and entry["state"] == "pending":
            del _pending_exec[h]
            entry["event"].set()
            return True
    return False


def clear_pending_executions(keep_results=False) -> None:
    """Session start / tests: no armed execution survives. FULL
    mode itself is untouched (persisted, hard rule)."""
    with _exec_lock:
        for entry in _pending_exec.values():
            entry["event"].set()
        _pending_exec.clear()
        _executed_exec.clear()
        if not keep_results:
            _approved_result_queue.clear()


def pending_execution_count() -> int:
    with _exec_lock:
        _prune_exec_locked()
        return len(_pending_exec)


def drain_approved_results() -> list[dict]:
    """Executed approved-action results queued for model/next turn."""
    with _exec_lock:
        out = list(_approved_result_queue)
        _approved_result_queue.clear()
        return out


def peek_approved_results() -> list[dict]:
    with _exec_lock:
        return list(_approved_result_queue)


def remove_approved_result(h) -> bool:
    """Drop one queued result (model already notified live)."""
    with _exec_lock:
        for i, entry in enumerate(_approved_result_queue):
            if entry["hash"] == h:
                del _approved_result_queue[i]
                return True
    return False


def _finish_approved(entry, result) -> None:
    text = "" if result is None else str(result)
    h = entry["hash"]
    if text.startswith(("CONFIRM_REQUIRED", "CONFIRM_LOOP")):
        # Approval was lost before execution (expiry/downgrade) and
        # the gate re-armed the same key: back to pending, the next
        # yes executes it. Never cache this as an executed result.
        with _exec_lock:
            entry.update(state="pending", result=text,
                         approved_ready=False)
            entry["event"].set()
        return
    if text.startswith("PASSWORD_REQUIRED"):
        # Mirza already approved; only a password is missing. Keep
        # approved_ready so the next identical call executes
        # without asking again (no confirm-loop).
        with _exec_lock:
            entry.update(state="pending", result=text,
                         approved_ready=True)
            entry["event"].set()
        return
    entry.update(state="done", result=text, finished=time.time(),
                 mode=perms.status())
    queued = {"hash": h, "label": entry["label"],
              "tool": entry["tool"], "result": text,
              "ok": not is_error_result(text), "ts": entry["finished"]}
    with _exec_lock:
        _pending_exec.pop(h, None)
        _executed_exec[h] = entry
        _approved_result_queue.append(queued)
        entry["event"].set()
    # Island + diary immediately (scrubbed; raw result only queues
    # in RAM for the model, never to disk/UI verbatim).
    if entry["emit_island"]:
        if queued["ok"]:
            bus.emit_island("system", "Approved action done",
                            entry["label"], state="done", progress=100,
                            done=1, total=1, tool=entry["tool"])
        else:
            bus.emit_island("error", "Approved action failed",
                            entry["label"], state="error",
                            tool=entry["tool"])
    try:
        from core import diary as _diary
        _diary.log("permission",
                   f"approved action executed: {entry['label']} — "
                   + ("ok" if queued["ok"] else
                      f"FAILED reason: {_diary.failure_reason(text)}"))
    except Exception:
        pass
    cb = _approved_result_callback
    if cb is not None:
        try:
            cb(dict(queued))
        except Exception:
            pass  # notify must never break execution bookkeeping


def _run_approved(entry) -> None:
    token = _EXECUTING.set(frozenset({entry["hash"]}))
    try:
        result = entry["retry"]()
        if inspect.isawaitable(result):
            result = asyncio.run(result)
    except Exception as e:  # surfaced as an executed ERROR result
        result = f"ERROR: approved action {entry['label']} failed: {e}"
    finally:
        _EXECUTING.reset(token)
    _finish_approved(entry, result)


def execute_approved_hash(h, force=False) -> bool:
    """Claim + run ONE approved pending execution on a daemon
    thread. True only for the single claim that starts it; the
    approval token is consumed by the callable's own gate (or was
    already consumed, for approved_ready). force is for the
    session/full elevation path after approve_hash succeeded."""
    with _exec_lock:
        _prune_exec_locked()
        entry = _pending_exec.get(str(h or ""))
        if not entry or entry["state"] != "pending":
            return False
        if not (force or entry["approved_ready"]
                or perms.has_approval_hash(entry["hash"])):
            return False
        entry["state"] = "running"
        entry["event"] = threading.Event()
    threading.Thread(target=_run_approved, args=(entry,),
                     daemon=True,
                     name=f"grim-approved-{entry['hash'][:8]}").start()
    return True


def execute_approved_key(key, force=False) -> bool:
    return execute_approved_hash(perms._hash(str(key)), force=force)


def approve_and_execute_hash(h) -> bool:
    """Approve this exact pending hash, then auto-execute it."""
    if not perms.approve_hash(str(h or "")):
        return False
    execute_approved_hash(h, force=True)
    return True


def pending_action_name(h) -> str:
    with _exec_lock:
        e = _pending_exec.get(str(h or ""))
        return e["action_name"] if e else ""


def pending_hash_for_token(token) -> str:
    tok = str(token or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{12,64}", tok):
        return ""
    hits = [e["hash"] for e in perms.pending_queue()
            if e["hash"].startswith(tok)]
    return hits[0] if len(hits) == 1 else ""


def approve_pending_non_always() -> int:
    """Session/Full grant: approve + auto-execute every pending
    NORMAL action. Shutdown/restart/pay pendings stay pending --
    a mode grant is not a yes to those exact actions."""
    with _exec_lock:
        hashes = [h for h, e in _pending_exec.items()
                  if e["state"] == "pending"
                  and e["action_name"]  # unknown action: never auto
                  and not is_always_confirm(e["action_name"])]
    started = 0
    for h in hashes:
        if perms.is_pending_hash(h) and approve_and_execute_hash(h):
            started += 1
    return started


def wait_approved(h_or_key, timeout=30.0):
    """Wait for an approved execution; returns its result or None
    (tests / sync duplicate path)."""
    h = h_or_key if re.fullmatch(r"[0-9a-f]{64}", str(h_or_key or "")) \
        else perms._hash(str(h_or_key or ""))
    deadline = time.time() + max(0.0, float(timeout))
    while True:
        with _exec_lock:
            done = _executed_exec.get(h)
            if done:
                return done["result"]
            entry = _pending_exec.get(h)
            if not entry:
                return None
            event, state, result = entry["event"], entry["state"], \
                entry["result"]
        if state == "pending" and result.startswith(
                ("CONFIRM_REQUIRED", "CONFIRM_LOOP",
                 "PASSWORD_REQUIRED")):
            return result
        remaining = deadline - time.time()
        if remaining <= 0:
            return None
        event.wait(min(remaining, 1.0))


def duplicate_executed_result(key):
    """Duplicate identical call handling for a gate key:
    done -> the executed result (once, then evicted; the queued
    model copy remains; a mode change since execution evicts it
    so a legitimate repeat runs fresh); running -> wait for the
    executed result (sync: long; async caller: brief grace, then
    APPROVED_RUNNING instead of blocking the voice loop);
    approved-but-not-started -> start it now, then as running.
    None = no duplicate state, gate normally. The auto-retry
    callable itself (executing context) always gets None."""
    h = perms._hash(str(key))
    if h in _EXECUTING.get():
        return None
    with _exec_lock:
        _prune_exec_locked()
        done = _executed_exec.pop(h, None)
        if done:
            if done.get("mode") == perms.status():
                return done["result"]
            return None  # mode changed: legitimate repeat, run fresh
        entry = _pending_exec.get(h)
        if not entry:
            return None
        label, state = entry["label"], entry["state"]
        ready = entry["approved_ready"] or perms.has_approval_hash(h)
    if state == "pending" and ready:
        execute_approved_hash(h)
        state = "running"
    if state != "running":
        return None
    try:
        asyncio.get_running_loop()
        in_loop = True
    except RuntimeError:
        in_loop = False
    if in_loop:
        # Brief grace so a fast approved action's duplicate gets
        # the executed result; long actions report running.
        result = wait_approved(h, timeout=1.0)
        if result is not None and not result.startswith(
                ("CONFIRM_REQUIRED", "CONFIRM_LOOP",
                 "PASSWORD_REQUIRED")):
            with _exec_lock:
                _executed_exec.pop(h, None)
            return result
        if result is not None:
            return result
        return (f"APPROVED_RUNNING: {label} was already approved "
                "and is executing now. Do not ask Mirza again and "
                "do not re-call; the result will be reported when "
                "it finishes.")
    result = wait_approved(h, timeout=660.0)
    if result is not None:
        with _exec_lock:
            _executed_exec.pop(h, None)
        return result
    return (f"APPROVED_RUNNING: {label} was already approved and "
            "is still executing. Do not ask Mirza again.")


def _executing_approved(key) -> bool:
    """True inside the auto-retry callable for this exact key: the
    approval was already granted + claimed, so its gate passes
    (consuming the token once) instead of re-asking."""
    return perms._hash(str(key)) in _EXECUTING.get()


def confirm_message(key: str, label: str, always: bool = False,
                    retry=None, tool: str = "", action_name: str = "",
                    args=None, emit_island: bool = True) -> str:
    """Arm `key` in the FIFO approval queue, store its exact retry
    callable/args for auto-execution on Mirza's yes, and build the
    CONFIRM_REQUIRED / CONFIRM_LOOP instruction for the model.
    Carries approval_token=<hash12>, the exact action label and
    queue position/count so parallel asks (install A + install B)
    stay distinguishable. After yes the HARNESS re-runs the stored
    callable itself -- the model must NOT re-call or re-ask; a
    duplicate identical call returns the executed result.
    ask_count>=3 -> CONFIRM_LOOP: same pending approval, but the
    model is told plainly to stop re-asking."""
    if retry is not None:
        register_pending_execution(
            key, label, retry, tool=tool, action_name=action_name,
            args=args, emit_island=emit_island)
    entry = perms.request_approval(key, description=label)
    token = entry["hash"][:12]
    where = (f"queue position {entry['position']} of "
             f"{entry['count']} pending approval(s); voice yes/no "
             "binds the oldest pending action first, one per answer")
    auto = ("After Mirza says yes (or taps Once/Session/Full on "
            "the island), Grim AUTO-RETRIES this exact action "
            "itself -- do NOT re-call the tool and do NOT ask "
            "again; the executed result will be reported. A "
            "duplicate identical call returns that executed result.")
    if entry["ask_count"] >= 3:
        return (f"CONFIRM_LOOP: {label} is still pending approval "
                f"(asked {entry['ask_count']} times, {where}, "
                f"expires in {int(entry['expires_in'])}s, "
                f"approval_token={token}). Exact reason: Mirza has "
                "not approved this exact action yet, so re-asking "
                "the tool cannot run it. Ask Mirza to say yes once "
                "per queued action (oldest first) or tap Once on "
                "the island; do not re-ask repeatedly. " + auto)
    mode = ("always needs Mirza's yes, even in "
            f"{perms.status()} mode" if always else
            f"in {perms.status()} mode")
    return (f"CONFIRM_REQUIRED: {label} {mode}. Ask Mirza to say "
            f"yes to confirm this exact action ({where}, "
            f"approval_token={token}). " + auto)

def _gate_tool(spec: ToolSpec, kwargs, approval_token="",
               call_id="", timeout=None, is_async=False) -> str | None:
    _consume_island_answers()  # island click may have just approved
    key = _approval_key(spec.name, kwargs)
    dup = duplicate_executed_result(key)
    if dup is not None:
        return dup  # executed result / APPROVED_RUNNING, no re-ask
    if _executing_approved(key):
        perms.consume_approval(key)  # token consumed exactly once
        return None
    if approval_token and \
            perms.consume_approval_token(approval_token, key):
        return None
    if perms.consume_approval(key):
        return None
    if spec.permission_action and perms.needs_confirm(spec.permission_action):
        saved = copy.deepcopy(kwargs)
        if is_async:
            retry = lambda: execute_tool_async(  # noqa: E731
                spec.name, call_id=call_id, timeout=timeout,
                **copy.deepcopy(saved))
        else:
            retry = lambda: execute_tool(  # noqa: E731
                spec.name, call_id=call_id, timeout=timeout,
                **copy.deepcopy(saved))
        msg = confirm_message(
            key, spec.name, retry=retry, tool=spec.name,
            action_name=spec.permission_action, args=saved,
            emit_island=False)  # registry _island_done reports it
        bus.emit_island("permission", "Permission needed",
                        f"{spec.name} in {perms.status()} mode",
                        state="waiting",
                        approval_hash=perms._hash(key))
        return msg
    return None

def _island_done(spec, kwargs, result, call_id=""):
    info = island_for_tool(spec.name, kwargs)
    text = "" if result is None else str(result)
    if text.startswith("PASSWORD_REQUIRED"):
        # Vault password != permission ask: no buttons, no hash.
        bus.emit_island("vault", "Vault password needed",
                        "Password bolo bro — permission nahi, sirf vault unlock",
                        state="waiting", call_id=call_id, tool=spec.name,
                        presentation={**info, "icon": "lock",
                                      "accent": "#a78bfa",
                                      "animation": "ring"})
    elif text.startswith(("CONFIRM_REQUIRED", "CONFIRM_LOOP",
                           "APPROVED_RUNNING")):
        _tok = re.search(r"approval_token=([0-9a-f]{12,64})", text)
        bus.emit_island("permission", "Permission needed", info["title"],
                        state="waiting", call_id=call_id, tool=spec.name,
                        approval_hash=pending_hash_for_token(
                            _tok.group(1) if _tok else ""),
                        presentation={**info, "icon": "shield",
                                      "accent": "#fbbf24",
                                      "animation": "ring"})
    elif is_error_result(result):
        bus.emit_island("error", info.get("fail_title")
                        or info["title"] + " failed", info["detail"],
                        state="error", call_id=call_id, tool=spec.name,
                        presentation={**info, "icon": "error",
                                      "accent": "#f87171",
                                      "animation": "shake"})
    else:
        bus.emit_island(info["category"],
                        info.get("done_title") or info["title"],
                        info["detail"], state="done", progress=100,
                        value=info["value"], call_id=call_id,
                        tool=spec.name,
                        presentation={**info, "animation": "check"})
        maybe_emit_data_card(spec.name, kwargs, result, call_id)


def _undo_pre_existing(name, kwargs):
    """Did the mkdir/write target exist BEFORE the handler runs?
    Captured pre-handler so undo inverses for mkdir/write exist
    only when Grim actually created the object (chief audit A:
    undoing an overwrite/pre-existing folder must never trash
    Mirza's pre-existing file/folder). None = not applicable."""
    a = kwargs or {}
    action = str(a.get("action") or "").lower()
    raw = None
    if name == "write_file":
        raw = a.get("path")
    elif name == "file_action" and action in (
            "mkdir", "create_folder", "make_folder",
            "write_file", "write", "create_file"):
        raw = a.get("target")
    if not raw:
        return None
    try:
        return os.path.lexists(_resolve_friendly_path(str(raw)))
    except Exception:
        return None


def _record_outcome(name, kwargs, result, started, pre_existing=None):
    """v2 observability: metrics + session context + undo inverse.
    CONFIRM_REQUIRED/PASSWORD_REQUIRED is waiting, not a metric.
    The verified result text is passed to the undo log so inverses
    store resolved paths only."""
    text = "" if result is None else str(result)
    if text.startswith(("CONFIRM_REQUIRED", "CONFIRM_LOOP",
                         "PASSWORD_REQUIRED", "APPROVED_RUNNING")):
        return
    ok = not is_error_result(result)
    try:
        _metrics.record(name, ok, (time.monotonic() - started) * 1000)
        if ok:
            _session_context.note_tool(name, kwargs)
            _undo_log.record_from_tool(
                name, kwargs, ok=True, result=text,
                pre_existing=pre_existing)
    except Exception:
        pass  # observability must never break a tool


def _finish(spec, kwargs, result, call_id):
    if result is None:
        result = f"ERROR: {spec.name} returned no result (None)"
    result = str(result)
    _island_done(spec, kwargs, result, call_id)
    return result


def _emit_tool_error(name, call_id, detail):
    """Error island for executor early returns (unknown tool, bad
    timeout, anti-loop) — EVERY tool call emits start/done/error
    with its phase, never a silent return the Island never shows."""
    try:
        info = island_for_tool(str(name or "tool"), {})
        bus.emit_island("error", info.get("fail_title")
                        or f"{name} failed", scrub_text(detail, 140),
                        state="error", call_id=call_id,
                        tool=str(name or "tool"),
                        presentation={**info, "icon": "error",
                                      "accent": "#f87171",
                                      "animation": "shake"})
    except Exception:
        pass


def execute_tool(name, call_id="", timeout=None, approval_token="",
                 **kwargs) -> str:
    """Sync executor: island answers -> permission gate -> handler
    (daemon thread, executor timeout) -> island events. timeout is
    stripped from handler kwargs, type-validated, clamped 1..600
    (default cap 600); it is forwarded only to handlers declaring a
    timeout parameter. A timed-out sync handler thread cannot be
    killed in Python and may finish in the background -- shell_task's
    own subprocess process-group kill still applies inside it."""
    spec = get_tool(name)
    if spec is None:
        _emit_tool_error(name, call_id, f"Unknown tool '{name}'")
        return f"ERROR: unknown tool '{name}'. Known: " + \
            ", ".join(t["name"] for t in list_tools())
    seconds, err = _validate_timeout(timeout)
    if err:
        _emit_tool_error(name, call_id, err)
        return err
    approval_token = approval_token or kwargs.pop("approval_token", "")
    kwargs = _clean_kwargs(kwargs)
    loop_blocked = anti_loop_check(name, kwargs)
    if loop_blocked:
        _emit_tool_error(name, call_id, loop_blocked)
        return loop_blocked
    blocked = _gate_tool(spec, kwargs, approval_token)
    if blocked:
        return blocked
    info = island_for_tool(name, kwargs)
    bus.emit_island(info["category"], info["title"], info["detail"],
                    state="working", value=info["value"], call_id=call_id,
                    tool=name, presentation=info)
    hkwargs = _handler_kwargs(spec, kwargs, seconds,
                              timeout is not None, approval_token)
    _started = time.monotonic()
    _pre_existing = _undo_pre_existing(name, kwargs)
    box = {}

    def run():
        try:
            result = spec.handler(**hkwargs)
            if inspect.isawaitable(result):
                result = asyncio.run(result)
            box["result"] = result
        except Exception as e:  # surfaced as ERROR string below
            box["result"] = f"ERROR: {name} failed: {e}"

    # Handler runs with _IN_EXECUTOR set (copied context) so agent
    # wrappers inside it do not double-count the anti-loop streak.
    token = _IN_EXECUTOR.set(True)
    try:
        ctx = contextvars.copy_context()
    finally:
        _IN_EXECUTOR.reset(token)
    worker = threading.Thread(target=lambda: ctx.run(run), daemon=True)
    worker.start()
    # +1s grace: a handler enforcing the same timeout internally
    # (shell subprocess kill) gets to report its own exact error.
    worker.join(seconds + (1 if "timeout" in hkwargs else 0))
    if worker.is_alive():
        result = f"ERROR: {name} timed out after {seconds:g}s"
        _record_outcome(name, kwargs, result, _started, _pre_existing)
        anti_loop_record(name, kwargs, result)
        _island_done(spec, kwargs, result, call_id)
        return result
    result = _finish(spec, kwargs, box.get("result"), call_id)
    _record_outcome(name, kwargs, result, _started, _pre_existing)
    anti_loop_record(name, kwargs, result)
    return result


async def execute_tool_async(name, call_id="", timeout=None, approval_token="",
                       **kwargs) -> str:
    """Async executor: same gate/timeout rules as execute_tool.
    Async handlers are awaited; SYNC handlers run via
    asyncio.to_thread so they never block the voice event loop."""
    spec = get_tool(name)
    if spec is None:
        _emit_tool_error(name, call_id, f"Unknown tool '{name}'")
        return f"ERROR: unknown tool '{name}'. Known: " + \
            ", ".join(t["name"] for t in list_tools())
    seconds, err = _validate_timeout(timeout)
    if err:
        _emit_tool_error(name, call_id, err)
        return err
    approval_token = approval_token or kwargs.pop("approval_token", "")
    kwargs = _clean_kwargs(kwargs)
    loop_blocked = anti_loop_check(name, kwargs)
    if loop_blocked:
        _emit_tool_error(name, call_id, loop_blocked)
        return loop_blocked
    blocked = _gate_tool(spec, kwargs, approval_token)
    if blocked:
        return blocked
    info = island_for_tool(name, kwargs)
    bus.emit_island(info["category"], info["title"], info["detail"],
                    state="working", value=info["value"], call_id=call_id,
                    tool=name, presentation=info)
    hkwargs = _handler_kwargs(spec, kwargs, seconds,
                              timeout is not None, approval_token)
    _started = time.monotonic()
    _pre_existing = _undo_pre_existing(name, kwargs)
    token = _IN_EXECUTOR.set(True)
    try:
        if inspect.iscoroutinefunction(spec.handler):
            result = await asyncio.wait_for(
                spec.handler(**hkwargs),
                seconds + (1 if "timeout" in hkwargs else 0))
        else:
            cap = seconds + (1 if "timeout" in hkwargs else 0)
            result = await asyncio.wait_for(
                asyncio.to_thread(spec.handler, **hkwargs), cap)
            if inspect.isawaitable(result):
                result = await asyncio.wait_for(result, cap)
    except (asyncio.TimeoutError, TimeoutError):
        result = f"ERROR: {name} timed out after {seconds:g}s"
        _record_outcome(name, kwargs, result, _started, _pre_existing)
        anti_loop_record(name, kwargs, result)
        _island_done(spec, kwargs, result, call_id)
        return result
    except Exception as e:
        result = f"ERROR: {name} failed: {e}"
    finally:
        _IN_EXECUTOR.reset(token)
    result = _finish(spec, kwargs, result, call_id)
    _record_outcome(name, kwargs, result, _started, _pre_existing)
    anti_loop_record(name, kwargs, result)
    return result

# ------------------------------------------------------------------ classify
def _normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", str(text or ""))
    t = re.sub(r"[​-‏﻿­]", "", t)
    t = t.lower().replace("don't", "dont").replace("don’t", "dont")
    t = re.sub(r"[^a-z0-9]+", " ", t)
    t = re.sub(r"\bdon t\b", "dont", t)
    return re.sub(r"\s+", " ", t).strip()


_SERVICE_RESTART = re.compile(
    r"^(please )?restart (the )?(pipewire|wireplumber|bluetooth|networkmanager|"
    r"docker|nginx|apache2?|mysql|postgres(?:ql)?|ssh|sshd|cups|systemd [a-z-]+)( service)?( please)?$")
_QUESTION = re.compile(r"^(what|why|how|explain|when|who)\b")
_SYS = r"(?:computer|pc|machine|laptop|system|zorin|device|host|server)"
# Whole-utterance prose intent ONLY (chief backlog 3): a keyword in
# argument position (echo/grep/cat/ls/git checkout...), a filename
# (shutdown-notes.txt) or a non-system object (turn wifi/video off,
# logout of gmail, suspend the download) is NEVER shutdown/restart/
# pay. Real power/pay = command position or exact imperative below.
_PROSE = [
    ("system_shutdown", re.compile(
        r"^(please )?(shutdown|shut down|poweroff|power off|power down|halt)"
        r"( the)?( " + _SYS + r")?( now| please)?$"
        r"|^(please )?(turn|switch)( the)?( " + _SYS + r")? off( now| please)?$"
        r"|^(please )?(turn|switch) off( the)?( " + _SYS + r")?( now| please)?$"
        r"|^(please )?(" + _SYS + r" )?band kar do( please)?$"
        r"|^(please )?gnome session quit( now| please)?$")),
    ("system_restart", re.compile(
        r"^(please )?(restart|reboot|re start|power cycle|hard reset)"
        r"( the)?( " + _SYS + r"| grim)?( now| please)?$")),
    ("system_hibernate", re.compile(
        r"^(please )?hibernate( the)?( " + _SYS + r")?( now| please)?$")),
    ("system_suspend", re.compile(
        r"^(please )?(suspend|sleep mode)( the)?( " + _SYS + r")?( now| please)?$"
        r"|^(please )?put( the)?( " + _SYS + r")? to sleep( now| please)?$")),
    ("system_logout", re.compile(
        r"^(please )?(log ?out|sign ?out|log ?off)( now| please)?$")),
    ("pay", re.compile(
        r"^(please )?(pay now|make (a |the )?payment|complete (the )?payment|"
        r"checkout|checkout now|proceed to checkout|check out now|"
        r"purchase|purchase (this|it|now)|buy (now|this|it))( please)?$"
        r"|^(please )?(pay (for|the) [a-z0-9 ]+?)( please)?$")),
    ("disk_wipe", re.compile(
        r"^(please )?(wipe|format|erase)( the)? (disk|drive|ssd|hdd|partition)"
        r"( now| please)?$")),
    ("user_delete", re.compile(
        r"^(please )?(delete|remove)( the)? user (account|[a-z][a-z0-9_-]*)"
        r"( now| please)?$")),
]
_PAY_EXCLUDE_TAIL = ("reminder", "note", "notes", "page", "info",
                     "status", "history", "attention", "cache",
                     "data", "profile", "picture", "folder")
_USERDEL_EXCLUDE = {"cache", "data", "profile", "picture", "folder",
                    "settings", "session"}


def _prose_classify(t: str) -> str | None:
    for action, rx in _PROSE:
        if rx.fullmatch(t):
            if action == "pay" and t.split()[-1] in _PAY_EXCLUDE_TAIL:
                return None
            if action == "user_delete" and \
                    t.split()[-1] in _USERDEL_EXCLUDE:
                return None
            return action
    return None


def _command_classify(raw: str) -> str | None:
    """Command-position forms per segment (&&/;/|/then split):
    shutdown/poweroff/halt/reboot alone or with flags/now, init 0/6,
    systemctl|loginctl power verbs, mkfs*/wipefs/userdel/deluser,
    dd of=/dev/<blockdev>. Keywords as arguments never match."""
    for seg in re.split(r"&&|\|\||;|\||\bthen\b", raw):
        seg = seg.strip()
        seg = re.sub(r"(?i)^(please\s+)?(sudo\s+)?", "", seg)
        try:
            argv = shlex.split(seg)
        except ValueError:
            argv = seg.split()
        if not argv:
            continue
        cmd = os.path.basename(argv[0]).lower()
        args = [a.lower() for a in argv[1:]]
        if cmd in ("shutdown", "poweroff", "halt") and all(
                a.startswith("-") or a in ("now", "+0") or
                re.fullmatch(r"\+\d+", a) for a in args):
            return "system_shutdown"
        if cmd in ("reboot",) and all(
                a.startswith("-") or a == "now" for a in args):
            return "system_restart"
        if cmd in ("init", "telinit") and args[:1] == ["0"]:
            return "system_shutdown"
        if cmd in ("init", "telinit") and args[:1] == ["6"]:
            return "system_restart"
        if cmd in ("systemctl", "loginctl"):
            verbs = [a for a in args if not a.startswith("-")]
            if verbs[:1] in (["poweroff"], ["halt"]):
                return "system_shutdown"
            if verbs[:1] == ["reboot"]:
                return "system_restart"
            if verbs[:1] == ["suspend"]:
                return "system_suspend"
            if verbs[:1] == ["hibernate"]:
                return "system_hibernate"
            if cmd == "systemctl" and verbs[:1] == ["stop"]:
                return "service_stop"
        if cmd.startswith("mkfs") or cmd == "wipefs":
            return "disk_wipe"
        if cmd in ("userdel", "deluser"):
            return "user_delete"
        if cmd == "dd" and any(re.fullmatch(
                r"of=/dev/(sd|nvme|hd|vd|mmcblk)[a-z0-9]*", a)
                for a in args):
            return "disk_wipe"
    return None


def classify_task(task: str) -> str:
    """Gate classification: ONLY exact shutdown/restart/pay are
    always-confirm; suspend/hibernate/logout/wipe/user-delete are
    their own (normal/refused) classes. Normal commands and prose
    mentioning those words stay shell_task (chief backlog 3)."""
    raw = str(task or "")
    if re.search(r"(?:^|[;&|]\s*)(?:sudo\s+)?rm\s+-[a-z]*r[a-z]*f[a-z]*\s+(/|/\*|~|\$HOME)(\s|$)", raw):
        return "disk_wipe"
    t = _normalize(raw)
    if _QUESTION.search(t) and not re.search(r"\b(then|and then|now do|please do)\b", t):
        return "shell_task"
    if re.fullmatch(r"(cancel|dont|do not|never|not|no)( .*)?", t) and \
            re.search(r"\b(shutdown|shut down|reboot|restart|power|pay|checkout|purchase|buy)\b", t):
        return "shell_task"  # negated intent is not intent
    if re.fullmatch(r"(cancel|dont|do not|never)( please)?", t):
        return "shell_task"
    cmd_hit = _command_classify(raw)
    if cmd_hit:
        return cmd_hit
    if re.fullmatch(
            r"(please )?stop (the )?(pipewire|wireplumber|pipewire pulse|"
            r"bluetooth|networkmanager|docker|nginx|apache2?|mysql|"
            r"postgres(?:ql)?|ssh|sshd|cups)( service)?( please)?", t):
        return "service_stop"  # normal gate: session/full proceed
    if _SERVICE_RESTART.fullmatch(t):
        return "shell_task"
    # Prose: whole utterance, or one exact segment after 'then'
    # ("check disk then shutdown"). Argument-position keywords in a
    # real command (echo/grep/cat/git...) never reach here as a
    # whole-utterance match, so they stay shell_task.
    hit = _prose_classify(t)
    if hit:
        return hit
    for seg in re.split(r"\b(?:and )?then\b", t):
        hit = _prose_classify(seg.strip())
        if hit:
            return hit
    if re.fullmatch(r"(please )?(empty|clear)( the)? trash( now| please)?", t):
        return "empty_trash"  # normal gate: session/full proceed
    # Uninstall / .deb install: permission-gated (once mode asks,
    # session/full proceed) -- NOT always-confirm like shutdown/pay.
    if re.fullmatch(r"(please )?(uninstall( package)?|apt remove|"
                    r"apt get remove|apt purge|remove package|"
                    r"grim helper apt remove) "
                    r"[a-z0-9][a-z0-9+.\-]*", t) or re.fullmatch(
                    r"(please )?remove [a-z0-9][a-z0-9+.\-]* package", t) \
            or re.fullmatch(
                    r"(?i)(please )?(uninstall( package)?|apt remove|"
                    r"apt-get remove|apt purge|remove package) "
                    r"[a-z0-9][a-z0-9+.\-]*( please)?", raw.strip()):
        return "package_uninstall"
    if re.search(r"(?i)\b(install|grim-helper\s+install-deb|dpkg\s+-i)\b"
                 r"[^;|&`]*\.deb\b", raw):
        return "package_install_deb"
    return "shell_task"


_DESKTOP_GATED_ACTIONS = {"click_name", "click", "click_xy",
                          "double_click", "type", "key", "launch",
                          "clipboard_set", "copy_to_clipboard",
                          "save_file", "verify_save"}


def desktop_always_confirm(action, target="", text="", key_combo="",
                           target_window="") -> str | None:
    """Always-confirm classification for GUI click/type/key/launch:
    ONLY shutdown, system restart and pay. Power-menu Shutdown /
    Restart / Power Off targets, typed init 0/6, telinit,
    loginctl poweroff/reboot, systemctl power verbs, the
    Ctrl+Alt+Delete chord, and clicking a Pay/Checkout/Purchase
    button. Log out / suspend / hibernate / lock / Alt+F4 /
    restarting an app or service are NORMAL gui_action (once asks
    once, session/full proceed -- FULL never re-asks). Returns
    system_shutdown / system_restart / pay or None."""
    a = str(action or "").strip().lower()
    if a not in _DESKTOP_GATED_ACTIONS:
        return None
    # NEVER classify from target_window title or typed prose:
    # "turn off subtitles" / a window titled Shutdown is not a
    # system shutdown (live false-positive class, audit area 22).
    blob = f"{target or ''} {key_combo or ''}"
    low = blob.lower()
    typed = str(text or "").lower()
    chord = re.sub(r"[\s\-_]+", "+", low.replace("control", "ctrl"))
    if re.search(r"ctrl\+alt\+(delete|del)\b", chord):
        return "system_restart"
    if re.search(r"\b(init|telinit)\s*0\b", low + " " + typed):
        return "system_shutdown"
    if re.search(r"\b(init|telinit)\s*6\b", low + " " + typed):
        return "system_restart"
    if re.search(r"\b(systemctl|loginctl)\s+(poweroff|halt)\b", typed):
        return "system_shutdown"
    if re.search(r"\b(systemctl|loginctl)\s+reboot\b", typed):
        return "system_restart"
    # Typed exact power command (terminal intent), not prose:
    # "shutdown now" confirms, "turn off subtitles" does not.
    if re.fullmatch(r"\s*(sudo\s+)?(shutdown|poweroff|halt)(\s+.*)?", typed):
        return "system_shutdown"
    if re.fullmatch(r"\s*(sudo\s+)?(reboot|restart)(\s+(now|please))?\s*", typed):
        return "system_restart"
    if a in ("click_name", "click", "double_click", "click_xy"):
        t_target = _normalize(target)
        if re.search(r"\b(pay|payment|checkout|purchase|buy|donate|subscribe|send money|transfer|withdraw|order now|place order|confirm order|buy now)\b", t_target):
            return "pay"
    t = _normalize(target or "")
    if re.search(r"\b(shutdown|shut down|poweroff|power off|halt|"
                 r"systemctl (poweroff|halt)|loginctl poweroff)\b", t):
        return "system_shutdown"
    if re.search(r"\b(systemctl reboot|loginctl reboot)\b", t):
        return "system_restart"
    if re.search(r"\b(restart|reboot)\b", t):
        # Restarting an app/service by name is normal; restarting
        # the system (bare restart, restart computer/system/now)
        # always confirms.
        if re.search(r"\b(restart|reboot) (the )?"
                     r"(?!now\b|system\b|computer\b|pc\b|machine\b|"
                     r"laptop\b|device\b|host\b|server\b|zorin\b|"
                     r"grim\b|please\b)[a-z]", t):
            return None
        return "system_restart"
    return None

# Back-compat / discoverable alias for other modules.
classify_desktop_action = desktop_always_confirm

# ------------------------------------------------------------------ shell
_READONLY = {"ls", "df", "du", "free", "uptime", "whoami", "hostname",
             "date", "ip", "ss", "ps", "uname", "which", "id", "groups",
             "lsblk", "cat", "head", "tail", "wc", "grep", "find", "stat",
             "file", "readlink", "echo", "pwd", "basename", "dirname",
             "resolvectl", "dpkg-query",
             # Safe read-only expansion (exact patterns validated
             # below; mutating forms route to structured tools):
             "ping", "nmcli", "apt-cache", "lsusb", "lspci", "lscpu",
             "nproc", "hostnamectl", "timedatectl", "localectl",
             "bluetoothctl", "pactl", "wpctl", "gsettings", "xrandr",
             "wmctrl", "dig", "getent", "host", "nslookup",
             "traceroute", "tracepath", "gio", "sort", "uniq", "cut",
             "iw", "rfkill", "netstat", "route", "loginctl", "dmesg",
             "sensors", "vmstat", "lsmod", "printf"}
_WRITE_HOME = {"mkdir", "touch", "cp", "mv"}
_SYSTEM = {"systemctl", "journalctl", "apt", "dpkg"}
# Day-2 expansion: open a home file / play a home media file, and the
# gated grim-helper package actions (apt-remove / install-deb only,
# permission-gated in run_shell_task_sync via classify_task).
_OPENERS = {"xdg-open", "vlc", "grim-helper"}
ALLOWED_COMMANDS = _READONLY | _WRITE_HOME | _SYSTEM | _OPENERS
CAT_SIZE_CAP = 65536  # cat refuses bigger files; head/tail instead
_MEDIA_EXTS = {".mp3", ".wav", ".flac", ".ogg", ".opus", ".m4a", ".aac",
               ".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v", ".mpg",
               ".mpeg", ".wmv"}
_OPEN_BLOCKED_EXTS = {".desktop", ".sh", ".bash", ".zsh", ".py", ".pl",
                      ".rb", ".exe", ".msi", ".appimage", ".deb", ".run",
                      ".bin", ".elf", ".so"}
_DENIED_REASONS = {
    "sudo": "sudo is never run directly; package install/uninstall "
            "goes through the gated grim-helper ('install <package>' / "
            "'uninstall <package>')",
    "rm": "deleting goes to Trash via file_action trash (recoverable)",
    "rmdir": "deleting goes to Trash via file_action trash",
    "sh": "no shell interpreters; give one allowlisted command",
    "bash": "no shell interpreters; give one allowlisted command",
    "zsh": "no shell interpreters; give one allowlisted command",
    "curl": "web access goes through web_research/web_read/browser_action",
    "wget": "web access goes through web_research/web_read/browser_action",
    "python": "use the direct tool for the job (file_action, system_action, department_action); Grim does not run arbitrary code",
    "python3": "use the direct tool for the job (file_action, system_action, department_action); Grim does not run arbitrary code",
    "kill": "close the window with desktop_action close instead",
    "killall": "close the window with desktop_action close instead",
    "pkill": "close the window with desktop_action close instead",
    "chmod": "use desktop_action launch for apps or 'install <path.deb>' for installers; Grim does not chmod arbitrary files",
    "chown": "ownership changes need Mirza in a terminal; Grim routes files via file_action instead",
    "shutdown": "shutdown always needs Mirza's yes (say 'shut down')",
    "reboot": "restart always needs Mirza's yes (say 'restart')",
    "env": "environment can hold Grim's secrets; use 'whoami'/'hostname'/system_action for identity facts",
    "printenv": "environment can hold Grim's secrets; use 'whoami'/'hostname'/system_action for identity facts",
    "ssh": "remote shells are not run by Grim; check the server with department_action NET-25 ssh_status",
    "tar": "use file_action zip_make/unzip instead",
    "unzip": "use file_action unzip instead",
}
_DENIED = {"sudo", "doas", "pkexec", "su", "rm", "rmdir", "sh", "bash",
           "zsh", "dash", "fish", "dd", "shutdown", "reboot", "poweroff",
           "halt", "init", "kill", "killall", "pkill", "chmod", "chown",
           "mount", "umount", "mkfs", "useradd", "userdel", "passwd",
           "visudo", "crontab", "curl", "wget", "python", "python3",
           "perl", "ruby", "node", "env", "printenv", "xargs", "tee",
           "install", "ln", "tar", "zip", "unzip", "ssh", "nc", "ncat"}
# NOTE: gnome-shell is deliberately NOT here -- restarting/stopping
# the shell kills Mirza's whole session; it is never a user-service
# action in Grim's harness. systemctl stop of a listed service is
# service_stop is a normal gate action (session/full proceed).
_USER_SERVICES = {"pipewire", "wireplumber", "pipewire-pulse", "bluetooth",
                  "xdg-desktop-portal", "evolution-data-server"}
_META = re.compile(r"[;|&`<>]|\$\(|\$\{|\n|\r|\x00")
_UNIT = re.compile(r"^[A-Za-z0-9_@.\-]{1,80}$")
_PKG = re.compile(r"^[a-z0-9][a-z0-9+.\-]{0,80}$")


def _home() -> str:
    return os.path.realpath(os.path.expanduser("~"))


_PROTECTED_DIRS = {".ssh", ".gnupg", ".aws"}
# Whole subtrees (lowercase component sequences, matched anywhere in
# the path so a nested copy/backup of them is protected too):
# Grim data + config, autostart, Grim browser profile(s).
_PROTECTED_SEQS = {
    (".local", "share", "grim"),          # whole Grim data dir
    (".config", "grim"),                  # whole Grim config dir
    (".config", "autostart"),
    (".config", "fish"),
    (".local", "share", "grim", "browser-profile"),
    (".local", "share", "grim", "brave-profile"),
    (".config", "bravesoftware"),         # Grim browser profile tree
    (".config", "brave-browser"),
    (".config", "brave"),
}
_RC_FILES = {".bashrc", ".zshrc", ".profile", ".bash_profile",
             ".bash_login", ".bash_logout", ".zprofile", ".zshenv",
             ".zlogin", ".zlogout", ".inputrc", ".xprofile",
             ".xsessionrc", ".pam_environment"}


def _contains_seq(parts: list, seq: tuple) -> bool:
    n = len(seq)
    return any(tuple(parts[i:i + n]) == seq
               for i in range(len(parts) - n + 1))


def is_protected_rel(rel) -> bool:
    """Protected home-relative path? .ssh/.gnupg/.aws anywhere,
    whole .local/share/grim + .config/grim, autostart, Brave
    profile, .env* and *.pem/*.key anywhere, shell rc files."""
    parts = [str(x).lower() for x in (rel or []) if str(x) not in ("", ".")]
    if not parts:
        return False
    if any(part in _PROTECTED_DIRS for part in parts):
        return True
    if any(_contains_seq(parts, seq) for seq in _PROTECTED_SEQS):
        return True
    base = parts[-1]
    return bool(base.startswith(".env") or base.endswith((".pem", ".key"))
                or base in _RC_FILES)


# Back-compat private name (existing internal callers).
_is_protected_rel = is_protected_rel


def is_protected_path(path, home=None) -> bool:
    """THE shared protected-path predicate -- other modules import
    this instead of re-implementing their own lists:
        from core.harness import is_protected_path
    True for the whole ~/.local/share/grim, ~/.config/grim,
    ~/.ssh/.gnupg/.aws (anywhere), shell rc files, autostart,
    .env*, *.pem/*.key, and the Grim browser profile (incl. a custom
    GRIM_BROWSER_PROFILE). Lexical AND symlink-resolved forms are
    checked, so a symlink into a protected tree is protected.
    Empty/non-string input fails closed (True). Paths outside home
    are still checked for the anywhere rules above."""
    if not isinstance(path, (str, os.PathLike)) or not str(path).strip():
        return True
    home_real = os.path.realpath(os.path.expanduser(str(home))) \
        if home else _home()
    raw = os.path.expanduser(str(path))
    if not os.path.isabs(raw):
        raw = os.path.join(home_real, raw)
    browser_profile = os.environ.get("GRIM_BROWSER_PROFILE", "").strip()
    for candidate in {os.path.normpath(raw), os.path.realpath(raw)}:
        if browser_profile:
            brave_real = os.path.realpath(os.path.expanduser(browser_profile))
            if candidate == brave_real or candidate.startswith(
                    brave_real + os.sep):
                return True
        parts = [x.lower() for x in candidate.split(os.sep) if x]
        if is_protected_rel(parts):
            return True
        if candidate == home_real or candidate.startswith(home_real + os.sep):
            rel = os.path.relpath(candidate, home_real).split(os.sep)
            if is_protected_rel(rel):
                return True
    return False


# Discoverable alias for other modules.
protected_path = is_protected_path


def _home_path(arg: str) -> str | None:
    """Resolve arg against home; None if it escapes home/protected."""
    p = os.path.expanduser(str(arg))
    if not os.path.isabs(p):
        p = os.path.join(_home(), p)
    real = os.path.realpath(p)
    home = _home()
    if real != home and not real.startswith(home + os.sep):
        return None
    rel = os.path.relpath(real, home).split(os.sep)
    if _is_protected_rel(rel) or is_protected_path(arg):
        return None
    return real


def _rel_of(arg: str) -> list:
    real = _home_path(arg)
    if real is None:
        return []
    return os.path.relpath(real, _home()).split(os.sep)


# Per-command flag allowlists. Unknown flags, combined short flags
# (-la, -rf, -tulpn) and --opt=value are REJECTED unless the exact
# token is listed (ps --sort=-%mem). Value flags consume one arg.
_FLAG_SPEC = {
    "ls": ({"-l", "-a", "-h", "-t", "-r", "-S", "-1", "--all",
            "--almost-all", "--human-readable", "--reverse"}, {}),
    "df": ({"-h", "-T", "--human-readable"}, {}),
    "du": ({"-h", "-s", "-a", "-c", "--human-readable", "--summarize",
            "--total"}, {"-d": "depth"}),
    "free": ({"-h", "-m", "-g", "--human"}, {}),
    "uptime": ({"-p", "-s"}, {}),
    "whoami": (set(), {}),
    "hostname": ({"-I", "-i", "-f", "-d", "-s", "-A",
                  "--all-ip-addresses", "--fqdn", "--domain",
                  "--short"}, {}),
    "date": ({"-u", "-R", "-I", "--utc", "--rfc-email",
              "--iso-8601"}, {}),
    "ip": ({"-brief", "-br", "-s", "-4", "-6", "-j", "-json"}, {}),
    "ss": ({"-t", "-u", "-l", "-p", "-n", "-a", "-4", "-6", "--tcp",
            "--udp", "--listening", "--processes", "--numeric",
            "--all"}, {}),
    "ps": ({"-a", "-u", "-x", "-e", "-f", "--sort=-%mem",
            "--sort=-%cpu"}, {}),
    "uname": ({"-a", "-r", "-s", "-m", "-n", "-v", "-o", "--all",
               "--kernel-release", "--kernel-name", "--machine"}, {}),
    "which": ({"-a"}, {}),
    "id": ({"-u", "-g", "-n", "-G"}, {}),
    "groups": (set(), {}),
    "lsblk": ({"-f", "-l", "-d", "--fs", "--list", "--nodeps"}, {}),
    "cat": ({"-n", "-b", "-s", "--number"}, {}),
    "head": (set(), {"-n": "lines", "-c": "bytes"}),
    "tail": (set(), {"-n": "lines", "-c": "bytes"}),
    "wc": ({"-l", "-w", "-c", "-m", "--lines", "--words", "--bytes",
            "--chars"}, {}),
    "grep": ({"-i", "-n", "-v", "-w", "-x", "-F", "-E", "-c", "-l",
              "-q", "--ignore-case", "--line-number", "--invert-match",
              "--word-regexp", "--fixed-strings",
              "--extended-regexp", "--count", "--files-with-matches"},
             {"-m": "count", "-e": "pattern", "-A": "context",
              "-B": "context", "-C": "context"}),
    "find": (set(), {}),  # predicates parsed exactly below
    "stat": (set(), {}),
    "file": ({"-b", "--brief"}, {}),
    "readlink": ({"-f", "-e", "-m", "--canonicalize"}, {}),
    "echo": ({"-n"}, {}),
    "pwd": ({"-L", "-P"}, {}),
    "basename": (set(), {}),
    "dirname": (set(), {}),
    "mkdir": ({"-p", "--parents"}, {}),
    "touch": ({"-c", "--no-create"}, {}),
    "cp": ({"-r", "-R", "-a", "-f", "-n", "-v", "--recursive",
            "--archive", "--force", "--no-clobber", "--verbose"}, {}),
    "mv": ({"-f", "-n", "-v", "--force", "--no-clobber",
            "--verbose"}, {}),
    "systemctl": ({"--user", "--failed", "--no-legend", "--plain",
                   "--no-pager", "--all"}, {}),
    "journalctl": ({"--no-pager", "--reverse", "-r", "--user"},
                   {"-n": "jlines", "-u": "unit", "-p": "priority"}),
    "apt": ({"--upgradable", "--installed"}, {}),
    # -i/-r/--purge are parsed only so validate can refuse them with
    # the exact gated route; they are never executed.
    "dpkg": ({"-l", "-s", "--list", "--status", "-i", "--install",
              "-r", "--remove", "--purge"}, {}),
    "xdg-open": (set(), {}),   # exactly one home path, no flags
    "vlc": (set(), {}),        # exactly one home media file, no flags
    "grim-helper": (set(), {}),  # apt-remove <pkg> / install-deb <path>
    # exact read-only forms validated below (no pipe/redirect ever)
    "resolvectl": (set(), {}),
    "dpkg-query": ({"-W", "-l", "--show", "--list"}, {}),
    # Safe read-only expansion: exact flags only, patterns below.
    "ping": ({"-4", "-6", "-n", "-q"}, {"-c": "count", "-W": "count",
                                        "-w": "count"}),
    "nmcli": ({"-t", "--terse"}, {"-f": "pattern", "-g": "pattern", "--fields": "pattern", "--get-values": "pattern"}),
    "apt-cache": ({"--names-only", "--installed", "-n"}, {}),
    "lsusb": ({"-t", "-v"}, {}),
    "lspci": ({"-k", "-nn", "-v", "-t"}, {}),
    "lscpu": ({"-e", "-p", "--extended", "--parse"}, {}),
    "nproc": ({"--all"}, {}),
    "hostnamectl": ({"--static", "--transient", "--pretty",
                     "--no-pager"}, {}),
    "timedatectl": ({"--no-pager"}, {}),
    "localectl": ({"--no-pager"}, {}),
    "bluetoothctl": (set(), {}),
    "pactl": (set(), {}),
    "wpctl": (set(), {}),
    "gsettings": (set(), {}),
    "xrandr": ({"--query", "--listmonitors", "--listproviders",
                "--current"}, {}),
    "wmctrl": ({"-l", "-d", "-m", "-G", "-p"}, {}),
    "dig": ({"+short", "+noall", "+answer", "+time=3", "+tries=1"},
            {}),
    "getent": (set(), {}),
    "host": ({"-t"}, {}),
    "nslookup": (set(), {}),
    "traceroute": ({"-n", "-4", "-6"}, {"-m": "count", "-w": "count"}),
    "tracepath": ({"-n", "-4", "-6"}, {"-m": "count"}),
    "gio": ({"--list", "--empty"}, {}),
    "sort": ({"-r", "-n", "-u", "-h", "--reverse", "--numeric-sort",
              "--unique", "--human-numeric-sort"}, {}),
    "uniq": ({"-c", "-d", "-u", "--count"}, {}),
    "cut": (set(), {"-d": "pattern", "-f": "pattern", "-c": "pattern"}),
    "iw": (set(), {}),
    "rfkill": (set(), {}),
    "netstat": ({"-t", "-u", "-l", "-n", "-p", "-a", "-r",
                 "--tcp", "--udp", "--listening", "--numeric"}, {}),
    "route": ({"-n", "-e"}, {}),
    "loginctl": ({"--no-pager"}, {}),
    "dmesg": ({"-T", "-H", "--human", "--ctime"}, {"-l": "pattern",
                                                  "--level": "pattern"}),
    "sensors": ({"-u", "-f"}, {}),
    "vmstat": ({"-s", "-d"}, {}),
    "lsmod": (set(), {}),
    "printf": (set(), {}),
}
_VALUE_OK = {
    "depth": lambda v: v.isdigit() and int(v) <= 5,
    "lines": lambda v: v.isdigit() and 1 <= int(v) <= 500,
    "bytes": lambda v: v.isdigit() and 1 <= int(v) <= 20000,
    "count": lambda v: v.isdigit() and 1 <= int(v) <= 1000,
    "context": lambda v: v.isdigit() and int(v) <= 10,
    "pattern": lambda v: 0 < len(v) <= 200,
    "jlines": lambda v: v.isdigit() and 1 <= int(v) <= 200,
    "unit": lambda v: bool(_UNIT.fullmatch(v)),
    "priority": lambda v: v in ("0", "1", "2", "3", "4", "5", "6",
                                "7", "emerg", "alert", "crit", "err",
                                "warning", "notice", "info", "debug"),
}
_HOME_PATH_CMDS = {"cat", "head", "tail", "wc", "stat", "file",
                   "readlink", "ls", "du", "mkdir", "touch", "cp", "mv"}
_NO_PLAIN = {"free", "uptime", "whoami", "hostname", "ss", "uname",
             "lsblk", "pwd", "journalctl", "nproc", "lsmod",
             "sensors", "xrandr", "wmctrl", "route"}
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+\-]*$")


_OPT_VALUE = {
    "journalctl": {"--lines": "jlines", "--unit": "unit",
                   "--priority": "priority"},
    "systemctl": {"--type": "pattern"},
    "grep": {"--max-count": "count", "--context": "context",
             "--after-context": "context",
             "--before-context": "context"},
    "du": {"--max-depth": "depth"},
    "head": {"--lines": "lines", "--bytes": "bytes"},
    "tail": {"--lines": "lines", "--bytes": "bytes"},
    "ls": {"--sort": "pattern"},
    "dmesg": {"--level": "pattern"},
    "cut": {"--delimiter": "pattern", "--fields": "pattern",
            "--characters": "pattern"},
}


def _parse_flags(prog, args):
    """-> (flags, plain, values, error). Safe expansion: combined
    short flags (-la, -tulnp) when every letter is allowlisted,
    attached values (-n5), known --opt=value, and '--' separator.
    Unknown flags still refused with the exact flag named."""
    allowed, value_flags = _FLAG_SPEC[prog]
    flags, plain, values = [], [], {}
    i = 0
    while i < len(args):
        x = args[i]
        if x == "--":
            plain.extend(args[i + 1:])
            break
        if x.startswith("-") and x != "-":
            if prog in ("head", "tail") and re.fullmatch(r"-n\d+", x):
                if not _VALUE_OK["lines"](x[2:]):
                    return None, None, None, f"bad value for {prog} -n: {x[2:]}"
                values["-n"] = x[2:]
                flags.append("-n")
                i += 1
                continue
            if "=" in x and x.startswith("--"):
                opt, _, val = x.partition("=")
                kind = _OPT_VALUE.get(prog, {}).get(opt)
                if kind and _VALUE_OK[kind](val):
                    values[opt] = val
                    flags.append(opt)
                    i += 1
                    continue
                return None, None, None, (
                    f"{prog} {x}: --opt=value only for "
                    f"{', '.join(sorted(_OPT_VALUE.get(prog, {}))) or 'none here'} "
                    "with a valid value")
            if x in value_flags:
                if i + 1 >= len(args):
                    return None, None, None, f"{prog} {x} needs a value"
                v = args[i + 1]
                if not _VALUE_OK[value_flags[x]](v):
                    return None, None, None, f"bad value for {prog} {x}: {v}"
                values[x] = v
                flags.append(x)
                i += 2
                continue
            # attached value: -c3, -n50, -d, (cut)
            if len(x) > 2 and not x.startswith("--") \
                    and x[:2] in value_flags \
                    and _VALUE_OK[value_flags[x[:2]]](x[2:]):
                values[x[:2]] = x[2:]
                flags.append(x[:2])
                i += 1
                continue
            if x not in allowed:
                # combined short flags: every letter allowlisted
                if re.fullmatch(r"-[A-Za-z]{2,}", x) and all(
                        f"-{c}" in allowed for c in x[1:]):
                    flags.extend(f"-{c}" for c in x[1:])
                    i += 1
                    continue
                # long flag with separate value (journalctl --lines 50)
                kind = _OPT_VALUE.get(prog, {}).get(x)
                if kind and i + 1 < len(args) \
                        and _VALUE_OK[kind](args[i + 1]):
                    values[x] = args[i + 1]
                    flags.append(x)
                    i += 2
                    continue
                return None, None, None, (
                    f"{prog} {x}: flag not in the safe read-only "
                    f"set for {prog} ({', '.join(sorted(allowed)) or 'none'}); "
                    "give the plain form or use the structured tool")
            flags.append(x)
        else:
            plain.append(x)
        i += 1
    return flags, plain, values, None

def _validate_find(args) -> str | None:
    """find <home-path> [exact predicates only]. No -exec/-delete/
    -fprint/-fls/-printf/-newer/-o/-a/parentheses."""
    if not args or _home_path(args[0]) is None:
        return "find needs one starting path inside home (not protected)"
    i = 1
    while i < len(args):
        x = args[i]
        if x in ("-maxdepth", "-mindepth"):
            if i + 1 >= len(args) or not args[i + 1].isdigit() \
                    or int(args[i + 1]) > 6:
                return f"find {x} must be 0-6"
            i += 2
        elif x in ("-name", "-iname"):
            if i + 1 >= len(args) or len(args[i + 1]) > 100 \
                    or "/" in args[i + 1]:
                return f"find {x} needs a plain glob (no /)"
            i += 2
        elif x == "-type":
            if i + 1 >= len(args) or args[i + 1] not in ("f", "d", "l"):
                return "find -type must be f, d or l"
            i += 2
        elif x == "-size":
            if i + 1 >= len(args) or not re.fullmatch(
                    r"[+\-]?\d+[kMG]?", args[i + 1]):
                return "find -size must look like +10M / -500k"
            i += 2
        elif x == "-mtime":
            if i + 1 >= len(args) or not re.fullmatch(
                    r"[+\-]?\d{1,4}", args[i + 1]):
                return "find -mtime must be days like -7"
            i += 2
        elif x in ("-empty", "-print"):
            i += 1
        else:
            return (f"find {x} does not run as raw shell; use "
                    "file_action find/trash for that job")
    return None


_HELPER_PROTECTED_PKGS = {"sudo", "apt", "dpkg", "systemd", "python3",
                          "bash", "coreutils", "libc6", "login", "passwd"}


def _validate_grim_helper(args) -> str | None:
    """grim-helper apt-remove <pkg> | install-deb <home .deb> ONLY.
    Both are permission-gated by classify_task/run_shell_task_sync."""
    if len(args) != 2:
        return ("grim-helper exact forms only: 'grim-helper apt-remove "
                "<package>' or 'grim-helper install-deb <path.deb>' "
                "(both permission-gated)")
    action, arg = args
    if action == "apt-remove":
        if not _PKG.fullmatch(arg):
            return f"grim-helper apt-remove: bad package name {arg!r}"
        if arg in _HELPER_PROTECTED_PKGS:
            return (f"grim-helper apt-remove {arg}: protected system "
                    "package, removal blocked")
        return None
    if action == "install-deb":
        if not arg.lower().endswith(".deb"):
            return "grim-helper install-deb needs a .deb file path"
        if _home_path(arg) is None:
            return f"grim-helper install-deb: path outside home / protected: {arg}"
        return None
    if action == "apt-install":
        return ("grim-helper apt-install is not called directly; "
                "use 'install <package>'")
    return (f"grim-helper {action} is not allowlisted; only apt-remove "
            "<package> and install-deb <path.deb> (permission-gated)")


def validate_argv(argv, allow_power=False) -> str | None:
    """None = allowed; else exact refusal reason. No shell, ever.
    Per-command flag allowlists + exact positional patterns."""
    if not argv or not all(isinstance(x, str) and x for x in argv):
        return "empty command"
    if len(argv) > 32 or any(len(x) > 500 for x in argv):
        return "command too long"
    prog = os.path.basename(argv[0])
    if prog != argv[0] and not argv[0].startswith(("/usr/bin/", "/bin/")):
        return f"command path not allowed: {argv[0]}"
    if prog in _DENIED:
        reason = _DENIED_REASONS.get(
            prog, "use the direct tool for that job (file_action, "
                  "system_action, desktop_action, browser_action)")
        return (f"'{prog}' does not run as raw shell: {reason}. "
                "Grim already routes the safe form to that "
                "structured tool — give that exact form.")
    if allow_power and argv in (["systemctl", "poweroff"],
                                ["systemctl", "reboot"],
                                ["systemctl", "hibernate"],
                                ["systemctl", "suspend"]):
        return None
    if prog not in ALLOWED_COMMANDS:
        close = difflib.get_close_matches(
            prog, sorted(ALLOWED_COMMANDS), n=3, cutoff=0.6)
        hint = (f" Closest safe commands: {', '.join(close)}."
                if close else "")
        return (f"'{prog}' is not a command Grim runs raw.{hint} "
                "Safe read-only commands include ls/cat/df/free/ip/"
                "ss/ps/ping/nmcli/apt-cache/dpkg-query/resolvectl; "
                "files go to file_action, network to "
                "department_action NET-*, packages to system_api "
                "package_search/package_install, apps to "
                "desktop_action launch.")
    args = argv[1:]
    for arg in args:
        if _META.search(arg):
            return ("shell metacharacters are not allowed in "
                    f"{prog} arguments (no ; && | $() backticks or "
                    "redirects); give one plain allowlisted command")
    if prog == "find":
        return _validate_find(args)
    if prog == "grim-helper":
        return _validate_grim_helper(args)
    flags, plain, values, err = _parse_flags(prog, args)
    if err:
        return err

    if prog in _NO_PLAIN and plain:
        return f"{prog} takes no arguments here: {' '.join(plain)}"
    if prog == "date":
        if len(plain) > 1 or (plain and not re.fullmatch(
                r"\+[%A-Za-z0-9 :._/\-]+", plain[0])):
            return "date is read-only here: date [-u|-R|-I] [+FORMAT]"
        return None
    if prog == "ps":
        if plain not in ([], ["aux"]):
            return "ps exact patterns only: ps / ps aux [--sort=-%mem]"
        if any(f.startswith("--sort") for f in flags) and plain != ["aux"]:
            return "ps --sort only with: ps aux --sort=-%mem"
        return None
    if prog == "ip":
        if not plain or plain[0] not in ("address", "addr", "a", "link",
                                          "route", "r"):
            return "ip is read-only here: ip [-brief] address/link/route"
        rest = plain[1:]
        if rest and rest[0] in ("show", "list"):
            rest = rest[1:]
        if rest:
            if rest == ["default"] and plain[0] in ("route", "r"):
                return None
            if len(rest) == 2 and rest[0] == "dev" \
                    and _NAME.fullmatch(rest[1]):
                return None
            return ("ip changes do not run as raw shell; use "
                    "department_action NET-* (wifi/DNS/routes) — "
                    "ip here is read-only address/link/route")
        return None
    if prog == "resolvectl":
        # exact read-only: resolvectl [status] | resolvectl dns [iface]
        if flags or plain not in ([], ["status"], ["dns"]) and not (
                len(plain) == 2 and plain[0] == "dns"
                and _NAME.fullmatch(plain[1])):
            return ("resolvectl is read-only here: resolvectl status / "
                    "resolvectl dns [interface] (DNS changes go "
                    "through department_action NET-05 dns_set)")
        return None
    if prog == "dpkg-query":
        # exact read-only: dpkg-query -W|-l [pattern] (count/search
        # without a pipe; structured tools: system_api
        # package_count / package_search_installed)
        if len(flags) != 1 or len(plain) > 1 or (plain and not
                re.fullmatch(r"[a-z0-9][a-z0-9+.\-*?]{0,80}",
                             plain[0])):
            return ("dpkg-query is read-only here: dpkg-query -W "
                    "[pattern] / dpkg-query -l [pattern]")
        return None
    if prog == "systemctl":
        user = "--user" in flags
        if "--failed" in flags:
            if plain:
                return "systemctl --failed takes no unit"
            return None
        if not plain:
            return "systemctl needs status/is-active/--failed/list-units"
        cmd, rest = plain[0], plain[1:]
        if cmd in ("status", "is-active", "is-enabled"):
            if len(rest) != 1 or not _UNIT.fullmatch(rest[0]):
                return f"systemctl {cmd} needs exactly one unit"
            if "--all" in flags or "--plain" in flags \
                    or "--no-legend" in flags:
                return f"systemctl {cmd}: flag not allowed here"
            return None
        if cmd in ("restart", "start", "stop"):
            unit = rest[0].replace(".service", "") if len(rest) == 1 else ""
            if not user or unit not in _USER_SERVICES:
                return ("only --user restart/start/stop of exactly one "
                        f"known user service ({', '.join(sorted(_USER_SERVICES))})")
            return None
        if cmd in ("list-units", "list-timers", "is-system-running"):
            if rest:
                return f"systemctl {cmd} takes no arguments here"
            return None
        return (f"systemctl {cmd} does not run as raw shell; use "
                "system_api service_restart for a restart, or "
                "systemctl status/is-active/--failed to inspect")
    if prog == "journalctl":
        return None  # flags/values already exact; plain rejected above
    if prog == "apt":
        if not plain:
            return "apt needs a subcommand: apt list/search/show (read-only)"
        cmd, rest = plain[0], plain[1:]
        if cmd not in ("list", "search", "show"):
            routes = {
                "install": "use 'install <package>' (gated grim-helper)",
                "remove": "use 'uninstall <package>' (permission-gated)",
                "purge": "use 'uninstall <package>' (permission-gated)",
                "update": "updates run via the gated helper during install",
                "upgrade": "use system_api package_updates to see pending upgrades first",
                "autoremove": "use 'uninstall <exact package>' per package (fuzzy search first if unsure)",
            }
            return (f"apt {cmd} does not run as raw shell: "
                    + routes.get(cmd, "apt is read-only here "
                                      "(list/search/show)"))
        if cmd == "list":
            if len(rest) > 1 or (rest and not re.fullmatch(
                    r"[a-z0-9][a-z0-9+.\-*?]{0,80}", rest[0])):
                return "apt list [--upgradable|--installed] [package]"
        elif cmd == "search":
            if flags or not (1 <= len(rest) <= 3) or \
                    any(not _NAME.fullmatch(x) for x in rest):
                return "apt search needs 1-3 plain search terms, no flags"
        elif len(rest) != 1 or not _NAME.fullmatch(rest[0]) or flags:
            return "apt show needs exactly one package, no flags"
        return None
    if prog == "dpkg":
        # exact: dpkg -l [pkg] | dpkg -s pkg (no -i/-r/--purge ever,
        # not even combined with -l)
        if any(f in ("-i", "--install") for f in flags) or \
                "-i" in plain:
            return ("dpkg -i routes to the gated helper: use 'install <path.deb>' "
                    "(permission-gated grim-helper install-deb)")
        if any(f in ("-r", "--remove", "--purge") for f in flags):
            return ("dpkg remove/purge routes to the gated helper: use "
                    "'uninstall <package>' (permission-gated)")
        if len(flags) != 1:
            return "dpkg is read-only here: dpkg -l [pkg] / dpkg -s pkg"
        if flags[0] in ("-s", "--status") and len(plain) != 1:
            return "dpkg -s needs exactly one package"
        if len(plain) > 1 or (plain and not re.fullmatch(
                r"[a-z0-9][a-z0-9+.\-*?]{0,80}", plain[0])):
            return "dpkg needs at most one package name"
        return None
    if prog in ("xdg-open", "vlc"):
        if flags:
            return f"{prog} takes no flags here: {prog} <one home path>"
        if len(plain) != 1:
            return f"{prog} needs exactly one path inside home"
        resolved = _home_path(plain[0])
        if resolved is None:
            return f"{prog}: path outside home / protected: {plain[0]}"
        ext = os.path.splitext(plain[0])[1].lower()
        if prog == "vlc":
            if ext not in _MEDIA_EXTS:
                return (f"vlc only plays media files here "
                        f"({', '.join(sorted(_MEDIA_EXTS))}); "
                        f"{plain[0]} is not one")
        else:
            if ext in _OPEN_BLOCKED_EXTS:
                return (f"xdg-open will not open executable/installer "
                        f"files ({ext}); .deb files go through "
                        "'install <path.deb>' (permission-gated)")
            if os.path.isfile(resolved) and os.access(resolved, os.X_OK) \
                    and not ext:
                return ("xdg-open will not run an executable file; "
                        "open documents/media/folders only")
        return None
    if prog == "grep":
        files = plain if "-e" in values else plain[1:]
        if "-e" not in values and not plain:
            return "grep needs a pattern and one file in home"
        if not files:
            return "grep needs a file in home (no stdin/recursive)"
        for f in files:
            if _home_path(f) is None:
                return f"path outside home / protected: {f}"
        return None
    if prog in ("which", "id", "groups"):
        if prog == "which" and not plain:
            return "which needs a command name"
        if prog in ("id", "groups") and len(plain) > 1:
            return f"{prog} takes at most one username"
        if any(not _NAME.fullmatch(x) for x in plain):
            return f"{prog}: bad name"
        return None
    if prog in ("basename", "dirname"):
        return None if len(plain) == 1 else f"{prog} needs one path"
    if prog == "df":
        if len(plain) > 1:
            return "df takes at most one path"
        if plain and _home_path(plain[0]) is None:
            return f"path outside home / protected: {plain[0]}"
        return None
    if prog == "cat" and plain == ["/etc/resolv.conf"] and \
            set(flags) <= {"-n", "-b", "-s", "--number"}:
        return None  # exact read-only DNS config (structured: NET-05)
    if prog in _HOME_PATH_CMDS:
        if prog in ("cat", "head", "tail", "wc", "stat", "file",
                    "readlink", "mkdir", "touch", "du") and not plain:
            return f"{prog} needs a path inside home"
        if prog in ("cp", "mv") and len(plain) < 2:
            return f"{prog} needs source and destination inside home"
        for pth in plain:
            if _home_path(pth) is None:
                return f"path outside home / protected: {pth}"
        if prog == "cat":
            for pth in plain:
                resolved = _home_path(pth)
                if resolved and os.path.isfile(resolved):
                    size = os.path.getsize(resolved)
                    if size > CAT_SIZE_CAP:
                        return (f"cat refused: {pth} is {size} bytes "
                                f"(cap {CAT_SIZE_CAP}); use "
                                "'head -n 100 <path>' instead")
                    try:
                        with open(resolved, "rb") as fh:
                            if b"\x00" in fh.read(8192):
                                return (f"cat refused: {pth} looks "
                                        "binary; use file_action info "
                                        "or convert_file instead")
                    except OSError:
                        pass
        if prog in ("cp", "mv"):
            # moving/copying home or .config wholesale would carry
            # .env/.ssh/.config/grim along with it
            for pth in plain:
                if _rel_of(pth) in ([], ["."], [".config"], [".local"]):
                    return (f"{prog} of home/.config/.local wholesale "
                            "is refused (protected files inside); copy named folders instead")
        return None
    if prog in ("sort", "uniq", "cut"):
        if not plain:
            return (f"{prog} needs one file in home here, or use "
                    f"it as a pipe filter: ls ~ | {prog}")
        for pth in plain:
            if _home_path(pth) is None:
                return f"path outside home / protected: {pth}"
        return None
    if prog == "printf":
        return None if plain else "printf needs a format/text"
    if prog == "ping":
        if len(plain) != 1 or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9.\-:]{0,252}", plain[0]):
            return "ping needs exactly one host/IP (structured: department_action NET ping)"
        return None
    if prog in ("traceroute", "tracepath", "host", "nslookup"):
        hosts = [x for x in plain if x not in ("A", "AAAA", "MX",
                                               "TXT", "NS", "CNAME")]
        if not (1 <= len(hosts) <= 2) or any(
                not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.\-:]{0,252}",
                                 h) for h in hosts):
            return f"{prog} needs one host/IP (structured: network dns_lookup/traceroute)"
        return None
    if prog == "dig":
        hosts = [x for x in plain if not x.startswith(("+", "@"))]
        if len(hosts) != 1:
            return "dig needs one host (structured: network dns_lookup)"
        return None
    if prog == "getent":
        if plain and plain[0] in ("ahosts", "hosts", "passwd",
                                  "group", "services", "protocols") \
                and len(plain) <= 2:
            return None
        return "getent is read-only here: getent ahosts|hosts|passwd|group [key]"
    if prog == "nmcli":
        joined = " ".join(plain)
        if re.fullmatch(
                r"(general status|device status|device wifi list|"
                r"connection show( --active)?|radio wifi|"
                r"device show [A-Za-z0-9_.-]+|"
                r"connection show [A-Za-z0-9 _.\-+@]+)", joined):
            return None
        return ("nmcli changes route to structured network tools: "
                "wifi connect/disconnect, dns_set, vpn_up/down "
                "(department_action NET-*); nmcli here is read-only "
                "status/list/show")
    if prog == "apt-cache":
        if plain and plain[0] in ("search", "show", "policy",
                                  "pkgnames", "depends", "rdepends",
                                  "madison") and len(plain) <= 4:
            return None
        return ("apt-cache is read-only here: search/show/policy/"
                "pkgnames <package> (structured: system_api "
                "package_search)")
    if prog in ("lsusb", "lspci", "lscpu", "vmstat"):
        return None if len(plain) <= 1 else f"{prog} takes at most one argument here"
    if prog in ("hostnamectl", "timedatectl", "localectl"):
        if plain in ([], ["status"], ["show"]):
            return None
        return f"{prog} is read-only here: {prog} status (changes via system_action)"
    if prog == "bluetoothctl":
        if plain and plain[0] in ("show", "list", "devices",
                                  "paired-devices", "info") \
                and len(plain) <= 2:
            return None
        return ("bluetoothctl pair/connect routes to department_"
                "action BT-*; here: show/list/devices/info")
    if prog == "pactl":
        if plain and plain[0] in ("info", "list",
                                  "get-default-sink",
                                  "get-default-source",
                                  "get-sink-volume",
                                  "get-source-volume") \
                and len(plain) <= 3:
            return None
        return ("pactl changes route to system_action volume / "
                "department_action AUD-*; here: info/list/get-*")
    if prog == "wpctl":
        if plain and plain[0] in ("status", "inspect",
                                  "get-volume") and len(plain) <= 2:
            return None
        return "wpctl is read-only here: status/get-volume (volume via system_action)"
    if prog == "gsettings":
        if plain and plain[0] in ("get", "list-schemas", "list-keys",
                                  "range", "describe",
                                  "list-recursively") \
                and len(plain) <= 3:
            return None
        return ("gsettings set routes to system_action "
                "theme/wallpaper/settings; here: gsettings get "
                "<schema> <key>")
    if prog == "iw":
        if plain in (["dev"],) or (len(plain) == 3
                                   and plain[0] == "dev"
                                   and plain[2] in ("link", "info",
                                                    "scan")):
            return None
        return "iw is read-only here: iw dev / iw dev <iface> link|scan (wifi via NET-*)"
    if prog == "rfkill":
        if plain in ([], ["list"]) or (len(plain) == 2
                                       and plain[0] == "list"):
            return None
        return "rfkill block/unblock routes to network wifi tools; here: rfkill list"
    if prog == "gio":
        if plain == ["trash"] and flags == ["--list"] or \
                plain == ["list", "trash://"]:
            return None
        if plain == ["trash"] and flags == ["--empty"]:
            return ("gio trash --empty routes to file_action "
                    "empty_trash (direct gio + Trash clear, "
                    "verified); say 'empty trash'")
        return "gio is read-only here: gio trash --list (empty via file_action empty_trash)"
    if prog == "loginctl":
        if plain and plain[0] in ("list-sessions", "list-users",
                                  "session-status",
                                  "user-status") and len(plain) <= 2:
            return None
        return "loginctl power/session changes run via say 'log out'/'restart' (restart always confirms); here: list-sessions"
    if prog == "dmesg":
        return None if not plain else "dmesg takes flags only here (journal via system_api journal_errors)"
    if prog == "netstat":
        return None if not plain else "netstat takes flags only here (structured: network ports_list)"
    if prog == "echo":
        return None
    return None



_INTENTS = [
    (re.compile(r"\b(disk space|free space|storage space|how much disk)\b"),
     ["df", "-h", "~"]),
    (re.compile(r"\b(memory usage|ram usage|how much ram|free memory)\b"),
     ["free", "-h"]),
    (re.compile(r"^uptime$|\bhow long.*(running|up)\b"), ["uptime"]),
    (re.compile(r"\b(ip address|my ip|network address)\b"),
     ["ip", "-brief", "address"]),
    (re.compile(r"\b(who am i|my username)\b"), ["whoami"]),
    (re.compile(r"\b(kernel version|linux version)\b"), ["uname", "-r"]),
    (re.compile(r"\b(top processes|list processes|running processes|what is running)\b"),
     ["ps", "aux", "--sort=-%mem"]),
    (re.compile(r"\b(check (for )?updates|available updates|upgradable)\b"),
     ["apt", "list", "--upgradable"]),
    (re.compile(r"\b(failed services?|failed units?|service failures?|"
                r"which services? failed|any failed)\b"),
     ["systemctl", "--failed", "--no-legend", "--plain"]),
    (re.compile(r"\b(open ports|listening ports)\b"),
     ["ss", "-t", "-u", "-l", "-p", "-n"]),
    (re.compile(r"\b(dns servers?|nameservers?|resolv conf)\b"),
     ["resolvectl", "status"]),
    (re.compile(r"\b(gateway|default route)\b"),
     ["ip", "route", "show", "default"]),
]


def _expand_friendly_arg(arg: str) -> str:
    """~/desktop/x and desktop/x -> ~/Desktop/x (friendly folders),
    only when the literal lowercase path does not already exist."""
    raw = os.path.expanduser(arg) if arg.startswith("~") else arg
    home = _home()
    if os.path.isabs(raw):
        if raw == home or raw.startswith(home + os.sep):
            rel = os.path.relpath(raw, home)
            first, _, rest = rel.partition(os.sep)
            friendly = _FRIENDLY_WRITE_DIRS.get(first.lower())
            if friendly and first != friendly and not os.path.lexists(raw):
                return os.path.join(home, friendly, rest) if rest \
                    else os.path.join(home, friendly)
        return raw
    first, _, rest = raw.partition("/")
    friendly = _FRIENDLY_WRITE_DIRS.get(first.lower())
    if friendly:
        return os.path.join(home, friendly, rest) if rest \
            else os.path.join(home, friendly)
    return raw


# --- structured routing: blocked raw shell -> the tool that does it --
# Payload: (module, action, target, text, gate_action). The single
# permission gate in _run_shell_task_inner checks gate_action (mode
# semantics handled by core.permissions); execution itself never
# asks again and never says a vague "harness blocks".
def _structured(module, action, target="", text="", gate=None):
    return "structured", (module, action, target, text,
                          gate or action)


def _split_outside_quotes(raw, ops):
    """Split on operators outside quotes -> [(op_before, segment)].
    ops longest-first. Returns None if no operator found."""
    parts, buf, quote, i, found = [], [], None, 0, False
    op_before = ""
    while i < len(raw):
        c = raw[i]
        if quote:
            buf.append(c)
            if c == quote:
                quote = None
            i += 1
            continue
        if c in ("'", '"'):
            quote = c
            buf.append(c)
            i += 1
            continue
        hit = next((op for op in ops if raw.startswith(op, i)), None)
        if hit:
            parts.append((op_before, "".join(buf).strip()))
            op_before, buf, found = hit, [], True
            i += len(hit)
            continue
        buf.append(c)
        i += 1
    if not found:
        return None
    parts.append((op_before, "".join(buf).strip()))
    return parts


def _expand_safe_vars(raw):
    """$HOME/${HOME}/$USER expansion only; other $ forms stay and
    are refused exactly (no command substitution, ever)."""
    home = _home()
    raw = raw.replace("${HOME}", home).replace("$HOME", home)
    user = os.environ.get("USER", "")
    if user:
        raw = raw.replace("${USER}", user).replace("$USER", user)
    return raw


_DESTRUCTIVE_STRUCTURED = {
    "empty_trash", "trash", "dns_set", "firewall_allow",
    "firewall_deny", "vpn_up", "proxy_set", "package_install",
    "package_remove", "service_restart", "wifi_connect",
    "wifi_disconnect",
}


def _structured_route(raw, t):
    """Known blocked/awkward shell forms -> structured tool, or
    None. t = normalized text. Runs BEFORE the metacharacter
    refusal so 'sudo apt install x' etc. act instead of refusing."""
    low = raw.strip()
    # Trash: direct gio + dir clear in files_hands (gate = classify
    # empty_trash, mode handled by permissions; no extra confirm).
    if re.fullmatch(r"(?i)(please )?(empty|clear)( the)? trash"
                    r"( please)?", low) or low.lower() in (
            "gio trash --empty", "trash-empty", "empty_trash"):
        return _structured("files", "empty_trash",
                           gate="empty_trash")
    if low.lower() in ("gio trash --list", "trash-list",
                       "list trash", "show trash",
                       "what is in trash", "what's in trash"):
        return _structured("files", "list_trash", gate="shell_task")
    # rm/rmdir single home path -> recoverable Trash, never rm.
    m = re.fullmatch(r"(?i)(sudo )?(rm|rmdir)( -[a-z]+)*\s+(\S+)",
                     low)
    if m and m.group(4) not in ("/", "~", "*", ".", "..") \
            and "*" not in m.group(4):
        return _structured("files", "trash",
                           m.group(4).strip("\"'"),
                           gate="file_trash")
    # Package verbs with sudo/apt/dpkg prefixes -> gated helper.
    m = re.fullmatch(
        r"(?i)(please )?(sudo )?(apt|apt-get) install( -y)?\s+"
        r"([a-z0-9][a-z0-9+.\-]*)( please)?", low)
    if m:
        return "install", m.group(5).lower()
    m = re.fullmatch(
        r"(?i)(please )?(sudo )?(apt|apt-get) (remove|purge)( -y)?\s+"
        r"([a-z0-9][a-z0-9+.\-]*)( please)?", low)
    if m:
        return "helper", ("apt-remove", m.group(6).lower())
    m = re.fullmatch(r"(?i)(please )?(sudo )?dpkg -i\s+(\S+\.deb)",
                     low)
    if m:
        return "helper", ("install-deb",
                          os.path.expanduser(m.group(3).strip("\"'")))
    # Spoken package forms: fuzzy -> exact candidate in system_api.
    m = re.fullmatch(r"(?i)(please )?install( the)? (.+?) package"
                     r"( please)?", low) or re.fullmatch(
        r"(?i)(please )?install package (.+?)( please)?", low)
    if m:
        name = (m.group(3) if m.lastindex >= 3 else m.group(2))
        name = name.strip()
        if _PKG.fullmatch(name.lower()) and " " not in name:
            return "install", name.lower()
        return _structured("system_api", "package_install", name,
                           gate="package_install")
    m = re.fullmatch(
        r"(?i)(please )?(uninstall|remove)( the)? (.+?) package"
        r"( please)?", low)
    if m and " " in m.group(4).strip():
        return _structured("system_api", "package_remove",
                           m.group(4).strip(),
                           gate="package_remove")
    m = re.fullmatch(
        r"(?i)(please )?(search|find)( for)?( a| the)? package "
        r"(.+?)( please)?", low) or re.fullmatch(
        r"(?i)package search (.+)", low)
    if m:
        name = m.group(m.lastindex).strip()
        return _structured("system_api", "package_search", name,
                           gate="shell_task")
    m = re.fullmatch(r"(?i)is (.+?) (package )?installed\??", low)
    if m:
        return _structured("system_api", "package_search_installed",
                           m.group(1).strip(), gate="shell_task")
    if re.search(r"\b(how many packages|package count|"
                 r"number of packages|installed packages count)\b", t):
        return _structured("system_api", "package_count",
                           gate="shell_task")
    # Network commands -> structured network hands (nmcli/ip/
    # resolvectl/ping fallbacks live there).
    if re.fullmatch(r"(?i)nmcli( general status| device status)?",
                    low) or t in ("network status", "net status"):
        return _structured("network", "net_status", gate="shell_task")
    if re.fullmatch(r"(?i)nmcli device wifi list( --rescan yes)?",
                    low) or t in ("wifi scan", "scan wifi",
                                  "wifi networks", "show wifi"):
        return _structured("network", "wifi_scan", gate="shell_task")
    if t in ("saved wifi", "wifi list", "saved wifi profiles"):
        return _structured("network", "wifi_list", gate="shell_task")
    m = re.fullmatch(
        r"(?i)nmcli device wifi connect (\S+)"
        r"(?: password (\S+))?", low)
    if m:
        return _structured("network", "wifi_connect", m.group(1),
                           m.group(2) or "", gate="wifi_connect")
    m = re.fullmatch(r"(?i)nmcli device disconnect (\S+)", low)
    if m:
        return _structured("network", "wifi_disconnect",
                           m.group(1), gate="wifi_disconnect")
    m = re.fullmatch(r"(?i)nmcli connection (up|down)( id)? (.+)",
                     low)
    if m:
        up = m.group(1).lower() == "up"
        return _structured("network", "vpn_up" if up else "vpn_down",
                           m.group(3).strip(),
                           gate="vpn_up" if up else "shell_task")
    if re.fullmatch(r"(?i)ip( -brief| -br| -j)? (addr|address|a)"
                    r"( show)?", low) or t in (
            "my ip", "ip address", "ip info", "my ip address"):
        return _structured("network", "ip_info", gate="shell_task")
    if re.fullmatch(r"(?i)ip( -brief| -br)? link( show)?", low) \
            or t in ("network interfaces", "interfaces list"):
        return _structured("network", "interfaces",
                           gate="shell_task")
    if re.fullmatch(r"(?i)ip( -j)? route( show)?( default)?", low) \
            or t in ("gateway", "default route", "routes",
                     "route info", "my gateway"):
        return _structured("network", "route_info",
                           gate="shell_task")
    if re.fullmatch(r"(?i)resolvectl( status| dns)?", low) \
            or low.lower() == "cat /etc/resolv.conf" or t in (
            "dns servers", "my dns", "dns info", "nameservers"):
        return _structured("network", "dns_info", gate="shell_task")
    m = re.fullmatch(
        r"(?i)resolvectl dns (\S+) ((?:\d{1,3}\.){3}\d{1,3}"
        r"(?: (?:\d{1,3}\.){3}\d{1,3})*)", low)
    if m:
        return _structured("network", "dns_set", m.group(1),
                           m.group(2).replace(" ", ","),
                           gate="dns_set")
    m = re.fullmatch(r"(?i)resolvectl query (\S+)", low)
    if m:
        return _structured("network", "dns_lookup", m.group(1),
                           gate="shell_task")
    m = re.fullmatch(r"(?i)ping( -c ?\d+)?( -W ?\d+)? ?(\S*)", low)
    if m and (m.group(3) or low.lower() == "ping"):
        return _structured("network", "ping", m.group(3) or "",
                           gate="shell_task")
    m = re.fullmatch(r"(?i)(dig( \+short)?|host|nslookup|"
                     r"getent ahosts) (\S+)", low)
    if m:
        return _structured("network", "dns_lookup", m.group(3),
                           gate="shell_task")
    m = re.fullmatch(r"(?i)(traceroute|tracepath)( -m ?\d+)? (\S+)",
                     low)
    if m:
        return _structured("network", "traceroute", m.group(3),
                           gate="shell_task")
    if re.fullmatch(r"(?i)(ss|netstat)( -[a-z]+)*", low) or t in (
            "open ports", "listening ports", "ports list"):
        return _structured("network", "ports_list",
                           gate="shell_task")
    # Service restart (incl. sudo form) -> system_api, never reboot.
    m = re.fullmatch(
        r"(?i)(sudo )?systemctl restart ([a-z0-9@_.\-]+)"
        r"( please)?", low)
    if m:
        unit = m.group(2)
        if unit.replace(".service", "") in _USER_SERVICES:
            return "argv", ["systemctl", "--user", "restart",
                            unit.replace(".service", "")]
        return _structured("system_api", "service_restart", unit,
                           gate="service_restart")
    if re.fullmatch(r"(?i)journalctl( -p err| --priority=err|"
                    r" -p 3)( --no-pager)?( -n ?\d+)?", low) or t in (
            "journal errors", "system errors",
            "recent system errors"):
        return _structured("system_api", "journal_errors",
                           gate="shell_task")
    # killall/pkill app -> verified window close, never raw kill.
    m = re.fullmatch(r"(?i)(killall|pkill)( -[a-z]+)? ([a-z0-9_.\-]+)",
                     low)
    if m:
        return _structured("x11", "close_window", m.group(3),
                           gate="gui_action")
    return None


_PIPE_FILTERS = ("grep", "head", "tail", "wc", "sort", "uniq")


def _parse_pipe(raw):
    parts = _split_outside_quotes(raw, ["|"])
    if not parts or len(parts) < 2:
        return None
    left_raw = parts[0][1]
    filters = []
    for _op, seg in parts[1:]:
        try:
            argv = shlex.split(seg)
        except ValueError:
            return "error", (f"ERROR: could not parse pipe filter "
                             f"{seg!r}; safe filters: grep/head/"
                             "tail/wc/sort/uniq.")
        if not argv or argv[0] not in _PIPE_FILTERS:
            return "error", (
                "ERROR: shell metacharacters: pipe target "
                f"{argv[0] if argv else seg!r} does not run; safe "
                "pipe filters are grep/head/tail/wc/sort/uniq "
                "(e.g. 'dpkg -l | wc -l' routes to package_count, "
                "'ps aux | grep brave' filters structured output).")
        filters.append(argv)
    # dpkg -l | wc -l is the structured package count, no pipe.
    if re.fullmatch(r"(?i)(dpkg -l|dpkg-query -W|dpkg --list)"
                    r"( [a-z0-9+.\-*?]+)?", left_raw) and \
            filters == [["wc", "-l"]]:
        return _structured("system_api", "package_count",
                           gate="shell_task")
    left = parse_task(left_raw)
    if left[0] == "error":
        return left
    if left[0] not in ("argv", "structured"):
        return "error", (
            "ERROR: shell metacharacters: only a read-only command "
            "can feed a pipe filter; give the install/remove/power "
            "task on its own.")
    if left[0] == "structured" and \
            left[1][1] in _DESTRUCTIVE_STRUCTURED:
        return "error", (
            "ERROR: shell metacharacters: a destructive action "
            "cannot feed a pipe; give it on its own.")
    if left[0] == "argv":
        reason = validate_argv(left[1])
        if reason:
            return "error", f"ERROR: {reason}"
    return "pipe", (left, filters)


def _parse_compound(raw):
    parts = _split_outside_quotes(raw, ["&&", "||", ";"])
    if not parts or len(parts) < 2:
        return None
    segments = []
    for op, seg in parts:
        if not seg:
            return "error", ("ERROR: shell metacharacters: empty "
                             "command in compound task; give plain "
                             "commands joined by && or ;")
        kind, payload = parse_task(seg)
        if kind == "error":
            return "error", payload
        if kind == "power":
            return "error", (
                "ERROR: shell metacharacters: shutdown/restart "
                "cannot hide in a compound task; say 'restart' / "
                "'shut down' on its own so Mirza confirms it.")
        if kind == "structured" and \
                payload[1] in _DESTRUCTIVE_STRUCTURED:
            return "error", (
                "ERROR: shell metacharacters: destructive action "
                f"({payload[1]}) cannot hide in a compound task; "
                "give it on its own so the permission gate sees "
                "exactly that action.")
        segments.append((op, seg))
    return "compound", segments


def _parse_redirect(raw):
    parts = _split_outside_quotes(raw, [">>", ">"])
    if not parts or len(parts) != 2:
        return None
    op, target = parts[1][0], parts[1][1].strip().strip("\"'")
    left_raw = parts[0][1]
    if not target or len(target.split()) != 1:
        return "error", ("ERROR: shell metacharacters: redirect "
                         "needs exactly one file in home, e.g. "
                         "'echo hello > ~/Desktop/note.txt'.")
    resolved = _home_path(_expand_friendly_arg(target))
    if resolved is None:
        return "error", (f"ERROR: redirect target outside home / "
                         f"protected: {target}; write inside home "
                         "(desktop/documents/downloads).")
    if os.path.isdir(resolved):
        return "error", f"ERROR: redirect target is a folder: {target}"
    if os.path.splitext(resolved)[1].lower() in _OPEN_BLOCKED_EXTS:
        return "error", (f"ERROR: redirect will not write an "
                         f"executable/installer file: {target}; "
                         "use a .txt/.log/.md file.")
    left = parse_task(left_raw)
    if left[0] == "error":
        return left
    if left[0] not in ("argv", "structured"):
        return "error", ("ERROR: shell metacharacters: only a "
                         "read-only command can redirect to a file.")
    if left[0] == "structured" and \
            left[1][1] in _DESTRUCTIVE_STRUCTURED:
        return "error", ("ERROR: shell metacharacters: a "
                         "destructive action cannot redirect; give "
                         "it on its own.")
    if left[0] == "argv":
        reason = validate_argv(left[1])
        if reason:
            return "error", f"ERROR: {reason}"
    return "redirect", (left, resolved, op == ">>")


def parse_task(task: str):
    """Task -> (kind, payload). kind: argv | install | helper |
    power | structured | pipe | compound | redirect | error.
    Deterministic: safe expansion (combined flags, $HOME, pipes to
    grep/head/tail/wc/sort/uniq, &&/;/|| of safe commands, redirect
    to a home file), blocked raw shell auto-routed to the
    structured tool that does the job, or an exact refusal naming
    that tool. Never a vague 'harness blocks'."""
    raw = _expand_safe_vars(
        str(task or "").replace("\x00", " ").strip())
    if not raw:
        return "error", "ERROR: empty shell task."
    if len(raw) > 2000:
        return "error", "ERROR: shell task too long (2000 chars max)."
    # Compound / pipe / redirect first: each segment is parsed and
    # validated on its own; dangerous segments refuse exactly.
    if _split_outside_quotes(raw, ["&&", "||", ";"]):
        return _parse_compound(raw)
    if _split_outside_quotes(raw, ["|"]):
        return _parse_pipe(raw)
    if _split_outside_quotes(raw, [">>", ">"]):
        return _parse_redirect(raw)
    if re.search(r"\$\(|`|<\s*\S|&\s*$|\$\{?[A-Za-z_]", raw):
        return "error", (
            "ERROR: shell metacharacters are not run (no $() "
            "command substitution, backticks, input redirect or "
            "background &). $HOME/$USER expand; pipes to grep/"
            "head/tail/wc, &&/; of safe commands and '> ~/file' "
            "route structured. Give one plain command or use a "
            "direct tool (file_action/system_action/"
            "department_action).")
    t = _normalize(raw)
    routed = _structured_route(raw, t)
    if routed:
        return routed
    # Browser dependency installs are Grim's own self-heal job, never
    # a raw-shell refusal (live bug: 'patchright install' blocked).
    # Mapped to the venv module form inside _browser_install; bare
    # CLI names are accepted here but never executed raw.
    m = re.fullmatch(
        r"(?i)(please )?(?:\S*/)?(?:\.venv/bin/)?"
        r"(patchright|playwright|agent-browser)"
        r"(?:\s+install)?(?:\s+(chromium|chrome|browser))?"
        r"( please)?", raw.strip())
    if m and ("install" in raw.lower() or m.group(3)):
        return "browser_install", m.group(2).lower()
    action = classify_task(raw)
    if action in ("system_shutdown", "system_restart",
                  "system_hibernate", "system_suspend",
                  "system_logout"):
        return "power", action
    if action in ("disk_wipe", "user_delete", "pay"):
        return "error", (
            f"ERROR: {action} is never run from shell, even "
            "confirmed. Grim will not wipe disks, delete users or "
            "pay/checkout; files go to Trash via file_action "
            "trash, payment is Mirza's own hand.")
    # Install/uninstall match the RAW task: _normalize turns '-'
    # into a space, so "install brave-origin" could never parse.
    m = re.fullmatch(r"(?i)(please )?(install|apt install|"
                     r"apt-get install) ([a-z0-9][a-z0-9+.\-]*)"
                     r"( please)?", raw)
    if m:
        return "install", m.group(3).lower()
    m = re.fullmatch(r"(?i)(please )?(uninstall( package)?|apt remove|"
                     r"apt-get remove|apt purge|remove package) "
                     r"(?P<pkg>[a-z0-9][a-z0-9+.\-]*)( please)?", raw) \
        or re.fullmatch(
            r"(?i)(please )?remove (?P<pkg>[a-z0-9][a-z0-9+.\-]*) "
            r"package", raw)
    if m:
        return "helper", ("apt-remove", m.group("pkg").lower())
    m = re.fullmatch(r"(?i)(please )?(install( deb)?|dpkg -i|"
                     r"grim-helper install-deb)\s+(\S+\.deb)", raw)
    if m:
        return "helper", ("install-deb",
                          os.path.expanduser(m.group(4).strip("\"'")))
    m = re.fullmatch(r"(please )?restart (the )?([a-z0-9\-]+)"
                     r"( service)?( please)?", t)
    if m and m.group(3) in _USER_SERVICES:
        return "argv", ["systemctl", "--user", "restart", m.group(3)]
    m = re.fullmatch(r"(please )?stop (the )?([a-z0-9\-]+)"
                     r"( service)?( please)?", t)
    if m and m.group(3) in _USER_SERVICES:
        return "argv", ["systemctl", "--user", "stop", m.group(3)]
    m = re.fullmatch(r"(service status|status of|is) ([a-z0-9\-]+)"
                     r"( service)?( running)?", t)
    if m:
        return "argv", ["systemctl", "status", m.group(2),
                        "--no-pager"]
    for pattern, argv in _INTENTS:
        if pattern.search(t):
            return "argv", [os.path.expanduser(x)
                            if x.startswith("~") else x
                            for x in argv]
    try:
        argv = shlex.split(raw)
    except ValueError as e:
        return "error", f"ERROR: could not parse command: {e}"
    if argv and (os.path.basename(argv[0]) in ALLOWED_COMMANDS
                 or os.path.basename(argv[0]) in _DENIED):
        argv = [_expand_friendly_arg(x) for x in argv]
        return "argv", argv
    # Keyword inference before refusing: route by subject.
    for needle, routed2 in (
            ("wifi", _structured("network", "wifi_scan",
                                 gate="shell_task")),
            ("dns", _structured("network", "dns_info",
                                gate="shell_task")),
            ("trash", _structured("files", "list_trash",
                                  gate="shell_task")),
            ("package", _structured("system_api", "package_count",
                                    gate="shell_task")),
            ("port", _structured("network", "ports_list",
                                 gate="shell_task")),
            ("gateway", _structured("network", "route_info",
                                    gate="shell_task"))):
        if needle in t:
            return routed2
    close = difflib.get_close_matches(
        argv[0] if argv else "", sorted(ALLOWED_COMMANDS),
        n=3, cutoff=0.6)
    hint = (f" Closest safe commands: {', '.join(close)}."
            if close else "")
    return "error", (
        "ERROR: that is not a command Grim runs raw, and no "
        f"structured route matched it.{hint} Safe forms: ls/cat/"
        "df/free/ip/ss/ps/ping/nmcli/apt-cache/dpkg-query/"
        "resolvectl, pipes to grep/head/tail/wc, install/"
        "uninstall <package>. Direct tools: files file_action/"
        "write_file, apps desktop_action, settings system_action, "
        "network department_action NET-*, packages system_api "
        "package_search, web web_research/browser_action — "
        "always a direct tool first. "
        f"Task not run: {scrub_text(raw, 100)}")


def _env() -> dict:
    env = {k: os.environ[k] for k in
           ("PATH", "HOME", "USER", "LANG", "DISPLAY", "XAUTHORITY",
            "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")
           if k in os.environ}
    env.setdefault("DISPLAY", ":0")
    env.setdefault("HOME", os.path.expanduser("~"))
    return env


_TRUSTED_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin",
                 "/usr/local/bin")
_OUT_KEEP = 16384   # bytes kept; more than this is drained/discarded
_ERR_KEEP = 16384
_OUT_KILL = 4 * 1024 * 1024  # kill runaway producers past this


def _trusted_exe(name: str) -> str | None:
    """Resolve only from trusted system dirs (PATH hijack via ~/bin
    must not substitute ls/systemctl/sudo)."""
    if "/" in name:
        return name if name.startswith(("/usr/bin/", "/bin/",
                                        "/usr/sbin/", "/sbin/")) \
            and os.access(name, os.X_OK) else None
    found = shutil.which(name, path=os.pathsep.join(_TRUSTED_DIRS))
    return found if found and os.access(found, os.X_OK) else None


def _run_argv(argv, timeout=DEFAULT_TIMEOUT, runner=None):
    """Run argv (no shell), streaming-capped + redacted output: memory
    stays bounded however much the command prints. runner injectable
    for tests: runner(argv, timeout) -> (returncode, stdout, stderr)."""
    if runner is not None:
        rc, out, err = runner(list(argv), timeout)
        return rc, scrub_text(out, OUTPUT_CAP), scrub_text(err, 1000)
    exe = _trusted_exe(argv[0])
    if not exe:
        return 127, "", f"{argv[0]} not installed (trusted dirs)"
    try:
        proc = subprocess.Popen([exe] + list(argv[1:]), shell=False,
                                stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE,
                                cwd=_home(), env=_env(),
                                start_new_session=True)
    except OSError as e:
        return 126, "", str(e)
    kept = {"out": bytearray(), "err": bytearray()}
    total = {"out": 0, "err": 0}

    def drain(stream, key, keep):
        try:
            while True:
                chunk = stream.read1(65536)
                if not chunk:
                    return
                total[key] += len(chunk)
                room = keep - len(kept[key])
                if room > 0:
                    kept[key] += chunk[:room]
                if total["out"] + total["err"] > _OUT_KILL:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
                    return
        except (OSError, ValueError):
            return

    threads = [threading.Thread(target=drain, args=(proc.stdout, "out",
                                                     _OUT_KEEP),
                                 daemon=True),
               threading.Thread(target=drain, args=(proc.stderr, "err",
                                                     _ERR_KEEP),
                                 daemon=True)]
    for t in threads:
        t.start()
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        for t in threads:
            t.join(timeout=2)
        return 124, "", f"timed out after {timeout}s; process group killed"
    for t in threads:
        t.join(timeout=2)
    for stream in (proc.stdout, proc.stderr):
        try:
            stream.close()
        except Exception:
            pass
    out = bytes(kept["out"]).decode("utf-8", "replace")
    err = bytes(kept["err"]).decode("utf-8", "replace")
    if total["out"] > len(kept["out"]):
        out += f"\n[output truncated: {total['out']} bytes total]"
    return rc, scrub_text(out, OUTPUT_CAP), scrub_text(err, 1000)


def _verify_write(argv) -> str | None:
    prog, plain = argv[0], [x for x in argv[1:] if not x.startswith("-")]
    if prog == "mkdir":
        bad = [p for p in plain if not os.path.isdir(_home_path(p) or "")]
        return f"mkdir verification failed: {bad}" if bad else None
    if prog == "touch":
        bad = [p for p in plain if not os.path.lexists(_home_path(p) or "")]
        return f"touch verification failed: {bad}" if bad else None
    if prog in ("cp", "mv") and len(plain) >= 2:
        src, dst = _home_path(plain[0]), _home_path(plain[-1])
        if os.path.isdir(dst or ""):
            dst = os.path.join(dst, os.path.basename(src or ""))
        if not os.path.lexists(dst or ""):
            return f"{prog} verification failed: {dst} not created"
        if prog == "mv" and os.path.lexists(src or ""):
            return f"mv verification failed: source still exists {src}"
    if prog == "systemctl" and "--user" in argv and "restart" in argv:
        unit = argv[-1]
        rc, out, _ = _run_argv(["systemctl", "--user", "is-active", unit],
                               timeout=15)
        if rc != 0 or out.strip() != "active":
            return f"{unit} restarted but not active (is-active: {out.strip() or rc})"
    return None



def _browser_install(engine: str, runner=None) -> str:
    """Structured self-heal: patchright/playwright -> venv
    `python -m <engine> install chromium`; agent-browser -> pinned
    CLI + local Chromium. Success resets anti-loop so the original
    browser call retries instead of staying blocked."""
    from core import deps
    def _prog(title, detail, pct):
        try:
            bus.emit_island("browser", title, detail,
                            state="running", progress=pct,
                            tool="browser_action")
        except Exception:
            pass
    if engine == "agent-browser":
        try:
            from hands import agent_browser as AB
            AB.reset_install_attempts()
        except Exception:
            pass
        ok, msg = deps.ensure_agent_browser(progress=_prog)
    else:
        ok, msg, _exe = deps.ensure_browser_chromium(
            engine, runner=runner, progress=_prog)
    if ok:
        reset_anti_loop()  # cause fixed: identical retry allowed now
        return f"✅ {msg} Ab browser dobara try karo, khul jayega."
    return msg if msg.startswith("ERROR") else f"ERROR: {msg}"


def _install_package(pkg: str, runner=None) -> str:
    if not _PKG.fullmatch(pkg) or pkg in _DENIED or pkg in (
            "sudo", "bash", "sh", "coreutils", "systemd"):
        return f"ERROR: package '{pkg}' is blocked."
    from core import deps
    if _trusted_exe(pkg):
        return f"✅ {pkg} is already installed: {_trusted_exe(pkg)} (verified)"
    if pkg in deps.TOOL_PACKAGE:
        ok, msg = deps.ensure(pkg)
        if ok and _trusted_exe(pkg):
            return f"✅ Installed {pkg}: {_trusted_exe(pkg)} (verified). {msg}"
        return msg if msg.startswith("ERROR") else f"ERROR: {msg}"
    if not deps.helper_installed():
        return deps.helper_missing_message(pkg, pkg)
    rc, out, err = _run_argv(
        ["sudo", "-n", deps.HELPER_PATH, "apt-install", pkg],
        timeout=600, runner=runner)
    if rc != 0:
        return f"ERROR: install {pkg} failed (exit {rc}): {err or out}"
    rc2, out2, _ = _run_argv(["dpkg", "-s", pkg], timeout=30, runner=runner)
    if rc2 != 0 or "Status: install ok installed" not in out2:
        return f"ERROR: install {pkg} verification failed (dpkg -s)"
    return f"✅ Installed {pkg} (verified with dpkg)."


def _helper_package_action(action: str, arg: str, runner=None) -> str:
    """Gated grim-helper apt-remove / install-deb, verified after.
    The caller (run_shell_task_sync) has already passed the single
    permission gate; this never runs sudo except the root-owned
    helper via 'sudo -n', exactly like _install_package."""
    reason = _validate_grim_helper([action, arg])
    if reason:
        return f"ERROR: {reason}"
    from core import deps
    if action == "install-deb":
        resolved = _home_path(arg)
        if not resolved or not os.path.isfile(resolved):
            return (f"ERROR: install-deb file not found: {arg}. "
                    "Give the exact .deb path inside home "
                    "(e.g. install ~/Downloads/app.deb).")
        arg = resolved
    if not deps.helper_installed():
        return deps.helper_missing_message(package=arg)
    pkg = arg
    if action == "install-deb":
        rc, out, err = _run_argv(["dpkg-deb", "-f", arg, "Package"],
                                 timeout=30, runner=runner)
        pkg = out.strip().splitlines()[0].strip() if out.strip() else ""
        if rc != 0 or not _PKG.fullmatch(pkg):
            return (f"ERROR: could not read the package name from "
                    f"{arg} (dpkg-deb failed); .deb NOT installed. "
                    f"{(err or out).strip()[:200]}")
    rc, out, err = _run_argv(
        ["sudo", "-n", deps.HELPER_PATH, action, arg],
        timeout=600, runner=runner)
    if rc != 0:
        detail = (err or out).strip()[:400]
        if "not allowlisted" in detail or "BLOCKED" in detail:
            return (f"ERROR: the installed grim-helper refused "
                    f"{action} (exit {rc}: {detail}). It "
                    "does not support this action yet -- update it with "
                    "./scripts/install-helper.sh, then ask again. "
                    "Nothing was changed.")
        return f"ERROR: grim-helper {action} {arg} failed (exit {rc}): {detail}"
    rc2, out2, _ = _run_argv(["dpkg", "-s", pkg], timeout=30,
                             runner=runner)
    installed = rc2 == 0 and "Status: install ok installed" in out2
    if action == "apt-remove":
        if installed:
            return (f"ERROR: uninstall {pkg} verification failed: "
                    "dpkg -s still shows it installed.")
        return f"✅ Uninstalled {pkg} (verified with dpkg: not installed)."
    if not installed:
        return (f"ERROR: install-deb {arg} verification failed: "
                f"dpkg -s {pkg} does not show it installed.")
    return f"✅ Installed {pkg} from {arg} (verified with dpkg)."


def _spawn_detached(argv, runner=None) -> str:
    """xdg-open / vlc: launch detached (never wait for VLC to close,
    never kill it on timeout), brief poll to verify it started."""
    if runner is not None:
        rc, out, err = runner(list(argv), 15)
        if rc != 0:
            return (f"ERROR: {' '.join(argv)} exited {rc}: "
                    f"{(err or out).strip()[:300]}")
        return f"✅ Launched {' '.join(argv)} (verified exit 0)."
    exe = _trusted_exe(argv[0])
    if not exe:
        return (f"ERROR: {argv[0]} is not installed. Fix: "
                f"'install {argv[0]}' via shell_task, then ask again.")
    try:
        proc = subprocess.Popen([exe] + list(argv[1:]), shell=False,
                                stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                cwd=_home(), env=_env(),
                                start_new_session=True)
    except OSError as e:
        return f"ERROR: could not launch {argv[0]}: {e}"
    deadline = time.time() + 0.4
    while time.time() < deadline:
        rc = proc.poll()
        if rc is not None:
            if rc != 0:
                return (f"ERROR: {' '.join(argv)} exited immediately "
                        f"with code {rc}; not launched.")
            return f"✅ Launched {' '.join(argv)} (verified exit 0)."
        time.sleep(0.05)
    return (f"✅ Launched {' '.join(argv)} "
            f"(verified: process {proc.pid} running).")


def run_shell_task_sync(task: str, approved=False, timeout=DEFAULT_TIMEOUT,
                        runner=None, approval_token="") -> str:
    """Anti-loop -> permission gate -> parse -> validate -> run ->
    verify. approved=True is for tests/internal callers that already
    consumed Mirza's bound approval; the voice path never sets it.
    Uninstall/.deb install are permission-gated here (classify_task
    package_uninstall/package_install_deb); shutdown/restart/pay
    always confirm, even in FULL mode."""
    # Registry executor already guards/records this call; direct
    # agent.shell_task calls are guarded here instead (never twice).
    guard = not anti_loop_active()
    if guard:
        _consume_island_answers()
        _raw = str(task or "").strip()
        dup = duplicate_executed_result(
            f"harness:{classify_task(_raw)}:{_raw}")
        if dup is not None:
            return dup  # executed result, never a re-ask/re-run
        blocked = anti_loop_check("shell_task", {"task": str(task or "")})
        if blocked:
            return blocked
    result = _run_shell_task_inner(task, approved, timeout, runner,
                                   approval_token)
    if guard:
        anti_loop_record("shell_task", {"task": str(task or "")}, result)
    return result


def _run_structured(payload, runner=None) -> str:
    """Execute a structured route in its owning hand. The gate
    already passed in _run_shell_task_inner; no second confirm."""
    module, action, target, text, _gate = payload
    try:
        if module == "files":
            from hands import files_hands
            return str(files_hands.action(action, target, text))
        if module == "x11":
            from hands import x11_hands
            return str(x11_hands.close_window(target))
        if module == "network":
            from hands import network as mod
        elif module == "system_api":
            from hands import system_api as mod
        else:
            return f"ERROR: unknown structured route {module}/{action}"
        if runner is not None:
            old = mod._runner
            mod._runner = runner
            try:
                return str(mod.action(action, target, text))
            finally:
                mod._runner = old
        return str(mod.action(action, target, text))
    except Exception as e:
        return (f"ERROR: structured {module} {action} failed: {e}. "
                "Try the direct tool for that job; nothing was "
                "faked as done.")


def _capture_parsed(parsed, timeout, runner):
    """(ok, text) raw output of an argv/structured left side."""
    kind, payload = parsed
    if kind == "structured":
        out = _run_structured(payload, runner=runner)
        return not out.startswith(("ERROR", "BLOCKED", "SKIP:")), out
    argv = payload
    reason = validate_argv(argv)
    if reason:
        return False, f"ERROR: {reason}"
    rc, out, err = _run_argv(argv, timeout=timeout, runner=runner)
    if rc != 0:
        return False, (f"ERROR: {' '.join(argv)} exited {rc}: "
                       f"{(err or out).strip()[:500]}")
    return True, out.rstrip("\n")


def _apply_pipe_filters(text, filters):
    lines = text.splitlines()
    for argv in filters:
        prog, args = argv[0], argv[1:]
        if prog == "grep":
            flags = [a for a in args if a.startswith("-")]
            pats = [a for a in args if not a.startswith("-")]
            if len(pats) != 1:
                return None, ("ERROR: pipe grep needs exactly one "
                              "pattern: ... | grep [-i] <word>")
            pat = pats[0]
            if "-i" in flags or "-in" in flags or "-ni" in flags:
                hit = [l for l in lines if pat.lower() in l.lower()]
            else:
                hit = [l for l in lines if pat in l]
            if "-v" in flags:
                hit = [l for l in lines if l not in hit]
            if "-c" in flags:
                lines = [str(len(hit))]
            elif "-n" in flags or "-in" in flags or "-ni" in flags:
                lines = [f"{lines.index(l) + 1}:{l}" for l in hit]
            else:
                lines = hit
        elif prog in ("head", "tail"):
            n = 10
            if args:
                m = re.fullmatch(r"-n?(\d+)", args[-1]) or \
                    (re.fullmatch(r"(\d+)", args[-1])
                     if "-n" in args else None)
                if not m or not 1 <= int(m.group(1)) <= 500:
                    return None, (f"ERROR: pipe {prog} needs "
                                  f"-n <1-500>")
                n = int(m.group(1))
            lines = lines[:n] if prog == "head" else lines[-n:]
        elif prog == "wc":
            if args in ([], ["-l"]):
                lines = [str(len(lines))]
            elif args == ["-w"]:
                lines = [str(len(text.split()))]
            elif args == ["-c"]:
                lines = [str(len(text.encode()))]
            else:
                return None, "ERROR: pipe wc takes -l/-w/-c only"
        elif prog == "sort":
            lines = sorted(lines, reverse="-r" in args,
                           key=(lambda l: float(re.match(
                               r"-?[\d.]+", l).group())
                               if re.match(r"-?[\d.]+", l) else 0)
                           if "-n" in args else None)
            if "-u" in args:
                lines = list(dict.fromkeys(lines))
        elif prog == "uniq":
            out_lines = []
            for l in lines:
                if out_lines and out_lines[-1][1] == l:
                    out_lines[-1][0] += 1
                else:
                    out_lines.append([1, l])
            lines = [f"{c} {l}" if "-c" in args else l
                     for c, l in out_lines]
    return lines, None


def _run_pipe(payload, timeout, runner):
    left, filters = payload
    ok, text = _capture_parsed(left, timeout, runner)
    if not ok:
        return text
    lines, err = _apply_pipe_filters(text, filters)
    if err:
        return err
    label = " | ".join(" ".join(f) for f in filters)
    return (f"✅ pipe filter {label} (verified, "
            f"{len(lines)} line(s))\n" + "\n".join(lines[:100]))


def _run_redirect(payload, timeout, runner):
    left, resolved, append = payload
    ok, text = _capture_parsed(left, timeout, runner)
    if not ok:
        return text
    try:
        os.makedirs(os.path.dirname(resolved), exist_ok=True)
        with open(resolved, "a" if append else "w",
                  encoding="utf-8") as fh:
            fh.write(text + ("\n" if text and
                             not text.endswith("\n") else ""))
        with open(resolved, encoding="utf-8",
                  errors="replace") as fh:
            back = fh.read()
    except OSError as e:
        return f"ERROR: redirect write failed for {resolved}: {e}"
    if text.strip() and text.strip() not in back:
        return (f"ERROR: redirect verification failed: {resolved} "
                "does not contain the command output")
    return (f"✅ Wrote {len(text)} chars to {resolved} "
            f"({'appended' if append else 'redirect'}, verified "
            "on disk).")


def _run_compound(segments, approved, timeout, runner):
    results, prev_error = [], False
    for op, seg in segments:
        if op == "&&" and prev_error:
            results.append(f"⏭️ skipped (previous failed): {seg}")
            continue
        if op == "||" and not prev_error and results:
            results.append(f"⏭️ skipped (previous succeeded): {seg}")
            continue
        out = _run_shell_task_inner(seg, approved, timeout, runner)
        results.append(out)
        if out.startswith("CONFIRM_REQUIRED"):
            return "\n".join(results)
        prev_error = out.startswith(
            ("ERROR", "BLOCKED", "FAILED", "❌"))
    return "\n".join(results)


def _run_shell_task_inner(task, approved, timeout, runner,
                          approval_token="") -> str:
    seconds, err = _validate_timeout(timeout, default=DEFAULT_TIMEOUT)
    if err:
        return err
    timeout = seconds
    _consume_island_answers()  # island click may have just approved
    raw = str(task or "").strip()
    if perms.is_autonomous() and raw and classify_task(raw) not in (
            "pay","system_shutdown","system_restart","disk_wipe","user_delete"):
        from core.autonomous import run_free_shell
        return run_free_shell(raw, timeout=timeout, runner=runner)
    kind, payload = parse_task(raw)
    if kind == "error" and classify_task(raw) not in (
            "pay", "disk_wipe", "user_delete"):
        return payload
    if kind == "compound":
        # Each segment passes the single gate on its own action.
        return _run_compound(payload, approved, timeout, runner)
    # One gate, on the exact action that will run: structured
    # routes gate on their own action name (dns_set, package_
    # remove, empty_trash...), everything else on classify_task.
    # Mode semantics (once/session/full) live in permissions.
    action = payload[4] if kind == "structured" \
        else classify_task(raw)
    key = f"harness:{action}:{raw}"
    dup = duplicate_executed_result(key)
    if dup is not None:
        return dup
    if _executing_approved(key):
        perms.consume_approval(key)  # token consumed exactly once
    elif perms.needs_confirm(action) and not approved:
        granted = bool(approval_token) and \
            perms.consume_approval_token(approval_token, key)
        if not granted and not perms.consume_approval(key):
            # Exact label = classified action + the exact task, so
            # parallel installs stay distinguishable in the queue.
            # Retry callable stored: Mirza's yes auto-runs this
            # exact task in the harness, no model re-call needed.
            msg = confirm_message(
                key, f"{action}: {scrub_text(raw, 100)}",
                retry=lambda: run_shell_task_sync(
                    raw, approved=False, timeout=timeout,
                    runner=runner),
                tool="shell_task", action_name=action,
                args={"task": raw})
            bus.emit_island("permission", "Permission needed",
                            scrub_text(raw, 100), state="waiting",
                            approval_hash=perms._hash(key))
            return msg
    if kind == "error":
        return payload  # pay/wipe/user-delete: gate passed, refuse
    if kind == "structured":
        return _run_structured(payload, runner=runner)
    if kind == "pipe":
        return _run_pipe(payload, timeout, runner)
    if kind == "redirect":
        return _run_redirect(payload, timeout, runner)
    if kind == "browser_install":
        return _browser_install(payload, runner=runner)
    if kind == "install":
        return _install_package(payload, runner=runner)
    if kind == "helper":
        helper_action, helper_arg = payload
        return _helper_package_action(helper_action, helper_arg,
                                      runner=runner)
    if kind == "power":
        argv = {"system_shutdown": ["systemctl", "poweroff"],
                "system_restart": ["systemctl", "reboot"],
                "system_hibernate": ["systemctl", "hibernate"],
                "system_suspend": ["systemctl", "suspend"],
                "system_logout": ["gnome-session-quit", "--logout",
                                  "--no-prompt"]}[payload]
        rc, out, err = _run_argv(argv, timeout=30, runner=runner)
        if rc != 0:
            return f"ERROR: {payload} failed (exit {rc}): {err or out}"
        return f"✅ {payload} sent (verified exit 0)."
    argv = payload
    reason = validate_argv(argv)
    if reason:
        return f"ERROR: {reason}"
    if argv[0] == "grim-helper":
        return _helper_package_action(argv[1], argv[2], runner=runner)
    if argv[0] in ("xdg-open", "vlc"):
        return _spawn_detached(argv, runner=runner)
    started = time.monotonic()
    rc, out, err = _run_argv(argv, timeout=timeout, runner=runner)
    if rc == 124:
        return f"ERROR: {' '.join(argv)} {err}"
    if rc != 0:
        return (f"ERROR: {' '.join(argv)} exited {rc}: "
                f"{(err or out).strip()[:500]}")
    problem = _verify_write(argv)
    if problem:
        return f"ERROR: {problem}"
    ms = int((time.monotonic() - started) * 1000)
    body = out.strip()
    return (f"✅ {scrub_text(' '.join(argv), 200)} (verified, exit 0, {ms}ms)"
            + (f"\n{body}" if body else ""))

async def run_shell_task(task: str, approved=False,
                         timeout=DEFAULT_TIMEOUT,
                         approval_token="") -> str:
    """Async entry for agent.shell_task. Runs in a thread; the sync
    core enforces timeout + process-group kill."""
    return await asyncio.to_thread(run_shell_task_sync, task, approved,
                                   timeout, None, approval_token)


# permission_action=None: run_shell_task_sync itself gates on the
# CLASSIFIED action (shutdown/pay always confirm, even in FULL);
# a registry gate on top would demand two yeses for one task.
register_tool("shell_task", run_shell_task_sync,
              "Safe command / known intent, verified: ls/cat "
              "(home, size-capped), df/free/ip/ss/ps/ping/nmcli/"
              "apt-cache/dpkg-query/resolvectl, combined flags, "
              "$HOME, pipes to grep/head/tail/wc/sort/uniq, &&/; "
              "of safe commands, redirect to a home file. Blocked "
              "raw shell auto-routes structured: rm->Trash, empty "
              "trash->gio+clear, sudo apt install/uninstall->"
              "gated helper, nmcli/ip/resolvectl/ping->network, "
              "package search/install/uninstall fuzzy->exact "
              "candidate. Shutdown/restart/pay always confirm.",
              category="system", permission_action=None)
