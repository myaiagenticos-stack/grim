"""Grim file hands 📁🦀 Direct Rust binary + direct Python, instant.

Live-test fixes: friendly case-insensitive paths everywhere
(Desktop/x == desktop/x == ~/Desktop/x == ~/desktop/x), trash listing,
write_file / copy_many / copy_all_images, and post-condition verification
with exact absolute paths (never fake success).
"""
import difflib, os, re, shutil, subprocess

_HERE = os.path.dirname(os.path.abspath(__file__))
BIN = (os.environ.get("GRIM_FILES_BIN") or shutil.which("grim-files") or
       os.path.join(_HERE, "..", "rust", "grim-files", "grim-files-linux-x86_64"))

def available() -> bool:
    return bool(BIN and os.path.isfile(BIN) and os.access(BIN, os.X_OK))

def _rust_action(action_name: str, target: str = "", dest: str = "") -> str:
    # Shield: ONLY find may reach the Rust binary through this wrapper.
    # Every mutating command (trash/rename/move/copy/mkdir/open/...)
    # is Python-guarded above; a stale/dangerous binary command must
    # never become reachable via an unknown-action fallback.
    if (action_name or "").strip().lower().replace("-", "_") != "find":
        return (f"ERROR: rust route blocked for '{action_name}' "
                "(grim-files via wrapper is find-only)")
    if not available():
        return ("ERROR: grim-files Rust binary missing. "
                "Run: cd rust/grim-files && ./build.sh")
    args = [BIN, action_name.strip().lower(), target]
    if dest:
        args.append(dest)
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=30)
        out = (r.stdout or r.stderr or "").strip()
        kept = []
        for line in out.splitlines():
            cand = line.strip()
            if os.path.isabs(cand) and not _guard_home_lstat(cand):
                continue  # never surface protected paths from find
            kept.append(line)
        return "\n".join(kept).strip()[:4000]
    except Exception as e:
        return f"ERROR: grim-files failed: {e}"

# --- 🧭 Path normalization (single source of truth for file paths) ---
# Friendly first segment, case-insensitive -> real folder under HOME.
FRIENDLY_DIRS = {
    "desktop": "Desktop",
    "downloads": "Downloads", "download": "Downloads",
    "documents": "Documents", "docs": "Documents",
    "pictures": "Pictures", "photos": "Pictures", "picture": "Pictures",
    "screenshots": os.path.join("Pictures", "Screenshots"),
    "screenshot": os.path.join("Pictures", "Screenshots"),
    "music": "Music", "songs": "Music",
    "videos": "Videos", "movies": "Videos", "video": "Videos",
    "home": "",
    "trash": os.path.join(".local", "share", "Trash", "files"),
}

def _home() -> str:
    return os.path.expanduser("~")

def _map_friendly(parts):
    """parts: path segments relative to HOME. Map friendly 1st segment."""
    if not parts:
        return _home()
    mapped = FRIENDLY_DIRS.get(parts[0].lower())
    if mapped is None:
        return os.path.join(_home(), *parts)
    base = os.path.join(_home(), mapped) if mapped else _home()
    return os.path.join(base, *parts[1:]) if len(parts) > 1 else base

def normalize_path(p) -> str:
    """Absolute path for any voice-style path. HOME is read fresh each call.

    'Desktop/x' == 'desktop/x' == '~/Desktop/x' == '~/desktop/x',
    'screenshots/a.png' -> ~/Pictures/Screenshots/a.png,
    '/home/<anyone>/Desktop/x' -> real ~/Desktop/x (hallucinated
    username remapped), 'trash' ->
    ~/.local/share/Trash/files, 'home'/'~'/'' -> HOME, other relative
    paths are taken relative to HOME, absolute paths pass through
    (a lowercase friendly segment right under HOME is still mapped when
    the literal path does not exist).
    """
    raw = str(p or "").strip().strip('"').strip("'").strip()
    if raw in ("", "~", "."):
        return _home()
    raw = os.path.expandvars(raw)
    if raw == "~" or raw.startswith("~/") or re.match(
            r"^~[A-Za-z0-9_.\-]+(/|$)", raw):
        # '~/x' and '~<anyone>/x' (model hallucinates the username,
        # e.g. ~mirza/Desktop) both mean the REAL user's home.
        rest = raw.split("/", 1)[1] if "/" in raw else ""
        parts = [s for s in rest.split("/") if s not in ("", ".")]
        return os.path.normpath(_map_friendly(parts)) if parts else _home()
    if os.path.isabs(raw):
        cand = os.path.normpath(raw)
        home = os.path.normpath(_home())
        if cand == home or cand.startswith(home + os.sep):
            rel = os.path.relpath(cand, home)
            parts = [s for s in rel.split(os.sep) if s not in ("", ".")]
            mapped = os.path.normpath(_map_friendly(parts)) if parts else home
            # Exact existing path wins; otherwise friendly mapping wins
            # (e.g. /home/mirza/desktop/new.txt -> ~/Desktop/new.txt).
            if mapped != cand and not os.path.lexists(cand):
                return mapped
            return cand
        # Foreign home: /home/<anyone>/Desktop/x (or /Users/<anyone>/x)
        # where <anyone> is not the real user -> remap onto the real
        # HOME with friendly mapping. The guard would BLOCK the literal
        # path as outside-home anyway; the model means Mirza's Desktop.
        segs = [s for s in cand.split(os.sep) if s not in ("", ".")]
        if len(segs) >= 2 and segs[0].lower() in ("home", "users"):
            rest = segs[2:]
            return (os.path.normpath(_map_friendly(rest))
                    if rest else _home())
        return cand
    parts = [s for s in raw.split("/") if s not in ("", ".")]
    # 'home/<anyone>/Desktop/x' relative form of the same hallucination.
    if len(parts) >= 3 and parts[0].lower() in ("home", "users") \
            and parts[2].lower() in FRIENDLY_DIRS:
        parts = parts[2:]
    return os.path.normpath(_map_friendly(parts)) if parts else _home()

def _expand(p):
    """Back-compat alias (zip/analytics used this name)."""
    return normalize_path(p)

def _is_friendly_dir_token(p) -> bool:
    """True for 'desktop', 'Downloads/', '~/Pictures' style dir tokens."""
    raw = str(p or "").strip().rstrip("/")
    if raw.startswith("~/"):
        raw = raw[2:]
    return raw.lower() in FRIENDLY_DIRS

# --- 🛡️ Protected paths (DevOps Wave2 FIX-B) ---
# Block dotfiles/dotdirs by DEFAULT (only Trash under .local/share is
# excepted), plus .env*, autostart, shell rc, .gnupg/.aws/keyrings,
# browser profiles and Grim's own data. A shared predicate from
# core.harness is OR-ed in when present (parallel agent owns it);
# the local copy below is the floor, never weaker.
_RC_FILES = {".bashrc", ".zshrc", ".profile", ".bash_profile",
             ".bash_login", ".bash_logout", ".zprofile", ".zshenv",
             ".zlogin", ".zlogout", ".inputrc", ".xprofile",
             ".xsessionrc", ".pam_environment", ".netrc", ".gitconfig"}
# Secret basenames are protected WHEREVER they appear (not only under
# ~/.ssh or ~/.aws): a copy named id_rsa / credentials on the Desktop
# is still a credential. ".pub" public keys stay readable.
_SECRET_BASENAMES = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
                     "id_ecdsa_sk", "id_ed25519_sk", "id_xmss",
                     "credentials", "credential", ".credentials",
                     "passwd", "shadow", "htpasswd", ".htpasswd",
                     "recovery.key", "vault.key"}
_BROWSER_PROFILE_PARTS = {"browser-profile", "brave-profile", "bravesoftware", "google-chrome",
                          "google-chrome-beta", "chromium", "firefox",
                          "mozilla", "vivaldi", "opera", "microsoft-edge",
                          "keyrings", "gnome-keyring"}
_TRASH_REL = [".local", "share", "Trash"]

def _local_is_protected_rel(rel) -> bool:
    rel = [str(x) for x in (rel or []) if str(x) not in ("", ".")]
    if not rel or rel == [".."]:
        return False
    low = [x.lower() for x in rel]
    if low[:3] == [".local", "share", "trash"]:
        # Trash itself is the ONE dotdir exception; its contents are
        # still checked (a trashed .env stays protected).
        rel, low = rel[3:], low[3:]
        if not rel:
            return False
    if any(part.startswith(".") for part in rel):
        return True  # dotfile/dotdir anywhere in the path
    base = low[-1]
    if base in _SECRET_BASENAMES or base.startswith("credentials.") or \
            base.startswith(".env") or base.endswith(".env") or \
            base in _RC_FILES or \
            base.endswith((".pem", ".key", ".p12", ".pfx", ".keystore",
                           ".kdbx")):
        return True
    if any(part in _BROWSER_PROFILE_PARTS for part in low):
        return True
    if low[:2] == [".config", "autostart"] or "autostart" in low[:3]:
        return True
    if low[:3] == [".local", "share", "grim"] or low[:2] == [".config", "grim"]:
        return True
    return False

def _shared_is_protected_rel(rel) -> bool:
    """core.harness shared predicate if present; False otherwise.
    OR-ed with the local copy so a weaker/absent shared version can
    never open a hole, and a stronger one is honoured immediately."""
    try:
        from core import harness as _h
    except Exception:
        return False
    for name in ("is_protected_rel", "_is_protected_rel"):
        fn = getattr(_h, name, None)
        if callable(fn):
            try:
                return bool(fn(list(rel)))
            except Exception:
                return False
    return False

def is_protected_rel(rel) -> bool:
    return _local_is_protected_rel(rel) or _shared_is_protected_rel(rel)

def _rel_parts(path, home=None):
    home = home or os.path.realpath(_home())
    real = os.path.realpath(path)
    if real != home and not real.startswith(home + os.sep):
        return None
    return os.path.relpath(real, home).split(os.sep)

def _has_symlink_component(path, include_final=True) -> bool:
    """True if any existing component of path at/below HOME is a
    symlink (final component optional). Writing/copying through a
    symlinked dir silently redirects the operation — refuse it."""
    home = os.path.realpath(_home())
    lexical = os.path.normpath(os.path.abspath(str(path)))
    # Anchor on the lexical home too (HOME itself may be a symlink).
    for anchor in {home, os.path.normpath(os.path.abspath(_home()))}:
        if lexical == anchor:
            return False
        if lexical.startswith(anchor + os.sep):
            parts = os.path.relpath(lexical, anchor).split(os.sep)
            cur = anchor
            check = parts if include_final else parts[:-1]
            for part in check:
                cur = os.path.join(cur, part)
                if os.path.islink(cur):
                    return True
            return False
    return os.path.islink(lexical) if include_final else False

def _guard_home(path, reject_symlinks=False):
    home = os.path.realpath(_home())
    real = os.path.realpath(path)
    if not (real == home or real.startswith(home + os.sep)):
        return False
    rel = os.path.relpath(real, home).split(os.sep)
    if is_protected_rel(rel):
        return False
    # Lexical check too: ~/Desktop/.env -> real target may be a
    # harmless name, but the named path is still a dotfile.
    lexical = os.path.normpath(os.path.abspath(str(path)))
    for anchor in {home, os.path.normpath(os.path.abspath(_home()))}:
        if lexical.startswith(anchor + os.sep):
            if is_protected_rel(os.path.relpath(lexical, anchor).split(os.sep)):
                return False
            break
    if reject_symlinks and _has_symlink_component(path):
        return False
    return True

def _guard_home_lstat(path):
    """Guard for operating on a symlink ITSELF (trash/rename/info):
    the link's parent must resolve inside home and outside protected
    dirs, and the lexical target must not be a protected path — but
    the link target is NOT followed, so ~/Desktop/link -> /etc can
    be trashed/renamed/inspected as a link. A path THROUGH a symlink
    into protected territory still blocks (parent resolution)."""
    home = os.path.realpath(_home())
    lexical = os.path.normpath(os.path.abspath(str(path)))
    if lexical == home or lexical == os.path.normpath(os.path.abspath(_home())):
        return False
    parent_real = os.path.realpath(os.path.dirname(lexical) or home)
    if not (parent_real == home or parent_real.startswith(home + os.sep)):
        return False
    resolved = os.path.join(parent_real, os.path.basename(lexical))
    if is_protected_rel(os.path.relpath(resolved, home).split(os.sep)):
        return False
    for anchor in {home, os.path.normpath(os.path.abspath(_home()))}:
        if lexical.startswith(anchor + os.sep):
            if is_protected_rel(os.path.relpath(lexical, anchor).split(os.sep)):
                return False
            break
    else:
        return False
    return True

def _hardlink_error(path):
    """BLOCKED string if path is a regular file with st_nlink > 1.

    A hard link is an alias the path guard cannot see: ~/Desktop/x.txt
    hard-linked to ~/.ssh/id_rsa has a harmless name and realpath, but
    reading/copying/zipping/opening it leaks the secret and writing it
    truncates the secret. The other link(s) cannot be enumerated
    cheaply, so ANY multi-link regular file is refused for content
    operations (read/copy/write/zip/open). Metadata (info/list) and
    link-itself operations (trash/rename) stay allowed: removing one
    link does not touch the other."""
    try:
        st = os.lstat(path)
    except OSError:
        return ""
    import stat as _stat
    if _stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
        return (f"BLOCKED: hard-linked file refused (nlink={st.st_nlink}): "
                f"{path} (another name for this file may be a protected "
                "secret; copy it with a normal tool first if it is safe)")
    return ""

def _trash_dirs():
    base = os.path.join(_home(), ".local", "share", "Trash")
    return base, os.path.join(base, "files"), os.path.join(base, "info")

def _trash_symlink_error():
    """ERROR string if any Trash path component is a symlink (or
    resolves somewhere other than the real Trash dir), else ''.
    A symlinked Trash would turn list/empty/trash into operations
    on an attacker-chosen directory."""
    home_real = os.path.realpath(_home())
    cur = _home()
    for part in (".local", "share", "Trash", "files"):
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            return (f"BLOCKED: Trash path component is a symlink: {cur} "
                    "(refusing to follow a symlinked Trash)")
    _base, files, info = _trash_dirs()
    if os.path.islink(info):
        return (f"BLOCKED: Trash info dir is a symlink: {info} "
                "(refusing to follow a symlinked Trash)")
    if os.path.lexists(files):
        want = os.path.join(home_real, ".local", "share", "Trash", "files")
        if os.path.realpath(files) != want:
            return (f"BLOCKED: Trash resolves outside its real location: "
                    f"{files} -> {os.path.realpath(files)}")
    return ""

def _human(n):
    if n < 1024:
        return f"{n} B"
    if n < 1024 ** 2:
        return f"{n / 1024:.1f} KB"
    if n < 1024 ** 3:
        return f"{n / 1024 ** 2:.1f} MB"
    return f"{n / 1024 ** 3:.2f} GB"

# --- 📋 Listing (incl. trash + pictures/screenshots friendly) ---
def list_dir(path) -> str:
    d = normalize_path(path)
    if os.path.normpath(d) == os.path.normpath(normalize_path("trash")):
        err = _trash_symlink_error()
        if err:
            return err
    if not _guard_home(d):
        return f"BLOCKED: outside home / protected: {d}"
    if not os.path.isdir(d):
        return f"ERROR: folder not found: {d}"
    try:
        names = sorted(os.listdir(d), key=str.lower)
    except OSError as e:
        return f"ERROR: cannot list {d}: {e}"
    # Never surface protected/dot entries in a listing.
    names = [n for n in names
             if _guard_home_lstat(os.path.join(d, n))]
    rows = []
    for name in names[:100]:
        full = os.path.join(d, name)
        if os.path.isdir(full) and not os.path.islink(full):
            rows.append(f"📁 {name}")
        else:
            try:
                size = _human(os.path.getsize(full))
            except OSError:
                size = "?"
            rows.append(f"📄 {name} {size}")
    head = f"{d} ({len(names)} items)"
    return head + ("\n" + "\n".join(rows) if rows else "\n(empty)")

def _gio_trash_list():
    """`gio trash --list` output lines, or None if gio unavailable/fails."""
    gio = shutil.which("gio")
    if not gio:
        return None
    try:
        r = subprocess.run([gio, "trash", "--list"], capture_output=True,
                           text=True, timeout=15)
    except Exception:
        return None
    if r.returncode != 0:
        return None
    return [l.strip() for l in (r.stdout or "").splitlines() if l.strip()]

def _gio_trash_empty():
    """`gio trash --empty` directly -> (ok, detail). Patchable in
    tests. HOME/XDG pinned to the same Trash dir cleared below, so
    gio and the directory clear can never target different trash."""
    gio = shutil.which("gio")
    if not gio:
        return False, "gio not installed"
    env = {**os.environ, "HOME": _home(),
           "XDG_DATA_HOME": os.path.join(_home(), ".local", "share")}
    try:
        r = subprocess.run([gio, "trash", "--empty"],
                           capture_output=True, text=True,
                           timeout=60, env=env)
    except Exception as e:
        return False, f"gio trash --empty failed to run: {e}"
    detail = ((r.stderr or r.stdout or "").strip().splitlines()
              or [""])[0][:200]
    return r.returncode == 0, detail


def empty_trash() -> str:
    """Empty Trash NOW: `gio trash --empty` direct, then clear the
    Trash files/ + info/ dirs directly, then verify both empty.
    No confirm in this code path -- the permission-mode gate is
    handled by the caller/harness before dispatch; asking again
    here was the live double-confirm bug. Symlinked Trash refused."""
    err = _trash_symlink_error()
    if err:
        return err
    _base, files_dir, info_dir = _trash_dirs()
    def _names(d):
        try:
            return sorted(os.listdir(d)) if os.path.isdir(d) else []
        except OSError:
            return []
    before = _names(files_dir)
    gio_ok, gio_detail = _gio_trash_empty()
    removed, failed = 0, []
    for d in (files_dir, info_dir):
        for name in _names(d):
            pth = os.path.join(d, name)
            try:
                if os.path.islink(pth) or not os.path.isdir(pth):
                    os.remove(pth)
                else:
                    shutil.rmtree(pth)
                if d == files_dir:
                    removed += 1
            except OSError as e:
                failed.append(f"{pth}: {e}")
    left = _names(files_dir) + _names(info_dir)
    if failed or left:
        return (f"ERROR: trash empty incomplete: removed "
                f"{removed}/{len(before)} item(s); "
                f"still present: {', '.join(left[:10]) or 'none'}; "
                f"failed: {'; '.join(failed[:5]) or 'none'}"
                + (f"; gio: {gio_detail}" if gio_detail else ""))
    via = "gio trash --empty + Trash dir clear" if gio_ok else \
        f"Trash dir clear (gio unavailable: {gio_detail or 'failed'})"
    if not before:
        return f"🗑️ Trash is already empty: 0 item(s) (verified via {via})."
    return (f"🗑️ Trash emptied: {len(before)} item(s) permanently "
            f"deleted (verified empty via {via}).")


def list_trash() -> str:
    """Trash contents: ~/.local/share/Trash/files, gio fallback."""
    err = _trash_symlink_error()
    if err:
        return err
    trash = normalize_path("trash")
    names = []
    if os.path.isdir(trash):
        try:
            names = sorted(os.listdir(trash), key=str.lower)
        except OSError:
            names = []
    if names:
        rows = []
        for name in names[:100]:
            full = os.path.join(trash, name)
            icon = "📁" if os.path.isdir(full) and not os.path.islink(full) else "📄"
            rows.append(f"{icon} {name}")
        return f"🗑️ Trash: {trash} ({len(names)} items)\n" + "\n".join(rows)
    gio_rows = _gio_trash_list()
    if gio_rows:
        return (f"🗑️ Trash ({len(gio_rows)} items, via gio trash --list)\n"
                + "\n".join(gio_rows[:100]))
    return f"🗑️ Trash is empty: {trash} (0 items)"

# --- ✍️ Direct write / copy helpers (verified, exact paths) ---
MAX_WRITE_BYTES = 1_000_000
COPY_MANY_MAX_SOURCES = 100
COPY_MAX_ENTRIES = 10_000
UNZIP_MAX_TOTAL_BYTES = 500_000_000
UNZIP_MAX_ENTRIES = 10_000
ZIP_MAKE_MAX_ENTRIES = 10_000
ZIP_MAKE_MAX_TOTAL_BYTES = 500_000_000

def write_file(path, content="") -> str:
    """Write text file directly. Creates parent folders, verifies bytes.
    Size-capped; symlink destination/parents refused (O_NOFOLLOW)."""
    dest = normalize_path(path)
    if not str(path or "").strip():
        return "ERROR: write_file needs a path (e.g. Desktop/notes.txt)"
    if not _guard_home(dest, reject_symlinks=True):
        return f"BLOCKED: outside home / protected / symlinked: {dest}"
    if os.path.isdir(dest):
        return f"ERROR: {dest} is a folder, not a file"
    hl = _hardlink_error(dest)
    if hl:
        return hl
    data = "" if content is None else str(content)
    if len(data.encode("utf-8")) > MAX_WRITE_BYTES:
        return (f"ERROR: write_file content too large "
                f"({len(data.encode('utf-8'))} bytes > {MAX_WRITE_BYTES} cap)")
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if _has_symlink_component(dest):
            return f"BLOCKED: symlinked path component: {dest}"
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC
                     | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
        fd = os.open(dest, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            back = fh.read()
    except OSError as e:
        return f"ERROR: write failed for {dest}: {e}"
    nbytes = len(data.encode("utf-8"))
    if back != data or not os.path.isfile(dest) \
            or os.path.getsize(dest) != nbytes:
        return f"ERROR: write verification failed: {dest}"
    note = ""
    raw_in = str(path or "").strip().strip('"').strip("'")
    if os.path.isabs(raw_in) and os.path.normpath(raw_in) != dest:
        note = f" (path corrected: {raw_in} -> real home)"
    return f"✅ Wrote {nbytes} bytes -> {dest}{note} (verified exists, {os.path.getsize(dest)} bytes)"

def _copy_one(src, dest):
    """Copy file or folder; raise OSError on failure. No overwrite.
    Symlinks are NEVER followed: a symlinked source, or any symlink /
    protected / dot entry inside a copied folder, refuses the copy
    BEFORE anything is written (per-entry src+dst realpath guard)."""
    if os.path.islink(src):
        raise OSError(f"symlink source refused (not followed): {src}")
    hl = _hardlink_error(src)
    if hl:
        raise OSError(hl)
    if os.path.lexists(dest):
        # copy2 would truncate an existing (possibly hard-linked)
        # destination in place; copies here never overwrite.
        raise OSError(f"destination already exists (never overwrite): {dest}")
    if os.path.isdir(src) and (
            os.path.realpath(dest) == os.path.realpath(src)
            or os.path.realpath(dest).startswith(
                os.path.realpath(src) + os.sep)):
        raise OSError(f"destination is inside source folder: {src} -> {dest}")
    if not _guard_home(src, reject_symlinks=True):
        raise OSError(f"protected/outside/symlinked source: {src}")
    if not _guard_home(dest, reject_symlinks=True):
        raise OSError(f"protected/outside/symlinked destination: {dest}")
    if os.path.isdir(src):
        entries = 0
        for root, dirs, files in os.walk(src, followlinks=False):
            for name in dirs + files:
                entries += 1
                if entries > COPY_MAX_ENTRIES:
                    raise OSError(f"folder too large to copy "
                                  f"(> {COPY_MAX_ENTRIES} entries): {src}")
                full = os.path.join(root, name)
                if os.path.islink(full):
                    raise OSError(f"symlink inside folder refused "
                                  f"(not followed): {full}")
                hl = _hardlink_error(full)
                if hl:
                    raise OSError(hl)
                if not _guard_home(full, reject_symlinks=True):
                    raise OSError(f"protected entry inside folder: {full}")
                rel = os.path.relpath(full, src)
                if not _guard_home(os.path.join(dest, rel)):
                    raise OSError(f"protected destination entry: "
                                  f"{os.path.join(dest, rel)}")
        shutil.copytree(src, dest, symlinks=False)
    else:
        shutil.copy2(src, dest, follow_symlinks=False)

def _verified_copy(src, dest) -> bool:
    if not os.path.lexists(dest):
        return False
    if os.path.isfile(src) and not os.path.islink(src):
        return os.path.isfile(dest) and \
            os.path.getsize(dest) == os.path.getsize(src)
    if os.path.isdir(src) and not os.path.islink(src):
        src_files = [os.path.relpath(os.path.join(r, f), src)
                     for r, _, fs in os.walk(src) for f in fs
                     if not os.path.islink(os.path.join(r, f))]
        return all(os.path.lexists(os.path.join(dest, rel))
                   for rel in src_files)
    return True

def _numbered_dest(base, src_is_file, n):
    if src_is_file:
        stem, ext = os.path.splitext(base)
        return f"{stem} ({n}){ext}"
    return f"{base} ({n})"

def copy_many(src, dst, count=None) -> str:
    """Two forms, both verified, never overwriting:
    copy_many(folder, dst, count) — copy folder/file N times, numbered
      'name (1)' .. 'name (N)'. dst = destination folder ('desktop',
      '~/Desktop', existing dir) -> copies inside it; otherwise dst is
      the base name. Existing numbered copies are skipped.
    copy_many([src1, src2, ...], dst_dir) — copy each source into
      dst_dir (collision -> 'name (1)'). No count = single copy form.
    """
    if isinstance(src, (list, tuple)):
        if len(src) > COPY_MANY_MAX_SOURCES:
            return (f"ERROR: copy_many source count {len(src)} exceeds "
                    f"cap {COPY_MANY_MAX_SOURCES}")
        d = normalize_path(dst)
        if not _guard_home(d, reject_symlinks=True):
            return f"BLOCKED: destination outside home / protected / symlinked: {d}"
        for item in src:  # dest inside a source folder = recursive copy
            s0 = normalize_path(item)
            if os.path.isdir(s0) and not os.path.islink(s0) and \
                    os.path.realpath(s0) != os.path.realpath(_home()) and (
                    os.path.realpath(d) == os.path.realpath(s0)
                    or os.path.realpath(d).startswith(
                        os.path.realpath(s0) + os.sep)):
                return (f"ERROR: copy_many destination is inside source "
                        f"folder: {s0} -> {d} (refused before copying)")
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as e:
            return f"ERROR: cannot create destination {d}: {e}"
        done, failed = [], []
        for item in src:
            s = normalize_path(item)
            if os.path.realpath(s) == os.path.realpath(_home()):
                failed.append(f"{s} (home itself refused as copy source)")
                continue
            if os.path.islink(s):
                failed.append(f"{s} (symlink refused, not followed)")
                continue
            if not _guard_home(s, reject_symlinks=True) \
                    or not os.path.lexists(s):
                failed.append(f"{s} (missing/protected/symlinked)")
                continue
            dest = os.path.join(d, os.path.basename(s.rstrip("/")))
            n = 1
            while os.path.lexists(dest):
                dest = _numbered_dest(
                    os.path.join(d, os.path.basename(s.rstrip("/"))),
                    os.path.isfile(s), n)
                n += 1
            try:
                _copy_one(s, dest)
            except (OSError, shutil.Error) as e:
                failed.append(f"{s}: {e}")
                continue
            if _verified_copy(s, dest):
                done.append(dest)
            else:
                failed.append(f"{s}: verification failed")
        out = f"✅ Copied {len(done)} item(s) -> {d}"
        if done:
            out += "\n" + "\n".join(done[:50])
        if failed:
            out += "\nERROR: failed: " + "; ".join(failed)
        return out
    if count is None:
        count = 1
    try:
        n_wanted = int(str(count).strip())
    except (TypeError, ValueError):
        return f"ERROR: copy_many count must be a number, got {count!r}"
    if not 1 <= n_wanted <= 100:
        return f"ERROR: copy_many count must be 1-100, got {n_wanted}"
    s = normalize_path(src)
    if os.path.realpath(s) == os.path.realpath(_home()):
        return "BLOCKED: copy_many source is home itself (refused)"
    if os.path.islink(s):
        return f"BLOCKED: symlink source refused (not followed): {s}"
    if not _guard_home(s, reject_symlinks=True):
        return f"BLOCKED: outside home / protected / symlinked: {s}"
    if not os.path.lexists(s):
        return f"ERROR: not found: {s}"
    d_raw = str(dst or "").strip()
    d = normalize_path(dst)
    if not _guard_home(d, reject_symlinks=True):
        return f"BLOCKED: destination outside home / protected / symlinked: {d}"
    if _is_friendly_dir_token(d_raw) or d_raw.endswith("/") or os.path.isdir(d):
        base = os.path.join(d, os.path.basename(s.rstrip("/")))
    else:
        base = d
    if os.path.isdir(s) and (
            os.path.realpath(d) == os.path.realpath(s)
            or os.path.realpath(d).startswith(os.path.realpath(s) + os.sep)
            or os.path.realpath(base).startswith(
                os.path.realpath(s) + os.sep)):
        return (f"ERROR: copy_many destination is inside source "
                f"folder: {s} -> {d} (refused before copying)")
    src_is_file = os.path.isfile(s)
    made, errors = [], []
    n = 1
    while len(made) < n_wanted and n <= n_wanted + 1000:
        dest = _numbered_dest(base, src_is_file, n)
        n += 1
        if os.path.lexists(dest):
            continue
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            _copy_one(s, dest)
        except OSError as e:
            errors.append(f"{dest}: {e}")
            break
        if _verified_copy(s, dest):
            made.append(dest)
        else:
            errors.append(f"{dest}: verification failed")
            break
    if len(made) != n_wanted:
        return (f"ERROR: copied {len(made)}/{n_wanted} from {s}. "
                + "; ".join(errors)
                + ("\nMade:\n" + "\n".join(made) if made else ""))
    return (f"✅ Copied {s} x{n_wanted}:\n" + "\n".join(made))

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".tiff", ".tif",
              ".bmp"}

def copy_all_images(src_dir, dst_dir) -> str:
    """Copy all images (jpg/png/webp/gif/tiff/bmp) src -> dst, recursively,
    preserving subfolders. Existing files skipped, never overwritten;
    each copy size-verified. Reports exact destination + counts.
    """
    s, d = normalize_path(src_dir), normalize_path(dst_dir)
    if os.path.realpath(s) == os.path.realpath(_home()):
        return "BLOCKED: copy_all_images source is home itself (refused)"
    if not _guard_home(s, reject_symlinks=True):
        return f"BLOCKED: outside home / protected / symlinked: {s}"
    if not _guard_home(d, reject_symlinks=True):
        return f"BLOCKED: destination outside home / protected / symlinked: {d}"
    if not os.path.isdir(s):
        return f"ERROR: source folder not found: {s}"
    if os.path.realpath(d) == os.path.realpath(s) or \
            os.path.realpath(d).startswith(os.path.realpath(s) + os.sep):
        return f"ERROR: destination is inside source folder: {s} -> {d}"
    try:
        os.makedirs(d, exist_ok=True)
    except OSError as e:
        return f"ERROR: {e}"
    copied, skipped, failed = [], [], []
    for root, dirs, files in os.walk(s, followlinks=False):
        kept = []
        for x in sorted(dirs, key=str.lower):
            full = os.path.join(root, x)
            if os.path.islink(full):
                failed.append(f"{os.path.relpath(full, s)}: "
                              "symlink dir refused (not followed)")
            elif not x.startswith("."):
                kept.append(x)
        dirs[:] = kept
        for name in sorted(files, key=str.lower):
            if os.path.splitext(name)[1].lower() not in IMAGE_EXTS:
                continue
            src_f = os.path.join(root, name)
            rel = os.path.relpath(src_f, s)
            dst_f = os.path.join(d, rel)
            if os.path.islink(src_f):
                failed.append(f"{rel}: symlink refused (not followed)")
                continue
            if _hardlink_error(src_f):
                failed.append(f"{rel}: hard-linked file refused "
                              "(nlink>1, possible secret alias)")
                continue
            if not _guard_home(src_f, reject_symlinks=True):
                failed.append(f"{rel}: protected source refused")
                continue
            if not os.path.isfile(src_f):
                continue
            if os.path.lexists(dst_f):
                skipped.append(rel)
                continue
            if not _guard_home(dst_f, reject_symlinks=True):
                failed.append(f"{rel}: protected/symlinked destination "
                              "refused")
                continue
            try:
                os.makedirs(os.path.dirname(dst_f), exist_ok=True)
                if _has_symlink_component(dst_f):
                    failed.append(f"{rel}: symlinked destination parent "
                                  "refused")
                    continue
                shutil.copy2(src_f, dst_f, follow_symlinks=False)
            except OSError as e:
                failed.append(f"{rel}: {e}")
                continue
            if _verified_copy(src_f, dst_f):
                copied.append(dst_f)
            else:
                failed.append(f"{rel}: verification failed")
    if failed:
        return (f"ERROR: copied {len(copied)} image(s) {s} -> {d}, "
                f"{len(failed)} failed: " + "; ".join(failed))
    out = f"✅ Copied {len(copied)} image(s) {s} -> {d}"
    if copied:
        out += "\n" + "\n".join(copied[:50])
    if skipped:
        out += f"\nSkipped {len(skipped)} already-existing: {', '.join(skipped[:20])}"
    if not copied and not skipped:
        out += "\n(no images found in source folder)"
    return out

# --- 📦 Zip direct (Python zipfile, instant) + 📊 analytics ---
import hashlib, zipfile
from collections import Counter, defaultdict

def zip_action(action, target="", dest=""):
    a = action.strip().lower()
    src = _expand(target)
    if a != "empty_trash" and not _guard_home(src):
        return "BLOCKED: outside home / protected"
    if a in ("zip_list", "zip_read", "unzip"):
        hl = _hardlink_error(src)
        if hl:
            return hl
    if dest and a in ("zip_make", "unzip") and \
            not _guard_home(_expand(dest), reject_symlinks=True):
        return "BLOCKED: destination outside home / protected / symlinked"
    try:
        if a == "zip_list":
            with zipfile.ZipFile(src) as z:
                rows = [f"{i.filename} ({i.file_size} B)" for i in z.infolist()]
            return f"📦 {os.path.basename(src)}: {len(rows)} files\n" + "\n".join(rows[:100])
        if a == "zip_read":
            # dest = file inside zip. Read WITHOUT unzipping.
            with zipfile.ZipFile(src) as z:
                names = z.namelist()
                match = dest if dest in names else next(
                    (n for n in names if dest.lower() in n.lower()), None)
                if not match:
                    return f"ERROR: '{dest}' not in zip. Files: {names[:20]}"
                if is_protected_rel(match.split("/")):
                    return f"BLOCKED: protected file inside zip: {match}"
                info = z.getinfo(match)
                if info.file_size > 5_000_000:
                    return f"ERROR: {match} too large to read ({info.file_size} B)"
                with z.open(match) as fh:
                    data = fh.read(200_000)
            if b"\x00" in data[:4096]:
                return f"📄 {match}: binary, {info.file_size} bytes"
            return f"📄 {match}:\n" + data.decode("utf-8", "replace")[:5000]
        if a == "zip_make":
            if not str(target or "").strip():
                return ("ERROR: zip_make needs a file/folder to zip "
                        "(empty target refused; home is never zipped)")
            if os.path.realpath(src) == os.path.realpath(_home()):
                return "BLOCKED: zip_make of home itself refused"
            if os.path.islink(src):
                return f"BLOCKED: symlink source refused (not followed): {src}"
            hl = _hardlink_error(src)
            if hl:
                return hl
            if not os.path.exists(src):
                return f"ERROR: not found: {src}"
            out = _expand(dest) if dest else src.rstrip("/") + ".zip"
            if not _guard_home(out, reject_symlinks=True):
                return "BLOCKED: outside home / protected / symlinked"
            if os.path.lexists(out):
                return (f"ERROR: destination already exists: {out} "
                        "(zip_make never overwrites; pick a new name)")
            # Pre-scan BEFORE creating the archive: caps + empty +
            # hardlink/protected/symlink skips are decided up front,
            # so a refused zip leaves no partial file behind.
            skipped, entries, total = [], [], 0
            if os.path.isdir(src):
                for root, dirs, files in os.walk(src, followlinks=False):
                    dirs[:] = [x for x in dirs
                               if not os.path.islink(os.path.join(root, x))
                               and _guard_home(os.path.join(root, x))]
                    for f in files:
                        full = os.path.join(root, f)
                        rel = os.path.relpath(full, src)
                        if os.path.islink(full) or \
                                os.path.realpath(full) == os.path.realpath(out):
                            skipped.append(rel)
                            continue
                        if _hardlink_error(full):
                            skipped.append(rel + " (hard-linked)")
                            continue
                        if not _guard_home(full, reject_symlinks=True):
                            skipped.append(rel + " (protected)")
                            continue
                        entries.append(
                            (full, os.path.relpath(
                                full, os.path.dirname(src))))
                        total += os.path.getsize(full)
                        if len(entries) > ZIP_MAKE_MAX_ENTRIES:
                            return (f"ERROR: folder has more than "
                                    f"{ZIP_MAKE_MAX_ENTRIES} files to zip "
                                    f"(cap); refusing: {src}")
                        if total > ZIP_MAKE_MAX_TOTAL_BYTES:
                            return (f"ERROR: folder exceeds zip size cap "
                                    f"({total} B > "
                                    f"{ZIP_MAKE_MAX_TOTAL_BYTES} B); "
                                    f"refusing: {src}")
                if not entries:
                    return (f"ERROR: nothing to zip in {src} (empty folder "
                            f"or only protected/symlink/hard-linked "
                            f"entries; skipped {len(skipped)}). "
                            "No archive created.")
            else:
                entries = [(src, os.path.basename(src))]
                total = os.path.getsize(src)
                if total > ZIP_MAKE_MAX_TOTAL_BYTES:
                    return (f"ERROR: file exceeds zip size cap ({total} B "
                            f"> {ZIP_MAKE_MAX_TOTAL_BYTES} B); refusing")
            # Atomic reserve: O_EXCL|O_NOFOLLOW so a file/symlink
            # planted after the lexists check is never truncated.
            try:
                os.makedirs(os.path.dirname(out), exist_ok=True)
                fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                             | getattr(os, "O_NOFOLLOW", 0), 0o644)
            except FileExistsError:
                return (f"ERROR: destination already exists: {out} "
                        "(zip_make never overwrites; pick a new name)")
            try:
                with os.fdopen(fd, "wb") as fh, \
                        zipfile.ZipFile(fh, "w",
                                        zipfile.ZIP_DEFLATED) as z:
                    for full, arc in entries:
                        z.write(full, arc)
            except BaseException:
                try:
                    os.unlink(out)
                except OSError:
                    pass
                raise
            if not os.path.isfile(out):
                return f"ERROR: zip verification failed: {out} not created"
            note = (f" (skipped {len(skipped)} symlink/protected/"
                    f"hard-linked: {', '.join(skipped[:10])})") if skipped else ""
            return (f"📦 Zipped {len(entries)} file(s) -> {out} "
                    f"({os.path.getsize(out)} B){note}")
        if a == "unzip":
            out = _expand(dest) if dest else os.path.splitext(src)[0]
            if not _guard_home(out, reject_symlinks=True):
                return "BLOCKED: outside home / protected / symlinked"
            with zipfile.ZipFile(src) as z:
                infos = z.infolist()
                if len(infos) > UNZIP_MAX_ENTRIES:
                    return (f"ERROR: zip has {len(infos)} entries "
                            f"(> {UNZIP_MAX_ENTRIES} cap); refusing")
                total = sum(max(0, i.file_size) for i in infos)
                if total > UNZIP_MAX_TOTAL_BYTES:
                    return (f"ERROR: zip uncompressed size {total} B "
                            f"exceeds cap {UNZIP_MAX_TOTAL_BYTES} B; "
                            "refusing (zip bomb guard)")
                for i in infos:
                    mode = (i.external_attr >> 16) & 0o170000
                    if mode == 0o120000:
                        return (f"BLOCKED: zip entry is a symlink: "
                                f"{i.filename}")
                names = z.namelist()
                if len(names) != len(set(names)):
                    return "ERROR: zip has duplicate entries; refusing to extract (would overwrite)"
                existing = []
                for name in names:  # zip-slip + no-overwrite pre-scan
                    target = os.path.join(out, name)
                    if not _guard_home(target):
                        return f"BLOCKED: unsafe zip entry {name}"
                    parent_real = os.path.realpath(os.path.dirname(target))
                    out_real = os.path.realpath(out)
                    if not (parent_real == out_real or
                            parent_real.startswith(out_real + os.sep)):
                        return f"BLOCKED: unsafe zip entry {name} (symlink parent)"
                    if os.path.lexists(target) and not name.endswith("/"):
                        existing.append(name)
                if existing:
                    # Repeat unzip (diary day-2): if EVERY entry is
                    # already there byte-identical, this zip was
                    # already unzipped here -- say so honestly with
                    # the path instead of a confusing failure, and
                    # extract nothing (never overwrite).
                    file_names = [n for n in names
                                  if not n.endswith("/")]
                    def _same(n):
                        full = os.path.join(out, n)
                        if not os.path.isfile(full) or os.path.islink(full) \
                                or os.path.getsize(full) \
                                != z.getinfo(n).file_size:
                            return False
                        hz, hf = hashlib.md5(), hashlib.md5()
                        with z.open(n) as fh:
                            for chunk in iter(lambda: fh.read(65536), b""):
                                hz.update(chunk)
                        with open(full, "rb") as fh:
                            for chunk in iter(lambda: fh.read(65536), b""):
                                hf.update(chunk)
                        return hz.digest() == hf.digest()
                    identical = len(existing) == len(file_names) and \
                        all(_same(n) for n in file_names)
                    if identical:
                        return (f"📂 Already unzipped -> {out} "
                                f"({len(file_names)} file(s) present, "
                                "byte-identical; re-extracting would "
                                "overwrite them, so nothing was "
                                "changed. Give a new dest folder for "
                                "a fresh copy.)")
                    return (f"ERROR: unzip would overwrite {len(existing)} "
                            f"existing file(s): {', '.join(existing[:10])} "
                            f"in {out}; nothing extracted. "
                            f"Pick a new dest, e.g. '{out} (1)'.")
                z.extractall(out)
            if not os.path.isdir(out):
                return f"ERROR: unzip verification failed: {out} not created"
            return f"📂 Unzipped -> {out}"
        if a in ("counts", "by_type", "biggest", "smallest", "duplicates",
                 "empty_trash", "recent"):
            return _analytics(a, src, confirm=dest or target)
    except FileNotFoundError:
        return f"ERROR: not found: {src}"
    except zipfile.BadZipFile:
        return f"ERROR: not a valid zip: {src}"
    except OSError as e:
        return f"ERROR: {e}"
    return None

# Back-compat stub: empty_trash no longer two-step confirms
# (mode gate is the caller's); kept so old tests/imports don't break.
_EMPTY_TRASH_PENDING = {}


def _walk_files(root):
    for dirpath, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if not d.startswith(".")
                   and not os.path.islink(os.path.join(dirpath, d))]
        for f in files:
            if f.startswith("."):
                continue
            p = os.path.join(dirpath, f)
            if os.path.islink(p) or not _guard_home(p):
                continue
            try:
                yield p, os.path.getsize(p), os.path.getmtime(p)
            except OSError:
                continue

def _analytics(a, root, confirm=""):
    if a == "empty_trash":
        # Direct empty; mode gate handled by caller, never a second
        # confirm here (confirm arg accepted for back-compat, ignored).
        return empty_trash()
    if a == "counts":
        rows = []
        for name in ("Pictures", "Videos", "Music", "Documents",
                     "Downloads", "Desktop"):
            d = os.path.join(os.path.expanduser("~"), name)
            files = list(_walk_files(d)) if os.path.isdir(d) else []
            rows.append(f"{name}: {len(files)} files, "
                        f"{sum(s for _, s, _ in files)/1e6:.1f} MB")
        trash = os.path.expanduser("~/.local/share/Trash/files")
        if _trash_symlink_error():
            rows.append("Trash: BLOCKED (symlinked Trash dir)")
        else:
            rows.append(f"Trash: {len(os.listdir(trash)) if os.path.isdir(trash) else 0} items")
        return "\n".join(rows)
    if not os.path.isdir(root):
        return f"ERROR: folder not found: {root}"
    files = list(_walk_files(root))
    if a == "by_type":
        exts = Counter(os.path.splitext(p)[1].lower() or "(none)"
                       for p, _, _ in files)
        return "\n".join(f"{e}: {n}" for e, n in exts.most_common(20))
    if a in ("biggest", "smallest"):
        files.sort(key=lambda x: x[1], reverse=(a == "biggest"))
        return "\n".join(f"{s/1e6:.2f} MB {p}" for p, s, _ in files[:10])
    if a == "recent":
        files.sort(key=lambda x: x[2], reverse=True)
        return "\n".join(p for p, _, _ in files[:15])
    if a == "duplicates":
        by_size = defaultdict(list)
        for p, s, _ in files:
            if s > 0:
                by_size[s].append(p)
        groups = []
        for s, paths in by_size.items():
            if len(paths) < 2:
                continue
            by_hash = defaultdict(list)
            for p in paths:
                if os.path.islink(p) or _hardlink_error(p):
                    continue
                h = hashlib.md5()
                try:
                    with open(p, "rb") as f:
                        for chunk in iter(lambda: f.read(65536), b""):
                            h.update(chunk)
                except OSError:
                    continue
                by_hash[h.hexdigest()].append(p)
            groups += [v for v in by_hash.values() if len(v) > 1]
        if not groups:
            return "✅ No duplicate files found."
        return "\n\n".join("Duplicate:\n" + "\n".join(g) for g in groups[:10])
    return "ERROR: unknown analytics"

# --- 🎯 Dispatcher: normalize + verify, Rust only where it still wins ---
def _dest_for(src, dest_raw, keep_beside=False):
    """Destination path: existing/friendly dir -> inside it, else literal.
    keep_beside (rename/move): a bare new name ('new.txt') means BESIDE
    the source file, not in home root — 'rename Desktop/a.txt to b.txt'
    must give ~/Desktop/b.txt. A bare name with no extension keeps the
    source extension ('rename a.txt to b' -> b.txt)."""
    raw = str(dest_raw or "").strip()
    if keep_beside and raw and "/" not in raw.rstrip("/") \
            and not _is_friendly_dir_token(raw):
        name = raw
        src_ext = os.path.splitext(os.path.basename(src.rstrip("/")))[1]
        if src_ext and not os.path.splitext(name)[1] \
                and os.path.isfile(src):
            name += src_ext
        return os.path.join(os.path.dirname(src.rstrip("/")), name)
    d = normalize_path(dest_raw)
    if _is_friendly_dir_token(dest_raw) or str(dest_raw).endswith("/") \
            or os.path.isdir(d):
        return os.path.join(d, os.path.basename(src.rstrip("/")))
    return d

def _resolve_existing(target, lstat_ok=False):
    """Existing path for target, or None. Bare names ('notes.txt') are
    searched case-insensitively in home + friendly folders (depth 2),
    so rename/move/copy never say 'can't' over a missing folder prefix."""
    p = normalize_path(target)
    if os.path.lexists(p):
        return p
    raw = str(target or "").strip().strip('"').strip("'")
    if not raw or "/" in raw:
        return None
    wanted = raw.lower()
    roots = [_home()] + [normalize_path(k) for k in
                         ("desktop", "documents", "downloads", "pictures",
                          "music", "videos")]
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, dirs, files in os.walk(root):
            depth = os.path.relpath(dirpath, root).count(os.sep)
            dirs[:] = [d for d in dirs if not d.startswith(".")] \
                if depth < 1 else []
            for name in files + dirs:
                if name.lower() == wanted:
                    cand = os.path.join(dirpath, name)
                    if _guard_home_lstat(cand) if lstat_ok else _guard_home(cand):
                        return cand
    return None

def _mkdir(target):
    p = normalize_path(target)
    if not str(target or "").strip():
        return "ERROR: mkdir needs a folder path (e.g. Desktop/new-folder)"
    if not _guard_home(p, reject_symlinks=True) or \
            os.path.realpath(p) == os.path.realpath(_home()):
        return f"BLOCKED: outside home / protected / symlinked: {p}"
    if os.path.isdir(p):
        return f"📁 Folder already exists: {p}"
    if os.path.lexists(p):
        return f"ERROR: {p} exists and is not a folder"
    try:
        os.makedirs(p)
    except OSError as e:
        return f"ERROR: mkdir failed for {p}: {e}"
    if not os.path.isdir(p):
        return f"ERROR: mkdir verification failed: {p} not created"
    return f"📁 Created folder: {p}"

def _copy_or_move(a, target, dest):
    # rename/move operate on a symlink itself (lstat guard); copy
    # follows the link, so copy keeps the full realpath guard.
    src = _resolve_existing(target, lstat_ok=(a in ("rename", "move"))) \
        or normalize_path(target)
    if a == "copy" and os.path.islink(src):
        return f"BLOCKED: symlink source refused (not followed): {src}"
    if a == "copy" and os.path.realpath(src) == os.path.realpath(_home()):
        return "BLOCKED: copy source is home itself (refused)"
    src_ok = _guard_home_lstat(src) if a in ("rename", "move") \
        else _guard_home(src, reject_symlinks=True)
    if not src_ok:
        return f"BLOCKED: outside home / protected / symlinked: {src}"
    if not os.path.lexists(src):
        return (f"ERROR: not found: {src} (also searched home, Desktop, "
                "Documents, Downloads, Pictures by name)")
    if not str(dest or "").strip():
        return f"ERROR: {a} needs a destination"
    dst = _dest_for(src, dest, keep_beside=(a in ("rename", "move")))
    if not _guard_home_lstat(dst) or \
            _has_symlink_component(dst, include_final=False):
        return (f"BLOCKED: destination outside home / protected / "
                f"symlinked parent: {dst}")
    if os.path.normpath(os.path.abspath(dst)) == \
            os.path.normpath(os.path.abspath(src)):
        return f"ERROR: source and destination are the same: {src}"
    if os.path.isdir(src) and not os.path.islink(src) and \
            os.path.realpath(dst).startswith(
            os.path.realpath(src) + os.sep):
        return f"ERROR: cannot {a} a folder into itself: {src} -> {dst}"
    if os.path.lexists(dst):
        return f"ERROR: destination already exists: {dst}"
    try:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if _has_symlink_component(dst, include_final=False):
            return f"BLOCKED: symlinked destination parent: {dst}"
        if a == "copy":
            _copy_one(src, dst)
        else:  # move / rename
            shutil.move(src, dst)
    except (OSError, shutil.Error) as e:
        return f"ERROR: {a} failed {src} -> {dst}: {e}"
    if a == "copy" and not _verified_copy(src, dst):
        return f"ERROR: copy verification failed: {dst}"
    if a != "copy" and (not os.path.lexists(dst) or os.path.lexists(src)):
        return f"ERROR: {a} verification failed: {src} -> {dst}"
    verb = {"copy": "Copied", "rename": "Renamed"}.get(a, "Moved")
    return (f"✅ {verb} {src} -> {dst} (verified: new path exists"
            + (", old path gone)" if a != "copy" else ")"))

def _fuzzy_name_key(name) -> str:
    """Case/space/underscore/hyphen-insensitive filename key:
    'My File_v2.txt' == 'my-file v2.txt' == 'myfilev2.txt'."""
    return re.sub(r"[\s_\-]+", "", str(name or "").casefold())


def _trash_candidates(target):
    """(wanted_name, [(score, path)], searched_dirs) for a trash
    target that does not exist exactly. Lists the parent dir
    (Desktop for a bare name, then home/friendly folders) and
    fuzzy-matches basenames. Protected/dotfile entries are never
    candidates. Score 1.0 = normalized-name equality."""
    raw = str(target or "").strip().strip('"').strip("'")
    wanted = os.path.basename(raw.rstrip("/"))
    if "/" in raw.rstrip("/"):
        dirs = [os.path.dirname(normalize_path(raw))]
    else:
        dirs = [normalize_path(k) for k in
                ("desktop", "home", "documents", "downloads",
                 "pictures")]
    wkey = _fuzzy_name_key(wanted)
    wst, wext = os.path.splitext(wkey)
    scored, searched = [], []
    seen = set()
    for d in dirs:
        if not d or d in seen or not os.path.isdir(d):
            continue
        seen.add(d)
        searched.append(d)
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in names:
            if name.startswith("."):
                continue  # dotfiles/secrets never fuzzy-trashed
            cand = os.path.join(d, name)
            if not _guard_home_lstat(cand):
                continue  # protected guard stays absolute
            key = _fuzzy_name_key(name)
            if key == wkey:
                score = 1.0
            else:
                st, ext = os.path.splitext(key)
                score = difflib.SequenceMatcher(
                    None, wkey, key).ratio()
                if wst and st == wst:
                    score = max(score, 0.92)  # same stem, ext differs
                elif wst and (st.startswith(wst)
                              or wst.startswith(st)):
                    score = max(score, 0.85)
            scored.append((score, cand))
    scored.sort(key=lambda kv: (-kv[0], kv[1].lower()))
    return wanted, scored, searched


def _trash(target):
    # Bare names resolve like rename/move: "notes.txt" finds
    # ~/Desktop/notes.txt instead of failing on ~/notes.txt.
    src = _resolve_existing(target, lstat_ok=True) or normalize_path(target)
    # Protected/outside-home targets BLOCK before any fuzzy
    # listing (~/.ssh/id_rsa must never become a fuzzy search).
    _base, _files, _info_dir = _trash_dirs()
    if os.path.normpath(src) in (os.path.normpath(_base),
                                 os.path.normpath(_files),
                                 os.path.normpath(_info_dir),
                                 os.path.normpath(_home())):
        return f"BLOCKED: refusing to trash Trash/home itself: {src}"
    if not _guard_home_lstat(src):
        return f"BLOCKED: outside home / protected: {src}"
    fuzzy_note = ""
    if not os.path.lexists(src):
        # Live bug 2026-12-19: spoken filename variants (case /
        # spaces / underscores) reported "not found" while the
        # file sat on the Desktop. List the parent/Desktop dir
        # and fuzzy-match; trash only a single clear winner.
        wanted, scored, searched = _trash_candidates(target)
        strong = [(s, p) for s, p in scored if s >= 0.85]
        clear = None
        if len(strong) == 1:
            clear = strong[0][1]
        elif len(strong) > 1 and strong[0][0] >= 1.0 \
                and strong[1][0] < 1.0:
            clear = strong[0][1]
        elif len(strong) > 1 and strong[0][0] - strong[1][0] >= 0.08:
            clear = strong[0][1]
        if clear is None:
            if strong:
                cands = ", ".join(p for _s, p in strong[:6])
                return (f"ERROR: ambiguous trash target {target!r}: "
                        f"{len(strong)} similar files found: {cands}. "
                        "Ask Mirza which exact file; nothing trashed.")
            similar = [p for s, p in scored if s >= 0.45][:6]
            where = ", ".join(searched) or "(no searchable folder)"
            return (f"ERROR: not found: {src} (listed {where}; "
                    + (f"similar names: {', '.join(similar)}"
                       if similar else
                       "no similar names there")
                    + "). Nothing trashed.")
        fuzzy_note = (f" (fuzzy-matched {wanted!r} to the exact "
                      f"discovered path {clear})")
        src = clear
    _base, _files, _info_dir = _trash_dirs()
    if os.path.normpath(src) in (os.path.normpath(_base),
                                 os.path.normpath(_files),
                                 os.path.normpath(_info_dir),
                                 os.path.normpath(_home())):
        return f"BLOCKED: refusing to trash Trash/home itself: {src}"
    # Lstat guard: trashing a symlink trashes the LINK itself, even
    # if it points outside home; ~/.ssh itself stays protected.
    if not _guard_home_lstat(src):
        return f"BLOCKED: outside home / protected: {src}"
    if not os.path.lexists(src):
        return f"ERROR: not found: {src}"
    err = _trash_symlink_error()
    if err:
        return err
    trash_dir = normalize_path("trash")
    info_dir = os.path.join(_home(), ".local", "share", "Trash", "info")
    try:
        os.makedirs(trash_dir, exist_ok=True)
        os.makedirs(info_dir, exist_ok=True)
        name = os.path.basename(src.rstrip("/"))
        dest, i = os.path.join(trash_dir, name), 1
        while os.path.lexists(dest):
            dest = os.path.join(trash_dir, f"{name}.{i}")
            i += 1
        shutil.move(src, dest)
        info_path = os.path.join(info_dir,
                                 os.path.basename(dest) + ".trashinfo")
        if os.path.islink(info_path):
            os.remove(info_path)  # never write through a planted link
        fd = os.open(info_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC
                     | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"[Trash Info]\nPath={src}\n")
    except OSError as e:
        return f"ERROR: trash failed for {src}: {e}"
    if not os.path.lexists(dest) or os.path.lexists(src):
        return f"ERROR: trash verification failed: {src} -> {dest}"
    return f"🗑️ Trashed (recoverable): {src} -> {dest}{fuzzy_note}"

def _info(target):
    p = normalize_path(target)
    # Lstat guard: info describes a symlink itself, never follows it
    # into protected/outside territory.
    if not _guard_home_lstat(p):
        return f"BLOCKED: outside home / protected: {p}"
    if not os.path.lexists(p):
        return f"ERROR: not found: {p}"
    try:
        size = _human(os.lstat(p).st_size)
    except OSError:
        size = ""
    if os.path.islink(p):
        try:
            dest = os.readlink(p)
        except OSError:
            dest = "?"
        return f"🔗 symlink {p} -> {dest} {size}".strip()
    kind = "📁 folder" if os.path.isdir(p) else "📄 file"
    note = ""
    try:
        nlink = os.lstat(p).st_nlink
        if nlink > 1 and os.path.isfile(p):
            note = f" (hard-linked x{nlink}; content operations refused)"
    except OSError:
        pass
    return f"{kind} {p} {size}{note}".strip()

def rename(target, dest) -> str:
    """Rename directly, verified. dest bare name = beside source,
    extension kept if omitted. Never 'can't' — exact ERROR or done."""
    return _copy_or_move("rename", target, dest)

def action(action_name, target="", dest="", count=None, content=None):
    """file_action entry point. Extra kwargs: count (copy_many),
    content (write_file; dest is also accepted as the content)."""
    a = (action_name or "").strip().lower().replace("-", "_").replace(" ", "_")
    t = target or ""
    if a in ("empty_trash", "clear_trash", "trash_empty",
             "empty_the_trash", "clear_the_trash"):
        return empty_trash()
    if a in ("list_trash", "trash_list") or \
            (a in ("list", "ls") and str(t).strip().lower() in ("trash", "~/trash")):
        return list_trash()
    if a in ("list", "ls"):
        return list_dir(t or "home")
    if a in ("write_file", "write", "create_file"):
        return write_file(t, content if content is not None else dest)
    if a == "copy_many":
        return copy_many(t, dest, count if count is not None else 1)
    if a in ("copy_all_images", "copy_images"):
        return copy_all_images(t, dest)
    if a in ("mkdir", "create_folder", "make_folder"):
        return _mkdir(t)
    if a in ("copy", "move", "rename"):
        return _copy_or_move(a, t, dest)
    if a in ("trash", "delete"):
        return _trash(t)
    if a == "info":
        return _info(t)
    if a == "open":
        p = normalize_path(t)
        if not _guard_home(p):
            return f"BLOCKED: outside home / protected: {p}"
        hl = _hardlink_error(p)
        if hl:
            return hl
        # Extension check on BOTH the named path and the RESOLVED
        # path: photo.png -> evil.sh (symlink) must not slip past by
        # wearing a harmless extension, and evil.sh -> photo.png is
        # still a script name. Secret basenames resolved likewise.
        _EXEC_EXTS = (
            ".desktop", ".sh", ".bash", ".zsh", ".exe", ".msi",
            ".jar", ".appimage", ".py", ".pl", ".rb", ".js",
            ".com", ".bat", ".cmd", ".ps1", ".scr", ".run", ".bin",
            ".vbs", ".vbe", ".jse", ".wsf", ".wsh", ".hta", ".scf",
            ".pif", ".cpl", ".inf", ".reg", ".msc", ".lnk", ".url",
            ".gadget", ".application", ".sct", ".xbap")
        resolved = os.path.realpath(p)
        for cand in (p, resolved):
            if os.path.splitext(cand)[1].lower() in _EXEC_EXTS or \
                    os.path.basename(cand).lower() in _SECRET_BASENAMES:
                return (f"BLOCKED: xdg-open of executable/script refused: "
                        f"{p} (resolved: {resolved}; launch apps by "
                        "name instead)")
        if not os.path.lexists(p):
            return f"ERROR: not found: {p}"
        if os.path.isfile(resolved):
            # Extensionless executables: ELF / shebang scripts are
            # refused too, whatever they are named.
            try:
                with open(resolved, "rb") as fh:
                    head = fh.read(4)
            except OSError:
                head = b""
            if head.startswith(b"\x7fELF") or head.startswith(b"#!"):
                return (f"BLOCKED: xdg-open of executable/script refused: "
                        f"{p} (resolved file is a binary/script)")
        if not shutil.which("xdg-open"):
            return "ERROR: xdg-open not found on this system."
        subprocess.Popen(["xdg-open", p],
                         env={**os.environ,
                              "DISPLAY": os.environ.get("DISPLAY", ":0")},
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return f"Opened {p}"
    r = zip_action(a, t, dest)
    if r is not None:
        return r
    if a == "find":
        return _rust_action(a, t, dest)  # target is a name, not a path
    # Unknown actions NEVER fall through to the Rust binary.
    return f"ERROR: unknown file action '{action_name}'"
