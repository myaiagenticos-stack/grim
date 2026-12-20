"""Grim AUTO-TEST 💀🧪 — Grim tests himself, Mirza just watches.

One command ("Grim, auto test" / ./run-grim.sh --auto-test /
python -m core.autotest) runs 34 safe, reversible checks against the
real desktop: screen summary, folder+file, rename, Grim local browser tab reuse,
Mousepad type+save, Settings scroll, screenshot, brightness, volume,
image convert, zip/unzip, trash, web headlines, clipboard, harness
router/undo/chain/parallel, read-only system APIs (UDisks, Mutter
display, xinput, CUPS, fwupd), cleanup.

Safety contract:
- Only artifacts THIS run created are touched/removed (unique names;
  a pre-existing grim-autotest folder is never deleted or reused).
- Brightness / volume / clipboard / windows are restored best-effort.
- Never shutdown, never delete user files, never empty trash.
- Each step: Island event (running -> done/error, done/total),
  diary line, per-step timeout, continue on fail, no retries
  (anti-loop: every step runs exactly once).
- Final spoken score X/34 + report ~/grim-downloads/grim-autotest-<ts>.md

Permission: Mirza's "auto test" command IS the session approval for
this fixed sequence; the voice tool gates once via the normal gate
before starting. Steps call hands directly (no second gate, no
per-step confirm spam).
"""
import argparse
import asyncio
import datetime
import os
import re
import shutil
import struct
import threading
import time
import zlib
from pathlib import Path

PASS, FAIL, SKIP = "pass", "fail", "skip"
from core.island_events import presentation_for_tool
TOTAL_STEPS = 34
DEFAULT_STEP_TIMEOUT = 45.0
WEB_STEP_TIMEOUT = 90.0


class SkipStep(Exception):
    """Step honestly not applicable on this machine."""


def _is_error(result) -> bool:
    from core.harness import is_error_result
    return is_error_result(result)


def _short(text, limit=220) -> str:
    from core.harness import scrub_text
    return scrub_text(str(text or "").replace("\n", " "), limit)


# ------------------------------------------------------------------ deps
class Deps:
    """Real hands, lazily imported so unit tests can inject fakes."""

    def screen_summary(self):
        from hands import x11_hands
        return x11_hands.screen_summary()

    def list_windows(self):
        from hands import x11_hands
        return x11_hands.list_windows()

    def file_action(self, action, target="", dest=""):
        from hands import files_hands
        return files_hands.action(action, target, dest)

    def write_file(self, path, content):
        from hands import files_hands
        return files_hands.write_file(path, content)

    def launch_app(self, name):
        from hands import x11_hands
        return x11_hands.launch_app(name)

    def browser_action(self, action, target="", text=""):
        from hands import browser_hands
        return asyncio.run(browser_hands.action(action, target, text))

    def browser_snapshot(self):
        from hands import browser_hands
        return asyncio.run(browser_hands.snapshot())

    def press_key(self, combo, window=""):
        from hands import x11_hands
        return x11_hands.press_key(combo, window)

    def type_text(self, text, window=""):
        from hands import x11_hands
        return x11_hands.type_text(text, window)

    def close_window(self, title):
        from hands import x11_hands
        return x11_hands.close_window(title)

    def scroll(self, target):
        from hands import x11_hands
        return x11_hands.scroll(target, "down", 3)

    def system_action(self, action, target="", text=""):
        from hands import system_hands
        return system_hands.action(action, target, text)

    def system_api_action(self, action, target=""):
        """hands.system_api.action, lazily imported (parallel-created
        module): honest SKIP string when module/action absent."""
        try:
            from hands import system_api
        except Exception as e:
            return (f"SKIP: hands.system_api unavailable "
                    f"({type(e).__name__}: {e})")
        fn = getattr(system_api, "action", None)
        if not callable(fn):
            return "SKIP: hands.system_api.action unavailable"
        import inspect
        try:
            params = [q for q in inspect.signature(fn).parameters.values()
                      if q.kind in (q.POSITIONAL_ONLY,
                                    q.POSITIONAL_OR_KEYWORD)]
            varargs = any(q.kind == q.VAR_POSITIONAL
                          for q in inspect.signature(fn).parameters.values())
        except (TypeError, ValueError):
            params, varargs = [], True
        if varargs or len(params) >= 2:
            return fn(action, target)
        return fn(action)

    def layer_action(self, module, action, target="", text=""):
        try:
            mod = __import__(f"hands.{module}", fromlist=[module])
        except Exception as e:
            return f"SKIP: hands.{module} unavailable ({type(e).__name__}: {e})"
        return mod.action(action, target, text)

    def dept_action(self, dept_id):
        from core import departments
        return departments.department_action(dept_id)

    def screenshot(self, dest):
        from hands import system_hands
        return system_hands.screenshot(dest)

    def brightness_percent(self):
        from hands import system_hands
        return system_hands._current_brightness_percent()

    def volume_percent(self):
        from hands import x11_hands
        return x11_hands._current_volume_percent()

    def volume(self, action):
        from hands import x11_hands
        return x11_hands.volume(action)

    def convert_file(self, path, fmt, output_dir=None):
        from hands import converter
        return converter.convert_file(path, fmt, output_dir=output_dir)

    def web_research(self, query):
        from hands import web_intel
        seeds = web_intel.news_seed_urls(query) \
            if web_intel.is_news_query(query) else None
        data = asyncio.run(web_intel.research(
            query, urls=seeds, max_results=5))
        return web_intel.summarize_for_voice(data)

    def clipboard_get(self):
        from hands import x11_hands
        return x11_hands.clipboard_get()

    def clipboard_set(self, text):
        from hands import x11_hands
        return x11_hands.clipboard_set(text)

    def verify_gui_save(self, expected, content, write_fn):
        from core import harness
        return harness.verify_gui_save(expected, content=content,
                                       write_fn=write_fn)

    def save_dialog(self, path, window_title=""):
        """Drive the editor Save-As dialog if x11_hands provides it
        (parallel work); honest ERROR string when absent so the
        caller falls back to verify_gui_save direct write."""
        from hands import x11_hands
        fn = getattr(x11_hands, "save_file_dialog", None)
        if fn is None:
            return ("ERROR: save_file_dialog unavailable in x11_hands "
                    "(fallback: verify_gui_save direct write)")
        import inspect
        try:
            params = [q for q in inspect.signature(fn).parameters.values()
                      if q.kind in (q.POSITIONAL_ONLY,
                                    q.POSITIONAL_OR_KEYWORD)]
            varargs = any(q.kind == q.VAR_POSITIONAL
                          for q in inspect.signature(fn).parameters.values())
        except (TypeError, ValueError):
            params, varargs = [], True
        if varargs or len(params) >= 2:
            return fn(str(path), window_title)
        return fn(str(path))


# ------------------------------------------------------------------ ctx
class Ctx:
    def __init__(self, deps=None, home=None, stamp=None, sleep=time.sleep):
        self.deps = deps or Deps()
        self.home = Path(home or os.path.expanduser("~"))
        self.desktop = self.home / "Desktop"
        self.downloads = self.home / "grim-downloads"
        self.stamp = stamp or datetime.datetime.now().strftime(
            "%Y%m%d-%H%M%S")
        self.sleep = sleep
        self.artifacts = []      # paths THIS run created (cleanup only)
        self.restore = {}        # brightness/volume/clipboard originals
        self.folder = None       # desktop/grim-autotest[-N]
        self.renamed = None
        self.note = None         # desktop/grim-autotest-note-<stamp>.txt
        self.shot = None
        self.windows_before = []

    def track(self, path):
        p = Path(path)
        if p not in self.artifacts:
            self.artifacts.append(p)
        return p

    def wait_window(self, needle, seconds=8.0):
        """Poll window list for a title containing needle (lowercase)."""
        deadline = time.time() + seconds
        while True:
            try:
                wins = self.deps.list_windows() or []
            except Exception:
                wins = []
            for w in wins:
                if needle in str(w.get("title", "")).lower():
                    return w
            if time.time() >= deadline:
                return None
            self.sleep(0.4)


def _unique(base: Path) -> Path:
    """base, or base-2, base-3... — never reuse/delete existing."""
    if not base.exists() and not base.is_symlink():
        return base
    for n in range(2, 100):
        cand = base.with_name(f"{base.name}-{n}")
        if not cand.exists() and not cand.is_symlink():
            return cand
    raise RuntimeError(f"no free name near {base}")


def _ok(result, what):
    if _is_error(result):
        raise RuntimeError(f"{what}: {_short(result)}")
    return _short(result)


# ------------------------------------------------------------------ steps
def step01_screen(ctx):
    out = str(ctx.deps.screen_summary() or "")
    if "ACTIVE:" not in out:
        raise RuntimeError(f"screen summary malformed: {_short(out)}")
    wins = ctx.deps.list_windows() or []
    ctx.windows_before = [str(w.get("title", "")) for w in wins]
    active = out.splitlines()[0].replace("ACTIVE:", "").strip()
    return f"active={active or '?'}; {len(wins)} window(s) open"


def step02_folder_write(ctx):
    ctx.desktop.mkdir(parents=True, exist_ok=True)
    ctx.folder = _unique(ctx.desktop / "grim-autotest")
    _ok(ctx.deps.file_action("mkdir", str(ctx.folder)), "mkdir")
    ctx.track(ctx.folder)
    hello = ctx.folder / "hello.txt"
    _ok(ctx.deps.write_file(str(hello), "Grim auto-test hello 💀\n"),
        "write hello.txt")
    ctx.track(hello)
    if not hello.is_file() or "hello" not in hello.read_text(
            encoding="utf-8", errors="replace"):
        raise RuntimeError(f"hello.txt not verified on disk: {hello}")
    return f"{ctx.folder.name}/hello.txt created + verified"


def step03_rename(ctx):
    if not ctx.folder or not ctx.folder.is_dir():
        raise SkipStep("autotest folder missing (step 2 failed)")
    ctx.renamed = _unique(ctx.desktop / "grim-autotest-renamed")
    _ok(ctx.deps.file_action("rename", str(ctx.folder),
                             str(ctx.renamed)), "rename")
    ctx.artifacts = [ctx.renamed if p == ctx.folder else p
                     for p in ctx.artifacts]
    ctx.track(ctx.renamed / "hello.txt")
    if not (ctx.renamed / "hello.txt").is_file():
        raise RuntimeError(f"renamed folder/hello.txt missing: {ctx.renamed}")
    return f"{ctx.folder.name} -> {ctx.renamed.name} verified"


def step04_grim_browser(ctx):
    """Local agent-browser Chromium: single window, same-host reuse,
    focus-verified; never Brave, never duplicate example.com tab."""
    if not hasattr(ctx.deps, "browser_action"):
        raise SkipStep("Grim browser deps unavailable")
    before = str(ctx.deps.browser_snapshot() or "")
    if before.startswith("ERROR") and any(
            x in before.lower() for x in
            ("local chromium", "agent-browser", "not found",
             "install-browser")):
        raise SkipStep(f"Grim local browser unavailable: "
                       f"{_short(before, 180)} "
                       "Fix: ./scripts/install-browser.sh")
    _ok(before, "Grim browser snapshot")
    if "BACKEND: agent-browser" not in before and \
            "BACKEND: patchright" not in before:
        raise RuntimeError("browser backend not reported in snapshot")
    had_example = "example.com" in before
    out = str(ctx.deps.browser_action(
        "new_window", "https://example.com/") or "")
    _ok(out, "Grim browser new_window single-window tab")
    out2 = str(ctx.deps.browser_action(
        "new_tab", "https://example.com/") or "")
    _ok(out2, "Grim browser same-host tab reuse")
    if "Reused existing tab" not in out2:
        raise RuntimeError(f"duplicate tab not prevented: {_short(out2)}")
    snap = str(ctx.deps.browser_snapshot() or "")
    _ok(snap, "Grim browser focus snapshot")
    example_tabs = [line for line in snap.splitlines()
                    if line.startswith("@t") and "example.com" in line]
    if len(example_tabs) != 1:
        raise RuntimeError(
            f"expected 1 example.com tab, found {len(example_tabs)}")
    if not had_example:
        _ok(str(ctx.deps.browser_action("close_tab") or ""),
            "close autotest browser tab")
    return "local Chromium single window, tab reused, focus verified"

def step05_mousepad(ctx):
    if any("mousepad" in str(w).lower()
           for w in getattr(ctx, "windows_before", [])):
        raise SkipStep("Mousepad already open before auto-test; "
                       "refusing to type into/close your window")
    out = str(ctx.deps.launch_app("mousepad") or "")
    if "not found" in out.lower():
        raise SkipStep(f"Mousepad absent: {_short(out, 160)} "
                       "Fix: sudo apt install -y mousepad")
    _ok(out, "launch Mousepad")
    win = ctx.wait_window("mousepad", 8.0)
    if win is None:
        raise RuntimeError("Mousepad window did not appear")
    ctx.note = _unique(ctx.desktop /
                       f"grim-autotest-note-{ctx.stamp}.txt")
    ctx.track(ctx.note)  # cleanup owns it even if save/close fails
    text = (f"Grim auto-test {ctx.stamp} 💀\n"
            "Typed by Grim, saved verified on Desktop.\n")
    _ok(ctx.deps.type_text(text, win["title"]), "type in Mousepad")
    ctx.sleep(0.4)

    def _verified():
        return ctx.note.is_file() and text.strip() in ctx.note.read_text(
            encoding="utf-8", errors="replace")

    # 1) Real Save-As dialog first (deps.save_dialog -> x11_hands.
    #    save_file_dialog when present); claim never trusted, disk
    #    + content verified here.
    how, dialog_detail = "", ""
    save_dialog = getattr(ctx.deps, "save_dialog", None)
    if callable(save_dialog):
        try:
            dialog_detail = str(save_dialog(str(ctx.note),
                                            win["title"]) or "")
        except Exception as e:
            dialog_detail = f"ERROR: save_dialog raised {type(e).__name__}: {e}"
        if not _is_error(dialog_detail) and _verified():
            how = "save-dialog"
    # 2) Fallback: verify_gui_save direct write (also verifies disk).
    if not how:
        result = ctx.deps.verify_gui_save(str(ctx.note), text,
                                          ctx.deps.write_file)
        if _is_error(result) or not _verified():
            raise RuntimeError(
                f"note not verified on disk: {ctx.note} "
                f"(save_dialog: {_short(dialog_detail, 120) or 'absent'}; "
                f"verify_gui_save: {_short(result, 160)})")
        how = "verify_gui_save fallback"
    # Close MUST verify: an unverified close is a FAIL, never a note
    # counted as pass (live 12/15 lesson).
    closed = str(ctx.deps.close_window("Mousepad") or "")
    if _is_error(closed):
        raise RuntimeError(
            f"Mousepad close unverified: {_short(closed)} "
            "Fix: wmctrl -c Mousepad")
    win_id = str(win.get("id", "") or "")
    if win_id:
        try:
            still = [w for w in (ctx.deps.list_windows() or [])
                     if str(w.get("id", "")) == win_id]
        except Exception:
            still = []
        if still:
            raise RuntimeError(
                f"Mousepad close unverified: window {win_id} still open "
                "after close. Fix: wmctrl -c Mousepad")
    return (f"{ctx.note.name} typed+saved verified via {how}; "
            "Mousepad closed verified")


def step06_settings(ctx):
    if any("settings" in str(w).lower()
           for w in getattr(ctx, "windows_before", [])):
        raise SkipStep("Settings already open before auto-test; "
                       "refusing to scroll/close your window")
    _ok(ctx.deps.system_action("settings", "multitasking"),
        "open Settings multitasking")
    win = ctx.wait_window("settings", 8.0)
    if win is None:
        raise RuntimeError("Settings window did not appear")
    ctx.sleep(0.8)
    _ok(ctx.deps.scroll(win["title"]), "scroll Settings")
    closed = str(ctx.deps.close_window(win["title"]) or "")
    if _is_error(closed):
        raise RuntimeError(f"Settings close unverified: {_short(closed)}")
    return "Settings multitasking opened, scrolled, closed verified"


def step07_screenshot(ctx):
    ctx.downloads.mkdir(parents=True, exist_ok=True)
    ctx.shot = _unique(ctx.downloads /
                       f"grim-autotest-shot-{ctx.stamp}.png")
    _ok(ctx.deps.screenshot(str(ctx.shot)), "screenshot")
    # screenshot KEPT as evidence (not tracked for cleanup)
    if not ctx.shot.is_file() or ctx.shot.stat().st_size == 0:
        raise RuntimeError(f"screenshot not verified: {ctx.shot}")
    return f"{ctx.shot.name} ({ctx.shot.stat().st_size} bytes) verified"


def step08_brightness(ctx):
    cur = ctx.deps.brightness_percent()
    if cur is None:
        raise SkipStep("brightness unreadable (no backlight device)")
    ctx.restore["brightness"] = int(cur)
    target = 60 if int(cur) != 60 else 70
    _ok(ctx.deps.system_action("brightness", str(target)),
        f"set brightness {target}")
    after = ctx.deps.brightness_percent()
    # Restore immediately, whatever the readback says.
    ctx.deps.system_action("brightness", str(ctx.restore["brightness"]))
    if after is None or abs(int(after) - target) > 6:
        raise RuntimeError(
            f"brightness readback {after} != target {target} "
            f"(restored {ctx.restore['brightness']}%)")
    return (f"{cur}% -> {target}% verified -> restored "
            f"{ctx.restore['brightness']}%")


def step09_volume(ctx):
    cur = ctx.deps.volume_percent()
    if cur is None:
        raise SkipStep("volume unreadable (pactl/sink unavailable)")
    ctx.restore["volume"] = int(cur)
    target = 40 if int(cur) != 40 else 50
    _ok(ctx.deps.volume(str(target)), f"set volume {target}")
    after = ctx.deps.volume_percent()
    ctx.deps.volume(str(ctx.restore["volume"]))
    if after is None or abs(int(after) - target) > 3:
        raise RuntimeError(
            f"volume readback {after} != target {target} "
            f"(restored {ctx.restore['volume']}%)")
    return f"{cur}% -> {target}% verified -> restored {ctx.restore['volume']}%"


def _test_png(path: Path):
    """Tiny valid 8x8 RGB PNG, stdlib only (no Pillow needed)."""
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x7c\x3a\xed" * 8 for _ in range(8))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                     + chunk(b"IDAT", zlib.compress(raw))
                     + chunk(b"IEND", b""))


def step10_convert(ctx):
    folder = ctx.renamed or ctx.folder
    if not folder or not Path(folder).is_dir():
        raise SkipStep("autotest folder missing (step 2/3 failed)")
    src = Path(folder) / "autotest.png"
    _test_png(src)
    ctx.track(src)
    r = ctx.deps.convert_file(str(src), "webp", output_dir=str(folder))
    if not isinstance(r, dict) or not r.get("ok"):
        err = r.get("error") if isinstance(r, dict) else r
        raise RuntimeError(f"convert png->webp: {_short(err)}")
    out = Path(r["output"])
    ctx.track(out)
    if not out.is_file() or out.stat().st_size == 0:
        raise RuntimeError(f"converted file not verified: {out}")
    return f"autotest.png -> {out.name} ({out.stat().st_size} bytes) verified"


def step11_zip(ctx):
    folder = ctx.renamed or ctx.folder
    if not folder or not Path(folder).is_dir():
        raise SkipStep("autotest folder missing (step 2/3 failed)")
    _ok(ctx.deps.file_action("zip_make", str(folder)), "zip_make")
    zips = sorted(Path(folder).parent.glob(Path(folder).name + "*.zip"))
    if not zips:
        raise RuntimeError("zip file not found beside folder")
    zpath = zips[-1]
    ctx.track(zpath)
    listing = str(ctx.deps.file_action("zip_list", str(zpath)) or "")
    _ok(listing, "zip_list")
    if "hello.txt" not in listing:
        raise RuntimeError(f"hello.txt missing inside zip: {_short(listing)}")
    return f"{zpath.name} created, hello.txt inside verified"


def step12_trash(ctx):
    folder = ctx.renamed or ctx.folder
    if not folder or not Path(folder).is_dir():
        raise SkipStep("autotest folder missing (step 2/3 failed)")
    victim = Path(folder) / "trash-me.txt"
    _ok(ctx.deps.write_file(str(victim), "trash test\n"), "write trash-me")
    _ok(ctx.deps.file_action("trash", str(victim)), "trash file")
    if victim.exists():
        raise RuntimeError("trash-me.txt still in folder after trash")
    listing = str(ctx.deps.file_action("list", "trash") or "")
    _ok(listing, "list trash")
    if "trash-me" not in listing:
        raise RuntimeError(f"trash-me not in trash listing: {_short(listing)}")
    # left in Trash (recoverable); never permanently delete from Trash
    return "trash-me.txt trashed + seen in trash list (not emptied)"


def step13_web(ctx):
    out = str(ctx.deps.web_research(
        "latest tech headlines today") or "")
    if _is_error(out) or "found nothing" in out.lower():
        raise RuntimeError(f"web research: {_short(out)}")
    lines = [ln.strip() for ln in out.splitlines() if len(ln.strip()) > 25]
    if not lines:
        raise RuntimeError(f"web research empty: {_short(out)}")
    return f"headlines fetched: {_short(lines[0], 140)}"


def step14_clipboard(ctx):
    before = ctx.deps.clipboard_get()
    if _is_error(before):
        raise SkipStep(f"clipboard unreadable: {_short(before, 120)}")
    ctx.restore["clipboard"] = str(before)
    probe = f"grim-autotest-{ctx.stamp}"
    _ok(ctx.deps.clipboard_set(probe), "clipboard set")
    back = str(ctx.deps.clipboard_get() or "")
    ctx.deps.clipboard_set(ctx.restore["clipboard"])  # restore now
    if back.strip() != probe:
        raise RuntimeError(
            f"clipboard readback mismatch (got {len(back)} chars; "
            "original restored)")
    return "clipboard set + readback verified, original restored"


def step15_router(ctx):
    from core import planner
    plan = planner.router.route("open vlc and mousepad")
    if plan is None or len(plan.steps) != 2:
        raise RuntimeError(f"router multi-open failed: {plan}")
    plan2 = planner.router.route("set volume to 50")
    if plan2 is None or plan2.steps[0].tool != "desktop_action":
        raise RuntimeError("router volume failed")
    if planner.router.route("tell me a joke about cats") is not None:
        raise RuntimeError("router must return None for model fallback")
    return "router: multi-open parallel + volume instant + fallback None"


def step16_undo(ctx):
    from core import planner
    from core.state import undo_log
    folder = ctx.renamed or ctx.folder
    if not folder or not Path(folder).is_dir():
        raise SkipStep("autotest folder missing (step 2/3 failed)")
    victim = Path(folder) / "undo-me.txt"
    _ok(ctx.deps.write_file(str(victim), "undo test\n"), "write undo-me")
    ctx.track(victim)
    if not undo_log.record("write_file", "file_action",
                           {"action": "trash", "target": str(victim)},
                           f"undo write: trash {victim}"):
        # Refused (e.g. victim outside home): NEVER call undo_last
        # now — it would claim Mirza's real newest undo entry.
        raise RuntimeError(
            "undo record refused for autotest victim "
            f"{victim} (outside home/protected); undo_last NOT "
            "called, so no real undo entry was consumed")
    out = planner.undo_last(
        executor_fn=lambda tool, args: ctx.deps.file_action(
            args["action"], args.get("target", ""), args.get("dest", "")))
    _ok(out, "undo_last")
    if victim.exists():
        raise RuntimeError("undo-me.txt still exists after undo")
    return "undo: write recorded, undo_last trashed it, verified gone"


def step17_chain(ctx):
    from core import planner
    seen = {}
    def fake(tool, args, timeout):
        seen[tool] = dict(args)
        if tool == "file_action":
            return "biggest: /home/agent/Videos/movie.mp4 (10 MB)"
        return f"playing {args.get('task','')}"
    plan = planner.router.route("find biggest file and play it in vlc")
    if plan is None:
        raise RuntimeError("chain route returned None")
    out = planner.PlanExecutor(executor_fn=fake).run(plan)
    if out["passed"] != 2 or "movie.mp4" not in seen.get("shell_task", {}).get("task", ""):
        raise RuntimeError(f"chain failed: {out['spoken']}")
    return "chain: biggest -> $biggest.path -> vlc, typed result fed next"


def step18_parallel(ctx):
    import time as _t
    from core import planner
    def slow(tool, args, timeout):
        _t.sleep(0.4)
        return f"opened {args.get('target','')}"
    plan = planner.router.route("open vlc and mousepad and freebuff")
    if plan is None or len(plan.steps) != 3:
        raise RuntimeError("parallel route failed")
    started = _t.monotonic()
    out = planner.PlanExecutor(executor_fn=slow).run(plan)
    elapsed = _t.monotonic() - started
    if out["passed"] != 3:
        raise RuntimeError(f"parallel failed: {out['spoken']}")
    if elapsed >= 1.0:
        raise RuntimeError(f"parallel too slow: {elapsed:.2f}s (sequential?)")
    return f"parallel: 3 apps concurrent in {elapsed:.2f}s, metrics recorded"


# Read-only system-API probes (steps 19-23). hands.system_api is
# created in parallel, so its exact action names are probed from
# candidates; unknown-action replies fall through to the next name,
# a SKIP/absent module is an honest skip, any other ERROR fails.
_API_UNKNOWN = ("unknown action", "unsupported action", "invalid action",
                "no such action", "unknown command", "not implemented")


def _api_step(ctx, label, candidates):
    fn = getattr(ctx.deps, "system_api_action", None)
    if not callable(fn):
        raise SkipStep(f"{label}: system_api unavailable (no deps hook)")
    last = ""
    for action, target in candidates:
        try:
            result = str(fn(action, target) or "")
        except (ImportError, AttributeError) as e:
            raise SkipStep(f"{label}: system_api absent "
                           f"({type(e).__name__}: {e})")
        text = result.strip()
        low = text.lower()
        if any(k in low for k in _API_UNKNOWN):
            last = text
            continue
        if text.startswith("SKIP"):
            raise SkipStep(f"{label}: {_short(text, 180)}")
        if _is_error(text):
            raise RuntimeError(f"{label} ({action}): {_short(text)}")
        if not text:
            last = text
            continue
        first = next((ln.strip() for ln in text.splitlines()
                      if ln.strip()), text)
        return f"{label} read-only ok: {_short(first, 160)}"
    if last:
        raise SkipStep(f"{label}: no known system_api action "
                       f"({_short(last, 140)})")
    raise RuntimeError(f"{label}: empty result from system_api")


def step19_udisks(ctx):
    return _api_step(ctx, "UDisks list", [
        ("udisks_list", ""), ("udisks", "list"), ("udisks", ""),
        ("disks_list", ""), ("disk_list", ""), ("list_disks", "")])


def step20_mutter(ctx):
    return _api_step(ctx, "Mutter display", [
        ("mutter_display", ""), ("mutter", "display"), ("display", ""),
        ("display_list", ""), ("mutter_display_list", ""),
        ("display", "list"), ("mutter", "")])


def step21_xinput(ctx):
    return _api_step(ctx, "xinput list", [
        ("xinput_list", ""), ("xinput", "list"), ("xinput", ""),
        ("input_list", ""), ("list_input", "")])


def step22_cups(ctx):
    return _api_step(ctx, "CUPS list", [
        ("cups_list", ""), ("cups", "list"), ("cups", ""),
        ("printers_list", ""), ("printer_list", ""),
        ("list_printers", "")])


def step23_fwupd(ctx):
    return _api_step(ctx, "fwupd updates", [
        ("fwupd_updates", ""), ("fwupd", "updates"), ("fwupd", ""),
        ("firmware_updates", ""), ("fwupd_list", "")])


def _layer_step(ctx, module, action, label):
    fn = getattr(ctx.deps, "layer_action", None)
    if not callable(fn):
        raise SkipStep(f"{label}: no deps hook")
    result = str(fn(module, action) or "").strip()
    if result.startswith("SKIP"):
        raise SkipStep(f"{label}: {_short(result,180)}")
    if _is_error(result) or not result:
        raise RuntimeError(f"{label}: {_short(result)}")
    return f"{label} ok: {_short(result.splitlines()[0],160)}"

def step24_input_backend(ctx):
    fn = getattr(ctx.deps, "layer_action", None)
    if not callable(fn):
        raise SkipStep("Input backend: no deps hook")
    result = str(fn("input_hands", "backend_status") or "").strip()
    if result.startswith("SKIP"):
        raise SkipStep(f"Input backend: {_short(result, 180)}")
    if _is_error(result) or not result:
        raise RuntimeError(f"Input backend: {_short(result)}")
    active = ""
    for line in result.splitlines():
        if "Active backend:" in line:
            active = line.split("Active backend:", 1)[1].strip()
    if active.startswith("NONE"):
        raise RuntimeError(f"Input backend: NONE available. "
                           f"Fix: ./scripts/install-input.sh")
    return (f"Input backend ok: active={active or 'reported'} "
            f"(ladder AT-SPI > uinput > ydotool > xdotool)")


def step25_active_window(ctx):
    detail = _layer_step(ctx, "input_hands", "active_window",
                         "Active window")
    fn = ctx.deps.layer_action
    pos = str(fn("input_hands", "mouse_position") or "")
    m = re.search(r"Mouse position: (-?\d+),(-?\d+)", pos)
    if not m:
        return detail + "; mouse position unreadable (probe SKIP)"
    x, y = m.group(1), m.group(2)
    moved = str(fn("input_hands", "mouse_move_smooth",
                   f"{x},{y}", "12") or "")
    if _is_error(moved) or moved.startswith("SKIP"):
        raise RuntimeError(f"mouse move verify failed: "
                           f"{_short(moved)}")
    pos2 = str(fn("input_hands", "mouse_position") or "")
    m2 = re.search(r"Mouse position: (-?\d+),(-?\d+)", pos2)
    if not m2 or (m2.group(1), m2.group(2)) != (x, y):
        raise RuntimeError(f"mouse move verify: position changed "
                           f"{x},{y} -> {_short(pos2, 80)}")
    return detail + f"; mouse move verified at {x},{y} (human path)"
def step26_lock_state(ctx):
    return _layer_step(ctx, "small_controls", "lock_state", "Lock state")

def _dept_step(ctx, dept_id, label):
    fn = getattr(ctx.deps, "dept_action", None)
    if not callable(fn):
        raise SkipStep(f"{label}: no deps hook")
    result = str(fn(dept_id) or "").strip()
    if result.startswith("SKIP"):
        raise SkipStep(f"{label}: {_short(result, 180)}")
    if _is_error(result) or not result:
        raise RuntimeError(f"{label}: {_short(result)}")
    return f"{label} ok: {_short(result.splitlines()[0], 160)}"


def step27_dept_os(ctx):
    return _dept_step(ctx, "OS-01", "Dept OS info")

def step28_dept_net(ctx):
    return _dept_step(ctx, "NET-01", "Dept network status")

def step29_dept_hw(ctx):
    return _dept_step(ctx, "HW-02", "Dept CPU info")

def step30_dept_audio(ctx):
    return _dept_step(ctx, "AUD-02", "Dept audio sinks")

def step31_dept_security(ctx):
    return _dept_step(ctx, "SEC-01", "Dept security status")

def step32_dept_dev(ctx):
    return _dept_step(ctx, "DEV-01", "Dept dev versions")

def step33_dept_monitor(ctx):
    return _dept_step(ctx, "MON-01", "Dept monitor snapshot")


def step34_cleanup(ctx):
    removed, kept = [], []
    # Deepest paths first; only artifacts this run created/tracked.
    for p in sorted(set(ctx.artifacts),
                    key=lambda x: len(str(x)), reverse=True):
        try:
            if p.is_symlink() or p.is_file():
                p.unlink()
                removed.append(p.name)
            elif p.is_dir():
                shutil.rmtree(p)
                removed.append(p.name + "/")
        except OSError as e:
            kept.append(f"{p.name} ({e})")
    if kept:
        raise RuntimeError("cleanup left: " + ", ".join(kept))
    return (f"removed {len(removed)} autotest artifact(s); "
            "report + screenshot kept in grim-downloads"
            if ctx.shot else
            f"removed {len(removed)} autotest artifact(s)")


STEPS = [
    ("Screen summary", "app", step01_screen),
    ("Folder + hello.txt", "file", step02_folder_write),
    ("Rename folder", "file", step03_rename),
    ("Grim browser tab reuse", "web", step04_grim_browser),
    ("Mousepad type + save", "app", step05_mousepad),
    ("Settings scroll", "system", step06_settings),
    ("Screenshot", "system", step07_screenshot),
    ("Brightness set/restore", "system", step08_brightness),
    ("Volume set/restore", "system", step09_volume),
    ("Convert png -> webp", "convert", step10_convert),
    ("Zip folder", "file", step11_zip),
    ("Trash + list", "file", step12_trash),
    ("Web headlines", "web", step13_web),
    ("Clipboard set/restore", "system", step14_clipboard),
    ("Harness router", "system", step15_router),
    ("Harness undo", "file", step16_undo),
    ("Harness chain", "system", step17_chain),
    ("Harness parallel", "system", step18_parallel),
    ("UDisks list (API)", "system", step19_udisks),
    ("Mutter display (API)", "system", step20_mutter),
    ("xinput list (API)", "system", step21_xinput),
    ("CUPS list (API)", "system", step22_cups),
    ("fwupd updates (API)", "system", step23_fwupd),
    ("Input backend", "app", step24_input_backend),
    ("Active window + mouse verify", "app", step25_active_window),
    ("Lock state", "system", step26_lock_state),
    ("Dept OS info", "system", step27_dept_os),
    ("Dept network status", "system", step28_dept_net),
    ("Dept CPU info", "system", step29_dept_hw),
    ("Dept audio sinks", "system", step30_dept_audio),
    ("Dept security status", "system", step31_dept_security),
    ("Dept dev versions", "system", step32_dept_dev),
    ("Dept monitor snapshot", "system", step33_dept_monitor),
    ("Cleanup", "file", step34_cleanup),
]
assert len(STEPS) == TOTAL_STEPS


# ------------------------------------------------------------------ fixes
_FIX_RULES = [
    # (keywords in name+detail, exact fix command) — first match wins,
    # specific before generic.
    (("udisks",), "sudo apt install -y udisks2"),
    (("mutter",), "sudo apt install -y mutter"),
    (("xinput",), "sudo apt install -y xinput"),
    (("cups",), "sudo apt install -y cups"),
    (("fwupd", "firmware"), "sudo apt install -y fwupd"),
    (("screenshot", "gnome-screenshot", "scrot"),
     "sudo apt install -y gnome-screenshot"),
    (("httpx", "beautifulsoup", "bs4", "web headline", "web research"),
     ".venv/bin/python -m pip install 'httpx[socks]' beautifulsoup4"),
    (("volume", "pactl", "wpctl", "amixer", "sink"),
     "sudo apt install -y pulseaudio-utils"),
    (("mousepad close", "close unverified: mousepad",
      "mousepad window", "still open after close"),
     "wmctrl -c Mousepad"),
    (("mousepad",), "sudo apt install -y mousepad"),
    (("agent-browser", "local chromium", "grim browser"),
     "./scripts/install-browser.sh"),
    (("brightness", "backlight"), "sudo apt install -y brightnessctl"),
    (("clipboard", "xclip"), "sudo apt install -y xclip"),
    (("settings", "gnome-control-center"),
     "sudo apt install -y gnome-control-center"),
    (("convert", "pillow", "webp", "pil"),
     ".venv/bin/python -m pip install Pillow"),
    (("zip",), "sudo apt install -y zip unzip"),
    (("trash",), "sudo apt install -y trash-cli"),
    (("screen summary", "wmctrl", "xdotool"),
     "sudo apt install -y xdotool wmctrl"),
]
_FIX_EXTRACT_RE = re.compile(
    r"(sudo apt(?:-get)? install -y [A-Za-z0-9_.+\- ]+"
    r"|\.venv/bin/python -m pip install [^.;\n)]+"
    r"|python3? -m pip install [^.;\n)]+"
    r"|pip install [^.;\n)]+"
    r"|wmctrl -c [A-Za-z0-9_\- ]+)")


def fix_for(name, detail, status=FAIL) -> str:
    """Exact fix command for a failed/skipped step: extract a
    sudo apt / pip command already in the detail, else map by
    step/keyword. '' for pass; never '' for fail/skip."""
    if status == PASS:
        return ""
    text = str(detail or "")
    m = _FIX_EXTRACT_RE.search(text)
    if m:
        return m.group(1).strip().rstrip(".,")
    blob = f"{name} {text}".lower()
    for keywords, fix in _FIX_RULES:
        if any(k in blob for k in keywords):
            return fix
    return "./run-grim.sh --auto-test  # re-run after checking the detail above"


# ------------------------------------------------------------------ runner
def _emit(category, title, detail, state, done, total):
    try:
        from core import harness
        harness.bus.emit_island(
            category, title, detail, state=state,
            progress=int(done * 100 / total) if total else -1,
            done=done, total=total, value=f"{done}/{total}",
            call_id="auto_test", tool="auto_test",
            presentation=presentation_for_tool("auto_test", {}))
    except Exception:
        pass  # island must never break the test


def _diary(text):
    try:
        from core import diary
        diary.log("autotest", text)
    except Exception:
        pass


def _restore_all(ctx):
    """Best-effort restore even if a step died mid-way."""
    notes = []
    try:
        if "brightness" in ctx.restore:
            ctx.deps.system_action(
                "brightness", str(ctx.restore["brightness"]))
            notes.append(f"brightness {ctx.restore['brightness']}%")
    except Exception:
        pass
    try:
        if "volume" in ctx.restore:
            ctx.deps.volume(str(ctx.restore["volume"]))
            notes.append(f"volume {ctx.restore['volume']}%")
    except Exception:
        pass
    try:
        if "clipboard" in ctx.restore:
            ctx.deps.clipboard_set(ctx.restore["clipboard"])
            notes.append("clipboard")
    except Exception:
        pass
    return notes


def _run_step(fn, ctx, timeout):
    """One step, hard timeout, exactly once (anti-loop). A timed-out
    step thread cannot be killed in Python; it is daemonised and the
    run continues — restore/cleanup still execute."""
    box = {}

    def run():
        try:
            box["detail"] = fn(ctx)
            box["status"] = PASS
        except SkipStep as e:
            box["status"], box["detail"] = SKIP, str(e)
        except Exception as e:
            box["status"], box["detail"] = FAIL, f"{type(e).__name__}: {e}"

    t = threading.Thread(target=run, daemon=True,
                         name=f"autotest-{fn.__name__}")
    t.start()
    t.join(timeout)
    if t.is_alive():
        return FAIL, f"timed out after {timeout:g}s (step thread left daemon)"
    return box.get("status", FAIL), str(box.get("detail", ""))


def run_autotest(deps=None, home=None, step_timeout=DEFAULT_STEP_TIMEOUT,
                 web_timeout=WEB_STEP_TIMEOUT, emit=_emit, diary=_diary,
                 sleep=time.sleep, steps=None) -> dict:
    """Run the 34-step sequence. Returns {score,total,passed,failed,
    skipped,results,report,spoken}. Never raises."""
    ctx = Ctx(deps=deps, home=home, sleep=sleep)
    plan = steps if steps is not None else STEPS
    total = len(plan)
    results = []
    emit("system", "Auto-test starting",
         "Grim tests himself — just watch 💀", "running", 0, total)
    diary(f"auto-test started ({total} steps)")
    try:
        for i, (name, category, fn) in enumerate(plan, 1):
            emit(category, f"Auto-test {i}/{total}: {name}",
                 "running…", "running", i - 1, total)
            timeout = web_timeout if fn is step13_web else step_timeout
            started = time.time()
            status, detail = _run_step(fn, ctx, timeout)
            secs = time.time() - started
            icon = {PASS: "✅", FAIL: "❌", SKIP: "⏭️"}[status]
            results.append({"n": i, "name": name, "status": status,
                            "detail": _short(detail, 400),
                            "fix": fix_for(name, detail, status),
                            "seconds": round(secs, 2)})
            emit("error" if status == FAIL else category,
                 f"Auto-test {i}/{total}: {name} {icon}",
                 detail, "error" if status == FAIL else "done",
                 i, total)
            diary(f"step {i}/{total} {name}: {status.upper()} — {detail}")
    finally:
        restored = _restore_all(ctx)
    passed = sum(1 for r in results if r["status"] == PASS)
    failed = [r for r in results if r["status"] == FAIL]
    skipped = [r for r in results if r["status"] == SKIP]
    report = _write_report(ctx, results, restored)
    _first_fix = next((r["fix"] for r in results if r.get("fix")), "")
    spoken = (f"Auto-test done, Mirza. Score {passed}/{total}. "
              + (f"{len(skipped)} skipped. " if skipped else "")
              + (("Failed: " + "; ".join(
                    f"step {r['n']} {r['name']}" for r in failed) + ". ")
                 if failed else "Everything passed. ")
              + f"Report saved: {report}"
              + (f" First fix: {_short(_first_fix, 120)}"
                 if _first_fix else ""))
    emit("error" if failed else "system",
         f"Auto-test score {passed}/{total}",
         ("Failed: " + ", ".join(r["name"] for r in failed))
         if failed else "All checks passed 💀",
         "error" if failed else "done", total, total)
    diary(f"auto-test finished: score {passed}/{total}, "
          f"{len(failed)} failed, {len(skipped)} skipped, report {report}")
    return {"score": passed, "total": total, "passed": passed,
            "failed": len(failed), "skipped": len(skipped),
            "results": results, "report": str(report), "spoken": spoken}


def _write_report(ctx, results, restored) -> Path:
    ctx.downloads.mkdir(parents=True, exist_ok=True)
    path = _unique(ctx.downloads / f"grim-autotest-{ctx.stamp}.md")
    passed = sum(1 for r in results if r["status"] == PASS)
    lines = [f"# Grim Auto-Test — {ctx.stamp} 💀🧪", "",
             f"**Score: {passed}/{len(results)}**", "",
             "| # | Step | Result | Detail | Time |",
             "|---|---|---|---|---|"]
    for r in results:
        icon = {PASS: "✅ pass", FAIL: "❌ FAIL", SKIP: "⏭️ skip"}[r["status"]]
        detail = r["detail"].replace("|", "\\|")
        lines.append(f"| {r['n']} | {r['name']} | {icon} | {detail} "
                     f"| {r['seconds']}s |")
    fixes = [r for r in results if r.get("fix")]
    lines += ["", "## Fix", ""]
    if fixes:
        for r in fixes:
            icon = "❌" if r["status"] == FAIL else "⏭️"
            lines.append(f"- {icon} Step {r['n']} {r['name']}: "
                         f"`{r['fix']}`")
    else:
        lines.append("- Nothing to fix — all steps passed. 💀")
    lines += ["", f"Restored: {', '.join(restored) or 'nothing to restore'}",
              "Cleanup: only this run's artifacts removed; "
              "report (and screenshot, if taken) kept here.", ""]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                 | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Grim auto-test: 34 safe self-checks, Island + report")
    ap.add_argument("--step-timeout", type=float,
                    default=DEFAULT_STEP_TIMEOUT)
    args = ap.parse_args(argv)
    # CLI: island events must reach the frontend file even without
    # agent.py running (bus emitter is injected by agent normally).
    try:
        from core import harness
        if harness.bus.emitter is None:
            from frontend.backend_controller import emit_event
            harness.bus.emitter = emit_event
    except Exception:
        pass
    result = run_autotest(step_timeout=args.step_timeout)
    print(result["spoken"])
    for r in result["results"]:
        icon = {PASS: "✅", FAIL: "❌", SKIP: "⏭️"}[r["status"]]
        print(f"{icon} {r['n']:>2}/{result['total']} {r['name']}: "
              f"{r['detail']}")
        if r.get("fix"):
            print(f"   🔧 Fix: {r['fix']}")
    return 0 if result["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
