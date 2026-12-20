#!/usr/bin/env bash
# Grim Browser launcher 💀🌐 local agent-browser + own Chromium only.
# No Brave, no cloud/provider/remote CDP. First browser use through
# Grim downloads Chromium with `agent-browser install`.
set -euo pipefail
BIN="${GRIM_AGENT_BROWSER_BIN:-$HOME/.local/bin/agent-browser}"
[ -x "$BIN" ] || BIN="$(command -v agent-browser || true)"
PROFILE="${GRIM_BROWSER_PROFILE:-$HOME/.local/share/grim/browser-profile}"
CONFIG="${GRIM_AGENT_BROWSER_CONFIG:-$HOME/.config/grim/agent-browser.json}"
CHROMIUM="${GRIM_CHROMIUM_BIN:-}"
if [ -z "$CHROMIUM" ]; then
  CHROMIUM="$(find "$HOME/.agent-browser/browsers" "$HOME/.cache/agent-browser" \
    -type f \( -path '*/chrome-linux64/chrome' -o -path '*/chrome-linux/chrome' -o -name chromium \) \
    -perm -u+x 2>/dev/null | sort -r | head -1 || true)"
fi
case "$CHROMIUM" in
  *brave*|*Brave*) echo "❌ Brave refused: Grim Browser uses local Chromium only." >&2; exit 1 ;;
esac
if [ -z "$BIN" ] || [ ! -x "$BIN" ] || [ -z "$CHROMIUM" ]; then
  echo "❌ Grim Browser local setup missing. Run: ./scripts/install-browser.sh" >&2
  command -v notify-send >/dev/null 2>&1 && notify-send "Grim Browser 💀" "Run ./scripts/install-browser.sh" || true
  exit 1
fi
mkdir -p "$PROFILE" "$(dirname "$CONFIG")"
if [ ! -f "$CONFIG" ]; then
  umask 077
  printf '{\n  "args": "--class=grim-browser,--start-maximized,--no-first-run,--no-default-browser-check,--ozone-platform=x11",\n  "executablePath": "%s",\n  "headed": true,\n  "profile": "%s",\n  "session": "grim"\n}\n' "$CHROMIUM" "$PROFILE" > "$CONFIG"
fi
exec "$BIN" --config "$CONFIG" --session grim --headed \
  --executable-path "$CHROMIUM" --profile "$PROFILE" \
  --args "--class=grim-browser,--start-maximized,--no-first-run,--no-default-browser-check,--ozone-platform=x11" \
  --json open "${1:-about:blank}"
