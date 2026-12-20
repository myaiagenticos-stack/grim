"""Grim OS core hands 🐧⚙️ Kernel, systemd, processes, sessions.

One entry point: action(action, target="", text="") -> str.
Contract (same as hands/system_api.py):
- ACTIONS / READ_ONLY / CONFIRM_ACTIONS / needs_confirm(action).
  CONFIRM = service_stop, process_kill, set_timezone, set_hostname;
  Grim's single permission gate must confirm those first.
- Absent tool: read-only -> "SKIP: ... not available ...",
  destructive/mutating -> "ERROR: ... not available ...".
  Never a fake success; mutations are read back and verified.
- Every command is an argv list, no shell. Targets are validated by
  strict regex BEFORE any command runs; injection is rejected.
- Output is a short human summary, capped at 1200 chars.
- _runner(cmd, timeout) -> (rc, out, err) is patchable for tests.
- GRUB / kernel parameters are READ-ONLY here (grub_info,
  kernel_param_read). There is deliberately no write path.
- set_hostname goes ONLY through the root-owned grim-helper
  (`sudo -n /usr/local/bin/grim-helper set-hostname <name>`).
  If the helper is absent or has no such verb, this returns an
  exact ERROR with the manual command -- never a claimed success.
- No password is ever typed, stored, or echoed by this module.
"""
import os
import re
import subprocess

ACTIONS = (
    "os_info", "kernel_info", "kernel_modules", "boot_info",
    "uefi_info", "systemd_units", "service_status", "service_start",
    "service_stop", "service_enable", "service_disable",
    "process_list", "process_info", "process_kill",
    "resource_status", "cron_list", "timers_list", "env_info",
    "session_list", "log_tail", "health_status", "power_status",
    "locale_info", "hostname_info", "timezone_info", "set_timezone",
    "set_hostname", "kernel_param_read", "grub_info",
)

READ_ONLY = frozenset({
    "os_info", "kernel_info", "kernel_modules", "boot_info",
    "uefi_info", "systemd_units", "service_status", "process_list",
    "process_info", "resource_status", "cron_list", "timers_list",
    "env_info", "session_list", "log_tail", "health_status",
    "power_status", "locale_info", "hostname_info", "timezone_info",
    "kernel_param_read", "grub_info",
})

CONFIRM_ACTIONS = frozenset({
    "service_stop", "process_kill", "set_timezone", "set_hostname",
})

HELPER_PATH = "/usr/local/bin/grim-helper"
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
    r"command not found|no such file or directory|"
    r"failed to connect|connection refused|"
    r"system has not been booted with systemd|"
    r"not booted with efi|not booted with uefi|"
    r"no such interface|unknown interface|not supported",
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


def _bad(kind, target):
    return f"ERROR: invalid {kind} target {target!r} (rejected, nothing run)"


def _auth_hint(err, manual):
    if re.search(r"interactive authentication|access denied|"
                 r"not authorized|authentication (is )?required|"
                 r"permission denied", err or "", re.I):
        return (f"ERROR: needs admin authentication, which Grim "
                f"cannot provide (no password is ever typed). "
                f"Run manually: {manual}")
    return None


# --- target validation -------------------------------------------------
_UNIT = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9_.@:\\\-]{0,127}"
    r"(?:\.(?:service|socket|timer|mount|target|path|slice|scope))?")
_PROC_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+\-]{0,63}")
_MODULE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]{0,63}")
_SYSCTL = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z0-9_\-]+)+")
_HOSTNAME = re.compile(
    r"[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?)*")
_TIMEZONE = re.compile(
    r"(?:UTC|GMT|Etc/GMT[+\-][0-9]{1,2}|"
    r"[A-Za-z_]+(?:/[A-Za-z_+\-]+){1,2})")


def _unit(target):
    t = str(target or "").strip()
    if not _UNIT.fullmatch(t) or ".." in t:
        return None
    return t if "." in t else t + ".service"


# --- OS / kernel -------------------------------------------------------
def _os_info():
    rc, out, err = _run(["cat", "/etc/os-release"])
    if rc != 0:
        return _fail("OS info (/etc/os-release)", rc, out, err, True)
    fields = dict(re.findall(r'^([A-Z_]+)="?([^"\n]*)"?$', out, re.M))
    name = fields.get("PRETTY_NAME") or fields.get("NAME") or "unknown OS"
    parts = [name]
    if fields.get("VERSION_ID"):
        parts.append(f"version {fields['VERSION_ID']}")
    if fields.get("ID_LIKE"):
        parts.append(f"based on {fields['ID_LIKE']}")
    rc2, arch, _ = _run(["uname", "-m"])
    if rc2 == 0 and arch.strip():
        parts.append(f"arch {arch.strip()}")
    return _cap("🐧 OS: " + ", ".join(parts))


def _kernel_info():
    rc, out, err = _run(["uname", "-s", "-r", "-v", "-m", "-o"])
    if rc != 0:
        return _fail("kernel info (uname)", rc, out, err, True)
    return _cap("🐧 Kernel: " + " ".join(out.split()))


def _kernel_modules(target):
    filt = str(target or "").strip()
    if filt and not _MODULE.fullmatch(filt):
        return _bad("kernel module name", target)
    rc, out, err = _run(["lsmod"])
    if rc != 0:
        return _fail("kernel modules (lsmod)", rc, out, err, True)
    mods = []
    for line in out.splitlines()[1:]:
        m = re.match(r"(\S+)\s+(\d+)\s+(\d+)", line)
        if m and (not filt or filt.lower() in m.group(1).lower()):
            mods.append(f"{m.group(1)} ({int(m.group(2)) // 1024} KB, "
                        f"used by {m.group(3)})")
    if not mods:
        return ("🐧 Kernel modules: none"
                + (f" matching {filt!r}." if filt else " reported."))
    return _cap(f"🐧 Kernel modules ({len(mods)}"
                + (f" matching {filt!r}" if filt else "") + "):\n"
                + _items(mods))


def _boot_info():
    parts = []
    rc, out, err = _run(["systemd-analyze", "time"], timeout=30)
    if rc == 0 and out.strip():
        parts.append(" ".join(out.split())[:300])
    rc2, who, _ = _run(["who", "-b"])
    if rc2 == 0 and who.strip():
        parts.append("last boot: " + " ".join(who.split()[2:]))
    rc3, up, _ = _run(["uptime", "-p"])
    if rc3 == 0 and up.strip():
        parts.append(up.strip())
    if not parts:
        return _fail("boot info (systemd-analyze)", rc, out, err, True)
    return _cap("⏱️ Boot: " + "; ".join(parts))


def _uefi_info():
    rc, out, err = _run(["bootctl", "status"], timeout=30)
    text = f"{out}\n{err}"
    if re.search(r"not booted with (efi|uefi)|no efi|legacy", text, re.I):
        return ("SKIP: UEFI info not available on this system "
                "(not booted in UEFI mode / legacy BIOS)")
    if rc != 0:
        # efibootmgr read-only fallback (no -c/-o writes, ever)
        rc2, out2, err2 = _run(["efibootmgr", "-v"], timeout=30)
        if rc2 == 0 and out2.strip():
            lines = [l.strip()[:160] for l in out2.splitlines()
                     if l.strip()]
            return _cap("🧬 UEFI boot entries:\n" + _items(lines))
        return _fail("UEFI info (bootctl)", rc, out, err, True)
    keep = []
    for line in out.splitlines():
        if re.match(r"\s*(Firmware|Secure Boot|TPM2 Support|"
                    r"Measured UKI|Boot into firmware|"
                    r"Current Boot Loader|Product|Features):", line):
            keep.append(" ".join(line.split())[:180])
    if not keep:
        keep = [l.strip()[:160] for l in out.splitlines() if l.strip()][:8]
    return _cap("🧬 UEFI:\n" + _items(keep))


def _grub_info():
    rc, out, err = _run(["cat", "/etc/default/grub"])
    if rc != 0:
        return _fail("GRUB config (/etc/default/grub)", rc, out, err, True)
    wanted = ("GRUB_DEFAULT", "GRUB_TIMEOUT", "GRUB_TIMEOUT_STYLE",
              "GRUB_CMDLINE_LINUX", "GRUB_CMDLINE_LINUX_DEFAULT",
              "GRUB_DISTRIBUTOR")
    found = []
    for line in out.splitlines():
        m = re.match(r"\s*([A-Z_]+)=(.*)$", line)
        if m and m.group(1) in wanted:
            found.append(f"{m.group(1)}={m.group(2).strip()[:160]}")
    head = "🧬 GRUB (read-only; Grim never writes GRUB/kernel params):"
    if not found:
        return head + " config present, no tracked keys set."
    return _cap(head + "\n" + _items(found))


def _kernel_param_read(target):
    key = str(target or "").strip()
    if not _SYSCTL.fullmatch(key) or ".." in key:
        return _bad("kernel parameter (e.g. vm.swappiness)", target)
    rc, out, err = _run(["sysctl", "-n", key])
    if rc != 0:
        if re.search(r"cannot stat|no such file|unknown key",
                     f"{out}{err}", re.I):
            return f"ERROR: kernel parameter {key} does not exist on this system"
        return _fail(f"kernel parameter {key} (sysctl)", rc, out, err, True)
    return _cap(f"🐧 {key} = {out.strip()[:300]} (read-only)")


# --- systemd services --------------------------------------------------
def _systemd_units(target):
    state = str(target or "").strip().lower() or "running"
    if state not in ("running", "failed", "all", "active", "inactive"):
        return _bad("unit state (running/failed/all)", target)
    cmd = ["systemctl", "list-units", "--type=service",
           "--no-legend", "--plain", "--no-pager"]
    if state != "all":
        cmd.append(f"--state={state}")
    else:
        cmd.append("--all")
    rc, out, err = _run(cmd, timeout=30)
    if rc != 0:
        return _fail("systemd units (systemctl)", rc, out, err, True)
    units = []
    for line in out.splitlines():
        m = re.match(r"●?\s*(\S+\.service)\s+loaded\s+(\S+)\s+(\S+)\s*(.*)",
                     line.strip())
        if m:
            units.append(f"{m.group(1)} — {m.group(2)}/{m.group(3)}"
                         + (f" ({m.group(4).strip()[:60]})"
                            if m.group(4).strip() else ""))
    if not units:
        return f"⚙️ systemd services ({state}): none."
    return _cap(f"⚙️ systemd services ({state}, {len(units)}):\n"
                + _items(units))


def _service_status(target):
    unit = _unit(target)
    if not unit:
        return _bad("systemd unit name", target)
    rc, out, err = _run(["systemctl", "show", unit, "--no-pager",
                         "-p", "Id,Description,LoadState,ActiveState,"
                               "SubState,UnitFileState,MainPID"],
                        timeout=30)
    if rc != 0:
        return _fail(f"service status {unit}", rc, out, err, True)
    f = dict(re.findall(r"^(\w+)=(.*)$", out, re.M))
    if f.get("LoadState") == "not-found":
        return f"ERROR: service {unit} not found on this system"
    parts = [f"{f.get('Id', unit)}: {f.get('ActiveState', '?')}"
             f"/{f.get('SubState', '?')}"]
    if f.get("UnitFileState"):
        parts.append(f"boot: {f['UnitFileState']}")
    if f.get("MainPID") not in (None, "", "0"):
        parts.append(f"pid {f['MainPID']}")
    if f.get("Description"):
        parts.append(f["Description"][:100])
    return _cap("⚙️ " + "; ".join(parts))


def _service_change(target, verb):
    unit = _unit(target)
    if not unit:
        return _bad("systemd unit name", target)
    rc, out, err = _run(["systemctl", "--no-ask-password", verb, unit],
                        timeout=120)
    if rc != 0:
        hint = _auth_hint(f"{out}\n{err}",
                          f"sudo systemctl {verb} {unit}")
        if hint:
            return hint
        return _fail(f"systemctl {verb} {unit}", rc, out, err, False)
    # Verify by reading state back -- never claim from rc alone.
    if verb in ("enable", "disable"):
        rc2, state, _ = _run(["systemctl", "is-enabled", unit],
                             timeout=30)
        state = state.strip().splitlines()[0] if state.strip() else ""
        want = ("enabled", "static", "indirect", "alias") \
            if verb == "enable" else ("disabled", "masked", "static")
        if state and state not in want:
            return (f"ERROR: {verb} {unit} did not stick — "
                    f"is-enabled reports {state!r}")
        return (f"⚙️ Service {unit} {verb}d"
                + (f" (verified: {state})" if state else "") + ".")
    rc2, state, _ = _run(["systemctl", "is-active", unit], timeout=30)
    state = state.strip().splitlines()[0] if state.strip() else ""
    if verb == "start":
        if state == "failed":
            return (f"ERROR: {unit} failed to start (state: failed) "
                    "— check log_tail for it")
        if state == "active":
            return f"⚙️ Service {unit} started (verified: active)."
        return (f"⚙️ Service {unit} start sent; state now: "
                f"{state or 'unknown'} (oneshot services may exit "
                "normally) — not confirmed running.")
    # stop
    if state == "active":
        return (f"ERROR: stop {unit} did not stick — still active")
    return (f"⚙️ Service {unit} stopped"
            + (f" (verified: {state})" if state else "") + ".")


# --- processes ---------------------------------------------------------
_PS_COLS = "pid,ppid,user,%cpu,%mem,etime,stat,comm"


def _process_list(target):
    filt = str(target or "").strip()
    if filt and not _PROC_NAME.fullmatch(filt):
        return _bad("process name filter", target)
    rc, out, err = _run(["ps", "-eo", "pid,user,%cpu,%mem,comm",
                         "--sort=-%cpu"], timeout=30)
    if rc != 0:
        return _fail("process list (ps)", rc, out, err, True)
    rows = []
    for line in out.splitlines()[1:]:
        m = re.match(r"\s*(\d+)\s+(\S+)\s+([\d.]+)\s+([\d.]+)\s+(\S+)",
                     line)
        if m and (not filt or filt.lower() in m.group(5).lower()):
            rows.append(f"pid {m.group(1)} {m.group(5)} "
                        f"(user {m.group(2)}, cpu {m.group(3)}%, "
                        f"mem {m.group(4)}%)")
    if not rows:
        return ("🧠 Processes: none"
                + (f" matching {filt!r}." if filt else " reported."))
    return _cap(f"🧠 Processes by CPU ({len(rows)}"
                + (f" matching {filt!r}" if filt else "") + "):\n"
                + _items(rows[:15], total=len(rows)))


def _proc_row(pid):
    """(rc, dict) for one pid via ps; args kept internal only."""
    rc, out, err = _run(["ps", "-p", str(pid), "-o", _PS_COLS,
                         "--no-headers"], timeout=15)
    if rc != 0 or not out.strip():
        return rc, None
    m = re.match(r"\s*(\d+)\s+(\d+)\s+(\S+)\s+([\d.]+)\s+([\d.]+)"
                 r"\s+(\S+)\s+(\S+)\s+(\S+)", out.strip())
    if not m:
        return rc, None
    keys = ("pid", "ppid", "user", "cpu", "mem", "etime", "stat", "comm")
    return rc, dict(zip(keys, m.groups()))


def _process_info(target):
    t = str(target or "").strip()
    if t.isdigit():
        pid = int(t)
        if pid <= 0:
            return _bad("pid", target)
        rc, row = _proc_row(pid)
        if row is None:
            if rc == 127:
                return _fail("process info (ps)", rc, "", "ps: command not found", True)
            return f"ERROR: no process with pid {pid}"
        return _cap(f"🧠 pid {row['pid']} {row['comm']} — user "
                    f"{row['user']}, parent {row['ppid']}, cpu "
                    f"{row['cpu']}%, mem {row['mem']}%, running "
                    f"{row['etime']}, state {row['stat']}")
    if not _PROC_NAME.fullmatch(t):
        return _bad("pid or process name", target)
    rc, out, err = _run(["ps", "-C", t, "-o", _PS_COLS, "--no-headers"],
                        timeout=15)
    if rc == 127:
        return _fail("process info (ps)", rc, out, err, True)
    rows = [l.strip() for l in out.splitlines() if l.strip()]
    if rc != 0 or not rows:
        return f"ERROR: no running process named {t!r}"
    pretty = []
    for line in rows:
        m = re.match(r"(\d+)\s+(\d+)\s+(\S+)\s+([\d.]+)\s+([\d.]+)"
                     r"\s+(\S+)\s+(\S+)\s+(\S+)", line)
        if m:
            pretty.append(f"pid {m.group(1)} {m.group(8)} (user "
                          f"{m.group(3)}, cpu {m.group(4)}%, mem "
                          f"{m.group(5)}%, {m.group(6)})")
    return _cap(f"🧠 Process {t} ({len(pretty)} instance(s)):\n"
                + _items(pretty))


def _is_grim(pid, comm):
    """Refuse to kill Grim itself: own pid/parent, or a process
    whose command line is Grim's agent. Args are inspected
    internally and never echoed (they may contain secrets)."""
    if pid in (os.getpid(), os.getppid()):
        return True
    if comm and "grim" in comm.lower():
        return True
    rc, out, _ = _run(["ps", "-p", str(pid), "-o", "args="], timeout=15)
    if rc == 0 and out:
        args = out.lower()
        if "grim" in args or "agent.py" in args:
            return True
    return False


def _process_kill(target, text):
    t = str(target or "").strip()
    sig = str(text or "").strip().upper() or "TERM"
    if sig not in ("TERM", "KILL", "INT", "HUP"):
        return _bad("signal (TERM/KILL/INT/HUP)", text)
    if t.isdigit():
        pid = int(t)
    elif _PROC_NAME.fullmatch(t):
        rc, out, err = _run(["pgrep", "-x", t], timeout=15)
        if rc == 127:
            return _fail("process lookup (pgrep)", rc, out, err, False)
        pids = [int(p) for p in out.split() if p.isdigit()]
        if not pids:
            return f"ERROR: no running process named {t!r} to kill"
        if len(pids) > 1:
            return (f"ERROR: {len(pids)} processes named {t!r} "
                    f"(pids {', '.join(map(str, pids[:10]))}); "
                    "kill by exact pid so Grim never guesses")
        pid = pids[0]
    else:
        return _bad("pid or exact process name", target)
    if pid <= 1:
        return (f"ERROR: refusing to kill pid {pid} "
                "(init/kernel processes are never killable)")
    rc, row = _proc_row(pid)
    if row is None and rc == 127:
        return _fail("process check (ps)", rc, "", "ps: command not found", False)
    if row is None:
        return f"ERROR: no process with pid {pid} (already gone?)"
    if _is_grim(pid, row["comm"]):
        return (f"ERROR: refusing to kill pid {pid} ({row['comm']}) "
                "— that is Grim itself / its parent")
    rc, out, err = _run(["kill", f"-{sig}", str(pid)], timeout=15)
    if rc != 0:
        if re.search(r"operation not permitted|permission",
                     f"{out}{err}", re.I):
            return (f"ERROR: not permitted to kill pid {pid} "
                    f"({row['comm']}, owned by {row['user']}). "
                    f"Run manually: sudo kill -{sig} {pid}")
        if re.search(r"no such process", f"{out}{err}", re.I):
            return f"🧠 pid {pid} ({row['comm']}) already gone."
        return _fail(f"kill pid {pid}", rc, out, err, False)
    _, after = _proc_row(pid)  # verify
    if after is not None:
        return (f"⚠️ Sent SIG{sig} to pid {pid} ({row['comm']}) but "
                "it is still running — it may ignore the signal; "
                "SIGKILL needs a fresh confirmation.")
    return (f"🧠 Killed pid {pid} ({row['comm']}) with SIG{sig} "
            "(verified: process gone).")


# --- resources / cron / timers / env / sessions / logs -----------------
def _resource_status():
    parts = []
    rc, out, err = _run(["free", "-h"])
    if rc == 0:
        m = re.search(r"Mem:\s+(\S+)\s+(\S+)\s+(\S+).*?(\S+)\s*$",
                      out, re.M)
        if m:
            parts.append(f"RAM total {m.group(1)}, used {m.group(2)}, "
                         f"available {m.group(4)}")
        s = re.search(r"Swap:\s+(\S+)\s+(\S+)", out)
        if s:
            parts.append(f"swap {s.group(2)}/{s.group(1)} used")
    rc2, out2, _ = _run(["df", "-h", "/"])
    if rc2 == 0:
        lines = [l.split() for l in out2.splitlines() if l.strip()]
        if len(lines) > 1 and len(lines[1]) >= 5:
            parts.append(f"disk / {lines[1][2]} used of {lines[1][1]} "
                         f"({lines[1][4]}), {lines[1][3]} free")
    rc3, out3, _ = _run(["cat", "/proc/loadavg"])
    if rc3 == 0 and out3.split():
        load = out3.split()[:3]
        parts.append("load avg " + "/".join(load)
                     + f" ({os.cpu_count() or '?'} CPUs)")
    if not parts:
        return _fail("resource status (free/df)", rc, out, err, True)
    return _cap("📊 Resources: " + "; ".join(parts))


def _cron_list():
    rc, out, err = _run(["crontab", "-l"], timeout=15)
    if re.search(r"no crontab", f"{out}{err}", re.I):
        return "⏰ Cron: no user crontab installed."
    if rc != 0:
        return _fail("cron list (crontab)", rc, out, err, True)
    lines = [l.strip()[:160] for l in out.splitlines()
             if l.strip() and not l.strip().startswith("#")]
    if not lines:
        return "⏰ Cron: crontab present but empty (comments only)."
    return _cap(f"⏰ User cron jobs ({len(lines)}):\n" + _items(lines))


def _timers_list():
    rc, out, err = _run(["systemctl", "list-timers", "--no-legend",
                         "--plain", "--all", "--no-pager"], timeout=30)
    if rc != 0:
        return _fail("systemd timers", rc, out, err, True)
    timers = []
    for line in out.splitlines():
        m = re.search(r"(\S+\.timer)\s+\S+\.service\s*$", line.strip())
        if m:
            timers.append(m.group(1))
    if not timers:
        return "⏰ systemd timers: none reported."
    return _cap(f"⏰ systemd timers ({len(timers)}):\n" + _items(timers))


_ENV_ALLOW = ("USER", "HOME", "SHELL", "LANG", "TERM", "DISPLAY",
              "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP",
              "DESKTOP_SESSION", "PATH")


def _env_info():
    # Allowlist only: environment can hold API keys/passwords, and
    # those are never read out, let alone spoken.
    parts = [f"{k}={os.environ[k][:160]}" for k in _ENV_ALLOW
             if os.environ.get(k)]
    if not parts:
        return "🌐 Environment: no allowlisted variables set."
    return _cap("🌐 Environment (safe allowlist only; secrets are "
                "never shown): " + "; ".join(parts))


def _session_list():
    rc, out, err = _run(["loginctl", "list-sessions", "--no-legend",
                         "--no-pager"], timeout=30)
    if rc == 0 and out.strip():
        rows = []
        for line in out.splitlines():
            f = line.split()
            if len(f) >= 4:
                rows.append(f"session {f[0]} user {f[2]} seat {f[3]}"
                            + (f" tty {f[4]}" if len(f) > 4 else ""))
        if rows:
            return _cap(f"👥 Login sessions ({len(rows)}):\n"
                        + _items(rows))
    rc2, out2, err2 = _run(["who"])
    if rc2 == 0 and out2.strip():
        rows = [" ".join(l.split())[:140]
                for l in out2.splitlines() if l.strip()]
        return _cap(f"👥 Login sessions ({len(rows)}):\n" + _items(rows))
    if rc2 == 0:
        return "👥 Login sessions: none reported."
    return _fail("session list (loginctl/who)", rc, out, err, True)


def _log_tail(target, text):
    unit = str(target or "").strip()
    count = str(text or "").strip() or "20"
    if not count.isdigit() or not 1 <= int(count) <= 50:
        return _bad("log line count (1-50)", text)
    cmd = ["journalctl", "--no-pager", "-n", count, "-o", "short"]
    label = "journal"
    if unit:
        u = _unit(unit)
        if not u:
            return _bad("systemd unit name", target)
        cmd += ["-u", u]
        label = f"journal for {u}"
    rc, out, err = _run(cmd, timeout=30)
    if rc != 0:
        if re.search(r"permission|not.*group", f"{out}{err}", re.I):
            return ("ERROR: journal not readable (permission). Add "
                    "the user to the systemd-journal group.")
        return _fail(label, rc, out, err, True)
    lines = [l.strip()[:180] for l in out.splitlines()
             if l.strip() and not l.startswith("--")]
    if not lines or "no entries" in out.lower():
        return f"📜 {label}: no entries."
    return _cap(f"📜 {label} (latest {len(lines)}):\n" + _items(lines))


def _health_status():
    parts = []
    rc, out, err = _run(["systemctl", "is-system-running"], timeout=30)
    state = out.strip().splitlines()[0] if out.strip() else ""
    if state:
        parts.append(f"system state: {state}")
    rc2, out2, _ = _run(["systemctl", "--failed", "--no-legend",
                         "--plain", "--no-pager"], timeout=30)
    if rc2 == 0:
        failed = re.findall(r"●?\s*(\S+\.\w+)\s+loaded\s+failed", out2)
        parts.append("no failed units" if not failed else
                     f"{len(failed)} failed unit(s): "
                     + ", ".join(failed[:8]))
    if not parts:
        return _fail("health status (systemctl)", rc, out, err, True)
    icon = "✅" if parts and "running" in parts[0] \
        and not any("failed unit(s)" in p for p in parts) else "⚠️"
    return _cap(f"{icon} Health: " + "; ".join(parts))


def _power_status():
    parts = []
    rc, out, err = _run(["upower", "-d"], timeout=30)
    if rc == 0 and out.strip():
        pct = re.search(r"percentage:\s*(\S+)", out)
        state = re.search(r"state:\s*(\S+)", out)
        if pct:
            parts.append(f"battery {pct.group(1)}")
        if state:
            parts.append(f"state {state.group(1)}")
        if re.search(r"on-battery:\s*yes", out):
            parts.append("on battery")
        elif re.search(r"on-battery:\s*no", out):
            parts.append("on AC power")
    if not parts:
        rc2, out2, _ = _run(["acpi", "-b"], timeout=15)
        if rc2 == 0 and out2.strip():
            parts.append(" ".join(out2.split())[:160])
    rc3, out3, _ = _run(["powerprofilesctl", "get"], timeout=15)
    if rc3 == 0 and out3.strip():
        parts.append(f"power profile: {out3.strip()}")
    if not parts:
        return _fail("power status (upower/acpi)", rc, out, err, True)
    return _cap("🔋 Power: " + "; ".join(parts))


def _locale_info():
    rc, out, err = _run(["localectl", "status"], timeout=30)
    if rc == 0 and out.strip():
        keep = [" ".join(l.split())[:160] for l in out.splitlines()
                if re.match(r"\s*(System Locale|VC Keymap|"
                            r"X11 Layout|X11 Model|X11 Variant):", l)]
        if keep:
            return _cap("🌍 Locale: " + "; ".join(keep))
    rc2, out2, err2 = _run(["locale"], timeout=15)
    if rc2 == 0 and out2.strip():
        lang = re.search(r'^LANG="?([^"\n]*)"?', out2, re.M)
        ctype = re.search(r'^LC_CTYPE="?([^"\n]*)"?', out2, re.M)
        value = (lang.group(1) if lang and lang.group(1)
                 else (ctype.group(1) if ctype else ""))
        return ("🌍 Locale: " + (f"LANG={value}" if value
                else "LANG unset (POSIX/C default)"))
    return _fail("locale info (localectl)", rc, out, err, True)


# --- hostname / timezone -----------------------------------------------
def _hostname_info():
    rc, out, err = _run(["hostnamectl", "status"], timeout=30)
    if rc == 0 and out.strip():
        keep = []
        for line in out.splitlines():
            if re.match(r"\s*(Static hostname|Icon name|Chassis|"
                        r"Operating System|Kernel|Architecture):", line):
                keep.append(" ".join(line.split())[:160])
        if keep:
            return _cap("🏠 Host: " + "; ".join(keep))
    rc2, out2, _ = _run(["hostname"], timeout=15)
    if rc2 == 0 and out2.strip():
        return f"🏠 Hostname: {out2.strip()}"
    return _fail("hostname info (hostnamectl)", rc, out, err, True)


def _current_timezone():
    rc, out, _ = _run(["timedatectl", "show", "-p", "Timezone",
                       "--value"], timeout=30)
    tz = out.strip().splitlines()[0].strip() if out.strip() else ""
    return tz if rc == 0 and tz else None


def _timezone_info():
    rc, out, err = _run(["timedatectl", "show", "-p",
                         "Timezone,LocalTime,NTPSynchronized,NTP",
                         "--no-pager"], timeout=30)
    if rc == 0 and out.strip():
        f = dict(re.findall(r"^(\w+)=(.*)$", out, re.M))
        parts = [f"timezone {f.get('Timezone', '?')}"]
        if f.get("LocalTime"):
            parts.append(f"local time {f['LocalTime'][:60]}")
        if f.get("NTPSynchronized"):
            parts.append(f"NTP synced: {f['NTPSynchronized']}")
        return _cap("🕐 Time: " + "; ".join(parts))
    rc2, out2, _ = _run(["date", "+%Y-%m-%d %H:%M:%S %Z (%z)"],
                        timeout=15)
    if rc2 == 0 and out2.strip():
        return f"🕐 Time: {out2.strip()} (timedatectl unavailable)"
    return _fail("timezone info (timedatectl)", rc, out, err, True)


def _set_timezone(target):
    tz = str(target or "").strip()
    if not _TIMEZONE.fullmatch(tz) or ".." in tz:
        return _bad("timezone (e.g. Asia/Karachi)", target)
    # Validate against the real zone list when available, so a
    # plausible-looking typo never reaches the mutation.
    rc, out, _ = _run(["timedatectl", "list-timezones", "--no-pager"],
                      timeout=30)
    if rc == 0 and out.strip() and tz not in out.split():
        return (f"ERROR: timezone {tz!r} is not a known zone "
                "(rejected, nothing run)")
    rc, out, err = _run(["timedatectl", "--no-ask-password",
                         "set-timezone", tz], timeout=60)
    if rc != 0:
        hint = _auth_hint(f"{out}\n{err}",
                          f"sudo timedatectl set-timezone {tz}")
        if hint:
            return hint
        return _fail(f"set timezone {tz}", rc, out, err, False)
    now = _current_timezone()  # verify read-back
    if now is not None and now != tz:
        return (f"ERROR: timezone did not stick — wanted {tz}, "
                f"system reports {now}")
    return (f"🕐 Timezone set to {tz}"
            + (" (verified)." if now else " (could not read back)."))


def _set_hostname(target):
    name = str(target or "").strip().lower()
    if not _HOSTNAME.fullmatch(name) or len(name) > 253:
        return _bad("hostname", target)
    rc, out, err = _run(["sudo", "-n", HELPER_PATH, "set-hostname",
                         name], timeout=60)
    if rc != 0:
        detail = _cap((err or out or "").strip().splitlines()[0]
                      if (err or out or "").strip() else f"exit {rc}",
                      200)
        return (f"ERROR: set_hostname not available: grim-helper "
                f"has no set-hostname verb or is not installed "
                f"({detail}). Hostname NOT changed. Run manually: "
                f"sudo hostnamectl set-hostname {name}")
    rc2, out2, _ = _run(["hostname"], timeout=15)  # verify
    now = out2.strip().splitlines()[0].strip() if out2.strip() else ""
    if rc2 == 0 and now and now != name:
        return (f"ERROR: hostname did not stick — wanted {name}, "
                f"system reports {now}")
    return (f"🏠 Hostname set to {name}"
            + (" (verified)." if now else " (could not read back)."))


# --- dispatch ----------------------------------------------------------
def action(action, target="", text="") -> str:
    a = str(action or "").strip().lower()
    t = str(target or "").strip()
    if a == "os_info":
        return _cap(_os_info())
    if a == "kernel_info":
        return _cap(_kernel_info())
    if a == "kernel_modules":
        return _cap(_kernel_modules(t))
    if a == "boot_info":
        return _cap(_boot_info())
    if a == "uefi_info":
        return _cap(_uefi_info())
    if a == "systemd_units":
        return _cap(_systemd_units(t))
    if a == "service_status":
        return _cap(_service_status(t))
    if a == "service_start":
        return _cap(_service_change(t, "start"))
    if a == "service_stop":
        return _cap(_service_change(t, "stop"))
    if a == "service_enable":
        return _cap(_service_change(t, "enable"))
    if a == "service_disable":
        return _cap(_service_change(t, "disable"))
    if a == "process_list":
        return _cap(_process_list(t))
    if a == "process_info":
        return _cap(_process_info(t))
    if a == "process_kill":
        return _cap(_process_kill(t, text))
    if a == "resource_status":
        return _cap(_resource_status())
    if a == "cron_list":
        return _cap(_cron_list())
    if a == "timers_list":
        return _cap(_timers_list())
    if a == "env_info":
        return _cap(_env_info())
    if a == "session_list":
        return _cap(_session_list())
    if a == "log_tail":
        return _cap(_log_tail(t, text))
    if a == "health_status":
        return _cap(_health_status())
    if a == "power_status":
        return _cap(_power_status())
    if a == "locale_info":
        return _cap(_locale_info())
    if a == "hostname_info":
        return _cap(_hostname_info())
    if a == "timezone_info":
        return _cap(_timezone_info())
    if a == "set_timezone":
        return _cap(_set_timezone(t))
    if a == "set_hostname":
        return _cap(_set_hostname(t))
    if a == "kernel_param_read":
        return _cap(_kernel_param_read(t))
    if a == "grub_info":
        return _cap(_grub_info())
    return _cap(f"ERROR: unknown os_core action {a!r}. Use: "
                + "/".join(ACTIONS))
