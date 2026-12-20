# Grim Permission System 🔐

Owner / developer / only user: **Usman Mirza — Mirza Cyber Hub**

## How sudo works without password
1. You run `install-helper.sh` once, type password once.
2. It installs `/usr/local/bin/grim-helper` (root-owned, you cannot edit it as normal user).
3. One sudoers line: only that helper runs with NOPASSWD. Nothing else.
4. Grim calls: `sudo -n grim-helper apt-install vlc`
5. Helper checks an allowlist: apt update/install/remove, install-deb,
   and config-write (ONE validated sysctl drop-in
   `/etc/sysctl.d/99-grim.conf`, allowlisted numeric keys only,
   mode 644, backup). No service verbs, no arbitrary system-write,
   no shell, no free commands. Services go through
   systemctl/polkit as your user. Package names are regex-checked.
   All calls logged to syslog.

Grim never knows, asks for, or stores your password. 🔑🚫

## 4 layers
| Layer | Voice command | Behaviour |
|---|---|---|
| 🟡 1 ONCE | "Grim, confirm each time" | Ask once per exact action |
| 🟢 2 SESSION | "Grim, session allow" | No repeat asks until Grim stops/restarts |
| 🔓 3 FULL | "Grim, full system access" | Never ask again, survives Grim restart |
| 🦾 4 AUTONOMOUS | Island manual click + confirm only | Free shell/system config, OS-critical paths protected; restart returns to Full |

## Always confirm, every layer ⚠️
Only these three: **system shutdown, system restart, pay**.
Once = ask once per exact action. Session = no repeat asks in the session. Full/Autonomous = NEVER ask permission except shutdown/restart/pay. Destructive/root/package/input actions are normal gate, not always-confirm. Disk wipe/user delete from shell: refused, never run. Password/OTP: hard-refused, never typed. On yes/tap Grim auto-executes the exact stored action itself; the model never re-calls and never asks again.

## Revoke anytime
- Voice: "Grim, permissions off"
- Terminal: `sudo rm /etc/sudoers.d/grim`
