"""Package the tiny local VS Code adapter, without npm or network access."""
import json
from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED

EXTENSION_ID = 'sayat.winv-clipboard'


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
    with ZipFile(destination, 'w', ZIP_DEFLATED) as archive:
        archive.writestr('extension.vsixmanifest', manifest)
        archive.writestr('[Content_Types].xml', types)
        for name in ('package.json', 'extension.js'):
            archive.write(source / name, 'extension/' + name)
    return destination
