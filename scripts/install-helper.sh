#!/bin/bash
# Run ONCE yourself. Only time you type your sudo password.
set -euo pipefail
if [ "$(id -u)" -eq 0 ]; then echo "❌ Run as your normal user, not sudo/root."; exit 1; fi
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$DIR/grim-helper"
[ -f "$SRC" ] && [ ! -L "$SRC" ] || { echo "❌ grim-helper missing or symlink."; exit 1; }
USER_NAME="$(id -un)"
echo "$USER_NAME" | grep -Eq '^[a-z_][a-z0-9_-]*$' || { echo "❌ Bad username."; exit 1; }
sudo install -o root -g root -m 755 "$SRC" /usr/local/bin/grim-helper
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
{
  echo "# Grim helper (see README 'Helper threat model'): ANY process"
  echo "# running as $USER_NAME can invoke the allowlisted verbs"
  echo "# (apt-update/apt-install/apt-remove/install-deb) as root"
  echo "# with no password. install-deb runs .deb maintainer scripts"
  echo "# as root. Grim's permission gate is the consent layer;"
  echo "# the helper re-validates packages/paths. Revoke: sudo rm"
  echo "# /etc/sudoers.d/grim /usr/local/bin/grim-helper"
  printf '%s ALL=(root) NOPASSWD: /usr/local/bin/grim-helper\n' "$USER_NAME"
} > "$TMP"
sudo visudo -c -f "$TMP"
sudo install -o root -g root -m 440 "$TMP" /etc/sudoers.d/grim
echo "✅ Grim helper installed. Allowlisted sudo tasks need NO password."
echo "ℹ️ Verbs: apt-update, apt-install <pkg>, apt-remove <pkg>, install-deb <~/file.deb>."
echo "ℹ️ The ONE sudoers line covers the helper binary, so new verbs need no sudoers change — just re-run this script to update the helper."
echo "⚠️ Threat model: any process running as $USER_NAME can call the helper (incl. install-deb, whose maintainer scripts run as root). Grim gate + helper allowlist are the wall — see README."
