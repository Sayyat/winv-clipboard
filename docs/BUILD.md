# Build and run

Rust 1.92+ (edition 2024), Cargo, pkg-config, a C linker, GTK 4.8+, GLib 2.80+,
SQLite 3 and X11 development libraries are required. This project has been built
and tested on Ubuntu 24.04 (GNOME/X11) and Ubuntu 26.04 (GNOME Shell 50/Wayland).
A session D-Bus and either X11 or Wayland (with `xdg-desktop-portal`
`RemoteDesktop` v2 and `Clipboard` v1) are required at runtime.

On Debian/Ubuntu, an administrator can install the build dependencies:

```sh
sudo apt install build-essential pkg-config libgtk-4-dev libsqlite3-dev
cargo build --locked --release
./target/release/winv-clipboard --install
```

`--install` is per-user and needs no root. It starts the service, installs
`~/.local/bin/winv-clipboard`, adds autostart, configures GNOME Super+V when
GNOME's settings schemas are available, and installs the bundled
`winv-clipboard@sayat` helper extension under
`~/.local/share/gnome-shell/extensions/`. On a fresh GNOME Wayland install, log
out and back in once so GNOME Shell loads the extension. Other X11 desktops use
passive key grabs in the service. Both backends respect the user's saved
preferences.

Runtime: GTK4, GLib 2.80+, SQLite, X11 or Wayland, and a color emoji font.
Catalogs, the offline VS Code extension, and the GNOME Shell helper extension
are embedded in the binary. Python is not a runtime dependency. Binary builds
target their build machine's libc baseline; this Ubuntu build is not a universal
binary for older distributions.

## Optional per-user development sysroot

Development packages were downloaded, not installed system-wide, then extracted
under `~/.cache/winv-rust-build/sysroot`. `tools/cargo-local.sh` uses that directory
only when system `pkg-config` cannot find GTK4/SQLite. It does not change global
library paths or install packages.

To reproduce the cache on Ubuntu amd64, create private `archives/partial` and
`sysroot` directories under `~/.cache/winv-rust-build`, then use APT's
`--download-only --no-install-recommends` with `Debug::NoLocking=true`,
`Dir::Cache::archives` and `Dir::State::extended_states` pointing inside that
cache to download `libgtk-4-dev libsqlite3-dev` and dependencies. Extract each
`.deb` with `dpkg-deb -x`. Unversioned linker `.so` symlinks must resolve to the
matching runtime libraries already installed on the host. This workaround is
specific to a matching host distribution; normal system development packages
are preferable on another machine.

```sh
./tools/cargo-local.sh build --locked --release
./tools/cargo-local.sh test --locked
./tools/cargo-local.sh clippy --all-targets -- -D warnings
```

No Python is run by Cargo or by the native application. The original Python
sources are archived under `legacy/python/` for migration and rollback tests.
The integration harness uses an independent GTK3 paste target.

## Embedded VS Code adapter

The small `assets/code-helper.vsix` archive is checked in because Cargo embeds
it without a Python or npm build dependency. After changing `code_helper/`, run:

```sh
python3 tools/build_code_helper.py
python3 tools/build_code_helper.py --check
node tests/test_code_helper.js
```

The offline builder uses fixed ZIP metadata, so identical sources produce
identical bytes. The helper has its own version in `code_helper/package.json`.

## Isolated integration checks

Install Xvfb and Python's GTK3 bindings for the test harness only:

```sh
sudo apt install xvfb python3-gi gir1.2-gtk-3.0 gir1.2-atspi-2.0 at-spi2-core openbox
./tools/cargo-local.sh build
/usr/bin/python3 tests/run_isolated.py /usr/bin/Xvfb tests/test_rust_runtime.py
```

The harness starts a separate display, session bus, XDG data and configuration
directories. It checks real XTest paste, PRIMARY isolation, repeated emoji,
focus-based closing, clipboard history and image capture. It never changes the
user's active display. Set `WINV_RUST_BINARY` to an absolute release binary path
to verify the release build.

The stacking/drag regression uses a real window manager inside Xvfb, so that a
panel which stays mapped but is briefly covered by the target also fails:

```sh
WINV_TEST_WM=/usr/bin/openbox /usr/bin/python3 tests/run_isolated.py /usr/bin/Xvfb tests/test_rust_window_manager.py
```

It samples the stacking order throughout repeated paste, checks for unmap/map
events, drags the native title handle and verifies the position after reopening.
The application itself does not require Openbox; this is a test dependency only.

Settings are tested through GTK accessibility actions and real XTest keys/drags:

```sh
WINV_TEST_WM=/usr/bin/openbox /usr/bin/python3 tests/run_isolated.py /usr/bin/Xvfb tests/test_rust_settings.py
/usr/bin/python3 tests/run_isolated.py /usr/bin/Xvfb tests/test_gnome_shortcuts.py
```

The GNOME test uses a private keyfile settings backend, without starting GNOME
Shell or accessing the user's dconf database. It checks conflict reporting,
preserved custom bindings, installation updates and migration rollback.
On a minimal desktop/CI image it also needs the `gsettings-desktop-schemas` and
`gnome-settings-daemon-common` schema packages.
The settings UI test covers direct shortcuts, reordering, hidden tabs, default
selection, recording/cancellation, persistence and reset.

The optional VS Code end-to-end test also needs `python3-websocket` and a local
VS Code installation. It runs a separate profile on the isolated display:

```sh
/usr/bin/python3 tests/run_isolated.py /usr/bin/Xvfb tests/test_rust_vscode.py
```

GitHub Actions runs Rust formatting/lints/unit tests, the adapter checks, and
clipboard, window-manager and settings integration on Ubuntu 24.04. The VS Code
end-to-end test is a local check because the CI runner does not include Code.

## Migration rollback

The native installer preserves `history.sqlite3` and the installed Python files.
It records launchers and the previous GNOME shortcut in private
`~/.local/share/winv-clipboard/rust-migration.json` before switching.

```sh
~/.local/share/winv-clipboard/bin/winv-clipboard --rollback
```

Rollback restores those launchers and, when a previous Python app exists, starts
it again. It does not restart GNOME Shell or reenable old shell extensions.
History remains compatible in both directions.

The legacy rollback path uses the original Python runtime and `setsid` from
util-linux. The Rust service detaches itself through the safe `rustix` API.
