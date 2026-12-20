"""data + productivity_media tests: temp HOME + mocked _runner only.
Run: python3 -m unittest tests.test_dept_data_prod (project root)
or python3 tests/test_dept_data_prod.py"""
import csv
import json
import os
import sqlite3
import stat
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hands import data as D  # noqa: E402
from hands import productivity_media as PM  # noqa: E402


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


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.tmp.cleanup)

    def run_d(self, action, target="", text="", routes=()):
        fake = FakeRunner(routes)
        with mock.patch.object(D, "_runner", fake):
            return D.action(action, target, text), fake

    def run_pm(self, action, target="", text="", routes=()):
        fake = FakeRunner(routes)
        with mock.patch.object(PM, "_runner", fake):
            return PM.action(action, target, text), fake

    def make_db(self, name="app.db", rows=3):
        path = self.home / name
        con = sqlite3.connect(str(path))
        con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, "
                    "name TEXT)")
        con.executemany("INSERT INTO users (name) VALUES (?)",
                        [(f"user{i}",) for i in range(rows)])
        con.commit()
        con.close()
        return path

    def count_users(self, path):
        con = sqlite3.connect(str(path))
        try:
            return con.execute(
                "SELECT COUNT(*) FROM users").fetchone()[0]
        finally:
            con.close()


class TestClassification(Base):
    def test_data_contract(self):
        self.assertEqual(len(D.ACTIONS), len(set(D.ACTIONS)))
        for a in ("db_clients", "sqlite_tables", "sqlite_query",
                  "sqlite_write", "csv_info", "json_info",
                  "csv_to_json", "json_to_csv", "db_backup",
                  "data_import_info"):
            self.assertIn(a, D.ACTIONS)
        self.assertTrue(D.READ_ONLY <= set(D.ACTIONS))
        self.assertFalse(D.READ_ONLY & D.CONFIRM_ACTIONS)
        self.assertTrue(D.needs_confirm("sqlite_write"))
        self.assertTrue(D.needs_confirm(" SQLite_Write "))
        self.assertFalse(D.needs_confirm("sqlite_query"))
        self.assertFalse(D.needs_confirm("db_backup"))
        out, _ = self.run_d("nope")
        self.assertTrue(out.startswith("ERROR: unknown data action"))

    def test_pm_contract(self):
        self.assertEqual(len(PM.ACTIONS), len(set(PM.ACTIONS)))
        for a in ("doc_info", "pdf_info", "pdf_merge", "pdf_text",
                  "notes_list", "note_add", "note_search",
                  "tasks_list", "task_add", "task_done",
                  "calendar_list", "calendar_add", "media_info",
                  "media_metadata", "playlist_list", "image_info",
                  "office_list"):
            self.assertIn(a, PM.ACTIONS)
        self.assertTrue(PM.READ_ONLY <= set(PM.ACTIONS))
        self.assertFalse(PM.READ_ONLY & PM.CONFIRM_ACTIONS)
        self.assertTrue(PM.needs_confirm("pdf_merge"))
        self.assertFalse(PM.needs_confirm("note_add"))
        self.assertFalse(PM.needs_confirm("task_done"))
        out, _ = self.run_pm("nope")
        self.assertTrue(out.startswith(
            "ERROR: unknown productivity_media action"))


class TestSqlite(Base):
    def test_tables_and_select(self):
        db = self.make_db()
        out, _ = self.run_d("sqlite_tables", str(db))
        self.assertIn("users (table, 3 rows)", out)
        out, _ = self.run_d("sqlite_query", str(db),
                            "SELECT name FROM users ORDER BY id")
        self.assertIn("user0", out)
        self.assertIn("3 row(s)", out)
        out, _ = self.run_d("sqlite_query", str(db),
                            "SELECT * FROM users WHERE id = 999")
        self.assertIn("0 rows", out)

    def test_select_only_enforcement(self):
        db = self.make_db()
        bad = [
            "INSERT INTO users (name) VALUES ('x')",
            "UPDATE users SET name='x'",
            "DELETE FROM users",
            "DROP TABLE users",
            "WITH x AS (SELECT 1) DELETE FROM users",
            "SELECT 1; DELETE FROM users",
            "PRAGMA user_version = 5",
            "ATTACH 'evil.db' AS evil",
            "SELECT * FROM users WHERE name='a;DELETE'",
            "",
        ]
        for sql in bad:
            out, _ = self.run_d("sqlite_query", str(db), sql)
            self.assertTrue(out.startswith("ERROR"), (sql, out))
        self.assertEqual(self.count_users(db), 3)  # untouched

    def test_query_row_cap(self):
        db = self.make_db(rows=60)
        out, _ = self.run_d("sqlite_query", str(db),
                            "SELECT name FROM users")
        self.assertIn("50 row(s) shown, more exist", out)
        self.assertLessEqual(len(out), 1200)

    def test_write_gate_backup_and_rowcount(self):
        db = self.make_db()
        self.assertTrue(D.needs_confirm("sqlite_write"))
        out, _ = self.run_d(
            "sqlite_write", str(db),
            "INSERT INTO users (name) VALUES ('mirza')")
        self.assertIn("1 row(s) changed", out)
        self.assertIn("pre-write backup:", out)
        self.assertEqual(self.count_users(db), 4)
        backups = list(self.home.glob("app.bak-*.db"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(self.count_users(backups[0]), 3)  # pre-write
        # UPDATE matching nothing: verified 0, not a fake success
        out, _ = self.run_d(
            "sqlite_write", str(db),
            "UPDATE users SET name='x' WHERE id = 999")
        self.assertIn("0 row(s) changed", out)
        # DELETE without WHERE warns
        out, _ = self.run_d("sqlite_write", str(db),
                            "DELETE FROM users")
        self.assertIn("4 row(s) changed", out)
        self.assertIn("No WHERE clause", out)
        self.assertEqual(self.count_users(db), 0)

    def test_write_rejects_non_dml(self):
        db = self.make_db()
        for sql in ("SELECT * FROM users", "DROP TABLE users",
                    "CREATE TABLE x (a)", "PRAGMA journal_mode=WAL",
                    "INSERT INTO users (name) VALUES ('a'); "
                    "DELETE FROM users"):
            out, _ = self.run_d("sqlite_write", str(db), sql)
            self.assertTrue(out.startswith("ERROR"), (sql, out))
        self.assertEqual(self.count_users(db), 3)
        self.assertEqual(list(self.home.glob("app.bak-*.db")), [])

    def test_write_sql_error_keeps_backup(self):
        db = self.make_db()
        out, _ = self.run_d("sqlite_write", str(db),
                            "INSERT INTO nope (x) VALUES (1)")
        self.assertTrue(out.startswith("ERROR"))
        self.assertIn("backup kept", out)
        self.assertEqual(len(list(self.home.glob("app.bak-*.db"))), 1)
        self.assertEqual(self.count_users(db), 3)

    def test_db_backup_verified_and_no_overwrite(self):
        db = self.make_db()
        out, _ = self.run_d("db_backup", str(db))
        self.assertIn("verified: quick_check ok", out)
        backups = list(self.home.glob("app.backup-*.db"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(self.count_users(backups[0]), 3)
        # explicit destination that exists is refused
        out, _ = self.run_d("db_backup", str(db), str(backups[0]))
        self.assertIn("refusing to overwrite", out)
        # backup onto itself refused
        out, _ = self.run_d("db_backup", str(db),
                            str(self.home / "copy.db"))
        self.assertIn("Backed up", out)

    def test_path_validation(self):
        db = self.make_db()
        out, _ = self.run_d("sqlite_tables", "/etc/passwd")
        self.assertIn("outside your home", out)
        out, _ = self.run_d("sqlite_tables",
                            str(self.home / "missing.db"))
        self.assertIn("does not exist", out)
        fake = self.home / "fake.db"
        fake.write_text("not a database")
        out, _ = self.run_d("sqlite_tables", str(fake))
        self.assertIn("not a SQLite database", out)
        # relative path resolves from home
        out, _ = self.run_d("sqlite_tables", "app.db")
        self.assertIn("users", out)
        # symlink escaping home is rejected
        link = self.home / "escape.db"
        try:
            link.symlink_to("/etc/passwd")
        except OSError:
            self.skipTest("no symlink support")
        out, _ = self.run_d("sqlite_tables", str(link))
        self.assertIn("outside your home", out)
        self.assertTrue(db.exists())


class TestClientsAndImport(Base):
    def test_db_clients_detect_only(self):
        routes = [(("psql",), (0, "psql (PostgreSQL) 16.1\n", "")),
                  (("redis-cli",), (0, "redis-cli 7.2.4\n", ""))]
        out, fake = self.run_d("db_clients", routes=routes)
        self.assertIn("PostgreSQL client (psql): present", out)
        self.assertIn("Redis client (redis-cli): present", out)
        self.assertIn("MySQL client (mysql): not installed", out)
        self.assertIn("MongoDB shell (mongosh): not installed", out)
        self.assertIn("never handles their credentials", out)
        # detection only: every call is a bare --version
        for cmd, _timeout in fake.calls:
            self.assertEqual(cmd[1:], ["--version"])

    def test_data_import_info(self):
        out, _ = self.run_d("data_import_info")
        self.assertIn("SQLite", out)
        self.assertIn("never connects", out)
        csv_path = self.home / "x.csv"
        csv_path.write_text("a\n1\n")
        out, _ = self.run_d("data_import_info", str(csv_path))
        self.assertIn("csv_info / csv_to_json", out)
        weird = self.home / "x.parquet"
        weird.write_bytes(b"PAR1")
        out, _ = self.run_d("data_import_info", str(weird))
        self.assertTrue(out.startswith("SKIP:"))


class TestCsvJson(Base):
    def test_roundtrip(self):
        src = self.home / "people.csv"
        src.write_text('name,city,note\nmirza,Lahore,"hi, there"\n'
                       "grim,,plain\n")
        out, _ = self.run_d("csv_info", str(src))
        self.assertIn("2 data row(s), 3 column(s)", out)
        self.assertIn("name, city, note", out)

        out, _ = self.run_d("csv_to_json", str(src))
        self.assertIn("verified by read-back", out)
        made = self.home / "people.json"
        records = json.loads(made.read_text())
        self.assertEqual(records[0], {"name": "mirza",
                                      "city": "Lahore",
                                      "note": "hi, there"})
        self.assertEqual(
            stat.S_IMODE(made.stat().st_mode), 0o600)

        out, _ = self.run_d("json_info", str(made))
        self.assertIn("array of 2 item(s)", out)

        back = self.home / "back.csv"
        out, _ = self.run_d("json_to_csv", str(made), str(back))
        self.assertIn("verified by read-back", out)
        with open(back, newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(rows, records)

    def test_conversion_refusals(self):
        src = self.home / "a.csv"
        src.write_text("a,b\n1,2\n")
        dest = self.home / "a.json"
        dest.write_text("[]")
        out, _ = self.run_d("csv_to_json", str(src))
        self.assertIn("refusing to overwrite", out)
        self.assertEqual(dest.read_text(), "[]")  # untouched

        ragged = self.home / "r.csv"
        ragged.write_text("a,b\n1\n")
        out, _ = self.run_d("csv_info", str(ragged))
        self.assertIn("1 ragged row(s)", out)
        out, _ = self.run_d("csv_to_json", str(ragged))
        self.assertTrue(out.startswith("ERROR"))
        self.assertFalse((self.home / "r.json").exists())

        not_list = self.home / "o.json"
        not_list.write_text('{"a": 1}')
        out, _ = self.run_d("json_info", str(not_list))
        self.assertIn("object with 1 key(s)", out)
        out, _ = self.run_d("json_to_csv", str(not_list))
        self.assertTrue(out.startswith("ERROR"))

        broken = self.home / "b.json"
        broken.write_text("{nope")
        out, _ = self.run_d("json_info", str(broken))
        self.assertIn("invalid JSON", out)

    def test_json_to_csv_nested_and_union_keys(self):
        src = self.home / "n.json"
        src.write_text(json.dumps(
            [{"a": 1, "tags": ["x"]}, {"a": 2, "b": None}]))
        out, _ = self.run_d("json_to_csv", str(src))
        self.assertIn("3 column(s)", out)
        with open(self.home / "n.csv", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(rows[0]["tags"], '["x"]')
        self.assertEqual(rows[1]["b"], "")


class TestNotesTasksCalendar(Base):
    def store(self, name):
        return self.home / ".local" / "share" / "grim" / name

    def test_notes(self):
        out, _ = self.run_pm("notes_list")
        self.assertIn("none saved", out)
        out, _ = self.run_pm("note_add", text="buy milk")
        self.assertIn("Note #1 saved", out)
        self.run_pm("note_add", text="call the Milkman")
        out, _ = self.run_pm("notes_list")
        self.assertIn("Notes (2)", out)
        out, _ = self.run_pm("note_search", text="milk")
        self.assertIn("matching 'milk' (2)", out)
        out, _ = self.run_pm("note_search", text="zzz")
        self.assertIn("No notes match", out)
        out, _ = self.run_pm("note_add", text="  ")
        self.assertTrue(out.startswith("ERROR"))
        self.assertEqual(
            stat.S_IMODE(self.store("notes.json").stat().st_mode),
            0o600)
        self.assertEqual(
            stat.S_IMODE(self.store("notes.json").parent
                         .stat().st_mode), 0o700)

    def test_tasks(self):
        self.run_pm("task_add", text="ship grim")
        self.run_pm("task_add", text="water plants")
        out, _ = self.run_pm("tasks_list")
        self.assertIn("2 open, 0 done", out)
        self.assertIn("#1 [ ] ship grim", out)
        out, _ = self.run_pm("task_done", "1")
        self.assertIn("done (verified)", out)
        out, _ = self.run_pm("task_done", "1")
        self.assertIn("already done", out)
        out, _ = self.run_pm("task_done", "99")
        self.assertTrue(out.startswith("ERROR"))
        out, _ = self.run_pm("task_done", "abc; rm -rf /")
        self.assertTrue(out.startswith("ERROR"))
        out, _ = self.run_pm("tasks_list")
        self.assertIn("1 open, 1 done", out)
        # open tasks sort before done ones
        self.assertLess(out.index("water plants"),
                        out.index("ship grim"))

    def test_calendar_local_and_ics(self):
        out, _ = self.run_pm("calendar_list")
        self.assertIn("no events", out)
        out, _ = self.run_pm("calendar_add",
                             text="Dentist|2026-12-20 10:30")
        self.assertIn("Event #1 added: Dentist — 2026-12-20 10:30",
                      out)
        out, _ = self.run_pm("calendar_add", text="Bad|next friday")
        self.assertTrue(out.startswith("ERROR"))
        out, _ = self.run_pm("calendar_add", text="No separator")
        self.assertTrue(out.startswith("ERROR"))
        downloads = self.home / "grim-downloads"
        downloads.mkdir()
        (downloads / "work.ics").write_text(
            "BEGIN:VCALENDAR\nBEGIN:VEVENT\n"
            "SUMMARY:Team standup\nDTSTART:20261219T090000\n"
            "END:VEVENT\nEND:VCALENDAR\n")
        (downloads / "extra.json").write_text(json.dumps(
            [{"title": "Gym", "when": "2026-12-21 07:00"}]))
        out, _ = self.run_pm("calendar_list")
        self.assertIn("Calendar events (3)", out)
        self.assertIn("Team standup [work.ics]", out)
        self.assertIn("Gym [extra.json]", out)
        self.assertIn("Dentist", out)
        self.assertEqual(
            stat.S_IMODE(self.store("calendar.json").stat().st_mode),
            0o600)

    def test_corrupt_store_moved_aside(self):
        store = self.store("notes.json")
        store.parent.mkdir(parents=True)
        store.write_text("{corrupt")
        out, _ = self.run_pm("note_add", text="fresh start")
        self.assertIn("Note #1 saved", out)
        self.assertTrue(list(store.parent.glob(
            "notes.json.corrupt-*")))


class TestPdf(Base):
    def make_pdf(self, name="a.pdf"):
        path = self.home / name
        path.write_bytes(b"%PDF-1.4\n%fake body for header tests\n")
        return path

    def test_pdf_absent_tooling_skips(self):
        a = self.make_pdf("a.pdf")
        b = self.make_pdf("b.pdf")
        with mock.patch.object(PM, "_load_pypdf", return_value=None):
            out, fake = self.run_pm(
                "pdf_merge", f"{a},{b}",
                str(self.home / "merged.pdf"))
            self.assertTrue(out.startswith("SKIP:"), out)
            self.assertIn("no python pypdf, qpdf or gs", out)
            self.assertFalse((self.home / "merged.pdf").exists())
            # both fallbacks were attempted as argv, no shell
            tools = [cmd[0] for cmd, _t in fake.calls]
            self.assertEqual(tools, ["qpdf", "gs"])

            out, _ = self.run_pm("pdf_text", str(a))
            self.assertTrue(out.startswith("SKIP:"), out)
            # pdf_info stays honest header-only, invents no pages
            out, _ = self.run_pm("pdf_info", str(a))
            self.assertIn("page count/metadata unavailable", out)

    def test_pdf_validation(self):
        a = self.make_pdf()
        out, _ = self.run_pm("pdf_info", str(self.home / "no.pdf"))
        self.assertIn("does not exist", out)
        not_pdf = self.home / "x.pdf"
        not_pdf.write_text("hello")
        out, _ = self.run_pm("pdf_info", str(not_pdf))
        self.assertIn("not a PDF", out)
        out, _ = self.run_pm("pdf_merge", str(a),
                             str(self.home / "m.pdf"))
        self.assertTrue(out.startswith("ERROR"))  # needs 2+ inputs
        b = self.make_pdf("b.pdf")
        out, _ = self.run_pm("pdf_merge", f"{a},{b}", "")
        self.assertIn("needs an output path", out)
        existing = self.make_pdf("m.pdf")
        out, _ = self.run_pm("pdf_merge", f"{a},{b}", str(existing))
        self.assertIn("refusing to overwrite", out)
        out, _ = self.run_pm("pdf_text", str(a), "pages 2-5")
        self.assertTrue(out.startswith("ERROR"))

    def test_pdf_info_and_text_via_poppler(self):
        a = self.make_pdf()
        routes = [
            (("pdfinfo",), (0, "Title:  Report\nPages:  3\n"
                               "PDF version: 1.4\n", "")),
            (("pdftotext",), (0, "hello pdf world\n", "")),
        ]
        with mock.patch.object(PM, "_load_pypdf", return_value=None):
            out, _ = self.run_pm("pdf_info", str(a), routes=routes)
            self.assertIn("3 page(s)", out)
            self.assertIn("title: Report", out)
            out, fake = self.run_pm("pdf_text", str(a), "1-2",
                                    routes=routes)
            self.assertIn("hello pdf world", out)
            cmd = fake.calls[-1][0]
            self.assertEqual(cmd[:7], ["pdftotext", "-layout", "-f",
                                       "1", "-l", "2", "--"])

    def test_pdf_merge_via_qpdf(self):
        a = self.make_pdf("a.pdf")
        b = self.make_pdf("b.pdf")
        dest = self.home / "merged.pdf"

        def fake_qpdf(cmd):
            Path(cmd[-1]).write_bytes(b"%PDF-1.4 merged")
            return 0, "", ""

        fake = FakeRunner([(("qpdf",), fake_qpdf)])
        with mock.patch.object(PM, "_load_pypdf", return_value=None), \
                mock.patch.object(PM, "_runner", fake):
            out = PM.action("pdf_merge", f"{a},{b}", str(dest))
        self.assertIn("Merged 2 PDFs", out)
        self.assertIn("page count unverified", out)
        self.assertTrue(dest.exists())
        self.assertEqual(fake.calls[0][0][:3],
                         ["qpdf", "--empty", "--pages"])


    def test_pdf_merge_via_pypdf_stub(self):
        # pypdf is not installed in every env; stub its exact API
        # surface (PdfReader.pages/metadata, PdfWriter.add_page/
        # write) to verify merge + page-count verification logic.
        import re as _re
        import types

        class Reader:
            def __init__(self, path):
                body = Path(path).read_bytes()
                m = _re.search(rb"pages=(\d+)", body)
                self.pages = [object()] * int(m.group(1))
                self.metadata = types.SimpleNamespace(
                    title="Stub", author=None, subject=None,
                    creator=None)

        class Writer:
            def __init__(self):
                self.pages = []

            def add_page(self, page):
                self.pages.append(page)

            def write(self, fh):
                fh.write(b"%PDF-1.4 pages="
                         + str(len(self.pages)).encode())

        stub = types.SimpleNamespace(PdfReader=Reader,
                                     PdfWriter=Writer)
        a = self.home / "a.pdf"
        a.write_bytes(b"%PDF-1.4 pages=2")
        b = self.home / "b.pdf"
        b.write_bytes(b"%PDF-1.4 pages=3")
        dest = self.home / "merged.pdf"
        with mock.patch.object(PM, "_load_pypdf", return_value=stub):
            out, fake = self.run_pm("pdf_merge", f"{a},{b}",
                                    str(dest))
            self.assertIn("Merged 2 PDFs", out)
            self.assertIn("5 pages, verified via pypdf", out)
            self.assertEqual(fake.calls, [])  # no qpdf/gs needed
            out, _ = self.run_pm("pdf_info", str(a))
            self.assertIn("2 page(s)", out)
            self.assertIn("title: Stub", out)


class TestMediaDocsImages(Base):
    def test_media_absent_skips(self):
        song = self.home / "song.mp3"
        song.write_bytes(b"ID3fake")
        out, _ = self.run_pm("media_info", str(song))
        self.assertTrue(out.startswith("SKIP:"), out)
        self.assertIn("ffprobe", out)
        out, _ = self.run_pm("media_metadata", str(song))
        self.assertTrue(out.startswith("SKIP:"), out)

    def test_media_info_and_metadata(self):
        song = self.home / "song.mp3"
        song.write_bytes(b"ID3fake")
        probe = json.dumps({
            "format": {"format_name": "mp3", "duration": "187.5",
                       "bit_rate": "320000",
                       "tags": {"title": "Grim Theme",
                                "artist": "Mirza"}},
            "streams": [{"codec_type": "audio", "codec_name": "mp3",
                         "sample_rate": "44100", "channels": 2}]})
        routes = [(("ffprobe",), (0, probe, ""))]
        out, fake = self.run_pm("media_info", str(song),
                                routes=routes)
        self.assertIn("duration 3:07", out)
        self.assertIn("audio: mp3 44100Hz 2ch", out)
        self.assertEqual(fake.calls[0][0][0], "ffprobe")
        out, _ = self.run_pm("media_metadata", str(song),
                             routes=routes)
        self.assertIn("title: Grim Theme", out)
        self.assertIn("artist: Mirza", out)
        # corrupt media: ERROR, not SKIP, not fake success
        routes = [(("ffprobe",), (1, "", "Invalid data found"))]
        out, _ = self.run_pm("media_info", str(song), routes=routes)
        self.assertTrue(out.startswith("ERROR"), out)

    def test_playlist_and_office(self):
        music = self.home / "Music" / "sub"
        music.mkdir(parents=True)
        (music / "a.mp3").write_bytes(b"x" * 10)
        (self.home / "Music" / "b.flac").write_bytes(b"x" * 10)
        (self.home / "Music" / "cover.jpg").write_bytes(b"x")
        out, _ = self.run_pm("playlist_list")  # default ~/Music
        self.assertIn("2 file(s)", out)
        self.assertIn("sub/a.mp3", out)
        self.assertNotIn("cover.jpg", out)

        docs = self.home / "Documents"
        docs.mkdir()
        (docs / "report.docx").write_bytes(b"x")
        (docs / "sheet.xlsx").write_bytes(b"x")
        (docs / "notes.txt").write_text("hi")
        out, _ = self.run_pm("office_list")  # default ~/Documents
        self.assertIn("2 file(s)", out)
        self.assertIn(".docx×1", out)
        out, _ = self.run_pm("office_list", "/etc")
        self.assertIn("outside your home", out)

    def test_doc_info(self):
        txt = self.home / "notes.txt"
        txt.write_text("one two\nthree\n")
        out, _ = self.run_pm("doc_info", str(txt))
        self.assertIn("2 line(s), 3 word(s)", out)

        docx = self.home / "r.docx"
        with zipfile.ZipFile(docx, "w") as zf:
            zf.writestr("word/document.xml", "<x/>")
            zf.writestr("[Content_Types].xml", "<x/>")
        out, _ = self.run_pm("doc_info", str(docx))
        self.assertIn("Word document, 2 container part(s)", out)

        broken = self.home / "b.docx"
        broken.write_bytes(b"not a zip")
        out, _ = self.run_pm("doc_info", str(broken))
        self.assertTrue(out.startswith("ERROR"))

    def test_image_info_png_and_unknown(self):
        def chunk(kind, payload):
            body = kind + payload
            return (struct.pack(">I", len(payload)) + body
                    + struct.pack(">I", zlib.crc32(body)))
        ihdr = struct.pack(">IIBBBBB", 640, 480, 8, 2, 0, 0, 0)
        png = self.home / "pic.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                        + chunk(b"IEND", b""))
        out, _ = self.run_pm("image_info", str(png))
        self.assertIn("PNG, 640x480", out)

        gif = self.home / "a.gif"
        gif.write_bytes(b"GIF89a" + struct.pack("<HH", 16, 16)
                        + b"\x00" * 20)
        out, _ = self.run_pm("image_info", str(gif))
        self.assertIn("GIF, 16x16", out)

        weird = self.home / "w.bin"
        weird.write_bytes(b"\x00\x01\x02\x03")
        out, _ = self.run_pm("image_info", str(weird))
        self.assertTrue(out.startswith("SKIP:"), out)

    def test_output_cap(self):
        for i in range(30):
            self.run_pm("note_add", text=f"note {i} " + "x" * 200)
        out, _ = self.run_pm("notes_list")
        self.assertLessEqual(len(out), 1200)
        self.assertIn("Notes (30)", out)
        self.assertTrue(out.endswith("…"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
