//! Front-light / back-strong write gateway: snapshot -> apply -> readback verify -> op_log -> undo.

use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::Path;

use chrono::Utc;
use rla_connectors::{NoteExporter, OutboundAllowlist};
use rla_domain::{
    compute_sha256_hex, ErrorCode, ExportFormat, ExportOwnership, ExportReceipt, OpId, Paper,
    Proposal, ProposalKind, RiskLevel, RlaError,
};
use rla_storage::{OpLogEntry, OpStatus, StoragePort};
use tracing::info;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ExecutionReceipt {
    pub op_id: OpId,
    pub plan_digest_hex: String,
    pub verified: bool,
}

pub struct WriteGateway;

impl WriteGateway {
    /// Apply a frozen proposal through automatic pre-write snapshotting, readback verification,
    /// and op_log recording. Outbound / explicit-review proposals require confirmation.
    pub fn apply_proposal<S: StoragePort>(
        storage: &mut S,
        proposal: &Proposal,
        explicit_outbound_confirmed: bool,
    ) -> Result<ExecutionReceipt, RlaError> {
        if proposal.risk == RiskLevel::ExplicitReviewRequired && !explicit_outbound_confirmed {
            return Err(RlaError::new(
                ErrorCode::NotionOutboundBlocked,
                "explicit outbound review confirmation is required",
                "Review the outbound field allowlist and pass explicit_outbound_confirmed=true.",
            ));
        }

        let op_id = OpId(format!(
            "op-{}-{}",
            proposal.id,
            Utc::now().timestamp_millis()
        ));
        let snap_id = format!("snap-{}", op_id.0);
        let pre_snapshot = storage.capture_snapshot(&snap_id)?;

        let mut categories = storage.list_categories()?;
        let mut papers = storage.list_papers()?;

        match &proposal.kind {
            ProposalKind::AssignCategories { assignments } => {
                for (pid, new_cats, new_tags) in assignments {
                    if let Some(paper) = papers.iter_mut().find(|p| &p.id == pid) {
                        paper.categories = new_cats.clone();
                        paper.tags = new_tags.clone();
                    }
                }
            }
            ProposalKind::CreateCategoryCluster {
                new_category,
                member_papers,
            } => {
                if !categories.iter().any(|c| c.id == new_category.id) {
                    categories.push(new_category.clone());
                }
                for pid in member_papers {
                    if let Some(paper) = papers.iter_mut().find(|p| &p.id == pid) {
                        paper.categories.retain(|c| c.0 != "inbox");
                        if !paper.categories.contains(&new_category.id) {
                            paper.categories.push(new_category.id.clone());
                        }
                    }
                }
            }
            ProposalKind::ImportPaper { paper } => {
                if !papers.iter().any(|p| p.id == paper.id) {
                    papers.insert(0, (**paper).clone());
                }
            }
            ProposalKind::BatchImport {
                categories: incoming_cats,
                papers: incoming_papers,
            } => {
                for cat in incoming_cats {
                    if !categories.iter().any(|c| c.id == cat.id) {
                        categories.push(cat.clone());
                    }
                }
                for incoming in incoming_papers {
                    let norm_doi = incoming.doi.trim().to_lowercase();
                    let matched = papers.iter_mut().find(|existing| {
                        existing.id == incoming.id
                            || (!norm_doi.is_empty()
                                && existing.doi.trim().eq_ignore_ascii_case(&norm_doi))
                    });
                    if let Some(existing) = matched {
                        for cid in &incoming.categories {
                            if !existing.categories.contains(cid) {
                                existing.categories.push(cid.clone());
                            }
                        }
                        for tag in &incoming.tags {
                            if !existing.tags.contains(tag) {
                                existing.tags.push(tag.clone());
                            }
                        }
                        if existing.abstract_text.is_empty() && !incoming.abstract_text.is_empty() {
                            existing.abstract_text = incoming.abstract_text.clone();
                        }
                        if existing.doi.is_empty() && !incoming.doi.is_empty() {
                            existing.doi = incoming.doi.clone();
                        }
                        if existing.venue.is_empty() && !incoming.venue.is_empty() {
                            existing.venue = incoming.venue.clone();
                        }
                        if existing.pdf_path.is_none() && incoming.pdf_path.is_some() {
                            existing.pdf_path = incoming.pdf_path.clone();
                        }
                        if existing.translated_pdf_path.is_none()
                            && incoming.translated_pdf_path.is_some()
                        {
                            existing.translated_pdf_path = incoming.translated_pdf_path.clone();
                        }
                    } else {
                        papers.push(incoming.clone());
                    }
                }
            }
            ProposalKind::PublishObsidian { paper_ids } => {
                for pid in paper_ids {
                    if storage.get_paper(pid).is_err() {
                        return Err(RlaError::new(
                            ErrorCode::NotFound,
                            format!("cannot publish missing paper {}", pid.0),
                            "Refresh paper list before creating publish proposal.",
                        )
                        .with_op(op_id));
                    }
                }
            }
            ProposalKind::SyncNotionOutbound {
                allowlisted_fields, ..
            } => {
                let mut policy = OutboundAllowlist::default();
                if allowlisted_fields.iter().any(|f| f == "handwritten_note") {
                    policy.allow_handwritten_note = true;
                }
                if allowlisted_fields.iter().any(|f| f == "raw_pdf") {
                    policy.allow_raw_pdf = true;
                }
                policy.validate().map_err(|e| e.with_op(op_id.clone()))?;
            }
        }

        let expected_cat_count = categories.len();
        let expected_paper_count = papers.len();

        storage.save_categories_and_papers(categories, papers)?;

        // Post-write readback reconciliation
        let observed_cats = storage.list_categories()?;
        let observed_papers = storage.list_papers()?;
        if observed_cats.len() != expected_cat_count || observed_papers.len() != expected_paper_count
        {
            return Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "post-write readback count mismatch",
                "Restore from pre-write snapshot and inspect SQLite integrity.",
            )
            .with_op(op_id));
        }

        storage.append_op_log(OpLogEntry {
            op_id: op_id.clone(),
            title: proposal.title.clone(),
            plan_digest_hex: proposal.plan_digest_hex.clone(),
            diff_preview: proposal.diff_preview.clone(),
            status: OpStatus::Applied,
            snapshot_id: Some(pre_snapshot.snapshot_id),
            created_at_utc: Utc::now().to_rfc3339(),
            undone_at_utc: None,
        })?;

        info!(
            op_id = %op_id.0,
            plan_sha256 = %proposal.plan_digest_hex,
            paper_count = observed_papers.len(),
            "proposal applied and reconciled"
        );

        Ok(ExecutionReceipt {
            op_id,
            plan_digest_hex: proposal.plan_digest_hex.clone(),
            verified: true,
        })
    }

    pub fn undo_operation<S: StoragePort>(storage: &mut S, op_id: &OpId) -> Result<(), RlaError> {
        let now = Utc::now().to_rfc3339();
        let snap_id = storage.mark_op_undone(op_id, &now)?;
        storage.restore_snapshot(&snap_id)?;
        info!(op_id = %op_id.0, snapshot_id = %snap_id, "operation undone from verified snapshot");
        Ok(())
    }

    /// Exclusively export notes to a new file on disk (never overwrites existing targets),
    /// then read back bytes to verify SHA-256 parity.
    pub fn export_to_new_file(
        papers: &[Paper],
        format: ExportFormat,
        ownership: ExportOwnership,
        obsidian_links: bool,
        output_path: &Path,
    ) -> Result<ExportReceipt, RlaError> {
        let (rendered, mut receipt) =
            NoteExporter::export_with_manifest(papers, format, ownership, obsidian_links)?;

        if let Some(parent) = output_path.parent() {
            if !parent.as_os_str().is_empty() && !parent.exists() {
                return Err(RlaError::new(
                    ErrorCode::NotFound,
                    format!("export parent directory does not exist: {}", parent.display()),
                    "Create or select an existing local directory before exporting.",
                ));
            }
        }

        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(output_path)
            .map_err(|e| {
                if e.kind() == std::io::ErrorKind::AlreadyExists {
                    RlaError::new(
                        ErrorCode::TargetAlreadyExists,
                        format!("export target already exists: {}", output_path.display()),
                        "Choose a new output filename; RLA never silently overwrites existing files.",
                    )
                } else {
                    RlaError::new(
                        ErrorCode::IoError,
                        format!("failed to create export file {}: {e}", output_path.display()),
                        "Check path validity and filesystem permissions.",
                    )
                }
            })?;

        file.write_all(rendered.as_bytes()).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed writing export bytes: {e}"),
                "Inspect disk space and choose a new filename before retrying.",
            )
        })?;
        file.sync_all().map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed syncing export file: {e}"),
                "Verify storage device health.",
            )
        })?;
        drop(file);

        let readback = fs::read(output_path).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed post-export readback: {e}"),
                "Verify exported file readability.",
            )
        })?;
        let actual_sha = compute_sha256_hex(&readback);
        if actual_sha != receipt.sha256_hex {
            return Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                format!(
                    "post-export SHA-256 mismatch: expected {}, got {}",
                    receipt.sha256_hex, actual_sha
                ),
                "Discard the corrupted output file and export again.",
            ));
        }

        receipt.output_path = Some(output_path.display().to_string());
        info!(
            path = %output_path.display(),
            sha256 = %receipt.sha256_hex,
            bytes = receipt.byte_len,
            "exported notes exclusively and verified readback"
        );
        Ok(receipt)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rla_domain::{Category, CategoryId, PaperId, ReadingStatus};
    use rla_storage::SqliteStorage;
    use tempfile::TempDir;

    #[test]
    fn sqlite_apply_readback_and_undo_restores_previous_categories() {
        let dir = TempDir::new().unwrap();
        let db = dir.path().join("rla.sqlite3");
        let mut storage = SqliteStorage::init_new(&db, "ws-gw").unwrap();
        storage
            .save_categories_and_papers(
                vec![
                    Category {
                        id: CategoryId("inbox".to_string()),
                        name: "待整理".to_string(),
                        parent_id: None,
                        inclusion_rule: String::new(),
                        exemplars: vec![],
                    },
                    Category {
                        id: CategoryId("sac".to_string()),
                        name: "SAC".to_string(),
                        parent_id: None,
                        inclusion_rule: String::new(),
                        exemplars: vec![],
                    },
                ],
                vec![Paper {
                    id: PaperId("p05".to_string()),
                    title: "Fe-Co".to_string(),
                    title_zh: "Fe-Co".to_string(),
                    authors: "Y. Sun".to_string(),
                    venue: "Angew.".to_string(),
                    year: 2026,
                    doi: "10.1002/test".to_string(),
                    url: String::new(),
                    categories: vec![CategoryId("inbox".to_string())],
                    tags: vec![],
                    reading: ReadingStatus::Unread,
                    reading_confirmed_at: None,
                    starred: false,
                    in_reading: false,
                    in_deep_read: false,
                    pdf_path: None,
                    translated_pdf_path: None,
                    abstract_text: String::new(),
                    keywords: Vec::new(),
                    handwritten_note: String::new(),
                    evidence: vec![],
                }],
            )
            .unwrap();

        let prop = Proposal {
            id: "test1".to_string(),
            title: "Move p05 to SAC".to_string(),
            summary: "Assign SAC".to_string(),
            target_description: "RLA storage".to_string(),
            risk: RiskLevel::LocalReversible,
            plan_digest_hex: "abc".to_string(),
            diff_preview: "+ sac".to_string(),
            kind: ProposalKind::AssignCategories {
                assignments: vec![(
                    PaperId("p05".to_string()),
                    vec![CategoryId("sac".to_string())],
                    vec!["ORR".to_string()],
                )],
            },
        };

        let receipt = WriteGateway::apply_proposal(&mut storage, &prop, false).unwrap();
        assert!(receipt.verified);
        assert_eq!(
            storage.list_papers().unwrap()[0].categories,
            vec![CategoryId("sac".to_string())]
        );

        WriteGateway::undo_operation(&mut storage, &receipt.op_id).unwrap();
        assert_eq!(
            storage.list_papers().unwrap()[0].categories,
            vec![CategoryId("inbox".to_string())]
        );
        assert_eq!(storage.list_op_logs().unwrap()[0].status, OpStatus::Undone);
    }

    #[test]
    fn outbound_requires_explicit_confirmation_and_exclusive_export_refuses_overwrite() {
        let dir = TempDir::new().unwrap();
        let db = dir.path().join("rla.sqlite3");
        let mut storage = SqliteStorage::init_new(&db, "ws-out").unwrap();

        let prop = Proposal {
            id: "out1".to_string(),
            title: "Notion sync".to_string(),
            summary: "Cloud".to_string(),
            target_description: "Notion".to_string(),
            risk: RiskLevel::ExplicitReviewRequired,
            plan_digest_hex: "def".to_string(),
            diff_preview: "+ notion".to_string(),
            kind: ProposalKind::SyncNotionOutbound {
                paper_ids: vec![],
                allowlisted_fields: vec!["title".to_string()],
            },
        };

        assert_eq!(
            WriteGateway::apply_proposal(&mut storage, &prop, false)
                .unwrap_err()
                .code,
            ErrorCode::NotionOutboundBlocked
        );
        assert!(WriteGateway::apply_proposal(&mut storage, &prop, true).is_ok());

        let out_file = dir.path().join("notes.md");
        let receipt = WriteGateway::export_to_new_file(
            &[],
            ExportFormat::Markdown,
            ExportOwnership::Merged,
            true,
            &out_file,
        )
        .unwrap();
        assert_eq!(receipt.output_path.as_deref(), Some(out_file.to_string_lossy().as_ref()));

        let err = WriteGateway::export_to_new_file(
            &[],
            ExportFormat::Markdown,
            ExportOwnership::Merged,
            true,
            &out_file,
        )
        .unwrap_err();
        assert_eq!(err.code, ErrorCode::TargetAlreadyExists);
    }

    #[test]
    fn batch_import_preserves_handwritten_note_and_supports_undo() {
        let dir = TempDir::new().unwrap();
        let db = dir.path().join("rla.sqlite3");
        let mut storage = SqliteStorage::init_new(&db, "ws-batch").unwrap();
        storage
            .save_categories_and_papers(
                vec![Category {
                    id: CategoryId("inbox".to_string()),
                    name: "待整理".to_string(),
                    parent_id: None,
                    inclusion_rule: String::new(),
                    exemplars: vec![],
                }],
                vec![Paper {
                    id: PaperId("p1".to_string()),
                    title: "Existing Study".to_string(),
                    title_zh: "已有文献".to_string(),
                    authors: "A. Author".to_string(),
                    venue: String::new(),
                    year: 2026,
                    doi: "10.1000/keep".to_string(),
                    url: String::new(),
                    categories: vec![CategoryId("inbox".to_string())],
                    tags: vec![],
                    reading: ReadingStatus::DeepRead,
                    reading_confirmed_at: None,
                    starred: true,
                    in_reading: true,
                    in_deep_read: true,
                    pdf_path: None,
                    translated_pdf_path: None,
                    abstract_text: String::new(),
                    keywords: vec![],
                    handwritten_note: "不可覆盖的手写洞察".to_string(),
                    evidence: vec![],
                }],
            )
            .unwrap();

        let prop = Proposal {
            id: "batch-test".to_string(),
            title: "Batch Import".to_string(),
            summary: "Import 1 existing + 1 new".to_string(),
            target_description: "RLA storage".to_string(),
            risk: RiskLevel::LocalReversible,
            plan_digest_hex: "digest".to_string(),
            diff_preview: "+1 paper".to_string(),
            kind: ProposalKind::BatchImport {
                categories: vec![Category {
                    id: CategoryId("zot_c1".to_string()),
                    name: "Zotero Cat".to_string(),
                    parent_id: None,
                    inclusion_rule: String::new(),
                    exemplars: vec![],
                }],
                papers: vec![
                    Paper {
                        id: PaperId("zot_dup".to_string()),
                        title: "Existing Study Updated".to_string(),
                        title_zh: String::new(),
                        authors: "A. Author".to_string(),
                        venue: "Nat. Catal.".to_string(),
                        year: 2026,
                        doi: "10.1000/keep".to_string(),
                        url: String::new(),
                        categories: vec![CategoryId("zot_c1".to_string())],
                        tags: vec!["tag1".to_string()],
                        reading: ReadingStatus::Unread,
                        reading_confirmed_at: None,
                        starred: false,
                        in_reading: false,
                        in_deep_read: false,
                        pdf_path: None,
                        translated_pdf_path: None,
                        abstract_text: "Added abstract".to_string(),
                        keywords: vec![],
                        handwritten_note: "attempt overwrite".to_string(),
                        evidence: vec![],
                    },
                    Paper {
                        id: PaperId("zot_p2".to_string()),
                        title: "Second Paper".to_string(),
                        title_zh: "第二篇".to_string(),
                        authors: "B. Author".to_string(),
                        venue: "JACS".to_string(),
                        year: 2025,
                        doi: "10.1000/second".to_string(),
                        url: String::new(),
                        categories: vec![CategoryId("zot_c1".to_string())],
                        tags: vec![],
                        reading: ReadingStatus::Unread,
                        reading_confirmed_at: None,
                        starred: false,
                        in_reading: false,
                        in_deep_read: false,
                        pdf_path: None,
                        translated_pdf_path: None,
                        abstract_text: String::new(),
                        keywords: vec![],
                        handwritten_note: String::new(),
                        evidence: vec![],
                    },
                ],
            },
        };

        let receipt = WriteGateway::apply_proposal(&mut storage, &prop, false).unwrap();
        let papers = storage.list_papers().unwrap();
        assert_eq!(papers.len(), 2);
        let p1 = papers.iter().find(|p| p.id.0 == "p1").unwrap();
        assert_eq!(p1.handwritten_note, "不可覆盖的手写洞察");
        assert!(p1.starred);
        assert_eq!(p1.venue, "Nat. Catal.");
        assert_eq!(p1.abstract_text, "Added abstract");
        assert!(p1.categories.contains(&CategoryId("zot_c1".to_string())));

        WriteGateway::undo_operation(&mut storage, &receipt.op_id).unwrap();
        assert_eq!(storage.list_papers().unwrap().len(), 1);
        assert_eq!(storage.list_categories().unwrap().len(), 1);
    }
}
