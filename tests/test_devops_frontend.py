#!/usr/bin/env python3
"""GRIM DevOps Wave2 FIX-D tests 💀 Qt-free where possible.

PySide6.QtCore is stubbed with a minimal functional fake BEFORE the
bridge import, so clean/map_event/parse + bridge queue/confirm/
preview logic run without Qt, a display, audio or a real backend.
BackendController is exercised with real dummy subprocesses.
HOME -> temp dir before imports; bridge._run faked (pactl/systemctl/
xdg-open only recorded). Each area loops 3x; exit nonzero on failure.
Run: python3 tests/test_devops_frontend.py [area ...]
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_TMP = Path(tempfile.mkdtemp(prefix="grim-devops-test-"))
_HOME = _TMP / "home"
_HOME.mkdir(parents=True)
os.environ.update(HOME=str(_HOME), XDG_CONFIG_HOME=str(_HOME / ".config"),
                  XDG_DATA_HOME=str(_HOME / ".local" / "share"))
sys.path.insert(0, str(ROOT))


# ---- minimal QtCore stub (functional enough for bridge logic) -------
class _Emitter:
    def __init__(self):
        self._slots = []

    def connect(self, fn):
        self._slots.append(fn)

    def emit(self, *args):
        for fn in list(self._slots):
            fn(*args)


class _Signal:
    def __init__(self, *a):
        self.name = None

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, obj, objtype=None):
        if obj is None:
            return self
        key = f"_sig_{self.name}"
        if key not in obj.__dict__:
            obj.__dict__[key] = _Emitter()
        return obj.__dict__[key]


_THREAD = object()


class _QObject:
    def __init__(self, parent=None):
        self._parent = parent

    def thread(self):
        return _THREAD

    def deleteLater(self):
        pass


class _QTimer:
    def __init__(self, parent=None):
        self.timeout = _Emitter()
        self._active = False
        self._interval = 0

    def setSingleShot(self, _v):
        pass

    def start(self, ms=0):
        self._interval, self._active = ms, True

    def stop(self):
        self._active = False

    def isActive(self):
        return self._active

    def interval(self):
        return self._interval


class _QThread:
    @staticmethod
    def currentThread():
        return _THREAD


class _Pool:
    def start(self, job):
        job.run()                      # synchronous: deterministic


class _QThreadPool:
    _inst = _Pool()

    @staticmethod
    def globalInstance():
        return _QThreadPool._inst


_qtcore = types.ModuleType("PySide6.QtCore")
_qtcore.QObject = _QObject
_qtcore.Signal = _Signal
_qtcore.Property = lambda _t, getter, notify=None: property(getter)
_qtcore.Slot = lambda *a, **k: (lambda fn: fn)
_qtcore.QTimer = _QTimer
_qtcore.QRunnable = object
_qtcore.QThread = _QThread
_qtcore.QThreadPool = _QThreadPool
_pyside = types.ModuleType("PySide6")
_pyside.QtCore = _qtcore
sys.modules.setdefault("PySide6", _pyside)
sys.modules["PySide6.QtCore"] = _qtcore

import frontend.backend_controller as BC      # noqa: E402
import frontend.bridge as B                   # noqa: E402
from frontend.main import parse_args          # noqa: E402

RUN_CALLS = []
MIC = {"muted": False}


def fake_run(cmd, timeout=10):
    RUN_CALLS.append(list(cmd))
    if cmd[:2] == ["pactl", "get-source-mute"]:
        return "Mute: yes" if MIC["muted"] else "Mute: no"
    if cmd[:2] == ["pactl", "set-source-mute"]:
        MIC["muted"] = not MIC["muted"]
    return ""


B._run = fake_run


class FakePerms:
    def __init__(self):
        self.mode, self.calls = "once", []

    def set_mode(self, m):
        self.calls.append(m)
        self.mode = m
        return f"permission mode: {m.upper()}"

    def status(self):
        return self.mode.upper()


class FakeController:
    def __init__(self):
        self.running, self.calls = False, []

    def start(self):
        self.running = True
        self.calls.append("start")
        return "started"

    def stop(self, timeout=8):
        self.running = False
        self.calls.append("stop")
        return "stopped"

    def restart(self):
        self.calls.append("restart")
        return "restarted"


def make_bridge(preview=False):
    b = B.GrimBridge(preview=preview)
    b._perms = FakePerms()
    b.controller = FakeController()
    b._timer.stop()
    return b


JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signaturepart123"
SECRETS = ["hunter2secret", "sk-proj-abcdefgh12345678", JWT,
           "bearertokenvalue123", "querytokenvalue456"]


def assert_no_secrets(text):
    for secret in SECRETS:
        assert secret not in text, (secret, text)


# ---- areas ------------------------------------------------------------
def area_redaction(i):
    raw = (f"password={SECRETS[0]} api_key: {SECRETS[1]} "
           f"Authorization: Bearer {SECRETS[3]} jwt={JWT} "
           f"open https://example.com/cb?token={SECRETS[4]}&next=/home")
    assert_no_secrets(B.clean(raw, 400))
    assert_no_secrets(BC.redact_text(raw))
    isl = B.map_event({"type": "island", "category": "web", "title": "x",
                       "detail": raw, "state": "done"})
    assert_no_secrets(isl["detail"])
    BC.emit_event("tool", raw, "working", tool="research",
                  args=f"query=x token={SECRETS[0]}",
                  url=f"https://e.com/?sig={SECRETS[4]}")
    assert_no_secrets(BC.EVENTS.read_text())
    assert stat.S_IMODE(BC.EVENTS.stat().st_mode) == 0o600
    # normal text survives
    assert B.clean("Folder created ~/Documents") == \
        "Folder created ~/Documents"


def area_malformed(i):
    for bad in (b"", b"not json", b"[1,2]", b"42", b'"str"', b"null",
                b"{broken", None, 42, ["x"]):
        assert BC.parse_event_line(bad) is None, bad
    assert BC.parse_event_line(b'{"type":"tool"}') == {"type": "tool"}
    for bad in (None, 42, "x", [], {"type": 42}, {"type": ["island"]},
                {"type": "island", "category": {"x": 1}, "title": ["t"],
                 "detail": {"a": 1}, "state": 42, "progress": "zz",
                 "call_id": {"id": 1}, "icon": "../../etc/passwd"},
                {"type": "tool", "tool": 42, "args": {"q": "x"},
                 "status": None},
                {"type": "research", "done": "x", "total": [8],
                 "status": 9, "url": 42, "message": None},
                {"type": "backend", "state": {"s": 1}}):
        isl = B.map_event(bad)         # never raises
        if isl is not None:
            assert isl["icon"] in B.ALLOWED_ICONS, isl
            assert isinstance(isl["title"], str)
    # icon traversal / unknown -> category fallback, never a path
    isl = B.map_event({"type": "island", "category": "web", "title": "t",
                       "state": "running", "icon": "../../../etc/passwd"})
    assert isl["icon"] == "globe"
    isl = B.map_event({"type": "island", "category": "file", "title": "t",
                       "state": "done", "icon": "folder"})
    assert isl["icon"] == "folder"
    # tick: bad lines interleaved do not swallow later good lines
    b = make_bridge()
    rows = [b"garbage{", b"[1,2]",
            json.dumps({"type": "island", "category": "file",
                        "title": "Folder created", "state": "running",
                        "call_id": f"m{i}"}).encode(),
            b"42",
            json.dumps({"type": "island", "category": "app",
                        "title": "Opening VLC", "state": "running",
                        "call_id": f"m2-{i}"}).encode()]
    BC.EVENTS.parent.mkdir(parents=True, exist_ok=True)
    BC.EVENTS.write_bytes(b"\n".join(rows) + b"\n")
    b._events_pos = 0
    b._events_ino = BC.EVENTS.stat().st_ino
    b._tick()
    titles = [b._current["title"]] + [q["title"] for q in b._queue]
    assert "Folder created" in titles and "Opening VLC" in titles, titles


def area_confirm_unique(i):
    b = make_bridge()
    RUN_CALLS.clear()
    b.requestSystemConfirm("shutdown")
    first = dict(b._current)
    b.requestSystemConfirm("restart")       # must NOT mutate shutdown
    assert b._current["detail"] == "Shutdown the system now?"
    assert b._current["call_id"] == first["call_id"]
    assert len(b._queue) == 1
    assert b._queue[0]["detail"] == "Restart the system now?"
    assert b._queue[0]["call_id"] != first["call_id"]
    b.answerConfirm(False)                  # cancel shutdown only
    assert not any(c[:1] == ["systemctl"] for c in RUN_CALLS)
    assert b._current["detail"] == "Restart the system now?"
    b.answerConfirm(True)                   # confirm restart only
    assert ["systemctl", "reboot"] in RUN_CALLS
    assert ["systemctl", "poweroff"] not in RUN_CALLS
    # reverse order too
    RUN_CALLS.clear()
    b._expire_current()
    b.requestSystemConfirm("restart")
    b.requestSystemConfirm("shutdown")
    assert b._current["detail"] == "Restart the system now?"
    b.answerConfirm(True)
    assert ["systemctl", "reboot"] in RUN_CALLS
    assert ["systemctl", "poweroff"] not in RUN_CALLS


def area_answer_write_failure(i):
    b = make_bridge()
    b._clear_session_flag()
    real_append = B.append_private_line
    B.append_private_line = lambda path, line: False
    try:
        b._push(B.island("permission", "Permission needed", "delete x?",
                         "running", kind="permission",
                         call_id=f"wf-{i}", approval_hash="a" * 64))
        b.answerPermission("session")
        # error shown, ask retained behind it, grant rolled back
        assert b._current["state"] == "error", b._current
        assert b._queue and b._queue[0]["kind"] == "permission"
        assert not B.SESSION_FLAG.exists()
        b._expire_current()                 # ask returns
        assert b._current["kind"] == "permission"
        # confirm failure: fn kept, nothing runs
        b2 = make_bridge()
        RUN_CALLS.clear()
        b2.requestSystemConfirm("shutdown")
        b2.answerConfirm(True)
        assert b2._current["state"] == "error"
        assert not any(c[:1] == ["systemctl"] for c in RUN_CALLS)
        b2._expire_current()
        assert b2._current["kind"] == "confirm"
    finally:
        B.append_private_line = real_append
    # full + write failure must NOT persist a silent full grant
    b3 = make_bridge()
    B.append_private_line = lambda path, line: False
    try:
        b3._push(B.island("permission", "Permission needed", "delete?",
                          "running", kind="permission",
                          call_id=f"wf-full-{i}", approval_hash="b" * 64))
        b3.answerPermission("full")
        assert b3._perms.calls == [] and b3._perms.mode == "once"
        assert b3._current["state"] == "error"
    finally:
        B.append_private_line = real_append
    # backend resolved island (kind=event, same call_id) updates the
    # waiting permission island in place instead of queueing behind it
    b4 = make_bridge()
    b4._on_event({"type": "island", "category": "permission",
                  "title": "Permission needed", "detail": "delete?",
                  "state": "waiting", "call_id": f"res-{i}",
                  "approval_hash": "c" * 64})
    assert b4._current["kind"] == "permission"
    b4._on_event({"type": "island", "category": "permission",
                  "title": "Permission granted", "state": "done",
                  "call_id": f"res-{i}", "approval_hash": "c" * 64})
    assert b4._current["kind"] == "event"
    assert b4._current["state"] == "done" and not b4._queue
    # retry after fix succeeds and expires; answers file is 0600
    b.answerPermission("once")
    assert not b.islandExpanded
    assert stat.S_IMODE(B.ANSWERS.stat().st_mode) == 0o600
    b2.answerConfirm(False)
    assert not b2.islandExpanded


def area_preview_guards(i):
    b = make_bridge(preview=True)
    b.seed_preview("permission")
    RUN_CALLS.clear()
    answers_before = B.ANSWERS.read_bytes() if B.ANSWERS.exists() else b""
    flag_before = B.SESSION_FLAG.exists()
    for call in (b.toggleBackend, b.restartBackend, b.toggleMic,
                 lambda: b.setPermission("full"),
                 lambda: b.answerPermission("full"),
                 lambda: b.requestSystemConfirm("shutdown"),
                 lambda: b.answerConfirm(True), b.dismissIsland,
                 lambda: b.setReducedMotion(True),
                 lambda: b.setAutostart(True), b.openLogs, b.shutdown):
        call()
    assert b.controller.calls == [] and b._perms.calls == []
    assert RUN_CALLS == [], RUN_CALLS
    assert (B.ANSWERS.read_bytes() if B.ANSWERS.exists() else b"") \
        == answers_before
    assert B.SESSION_FLAG.exists() == flag_before
    assert b.island["kind"] == "permission"   # still seeded, unanswered
    assert not Path(os.path.expanduser(
        "~/.config/autostart/grim.desktop")).exists()


def area_session_and_shutdown(i):
    b = make_bridge()
    b._write_session_flag()
    assert B.SESSION_FLAG.exists()
    b._on_backend_state(True, False)        # start transition clears
    assert not B.SESSION_FLAG.exists()
    b._write_session_flag()                 # grant while running
    b._on_backend_state(True, False)        # duplicate callback: kept
    assert B.SESSION_FLAG.exists()
    b._on_backend_state(False, False)       # stop transition clears
    assert not B.SESSION_FLAG.exists()
    b._write_session_flag()
    b.toggleBackend()                       # start clears too
    assert not B.SESSION_FLAG.exists()
    assert b.controller.calls == ["start"]
    # shutdown: stops backend once, idempotent, clears session
    b.controller.running = True
    b._write_session_flag()
    b.shutdown()
    b.shutdown()
    assert b.controller.calls.count("stop") == 1
    assert not B.SESSION_FLAG.exists()


def _sleep_cmd(seconds=30):
    return [sys.executable, "-c",
            f"import time; print('ready', flush=True); time.sleep({seconds})"]


def area_controller_lifecycle(i):
    states, logs = [], []
    c = BC.BackendController(
        cmd=_sleep_cmd(), on_log=logs.append,
        on_state=lambda r, crashed: states.append((r, crashed)))
    assert c.start().startswith("started")
    assert c.start() == "already running"   # no duplicate
    assert c.running
    # stale-reader generation: stop then immediately start a new proc;
    # the old reader exiting must not clobber the new backend state
    old_proc = c.proc
    assert c.stop(timeout=3) == "stopped"
    assert old_proc.poll() is not None
    assert c.start().startswith("started")
    time.sleep(0.3)
    assert c.running, "stale reader killed new backend state"
    assert c.restart().startswith("started")
    assert c.running
    assert c.stop(timeout=3) == "stopped"
    assert not c.running
    assert (True, False) in states and states[-1] == (False, False)
    # Popen exception handled, reported crashed, no raise
    bad = BC.BackendController(
        cmd=["/nonexistent/grim-python-xyz"],
        on_state=lambda r, crashed: states.append((r, crashed)))
    assert bad.start().startswith("error:")
    assert not bad.running and states[-1] == (False, True)
    # raising on_log cannot kill the reader / on_state
    def boom(_line):
        raise RuntimeError("log sink down")
    c2 = BC.BackendController(
        cmd=[sys.executable, "-c", "print('hello', flush=True)"],
        on_log=boom, on_state=lambda r, crashed: states.append((r, crashed)))
    c2.start()
    deadline = time.time() + 5
    while c2.running and time.time() < deadline:
        time.sleep(0.05)
    time.sleep(0.2)
    assert states[-1] == (False, False), states
    # stop timeout robust: SIGTERM-ignoring proc escalates to SIGKILL
    stubborn = BC.BackendController(cmd=[sys.executable, "-c",
        "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN);"
        "print('ready', flush=True); time.sleep(30)"])
    stubborn.start()
    time.sleep(0.4)
    t0 = time.time()
    assert stubborn.stop(timeout=0.5) == "stopped"
    assert time.time() - t0 < 8 and not stubborn.running


def area_controller_fallback_rotation(i):
    # console unknown-command -> one dev fallback, no duplicate
    root = _TMP / f"fallback-{i}"
    root.mkdir(exist_ok=True)
    (root / "agent.py").write_text(
        "import sys, time\n"
        "if sys.argv[1] == 'console':\n"
        "    print('Error: No such command: console', flush=True)\n"
        "    sys.exit(2)\n"
        "print('dev ready', flush=True)\n"
        "time.sleep(30)\n")
    c = BC.BackendController(root=root)
    c.start()
    deadline = time.time() + 8
    while time.time() < deadline and not (c.mode == "dev" and c.running):
        time.sleep(0.05)
    assert c.mode == "dev" and c.running, (c.mode, c.running)
    proc = c.proc
    assert c.stop(timeout=3) == "stopped"
    assert proc.poll() is not None
    # session flag cleared on controller start and stop
    BC.SESSION_FLAG.parent.mkdir(parents=True, exist_ok=True)
    BC.SESSION_FLAG.write_text('{"session_allow": true}')
    c2 = BC.BackendController(cmd=_sleep_cmd())
    c2.start()
    assert not BC.SESSION_FLAG.exists()
    BC.SESSION_FLAG.write_text('{"session_allow": true}')
    c2.stop(timeout=3)
    assert not BC.SESSION_FLAG.exists()
    # rotation: oversized events -> .1, fresh file 0600
    BC.EVENTS.write_bytes(b"x" * 5000)
    os.chmod(BC.EVENTS, 0o644)
    assert BC.rotate_events(max_bytes=1000) is True
    assert BC.EVENTS.with_suffix(".jsonl.1").exists()
    assert BC.EVENTS.stat().st_size == 0
    assert stat.S_IMODE(BC.EVENTS.stat().st_mode) == 0o600
    assert BC.rotate_events(max_bytes=1000) is False   # small: no-op


def area_argv_launcher(i):
    assert parse_args([])["preview"] is None
    assert parse_args(["--preview", "idle"])["preview"] == "idle"
    assert parse_args(["--preview=error"])["preview"] == "error"
    assert parse_args(["--screenshot", "x.png",
                       "--autostart-backend"])["screenshot"] == "x.png"
    for bad in (["--preview"], ["--screenshot"], ["--preview", "--x"],
                ["--screenshot="], ["--bogus"], ["--preview", "nope"],
                ["positional"]):
        try:
            parse_args(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"parse_args accepted {bad}")
    # launcher in an isolated copy
    pkg = _TMP / f"launcher-{i}"
    pkg.mkdir(exist_ok=True)
    shutil.copy(ROOT / "run-grim.sh", pkg / "run-grim.sh")
    shutil.copy(ROOT / ".env.example", pkg / ".env.example")

    def run(*args):
        return subprocess.run(["bash", str(pkg / "run-grim.sh"), *args],
                              capture_output=True, text=True, timeout=30)
    r = run("--bogus")
    assert r.returncode == 2 and "unknown flag" in r.stderr, r
    r = run("--preview")
    assert r.returncode == 2 and "needs a value" in r.stderr, r
    r = run("--screenshot")
    assert r.returncode == 2, r
    env = pkg / ".env"
    if env.exists():
        env.unlink()
    r = run()                               # first run creates .env
    assert r.returncode == 0 and env.exists(), r
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    env.write_text("LIVEKIT_URL=wss://example.livekit.cloud\n"
                   "LIVEKIT_API_KEY=your-api-key\n"
                   "LIVEKIT_API_SECRET=\n"
                   "GOOGLE_API_KEY=placeholder\n")
    os.chmod(env, 0o644)
    r = run()
    assert r.returncode == 1, r
    for key in ("LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "GOOGLE_API_KEY"):
        assert key in r.stdout, r.stdout
    assert stat.S_IMODE(env.stat().st_mode) == 0o600   # tightened
    env.write_text("LIVEKIT_URL=wss://example.livekit.cloud\n"
                   "LIVEKIT_API_KEY=APIrealkey123\n"
                   "LIVEKIT_API_SECRET=realsecretvalue456\n"
                   "GOOGLE_API_KEY=AIzaRealKey789\n")
    r = run()                               # valid .env -> next gate
    assert ".env incomplete" not in r.stdout, r.stdout
    assert ".venv missing" in r.stdout, r.stdout
    script = (ROOT / "run-grim.sh").read_text()
    for needle in ("install -m 600", "pactl", "playerctl",
                   "at-spi2-core", "pulseaudio-utils", "python3-pyatspi"):
        assert needle in script, needle


def area_source_contracts(i):
    main = (ROOT / "frontend/main.py").read_text()
    assert "aboutToQuit.connect(bridge.shutdown)" in main
    assert "QLockFile" in main               # no duplicate frontend
    qml = (ROOT / "frontend/qml/Main.qml").read_text()
    assert "function iconSource" in qml and "allowedIcons" in qml
    assert "Image.Error" in qml              # QML fallback on bad icon
    for icon in B.ALLOWED_ICONS:             # allowlist == real files
        assert (ROOT / f"frontend/assets/icons/{icon}.svg").exists(), icon
    bridge = (ROOT / "frontend/bridge.py").read_text()
    assert bridge.count("if self._preview:") >= 10   # mutating guards


AREAS = {
    "redaction": area_redaction,
    "malformed": area_malformed,
    "confirm_unique": area_confirm_unique,
    "answer_write_failure": area_answer_write_failure,
    "preview_guards": area_preview_guards,
    "session_shutdown": area_session_and_shutdown,
    "controller_lifecycle": area_controller_lifecycle,
    "controller_fallback_rotation": area_controller_fallback_rotation,
    "argv_launcher": area_argv_launcher,
    "source_contracts": area_source_contracts,
}


def main():
    wanted = sys.argv[1:] or list(AREAS)
    total = passed = 0
    for name in wanted:
        ok = 0
        for i in range(3):                   # 3 loops per area
            total += 1
            try:
                AREAS[name](i)
                ok += 1
                passed += 1
            except Exception as e:
                import traceback
                traceback.print_exc()
                print(f"  FAIL {name}[{i}]: {type(e).__name__}: {e}")
        print(f"{name}: {ok}/3 loops passed")
    print(f"TOTAL: {passed}/{total} loops passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
