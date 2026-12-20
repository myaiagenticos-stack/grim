#!/usr/bin/env python3
"""Grim Island sync/animation upgrade tests 💀

State machine, elapsed/queue/latency/countdown/mic-level sync,
snap-to-edge, preview seeds. Loop-heavy per grim_premium_frontend
skill (10-20x). Run with the staging venv python.
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_TMP = Path(tempfile.mkdtemp(prefix="grim-island-sync-"))
_HOME = _TMP / "home"
_HOME.mkdir(parents=True)
os.environ.update(HOME=str(_HOME),
                  XDG_CONFIG_HOME=str(_HOME / ".config"),
                  XDG_DATA_HOME=str(_HOME / ".local" / "share"),
                  QT_QPA_PLATFORM="offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
sys.path.insert(0, str(ROOT))

try:
    from PySide6.QtWidgets import QApplication
except ImportError as _e:
    raise unittest.SkipTest(f"PySide6 absent (env): {_e}")
app = QApplication(sys.argv)
import frontend.bridge as B  # noqa: E402
from frontend.main import PREVIEWS, snap_position  # noqa: E402

B._run = lambda cmd, timeout=10: "Mute: no"


def make_bridge():
    b = B.GrimBridge(preview=True)
    b._timer.stop()
    b._expiry.stop()
    return b


class IslandSyncTests(unittest.TestCase):
    def test_state_transitions_loop_15x(self):
        for _ in range(15):
            b = make_bridge()
            b._backend = True
            b._on_event({"type": "island", "category": "state",
                         "title": "Listening", "state": "working",
                         "ts": time.time()})
            self.assertEqual(b.syncState, "listening")
            self.assertFalse(b.islandExpanded)  # state never queues
            b._on_event({"type": "island", "category": "state",
                         "title": "Thinking", "state": "working"})
            self.assertEqual(b.syncState, "thinking")
            b._on_event({"type": "tool", "tool": "web_research",
                         "args": "query=x", "status": "running",
                         "call_id": "c1"})
            self.assertEqual(b.syncState, "working")
            self.assertEqual(b.toolName, "web_research")
            b._on_event({"type": "tool", "tool": "web_research",
                         "args": "query=x", "status": "done",
                         "call_id": "c1", "duration_ms": 1234})
            self.assertEqual(b.syncState, "done")
            self.assertEqual(b.islandElapsedMs, 1234)
            self.assertEqual(b.elapsedText, "1.2s")
            b._on_event({"type": "island", "category": "permission",
                         "title": "Permission needed", "detail": "delete x",
                         "state": "waiting", "call_id": "p1",
                         "approval_hash": "a" * 64})
            self.assertEqual(b.syncState, "permission")
            self.assertGreater(b.permissionRemaining, 100)
            self.assertGreater(b.permissionFraction, 0.9)
            b._on_event({"type": "island", "category": "error",
                         "title": "Boom", "detail": "Fix: retry",
                         "state": "error", "call_id": "e1"})
            # error queues behind permission ask, never replaces it
            self.assertEqual(b.syncState, "permission")
            self.assertEqual(b.queueCount, 1)
            b.deleteLater()
            app.processEvents()

    def test_queue_and_latency_loop_12x(self):
        for _ in range(12):
            b = make_bridge()
            b._on_event({"type": "tool", "tool": "file_action",
                         "args": "path=~/x", "status": "running",
                         "call_id": "a", "ts": time.time() - 0.05})
            self.assertGreaterEqual(b.latencyMs, 40)
            self.assertLess(b.latencyMs, 5000)
            for i in range(3):
                b._on_event({"type": "tool", "tool": "system_action",
                             "args": "", "status": "running",
                             "call_id": f"q{i}"})
            self.assertEqual(b.queueCount, 3)
            self.assertEqual(len(b.queueTitles), 3)
            b.deleteLater()
            app.processEvents()

    def test_elapsed_running_and_countdown(self):
        b = make_bridge()
        isl = B.island("web", "Searching", "q", "running",
                       done=5, total=8, tool="web_research")
        isl["_started_at"] = time.monotonic() - 2.5
        b._show(isl)
        self.assertGreaterEqual(b.islandElapsedMs, 2400)
        self.assertTrue(b.elapsedText.endswith("s"))
        ask = B.island("permission", "Permission needed", "delete x",
                       "running", kind="permission", call_id="p",
                       approval_hash="b" * 64)
        ask["_seen_at"] = time.monotonic() - 55
        b._push(ask)
        self.assertEqual(b.syncState, "permission")
        self.assertIn(b.permissionRemaining, (54, 55, 56))
        self.assertAlmostEqual(b.permissionFraction, 0.5, delta=0.02)

    def test_mic_level_parse(self):
        parse = B.GrimBridge._parse_mic_level
        self.assertEqual(parse("Volume: front-left: 39321 / 60% / -13dB"),
                         0.6)
        self.assertEqual(parse("Volume: 150%"), 1.0)
        self.assertIsNone(parse("ERROR: pactl exited 1"))
        self.assertIsNone(parse("no percent here"))
        b = make_bridge()
        b._mic_level_done(True, "Volume: 42%")
        self.assertTrue(b.micLevelLive)
        self.assertAlmostEqual(b.micLevel, 0.42)
        b._mic_level_done(False, "boom")
        self.assertFalse(b.micLevelLive)

    def test_snap_position_loop_20x(self):
        screen = (0, 0, 1920, 1080)
        for _ in range(20):
            self.assertEqual(
                snap_position(10, 1000, 452, 96, screen), (0, 984))
            self.assertEqual(
                snap_position(730, 500, 452, 96, screen), (734, 500))
            self.assertEqual(
                snap_position(1450, 12, 452, 96, screen), (1468, 0))
            self.assertEqual(
                snap_position(500, 500, 452, 96, screen), (500, 500))

    def test_preview_seeds_all(self):
        self.assertEqual(
            set(PREVIEWS),
            {"idle", "listening", "thinking", "searching", "folder",
             "plan", "permission", "done", "error", "wifi", "cpu",
             "git", "vault", "convert", "screenshot", "bluetooth",
             "printer", "docker", "backup", "brightness", "youtube", "status",
             "autonomous"})
        expect = {"idle": "listening", "listening": "listening",
                  "thinking": "working", "searching": "working",
                  "folder": "done", "plan": "working",
                  "permission": "permission", "done": "done",
                  "error": "error", "wifi": "working", "cpu": "working",
                  "git": "working", "vault": "working",
                  "convert": "working", "screenshot": "done",
                  "bluetooth": "working", "printer": "working",
                  "docker": "working", "backup": "working",
                  "brightness": "working", "youtube": "working",
                  "status": "listening", "autonomous": "listening"}
        for name in PREVIEWS:
            b = make_bridge()
            b.seed_preview(name)
            self.assertEqual(b.syncState, expect[name], name)
            if name in ("searching", "plan"):
                self.assertGreater(b.island["progress"], 0)
                self.assertGreater(b.island["total"], 0)
            b.deleteLater()
            app.processEvents()

    def test_qml_tokens_and_no_chips(self):
        qml = (ROOT / "frontend/qml/Main.qml").read_text()
        theme = (ROOT / "frontend/qml/Theme.qml").read_text()
        for token in ("statePermission", "stateDone", "stateThinking",
                      "motionGlowPulse", "motionShimmer",
                      "motionCheckPop", "countdownRing"):
            self.assertIn(token, theme)
        for bind in ("grim.syncState", "grim.queueCount",
                     "grim.elapsedText", "grim.toolName",
                     "grim.permissionFraction", "grim.micLevel",
                     "grim.latencyMs"):
            self.assertIn(bind, qml)
        # permission buttons only inside permission event; no chip row
        self.assertIn('visible: win.kind === "permission"', qml)
        idle = qml.split("idle: orb")[1].split("event content")[0]
        for chip in ('"Vault"', '"Research"', '"Convert"', '"System"'):
            self.assertNotIn(chip, idle)


if __name__ == "__main__":
    unittest.main(verbosity=2)
