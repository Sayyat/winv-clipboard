#!/usr/bin/python3
"""Build the bundled, offline catalog from pinned Unicode/CLDR source files.

Usage: python3 tools/build_emoji.py /path/to/downloaded/sources
Inputs and source URLs are documented in data/SOURCES.md. No runtime network.
"""
import json
from pathlib import Path
import re
import sys

source = Path(sys.argv[1])
destination = Path(__file__).resolve().parents[1] / 'data'
annotations = {}
for language in ('kk', 'ru'):
    annotations[language] = json.loads((source / (language + '.json')).read_text())['annotations']['annotations']

entries, group = [], ''
for line in (source / 'emoji-test.txt').read_text().splitlines():
    if line.startswith('# group: '):
        group = line.removeprefix('# group: ')
    match = re.match(r'^([0-9A-F ]+)\s*; fully-qualified\s*# \S+ E[\d.]+ (.+)$', line)
    if not match:
        continue
    value = ''.join(chr(int(code, 16)) for code in match[1].split())
    name = match[2]
    keywords = [name]
    title = name
    for language, lookup in annotations.items():
        found = lookup.get(value) or lookup.get(value.replace('\ufe0f', ''), {})
        keywords.extend(found.get('default', []))
        keywords.extend(found.get('tts', []))
        if language == 'kk' and found.get('tts'):
            title = found['tts'][0]
    entries.append([value, group, title, ' '.join(dict.fromkeys(keywords))])

destination.mkdir(exist_ok=True)
(destination / 'emoji.json').write_text(json.dumps({'version': '17.0', 'entries': entries},
    ensure_ascii=False, separators=(',', ':')) + '\n')
(destination / 'UNICODE-LICENSE.txt').write_bytes((source / 'UNICODE-LICENSE.txt').read_bytes())
print('Bundled emoji:', len(entries))
