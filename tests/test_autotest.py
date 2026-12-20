"""Grim AUTO-TEST tests 💀🧪 mock desktop, real runner/filesystem.
Run: PYTHONPATH=. python -m unittest tests.test_autotest -v"""
import os
import shutil
from unittest import mock
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import autotest


class FakeDeps:
    """In-memory desktop + real tmp filesystem for file steps."""

    def __init__(self, home, browser=True, mousepad=True, fail_scroll=False,
                 fail_close=False, fail_save_dialog=False, api_mode="ok"):
        self.home = Path(home)
        self.browser, self.mousepad = browser, mousepad
        self.fail_scroll = fail_scroll
        self.fail_close = fail_close
        self.fail_save_dialog = fail_save_dialog
        self.api_mode = api_mode  # ok|skip|error|absent|unknown-then-ok
        self.typed = ""
        self.windows = [{"title": "Example - Grim Browser", "id": "0x1"}] \
            if browser else []
        self.brightness, self.volume_level = 55, 65
        self.clipboard = "mirza original clipboard"
        self.calls = []

    # screen / windows
    def screen_summary(self):
        return "ACTIVE: Example - Grim Browser\n@w1 window \"Example\" 800x600"

    def list_windows(self):
        return list(self.windows)

    # files (real fs under tmp home)
    def file_action(self, action, target="", dest=""):
        self.calls.append(("file", action, target, dest))
        if action == "mkdir":
            Path(target).mkdir(parents=True, exist_ok=True)
            return f"Created folder {target}"
        if action == "rename":
            shutil.move(target, dest)
            return f"Renamed {target} -> {dest}"
        if action == "zip_make":
            zpath = Path(str(target) + ".zip")
            with zipfile.ZipFile(zpath, "w") as z:
                for p in Path(target).rglob("*"):
                    if p.is_file():
                        z.write(p, p.relative_to(Path(target).parent))
            return f"Zipped {zpath}"
        if action == "zip_list":
            with zipfile.ZipFile(target) as z:
                return "\n".join(z.namelist())
        if action == "trash":
            trash = self.home / ".local/share/Trash/files"
            trash.mkdir(parents=True, exist_ok=True)
            shutil.move(target, trash / Path(target).name)
            return f"Trashed {target}"
        if action == "list" and target == "trash":
            trash = self.home / ".local/share/Trash/files"
            names = sorted(p.name for p in trash.iterdir()) \
                if trash.is_dir() else []
            return "Trash: " + ", ".join(names)
        return f"ERROR: fake file_action {action}"

    def write_file(self, path, content):
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"✅ Wrote {len(content)} bytes -> {p} (verified)"

    # desktop
    def launch_app(self, name):
        self.calls.append(("launch", name))
        if name == "mousepad":
            if not self.mousepad:
                return "ERROR: Mousepad not found"
            self.windows.append(
                {"title": "*Untitled 1 - Mousepad", "id": "0x2"})
            return "Launched mousepad"
        return f"Launched {name}"

    def browser_snapshot(self):
        self.calls.append(("browser_snapshot",))
        if not self.browser:
            return "ERROR: local Chromium missing"
        return "URL: https://example.com/\nTITLE: Example\nBACKEND: agent-browser (local Chromium, single window)\n@t0 tab \"Example\" https://example.com/ (id t1, active)"

    def browser_action(self, action, target="", text=""):
        self.calls.append(("browser", action, target))
        if not self.browser:
            return "ERROR: local Chromium missing"
        if action == "new_window":
            return "Opened https://example.com/ in single Grim window (focus verified)"
        if action == "new_tab":
            return "Reused existing tab (no duplicate): https://example.com/ (focus verified)"
        if action == "close_tab":
            return "Closed tab. Now: about:blank"
        return f"ERROR: fake browser_action {action}"

    def press_key(self, combo, window=""):
        self.calls.append(("key", combo, window))
        return f"Pressed {combo}"

    def type_text(self, text, window=""):
        self.calls.append(("type", len(text), window))
        self.typed = text
        return f"Typed {len(text)} chars into '{window}'"

    def save_dialog(self, path, window=""):
        """Simulate the Save-As dialog landing the typed text."""
        self.calls.append(("save_dialog", path, window))
        if self.fail_save_dialog:
            return "ERROR: save dialog did not land (fake)"
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(self.typed, encoding="utf-8")
        return f"Saved via dialog: {p}"

    def close_window(self, title):
        self.calls.append(("close", title))
        if self.fail_close and "mousepad" in title.lower():
            return "ERROR: close unverified (fake: window still open)"
        self.windows = [w for w in self.windows
                        if title.lower() not in w["title"].lower()]
        return f"Closed: {title} (verified: gone from wmctrl list)"

    def scroll(self, target):
        if self.fail_scroll:
            return "ERROR: scroll failed (fake)"
        return f"Scrolled down x3 in '{target}'"

    def system_action(self, action, target="", text=""):
        self.calls.append(("system", action, target))
        if action == "settings":
            self.windows.append({"title": "Settings", "id": "0x3"})
            return "⚙️ Settings opened: multitasking"
        if action == "brightness":
            self.brightness = int(target)
            return f"🔆 Brightness set to {target}% (verified)"
        return f"ERROR: fake system {action}"

    def screenshot(self, dest):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(b"\x89PNG fake shot bytes")
        return f"📸 Screenshot saved: {dest}"

    def brightness_percent(self):
        return self.brightness

    def volume_percent(self):
        return self.volume_level

    def volume(self, action):
        self.volume_level = int(action)
        return f"Volume {action}%. Now {action}%."

    def convert_file(self, path, fmt, output_dir=None):
        out = Path(output_dir) / (Path(path).stem + "." + fmt)
        out.write_bytes(b"RIFF fake webp")
        return {"ok": True, "output": str(out), "size": out.stat().st_size}

    def web_research(self, query):
        return ("Latest headlines from 2 top sites:\n"
                "1. Hacker News [https://news.ycombinator.com]\n"
                "   - A very real headline about Linux desktops")

    def clipboard_get(self):
        return self.clipboard

    def clipboard_set(self, text):
        self.clipboard = text
        return f"Clipboard set (verified by readback, {len(text)} chars)"

    def system_api_action(self, action, target=""):
        self.calls.append(("system_api", action, target))
        if self.api_mode == "absent":
            raise ImportError("No module named 'hands.system_api' (fake)")
        if self.api_mode == "skip":
            return f"SKIP: {action} unavailable (fake)"
        if self.api_mode == "error":
            return f"ERROR: {action} daemon exploded (fake)"
        if self.api_mode == "unknown-then-ok" and not target and \
                "_" in action:
            return f"ERROR: unknown action {action} (fake)"
        return f"{action} {target}: fake read-only listing".strip()

    def dept_action(self, dept_id):
        self.calls.append(("dept", dept_id))
        return f"{dept_id} ok (fake read-only)"

    def layer_action(self, module, action, target="", text=""):
        self.calls.append(("layer", module, action))
        if self.api_mode == "absent":
            return f"SKIP: hands.{module} unavailable (fake)"
        if self.api_mode == "skip":
            return f"SKIP: {action} unavailable (fake)"
        if self.api_mode == "error":
            return f"ERROR: {action} exploded (fake)"
        return f"{action}: fake ok"

    def verify_gui_save(self, expected, content, write_fn):
        # Simulate GUI save NOT landing -> direct write fallback.
        r = write_fn(expected, content)
        return ("⚠️ GUI save was NOT verified; wrote directly. "
                f"✅ Saved verified: {expected}") \
            if not str(r).startswith("ERROR") else r


class AutoTestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        (self.home / "Desktop").mkdir(parents=True)
        # Chief undo contract: inverses only inside HOME, resolved.
        # Point HOME + data dir at the tmp home so step16's victim is
        # a legitimate in-home undo target (and never touches the
        # real undo.json). Save/restore any pre-existing entries.
        from core.state import undo_log
        saved_entries = list(undo_log._entries)
        env = mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "GRIM_DATA_DIR": str(self.home / ".local/share/grim")})
        env.start()
        undo_log.clear()
        def _restore():
            undo_log._entries = saved_entries
            env.stop()
            undo_log._save_locked()
        self.addCleanup(_restore)
        self.events, self.diary_lines = [], []

    def emit(self, cat, title, detail, state, done, total):
        self.events.append((cat, title, detail, state, done, total))

    def run_it(self, deps=None, **kw):
        return autotest.run_autotest(
            deps=deps or FakeDeps(self.home), home=self.home,
            emit=self.emit, diary=self.diary_lines.append,
            sleep=lambda s: None, **kw)

    def test_full_pass_score_report_cleanup_restore(self):
        deps = FakeDeps(self.home)
        r = self.run_it(deps)
        self.assertEqual(r["score"], 34, r["results"])
        self.assertEqual((r["failed"], r["skipped"]), (0, 0))
        self.assertIn("Score 34/34", r["spoken"])
        report = Path(r["report"])
        self.assertTrue(report.is_file())
        self.assertIn("Score: 34/34", report.read_text())
        # cleanup: autotest folder/note/zip gone, report+shot kept
        desktop = list((self.home / "Desktop").iterdir())
        self.assertEqual(desktop, [], desktop)
        kept = sorted(p.name for p in
                      (self.home / "grim-downloads").iterdir())
        self.assertTrue(any(n.startswith("grim-autotest-2") or
                            n.startswith("grim-autotest-") and
                            n.endswith(".md") for n in kept), kept)
        self.assertTrue(any(n.endswith(".png") for n in kept), kept)
        # restored state
        self.assertEqual(deps.brightness, 55)
        self.assertEqual(deps.volume_level, 65)
        self.assertEqual(deps.clipboard, "mirza original clipboard")
        # island: running+done per step, final score event
        self.assertGreaterEqual(len(self.events), 24 * 2)
        self.assertIn("34/34", self.events[-1][1])
        self.assertTrue(any("score 34/34" in d
                            for d in self.diary_lines))

    def test_browser_absent_is_skip_not_fail(self):
        r = self.run_it(FakeDeps(self.home, browser=False))
        step4 = r["results"][3]
        self.assertEqual(step4["status"], "skip", r["results"])
        self.assertEqual(r["failed"], 0)
        self.assertEqual(r["score"], 33)

    def test_fail_continues_and_restores(self):
        deps = FakeDeps(self.home, fail_scroll=True)
        r = self.run_it(deps)
        self.assertEqual(r["results"][5]["status"], "fail")
        self.assertEqual(len(r["results"]), 34)  # continued past fail
        self.assertEqual(r["score"], 33)
        self.assertEqual(deps.brightness, 55)
        self.assertEqual(deps.clipboard, "mirza original clipboard")
        self.assertIn("step 6", r["spoken"])

    def test_preexisting_folder_never_deleted(self):
        keep = self.home / "Desktop/grim-autotest"
        keep.mkdir()
        (keep / "mirza.txt").write_text("do not delete")
        r = self.run_it()
        self.assertEqual(r["failed"], 0, r["results"])
        self.assertTrue((keep / "mirza.txt").is_file())

    def test_step_timeout_continues(self):
        def slow(ctx):
            time.sleep(2)
            return "too late"

        def fast(ctx):
            return "ok"

        plan = [("Slow", "system", slow), ("Fast", "system", fast)]
        r = self.run_it(steps=plan, step_timeout=0.2)
        self.assertEqual([x["status"] for x in r["results"]],
                         ["fail", "pass"])
        self.assertIn("timed out", r["results"][0]["detail"])

    def test_mousepad_close_failure_is_fail_not_pass(self):
        deps = FakeDeps(self.home, fail_close=True)
        r = self.run_it(deps)
        step5 = r["results"][4]
        self.assertEqual(step5["status"], "fail", r["results"])
        self.assertIn("close unverified", step5["detail"])
        self.assertEqual(step5["fix"], "wmctrl -c Mousepad")
        self.assertIn("First fix: wmctrl -c Mousepad", r["spoken"])
        report = Path(r["report"]).read_text()
        self.assertIn("## Fix", report)
        self.assertIn("`wmctrl -c Mousepad`", report)
        # note was saved+verified before the failed close, and
        # cleanup still removed it (tracked before close)
        self.assertEqual(list((self.home / "Desktop").iterdir()), [])

    def test_save_dialog_used_first_and_fallback(self):
        deps = FakeDeps(self.home)
        r = self.run_it(deps)
        self.assertEqual(r["results"][4]["status"], "pass", r["results"])
        self.assertIn("via save-dialog", r["results"][4]["detail"])
        self.assertTrue(any(c[0] == "save_dialog" for c in deps.calls))
        deps2 = FakeDeps(self.home, fail_save_dialog=True)
        r2 = self.run_it(deps2)
        self.assertEqual(r2["results"][4]["status"], "pass", r2["results"])
        self.assertIn("verify_gui_save fallback",
                      r2["results"][4]["detail"])

    def test_fix_mapping_and_extraction(self):
        f = autotest.fix_for
        self.assertEqual(f("Screenshot", "no helper", "fail"),
                         "sudo apt install -y gnome-screenshot")
        self.assertIn("httpx[socks]",
                      f("Web headlines", "No module named 'httpx'", "fail"))
        self.assertEqual(
            f("Volume set/restore", "pactl/sink unavailable", "skip"),
            "sudo apt install -y pulseaudio-utils")
        self.assertEqual(
            f("Mousepad type + save", "Mousepad absent. "
              "Fix: sudo apt install -y mousepad", "skip"),
            "sudo apt install -y mousepad")
        self.assertEqual(f("Anything", "ok", "pass"), "")
        self.assertTrue(f("Mystery", "boom", "fail"))  # never empty

    def test_api_steps_pass_before_cleanup(self):
        r = self.run_it()
        names = [x["name"] for x in r["results"]]
        self.assertEqual(names[18:23], ["UDisks list (API)",
                         "Mutter display (API)", "xinput list (API)",
                         "CUPS list (API)", "fwupd updates (API)"])
        self.assertEqual(names[-1], "Cleanup")  # cleanup stays last
        self.assertTrue(all(x["status"] == "pass"
                            for x in r["results"][18:23]), r["results"])
        self.assertEqual(autotest.TOTAL_STEPS, 34)
        self.assertEqual(len(autotest.STEPS), 34)

    def test_api_skip_and_absent_are_skip_not_fail(self):
        for mode in ("skip", "absent"):
            r = self.run_it(FakeDeps(self.home, api_mode=mode))
            self.assertTrue(all(x["status"] == "skip"
                                for x in r["results"][18:23]),
                            (mode, r["results"]))
            self.assertEqual(r["failed"], 0, mode)
            self.assertEqual(r["results"][-1]["status"], "pass")

    def test_api_error_fails_and_unknown_action_probes_next(self):
        r = self.run_it(FakeDeps(self.home, api_mode="error"))
        self.assertTrue(all(x["status"] == "fail"
                            for x in r["results"][18:23]), r["results"])
        r2 = self.run_it(FakeDeps(self.home,
                                  api_mode="unknown-then-ok"))
        self.assertTrue(all(x["status"] == "pass"
                            for x in r2["results"][18:23]), r2["results"])

    def test_unique_names(self):
        base = self.home / "Desktop/grim-autotest"
        self.assertEqual(autotest._unique(base), base)
        base.mkdir()
        self.assertEqual(autotest._unique(base).name, "grim-autotest-2")

    def test_test_png_valid_header(self):
        p = self.home / "x.png"
        autotest._test_png(p)
        self.assertTrue(p.read_bytes().startswith(b"\x89PNG"))


if __name__ == "__main__":
    unittest.main()
