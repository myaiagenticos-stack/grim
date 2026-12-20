"""AppImage/drop/ENV regressions: env save/load/validate/redact,
drop file analysis (text/code/zip/folder/url/missing)."""
import os
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import drop_analyze, env_config  # noqa: E402

GOOD = {"LIVEKIT_URL": "wss://grim-abc.livekit.cloud",
        "LIVEKIT_API_KEY": "APItestkey123",
        "LIVEKIT_API_SECRET": "secretvalue456",
        "GOOGLE_API_KEY": "AIzaSyTestKey789"}


class EnvConfig(unittest.TestCase):
    def test_save_load_0600_and_mask(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "grim" / ".env"
            env_config.save_env(GOOD, path)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(env_config.read_env_file(path), GOOD)
            masked = env_config.masked_status(GOOD)
            for key, value in GOOD.items():
                self.assertNotIn(value, masked[key])

    def test_validate_rejects_bad_without_leaking(self):
        bad = dict(GOOD, LIVEKIT_URL="https://x", GOOGLE_API_KEY="xxx")
        errors = env_config.validate_env(bad)
        self.assertTrue(any("LIVEKIT_URL" in e for e in errors))
        self.assertTrue(any("GOOGLE_API_KEY" in e for e in errors))
        self.assertNotIn("xxx", " ".join(errors).replace(
            "GOOGLE_API_KEY", ""))

    def test_config_first_project_fallback_env_wins(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            proj = home / "proj"; proj.mkdir()
            (proj / ".env").write_text(
                "LIVEKIT_URL=wss://project.example\n"
                "GOOGLE_API_KEY=projectkey123\n")
            cfg = home / ".config" / "grim"; cfg.mkdir(parents=True)
            (cfg / ".env").write_text(
                "LIVEKIT_URL=wss://config.example\n")
            old = os.environ.get("HOME")
            os.environ["HOME"] = str(home)
            try:
                env = {"GOOGLE_API_KEY": "realenvkey999"}
                merged = env_config.load_env_files(proj, environ=env)
            finally:
                if old is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = old
            self.assertEqual(merged["LIVEKIT_URL"],
                             "wss://config.example")
            self.assertEqual(env["LIVEKIT_URL"],
                             "wss://config.example")
            self.assertEqual(env["GOOGLE_API_KEY"], "realenvkey999")


class DropAnalyze(unittest.TestCase):
    def test_code_file(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "hello.py"
            f.write_text("print('hi')\n# comment\n")
            card = drop_analyze.analyze_drop([f.as_uri()], "")
            self.assertEqual(card["kind"], "code")
            self.assertIn("Python", card["summary"])
            self.assertIn("open", card["actions"])

    def test_zip_lists_without_unzip(self):
        with tempfile.TemporaryDirectory() as td:
            z = Path(td) / "a.zip"
            with zipfile.ZipFile(z, "w") as zf:
                zf.writestr("one.txt", "1")
                zf.writestr("two.txt", "2")
            card = drop_analyze.analyze_path(z)
            self.assertEqual(card["kind"], "archive")
            self.assertIn("2 files", card["summary"])

    def test_folder_url_text_missing(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "x.txt").write_text("x")
            self.assertEqual(
                drop_analyze.analyze_path(td)["kind"], "folder")
        self.assertEqual(drop_analyze.analyze_drop(
            ["https://example.com"], "")["kind"], "url")
        self.assertEqual(drop_analyze.analyze_drop(
            [], "hello grim bro")["kind"], "text")
        self.assertEqual(drop_analyze.analyze_path(
            "/no/such/file.png")["kind"], "missing")

    def test_secret_preview_redacted(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "note.txt"
            f.write_text("api_key=supersecretvalue123\nhello\n")
            card = drop_analyze.analyze_path(f)
            blob = str(card["rows"])
            self.assertNotIn("supersecretvalue123", blob)


if __name__ == "__main__":
    unittest.main()
