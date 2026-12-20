"""Chief audit A regressions: undo safety, plan resume, anti-loop,
taxonomy, router convert/instant chain, planner validation, Pi
approval consumption, permission off phrases, metrics shape guard."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from core import harness, planner
from core.permissions import Permissions
from core.state import Metrics, PlanProgress, UndoLog


class ChiefBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = self._tmp.name
        for d in ("Desktop", "Downloads", "Documents", "Pictures",
                  "Music", "Videos"):
            os.makedirs(os.path.join(self.home, d))
        self._old_home = os.environ.get("HOME")
        os.environ["HOME"] = self.home
        harness.reset_anti_loop()
        self._old_session = harness.perms.session_allow
        harness.perms.session_allow = False
        harness.perms.cancel_approval()

    def tearDown(self):
        harness.reset_anti_loop()
        harness.perms.session_allow = self._old_session
        harness.perms.cancel_approval()
        if self._old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._old_home
        self._tmp.cleanup()

    def undo(self):
        return UndoLog(path=os.path.join(self.home, "undo.json"))


class UndoSafety(ChiefBase):
    def test_inverse_resolved_paths_only_from_result(self):
        u = self.undo()
        src = os.path.join(self.home, "Desktop", "my file.txt")
        dst = os.path.join(self.home, "Desktop", "renamed file.txt")
        open(dst, "w").close()
        self.assertTrue(u.record_from_tool(
            "file_action",
            {"action": "rename", "target": "my file.txt", "dest": "renamed"},
            result=f"✅ Renamed {src} -> {dst} (verified: new path exists)"))
        e = u.peek()
        self.assertEqual(e["args"], {"action": "move", "target": dst,
                                     "dest": src})
        self.assertIsNotNone(e["identity"])

    def test_inverse_resolved_without_result_and_dest_folder(self):
        u = self.undo()
        # copy to friendly-root folder: inverse trashes the copied
        # file inside Desktop, never Desktop itself.
        self.assertTrue(u.record_from_tool(
            "file_action",
            {"action": "copy", "target": "desktop/a.txt", "dest": "desktop"}))
        self.assertEqual(u.peek()["args"]["target"],
                         os.path.join(self.home, "Desktop", "a.txt"))
        # rename bare dest keeps extension beside source
        self.assertTrue(u.record_from_tool(
            "file_action",
            {"action": "rename", "target": "desktop/a.txt", "dest": "b"}))
        self.assertEqual(u.peek()["args"]["target"],
                         os.path.join(self.home, "Desktop", "b.txt"))

    def test_refuse_friendly_root_and_home_trash_move(self):
        u = self.undo()
        for target in ("desktop", "~/Desktop", "home", "~", "downloads"):
            self.assertFalse(u.record(
                "x", "file_action", {"action": "trash", "target": target},
                "bad"), target)
            self.assertFalse(u.record(
                "x", "file_action",
                {"action": "move", "target": target,
                 "dest": "desktop/x"}, "bad"), target)
        self.assertEqual(len(u), 0)
        # trashing Desktop itself: inverse dest is the root -> refused
        trash_copy = os.path.join(
            self.home, ".local/share/Trash/files/Desktop")
        self.assertFalse(u.record_from_tool(
            "file_action", {"action": "trash", "target": "desktop"},
            result=f"🗑️ Trashed (recoverable): {self.home}/Desktop "
                   f"-> {trash_copy}"))
        self.assertEqual(len(u), 0)

    def test_mkdir_write_only_if_created(self):
        u = self.undo()
        folder = os.path.join(self.home, "Desktop", "New Folder")
        os.makedirs(folder)
        # already-exists result: no inverse
        self.assertFalse(u.record_from_tool(
            "file_action", {"action": "mkdir", "target": "desktop/New Folder"},
            result=f"📁 Folder already exists: {folder}",
            pre_existing=True))
        # created result: inverse recorded
        self.assertTrue(u.record_from_tool(
            "file_action", {"action": "mkdir", "target": "desktop/New Folder"},
            result=f"📁 Created folder: {folder}", pre_existing=False))
        self.assertEqual(u.peek()["args"]["target"], folder)
        # write overwrite / unknown pre-state: no inverse
        note = os.path.join(self.home, "Desktop", "note.txt")
        open(note, "w").close()
        for pre in (True, None):
            self.assertFalse(u.record_from_tool(
                "write_file", {"path": "desktop/note.txt", "content": "new"},
                result=f"✅ Wrote 3 bytes -> {note} (verified exists)",
                pre_existing=pre))
        self.assertTrue(u.record_from_tool(
            "write_file", {"path": "desktop/note.txt", "content": "new"},
            result=f"✅ Wrote 3 bytes -> {note} (verified exists)",
            pre_existing=False))

    def test_expiry_and_identity_check(self):
        u = self.undo()
        target = os.path.join(self.home, "Desktop", "keep.txt")
        open(target, "w").close()
        self.assertTrue(u.record(
            "write_file", "file_action",
            {"action": "trash", "target": target}, "undo write"))
        entry = u.peek()
        self.assertIsNone(u.validate(entry))
        # replace the object: identity must refuse
        os.remove(target)
        open(target, "w").close()
        self.assertIn("identity", u.validate(entry))
        # expired entry refused
        entry2 = dict(entry)
        entry2["identity"] = None
        entry2["expires_at"] = int(time.time()) - 1
        self.assertIn("expired", u.validate(entry2))
        # legacy entry with only old `at` also expires
        entry3 = dict(entry)
        entry3.pop("expires_at", None)
        entry3["identity"] = None
        entry3["at"] = int(time.time()) - UndoLog.TTL - 5
        self.assertIn("expired", u.validate(entry3))

    def test_atomic_claim_and_undo_last_restore_on_failure(self):
        u = self.undo()
        target = os.path.join(self.home, "Desktop", "x.txt")
        open(target, "w").close()
        u.record("write_file", "file_action",
                 {"action": "trash", "target": target}, "undo write x")
        claims = []
        threads = [threading.Thread(target=lambda: claims.append(u.claim()))
                   for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(1 for c in claims if c), 1)

        old = planner.undo_log
        planner.undo_log = u
        try:
            u.record("write_file", "file_action",
                     {"action": "trash", "target": target}, "undo write x")
            out = planner.undo_last(
                executor_fn=lambda t, a: "CONFIRM_REQUIRED: ask")
            self.assertIn("kept for retry", out)
            self.assertEqual(len(u), 1)
            out = planner.undo_last(executor_fn=lambda t, a: "trashed ok")
            self.assertIn("Undone", out)
            self.assertEqual(len(u), 0)
            # expired entry: dropped, executor never runs
            u.record("write_file", "file_action",
                     {"action": "trash", "target": target}, "undo write x")
            u._entries[-1]["expires_at"] = int(time.time()) - 1
            ran = []
            out = planner.undo_last(
                executor_fn=lambda t, a: ran.append(1) or "ok")
            self.assertIn("refused", out)
            self.assertEqual(ran, [])
            self.assertEqual(len(u), 0)
        finally:
            planner.undo_log = old

    def test_harness_write_pre_existing_gate(self):
        # Through execute_tool: overwriting an existing file records
        # NO undo; creating a new one does.
        old_spec = harness._registry.get("write_file")
        old_undo = harness._undo_log
        u = self.undo()
        harness._undo_log = u

        def fake_write(path, content=""):
            dest = os.path.join(self.home, "Desktop",
                                os.path.basename(path))
            with open(dest, "w") as f:
                f.write(content)
            return f"✅ Wrote {len(content)} bytes -> {dest} (verified exists)"

        harness.register_tool("write_file", fake_write,
                              permission_action="")
        try:
            existing = os.path.join(self.home, "Desktop", "old.txt")
            open(existing, "w").close()
            harness.execute_tool("write_file", path="desktop/old.txt",
                                 content="new")
            self.assertEqual(len(u), 0)
            harness.execute_tool("write_file", path="desktop/fresh.txt",
                                 content="hi")
            self.assertEqual(len(u), 1)
            self.assertTrue(u.peek()["args"]["target"].endswith("fresh.txt"))
        finally:
            harness._undo_log = old_undo
            if old_spec is not None:
                harness._registry["write_file"] = old_spec
            else:
                harness._registry.pop("write_file", None)


class PlanResume(ChiefBase):
    def test_confirm_retry_skips_done_and_clears_on_success(self):
        progress = os.path.join(self.home, "progress.json")
        calls = []
        state = {"confirm": True}

        def fake(tool, args, timeout):
            calls.append(tool)
            if tool == "step_b" and state["confirm"]:
                return "CONFIRM_REQUIRED: ask Mirza"
            return f"{tool} done"

        plan = planner.Plan("goal", [
            planner.Step("a", "step_a", {}),
            planner.Step("b", "step_b", {}, depends_on=("a",))])
        out = planner.PlanExecutor(
            executor_fn=fake, progress_path=progress).run(plan)
        self.assertEqual(out["passed"], 1)
        self.assertEqual(calls, ["step_a", "step_b"])
        # Mirza says yes; retry (new executor, same store) skips a.
        state["confirm"] = False
        calls.clear()
        out = planner.PlanExecutor(
            executor_fn=fake, progress_path=progress).run(plan)
        self.assertEqual(out["passed"], 2)
        self.assertEqual(out["resumed"], 1)
        self.assertEqual(calls, ["step_b"])
        self.assertIn("already done", out["spoken"])
        # Full success cleared progress: a fresh run runs both.
        calls.clear()
        out = planner.PlanExecutor(
            executor_fn=fake, progress_path=progress).run(plan)
        self.assertEqual(calls, ["step_a", "step_b"])
        self.assertEqual(out["resumed"], 0)

    def test_progress_shape_guard_and_expiry(self):
        path = os.path.join(self.home, "progress.json")
        with open(path, "w") as f:
            json.dump({"fp": {"done": "nope"},
                       "fp2": {"updated_at": "bad", "done": {"a": {"ok": True}}},
                       "fp3": {"updated_at": time.time() - 99999,
                               "done": {"a": {"ok": True}}}}, f)
        store = PlanProgress(path=path)
        self.assertEqual(store.get_done("fp"), {})
        self.assertEqual(store.get_done("fp2"), {})
        self.assertEqual(store.get_done("fp3"), {})

    def test_duplicate_ids_and_invalid_plan_value_error(self):
        plan = planner.Plan("x", [planner.Step("a", "t1", {}),
                                  planner.Step("a", "t2", {})])
        with self.assertRaises(ValueError):
            plan.waves()
        calls = []
        out = planner.PlanExecutor(
            executor_fn=lambda *a: calls.append(1) or "ok",
            progress_path=os.path.join(self.home, "p.json")).run(plan)
        self.assertEqual(out["passed"], 0)
        self.assertIn("duplicate", out["spoken"])
        self.assertEqual(calls, [])
        bad_dep = planner.Plan("x", [planner.Step("a", "t", {}, ("ghost",))])
        out = planner.PlanExecutor(
            executor_fn=lambda *a: "ok",
            progress_path=os.path.join(self.home, "p.json")).run(bad_dep)
        self.assertIn("invalid plan", out["spoken"])


class AntiLoop(ChiefBase):
    def test_per_key_alternating_and_pure_check(self):
        for _ in range(2):
            harness.anti_loop_record("tool_a", {"x": 1}, "ERROR: boom")
            harness.anti_loop_record("tool_b", {"x": 2}, "ERROR: boom")
            # pure check: checking other keys must not reset streaks
            self.assertIsNone(harness.anti_loop_check("tool_c", {}))
            self.assertIsNone(harness.anti_loop_check("tool_a", {"x": 9}))
        self.assertIsNotNone(harness.anti_loop_check("tool_a", {"x": 1}))
        self.assertIsNotNone(harness.anti_loop_check("tool_b", {"x": 2}))
        # repeated pure checks are idempotent
        self.assertIsNotNone(harness.anti_loop_check("tool_a", {"x": 1}))
        # success clears only its own key
        harness.anti_loop_record("tool_a", {"x": 1}, "ok done")
        self.assertIsNone(harness.anti_loop_check("tool_a", {"x": 1}))
        self.assertIsNotNone(harness.anti_loop_check("tool_b", {"x": 2}))
        # CONFIRM/PASSWORD never count; SKIP does
        harness.anti_loop_record("tool_d", {}, "CONFIRM_REQUIRED: ask")
        harness.anti_loop_record("tool_d", {}, "PASSWORD_REQUIRED: ask")
        self.assertIsNone(harness.anti_loop_check("tool_d", {}))
        harness.anti_loop_record("tool_e", {}, "SKIP: unavailable")
        harness.anti_loop_record("tool_e", {}, "SKIP: unavailable")
        self.assertIsNotNone(harness.anti_loop_check("tool_e", {}))

    def test_per_key_window_expiry(self):
        harness.anti_loop_record("tool_a", {}, "ERROR: boom")
        harness.anti_loop_record("tool_a", {}, "ERROR: boom")
        self.assertIsNotNone(harness.anti_loop_check("tool_a", {}))
        key = harness._anti_loop_key("tool_a", {})
        harness._anti_streaks[key]["at"] -= harness._ANTI_LOOP_WINDOW + 1
        self.assertIsNone(harness.anti_loop_check("tool_a", {}))


class TaxonomyRouter(ChiefBase):
    def test_taxonomy_order(self):
        cases = {
            "PASSWORD_REQUIRED: vault locked, permission needed": "password",
            "CONFIRM_REQUIRED: protected action": "permission",
            "SKIP: tool not installed on this system": "skipped",
            "ERROR: protected path missing / blocked: network": "protected",
            "BLOCKED: same arguments failed. Stop retrying": "anti_loop",
            "ERROR: connection timed out": "timeout",
            "ERROR: element missing in snapshot": "element_not_found",
            "ERROR: ffmpeg not installed": "missing_dep",
            "ERROR: network connection failed 503": "network",
        }
        for text, kind in cases.items():
            self.assertEqual(planner.classify_error(text)[0], kind, text)
        self.assertTrue(harness.is_error_result("SKIP: unavailable"))
        self.assertTrue(harness.is_error_result("PASSWORD_REQUIRED: ask"))

    def test_skip_password_not_success_no_retry(self):
        for text, kind in (("SKIP: unavailable", "skipped"),
                           ("PASSWORD_REQUIRED: password?", "password")):
            calls = []

            def fake(tool, args, timeout, _t=text):
                calls.append(tool)
                return _t

            plan = planner.Plan("x", [planner.Step(
                "a", "vault_action", {},
                alternatives=(("vault_action", {"action": "retry"}),))])
            out = planner.PlanExecutor(
                executor_fn=fake,
                progress_path=os.path.join(self.home, "p.json")).run(plan)
            self.assertEqual(out["passed"], 0)
            self.assertEqual(out["results"]["a"].error_kind, kind)
            self.assertEqual(len(calls), 1)

    def test_router_convert_output_arg_and_copy_chain_path(self):
        plan = planner.router.route(
            "copy all images from pictures to desktop and convert to png")
        self.assertIsNotNone(plan)
        convert = [s for s in plan.steps if s.tool == "convert_file"][0]
        self.assertEqual(convert.args.get("output"), "desktop")
        self.assertNotIn("output_dir", convert.args)
        seen = {}

        def fake(tool, args, timeout):
            seen[tool] = args
            if tool == "copy_all_images":
                return (f"✅ Copied 1 image(s) {self.home}/Pictures "
                        f"-> {self.home}/Desktop\n"
                        f"{self.home}/Desktop/pic.jpg")
            return "Converted ✅ /x/pic.png"

        out = planner.PlanExecutor(
            executor_fn=fake,
            progress_path=os.path.join(self.home, "p.json")).run(plan)
        self.assertEqual(out["passed"], 2)
        self.assertEqual(seen["convert_file"]["path"],
                         os.path.join(self.home, "Desktop", "pic.jpg"))

    def test_instant_chain_never_hits_tool(self):
        calls = []

        def fake(tool, args, timeout):
            calls.append((tool, args))
            return "opened"

        plan = planner.router.route("what time is it and then open vlc")
        self.assertIsNotNone(plan)
        out = planner.PlanExecutor(
            executor_fn=fake,
            progress_path=os.path.join(self.home, "p.json")).run(plan)
        self.assertEqual(out["passed"], 2)
        self.assertEqual([c[0] for c in calls], ["desktop_action"])


class PiAndPermissions(ChiefBase):
    def test_pi_delegate_consumes_approval(self):
        ran = []
        delegate = planner.PiDelegate(
            enabled=True, runner=lambda task: ran.append(task) or "pi done")
        out = delegate.run("refactor module")
        self.assertIn("CONFIRM_REQUIRED", out)
        self.assertEqual(ran, [])
        self.assertTrue(
            harness.perms.approve_pending_from_transcript("yes"))
        self.assertEqual(delegate.run("refactor module"), "pi done")
        self.assertEqual(ran, ["refactor module"])
        # approval was consumed: next run asks again
        self.assertIn("CONFIRM_REQUIRED", delegate.run("refactor module"))
        self.assertEqual(len(ran), 1)

    def test_permission_transcript_off_phrases(self):
        for phrase in ("permissions off", "Grim, permissions off please",
                       "turn off full access", "please turn off session allow",
                       "revoke full access", "disable session allow",
                       "full access off please", "set permissions to once",
                       "go back to confirm each time", "ask me every time",
                       "confirm each time please"):
            p = Permissions()
            p.session_allow = True
            result = p.mode_from_transcript(phrase)
            self.assertIsNotNone(result, phrase)
            self.assertFalse(p.session_allow, phrase)
            self.assertIn("ONCE", result, phrase)
        for phrase in ("do not turn off full access",
                       "is full access off?", "he said permissions off",
                       "never disable full access"):
            p = Permissions()
            p.session_allow = True
            self.assertIsNone(p.mode_from_transcript(phrase), phrase)
            self.assertTrue(p.session_allow, phrase)


class MetricsShape(ChiefBase):
    def test_corrupt_shapes_never_crash(self):
        path = os.path.join(self.home, "metrics.json")
        with open(path, "w") as f:
            json.dump({"a": {"count": "bad", "ok": [1], "fail": None,
                             "total_ms": "x", "last_ms": True,
                             "last_at": {}},
                       "b": "not-a-dict",
                       "c": {"count": 2, "ok": 5, "fail": 5,
                             "total_ms": -10, "last_ms": 1e99}}, f)
        m = Metrics(path=path)
        summary = m.summary()
        self.assertNotIn("b", summary)
        self.assertEqual(summary["c"]["count"], 10)  # ok+fail clamped in
        m.record("a", True, float("nan"))
        m.record("a", False, "bad")
        m.record(None, True, float("inf"))
        self.assertEqual(m.summary()["a"]["count"], 2)
        self.assertIn("Harness:", m.spoken())
        # top-level non-dict shape
        with open(path, "w") as f:
            json.dump([1, 2, 3], f)
        self.assertEqual(Metrics(path=path).summary(), {})


if __name__ == "__main__":
    unittest.main(verbosity=1)
