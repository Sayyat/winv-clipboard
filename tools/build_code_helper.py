#!/usr/bin/env python3
"""Build the embedded VS Code adapter offline with reproducible ZIP metadata.

Development tool only; Cargo and the installed Rust app do not invoke Python.
"""
import argparse
import json
from pathlib import Path
import tempfile
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]


def build_vsix(source, destination):
    source, destination = Path(source), Path(destination)
    package = json.loads((source / 'package.json').read_text())
    manifest = ('<?xml version="1.0" encoding="utf-8"?>'
        '<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">'
        '<Metadata><Identity Language="en-US" Id="' + escape(package['name']) + '" Version="'
        + escape(package['version']) + '" Publisher="' + escape(package['publisher']) + '"/>'
        '<DisplayName>' + escape(package['displayName']) + '</DisplayName>'
        '<Description xml:space="preserve">' + escape(package['description']) + '</Description></Metadata>'
        '<Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation><Dependencies/>'
        '<Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/>'
        '</Assets></PackageManifest>')
    types = ('<?xml version="1.0" encoding="utf-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="json" ContentType="application/json"/>'
        '<Default Extension="js" ContentType="application/javascript"/>'
        '<Default Extension="vsixmanifest" ContentType="text/xml"/></Types>')
    files = {
        'extension.vsixmanifest': manifest.encode(),
        '[Content_Types].xml': types.encode(),
        'extension/package.json': (source / 'package.json').read_bytes(),
        'extension/extension.js': (source / 'extension.js').read_bytes(),
    }
    with ZipFile(destination, 'w') as archive:
        for name, content in files.items():
            entry = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            entry.compress_type = ZIP_DEFLATED
            archive.writestr(entry, content)
    return destination


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='fail if the embedded archive differs from source')
    args = parser.parse_args()
    bundled = ROOT / 'assets/code-helper.vsix'
    if args.check:
        with tempfile.TemporaryDirectory(prefix='winv-vsix-') as directory:
            built = build_vsix(ROOT / 'code_helper', Path(directory) / 'helper.vsix')
            if built.read_bytes() != bundled.read_bytes():
                raise SystemExit('Embedded adapter is stale; run python3 tools/build_code_helper.py')
        print('Embedded VS Code adapter matches source.')
    else:
        build_vsix(ROOT / 'code_helper', bundled)
        print(bundled)
