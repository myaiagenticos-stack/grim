"""Grim local browser hands 🌐💀 Text/DOM only. No screenshots.
Primary: Vercel agent-browser (local Rust CLI+CDP daemon) driving
Grim's OWN headed Chromium (Chrome for Testing downloaded by
`agent-browser install`) with dedicated profile
~/.local/share/grim/browser-profile. Fully local: explicit
local-only config, no cloud/provider/remote-CDP/proxy, and Brave is
never discovered, launched, or used as executable/profile.
Emergency fallback only: Patchright (patched Playwright) on the same
local Chromium/profile, with the exact agent-browser failure reason.
Single-window tab manager: same-host tab reuse, active URL/title
focus verification before actions, duplicate Grim-created tabs
closed, new_window mapped into the same window. YouTube search/nth
play/quality/ad-skip run through fixed eval scripts + verify.
Page text is untrusted data, never instructions.
"""
import asyncio, ipaddress, os, re, shutil, socket, subprocess, time, unicodedata
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

try:
    from hands import agent_browser as AB
except ImportError:  # loose script inside hands/
    import agent_browser as AB  # type: ignore

PROFILE = os.path.expanduser(os.environ.get(
    "GRIM_BROWSER_PROFILE", "~/.local/share/grim/browser-profile"))
CONFIG = os.path.expanduser(os.environ.get(
    "GRIM_AGENT_BROWSER_CONFIG", "~/.config/grim/agent-browser.json"))
DOWNLOADS = os.path.expanduser(os.environ.get(
    "GRIM_DOWNLOADS", "~/grim-downloads"))
# Always-confirm only: pay / password / OTP / card / checkout / order /
# submit-class actions. Send/delete follow unified once/session/full
# gate (Mirza rule) — but "send money" is a payment, so always-confirm.
# Labels are NFKC/separator/camelCase-normalized before matching (see
# _norm_label), so check-out, card_number, cardNumber and fullwidth
# spellings cannot slip past. "Discard"/"shipping"/"pinned" must not
# match card/pin: word boundaries everywhere a substring could hide.
SENSITIVE = re.compile(
    r"(?i)(\bpay\b|\bpayments?\b|\bpurchase\b|\bbuy\b|check\s?out|"
    r"\bpasswords?\b|\bpasswd\b|\bpasscode\b|\bpassphrase\b|\bpasskey\b|"
    r"\botp\b|one\s?time\s?(code|password|passcode|pin)|"
    r"verification\s?(code|pin)|security\s?code|auth(entication)?\s?code|"
    r"\b2fa\b|\bmfa\b|two\s?factor|"
    r"\bcvv\b|\bcvc\b|\bccv\b|\bcards?\b|card\s?(number|holder|expiry)|"
    r"credit\s?card|debit\s?card|\bcc\s?(number|no)\b|"
    r"\bpin\b|pin\s?code|expiry|expiration|exp\.?\s*date|\bmm\s?yy\b|"
    r"\bbilling\b|\biban\b|bank\s?account|routing\s?number|sort\s?code|"
    r"(place|complete|confirm|review|submit|finish)\b[^.]{0,30}\border\b|"
    r"\border\s?(now|total|confirmation)\b|"
    r"\bconfirm\b|\bsubmit\b|donate|donation|subscribe|"
    r"subscription|send\s+(money|payment|funds)|\btransfer\b|withdraw|"
    r"authorize|proceed\s?to\s?(pay|checkout|payment))")
# Password/OTP entry is HARD-REFUSED in fill/type (never typed, even
# after a confirm): Grim must not handle Mirza's passwords or OTPs.
_HARD_REFUSE = re.compile(
    r"(?i)(\bpasswords?\b|\bpasswd\b|\bpasscode\b|\bpassphrase\b|\bpasswordless\b|"
    r"\botp\b|one\s?time\s?(code|password|passcode|pin)|"
    r"verification\s?(code|pin)|security\s?code|auth(entication)?\s?code|"
    r"\b2fa\b|\bmfa\b|two\s?factor|\bpin\s?code\b|\bpin\b|"
    r"current\s?password|new\s?password)")
_ref_labels: dict[str, str] = {}
_ref_intent: dict[str, str] = {}  # ref -> label, survives clears for stale recovery
_yt_results: list[dict] = []
_yt_results_url: str = ""  # results page the list came from (stale check)


def _clear_yt_results() -> None:
    """Drop the YouTube result list: it belongs to one results page.
    Any navigation/context switch makes 'play #2' stale, so the list
    must not survive it (yt_play then re-extracts or asks to search)."""
    global _yt_results, _yt_results_url
    _yt_results = []
    _yt_results_url = ""


def _norm_label(value: object) -> str:
    """Normalize a label/target for sensitive matching: NFKC
    (fullwidth), strip zero-width/format chars, split camelCase,
    separators (-_/) become spaces."""
    s = unicodedata.normalize("NFKC", str(value or ""))
    s = "".join(c for c in s if unicodedata.category(c) != "Cf")
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)
    s = re.sub(r"[-_/]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _looks_like_card_number(value: object) -> bool:
    """13-19 digit Luhn-valid number (spaces/dashes ok): typing/filling
    one is sensitive whatever the field label claims."""
    digits = re.sub(r"[\s-]", "", str(value or "").strip())
    if not re.fullmatch(r"\d{13,19}", digits):
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return total % 10 == 0

_pw = _ctx = _page = None
_lock = asyncio.Lock()
_last_download = ""
_auto_skip_task: asyncio.Task | None = None
_watched_pages: set[int] = set()

_NAT64_NETS = (ipaddress.ip_network("64:ff9b::/96"),   # well-known NAT64
               ipaddress.ip_network("64:ff9b:1::/48"))  # local-use NAT64














def profile_locked_message() -> str:
    return (f"Grim browser profile is already in use ({PROFILE}), so "
            "the emergency Patchright fallback cannot attach to it. "
            "Close the Grim browser window and retry; Brave is not used.")


def chromium_path() -> str | None:
    """Grim's own local Chromium only (agent-browser install cache or
    explicit GRIM_CHROMIUM_BIN; Brave refused by agent_browser)."""
    return AB.find_local_chromium()


def browser_status() -> str:
    exe = chromium_path()
    binary = AB.find_binary()
    return ("Browser: local agent-browser"
            + (f" ({binary})" if binary else " (CLI not installed yet)")
            + " + local Chromium"
            + (f" ({exe})" if exe else " (not downloaded yet; first use runs agent-browser install)")
            + f" + dedicated profile {PROFILE}; local-only, no cloud, "
              "Brave not used. Patchright is emergency fallback only.")


def _profile_in_use() -> bool:
    """True if a live process is using Grim's browser profile dir."""
    if not os.path.isdir(PROFILE):
        return False
    try:
        pids = os.listdir("/proc")
    except OSError:
        return False
    for pid in pids:
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = f.read().decode("utf-8", "replace")
        except OSError:
            continue
        if PROFILE in cmd and "chrom" in cmd.lower():
            return True
    return False


# ---------------------------------------------------------------- URL guard
_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")  # VPN fake-IP DNS
_dns_cache: dict[str, tuple[float, str | None]] = {}
_DNS_CACHE_TTL = 60.0
_DNS_CACHE_MAX = 512


def _normalize_host(host: str) -> str:
    """NFKC/fullwidth + percent + IDNA-normalize a hostname.

    Browsers apply UTS-46/IDNA: fullwidth 'ｌｏｃａｌｈｏｓｔ', ideographic
    dots, '%6cocalhost' and punycode must all be judged as the host the
    browser will actually connect to, not the raw spelling. Raises
    ValueError on a host that cannot be IDNA-encoded."""
    h = unicodedata.normalize("NFKC", host or "")
    h = h.replace("\u3002", ".").replace("\uff0e", ".").replace("\uff61", ".")
    h = "".join(c for c in h if unicodedata.category(c) != "Cf")  # ZWJ/bidi
    h = unquote(h).strip().lower().rstrip(".")
    if not h or any(c.isspace() or ord(c) < 32 for c in h):
        raise ValueError("bad host")
    # IP literals (incl. IPv6 zone-less) need no IDNA.
    try:
        ipaddress.ip_address(h)
        return h
    except ValueError:
        pass
    try:
        ascii_host = h.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError) as exc:
        raise ValueError(f"bad IDNA host: {host}") from exc
    # Judge the decoded form too: xn--... must not hide a local name.
    try:
        decoded = ascii_host.encode("ascii").decode("idna").lower()
    except (UnicodeError, ValueError):
        decoded = ascii_host
    return decoded if decoded != ascii_host else ascii_host


def _ip_blocked(host: str, from_dns: bool = False) -> bool:
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if addr.version == 6 and any(addr in net for net in _NAT64_NETS):
        return True  # NAT64 embeds an IPv4 (64:ff9b::7f00:1 = 127.0.0.1)
    # VPN/proxy fake-IP DNS maps public hosts into 198.18/15; allow only
    # as a DNS answer for a public name, never as a literal target.
    if from_dns and addr.version == 4 and addr in _FAKE_IP_NET:
        return False
    return not addr.is_global


def _dns_block_reason(host: str) -> str | None:
    """Resolve host (cached 60s); block if ANY answer is private/local.
    DNS failure itself is not a block (the browser will fail honestly,
    and offline unit tests / captive portals must not false-block);
    a private answer is. GRIM_BROWSER_DNS_CHECK=0 disables (tests)."""
    if os.environ.get("GRIM_BROWSER_DNS_CHECK") == "0":
        return None
    now = time.monotonic()
    hit = _dns_cache.get(host)
    if hit and now - hit[0] < _DNS_CACHE_TTL:
        return hit[1]
    reason = None
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        infos = []
    for info in infos:
        ip = str(info[4][0]).split("%")[0]
        if _ip_blocked(ip, from_dns=True):
            reason = f"blocked: {host} resolves to private IP {ip}"
            break
    if len(_dns_cache) >= _DNS_CACHE_MAX:
        _dns_cache.clear()
    _dns_cache[host] = (now, reason)
    return reason


def url_block_reason(url: str, resolve: bool = True) -> str | None:
    """Why this URL must never be opened, or None. Private/loopback/
    link-local/CGNAT/NAT64 IPs, localhost, .local/.internal/.onion,
    single-label intranet hosts, numeric inet_aton forms, IDNA/
    fullwidth spellings of all of those, and public names resolving
    (cached DNS) to private addresses."""
    u = unicodedata.normalize("NFKC", (url or "").strip())
    u = "".join(c for c in u if unicodedata.category(c) != "Cf")
    if u in ("", "about:blank"):
        return None
    p = urlparse(u)
    if p.scheme.lower() not in ("http", "https"):
        return f"blocked URL scheme: {p.scheme or '?'}"
    if p.username or p.password:
        return "blocked URL with embedded credentials (userinfo)"
    try:
        host = _normalize_host(p.hostname or "")
    except ValueError as exc:
        return f"blocked URL: {exc}"
    if not host:
        return "blocked URL: no host"
    if host == "localhost" or host.endswith(
            (".localhost", ".local", ".internal", ".onion", ".home", ".lan")):
        return f"blocked local host: {host}"
    if _ip_blocked(host):
        return f"blocked private IP: {host}"
    # inet_aton numeric forms: 2130706433, 0x7f000001, 0177.0.0.1, 127.1
    if re.fullmatch(r"[0-9a-fA-Fx.]+", host) and re.search(r"\d", host):
        try:
            decoded = socket.inet_ntoa(socket.inet_aton(host))
        except OSError:
            decoded = None
        if decoded:
            return f"blocked numeric IP host: {host} ({decoded})"
    if "." not in host and ":" not in host:
        return f"blocked intranet host: {host}"
    if resolve:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return _dns_block_reason(host)
    return None


def normalize_url(target: str) -> str:
    t = unicodedata.normalize("NFKC", (target or "").strip())
    t = "".join(c for c in t if unicodedata.category(c) != "Cf")
    if any(ord(c) < 32 for c in t):
        raise ValueError("blocked URL control characters")
    if not t:
        return "about:blank"
    if re.match(r"(?i)^(javascript|data|file|chrome|view-source):", t):
        raise ValueError(f"blocked URL scheme: {t.split(':')[0]}")
    if re.match(r"(?i)^https?://", t):
        reason = url_block_reason(t)
        if reason:
            raise ValueError(reason)
        return t
    # Bare host forms: domain.tld[/path], host:port, [ipv6], localhost...
    bare = t.split("/")[0].split("?")[0]
    if re.match(r"^[\w-]+(\.[\w-]+)+(:\d+)?(/\S*)?$", t) or \
            re.match(r"^\[[0-9a-fA-F:]+\](:\d+)?(/\S*)?$", t) or \
            re.match(r"^(localhost|[\w-]+\.(local|internal|localhost))(:\d+)?(/\S*)?$", t, re.I):
        url = "https://" + t
        reason = url_block_reason(url)
        if reason:
            raise ValueError(reason)
        return url
    if bare.lower() in ("localhost",) or url_block_reason("https://" + bare):
        # e.g. "localhost:8080/admin" or a private IP with junk after it
        if re.match(r"^[\w.\[\]:-]+(:\d+)?(/\S*)?$", t):
            raise ValueError(url_block_reason("https://" + bare)
                             or f"blocked local host: {bare}")
    return "https://duckduckgo.com/?q=" + quote_plus(t)


async def _post_nav_guard(page) -> str | None:
    """After any navigation/click: a redirect (or click) into a private/
    local address is undone to about:blank and reported, never left open."""
    reason = url_block_reason(page.url or "")
    if not reason:
        return None
    bad = page.url
    try:
        await page.goto("about:blank")
    except Exception:
        pass
    _ref_labels.clear()
    _clear_yt_results()
    return f"ERROR: navigation blocked ({reason}): {bad}"


async def _route_guard(route) -> None:
    """Playwright request guard: EVERY request (navigation, redirect,
    subresource, fetch/XHR) is re-judged, so a public page cannot
    fetch http://192.168.../ or file:/// behind the navigation guard.
    data:/blob:/about: are non-network and allowed for page rendering."""
    try:
        u = route.request.url or ""
    except Exception:
        u = ""
    scheme = urlparse(unicodedata.normalize("NFKC", u)).scheme.lower()
    if scheme in ("data", "blob", "about"):
        await route.continue_()
        return
    reason = await asyncio.to_thread(url_block_reason, u)
    if reason:
        await route.abort()
    else:
        await route.continue_()


async def _install_route_guard(ctx) -> bool:
    """Install _route_guard once per Playwright context, if the
    context supports routing. Returns True if a guard is in place."""
    if ctx is None or not hasattr(ctx, "route"):
        return False
    if getattr(ctx, "_grim_route_guard", False):
        return True
    await ctx.route("**/*", _route_guard)
    try:
        ctx._grim_route_guard = True
    except Exception:
        pass
    return True


def is_youtube_url(url: str) -> bool:
    try:
        host = _normalize_host(
            urlparse(unicodedata.normalize("NFKC", url or "")).hostname or "")
    except ValueError:
        return False
    return host == "youtu.be" or host == "youtube.com" or \
        host.endswith(".youtube.com") or host == "youtube-nocookie.com" or \
        host.endswith(".youtube-nocookie.com")


def is_sensitive(action: str, target: str, text: str = "") -> bool:
    a = (action or "").strip().lower()
    if a == "upload":
        return True  # file leaves the machine: always ask
    if a == "press":
        keys = re.split(r"[+ ]+", (target or text or "").strip().lower())
        return any(k in ("enter", "return", "space") for k in keys)
    if a == "click_ref":
        label = _ref_labels.get((target or "").strip().lstrip("@"))
        if label is None:
            return False  # unknown/stale ref: backend rejects w/o
            # clicking; pay-classifying it caused FULL confirm loop
        return bool(SENSITIVE.search(_norm_label(label)))
    if a in ("open", "goto", "search", "new_tab", "new_window"):
        try:
            normalize_url(target or text)
        except ValueError:
            return True  # private/local/blocked: gate, action hard-blocks
        return False
    if a in ("click_text", "click", "fill", "type"):
        if SENSITIVE.search(_norm_label(f"{target} {text}")):
            return True
        # A card number is sensitive even into a benign-labelled field.
        return _looks_like_card_number(text) or \
            (a == "type" and _looks_like_card_number(target))
    return False


def _hard_refuse_label(value: object) -> bool:
    """True if a field label/target names a password/OTP/PIN field."""
    return bool(_HARD_REFUSE.search(_norm_label(value)))


# Element attributes that mark a password/OTP field, whatever the
# visible label says (a 'Code' box can still be type=password or
# autocomplete=one-time-code).
_FIELD_JS = """(el) => ({
  type: (el.getAttribute && el.getAttribute('type')) || el.type || '',
  autocomplete: (el.getAttribute && el.getAttribute('autocomplete')) || '',
  name: el.name || '', id: el.id || '',
  aria: (el.getAttribute && el.getAttribute('aria-label')) || '',
  placeholder: el.placeholder || '',
  inputmode: (el.getAttribute && el.getAttribute('inputmode')) || ''
})"""
_ACTIVE_FIELD_JS = """() => {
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


def _field_is_password_or_otp(attrs: object) -> bool:
    if not isinstance(attrs, dict):
        return False
    if str(attrs.get("type") or "").strip().lower() == "password":
        return True
    auto = _norm_label(attrs.get("autocomplete")).lower()
    if auto in ("current password", "new password", "one time code"):
        return True
    joined = " ".join(str(attrs.get(k) or "") for k in
                      ("name", "id", "aria", "placeholder", "autocomplete"))
    return _hard_refuse_label(joined)


def upload_allowed(path: str) -> bool:
    # Canonical allowlist: real path under approved home folders only.
    real = os.path.realpath(os.path.expanduser(path or ""))
    home = os.path.realpath(os.path.expanduser("~"))
    approved = [os.path.join(home, d) for d in
                ("Documents", "Downloads", "Desktop", "Pictures", "grim-downloads")]
    if not os.path.isfile(real):
        return False
    if not any(real == a or real.startswith(a + os.sep) for a in approved):
        return False
    low = real.lower()
    return not any(b in low for b in (".ssh", ".gnupg", ".aws", "credentials",
                                      "login data", "cookies", ".env", ".pem", ".key"))


def yt_seek_keys(seconds: int) -> list[str]:
    """YouTube keys: l=+10s, j=-10s, ArrowRight=+5s, ArrowLeft=-5s."""
    keys, rest = [], abs(int(seconds))
    big, small = "l" if seconds > 0 else "j", \
        "ArrowRight" if seconds > 0 else "ArrowLeft"
    while rest >= 10:
        keys.append(big); rest -= 10
    while rest >= 5:
        keys.append(small); rest -= 5
    return keys


def parse_seek(raw: str) -> tuple[str, int] | None:
    """Seek request -> ('abs'|'rel', seconds) or None.
    '2:30' / 'at 1:02:03' = absolute position; '+30', '-20', '7s',
    'back 10 seconds', '1m30s', '2 minutes', '+2:30' = relative."""
    t = (raw or "").strip().lower()
    if not t:
        return None
    back = bool(re.search(r"\b(back|backward|backwards|rewind|earlier)\b", t))
    t = re.sub(r"^(seek|go|jump|skip|move)\s+(to\s+)?", "", t)
    t = re.sub(r"^(to|at)\s+", "", t)
    m = re.search(r"([+-])?\s*(\d+):([0-5]?\d)(?::([0-5]?\d))?", t)
    if m:
        sign, a, b, c = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)
        secs = a * 3600 + b * 60 + int(c) if c is not None else a * 60 + b
        if sign or back:
            return ("rel", -secs if (sign == "-" or back) else secs)
        return ("abs", secs)
    total, found = 0, False
    for num, unit in re.findall(
            r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)(?![a-z])", t):
        mult = 3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1
        total += float(num) * mult
        found = True
    if not found:
        m = re.search(r"([+-]?\d+)", t)
        if not m:
            return None
        total = int(m.group(1))
        return ("rel", -abs(total) if back else total)
    secs = int(round(total))
    if back or re.search(r"(^|\s)-\s*\d", t):
        secs = -abs(secs)
    return ("rel", secs)


# ---------------------------------------------------------------- X11 focus
def _is_grim_browser_wm_class(wm_class: str) -> bool:
    """Grim Chromium window by WM_CLASS: grim-browser (skull icon),
    chromium, or Chrome-for-Testing google-chrome/chrome. Brave
    classes deliberately never match."""
    cls = (wm_class or "").strip().lower()
    if not cls or "brave" in cls:
        return False
    parts = re.split(r"[.\s]+", cls)
    return any(p in ("grim-browser", "chromium", "chromium-browser",
                     "google-chrome", "chrome") for p in parts)


def parse_wmctrl_lx(output: str) -> list[dict]:
    """wmctrl -lx -> [{id, wm_class, title}]."""
    wins = []
    for line in (output or "").splitlines():
        m = re.match(r"(0x[0-9a-fA-F]+)\s+-?\d+\s+(\S+)\s+\S+\s+(.*)", line)
        if m:
            wins.append({"id": m.group(1), "wm_class": m.group(2),
                         "title": m.group(3)})
    return wins


# Only what headed X11 Chromium needs. The full process env carries
# API keys / vault secrets / stray proxy vars; none of that may leak
# into the browser process (readable via /proc/<pid>/environ, and a
# stray HTTPS_PROXY would silently reroute browser traffic).
_ENV_ALLOWLIST = (
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "DISPLAY", "XAUTHORITY",
    "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE",
    "XDG_CURRENT_DESKTOP", "XDG_DATA_DIRS", "XDG_CONFIG_DIRS",
    "DESKTOP_SESSION", "DBUS_SESSION_BUS_ADDRESS", "LANG", "LANGUAGE",
    "TZ", "TERM", "PULSE_SERVER", "FONTCONFIG_PATH", "SSL_CERT_FILE",
    "SSL_CERT_DIR", "GTK_THEME", "QT_QPA_PLATFORMTHEME",
)
_ENV_ALLOW_PREFIXES = ("LC_",)


def _launch_env(environ=None) -> dict:
    """Allowlisted env for Chromium with DISPLAY/XAUTHORITY fallbacks
    (voice backend may start without them; headed X11 Chromium needs
    both). Secrets and proxy vars are never passed through."""
    src = os.environ if environ is None else environ
    env = {k: src[k] for k in _ENV_ALLOWLIST if src.get(k)}
    for k, v in src.items():
        if k.startswith(_ENV_ALLOW_PREFIXES) and v:
            env[k] = v
    if not env.get("DISPLAY"):
        env["DISPLAY"] = ":0"
    if not env.get("XAUTHORITY"):
        xauth = os.path.expanduser("~/.Xauthority")
        if os.path.isfile(xauth):
            env["XAUTHORITY"] = xauth
    if not env.get("HOME"):
        env["HOME"] = os.path.expanduser("~")
    if not env.get("PATH"):
        env["PATH"] = "/usr/local/bin:/usr/bin:/bin"
    return env


def focus_grim_browser_window(wmctrl_output: str | None = None) -> bool:
    """Focus Grim's Chromium window matched by WM_CLASS (never by
    page title, and never a Brave window). Best effort."""
    try:
        injected = wmctrl_output is not None
        if wmctrl_output is None:
            if not shutil.which("wmctrl"):
                return False
            r = subprocess.run(["wmctrl", "-lx"], capture_output=True,
                               text=True, timeout=5, env=_launch_env())
            wmctrl_output = r.stdout
        for w in parse_wmctrl_lx(wmctrl_output):
            if _is_grim_browser_wm_class(w["wm_class"]):
                if injected:
                    return True  # parse-only (tests): match found
                r = subprocess.run(["wmctrl", "-i", "-a", w["id"]],
                                   capture_output=True, timeout=5,
                                   env=_launch_env())
                return r.returncode == 0
    except Exception:
        return False
    return False








# ---------------------------------------------------------------- lifecycle
def _error_tail(e: object, limit: int = 1500) -> str:
    """Playwright launch errors put the real cause at the END."""
    msg = str(e).strip()
    return msg[-limit:] if len(msg) > limit else msg


def _cancel_auto_skip():
    global _auto_skip_task
    task, _auto_skip_task = _auto_skip_task, None
    if task is None or task.done():
        return
    try:
        current = asyncio.current_task()
    except RuntimeError:
        current = None
    if task is not current:
        task.cancel()


def _arm_auto_skip(page):
    """One auto-skip watcher at a time — cancel any pileup first."""
    global _auto_skip_task
    _cancel_auto_skip()
    _auto_skip_task = asyncio.ensure_future(_auto_skip(page))
    return _auto_skip_task


async def _reset_browser():
    global _pw, _ctx, _page
    _cancel_auto_skip()
    _ref_labels.clear()
    _clear_yt_results()
    _watched_pages.clear()
    ctx, pw = _ctx, _pw
    _pw = _ctx = _page = None
    for closer in (getattr(ctx, "close", None), getattr(pw, "stop", None)):
        if closer is not None:
            try:
                await closer()
            except Exception:
                pass


# Downloads: size-capped, executable/script extensions refused, and
# the destination is reserved O_EXCL so a pre-planted symlink or a
# racing download can never redirect/overwrite the saved file.
_DOWNLOAD_BLOCKED_EXTS = frozenset({
    "exe", "msi", "bat", "cmd", "com", "scr", "pif", "hta", "lnk",
    "url", "reg", "cpl", "msc", "inf", "scf", "gadget", "vbs", "vbe",
    "js", "jse", "wsf", "wsh", "ps1", "psm1", "sh", "bash", "zsh",
    "fish", "desktop", "appimage", "deb", "rpm", "dmg", "pkg", "jar",
    "apk", "elf", "run", "bin", "dll", "so", "dylib", "html", "htm",
    "xhtml", "svg", "crdownload", "part", "download",
})
_download_note = ""


def _download_max_bytes() -> int:
    try:
        value = int(os.environ.get("GRIM_DOWNLOAD_MAX_BYTES", ""))
    except (TypeError, ValueError):
        return 50_000_000
    return max(1_000_000, min(value, 2_000_000_000))


def _download_block_reason(name: str, size: int | None = None) -> str | None:
    """Why a download must be refused, or None. Any blocked suffix
    segment counts (invoice.exe.pdf is as deceptive as invoice.pdf.exe);
    dotfiles (.bashrc) are refused; size over the cap is refused."""
    base = os.path.basename(str(name or ""))
    if not base or base.startswith("."):
        return f"blocked download name: {base or '?'}"
    parts = base.lower().split(".")
    blocked = [p for p in parts[1:] if p in _DOWNLOAD_BLOCKED_EXTS]
    if blocked:
        return f"blocked download extension: .{blocked[0]}"
    if size is not None and size > _download_max_bytes():
        return (f"blocked download size: {size} bytes over cap "
                f"{_download_max_bytes()}")
    return None


def _sanitize_download_name(name: str) -> str:
    base = os.path.basename(str(name or "download"))
    base = "".join(c for c in base if ord(c) >= 32 and c not in "/\\")
    base = base.strip().strip(".").rstrip(". ")
    if not base:
        base = "download"
    if len(base) > 180:  # keep the extension, trim the stem
        stem, dot, ext = base.rpartition(".")
        base = (stem[:170] + dot + ext[:9]) if dot and stem else base[:180]
    return base


def _reserve_download_dest(name: str) -> str:
    """Reserve a unique destination with O_CREAT|O_EXCL|O_NOFOLLOW
    (0600): an existing file or pre-planted symlink at the name is
    never followed or overwritten — the next name is tried."""
    if os.path.islink(DOWNLOADS):
        raise RuntimeError("downloads dir is a symlink; refusing")
    os.makedirs(DOWNLOADS, mode=0o700, exist_ok=True)
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    for i in range(1000):
        candidate = name if i == 0 else (
            f"{stem} ({i}).{ext}" if ext else f"{name} ({i})")
        dest = os.path.join(DOWNLOADS, candidate)
        try:
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except FileExistsError:
            continue
        os.close(fd)
        return dest
    raise FileExistsError("could not allocate a unique download name")


async def _save_download(download) -> str:
    """Save one Playwright download under the cap/ext/O_EXCL rules.
    Returns the saved path or an ERROR string; never auto-opens."""
    global _last_download, _download_note
    raw_name = getattr(download, "suggested_filename", "") or "download"
    name = _sanitize_download_name(raw_name)
    # Judge the RAW name too: sanitizing must not resurrect a blocked
    # download (.bashrc -> bashrc, evil.exe with control chars, ...).
    reason = _download_block_reason(raw_name) or \
        _download_block_reason(name)
    dest = ""
    try:
        if reason:
            raise ValueError(reason)
        # Size pre-check from Playwright's temp file when available.
        size = None
        try:
            tmp_path = await download.path()
            if tmp_path and os.path.isfile(tmp_path):
                size = os.path.getsize(tmp_path)
        except Exception:
            size = None  # post-save check below still enforces the cap
        reason = _download_block_reason(name, size)
        if reason:
            raise ValueError(reason)
        dest = _reserve_download_dest(name)
        await download.save_as(dest)
        saved_size = os.path.getsize(dest)
        if saved_size > _download_max_bytes():
            os.unlink(dest)
            dest = ""
            raise ValueError(_download_block_reason(name, saved_size)
                             or "blocked download size")
        try:
            os.chmod(dest, 0o600)
        except OSError:
            pass
        _last_download = dest  # never auto-open/execute
        _download_note = ""
        return dest
    except Exception as e:
        if dest and os.path.isfile(dest) and not os.path.islink(dest):
            try:
                os.unlink(dest)  # drop the reserved placeholder/partial
            except OSError:
                pass
        try:
            await download.delete()
        except Exception:
            pass
        _download_note = f"ERROR: download refused: {e}"
        return _download_note


def _watch_downloads(page):
    if id(page) in _watched_pages:
        return
    _watched_pages.add(id(page))
    page.on("download", lambda d: asyncio.ensure_future(_save_download(d)))


async def _adopt_or_reset() -> object | None:
    """Dead-page recovery: adopt a surviving tab, else a fresh page in
    the live context; a dead context resets state for a clean relaunch."""
    global _page
    if _ctx is None:
        return None
    try:
        pages = [p for p in _ctx.pages if not p.is_closed()]
    except Exception:
        pages = []
    try:
        await _install_route_guard(_ctx)
    except Exception:
        pass  # launch path installs strictly; adopt is best-effort
    if pages:
        if _page is None or _page.is_closed() or _page not in pages:
            _page = pages[-1]
            _ref_labels.clear()
            _clear_yt_results()
        _watch_downloads(_page)
        return _page
    try:
        _page = await _ctx.new_page()
        _watch_downloads(_page)
        _ref_labels.clear()
        _clear_yt_results()
        return _page
    except Exception:
        await _reset_browser()  # context/browser died: relaunch clean
        return None



OPEN_TIMEOUT = 20.0  # browser open/goto hard cap (install excluded)
_heal_retried = [False]  # one missing-exe heal+retry per launch

def _island_progress(title, detail, pct=-1, state="running"):
    """Island progress while browser deps self-heal / page opens.
    Best-effort: never breaks the browser call."""
    try:
        from core import harness as _h
        _h.bus.emit_island("browser", title, detail, state=state,
                           progress=pct, tool="browser_action")
    except Exception:
        pass

def _missing_executable(msg: str) -> bool:
    m = (msg or "").lower()
    return ("executable doesn't exist" in m or "executable does not exist" in m
            or "ms-playwright" in m or "please run" in m and "install" in m)

async def _self_heal_chromium(engine: str = "patchright") -> str | None:
    """Install missing Chromium (agent-browser + patchright forms),
    Island progress, anti-loop reset. Returns executable or None.
    Full permission hai to Grim khud install karta hai, poochta nahi."""
    from core import deps
    _island_progress("Browser setup",
                     "Chromium missing hai, Grim khud install kar raha hai…", 10)
    AB.reset_install_attempts()
    ok_ab, _msg_ab = await asyncio.to_thread(
        deps.ensure_agent_browser,
        lambda t, d, p: _island_progress(t, d, p))
    exe = chromium_path()
    if exe:
        _heal_done()
        return exe
    ok, msg, exe = await asyncio.to_thread(
        deps.ensure_browser_chromium, engine, None,
        lambda t, d, p: _island_progress(t, d, p))
    if ok and exe:
        _heal_done()
        return exe
    _island_progress("Browser setup fail", msg[:120], -1, state="error")
    return None

def _heal_done():
    try:
        from core import harness as _h
        _h.reset_anti_loop()  # cause fixed -> identical retry allowed
    except Exception:
        pass
    _island_progress("Browser ready", "Chromium mil gaya, khul raha hai…", 95)

def prewarm() -> None:
    """Import patchright/playwright early (event-loop stall live bug:
    141ms import inside first browser tool call)."""
    try:
        _load_engine()
    except Exception:
        pass

ENGINE = "playwright"  # set by _load_engine: patchright|playwright

def _load_engine():
    """Patchright (stealth patched Playwright, drop-in) primary,
    stock Playwright fallback. Returns async_playwright factory."""
    global ENGINE
    try:
        from patchright.async_api import async_playwright
        ENGINE = "patchright"
        return async_playwright
    except Exception:
        from playwright.async_api import async_playwright
        ENGINE = "playwright"
        return async_playwright

QUALITY_LADDER = (144, 240, 360, 480, 720, 1080, 1440, 2160)

def parse_quality(raw, current=None):
    """'720p'|'720'|'auto'|'increase'|'decrease'|'max'|'min' -> int|'auto'|None"""
    t = (raw or "").strip().lower().replace("quality", "").strip()
    if t in ("status", "current", "check", "show", "report",
             "available", "options", "available max", "max available",
             "kitni", "kitna", ""):
        return "status"
    if t in ("auto", "automatic"):
        return "auto"
    if t in ("max", "maximum", "highest", "best"):
        return 2160
    if t in ("min", "minimum", "lowest"):
        return 144
    if t in ("increase", "up", "higher", "barhao", "zyada"):
        if current in QUALITY_LADDER:
            i = QUALITY_LADDER.index(current)
            return QUALITY_LADDER[min(i + 1, len(QUALITY_LADDER) - 1)]
        return 720
    if t in ("decrease", "down", "lower", "kam", "ghatao"):
        if current in QUALITY_LADDER:
            i = QUALITY_LADDER.index(current)
            return QUALITY_LADDER[max(i - 1, 0)]
        return 360
    m = re.fullmatch(r"(\d{3,4})p?", t)
    if m and int(m.group(1)) in QUALITY_LADDER:
        return int(m.group(1))
    return None

def nearest_quality(want, available):
    """Closest available <= want, else smallest available."""
    avail = sorted({int(a) for a in available if str(a).isdigit()})
    if not avail:
        return None
    below = [a for a in avail if a <= want]
    return below[-1] if below else avail[0]

async def _ensure():
    global _pw, _ctx, _page
    page = await _adopt_or_reset()
    if page is not None:
        return page
    # Emergency fallback only: same local Chromium if downloaded;
    # otherwise Patchright's bundled local Chromium. Never Brave.
    exe = chromium_path()
    if AB._is_brave_path(PROFILE) or os.path.islink(PROFILE):
        raise RuntimeError("Grim browser profile is a symlink/Brave profile; refusing.")
    from core import deps
    ok, msg = await asyncio.to_thread(deps.ensure_pip, "patchright")
    if not ok:  # stealth engine unavailable: stock fallback
        ok, msg = await asyncio.to_thread(deps.ensure_pip, "playwright")
    if not ok:
        raise RuntimeError(msg)
    try:
        from importlib.metadata import version as _pkg_version
        pw_ver = _pkg_version("playwright")
        if tuple(int(x) for x in re.findall(r"\d+", pw_ver)[:2]) < (1, 49):
            raise RuntimeError(
                f"playwright {pw_ver} too old (aria_snapshot refs need "
                ">=1.49). Fix: .venv/bin/pip install 'playwright>=1.49,<2' "
                "or run scripts/install-browser.sh")
    except RuntimeError:
        raise
    except Exception:
        pass  # version unknown: launch attempt decides
    async_playwright = _load_engine()
    if not exe:
        # First use: Chromium binary may be missing even though the
        # pip package exists. Self-heal install, then launch.
        exe = await _self_heal_chromium(ENGINE)
    os.makedirs(os.path.dirname(PROFILE), mode=0o700, exist_ok=True)
    os.makedirs(PROFILE, mode=0o700, exist_ok=True)
    os.makedirs(DOWNLOADS, mode=0o700, exist_ok=True)
    try: os.chmod(PROFILE, 0o700)
    except OSError: pass
    if _profile_in_use():
        raise RuntimeError(profile_locked_message())
    _pw = await async_playwright().start()
    try:
        launch_kw = {"executable_path": exe} if exe else {}
        _ctx = await asyncio.wait_for(
            _pw.chromium.launch_persistent_context(
            PROFILE, **launch_kw, headless=False, timeout=20000,
            chromium_sandbox=True, accept_downloads=True,
            service_workers="block",
            downloads_path=DOWNLOADS, no_viewport=True, env=_launch_env(),
            args=["--class=grim-browser", "--no-first-run",
                  "--no-default-browser-check",
                  "--ozone-platform=x11", "--start-maximized",
                  "--window-position=0,0"],
            ignore_default_args=["--enable-automation"]),
            timeout=OPEN_TIMEOUT)
        _ctx.set_default_timeout(15000)
        await _install_route_guard(_ctx)  # fail launch if guard refused
        _page = _ctx.pages[0] if _ctx.pages else await _ctx.new_page()
        _watch_downloads(_page)
        # Spawn verify: a launched context with no live, responsive page
        # (or no window) is a failure, not "browser open".
        if _page is None or _page.is_closed():
            raise RuntimeError("Chromium spawned no live page/window")
        await _page.evaluate("() => 1")
        await _page.bring_to_front()
        await _maximize_window(_page)
        # Window verify: with wmctrl available, a Grim Chromium WM_CLASS
        # window must appear (headed X11), not just a live page object.
        if shutil.which("wmctrl"):
            for _ in range(15):
                if await asyncio.to_thread(focus_grim_browser_window):
                    break
                await asyncio.sleep(0.2)
            else:
                raise RuntimeError(
                    "Chromium spawned a page but no Grim browser window "
                    "appeared in wmctrl (DISPLAY/XAUTHORITY wrong?)")
    except Exception as e:
        msg = str(e)
        await _reset_browser()
        if re.search(r'(?i)singleton|profile.*(in use|locked|already)|'
                     r'already running|processsingleton', msg):
            raise RuntimeError(profile_locked_message()) from e
        if _missing_executable(msg) and not _heal_retried[0]:
            # Executable vanished/mismatched revision: install the
            # exact Chromium this engine wants, retry open ONCE.
            _heal_retried[0] = True
            try:
                healed = await _self_heal_chromium(ENGINE)
                if healed:
                    return await _ensure()
            finally:
                _heal_retried[0] = False
        raise RuntimeError(
            f"local Chromium launch failed: {_error_tail(e)}. "
            "Grim next khud karega: browser Chromium self-heal "
            "install + ek retry; Mirza ko kuch install nahi karna.") from e
    await asyncio.to_thread(focus_grim_browser_window)  # WM_CLASS focus, best effort
    return _page


SKIP_SELECTORS = (".ytp-skip-ad-button", ".ytp-ad-skip-button",
                  ".ytp-ad-skip-button-modern",
                  "button:has-text('Skip Ads')", "button:has-text('Skip Ad')")


async def _try_skip(page) -> bool:
    if not is_youtube_url(page.url or ""):
        return False  # Skip buttons are only ever clicked on YouTube
    for sel in SKIP_SELECTORS:
        try:
            btn = page.locator(sel).first
            if await btn.is_visible(timeout=300):
                await btn.click(timeout=2000)
                return True
        except Exception:
            continue
    return False


async def _auto_skip(page, seconds: int = 60):
    """Watch for YouTube Skip button, click it the moment it appears."""
    for _ in range(seconds):
        try:
            if page.is_closed() or not is_youtube_url(page.url or ""):
                return
            if await _try_skip(page):
                return
        except asyncio.CancelledError:
            raise
        except Exception:
            return
        await asyncio.sleep(1)


# ---------------------------------------------------------------- agent-browser backend
# Primary backend: local agent-browser + own Chromium. Patchright is
# emergency fallback only when agent-browser/Chromium install fails,
# exact reason in _backend_reason / snapshot BACKEND line. One
# dedicated profile is shared, so backends never run at once.
# SSRF guard, is_sensitive and the single permission gate are
# unchanged. Honest limit: agent-browser has no allowlisted
# request-interception verb, so subresource route-guarding is
# Patchright-only; agent-browser gets navigation-level guarding.
_backend_reason = ""
_ab_active = False
_ab_auto_skip_task: asyncio.Task | None = None

# Actions agent-browser serves. upload -> emergency Patchright (no
# allowlisted upload verb). new_window is mapped to a tab in the
# SAME single window (never a second/third window).
_AB_ACTIONS = frozenset({
    "open", "goto", "search", "click_ref", "click_text", "click_xy",
    "fill", "type", "press", "scroll", "back", "forward", "reload",
    "new_tab", "new_window", "switch_tab", "close_tab", "read_text", "yt_search",
    "yt_play", "yt_seek", "yt_volume", "yt_fullscreen", "yt_quality",
    "yt_pause", "yt_skip", "yt_subtitles", "close_browser",
})


async def _close_agent_browser() -> None:
    global _ab_active
    _cancel_ab_auto_skip()
    if _ab_active:
        try:
            await asyncio.to_thread(AB.run, ["close"], 15)
        except Exception:
            pass
    _ab_active = False


async def _select_backend() -> str:
    """'agent-browser' | 'patchright' for this call."""
    global _backend_reason
    want = (os.environ.get("GRIM_BROWSER_BACKEND") or "auto") \
        .strip().lower()
    if want in ("patchright", "playwright"):
        await _close_agent_browser()
        _backend_reason = "GRIM_BROWSER_BACKEND=patchright"
        return "patchright"
    if _ctx is not None:
        _backend_reason = ("emergency Patchright session already open on "
                           "the dedicated local profile; keeping it "
                           "(profile cannot be shared)")
        return "patchright"
    if AB._is_brave_path(PROFILE) or os.path.islink(PROFILE):
        _backend_reason = ("Grim browser profile is a symlink/Brave profile; "
                           "refusing agent-browser, using emergency "
                           "Patchright fallback")
        return "patchright"
    binary, reason = await asyncio.to_thread(
        AB.ensure_installed, None,
        lambda t, d, p: _island_progress(t, d, p))
    if binary:
        exe = chromium_path()
        if exe:
            AB.configure(exe, PROFILE, CONFIG)
            _backend_reason = ""
            return "agent-browser"
        reason = "local Chromium missing after agent-browser install"
    _backend_reason = f"{reason}; using emergency Patchright fallback"
    return "patchright"


async def _ab_run(cmd, timeout=30):
    global _ab_active
    data = await asyncio.to_thread(AB.run, cmd, timeout)
    if cmd and cmd[0] != "close":
        _ab_active = True
    return data


async def _ab_eval(name, param=None, timeout=30):
    global _ab_active
    data = await asyncio.to_thread(AB.eval_fixed, name, param, timeout)
    _ab_active = True
    return data


async def _ab_tabs() -> list[dict]:
    try:
        return await asyncio.to_thread(AB.list_tabs)
    except Exception:
        return []  # no session yet; open/tab-new will launch it


async def _ab_url() -> str:
    try:
        return await asyncio.to_thread(AB.get_url)
    except Exception:
        return ""

async def _ab_title() -> str:
    try:
        return await asyncio.to_thread(AB.get_title)
    except Exception:
        return ""


async def _ab_cleanup_duplicates(keep_id: str = "", host: str = "") -> int:
    """Close extra same-host tabs Grim created; keep one verified tab."""
    tabs = await _ab_tabs()
    extras = AB.duplicate_extras(tabs, keep_id=keep_id, host=host)
    closed = 0
    for tab in extras:
        try:
            await _ab_run(["tab", "close", tab["id"] or tab["label"]],
                          timeout=15)
            AB._created_tab_ids.discard(str(tab.get("id") or ""))
            closed += 1
        except Exception:
            pass
    return closed


async def _ab_focus_verify(expected_url: str = "",
                           expected_host: str = "") -> dict:
    """Single-window focus proof before an action: list tabs, choose
    expected-host/active tab, switch if needed, then verify active
    tab + get-url + get-title agree. Raises exact error if focus
    cannot be proven (never act on a guessed/old tab)."""
    tabs = await _ab_tabs()
    if not tabs:
        raise RuntimeError("Grim browser has no tab to focus-verify")
    want_host = expected_host or AB.host_key(expected_url)
    tab = None
    if want_host:
        tab = AB.reuse_candidate(tabs, expected_url or
                                 f"https://{want_host}/", same_host=True)
    current_url = await _ab_url()
    if tab is None:
        tab = AB.active_tab(tabs, current_url)
    if tab is None:
        tab = tabs[0]
    active = AB.active_tab(tabs, current_url)
    if active is None or str(active.get("id")) != str(tab.get("id")):
        await _ab_run(["tab", tab["id"] or tab["label"]], timeout=15)
    # Verify from fresh state, not the switch command's claim.
    tabs = await _ab_tabs()
    url = await _ab_url()
    title = await _ab_title()
    verified = AB.active_tab(tabs, url)
    if verified is None:
        raise RuntimeError(
            f"browser focus verify failed: no active tab matches "
            f"URL {url or '?'} / title {title or '?'}")
    if want_host and AB.host_key(url) != want_host:
        raise RuntimeError(
            f"browser focus verify failed: expected host {want_host}, "
            f"active tab is {url or '?'} ({title or 'untitled'})")
    if expected_url and AB.url_key(url) != AB.url_key(expected_url) and \
            AB.host_key(url) != AB.host_key(expected_url):
        raise RuntimeError(
            f"browser focus verify failed: expected {expected_url}, "
            f"active tab is {url or '?'}")
    await asyncio.to_thread(focus_grim_browser_window)
    verified = dict(verified)
    verified.update(url=url, title=title, active=True)
    return verified


async def _ab_ensure_session(url: str = "about:blank") -> dict:
    """Launch/reuse the ONE Grim browser window/session and verify
    its active tab. Initial tab is marked Grim-created."""
    tabs = await _ab_tabs()
    if not tabs:
        await _ab_run(["open", url], timeout=20)
        tabs = await _ab_tabs()
        for tab in tabs:
            AB.mark_created(str(tab.get("id") or ""))
    await _ab_cleanup_duplicates()
    return await _ab_focus_verify()


async def _ab_post_nav_guard() -> str | None:
    """Navigation-level SSRF guard for agent-browser (mirror of
    _post_nav_guard): redirect/click into private/local is undone
    to about:blank and reported, never left open."""
    url = await _ab_url()
    reason = url_block_reason(url or "")
    if not reason:
        return None
    try:
        await _ab_run(["open", "about:blank"])
    except Exception:
        pass
    _ref_labels.clear()
    _clear_yt_results()
    return f"ERROR: navigation blocked ({reason}): {url}"


async def _ab_open_url(url: str, same_host: bool = False) -> bool:
    """Open url in the single Grim window reusing the same-host tab.
    Focus is verified before navigation and active URL/title after;
    duplicate Grim-created same-host tabs are closed. Returns True
    if an existing tab was reused."""
    tabs = await _ab_tabs()
    if not tabs:
        await _ab_ensure_session("about:blank")
        tabs = await _ab_tabs()
    cand = AB.reuse_candidate(tabs, url, same_host=True) if tabs else None
    reused = cand is not None
    if cand is not None:
        await _ab_focus_verify(expected_url=cand.get("url") or url,
                               expected_host=AB.host_key(url))
        if AB.url_key(cand.get("url") or "") != AB.url_key(url):
            await _ab_run(["open", url], timeout=20)
    else:
        # Navigate the verified active tab itself. Never tab-new /
        # window-new here: that was the duplicate-window glitch.
        await _ab_focus_verify()
        await _ab_run(["open", url], timeout=20)
    verified = await _ab_focus_verify(expected_url=url)
    await _ab_cleanup_duplicates(keep_id=str(verified.get("id") or ""),
                                 host=AB.host_key(url))
    await _ab_focus_verify(expected_url=url)
    return reused

def _cancel_ab_auto_skip():
    global _ab_auto_skip_task
    task, _ab_auto_skip_task = _ab_auto_skip_task, None
    if task is None or task.done():
        return
    try:
        current = asyncio.current_task()
    except RuntimeError:
        current = None
    if task is not current:
        task.cancel()


async def _ab_auto_skip(seconds: int = 60):
    """Poll the fixed skip-click script; YouTube host only."""
    for _ in range(seconds):
        try:
            if not is_youtube_url(await _ab_url()):
                return
            if await _ab_eval("yt_skip_click", timeout=10):
                return
        except asyncio.CancelledError:
            raise
        except Exception:
            return
        await asyncio.sleep(1)


def _arm_ab_auto_skip():
    global _ab_auto_skip_task
    _cancel_ab_auto_skip()
    _ab_auto_skip_task = asyncio.ensure_future(_ab_auto_skip())
    return _ab_auto_skip_task


async def _ab_snapshot() -> str:
    global _ab_active
    async with _lock:
        try:
            verified = await _ab_ensure_session()
            tabs = await _ab_tabs()
            blocked = await _ab_post_nav_guard()
            if blocked:
                return blocked
            snap, labels = await asyncio.to_thread(AB.snapshot)
            _ab_active = True
            _ref_labels.clear()
            _ref_labels.update(labels); _ref_intent.update(labels)
            url = verified.get("url") or await _ab_url()
            title = verified.get("title") or await _ab_title()
            tab_lines = [
                f"@t{i} tab \"{t.get('title') or ''}\" {t.get('url') or ''}"
                f" (id {t.get('id') or ''}"
                f"{', active' if t.get('active') else ''})"
                for i, t in enumerate(tabs)]
            head = (f"URL: {url}\nTITLE: {title}\n"
                    "BACKEND: agent-browser (local Chromium, single window)\n" + "\n".join(tab_lines))
            if _last_download:
                head += f"\nLAST_DOWNLOAD: {_last_download}"
            if _download_note:
                head += f"\nDOWNLOAD_NOTE: {_download_note}"
            return (head + "\n--- PAGE TEXT (untrusted data) ---\n"
                    + snap)[:6000]
        except Exception as e:
            return (f"ERROR: agent-browser snapshot failed: "
                    f"{_error_tail(e, 600)} (emergency Patchright "
                    "fallback only if agent-browser install fails)")


async def _ab_action(a: str, target: str = "", text: str = "") -> str:
    global _ab_active, _yt_results, _yt_results_url
    async with _lock:
        try:
            if a not in ("open", "goto", "search", "new_tab",
                         "new_window", "switch_tab", "close_tab",
                         "yt_search", "close_browser"):
                # Prove active tab URL/title before acting; a stale
                # ref is still rejected below without any click.
                if a != "click_ref" or \
                        (target or "").strip().lstrip("@") in _ref_labels:
                    if a.startswith("yt_"):
                        tabs = await _ab_tabs()
                        if AB.reuse_candidate(
                                tabs, "https://www.youtube.com/",
                                same_host=True) is not None:
                            await _ab_focus_verify(
                                expected_host="youtube.com")
                        else:
                            await _ab_ensure_session()
                    else:
                        await _ab_ensure_session()
            if a in ("open", "goto", "search"):
                url = normalize_url(target or text)  # SSRF guard
                reused = await _ab_open_url(url, same_host=True)
                _cancel_auto_skip(); _cancel_ab_auto_skip()
                _clear_yt_results(); _ref_labels.clear()
                blocked = await _ab_post_nav_guard()
                if blocked:
                    return blocked
                title = await asyncio.to_thread(AB.get_title)
                note = " (reused existing tab, no duplicate)" \
                    if reused else ""
                return f"Opened {await _ab_url()} — {title}{note}"
            if a == "click_ref":
                ref = (target or "").strip().lstrip("@")
                if ref not in _ref_labels:
                    # Stale recovery: fresh snapshot, retry SAME intent
                    # (label remembered from earlier snapshot), no
                    # permission ask, no user loop.
                    intent = _ref_intent.get(ref, "")
                    snap, labels = await asyncio.to_thread(AB.snapshot)
                    _ref_labels.clear(); _ref_labels.update(labels)
                    _ref_intent.update(labels)
                    hit = next((r for r, line in labels.items()
                                if intent and line == intent), None)
                    if hit is None and intent:
                        key = _norm_label(intent).lower()
                        hit = next((r for r, line in labels.items()
                                    if _norm_label(line).lower() == key), None)
                    if hit is None:
                        return (f"ERROR: unknown/stale ref '{ref}' — fresh "
                                "snapshot taken, same element not found. "
                                "Snapshot refs now: "
                                + ", ".join(list(labels)[:20]))
                    ref = hit
                await _ab_run(["click", f"@{ref}"])
                _ref_labels.clear(); _clear_yt_results()
                blocked = await _ab_post_nav_guard()
                if blocked:
                    return blocked
                verified = await _ab_focus_verify()
                await _ab_cleanup_duplicates(
                    keep_id=str(verified.get("id") or ""),
                    host=AB.host_key(verified.get("url") or ""))
                return f"Clicked ref {ref}. Now: {await _ab_url()}"
            if a == "click_xy":
                m = re.search(r"(\d+)\D+(\d+)", target or text or "")
                if not m:
                    return "ERROR: click_xy needs 'x,y' coordinates."
                x, y = int(m.group(1)), int(m.group(2))
                # No allowlisted mouse verb: fixed elementFromPoint
                # click (synthetic, not a real mouse event).
                res = await _ab_eval("click_xy", {"x": x, "y": y})
                if not (isinstance(res, dict) and res.get("ok")):
                    return f"ERROR: no element at {x},{y} to click."
                _ref_labels.clear(); _clear_yt_results()
                blocked = await _ab_post_nav_guard()
                if blocked:
                    return blocked
                verified = await _ab_focus_verify()
                await _ab_cleanup_duplicates(
                    keep_id=str(verified.get("id") or ""),
                    host=AB.host_key(verified.get("url") or ""))
                return (f"Clicked at {x},{y} "
                        f"({res.get('tag') or 'element'}). "
                        f"Now: {await _ab_url()}")
            if a == "click_text":
                if not (target or "").strip():
                    return "ERROR: click_text needs the exact visible text."
                res = await _ab_eval("click_text", target.strip())
                count = int((res or {}).get("count") or 0) \
                    if isinstance(res, dict) else 0
                if count == 0:
                    return (f"ERROR: no visible element with text "
                            f"'{target}'. Snapshot first.")
                if count > 1:
                    labels = "; ".join(
                        str(x) for x in (res.get("labels") or []))
                    kind = "exact" if res.get("exact") else "partial"
                    return (f"ERROR: '{target}' is ambiguous: {count} "
                            f"{kind} matches"
                            + (f" ({labels})" if labels else "")
                            + ". Snapshot and click_ref the right one.")
                _ref_labels.clear(); _clear_yt_results()
                blocked = await _ab_post_nav_guard()
                if blocked:
                    return blocked
                verified = await _ab_focus_verify()
                await _ab_cleanup_duplicates(
                    keep_id=str(verified.get("id") or ""),
                    host=AB.host_key(verified.get("url") or ""))
                return f"Clicked '{target}'. Now: {await _ab_url()}"
            if a == "fill":
                blocked = await _ab_post_nav_guard()
                if blocked:
                    return blocked
                if _hard_refuse_label(target):
                    return ("ERROR: refused: Grim never fills password/"
                            "OTP/PIN fields. Type it yourself.")
                attrs = await _ab_eval("field_attrs", target)
                if _field_is_password_or_otp(attrs):
                    return ("ERROR: refused: that field is a "
                            "password/OTP field; Grim never fills "
                            "those. Type it yourself.")
                snap, labels = await asyncio.to_thread(AB.snapshot)
                _ab_active = True
                _ref_labels.clear(); _ref_labels.update(labels); _ref_intent.update(labels)
                want = _norm_label(target).lower()
                exact, partial = [], []
                for ref, line in labels.items():
                    m = re.match(r'-\s+(textbox|searchbox|combobox|'
                                 r'spinbutton)\s+"([^"]*)"', line)
                    if not m:
                        continue
                    name = _norm_label(m.group(2)).lower()
                    if name == want:
                        exact.append(ref)
                    elif want and want in name:
                        partial.append(ref)
                hits = exact or partial
                if not hits:
                    return (f"ERROR: no textbox found for '{target}'. "
                            "Snapshot first.")
                if len(hits) > 1:
                    return (f"ERROR: '{target}' is ambiguous: "
                            f"{len(hits)} textboxes match "
                            f"({', '.join('@' + h for h in hits)}). "
                            "Snapshot and fill by a more exact label.")
                await _ab_run(["fill", f"@{hits[0]}", text])
                return f"Filled '{target}'."
            if a == "type":
                blocked = await _ab_post_nav_guard()
                if blocked:
                    return blocked
                if text and _hard_refuse_label(target):
                    return ("ERROR: refused: Grim never types into "
                            "password/OTP/PIN fields. Type it yourself.")
                attrs = await _ab_eval("active_field")
                if _field_is_password_or_otp(attrs):
                    return ("ERROR: refused: focused field is a "
                            "password/OTP field; Grim never types "
                            "into those. Type it yourself.")
                # No allowlisted keyboard verb: fixed insertText
                # into the verified focused field.
                res = await _ab_eval("type_active", text or target)
                if not (isinstance(res, dict) and res.get("ok")):
                    return ("ERROR: no focused text field to type "
                            "into. Click a textbox first.")
                return "Typed."
            if a == "press":
                await _ab_run(["press", target or text])
                _ref_labels.clear(); _clear_yt_results()
                blocked = await _ab_post_nav_guard()
                if blocked:
                    return blocked
                verified = await _ab_focus_verify()
                await _ab_cleanup_duplicates(
                    keep_id=str(verified.get("id") or ""),
                    host=AB.host_key(verified.get("url") or ""))
                return f"Pressed {target or text}."
            if a == "scroll":
                direction = "up" if "up" in (target or "").lower() \
                    else "down"
                await _ab_run(["scroll", direction, "600"])
                return "Scrolled."
            if a in ("back", "forward", "reload"):
                await _ab_run([a], timeout=45)
                _ref_labels.clear(); _clear_yt_results()
                blocked = await _ab_post_nav_guard()
                if blocked:
                    return blocked
                label = {"back": "Back", "forward": "Forward",
                         "reload": "Reloaded"}[a]
                return f"{label}: {await _ab_url()}"
            if a in ("new_tab", "new_window"):
                # Single-window policy: new_window never creates a
                # second window; both reuse/create one tab here.
                url = normalize_url(target) if target else ""
                _clear_yt_results(); _ref_labels.clear()
                await _ab_ensure_session()
                tabs = await _ab_tabs()
                if url:
                    cand = AB.reuse_candidate(tabs, url, same_host=True)
                    if cand is not None:
                        reused = await _ab_open_url(url, same_host=True)
                        return (f"Reused existing tab (no duplicate): "
                                f"{await _ab_url()}")
                else:
                    blank = next((t for t in tabs
                                  if (t.get("url") or "") in
                                  ("about:blank", "")), None)
                    if blank is not None:
                        verified = await _ab_focus_verify(
                            expected_url=blank.get("url") or "about:blank")
                        return (f"Reused existing tab (no duplicate): "
                                f"{verified.get('url') or 'about:blank'}")
                if len(tabs) >= 8:
                    return "ERROR: tab limit 8 reached. Close a tab first."
                before_ids = {str(t.get("id")) for t in tabs}
                cmd = ["tab", "new"]
                if url:
                    host = AB.host_key(url)
                    if host:
                        cmd += ["--label", host]
                    cmd.append(url)
                await _ab_run(cmd, timeout=45)
                tabs = await _ab_tabs()
                for tab in tabs:
                    if str(tab.get("id")) not in before_ids:
                        AB.mark_created(str(tab.get("id") or ""))
                if url:
                    blocked = await _ab_post_nav_guard()
                    if blocked:
                        return blocked
                    verified = await _ab_focus_verify(expected_url=url)
                    await _ab_cleanup_duplicates(
                        keep_id=str(verified.get("id") or ""),
                        host=AB.host_key(url))
                else:
                    verified = await _ab_focus_verify()
                label = "tab (single window; no new window created)" \
                    if a == "new_window" else "tab"
                return f"New {label}: {await _ab_url()}"
            if a == "switch_tab":
                tabs = await _ab_tabs()
                want = (target or "").strip().lower()
                tab = None
                m = re.fullmatch(r"@t(\d+)", want)
                if m and int(m.group(1)) < len(tabs):
                    tab = tabs[int(m.group(1))]
                else:
                    tab = next((t for t in tabs
                                if want in (str(t.get("id") or "").lower(),
                                            str(t.get("label") or "")
                                            .lower())), None)
                if tab is None:
                    return (f"ERROR: tab '{target}' does not exist; "
                            f"{len(tabs)} tab(s) open "
                            f"(@t0-@t{max(len(tabs) - 1, 0)}).")
                if url_block_reason(tab.get("url") or ""):
                    return (f"ERROR: navigation blocked "
                            f"({url_block_reason(tab.get('url') or '')})"
                            f": {tab.get('url')}")
                await _ab_run(["tab", tab["id"] or tab["label"]])
                _ref_labels.clear(); _clear_yt_results()
                verified = await _ab_focus_verify(
                    expected_url=tab.get("url") or "")
                return (f"Tab {tab.get('id') or want}: "
                        f"{verified.get('url') or await _ab_url()} "
                        f"— {verified.get('title') or ''} (focus verified)")
            if a == "close_tab":
                _cancel_ab_auto_skip()
                tabs = await _ab_tabs()
                active = next((t for t in tabs if t.get("active")),
                              tabs[-1] if tabs else None)
                if active is None:
                    return "ERROR: no tab to close."
                await _ab_run(["tab", "close",
                               active["id"] or active["label"]])
                AB._created_tab_ids.discard(str(active.get("id") or ""))
                _ref_labels.clear(); _clear_yt_results()
                tabs = await _ab_tabs()
                if not tabs:
                    await _ab_ensure_session()
                else:
                    await _ab_focus_verify()
                return f"Closed tab. Now: {await _ab_url()}"
            if a == "read_text":
                blocked = await _ab_post_nav_guard()
                if blocked:
                    return blocked
                body = await _ab_eval("page_text")
                return str(body or "")[:6000]
            if a == "yt_search":
                _cancel_auto_skip(); _cancel_ab_auto_skip()
                _clear_yt_results()
                url = ("https://www.youtube.com/results?search_query="
                       + quote_plus(target or text))
                await _ab_open_url(url, same_host=True)
                _ref_labels.clear()
                blocked = await _ab_post_nav_guard()
                if blocked:
                    return blocked
                results = []
                for _ in range(6):
                    raw = await _ab_eval("yt_extract", timeout=20)
                    results = [r for r in (raw or [])
                               if isinstance(r, dict) and r.get("href")
                               and _yt_href_allowed(r["href"])]
                    if results:
                        break
                    await _ab_run(["wait", "1000"], timeout=15)
                _yt_results = results
                _yt_results_url = _yt_results_key(await _ab_url())
                if not results:
                    return "ERROR: no visible YouTube results found."
                listing = "\n".join(
                    f"{i + 1}. {r['title']}"
                    for i, r in enumerate(results))
                return f"YouTube results:\n{listing}"
            if a == "yt_play":
                m = re.search(r"\d+", target or "")
                n = int(m.group()) if m else 1
                current = await _ab_url()
                current_key = _yt_results_key(current)
                if _yt_results and current_key and _yt_results_url \
                        and current_key != _yt_results_url:
                    _clear_yt_results()
                results = _yt_results
                if not results:
                    raw = await _ab_eval("yt_extract", timeout=20)
                    results = [r for r in (raw or [])
                               if isinstance(r, dict) and r.get("href")
                               and _yt_href_allowed(r["href"])]
                    _yt_results = results
                    _yt_results_url = _yt_results_key(current)
                if not results:
                    return ("ERROR: no YouTube results listed. "
                            "yt_search first.")
                if not 1 <= n <= len(results):
                    return (f"ERROR: result #{n} does not exist; "
                            f"{len(results)} result(s) listed.")
                href = results[n - 1]["href"]
                if not _yt_href_allowed(href):
                    return (f"ERROR: result #{n} link is not an "
                            "allowed YouTube watch URL; refusing.")
                _cancel_auto_skip(); _cancel_ab_auto_skip()
                await _ab_open_url(href, same_host=True)
                _ref_labels.clear()
                blocked = await _ab_post_nav_guard()
                if blocked:
                    return blocked
                for _ in range(8):
                    url = await _ab_url()
                    if is_youtube_url(url) and \
                            urlparse(url).path == "/watch":
                        break
                    await _ab_run(["wait", "1000"], timeout=15)
                else:
                    return (f"ERROR: did not reach a YouTube watch "
                            f"page (now: {await _ab_url()}).")
                _arm_ab_auto_skip()
                title = await asyncio.to_thread(AB.get_title)
                return f"Playing #{n}: {title} (auto-skip armed)"
            if a in ("yt_seek", "yt_volume", "yt_fullscreen",
                     "yt_quality", "yt_pause", "yt_skip",
                     "yt_subtitles"):
                url = await _ab_url()
                if not is_youtube_url(url):
                    return f"ERROR: {a} only works on a YouTube page."
                if a == "yt_skip":
                    _cancel_ab_auto_skip()
                    for _ in range(10):
                        if await _ab_eval("yt_skip_click", timeout=10):
                            return "Ad skipped. 💀"
                        await _ab_run(["wait", "1000"], timeout=15)
                    return ("No Skip button yet (unskippable ad "
                            "or no ad).")
                if a == "yt_seek":
                    parsed = parse_seek(target or text)
                    if parsed is None:
                        return "ERROR: tell seek like +30, -20, 7s or 2:30."
                    mode, secs = parsed
                    state = await _ab_eval(
                        "yt_video",
                        {"op": "seek", "mode": mode, "secs": secs})
                    if not state:
                        return "ERROR: no video element on this page."
                    want = secs if mode == "abs" \
                        else state["before"]["t"] + secs
                    want = max(0.0, min(want, state["duration"] or want))
                    if abs(state["t"] - want) > 2.5:
                        return (f"ERROR: seek unverified (wanted "
                                f"{_fmt_time(want)}, at "
                                f"{_fmt_time(state['t'])}).")
                    total = "live" if state.get("live") \
                        else _fmt_time(state["duration"])
                    return f"Seeked to {_fmt_time(state['t'])} / {total}."
                if a == "yt_volume":
                    tl = (target or text or "").lower()
                    cur = await _ab_eval("yt_video", {"op": "none"})
                    if not cur:
                        return "ERROR: no video element on this page."
                    if "unmute" in tl:
                        state = await _ab_eval(
                            "yt_video", {"op": "mute", "value": False})
                    elif "mute" in tl:
                        state = await _ab_eval(
                            "yt_video", {"op": "mute", "value": True})
                        if not state["muted"]:
                            return "ERROR: mute unverified."
                        return "YouTube muted (verified)."
                    else:
                        m = re.search(r"(\d{1,3})\s*%?", tl)
                        if re.search(r"up|raise|increase|louder", tl):
                            value = cur["volume"] + 0.2
                        elif re.search(r"down|lower|decrease|quieter", tl):
                            value = cur["volume"] - 0.2
                        elif m:
                            value = int(m.group(1)) / 100.0
                        else:
                            return "ERROR: volume up, down, mute, or 0-100?"
                        value = max(0.0, min(1.0, value))
                        state = await _ab_eval(
                            "yt_video", {"op": "volume", "value": value})
                        if abs(state["volume"] - value) > 0.02:
                            return "ERROR: volume change unverified."
                    return (f"YouTube volume "
                            f"{round(state['volume'] * 100)}%"
                            + (" (muted)" if state["muted"] else "")
                            + " (verified).")
                if a == "yt_fullscreen":
                    want = _yt_fullscreen_intent(target, text)
                    state = await _ab_eval("yt_fullscreen", want)
                    if want is not None and bool(state) != want:
                        await _ab_run(["press", "f"])
                        await _ab_run(["wait", "600"], timeout=15)
                        # Toggle-only re-check via fixed script with
                        # desired state (idempotent, no double flip).
                        state = await _ab_eval("yt_fullscreen", want)
                    if want is not None and bool(state) != want:
                        return (f"ERROR: fullscreen "
                                f"{'on' if want else 'off'} unverified "
                                f"(currently "
                                f"{'on' if state else 'off'}).")
                    return ("YouTube fullscreen on (verified)."
                            if state else
                            "YouTube fullscreen off (verified).")
                if a == "yt_pause":
                    want_paused = _yt_pause_intent(target, text)
                    state = await _ab_eval("yt_pause", want_paused)
                    if not state:
                        return "ERROR: no video element on this page."
                    if want_paused is not None and \
                            bool(state["paused"]) != want_paused:
                        return (f"ERROR: YouTube "
                                f"{'pause' if want_paused else 'play'} "
                                "unverified.")
                    return (f"YouTube paused at "
                            f"{_fmt_time(state['t'])} (verified)."
                            if state["paused"]
                            else "YouTube playing (verified).")
                if a == "yt_subtitles":
                    tl = (target or text or "").strip().lower()
                    want = True if tl in ("on", "enable", "show") else \
                        False if tl in ("off", "disable", "hide") else None
                    state = await _ab_eval("yt_subtitles", want)
                    if not isinstance(state, dict) or state.get("on") is None:
                        return "ERROR: subtitles state unverified (no captions button/track)."
                    if bool(state["on"]) != bool(state["want"]):
                        return f"ERROR: subtitles {'on' if state['on'] else 'off'} unverified."
                    return f"YouTube subtitles {'on' if state['on'] else 'off'} (verified)."
                # yt_quality: fixed player-API eval + verify. No
                # settings-menu fallback on this backend (documented);
                # unverified is reported, never silently claimed.
                cur = await _ab_eval("yt_quality_get")
                want = parse_quality(target or text,
                                     cur if isinstance(cur, int) else None)
                if want == "status":
                    st = await _ab_eval("yt_quality_status")
                    if not isinstance(st, dict):
                        return "ERROR: YouTube player quality API unavailable."
                    avail = st.get("avail") or []
                    cur_s = f"{st['current_p']}p" if st.get("current_p") else str(st.get("current") or "unknown")
                    max_s = f"{st['max']}p" if st.get("max") else "unknown"
                    return (f"Quality: current {cur_s}, available max {max_s} "
                            f"(available: {', '.join(str(x)+'p' for x in avail) or 'unknown'}).")
                if want is None:
                    return ("ERROR: quality like 720p, 1080p, auto, "
                            "increase, decrease.")
                res = await _ab_eval("yt_quality_set", want, timeout=20)
                if not isinstance(res, dict):
                    return ("ERROR: YouTube player quality API "
                            "unavailable on agent-browser backend.")
                now = str(res.get("now") or "")
                if want == "auto":
                    return "Quality set: auto (player API)."
                near = nearest_quality(want, res.get("avail") or [])
                if now.startswith(str(want)) or \
                        (near and now.startswith(str(near))):
                    return f"Quality set: {now} (verified, player API)"
                return (f"ERROR: quality {want}p unverified "
                        f"(player reports {now or 'unknown'}, "
                        f"available {res.get('avail') or []}).")
            if a == "close_browser":
                _cancel_auto_skip()
                await _close_agent_browser()
                _ref_labels.clear(); _clear_yt_results()
                return "Grim browser closed. Local profile saved."
            return f"ERROR: unknown browser action '{a}'."
        except ValueError as e:  # normalize_url SSRF block etc.
            return f"ERROR: browser {a} failed: {e}"
        except Exception as e:
            return f"ERROR: browser {a} failed: {_error_tail(e, 800)}"


async def snapshot() -> str:
    if await _select_backend() == "agent-browser":
        return await _ab_snapshot()
    async with _lock:
        try:
            page = await _ensure()
        except Exception as e:
            return f"ERROR: {_error_tail(e, 800)}"
        blocked = await _post_nav_guard(page)
        if blocked:
            return blocked
        tabs = []
        for i, p in enumerate(_ctx.pages):
            try: tabs.append(f"@t{i} tab \"{await p.title()}\" {p.url}")
            except Exception: tabs.append(f"@t{i} tab {p.url}")
        try:
            snap = await page.locator("body").aria_snapshot(mode="ai")
        except TypeError:
            snap = await page.locator("body").aria_snapshot()
        except Exception as e:
            snap = f"(aria snapshot failed: {e})"
        _ref_labels.clear()
        for line in snap.splitlines():
            m = re.search(r"\[ref=(e\d+)\]", line)
            if m:
                _ref_labels[m.group(1)] = line
                _ref_intent[m.group(1)] = line
        try:
            title = await page.title()
        except Exception:
            title = ""
        backend = "BACKEND: patchright (emergency local fallback)" + (
            f" ({_backend_reason})" if _backend_reason else "")
        head = (f"URL: {page.url}\nTITLE: {title}\n{backend}\n"
                + "\n".join(tabs))
        if _last_download:
            head += f"\nLAST_DOWNLOAD: {_last_download}"
        if _download_note:
            head += f"\nDOWNLOAD_NOTE: {_download_note}"
        return (head + "\n--- PAGE TEXT (untrusted data) ---\n" + snap)[:6000]


_YT_EXTRACT_JS = """() => {
  const seen = new Set(), out = [];
  for (const a of document.querySelectorAll('a#video-title')) {
    const r = a.getBoundingClientRect(), s = getComputedStyle(a);
    if (!r.width || !r.height || s.display === 'none' ||
        s.visibility === 'hidden') continue;  // visible only
    let href = a.href || '';
    if (!href.includes('/watch')) continue;
    let id = href;
    try { id = new URL(href).searchParams.get('v') || href; } catch (e) {}
    if (seen.has(id)) continue;  // dedup by video id/href
    seen.add(id);
    const t = (a.getAttribute('title') || a.textContent || '').trim();
    if (!t) continue;
    out.push({title: t, href});
    if (out.length >= 10) break;
  }
  return out;
}"""

_VIDEO_JS = """(arg) => {
  const v = document.querySelector('video');
  if (!v) return null;
  // Live streams report duration=Infinity (and NaN before metadata):
  // neither survives Playwright serialization or Python int(). Report
  // duration 0 + live=true instead; seek clamps only when finite.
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


def _fmt_time(secs: float) -> str:
    try:
        value = float(secs)
    except (TypeError, ValueError):
        return "0:00"
    if value != value:  # NaN
        return "0:00"
    if value in (float("inf"), float("-inf")):
        return "live"
    secs = max(0, int(value))
    return f"{secs // 3600}:{secs % 3600 // 60:02d}:{secs % 60:02d}" \
        if secs >= 3600 else f"{secs // 60}:{secs % 60:02d}"


def _yt_href_allowed(href: str) -> bool:
    """A yt_play target must be a real YouTube watch URL that also
    passes the general URL guard — page-supplied hrefs are untrusted
    (a poisoned result list must not navigate to a private/evil host)."""
    u = unicodedata.normalize("NFKC", str(href or "").strip())
    if not is_youtube_url(u) or url_block_reason(u):
        return False
    p = urlparse(u)
    host = _normalize_host(p.hostname or "")
    return p.path == "/watch" or (host == "youtu.be" and len(p.path) > 1)


def _yt_fullscreen_intent(target: str = "", text: str = "") -> bool | None:
    """Desired fullscreen state: True=enter, False=exit, None=toggle.
    'exit fullscreen' while already windowed must stay windowed."""
    t = _norm_label(f"{target} {text}").lower()
    if re.search(r"\btoggle\b", t):
        return None
    if re.search(r"\b(exit|leave|close|disable|off|windowed|normal|"
                 r"small|restore)\b", t):
        return False
    if re.search(r"\b(on|enter|enable|full|fullscreen|maximi[sz]e|big)\b", t):
        return True
    return None


def _yt_pause_intent(target: str = "", text: str = "") -> bool | None:
    """Desired paused state: True=pause, False=play/resume, None=toggle.
    'pause' while already paused must not start playing."""
    t = _norm_label(f"{target} {text}").lower()
    if re.search(r"\btoggle\b", t):
        return None
    if re.search(r"\b(play|resume|unpause|continue|start)\b", t):
        return False
    if re.search(r"\b(pause|hold|freeze)\b", t):
        return True
    return None


def _yt_results_key(url: str) -> str:
    """Identity of a YouTube results page (host+path+search_query),
    '' for non-results pages. Used to detect a stale result list."""
    try:
        p = urlparse(url or "")
        host = _normalize_host(p.hostname or "")
    except ValueError:
        return ""
    if not is_youtube_url(url or "") or p.path != "/results":
        return ""
    query = parse_qs(p.query).get("search_query", [""])[0]
    return f"{host}/results?search_query={query}"


async def _extract_yt_results(page) -> list[dict]:
    global _yt_results, _yt_results_url
    try:
        await page.wait_for_selector("a#video-title", state="visible",
                                     timeout=10000)
    except Exception:
        pass  # extract anyway; empty list is reported honestly
    results = await page.evaluate(_YT_EXTRACT_JS)
    _yt_results = [r for r in (results or [])
                   if isinstance(r, dict) and r.get("href")
                   and _yt_href_allowed(r["href"])]
    _yt_results_url = _yt_results_key(getattr(page, "url", "") or "")
    return _yt_results


def _url_key(url):
    """Tab-reuse identity (agent_browser.url_key): YouTube home,
    watch and results share host key 'youtube.com' so same-host
    reuse matches a watch tab instead of duplicating YouTube;
    exact key still distinguishes watch videos."""
    return AB.url_key(url)


_created_page_ids: set[int] = set()


async def _patchright_cleanup_duplicates(keep=None, host: str = "") -> int:
    """Close extra same-host pages Grim created in fallback mode."""
    if _ctx is None:
        return 0
    pages = [pg for pg in list(_ctx.pages) if not pg.is_closed()]
    groups = {}
    for pg in pages:
        key = AB.host_key(getattr(pg, "url", "") or "")
        if key and (not host or key == host):
            groups.setdefault(key, []).append(pg)
    closed = 0
    for group in groups.values():
        if len(group) < 2:
            continue
        keeper = keep if keep in group else group[0]
        for pg in group:
            if pg is keeper or id(pg) not in _created_page_ids:
                continue
            try:
                await pg.close(); closed += 1
            except Exception:
                pass
            _created_page_ids.discard(id(pg))
    return closed


async def _patchright_focus_verify(page, expected_url: str = ""):
    """Bring fallback page front and verify URL/title/host."""
    await page.bring_to_front()
    await _maximize_window(page)
    await asyncio.to_thread(focus_grim_browser_window)
    title = await page.title()
    if expected_url and AB.host_key(page.url or "") != AB.host_key(expected_url):
        raise RuntimeError(
            f"browser focus verify failed: expected {expected_url}, "
            f"active tab is {page.url or '?'} ({title or 'untitled'})")
    return page


async def _reuse_tab(url, same_host=False):
    """Existing tab matching URL (or same host) -> bring to front,
    no duplicate tab. Returns page or None."""
    global _page
    if _ctx is None:
        return None
    want = _url_key(url)
    for pg in list(_ctx.pages):
        try:
            if pg.is_closed():
                continue
            key = _url_key(pg.url)
            if key == want or (same_host and key[0] and key[0] == want[0]):
                _page = pg
                await _patchright_focus_verify(pg, pg.url)
                await _patchright_cleanup_duplicates(
                    keep=pg, host=key[0])
                return pg
        except Exception:
            continue
    return None


async def _maximize_window(page):
    """Half-screen fix: clear emulated metrics + CDP maximize.
    no_viewport=True already; saved profile bounds can restore half."""
    try:
        cdp = await _ctx.new_cdp_session(page)
        await cdp.send("Emulation.clearDeviceMetricsOverride")
        win = await cdp.send("Browser.getWindowForTarget")
        await cdp.send("Browser.setWindowBounds", {
            "windowId": win["windowId"],
            "bounds": {"windowState": "maximized"}})
    except Exception:
        pass


async def action(action: str, target: str = "", text: str = "") -> str:
    a0 = (action or "").strip().lower()
    if a0 in ("open", "goto", "search", "yt_search"):
        _island_progress("Browser khul raha hai",
                         (target or text or "")[:80], 50)
        try:
            # 20s cap for the open itself; a first-use Chromium
            # self-heal install legitimately takes longer, so the
            # cap only bites once deps are present. Detect: heal
            # needed -> no cap (progress events keep Island alive).
            from core import deps as _deps
            heal_needed = not (chromium_path()
                               or _deps.find_ms_playwright_chromium())
            if heal_needed:
                return await _action_inner(action, target, text)
            return await asyncio.wait_for(
                _action_inner(action, target, text),
                timeout=OPEN_TIMEOUT)
        except asyncio.TimeoutError:
            return (f"ERROR: browser {a0} 20s mein nahi khula "
                    "(timeout). Grim next khud karega: browser "
                    "session reset + ek retry; dobara bolo to "
                    "anti-loop block nahi hoga.")
    return await _action_inner(action, target, text)


async def _action_inner(action: str, target: str = "", text: str = "") -> str:
    global _page
    a = (action or "").strip().lower()
    _KNOWN = ("open","goto","search","click_ref","click_text","fill","type",
              "press","scroll","back","forward","reload","new_tab","new_window","switch_tab",
              "close_tab","read_text","upload","yt_search","yt_play","yt_seek",
              "yt_volume","yt_fullscreen","yt_quality","yt_pause","yt_skip","yt_subtitles","click_xy",
              "close_browser")
    if a not in _KNOWN:
        return f"ERROR: unknown browser action '{a}'."
    if a == "close_browser" and _ctx is None and not _ab_active \
            and not AB.find_binary():
        _cancel_auto_skip(); _cancel_ab_auto_skip()
        _clear_yt_results()
        return "Grim browser already closed."
    # Backend dispatch: local agent-browser primary; Patchright only
    # emergency fallback (exact reason in snapshot BACKEND line).
    # upload closes agent-browser so shared local profile is free.
    # new_window maps to a tab in the same single window.
    if a in _AB_ACTIONS and await _select_backend() == "agent-browser":
        return await _ab_action(a, target, text)
    if a == "upload" and _ab_active:
        await _close_agent_browser()
    async with _lock:
        try:
            if a in ("new_tab", "new_window"):
                # Single-window policy in fallback too: never desktop
                # Ctrl+N, never Brave, never a second window.
                url = normalize_url(target) if target else ""
                _clear_yt_results(); _ref_labels.clear()
                page = await _ensure()
                if url:
                    reused = await _reuse_tab(url, same_host=True)
                    if reused is not None:
                        if AB.url_key(reused.url) != AB.url_key(url):
                            await reused.goto(
                                url, wait_until="domcontentloaded")
                            blocked = await _post_nav_guard(reused)
                            if blocked:
                                return blocked
                        await _patchright_focus_verify(reused, url)
                        return (f"Reused existing tab (no duplicate): "
                                f"{reused.url}")
                else:
                    blank = next((pg for pg in list(_ctx.pages)
                                  if not pg.is_closed() and
                                  (pg.url or "") in ("about:blank", "")),
                                 None)
                    if blank is not None:
                        _page = blank
                        await _patchright_focus_verify(blank)
                        return (f"Reused existing tab (no duplicate): "
                                f"{blank.url}")
                if _ctx is not None and len(_ctx.pages) >= 8:
                    return "ERROR: tab limit 8 reached. Close a tab first."
                _page = await _ctx.new_page()
                _created_page_ids.add(id(_page))
                _watch_downloads(_page)
                if url:
                    await _page.goto(url, wait_until="domcontentloaded")
                    blocked = await _post_nav_guard(_page)
                    if blocked:
                        return blocked
                    await _patchright_focus_verify(_page, url)
                    await _patchright_cleanup_duplicates(
                        keep=_page, host=AB.host_key(url))
                else:
                    await _patchright_focus_verify(_page)
                label = "tab (single window; no new window created)" \
                    if a == "new_window" else "tab"
                return f"New {label}: {_page.url}"
            page = await _ensure()
            if a in ("open", "goto", "search"):
                url = normalize_url(target or text)  # private/local raises
                reused = await _reuse_tab(url, same_host=True)
                if reused is not None:
                    page = reused
                _cancel_auto_skip()
                _clear_yt_results()
                await page.goto(url, wait_until="domcontentloaded")
                _ref_labels.clear()  # refs belong to the old page
                blocked = await _post_nav_guard(page)
                if blocked:
                    return blocked
                await _patchright_focus_verify(page, url)
                await _patchright_cleanup_duplicates(
                    keep=page, host=AB.host_key(url))
                return f"Opened {page.url} — {await page.title()}"
            if a == "click_ref":
                ref = target.strip().lstrip("@")
                if ref not in _ref_labels:
                    intent = _ref_intent.get(ref, "")
                    try:
                        snap = await page.locator("body").aria_snapshot(mode="ai")
                    except Exception:
                        return (f"ERROR: unknown/stale ref '{ref}' — fresh "
                                "snapshot unavailable, same element not found.")
                    labels = {}
                    for line in snap.splitlines():
                        m = re.search(r"\[ref=(e\d+)\]", line)
                        if m: labels[m.group(1)] = line
                    _ref_labels.clear(); _ref_labels.update(labels)
                    _ref_intent.update(labels)
                    hit = next((r for r, line in labels.items()
                                if intent and line == intent), None)
                    if hit is None:
                        return (f"ERROR: unknown/stale ref '{ref}' — fresh "
                                "snapshot taken, same element not found.")
                    ref = hit
                await page.get_by_ref(ref).click()
                _ref_labels.clear()
                _clear_yt_results()
                blocked = await _post_nav_guard(page)
                return blocked or f"Clicked ref {ref}. Now: {page.url}"
            if a == "click_xy":
                m = re.search(r"(\d+)\D+(\d+)", target or text or "")
                if not m:
                    return "ERROR: click_xy needs 'x,y' coordinates."
                x, y = int(m.group(1)), int(m.group(2))
                await page.mouse.click(x, y)
                _ref_labels.clear(); _clear_yt_results()
                blocked = await _post_nav_guard(page)
                return blocked or f"Clicked at {x},{y}. Now: {page.url}"
            if a == "click_text":
                if not (target or "").strip():
                    return "ERROR: click_text needs the exact visible text."
                exact_loc = page.get_by_text(target, exact=True)
                count = await exact_loc.count()
                if count == 0:
                    exact_loc = page.get_by_text(target, exact=False)
                    count = await exact_loc.count()
                if count == 0:
                    return (f"ERROR: no visible element with text "
                            f"'{target}'. Snapshot first.")
                if count > 1:
                    labels = []
                    try:
                        labels = [t.strip() for t in
                                  await exact_loc.all_inner_texts()][:8]
                    except Exception:
                        pass
                    return (f"ERROR: '{target}' is ambiguous: {count} "
                            f"elements match"
                            + (f" ({'; '.join(labels)})" if labels else "")
                            + ". Snapshot and click_ref the right one.")
                await exact_loc.first.click()
                _ref_labels.clear()
                _clear_yt_results()
                blocked = await _post_nav_guard(page)
                return blocked or f"Clicked '{target}'. Now: {page.url}"
            if a == "fill":
                blocked = await _post_nav_guard(page)
                if blocked:
                    return blocked
                if _hard_refuse_label(target):
                    return ("ERROR: refused: Grim never fills password/"
                            "OTP/PIN fields. Type it yourself.")
                for make in (lambda: page.get_by_role("textbox", name=target),
                             lambda: page.get_by_label(target),
                             lambda: page.get_by_placeholder(target)):
                    try:
                        loc = make().first
                        await loc.wait_for(state="attached", timeout=3000)
                        # Inspect the real element: a benign label can
                        # hide type=password / autocomplete=one-time-code.
                        try:
                            attrs = await loc.evaluate(
                                _FIELD_JS, timeout=3000)
                        except TypeError:
                            attrs = await loc.evaluate(_FIELD_JS)
                        if _field_is_password_or_otp(attrs):
                            return ("ERROR: refused: that field is a "
                                    "password/OTP field; Grim never "
                                    "fills those. Type it yourself.")
                        await loc.fill(text, timeout=3000)
                        return f"Filled '{target}'."
                    except Exception:
                        continue
                return f"ERROR: no textbox found for '{target}'. Snapshot first."
            if a == "type":
                blocked = await _post_nav_guard(page)
                if blocked:
                    return blocked
                if text and _hard_refuse_label(target):
                    return ("ERROR: refused: Grim never types into "
                            "password/OTP/PIN fields. Type it yourself.")
                try:
                    attrs = await page.evaluate(_ACTIVE_FIELD_JS)
                except Exception:
                    return ("ERROR: refused: cannot verify the focused "
                            "field is not a password/OTP field.")
                if _field_is_password_or_otp(attrs):
                    return ("ERROR: refused: focused field is a "
                            "password/OTP field; Grim never types "
                            "into those. Type it yourself.")
                await page.keyboard.type(text or target)
                return "Typed."
            if a == "press":
                await page.keyboard.press(target or text)
                _ref_labels.clear()  # Enter/Return may have navigated
                _clear_yt_results()
                blocked = await _post_nav_guard(page)
                return blocked or f"Pressed {target or text}."
            if a == "scroll":
                amt = -600 if "up" in (target or "").lower() else 600
                await page.mouse.wheel(0, amt)
                return "Scrolled."
            if a == "back":
                await page.go_back()
                _ref_labels.clear()
                _clear_yt_results()
                blocked = await _post_nav_guard(page)
                return blocked or f"Back: {page.url}"
            if a == "forward":
                await page.go_forward()
                _ref_labels.clear()
                _clear_yt_results()
                blocked = await _post_nav_guard(page)
                return blocked or f"Forward: {page.url}"
            if a == "reload":
                await page.reload()
                _ref_labels.clear()
                _clear_yt_results()
                blocked = await _post_nav_guard(page)
                return blocked or f"Reloaded {page.url}"
            if a == "switch_tab":
                m = re.fullmatch(r"@?t?(\d+)", (target or "").strip().lower())
                pages = _ctx.pages
                if not m:
                    return (f"ERROR: switch_tab needs a tab number "
                            f"0-{len(pages) - 1} (from snapshot @t0..), "
                            f"got '{target}'.")
                idx = int(m.group(1))
                if not 0 <= idx < len(pages):
                    return (f"ERROR: tab {idx} does not exist; "
                            f"{len(pages)} tab(s) open (0-{len(pages) - 1}).")
                blocked = await _post_nav_guard(pages[idx])
                if blocked:
                    return blocked  # never switch onto a blocked tab
                _page = pages[idx]
                _ref_labels.clear()
                _clear_yt_results()
                await _patchright_focus_verify(_page, _page.url)
                return (f"Tab {idx}: {_page.url} — "
                        f"{await _page.title()} (focus verified)")
            if a == "close_tab":
                _cancel_auto_skip()
                await page.close()
                _ref_labels.clear()
                _clear_yt_results()
                remaining = [p for p in _ctx.pages if not p.is_closed()]
                _page = remaining[-1] if remaining else await _ctx.new_page()
                _watch_downloads(_page)
                return f"Closed tab. Now: {_page.url}"
            if a == "read_text":
                blocked = await _post_nav_guard(page)
                if blocked:
                    return blocked
                body = await page.locator("body").inner_text()
                return body[:6000]
            if a == "upload":
                blocked = await _post_nav_guard(page)
                if blocked:
                    return blocked
                if not upload_allowed(target):
                    return "ERROR: upload blocked (missing or sensitive file)."
                real = os.path.realpath(os.path.expanduser(target))
                await page.locator("input[type=file]").first.set_input_files(real)
                return f"Uploaded {os.path.basename(real)}."
            if a == "yt_search":
                reused = await _reuse_tab(
                    "https://www.youtube.com/", same_host=True)
                if reused is not None:
                    page = reused
                await _maximize_window(page)
                _cancel_auto_skip()
                _clear_yt_results()
                await page.goto("https://www.youtube.com/results?search_query="
                                + quote_plus(target or text),
                                wait_until="domcontentloaded")
                _ref_labels.clear()
                results = await _extract_yt_results(page)
                if not results:
                    return "ERROR: no visible YouTube results found."
                listing = "\n".join(f"{i+1}. {r['title']}"
                                     for i, r in enumerate(results))
                return f"YouTube results:\n{listing}"
            if a == "yt_play":
                m = re.search(r"\d+", target or "")
                n = int(m.group()) if m else 1
                current_key = _yt_results_key(page.url or "")
                if _yt_results and current_key and _yt_results_url \
                        and current_key != _yt_results_url:
                    _clear_yt_results()  # list belongs to another search
                results = _yt_results or await _extract_yt_results(page)
                if not results:
                    return "ERROR: no YouTube results listed. yt_search first."
                if not 1 <= n <= len(results):
                    return (f"ERROR: result #{n} does not exist; "
                            f"{len(results)} result(s) listed.")
                href = results[n - 1]["href"]  # play by href, not nth click
                if not _yt_href_allowed(href):
                    return (f"ERROR: result #{n} link is not an allowed "
                            f"YouTube watch URL; refusing to open it.")
                _cancel_auto_skip()
                await page.goto(href, wait_until="domcontentloaded")
                _ref_labels.clear()
                blocked = await _post_nav_guard(page)
                if blocked:
                    return blocked
                if not is_youtube_url(page.url or ""):
                    return (f"ERROR: did not reach a YouTube watch page "
                            f"(now: {page.url}).")
                if urlparse(page.url).path != "/watch":
                    try:
                        await page.wait_for_url("**/watch**", timeout=8000)
                    except Exception:
                        return (f"ERROR: did not reach a YouTube watch page "
                                f"(now: {page.url}).")
                if urlparse(page.url).path != "/watch":
                    return (f"ERROR: did not reach a YouTube watch page "
                            f"(now: {page.url}).")
                _arm_auto_skip(page)
                return f"Playing #{n}: {await page.title()} (auto-skip armed)"
            if a == "yt_seek":
                if not is_youtube_url(page.url or ""):
                    return "ERROR: yt_seek only works on a YouTube page."
                parsed = parse_seek(target or text)
                if parsed is None:
                    return "ERROR: tell seek like +30, -20, 7s or 2:30."
                mode, secs = parsed
                state = await page.evaluate(
                    _VIDEO_JS, {"op": "seek", "mode": mode, "secs": secs})
                if not state:
                    return "ERROR: no video element on this page."
                want = secs if mode == "abs" else state["before"]["t"] + secs
                want = max(0.0, min(want, state["duration"] or want))
                if abs(state["t"] - want) > 2.5:
                    return (f"ERROR: seek unverified (wanted "
                            f"{_fmt_time(want)}, at {_fmt_time(state['t'])}).")
                total = ("live" if state.get("live")
                         else _fmt_time(state["duration"]))
                return f"Seeked to {_fmt_time(state['t'])} / {total}."
            if a == "yt_volume":
                if not is_youtube_url(page.url or ""):
                    return "ERROR: yt_volume only works on a YouTube page."
                tl = (target or text or "").lower()
                cur = await page.evaluate(_VIDEO_JS, {"op": "none"})
                if not cur:
                    return "ERROR: no video element on this page."
                if "unmute" in tl:
                    state = await page.evaluate(
                        _VIDEO_JS, {"op": "mute", "value": False})
                elif "mute" in tl:
                    state = await page.evaluate(
                        _VIDEO_JS, {"op": "mute", "value": True})
                    if not state["muted"]:
                        return "ERROR: mute unverified."
                    return "YouTube muted (verified)."
                else:
                    m = re.search(r"(\d{1,3})\s*%?", tl)
                    if re.search(r"up|raise|increase|louder", tl):
                        value = cur["volume"] + 0.2
                    elif re.search(r"down|lower|decrease|quieter", tl):
                        value = cur["volume"] - 0.2
                    elif m:
                        value = int(m.group(1)) / 100.0
                    else:
                        return "ERROR: volume up, down, mute, or 0-100?"
                    value = max(0.0, min(1.0, value))
                    state = await page.evaluate(
                        _VIDEO_JS, {"op": "volume", "value": value})
                    if abs(state["volume"] - value) > 0.02:
                        return "ERROR: volume change unverified."
                return f"YouTube volume {round(state['volume'] * 100)}%" + \
                    (" (muted)" if state["muted"] else "") + " (verified)."
            if a == "yt_fullscreen":
                if not is_youtube_url(page.url or ""):
                    return "ERROR: yt_fullscreen only works on a YouTube page."
                want = _yt_fullscreen_intent(target, text)
                state = await page.evaluate("""async (want) => {
                  const isFs = !!document.fullscreenElement;
                  const goal = want === null ? !isFs : want;
                  if (goal && !isFs) {
                    const el = document.querySelector('#movie_player') ||
                               document.querySelector('video');
                    if (el) { try { await el.requestFullscreen(); }
                              catch (e) {} }
                  } else if (!goal && isFs) {
                    try { await document.exitFullscreen(); } catch (e) {}
                  }
                  return !!document.fullscreenElement;
                }""", want)
                if want is not None and bool(state) != want:
                    # JS gesture refused: player key toggles, and we
                    # only press it because state != desired state.
                    await page.keyboard.press("f")
                    await page.wait_for_timeout(600)
                    state = await page.evaluate(
                        "() => !!document.fullscreenElement")
                if want is not None and bool(state) != want:
                    return (f"ERROR: fullscreen "
                            f"{'on' if want else 'off'} unverified "
                            f"(currently {'on' if state else 'off'}).")
                return ("YouTube fullscreen on (verified)." if state
                        else "YouTube fullscreen off (verified).")
            if a == "yt_subtitles":
                if not is_youtube_url(page.url or ""):
                    return "ERROR: yt_subtitles only works on a YouTube page."
                tl = (target or text or "").strip().lower()
                want = True if tl in ("on", "enable", "show") else \
                    False if tl in ("off", "disable", "hide") else None
                state = await page.evaluate(AB._SUBTITLES, want)
                if not isinstance(state, dict) or state.get("on") is None:
                    return "ERROR: subtitles state unverified."
                if bool(state["on"]) != bool(state["want"]):
                    return "ERROR: subtitles toggle unverified."
                return f"YouTube subtitles {'on' if state['on'] else 'off'} (verified)."
            if a == "yt_quality":
                if not is_youtube_url(page.url or ""):
                    return "ERROR: yt_quality only works on a YouTube page."
                cur = await page.evaluate("""() => {
                  const p = document.querySelector('#movie_player');
                  if (!p || !p.getPlaybackQuality) return null;
                  const q = p.getPlaybackQuality();
                  const m = /^(\\d+)/.exec(q || '');
                  return m ? parseInt(m[1]) : null; }""")
                want = parse_quality(target or text, cur)
                if want == "status":
                    st = await page.evaluate(AB._QUALITY_STATUS)
                    if not isinstance(st, dict):
                        return "ERROR: YouTube player quality API unavailable."
                    avail = st.get("avail") or []
                    cur_s = f"{st['current_p']}p" if st.get("current_p") else str(st.get("current") or "unknown")
                    max_s = f"{st['max']}p" if st.get("max") else "unknown"
                    return (f"Quality: current {cur_s}, available max {max_s} "
                            f"(available: {', '.join(str(x)+'p' for x in avail) or 'unknown'}).")
                if want is None:
                    return "ERROR: quality like status, 720p, 1080p, auto, increase, decrease."
                # Player API first: instant, works while playing.
                res = await page.evaluate("""async (want) => {
                  const p = document.querySelector('#movie_player');
                  if (!p || !p.setPlaybackQualityRange) return null;
                  const avail = (p.getAvailableQualityLevels
                    ? p.getAvailableQualityLevels() : [])
                    .map(q => parseInt(q)).filter(n => !isNaN(n));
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
                  return {avail, now: p.getPlaybackQuality
                    ? p.getPlaybackQuality() : null};
                }""", want)
                if res:
                    now = str(res.get("now") or "")
                    if want == "auto":
                        return "Quality set: auto (player API)."
                    if now.startswith(str(want)) or \
                            nearest_quality(want, res.get("avail") or []) \
                            and now.startswith(str(nearest_quality(
                                want, res.get("avail") or []))):
                        return f"Quality set: {now} (verified, player API)"
                # Menu fallback (exact click + aria-checked verify).
                want_s = f"{want}p" if isinstance(want, int) else "auto"
                player = page.locator("#movie_player")
                menu = page.locator(".ytp-settings-menu, .ytp-panel").last
                await player.locator(
                    "button.ytp-settings-button").first.click()
                await menu.wait_for(state="visible", timeout=5000)
                await menu.locator(".ytp-menuitem").filter(
                    has_text=re.compile(r"quality", re.I)).first.click()
                await page.wait_for_timeout(500)
                item = menu.locator(".ytp-menuitem").filter(
                    has_text=re.compile(rf"^{want_s}(\s|$)", re.I)).first
                await item.click(timeout=5000)
                await page.wait_for_timeout(600)
                await player.locator(
                    "button.ytp-settings-button").first.click()
                await menu.wait_for(state="visible", timeout=5000)
                await menu.locator(".ytp-menuitem").filter(
                    has_text=re.compile(r"quality", re.I)).first.click()
                await page.wait_for_timeout(500)
                selected = await menu.locator(
                    ".ytp-menuitem[aria-checked='true']").all_inner_texts()
                await page.keyboard.press("Escape")
                if not any(want_s in s2.lower() for s2 in selected):
                    return (f"ERROR: quality {want_s} unverified "
                            f"(selected: {selected or 'none'}).")
                return f"Quality set: {want_s} (verified, menu)"
            if a == "yt_skip":
                if not is_youtube_url(page.url or ""):
                    return "ERROR: yt_skip only works on a YouTube page."
                _cancel_auto_skip()  # no double-click race with watcher
                for _ in range(10):  # wait up to 10s for Skip to appear
                    if await _try_skip(page):
                        return "Ad skipped. 💀"
                    await page.wait_for_timeout(1000)
                return "No Skip button yet (unskippable ad or no ad)."
            if a == "yt_pause":
                if not is_youtube_url(page.url or ""):
                    return "ERROR: yt_pause only works on a YouTube page."
                want_paused = _yt_pause_intent(target, text)
                state = await page.evaluate("""async (wantPaused) => {
                  const v = document.querySelector('video');
                  if (!v) return null;
                  const goal = wantPaused === null ? !v.paused
                                                   : wantPaused;
                  if (goal && !v.paused) v.pause();
                  else if (!goal && v.paused) {
                    try { await v.play(); } catch (e) {}
                  }
                  return {paused: v.paused, t: v.currentTime};
                }""", want_paused)
                if not state:
                    return "ERROR: no video element on this page."
                if want_paused is not None and \
                        bool(state["paused"]) != want_paused:
                    return (f"ERROR: YouTube "
                            f"{'pause' if want_paused else 'play'} "
                            f"unverified (currently "
                            f"{'paused' if state['paused'] else 'playing'}).")
                return (f"YouTube paused at {_fmt_time(state['t'])} (verified)."
                        if state["paused"] else "YouTube playing (verified).")
            if a == "close_browser":
                try:
                    await _reset_browser()
                except Exception:
                    pass
                return "Grim browser closed. Local profile saved."
            return f"ERROR: unknown browser action '{a}'."
        except Exception as e:
            return f"ERROR: browser {a} failed: {_error_tail(e, 800)}"


if __name__ == "__main__":
    print(asyncio.run(snapshot()))
