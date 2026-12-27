# WinV Clipboard

[![Checks](https://github.com/Sayyat/winv-clipboard/actions/workflows/check.yml/badge.svg)](https://github.com/Sayyat/winv-clipboard/actions/workflows/check.yml)

**English** · [Қазақша](README.kk.md)

A native, offline emoji and clipboard panel for Linux, built with Rust and GTK4.
Press **Super+V** (the Windows key + V) for the panel, or **Super+.** for Emoji,
pick an item, and paste it into the application you were using.
No account, cloud sync, GIF service or browser engine.
Python is not required to run the application.

## Features

| Tab | Contents |
| --- | --- |
| Recent | Your last 60 emoji, kaomoji and symbol selections |
| Emoji | 3,944 Unicode 17.0 sequences, with English names and multilingual search |
| Kaomoji | 128 text faces in seven categories |
| Symbols | 793 punctuation, currency, mathematical and other symbols |
| Clipboard | Searchable plain-text and PNG history, up to 100 items |

The interface, category labels and default catalog names are in English. Emoji
search also understands Kazakh and Russian keywords. Catalogs are bundled and
loaded on demand; the picker creates at most 96 tiles per page.

The panel stays visible after pasting, so you can insert several items without
reopening it. Drag the **WinV Clipboard** title area if it covers your text. Its
position is remembered until the service restarts. Clicking another application,
pressing **Esc**, or pressing **Super+V** again closes it.

**Arrow keys** enter the results immediately and navigate between items, staying
within the list or grid at its edges. While editing a search, **Left/Right** move
the text cursor; **Up/Down** enter the results. **Enter** picks the focused item,
or the first result while searching. **Tab** reaches interface controls.
**Ctrl+Tab** and **Ctrl+Shift+Tab** switch between visible tabs in your chosen
order. Clicking an item pastes it into the original target window.

Selections from this panel do not create or reorder clipboard-history entries.
Recent emoji, kaomoji and symbol choices are stored separately. External copies
are captured normally, including a value you previously picked from the panel.

## Settings

Click the gear button in the panel or run `winv-clipboard --settings`.

- **Keyboard shortcuts:** record a key combination for the panel and for Emoji.
  The panel shortcut opens the configured default tab; the Emoji shortcut opens
  Emoji directly. A shortcut can also be disabled.
- **Tabs:** drag the handles to reorder tabs, use the arrow buttons, show/hide
  individual tabs, and choose a visible tab as the default.
- **Reset defaults:** restore the original choices in the editor, then press
  **Apply** to save them. Closing the window discards unapplied changes.

Changes take effect without restarting. Preferences are saved in
`$XDG_CONFIG_HOME/winv-clipboard/settings.json` (normally
`~/.config/winv-clipboard/settings.json`), separately from clipboard history.
Updates preserve those preferences. At least one tab must remain visible.
The Emoji shortcut is inactive while the Emoji tab is hidden.

The app checks desktop shortcuts and X11 key grabs for conflicts. A failed change
leaves the previous shortcuts and saved preferences intact. GNOME uses its
native custom shortcuts; other X11 desktops use the service's own bindings.

## Install

Build dependencies on Ubuntu 24.04:

```sh
sudo apt install build-essential pkg-config libgtk-4-dev libsqlite3-dev
cargo build --locked --release
./target/release/winv-clipboard --install
```

Installation is per-user and does not need root. The installer sets up login
autostart and the configured global shortcuts. If a key combination is already
in use, open Settings from the application launcher and choose another one.

Runtime requirements: **GTK 4.8+, GLib 2.80+, SQLite, X11 or Wayland (GNOME), and a session D-Bus**.
A color emoji font such as Noto Color Emoji is recommended. See the
[build guide](docs/BUILD.md) for dependencies, packages and isolated tests.

```sh
winv-clipboard --status
winv-clipboard --settings
winv-clipboard --emoji
winv-clipboard --quit
winv-clipboard --background
```

## Desktop support

| Environment | Status |
| --- | --- |
| GNOME on Wayland (Ubuntu 26.04 / GNOME 50) | Tested: `xdg-desktop-portal` (`RemoteDesktop` v2 + `Clipboard` v1) with companion `winv-clipboard@sayat` Shell extension for always-on-top, zero-blink paste, window-class detection, and position memory |
| GNOME on X11 | Tested, with automatic shortcut setup |
| Other X11 desktops | Automatic X11 shortcuts; tested with Openbox for shortcuts, settings, stacking and drag |
| Other Wayland desktops | Portal clipboard & paste fallback (brief hide/reopen on paste; no per-window class detection) |
| macOS | No backend yet; a possible future port |
| Windows | Outside the project scope |

On GNOME Wayland, the first run asks once for **Remote Interaction / Clipboard**
permission and saves a private `restore_token` in
`$XDG_CONFIG_HOME/winv-clipboard/wayland-portal.token` (`0600`). Subsequent
logins reconnect silently. GNOME displays its standard remote-interaction
indicator in the top bar while the portal session is active; clicking it closes
the session. After a fresh `--install`, log out and back in once so GNOME Shell
loads the bundled `winv-clipboard@sayat` helper extension.

A small local [VS Code extension](code_helper/) handles terminal emoji insertion.
It appends one ASCII space to a single emoji **only in the integrated terminal**,
working around overlapping glyphs. Editor and search-field text stays unchanged.
Recognized standalone terminals also receive a trailing space after emoji. The
app never sends Enter. It preserves plain text and PNG, rather than rich-text
formatting or file-manager copy operations.

## Local data

History lives in `$XDG_DATA_HOME/winv-clipboard/history.sqlite3` (normally
`~/.local/share/winv-clipboard/`). The directory uses `0700` permissions and the
database uses `0600`. Storage is limited to 100 entries, 8 MiB per item and 48 MiB
overall. Clipboard text is not logged. The app has no network client or telemetry.

The Rust installer preserves existing history and the archived Python install.
For a migrated installation, restore the previous launchers with:

```sh
~/.local/share/winv-clipboard/bin/winv-clipboard --rollback
```

The application runs separately from GNOME Shell and does not restart it.

## Development and learning

Read [Learning Rust with this project](docs/LEARN_RUST.md)
([Қазақша](docs/LEARN_RUST.kk.md)) for a module walkthrough and exercises.
English is the primary language for maintained documentation and interface text;
translations and multilingual catalog keywords are welcome.

```sh
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
node tests/test_code_helper.js
python3 tools/build_code_helper.py --check
```

| Module | Responsibility |
| --- | --- |
| `src/model.rs` | Data types, search and paste rules |
| `src/history.rs` | Compatible SQLite storage |
| `src/catalog.rs` | Lazy offline catalogs |
| `src/x11.rs` | Focus, stacking, placement and keystrokes |
| `src/app.rs` | GTK interface and clipboard service |
| `src/install.rs` | Per-user installation and rollback |
| `src/preferences.rs` | Validated settings and atomic persistence |
| `src/shortcuts.rs` | GNOME/X11 bindings, conflict detection and key capture |
| `src/settings_ui.rs` | Native settings editor with a separate draft |

See [CONTRIBUTING.md](CONTRIBUTING.md) and the [build guide](docs/BUILD.md) for the
full checks. GitHub Actions runs formatting, Clippy, Rust tests, adapter checks,
and clipboard/window-manager integration on an isolated display. The
[Python reference](legacy/python/README.md) is archived for comparison and
migration tests.

Catalog sources and third-party terms: [data/SOURCES.md](data/SOURCES.md) and
[Unicode License](data/UNICODE-LICENSE.txt).
