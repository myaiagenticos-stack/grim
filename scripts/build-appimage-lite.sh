#!/bin/bash
# Grim LITE AppImage builder 💀📦 choti file, pehla run khud setup.
# Bundles ONLY source+QML+icons (<25MB). First run AppRun:
#   1. source copy -> ~/.local/share/grim/app (writable)
#   2. venv --system-site-packages -> ~/.local/share/grim/venv
#   3. pip install requirements.txt (progress terminal par)
#   4. frontend Island, ENV dialog first run, drag-drop ready
# Baad wale runs: requirements hash stamp match = install skip.
# Usage: ./scripts/build-appimage-lite.sh [output.AppImage]
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
OUT="${1:-$ROOT/../Grim-Lite-x86_64.AppImage}"
BUILD="${GRIM_APPIMAGE_BUILD:-$ROOT/../grim-appimage-build}"
APPDIR="$BUILD/GrimLite.AppDir"
mkdir -p "$BUILD/tmp"
export TMPDIR="$BUILD/tmp"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/lib/grim"

echo "📦 Copying Grim source (no deps bundled)…"
(cd "$ROOT" && tar cf - \
  --exclude=.venv --exclude=memory --exclude=__pycache__ \
  --exclude='*.pyc' --exclude=.env --exclude=tests \
  agent.py run-grim.sh VERSION requirements.txt README.md \
  .env.example personality core hands frontend rust scripts docs) \
  | (cd "$APPDIR/usr/lib/grim" && tar --no-same-owner -xf -)
find "$APPDIR" -name __pycache__ -type d -prune -exec rm -rf {} +

cp "$ROOT/frontend/assets/grim-browser.svg" "$APPDIR/grim.svg"
cp "$ROOT/frontend/assets/grim-browser.svg" "$APPDIR/grim-browser.svg"
cp "$ROOT/frontend/assets/grim-icon/grim-browser-512.png" "$APPDIR/grim.png"
cp "$ROOT/frontend/assets/grim-icon/grim-browser-256.png" "$APPDIR/.DirIcon"
mkdir -p "$APPDIR/usr/share/icons/hicolor/scalable/apps" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/pixmaps"
cp "$ROOT/frontend/assets/grim-browser.svg" "$APPDIR/usr/share/icons/hicolor/scalable/apps/grim-browser.svg"
cp "$ROOT/frontend/assets/grim-browser.svg" "$APPDIR/usr/share/icons/hicolor/scalable/apps/grim.svg"
for sz in 16 22 24 32 48 64 96 128 192 256 512; do
  mkdir -p "$APPDIR/usr/share/icons/hicolor/${sz}x${sz}/apps"
  cp "$ROOT/frontend/assets/grim-icon/grim-browser-${sz}.png" \
     "$APPDIR/usr/share/icons/hicolor/${sz}x${sz}/apps/grim-browser.png"
  cp "$ROOT/frontend/assets/grim-icon/grim-browser-${sz}.png" \
     "$APPDIR/usr/share/icons/hicolor/${sz}x${sz}/apps/grim.png"
done
cp "$ROOT/frontend/assets/grim-icon/grim-browser-256.png" "$APPDIR/usr/share/pixmaps/grim-browser.png"
cp "$ROOT/frontend/assets/grim-icon/grim-browser-256.png" "$APPDIR/usr/share/pixmaps/grim.png"
cp "$ROOT/frontend/assets/grim-browser.desktop" "$APPDIR/usr/share/applications/grim-browser.desktop"
cat > "$APPDIR/grim.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Grim
Comment=Grim voice agent — Dynamic Island for Zorin OS
Exec=AppRun
Icon=grim
Categories=Utility;AudioVideo;
Terminal=false
X-GNOME-Autostart-enabled=false
EOF

cat > "$APPDIR/AppRun" <<'APPRUN'
#!/bin/bash
# Grim Lite AppRun 💀 pehla run: venv + dependencies khud install.
# Data: ~/.local/share/grim/{app,venv}  Keys: ~/.config/grim/.env
set -u
HERE="$(dirname "$(readlink -f "$0")")"
SRC="$HERE/usr/lib/grim"
BASE="${GRIM_HOME:-$HOME/.local/share/grim}"
APP="$BASE/app"
VENV="$BASE/venv"
export GRIM_APPIMAGE=1
export GRIM_LITE=1
export GRIM_DATA_DIR="${GRIM_DATA_DIR:-$BASE/app-data}"
export GRIM_EVENTS_FILE="${GRIM_EVENTS_FILE:-$BASE/events.jsonl}"
mkdir -p "$BASE" "$GRIM_DATA_DIR" 2>/dev/null || true

case "${1:-}" in
  --version) cat "$SRC/VERSION"; exit 0 ;;
esac

APT_LINE="sudo apt install -y libportaudio2 portaudio19-dev python3-venv python3-pyatspi at-spi2-core libegl1 libxcb-cursor0 xdotool wmctrl xclip ffmpeg brightnessctl pulseaudio-utils playerctl"
if ! command -v python3 >/dev/null 2>&1 || \
   ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info>=(3,10) else 1)' 2>/dev/null; then
  echo "❌ python3 >=3.10 chahiye. Ek dafa ye chala do:" >&2
  echo "   $APT_LINE" >&2
  exit 1
fi
missing=""
for tool in xdotool wmctrl xclip; do
  command -v "$tool" >/dev/null 2>&1 || missing="$missing $tool"
done
ldconfig -p 2>/dev/null | grep -q libportaudio || missing="$missing libportaudio2"
python3 -c 'import venv' 2>/dev/null || missing="$missing python3-venv"
if [ -n "$missing" ]; then
  echo "⚠️ System deps missing:$missing" >&2
  echo "   Ek dafa ye chala do: $APT_LINE" >&2
  command -v notify-send >/dev/null 2>&1 && \
    notify-send "Grim 💀 deps missing" "$APT_LINE" || true
fi

# Source sync: version badla ya pehla run -> writable copy refresh.
# .env / memory / .venv user data kabhi overwrite nahi hota.
VER="$(cat "$SRC/VERSION" 2>/dev/null || echo unknown)"
if [ ! -f "$APP/.grim-version" ] || [ "$(cat "$APP/.grim-version")" != "$VER" ]; then
  echo "💀 Grim $VER setup ho raha hai (pehla run)…"
  mkdir -p "$APP"
  (cd "$SRC" && tar cf - --exclude=.env --exclude=memory .) \
    | (cd "$APP" && tar --no-same-owner -xf -)
  echo "$VER" > "$APP/.grim-version"
  # Icon + desktop entry auto-install: AppImage user install-browser
  # nahi chalata, is liye yahin register karo warna icon gayab rehta hai.
  ICONS="$HOME/.local/share/icons/hicolor"
  mkdir -p "$ICONS/scalable/apps" "$HOME/.local/share/pixmaps" \
           "$HOME/.local/share/applications" "$HOME/.local/bin" 2>/dev/null || true
  cp "$APP/frontend/assets/grim-browser.svg" "$ICONS/scalable/apps/grim-browser.svg" 2>/dev/null || true
  cp "$APP/frontend/assets/grim-browser.svg" "$ICONS/scalable/apps/grim.svg" 2>/dev/null || true
  for sz in 16 22 24 32 48 64 96 128 192 256 512; do
    mkdir -p "$ICONS/${sz}x${sz}/apps" 2>/dev/null || true
    cp "$APP/frontend/assets/grim-icon/grim-browser-${sz}.png" \
       "$ICONS/${sz}x${sz}/apps/grim-browser.png" 2>/dev/null || true
    cp "$APP/frontend/assets/grim-icon/grim-browser-${sz}.png" \
       "$ICONS/${sz}x${sz}/apps/grim.png" 2>/dev/null || true
  done
  cp "$APP/frontend/assets/grim-icon/grim-browser-256.png" \
     "$HOME/.local/share/pixmaps/grim-browser.png" 2>/dev/null || true
  cp "$APP/frontend/assets/grim-icon/grim-browser-256.png" \
     "$HOME/.local/share/pixmaps/grim.png" 2>/dev/null || true
  cp "$APP/scripts/grim-browser.sh" "$HOME/.local/bin/grim-browser" 2>/dev/null || true
  chmod +x "$HOME/.local/bin/grim-browser" 2>/dev/null || true
  sed -e "s|^Exec=grim-browser|Exec=$HOME/.local/bin/grim-browser|" \
      -e "s|^Icon=grim-browser|Icon=$ICONS/256x256/apps/grim-browser.png|" \
    "$APP/frontend/assets/grim-browser.desktop" \
    > "$HOME/.local/share/applications/grim-browser.desktop" 2>/dev/null || true
  APPIMG="${APPIMAGE:-$0}"
  cat > "$HOME/.local/share/applications/grim.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Grim
Comment=Grim voice agent — Dynamic Island for Zorin OS
Exec=$APPIMG
Icon=$ICONS/256x256/apps/grim.png
Categories=Utility;AudioVideo;
Terminal=false
StartupWMClass=grim
DESK
  command -v update-desktop-database >/dev/null 2>&1 && \
    update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
  command -v gtk-update-icon-cache >/dev/null 2>&1 && \
    gtk-update-icon-cache -f -t "$ICONS" 2>/dev/null || true
  echo "💀 Grim icon install ho gaya (taskbar/menu mein dikhega)."
fi

# Venv + dependencies: requirements hash stamp match = skip.
REQ_HASH="$(sha256sum "$APP/requirements.txt" | awk '{print $1}')"
STAMP="$VENV/.grim-requirements.sha256"
if [ ! -x "$VENV/bin/python" ] || [ ! -f "$STAMP" ] || \
   [ "$(cat "$STAMP")" != "$REQ_HASH" ]; then
  if [ ! -x "$VENV/bin/python" ]; then
    echo "🐍 Venv ban raha hai: $VENV"
    python3 -m venv --system-site-packages "$VENV" || {
      echo "❌ Venv fail. Ye chala do: $APT_LINE" >&2; exit 1; }
  fi
  echo "⬇️ Dependencies download/install ho rahi hain (ek dafa, internet chahiye)…"
  command -v notify-send >/dev/null 2>&1 && \
    notify-send "Grim 💀" "Pehla run: dependencies install ho rahi hain…" || true
  "$VENV/bin/pip" install --upgrade pip || true
  if ! "$VENV/bin/pip" install -r "$APP/requirements.txt"; then
    echo "❌ Dependencies install fail — internet check karke dobara run karo." >&2
    exit 1
  fi
  echo "$REQ_HASH" > "$STAMP"
  echo "✅ Dependencies ready."
fi
# Browser deps pre-install (stamp): agent-browser local Chromium +
# patchright Chromium, taake pehla "YouTube open karo" install par
# atke nahi. Fail ho to Grim first browser use par khud self-heal
# karega (Island progress + auto-retry) — yahan hard fail nahi.
BROWSER_STAMP="$BASE/.grim-browser-deps.sha256"
BROWSER_HASH="$(printf '%s' "$VER" | sha256sum | awk '{print $1}')"
if [ ! -f "$BROWSER_STAMP" ] || [ "$(cat "$BROWSER_STAMP")" != "$BROWSER_HASH" ]; then
  echo "🌐 Browser Chromium setup ho raha hai (ek dafa)…"
  command -v notify-send >/dev/null 2>&1 && \
    notify-send "Grim 💀" "Browser Chromium download ho raha hai…" || true
  BROWSER_OK=1
  if command -v npm >/dev/null 2>&1; then
    if [ ! -x "$HOME/.local/bin/agent-browser" ]; then
      npm install -g --prefix "$HOME/.local" --no-fund --no-audit \
        agent-browser@0.29.1 || BROWSER_OK=0
    fi
    [ -x "$HOME/.local/bin/agent-browser" ] && \
      { "$HOME/.local/bin/agent-browser" install || BROWSER_OK=0; }
  else
    echo "⚠️ npm nahi hai — agent-browser skip, Patchright Chromium chalega."
  fi
  "$VENV/bin/python" -m patchright install chromium || BROWSER_OK=0
  if [ "$BROWSER_OK" = 1 ]; then
    echo "$BROWSER_HASH" > "$BROWSER_STAMP"
    echo "✅ Browser ready."
  else
    echo "⚠️ Browser setup adhoora — Grim pehle browser use par khud self-heal karega."
  fi
fi
# Backend controller root/.venv dhoondta hai — symlink kar do.
ln -sfn "$VENV" "$APP/.venv"
export PYTHONPATH="$APP${PYTHONPATH:+:$PYTHONPATH}"
cd "$APP"

case "${1:-}" in
  --browser) shift; exec bash "$APP/scripts/grim-browser.sh" "$@" ;;
  --auto-test) shift; exec "$VENV/bin/python" -m core.autotest "$@" ;;
  --backend-only) shift; exec "$VENV/bin/python" "$APP/agent.py" dev "$@" ;;
  *) exec "$VENV/bin/python" "$APP/frontend/main.py" "$@" ;;
esac
APPRUN
chmod +x "$APPDIR/AppRun"

TOOL="$BUILD/appimagetool-x86_64.AppImage"
if [ ! -x "$TOOL" ]; then
  echo "⬇️ Downloading appimagetool…"
  curl -fL --retry 3 -o "$TOOL" \
    https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
  chmod +x "$TOOL"
fi
echo "🏗️ Building $OUT …"
chmod -R a+rX "$APPDIR"
ARCH=x86_64 "$TOOL" --appimage-extract-and-run "$APPDIR" "$OUT" \
  > "$BUILD/appimagetool-lite.log" 2>&1 || {
    tail -30 "$BUILD/appimagetool-lite.log"; exit 1; }
chmod +x "$OUT"
ls -lh "$OUT"
sha256sum "$OUT"
echo "✅ Run: chmod +x Grim-Lite-x86_64.AppImage && ./Grim-Lite-x86_64.AppImage"
