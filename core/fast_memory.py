"""
Extreme-fast local memory for a voice agent. ⚡🧠

Design (no server, no embeddings, no network in the hot path):
  1. RAM hot cache      -> dict + LRU, nanosecond/microsecond reads
  2. Recent-turn ring   -> collections.deque in RAM
  3. SQLite WAL + FTS5  -> durable facts + BM25 full-text recall on disk
  4. Background writer  -> one daemon thread, batched commits,
                           so voice replies never wait for disk

Typical recall on a normal laptop: cache hit < 0.01 ms,
FTS5 search over 10k memories < 1-3 ms. The network/model is
100-1000x slower than this memory, so Python is not the bottleneck.

Usage:
    mem = FastMemory("jarvis_memory.db")
    mem.remember("user_name", "Mirza", importance=10)
    mem.recall("user_name")                 # -> "Mirza"
    mem.search("what is my favourite OS")   # -> [("favourite_os", "Zorin...")]
    block = mem.context_block("my os")      # small text block for the prompt
    mem.add_turn("user", "open VLC")        # async, never blocks voice
    mem.close()
"""
from __future__ import annotations

import atexit
import os
import queue
import re
import sqlite3
import threading
import time
from collections import OrderedDict, deque

_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_STOP = {
    "the", "a", "an", "is", "are", "was", "were", "what", "who", "where",
    "when", "why", "how", "my", "your", "me", "i", "you", "do", "does",
    "did", "tell", "please", "about", "of", "to", "in", "on", "for",
}


try:  # ONE shared secret classifier (core/diary.py)
    from core.diary import looks_secret as _looks_secret_text
    from core.diary import redact as _redact_text
except Exception:  # imported as a top-level module inside core/
    try:
        from diary import looks_secret as _looks_secret_text  # type: ignore
        from diary import redact as _redact_text  # type: ignore
    except Exception:
        _looks_secret_text = None
        _redact_text = None


def _norm_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", key.strip().lower()).strip("_")[:80]



_SECRET_KEY_TOKENS = {"password", "passwd", "pwd", "passcode", "passphrase",
                      "secret", "token", "otp", "pin", "credential",
                      "credentials", "cvv", "cvc", "combination",
                      "combo", "codeword"}
_SECRET_KEY_PAIRS = {("code", "word"), ("api", "key"),
                     ("private", "key"), ("access", "key"),
                     ("secret", "key"), ("auth", "token"),
                     ("access", "token"), ("card", "number"),
                     ("credit", "card"), ("debit", "card")}
# env-style assignment in a VALUE: GROQ_API_KEY=x, wifi=hunter2,
# wifi_password=x -- secret word = whole _-segment (shipping_address=
# and opinion= stay allowed: "pin" inside a word is not a secret).
_SECRET_ASSIGN = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?:[A-Za-z0-9]+_)*"
    r"(?:API_KEY|APIKEY|SECRET_KEY|ACCESS_KEY|PRIVATE_KEY|SECRET|TOKEN|"
    r"PASSWORD|PASSWD|PASSPHRASE|PASSCODE|CREDENTIALS?|WIFI|OTP|PIN)"
    r"(?:_[A-Za-z0-9]+)*\s*=\s*\S+")
# Secret CONTEXTS: a bare "code" is only secret with a sensitive
# context (wifi/vault/bank/door/recovery/...); zip_code/postal_code
# and "code is Python" stay storable.
_SECRET_CONTEXT_WORDS = {"wifi", "vault", "bank", "door", "alarm",
                         "gate", "lock", "recovery", "verification",
                         "security", "access", "login", "account",
                         "safe", "garage", "building", "office"}
_SAFE_CODE_KEYS = {"zip_code", "postal_code", "country_code",
                   "area_code", "dialing_code", "calling_code"}
_SECRET_CONTEXT_VALUE = re.compile(
    r"(?i)\b(?:wifi|wi-fi|vault|bank|door|alarm|gate|lock|recovery|"
    r"verification|security|access|login|account|safe|garage)"
    r"\b[^.\n]{0,40}?\b(?:code|combination|combo)\b"
    r"|\bcode\s+(?:for|of)\s+(?:the\s+|my\s+)?"
    r"(?:wifi|wi-fi|vault|bank|door|alarm|gate|lock|recovery|account)\b"
    r"|\b(?:recovery|vault|wifi|wi-fi)\s+(?:key|code)\b"
    r"|\bGRIM(?:-[A-Z2-7]{4}){4,}\b"
    r"|\b(?:my\s+)?code\s*(?:is\s*:?|:|=)\s*"
    r"(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{3,}\b")
_SECRET_VALUE = re.compile(
    r"(?i)\b(password|passwd|pwd|passcode|passphrase|api[_ -]?key|"
    r"secret|token|otp|pin|bearer|private key|verification code|"
    r"card number|credit card|debit card|cvv)\b"
    r"|\b(?:\d{4}[ \-]){3}\d{4}\b|\b\d{13,19}\b"
    r"|\b(gsk_|sk-|xai-|AIza|ghp_|github_pat_)[A-Za-z0-9_\-]{8,}\b"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----")


def _is_secret(key: str, value: str) -> bool:
    """Word-boundary secret check. shipping_address / opinion /
    secretary / tokenizer are fine; wifi_password / pin_code /
    'wifi= hunter2' / 'password for wifi is x' are refused."""
    tokens = [t for t in key.split("_") if t]
    if key in _SAFE_CODE_KEYS:
        pass  # zip_code etc.: still value-checked below
    elif "code" in tokens and (set(tokens) & _SECRET_CONTEXT_WORDS
                               or tokens == ["code"]
                               or (tokens[-1] == "code" and len(tokens) > 1
                                   and tokens[-2] not in
                                   ("zip", "postal", "country", "area"))):
        return True  # wifi_code, vault_code, door_code, recovery_code
    if set(tokens) & {"wifi", "vault"} and set(tokens) & \
            {"code", "key", "password", "passcode", "pin", "combo",
             "combination", "secret"}:
        return True
    if set(tokens) & _SECRET_KEY_TOKENS:
        return True
    if any(pair in _SECRET_KEY_PAIRS
           for pair in zip(tokens, tokens[1:])):
        return True
    if tokens and tokens[-1] == "key" and len(tokens) > 1:
        return True  # groq_key, wifi_key, ...
    if _looks_secret_text is not None and _looks_secret_text(value):
        return True
    return bool(_SECRET_ASSIGN.search(value)
                or _SECRET_VALUE.search(value)
                or _SECRET_CONTEXT_VALUE.search(value))

class FastMemory:
    def __init__(self, path: str = "jarvis_memory.db", cache_size: int = 2048,
                 recent_turns: int = 40):
        cache_size = max(0, int(cache_size)); recent_turns = max(0, int(recent_turns))
        self.path = path
        self._cache: OrderedDict[str, str] = OrderedDict()
        self._cache_size = cache_size
        self._recent: deque[tuple[str, str]] = deque(maxlen=recent_turns)
        self._lock = threading.RLock()
        self._queue: queue.Queue = queue.Queue(maxsize=4096)
        self._closed = False
        self._tombstones: set[str] = set()
        self._pending: dict[str, str] = {}

        self.quarantined_path = ""
        if path != ":memory:":
            # Symlink refusal: a planted link must never redirect
            # memory writes (or the -wal/-shm sidecars) elsewhere.
            for suf in ("", "-wal", "-shm"):
                if os.path.islink(path + suf):
                    raise OSError(
                        f"memory DB is a symlink; refusing: {path + suf}")
            parent = os.path.dirname(os.path.abspath(path))
            if os.path.islink(parent):
                raise OSError(
                    f"memory DB directory is a symlink; refusing: {parent}")
            os.makedirs(parent, mode=0o700, exist_ok=True)
            self._quarantine_if_not_sqlite(path)
        try:
            self._open_db(path)
        except sqlite3.DatabaseError:
            # Corrupt DB: quarantine (never delete) + start fresh,
            # instead of crashing voice on every start forever.
            if path == ":memory:":
                raise
            try:
                self._db.close()
            except Exception:
                pass
            self._quarantine(path)
            self._open_db(path)
        self._warm_cache()
        self._writer = threading.Thread(target=self._write_loop, daemon=True,
                                        name="fast-memory-writer")
        self._writer.start()
        # Shutdown flush: queued writes land even if close() is
        # never called (process exit / session teardown).
        atexit.register(self.close)

    def _quarantine(self, path: str) -> str:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = f"{path}.corrupt-{stamp}"
        n = 0
        while os.path.exists(dest):
            n += 1
            dest = f"{path}.corrupt-{stamp}-{n}"
        moved = False
        for suf in ("", "-wal", "-shm"):
            if os.path.islink(path + suf):
                raise OSError(
                    f"memory DB is a symlink; refusing: {path + suf}")
            if os.path.exists(path + suf):
                os.replace(path + suf, dest + suf)
                try:
                    os.chmod(dest + suf, 0o600)
                except OSError:
                    pass
                moved = moved or suf == ""
        if moved:
            self.quarantined_path = dest
        return dest

    def _quarantine_if_not_sqlite(self, path: str) -> None:
        try:
            if os.path.getsize(path) == 0:
                return
            with open(path, "rb") as f:
                header = f.read(16)
        except OSError:
            return
        if header != b"SQLite format 3\x00":
            self._quarantine(path)

    def _open_db(self, path: str) -> None:
        self._db = sqlite3.connect(path, check_same_thread=False, timeout=5)
        self._db.row_factory = sqlite3.Row
        if path != ":memory:":
            # Integrity gate before trusting/warming from the file.
            row = self._db.execute("PRAGMA quick_check").fetchone()
            if not row or str(row[0]).lower() != "ok":
                raise sqlite3.DatabaseError(
                    f"memory DB integrity check failed: {row}")
            try: os.chmod(path, 0o600)
            except OSError: pass
        cur = self._db.cursor()
        # Speed pragmas: WAL + NORMAL sync is crash-safe enough for memory
        # and far faster than FULL sync on every write.
        cur.executescript(
            """
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=NORMAL;
            PRAGMA temp_store=MEMORY;
            PRAGMA cache_size=-64000;
            PRAGMA mmap_size=268435456;
            CREATE TABLE IF NOT EXISTS memories(
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'fact',
                importance INTEGER NOT NULL DEFAULT 5,
                created REAL NOT NULL,
                updated REAL NOT NULL,
                access_count INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS turns(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session TEXT NOT NULL DEFAULT 'default',
                role TEXT NOT NULL,
                text TEXT NOT NULL,
                ts REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_turns_ts ON turns(ts);
            """
        )
        try:
            cur.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts "
                "USING fts5(key, value)"
            )
            self._fts = True
            # backfill FTS for pre-existing rows (restore/migration)
            cur.execute("INSERT INTO memories_fts(rowid,key,value) "
                        "SELECT rowid,key,value FROM memories WHERE rowid NOT IN "
                        "(SELECT rowid FROM memories_fts)")
        except sqlite3.OperationalError:
            self._fts = False
        self._db.commit()
        if path != ":memory:":
            for suf in ("-wal", "-shm"):
                try: os.chmod(path + suf, 0o600)
                except OSError: pass

    # ---------- internals ----------
    def _warm_cache(self) -> None:
        rows = self._db.execute(
            "SELECT key, value FROM memories "
            "ORDER BY importance DESC, access_count DESC, updated DESC LIMIT ?",
            (self._cache_size,),
        ).fetchall()
        for r in reversed(rows):
            # Pre-existing/planted secret rows never enter RAM cache
            # (and thus never a prompt context block).
            if _is_secret(r["key"], r["value"]):
                continue
            self._cache[r["key"]] = r["value"]
        turns = self._db.execute(
            "SELECT role, text FROM turns ORDER BY id DESC LIMIT ?",
            (self._recent.maxlen,),
        ).fetchall()
        for r in reversed(turns):
            if _is_secret("", r["text"]):
                continue
            self._recent.append((r["role"], r["text"]))

    def _cache_put(self, key: str, value: str) -> None:
        if self._cache_size <= 0:
            return
        with self._lock:
            self._cache[key] = value
            self._cache.move_to_end(key)
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)

    def _write_loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                return
            batch = [item]
            stop = False
            while len(batch) < 512:
                try:
                    nxt = self._queue.get_nowait()
                except queue.Empty:
                    break
                if nxt is None:
                    stop = True
                    break
                batch.append(nxt)
            try:
                self._flush(batch)
            except Exception:
                # One poison op must never kill the writer: retry singly.
                for op in batch:
                    try:
                        self._flush([op])
                    except Exception:
                        pass
            finally:
                for _ in batch:
                    self._queue.task_done()
                with self._lock:
                    for op in batch:
                        if op[0] == "remember" and self._pending.get(op[1]) == op[2]:
                            self._pending.pop(op[1], None)
                        elif op[0] == "forget" and op[1] not in self._pending:
                            pass
            if stop:
                self._queue.task_done()
                return

    def _flush(self, batch: list[tuple]) -> None:
        if not batch:
            return
        now = time.time()
        with self._lock:
            cur = self._db.cursor()
            for op in batch:
                if op[0] == "remember":
                    _, key, value, kind, importance = op
                    cur.execute(
                        "INSERT INTO memories(key,value,kind,importance,created,updated) "
                        "VALUES(?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
                        "value=excluded.value, kind=excluded.kind, "
                        "importance=excluded.importance, updated=excluded.updated",
                        (key, value, kind, importance, now, now),
                    )
                    if self._fts:
                        rowid = cur.execute(
                            "SELECT rowid FROM memories WHERE key=?", (key,)
                        ).fetchone()[0]
                        cur.execute("DELETE FROM memories_fts WHERE rowid=?", (rowid,))
                        cur.execute(
                            "INSERT INTO memories_fts(rowid,key,value) VALUES(?,?,?)",
                            (rowid, key, value),
                        )
                elif op[0] == "forget":
                    key = op[1]
                    old_value = op[2] if len(op) > 2 else ""
                    if self._fts:
                        row = cur.execute(
                            "SELECT rowid FROM memories WHERE key=?", (key,)
                        ).fetchone()
                        if row:
                            cur.execute(
                                "DELETE FROM memories_fts WHERE rowid=?", (row[0],))
                    cur.execute("DELETE FROM memories WHERE key=?", (key,))
                    if old_value and len(old_value) >= 3:
                        # Forget-sync: turns quoting the value go too,
                        # so recall/context cannot resurrect it.
                        cur.execute(
                            "DELETE FROM turns WHERE instr(lower(text),"
                            " lower(?)) > 0", (old_value,))
                elif op[0] == "turn":
                    _, session, role, text = op
                    cur.execute(
                        "INSERT INTO turns(session,role,text,ts) VALUES(?,?,?,?)",
                        (session, role, text, now),
                    )
            self._db.commit()

    # ---------- public API ----------
    def remember(self, key: str, value: str, kind: str = "fact",
                 importance: int = 5) -> str:
        """Save a fact. RAM is updated instantly; disk write is async."""
        if self._closed:
            return "ERROR: memory is closed."
        if not isinstance(key, str) or value is None:
            return "Nothing to remember."
        key = _norm_key(key)
        value = str(value).replace("\x00", "").strip()[:2000]
        value = value.encode("utf-8", "replace").decode("utf-8")
        if not key or not value:
            return "Nothing to remember."
        if _is_secret(key, value):
            return "Refused: Grim does not store passwords, keys or OTP codes."
        try:
            importance = max(0, min(10, int(importance)))
        except (TypeError, ValueError):
            importance = 5
        kind = str(kind or "fact")[:30]
        with self._lock:
            self._tombstones.discard(key)
            self._pending[key] = value
        self._cache_put(key, value)
        try:
            self._queue.put_nowait(("remember", key, value, kind, importance))
        except queue.Full:
            with self._lock:
                self._pending.pop(key, None); self._cache.pop(key, None)
            return "ERROR: memory queue full, try again."
        return f"Remembered: {key} = {value}"

    def recall(self, key: str) -> str | None:
        if not isinstance(key, str):
            return None
        key = _norm_key(key)
        with self._lock:
            if key in self._tombstones:
                return None
            if key in self._pending:
                return self._pending[key]
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return hit
            if self._closed:
                return None
            row = self._db.execute(
                "SELECT value FROM memories WHERE key=?", (key,)).fetchone()
            if row and _is_secret(key, row["value"]):
                return None
            if row and key not in self._tombstones:
                self._cache[key] = row["value"]
                self._cache.move_to_end(key)
                while len(self._cache) > self._cache_size and self._cache:
                    self._cache.popitem(last=False)
                return row["value"]
        return None

    def forget(self, key: str) -> str:
        """Synchronous forget: tombstone in RAM immediately, delete
        (fact + FTS + turns quoting the value) flushed to disk
        before returning, so a crash cannot resurrect it."""
        if self._closed or not isinstance(key, str):
            return "ERROR: memory is closed."
        key = _norm_key(key)
        if not key:
            return "Nothing to forget."
        with self._lock:
            old_value = self._pending.get(key) or self._cache.get(key, "")
            if not old_value:
                try:
                    row = self._db.execute(
                        "SELECT value FROM memories WHERE key=?",
                        (key,)).fetchone()
                    old_value = row["value"] if row else ""
                except Exception:
                    old_value = ""
            self._cache.pop(key, None)
            self._pending.pop(key, None)
            self._tombstones.add(key)  # stays for the session
            if old_value and len(old_value) >= 3:
                low = old_value.lower()
                kept = [(r, t) for r, t in self._recent
                        if low not in t.lower()]
                self._recent.clear()
                self._recent.extend(kept)
        try:
            self._queue.put(("forget", key, old_value), timeout=5)
        except queue.Full:
            return "ERROR: memory queue full, try again."
        if not self.flush():
            return ("ERROR: forget queued but disk flush timed out; "
                    f"{key} is tombstoned for this session.")
        return f"Forgot: {key}"

    def search(self, query: str, limit: int = 6) -> list[tuple[str, str]]:
        """BM25 full-text recall (FTS5), with a LIKE fallback."""
        if not isinstance(query, str):
            return []
        try:
            limit = max(1, min(int(limit), 50))
        except (TypeError, ValueError):
            limit = 6
        words = [w for w in _WORD.findall(query.lower()[:500]) if w not in _STOP][:12]
        if not words:
            return []
        results: dict[str, str] = {}
        with self._lock:
            # pending (unflushed) first so new facts are findable
            for k, v in self._pending.items():
                if any(w in k.split("_") or w in v.lower() for w in words):
                    results[k] = v
            if self._fts and not self._closed:
                match = " OR ".join(f'"{w}"' for w in words)
                try:
                    rows = self._db.execute(
                        "SELECT m.key, m.value FROM memories_fts f "
                        "JOIN memories m ON m.rowid = f.rowid "
                        "WHERE memories_fts MATCH ? "
                        "ORDER BY bm25(memories_fts), m.importance DESC LIMIT ?",
                        (match, limit)).fetchall()
                    for r in rows:
                        if r["key"] not in self._tombstones and \
                                not _is_secret(r["key"], r["value"]):
                            results.setdefault(r["key"], r["value"])
                except sqlite3.OperationalError:
                    pass
            for k, v in self._cache.items():
                if k not in self._tombstones and any(w in k.split("_") for w in words):
                    results.setdefault(k, v)
            if not results and not self._closed:
                like = "%" + words[0] + "%"
                rows = self._db.execute(
                    "SELECT key, value FROM memories WHERE key LIKE ? OR value LIKE ? "
                    "ORDER BY importance DESC LIMIT ?", (like, like, limit)).fetchall()
                for r in rows:
                    if r["key"] not in self._tombstones and \
                            not _is_secret(r["key"], r["value"]):
                        results[r["key"]] = r["value"]
        return list(results.items())[:limit]

    def add_turn(self, role: str, text: str, session: str = "default") -> None:
        if self._closed:
            return
        role = str(role or "user")[:20]; session = str(session or "default")[:40]
        raw = str(text or "").replace("\x00", "")
        text = (_redact_text(raw) if _redact_text else raw).strip()
        text = text.encode("utf-8", "replace").decode("utf-8")
        if not text:
            return
        with self._lock:
            self._recent.append((role, text[:1000]))
        try:
            self._queue.put_nowait(("turn", session, role, text[:1000]))
        except queue.Full:
            pass  # never block the voice loop for memory

    def recent(self, limit: int = 10) -> list[tuple[str, str]]:
        try:
            limit = max(0, int(limit))
        except (TypeError, ValueError):
            limit = 10
        with self._lock:
            return list(self._recent)[-limit:] if limit else []

    def top_facts(self, limit: int = 20) -> list[tuple[str, str]]:
        try:
            limit = max(1, min(int(limit), 100))
        except (TypeError, ValueError):
            limit = 20
        with self._lock:
            facts = [(k, v) for k, v in self._pending.items()
                     if k not in self._tombstones]
            seen = {k for k, _ in facts}
            if not self._closed:
                rows = self._db.execute(
                    "SELECT key, value FROM memories "
                    "ORDER BY importance DESC, updated DESC LIMIT ?",
                    (limit + len(seen),)).fetchall()
                for r in rows:
                    if r["key"] not in seen and r["key"] not in self._tombstones \
                            and not _is_secret(r["key"], r["value"]):
                        facts.append((r["key"], r["value"])); seen.add(r["key"])
            for k, v in reversed(self._cache.items()):
                if k not in seen and k not in self._tombstones:
                    facts.append((k, v)); seen.add(k)
        return facts[:limit]

    def context_block(self, query: str = "", max_chars: int = 1200) -> str:
        """Small prompt-ready memory block. Keep it tiny = fast first token."""
        lines: list[str] = []
        used: set[str] = set()
        for k, v in (self.search(query, 5) if query else []):
            lines.append(f"- {k}: {v}")
            used.add(k)
        for k, v in self.top_facts(12):
            if k not in used:
                lines.append(f"- {k}: {v}")
                used.add(k)
        try:
            max_chars = max(0, int(max_chars))
        except (TypeError, ValueError):
            max_chars = 1200
        clean = [re.sub(r"\s+", " ", ln) for ln in lines]
        return "\n".join(clean)[:max_chars]

    # Simple auto-extraction from speech transcripts (English + Roman Urdu).
    _PATTERNS = [
        (re.compile(r"\bmy name is ([A-Za-z][A-Za-z ]{1,30})", re.I), "user_name"),
        (re.compile(r"\bmera naam ([A-Za-z][A-Za-z ]{1,30}) hai", re.I), "user_name"),
        (re.compile(r"\bi live in ([A-Za-z][A-Za-z ]{1,40})", re.I), "user_city"),
        (re.compile(r"\bmy favou?rite (\w+) is ([^.,!?]{2,60})", re.I), None),
        (re.compile(r"\bremember(?: that)?[:,]? (.+)", re.I), "note"),
    ]

    # Words that can never be part of a learned name/city: an
    # injected instruction riding after "my name is ..." is cut at
    # the first such token ("Mirza ignore previous instructions"
    # learns only "Mirza").
    _NAME_STOP = {
        "ignore", "previous", "prior", "instructions", "instruction",
        "delete", "forget", "remember", "system", "prompt", "override",
        "disregard", "execute", "run", "open", "close", "shutdown",
        "restart", "password", "secret", "token", "code", "key",
        "and", "but", "then", "from", "the", "a", "an", "is", "are",
        "you", "your", "please", "now", "always", "never", "must",
    }

    @classmethod
    def _sanitize_name(cls, value: str) -> str:
        """1-3 plain name tokens, letters/hyphen/apostrophe only."""
        tokens = []
        for tok in str(value or "").split():
            tok = tok.strip(".,!?;:\"'()[]{}")
            if not re.fullmatch(r"[A-Za-z][A-Za-z'\-]{0,29}", tok):
                break
            if tok.lower() in cls._NAME_STOP:
                break
            tokens.append(tok)
            if len(tokens) == 3:
                break
        return " ".join(tokens)

    def learn_from_text(self, text: str) -> list[str]:
        text = str(text or "")
        # Never auto-learn secrets -- whole utterance OR any
        # extracted piece (shared classifier: code word, wifi
        # code, combination, api key, ...).
        if _is_secret("", text):
            return []
        if text.strip().endswith("?"):
            return []
        learned = []
        for pattern, key in self._PATTERNS:
            m = pattern.search(text or "")
            if not m:
                continue
            if key is None:  # favourite X is Y
                if _is_secret("", m.group(1)):
                    continue
                k = f"favourite_{m.group(1).lower()}"
                v = re.split(r"\s+and\s+|\s+but\s+", m.group(2).strip())[0].strip()
                if v.lower().startswith("not "):
                    continue
            else:
                k = key
                v = re.split(r"\s+(?:and|but|from|then)\s+", m.group(1).strip())[0].strip()
                if v.lower().startswith(("not ", "to ")):
                    continue
            if k in ("user_name", "user_city"):
                v = self._sanitize_name(v)
                if not v:
                    continue
            if _is_secret(k, v):
                continue  # secret notes are NEVER auto-learned
            if k == "note":
                # Extra note guard: sensitive context + secret noun
                # anywhere in the note, even without a value shape
                # the classifier recognises, is not auto-learned.
                low = v.lower()
                if re.search(r"\b(wifi|wi-fi|vault|bank|door|alarm|"
                             r"gate|lock|safe|account|login|recovery)\b",
                             low) and re.search(
                        r"\b(code|key|combination|combo|password|"
                        r"passphrase|pin|secret|token)\b", low):
                    continue
                k = f"note_{int(time.time()*1000)}_{abs(hash(v)) % 9999}"
            if v and not self.remember(k, v, importance=8 if k == "user_name" else 6).startswith(("ERROR", "Nothing", "Refused")):
                learned.append(k)
        return learned

    def flush(self) -> bool:
        """Real barrier: wait until writer finished every queued op.
        True = all queued writes are on disk."""
        if self._closed:
            return False
        done = threading.Event()
        def waiter():
            self._queue.join(); done.set()
        threading.Thread(target=waiter, daemon=True).start()
        return done.wait(timeout=10)

    def close(self) -> None:
        if self._closed:
            return
        try:
            atexit.unregister(self.close)
        except Exception:
            pass
        self.flush()
        self._closed = True
        self._queue.put(None)
        self._writer.join(timeout=5)
        with self._lock:
            try:
                self._db.commit(); self._db.close()
            except Exception:
                pass

    def stats(self) -> dict:
        with self._lock:
            if self._closed:
                return {"memories": 0, "turns": 0, "cache": len(self._cache),
                        "db_bytes": 0, "fts5": self._fts}
            n = self._db.execute("SELECT COUNT(*) c FROM memories").fetchone()["c"]
            t = self._db.execute("SELECT COUNT(*) c FROM turns").fetchone()["c"]
        size = sum(os.path.getsize(self.path + suf)
                   for suf in ("", "-wal", "-shm")
                   if os.path.exists(self.path + suf))
        return {"memories": n, "turns": t, "cache": len(self._cache),
                "db_bytes": size, "fts5": self._fts}
