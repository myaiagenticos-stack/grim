#!/bin/bash
# Build Grim Rust X11 hands 🦀 (Mirza already has Rust on Zorin)
set -e
cd "$(dirname "$0")"
cargo build --release
mkdir -p ~/.local/bin
cp target/release/grim-x11-hands ~/.local/bin/grim-x11-hands
echo "✅ Installed: ~/.local/bin/grim-x11-hands"
echo "Test: grim-x11-hands snapshot"
