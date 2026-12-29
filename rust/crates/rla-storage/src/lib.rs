//! Storage abstraction, bundled SQLite WAL + FTS5 persistence, snapshot integrity, and op_log.

pub mod sqlite;

use rla_domain::{
    compute_sha256_hex, AppPreferences, Category, ChatSessionSummary, CustomMediaMeta, ErrorCode,
    OpId, Paper, PaperId, PaperMetadataPatch, PdfHighlight, ReadingActivityEntry, ReadingStatus,
    RlaError, StoredChatMessage, TranslationJob,
};
use serde::{Deserialize, Serialize};
pub use sqlite::SqliteStorage;

pub const EXPECTED_SCHEMA_VERSION: u32 = 2;
pub const LEGACY_SCHEMA_VERSION_V1: u32 = 1;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct WorkspaceSnapshot {
    pub snapshot_id: String,
    pub created_at_utc: String,
    pub payload_json: String,
    pub payload_sha256: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SnapshotPayload {
    pub categories: Vec<Category>,
    pub papers: Vec<Paper>,
    #[serde(default)]
    pub highlights: Vec<PdfHighlight>,
}

impl WorkspaceSnapshot {
    pub fn from_state(
        snapshot_id: impl Into<String>,
        created_at_utc: impl Into<String>,
        categories: &[Category],
        papers: &[Paper],
        highlights: &[PdfHighlight],
    ) -> Result<Self, RlaError> {
        let payload = SnapshotPayload {
            categories: categories.to_vec(),
            papers: papers.to_vec(),
            highlights: highlights.to_vec(),
        };
        let payload_json = serde_json::to_string(&payload).map_err(|e| {
            RlaError::new(
                ErrorCode::StorageIntegrityError,
                format!("failed to serialize snapshot: {e}"),
                "Verify domain values are valid UTF-8 and JSON-serializable.",
            )
        })?;
        let payload_sha256 = compute_sha256_hex(payload_json.as_bytes());
        Ok(Self {
            snapshot_id: snapshot_id.into(),
            created_at_utc: created_at_utc.into(),
            payload_json,
            payload_sha256,
        })
    }

    pub fn verify_and_decode(&self) -> Result<SnapshotPayload, RlaError> {
        let actual_sha = compute_sha256_hex(self.payload_json.as_bytes());
        if actual_sha != self.payload_sha256 {
            return Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                format!(
                    "snapshot {} integrity mismatch: expected {}, got {}",
                    self.snapshot_id, self.payload_sha256, actual_sha
                ),
                "Snapshot data appears corrupted; do not restore automatically.",
            ));
        }
        serde_json::from_str::<SnapshotPayload>(&self.payload_json).map_err(|e| {
            RlaError::new(
                ErrorCode::StorageIntegrityError,
                format!("snapshot {} decode error: {e}", self.snapshot_id),
                "Inspect snapshot JSON structure.",
            )
        })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum OpStatus {
    Applied,
    Undone,
}

impl OpStatus {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Applied => "applied",
            Self::Undone => "undone",
        }
    }

    pub fn parse(s: &str) -> Result<Self, RlaError> {
        match s {
            "applied" => Ok(Self::Applied),
            "undone" => Ok(Self::Undone),
            other => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                format!("unknown op_log status '{other}'"),
                "Check op_log integrity.",
            )),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct OpLogEntry {
    pub op_id: OpId,
    pub title: String,
    pub plan_digest_hex: String,
    pub diff_preview: String,
    pub status: OpStatus,
    pub snapshot_id: Option<String>,
    pub created_at_utc: String,
    pub undone_at_utc: Option<String>,
}

pub trait StoragePort {
    fn backend_name(&self) -> &'static str;
    fn schema_version(&self) -> u32;
    fn integrity_check(&self) -> Result<bool, RlaError>;
    fn list_categories(&self) -> Result<Vec<Category>, RlaError>;
    fn list_papers(&self) -> Result<Vec<Paper>, RlaError>;
    fn get_paper(&self, id: &PaperId) -> Result<Paper, RlaError>;
    fn search_papers(&self, query: &str) -> Result<Vec<Paper>, RlaError>;
    fn set_reading_status(
        &mut self,
        paper_id: &PaperId,
        status: ReadingStatus,
        confirmed_at: Option<String>,
    ) -> Result<Paper, RlaError>;
    fn update_handwritten_note(
        &mut self,
        paper_id: &PaperId,
        note: &str,
    ) -> Result<Paper, RlaError>;
    fn update_paper_metadata(
        &mut self,
        paper_id: &PaperId,
        patch: &PaperMetadataPatch,
    ) -> Result<Paper, RlaError>;
    fn toggle_starred(&mut self, paper_id: &PaperId) -> Result<Paper, RlaError>;
    fn toggle_in_reading(&mut self, paper_id: &PaperId) -> Result<Paper, RlaError>;
    fn toggle_in_deep_read(&mut self, paper_id: &PaperId) -> Result<Paper, RlaError>;
    fn set_pdf_path(
        &mut self,
        paper_id: &PaperId,
        pdf_path: Option<String>,
    ) -> Result<Paper, RlaError>;
    fn set_translated_pdf_path(
        &mut self,
        paper_id: &PaperId,
        translated_pdf_path: Option<String>,
    ) -> Result<Paper, RlaError>;
    fn capture_snapshot(&mut self, snapshot_id: &str) -> Result<WorkspaceSnapshot, RlaError>;
    fn restore_snapshot(&mut self, snapshot_id: &str) -> Result<(), RlaError>;
    fn save_categories_and_papers(
        &mut self,
        categories: Vec<Category>,
        papers: Vec<Paper>,
    ) -> Result<(), RlaError>;
    fn append_op_log(&mut self, entry: OpLogEntry) -> Result<(), RlaError>;
    fn list_op_logs(&self) -> Result<Vec<OpLogEntry>, RlaError>;
    fn mark_op_undone(&mut self, op_id: &OpId, undone_at_utc: &str) -> Result<String, RlaError>;
    fn list_highlights(&self, paper_id: Option<&PaperId>) -> Result<Vec<PdfHighlight>, RlaError>;
    fn upsert_highlight(&mut self, highlight: PdfHighlight) -> Result<PdfHighlight, RlaError>;
    fn delete_highlight(&mut self, highlight_id: &str) -> Result<(), RlaError>;
    fn record_reading_activity(
        &mut self,
        date_ymd: &str,
        add_minutes: u32,
        paper_id: Option<&PaperId>,
        add_annotations: u32,
    ) -> Result<ReadingActivityEntry, RlaError>;
    fn list_reading_activity(&self) -> Result<Vec<ReadingActivityEntry>, RlaError>;
    fn get_preferences(&self) -> Result<AppPreferences, RlaError>;
    fn save_preferences(&mut self, prefs: &AppPreferences) -> Result<AppPreferences, RlaError>;
    fn list_translation_jobs(&self) -> Result<Vec<TranslationJob>, RlaError>;
    fn upsert_translation_job(&mut self, job: TranslationJob) -> Result<TranslationJob, RlaError>;
    fn upsert_media_asset(&mut self, meta: &CustomMediaMeta) -> Result<(), RlaError>;
    fn get_media_asset(&self, sha256: &str) -> Result<Option<CustomMediaMeta>, RlaError>;
    fn list_chat_sessions(&self, scope_key: Option<&str>) -> Result<Vec<ChatSessionSummary>, RlaError>;
    fn list_chat_messages(&self, session_id: &str) -> Result<Vec<StoredChatMessage>, RlaError>;
    fn upsert_chat_session(&mut self, session: &ChatSessionSummary) -> Result<(), RlaError>;
    fn replace_chat_messages(
        &mut self,
        session_id: &str,
        messages: &[StoredChatMessage],
    ) -> Result<(), RlaError>;
    fn delete_chat_session(&mut self, session_id: &str) -> Result<(), RlaError>;
}

/// Apply non-empty bibliographic fields from `patch` without touching private notes,
/// categories, reading state, highlights, evidence, or PDF attachment paths.
pub(crate) fn apply_paper_metadata_patch(paper: &mut Paper, patch: &PaperMetadataPatch) {
    if let Some(ref title) = patch.title {
        let clean = title.trim();
        if !clean.is_empty() {
            paper.title = clean.to_string();
        }
    }
    if let Some(ref title_zh) = patch.title_zh {
        let clean = title_zh.trim();
        if !clean.is_empty() {
            paper.title_zh = clean.to_string();
        }
    }
    if let Some(ref authors) = patch.authors {
        let clean = authors.trim();
        if !clean.is_empty() {
            paper.authors = clean.to_string();
        }
    }
    if let Some(ref venue) = patch.venue {
        let clean = venue.trim();
        if !clean.is_empty() {
            paper.venue = clean.to_string();
        }
    }
    if let Some(yr) = patch.year {
        if (1900..=2100).contains(&yr) {
            paper.year = yr;
        }
    }
    if let Some(ref doi) = patch.doi {
        let clean = doi.trim();
        if !clean.is_empty() {
            paper.doi = clean.to_string();
        }
    }
    if let Some(ref url) = patch.url {
        let clean = url.trim();
        if !clean.is_empty() {
            paper.url = clean.to_string();
        }
    }
    if let Some(ref abs) = patch.abstract_text {
        let clean = abs.trim();
        if !clean.is_empty() {
            paper.abstract_text = clean.to_string();
        }
    }
    if let Some(ref kws) = patch.keywords {
        let mut deduped: Vec<String> = Vec::new();
        for kw in kws {
            let clean = kw.trim();
            if clean.is_empty() {
                continue;
            }
            if !deduped.iter().any(|e| e.eq_ignore_ascii_case(clean)) {
                deduped.push(clean.to_string());
                if deduped.len() >= 16 {
                    break;
                }
            }
        }
        if !deduped.is_empty() {
            paper.keywords = deduped;
        }
    }
}

/// Deterministic token filter shared across in-memory and FTS5 SQLite backends.
pub(crate) fn matches_query_tokens(
    paper: &Paper,
    categories: &[Category],
    tokens: &[&str],
) -> bool {
    for tok in tokens {
        let low = tok.to_lowercase();
        if let Some(val) = low.strip_prefix("$in:") {
            let cat_hit = paper.categories.iter().any(|cid| {
                let name_hit = categories
                    .iter()
                    .find(|c| &c.id == cid)
                    .map(|c| c.name.to_lowercase().contains(val))
                    .unwrap_or(false);
                cid.0.to_lowercase().contains(val) || name_hit
            });
            if !cat_hit {
                return false;
            }
        } else if let Some(val) = low.strip_prefix("$status:") {
            let status_code = match paper.reading {
                ReadingStatus::Unread => "unread",
                ReadingStatus::Read => "read",
                ReadingStatus::DeepRead => "deep",
            };
            if !paper.reading.label_zh().contains(val) && !status_code.contains(val) {
                return false;
            }
        } else if let Some(tag_q) = low.strip_prefix('#') {
            if !paper.tags.iter().any(|t| t.to_lowercase().contains(tag_q)) {
                return false;
            }
        } else {
            let blob = format!(
                "{} {} {} {} {} {} {} {} {}",
                paper.title,
                paper.title_zh,
                paper.authors,
                paper.venue,
                paper.doi,
                paper.tags.join(" "),
                paper.keywords.join(" "),
                paper.abstract_text,
                paper.handwritten_note
            )
            .to_lowercase();
            if !blob.contains(&low) {
                return false;
            }
        }
    }
    true
}

/// Deterministic in-memory storage used for fast unit tests.
#[derive(Debug, Default, Clone)]
pub struct InMemoryStorage {
    pub categories: Vec<Category>,
    pub papers: Vec<Paper>,
    pub highlights: Vec<PdfHighlight>,
    pub reading_activity: Vec<ReadingActivityEntry>,
    pub preferences: AppPreferences,
    pub translation_jobs: Vec<TranslationJob>,
    pub media_assets: Vec<CustomMediaMeta>,
    pub snapshots: Vec<WorkspaceSnapshot>,
    pub logs: Vec<OpLogEntry>,
    pub chat_sessions: Vec<ChatSessionSummary>,
    pub chat_messages: Vec<StoredChatMessage>,
}

impl StoragePort for InMemoryStorage {
    fn backend_name(&self) -> &'static str {
        "in-memory"
    }

    fn schema_version(&self) -> u32 {
        EXPECTED_SCHEMA_VERSION
    }

    fn integrity_check(&self) -> Result<bool, RlaError> {
        Ok(true)
    }

    fn list_categories(&self) -> Result<Vec<Category>, RlaError> {
        Ok(self.categories.clone())
    }

    fn list_papers(&self) -> Result<Vec<Paper>, RlaError> {
        Ok(self.papers.clone())
    }

    fn get_paper(&self, id: &PaperId) -> Result<Paper, RlaError> {
        self.papers
            .iter()
            .find(|p| &p.id == id)
            .cloned()
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::NotFound,
                    format!("paper {} not found", id.0),
                    "Verify the paper identifier before retrying.",
                )
            })
    }

    fn search_papers(&self, query: &str) -> Result<Vec<Paper>, RlaError> {
        let tokens: Vec<&str> = query.split_whitespace().collect();
        if tokens.is_empty() {
            return Ok(self.papers.clone());
        }
        Ok(self
            .papers
            .iter()
            .filter(|p| matches_query_tokens(p, &self.categories, &tokens))
            .cloned()
            .collect())
    }

    fn set_reading_status(
        &mut self,
        paper_id: &PaperId,
        status: ReadingStatus,
        confirmed_at: Option<String>,
    ) -> Result<Paper, RlaError> {
        let paper = self
            .papers
            .iter_mut()
            .find(|p| &p.id == paper_id)
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::NotFound,
                    format!("paper {} not found", paper_id.0),
                    "Verify the paper identifier before setting status.",
                )
            })?;
        paper.reading = status;
        paper.reading_confirmed_at = confirmed_at;
        paper.in_deep_read = status == ReadingStatus::DeepRead;
        Ok(paper.clone())
    }

    fn update_handwritten_note(
        &mut self,
        paper_id: &PaperId,
        note: &str,
    ) -> Result<Paper, RlaError> {
        let paper = self
            .papers
            .iter_mut()
            .find(|p| &p.id == paper_id)
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::NotFound,
                    format!("paper {} not found", paper_id.0),
                    "Verify the paper identifier before updating notes.",
                )
            })?;
        paper.handwritten_note = note.to_string();
        Ok(paper.clone())
    }

    fn update_paper_metadata(
        &mut self,
        paper_id: &PaperId,
        patch: &PaperMetadataPatch,
    ) -> Result<Paper, RlaError> {
        let paper = self
            .papers
            .iter_mut()
            .find(|p| &p.id == paper_id)
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::NotFound,
                    format!("paper {} not found", paper_id.0),
                    "Verify the paper identifier before updating metadata.",
                )
            })?;
        apply_paper_metadata_patch(paper, patch);
        Ok(paper.clone())
    }

    fn toggle_starred(&mut self, paper_id: &PaperId) -> Result<Paper, RlaError> {
        let paper = self
            .papers
            .iter_mut()
            .find(|p| &p.id == paper_id)
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::NotFound,
                    format!("paper {} not found", paper_id.0),
                    "Verify the paper identifier before starring.",
                )
            })?;
        paper.starred = !paper.starred;
        Ok(paper.clone())
    }

    fn toggle_in_reading(&mut self, paper_id: &PaperId) -> Result<Paper, RlaError> {
        let paper = self
            .papers
            .iter_mut()
            .find(|p| &p.id == paper_id)
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::NotFound,
                    format!("paper {} not found", paper_id.0),
                    "Verify the paper identifier before toggling reading list.",
                )
            })?;
        paper.in_reading = !paper.in_reading;
        Ok(paper.clone())
    }

    fn toggle_in_deep_read(&mut self, paper_id: &PaperId) -> Result<Paper, RlaError> {
        let paper = self
            .papers
            .iter_mut()
            .find(|p| &p.id == paper_id)
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::NotFound,
                    format!("paper {} not found", paper_id.0),
                    "Verify the paper identifier before toggling deep read.",
                )
            })?;
        paper.in_deep_read = !paper.in_deep_read;
        paper.reading = if paper.in_deep_read {
            ReadingStatus::DeepRead
        } else if paper.reading == ReadingStatus::DeepRead {
            ReadingStatus::Read
        } else {
            paper.reading
        };
        if paper.reading != ReadingStatus::Unread && paper.reading_confirmed_at.is_none() {
            paper.reading_confirmed_at = Some(chrono::Utc::now().to_rfc3339());
        }
        Ok(paper.clone())
    }

    fn set_pdf_path(
        &mut self,
        paper_id: &PaperId,
        pdf_path: Option<String>,
    ) -> Result<Paper, RlaError> {
        let paper = self
            .papers
            .iter_mut()
            .find(|p| &p.id == paper_id)
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::NotFound,
                    format!("paper {} not found", paper_id.0),
                    "Verify the paper identifier before attaching PDF.",
                )
            })?;
        paper.pdf_path = pdf_path;
        Ok(paper.clone())
    }

    fn set_translated_pdf_path(
        &mut self,
        paper_id: &PaperId,
        translated_pdf_path: Option<String>,
    ) -> Result<Paper, RlaError> {
        let paper = self
            .papers
            .iter_mut()
            .find(|p| &p.id == paper_id)
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::NotFound,
                    format!("paper {} not found", paper_id.0),
                    "Verify the paper identifier before attaching translated PDF.",
                )
            })?;
        paper.translated_pdf_path = translated_pdf_path;
        Ok(paper.clone())
    }

    fn capture_snapshot(&mut self, snapshot_id: &str) -> Result<WorkspaceSnapshot, RlaError> {
        let snap = WorkspaceSnapshot::from_state(
            snapshot_id,
            chrono::Utc::now().to_rfc3339(),
            &self.categories,
            &self.papers,
            &self.highlights,
        )?;
        self.snapshots.push(snap.clone());
        Ok(snap)
    }

    fn restore_snapshot(&mut self, snapshot_id: &str) -> Result<(), RlaError> {
        let snap = self
            .snapshots
            .iter()
            .find(|s| s.snapshot_id == snapshot_id)
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::UndoUnavailable,
                    format!("snapshot {snapshot_id} not found"),
                    "Cannot restore missing snapshot.",
                )
            })?
            .clone();
        let decoded = snap.verify_and_decode()?;
        self.categories = decoded.categories;
        self.papers = decoded.papers;
        self.highlights = decoded.highlights;
        Ok(())
    }

    fn save_categories_and_papers(
        &mut self,
        categories: Vec<Category>,
        papers: Vec<Paper>,
    ) -> Result<(), RlaError> {
        self.categories = categories;
        self.papers = papers;
        Ok(())
    }

    fn append_op_log(&mut self, entry: OpLogEntry) -> Result<(), RlaError> {
        self.logs.insert(0, entry);
        Ok(())
    }

    fn list_op_logs(&self) -> Result<Vec<OpLogEntry>, RlaError> {
        Ok(self.logs.clone())
    }

    fn mark_op_undone(&mut self, op_id: &OpId, undone_at_utc: &str) -> Result<String, RlaError> {
        let entry = self
            .logs
            .iter_mut()
            .find(|e| &e.op_id == op_id)
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::NotFound,
                    format!("op_id {} not found", op_id.0),
                    "Inspect available operations in op_log.",
                )
            })?;
        if entry.status == OpStatus::Undone {
            return Err(RlaError::new(
                ErrorCode::UndoUnavailable,
                "operation already undone",
                "Select a still-applied operation to undo.",
            ));
        }
        let snap_id = entry.snapshot_id.clone().ok_or_else(|| {
            RlaError::new(
                ErrorCode::UndoUnavailable,
                "operation has no reversible snapshot",
                "Only local reversible operations support one-click undo.",
            )
        })?;
        entry.status = OpStatus::Undone;
        entry.undone_at_utc = Some(undone_at_utc.to_string());
        Ok(snap_id)
    }

    fn list_highlights(&self, paper_id: Option<&PaperId>) -> Result<Vec<PdfHighlight>, RlaError> {
        Ok(match paper_id {
            Some(pid) => self
                .highlights
                .iter()
                .filter(|h| &h.paper_id == pid)
                .cloned()
                .collect(),
            None => self.highlights.clone(),
        })
    }

    fn upsert_highlight(&mut self, highlight: PdfHighlight) -> Result<PdfHighlight, RlaError> {
        if let Some(pos) = self.highlights.iter().position(|h| h.id == highlight.id) {
            self.highlights[pos] = highlight.clone();
        } else {
            self.highlights.push(highlight.clone());
        }
        Ok(highlight)
    }

    fn delete_highlight(&mut self, highlight_id: &str) -> Result<(), RlaError> {
        let prev = self.highlights.len();
        self.highlights.retain(|h| h.id != highlight_id);
        if self.highlights.len() == prev {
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
        if let Some(entry) = self
            .reading_activity
            .iter_mut()
            .find(|e| e.date_ymd == date_ymd)
        {
            entry.minutes = entry.minutes.saturating_add(add_minutes);
            entry.annotations = entry.annotations.saturating_add(add_annotations);
            if let Some(pid) = paper_id {
                if !entry.paper_ids.contains(pid) {
                    entry.paper_ids.push(pid.clone());
                }
            }
            Ok(entry.clone())
        } else {
            let entry = ReadingActivityEntry {
                date_ymd: date_ymd.to_string(),
                minutes: add_minutes,
                paper_ids: paper_id.cloned().into_iter().collect(),
                annotations: add_annotations,
            };
            self.reading_activity.push(entry.clone());
            Ok(entry)
        }
    }

    fn list_reading_activity(&self) -> Result<Vec<ReadingActivityEntry>, RlaError> {
        Ok(self.reading_activity.clone())
    }

    fn get_preferences(&self) -> Result<AppPreferences, RlaError> {
        Ok(self.preferences.clone())
    }

    fn save_preferences(&mut self, prefs: &AppPreferences) -> Result<AppPreferences, RlaError> {
        let mut clean = prefs.clone();
        clean.sanitize();
        self.preferences = clean.clone();
        Ok(clean)
    }

    fn list_translation_jobs(&self) -> Result<Vec<TranslationJob>, RlaError> {
        Ok(self.translation_jobs.clone())
    }

    fn upsert_translation_job(&mut self, job: TranslationJob) -> Result<TranslationJob, RlaError> {
        if let Some(pos) = self.translation_jobs.iter().position(|j| j.id == job.id) {
            self.translation_jobs[pos] = job.clone();
        } else {
            self.translation_jobs.push(job.clone());
        }
        Ok(job)
    }

    fn upsert_media_asset(&mut self, meta: &CustomMediaMeta) -> Result<(), RlaError> {
        if let Some(pos) = self
            .media_assets
            .iter()
            .position(|m| m.media_hash == meta.media_hash)
        {
            self.media_assets[pos] = meta.clone();
        } else {
            self.media_assets.push(meta.clone());
        }
        Ok(())
    }

    fn get_media_asset(&self, sha256: &str) -> Result<Option<CustomMediaMeta>, RlaError> {
        Ok(self
            .media_assets
            .iter()
            .find(|m| m.media_hash == sha256)
            .cloned())
    }

    fn list_chat_sessions(
        &self,
        scope_key: Option<&str>,
    ) -> Result<Vec<ChatSessionSummary>, RlaError> {
        let mut out: Vec<ChatSessionSummary> = self
            .chat_sessions
            .iter()
            .filter(|s| scope_key.map_or(true, |k| s.scope_key == k))
            .cloned()
            .collect();
        out.sort_by(|a, b| b.updated_at_utc.cmp(&a.updated_at_utc));
        Ok(out)
    }

    fn list_chat_messages(&self, session_id: &str) -> Result<Vec<StoredChatMessage>, RlaError> {
        Ok(self
            .chat_messages
            .iter()
            .filter(|m| m.session_id == session_id)
            .cloned()
            .collect())
    }

    fn upsert_chat_session(&mut self, session: &ChatSessionSummary) -> Result<(), RlaError> {
        if let Some(pos) = self.chat_sessions.iter().position(|s| s.id == session.id) {
            self.chat_sessions[pos] = session.clone();
        } else {
            self.chat_sessions.push(session.clone());
        }
        Ok(())
    }

    fn replace_chat_messages(
        &mut self,
        session_id: &str,
        messages: &[StoredChatMessage],
    ) -> Result<(), RlaError> {
        self.chat_messages.retain(|m| m.session_id != session_id);
        for m in messages {
            let mut item = m.clone();
            item.session_id = session_id.to_string();
            self.chat_messages.push(item);
        }
        if let Some(sess) = self.chat_sessions.iter_mut().find(|s| s.id == session_id) {
            sess.message_count = messages.len();
        }
        Ok(())
    }

    fn delete_chat_session(&mut self, session_id: &str) -> Result<(), RlaError> {
        self.chat_sessions.retain(|s| s.id != session_id);
        self.chat_messages.retain(|m| m.session_id != session_id);
        Ok(())
    }
}
