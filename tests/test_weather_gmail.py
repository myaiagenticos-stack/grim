"""Weather + Gmail mock tests 🌦️📧 no real key/account touched."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import env_config, island_events
from hands import gmail_hands, weather

GOOD = {"LIVEKIT_URL": "wss://x.livekit.cloud",
        "LIVEKIT_API_KEY": "APIxxxxxxxx",
        "LIVEKIT_API_SECRET": "secretxxxxxxxx",
        "GOOGLE_API_KEY": "AIzaSyxxxxxxxx"}


class EnvOptionalTest(unittest.TestCase):
    def test_optional_empty_ok_and_saved_masked(self):
        self.assertEqual(env_config.validate_env(GOOD), [])
        vals = dict(GOOD, OPENWEATHER_API_KEY="owkey1234567890",
                    GMAIL_ADDRESS="mirza@gmail.com",
                    GMAIL_APP_PASSWORD="abcd efgh ijkl mnop")
        self.assertEqual(env_config.validate_env(vals), [])
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env"
            env_config.save_env(vals, p)
            self.assertEqual(oct(p.stat().st_mode)[-3:], "600")
            text = p.read_text()
            for k in env_config.OPTIONAL_KEYS:
                self.assertIn(k + "=", text)
            masked = env_config.masked_status(vals)
            self.assertNotIn("owkey1234567890", str(masked))
            self.assertNotIn("abcd", str(masked["GMAIL_APP_PASSWORD"]))

    def test_gmail_pair_and_bad_email(self):
        bad = dict(GOOD, GMAIL_ADDRESS="not-an-email",
                   GMAIL_APP_PASSWORD="abcd efgh ijkl mnop")
        self.assertTrue(any("GMAIL_ADDRESS" in e
                            for e in env_config.validate_env(bad)))
        half = dict(GOOD, GMAIL_ADDRESS="mirza@gmail.com")
        self.assertTrue(any("dono" in e
                            for e in env_config.validate_env(half)))


class WeatherTest(unittest.TestCase):
    def test_no_key_setup_instruction(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            r = weather.weather("Lahore")
        self.assertIn("OPENWEATHER_API_KEY", r["error"])
        self.assertIn("ENV dialog", r["error"])

    def test_aliases_pakistan(self):
        self.assertEqual(weather.resolve_city("rahim yar khan"),
                         ("Rahim Yar Khan", "PK"))
        self.assertEqual(weather.resolve_city("RY Khan"),
                         ("Rahim Yar Khan", "PK"))
        self.assertEqual(weather.resolve_city("hyderabad"),
                         ("Hyderabad", "PK"))

    def test_current_and_forecast_mock(self):
        def fake_get(path, params, timeout=12.0):
            if path.startswith("/geo"):
                return [{"name": "Rahim Yar Khan", "country": "PK",
                         "lat": 28.42, "lon": 70.29}]
            if path.endswith("/weather"):
                return {"main": {"temp": 31.4, "feels_like": 34.1,
                                 "humidity": 40, "pressure": 1008},
                        "wind": {"speed": 3.2},
                        "weather": [{"description": "clear sky"}],
                        "sys": {"country": "PK"}}
            return {"list": [
                {"dt_txt": "2026-12-20 12:00:00",
                 "main": {"temp": 30}, "weather": [{"main": "Clear"}]},
                {"dt_txt": "2026-12-21 12:00:00",
                 "main": {"temp": 28}, "weather": [{"main": "Rain"}]}]}
        with mock.patch.dict(os.environ,
                             {"OPENWEATHER_API_KEY": "testkey123"}), \
                mock.patch.object(weather, "_get", fake_get):
            r = weather.weather("rahim yar khan", forecast=True)
        self.assertIn("31 degree", r["voice"])
        self.assertTrue(any("Temperature" in k for k, _ in r["rows"]))
        self.assertLessEqual(len(r["rows"]), 8)


class FakeIMAP:
    def __init__(self):
        self.stored = []
        self.copied = []
    def login(self, a, p): pass
    def select(self, folder, readonly=True): return ("OK", [b"2"])
    def uid(self, cmd, *args):
        if cmd == "search":
            crit = args[-1]
            return ("OK", [b"101" if "UNSEEN" in crit else b"101 102"])
        if cmd == "fetch":
            uid = args[0]
            if "HEADER" in args[1]:
                raw = (b"From: Ali <ali@example.com>\r\n"
                       b"Subject: Salam bro\r\n"
                       b"Date: Sat, 19 Dec 2026 10:00:00 +0500\r\n\r\n")
                return ("OK", [(b"1 (FLAGS (\\Recent) BODY[HEADER] {9}",
                                 raw)])
            raw = (b"From: Ali <ali@example.com>\r\nTo: mirza@gmail.com\r\n"
                   b"Subject: Salam bro\r\n"
                   b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
                   b"Kal milte hain bro.\r\n")
            return ("OK", [(b"1 (RFC822 {9}", raw)])
        if cmd == "store":
            self.stored.append(args); return ("OK", [b""])
        if cmd == "copy":
            self.copied.append(args); return ("OK", [b""])
        return ("OK", [b""])
    def expunge(self): return ("OK", [b""])
    def list(self):
        return ("OK", [b'(\\HasNoChildren) "/" "INBOX"',
                       b'(\\HasNoChildren) "/" "[Gmail]/Spam"'])
    def logout(self): return ("BYE", [b""])


class GmailTest(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(
            os.environ, {"GMAIL_ADDRESS": "mirza@gmail.com",
                          "GMAIL_APP_PASSWORD": "abcd efgh ijkl mnop"})
        self.env.start()
        self.fake = FakeIMAP()
        self.imap = mock.patch.object(gmail_hands, "_imap",
                                      lambda: self.fake)
        self.imap.start()

    def tearDown(self):
        self.imap.stop(); self.env.stop()

    def test_no_creds_setup(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            r = gmail_hands.gmail("list")
        self.assertIn("GMAIL_APP_PASSWORD", r["error"])

    def test_unread_list_read_search_spam_labels(self):
        self.assertIn("1 unread", gmail_hands.gmail("unread")["voice"])
        r = gmail_hands.gmail("list")
        self.assertIn("Salam bro", r["text"])
        self.assertTrue(r["rows"])
        r = gmail_hands.gmail("read", target="101")
        self.assertIn("Kal milte hain", r["text"])
        self.assertIn("Salam", gmail_hands.gmail(
            "search", target="Salam")["text"])
        self.assertIn("spam", gmail_hands.gmail("spam")["title"].lower())
        self.assertIn("INBOX", gmail_hands.gmail("labels")["text"])

    def test_send_reply_forward_mock_smtp(self):
        sent = []
        class FakeSMTP:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def login(self, a, p): pass
            def send_message(self, msg): sent.append(msg)
        with mock.patch.object(gmail_hands.smtplib, "SMTP_SSL",
                               lambda *a, **k: FakeSMTP()):
            r = gmail_hands.gmail("send", target="ali@example.com",
                                  subject="Hi", text="Salam")
            self.assertIn("bhej di", r["voice"])
            gmail_hands.gmail("reply", target="101", text="Walaikum")
            gmail_hands.gmail("forward", target="101",
                              subject="x@example.com", text="dekho")
        self.assertEqual(len(sent), 3)
        self.assertEqual(sent[1]["To"], "ali@example.com")
        self.assertTrue(sent[1]["Subject"].startswith("Re:"))
        self.assertIn("Forwarded", sent[2].get_content())

    def test_trash_archive_star_mark(self):
        gmail_hands.gmail("trash", target="101")
        gmail_hands.gmail("archive", target="102")
        gmail_hands.gmail("star", target="101")
        gmail_hands.gmail("mark_read", target="101")
        self.assertEqual(len(self.fake.copied), 2)
        self.assertTrue(self.fake.stored)


class IslandToolsTest(unittest.TestCase):
    def test_weather_gmail_own_phase(self):
        self.assertIn("weather", island_events.TOOL_NAMES)
        self.assertIn("gmail_action", island_events.TOOL_NAMES)
        sigs = island_events.all_phase_signatures()
        self.assertEqual(len(sigs), len(set(sigs.values())))
        self.assertNotEqual(sigs["tool:weather"],
                            sigs["tool:gmail_action"])


if __name__ == "__main__":
    unittest.main()
