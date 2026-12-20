"""Harness v2: planner/router/undo/chain/parallel/recovery/metrics."""
import os, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("GRIM_DATA_DIR", tempfile.mkdtemp(prefix="grim-v2-"))

from core import harness, planner
from core.state import Metrics, SessionContext, UndoLog

class Router(unittest.TestCase):
    def test_volume_brightness(self):
        p = planner.router.route("set volume to 50")
        self.assertEqual(p.steps[0].args["target"], "50")
        p = planner.router.route("volume up 5")
        self.assertEqual(p.steps[0].args["target"], "+5%")
        p = planner.router.route("brightness 60%")
        self.assertEqual(p.steps[0].tool, "system_action")
    def test_multi_open_parallel_wave(self):
        p = planner.router.route("open vlc and freebuff and mousepad")
        self.assertEqual(len(p.steps), 3)
        self.assertEqual(len(p.waves()), 1)  # independent = one wave
    def test_sequential_and_then(self):
        p = planner.router.route("open vlc and then set volume to 40")
        self.assertEqual(len(p.waves()), 2)
    def test_folder_reminder_time_undo(self):
        self.assertEqual(planner.router.route(
            "create folder grim test").steps[0].tool, "file_action")
        self.assertEqual(planner.router.route(
            "remind me in 5 minutes to unplug").steps[0].tool, "reminder")
        self.assertIn("Mirza, it's", planner.route_and_run("what time is it"))
        self.assertEqual(planner.router.route("undo").steps[0].tool, "undo_last")
    def test_empty_trash_no_confirm_session_full(self):
        # Hard rule: empty trash never always-confirms; only
        # shutdown/restart/pay do. ONCE still asks once.
        for t in ("empty the trash", "empty trash", "empty_trash",
                  "please clear the trash"):
            self.assertEqual(planner.harness.classify_task(t),
                             "empty_trash", t)
        self.assertEqual(planner.harness.classify_task(
            "what does empty trash do"), "shell_task")
        from core.permissions import Permissions
        perms = Permissions(); perms.session_allow = True
        self.assertFalse(perms.needs_confirm("empty_trash"))
        self.assertTrue(perms.needs_confirm("system_shutdown"))
        self.assertTrue(perms.needs_confirm("pay"))
        # ONCE asks, FULL does not -- stub disk load, never touch
        # the real permissions file.
        perms.session_allow = False
        perms._load = lambda: False
        self.assertTrue(perms.needs_confirm("empty_trash"))
        perms._load = lambda: True
        self.assertFalse(perms.needs_confirm("empty_trash"))
        self.assertTrue(perms.needs_confirm("system_restart"))
        # Agent tool description carries bounds-proof + 29-dept wording
        src = open(os.path.join(os.path.dirname(__file__), "..",
                                "agent.py")).read()
        self.assertIn("bounds:bx,by,w,h", src)
        self.assertIn("29-department", src)
        self.assertNotIn("30-department", src)
    def test_fallback_none(self):
        self.assertIsNone(planner.router.route("tell me a joke"))
        self.assertIsNone(planner.router.route("delete everything important"))

class Planner(unittest.TestCase):
    def test_chain_typed_result(self):
        seen = {}
        def fake(tool, args, timeout):
            seen[tool] = args
            return "biggest: /home/agent/Videos/m.mp4" if tool == "file_action" else "playing"
        plan = planner.router.route("find biggest file and play it")
        out = planner.PlanExecutor(executor_fn=fake).run(plan)
        self.assertEqual(out["passed"], 2)
        self.assertIn("/home/agent/Videos/m.mp4", seen["shell_task"]["task"])
    def test_unresolved_ref_fails_honest(self):
        plan = planner.Plan("x", [planner.Step("a", "shell_task",
                                               {"task": "vlc $nope.path"})])
        out = planner.PlanExecutor(
            executor_fn=lambda *a: "ok").run(plan)
        self.assertEqual(out["passed"], 0)
    def test_alternative_strategy(self):
        calls = []
        def fake(tool, args, timeout):
            calls.append(tool)
            return "ERROR: first failed" if len(calls) == 1 else "ok done"
        plan = planner.Plan("x", [planner.Step(
            "a", "file_action", {"action": "open", "target": "desktop"},
            alternatives=(("desktop_action",
                           {"action": "launch", "target": "files"}),))])
        out = planner.PlanExecutor(executor_fn=fake).run(plan)
        self.assertEqual(out["passed"], 1)
        self.assertEqual(calls, ["file_action", "desktop_action"])
    def test_verify_postcondition(self):
        plan = planner.Plan("x", [planner.Step(
            "a", "file_action", {}, verify=lambda r: "file missing")])
        out = planner.PlanExecutor(
            executor_fn=lambda *a: "done").run(plan)
        self.assertEqual(out["passed"], 0)
        self.assertIn("VERIFY FAILED", out["results"]["a"].text)
    def test_dependency_skip_and_cycle(self):
        plan = planner.Plan("x", [
            planner.Step("a", "file_action", {}),
            planner.Step("b", "file_action", {}, depends_on=("a",))])
        out = planner.PlanExecutor(
            executor_fn=lambda *a: "ERROR: boom").run(plan)
        self.assertEqual(out["passed"], 0)
        self.assertIn("skipped", out["results"]["b"].text)
        cyc = planner.Plan("x", [planner.Step("a", "t", {}, ("b",)),
                                 planner.Step("b", "t", {}, ("a",))])
        with self.assertRaises(ValueError):
            cyc.waves()
    def test_parallel_timing_and_cancel(self):
        def slow(tool, args, timeout):
            time.sleep(0.35); return "opened"
        plan = planner.router.route("open vlc and mousepad and freebuff")
        t0 = time.monotonic()
        out = planner.PlanExecutor(executor_fn=slow).run(plan)
        self.assertEqual(out["passed"], 3)
        self.assertLess(time.monotonic() - t0, 0.9)
        ex = planner.PlanExecutor(executor_fn=slow); ex.cancel()
        out = ex.run(plan)
        self.assertEqual(out["passed"], 0)
    def test_permission_never_auto_retry(self):
        calls = []
        def fake(tool, args, timeout):
            calls.append(tool); return "CONFIRM_REQUIRED: ask Mirza"
        plan = planner.Plan("x", [planner.Step(
            "a", "shell_task", {"task": "shutdown"},
            alternatives=(("shell_task", {"task": "reboot"}),))])
        out = planner.PlanExecutor(executor_fn=fake).run(plan)
        self.assertEqual(len(calls), 1)
        self.assertEqual(out["results"]["a"].error_kind, "permission")

class Recovery(unittest.TestCase):
    def test_taxonomy(self):
        cases = {
            "ERROR: gnome-screenshot not installed": "missing_dep",
            "ERROR: no app matching xyz, candidates: a, b": "app_not_found",
            "ERROR: element not found in snapshot": "element_not_found",
            "CONFIRM_REQUIRED: x": "permission",
            "ERROR: network connection failed 503": "network",
            "ERROR: protected path refused": "protected",
            "ERROR: timed out after 5s": "timeout",
        }
        for text, kind in cases.items():
            self.assertEqual(planner.classify_error(text)[0], kind, text)

class State(unittest.TestCase):
    def test_metrics(self):
        with tempfile.TemporaryDirectory() as d:
            m = Metrics(path=os.path.join(d, "m.json"))
            m.record("file_action", True, 10); m.record("file_action", False, 30)
            s = m.summary()["file_action"]
            self.assertEqual((s["count"], s["success_pct"], s["avg_ms"]),
                             (2, 50.0, 20.0))
            self.assertEqual(oct(os.stat(os.path.join(d, "m.json")).st_mode)[-3:], "600")
    def test_context_pronouns(self):
        c = SessionContext()
        c.update(last_folder="desktop/grim 5.0", last_file="desktop/a.txt")
        self.assertIn("desktop/a.txt", c.resolve_pronouns("rename it"))
        self.assertIn("grim 5.0", c.resolve_pronouns("open that folder"))
    def test_undo_log_inverse(self):
        with tempfile.TemporaryDirectory() as d:
            u = UndoLog(path=os.path.join(d, "u.json"))
            u.record_from_tool("file_action",
                {"action": "rename", "target": "desktop/a", "dest": "desktop/b"})
            e = u.peek()
            # Chief contract: stored inverses carry RESOLVED absolute
            # paths only, never the raw friendly form.
            from core.state import resolve_friendly_path
            self.assertEqual(e["args"], {
                "action": "move",
                "target": resolve_friendly_path("desktop/b"),
                "dest": resolve_friendly_path("desktop/a")})
            self.assertTrue(os.path.isabs(e["args"]["target"]))
            u.record_from_tool("file_action",
                {"action": "trash", "target": "/home/x/Desktop/c.txt"})
            self.assertIn("Trash/files/c.txt", u.peek()["args"]["target"])
    def test_undo_last_executes_and_pops(self):
        from core.state import undo_log
        undo_log.clear()
        undo_log.record("mkdir", "file_action",
                        {"action": "trash", "target": "desktop/x"}, "undo mkdir x")
        out = planner.undo_last(executor_fn=lambda t, a: "trashed ok")
        self.assertIn("Undone", out)
        self.assertEqual(len(undo_log), 0)
        self.assertIn("Nothing to undo", planner.undo_last())

class PiDelegate(unittest.TestCase):
    def test_disabled_default(self):
        self.assertIn("disabled", planner.PiDelegate(enabled=False).run("code x"))
    def test_enabled_no_runner_honest(self):
        harness.perms.session_allow = True
        try:
            out = planner.PiDelegate(enabled=True).run("refactor module")
            self.assertIn("no RPC runner", out)
        finally:
            harness.perms.session_allow = False

class Integration(unittest.TestCase):
    def test_execute_tool_records_metrics_context_undo(self):
        harness.register_tool("v2_probe", lambda **kw: "probe ok",
                              permission_action="")
        harness.perms.session_allow = True
        try:
            out = harness.execute_tool("v2_probe")
        finally:
            harness.perms.session_allow = False
        self.assertEqual(out, "probe ok")
        self.assertIn("v2_probe", planner.metrics.summary())
        self.assertIn("Harness:", planner.harness_status())

if __name__ == "__main__":
    unittest.main(verbosity=1)
