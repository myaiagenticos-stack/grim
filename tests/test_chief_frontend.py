#!/usr/bin/env python3
"""GRIM CHIEF FIX G frontend tests 💀 standalone, deterministic.

Covers: permission exact detail, 110s expiry state, show/activate
signal, backend stopping/no-duplicate/generation callback, queue
call_id backend/research dedupe, cap never drops permission, mode
from files only, setPermission error check, mic rc, stop/confirm/
logs false-success rc, drag + clamp, autostart quoted+flag,
QT_ACCESSIBILITY not disabled, Esc deny, answers rotation.
PySide6 is stubbed when absent (bridge needs QObject/Signal/Property/
Slot/QTimer/QRunnable/QThread/QThreadPool only). HOME -> temp first.
"""
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_TMP = Path(tempfile.mkdtemp(prefix="grim-chief-frontend-"))
_HOME = _TMP / "home"
_HOME.mkdir(parents=True)
os.environ.update(HOME=str(_HOME),
                  XDG_CONFIG_HOME=str(_HOME / ".config"),
                  XDG_DATA_HOME=str(_HOME / ".local" / "share"),
                  QT_QPA_PLATFORM="offscreen")
sys.path.insert(0, str(ROOT))

try:
    # Real PySide6 only: a stub left in sys.modules by an earlier
    # test module (discover imports all modules first) has no
    # QtWidgets and must fall through to the stub below, not crash
    # the loader.
    from PySide6.QtWidgets import QApplication  # noqa: F401
    HAVE_PYSIDE = True
except Exception:
    HAVE_PYSIDE = False
    import types

    class _BoundSignal:
        def __init__(self):
            self._slots = []
        def connect(self, fn):
            self._slots.append(fn)
        def emit(self, *args):
            for fn in list(self._slots):
                fn(*args)

    class Signal:
        def __init__(self, *a):
            self._name = None
        def __set_name__(self, owner, name):
            self._name = name
        def __get__(self, obj, objtype=None):
            if obj is None:
                return self
            key = f"_sig_{self._name}"
            if key not in obj.__dict__:
                obj.__dict__[key] = _BoundSignal()
            return obj.__dict__[key]

    class Property:
        def __init__(self, _type, fget, notify=None):
            self.fget = fget
        def __get__(self, obj, objtype=None):
            return self if obj is None else self.fget(obj)

    def Slot(*a, **k):
        return lambda fn: fn

    class QObject:
        def __init__(self, parent=None):
            self._parent = parent
        def thread(self):
            return threading.current_thread()
        def deleteLater(self):
            pass

    class QThread:
        @staticmethod
        def currentThread():
            return threading.current_thread()

    class QTimer(QObject):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.timeout = _BoundSignal()
            self._active, self._interval, self._single = False, 0, False
        def setSingleShot(self, v):
            self._single = bool(v)
        def start(self, ms=None):
            if ms is not None:
                self._interval = ms
            self._active = True
        def stop(self):
            self._active = False
        def isActive(self):
            return self._active
        def interval(self):
            return self._interval

    class QRunnable:
        pass

    class _Pool:
        def start(self, job):
            job.run()          # synchronous: deterministic tests
    class QThreadPool:
        _inst = _Pool()
        @staticmethod
        def globalInstance():
            return QThreadPool._inst

    qtcore = types.ModuleType("PySide6.QtCore")
    for _n, _v in dict(QObject=QObject, Property=Property, Signal=Signal,
                       Slot=Slot, QTimer=QTimer, QRunnable=QRunnable,
                       QThread=QThread, QThreadPool=QThreadPool).items():
        setattr(qtcore, _n, _v)
    pyside = types.ModuleType("PySide6")
    pyside.QtCore = qtcore
    sys.modules["PySide6"] = pyside
    sys.modules["PySide6.QtCore"] = qtcore

if HAVE_PYSIDE:
    _app = QApplication.instance() or QApplication(sys.argv)

import frontend.bridge as B                       # noqa: E402
import frontend.backend_controller as BC           # noqa: E402
from frontend.main import clamp_position, parse_args  # noqa: E402

REAL_RUN = B._run
RUN_CALLS = []
RUN_RESULT = {"value": ""}
def fake_run(cmd, timeout=10):
    RUN_CALLS.append(list(cmd))
    if cmd[:2] == ["pactl", "get-source-mute"]:
        return RUN_RESULT.get("mic_read", "Mute: no")
    return RUN_RESULT["value"]
B._run = fake_run

class FakePerms:
    def __init__(self):
        self.mode, self.calls, self.fail = "once", [], False
    def set_mode(self, m):
        self.calls.append(m)
        if self.fail:
            return "ERROR: could not change permission mode: denied"
        self.mode = m
        return f"permission mode: {m.upper()}"
    def status(self):
        return self.mode.upper()

class FakeController:
    def __init__(self):
        self.running, self.stopping, self.calls = False, False, []
        self.stop_result, self.start_result = "stopped", "started (console)"
    def start(self):
        self.calls.append("start")
        if self.start_result.startswith("started"):
            self.running = True
        return self.start_result
    def stop(self, timeout=8):
        self.calls.append("stop")
        if self.stop_result == "stopped":
            self.running = False
        return self.stop_result
    def restart(self):
        self.calls.append("restart")
        return "started (console)"

def make_bridge():
    b = B.GrimBridge()
    b._perms = FakePerms()
    b.controller = FakeController()
    b._timer.stop()
    return b

def reset_files():
    for p in (B.SESSION_FLAG, B.PERMISSIONS_FILE, B.AUTOSTART_FILE):
        try:
            p.unlink()
        except OSError:
            pass

CHECKS = 0
def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg

# ---- exact detail -------------------------------------------------------
def test_exact_detail():
    long_detail = ("Delete  ~/Downloads/" + "very-long-name-" * 20 +
                   ".zip\nsecond line  kept   verbatim token=supersecret")
    isl = B.island("permission", "Permission needed", long_detail,
                   "running", kind="permission", call_id="x1",
                   approval_hash="a" * 64)
    check(len(isl["detail"]) > 170, "permission detail not truncated")
    check("  " in isl["detail"] and "\n" in isl["detail"],
          "permission detail whitespace exact")
    check("supersecret" not in isl["detail"], "secret still redacted")
    ev = B.map_event({"type": "island", "category": "permission",
                      "title": "Permission needed", "detail": long_detail,
                      "state": "waiting", "call_id": "x2",
                      "approval_hash": "b" * 64})
    check(ev["detail"] == isl["detail"], "map_event passes exact detail")
    b = make_bridge(); reset_files()
    b._push(ev)
    b.answerPermission("once")
    rows = [json.loads(x) for x in B.ANSWERS.read_text().splitlines() if x]
    check(rows[-1]["detail"] == isl["detail"],
          "answer file carries exact detail")

# ---- 110s expiry + signal + Esc -----------------------------------------
def test_expiry_signal_esc():
    check(B.PERMISSION_EXPIRY_MS == 110_000, "expiry is 110s")
    b = make_bridge(); reset_files()
    seen = []
    b.permissionRequested.connect(lambda: seen.append(1))
    b._push(B.island("permission", "Permission needed", "delete?",
                     "running", kind="permission", call_id="e1",
                     approval_hash="c" * 64))
    check(seen == [1], "permissionRequested emitted on show")
    before = B.ANSWERS.read_bytes() if B.ANSWERS.exists() else b""
    b._current["_seen_at"] -= 111          # age past 110s
    b._check_ask_expiry()
    check(b._current["title"] == "Permission expired"
          and b._current["state"] == "error", "expired state shown")
    check((B.ANSWERS.read_bytes() if B.ANSWERS.exists() else b"") == before,
          "expiry writes no answer")
    # answer attempt after expiry also refuses
    b._push(B.island("permission", "Permission needed", "delete2?",
                     "running", kind="permission", call_id="e2",
                     approval_hash="d" * 64))
    b._current["_seen_at"] -= 200
    b.answerPermission("once")
    check(b._current["title"] == "Permission expired",
          "late answer expires instead of approving")
    # queued ask ages out too; confirm fn dropped
    b2 = make_bridge()
    b2.requestSystemConfirm("shutdown")
    b2.requestSystemConfirm("restart")
    check(len(b2._queue) == 1 and len(b2._confirm_fns) == 2, "confirms queued")
    b2._queue[0]["_seen_at"] -= 111
    b2._check_ask_expiry()
    check(b2._queue == [] and len(b2._confirm_fns) == 1,
          "queued expired confirm dropped with its fn")
    # Esc path = dismissIsland denies permission / cancels confirm
    b2.dismissIsland()
    check(not b2.islandExpanded, "Esc/dismiss cancels confirm")
    qml = (ROOT / "frontend/qml/Main.qml").read_text()
    check('sequence: "Escape"' in qml and "dismissIsland()" in qml,
          "QML Esc deny wired")
    main = (ROOT / "frontend/main.py").read_text()
    check("permissionRequested.connect" in main
          and "requestActivate()" in main and "win.raise_()" in main,
          "main shows/raises/activates on permission")

# ---- queue dedupe + cap ---------------------------------------------------
def test_queue_dedupe_cap():
    b = make_bridge()
    b._push(B.island("app", "Starting Grim…", "", "running",
                     icon="power", call_id="__backend__"))
    b._on_event({"type": "backend", "state": "listening", "generation": 1})
    check(b._current["title"] == "Grim started" and not b._queue,
          "backend dedupes by call_id in place")
    b._expire_current()
    b._on_event({"type": "research", "status": "searching", "done": 1,
                 "total": 4, "message": "q"})
    b._on_event({"type": "research", "status": "ok", "done": 4,
                 "total": 4, "message": "done"})
    check(b._current["call_id"] == "__research__" and not b._queue
          and b._current["state"] == "done", "research dedupes in place")
    # tool running -> permission ask same call_id supersedes, resolved closes
    b._expire_current()
    b._on_event({"type": "tool", "tool": "delete_file", "args": "path=/tmp/x",
                 "status": "running", "call_id": "t1"})
    b._on_event({"type": "island", "category": "permission",
                 "title": "Permission needed", "detail": "delete /tmp/x?",
                 "state": "waiting", "call_id": "t1",
                 "approval_hash": "e" * 64})
    check(b._current["kind"] == "permission" and not b._queue,
          "ask supersedes same-call tool island")
    b._on_event({"type": "island", "category": "permission",
                 "title": "Permission granted", "detail": "",
                 "state": "done", "call_id": "t1",
                 "approval_hash": "e" * 64})
    check(b._current["kind"] == "event" and b._current["state"] == "done",
          "resolved island closes the ask in place")
    # cap never drops permission
    b._expire_current()
    for n in range(9):
        b._push(B.island("permission", "Permission needed", f"act {n}?",
                         "running", kind="permission", call_id=f"p{n}",
                         approval_hash=f"{n:064d}"))
    asks = [b._current] + b._queue
    check(len(asks) == 9 and all(a["kind"] == "permission" for a in asks),
          f"cap kept all 9 asks, got {len(asks)}")
    for n in range(5):      # non-asks flood: dropped, asks survive
        b._push(B.island("file", f"F{n}", "", "done", call_id=f"f{n}"))
    asks = [a for a in [b._current] + b._queue if a["kind"] == "permission"]
    check(len(asks) == 9, "flood never drops a permission ask")

# ---- mode from files only + setPermission error ----------------------------
def test_mode_files_and_error():
    b = make_bridge(); reset_files()
    b._perms.mode = "full"               # RAM says full...
    check(b.permissionMode == "once", "mode ignores RAM, files only")
    B.PERMISSIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    B.PERMISSIONS_FILE.write_text(json.dumps({"full_access": True}))
    os.chmod(B.PERMISSIONS_FILE, 0o600)
    check(b.permissionMode == "full", "full from permissions.json")
    reset_files()
    b._write_session_flag()
    check(b.permissionMode == "session", "session from flag file")
    # setPermission success syncs files; error changes nothing
    b.setPermission("full")
    check(b.permissionMode == "full" and not B.SESSION_FLAG.exists(),
          "setPermission full syncs files")
    b._perms.fail = True
    b.setPermission("once")
    check(b._current["state"] == "error", "set_mode ERROR -> error island")
    check(b.permissionMode == "full", "failed set_mode leaves mode untouched")
    b._perms.fail = False
    b.setPermission("session")
    check(b.permissionMode == "session" and B.SESSION_FLAG.exists()
          and not B.PERMISSIONS_FILE.exists(),
          "setPermission session downgrades full file + writes flag")
    reset_files()

# ---- mic / stop / confirm / logs rc ---------------------------------------
def test_rc_false_success():
    check(REAL_RUN([sys.executable, "-c", "import sys; sys.exit(3)"])
          .startswith("ERROR"), "_run surfaces nonzero rc")
    b = make_bridge(); reset_files()
    RUN_RESULT["value"] = "ERROR: pactl exited 1: Connection refused"
    b.toggleMic()
    check(b._current["state"] == "error"
          and "failed" in b._current["title"], "mic rc failure shown")
    RUN_RESULT["value"] = ""
    RUN_RESULT["mic_read"] = "ERROR: pactl exited 1"
    b.toggleMic()
    check(b._current["state"] == "error", "mic readback rc failure shown")
    RUN_RESULT.pop("mic_read")
    # stop timeout is not "Grim stopped"
    b.controller.running = True
    b.controller.stop_result = "stop timeout"
    b.toggleBackend()
    check(b._current["state"] == "error"
          and b._current["title"] != "Grim stopped",
          "stop timeout -> error, no false success")
    b.controller.stop_result = "stopped"
    b.controller.running = True
    b.toggleBackend()
    check(b._current["title"] == "Grim stopped", "real stop succeeds")
    # start refused while stopping: no duplicate start call
    b.controller.stopping = True
    b.controller.running = True
    calls_before = list(b.controller.calls)
    b.toggleBackend()
    check(b.controller.calls == calls_before and b.state == "stopping",
          "toggle during stopping starts nothing")
    b.controller.stopping = False
    # confirm systemctl rc failure -> Failed
    RUN_RESULT["value"] = "ERROR: systemctl exited 1: denied"
    b.requestSystemConfirm("shutdown")
    b.answerConfirm(True)
    check(b._current["title"] == "Failed"
          and b._current["state"] == "error", "confirm rc failure shown")
    RUN_RESULT["value"] = ""
    # logs: xdg-open failure and write failure both error
    RUN_RESULT["value"] = "ERROR: xdg-open exited 3"
    b.openLogs()
    check(b._current["state"] == "error", "logs open rc failure shown")
    RUN_RESULT["value"] = ""
    log = B.EVENTS.parent / "frontend.log"
    if log.is_file():
        log.unlink()
    log.mkdir(exist_ok=True)
    try:
        b.openLogs()
        check(b._current["state"] == "error", "logs write failure shown")
    finally:
        log.rmdir()

# ---- backend controller stopping/generation --------------------------------
def test_controller_stopping_generation():
    states = []
    c = BC.BackendController(
        cmd=[sys.executable, "-c", "import time; time.sleep(30)"],
        on_state=lambda r, crashed, gen: states.append((r, crashed, gen)))
    check(c.start().startswith("started"), "controller starts")
    gen1 = c.generation
    real_terminate = BC.BackendController._terminate
    BC.BackendController._terminate = staticmethod(
        lambda proc, timeout: (time.sleep(0.6), real_terminate(proc, timeout)))
    try:
        t = threading.Thread(target=lambda: c.stop(timeout=3))
        t.start()
        deadline = time.time() + 3
        while not c.stopping and time.time() < deadline:
            time.sleep(0.01)
        check(c.stopping, "stopping state visible during stop")
        check(c.start() == "stopping", "start refused while stopping")
        check(c.restart().startswith("error"),
              "restart refused while stopping")
        t.join(timeout=5)
    finally:
        BC.BackendController._terminate = real_terminate
    check(not c.running and not c.stopping, "stop completed cleanly")
    check(states and states[0] == (True, False, gen1)
          and states[-1][0] is False and states[-1][2] > gen1,
          f"generation callbacks monotonic: {states}")
    # legacy 2-arg callback still works
    states2 = []
    c2 = BC.BackendController(
        cmd=[sys.executable, "-c", "pass"],
        on_state=lambda r, crashed: states2.append((r, crashed)))
    c2.start()
    deadline = time.time() + 5
    while c2.running and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.2)
    check(states2[-1] == (False, False), "2-arg on_state compat")
    # bridge drops stale generation callbacks/events
    b = make_bridge()
    b._on_backend_state(True, False, 5)
    b._on_backend_state(False, False, 3)
    check(b.backendRunning, "stale generation callback ignored")
    b._on_event({"type": "backend", "state": "off", "generation": 9})
    title = b._current["title"]
    b._on_event({"type": "backend", "state": "listening", "generation": 4})
    check(b._current["title"] == title, "stale backend event ignored")

# ---- drag/clamp/autostart/accessibility/rotation ---------------------------
def test_drag_clamp_autostart_misc():
    check(clamp_position(-500, -500, 420, 64, (0, 0, 1920, 1080)) == (0, 0),
          "clamp top-left")
    check(clamp_position(5000, 5000, 420, 64, (0, 0, 1920, 1080))
          == (1500, 1016), "clamp bottom-right")
    check(clamp_position(100, 100, 420, 64, (1920, 0, 1280, 800))
          == (1920, 100), "clamp into second monitor geometry")
    check(clamp_position(50, 50, 4000, 2000, (0, 0, 1920, 1080)) == (0, 0),
          "oversized window pins to origin")
    qml = (ROOT / "frontend/qml/Main.qml").read_text()
    theme = (ROOT / "frontend/qml/Theme.qml").read_text()
    check("startSystemMove()" in qml and "dragThreshold" in theme,
          "QML drag wired with Theme token")
    check("islandDetailLinesPermission" in theme
          and "WrapAnywhere" in qml, "exact detail lines token")
    main = (ROOT / "frontend/main.py").read_text()
    check('QT_ACCESSIBILITY", "0"' not in main
          and "QT_ACCESSIBILITY=0" not in main.replace(
              "no QT_ACCESSIBILITY=0", ""),
          "QT_ACCESSIBILITY disable removed")
    check("clamp_position" in main, "main clamps position")
    # autostart quoted + flag
    b = make_bridge(); reset_files()
    check(B.GrimBridge._desktop_exec("/home/a b/grim/run-grim.sh")
          == '"/home/a b/grim/run-grim.sh"', "Exec path quoted")
    check(B.GrimBridge._desktop_exec('/x/"y$z`/run.sh')
          == '"/x/\\"y\\$z\\`/run.sh"', "Exec escapes spec chars")
    b.setAutostart(True)
    text = B.AUTOSTART_FILE.read_text()
    check('Exec="' in text and "--autostart-backend" in text
          and "X-GNOME-Autostart-enabled=true" in text,
          f"autostart quoted+flag: {text!r}")
    check(b.autostart, "autostart property true")
    B.AUTOSTART_FILE.write_text(text.replace("=true", "=false"))
    check(not b.autostart, "disabled autostart flag honoured")
    b.setAutostart(False)
    check(not B.AUTOSTART_FILE.exists() and not b.autostart,
          "autostart removed")
    # answers rotation
    B.ANSWERS.parent.mkdir(parents=True, exist_ok=True)
    B.ANSWERS.write_bytes(b"x" * (B.ANSWERS_MAX_BYTES + 10))
    check(b._write_answer({"call_id": "r1", "answer": "once",
                           "approval_hash": "f" * 64, "detail": "d"}),
          "answer written after rotation")
    check(B.ANSWERS.with_suffix(".jsonl.1").exists()
          and B.ANSWERS.stat().st_size < 1000, "answers rotated to .1")
    check(json.loads(B.ANSWERS.read_text().splitlines()[-1])["call_id"]
          == "r1", "fresh answers file holds new answer")
    check(parse_args(["--autostart-backend"])["autostart_backend"],
          "autostart flag parses")

import unittest as _unittest


class ChiefFrontendTest(_unittest.TestCase):
    """Discover wrapper: same checks as the standalone script."""

    def setUp(self):
        # Other suites restore bridge._run to the real runner;
        # these checks need the fake (RUN_RESULT) one. Left in
        # place after: later frontend suites fake _run too and
        # must never touch real pactl/systemctl.
        B._run = fake_run

    def test_exact_detail(self):
        test_exact_detail()

    def test_expiry_signal_esc(self):
        test_expiry_signal_esc()

    def test_queue_dedupe_cap(self):
        test_queue_dedupe_cap()

    def test_mode_files_and_error(self):
        test_mode_files_and_error()

    def test_rc_false_success(self):
        test_rc_false_success()

    def test_controller_stopping_generation(self):
        test_controller_stopping_generation()

    def test_drag_clamp_autostart_misc(self):
        test_drag_clamp_autostart_misc()


if __name__ == "__main__":
    for fn in (test_exact_detail, test_expiry_signal_esc,
               test_queue_dedupe_cap, test_mode_files_and_error,
               test_rc_false_success,
               test_controller_stopping_generation,
               test_drag_clamp_autostart_misc):
        fn()
        print(f"✅ {fn.__name__}")
    print(f"CHIEF FRONTEND: {CHECKS} checks passed "
          f"({'real PySide6' if HAVE_PYSIDE else 'PySide6 stub'})")
