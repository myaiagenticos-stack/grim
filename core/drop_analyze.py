"""Grim drag-drop file brain 💀📥 drop anything on the Island,
Grim tells Mirza what it is. Pure stdlib + optional ffprobe/Pillow/
pypdf when present; every probe is bounded (size caps, timeouts) and
failure degrades to basic facts, never an exception to the UI.
Secrets: text previews pass through the shared redactor.
"""
import json
import mimetypes
import os
import subprocess
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlparse

MAX_PREVIEW_BYTES = 64 * 1024
MAX_ROWS = 8
_CODE_EXT = {".py": "Python", ".js": "JavaScript", ".ts": "TypeScript",
             ".rs": "Rust", ".c": "C", ".cpp": "C++", ".h": "C/C++ header",
             ".go": "Go", ".java": "Java", ".sh": "Shell", ".qml": "QML",
             ".html": "HTML", ".css": "CSS", ".json": "JSON",
             ".md": "Markdown", ".toml": "TOML", ".yaml": "YAML",
             ".yml": "YAML", ".sql": "SQL", ".zig": "Zig",
             ".nim": "Nim", ".odin": "Odin", ".mojo": "Mojo"}
_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp",
              ".svg", ".ico", ".tiff"}
_AUDIO_EXT = {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".opus"}
_VIDEO_EXT = {".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v"}
_ARCHIVE_EXT = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z",
                ".rar", ".deb", ".appimage", ".iso"}
_TEXT_EXT = {".txt", ".log", ".csv", ".ini", ".cfg", ".conf", ".env",
             ".xml", ".rst"} | set(_CODE_EXT)


def human_size(n) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _redact(text):
    try:
        from frontend.backend_controller import redact_text
        return redact_text(text)
    except Exception:
        return text


def _rows(*pairs):
    return [{"key": str(k)[:40], "value": str(v)[:160]}
            for k, v in pairs if str(v).strip()][:MAX_ROWS]


def _ffprobe(path):
    """Duration + stream facts via ffprobe; {} when absent/fails."""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration,bit_rate:stream=codec_type,codec_name,"
             "width,height", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=8)
        if r.returncode != 0:
            return {}
        data = json.loads(r.stdout or "{}")
    except Exception:
        return {}
    out = {}
    fmt = data.get("format") or {}
    try:
        secs = float(fmt.get("duration") or 0)
        if secs > 0:
            out["Duration"] = f"{int(secs // 60)}:{int(secs % 60):02d}"
    except (TypeError, ValueError):
        pass
    for stream in data.get("streams") or []:
        kind = stream.get("codec_type", "")
        if kind == "video" and stream.get("width"):
            out["Video"] = (f"{stream['width']}x{stream.get('height','?')} "
                            f"{stream.get('codec_name','')}".strip())
        elif kind == "audio":
            out["Audio"] = stream.get("codec_name", "")
    return out


def _image_dims(path):
    try:
        from PIL import Image
        with Image.open(path) as img:
            return f"{img.width}x{img.height} {img.mode}"
    except Exception:
        return ""


def _pdf_info(path):
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        pages = len(reader.pages)
        text = ""
        if pages:
            text = (reader.pages[0].extract_text() or "").strip()
        return pages, " ".join(text.split())[:140]
    except Exception:
        return 0, ""


def _text_preview(path):
    try:
        raw = Path(path).read_bytes()[:MAX_PREVIEW_BYTES]
    except OSError:
        return 0, ""
    text = raw.decode("utf-8", "replace")
    lines = text.count("\n") + (1 if text.strip() else 0)
    first = [ln.strip() for ln in text.splitlines() if ln.strip()][:2]
    return lines, _redact(" / ".join(first))[:160]


def analyze_path(raw) -> dict:
    """One dropped path -> {title, summary, rows, path, kind}.
    Roman Urdu summary, machine-readable rows for the Island card."""
    path = Path(os.path.expanduser(str(raw or "")))
    if not path.exists():
        return {"title": "File nahi mili", "kind": "missing",
                "path": str(path), "rows": _rows(("Path", path)),
                "summary": f"Bro, ye file mili nahi: {path.name}"}
    if path.is_dir():
        try:
            items = sorted(path.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            items = []
        files = [p for p in items if p.is_file()]
        dirs = [p for p in items if p.is_dir()]
        total = 0
        for p in files[:500]:
            try:
                total += p.stat().st_size
            except OSError:
                pass
        names = ", ".join(p.name for p in items[:4])
        return {"title": f"Folder: {path.name}", "kind": "folder",
                "path": str(path),
                "rows": _rows(("Items", f"{len(files)} files, "
                                        f"{len(dirs)} folders"),
                              ("Size (top level)", human_size(total)),
                              ("Andar", names or "khaali hai"),
                              ("Path", path)),
                "summary": (f"Bro, ye folder hai {path.name}, andar "
                            f"{len(files)} files aur {len(dirs)} "
                            "folders hain.")}
    size = path.stat().st_size
    ext = path.suffix.lower()
    mime = mimetypes.guess_type(path.name)[0] or "unknown"
    pairs = [("Type", f"{ext or 'no extension'} · {mime}"),
             ("Size", human_size(size))]
    kind, summary = "file", f"Bro, ye file hai {path.name}, {human_size(size)}."
    if ext in _IMAGE_EXT:
        kind = "image"
        dims = _image_dims(path)
        if dims:
            pairs.append(("Dimensions", dims))
        summary = (f"Bro, ye image hai {path.name}"
                   + (f", {dims}." if dims else "."))
    elif ext in _AUDIO_EXT or ext in _VIDEO_EXT:
        kind = "audio" if ext in _AUDIO_EXT else "video"
        for k, v in _ffprobe(path).items():
            pairs.append((k, v))
        summary = f"Bro, ye {kind} file hai {path.name}, {human_size(size)}."
    elif ext == ".pdf":
        kind = "pdf"
        pages, first = _pdf_info(path)
        if pages:
            pairs.append(("Pages", pages))
        if first:
            pairs.append(("Pehla text", first))
        summary = (f"Bro, ye PDF hai {path.name}"
                   + (f", {pages} pages." if pages else "."))
    elif ext == ".zip":
        kind = "archive"
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
            pairs.append(("Andar files", len(names)))
            pairs.append(("Pehli files",
                          ", ".join(names[:4]) or "khaali"))
            summary = (f"Bro, ye zip hai {path.name}, andar "
                       f"{len(names)} files hain, bina unzip kiye "
                       "dekh liya.")
        except Exception:
            summary = f"Bro, ye zip lagti hai {path.name}, khul nahi rahi."
    elif ext in _ARCHIVE_EXT:
        kind = "archive"
        label = {".deb": "Debian package", ".appimage": "AppImage app",
                 ".iso": "ISO image"}.get(ext, "archive")
        pairs.append(("Kind", label))
        summary = f"Bro, ye {label} hai {path.name}, {human_size(size)}."
    elif ext in _TEXT_EXT or mime.startswith("text/"):
        kind = "code" if ext in _CODE_EXT else "text"
        lines, preview = _text_preview(path)
        lang = _CODE_EXT.get(ext, "Text")
        pairs.append(("Language", lang))
        if lines:
            pairs.append(("Lines", lines))
        if preview:
            pairs.append(("Preview", preview))
        summary = (f"Bro, ye {lang} file hai {path.name}, "
                   f"{lines} lines.")
    pairs.append(("Path", path))
    return {"title": path.name, "kind": kind, "path": str(path),
            "rows": _rows(*pairs), "summary": summary}


def analyze_drop(urls=None, text="") -> dict:
    """QML drop payload (file:// urls + optional text) -> card dict
    with actions. Multiple files: first analyzed, count noted."""
    paths = []
    for url in urls or []:
        u = str(url or "")
        if u.startswith("file://"):
            paths.append(unquote(urlparse(u).path))
        elif u.startswith(("http://", "https://")):
            return {"title": "Link drop hua", "kind": "url",
                    "path": u,
                    "rows": _rows(("URL", u[:160])),
                    "summary": "Bro, ye web link hai, bolo to "
                               "browser mein khol deta hoon.",
                    "actions": ["open", "copy_path"]}
        elif u:
            paths.append(u)
    text = str(text or "").strip()
    if not paths and text:
        if text.startswith(("http://", "https://")):
            return analyze_drop([text], "")
        return {"title": "Text drop hua", "kind": "text", "path": "",
                "rows": _rows(("Words", len(text.split())),
                              ("Preview", _redact(text)[:160])),
                "summary": f"Bro, text drop hua hai, "
                           f"{len(text.split())} words.",
                "actions": ["copy_path"]}
    if not paths:
        return {"title": "Kuch drop nahi hua", "kind": "empty",
                "path": "", "rows": [],
                "summary": "Bro, drop khaali tha, file dobara "
                           "Island par phenko.",
                "actions": []}
    card = analyze_path(paths[0])
    if len(paths) > 1:
        card["rows"] = (card["rows"][:MAX_ROWS - 1]
                        + [{"key": "Aur files",
                            "value": f"+{len(paths) - 1} aur drop hui"}])
        card["summary"] += f" Saath {len(paths) - 1} aur files bhi hain."
    card["actions"] = ["open", "copy_path", "convert"] \
        if card["kind"] not in ("missing", "folder") \
        else ["open", "copy_path"]
    return card
