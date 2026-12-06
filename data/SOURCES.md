# Offline data

Emoji sequences and default English display names: Unicode Emoji **17.0**:
https://www.unicode.org/Public/17.0.0/emoji/emoji-test.txt

Kazakh and Russian search keywords: Unicode CLDR **48.0.0**:
- https://raw.githubusercontent.com/unicode-org/cldr-json/48.0.0/cldr-json/cldr-annotations-full/annotations/kk/annotations.json
- https://raw.githubusercontent.com/unicode-org/cldr-json/48.0.0/cldr-json/cldr-annotations-full/annotations/ru/annotations.json

Unicode data is distributed under the bundled `UNICODE-LICENSE.txt`:
https://www.unicode.org/license.txt

`tools/build_emoji.py` deterministically generates `emoji.json` from those four
downloaded files. They are downloaded only when updating the bundled data;
the application itself has no network client, accounts, API keys or telemetry.

Kaomoji are a curated list of text faces. Symbol names use Python's bundled
Unicode character database; the category lists are preserved in `legacy/python/catalog.py`. The Rust app embeds the generated
`kaomoji.json` and `symbol.json` snapshots. Their display categories are English;
the previous Kazakh category names remain in search keywords. Kaomoji names use
the English category label, and symbol names use Unicode character names.
Glyph appearance and coverage depend on the installed system fonts.
