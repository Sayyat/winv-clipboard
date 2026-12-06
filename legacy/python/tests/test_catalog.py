from pathlib import Path
import tempfile
import unittest

from catalog import Catalog
from history import History, MAX_RECENT


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog()

    def test_lazy_catalogs_and_unicode_sequences(self):
        self.assertEqual(self.catalog._collections, {})
        self.assertGreater(len(self.catalog.entries('emoji')), 3900)
        self.assertEqual(set(self.catalog._collections), {'emoji'})
        for value in ('😀', '❤️', '👩‍💻', '👍🏽', '🇰🇿'):
            choice = self.catalog.find('emoji', value)
            self.assertEqual(choice.text, value)

    def test_search_in_three_languages_and_categories(self):
        for query in ('cat', 'мысық', 'кошка'):
            self.assertTrue(self.catalog.search('emoji', query), query)
        for kind in ('emoji', 'kaomoji', 'symbol'):
            entries = self.catalog.entries(kind)
            self.assertEqual(len(entries), len({c.text for c in entries}))
            category = self.catalog.categories(kind)[0]
            self.assertTrue(all(c.category == category for c in self.catalog.search(kind, category=category)))
        self.assertEqual(self.catalog.find('kaomoji', r'¯\_(ツ)_/¯').text, r'¯\_(ツ)_/¯')
        for value in ('₸', '→', '±', '©', 'Ω', '°'):
            self.assertIsNotNone(self.catalog.find('symbol', value))

    def test_recent_choices_persist_without_mixing_clipboard_history(self):
        with tempfile.TemporaryDirectory() as directory:
            history = History(Path(directory))
            history.add('text', b'30')
            for choice in self.catalog.entries('emoji')[:MAX_RECENT + 5]:
                history.remember_choice(choice.kind, choice.text)
            history.remember_choice('symbol', '₸')
            history.remember_choice('symbol', '₸')
            self.assertEqual(len(history.recent_choices()), MAX_RECENT)
            self.assertEqual(history.recent_choices()[0], ('symbol', '₸'))
            self.assertEqual(history.items()[0].text, '30')
            reopened = History(directory)
            self.assertEqual(reopened.recent_choices()[0], ('symbol', '₸'))
            reopened.forget_choice('symbol', '₸')
            self.assertNotIn(('symbol', '₸'), reopened.recent_choices())
            self.assertEqual(reopened.count(), 1)
            reopened.db.close()
            history.db.close()
