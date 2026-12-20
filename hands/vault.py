#!/usr/bin/env python3
"""GRIM SECRET VAULT — encrypted file vault for Grim (Zorin / Linux, Python 3.12).

Stores ANY file (any format, GBs: API keys, text, .md, PDF, binaries) encrypted
at rest. Mirza unlocks by master password (spoken to Grim by voice, or typed);
once unlocked Grim can put/take files directly with no per-file permission.

Crypto (real, no homebrew):
  password --Argon2id(salt 16B, mem 256 MiB, iter 3, parallel 4)--> KEK
  KEK --AES-256-GCM wrap--> random 256-bit master key
  master key --AES-256-GCM wrap--> random per-file 256-bit key
  per-file key --chunked AES-256-GCM, 1 MiB chunks--> file data
      nonce = random 8-byte prefix + 32-bit chunk counter (unique per chunk)
      AAD   = file_id + chunk_index + final_flag  (truncation/reorder detected)
  master key --AES-256-GCM--> encrypted index (names/sizes/types/timestamps)

No real password is hardcoded or embedded anywhere. First run is setup on
Mirza's own machine: `python3 vault.py setup` (typed, hidden getpass prompt).
A short password is brute-forceable offline despite Argon2id — use a long
passphrase (see VAULT.md).

Layout (vault dir ~/.local/share/grim/vault, mode 0700, files 0600;
override with env GRIM_VAULT_DIR):
  header.json    KDF params, salt, wrapped master key, optional fingerprint
                 recovery wrapped key. No plaintext file names.
  index.enc      AES-256-GCM encrypted index under the master key.
  <file_id>.dat  chunked ciphertext; file_id is random hex, never the name.
  attempts.json  failed-unlock count / lockout state (timestamps only).
  recovery.key   ONLY if fingerprint recovery enrolled (0600, nlink=1
                 enforced). Machine-bound wrapped when /etc/machine-id is
                 available (a copied vault folder alone cannot unwrap it);
                 plaintext ONLY as a legacy/no-machine-id fallback, flagged
                 in status(). Either way this is a local-auth convenience
                 gate, weaker than the password: a process running as
                 Mirza can read recovery.key + machine-id and bypass the
                 fingerprint. Enroll only with that understood.

Session: unlock() holds the master key in memory only (bytearray, wiped on
lock), auto-locks after GRIM_VAULT_AUTOLOCK seconds (default 300, inactivity),
exponential delay on failed unlocks + lockout after 5 failures. The password
is never logged, stored, or returned. Thread-safe (one RLock per Vault).

Dependencies: argon2-cffi, cryptography  (pip install argon2-cffi cryptography)

Coordinator integration note: NEVER log the spoken password (or vault file
contents / API keys) to diary, memory, transcripts, or logs.
"""

from __future__ import annotations

import argparse
import base64
import builtins
import getpass
import hashlib
import hmac
import json
import math
import mimetypes
import os
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import base64
import hashlib
import warnings
from pathlib import Path

try:
    from argon2.low_level import Type as _Argon2Type
    from argon2.low_level import hash_secret_raw
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError as _exc:  # pragma: no cover
    raise ImportError(
        "Grim vault needs: pip install argon2-cffi cryptography"
    ) from _exc

# ---------------------------------------------------------------- constants
CHUNK_SIZE = 1024 * 1024          # 1 MiB plaintext per chunk
_TAG_LEN = 16                     # AES-GCM tag
_KDF_MEMORY_KIB = 262144          # 256 MiB
_KDF_ITERATIONS = 3
_KDF_PARALLELISM = 4
_SALT_LEN = 16
_KEY_LEN = 32                     # 256-bit keys everywhere
_MIN_PASSWORD_LEN = 8
_STRONG_PASSWORD_LEN = 16
_MAX_FAILS_BEFORE_LOCKOUT = 5

_AAD_MASTER = b"grim-vault-master-v1"
_AAD_INDEX = b"grim-vault-index-v1"
_AAD_RECOVERY = b"grim-vault-fingerprint-recovery-v1"
_AAD_RECOVERY_KEY = b"grim-vault-offline-recovery-key-v1"


def _aad_filekey(file_id: str) -> bytes:
    return b"grim-vault-filekey-v1:" + file_id.encode("ascii")


def _aad_chunk(file_id: str, index: int, final: bool) -> bytes:
    return (b"grim-vault-chunk-v1:" + file_id.encode("ascii") + b":"
            + str(index).encode("ascii") + b":" + (b"1" if final else b"0"))


# ---------------------------------------------------------------- errors
class VaultError(Exception):
    """Base vault error (message is safe to speak/show; never contains secrets)."""


class VaultLockedError(VaultError):
    """Operation needs an unlocked vault."""


class VaultLockoutError(VaultError):
    """Too many failed unlocks; temporarily locked out even for correct password."""


class VaultTamperError(VaultError):
    """Ciphertext/index/wrapped key failed authentication. Fail loud."""


class VaultNotSetupError(VaultError):
    """Vault has not been set up yet."""


# ---------------------------------------------------------------- helpers
def _b64e(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)



def _format_recovery_key(raw: bytes) -> str:
    b32 = base64.b32encode(raw).decode("ascii").rstrip("=")
    return "GRIM-" + "-".join(b32[i:i+4] for i in range(0, len(b32), 4))

def _parse_recovery_key(text) -> bytes:
    t = str(text).strip().upper().replace(" ", "").replace("-", "")
    if t.startswith("GRIM"):
        t = t[4:]
    t += "=" * (-len(t) % 8)
    try:
        raw = base64.b32decode(t)
    except Exception as exc:
        raise VaultError("Recovery key format not recognised.") from exc
    if len(raw) != _KEY_LEN:
        raise VaultError("Recovery key length is wrong.")
    return raw

def _recovery_kek(raw: bytes) -> bytes:
    # 256-bit random key: domain-separated SHA-256 is a sound KEK derivation.
    return hashlib.sha256(b"grim-recovery-kek-v1:" + raw).digest()

def _default_vault_dir() -> Path:
    env = os.environ.get("GRIM_VAULT_DIR")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".local" / "share" / "grim" / "vault"


def _env_seconds(name: str, default: float, lo: float, hi: float) -> float:
    """Finite env seconds in [lo, hi]; garbage/NaN/inf -> default.
    A security timer must never be silently disabled by a typo."""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value) or value < lo or value > hi:
        return default
    return value


def _autolock_seconds() -> float:
    # Must be > 0: 0/negative/garbage falls back to the 300s default
    # instead of disabling auto-lock. Capped at 24h.
    return _env_seconds("GRIM_VAULT_AUTOLOCK", 300.0, 1.0, 86400.0)


def _fail_delay_base() -> float:
    # Test hook only; lowering this weakens online guessing resistance.
    return _env_seconds("GRIM_VAULT_FAIL_DELAY_BASE", 1.0, 0.0, 60.0)


def _lockout_seconds() -> float:
    return _env_seconds("GRIM_VAULT_LOCKOUT_SECONDS", 300.0, 1.0, 86400.0)


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _atomic_write(path: Path, data: bytes, mode: int = 0o600) -> None:
    """Write via temp file in same dir + rename; 0600; fsync file and dir."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        os.chmod(path, mode)
        _fsync_dir(path.parent)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _derive_kek(password: bytes, salt: bytes, memory_kib: int,
                iterations: int, parallelism: int) -> bytes:
    return hash_secret_raw(
        secret=password, salt=salt, time_cost=iterations,
        memory_cost=memory_kib, parallelism=parallelism,
        hash_len=_KEY_LEN, type=_Argon2Type.ID,
    )


def _wrap_key(wrapping_key: bytes, key_to_wrap: bytes, aad: bytes) -> dict:
    nonce = secrets.token_bytes(12)
    ct = AESGCM(wrapping_key).encrypt(nonce, key_to_wrap, aad)
    return {"nonce_b64": _b64e(nonce), "ct_b64": _b64e(ct)}


def _unwrap_key(wrapping_key: bytes, wrapped: dict, aad: bytes) -> bytes:
    try:
        nonce = _b64d(wrapped["nonce_b64"])
        ct = _b64d(wrapped["ct_b64"])
    except Exception as exc:
        raise VaultTamperError("Wrapped key in vault header/index is corrupt.") from exc
    try:
        return AESGCM(wrapping_key).decrypt(nonce, ct, aad)
    except InvalidTag as exc:
        raise VaultTamperError("Wrapped key failed authentication (tampered or wrong key).") from exc


def _password_bytes(password) -> bytes:
    if isinstance(password, str):
        return password.encode("utf-8")
    if isinstance(password, (bytes, bytearray)):
        return bytes(password)
    raise VaultError("Password must be text.")


def _check_new_password(password: bytes) -> str | None:
    """Return a warning string for weak passwords, raise if far too short."""
    if len(password) < _MIN_PASSWORD_LEN:
        raise VaultError(
            f"Password too short: use at least {_MIN_PASSWORD_LEN} characters; "
            "a long passphrase (16+ characters) is strongly recommended."
        )
    if len(password) < _STRONG_PASSWORD_LEN:
        return ("WARNING: short password. Argon2id slows guessing but a short "
                "password can still be brute-forced offline if the vault files "
                "are copied. A long passphrase (16+ characters) is far safer.")
    return None


def _validate_name(name: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise VaultError("File name must not be empty.")
    name = name.strip()
    if name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        raise VaultError("File name must be a plain name, no folders or path separators.")
    return name


# ---------------------------------------------------------------- Vault
class Vault:
    """One vault directory + one in-memory session. Thread-safe."""

    def __init__(self, vault_dir=None):
        self._dir = Path(vault_dir).expanduser() if vault_dir else _default_vault_dir()
        self._lock = threading.RLock()
        self._master: bytearray | None = None   # memory only, wiped on lock
        self._index: dict | None = None         # decrypted index, memory only
        self._timer: threading.Timer | None = None
        self._unlocked_at: float | None = None

    # ---- paths
    @property
    def vault_dir(self) -> Path:
        return self._dir

    @property
    def _header_path(self) -> Path:
        return self._dir / "header.json"

    @property
    def _index_path(self) -> Path:
        return self._dir / "index.enc"

    @property
    def _attempts_path(self) -> Path:
        return self._dir / "attempts.json"

    @property
    def _recovery_path(self) -> Path:
        return self._dir / "recovery.key"

    def _ensure_dir(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self._dir, 0o700)

    # ---- header / index IO
    def is_setup(self) -> bool:
        return self._header_path.is_file() and self._index_path.is_file()

    def _read_header(self) -> dict:
        if not self._header_path.is_file():
            raise VaultNotSetupError("Vault is not set up yet. Run setup first.")
        try:
            header = json.loads(self._header_path.read_text("utf-8"))
        except Exception as exc:
            raise VaultTamperError("Vault header is corrupt.") from exc
        if not isinstance(header, dict) or header.get("version") != 1 \
                or "kdf" not in header or "wrapped_master" not in header:
            raise VaultTamperError("Vault header is corrupt or unsupported.")
        return header

    def _write_header(self, header: dict) -> None:
        self._ensure_dir()
        _atomic_write(self._header_path,
                      json.dumps(header, indent=2).encode("utf-8"))

    def _encrypt_index(self, master: bytes, index: dict) -> bytes:
        nonce = secrets.token_bytes(12)
        plaintext = json.dumps(index).encode("utf-8")
        return nonce + AESGCM(master).encrypt(nonce, plaintext, _AAD_INDEX)

    def _decrypt_index(self, master: bytes) -> dict:
        try:
            blob = self._index_path.read_bytes()
        except OSError as exc:
            raise VaultTamperError("Vault index is missing.") from exc
        if len(blob) < 12 + _TAG_LEN:
            raise VaultTamperError("Vault index is corrupt (too short).")
        try:
            plaintext = AESGCM(master).decrypt(blob[:12], blob[12:], _AAD_INDEX)
        except InvalidTag as exc:
            raise VaultTamperError(
                "Vault index failed authentication — tampered or corrupt. "
                "Refusing to open.") from exc
        try:
            index = json.loads(plaintext.decode("utf-8"))
        except Exception as exc:
            raise VaultTamperError("Vault index is corrupt.") from exc
        if index.get("version") != 1 or not isinstance(index.get("files"), builtins.list):
            raise VaultTamperError("Vault index is corrupt or unsupported.")
        return index

    def _save_index_locked(self) -> None:
        assert self._master is not None and self._index is not None
        _atomic_write(self._index_path,
                      self._encrypt_index(bytes(self._master), self._index))

    # ---- attempt rate limiting (persisted)
    def _read_attempts(self) -> dict:
        """Missing file = fresh zeros. EXISTING but corrupt/invalid
        file FAILS CLOSED (VaultTamperError): corrupting attempts.json
        must never reset the lockout counter."""
        if not os.path.lexists(self._attempts_path):
            return {"fail_count": 0, "last_fail_ts": 0.0,
                    "lockout_until": 0.0}
        if self._attempts_path.is_symlink() or \
                not self._attempts_path.is_file():
            # Symlink (even broken/dangling) or non-regular file:
            # fail closed, never follow it to reset/plant lockout state.
            raise VaultTamperError(
                "Vault attempts/lockout file is a symlink or not a "
                "regular file. Refusing to unlock (fail-closed).")
        try:
            data = json.loads(self._attempts_path.read_text("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not an object")
            fail_count = data.get("fail_count", 0)
            if isinstance(fail_count, bool) or \
                    not isinstance(fail_count, int) \
                    or not 0 <= fail_count <= 1_000_000:
                raise ValueError("bad fail_count")
            out = {"fail_count": fail_count}
            # Finite + bounded timestamps: json.loads happily parses
            # Infinity/NaN, and a planted lockout_until=1e308 would
            # be a PERMANENT lockout. Legit values are written by us
            # (lockout <= now + 86400 max); allow a day of clock skew,
            # reject anything beyond as corrupt (fail-closed).
            horizon = time.time() + 2 * 86400
            for key in ("last_fail_ts", "lockout_until"):
                val = data.get(key, 0)
                if isinstance(val, bool) or \
                        not isinstance(val, (int, float)) \
                        or not math.isfinite(val) \
                        or val < 0 or val > horizon:
                    raise ValueError(f"bad {key}")
                out[key] = float(val)
            return out
        except VaultTamperError:
            raise
        except Exception as exc:
            raise VaultTamperError(
                "Vault attempts/lockout file is corrupt. Refusing to "
                "unlock (fail-closed); restore or delete attempts.json "
                "manually if you are the owner.") from exc

    def _write_attempts(self, attempts: dict) -> None:
        self._ensure_dir()
        _atomic_write(self._attempts_path, json.dumps(attempts).encode("utf-8"))

    def _record_failure(self) -> int:
        attempts = self._read_attempts()
        attempts["fail_count"] += 1
        attempts["last_fail_ts"] = time.time()
        if attempts["fail_count"] >= _MAX_FAILS_BEFORE_LOCKOUT:
            attempts["lockout_until"] = time.time() + _lockout_seconds()
        self._write_attempts(attempts)
        if attempts["fail_count"] >= _MAX_FAILS_BEFORE_LOCKOUT:
            # Lockout must LOCK: a session unlocked before the failed
            # guesses must not stay usable while "locked out".
            self._lock_locked()
        return attempts["fail_count"]

    def _fail_delay(self, fail_count: int) -> None:
        delay = min(_fail_delay_base() * (2 ** min(fail_count - 1, 5)), 30.0)
        if delay > 0:
            time.sleep(delay)

    def _reset_attempts(self) -> None:
        self._write_attempts({"fail_count": 0, "last_fail_ts": 0.0, "lockout_until": 0.0})

    def _check_lockout(self) -> None:
        attempts = self._read_attempts()  # corrupt -> tamper, fail-closed
        remaining = attempts["lockout_until"] - time.time()
        if remaining > 0:
            self._lock_locked()  # lockout means locked, session too
            raise VaultLockoutError(
                f"Vault locked out after too many failed attempts. "
                f"Try again in {int(remaining) + 1} seconds.")

    @staticmethod
    def _kdf_params(header: dict):
        """Validated (salt, memory_kib, iterations, parallelism).
        Bounds are enforced EVERYWHERE a header is used (unlock AND
        change_password): a tampered header must not cause absurd
        Argon2 work."""
        kdf = header.get("kdf") if isinstance(header, dict) else None
        if not isinstance(kdf, dict):
            raise VaultTamperError("Vault header KDF parameters are corrupt.")
        if kdf.get("type", "argon2id") != "argon2id":
            raise VaultTamperError("Vault header KDF type is unsupported.")
        if kdf.get("hash_len", _KEY_LEN) != _KEY_LEN:
            raise VaultTamperError("Vault header KDF hash length is corrupt.")
        try:
            salt = _b64d(kdf["salt_b64"])
            memory_kib = kdf["memory_kib"]
            iterations = kdf["iterations"]
            parallelism = kdf["parallelism"]
        except Exception as exc:
            raise VaultTamperError(
                "Vault header KDF parameters are corrupt.") from exc
        # Strict ints only: bool/float/str in a tampered header must not
        # be silently coerced into different Argon2 work.
        if any(isinstance(v, bool) or not isinstance(v, int)
               for v in (memory_kib, iterations, parallelism)):
            raise VaultTamperError(
                "Vault header KDF parameters are corrupt.")
        # Sane bounds around the created profile (256 MiB / 3 / 4):
        # floor stops a weakened-KDF header, ceiling + total-work cap
        # stop a tampered header DoSing unlock with absurd Argon2.
        if not (16 <= len(salt) <= 32
                and 32768 <= memory_kib <= 1048576
                and 1 <= iterations <= 6
                and 1 <= parallelism <= 8
                and memory_kib * iterations <= 4194304):
            raise VaultTamperError(
                "Vault header KDF parameters are out of range.")
        return salt, memory_kib, iterations, parallelism

    # ---- session / auto-lock
    def _arm_autolock_locked(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        seconds = _autolock_seconds()
        if seconds and seconds > 0:
            self._timer = threading.Timer(seconds, self.lock)
            self._timer.daemon = True
            self._timer.start()

    def _touch_locked(self) -> None:
        if self._master is not None:
            self._arm_autolock_locked()

    def _require_unlocked_locked(self) -> None:
        if self._master is None or self._index is None:
            raise VaultLockedError("Vault is locked. Unlock with the master password first.")
        self._touch_locked()

    def _lock_locked(self) -> None:
        """Wipe session; caller must hold self._lock."""
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._master is not None:
            for i in range(len(self._master)):
                self._master[i] = 0
            self._master = None
        self._index = None
        self._unlocked_at = None

    def lock(self) -> None:
        """Lock now: wipe master key reference and decrypted index from memory."""
        with self._lock:
            self._lock_locked()

    def _open_session_locked(self, master: bytes) -> None:
        index = self._decrypt_index(master)   # raises VaultTamperError, stays locked
        self._master = bytearray(master)
        self._index = index
        self._unlocked_at = time.time()
        self._reset_attempts()
        self._arm_autolock_locked()

    def status(self) -> dict:
        """Never raises on corrupt header/attempts: reports
        corrupt=True + error instead (status is a diagnostic, and
        callers poll it). Unlock paths still fail closed."""
        with self._lock:
            setup = self.is_setup()
            corrupt, error = False, None
            attempts = {"fail_count": 0, "lockout_until": 0.0}
            fingerprint = recovery = False
            fp_storage = None
            if setup:
                try:
                    attempts = self._read_attempts()
                except VaultError as exc:
                    corrupt, error = True, str(exc)
                    attempts = {"fail_count": None, "lockout_until": 0.0}
                try:
                    header = self._read_header()
                    fingerprint = bool(header.get("fingerprint"))
                    recovery = bool(header.get("recovery_key"))
                    if fingerprint:
                        fp_storage = (header.get("fingerprint") or {}).get(
                            "storage", "plaintext-v1")
                except VaultError as exc:
                    corrupt = True
                    error = error or str(exc)
            return {
                "setup": setup,
                "unlocked": self._master is not None,
                "vault_dir": str(self._dir),
                "file_count": len(self._index["files"]) if self._index else None,
                "autolock_seconds": _autolock_seconds(),
                "fail_count": attempts["fail_count"],
                "lockout_until": attempts["lockout_until"] or None,
                "fingerprint_enrolled": fingerprint,
                "fingerprint_recovery_storage": fp_storage,
                "fingerprint_plaintext_recovery_key": bool(
                    fingerprint and fp_storage != "machine-bound-v1"),
                "fingerprint_warning": (
                    "Fingerprint recovery key is stored beside the vault "
                    "(machine-bound wrapped if storage=machine-bound-v1, "
                    "plaintext otherwise). A process running as you can "
                    "bypass the fingerprint; the password is stronger."
                    if fingerprint else None),
                "recovery_key_enabled": recovery,
                "corrupt": corrupt,
                "error": error,
            }

    # ---- setup / unlock / password change
    def _setup_artifacts(self) -> list[Path]:
        """Any pre-existing vault artifact (lexists: broken symlinks
        count). Setup over ANY of these could orphan/destroy an
        existing or half-created vault, so it is refused by default."""
        found = [p for p in (self._header_path, self._index_path,
                             self._attempts_path, self._recovery_path)
                 if os.path.lexists(p)]
        try:
            found += sorted(p for p in self._dir.glob("*.dat")
                            if os.path.lexists(p))
        except OSError:
            pass
        return found

    def setup(self, password, via_voice: bool = False,
              with_recovery_key: bool = True, force: bool = False) -> dict:
        """First-run setup. Creates vault with a fresh random master key.

        Typed hidden prompt is preferred (CLI setup). via_voice=True is the
        voice-set option: allowed, but warns that anyone within earshot (or a
        recording) learns the password. No password is ever hardcoded.
        """
        with self._lock:
            artifacts = self._setup_artifacts()
            if artifacts and not force:
                raise VaultError(
                    "Vault artifacts already exist ("
                    + ", ".join(p.name for p in artifacts)
                    + "). Refusing setup so nothing is overwritten; "
                    "use change_password, or setup(force=True) to "
                    "DESTROY the existing vault and start fresh.")
            if artifacts and force:
                # Explicit destructive re-init: remove only known
                # vault artifacts (unlink never follows symlinks).
                for artifact in artifacts:
                    try:
                        artifact.unlink()
                    except OSError as exc:
                        raise VaultError(
                            f"Cannot remove existing {artifact.name}: "
                            f"{exc}") from exc
                self._master = None
                self._index = None
            pw = _password_bytes(password)
            warning = _check_new_password(pw)
            if via_voice:
                voice_warning = ("WARNING: password set by voice — anyone who heard it, "
                                 "or any recording/transcript of it, can open the vault. "
                                 "Typed setup is safer.")
                warnings.warn(voice_warning, stacklevel=2)
                warning = (warning + " " if warning else "") + voice_warning
            self._ensure_dir()
            salt = secrets.token_bytes(_SALT_LEN)
            kek = _derive_kek(pw, salt, _KDF_MEMORY_KIB, _KDF_ITERATIONS, _KDF_PARALLELISM)
            master = secrets.token_bytes(_KEY_LEN)
            header = {
                "version": 1,
                "created": time.time(),
                "kdf": {"type": "argon2id", "salt_b64": _b64e(salt),
                        "memory_kib": _KDF_MEMORY_KIB, "iterations": _KDF_ITERATIONS,
                        "parallelism": _KDF_PARALLELISM, "hash_len": _KEY_LEN},
                "wrapped_master": _wrap_key(kek, master, _AAD_MASTER),
                "fingerprint": None,
                "recovery_key": None,
            }
            recovery_key_str = None
            if with_recovery_key:
                raw_rk = secrets.token_bytes(_KEY_LEN)
                header["recovery_key"] = {
                    "wrapped_master": _wrap_key(_recovery_kek(raw_rk), master,
                                                _AAD_RECOVERY_KEY),
                    "created": time.time(),
                }
                recovery_key_str = _format_recovery_key(raw_rk)
            index = {"version": 1, "files": []}
            # Index first, then header: is_setup() needs both, so a crash
            # mid-setup never looks like a usable vault.
            _atomic_write(self._index_path, self._encrypt_index(master, index))
            self._write_header(header)
            self._reset_attempts()
            # Setup leaves the vault LOCKED; caller unlocks explicitly.
            result = {"setup": True, "vault_dir": str(self._dir)}
            if recovery_key_str:
                # Shown ONCE to the owner at setup; never stored/logged.
                result["recovery_key"] = recovery_key_str
            if warning:
                result["warning"] = warning
            return result

    def setup_via_voice(self, password) -> dict:
        """Voice-set: no recovery key (it must never be spoken/logged).
        Generate one later while unlocked: vault.py recovery-key-new."""
        return self.setup(password, via_voice=True, with_recovery_key=False)

    def unlock_recovery_key(self, recovery_key) -> bool:
        """Unlock with the offline recovery key shown once at setup."""
        with self._lock:
            if not self.is_setup():
                raise VaultNotSetupError("Vault is not set up yet.")
            self._check_lockout()
            header = self._read_header()
            rk = header.get("recovery_key")
            if not rk:
                raise VaultError("No recovery key is enabled for this vault.")
            raw = _parse_recovery_key(recovery_key)
            try:
                master = _unwrap_key(_recovery_kek(raw), rk["wrapped_master"],
                                     _AAD_RECOVERY_KEY)
            except VaultTamperError:
                # Explicit False even if a session is already open:
                # a wrong key must never report success.
                self._fail_delay(self._record_failure())
                return False
            if self._master is not None:
                if hmac.compare_digest(master, bytes(self._master)):
                    self._touch_locked()
                    return True
                self._fail_delay(self._record_failure())
                return False
            self._open_session_locked(master)
            return True

    def regenerate_recovery_key(self) -> dict:
        """New offline recovery key (unlocked only); old one stops working."""
        with self._lock:
            self._require_unlocked_locked()
            raw_rk = secrets.token_bytes(_KEY_LEN)
            header = self._read_header()
            header["recovery_key"] = {
                "wrapped_master": _wrap_key(_recovery_kek(raw_rk),
                                            bytes(self._master), _AAD_RECOVERY_KEY),
                "created": time.time()}
            self._write_header(header)
            return {"recovery_key": _format_recovery_key(raw_rk)}

    def disable_recovery_key(self) -> dict:
        with self._lock:
            self._require_unlocked_locked()
            header = self._read_header()
            header["recovery_key"] = None
            self._write_header(header)
            return {"recovery_key_enabled": False}

    def unlock(self, password) -> bool:
        """Unlock with master password. True on success, False on wrong password.

        Raises VaultLockoutError during lockout, VaultTamperError if the index
        fails authentication, VaultNotSetupError if not set up. If already
        unlocked the password is STILL verified: correct -> True (session
        kept), wrong -> False + failure recorded/delayed (session kept;
        a wrong guess must never report success). Password never logged.
        """
        with self._lock:
            if not self.is_setup():
                raise VaultNotSetupError("Vault is not set up yet. Run setup first.")
            self._check_lockout()
            header = self._read_header()
            salt, memory_kib, iterations, parallelism = \
                self._kdf_params(header)
            kek = _derive_kek(_password_bytes(password), salt,
                              memory_kib, iterations, parallelism)
            try:
                master = _unwrap_key(kek, header["wrapped_master"], _AAD_MASTER)
            except VaultTamperError:
                # Wrong password and tampered wrapped key look identical here.
                self._fail_delay(self._record_failure())
                return False
            if self._master is not None:
                if hmac.compare_digest(master, bytes(self._master)):
                    self._touch_locked()
                    return True
                self._fail_delay(self._record_failure())
                return False
            self._open_session_locked(master)   # index tamper raises, stays locked
            return True

    def change_password(self, old_password, new_password) -> dict:
        """Re-wrap the same master key under a new password (files untouched).
        Same KDF bounds + failure delay/lockout accounting as unlock."""
        with self._lock:
            if not self.is_setup():
                raise VaultNotSetupError("Vault is not set up yet. Run setup first.")
            self._check_lockout()
            new_pw = _password_bytes(new_password)
            warning = _check_new_password(new_pw)
            header = self._read_header()
            salt, memory_kib, iterations, parallelism = \
                self._kdf_params(header)
            kek_old = _derive_kek(_password_bytes(old_password), salt,
                                  memory_kib, iterations, parallelism)
            try:
                master = _unwrap_key(kek_old, header["wrapped_master"], _AAD_MASTER)
            except VaultTamperError as exc:
                self._fail_delay(self._record_failure())
                raise VaultError("Old password is incorrect.") from exc
            salt = secrets.token_bytes(_SALT_LEN)
            kek_new = _derive_kek(new_pw, salt, _KDF_MEMORY_KIB,
                                  _KDF_ITERATIONS, _KDF_PARALLELISM)
            header["kdf"] = {"type": "argon2id", "salt_b64": _b64e(salt),
                             "memory_kib": _KDF_MEMORY_KIB,
                             "iterations": _KDF_ITERATIONS,
                             "parallelism": _KDF_PARALLELISM, "hash_len": _KEY_LEN}
            header["wrapped_master"] = _wrap_key(kek_new, master, _AAD_MASTER)
            self._write_header(header)
            self._reset_attempts()
            result = {"changed": True}
            if warning:
                result["warning"] = warning
            return result

    # ---- file operations (unlocked only; no per-file permission)
    def _find_entry_locked(self, name: str) -> dict | None:
        for entry in self._index["files"]:
            if entry["name"] == name:
                return entry
        return None

    def list(self) -> builtins.list:
        """List vault files (only when unlocked). No keys/nonces exposed."""
        with self._lock:
            self._require_unlocked_locked()
            return [{k: entry[k] for k in
                     ("name", "size", "type", "created", "modified", "file_id")}
                    for entry in self._index["files"]]

    def put(self, path, name=None, secure_delete_original: bool = False) -> dict:
        """Encrypt a file into the vault. Any format, any size (streamed).

        Duplicate names are REFUSED (delete the old one first) so nothing is
        silently overwritten. secure_delete_original overwrites then unlinks
        the source after a successful put (best-effort; SSDs may retain data).
        """
        with self._lock:
            self._require_unlocked_locked()
            src = Path(path).expanduser()
            try:
                from core.harness import is_protected_path as _prot
                if _prot(str(src)):
                    raise VaultError(
                        "Protected source refused (secrets/profile "
                        "cannot be laundered through the vault)")
            except VaultError:
                raise
            except Exception:
                pass
            if not src.is_file():
                raise VaultError(f"File not found: {src}")
            expected_stat = None
            if secure_delete_original:
                # Refuse BEFORE storing if the original cannot be
                # securely deleted (symlink/hardlink/vault-internal/
                # non-regular/not-owner): storing first and failing
                # the delete after would leave plaintext behind while
                # the caller believes it was shredded.
                exclusion = self._secure_delete_exclusion(src)
                if exclusion:
                    raise VaultError(exclusion)
                st0 = src.lstat()
                expected_stat = (st0.st_dev, st0.st_ino, st0.st_size)
            entry_name = _validate_name(name if name is not None else src.name)
            if self._find_entry_locked(entry_name) is not None:
                raise VaultError(
                    f"'{entry_name}' is already in the vault. "
                    "Delete it first or use a different name.")
            file_id = secrets.token_hex(16)
            file_key = secrets.token_bytes(_KEY_LEN)
            nonce_prefix = secrets.token_bytes(8)
            aes = AESGCM(file_key)
            size = 0
            sha = hashlib.sha256()
            chunk_count = 0
            self._ensure_dir()
            fd, tmp = tempfile.mkstemp(dir=str(self._dir), prefix=".tmp-")
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
                    # One-chunk lookahead so final_flag is known before encrypting.
                    current = inp.read(CHUNK_SIZE)
                    while True:
                        nxt = inp.read(CHUNK_SIZE) if len(current) == CHUNK_SIZE else b""
                        final = len(nxt) == 0
                        if chunk_count >= 0xFFFFFFFF:
                            raise VaultError("File too large for vault chunk counter.")
                        nonce = nonce_prefix + struct.pack(">I", chunk_count)
                        ct = aes.encrypt(nonce, current,
                                         _aad_chunk(file_id, chunk_count, final))
                        out.write(struct.pack(">I", len(ct)))
                        out.write(ct)
                        sha.update(current)
                        size += len(current)
                        chunk_count += 1
                        if final:
                            break
                        current = nxt
                    out.flush()
                    os.fsync(out.fileno())
                dest = self._dir / f"{file_id}.dat"
                os.replace(tmp, dest)
                os.chmod(dest, 0o600)
                _fsync_dir(self._dir)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            now = time.time()
            mime = mimetypes.guess_type(entry_name)[0] or "application/octet-stream"
            entry = {
                "file_id": file_id, "name": entry_name, "size": size,
                "type": mime, "created": now, "modified": now,
                "sha256": sha.hexdigest(), "chunk_count": chunk_count,
                "wrapped_key": _wrap_key(bytes(self._master), file_key,
                                         _aad_filekey(file_id)),
                "nonce_prefix_b64": _b64e(nonce_prefix),
            }
            self._index["files"].append(entry)
            try:
                self._save_index_locked()
            except BaseException:
                self._index["files"].remove(entry)
                try:
                    (self._dir / f"{file_id}.dat").unlink()
                except OSError:
                    pass
                raise
            result = {"name": entry_name, "size": size, "type": mime,
                      "file_id": file_id, "sha256": sha.hexdigest()}
            if secure_delete_original:
                try:
                    report = self._secure_delete(src, expected_stat)
                    result["secure_deleted"] = True
                    result["secure_delete_report"] = report
                except VaultError as exc:
                    # Stored successfully; deletion did NOT complete.
                    # Report honestly instead of raising (a raise
                    # would look like the put itself failed).
                    result["secure_deleted"] = False
                    result["warning"] = (
                        f"Stored in vault, but secure-delete did not "
                        f"complete: {exc} Original left in place: {src}")
            return result

    def _secure_delete_exclusion(self, path: Path) -> str | None:
        """Reason secure-delete of path is refused, or None.
        Exclusions: symlink (target would be overwritten), non-regular
        file (dir/device/FIFO), hard-linked (other link hit too),
        anything inside the vault dir itself (header/index/recovery/
        data must never be shredded via put), not owned by this user
        (overwrite would fail after storing)."""
        if path.is_symlink():
            return ("Refusing secure-delete of a symlink (its target "
                    "would be overwritten). Store without secure "
                    "delete, or pass the real file path.")
        try:
            st = path.lstat()
        except OSError as exc:
            return f"Refusing secure-delete: cannot stat {path}: {exc}"
        import stat as _stat
        if not _stat.S_ISREG(st.st_mode):
            return "Refusing secure-delete of a non-regular file."
        if st.st_nlink > 1:
            return ("Refusing secure-delete of a hard-linked file "
                    "(overwrite would hit the other link too).")
        if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
            return ("Refusing secure-delete of a file not owned by "
                    "this user (overwrite would fail).")
        try:
            vault_resolved = self._dir.resolve()
            src_resolved = path.resolve()
            if src_resolved == vault_resolved or \
                    vault_resolved in src_resolved.parents:
                return ("Refusing secure-delete of a file inside the "
                        "vault directory itself.")
        except OSError:
            pass
        return None

    def _secure_delete(self, path: Path, expected=None) -> dict:
        """Overwrite + truncate + rename + unlink, with a report.

        Raises VaultError (original left in place) on any exclusion
        or overwrite failure — never silently unlinks an unshredded
        file and claims success. Best-effort by nature: SSD wear
        levelling, copy-on-write filesystems, snapshots and journals
        may retain copies; the report says so."""
        exclusion = self._secure_delete_exclusion(path)
        if exclusion:
            raise VaultError(exclusion)
        st = path.lstat()
        if expected is not None and \
                (st.st_dev, st.st_ino, st.st_size) != tuple(expected):
            raise VaultError(
                "original changed since it was stored (inode/size "
                "mismatch); refusing to delete a different file.")
        size = st.st_size
        try:
            fd = os.open(path, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
        except OSError as exc:
            raise VaultError(
                f"overwrite failed ({exc}); original left in place, "
                "NOT securely deleted.") from exc
        try:
            fst = os.fstat(fd)
            import stat as _stat
            if not _stat.S_ISREG(fst.st_mode) or fst.st_nlink > 1 or \
                    (fst.st_dev, fst.st_ino) != (st.st_dev, st.st_ino):
                raise VaultError(
                    "file identity changed during secure-delete; "
                    "original left in place.")
            remaining = size
            while remaining > 0:
                block = min(CHUNK_SIZE, remaining)
                data = secrets.token_bytes(block)
                written = 0
                while written < block:
                    written += os.write(fd, data[written:])
                remaining -= block
            os.fsync(fd)
            os.ftruncate(fd, 0)
            os.fsync(fd)
        except VaultError:
            raise
        except OSError as exc:
            raise VaultError(
                f"overwrite failed ({exc}); original left in place, "
                "NOT securely deleted.") from exc
        finally:
            os.close(fd)
        # Rename to a random name first so the original filename does
        # not linger in directory entries, then unlink + fsync dir.
        renamed = path.with_name(".grim-shred-" + secrets.token_hex(8))
        try:
            os.replace(path, renamed)
            renamed.unlink()
        except OSError:
            try:
                path.unlink()
            except OSError as exc:
                raise VaultError(
                    f"overwritten but could not unlink: {exc}") from exc
        _fsync_dir(path.parent)
        return {"path": str(path), "bytes_overwritten": size,
                "method": "1 random pass + fsync + truncate + rename + unlink",
                "caveat": "best-effort: SSD/CoW/snapshot/journal copies "
                          "may survive"}

    def get(self, name, dest_dir) -> str:
        """Decrypt a vault file into dest_dir; returns the output path.

        Refuses to overwrite an existing destination file. Decrypts to a temp
        file in dest_dir and renames only on full success — on any tamper the
        temp file is deleted and NO partial plaintext is left behind.
        """
        with self._lock:
            self._require_unlocked_locked()
            entry_name = _validate_name(name)
            entry = self._find_entry_locked(entry_name)
            if entry is None:
                raise VaultError(f"'{entry_name}' is not in the vault.")
            dest_dir_path = Path(dest_dir).expanduser()
            if dest_dir_path.is_symlink():
                raise VaultError(
                    f"Refusing to decrypt into a symlinked folder: "
                    f"{dest_dir_path} (plaintext would land wherever "
                    "the link points). Pass the real folder.")
            dest_dir_path.mkdir(parents=True, exist_ok=True)
            if dest_dir_path.is_symlink():
                raise VaultError(
                    f"Refusing to decrypt into a symlinked folder: "
                    f"{dest_dir_path}.")
            dest = dest_dir_path / entry_name
            if os.path.lexists(dest):  # broken symlink counts too
                raise VaultError(f"Destination already exists: {dest}. "
                                 "Move/delete it first; vault never overwrites.")
            file_id = entry["file_id"]
            if not isinstance(file_id, str) or len(file_id) != 32 or \
                    any(c not in "0123456789abcdef" for c in file_id):
                raise VaultTamperError("Vault index entry is corrupt (file_id).")
            file_key = _unwrap_key(bytes(self._master), entry["wrapped_key"],
                                   _aad_filekey(file_id))
            nonce_prefix = _b64d(entry["nonce_prefix_b64"])
            if len(nonce_prefix) != 8:
                raise VaultTamperError("Vault index entry is corrupt (nonce prefix).")
            data_path = self._dir / f"{file_id}.dat"
            if not data_path.is_file():
                raise VaultTamperError("Vault data file is missing.")
            aes = AESGCM(file_key)
            sha = hashlib.sha256()
            size = 0
            fd, tmp = tempfile.mkstemp(dir=str(dest_dir_path), prefix=".grim-vault-")
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "wb") as out, open(data_path, "rb") as inp:
                    index = 0
                    frame = self._read_frame(inp)
                    if frame is None:
                        raise VaultTamperError("Vault data file is empty/truncated.")
                    while True:
                        nxt = self._read_frame(inp)
                        final = nxt is None
                        nonce = nonce_prefix + struct.pack(">I", index)
                        try:
                            plaintext = aes.decrypt(
                                nonce, frame, _aad_chunk(file_id, index, final))
                        except InvalidTag as exc:
                            raise VaultTamperError(
                                f"Vault file '{entry_name}' failed authentication "
                                f"at chunk {index} — tampered or corrupt. "
                                "No plaintext was written.") from exc
                        out.write(plaintext)
                        sha.update(plaintext)
                        size += len(plaintext)
                        index += 1
                        if final:
                            break
                        frame = nxt
                    out.flush()
                    os.fsync(out.fileno())
                if size != entry["size"] or sha.hexdigest() != entry.get("sha256"):
                    raise VaultTamperError(
                        f"Vault file '{entry_name}' size/hash mismatch — corrupt.")
                if "chunk_count" in entry and index != entry["chunk_count"]:
                    raise VaultTamperError(
                        f"Vault file '{entry_name}' chunk count mismatch — corrupt.")
                # Atomic no-overwrite publish: link(2) fails with
                # EEXIST if dest appeared (file or planted symlink)
                # after the early lexists check, unlike replace()
                # which would silently overwrite it. Temp and dest
                # are in the same directory, so link always works
                # on the same filesystem; dest keeps temp's 0600.
                try:
                    os.link(tmp, dest)
                except FileExistsError as exc:
                    raise VaultError(
                        f"Destination already exists: {dest}. "
                        "Move/delete it first; vault never overwrites."
                    ) from exc
                os.unlink(tmp)
                _fsync_dir(dest_dir_path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            return str(dest)

    @staticmethod
    def _read_frame(inp) -> bytes | None:
        header = inp.read(4)
        if header == b"":
            return None
        if len(header) != 4:
            raise VaultTamperError("Vault data file is truncated.")
        (ct_len,) = struct.unpack(">I", header)
        if ct_len < _TAG_LEN or ct_len > CHUNK_SIZE + _TAG_LEN:
            raise VaultTamperError("Vault data file has an invalid chunk length.")
        ct = inp.read(ct_len)
        if len(ct) != ct_len:
            raise VaultTamperError("Vault data file is truncated.")
        return ct

    def delete(self, name) -> dict:
        with self._lock:
            self._require_unlocked_locked()
            entry_name = _validate_name(name)
            entry = self._find_entry_locked(entry_name)
            if entry is None:
                raise VaultError(f"'{entry_name}' is not in the vault.")
            self._index["files"].remove(entry)
            try:
                self._save_index_locked()
            except BaseException:
                self._index["files"].append(entry)
                raise
            try:
                fid = entry["file_id"]
                if isinstance(fid, str) and len(fid) == 32 and \
                        all(c in "0123456789abcdef" for c in fid):
                    (self._dir / f"{fid}.dat").unlink()
            except OSError:
                pass  # orphan ciphertext blob is harmless
            return {"deleted": entry_name}

    # ---- convenience for voice-stored text / API keys
    def put_bytes(self, name, data: bytes) -> dict:
        """Store raw bytes/text under a name (e.g. an API key Mirza dictates).

        Caller must never log/speak the contents back unless Mirza asks.
        """
        if isinstance(data, str):
            data = data.encode("utf-8")
        entry_name = _validate_name(name)
        with tempfile.TemporaryDirectory(prefix="grim-vault-") as td:
            # mkstemp creates the file 0600 atomically (O_EXCL): the
            # plaintext secret never exists at a predictable path or
            # with umask permissions, even briefly.
            fd, tmp_name = tempfile.mkstemp(dir=td, prefix=".grim-put-")
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                    fh.flush()
                    os.fsync(fh.fileno())
                return self.put(Path(tmp_name), name=entry_name)
            finally:
                # Overwrite the plaintext temp before unlinking
                # (best-effort; it was 0600 mkstemp in a private dir).
                try:
                    sz = os.path.getsize(tmp_name)
                    with open(tmp_name, "r+b") as fh:
                        fh.write(secrets.token_bytes(sz))
                        fh.flush()
                        os.fsync(fh.fileno())
                except OSError:
                    pass
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass

    def get_bytes(self, name) -> bytes:
        """Return decrypted bytes. Caller must never log them."""
        with tempfile.TemporaryDirectory(prefix="grim-vault-") as td:
            out = self.get(name, td)
            return Path(out).read_bytes()

    # ---- fingerprint recovery (fprintd; Dell Latitude 5421 later)
    # Storage honesty: fprintd gives a yes/no match, no secret, so
    # fingerprint unlock needs a recovery key stored somewhere local.
    # Plaintext beside the vault (the old behaviour) means anyone who
    # copies the vault folder opens it with NO fingerprint/password.
    # When /etc/machine-id is available the stored key is AES-GCM
    # wrapped under a machine-id-derived key: a copied vault folder
    # alone is useless, but a process running as Mirza can read both
    # files, so this is still weaker than the password — it only
    # removes the "backup/copy = full compromise" failure. Without a
    # machine-id we fall back to plaintext and say so loudly in the
    # enroll result, status(), and the CLI. Legacy plaintext
    # enrollments keep working and are flagged in status().
    _FP_WARNING_MACHINE = (
        "WARNING: fingerprint unlock is a convenience gate weaker than "
        "the password. The recovery key is stored machine-bound beside "
        "the vault (recovery.key, 0600): a copied vault folder alone "
        "cannot open it, but any process running as you can read "
        "recovery.key + /etc/machine-id and bypass the fingerprint. "
        "Keep the password strong; disable fingerprint if that risk "
        "matters.")
    _FP_WARNING_PLAINTEXT = (
        "WARNING: no /etc/machine-id available, so the fingerprint "
        "recovery key is stored in PLAINTEXT beside the vault "
        "(recovery.key, 0600). Anyone who can read/copy the vault "
        "folder can open the vault with NO fingerprint and NO "
        "password. Fingerprint unlock is then only a UI gate. "
        "Strongly consider not using it on this machine.")

    @staticmethod
    def _machine_id() -> bytes | None:
        for cand in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                raw = Path(cand).read_text("ascii").strip()
            except OSError:
                continue
            if len(raw) >= 16 and all(c in "0123456789abcdef" for c in raw.lower()):
                return raw.lower().encode("ascii")
        return None

    @classmethod
    def _fp_storage_key(cls) -> bytes | None:
        mid = cls._machine_id()
        if mid is None:
            return None
        return hashlib.sha256(
            b"grim-fingerprint-storage-v1:" + mid).digest()

    def _store_fp_recovery_key(self, recovery_key: bytes) -> str:
        """Write recovery.key; returns storage kind for the header."""
        storage_key = self._fp_storage_key()
        if storage_key is not None:
            nonce = secrets.token_bytes(12)
            blob = nonce + AESGCM(storage_key).encrypt(
                nonce, recovery_key, b"grim-fingerprint-recovery-storage-v1")
            _atomic_write(self._recovery_path,
                          _b64e(blob).encode("ascii"))
            return "machine-bound-v1"
        _atomic_write(self._recovery_path,
                      _b64e(recovery_key).encode("ascii"))
        return "plaintext-v1"

    def _load_fp_recovery_key(self, storage: str) -> bytes:
        """Read+validate recovery.key (symlink/regular/nlink/mode/
        owner enforced) and unwrap per its storage kind."""
        import stat as _stat
        try:
            st = self._recovery_path.lstat()
        except OSError as exc:
            raise VaultTamperError(
                "Fingerprint recovery key file is missing/corrupt.") from exc
        if _stat.S_ISLNK(st.st_mode) or not _stat.S_ISREG(st.st_mode) \
                or st.st_nlink != 1 or (st.st_mode & 0o077) != 0 \
                or (hasattr(os, "geteuid") and st.st_uid != os.geteuid()):
            raise VaultTamperError(
                "Fingerprint recovery key file is a symlink, hard-"
                "linked, loosely permissioned, or not owned by you. "
                "Refusing fingerprint unlock; use the password and "
                "re-enroll.")
        raw = _b64d(self._recovery_path.read_text("ascii").strip())
        if storage == "machine-bound-v1":
            storage_key = self._fp_storage_key()
            if storage_key is None or len(raw) < 12 + _TAG_LEN:
                raise VaultTamperError(
                    "Fingerprint recovery key is machine-bound but "
                    "this machine-id is unavailable/different. Use "
                    "the password and re-enroll fingerprint.")
            try:
                return AESGCM(storage_key).decrypt(
                    raw[:12], raw[12:],
                    b"grim-fingerprint-recovery-storage-v1")
            except InvalidTag as exc:
                raise VaultTamperError(
                    "Fingerprint recovery key failed machine-bound "
                    "unwrap (different machine or tampered). Use the "
                    "password and re-enroll.") from exc
        return raw  # plaintext-v1 / legacy
    @staticmethod
    def _fprintd_check_enrolled() -> None:
        if shutil.which("fprintd-list") is None or shutil.which("fprintd-verify") is None:
            raise VaultError(
                "Fingerprint tools (fprintd) are not installed/found. Install "
                "fprintd + libpam-fprintd on Zorin, enroll a finger first "
                "(fprintd-enroll), then try again.")
        user = getpass.getuser()
        try:
            proc = subprocess.run(["fprintd-list", user], capture_output=True,
                                  text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise VaultError(f"Could not run fprintd-list: {exc}") from exc
        output = (proc.stdout + proc.stderr).lower()
        if proc.returncode != 0 or "no fingers enrolled" in output \
                or "has no fingers" in output or "no devices" in output:
            raise VaultError(
                "No fingerprint is enrolled for this user (or no reader found). "
                "Run fprintd-enroll on Zorin first, then enroll in the vault.")

    @staticmethod
    def _fprintd_verify() -> None:
        user = getpass.getuser()
        try:
            proc = subprocess.run(["fprintd-verify", user], capture_output=True,
                                  text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise VaultError(f"Fingerprint verification could not run: {exc}") from exc
        output = (proc.stdout + proc.stderr).lower()
        if proc.returncode != 0 or "verify-match" not in output:
            raise VaultError("Fingerprint verification failed or was cancelled.")

    def enroll_fingerprint(self) -> dict:
        """Enable fingerprint unlock. Requires unlocked vault + live verify.

        Generates a random recovery key, wraps the master key with it, and
        stores the recovery key in recovery.key (0600) inside the vault dir,
        machine-bound wrapped when /etc/machine-id exists, plaintext only
        as a flagged fallback. HONEST LIMIT: the fingerprint is a
        local-auth convenience gate, weaker than the password — anyone who
        can read recovery.key as Mirza's user could bypass the fingerprint.
        The returned warning states exactly which storage was used.
        """
        with self._lock:
            self._require_unlocked_locked()
            self._fprintd_check_enrolled()
            self._fprintd_verify()          # only a live match enables this
            recovery_key = secrets.token_bytes(_KEY_LEN)
            header = self._read_header()
            storage = self._store_fp_recovery_key(recovery_key)
            header["fingerprint"] = {
                "wrapped_master_recovery": _wrap_key(
                    recovery_key, bytes(self._master), _AAD_RECOVERY),
                "recovery_file": "recovery.key",
                "storage": storage,
                "enrolled_at": time.time(),
            }
            try:
                self._write_header(header)
            except BaseException:
                try:
                    self._recovery_path.unlink()
                except OSError:
                    pass
                raise
            warning = (self._FP_WARNING_MACHINE
                       if storage == "machine-bound-v1"
                       else self._FP_WARNING_PLAINTEXT)
            warnings.warn(warning, stacklevel=2)
            return {"fingerprint_enrolled": True,
                    "recovery_storage": storage,
                    "warning": warning}

    def unlock_fingerprint(self) -> bool:
        """Unlock via live fingerprint verify. Clear error if unavailable."""
        with self._lock:
            if self._master is not None:
                self._touch_locked()
                return True
            if not self.is_setup():
                raise VaultNotSetupError("Vault is not set up yet. Run setup first.")
            header = self._read_header()
            fingerprint = header.get("fingerprint")
            if not fingerprint:
                raise VaultError(
                    "Fingerprint unlock is not enrolled in the vault. Unlock "
                    "with the password, then run enroll-fingerprint.")
            self._check_lockout()
            self._fprintd_check_enrolled()
            try:
                self._fprintd_verify()      # recovery key used ONLY after this
            except VaultError:
                # A failed fingerprint is a failed unlock: it counts
                # toward the same delay/lockout as a wrong password,
                # so the finger cannot be brute-forced around it.
                self._fail_delay(self._record_failure())
                raise
            try:
                recovery_key = self._load_fp_recovery_key(
                    fingerprint.get("storage", "plaintext-v1"))
                master = _unwrap_key(recovery_key,
                                     fingerprint["wrapped_master_recovery"],
                                     _AAD_RECOVERY)
            except VaultTamperError:
                self._fail_delay(self._record_failure())
                raise
            except Exception as exc:
                self._fail_delay(self._record_failure())
                raise VaultTamperError("Fingerprint recovery key file is missing/corrupt.") from exc
            self._open_session_locked(master)
            return True

    def disable_fingerprint(self) -> dict:
        """Remove fingerprint recovery (requires unlocked vault)."""
        with self._lock:
            self._require_unlocked_locked()
            header = self._read_header()
            header["fingerprint"] = None
            self._write_header(header)
            try:
                self._recovery_path.unlink()
            except OSError:
                pass
            return {"fingerprint_enrolled": False}


# ---------------------------------------------------------------- module API
_default: Vault | None = None
_default_lock = threading.Lock()


def _vault() -> Vault:
    """Default vault singleton; re-created if GRIM_VAULT_DIR changes."""
    global _default
    with _default_lock:
        wanted = _default_vault_dir()
        if _default is None or _default.vault_dir != wanted:
            if _default is not None:
                _default.lock()
            _default = Vault(wanted)
        return _default


def is_setup() -> bool:
    return _vault().is_setup()


def setup(password, via_voice: bool = False, with_recovery_key: bool = True,
          force: bool = False) -> dict:
    return _vault().setup(password, via_voice=via_voice,
                          with_recovery_key=with_recovery_key, force=force)

def unlock_recovery_key(recovery_key) -> bool:
    return _vault().unlock_recovery_key(recovery_key)

def regenerate_recovery_key() -> dict:
    return _vault().regenerate_recovery_key()

def disable_recovery_key() -> dict:
    return _vault().disable_recovery_key()


def setup_via_voice(password) -> dict:
    return _vault().setup_via_voice(password)


def unlock(password) -> bool:
    return _vault().unlock(password)


def lock() -> None:
    _vault().lock()


def status() -> dict:
    return _vault().status()


def put(path, name=None, secure_delete_original: bool = False) -> dict:
    return _vault().put(path, name=name,
                        secure_delete_original=secure_delete_original)


def get(name, dest_dir) -> str:
    return _vault().get(name, dest_dir)


def list() -> builtins.list:  # noqa: A001 - required API name
    return _vault().list()


def delete(name) -> dict:
    return _vault().delete(name)


def change_password(old_password, new_password) -> dict:
    return _vault().change_password(old_password, new_password)


def enroll_fingerprint() -> dict:
    return _vault().enroll_fingerprint()


def unlock_fingerprint() -> bool:
    return _vault().unlock_fingerprint()


def disable_fingerprint() -> dict:
    return _vault().disable_fingerprint()


def put_bytes(name, data) -> dict:
    return _vault().put_bytes(name, data)


def get_bytes(name) -> bytes:
    return _vault().get_bytes(name)


# ---------------------------------------------------------------- CLI
def _prompt_unlock(vault: Vault) -> bool:
    if vault.status()["unlocked"]:
        return True
    password = getpass.getpass("Vault master password: ")
    return vault.unlock(password)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="vault.py", description="Grim Secret Vault")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_setup = sub.add_parser("setup", help="first-run setup (typed hidden password prompt)")
    p_setup.add_argument("--no-recovery-key", action="store_true",
                         help="decline the offline recovery key (not recommended)")
    p_setup.add_argument("--force", action="store_true",
                         help="DESTROY any existing vault artifacts and "
                              "set up fresh (all stored files are lost)")
    sub.add_parser("unlock-recovery", help="unlock with offline recovery key (check only)")
    sub.add_parser("recovery-key-new", help="generate a new recovery key (password prompt)")
    sub.add_parser("unlock-check", help="check a password unlocks the vault")
    p_put = sub.add_parser("put", help="encrypt a file into the vault")
    p_put.add_argument("path")
    p_put.add_argument("--name", default=None)
    p_put.add_argument("--secure-delete", action="store_true",
                       help="overwrite+delete the original after storing")
    p_get = sub.add_parser("get", help="decrypt a vault file to a folder")
    p_get.add_argument("name")
    p_get.add_argument("dest_dir")
    sub.add_parser("list", help="list vault files (prompts for password)")
    p_del = sub.add_parser("delete", help="delete a vault file")
    p_del.add_argument("name")
    sub.add_parser("status", help="vault status (no password needed)")
    sub.add_parser("enroll-fingerprint", help="enable fingerprint unlock (live verify)")
    sub.add_parser("lock", help="lock (in-process; CLI sessions do not persist)")
    args = parser.parse_args(argv)
    vault = _vault()
    try:
        if args.cmd == "setup":
            if vault.is_setup() and not args.force:
                print("Vault is already set up. Use --force only to "
                      "DESTROY it and start fresh.", file=sys.stderr)
                return 1
            if args.force:
                print("WARNING: --force destroys the existing vault "
                      "and every file in it.")
            print("Choose a LONG passphrase (16+ characters). A short password "
                  "can be brute-forced offline despite Argon2id.")
            print("If you forget it and fingerprint recovery is not enrolled, "
                  "the vault is unrecoverable by design.")
            password = getpass.getpass("New vault master password: ")
            confirm = getpass.getpass("Confirm vault master password: ")
            if password != confirm:
                print("Passwords do not match. Nothing was set up.", file=sys.stderr)
                return 1
            result = vault.setup(password,
                                 with_recovery_key=not args.no_recovery_key,
                                 force=args.force)
            if result.get("warning"):
                print(result["warning"])
            print(f"Vault created at {result['vault_dir']} (locked).")
            if result.get("recovery_key"):
                print("\n=== OFFLINE RECOVERY KEY (shown ONCE) ===")
                print(result["recovery_key"])
                print("Write it on paper / store offline. Anyone with this key "
                      "opens the vault. It is NOT stored anywhere.\n")
                input("Press Enter after you have saved it offline... ")
        elif args.cmd == "unlock-recovery":
            key = getpass.getpass("Offline recovery key: ")
            if vault.unlock_recovery_key(key):
                print("Unlocked OK with recovery key."); vault.lock()
            else:
                print("Wrong recovery key.", file=sys.stderr); return 1
        elif args.cmd == "recovery-key-new":
            if not _prompt_unlock(vault):
                print("Wrong password.", file=sys.stderr); return 1
            print("=== NEW OFFLINE RECOVERY KEY (shown ONCE, old key dead) ===")
            print(vault.regenerate_recovery_key()["recovery_key"])
            input("Press Enter after you have saved it offline... ")
            vault.lock()
        elif args.cmd == "unlock-check":
            if _prompt_unlock(vault):
                print("Unlocked OK.")
                vault.lock()
            else:
                print("Wrong password.", file=sys.stderr)
                return 1
        elif args.cmd == "put":
            if not _prompt_unlock(vault):
                print("Wrong password.", file=sys.stderr)
                return 1
            result = vault.put(args.path, name=args.name,
                               secure_delete_original=args.secure_delete)
            print(f"Stored '{result['name']}' ({result['size']} bytes).")
            vault.lock()
        elif args.cmd == "get":
            if not _prompt_unlock(vault):
                print("Wrong password.", file=sys.stderr)
                return 1
            print(vault.get(args.name, args.dest_dir))
            vault.lock()
        elif args.cmd == "list":
            if not _prompt_unlock(vault):
                print("Wrong password.", file=sys.stderr)
                return 1
            for entry in vault.list():
                print(f"{entry['name']}\t{entry['size']} bytes\t{entry['type']}")
            vault.lock()
        elif args.cmd == "delete":
            if not _prompt_unlock(vault):
                print("Wrong password.", file=sys.stderr)
                return 1
            vault.delete(args.name)
            print(f"Deleted '{args.name}'.")
            vault.lock()
        elif args.cmd == "status":
            print(json.dumps(vault.status(), indent=2))
        elif args.cmd == "enroll-fingerprint":
            print(Vault._FP_WARNING_MACHINE)
            print(Vault._FP_WARNING_PLAINTEXT)
            try:
                ack = input("Type ENABLE to enroll fingerprint unlock "
                            "with that risk understood: ")
            except EOFError:
                print("Aborted; fingerprint not enrolled.", file=sys.stderr)
                return 1
            if ack.strip() != "ENABLE":
                print("Aborted; fingerprint not enrolled.", file=sys.stderr)
                return 1
            if not _prompt_unlock(vault):
                print("Wrong password.", file=sys.stderr)
                return 1
            result = vault.enroll_fingerprint()
            print("Fingerprint unlock enrolled "
                  f"(recovery storage: {result['recovery_storage']}).")
            print(result["warning"])
            vault.lock()
        elif args.cmd == "lock":
            vault.lock()
            print("Locked. Note: CLI processes do not keep a session; this "
                  "locks only this process. To lock a running Grim, say "
                  "'Grim, lock the vault'.")
        return 0
    except VaultError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
