#!/usr/bin/env python3
"""Grim Dynamic Island entry 💀 PySide6 + QML.

Usage:
  .venv/bin/python frontend/main.py [--autostart-backend]
  .venv/bin/python frontend/main.py --preview idle \
      --screenshot frontend/preview-idle.png
Preview seeds (idle|listening|thinking|searching|folder|plan|
permission|done|error) render a seeded
island state WITHOUT starting the backend (and preview guards every
mutating slot, so a screenshot run can never touch mic/permissions/
files). Tray holds every hidden action (show/hide, start/stop, mic,
permission, autostart, reduced motion, logs, shutdown/restart
confirm, quit) — the pill stays clean.
Hotkey: in-app Ctrl+G toggle, Ctrl+M mic.
No system tray (GNOME without AppIndicator)? Fallback: pill stays
visible and clicking it opens the status panel with the tray actions
(start/stop, mic, permission, logs) — nothing becomes unreachable.
Quitting (tray Quit, window close without tray, screenshot done)
stops the backend via aboutToQuit — agent.py is never orphaned, and
a lock file keeps a second frontend (duplicate backend) from starting.
The pill is draggable (QML startSystemMove) and its position is
clamped to the screen's available geometry on restore, on expand
and on screen changes, so it can never strand off-screen. A
permission/confirm ask shows, raises and activates the window
(bridge.permissionRequested) so it is seen and Esc can deny it.
Accessibility stays enabled (no QT_ACCESSIBILITY=0): Grim's own
desktop control reads AT-SPI, and the pill must be readable too.
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
POS = Path(os.path.expanduser("~/.config/grim/frontend-pos.json"))
# Lock sits beside the island event file (same GRIM_EVENTS_FILE /
# HOME resolution as the backend writer + bridge tailer).
try:
    from frontend.backend_controller import events_file as _events_file
    LOCK = _events_file().parent / "frontend.lock"
except Exception:  # pragma: no cover
    LOCK = Path(os.path.expanduser(
        "~/.local/share/grim/frontend.lock"))
PREVIEWS = ("idle", "listening", "thinking", "searching",
            "folder", "plan", "permission", "done", "error",
            "wifi", "cpu", "git", "vault", "convert", "screenshot",
            "bluetooth", "printer", "docker", "backup", "brightness",
            "youtube", "status", "autonomous")
USAGE = ("usage: main.py [--autostart-backend] "
         "[--preview idle|listening|thinking|searching|folder|"
         "plan|permission|done|error|wifi|cpu|git|vault|convert|"
         "screenshot|bluetooth|printer|docker|backup|brightness|"
         "youtube] "
         "[--screenshot PATH]")


def parse_args(argv):
    """Qt-free argv parsing (unit-testable). Returns a dict; raises
    ValueError with a user-facing message on unknown flags or a
    missing flag value (--preview/--screenshot at end of argv, or
    followed by another flag) instead of IndexError."""
    opts = {"preview": None, "screenshot": None, "autostart_backend": False}
    i = 0
    while i < len(argv):
        arg = argv[i]
        name, eq, inline = arg.partition("=")
        if name in ("--preview", "--island", "--screenshot"):
            if eq:
                value = inline
            elif i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                i += 1
                value = argv[i]
            else:
                raise ValueError(f"{name} needs a value\n{USAGE}")
            if not value:
                raise ValueError(f"{name} needs a value\n{USAGE}")
            opts["preview" if name != "--screenshot" else "screenshot"] = value
        elif arg == "--autostart-backend":
            opts["autostart_backend"] = True
        elif arg in ("-h", "--help"):
            opts["help"] = True
        else:
            raise ValueError(f"unknown argument {arg!r}\n{USAGE}")
        i += 1
    if opts["preview"] is not None and opts["preview"] not in PREVIEWS \
            and not opts["preview"].startswith(("cap:", "tool:")):
        raise ValueError(f"unknown preview {opts['preview']!r}, "
                         f"use {PREVIEWS}\n{USAGE}")
    return opts


def clamp_position(x, y, width, height, screen):
    """Clamp a window position into a screen's available geometry.
    Pure/Qt-free (screen = (sx, sy, sw, sh)) so it is unit-testable.
    A saved position from another monitor/resolution, or an island
    expanding near an edge, can never strand the pill off-screen;
    a window larger than the screen pins to the screen origin."""
    sx, sy, sw, sh = screen
    max_x = sx + max(0, sw - width)
    max_y = sy + max(0, sh - height)
    return (min(max(int(x), sx), max_x), min(max(int(y), sy), max_y))


def snap_position(x, y, width, height, screen, threshold=24):
    """Snap a dropped pill to screen edges/centre within threshold.
    Pure/Qt-free, unit-testable. Returns the snapped (x, y); the
    caller clamps afterwards, so snapping can never go off-screen."""
    sx, sy, sw, sh = screen
    targets_x = (sx, sx + (sw - width) // 2, sx + sw - width)
    targets_y = (sy, sy + sh - height)
    nx = next((t for t in targets_x if abs(x - t) <= threshold), x)
    ny = next((t for t in targets_y if abs(y - t) <= threshold), y)
    return (int(nx), int(ny))


def build_tray(app, win, bridge):
    """Tray = all hidden/settings actions; pill has none of these.
    Returns None when no system tray exists (fallback in status panel)."""
    from PySide6.QtGui import QAction, QIcon
    from PySide6.QtWidgets import QMenu, QSystemTrayIcon
    if not QSystemTrayIcon.isSystemTrayAvailable():
        bridge.setTrayAvailable(False)
        print("⚠️ No system tray available (GNOME needs an AppIndicator "
              "extension). Fallback: click the Grim pill — the status "
              "panel carries start/stop, mic, permission and logs.",
              file=sys.stderr)
        win.show()
        return None
    bridge.setTrayAvailable(True)
    icon = QIcon(str(ROOT / "frontend/assets/skull.svg"))
    tray = QSystemTrayIcon(icon, app)
    tray.setToolTip("Grim 💀")
    menu = QMenu()
    menu.addAction("Show / Hide", lambda: win.setVisible(not win.isVisible()))
    start_act = menu.addAction("Start Grim", bridge.toggleBackend)
    mic_act = menu.addAction("Mute mic", bridge.toggleMic)
    perm = menu.addMenu("Permission")
    perm_acts = {}
    for mode in ("once", "session", "full", "autonomous"):
        act = QAction("🦾 Autonomous" if mode == "autonomous"
                      else mode.capitalize(), menu, checkable=True)
        act.triggered.connect(lambda _=False, m=mode:
                              bridge.setPermission(m))
        perm.addAction(act)
        perm_acts[mode] = act
    auto_act = QAction("Autostart", menu, checkable=True)
    auto_act.triggered.connect(lambda on: bridge.setAutostart(on))
    menu.addAction(auto_act)
    motion_act = QAction("Reduced motion", menu, checkable=True)
    motion_act.triggered.connect(lambda on: bridge.setReducedMotion(on))
    menu.addAction(motion_act)
    menu.addAction("Open logs", bridge.openLogs)
    menu.addAction("🔑 API Keys / ENV…", bridge.openEnvSettings)
    menu.addSeparator()
    menu.addAction("Restart system…",
                   lambda: bridge.requestSystemConfirm("restart"))
    menu.addAction("Shutdown system…",
                   lambda: bridge.requestSystemConfirm("shutdown"))
    menu.addSeparator()
    menu.addAction("Quit", app.quit)

    def refresh():
        stopping = getattr(bridge, "backendStopping", False)
        start_act.setText("Stopping Grim…" if stopping
                          else "Stop Grim" if bridge.backendRunning
                          else "Start Grim")
        start_act.setEnabled(not stopping)
        mic_act.setText("Unmute mic" if bridge.micMuted else "Mute mic")
        for mode, act in perm_acts.items():
            act.setChecked(bridge.permissionMode == mode)
        auto_act.setChecked(bridge.autostart)
        motion_act.setChecked(bridge.reducedMotion)
        tray.setToolTip(
            f"Grim 💀 {bridge.syncState} · {bridge.permissionMode}"
            + (f" · {bridge.queueCount} queued"
               if bridge.queueCount else ""))
    menu.aboutToShow.connect(refresh)
    bridge.changed.connect(refresh)
    refresh()
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda r: win.setVisible(not win.isVisible())
        if r == QSystemTrayIcon.ActivationReason.Trigger else None)
    tray.show()
    return tray


def main(argv=None):
    try:
        opts = parse_args(list(sys.argv[1:] if argv is None else argv))
    except ValueError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2
    if opts.get("help"):
        print(USAGE)
        return 0
    preview, screenshot = opts["preview"], opts["screenshot"]

    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    # Accessibility deliberately NOT disabled: no QT_ACCESSIBILITY=0.
    # The pill exposes Accessible names and Grim's AT-SPI desktop
    # control must be able to read its own island.
    os.environ.setdefault("QT_LOGGING_RULES", "qt.text.font.db=false")
    from PySide6.QtCore import QLockFile, QTimer, QUrl
    from PySide6.QtGui import QFont, QKeySequence, QShortcut
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickWindow  # noqa: F401 (registers cast)
    from PySide6.QtWidgets import QApplication
    from frontend.bridge import GrimBridge

    app = QApplication(sys.argv)
    app.setApplicationName("Grim")
    _font = QFont()
    _font.setFamilies(["Inter", "Ubuntu", "Noto Sans", "sans-serif"])
    app.setFont(_font)
    # Quit only from tray when a tray exists; without one, closing the
    # pill must quit or Grim would be unreachable. build_tray refines.
    app.setQuitOnLastWindowClosed(False)

    # Single frontend instance (preview/screenshot exempt): a second
    # pill would mean a second Start button and duplicate backends.
    lock = None
    if not preview and not screenshot:
        try:
            LOCK.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(LOCK.parent, 0o700)
        except OSError:
            pass
        lock = QLockFile(str(LOCK))
        lock.setStaleLockTime(0)
        if not lock.tryLock(100):
            print("⚠️ Grim frontend already running — not starting a "
                  "duplicate.", file=sys.stderr)
            return 0

    bridge = GrimBridge(preview=bool(preview or screenshot))
    # No orphan backend: every quit path stops agent.py first.
    app.aboutToQuit.connect(bridge.shutdown)
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("grim", bridge)
    engine.load(QUrl.fromLocalFile(str(ROOT / "frontend/qml/Main.qml")))
    if not engine.rootObjects():
        print("❌ QML failed to load", file=sys.stderr)
        bridge.shutdown()
        return 1
    win = engine.rootObjects()[0]

    def show_and_activate():
        """Permission/confirm ask: surface the pill and give it
        focus so Mirza sees the exact ask and Esc denies/cancels."""
        win.show()
        win.raise_()
        win.requestActivate()
    bridge.permissionRequested.connect(show_and_activate)
    if preview:
        bridge.seed_preview(preview)    # seeded island, NO backend

    def screen_rect():
        g = app.primaryScreen().availableGeometry()
        return (g.x(), g.y(), g.width(), g.height())

    screen = screen_rect()
    try:
        p = json.loads(POS.read_text())
        start_x, start_y = int(p["x"]), int(p["y"])
    except Exception:
        start_x = screen[0] + (screen[2] - win.width()) // 2
        start_y = screen[1] + screen[3] - win.height() - 70
    # Clamp the restored position: a saved spot from another monitor
    # or resolution must never strand the pill off-screen.
    cx, cy = clamp_position(start_x, start_y, win.width(), win.height(),
                            screen)
    win.setX(cx); win.setY(cy)

    # Grow upward from the bottom edge + keep horizontal centre, so the
    # island expands like an island instead of pushing down over the dock.
    # Expansion is clamped to the screen too (near-edge islands).
    anchor = {"bottom": win.y() + win.height(),
              "cx": win.x() + win.width() // 2, "busy": False}
    def reanchor():
        if anchor["busy"] or screenshot:
            return
        anchor["busy"] = True
        nx, ny = clamp_position(anchor["cx"] - win.width() // 2,
                                anchor["bottom"] - win.height(),
                                win.width(), win.height(), screen_rect())
        win.setX(nx); win.setY(ny)
        anchor["busy"] = False
    win.widthChanged.connect(reanchor)
    win.heightChanged.connect(reanchor)
    # Monitor/resolution change: re-clamp into the new geometry.
    app.primaryScreen().availableGeometryChanged.connect(
        lambda _g: reanchor())

    def save_pos():
        if anchor["busy"] or preview or screenshot:
            return
        # Dragging (QML startSystemMove) lands here: clamp the drop
        # point on-screen before anchoring/saving it.
        sx2, sy2 = snap_position(win.x(), win.y(), win.width(),
                                 win.height(), screen_rect())
        nx, ny = clamp_position(sx2, sy2, win.width(),
                                win.height(), screen_rect())
        if (nx, ny) != (win.x(), win.y()):
            anchor["busy"] = True
            win.setX(nx); win.setY(ny)
            anchor["busy"] = False
        anchor["bottom"] = win.y() + win.height()
        anchor["cx"] = win.x() + win.width() // 2
        try:
            POS.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(POS, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps({"x": win.x(), "y": win.y()}))
        except OSError:
            pass
    win.xChanged.connect(save_pos); win.yChanged.connect(save_pos)

    tray = (None if preview in ("status", "autonomous")
            else build_tray(app, win, bridge))  # keep alive
    if tray is None:
        app.setQuitOnLastWindowClosed(True)  # no tray to quit from
    QShortcut(QKeySequence("Ctrl+G"), win,
              activated=lambda: win.setVisible(not win.isVisible()))
    QShortcut(QKeySequence("Ctrl+M"), win, activated=bridge.toggleMic)

    # First run / missing keys: open the ENV dialog inside Grim —
    # no folder hunting, no .env paste by hand.
    if not preview and not screenshot:
        try:
            from core.env_config import env_ready
            ready, _errs = env_ready(ROOT)
            if not ready:
                QTimer.singleShot(400, bridge.openEnvSettings)
        except Exception:
            pass
    if opts["autostart_backend"] and not preview and not screenshot:
        QTimer.singleShot(600, bridge.toggleBackend)

    if screenshot:
        out = screenshot
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            win.setProperty("effectsEnabled", False)
        def grab():
            try:
                import shiboken6
                qw = shiboken6.wrapInstance(
                    shiboken6.getCppPointer(win)[0], QQuickWindow)
                result = qw.contentItem().grabToImage()
                result.ready.connect(lambda: save_grab(result.image()))
            except Exception as e:
                print(f"❌ screenshot failed: {e}", file=sys.stderr)
                app.exit(1)
        def save_grab(img):
            from PySide6.QtGui import (QColor, QImage, QLinearGradient,
                                       QPainter, QRadialGradient)
            bg = QImage(img.size(), QImage.Format_ARGB32)
            grad = QLinearGradient(0, 0, 0, bg.height())
            grad.setColorAt(0, QColor("#141126"))
            grad.setColorAt(1, QColor("#0a0812"))
            p = QPainter(bg); p.fillRect(bg.rect(), grad)
            glow = QRadialGradient(bg.width() / 2, bg.height(),
                                   bg.width() * 0.75)
            glow.setColorAt(0, QColor(139, 92, 246, 70))
            glow.setColorAt(1, QColor(139, 92, 246, 0))
            p.fillRect(bg.rect(), glow)
            p.drawImage(0, 0, img); p.end()
            bg.save(out)
            print(f"📸 saved {out} {bg.width()}x{bg.height()}")
            app.quit()
        QTimer.singleShot(1600, grab)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
