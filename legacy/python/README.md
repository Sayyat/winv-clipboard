> Archived Python 0.2.2 reference. The maintained Rust application is at the repository root.
> Run the commands below from `legacy/python/`. Catalogs and the VS Code adapter
> are shared with the maintained app through relative symlinks.

# WinV Clipboard 0.2

Linux-ке арналған жеңіл GTK панелі: эмодзи, каомодзи, символдар және алмасу
буфері. Python жүйелік GTK 3 виджеттерін қолданады. Браузер қозғалтқышы,
Electron, веб-интерфейс, аккаунт, GIF сервисі және бұлттық синхрондау жоқ.

**Win+V** панельді буфер тарихынан ашады. Мәтінді, суретті немесе таңбаны
басқанда ол алдыңғы белсенді терезеге бірден қойылады. Enter — таңдау,
Esc — жабу, Ctrl+Tab / Ctrl+Shift+Tab — қойындылар арасында ауысу.
Таңдағаннан кейін панель ашық қалады: бірнеше таңбаны қатар қоюға болады.
Басқа терезеге ауысқанда, Esc немесе Win+V басқанда жабылады.

## Бес қойынды

- **Жақында** — соңғы таңдалған эмодзи, каомодзи және символдар; 60 жазба.
- **Эмодзи** — Unicode 17.0 каталогындағы 3 944 тізбек, тоғыз санат.
- **Каомодзи** — жеті санаттағы 128 мәтіндік бет-әлпет.
- **Символдар** — 793 валюта, математика, көрсеткі, тыныс және басқа белгі.
- **Буфер** — мәтіндер мен PNG суреттерінің ізделетін тарихы; 100 жазбаға дейін.

Барлық каталог жергілікті. Эмодзиді қазақша, орысша және ағылшынша атауларымен
іздеуге болады. Каталогтар тек қажет кезде жүктеледі; экранда бір уақытта
ең көбі 96 таңба виджеті жасалады. Соңғы таңдаулар қайта ашқанда да сақталады.
Таңбалардың көрінісі мен жаңа эмодзилердің қолдауы жүйедегі қаріпке байланысты.

Панельден қою буфер тарихына жаңа жазба қоспайды және бұрынғы жазбалардың ретін
өзгертпейді. Тарих басқа бағдарламалардан көшірілген мазмұнды сақтайды;
эмодзи, каомодзи және символ таңдаулары «Жақында» қойындысында бөлек сақталады.
Бұрын сақталған тарих жаңартуда өшірілмейді.

## Linux support

| Environment | This release |
| --- | --- |
| Ubuntu GNOME on X11 | Tested; installer binds Super+V automatically |
| Other Linux desktops on X11 | Same GTK/X11 backend; bind the shortcut in desktop settings; not yet tested on each desktop |
| Wayland | Not implemented; requires compositor/portal integration for history and automatic paste |
| macOS | Future port; no macOS backend yet |
| Windows | Outside project scope |

GTK UI, offline catalogs and local storage are separate from `x11.py`, which
handles focus and paste. A future backend can reuse the catalogs and history.
The app runs outside GNOME Shell and never patches or restarts the desktop.

Dependencies: Python 3.10+, PyGObject, GTK 3, libX11, libXtst, and a session D-Bus.
Color emoji fonts such as Noto Color Emoji are recommended. Use your Linux
package manager to install these system dependencies; no pip packages are
required for normal use.

## Install and update

Extract the portable archive or use the source directory, then run:

```sh
/usr/bin/python3 install.py
```

Installation is per user, without sudo. It follows `XDG_DATA_HOME` and
`XDG_CONFIG_HOME`, creates `~/.local/bin/winv-clipboard`, and enables login
startup. GNOME keyboard integration is optional:

```sh
/usr/bin/python3 install.py --no-shortcut
```

On other X11 desktops, bind **Super+V** to `~/.local/bin/winv-clipboard` in the
desktop's keyboard shortcut settings. Installation does not require GNOME schemas
on those desktops. Shell logout/restart is not needed.

If a VS Code user keybindings file already exists, the installer adds a scoped
**Ctrl+V → terminal paste when `terminalFocus`** rule. Editor bindings are
preserved. The prior file is backed up. The original Clipboard Indicator is
disabled only where installed and GNOME integration is used. Its history is
imported once without modifying its cache.

When VS Code is installed, setup also installs the bundled local
`sayat.winv-clipboard` adapter and two context-specific private shortcut rules.
They add one trailing ASCII space after an emoji **only in terminals**. VS Code
editors and other input fields receive the original emoji without a space.
The adapter uses VS Code's terminal API to send emoji and space together, with
`addNewLine=false`; it does not execute a command. It accepts only one emoji
grapheme, rejects controls/multiline text, and has no network or npm dependency.
Setup installs it from the local VSIX, and uninstall removes it. If the adapter
is not configured, the GTK app falls back to ordinary Ctrl+V in VS Code.

Updates retain the SQLite history and recent choices. If the new process fails
to start, the installer restores the previous application resources and process.

```sh
/usr/bin/python3 install.py --uninstall
```

Uninstall removes this app's integration and VS Code rule, restores the prior
extension where applicable, and stops the process. Local history is retained.

## Packages

Prebuilt artifacts are in `dist/` after running:

```sh
/usr/bin/python3 tools/package.py deb
/usr/bin/python3 tools/package.py tar
/usr/bin/python3 tools/package.py vsix
```

The architecture-independent `.deb` declares the system dependencies for
Debian/Ubuntu. It contains no package installation hooks that change user
settings. After installing it, `winv-clipboard-setup` configures the current
user's shortcut and autostart. The `.tar.gz` is for installation from source on
other Linux distributions with the dependencies above.

## Local data and paste behavior

`$XDG_DATA_HOME/winv-clipboard/history.sqlite3` stores clipboard history and
recent choices (default: `~/.local/share/winv-clipboard/`). The directory is
private (`0700`) and database permissions are `0600`. Clipboard storage is bounded
by 100 entries, 8 MiB per entry and 48 MiB total. No clipboard text is logged.

Selecting content publishes **CLIPBOARD** and leaves it there for delayed
readers, without feeding the app's own selection changes back into history.
Capture tracks the selection owner, so copying the same emoji from another
application still creates a normal history entry. A retained startup snapshot
of the last internal publication is not counted as a new copy.
X11 PRIMARY selection is separate and is never used for paste.
Standalone terminals receive Ctrl+Shift+V; other applications receive Ctrl+V.
Paste waits for the original window to regain focus and for modifiers to be
released, delivers the shortcut, and returns focus to the still-visible panel.
Only this controlled focus transfer is exempt from closing on focus loss.
If the user switches to a third window during paste, the panel closes and does
not steal focus back. Dismissing it cancels pending paste/refocus work.
If focus restoration fails, it leaves the content copied and skips the keystroke.
The app never sends Enter. The target needs an editable field that accepts paste.

This release preserves plain text and PNG images, including Unicode emoji
sequences. Rich formatting and file-manager copy operations are not preserved.
Unicode data sources and attribution are in [data/SOURCES.md](data/SOURCES.md).

## Development checks

```sh
/usr/bin/python3 -m unittest discover -s tests -p test_history.py -v
/usr/bin/python3 -m unittest discover -s tests -p test_catalog.py -v
/usr/bin/python3 -m unittest discover -s tests -p test_vscode_config.py -v
/usr/bin/python3 tests/run_isolated.py /path/to/Xvfb tests/test_x11_integration.py
/usr/bin/python3 tests/run_isolated.py /path/to/Xvfb tests/test_install_integration.py
/usr/bin/python3 tests/run_isolated.py /path/to/Xvfb tests/test_vscode_integration.py
```

GUI tests run on an isolated X display, D-Bus session and XDG directories. They
cover text/image paste, PRIMARY=`30`, modifiers, focus changes, all five tabs,
Unicode sequences, search, categories, pagination, recent choices, install/update,
startup rollback and uninstall. The VS Code checks use a separate temporary
profile and exercise editor and terminal paste with Unicode. They additionally
need the Python `websocket` test helper. Native previews can be generated by
running `tests/preview.py` through the isolated runner.
