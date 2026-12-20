#!/usr/bin/env python3
"""Island unique animation phase tests 💀🏝️

Mirza: every feature/function/tool has its OWN face animation.
439 capability IDs + 37 tools = 476 features, 474 distinct phase
signatures (hue variant, timing, easing, motion pattern+params,
badge dots/glyph, waveform skyline), stable across runs.
"""
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import departments, harness, island_events as ie  # noqa: E402


class PhaseUniquenessTests(unittest.TestCase):
    def test_476_distinct_signatures(self):
        sigs = ie.all_phase_signatures()
        self.assertEqual(len(sigs), 476)
        self.assertEqual(len(set(sigs.values())), 476)
        tools = [f for f in sigs if f.startswith("tool:")]
        caps = [f for f in sigs if not f.startswith("tool:")]
        self.assertEqual(len(tools), 37)
        self.assertEqual(len(caps), 439)
        self.assertEqual(set(caps), set(departments.CAPABILITIES))
        self.assertEqual(ie.counts()["phase_signatures"], 476)

    def test_no_two_features_share_visible_face(self):
        # Even ignoring waveform skyline, accent+pattern+timing+easing
        # +dots must differ for every pair (no shared faces).
        faces = {}
        for fid, sig in ie.all_phase_signatures().items():
            face = sig[:-1]  # drop wave_bars
            self.assertNotIn(face, faces,
                             f"{fid} shares face with {faces.get(face)}")
            faces[face] = fid

    def test_stable_identity_same_feature_same_phase(self):
        for fid in ("NET-02", "HW-02", "tool:web_research",
                    "tool:vault_action", "FS-18"):
            a = ie.phase_signature(fid)
            ie._PHASE_REGISTRY = None          # force registry rebuild
            b = ie.phase_signature(fid)
            self.assertEqual(a, b, fid)

    def test_stable_across_processes(self):
        code = ("import sys; sys.path.insert(0, %r);"
                "from core.island_events import phase_signature;"
                "p = phase_signature('NET-02');"
                "print(p['signature'])" % str(ROOT))
        outs = [subprocess.run([sys.executable, "-c", code],
                               capture_output=True, text=True,
                               timeout=60).stdout.strip()
                for _ in range(2)]
        self.assertEqual(outs[0], outs[1])
        self.assertEqual(outs[0],
                         str(ie.phase_signature("NET-02")["signature"]))

    def test_phase_fields_valid_ranges(self):
        for fid in ie.all_phase_signatures():
            p = ie.phase_signature(fid)
            self.assertIn(p["pattern"], ie.PATTERNS, fid)
            self.assertIn(p["easing"], ie.EASINGS, fid)
            self.assertRegex(p["accent_variant"], r"^#[0-9a-f]{6}$", fid)
            self.assertTrue(-55 <= p["hue_shift"] <= 55, fid)
            self.assertTrue(720 <= p["duration_ms"] <= 2352, fid)
            self.assertTrue(0 <= p["delay_ms"] <= 360, fid)
            self.assertTrue(0 <= p["offset"] <= 999, fid)
            self.assertTrue(0.06 <= p["amplitude"] <= 0.30, fid)
            self.assertTrue(0.6 <= p["frequency"] <= 2.4, fid)
            self.assertIn(p["direction"], (-1, 1), fid)
            self.assertRegex(p["dot_pattern"], r"^[01]{9}$", fid)
            self.assertIn(p["dept_glyph"], ie.ICONS, fid)
            self.assertEqual(len(p["wave_bars"]), 18, fid)
            self.assertEqual(len(p["ring_dash"]), 2, fid)

    def test_all_patterns_and_easings_used(self):
        phases = [ie.phase_signature(f)
                  for f in ie.all_phase_signatures()]
        self.assertEqual({p["pattern"] for p in phases},
                         set(ie.PATTERNS))
        self.assertEqual({p["easing"] for p in phases},
                         set(ie.EASINGS))
        self.assertGreaterEqual(
            len({p["accent_variant"] for p in phases}), 400)

    def test_presentations_carry_own_phase(self):
        seen = {}
        for cid in departments.CAPABILITIES:
            p = ie.capability_presentation(cid)
            self.assertEqual(p["phase"]["feature_id"], cid)
            seen[cid] = p["phase"]["signature"]
        self.assertEqual(len(set(seen.values())), 439)
        for tool in ie.TOOL_NAMES:
            if tool == "department_action":
                continue  # phase = capability face, tested above
            p = ie.presentation_for_tool(tool, {})
            self.assertEqual(p["phase"]["feature_id"], f"tool:{tool}")

    def test_sub_actions_get_own_phase(self):
        sigs = set()
        for action in ("mkdir", "rename", "copy", "move", "trash",
                       "zip_make", "unzip", "list", "find", "open"):
            p = ie.presentation_for_tool(
                "file_action", {"action": action, "target": "x"})
            self.assertEqual(p["phase"]["feature_id"],
                             f"tool:file_action/{action}")
            sigs.add(p["phase"]["signature"])
        self.assertEqual(len(sigs), 10)
        # sub-action faces never copy a known feature's face
        known = set(ie.all_phase_signatures().values())
        self.assertFalse(sigs & known)

    def test_harness_event_carries_phase(self):
        events = []
        bus = harness.EventBus()
        bus.subscribe(events.append)
        info = harness.island_for_tool("department_action",
                                       {"dept_id": "NET-02"})
        bus.emit_island(info["category"], info["title"],
                        info["detail"], state="working",
                        tool="department_action", presentation=info)
        ph = events[-1]["phase"]
        self.assertEqual(ph["feature_id"], "NET-02")
        self.assertEqual(ph["signature"],
                         ie.phase_signature("NET-02")["signature"])

    def test_qml_consumes_phase_params(self):
        qml = (ROOT / "frontend/qml/Main.qml").read_text()
        for token in ("ph.accent_variant", "ph.duration_ms",
                      "ph.delay_ms", "ph.pattern", "ph.easing",
                      "ph.amplitude", "ph.direction", "ph.ring_dash",
                      "ph.dot_pattern", "ph.dept_glyph", "ph.wave_bars",
                      "ph.offset", "ph.frequency"):
            self.assertIn(token, qml, token)
        for pattern in ie.PATTERNS:
            self.assertIn(f'"{pattern}"', qml, pattern)


class BridgePhaseValidationTests(unittest.TestCase):
    """Untrusted phase rows are clamped before QML (needs PySide6)."""

    @classmethod
    def setUpClass(cls):
        try:
            import frontend.bridge as bridge
        except ImportError as e:
            raise unittest.SkipTest(f"PySide6 absent (env): {e}")
        cls.B = bridge

    def test_phase_clamped(self):
        isl = self.B.island("system", "X", phase={
            "feature_id": "NET-02", "pattern": "evil", "easing": "x",
            "duration_ms": 999999, "delay_ms": -5, "amplitude": 99,
            "direction": 7, "dot_pattern": "hack", "dept_glyph": "../x",
            "accent_variant": "red", "ring_dash": [999, 999],
            "wave_bars": [99999] * 40})
        ph = isl["phase"]
        self.assertEqual(ph["pattern"], "pulse-ring")
        self.assertEqual(ph["easing"], "out-cubic")
        self.assertEqual(ph["duration_ms"], 4000)
        self.assertEqual(ph["delay_ms"], 0)
        self.assertEqual(ph["amplitude"], 0.5)
        self.assertEqual(ph["direction"], 1)
        self.assertRegex(ph["dot_pattern"], r"^[01]{9}$")
        self.assertEqual(ph["dept_glyph"], "layers")
        self.assertEqual(ph["accent_variant"], "")
        self.assertEqual(ph["ring_dash"], [24, 16])
        self.assertLessEqual(len(ph["wave_bars"]), 18)

    def test_map_event_enriches_phase(self):
        isl = self.B.map_event({
            "type": "island", "category": "system", "title": "CPU",
            "state": "running", "tool": "department_action",
            "dept": "HW"})
        self.assertTrue(isl["phase"]["feature_id"])
        isl = self.B.map_tool_event({
            "tool": "web_research", "args": "query=x",
            "status": "running", "call_id": "c1"})
        self.assertEqual(isl["phase"]["feature_id"],
                         "tool:web_research")


if __name__ == "__main__":
    unittest.main()
