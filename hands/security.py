"""Grim security hands 🔐🛡️ Users, privacy, boot and audit status.

One entry point: action(action, target="", text="") -> str.

Contract (same spirit as hands/system_api.py):
- READ_ONLY actions never mutate; CONFIRM_ACTIONS must be confirmed
  by Grim's single permission gate first -- needs_confirm(action).
- Absent tool/service is graceful: read-only -> "SKIP: ... not
  available ...", mutating -> "ERROR: ... not available ...".
  Never a fake success.
- Every command is an argv list, no shell. Targets are validated
  before any command runs; injection is rejected.
- Outputs are short human summaries, capped at 1200 chars.
- Privacy toggles verify by reading the gsettings value back.
- NEVER passwords: user_create / user_delete / password_change are
  in CONFIRM_ACTIONS but are manual-only by design (honest Partial):
  Grim never creates/deletes users and never types, reads or stores
  a password. ssh_keys_list reports key file NAMES only and never
  opens any key file. No /etc/shadow, ever.
- _runner(cmd, timeout) -> (rc, out, err) is module-level and
  patchable for tests; default is subprocess, list-only, timeout.
"""
import getpass
import os
import re
import subprocess

ACTIONS = (
    "security_status", "users_list", "groups_list", "user_info",
    "polkit_info", "apparmor_status", "secureboot_status",
    "keyring_status", "privacy_status",
    "privacy_camera", "privacy_mic", "privacy_location",
    "security_updates", "ssh_keys_list", "firewall_status_ref",
    "luks_info", "session_security", "audit_recent",
    "user_create", "user_delete", "password_change",
)

READ_ONLY = frozenset({
    "security_status", "users_list", "groups_list", "user_info",
    "polkit_info", "apparmor_status", "secureboot_status",
    "keyring_status", "privacy_status", "security_updates",
    "ssh_keys_list", "firewall_status_ref", "luks_info",
    "session_security", "audit_recent",
})

# Caller must confirm (Grim gate) before running these.
CONFIRM_ACTIONS = frozenset({
    "privacy_camera", "privacy_mic", "privacy_location",
    "user_create", "user_delete", "password_change",
})

# Exact manual-only reason (honest Partial, never fake it).
MANUAL_ONLY_REASON = (
    "manual-only: Grim never creates or deletes users and never "
    "types, reads or stores passwords. Do it yourself so the "
    "password is only ever typed by you: Settings > Users, or in "
    "a terminal: sudo adduser <name> / sudo userdel <name> / passwd"
)
MANUAL_ONLY = frozenset({"user_create", "user_delete",
                         "password_change"})

_MAX_LEN = 1200
_MAX_ITEMS = 20


def needs_confirm(action) -> bool:
    """True if the caller must get user confirmation first."""
    return str(action or "").strip().lower() in CONFIRM_ACTIONS


# --- injectable runner -------------------------------------------------
def _default_runner(cmd, timeout):
    env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")}
    try:
        r = subprocess.run(list(cmd), capture_output=True, text=True,
                           timeout=timeout, env=env)
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: command not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{cmd[0]}: timed out after {timeout}s"
    except OSError as e:
        return 126, "", f"{cmd[0]}: {e}"
    return r.returncode, r.stdout or "", r.stderr or ""


_runner = _default_runner  # patchable in tests


def _run(cmd, timeout=15):
    rc, out, err = _runner(list(cmd), timeout)
    return int(rc), out or "", err or ""


# --- helpers -----------------------------------------------------------
def _cap(s, limit=_MAX_LEN):
    s = (s or "").strip()
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


_ABSENT = re.compile(
    r"command not found|no such file or directory|namehasnoowner|"
    r"serviceunknown|not activatable|no such interface|"
    r"failed to connect|connection refused|the name .* was not "
    r"provided|unknown interface|object does not exist|"
    r"no such object path|not supported|no such schema|"
    r"no such key|is not installed|efi variables are not supported",
    re.I)


def _is_absent(rc, out, err):
    return rc == 127 or bool(_ABSENT.search(f"{out}\n{err}"))


def _fail(label, rc, out, err, read_only):
    detail = _cap((err or out or "").strip().splitlines()[0]
                  if (err or out or "").strip() else f"exit {rc}", 300)
    if _is_absent(rc, out, err):
        if read_only:
            return f"SKIP: {label} not available on this system ({detail})"
        return f"ERROR: {label} not available on this system ({detail})"
    return f"ERROR: {label} failed (exit {rc}): {detail}"


def _items(lines, total=None):
    lines = list(lines)
    total = len(lines) if total is None else total
    body = "\n".join(lines[:_MAX_ITEMS])
    if total > _MAX_ITEMS:
        body += f"\n… and {total - _MAX_ITEMS} more"
    return body


_USERNAME = re.compile(r"[a-z_][a-z0-9_\-]{0,31}")


def _bad(kind, target):
    return _cap(f"ERROR: invalid {kind} target {str(target)[:80]!r} "
                "(rejected, nothing run)")


def _current_user():
    name = os.environ.get("USER") or ""
    if not _USERNAME.fullmatch(name):
        try:
            name = getpass.getuser()
        except Exception:
            name = ""
    return name if _USERNAME.fullmatch(name or "") else ""


# --- users / groups (never the password field, never shadow) ----------
def _users_list():
    rc, out, err = _run(["getent", "passwd"])
    if rc != 0:
        return _fail("user list (getent passwd)", rc, out, err,
                     read_only=True)
    humans, system = [], 0
    for line in out.splitlines():
        parts = line.split(":")
        if len(parts) < 7 or not parts[2].isdigit():
            continue
        name, uid, shell = parts[0], int(parts[2]), parts[6]
        # parts[1] is the password placeholder: never shown.
        if uid == 0 or uid >= 1000:
            humans.append(f"{name} (uid {uid}, shell {shell})")
        else:
            system += 1
    if not humans:
        return "👥 Users: no human users reported by getent."
    return _cap(f"👥 Users ({len(humans)} human, {system} system):\n"
                + _items(humans))


def _groups_list():
    rc, out, err = _run(["getent", "group"])
    if rc != 0:
        return _fail("group list (getent group)", rc, out, err,
                     read_only=True)
    shown, total = [], 0
    interesting = {"sudo", "adm", "admin", "docker", "wheel",
                   "systemd-journal", "lpadmin"}
    for line in out.splitlines():
        parts = line.split(":")
        if len(parts) < 4 or not parts[2].isdigit():
            continue
        total += 1
        name, gid, members = parts[0], int(parts[2]), parts[3]
        if gid >= 1000 or name in interesting or members:
            shown.append(f"{name} (gid {gid})"
                         + (f": {members}" if members else ""))
    if not shown:
        return f"👥 Groups: {total} system groups, none with members."
    return _cap(f"👥 Groups ({total} total, showing relevant):\n"
                + _items(shown))


def _user_info(target):
    user = str(target or "").strip() or _current_user()
    if not _USERNAME.fullmatch(user or ""):
        return _bad("username", target)
    rc, out, err = _run(["id", user])
    if rc != 0:
        if re.search(r"no such user", f"{out}{err}", re.I):
            return f"ERROR: no such user {user!r}"
        return _fail(f"user info for {user} (id)", rc, out, err,
                     read_only=True)
    uid = re.search(r"uid=(\d+)\(([^)]+)\)", out)
    groups = re.findall(r"\d+\(([^)]+)\)",
                        out.split("groups=", 1)[1]) \
        if "groups=" in out else []
    parts = [f"user: {user}",
             f"uid: {uid.group(1) if uid else '?'}"]
    if groups:
        parts.append("groups: " + ", ".join(groups[:12]))
    rc2, pw, _ = _run(["getent", "passwd", user])
    if rc2 == 0:
        fields = pw.strip().split(":")
        if len(fields) >= 7:  # name:x:uid:gid:gecos:home:shell
            parts.append(f"home: {fields[5]}")
            parts.append(f"shell: {fields[6]}")
    return _cap("👤 " + "; ".join(parts))


# --- polkit / apparmor / secure boot / keyring -------------------------
def _polkit_info():
    rc, out, err = _run(["pkaction"], timeout=30)
    if rc != 0:
        return _fail("polkit (pkaction)", rc, out, err, read_only=True)
    actions = [l.strip() for l in out.splitlines() if l.strip()]
    rc2, state, _ = _run(["systemctl", "is-active", "polkit.service"])
    state = state.strip() or "unknown"
    return _cap(f"🛂 polkit: service {state}; "
                f"{len(actions)} registered actions"
                + (f" (e.g. {', '.join(actions[:3])})" if actions
                   else "") + ".")


def _apparmor_status():
    rc, out, err = _run(["aa-status"], timeout=30)
    text = f"{out}\n{err}"
    if re.search(r"apparmor (module is )?not loaded|"
                 r"not enabled", text, re.I):
        return "🛡️ AppArmor: not loaded/enabled on this system."
    if rc == 0:
        loaded = re.search(r"(\d+) profiles are loaded", out)
        enforced = re.search(r"(\d+) profiles are in enforce mode", out)
        complain = re.search(r"(\d+) profiles are in complain mode", out)
        parts = []
        if loaded:
            parts.append(f"{loaded.group(1)} profiles loaded")
        if enforced:
            parts.append(f"{enforced.group(1)} enforce")
        if complain:
            parts.append(f"{complain.group(1)} complain")
        return _cap("🛡️ AppArmor: enabled"
                    + (f" ({'; '.join(parts)})" if parts else "")
                    + ".")
    if re.search(r"permission|must be root|access denied", text, re.I):
        rc2, state, _ = _run(["systemctl", "is-active",
                              "apparmor.service"])
        if rc2 == 0 and state.strip() == "active":
            return ("🛡️ AppArmor: service active; profile details "
                    "need root (aa-status refused), so Grim cannot "
                    "list them.")
        return ("ERROR: AppArmor details need root (aa-status "
                "refused) and the service state is unreadable.")
    return _fail("AppArmor (aa-status)", rc, out, err, read_only=True)


def _secureboot_status():
    rc, out, err = _run(["mokutil", "--sb-state"], timeout=30)
    text = f"{out}\n{err}"
    if re.search(r"secureboot enabled", text, re.I):
        return "🔏 Secure Boot: enabled."
    if re.search(r"secureboot disabled", text, re.I):
        return "🔏 Secure Boot: disabled."
    if rc != 0:
        return _fail("Secure Boot (mokutil)", rc, out, err,
                     read_only=True)
    return _cap("🔏 Secure Boot: " + (out.strip() or "unknown state"))


def _keyring_status():
    rc, out, err = _run(["busctl", "--user", "status",
                         "org.freedesktop.secrets"], timeout=30)
    if rc != 0:
        return _fail("keyring (org.freedesktop.secrets via busctl)",
                     rc, out, err, read_only=True)
    pid = re.search(r"PID=(\d+)", out)
    comm = re.search(r"Comm=(\S+)", out)
    return _cap("🔑 Keyring: Secret Service available"
                + (f" ({comm.group(1)}" if comm else "")
                + (f", pid {pid.group(1)}" if pid else "")
                + (")" if comm else "")
                + ". Grim never reads stored secrets.")


# --- privacy (GNOME gsettings) ------------------------------------------
_PRIVACY_KEYS = {
    "camera": ("org.gnome.desktop.privacy", "disable-camera"),
    "mic": ("org.gnome.desktop.privacy", "disable-microphone"),
    "location": ("org.gnome.system.location", "enabled"),
}


def _gsettings_get(schema, key):
    rc, out, err = _run(["gsettings", "get", schema, key])
    if rc != 0:
        return None, (rc, out, err)
    value = out.strip().lower()
    if value in ("true", "false"):
        return value == "true", None
    return None, (rc, out, err or f"unexpected value {out.strip()!r}")


def _privacy_status():
    labels = {"camera": ("camera", True), "mic": ("microphone", True),
              "location": ("location", False)}
    parts, failures = [], []
    for name, (schema, key) in _PRIVACY_KEYS.items():
        value, fail = _gsettings_get(schema, key)
        if value is None:
            failures.append((name, fail))
            continue
        label, inverted = labels[name]  # disable-* keys are inverted
        enabled = (not value) if inverted else value
        parts.append(f"{label}: {'on' if enabled else 'off'}")
    if not parts:
        rc, out, err = failures[0][1]
        return _fail("privacy settings (gsettings)", rc, out, err,
                     read_only=True)
    suffix = (f" ({', '.join(n for n, _ in failures)} unreadable)"
              if failures else "")
    return _cap("🕵️ Privacy — " + "; ".join(parts) + suffix + ".")


def _privacy_toggle(kind, target, text):
    """target/text: on|off|enable|disable|true|false, empty = toggle.
    For camera/mic 'on' means the device is allowed (disable=false);
    for location 'on' means location enabled=true. Verified."""
    schema, key = _PRIVACY_KEYS[kind]
    inverted = kind in ("camera", "mic")
    want = str(text or target or "").strip().lower()
    if want in ("on", "enable", "enabled", "true", "allow"):
        desired_enabled = True
    elif want in ("off", "disable", "disabled", "false", "block"):
        desired_enabled = False
    elif want in ("", "toggle"):
        current, fail = _gsettings_get(schema, key)
        if current is None:
            rc, out, err = fail
            return _fail(f"privacy {kind} (gsettings)", rc, out, err,
                         read_only=False)
        desired_enabled = current if inverted else not current
        # current is the raw key value; enabled = not raw (inverted)
        # so toggling enabled == raw when inverted, else not raw.
    else:
        return _bad(f"privacy {kind} value (on/off/toggle)",
                    text or target)
    raw = (not desired_enabled) if inverted else desired_enabled
    rc, out, err = _run(["gsettings", "set", schema, key,
                         "true" if raw else "false"])
    if rc != 0:
        return _fail(f"privacy {kind} (gsettings set)", rc, out, err,
                     read_only=False)
    read_back, fail = _gsettings_get(schema, key)  # verify
    if read_back is None:
        rc, out, err = fail
        return _fail(f"privacy {kind} verify (gsettings get)", rc,
                     out, err, read_only=False)
    if read_back != raw:
        return (f"ERROR: privacy {kind} change did not stick — "
                f"{schema} {key} reads back "
                f"{str(read_back).lower()}, wanted "
                f"{str(raw).lower()}.")
    label = {"camera": "Camera", "mic": "Microphone",
             "location": "Location"}[kind]
    return (f"🕵️ {label} {'enabled (on)' if desired_enabled else 'disabled (off)'} "
            f"via {schema} {key} (verified).")


# --- updates / ssh / firewall / luks / session / audit ------------------
def _security_updates():
    rc, out, err = _run(["apt", "list", "--upgradable"], timeout=60)
    if rc != 0:
        return _fail("security updates (apt list)", rc, out, err,
                     read_only=True)
    pkgs, total = [], 0
    for line in out.splitlines():
        m = re.match(r"([^/\s]+)/(\S+)\s+(\S+)", line)
        if not m or "Listing" in line:
            continue
        total += 1
        if "security" in m.group(2):
            pkgs.append(f"{m.group(1)} {m.group(3)}")
    if not pkgs:
        return _cap(f"📦 Security updates: none pending "
                    f"({total} non-security updates pending; based "
                    "on local apt lists).")
    return _cap(f"📦 Security updates pending ({len(pkgs)} of "
                f"{total} updates; local apt lists):\n"
                + _items(pkgs))


_SSH_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}")


def _ssh_keys_list():
    """File NAMES in ~/.ssh only. Key files are never opened."""
    ssh_dir = os.path.join(os.path.expanduser("~"), ".ssh")
    try:
        names = sorted(os.listdir(ssh_dir))
    except FileNotFoundError:
        return ("SKIP: ssh keys not available on this system "
                "(no ~/.ssh directory)")
    except OSError as e:
        return f"ERROR: cannot list ~/.ssh ({e})"
    rows = []
    for name in names:
        if not _SSH_NAME.fullmatch(name):
            continue  # never echo weird filenames
        if name.endswith(".pub"):
            kind = "public key"
        elif name in ("known_hosts", "known_hosts.old"):
            kind = "known hosts"
        elif name in ("config", "authorized_keys", "environment"):
            kind = name
        elif name.startswith(("id_", "identity")) or \
                name.endswith((".pem", ".key")):
            kind = "private key (contents never read)"
        else:
            kind = "file"
        rows.append(f"{name} — {kind}")
    if not rows:
        return "🔑 SSH: ~/.ssh exists but holds no key files."
    return _cap(f"🔑 SSH files ({len(rows)}, names only):\n"
                + _items(rows))


def _firewall_status_ref():
    """Reference/status only: Grim never changes firewall rules here."""
    rc, out, err = _run(["ufw", "status"], timeout=30)
    text = f"{out}\n{err}"
    if re.search(r"permission|must be root|need to be root|"
                 r"access denied", text, re.I) and rc != 0:
        return ("ERROR: firewall status needs root (ufw refused). "
                "Run: sudo ufw status")
    if rc != 0:
        return _fail("firewall (ufw status)", rc, out, err,
                     read_only=True)
    status = re.search(r"Status:\s*(\S+)", out)
    rules = [l.strip() for l in out.splitlines()
             if re.search(r"\b(ALLOW|DENY|REJECT|LIMIT)\b", l)]
    head = f"🧱 Firewall (ufw): {status.group(1) if status else 'unknown'}"
    if status and status.group(1).lower() == "inactive":
        return head + " — no ufw filtering active."
    if not rules:
        return head + ", no rules listed."
    return _cap(head + f", {len(rules)} rules:\n" + _items(rules))


def _luks_info():
    rc, out, err = _run(["lsblk", "--noheadings", "-o",
                         "NAME,FSTYPE,SIZE,MOUNTPOINTS"], timeout=30)
    if rc != 0:
        return _fail("LUKS info (lsblk)", rc, out, err, read_only=True)
    rows = []
    for line in out.splitlines():
        if "crypto_LUKS" in line:
            fields = line.split()
            name = fields[0].lstrip("├└─│ ")
            size = fields[2] if len(fields) > 2 else "?"
            rows.append(f"{name} — LUKS encrypted, {size}")
        elif re.search(r"\bcrypt\b", line):
            fields = line.split()
            mount = fields[3] if len(fields) > 3 else ""
            rows.append(f"{fields[0].lstrip('├└─│ ')} — unlocked "
                        f"LUKS mapping"
                        + (f" mounted at {mount}" if mount else ""))
    if not rows:
        return "💾 LUKS: no LUKS-encrypted volumes found (lsblk)."
    return _cap(f"💾 LUKS volumes ({len(rows)}):\n" + _items(rows))


def _session_security():
    session = os.environ.get("XDG_SESSION_ID", "").strip()
    session_type = os.environ.get("XDG_SESSION_TYPE", "").strip()
    if session.isdigit():
        rc, out, err = _run(
            ["loginctl", "show-session", session, "-p", "Type",
             "-p", "State", "-p", "LockedHint", "-p", "Remote",
             "-p", "Active", "-p", "Name"], timeout=30)
        if rc != 0:
            return _fail("session security (loginctl)", rc, out, err,
                         read_only=True)
        props = dict(re.findall(r"^(\w+)=(.*)$", out, re.M))
        parts = [f"user: {props.get('Name', '?')}",
                 f"type: {props.get('Type', session_type or '?')}",
                 f"state: {props.get('State', '?')}",
                 f"locked: {props.get('LockedHint', '?')}",
                 f"remote: {props.get('Remote', '?')}"]
        return _cap("🔐 Session — " + "; ".join(parts) + ".")
    rc, out, err = _run(["loginctl", "list-sessions", "--no-legend"],
                        timeout=30)
    if rc != 0:
        return _fail("session security (loginctl)", rc, out, err,
                     read_only=True)
    rows = []
    for line in out.splitlines():
        fields = line.split()
        if len(fields) >= 4:
            rows.append(f"session {fields[0]}: user {fields[2]}, "
                        f"seat {fields[3]}")
    if not rows:
        return "🔐 Session: loginctl reports no sessions."
    return _cap(f"🔐 Sessions ({len(rows)}"
                + (f", this desktop: {session_type}"
                   if session_type else "") + "):\n" + _items(rows))


def _audit_recent():
    rc, out, err = _run(["ausearch", "-ts", "recent", "-i"],
                        timeout=60)
    text = f"{out}\n{err}"
    if rc == 0 and out.strip() and "<no matches>" not in out:
        lines = [l.strip() for l in out.splitlines() if l.strip()]
        return _cap("📜 Recent audit events (ausearch):\n"
                    + _items([l[:160] for l in lines[-20:]]))
    if rc == 0 or "<no matches>" in text:
        return "📜 Audit: no recent audit events (ausearch)."
    # Fallback: kernel audit lines in the journal (readable w/o root
    # for the user's own session on many setups).
    rc2, out2, err2 = _run(["journalctl", "-k", "--no-pager", "-n",
                            "200", "-o", "short"], timeout=30)
    if rc2 == 0:
        lines = [l.strip() for l in out2.splitlines()
                 if "audit" in l.lower()]
        if lines:
            return _cap("📜 Recent audit events (kernel journal):\n"
                        + _items([l[:160] for l in lines[-20:]]))
        return ("📜 Audit: no audit events in recent kernel journal "
                "(ausearch unavailable: "
                + _cap((err or out).strip().splitlines()[0]
                       if (err or out).strip() else f"exit {rc}", 120)
                + ").")
    if _is_absent(rc, out, err) and _is_absent(rc2, out2, err2):
        return _fail("audit log (ausearch/journalctl)", rc, out, err,
                     read_only=True)
    return _fail("audit log (ausearch)", rc, out, err, read_only=True)


def _security_status():
    checks = [("AppArmor", _apparmor_status),
              ("Secure Boot", _secureboot_status),
              ("Firewall", _firewall_status_ref),
              ("Privacy", _privacy_status),
              ("Keyring", _keyring_status)]
    lines, unavailable = [], []
    for label, fn in checks:
        result = fn()
        if result.startswith(("SKIP:", "ERROR:")):
            unavailable.append(label)
        else:
            lines.append(result)
    if not lines:
        return ("SKIP: security status not available on this system "
                "(no security tool answered: "
                + ", ".join(unavailable) + ")")
    suffix = (f"\n(unavailable: {', '.join(unavailable)})"
              if unavailable else "")
    return _cap("🔐 Security status:\n" + "\n".join(lines) + suffix)


def _manual_only(action):
    # Target/text are deliberately never echoed: text could be a
    # password the user pasted, and Grim must not repeat or store it.
    return f"ERROR: {action} is {MANUAL_ONLY_REASON}."


# --- dispatch ----------------------------------------------------------
def action(action, target="", text="") -> str:
    a = str(action or "").strip().lower()
    t = str(target or "").strip()
    if a == "security_status":
        return _security_status()
    if a == "users_list":
        return _users_list()
    if a == "groups_list":
        return _groups_list()
    if a == "user_info":
        return _user_info(t)
    if a == "polkit_info":
        return _polkit_info()
    if a == "apparmor_status":
        return _apparmor_status()
    if a == "secureboot_status":
        return _secureboot_status()
    if a == "keyring_status":
        return _keyring_status()
    if a == "privacy_status":
        return _privacy_status()
    if a == "privacy_camera":
        return _privacy_toggle("camera", t, text)
    if a == "privacy_mic":
        return _privacy_toggle("mic", t, text)
    if a == "privacy_location":
        return _privacy_toggle("location", t, text)
    if a == "security_updates":
        return _security_updates()
    if a == "ssh_keys_list":
        return _ssh_keys_list()
    if a == "firewall_status_ref":
        return _firewall_status_ref()
    if a == "luks_info":
        return _luks_info()
    if a == "session_security":
        return _session_security()
    if a == "audit_recent":
        return _audit_recent()
    if a in MANUAL_ONLY:
        return _manual_only(a)
    return _cap(f"ERROR: unknown security action {a[:60]!r}. Use: "
                + "/".join(ACTIONS))
