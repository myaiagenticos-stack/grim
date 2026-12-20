#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
cargo build --release
mkdir -p ~/.local/bin
cp target/release/grim-files ~/.local/bin/grim-files
echo "✅ Installed ~/.local/bin/grim-files"
echo "🧪 Test: grim-files list downloads"
