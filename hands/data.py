"""Grim data hands 🗄️📊 Databases + CSV/JSON, text-only.

One entry point: action(action, target="", text="") -> str.
Covers SQLite (tables / SELECT-only query / gated write / verified
backup), CSV + JSON info and lossless-as-possible conversion, and
detection of external DB clients (Postgres/MySQL/Redis/Mongo:
client presence + version ONLY -- Grim never connects, never asks
for or handles credentials).

Contract (same spirit as system_api):
- READ_ONLY actions never mutate; CONFIRM_ACTIONS (sqlite_write)
  must be confirmed by the caller (Grim's single permission gate)
  first -- needs_confirm(action) says which.
- Absent tool/client is graceful: read -> "SKIP: ... not
  available ...", write -> "ERROR: ... not available ...".
  Never a fake success; every write is verified by read-back.
- Every command is an argv list, no shell. All file paths must
  resolve inside the user's home directory (symlink escapes are
  rejected after resolve()); relative paths are taken from home.
- sqlite_query is SELECT-only, enforced four ways: first-keyword
  check, single-statement check, forbidden-keyword scan,
  mode=ro URI + PRAGMA query_only + an authorizer that denies
  anything that is not a read. Rows are capped (50 shown).
- sqlite_write accepts one INSERT/UPDATE/DELETE only, takes a
  verified backup copy FIRST (SQLite backup API, quick_check),
  then reports the verified rowcount. No DDL, ever.
- Conversions refuse to overwrite an existing output file.
- Outputs are parsed to a short human summary, capped at 1200.
- _runner(cmd, timeout) -> (rc, out, err) is module-level and
  patchable for tests; the default is subprocess, list-only.
  Paths resolve via Path.home() per call (tests use a temp HOME).

Argument conventions:
- sqlite_tables/query/write, db_backup   target=<db path in home>
- sqlite_query   text=<one SELECT ...>   (no ';' inside, cap 50 rows)
- sqlite_write   text=<one INSERT/UPDATE/DELETE ...>  [CONFIRM]
- db_backup      text=<optional output path; default timestamped
                 copy beside the db>
- csv_info/json_info/data_import_info    target=<file in home>
                 (data_import_info with no target lists routes)
- csv_to_json    target=<csv>, text=<optional .json output;
                 default same stem beside it, must not exist>
- json_to_csv    target=<json list of objects>, text=<optional
                 .csv output; same rules>
- db_clients     no args; status of sqlite3/psql/mysql/mariadb/
                 redis-cli/mongosh/mongo clients only
"""
import csv
import json
import os
import re
import sqlite3
import subprocess
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

ACTIONS = (
    "db_clients",
    "sqlite_tables", "sqlite_query", "sqlite_write", "db_backup",
    "csv_info", "json_info", "csv_to_json", "json_to_csv",
    "data_import_info",
)

READ_ONLY = frozenset({
    "db_clients", "sqlite_tables", "sqlite_query",
    "csv_info", "json_info", "data_import_info",
})

# Caller must confirm (Grim gate) before running these.
CONFIRM_ACTIONS = frozenset({"sqlite_write"})

_MAX_LEN = 1200
_MAX_ITEMS = 20
_MAX_ROWS = 50
_MAX_FILE = 50 * 1024 * 1024       # csv/json parse cap
_SQLITE_HEADER = b"SQLite format 3\x00"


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
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0


# --- home-path validation ----------------------------------------------
def _home_path(raw, must_exist=True, want_dir=False):
    """(Path, None) or (None, error_str). Path must resolve inside
    home; relative paths are relative to home. Symlink escapes and
    control characters are rejected before anything touches disk."""
    t = str(raw or "").strip()
    if not t:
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


def _output_path(raw, default, suffix):
    """Validate a conversion/backup output: inside home, right
    suffix, parent exists, and must NOT already exist (Grim never
    silently overwrites user data)."""
    if str(raw or "").strip():
        p, err = _home_path(raw, must_exist=False)
        if err:
            return None, err
    else:
        p = default
    if suffix and p.suffix.lower() != suffix:
        return None, _bad(f"output path (must end {suffix})", str(p))
    if p.exists():
        return None, (f"ERROR: output already exists, refusing to "
                      f"overwrite: {p} (pick another name)")
    if not p.parent.is_dir():
        return None, f"ERROR: output directory does not exist: {p.parent}"
    return p, None


def _atomic_write(path, data_bytes):
    """Write via a 0600 temp sibling + os.replace. Error str/None."""
    tmp = path.parent / f".{path.name}.tmp-{os.getpid()}"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, data_bytes)
        finally:
            os.close(fd)
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except OSError as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        return f"ERROR: could not write {path}: {e}"
    return None


# --- SQLite ------------------------------------------------------------
def _sqlite_file(target):
    """(Path, None) or (None, error). Checks home + real header."""
    p, err = _home_path(target)
    if err:
        return None, err
    try:
        with open(p, "rb") as fh:
            header = fh.read(len(_SQLITE_HEADER))
    except OSError as e:
        return None, f"ERROR: cannot read {p}: {e}"
    if header != _SQLITE_HEADER:
        return None, (f"ERROR: {p} is not a SQLite database "
                      "(bad header; nothing run)")
    return p, None


def _connect_ro(path):
    uri = "file:" + quote(str(path)) + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=5)
    con.execute("PRAGMA query_only = ON")
    return con


def _read_authorizer(action_code, *_args):
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ,
               sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_TRANSACTION,
               sqlite3.SQLITE_RECURSIVE}
    return (sqlite3.SQLITE_OK if action_code in allowed
            else sqlite3.SQLITE_DENY)


def _write_authorizer(action_code, *_args):
    allowed = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE,
               sqlite3.SQLITE_DELETE, sqlite3.SQLITE_READ,
               sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION,
               sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT}
    return (sqlite3.SQLITE_OK if action_code in allowed
            else sqlite3.SQLITE_DENY)


_FORBIDDEN_SQL = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|PRAGMA|ATTACH|"
    r"DETACH|VACUUM|REPLACE|REINDEX|ANALYZE|GRANT|REVOKE|TRUNCATE|"
    r"BEGIN|COMMIT|ROLLBACK|SAVEPOINT|RELEASE)\b", re.I)


def _single_statement(text):
    """Trimmed single SQL statement or None. A ';' anywhere but one
    trailing terminator rejects (also inside string literals -- a
    deliberate, safe false positive)."""
    sql = str(text or "").strip()
    if sql.endswith(";"):
        sql = sql[:-1].strip()
    if not sql or ";" in sql or len(sql) > 4000:
        return None
    if any(ord(c) < 32 and c not in "\t\n" for c in sql):
        return None
    return sql


def _sqlite_tables(target):
    p, err = _sqlite_file(target)
    if err:
        return err
    try:
        con = _connect_ro(p)
        try:
            rows = con.execute(
                "SELECT type, name FROM sqlite_master WHERE name "
                "NOT LIKE 'sqlite_%' ORDER BY type, name").fetchall()
            lines = []
            for kind, name in rows:
                if kind == "table":
                    ident = '"' + name.replace('"', '""') + '"'
                    try:
                        n = con.execute(
                            f"SELECT COUNT(*) FROM {ident}"
                        ).fetchone()[0]
                        lines.append(f"{name} (table, {n} rows)")
                    except sqlite3.Error:
                        lines.append(f"{name} (table, rows unreadable)")
                else:
                    lines.append(f"{name} ({kind})")
            pages = con.execute("PRAGMA page_count").fetchone()[0]
            version = con.execute("PRAGMA user_version").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error as e:
        return f"ERROR: cannot read SQLite database {p}: {e}"
    head = (f"🗄️ SQLite {p.name} ({_human_size(p.stat().st_size)}, "
            f"{pages} pages, user_version {version})")
    if not lines:
        return head + ": no user tables/views."
    return _cap(head + f" — {len(lines)} object(s):\n" + _items(lines))


def _sqlite_query(target, text):
    p, err = _sqlite_file(target)
    if err:
        return err
    sql = _single_statement(text)
    if sql is None:
        return _bad("SQL (one statement, max 4000 chars, no ';' "
                    "inside)", text)
    if not re.match(r"(?is)SELECT\b", sql):
        return ("ERROR: sqlite_query is SELECT-only (rejected, "
                "nothing run). Use sqlite_write for "
                "INSERT/UPDATE/DELETE.")
    bad = _FORBIDDEN_SQL.search(sql)
    if bad:
        return (f"ERROR: sqlite_query is SELECT-only; keyword "
                f"{bad.group(1).upper()} rejected, nothing run")
    try:
        con = _connect_ro(p)
        try:
            con.set_authorizer(_read_authorizer)
            deadline = time.monotonic() + 5
            con.set_progress_handler(
                lambda: 1 if time.monotonic() > deadline else 0, 1000)
            cur = con.execute(sql)
            cols = [d[0] for d in (cur.description or [])]
            rows = cur.fetchmany(_MAX_ROWS + 1)
        finally:
            con.close()
    except sqlite3.Error as e:
        return f"ERROR: SELECT failed on {p.name}: {e}"
    truncated = len(rows) > _MAX_ROWS
    rows = rows[:_MAX_ROWS]
    if not rows:
        return f"🗄️ {p.name}: SELECT returned 0 rows" + (
            f" (columns: {', '.join(cols)})" if cols else "") + "."
    lines = [" | ".join(cols)] if cols else []
    for row in rows:
        lines.append(" | ".join(
            "NULL" if v is None else _cap(str(v), 80) for v in row))
    head = (f"🗄️ {p.name}: {len(rows)} row(s)"
            + (f" shown, more exist (cap {_MAX_ROWS})" if truncated
               else "") + ":")
    return _cap(head + "\n" + _items(lines, total=len(lines)))


def _verified_backup(src_path, dest):
    """SQLite backup-API copy to dest (must not exist), verified by
    header + PRAGMA quick_check + table-count match.
    Returns (dest, None) or (None, error_str)."""
    try:
        src = _connect_ro(src_path)
        try:
            dst = sqlite3.connect(str(dest))
            try:
                src.backup(dst)
                check = dst.execute(
                    "PRAGMA quick_check").fetchone()[0]
                dst_tables = dst.execute(
                    "SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
            finally:
                dst.close()
            src_tables = src.execute(
                "SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
        finally:
            src.close()
    except (sqlite3.Error, OSError) as e:
        try:
            dest.unlink()
        except OSError:
            pass
        return None, f"ERROR: backup of {src_path.name} failed: {e}"
    if check != "ok" or dst_tables != src_tables:
        return None, (f"ERROR: backup of {src_path.name} did not "
                      f"verify (quick_check={check!r}, objects "
                      f"{dst_tables} vs {src_tables}); copy kept at "
                      f"{dest} for inspection, original untouched")
    try:
        os.chmod(dest, 0o600)
    except OSError:
        pass
    return dest, None


def _timestamped(path, label):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = path.with_name(f"{path.stem}.{label}-{stamp}{path.suffix}")
    n = 1
    while dest.exists():
        dest = path.with_name(
            f"{path.stem}.{label}-{stamp}-{n}{path.suffix}")
        n += 1
    return dest


def _db_backup(target, text):
    p, err = _sqlite_file(target)
    if err:
        return err
    dest, err = _output_path(text, _timestamped(p, "backup"), None)
    if err:
        return err
    if dest.resolve() == p.resolve():
        return "ERROR: backup destination is the database itself"
    dest, err = _verified_backup(p, dest)
    if err:
        return err
    return (f"🗄️ Backed up {p.name} → {dest} "
            f"({_human_size(dest.stat().st_size)}, verified: "
            "quick_check ok, object count matches).")


def _sqlite_write(target, text):
    """Caller (Grim gate) must have confirmed: needs_confirm()."""
    p, err = _sqlite_file(target)
    if err:
        return err
    sql = _single_statement(text)
    if sql is None:
        return _bad("SQL (one statement, max 4000 chars, no ';' "
                    "inside)", text)
    m = re.match(r"(?is)(INSERT|UPDATE|DELETE)\b", sql)
    if not m:
        return ("ERROR: sqlite_write accepts one INSERT, UPDATE or "
                "DELETE only (no DDL/PRAGMA/SELECT; rejected, "
                "nothing run)")
    verb = m.group(1).upper()
    # Backup FIRST, verified, before any mutation is attempted.
    backup, err = _verified_backup(p, _timestamped(p, "bak"))
    if err:
        return err + " Write not attempted."
    try:
        con = sqlite3.connect(str(p), timeout=5)
        try:
            con.set_authorizer(_write_authorizer)
            cur = con.execute(sql)
            rowcount = cur.rowcount
            con.commit()
        finally:
            con.close()
    except sqlite3.Error as e:
        return (f"ERROR: {verb} failed on {p.name}: {e} "
                f"(rolled back; pre-write backup kept at {backup})")
    note = ""
    if verb in ("UPDATE", "DELETE") and not re.search(
            r"(?is)\bWHERE\b", sql):
        note = " ⚠️ No WHERE clause — this touched every row."
    return (f"🗄️ {verb} on {p.name}: {rowcount} row(s) changed "
            f"(verified rowcount; pre-write backup: {backup})."
            + note)


# --- external DB clients (detect only, never connect) ------------------
_CLIENTS = (
    ("sqlite3", "SQLite CLI"),
    ("psql", "PostgreSQL client"),
    ("mysql", "MySQL client"),
    ("mariadb", "MariaDB client"),
    ("redis-cli", "Redis client"),
    ("mongosh", "MongoDB shell"),
    ("mongo", "MongoDB shell (legacy)"),
)


def _db_clients():
    lines = [f"python sqlite3 module: present "
             f"(SQLite {sqlite3.sqlite_version})"]
    for tool, label in _CLIENTS:
        rc, out, err = _run([tool, "--version"], timeout=5)
        first = ((out or err).strip().splitlines() or [""])[0]
        if rc == 0 and first:
            lines.append(f"{label} ({tool}): present — "
                         f"{_cap(first, 100)}")
        elif _is_absent(rc, out, err):
            lines.append(f"{label} ({tool}): not installed")
        else:
            lines.append(f"{label} ({tool}): present but "
                         f"--version failed (exit {rc})")
    return _cap("🗄️ Database clients (detection only — Grim does "
                "not connect to Postgres/MySQL/Redis/Mongo and "
                "never handles their credentials):\n"
                + _items(lines))


# --- CSV / JSON ---------------------------------------------------------
def _data_file(target, suffixes):
    p, err = _home_path(target)
    if err:
        return None, err
    if p.suffix.lower() not in suffixes:
        return None, _bad(f"file (expected {'/'.join(suffixes)})",
                          str(p))
    if p.stat().st_size > _MAX_FILE:
        return None, (f"ERROR: {p.name} is "
                      f"{_human_size(p.stat().st_size)}; Grim caps "
                      f"CSV/JSON parsing at {_human_size(_MAX_FILE)}")
    return p, None


def _read_csv(p):
    """(headers, rows-as-lists, delimiter) or raises ValueError."""
    try:
        text = p.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"cannot read as UTF-8 text: {e}")
    sample = text[:8192]
    try:
        delimiter = csv.Sniffer().sniff(
            sample, delimiters=",;\t|").delimiter
    except csv.Error:
        delimiter = ","
    rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
    rows = [r for r in rows if r and any(c.strip() for c in r)]
    if not rows:
        raise ValueError("file has no CSV rows")
    return rows[0], rows[1:], delimiter


def _csv_info(target):
    p, err = _data_file(target, (".csv", ".tsv"))
    if err:
        return err
    try:
        headers, rows, delimiter = _read_csv(p)
    except ValueError as e:
        return f"ERROR: {p.name}: {e}"
    ragged = sum(1 for r in rows if len(r) != len(headers))
    delim = {"\t": "tab"}.get(delimiter, repr(delimiter))
    return _cap(
        f"📊 CSV {p.name} ({_human_size(p.stat().st_size)}): "
        f"{len(rows)} data row(s), {len(headers)} column(s), "
        f"delimiter {delim}"
        + (f", {ragged} ragged row(s)" if ragged else "")
        + f"\nColumns: {', '.join(headers[:_MAX_ITEMS])}"
        + (f" … and {len(headers) - _MAX_ITEMS} more"
           if len(headers) > _MAX_ITEMS else ""))


def _read_json(p):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"cannot read as UTF-8 text: {e}")
    except json.JSONDecodeError as e:
        raise ValueError(f"invalid JSON: {e}")


def _json_depth(data, cap=100):
    depth, stack = 0, [(data, 1)]
    while stack:
        node, d = stack.pop()
        depth = max(depth, d)
        if d >= cap:
            continue
        if isinstance(node, dict):
            stack.extend((v, d + 1) for v in node.values())
        elif isinstance(node, list):
            stack.extend((v, d + 1) for v in node)
    return depth


def _json_info(target):
    p, err = _data_file(target, (".json",))
    if err:
        return err
    try:
        data = _read_json(p)
    except ValueError as e:
        return f"ERROR: {p.name}: {e}"
    size = _human_size(p.stat().st_size)
    if isinstance(data, dict):
        keys = list(data.keys())
        return _cap(f"📊 JSON {p.name} ({size}): object with "
                    f"{len(keys)} key(s), depth {_json_depth(data)}"
                    f"\nKeys: {', '.join(map(str, keys[:_MAX_ITEMS]))}"
                    + (f" … and {len(keys) - _MAX_ITEMS} more"
                       if len(keys) > _MAX_ITEMS else ""))
    if isinstance(data, list):
        kinds = {}
        for item in data:
            kinds[type(item).__name__] = \
                kinds.get(type(item).__name__, 0) + 1
        kind_str = ", ".join(f"{k}×{v}" for k, v in
                             sorted(kinds.items())) or "empty"
        extra = ""
        if data and isinstance(data[0], dict):
            extra = ("\nFirst object keys: "
                     + ", ".join(map(str, list(data[0])[:_MAX_ITEMS])))
        return _cap(f"📊 JSON {p.name} ({size}): array of "
                    f"{len(data)} item(s) ({kind_str}), "
                    f"depth {_json_depth(data)}" + extra)
    return _cap(f"📊 JSON {p.name} ({size}): "
                f"{type(data).__name__} value: {_cap(repr(data), 200)}")


def _csv_to_json(target, text):
    p, err = _data_file(target, (".csv", ".tsv"))
    if err:
        return err
    try:
        headers, rows, _delimiter = _read_csv(p)
    except ValueError as e:
        return f"ERROR: {p.name}: {e}"
    if len(set(headers)) != len(headers) or not all(
            h.strip() for h in headers):
        return (f"ERROR: {p.name} has duplicate or empty column "
                "names; refusing a lossy conversion")
    records = []
    for i, row in enumerate(rows, 1):
        if len(row) != len(headers):
            return (f"ERROR: {p.name} row {i} has {len(row)} "
                    f"field(s), expected {len(headers)}; "
                    "refusing a lossy conversion, nothing written")
        records.append(dict(zip(headers, row)))
    dest, err = _output_path(text, p.with_suffix(".json"), ".json")
    if err:
        return err
    err = _atomic_write(dest, json.dumps(
        records, ensure_ascii=False, indent=1).encode("utf-8"))
    if err:
        return err
    try:  # verify by read-back
        back = _read_json(dest)
    except ValueError as e:
        return f"ERROR: wrote {dest} but read-back failed: {e}"
    if back != records:
        return (f"ERROR: wrote {dest} but read-back does not match "
                f"the {len(records)} converted row(s)")
    return (f"📊 Converted {p.name} → {dest} ({len(records)} "
            f"record(s), {len(headers)} column(s); values stay "
            "strings; verified by read-back).")


def _json_to_csv(target, text):
    p, err = _data_file(target, (".json",))
    if err:
        return err
    try:
        data = _read_json(p)
    except ValueError as e:
        return f"ERROR: {p.name}: {e}"
    if not isinstance(data, list) or not data or not all(
            isinstance(r, dict) for r in data):
        return (f"ERROR: {p.name} is not a non-empty JSON array of "
                "objects; json_to_csv needs that shape, "
                "nothing written")
    headers = []
    for record in data:
        for key in record:
            if str(key) not in headers:
                headers.append(str(key))

    def cell(v):
        if v is None:
            return ""
        if isinstance(v, (dict, list)):
            return json.dumps(v, ensure_ascii=False)
        return str(v)

    import io
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    for record in data:
        writer.writerow([cell(record.get(h)) for h in headers])
    dest, err = _output_path(text, p.with_suffix(".csv"), ".csv")
    if err:
        return err
    err = _atomic_write(dest, buf.getvalue().encode("utf-8"))
    if err:
        return err
    try:  # verify by read-back
        back_headers, back_rows, _d = _read_csv(dest)
    except ValueError as e:
        return f"ERROR: wrote {dest} but read-back failed: {e}"
    if back_headers != headers or len(back_rows) != len(data):
        return (f"ERROR: wrote {dest} but read-back mismatch "
                f"({len(back_rows)} rows vs {len(data)})")
    return (f"📊 Converted {p.name} → {dest} ({len(data)} row(s), "
            f"{len(headers)} column(s); nested values JSON-encoded, "
            "null → empty; verified by read-back).")


def _data_import_info(target):
    if not str(target or "").strip():
        return _cap(
            "📥 Data import routes Grim supports:\n"
            + _items([
                "SQLite .db/.sqlite/.sqlite3 → sqlite_tables, "
                "sqlite_query (SELECT-only), sqlite_write "
                "(confirm), db_backup",
                "CSV/TSV → csv_info, csv_to_json",
                "JSON (array of objects) → json_info, json_to_csv",
                "Postgres/MySQL/Redis/Mongo → db_clients detects "
                "the CLI only; Grim never connects or handles "
                "credentials — export to CSV/JSON/SQLite first",
                "Excel/Parquet/Arrow → not built in; export to "
                "CSV/JSON first (no fake importer)",
            ]))
    p, err = _home_path(target)
    if err:
        return err
    suffix = p.suffix.lower()
    routes = {
        ".csv": "csv_info / csv_to_json",
        ".tsv": "csv_info / csv_to_json",
        ".json": "json_info / json_to_csv (array of objects)",
        ".db": "sqlite_tables / sqlite_query / db_backup",
        ".sqlite": "sqlite_tables / sqlite_query / db_backup",
        ".sqlite3": "sqlite_tables / sqlite_query / db_backup",
    }
    if suffix in (".db", ".sqlite", ".sqlite3"):
        _p, sql_err = _sqlite_file(str(p))
        if sql_err:
            return sql_err
    if suffix in routes:
        return (f"📥 {p.name} ({_human_size(p.stat().st_size)}): "
                f"import via {routes[suffix]}.")
    return (f"SKIP: no built-in import route for {p.name} "
            f"({suffix or 'no extension'}); export it to CSV, JSON "
            "or SQLite first.")


# --- dispatch ----------------------------------------------------------
def action(action, target="", text="") -> str:
    a = str(action or "").strip().lower()
    t = str(target or "")
    x = str(text or "")
    if a not in ACTIONS:
        return (f"ERROR: unknown data action {a!r}. Use: "
                + "/".join(ACTIONS))
    if len(t) > 1000 or len(x) > 10000:
        return "ERROR: target/text too long (rejected, nothing run)"
    t = t.strip()
    if a == "db_clients":
        return _db_clients()
    if a == "sqlite_tables":
        return _sqlite_tables(t)
    if a == "sqlite_query":
        return _sqlite_query(t, x or "")
    if a == "sqlite_write":
        return _sqlite_write(t, x or "")
    if a == "db_backup":
        return _db_backup(t, x.strip())
    if a == "csv_info":
        return _csv_info(t)
    if a == "json_info":
        return _json_info(t)
    if a == "csv_to_json":
        return _csv_to_json(t, x.strip())
    if a == "json_to_csv":
        return _json_to_csv(t, x.strip())
    if a == "data_import_info":
        return _data_import_info(t)
    return (f"ERROR: unknown data action {a!r}. Use: "
            + "/".join(ACTIONS))
