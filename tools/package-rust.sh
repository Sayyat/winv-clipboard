#!/bin/sh
# Build a native per-user archive; GTK and SQLite remain system libraries.
set -eu
winv_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
"$winv_root/tools/cargo-local.sh" build --locked --release --manifest-path "$winv_root/Cargo.toml"
winv_version=$("$winv_root/target/release/winv-clipboard" --version | awk '{print $3}')
winv_arch=$(uname -m)
winv_stage=$(mktemp -d)
trap 'rm -rf "$winv_stage"' EXIT HUP INT TERM
winv_name="winv-clipboard-$winv_version-linux-$winv_arch"
mkdir -p "$winv_stage/$winv_name/bin" "$winv_stage/$winv_name/docs" "$winv_stage/$winv_name/data" "$winv_root/dist"
# Only ship reviewed source directories; never include .git, local history,
# editor configuration, logs, caches or arbitrary files from the working tree.
tar -C "$winv_root" --exclude=__pycache__ --exclude='*.pyc' --exclude='*.sqlite*' --exclude='*.db*' --exclude='*.log' \
    --exclude='.env*' --exclude='*.pem' --exclude='*.key' --exclude='.venv' \
    -cf - .cargo .github .gitignore .gitattributes .editorconfig Cargo.toml Cargo.lock README.md README.kk.md CONTRIBUTING.md \
    src assets code_helper data docs tests tools legacy | tar -C "$winv_stage/$winv_name" -xf -
cp "$winv_root/target/release/winv-clipboard" "$winv_stage/$winv_name/bin/"
cp "$winv_root/README.md" "$winv_stage/$winv_name/"
cp "$winv_root/docs/BUILD.md" "$winv_stage/$winv_name/docs/"
cp "$winv_root/data/UNICODE-LICENSE.txt" "$winv_root/data/SOURCES.md" "$winv_stage/$winv_name/data/"
printf '%s\n' 'Run ./bin/winv-clipboard --install to install for the current user.' 'GTK4 4.8+, GLib 2.80+, SQLite and an X11 session are required.' > "$winv_stage/$winv_name/INSTALL.txt"
tar -czf "$winv_root/dist/$winv_name.tar.gz" -C "$winv_stage" "$winv_name"
printf '%s\n' "$winv_root/dist/$winv_name.tar.gz"
