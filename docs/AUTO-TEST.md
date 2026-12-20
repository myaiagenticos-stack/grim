# Grim Auto-Test 💀🧪

Testing is boring — Grim tests himself. Mirza just watches the Island.

## Run it
- Voice: **"Grim, auto test"** / "test yourself" / "self test full"
- Terminal: `./run-grim.sh --auto-test` (no API keys needed)
- Direct: `.venv/bin/python -m core.autotest`

## The 34 checks
1. Screen summary (active app + windows)
2. Create `Desktop/grim-autotest` + `hello.txt` (verified)
3. Rename folder (verified)
4. Grim local browser single-window tab reuse + focus verify
5. Mousepad launch + type + save on Desktop (verified on disk) + close
6. Settings multitasking open + scroll + close (verified)
7. Screenshot to `~/grim-downloads` (verified, kept as evidence)
8. Brightness set + readback + restore original
9. Volume set + readback + restore original
10. Generate test PNG + convert to WebP (verified)
11. Zip folder + list inside (hello.txt verified)
12. Trash a test file + list trash (never empties trash)
13. Web headlines fetch (real headlines)
14. Clipboard set + readback + restore original
15. Harness router (multi-open + volume instant + fallback)
16. Harness undo (recorded write undone, verified gone)
17. Harness chain (biggest file -> play in VLC, typed result fed next)
18. Harness parallel (3 apps concurrent, timed)
19. UDisks list (read-only, via `hands.system_api.action`)
20. Mutter display (read-only, via `hands.system_api.action`)
21. xinput list (read-only, via `hands.system_api.action`)
22. CUPS list (read-only, via `hands.system_api.action`)
23. fwupd updates (read-only, via `hands.system_api.action`)
24. Input backend report (active rung: AT-SPI > uinput > ydotool > xdotool)
25. Active window + mouse-move verify (human path to current position, position re-read)
26. Lock state caps/num (read-only)
27. Dept OS info OS-01 (read-only)
28. Dept network status NET-01 (read-only)
29. Dept CPU info HW-02 (read-only)
30. Dept audio sinks AUD-02 (read-only)
31. Dept security status SEC-01 (read-only)
32. Dept dev versions DEV-01 (read-only)
33. Dept monitor snapshot MON-01 (read-only)
34. Cleanup (only this run's artifacts)

Steps 19-23 + 27-33 are read-only API/department probes: they pass on a non-empty,
non-ERROR result and honestly SKIP if `hands.system_api` / the action
is absent or the result starts with `SKIP`. Cleanup always runs last.

## Safety
- Unique names: a pre-existing `grim-autotest` folder is never touched.
- Brightness / volume / clipboard restored even on failure.
- Never shutdown, never delete user files, never empty trash.
- Per-step timeout, continue on fail, no retries (anti-loop).
- Island shows every step ✅/❌/⏭️ with progress; diary logs each step.
- Final score spoken X/24; report `~/grim-downloads/grim-autotest-<ts>.md`.

## Preflight + fixes (live 12/15 lessons)
- `./run-grim.sh --auto-test` ALWAYS uses `.venv/bin/python`. No venv?
  It creates one (`python3 -m venv --system-site-packages .venv`) and
  `pip install -r requirements.txt` first. System python is never used
  (it lacks httpx — that failed the web step live).
- Preflight prints missing python imports (`httpx, bs4, PIL, mss`) and
  tools (screenshot: any of gnome-screenshot/scrot/import/ffmpeg;
  volume: any of pactl/wpctl/amixer) with exact apt/pip fix lines.
  Missing venv imports are auto-installed before the test:
  `.venv/bin/python -m pip install 'httpx[socks]' beautifulsoup4 Pillow mss`
  (only the missing subset).
- Mousepad save tries the real Save-As dialog
  (`x11_hands.save_file_dialog`, when present) first, verifies file +
  content on disk, and falls back to direct verified write. Mousepad
  close MUST verify — an unverified close is a step FAIL, not a pass.
- Every failed/skipped step carries an exact fix command: in the
  report's **Fix** section, in the CLI output (`🔧 Fix: ...`), and the
  spoken score appends the first fix. E.g. screenshot →
  `sudo apt install -y gnome-screenshot`, web/httpx →
  `.venv/bin/python -m pip install 'httpx[socks]' beautifulsoup4`,
  volume → `sudo apt install -y pulseaudio-utils`, Mousepad close →
  `wmctrl -c Mousepad`.
