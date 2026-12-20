# Grim Harness v2 ♾️💀 — deep upgrade

Own custom harness. No Goose. Pi optional delegate, disabled default.

## Architecture
```
voice (LiveKit + Gemini Live)
  -> IntentRouter (core/planner.py)   instant local, no model roundtrip
  -> Planner/Executor (core/planner.py) DAG waves, parallel, chain, verify
  -> core/harness.py execute_tool     SINGLE permission gate, anti-loop,
                                      approval hash-bound, island events,
                                      protected paths, always-confirm
                                      shutdown/restart/pay
  -> hands/* (1 feature = 1 file) + Rust binaries
core/state.py: metrics.json + session context + undo.json (0600)
```

## New powers (v2)
1. **Planner/executor** — multi-step decomposition, dependency waves,
   max 2 strategies/step (primary + alternative), verify
   post-condition each step, failed dependency skips dependents.
2. **Intent router** — volume/brightness/open app(s)/close/folder/
   reminder/time/undo/status pattern-matched instantly; unsure =
   model fallback (never guess destructive).
3. **Tool chaining** — typed results; `$step.path` feeds next step
   ("find biggest file and play it", copy images -> convert).
   Unresolved reference fails honest, never runs with `$ref`.
4. **Parallel execution** — independent steps concurrent
   ("open VLC and Freebuff and Mousepad"), dependent sequential,
   per-step timeout, cancel stops new waves.
5. **Error recovery taxonomy** — missing_dep (self-heal hint),
   app_not_found (fuzzy candidates), element_not_found
   (re-snapshot), permission (never auto-retry), network (backoff),
   protected, anti_loop, timeout. Exact spoken reason each.
6. **Context/memory** — last folder/file/app/window/url/query;
   pronoun resolution ("rename it", "open that folder");
   one-line relevant injection via harness_status.
7. **Observability** — `~/.local/share/grim/metrics.json` per tool
   count/success%/avg ms; Island event per plan wave;
   voice: "harness status".
8. **Undo** — rename/move/copy/mkdir/trash/write record inverse in
   `undo.json` (cap 50); voice: "undo" / "undo last". Undo itself
   never recorded; failed undo keeps entry.
9. **Pi delegate (optional)** — `GRIM_PI_DELEGATE=1`, pinned
   pi 1.10.0, Grim gate first, slow coding only. Bridge stub:
   Grim never installs Pi; no runner wired = honest error, no run.

## Voice examples
- "Open VLC and Freebuff and Mousepad" (parallel)
- "Open VLC and then set volume to 40" (sequential)
- "Find biggest file and play it in VLC" (chain)
- "Copy all images and convert to webp" (chain)
- "Set brightness 60" / "Volume up 5" (instant router)
- "Rename it" (pronoun from session context)
- "Undo" / "Harness status"

## Safety (unchanged, single gate)
Once/session/full/autonomous; only shutdown/restart/pay always ask; approval bound
to exact action hash, single-use; anti-loop same-fail x2 blocked;
protected paths (.ssh/.env/rc/autostart/Grim data/Brave profile);
permission/protected failures never auto-retried by planner.

## Tests
`tests/test_harness_v2.py` (20: router/planner/chain/parallel/
recovery/metrics/context/undo/Pi/integration) + auto-test steps
15-18 (router/undo/chain/parallel) inside 19-step auto-test.
