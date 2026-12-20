#!/usr/bin/env python3
"""Island event-bus end-to-end simulation 💀

Simulates the live path without a desktop: backend emitter ->
$GRIM_EVENTS_FILE (events.jsonl) -> bridge tail (_tick) -> island
state. Covers the live root cause (voice-state rows coerced to
category "system" sat current as a running island while every tool
event queued behind them: only thinking/listening seen), shared
path resolution, rotation/truncation/recreate/partial-line tailing,
tool start/done/error with phase, and research/news headline data
cards. Runs with real PySide6 when present, else a minimal Qt stub
(the bridge logic under test is identical either way).
"""
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_TMP = Path(tempfile.mkdtemp(prefix="grim-island-bus-"))
_HOME = _TMP / "home"
_HOME.mkdir(parents=True)
_EVENTS = _TMP / "shared" / "events.jsonl"
os.environ.update(HOME=str(_HOME), GRIM_EVENTS_FILE=str(_EVENTS),
                  QT_QPA_PLATFORM="offscreen")
sys.path.insert(0, str(ROOT))


def _install_qt_stub():
    """Minimal PySide6.QtCore stub: enough for GrimBridge logic."""
    qt = types.ModuleType("PySide6.QtCore")
    pkg = types.ModuleType("PySide6")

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
        def __init__(self, _type, getter=None, notify=None):
            self.getter = getter

        def __get__(self, obj, objtype=None):
            return self.getter(obj) if obj is not None else self

    def Slot(*a, **kw):
        return lambda fn: fn

    class QObject:
        def __init__(self, parent=None):
            self._parent = parent

        def thread(self):
            return threading.current_thread()

        def deleteLater(self):
            pass

    class QTimer(QObject):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.timeout = _BoundSignal()
            self._interval = 0
            self._active = False

        def setSingleShot(self, _v):
            pass

        def start(self, ms=0):
            self._interval, self._active = ms, True

        def stop(self):
            self._active = False

        def interval(self):
            return self._interval

        def isActive(self):
            return self._active

    class QRunnable:
        pass

    class QThread:
        @staticmethod
        def currentThread():
            return threading.current_thread()

    class _Pool:
        def start(self, job):
            job.run()                 # synchronous: deterministic;
            # a dropping pool breaks later suites sharing this stub
            # (bridge toggle/confirm jobs would never execute)

    class QThreadPool:
        @staticmethod
        def globalInstance():
            return _Pool()

    qt.QObject, qt.Property, qt.Signal, qt.Slot = \
        QObject, Property, Signal, Slot
    qt.QTimer, qt.QRunnable = QTimer, QRunnable
    qt.QThread, qt.QThreadPool = QThread, QThreadPool
    pkg.QtCore = qt
    sys.modules["PySide6"] = pkg
    sys.modules["PySide6.QtCore"] = qt


try:
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication(sys.argv)
except Exception:
    _install_qt_stub()

import frontend.bridge as B                       # noqa: E402
import frontend.backend_controller as BC          # noqa: E402
from core import harness                          # noqa: E402
from core.island_events import parse_data_rows    # noqa: E402
from hands import web_intel                       # noqa: E402

_REAL_BRIDGE_RUN = B._run
_FAKE_BRIDGE_RUN = lambda cmd, timeout=10: "Mute: no"


def make_bridge():
    b = B.GrimBridge()
    b._timer.stop()
    b._backend = True
    return b


def emitter(kind, message="", state="", progress=-1, **extra):
    """Backend writer: exactly agent._island_emitter's final hop."""
    return BC.emit_event(kind, message, state=state,
                         progress=progress, **extra)


class IslandBusTest(unittest.TestCase):
    def setUp(self):
        B._run = _FAKE_BRIDGE_RUN  # never touch pactl; restored below
        _EVENTS.parent.mkdir(parents=True, exist_ok=True)
        _EVENTS.write_text("")
        self.bridge = make_bridge()
        self.bridge._events_pos = 0
        self.bridge._events_ino = _EVENTS.stat().st_ino
        self.bridge._events_path = _EVENTS
        self._old_emitter = harness.bus.emitter
        harness.bus.emitter = emitter

    def tearDown(self):
        B._run = _REAL_BRIDGE_RUN
        harness.bus.emitter = self._old_emitter
        self.bridge._timer.stop()
        self.bridge._expiry.stop()

    def tick(self):
        self.bridge._tick()
        return self.bridge

    def clear_island(self):
        self.bridge._current = None
        self.bridge._queue = []
        self.bridge._expiry.stop()

    # -- shared path resolution -------------------------------------
    def test_shared_events_path_resolution(self):
        self.assertEqual(BC.events_file(), _EVENTS)
        self.assertEqual(B.events_file(), _EVENTS)
        old = os.environ["GRIM_EVENTS_FILE"]
        old_home = os.environ.get("HOME")
        try:
            # Pin HOME: discover imports every test module first, so
            # another module's temp HOME must not leak in here.
            os.environ["HOME"] = str(_HOME)
            os.environ["GRIM_EVENTS_FILE"] = "rel/events.jsonl"
            # relative override anchors at HOME, never cwd
            self.assertEqual(BC.events_file(),
                             _HOME / "rel" / "events.jsonl")
            self.assertEqual(B.events_file(),
                             _HOME / "rel" / "events.jsonl")
            del os.environ["GRIM_EVENTS_FILE"]
            self.assertEqual(
                BC.events_file(),
                _HOME / ".local" / "share" / "grim" / "events.jsonl")
        finally:
            os.environ["GRIM_EVENTS_FILE"] = old
            if old_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = old_home
        script = (ROOT / "run-grim.sh").read_text()
        self.assertIn('export GRIM_EVENTS_FILE=', script)

    def test_backend_subprocess_inherits_events_path(self):
        logs = []
        ctl = BC.BackendController(
            cmd=[sys.executable, "-c",
                 "import os; print(os.environ['GRIM_EVENTS_FILE'])"],
            on_log=logs.append, on_state=lambda *a: None)
        ctl.start()
        for _ in range(100):
            if logs or not ctl.running:
                break
            time.sleep(0.05)
        ctl.stop()
        self.assertIn(str(_EVENTS), logs)

    # -- the live root cause -----------------------------------------
    def test_voice_state_never_blocks_tool_events(self):
        # Voice thinking: state sync only, NO island expansion.
        ev = harness.bus.emit_island("state", "Thinking",
                                     state="working",
                                     call_id="__state__")
        self.assertEqual(ev["category"], "state")   # not coerced
        self.assertEqual(ev["state"], "running")    # canonical
        self.tick()
        self.assertFalse(self.bridge.islandExpanded)
        self.assertEqual(self.bridge.syncState, "thinking")

        # Tool start: expands with its per-feature phase.
        info = harness.island_for_tool("web_research", {})
        harness.bus.emit_island(info["category"], info["title"],
                                info["detail"], state="working",
                                call_id="c1", tool="web_research",
                                presentation=info)
        self.tick()
        self.assertTrue(self.bridge.islandExpanded)
        self.assertEqual(self.bridge.island["state"], "running")
        self.assertEqual(self.bridge.toolName, "web_research")
        self.assertTrue(self.bridge.island["phase"]["feature_id"])
        self.assertEqual(self.bridge.syncState, "working")

        # Voice speaking mid-tool must NOT overwrite the tool island.
        harness.bus.emit_island("state", "Speaking", state="working",
                                call_id="__state__")
        self.tick()
        self.assertEqual(self.bridge.toolName, "web_research")
        self.assertEqual(self.bridge.island["state"], "running")
        self.assertEqual(self.bridge.queueCount, 0)
        self.assertEqual(self.bridge.syncState, "working")

        # Tool done updates the same island in place.
        harness.bus.emit_island(info["category"], info["done_title"],
                                "", state="done", progress=100,
                                call_id="c1", tool="web_research",
                                presentation=info)
        self.tick()
        self.assertEqual(self.bridge.island["state"], "done")
        self.assertEqual(self.bridge.syncState, "done")

        # Voice listening afterwards: no island resurrection.
        self.clear_island()
        harness.bus.emit_island("state", "Listening",
                                state="working", call_id="__state__")
        self.tick()
        self.assertFalse(self.bridge.islandExpanded)
        self.assertEqual(self.bridge.syncState, "listening")

    def test_legacy_voice_row_does_not_block(self):
        # Older backend shape: category coerced to "system".
        BC.emit_event("island", "Thinking", state="working",
                      category="system", title="Thinking", detail="",
                      call_id="__state__")
        self.tick()
        self.assertFalse(self.bridge.islandExpanded)
        self.assertEqual(self.bridge.syncState, "thinking")
        info = harness.island_for_tool("file_action",
                                       {"action": "mkdir"})
        harness.bus.emit_island(info["category"], info["title"], "",
                                state="working", call_id="c2",
                                tool="file_action", presentation=info)
        self.tick()
        self.assertTrue(self.bridge.islandExpanded)
        self.assertEqual(self.bridge.toolName, "file_action")

    def test_every_registry_tool_emits_start_done_error(self):
        harness.register_tool("island_echo", lambda text="": f"ok:{text}",
                              permission_action=None)
        out = harness.execute_tool("island_echo", call_id="c3",
                                   text="salam")
        self.assertEqual(out, "ok:salam")
        rows = [json.loads(ln) for ln in
                _EVENTS.read_text().splitlines() if ln.strip()]
        states = [r["state"] for r in rows if r.get("tool") ==
                  "island_echo"]
        self.assertEqual(states, ["running", "done"])
        self.assertTrue(all(r["phase"] for r in rows))
        self.tick()
        self.assertEqual(self.bridge.island["state"], "done")
        self.clear_island()
        # Unknown tool + handler error both emit error islands.
        harness.execute_tool("no_such_tool_xyz", call_id="c4")
        self.tick()
        self.assertEqual(self.bridge.island["state"], "error")
        self.clear_island()
        harness.register_tool(
            "island_boom",
            lambda: (_ for _ in ()).throw(RuntimeError("bang")),
            permission_action=None)
        harness.execute_tool("island_boom", call_id="c5")
        self.tick()
        self.assertEqual(self.bridge.island["state"], "error")
        self.assertTrue(self.bridge.island["phase"]["feature_id"])

    # -- tail robustness ----------------------------------------------
    def _write_row(self, title, call_id, **kw):
        BC.emit_event("island", title, state=kw.pop("state", "done"),
                      category="file", title=title, detail="",
                      call_id=call_id, **kw)

    def test_tail_partial_truncate_rotate_recreate(self):
        row = {"type": "island", "category": "file", "title": "Partial",
               "detail": "", "state": "done", "call_id": "p1",
               "ts": time.time()}
        line = json.dumps(row)
        with open(_EVENTS, "a") as f:
            f.write(line[:25])                    # half-written
        self.tick()
        self.assertFalse(self.bridge.islandExpanded)
        with open(_EVENTS, "a") as f:
            f.write(line[25:] + "\n")
        self.tick()
        self.assertEqual(self.bridge.island["title"], "Partial")
        self.clear_island()
        # Truncation (same inode, size shrink): re-tail from 0.
        _EVENTS.write_text(json.dumps(
            {**row, "title": "Truncated", "call_id": "p2"}) + "\n")
        self.tick()
        self.assertEqual(self.bridge.island["title"], "Truncated")
        self.clear_island()
        # Rotation (new inode): re-tail from 0.
        os.replace(_EVENTS, str(_EVENTS) + ".1")
        _EVENTS.write_text(json.dumps(
            {**row, "title": "Rotated", "call_id": "p3"}) + "\n")
        self.tick()
        self.assertEqual(self.bridge.island["title"], "Rotated")
        self.clear_island()
        # Delete + recreate.
        _EVENTS.unlink()
        self.tick()
        _EVENTS.write_text(json.dumps(
            {**row, "title": "Recreated", "call_id": "p4"}) + "\n")
        self.tick()
        self.assertEqual(self.bridge.island["title"], "Recreated")
        self.clear_island()
        # Stale replay skipped; the fresh row after it still lands.
        self._write_row("Stale", "p5", ts=time.time() - 3600)
        self._write_row("Fresh", "p6")
        self.tick()
        titles = [self.bridge.island["title"]] + \
            [q["title"] for q in self.bridge._queue]
        self.assertIn("Fresh", titles)
        self.assertNotIn("Stale", titles)

    # -- research / news data card ------------------------------------
    _NEWS = {
        "query": "latest tech news",
        "results": [
            {"status": "ok", "title": "BBC News - Home",
             "url": "https://www.bbc.com/news",
             "headlines": [
                 {"text": "Markets rally as rates hold steady",
                  "url": "https://www.bbc.com/a"},
                 {"text": "Storm makes landfall on the coast",
                  "url": "https://www.bbc.com/b"}]},
            {"status": "ok", "title": "Hacker News",
             "url": "https://news.ycombinator.com/",
             "headlines": [
                 {"text": "Rust compiler gets faster builds",
                  "url": "https://example.com/r"}]},
        ],
        "errors": [],
    }

    def test_news_headline_rows_and_card_expand(self):
        rows = web_intel.headline_rows(self._NEWS)
        self.assertEqual([r["key"] for r in rows],
                         ["Hacker News", "BBC News", "BBC News"])
        self.assertIn("Rust compiler", rows[0]["value"])
        # The spoken-summary text parses to the same headline rows
        # (tool-done auto-card path), not just site names.
        parsed = parse_data_rows(
            web_intel.summarize_for_voice(self._NEWS),
            tool="web_research")
        self.assertTrue(any("Markets rally" in r["value"]
                            for r in parsed), parsed)
        self.assertTrue(any(r["key"] == "BBC News" for r in parsed))
        # Card through the bus -> file -> bridge: rows expand.
        harness.emit_island_data("Latest headlines", rows,
                                 tool="web_research",
                                 call_id="c9:data")
        self.tick()
        self.assertEqual(self.bridge.island["kind"], "data_card")
        self.assertEqual(self.bridge.island["title"],
                         "Latest headlines")
        self.assertEqual(len(self.bridge.currentRows), 3)
        self.assertEqual(self.bridge.currentRows[0]["key"], "Hacker News")
        self.assertTrue(self.bridge.island["phase"]["feature_id"])

    def test_research_progress_binds_to_tool_call(self):
        info = harness.island_for_tool("web_research", {})
        harness.bus.emit_island(info["category"], info["title"], "",
                                state="working", call_id="c10",
                                tool="web_research", presentation=info)
        # Legacy research row + island progress, same call_id.
        BC.emit_event("research", "Reading 2/5 sites",
                      state="working", progress=40, done=2, total=5,
                      status="ok", call_id="c10")
        harness.bus.emit_island("web", "Searching the web", "bbc.com",
                                state="working", progress=40, done=2,
                                total=5, tool="web_research",
                                call_id="c10", presentation=info)
        self.tick()
        self.assertEqual(self.bridge.queueCount, 0)   # in place
        self.assertEqual(self.bridge.island["progress"], 40)
        harness.bus.emit_island(info["category"], info["done_title"],
                                "", state="done", progress=100,
                                call_id="c10", tool="web_research",
                                presentation=info)
        harness.emit_island_data(
            "Latest headlines", web_intel.headline_rows(self._NEWS),
            tool="web_research", call_id="c10:data")
        self.tick()
        self.assertEqual(self.bridge.island["kind"], "data_card")
        self.assertEqual(self.bridge.queueCount, 0)   # no stale queue


if __name__ == "__main__":
    unittest.main(verbosity=2)
