//! Bundled SQLite WAL + FTS5 storage implementation with read-only schema compatibility guard.

use std::collections::HashSet;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

use chrono::Utc;
use rla_domain::{
    compute_sha256_hex, AppPreferences, Category, ChatSessionSummary, CustomMediaMeta, ErrorCode,
    OpId, Paper, PaperId, PaperMetadataPatch, PdfHighlight, ReadingActivityEntry, ReadingStatus,
    RlaError, StoredChatMessage, TranslationJob,
};
use rusqlite::{params, Connection, OpenFlags, OptionalExtension, TransactionBehavior};
use tracing::debug;

use crate::{
    apply_paper_metadata_patch, matches_query_tokens, OpLogEntry, OpStatus, StoragePort,
    WorkspaceSnapshot, EXPECTED_SCHEMA_VERSION, LEGACY_SCHEMA_VERSION_V1,
};

const REQUIRED_TABLES_V1: &[&str] = &[
    "meta",
    "categories",
    "papers",
    "papers_fts",
    "snapshots",
    "op_log",
];

const REQUIRED_TABLES: &[&str] = &[
    "meta",
    "categories",
    "papers",
    "papers_fts",
    "snapshots",
    "op_log",
    "highlights",
    "reading_activity",
    "preferences",
    "translation_jobs",
    "media_assets",
];

pub struct SqliteStorage {
    db_path: PathBuf,
    conn: Connection,
}

impl SqliteStorage {
    /// Exclusively initialize a new SQLite workbench database with WAL + FTS5 schema v2.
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
                abstract_text,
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

            CREATE TABLE highlights (
                seq      INTEGER PRIMARY KEY AUTOINCREMENT,
                id       TEXT UNIQUE NOT NULL,
                paper_id TEXT NOT NULL,
                json     TEXT NOT NULL
            );

            CREATE TABLE reading_activity (
                date_ymd TEXT PRIMARY KEY,
                json     TEXT NOT NULL
            );

            CREATE TABLE preferences (
                key  TEXT PRIMARY KEY,
                json TEXT NOT NULL
            );

            CREATE TABLE translation_jobs (
                seq      INTEGER PRIMARY KEY AUTOINCREMENT,
                id       TEXT UNIQUE NOT NULL,
                paper_id TEXT NOT NULL,
                json     TEXT NOT NULL
            );

            CREATE TABLE media_assets (
                sha256 TEXT PRIMARY KEY,
                json   TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chat_sessions (
                id             TEXT PRIMARY KEY,
                scope_key      TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL,
                json           TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chat_messages (
                seq        INTEGER PRIMARY KEY AUTOINCREMENT,
                id         TEXT UNIQUE NOT NULL,
                session_id TEXT NOT NULL,
                json       TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_chat_sessions_scope
                ON chat_sessions (scope_key, updated_at_utc DESC);
            CREATE INDEX IF NOT EXISTS idx_chat_messages_session
                ON chat_messages (session_id, seq ASC);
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

        let prefs_json = serde_json::to_string(&AppPreferences::default()).map_err(json_err)?;
        conn.execute(
            "INSERT INTO preferences (key, json) VALUES ('global', ?1)",
            params![prefs_json],
        )
        .map_err(sqlite_err)?;

        debug!(path = %db_path.display(), workspace_id, "initialized sqlite storage v2");
        Ok(Self {
            db_path: db_path.to_path_buf(),
            conn,
        })
    }

    /// Probe the workspace SQLite `schema_version` strictly read-only.
    pub fn probe_schema_version(db_path: &Path) -> Result<u32, RlaError> {
        if !db_path.exists() {
            return Err(RlaError::new(
                ErrorCode::StorageSchemaMismatch,
                format!("database file missing: {}", db_path.display()),
                "Initialize a new workspace first.",
            ));
        }
        let ro_conn = Connection::open_with_flags(db_path, OpenFlags::SQLITE_OPEN_READ_ONLY)
            .map_err(schema_err)?;
        let ver_str: String = ro_conn
            .query_row(
                "SELECT value FROM meta WHERE key = 'schema_version'",
                [],
                |row| row.get(0),
            )
            .map_err(|_| {
                RlaError::new(
                    ErrorCode::StorageSchemaMismatch,
                    "missing schema_version in meta table",
                    "Database does not expose an RLA schema_version.",
                )
            })?;
        ver_str.parse::<u32>().map_err(|_| {
            RlaError::new(
                ErrorCode::StorageSchemaMismatch,
                format!("invalid schema_version '{ver_str}'"),
                "Expected integer schema_version.",
            )
        })
    }

    /// Explicitly create a verified SHA-256 pre-migration backup and upgrade an RLA v1 SQLite database to v2.
    /// Fails closed if the database is not a healthy v1 schema or if any backup conflict occurs.
    pub fn backup_and_upgrade_v1_to_v2(db_path: &Path) -> Result<PathBuf, RlaError> {
        if !db_path.exists() {
            return Err(RlaError::new(
                ErrorCode::NotFound,
                format!("database file missing: {}", db_path.display()),
                "Select an existing workspace directory containing rla.sqlite3.",
            ));
        }

        // 1. Read-only validation that DB is a healthy schema v1 workspace
        {
            let ro_conn =
                Connection::open_with_flags(db_path, OpenFlags::SQLITE_OPEN_READ_ONLY).map_err(
                    |e| {
                        RlaError::new(
                            ErrorCode::StorageSchemaMismatch,
                            format!("unable to open database read-only: {e}"),
                            "Check file permissions.",
                        )
                    },
                )?;
            let mut stmt = ro_conn
                .prepare("SELECT name FROM sqlite_master WHERE type = 'table'")
                .map_err(schema_err)?;
            let mut present_tables = HashSet::new();
            for row in stmt.query_map([], |row| row.get::<_, String>(0)).map_err(schema_err)? {
                present_tables.insert(row.map_err(schema_err)?);
            }
            for req in REQUIRED_TABLES_V1 {
                if !present_tables.contains(*req) {
                    return Err(RlaError::new(
                        ErrorCode::StorageSchemaMismatch,
                        format!("v1 upgrade aborted: missing v1 table '{req}'"),
                        "Verify this database is a valid RLA v1 workbench store.",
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
                        "Cannot migrate unversioned SQLite file.",
                    )
                })?;
            if ver != LEGACY_SCHEMA_VERSION_V1.to_string() {
                return Err(RlaError::new(
                    ErrorCode::StorageSchemaMismatch,
                    format!("expected schema_version '1' for v1->v2 upgrade, found '{ver}'"),
                    "Only v1 databases require upgrade to v2.",
                ));
            }
            let integrity: String = ro_conn
                .query_row("PRAGMA integrity_check", [], |row| row.get(0))
                .map_err(sqlite_err)?;
            if integrity != "ok" {
                return Err(RlaError::new(
                    ErrorCode::StorageIntegrityError,
                    format!("pre-migration integrity check failed: {integrity}"),
                    "Repair or restore v1 backup before migrating.",
                ));
            }
        }

        // 2. Open read-write, checkpoint any existing WAL frames into main file so backup is self-contained
        let mut conn = Connection::open_with_flags(db_path, OpenFlags::SQLITE_OPEN_READ_WRITE)
            .map_err(sqlite_err)?;
        conn.execute_batch("PRAGMA wal_checkpoint(TRUNCATE);")
            .map_err(sqlite_err)?;

        let orig_bytes = fs::read(db_path).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed reading v1 database for backup: {e}"),
                "Ensure read permissions on workspace database.",
            )
        })?;
        let orig_sha256 = compute_sha256_hex(&orig_bytes);
        let ts = Utc::now().format("%Y%m%dT%H%M%SZ");
        let short_sha = &orig_sha256[..8];
        let parent = db_path.parent().unwrap_or_else(|| Path::new("."));
        let base_name = db_path
            .file_name()
            .and_then(|s| s.to_str())
            .unwrap_or("rla.sqlite3");
        let backup_path = parent.join(format!("{base_name}.v1-backup-{ts}-{short_sha}.bak"));
        let sha_sidecar = parent.join(format!("{base_name}.v1-backup-{ts}-{short_sha}.bak.sha256"));

        let mut bak_file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&backup_path)
            .map_err(|e| {
                RlaError::new(
                    ErrorCode::TargetAlreadyExists,
                    format!("failed creating exclusive v1 backup {}: {e}", backup_path.display()),
                    "Remove or rename conflicting backup file and retry.",
                )
            })?;
        bak_file.write_all(&orig_bytes).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed writing v1 backup bytes: {e}"),
                "Check free disk space.",
            )
        })?;
        bak_file.sync_all().map_err(sqlite_io_err)?;
        drop(bak_file);

        let mut sha_file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&sha_sidecar)
            .map_err(|e| {
                RlaError::new(
                    ErrorCode::TargetAlreadyExists,
                    format!("failed creating backup sha256 {}: {e}", sha_sidecar.display()),
                    "Retry upgrade.",
                )
            })?;
        let sha_line = format!("{orig_sha256}  {}\n", backup_path.display());
        sha_file.write_all(sha_line.as_bytes()).map_err(sqlite_io_err)?;
        sha_file.sync_all().map_err(sqlite_io_err)?;

        // 3. Atomic v1 -> v2 DDL & backfill inside IMMEDIATE transaction
        let tx = conn
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(sqlite_err)?;

        tx.execute_batch(
            "
            CREATE TABLE IF NOT EXISTS highlights (
                seq      INTEGER PRIMARY KEY AUTOINCREMENT,
                id       TEXT UNIQUE NOT NULL,
                paper_id TEXT NOT NULL,
                json     TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS reading_activity (
                date_ymd TEXT PRIMARY KEY,
                json     TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS preferences (
                key  TEXT PRIMARY KEY,
                json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS translation_jobs (
                seq      INTEGER PRIMARY KEY AUTOINCREMENT,
                id       TEXT UNIQUE NOT NULL,
                paper_id TEXT NOT NULL,
                json     TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS media_assets (
                sha256 TEXT PRIMARY KEY,
                json   TEXT NOT NULL
            );
            DROP TABLE IF EXISTS papers_fts;
            CREATE VIRTUAL TABLE papers_fts USING fts5(
                paper_id UNINDEXED,
                title,
                title_zh,
                authors,
                venue,
                doi,
                tags,
                abstract_text,
                handwritten_note
            );
            ",
        )
        .map_err(sqlite_err)?;

        // Re-read papers cleanly to backfill new `in_deep_read` sync + expanded FTS5
        let existing_papers: Vec<(String, String)> = {
            let mut stmt = tx
                .prepare("SELECT id, json FROM papers ORDER BY seq ASC")
                .map_err(sqlite_err)?;
            let rows = stmt
                .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))
                .map_err(sqlite_err)?;
            let mut collected = Vec::new();
            for r in rows {
                collected.push(r.map_err(sqlite_err)?);
            }
            collected
        };

        for (id_str, raw_json) in existing_papers {
            let mut paper: Paper = serde_json::from_str(&raw_json).map_err(json_err)?;
            if paper.reading == ReadingStatus::DeepRead {
                paper.in_deep_read = true;
            }
            let updated_json = serde_json::to_string(&paper).map_err(json_err)?;
            tx.execute(
                "UPDATE papers SET json = ?1 WHERE id = ?2",
                params![updated_json, id_str],
            )
            .map_err(sqlite_err)?;
            tx.execute(
                "INSERT INTO papers_fts (paper_id, title, title_zh, authors, venue, doi, tags, abstract_text, handwritten_note)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
                params![
                    paper.id.0,
                    paper.title,
                    paper.title_zh,
                    paper.authors,
                    paper.venue,
                    paper.doi,
                    paper.tags.join(" "),
                    paper.abstract_text,
                    paper.handwritten_note,
                ],
            )
            .map_err(sqlite_err)?;
        }

        let prefs_json = serde_json::to_string(&AppPreferences::default()).map_err(json_err)?;
        tx.execute(
            "INSERT OR IGNORE INTO preferences (key, json) VALUES ('global', ?1)",
            params![prefs_json],
        )
        .map_err(sqlite_err)?;

        tx.execute(
            "UPDATE meta SET value = ?1 WHERE key = 'schema_version'",
            params![EXPECTED_SCHEMA_VERSION.to_string()],
        )
        .map_err(sqlite_err)?;

        tx.commit().map_err(sqlite_err)?;

        let post_ok: String = conn
            .query_row("PRAGMA integrity_check", [], |row| row.get(0))
            .map_err(sqlite_err)?;
        if post_ok != "ok" {
            return Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                format!("post-migration integrity check failed: {post_ok}"),
                format!("Restore original v1 file from {}", backup_path.display()),
            ));
        }

        debug!(db = %db_path.display(), backup = %backup_path.display(), "upgraded sqlite storage v1 -> v2");
        Ok(backup_path)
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
                let hint = if ver == LEGACY_SCHEMA_VERSION_V1.to_string() {
                    "Auto-migration is disabled; run `migrate-v1-to-v2` or choose「先备份并升级至 v2」in Settings."
                } else {
                    "Auto-migration is disabled; use the matching RLA version or restore from snapshot."
                };
                return Err(RlaError::new(
                    ErrorCode::StorageSchemaMismatch,
                    format!(
                        "unsupported schema_version '{ver}' (expected '{EXPECTED_SCHEMA_VERSION}')"
                    ),
                    hint,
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

    fn has_table(&self, table_name: &str) -> Result<bool, RlaError> {
        let found: Option<String> = self
            .conn
            .query_row(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?1",
                params![table_name],
                |r| r.get(0),
            )
            .optional()
            .map_err(sqlite_err)?;
        Ok(found.is_some())
    }

    fn ensure_chat_tables(&self) -> Result<(), RlaError> {
        self.conn
            .execute_batch(
                "
                CREATE TABLE IF NOT EXISTS chat_sessions (
                    id             TEXT PRIMARY KEY,
                    scope_key      TEXT NOT NULL,
                    updated_at_utc TEXT NOT NULL,
                    json           TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chat_messages (
                    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
                    id         TEXT UNIQUE NOT NULL,
                    session_id TEXT NOT NULL,
                    json       TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_chat_sessions_scope
                    ON chat_sessions (scope_key, updated_at_utc DESC);
                CREATE INDEX IF NOT EXISTS idx_chat_messages_session
                    ON chat_messages (session_id, seq ASC);
                ",
            )
            .map_err(sqlite_err)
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
            "INSERT INTO papers_fts (paper_id, title, title_zh, authors, venue, doi, tags, abstract_text, handwritten_note)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            params![
                paper.id.0,
                paper.title,
                paper.title_zh,
                paper.authors,
                paper.venue,
                paper.doi,
                paper.tags.join(" "),
                paper.abstract_text,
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
                "INSERT INTO papers_fts (paper_id, title, title_zh, authors, venue, doi, tags, abstract_text, handwritten_note)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
                params![
                    paper.id.0,
                    paper.title,
                    paper.title_zh,
                    paper.authors,
                    paper.venue,
                    paper.doi,
                    paper.tags.join(" "),
                    paper.abstract_text,
                    paper.handwritten_note,
                ],
            )
            .map_err(sqlite_err)?;
        }
        Ok(())
    }

    fn write_highlights_tx(
        tx: &rusqlite::Transaction<'_>,
        highlights: &[PdfHighlight],
    ) -> Result<(), RlaError> {
        tx.execute("DELETE FROM highlights", [])
            .map_err(sqlite_err)?;
        for hl in highlights {
            let json = serde_json::to_string(hl).map_err(json_err)?;
            tx.execute(
                "INSERT INTO highlights (id, paper_id, json) VALUES (?1, ?2, ?3)",
                params![hl.id, hl.paper_id.0, json],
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
        paper.in_deep_read = status == ReadingStatus::DeepRead;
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

    fn update_paper_metadata(
        &mut self,
        paper_id: &PaperId,
        patch: &PaperMetadataPatch,
    ) -> Result<Paper, RlaError> {
        let mut paper = self.get_paper(paper_id)?;
        apply_paper_metadata_patch(&mut paper, patch);
        self.save_single_paper(&paper)?;
        Ok(paper)
    }

    fn toggle_starred(&mut self, paper_id: &PaperId) -> Result<Paper, RlaError> {
        let mut paper = self.get_paper(paper_id)?;
        paper.starred = !paper.starred;
        self.save_single_paper(&paper)?;
        Ok(paper)
    }

    fn toggle_in_reading(&mut self, paper_id: &PaperId) -> Result<Paper, RlaError> {
        let mut paper = self.get_paper(paper_id)?;
        paper.in_reading = !paper.in_reading;
        self.save_single_paper(&paper)?;
        Ok(paper)
    }

    fn toggle_in_deep_read(&mut self, paper_id: &PaperId) -> Result<Paper, RlaError> {
        let mut paper = self.get_paper(paper_id)?;
        paper.in_deep_read = !paper.in_deep_read;
        paper.reading = if paper.in_deep_read {
            ReadingStatus::DeepRead
        } else if paper.reading == ReadingStatus::DeepRead {
            ReadingStatus::Read
        } else {
            paper.reading
        };
        if paper.reading != ReadingStatus::Unread && paper.reading_confirmed_at.is_none() {
            paper.reading_confirmed_at = Some(Utc::now().to_rfc3339());
        }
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

    fn set_translated_pdf_path(
        &mut self,
        paper_id: &PaperId,
        translated_pdf_path: Option<String>,
    ) -> Result<Paper, RlaError> {
        let mut paper = self.get_paper(paper_id)?;
        paper.translated_pdf_path = translated_pdf_path;
        self.save_single_paper(&paper)?;
        Ok(paper)
    }

    fn capture_snapshot(&mut self, snapshot_id: &str) -> Result<WorkspaceSnapshot, RlaError> {
        let categories = self.list_categories()?;
        let papers = self.list_papers()?;
        let highlights = self.list_highlights(None)?;
        let snap = WorkspaceSnapshot::from_state(
            snapshot_id,
            Utc::now().to_rfc3339(),
            &categories,
            &papers,
            &highlights,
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
        Self::write_highlights_tx(&tx, &decoded.highlights)?;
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

    fn list_highlights(&self, paper_id: Option<&PaperId>) -> Result<Vec<PdfHighlight>, RlaError> {
        let mut out = Vec::new();
        if let Some(pid) = paper_id {
            let mut stmt = self
                .conn
                .prepare("SELECT json FROM highlights WHERE paper_id = ?1 ORDER BY seq ASC")
                .map_err(sqlite_err)?;
            let rows = stmt
                .query_map(params![pid.0], |r| r.get::<_, String>(0))
                .map_err(sqlite_err)?;
            for row in rows {
                let raw = row.map_err(sqlite_err)?;
                out.push(serde_json::from_str(&raw).map_err(json_err)?);
            }
        } else {
            let mut stmt = self
                .conn
                .prepare("SELECT json FROM highlights ORDER BY seq ASC")
                .map_err(sqlite_err)?;
            let rows = stmt
                .query_map([], |r| r.get::<_, String>(0))
                .map_err(sqlite_err)?;
            for row in rows {
                let raw = row.map_err(sqlite_err)?;
                out.push(serde_json::from_str(&raw).map_err(json_err)?);
            }
        }
        Ok(out)
    }

    fn upsert_highlight(&mut self, highlight: PdfHighlight) -> Result<PdfHighlight, RlaError> {
        let json = serde_json::to_string(&highlight).map_err(json_err)?;
        self.conn
            .execute(
                "INSERT INTO highlights (id, paper_id, json) VALUES (?1, ?2, ?3)
                 ON CONFLICT(id) DO UPDATE SET paper_id = excluded.paper_id, json = excluded.json",
                params![highlight.id, highlight.paper_id.0, json],
            )
            .map_err(sqlite_err)?;
        Ok(highlight)
    }

    fn delete_highlight(&mut self, highlight_id: &str) -> Result<(), RlaError> {
        let affected = self
            .conn
            .execute("DELETE FROM highlights WHERE id = ?1", params![highlight_id])
            .map_err(sqlite_err)?;
        if affected == 0 {
            return Err(RlaError::new(
                ErrorCode::NotFound,
                format!("highlight '{highlight_id}' not found"),
                "Refresh highlights before deleting.",
            ));
        }
        Ok(())
    }

    fn record_reading_activity(
        &mut self,
        date_ymd: &str,
        add_minutes: u32,
        paper_id: Option<&PaperId>,
        add_annotations: u32,
    ) -> Result<ReadingActivityEntry, RlaError> {
        let existing_raw: Option<String> = self
            .conn
            .query_row(
                "SELECT json FROM reading_activity WHERE date_ymd = ?1",
                params![date_ymd],
                |r| r.get(0),
            )
            .optional()
            .map_err(sqlite_err)?;

        let mut entry = if let Some(raw) = existing_raw {
            serde_json::from_str::<ReadingActivityEntry>(&raw).map_err(json_err)?
        } else {
            ReadingActivityEntry {
                date_ymd: date_ymd.to_string(),
                minutes: 0,
                paper_ids: Vec::new(),
                annotations: 0,
            }
        };

        entry.minutes = entry.minutes.saturating_add(add_minutes);
        entry.annotations = entry.annotations.saturating_add(add_annotations);
        if let Some(pid) = paper_id {
            if !entry.paper_ids.contains(pid) {
                entry.paper_ids.push(pid.clone());
            }
        }

        let json = serde_json::to_string(&entry).map_err(json_err)?;
        self.conn
            .execute(
                "INSERT INTO reading_activity (date_ymd, json) VALUES (?1, ?2)
                 ON CONFLICT(date_ymd) DO UPDATE SET json = excluded.json",
                params![date_ymd, json],
            )
            .map_err(sqlite_err)?;
        Ok(entry)
    }

    fn list_reading_activity(&self) -> Result<Vec<ReadingActivityEntry>, RlaError> {
        let mut stmt = self
            .conn
            .prepare("SELECT json FROM reading_activity ORDER BY date_ymd ASC")
            .map_err(sqlite_err)?;
        let rows = stmt
            .query_map([], |r| r.get::<_, String>(0))
            .map_err(sqlite_err)?;
        let mut out = Vec::new();
        for row in rows {
            let raw = row.map_err(sqlite_err)?;
            out.push(serde_json::from_str(&raw).map_err(json_err)?);
        }
        Ok(out)
    }

    fn get_preferences(&self) -> Result<AppPreferences, RlaError> {
        let raw: Option<String> = self
            .conn
            .query_row(
                "SELECT json FROM preferences WHERE key = 'global'",
                [],
                |r| r.get(0),
            )
            .optional()
            .map_err(sqlite_err)?;
        match raw {
            Some(s) => {
                let mut prefs: AppPreferences = serde_json::from_str(&s).map_err(json_err)?;
                prefs.sanitize();
                Ok(prefs)
            }
            None => Ok(AppPreferences::default()),
        }
    }

    fn save_preferences(&mut self, prefs: &AppPreferences) -> Result<AppPreferences, RlaError> {
        let mut clean = prefs.clone();
        clean.sanitize();
        let json = serde_json::to_string(&clean).map_err(json_err)?;
        self.conn
            .execute(
                "INSERT INTO preferences (key, json) VALUES ('global', ?1)
                 ON CONFLICT(key) DO UPDATE SET json = excluded.json",
                params![json],
            )
            .map_err(sqlite_err)?;
        Ok(clean)
    }

    fn list_translation_jobs(&self) -> Result<Vec<TranslationJob>, RlaError> {
        let mut stmt = self
            .conn
            .prepare("SELECT json FROM translation_jobs ORDER BY seq DESC")
            .map_err(sqlite_err)?;
        let rows = stmt
            .query_map([], |r| r.get::<_, String>(0))
            .map_err(sqlite_err)?;
        let mut out = Vec::new();
        for row in rows {
            let raw = row.map_err(sqlite_err)?;
            out.push(serde_json::from_str(&raw).map_err(json_err)?);
        }
        Ok(out)
    }

    fn upsert_translation_job(&mut self, job: TranslationJob) -> Result<TranslationJob, RlaError> {
        let json = serde_json::to_string(&job).map_err(json_err)?;
        self.conn
            .execute(
                "INSERT INTO translation_jobs (id, paper_id, json) VALUES (?1, ?2, ?3)
                 ON CONFLICT(id) DO UPDATE SET paper_id = excluded.paper_id, json = excluded.json",
                params![job.id, job.paper_id.0, json],
            )
            .map_err(sqlite_err)?;
        Ok(job)
    }

    fn upsert_media_asset(&mut self, meta: &CustomMediaMeta) -> Result<(), RlaError> {
        let json = serde_json::to_string(meta).map_err(json_err)?;
        self.conn
            .execute(
                "INSERT INTO media_assets (sha256, json) VALUES (?1, ?2)
                 ON CONFLICT(sha256) DO UPDATE SET json = excluded.json",
                params![meta.media_hash, json],
            )
            .map_err(sqlite_err)?;
        Ok(())
    }

    fn get_media_asset(&self, sha256: &str) -> Result<Option<CustomMediaMeta>, RlaError> {
        let raw: Option<String> = self
            .conn
            .query_row(
                "SELECT json FROM media_assets WHERE sha256 = ?1",
                params![sha256],
                |r| r.get(0),
            )
            .optional()
            .map_err(sqlite_err)?;
        match raw {
            Some(s) => Ok(Some(serde_json::from_str(&s).map_err(json_err)?)),
            None => Ok(None),
        }
    }

    fn list_chat_sessions(
        &self,
        scope_key: Option<&str>,
    ) -> Result<Vec<ChatSessionSummary>, RlaError> {
        if !self.has_table("chat_sessions")? {
            return Ok(Vec::new());
        }
        let mut out = Vec::new();
        if let Some(scope) = scope_key {
            let mut stmt = self
                .conn
                .prepare(
                    "SELECT json FROM chat_sessions WHERE scope_key = ?1 ORDER BY updated_at_utc DESC",
                )
                .map_err(sqlite_err)?;
            let rows = stmt
                .query_map(params![scope], |r| r.get::<_, String>(0))
                .map_err(sqlite_err)?;
            for row in rows {
                let raw = row.map_err(sqlite_err)?;
                out.push(serde_json::from_str(&raw).map_err(json_err)?);
            }
        } else {
            let mut stmt = self
                .conn
                .prepare("SELECT json FROM chat_sessions ORDER BY updated_at_utc DESC")
                .map_err(sqlite_err)?;
            let rows = stmt
                .query_map([], |r| r.get::<_, String>(0))
                .map_err(sqlite_err)?;
            for row in rows {
                let raw = row.map_err(sqlite_err)?;
                out.push(serde_json::from_str(&raw).map_err(json_err)?);
            }
        }
        Ok(out)
    }

    fn list_chat_messages(&self, session_id: &str) -> Result<Vec<StoredChatMessage>, RlaError> {
        if !self.has_table("chat_messages")? {
            return Ok(Vec::new());
        }
        let mut stmt = self
            .conn
            .prepare("SELECT json FROM chat_messages WHERE session_id = ?1 ORDER BY seq ASC")
            .map_err(sqlite_err)?;
        let rows = stmt
            .query_map(params![session_id], |r| r.get::<_, String>(0))
            .map_err(sqlite_err)?;
        let mut out = Vec::new();
        for row in rows {
            let raw = row.map_err(sqlite_err)?;
            out.push(serde_json::from_str(&raw).map_err(json_err)?);
        }
        Ok(out)
    }

    fn upsert_chat_session(&mut self, session: &ChatSessionSummary) -> Result<(), RlaError> {
        self.ensure_chat_tables()?;
        let json = serde_json::to_string(session).map_err(json_err)?;
        self.conn
            .execute(
                "INSERT INTO chat_sessions (id, scope_key, updated_at_utc, json)
                 VALUES (?1, ?2, ?3, ?4)
                 ON CONFLICT(id) DO UPDATE SET
                   scope_key = excluded.scope_key,
                   updated_at_utc = excluded.updated_at_utc,
                   json = excluded.json",
                params![session.id, session.scope_key, session.updated_at_utc, json],
            )
            .map_err(sqlite_err)?;
        Ok(())
    }

    fn replace_chat_messages(
        &mut self,
        session_id: &str,
        messages: &[StoredChatMessage],
    ) -> Result<(), RlaError> {
        self.ensure_chat_tables()?;
        let tx = self
            .conn
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(sqlite_err)?;
        tx.execute(
            "DELETE FROM chat_messages WHERE session_id = ?1",
            params![session_id],
        )
        .map_err(sqlite_err)?;
        for msg in messages {
            let mut item = msg.clone();
            item.session_id = session_id.to_string();
            let json = serde_json::to_string(&item).map_err(json_err)?;
            tx.execute(
                "INSERT INTO chat_messages (id, session_id, json) VALUES (?1, ?2, ?3)",
                params![item.id, session_id, json],
            )
            .map_err(sqlite_err)?;
        }
        let existing_sess: Option<String> = tx
            .query_row(
                "SELECT json FROM chat_sessions WHERE id = ?1",
                params![session_id],
                |r| r.get(0),
            )
            .optional()
            .map_err(sqlite_err)?;
        if let Some(raw) = existing_sess {
            if let Ok(mut summary) = serde_json::from_str::<ChatSessionSummary>(&raw) {
                summary.message_count = messages.len();
                let updated = serde_json::to_string(&summary).map_err(json_err)?;
                tx.execute(
                    "UPDATE chat_sessions SET json = ?1 WHERE id = ?2",
                    params![updated, session_id],
                )
                .map_err(sqlite_err)?;
            }
        }
        tx.commit().map_err(sqlite_err)?;
        Ok(())
    }

    fn delete_chat_session(&mut self, session_id: &str) -> Result<(), RlaError> {
        if !self.has_table("chat_sessions")? && !self.has_table("chat_messages")? {
            return Ok(());
        }
        let tx = self
            .conn
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(sqlite_err)?;
        if let Ok(true) = tx
            .query_row(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chat_messages'",
                [],
                |_| Ok(true),
            )
            .optional()
            .map(|o| o.unwrap_or(false))
        {
            tx.execute(
                "DELETE FROM chat_messages WHERE session_id = ?1",
                params![session_id],
            )
            .map_err(sqlite_err)?;
        }
        if let Ok(true) = tx
            .query_row(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chat_sessions'",
                [],
                |_| Ok(true),
            )
            .optional()
            .map(|o| o.unwrap_or(false))
        {
            tx.execute("DELETE FROM chat_sessions WHERE id = ?1", params![session_id])
                .map_err(sqlite_err)?;
        }
        tx.commit().map_err(sqlite_err)?;
        Ok(())
    }
}

fn sqlite_io_err(err: std::io::Error) -> RlaError {
    RlaError::new(
        ErrorCode::IoError,
        format!("sqlite backup I/O error: {err}"),
        "Check disk space and file permissions.",
    )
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
        "Database schema does not match RLA v2 contract.",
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
    use rla_domain::{CategoryId, HighlightColor, HighlightSide, NormRect};
    use tempfile::TempDir;

    fn sample_cat(id: &str, name: &str) -> Category {
        Category {
            id: CategoryId(id.to_string()),
            name: name.to_string(),
            parent_id: None,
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
            url: String::new(),
            categories: vec![CategoryId(cat.to_string())],
            tags: tags.iter().map(|s| s.to_string()).collect(),
            reading: ReadingStatus::DeepRead,
            reading_confirmed_at: Some("2026-12-14T00:00:00Z".to_string()),
            starred: false,
            in_reading: false,
            in_deep_read: true,
            pdf_path: None,
            translated_pdf_path: None,
            abstract_text: String::new(),
            keywords: Vec::new(),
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

    #[test]
    fn schema_v2_refuses_silent_v1_upgrade_and_supports_explicit_backed_up_migration() {
        let dir = TempDir::new().unwrap();
        let db = dir.path().join("rla.sqlite3");

        // Construct an authentic legacy v1 SQLite database (6 tables, schema_version = '1')
        {
            let conn = Connection::open(&db).unwrap();
            conn.execute_batch(
                "
                PRAGMA journal_mode = WAL;
                CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE categories (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, json TEXT NOT NULL);
                CREATE TABLE papers (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, json TEXT NOT NULL);
                CREATE VIRTUAL TABLE papers_fts USING fts5(paper_id UNINDEXED, title, title_zh, authors, venue, doi, tags, handwritten_note);
                CREATE TABLE snapshots (snapshot_id TEXT PRIMARY KEY, created_at_utc TEXT NOT NULL, payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL);
                CREATE TABLE op_log (seq INTEGER PRIMARY KEY AUTOINCREMENT, op_id TEXT UNIQUE NOT NULL, title TEXT NOT NULL, plan_digest_hex TEXT NOT NULL, diff_preview TEXT NOT NULL, status TEXT NOT NULL, snapshot_id TEXT, created_at_utc TEXT NOT NULL, undone_at_utc TEXT);
                INSERT INTO meta (key, value) VALUES ('schema_version', '1'), ('workspace_id', 'legacy-ws');
                INSERT INTO categories (id, json) VALUES ('sac', '{\"id\":\"sac\",\"name\":\"单原子催化\",\"inclusion_rule\":\"\",\"exemplars\":[]}');
                INSERT INTO papers (id, json) VALUES ('p01', '{\"id\":\"p01\",\"title\":\"Legacy Ni-N4\",\"title_zh\":\"旧版论文\",\"authors\":\"L. Chen\",\"venue\":\"Nat. Catal.\",\"year\":2026,\"doi\":\"10.1038/p01\",\"categories\":[\"sac\"],\"tags\":[\"Ni-N4\"],\"reading\":\"DeepRead\",\"reading_confirmed_at\":\"2026-12-12\",\"starred\":false,\"pdf_path\":null,\"handwritten_note\":\"Legacy insight\",\"evidence\":[]}');
                ",
            )
            .unwrap();
        }

        assert_eq!(SqliteStorage::probe_schema_version(&db).unwrap(), 1);
        let open_err = SqliteStorage::open_existing(&db).err().unwrap();
        assert_eq!(open_err.code, ErrorCode::StorageSchemaMismatch);

        // Perform explicit backed-up upgrade
        let backup_path = SqliteStorage::backup_and_upgrade_v1_to_v2(&db).unwrap();
        assert!(backup_path.exists());
        assert!(PathBuf::from(format!("{}.sha256", backup_path.display())).exists());
        assert_eq!(SqliteStorage::probe_schema_version(&db).unwrap(), 2);

        let reopened = SqliteStorage::open_existing(&db).unwrap();
        let papers = reopened.list_papers().unwrap();
        assert_eq!(papers.len(), 1);
        assert!(papers[0].in_deep_read);
        assert_eq!(reopened.search_papers("Legacy").unwrap().len(), 1);
    }

    #[test]
    fn highlights_activity_and_preferences_persist_and_snapshot_restores_highlights() {
        let dir = TempDir::new().unwrap();
        let db = dir.path().join("rla.sqlite3");
        let mut storage = SqliteStorage::init_new(&db, "ws-v2").unwrap();
        storage
            .save_categories_and_papers(
                vec![sample_cat("sac", "单原子催化")],
                vec![sample_paper("p01", "Ni-N4", "sac", &[])],
            )
            .unwrap();

        let hl = PdfHighlight {
            id: "hl-1".to_string(),
            paper_id: PaperId("p01".to_string()),
            side: HighlightSide::Original,
            page: 1,
            color: HighlightColor::Terracotta,
            rects_norm: vec![NormRect {
                x: 0.12,
                y: 0.24,
                w: 0.35,
                h: 0.04,
            }],
            quote: "Axial ligand lowers *COOH barrier".to_string(),
            comment: "关键结论".to_string(),
            created_at_utc: "2026-12-17T10:00:00Z".to_string(),
        };
        storage.upsert_highlight(hl).unwrap();
        assert_eq!(storage.list_highlights(Some(&PaperId("p01".to_string()))).unwrap().len(), 1);

        let snap = storage.capture_snapshot("snap-hl").unwrap();
        storage.delete_highlight("hl-1").unwrap();
        assert_eq!(storage.list_highlights(None).unwrap().len(), 0);
        storage.restore_snapshot(&snap.snapshot_id).unwrap();
        assert_eq!(storage.list_highlights(None).unwrap().len(), 1);

        let act = storage
            .record_reading_activity("2026-12-17", 18, Some(&PaperId("p01".to_string())), 1)
            .unwrap();
        assert_eq!(act.minutes, 18);
        assert_eq!(act.annotations, 1);

        let mut prefs = storage.get_preferences().unwrap();
        prefs.visual_theme = "grad-blue-leak".to_string();
        prefs.onboarding_done = true;
        storage.save_preferences(&prefs).unwrap();
        let reloaded = SqliteStorage::open_existing(&db).unwrap();
        let loaded_prefs = reloaded.get_preferences().unwrap();
        assert_eq!(loaded_prefs.visual_theme, "grad-blue-leak");
        assert!(loaded_prefs.onboarding_done);
    }

    #[test]
    fn chat_sessions_persist_isolate_by_scope_and_lazy_create_on_existing_v2_db() {
        let dir = TempDir::new().unwrap();
        let db = dir.path().join("rla.sqlite3");
        let storage = SqliteStorage::init_new(&db, "ws-chat").unwrap();
        // Simulate an older schema v2 database created before chat tables existed.
        storage
            .conn
            .execute_batch("DROP TABLE IF EXISTS chat_messages; DROP TABLE IF EXISTS chat_sessions;")
            .unwrap();
        drop(storage);

        let mut reopened = SqliteStorage::open_existing(&db).unwrap();
        assert_eq!(reopened.list_chat_sessions(None).unwrap().len(), 0);
        assert_eq!(reopened.list_chat_messages("s1").unwrap().len(), 0);

        let s1 = ChatSessionSummary {
            id: "s1".to_string(),
            scope_key: "paper:p01".to_string(),
            title: "关于催化机理".to_string(),
            model_id: "gpt-4.1-mini".to_string(),
            created_at_utc: "2026-12-29T05:00:00Z".to_string(),
            updated_at_utc: "2026-12-29T05:01:00Z".to_string(),
            message_count: 0,
        };
        let s2 = ChatSessionSummary {
            id: "s2".to_string(),
            scope_key: "workspace".to_string(),
            title: "跨文献对比".to_string(),
            model_id: "claude-sonnet-4-5".to_string(),
            created_at_utc: "2026-12-29T05:02:00Z".to_string(),
            updated_at_utc: "2026-12-29T05:03:00Z".to_string(),
            message_count: 0,
        };
        reopened.upsert_chat_session(&s1).unwrap();
        reopened.upsert_chat_session(&s2).unwrap();
        reopened
            .replace_chat_messages(
                "s1",
                &[
                    StoredChatMessage {
                        id: "m1".to_string(),
                        session_id: "s1".to_string(),
                        role: "user".to_string(),
                        content: "总结第一页".to_string(),
                        thought_summary: String::new(),
                        cited_papers: vec![],
                        proposal_json: None,
                        applied_op_id: None,
                        iui_mode: false,
                        elapsed_secs: 0,
                        has_image: false,
                        created_at_utc: "2026-12-29T05:00:00Z".to_string(),
                    },
                    StoredChatMessage {
                        id: "m2".to_string(),
                        session_id: "s1".to_string(),
                        role: "assistant".to_string(),
                        content: "[P1] 阐述了反应路径".to_string(),
                        thought_summary: "先定位摘要".to_string(),
                        cited_papers: vec!["p01".to_string()],
                        proposal_json: None,
                        applied_op_id: None,
                        iui_mode: false,
                        elapsed_secs: 3,
                        has_image: false,
                        created_at_utc: "2026-12-29T05:01:00Z".to_string(),
                    },
                ],
            )
            .unwrap();

        assert_eq!(reopened.list_chat_sessions(Some("paper:p01")).unwrap().len(), 1);
        assert_eq!(
            reopened.list_chat_sessions(Some("paper:p01")).unwrap()[0].message_count,
            2
        );
        assert_eq!(reopened.list_chat_sessions(Some("workspace")).unwrap().len(), 1);
        assert_eq!(reopened.list_chat_messages("s1").unwrap().len(), 2);

        reopened.delete_chat_session("s1").unwrap();
        assert_eq!(reopened.list_chat_sessions(Some("paper:p01")).unwrap().len(), 0);
        assert_eq!(reopened.list_chat_messages("s1").unwrap().len(), 0);
        assert_eq!(reopened.list_chat_sessions(None).unwrap().len(), 1);
    }
}
