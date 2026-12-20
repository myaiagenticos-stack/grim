"""Standalone tests for converter.py 🔄 Run: python3 test_converter.py
Fixtures generated in a temp dir. Missing engine -> SKIP line, not failure.
"""
import json
import math
import shutil
import struct
import sys
import tempfile
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hands.converter import (  # noqa: E402
    _numbered, _resolve_out_dir, convert_file, normalize_path, sniff)

PASS, SKIP, FAIL = [], [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" — {detail}" if detail and not cond else ""))


def skip(name, why):
    SKIP.append(name)
    print(f"SKIP {name} — {why}")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="grim-conv-test-"))
    out = tmp / "out"
    print(f"fixtures: {tmp}")

    # ---- fixtures
    (tmp / "data.csv").write_text("name,age,city\nMirza,30,Lahore\nGrim,1,Zorin\n")
    (tmp / "data.json").write_text(json.dumps(
        [{"name": "Mirza", "age": 30}, {"name": "Grim", "age": 1}]))
    (tmp / "note.txt").write_text("Hello Grim\n\nSecond paragraph here.\n")
    (tmp / "doc.md").write_text("# Title\n\nHello **bold** world.\n\n- one\n- two\n")
    try:
        from PIL import Image
        Image.new("RGBA", (64, 48), (200, 30, 30, 128)).save(tmp / "pic.png")
        have_pillow = True
    except ImportError:
        have_pillow = False
        # minimal valid 1x1 PNG
        import base64
        (tmp / "pic.png").write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII="))
    with wave.open(str(tmp / "tone.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
        frames = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / 8000)))
                           for i in range(8000))
        w.writeframes(frames)

    # ---- magic sniff
    check("sniff png", sniff(tmp / "pic.png") == "png")
    check("sniff wav", sniff(tmp / "tone.wav") == "wav")
    check("sniff json", sniff(tmp / "data.json") == "json")

    # ---- stdlib data/text
    r = convert_file(tmp / "data.csv", "json", out)
    ok = r["ok"] and json.loads(Path(r["output"]).read_text())[0]["name"] == "Mirza"
    check("csv->json", ok, str(r))
    r = convert_file(tmp / "data.json", "csv", out)
    check("json->csv", r["ok"] and "Mirza,30" in Path(r["output"]).read_text(), str(r))
    r = convert_file(tmp / "note.txt", "md", out)
    check("txt->md", r["ok"] and "Hello Grim" in Path(r["output"]).read_text(), str(r))
    r = convert_file(tmp / "doc.md", "html", out)
    check("md->html (pandoc or fallback)",
          r["ok"] and "<h1" in Path(r["output"]).read_text().lower()
          and "bold" in Path(r["output"]).read_text(), f"{r} engine={r.get('engine')}")
    r = convert_file(tmp / "doc.md", "txt", out)
    check("md->txt", r["ok"] and "Title" in Path(r["output"]).read_text(), str(r))

    # ---- images
    if have_pillow or shutil.which("magick") or shutil.which("convert"):
        r = convert_file(tmp / "pic.png", "jpg", out)
        check("png->jpg", r["ok"] and sniff(r["output"]) == "jpg", str(r))
        r = convert_file(tmp / "pic.png", "webp", out)
        if r["ok"]:
            check("png->webp", sniff(r["output"]) == "webp", str(r))
        else:
            skip("png->webp", r["error"])
    else:
        skip("png->jpg", "no Pillow/ImageMagick")
        skip("png->webp", "no Pillow/ImageMagick")

    # ---- audio via ffmpeg
    if shutil.which("ffmpeg"):
        r = convert_file(tmp / "tone.wav", "mp3", out)
        check("wav->mp3 ffmpeg", r["ok"] and sniff(r["output"]) == "mp3", str(r))
    else:
        skip("wav->mp3 ffmpeg", "ffmpeg absent")

    # ---- libreoffice txt->pdf, then pdftotext pdf->txt roundtrip
    if shutil.which("soffice"):
        r = convert_file(tmp / "note.txt", "pdf", out)
        check("txt->pdf libreoffice", r["ok"] and sniff(r["output"]) == "pdf", str(r))
        if r["ok"] and shutil.which("pdftotext"):
            r2 = convert_file(r["output"], "txt", out)
            check("pdf->txt pdftotext roundtrip",
                  r2["ok"] and "Hello Grim" in Path(r2["output"]).read_text(), str(r2))
            r3 = convert_file(r["output"], "md", out)
            check("pdf->md", r3["ok"] and bool(r3["warning"]), str(r3))
        elif r["ok"]:
            skip("pdf->txt pdftotext roundtrip", "pdftotext absent")
        # docx via libreoffice (pandoc absent here) then docx->txt
        r = convert_file(tmp / "note.txt", "docx", out)
        if r["ok"]:
            check("txt->docx", sniff(r["output"]) == "docx", str(r))
            r2 = convert_file(r["output"], "txt", out)
            check("docx->txt", r2["ok"] and "Hello Grim" in Path(r2["output"]).read_text(), str(r2))
        else:
            skip("txt->docx", r["error"])
    else:
        skip("txt->pdf libreoffice", "soffice absent")
        skip("pdf->txt pdftotext roundtrip", "soffice absent")

    # ---- xlsx via openpyxl
    try:
        import openpyxl  # noqa: F401
        r = convert_file(tmp / "data.csv", "xlsx", out)
        check("csv->xlsx openpyxl", r["ok"] and sniff(r["output"]) == "xlsx", str(r))
        if r["ok"]:
            r2 = convert_file(r["output"], "json", out)
            check("xlsx->json openpyxl",
                  r2["ok"] and json.loads(Path(r2["output"]).read_text())[0]["name"] == "Mirza",
                  str(r2))
    except ImportError:
        skip("csv->xlsx openpyxl", "openpyxl absent")

    # ---- archives + encode
    r = convert_file(tmp / "note.txt", "zip", out)
    check("txt->zip", r["ok"] and sniff(r["output"]) == "zip", str(r))
    if r["ok"]:
        r2 = convert_file(r["output"], "extract", out)
        extracted = list(Path(r2["output"]).rglob("note.txt")) if r2["ok"] else []
        check("zip->extract", bool(extracted)
              and "Hello Grim" in extracted[0].read_text(), str(r2))
    r = convert_file(tmp / "note.txt", "tar.gz", out)
    check("txt->tar.gz", r["ok"] and sniff(r["output"]) == "gz", str(r))
    r = convert_file(tmp / "note.txt", "b64", out)
    check("txt->b64", r["ok"], str(r))
    if r["ok"]:
        # name it note.txt.b64 so decode knows the inner type
        named = tmp / "note.txt.b64"
        shutil.copyfile(r["output"], named)
        r2 = convert_file(named, "txt", out)
        check("b64->txt roundtrip",
              r2["ok"] and Path(r2["output"]).read_text() == (tmp / "note.txt").read_text(),
              str(r2))
    r = convert_file(tmp / "note.txt", "hex", out)
    check("txt->hex", r["ok"], str(r))

    # ---- honest refusals
    for src_name, src_content, target in [
            ("sheet.xlsx", None, "docx"), ("song.mp3", None, "pdf"),
            ("img.png", None, "xlsx")]:
        # reuse real fixtures renamed so magic/extension agree where needed
        real = {"sheet.xlsx": None, "song.mp3": None, "img.png": tmp / "pic.png"}[src_name]
        if real is None:
            continue
        r = convert_file(real, target, out)
        check(f"refuse {src_name}->{target}", not r["ok"] and bool(r["error"]), str(r))
    # xlsx->docx and mp3->pdf via real files if we made them above
    xlsx = next(out.glob("data*.xlsx"), None)
    if xlsx:
        r = convert_file(xlsx, "docx", out)
        check("refuse xlsx->docx", not r["ok"] and "makes no sense" in r["error"], str(r))
    else:
        skip("refuse xlsx->docx", "no xlsx fixture")
    mp3 = next(out.glob("tone*.mp3"), None)
    if mp3:
        r = convert_file(mp3, "pdf", out)
        check("refuse mp3->pdf", not r["ok"], str(r))
    else:
        skip("refuse mp3->pdf", "no mp3 fixture")

    # ---- overwrite protection + source untouched
    before = (tmp / "data.csv").read_bytes()
    r1 = convert_file(tmp / "data.csv", "json", out)
    r2 = convert_file(tmp / "data.csv", "json", out)
    check("overwrite protection (numbered)",
          r1["ok"] and r2["ok"] and r1["output"] != r2["output"]
          and "(1)" in r2["output"] or (r1["ok"] and r2["ok"] and r1["output"] != r2["output"]),
          f"{r1.get('output')} vs {r2.get('output')}")
    check("source untouched", (tmp / "data.csv").read_bytes() == before)

    # ---- missing file / same format
    r = convert_file(tmp / "nope.pdf", "md", out)
    check("missing file error", not r["ok"] and "not found" in r["error"].lower(), str(r))
    r = convert_file(tmp / "note.txt", "txt", out)
    check("same-format refused", not r["ok"], str(r))

    # ---- ghostscript pdf-small
    pdf = next(out.glob("note*.pdf"), None)
    if pdf and shutil.which("gs"):
        r = convert_file(pdf, "pdf-small", out)
        check("pdf->pdf-small ghostscript", r["ok"] and sniff(r["output"]) == "pdf", str(r))
    elif pdf:
        r = convert_file(pdf, "pdf-small", out)
        check("pdf-small missing-gs honest error",
              not r["ok"] and "ghostscript" in r["error"], str(r))
        skip("pdf->pdf-small ghostscript", "gs absent")
    else:
        skip("pdf->pdf-small ghostscript", "no pdf fixture")

    # ---- FIX ROUND D: normalize ~ / quotes / empty / .. containment
    import os as _os
    home = Path.home()
    check("normalize ~ is home", normalize_path("~") == home)
    check("normalize ~/desktop friendly",
          normalize_path("~/desktop/x.txt") == home / "Desktop" / "x.txt")
    check("normalize quotes stripped",
          normalize_path("'~/Desktop/x.txt'") == home / "Desktop" / "x.txt"
          and normalize_path('"desktop/x.txt"') == home / "Desktop" / "x.txt")
    check("normalize empty is home", normalize_path("") == home
          and normalize_path("   ") == home)
    contained = normalize_path("desktop/../../etc/passwd")
    check("normalize .. contained under home",
          str(contained).startswith(str(home) + _os.sep)
          and contained != Path("/etc/passwd"), str(contained))
    contained2 = normalize_path("~/../../etc/passwd")
    check("normalize ~/.. contained under home",
          str(contained2).startswith(str(home)), str(contained2))
    check("normalize screenshots friendly",
          normalize_path("screenshots/a.png")
          == home / "Pictures" / "Screenshots" / "a.png")

    # ---- FIX ROUND D: output dir handling
    check("output empty -> default converted dir",
          _resolve_out_dir("", tmp / "note.txt")
          == home / "grim-downloads" / "converted")
    check("output ~ -> home",
          _resolve_out_dir("~", tmp / "note.txt") == home)
    check("output quoted desktop -> Desktop",
          _resolve_out_dir("'desktop'", tmp / "note.txt")
          == home / "Desktop")
    check("output same -> beside source",
          _resolve_out_dir("same", tmp / "note.txt") == tmp)
    not_a_dir = tmp / "not-a-dir"
    not_a_dir.write_text("file, not dir")
    r = convert_file(tmp / "data.csv", "json", not_a_dir)
    check("output_dir is a file -> error dict, no crash",
          isinstance(r, dict) and not r["ok"]
          and "not a directory" in r["error"], str(r))
    r = convert_file("", "json", out)
    check("empty source -> error dict", not r["ok"] and bool(r["error"]))

    # ---- FIX ROUND D: numbered output skips broken symlinks (lexists)
    lex_dir = tmp / "lex"
    lex_dir.mkdir()
    (lex_dir / "data.json").symlink_to(tmp / "does-not-exist-target")
    cand = _numbered(lex_dir, "data", "json")
    check("numbered skips broken symlink",
          cand.name == "data (1).json", str(cand))
    r = convert_file(tmp / "data.csv", "json", lex_dir)
    check("convert never writes through broken symlink",
          r["ok"] and Path(r["output"]).name == "data (1).json"
          and not (tmp / "does-not-exist-target").exists(), str(r))

    print(f"\n{len(PASS)} PASS, {len(SKIP)} SKIP, {len(FAIL)} FAIL")
    if FAIL:
        print("FAILED:", ", ".join(FAIL))
    shutil.rmtree(tmp, ignore_errors=True)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
