#!/bin/bash
set -euo pipefail
if [ "$(id -u)" -eq 0 ]; then echo "❌ Run as your normal user, not sudo/root."; exit 1; fi
if [ "${XDG_SESSION_TYPE:-}" != "x11" ]; then
  echo "❌ Session is '${XDG_SESSION_TYPE:-unknown}', not x11. Log in with Zorin on Xorg."
  exit 1
fi
sudo apt-get update
# X11-hands subset of the canonical list in README/run-grim.sh
sudo apt-get install -y xdotool wmctrl xclip x11-xserver-utils libglib2.0-bin gnome-screenshot ffmpeg playerctl pulseaudio-utils python3-pyatspi at-spi2-core
gsettings set org.gnome.desktop.interface toolkit-accessibility true || echo "⚠️ gsettings failed (non-GNOME?) — enable toolkit-accessibility manually."
/usr/bin/python3 -c "import pyatspi; print('✅ AT-SPI OK in system python')" || { echo "❌ pyatspi import failed — check python3-pyatspi install."; exit 1; }
echo "✅ X11 hands ready. Test: grim-x11-hands snapshot  (or python3 -m hands.x11_hands)"
echo "⚠️ Log out/in once if AT-SPI snapshot is empty."
