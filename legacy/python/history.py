"""Private, bounded local clipboard storage. No clipboard contents in logs."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time

MAX_ITEM_BYTES = 8 * 1024 * 1024
MAX_ITEMS = 100
MAX_TOTAL_BYTES = 48 * 1024 * 1024
MAX_RECENT = 60


@dataclass(frozen=True)
class Item:
    id: str
    kind: str
    data: bytes

    @classmethod
    def create(cls, kind, data):
        return cls(hashlib.sha256(kind.encode() + b'\0' + data).hexdigest(), kind, data)

    @property
    def text(self):
        return self.data.decode('utf-8') if self.kind == 'text' else 'Сурет'


class History:
    def __init__(self, directory):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.chmod(0o700)
        path = directory / 'history.sqlite3'
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        path.chmod(0o600)
        self.db = sqlite3.connect(path)
        self.db.execute('CREATE TABLE IF NOT EXISTS clips '
                        '(id TEXT PRIMARY KEY, kind TEXT, data BLOB, used INTEGER)')
        self.db.execute('CREATE TABLE IF NOT EXISTS recent_choices '
                        '(kind TEXT, value TEXT, used INTEGER, PRIMARY KEY(kind, value))')
        self.db.execute('CREATE TABLE IF NOT EXISTS app_state (name TEXT PRIMARY KEY, value TEXT)')

    def add(self, kind, data):
        if kind not in ('text', 'image') or not data or len(data) > MAX_ITEM_BYTES:
            return None
        if kind == 'text':
            data.decode('utf-8')
        item = Item.create(kind, data)
        key = item.id
        with self.db:
            self.db.execute('INSERT INTO clips VALUES (?, ?, ?, ?) '
                            'ON CONFLICT(id) DO UPDATE SET used=excluded.used',
                            (key, kind, data, time.time_ns()))
            self.db.execute('DELETE FROM clips WHERE id NOT IN '
                            '(SELECT id FROM clips ORDER BY used DESC LIMIT ?)', (MAX_ITEMS,))
            total = self.db.execute('SELECT COALESCE(SUM(length(data)), 0) FROM clips').fetchone()[0]
            while total > MAX_TOTAL_BYTES:
                oldest, size = self.db.execute(
                    'SELECT id, length(data) FROM clips ORDER BY used LIMIT 1').fetchone()
                self.db.execute('DELETE FROM clips WHERE id=?', (oldest,))
                total -= size
        return item

    def count(self):
        return self.db.execute('SELECT COUNT(*) FROM clips').fetchone()[0]

    def last_published(self):
        row = self.db.execute("SELECT value FROM app_state WHERE name='last_published'").fetchone()
        return row[0] if row else None

    def mark_published(self, key):
        with self.db:
            if key is None:
                self.db.execute("DELETE FROM app_state WHERE name='last_published'")
            else:
                self.db.execute("INSERT INTO app_state VALUES ('last_published', ?) "
                                'ON CONFLICT(name) DO UPDATE SET value=excluded.value', (key,))

    def remember_choice(self, kind, value):
        if kind not in ('emoji', 'kaomoji', 'symbol') or not value or len(value) > 512:
            raise ValueError('Invalid recent choice')
        with self.db:
            self.db.execute('INSERT INTO recent_choices VALUES (?, ?, ?) '
                            'ON CONFLICT(kind, value) DO UPDATE SET used=excluded.used',
                            (kind, value, time.time_ns()))
            self.db.execute('DELETE FROM recent_choices WHERE rowid NOT IN '
                            '(SELECT rowid FROM recent_choices ORDER BY used DESC LIMIT ?)', (MAX_RECENT,))

    def recent_choices(self):
        return self.db.execute('SELECT kind, value FROM recent_choices ORDER BY used DESC').fetchall()

    def forget_choice(self, kind, value):
        with self.db:
            self.db.execute('DELETE FROM recent_choices WHERE kind=? AND value=?', (kind, value))

    def items(self, query=''):
        items = [Item(*row) for row in self.db.execute(
            'SELECT id, kind, data FROM clips ORDER BY used DESC')]
        return [item for item in items if query.casefold() in item.text.casefold()]

    def remove(self, key):
        with self.db:
            self.db.execute('DELETE FROM clips WHERE id=?', (key,))

    def import_indicator(self, path):
        """One-time import; never edit the original extension's cache."""
        if self.db.execute('PRAGMA user_version').fetchone()[0]:
            return
        try:
            entries = json.loads(Path(path).read_text())
        except (OSError, ValueError):
            entries = []
        for entry in entries:
            mime = entry.get('mimetype', 'text/plain')
            content = entry.get('contents', '')
            if not isinstance(content, str) or content.startswith('winvcheck'):
                continue
            if mime.startswith('text/') or mime in ('STRING', 'UTF8_STRING'):
                self.add('text', content.encode('utf-8'))
            elif mime == 'image/png':
                # Accept only an immediate file in the original cache directory.
                image = Path(content)
                if image.parent.resolve() == Path(path).parent.resolve():
                    try:
                        if image.stat().st_size <= MAX_ITEM_BYTES:
                            self.add('image', image.read_bytes())
                    except OSError:
                        pass
        self.db.execute('PRAGMA user_version=1')
        self.db.commit()
