# Learning Rust with this project

**English** · [Қазақша](LEARN_RUST.kk.md)

The application has two distinct data paths:

```text
external copy → GDK Clipboard → Item → History → SQLite
panel selection → Item → paste_plan → GDK Clipboard → X11 keystrokes
```

A panel selection never calls `record_copy`. Keeping these paths separate stops
our own selections from creating or reordering clipboard-history entries.

## 1. Start with the data types

Read [`src/model.rs`](../src/model.rs) first. It has no GTK or SQLite dependency
in its logic, so you can study the language without handling interface events.

```rust
pub enum ClipKind { Text, Image }
```

An `enum` restricts a value to known variants, and `match` requires you to handle
them. The compiler catches a misspelled variant instead of accepting a string
such as `"imgae"`. `Option<&str>` represents text that might be absent;
`Result<Item>` represents an operation that can fail.

A `String` owns its text allocation. An `&str` borrows existing text. A `Vec<u8>`
owns the UTF-8 bytes of text or the bytes of a PNG image. `Item::text("Hello")?`
creates an item; `?` returns an error to the caller if creation fails.
`item.as_text()` reads the text without copying its bytes.

```sh
./tools/cargo-local.sh test model::tests
```

Exercise: add a terminal's WM_CLASS name to `is_terminal` and test its
`paste_plan`. Check that emoji spacing does not affect other applications.

## 2. Understand borrowing and mutation

In [`src/history.rs`](../src/history.rs), `record_copy(&mut self, ...)` opens a
database transaction. `&mut self` requires exclusive access to the object while
that method runs. `items(&self, ...)` accepts a shared reference.

A shared reference does not guarantee that every operation is read-only: SQLite
can modify its internal state through an `&self` API. Read each method's contract
and name rather than inferring all behavior from its receiver.

The SQLite tables are compatible with the Python reference. Item IDs are SHA-256
hashes of `kind + NUL + data`, so switching implementations preserves existing
items and recent choices.

```sh
./tools/cargo-local.sh test history::tests
```

Exercise: test that `recent_choices` never exceeds 60 entries. Use
`tempfile::tempdir()` rather than your actual clipboard directory.

## 3. Explore lazy catalogs

[`src/catalog.rs`](../src/catalog.rs) embeds JSON through `include_str!`.
`OnceCell<Vec<Choice>>` decodes a catalog on its first request and returns a
reference to the same collection afterward. Startup does not create a widget for
each of the 3,944 emoji. The picker displays at most 96 tiles per page.

English is the display language. Kazakh and Russian annotations remain in the
search keywords, so changing the display name does not remove multilingual
search or alter the inserted Unicode sequence.

Exercise: add a search example with several words to the existing catalog test.
When changing the JSON format, review the `Deserialize` type and its checks.

## 4. Follow GTK events and shared state

[`src/app.rs`](../src/app.rs) runs on GTK's main thread:

- `Rc<State>` shares ownership within that thread.
- `Weak<State>` lets callbacks refer to state without keeping it alive forever.
- `Cell<T>` updates small `Copy` values, such as the active tab.
- `RefCell<T>` enforces borrowing rules at runtime.
- `OnceCell<Ui>` builds the window only when you first press Super+V.

Do not hold a `RefCell` borrow across `.await`. For example, `capture` reads the
clipboard asynchronously before calling `history.borrow_mut()`. Keep borrows
short around GTK calls as well, because a call can dispatch another callback.
`tick` uses `take()` to move a transaction out while processing it.

The `generation` counter rejects an outdated asynchronous read after the
clipboard changes. `clipboard.is_local()` recognizes content published by this
application. An external copy of that same emoji is still an ordinary copy.

Exercise: trace `generation` through `capture` and `begin_paste`. Explain why a
panel selection does not reach `record_copy`.

## 5. Read the X11 paste state machine

[`src/x11.rs`](../src/x11.rs) uses `x11rb` for checked X11 protocol requests.
This crate forbids `unsafe` in its own Rust code. GTK and other dependencies can
still use FFI internally; the restriction applies to this crate.

`Transaction.phase` progresses through waiting for target focus, delivering the
paste shortcut and returning focus to the panel. `_NET_ACTIVE_WINDOW` alone does
not prove keyboard focus: the app also checks that the actual input focus lies
inside the target. Switching to a third window cancels the transaction without
stealing focus back.

The panel's above-window state is requested through an EWMH client message,
keeping it visible during the temporary focus transfer. A GTK `WindowHandle`
provides native dragging. The service remembers the panel position until restart.

VS Code's editor and terminal share one top-level window. The small
[`code_helper/extension.js`](../code_helper/extension.js) adapter uses VS Code's
JavaScript API to distinguish them. A terminal emoji receives one trailing ASCII
space in the same insertion; the adapter never sends Enter. Other input fields
receive the original text.

## 6. Build, test and install

[`src/install.rs`](../src/install.rs) installs the binary, shortcut and autostart
entry, keeping previous launchers in a private migration backup.
[`src/main.rs`](../src/main.rs) routes command-line arguments to those modules.

```sh
./tools/cargo-local.sh fmt --check
./tools/cargo-local.sh clippy --all-targets -- -D warnings
./tools/cargo-local.sh test
./tools/cargo-local.sh build
/usr/bin/python3 tests/run_isolated.py /path/to/Xvfb tests/test_rust_runtime.py
```

The Python harness provides an independent external paste target. The installed
Rust application does not need Python. Run UI checks on a separate Xvfb display
to avoid changing focus in your working desktop. See [BUILD.md](BUILD.md) for
window-manager and VS Code integration checks.

## 7. Settings and resource lifetimes

[`preferences.rs`](../src/preferences.rs) validates tab order, visibility and
shortcuts before writing a private JSON file with an atomic rename. It does not
modify clipboard history. [`settings_ui.rs`](../src/settings_ui.rs) edits a
separate draft; Apply commits it only after shortcut registration succeeds.

[`shortcuts.rs`](../src/shortcuts.rs) integrates with GNOME's settings or uses
X11 passive grabs. `glib_unix::unix_fd_add_local` reacts to socket input, avoiding
a background polling timer. The shortcut recorder temporarily owns a keyboard
grab; its `Drop` implementation releases that resource on completion or cancel.

Exercise: follow a failed shortcut change from the editor through registration.
Explain why the previous bindings and saved JSON still work after a conflict.

Suggested reading order: `model` → `history` → `catalog` → `x11` → `preferences`
→ `shortcuts` → `app` → `settings_ui` → `install`. Try changing a small existing
test before taking on the whole UI.
