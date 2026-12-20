#!/bin/bash
# Grim AppImage builder 💀📦 direct-run, no zip/venv for Mirza.
# Bundles: Grim source + pip deps (PySide6/LiveKit/...) into AppDir.
# Uses system python3 (>=3.10, Zorin 3.12) + system tools
# (portaudio/pyatspi/xdotool...) — AppRun checks and prints the
# exact apt line when something is missing.
# Usage: ./scripts/build-appimage.sh [output.AppImage]
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
OUT="${1:-$ROOT/../Grim-x86_64.AppImage}"
BUILD="${GRIM_APPIMAGE_BUILD:-$ROOT/../grim-appimage-build}"
APPDIR="$BUILD/Grim.AppDir"
mkdir -p "$BUILD/tmp"
export TMPDIR="$BUILD/tmp"  # pip wheels overflow small /tmp
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/lib/grim" "$APPDIR/usr/lib/grim-deps"

echo "📦 Copying Grim source…"
(cd "$ROOT" && tar cf - \
  --exclude=.venv --exclude=memory --exclude=__pycache__ \
  --exclude='*.pyc' --exclude=.env --exclude=tests \
  agent.py run-grim.sh VERSION requirements.txt README.md \
  .env.example personality core hands frontend rust scripts docs) \
  | (cd "$APPDIR/usr/lib/grim" && tar --no-same-owner -xf -)
find "$APPDIR" -name __pycache__ -type d -prune -exec rm -rf {} +

DEPS_CACHE="$BUILD/grim-deps-cache"
REQ_HASH="$(sha256sum "$ROOT/requirements.txt" | awk '{print $1}')"
if [ -f "$DEPS_CACHE/.grim-req-hash" ] && \
   [ "$(cat "$DEPS_CACHE/.grim-req-hash")" = "$REQ_HASH" ]; then
  echo "🐍 Reusing cached Python deps…"
  cp -r --no-preserve=ownership "$DEPS_CACHE/." "$APPDIR/usr/lib/grim-deps/"
else
  echo "🐍 Installing Python deps into AppDir (one-time download)…"
  rm -rf "$DEPS_CACHE"; mkdir -p "$DEPS_CACHE"
  python3 -m pip install --quiet --upgrade \
    --target "$DEPS_CACHE" -r "$ROOT/requirements.txt"
  echo "$REQ_HASH" > "$DEPS_CACHE/.grim-req-hash"
  cp -r --no-preserve=ownership "$DEPS_CACHE/." "$APPDIR/usr/lib/grim-deps/"
fi
rm -f "$APPDIR/usr/lib/grim-deps/.grim-req-hash"
# Slim: headers/type stubs/translations/examples are dead weight.
find "$APPDIR/usr/lib/grim-deps" -name "*.pyi" -delete
rm -rf "$APPDIR/usr/lib/grim-deps/PySide6/include" \
       "$APPDIR/usr/lib/grim-deps/PySide6/Qt/translations" \
       "$APPDIR/usr/lib/grim-deps/PySide6/examples" 2>/dev/null || true
find "$APPDIR/usr/lib/grim-deps" -name __pycache__ -type d \
  -prune -exec rm -rf {} + 2>/dev/null || true

cp "$ROOT/frontend/assets/grim-browser.svg" "$APPDIR/grim.svg"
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

cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/bash
# Grim AppRun 💀 system python3 + bundled deps; writable data in
# ~/.local/share/grim, keys in ~/.config/grim/.env (ENV dialog).
set -u
HERE="$(dirname "$(readlink -f "$0")")"
APP="$HERE/usr/lib/grim"
export PYTHONPATH="$HERE/usr/lib/grim-deps:$APP${PYTHONPATH:+:$PYTHONPATH}"
export GRIM_APPIMAGE=1
export GRIM_DATA_DIR="${GRIM_DATA_DIR:-$HOME/.local/share/grim/app-data}"
export GRIM_EVENTS_FILE="${GRIM_EVENTS_FILE:-$HOME/.local/share/grim/events.jsonl}"
mkdir -p "$GRIM_DATA_DIR" "$(dirname "$GRIM_EVENTS_FILE")" 2>/dev/null || true
APT_LINE="sudo apt install -y libportaudio2 portaudio19-dev python3-pyatspi at-spi2-core libegl1 libxcb-cursor0 xdotool wmctrl xclip ffmpeg brightnessctl pulseaudio-utils playerctl"
missing=""
command -v python3 >/dev/null 2>&1 || missing="$missing python3"
python3 -c 'import sys; raise SystemExit(0 if sys.version_info>=(3,10) else 1)' 2>/dev/null \
  || missing="$missing python3>=3.10"
for tool in xdotool wmctrl xclip; do
  command -v "$tool" >/dev/null 2>&1 || missing="$missing $tool"
done
ldconfig -p 2>/dev/null | grep -q libportaudio || missing="$missing libportaudio2"
if [ -n "$missing" ]; then
  echo "⚠️ Grim system deps missing:$missing" >&2
  echo "   Ek dafa ye chala do: $APT_LINE" >&2
  command -v notify-send >/dev/null 2>&1 && \
    notify-send "Grim 💀 deps missing" "$APT_LINE" || true
fi
case "${1:-}" in
  --version) cat "$APP/VERSION"; exit 0 ;;
  --auto-test) shift; exec python3 -m core.autotest "$@" ;;
  --backend-only) shift; exec python3 "$APP/agent.py" dev "$@" ;;
  *) exec python3 "$APP/frontend/main.py" "$@" ;;
esac
EOF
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
  > "$BUILD/appimagetool.log" 2>&1 || {
    tail -30 "$BUILD/appimagetool.log"; exit 1; }
chmod +x "$OUT"
ls -lh "$OUT"
sha256sum "$OUT"
echo "✅ Run: chmod +x Grim-x86_64.AppImage && ./Grim-x86_64.AppImage"
