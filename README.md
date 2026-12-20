# Grim 💀 Voice Agent for Zorin OS (X11)

[![Release](https://img.shields.io/github/v/release/myaiagenticos-stack/grim?color=16A34A&labelColor=07120D)](https://github.com/myaiagenticos-stack/grim/releases/latest) [![Stars](https://img.shields.io/github/stars/myaiagenticos-stack/grim?color=16A34A&labelColor=07120D)](https://github.com/myaiagenticos-stack/grim/stargazers) [![License](https://img.shields.io/github/license/myaiagenticos-stack/grim?color=16A34A&labelColor=07120D)](LICENSE) [![CI](https://github.com/myaiagenticos-stack/grim/actions/workflows/ci.yml/badge.svg)](https://github.com/myaiagenticos-stack/grim/actions/workflows/ci.yml)

**Talk to your Linux desktop — Grim listens, plans, and controls it for you. No screenshots, permission-gated, Dynamic Island UI.**

- 🎙️ Voice control of apps, files, browser, system (37 voice tools)
- 🛡️ Permission gate: full access once = never asked again (except shutdown/restart/pay)
- 🐧 Zorin OS / X11, AT-SPI + uinput, Gemini Live + LiveKit

![Grim demo](docs/demo.png)


## ⬇️ Download (no source code needed)

**Latest release:** https://github.com/myaiagenticos-stack/grim/releases/latest (v2026.12.20.2 direct links below)

| File | Use |
|---|---|
| [Grim-Lite-x86_64.AppImage](https://github.com/myaiagenticos-stack/grim/releases/download/v2026.12.20.2/Grim-Lite-x86_64.AppImage) (2.4 MB) | Direct run, no install |
| [grim_2026.12.20.2_amd64.deb](https://github.com/myaiagenticos-stack/grim/releases/download/v2026.12.20.2/grim_2026.12.20.2_amd64.deb) (1.4 MB) | Double-click install (Debian/Ubuntu/Zorin) |

AppImage:
```bash
chmod +x Grim-Lite-x86_64.AppImage
./Grim-Lite-x86_64.AppImage
```

.deb:
```bash
sudo apt install ./grim_2026.12.20.2_amd64.deb
grim
```

First run: Grim opens its ENV dialog — paste your own LiveKit + Gemini keys
inside Grim (never in chat). Keys stay on your machine in `~/.config/grim/.env` (0600).

Version: see `VERSION`. Gemini 3.1 Flash Live (thinking minimal) +
LiveKit. Audio only, no vision. Dynamic Island pill UI: idle small,
expands live per real backend event (searching / folder / app /
system / convert / permission / error). Own harness v2 in `core/`
(planner/router/chain/parallel/undo/metrics, docs/HARNESS.md) — no
external agent harness. 37 voice tools. Python >= 3.10 required
(the launcher checks and refuses older interpreters).

## AppImage (direct run) 📦
```bash
chmod +x Grim-Lite-x86_64.AppImage
./Grim-Lite-x86_64.AppImage            # Island pill -> ENV dialog first run
./Grim-Lite-x86_64.AppImage --auto-test
./Grim-Lite-x86_64.AppImage --backend-only
```
Bundled: Grim + Python deps (PySide6/LiveKit). System python3
(>=3.10) + apt tools still needed once (AppRun prints the exact
apt line when missing). Keys: paste inside Grim (tray/gear/
long-press pill -> ENV dialog) -> ~/.config/grim/.env (0600).
Drag any file/link/text onto the Island — Grim expands a data
card and tells you what it is (Open / Path copy / Convert).
Optional ENV-dialog features: `OPENWEATHER_API_KEY` (weather any
city, Pakistan chhota/bara sheher, Island card + forecast) and
`GMAIL_ADDRESS` + `GMAIL_APP_PASSWORD` (Google App Password,
myaccount.google.com/apppasswords — inbox/read/search/send/reply/
forward/spam/trash/archive/star/labels/attachments via IMAP/SMTP).
Keys sirf ENV dialog mein paste karo, chat mein kabhi nahi.
Build it: `./scripts/build-appimage.sh`

## Run (zip/folder)
```bash
sudo apt install -y libportaudio2 portaudio19-dev python3-venv python3-pyatspi at-spi2-core libegl1 libxcb-cursor0 xdotool wmctrl xclip x11-xserver-utils libglib2.0-bin gnome-screenshot scrot imagemagick ffmpeg brightnessctl pulseaudio-utils wireplumber alsa-utils playerctl libnotify-bin speech-dispatcher espeak-ng network-manager bluez power-profiles-daemon upower
./scripts/install-helper.sh   # once (RE-RUN after updates: new helper verbs apt-remove/install-deb)
./run-grim.sh            # island pill -> press Start -> talk
```
That apt line is the canonical system-dep list (identical in
`run-grim.sh`); some entries are fallbacks (scrot/imagemagick for
screenshots, wireplumber/alsa-utils for volume). No manual venv
step: `./run-grim.sh` bootstraps `.venv` itself — creates it
(`--system-site-packages` for python3-pyatspi) if missing, repairs
it in place or moves a broken one aside to `.venv.broken-<time>`,
and reinstalls `requirements.txt` whenever its sha256 changes
(stamp: `.venv/.grim-requirements.sha256`), so extracting an
updated zip over an old folder (keep `.env`) just works. A fresh
venv whose pip install fails stops the launch; an existing venv
whose update fails (offline) warns and starts, retrying next time.
Bundled Rust binaries (`rust/*/…-linux-x86_64`) are preferred over
stale `~/.local/bin`/PATH copies; preset `GRIM_X11_BIN` /
`GRIM_FILES_BIN` to override.
Auto-test (Grim tests himself, 34 checks + score + report): say **"Grim, auto test"** or `./run-grim.sh --auto-test`
Departments: say **"Grim, department status"** — 439 capabilities OS-01..IPC-10, honest status in `docs/DEPARTMENTS.md`
Backend only: `./run-grim.sh --backend-only` · autostart: `./run-grim.sh --autostart-backend`
Unknown flags / missing flag values are errors. First run creates `.env`
(0600, creation failures are reported, never silently ignored) and
the launcher validates all four keys (`LIVEKIT_URL` ws/wss,
`LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `GOOGLE_API_KEY`) are real
values, not placeholders, before starting. Placeholder detection is
whole-value/anchored only — a real secret merely containing
`paste`/`todo`/`example`/`xxx` mid-string is accepted. Quitting the
pill stops the backend (no orphan `agent.py`); a lock file prevents
duplicate frontends. Session permission is cleared on every backend
start/stop. `~/.local/share/grim/events.jsonl` + answers are 0600,
secrets are redacted before display/write, and events rotate at
2 MB on backend start.

## Helper threat model ⚠️
`scripts/install-helper.sh` installs root-owned
`/usr/local/bin/grim-helper` plus ONE sudoers line:
`<you> ALL=(root) NOPASSWD: /usr/local/bin/grim-helper`.
Understand what that grants:

- **Any process running as your user** — not just Grim — can invoke
  the helper's allowlisted verbs as root with no password:
  `apt-update`, `apt-install <exact-package>`,
  `apt-remove <exact-package>`, `install-deb <path-under-home>`,
  `config-write` (one validated sysctl drop-in
  `/etc/sysctl.d/99-grim.conf`, allowlisted numeric keys, mode 644,
  backup; no executable/cron/systemd/sudoers/ssh path reachable).
  There are deliberately NO service-* or arbitrary system-write
  verbs (removed 2026-12-20 audit: no caller, contradicted this
  model); services use systemctl/polkit as your user.
- `apt-install` can install any exact, non-protected package.
  `install-deb` runs that .deb's **maintainer scripts as root** —
  for anyone who can place a .deb under your home, that is
  effectively root code execution. The helper restricts it (caller-
  owned regular file under your home, no symlinks, protected
  package names refused, apt simulation must succeed and remove
  nothing, `--no-remove`), but it cannot make an untrusted .deb
  safe. Only install .debs you trust.
- This is accepted by design: Grim's permission gate is the consent
  layer (apt-remove/install-deb follow the normal gate: Once asks
  once, Session/Full/Autonomous direct), the helper is the
  validation layer (allowlist, protected packages, simulation,
  cascade caps, syslog). There is deliberately no second password
  prompt — that is what makes voice self-healing work.
- The verbs are intentionally **not** narrowed further in the
  sudoers line: sudoers argument matching is brittle and would
  break legitimate verbs; validation lives in the root-owned
  helper, which your user cannot modify.
- Revoke any time: `sudo rm /etc/sudoers.d/grim /usr/local/bin/grim-helper`
  (Grim then reports the exact fix instead of auto-installing).

## Packaging
```bash
./scripts/build-zip.sh            # -> ../grim-voice-agent.zip + SHA256
./scripts/build-zip.sh /tmp/x.zip # explicit output path
```
The zip never contains `.env`, `.venv`, `memory/`, `__pycache__`,
`*.pyc`, caches or databases — only source, docs, tests, bundled
Rust binaries, `VERSION` and `.env.example`.

## Structure
```
agent.py  run-grim.sh  VERSION  .env.example  requirements.txt  README.md   <- root (+ your .env)
personality/  SOUL.md AGENTS.md USER.md        <- edit personality/rules here
core/         harness.py planner.py state.py autotest.py departments.py fast_memory.py diary.py permissions.py deps.py
hands/        x11_hands rust_hands browser_hands agent_browser files_hands system_hands
              system_api small_controls input_hands extras web_intel vault converter
              os_core network hardware audio_bt security dev data
              productivity_media remote_recovery monitor_custom installer_ipc  <- one feature = one file
frontend/     main.py bridge.py backend_controller.py qml/ assets/
rust/         grim-x11-hands/ grim-files/      <- prebuilt binaries included, preferred at launch
scripts/      install-helper.sh install-browser.sh install-x11-hands.sh install-input.sh build-zip.sh grim-helper
docs/         BROWSER FRONTEND VAULT CONVERTER WEB-INTEL PERMISSIONS HARNESS
              API-COVERAGE INPUT-CONTROL DEPARTMENTS AUTO-TEST
tests/        test_*.py
memory/       daily diary (created at runtime, never zipped)
```

## Permissions
Once = ask once per exact action. Session = no repeat asks in the session. Full/Autonomous = NEVER ask permission except shutdown/restart/pay. Destructive/root/package/input actions are normal gate, not always-confirm. Disk wipe/user delete from shell: refused, never run. Password/OTP: hard-refused, never typed. On yes/tap Grim auto-executes the exact stored action itself; the model never re-calls and never asks again. Grim is the only gate.

## Tests
```bash
.venv/bin/python tests/test_grim.py
.venv/bin/python tests/test_harness.py
.venv/bin/python tests/test_frontend.py
.venv/bin/python tests/test_devops_frontend.py
.venv/bin/python tests/test_chief_devops.py
```
See `docs/DEPARTMENTS.md` for per-capability status and `docs/AUTO-TEST.md` for the live retest.

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 Usman Mirza / Mirza Cyber Hub.
---
## 🧬 MirzaCyberHub Ecosystem
[GRIM](https://github.com/myaiagenticos-stack/grim) · [GRIM Network](https://github.com/myaiagenticos-stack/grim-network) · [Binary Triage](https://github.com/myaiagenticos-stack/binary-triage) · [RouterSploit 2026](https://github.com/myaiagenticos-stack/routersploit-2026) · [GRIM OSINT Hunter](https://github.com/myaiagenticos-stack/grim-osint-hunter) · [👤 Profile](https://github.com/myaiagenticos-stack)

⭐ If this tool helps you, a star helps other researchers find it.
