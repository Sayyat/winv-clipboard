# Contributing

English is the primary language for maintained documentation, UI text and code
comments. Translations and multilingual catalog keywords are welcome. Existing
Kazakh guides are linked from the English README and Rust learning guide.

Start with the [build guide](docs/BUILD.md) and
[Learning Rust with this project](docs/LEARN_RUST.md).

The maintained application lives in `src/`. `legacy/python/` is an archived
reference used by migration tests. Keep clipboard capture separate from panel
publication: choosing an item must not create or reorder a history entry.

Before submitting a change, run the relevant checks:

```sh
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
node tests/test_code_helper.js
python3 tools/build_code_helper.py --check
```

For focus, paste or UI changes, also run the isolated clipboard and
window-manager tests described in the build guide. Settings and shortcut changes
also need the native settings UI and isolated GNOME configuration checks.
Use Xvfb rather than your
working desktop. VS Code has a separate local integration check.

When changing catalogs, keep the inserted Unicode sequences intact and retain
existing language keywords. Default display names and categories are English.
When changing the VS Code extension, rebuild `assets/code-helper.vsix` with
`python3 tools/build_code_helper.py`; Cargo embeds that offline archive.

Describe the user-visible problem, resulting behavior and relevant verification
in your pull request. Keep generated binaries, clipboard history, credentials,
logs and personal configuration out of commits.
