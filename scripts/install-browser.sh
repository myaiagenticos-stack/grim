#!/usr/bin/env bash
# Grim Browser installer 💀🌐
# Primary: Vercel agent-browser (pinned) + Grim's OWN local Chromium
# downloaded by `agent-browser install`. Fully local: no cloud,
# provider, remote CDP, proxy, Brave executable, or Brave profile.
# Emergency fallback: Patchright on the same local Chromium/profile.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
if [ ! -x .venv/bin/pip ]; then
  echo "❌ .venv missing. Create it first: ./run-grim.sh --auto-test (bootstraps .venv), or python3 -m venv --system-site-packages .venv"
  exit 1
fi
.venv/bin/pip install 'playwright>=1.49,<2' 'patchright>=1.64,<2'
.venv/bin/python - <<'PY'
from importlib.metadata import version
print("✅ Patchright", version("patchright"),
      "/ Playwright", version("playwright"),
      "(emergency local fallback only).")
PY
AGENT_BROWSER_PIN="0.29.1"
BIN="$HOME/.local/bin/agent-browser"
if [ -x "$BIN" ]; then
  echo "✅ agent-browser present (local primary backend)."
elif command -v npm >/dev/null 2>&1; then
  echo "⬇️ Installing pinned agent-browser@$AGENT_BROWSER_PIN to ~/.local (no sudo)…"
  npm install -g --prefix "$HOME/.local" --no-fund --no-audit \
    "agent-browser@$AGENT_BROWSER_PIN"
else
  echo "❌ npm not found: agent-browser cannot install. Install Node/npm, then rerun ./scripts/install-browser.sh"
  exit 1
fi
echo "⬇️ Downloading Grim's own local Chromium (agent-browser install, one time)…"
"$BIN" install
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" \
  "$HOME/.local/share/icons/hicolor/scalable/apps" \
  "$HOME/.local/share/grim/browser-profile" "$HOME/.config/grim"
install -m 0755 scripts/grim-browser.sh "$HOME/.local/bin/grim-browser"
install -m 0644 frontend/assets/grim-browser.svg \
  "$HOME/.local/share/icons/hicolor/scalable/apps/grim-browser.svg"
for sz in 16 22 24 32 48 64 96 128 192 256 512; do
  mkdir -p "$HOME/.local/share/icons/hicolor/${sz}x${sz}/apps"
  install -m 0644 "frontend/assets/grim-icon/grim-browser-${sz}.png" \
    "$HOME/.local/share/icons/hicolor/${sz}x${sz}/apps/grim-browser.png"
  install -m 0644 "frontend/assets/grim-icon/grim-browser-${sz}.png" \
    "$HOME/.local/share/icons/hicolor/${sz}x${sz}/apps/grim.png"
done
mkdir -p "$HOME/.local/share/pixmaps"
install -m 0644 frontend/assets/grim-icon/grim-browser-256.png \
  "$HOME/.local/share/pixmaps/grim-browser.png"
install -m 0644 frontend/assets/grim-icon/grim-browser-256.png \
  "$HOME/.local/share/pixmaps/grim.png"
# Absolute Icon path: name lookup cache fail ho to bhi icon dikhe.
sed -e "s|^Exec=grim-browser|Exec=$HOME/.local/bin/grim-browser|" \
    -e "s|^Icon=grim-browser|Icon=$HOME/.local/share/icons/hicolor/256x256/apps/grim-browser.png|" \
  frontend/assets/grim-browser.desktop \
  > "$HOME/.local/share/applications/grim-browser.desktop"
chmod 0644 "$HOME/.local/share/applications/grim-browser.desktop"
command -v update-desktop-database >/dev/null 2>&1 && \
  update-desktop-database "$HOME/.local/share/applications" || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && \
  gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" || true
echo "✅ Grim Browser ready: local Chromium + dedicated profile + skull icon."
echo "🧪 Test: .venv/bin/python -m hands.browser_hands"
echo "🔐 First run: log in manually once in Grim Browser profile."
echo "🎛️ Backend override: GRIM_BROWSER_BACKEND=agent-browser|patchright|auto"
