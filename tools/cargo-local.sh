#!/bin/sh
# Standard Cargo, with a local development sysroot only when system headers
# are unavailable. No system packages or global environment are changed.
set -eu
if ! pkg-config --exists gtk4 sqlite3; then
    winv_sysroot="${XDG_CACHE_HOME:-$HOME/.cache}/winv-rust-build/sysroot"
    if [ ! -f "$winv_sysroot/usr/lib/x86_64-linux-gnu/pkgconfig/gtk4.pc" ]; then
        echo 'GTK development files are missing. Install libgtk-4-dev and libsqlite3-dev, or see docs/BUILD.md.' >&2
        exit 1
    fi
    export PKG_CONFIG_SYSROOT_DIR="$winv_sysroot"
    export PKG_CONFIG_LIBDIR="$winv_sysroot/usr/lib/x86_64-linux-gnu/pkgconfig:$winv_sysroot/usr/share/pkgconfig:$winv_sysroot/usr/lib/pkgconfig:/usr/share/pkgconfig:/usr/lib/x86_64-linux-gnu/pkgconfig"
fi
exec cargo "$@"
