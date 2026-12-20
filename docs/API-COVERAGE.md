# Grim Linux API coverage 🖥️💀

Direct API/CLI layers Grim can drive by voice — no screenshot, no
vision, no GUI clicking where a real API exists.

**Before `system_api`: 15/20 layers. After: ~20/20 wired**
(the last 5 via the new `system_api` voice tool →
`hands/system_api.py`; "~" until Mirza's live Zorin retest —
auto-test steps 19–23 probe UDisks/Mutter/xinput/CUPS/fwupd
read-only. Wired ≠ live-proven.)

| # | Layer | Tool | Before | After |
|---|-------|------|--------|-------|
| 1 | AT-SPI accessibility (elements/bounds) | `desktop_snapshot` / `desktop_action` | ✅ | ✅ |
| 2 | X11 windows/input (wmctrl/xdotool/XTest) | `desktop_action` | ✅ | ✅ |
| 3 | GNOME settings (gsettings/dconf) | `system_action` | ✅ | ✅ |
| 4 | logind D-Bus (power/brightness/session) | `system_action` | ✅ | ✅ |
| 5 | UPower (battery) | `system_action` / `watchdog` | ✅ | ✅ |
| 6 | NetworkManager (nmcli, Wi-Fi) | `system_action` | ✅ | ✅ |
| 7 | BlueZ (bluetoothctl) | `system_action` | ✅ | ✅ |
| 8 | PipeWire/PulseAudio (pactl/wpctl) | `desktop_action` volume | ✅ | ✅ |
| 9 | systemd services (systemctl) | `shell_task` / `watchdog` | ✅ | ✅ + `system_api service_*` |
| 10 | journald (journalctl) | `shell_task` | ✅ | ✅ + `system_api journal_errors` |
| 11 | Packages (apt/dpkg + grim-helper) | `shell_task` | ✅ | ✅ + `system_api package_*` |
| 12 | GIO/xdg (trash, open, mime) | `file_action` | ✅ | ✅ |
| 13 | MPRIS media (playerctl) | `desktop_action` / extras | ✅ | ✅ |
| 14 | power-profiles-daemon | `system_action power_mode` | ✅ | ✅ |
| 15 | sysfs backlight / brightnessctl | `system_action brightness` | ✅ | ✅ |
| 16 | UDisks2 (drives, mount/unmount/eject, SMART) | `system_api udisks_*` | ❌ | ✅ wired |
| 17 | Mutter DisplayConfig (monitors/scale) | `system_api mutter_display` | ⚠️ xrandr only | ✅ wired |
| 18 | XInput (touchpad/mouse/keyboard, pointer speed) | `system_api xinput_*` / `pointer_speed` | ❌ | ✅ wired |
| 19 | CUPS (printers/jobs/default) | `system_api cups_*` | ❌ | ✅ wired |
| 20 | fwupd (firmware updates) | `system_api fwupd_*` | ❌ | ✅ wired |

## `system_api` gate (single Grim gate, no second layer)

Classification lives in `hands/system_api.py`
(`READ_ONLY` / `CONFIRM_ACTIONS` / `needs_confirm(action)`);
`agent.py` only enforces it:

- **Read-only** (`udisks_list`, `mutter_display`, `xinput_list`,
  `cups_list`, `fwupd_updates`, `journal_errors`, …): no confirm,
  even in once mode.
- **Normal** (e.g. `udisks_mount`, `xinput_enable`,
  `pointer_speed`, `cups_cancel`, `cups_default`,
  `portal_screenshot`/`portal_notify`, `fprintd_verify`):
  unified once/session/full gate.
- **Destructive** (`fwupd_install`, `package_install`,
  `package_remove`, `service_restart`, `xinput_disable`,
  `udisks_unmount`, `udisks_eject`): **normal gate** — Once asks
  once per exact action, Session/Full/Autonomous direct with no
  ask. Only shutdown/restart/pay always confirm
  (`core/permissions.py:ALWAYS_CONFIRM`). Island shows the real
  title (e.g. "Disabling input device") via
  `core/harness.py:island_for_tool`.

Voice examples: "list my drives", "list printers", "any firmware
updates?", "show journal errors", "turn the touchpad off"
(list first for the exact device name; normal gate).

Also covered by `system_api` beyond the 20 counted layers:
xdg-desktop-portal, colord, AccountsService, fprintd,
ModemManager, GeoClue2 (read-only status actions).

Tool count: **37** voice tools currently registered in
`agent.py` (`TOOL_COUNT == 37`, verified by registry tests;
`system_api` was the 31st when this doc was first written).

## Small controls + deep input (added)
| Layer | Tool | Status |
|---|---|---|
| Drag-drop / tile / snap / workspace / monitor | small_controls | wired, bounds coords |
| Clipboard history 20 / paste nth | small_controls | wired |
| Text select/copy/cut/paste/undo/redo/find-replace | small_controls | wired (find-replace best-effort per app) |
| Macros record/replay | small_controls | wired, replay confirm |
| Conditional + file-watch triggers | small_controls | stored + check (no background daemon yet — honest gap) |
| Notifications list/clear | small_controls | partial: freedesktop API has no history list; clear by id |
| Screenshot region/window, magnifier, keyboard layout, lock state, mouse/idle/lock settings | small_controls | wired |
| XTest keyboard/mouse primitives, smooth move, drag, scroll, hover, sequences | input_control | wired, focus-verified |
| ydotool / evdev-uinput | input_control | fallback/stub + scripts/install-input.sh gated |
| AT-SPI invoke first | input_control click_name | wired via x11_hands |

Honest remaining gaps: trigger background daemon, notification history (API limit),
Wayland input (X11 first), canvas/game vision, CAPTCHA. Live Zorin retest = proof.
