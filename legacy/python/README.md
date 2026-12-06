# Archived Python reference

**English** · [Қазақша](README.kk.md)

This directory preserves the Python 0.2.2 implementation for comparison,
learning and migration/rollback tests. The maintained Rust application is at the
[repository root](../../README.md). New features belong in the Rust version.

The reference uses Python 3, PyGObject, GTK3, X11 and XTest. Its `data/` and
`code_helper/` directories are relative symlinks to the shared resources at the
repository root. Those resources follow the maintained application's catalog
language and adapter version.

Run reference checks from this directory:

```sh
cd legacy/python
/usr/bin/python3 -m unittest discover -s tests -p test_history.py -v
/usr/bin/python3 -m unittest discover -s tests -p test_catalog.py -v
/usr/bin/python3 -m unittest discover -s tests -p test_vscode_config.py -v
/usr/bin/python3 tests/run_isolated.py /path/to/Xvfb tests/test_x11_integration.py
```

GUI checks use a separate display, session bus and XDG directories. The original
installer and package tool remain here for historical reference. Use the Rust
installer described in the root README for normal use.

Clipboard IDs and the SQLite schema are shared with Rust. The Rust integration
suite copies these files into a temporary installation to verify that rollback
preserves stored items and recent choices.

For the original feature descriptions and Python installation commands, see the
[archived Kazakh documentation](README.kk.md).
