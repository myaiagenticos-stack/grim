# Grim Frontend 💀 Dynamic Island (PySide6 + QML)

Dark-glass violet-glow pill. **Idle it is only** a compact 420×64 island:
skull orb + state dot + "Grim" + waveform + tiny mic + start/stop.
No chips, no button rows, no text input, no panels, no permission
segmented control. Real backend events expand the pill; everything else
lives in the tray or behind voice.

## Island states

| Event | Pill | Shows |
|---|---|---|
| idle / listening | 420×64 | orb, Grim, waveform, mic, play/stop |
| web | 464×116 | globe, query, live `done/total`, progress bar, result count |
| file / app / convert / vault / reminder | 464×88–116 | icon, title, path/name, spinner → check; convert shows progress |
| system (volume/brightness/power) | 420×100 | icon, value bar |
| permission | 484×140 | shield, exact ask, **Once / Session / Full** (+ ✕ deny) — buttons exist only here |
| confirm (shutdown/restart/pay) | 484×140 | Cancel / Confirm, same island style |
| error | 484×104 | shake, red border, exact `Fix: …` text |
| thinking / speaking | 464×88 | state title; shrinks back on listening |
| status (click idle pill) | 464×288 | state, backend, permission mode, mic, last activity, logs tail — info only, no feature buttons |

Motion: spring-ish size/radius Behavior (`Theme.motionIsland` 440ms,
`curveSpring` overshoot), opacity+scale crossfade between idle/event/
status content, error shake. Reduced motion (tray toggle, persisted in
`~/.config/grim/frontend.json`) collapses every duration to 0.
The window grows upward from its bottom edge and keeps its horizontal
centre, so expansion never pushes over the dock.

Queue rules (`frontend/bridge.py`): same `call_id` updates in place
(spinner → check, live counts); a second running event queues (cap 6);
permission/confirm preempts and the interrupted running event returns
after answering; direct user actions (mic, permission change, logs)
preempt for instant feedback. **Auto-shrink: done 2.5s, error 5s,
permission/confirm never (until answered)**, running has a 90s stale
guard only.

## Event schema (`~/.local/share/grim/events.jsonl`, tailed by bridge)

Preferred (backend emits):

```json
{"type":"island","category":"web|file|app|system|convert|vault|reminder|permission|error|state",
 "title":"Searching the web","detail":"query — 5 of 8 sites read",
 "state":"running|done|error|waiting","progress":62,"done":5,"total":8,
 "value":-1,"call_id":"abc123","approval_hash":"<sha256, permission only>"}
```

- `progress` 0–100 or `-1` (none); derived from `done/total` if absent.
- `value` 0–100 for volume/brightness bars, else `-1`.
- `category:"permission"` **with `state:"waiting"`** → Once/Session/Full
  island, carrying `approval_hash` (sha256 of the exact approval key) +
  `call_id`. Any other state is a plain status island — a
  `permission_status` query never shows permission buttons. Add
  `"confirm":true` (also waiting) for Cancel/Confirm (shutdown/restart/pay).
  The backend closes a voice-answered ask with a `permission`/`done`
  island on the same `call_id` (updates in place, then shrinks).
- The bridge tail is partial-line safe: a half-written last line is
  held until its newline lands, never dropped.
- `category:"state"` with title `Thinking`/`Speaking` expands briefly;
  `Listening`/`Idle` shrinks back to the compact pill.
- Error events must put the exact fix in `detail` (`Fix: …`).

Legacy rows are mapped automatically, so the island works even if the
backend only emits the old protocol:

- `{"type":"tool","tool":"convert_file","args":"~/a.png format=webp","status":"running|done|error","call_id":…}`
  → classified by tool name into web/file/app/system/convert/vault/
  reminder (folder create/rename/copy/write, app launch/close, volume/
  brightness value parsed from args, vault lock/unlock…).
- `{"type":"research","done":5,"total":8,"message":"…","progress":62,"status":"ok"}`
  → web island with live counts; `timeout` → error with fix text.
- `{"type":"backend","state":"listening|off|error"}` → started/stopped/
  crashed island. Other `{type,message}` rows → small system island.

Secrets (`password=`, `api_key=`, `token=`…) are redacted from every
title/detail before QML sees them.

## Permission answers (closed loop)

Every answer appends
`{"ts":…, "call_id":…, "approval_hash":…, "answer":"once|session|full|deny","detail":…}`
to `~/.local/share/grim/island-answers.jsonl`. The backend
(`agent.py`) tails that file in **every gate check and in the transcript
handler** and in a background watcher thread, so a tap
auto-executes the exact stored pending action immediately — no
model retry, no restart, no re-ask:

- **Once** approves ONLY the exact pending `approval_hash` (single-use,
  120s). It changes no mode and never downgrades full/session.
- **Session** writes `~/.local/share/grim/session-allow.json`
  (`{"session_allow":true,"granted_at":…,"expires_at":…}`, 12h expiry,
  0600); the backend permission check reads that file on every gate.
  The exact pending action is approved too.
- **Full** persists through `core.permissions.set_mode("full")`
  (`~/.config/grim/permissions.json`) and approves the exact pending hash.
- **Deny** changes no mode; the backend clears that pending approval.
- Stale answers never approve: the backend tail starts at EOF, answers
  older than 10 minutes are ignored, and an answer only acts on a live
  pending hash (replays are no-ops). Shutdown/restart/pay always ask,
  even in session/full/autonomous. Everything else: Once asks
  once, Session/Full/Autonomous never ask.
- Voice works the same: "yes" approves the exact pending action,
  "session allow"/"full access"/"confirm each time" mirror to the same
  flag/permissions files the island reads.
- Tray/status Permission submenu keeps the flag file in sync
  (Session writes it, Once/Full remove it).

Confirm answers append `"answer":"confirm|cancel"` the same way
(backend consumes and ignores them); local tray shutdown/restart run
only after Confirm.

## Tray (all hidden actions)

Show/Hide · Start/Stop Grim · Mic on/off · Permission submenu
(Once/Session/Full, checked = current) · Autostart · Reduced motion ·
Open logs (writes + opens `~/.local/share/grim/frontend.log`) ·
Restart system… / Shutdown system… (confirm island) · Quit.
In-app hotkeys: `Ctrl+G` show/hide, `Ctrl+M` mic. GNOME needs an
AppIndicator extension for the tray icon to appear. **Tray unavailable
fallback:** if `QSystemTrayIcon.isSystemTrayAvailable()` is false, Grim
prints the exact fix (install/enable an AppIndicator extension), keeps
the pill visible, and the click-pill status panel grows a
"Tray unavailable" note + the tray actions (Start/Stop Grim, Mic,
Once/Session/Full, Logs) so nothing is unreachable; closing the pill
then quits. The idle pill itself stays clean — no chips, ever.

Removed with the old card UI: Vault/Research/Convert/System/More
panels and their bridge slots, text-command box, permission segmented
control. Those features stay reachable by voice (backend hands); the
frontend no longer duplicates them.

## Run / preview / test

```bash
.venv/bin/python frontend/main.py [--autostart-backend]
# seeded island previews, NO backend started:
QT_QPA_PLATFORM=offscreen .venv/bin/python frontend/main.py \
    --preview idle|searching|folder|permission|error \
    --screenshot frontend/preview-<name>.png
# loop tests (165 loops, exact counts printed):
.venv/bin/python tests/test_frontend.py
```

Previews committed (3 only): `frontend/preview-idle.png`,
`preview-permission.png`, `preview-phase-contact.png`.

## Honest limits

- Waveform amplitude is **state-driven** (listening/speaking/thinking),
  not a mic-level tap; mic mute itself is real (`pactl`).
- A blocked action auto-executes on Mirza's yes/tap via the backend
  watcher (stored exact callable); the model never re-calls.
- Offscreen previews disable the MultiEffect glow (no GL); live Zorin
  X11 keeps full glow. Tray visibility, global hotkeys beyond in-app
  Ctrl+G, and real backend event timing still need a live Zorin test.
- A running event with no done/error row shrinks after 90s (stale
  guard); it does not cancel the underlying work.


## Island sync upgrade (2026-12-19)

- **State machine** (`bridge.syncState`): idle/listening (violet) /
  thinking+working (blue) / speaking (cyan) / done (green) /
  permission (amber) / error (red). Voice state comes from real
  LiveKit `agent_state_changed` events; permission/error preempt,
  a running island is working, a done island flashes done.
  Voice-state rows sync orb/waveform/label only — they never queue
  as islands and block tool events.
- **Live meta**: tool name + elapsed (`web_research · 2.4s`, real
  `duration_ms` on done), queue count badge (`+2 queued`, titles in
  status panel), event latency (`Listening · 84ms`, emit→island),
  determinate progress (research sites, convert, auto-test n/34,
  plan waves) with a shimmer sweep while running.
- **Waveform**: real mic level from `pactl get-source-volume`
  (polled 1s, worker thread) while listening; honest state-driven
  amplitude when pactl is unavailable. Orb glow pulses in the
  state color; icon pops on expand, check pops on done, content
  rises+crossfades, error shakes. All motion tokens, reduced
  motion collapses everything.
- **Permission countdown ring** around the shield badge + seconds
  in the meta row (110s ask expiry, same clock as the backend).
- **Drag snap**: dropping the pill snaps to screen edges/centre
  within 24px (`main.snap_position`, pure + unit-tested), then
  clamps on-screen; position memory unchanged. Tray tooltip syncs
  state + permission mode + queue count.
- Previews: `--preview idle|listening|thinking|searching|folder|
  plan|permission|done|error`. Tests: `tests/test_island_sync.py`
  (transitions ×15, queue/latency ×12, snap ×20, seeds, tokens).

## Island per-feature taxonomy (2026-12-19)

Fairness fix: 600+ actions no longer share 9 generic Island states.
`core/island_events.py` is the registry: **37 voice tools + 30
departments + 439 capability IDs = 506 presentations**, each with
icon (109 SVG set), accent color, human title, detail, animation
kind (pulse/spin/progress/shimmer/wave/check/shake/ring), progress
style (determinate/indeterminate/none) and done/fail titles.
Sub-actions inherit tool -> action-rule -> department (64 action
rules), e.g. NET-02 "Scanning Wi-Fi" (wifi icon, pulse), HW-02
"Checking CPU", DEV-11 "Checking Git status", yt_play YouTube wave.
Harness/agent/planner/auto-test emit the taxonomy fields on island
events; bridge validates icon/accent/animation (untrusted rows) and
enriches legacy tool rows; QML paints badge/progress in the accent
and runs the per-event animation. Detail privacy unchanged (typed
text, vault names, passwords never shown).
Previews: `--preview wifi|cpu|git|vault|convert|screenshot|
bluetooth|printer|docker|backup|brightness|youtube`.
Tests: `tests/test_island_taxonomy.py` (coverage of all 35/30/439,
icon files == bridge/QML allowlists, privacy, harness emission).

## Island unique animation phase per feature (2026-12-19)

Mirza: every feature gets its OWN face animation — if 400 features,
each single one has its own animation phase, never 12 features
sharing 3-5 faces. `core/island_events.phase_signature()` derives a
deterministic signature from `hash(feature_id)`: hue-shifted accent
variant (±55°), duration/delay/offset, easing (8), motion pattern
(orbit / pulse-ring / wave-bars / spin / shimmer-sweep / check-draw /
ring-fill / bounce) with amplitude/frequency/direction, ring dash
count/gap, badge composition (base icon + department glyph chip +
3×3 dot-pattern arc) and an 18-bar waveform skyline seed.
**439 capability IDs + 37 tools = 476 features, 476 distinct
signature tuples** — a fixed-order registry resolves any collision
by advancing that feature's salt, so distinctness is guaranteed and
asserted in `tests/test_island_phase.py` (also: stability across
processes, sub-action faces distinct and never copying a known
feature). Same feature always shows the same face; tool sub-actions
(`tool:file_action/mkdir`) and module actions get their own phase
too. Harness emits `phase` on island events; bridge validates/clamps
every phase field from untrusted rows; QML consumes it (dashed phase
ring rotation, orbit satellite, dot arc, glyph chip, pattern motion,
phase-timed pop/spin/shimmer/check, waveform skyline).
Previews: `--preview cap:NET-02` / `--preview tool:web_research`
(any of the 476); committed contact sheet:
`frontend/preview-phase-contact.png`.
