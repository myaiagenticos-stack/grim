#!/usr/bin/env python3
"""Standalone tests for vault.py. Run:  python3 test_vault.py
Needs: pip install argon2-cffi cryptography
Uses a temp vault dir; never touches the real vault. Prints PASS lines.
Note: Argon2id (256 MiB, iter 3) makes each unlock ~1s by design.
"""
import hashlib
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

# Fast failure delay / short lockout for tests only (defaults are 1s / 300s).
os.environ.setdefault("GRIM_VAULT_FAIL_DELAY_BASE", "0.01")
os.environ.setdefault("GRIM_VAULT_LOCKOUT_SECONDS", "3")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    from hands import vault as vault_mod
    from hands.vault import Vault, VaultError, VaultLockedError, VaultLockoutError, VaultTamperError
except ImportError as _e:
    import unittest as _ut
    raise _ut.SkipTest(f"argon2/cryptography absent (env): {_e}")

PASSWORD = "correct horse battery staple vault test"
NEW_PASSWORD = "a totally different long passphrase 42"
SECRET_NAME = "TOPSECRET-api-keys-xyz.txt"
SECRET_MARKER = b"sk-ULTRA-SECRET-MARKER-1234567890"


def check(label, condition):
    if not condition:
        raise AssertionError(f"FAIL: {label}")
    print(f"PASS: {label}")


def expect_raises(label, exc_types, fn):
    try:
        fn()
    except exc_types:
        print(f"PASS: {label}")
        return
    raise AssertionError(f"FAIL: {label} (no exception raised)")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main():
    tmp = Path(tempfile.mkdtemp(prefix="grim-vault-test-"))
    try:
        vault_dir = tmp / "vault"
        work = tmp / "work"
        out = tmp / "out"
        work.mkdir()
        out.mkdir()
        v = Vault(vault_dir)

        # --- setup / locked state
        check("not setup initially", not v.is_setup())
        result = v.setup(PASSWORD)
        check("setup creates vault", v.is_setup() and result["setup"])
        check("setup leaves vault locked", not v.status()["unlocked"])
        check("vault dir mode 0700", (vault_dir.stat().st_mode & 0o777) == 0o700)
        expect_raises("second setup refused", VaultError, lambda: v.setup(PASSWORD))
        expect_raises("put while locked blocked", VaultLockedError,
                      lambda: v.put(__file__))
        expect_raises("list while locked blocked", VaultLockedError, v.list)

        # --- wrong / right password
        check("wrong password returns False", v.unlock("wrong password here") is False)
        check("still locked after wrong password", not v.status()["unlocked"])
        check("correct password unlocks", v.unlock(PASSWORD) is True)
        check("status unlocked + empty", v.status()["unlocked"]
              and v.status()["file_count"] == 0)

        # --- roundtrip: text, binary, empty, 50MB
        text_file = work / SECRET_NAME
        text_file.write_bytes(b"my api key: " + SECRET_MARKER + b"\n")
        v.put(text_file)
        binary_file = work / "blob.bin"
        binary_file.write_bytes(os.urandom(123456))
        v.put(binary_file)
        empty_file = work / "empty.md"
        empty_file.write_bytes(b"")
        v.put(empty_file)
        big_file = work / "big.pdf"
        with open(big_file, "wb") as fh:
            remaining = 50 * 1024 * 1024
            while remaining:
                block = os.urandom(min(1024 * 1024, remaining))
                fh.write(block)
                remaining -= len(block)
        big_sha = sha256(big_file)
        v.put(big_file)
        check("list shows 4 files", len(v.list()) == 4)
        names = {e["name"] for e in v.list()}
        check("list names correct", names == {SECRET_NAME, "blob.bin", "empty.md", "big.pdf"})

        got_text = Path(v.get(SECRET_NAME, out))
        check("text roundtrip", SECRET_MARKER in got_text.read_bytes())
        got_big = Path(v.get("big.pdf", out))
        check("50MB roundtrip sha256 match", sha256(got_big) == big_sha)
        got_empty = Path(v.get("empty.md", out))
        check("empty file roundtrip", got_empty.read_bytes() == b"")
        expect_raises("get refuses overwrite", VaultError,
                      lambda: v.get(SECRET_NAME, out))

        # --- duplicate name refused (documented behaviour)
        expect_raises("duplicate name refused", VaultError, lambda: v.put(text_file))

        # --- secure delete original
        disposable = work / "disposable.txt"
        disposable.write_text("delete me after storing")
        v.put(disposable, secure_delete_original=True)
        check("secure_delete_original removes source", not disposable.exists())

        # --- put_bytes / get_bytes (API keys dictated by voice)
        v.put_bytes("voice-key.txt", SECRET_MARKER)
        check("put_bytes/get_bytes roundtrip", v.get_bytes("voice-key.txt") == SECRET_MARKER)

        # --- no plaintext names/content in raw vault bytes
        raw = b""
        for p in vault_dir.iterdir():
            if p.is_file():
                check(f"vault file {p.name} mode 0600",
                      (p.stat().st_mode & 0o777) == 0o600)
                raw += p.read_bytes()
        check("secret filename not in raw vault bytes",
              SECRET_NAME.encode() not in raw and b"voice-key" not in raw)
        check("secret content not in raw vault bytes", SECRET_MARKER not in raw)

        # --- delete
        v.delete("blob.bin")
        check("delete removes entry", "blob.bin" not in {e["name"] for e in v.list()})
        expect_raises("get deleted file fails", VaultError,
                      lambda: v.get("blob.bin", tmp / "out2"))

        # --- tamper chunk: fail loud, no partial plaintext
        victim = work / "victim.txt"
        victim.write_bytes(os.urandom(3000))
        entry = v.put(victim)
        data_path = vault_dir / f"{entry['file_id']}.dat"
        blob = bytearray(data_path.read_bytes())
        blob[len(blob) // 2] ^= 0xFF
        data_path.write_bytes(bytes(blob))
        tamper_out = tmp / "tamper-out"
        expect_raises("tampered chunk fails loud", VaultTamperError,
                      lambda: v.get("victim.txt", tamper_out))
        check("no partial plaintext after tamper",
              not (tamper_out / "victim.txt").exists()
              and list(tamper_out.iterdir()) == [])
        v.delete("victim.txt")

        # --- lock blocks ops
        v.lock()
        check("lock() locks", not v.status()["unlocked"])
        expect_raises("list after lock blocked", VaultLockedError, v.list)
        expect_raises("get after lock blocked", VaultLockedError,
                      lambda: v.get(SECRET_NAME, tmp / "out3"))
        expect_raises("delete after lock blocked", VaultLockedError,
                      lambda: v.delete(SECRET_NAME))

        # --- change password
        expect_raises("change_password wrong old fails", VaultError,
                      lambda: v.change_password("not the old password", NEW_PASSWORD))
        v.change_password(PASSWORD, NEW_PASSWORD)
        print("PASS: change_password succeeds")
        check("old password no longer unlocks", v.unlock(PASSWORD) is False)
        check("new password unlocks", v.unlock(NEW_PASSWORD) is True)
        check("files survive password change",
              SECRET_NAME in {e["name"] for e in v.list()})
        v.lock()

        # --- tampered index fails loud at unlock, stays locked
        index_path = vault_dir / "index.enc"
        index_backup = index_path.read_bytes()
        tampered = bytearray(index_backup)
        tampered[-1] ^= 0xFF
        index_path.write_bytes(bytes(tampered))
        expect_raises("tampered index fails loud", VaultTamperError,
                      lambda: v.unlock(NEW_PASSWORD))
        check("still locked after index tamper", not v.status()["unlocked"])
        index_path.write_bytes(index_backup)
        check("restored index unlocks", v.unlock(NEW_PASSWORD) is True)
        v.lock()

        # --- auto-lock (short timer)
        os.environ["GRIM_VAULT_AUTOLOCK"] = "1"
        try:
            check("unlock for auto-lock test", v.unlock(NEW_PASSWORD) is True)
            time.sleep(1.4)
            check("auto-lock after timeout", not v.status()["unlocked"])
            expect_raises("ops blocked after auto-lock", VaultLockedError, v.list)
        finally:
            os.environ.pop("GRIM_VAULT_AUTOLOCK", None)

        # --- lockout after 5 fails
        for i in range(5):
            check(f"wrong unlock {i + 1}/5 returns False",
                  v.unlock("definitely wrong password") is False)
        expect_raises("lockout blocks even correct password", VaultLockoutError,
                      lambda: v.unlock(NEW_PASSWORD))
        time.sleep(3.2)  # GRIM_VAULT_LOCKOUT_SECONDS=3 in tests
        check("unlock works after lockout expires", v.unlock(NEW_PASSWORD) is True)

        # --- fingerprint absent / not enrolled: graceful clear error, no fake success
        if shutil.which("fprintd-verify") is None:
            v.lock()
            expect_raises("unlock_fingerprint without fprintd errors clearly",
                          VaultError, v.unlock_fingerprint)
            check("unlock for fingerprint enroll test", v.unlock(NEW_PASSWORD) is True)
            expect_raises("enroll_fingerprint without fprintd errors clearly",
                          VaultError, v.enroll_fingerprint)
            check("fingerprint not falsely enrolled",
                  not v.status()["fingerprint_enrolled"])
        else:
            print("PASS: fingerprint absent test skipped (fprintd present on this "
                  "machine; would need a live finger)")

        # --- module-level API smoke (env dir override)
        os.environ["GRIM_VAULT_DIR"] = str(tmp / "module-vault")
        try:
            check("module is_setup False", vault_mod.is_setup() is False)
            vault_mod.setup(PASSWORD)
            check("module unlock", vault_mod.unlock(PASSWORD) is True)
            vault_mod.put_bytes("module.txt", b"module api")
            check("module list/get_bytes",
                  vault_mod.get_bytes("module.txt") == b"module api")
            vault_mod.lock()
            check("module lock", vault_mod.status()["unlocked"] is False)
        finally:
            os.environ.pop("GRIM_VAULT_DIR", None)


        # --- offline recovery key
        rv = Vault(tmp / "recovery-vault")
        res = rv.setup(PASSWORD)
        rk = res.get("recovery_key", "")
        check("setup returns recovery key once", rk.startswith("GRIM-") and len(rk) > 40)
        check("status recovery enabled", rv.status()["recovery_key_enabled"] is True)
        check("recovery key not stored in vault files",
              all(rk.encode() not in f.read_bytes()
                  for f in (tmp / "recovery-vault").rglob("*") if f.is_file()))
        check("wrong recovery key fails",
              rv.unlock_recovery_key("GRIM-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA") is False)
        check("recovery key unlocks (messy format ok)",
              rv.unlock_recovery_key(rk.lower().replace("-", " ")) is True)
        rv.put_bytes("rk.txt", b"via recovery")
        rv.lock()
        check("password still unlocks after recovery use", rv.unlock(PASSWORD) is True)
        new_rk = rv.regenerate_recovery_key()["recovery_key"]
        rv.lock()
        check("old recovery key dead after regen", rv.unlock_recovery_key(rk) is False)
        check("new recovery key unlocks", rv.unlock_recovery_key(new_rk) is True)
        rv.disable_recovery_key(); rv.lock()
        expect_raises("disabled recovery key refused", VaultError,
                      lambda: rv.unlock_recovery_key(new_rk))
        nv = Vault(tmp / "no-recovery-vault")
        res2 = nv.setup(PASSWORD, with_recovery_key=False)
        check("declined recovery key: none returned/enabled",
              "recovery_key" not in res2 and nv.status()["recovery_key_enabled"] is False)

        # --- FIX ROUND D: symlink / KDF bounds+delay / corrupt lockout /
        # unlock-while-unlocked verify / status corrupt guard
        dv = Vault(tmp / "round-d-vault")
        dres = dv.setup(PASSWORD)
        drk = dres["recovery_key"]
        check("round-d unlock", dv.unlock(PASSWORD) is True)
        check("unlock while unlocked: wrong password explicit False",
              dv.unlock("wrong password here") is False)
        check("unlock while unlocked: correct password True",
              dv.unlock(PASSWORD) is True)
        check("recovery while unlocked: wrong key explicit False",
              dv.unlock_recovery_key(
                  "GRIM-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA") is False)
        check("recovery while unlocked: correct key True",
              dv.unlock_recovery_key(drk) is True)
        target = work / "real-target.txt"
        target.write_text("do not overwrite me")
        link = work / "link.txt"
        link.symlink_to(target)
        expect_raises("secure_delete symlink refused", VaultError,
                      lambda: dv.put(link, secure_delete_original=True))
        check("symlink target intact + link intact",
              target.read_text() == "do not overwrite me" and link.is_symlink())
        check("symlink put was not stored",
              "link.txt" not in {e["name"] for e in dv.list()})
        dv.lock()
        # change_password: tampered KDF bounds refused, wrong old delayed
        import json as _json
        header_path = tmp / "round-d-vault" / "header.json"
        header_backup = header_path.read_bytes()
        hdr = _json.loads(header_backup)
        hdr["kdf"]["memory_kib"] = 999999999
        header_path.write_text(_json.dumps(hdr))
        expect_raises("change_password KDF bounds enforced",
                      VaultTamperError,
                      lambda: dv.change_password(PASSWORD, NEW_PASSWORD))
        expect_raises("unlock KDF bounds enforced", VaultTamperError,
                      lambda: dv.unlock(PASSWORD))
        header_path.write_bytes(header_backup)
        os.environ["GRIM_VAULT_FAIL_DELAY_BASE"] = "0.3"
        try:
            t0 = time.time()
            expect_raises("change_password wrong old (delay test)",
                          VaultError,
                          lambda: dv.change_password(
                              "not the old password", NEW_PASSWORD))
            check("change_password failure is delayed",
                  time.time() - t0 >= 0.3)
        finally:
            os.environ["GRIM_VAULT_FAIL_DELAY_BASE"] = "0.01"
        # corrupt attempts.json fails CLOSED, status does not raise
        (tmp / "round-d-vault" / "attempts.json").write_text("{corrupt!!")
        expect_raises("corrupt lockout file fails closed",
                      VaultTamperError, lambda: dv.unlock(PASSWORD))
        st = dv.status()
        check("status corrupt guard (attempts)",
              st["corrupt"] is True and st["setup"] is True
              and st["fail_count"] is None)
        (tmp / "round-d-vault" / "attempts.json").write_text(
            '{"fail_count": 0, "last_fail_ts": 0, "lockout_until": 0}')
        header_path.write_text("{not json")
        st = dv.status()
        check("status corrupt guard (header)",
              st["corrupt"] is True and st["recovery_key_enabled"] is False)
        header_path.write_bytes(header_backup)
        check("vault healthy again after restore",
              dv.status()["corrupt"] is False
              and dv.unlock(PASSWORD) is True)
        dv.lock()

        v.lock()
        print("ALL PASS")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
