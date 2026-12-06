//! SQLite storage shared with the Python reference implementation.
//! Copy capture and picker publication are deliberately different operations.
use crate::model::*;
use anyhow::{Context, Result, bail};
use rusqlite::{Connection, params};
use std::{
    fs,
    os::unix::fs::{OpenOptionsExt, PermissionsExt},
    path::Path,
    time::{SystemTime, UNIX_EPOCH},
};

pub struct History {
    db: Connection,
}

fn timestamp() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos()
        .min(i64::MAX as u128) as i64
}

impl History {
    pub fn open(directory: &Path) -> Result<Self> {
        fs::create_dir_all(directory)?;
        fs::set_permissions(directory, fs::Permissions::from_mode(0o700))?;
        let path = directory.join("history.sqlite3");
        fs::OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(false)
            .mode(0o600)
            .open(&path)?;
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600))?;
        let db = Connection::open(&path).context("Cannot open clipboard history")?;
        db.busy_timeout(std::time::Duration::from_secs(2))?;
        db.execute_batch("CREATE TABLE IF NOT EXISTS clips (id TEXT PRIMARY KEY, kind TEXT, data BLOB, used INTEGER);
            CREATE TABLE IF NOT EXISTS recent_choices (kind TEXT, value TEXT, used INTEGER, PRIMARY KEY(kind,value));
            CREATE TABLE IF NOT EXISTS app_state (name TEXT PRIMARY KEY, value TEXT);")?;
        Ok(Self { db })
    }

    /// Only call this after an external clipboard change, never after `choose`.
    pub fn record_copy(&mut self, item: &Item) -> Result<()> {
        let tx = self.db.transaction()?;
        tx.execute("INSERT INTO clips VALUES (?1,?2,?3,?4) ON CONFLICT(id) DO UPDATE SET used=excluded.used",
            params![item.id, item.kind.as_str(), item.data, timestamp()])?;
        tx.execute(
            "DELETE FROM clips WHERE id NOT IN (SELECT id FROM clips ORDER BY used DESC LIMIT ?1)",
            [MAX_ITEMS as i64],
        )?;
        let mut total: i64 = tx.query_row(
            "SELECT COALESCE(SUM(length(data)),0) FROM clips",
            [],
            |row| row.get(0),
        )?;
        while total > MAX_TOTAL_BYTES as i64 {
            let (id, size): (String, i64) = tx.query_row(
                "SELECT id,length(data) FROM clips ORDER BY used LIMIT 1",
                [],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )?;
            tx.execute("DELETE FROM clips WHERE id=?1", [id])?;
            total -= size;
        }
        tx.execute("DELETE FROM app_state WHERE name='last_published'", [])?;
        tx.commit()?;
        Ok(())
    }
    pub fn items(&self, query: &str) -> Result<Vec<Item>> {
        let mut statement = self
            .db
            .prepare("SELECT id,kind,data FROM clips ORDER BY used DESC")?;
        let rows = statement.query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, Vec<u8>>(2)?,
            ))
        })?;
        let mut items = Vec::new();
        for row in rows {
            let (id, kind, data) = row?;
            let Some(kind) = ClipKind::parse(&kind) else {
                continue;
            };
            if kind == ClipKind::Text && std::str::from_utf8(&data).is_err() {
                continue;
            }
            let item = Item { id, kind, data };
            if item.matches(query) {
                items.push(item);
            }
        }
        Ok(items)
    }
    pub fn count(&self) -> Result<i64> {
        Ok(self
            .db
            .query_row("SELECT COUNT(*) FROM clips", [], |r| r.get(0))?)
    }
    pub fn remove(&self, id: &str) -> Result<()> {
        self.db.execute("DELETE FROM clips WHERE id=?1", [id])?;
        Ok(())
    }
    pub fn last_published(&self) -> Result<Option<String>> {
        use rusqlite::OptionalExtension;
        Ok(self
            .db
            .query_row(
                "SELECT value FROM app_state WHERE name='last_published'",
                [],
                |r| r.get(0),
            )
            .optional()?)
    }
    pub fn mark_published(&self, id: &str) -> Result<()> {
        self.db.execute("INSERT INTO app_state VALUES ('last_published',?1) ON CONFLICT(name) DO UPDATE SET value=excluded.value", [id])?;
        Ok(())
    }
    pub fn remember(&mut self, kind: ChoiceKind, text: &str) -> Result<()> {
        if text.is_empty() || text.chars().count() > 512 {
            bail!("Invalid recent choice");
        }
        let tx = self.db.transaction()?;
        tx.execute("INSERT INTO recent_choices VALUES (?1,?2,?3) ON CONFLICT(kind,value) DO UPDATE SET used=excluded.used",
            params![kind.as_str(), text, timestamp()])?;
        tx.execute("DELETE FROM recent_choices WHERE rowid NOT IN (SELECT rowid FROM recent_choices ORDER BY used DESC LIMIT ?1)", [MAX_RECENT as i64])?;
        tx.commit()?;
        Ok(())
    }
    pub fn recent(&self) -> Result<Vec<(ChoiceKind, String)>> {
        let mut statement = self
            .db
            .prepare("SELECT kind,value FROM recent_choices ORDER BY used DESC")?;
        let rows =
            statement.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?;
        Ok(rows
            .collect::<rusqlite::Result<Vec<_>>>()?
            .into_iter()
            .filter_map(|(kind, text)| ChoiceKind::parse(&kind).map(|kind| (kind, text)))
            .collect())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn publication_does_not_create_or_reorder_history() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let mut history = History::open(temp.path())?;
        let old = Item::text("Ескі мәтін")?;
        history.record_copy(&old)?;
        history.record_copy(&Item::text("30")?)?;
        let before = history.items("")?;
        history.mark_published(&old.id)?;
        history.remember(ChoiceKind::Emoji, "👩‍💻")?;
        assert_eq!(history.items("")?, before);
        drop(history);
        let mut history = History::open(temp.path())?;
        assert_eq!(history.last_published()?, Some(old.id.clone()));
        assert_eq!(history.recent()?, vec![(ChoiceKind::Emoji, "👩‍💻".into())]);
        // An explicit external copy of that same value is a new copy event.
        history.record_copy(&old)?;
        assert_eq!(history.items("")?[0], old);
        assert_eq!(history.last_published()?, None);
        Ok(())
    }
    #[test]
    fn bounded_and_private() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let mut h = History::open(temp.path())?;
        for n in 0..105 {
            h.record_copy(&Item::text(&n.to_string())?)?;
        }
        assert_eq!(h.count()?, 100);
        assert_eq!(
            fs::metadata(temp.path().join("history.sqlite3"))?
                .permissions()
                .mode()
                & 0o777,
            0o600
        );
        assert_eq!(
            fs::metadata(temp.path())?.permissions().mode() & 0o777,
            0o700
        );
        Ok(())
    }
}
