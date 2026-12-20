# Grim Browser 🌐💀

Grim Browser is fully local. Brave is not discovered, launched, or
used as executable/profile for Grim browsing.

| | agent-browser (primary) | Patchright (emergency fallback) |
|---|---|---|
| What | Vercel agent-browser Rust CLI + local CDP daemon, Apache-2.0 | Patched Playwright drop-in (`patchright>=1.64,<2`) |
| Browser | Grim's own Chromium (Chrome for Testing) downloaded once by `agent-browser install` to `~/.agent-browser/browsers` | Same local Chromium, or Patchright bundled Chromium |
| Profile | Dedicated `~/.local/share/grim/browser-profile` | Same dedicated profile |
| Control | Deterministic snapshot `@eN` refs, no extra LLM | `aria_snapshot(mode="ai")` refs |
| Cloud | None: explicit local-only config, no provider/remote CDP/proxy/auth/state | Local only |

Install: pinned `agent-browser@0.29.1` auto-installs once via
`npm install -g --prefix ~/.local` if npm exists, then
`agent-browser install` downloads local Chromium. Manual equivalent:
`./scripts/install-browser.sh` (also installs Grim skull icon +
`grim-browser.desktop`, WM_CLASS `grim-browser`).

Selection: `GRIM_BROWSER_BACKEND=agent-browser|patchright|auto`
(default `auto`). Patchright runs only if agent-browser/Chromium
install fails or upload needs it; snapshot BACKEND line gives the
exact reason. Backends never share the profile at once.

## Single-window tab manager

- One Grim browser window/session only.
- `open`/`search`/`yt_search`/`yt_play`/`new_tab` reuse the same-host
  tab (YouTube home/watch/results share one host key).
- `new_window` becomes a tab in the same window — never a second or
  third window, never desktop Ctrl+N.
- Before page actions, active tab is focus-verified from fresh tab
  list + `get url` + `get title`; mismatch switches to the expected
  host tab and re-verifies, or errors exactly.
- Duplicate same-host tabs Grim created (tracked id or host label)
  are closed, keeping the verified active tab.
- Click/press re-verify focus and clean duplicate extras afterwards.

## Safety

- Single permission gate in `agent.py`; only pay always confirms
  (real Pay/Buy label); password/OTP/card fill/type hard-refused.
- SSRF guard before navigation + post-navigation guard. Patchright
  also route-guards subresources; agent-browser has no allowlisted
  request-interception verb, so its guard is navigation-level.
- `hands/agent_browser.py`: argv only, command allowlist, scrubbed
  env (no API keys/tokens/proxy/`AGENT_BROWSER_*` cloud overrides),
  explicit `--config ~/.config/grim/agent-browser.json` containing
  only headed/session/profile/executablePath/args, timeouts, JSON.
- `eval` is fixed-script-only with validated JSON params.

## YouTube

`yt_search`, `yt_play` nth, `yt_quality`
increase/decrease/exact/auto while playing, seek/volume/pause/
fullscreen, and ad-skip run in the verified YouTube tab via fixed
player-API eval scripts + verify. Unverified quality is an error,
never claimed.

## Known differences

- `upload`: emergency Patchright only; agent-browser session closes
  first to free the shared local profile.
- `click_xy` on agent-browser: fixed `elementFromPoint` click.
- `click_ref` stale/unknown refs are rejected before any click.
- `click_text` ambiguity errors instead of blind first-match click.
