#!/bin/bash
# Build the simple Grim zip 💀📦
#   ./scripts/build-zip.sh [output.zip]
# Default output: ../grim-voice-agent.zip (next to the project
# folder). NEVER includes .env, .venv, memory/, __pycache__,
# *.pyc, caches, databases or other zips — secrets/runtime state
# stay on this machine. Prints file count, size and SHA256.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
OUT="${1:-$(dirname "$ROOT")/grim-voice-agent.zip}"
case "$OUT" in /*) ;; *) OUT="$PWD/$OUT" ;; esac
[ -f "$ROOT/VERSION" ] || { echo "❌ VERSION missing in $ROOT"; exit 1; }
echo "📦 Grim $(cat "$ROOT/VERSION") -> $OUT"
ROOT="$ROOT" OUT="$OUT" python3 - <<'PYEOF'
import os, pathlib, zipfile
root = pathlib.Path(os.environ["ROOT"]); out = pathlib.Path(os.environ["OUT"])
EXCLUDE_DIRS = {".venv", "memory", "__pycache__", ".git",
                ".pytest_cache", ".mypy_cache", "node_modules"}
EXCLUDE_FILES = {".env"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".zip", ".db", ".db-wal",
                    ".db-shm", ".sqlite", ".sqlite3", ".log")
def excluded(p):
    rel = p.relative_to(root)
    if any(part in EXCLUDE_DIRS or part.startswith(".venv.broken-")
           for part in rel.parts):
        return True
    if rel.name in EXCLUDE_FILES or rel.name.startswith(".env."):
        return rel.name != ".env.example"
    return rel.name.endswith(EXCLUDE_SUFFIXES)
files = sorted(p for p in root.rglob("*")
               if p.is_file() and not p.is_symlink() and not excluded(p))
if not any(p.name == "VERSION" for p in files):
    raise SystemExit("❌ VERSION not in file list")
out.parent.mkdir(parents=True, exist_ok=True)
tmp = out.with_suffix(out.suffix + ".tmp")
with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
    for p in files:
        arc = "grim-voice-agent/" + p.relative_to(root).as_posix()
        info = zipfile.ZipInfo(arc, date_time=(2026, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = (0o755 if os.access(p, os.X_OK) else 0o644) << 16
        z.writestr(info, p.read_bytes())
# verify before publishing: no excluded entries slipped in
with zipfile.ZipFile(tmp) as z:
    bad = [n for n in z.namelist()
           if "/.venv/" in n or n.endswith("/.env") or "/memory/" in n
           or "__pycache__" in n or n.endswith(".pyc")]
    if bad:
        tmp.unlink(); raise SystemExit(f"❌ excluded files in zip: {bad}")
tmp.replace(out)
print(f"✅ {len(files)} files, {out.stat().st_size} bytes")
PYEOF
if command -v sha256sum >/dev/null 2>&1; then
  sha256sum "$OUT"
else
  python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest(), sys.argv[1])' "$OUT"
fi
