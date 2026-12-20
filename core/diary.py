"""Grim daily memory diary 🧠📓 memory/YYYY-MM-DD.md
Secrets redacted broadly. Single locked writer, flushable, 0600 files.
"""
import datetime, os, re, threading

BASE = os.path.join(os.environ.get("GRIM_DATA_DIR") or
                    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "memory")  # GRIM_DATA_DIR (AppImage) else project/memory
_lock = threading.Lock()
_pending: list[threading.Thread] = []

_CTX = (r"(?:wifi|wi-fi|vault|bank|door|alarm|gate|lock|recovery|"
        r"verification|security|access|login|account|safe|garage|"
        r"building|office)")
_PATTERNS = [
    # SHARED secret contexts, REST OF LINE (multi-word values must not
    # leak their tail): code word / wifi code / vault combination /
    # api key / secret key ...  Bare value allowed for strong contexts
    # ("wifi code hunter2"); generic labels need is/:/= below.
    (re.compile(r"(?im)\b(code[ -]?word|"
                + _CTX + r"[ -](?:code|combination|combo|key)|"
                r"(?:safe|vault|lock|door|bank)[ -]combination)"
                r"(\s+(?:for|of)\s+(?:the\s+|my\s+)?[A-Za-z0-9][\w.\-]*"
                r"(?:\s+[A-Za-z0-9][\w.\-]*){0,2}?)?"
                r"([^\S\n]*(?:is\s*:?|:|=)[^\S\n]*|[^\S\n]+).+$"),
     r"\1\2: [REDACTED]"),
    # code/combination FOR a sensitive context, rest of line
    (re.compile(r"(?im)\b(code|combination|combo|key)\s+(?:for|of)\s+"
                r"(?:the\s+|my\s+)?" + _CTX +
                r"([^\S\n]*(?:is\s*:?|:|=)[^\S\n]*|[^\S\n]+).+$"),
     r"\1: [REDACTED]"),
    # generic secret labels with a separator: rest of line
    # ("api key is abc def ghi", "combination is 12 34 56",
    #  "token: abc def"). Bare "code is Python" is NOT matched.
    (re.compile(r"(?im)\b(api[ -]?key|secret[ -]?key|access[ -]?key|"
                r"private[ -]?key|secret|token|otp|pin|credentials?)"
                r"(\s+(?:for|of)\s+(?:the\s+|my\s+)?[A-Za-z0-9][\w.\-]*"
                r"(?:\s+[A-Za-z0-9][\w.\-]*){0,2}?)?"
                r"([^\S\n]*(?:is\s*:?|:|=)[^\S\n]*).+$"),
     r"\1\2\3[REDACTED]"),
    # combination/combo: separator, or for/of a sensitive context only
    # ("combination of colors is nice" stays untouched)
    (re.compile(r"(?im)\b(combination|combo)"
                r"(\s+(?:for|of)\s+(?:the\s+|my\s+)?" + _CTX + r")?"
                r"([^\S\n]*(?:is\s*:?|:|=)[^\S\n]*).+$"),
     r"\1\2\3[REDACTED]"),
    # possessive code, any value ("my code is blue falcon")
    (re.compile(r"(?im)\b(my\s+code)([^\S\n]*(?:is\s*:?|:|=)[^\S\n]*).+$"),
     r"\1\2[REDACTED]"),
    # GRIM offline recovery keys: GRIM-XXXX-XXXX-... (whole key, any case)
    (re.compile(r"(?i)\bGRIM(?:-[A-Z2-7]{4}){4,}\b"), "[REDACTED-RECOVERY-KEY]"),
    (re.compile(r"(?i)\bGRIM[ -]?[A-Z2-7]{16,}\b"), "[REDACTED-RECOVERY-KEY]"),
    # password/passphrase/passcode/pwd: redact REST OF LINE (multi-word
    # passphrases must not leak their tail after the first token)
    (re.compile(r"(?im)\b(password|passwd|passphrase|passcode|pwd)"
                r"(\s+(?:for|of)\s+(?:the\s+|my\s+)?[A-Za-z0-9][\w.\-]*"
                r"(?:\s+[A-Za-z0-9][\w.\-]*){0,2}?)?"
                r"([^\S\n]*(?:is\s*:?|:|=)[^\S\n]*).+$"),
     r"\1\2\3[REDACTED]"),
    # signed-URL params: sig / signature / x-amz-signature / etc.
    (re.compile(r"(?i)([?&#](?:sig|signature|x-amz-signature|"
                r"x-goog-signature|awsaccesskeyid|key-pair-id|policy)=)"
                r"[^&\s#]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(signature|sig)(\s*(?:is\s*:?|:|=)\s*)"
                r"[A-Za-z0-9._~%+/=-]{8,}"), r"\1\2[REDACTED]"),
    # env-style: GROQ_API_KEY=x / export AWS_SECRET_ACCESS_KEY = "x" /
    # "OPENAI_API_KEY": "x" -- secret word must be a whole _-segment,
    # so shipping_address= / opinion= are NOT touched.
    (re.compile(r"(?i)(?<![A-Za-z0-9_])((?:export\s+)?[\"']?(?:[A-Za-z0-9]+_)*"
                r"(?:API_KEY|APIKEY|SECRET_KEY|ACCESS_KEY|PRIVATE_KEY|SECRET|"
                r"TOKEN|PASSWORD|PASSWD|PASSPHRASE|PASSCODE|CREDENTIALS?|"
                r"AUTH|OTP|PIN|WIFI)(?:_[A-Za-z0-9]+)*[\"']?\s*[:=]\s*)"
                r"(\"[^\"]*\"|'[^']*'|\S+)"), r"\1[REDACTED]"),
    # "password for wifi is X" / "api key for groq is X" / "code for bank: X"
    (re.compile(r"(?i)\b(password|passphrase|passcode|api[_ -]?key|"
                r"secret(?:[_ -]?key)?|access[_ -]?token|auth[_ -]?token|"
                r"token|otp|pin|verification code|security code|code|"
                r"credentials?)\s+(?:for|of)\s+(?:the\s+|my\s+)?"
                r"[A-Za-z0-9][\w.\-]*(?:\s+[A-Za-z0-9][\w.\-]*){0,2}?\s*"
                r"(?:is\s*:?|:|=)\s*(\"[^\"]*\"|'[^']*'|\S+)"),
     r"\1: [REDACTED]"),
    # card numbers (grouped or bare 13-19 digits) + labelled card/cvv
    (re.compile(r"(?i)\b(credit card|debit card|card(?:\s+number)?|cvv|cvc)"
                r"(\s*(?:is\s*:?|:|=)\s*|\s+)([0-9][0-9 \-]{2,}[0-9]|\S+)"),
     r"\1: [REDACTED]"),
    (re.compile(r"\b(?:\d{4}[ \-]){3}\d{4}\b|\b\d{13,19}\b"),
     "[REDACTED-CARD]"),
    # codes: "verification code: A1B2C3", "my code 1234", "otp 123456"
    (re.compile(r"(?i)\b(verification code|security code|one[- ]?time code|"
                r"2fa code|otp|pin|code)(\s*(?:is\s*:?|:|=)\s*|\s+)"
                r"((?=[A-Za-z0-9]*\d)[A-Za-z0-9]{4,10})\b"),
     r"\1: [REDACTED]"),
    (re.compile(r"\b(gsk_|sk-|xai-|AIza|ghp_|github_pat_)[A-Za-z0-9_\-]{8,}\b"),
     "[REDACTED-KEY]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[REDACTED-PEM]"),
    (re.compile(r"(?i)\b(authorization\s*:\s*)\S+(?:\s+\S+)?"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(cookie\s*:\s*).+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)([?&#](?:access_token|auth|token|api[_-]?key|key|password|secret|session|sig|signature)=)[^&\s#]+"), r"\1[REDACTED]"),
    (re.compile(r"\b(AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]+)\b"), "[REDACTED-KEY]"),
    (re.compile(r"(?i)\b\S+(?:\s+\S+){0,3}?\s+is my (password|passphrase|otp|pin|secret|code[ -]?word|wifi code|vault code|combination|api[ -]?key)\b"), "[REDACTED] is my \\1"),
    (re.compile(r"(?i)\b(code|pin|otp) is \d{4,8}\b"), r"\1 is [REDACTED]"),
    # key = value / key: value / "key": "value" / key is value / key value
    (re.compile(r"(?i)\b(password|passwd|pwd|passcode|passphrase|api[_ -]?key|secret(?:[_ -]?key)?|"
                r"access[_ -]?key|private[_ -]?key|auth[_ -]?token|access[_ -]?token|token|otp|"
                r"one[- ]?time code|verification code|2fa code|pin|credentials?|cookie|session[_ -]?id)"
                r"(\s+code)?([\"']?\s*(?:is\s*:|:\s*is|is|:|=)\s*[\"']?|\s+)(\"[^\"]*\"|'[^']*'|\S+)"), r"\1: [REDACTED]"),
    (re.compile(r"(?i)\b(authorization\s*:\s*)(bearer|basic|token)\s+\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{8,}"), r"\1 [REDACTED]"),
    (re.compile(r"([a-z][a-z0-9+.\-]*://)[^/@\s:]+:[^/@\s]+@"), r"\1[REDACTED]@"),
    (re.compile(r"(?i)([?&](?:auth|token|api[_-]?key|password|secret)=)[^&\s]+"), r"\1[REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}\b"), "[REDACTED-JWT]"),
    (re.compile(r"\b(ghp|gho|github_pat|sk|AIza)[A-Za-z0-9_\-]{12,}\b"), "[REDACTED-KEY]"),
    (re.compile(r"(?i)(sshpass\s+-p\s+)\S+"), r"\1[REDACTED]"),
]

def redact(text) -> str:
    out = str(text or "")[:20000]
    for pat, repl in _PATTERNS:
        out = pat.sub(repl, out)
    return out

# THE shared secret classifier: memory, agent transcript/assistant
# checks and diary all use this one definition, so a context added
# here (code word, wifi code, combination, api key, ...) is refused
# / redacted everywhere at once. A bare strong-context phrase with
# no value yet ("what is the wifi code") also counts: the NEXT
# utterance is likely the value.
_SECRET_PHRASE = re.compile(
    r"(?i)\b(code[ -]?word|" + _CTX +
    r"[ -](?:code|combination|combo)|"
    r"(?:api|secret|access|private|recovery)[ -]?key|"
    r"password|passphrase|passcode|otp|"
    r"verification code|security code)\b")

def looks_secret(text) -> bool:
    """True if text carries (or is asking about) a secret value."""
    raw = str(text or "")[:20000]
    if not raw.strip():
        return False
    return redact(raw) != raw or bool(_SECRET_PHRASE.search(raw))

def forget_term(term) -> int:
    """Forget-sync for the diary: replace every occurrence of term
    in diary files with [FORGOTTEN]. Flushes queued writes first so
    a just-logged line cannot resurrect the forgotten fact.
    Returns files changed. Symlinks are never followed."""
    term = str(term or "").strip()
    if len(term) < 3:
        return 0
    flush()
    changed = 0
    with _lock:
        if os.path.islink(BASE) or not os.path.isdir(BASE):
            return 0
        for name in os.listdir(BASE):
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}\.md", name):
                continue
            path = os.path.join(BASE, name)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    data = f.read()
            except OSError:
                continue
            if term.lower() not in data.lower():
                continue
            new = re.sub(re.escape(term), "[FORGOTTEN]", data,
                         flags=re.I)
            tmp = path + ".forget-tmp"
            try:
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC
                             | getattr(os, "O_NOFOLLOW", 0), 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(new)
                os.replace(tmp, path)
                changed += 1
            except OSError:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    return changed

def _path(day=None) -> str:
    day = day or datetime.date.today()
    return os.path.join(BASE, f"{day.isoformat()}.md")

def _write(kind: str, text: str) -> None:
    kind = re.sub(r"[^A-Za-z0-9_\- ]", "", str(kind or "note"))[:30] or "note"
    text = redact(text).replace("\r", " ").replace("\n", " ").strip()[:500]
    if not text:
        return
    with _lock:
        if os.path.islink(BASE):
            raise OSError("diary directory is a symlink; refusing to write")
        os.makedirs(BASE, mode=0o700, exist_ok=True)
        path = _path()
        if os.path.islink(path):
            raise OSError("diary file is a symlink; refusing to append")
        header = ""
        if not os.path.exists(path) or os.path.getsize(path) == 0:
            header = f"# Grim Diary — {datetime.date.today().isoformat()} 💀\n\n"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND
                     | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(f"{header}- **{datetime.datetime.now():%H:%M}** [{kind}] {text}\n")

import queue as _queue
_q: _queue.Queue = _queue.Queue(maxsize=4096)
_writer = None
def _loop():
    while True:
        item = _q.get()
        if item is None:
            _q.task_done(); return
        try: _write(*item)
        except Exception: pass
        _q.task_done()
def log(kind: str, text: str) -> None:
    global _writer
    if _writer is None or not _writer.is_alive():
        _writer = threading.Thread(target=_loop, daemon=True); _writer.start()
    try: _q.put_nowait((kind, text))
    except _queue.Full: pass
def flush() -> None:
    try: _q.join()
    except Exception: pass

# ---- Day-2: tool entries log lengths, never typed content ----------
_MASKED_KEYS = {"text", "text_to_type", "content", "value", "query",
                "task", "password"}
_ERROR_PREFIXES = ("ERROR", "BLOCKED", "FAILED", "❌", "Vault error",
                   "Vault not set up", "Web research failed", "Could not",
                   "Conversion failed", "Wrong password",
                   "Fingerprint unlock failed", "Unknown",
                   "File not found", "Brave not found",
                   "No window matching", "Update check failed",
                   "Refused", "Nothing", "None")

def failure_reason(result, limit: int = 120) -> str:
    """Short redacted reason from a tool result (first line, prefix
    stripped). FAILED diary entries always carry this."""
    text = str(result or "").strip()
    if not text:
        return "no result returned"
    first = text.splitlines()[0].strip()
    first = re.sub(r"^(ERROR|FAILED|BLOCKED|❌)\s*:?\s*", "", first)
    first = redact(first).replace("\r", " ").strip()
    return first[:limit] + ("…" if len(first) > limit else "")

def format_tool_entry(tool: str, args: dict | None = None,
                      result=None) -> str:
    """One diary line for a tool call. Typed/stored text is logged as
    '<N chars>' only; key_combo and target_window are logged as
    themselves (never confused with each other); failures get
    'FAILED: ... — reason: <short reason>'."""
    a = args if isinstance(args, dict) else {}
    action = str(a.get("action") or "").strip().lower()
    parts = [str(tool)]
    if action:
        parts.append(action)
    for key in ("key_combo", "target_window", "target", "dest", "path"):
        value = a.get(key)
        if value not in ("", None):
            # legacy key action: target WAS the combo; log it as such
            label = "key_combo" if (key == "target" and action == "key"
                                    and not a.get("key_combo")) else key
            parts.append(f"{label}={redact(str(value))[:80]}")
    for key in ("text_to_type", "text", "content", "value", "query",
                "task"):
        value = a.get(key)
        if value not in ("", None):
            parts.append(f"{key}=<{len(str(value))} chars>")
            break  # one content field is enough; never the content
    if action in ("clipboard_set", "copy_to_clipboard", "copy_text"):
        verified = "verified" in str(result or "").lower() and \
            not str(result or "").strip().startswith(_ERROR_PREFIXES)
        parts.append(f"verified={str(verified).lower()}")
    entry = " ".join(parts)
    text = str(result or "")
    if text.startswith(("CONFIRM_REQUIRED", "PASSWORD_REQUIRED")):
        return f"NOT RUN (waiting for Mirza): {entry}"
    if result is None or text.strip().startswith(_ERROR_PREFIXES):
        return f"FAILED: {entry} — reason: {failure_reason(result)}"
    return entry

def log_tool_result(kind: str, tool: str, args: dict | None = None,
                    result=None) -> None:
    log(kind, format_tool_entry(tool, args, result))

def today() -> str:
    path = _path()
    if os.path.islink(BASE) or os.path.islink(path):
        return "ERROR: diary is a symlink; refusing to read it."
    if not os.path.isfile(path):
        return "No diary entries today yet."
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            data = f.read()
    except OSError:
        return "No diary entries today yet."
    return redact(data[-3000:]) or "No diary entries today yet."

def search(query: str, days: int = 30) -> str:
    q = str(query or "").strip()
    if not q:
        return "ERROR: empty diary search query."
    if os.path.islink(BASE):
        return "ERROR: diary directory is a symlink; refusing to read it."
    if not os.path.isdir(BASE):
        return "No diary yet."
    try:
        days = max(1, min(int(days), 365))
    except (TypeError, ValueError):
        days = 30
    names = [n for n in sorted(os.listdir(BASE), reverse=True)
             if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.md", n)][:days]
    hits = []
    for name in names:
        path = os.path.join(BASE, name)
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if q.lower() in line.lower():
                        hits.append(f"{name}: {redact(line.strip())}")
                        if len(hits) >= 20:
                            return "\n".join(hits)
        except OSError:
            continue
    return "\n".join(hits) or f"No diary entry about: {q}"
