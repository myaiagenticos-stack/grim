"""Grim harness v2 state ♾️💀 — metrics, session context, undo log.

Low-level module (no imports from harness/hands) so core.harness can
record into it without a cycle. All stores are thread-safe, capped,
0600 on disk, and never hold secrets: only tool names, counts,
timings, and file paths Mirza already asked Grim to touch.
"""
import contextvars
import json
import math
import os
import re
import threading
import time
import uuid
from pathlib import Path

def _data_dir() -> Path:
    base = os.environ.get("GRIM_DATA_DIR") or "~/.local/share/grim"
    return Path(base).expanduser()

def _atomic_json(path: Path, data) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Unique tmp: concurrent writers must never share/clobber one
        # tmp file (metrics snapshot is written outside its lock).
        tmp = path.with_name(path.name + f".{os.getpid()}."
                             f"{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError):
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass  # observability must never break a tool

# ------------------------------------------------------------------ metrics
def _num(value, default=0.0, cap=1e12):
    """Finite non-negative float or default. bool/str/NaN/inf/list
    shapes from a corrupt metrics.json must never crash record()."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return float(default)
    v = float(value)
    if not math.isfinite(v) or v < 0:
        return float(default)
    return min(v, cap)

def _count(value):
    return int(_num(value, 0, 10**9))

def _sanitize_tool_stats(value) -> dict:
    v = value if isinstance(value, dict) else {}
    count, ok, fail = _count(v.get("count")), _count(v.get("ok")), _count(v.get("fail"))
    # ok+fail can never exceed count in a sane store; clamp corrupt sums.
    if ok + fail > count:
        count = ok + fail
    return {"count": count, "ok": ok, "fail": fail,
            "total_ms": round(_num(v.get("total_ms")), 1),
            "last_ms": round(_num(v.get("last_ms")), 1),
            "last_at": _count(v.get("last_at"))}

class Metrics:
    """Per-tool count / success% / avg ms -> metrics.json (0600).
    Shape-guarded: any corrupt field type is sanitized, never raised."""
    MAX_TOOLS = 200
    def __init__(self, path=None):
        self._path = Path(path) if path else None
        self._lock = threading.Lock()
        self._tools = {}
        self._load()

    @property
    def path(self) -> Path:
        return self._path or (_data_dir() / "metrics.json")

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._tools = {str(k)[:60]: _sanitize_tool_stats(v)
                               for k, v in list(data.items())[:self.MAX_TOOLS]
                               if isinstance(v, dict)}
        except (OSError, ValueError):
            self._tools = {}

    def record(self, tool, ok, ms) -> None:
        tool = str(tool or "unknown")[:60]
        ms = _num(ms, 0, 3_600_000)
        with self._lock:
            if tool not in self._tools and len(self._tools) >= self.MAX_TOOLS:
                oldest = min(self._tools,
                             key=lambda k: self._tools[k].get("last_at", 0))
                del self._tools[oldest]
            t = _sanitize_tool_stats(self._tools.get(tool))
            t["count"] += 1
            t["ok" if ok else "fail"] += 1
            t["total_ms"] = round(t["total_ms"] + ms, 1)
            t["last_ms"] = round(ms, 1)
            t["last_at"] = int(time.time())
            self._tools[tool] = t
            snapshot = {k: dict(v) for k, v in self._tools.items()}
        _atomic_json(self.path, snapshot)

    def summary(self) -> dict:
        with self._lock:
            items = [(k, _sanitize_tool_stats(v))
                     for k, v in sorted(self._tools.items())
                     if isinstance(v, dict)]
        out = {}
        for name, t in items:
            count = t["count"]
            out[name] = {
                "count": count, "ok": t["ok"], "fail": t["fail"],
                "success_pct": round(100.0 * t["ok"] / count, 1)
                if count else 0.0,
                "avg_ms": round(t["total_ms"] / count, 1)
                if count else 0.0,
                "last_ms": t["last_ms"]}
        return out

    def spoken(self) -> str:
        s = self.summary()
        if not s:
            return "Harness metrics: no tool calls recorded yet."
        total = sum(v["count"] for v in s.values())
        ok = sum(v["ok"] for v in s.values())
        worst = min(s.items(), key=lambda kv: kv[1]["success_pct"])
        slowest = max(s.items(), key=lambda kv: kv[1]["avg_ms"])
        return (f"Harness: {total} tool calls, "
                f"{round(100.0*ok/total,1) if total else 0}% success across "
                f"{len(s)} tools. Weakest: {worst[0]} "
                f"{worst[1]['success_pct']}%. Slowest avg: {slowest[0]} "
                f"{slowest[1]['avg_ms']}ms.")

metrics = Metrics()

# ------------------------------------------------------------- session context
class SessionContext:
    """Last folder/file/app/window/result — pronoun resolution source.
    Relevant-only injection: summary() is one short line."""
    FIELDS = ("last_folder", "last_file", "last_app", "last_window",
              "last_url", "last_query", "last_result_tool")
    def __init__(self):
        self._lock = threading.Lock()
        self._data = {f: "" for f in self.FIELDS}
        self._data["updated_at"] = 0

    def update(self, **kw) -> None:
        with self._lock:
            changed = False
            for k, v in kw.items():
                if k in self.FIELDS and v:
                    self._data[k] = str(v)[:300]
                    changed = True
            if changed:
                self._data["updated_at"] = int(time.time())

    def get(self, field, default=""):
        with self._lock:
            return self._data.get(field, default)

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._data)

    def clear(self):
        with self._lock:
            for f in self.FIELDS:
                self._data[f] = ""

    def summary(self) -> str:
        s = self.snapshot()
        bits = [f"{k.replace('last_','')}={s[k]}" for k in self.FIELDS
                if s.get(k)]
        return "Session context: " + (", ".join(bits) if bits else "empty")

    def resolve_pronouns(self, text: str) -> str:
        """'rename it' / 'open that folder' -> concrete last target.
        Only rewrites when a real value exists; else text unchanged."""
        import re
        out = str(text or "")
        folder, file_, app = (self.get("last_folder"), self.get("last_file"),
                              self.get("last_app"))
        if folder:
            out = re.sub(r"\b(that|the same|this) folder\b",
                         f"folder {folder}", out, flags=re.I)
        target = file_ or folder
        if target:
            out = re.sub(r"\b(rename|delete|trash|move|copy|zip|open|"
                         r"convert|play) it\b",
                         rf"\1 {target}", out, flags=re.I)
        if app:
            out = re.sub(r"\b(close|focus) it\b", rf"\1 {app}", out, flags=re.I)
        return out

    def note_tool(self, tool, kwargs) -> None:
        """Learn context from a successful tool call's arguments."""
        a = kwargs or {}
        action = str(a.get("action") or "").lower()
        target = str(a.get("target") or "")
        dest = str(a.get("dest") or "")
        if tool == "file_action":
            if action in ("open", "list", "mkdir"):
                self.update(last_folder=dest or target)
            elif action in ("rename", "move", "copy"):
                self.update(last_file=dest or target,
                            last_folder=os.path.dirname(dest or target))
            elif target:
                self.update(last_file=target)
        elif tool == "write_file":
            self.update(last_file=str(a.get("path") or ""))
        elif tool == "desktop_action" and action in ("launch", "focus", "close"):
            self.update(last_app=target, last_window=target)
        elif tool == "web_research":
            self.update(last_query=str(a.get("query") or ""))
        elif tool == "web_read":
            self.update(last_url=str(a.get("url") or ""))
        self.update(last_result_tool=tool)

context = SessionContext()

# ------------------------------------------------------------------ undo log
_SUPPRESS_UNDO = contextvars.ContextVar("grim_suppress_undo", default=False)

def suppress_undo():
    return _SUPPRESS_UNDO.set(True)

def restore_undo(token):
    _SUPPRESS_UNDO.reset(token)

# Friendly first-segment -> real folder (mirrors hands.files_hands
# FRIENDLY_DIRS; duplicated here so state stays import-cycle free).
_FRIENDLY = {"desktop": "Desktop", "downloads": "Downloads",
             "download": "Downloads", "documents": "Documents",
             "docs": "Documents", "pictures": "Pictures",
             "photos": "Pictures", "picture": "Pictures",
             "screenshots": os.path.join("Pictures", "Screenshots"),
             "screenshot": os.path.join("Pictures", "Screenshots"),
             "music": "Music", "songs": "Music",
             "videos": "Videos", "movies": "Videos", "video": "Videos",
             "home": "",
             "trash": os.path.join(".local", "share", "Trash", "files")}
_FRIENDLY_ROOTS = {"Desktop", "Downloads", "Documents", "Pictures",
                   "Music", "Videos",
                   os.path.join("Pictures", "Screenshots")}
_RC = {".bashrc", ".zshrc", ".profile", ".bash_profile", ".bash_login",
       ".bash_logout", ".zprofile", ".zshenv", ".zlogin", ".zlogout",
       ".inputrc", ".xprofile", ".xsessionrc", ".pam_environment",
       ".netrc", ".gitconfig"}

def _home_real() -> str:
    return os.path.realpath(os.path.expanduser("~"))

def resolve_friendly_path(raw) -> str:
    """Voice-style path -> absolute normpath under the REAL home.
    'desktop/a'/'~/desktop/a'/'/home/<anyone>/Desktop/a' all resolve
    to ~/Desktop/a. ''/home tokens resolve to home itself (callers
    that mutate must refuse that via is_root_or_home)."""
    text = str(raw or "").strip().strip('"').strip("'").strip()
    home = _home_real()
    if text in ("", "~", ".", "home"):
        return home
    if text == "~" or text.startswith("~/") or re.match(
            r"^~[A-Za-z0-9_.\-]+(/|$)", text):
        rest = text.split("/", 1)[1] if "/" in text else ""
        parts = [x for x in rest.split("/") if x not in ("", ".")]
        return _map_friendly_parts(parts, home)
    if os.path.isabs(text):
        cand = os.path.normpath(text)
        if cand == home or cand.startswith(home + os.sep):
            rel = os.path.relpath(cand, home)
            parts = [x for x in rel.split(os.sep) if x not in ("", ".")]
            mapped = _map_friendly_parts(parts, home)
            # Exact existing path wins over friendly remapping.
            return cand if os.path.lexists(cand) else mapped
        segs = [x for x in cand.split(os.sep) if x not in ("", ".")]
        if len(segs) >= 2 and segs[0].lower() in ("home", "users"):
            return _map_friendly_parts(segs[2:], home)
        return cand
    parts = [x for x in text.split("/") if x not in ("", ".")]
    if len(parts) >= 3 and parts[0].lower() in ("home", "users") \
            and parts[2].lower() in _FRIENDLY:
        parts = parts[2:]
    return _map_friendly_parts(parts, home)

def _map_friendly_parts(parts, home):
    if not parts:
        return home
    mapped = _FRIENDLY.get(parts[0].lower())
    if mapped is None:
        return os.path.normpath(os.path.join(home, *parts))
    base = os.path.join(home, mapped) if mapped else home
    return os.path.normpath(os.path.join(base, *parts[1:])) \
        if len(parts) > 1 else os.path.normpath(base)

def is_root_or_home(path) -> bool:
    """True for /, home itself, or a friendly root folder
    (~/Desktop, ~/Downloads, ...). Trash/move of these is refused:
    an undo inverse must never trash/move a whole root folder."""
    if not path:
        return True
    home = _home_real()
    for cand in {os.path.normpath(str(path)),
                 os.path.realpath(str(path))}:
        if cand in (os.sep, home):
            return True
        if cand.startswith(home + os.sep):
            rel = os.path.relpath(cand, home)
            if rel in _FRIENDLY_ROOTS:
                return True
            # case-variant root that does not exist yet (~/desktop)
            if rel.lower() in {r.lower() for r in _FRIENDLY_ROOTS} \
                    and os.sep not in rel:
                return True
    return False

def _is_trash_path(path) -> bool:
    home = _home_real()
    trash = os.path.join(home, ".local", "share", "Trash", "files")
    cand = os.path.normpath(str(path or ""))
    return cand.startswith(trash + os.sep)

def _undo_path_refusal(path, *, allow_trash=False) -> str | None:
    """None = safe undo path; else exact refusal. Resolved absolute
    paths inside home only, never root/home/friendly-root/protected."""
    if not path or not os.path.isabs(str(path)):
        return f"undo path is not a resolved absolute path: {path!r}"
    cand = os.path.normpath(str(path))
    home = _home_real()
    if is_root_or_home(cand):
        return f"refusing to trash/move home or a friendly root folder: {cand}"
    if cand != home and not cand.startswith(home + os.sep):
        return f"undo path is outside home: {cand}"
    if allow_trash and _is_trash_path(cand):
        # Inside Trash/files: still refuse protected names within it.
        rel = os.path.relpath(
            cand, os.path.join(home, ".local", "share", "Trash", "files"))
        parts = [x.lower() for x in rel.split(os.sep)]
    else:
        parts = [x.lower() for x in
                 os.path.relpath(cand, home).split(os.sep)]
    if any(x in (".ssh", ".gnupg", ".aws") for x in parts):
        return f"undo path is protected: {cand}"
    seqs = [(".config", "grim"), (".config", "autostart"),
            (".local", "share", "grim"), (".config", "bravesoftware"),
            (".config", "brave-browser"), (".config", "brave")]
    for seq in seqs:
        n = len(seq)
        if any(tuple(parts[i:i + n]) == seq
               for i in range(len(parts) - n + 1)):
            # Trash/files is the one .local/share exception, handled
            # above; .local/share/grim itself stays protected.
            if not (allow_trash and _is_trash_path(cand)
                    and seq == (".local", "share", "grim")):
                return f"undo path is protected: {cand}"
    base = parts[-1] if parts else ""
    if base.startswith(".env") or base.endswith((".pem", ".key")) \
            or base in _RC:
        return f"undo path is protected: {cand}"
    return None

def _identity_of(path):
    """(dev, ino, is_dir) identity of the exact object at path, or
    None. Undo refuses if the object was replaced since recording."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    import stat as _stat
    return {"dev": st.st_dev, "ino": st.st_ino,
            "dir": bool(_stat.S_ISDIR(st.st_mode)),
            "link": bool(_stat.S_ISLNK(st.st_mode))}

def _clean_result_path(text):
    cand = str(text or "").strip().strip('"').strip("'").strip()
    for suffix in (" (verified", " (path corrected", " (recoverable"):
        idx = cand.find(suffix)
        if idx > 0:
            cand = cand[:idx].strip()
    return cand.rstrip(").,") if cand.endswith(")") else cand

def _arrow_paths(text):
    """'✅ Renamed /home/x/a file.txt -> /home/x/b.txt (verified...)'
    -> (src, dst) resolved absolute, spaces preserved; else (None,None)."""
    t = str(text or "")
    if " -> " not in t:
        return None, None
    left, right = t.split(" -> ", 1)
    dst = _clean_result_path(right.splitlines()[0] if right else "")
    if not os.path.isabs(dst):
        return None, None
    slash = left.find("/")
    if slash < 0:
        # "Wrote N bytes -> /home/.../note.txt": dst only.
        return None, os.path.normpath(dst)
    src = _clean_result_path(left[slash:])
    if not os.path.isabs(src):
        return None, os.path.normpath(dst)
    return os.path.normpath(src), os.path.normpath(dst)

class UndoLog:
    """Inverse operations for file ops, newest last, capped 50,
    persisted undo.json (0600). Undo itself is never recorded.

    Safety (chief audit A): inverses store RESOLVED absolute paths
    only (parsed from the verified result text when available);
    trash/move of home or a friendly root is refused at record AND
    at undo time; mkdir/write inverses exist only when the op
    actually created the object; entries expire (TTL) and carry the
    target's dev/ino identity, re-checked before undo; undo claims
    its entry atomically so parallel undos cannot double-execute."""
    CAP = 50
    TTL = 24 * 3600
    def __init__(self, path=None):
        self._path = Path(path) if path else None
        self._lock = threading.Lock()
        self._entries = []
        self._load()

    @property
    def path(self) -> Path:
        return self._path or (_data_dir() / "undo.json")

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                self._entries = [e for e in data
                                 if isinstance(e, dict)
                                 and isinstance(e.get("args"), dict)
                                 and isinstance(e.get("tool"), str)][-self.CAP:]
        except (OSError, ValueError):
            self._entries = []

    def _save_locked(self):
        _atomic_json(self.path, self._entries)

    def record(self, kind, inverse_tool, inverse_args, label,
               identity=None, verified=False) -> bool:
        """Append one inverse. Returns False (records nothing) when
        the inverse would trash/move home, a friendly root, a
        protected path, or anything outside home."""
        if _SUPPRESS_UNDO.get():
            return False
        args = dict(inverse_args or {})
        if inverse_tool == "file_action":
            # Stored inverses carry resolved absolute paths only,
            # whatever form the caller used.
            for key in ("target", "dest"):
                if isinstance(args.get(key), str) and args[key]:
                    args[key] = resolve_friendly_path(args[key])
        refusal = self._inverse_refusal(inverse_tool, args)
        if refusal:
            return False
        if identity is None and args.get("target"):
            identity = _identity_of(args["target"])
        now = int(time.time())
        with self._lock:
            self._entries.append({
                "id": uuid.uuid4().hex, "kind": str(kind),
                "tool": str(inverse_tool), "args": args,
                "label": str(label)[:160], "at": now,
                "expires_at": now + self.TTL,
                "identity": identity, "verified": bool(verified)})
            self._entries = self._entries[-self.CAP:]
            self._save_locked()
        return True

    @staticmethod
    def _inverse_refusal(tool, args) -> str | None:
        if tool != "file_action":
            return None
        action = str(args.get("action") or "").lower()
        target, dest = args.get("target"), args.get("dest")
        if action in ("trash", "delete", "move", "rename"):
            # Restoring from Trash: source may live in Trash/files.
            refusal = _undo_path_refusal(
                target, allow_trash=(action in ("move", "rename")))
            if refusal:
                return refusal
        if action in ("move", "rename") and dest:
            refusal = _undo_path_refusal(dest)
            if refusal:
                return refusal
            if os.path.normpath(str(target)) == os.path.normpath(str(dest)):
                return "undo source and destination are the same path"
        return None

    def record_from_tool(self, tool, kwargs, ok=True, result=None,
                         pre_existing=None) -> bool:
        """Derive inverse from a successful file op.

        result: the tool's verified result text — the ONLY trusted
        source of resolved src/dst (bare-name search, dest-folder
        and trash-collision suffixes are already resolved in it).
        Without result, paths are still resolved to absolute home
        paths and dest semantics applied, never stored raw.
        pre_existing: True when the mkdir/write target already
        existed before the op (harness captures it pre-handler);
        mkdir/write inverses are recorded ONLY for created objects.
        """
        if not ok or _SUPPRESS_UNDO.get():
            return False
        a = kwargs or {}
        action = str(a.get("action") or "").lower()
        target = str(a.get("target") or "")
        dest = str(a.get("dest") or "")
        text = str(result or "")
        if tool == "write_file" or (tool == "file_action" and action in
                                    ("write_file", "write", "create_file")):
            raw_path = str(a.get("path") or target)
            if pre_existing is not False:
                return False  # overwrite (or unknown): not created by us
            _src, dst = _arrow_paths(text)
            path = dst or resolve_friendly_path(raw_path)
            return self.record(
                "write_file", "file_action",
                {"action": "trash", "target": path},
                f"undo write: trash {path}",
                identity=_identity_of(path), verified=bool(dst))
        if tool != "file_action":
            return False
        src, dst = _arrow_paths(text)
        if action in ("rename", "move"):
            if not (src and dst):
                if not target or not dest or "/" not in target.strip("/"):
                    return False  # bare name: real location unknowable
                src = resolve_friendly_path(target)
                dst = self._dest_semantics(src, dest, keep_beside=True)
            return self.record(
                action, "file_action",
                {"action": "move", "target": dst, "dest": src},
                f"undo {action}: {dst} -> {src}",
                identity=_identity_of(dst), verified=bool(text and dst))
        if action == "copy":
            if not (src and dst):
                if not target or not dest or "/" not in target.strip("/"):
                    return False
                src = resolve_friendly_path(target)
                dst = self._dest_semantics(src, dest, keep_beside=False)
            return self.record(
                "copy", "file_action",
                {"action": "trash", "target": dst},
                f"undo copy: trash {dst}",
                identity=_identity_of(dst), verified=bool(text and dst))
        if action in ("mkdir", "create_folder", "make_folder"):
            if "already exists" in text.lower() or pre_existing:
                return False  # folder pre-existed: undo must not trash it
            path = None
            m = re.search(r"Created folder:\s*(/.+)$", text.strip())
            if m:
                path = os.path.normpath(_clean_result_path(m.group(1)))
            elif pre_existing is False and target:
                path = resolve_friendly_path(target)
            if not path:
                return False  # creation not proven
            return self.record(
                "mkdir", "file_action",
                {"action": "trash", "target": path},
                f"undo mkdir: trash {path}",
                identity=_identity_of(path), verified=bool(m))
        if action in ("trash", "delete"):
            if src and dst:
                original, trash_copy = src, dst
            elif target and "/" in target.strip("/"):
                original = resolve_friendly_path(target)
                name = os.path.basename(original.rstrip("/"))
                trash_copy = os.path.join(
                    _home_real(), ".local", "share", "Trash", "files", name)
            else:
                return False
            return self.record(
                "trash", "file_action",
                {"action": "move", "target": trash_copy,
                 "dest": original},
                f"undo trash: restore {trash_copy} -> {original}",
                identity=_identity_of(trash_copy),
                verified=bool(src and dst))
        return False

    @staticmethod
    def _dest_semantics(src, dest_raw, keep_beside):
        raw = str(dest_raw or "").strip()
        if keep_beside and raw and "/" not in raw.rstrip("/") \
                and raw.lower() not in _FRIENDLY:
            name = raw
            src_ext = os.path.splitext(os.path.basename(src.rstrip("/")))[1]
            if src_ext and not os.path.splitext(name)[1]:
                name += src_ext
            return os.path.join(os.path.dirname(src.rstrip("/")), name)
        d = resolve_friendly_path(raw)
        if raw.lower().rstrip("/") in _FRIENDLY or raw.endswith("/") \
                or os.path.isdir(d):
            return os.path.join(d, os.path.basename(src.rstrip("/")))
        return d

    def validate(self, entry) -> str | None:
        """None = entry may execute now; else exact refusal (expired,
        identity replaced/missing, root/protected/outside target).
        Legacy entries without identity still get expiry+path checks."""
        if not isinstance(entry, dict) or not isinstance(entry.get("args"), dict):
            return "undo entry is malformed"
        now = time.time()
        expires = entry.get("expires_at")
        if not isinstance(expires, (int, float)) or isinstance(expires, bool):
            at = entry.get("at")
            expires = (at + self.TTL) if isinstance(at, (int, float)) \
                and not isinstance(at, bool) else 0
        if expires <= now:
            return "undo entry expired (older than 24h); not executing it"
        refusal = self._inverse_refusal(entry.get("tool"), entry["args"])
        if refusal:
            return refusal
        identity = entry.get("identity")
        target = entry["args"].get("target")
        if isinstance(identity, dict) and target:
            current = _identity_of(target)
            if current is None:
                return f"undo target no longer exists: {target}"
            if (current["dev"], current["ino"]) != \
                    (identity.get("dev"), identity.get("ino")):
                return (f"undo target was replaced since recording "
                        f"(identity changed): {target}")
        elif entry.get("verified") and target \
                and not os.path.lexists(str(target)):
            return f"undo target no longer exists: {target}"
        return None

    def peek(self):
        with self._lock:
            return dict(self._entries[-1]) if self._entries else None

    def claim(self):
        """Atomically remove+return the newest entry (persisted), so
        two concurrent undo calls can never execute the same inverse.
        Caller push_back()s on failure."""
        with self._lock:
            entry = self._entries.pop() if self._entries else None
            if entry is not None:
                self._save_locked()
            return entry

    def pop(self):
        return self.claim()

    def push_back(self, entry):
        if not isinstance(entry, dict):
            return
        with self._lock:
            eid = entry.get("id")
            if eid and any(e.get("id") == eid for e in self._entries):
                return  # already restored; never duplicate a claim
            self._entries.append(entry)
            self._entries = self._entries[-self.CAP:]
            self._save_locked()

    def __len__(self):
        with self._lock:
            return len(self._entries)

    def clear(self):
        with self._lock:
            self._entries = []
            self._save_locked()

undo_log = UndoLog()

# ------------------------------------------------------------- plan progress
class PlanProgress:
    """Persisted completed plan steps (plan-progress.json, 0600) so a
    confirm-retry resumes instead of re-running done steps. Keyed by
    plan fingerprint; entries expire; shape-guarded on load."""
    TTL = 3600
    CAP = 20
    def __init__(self, path=None):
        self._path = Path(path) if path else None
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path or (_data_dir() / "plan-progress.json")

    def _load_locked(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        now = time.time()
        out = {}
        for fp, entry in list(data.items())[:self.CAP]:
            if not isinstance(entry, dict) \
                    or not isinstance(entry.get("done"), dict):
                continue
            updated = entry.get("updated_at")
            if not isinstance(updated, (int, float)) \
                    or isinstance(updated, bool) \
                    or now - updated > self.TTL:
                continue
            done = {str(k): v for k, v in entry["done"].items()
                    if isinstance(v, dict) and v.get("ok") is True}
            if done:
                out[str(fp)] = {"goal": str(entry.get("goal") or "")[:160],
                                "updated_at": updated, "done": done}
        return out

    def get_done(self, fingerprint) -> dict:
        with self._lock:
            entry = self._load_locked().get(str(fingerprint))
            return dict(entry["done"]) if entry else {}

    def record_done(self, fingerprint, goal, step_id, result: dict) -> None:
        if not isinstance(result, dict) or result.get("ok") is not True:
            return
        with self._lock:
            data = self._load_locked()
            entry = data.setdefault(str(fingerprint),
                                    {"goal": str(goal or "")[:160],
                                     "updated_at": 0, "done": {}})
            entry["done"][str(step_id)] = {
                "tool": str(result.get("tool") or "")[:60], "ok": True,
                "text": str(result.get("text") or "")[:500],
                "data": result.get("data") if isinstance(
                    result.get("data"), dict) else {},
                "ms": _num(result.get("ms"), 0, 3_600_000)}
            entry["updated_at"] = time.time()
            while len(data) > self.CAP:
                oldest = min(data, key=lambda k: data[k]["updated_at"])
                del data[oldest]
            _atomic_json(self.path, data)

    def clear(self, fingerprint) -> None:
        with self._lock:
            data = self._load_locked()
            if data.pop(str(fingerprint), None) is not None:
                _atomic_json(self.path, data)

plan_progress = PlanProgress()
