"""Grim backend process controller 💀
Start/Stop button launches: .venv/bin/python agent.py console
LiveKit Agents 1.9.5 verified: console/dev/connect modes exist
(livekit/agents/cli/_legacy.py). If console exits instantly with an
unknown-command error, we retry once with `dev` (documented fallback).
Pure stdlib + callbacks so it is unit-testable without Qt.

Concurrency model: one RLock guards every state transition and a
monotonic generation counter identifies the current spawn. The reader
thread captures (proc, generation) at spawn; its exit path only acts
(fallback / on_state / emit) when that generation is still current, so
a stop()+start() can never be clobbered by a stale reader, and the
console->dev fallback can never race a stop into a duplicate backend.
Stopping is an explicit state: while a stop is terminating the old
process, start() refuses ("stopping") instead of spawning a duplicate
beside it, and the proc reference is kept until it is really dead.
on_state callbacks carry the generation (3-arg form; legacy 2-arg
callbacks still work) so stale callbacks can be dropped downstream.
"""
import inspect
import json
import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def grim_home() -> Path:
    """User home, resolved FRESH from $HOME (pwd entry only when
    $HOME is unset/empty) so frontend, backend subprocess and a
    backend-only terminal launch all agree even when one of them
    was started with a different environment."""
    home = os.environ.get("HOME", "").strip()
    return Path(home) if home else Path(os.path.expanduser("~"))


def events_file() -> Path:
    """THE island event-bus path — one resolver for every process.

    $GRIM_EVENTS_FILE wins (run-grim.sh exports it; the frontend
    passes it explicitly to the backend subprocess, so the writer
    and the tailer can never diverge). A relative override is
    anchored at $HOME, never at cwd (frontend/backend cwds differ).
    Default: ~/.local/share/grim/events.jsonl. Resolved fresh on
    every call: an import-time constant froze whatever HOME the
    first importer happened to have."""
    raw = os.environ.get("GRIM_EVENTS_FILE", "").strip()
    if raw:
        p = Path(os.path.expanduser(raw))
        return p if p.is_absolute() else grim_home() / p
    return grim_home() / ".local" / "share" / "grim" / "events.jsonl"


# Import-time snapshot for legacy readers; emit/rotate/tail resolve
# fresh via events_file() above.
EVENTS = events_file()
SESSION_FLAG = EVENTS.parent / "session-allow.json"
EVENTS_MAX_BYTES = 2 * 1024 * 1024     # rotate on backend start / emit

# --- secret redaction (shared by bridge.clean + emit_event) ----------
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
                  r"[A-Za-z0-9_-]{4,}\b")
_SK = re.compile(r"\bsk-(?:ant-|proj-|live-)?[A-Za-z0-9_-]{8,}\b")
_KNOWN_TOKEN = re.compile(
    r"\b(?:ghp|gho|github_pat|xox[baprs]|AKIA)[-_A-Za-z0-9]{8,}\b")
_KV_SECRET = re.compile(
    r"(?i)\b(password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"token|secret|authorization|client[_-]?secret)\b"
    r"(\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|\S+)")
_URL_QUERY = re.compile(r"(https?://[^\s/?#]+(?:/[^\s?#]*)?)\?[^\s#]*")


def redact_text(text):
    """Strip credentials from a string before it is shown or written.
    Covers key=value secrets, Bearer tokens, JWTs, sk-/known API keys
    and whole URL query strings (signed URLs carry tokens there)."""
    t = str(text if text is not None else "")
    t = _URL_QUERY.sub(r"\1?•••", t)
    t = _BEARER.sub("Bearer •••", t)
    t = _JWT.sub("•••", t)
    t = _SK.sub("•••", t)
    t = _KNOWN_TOKEN.sub("•••", t)
    t = _KV_SECRET.sub(lambda m: m.group(1) + m.group(2) + "•••", t)
    return t


def _redact_value(value):
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(k): _redact_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_value(v) for v in value]
    return value


def parse_event_line(line):
    """One events.jsonl line (bytes or str) -> dict, or None.
    Malformed JSON, non-dict JSON (list/number/string/null) and blank
    lines all return None; never raises, so one bad line cannot kill
    the tail loop or swallow the lines after it."""
    try:
        if isinstance(line, (bytes, bytearray)):
            line = bytes(line).decode("utf-8", "replace")
        if not isinstance(line, str) or not line.strip():
            return None
        ev = json.loads(line)
    except Exception:
        return None
    return ev if isinstance(ev, dict) else None


def _ensure_private_dir(path):
    try:
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, 0o700)
    except OSError:
        pass


def append_private_line(path, line):
    """Append one line to a 0600 file (created 0600, tightened if an
    older broader-permission file already exists). Returns True/False
    instead of raising, so callers can surface write failures."""
    try:
        _ensure_private_dir(path.parent)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.fchmod(fd, 0o600)
            data = line.encode("utf-8")
            # os.write may accept only part of a long line (data
            # cards): a partial write leaves an unterminated line
            # the tailer can never consume and the next event
            # merges into it — both islands lost. Write it all.
            while data:
                data = data[os.write(fd, data):]
        finally:
            os.close(fd)
        return True
    except OSError:
        return False


def rotate_events(max_bytes=None):
    """Rotate events.jsonl -> events.jsonl.1 when oversized. Called on
    backend start (and opportunistically from emit_event) so the file
    the frontend tails cannot grow without bound. The bridge detects
    the inode change and re-tails from 0. Returns True if rotated."""
    limit = EVENTS_MAX_BYTES if max_bytes is None else max_bytes
    path = events_file()
    try:
        if path.stat().st_size <= limit:
            return False
        _ensure_private_dir(path.parent)
        os.replace(path, path.with_name(path.name + ".1"))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.close(fd)
        return True
    except OSError:
        return False


def clear_session_flag():
    """Session-allow belongs to one backend session: cleared on every
    backend start and stop so it can never leak into the next run."""
    try:
        SESSION_FLAG.unlink()
    except OSError:
        pass


def emit_event(kind: str, message: str = "", state: str = "", progress=-1,
               **extra):
    """Append one JSON-lines event; frontend tails this file.
    Extra fields (e.g. tool/status/duration_ms for type="tool",
    done/total/url/status for type="research") ride along; the core
    {ts,type,message,state,progress} protocol always wins. Every
    string is secret-redacted and the file is kept 0600."""
    event = _redact_value(dict(extra))
    event.update({"ts": time.time(), "type": redact_text(kind),
                  "message": redact_text(message),
                  "state": redact_text(state), "progress": progress})
    rotate_events()
    return append_private_line(events_file(), json.dumps(event) + "\n")


class BackendController:
    def __init__(self, root=None, cmd=None, on_log=None, on_state=None):
        self.root = Path(root) if root else ROOT
        self._cmd_override = cmd          # tests inject a dummy process
        self.on_log = on_log or (lambda line: None)
        self.on_state = on_state or (lambda running, crashed: None)
        # 3-arg on_state(running, crashed, generation) preferred;
        # legacy 2-arg callbacks keep working unchanged.
        try:
            params = inspect.signature(self.on_state).parameters.values()
            self._state_wants_generation = any(
                p.kind == inspect.Parameter.VAR_POSITIONAL
                for p in params) or sum(
                1 for p in params
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                              inspect.Parameter.POSITIONAL_OR_KEYWORD)) >= 3
        except (TypeError, ValueError):
            self._state_wants_generation = False
        self.proc = None
        self.mode = "console"
        self._reader = None
        self._stopping = False
        self._lock = threading.RLock()
        self._generation = 0              # bumped per spawn and per stop
        self._started_at = 0.0
        self.log_tail = []

    def _command(self, mode):
        if self._cmd_override:
            return list(self._cmd_override)
        py = self.root / ".venv" / "bin" / "python"
        if not py.exists():
            py = Path(os.sys.executable)
        return [str(py), str(self.root / "agent.py"), mode]

    @property
    def running(self):
        with self._lock:
            proc = self.proc
        return proc is not None and proc.poll() is None

    @property
    def stopping(self):
        """True while a stop is terminating the backend (or a stop
        timed out with the process still alive). Start is refused
        in this state — never a duplicate backend."""
        with self._lock:
            return self._stopping

    @property
    def generation(self):
        with self._lock:
            return self._generation

    # callbacks must never kill the reader / caller thread
    def _safe_log(self, line):
        try:
            self.on_log(redact_text(line))
        except Exception:
            pass

    def _safe_state(self, running, crashed, generation=None):
        try:
            if self._state_wants_generation:
                self.on_state(running, crashed,
                              self._generation if generation is None
                              else generation)
            else:
                self.on_state(running, crashed)
        except Exception:
            pass

    def start(self):
        with self._lock:
            if self._stopping:
                return "stopping"   # old backend still terminating:
                #                     never spawn a duplicate beside it
            if self.proc is not None and self.proc.poll() is None:
                return "already running"   # never a duplicate backend
            self.mode = "console"
            self._generation += 1
            generation = self._generation
            clear_session_flag()           # new backend = new session
            rotate_events()
            return self._spawn_locked(self.mode, generation)

    def _spawn_locked(self, mode, generation):
        """Spawn under the lock; Popen failure is reported, not raised."""
        # Pin the island bus for the subprocess: same HOME and the
        # exact events file this frontend tails, whatever env the
        # frontend itself was launched with.
        env = dict(os.environ, PYTHONUNBUFFERED="1",
                   HOME=str(grim_home()),
                   GRIM_EVENTS_FILE=str(events_file()))
        try:
            proc = subprocess.Popen(
                self._command(mode), cwd=str(self.root), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1, start_new_session=True)
        except Exception as e:             # missing python/agent, EACCES…
            self.proc = None
            self._stopping = False
            self._safe_log(f"❌ backend failed to start: "
                           f"{type(e).__name__}: {e}")
            self._safe_state(False, True, generation)
            emit_event("backend", "Grim backend failed to start", "error",
                       generation=generation)
            return f"error: {type(e).__name__}: {e}"
        self.proc = proc
        self._started_at = time.time()
        reader = threading.Thread(
            target=self._read_loop, args=(proc, generation, mode),
            daemon=True, name=f"grim-backend-reader-{generation}")
        self._reader = reader
        reader.start()
        self._safe_state(True, False, generation)
        emit_event("backend", f"Grim backend started ({mode})", "listening",
                   generation=generation)
        return f"started ({mode})"

    def _read_loop(self, proc, generation, mode):
        started_at = time.time()
        saw_unknown_cmd = False
        rc = None
        try:
            if proc.stdout is not None:
                for line in proc.stdout:
                    line = line.rstrip()
                    if not line:
                        continue
                    low = line.lower()
                    if "no such command" in low or "unknown command" in low:
                        saw_unknown_cmd = True
                    with self._lock:
                        self.log_tail.append(redact_text(line))
                        del self.log_tail[:-200]
                    self._safe_log(line)
        except Exception:
            pass                           # pipe torn down mid-read
        finally:
            try:
                rc = proc.wait()
            except Exception:
                rc = proc.poll()
            self._on_exit(proc, generation, mode, rc,
                          saw_unknown_cmd, started_at)

    def _on_exit(self, proc, generation, mode, rc, saw_unknown_cmd,
                 started_at):
        with self._lock:
            if generation != self._generation or proc is not self.proc:
                return                     # stale reader: stop/start won
            # console unsupported -> one automatic fallback to dev,
            # claimed atomically so a concurrent stop cannot also spawn
            if (saw_unknown_cmd and mode == "console"
                    and not self._stopping and not self._cmd_override
                    and time.time() - started_at < 20):
                self.mode = "dev"
                self._generation += 1
                self._safe_log("⚠️ console mode unsupported, "
                               "falling back to dev")
                self._spawn_locked("dev", self._generation)
                return
            crashed = not self._stopping and rc not in (0, None)
            self.proc = None
            self._stopping = False
            clear_session_flag()           # backend session ended
        self._safe_state(False, crashed, generation)
        emit_event("backend",
                   "Grim backend stopped" if not crashed
                   else f"Grim backend crashed (exit {rc})",
                   "off" if not crashed else "error",
                   generation=generation)

    def stop(self, timeout=8):
        with self._lock:
            proc = self.proc
            if self._stopping and proc is not None \
                    and proc.poll() is None:
                wait_for = proc    # another stop owns termination;
                #                    wait for it instead of racing it
            elif proc is None or proc.poll() is not None:
                if proc is not None and proc is self.proc:
                    self.proc = None
                self._stopping = False
                return "not running"
            else:
                wait_for = None
                self._stopping = True
                self._generation += 1      # invalidate reader exit path
                generation = self._generation
                reader = self._reader
                # proc reference KEPT until really dead: running/
                # stopping stay truthful and start() stays refused.
        if wait_for is not None:
            try:
                wait_for.wait(timeout=max(0.1, timeout))
            except Exception:
                pass
            return "stopped" if wait_for.poll() is not None \
                else "stop timeout"
        clear_session_flag()
        self._terminate(proc, timeout)
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=2)
        dead = proc.poll() is not None
        with self._lock:
            if dead and self.proc is proc:
                self.proc = None
                self._stopping = False
            # timeout with proc alive: keep proc + stopping so a
            # later start() can never duplicate beside the survivor;
            # a later stop() retries termination.
        if not dead:
            return "stop timeout"
        self._safe_state(False, False, generation)
        emit_event("backend", "Grim backend stopped", "off",
                   generation=generation)
        return "stopped"

    @staticmethod
    def _terminate(proc, timeout):
        """SIGTERM the process group, escalate to SIGKILL; every step
        tolerates the process exiting underneath us and a second
        wait timeout never raises out of stop()."""
        def signal_group(sig):
            try:
                os.killpg(os.getpgid(proc.pid), sig)
                return True
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    proc.send_signal(sig)
                    return True
                except (ProcessLookupError, OSError, ValueError):
                    return False
        if proc.poll() is not None:
            return
        signal_group(signal.SIGTERM)
        try:
            proc.wait(timeout=max(0.1, timeout))
            return
        except subprocess.TimeoutExpired:
            pass
        except Exception:
            return
        signal_group(signal.SIGKILL)
        try:
            proc.wait(timeout=5)
        except Exception:
            pass                           # reported via poll() in stop()

    def restart(self):
        if self.stopping:
            # A stop is already terminating the backend: restart must
            # not wait for it and then resurrect a duplicate.
            return "error: backend is stopping; not starting a duplicate"
        result = self.stop()
        if self.running or self.stopping:
            return "error: backend did not stop; not starting a duplicate"
        if result == "stop timeout":
            return "error: backend did not stop; not starting a duplicate"
        return self.start()
