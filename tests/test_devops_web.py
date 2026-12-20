"""DevOps Wave2 FIX-C tests: browser/web/vault/converter/diary/memory.
Run: python3 tests/test_devops_web.py  (offline; DNS + fprintd mocked.
Vault crypto deps argon2/cryptography: if absent, a clearly-labelled
test-double is injected so the vault LOGIC still gets exercised.)"""
import sys as _sys, os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import asyncio, base64, datetime, hashlib, json, os, socket, sqlite3, sys
import stat, tarfile, tempfile, types, zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("GRIM_VAULT_FAIL_DELAY_BASE", "0")
os.environ.setdefault("GRIM_VAULT_LOCKOUT_SECONDS", "60")

from hands import browser_hands as B          # noqa: E402
from hands import converter as C              # noqa: E402
from hands import web_intel as W              # noqa: E402
from core import diary                        # noqa: E402
from core.fast_memory import FastMemory, _is_secret  # noqa: E402

PASS = []
def check(label, cond):
    assert cond, label
    PASS.append(label)

# ============================ 1. browser ============================
for bad in ("https://ｌｏｃａｌｈｏｓｔ/", "https://127。0。0。1/",
            "https://%6cocalhost/", "https://user:pass@example.com/",
            "https://sub．local/", "http://[::1]/"):
    check(f"browser blocks {bad}", B.url_block_reason(bad) is not None)
check("fullwidth bare host normalizes",
      B.normalize_url("ｅｘａｍｐｌｅ.com") == "https://example.com")

# DNS resolve check (cached): public name -> private answer blocked
B._dns_cache.clear()
calls = []
def fake_gai(host, port, proto=0):
    calls.append(host)
    ip = "192.168.1.50" if host == "evil.example.com" else "93.184.216.34"
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 443))]
# Another suite may set GRIM_BROWSER_DNS_CHECK=0 (leaked env);
# this check exercises the DNS guard, so force it on here.
with mock.patch.dict(os.environ, {"GRIM_BROWSER_DNS_CHECK": "1"}), \
        mock.patch.object(B.socket, "getaddrinfo", fake_gai):
    check("DNS private answer blocked",
          B.url_block_reason("https://evil.example.com/") is not None)
    check("DNS public answer allowed",
          B.url_block_reason("https://good.example.com/") is None)
    n = len(calls)
    B.url_block_reason("https://evil.example.com/other")
    check("DNS result cached", len(calls) == n)
B._dns_cache.clear()

# route guard
class FakeRoute:
    def __init__(self, url):
        self.request = types.SimpleNamespace(url=url)
        self.result = None
    async def continue_(self): self.result = "continue"
    async def abort(self): self.result = "abort"

async def _route_tests():
    for url, want in (("https://example.com/x.js", "continue"),
                      ("http://192.168.1.1/admin", "abort"),
                      ("file:///etc/passwd", "abort"),
                      ("data:image/png;base64,AAAA", "continue"),
                      ("https://ｌｏｃａｌｈｏｓｔ/", "abort")):
        r = FakeRoute(url)
        await B._route_guard(r)
        check(f"route guard {url} -> {want}", r.result == want)
    # install once per ctx that supports routing
    installed = []
    class Ctx:
        async def route(self, pattern, handler): installed.append(pattern)
    ctx = Ctx()
    check("route guard installs", await B._install_route_guard(ctx))
    check("route guard installs once",
          await B._install_route_guard(ctx) and installed == ["**/*"])
    check("no-route ctx tolerated",
          await B._install_route_guard(object()) is False)
asyncio.run(_route_tests())

# action guards: switch/read/fill/type/upload current URL + yt_play href
class FakeKeyboard:
    def __init__(self): self.typed = []
    async def press(self, key): pass
    async def type(self, text): self.typed.append(text)
class FakePage:
    def __init__(self, url="about:blank"):
        self.url, self._closed = url, False
        self.keyboard = FakeKeyboard(); self.goto_urls = []
    def is_closed(self): return self._closed
    async def title(self): return "Fake"
    async def goto(self, url, **k): self.goto_urls.append(url); self.url = url
    async def bring_to_front(self): pass
    async def close(self): self._closed = True
    def on(self, event, cb): pass
    async def wait_for_timeout(self, ms): pass
    async def wait_for_url(self, pattern, timeout=None): pass
    async def wait_for_selector(self, sel, **k): pass
class FakeCtx:
    def __init__(self, pages): self.pages = pages
    async def new_page(self):
        p = FakePage(); self.pages.append(p); return p

async def _action_tests():
    good = FakePage("https://example.com/")
    private = FakePage("http://127.0.0.1/secret")
    ctx = FakeCtx([good, private])
    B._ctx, B._page, B._pw = ctx, good, object()
    out = await B.action("switch_tab", "1")
    check("switch onto blocked tab refused",
          "blocked" in out and B._page is good and private.url == "about:blank")
    for act, tgt, txt in (("read_text", "", ""), ("fill", "Name", "x"),
                          ("type", "", "hello"), ("upload", "/tmp/x.txt", "")):
        good.url = "http://192.168.1.1/admin"
        out = await B.action(act, tgt, txt)
        check(f"{act} on blocked page refused",
              "blocked" in out and good.url == "about:blank")
    check("type never typed on blocked page", good.keyboard.typed == [])
    # yt_play href must be youtube + allowed
    good.url = "https://www.youtube.com/results?search_query=x"
    good.goto_urls.clear()
    B._yt_results = [{"title": "evil", "href": "http://127.0.0.1/watch?v=x"},
                     {"title": "evil2", "href": "https://youtube.evil.com/watch?v=x"},
                     {"title": "ok", "href": "https://www.youtube.com/watch?v=abc"}]
    for n in ("1", "2"):
        out = await B.action("yt_play", n)
        check(f"yt_play evil href #{n} refused",
              out.startswith("ERROR") and not good.goto_urls)
    B._arm_auto_skip = lambda page: None  # no watcher in unit test
    out = await B.action("yt_play", "3")
    check("yt_play youtube href allowed", out.startswith("Playing #3"))
    B._ctx = B._page = B._pw = None
    B._yt_results = []
asyncio.run(_action_tests())

# ============================ 2. web_intel ============================
check("js cache key scheme/host/port",
      W._js_route_cache_key("https://Example.com/x") == ("https", "example.com", 443)
      and W._js_route_cache_key("http://example.com:8080/")
          == ("http", "example.com", 8080)
      and W._js_route_cache_key("ws://example.com/") is None
      and W._js_route_cache_key("file:///etc/passwd") is None)
for bad in ("https://user:pass@example.com/", "https://example.com@evil.com/"):
    try:
        W.validate_url(bad, resolve=False); raise AssertionError(bad)
    except ValueError:
        pass
check("userinfo URLs rejected", True)

async def _js_guard_tests():
    seen = []
    def fake_validate(url, resolve=True):
        seen.append(url)
        if ":8080" in url:
            raise ValueError("blocked private service")
        return url
    with mock.patch.object(W, "validate_url", fake_validate):
        guard = W._make_js_route_guard()
        for url, want in (("https://example.com/a.js", "continue"),
                          ("https://example.com/b.js", "continue"),
                          ("http://example.com/a.js", "continue"),
                          ("http://example.com:8080/a.js", "abort"),
                          ("ws://example.com/socket", "abort"),
                          ("file:///etc/passwd", "abort"),
                          ("data:text/plain,hi", "continue")):
            r = FakeRoute(url)
            await guard(r)
            check(f"js guard {url} -> {want}", r.result == want)
        check("js guard cache is per scheme/host/port",
              len(seen) == 3, )
asyncio.run(_js_guard_tests())

with tempfile.TemporaryDirectory() as tmp:
    with mock.patch.dict(os.environ, {"GRIM_DOWNLOADS": tmp}):
        p1 = W.save_research({"a": 1}); p2 = W.save_research({"a": 2})
        check("save_research unique names", p1 != p2)
        check("save_research 0600",
              stat.S_IMODE(os.stat(p1).st_mode) == 0o600)
        check("save_research content", json.loads(Path(p1).read_text()) == {"a": 1})
with mock.patch.dict(os.environ, {"GRIM_WEB_MAX_BYTES": "garbage",
                                  "GRIM_WEB_X": "999999999"}):
    check("env int garbage -> default", W._env_int("GRIM_WEB_MAX_BYTES", 5, 1, 10) == 5)
    check("env int clamped", W._env_int("GRIM_WEB_X", 5, 1, 10) == 10)
    check("env float garbage -> default",
          W._env_float("GRIM_WEB_MAX_BYTES", 2.5, 0, 9) == 2.5)

# ============================ 3. vault ============================
try:
    from hands import vault as V
    if not hasattr(V, "Vault"):
        raise ImportError("stub hands.vault from another suite")
    VAULT_REAL_DEPS = True
except ImportError:
    sys.modules.pop("hands.vault", None)  # evict stub/failed import
    VAULT_REAL_DEPS = False
    # Test-double ONLY (argon2/cryptography absent in this env): real
    # crypto is covered by test_vault.py in the READY venv.
    argon2 = types.ModuleType("argon2"); low = types.ModuleType("argon2.low_level")
    low.Type = types.SimpleNamespace(ID="id")
    def _hash(secret, salt, time_cost, memory_cost, parallelism, hash_len, type):
        return hashlib.pbkdf2_hmac("sha256", secret, salt + str(
            (time_cost, memory_cost, parallelism)).encode(), 1000, hash_len)
    low.hash_secret_raw = _hash; argon2.low_level = low
    crypto = types.ModuleType("cryptography")
    exc_mod = types.ModuleType("cryptography.exceptions")
    class InvalidTag(Exception): pass
    exc_mod.InvalidTag = InvalidTag
    haz = types.ModuleType("cryptography.hazmat")
    prim = types.ModuleType("cryptography.hazmat.primitives")
    ciphers = types.ModuleType("cryptography.hazmat.primitives.ciphers")
    aead = types.ModuleType("cryptography.hazmat.primitives.ciphers.aead")
    class AESGCM:
        def __init__(self, key): self.key = key
        def _stream(self, nonce, aad, n):
            out = b""; i = 0
            while len(out) < n:
                out += hashlib.sha256(self.key + nonce + (aad or b"")
                                      + i.to_bytes(4, "big")).digest(); i += 1
            return out[:n]
        def encrypt(self, nonce, data, aad):
            ct = bytes(a ^ b for a, b in zip(data, self._stream(nonce, aad, len(data))))
            tag = hashlib.sha256(self.key + nonce + (aad or b"") + ct).digest()[:16]
            return ct + tag
        def decrypt(self, nonce, data, aad):
            ct, tag = data[:-16], data[-16:]
            if hashlib.sha256(self.key + nonce + (aad or b"") + ct).digest()[:16] != tag:
                raise InvalidTag()
            return bytes(a ^ b for a, b in zip(ct, self._stream(nonce, aad, len(ct))))
    aead.AESGCM = AESGCM
    sys.modules.update({"argon2": argon2, "argon2.low_level": low,
                        "cryptography": crypto,
                        "cryptography.exceptions": exc_mod,
                        "cryptography.hazmat": haz,
                        "cryptography.hazmat.primitives": prim,
                        "cryptography.hazmat.primitives.ciphers": ciphers,
                        "cryptography.hazmat.primitives.ciphers.aead": aead})
    from hands import vault as V
print(f"vault deps: {'real' if VAULT_REAL_DEPS else 'TEST-DOUBLE (argon2/cryptography missing)'}")

PW = "correct horse battery staple 42"
with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    # autolock env validate > 0
    for raw, want in (("0", 300.0), ("-5", 300.0), ("garbage", 300.0),
                      ("nan", 300.0), ("inf", 300.0), ("60", 60.0),
                      ("99999999", 300.0)):
        with mock.patch.dict(os.environ, {"GRIM_VAULT_AUTOLOCK": raw}):
            check(f"autolock env {raw} -> {want}", V._autolock_seconds() == want)
    # KDF header bounds sane + strict types
    good_kdf = {"kdf": {"type": "argon2id", "hash_len": 32,
                        "salt_b64": base64.b64encode(b"0" * 16).decode(),
                        "memory_kib": 262144, "iterations": 3, "parallelism": 4}}
    check("kdf valid header", V.Vault._kdf_params(good_kdf)[1:] == (262144, 3, 4))
    for mutate in ({"memory_kib": 1024}, {"memory_kib": 4194304},
                   {"iterations": 99}, {"iterations": "3"},
                   {"iterations": 3.0}, {"parallelism": True},
                   {"hash_len": 16}, {"type": "scrypt"},
                   {"memory_kib": 1048576, "iterations": 6}):
        hdr = json.loads(json.dumps(good_kdf)); hdr["kdf"].update(mutate)
        try:
            V.Vault._kdf_params(hdr); raise AssertionError(mutate)
        except V.VaultTamperError:
            pass
    check("kdf tampered headers refused", True)
    # setup refuses ANY artifact; force only
    d1 = tmp / "v1"; d1.mkdir(); (d1 / "index.enc").write_bytes(b"orphan")
    try:
        V.Vault(d1).setup(PW); raise AssertionError("partial artifact setup")
    except V.VaultError:
        pass
    check("setup refused over partial artifact", True)
    d2 = tmp / "v2"; d2.mkdir(); os.symlink(tmp / "nope", d2 / "header.json")
    try:
        V.Vault(d2).setup(PW); raise AssertionError("symlink artifact setup")
    except V.VaultError:
        pass
    check("setup refused over broken-symlink artifact", True)
    v = V.Vault(d1)
    check("setup force re-inits", v.setup(PW, force=True)["setup"] and v.is_setup())
    try:
        v.setup(PW); raise AssertionError("second setup")
    except V.VaultError:
        pass
    check("second setup refused without force", True)
    # attempts symlink-safe (lexists): live + broken symlink fail closed
    check("unlock ok", v.unlock(PW) is True); v.lock()
    target = tmp / "planted.json"
    target.write_text(json.dumps({"fail_count": 0, "last_fail_ts": 0,
                                  "lockout_until": 0}))
    (d1 / "attempts.json").unlink(); os.symlink(target, d1 / "attempts.json")
    try:
        v.unlock(PW); raise AssertionError("attempts symlink")
    except V.VaultTamperError:
        pass
    check("attempts symlink fails closed", True)
    (d1 / "attempts.json").unlink(); os.symlink(tmp / "gone", d1 / "attempts.json")
    try:
        v._read_attempts(); raise AssertionError("broken attempts symlink")
    except V.VaultTamperError:
        pass
    check("broken attempts symlink fails closed (lexists)", True)
    (d1 / "attempts.json").unlink(); v._reset_attempts()
    # put_bytes temp is mkstemp 0600, cleaned up
    captured = {}
    real_put = v.put
    def spy_put(path, name=None, secure_delete_original=False):
        captured["mode"] = stat.S_IMODE(os.stat(path).st_mode)
        captured["path"] = str(path)
        captured["data"] = Path(path).read_bytes()
        return {"name": name}
    v.put = spy_put
    v.put_bytes("k.txt", b"s3cr3t-bytes")
    v.put = real_put
    check("put_bytes temp 0600 via mkstemp", captured["mode"] == 0o600)
    check("put_bytes temp content + cleanup",
          captured["data"] == b"s3cr3t-bytes"
          and not os.path.exists(captured["path"]))
    # fingerprint failures count toward lockout
    check("unlock for enroll", v.unlock(PW) is True)
    with mock.patch.object(V.Vault, "_fprintd_check_enrolled", staticmethod(lambda: None)), \
         mock.patch.object(V.Vault, "_fprintd_verify", staticmethod(lambda: None)):
        check("enroll fingerprint (mocked fprintd)",
              v.enroll_fingerprint()["fingerprint_enrolled"])
    v.lock(); v._reset_attempts()
    def bad_verify():
        raise V.VaultError("Fingerprint verification failed or was cancelled.")
    with mock.patch.object(V.Vault, "_fprintd_check_enrolled", staticmethod(lambda: None)), \
         mock.patch.object(V.Vault, "_fprintd_verify", staticmethod(bad_verify)):
        for i in range(5):
            try:
                v.unlock_fingerprint(); raise AssertionError("bad finger")
            except V.VaultError:
                pass
        check("fingerprint failures counted",
              v._read_attempts()["fail_count"] == 5)
        try:
            v.unlock_fingerprint(); raise AssertionError("lockout")
        except V.VaultLockoutError:
            pass
        check("fingerprint lockout after 5 failures", True)
    v._reset_attempts()

# ============================ 4. converter ============================
with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp); out = tmp / "out"
    evil = tmp / "payload.sh.b64"
    evil.write_text(base64.b64encode(b"echo pwned").decode())
    r = C.convert_file(evil, "sh", out)
    check("decode to .sh refused", not r["ok"] and "Refusing to decode" in r["error"])
    ok_src = tmp / "note.txt.b64"
    ok_src.write_text(base64.b64encode(b"hello grim").decode())
    r = C.convert_file(ok_src, "txt", out)
    check("decode to .txt allowed", r["ok"] and Path(r["output"]).read_text() == "hello grim")
    for target in ("../evil", "a/b", "..\\evil", "md/../../evil"):
        r = C.convert_file(ok_src, target, out)
        check(f"target {target!r} rejected", not r["ok"])
    try:
        C._assert_inside_out_dir(out / ".." / "escape.txt", out)
        raise AssertionError("dst escape")
    except ValueError:
        pass
    check("dst inside out_dir asserted", True)
    # archive caps + tar filter=data
    zpath = tmp / "many.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        for i in range(3):
            z.writestr(f"f{i}.txt", "x" * 10)
    with mock.patch.object(C, "_MAX_EXTRACT_FILES", 2):
        ok, msg = C._safe_extract(zpath, tmp / "ex1", "zip")
        check("zip count cap", not ok and "too many" in msg
              and not list((tmp / "ex1").rglob("*.txt")))
    with mock.patch.object(C, "_MAX_EXTRACT_BYTES", 15):
        ok, msg = C._safe_extract(zpath, tmp / "ex2", "zip")
        check("zip size cap", not ok and "cap" in msg)
    tpath = tmp / "link.tar"
    with tarfile.open(tpath, "w") as t:
        info = tarfile.TarInfo("link.txt"); info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"; t.addfile(info)
    ok, msg = C._safe_extract(tpath, tmp / "ex3", "tar")
    check("tar symlink member refused", not ok and not (tmp / "ex3" / "link.txt").exists())
    tpath2 = tmp / "ok.tar"
    srcf = tmp / "a.txt"; srcf.write_text("tar hello")
    with tarfile.open(tpath2, "w") as t:
        t.add(srcf, arcname="a.txt")
    ok, msg = C._safe_extract(tpath2, tmp / "ex4", "tar")
    check("tar extract filter=data ok",
          ok and (tmp / "ex4" / "a.txt").read_text() == "tar hello")
    # CSV formula injection
    j = tmp / "data.json"
    j.write_text(json.dumps([{"name": "=2+5+cmd|' /C calc'!A0",
                              "n": "-5", "at": "@SUM(1+1)",
                              "plus": "+2+2", "plain": "Mirza"}]))
    r = C.convert_file(j, "csv", out)
    text = Path(r["output"]).read_text()
    check("csv formula cells prefixed",
          r["ok"] and "'=2+5" in text and "'@SUM" in text and "'+2+2" in text)
    check("csv negative number + plain preserved",
          "-5" in text and "'-5" not in text and "Mirza" in text)
    check("csv_safe unit",
          C._csv_safe("=x") == "'=x" and C._csv_safe("-5") == "-5"
          and C._csv_safe("-2+3") == "'-2+3" and C._csv_safe(5) == 5)

# ============================ 5. diary ============================
for raw, leaked in (
        ("key GRIM-ABCD-EFGH-IJKL-MNOP-QRST-UVWX-YZ23 done", "ABCD"),
        ("https://x.com/a?sig=abcdef123456&q=1", "abcdef123456"),
        ("https://x.com/a?signature=zzz999888&x-amz-signature=qqq777", "zzz999"),
        ("password is correct horse battery staple", "horse"),
        ("password for wifi is hunter2 extra words", "extra"),
        ("passphrase: alpha bravo charlie delta", "bravo")):
    check(f"diary redacts {raw[:40]}", leaked not in diary.redact(raw))
check("diary no false positive shipping/opinion",
      diary.redact("shipping_address=Home opinion=good")
      == "shipping_address=Home opinion=good")
with tempfile.TemporaryDirectory() as tmp:
    old_base = diary.BASE
    try:
        diary.BASE = tmp
        victim = Path(tmp) / "victim.txt"; victim.write_text("original\n")
        today_name = f"{datetime.date.today().isoformat()}.md"
        os.symlink(victim, Path(tmp) / today_name)
        diary.log("test", "should never land in victim")
        diary.flush()
        check("diary symlink append refused",
              victim.read_text() == "original\n")
        check("diary symlink read refused",
              diary.today().startswith("ERROR"))
        check("diary search skips symlink file",
              "victim" not in diary.search("original"))
    finally:
        diary.BASE = old_base

# ============================ 6. memory ============================
for key, val, secret in (
        ("wifi_code", "1234", True), ("vault_code", "1234", True),
        ("door_code", "9999", True), ("recovery_code", "ABCD", True),
        ("zip_code", "54000", False), ("wifi_network", "HomeWifi", False),
        ("note", "wifi code is 1234", True),
        ("note", "the vault combination is 12-34", True),
        ("note", "code for the vault is 4821", True),
        ("note", "my code is 4821", True),
        ("note", "code is Python", False),
        ("note", "GRIM-ABCD-EFGH-IJKL-MNOP-QRST", True),
        ("shipping_address", "Home street", False)):
    check(f"memory secret {key}={val[:30]} -> {secret}",
          _is_secret(key, val) is secret)
with tempfile.TemporaryDirectory() as tmp:
    db = os.path.join(tmp, "m.db")
    mem = FastMemory(db)
    mem.remember("user_name", "Mirza", importance=10)
    check("memory refuses wifi_code",
          mem.remember("wifi_code", "1234").startswith("Refused"))
    mem.flush(); mem.close()
    # plant secret rows directly (pre-existing DB / tamper), then reopen
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO memories(key,value,kind,importance,created,updated)"
                 " VALUES('vault_code','4821','fact',10,0,0)")
    conn.execute("INSERT INTO memories(key,value,kind,importance,created,updated)"
                 " VALUES('note','wifi code is 7777','fact',10,0,0)")
    conn.execute("INSERT INTO turns(session,role,text,ts)"
                 " VALUES('default','user','my vault code is 4821',0)")
    conn.commit(); conn.close()
    mem2 = FastMemory(db)
    check("warm-load filters secret facts",
          "vault_code" not in mem2._cache and "note" not in mem2._cache
          and mem2._cache.get("user_name") == "Mirza")
    check("warm-load filters secret turns",
          all("4821" not in t for _, t in mem2.recent(10)))
    check("recall filters planted secret", mem2.recall("vault_code") is None)
    check("search/top_facts/context filter planted secrets",
          all(k != "vault_code" for k, _ in mem2.search("vault code"))
          and all(k != "vault_code" for k, _ in mem2.top_facts(20))
          and "4821" not in mem2.context_block("vault"))
    mem2.close()

print(f"DEVOPS WEB TESTS PASSED ✅ ({len(PASS)} checks)")


# Restore test-double modules so later suites (test_vault) skip
# cleanly on absent argon2 instead of running against doubles.
if not VAULT_REAL_DEPS:
    for _m in ("argon2", "argon2.low_level", "cryptography",
               "cryptography.exceptions", "cryptography.hazmat",
               "cryptography.hazmat.primitives",
               "cryptography.hazmat.primitives.ciphers",
               "cryptography.hazmat.primitives.ciphers.aead",
               "hands.vault"):
        sys.modules.pop(_m, None)
