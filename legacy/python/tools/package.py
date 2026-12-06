#!/usr/bin/python3
"""Build a small native Linux package or portable source archive."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from version import VERSION
from vscode_helper import build_vsix

FILES = ('app.py', 'catalog.py', 'history.py', 'x11.py', 'vscode_config.py',
         'vscode_helper.py', 'version.py', 'install.py', 'README.md')


def copy_resources(destination):
    destination.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        shutil.copy2(ROOT / name, destination / name)
    shutil.copytree(ROOT / 'data', destination / 'data')
    shutil.copytree(ROOT / 'code_helper', destination / 'code_helper')


def build(kind, output):
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='winv-package-') as directory:
        stage = Path(directory)
        if kind == 'vsix':
            return build_vsix(ROOT / 'code_helper', output / ('winv-code-helper-' + VERSION + '.vsix'))
        if kind == 'tar':
            source = stage / ('winv-clipboard-' + VERSION)
            copy_resources(source)
            archive = output / (source.name + '.tar.gz')
            with tarfile.open(archive, 'w:gz') as tar:
                tar.add(source, arcname=source.name)
            return archive
        resource = stage / 'usr/share/winv-clipboard'
        copy_resources(resource)
        binaries = stage / 'usr/bin'
        binaries.mkdir(parents=True)
        for name, entry in (('winv-clipboard', 'app.py'), ('winv-clipboard-setup', 'install.py')):
            launcher = binaries / name
            launcher.write_text('#!/bin/sh\nexec /usr/bin/python3 /usr/share/winv-clipboard/' + entry + ' "$@"\n')
            launcher.chmod(0o755)
        desktop = stage / 'usr/share/applications/winv-clipboard.desktop'
        desktop.parent.mkdir(parents=True)
        desktop.write_text('[Desktop Entry]\nType=Application\nName=WinV Clipboard\n'
            'Comment=Offline emoji, kaomoji, symbols and clipboard history\n'
            'Exec=winv-clipboard\nIcon=edit-paste\nTerminal=false\nCategories=Utility;\n')
        control = stage / 'DEBIAN/control'
        control.parent.mkdir()
        control.write_text('Package: winv-clipboard\nVersion: ' + VERSION + '\nArchitecture: all\n'
            'Maintainer: WinV Clipboard maintainers\nSection: utils\nPriority: optional\n'
            'Depends: python3, python3-gi, gir1.2-gtk-3.0, libx11-6, libxtst6\n'
            'Recommends: fonts-noto-color-emoji\n'
            'Description: Native offline emoji, kaomoji, symbols and clipboard panel for Linux X11\n'
            ' Five GTK tabs with search, recent selections and focus-aware automatic paste.\n')
        artifact = output / ('winv-clipboard_' + VERSION + '_all.deb')
        subprocess.run(['dpkg-deb', '--root-owner-group', '--build', str(stage), str(artifact)], check=True)
        return artifact


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('format', choices=('deb', 'tar', 'vsix'))
    parser.add_argument('--output', type=Path, default=ROOT / 'dist')
    args = parser.parse_args()
    print(build(args.format, args.output.resolve()))
