//! Bundled SQLite WAL + FTS5 storage implementation with read-only schema compatibility guard.

use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};

use chrono::Utc;
use rla_domain::{Category, ErrorCode, OpId, Paper, PaperId, ReadingStatus, RlaError};
use rusqlite::{params, Connection, OpenFlags, TransactionBehavior};
use tracing::debug;

use crate::{
    matches_query_tokens, OpLogEntry, OpStatus, StoragePort, WorkspaceSnapshot,
    EXPECTED_SCHEMA_VERSION,
};

const REQUIRED_TABLES: &[&str] = &[
    "meta",
    "categories",
    "papers",
    "papers_fts",
    "snapshots",
    "op_log",
];

pub struct SqliteStorage {
    db_path: PathBuf,
    conn: Connection,
}

impl SqliteStorage {
    /// Exclusively initialize a new SQLite workbench database with WAL + FTS5 schema v1.
    /// Fails closed if `db_path` already exists.
    pub fn init_new(db_path: &Path, workspace_id: &str) -> Result<Self, RlaError> {
        if db_path.exists() {
            return Err(RlaError::new(
                ErrorCode::TargetAlreadyExists,
                format!("database already exists at {}", db_path.display()),
                "Use open_existing for an initialized workspace or choose a new directory.",
            ));
        }
        if let Some(parent) = db_path.parent() {
            fs::create_dir_all(parent).map_err(|e| {
                RlaError::new(
                    ErrorCode::IoError,
                    format!("failed to create directory {}: {e}", parent.display()),
                    "Verify directory permissions on a local drive.",
                )
            })?;
        }

        let flags = OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_CREATE;
        let conn = Connection::open_with_flags(db_path, flags).map_err(sqlite_err)?;

        conn.execute_batch(
            "
            PRAGMA journal_mode = WAL;
            PRAGMA synchronous = NORMAL;
            PRAGMA foreign_keys = ON;

            CREATE TABLE meta (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE categories (
                seq  INTEGER PRIMARY KEY AUTOINCREMENT,
                id   TEXT UNIQUE NOT NULL,
                json TEXT NOT NULL
            );

            CREATE TABLE papers (
                seq  INTEGER PRIMARY KEY AUTOINCREMENT,
                id   TEXT UNIQUE NOT NULL,
                json TEXT NOT NULL
            );

            CREATE VIRTUAL TABLE papers_fts USING fts5(
                paper_id UNINDEXED,
                title,
                title_zh,
                authors,
                venue,
                doi,
                tags,
                handwritten_note
            );

            CREATE TABLE snapshots (
                snapshot_id    TEXT PRIMARY KEY,
                created_at_utc TEXT NOT NULL,
                payload_json   TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL
            );

            CREATE TABLE op_log (
                seq             INTEGER PRIMARY KEY AUTOINCREMENT,
                op_id           TEXT UNIQUE NOT NULL,
                title           TEXT NOT NULL,
                plan_digest_hex TEXT NOT NULL,
                diff_preview    TEXT NOT NULL,
                status          TEXT NOT NULL,
                snapshot_id     TEXT,
                created_at_utc  TEXT NOT NULL,
                undone_at_utc   TEXT
            );
            ",
        )
        .map_err(sqlite_err)?;

        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?1, ?2)",
            params!["schema_version", EXPECTED_SCHEMA_VERSION.to_string()],
        )
        .map_err(sqlite_err)?;
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?1, ?2)",
            params!["workspace_id", workspace_id],
        )
        .map_err(sqlite_err)?;

        debug!(path = %db_path.display(), workspace_id, "initialized sqlite storage v1");
        Ok(Self {
            db_path: db_path.to_path_buf(),
            conn,
        })
    }

    /// Re-open an existing workspace database after performing a read-only compatibility probe.
    /// Never auto-migrates or modifies incompatible databases.
    pub fn open_existing(db_path: &Path) -> Result<Self, RlaError> {
        if !db_path.exists() {
            return Err(RlaError::new(
                ErrorCode::StorageSchemaMismatch,
                format!("database file missing: {}", db_path.display()),
                "Run `rla-cli init --workspace <DIR>` to create a new workspace first.",
            ));
        }

        // 1. Read-only compatibility guard (never mutates DB or creates missing tables)
        {
            let ro_conn =
                Connection::open_with_flags(db_path, OpenFlags::SQLITE_OPEN_READ_ONLY).map_err(
                    |e| {
                        RlaError::new(
                            ErrorCode::StorageSchemaMismatch,
                            format!("unable to open database read-only: {e}"),
                            "Check file permissions and verify the file is a valid SQLite database.",
                        )
                    },
                )?;

            let mut stmt = ro_conn
                .prepare("SELECT name FROM sqlite_master WHERE type = 'table'")
                .map_err(schema_err)?;
            let mut present_tables = HashSet::new();
            let rows = stmt
                .query_map([], |row| row.get::<_, String>(0))
                .map_err(schema_err)?;
            for row in rows {
                present_tables.insert(row.map_err(schema_err)?);
            }

            for required in REQUIRED_TABLES {
                if !present_tables.contains(*required) {
                    return Err(RlaError::new(
                        ErrorCode::StorageSchemaMismatch,
                        format!("missing required table '{required}'"),
                        "Refusing to open or auto-migrate incompatible database.",
                    ));
                }
            }

            let ver: String = ro_conn
                .query_row(
                    "SELECT value FROM meta WHERE key = 'schema_version'",
                    [],
                    |row| row.get(0),
                )
                .map_err(|_| {
                    RlaError::new(
                        ErrorCode::StorageSchemaMismatch,
                        "missing schema_version in meta table",
                        "Refusing to open database without explicit v1 schema metadata.",
                    )
                })?;

            if ver != EXPECTED_SCHEMA_VERSION.to_string() {
                return Err(RlaError::new(
                    ErrorCode::StorageSchemaMismatch,
                    format!(
                        "unsupported schema_version '{ver}' (expected '{EXPECTED_SCHEMA_VERSION}')"
                    ),
                    "Auto-migration is disabled; use the matching RLA version or restore from snapshot.",
                ));
            }
        }

        // 2. Open read-write after passing read-only verification
        let conn =
            Connection::open_with_flags(db_path, OpenFlags::SQLITE_OPEN_READ_WRITE).map_err(sqlite_err)?;
        conn.execute_batch("PRAGMA journal_mode = WAL; PRAGMA foreign_keys = ON;")
            .map_err(sqlite_err)?;

        Ok(Self {
            db_path: db_path.to_path_buf(),
            conn,
        })
    }

    pub fn db_path(&self) -> &Path {
        &self.db_path
    }

    fn save_single_paper(&mut self, paper: &Paper) -> Result<(), RlaError> {
        let json = serde_json::to_string(paper).map_err(json_err)?;
        let tx = self
            .conn
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(sqlite_err)?;
        tx.execute(
            "UPDATE papers SET json = ?1 WHERE id = ?2",
            params![json, paper.id.0],
        )
        .map_err(sqlite_err)?;
        tx.execute(
            "DELETE FROM papers_fts WHERE paper_id = ?1",
            params![paper.id.0],
        )
        .map_err(sqlite_err)?;
        tx.execute(
            "INSERT INTO papers_fts (paper_id, title, title_zh, authors, venue, doi, tags, handwritten_note)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
            params![
                paper.id.0,
                paper.title,
                paper.title_zh,
                paper.authors,
                paper.venue,
                paper.doi,
                paper.tags.join(" "),
                paper.handwritten_note,
            ],
        )
        .map_err(sqlite_err)?;
        tx.commit().map_err(sqlite_err)?;
        Ok(())
    }

    fn write_categories_and_papers_tx(
        tx: &rusqlite::Transaction<'_>,
        categories: &[Category],
        papers: &[Paper],
    ) -> Result<(), RlaError> {
        tx.execute("DELETE FROM categories", [])
            .map_err(sqlite_err)?;
        tx.execute("DELETE FROM papers", []).map_err(sqlite_err)?;
        tx.execute("DELETE FROM papers_fts", [])
            .map_err(sqlite_err)?;

        for cat in categories {
            let json = serde_json::to_string(cat).map_err(json_err)?;
            tx.execute(
                "INSERT INTO categories (id, json) VALUES (?1, ?2)",
                params![cat.id.0, json],
            )
            .map_err(sqlite_err)?;
        }

        for paper in papers {
            let json = serde_json::to_string(paper).map_err(json_err)?;
            tx.execute(
                "INSERT INTO papers (id, json) VALUES (?1, ?2)",
                params![paper.id.0, json],
            )
            .map_err(sqlite_err)?;
            tx.execute(
                "INSERT INTO papers_fts (paper_id, title, title_zh, authors, venue, doi, tags, handwritten_note)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
                params![
                    paper.id.0,
                    paper.title,
                    paper.title_zh,
                    paper.authors,
                    paper.venue,
                    paper.doi,
                    paper.tags.join(" "),
                    paper.handwritten_note,
                ],
            )
            .map_err(sqlite_err)?;
        }
        Ok(())
    }
}

impl StoragePort for SqliteStorage {
    fn backend_name(&self) -> &'static str {
        "sqlite-wal-fts5"
    }

    fn schema_version(&self) -> u32 {
        EXPECTED_SCHEMA_VERSION
    }

    fn integrity_check(&self) -> Result<bool, RlaError> {
        let res: String = self
            .conn
            .query_row("PRAGMA integrity_check", [], |row| row.get(0))
            .map_err(sqlite_err)?;
        Ok(res == "ok")
    }

    fn list_categories(&self) -> Result<Vec<Category>, RlaError> {
        let mut stmt = self
            .conn
            .prepare("SELECT json FROM categories ORDER BY seq ASC")
            .map_err(sqlite_err)?;
        let rows = stmt
            .query_map([], |row| row.get::<_, String>(0))
            .map_err(sqlite_err)?;
        let mut out = Vec::new();
        for row in rows {
            let raw = row.map_err(sqlite_err)?;
            out.push(serde_json::from_str(&raw).map_err(json_err)?);
        }
        Ok(out)
    }

    fn list_papers(&self) -> Result<Vec<Paper>, RlaError> {
        let mut stmt = self
            .conn
            .prepare("SELECT json FROM papers ORDER BY seq ASC")
            .map_err(sqlite_err)?;
        let rows = stmt
            .query_map([], |row| row.get::<_, String>(0))
            .map_err(sqlite_err)?;
        let mut out = Vec::new();
        for row in rows {
            let raw = row.map_err(sqlite_err)?;
            out.push(serde_json::from_str(&raw).map_err(json_err)?);
        }
        Ok(out)
    }

    fn get_paper(&self, id: &PaperId) -> Result<Paper, RlaError> {
        let raw: String = self
            .conn
            .query_row("SELECT json FROM papers WHERE id = ?1", params![id.0], |row| {
                row.get(0)
            })
            .map_err(|_| {
                RlaError::new(
                    ErrorCode::NotFound,
                    format!("paper {} not found", id.0),
                    "Verify the paper identifier.",
                )
            })?;
        serde_json::from_str(&raw).map_err(json_err)
    }

    fn search_papers(&self, query: &str) -> Result<Vec<Paper>, RlaError> {
        let tokens: Vec<&str> = query.split_whitespace().collect();
        if tokens.is_empty() {
            return self.list_papers();
        }

        let categories = self.list_categories()?;
        let mut fts_terms = Vec::new();
        for tok in &tokens {
            let low = tok.to_lowercase();
            if !low.starts_with("$in:") && !low.starts_with("$status:") && !low.starts_with('#') {
                fts_terms.push(format!("\"{}\"", tok.replace('"', "\"\"")));
            }
        }

        let candidates: Vec<Paper> = if fts_terms.is_empty() {
            self.list_papers()?
        } else {
            let fts_query = fts_terms.join(" AND ");
            let mut stmt = self
                .conn
                .prepare(
                    "SELECT p.json FROM papers p
                     INNER JOIN papers_fts f ON p.id = f.paper_id
                     WHERE papers_fts MATCH ?1
                     ORDER BY p.seq ASC",
                )
                .map_err(sqlite_err)?;
            let rows = stmt
                .query_map(params![fts_query], |row| row.get::<_, String>(0))
                .map_err(sqlite_err)?;
            let mut fts_hits = Vec::new();
            for row in rows {
                let raw = row.map_err(sqlite_err)?;
                fts_hits.push(serde_json::from_str::<Paper>(&raw).map_err(json_err)?);
            }
            // Fall back to full scan for short CJK substrings not tokenized by default unicode61 FTS5
            if fts_hits.is_empty() {
                self.list_papers()?
            } else {
                fts_hits
            }
        };

        Ok(candidates
            .into_iter()
            .filter(|p| matches_query_tokens(p, &categories, &tokens))
            .collect())
    }

    fn set_reading_status(
        &mut self,
        paper_id: &PaperId,
        status: ReadingStatus,
        confirmed_at: Option<String>,
    ) -> Result<Paper, RlaError> {
        let mut paper = self.get_paper(paper_id)?;
        paper.reading = status;
        paper.reading_confirmed_at = confirmed_at;
        self.save_single_paper(&paper)?;
        Ok(paper)
    }

    fn update_handwritten_note(
        &mut self,
        paper_id: &PaperId,
        note: &str,
    ) -> Result<Paper, RlaError> {
        let mut paper = self.get_paper(paper_id)?;
        paper.handwritten_note = note.to_string();
        self.save_single_paper(&paper)?;
        Ok(paper)
    }

    fn toggle_starred(&mut self, paper_id: &PaperId) -> Result<Paper, RlaError> {
        let mut paper = self.get_paper(paper_id)?;
        paper.starred = !paper.starred;
        self.save_single_paper(&paper)?;
        Ok(paper)
    }

    fn set_pdf_path(
        &mut self,
        paper_id: &PaperId,
        pdf_path: Option<String>,
    ) -> Result<Paper, RlaError> {
        let mut paper = self.get_paper(paper_id)?;
        paper.pdf_path = pdf_path;
        self.save_single_paper(&paper)?;
        Ok(paper)
    }

    fn capture_snapshot(&mut self, snapshot_id: &str) -> Result<WorkspaceSnapshot, RlaError> {
        let categories = self.list_categories()?;
        let papers = self.list_papers()?;
        let snap = WorkspaceSnapshot::from_state(
            snapshot_id,
            Utc::now().to_rfc3339(),
            &categories,
            &papers,
        )?;
        self.conn
            .execute(
                "INSERT INTO snapshots (snapshot_id, created_at_utc, payload_json, payload_sha256)
                 VALUES (?1, ?2, ?3, ?4)",
                params![
                    snap.snapshot_id,
                    snap.created_at_utc,
                    snap.payload_json,
                    snap.payload_sha256
                ],
            )
            .map_err(sqlite_err)?;
        Ok(snap)
    }

    fn restore_snapshot(&mut self, snapshot_id: &str) -> Result<(), RlaError> {
        let (created_at_utc, payload_json, payload_sha256): (String, String, String) = self
            .conn
            .query_row(
                "SELECT created_at_utc, payload_json, payload_sha256
                 FROM snapshots WHERE snapshot_id = ?1",
                params![snapshot_id],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
            )
            .map_err(|_| {
                RlaError::new(
                    ErrorCode::UndoUnavailable,
                    format!("snapshot '{snapshot_id}' not found"),
                    "Cannot restore missing snapshot.",
                )
            })?;

        let snap = WorkspaceSnapshot {
            snapshot_id: snapshot_id.to_string(),
            created_at_utc,
            payload_json,
            payload_sha256,
        };
        let decoded = snap.verify_and_decode()?;

        let tx = self
            .conn
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(sqlite_err)?;
        Self::write_categories_and_papers_tx(&tx, &decoded.categories, &decoded.papers)?;
        tx.commit().map_err(sqlite_err)?;
        Ok(())
    }

    fn save_categories_and_papers(
        &mut self,
        categories: Vec<Category>,
        papers: Vec<Paper>,
    ) -> Result<(), RlaError> {
        let tx = self
            .conn
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(sqlite_err)?;
        Self::write_categories_and_papers_tx(&tx, &categories, &papers)?;
        tx.commit().map_err(sqlite_err)?;
        Ok(())
    }

    fn append_op_log(&mut self, entry: OpLogEntry) -> Result<(), RlaError> {
        self.conn
            .execute(
                "INSERT INTO op_log (op_id, title, plan_digest_hex, diff_preview, status, snapshot_id, created_at_utc, undone_at_utc)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
                params![
                    entry.op_id.0,
                    entry.title,
                    entry.plan_digest_hex,
                    entry.diff_preview,
                    entry.status.as_str(),
                    entry.snapshot_id,
                    entry.created_at_utc,
                    entry.undone_at_utc,
                ],
            )
            .map_err(sqlite_err)?;
        Ok(())
    }

    fn list_op_logs(&self) -> Result<Vec<OpLogEntry>, RlaError> {
        let mut stmt = self
            .conn
            .prepare(
                "SELECT op_id, title, plan_digest_hex, diff_preview, status, snapshot_id, created_at_utc, undone_at_utc
                 FROM op_log ORDER BY seq DESC",
            )
            .map_err(sqlite_err)?;
        let rows = stmt
            .query_map([], |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, String>(2)?,
                    row.get::<_, String>(3)?,
                    row.get::<_, String>(4)?,
                    row.get::<_, Option<String>>(5)?,
                    row.get::<_, String>(6)?,
                    row.get::<_, Option<String>>(7)?,
                ))
            })
            .map_err(sqlite_err)?;

        let mut out = Vec::new();
        for row in rows {
            let (op_id, title, plan_digest_hex, diff_preview, status, snapshot_id, created_at_utc, undone_at_utc) =
                row.map_err(sqlite_err)?;
            out.push(OpLogEntry {
                op_id: OpId(op_id),
                title,
                plan_digest_hex,
                diff_preview,
                status: OpStatus::parse(&status)?,
                snapshot_id,
                created_at_utc,
                undone_at_utc,
            });
        }
        Ok(out)
    }

    fn mark_op_undone(&mut self, op_id: &OpId, undone_at_utc: &str) -> Result<String, RlaError> {
        let (status_raw, snapshot_id): (String, Option<String>) = self
            .conn
            .query_row(
                "SELECT status, snapshot_id FROM op_log WHERE op_id = ?1",
                params![op_id.0],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .map_err(|_| {
                RlaError::new(
                    ErrorCode::NotFound,
                    format!("op_id {} not found", op_id.0),
                    "Run `history` to see valid operation IDs.",
                )
            })?;

        if OpStatus::parse(&status_raw)? == OpStatus::Undone {
            return Err(RlaError::new(
                ErrorCode::UndoUnavailable,
                format!("operation {} is already undone", op_id.0),
                "Only active applied operations can be undone.",
            ));
        }

        let snap_id = snapshot_id.ok_or_else(|| {
            RlaError::new(
                ErrorCode::UndoUnavailable,
                format!("operation {} has no reversible snapshot", op_id.0),
                "Cannot undo operations created without a pre-write snapshot.",
            )
        })?;

        self.conn
            .execute(
                "UPDATE op_log SET status = 'undone', undone_at_utc = ?1 WHERE op_id = ?2",
                params![undone_at_utc, op_id.0],
            )
            .map_err(sqlite_err)?;

        Ok(snap_id)
    }
}

fn sqlite_err(err: rusqlite::Error) -> RlaError {
    RlaError::new(
        ErrorCode::StorageIntegrityError,
        format!("sqlite error: {err}"),
        "Run `rla-cli doctor` to inspect database health.",
    )
}

fn schema_err(err: rusqlite::Error) -> RlaError {
    RlaError::new(
        ErrorCode::StorageSchemaMismatch,
        format!("sqlite schema probe failed: {err}"),
        "Database schema does not match RLA v1 contract.",
    )
}

fn json_err(err: serde_json::Error) -> RlaError {
    RlaError::new(
        ErrorCode::StorageIntegrityError,
        format!("json serialization error: {err}"),
        "Inspect stored JSON rows for corruption.",
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use rla_domain::CategoryId;
    use tempfile::TempDir;

    fn sample_cat(id: &str, name: &str) -> Category {
        Category {
            id: CategoryId(id.to_string()),
            name: name.to_string(),
            inclusion_rule: String::new(),
            exemplars: vec![],
        }
    }

    fn sample_paper(id: &str, title: &str, cat: &str, tags: &[&str]) -> Paper {
        Paper {
            id: PaperId(id.to_string()),
            title: title.to_string(),
            title_zh: format!("中文-{title}"),
            authors: "L. Chen".to_string(),
            venue: "Nat. Catal.".to_string(),
            year: 2026,
            doi: format!("10.1038/{id}"),
            categories: vec![CategoryId(cat.to_string())],
            tags: tags.iter().map(|s| s.to_string()).collect(),
            reading: ReadingStatus::DeepRead,
            reading_confirmed_at: Some("2026-12-14T00:00:00Z".to_string()),
            starred: false,
            pdf_path: None,
            handwritten_note: "Handwritten insight about VASPsol".to_string(),
            evidence: vec![],
        }
    }

    #[test]
    fn init_new_is_exclusive_and_open_existing_validates_schema() {
        let dir = TempDir::new().unwrap();
        let db = dir.path().join("rla.sqlite3");

        let mut storage = SqliteStorage::init_new(&db, "ws-test-1").unwrap();
        assert!(storage.integrity_check().unwrap());
        assert_eq!(
            SqliteStorage::init_new(&db, "ws-test-1")
                .err()
                .unwrap()
                .code,
            ErrorCode::TargetAlreadyExists
        );

        storage
            .save_categories_and_papers(
                vec![sample_cat("sac", "单原子催化")],
                vec![sample_paper("p01", "Ni-N4 Axial Ligand", "sac", &["CO2RR"])],
            )
            .unwrap();
        drop(storage);

        let reopened = SqliteStorage::open_existing(&db).unwrap();
        assert_eq!(reopened.list_papers().unwrap().len(), 1);
    }

    #[test]
    fn open_existing_rejects_mismatched_version_without_modifying_db() {
        let dir = TempDir::new().unwrap();
        let db = dir.path().join("rla.sqlite3");
        {
            let _s = SqliteStorage::init_new(&db, "ws-ver").unwrap();
        }
        {
            let conn = Connection::open(&db).unwrap();
            conn.execute(
                "UPDATE meta SET value = '99' WHERE key = 'schema_version'",
                [],
            )
            .unwrap();
        }
        let err = SqliteStorage::open_existing(&db).err().unwrap();
        assert_eq!(err.code, ErrorCode::StorageSchemaMismatch);
    }

    #[test]
    fn fts5_and_token_search_and_snapshot_tamper_detection() {
        let dir = TempDir::new().unwrap();
        let db = dir.path().join("rla.sqlite3");
        let mut storage = SqliteStorage::init_new(&db, "ws-fts").unwrap();

        storage
            .save_categories_and_papers(
                vec![sample_cat("sac", "单原子催化"), sample_cat("dft", "DFT 计算")],
                vec![
                    sample_paper("p01", "Ni-N4 Axial Ligand", "sac", &["CO2RR"]),
                    sample_paper("p02", "Cu(100) AIMD", "dft", &["AIMD"]),
                ],
            )
            .unwrap();

        assert_eq!(storage.search_papers("Axial").unwrap().len(), 1);
        assert_eq!(storage.search_papers("$in:dft #aimd").unwrap().len(), 1);
        assert_eq!(storage.search_papers("$status:精读").unwrap().len(), 2);

        let snap = storage.capture_snapshot("snap-1").unwrap();
        storage
            .save_categories_and_papers(vec![sample_cat("sac", "单原子催化")], vec![])
            .unwrap();
        assert_eq!(storage.list_papers().unwrap().len(), 0);

        storage.restore_snapshot(&snap.snapshot_id).unwrap();
        assert_eq!(storage.list_papers().unwrap().len(), 2);

        // Tamper snapshot payload directly in SQLite and verify restore fails closed
        storage
            .conn
            .execute(
                "UPDATE snapshots SET payload_json = '{\"categories\":[],\"papers\":[]}' WHERE snapshot_id = 'snap-1'",
                [],
            )
            .unwrap();
        let err = storage.restore_snapshot("snap-1").unwrap_err();
        assert_eq!(err.code, ErrorCode::StorageIntegrityError);
    }

    #[test]
    fn handwritten_note_fts_starred_and_pdf_path_persist() {
        let dir = TempDir::new().unwrap();
        let db = dir.path().join("rla.sqlite3");
        let mut storage = SqliteStorage::init_new(&db, "ws-meta").unwrap();
        storage
            .save_categories_and_papers(
                vec![sample_cat("sac", "单原子催化")],
                vec![sample_paper("p01", "Ni-N4", "sac", &[])],
            )
            .unwrap();

        let p = storage
            .update_handwritten_note(&PaperId("p01".to_string()), "UniqueElectrochemicalPhrase")
            .unwrap();
        assert_eq!(p.handwritten_note, "UniqueElectrochemicalPhrase");
        assert_eq!(
            storage
                .search_papers("UniqueElectrochemicalPhrase")
                .unwrap()
                .len(),
            1
        );

        let p = storage.toggle_starred(&PaperId("p01".to_string())).unwrap();
        assert!(p.starred);

        let p = storage
            .set_pdf_path(
                &PaperId("p01".to_string()),
                Some("E:\\RLA\\sample.pdf".to_string()),
            )
            .unwrap();
        assert_eq!(p.pdf_path.as_deref(), Some("E:\\RLA\\sample.pdf"));
    }
}
