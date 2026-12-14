//! Pure-Rust application controller for the native GPUI workbench.
//!
//! Contains zero GPUI / UI types so every database, gateway, AI, and export path
//! stays 100% unit-testable without opening a window.

use std::collections::BTreeMap;
use std::fs::{self, File, OpenOptions};
use std::io;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};

use chrono::Utc;
use rla_app::{
    AppCommand, AppEvent, WorkbenchApp, read_bounded_pdf_bytes, write_sample_demo_pdf,
};
use rla_domain::{
    Category, DoctorStorageStatus, ErrorCode, ExportFormat, ExportOwnership, ExportReceipt, OpId,
    Paper, PaperId, Proposal, ReadingStatus, RlaError,
};
use rla_gateway::ExecutionReceipt;
use rla_storage::{OpLogEntry, SqliteStorage, StoragePort};
use serde::{Deserialize, Serialize};
use tracing::info;
use tracing_subscriber::fmt::writer::MakeWriter;
use tracing_subscriber::layer::SubscriberExt;
use tracing_subscriber::util::SubscriberInitExt;

const DB_FILENAME: &str = "rla.sqlite3";

static LOG_TARGET: OnceLock<Arc<Mutex<Option<File>>>> = OnceLock::new();

#[derive(Clone)]
struct SwappableJsonlWriter(Arc<Mutex<Option<File>>>);

struct SwappableGuard(Arc<Mutex<Option<File>>>);

impl io::Write for SwappableGuard {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        let mut guard = self
            .0
            .lock()
            .map_err(|_| io::Error::other("log mutex poisoned"))?;
        if let Some(file) = guard.as_mut() {
            file.write(buf)
        } else {
            Ok(buf.len())
        }
    }

    fn flush(&mut self) -> io::Result<()> {
        let mut guard = self
            .0
            .lock()
            .map_err(|_| io::Error::other("log mutex poisoned"))?;
        if let Some(file) = guard.as_mut() {
            file.flush()
        } else {
            Ok(())
        }
    }
}

impl<'a> MakeWriter<'a> for SwappableJsonlWriter {
    type Writer = SwappableGuard;

    fn make_writer(&'a self) -> Self::Writer {
        SwappableGuard(Arc::clone(&self.0))
    }
}

fn configure_workspace_jsonl_tracing(workspace_dir: &Path) -> Result<(), RlaError> {
    let logs_dir = workspace_dir.join("logs");
    fs::create_dir_all(&logs_dir).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("unable to create logs directory {}: {e}", logs_dir.display()),
            "Ensure the workspace directory is writable.",
        )
    })?;
    let log_file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(logs_dir.join("rla.jsonl"))
        .map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("unable to open JSONL log file: {e}"),
                "Check workspace directory permissions.",
            )
        })?;

    let slot = LOG_TARGET.get_or_init(|| {
        let shared = Arc::new(Mutex::new(None));
        let json_layer = tracing_subscriber::fmt::layer()
            .json()
            .with_writer(SwappableJsonlWriter(Arc::clone(&shared)))
            .with_current_span(true)
            .with_span_list(false);
        let _ = tracing_subscriber::registry()
            .with(tracing_subscriber::EnvFilter::new("info"))
            .with(json_layer)
            .try_init();
        shared
    });

    if let Ok(mut guard) = slot.lock() {
        *guard = Some(log_file);
    }
    Ok(())
}

/// Resolves the default local workspace directory for `rla-gpui`.
pub fn default_workspace_dir() -> PathBuf {
    if let Ok(explicit) = std::env::var("RLA_WORKSPACE_DIR") {
        let trimmed = explicit.trim();
        if !trimmed.is_empty() {
            return PathBuf::from(trimmed);
        }
    }
    if let Ok(local_app) = std::env::var("LOCALAPPDATA")
        && !local_app.trim().is_empty()
    {
        return PathBuf::from(local_app).join("RLA").join("workbench");
    }
    PathBuf::from(".rla-workbench")
}

#[derive(Debug, Clone)]
pub struct WorkspaceSnapshot {
    pub categories: Vec<Category>,
    pub papers: Vec<Paper>,
    pub op_logs: Vec<OpLogEntry>,
    pub doctor: DoctorStorageStatus,
}

#[derive(Debug, Clone)]
pub struct AiAnswer {
    pub answer: String,
    pub cited_papers: Vec<PaperId>,
}

#[derive(Debug, Clone)]
pub struct ExportPreview {
    pub content: String,
    pub receipt: ExportReceipt,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum HighlightColor {
    Amber,
    Sage,
    Sky,
    Rose,
}

impl HighlightColor {
    pub fn label(self) -> &'static str {
        match self {
            Self::Amber => "琥珀黄",
            Self::Sage => "鼠尾草绿",
            Self::Sky => "晴空蓝",
            Self::Rose => "珊瑚红",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PdfHighlight {
    pub id: String,
    pub page_idx: usize,
    pub quote: String,
    pub occurrence: usize,
    pub color: HighlightColor,
    pub note: String,
    pub created_at_utc: String,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct PaperAnnotations {
    #[serde(default)]
    pub highlights: Vec<PdfHighlight>,
    /// 0-based page index -> Chinese translation / bilingual study note.
    #[serde(default)]
    pub bilingual_pages: BTreeMap<usize, String>,
}

pub fn make_highlight(
    page_idx: usize,
    quote: String,
    occurrence: usize,
    color: HighlightColor,
) -> PdfHighlight {
    let now = Utc::now().to_rfc3339();
    let id = format!("hl-{}-{}", Utc::now().timestamp_millis(), quote.len());
    PdfHighlight {
        id,
        page_idx,
        quote,
        occurrence,
        color,
        note: String::new(),
        created_at_utc: now,
    }
}

/// Stateful controller backed by `WorkbenchApp<SqliteStorage>`.
pub struct GpuiController {
    workspace_dir: PathBuf,
    app: WorkbenchApp<SqliteStorage>,
}

impl GpuiController {
    /// Opens an existing workspace or initializes a fresh demo workspace + sample 2-page PDF on `p01`.
    pub fn open_or_init_dir(workspace_dir: PathBuf) -> Result<Self, RlaError> {
        let db_path = workspace_dir.join(DB_FILENAME);
        let app = if db_path.exists() {
            let storage = SqliteStorage::open_existing(&db_path)?;
            WorkbenchApp::new(storage)
        } else {
            fs::create_dir_all(&workspace_dir).map_err(|e| {
                RlaError::new(
                    ErrorCode::IoError,
                    format!("failed creating workspace {}: {e}", workspace_dir.display()),
                    "Verify write permissions on the selected local directory.",
                )
            })?;
            let storage = SqliteStorage::init_new(&db_path, "rla-gpui-workbench")?;
            let mut app = WorkbenchApp::new(storage);
            app.dispatch(AppCommand::InitDemoData)?;

            let sample_pdf = workspace_dir.join("pdfs").join("p01-sample.pdf");
            write_sample_demo_pdf(&sample_pdf)?;
            app.dispatch(AppCommand::AttachLocalPdf {
                paper_id: PaperId("p01".to_string()),
                pdf_path: sample_pdf,
            })?;
            app
        };

        configure_workspace_jsonl_tracing(&workspace_dir)?;
        info!(workspace = %workspace_dir.display(), "gpui workbench initialized");
        Ok(Self { workspace_dir, app })
    }

    pub fn workspace_dir(&self) -> &Path {
        &self.workspace_dir
    }

    pub fn snapshot(&mut self) -> Result<WorkspaceSnapshot, RlaError> {
        Ok(WorkspaceSnapshot {
            categories: self.list_categories()?,
            papers: self.list_papers()?,
            op_logs: self.list_op_log()?,
            doctor: self.run_doctor()?,
        })
    }

    pub fn list_categories(&mut self) -> Result<Vec<Category>, RlaError> {
        match self.app.dispatch(AppCommand::ListCategories)?.into_iter().next() {
            Some(AppEvent::CategoriesListed(c)) => Ok(c),
            _ => Ok(Vec::new()),
        }
    }

    pub fn list_papers(&mut self) -> Result<Vec<Paper>, RlaError> {
        match self.app.dispatch(AppCommand::ListPapers)?.into_iter().next() {
            Some(AppEvent::PapersListed(p)) => Ok(p),
            _ => Ok(Vec::new()),
        }
    }

    pub fn get_paper(&self, paper_id: &PaperId) -> Result<Paper, RlaError> {
        self.app.storage.get_paper(paper_id)
    }

    pub fn list_op_log(&mut self) -> Result<Vec<OpLogEntry>, RlaError> {
        match self.app.dispatch(AppCommand::ListOpLogs)?.into_iter().next() {
            Some(AppEvent::OpLogsListed(l)) => Ok(l),
            _ => Ok(Vec::new()),
        }
    }

    pub fn search_papers(&mut self, query: String) -> Result<Vec<Paper>, RlaError> {
        match self
            .app
            .dispatch(AppCommand::SearchPapers { query })?
            .into_iter()
            .next()
        {
            Some(AppEvent::PapersFound(list)) => Ok(list),
            _ => Ok(Vec::new()),
        }
    }

    pub fn set_reading_status(
        &mut self,
        paper_id: PaperId,
        status: ReadingStatus,
    ) -> Result<Paper, RlaError> {
        match self
            .app
            .dispatch(AppCommand::SetReadingStatus { paper_id, status })?
            .into_iter()
            .next()
        {
            Some(AppEvent::ReadingStatusUpdated(p)) => Ok(p),
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected empty response from set_reading_status",
                "Retry updating reading status.",
            )),
        }
    }

    pub fn toggle_starred(&mut self, paper_id: PaperId) -> Result<Paper, RlaError> {
        match self
            .app
            .dispatch(AppCommand::ToggleStarred { paper_id })?
            .into_iter()
            .next()
        {
            Some(AppEvent::PaperUpdated(p)) => Ok(p),
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from toggle_starred",
                "Retry toggling bookmark.",
            )),
        }
    }

    pub fn update_handwritten_note(
        &mut self,
        paper_id: PaperId,
        note: String,
    ) -> Result<Paper, RlaError> {
        match self
            .app
            .dispatch(AppCommand::UpdateHandwrittenNote { paper_id, note })?
            .into_iter()
            .next()
        {
            Some(AppEvent::PaperUpdated(p)) => Ok(p),
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from update_handwritten_note",
                "Retry saving note.",
            )),
        }
    }

    pub fn attach_local_pdf(
        &mut self,
        paper_id: PaperId,
        pdf_path: PathBuf,
    ) -> Result<Paper, RlaError> {
        match self
            .app
            .dispatch(AppCommand::AttachLocalPdf { paper_id, pdf_path })?
            .into_iter()
            .next()
        {
            Some(AppEvent::PaperUpdated(p)) => Ok(p),
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from attach_local_pdf",
                "Retry attaching local PDF.",
            )),
        }
    }

    pub fn read_pdf_bytes(&self, paper_id: &PaperId) -> Result<Vec<u8>, RlaError> {
        let paper = self.app.storage.get_paper(paper_id)?;
        let path_str = paper.pdf_path.ok_or_else(|| {
            RlaError::new(
                ErrorCode::NotFound,
                format!("paper {} has no attached local PDF", paper_id.0),
                "Attach a local .pdf file to open it in the reader.",
            )
        })?;
        read_bounded_pdf_bytes(Path::new(&path_str))
    }

    pub fn plan_inbox_classification(&mut self) -> Result<Vec<Proposal>, RlaError> {
        match self
            .app
            .dispatch(AppCommand::PlanInboxClassification)?
            .into_iter()
            .next()
        {
            Some(AppEvent::ProposalsGenerated(props)) => Ok(props),
            _ => Ok(Vec::new()),
        }
    }

    pub fn apply_proposal(
        &mut self,
        proposal: Proposal,
        explicit_outbound_confirmed: bool,
    ) -> Result<ExecutionReceipt, RlaError> {
        match self
            .app
            .dispatch(AppCommand::ApplyProposal {
                proposal: Box::new(proposal),
                explicit_outbound_confirmed,
            })?
            .into_iter()
            .next()
        {
            Some(AppEvent::ProposalApplied(receipt)) => Ok(receipt),
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from apply_proposal",
                "Inspect op_log.",
            )),
        }
    }

    pub fn undo_operation(&mut self, op_id: OpId) -> Result<(), RlaError> {
        self.app.dispatch(AppCommand::UndoOperation { op_id })?;
        Ok(())
    }

    pub fn ask_ai_grounded(
        &mut self,
        question: String,
        paper_ids: Vec<PaperId>,
    ) -> Result<AiAnswer, RlaError> {
        match self
            .app
            .dispatch(AppCommand::AnswerQuestion {
                question,
                paper_ids,
            })?
            .into_iter()
            .next()
        {
            Some(AppEvent::AiAnswerGenerated {
                answer,
                cited_papers,
            }) => Ok(AiAnswer {
                answer,
                cited_papers,
            }),
            _ => Err(RlaError::new(
                ErrorCode::InvalidInput,
                "unexpected response from ask_ai_grounded",
                "Retry your question.",
            )),
        }
    }

    pub fn preview_export(
        &mut self,
        paper_ids: Vec<PaperId>,
        format: ExportFormat,
        ownership: ExportOwnership,
        obsidian_links: bool,
    ) -> Result<ExportPreview, RlaError> {
        match self
            .app
            .dispatch(AppCommand::ExportNotes {
                paper_ids,
                format,
                ownership,
                obsidian_links,
                output_path: None,
            })?
            .into_iter()
            .next()
        {
            Some(AppEvent::NotesExported {
                content: Some(content),
                receipt,
            }) => Ok(ExportPreview { content, receipt }),
            _ => Err(RlaError::new(
                ErrorCode::InvalidInput,
                "unexpected response from preview_export",
                "Retry previewing export.",
            )),
        }
    }

    pub fn export_notes_to_file(
        &mut self,
        paper_ids: Vec<PaperId>,
        format: ExportFormat,
        ownership: ExportOwnership,
        obsidian_links: bool,
        output_path: PathBuf,
    ) -> Result<ExportReceipt, RlaError> {
        match self
            .app
            .dispatch(AppCommand::ExportNotes {
                paper_ids,
                format,
                ownership,
                obsidian_links,
                output_path: Some(output_path),
            })?
            .into_iter()
            .next()
        {
            Some(AppEvent::NotesExported { receipt, .. }) => Ok(receipt),
            _ => Err(RlaError::new(
                ErrorCode::IoError,
                "unexpected response from export_notes_to_file",
                "Retry exporting to a new file path.",
            )),
        }
    }

    pub fn run_doctor(&mut self) -> Result<DoctorStorageStatus, RlaError> {
        match self.app.dispatch(AppCommand::RunDoctor)?.into_iter().next() {
            Some(AppEvent::DoctorReport(doc)) => Ok(doc),
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from run_doctor",
                "Check workspace SQLite file.",
            )),
        }
    }

    pub fn annotations_path(&self, paper_id: &PaperId) -> PathBuf {
        let safe_id: String = paper_id
            .0
            .chars()
            .map(|c| {
                if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                    c
                } else {
                    '_'
                }
            })
            .collect();
        self.workspace_dir
            .join("annotations")
            .join(format!("{safe_id}.json"))
    }

    pub fn load_annotations(&self, paper_id: &PaperId) -> Result<PaperAnnotations, RlaError> {
        let path = self.annotations_path(paper_id);
        if !path.exists() {
            return Ok(PaperAnnotations::default());
        }
        let raw = fs::read_to_string(&path).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed reading annotations {}: {e}", path.display()),
                "Check file permissions.",
            )
        })?;
        serde_json::from_str(&raw).map_err(|e| {
            RlaError::new(
                ErrorCode::StorageIntegrityError,
                format!("invalid annotations JSON {}: {e}", path.display()),
                "Repair or remove the malformed JSON file.",
            )
        })
    }

    pub fn save_annotations(
        &self,
        paper_id: &PaperId,
        annotations: &PaperAnnotations,
    ) -> Result<(), RlaError> {
        let path = self.annotations_path(paper_id);
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).map_err(|e| {
                RlaError::new(
                    ErrorCode::IoError,
                    format!("failed creating annotations dir {}: {e}", parent.display()),
                    "Check workspace permissions.",
                )
            })?;
        }
        let json = serde_json::to_string_pretty(annotations).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed serializing annotations: {e}"),
                "Verify annotation text is valid UTF-8.",
            )
        })?;
        fs::write(&path, json).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed writing annotations {}: {e}", path.display()),
                "Verify disk space and write permissions.",
            )
        })
    }

    /// Parses offline P3 translation JSON or Markdown/TXT page sections into 0-based bilingual pages.
    pub fn import_bilingual_file(path: &Path) -> Result<BTreeMap<usize, String>, RlaError> {
        let raw = fs::read_to_string(path).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed reading bilingual file {}: {e}", path.display()),
                "Select a readable UTF-8 .json, .md, or .txt file.",
            )
        })?;
        let mut out = BTreeMap::new();
        if path
            .extension()
            .and_then(|e| e.to_str())
            .is_some_and(|e| e.eq_ignore_ascii_case("json"))
        {
            let val: serde_json::Value = serde_json::from_str(&raw).map_err(|e| {
                RlaError::new(
                    ErrorCode::InvalidInput,
                    format!("invalid JSON translation file: {e}"),
                    "Provide a valid JSON array or object with pages[].",
                )
            })?;
            let entries = val
                .get("pages")
                .and_then(|p| p.as_array())
                .or_else(|| val.as_array());
            if let Some(items) = entries {
                for (fallback_idx, item) in items.iter().enumerate() {
                    let page_idx = item
                        .get("page_number")
                        .or_else(|| item.get("page"))
                        .and_then(|n| n.as_u64())
                        .map(|n| n.saturating_sub(1) as usize)
                        .unwrap_or(fallback_idx);
                    let text = item
                        .get("translated_text")
                        .or_else(|| item.get("translation"))
                        .or_else(|| item.get("zh"))
                        .or_else(|| item.get("text"))
                        .and_then(|s| s.as_str())
                        .unwrap_or("")
                        .trim()
                        .to_string();
                    if !text.is_empty() {
                        out.insert(page_idx, text);
                    }
                }
            }
            if !out.is_empty() {
                return Ok(out);
            }
        }

        // Markdown / plain text fallback: split on "---" page dividers or put on page 0.
        let sections: Vec<&str> = raw
            .split("\n---\n")
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .collect();
        for (idx, sec) in sections.into_iter().enumerate() {
            out.insert(idx, sec.to_string());
        }
        if out.is_empty() && !raw.trim().is_empty() {
            out.insert(0, raw.trim().to_string());
        }
        Ok(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    #[test]
    fn gpui_controller_e2e_workflow() {
        let dir = TempDir::new().unwrap();
        let ws = dir.path().join("gpui-ws");

        let mut ctrl = GpuiController::open_or_init_dir(ws.clone()).unwrap();
        let snap = ctrl.snapshot().unwrap();
        assert_eq!(snap.categories.len(), 4);
        assert_eq!(snap.papers.len(), 8);
        assert!(snap.doctor.integrity_ok);
        assert_eq!(snap.doctor.schema_version, 1);

        let pdf_bytes = ctrl.read_pdf_bytes(&PaperId("p01".to_string())).unwrap();
        assert!(pdf_bytes.starts_with(b"%PDF-"));

        let updated = ctrl
            .update_handwritten_note(
                PaperId("p01".to_string()),
                "GpuiControllerUniquePhrase for verification".to_string(),
            )
            .unwrap();
        assert!(updated.handwritten_note.contains("GpuiControllerUniquePhrase"));

        let found = ctrl
            .search_papers("GpuiControllerUniquePhrase".to_string())
            .unwrap();
        assert_eq!(found.len(), 1);
        assert_eq!(found[0].id.0, "p01");

        let before_star = found[0].starred;
        let toggled = ctrl.toggle_starred(PaperId("p01".to_string())).unwrap();
        assert_ne!(toggled.starred, before_star);

        let proposals = ctrl.plan_inbox_classification().unwrap();
        assert!(!proposals.is_empty());
        let receipt = ctrl.apply_proposal(proposals[0].clone(), false).unwrap();
        assert!(receipt.verified);

        let after_apply = ctrl.search_papers("$in:inbox".to_string()).unwrap();
        assert!(after_apply.is_empty());

        ctrl.undo_operation(receipt.op_id).unwrap();
        let after_undo = ctrl.search_papers("$in:inbox".to_string()).unwrap();
        assert!(!after_undo.is_empty());

        let out_md = dir.path().join("export-note.md");
        let export_receipt = ctrl
            .export_notes_to_file(
                vec![PaperId("p01".to_string())],
                ExportFormat::Markdown,
                ExportOwnership::Merged,
                true,
                out_md.clone(),
            )
            .unwrap();
        assert!(export_receipt.byte_len > 0);
        assert!(
            fs::read_to_string(&out_md)
                .unwrap()
                .contains("GpuiControllerUniquePhrase")
        );

        let dup_err = ctrl
            .export_notes_to_file(
                vec![PaperId("p01".to_string())],
                ExportFormat::Markdown,
                ExportOwnership::Merged,
                true,
                out_md,
            )
            .unwrap_err();
        assert_eq!(dup_err.code, ErrorCode::TargetAlreadyExists);

        let doctor = ctrl.run_doctor().unwrap();
        assert!(doctor.integrity_ok);
        assert!(ws.join("logs").join("rla.jsonl").exists());
    }

    #[test]
    fn annotations_highlights_and_bilingual_pages_persist_without_touching_sqlite_schema() {
        let dir = TempDir::new().unwrap();
        let ws = dir.path().join("gpui-ann-ws");
        let mut ctrl = GpuiController::open_or_init_dir(ws).unwrap();

        let pid = PaperId("p01".to_string());
        let mut ann = ctrl.load_annotations(&pid).unwrap();
        assert!(ann.highlights.is_empty());

        ann.highlights.push(make_highlight(
            0,
            "Dynamic Axial Ligand Switching".to_string(),
            0,
            HighlightColor::Amber,
        ));
        ann.bilingual_pages
            .insert(0, "第 1 页中文译文：动态轴向配体调控单原子 Ni-N4 位点。".to_string());
        ctrl.save_annotations(&pid, &ann).unwrap();

        let reloaded = ctrl.load_annotations(&pid).unwrap();
        assert_eq!(reloaded.highlights.len(), 1);
        assert_eq!(reloaded.highlights[0].color, HighlightColor::Amber);
        assert!(reloaded.bilingual_pages[&0].contains("动态轴向配体"));

        let tr_json = dir.path().join("p3-translation.json");
        fs::write(
            &tr_json,
            r#"{"pages":[{"page_number":1,"translated_text":"P3第一页译文"},{"page_number":2,"translated_text":"P3第二页译文"}]}"#,
        )
        .unwrap();
        let imported = GpuiController::import_bilingual_file(&tr_json).unwrap();
        assert_eq!(imported.get(&0).map(String::as_str), Some("P3第一页译文"));
        assert_eq!(imported.get(&1).map(String::as_str), Some("P3第二页译文"));

        let doctor = ctrl.run_doctor().unwrap();
        assert!(doctor.integrity_ok);
        assert_eq!(doctor.schema_version, 1);
    }
}
