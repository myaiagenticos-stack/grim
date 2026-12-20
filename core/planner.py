"""Grim harness v2 planner ♾️💀 — deep upgrade over core.harness.

Layers (all behind the SAME single permission gate; every step runs
through harness.execute_tool, so approval-hash binding, anti-loop,
protected paths and always-confirm shutdown/restart/pay apply):
- IntentRouter: instant local commands, no model roundtrip.
- Planner/Executor: multi-step DAG, dependency waves, independent
  steps in parallel, max 2 strategies/step, verify post-condition,
  typed results + $step.field chaining, timeout/cancel.
- Recovery taxonomy: classify a failure -> exact strategy/reason.
- Pi delegate: OPTIONAL, disabled by default, pinned, gated stub.
"""
import concurrent.futures as cf
import datetime
import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field

from core import harness
from core.island_events import presentation_for_tool
from core.state import (PlanProgress, context, metrics, plan_progress,
                        undo_log, suppress_undo, restore_undo)

# ------------------------------------------------------------- typed result
@dataclass
class TypedResult:
    step_id: str
    tool: str
    ok: bool
    text: str = ""
    data: dict = field(default_factory=dict)
    ms: float = 0.0
    error_kind: str = ""
    resumed: bool = False   # completed in an earlier run, skipped now

    def field_value(self, name):
        if name in self.data:
            return self.data[name]
        if name in ("text", "result"):
            return self.text
        if name == "path":
            m = re.search(r"(/home/[^\s'\"\)]+|~/[^\s'\"\)]+)", self.text)
            return m.group(1) if m else ""
        if name == "first_line":
            lines = [ln.strip() for ln in self.text.splitlines() if ln.strip()]
            return lines[0] if lines else ""
        return ""

def _extract_data(tool, kwargs, text) -> dict:
    data = {}
    if tool in ("copy_all_images", "copy_many"):
        # Header is "Copied N image(s) <src> -> <dst>"; the copied
        # files follow one per line. $copy.path must be the first
        # COPIED file — never the source folder (convert would fail
        # on a directory) and never the destination folder.
        copied = [ln.strip() for ln in (text or "").splitlines()[1:]
                  if ln.strip().startswith("/")]
        if copied:
            data["path"] = copied[0]
            data["paths"] = copied
        return data
    paths = re.findall(r"(/home/[^\s'\"\)\]]+|~/[^\s'\"\)\]]+)", text or "")
    if paths:
        data["path"] = paths[0]
        data["paths"] = paths
    if tool == "file_action" and str((kwargs or {}).get("action")) in (
            "biggest", "find", "list", "recent"):
        # biggest/find output lines usually "size  path" or bare path
        for line in (text or "").splitlines():
            m = re.search(r"(/home/\S+|~/\S+|"
                          r"(?:Desktop|Downloads|Documents|Pictures|Music|"
                          r"Videos)/\S+)", line)
            if m:
                data.setdefault("path", m.group(1))
                break
    return data

# ---------------------------------------------------------------- recovery
RECOVERY_KINDS = ("missing_dep", "app_not_found", "element_not_found",
                  "permission", "password", "skipped", "network",
                  "protected", "anti_loop", "timeout", "unknown")

def classify_error(text) -> tuple:
    """-> (kind, exact spoken reason + strategy).

    Order matters (chief audit A): PASSWORD/CONFIRM/SKIP first
    (waiting/honest-skip, never success, never auto-retry), then
    anti-loop, then PROTECTED before missing/network (a protected
    path that is also "missing"/"blocked" must never trigger a
    self-heal install or network retry), then timeout, element,
    app, missing-dep (specific phrases only — bare "missing" used
    to swallow element/app failures), network, permission."""
    t = str(text or "")
    low = t.lower()
    if t.startswith("PASSWORD_REQUIRED"):
        return "password", "Waiting for Mirza's password — exact action only."
    if t.startswith("CONFIRM_REQUIRED") or "permission needed" in low:
        return "permission", "Waiting for Mirza's yes — exact action only."
    if t.startswith(("SKIP:", "SKIP ")):
        return "skipped", ("Skipped (unavailable here), not a success: "
                           + harness.scrub_text(t, 140))
    if "stop retrying" in low:
        return "anti_loop", "Same call failed twice; changing method."
    if any(k in low for k in ("protected", "refused", "blocked:")):
        return "protected", harness.scrub_text(t, 160)
    if any(k in low for k in ("timed out", "timeout")):
        return "timeout", "Step timed out; not retrying blindly."
    if any(k in low for k in ("no element", "element not found",
                              "element missing", "missing element",
                              "not in snapshot", "no window matching",
                              "at-spi", "accessibility")):
        return "element_not_found", ("Element not in snapshot — "
                                     "re-snapshot, then click by name.")
    if any(k in low for k in ("no app", "app not found", "could not find app",
                              "no match for", "candidates")):
        return "app_not_found", ("App not found — fuzzy candidates: "
                                 + harness.scrub_text(t, 160))
    if any(k in low for k in ("not installed", "missing dependency",
                              "missing tool", "missing package",
                              "no such file or directory: '",
                              "command not found", "grim-helper is not")):
        return "missing_dep", ("Missing dependency — self-heal install, "
                               "then retry once. " + harness.scrub_text(t, 140))
    if any(k in low for k in ("network", "connection", "dns", "429",
                              "502", "503", "captcha")):
        return "network", "Network/blocked — backoff retry, then report."
    if "permission denied" in low:
        return "permission", harness.scrub_text(t, 160)
    return "unknown", harness.scrub_text(t, 160)

# -------------------------------------------------------------------- step
@dataclass
class Step:
    id: str
    tool: str
    args: dict = field(default_factory=dict)
    depends_on: tuple = ()
    alternatives: tuple = ()       # tuple of (tool, args) max 1 extra
    verify: object = None          # callable(TypedResult)->bool|str
    timeout: float = 120.0
    label: str = ""

@dataclass
class Plan:
    goal: str
    steps: list = field(default_factory=list)
    source: str = "planner"        # router | planner | chain

    def validate(self):
        """Raise ValueError on duplicate/empty step ids, unknown or
        self dependencies, malformed alternatives. Duplicate ids
        used to silently overwrite each other's results and make
        $step.field chaining ambiguous."""
        if not isinstance(self.steps, (list, tuple)):
            raise ValueError("plan steps must be a list")
        ids = []
        for step in self.steps:
            if not str(getattr(step, "id", "") or "").strip():
                raise ValueError("plan step with empty id")
            if not str(getattr(step, "tool", "") or "").strip():
                raise ValueError(f"plan step {step.id!r} with empty tool")
            if not isinstance(step.args, dict):
                raise ValueError(f"plan step {step.id!r} args must be a dict")
            ids.append(step.id)
            for alt in step.alternatives or ():
                if not (isinstance(alt, (tuple, list)) and len(alt) == 2
                        and isinstance(alt[1], dict)):
                    raise ValueError(
                        f"plan step {step.id!r} malformed alternative {alt!r}")
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"plan has duplicate step ids: {dupes}")
        known = set(ids)
        for step in self.steps:
            for dep in step.depends_on or ():
                if dep == step.id:
                    raise ValueError(f"plan step {step.id!r} depends on itself")
                if dep not in known:
                    raise ValueError(
                        f"plan step {step.id!r} depends on unknown step {dep!r}")
        return self

    def fingerprint(self) -> str:
        """Stable identity of the step graph (goal wording excluded,
        so a confirm-retry with paraphrased goal still resumes)."""
        def stable_args(args):
            # Instant-reply text changes every minute; it must not
            # change the plan identity or resume would never match.
            return {k: ("<instant>" if k == "_instant_reply" else v)
                    for k, v in (args or {}).items()}
        payload = [{"id": st.id, "tool": st.tool,
                    "args": stable_args(st.args),
                    "depends_on": list(st.depends_on or ()),
                    "alternatives": [[t, stable_args(a)]
                                     for t, a in (st.alternatives or ())]}
                   for st in self.steps]
        return hashlib.sha256(json.dumps(
            payload, sort_keys=True, default=str).encode()).hexdigest()

    def waves(self):
        """Dependency waves; steps in one wave are independent."""
        self.validate()
        done, remaining, waves = set(), list(self.steps), []
        while remaining:
            wave = [s for s in remaining
                    if all(d in done for d in s.depends_on)]
            if not wave:
                raise ValueError("plan has a dependency cycle / missing dep: "
                                 + ", ".join(s.id for s in remaining))
            waves.append(wave)
            done.update(s.id for s in wave)
            remaining = [s for s in remaining if s not in wave]
        return waves

_REF = re.compile(r"\$([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)")

def _resolve_refs(value, results: dict):
    if isinstance(value, str):
        def sub(m):
            r = results.get(m.group(1))
            return str(r.field_value(m.group(2))) if r else m.group(0)
        return _REF.sub(sub, value)
    if isinstance(value, dict):
        return {k: _resolve_refs(v, results) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_resolve_refs(v, results) for v in value]
    return value

class PlanExecutor:
    """Executes a Plan through harness.execute_tool (single gate).
    executor_fn injectable for tests; cancel_event stops new waves.

    Resume/idempotent (chief audit A): each completed step is
    persisted immediately (core.state.PlanProgress, keyed by plan
    fingerprint). A confirm-retry of the same plan SKIPS done steps
    and runs only the pending/failed remainder — done side effects
    (mkdir/copy/reminder/open) never repeat. Progress clears when
    the whole plan passes, and expires after 1h."""
    def __init__(self, executor_fn=None, max_workers=4, sleep=time.sleep,
                 resume=True, progress=None, progress_path=None):
        self._exec = executor_fn or (
            lambda tool, args, timeout: harness.execute_tool(
                tool, timeout=timeout, **args))
        self.max_workers = max(1, int(max_workers))
        self._sleep = sleep
        self.cancel_event = threading.Event()
        self.resume = bool(resume)
        self._progress = progress or (
            PlanProgress(path=progress_path) if progress_path
            else plan_progress)

    def cancel(self):
        self.cancel_event.set()

    def _run_one(self, step: Step, results: dict, progress_cb=None) -> TypedResult:
        # Instant-reply steps (router time) never hit a tool, even
        # inside a chain ("what time is it and then open vlc").
        if isinstance(step.args, dict) and "_instant_reply" in step.args:
            return TypedResult(step.id, step.tool, True,
                               str(step.args["_instant_reply"]))
        strategies = [(step.tool, step.args)] + list(step.alternatives)[:1]
        last = None
        for attempt, (tool, raw_args) in enumerate(strategies):
            args = _resolve_refs(dict(raw_args or {}), results)
            # unresolved chain ref = honest fail, never run with $ref
            if _REF.search(str(args)):
                return TypedResult(step.id, tool, False,
                    f"ERROR: chain reference unresolved in {args} "
                    "(previous step gave no value)", error_kind="unknown")
            started = time.monotonic()
            try:
                text = str(self._exec(tool, args, step.timeout))
            except Exception as e:
                text = f"ERROR: {tool} raised {type(e).__name__}: {e}"
            ms = (time.monotonic() - started) * 1000
            # SKIP/PASSWORD/CONFIRM are never success.
            ok = not harness.is_error_result(text) and not text.startswith(
                ("CONFIRM_REQUIRED", "PASSWORD_REQUIRED", "SKIP:", "SKIP "))
            kind, reason = ("", "") if ok else classify_error(text)
            result = TypedResult(step.id, tool, ok, text,
                                 _extract_data(tool, args, text), ms, kind)
            if ok and step.verify is not None:
                try:
                    verdict = step.verify(result)
                except Exception as e:
                    verdict = f"verify raised {e}"
                if verdict is not True:
                    result.ok = False
                    result.error_kind = "unknown"
                    result.text += f" | VERIFY FAILED: {verdict}"
                    kind, reason = "unknown", str(verdict)
            if result.ok:
                context.note_tool(tool, args)
                if progress_cb is not None:
                    progress_cb(result)
                return result
            last = result
            # recovery: network backoff before alternative; permission,
            # password, skipped, protected and anti-loop never
            # auto-retry (Mirza / safety / unavailability decides)
            if kind in ("permission", "password", "skipped",
                        "protected", "anti_loop"):
                break
            if kind == "network" and attempt == 0 and len(strategies) > 1:
                self._sleep(1.0)
            if kind == "element_not_found" and attempt == 0:
                try:
                    self._exec("desktop_snapshot", {}, 30)
                except Exception:
                    pass
        return last

    def run(self, plan: Plan) -> dict:
        total = len(plan.steps) if isinstance(
            getattr(plan, "steps", None), (list, tuple)) else 0
        try:
            waves = plan.waves()
        except ValueError as e:
            # Invalid plan (duplicate ids/cycle/bad dep) is an honest
            # spoken ERROR, never an exception crashing the voice turn.
            spoken = f"ERROR: invalid plan '{plan.goal}': {e}. Nothing was run."
            harness.bus.emit_island("error", f"Plan {plan.goal}"[:80],
                                    str(e)[:120], state="error",
                                    progress=100, done=0, total=total,
                                    call_id="plan", tool="plan_task",
                presentation=presentation_for_tool("plan_task", {}))
            return {"goal": plan.goal, "passed": 0, "total": total,
                    "results": {}, "spoken": spoken, "resumed": 0}
        fingerprint = plan.fingerprint() if self.resume else ""
        results: dict[str, TypedResult] = {}
        resumed = 0
        if self.resume and total:
            done = self._progress.get_done(fingerprint)
            for step in plan.steps:
                saved = done.get(step.id)
                if saved and saved.get("ok") is True:
                    results[step.id] = TypedResult(
                        step.id, str(saved.get("tool") or step.tool), True,
                        str(saved.get("text") or ""),
                        saved.get("data") if isinstance(
                            saved.get("data"), dict) else {},
                        float(saved.get("ms") or 0), "", resumed=True)
                    resumed += 1

        def progress_cb(result):
            if self.resume:
                self._progress.record_done(
                    fingerprint, plan.goal, result.step_id,
                    {"tool": result.tool, "ok": True,
                     "text": harness.scrub_text(result.text, 500),
                     "data": result.data, "ms": result.ms})

        for wi, wave in enumerate(waves):
            if self.cancel_event.is_set():
                break
            runnable = []
            for step in wave:
                if step.id in results:
                    continue  # done in an earlier run: skip (idempotent)
                failed_deps = [d for d in step.depends_on
                               if d in results and not results[d].ok]
                if failed_deps:
                    results[step.id] = TypedResult(
                        step.id, step.tool, False,
                        f"ERROR: skipped, dependency {failed_deps} failed",
                        error_kind="unknown")
                else:
                    runnable.append(step)
            if len(runnable) == 1:
                r = self._run_one(runnable[0], results, progress_cb)
                results[r.step_id] = r
            elif runnable:
                with cf.ThreadPoolExecutor(
                        max_workers=min(self.max_workers, len(runnable))) as ex:
                    futs = {ex.submit(self._run_one, s, dict(results),
                                      progress_cb): s
                            for s in runnable}
                    for fut in cf.as_completed(futs):
                        r = fut.result()
                        results[r.step_id] = r
            done_count = len(results)
            harness.bus.emit_island(
                "system", f"Plan {plan.goal}"[:80],
                f"{done_count}/{total} steps", state="working",
                progress=int(done_count * 100 / total) if total else 100,
                done=done_count, total=total, call_id="plan", tool="plan_task",
                presentation=presentation_for_tool("plan_task", {}))
        passed = [r for r in results.values() if r.ok]
        failed = [r for r in results.values() if not r.ok]
        if self.resume and total and len(passed) == total and not failed:
            self._progress.clear(fingerprint)  # done: next run is fresh
        lines = [f"Plan '{plan.goal}': {len(passed)}/{total} steps passed."]
        if resumed:
            lines[0] += f" Resumed: {resumed} already-done step(s) skipped."
        for s in plan.steps:
            r = results.get(s.id)
            if r is None:
                lines.append(f"⏭️ {s.id} ({s.tool}): not run (cancelled)")
            elif r.ok:
                tag = " (already done, skipped)" if r.resumed else ""
                lines.append(f"✅ {s.id} ({r.tool}){tag}: "
                             f"{harness.scrub_text(r.text, 160)}")
            else:
                kind, reason = classify_error(r.text)
                lines.append(f"❌ {s.id} ({r.tool}) [{kind}]: {reason}")
        harness.bus.emit_island(
            "error" if failed else "system", f"Plan {plan.goal}"[:80],
            f"{len(passed)}/{total} passed",
            state="error" if failed else "done", progress=100,
            done=len(passed), total=total, call_id="plan", tool="plan_task",
                presentation=presentation_for_tool("plan_task", {}))
        return {"goal": plan.goal, "passed": len(passed), "total": total,
                "results": results, "spoken": "\n".join(lines),
                "resumed": resumed}

# ------------------------------------------------------------- intent router
def _clean_app(name: str) -> str:
    return re.sub(r"\s+(app|application|browser|player)$", "",
                  name.strip().lower()).strip()

class IntentRouter:
    """Instant local commands -> Plan, no model roundtrip. Returns
    None when unsure: model fallback, never guess a destructive act."""
    def route(self, text: str):
        raw = context.resolve_pronouns(str(text or "").strip())
        t = re.sub(r"^(grim|hey grim)[, ]+", "", raw, flags=re.I).strip()
        low = t.lower().rstrip(".!?")
        if not low:
            return None
        # multi open: "open vlc and freebuff and mousepad" -> parallel
        m = re.fullmatch(r"open (.+)", low)
        if m and " and " in m.group(1) and not re.search(
                r"folder|tab|window|youtube|settings|\bthen\b", m.group(1)):
            apps = [_clean_app(a) for a in re.split(r"\s+and\s+|,\s*",
                                                    m.group(1)) if a.strip()]
            if 2 <= len(apps) <= 6:
                return Plan(t, [Step(f"open_{i+1}", "desktop_action",
                        {"action": "launch", "target": a},
                        label=f"open {a}") for i, a in enumerate(apps)],
                        source="router")
        # chained known patterns
        if re.search(r"biggest.*(play|vlc)|play.*biggest", low):
            return Plan(t, [
                Step("biggest", "file_action",
                     {"action": "biggest", "target": "home"}),
                Step("play", "shell_task",
                     {"task": "vlc $biggest.path"},
                     depends_on=("biggest",))], source="chain")
        if re.search(r"(copy|move) (all )?(images|pictures).*(convert|png|webp)",
                     low):
            fmt = "webp" if "webp" in low else "png"
            return Plan(t, [
                Step("copy", "copy_all_images",
                     {"source_dir": "pictures", "dest": "desktop"}),
                Step("convert", "convert_file",
                     {"path": "$copy.path", "target_format": fmt,
                      "output": "desktop"}, depends_on=("copy",))],
                source="chain")
        # sequential "X and then Y" of routable singles
        parts = re.split(r"\s+and then\s+|\s+then\s+", low)
        if len(parts) > 1:
            plans = [self._single(p) for p in parts]
            if all(plans):
                steps, prev = [], None
                for i, p in enumerate(plans):
                    for s in p.steps:
                        s.id = f"s{i+1}_{s.id}"
                        s.depends_on = (prev,) if prev else ()
                        steps.append(s)
                        prev = s.id
                return Plan(t, steps, source="router")
        return self._single(low, original=t)

    def _single(self, low, original=None):
        t = original or low
        def plan(tool, args, sid="step1"):
            return Plan(t, [Step(sid, tool, args)], source="router")
        m = re.fullmatch(r"(?:set )?volume (?:to )?(\d{1,3})%?", low)
        if m:
            return plan("desktop_action",
                        {"action": "volume", "target": m.group(1)})
        m = re.fullmatch(r"volume (up|down)(?: (\d{1,3})%?)?", low)
        if m:
            amt = int(m.group(2) or 5)
            sign = "+" if m.group(1) == "up" else "-"
            return plan("desktop_action",
                        {"action": "volume", "target": f"{sign}{amt}%"})
        m = re.fullmatch(r"(?:set )?brightness (?:to )?(\d{1,3})%?", low)
        if m:
            return plan("system_action",
                        {"action": "brightness", "target": m.group(1)})
        m = re.fullmatch(r"open (?:the )?(.+?) folder", low)
        if m:
            return plan("file_action",
                        {"action": "open", "target": m.group(1).strip()})
        m = re.fullmatch(r"(?:create|make) (?:a )?folder (?:named |called )?"
                         r"(.+?)(?: on (?:the )?desktop)?", low)
        if m:
            name = m.group(1).strip()
            return plan("file_action",
                        {"action": "mkdir", "target": f"desktop/{name}"})
        m = re.fullmatch(r"close (?:the )?(.+?)(?: window)?", low)
        if m and m.group(1) not in ("all folders", "folders"):
            return plan("desktop_action",
                        {"action": "close", "target": m.group(1).strip()})
        if low in ("close all folders", "close folders"):
            return plan("desktop_action", {"action": "close_all_folders"})
        m = re.fullmatch(r"open (.+)", low)
        if m and not re.search(r"http|www\.|\.com|youtube|settings|tab|window",
                               m.group(1)):
            return plan("desktop_action",
                        {"action": "launch",
                         "target": _clean_app(m.group(1))})
        m = re.fullmatch(r"remind me (?:in|after) (.+?) to (.+)", low)
        if m:
            return plan("reminder", {"text": m.group(2).strip(),
                                     "when": m.group(1).strip()})
        if low in ("what time is it", "time", "what is the time",
                   "what's the time"):
            now = datetime.datetime.now().strftime("%I:%M %p, %A %d %B")
            return Plan(t, [Step("time", "harness_status",
                                 {"_instant_reply": now})], source="router")
        if low in ("undo", "undo that", "undo last", "undo last action"):
            return plan("undo_last", {})
        if low in ("harness status", "how are you performing",
                   "tool metrics", "status"):
            return plan("harness_status", {})
        return None

router = IntentRouter()

def route_and_run(text, executor=None) -> str | None:
    """Instant path: route -> execute -> spoken. None = model fallback."""
    plan = router.route(text)
    if plan is None:
        return None
    # instant-reply steps never hit a tool
    if len(plan.steps) == 1 and "_instant_reply" in plan.steps[0].args:
        return f"Mirza, it's {plan.steps[0].args['_instant_reply']}."
    return (executor or PlanExecutor()).run(plan)["spoken"]

# ---------------------------------------------------------------- undo/status
def undo_last(executor_fn=None) -> str:
    """Claim the newest inverse ATOMICALLY (parallel undos can never
    execute the same entry), validate expiry + identity + path
    safety, execute suppressed (undo is never itself recorded).
    Failure/CONFIRM restores the entry for retry; an expired or
    identity-replaced entry is dropped, never executed."""
    entry = undo_log.claim()
    if entry is None:
        return "Nothing to undo, Mirza. Undo log is empty."
    refusal = undo_log.validate(entry)
    if refusal:
        return (f"Undo refused ({entry.get('label', '')}): {refusal}. "
                "Entry dropped, nothing was changed.")
    run = executor_fn or (lambda tool, args: harness.execute_tool(tool, **args))
    token = suppress_undo()
    try:
        result = str(run(entry["tool"], dict(entry["args"])))
    except Exception as e:
        result = f"ERROR: undo raised {type(e).__name__}: {e}"
    finally:
        restore_undo(token)
    if harness.is_error_result(result) or result.startswith(
            ("CONFIRM_REQUIRED", "PASSWORD_REQUIRED")):
        undo_log.push_back(entry)
        return (f"Undo failed ({entry['label']}): "
                f"{harness.scrub_text(result, 180)} Entry kept for retry.")
    return f"Undone: {entry['label']}. {harness.scrub_text(result, 140)}"

def harness_status() -> str:
    return (metrics.spoken() + " " + context.summary()
            + f" Undo entries: {len(undo_log)}. "
            f"Tools registered: {len(harness.list_tools())}. "
            f"Permission: {harness.perms.status()}.")

# ------------------------------------------------------------- Pi delegate
PI_PINNED_VERSION = "1.10.0"  # researched 2026-12-18; pin, breaking minors

class PiDelegate:
    """OPTIONAL slow-coding delegate. Disabled by default
    (GRIM_PI_DELEGATE=1 to enable), pinned version, Grim gate first.
    Bridge stub: never installs anything, never runs ungated."""
    def __init__(self, enabled=None, runner=None):
        self.enabled = (os.environ.get("GRIM_PI_DELEGATE") == "1"
                        if enabled is None else bool(enabled))
        self._runner = runner  # injectable RPC runner for tests

    def run(self, task: str) -> str:
        if not self.enabled:
            return ("Pi delegate is disabled (default). Grim custom "
                    "harness handles this directly. Enable with "
                    "GRIM_PI_DELEGATE=1 + pinned pi "
                    f"{PI_PINNED_VERSION} for slow coding only.")
        kind = harness.classify_task(task)
        key = harness._approval_key("pi_delegate", {"task": task})
        harness._consume_island_answers()
        # Consume Mirza's bound yes for THIS exact task first —
        # otherwise a confirmed delegate re-asks forever and the
        # approval is never spent (chief audit A).
        approved = harness.perms.consume_approval(key)
        if not approved and harness.perms.needs_confirm(kind):
            harness.perms.request_approval(key)
            return (f"CONFIRM_REQUIRED: pi_delegate ({kind}) in "
                    f"{harness.perms.status()} mode. Ask Mirza to say yes.")
        if self._runner is None:
            return ("ERROR: Pi delegate enabled but no RPC runner wired "
                    f"(pinned pi {PI_PINNED_VERSION} not installed by "
                    "Grim). Install manually, then wire runner. "
                    "No task was run.")
        try:
            return str(self._runner(task))
        except Exception as e:
            return f"ERROR: Pi delegate runner failed: {type(e).__name__}: {e}"

pi_delegate = PiDelegate()
