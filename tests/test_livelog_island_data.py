#!/usr/bin/env python3
"""Island data-card tests 🏝️💀 (live bug: Mirza asked Grim to SHOW
fetched data in the Dynamic Island visual animation; Grim denied the
Island exists / speech only).

Covers: emit_island_data event shape, row cap/redaction, generic
Key: value parsing (NET-04/05/06 + research shapes), auto-emit hook,
bridge untrusted-row validation + currentRows + queue + 8s shrink,
QML rows rendering, personality text. Bridge runs on real PySide6
when present, else a minimal QtCore stub (pure bridge logic only;
QML rendering itself needs Qt and is asserted from source then).
"""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_TMP = Path(tempfile.mkdtemp(prefix="grim-island-data-"))
_HOME = _TMP / "home"
_HOME.mkdir(parents=True)
os.environ.update(HOME=str(_HOME),
                  XDG_CONFIG_HOME=str(_HOME / ".config"),
                  XDG_DATA_HOME=str(_HOME / ".local" / "share"),
                  QT_QPA_PLATFORM="offscreen")
sys.path.insert(0, str(ROOT))

from core import harness, island_events as ie  # noqa: E402


def _load_bridge():
    """Real Qt if available; else stub QtCore just enough to import
    frontend.bridge and exercise its pure logic + queue. The stub
    module is removed from sys.modules afterwards so other test
    files still see PySide6 as absent (and skip) as before."""
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication(sys.argv)
        import frontend.bridge as bridge
        return bridge, True, app
    except ImportError:
        pass

    class Signal:
        def __init__(self, *a):
            self._slots = []

        def connect(self, fn):
            self._slots.append(fn)

        def emit(self, *a):
            for fn in list(self._slots):
                fn(*a)

        def __get__(self, obj, objtype=None):
            return self

    class Property:
        def __init__(self, _type, fget=None, notify=None):
            self.fget = fget

        def __get__(self, obj, objtype=None):
            return self.fget(obj) if obj is not None else self

    class _Thread:
        pass

    _main_thread = _Thread()

    class QObject:
        def __init__(self, parent=None):
            pass

        def thread(self):
            return _main_thread

    class QThread:
        @staticmethod
        def currentThread():
            return _main_thread

    class QTimer:
        def __init__(self, parent=None):
            self.timeout = Signal()
            self.interval = None
            self.active = False

        def setSingleShot(self, _v):
            pass

        def start(self, ms=None):
            self.interval, self.active = ms, True

        def stop(self):
            self.active = False

    class QRunnable:
        pass

    class QThreadPool:
        @staticmethod
        def globalInstance():
            return QThreadPool()

        def start(self, _job):
            pass

    def Slot(*_a, **_k):
        return lambda fn: fn

    qtcore = types.ModuleType("PySide6.QtCore")
    for name, obj in dict(QObject=QObject, Property=Property,
                          Signal=Signal, Slot=Slot, QTimer=QTimer,
                          QRunnable=QRunnable, QThread=QThread,
                          QThreadPool=QThreadPool).items():
        setattr(qtcore, name, obj)
    pyside = types.ModuleType("PySide6")
    pyside.QtCore = qtcore
    sys.modules["PySide6"] = pyside
    sys.modules["PySide6.QtCore"] = qtcore
    try:
        import frontend.bridge as bridge
    finally:
        del sys.modules["PySide6"], sys.modules["PySide6.QtCore"]
        sys.modules.pop("frontend.bridge", None)
    return bridge, False, None


B, HAS_QT, _APP = _load_bridge()
B._run = lambda cmd, timeout=10: "Mute: no"


class SanitizeParseTests(unittest.TestCase):
    def test_caps_rows_key_value(self):
        rows = ie.sanitize_data_rows(
            [(f"key{i}" + "x" * 40, "v" * 200) for i in range(20)])
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(len(r["key"]) <= 24 for r in rows))
        self.assertTrue(all(len(r["value"]) <= 80 for r in rows))

    def test_redacts_secrets_and_strips_control(self):
        rows = ie.sanitize_data_rows([
            ("password", "hunter2"), ("api_key", "sk-live-123"),
            ("note", "token=abc123\x00\x07 done"),
            ("IP\x01", "192.168.1.5")])
        by_key = {r["key"]: r["value"] for r in rows}
        self.assertEqual(by_key["password"], "***")
        self.assertEqual(by_key["api_key"], "***")
        self.assertNotIn("abc123", by_key["note"])
        self.assertNotIn("\x00", str(rows))
        self.assertEqual(by_key["IP"], "192.168.1.5")

    def test_parse_net04_ip(self):
        rows = ie.parse_data_rows(
            "🌐 IP addresses:\nwlan0 UP: 192.168.1.5/24 fe80::1/64\n"
            "eth0 DOWN: no address", tool="department_action")
        self.assertEqual(rows[0], {"key": "wlan0 UP",
                                   "value": "192.168.1.5/24 fe80::1/64"})
        self.assertEqual(len(rows), 2)

    def test_parse_net05_dns_single_line(self):
        rows = ie.parse_data_rows(
            "🌐 DNS servers (resolvectl): 1.1.1.1, 8.8.8.8")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["value"], "1.1.1.1, 8.8.8.8")
        self.assertLessEqual(len(rows[0]["key"]), 24)

    def test_parse_net06_routes_plain_lines(self):
        rows = ie.parse_data_rows(
            "🌐 Routes (2):\ndefault via 192.168.1.1 dev wlan0 "
            "proto dhcp\n192.168.1.0/24 dev wlan0 scope link")
        self.assertEqual(rows[0]["key"], "default")
        self.assertIn("192.168.1.1", rows[0]["value"])
        self.assertEqual(rows[1]["key"], "192.168.1.0/24")

    def test_parse_research_top_results(self):
        rows = ie.parse_data_rows(
            "Researched 8 pages, 6 readable. Top findings:\n"
            "1. Big Story Title — snippet here [https://example.com/a]\n"
            "2. Second Story — more [https://news.site/b]\n"
            "Full JSON: /home/mirza/grim-downloads/research.json",
            tool="web_research")
        self.assertEqual(rows, [{"key": "example.com",
                                 "value": "Big Story Title"},
                                {"key": "news.site",
                                 "value": "Second Story"}])

    def test_parse_prose_is_not_data(self):
        self.assertEqual(ie.parse_data_rows(
            "Some prose line here\nanother sentence follows on"), [])


class EmitTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self._old = harness.bus.emitter
        harness.bus.emitter = lambda kind, msg, state="", progress=-1, \
            **x: self.events.append((kind, msg, state, x))

    def tearDown(self):
        harness.bus.emitter = self._old

    def test_emit_island_data_event_shape(self):
        ev = harness.emit_island_data(
            "IP addresses", [("wlan0", "192.168.1.5/24")],
            dept="NET-04", call_id="c1:data")
        self.assertEqual(ev["type"], "island")
        self.assertEqual(ev["kind"], "data_card")
        self.assertEqual(ev["rows"],
                         [{"key": "wlan0", "value": "192.168.1.5/24"}])
        self.assertEqual(ev["icon"], "network")      # taxonomy
        self.assertRegex(ev["accent"], r"^#[0-9a-f]{6}$")
        self.assertEqual(ev["phase"]["feature_id"], "NET-04")
        self.assertTrue(ev["phase"]["signature"])
        kind, _msg, state, extra = self.events[-1]
        self.assertEqual((kind, state), ("island", "done"))
        # marker travels as island_kind (emitter owns `kind` param);
        # agent._island_emitter writes it as kind="data_card".
        self.assertEqual(extra["island_kind"], "data_card")
        self.assertEqual(extra["rows"], ev["rows"])

    def test_emit_empty_rows_no_event(self):
        self.assertIsNone(harness.emit_island_data("X", []))
        self.assertEqual(self.events, [])

    def test_auto_emit_net_and_research(self):
        ev = harness.maybe_emit_data_card(
            "department_action", {"dept_id": "NET-05"},
            "🌐 DNS servers (resolvectl): 1.1.1.1, 8.8.8.8", "c2")
        self.assertEqual(ev["title"], "DNS servers")
        self.assertEqual(ev["call_id"], "c2:data")
        ev = harness.maybe_emit_data_card(
            "web_research", {},
            "1. A — x [https://a.com/]\n2. B — y [https://b.com/]",
            "c3")
        self.assertEqual(ev["title"], "Research results")
        self.assertEqual(len(ev["rows"]), 2)

    def test_auto_emit_generic_and_guards(self):
        ev = harness.maybe_emit_data_card(
            "system_api", {"action": "journal_errors"},
            "Host: zorin\nKernel: 7.0.0", "c4")
        self.assertIsNotNone(ev)
        # <2 rows, wrong tool, error/confirm results: no card
        self.assertIsNone(harness.maybe_emit_data_card(
            "system_api", {}, "Host: zorin", "c5"))
        self.assertIsNone(harness.maybe_emit_data_card(
            "file_action", {}, "Key: v\nKey2: v2", "c6"))
        self.assertIsNone(harness.maybe_emit_data_card(
            "web_research", {}, "ERROR: Key: v\nKey2: v2", "c7"))
        self.assertIsNone(harness.maybe_emit_data_card(
            "department_action", {"dept_id": "NET-04"},
            "CONFIRM_REQUIRED: x", "c8"))

    def test_agent_writes_kind_data_card_row(self):
        src = (ROOT / "agent.py").read_text()
        self.assertIn('extra["kind"] = extra.pop("island_kind")', src)
        self.assertIn("harness.maybe_emit_data_card(tool,", src)


class BridgeTests(unittest.TestCase):
    def test_map_event_data_card(self):
        isl = B.map_event({
            "type": "island", "kind": "data_card", "category": "system",
            "title": "IP addresses", "state": "done", "tool":
            "department_action", "icon": "network", "accent": "#38bdf8",
            "call_id": "c1:data",
            "rows": [{"key": "wlan0", "value": "192.168.1.5/24"}]})
        self.assertEqual(isl["kind"], "data_card")
        self.assertEqual(isl["rows"],
                         [{"key": "wlan0", "value": "192.168.1.5/24"}])

    def test_bridge_validates_untrusted_rows(self):
        rows = B._data_rows(
            [{"key": "k" * 60, "value": "v" * 200}] * 20
            + [{"key": "password", "value": "hunter2"},
               {"key": "bad\x00key", "value": "ok\x07"},
               "junk", {"key": "", "value": "x"}, None])
        self.assertLessEqual(len(rows), 8)
        self.assertTrue(all(len(r["key"]) <= 24 for r in rows))
        self.assertTrue(all(len(r["value"]) <= 80 for r in rows))
        self.assertNotIn("hunter2", str(rows))
        self.assertNotIn("\x00", str(rows))
        self.assertEqual(B._data_rows("not-a-list"), [])
        # card with no valid rows degrades to a plain event
        isl = B.island("system", "X", kind="data_card", rows=[])
        self.assertEqual(isl["kind"], "event")
        self.assertEqual(isl["rows"], [])

    def test_current_rows_queue_and_8s_shrink(self):
        b = B.GrimBridge(preview=True)
        b._preview = False        # scheduling on; timers are stubbed
        card = B.map_event({
            "type": "island", "kind": "data_card", "category": "web",
            "title": "Research results", "state": "done",
            "call_id": "c9:data",
            "rows": [{"key": "a.com", "value": "Story"}]})
        b._push(card)
        self.assertEqual(b.currentRows,
                         [{"key": "a.com", "value": "Story"}])
        _iv = b._expiry.interval
        self.assertEqual(_iv() if callable(_iv) else _iv,
                         B.DATA_CARD_MS)
        self.assertEqual(B.DATA_CARD_MS, 8000)
        # a running event queues behind the card, card stays current
        b._push(B.island("system", "Working", state="running",
                         call_id="c10"))
        self.assertEqual(len(b._queue), 1)
        self.assertEqual(b._current["kind"], "data_card")
        b._expire_current()
        self.assertEqual(b.currentRows, [])
        self.assertEqual(b._current["title"], "Working")


class QmlPersonalityTests(unittest.TestCase):
    def test_qml_renders_rows(self):
        qml = (ROOT / "frontend/qml/Main.qml").read_text()
        self.assertIn("grim.currentRows", qml)
        self.assertIn('kind === "data_card"', qml)
        self.assertIn("model: win.dataRows", qml)
        self.assertIn("modelData.key", qml)
        self.assertIn("modelData.value", qml)
        self.assertIn("dataCardH", qml)               # adaptive height
        self.assertIn("Math.min(dataRows.length, 8)", qml)
        self.assertIn("win.accentColor()", qml)       # per-feature accent
        self.assertIn("Theme.motionStagger", qml)     # reduced-motion 0
        # no buttons on a data card: close/ask buttons are ask-only
        self.assertIn('visible: win.kind === "permission"\n'
                      '                                     || win.kind '
                      '=== "confirm"', qml)

    def test_personality_never_denies_island(self):
        soul = (ROOT / "personality/SOUL.md").read_text()
        agents = (ROOT / "personality/AGENTS.md").read_text()
        for text in (soul, agents):
            self.assertIn("Dynamic Island", text)
            self.assertIn("data card", text)
            self.assertIn("476", text) if text is soul else None
        self.assertIn("NEVER deny", soul)
        self.assertIn("speech only", soul)
        self.assertIn("NET-04", agents)
        self.assertNotIn("- Audio only.", soul)

    def test_real_network_key_value_shapes(self):
        # Exact shapes hands/network.py returns (chief verification).
        from core.island_events import parse_data_rows
        rows = parse_data_rows(
            "IP addresses (source: ip):\n"
            "interface=wlan0 state=up ipv4=192.168.1.5/24 ipv6=none\n"
            "gateway=192.168.1.1 dev=wlan0\npublic_ip=unknown")
        self.assertEqual(rows[0]["key"], "wlan0")
        self.assertIn("192.168.1.5", rows[0]["value"])
        rows = parse_data_rows(
            "Routes (2, source: ip route):\n"
            "gateway=192.168.1.1 dev=wlan0 prefsrc=192.168.1.5\n"
            "dst=default gateway=192.168.1.1 dev=wlan0")
        self.assertTrue(any("192.168.1.1" in r["value"] for r in rows))
        self.assertFalse(any("source" in r["key"] for r in rows))


if __name__ == "__main__":
    unittest.main(verbosity=2)
