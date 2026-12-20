#!/usr/bin/env python3
"""GRIM Dynamic Island LOOP TESTS 💀 standalone, deterministic, no network,
no real audio/backend/shutdown. Run:
  ~/workspace/grim-ready-build/grim-voice-agent/.venv/bin/python \
      tests/test_frontend.py [area ...]
Isolation: HOME/XDG -> temp dir BEFORE imports (events, answers, config,
autostart all land there); bridge._run faked (pactl/systemctl/xdg-open
only recorded); fake controller + fake Permissions injected.
Each area loops 10-20x; prints exact counts; exit nonzero on any fail.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_TMP = Path(tempfile.mkdtemp(prefix="grim-island-test-"))
_HOME = _TMP / "home"
_HOME.mkdir(parents=True)
os.environ.update(HOME=str(_HOME), XDG_CONFIG_HOME=str(_HOME / ".config"),
                  XDG_DATA_HOME=str(_HOME / ".local" / "share"),
                  QT_QPA_PLATFORM="offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
sys.path.insert(0, str(ROOT))

try:
    from PySide6.QtWidgets import QApplication          # noqa: E402
except ImportError as _e:
    import unittest as _ut
    raise _ut.SkipTest(f"PySide6 absent (env): {_e}")
app = QApplication(sys.argv)
import frontend.bridge as B                          # noqa: E402

# ---- fakes -------------------------------------------------------------
RUN_CALLS = []
MIC = {"muted": False}
def fake_run(cmd, timeout=10):
    RUN_CALLS.append(list(cmd))
    if cmd[:2] == ["pactl", "get-source-mute"]:
        return "Mute: yes" if MIC["muted"] else "Mute: no"
    if cmd[:2] == ["pactl", "set-source-mute"]:
        MIC["muted"] = not MIC["muted"]
        return ""
    return ""
B._run = fake_run

class FakePerms:
    def __init__(self): self.mode = "once"; self.calls = []
    def set_mode(self, m):
        self.calls.append(m); self.mode = m
        return f"permission mode: {m.upper()}"
    def status(self): return self.mode.upper()

class FakeController:
    def __init__(self): self.running = False; self.calls = []
    def start(self): self.running = True; self.calls.append("start")
    def stop(self): self.running = False; self.calls.append("stop"); return "stopped"
    def restart(self): self.calls.append("restart"); return "restarted"

def make_bridge():
    b = B.GrimBridge()
    b._perms = FakePerms()
    b.controller = FakeController()
    b._timer.stop()
    return b

def kill(b):
    b._timer.stop(); b._expiry.stop(); b.deleteLater()
    app.processEvents()

# ---- areas -------------------------------------------------------------
def area_island_map(i):
    cases = [
        ({"type": "island", "category": "web", "title": "Searching the web",
          "detail": "q", "state": "running", "done": 3, "total": 8},
         "web", "running", 38),
        ({"type": "island", "category": "file", "title": "Folder created",
          "detail": "~/x", "state": "done"}, "file", "done", -1),
        ({"type": "island", "category": "app", "title": "Opening VLC",
          "state": "running"}, "app", "running", -1),
        ({"type": "island", "category": "system", "title": "Volume",
          "state": "done", "value": 140}, "system", "done", -1),
        ({"type": "island", "category": "convert", "title": "Converting",
          "state": "running", "progress": 55}, "convert", "running", 55),
        ({"type": "island", "category": "vault", "title": "Vault locked",
          "state": "done"}, "vault", "done", -1),
        ({"type": "island", "category": "reminder", "title": "Reminder",
          "detail": "tea in 5m", "state": "done"}, "reminder", "done", -1),
        ({"type": "island", "category": "bogus", "title": "X",
          "state": "weird"}, "system", "running", -1),
    ]
    ev, cat, st, prog = cases[i % len(cases)]
    isl = B.map_event(dict(ev))
    assert isl["category"] == cat and isl["state"] == st, isl
    assert isl["progress"] == prog, isl
    if cat == "system" and ev.get("value"):
        assert isl["value"] == 100                     # clamped
    perm = B.map_event({"type": "island", "category": "permission",
                        "title": "Permission needed", "detail": "delete x?",
                        "state": "waiting", "call_id": "c1",
                        "approval_hash": "a" * 64})
    assert perm["kind"] == "permission" and perm["call_id"] == "c1"
    assert perm["approval_hash"] == "a" * 64   # exact-hash binding rides along
    # permission_status is a status island, NEVER a permission ask:
    # only state="waiting" gets Once/Session/Full buttons.
    for st in ("done", "running", "error"):
        ps = B.map_event({"type": "island", "category": "permission",
                          "title": "Permission status", "state": st})
        assert ps["kind"] == "event", (st, ps)
    conf = B.map_event({"type": "island", "category": "permission",
                        "title": "Confirm", "detail": "Shutdown?",
                        "state": "waiting", "confirm": True})
    assert conf["kind"] == "confirm"
    conf_done = B.map_event({"type": "island", "category": "permission",
                             "title": "Permission granted", "state": "done",
                             "call_id": "c1"})
    assert conf_done["kind"] == "event"        # resolved island shrinks
    red = B.map_event({"type": "island", "category": "file", "title": "W",
                       "detail": "password=hunter2 api_key=sk-123",
                       "state": "done"})
    assert "hunter2" not in red["detail"] and "sk-123" not in red["detail"]
    web_done = B.map_event({"type": "island", "category": "web",
                            "title": "Research done", "state": "done",
                            "total": 8})
    assert web_done["detail"] == "8 results" and web_done["done"] == 8

def area_legacy_tool(i):
    cases = [
        ("research", "query=best distro", "web", "Searching the web"),
        ("browser_search", "q=debian", "web", "Searching the web"),
        ("file_action", "action=mkdir path=~/Documents/X", "file", None),
        ("mkdir", "~/Documents/X", "file", "Creating folder"),
        ("rename_file", "~/a.txt -> ~/b.txt", "file", "Renaming"),
        ("copy_file", "~/a ~/b", "file", "Copying"),
        ("write_file", "~/notes.md", "file", "Writing file"),
        ("launch_app", "app=VLC", "app", "Opening app"),
        ("close_window", "window=Firefox", "app", "Closing window"),
        ("convert_file", "~/pic.png format=webp", "convert", "Converting file"),
        ("vault_lock", "", "vault", "Locking vault"),
        ("vault_unlock", "", "vault", "Unlocking vault"),
        ("set_reminder", "tea 5m", "reminder", "Setting reminder"),
        ("system_action", "volume 70", "system", "Volume"),
        ("system_action", "brightness 40", "system", "Brightness"),
        ("permission_status", "", "system", "Permission status"),
    ]
    tool, args, cat, title = cases[i % len(cases)]
    isl = B.map_event({"type": "tool", "tool": tool, "args": args,
                       "status": "running", "call_id": f"t{i}"})
    assert isl["category"] == cat, isl
    if title:
        assert isl["title"] == title, isl
    done = B.map_event({"type": "tool", "tool": tool, "args": args,
                        "status": "done", "call_id": f"t{i}"})
    assert done["state"] == "done"
    vol = B.map_event({"type": "tool", "tool": "system_action",
                       "args": "volume 70", "status": "done"})
    assert vol["value"] == 70 and vol["icon"] == "volume"
    conv = B.map_event({"type": "tool", "tool": "convert_file",
                        "args": "~/pic.png format=webp", "status": "done"})
    assert "pic.png → webp" in conv["detail"], conv
    err = B.map_event({"type": "tool", "tool": "convert_file",
                       "args": "~/a.mp4", "status": "error",
                       "message": "convert_file(~/a.mp4) — error after 9ms"})
    assert err["state"] == "error" and "Fix:" in err["detail"], err
    err2 = B.map_event({"type": "tool", "tool": "x", "args": "",
                        "status": "error",
                        "message": "x() — ERROR: ffmpeg missing"})
    assert "ffmpeg missing" in err2["detail"]

def area_legacy_research(i):
    s = B.map_event({"type": "research", "status": "searching",
                     "message": "🔍 Searching DuckDuckGo…", "progress": 2,
                     "done": 0, "total": 0})
    assert s["category"] == "web" and s["state"] == "running"
    assert "🔍" not in s["detail"]
    mid = B.map_event({"type": "research", "status": "ok", "done": 5,
                       "total": 8, "progress": 62,
                       "url": "https://debian.org/x",
                       "message": "🌐 5/8 sites — debian.org ok"})
    assert mid["done"] == 5 and mid["total"] == 8 and mid["progress"] == 62
    assert mid["state"] == "running"
    fin = B.map_event({"type": "research", "status": "ok", "done": 8,
                       "total": 8, "progress": 100, "message": "8/8"})
    assert fin["state"] == "done" and fin["detail"] == "8 sites read"
    none = B.map_event({"type": "research", "status": "search_done",
                        "done": 0, "total": 0, "progress": 100,
                        "message": "🌐 No sites found"})
    assert none["state"] == "done"
    tout = B.map_event({"type": "research", "status": "timeout",
                        "done": 1, "total": 8, "progress": -1,
                        "message": "🌐 Research timed out"})
    assert tout["state"] == "error" and "Fix:" in tout["detail"]

def area_queue(i):
    b = make_bridge()
    try:
        b._on_event({"type": "tool", "tool": "research", "args": "query=x",
                     "status": "running", "call_id": "a"})
        assert b.island["title"] == "Searching the web"
        b._on_event({"type": "research", "status": "ok", "done": 2,
                     "total": 4, "progress": 50, "message": "2/4"})
        assert b.island["call_id"] == "a"          # queued behind running
        assert len(b._queue) == 1
        b._on_event({"type": "tool", "tool": "research", "args": "query=x",
                     "status": "done", "call_id": "a"})
        assert b.island["state"] == "done"          # updated in place
        b._expire_current()
        assert b.island["call_id"] == "__research__"   # promoted
        # permission preempts a running event, running returns after
        b._expire_current()
        b._on_event({"type": "tool", "tool": "convert_file",
                     "args": "~/a.png format=jpg", "status": "running",
                     "call_id": "c"})
        b._on_event({"type": "island", "category": "permission",
                     "title": "Permission needed", "detail": "delete?",
                     "state": "waiting", "call_id": "p",
                     "approval_hash": "b" * 64})
        assert b.island["kind"] == "permission"
        b.answerPermission("once")
        assert b.island["call_id"] == "c"           # running restored
        # cap: flood while running
        for n in range(12):
            b._push(B.island("file", f"F{n}", "", "done", call_id=f"f{n}"))
        assert len(b._queue) <= 6
    finally:
        kill(b)

def area_autoshrink(i):
    b = make_bridge()
    try:
        b._push(B.island("file", "Folder created", "~/x", "done"))
        assert b._expiry.isActive() and b._expiry.interval() == B.DONE_MS == 2500
        b._expire_current()
        assert not b.islandExpanded
        b._push(B.island("convert", "Convert failed", "Fix: x", "error",
                         icon="error"))
        assert b._expiry.interval() == B.ERROR_MS == 5000
        b.dismissIsland()
        assert not b.islandExpanded
        b._push(B.island("permission", "Permission needed", "delete?",
                         "running", kind="permission", call_id="p"))
        assert not b._expiry.isActive()             # stays until answered
        b.answerPermission("deny")
        assert not b.islandExpanded
        b._push(B.island("web", "Searching", "", "running", call_id="r"))
        assert b._expiry.interval() == B.STALE_MS   # stale guard only
        b.toggleStatus()                            # blocked during event
        assert not b.statusOpen
        b._expire_current()
        b.toggleStatus()
        assert b.statusOpen
        b.toggleStatus()
        assert not b.statusOpen
    finally:
        kill(b)

def area_permission(i):
    b = make_bridge()
    try:
        b._clear_session_flag()
        assert b._perms.mode == "once" and b.permissionMode == "once"
        # Once: exact-hash answer only, mode NOT changed/downgraded,
        # set_mode never called.
        b._push(B.island("permission", "Permission needed", "delete x?",
                         "running", kind="permission",
                         call_id=f"p-once-{i}", approval_hash="c" * 64))
        b.answerPermission("once")
        assert b._perms.calls == [] and b._perms.mode == "once"
        assert b.permissionMode == "once" and not b.islandExpanded
        assert not B.SESSION_FLAG.exists()
        # Session: expiring flag file the backend reads; still no
        # set_mode (must not clear a persisted full grant).
        b._push(B.island("permission", "Permission needed", "delete x?",
                         "running", kind="permission",
                         call_id=f"p-session-{i}", approval_hash="d" * 64))
        b.answerPermission("session")
        assert b._perms.calls == []
        flag = json.loads(B.SESSION_FLAG.read_text())
        assert flag["session_allow"] is True
        assert flag["expires_at"] > flag["granted_at"]
        assert b.permissionMode == "session" and not b.islandExpanded
        # Full: persisted through core.permissions set_mode.
        b._push(B.island("permission", "Permission needed", "delete x?",
                         "running", kind="permission",
                         call_id=f"p-full-{i}", approval_hash="e" * 64))
        b.answerPermission("full")
        assert b._perms.mode == "full" and b.permissionMode == "full"
        assert not b.islandExpanded
        # Once while full must NOT downgrade full access.
        b._push(B.island("permission", "Permission needed", "shutdown?",
                         "running", kind="permission",
                         call_id=f"p-oncefull-{i}", approval_hash="f" * 64))
        b.answerPermission("once")
        assert b._perms.mode == "full" and b.permissionMode == "full"
        b._push(B.island("permission", "Permission needed", "delete y?",
                         "running", kind="permission", call_id=f"pd-{i}",
                         approval_hash="1" * 64))
        b.answerPermission("deny")
        assert b._perms.mode == "full"              # deny changes nothing
        rows = [json.loads(l) for l in B.ANSWERS.read_text().splitlines()]
        assert rows[-1]["answer"] == "deny"
        assert rows[-1]["approval_hash"] == "1" * 64
        assert {r["answer"] for r in rows} >= {"once", "session", "full"}
        by_hash = {r.get("approval_hash"): r["answer"] for r in rows}
        assert by_hash["c" * 64] == "once"
        assert by_hash["d" * 64] == "session"
        assert by_hash["e" * 64] == "full"
        # Tray/status setPermission keeps the flag file in sync.
        b.setPermission("session")
        assert B.SESSION_FLAG.exists() and b.permissionMode == "session"
        b.setPermission("once")
        assert not B.SESSION_FLAG.exists() and b.permissionMode == "once"
        # confirm: cancel runs nothing, confirm runs callable (fake _run)
        RUN_CALLS.clear()
        b.requestSystemConfirm("shutdown")
        assert b.island["kind"] == "confirm"
        b.answerConfirm(False)
        assert not any(c[:1] == ["systemctl"] for c in RUN_CALLS)
        b.requestSystemConfirm("restart")
        b.answerConfirm(True)
        app.processEvents()
        import time; time.sleep(0.05); app.processEvents()
        assert ["systemctl", "reboot"] in RUN_CALLS
    finally:
        kill(b)

def area_controls(i):
    b = make_bridge()
    try:
        MIC["muted"] = False
        b.toggleBackend()
        assert b.controller.calls == ["start"]
        assert b.island["title"] == "Starting Grim…"
        b._on_backend_state(True, False)
        assert b.backendRunning and b.state == "listening"
        b.toggleMic()
        assert b.micMuted and b.state == "muted"
        assert b.island["title"] == "Mic muted"
        b.toggleMic()
        assert not b.micMuted and b.state == "listening"
        b.setPermission("session")
        assert b.permissionMode == "session"
        assert b.island["category"] == "system"
        b.setReducedMotion(True)
        assert b.reducedMotion
        assert json.loads(B.CONFIG.read_text())["reducedMotion"] is True
        b.setReducedMotion(False)
        b.setAutostart(True)
        assert b.autostart
        b.setAutostart(False)
        assert not b.autostart
        RUN_CALLS.clear()
        b._on_backend_log("hello log")
        b.openLogs()
        assert any(c[:1] == ["xdg-open"] for c in RUN_CALLS)
        assert b.logs[-1] == "hello log"
        b._on_backend_state(False, True)
        assert b.crashed and b.state == "error"
    finally:
        kill(b)

def area_qml_source(i):
    qml = (ROOT / "frontend/qml/Main.qml").read_text()
    theme = (ROOT / "frontend/qml/Theme.qml").read_text()
    # "Convert"/TextField legitimately exist ONLY inside the
    # expanded drop card / ENV dialog (Mirza-requested).
    for banned in ('"Vault"', '"Research"', '"System"',
                   '"More"',
                   "openPanel", "GChip",
                   "sendTextCommand", "vaultUnlock", "research("):
        assert banned not in qml, f"idle/panel remnant in QML: {banned}"
    assert "DropArea" in qml and "handleDrop(" in qml
    assert "openEnvSettings()" in qml and "saveEnv(" in qml
    assert "grim.dropActions" in qml
    assert 'text: "Grim"' in qml
    assert "toggleMic()" in qml and "toggleBackend()" in qml
    assert qml.count("answerPermission(") == 3
    assert 'visible: win.kind === "permission"' in qml
    assert 'visible: win.kind === "confirm"' in qml
    assert "curveSpring" in theme and "motionIsland" in theme
    assert "reducedMotion ? 0" in theme
    assert "islandIdleW: 420" in theme and "islandIdleH: 64" in theme
    assert "trayAvailable" in qml and "Tray unavailable" in qml
    assert 'setPermission("once")' in qml       # status fallback actions
    # All 4 permission layers ALWAYS visible in status panel (not
    # tray-gated): Mirza could not see autonomous when tray existed.
    for label in ('text: "Once"', 'text: "Session"', 'text: "Full"',
                  'text: "🦾 Autonomous"',
                  'setPermission("autonomous")',
                  'primary: grim.permissionMode === "full"',
                  "PERMISSION — current: "):
        assert label in qml, label
    perm_row = qml.split("id: permissionRow")[0].rsplit("Row {", 1)[1]
    assert "trayAvailable" not in perm_row
    assert "islandStatusTrayH" in theme
    for icon in ("globe", "folder", "app", "volume", "brightness",
                 "mic", "play", "stop", "shield", "check", "error"):
        p = ROOT / f"frontend/assets/icons/{icon}.svg"
        assert p.exists() and 'stroke-width="1.8"' in p.read_text(), icon

def area_qml_loads(i):
    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickWindow  # noqa: F401
    seeds = [("idle", 452, 96), ("listening", 452, 96),
             ("thinking", 496, 120), ("searching", 496, 148),
             ("folder", 496, 120), ("plan", 452, 132),
             ("permission", 516, 188), ("done", 496, 120),
             ("error", 516, 136)]
    name, w, h = seeds[i % len(seeds)]
    b = make_bridge()
    b.seed_preview(name)
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("grim", b)
    engine.load(QUrl.fromLocalFile(str(ROOT / "frontend/qml/Main.qml")))
    roots = engine.rootObjects()
    assert roots, f"QML failed to load ({name})"
    win = roots[0]
    app.processEvents()
    assert (win.width(), win.height()) == (w, h), \
        (name, win.width(), win.height())
    assert not b.controller.calls                   # preview: no backend
    win.close(); engine.deleteLater(); kill(b)
    app.processEvents()

def area_preview_seeds(i):
    names = ["idle", "listening", "thinking", "searching",
             "folder", "plan", "permission", "done", "error"]
    b = make_bridge()
    try:
        name = names[i % len(names)]
        b.seed_preview(name)
        assert b.state in ("listening", "thinking") and b.backendRunning
        assert not b.controller.calls
        if name == "idle":
            assert not b.islandExpanded
        elif name == "searching":
            assert b.island["done"] == 5 and b.island["total"] == 8
            assert b.island["progress"] == 62
        elif name == "folder":
            assert b.island["state"] == "done"
            assert b.island["category"] == "file"
        elif name == "permission":
            assert b.island["kind"] == "permission"
            assert not b._expiry.isActive()
        elif name == "error":
            assert b.island["state"] == "error"
            assert "Fix:" in b.island["detail"]
    finally:
        kill(b)

def area_partial_tick(i):
    import time as _t
    b = make_bridge()
    try:
        B.EVENTS.parent.mkdir(parents=True, exist_ok=True)
        row = {"type": "island", "category": "file", "title": "Folder created",
               "detail": "~/x", "state": "done", "call_id": f"pt{i}"}
        line = json.dumps(row)
        B.EVENTS.write_text(line[:20])          # half-written, no newline
        b._events_pos = 0
        b._tick()
        assert not b.islandExpanded             # partial line not consumed
        assert b._events_pos == 0
        with open(B.EVENTS, "a") as f:
            f.write(line[20:] + "\n")          # rest lands
        b._tick()
        assert b.island["title"] == "Folder created"
        assert b._events_pos == len(line) + 1
        b._expire_current()
        # truncation/rotation resets the tail instead of sticking
        B.EVENTS.write_text(json.dumps({**row, "title": "Again",
                                        "call_id": f"pt2-{i}"}) + "\n")
        b._tick()
        assert b.island["title"] == "Again"
    finally:
        kill(b)

def area_tray_fallback(i):
    b = make_bridge()
    try:
        assert b.trayAvailable
        b.setTrayAvailable(False)
        assert not b.trayAvailable
        assert "Tray unavailable" in b.lastActivity
        # status actions remain reachable without a tray
        for slot in ("toggleBackend", "toggleMic", "setPermission",
                     "openLogs", "toggleStatus"):
            assert callable(getattr(b, slot)), slot
        b.toggleStatus()
        assert b.statusOpen
        b.setTrayAvailable(True)
        assert b.trayAvailable
    finally:
        kill(b)

AREAS = {
    "island_map": (area_island_map, 20),
    "legacy_tool": (area_legacy_tool, 20),
    "legacy_research": (area_legacy_research, 15),
    "queue": (area_queue, 15),
    "autoshrink": (area_autoshrink, 15),
    "permission": (area_permission, 15),
    "controls": (area_controls, 15),
    "qml_source": (area_qml_source, 10),
    "qml_loads": (area_qml_loads, 10),
    "preview_seeds": (area_preview_seeds, 10),
    "partial_tick": (area_partial_tick, 10),
    "tray_fallback": (area_tray_fallback, 10),
}

def main():
    wanted = sys.argv[1:] or list(AREAS)
    total = passed = 0
    for name in wanted:
        fn, loops = AREAS[name]
        ok = 0
        for i in range(loops):
            total += 1
            try:
                fn(i); ok += 1; passed += 1
            except Exception as e:
                print(f"  FAIL {name}[{i}]: {type(e).__name__}: {e}")
        print(f"{name}: {ok}/{loops} loops passed")
    print(f"TOTAL: {passed}/{total} loops passed")
    return 0 if passed == total else 1

if __name__ == "__main__":
    raise SystemExit(main())
