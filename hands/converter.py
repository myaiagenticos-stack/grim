"""Grim Universal Converter 🔄💀 Direct conversion only.

convert_file(path, target_format, out_dir=None) -> dict
    {ok, output, engine, size, error, warning, source_format, target_format}

CLI:  python3 converter.py file.pdf md [--out dir] [--quality screen|ebook|printer|prepress]

Rules: never overwrite source or an existing output (numbered suffix),
never fake success (output is verified: exists, nonzero, magic/probe),
nonsense routes are refused honestly with a suggestion, lossy routes
carry a warning. Subprocess = list args only, no shell, with timeouts.
Missing engine -> deps.ensure() self-heal (defensive) -> honest error
naming the apt package.
"""
import argparse
import base64
import bz2
import binascii
import csv
import gzip
import html as html_mod
import io
import json
import lzma
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

DEFAULT_OUT = Path.home() / "grim-downloads" / "converted"

# --- 🧭 Friendly path normalization (Desktop/x == desktop/x == ~/Desktop/x)
_FRIENDLY_DIRS = {
    "desktop": "Desktop", "downloads": "Downloads", "download": "Downloads",
    "documents": "Documents", "docs": "Documents",
    "pictures": "Pictures", "photos": "Pictures",
    "screenshots": "Pictures/Screenshots",
    "screenshot": "Pictures/Screenshots",
    "music": "Music", "videos": "Videos", "movies": "Videos",
    "home": "", "trash": ".local/share/Trash/files",
}
_SAME_DIR = {"same", "beside", "source", "same folder", "same-folder",
             "here", "next to source", "beside source"}

def _strip_quotes(raw: str) -> str:
    """Strip whitespace + any layers of matching surrounding quotes
    (voice/STT paths arrive as \"'~/Desktop/x'\" etc.)."""
    raw = (raw or "").strip()
    while len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1].strip()
    return raw.strip("\"'").strip() if raw else raw

def _contained_join(base: Path, parts) -> Path:
    """Join parts under base with .. CONTAINMENT: '..' may move up
    inside base but never escape it ('desktop/../../etc' clamps to
    ~/etc, it does not become /etc)."""
    stack = []
    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            if stack:
                stack.pop()
            continue  # clamp at base
        stack.append(part)
    return base.joinpath(*stack) if stack else base

def normalize_path(p) -> Path:
    """Absolute Path for voice-style paths; HOME read fresh each call.

    Friendly first segment is case-insensitive (Desktop/x, desktop/x,
    ~/Desktop/x, ~/desktop/x all -> ~/Desktop/x; screenshots/x ->
    ~/Pictures/Screenshots/x). '~'/'~/...' = HOME, '~user/...' via
    expanduser, surrounding quotes stripped, empty -> HOME. '..' in
    home-relative/friendly paths is contained under HOME. Other
    relative paths: existing cwd path wins, else relative to HOME
    (contained). Absolute paths pass through, except a lowercase
    friendly segment right under HOME is mapped when the literal
    path does not exist.
    """
    raw = _strip_quotes(str(p or ""))
    home = Path.home()
    if raw in ("", "~", "."):
        return home
    raw = os.path.expandvars(raw)
    if raw.startswith("~/"):
        parts = [s for s in raw[2:].split("/") if s not in ("", ".")]
        return _friendly_join(home, parts) if parts else home
    if raw.startswith("~"):
        expanded = os.path.expanduser(raw)
        if expanded != raw:
            return Path(os.path.normpath(expanded))
    cand = Path(raw)
    if cand.is_absolute():
        cand = Path(os.path.normpath(cand))
        try:
            rel = cand.relative_to(Path(os.path.normpath(home)))
        except ValueError:
            return cand
        parts = [s for s in rel.parts if s not in ("", ".")]
        mapped = _friendly_join(home, parts) if parts else home
        return mapped if mapped != cand and not cand.exists() else cand
    parts = [s for s in raw.split("/") if s not in ("", ".")]
    if parts and parts[0].lower() in _FRIENDLY_DIRS:
        return _friendly_join(home, parts)
    cwd_cand = Path.cwd() / raw
    return Path(os.path.normpath(cwd_cand)) if cwd_cand.exists() \
        else _contained_join(home, parts)

def _friendly_join(home, parts) -> Path:
    mapped = _FRIENDLY_DIRS.get(parts[0].lower()) if parts else None
    if mapped is None:
        return _contained_join(home, parts)
    base = home / mapped if mapped else home
    return _contained_join(base, parts[1:]) if len(parts) > 1 else base

def _resolve_out_dir(out_dir, src: Path) -> Path:
    """None/empty -> ~/grim-downloads/converted (fresh HOME);
    'same'/'beside' -> beside the source; '~' -> HOME; 'desktop'
    etc -> friendly folder; quotes stripped; else the given dir
    normalized (relative non-friendly stays cwd-relative)."""
    if out_dir is None or _strip_quotes(str(out_dir)) == "":
        return Path.home() / "grim-downloads" / "converted"
    raw = _strip_quotes(str(out_dir))
    if raw.lower() in _SAME_DIR:
        return src.parent
    if raw == "~" or raw.startswith(("~/", "~", "/")):
        return normalize_path(raw)
    parts = [s for s in raw.split("/") if s not in ("", ".")]
    if parts and parts[0].lower() in _FRIENDLY_DIRS:
        return normalize_path(raw)
    return Path(os.path.normpath(Path.cwd() / raw))

# --- 🛡️ Protected/home policy (source AND output) ---
# Converter reads/writes ONLY inside HOME (plus the system temp dir,
# Grim's own scratch space for tests/automation) and never touches
# protected paths: dotfiles/dotdirs, .env*, shell rc, SSH/AWS/GnuPG,
# secret basenames (id_rsa, credentials, ...), browser profiles,
# autostart, or Grim's own vault/data. ~otheruser and ".." traversal
# in the raw request are rejected outright in convert_file().
_SECRET_BASENAMES = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
                     "id_ecdsa_sk", "id_ed25519_sk", "id_xmss",
                     "credentials", "credential", ".credentials",
                     "passwd", "shadow", "htpasswd", ".htpasswd"}
_RC_FILES = {".bashrc", ".zshrc", ".profile", ".bash_profile",
             ".bash_login", ".bash_logout", ".zprofile", ".zshenv",
             ".zlogin", ".zlogout", ".inputrc", ".xprofile",
             ".xsessionrc", ".pam_environment", ".netrc", ".gitconfig"}
_BROWSER_PARTS = {"browser-profile", "brave-profile", "bravesoftware", "google-chrome",
                  "google-chrome-beta", "chromium", "firefox",
                  "mozilla", "vivaldi", "opera", "microsoft-edge",
                  "keyrings", "gnome-keyring"}
_TRASH_REL = (".local", "share", "Trash", "files")

def _protected_parts(parts) -> bool:
    """True if a path relative to an allowed root is protected.
    Trash contents are the one dotdir exception (a trashed .env or
    id_rsa inside Trash is still protected)."""
    parts = [str(x) for x in (parts or []) if str(x) not in ("", ".")]
    if not parts:
        return False
    low = [x.lower() for x in parts]
    if tuple(low[:4]) == tuple(x.lower() for x in _TRASH_REL):
        parts, low = parts[4:], low[4:]
        if not parts:
            return False
    if any(part.startswith(".") for part in parts):
        return True
    base = low[-1]
    if base in _SECRET_BASENAMES or base.startswith("credentials.") \
            or base.startswith(".env") or base.endswith(".env") \
            or base in _RC_FILES \
            or base.endswith((".pem", ".key", ".p12", ".pfx",
                              ".keystore", ".kdbx")):
        return True
    if any(part in _BROWSER_PARTS for part in low):
        return True
    if "autostart" in low[:3]:
        return True
    if low[:3] == [".local", "share", "grim"] or low[:2] == [".config", "grim"]:
        return True
    return False

def _allowed_roots():
    roots = []
    for cand in (Path.home(), Path(tempfile.gettempdir())):
        try:
            roots.append(cand.resolve())
        except OSError:
            roots.append(Path(os.path.normpath(cand)))
    return roots

def _policy_error(path, kind) -> str | None:
    """None if path (lexical AND resolved) is inside home/temp and
    not protected; else a BLOCKED message. Resolved check defeats
    symlink escapes; lexical check defeats harmless-target aliases
    wearing a protected name (~/Desktop/.env -> ~/Desktop/notes)."""
    lexical = Path(os.path.normpath(os.path.abspath(str(path))))
    try:
        resolved = lexical.resolve()
    except OSError:
        resolved = lexical
    roots = _allowed_roots()
    for cand in (lexical, resolved):
        inside = None
        for root in roots:
            if cand == root or root in cand.parents:
                inside = root
                break
        if inside is None:
            return (f"BLOCKED: {kind} outside home: {path} "
                    "(converter only reads/writes inside your home "
                    "folder; ~otheruser and system paths are refused)")
        rel = cand.relative_to(inside).parts if cand != inside else ()
        if _protected_parts(rel):
            return (f"BLOCKED: {kind} is a protected path: {path} "
                    "(dotfiles, .env, keys/credentials, browser "
                    "profiles and Grim vault data are never converted)")
        if kind == "output" and tuple(
                x.lower() for x in rel[:4]) == tuple(
                x.lower() for x in _TRASH_REL):
            return f"BLOCKED: output inside Trash refused: {path}"
    return None

def _raw_path_rejection(raw, kind) -> str | None:
    """Reject ~otheruser and explicit .. traversal in a raw request
    before normalization can clamp/expand them into something else."""
    text = _strip_quotes(str(raw or ""))
    m = re.match(r"^~([A-Za-z0-9_.\-]+)(/|$)", text)
    if m:
        import getpass
        if m.group(1) != getpass.getuser():
            return (f"BLOCKED: {kind} uses ~{m.group(1)} (another "
                    "user's home); converter only uses your home")
    if ".." in text.replace("\\", "/").split("/"):
        return (f"BLOCKED: {kind} contains '..' traversal: {raw!r} "
                "(give a direct path inside your home)")
    return None

# ---------------------------------------------------------------- formats
ALIASES = {
    "jpeg": "jpg", "jpe": "jpg", "htm": "html", "markdown": "md",
    "text": "txt", "plain": "txt", "latex": "tex", "tif": "tiff",
    "tar.gz": "targz", "tgz": "targz", "tar.bz2": "tarbz2",
    "tar.xz": "tarxz", "yml": "yaml", "mpeg": "mpg", "wave": "wav",
    "base64": "b64", "extract": "extract", "unzip": "extract",
    "pdf-small": "pdf-small", "small-pdf": "pdf-small",
    "compress-pdf": "pdf-small",
}
DOC = {"md", "txt", "html", "docx", "doc", "odt", "rtf", "tex", "epub",
       "rst", "org", "pdf", "odp", "ppt", "pptx"}
SHEET = {"xls", "xlsx", "ods", "csv", "tsv"}
PRESENT = {"ppt", "pptx", "odp"}
IMAGE = {"png", "jpg", "gif", "webp", "bmp", "tiff", "svg", "ico", "avif"}
AUDIO = {"mp3", "wav", "ogg", "flac", "m4a", "aac", "opus", "wma", "aiff"}
VIDEO = {"mp4", "mkv", "webm", "avi", "mov", "wmv", "flv", "m4v", "mpg"}
ARCHIVE = {"zip", "tar", "targz", "tarbz2", "tarxz", "gz", "bz2", "xz"}
DATA = {"json", "csv", "tsv", "yaml", "xml"}
ENCODED = {"b64", "hex"}
# Decode (b64/hex -> file) may only produce known, non-executable
# extensions: file.sh.b64 / file.exe.b64 must not materialise a
# runnable payload by decoding. "bin" is the inert fallback.
DECODE_EXT_ALLOWLIST = (DOC | SHEET | PRESENT | IMAGE | AUDIO | VIDEO
                        | ARCHIVE | DATA | {"bin", "log", "yaml", "xml"})
_MAX_EXTRACT_FILES = 10000
_MAX_EXTRACT_BYTES = 2_000_000_000      # total uncompressed
_MAX_EXTRACT_MEMBER_BYTES = 1_000_000_000


def _csv_safe(value):
    """Spreadsheet formula-injection guard for CSV/TSV/XLSX cells.

    A cell starting with = + - @ (or tab/CR then one of those) is a
    formula/DDE payload when opened in Excel/Sheets. Prefix a single
    quote so it renders as text. Plain negative numbers stay numeric."""
    if not isinstance(value, str) or not value:
        return value
    stripped = value.lstrip(" \t\r\n")
    if not stripped:
        return value
    first = stripped[0]
    if first in ("=", "+", "@", "|"):
        return "'" + value
    if first == "-" and not re.fullmatch(r"-\d+(\.\d+)?([eE][+-]?\d+)?",
                                         stripped.strip()):
        return "'" + value
    if value[0] in ("\t", "\r") and first in ("=", "+", "-", "@"):
        return "'" + value
    return value


def _csv_safe_rows(rows):
    return [[_csv_safe(c) for c in row] for row in rows]


def _assert_inside_out_dir(dst: Path, out_dir: Path) -> None:
    """dst must be directly inside the resolved output directory.
    Raises ValueError otherwise (target/stem traversal defence)."""
    out_resolved = Path(out_dir).resolve()
    dst_resolved = Path(dst).resolve()
    if dst_resolved.parent != out_resolved:
        raise ValueError(
            f"output path escapes output directory: {dst} not in {out_dir}")

# tool -> apt package (coordinator: add these to deps.TOOL_PACKAGE)
TOOL_PACKAGE = {
    "pandoc": "pandoc",
    "soffice": "libreoffice",
    "ffmpeg": "ffmpeg",
    "ffprobe": "ffmpeg",
    "magick": "imagemagick",
    "convert": "imagemagick",
    "pdftotext": "poppler-utils",
    "pdftoppm": "poppler-utils",
    "gs": "ghostscript",
}
# python module -> pip package (coordinator: add to deps.PIP_PACKAGE)
PIP_PACKAGE = {"PIL": "Pillow", "openpyxl": "openpyxl"}

PANDOC_IN = {"md": "markdown", "txt": "markdown", "html": "html",
             "docx": "docx", "odt": "odt", "rtf": "rtf", "tex": "latex",
             "epub": "epub", "rst": "rst", "org": "org", "csv": "csv",
             "json": "json", "xml": "docbook"}
PANDOC_OUT = {"md": "markdown", "txt": "plain", "html": "html",
              "docx": "docx", "odt": "odt", "rtf": "rtf", "tex": "latex",
              "epub": "epub", "rst": "rst", "org": "org", "pptx": "pptx",
              "pdf": "pdf", "xml": "docbook", "json": "json"}
LO_IN = {"doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp",
         "csv", "tsv", "txt", "html", "rtf", "pdf"}
LO_OUT = {"pdf", "docx", "doc", "xlsx", "xls", "pptx", "ppt", "odt", "ods",
          "odp", "csv", "txt", "html", "rtf", "epub"}

LOSSY = {
    ("pdf", "docx"): "PDF→DOCX is imperfect: layout/fonts may shift (LibreOffice Draw import).",
    ("pdf", "txt"): "PDF→TXT loses layout, images and tables; reading order may differ.",
    ("pdf", "md"): "PDF→MD is extracted text with basic cleanup; tables/images are lost.",
    ("docx", "md"): "DOCX→MD drops exact layout, headers/footers and some styling.",
    ("docx", "txt"): "DOCX→TXT drops all formatting and images.",
    ("xlsx", "csv"): "XLSX→CSV keeps only the first/active sheet and values, not formulas/formatting.",
    ("xlsx", "json"): "XLSX→JSON keeps only the first/active sheet values, not formulas/formatting.",
    ("png", "jpg"): "PNG→JPG is lossy and drops transparency (flattened).",
    ("gif", "jpg"): "GIF→JPG keeps only the first frame.",
    ("gif", "png"): "GIF→PNG keeps only the first frame.",
    ("svg", "png"): "SVG→PNG rasterises at default size; scaling later will blur.",
    ("wav", "mp3"): "WAV→MP3 is lossy compression.",
    ("flac", "mp3"): "FLAC→MP3 is lossy compression.",
    ("mp4", "gif"): "Video→GIF drops audio and reduces frame rate/colours.",
    ("pdf", "pdf-small"): "PDF compression downsamples images; quality is reduced.",
}


def normalize(fmt):
    f = str(fmt or "").strip().lower().lstrip(".")
    return ALIASES.get(f, f)


def ext_of(path):
    """Extension, handling double extensions like .tar.gz / .pdf.b64."""
    name = Path(path).name.lower()
    for dbl in (".tar.gz", ".tar.bz2", ".tar.xz"):
        if name.endswith(dbl):
            return normalize(dbl[1:])
    return normalize(Path(path).suffix[1:]) if Path(path).suffix else ""


# ---------------------------------------------------------------- magic
def sniff(path):
    """Detect real type from magic bytes (+ zip contents for OOXML/ODF)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(512)
    except OSError:
        return None
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3"
    if head.startswith(b"\x1f\x8b"):
        return "gz"
    if head.startswith(b"BZh"):
        return "bz2"
    if head.startswith(b"\xfd7zXZ\x00"):
        return "xz"
    if len(head) > 262 and head[257:262] == b"ustar":
        return "tar"
    if head.startswith(b"BM"):
        return "bmp"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if head.startswith(b"OggS"):
        return "ogg"
    if head.startswith(b"fLaC"):
        return "flac"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        return "m4a" if brand[:3] in (b"M4A", b"M4B") else "mp4"
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
            if "word/document.xml" in names:
                return "docx"
            if "xl/workbook.xml" in names:
                return "xlsx"
            if "ppt/presentation.xml" in names:
                return "pptx"
            if "mimetype" in names:
                with zipfile.ZipFile(path) as z:
                    mime = z.read("mimetype").decode("utf-8", "ignore")
                if "opendocument.text" in mime:
                    return "odt"
                if "opendocument.spreadsheet" in mime:
                    return "ods"
                if "opendocument.presentation" in mime:
                    return "odp"
                if "epub" in mime:
                    return "epub"
        except Exception:
            pass
        return "zip"
    # text-ish sniff
    try:
        text = Path(path).read_bytes()[:512].decode("utf-8")
        s = text.lstrip()
        if s.startswith("<svg") or ("<svg" in s[:200] and s.startswith("<?xml")):
            return "svg"
        if s.startswith(("<!doctype html", "<html")) or s.lower().startswith(("<!doctype html", "<html")):
            return "html"
        if s.startswith(("{", "[")):
            return "json"
    except Exception:
        pass
    return None


# ---------------------------------------------------------------- helpers
def _fail(error, src_fmt=None, target=None, warning=None):
    return {"ok": False, "output": None, "engine": None, "size": 0,
            "error": error, "warning": warning,
            "source_format": src_fmt, "target_format": target}


_HEAL_FAILED = set()  # don't retry sudo install repeatedly in one process


def _ensure(tool):
    """True if tool usable; try deps self-heal defensively if missing."""
    if shutil.which(tool):
        return True
    if tool in _HEAL_FAILED or os.environ.get("GRIM_CONVERTER_NO_HEAL") == "1":
        return False
    try:
        from core import deps  # coordinator-owned; may not know our tools yet
        fn = getattr(deps, "ensure", None)
        if callable(fn):
            fn(tool)  # result verified by which() below
    except Exception:
        pass
    ok = bool(shutil.which(tool))
    if not ok:
        _HEAL_FAILED.add(tool)
    return ok


def _ensure_pip(module):
    try:
        __import__(module)
        return True
    except ImportError:
        pass
    if os.environ.get("GRIM_CONVERTER_NO_HEAL") == "1":
        return False
    try:
        from core import deps
        fn = getattr(deps, "ensure_pip", None)
        if callable(fn):
            ok, _ = fn(module)
            if ok:
                __import__(module)
                return True
    except Exception:
        pass
    return False


def _missing(tool):
    pkg = TOOL_PACKAGE.get(tool, tool)
    return (f"{tool} is not installed. Install it: sudo apt install {pkg} "
            f"(Grim self-heal will do this automatically once '{tool}': "
            f"'{pkg}' is in deps.TOOL_PACKAGE).")


def _run(cmd, timeout):
    """List-args subprocess, no shell. Returns (ok, message)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"{cmd[0]} timed out after {timeout}s"
    except OSError as e:
        return False, f"{cmd[0]} failed to start: {e}"
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip()[-400:]
        return False, f"{Path(cmd[0]).name} exited {r.returncode}: {tail}"
    return True, (r.stdout or "").strip()


def _numbered(out_dir, stem, ext):
    """First free path stem.ext, stem (1).ext, ... Never overwrites."""
    out_dir.mkdir(parents=True, exist_ok=True)
    cand = out_dir / (f"{stem}.{ext}" if ext else stem)
    n = 1
    # lexists, not exists: a BROKEN symlink at cand must be skipped,
    # never written through to its target.
    while os.path.lexists(cand):
        cand = out_dir / (f"{stem} ({n}).{ext}" if ext else f"{stem} ({n})")
        n += 1
    return cand


def _reserve_numbered(out_dir, stem, ext):
    """Atomically reserve the first free output name (O_CREAT|O_EXCL|
    O_NOFOLLOW) and return (path, (st_dev, st_ino)). _numbered alone
    is a TOCTOU race: a symlink planted at the chosen name between
    picking and the engine opening it would be written THROUGH.
    Engines truncate our reserved regular file in place; the inode
    is re-checked after each engine and before any cleanup unlink,
    so we never delete or bless somebody else's file."""
    out_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    while True:
        name = (f"{stem}.{ext}" if ext else stem) if n == 0 else \
            (f"{stem} ({n}).{ext}" if ext else f"{stem} ({n})")
        cand = out_dir / name
        try:
            fd = os.open(cand, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | getattr(os, "O_NOFOLLOW", 0), 0o666)
        except FileExistsError:
            n += 1
            continue
        st = os.fstat(fd)
        os.close(fd)
        return cand, (st.st_dev, st.st_ino)

def _reserve_dir_numbered(out_dir, stem):
    """Atomic extract-dir reserve: mkdir itself is the O_EXCL."""
    out_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    while True:
        cand = out_dir / (stem if n == 0 else f"{stem} ({n})")
        try:
            cand.mkdir()
        except FileExistsError:
            n += 1
            continue
        st = cand.lstat()
        return cand, (st.st_dev, st.st_ino)

def _reserved_intact(dst, identity) -> bool:
    try:
        st = os.lstat(dst)
    except OSError:
        return False
    import stat as _stat
    return (not _stat.S_ISLNK(st.st_mode)
            and (st.st_dev, st.st_ino) == identity)

def _cleanup_reserved(dst, identity, is_dir=False):
    """Remove only OUR reserved output (inode match); a planted
    symlink at the name is unlinked itself, never followed."""
    try:
        st = os.lstat(dst)
    except OSError:
        return
    import stat as _stat
    try:
        if _stat.S_ISLNK(st.st_mode):
            os.unlink(dst)
        elif (st.st_dev, st.st_ino) == identity:
            if is_dir:
                shutil.rmtree(dst)
            else:
                os.unlink(dst)
    except OSError:
        pass

def _category(fmt):
    for name, s in (("document", DOC), ("spreadsheet", SHEET),
                    ("image", IMAGE), ("audio", AUDIO), ("video", VIDEO),
                    ("archive", ARCHIVE), ("data", DATA), ("encoded", ENCODED)):
        if fmt in s:
            return name
    return "unknown"


# ---------------------------------------------------------------- engines
def _eng_pandoc(src, dst, src_fmt, target):
    if not _ensure("pandoc"):
        return False, _missing("pandoc")
    cmd = ["pandoc", str(src), "-f", PANDOC_IN[src_fmt],
           "-t", PANDOC_OUT[target], "-o", str(dst)]
    if target in ("html", "epub"):
        cmd.append("--standalone")
    return _run(cmd, 120)


def _sanitize_csv_file(dst, target):
    """Rewrite a LibreOffice-produced CSV/TSV applying the formula-
    injection guard cell by cell. LO writes cell values verbatim, so
    a sheet cell '=2+5+cmd|...' would land in the CSV as a live
    formula; stdlib/openpyxl routes already guard, LO now does too."""
    delim = "\t" if target == "tsv" else ","
    try:
        with open(dst, newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh, delimiter=delim))
        with open(dst, "w", newline="", encoding="utf-8") as fh:
            csv.writer(fh, delimiter=delim,
                       lineterminator="\n").writerows(_csv_safe_rows(rows))
    except Exception as e:
        return False, f"csv formula post-process failed: {e}"
    return True, "libreoffice+csv-formula-guard"

def _eng_libreoffice(src, dst, src_fmt, target):
    if not _ensure("soffice"):
        return False, _missing("soffice")
    lo_fmt = {"txt": "txt:Text (encoded):UTF8"}.get(target, target)
    last = "LibreOffice produced no output"
    for _attempt in range(2):  # headless LO is occasionally flaky; retry once
        ok, msg = _lo_once(src, dst, lo_fmt, target)
        if ok:
            if target in ("csv", "tsv"):
                return _sanitize_csv_file(dst, target)
            return True, msg
        last = msg
    return False, last


def _lo_once(src, dst, lo_fmt, target):
    with tempfile.TemporaryDirectory(prefix="grim-lo-") as td:
        profile = Path(td) / "profile"
        cmd = ["soffice", f"-env:UserInstallation=file://{profile}",
               "--headless", "--norestore", "--convert-to", lo_fmt,
               "--outdir", td, str(src)]
        ok, msg = _run(cmd, 120)
        if not ok:
            return False, msg
        produced = [p for p in Path(td).iterdir()
                    if p.is_file() and p.name != "profile"]
        # prefer file with target extension
        produced.sort(key=lambda p: p.suffix.lower() != f".{target}")
        if not produced:
            return False, f"LibreOffice produced no output (→{target})"
        shutil.copyfile(produced[0], dst)
    return True, "libreoffice"


def _eng_ffmpeg(src, dst, src_fmt, target):
    if not _ensure("ffmpeg"):
        return False, _missing("ffmpeg")
    cmd = ["ffmpeg", "-nostdin", "-y", "-i", str(src)]
    if target in AUDIO:
        cmd += ["-vn"]
        if target == "mp3":
            cmd += ["-codec:a", "libmp3lame", "-q:a", "2"]
        elif target == "ogg":
            cmd += ["-codec:a", "libvorbis", "-q:a", "5"]
        elif target == "opus":
            cmd += ["-codec:a", "libopus", "-b:a", "128k"]
        elif target == "m4a":
            cmd += ["-codec:a", "aac", "-b:a", "192k"]
    elif target == "gif":
        cmd += ["-vf", "fps=10,scale=640:-1:flags=lanczos", "-loop", "0"]
    elif target == "webm":
        cmd += ["-codec:v", "libvpx-vp9", "-b:v", "1M", "-codec:a", "libopus"]
    elif target in VIDEO:
        cmd += ["-codec:v", "libx264", "-preset", "medium", "-crf", "20",
                "-codec:a", "aac", "-b:a", "160k"]
        if target in ("mkv",):
            cmd[-4:] = ["-codec:a", "aac", "-b:a", "160k"]
    cmd.append(str(dst))
    return _run(cmd, 600)


def _eng_magick(src, dst, src_fmt, target):
    tool = "magick" if shutil.which("magick") else "convert"
    if not _ensure(tool):
        return False, _missing("magick")
    cmd = [tool, str(src)]
    if target == "ico":
        cmd += ["-define", "icon:auto-resize=256,128,64,48,32,16"]
    if target == "jpg":
        cmd += ["-background", "white", "-flatten"]
    cmd.append(str(dst))
    return _run(cmd, 120)


def _eng_pillow(src, dst, src_fmt, target):
    if not _ensure_pip("PIL"):
        return False, "Pillow is not installed. Install it: pip install Pillow"
    from PIL import Image
    pil_fmt = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP", "gif": "GIF",
               "bmp": "BMP", "tiff": "TIFF", "ico": "ICO", "pdf": "PDF"}
    if target not in pil_fmt:
        return False, f"Pillow cannot write {target}"
    try:
        with Image.open(src) as im:
            im.load()
            if getattr(im, "is_animated", False):
                im.seek(0)
            if target in ("jpg", "bmp", "pdf") and im.mode not in ("RGB", "L"):
                bg = Image.new("RGB", im.size, (255, 255, 255))
                if im.mode in ("RGBA", "LA", "P"):
                    rgba = im.convert("RGBA")
                    bg.paste(rgba, mask=rgba.split()[-1])
                    im = bg
                else:
                    im = im.convert("RGB")
            elif target == "ico":
                im = im.convert("RGBA")
                im.save(dst, format="ICO",
                        sizes=[(256, 256), (128, 128), (64, 64), (32, 32), (16, 16)])
                return True, "pillow"
            im.save(dst, format=pil_fmt[target])
    except Exception as e:
        return False, f"Pillow failed: {e}"
    return True, "pillow"


def _eng_pdftotext(src, dst, src_fmt, target):
    if not _ensure("pdftotext"):
        return False, _missing("pdftotext")
    ok, msg = _run(["pdftotext", "-layout", str(src), str(dst)], 120)
    if ok and target == "md":
        text = dst.read_text(encoding="utf-8", errors="replace")
        lines = [re.sub(r"[ \t]+$", "", ln) for ln in text.splitlines()]
        # collapse 3+ blank lines; drop form feeds
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines).replace("\f", "\n"))
        dst.write_text(text.strip() + "\n", encoding="utf-8")
    return ok, msg


def _eng_pdftoppm(src, dst, src_fmt, target):
    if not _ensure("pdftoppm"):
        return False, _missing("pdftoppm")
    flag = "-png" if target == "png" else "-jpeg"
    with tempfile.TemporaryDirectory(prefix="grim-pdf-") as td:
        prefix = str(Path(td) / "page")
        ok, msg = _run(["pdftoppm", flag, "-r", "150", "-f", "1", "-l", "1",
                        str(src), prefix], 120)
        if not ok:
            return False, msg
        pages = sorted(Path(td).glob("page*"))
        if not pages:
            return False, "pdftoppm produced no page image"
        shutil.copyfile(pages[0], dst)
    return True, "pdftoppm (first page only, 150 DPI)"


def _eng_ghostscript(src, dst, src_fmt, target, quality="ebook"):
    if not _ensure("gs"):
        return False, _missing("gs")
    q = quality if quality in ("screen", "ebook", "printer", "prepress") else "ebook"
    cmd = ["gs", "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.6",
           f"-dPDFSETTINGS=/{q}", "-dNOPAUSE", "-dQUIET", "-dBATCH",
           f"-sOutputFile={dst}", str(src)]
    return _run(cmd, 300)


# ---- stdlib engines ----------------------------------------------------
def _read_csv_rows(src, src_fmt):
    delim = "\t" if src_fmt == "tsv" else ","
    with open(src, newline="", encoding="utf-8-sig") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        if src_fmt == "csv":
            try:
                delim = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
            except csv.Error:
                delim = ","
        return list(csv.reader(fh, delimiter=delim))


def _rows_to_records(rows):
    if not rows:
        return []
    header = [h.strip() or f"col{i+1}" for i, h in enumerate(rows[0])]
    out = []
    for row in rows[1:]:
        row = row + [""] * (len(header) - len(row))
        out.append({header[i]: _coerce(row[i]) for i in range(len(header))})
    return out


def _coerce(v):
    if isinstance(v, str):
        s = v.strip()
        if re.fullmatch(r"-?\d+", s):
            try:
                return int(s)
            except ValueError:
                pass
        if re.fullmatch(r"-?\d+\.\d+([eE][+-]?\d+)?", s):
            try:
                return float(s)
            except ValueError:
                pass
        if s.lower() in ("true", "false"):
            return s.lower() == "true"
    return v


def _eng_stdlib_data(src, dst, src_fmt, target):
    try:
        if src_fmt in ("csv", "tsv") and target == "json":
            records = _rows_to_records(_read_csv_rows(src, src_fmt))
            dst.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n",
                           encoding="utf-8")
        elif src_fmt in ("csv", "tsv") and target in ("csv", "tsv"):
            rows = _read_csv_rows(src, src_fmt)
            with open(dst, "w", newline="", encoding="utf-8") as fh:
                csv.writer(fh, delimiter="\t" if target == "tsv" else ",").writerows(
                    _csv_safe_rows(rows))
        elif src_fmt in ("csv", "tsv") and target == "md":
            rows = _read_csv_rows(src, src_fmt)
            if not rows:
                dst.write_text("", encoding="utf-8")
            else:
                esc = lambda c: str(c).replace("|", "\\|").replace("\n", " ")
                lines = ["| " + " | ".join(esc(c) for c in rows[0]) + " |",
                         "| " + " | ".join("---" for _ in rows[0]) + " |"]
                lines += ["| " + " | ".join(esc(c) for c in r) + " |" for r in rows[1:]]
                dst.write_text("\n".join(lines) + "\n", encoding="utf-8")
        elif src_fmt == "json" and target in ("csv", "tsv"):
            data = json.loads(Path(src).read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                data = [data]
            if not isinstance(data, list) or not data or not all(isinstance(d, dict) for d in data):
                return False, "JSON→CSV needs a list of objects (or one object)"
            keys = []
            for d in data:
                for k in d:
                    if k not in keys:
                        keys.append(k)
            with open(dst, "w", newline="", encoding="utf-8") as fh:
                safe_keys = [_csv_safe(k) for k in keys]
                w = csv.DictWriter(fh, fieldnames=safe_keys,
                                   delimiter="\t" if target == "tsv" else ",",
                                   extrasaction="ignore")
                w.writeheader()
                for d in data:
                    w.writerow({_csv_safe(k): _csv_safe(
                                    json.dumps(v, ensure_ascii=False)
                                    if isinstance(v, (dict, list)) else v)
                                for k, v in d.items()})
        elif src_fmt == "json" and target == "md":
            data = json.loads(Path(src).read_text(encoding="utf-8-sig"))
            dst.write_text("```json\n" + json.dumps(data, indent=2, ensure_ascii=False)
                           + "\n```\n", encoding="utf-8")
        else:
            return False, f"stdlib data engine cannot do {src_fmt}→{target}"
    except Exception as e:
        return False, f"data conversion failed: {e}"
    return True, "stdlib"


def _md_to_html_basic(md):
    out, in_list, in_code = [], False, False
    for line in md.splitlines():
        if line.strip().startswith("```"):
            out.append("</code></pre>" if in_code else "<pre><code>")
            in_code = not in_code
            continue
        if in_code:
            out.append(html_mod.escape(line))
            continue
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            if in_list:
                out.append("</ul>"); in_list = False
            lvl = len(m.group(1))
            out.append(f"<h{lvl}>{_inline(m.group(2))}</h{lvl}>")
            continue
        m = re.match(r"^\s*[-*]\s+(.*)", line)
        if m:
            if not in_list:
                out.append("<ul>"); in_list = True
            out.append(f"<li>{_inline(m.group(1))}</li>")
            continue
        if in_list:
            out.append("</ul>"); in_list = False
        if line.strip():
            out.append(f"<p>{_inline(line.strip())}</p>")
    if in_list:
        out.append("</ul>")
    if in_code:
        out.append("</code></pre>")
    return ("<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\">"
            "<title>Converted</title></head><body>\n"
            + "\n".join(out) + "\n</body></html>\n")


def _inline(s):
    s = html_mod.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<!\*)\*(.+?)\*(?!\*)", r"<em>\1</em>", s)
    s = re.sub(r"`(.+?)`", r"<code>\1</code>", s)
    s = re.sub(r"\[(.+?)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', s)
    return s


def _md_to_txt_basic(md):
    text = re.sub(r"^#{1,6}\s+", "", md, flags=re.M)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"\*(.+?)\*", r"\1", text)
    text = re.sub(r"`(.+?)`", r"\1", text)
    text = re.sub(r"\[(.+?)\]\([^)]+\)", r"\1", text)
    return text


def _html_to_txt_basic(raw):
    raw = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    raw = re.sub(r"(?i)<br\s*/?>", "\n", raw)
    raw = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>", "\n", raw)
    text = html_mod.unescape(re.sub(r"<[^>]+>", "", raw))
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def _eng_stdlib_text(src, dst, src_fmt, target):
    try:
        text = Path(src).read_text(encoding="utf-8", errors="replace")
        if src_fmt == "txt" and target == "md":
            dst.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
        elif src_fmt == "txt" and target == "html":
            paras = [f"<p>{html_mod.escape(p.strip())}</p>"
                     for p in re.split(r"\n\s*\n", text) if p.strip()]
            dst.write_text("<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\">"
                           "<title>Converted</title></head><body>\n"
                           + "\n".join(paras) + "\n</body></html>\n", encoding="utf-8")
        elif src_fmt == "md" and target == "html":
            dst.write_text(_md_to_html_basic(text), encoding="utf-8")
        elif src_fmt == "md" and target == "txt":
            dst.write_text(_md_to_txt_basic(text), encoding="utf-8")
        elif src_fmt == "html" and target in ("txt", "md"):
            dst.write_text(_html_to_txt_basic(text), encoding="utf-8")
        elif src_fmt in ("txt", "md", "html") and target == "txt":
            dst.write_text(text, encoding="utf-8")
        else:
            return False, f"stdlib text engine cannot do {src_fmt}→{target}"
    except Exception as e:
        return False, f"text conversion failed: {e}"
    return True, "stdlib (basic fallback — install pandoc for full fidelity)"


def _eng_openpyxl(src, dst, src_fmt, target):
    if not _ensure_pip("openpyxl"):
        return False, "openpyxl is not installed. Install it: pip install openpyxl"
    try:
        if src_fmt == "xlsx" and target in ("csv", "tsv", "json"):
            from openpyxl import load_workbook
            wb = load_workbook(src, read_only=True, data_only=True)
            ws = wb.active
            rows = [[("" if c is None else c) for c in row]
                    for row in ws.iter_rows(values_only=True)]
            wb.close()
            while rows and all(v == "" for v in rows[-1]):
                rows.pop()
            if target == "json":
                records = _rows_to_records([[str(c) for c in r] for r in rows])
                dst.write_text(json.dumps(records, indent=2, ensure_ascii=False,
                                          default=str) + "\n", encoding="utf-8")
            else:
                with open(dst, "w", newline="", encoding="utf-8") as fh:
                    csv.writer(fh, delimiter="\t" if target == "tsv" else ",").writerows(
                        _csv_safe_rows(rows))
        elif src_fmt in ("csv", "tsv", "json") and target == "xlsx":
            from openpyxl import Workbook
            wb = Workbook()
            ws = wb.active
            if src_fmt == "json":
                data = json.loads(Path(src).read_text(encoding="utf-8-sig"))
                if isinstance(data, dict):
                    data = [data]
                if not isinstance(data, list) or not all(isinstance(d, dict) for d in data):
                    return False, "JSON→XLSX needs a list of objects"
                keys = []
                for d in data:
                    for k in d:
                        if k not in keys:
                            keys.append(k)
                ws.append([_csv_safe(k) for k in keys])
                for d in data:
                    ws.append([_csv_safe(d.get(k, ""))
                               if not isinstance(d.get(k), (dict, list))
                               else _csv_safe(json.dumps(d.get(k)))
                               for k in keys])
            else:
                for row in _read_csv_rows(src, src_fmt):
                    ws.append([_csv_safe(_coerce(c)) for c in row])
            wb.save(dst)
        else:
            return False, f"openpyxl cannot do {src_fmt}→{target}"
    except Exception as e:
        return False, f"openpyxl failed: {e}"
    return True, "openpyxl"


def _eng_archive_create(src, dst, src_fmt, target):
    try:
        if target == "zip":
            with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
                z.write(src, arcname=Path(src).name)
        elif target in ("tar", "targz", "tarbz2", "tarxz"):
            mode = {"tar": "w", "targz": "w:gz", "tarbz2": "w:bz2",
                    "tarxz": "w:xz"}[target]
            with tarfile.open(dst, mode) as t:
                t.add(src, arcname=Path(src).name)
        elif target == "gz":
            with open(src, "rb") as fin, gzip.open(dst, "wb") as fout:
                shutil.copyfileobj(fin, fout)
        elif target == "bz2":
            with open(src, "rb") as fin, bz2.open(dst, "wb") as fout:
                shutil.copyfileobj(fin, fout)
        elif target == "xz":
            with open(src, "rb") as fin, lzma.open(dst, "wb") as fout:
                shutil.copyfileobj(fin, fout)
        else:
            return False, f"cannot create .{target} archive with stdlib"
    except Exception as e:
        return False, f"archive create failed: {e}"
    return True, "stdlib archive"


def _member_key(name: str) -> str:
    """Normalised archive-member identity for duplicate detection:
    'a/b', './a/b', 'a//b', 'a\\b' are the SAME destination."""
    parts = []
    for part in str(name).replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            else:
                parts.append(part)
            continue
        parts.append(part)
    return "/".join(parts)

def _safe_extract(src, dst_dir, src_fmt):
    """Extract with path containment + member count/size caps
    (zip/tar bombs refused BEFORE anything is written), duplicate-
    member refusal (a second 'a.txt' would silently overwrite the
    first), protected-member refusal (.env/id_rsa/credentials/dot
    entries never materialise), no-overwrite of existing files, and
    for tar, filter="data" (no links/devices/absolute paths/perms).
    Single-file gz/bz2/xz decompress to one file with a size cap."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    base = dst_dir.resolve()
    try:
        if src_fmt in ("gz", "bz2", "xz"):
            opener = {"gz": gzip.open, "bz2": bz2.open,
                      "xz": lzma.open}[src_fmt]
            inner = Path(src).name[:-(len(src_fmt) + 1)]
            if not inner or inner in (".", ".."):
                inner = "extracted"
            if _protected_parts(inner.split("/")):
                return False, f"protected file in archive refused: {inner}"
            dest = base / inner
            if os.path.lexists(dest):
                return False, f"extract would overwrite existing file: {inner}"
            total = 0
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | getattr(os, "O_NOFOLLOW", 0), 0o644)
            try:
                with os.fdopen(fd, "wb") as out, opener(src, "rb") as inp:
                    while True:
                        chunk = inp.read(1024 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > min(_MAX_EXTRACT_MEMBER_BYTES,
                                       _MAX_EXTRACT_BYTES):
                            raise ValueError(
                                "archive uncompressed size exceeds cap")
                        out.write(chunk)
            except BaseException:
                try:
                    os.unlink(dest)
                except OSError:
                    pass
                raise
            return True, f"stdlib {src_fmt} extract"
        if src_fmt == "zip" or zipfile.is_zipfile(src):
            with zipfile.ZipFile(src) as z:
                infos = z.infolist()
                if len(infos) > _MAX_EXTRACT_FILES:
                    return False, (f"archive has too many files "
                                   f"({len(infos)} > {_MAX_EXTRACT_FILES})")
                total, seen = 0, set()
                for info in infos:
                    key = _member_key(info.filename)
                    if key in seen:
                        return False, (f"duplicate entry in archive "
                                       f"refused: {info.filename} "
                                       "(extracting would overwrite)")
                    seen.add(key)
                    if _protected_parts(key.split("/")):
                        return False, (f"protected entry in archive "
                                       f"refused: {info.filename}")
                    dest = (base / info.filename).resolve()
                    if base not in dest.parents and dest != base:
                        return False, f"unsafe path in archive: {info.filename}"
                    if os.path.lexists(base / key) and \
                            not info.filename.endswith("/"):
                        return False, (f"extract would overwrite existing "
                                       f"file: {info.filename}")
                    # Unix symlink member: never recreate links.
                    if (info.external_attr >> 16) & 0o170000 == 0o120000:
                        return False, f"symlink in archive refused: {info.filename}"
                    if info.file_size > _MAX_EXTRACT_MEMBER_BYTES:
                        return False, f"archive member too large: {info.filename}"
                    total += info.file_size
                    if total > _MAX_EXTRACT_BYTES:
                        return False, "archive uncompressed size exceeds cap"
                z.extractall(base)
        elif src_fmt in ("tar", "targz", "tarbz2", "tarxz"):
            with tarfile.open(src) as t:
                members = []
                total, seen = 0, set()
                for m in t:  # streamed; abort as soon as a cap trips
                    members.append(m)
                    if len(members) > _MAX_EXTRACT_FILES:
                        return False, (f"archive has too many files "
                                       f"(> {_MAX_EXTRACT_FILES})")
                    key = _member_key(m.name)
                    if key in seen:
                        return False, (f"duplicate entry in archive "
                                       f"refused: {m.name} "
                                       "(extracting would overwrite)")
                    seen.add(key)
                    if _protected_parts(key.split("/")):
                        return False, (f"protected entry in archive "
                                       f"refused: {m.name}")
                    dest = (base / m.name).resolve()
                    if base not in dest.parents and dest != base:
                        return False, f"unsafe path in archive: {m.name}"
                    if m.isfile() and os.path.lexists(base / key):
                        return False, (f"extract would overwrite existing "
                                       f"file: {m.name}")
                    if m.issym() or m.islnk() or m.isdev() or m.isfifo():
                        return False, f"link/device in archive refused: {m.name}"
                    if m.isfile():
                        if m.size > _MAX_EXTRACT_MEMBER_BYTES:
                            return False, f"archive member too large: {m.name}"
                        total += m.size
                        if total > _MAX_EXTRACT_BYTES:
                            return False, "archive uncompressed size exceeds cap"
                # filter="data" is mandatory: on a Python without it,
                # refuse rather than extract unfiltered.
                t.extractall(base, members=members, filter="data")
        else:
            return False, f"cannot extract {src_fmt} with stdlib"
    except Exception as e:
        return False, f"extract failed: {e}"
    return True, "stdlib archive extract"

def _eng_encode(src, dst, src_fmt, target):
    try:
        data = Path(src).read_bytes()
        if target == "b64":
            dst.write_bytes(base64.encodebytes(data))
        elif target == "hex":
            dst.write_text(data.hex() + "\n", encoding="ascii")
        else:
            return False, f"cannot encode to {target}"
    except Exception as e:
        return False, f"encode failed: {e}"
    return True, "stdlib encode"


def _eng_decode(src, dst, src_fmt, target):
    try:
        raw = Path(src).read_bytes()
        if src_fmt == "b64":
            data = base64.b64decode(re.sub(rb"\s+", b"", raw), validate=False)
        elif src_fmt == "hex":
            data = binascii.unhexlify(re.sub(rb"\s+", b"", raw))
        else:
            return False, f"cannot decode {src_fmt}"
        dst.write_bytes(data)
    except Exception as e:
        return False, f"decode failed (is it valid {src_fmt}?): {e}"
    return True, "stdlib decode"


# ---------------------------------------------------------------- routing
def _route(src_fmt, target):
    """Return (engine_names_in_order, warning) or (None, refusal_reason)."""
    warning = LOSSY.get((src_fmt, target))
    if src_fmt == target and target != "pdf":
        return None, (f"Source is already .{target} — nothing to convert. "
                      "For a smaller PDF use target 'pdf-small'.")
    # encode / decode / archive: almost anything
    if target in ENCODED:
        return ["encode"], warning
    if src_fmt in ENCODED:
        return ["decode"], warning
    if target == "extract":
        if src_fmt in ARCHIVE:
            return ["extract"], warning
        return None, f"Only archives (zip/tar.gz) can be extracted, not .{src_fmt}."
    if target in ARCHIVE:
        if target in ("gz", "bz2", "xz") and src_fmt in ARCHIVE:
            return None, (f"Archive→{target} makes no sense (single-file "
                          "compression). Use targz/tarbz2/tarxz for a "
                          "compressed tar.")
        if src_fmt in ARCHIVE:
            return ["repackage"], "Archive will be extracted and re-packed."
        return ["archive"], warning
    if target == "pdf-small":
        if src_fmt == "pdf":
            return ["ghostscript"], warning
        return None, "pdf-small only works on a PDF source. Convert to pdf first."
    if src_fmt == "pdf" and target == "pdf":
        return ["ghostscript"], "Re-compressing PDF with Ghostscript (quality param)."

    # media
    if src_fmt in AUDIO and target in AUDIO:
        return ["ffmpeg"], warning
    if src_fmt in VIDEO and (target in VIDEO or target in AUDIO or target == "gif"):
        w = warning or ("Extracting audio track only; video is dropped."
                        if target in AUDIO else None)
        return ["ffmpeg"], w
    if src_fmt in AUDIO and target in VIDEO:
        return None, ("Audio→video needs a cover image; not supported. "
                      "Convert audio to mp3/wav/ogg/flac instead.")
    if src_fmt in (AUDIO | VIDEO) :
        return None, (f"{_category(src_fmt)}→{target} makes no sense. "
                      + ("Try mp3/wav/ogg/flac." if src_fmt in AUDIO
                         else "Try mp4/mkv/webm, mp3 (audio only) or gif."))

    # images
    if src_fmt in IMAGE and target in IMAGE:
        if src_fmt == "svg":
            return ["magick", "ffmpeg"], warning  # Pillow cannot read svg
        return ["pillow", "magick"], warning
    if src_fmt in IMAGE and target == "pdf":
        return ["pillow", "magick"], warning
    if src_fmt in IMAGE:
        return None, (f"Image→{target} makes no sense. "
                      "Try png/jpg/webp/gif/bmp/tiff/ico or pdf.")
    if src_fmt == "pdf" and target in ("png", "jpg"):
        return ["pdftoppm"], "Only the first page is rendered (150 DPI)."
    if target in IMAGE:
        return None, (f"{src_fmt}→{target} (image) is not a real conversion. "
                      "Convert documents to pdf, or media to gif (video only).")

    # pdf out of documents/sheets/presentations
    if target == "pdf" and src_fmt in (DOC | SHEET | PRESENT):
        if src_fmt in ("md", "tex", "rst", "org", "epub"):
            return ["pandoc", "libreoffice"], (warning or
                    "PDF via pandoc needs a LaTeX engine; LibreOffice fallback may reflow.")
        return ["libreoffice", "pandoc"], warning
    # pdf as source
    if src_fmt == "pdf":
        if target in ("txt", "md"):
            return ["pdftotext"], warning
        if target in ("docx", "odt", "html", "rtf"):
            return ["libreoffice"], warning or "PDF layout conversion is approximate."
        return None, "PDF can go to txt/md/docx/html/png/jpg or pdf-small."

    # spreadsheets / data
    if src_fmt == "xlsx" and target in ("csv", "tsv", "json"):
        return ["openpyxl", "libreoffice"], warning
    if src_fmt in ("csv", "tsv") and target in ("json", "csv", "tsv", "md"):
        return ["stdlib_data"], warning
    if src_fmt in ("csv", "tsv", "json") and target == "xlsx":
        return ["openpyxl", "libreoffice"], warning
    if src_fmt == "json" and target in ("csv", "tsv", "md"):
        return ["stdlib_data"], warning
    if src_fmt in SHEET and target in SHEET:
        return ["libreoffice"], warning
    if src_fmt in SHEET and target in ("html", "txt"):
        return ["libreoffice"], warning
    if src_fmt in SHEET:
        return None, (f"Spreadsheet→{target} makes no sense. "
                      "Try csv/json/xlsx/ods/pdf/html.")
    if src_fmt in DATA:
        if src_fmt in PANDOC_IN and target in PANDOC_OUT:
            return ["pandoc"], warning
        return None, f"{src_fmt}→{target} is not supported. Try csv/json/md/html."

    # presentations
    if src_fmt in PRESENT and target in (PRESENT | {"pdf", "html", "txt", "odt"}):
        return ["libreoffice"], warning
    if src_fmt in PRESENT:
        return None, "Presentation can go to pdf/pptx/odp/html/txt."

    # documents
    if src_fmt in DOC and target in DOC:
        engines = []
        if src_fmt in PANDOC_IN and target in PANDOC_OUT:
            engines.append("pandoc")
        if src_fmt in LO_IN and target in LO_OUT:
            engines.append("libreoffice")
        if src_fmt in ("txt", "md", "html") and target in ("txt", "md", "html"):
            engines.append("stdlib_text")
        if engines:
            return engines, warning
        return None, f"{src_fmt}→{target} is not supported by pandoc or LibreOffice."
    if src_fmt in DOC:
        return None, (f"Document→{target} makes no sense. "
                      "Try pdf/docx/md/html/txt/epub.")
    if target in (DOC | SHEET | PRESENT):
        return None, f"{src_fmt}→{target} makes no sense for a {_category(src_fmt)} file."
    return None, (f"Unsupported conversion {src_fmt}→{target}. "
                  "Supported families: documents, spreadsheets, images, "
                  "audio, video, archives, csv/json, base64/hex.")


ENGINES = {
    "pandoc": _eng_pandoc, "libreoffice": _eng_libreoffice,
    "ffmpeg": _eng_ffmpeg, "magick": _eng_magick, "pillow": _eng_pillow,
    "pdftotext": _eng_pdftotext, "pdftoppm": _eng_pdftoppm,
    "stdlib_data": _eng_stdlib_data, "stdlib_text": _eng_stdlib_text,
    "openpyxl": _eng_openpyxl, "archive": _eng_archive_create,
    "encode": _eng_encode, "decode": _eng_decode,
}


def _verify(dst, target):
    """(ok, error) — exists, nonzero, magic/probe where feasible."""
    p = Path(dst)
    if target == "extract":
        if not p.is_dir():
            return False, "extract output directory missing"
        if not any(p.rglob("*")):
            return False, "archive extracted to an empty directory"
        return True, None
    if not p.is_file():
        return False, "output file was not created"
    if p.stat().st_size == 0:
        # empty txt/md from an empty source is honest; treat as failure
        # only for binary targets
        if target in ("txt", "md", "csv", "html"):
            return True, None
        return False, "output file is empty (0 bytes)"
    magic_target = {"pdf-small": "pdf", "targz": "gz",
                    "tarbz2": "bz2", "tarxz": "xz"}.get(target, target)
    if magic_target in ("pdf", "png", "jpg", "gif", "webp", "zip", "gz",
                        "bz2", "xz", "tar",
                        "mp3", "wav", "mp4", "docx", "xlsx", "pptx",
                        "odt", "ods", "odp", "epub", "bmp", "tiff", "ogg", "flac"):
        got = sniff(p)
        # zip-family containers may sniff as plain zip; mp4 brands vary
        ok_magic = got == magic_target or (
            magic_target in ("docx", "xlsx", "pptx", "odt", "ods", "odp", "epub", "zip")
            and got in ("zip", magic_target)) or (
            magic_target == "mp4" and got in ("mp4", "m4a"))
        if got is not None and not ok_magic:
            return False, f"output magic mismatch: expected {magic_target}, got {got}"
    if target in IMAGE and target != "svg":
        try:
            from PIL import Image
            with Image.open(p) as im:
                im.verify()
        except ImportError:
            pass
        except Exception as e:
            return False, f"output image does not open: {e}"
    if target in (AUDIO | VIDEO) and shutil.which("ffprobe"):
        ok, msg = _run(["ffprobe", "-v", "error", "-show_entries",
                        "format=duration", "-of", "csv=p=0", str(p)], 60)
        if not ok:
            return False, f"ffprobe rejected output: {msg}"
    if target == "json":
        try:
            json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            return False, f"output is not valid JSON: {e}"
    if target == "zip":
        try:
            with zipfile.ZipFile(p) as z:
                if z.testzip() is not None:
                    return False, "output zip is corrupt"
        except Exception as e:
            return False, f"output zip does not open: {e}"
    return True, None


def convert_file(path, target_format, out_dir=None, quality=None,
                 output_dir=None):
    """Convert one file directly. Never fake success.

    path accepts friendly forms (Desktop/x, desktop/x, ~/Desktop/x).
    out_dir/output_dir: None -> ~/grim-downloads/converted, 'same' or
    'beside' -> beside the source, 'desktop'/'downloads'/... -> that
    friendly folder, or any explicit directory. Source and output
    must be inside home (or system temp) and non-protected;
    ~otheruser, ".." traversal and hard-linked sources are refused.
    """
    rejection = _raw_path_rejection(path, "source")
    if rejection:
        return _fail(rejection, target=normalize(target_format))
    _out_raw = output_dir if output_dir is not None else out_dir
    if _out_raw is not None and \
            _strip_quotes(str(_out_raw)).lower() not in _SAME_DIR:
        rejection = _raw_path_rejection(_out_raw, "output")
        if rejection:
            return _fail(rejection, target=normalize(target_format))
    src = normalize_path(path)
    raw_target = str(target_format or "").strip()
    if "/" in raw_target or "\\" in raw_target or ".." in raw_target:
        return _fail(f"Invalid target format: {raw_target!r} "
                     "(a format name like 'md', never a path).")
    target = normalize(target_format)
    if target and not re.fullmatch(r"[a-z0-9][a-z0-9-]*", target):
        return _fail(f"Invalid target format: {raw_target!r}.")
    policy = _policy_error(src, "source")
    if policy:
        return _fail(policy, target=target)
    if not src.is_file():
        return _fail(f"File not found: {src}", target=target)
    # Hard-linked source: the other name may be a protected secret
    # (~/Desktop/x.txt -> ~/.ssh/id_rsa); converting it would leak it
    # into the output. Refuse any multi-link regular file.
    try:
        if src.resolve().stat().st_nlink > 1:
            return _fail(
                f"BLOCKED: hard-linked source refused (nlink>1): {src} "
                "(another name for this file may be a protected secret)",
                target=target)
    except OSError:
        pass
    # Read through the resolved path (policy-checked above) so a
    # symlink swap after the check cannot redirect the read.
    src_read = src.resolve()
    if not target:
        return _fail("No target format given (e.g. 'md', 'pdf', 'mp3').")
    ext = ext_of(src)
    magic = sniff(src_read)
    # magic wins for binary formats when extension lies/missing;
    # text formats keep extension (md vs txt sniff is unreliable)
    src_fmt = ext
    if magic and (not ext or (magic in (IMAGE | AUDIO | VIDEO | ARCHIVE |
                                        {"pdf", "docx", "xlsx", "pptx",
                                         "odt", "ods", "odp", "epub"})
                              and magic != ext)):
        src_fmt = magic
    if not src_fmt:
        return _fail(f"Cannot detect type of {src.name} (no extension, "
                     "unknown magic bytes). Rename it with an extension.",
                     target=target)

    # decode target: file.pdf.b64 -> pdf ; else explicit target or bin
    decode_ext = None
    if src_fmt in ENCODED:
        inner = ext_of(src.stem) if "." in src.stem else ""
        decode_ext = inner or (target if target not in ENCODED and target != "extract" else "bin")
        if decode_ext not in DECODE_EXT_ALLOWLIST:
            return _fail(
                f"Refusing to decode to '.{decode_ext}': only known "
                "document/media/data extensions (or .bin) are allowed, "
                "never executables/scripts.",
                src_fmt=src_fmt, target=target)
        route_target = decode_ext
    else:
        route_target = target

    engines, note = _route(src_fmt, route_target if src_fmt in ENCODED else target)
    if engines is None:
        return _fail(note, src_fmt=src_fmt, target=target)
    warning = note

    out = _resolve_out_dir(output_dir if output_dir is not None else out_dir,
                           src)
    policy = _policy_error(out, "output")
    if policy:
        return _fail(policy, src_fmt=src_fmt, target=target,
                     warning=warning)
    if os.path.lexists(out) and not out.is_dir():
        return _fail(f"Output directory is not a directory (it is a "
                     f"file): {out}", src_fmt=src_fmt, target=target,
                     warning=warning)
    stem = src.stem
    if src_fmt in ("targz", "tarbz2", "tarxz"):
        stem = src.name[: -len(".tar.gz")] if src.name.lower().endswith(".tar.gz") else src.stem
    if src_fmt in ENCODED and "." in stem:
        stem = Path(stem).stem
    out_ext = {"pdf-small": "pdf", "targz": "tar.gz", "tarbz2": "tar.bz2",
               "tarxz": "tar.xz"}.get(target, target)
    if target in ("gz", "bz2", "xz") and ext:
        # a.txt -> a.txt.gz (not a.gz) so extract restores a.txt
        out_ext = f"{ext}.{target}"
    if src_fmt in ENCODED:
        out_ext = decode_ext
    # Atomic reserve (O_EXCL): the output name is OURS before any
    # engine runs, so nothing planted later can be written through,
    # and the source itself can never be the output (it exists, so
    # the reserve numbers past it).
    try:
        if target == "extract":
            dst, dst_id = _reserve_dir_numbered(out, stem + "-extracted")
        else:
            dst, dst_id = _reserve_numbered(out, stem, out_ext)
    except OSError as e:
        return _fail(f"Cannot create output directory {out}: {e}",
                     src_fmt=src_fmt, target=target, warning=warning)
    try:
        _assert_inside_out_dir(dst, out)
        policy = _policy_error(dst, "output")
        if policy:
            raise ValueError(policy)
    except ValueError as e:
        _cleanup_reserved(dst, dst_id, is_dir=(target == "extract"))
        return _fail(str(e), src_fmt=src_fmt, target=target, warning=warning)

    errors = []
    for attempt, engine in enumerate(engines):
        if not _reserved_intact(dst, dst_id):
            errors.append(f"{engine}: reserved output was replaced "
                          "externally; refusing to write")
            break
        if attempt and target != "extract":
            # Reset OUR reserved file for the next engine (truncate
            # in place; never unlink+recreate, which would reopen
            # the symlink-plant race).
            try:
                fd = os.open(dst, os.O_WRONLY | os.O_TRUNC
                             | getattr(os, "O_NOFOLLOW", 0))
                os.close(fd)
            except OSError as e:
                errors.append(f"{engine}: cannot reset output: {e}")
                break
        if engine == "ghostscript":
            ok, msg = _eng_ghostscript(src_read, dst, src_fmt, target,
                                       quality or "ebook")
        elif engine == "extract":
            ok, msg = _safe_extract(src_read, dst, src_fmt)
        elif engine == "repackage":
            ok, msg = _repackage(src_read, dst, src_fmt, target)
        else:
            ok, msg = ENGINES[engine](src_read, dst, src_fmt,
                                      route_target if engine == "decode" else target)
        if not ok:
            errors.append(f"{engine}: {msg}")
            continue
        if not _reserved_intact(dst, dst_id):
            errors.append(f"{engine}: output was replaced during "
                          "conversion; refusing to bless it")
            continue
        vok, verr = _verify(dst, target if engine != "decode" else decode_ext)
        if not vok:
            errors.append(f"{engine}: verification failed — {verr}")
            continue
        size = (sum(f.stat().st_size for f in dst.rglob("*") if f.is_file())
                if dst.is_dir() else dst.stat().st_size)
        return {"ok": True, "output": str(dst), "engine": engine,
                "size": size, "error": None, "warning": warning,
                "source_format": src_fmt, "target_format": target}
    # all engines failed: remove only our reserved partial output
    _cleanup_reserved(dst, dst_id, is_dir=(target == "extract"))
    return _fail("Conversion failed. " + " | ".join(errors),
                 src_fmt=src_fmt, target=target, warning=warning)


def convert(path, target_format, output_dir=None, out_dir=None, quality=None):
    """Alias with output_dir naming: convert('Desktop/a.csv', 'json',
    output_dir='same') puts a.json beside the source on the Desktop;
    output_dir='desktop' puts it in ~/Desktop."""
    return convert_file(path, target_format,
                        out_dir=out_dir, quality=quality,
                        output_dir=output_dir)


def _repackage(src, dst, src_fmt, target):
    with tempfile.TemporaryDirectory(prefix="grim-repack-") as td:
        ok, msg = _safe_extract(src, Path(td) / "x", src_fmt)
        if not ok:
            return False, msg
        files = [p for p in (Path(td) / "x").rglob("*") if p.is_file()]
        if not files:
            return False, "archive was empty"
        try:
            if target == "zip":
                with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
                    for f in files:
                        z.write(f, arcname=str(f.relative_to(Path(td) / "x")))
            elif target in ("tar", "targz", "tarbz2", "tarxz"):
                mode = {"tar": "w", "targz": "w:gz", "tarbz2": "w:bz2",
                        "tarxz": "w:xz"}[target]
                with tarfile.open(dst, mode) as t:
                    for f in files:
                        t.add(f, arcname=str(f.relative_to(Path(td) / "x")))
            else:
                return False, f"cannot repackage to {target}"
        except Exception as e:
            return False, f"repackage failed: {e}"
    return True, "stdlib repackage"


def supported_routes():
    """Human-readable route summary (for CONVERTER.md / voice help)."""
    return {
        "documents": "md/txt/html/docx/doc/odt/rtf/tex/epub/rst/org ↔ each other + pdf (pandoc, LibreOffice, stdlib fallback)",
        "pdf": "pdf→txt/md (pdftotext), pdf→docx/html (LibreOffice, lossy), pdf→png/jpg first page (pdftoppm), pdf→pdf-small (ghostscript)",
        "spreadsheets": "xls/xlsx/ods/csv/tsv ↔ each other + pdf/html; xlsx→csv/json (openpyxl); csv↔json (stdlib)",
        "presentations": "ppt/pptx/odp ↔ each other + pdf/html/txt (LibreOffice)",
        "images": "png/jpg/gif/webp/bmp/tiff/ico ↔ each other + pdf (Pillow, ImageMagick); svg→png (ImageMagick)",
        "audio": "mp3/wav/ogg/flac/m4a/aac/opus ↔ each other (ffmpeg)",
        "video": "mp4/mkv/webm/avi/mov ↔ each other, video→mp3/wav (audio only), video→gif (ffmpeg)",
        "archives": "any file→zip/tar/tar.gz/tar.bz2/tar.xz/gz/bz2/xz; zip/tar.*/gz/bz2/xz→extract; archive↔archive repackage (stdlib)",
        "encode": "any file→b64/hex; .b64/.hex→original (stdlib)",
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Grim Universal Converter 🔄")
    ap.add_argument("file")
    ap.add_argument("target", help="target format: md pdf mp3 png zip b64 extract pdf-small ...")
    ap.add_argument("--out", default=None, help="output directory")
    ap.add_argument("--quality", default=None,
                    choices=["screen", "ebook", "printer", "prepress"],
                    help="ghostscript quality for pdf-small")
    args = ap.parse_args(argv)
    result = convert_file(args.file, args.target, out_dir=args.out,
                          quality=args.quality)
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
