# Input Control ⌨️🖱️

`hands/input_hands.py` — low-level keyboard/mouse injection for Grim,
text-only, no screenshots. One entry point:

```python
from hands import input_hands
input_hands.action(action, target="", text="") -> str
input_hands.ACTIONS          # tuple of every action
input_hands.READ_ONLY        # {"active_window", "backend_status", "mouse_position"}
input_hands.CONFIRM_ACTIONS  # normal-gate class: Once asks once,
                             # Session/Full/Autonomous direct
input_hands.needs_confirm(action, target="", text="") -> bool
```

`_runner`, `_sleep`, `_rng` (seeded in tests), `_uinput_factory`
are module-level and patchable; tests mock the kernel boundary and
never send real input or create a real device.

## Backend ladder

First rung that can do the job wins. A failure on one rung falls
through to the next for that action (key presses release first —
nothing is double-sent or left stuck).

| # | Backend | Used for | Notes |
|---|---------|----------|-------|
| 1 | AT-SPI invoke | `click_name` | Delegates to `hands.x11_hands.click_by_name`. Element by exact name, **no coordinates** — always prefer over raw x,y. |
| 2 | **evdev/uinput** | keys, typing, mouse, buttons, wheel | **Real virtual keyboard+mouse** (`Grim Virtual Input`): python-evdev when importable, else direct `/dev/uinput` ioctls + `input_event` structs via `fcntl`/`struct` (zero dependency). ABS_X/Y + REL_X/Y (negative/multi-monitor coords via relative delta), REL_WHEEL/HWHEEL, BTN_LEFT/RIGHT/MIDDLE, full KEY_* map, SYN_REPORT framing. Singleton device, created on first use, destroyed on reset; creation failure is cached 60 s and falls through. Needs `/dev/uinput` writable — see Install. |
| 3 | ydotool | keys, typing, mouse, buttons, wheel | Only when the binary **and** a live `ydotoold` socket (`$YDOTOOL_SOCKET`, default `/tmp/.ydotool_socket`) exist — the binary alone lies. Wayland-capable. |
| 4 | xdotool (XTest) | everything + probes | X11 fallback; still the focus/pointer probe (`getactivewindow`, `getmouselocation`, `getdisplaygeometry`). |

`GRIM_INPUT_BACKEND=auto|uinput|ydotool|xdotool` forces a rung.
`backend_status` (read-only) lists all rungs and the **active
backend** that will serve the next raw input.

## Human motion

- **Mouse paths** (`mouse_move_smooth`, click/drag/hover/scroll
  positioning, sequence `move`): cubic-bezier curve with a
  perpendicular bow, ease-in-out (smootherstep) acceleration,
  **Fitts-law duration** `0.08 + 0.13·log2(D/W + 1)` clamped
  0.12–1.2 s, decaying micro-jitter (≤2 px, zero at the target),
  and on moves >80 px a bounded **overshoot + correct** (≤12 px
  past, exact landing). Final point is always exactly the target.
- **Clicks:** human path to the bounds-proven centre, press dwell
  45–110 ms, double-click interval 90–160 ms.
- **Drag:** human path in, grab dwell 150–300 ms, held bezier path,
  settle 150–300 ms, release guaranteed (`finally` + hold registry).
- **Scroll:** per-notch wheel events with **inertia** spacing
  (ease-out: fast first notches, slowing tail).
- **Typing (ASCII):** variable inter-key delays (~22 cps default,
  `target`=cps scales it), word/punctuation/sentence/thinking
  pauses, key dwell 35–85 ms. uinput sends real per-key events
  (shift handled); ydotool/xdotool send word chunks with the same
  delay profile. Focus re-checked every ~40 chars / per chunk.
- All math is pure (`_human_path`, `_fitts_duration`,
  `_typing_delays`, `_scroll_inertia_delays`) with an injectable
  seeded RNG, so tests assert endpoints, monotonic progress,
  jitter/overshoot bounds and delay profiles deterministically.

## Actions

| Action | target | text | Normal-gate class? (Once asks once; Session/Full/Autonomous direct) |
|--------|--------|------|----------|
| `key_combo` | — | combo, e.g. `ctrl+s` | only normal-gate combos |
| `key_down` / `key_up` | — | combo | `key_down` yes |
| `key_hold` | seconds (cap 5) | combo | yes |
| `type_text` | speed cps (optional) | text to type | no |
| `mouse_move` | `x,y` | — | no |
| `mouse_move_smooth` | `x,y` | steps (optional; default from Fitts duration) | no |
| `mouse_position` | — | — | read-only |
| `click` / `double_click` / `right_click` / `middle_click` | `x,y` | `bounds:bx,by,w,h` proof | no |
| `mouse_down` / `mouse_up` | `x,y` (down) | `left\|bounds:bx,by,w,h` (down) | `mouse_down` yes |
| `drag` | `x1,y1,x2,y2` | `steps\|bounds:..;bounds:..` | no |
| `scroll` | `down:5`, `up`, `down:5@x,y` (amount cap 50) | bounds proof for `@x,y` | no |
| `hover` | `x,y` | seconds (cap 10) | no |
| `click_name` | exact AT-SPI element name | — | no |
| `sequence` | — | JSON step list | yes |
| `focus_window` | exact full title **or** window id (`0x…`) | — | no |
| `active_window` | — | — | read-only |
| `backend_status` | — | — | read-only |

Coordinates are validated ±10000 (negative = left/top monitor).
Click/drag/scroll@coords/mouse_down require explicit snapshot
**bounds proof** whose centre equals the coordinate — raw/guessed
coordinates and click-at-current-position are refused.

### Key combos

Lowercase normalization at parity with `x11_hands.normalize_key`:
`Ctrl+N` → `ctrl+n` (a capital with Ctrl/Alt/Super does **not** add
Shift); only a bare capital becomes `shift+<lower>`. Named keys keep
X keysym case (`Return`, `F4`, `Page_Down`) and map to evdev codes
for the uinput/ydotool rungs. Invalid combos are rejected with
nothing run.

### type_text

- ASCII → human typing (above).
- Non-ASCII (Urdu, symbols, emoji) → clipboard paste: save
  clipboard, set it, **readback-verify**, focus re-check, `Ctrl+V`
  (via the backend ladder), restore + readback-verify restore.
  Caveat: terminals usually paste with `Ctrl+Shift+V`.
- Tabs refused (focus traversal). Cap 4000 chars.

### sequence

JSON steps `key` / `type` / `click_name` / `wait` / `move`
(human path), max 50. **All steps validated before any runs.**
Active window id is checked before every step; a focus change
aborts unless the step sets `"allow_focus_change": true`.

## Safety

- **Secrets are never typed** (labelled-secret text or a
  password/OTP target is refused, in `type_text` and sequences).
- **Session/shutdown combos refused outright:**
  `Ctrl+Alt+Delete`, `Ctrl+Alt+BackSpace`, `Ctrl+Alt+F1..F12`,
  `Alt+SysRq`. **Normal gui_action (not always-confirm):** `Alt+F4`, `Super+L`, `Ctrl+Alt+L` — Once asks once, Session/Full/Autonomous direct. Only shutdown/restart/pay always confirm.
- **Hold/drag always release** (`finally` + auto-release registry,
  15 s). `key_up`/`mouse_up` are never blocked by focus/proof.
- **Focus verified** before key/type/paste/scroll; unverifiable or
  changed focus aborts before input is sent.
- **Rate limit** 50 ms between mutating actions; **anti-loop**
  same action >30×/10 s refused.
- Absent backends are honest: `ERROR: no input backend available
  … Run ./scripts/install-input.sh`. Nothing claims unverified
  success.

## Install

```bash
./scripts/install-input.sh
```

Interactive and gated — explains each step, asks before any sudo
change. Installs `xdotool ydotool xclip wmctrl python3-evdev`,
then (separate confirm) the udev rule + `input` group for
`/dev/uinput`:

```
KERNEL=="uinput", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"
```

⚠️ **`/dev/uinput` access is powerful:** any process running as a
user in the `input` group can inject keyboard/mouse input —
keylogger-level trust. It enables Grim's top backend (real virtual
device, also works where XTest cannot); xdotool on X11 needs none
of it and remains the fallback. Log out/in after the group change,
then verify with `backend_status` (active backend should read
`uinput`). `ydotool` additionally needs `ydotoold` running.

## Tests

```bash
python3 -m unittest tests.test_input_hands
```

Mocked runner/sleep/RNG/kernel boundary only: motion math
(bezier endpoints, monotonic ease/progress, jitter + overshoot
bounds, Fitts growth/clamp, scroll inertia, typing delay profile),
key/char mapping, uinput struct packing + create/destroy ioctls +
SYN-framed events + negative-coord REL delta, backend preference
(uinput > ydotool > xdotool) and failure fallthrough, plus the
full safety/bounds/focus/sequence suite. No real input is sent and
no real uinput device is created.

## Honest limits

- uinput ABS range is sized from the primary display geometry;
  coordinates outside it (other monitors) move by REL delta from
  the last known position, so the first out-of-range move after
  startup clamps into the primary screen.
- ydotool rung needs its daemon; without the socket it is skipped
  even if the binary exists.
- Clipboard restore is best effort and reported honestly.
- Human motion is a model, not a recording: it looks hand-like
  (curve, easing, jitter, overshoot) but is not anti-detection
  grade and is not meant to be.
