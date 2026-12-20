"""Grim self-heal dependencies 🛠️💀 Agentic, not chatbot.
Tool missing -> auto-install via sudo helper (no password) -> retry task.
Only allowlisted known packages. Never free apt from model text.
"""
import ctypes.util, glob, os, re, shutil, signal, stat, subprocess, sys, threading

# Root-owned helper installed by install-helper.sh (one sudo password, once).
# Self-heal is IMPOSSIBLE without it: sudo -n would just fail, so detect it
# up front and tell Mirza the exact one-time fix instead of retrying apt.
HELPER_PATH = "/usr/local/bin/grim-helper"
HELPER_FIX = "run ./scripts/install-helper.sh once"

_install_lock = threading.RLock()  # one apt/pip install at a time
_TRUSTED_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin", "/usr/local/bin")
_TOOL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*$")


def helper_installed(path=None) -> bool:
    """True only for a ROOT-OWNED, non-symlink, non-writable helper in a
    root-owned non-writable directory. A user-writable file at the helper
    path would be a sudoers NOPASSWD escalation, never trust it."""
    p = path or HELPER_PATH
    try:
        if os.path.islink(p):
            return False
        st = os.stat(p)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0:
            return False
        if st.st_mode & 0o022 or not st.st_mode & 0o111:
            return False
        dst = os.stat(os.path.dirname(os.path.abspath(p)) or "/")
        if dst.st_uid != 0 or dst.st_mode & 0o022:
            return False
        return os.access(p, os.X_OK)
    except OSError:
        return False


def _which_trusted(tool: str) -> str | None:
    """PATH binary only, from trusted system dirs. A same-named binary
    in ~/bin or cwd earlier on PATH must never satisfy/run as a tool."""
    if not tool or "/" in tool or not _TOOL_NAME.fullmatch(tool):
        return None
    found = shutil.which(tool, path=os.pathsep.join(_TRUSTED_DIRS))
    if not found:
        return None
    real = os.path.realpath(found)
    if os.path.dirname(real) not in _TRUSTED_DIRS + ("/usr/libexec",):
        # Resolved symlink target outside trusted dirs (alternatives):
        # accept only a ROOT-OWNED, non-group/world-writable regular
        # file -- a trusted-dir link to a user-writable binary must
        # never satisfy/run as a system tool.
        if os.path.dirname(found) not in _TRUSTED_DIRS:
            return None
        try:
            st = os.stat(real)
        except OSError:
            return None
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 \
                or st.st_mode & 0o022:
            return None
    return found if os.access(found, os.X_OK) else None


def _run_capture(cmd, timeout=15, env=None):
    """Captured-output runner with process-GROUP kill on timeout:
    the child starts a new session, so apt/pip grandchildren die
    with it instead of leaking and holding the dpkg/pip lock.
    Raises subprocess.TimeoutExpired (after the group is dead)."""
    proc = subprocess.Popen(list(cmd), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True,
                            env=env, start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        try:
            out, err = proc.communicate(timeout=5)
        except Exception:
            out, err = "", ""
        raise subprocess.TimeoutExpired(list(cmd), timeout,
                                        output=out, stderr=err)
    return subprocess.CompletedProcess(list(cmd), proc.returncode,
                                       out, err)


def _sudo() -> str:
    return _which_trusted("sudo") or "/usr/bin/sudo"

def helper_missing_message(tool: str = "", package: str = "") -> str:
    what = f" {tool}" + (f" ({package})" if package else "") if tool else ""
    return (f"ERROR: grim-helper is not installed, so Grim cannot "
            f"auto-install{what}. Mirza, {HELPER_FIX} in the "
            f"grim-voice-agent folder (the only time you type your sudo "
            f"password), then ask Grim again.")

# binary -> apt package (known safe map only)
TOOL_PACKAGE = {
    "brightnessctl": "brightnessctl",
    "gnome-screenshot": "gnome-screenshot",
    "scrot": "scrot",
    "import": "imagemagick",   # ImageMagick screenshot fallback
    "ffmpeg": "ffmpeg",
    "xdotool": "xdotool",
    "wmctrl": "wmctrl",
    "xclip": "xclip",
    "playerctl": "playerctl",
    "espeak": "espeak-ng-espeak",
    "espeak-ng": "espeak-ng",
    "spd-say": "speech-dispatcher",
    "notify-send": "libnotify-bin",
    "bluetoothctl": "bluez",
    "nmcli": "network-manager",
    "powerprofilesctl": "power-profiles-daemon",
    "upower": "upower",
    "acpi": "acpi",
    "parecord": "pulseaudio-utils",
    "pactl": "pulseaudio-utils",
    "zip": "zip",
    "unzip": "unzip",
    "htop": "htop",
    "vlc": "vlc",
    "mpv": "mpv",
    "totem": "totem",
    "xrandr": "x11-xserver-utils",
    "gsettings": "libglib2.0-bin",
    "gio": "libglib2.0-bin",
    "mousepad": "mousepad",
    # converter engines
    "pandoc": "pandoc",
    "soffice": "libreoffice",
    "libreoffice": "libreoffice",
    "magick": "imagemagick",
    "convert": "imagemagick",
    "pdftotext": "poppler-utils",
    "pdfinfo": "poppler-utils",
    "pdftoppm": "poppler-utils",
    "gs": "ghostscript",
    "7z": "p7zip-full",
    "ffprobe": "ffmpeg",
    # vault fingerprint (later, Dell 5421 sensor)
    "fprintd-verify": "fprintd",
    "fprintd-enroll": "fprintd",
}
# Pinned exact versions (docs/requirements-lock.txt) -- never unpinned
# latest from PyPI at voice-command time.
PIP_PACKAGE = {"patchright": "patchright>=1.64,<2",
               "playwright": "playwright==1.66.1",
               "argon2": "argon2-cffi==25.1.0",
               "cryptography": "cryptography==51.0.1",
               "PIL": "Pillow==10.2.0", "openpyxl": "openpyxl==3.1.2",
               "mss": "mss==10.1.0", "httpx": "httpx[socks]==0.28.1",
               "bs4": "beautifulsoup4==4.12.3"}

def _helper_install(package: str) -> str:
    """Install via root-owned grim-helper, NOPASSWD, allowlisted."""
    if not helper_installed():
        return helper_missing_message(package=package)
    try:
        r = _run_capture([_sudo(), "-n", HELPER_PATH,
                          "apt-install", package], timeout=600)
        out = (r.stdout or r.stderr or "").strip()
        return out if r.returncode == 0 else f"ERROR: {out[:300]}"
    except Exception as e:
        return f"ERROR: helper install failed: {e}"

def ensure(tool: str) -> tuple[bool, str]:
    """True if tool ready (installing if needed). Serialized: parallel
    voice tasks must not race apt."""
    with _install_lock:
        return _ensure_locked(tool)


def _ensure_locked(tool: str) -> tuple[bool, str]:
    if not _TOOL_NAME.fullmatch(tool or ""):
        return False, f"ERROR: bad tool name {tool!r}"
    if _which_trusted(tool):
        return True, f"{tool} ready"
    pkg = TOOL_PACKAGE.get(tool)
    if not pkg:
        return False, f"ERROR: {tool} missing, no known package map"
    if not helper_installed():
        # No helper -> sudo -n can never work. Say the exact fix, don't
        # burn minutes on apt-update/install retries that must fail.
        return False, helper_missing_message(tool, pkg)
    print(f"🛠️ Grim self-heal: {tool} missing, installing {pkg}...")
    try:
        from core import diary
        diary.log("self-heal", f"Installing {pkg} for missing {tool}")
    except Exception:
        pass
    out = _helper_install(pkg)
    if not _which_trusted(tool):
        # stale apt lists are the common failure: update once, retry once
        try:
            _run_capture([_sudo(), "-n", HELPER_PATH, "apt-update"],
                         timeout=300)
        except Exception:
            pass
        out = _helper_install(pkg)
    if _which_trusted(tool):
        return True, f"✅ Self-healed: installed {pkg}"
    if not helper_installed():
        return False, helper_missing_message(tool, pkg)
    return False, (f"ERROR: {tool} still missing after install {pkg}. {out} "
                   f"If grim-helper was never set up, {HELPER_FIX}.")

def ensure_pip(module: str) -> tuple[bool, str]:
    with _install_lock:
        return _ensure_pip_locked(module)


def _ensure_pip_locked(module: str) -> tuple[bool, str]:
    pkg = PIP_PACKAGE.get(module)
    if not pkg:
        # Allowlist first: never __import__ an arbitrary model-named
        # module just to check whether it exists.
        return False, f"ERROR: {module} missing, no pip map"
    try:
        __import__(module)
        return True, f"{module} ready"
    except ImportError:
        pass
    import sys
    try:
        r = _run_capture([sys.executable, "-m", "pip", "install",
                          "--no-input", "--disable-pip-version-check",
                          "--only-binary=:all:", pkg], timeout=600)
    except subprocess.TimeoutExpired:
        return False, f"ERROR: pip install {pkg} timed out"
    import importlib
    importlib.invalidate_caches()  # new site-packages entry visible
    try:
        __import__(module)
        return True, f"✅ Self-healed: pip installed {pkg}"
    except ImportError:
        return False, f"ERROR: pip install {pkg} failed: {r.stderr[:200]}"


# ------------------------------------------------- browser self-heal 🌐
# Live bug 2026-12-19: patchright pip package present but Chromium
# binary missing (~/.cache/ms-playwright/chromium-*/chrome) ->
# "Executable doesn't exist ... run patchright install", and Grim
# could not run that install itself. Now: first browser use (or the
# structured shell route) installs it via the VENV python module
# form `python -m patchright install chromium` (never bare
# `patchright`/`which patchright` -- the CLI may not be on PATH),
# then the caller retries the open automatically.
_BROWSER_ENGINES = ("patchright", "playwright")

def find_ms_playwright_chromium(home: str | None = None) -> str | None:
    """Patchright/Playwright downloaded Chromium executable, or None."""
    root = os.path.expanduser(home or os.environ.get("HOME") or "~")
    pats = (".cache/ms-playwright/chromium-*/chrome-linux64/chrome",
            ".cache/ms-playwright/chromium-*/chrome-linux/chrome",
            ".cache/ms-playwright/chromium_headless_shell-*/"
            "chrome-headless-shell-linux64/chrome-headless-shell",
            ".cache/ms-playwright/chromium-*/chrome-mac/Chromium.app/"
            "Contents/MacOS/Chromium")
    cands = []
    for pat in pats:
        cands.extend(sorted(glob.glob(os.path.join(root, pat)),
                            reverse=True))
    for cand in cands:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None

def ensure_browser_chromium(engine: str = "patchright", runner=None,
                            progress=None) -> tuple[bool, str, str | None]:
    """(ok, message, executable). Missing binary -> venv
    `python -m <engine> install chromium`, verify executable after.
    progress(title, detail, pct) feeds the Island; never raises."""
    engine = engine if engine in _BROWSER_ENGINES else "patchright"
    found = find_ms_playwright_chromium()
    if found:
        return True, f"browser Chromium ready: {found}", found
    def _prog(detail, pct):
        if progress:
            try: progress("Browser setup", detail, pct)
            except Exception: pass
    with _install_lock:
        found = find_ms_playwright_chromium()  # recheck under lock
        if found:
            return True, f"browser Chromium ready: {found}", found
        ok, msg = _ensure_pip_locked(engine)
        if not ok:
            return False, msg, None
        _prog(f"Chromium download ho raha hai ({engine} install)…", 30)
        argv = [sys.executable, "-m", engine, "install", "chromium"]
        try:
            if runner is not None:
                r = runner(argv, 900)
            else:
                r = _run_capture(argv, timeout=900)
        except subprocess.TimeoutExpired:
            return False, (f"ERROR: {engine} Chromium install timed "
                           "out (15 min). Internet check karke dobara "
                           "bolo, Grim khud retry karega."), None
        except Exception as e:
            return False, f"ERROR: {engine} Chromium install failed: {e}", None
        found = find_ms_playwright_chromium()
        if found:
            _prog("Chromium ready, browser khul raha hai…", 90)
            return True, f"✅ Self-healed: {engine} Chromium installed: {found}", found
        tail = ((getattr(r, "stderr", "") or getattr(r, "stdout", ""))
                or "").strip()[-300:]
        return False, (f"ERROR: {engine} install chromium ran but no "
                       f"Chromium executable appeared"
                       + (f": {tail}" if tail else "")), None

def ensure_agent_browser(progress=None) -> tuple[bool, str]:
    """agent-browser CLI + its local Chromium, self-healed."""
    try:
        from hands import agent_browser as AB
    except Exception as e:
        return False, f"ERROR: agent-browser hand unavailable: {e}"
    if progress:
        try: progress("Browser setup", "agent-browser check ho raha hai…", 15)
        except Exception: pass
    binary, reason = AB.ensure_installed()
    if binary:
        return True, f"agent-browser ready: {binary}"
    return False, f"ERROR: {reason}"

def run_with_heal(cmd: list, timeout=15, env=None) -> str:
    """Run command; if binary missing, install dependency, retry once."""
    if not cmd or "/" in str(cmd[0]):
        return "ERROR: run_with_heal needs a bare tool name, not a path"
    tool = str(cmd[0])
    ok, msg = ensure(tool)
    if not ok:
        return msg
    exe = _which_trusted(tool)
    if not exe:
        return f"ERROR: {tool} not in trusted PATH dirs"
    try:
        r = _run_capture([exe] + list(cmd[1:]), timeout=timeout, env=env)
        out = (r.stdout or r.stderr or "").strip()[:4000]
        prefix = msg + "\n" if "Self-healed" in msg else ""
        return prefix + (out if r.returncode == 0 else f"ERROR: {out[:300]}")
    except Exception as e:
        return f"ERROR: {e}"

# --- 🧪 Self-test support (extras.py consumes this; keep names stable) ---
# Binaries Grim needs for X11 hands / capture / brightness.
SYSTEM_TOOLS = ("xdotool", "wmctrl", "xclip", "ffmpeg", "brightnessctl")

def _portaudio_present() -> bool:
    """libportaudio2 check: ctypes find_library, ldconfig fallback."""
    try:
        if ctypes.util.find_library("portaudio"):
            return True
    except Exception:
        pass
    ldconfig = shutil.which("ldconfig") or "/sbin/ldconfig"
    try:
        r = _run_capture([ldconfig, "-p"], timeout=10)
        return "libportaudio" in (r.stdout or "")
    except Exception:
        return False

def missing_system_deps() -> list:
    """Missing system deps for self-test, e.g. ['libportaudio2', 'ffmpeg'].

    Checks libportaudio2 (voice mic/speaker) plus xdotool, wmctrl, xclip,
    ffmpeg and brightnessctl. Empty list = all present. Order is stable.
    """
    missing = []
    if not _portaudio_present():
        missing.append("libportaudio2")
    missing += [t for t in SYSTEM_TOOLS if not _which_trusted(t)]
    return missing


# --- 📸 Capture/record tool presence (self-test data) ---
# Screenshot needs ANY ONE of the chain; record needs ffmpeg.
# extras.self_test() consumes missing_system_deps() today; it (or the
# harness) can use capture_tools_status() for per-tool presence.
CAPTURE_TOOLS = ("gnome-screenshot", "scrot", "import", "ffmpeg")
SCREENSHOT_TOOLS = CAPTURE_TOOLS  # fallback chain, in order
RECORD_TOOLS = ("ffmpeg",)

def tool_presence(tools=None) -> dict:
    """{tool: bool} presence in trusted PATH dirs (no install)."""
    return {t: bool(_which_trusted(t))
            for t in (tools or CAPTURE_TOOLS)}

def capture_tools_status() -> dict:
    """Self-test data: presence of each capture tool + readiness."""
    presence = tool_presence(CAPTURE_TOOLS)
    return {**presence,
            "screenshot_ready": any(presence.values()),
            "record_ready": presence.get("ffmpeg", False)}

def apt_install_command(tool_or_package: str) -> str:
    """ONE exact manual install command for a tool/package."""
    name = str(tool_or_package or "").strip()
    pkg = TOOL_PACKAGE.get(name, name)
    if not re.fullmatch(r"[a-z0-9][a-z0-9+.\-]{0,80}", pkg or ""):
        return ""
    return f"sudo apt install -y {pkg}"

# --- 🔐 Privileged helper verbs (caller MUST gate/confirm first) ---
# The root-owned grim-helper re-validates everything (allowlist,
# protected packages, simulation); these wrappers only shape the call.
_PKG_RE = re.compile(r"[a-z0-9][a-z0-9+.\-]{0,80}")

def _helper_call(verb: str, arg: str) -> str:
    if not helper_installed():
        return helper_missing_message(package=arg)
    try:
        r = _run_capture([_sudo(), "-n", HELPER_PATH, verb, arg],
                         timeout=600)
        out = ((r.stdout or "") + (r.stderr or "")).strip()
        return out if r.returncode == 0 else f"ERROR: {out[:500]}"
    except Exception as e:
        return f"ERROR: grim-helper {verb} failed: {e}"

def helper_apt_remove(package: str) -> str:
    """Remove ONE exact package via grim-helper apt-remove.
    GATE FIRST (permission confirm) in the caller/harness."""
    pkg = str(package or "").strip()
    if not _PKG_RE.fullmatch(pkg) or pkg.endswith(("+", "-")):
        return f"ERROR: not an exact package name: {package!r}"
    return _helper_call("apt-remove", pkg)

def helper_install_deb(path: str) -> str:
    """Install a local .deb (under the user's home) via grim-helper
    install-deb. GATE FIRST in the caller/harness. The helper checks
    caller ownership, no symlinks, protected package names, and
    simulates with --no-remove before installing."""
    raw = str(path or "").strip()
    home = os.path.realpath(os.path.expanduser("~"))
    real = os.path.realpath(os.path.expanduser(raw))
    if not raw.lower().endswith(".deb"):
        return f"ERROR: not a .deb file: {raw}"
    if not (real.startswith(home + os.sep)):
        return f"BLOCKED: .deb must be under your home: {real}"
    if os.path.islink(os.path.expanduser(raw)) or not os.path.isfile(real):
        return f"ERROR: .deb not found (or symlink refused): {real}"
    return _helper_call("install-deb", real)
