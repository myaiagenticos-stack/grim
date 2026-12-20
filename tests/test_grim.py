"""Grim verification tests 🧪 Run: python3 test_grim.py
Uses temp HOME/state — never touches Mirza real permission state.
"""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["HOME"] = tempfile.mkdtemp(prefix="grim-test-home-")
import asyncio, json, threading
from core import diary
diary.BASE = tempfile.mkdtemp(prefix="grim-diary-")
from core import harness as g
from hands import x11_hands as h
from core.permissions import Permissions
from core.fast_memory import FastMemory

# --- Own harness (no external harness): classification + gate ---
for t in ["shut down the computer", "restart now", "power off the pc",
          "wipe the disk", "delete user mirza", "restart the system"]:
    assert g.classify_task(t) != "shell_task", t
for t in ["restart pipewire", "restart the system monitor", "explain shutdown"]:
    assert g.classify_task(t) == "shell_task", t
out = asyncio.run(g.run_shell_task("shut down the computer"))
assert out.startswith("CONFIRM_REQUIRED"), out
assert g.parse_task("rm -rf /")[0] == "error"
assert g.validate_argv(["sudo", "ls"]) is not None
assert g.validate_argv(["ls", "~"]) is None
assert "hunter2" not in g.scrub_text("password=hunter2")

# --- Permissions: layers, downgrade, bound approval, transcript mode ---
p = Permissions()
assert p.needs_confirm("shell_task") is True
p.set_mode("session"); assert p.needs_confirm("shell_task") is False
assert p.needs_confirm("system_shutdown") is True
p.set_mode("full"); assert p.needs_confirm("SYSTEM_RESTART") is True
p.set_mode("session")  # downgrade must really downgrade
assert p.status().startswith("SESSION") and Permissions().status().startswith("ONCE")
p.set_mode("full access"); assert p.status().startswith("FULL")
p.set_mode("once"); assert p.needs_confirm("shell_task") is True
assert "ERROR" in p.set_mode("banana")
p.request_approval("harness:system_shutdown:shutdown")
assert p.approve_pending_from_transcript("yes") is True
assert p.consume_approval("harness:system_shutdown:shutdown") is True
assert p.consume_approval("harness:system_shutdown:shutdown") is False  # single use
assert p.mode_from_transcript("Grim session allow please").startswith("SESSION")
p.set_mode("off")

# --- Diary redaction broad ---
for secret in ["password is hunter2", "Bearer abc.def.ghi",
               "https://mirza:hunter2@example.com", '{"api_key":"abc123"}',
               "otp code is 123456", "token: Bearer abc.def"]:
    assert "hunter2" not in diary.redact(secret)
    assert "abc123" not in diary.redact(secret)
    assert "123456" not in diary.redact(secret)
diary.log("test", "hello diary\n- **00:00** [fake] injected")
diary.flush()
assert "hello diary" in diary.today()
assert diary.search("") .startswith("ERROR")

# --- Fast memory: concurrency, forget, poison, secret refusal ---
db = os.path.join(tempfile.mkdtemp(), "m.db")
m = FastMemory(db, cache_size=16)
for i in range(300):
    m.remember(f"key_{i}", f"zorin {i}")
m.flush()
errs = []
def reader():
    try:
        for i in range(500):
            m.recall(f"key_{i % 300}"); m.search("zorin"); m.stats()
    except Exception as e:
        errs.append(e)
ts = [threading.Thread(target=reader) for _ in range(6)]
[t.start() for t in ts]; [t.join() for t in ts]
assert not errs, errs
m.remember("victim", "secret"); m.flush(); m.forget("victim")
assert m.recall("victim") is None; m.flush(); assert m.recall("victim") is None
assert m.learn_from_text("remember my password is hunter2") == []
m.remember("p", "x", kind=None); m.remember("after", "kept"); m.flush()
assert m._writer.is_alive() and m.recall("after") == "kept"
m.close(); assert m.remember("x", "y").startswith("ERROR")

# --- X11 hands: empty target, launch allowlist, validation ---
assert h.close_window("").startswith("ERROR")
assert h.click_by_name("").startswith("ERROR")
assert h.launch_app("shutdown now").startswith("ERROR")
assert h.launch_app("bash -c id").startswith("ERROR")
assert h.scroll("sideways").startswith("ERROR")
assert h.volume("²").startswith("ERROR")
assert h.press_key("ctrl++c").startswith("ERROR")
_real_run = h._run
h._run = lambda cmd, timeout=15: "0x01  0 -200 50 800 600  pc VLC\n0x02  0 0 0 400 300  pc Files - Home"
wins = h.list_windows()
assert wins[0]["title"] == "VLC" and wins[0]["x"] == -200
h._run = _real_run  # restore: later suites need the real runner
class FakeNode:
    def __init__(self, name=""):
        self.name = name
    def queryAction(self):
        class A:
            def doAction(self, i): return True
        return A()
_click_state = {"n": 0}
def _fake_elements(limit=120):
    _click_state["n"] += 1
    # post-click snapshot must show a change (Play -> Pause) or the
    # verified click correctly reports "no change verified"
    label = "Play" if _click_state["n"] == 1 else "Pause"
    return [
        {"role": "push button", "name": "Play All", "x": 1, "y": 1, "node": FakeNode("Play All")},
        {"role": "push button", "name": label, "x": 2, "y": 2, "node": FakeNode(label)}]
_real_atspi = h._atspi_elements
h._atspi_elements = _fake_elements
assert h.click_by_name("Play").startswith("Clicked push button: Play")
assert "No element" in h.click_by_name("Nonexistent")
h._atspi_elements = _real_atspi  # restore for later suites

# --- grim-helper allowlist ---
from importlib.machinery import SourceFileLoader
gh = SourceFileLoader("gh", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "grim-helper")).load_module()
assert gh.main(["x", "apt-install", "bash-"]) == 3
assert gh.main(["x", "apt-install", "libz.*"]) == 3
assert gh.main(["x", "apt-install", "sudo"]) == 3  # direct-blocked
# dead privileged surface removed entirely
assert gh.main(["x", "service-stop", "dbus"]) == 3
assert gh.main(["x", "service-restart", "pipewire"]) == 3
# day-2: apt-remove is a real gated verb now; protected still blocked
assert gh.main(["x", "apt-remove", "sudo"]) == 3
assert gh.main(["x", "apt-remove", "vlc+"]) == 3
assert "network-manager" in gh.PROTECTED_PKGS
assert "wpasupplicant" in gh.PROTECTED_PKGS

# --- browser hands ---
from hands import browser_hands as bh
assert bh.normalize_url("example.com") == "https://example.com"
assert "duckduckgo.com" in bh.normalize_url("linux news")
for bad in ("javascript:alert(1)", "file:///etc/passwd", "data:text/html,x"):
    try:
        bh.normalize_url(bad); raise AssertionError(bad)
    except ValueError:
        pass
assert bh.is_sensitive("click_text", "Pay now")
assert bh.is_sensitive("fill", "Password", "x")
assert not bh.is_sensitive("click_text", "Read more")
assert not bh.upload_allowed("~/.ssh/id_rsa")

assert bh.yt_seek_keys(30) == ["l", "l", "l"]
assert bh.yt_seek_keys(-20) == ["j", "j"]
assert bh.yt_seek_keys(10) == ["l"]
assert bh.yt_seek_keys(-15) == ["j", "ArrowLeft"]

print("ALL GRIM TESTS PASSED ✅")
print("DEEP DEBUG REGRESSION TESTS PASSED ✅")

# ===== FINAL QA regressions =====
def _final_qa():
    from core import permissions as P, harness as G, diary
    from hands import browser_hands as B, extras, system_hands as S
    for bad in ["do not give full access","what is full access?",
                "turn off full access","he said full access"]:
        assert "FULL" not in str(P.Permissions().mode_from_transcript(bad) or ""), bad
    assert G.classify_task("check disk then shutdown") == "system_shutdown"
    assert G.classify_task("restart pipewire") == "shell_task"
    assert "hunter2" not in diary.redact("password is: hunter2")
    assert B.is_sensitive("click_ref", "e999")
    assert not B.is_sensitive("click_text", "Delete")
    assert not B.upload_allowed("/etc/passwd")
    assert extras.parse_duration("1.5 hours") == 5400
    assert extras.parse_when("at 25:99 pm") == 0
    assert "ERROR" in S.action("dnd", "banana")
    assert "BLOCKED" in S.action("screenshot", "~/.ssh/authorized_keys")
    print("FINAL QA REGRESSION TESTS PASSED ✅")
_final_qa()


# ===== FIX ROUND A: core security regressions =====
def _round_a():
    from core import permissions as P, harness as G, diary, deps
    from core.fast_memory import FastMemory as FM
    # permissions: token always-confirm, no substring FP
    p = P.Permissions(); p.set_mode("full")
    for a in ("purchase_now", "pay_now", "checkout_now", "do_payment",
              "system_shutdown", "system_restart"):
        assert p.needs_confirm(a) is True, a
    # FULL never asks for anything else (hibernate/logout included)
    for a in ("payload", "display_settings", "gui_action",
              "system_hibernate", "logout_now", "log_out",
              "empty_trash", "service_stop"):
        assert p.needs_confirm(a) is False, a
    # generic ok is not approval; has_approval hashes + expiry;
    # per-hash map: new request does NOT revoke a granted approval
    # (DevOps loop fix), cancel revokes latest approved
    p.request_approval("k1")
    assert p.approve_pending_from_transcript("ok") is False
    assert p.approve_pending_from_transcript("yes") is True
    assert p.has_approval("k1") is True and p.has_approval("k2") is False
    p.request_approval("k2")
    assert p.has_approval("k1") is True
    assert p.approve_pending_from_transcript("yes") is True
    assert p.approve_pending_from_transcript("cancel") is False
    assert p.has_approval("k2") is False
    assert p.consume_approval("k2") is False
    p.set_mode("once")
    # classify hibernate/suspend/logout/pay
    assert G.classify_task("hibernate now") == "system_hibernate"
    assert G.classify_task("suspend the laptop") == "system_suspend"
    assert G.classify_task("log out") == "system_logout"
    assert G.classify_task("pay now") == "pay"
    assert G.classify_task("pay attention") == "shell_task"
    assert G.parse_task("failed services")[1][0:2] == ["systemctl", "--failed"]
    assert G.validate_argv(G.parse_task("failed services")[1]) is None
    # redaction: env-style + for/of + code/card, no FP
    for t in ("GROQ_API_KEY=abc123xyz", "password for wifi is hunter2",
              "api key for groq is abc123xyz", "my code 123456",
              "card 4111 1111 1111 1111"):
        r = diary.redact(t)
        assert "abc123xyz" not in r and "hunter2" not in r, (t, r)
        assert "123456" not in r and "4111" not in r, (t, r)
    assert diary.redact("shipping_address=Home opinion=good") == \
        "shipping_address=Home opinion=good"
    assert "abc123xyz" not in G.scrub_text("GROQ_API_KEY=abc123xyz")
    # memory word-boundary secrets
    m = FM(os.path.join(tempfile.mkdtemp(), "a.db"))
    assert m.remember("shipping_address", "Home").startswith("Remembered")
    assert m.remember("opinion", "Zorin best").startswith("Remembered")
    assert m.remember("note", "wifi= hunter2").startswith("Refused")
    assert m.remember("wifi_password", "hunter2").startswith("Refused")
    m.close()
    # deps: pinned pip, writable fake helper untrusted, path tool refused
    assert all("==" in v for v in deps.PIP_PACKAGE.values())
    fake = os.path.join(tempfile.mkdtemp(), "grim-helper")
    open(fake, "w").write("#!/bin/sh\n"); os.chmod(fake, 0o777)
    assert deps.helper_installed(fake) is False
    assert deps.run_with_heal(["/bin/ls"]).startswith("ERROR")
    # helper: simulation rc!=0 BLOCKS, real install never runs
    from unittest import mock as _mock
    calls = []
    def _fake_run(cmd, **kw):
        calls.append(cmd)
        class R: pass
        r = R(); r.stdout = "vlc\n"; r.stderr = ""
        r.returncode = 0 if "pkgnames" in cmd else 100
        return r
    with _mock.patch.object(gh.subprocess, "run", _fake_run):
        assert gh.main(["x", "apt-install", "vlc"]) == 3
    assert not any(c[:2] == ["/usr/bin/apt-get", "install"]
                   for c in calls), calls
    print("ROUND A REGRESSION TESTS PASSED ✅")
_round_a()
