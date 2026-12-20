"""security + dev hands tests: mocked _runner only, tmp HOME.
No real service, repo, container or key file is touched/read.
Run: python3 -m unittest tests.test_dept_sec_dev (project root)
or python3 tests/test_dept_sec_dev.py"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hands import dev as DV  # noqa: E402
from hands import security as SEC  # noqa: E402


class FakeRunner:
    """Routes: list of (prefix_tuple_or_callable, (rc,out,err)).
    Unmatched commands = absent tool (127), like a missing binary."""
    def __init__(self, routes=()):
        self.routes = list(routes)
        self.calls = []

    def __call__(self, cmd, timeout):
        self.calls.append((list(cmd), timeout))
        for match, result in self.routes:
            ok = match(cmd) if callable(match) \
                else list(cmd[:len(match)]) == list(match)
            if ok:
                return result(cmd) if callable(result) else result
        return 127, "", f"{cmd[0]}: command not found"


class HomeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home),
                                           "USER": "mirza"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.tmp.cleanup)

    def mkdir(self, rel):
        path = self.home / rel
        path.mkdir(parents=True, exist_ok=True)
        return path

    def sec(self, routes, action, target="", text=""):
        fake = FakeRunner(routes)
        with mock.patch.object(SEC, "_runner", fake):
            out = SEC.action(action, target, text)
        return out, fake

    def dev(self, routes, action, target="", text=""):
        fake = FakeRunner(routes)
        with mock.patch.object(DV, "_runner", fake):
            out = DV.action(action, target, text)
        return out, fake


class TestClassification(HomeCase):
    def test_security_actions_complete(self):
        self.assertEqual(len(SEC.ACTIONS), 21)
        self.assertEqual(len(set(SEC.ACTIONS)), 21)
        self.assertEqual(set(SEC.ACTIONS),
                         set(SEC.READ_ONLY) | set(SEC.CONFIRM_ACTIONS))
        self.assertFalse(SEC.READ_ONLY & SEC.CONFIRM_ACTIONS)
        for a in ("privacy_camera", "privacy_mic", "privacy_location",
                  "user_create", "user_delete", "password_change"):
            self.assertTrue(SEC.needs_confirm(a), a)
        for a in ("security_status", "users_list", "ssh_keys_list",
                  "firewall_status_ref", "audit_recent"):
            self.assertFalse(SEC.needs_confirm(a), a)
            self.assertIn(a, SEC.READ_ONLY)
        self.assertTrue(SEC.needs_confirm(" PRIVACY_CAMERA "))
        self.assertFalse(SEC.needs_confirm("nope"))

    def test_dev_actions_complete(self):
        self.assertEqual(len(DV.ACTIONS), 20)
        self.assertEqual(len(set(DV.ACTIONS)), 20)
        self.assertEqual(set(DV.ACTIONS),
                         set(DV.READ_ONLY) | set(DV.CONFIRM_ACTIONS))
        self.assertFalse(DV.READ_ONLY & DV.CONFIRM_ACTIONS)
        for a in ("git_commit", "build_run", "test_run"):
            self.assertTrue(DV.needs_confirm(a), a)
        for a in ("dev_versions", "git_status", "docker_list",
                  "project_info", "compose_list"):
            self.assertFalse(DV.needs_confirm(a), a)
            self.assertIn(a, DV.READ_ONLY)

    def test_unknown_actions_no_runner(self):
        out, fake = self.sec([], "rm_rf_everything")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.calls, [])
        out, fake = self.dev([], "shell_exec", "", "id")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.calls, [])


class TestAbsentGraceful(HomeCase):
    def test_security_read_only_absent_is_skip(self):
        for a in sorted(SEC.READ_ONLY):
            out, _ = self.sec([], a, "mirza" if a == "user_info" else "")
            self.assertTrue(out.startswith("SKIP:"), (a, out))
            self.assertIn("not available", out, a)

    def test_security_mutating_absent_is_error(self):
        for a in ("privacy_camera", "privacy_mic", "privacy_location"):
            out, _ = self.sec([], a)
            self.assertTrue(out.startswith("ERROR"), (a, out))
            self.assertNotIn("SKIP", out, a)

    def test_dev_read_only_absent_is_skip(self):
        repo = self.mkdir("repo")
        (repo / "docker-compose.yml").write_text("services: {}\n")
        targets = {a: str(repo) for a in
                   ("git_status", "git_log", "git_diff_stat",
                    "git_branch", "compose_list")}
        for a in sorted(DV.READ_ONLY):
            if a == "project_info":
                continue  # filesystem summary, tested separately
            out, _ = self.dev([], a, targets.get(a, ""))
            self.assertTrue(out.startswith("SKIP:"), (a, out))
            self.assertIn("not available", out, a)

    def test_dev_mutating_absent_is_error(self):
        repo = self.mkdir("repo")
        (repo / "Makefile").write_text("all:\n\techo hi\n")

        def dirty_git(cmd):
            if "status" in cmd:
                return 0, " M file.py\n", ""
            return 127, "", "git: command not found"
        out, _ = self.dev([(("git",), dirty_git)], "git_commit",
                          str(repo), "msg")
        self.assertTrue(out.startswith("ERROR"), out)
        for a in ("build_run", "test_run"):
            out, _ = self.dev([], a, str(repo), "make")
            self.assertTrue(out.startswith("ERROR"), (a, out))
            self.assertNotIn("SKIP", out, a)


class TestManualOnlyAndPasswords(HomeCase):
    def test_user_password_actions_manual_only_no_runner(self):
        for a in ("user_create", "user_delete", "password_change"):
            out, fake = self.sec([], a, "newuser", "hunter2-secret")
            self.assertTrue(out.startswith("ERROR"), (a, out))
            self.assertIn("manual-only", out, a)
            self.assertIn("never types, reads or stores passwords",
                          out, a)
            self.assertNotIn("hunter2-secret", out, a)
            self.assertEqual(fake.calls, [], a)

    def test_ssh_keys_names_only_never_contents(self):
        ssh = self.mkdir(".ssh")
        (ssh / "id_ed25519").write_text(
            "-----BEGIN OPENSSH PRIVATE KEY-----\nSECRETKEYDATA\n")
        (ssh / "id_ed25519.pub").write_text("ssh-ed25519 AAAAPUB\n")
        (ssh / "known_hosts").write_text("host ssh-ed25519 AAAA\n")
        out, fake = self.sec([], "ssh_keys_list")
        self.assertIn("id_ed25519 — private key", out)
        self.assertIn("id_ed25519.pub — public key", out)
        self.assertIn("known_hosts", out)
        self.assertNotIn("SECRETKEYDATA", out)
        self.assertNotIn("AAAAPUB", out)
        self.assertEqual(fake.calls, [])

    def test_users_list_never_password_field(self):
        sample = ("root:x:0:0:root:/root:/bin/bash\n"
                  "daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin\n"
                  "mirza:x:1000:1000:Mirza:/home/mirza:/bin/bash\n")
        out, fake = self.sec([(("getent", "passwd"), (0, sample, ""))],
                             "users_list")
        self.assertIn("mirza (uid 1000", out)
        self.assertIn("1 system", out)
        self.assertNotIn(":x:", out)
        self.assertEqual(fake.calls[0][0], ["getent", "passwd"])


class TestSecurityRouting(HomeCase):
    def test_groups_and_user_info(self):
        groups = ("sudo:x:27:mirza\nmirza:x:1000:\n"
                  "daemon:x:1:\ndocker:x:999:mirza\n")
        out, _ = self.sec([(("getent", "group"), (0, groups, ""))],
                          "groups_list")
        self.assertIn("sudo (gid 27): mirza", out)
        self.assertIn("docker", out)

        def route(cmd):
            if cmd[0] == "id":
                return 0, ("uid=1000(mirza) gid=1000(mirza) "
                           "groups=1000(mirza),27(sudo)\n"), ""
            return 0, "mirza:x:1000:1000:Mirza:/home/mirza:/bin/bash\n", ""
        out, _ = self.sec([(lambda c: True, route)], "user_info",
                          "mirza")
        self.assertIn("uid: 1000", out)
        self.assertIn("sudo", out)
        self.assertIn("shell: /bin/bash", out)
        self.assertNotIn(":x:", out)

    def test_user_info_invalid_and_missing(self):
        for target in ("mirza; rm -rf /", "-root", "MiRzA", "a b"):
            out, fake = self.sec([], "user_info", target)
            self.assertTrue(out.startswith("ERROR"), out)
            self.assertIn("invalid", out, out)
            self.assertEqual(fake.calls, [])
        out, _ = self.sec(
            [(("id",), (1, "", "id: 'ghost': no such user"))],
            "user_info", "ghost")
        self.assertIn("no such user", out)

    def test_polkit_apparmor_secureboot_keyring(self):
        out, _ = self.sec(
            [(("pkaction",), (0, "org.freedesktop.policykit.exec\n"
                                 "org.gnome.controlcenter.user\n", "")),
             (("systemctl",), (0, "active\n", ""))], "polkit_info")
        self.assertIn("service active", out)
        self.assertIn("2 registered actions", out)

        sample = ("apparmor module is loaded.\n"
                  "42 profiles are loaded.\n"
                  "40 profiles are in enforce mode.\n"
                  "2 profiles are in complain mode.\n")
        out, _ = self.sec([(("aa-status",), (0, sample, ""))],
                          "apparmor_status")
        self.assertIn("42 profiles loaded", out)
        self.assertIn("40 enforce", out)
        out, _ = self.sec(
            [(("aa-status",), (1, "", "Permission denied: must be root")),
             (("systemctl",), (0, "active\n", ""))],
            "apparmor_status")
        self.assertIn("service active", out)
        self.assertIn("need root", out)

        out, _ = self.sec([(("mokutil",), (0, "SecureBoot enabled\n",
                                           ""))],
                          "secureboot_status")
        self.assertIn("Secure Boot: enabled", out)
        out, _ = self.sec([(("mokutil",), (0, "SecureBoot disabled\n",
                                           ""))],
                          "secureboot_status")
        self.assertIn("disabled", out)

        out, _ = self.sec(
            [(("busctl",), (0, "PID=1234\nComm=gnome-keyring-d\n", ""))],
            "keyring_status")
        self.assertIn("Secret Service available", out)
        self.assertIn("never reads stored secrets", out)

    def test_privacy_status_and_toggles_verified(self):
        state = {("org.gnome.desktop.privacy", "disable-camera"): "false",
                 ("org.gnome.desktop.privacy",
                  "disable-microphone"): "true",
                 ("org.gnome.system.location", "enabled"): "true"}

        def gsettings(cmd):
            schema, key = cmd[2], cmd[3]
            if cmd[1] == "get":
                return 0, state[(schema, key)] + "\n", ""
            state[(schema, key)] = cmd[4]
            return 0, "", ""
        routes = [(("gsettings",), gsettings)]
        out, _ = self.sec(routes, "privacy_status")
        self.assertIn("camera: on", out)
        self.assertIn("microphone: off", out)
        self.assertIn("location: on", out)

        out, fake = self.sec(routes, "privacy_camera")  # toggle off
        self.assertIn("Camera disabled (off)", out)
        self.assertIn("verified", out)
        self.assertEqual(state[("org.gnome.desktop.privacy",
                                "disable-camera")], "true")
        out, _ = self.sec(routes, "privacy_mic", "", "on")
        self.assertIn("Microphone enabled (on)", out)
        out, _ = self.sec(routes, "privacy_location", "", "off")
        self.assertIn("Location disabled (off)", out)
        self.assertEqual(state[("org.gnome.system.location",
                                "enabled")], "false")
        out, fake = self.sec(routes, "privacy_camera", "",
                             "on; rm -rf /")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.calls, [])

    def test_privacy_toggle_not_sticking_is_error(self):
        def gsettings(cmd):
            return 0, "false\n", ""  # get always false, set lies
        out, _ = self.sec([(("gsettings",), gsettings)],
                          "privacy_location", "", "on")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("did not stick", out)

    def test_security_updates_firewall_luks_session_audit(self):
        sample = ("Listing... Done\n"
                  "openssl/noble-security 3.0.13 amd64 "
                  "[upgradable from: 3.0.10]\n"
                  "htop/noble-updates 3.3 amd64 [upgradable]\n")
        out, _ = self.sec([(("apt", "list"), (0, sample, ""))],
                          "security_updates")
        self.assertIn("Security updates pending (1 of 2", out)
        self.assertIn("openssl", out)
        self.assertNotIn("htop 3.3", out)

        out, _ = self.sec(
            [(("ufw",), (0, "Status: active\n"
                            "22/tcp ALLOW Anywhere\n"
                            "80/tcp DENY Anywhere\n", ""))],
            "firewall_status_ref")
        self.assertIn("Firewall (ufw): active", out)
        self.assertIn("2 rules", out)
        out, _ = self.sec([(("ufw",), (0, "Status: inactive\n", ""))],
                          "firewall_status_ref")
        self.assertIn("inactive", out)
        out, _ = self.sec(
            [(("ufw",), (1, "", "ERROR: You need to be root"))],
            "firewall_status_ref")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("sudo ufw status", out)

        lsblk = ("nvme0n1 crypto_LUKS 200G\n"
                 "└─nvme0n1p3 crypt 200G /\n"
                 "sda ext4 500G /media/data\n")
        out, _ = self.sec([(("lsblk",), (0, lsblk, ""))], "luks_info")
        self.assertIn("LUKS volumes (2)", out)
        self.assertIn("unlocked", out)

        with mock.patch.dict(os.environ, {"XDG_SESSION_ID": "2",
                                          "XDG_SESSION_TYPE": "x11"}):
            out, fake = self.sec(
                [(("loginctl",),
                  (0, "Name=mirza\nType=x11\nState=active\n"
                      "LockedHint=no\nRemote=no\nActive=yes\n", ""))],
                "session_security")
        self.assertIn("type: x11", out)
        self.assertIn("locked: no", out)
        self.assertIn("show-session", fake.calls[0][0])

        out, _ = self.sec(
            [(("ausearch",),
              (0, "type=USER_AUTH msg=audit(1): user=mirza\n", ""))],
            "audit_recent")
        self.assertIn("USER_AUTH", out)
        out, _ = self.sec(
            [(("ausearch",), (1, "", "ausearch: Permission denied")),
             (("journalctl",),
              (0, "Dec 19 host kernel: audit: type=1400 apparmor\n",
               ""))], "audit_recent")
        self.assertIn("kernel journal", out)
        self.assertIn("apparmor", out)

    def test_security_status_aggregate_partial(self):
        routes = [(("mokutil",), (0, "SecureBoot enabled\n", "")),
                  (("ufw",), (0, "Status: active\n", ""))]
        out, _ = self.sec(routes, "security_status")
        self.assertIn("Security status", out)
        self.assertIn("Secure Boot: enabled", out)
        self.assertIn("unavailable:", out)
        self.assertFalse(out.startswith("SKIP"), out)


class TestPathEscapeRejected(HomeCase):
    def test_outside_home_never_runs(self):
        cases = [("git_status", "/etc"), ("git_log", "/etc/passwd"),
                  ("git_branch", "../../etc"),
                  ("git_diff_stat", "~/../../etc"),
                  ("git_commit", "/etc"),
                  ("build_run", "/usr"),
                  ("test_run", "../outside"),
                  ("compose_list", "/etc"),
                  ("project_info", "/etc")]
        for a, t in cases:
            out, fake = self.dev([], a, t, "make" if "run" in a
                                 else "msg")
            self.assertTrue(out.startswith("ERROR"), (a, t, out))
            self.assertIn("inside your home", out, (a, t, out))
            self.assertEqual(fake.calls, [], (a, t))

    def test_symlink_escape_rejected(self):
        link = self.home / "escape"
        try:
            link.symlink_to("/etc", target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        out, fake = self.dev([], "git_status", str(link))
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.calls, [])

    def test_relative_inside_home_ok_and_missing_dir(self):
        repo = self.mkdir("projects/repo")
        out, fake = self.dev(
            [(("git",), (0, "## main\n", ""))],
            "git_status", "projects/repo")
        self.assertIn("clean", out)
        self.assertEqual(fake.calls[0][0][2], str(repo))
        out, fake = self.dev([], "git_status", "no-such-dir")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("does not exist", out)
        self.assertEqual(fake.calls, [])


class TestDevRouting(HomeCase):
    def test_dev_versions_partial(self):
        def route(cmd):
            versions = {"python3": "Python 3.12.3",
                        "node": "v20.11.0", "git": "git version 2.43.0"}
            if cmd[0] in versions:
                return 0, versions[cmd[0]] + "\n", ""
            return 127, "", f"{cmd[0]}: command not found"
        out, _ = self.dev([(lambda c: True, route)], "dev_versions")
        self.assertIn("Python: Python 3.12.3", out)
        self.assertIn("Node: v20.11.0", out)
        self.assertIn("not installed:", out)
        self.assertIn("Rust", out)

    def test_toolchain_infos(self):
        cases = [
            ("python_info", {"python3": "Python 3.12.3"}, "Python 3.12"),
            ("node_info", {"node": "v20.11.0", "npm": "10.2.4"},
             "npm: 10.2.4"),
            ("rust_info", {"rustc": "rustc 1.79.0",
                           "cargo": "cargo 1.79.0"}, "cargo 1.79"),
            ("gcc_info", {"gcc": "gcc (Ubuntu) 13.2.0",
                          "g++": "g++ 13.2.0"}, "gcc (Ubuntu)"),
        ]
        for action, versions, needle in cases:
            def route(cmd, versions=versions):
                if cmd[0] in versions:
                    return 0, versions[cmd[0]] + "\n", ""
                return 127, "", "command not found"
            out, _ = self.dev([(lambda c: True, route)], action)
            self.assertIn(needle, out, action)
        out, _ = self.dev(
            [(("java",), (0, "", 'openjdk version "21.0.3"\n')),
             (("javac",), (0, "javac 21.0.3\n", ""))], "java_info")
        self.assertIn("openjdk", out)
        out, _ = self.dev(
            [(("go", "version"), (0, "go version go1.22.0 linux/amd64\n",
                                  "")),
             (("go", "env"), (0, "/home/mirza/go\n", ""))], "go_info")
        self.assertIn("go1.22.0", out)
        self.assertIn("GOPATH", out)

    def test_git_read_actions(self):
        repo = self.mkdir("repo")
        out, _ = self.dev(
            [(("git",), (0, "## main...origin/main\n M a.py\n"
                            "?? new.txt\n", ""))],
            "git_status", str(repo))
        self.assertIn("2 changed file(s)", out)
        self.assertIn("main...origin/main", out)
        out, fake = self.dev(
            [(("git",), (0, "abc1234 fix bug\ndef5678 add feat\n", ""))],
            "git_log", str(repo), "5")
        self.assertIn("abc1234 fix bug", out)
        self.assertEqual(fake.calls[0][0][-1], "5")
        out, fake = self.dev([], "git_log", str(repo), "5; rm -rf /")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.calls, [])
        out, _ = self.dev(
            [(("git",), (0, " a.py | 4 ++--\n 1 file changed\n", ""))],
            "git_diff_stat", str(repo))
        self.assertIn("1 file changed", out)
        out, _ = self.dev(
            [(("git",), (0, "* main\n  dev\n  feature/x\n", ""))],
            "git_branch", str(repo))
        self.assertIn("current branch main", out)
        self.assertIn("3 branch(es)", out)
        out, _ = self.dev(
            [(("git",), (128, "", "fatal: not a git repository"))],
            "git_status", str(repo))
        self.assertIn("not a git repository", out)

    def test_git_commit_clean_refused_dirty_verified(self):
        repo = self.mkdir("repo")
        out, fake = self.dev([(("git",), (0, "", ""))], "git_commit",
                             str(repo), "msg")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("clean", out)
        self.assertEqual(len(fake.calls), 1)  # status only

        def git(cmd):
            if "status" in cmd:
                return 0, " M a.py\n?? b.py\n", ""
            if "log" in cmd:
                return 0, "abc1234 fix: thing; rm -rf /\n", ""
            return 0, "", ""
        out, fake = self.dev([(("git",), git)], "git_commit",
                             str(repo), "fix: thing; rm -rf /")
        self.assertIn("Committed 2 changed file(s)", out)
        self.assertIn("verified", out)
        commit_call = [c for c, _ in fake.calls if "commit" in c][0]
        # message is ONE argv element, never shell-interpreted
        self.assertEqual(commit_call[-2:], ["-m", "fix: thing; rm -rf /"])
        self.assertIn(["git", "-C", str(repo), "add", "-A"],
                      [c for c, _ in fake.calls])

        out, fake = self.dev([], "git_commit", str(repo), "")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertEqual(fake.calls, [])

    def test_build_test_allowlist_exact_argv(self):
        proj = self.mkdir("proj")
        (proj / "Makefile").write_text("all:\n\techo build\n"
                                       "test:\n\techo test\n")
        (proj / "Cargo.toml").write_text("[package]\n")
        (proj / "package.json").write_text("{}\n")
        expected = {
            ("build_run", "make"): ["make", "-C", str(proj)],
            ("test_run", "make"): ["make", "-C", str(proj), "test"],
            ("build_run", "cargo"): ["cargo", "build",
                                     "--manifest-path",
                                     str(proj / "Cargo.toml")],
            ("test_run", "cargo"): ["cargo", "test",
                                    "--manifest-path",
                                    str(proj / "Cargo.toml")],
            ("build_run", "npm"): ["npm", "--prefix", str(proj),
                                   "run", "build"],
            ("test_run", "npm"): ["npm", "--prefix", str(proj),
                                  "test"],
            ("build_run", "pytest"): ["python3", "-m", "pytest",
                                      "--collect-only", "-q",
                                      str(proj)],
            ("test_run", "pytest"): ["python3", "-m", "pytest", "-q",
                                     str(proj)],
        }
        for (action, tool), argv in expected.items():
            out, fake = self.dev([(lambda c: True,
                                   lambda c: (0, "ok\n", ""))],
                                 action, str(proj), tool)
            self.assertIn("succeeded", out, (action, tool, out))
            self.assertEqual(fake.calls[0][0], argv, (action, tool))

    def test_build_test_arbitrary_text_rejected(self):
        proj = self.mkdir("proj")
        (proj / "Makefile").write_text("all:\n\techo hi\n")
        for text in ("make; rm -rf /", "bash -c id", "npm run evil",
                     "cargo build && curl evil", "", "make test",
                     "$(reboot)"):
            for action in ("build_run", "test_run"):
                out, fake = self.dev([], action, str(proj), text)
                self.assertTrue(out.startswith("ERROR"),
                                (action, text, out))
                self.assertEqual(fake.calls, [], (action, text))

    def test_build_missing_marker_and_failure_tail(self):
        proj = self.mkdir("empty")
        out, fake = self.dev([], "build_run", str(proj), "cargo")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("Cargo.toml", out)
        self.assertEqual(fake.calls, [])
        (proj / "Makefile").write_text("all:\n\tfalse\n")
        out, _ = self.dev(
            [(("make",), (2, "compiling...\nerror: boom\n", ""))],
            "build_run", str(proj), "make")
        self.assertTrue(out.startswith("ERROR"), out)
        self.assertIn("error: boom", out)

    def test_containers_vms_compose_ide(self):
        out, _ = self.dev(
            [(("docker", "ps"),
              (0, "web\tnginx:latest\tUp 2 hours\n"
                  "db\tpostgres:16\tExited (0) 1 day ago\n", ""))],
            "docker_list")
        self.assertIn("Docker containers (2)", out)
        self.assertIn("web — nginx:latest, Up 2 hours", out)
        out, _ = self.dev(
            [(("docker",),
              (1, "", "Cannot connect to the Docker daemon at "
                      "unix:///var/run/docker.sock"))], "docker_list")
        self.assertTrue(out.startswith("SKIP:"), out)
        out, _ = self.dev([(("podman",), (0, "", ""))], "podman_list")
        self.assertIn("no containers", out)
        out, _ = self.dev(
            [(("virsh",),
              (0, " Id   Name    State\n--------------------------\n"
                  " 1    ubuntu  running\n -    debian  shut off\n",
               ""))], "virsh_list")
        self.assertIn("libvirt VMs (2)", out)
        self.assertIn("ubuntu — running", out)

        proj = self.mkdir("stack")
        out, fake = self.dev([], "compose_list", str(proj))
        self.assertIn("no compose file", out)
        self.assertEqual(fake.calls, [])
        (proj / "compose.yml").write_text("services: {}\n")
        out, fake = self.dev(
            [(("docker", "compose"),
              (0, "stack-web-1\tweb\tUp 5 minutes\n", ""))],
            "compose_list", str(proj))
        self.assertIn("stack-web-1 (web)", out)
        self.assertIn("--project-directory", fake.calls[0][0])

        out, _ = self.dev(
            [(("which",), (0, "/usr/bin/code\n/usr/bin/gedit\n", ""))],
            "ide_list")
        self.assertIn("code", out)
        self.assertIn("gedit", out)
        out, _ = self.dev([(("which",), (1, "", ""))], "ide_list")
        self.assertIn("none of the known ones", out)

    def test_project_info_markers(self):
        proj = self.mkdir("app")
        (proj / ".git").mkdir()
        (proj / "package.json").write_text("{}\n")
        (proj / "main.py").write_text("print(1)\n")
        (proj / "util.py").write_text("x = 1\n")
        (proj / "src").mkdir()
        out, fake = self.dev([], "project_info", str(proj))
        self.assertIn("git repo", out)
        self.assertIn("Node/npm", out)
        self.assertIn("Python×2", out)
        self.assertEqual(fake.calls, [])


class TestOutputCap(HomeCase):
    def test_long_outputs_capped_1200(self):
        sample = "\n".join(
            f"pkg{i}/noble-security 1.0 amd64" for i in range(300))
        out, _ = self.sec([(("apt", "list"), (0, sample, ""))],
                          "security_updates")
        self.assertLessEqual(len(out), 1200)
        repo = self.mkdir("repo")
        log = "\n".join(f"hash{i} " + "x" * 100 for i in range(50))
        out, _ = self.dev([(("git",), (0, log, ""))], "git_log",
                          str(repo), "50")
        self.assertLessEqual(len(out), 1200)
        containers = "\n".join(f"c{i}\timg\tUp" for i in range(100))
        out, _ = self.dev([(("docker",), (0, containers, ""))],
                          "docker_list")
        self.assertLessEqual(len(out), 1200)
        self.assertIn("more", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
