"""Chief fix H: launcher bootstrap/repair/hash, bundled Rust,
.env creation + placeholder rules, canonical deps, pypdf,
install-input non-tty/id -un, helper threat model, build-zip.
Run: .venv/bin/python tests/test_chief_devops.py"""
import hashlib, os, pathlib, re, shutil, stat, subprocess, sys
import tempfile, unittest, zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
APT = ("libportaudio2 portaudio19-dev python3-venv python3-pyatspi "
       "at-spi2-core libegl1 libxcb-cursor0 xdotool wmctrl xclip "
       "x11-xserver-utils libglib2.0-bin gnome-screenshot scrot "
       "imagemagick ffmpeg brightnessctl pulseaudio-utils wireplumber "
       "alsa-utils playerctl libnotify-bin speech-dispatcher espeak-ng "
       "network-manager bluez power-profiles-daemon upower")

FAKE_VENV_PY = """#!/bin/bash
echo "venv-python $*" >> "$FAKE_LOG"
case "$1" in
  -c) exit 0 ;;
  -m)
    if [ "$2" = pip ]; then
      [ "${FAKE_PIP_FAIL:-}" = 1 ] && [ "$3" = install ] && exit 1
      exit 0
    fi
    echo "AUTOTEST-RAN x11=$GRIM_X11_BIN files=$GRIM_FILES_BIN"; exit 0 ;;
  frontend/main.py|agent.py)
    echo "LAUNCHED $1 x11=$GRIM_X11_BIN files=$GRIM_FILES_BIN"; exit 0 ;;
esac
exit 0
"""
FAKE_PYTHON3 = """#!/bin/bash
echo "python3 $*" >> "$FAKE_LOG"
case "$1" in
  --version) echo "Python ${FAKE_PYVER:-3.11.0}"; exit 0 ;;
  -c) [ "${FAKE_PY_OLD:-}" = 1 ] && exit 1; exit 0 ;;
  -m)
    # python3 -m venv [--system-site-packages] [--upgrade] DIR
    dir="${@: -1}"
    case " $* " in *" --upgrade "*)
      [ "${FAKE_UPGRADE_FAIL:-}" = 1 ] && exit 1 ;;
    esac
    mkdir -p "$dir/bin"
    cp "$FAKE_VENV_PY" "$dir/bin/python"; chmod +x "$dir/bin/python"
    echo "home = /usr" > "$dir/pyvenv.cfg"
    exit 0 ;;
esac
exit 0
"""
GOOD_ENV = ("LIVEKIT_URL=wss://grim-abc123.livekit.cloud\n"
            "LIVEKIT_API_KEY=APIpasteTODOexamplexxx123\n"
            "LIVEKIT_API_SECRET=s3cret-with-paste-and-todo-and-xxx-inside\n"
            "GOOGLE_API_KEY=AIzaExampleTodoPasteXxxRealKey123\n")


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.td = pathlib.Path(tempfile.mkdtemp(prefix="grim-chief-"))
        self.addCleanup(shutil.rmtree, self.td, True)
        self.proj = self.td / "grim-voice-agent"
        (self.proj / "frontend").mkdir(parents=True)
        (self.proj / "frontend/main.py").write_text("# dummy\n")
        for name in ("run-grim.sh", "requirements.txt", ".env.example"):
            shutil.copy(ROOT / name, self.proj / name)
        for sub, binname in (("grim-x11-hands", "grim-x11-hands-linux-x86_64"),
                             ("grim-files", "grim-files-linux-x86_64")):
            d = self.proj / "rust" / sub; d.mkdir(parents=True)
            (d / binname).write_text("#!/bin/sh\n"); (d / binname).chmod(0o755)
        self.fakebin = self.td / "fakebin"; self.fakebin.mkdir()
        self.log = self.td / "fake.log"; self.log.write_text("")
        venv_py = self.td / "fake-venv-python"
        venv_py.write_text(FAKE_VENV_PY); venv_py.chmod(0o755)
        for name, body in (("python3", FAKE_PYTHON3),
                           ("xdg-open", "#!/bin/bash\nexit 0\n"),
                           ("mousepad", "#!/bin/bash\nexit 0\n")):
            p = self.fakebin / name; p.write_text(body); p.chmod(0o755)
        self.home = self.td / "home"; self.home.mkdir()
        self.env = dict(os.environ, PATH=f"{self.fakebin}:/usr/bin:/bin",
                        HOME=str(self.home), FAKE_LOG=str(self.log),
                        FAKE_VENV_PY=str(venv_py))
        for k in ("GRIM_X11_BIN", "GRIM_FILES_BIN", "FAKE_PIP_FAIL",
                  "FAKE_PY_OLD", "FAKE_UPGRADE_FAIL"):
            self.env.pop(k, None)

    def run_grim(self, *args, extra_env=None):
        env = dict(self.env, **(extra_env or {}))
        return subprocess.run(["bash", "run-grim.sh", *args], cwd=self.proj,
                              env=env, capture_output=True, text=True,
                              timeout=60)

    def write_env(self, text=GOOD_ENV):
        (self.proj / ".env").write_text(text)


class TestBootstrap(Sandbox):
    def test_normal_launch_creates_venv_and_stamps_hash(self):
        self.write_env()
        r = self.run_grim()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("LAUNCHED frontend/main.py", r.stdout)
        stamp = (self.proj / ".venv/.grim-requirements.sha256").read_text().strip()
        want = hashlib.sha256(
            (self.proj / "requirements.txt").read_bytes()).hexdigest()
        self.assertEqual(stamp, want)
        self.assertIn("pip install -r requirements.txt", self.log.read_text())

    def test_second_launch_no_pip_then_hash_change_reinstalls(self):
        self.write_env(); self.run_grim()
        self.log.write_text("")
        r = self.run_grim()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("pip install", self.log.read_text())
        with open(self.proj / "requirements.txt", "a") as f:
            f.write("# changed\n")
        r = self.run_grim()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("pip install -r requirements.txt", self.log.read_text())

    def test_broken_venv_repaired_in_place(self):
        self.write_env()
        (self.proj / ".venv/bin").mkdir(parents=True)  # no python/cfg
        r = self.run_grim()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("LAUNCHED", r.stdout)
        self.assertEqual(list(self.proj.glob(".venv.broken-*")), [])

    def test_unrepairable_venv_moved_aside(self):
        self.write_env()
        (self.proj / ".venv/bin").mkdir(parents=True)
        (self.proj / ".venv/marker").write_text("old")
        r = self.run_grim(extra_env={"FAKE_UPGRADE_FAIL": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        asides = list(self.proj.glob(".venv.broken-*"))
        self.assertEqual(len(asides), 1)
        self.assertTrue((asides[0] / "marker").exists())
        self.assertIn("LAUNCHED", r.stdout)

    def test_old_python_refused(self):
        self.write_env()
        r = self.run_grim(extra_env={"FAKE_PY_OLD": "1",
                                     "FAKE_PYVER": "3.9.0"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("Python >= 3.10", r.stdout)
        self.assertNotIn("LAUNCHED", r.stdout)

    def test_fresh_venv_pip_failure_is_fatal(self):
        self.write_env()
        r = self.run_grim(extra_env={"FAKE_PIP_FAIL": "1"})
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("LAUNCHED", r.stdout)

    def test_existing_venv_update_failure_warns_and_starts(self):
        self.write_env(); self.run_grim()
        with open(self.proj / "requirements.txt", "a") as f:
            f.write("# changed\n")
        r = self.run_grim(extra_env={"FAKE_PIP_FAIL": "1"})
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("LAUNCHED", r.stdout)
        self.assertIn("retry", r.stdout)

    def test_bundled_rust_preferred_over_local_bin(self):
        self.write_env()
        local = self.home / ".local/bin"; local.mkdir(parents=True)
        for n in ("grim-x11-hands", "grim-files"):
            (local / n).write_text("#!/bin/sh\n"); (local / n).chmod(0o755)
        r = self.run_grim()
        self.assertIn(f"x11={self.proj}/rust/grim-x11-hands/", r.stdout)
        self.assertIn(f"files={self.proj}/rust/grim-files/", r.stdout)
        self.assertNotIn(".local/bin", r.stdout.split("LAUNCHED")[1])

    def test_preset_rust_env_wins(self):
        self.write_env()
        r = self.run_grim(extra_env={"GRIM_X11_BIN": "/custom/x11"})
        self.assertIn("x11=/custom/x11", r.stdout)

    def test_auto_test_bootstraps_and_says_34(self):
        r = self.run_grim("--auto-test")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("34 checks", r.stdout)
        self.assertIn("AUTOTEST-RAN", r.stdout)


class TestEnv(Sandbox):
    def test_first_run_creates_env_0600(self):
        r = self.run_grim()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        mode = stat.S_IMODE((self.proj / ".env").stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_env_creation_failure_reported(self):
        (self.proj / ".env.example").unlink()
        r = self.run_grim()
        self.assertEqual(r.returncode, 1)
        self.assertIn(".env.example missing", r.stdout)
        self.assertFalse((self.proj / ".env").exists())

    def test_env_symlink_refused(self):
        (self.td / "elsewhere").write_text(GOOD_ENV)
        (self.proj / ".env").symlink_to(self.td / "elsewhere")
        r = self.run_grim()
        self.assertEqual(r.returncode, 1)
        self.assertIn("symlink", r.stdout)

    def test_substring_secrets_accepted(self):
        # GOOD_ENV keys contain paste/todo/example/xxx mid-string
        self.write_env()
        r = self.run_grim()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn(".env incomplete", r.stdout)

    def test_real_placeholders_rejected(self):
        for bad in ("placeholder", "your-api-key", "changeme",
                    "<paste here>", "xxx", "paste-here", ""):
            self.write_env(GOOD_ENV.replace(
                "AIzaExampleTodoPasteXxxRealKey123", bad))
            r = self.run_grim()
            self.assertEqual(r.returncode, 1, bad)
            self.assertIn("GOOGLE_API_KEY", r.stdout)

    def test_example_url_rejected_real_url_ok(self):
        self.write_env(GOOD_ENV.replace(
            "wss://grim-abc123.livekit.cloud", "wss://example.com"))
        self.assertEqual(self.run_grim().returncode, 1)


class TestStatic(unittest.TestCase):
    def read(self, rel):
        return (ROOT / rel).read_text()

    def test_bash_n_all_scripts(self):
        for p in [ROOT / "run-grim.sh"] + sorted((ROOT / "scripts").glob("*.sh")):
            r = subprocess.run(["bash", "-n", str(p)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{p}: {r.stderr}")

    def test_no_stale_text(self):
        for rel in ("run-grim.sh", "README.md"):
            s = self.read(rel)
            self.assertNotIn("15 checks", s, rel)
            self.assertNotIn("READY zip", s, rel)
        self.assertIn("34 checks", self.read("run-grim.sh"))

    def test_canonical_apt_list_consistent(self):
        self.assertIn(f'APT_LINE="sudo apt install -y {APT}"',
                      self.read("run-grim.sh"))
        self.assertIn(f"sudo apt install -y {APT}", self.read("README.md"))

    def test_requirements_complete(self):
        req = self.read("requirements.txt").lower()
        for pkg in ("python-dotenv", "livekit-agents", "google-genai",
                    "playwright", "httpx", "beautifulsoup4", "brotli",
                    "argon2-cffi", "cryptography", "pillow", "mss",
                    "openpyxl", "pyside6-essentials", "pypdf"):
            self.assertIn(pkg, req)

    def test_version_file(self):
        v = self.read("VERSION").strip()
        self.assertRegex(v, r"^\d{4}\.\d{2}\.\d{2}$|^\d+\.\d+\.\d+$")

    def test_install_input_id_un_and_non_tty(self):
        s = self.read("scripts/install-input.sh")
        self.assertIn('USER_NAME="$(id -un)"', s)
        self.assertNotIn('"$USER"', s)
        self.assertIn("[ ! -t 0 ]", s)

    def test_install_input_non_tty_functional(self):
        with tempfile.TemporaryDirectory() as td:
            fakebin = pathlib.Path(td)
            fake_id = fakebin / "id"
            fake_id.write_text('#!/bin/bash\n[ "$1" = -u ] && echo 1000 || '
                               'echo testuser\n')
            fake_id.chmod(0o755)
            env = dict(os.environ, PATH=f"{fakebin}:/usr/bin:/bin")
            r = subprocess.run(
                ["bash", str(ROOT / "scripts/install-input.sh")],
                stdin=subprocess.DEVNULL, capture_output=True,
                text=True, env=env, timeout=30)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("Non-interactive", r.stdout)

    def test_helper_threat_model_documented(self):
        readme = self.read("README.md")
        for needle in ("Helper threat model", "Any process running as",
                       "maintainer scripts as root", "install-deb",
                       "/etc/sudoers.d/grim"):
            self.assertIn(needle, readme)
        helper_sh = self.read("scripts/install-helper.sh")
        self.assertIn("maintainer scripts", helper_sh)  # sudoers comment
        self.assertIn("NOPASSWD: /usr/local/bin/grim-helper", helper_sh)
        helper = self.read("scripts/grim-helper")
        self.assertIn("THREAT MODEL", helper)
        for verb in ("apt-update", "apt-install", "apt-remove",
                     "install-deb"):  # verbs not broken/narrowed
            self.assertIn(verb, helper)


class TestBuildZip(unittest.TestCase):
    def test_build_zip_excludes_and_sha(self):
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "grim.zip"
            r = subprocess.run(
                ["bash", str(ROOT / "scripts/build-zip.sh"), str(out)],
                capture_output=True, text=True, timeout=300)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            digest = hashlib.sha256(out.read_bytes()).hexdigest()
            self.assertIn(digest, r.stdout)
            with zipfile.ZipFile(out) as z:
                names = z.namelist()
                self.assertIn("grim-voice-agent/VERSION", names)
                self.assertIn("grim-voice-agent/.env.example", names)
                self.assertIn("grim-voice-agent/scripts/build-zip.sh", names)
                for n in names:
                    self.assertNotIn("/.venv/", n)
                    self.assertNotIn("/memory/", n)
                    self.assertNotIn("__pycache__", n)
                    self.assertFalse(n.endswith(("/.env", ".pyc")), n)
                info = z.getinfo("grim-voice-agent/run-grim.sh")
                self.assertTrue(info.external_attr >> 16 & 0o111,
                                "run-grim.sh must stay executable")


if __name__ == "__main__":
    unittest.main(verbosity=2)
