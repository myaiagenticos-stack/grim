"""4th layer: AUTONOMOUS (beast) 🦾 — Mirza manual Island only.
Free shell + root helper verbs, no repeated permission, BUT harness
wisdom: OS-critical paths never deleted/modified, shutdown/restart/
pay always confirm (permissions gate), every command audit-logged,
kill switch downgrades to FULL + kills running shell process group.
Never default, never voice/model enabled, restart returns to FULL.
"""
import os, re, signal, subprocess, threading, time

CRITICAL_PREFIXES = ("/boot", "/usr/lib", "/usr/lib64", "/lib", "/lib64",
                     "/bin", "/sbin", "/usr/bin", "/usr/sbin", "/proc",
                     "/sys", "/dev")
CRITICAL_FILES = {"/etc/passwd", "/etc/shadow", "/etc/sudoers", "/etc/fstab",
                  "/etc/group", "/etc/gshadow", "/etc/hostname"}
# Grim's own body: never self-delete.
def _grim_paths():
    home = os.path.expanduser("~")
    return (os.path.join(home, ".config/grim"), os.path.join(home, ".local/share/grim"))

def critical_reason(path: str) -> str:
    p = os.path.normpath(os.path.expanduser(str(path or "")))
    if p in ("/", "/etc", "/usr", "/var", "/home"):
        return f"OS-critical path {p} kabhi delete/modify nahi"
    if p in CRITICAL_FILES:
        return f"OS-critical file {p} protected hai"
    for pre in CRITICAL_PREFIXES:
        if p == pre or p.startswith(pre + "/"):
            return f"OS-critical path {p} ({pre}) protected hai"
    if re.match(r"(vmlinuz|initrd|initramfs)", os.path.basename(p)):
        return f"kernel/boot file {p} protected hai"
    for g in _grim_paths():
        if p == g or p.startswith(g + "/"):
            return "Grim ki apni files/config protected hain (self-delete nahi)"
    return ""

_DANGER = [
    (r"\brm\s+(-[a-z]*[rf][a-z]*\s+)+(/|/etc|/usr|/boot|/lib|/bin|/sbin|/var|/home)(\s|$|/)", "critical path rm"),
    (r"(?:^|[;&|]\s*)(?:sudo\s+)?mkfs", "filesystem format"),
    (r"(?:^|[;&|]\s*)(?:sudo\s+)?wipefs\b", "filesystem format"),
    (r"\bdd\b[^|;]*\bof=/dev/(sd|nvme|hd|vd|mmcblk)", "raw disk write"),
    (r">\s*/dev/(sd|nvme|hd)", "raw disk redirect"),
    (r"(?:^|[;&|]\s*)(?:sudo\s+)?(shutdown|poweroff|reboot|halt)(\s+(-|now)|\s*$|[;&|])", "shutdown/restart always confirm"),
    (r"(?:^|[;&|]\s*)(?:sudo\s+)?(systemctl|loginctl)\s+(poweroff|reboot|halt)\b", "shutdown/restart always confirm"),
    (r"\b(rm|mv|cp|tee|chmod|chown|truncate|shred|install|ln|dd)\b[^|;]*/etc/(passwd|shadow|sudoers|fstab|group|gshadow)\b", "critical auth/boot file"),
    (r">>?\s*/etc/(passwd|shadow|sudoers|fstab|group|gshadow)\b", "critical auth/boot file"),
    (r"\b(rm|mv|chmod|chown|truncate|shred)\b[^|;]*(/boot|/usr/lib|/lib/|/bin/|/sbin/|\.config/grim|\.local/share/grim)", "critical/Grim path modify"),
    (r":\(\)\s*\{", "fork bomb"),
]
def command_block_reason(cmd: str) -> str:
    c = str(cmd or "")
    for pat, why in _DANGER:
        if re.search(pat, c):
            return f"BLOCKED autonomous safety: {why}. Ye OS-critical hai, Grim nahi chhedega."
    # explicit critical path tokens for write-ish verbs
    for tok in re.findall(r"(/[A-Za-z0-9_.\-/]+)", c):
        if tok.startswith(("/kernel", "/shutdown", "/restart")):
            continue  # ~/kernel-backup.txt style home file, not /boot
        if re.search(r"\b(rm|mv|cp|tee|chmod|chown|truncate|shred|install|ln)\b", c):
            r = critical_reason(tok)
            if r and tok not in ("/etc",):
                # reading critical is fine; only block when verb targets it
                return f"BLOCKED autonomous safety: {r}"
    return ""

def audit(cmd: str, result: str = "") -> None:
    try:
        d = os.path.join(os.path.expanduser("~"), ".local/share/grim")
        os.makedirs(d, mode=0o700, exist_ok=True)
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} AUTONOMOUS $ {str(cmd)[:500]} => {str(result)[:200]}\n"
        # redact secret-looking assignments
        line = re.sub(r"(?i)(key|secret|token|password)\S*\s*=\s*\S+", r"\1=***", line)
        with open(os.path.join(d, "autonomous-audit.log"), "a") as f:
            f.write(line)
    except OSError:
        pass

_running = {}
_lock = threading.Lock()
def run_free_shell(cmd: str, timeout=120, runner=None) -> str:
    reason = command_block_reason(cmd)
    if reason:
        audit(cmd, reason); return reason
    if runner is not None:
        rc, out, err = runner(["bash", "-lc", cmd], timeout)
        audit(cmd, f"exit {rc}")
        return (f"✅ autonomous shell exit {rc}\n{out}" if rc == 0
                else f"ERROR: autonomous shell exit {rc}: {(err or out)[:500]}")
    try:
        proc = subprocess.Popen(["bash", "-lc", cmd], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            cwd=os.path.expanduser("~"), start_new_session=True)
    except OSError as e:
        return f"ERROR: autonomous shell start failed: {e}"
    with _lock: _running[proc.pid] = proc
    try:
        out, err = proc.communicate(timeout=timeout)
        audit(cmd, f"exit {proc.returncode}")
        body = (out or "").strip()[-4000:]
        return (f"✅ autonomous shell exit 0" + (f"\n{body}" if body else "")
                if proc.returncode == 0 else
                f"ERROR: autonomous shell exit {proc.returncode}: {(err or out or '').strip()[:500]}")
    except subprocess.TimeoutExpired:
        kill_running()
        audit(cmd, "timeout killed")
        return f"ERROR: autonomous shell timeout {timeout}s, process group killed"
    finally:
        with _lock: _running.pop(proc.pid, None)

def kill_running() -> int:
    n = 0
    with _lock: procs = list(_running.values()); _running.clear()
    for p in procs:
        try: os.killpg(p.pid, signal.SIGTERM); n += 1
        except (ProcessLookupError, PermissionError): pass
    return n
