//! Storage abstraction, snapshot receipts, schema compatibility, and op_log.
//!
//! Future M1 milestone binds this trait to `rusqlite` (WAL + FTS5 + read-only schema check).

use rla_domain::{Category, ErrorCode, OpId, Paper, PaperId, RlaError};

pub const EXPECTED_SCHEMA_VERSION: u32 = 1;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WorkspaceSnapshot {
    pub snapshot_id: String,
    pub categories: Vec<Category>,
    pub papers: Vec<Paper>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum OpStatus {
    Applied,
    Undone,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OpLogEntry {
    pub op_id: OpId,
    pub title: String,
    pub plan_digest_hex: String,
    pub diff_preview: String,
    pub status: OpStatus,
    pub pre_snapshot: Option<WorkspaceSnapshot>,
}

pub trait StoragePort {
    fn schema_version(&self) -> u32;
    fn list_categories(&self) -> Result<Vec<Category>, RlaError>;
    fn list_papers(&self) -> Result<Vec<Paper>, RlaError>;
    fn get_paper(&self, id: &PaperId) -> Result<Paper, RlaError>;
    fn capture_snapshot(&self, snapshot_id: &str) -> Result<WorkspaceSnapshot, RlaError>;
    fn restore_snapshot(&mut self, snapshot: &WorkspaceSnapshot) -> Result<(), RlaError>;
    fn save_categories_and_papers(
        &mut self,
        categories: Vec<Category>,
        papers: Vec<Paper>,
    ) -> Result<(), RlaError>;
    fn append_op_log(&mut self, entry: OpLogEntry) -> Result<(), RlaError>;
    fn list_op_logs(&self) -> Result<Vec<OpLogEntry>, RlaError>;
    fn mark_op_undone(&mut self, op_id: &OpId) -> Result<WorkspaceSnapshot, RlaError>;
}

/// Deterministic in-memory storage used for headless tests and M0/M1 prototyping.
#[derive(Debug, Default, Clone)]
pub struct InMemoryStorage {
    pub categories: Vec<Category>,
    pub papers: Vec<Paper>,
    pub logs: Vec<OpLogEntry>,
}

impl StoragePort for InMemoryStorage {
    fn schema_version(&self) -> u32 {
        EXPECTED_SCHEMA_VERSION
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

    fn capture_snapshot(&self, snapshot_id: &str) -> Result<WorkspaceSnapshot, RlaError> {
        Ok(WorkspaceSnapshot {
            snapshot_id: snapshot_id.to_string(),
            categories: self.categories.clone(),
            papers: self.papers.clone(),
        })
    }

    fn restore_snapshot(&mut self, snapshot: &WorkspaceSnapshot) -> Result<(), RlaError> {
        self.categories = snapshot.categories.clone();
        self.papers = snapshot.papers.clone();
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

    fn mark_op_undone(&mut self, op_id: &OpId) -> Result<WorkspaceSnapshot, RlaError> {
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
        let snap = entry.pre_snapshot.clone().ok_or_else(|| {
            RlaError::new(
                ErrorCode::UndoUnavailable,
                "operation has no reversible snapshot",
                "Only local reversible operations support one-click undo.",
            )
        })?;
        entry.status = OpStatus::Undone;
        Ok(snap)
    }
}
