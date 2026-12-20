#!/usr/bin/env python3
"""Island per-feature taxonomy tests 💀🏝️

37 tools + 30 departments + 439 capabilities each get their own
icon/accent/animation/progress presentation — no generic fallback
for known tools. Bridge/QML allowlists mirror the taxonomy and
every icon file exists.
"""
import ast
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import departments, harness, island_events as ie  # noqa: E402

ICON_DIR = ROOT / "frontend" / "assets" / "icons"


class TaxonomyCoverageTests(unittest.TestCase):
    def test_counts(self):
        c = ie.counts()
        self.assertEqual(c["tools"], 37)
        self.assertEqual(c["departments"], 30)
        self.assertEqual(c["capabilities"], 439)
        self.assertEqual(c["presentations"], 506)

    def test_tool_names_match_agent_registry(self):
        tree = ast.parse((ROOT / "agent.py").read_text())
        cats = None
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == "_TOOL_CATEGORIES"
                    for t in node.targets):
                cats = ast.literal_eval(node.value)
        self.assertIsNotNone(cats)
        self.assertEqual(set(cats), set(ie.TOOL_NAMES))
        self.assertEqual(len(ie.TOOL_NAMES), 37)

    def test_every_tool_has_own_presentation(self):
        icons, titles = set(), set()
        for tool in ie.TOOL_NAMES:
            p = ie.presentation_for_tool(tool, {"action": "status",
                                                "target": "x"})
            self.assertIn(p["icon"], ie.ICONS, tool)
            self.assertRegex(p["accent"], r"^#[0-9a-f]{6}$", tool)
            self.assertIn(p["animation"], ie.ANIMATIONS, tool)
            self.assertIn(p["progress_style"], ie.PROGRESS_STYLES, tool)
            self.assertTrue(p["title"] and p["done_title"]
                            and p["fail_title"], tool)
            icons.add(p["icon"]); titles.add(p["title"])
        # genuinely varied, not 9 generic states in a trench coat
        self.assertGreaterEqual(len(icons), 20)
        self.assertGreaterEqual(len(titles), 30)

    def test_every_department_mapped(self):
        self.assertEqual(len(departments.DEPARTMENTS), 29)
        for prefix in list(departments.DEPARTMENTS) + ["ARCH"]:
            p = ie.department_presentation(prefix)
            self.assertEqual(p["dept"], prefix)
            self.assertIn(p["icon"], ie.ICONS, prefix)
            self.assertRegex(p["accent"], r"^#[0-9a-f]{6}$", prefix)
        icons = {ie.department_presentation(p)["icon"]
                 for p in ie._DEPT}
        self.assertGreaterEqual(len(icons), 20)

    def test_every_capability_mapped(self):
        titles = set()
        for cid in departments.CAPABILITIES:
            p = ie.capability_presentation(cid)
            self.assertIn(p["icon"], ie.ICONS, cid)
            self.assertIn(p["animation"], ie.ANIMATIONS, cid)
            self.assertIn(p["progress_style"], ie.PROGRESS_STYLES, cid)
            self.assertTrue(p["title"] and p["done_title"], cid)
            self.assertEqual(p["dept"], cid.split("-")[0], cid)
            titles.add(p["title"])
        self.assertGreaterEqual(len(titles), 400)

    def test_headline_presentations(self):
        cases = [
            ({"dept_id": "NET-02"}, "wifi", "Scanning Wi-Fi"),
            ({"dept_id": "HW-02"}, "cpu", "Checking CPU"),
            ({"dept_id": "DEV-11"}, "git", "Checking Git status"),
            ({"dept_id": "BT-03"}, "bluetooth", None),
            ({"dept_id": "PRN-03"}, "printer", None),
            ({"dept_id": "VM-05"}, "docker", None),
            ({"dept_id": "FS-18"}, "backup", None),
        ]
        for args, icon, title in cases:
            p = ie.presentation_for_tool("department_action", args)
            self.assertEqual(p["icon"], icon, args)
            if title:
                self.assertEqual(p["title"], title)
        yt = ie.presentation_for_tool(
            "browser_action", {"action": "yt_play", "target": "song"})
        self.assertEqual((yt["icon"], yt["animation"]), ("youtube", "wave"))
        bright = ie.presentation_for_tool(
            "system_action", {"action": "brightness", "target": "70"})
        self.assertEqual(bright["progress_style"], "determinate")
        self.assertEqual(bright["value"], "70")

    def test_detail_privacy_unchanged(self):
        for tool, args in [
                ("vault_action", {"action": "put_text", "name": "k",
                                  "password": "hunter2",
                                  "text": "hunter2"}),
                ("desktop_action", {"action": "type",
                                    "text_to_type": "hunter2 secret"}),
                ("browser_action", {"action": "fill",
                                    "target": "hunter2"})]:
            p = ie.presentation_for_tool(tool, args)
            self.assertNotIn("hunter2", str(p), tool)

    def test_harness_emits_taxonomy_fields(self):
        events = []
        bus = harness.EventBus()
        bus.subscribe(events.append)
        info = harness.island_for_tool("department_action",
                                       {"dept_id": "NET-02"})
        bus.emit_island(info["category"], info["title"], info["detail"],
                        state="working", tool="department_action",
                        presentation=info)
        ev = events[-1]
        for key in ("icon", "accent", "animation", "progress_style",
                    "done_title", "fail_title", "dept"):
            self.assertTrue(ev[key], key)
        self.assertEqual(ev["icon"], "wifi")
        self.assertEqual(ev["dept"], "NET")

    def test_icon_files_and_allowlists_agree(self):
        files = {p.stem for p in ICON_DIR.glob("*.svg")}
        self.assertEqual(files, set(ie.ICONS))
        bridge = (ROOT / "frontend" / "bridge.py").read_text()
        self.assertIn("ALLOWED_ICONS = set(ICONS)", bridge)
        qml = (ROOT / "frontend" / "qml" / "Main.qml").read_text()
        block = re.search(r"allowedIcons: \[(.*?)\]", qml, re.S).group(1)
        qml_icons = set(re.findall(r'"([^"]+)"', block))
        self.assertEqual(qml_icons, set(ie.ICONS))
        self.assertIn("isl.accent", qml)
        self.assertIn("isl.animation", qml)

    def test_action_prefix_layer(self):
        for module, action, icon in [
                ("network", "wifi_scan", "wifi"),
                ("dev", "git_commit", "git"),
                ("audio_bt", "bt_pair", "bluetooth"),
                ("remote_recovery", "backup_home", "backup"),
                ("input_hands", "key_combo", "keyboard"),
                ("small_controls", "drag_drop", "mouse")]:
            p = ie.presentation_for_action(module, action, "x")
            self.assertEqual(p["icon"], icon, (module, action))


if __name__ == "__main__":
    unittest.main()
