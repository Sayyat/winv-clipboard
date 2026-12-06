import json
import os
from pathlib import Path
import tempfile
import unittest

from history import History, MAX_ITEMS, MAX_ITEM_BYTES
from x11 import paste_keys


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'data'
        self.history = History(self.path)

    def tearDown(self):
        self.history.db.close()
        self.temp.cleanup()

    def test_older_selection_stays_current_and_survives_restart(self):
        older = self.history.add('text', 'Алдыңғы мәтін'.encode())
        self.history.add('text', b'30')
        self.history.add(older.kind, older.data)
        restarted = History(self.path)
        self.assertEqual(restarted.items()[0].text, 'Алдыңғы мәтін')
        self.assertEqual(len(restarted.items()), 2)
        restarted.db.close()

    def test_bounds_and_private_permissions(self):
        for i in range(MAX_ITEMS + 5):
            self.history.add('text', str(i).encode())
        self.assertEqual(len(self.history.items()), MAX_ITEMS)
        self.assertIsNone(self.history.add('image', b'x' * (MAX_ITEM_BYTES + 1)))
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(self.path / 'history.sqlite3').st_mode & 0o777, 0o600)

    def test_import_is_once_and_preserves_original(self):
        cache = Path(self.temp.name) / 'registry.txt'
        content = json.dumps([{'contents': 'ескі', 'mimetype': 'text/plain'},
                              {'contents': 'жаңа', 'mimetype': 'UTF8_STRING'}])
        cache.write_text(content)
        self.history.import_indicator(cache)
        self.assertEqual([i.text for i in self.history.items()], ['жаңа', 'ескі'])
        self.history.remove(self.history.items()[0].id)
        self.history.import_indicator(cache)
        self.assertEqual(len(self.history.items()), 1)
        self.assertEqual(cache.read_text(), content)

    def test_search_unicode_and_delete(self):
        item = self.history.add('text', 'Сәлем ӘЛЕМ'.encode())
        self.assertEqual(self.history.items('әлем'), [item])
        self.history.remove(item.id)
        self.assertEqual(self.history.items(), [])

    def test_terminal_shortcuts(self):
        for wm_class in ('gnome-terminal-server Gnome-terminal', 'org.gnome.Console kgx',
                         'kitty kitty', 'Alacritty Alacritty', 'xfce4-terminal Xfce4-terminal'):
            self.assertEqual(paste_keys(wm_class), ('Control_L', 'Shift_L', 'v'))
        for wm_class in ('google-chrome Google-chrome', 'code Code', 'TelegramDesktop', ''):
            self.assertEqual(paste_keys(wm_class), ('Control_L', 'v'))


if __name__ == '__main__':
    unittest.main()
