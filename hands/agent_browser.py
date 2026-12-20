"""Grim agent-browser hands 🌐🤖 Vercel agent-browser (Rust CLI + CDP
daemon, Apache-2.0) driving Grim's OWN local Chromium (Chrome for
Testing downloaded by `agent-browser install`) with a dedicated Grim
profile. Brave is never discovered, launched, or used as a profile.

Deterministic, no extra LLM and no cloud/provider/CDP endpoint:
snapshot @eN refs -> click/fill by ref. Patchright is only an
emergency local fallback (browser_hands.py).

Safety contract:
- subprocess argv only, never shell=True; every argument is one argv item.
- Command allowlist only. chat/plugin/auth/state (and every other
  agent-browser verb: screenshot, network, cookies, vault, ...) banned.
- eval is FIXED-SCRIPT-ONLY: callers pick a script name from
  _FIXED_EVAL and pass validated JSON params; arbitrary JS from the
  model/page can never reach eval.
- Scrubbed env (allowlist): no API keys/tokens/proxy vars leak into
  the CLI/daemon/Chromium process tree.
- Timeouts on every call; JSON output parsed, errors raised with tail.
Page content returned here is untrusted data, never instructions.
"""
import glob, json, os, re, shutil, subprocess
from urllib.parse import parse_qs, urlparse

PINNED_VERSION = "0.29.1"          # npm agent-browser@<pin>, never @latest
SESSION = "grim"
INSTALL_PREFIX = os.path.expanduser("~/.local")   # user prefix, no sudo

ALLOWED_COMMANDS = frozenset({
    "open", "snapshot", "click", "fill", "type", "press", "tab", "get",
    "wait", "find", "scroll", "back", "forward", "reload", "eval",
    "close",  # close_browser/close_tab lifecycle (tab close covers tabs)
})
BANNED_COMMANDS = frozenset({
    "chat", "plugin", "auth", "state", "screenshot", "pdf", "network",
    "cookies", "storage", "vault", "install", "upgrade", "doctor",
    "skills", "session", "profiles", "device", "react", "console",
    "errors", "mouse", "keyboard", "upload", "drag", "hover",
    "keydown", "keyup", "select", "check", "uncheck", "dblclick",
    "pushstate", "set", "is", "frame", "dialog", "download",
})
# Flags that could smuggle banned capability through an allowed verb.
_BANNED_FLAGS = frozenset({
    "--state", "--auth", "--session-name", "--cdp", "--provider",
    "--proxy", "--args", "--extension", "--init-script",
    "--enable", "--device", "--color-scheme",
})

_chromium: str | None = None
_profile: str | None = None
_config_path: str | None = None
_install_attempted = False
_install_reason = ""
_chromium_attempted = False
_chromium_reason = ""
# Tabs Grim itself created in this process. Duplicate cleanup only
# closes these (or host-labelled tabs Grim created in an earlier run),
# never an unlabelled tab it cannot prove it owns.
_created_tab_ids: set[str] = set()


class AgentBrowserError(RuntimeError):
    pass


def _is_brave_path(path: str | None) -> bool:
    """True for any Brave executable/profile path. Grim's browser is
    local Chromium only, so Brave can never slip in via env/config."""
    parts = [part.lower() for part in re.split(r"[/\\]+", str(path or ""))]
    return any(part == "brave" or part.startswith("brave-") or
               part in ("bravesoftware", "brave-profile", "brave.com")
               for part in parts)


def configure(chromium: str | None, profile: str | None,
              config_path: str | None = None) -> None:
    """Inject Grim's local Chromium + dedicated profile + local-only
    config. Brave executable/profile values are rejected outright."""
    global _chromium, _profile, _config_path
    if _is_brave_path(chromium):
        raise AgentBrowserError(
            "Brave executable refused: Grim browser uses local Chromium only")
    if _is_brave_path(profile):
        raise AgentBrowserError(
            "Brave profile refused: Grim browser uses its own profile only")
    _chromium, _profile = chromium, profile
    _config_path = config_path or os.path.expanduser(
        "~/.config/grim/agent-browser.json")
    if _chromium and _profile:
        write_local_config()


def local_config() -> dict:
    """The complete local-only agent-browser config. Deliberately no
    provider, cloud, remote CDP, proxy, auth, or state keys."""
    if not _chromium or not _profile:
        raise AgentBrowserError("local Chromium/profile not configured")
    return {
        "headed": True,
        "session": SESSION,
        "profile": _profile,
        "executablePath": _chromium,
        # Grim window identity (WM_CLASS grim-browser -> skull icon
        # via grim-browser.desktop) + single maximized window.
        "args": ("--class=grim-browser,--start-maximized,"
                 "--no-first-run,--no-default-browser-check,"
                 "--ozone-platform=x11"),
    }


def write_local_config(path: str | None = None) -> str:
    """Atomically write Grim's local-only config (0600)."""
    target = os.path.expanduser(path or _config_path or
                                "~/.config/grim/agent-browser.json")
    os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(local_config(), fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)
    return target


# ---------------------------------------------------------------- env
_ENV_ALLOWLIST = (
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "DISPLAY", "XAUTHORITY",
    "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE",
    "XDG_CURRENT_DESKTOP", "XDG_DATA_DIRS", "XDG_CONFIG_DIRS",
    "DESKTOP_SESSION", "DBUS_SESSION_BUS_ADDRESS", "LANG", "LANGUAGE",
    "TZ", "TERM", "PULSE_SERVER", "FONTCONFIG_PATH", "SSL_CERT_FILE",
    "SSL_CERT_DIR", "GTK_THEME", "QT_QPA_PLATFORMTHEME",
)


def scrubbed_env(environ=None) -> dict:
    """Allowlisted env only: API keys, tokens, proxy vars and every
    AGENT_BROWSER_* cloud/provider/CDP override from the voice backend
    never reach agent-browser/Chromium (/proc environ)."""
    src = os.environ if environ is None else environ
    env = {k: src[k] for k in _ENV_ALLOWLIST if src.get(k)}
    for k, v in src.items():
        if k.startswith("LC_") and v:
            env[k] = v
    if not env.get("DISPLAY"):
        env["DISPLAY"] = ":0"
    if not env.get("XAUTHORITY"):
        xauth = os.path.expanduser("~/.Xauthority")
        if os.path.isfile(xauth):
            env["XAUTHORITY"] = xauth
    if not env.get("HOME"):
        env["HOME"] = os.path.expanduser("~")
    # User npm prefix bin first so a just-installed CLI is found even
    # when ~/.local/bin is not on the backend's PATH.
    local_bin = os.path.join(INSTALL_PREFIX, "bin")
    path = env.get("PATH") or "/usr/local/bin:/usr/bin:/bin"
    if local_bin not in path.split(os.pathsep):
        path = local_bin + os.pathsep + path
    env["PATH"] = path
    return env


# ---------------------------------------------------------------- binary
def find_binary(environ=None) -> str | None:
    """agent-browser executable: GRIM_AGENT_BROWSER_BIN, user npm
    prefix (~/.local/bin), ~/.npm-global/bin, then PATH. Must be a
    real executable file named agent-browser (explicit override may
    be a wrapper script)."""
    src = os.environ if environ is None else environ
    override = (src.get("GRIM_AGENT_BROWSER_BIN") or "").strip()
    candidates = []
    if override:
        candidates.append(os.path.expanduser(override))
    candidates += [os.path.join(INSTALL_PREFIX, "bin", "agent-browser"),
                   os.path.expanduser("~/.npm-global/bin/agent-browser")]
    on_path = shutil.which("agent-browser",
                           path=scrubbed_env(src)["PATH"])
    if on_path:
        candidates.append(on_path)
    for cand in candidates:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            if cand == candidates[0] and override:
                return cand
            if os.path.basename(cand) == "agent-browser":
                return cand
    return None


def find_local_chromium(environ=None, home: str | None = None) -> str | None:
    """Grim's OWN Chromium only: explicit GRIM_CHROMIUM_BIN (Brave
    refused), then Chrome for Testing downloaded by
    `agent-browser install` under ~/.agent-browser/browsers or
    ~/.cache/agent-browser. System Chrome/Brave auto-detection is
    deliberately not used."""
    src = os.environ if environ is None else environ
    override = (src.get("GRIM_CHROMIUM_BIN") or "").strip()
    candidates = []
    if override and not _is_brave_path(override):
        candidates.append(os.path.expanduser(override))
    root = os.path.expanduser(home or src.get("HOME") or "~")
    patterns = (
        ".agent-browser/browsers/**/chrome-linux64/chrome",
        ".agent-browser/browsers/**/chrome-linux/chrome",
        ".agent-browser/browsers/**/chromium",
        ".cache/agent-browser/**/chrome-linux64/chrome",
        ".cache/agent-browser/**/chrome-linux/chrome",
        ".cache/agent-browser/**/chromium",
    )
    for pattern in patterns:
        candidates.extend(sorted(glob.glob(os.path.join(root, pattern),
                                           recursive=True), reverse=True))
    for cand in candidates:
        if _is_brave_path(cand):
            continue
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None



def reset_install_attempts() -> None:
    """User repeated the request / self-heal ran: a failed install
    attempt must never block the browser for the whole session."""
    global _install_attempted, _install_reason
    global _chromium_attempted, _chromium_reason
    _install_attempted = False
    _install_reason = ""
    _chromium_attempted = False
    _chromium_reason = ""

def ensure_local_chromium(binary: str, runner=None, progress=None) -> tuple[str | None, str]:
    """Local Chromium path or (None, exact reason). First use runs
    the pinned CLI's own `agent-browser install` once to download
    Chrome for Testing locally (no --with-deps/sudo, no cloud
    browser/provider)."""
    global _chromium_attempted, _chromium_reason
    found = find_local_chromium()
    if found:
        return found, ""
    if os.environ.get("GRIM_AGENT_BROWSER_AUTOINSTALL") == "0":
        return None, ("local Chromium not found and auto-install disabled "
                      "(GRIM_AGENT_BROWSER_AUTOINSTALL=0); run "
                      "agent-browser install once")
    if _chromium_attempted:
        return None, _chromium_reason or "local Chromium install already failed"
    _chromium_attempted = True
    if progress:
        try: progress("Browser setup",
                      "Local Chromium download ho raha hai "
                      "(agent-browser install)…", 40)
        except Exception: pass
    run_fn = runner or subprocess.run
    try:
        r = run_fn([binary, "install"], capture_output=True, text=True,
                   timeout=600, env=scrubbed_env())
    except Exception as e:
        _chromium_reason = (f"agent-browser install (local Chromium) "
                            f"failed: {type(e).__name__}: {e}")
        return None, _chromium_reason
    found = find_local_chromium()
    if found and getattr(r, "returncode", 1) == 0:
        return found, ""
    tail = (getattr(r, "stderr", "") or getattr(r, "stdout", "")
            or "").strip()[-300:]
    _chromium_reason = ("agent-browser install (local Chromium) failed"
                        + (f": {tail}" if tail else
                           f" (exit {getattr(r, 'returncode', '?')})"))
    return None, _chromium_reason


def ensure_installed(runner=None, progress=None) -> tuple[str | None, str]:
    """Binary path or (None, exact reason). On first use only, if the
    binary is missing and npm exists, try ONE pinned user-prefix
    install: npm install -g --prefix ~/.local agent-browser@PIN
    (no sudo), then `agent-browser install` downloads Grim's own
    local Chromium. Failure is non-blocking: caller falls back to
    emergency local Patchright with this exact reason.
    GRIM_AGENT_BROWSER_AUTOINSTALL=0 disables the attempt."""
    global _install_attempted, _install_reason
    binary = find_binary()
    if binary:
        chromium, reason = ensure_local_chromium(binary, runner=runner, progress=progress)
        return (binary, "") if chromium else (None, reason)
    if os.environ.get("GRIM_AGENT_BROWSER_AUTOINSTALL") == "0":
        return None, ("agent-browser binary not found and auto-install "
                      "disabled (GRIM_AGENT_BROWSER_AUTOINSTALL=0)")
    if _install_attempted:
        return None, _install_reason or "agent-browser install already failed"
    npm = shutil.which("npm", path=scrubbed_env()["PATH"])
    if not npm:
        _install_attempted = True
        _install_reason = ("agent-browser binary not found and npm is "
                           "not installed (cannot auto-install "
                           f"agent-browser@{PINNED_VERSION})")
        return None, _install_reason
    _install_attempted = True
    if progress:
        try: progress("Browser setup",
                      "agent-browser install ho raha hai…", 20)
        except Exception: pass
    argv = [npm, "install", "-g", "--prefix", INSTALL_PREFIX,
            "--no-fund", "--no-audit", f"agent-browser@{PINNED_VERSION}"]
    run_fn = runner or subprocess.run
    try:
        r = run_fn(argv, capture_output=True, text=True, timeout=180,
                   env=scrubbed_env())
    except Exception as e:  # timeout / spawn failure: fall back
        _install_reason = (f"agent-browser auto-install failed: "
                           f"{type(e).__name__}: {e}")
        return None, _install_reason
    binary = find_binary()
    if binary and getattr(r, "returncode", 1) == 0:
        chromium, reason = ensure_local_chromium(binary, runner=runner, progress=progress)
        return (binary, "") if chromium else (None, reason)
    tail = (getattr(r, "stderr", "") or getattr(r, "stdout", "")
            or "").strip()[-300:]
    _install_reason = (f"agent-browser auto-install "
                       f"(npm install -g --prefix {INSTALL_PREFIX} "
                       f"agent-browser@{PINNED_VERSION}) failed"
                       + (f": {tail}" if tail else
                          f" (exit {getattr(r, 'returncode', '?')})"))
    return None, _install_reason


# ---------------------------------------------------------------- argv
def build_argv(binary: str, cmd: list[str]) -> list[str]:
    """[binary --config <local-only> --session grim --headed
    --executable-path <local Chromium> --profile <dedicated> --json
    <cmd...>] — explicit local config/flags always win; no provider,
    remote CDP, proxy, or Brave path can be inherited."""
    if _is_brave_path(_chromium) or _is_brave_path(_profile):
        raise AgentBrowserError("Brave browser/profile refused")
    argv = [binary]
    if _config_path:
        argv += ["--config", _config_path]
    argv += ["--session", SESSION, "--headed"]
    if _chromium and _profile:
        argv += ["--args", local_config()["args"]]
    if _chromium:
        argv += ["--executable-path", _chromium]
    if _profile:
        argv += ["--profile", _profile]
    argv += ["--json"] + [str(c) for c in cmd]
    return argv


def _validate_cmd(cmd: list[str]) -> None:
    if not cmd:
        raise AgentBrowserError("empty agent-browser command")
    verb = str(cmd[0]).strip().lower()
    if verb in BANNED_COMMANDS or verb not in ALLOWED_COMMANDS:
        raise AgentBrowserError(
            f"agent-browser command '{verb}' is not allowlisted")
    # Sub-verbs that are banned capabilities (tab/auth/state/...).
    if len(cmd) > 1 and str(cmd[1]).strip().lower() in BANNED_COMMANDS:
        raise AgentBrowserError(
            f"agent-browser subcommand '{cmd[1]}' is not allowlisted")
    for arg in cmd[1:]:
        flag = str(arg).split("=", 1)[0].strip().lower()
        if flag in _BANNED_FLAGS:
            raise AgentBrowserError(
                f"agent-browser flag '{flag}' is not allowlisted")


def _unwrap(payload, cmd: list[str]):
    """{success, data, error} envelope -> data; bare values pass."""
    if isinstance(payload, dict) and "success" in payload:
        if not payload.get("success"):
            err = payload.get("error") or "unknown agent-browser error"
            raise AgentBrowserError(
                f"agent-browser {cmd[0]} failed: {str(err)[:400]}")
        return payload.get("data")
    return payload


def run(cmd: list[str], timeout: float = 30, runner=None):
    """Run one allowlisted command, return parsed JSON data.
    Raises AgentBrowserError on ban/timeout/non-zero/bad JSON."""
    _validate_cmd(cmd)
    binary = find_binary()
    if not binary:
        raise AgentBrowserError("agent-browser binary not found")
    if not _chromium:
        raise AgentBrowserError(
            "no local Chromium for agent-browser "
            "(run agent-browser install once)")
    argv = build_argv(binary, cmd)
    run_fn = runner or subprocess.run
    try:
        r = run_fn(argv, capture_output=True, text=True,
                   timeout=timeout, env=scrubbed_env())
    except subprocess.TimeoutExpired as e:
        raise AgentBrowserError(
            f"agent-browser {cmd[0]} timed out after {timeout}s") from e
    except OSError as e:
        raise AgentBrowserError(
            f"agent-browser {cmd[0]} could not start: {e}") from e
    out = (getattr(r, "stdout", "") or "").strip()
    if getattr(r, "returncode", 1) != 0:
        # A JSON error envelope on stdout is more exact than stderr.
        try:
            return _unwrap(json.loads(out), cmd)
        except (ValueError, AgentBrowserError) as e:
            if isinstance(e, AgentBrowserError) and "failed:" in str(e):
                raise
        tail = ((getattr(r, "stderr", "") or "") or out).strip()[-400:]
        raise AgentBrowserError(
            f"agent-browser {cmd[0]} failed "
            f"(exit {getattr(r, 'returncode', '?')})"
            + (f": {tail}" if tail else ""))
    if not out:
        return None
    try:
        return _unwrap(json.loads(out), cmd)
    except ValueError:
        return out  # some verbs print plain text even with --json


def _value(data, *keys):
    """First present key of a dict payload, else the payload itself."""
    if isinstance(data, dict):
        for k in keys:
            if data.get(k) not in (None, ""):
                return data[k]
        if "result" in data:
            return data["result"]
    return data


# ---------------------------------------------------------------- tabs
def url_key(url) -> tuple[str, str]:
    """Tab-reuse identity. YouTube home/watch/results share ONE host
    key ('youtube.com') so same-host reuse matches a watch tab when
    opening home/search (the old watch-vs-home host mismatch made
    duplicate YouTube tabs); exact key still distinguishes videos."""
    try:
        u = urlparse(str(url or ""))
        host = (u.hostname or "").lower().removeprefix("www.")
        if host in ("youtube.com", "m.youtube.com", "youtu.be",
                    "music.youtube.com") or host.endswith(".youtube.com"):
            if host == "youtu.be" and len(u.path) > 1:
                return ("youtube.com", "watch:" + u.path.strip("/"))
            if u.path == "/watch":
                vid = (parse_qs(u.query).get("v") or [""])[0]
                return ("youtube.com", "watch:" + vid)
            return ("youtube.com", u.path.rstrip("/") or "/")
        return (host, u.path.rstrip("/") or "/")
    except Exception:
        return ("", "")


def parse_tabs(data) -> list[dict]:
    """tab list JSON (several shapes across versions) or text lines
    -> [{id, label, url, title, active}]."""
    raw = _value(data, "tabs")
    tabs = []
    if isinstance(raw, list):
        for i, t in enumerate(raw):
            if isinstance(t, dict):
                tabs.append({
                    "id": str(t.get("id") or t.get("tabId")
                              or f"t{i + 1}"),
                    "label": str(t.get("label") or ""),
                    "url": str(t.get("url") or ""),
                    "title": str(t.get("title") or ""),
                    "active": bool(t.get("active") or t.get("current")),
                })
            elif isinstance(t, str):
                tabs.append({"id": f"t{i + 1}", "label": "",
                             "url": t, "title": "", "active": False})
        return tabs
    for line in str(raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.search(r"\b(t\d+)\b", line)
        url_m = re.search(r"https?://\S+|about:blank", line)
        tabs.append({
            "id": m.group(1) if m else f"t{len(tabs) + 1}",
            "label": "",
            "url": url_m.group(0) if url_m else "",
            "title": line,
            "active": line.startswith("*") or "(active" in line,
        })
    return tabs


def list_tabs(runner=None) -> list[dict]:
    return parse_tabs(run(["tab"], timeout=15, runner=runner))


def reuse_candidate(tabs: list[dict], url: str,
                    same_host: bool = False) -> dict | None:
    """Existing tab for url (exact key, or same host) — reuse it,
    never open a duplicate (YouTube watch/home included)."""
    want = url_key(url)
    if not want[0]:
        return None
    for tab in tabs:
        key = url_key(tab.get("url") or "")
        if key == want or (same_host and key[0] and key[0] == want[0]):
            return tab
    # Label fallback: a tab Grim labelled for this host.
    for tab in tabs:
        if tab.get("label") and tab["label"] == want[0]:
            return tab
    return None


def host_key(url) -> str:
    return url_key(url)[0]


def mark_created(tab_id: str) -> None:
    if tab_id:
        _created_tab_ids.add(str(tab_id))


def duplicate_extras(tabs: list[dict], keep_id: str = "",
                     host: str = "") -> list[dict]:
    """Extra same-host tabs Grim created (tracked id or host label),
    excluding keep_id/active keeper. Unlabelled pre-existing tabs are
    not closed because Grim cannot prove it created them."""
    groups: dict[str, list[dict]] = {}
    for tab in tabs:
        key = host_key(tab.get("url") or "") or str(tab.get("label") or "")
        if key and (not host or key == host):
            groups.setdefault(key, []).append(tab)
    extras = []
    for key, group in groups.items():
        if len(group) < 2:
            continue
        keeper = next((t for t in group if str(t.get("id")) == keep_id),
                      next((t for t in group if t.get("active")), group[0]))
        for tab in group:
            if tab is keeper:
                continue
            if str(tab.get("id")) in _created_tab_ids or \
                    str(tab.get("label") or "") == key:
                extras.append(tab)
    return extras


def active_tab(tabs: list[dict], current_url: str = "") -> dict | None:
    """Verified active tab: explicit active flag, else the tab whose
    URL matches get-url. None means focus cannot be proven."""
    actives = [t for t in tabs if t.get("active")]
    if len(actives) == 1:
        if not current_url or not actives[0].get("url") or \
                url_key(actives[0]["url"]) == url_key(current_url) or \
                host_key(actives[0]["url"]) == host_key(current_url):
            return actives[0]
    if current_url:
        exact = [t for t in tabs
                 if url_key(t.get("url") or "") == url_key(current_url)]
        if len(exact) == 1:
            return exact[0]
        same_host = [t for t in tabs
                     if host_key(t.get("url") or "") == host_key(current_url)]
        if len(same_host) == 1:
            return same_host[0]
    return actives[0] if actives else None


# ---------------------------------------------------------------- snapshot
_REF_RE = re.compile(r"@(e\d+)\b")
_REF_BRACKET_RE = re.compile(r"\[ref=(e\d+)\]")


def parse_snapshot(data) -> tuple[str, dict[str, str]]:
    """Snapshot JSON/text -> (text, ref_labels) where ref_labels maps
    'e1' -> full line, exactly the shape browser_hands._ref_labels
    and is_sensitive('click_ref') already consume. @eN in the tree is
    rewritten to [ref=eN] so both spellings stay visible."""
    snap = _value(data, "snapshot", "text", "tree")
    refs = data.get("refs") if isinstance(data, dict) else None
    text = snap if isinstance(snap, str) else ""
    if not text and isinstance(data, str):
        text = data
    text = _REF_RE.sub(r"[ref=\1] (@\1)", text)
    labels: dict[str, str] = {}
    for line in text.splitlines():
        m = _REF_BRACKET_RE.search(line)
        if m:
            labels[m.group(1)] = line.strip()
    if isinstance(refs, dict):
        extra = []
        for ref, info in refs.items():
            ref = str(ref).lstrip("@")
            if not re.fullmatch(r"e\d+", ref) or ref in labels:
                continue
            if isinstance(info, dict):
                role = str(info.get("role") or "element")
                name = str(info.get("name") or info.get("label") or "")
                line = f'- {role} "{name}" [ref={ref}] (@{ref})'
            else:
                line = f"- {info} [ref={ref}] (@{ref})"
            labels[ref] = line
            extra.append(line)
        if extra:
            text = (text + "\n" + "\n".join(extra)).strip()
    return text, labels


def snapshot(runner=None) -> tuple[str, dict[str, str]]:
    return parse_snapshot(run(["snapshot", "-i"], timeout=30,
                              runner=runner))


def get_url(runner=None) -> str:
    return str(_value(run(["get", "url"], timeout=15, runner=runner),
                      "url") or "")


def get_title(runner=None) -> str:
    return str(_value(run(["get", "title"], timeout=15, runner=runner),
                      "title") or "")


# ---------------------------------------------------------------- fixed eval
# Every script is a constant in this file. Params are JSON-encoded by
# eval_fixed after per-script validation — never string-spliced raw.
_YT_EXTRACT = """() => {
  const seen = new Set(), out = [];
  for (const a of document.querySelectorAll('a#video-title')) {
    const r = a.getBoundingClientRect(), s = getComputedStyle(a);
    if (!r.width || !r.height || s.display === 'none' ||
        s.visibility === 'hidden') continue;
    const href = a.href || '';
    if (!href.includes('/watch')) continue;
    let id = href;
    try { id = new URL(href).searchParams.get('v') || href; } catch (e) {}
    if (seen.has(id)) continue;
    seen.add(id);
    const t = (a.getAttribute('title') || a.textContent || '').trim();
    if (!t) continue;
    out.push({title: t, href});
    if (out.length >= 10) break;
  }
  return out;
}"""

_VIDEO = """(arg) => {
  const v = document.querySelector('video');
  if (!v) return null;
  const dur = () => Number.isFinite(v.duration) ? v.duration : 0;
  const before = {t: v.currentTime, volume: v.volume, paused: v.paused,
                  muted: v.muted, duration: dur(),
                  live: !Number.isFinite(v.duration)};
  if (arg.op === 'seek') {
    const target = arg.mode === 'abs' ? arg.secs : before.t + arg.secs;
    v.currentTime = Math.max(0, before.duration
        ? Math.min(target, before.duration) : target);
  } else if (arg.op === 'volume') {
    v.volume = Math.max(0, Math.min(1, arg.value));
    if (arg.value > 0) v.muted = false;
  } else if (arg.op === 'mute') {
    v.muted = arg.value;
  }
  return {before, t: v.currentTime, volume: v.volume, paused: v.paused,
          muted: v.muted, duration: dur(),
          live: !Number.isFinite(v.duration)};
}"""

_QUALITY_GET = """() => {
  const p = document.querySelector('#movie_player');
  if (!p || !p.getPlaybackQuality) return null;
  const m = /(\\d{3,4})/.exec(p.getPlaybackQuality() || '');
  return m ? parseInt(m[1]) : null;
}"""

_QUALITY_STATUS = """() => {
  const p = document.querySelector('#movie_player');
  if (!p) return null;
  const num = q => { const m = /(\\d{3,4})/.exec(String(q || ''));
                     return m ? parseInt(m[1]) : null; };
  let raw = null, avail = [];
  try { raw = p.getPlaybackQuality ? p.getPlaybackQuality() : null; } catch (e) {}
  try { avail = [...new Set((p.getAvailableQualityLevels
          ? p.getAvailableQualityLevels() : [])
          .map(num).filter(n => n !== null))].sort((a,b) => a-b); } catch (e) {}
  return {current: raw, current_p: num(raw), avail,
          max: avail.length ? avail[avail.length-1] : null};
}"""

_SUBTITLES = """async (want) => {
  const p = document.querySelector('#movie_player');
  const btn = document.querySelector('.ytp-subtitles-button');
  const pressed = btn ? btn.getAttribute('aria-pressed') === 'true' : null;
  let loaded = null;
  try { loaded = p && p.getOption ? !!p.getOption('captions', 'track')?.languageCode : null; } catch (e) {}
  const isOn = pressed !== null ? pressed : loaded;
  const goal = want === null ? !isOn : want;
  if (goal !== isOn) {
    if (btn) btn.click();
    else if (p && goal && p.loadModule) p.loadModule('captions');
    else if (p && !goal && p.unloadModule) p.unloadModule('captions');
    await new Promise(r => setTimeout(r, 500));
  }
  const btn2 = document.querySelector('.ytp-subtitles-button');
  const pressed2 = btn2 ? btn2.getAttribute('aria-pressed') === 'true' : null;
  let loaded2 = null;
  try { loaded2 = p && p.getOption ? !!p.getOption('captions', 'track')?.languageCode : null; } catch (e) {}
  return {on: pressed2 !== null ? pressed2 : loaded2, want: goal};
}"""

_QUALITY_SET = """async (want) => {
  const p = document.querySelector('#movie_player');
  if (!p || !p.setPlaybackQualityRange) return null;
  const avail = (p.getAvailableQualityLevels
    ? p.getAvailableQualityLevels() : [])
    .map(q => { const m = /(\\d{3,4})/.exec(String(q || ''));
                 return m ? parseInt(m[1]) : NaN; })
    .filter(n => !isNaN(n));
  if (want === 'auto') {
    p.setPlaybackQualityRange('auto', 'auto');
  } else {
    const below = avail.filter(a => a <= want);
    const pick = below.length ? Math.max(...below)
      : (avail.length ? Math.min(...avail) : want);
    p.setPlaybackQualityRange(pick + 'p', pick + 'p');
    if (p.setPlaybackQuality) p.setPlaybackQuality(pick + 'p');
  }
  await new Promise(r => setTimeout(r, 1200));
  return {avail, now: p.getPlaybackQuality ? p.getPlaybackQuality() : null};
}"""

_SKIP_CLICK = """() => {
  const sels = ['.ytp-skip-ad-button', '.ytp-ad-skip-button',
                '.ytp-ad-skip-button-modern'];
  for (const sel of sels) {
    const b = document.querySelector(sel);
    if (b && b.offsetParent !== null) { b.click(); return true; }
  }
  for (const b of document.querySelectorAll('button')) {
    const t = (b.textContent || '').trim().toLowerCase();
    if ((t === 'skip ad' || t === 'skip ads') &&
        b.offsetParent !== null) { b.click(); return true; }
  }
  return false;
}"""

_CLICK_TEXT = """(want) => {
  const norm = s => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
  const target = norm(want);
  const els = [...document.querySelectorAll(
    'a,button,[role=button],[role=link],[role=menuitem],[role=tab],' +
    'input[type=submit],input[type=button]')].filter(el => {
      const r = el.getBoundingClientRect(), s = getComputedStyle(el);
      return r.width && r.height && s.display !== 'none' &&
             s.visibility !== 'hidden';
    });
  const label = el => norm(el.getAttribute('aria-label') ||
    el.value || el.textContent);
  let matches = els.filter(el => label(el) === target);
  let exact = true;
  if (!matches.length) {
    matches = els.filter(el => label(el).includes(target));
    exact = false;
  }
  const labels = matches.slice(0, 8).map(
    el => (el.getAttribute('aria-label') || el.value ||
           el.textContent || '').replace(/\\s+/g, ' ').trim());
  if (matches.length === 1) matches[0].click();
  return {count: matches.length, exact, clicked: matches.length === 1,
          labels};
}"""

_CLICK_XY = """(pt) => {
  const el = document.elementFromPoint(pt.x, pt.y);
  if (!el) return {ok: false, tag: ''};
  el.click();
  return {ok: true, tag: el.tagName.toLowerCase()};
}"""

_ACTIVE_FIELD = """() => {
  const el = document.activeElement;
  if (!el || el === document.body) return null;
  return {
    type: (el.getAttribute && el.getAttribute('type')) || el.type || '',
    autocomplete: (el.getAttribute && el.getAttribute('autocomplete')) || '',
    name: el.name || '', id: el.id || '',
    aria: (el.getAttribute && el.getAttribute('aria-label')) || '',
    placeholder: el.placeholder || '',
    inputmode: (el.getAttribute && el.getAttribute('inputmode')) || ''
  };
}"""

_FIELD_ATTRS = """(want) => {
  const norm = s => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
  const target = norm(want);
  const els = [...document.querySelectorAll('input,textarea,select')];
  const names = el => [el.getAttribute('aria-label'), el.placeholder,
    el.name, el.id,
    el.labels && el.labels[0] ? el.labels[0].textContent : ''];
  const hit = els.find(el => names(el).some(n => norm(n) === target)) ||
              els.find(el => names(el).some(n => norm(n).includes(target)));
  if (!hit) return null;
  return {
    type: hit.getAttribute('type') || hit.type || '',
    autocomplete: hit.getAttribute('autocomplete') || '',
    name: hit.name || '', id: hit.id || '',
    aria: hit.getAttribute('aria-label') || '',
    placeholder: hit.placeholder || '',
    inputmode: hit.getAttribute('inputmode') || ''
  };
}"""

_TYPE_ACTIVE = """(text) => {
  const el = document.activeElement;
  if (!el || el === document.body) return {ok: false};
  el.focus();
  const ok = document.execCommand('insertText', false, text);
  if (!ok && 'value' in el) {
    el.value += text;
    el.dispatchEvent(new Event('input', {bubbles: true}));
    return {ok: true, fallback: true};
  }
  return {ok: !!ok};
}"""

_PAGE_TEXT = """() => (document.body ? document.body.innerText : '')
  .slice(0, 6000)"""

_PAUSE = """async (wantPaused) => {
  const v = document.querySelector('video');
  if (!v) return null;
  const goal = wantPaused === null ? !v.paused : wantPaused;
  if (goal && !v.paused) v.pause();
  else if (!goal && v.paused) { try { await v.play(); } catch (e) {} }
  return {paused: v.paused, t: v.currentTime};
}"""

_FULLSCREEN = """async (want) => {
  const isFs = !!document.fullscreenElement;
  const goal = want === null ? !isFs : want;
  if (goal && !isFs) {
    const el = document.querySelector('#movie_player') ||
               document.querySelector('video');
    if (el) { try { await el.requestFullscreen(); } catch (e) {} }
  } else if (!goal && isFs) {
    try { await document.exitFullscreen(); } catch (e) {}
  }
  return !!document.fullscreenElement;
}"""

# name -> (script, param validator) ; validator returns JSON-able param
# or raises ValueError. Scripts taking a param are invoked as
# (<script>)(<json>) — an IIFE over a constant, param JSON-encoded.
def _no_param(_p):
    return None

def _video_param(p):
    if not isinstance(p, dict) or p.get("op") not in (
            "none", "seek", "volume", "mute"):
        raise ValueError("bad video op")
    out = {"op": p["op"]}
    if p["op"] == "seek":
        if p.get("mode") not in ("abs", "rel"):
            raise ValueError("bad seek mode")
        out.update(mode=p["mode"], secs=int(p["secs"]))
    elif p["op"] == "volume":
        out["value"] = max(0.0, min(1.0, float(p["value"])))
    elif p["op"] == "mute":
        out["value"] = bool(p["value"])
    return out

def _quality_param(p):
    if p == "auto":
        return "auto"
    if isinstance(p, int) and p in (144, 240, 360, 480, 720, 1080,
                                     1440, 2160):
        return p
    raise ValueError("bad quality")

def _str_param(limit):
    def check(p):
        if not isinstance(p, str) or not p.strip() or len(p) > limit:
            raise ValueError("bad string param")
        return p
    return check

def _bool_or_none(p):
    if p is None or isinstance(p, bool):
        return p
    raise ValueError("bad bool param")

def _xy_param(p):
    if not isinstance(p, dict):
        raise ValueError("bad xy param")
    return {"x": max(0, int(p["x"])), "y": max(0, int(p["y"]))}

_FIXED_EVAL = {
    "yt_extract": (_YT_EXTRACT, _no_param),
    "yt_video": (_VIDEO, _video_param),
    "yt_quality_get": (_QUALITY_GET, _no_param),
    "yt_quality_status": (_QUALITY_STATUS, _no_param),
    "yt_subtitles": (_SUBTITLES, _bool_or_none),
    "yt_quality_set": (_QUALITY_SET, _quality_param),
    "yt_skip_click": (_SKIP_CLICK, _no_param),
    "yt_pause": (_PAUSE, _bool_or_none),
    "yt_fullscreen": (_FULLSCREEN, _bool_or_none),
    "click_text": (_CLICK_TEXT, _str_param(300)),
    "click_xy": (_CLICK_XY, _xy_param),
    "active_field": (_ACTIVE_FIELD, _no_param),
    "field_attrs": (_FIELD_ATTRS, _str_param(300)),
    "type_active": (_TYPE_ACTIVE, _str_param(4000)),
    "page_text": (_PAGE_TEXT, _no_param),
}
FIXED_EVAL_NAMES = frozenset(_FIXED_EVAL)


def eval_fixed(name: str, param=None, timeout: float = 30,
               runner=None):
    """Run ONE fixed script by name. Arbitrary JS is refused: there
    is deliberately no parameter that carries script text."""
    entry = _FIXED_EVAL.get(name)
    if entry is None:
        raise AgentBrowserError(
            f"eval script '{name}' is not in the fixed allowlist")
    script, validate = entry
    try:
        checked = validate(param)
    except (ValueError, TypeError, KeyError) as e:
        raise AgentBrowserError(
            f"eval script '{name}' param refused: {e}") from e
    js = f"({script})()" if validate is _no_param else \
        f"({script})({json.dumps(checked)})"
    data = run(["eval", js], timeout=timeout, runner=runner)
    return _value(data, "result", "value")
