"""Chief Fix E regressions: files_hands / vault / converter hardening.

Run: python3 -m unittest tests.test_chief_files -v   (temp HOME)
Vault tests need argon2-cffi + cryptography; they skip if absent.
"""
import gzip
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hands import converter as C
from hands import files_hands as F

try:
    from hands import vault as V
    # A stub hands.vault injected by another suite (no Vault class)
    # is not the real vault: treat as deps absent and skip.
    HAVE_VAULT = hasattr(V, "Vault")
except ImportError:
    HAVE_VAULT = False


class TempHome(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        for d in ("Desktop", "Downloads", "Documents", "Pictures",
                  "Music", "Videos"):
            (self.home / d).mkdir(parents=True, exist_ok=True)
        env = mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "GRIM_CONVERTER_NO_HEAL": "1",
            "GRIM_VAULT_FAIL_DELAY_BASE": "0",
            "GRIM_VAULT_LOCKOUT_SECONDS": "60",
        })
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self._tmp.cleanup)
        F._EMPTY_TRASH_PENDING.clear()


class TestHardlinkAndSecrets(TempHome):
    def _secret_alias(self):
        ssh = self.home / ".ssh"
        ssh.mkdir()
        key = ssh / "id_rsa"
        key.write_text("PRIVATE KEY MATERIAL")
        alias = self.home / "Desktop" / "notes.txt"
        os.link(key, alias)
        return key, alias

    def test_hardlink_alias_refused_everywhere(self):
        key, alias = self._secret_alias()
        self.assertIn("BLOCKED", F.action("copy", "Desktop/notes.txt",
                                          "Downloads"))
        self.assertFalse((self.home / "Downloads" / "notes.txt").exists())
        self.assertIn("hard-linked", F.copy_many("Desktop/notes.txt",
                                                 "Downloads", 1))
        self.assertIn("hard-linked", F.write_file("Desktop/notes.txt",
                                                  "overwrite"))
        self.assertEqual(key.read_text(), "PRIVATE KEY MATERIAL")
        self.assertIn("hard-linked", F.action(
            "zip_make", "Desktop/notes.txt", "Desktop/n.zip"))
        self.assertFalse((self.home / "Desktop" / "n.zip").exists())
        self.assertIn("hard-linked", F.action("open", "Desktop/notes.txt"))
        # folder copy containing a hardlink refuses before writing
        folder = self.home / "Desktop" / "proj"
        folder.mkdir()
        os.link(key, folder / "inner.txt")
        self.assertIn("hard-linked", F.action("copy", "Desktop/proj",
                                              "Downloads"))
        self.assertFalse((self.home / "Downloads" / "proj").exists())
        # info is metadata-only: allowed, but flags the hardlink
        self.assertIn("hard-linked x", F.action("info",
                                                 "Desktop/notes.txt"))

    def test_hardlinked_zip_not_read(self):
        src = self.home / "Desktop" / "a.txt"
        src.write_text("hi")
        with zipfile.ZipFile(self.home / "Desktop" / "a.zip", "w") as z:
            z.writestr("a.txt", "hi")
        os.link(self.home / "Desktop" / "a.zip",
                self.home / "Desktop" / "b.zip")
        self.assertIn("hard-linked", F.action("zip_read",
                                              "Desktop/a.zip", "a.txt"))
        self.assertIn("hard-linked", F.action("zip_list", "Desktop/a.zip"))
        self.assertIn("hard-linked", F.action("unzip", "Desktop/a.zip",
                                              "Downloads"))

    def test_secret_basenames_protected_anywhere(self):
        for name in ("id_rsa", "credentials", "credentials.json",
                     "id_ed25519"):
            self.assertIn("BLOCKED", F.write_file(f"Desktop/{name}", "x"),
                          name)
            (self.home / "Desktop" / name).write_text("secret")
            self.assertIn("BLOCKED", F.action("copy", f"Desktop/{name}",
                                              "Downloads"), name)
            self.assertIn("BLOCKED", F.action("open", f"Desktop/{name}"),
                          name)
        # public key stays usable
        self.assertIn("Wrote", F.write_file("Desktop/id_rsa.pub", "ssh-rsa A"))


class TestZipMake(TempHome):
    def test_empty_home_and_caps(self):
        (self.home / "Desktop" / "empty").mkdir()
        out = F.action("zip_make", "Desktop/empty", "Desktop/e.zip")
        self.assertIn("nothing to zip", out)
        self.assertFalse((self.home / "Desktop" / "e.zip").exists())
        self.assertIn("home itself", F.action("zip_make", "home",
                                              "Desktop/h.zip"))
        self.assertIn("empty target", F.action("zip_make", "",
                                               "Desktop/h.zip"))
        folder = self.home / "Desktop" / "many"
        folder.mkdir()
        for i in range(3):
            (folder / f"f{i}.txt").write_text("x")
        with mock.patch.object(F, "ZIP_MAKE_MAX_ENTRIES", 2):
            self.assertIn("cap", F.action("zip_make", "Desktop/many",
                                          "Desktop/m.zip"))
        self.assertFalse((self.home / "Desktop" / "m.zip").exists())
        with mock.patch.object(F, "ZIP_MAKE_MAX_TOTAL_BYTES", 2):
            self.assertIn("cap", F.action("zip_make", "Desktop/many",
                                          "Desktop/m.zip"))
        out = F.action("zip_make", "Desktop/many", "Desktop/m.zip")
        self.assertIn("Zipped 3 file(s)", out)


class TestCopyManyInsideSource(TempHome):
    def test_dest_inside_source_refused_both_forms(self):
        folder = self.home / "Desktop" / "proj"
        (folder / "sub").mkdir(parents=True)
        (folder / "a.txt").write_text("a")
        out = F.copy_many(["Desktop/proj"], "Desktop/proj/sub")
        self.assertIn("inside source", out)
        self.assertFalse((folder / "sub" / "proj").exists())
        out = F.copy_many("Desktop/proj", "Desktop/proj/sub", 1)
        self.assertIn("inside source", out)
        out = F.copy_many("Desktop/proj", "Desktop/proj", 1)
        self.assertIn("inside source", out)
        # normal sibling copy still works
        self.assertIn("Copied", F.copy_many("Desktop/proj", "Downloads", 1))


class TestEmptyTrashNoConfirm(TempHome):
    # Hard rule: empty trash never asks (only shutdown/restart/pay).
    def _fill_trash(self, names):
        trash = self.home / ".local" / "share" / "Trash" / "files"
        trash.mkdir(parents=True, exist_ok=True)
        for n in names:
            (trash / n).write_text(n)
        return trash

    def test_empties_immediately_with_count(self):
        trash = self._fill_trash(["a.txt", "b.txt"])
        out = F.action("empty_trash")
        self.assertNotIn("CONFIRM_REQUIRED", out)
        self.assertIn("2 item(s) permanently deleted", out)
        self.assertEqual(os.listdir(trash), [])
        self.assertIn("already empty: 0", F.action("empty_trash"))

    def test_contents_change_still_empties_no_reprompt(self):
        trash = self._fill_trash(["a.txt"])
        out = F.action("empty_trash")
        self.assertIn("1 item(s) permanently deleted", out)
        (trash / "surprise.txt").write_text("new")
        (trash / "more.txt").write_text("new2")
        out = F.action("empty_trash")  # changed contents: still no ask
        self.assertNotIn("CONFIRM_REQUIRED", out)
        self.assertIn("2 item(s) permanently deleted", out)
        self.assertEqual(os.listdir(trash), [])
        # Explicit confirm arg remains accepted (back-compat).
        self._fill_trash(["c.txt"])
        out = F.action("empty_trash", "", "confirm")
        self.assertIn("1 item(s) permanently deleted", out)


class TestTrashBareAndOpen(TempHome):
    def test_trash_bare_name_resolves(self):
        (self.home / "Desktop" / "unique-note.txt").write_text("x")
        out = F.action("trash", "unique-note.txt")
        self.assertIn("Trashed", out)
        self.assertFalse((self.home / "Desktop" / "unique-note.txt").exists())
        self.assertIn("BLOCKED", F.action("trash", "trash"))

    def test_open_resolved_extension_and_magic(self):
        (self.home / "Desktop" / "evil.sh").write_text("#!/bin/sh\nid\n")
        os.symlink(self.home / "Desktop" / "evil.sh",
                   self.home / "Desktop" / "photo.png")
        out = F.action("open", "Desktop/photo.png")
        self.assertIn("BLOCKED", out)
        self.assertIn("evil.sh", out)  # resolved path named
        (self.home / "Desktop" / "runme").write_text("#!/bin/sh\nid\n")
        self.assertIn("BLOCKED", F.action("open", "Desktop/runme"))
        (self.home / "Desktop" / "doc.txt").write_text("hello")
        with mock.patch.object(F.shutil, "which",
                               return_value="/usr/bin/xdg-open"), \
                mock.patch.object(F.subprocess, "Popen") as popen:
            self.assertIn("Opened", F.action("open", "Desktop/doc.txt"))
            popen.assert_called_once()


class TestConverterPolicy(TempHome):
    def test_source_output_policy(self):
        (self.home / "Desktop" / "a.txt").write_text("hello")
        ssh = self.home / ".ssh"; ssh.mkdir()
        (ssh / "id_rsa").write_text("key")
        (self.home / "Desktop" / "credentials.json").write_text("{}")
        out = self.home / "Downloads"
        for src in ("~/.ssh/id_rsa", "Desktop/credentials.json",
                    "~root/a.txt", "~/Desktop/../../etc/passwd",
                    "/etc/passwd", "desktop/../../etc/passwd"):
            r = C.convert_file(src, "txt", out)
            self.assertFalse(r["ok"], (src, r))
            self.assertIn("BLOCKED", r["error"], (src, r))
        for dst in ("~root", "/etc", "~/.config", "desktop/../../etc"):
            r = C.convert_file("Desktop/a.txt", "md", dst)
            self.assertFalse(r["ok"], (dst, r))
            self.assertIn("BLOCKED", r["error"], (dst, r))
        r = C.convert_file("Desktop/a.txt", "md", "downloads")
        self.assertTrue(r["ok"], r)

    def test_hardlinked_source_refused(self):
        a = self.home / "Desktop" / "a.txt"
        a.write_text("hello")
        os.link(a, self.home / "Desktop" / "b.txt")
        r = C.convert_file("Desktop/a.txt", "md", "downloads")
        self.assertFalse(r["ok"])
        self.assertIn("hard-linked", r["error"])


class TestConverterArchives(TempHome):
    def test_gz_bz2_xz_roundtrip_and_refusals(self):
        (self.home / "Desktop" / "a.txt").write_text("compress me\n")
        for fmt in ("gz", "bz2", "xz"):
            r = C.convert_file("Desktop/a.txt", fmt, "downloads")
            self.assertTrue(r["ok"], (fmt, r))
            r2 = C.convert_file(r["output"], "extract", "documents")
            self.assertTrue(r2["ok"], (fmt, r2))
            extracted = list(Path(r2["output"]).rglob("a.txt"))
            self.assertEqual(len(extracted), 1)
            self.assertEqual(extracted[0].read_text(), "compress me\n")
        # archive -> single-file compression refused honestly
        r = C.convert_file("Desktop/a.txt", "zip", "downloads")
        self.assertTrue(r["ok"], r)
        for fmt in ("gz", "bz2", "xz"):
            r2 = C.convert_file(r["output"], fmt, "downloads")
            self.assertFalse(r2["ok"], (fmt, r2))
            self.assertIn("makes no sense", r2["error"])

    def test_duplicate_and_protected_extract_refused(self):
        dup = self.home / "Desktop" / "dup.zip"
        with zipfile.ZipFile(dup, "w") as z:
            z.writestr("a.txt", "one")
            z.writestr("./a.txt", "two")
        r = C.convert_file("Desktop/dup.zip", "extract", "downloads")
        self.assertFalse(r["ok"])
        self.assertIn("duplicate", r["error"])
        prot = self.home / "Desktop" / "prot.zip"
        with zipfile.ZipFile(prot, "w") as z:
            z.writestr("id_rsa", "key")
        r = C.convert_file("Desktop/prot.zip", "extract", "downloads")
        self.assertFalse(r["ok"])
        self.assertIn("protected", r["error"])
        tar_path = self.home / "Desktop" / "dup.tar"
        with tarfile.open(tar_path, "w") as t:
            for body in (b"one", b"two"):
                info = tarfile.TarInfo("a.txt")
                info.size = len(body)
                t.addfile(info, io.BytesIO(body))
        r = C.convert_file("Desktop/dup.tar", "extract", "downloads")
        self.assertFalse(r["ok"])
        self.assertIn("duplicate", r["error"])
        # extract never overwrites an existing file (direct API)
        plain = self.home / "Desktop" / "p.zip"
        with zipfile.ZipFile(plain, "w") as z:
            z.writestr("a.txt", "new")
        dest = self.home / "Downloads" / "ex"
        dest.mkdir()
        (dest / "a.txt").write_text("keep")
        ok, msg = C._safe_extract(plain, dest, "zip")
        self.assertFalse(ok)
        self.assertEqual((dest / "a.txt").read_text(), "keep")

    def test_lo_csv_formula_post_process(self):
        dst = self.home / "Downloads" / "sheet.csv"
        dst.parent.mkdir(exist_ok=True)

        def fake_lo_once(src, dst_, lo_fmt, target):
            Path(dst_).write_text(
                'name,val\nMirza,"=2+5+cmd|\' /C calc\'!A0"\n'
                'neg,-5\nat,@SUM(1+1)\n')
            return True, "libreoffice"

        with mock.patch.object(C, "_ensure", return_value=True), \
                mock.patch.object(C, "_lo_once", fake_lo_once):
            ok, msg = C._eng_libreoffice(
                self.home / "Desktop" / "x.xlsx", dst, "xlsx", "csv")
        self.assertTrue(ok, msg)
        text = dst.read_text()
        self.assertIn("'=2+5", text)
        self.assertIn("'@SUM", text)
        self.assertIn("-5", text)
        self.assertNotIn("'-5", text)

    def test_atomic_output_reserve(self):
        out = self.home / "Downloads"
        (out / "a.md").write_text("existing")
        os.symlink(self.home / "Desktop" / "victim.txt", out / "a (1).md")
        dst, ident = C._reserve_numbered(out, "a", "md")
        self.assertEqual(dst.name, "a (2).md")  # skipped file + symlink
        self.assertTrue(C._reserved_intact(dst, ident))
        # cleanup refuses to delete a replaced file
        dst.unlink()
        dst.write_text("someone else")
        C._cleanup_reserved(dst, ident)
        self.assertEqual(dst.read_text(), "someone else")
        # convert numbering still never overwrites
        (self.home / "Desktop" / "a.txt").write_text("hello")
        r = C.convert_file("Desktop/a.txt", "md", "downloads")
        self.assertTrue(r["ok"], r)
        self.assertEqual((out / "a.md").read_text(), "existing")


@unittest.skipUnless(HAVE_VAULT, "argon2/cryptography absent")
class TestVaultChief(TempHome):
    PW = "correct horse battery staple 42"

    def _vault(self):
        v = V.Vault(self.home / "vaultdir")
        v.setup(self.PW)
        self.assertTrue(v.unlock(self.PW))
        return v

    def test_attempts_finite_and_lockout_locks_session(self):
        v = self._vault()
        attempts = v._attempts_path
        for bad in ('{"fail_count": 1, "last_fail_ts": 0, '
                    '"lockout_until": Infinity}',
                    '{"fail_count": 1, "last_fail_ts": NaN, '
                    '"lockout_until": 0}',
                    '{"fail_count": 1, "last_fail_ts": 0, '
                    '"lockout_until": 1e308}'):
            attempts.write_text(bad)
            with self.assertRaises(V.VaultTamperError):
                v._read_attempts()
        v._reset_attempts()
        # wrong guesses while unlocked: session survives <5, lockout locks
        for i in range(4):
            self.assertFalse(v.unlock("wrong password here"))
        self.assertTrue(v.status()["unlocked"])
        self.assertFalse(v.unlock("wrong password here"))  # 5th
        self.assertFalse(v.status()["unlocked"],
                         "lockout must lock the live session")
        with self.assertRaises(V.VaultLockoutError):
            v.unlock(self.PW)

    def test_get_atomic_no_overwrite_and_symlink_dir(self):
        v = self._vault()
        v.put_bytes("note.txt", b"vault plaintext")
        dest = self.home / "Downloads"
        out = v.get("note.txt", dest)
        self.assertEqual(Path(out).read_bytes(), b"vault plaintext")
        self.assertEqual(oct(Path(out).stat().st_mode & 0o777), "0o600")
        with self.assertRaises(V.VaultError):  # exists: never overwrite
            v.get("note.txt", dest)
        link_dir = self.home / "Desktop" / "linkdir"
        os.symlink(dest, link_dir)
        with self.assertRaises(V.VaultError):
            v.get("note.txt", link_dir)
        # race: dest planted between check and publish -> link() refuses,
        # planted file intact, no plaintext left beside it
        dest2 = self.home / "Documents"
        real_link = os.link

        def planting_link(src, dst, *a, **kw):
            Path(dst).write_text("planted")
            return real_link(src, dst, *a, **kw)

        with mock.patch.object(V.os, "link", planting_link):
            with self.assertRaises(V.VaultError):
                v.get("note.txt", dest2)
        self.assertEqual((dest2 / "note.txt").read_text(), "planted")
        self.assertEqual([p.name for p in dest2.iterdir()], ["note.txt"])

    def test_secure_delete_report_and_exclusions(self):
        v = self._vault()
        src = self.home / "Desktop" / "secret.txt"
        src.write_text("shred me please")
        result = v.put(src, secure_delete_original=True)
        self.assertTrue(result["secure_deleted"], result)
        self.assertEqual(result["secure_delete_report"]["bytes_overwritten"],
                         len("shred me please"))
        self.assertFalse(src.exists())
        # vault-internal file: excluded BEFORE storing
        inside = v.vault_dir / "inside.txt"
        inside.write_text("x")
        with self.assertRaises(V.VaultError):
            v.put(inside, name="inside.txt", secure_delete_original=True)
        self.assertNotIn("inside.txt", [e["name"] for e in v.list()])
        # hardlink: excluded before storing
        a = self.home / "Desktop" / "h.txt"
        a.write_text("x")
        os.link(a, self.home / "Desktop" / "h2.txt")
        with self.assertRaises(V.VaultError):
            v.put(a, secure_delete_original=True)
        # overwrite failure: stored, honestly reported, original remains
        ro = self.home / "Desktop" / "ro.txt"
        ro.write_text("read only secret")
        real_open = os.open

        def failing_open(path, flags, *a, **kw):
            if str(path) == str(ro) and flags & os.O_RDWR:
                raise PermissionError("simulated overwrite failure")
            return real_open(path, flags, *a, **kw)

        with mock.patch.object(V.os, "open", failing_open):
            result = v.put(ro, secure_delete_original=True)
        self.assertFalse(result["secure_deleted"], result)
        self.assertIn("secure-delete did not complete", result["warning"])
        self.assertTrue(ro.exists())
        self.assertIn("ro.txt", [e["name"] for e in v.list()])

    def test_fingerprint_storage_warning_and_unlock(self):
        v = self._vault()
        with mock.patch.object(V.Vault, "_fprintd_check_enrolled",
                               staticmethod(lambda: None)), \
                mock.patch.object(V.Vault, "_fprintd_verify",
                                  staticmethod(lambda: None)):
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                result = v.enroll_fingerprint()
            self.assertIn(result["recovery_storage"],
                          ("machine-bound-v1", "plaintext-v1"))
            self.assertIn("WARNING", result["warning"])
            st = v.status()
            self.assertEqual(st["fingerprint_recovery_storage"],
                             result["recovery_storage"])
            self.assertEqual(
                st["fingerprint_plaintext_recovery_key"],
                result["recovery_storage"] != "machine-bound-v1")
            if result["recovery_storage"] == "machine-bound-v1":
                # stored blob is not the usable key by itself
                import base64
                blob = base64.b64decode(
                    (v.vault_dir / "recovery.key").read_text())
                self.assertNotEqual(len(blob), 32)
            v.lock()
            self.assertTrue(v.unlock_fingerprint())
            # loose permissions on recovery.key -> refuse
            v.lock()
            (v.vault_dir / "recovery.key").chmod(0o644)
            try:
                with self.assertRaises(V.VaultTamperError):
                    v.unlock_fingerprint()
            finally:
                (v.vault_dir / "recovery.key").chmod(0o600)
                v._reset_attempts()


if __name__ == "__main__":
    unittest.main()
