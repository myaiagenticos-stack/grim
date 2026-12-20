# Grim Universal Converter 🔄💀

Direct file conversion. Never Goose, never fake success: every output is
verified (exists, nonzero, magic-byte/probe check) before `ok: True`.

```python
from converter import convert_file
r = convert_file("~/Documents/report.docx", "pdf")
# {"ok": True, "output": "~/grim-downloads/converted/report.pdf",
#  "engine": "libreoffice", "size": 12345, "error": None,
#  "warning": None, "source_format": "docx", "target_format": "pdf"}
```

CLI: `python3 converter.py file.pdf md [--out dir] [--quality screen|ebook|printer|prepress]`

- Default output: `~/grim-downloads/converted/`
- Never overwrites the source or an existing output — `name (1).ext`, `name (2).ext`, …
- Type detected by extension **and** magic bytes (pdf/png/jpg/gif/webp/zip/gzip/
  mp3/wav/mp4/bmp/tiff/ogg/flac; docx/xlsx/pptx/odt/ods/odp/epub via zip contents).
  If the extension lies about a binary file, magic wins.
- Subprocess safety: list args only, no shell; timeouts (LibreOffice 120s,
  ffmpeg 600s, others 60–300s); LibreOffice uses a throwaway temp profile
  (`-env:UserInstallation`) and is retried once (headless LO is flaky).

## Voice examples 🎙️

- "Grim, convert report.docx to PDF"
- "Convert this PNG to JPG" / "make this image a WebP"
- "Turn this video into an MP3" (audio track only) / "make a GIF from this video"
- "Convert data.csv to JSON" / "xlsx to csv"
- "Extract text from this PDF" (pdf→txt/md)
- "Make this PDF smaller" (pdf→pdf-small)
- "Zip this file" / "extract this zip" / "base64 encode this"
- Nonsense is refused honestly: "xlsx to docx" → *"Spreadsheet→docx makes no
  sense. Try csv/json/xlsx/ods/pdf/html."*

## Route matrix

| Source ↓ / Target → | Route | Engine |
|---|---|---|
| md/txt/html/docx/odt/rtf/tex/epub/rst/org | ↔ each other, → pdf/pptx | pandoc → LibreOffice → stdlib text fallback (txt/md/html only) |
| doc/docx/xls/xlsx/ppt/pptx/odt/ods/odp/csv/txt/html/rtf | → pdf + office formats | LibreOffice headless |
| pdf | → txt, md | pdftotext (`-layout`, md cleanup) |
| pdf | → docx/odt/html/rtf | LibreOffice (lossy ⚠️) |
| pdf | → png/jpg (first page, 150 DPI) | pdftoppm |
| pdf | → pdf-small (or pdf + quality) | ghostscript |
| xlsx | → csv/tsv/json | openpyxl → LibreOffice |
| csv/tsv/json | → xlsx | openpyxl → LibreOffice |
| csv/tsv | ↔ json, ↔ csv/tsv, → md table | stdlib |
| json | → csv/tsv/md | stdlib (list of objects) |
| ppt/pptx/odp | ↔ each other, → pdf/html/txt | LibreOffice |
| png/jpg/gif/webp/bmp/tiff/ico | ↔ each other, → pdf | Pillow → ImageMagick |
| svg | → png/jpg/… | ImageMagick → ffmpeg (Pillow can't read SVG) |
| mp3/wav/ogg/flac/m4a/aac/opus | ↔ each other | ffmpeg |
| mp4/mkv/webm/avi/mov/wmv/flv | ↔ each other, → mp3/wav/… (audio only), → gif | ffmpeg |
| any file | → zip / tar / tar.gz / tar.bz2 / tar.xz / gz | stdlib zipfile/tarfile/gzip |
| zip/tar.* | → extract (zip-slip guarded), ↔ repackage | stdlib |
| any file | → b64 / hex | stdlib |
| file.ext.b64 / .hex | → ext (or explicit target) | stdlib decode |

Refused with a suggestion: cross-family nonsense (xlsx→docx, mp3→pdf,
png→xlsx, audio→video, image→spreadsheet…), same-format (except pdf→pdf
recompress), archive→gz, non-archive→extract, pdf-small on non-PDF.

## Lossy warnings ⚠️ (returned in `warning`, speak them)

- pdf→docx/html: layout/fonts may shift; pdf→txt/md: layout, tables, images lost.
- xlsx→csv/json: first/active sheet values only, no formulas/formatting.
- png→jpg: lossy, transparency flattened. gif→png/jpg: first frame only.
- svg→png: rasterised at default size. wav/flac→mp3: lossy.
- video→gif: no audio, lower fps/colours. video→audio: video dropped.
- pdf→png/jpg: first page only. pdf-small: images downsampled.
- md/html via stdlib fallback (no pandoc): basic headings/lists/bold/links only.

## Self-heal packages 🛠️

Missing engine → `deps.ensure(tool)` / `deps.ensure_pip(module)` is tried
defensively (once per process per tool), then an honest error naming the
package. Coordinator deps-map entries needed:

```python
TOOL_PACKAGE additions:
    "pandoc": "pandoc",
    "soffice": "libreoffice",
    "ffmpeg": "ffmpeg",
    "ffprobe": "ffmpeg",
    "magick": "imagemagick",
    "convert": "imagemagick",
    "pdftotext": "poppler-utils",
    "pdftoppm": "poppler-utils",
    "gs": "ghostscript",
PIP_PACKAGE additions:
    "PIL": "Pillow",
    "openpyxl": "openpyxl",
```

(`GRIM_CONVERTER_NO_HEAL=1` disables heal attempts, e.g. in tests/CI.)

## Honest limits

- No OCR: scanned/image PDFs extract little or no text (pdftotext).
- No transcription: audio→txt is refused, not faked.
- pandoc→pdf needs a LaTeX engine; LibreOffice fallback may reflow.
- Animated gif/webp → still image keeps first frame; image→gif is one frame.
- Encrypted/password PDFs and DRM media will fail with the engine's error.
- 7z/rar creation/extraction not in stdlib — refused, not faked.
- Very large media: ffmpeg timeout is 600s; beyond that it errors honestly.
- Verification is magic/probe-level (ffprobe, Pillow open, zip test, JSON
  parse), not a full decode of every byte.

## Tests

`python3 test_converter.py` — generates fixtures in a temp dir, live-converts
csv↔json, txt→md, md→html/txt, png→jpg/webp, wav→mp3, txt→pdf→txt roundtrip,
txt↔docx, csv→xlsx→json, zip create+extract, tar.gz, base64/hex, nonsense
refusals, overwrite numbering, missing-file and same-format errors.
Missing engines print `SKIP`, never fake `PASS`.
