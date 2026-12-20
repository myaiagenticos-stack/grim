"""Grim ENV config 💀🔑 one place for API keys, no folder hunting.

Mirza pastes keys once in the Island ENV dialog (or tray menu);
they land in ~/.config/grim/.env (0600, atomic write) and every
Grim process loads that file FIRST, then the project-root .env as
fallback (first value wins, real environment always wins over both
when the caller uses load_env_files(override=False) semantics via
os.environ.setdefault). Values are never logged, never returned
unmasked, and validation errors name the field, never the value.
"""
import os
import re
import tempfile
from pathlib import Path

KEYS = ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET",
        "GOOGLE_API_KEY")
# Optional feature keys: empty = feature off, never blocks saving
# the required four. Mirza pastes them in the same ENV dialog.
OPTIONAL_KEYS = ("OPENWEATHER_API_KEY", "GMAIL_ADDRESS",
                 "GMAIL_APP_PASSWORD")
ALL_KEYS = KEYS + OPTIONAL_KEYS
_PLACEHOLDERS = {"", "xxx", "changeme", "change-me", "placeholder",
                 "your-api-key", "your_api_key", "your-key", "todo",
                 "paste-here", "replace-me", "example"}
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")


def config_env_path() -> Path:
    """~/.config/grim/.env — resolved fresh from $HOME every call."""
    home = os.environ.get("HOME", "").strip() or os.path.expanduser("~")
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg else Path(home) / ".config"
    return base / "grim" / ".env"


def parse_env_text(text: str) -> dict:
    """Parse KEY=value lines (quotes stripped, comments ignored).
    Never executes anything — a hostile .env is inert data."""
    out = {}
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = _LINE.match(line)
        if not m:
            continue
        key, value = m.group(1), m.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] \
                and value[0] in "\"'":
            value = value[1:-1]
        out[key] = value
    return out


def read_env_file(path) -> dict:
    try:
        return parse_env_text(Path(path).read_text(
            encoding="utf-8", errors="replace"))
    except OSError:
        return {}


def validate_env(values: dict) -> list:
    """Return a list of human errors (field names only, no values).
    Empty list = ready to save/start."""
    errors = []
    for key in KEYS:
        value = str((values or {}).get(key, "") or "").strip()
        if value.lower() in _PLACEHOLDERS:
            errors.append(f"{key} khaali hai — real value paste karo")
            continue
        if any(c in value for c in " \t\r\n"):
            errors.append(f"{key} mein spaces hain — poori value "
                          "ek line mein paste karo")
            continue
        if key == "LIVEKIT_URL" and not value.startswith(
                ("ws://", "wss://")):
            errors.append("LIVEKIT_URL ws:// ya wss:// se start "
                          "hona chahiye")
        elif key != "LIVEKIT_URL" and len(value) < 8:
            errors.append(f"{key} bohot chhota lag raha hai — "
                          "poori key paste karo")
    # Optional keys: validate only when present (empty = feature off).
    for key in OPTIONAL_KEYS:
        value = str((values or {}).get(key, "") or "").strip()
        if not value or value.lower() in _PLACEHOLDERS:
            continue
        if key == "GMAIL_ADDRESS":
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
                errors.append("GMAIL_ADDRESS sahi email nahi lag raha")
        elif key == "GMAIL_APP_PASSWORD":
            if len(value.replace(" ", "")) < 8:
                errors.append("GMAIL_APP_PASSWORD bohot chhota hai — "
                              "16-char App Password paste karo")
        elif any(c in value for c in " \t\r\n") or len(value) < 8:
            errors.append(f"{key} sahi nahi lag raha — poori key "
                          "ek line mein paste karo")
    gmail = str((values or {}).get("GMAIL_ADDRESS", "") or "").strip()
    gpass = str((values or {}).get("GMAIL_APP_PASSWORD", "") or "").strip()
    if bool(gmail) != bool(gpass):
        errors.append("Gmail ke liye GMAIL_ADDRESS aur "
                      "GMAIL_APP_PASSWORD dono chahiye")
    return errors


def mask(value: str) -> str:
    """Display-safe mask: first 4 + bullets + last 2, or 'not set'."""
    v = str(value or "").strip()
    if not v:
        return "not set"
    if len(v) <= 8:
        return "••••"
    return f"{v[:4]}••••{v[-2:]}"


def masked_status(values: dict) -> dict:
    out = {}
    for k in ALL_KEYS:
        v = str((values or {}).get(k, "") or "").strip()
        # Passwords/secrets: full mask, not even first/last chars.
        out[k] = ("••••••••" if v else "not set") if (
            "PASSWORD" in k or "SECRET" in k) else mask(v)
    return out


def save_env(values: dict, path=None) -> Path:
    """Validate then atomically write ~/.config/grim/.env 0600.
    Raises ValueError with field-name errors; never writes partial
    or invalid config, never logs a value."""
    errors = validate_env(values)
    if errors:
        raise ValueError("; ".join(errors))
    path = Path(path) if path else config_env_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    body = ("# Grim API keys — Island ENV dialog se saved. "
            "Share mat karo.\n"
            + "".join(f"{k}={str(values[k]).strip()}\n" for k in KEYS)
            + "".join(f"{k}={str(values[k]).strip()}\n"
                      for k in OPTIONAL_KEYS
                      if str(values.get(k, "") or "").strip()))
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=".env.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(body)
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def load_env_files(project_dir=None, environ=None) -> dict:
    """Load ~/.config/grim/.env FIRST, project .env second.
    Existing environment values always win (setdefault semantics).
    Returns the merged file values (for status checks)."""
    env = os.environ if environ is None else environ
    merged = {}
    paths = [config_env_path()]
    if project_dir:
        paths.append(Path(project_dir) / ".env")
    for path in paths:
        for key, value in read_env_file(path).items():
            merged.setdefault(key, value)
            env.setdefault(key, value)
    return merged


def env_ready(project_dir=None) -> tuple:
    """(ready_bool, errors) from config file + project .env +
    current environment, without mutating anything."""
    values = {}
    if project_dir:
        values.update(read_env_file(Path(project_dir) / ".env"))
    values.update(read_env_file(config_env_path()))
    for key in KEYS:
        if os.environ.get(key, "").strip():
            values[key] = os.environ[key]
    if not values.get("GOOGLE_API_KEY") \
            and os.environ.get("GEMINI_API_KEY", "").strip():
        values["GOOGLE_API_KEY"] = os.environ["GEMINI_API_KEY"]
    errors = validate_env(values)
    return (not errors, errors)


def refresh_optional_keys(environ=None) -> dict:
    """Re-read optional feature keys from config .env into environ
    (ENV dialog save bina restart ke weather/Gmail mein kaam kare).
    Required keys untouched; values never logged."""
    env = os.environ if environ is None else environ
    values = read_env_file(config_env_path())
    for k in OPTIONAL_KEYS:
        if values.get(k, "").strip():
            env[k] = values[k].strip()
    return {k: mask(env.get(k, "")) for k in OPTIONAL_KEYS}
