"""Grim productivity + media hands 📄🎵 Notes/tasks/calendar/docs.

One entry point: action(action, target="", text="") -> str.
Covers document/PDF info+text+merge, local notes/tasks/calendar,
media probing (ffprobe), playlists, image headers and office
document listing.

Contract (same spirit as system_api):
- READ_ONLY actions never mutate; CONFIRM_ACTIONS (pdf_merge)
  must be confirmed by the caller (Grim's single permission gate)
  first -- needs_confirm(action) says which. Local-store adds
  (note_add/task_add/task_done/calendar_add) are not gated.
- Absent tool is graceful: read -> "SKIP: ... not available ...",
  write -> "ERROR: ... not available ..." (pdf_merge with no
  pypdf/qpdf/gs is the one documented SKIP, per spec).
  Never a fake success; writes verify by read-back where feasible.
- Every command is an argv list, no shell. All file paths must
  resolve inside the user's home directory (symlink escapes are
  rejected after resolve()); relative paths are taken from home.
- Local stores live in ~/.local/share/grim/ (notes.json,
  tasks.json, calendar.json), written atomically, 0600 files in a
  0700 directory; a corrupt store is moved aside, never silently
  overwritten. calendar_list also reads .ics/.json calendar files
  found in ~/grim-downloads and ~/.local/share/grim (top level).
- pdf_merge order: python pypdf (or PyPDF2) -> qpdf -> gs ->
  SKIP. Output must not already exist; page count is verified
  when a reader is available, otherwise stated as unverified.
- Outputs are short human summaries, capped at 1200 chars.
- _runner(cmd, timeout) -> (rc, out, err) is module-level and
  patchable for tests; the default is subprocess, list-only.
  _load_pypdf() is likewise patchable. Paths resolve via
  Path.home() per call, so tests can point HOME at a temp dir.

Argument conventions:
- doc_info/pdf_info/pdf_text/media_info/media_metadata/image_info
                               target=<file in home>
- pdf_text     text=optional page range "2" or "2-5"
- pdf_merge    target="a.pdf,b.pdf[,c.pdf]", text=<output .pdf,
               must not exist>                       [CONFIRM]
- notes_list / tasks_list / calendar_list   no args
- note_add     text=<note>          note_search  text=<query>
- task_add     text=<task>          task_done    target=<task id>
- calendar_add text="title|YYYY-MM-DD[ HH:MM]"
- playlist_list target=<dir, default ~/Music>
- office_list   target=<dir, default ~/Documents>
"""
import json
import os
import re
import struct
import subprocess
import time
import zipfile
from datetime import datetime
from pathlib import Path

ACTIONS = (
    "doc_info", "pdf_info", "pdf_merge", "pdf_text",
    "notes_list", "note_add", "note_search",
    "tasks_list", "task_add", "task_done",
    "calendar_list", "calendar_add",
    "media_info", "media_metadata", "playlist_list",
    "image_info", "office_list",
)

READ_ONLY = frozenset({
    "doc_info", "pdf_info", "pdf_text",
    "notes_list", "note_search", "tasks_list", "calendar_list",
    "media_info", "media_metadata", "playlist_list",
    "image_info", "office_list",
})

# Caller must confirm (Grim gate) before running these.
CONFIRM_ACTIONS = frozenset({"pdf_merge"})

_MAX_LEN = 1200
_MAX_ITEMS = 20
_AUDIO_EXTS = frozenset({".mp3", ".flac", ".ogg", ".opus", ".m4a",
                         ".wav", ".aac", ".wma", ".aiff"})
_OFFICE_EXTS = frozenset({".doc", ".docx", ".odt", ".rtf",
                          ".xls", ".xlsx", ".ods", ".csv",
                          ".ppt", ".pptx", ".odp"})
_TEXT_EXTS = frozenset({".txt", ".md", ".markdown", ".rst", ".log",
                        ".csv", ".tsv", ".json", ".xml", ".html",
                        ".htm", ".py", ".sh", ".ini", ".cfg",
                        ".toml", ".yaml", ".yml", ".ics"})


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


def _load_pypdf():
    """pypdf (or legacy PyPDF2) module, or None. Patchable."""
    try:
        import pypdf
        return pypdf
    except ImportError:
        pass
    try:
        import PyPDF2
        return PyPDF2
    except ImportError:
        return None


# --- helpers -----------------------------------------------------------
def _cap(s, limit=_MAX_LEN):
    s = (s or "").strip()
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


def _items(lines, total=None):
    lines = list(lines)
    total = len(lines) if total is None else total
    body = "\n".join(lines[:_MAX_ITEMS])
    if total > _MAX_ITEMS:
        body += f"\n… and {total - _MAX_ITEMS} more"
    return body


def _bad(kind, target):
    return f"ERROR: invalid {kind} {target!r} (rejected, nothing run)"


_ABSENT = re.compile(
    r"command not found|no such file or directory", re.I)


def _is_absent(rc, out, err):
    return rc == 127 or bool(_ABSENT.search(f"{out}\n{err}"))


def _fail(label, rc, out, err, read_only):
    detail = _cap((err or out or "").strip().splitlines()[0]
                  if (err or out or "").strip() else f"exit {rc}", 300)
    if _is_absent(rc, out, err):
        kind = "SKIP" if read_only else "ERROR"
        return f"{kind}: {label} not available on this system ({detail})"
    return f"ERROR: {label} failed (exit {rc}): {detail}"


def _human_size(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0


# --- home-path validation ----------------------------------------------
def _home_path(raw, must_exist=True, want_dir=False, default=None):
    """(Path, None) or (None, error_str). Must resolve inside home;
    relative paths are relative to home. Symlink escapes and
    control characters are rejected before anything touches disk."""
    t = str(raw or "").strip()
    if not t:
        if default is not None:
            t = str(default)
        else:
            return None, "ERROR: a file path (target) is required"
    if len(t) > 1000 or any(ord(c) < 32 for c in t):
        return None, _bad("path", raw)
    home = Path.home().resolve()
    p = Path(t).expanduser()
    if not p.is_absolute():
        p = home / p
    try:
        p = p.resolve()
    except (OSError, RuntimeError) as e:
        return None, f"ERROR: cannot resolve path {t!r}: {e}"
    if p != home and home not in p.parents:
        return None, (f"ERROR: path {t!r} is outside your home "
                      "directory (rejected, nothing run)")
    try:
        from core.harness import is_protected_path as _prot
        if _prot(str(p)):
            return None, "ERROR: protected path refused (secrets/profile)"
    except Exception:
        pass
    if must_exist:
        if want_dir and not p.is_dir():
            return None, f"ERROR: directory does not exist: {p}"
        if not want_dir and not p.is_file():
            return None, f"ERROR: file does not exist: {p}"
    return p, None


# --- JSON stores under ~/.local/share/grim (0600, atomic) --------------
def _data_dir():
    return Path.home() / ".local" / "share" / "grim"


def _load_store(filename):
    path = _data_dir() / filename
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (ValueError, OSError):
        # Corrupt/unreadable: keep a copy aside, start clean rather
        # than crash or silently overwrite the only copy.
        try:
            path.replace(path.with_name(
                f"{filename}.corrupt-{int(time.time())}"))
        except OSError:
            pass
        return []
    if not isinstance(data, list):
        return []
    return [r for r in data if isinstance(r, dict)]


def _save_store(filename, records):
    """Atomic write, 0600 file in a 0700 dir. Error str/None."""
    try:
        d = _data_dir()
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        tmp = d / f".{filename}.tmp-{os.getpid()}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, json.dumps(records, ensure_ascii=False,
                                    indent=1).encode("utf-8"))
        finally:
            os.close(fd)
        os.replace(tmp, d / filename)
        os.chmod(d / filename, 0o600)
    except OSError as e:
        return f"ERROR: could not save {filename}: {e}"
    return None


def _next_id(records):
    ids = [r.get("id") for r in records
           if isinstance(r.get("id"), int)]
    return (max(ids) + 1) if ids else 1


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# --- notes / tasks ------------------------------------------------------
def _notes_list():
    notes = _load_store("notes.json")
    if not notes:
        return "📝 Notes: none saved yet."
    lines = [f"#{r.get('id')} [{r.get('ts', '?')}] "
             f"{_cap(str(r.get('text', '')), 120)}"
             for r in notes]
    return _cap(f"📝 Notes ({len(notes)}):\n" + _items(lines))


def _note_add(text):
    body = str(text or "").strip()
    if not body:
        return "ERROR: note_add needs text"
    if len(body) > 10000:
        return _bad("note (max 10000 chars)", body[:60] + "…")
    notes = _load_store("notes.json")
    record = {"id": _next_id(notes), "ts": _now(), "text": body}
    notes.append(record)
    err = _save_store("notes.json", notes)
    if err:
        return err
    if record not in _load_store("notes.json"):  # verify read-back
        return "ERROR: note did not verify on read-back"
    return f"📝 Note #{record['id']} saved: {_cap(body, 120)}"


def _note_search(text):
    query = str(text or "").strip()
    if not query:
        return "ERROR: note_search needs a query (text)"
    notes = _load_store("notes.json")
    hits = [r for r in notes
            if query.lower() in str(r.get("text", "")).lower()]
    if not hits:
        return (f"📝 No notes match {query!r} "
                f"({len(notes)} note(s) searched).")
    lines = [f"#{r.get('id')} [{r.get('ts', '?')}] "
             f"{_cap(str(r.get('text', '')), 120)}" for r in hits]
    return _cap(f"📝 Notes matching {query!r} ({len(hits)}):\n"
                + _items(lines))


def _tasks_list():
    tasks = _load_store("tasks.json")
    if not tasks:
        return "✅ Tasks: none saved yet."
    ordered = sorted(tasks, key=lambda r: (bool(r.get("done")),
                                           r.get("id") or 0))
    lines = [f"#{r.get('id')} {'[x]' if r.get('done') else '[ ]'} "
             f"{_cap(str(r.get('text', '')), 120)}"
             for r in ordered]
    open_n = sum(1 for r in tasks if not r.get("done"))
    return _cap(f"✅ Tasks ({open_n} open, "
                f"{len(tasks) - open_n} done):\n" + _items(lines))


def _task_add(text):
    body = str(text or "").strip()
    if not body:
        return "ERROR: task_add needs text"
    if len(body) > 2000:
        return _bad("task (max 2000 chars)", body[:60] + "…")
    tasks = _load_store("tasks.json")
    record = {"id": _next_id(tasks), "ts": _now(), "text": body,
              "done": False}
    tasks.append(record)
    err = _save_store("tasks.json", tasks)
    if err:
        return err
    if record not in _load_store("tasks.json"):
        return "ERROR: task did not verify on read-back"
    return f"✅ Task #{record['id']} added: {_cap(body, 120)}"


def _task_done(target):
    t = str(target or "").strip().lstrip("#")
    if not re.fullmatch(r"\d{1,9}", t):
        return _bad("task id (from tasks_list)", target)
    task_id = int(t)
    tasks = _load_store("tasks.json")
    record = next((r for r in tasks if r.get("id") == task_id), None)
    if record is None:
        return f"ERROR: no task #{task_id} (see tasks_list)"
    if record.get("done"):
        return (f"✅ Task #{task_id} was already done: "
                f"{_cap(str(record.get('text', '')), 120)}")
    record["done"] = True
    record["done_ts"] = _now()
    err = _save_store("tasks.json", tasks)
    if err:
        return err
    back = next((r for r in _load_store("tasks.json")
                 if r.get("id") == task_id), None)
    if not back or not back.get("done"):
        return f"ERROR: task #{task_id} did not verify as done"
    return (f"✅ Task #{task_id} done (verified): "
            f"{_cap(str(record.get('text', '')), 120)}")


# --- calendar -----------------------------------------------------------
def _parse_when(raw):
    """'YYYY-MM-DD' / 'YYYY-MM-DD HH:MM' / ISO T form -> normalized
    string, or None. Never guesses a date it cannot parse."""
    t = str(raw or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(t, fmt)
        except ValueError:
            continue
        return dt.strftime("%Y-%m-%d %H:%M" if fmt != "%Y-%m-%d"
                           else "%Y-%m-%d")
    return None


def _calendar_add(text):
    raw = str(text or "")
    if "|" not in raw:
        return _bad("calendar text 'title|YYYY-MM-DD[ HH:MM]'", text)
    title, when_raw = (p.strip() for p in raw.split("|", 1))
    if not title or len(title) > 500:
        return _bad("calendar title (1-500 chars)", title)
    when = _parse_when(when_raw)
    if when is None:
        return _bad("calendar date 'YYYY-MM-DD[ HH:MM]'", when_raw)
    events = _load_store("calendar.json")
    record = {"id": _next_id(events), "title": title, "when": when,
              "ts": _now()}
    events.append(record)
    err = _save_store("calendar.json", events)
    if err:
        return err
    if record not in _load_store("calendar.json"):
        return "ERROR: calendar event did not verify on read-back"
    return f"📅 Event #{record['id']} added: {title} — {when}"


def _ics_events(path):
    """[(when_str, summary)] from a .ics file (unfolded, capped)."""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    unfolded = re.sub(r"\r?\n[ \t]", "", raw)
    events, current = [], {}
    for line in unfolded.splitlines():
        if line.strip() == "BEGIN:VEVENT":
            current = {}
        elif line.strip() == "END:VEVENT":
            if current.get("SUMMARY"):
                events.append((current.get("DTSTART", "?"),
                               current["SUMMARY"]))
            current = {}
        elif ":" in line:
            key, value = line.split(":", 1)
            key = key.split(";")[0].strip().upper()
            if key in ("SUMMARY", "DTSTART"):
                current[key] = value.strip()
        if len(events) >= 100:
            break
    return events


def _json_events(path):
    """[(when, title)] from a JSON list of title/when-ish objects."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    events = []
    for r in data[:100]:
        if not isinstance(r, dict):
            continue
        title = r.get("title") or r.get("summary") or r.get("name")
        when = (r.get("when") or r.get("start") or r.get("date")
                or r.get("dtstart") or "?")
        if title:
            events.append((str(when), str(title)))
    return events


def _calendar_list():
    rows = []  # (when, label)
    for r in _load_store("calendar.json"):
        rows.append((str(r.get("when", "?")),
                     f"#{r.get('id')} {r.get('title', '?')} [grim]"))
    sources = [Path.home() / "grim-downloads", _data_dir()]
    seen_files = 0
    for folder in sources:
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if seen_files >= 20 or not path.is_file():
                continue
            if path.name == "calendar.json" and folder == _data_dir():
                continue  # already listed from the store
            if path.suffix.lower() == ".ics":
                seen_files += 1
                for when, title in _ics_events(path):
                    rows.append((when, f"{title} [{path.name}]"))
            elif path.suffix.lower() == ".json":
                events = _json_events(path)
                if events:
                    seen_files += 1
                    for when, title in events:
                        rows.append((when, f"{title} [{path.name}]"))
    if not rows:
        return ("📅 Calendar: no events (local store empty, no "
                ".ics/.json calendar files in ~/grim-downloads or "
                "~/.local/share/grim).")
    rows.sort(key=lambda r: r[0])
    lines = [f"{when} — {_cap(label, 120)}" for when, label in rows]
    return _cap(f"📅 Calendar events ({len(rows)}):\n"
                + _items(lines))


# --- documents / PDF ----------------------------------------------------
def _pdf_file(target):
    p, err = _home_path(target)
    if err:
        return None, err
    try:
        with open(p, "rb") as fh:
            header = fh.read(5)
    except OSError as e:
        return None, f"ERROR: cannot read {p}: {e}"
    if header != b"%PDF-":
        return None, (f"ERROR: {p.name} is not a PDF "
                      "(bad header; nothing run)")
    return p, None


def _pdf_pages(pypdf, path):
    """(page_count, metadata_dict) via pypdf, or raises."""
    reader = pypdf.PdfReader(str(path))
    meta = {}
    try:
        info = reader.metadata or {}
        for key in ("title", "author", "subject", "creator"):
            value = getattr(info, key, None)
            if value:
                meta[key] = str(value)
    except Exception:
        pass
    return len(reader.pages), meta


def _pdf_info(target):
    p, err = _pdf_file(target)
    if err:
        return err
    size = _human_size(p.stat().st_size)
    pypdf = _load_pypdf()
    if pypdf is not None:
        try:
            pages, meta = _pdf_pages(pypdf, p)
        except Exception as e:
            return f"ERROR: cannot parse PDF {p.name}: {e}"
        parts = [f"{pages} page(s)"]
        parts += [f"{k}: {_cap(v, 80)}" for k, v in meta.items()]
        return _cap(f"📄 PDF {p.name} ({size}): " + "; ".join(parts))
    rc, out, err_s = _run(["pdfinfo", "--", str(p)], timeout=30)
    if rc == 0:
        fields = {}
        for line in out.splitlines():
            m = re.match(r"(Title|Author|Pages|Page size|"
                         r"PDF version):\s*(.+)", line)
            if m and m.group(2).strip():
                fields[m.group(1)] = m.group(2).strip()
        parts = [f"{fields.get('Pages', '?')} page(s)"]
        for key in ("Title", "Author", "Page size", "PDF version"):
            if key in fields:
                parts.append(f"{key.lower()}: {_cap(fields[key], 80)}")
        return _cap(f"📄 PDF {p.name} ({size}, via pdfinfo): "
                    + "; ".join(parts))
    if not _is_absent(rc, out, err_s):
        return _fail(f"pdfinfo {p.name}", rc, out, err_s,
                     read_only=True)
    # Header-only honesty: no reader available, do not invent pages.
    try:
        version = p.read_bytes()[:8].decode("ascii", "replace")
    except OSError:
        version = "%PDF-?"
    return (f"📄 PDF {p.name} ({size}, {version.strip()}): page "
            "count/metadata unavailable — install python pypdf or "
            "poppler-utils (pdfinfo) for full PDF info.")


def _page_range(text):
    """'' -> (None, None); '3' -> (3,3); '2-5' -> (2,5); else None."""
    t = str(text or "").strip()
    if not t:
        return None, None
    m = re.fullmatch(r"(\d{1,6})(?:\s*-\s*(\d{1,6}))?", t)
    if not m:
        return None
    first = int(m.group(1))
    last = int(m.group(2)) if m.group(2) else first
    if first < 1 or last < first:
        return None
    return first, last


def _pdf_text(target, text):
    p, err = _pdf_file(target)
    if err:
        return err
    rng = _page_range(text)
    if rng is None:
        return _bad("page range ('3' or '2-5')", text)
    first, last = rng
    pypdf = _load_pypdf()
    if pypdf is not None:
        try:
            reader = pypdf.PdfReader(str(p))
            total = len(reader.pages)
            lo = (first or 1) - 1
            hi = min(last or total, total)
            if lo >= total:
                return (f"ERROR: {p.name} has {total} page(s); "
                        f"page {first} does not exist")
            chunks = []
            for i in range(lo, hi):
                chunks.append(reader.pages[i].extract_text() or "")
        except Exception as e:
            return f"ERROR: cannot extract text from {p.name}: {e}"
        body = "\n".join(chunks).strip()
        return _cap(f"📄 {p.name} text (pages {lo + 1}-{hi} of "
                    f"{total}, {len(body)} chars):\n"
                    + (body or "(no extractable text — scanned "
                               "image PDF?)"))
    cmd = ["pdftotext", "-layout"]
    if first:
        cmd += ["-f", str(first), "-l", str(last)]
    cmd += ["--", str(p), "-"]
    rc, out, err_s = _run(cmd, timeout=60)
    if rc != 0:
        return _fail(f"pdftotext {p.name}", rc, out, err_s,
                     read_only=True)
    body = out.strip()
    return _cap(f"📄 {p.name} text (via pdftotext, "
                f"{len(body)} chars):\n"
                + (body or "(no extractable text — scanned "
                           "image PDF?)"))


def _pdf_merge(target, text):
    """Caller (Grim gate) must have confirmed: needs_confirm().
    pypdf -> qpdf -> gs -> SKIP (documented exception)."""
    raw_parts = [s.strip() for s in str(target or "").split(",")
                 if s.strip()]
    if len(raw_parts) < 2:
        return _bad("pdf_merge target 'a.pdf,b.pdf' (2+ PDFs)",
                    target)
    inputs = []
    for part in raw_parts:
        p, err = _pdf_file(part)
        if err:
            return err
        inputs.append(p)
    if not str(text or "").strip():
        return ("ERROR: pdf_merge needs an output path (text), "
                "e.g. text='~/Documents/merged.pdf'")
    dest, err = _home_path(text, must_exist=False)
    if err:
        return err
    if dest.suffix.lower() != ".pdf":
        return _bad("pdf_merge output (must end .pdf)", text)
    if dest.exists():
        return (f"ERROR: output already exists, refusing to "
                f"overwrite: {dest} (pick another name)")
    if not dest.parent.is_dir():
        return f"ERROR: output directory does not exist: {dest.parent}"
    if dest in inputs:
        return "ERROR: merge output is one of the input PDFs"

    tmp = dest.parent / f".{dest.name}.tmp-{os.getpid()}.pdf"
    errors = []
    pypdf = _load_pypdf()
    expected_pages = None
    if pypdf is not None:
        try:
            writer = pypdf.PdfWriter()
            expected_pages = 0
            for p in inputs:
                reader = pypdf.PdfReader(str(p))
                expected_pages += len(reader.pages)
                for page in reader.pages:
                    writer.add_page(page)
            with open(tmp, "wb") as fh:
                writer.write(fh)
            got, _meta = _pdf_pages(pypdf, tmp)
            if got != expected_pages:
                tmp.unlink(missing_ok=True)
                return (f"ERROR: merged PDF did not verify — "
                        f"{got} pages, expected {expected_pages}; "
                        "nothing kept")
            os.replace(tmp, dest)
            return (f"📄 Merged {len(inputs)} PDFs → {dest} "
                    f"({got} pages, verified via pypdf).")
        except Exception as e:
            errors.append(f"pypdf: {e}")
            tmp.unlink(missing_ok=True)

    attempts = [
        ("qpdf", ["qpdf", "--empty", "--pages"]
         + [str(p) for p in inputs] + ["--", str(tmp)]),
        ("gs", ["gs", "-dBATCH", "-dNOPAUSE", "-q",
                "-sDEVICE=pdfwrite",
                f"-sOutputFile={tmp}"] + [str(p) for p in inputs]),
    ]
    tried = []
    for label, cmd in attempts:
        rc, out, err_s = _run(cmd, timeout=300)
        if rc == 0 and tmp.is_file() and tmp.stat().st_size > 0:
            with open(tmp, "rb") as fh:
                if fh.read(5) != b"%PDF-":
                    tmp.unlink(missing_ok=True)
                    errors.append(f"{label}: output is not a PDF")
                    continue
            os.replace(tmp, dest)
            return (f"📄 Merged {len(inputs)} PDFs → {dest} "
                    f"({_human_size(dest.stat().st_size)}, via "
                    f"{label}; PDF header verified, page count "
                    "unverified — no pypdf).")
        tmp.unlink(missing_ok=True)
        if _is_absent(rc, out, err_s):
            continue
        tried.append(label)
        errors.append(f"{label}: "
                      + _cap((err_s or out).strip(), 200))
    if not errors and pypdf is None:
        return ("SKIP: PDF merge not available on this system "
                "(no python pypdf, qpdf or gs found). Install one: "
                "pip install pypdf, or apt install qpdf.")
    return ("ERROR: PDF merge failed: " + "; ".join(errors)
            + " (nothing kept)")


def _doc_info(target):
    p, err = _home_path(target)
    if err:
        return err
    size = _human_size(p.stat().st_size)
    modified = datetime.fromtimestamp(
        p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    suffix = p.suffix.lower()
    head = f"📄 {p.name} ({size}, modified {modified})"
    if suffix == ".pdf":
        return _cap(head + "\n" + _pdf_info(str(p)))
    if suffix in (".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp"):
        try:
            with zipfile.ZipFile(p) as zf:
                names = zf.namelist()
        except (zipfile.BadZipFile, OSError) as e:
            return f"ERROR: {p.name} is not a readable office zip: {e}"
        kind = {".docx": "Word", ".xlsx": "Excel", ".pptx": "PowerPoint",
                ".odt": "ODF text", ".ods": "ODF sheet",
                ".odp": "ODF presentation"}[suffix]
        markers = [n for n in names if n.endswith(
            ("document.xml", "workbook.xml", "presentation.xml",
             "content.xml"))]
        return _cap(f"{head}: {kind} document, {len(names)} "
                    f"container part(s)"
                    + (f" ({', '.join(markers[:3])})" if markers
                       else " (no main content part found — "
                            "possibly corrupt)"))
    if suffix in _TEXT_EXTS:
        try:
            raw = p.read_bytes()[:5 * 1024 * 1024]
            body = raw.decode("utf-8", errors="replace")
        except OSError as e:
            return f"ERROR: cannot read {p.name}: {e}"
        lines = len(body.splitlines())
        words = len(body.split())
        capped = " (first 5 MB counted)" \
            if p.stat().st_size > len(raw) else ""
        return _cap(f"{head}: text document, {lines} line(s), "
                    f"{words} word(s){capped}")
    rc, out, _err = _run(["file", "-b", "--", str(p)], timeout=10)
    if rc == 0 and out.strip():
        return _cap(f"{head}: {_cap(out.strip(), 200)}")
    return _cap(f"{head}: {suffix or 'no'} extension; no detailed "
                "reader for this type (file tool unavailable).")


# --- media --------------------------------------------------------------
def _ffprobe(path):
    """(parsed_json, None) or (None, error_str)."""
    rc, out, err = _run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams",
         "-of", "json", "--", str(path)], timeout=60)
    if rc != 0:
        return None, _fail(f"ffprobe {path.name}", rc, out, err,
                           read_only=True)
    try:
        return json.loads(out), None
    except ValueError:
        return None, (f"ERROR: ffprobe returned unparseable output "
                      f"for {path.name}")


def _duration(seconds):
    try:
        total = int(float(seconds))
    except (TypeError, ValueError):
        return None
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _media_info(target):
    p, err = _home_path(target)
    if err:
        return err
    data, err = _ffprobe(p)
    if err:
        return err
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    parts = []
    if fmt.get("format_long_name") or fmt.get("format_name"):
        parts.append(str(fmt.get("format_long_name")
                         or fmt.get("format_name")))
    dur = _duration(fmt.get("duration"))
    if dur:
        parts.append(f"duration {dur}")
    if fmt.get("bit_rate"):
        try:
            parts.append(f"{int(fmt['bit_rate']) // 1000} kbps")
        except (TypeError, ValueError):
            pass
    lines = []
    for s in streams:
        kind = s.get("codec_type", "?")
        codec = s.get("codec_name", "?")
        detail = ""
        if kind == "video" and s.get("width"):
            detail = f" {s['width']}x{s.get('height', '?')}"
            rate = str(s.get("avg_frame_rate") or "")
            m = re.fullmatch(r"(\d+)/(\d+)", rate)
            if m and int(m.group(2)):
                detail += f" {int(m.group(1)) / int(m.group(2)):.0f}fps"
        elif kind == "audio" and s.get("sample_rate"):
            detail = (f" {s['sample_rate']}Hz "
                      f"{s.get('channels', '?')}ch")
        lines.append(f"{kind}: {codec}{detail}")
    head = (f"🎵 {p.name} ({_human_size(p.stat().st_size)}"
            + (", " + ", ".join(parts) if parts else "") + ")")
    if not lines:
        return head + ": ffprobe found no streams."
    return _cap(head + f" — {len(lines)} stream(s):\n"
                + _items(lines))


def _media_metadata(target):
    p, err = _home_path(target)
    if err:
        return err
    data, err = _ffprobe(p)
    if err:
        return err
    tags = {}
    for key, value in ((data.get("format") or {}).get("tags")
                       or {}).items():
        tags[str(key).lower()] = str(value)
    for s in data.get("streams") or []:
        for key, value in (s.get("tags") or {}).items():
            tags.setdefault(str(key).lower(), str(value))
    if not tags:
        return f"🎵 {p.name}: no embedded metadata tags."
    order = ["title", "artist", "album", "album_artist", "date",
             "genre", "track", "composer", "comment"]
    keys = [k for k in order if k in tags] + \
        sorted(k for k in tags if k not in order)
    lines = [f"{k}: {_cap(tags[k], 120)}" for k in keys]
    return _cap(f"🎵 {p.name} metadata ({len(lines)} tag(s)):\n"
                + _items(lines))


def _walk_files(folder, exts, cap=1000):
    found = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs
                   if not os.path.islink(os.path.join(root, d))]
        for name in sorted(files):
            if Path(name).suffix.lower() in exts:
                found.append(Path(root) / name)
                if len(found) >= cap:
                    return found, True
    return found, False


def _playlist_list(target):
    folder, err = _home_path(target, want_dir=True,
                             default=Path.home() / "Music")
    if err:
        return err
    files, capped = _walk_files(folder, _AUDIO_EXTS)
    if not files:
        return f"🎵 Playlist: no audio files under {folder}."
    total = 0
    for f in files:
        try:
            total += f.stat().st_size
        except OSError:
            pass
    lines = [str(f.relative_to(folder)) for f in files]
    return _cap(f"🎵 Audio under {folder}: {len(files)} file(s), "
                f"{_human_size(total)}"
                + (" (scan capped at 1000)" if capped else "")
                + ":\n" + _items(lines))


def _office_list(target):
    folder, err = _home_path(target, want_dir=True,
                             default=Path.home() / "Documents")
    if err:
        return err
    files, capped = _walk_files(folder, _OFFICE_EXTS | {".pdf"})
    if not files:
        return f"📄 Office documents: none under {folder}."
    counts = {}
    for f in files:
        counts[f.suffix.lower()] = counts.get(f.suffix.lower(), 0) + 1
    summary = ", ".join(f"{ext}×{n}" for ext, n in
                        sorted(counts.items()))
    lines = [str(f.relative_to(folder)) for f in files]
    return _cap(f"📄 Documents under {folder}: {len(files)} "
                f"file(s) ({summary})"
                + (" (scan capped at 1000)" if capped else "")
                + ":\n" + _items(lines))


# --- images (header parsers, no fake dimensions) ------------------------
def _image_dimensions(data):
    """(format, width, height, extra) or None. Parses real headers:
    PNG IHDR, GIF LSD, BMP DIB, JPEG SOF, WebP VP8/VP8L/VP8X."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 26:
        w, h = struct.unpack(">II", data[16:24])
        return "PNG", w, h, f"bit depth {data[24]}, color type {data[25]}"
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        w, h = struct.unpack("<HH", data[6:10])
        return "GIF", w, h, ""
    if data[:2] == b"BM" and len(data) >= 26:
        w, h = struct.unpack("<ii", data[18:26])
        return "BMP", w, abs(h), ""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" \
            and len(data) >= 30:
        chunk = data[12:16]
        if chunk == b"VP8X":
            w = 1 + int.from_bytes(data[24:27], "little")
            h = 1 + int.from_bytes(data[27:30], "little")
            return "WebP (extended)", w, h, ""
        if chunk == b"VP8L" and data[20] == 0x2F:
            bits = int.from_bytes(data[21:25], "little")
            return "WebP (lossless)", (bits & 0x3FFF) + 1, \
                ((bits >> 14) & 0x3FFF) + 1, ""
        if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
            w = struct.unpack("<H", data[26:28])[0] & 0x3FFF
            h = struct.unpack("<H", data[28:30])[0] & 0x3FFF
            return "WebP (lossy)", w, h, ""
        return "WebP", None, None, "dimensions not in header chunk"
    if data[:2] == b"\xff\xd8":  # JPEG: scan for a Start-Of-Frame
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                          0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return "JPEG", w, h, f"precision {data[i + 4]}-bit"
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
            if seg_len < 2:
                break
            i += 2 + seg_len
        return "JPEG", None, None, "no SOF marker in first 64 KB"
    return None


def _image_info(target):
    p, err = _home_path(target)
    if err:
        return err
    try:
        with open(p, "rb") as fh:
            data = fh.read(65536)
    except OSError as e:
        return f"ERROR: cannot read {p.name}: {e}"
    parsed = _image_dimensions(data)
    size = _human_size(p.stat().st_size)
    if parsed:
        fmt, w, h, extra = parsed
        dims = f"{w}x{h}" if w and h else "dimensions unknown"
        return _cap(f"🖼️ {p.name} ({size}): {fmt}, {dims}"
                    + (f", {extra}" if extra else ""))
    rc, out, _err = _run(["file", "-b", "--", str(p)], timeout=10)
    if rc == 0 and out.strip():
        return _cap(f"🖼️ {p.name} ({size}): {_cap(out.strip(), 200)}")
    return (f"SKIP: image info not available for {p.name} "
            f"({size}; unrecognized header and no 'file' tool)")


# --- dispatch ----------------------------------------------------------
def action(action, target="", text="") -> str:
    a = str(action or "").strip().lower()
    t = str(target or "")
    x = str(text or "")
    if a not in ACTIONS:
        return (f"ERROR: unknown productivity_media action {a!r}. "
                "Use: " + "/".join(ACTIONS))
    if len(t) > 1000 or len(x) > 10000:
        return "ERROR: target/text too long (rejected, nothing run)"
    t = t.strip()
    if a == "doc_info":
        return _doc_info(t)
    if a == "pdf_info":
        return _pdf_info(t)
    if a == "pdf_merge":
        return _pdf_merge(t, x.strip())
    if a == "pdf_text":
        return _pdf_text(t, x.strip())
    if a == "notes_list":
        return _notes_list()
    if a == "note_add":
        return _note_add(x or t)
    if a == "note_search":
        return _note_search(x or t)
    if a == "tasks_list":
        return _tasks_list()
    if a == "task_add":
        return _task_add(x or t)
    if a == "task_done":
        return _task_done(t or x)
    if a == "calendar_list":
        return _calendar_list()
    if a == "calendar_add":
        return _calendar_add(x or t)
    if a == "media_info":
        return _media_info(t)
    if a == "media_metadata":
        return _media_metadata(t)
    if a == "playlist_list":
        return _playlist_list(t)
    if a == "image_info":
        return _image_info(t)
    if a == "office_list":
        return _office_list(t)
    return (f"ERROR: unknown productivity_media action {a!r}. "
            "Use: " + "/".join(ACTIONS))
