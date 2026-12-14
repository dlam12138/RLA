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
use crate::pdf_engine::ExtractedPdfMetadata;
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
            Self::Amber => "黄",
            Self::Sage => "绿",
            Self::Sky => "蓝",
            Self::Rose => "粉",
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
    #[serde(default)]
    pub note: String,
    pub created_at_utc: String,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct PaperMetadata {
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub title_zh: String,
    #[serde(default)]
    pub authors: String,
    #[serde(default)]
    pub venue: String,
    #[serde(default)]
    pub year: Option<u16>,
    #[serde(default)]
    pub doi: String,
    #[serde(default)]
    pub abstract_text: String,
    #[serde(default)]
    pub keywords: Vec<String>,
    #[serde(default)]
    pub language: String,
    #[serde(default)]
    pub source: String,
}

impl From<ExtractedPdfMetadata> for PaperMetadata {
    fn from(m: ExtractedPdfMetadata) -> Self {
        Self {
            title: m.title,
            title_zh: String::new(),
            authors: m.authors,
            venue: m.venue,
            year: m.year,
            doi: m.doi,
            abstract_text: m.abstract_text,
            keywords: m.keywords,
            language: m.language,
            source: m.source,
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct PaperAnnotations {
    #[serde(default)]
    pub highlights: Vec<PdfHighlight>,
    #[serde(default)]
    pub translated_pdf_path: Option<String>,
    #[serde(default)]
    pub metadata: Option<PaperMetadata>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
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

    pub fn read_pdf_path_bytes(path: &Path) -> Result<Vec<u8>, RlaError> {
        read_bounded_pdf_bytes(path)
    }

    /// Searches read-only beside `original_pdf` for a matching `pdf2zh` / `pdf2cn` translated PDF.
    pub fn find_sibling_translated_pdf(original_pdf: &Path) -> Option<PathBuf> {
        let dir = original_pdf.parent()?;
        let stem = original_pdf.file_stem()?.to_str()?;
        let orig_name = original_pdf.file_name().and_then(|s| s.to_str());

        let exact_candidates = [
            format!("{stem}.no_watermark.zh-CN.mono.pdf"),
            format!("{stem}.zh-CN.mono.pdf"),
            format!("{stem}-mono.pdf"),
            format!("{stem}.mono.pdf"),
            format!("{stem}.no_watermark.zh-CN.dual.pdf"),
            format!("{stem}.zh-CN.dual.pdf"),
            format!("{stem}-dual.pdf"),
            format!("{stem}.dual.pdf"),
            format!("{stem}_zh.pdf"),
            format!("{stem}.zh.pdf"),
        ];
        for cand in exact_candidates {
            let p = dir.join(cand);
            if p.is_file() {
                return Some(p);
            }
        }

        let entries = fs::read_dir(dir).ok()?;
        let mut fallback: Option<PathBuf> = None;
        for entry in entries.flatten() {
            let path = entry.path();
            if !path.is_file() {
                continue;
            }
            let Some(name) = path.file_name().and_then(|s| s.to_str()) else {
                continue;
            };
            if Some(name) == orig_name || !name.to_ascii_lowercase().ends_with(".pdf") {
                continue;
            }
            if !(name.starts_with(&format!("{stem}."))
                || name.starts_with(&format!("{stem}-"))
                || name.starts_with(&format!("{stem}_")))
            {
                continue;
            }
            let lower = name.to_ascii_lowercase();
            if lower.contains("mono")
                || lower.contains("dual")
                || lower.contains("zh-cn")
                || lower.contains("_zh")
                || lower.contains("bilingual")
            {
                fallback = Some(path);
                break;
            }
        }
        fallback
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

    /// Parses a Zotero/Jasminum snapshot JSON (`rla-zotero-item-snapshot-v1` or `item.data`)
    /// or standard CSL JSON into normalized `PaperMetadata`.
    pub fn import_jasminum_or_csl_json(path: &Path) -> Result<PaperMetadata, RlaError> {
        let file_meta = fs::metadata(path).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed inspecting JSON file {}: {e}", path.display()),
                "Verify the selected JSON file exists.",
            )
        })?;
        if file_meta.len() > 2 * 1024 * 1024 {
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                format!("JSON file {} exceeds 2 MiB limit", path.display()),
                "Select a bibliographic JSON file under 2 MiB.",
            ));
        }

        let raw = fs::read_to_string(path).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed reading JSON file {}: {e}", path.display()),
                "Select a readable UTF-8 .json file.",
            )
        })?;
        let val: serde_json::Value = serde_json::from_str(&raw).map_err(|e| {
            RlaError::new(
                ErrorCode::InvalidInput,
                format!("invalid Jasminum / CSL JSON file: {e}"),
                "Provide a valid Zotero snapshot or CSL JSON file.",
            )
        })?;

        let root_item = val
            .as_array()
            .and_then(|arr| arr.first())
            .unwrap_or(&val);
        let zotero_node = root_item
            .get("item")
            .and_then(|it| it.get("data").or(Some(it)))
            .or_else(|| root_item.get("data"))
            .unwrap_or(root_item);

        let is_zotero = zotero_node.get("publicationTitle").is_some()
            || zotero_node.get("creators").is_some()
            || zotero_node.get("abstractNote").is_some()
            || val.get("schema").and_then(|s| s.as_str()) == Some("rla-zotero-item-snapshot-v1");

        let meta = if is_zotero {
            parse_zotero_metadata(zotero_node)
        } else {
            parse_csl_metadata(root_item)
        };

        if meta.title.trim().is_empty() && meta.doi.trim().is_empty() {
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                "selected JSON contains neither title nor DOI",
                "Select a Jasminum snapshot JSON or CSL JSON with bibliographic fields.",
            ));
        }

        Ok(meta)
    }
}

fn contains_cjk(s: &str) -> bool {
    s.chars()
        .any(|c| matches!(c as u32, 0x4E00..=0x9FFF | 0x3400..=0x4DBF | 0xF900..=0xFAFF))
}

fn parse_year_digits(raw: &str) -> Option<u16> {
    let bytes = raw.as_bytes();
    if bytes.len() < 4 {
        return None;
    }
    for i in 0..=bytes.len() - 4 {
        if bytes[i..i + 4].iter().all(u8::is_ascii_digit)
            && let Ok(y) = raw[i..i + 4].parse::<u16>()
            && (1980..=2040).contains(&y)
        {
            return Some(y);
        }
    }
    None
}

fn format_person_name(first: &str, last: &str) -> String {
    let first = first.trim();
    let last = last.trim();
    if first.is_empty() {
        last.to_string()
    } else if last.is_empty() {
        first.to_string()
    } else if contains_cjk(first) || contains_cjk(last) {
        format!("{last}{first}")
    } else {
        format!("{first} {last}")
    }
}

fn json_str(v: &serde_json::Value, key: &str) -> String {
    v.get(key)
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .trim()
        .to_string()
}

fn parse_zotero_metadata(node: &serde_json::Value) -> PaperMetadata {
    let title = json_str(node, "title");
    let venue = {
        let pt = json_str(node, "publicationTitle");
        if !pt.is_empty() {
            pt
        } else {
            json_str(node, "conferenceName")
        }
    };
    let doi = json_str(node, "DOI");
    let language = json_str(node, "language");
    let abstract_text = json_str(node, "abstractNote");
    let year = parse_year_digits(&json_str(node, "date"));

    let authors = node
        .get("creators")
        .and_then(|c| c.as_array())
        .map(|arr| {
            arr.iter()
                .filter_map(|cr| {
                    let single = json_str(cr, "name");
                    if !single.is_empty() {
                        return Some(single);
                    }
                    let formatted = format_person_name(
                        cr.get("firstName").and_then(|x| x.as_str()).unwrap_or(""),
                        cr.get("lastName").and_then(|x| x.as_str()).unwrap_or(""),
                    );
                    (!formatted.is_empty()).then_some(formatted)
                })
                .collect::<Vec<_>>()
                .join(", ")
        })
        .unwrap_or_default();

    let keywords = node
        .get("tags")
        .and_then(|t| t.as_array())
        .map(|arr| {
            arr.iter()
                .filter_map(|tag| {
                    tag.as_str()
                        .map(str::trim)
                        .or_else(|| tag.get("tag").and_then(|x| x.as_str()).map(str::trim))
                        .filter(|s| !s.is_empty())
                        .map(str::to_string)
                })
                .take(8)
                .collect()
        })
        .unwrap_or_default();

    PaperMetadata {
        title,
        title_zh: String::new(),
        authors,
        venue,
        year,
        doi,
        abstract_text,
        keywords,
        language,
        source: "Jasminum / Zotero".to_string(),
    }
}

fn parse_csl_metadata(node: &serde_json::Value) -> PaperMetadata {
    let title = json_str(node, "title");
    let venue = match node.get("container-title") {
        Some(serde_json::Value::String(s)) => s.trim().to_string(),
        Some(serde_json::Value::Array(arr)) => arr
            .first()
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .trim()
            .to_string(),
        _ => String::new(),
    };
    let doi = {
        let d = json_str(node, "DOI");
        if !d.is_empty() { d } else { json_str(node, "doi") }
    };
    let language = json_str(node, "language");
    let abstract_text = json_str(node, "abstract");

    let year = node
        .get("issued")
        .and_then(|iss| iss.get("date-parts"))
        .and_then(|dp| dp.as_array())
        .and_then(|outer| outer.first())
        .and_then(|inner| inner.as_array())
        .and_then(|parts| parts.first())
        .and_then(|y| y.as_u64())
        .and_then(|y| u16::try_from(y).ok())
        .filter(|y| (1980..=2040).contains(y))
        .or_else(|| {
            node.get("issued")
                .and_then(|iss| iss.get("raw"))
                .and_then(|r| r.as_str())
                .and_then(parse_year_digits)
        });

    let authors = node
        .get("author")
        .and_then(|c| c.as_array())
        .map(|arr| {
            arr.iter()
                .filter_map(|cr| {
                    let lit = json_str(cr, "literal");
                    if !lit.is_empty() {
                        return Some(lit);
                    }
                    let formatted = format_person_name(
                        cr.get("given").and_then(|x| x.as_str()).unwrap_or(""),
                        cr.get("family").and_then(|x| x.as_str()).unwrap_or(""),
                    );
                    (!formatted.is_empty()).then_some(formatted)
                })
                .collect::<Vec<_>>()
                .join(", ")
        })
        .unwrap_or_default();

    let keywords = match node.get("keyword").or_else(|| node.get("keywords")) {
        Some(serde_json::Value::String(s)) => s
            .split(&[';', '；', ',', '，', '、'][..])
            .map(str::trim)
            .filter(|x| !x.is_empty())
            .take(8)
            .map(str::to_string)
            .collect(),
        Some(serde_json::Value::Array(arr)) => arr
            .iter()
            .filter_map(|x| x.as_str().map(str::trim))
            .filter(|x| !x.is_empty())
            .take(8)
            .map(str::to_string)
            .collect(),
        _ => Vec::new(),
    };

    PaperMetadata {
        title,
        title_zh: String::new(),
        authors,
        venue,
        year,
        doi,
        abstract_text,
        keywords,
        language,
        source: "Jasminum / Zotero".to_string(),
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
    fn annotations_highlights_notes_metadata_and_pdf2zh_siblings_persist() {
        let dir = TempDir::new().unwrap();
        let ws = dir.path().join("gpui-ann-ws");
        let mut ctrl = GpuiController::open_or_init_dir(ws).unwrap();

        let pid = PaperId("p01".to_string());
        let mut ann = ctrl.load_annotations(&pid).unwrap();
        assert!(ann.highlights.is_empty());

        let mut hl = make_highlight(
            0,
            "Dynamic Axial Ligand Switching".to_string(),
            0,
            HighlightColor::Amber,
        );
        hl.note = "关键催化机理句段".to_string();
        ann.highlights.push(hl);
        ann.translated_pdf_path = Some("E:\\tmp\\p01.zh-CN.mono.pdf".to_string());
        ann.metadata = Some(PaperMetadata {
            title: "Dynamic Axial Ligand Switching".to_string(),
            venue: "Nature Catalysis".to_string(),
            year: Some(2025),
            doi: "10.1038/s41929-025-00001-0".to_string(),
            source: "PDF 自动识别".to_string(),
            ..Default::default()
        });
        ctrl.save_annotations(&pid, &ann).unwrap();

        let mut reloaded = ctrl.load_annotations(&pid).unwrap();
        assert_eq!(reloaded.highlights.len(), 1);
        assert_eq!(reloaded.highlights[0].color, HighlightColor::Amber);
        assert_eq!(reloaded.highlights[0].note, "关键催化机理句段");
        assert_eq!(
            reloaded.translated_pdf_path.as_deref(),
            Some("E:\\tmp\\p01.zh-CN.mono.pdf")
        );
        assert_eq!(
            reloaded.metadata.as_ref().map(|m| m.doi.as_str()),
            Some("10.1038/s41929-025-00001-0")
        );

        // Edit highlight note & recolor, then delete highlight.
        reloaded.highlights[0].color = HighlightColor::Sky;
        reloaded.highlights[0].note = "已更新标注".to_string();
        ctrl.save_annotations(&pid, &reloaded).unwrap();
        let edited = ctrl.load_annotations(&pid).unwrap();
        assert_eq!(edited.highlights[0].color, HighlightColor::Sky);
        assert_eq!(edited.highlights[0].note, "已更新标注");

        // Import Zotero / Jasminum item snapshot JSON.
        let zot_json = dir.path().join("jasminum-snapshot.json");
        fs::write(
            &zot_json,
            r#"{
              "schema": "rla-zotero-item-snapshot-v1",
              "item": {
                "data": {
                  "title": "中文合成论文",
                  "publicationTitle": "图书与情报",
                  "date": "2026-08-25",
                  "DOI": "10.5555/rla.synthetic",
                  "language": "zh-CN",
                  "abstractNote": "这是摘要正文",
                  "creators": [
                    {"firstName": "小明", "lastName": "张"},
                    {"name": "合成研究组"}
                  ],
                  "tags": [{"tag": "智能体"}, "知识组织"]
                }
              }
            }"#,
        )
        .unwrap();
        let zot_meta = GpuiController::import_jasminum_or_csl_json(&zot_json).unwrap();
        assert_eq!(zot_meta.title, "中文合成论文");
        assert_eq!(zot_meta.venue, "图书与情报");
        assert_eq!(zot_meta.year, Some(2026));
        assert_eq!(zot_meta.authors, "张小明, 合成研究组");
        assert_eq!(zot_meta.keywords, vec!["智能体", "知识组织"]);

        // Import CSL JSON array (Jasminum / Zotero export style).
        let csl_json = dir.path().join("synthetic-parent.csl.json");
        fs::write(
            &csl_json,
            r#"[{
              "title": "智能体驱动的情报工作变革：挑战、差距与推进方向",
              "container-title": "图书与情报",
              "author": [{"family": "仵轩"}, {"family": "李广建"}],
              "issued": {"date-parts": [[2026, 8, 25]]},
              "language": "zh-CN"
            }]"#,
        )
        .unwrap();
        let csl_meta = GpuiController::import_jasminum_or_csl_json(&csl_json).unwrap();
        assert_eq!(
            csl_meta.title,
            "智能体驱动的情报工作变革：挑战、差距与推进方向"
        );
        assert_eq!(csl_meta.authors, "仵轩, 李广建");
        assert_eq!(csl_meta.venue, "图书与情报");
        assert_eq!(csl_meta.year, Some(2026));

        // Sibling pdf2zh translated PDF detection.
        let sib_dir = dir.path().join("pdf2zh");
        fs::create_dir_all(&sib_dir).unwrap();
        let orig = sib_dir.join("paper.pdf");
        let trans = sib_dir.join("paper.no_watermark.zh-CN.mono.pdf");
        fs::write(&orig, b"%PDF-1.4\n").unwrap();
        fs::write(&trans, b"%PDF-1.4\n").unwrap();
        assert_eq!(
            GpuiController::find_sibling_translated_pdf(&orig).as_deref(),
            Some(trans.as_path())
        );

        let doctor = ctrl.run_doctor().unwrap();
        assert!(doctor.integrity_ok);
        assert_eq!(doctor.schema_version, 1);
    }
}
