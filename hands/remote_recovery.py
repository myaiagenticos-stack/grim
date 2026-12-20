"""Grim remote + recovery hands 🌐🛟 SSH, backup, cleanup, diagnostics.

One entry point: action(action, target="", text="") -> str.

Contract (same spirit as hands/system_api.py):
- READ_ONLY actions never mutate; CONFIRM_ACTIONS must be confirmed
  by Grim's single permission gate first -- needs_confirm(action).
- Absent tool/service: read-only -> "SKIP: ... not available ...",
  mutating -> "ERROR: ... not available ...". Never a fake success,
  never a password (ssh/sftp always BatchMode=yes, key/agent only).
- Every command is an argv list, no shell. SSH targets must be host
  aliases defined in ~/.ssh/config (names only are ever listed --
  HostName/User/IdentityFile are never exposed). Remote commands are
  fixed constants; user input is never interpolated into them.
- Cleanup deletes ONLY a hard-coded safe list: contents of
  ~/.cache/grim and Trash entries older than 30 days. Backup writes
  a verified tar.gz under ~/grim-downloads; restore refuses path
  traversal, link members and overwriting existing files.
- Outputs capped at 1200 chars. _runner(cmd, timeout) -> (rc,out,err)
  is module-level and patchable for tests.
"""
import hashlib
import os
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from datetime import datetime
from pathlib import Path

ACTIONS = (
    "ssh_hosts", "ssh_test", "sftp_list", "remote_status",
    "updates_check", "package_repair_check",
    "cleanup_scan", "cleanup_run",
    "backup_home", "restore_backup",
    "crash_logs", "service_recovery", "diagnostics_full",
)

READ_ONLY = frozenset({
    "ssh_hosts", "ssh_test", "remote_status", "updates_check",
    "package_repair_check", "cleanup_scan", "crash_logs",
    "diagnostics_full",
})

CONFIRM_ACTIONS = frozenset({
    "sftp_list", "cleanup_run", "backup_home", "restore_backup",
    "service_recovery",
})

_MAX_LEN = 1200
_MAX_ITEMS = 20
_TRASH_AGE_DAYS = 30
_MAX_WALK = 20000


def needs_confirm(action) -> bool:
    """True if the caller must get user confirmation first."""
    return str(action or "").strip().lower() in CONFIRM_ACTIONS


# --- injectable runner -------------------------------------------------
def _default_runner(cmd, timeout):
    env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")}
    try:
        r = subprocess.run(list(cmd), capture_output=True, text=True,
                           timeout=timeout, env=env,
                           stdin=subprocess.DEVNULL)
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
    r"serviceunknown|not activatable|failed to connect|"
    r"connection refused|the name .* was not provided|"
    r"unable to connect to server|is the server running|"
    r"could not resolve hostname|no route to host|"
    r"connection timed out|permission denied \(publickey",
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


def _home():
    return Path(os.path.expanduser("~"))


def _human(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


# --- SSH ---------------------------------------------------------------
_ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}")


def _ssh_aliases():
    """Host alias NAMES from ~/.ssh/config only (never values).
    Returns list, or None if there is no readable config."""
    cfg = _home() / ".ssh" / "config"
    try:
        text = cfg.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    names = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"(?i)host\s+(.+)$", line)
        if not m:
            continue
        for name in m.group(1).split():
            # skip wildcard / negated patterns: not concrete aliases
            if any(c in name for c in "*?!") or name.startswith("-"):
                continue
            if _ALIAS.fullmatch(name) and name not in names:
                names.append(name)
    return names


def _known_alias(target):
    """(alias, error_str). Alias must be valid AND in ~/.ssh/config,
    so Grim can never be aimed at an arbitrary host."""
    alias = str(target or "").strip()
    if not _ALIAS.fullmatch(alias):
        return None, _bad("ssh host alias", target)
    aliases = _ssh_aliases()
    if aliases is None:
        return None, ("ERROR: ~/.ssh/config not available -- define "
                      f"a Host alias for {alias!r} there first "
                      "(Grim only connects to configured aliases)")
    if alias not in aliases:
        return None, (f"ERROR: ssh alias {alias!r} is not in "
                      "~/.ssh/config (known: "
                      + (", ".join(aliases[:10]) or "none")
                      + "); rejected, nothing run")
    return alias, None


def _ssh_hosts():
    aliases = _ssh_aliases()
    if aliases is None:
        return ("SKIP: ssh config not available on this system "
                "(no readable ~/.ssh/config)")
    if not aliases:
        return "🌐 SSH hosts: none defined in ~/.ssh/config."
    return _cap(f"🌐 SSH host aliases ({len(aliases)}):\n"
                + _items(aliases))


def _ssh_cmd(alias, remote_cmd):
    # BatchMode: key/agent auth only, never a password prompt.
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
            alias, remote_cmd]


def _ssh_test(target):
    alias, err = _known_alias(target)
    if err:
        return err
    rc, out, err_out = _run(_ssh_cmd(alias, "echo grim-ok"), timeout=20)
    if rc != 0:
        return _fail(f"ssh test {alias}", rc, out, err_out,
                     read_only=True)
    if "grim-ok" not in out:
        return (f"ERROR: ssh {alias} connected but the probe reply "
                f"was unexpected: {_cap(out, 200)!r}")
    return f"🌐 SSH {alias}: reachable, key/agent auth OK (BatchMode)."


_REMOTE_PATH = re.compile(r"[A-Za-z0-9/._~\-]{1,300}")


def _sftp_list(target):
    """target = 'alias:/remote/path' (path optional, default '.')."""
    t = str(target or "").strip()
    alias_part, sep, path = t.partition(":")
    alias, err = _known_alias(alias_part)
    if err:
        return err
    path = path.strip() if sep else "."
    if not path:
        path = "."
    if not _REMOTE_PATH.fullmatch(path) or ".." in path.split("/"):
        return _bad("remote path (host:path)", target)
    # sftp batch file: the path charset above cannot break out of
    # the single fixed 'ls' line (no quotes/;/newline allowed).
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix="grim-sftp-")
        with os.fdopen(fd, "w") as fh:
            fh.write(f"ls -la {path}\n")
        rc, out, err_out = _run(
            ["sftp", "-b", tmp, "-o", "BatchMode=yes",
             "-o", "ConnectTimeout=8", alias], timeout=30)
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    if rc != 0:
        return _fail(f"sftp list {alias}:{path}", rc, out, err_out,
                     read_only=False)
    lines = [l.rstrip() for l in out.splitlines()
             if l.strip() and not l.startswith("sftp>")]
    if not lines:
        return f"🌐 sftp {alias}:{path} — empty listing."
    return _cap(f"🌐 sftp {alias}:{path} ({len(lines)} entries):\n"
                + _items(lines))


def _local_status():
    home = _home()
    try:
        load = ", ".join(f"{v:.2f}" for v in os.getloadavg())
    except OSError:
        load = "?"
    try:
        du = shutil.disk_usage(home)
        disk = (f"home disk {_human(du.free)} free of "
                f"{_human(du.total)}")
    except OSError:
        disk = "home disk unknown"
    return (f"🖥️ {platform.node() or 'this machine'} — "
            f"{platform.system()} {platform.release()}, "
            f"load {load}, {disk}")


def _remote_status(target):
    if not str(target or "").strip():
        return _local_status()
    alias, err = _known_alias(target)
    if err:
        return err
    # Fixed remote command constant; nothing user-supplied inside.
    rc, out, err_out = _run(
        _ssh_cmd(alias, "hostname; uname -sr; uptime"), timeout=20)
    if rc != 0:
        return _fail(f"remote status {alias}", rc, out, err_out,
                     read_only=True)
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    return _cap(f"🌐 Remote {alias}: " + " | ".join(lines[:3]))


# --- updates / package repair (check only, never fix) ------------------
def _updates_check():
    rc, out, err = _run(["apt", "list", "--upgradable"], timeout=60)
    if rc != 0:
        return _fail("apt upgradable list", rc, out, err,
                     read_only=True)
    pkgs = []
    for line in out.splitlines():
        m = re.match(r"([^/\s]+)/\S+\s+(\S+)", line)
        if m and "Listing" not in line:
            pkgs.append(f"{m.group(1)} {m.group(2)}")
    if not pkgs:
        return "📦 Updates: everything up to date, none pending."
    return _cap(f"📦 Updates pending ({len(pkgs)}):\n" + _items(pkgs))


def _package_repair_check():
    """Read-only health check: dpkg audit + apt simulation.
    Never runs dpkg --configure / apt -f install (that is a repair,
    not a check, and needs the helper + confirmation elsewhere)."""
    rc, out, err = _run(["dpkg", "--audit"], timeout=60)
    if rc != 0 and _is_absent(rc, out, err):
        return _fail("dpkg --audit", rc, out, err, read_only=True)
    audit = [l.strip() for l in out.splitlines() if l.strip()]
    rc2, out2, err2 = _run(["apt-get", "-s", "-f", "install"],
                           timeout=120)
    sim = f"{out2}\n{err2}"
    broken = re.findall(r"^Inst\s+(\S+)", sim, re.M)
    if not audit and rc2 == 0 and not broken:
        return ("📦 Package health: OK — dpkg audit clean, "
                "apt simulation needs no repairs.")
    parts = []
    if audit:
        parts.append("dpkg audit: " + "; ".join(audit[:5]))
    if broken:
        parts.append("apt would fix/install: "
                     + ", ".join(broken[:10]))
    if rc2 != 0 and not broken:
        detail = (err2 or out2).strip().splitlines()
        parts.append("apt simulation failed: "
                     + (detail[0] if detail else f"exit {rc2}"))
    return _cap("⚠️ Package health needs attention — "
                + " | ".join(parts)
                + ". Grim only checked; no repair was run.")


# --- cleanup: hard-coded safe list only --------------------------------
def _safe_cleanup_roots():
    home = _home()
    return {
        "grim-cache": home / ".cache" / "grim",
        "trash-old": home / ".local" / "share" / "Trash",
    }


def _symlinked_components(path):
    """True if path or any component below home is a symlink."""
    home = _home()
    try:
        rel = Path(path).relative_to(home)
    except ValueError:
        return True
    cur = home
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            return True
    return False


def _tree_size(path, older_than=None):
    """(bytes, file_count) without following symlinks."""
    total, count, seen = 0, 0, 0
    if not Path(path).exists() or Path(path).is_symlink():
        return 0, 0
    for root, dirs, files in os.walk(path, followlinks=False):
        dirs[:] = [d for d in dirs
                   if not os.path.islink(os.path.join(root, d))]
        for name in files:
            seen += 1
            if seen > _MAX_WALK:
                return total, count
            fp = os.path.join(root, name)
            try:
                st = os.lstat(fp)
            except OSError:
                continue
            if older_than is not None and st.st_mtime >= older_than:
                continue
            total += st.st_size
            count += 1
    return total, count


def _trash_old_entries():
    """[(files_entry_path, info_path_or_None, size)] older than
    _TRASH_AGE_DAYS, top-level Trash entries only."""
    trash = _safe_cleanup_roots()["trash-old"]
    files_dir, info_dir = trash / "files", trash / "info"
    cutoff = time.time() - _TRASH_AGE_DAYS * 86400
    entries = []
    if not files_dir.is_dir() or _symlinked_components(files_dir):
        return entries
    try:
        names = os.listdir(files_dir)
    except OSError:
        return entries
    for name in names:
        entry = files_dir / name
        try:
            st = os.lstat(entry)
        except OSError:
            continue
        if entry.is_symlink() or st.st_mtime >= cutoff:
            continue
        size, _ = _tree_size(entry) if entry.is_dir() \
            else (st.st_size, 1)
        info = info_dir / (name + ".trashinfo")
        if info.is_file() and not info.is_symlink():
            try:
                size += info.stat().st_size
            except OSError:
                pass
        else:
            info = None
        entries.append((entry, info, size))
    return entries


def _cleanup_scan():
    roots = _safe_cleanup_roots()
    cache = roots["grim-cache"]
    cache_bytes, cache_files = (0, 0)
    if cache.is_dir() and not _symlinked_components(cache):
        cache_bytes, cache_files = _tree_size(cache)
    old = _trash_old_entries()
    trash_bytes = sum(size for _, _, size in old)
    total = cache_bytes + trash_bytes
    return _cap(
        f"🧹 Cleanup scan (safe list only): ~/.cache/grim "
        f"{_human(cache_bytes)} in {cache_files} file(s); Trash "
        f"older than {_TRASH_AGE_DAYS} days {_human(trash_bytes)} "
        f"in {len(old)} item(s). Total reclaimable: "
        f"{_human(total)}. Nothing deleted (scan only).")


def _cleanup_run(target):
    scope = str(target or "").strip().lower() or "all"
    if scope not in ("all", "grim-cache", "trash-old"):
        return (f"ERROR: invalid cleanup scope {target!r} -- only "
                "'grim-cache', 'trash-old' or 'all' (the safe list) "
                "can ever be cleaned; nothing deleted")
    before = 0
    removed, failures = 0, []
    if scope in ("all", "grim-cache"):
        cache = _safe_cleanup_roots()["grim-cache"]
        if cache.is_dir():
            if _symlinked_components(cache):
                return ("ERROR: ~/.cache/grim is symlinked -- "
                        "refusing to clean through a symlink; "
                        "nothing deleted")
            before += _tree_size(cache)[0]
            for child in list(cache.iterdir()):
                try:
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                    removed += 1
                except OSError as e:
                    failures.append(f"{child.name}: {e}")
    if scope in ("all", "trash-old"):
        for entry, info, size in _trash_old_entries():
            before += size
            try:
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()
                if info is not None:
                    info.unlink()
                removed += 1
            except OSError as e:
                failures.append(f"{entry.name}: {e}")
    after_cache = _tree_size(_safe_cleanup_roots()["grim-cache"])[0] \
        if scope in ("all", "grim-cache") else 0
    after_trash = sum(s for _, _, s in _trash_old_entries()) \
        if scope in ("all", "trash-old") else 0
    freed = max(0, before - after_cache - after_trash)
    msg = (f"🧹 Cleanup done ({scope}): removed {removed} item(s), "
           f"freed {_human(freed)} (verified by re-scan).")
    if failures:
        msg += " Failures: " + "; ".join(failures[:5])
    return _cap(msg)


# --- backup / restore ----------------------------------------------------
def _in_home(path_str):
    """Resolved absolute Path under home (not home itself), or None.
    Relative paths are taken relative to home."""
    raw = str(path_str or "").strip()
    if not raw or "\n" in raw or "\x00" in raw:
        return None
    home = _home()
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        p = home / p
    try:
        resolved = p.resolve()
        home_resolved = home.resolve()
    except OSError:
        return None
    if resolved == home_resolved:
        return None
    if home_resolved not in resolved.parents:
        return None
    try:
        from core.harness import is_protected_path as _prot
        if _prot(str(resolved)):
            return None
    except Exception:
        pass
    return resolved


def _backup_home(target):
    src = _in_home(target)
    if src is None:
        return _bad("backup folder (must be inside your home)", target)
    if not src.is_dir() or src.is_symlink():
        return f"ERROR: backup source is not a real folder: {src}"
    downloads = _home() / "grim-downloads"
    if downloads.is_symlink():
        return ("ERROR: ~/grim-downloads is a symlink -- refusing "
                "to write a backup through it")
    if src == downloads.resolve() or downloads.resolve() in src.parents \
            or src in downloads.resolve().parents:
        return ("ERROR: refusing to back up ~/grim-downloads into "
                "itself (pick another folder)")
    try:
        downloads.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return f"ERROR: cannot create ~/grim-downloads: {e}"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_name = re.sub(r"[^A-Za-z0-9_.\-]", "_", src.name) or "folder"
    archive = downloads / f"grim-backup-{safe_name}-{stamp}.tar.gz"
    n = 1
    while archive.exists():
        archive = downloads / f"grim-backup-{safe_name}-{stamp}-{n}.tar.gz"
        n += 1
    files, skipped = 0, 0
    try:
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(src, arcname=src.name, recursive=False)
            for root, dirs, names in os.walk(src, followlinks=False):
                from core.harness import is_protected_path as _prot
                dirs[:] = [d for d in dirs
                           if not os.path.islink(os.path.join(root, d))
                           and not _prot(os.path.join(root, d))]
                for d in dirs:
                    tar.add(os.path.join(root, d),
                            arcname=os.path.relpath(
                                os.path.join(root, d), src.parent),
                            recursive=False)
                for name in names:
                    fp = os.path.join(root, name)
                    if os.path.islink(fp) or not os.path.isfile(fp) \
                            or _prot(fp):
                        skipped += 1
                        continue
                    tar.add(fp, arcname=os.path.relpath(fp, src.parent),
                            recursive=False)
                    files += 1
                    if files > _MAX_WALK:
                        raise OSError(f"more than {_MAX_WALK} files; "
                                      "split the backup")
    except (OSError, tarfile.TarError) as e:
        try:
            archive.unlink()
        except OSError:
            pass
        return f"ERROR: backup failed, partial archive removed: {e}"
    # Verify: reopen, count members, hash the archive.
    try:
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        size = archive.stat().st_size
    except (OSError, tarfile.TarError) as e:
        return f"ERROR: backup written but verification failed: {e}"
    if not members or size == 0:
        return "ERROR: backup verification failed (empty archive)"
    return _cap(
        f"💾 Backup verified: {archive} ({_human(size)}, "
        f"{files} file(s), {len(members)} archive entries"
        + (f", {skipped} symlink/special skipped" if skipped else "")
        + f", sha256 {digest[:16]}…)")


def _restore_backup(target, text):
    archive = _in_home(target)
    if archive is None or not archive.is_file() \
            or archive.is_symlink():
        return _bad("backup archive (file inside your home)", target)
    if not archive.name.lower().endswith((".tar.gz", ".tgz")):
        return _bad("backup archive (.tar.gz)", target)
    dest = _in_home(text)
    if dest is None:
        return _bad("restore destination (folder inside your home)",
                    text)
    if dest.exists() and not dest.is_dir():
        return f"ERROR: restore destination is not a folder: {dest}"
    if dest.exists() and _symlinked_components(dest):
        return ("ERROR: restore destination is symlinked -- "
                "refusing to extract through a symlink")
    try:
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
    except (OSError, tarfile.TarError) as e:
        return f"ERROR: cannot read backup archive: {e}"
    # Validate EVERY member before extracting anything.
    plan = []
    for m in members:
        name = m.name
        if (not name or name.startswith(("/", "\\"))
                or "\x00" in name
                or ".." in Path(name).parts
                or m.issym() or m.islnk()
                or not (m.isfile() or m.isdir())):
            return (f"ERROR: unsafe archive member {name!r} "
                    "(traversal/link/special file) -- restore "
                    "refused, nothing extracted")
        out_path = Path(os.path.normpath(dest / name))
        if dest != out_path and dest not in out_path.parents:
            return (f"ERROR: archive member {name!r} escapes the "
                    "destination -- restore refused, nothing extracted")
        try:
            from core.harness import is_protected_path as _prot2
            if _prot2(str(out_path)):
                return (f"ERROR: archive member {name!r} targets a "
                        "protected path -- restore refused")
        except Exception:
            pass
        if m.isfile() and out_path.exists():
            return (f"ERROR: restore would overwrite existing file "
                    f"{out_path} -- refused, nothing extracted "
                    "(pick an empty destination folder)")
        plan.append((m, out_path))
    extracted = 0
    try:
        dest.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive, "r:gz") as tar:
            for m, out_path in plan:
                if m.isdir():
                    out_path.mkdir(parents=True, exist_ok=True)
                    continue
                out_path.parent.mkdir(parents=True, exist_ok=True)
                if _symlinked_components(out_path.parent):
                    return ("ERROR: symlinked folder appeared during "
                            "restore -- stopped, check "
                            f"{out_path.parent}")
                src_fh = tar.extractfile(m)
                if src_fh is None:
                    return f"ERROR: cannot extract {m.name!r}"
                with src_fh, open(out_path, "wb") as fh:
                    shutil.copyfileobj(src_fh, fh)
                os.chmod(out_path, m.mode & 0o755)
                extracted += 1
                if out_path.stat().st_size != m.size:
                    return (f"ERROR: restored file size mismatch: "
                            f"{out_path}")
    except (OSError, tarfile.TarError) as e:
        return f"ERROR: restore failed part-way: {e}"
    return _cap(f"💾 Restore verified: {extracted} file(s) from "
                f"{archive.name} into {dest} (no overwrites, "
                "traversal-checked).")


# --- crash logs / service recovery / diagnostics ------------------------
def _crash_logs():
    rc, out, err = _run(["journalctl", "-p", "err", "-b",
                         "--no-pager", "-n", "15", "-o", "short"],
                        timeout=30)
    if rc != 0:
        return _fail("journalctl", rc, out, err, read_only=True)
    lines = [l.strip() for l in out.splitlines()
             if l.strip() and not l.startswith("--")]
    rc2, out2, _ = _run(["coredumpctl", "list", "--no-pager",
                         "--no-legend"], timeout=30)
    crashes = []
    if rc2 == 0:
        for line in out2.splitlines()[-5:]:
            parts = line.split()
            if len(parts) >= 6:
                crashes.append(" ".join(parts[:2]) + " " + parts[-1])
    head = (f"📜 Journal errors this boot ({len(lines)} shown)"
            if lines else "📜 Journal: no error entries this boot")
    body = _items([l[:160] for l in lines]) if lines else ""
    tail = ("\n💥 Recent coredumps: " + "; ".join(crashes)) \
        if crashes else ""
    return _cap(head + (":\n" + body if body else ".") + tail)


_UNIT = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9_.@:\\\-]{0,127}"
    r"(?:\.(?:service|socket|timer|mount|target|path|slice|scope))?")


def _service_recovery(target):
    unit = str(target or "").strip()
    if not _UNIT.fullmatch(unit) or ".." in unit:
        return _bad("systemd unit name", target)
    if "." not in unit:
        unit += ".service"
    # Prefer a user unit (no privilege needed); grim-helper has no
    # service verb by design, so system units go via systemctl and
    # polkit decides -- --no-ask-password, never a password prompt.
    rc, _, _ = _run(["systemctl", "--user", "cat", unit], timeout=30)
    user_scope = rc == 0
    scope = ["--user"] if user_scope else []
    rc, out, err = _run(["systemctl", *scope, "--no-ask-password",
                         "restart", unit], timeout=120)
    if rc != 0:
        if re.search(r"interactive authentication|access denied|"
                     r"not authorized", f"{out}{err}", re.I):
            return (f"ERROR: restarting {unit} needs admin "
                    "authentication, which Grim cannot provide. "
                    f"Run: sudo systemctl restart {unit}")
        return _fail(f"systemctl restart {unit}", rc, out, err,
                     read_only=False)
    rc2, state, _ = _run(["systemctl", *scope, "is-active", unit],
                         timeout=30)
    state = state.strip()
    where = "user" if user_scope else "system"
    if rc2 == 0 and state == "active":
        return (f"🔄 Service {unit} ({where}) restarted "
                "(verified: active).")
    return (f"🔄 Service {unit} ({where}) restart sent; state now: "
            f"{state or 'unknown'} — check crash_logs if it should "
            "be running.")


def _diagnostics_full():
    lines = [_local_status()]
    rc, out, err = _run(["systemctl", "--failed", "--no-legend",
                         "--plain"], timeout=30)
    if rc != 0:
        lines.append("⚠️ failed units: check unavailable "
                     f"({_cap((err or out).strip(), 80)})")
    else:
        failed = [l.split()[0].lstrip("●") for l in out.splitlines()
                  if l.strip()]
        lines.append("✅ failed units: none" if not failed else
                     f"⚠️ failed units ({len(failed)}): "
                     + ", ".join(failed[:6]))
    rc, out, err = _run(["apt", "list", "--upgradable"], timeout=60)
    if rc != 0:
        lines.append("📦 updates: check unavailable")
    else:
        n = sum(1 for l in out.splitlines()
                if re.match(r"[^/\s]+/\S+\s+\S+", l)
                and "Listing" not in l)
        lines.append(f"📦 updates pending: {n}")
    rc, out, err = _run(["journalctl", "-p", "err", "-b",
                         "--no-pager", "-n", "50", "-q"], timeout=30)
    if rc != 0:
        lines.append("📜 journal errors: check unavailable")
    else:
        n = len([l for l in out.splitlines() if l.strip()])
        lines.append(f"📜 journal error lines this boot (last 50 "
                     f"window): {n}")
    aliases = _ssh_aliases()
    lines.append("🌐 ssh aliases: "
                 + (str(len(aliases)) if aliases is not None
                    else "no ~/.ssh/config"))
    lines.append(_cleanup_scan())
    return _cap("🩺 Diagnostics:\n" + "\n".join(lines))


# --- dispatch ----------------------------------------------------------
def action(action, target="", text="") -> str:
    a = str(action or "").strip().lower()
    t = str(target or "").strip()
    if a == "ssh_hosts":
        return _ssh_hosts()
    if a == "ssh_test":
        return _ssh_test(t)
    if a == "sftp_list":
        return _sftp_list(t)
    if a == "remote_status":
        return _remote_status(t)
    if a == "updates_check":
        return _updates_check()
    if a == "package_repair_check":
        return _package_repair_check()
    if a == "cleanup_scan":
        return _cleanup_scan()
    if a == "cleanup_run":
        return _cleanup_run(t)
    if a == "backup_home":
        return _backup_home(t)
    if a == "restore_backup":
        return _restore_backup(t, text)
    if a == "crash_logs":
        return _crash_logs()
    if a == "service_recovery":
        return _service_recovery(t)
    if a == "diagnostics_full":
        return _diagnostics_full()
    return (f"ERROR: unknown remote_recovery action {a!r}. Use: "
            + "/".join(ACTIONS))
