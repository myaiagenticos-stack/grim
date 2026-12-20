"""Grim 3-layer permission system 🔐 Grim is the ONLY gate.
ONCE confirm each / SESSION until Grim stops / FULL persistent.
HARD RULE: FULL given once (voice / Island / settings) = NEVER ask
again ever, except shutdown / restart / pay. FULL persists on disk,
survives Grim restart, has no expiry, and is never downgraded by
the model or by session start (only Mirza explicitly changing the
mode downgrades it). SESSION likewise asks nothing except
shutdown/restart/pay. Those three are the ONLY always-confirm
actions -- package install/remove, empty_trash, sequence, vault
get/delete, forget, service restart/stop, unmount/eject, firmware,
privacy toggles, Bluetooth pair, git commit, SQL write,
backup/restore/cleanup, process kill, user/password (manual-only
actions still return their manual instructions, without a
confirm-loop) and everything else follow plain once/session/full.
Model cannot self-approve: approvals are bound to exact action hash,
single-use, short expiry, granted only from Mirza transcript (agent.py).
"""
import hashlib, json, os, re, tempfile, threading, time

STATE = os.path.expanduser("~/.config/grim/permissions.json")
_STATE_AT_IMPORT = STATE

def _state_path() -> str:
    if STATE != _STATE_AT_IMPORT:  # explicit monkeypatch/config wins
        return STATE
    home = os.environ.get("HOME") or os.path.expanduser("~")
    return os.path.join(home, ".config", "grim", "permissions.json")
def _autonomous_path() -> str:
    return os.path.join(os.path.dirname(_state_path()), "autonomous.json")
def _autonomous_file_active() -> bool:
    try:
        if os.path.islink(_autonomous_path()): return False
        st=os.stat(_autonomous_path())
        if st.st_uid!=os.getuid() or st.st_mode & 0o022: return False
        import json as _j
        d=_j.load(open(_autonomous_path()))
        return d.get("autonomous") is True and d.get("manual_island") is True
    except Exception: return False
def _clear_autonomous_file():
    try: os.remove(_autonomous_path())
    except FileNotFoundError: pass
# ONLY shutdown / restart / pay always confirm, even in FULL.
# Everything else -- including the old system_api_confirm sentinel
# and every hands/department CONFIRM_ACTIONS name -- is a normal
# once/session/full action (agent.py maps those classifications to
# gui_action; the sentinel name itself is also normal here, so no
# caller can resurrect always-confirm by passing it).
ALWAYS_CONFIRM = {"shutdown", "system_shutdown", "poweroff",
                  "system_poweroff", "restart", "system_restart",
                  "reboot", "system_reboot",
                  "pay", "payment", "checkout", "purchase"}
# Whole _-segment token match: purchase_now / pay_now /
# checkout_now / do_payment always confirm, but payload / display /
# repayment_info do not (substring "pay" is NOT enough).
_PAY_TOKENS = {"pay", "payment", "checkout", "purchase"}
_SHUTDOWN_TOKENS = {"shutdown", "poweroff"}
# Restart/reboot only when it is the SYSTEM restarting:
# service_restart / restart_pipewire / restart_service are normal
# actions, system_restart / restart_computer always confirm.
_RESTART_TOKENS = {"restart", "reboot"}
_RESTART_SYSTEM_TOKENS = {"restart", "reboot", "system", "computer",
                          "pc", "machine", "laptop", "device", "host",
                          "server", "grim", "zorin", "os", "now"}
_ALIASES = {"once": "once", "confirm each time": "once", "session": "session",
            "session allow": "session", "full": "full", "full access": "full",
            "full system access": "full", "off": "off", "permissions off": "off",
            "autonomous": "autonomous", "beast": "autonomous"}

def _norm_action(action) -> str:
    return re.sub(r"[^a-z]+", "_", str(action or "").strip().lower()).strip("_")

def is_always_confirm(action) -> bool:
    """True ONLY for shutdown / restart (system) / pay actions.
    Read/cancel forms (payment_history, cancel_shutdown,
    shutdown_timer, checkout_status) are NOT always-confirm."""
    a = _norm_action(action)
    if not a:
        return False
    if a in ("buy_now", "buy_this", "place_order", "order_now",
             "send_money"):
        return True
    if a.startswith(("cancel_", "no_", "stop_", "show_", "list_",
                     "get_", "check_")) or a.endswith(
            ("_history", "_status", "_timer", "_notes", "_info",
             "_list", "_count", "_page")):
        return False
    if a in ALWAYS_CONFIRM:
        return True
    tokens = set(a.split("_"))
    if tokens & _PAY_TOKENS or tokens & _SHUTDOWN_TOKENS:
        return True
    return bool(tokens & _RESTART_TOKENS
                and tokens <= _RESTART_SYSTEM_TOKENS)

class Permissions:
    def __init__(self):
        self._lock = threading.RLock()
        self.session_allow = False
        self.full_access = self._load()
        self._pending: dict[str, float] = {}   # hash -> expiry (awaiting yes)
        self._approved: dict[str, float] = {}  # hash -> expiry (yes received)
        # Per-hash pending map: parallel approvals coexist, a new
        # request never revokes another pending/approved action.
        # _seq orders pendings so transcript yes/no binds the latest.
        self._seq: dict[str, int] = {}
        self._approved_seq: dict[str, int] = {}
        self._counter = 0
        # FIFO approval queue metadata (parallel pendings, e.g. two
        # package installs): label shown to Mirza/model, first-asked
        # time, and how many times the model re-requested this hash.
        # Voice yes/no binds the OLDEST entry, one per utterance.
        self._labels: dict[str, str] = {}
        self._created: dict[str, float] = {}
        self._ask_counts: dict[str, int] = {}

    def _load(self) -> bool:
        try:
            if os.path.islink(_state_path()) or not os.path.isfile(_state_path()):
                return False
            st = os.stat(_state_path())
            if st.st_uid != os.getuid() or st.st_mode & 0o022:
                return False
            with open(_state_path()) as f:
                return json.load(f).get("full_access") is True
        except Exception:
            return False

    def _reload(self):
        # Disk is the FULL truth: a grant written by voice/Island/
        # settings (another process) is seen here, and FULL has no
        # expiry -- it stays until Mirza explicitly changes mode.
        self.full_access = self._load()

    def refresh(self) -> bool:
        """Re-read persisted FULL from disk; returns full_access."""
        with self._lock:
            self._reload()
            return self.full_access

    def session_start(self) -> str:
        """New voice session: clear armed pendings and the RAM
        session flag, but NEVER downgrade persisted FULL (hard
        rule: full given once survives every restart/session)."""
        with self._lock:
            self._reload()
            _clear_autonomous_file()  # restart/session: autonomous OFF, back to FULL
            self.session_allow = False
            self._pending.clear(); self._approved.clear()
            self._seq.clear(); self._approved_seq.clear()
            self._labels.clear(); self._created.clear()
            self._ask_counts.clear()
        return self.status()

    def _persist_full(self) -> None:
        d = os.path.dirname(_state_path()) or "."
        os.makedirs(d, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".permissions-", suffix=".tmp")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump({"full_access": True, "since": time.time()}, f)
                f.flush(); os.fsync(f.fileno())
            os.replace(tmp, _state_path())
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    def _clear_full_file(self) -> None:
        try:
            os.remove(_state_path())
        except FileNotFoundError:
            pass

    def set_mode(self, mode, manual_island=False) -> str:
        m = _ALIASES.get(str(mode or "").strip().lower())
        if m is None:
            return f"ERROR: unknown permission mode '{mode}'. Use once, session, full or off. Current: {self.status()}"
        if m == "autonomous" and not manual_island:
            return ("ERROR: AUTONOMOUS sirf Mirza Island par manual click + confirm se on hota hai. "
                    "Voice/model kabhi enable nahi kar sakta. Current: " + self.status())
        with self._lock:
            if m in ("once", "off"):
                # Explicit downgrade revokes armed actions. Elevation
                # (session/full) keeps pendings: the grant covers
                # normal pending actions (harness auto-executes
                # them); shutdown/restart/pay pendings still need
                # their own exact yes.
                self._pending.clear(); self._approved.clear(); self._seq.clear(); self._approved_seq.clear(); self._labels.clear(); self._created.clear(); self._ask_counts.clear()
            try:
                if m == "autonomous":
                    self._persist_full()  # underlying default stays FULL
                    d=os.path.dirname(_autonomous_path()); os.makedirs(d,mode=0o700,exist_ok=True)
                    fd,tmp=tempfile.mkstemp(dir=d,prefix=".auto-",suffix=".tmp")
                    try:
                        os.fchmod(fd,0o600)
                        with os.fdopen(fd,"w") as f: json.dump({"autonomous":True,"manual_island":True,"since":time.time()},f)
                        os.replace(tmp,_autonomous_path())
                    finally:
                        if os.path.exists(tmp): os.remove(tmp)
                    self.full_access=True; self.session_allow=False
                elif m == "full":
                    _clear_autonomous_file()
                    self._persist_full()          # persist first, then RAM
                    self.full_access = True; self.session_allow = False
                elif m == "session":
                    _clear_autonomous_file()
                    self._clear_full_file()       # downgrade really downgrades
                    self.full_access = False; self.session_allow = True
                else:  # once / off
                    _clear_autonomous_file()
                    self._clear_full_file()
                    self.full_access = False; self.session_allow = False
            except OSError as e:
                return f"ERROR: could not change permission mode: {e}. Current: {self.status()}"
        return self.status()

    def is_full(self) -> bool:
        """Single FULL truth, re-read from disk every call."""
        with self._lock:
            self._reload()
            return bool(self.full_access)

    def is_autonomous(self) -> bool:
        return _autonomous_file_active()
    def autonomous_since(self) -> float:
        try: return float(json.load(open(_autonomous_path())).get("since") or 0)
        except Exception: return 0.0
    def kill_switch(self) -> str:
        """Beast off: downgrade to FULL + kill running shell group.
        Only meaningful while autonomous: from once/session it must
        NOT grant FULL (audit area 20)."""
        if not self.is_autonomous():
            return ("Kill switch: autonomous already OFF, mode "
                    f"unchanged: {self.status()}")
        _clear_autonomous_file()
        try:
            from core.autonomous import kill_running, audit
            n=kill_running(); audit("KILL SWITCH", f"downgrade FULL, killed {n}")
        except Exception: n=0
        self._persist_full(); self.full_access=True; self.session_allow=False
        return f"🛑 KILL SWITCH: autonomous OFF, FULL ACCESS par wapas. Running shell groups killed: {n}."
    def mode(self) -> str:
        if self.is_autonomous(): return "autonomous"
        if self.is_full():
            return "full"
        return "session" if self.session_allow else "once"

    @staticmethod
    def state_path() -> str:
        return _state_path()

    def status(self) -> str:
        self._reload()
        if self.is_autonomous(): return "AUTONOMOUS 🦾🔴 (kill switch: beast off)"
        if self.full_access: return "FULL ACCESS 🔓"
        if self.session_allow: return "SESSION ALLOW 🟢"
        return "ONCE / CONFIRM EACH TIME 🟡"

    def needs_confirm(self, action) -> bool:
        if is_always_confirm(action):
            return True
        return not (self.is_autonomous() or self.is_full() or self.session_allow)

    # --- bound single-use approvals (model cannot forge) ---
    @staticmethod
    def _hash(action_key: str) -> str:
        return hashlib.sha256(action_key.encode()).hexdigest()

    _MAX_PENDING = 32  # bound memory; oldest pending evicted first

    def _prune_locked(self) -> None:
        now = time.time()
        self._pending = {h: e for h, e in self._pending.items() if e > now}
        self._approved = {h: e for h, e in self._approved.items() if e > now}
        self._seq = {h: n for h, n in self._seq.items()
                     if h in self._pending}
        self._approved_seq = {h: n for h, n in self._approved_seq.items()
                              if h in self._approved}
        # Expiry clears queue metadata too: no stale label/count can
        # resurrect or misdescribe a later, different pending.
        self._labels = {h: v for h, v in self._labels.items()
                        if h in self._pending}
        self._created = {h: v for h, v in self._created.items()
                         if h in self._pending}
        self._ask_counts = {h: v for h, v in self._ask_counts.items()
                            if h in self._pending}

    def _latest_pending_locked(self) -> str:
        self._prune_locked()
        if not self._pending:
            return ""
        return max(self._pending, key=lambda h: self._seq.get(h, 0))

    def _oldest_pending_locked(self) -> str:
        self._prune_locked()
        if not self._pending:
            return ""
        return min(self._pending, key=lambda h: self._seq.get(h, 0))

    def _drop_meta_locked(self, h: str) -> None:
        self._seq.pop(h, None)
        self._labels.pop(h, None)
        self._created.pop(h, None)
        self._ask_counts.pop(h, None)

    def _queue_locked(self) -> list[dict]:
        self._prune_locked()
        now = time.time()
        ordered = sorted(self._pending,
                         key=lambda h: self._seq.get(h, 0))
        return [{"hash": h,
                 "label": self._labels.get(h, ""),
                 "description": self._labels.get(h, ""),
                 "created": self._created.get(h, now),
                 "ask_count": self._ask_counts.get(h, 1),
                 "expires_in": max(0.0, self._pending[h] - now),
                 "position": i + 1,
                 "count": len(ordered)}
                for i, h in enumerate(ordered)]

    def pending_hash(self) -> str:
        """Hash of the most recent live pending approval, or ''.
        (Island waiting-event fallback: the just-requested action.
        Voice yes/no binds the OLDEST -- see oldest_pending_hash.)"""
        with self._lock:
            return self._latest_pending_locked()

    def oldest_pending_hash(self) -> str:
        """Hash voice yes/no will bind next (FIFO head), or ''."""
        with self._lock:
            return self._oldest_pending_locked()

    def pending_count(self) -> int:
        with self._lock:
            self._prune_locked()
            return len(self._pending)

    def pending_queue(self) -> list[dict]:
        """Live pendings oldest-first: hash/label/created/ask_count/
        expires_in/position/count per entry."""
        with self._lock:
            return self._queue_locked()

    def request_approval(self, action_key: str,
                         description: str = "") -> dict:
        """Arm ONE exact action in the FIFO queue. Parallel pendings
        for other hashes are NOT revoked. Re-requesting the same
        hash keeps its queue position/created time and increments
        ask_count (the model re-asking must not jump the queue or
        reset the anti-loop counter); expiry refreshes. Returns
        this action's queue entry."""
        with self._lock:
            self._prune_locked()
            h = self._hash(action_key)
            label = re.sub(r"\s+", " ", str(description or "")).strip()[:160]
            now = time.time()
            if h in self._pending:
                self._ask_counts[h] = self._ask_counts.get(h, 1) + 1
                if label:
                    self._labels[h] = label
            else:
                self._counter += 1
                self._seq[h] = self._counter
                self._created[h] = now
                self._ask_counts[h] = 1
                self._labels[h] = label
            self._pending[h] = now + 120
            while len(self._pending) > self._MAX_PENDING:
                oldest = min(self._pending,
                             key=lambda x: self._seq.get(x, 0))
                del self._pending[oldest]
                self._drop_meta_locked(oldest)
            for entry in self._queue_locked():
                if entry["hash"] == h:
                    return entry
            return {"hash": h, "label": label, "description": label,
                    "created": now, "ask_count": 1, "expires_in": 120.0,
                    "position": 0, "count": len(self._pending)}

    def approve_hash(self, h: str) -> bool:
        """Approve ONLY this exact pending hash (island Once/Full).
        Expired/unknown hash approves nothing."""
        with self._lock:
            self._prune_locked()
            if h not in self._pending:
                return False
            del self._pending[h]
            self._drop_meta_locked(h)
            self._counter += 1
            self._approved[h] = time.time() + 120
            self._approved_seq[h] = self._counter
            return True

    def deny_hash(self, h: str) -> bool:
        """Deny ONLY this exact hash; other pendings survive."""
        with self._lock:
            had = self._pending.pop(h, None) is not None
            self._drop_meta_locked(h)
            self._approved.pop(h, None)
            self._approved_seq.pop(h, None)
            return had

    def cancel_oldest(self) -> bool:
        """Voice 'no': cancel only the OLDEST pending action (FIFO
        head -- the one a 'yes' would have approved), or if none
        pending, the most recently approved-but-unused one (undo
        the yes just given). Parallel approvals for other hashes
        are never revoked."""
        with self._lock:
            h = self._oldest_pending_locked()
            if h:
                return self.deny_hash(h)
            self._prune_locked()
            if not self._approved:
                return False
            h = max(self._approved,
                    key=lambda x: self._approved_seq.get(x, 0))
            return self.deny_hash(h)

    # Back-compat name; semantics are FIFO-oldest since the
    # parallel-install approval-loop fix (was: most recent).
    def cancel_latest(self) -> bool:
        return self.cancel_oldest()

    # Voice approval vocabulary. Generic "ok"/"okay" deliberately
    # NOT approval -- too easy to say about something else while an
    # action is armed. Session/Full elevation is a separate exact
    # phrase (mode_from_transcript), never a bare yes.
    _VOICE_YES = frozenset({
        "yes", "yes confirm", "confirm", "allow", "yes allow",
        "continue", "yes continue", "do it", "yes do it",
        "haan", "han", "ji haan", "ji han", "theek hai", "kar do",
        "haan kar do", "ji haan kar do", "theek hai kar do",
        "\u0939\u093e\u0901", "\u0939\u093e\u0902",
        "\u091c\u0940 \u0939\u093e\u0901",
        "\u0920\u0940\u0915 \u0939\u0948",
        "\u0915\u0930 \u0926\u094b"})
    _VOICE_NO = frozenset({
        "no", "no cancel", "cancel", "cancel that", "stop", "deny",
        "do not", "dont", "never mind", "no thanks",
        "nahi", "nahin", "nahi karna",
        "\u0928\u0939\u0940\u0902", "\u0928\u0939\u0940"})

    @classmethod
    def _voice_phrase(cls, text: str) -> str:
        # Keep Devanagari (\u0900-\u097f) alongside a-z; drop the
        # rest as separators. Strip address/filler at either end:
        # "grim haan please" -> "haan".
        t = re.sub(r"[^a-z\u0900-\u097f ]", " ",
                   (text or "").lower().replace("'", ""))
        t = re.sub(r"\s+", " ", t).strip()
        for _ in range(4):
            t2 = re.sub(r"^(grim|hey grim|please) ", "", t)
            t2 = re.sub(r" please$", "", t2)
            if t2 == t:
                break
            t = t2
        return t

    def approve_pending_from_transcript(self, text: str) -> bool:
        """Call ONLY with Mirza's final transcript. Affirmative
        approves the OLDEST pending action (FIFO, exact hash, one
        per utterance -- a second 'yes' approves the next);
        negative cancels only that oldest action."""
        t = self._voice_phrase(text)
        if t in self._VOICE_NO:
            self.cancel_oldest()
            return False
        if t not in self._VOICE_YES:
            return False
        with self._lock:
            h = self._oldest_pending_locked()
            return self.approve_hash(h) if h else False

    def cancel_approval(self) -> None:
        """Explicit all-clear (mode change/session start): clears BOTH
        pending and approved-but-unused actions + queue metadata.
        Voice deny and island deny are per-hash, NOT this."""
        with self._lock:
            self._pending.clear(); self._approved.clear()
            self._seq.clear(); self._approved_seq.clear()
            self._labels.clear(); self._created.clear()
            self._ask_counts.clear()

    def has_approval(self, action_key: str) -> bool:
        """Non-consuming check. Stored keys are sha256(action_key), so
        hash first (raw-key lookup could never match) + check expiry."""
        with self._lock:
            exp = self._approved.get(self._hash(action_key))
            return bool(exp and exp > time.time())

    def has_approval_hash(self, h: str) -> bool:
        """Non-consuming check by internal hash (auto-retry claim)."""
        with self._lock:
            exp = self._approved.get(str(h or ""))
            return bool(exp and exp > time.time())

    def is_pending_hash(self, h: str) -> bool:
        with self._lock:
            self._prune_locked()
            return str(h or "") in self._pending

    def consume_approval(self, action_key: str) -> bool:
        with self._lock:
            self._prune_locked()
            h = self._hash(action_key)
            self._approved_seq.pop(h, None)
            exp = self._approved.pop(h, None)
            return bool(exp and exp > time.time())

    def consume_approval_token(self, token, action_key: str) -> bool:
        """Consume an approval via its approval_token (hash prefix,
        12+ hex chars) ONLY if that exact action was already
        approved by Mirza/island. The token alone grants nothing:
        a forged/wrong token, or a token for a different action,
        consumes nothing and never bypasses the gate."""
        tok = str(token or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{12,64}", tok):
            return False
        with self._lock:
            self._prune_locked()
            h = self._hash(action_key)
            if not h.startswith(tok) or h not in self._approved:
                return False
            self._approved_seq.pop(h, None)
            exp = self._approved.pop(h, None)
            return bool(exp and exp > time.time())

    def mode_from_transcript(self, text: str) -> str | None:
        """Strict intent only. Negation/question/quote never elevates.
        OFF/ONCE (downgrade) phrases win over FULL/SESSION, and cover
        the natural off forms: 'permissions off please', 'turn off
        full access', 'revoke session allow', 'set permissions to
        once', 'go back to confirm each time', 'ask me every time'.
        A negated downgrade ('do not turn off full access') changes
        nothing."""
        t = re.sub(r"[^a-z ]", " ", (text or "").lower())
        t = re.sub(r"\s+", " ", t).strip()
        # Strip address/filler at either end, repeatedly:
        # "hey grim please turn off full access please"
        for _ in range(4):
            t2 = re.sub(r"^(grim|hey grim|please) ", "", t)
            t2 = re.sub(r" please$", "", t2)
            if t2 == t:
                break
            t = t2
        if t in ("beast off","kill switch","autonomous off","ruk jao","stop beast","beast band karo"):
            return self.kill_switch()
        if not t or "?" in str(text or ""):
            return None
        # Negated downgrade first: "do not / dont / never turn off ..."
        if re.fullmatch(r"(do not|dont|never) .+", t):
            return None
        off = (
            r"(permissions? off|turn off permissions?|"
            r"switch off permissions?|disable permissions?|"
            r"revoke permissions?|"
            r"(full access|full system access|session allow) off|"
            r"(turn off|switch off|disable|revoke|stop|end) "
            r"(full access|full system access|session allow|permissions?)|"
            r"(turn|switch) (full access|full system access|"
            r"session allow|permissions?) off|"
            r"set permissions? (to )?(off|once)|"
            r"permissions? (to )?(off|once))")
        once = (
            r"(confirm each time|confirm every time|confirm each task|"
            r"once( allow)?|ask( me)? (each|every) time|"
            r"go back to (once|confirm each time|confirm every time)|"
            r"set permissions? (to )?once|permissions? (to )?once)")
        if re.fullmatch(off, t):
            return self.set_mode("once" if t.endswith("once") else "off")
        if re.fullmatch(once, t):
            return self.set_mode("once")
        neg = bool(re.search(
            r"\b(do not|dont|never|not|no|turn off|disable|stop)\b", t))
        if neg:
            return None
        if re.fullmatch(r"(give |enable |turn on |set |use )?"
                        r"(full system access|full access)", t):
            return self.set_mode("full")
        if re.fullmatch(r"(give |enable |turn on |set |use )?"
                        r"session allow", t):
            return self.set_mode("session")
        return None
