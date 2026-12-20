#!/bin/bash
# Grim launcher 💀 Compact frontend card by default; Start button runs
# backend (.venv/bin/python agent.py console, fallback dev).
#   ./run-grim.sh                    frontend only (press ▶ Start)
#   ./run-grim.sh --autostart-backend  frontend + backend immediately
#   ./run-grim.sh --backend-only     old behaviour: agent.py dev in terminal
#   ./run-grim.sh --auto-test        Grim tests himself (34 checks, score+report)
#   ./run-grim.sh --preview idle --screenshot frontend/preview-idle.png
# Normal launch bootstraps .venv itself: creates it if missing,
# repairs/moves-aside a broken one, and reinstalls requirements
# whenever requirements.txt changed (sha256 stamp in .venv).
set -uo pipefail
cd "$(dirname "$(readlink -f "$0")")"

# Island event bus: ONE shared path for frontend tailer + backend
# writer. Export HOME (pwd entry if unset) and GRIM_EVENTS_FILE so
# both processes resolve ~/.local/share/grim/events.jsonl identically
# however they were launched; an explicit override still wins.
if [ -z "${HOME:-}" ]; then
  HOME="$(getent passwd "$(id -u)" 2>/dev/null | cut -d: -f6)"
  export HOME="${HOME:-/tmp}"
fi
export GRIM_EVENTS_FILE="${GRIM_EVENTS_FILE:-$HOME/.local/share/grim/events.jsonl}"
mkdir -p "$(dirname "$GRIM_EVENTS_FILE")" 2>/dev/null || true

# Canonical system-dep list — keep identical to README.md. Covers
# voice/AT-SPI/X11/capture/volume/speech/notify/radio/power; some
# entries are fallbacks (scrot/imagemagick, wireplumber/alsa-utils).
APT_LINE="sudo apt install -y libportaudio2 portaudio19-dev python3-venv python3-pyatspi at-spi2-core libegl1 libxcb-cursor0 xdotool wmctrl xclip x11-xserver-utils libglib2.0-bin gnome-screenshot scrot imagemagick ffmpeg brightnessctl pulseaudio-utils wireplumber alsa-utils playerctl libnotify-bin speech-dispatcher espeak-ng network-manager bluez power-profiles-daemon upower"
usage() {
  echo "Usage: ./run-grim.sh [--autostart-backend | --backend-only | --auto-test]" >&2
  echo "       ./run-grim.sh [--preview idle|searching|folder|permission|error] [--screenshot PATH]" >&2
}

# --- argument validation first: unknown flags / missing values are
# --- errors, never silently passed through to the frontend.
BACKEND_ONLY=0
AUTO_TEST=0
ARGS=()
while [ "$#" -gt 0 ]; do
  case "$1" in
    --autostart-backend) ARGS+=("$1"); shift ;;
    --backend-only) BACKEND_ONLY=1; shift ;;
    --auto-test) AUTO_TEST=1; shift ;;
    --preview|--island|--screenshot)
      if [ "$#" -lt 2 ] || [ -z "${2:-}" ]; then
        echo "❌ $1 needs a value" >&2; usage; exit 2
      fi
      case "$2" in --*) echo "❌ $1 needs a value" >&2; usage; exit 2 ;; esac
      ARGS+=("$1" "$2"); shift 2 ;;
    --preview=*|--island=*|--screenshot=*)
      if [ -z "${1#*=}" ]; then
        echo "❌ ${1%%=*} needs a value" >&2; usage; exit 2
      fi
      ARGS+=("$1"); shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "❌ unknown flag: $1" >&2; usage; exit 2 ;;
  esac
done
if [ "$BACKEND_ONLY" = 1 ] && [ "${#ARGS[@]}" -gt 0 ]; then
  echo "❌ --backend-only cannot be combined with frontend flags" >&2
  usage; exit 2
fi

# --- venv bootstrap / repair / requirements-hash reinstall --------
PY_OK='import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'
check_python3() {
  if ! command -v python3 >/dev/null 2>&1; then
    echo "❌ python3 not found. Grim needs Python >= 3.10:"
    echo "   sudo apt install -y python3 python3-venv"
    return 1
  fi
  if ! python3 -c "$PY_OK" >/dev/null 2>&1; then
    echo "❌ Python >= 3.10 required, found: $(python3 --version 2>&1)"
    echo "   Install a newer python3 (Zorin/Ubuntu: sudo apt install -y python3 python3-venv)"
    return 1
  fi
}
venv_ok() {
  [ -x .venv/bin/python ] && [ -f .venv/pyvenv.cfg ] \
    && .venv/bin/python -c "$PY_OK" >/dev/null 2>&1 \
    && .venv/bin/python -m pip --version >/dev/null 2>&1
}
req_hash() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum requirements.txt | awk '{print $1}'
  else
    python3 -c 'import hashlib; print(hashlib.sha256(open("requirements.txt","rb").read()).hexdigest())'
  fi
}
# ensure_venv strict|lenient — strict: fresh-venv pip failure is
# fatal; an existing venv whose update fails (e.g. offline) warns
# and starts, retrying the reinstall next launch. Lenient (auto-
# test) always warns and continues to its own small-set preflight.
ensure_venv() {
  local mode="${1:-strict}" fresh=0
  if ! venv_ok; then
    check_python3 || return 1
    if [ -L .venv ]; then
      echo "❌ .venv is a symlink — refusing to repair through it."
      echo "   Fix: rm .venv && ./run-grim.sh"
      return 1
    fi
    if [ -d .venv ]; then
      echo "⚠️ .venv is broken — trying in-place repair (--upgrade)..."
      python3 -m venv --system-site-packages --upgrade .venv >/dev/null 2>&1 || true
    fi
    if ! venv_ok && [ -e .venv ]; then
      local aside=".venv.broken-$(date +%Y%m%d%H%M%S)"
      echo "⚠️ Repair failed — moving broken venv aside to $aside"
      mv .venv "$aside" || { echo "❌ Could not move .venv aside."; return 1; }
    fi
    if ! venv_ok; then
      echo "⚠️ .venv missing — creating it (--system-site-packages for python3-pyatspi)..."
      if ! python3 -m venv --system-site-packages .venv; then
        echo "❌ venv creation failed. Fix:"
        echo "   sudo apt install -y python3-venv"
        echo "   python3 -m venv --system-site-packages .venv"
        return 1
      fi
    fi
    fresh=1
    rm -f .venv/.grim-requirements.sha256
    if ! venv_ok; then
      echo "❌ .venv still not usable after bootstrap (python/pip check failed)."
      echo "   Fix: rm -rf .venv && ./run-grim.sh"
      return 1
    fi
  fi
  if [ ! -f requirements.txt ]; then
    if [ "$fresh" = 1 ]; then
      echo "❌ requirements.txt missing in $PWD — incomplete Grim folder."
      return 1
    fi
    echo "⚠️ requirements.txt missing — skipping reinstall check."
    return 0
  fi
  local hash stamp=".venv/.grim-requirements.sha256"
  hash="$(req_hash)" || { echo "❌ Could not hash requirements.txt"; return 1; }
  if [ ! -f "$stamp" ] || [ "$(cat "$stamp" 2>/dev/null)" != "$hash" ]; then
    echo "📦 Installing requirements into .venv (new/changed requirements.txt)..."
    if .venv/bin/python -m pip install -r requirements.txt; then
      printf '%s\n' "$hash" > "$stamp.tmp" && mv "$stamp.tmp" "$stamp"
    else
      echo "⚠️ pip install -r requirements.txt failed. Fix:"
      echo "   .venv/bin/python -m pip install -r requirements.txt"
      if [ "$mode" = strict ] && [ "$fresh" = 1 ]; then
        echo "❌ Fresh .venv has no working deps — not starting Grim."
        return 1
      fi
      echo "   Continuing — will retry the install on next launch."
    fi
  fi
}

# --- bundled Rust binaries win over stale ~/.local/bin / PATH -----
# copies (an updated zip must run its own binaries). An explicitly
# preset GRIM_X11_BIN / GRIM_FILES_BIN still wins.
prefer_bundled_rust() {
  local bundled
  bundled="$PWD/rust/grim-x11-hands/grim-x11-hands-linux-x86_64"
  if [ -z "${GRIM_X11_BIN:-}" ]; then
    if [ -f "$bundled" ]; then
      [ -x "$bundled" ] || chmod +x "$bundled" 2>/dev/null || \
        echo "⚠️ Bundled grim-x11-hands is not executable and chmod failed."
      export GRIM_X11_BIN="$bundled"
    else
      echo "⚠️ Bundled grim-x11-hands missing — falling back to PATH/~/.local/bin."
    fi
  fi
  bundled="$PWD/rust/grim-files/grim-files-linux-x86_64"
  if [ -z "${GRIM_FILES_BIN:-}" ]; then
    if [ -f "$bundled" ]; then
      [ -x "$bundled" ] || chmod +x "$bundled" 2>/dev/null || \
        echo "⚠️ Bundled grim-files is not executable and chmod failed."
      export GRIM_FILES_BIN="$bundled"
    else
      echo "⚠️ Bundled grim-files missing — falling back to PATH/~/.local/bin."
    fi
  fi
}

if [ "$AUTO_TEST" = 1 ]; then
  if [ "$BACKEND_ONLY" = 1 ] || [ "${#ARGS[@]}" -gt 0 ]; then
    echo "❌ --auto-test cannot be combined with other flags" >&2
    usage; exit 2
  fi
  # Auto-test needs no API keys: run before .env validation.
  # MUST use .venv/bin/python (system python lacks httpx etc. — that
  # was the live web failure). ensure_venv creates/repairs it.
  ensure_venv lenient || exit 1
  PY=.venv/bin/python
  # --- autotest preflight: python imports + tools, exact fix lines --
  autotest_missing_imports() {  # prints "import:pipname" per missing
    "$PY" - <<'PYEOF'
import importlib.util
for mod, pip in (("httpx", "httpx[socks]"), ("bs4", "beautifulsoup4"),
                 ("PIL", "Pillow"), ("mss", "mss")):
    if importlib.util.find_spec(mod) is None:
        print(f"{mod}:{pip}")
PYEOF
  }
  MISSING_IMPORTS=(); MISSING_PIP=()
  while IFS=: read -r mod pipname; do
    [ -n "$mod" ] || continue
    MISSING_IMPORTS+=("$mod"); MISSING_PIP+=("$pipname")
  done <<EOF
$(autotest_missing_imports)
EOF
  if [ "${#MISSING_IMPORTS[@]}" -gt 0 ]; then
    echo "⚠️ Preflight: missing python imports in .venv: ${MISSING_IMPORTS[*]}"
    echo "   Fix: .venv/bin/python -m pip install $(printf "'%s' " "${MISSING_PIP[@]}")"
    echo "📦 Installing the small missing set before the test..."
    if ! "$PY" -m pip install "${MISSING_PIP[@]}"; then
      echo "⚠️ pip install failed — web/convert/screenshot steps may fail."
      echo "   Fix: .venv/bin/python -m pip install $(printf "'%s' " "${MISSING_PIP[@]}")"
    fi
    STILL_MISSING="$(autotest_missing_imports | cut -d: -f1 | tr '\n' ' ')"
    if [ -n "${STILL_MISSING// }" ]; then
      echo "⚠️ Preflight: still missing imports: $STILL_MISSING"
      echo "   Fix: .venv/bin/python -m pip install $(printf "'%s' " "${MISSING_PIP[@]}")"
    else
      echo "✅ Preflight: python imports OK (httpx, bs4, PIL, mss)"
    fi
  else
    echo "✅ Preflight: python imports OK (httpx, bs4, PIL, mss)"
  fi
  SHOT_TOOL=""
  for tool in gnome-screenshot scrot import ffmpeg; do
    if command -v "$tool" >/dev/null 2>&1; then SHOT_TOOL="$tool"; break; fi
  done
  if [ -n "$SHOT_TOOL" ]; then
    echo "✅ Preflight: screenshot tool OK ($SHOT_TOOL)"
  else
    echo "⚠️ Preflight: no screenshot tool (gnome-screenshot/scrot/import/ffmpeg all missing)"
    echo "   Fix: sudo apt install -y gnome-screenshot"
  fi
  VOL_TOOL=""
  for tool in pactl wpctl amixer; do
    if command -v "$tool" >/dev/null 2>&1; then VOL_TOOL="$tool"; break; fi
  done
  if [ -n "$VOL_TOOL" ]; then
    echo "✅ Preflight: volume tool OK ($VOL_TOOL)"
  else
    echo "⚠️ Preflight: no volume tool (pactl/wpctl/amixer all missing)"
    echo "   Fix: sudo apt install -y pulseaudio-utils"
  fi
  prefer_bundled_rust
  echo "💀🧪 Grim auto-test starting (34 checks)..."
  exec "$PY" -m core.autotest
fi

# Suppress Qt font-db / AT-SPI warning spam in the frontend.
export QT_ACCESSIBILITY="${QT_ACCESSIBILITY:-0}"
export QT_LOGGING_RULES="${QT_LOGGING_RULES:-qt.text.font.db=false;qt.accessibility.atspi=false}"

# --- ENV dialog keys (~/.config/grim/.env) count as ready: no
# --- project .env creation/validation when Mirza pasted keys in Grim.
ENV_READY=0
if python3 -c 'import sys; sys.path.insert(0, ".");
from core.env_config import env_ready
raise SystemExit(0 if env_ready(".")[0] else 1)' 2>/dev/null; then
  ENV_READY=1
fi
if [ "$ENV_READY" = 0 ]; then
# --- .env: created 0600, existing file tightened to 0600, all four
# --- required keys present, non-empty and not placeholders. Parsed,
# --- never sourced, so a hostile .env cannot execute code here.
if [ -L .env ] || [ -d .env ]; then
  echo "❌ .env is a symlink/directory — refusing. Fix: rm .env && ./run-grim.sh"
  exit 1
fi
if [ ! -f .env ]; then
  if [ ! -f .env.example ]; then
    echo "❌ .env.example missing — cannot create .env. Incomplete Grim folder."
    exit 1
  fi
  # noclobber + umask 077: never overwrite a racing .env, never
  # briefly world-readable. Every step is checked.
  if ! (umask 077; set -C; cat .env.example > .env) 2>/dev/null; then
    if [ ! -f .env ]; then
      echo "❌ Could not create .env in $PWD (permission/disk?). Fix:"
      echo "   install -m 600 .env.example .env"
      exit 1
    fi
    echo "⚠️ .env appeared while creating it — keeping the existing file."
  fi
  if ! chmod 600 .env || [ "$(stat -c %a .env 2>/dev/null)" != "600" ]; then
    echo "❌ .env created but could not be locked to 0600 — fix permissions before adding keys:"
    echo "   chmod 600 .env"
    exit 1
  fi
  echo "🔑 First run: Grim Island khul raha hai — ENV dialog mein keys paste kar do."
  # fall through to frontend, which opens the ENV dialog
fi
if ! chmod 600 .env 2>/dev/null || [ "$(stat -c %a .env 2>/dev/null)" != "600" ]; then
  echo "❌ .env permissions could not be locked to 0600 — refusing to start with exposed keys."
  echo "   Fix: chmod 600 .env"
  exit 1
fi

env_value() {  # $1=key -> last assignment, quotes/CR/space stripped
  local line
  line="$(grep -E "^[[:space:]]*(export[[:space:]]+)?$1=" .env | tail -n 1 || true)"
  line="${line#*=}"
  line="${line%$'\r'}"
  line="$(printf '%s' "$line" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
  case "$line" in
    \"*\") line="${line#\"}"; line="${line%\"}" ;;
    \'*\') line="${line#\'}"; line="${line%\'}" ;;
  esac
  printf '%s' "$line"
}
# Placeholder = whole-value / anchored forms ONLY. A real random
# secret that merely CONTAINS paste/todo/example/xxx mid-string is
# valid and must not be rejected (substring false positive).
is_placeholder() {  # $1=lowercased value
  case "$1" in
    ""|placeholder|placeholder-*|*-placeholder|changeme|change-me|change_me|\
    todo|example|paste-here|paste_here|paste-your-*|your-key|your_key|\
    your-api-key|your_api_key|your-secret|your_secret|your-livekit-*|\
    your-google-*|"<"*">"|"..."|x|xx|xxx|xxxx|xxxxx|xxxxxx|xxxxxxxx)
      return 0 ;;
    *) return 1 ;;
  esac
}
BAD_KEYS=()
for key in LIVEKIT_URL LIVEKIT_API_KEY LIVEKIT_API_SECRET GOOGLE_API_KEY; do
  val="$(env_value "$key")"
  lower="$(printf '%s' "$val" | tr '[:upper:]' '[:lower:]')"
  if is_placeholder "$lower"; then BAD_KEYS+=("$key"); fi
  if [ "$key" = LIVEKIT_URL ]; then
    case "$lower" in
      *://example.com*|*://example.org*|*://your-*|*://placeholder*)
        BAD_KEYS+=("$key") ;;
    esac
    case "$val" in ws://*|wss://*) ;; *) BAD_KEYS+=("$key (must start ws:// or wss://)") ;; esac
  fi
done
if [ "${#BAD_KEYS[@]}" -gt 0 ]; then
  echo "🔑 Keys incomplete — Grim Island khul raha hai, ENV dialog mein paste kar do:"
  printf '   - %s\n' "${BAD_KEYS[@]}"
  # fall through: frontend opens the ENV dialog on first run
fi
fi  # ENV_READY

# --- normal launch: bootstrap/repair .venv + hash reinstall -------
ensure_venv strict || exit 1
prefer_bundled_rust

# --- preflight: system deps (warn with exact apt line, still start) --
preflight() {
  local missing=() libs
  libs="$(ldconfig -p 2>/dev/null || true)"
  case "$libs" in *libportaudio.so*) ;; *) missing+=("libportaudio2") ;; esac
  case "$libs" in *libEGL.so.1*) ;; *) missing+=("libegl1") ;; esac
  case "$libs" in *libxcb-cursor.so.0*) ;; *) missing+=("libxcb-cursor0") ;; esac
  # tool -> apt package (canonical APT_LINE above)
  local pair tool pkg
  for pair in xdotool:xdotool wmctrl:wmctrl xclip:xclip \
      xrandr:x11-xserver-utils gio:libglib2.0-bin ffmpeg:ffmpeg \
      brightnessctl:brightnessctl playerctl:playerctl \
      notify-send:libnotify-bin spd-say:speech-dispatcher \
      espeak-ng:espeak-ng nmcli:network-manager \
      bluetoothctl:bluez powerprofilesctl:power-profiles-daemon \
      upower:upower; do
    tool="${pair%%:*}"; pkg="${pair#*:}"
    command -v "$tool" >/dev/null 2>&1 || missing+=("$pkg")
  done
  # any-of fallbacks: screenshot + volume need only one each
  if ! command -v gnome-screenshot >/dev/null 2>&1 \
     && ! command -v scrot >/dev/null 2>&1 \
     && ! command -v import >/dev/null 2>&1; then
    missing+=("gnome-screenshot")
  fi
  if ! command -v pactl >/dev/null 2>&1 \
     && ! command -v wpctl >/dev/null 2>&1 \
     && ! command -v amixer >/dev/null 2>&1; then
    missing+=("pulseaudio-utils")
  fi
  # AT-SPI: python3-pyatspi bindings (venv is --system-site-packages)
  # + the at-spi2-core bus daemon binary
  .venv/bin/python -c "import pyatspi" >/dev/null 2>&1 \
    || missing+=("python3-pyatspi")
  command -v at-spi-bus-launcher >/dev/null 2>&1 \
    || [ -x /usr/libexec/at-spi-bus-launcher ] \
    || missing+=("at-spi2-core")
  if [ "${#missing[@]}" -gt 0 ]; then
    echo "⚠️ Missing system deps: ${missing[*]}"
    echo "   Install them all with:"
    echo "   $APT_LINE"
    echo "   Starting Grim anyway — some features may not work until installed."
  fi
}
preflight

if [ "$BACKEND_ONLY" = 1 ]; then
  echo "💀 Starting Grim backend (terminal)..."
  exec .venv/bin/python agent.py dev
fi
echo "💀 Starting Grim frontend..."
exec .venv/bin/python frontend/main.py "${ARGS[@]}"
