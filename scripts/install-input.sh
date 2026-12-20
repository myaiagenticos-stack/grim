#!/bin/bash
# Grim input hands installer ⌨️🖱️ — xdotool + ydotool + xclip +
# python3-evdev, and OPTIONAL /dev/uinput group access so Grim can
# create its REAL virtual keyboard+mouse (top input rung).
#
# Gated: every sudo change is explained and confirmed first.
# Nothing here runs automatically — you run this script yourself,
# and the uinput section asks separately. Safe to re-run.
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
  echo "❌ Run as your normal user, not sudo/root. The script asks"
  echo "   for sudo only for the exact steps you confirm."
  exit 1
fi
# $USER is spoofable/unset in odd shells — always ask the kernel.
USER_NAME="$(id -un)"
echo "$USER_NAME" | grep -Eq '^[a-z_][a-z0-9_-]*$' || { echo "❌ Bad username: $USER_NAME"; exit 1; }
# Every sudo step is confirmed interactively; never hang or
# silently skip when stdin is not a terminal (pipe/cron/agent).
if [ ! -t 0 ]; then
  echo "❌ Non-interactive stdin — this installer asks before each"
  echo "   sudo step. Run it yourself in a terminal:"
  echo "     ./scripts/install-input.sh"
  exit 2
fi

echo "⌨️ Grim input hands install"
echo "   Session type: ${XDG_SESSION_TYPE:-unknown}"
if [ "${XDG_SESSION_TYPE:-}" != "x11" ]; then
  echo "⚠️  Not an X11 session. xdotool (the primary backend) needs"
  echo "   X11 — on Zorin, log in with 'Zorin on Xorg'. ydotool is"
  echo "   the Wayland-capable fallback but covers fewer actions."
fi
echo
echo "Step 1 installs: xdotool ydotool xclip wmctrl python3-evdev"
echo "  xdotool = XTest fallback/probe     xclip = unicode paste"
echo "  ydotool = daemon backend           wmctrl = focus_window"
echo "  python3-evdev = uinput device (ctypes fallback if absent)"
read -r -p "Install these packages with sudo apt? [y/N] " ans || ans=""
case "$ans" in
  y|Y|yes|YES)
    sudo apt-get update
    sudo apt-get install -y xdotool ydotool xclip wmctrl python3-evdev
    echo "✅ Packages installed."
    ;;
  *)
    echo "⏭️  Skipped package install."
    ;;
esac

echo
echo "Step 2 (OPTIONAL, recommended): /dev/uinput access."
echo "⚠️  WARNING: this adds your user to the 'input' group and a"
echo "   udev rule so that group can write /dev/uinput. ANY process"
echo "   running as a user in 'input' can then inject keyboard and"
echo "   mouse input — keylogger-level trust. This enables Grim's"
echo "   top backend: a real virtual keyboard+mouse (uinput),"
echo "   which also works where XTest cannot. xdotool on X11 does"
echo "   NOT need this and remains the fallback."
read -r -p "Set up uinput group access? [y/N] " ans || ans=""
case "$ans" in
  y|Y|yes|YES)
    RULE=/etc/udev/rules.d/99-grim-uinput.rules
    echo "KERNEL==\"uinput\", GROUP=\"input\", MODE=\"0660\", OPTIONS+=\"static_node=uinput\"" \
      | sudo tee "$RULE" >/dev/null
    echo "✅ Wrote $RULE"
    sudo udevadm control --reload-rules
    sudo udevadm trigger --subsystem-match=misc --sysname-match=uinput || true
    if [ ! -e /dev/uinput ]; then
      echo "ℹ️  /dev/uinput does not exist yet; loading the module:"
      sudo modprobe uinput || echo "⚠️  modprobe uinput failed — check 'lsmod | grep uinput'."
    fi
    sudo usermod -aG input "$USER_NAME"
    echo "✅ Added $USER_NAME to group 'input'."
    echo "⚠️  Log out and back in for the group change to apply,"
    echo "   then verify:  groups   and   ls -l /dev/uinput"
    ;;
  *)
    echo "⏭️  Skipped uinput setup (ydotool/xdotool fallback used)."
    ;;
esac

echo
echo "ℹ️  ydotool also needs its daemon. This script does NOT enable"
echo "   it for you. If you want it, run yourself:"
echo "     systemctl --user enable --now ydotool   # if the unit exists"
echo "   or start 'ydotoold' manually in a terminal to test."
echo
echo "✅ Done. Check what Grim sees with backend_status"
echo "   (hands/input_hands.py) — see docs/INPUT-CONTROL.md."
