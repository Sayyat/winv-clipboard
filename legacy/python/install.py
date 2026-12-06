#!/usr/bin/python3
"""Per-user Linux installation. No root, downloads or GNOME Shell restarts."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import time

from gi.repository import Gio, GLib
from vscode_config import with_terminal_paste, with_terminal_emoji_gap, without_terminal_paste
from version import VERSION
from vscode_helper import build_vsix, EXTENSION_ID

SOURCE = Path(__file__).resolve().parent
DATA_HOME = Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local/share'))
CONFIG_HOME = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config'))
DEST = DATA_HOME / 'winv-clipboard'
APP = DEST / 'app.py'
OLD_EXTENSION = 'clipboard-indicator@tudmotu.com'
BINDING_PATH = '/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/winv-clipboard/'
BACKUP = DEST / 'integration-backup.json'
KEYBINDINGS = CONFIG_HOME / 'Code/User/keybindings.json'
AUTOSTART = CONFIG_HOME / 'autostart/winv-clipboard.desktop'
DESKTOP = DATA_HOME / 'applications/winv-clipboard.desktop'
LAUNCHER = Path(os.environ.get('WINV_BIN_DIR', Path.home() / '.local/bin')) / 'winv-clipboard'
LAUNCHER_MARKER = '# WinV Clipboard user launcher'
COMMAND = shlex.join(['/usr/bin/python3', str(APP)])
RESOURCE_FILES = ('app.py', 'history.py', 'x11.py', 'catalog.py', 'vscode_config.py', 'vscode_helper.py', 'version.py')
env = {key: value for key, value in os.environ.items() if not key.startswith('SNAP')}
env['GTK_USE_PORTAL'] = '0'


def gnome_settings():
    """Other desktops must not load or require GNOME's GSettings schemas."""
    if 'GNOME' not in os.environ.get('XDG_CURRENT_DESKTOP', '').upper():
        return None
    source = Gio.SettingsSchemaSource.get_default()
    names = ('org.gnome.settings-daemon.plugins.media-keys',
             'org.gnome.settings-daemon.plugins.media-keys.custom-keybinding', 'org.gnome.shell')
    schemas = [source.lookup(name, True) if source else None for name in names]
    if not all(schemas):
        return None
    return (Gio.Settings.new_full(schemas[0], None, None),
            Gio.Settings.new_full(schemas[1], None, BINDING_PATH),
            Gio.Settings.new_full(schemas[2], None, None))


def service_running():
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    return bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
        'org.freedesktop.DBus', 'NameHasOwner', GLib.Variant('(s)', ('org.sayat.WinVClipboard',)),
        GLib.VariantType.new('(b)'), Gio.DBusCallFlags.NONE, 2000, None).unpack()[0]


def app_command(argument, **kwargs):
    return subprocess.run(['/usr/bin/python3', str(APP), argument], env=env,
                          timeout=8, capture_output=True, text=True, **kwargs)


def stop_service():
    if not service_running():
        return
    app_command('--quit', check=True)
    deadline = time.monotonic() + 3
    while service_running():
        if time.monotonic() > deadline:
            raise RuntimeError('Previous clipboard process did not stop')
        time.sleep(.05)


def start_service():
    with open(DEST / 'service.log', 'a') as log:
        os.chmod(DEST / 'service.log', 0o600)
        process = subprocess.Popen(['/usr/bin/python3', str(APP), '--background'],
            env=env, stdout=log, stderr=log, start_new_session=True)
    deadline = time.monotonic() + 5
    while not service_running():
        if process.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError('Clipboard service did not start; inspect ' + str(DEST / 'service.log'))
        time.sleep(.05)
    status = json.loads(app_command('--status', check=True).stdout)
    if status.get('version') != VERSION or status.get('tabs') != ['recent', 'emoji', 'kaomoji', 'symbol', 'clipboard']:
        raise RuntimeError('Installed service is not the expected version')


def extension_installed():
    return bool(shutil.which('gnome-extensions') and subprocess.run(
        ['gnome-extensions', 'info', OLD_EXTENSION], capture_output=True, timeout=4).returncode == 0)


def restore():
    if not BACKUP.exists():
        raise RuntimeError('No integration backup exists')
    backup = json.loads(BACKUP.read_text())
    settings = gnome_settings()
    if settings:
        media, binding, shell = settings
        if binding.get_string('command') == COMMAND:
            media.set_strv('custom-keybindings', [path for path in media.get_strv('custom-keybindings')
                                                if path != BINDING_PATH])
            for key in ('name', 'command', 'binding'):
                binding.reset(key)
    for path in (AUTOSTART, DESKTOP):
        if path.exists() and str(APP) in path.read_text():
            path.unlink()
    if LAUNCHER.exists() and LAUNCHER_MARKER in LAUNCHER.read_text():
        LAUNCHER.unlink()
    if KEYBINDINGS.exists() and backup.get('vscode_rule', True):
        content = KEYBINDINGS.read_text()
        changed = without_terminal_paste(content)
        if changed != content:
            KEYBINDINGS.write_text(changed)
    ready = DEST / 'code-helper-ready'
    if ready.exists():
        if shutil.which('code'):
            subprocess.run(['code', '--uninstall-extension', EXTENSION_ID], env=env,
                           capture_output=True, text=True, timeout=30)
        ready.unlink()
    Gio.Settings.sync()
    if settings and backup.get('extension_enabled') and extension_installed():
        subprocess.run(['gnome-extensions', 'enable', OLD_EXTENSION], check=True, timeout=5)
    stop_service()
    print('Integration removed. Previous extension restored where applicable. Local history retained.')


def install(no_shortcut=False):
    if os.environ.get('XDG_SESSION_TYPE') == 'wayland':
        raise RuntimeError('Automatic paste currently requires X11. Wayland support is not implemented yet.')
    from x11 import X11
    check = X11()
    check.lib.XCloseDisplay(check.display)
    settings = None if no_shortcut else gnome_settings()
    if settings:
        media, binding, shell = settings
        if BINDING_PATH in media.get_strv('custom-keybindings') and binding.get_string('command') != COMMAND:
            raise RuntimeError('Shortcut path belongs to another command')
    if LAUNCHER.exists() and LAUNCHER_MARKER not in LAUNCHER.read_text():
        raise RuntimeError('Launcher path belongs to another command: ' + str(LAUNCHER))
    for name in RESOURCE_FILES:
        if not (SOURCE / name).is_file():
            raise RuntimeError('Missing application resource: ' + name)
    json.loads((SOURCE / 'data/emoji.json').read_text())
    content = KEYBINDINGS.read_text() if KEYBINDINGS.exists() else None
    changed = with_terminal_emoji_gap(with_terminal_paste(content)) if content is not None else None
    DEST.mkdir(parents=True, exist_ok=True, mode=0o700)
    DEST.chmod(0o700)
    if not BACKUP.exists():
        backup = {'extension_enabled': bool(settings and OLD_EXTENSION in shell.get_strv('enabled-extensions')
                  and OLD_EXTENSION not in shell.get_strv('disabled-extensions')), 'vscode_rule': changed is not None}
        BACKUP.write_text(json.dumps(backup, indent=2))
        BACKUP.chmod(0o600)
        if content is not None:
            previous = DEST / 'vscode-keybindings.before.jsonc'
            previous.write_text(content)
            previous.chmod(0o600)
    # Only application resources are replaced. The SQLite history is never copied
    # over; its additive migration keeps old history and recent choices intact.
    was_running = service_running()
    previous_files = {}
    for path in [DEST / name for name in RESOURCE_FILES] + list((DEST / 'data').glob('*')):
        if path.is_file():
            previous_files[path] = path.read_bytes()
    stop_service()
    try:
        for name in RESOURCE_FILES:
            if SOURCE / name != DEST / name:
                shutil.copy2(SOURCE / name, DEST / name)
        if SOURCE / 'data' != DEST / 'data':
            shutil.copytree(SOURCE / 'data', DEST / 'data', dirs_exist_ok=True)
        if SOURCE / 'code_helper' != DEST / 'code_helper':
            shutil.copytree(SOURCE / 'code_helper', DEST / 'code_helper', dirs_exist_ok=True)
        start_service()
    except Exception:
        stop_service()
        for path, data in previous_files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        if was_running and previous_files:
            with open(DEST / 'service.log', 'a') as log:
                subprocess.Popen(['/usr/bin/python3', str(APP), '--background'], env=env,
                                 stdout=log, stderr=log, start_new_session=True)
        raise
    try:
        if settings and extension_installed():
            subprocess.run(['gnome-extensions', 'disable', OLD_EXTENSION], check=True, timeout=5)
        helper_ready = False
        if content is not None and shutil.which('code'):
            vsix = build_vsix(DEST / 'code_helper', DEST / 'winv-code-helper.vsix')
            result = subprocess.run(['code', '--install-extension', str(vsix), '--force'],
                                    env=env, capture_output=True, text=True, timeout=30)
            if result.returncode:
                raise RuntimeError('VS Code helper installation failed: ' + result.stdout + result.stderr)
            helper_ready = True
        if changed is not None and changed != content:
            KEYBINDINGS.write_text(changed)
        if helper_ready:
            time.sleep(.3)
            (DEST / 'code-helper-ready').touch(mode=0o600)
        for path, suffix in ((AUTOSTART, ' --background'), (DESKTOP, '')):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('[Desktop Entry]\nType=Application\nName=WinV Clipboard\n'
                'Comment=Offline emoji, kaomoji, symbols and clipboard history\n'
                'Exec=' + COMMAND + suffix + '\nIcon=edit-paste\nTerminal=false\n'
                'Categories=Utility;\nX-GNOME-Autostart-enabled=true\n')
        LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
        LAUNCHER.write_text('#!/bin/sh\n' + LAUNCHER_MARKER + '\nexec ' + COMMAND + ' "$@"\n')
        LAUNCHER.chmod(0o755)
        if settings:
            binding.set_string('name', 'WinV Clipboard')
            binding.set_string('command', COMMAND)
            binding.set_string('binding', '<Super>v')
            paths = media.get_strv('custom-keybindings')
            if BINDING_PATH not in paths:
                media.set_strv('custom-keybindings', paths + [BINDING_PATH])
        Gio.Settings.sync()
    except Exception:
        restore()
        raise
    print('Installed five offline tabs. No shell restart required.')
    if helper_ready:
        print('Local VS Code terminal emoji adapter installed.')
    if settings:
        print('Win+V opens the panel.')
    else:
        print('Bind Super+V in your desktop keyboard settings to: ' + str(LAUNCHER))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--uninstall', action='store_true', help='Remove integration; retain local history')
    parser.add_argument('--no-shortcut', action='store_true', help='Install without GNOME keyboard integration')
    args = parser.parse_args()
    try:
        restore() if args.uninstall else install(args.no_shortcut)
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as exc:
        parser.exit(1, str(exc) + '\n')
