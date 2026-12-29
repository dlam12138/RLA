//! Tauri 2 desktop host binding typed IPC commands directly to the headless `rla-app` facade.
//!
//! Zero localhost HTTP server is started; all frontend-to-Rust calls flow through Tauri IPC.

mod acp;
mod acp_bridge;
mod ai_http;
mod diagnostics;
mod gateway_probe;
mod literature_search;
mod models;
mod proc_util;
mod science_skills;
mod secrets;
mod translator;
mod tray_hibernation;
mod zotero;

use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use rla_app::{
    extract_pdf_metadata, read_bounded_pdf_bytes, seed_demo_library, write_sample_demo_pdf,
    AppCommand, AppEvent, WorkbenchApp,
};
use rla_domain::{
    compute_sha256_hex, AppPreferences, Category, CategoryId, ChatSessionSummary, CustomMediaMeta,
    DoctorStorageStatus, ErrorCode, ExportFormat, ExportOwnership, ExportReceipt, OpId, Paper,
    PaperId, PaperMetadataPatch, PdfHighlight, Proposal, ReadingActivityEntry, ReadingStatus,
    RlaError, StoredChatMessage, TaxonomyPolicy, TranslationJob, TranslationJobStatus,
};
use rla_gateway::ExecutionReceipt;
use rla_storage::{OpLogEntry, SqliteStorage, StoragePort};
use serde::{Deserialize, Serialize};
use tauri::{Emitter, Manager, State};
use tracing::{error, info};

fn current_utc_year() -> u16 {
    let Ok(dur) = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH) else {
        return 2026;
    };
    let z = (dur.as_secs() / 86_400) as i64 + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let m = mp + if mp < 10 { 3 } else { -9 };
    let year = y + i64::from(m <= 2);
    u16::try_from(year).unwrap_or(2026)
}

fn now_epoch_millis() -> u128 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0)
}

fn now_utc_iso_string() -> String {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let days = (secs / 86_400) as i64;
    let tod = secs % 86_400;
    let hh = tod / 3_600;
    let mm = (tod % 3_600) / 60;
    let ss = tod % 60;
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = mp + if mp < 10 { 3 } else { -9 };
    let year = y + i64::from(m <= 2);
    format!("{year:04}-{m:02}-{d:02}T{hh:02}:{mm:02}:{ss:02}Z")
}

const DB_FILENAME: &str = "rla.sqlite3";
const MAX_MEDIA_BYTES: u64 = 32 * 1024 * 1024;

pub const DEFAULT_PROJECT_SUBFOLDER: &str = "RLA";
const ACTIVE_WORKSPACE_FILE: &str = "active-workspace.json";

#[derive(Debug, Clone, Serialize, Deserialize)]
struct ActiveWorkspacePointer {
    workspace_dir: String,
}

fn non_empty_path(raw: Option<&str>) -> Option<PathBuf> {
    raw.map(str::trim)
        .filter(|s| !s.is_empty())
        .map(PathBuf::from)
}

pub fn resolve_documents_workspace_from_hints(
    explicit_override: Option<&str>,
    doc_dir_hint: Option<PathBuf>,
    userprofile: Option<&str>,
    home: Option<&str>,
    local_app: Option<&str>,
) -> PathBuf {
    if let Some(explicit) = non_empty_path(explicit_override) {
        return explicit;
    }
    if let Some(doc_dir) = doc_dir_hint {
        if !doc_dir.as_os_str().is_empty() {
            return doc_dir.join(DEFAULT_PROJECT_SUBFOLDER);
        }
    }
    if cfg!(target_os = "windows") {
        if let Some(profile) = non_empty_path(userprofile) {
            return profile.join("Documents").join(DEFAULT_PROJECT_SUBFOLDER);
        }
    }
    if let Some(home_dir) = non_empty_path(home) {
        return home_dir.join("Documents").join(DEFAULT_PROJECT_SUBFOLDER);
    }
    if let Some(profile) = non_empty_path(userprofile) {
        return profile.join("Documents").join(DEFAULT_PROJECT_SUBFOLDER);
    }
    if let Some(local_dir) = non_empty_path(local_app) {
        return local_dir.join(DEFAULT_PROJECT_SUBFOLDER);
    }
    std::env::temp_dir().join("rla-workbench-v2")
}

pub fn default_documents_workspace_dir(doc_dir_hint: Option<PathBuf>) -> PathBuf {
    let explicit = std::env::var("RLA_WORKSPACE_DIR").ok();
    let userprofile = std::env::var("USERPROFILE").ok();
    let home = std::env::var("HOME").ok();
    let local_app = std::env::var("LOCALAPPDATA").ok();
    resolve_documents_workspace_from_hints(
        explicit.as_deref(),
        doc_dir_hint,
        userprofile.as_deref(),
        home.as_deref(),
        local_app.as_deref(),
    )
}

pub fn default_workspace_dir() -> PathBuf {
    default_documents_workspace_dir(None)
}

pub fn default_app_config_dir(app_data_hint: Option<PathBuf>) -> PathBuf {
    if let Ok(explicit) = std::env::var("RLA_APP_CONFIG_DIR") {
        let trimmed = explicit.trim();
        if !trimmed.is_empty() {
            return PathBuf::from(trimmed);
        }
    }
    if let Some(hint) = app_data_hint {
        if !hint.as_os_str().is_empty() {
            return hint;
        }
    }
    if let Ok(local_app) = std::env::var("LOCALAPPDATA") {
        let trimmed = local_app.trim();
        if !trimmed.is_empty() {
            return PathBuf::from(trimmed).join("RLA").join("desktop-config");
        }
    }
    if let Ok(home) = std::env::var("HOME") {
        let trimmed = home.trim();
        if !trimmed.is_empty() {
            return PathBuf::from(trimmed).join(".config").join("rla-desktop");
        }
    }
    std::env::temp_dir().join("rla-desktop-config")
}

pub fn sanitize_subfolder_name(raw: Option<&str>) -> String {
    let cleaned: String = raw
        .unwrap_or(DEFAULT_PROJECT_SUBFOLDER)
        .trim()
        .chars()
        .filter(|ch| {
            !ch.is_control()
                && !matches!(ch, '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*')
        })
        .collect();
    let trimmed = cleaned.trim_matches(|ch: char| ch == '.' || ch.is_whitespace());
    if trimmed.is_empty() || trimmed == "." || trimmed == ".." {
        DEFAULT_PROJECT_SUBFOLDER.to_string()
    } else {
        trimmed.to_string()
    }
}

pub fn resolve_switch_workspace_dir(
    selected_dir: &std::path::Path,
    create_subfolder: bool,
    subfolder_name: Option<&str>,
) -> PathBuf {
    if selected_dir.join(DB_FILENAME).exists() || !create_subfolder {
        return selected_dir.to_path_buf();
    }
    let folder = sanitize_subfolder_name(subfolder_name);
    let already_named_match = selected_dir
        .file_name()
        .and_then(|name| name.to_str())
        .is_some_and(|name| name.eq_ignore_ascii_case(&folder));
    if already_named_match {
        selected_dir.to_path_buf()
    } else {
        selected_dir.join(folder)
    }
}

pub fn load_active_workspace_pointer(config_dir: &std::path::Path) -> Option<PathBuf> {
    let path = config_dir.join(ACTIVE_WORKSPACE_FILE);
    let raw = fs::read_to_string(path).ok()?;
    let ptr: ActiveWorkspacePointer = serde_json::from_str(&raw).ok()?;
    let trimmed = ptr.workspace_dir.trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(PathBuf::from(trimmed))
    }
}

pub fn save_active_workspace_pointer(
    config_dir: &std::path::Path,
    workspace_dir: &std::path::Path,
) -> Result<(), RlaError> {
    fs::create_dir_all(config_dir).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("failed creating config dir {}: {e}", config_dir.display()),
            "Verify write permissions on local application data directory.",
        )
    })?;
    let payload = ActiveWorkspacePointer {
        workspace_dir: workspace_dir.display().to_string(),
    };
    let json = serde_json::to_string_pretty(&payload).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("failed serializing workspace pointer: {e}"),
            "Retry workspace selection.",
        )
    })?;
    fs::write(config_dir.join(ACTIVE_WORKSPACE_FILE), json).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("failed writing active workspace pointer: {e}"),
            "Verify disk space and permissions.",
        )
    })
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WorkspaceSnapshotDto {
    pub workspace_dir: String,
    pub default_workspace_dir: String,
    pub categories: Vec<Category>,
    pub papers: Vec<Paper>,
    pub highlights: Vec<PdfHighlight>,
    pub reading_activity: Vec<ReadingActivityEntry>,
    pub preferences: AppPreferences,
    pub translation_jobs: Vec<TranslationJob>,
    pub op_logs: Vec<OpLogEntry>,
    pub doctor: DoctorStorageStatus,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct UpgradeWorkspaceResultDto {
    pub backup_path: String,
    pub snapshot: WorkspaceSnapshotDto,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExecutionReceiptDto {
    pub op_id: OpId,
    pub plan_digest_hex: String,
    pub verified: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AiAnswerDto {
    pub answer: String,
    pub cited_papers: Vec<PaperId>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HttpAnswerDto {
    pub answer: String,
    #[serde(default)]
    pub thought_summary: String,
    pub cited_papers: Vec<PaperId>,
    #[serde(default)]
    pub model_id: String,
    #[serde(default)]
    pub cancelled: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExportPreviewDto {
    pub content: String,
    pub receipt: ExportReceipt,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ZoteroImportReceiptDto {
    pub op_id: String,
    pub imported_categories: usize,
    pub imported_papers: usize,
    pub copied_pdfs: usize,
    pub warnings: Vec<String>,
    pub snapshot: WorkspaceSnapshotDto,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TranslatePaperResultDto {
    pub job: TranslationJob,
    pub paper: Paper,
}

pub struct DesktopController {
    pub workspace_dir: PathBuf,
    pub default_workspace_dir: PathBuf,
    pub config_dir: Option<PathBuf>,
    pub app: WorkbenchApp<SqliteStorage>,
}

impl DesktopController {
    pub fn open_or_init_dir(workspace_dir: PathBuf) -> Result<Self, RlaError> {
        Self::open_or_init_with_paths(workspace_dir, default_workspace_dir(), None)
    }

    pub fn open_or_init_with_paths(
        workspace_dir: PathBuf,
        default_workspace_dir: PathBuf,
        config_dir: Option<PathBuf>,
    ) -> Result<Self, RlaError> {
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
            let storage = SqliteStorage::init_new(&db_path, "rla-desktop-workbench")?;
            let mut app = WorkbenchApp::new(storage);
            app.dispatch(AppCommand::EnsureBaseInboxCategory)?;
            app
        };

        let diag_enabled = app
            .storage
            .get_preferences()
            .map(|p| p.diagnostic_session_logging)
            .unwrap_or(true);
        diagnostics::init_workspace_session_diagnostics(&workspace_dir, diag_enabled)?;
        info!(workspace = %workspace_dir.display(), "desktop workbench initialized");
        Ok(Self {
            workspace_dir,
            default_workspace_dir,
            config_dir,
            app,
        })
    }

    pub fn snapshot(&mut self) -> Result<WorkspaceSnapshotDto, RlaError> {
        let categories = match self.app.dispatch(AppCommand::ListCategories)?.into_iter().next() {
            Some(AppEvent::CategoriesListed(c)) => c,
            _ => Vec::new(),
        };
        let papers = match self.app.dispatch(AppCommand::ListPapers)?.into_iter().next() {
            Some(AppEvent::PapersListed(p)) => p,
            _ => Vec::new(),
        };
        let highlights = match self
            .app
            .dispatch(AppCommand::ListHighlights { paper_id: None })?
            .into_iter()
            .next()
        {
            Some(AppEvent::HighlightsListed(h)) => h,
            _ => Vec::new(),
        };
        let reading_activity = match self
            .app
            .dispatch(AppCommand::ListReadingActivity)?
            .into_iter()
            .next()
        {
            Some(AppEvent::ReadingActivityListed(a)) => a,
            _ => Vec::new(),
        };
        let preferences = match self
            .app
            .dispatch(AppCommand::GetPreferences)?
            .into_iter()
            .next()
        {
            Some(AppEvent::PreferencesLoaded(p)) => *p,
            _ => AppPreferences::default(),
        };
        let translation_jobs = match self
            .app
            .dispatch(AppCommand::ListTranslationJobs)?
            .into_iter()
            .next()
        {
            Some(AppEvent::TranslationJobsListed(j)) => j,
            _ => Vec::new(),
        };
        let op_logs = match self.app.dispatch(AppCommand::ListOpLogs)?.into_iter().next() {
            Some(AppEvent::OpLogsListed(l)) => l,
            _ => Vec::new(),
        };
        let doctor = self.run_doctor()?;
        Ok(WorkspaceSnapshotDto {
            workspace_dir: self.workspace_dir.display().to_string(),
            default_workspace_dir: self.default_workspace_dir.display().to_string(),
            categories,
            papers,
            highlights,
            reading_activity,
            preferences,
            translation_jobs,
            op_logs,
            doctor,
        })
    }

    pub fn switch_workspace(&mut self, new_dir: PathBuf) -> Result<WorkspaceSnapshotDto, RlaError> {
        let mut next = Self::open_or_init_with_paths(
            new_dir.clone(),
            self.default_workspace_dir.clone(),
            self.config_dir.clone(),
        )?;
        if let Some(config_dir) = &self.config_dir {
            save_active_workspace_pointer(config_dir, &new_dir)?;
        }
        let snap = next.snapshot()?;
        *self = next;
        Ok(snap)
    }

    pub fn upgrade_workspace_v1_to_v2(
        &mut self,
        workspace_dir: PathBuf,
    ) -> Result<UpgradeWorkspaceResultDto, RlaError> {
        let db_path = workspace_dir.join(DB_FILENAME);
        let backup_path = SqliteStorage::backup_and_upgrade_v1_to_v2(&db_path)?;
        let snapshot = self.switch_workspace(workspace_dir)?;
        Ok(UpgradeWorkspaceResultDto {
            backup_path: backup_path.display().to_string(),
            snapshot,
        })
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
                "Retry the action.",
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
                "Retry the action.",
            )),
        }
    }

    pub fn toggle_in_reading(&mut self, paper_id: PaperId) -> Result<Paper, RlaError> {
        match self
            .app
            .dispatch(AppCommand::ToggleInReading { paper_id })?
            .into_iter()
            .next()
        {
            Some(AppEvent::PaperUpdated(p)) => Ok(p),
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from toggle_in_reading",
                "Retry the action.",
            )),
        }
    }

    pub fn toggle_in_deep_read(&mut self, paper_id: PaperId) -> Result<Paper, RlaError> {
        match self
            .app
            .dispatch(AppCommand::ToggleInDeepRead { paper_id })?
            .into_iter()
            .next()
        {
            Some(AppEvent::PaperUpdated(p)) => Ok(p),
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from toggle_in_deep_read",
                "Retry the action.",
            )),
        }
    }
}

struct PreparedLocalImport {
    short: String,
    fallback_title: String,
    dest_pdf: PathBuf,
    extracted: rla_app::ExtractedPdfMetadata,
}

const MAX_DEST_PDF_STEM_CHARS: usize = 72;

fn prepare_local_paper_import(
    workspace_dir: &Path,
    source_pdf_path: &Path,
) -> Result<PreparedLocalImport, RlaError> {
    let bytes = read_bounded_pdf_bytes(source_pdf_path)?;
    let sha = compute_sha256_hex(&bytes);
    let short = sha[..10].to_string();
    let raw_stem = source_pdf_path
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("imported-paper");
    let safe_stem: String = raw_stem
        .chars()
        .map(|c| {
            if c.is_alphanumeric() || matches!(c, '-' | '_' | ' ') {
                c
            } else {
                '_'
            }
        })
        .collect();
    let safe_stem = safe_stem.trim().trim_matches('_');
    let fallback_title = if safe_stem.is_empty() {
        format!("导入文献 {short}")
    } else {
        safe_stem.to_string()
    };

    let bounded_stem: String = fallback_title
        .replace(' ', "_")
        .chars()
        .take(MAX_DEST_PDF_STEM_CHARS)
        .collect();
    let bounded_stem = bounded_stem.trim_end_matches(['_', '-', '.']);
    let dest_stem = if bounded_stem.is_empty() {
        "paper"
    } else {
        bounded_stem
    };

    let pdfs_dir = workspace_dir.join("pdfs");
    fs::create_dir_all(&pdfs_dir).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("failed creating pdfs directory: {e}"),
            "Check workspace write permissions.",
        )
    })?;
    let dest_pdf = pdfs_dir.join(format!("{short}-{dest_stem}.pdf"));
    let needs_write = match fs::metadata(&dest_pdf) {
        Ok(meta) => meta.len() != bytes.len() as u64,
        Err(_) => true,
    };
    if needs_write {
        let tmp_pdf = pdfs_dir.join(format!("{short}-{dest_stem}.{}.tmp", std::process::id()));
        let write_result = (|| -> std::io::Result<()> {
            let mut file = OpenOptions::new()
                .write(true)
                .create(true)
                .truncate(true)
                .open(&tmp_pdf)?;
            file.write_all(&bytes)?;
            file.sync_all()?;
            drop(file);
            if fs::rename(&tmp_pdf, &dest_pdf).is_err() {
                fs::write(&dest_pdf, &bytes)?;
                let _ = fs::remove_file(&tmp_pdf);
            }
            Ok(())
        })();
        if let Err(e) = write_result {
            let _ = fs::remove_file(&tmp_pdf);
            return Err(RlaError::new(
                ErrorCode::IoError,
                format!("failed writing PDF copy {}: {e}", dest_pdf.display()),
                "Verify workspace storage health and disk space.",
            ));
        }
    }

    let extracted = extract_pdf_metadata(&bytes);
    Ok(PreparedLocalImport {
        short,
        fallback_title,
        dest_pdf,
        extracted,
    })
}

impl DesktopController {
    fn finalize_local_paper_import(
        &mut self,
        prepared: PreparedLocalImport,
    ) -> Result<Paper, RlaError> {
        let existing = self.app.storage.list_papers()?;
        let mut paper_id = format!("p-{}", prepared.short);
        let mut suffix = 1usize;
        while existing.iter().any(|p| p.id.0 == paper_id) {
            paper_id = format!("p-{}-{suffix}", prepared.short);
            suffix += 1;
        }

        let extracted = prepared.extracted;
        let title = if !extracted.title.is_empty() {
            extracted.title
        } else {
            prepared.fallback_title
        };
        let authors = if !extracted.authors.is_empty() {
            extracted.authors
        } else {
            "本地导入 · 待提取作者".to_string()
        };
        let venue = if !extracted.venue.is_empty() {
            extracted.venue
        } else {
            "Local PDF".to_string()
        };
        let year = extracted.year.unwrap_or_else(current_utc_year);
        let abstract_text = if !extracted.abstract_text.is_empty() {
            extracted.abstract_text
        } else {
            "通过本机 PDF 对话框导入到「待整理」列表。".to_string()
        };

        let paper = Paper {
            id: PaperId(paper_id),
            title: title.clone(),
            title_zh: title,
            authors,
            venue,
            year,
            doi: extracted.doi,
            url: String::new(),
            categories: vec![CategoryId("inbox".to_string())],
            tags: vec!["待分类".to_string()],
            reading: ReadingStatus::Unread,
            reading_confirmed_at: None,
            starred: false,
            in_reading: false,
            in_deep_read: false,
            pdf_path: Some(prepared.dest_pdf.to_string_lossy().into_owned()),
            translated_pdf_path: None,
            abstract_text,
            keywords: extracted.keywords,
            handwritten_note: String::new(),
            evidence: Vec::new(),
        };
        let created_id = paper.id.clone();
        self.app.dispatch(AppCommand::ImportPaper {
            paper: Box::new(paper),
        })?;
        self.app.storage.get_paper(&created_id)
    }
}

impl DesktopController {
    pub fn import_local_paper(&mut self, source_pdf_path: PathBuf) -> Result<Paper, RlaError> {
        let prepared = prepare_local_paper_import(&self.workspace_dir, &source_pdf_path)?;
        self.finalize_local_paper_import(prepared)
    }

    pub fn update_paper_metadata(
        &mut self,
        paper_id: PaperId,
        patch: PaperMetadataPatch,
    ) -> Result<Paper, RlaError> {
        match self
            .app
            .dispatch(AppCommand::UpdatePaperMetadata { paper_id, patch })?
            .into_iter()
            .next()
        {
            Some(AppEvent::PaperUpdated(p)) => Ok(p),
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from update_paper_metadata",
                "Retry saving metadata.",
            )),
        }
    }

    pub fn upsert_highlight(&mut self, highlight: PdfHighlight) -> Result<PdfHighlight, RlaError> {
        match self
            .app
            .dispatch(AppCommand::UpsertHighlight { highlight })?
            .into_iter()
            .next()
        {
            Some(AppEvent::HighlightUpdated(hl)) => Ok(hl),
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from upsert_highlight",
                "Retry saving highlight.",
            )),
        }
    }

    pub fn delete_highlight(&mut self, highlight_id: String) -> Result<(), RlaError> {
        self.app
            .dispatch(AppCommand::DeleteHighlight { highlight_id })?;
        Ok(())
    }

    pub fn record_reading_activity(
        &mut self,
        date_ymd: String,
        add_minutes: u32,
        paper_id: Option<PaperId>,
        add_annotations: u32,
    ) -> Result<ReadingActivityEntry, RlaError> {
        match self
            .app
            .dispatch(AppCommand::RecordReadingActivity {
                date_ymd,
                add_minutes,
                paper_id,
                add_annotations,
            })?
            .into_iter()
            .next()
        {
            Some(AppEvent::ReadingActivityUpdated(entry)) => Ok(entry),
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from record_reading_activity",
                "Retry saving activity.",
            )),
        }
    }

    pub fn save_preferences(&mut self, preferences: AppPreferences) -> Result<AppPreferences, RlaError> {
        match self
            .app
            .dispatch(AppCommand::SavePreferences {
                preferences: Box::new(preferences),
            })?
            .into_iter()
            .next()
        {
            Some(AppEvent::PreferencesLoaded(saved)) => {
                diagnostics::SessionDiagnostics::global()
                    .set_enabled(saved.diagnostic_session_logging);
                Ok(*saved)
            }
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from save_preferences",
                "Retry saving preferences.",
            )),
        }
    }

    pub fn import_custom_media(&mut self, source_path: PathBuf) -> Result<CustomMediaMeta, RlaError> {
        let meta_fs = fs::symlink_metadata(&source_path).map_err(|e| {
            RlaError::new(
                ErrorCode::NotFound,
                format!("unable to stat media {}: {e}", source_path.display()),
                "Choose an existing image or video file.",
            )
        })?;
        if meta_fs.file_type().is_symlink() || !meta_fs.is_file() {
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                "custom media must be a regular non-symlink file",
                "Select an ordinary image or MP4/WebM file.",
            ));
        }
        if meta_fs.len() > MAX_MEDIA_BYTES {
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                format!("custom media exceeds 32 MiB limit ({} bytes)", meta_fs.len()),
                "Choose a smaller background image or video.",
            ));
        }

        let ext = source_path
            .extension()
            .and_then(|s| s.to_str())
            .unwrap_or("")
            .to_lowercase();
        let (media_type, mime_type) = match ext.as_str() {
            "png" => ("image", "image/png"),
            "jpg" | "jpeg" => ("image", "image/jpeg"),
            "webp" => ("image", "image/webp"),
            "gif" => ("image", "image/gif"),
            "mp4" => ("video", "video/mp4"),
            "webm" => ("video", "video/webm"),
            _ => {
                return Err(RlaError::new(
                    ErrorCode::InvalidInput,
                    format!("unsupported custom media format '.{ext}'"),
                    "Use PNG, JPG, WEBP, GIF, MP4, or WebM.",
                ));
            }
        };

        let bytes = fs::read(&source_path).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed reading media {}: {e}", source_path.display()),
                "Verify file read permissions.",
            )
        })?;
        if bytes.len() as u64 > MAX_MEDIA_BYTES {
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                "custom media exceeds 32 MiB limit",
                "Choose a smaller file.",
            ));
        }

        let sha = compute_sha256_hex(&bytes);
        let media_dir = self.workspace_dir.join("media");
        fs::create_dir_all(&media_dir).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed creating media directory: {e}"),
                "Verify workspace write permissions.",
            )
        })?;
        let dest = media_dir.join(format!("{sha}.{ext}"));
        if !dest.exists() {
            let mut file = OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(&dest)
                .map_err(|e| {
                    RlaError::new(
                        ErrorCode::IoError,
                        format!("failed creating media copy: {e}"),
                        "Check workspace permissions.",
                    )
                })?;
            file.write_all(&bytes).map_err(|e| {
                RlaError::new(
                    ErrorCode::IoError,
                    format!("failed writing media copy: {e}"),
                    "Check disk space.",
                )
            })?;
            file.sync_all().map_err(|e| {
                RlaError::new(
                    ErrorCode::IoError,
                    format!("failed syncing media copy: {e}"),
                    "Verify storage device health.",
                )
            })?;
        }

        let media_name = source_path
            .file_name()
            .and_then(|s| s.to_str())
            .unwrap_or("custom-media")
            .to_string();
        let meta = CustomMediaMeta {
            media_hash: sha,
            media_name,
            media_type: media_type.to_string(),
            mime_type: mime_type.to_string(),
            byte_len: bytes.len() as u64,
        };
        self.app.storage.upsert_media_asset(&meta)?;
        Ok(meta)
    }

    pub fn read_custom_media_bytes(&self, media_hash: &str) -> Result<Vec<u8>, RlaError> {
        if media_hash.len() != 64 || !media_hash.chars().all(|c| c.is_ascii_hexdigit()) {
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                "invalid media SHA-256 hash",
                "Re-import the custom background media.",
            ));
        }
        let meta = self
            .app
            .storage
            .get_media_asset(media_hash)?
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::NotFound,
                    format!("custom media '{media_hash}' not registered"),
                    "Re-import the background file from Settings.",
                )
            })?;
        let ext = match meta.mime_type.as_str() {
            "image/png" => "png",
            "image/jpeg" => "jpg",
            "image/webp" => "webp",
            "image/gif" => "gif",
            "video/mp4" => "mp4",
            "video/webm" => "webm",
            _ => {
                return Err(RlaError::new(
                    ErrorCode::InvalidInput,
                    "unsupported stored media mime type",
                    "Re-import custom media.",
                ));
            }
        };
        let path = self.workspace_dir.join("media").join(format!("{media_hash}.{ext}"));
        let bytes = fs::read(&path).map_err(|e| {
            RlaError::new(
                ErrorCode::NotFound,
                format!("unable to read stored media {}: {e}", path.display()),
                "Re-import background media from Settings.",
            )
        })?;
        if compute_sha256_hex(&bytes) != media_hash {
            return Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "custom media integrity check failed",
                "Re-import custom background media.",
            ));
        }
        Ok(bytes)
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
                "Retry saving the note.",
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
                "Retry attaching PDF.",
            )),
        }
    }

    pub fn read_pdf_bytes(&self, paper_id: &PaperId) -> Result<Vec<u8>, RlaError> {
        let paper = self.app.storage.get_paper(paper_id)?;
        let path_str = paper.pdf_path.ok_or_else(|| {
            RlaError::new(
                ErrorCode::NotFound,
                format!("paper {} has no attached local PDF", paper_id.0),
                "Click Attach Local PDF to select a local PDF file for this paper.",
            )
        })?;
        read_bounded_pdf_bytes(Path::new(&path_str))
    }

    pub fn load_demo_data(&mut self) -> Result<WorkspaceSnapshotDto, RlaError> {
        let (categories, mut papers) = seed_demo_library();
        let sample_pdf = self.workspace_dir.join("pdfs").join("p01-sample.pdf");
        if !sample_pdf.exists() {
            if let Some(parent) = sample_pdf.parent() {
                fs::create_dir_all(parent).map_err(|e| {
                    RlaError::new(
                        ErrorCode::IoError,
                        format!("failed creating pdfs dir {}: {e}", parent.display()),
                        "Verify workspace write permissions.",
                    )
                })?;
            }
            write_sample_demo_pdf(&sample_pdf)?;
        }
        if let Some(p01) = papers.iter_mut().find(|p| p.id.0 == "p01") {
            p01.pdf_path = Some(sample_pdf.to_string_lossy().into_owned());
        }
        self.app.dispatch(AppCommand::BatchImport {
            title: "载入 8 篇示例文献与 6 个专题".to_string(),
            summary: "载入 2 页样例 PDF 与测试文献（支持在操作历史一键撤销）。".to_string(),
            categories,
            papers,
        })?;
        self.snapshot()
    }

    pub fn attach_translated_pdf(
        &mut self,
        paper_id: PaperId,
        pdf_path: PathBuf,
    ) -> Result<Paper, RlaError> {
        match self
            .app
            .dispatch(AppCommand::AttachTranslatedPdf { paper_id, pdf_path })?
            .into_iter()
            .next()
        {
            Some(AppEvent::PaperUpdated(p)) => Ok(p),
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from attach_translated_pdf",
                "Retry attaching translated PDF.",
            )),
        }
    }

    pub fn read_translated_pdf_bytes(&self, paper_id: &PaperId) -> Result<Vec<u8>, RlaError> {
        let paper = self.app.storage.get_paper(paper_id)?;
        if let Some(path_str) = paper.translated_pdf_path {
            return read_bounded_pdf_bytes(Path::new(&path_str));
        }
        let prefs = self.app.storage.get_preferences()?;
        if prefs.translator_config.auto_detect_sibling {
            if let Some(orig) = paper.pdf_path {
                if let Some(sibling) = translator::find_sibling_translated_pdf(Path::new(&orig)) {
                    return read_bounded_pdf_bytes(&sibling);
                }
            }
        }
        Err(RlaError::new(
            ErrorCode::NotFound,
            format!("文献 {} 尚未生成或关联译文 PDF", paper_id.0),
            "点击「立即翻译此文」或「关联已有译文 PDF」。",
        ))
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
    ) -> Result<ExecutionReceiptDto, RlaError> {
        match self
            .app
            .dispatch(AppCommand::ApplyProposal {
                proposal: Box::new(proposal),
                explicit_outbound_confirmed,
            })?
            .into_iter()
            .next()
        {
            Some(AppEvent::ProposalApplied(ExecutionReceipt {
                op_id,
                plan_digest_hex,
                verified,
            })) => Ok(ExecutionReceiptDto {
                op_id,
                plan_digest_hex,
                verified,
            }),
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
    ) -> Result<AiAnswerDto, RlaError> {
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
            }) => Ok(AiAnswerDto {
                answer,
                cited_papers,
            }),
            _ => Err(RlaError::new(
                ErrorCode::InvalidInput,
                "unexpected response from ask_ai_grounded",
                "Retry question.",
            )),
        }
    }

    pub fn preview_export(
        &mut self,
        paper_ids: Vec<PaperId>,
        format: ExportFormat,
        ownership: ExportOwnership,
        obsidian_links: bool,
    ) -> Result<ExportPreviewDto, RlaError> {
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
            }) => Ok(ExportPreviewDto { content, receipt }),
            _ => Err(RlaError::new(
                ErrorCode::InvalidInput,
                "unexpected response from preview_export",
                "Retry export preview.",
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
                "Retry export to a new filename.",
            )),
        }
    }

    pub fn run_doctor(&mut self) -> Result<DoctorStorageStatus, RlaError> {
        match self
            .app
            .dispatch(AppCommand::RunDoctor)?
            .into_iter()
            .next()
        {
            Some(AppEvent::DoctorReport(doc)) => Ok(doc),
            _ => Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from run_doctor",
                "Inspect SQLite file.",
            )),
        }
    }
}

pub struct ManagedWorkbench(pub Mutex<DesktopController>);
pub struct ManagedAcp(pub Arc<acp::AcpSessionManager>);
pub struct ManagedSidecarInstaller(pub Arc<translator::SidecarInstallManager>);
pub struct ManagedTranslator(pub Arc<translator::TranslationRunManager>);
pub struct ManagedTrayHibernation(pub Arc<tray_hibernation::TrayHibernationController>);
pub struct ManagedSingleInstance(pub Arc<tray_hibernation::SingleInstanceGuard>);
pub struct ManagedUiSession(pub Arc<tray_hibernation::UiSessionStore>);
pub struct ManagedHttpCancel(pub Arc<ai_http::HttpStreamCancelRegistry>);

fn err_str(err: RlaError) -> String {
    error!(code = ?err.code, message = %err.message, "desktop command error");
    diagnostics::SessionDiagnostics::global().record(
        "app",
        "error",
        &err.message,
        Some(&format!("code={:?}", err.code)),
    );
    serde_json::to_string(&err).unwrap_or_else(|_| err.to_string())
}

fn lock_ctrl<'a>(
    state: &'a State<'a, ManagedWorkbench>,
) -> Result<std::sync::MutexGuard<'a, DesktopController>, String> {
    state.0.lock().map_err(|_| {
        err_str(RlaError::new(
            ErrorCode::StorageIntegrityError,
            "workbench mutex poisoned",
            "Restart RLA Desktop.",
        ))
    })
}

#[tauri::command]
fn get_workspace_snapshot(state: State<'_, ManagedWorkbench>) -> Result<WorkspaceSnapshotDto, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.snapshot().map_err(err_str)
}

#[tauri::command]
fn preview_workspace_target(
    workspace_dir: String,
    create_subfolder: Option<bool>,
    subfolder_name: Option<String>,
) -> Result<String, String> {
    let trimmed = workspace_dir.trim();
    if trimmed.is_empty() {
        return Err("工作区路径不能为空。".to_string());
    }
    let resolved = resolve_switch_workspace_dir(
        std::path::Path::new(trimmed),
        create_subfolder.unwrap_or(true),
        subfolder_name.as_deref(),
    );
    Ok(resolved.display().to_string())
}

#[tauri::command]
fn switch_workspace(
    app: tauri::AppHandle,
    state: State<'_, ManagedWorkbench>,
    acp_state: State<'_, ManagedAcp>,
    workspace_dir: String,
    create_subfolder: Option<bool>,
    subfolder_name: Option<String>,
) -> Result<WorkspaceSnapshotDto, String> {
    let trimmed = workspace_dir.trim();
    if trimmed.is_empty() {
        return Err("工作区路径不能为空。".to_string());
    }
    acp_state.0.reset_session();
    let mut ctrl = lock_ctrl(&state)?;
    let resolved = resolve_switch_workspace_dir(
        std::path::Path::new(trimmed),
        create_subfolder.unwrap_or(true),
        subfolder_name.as_deref(),
    );
    let snap = ctrl.switch_workspace(resolved).map_err(err_str)?;
    tray_hibernation::sync_close_to_tray(&app, snap.preferences.close_to_tray);
    Ok(snap)
}

#[tauri::command]
fn search_papers(
    state: State<'_, ManagedWorkbench>,
    query: String,
) -> Result<Vec<Paper>, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.search_papers(query).map_err(err_str)
}

#[tauri::command]
fn set_reading_status(
    state: State<'_, ManagedWorkbench>,
    paper_id: String,
    status: ReadingStatus,
) -> Result<Paper, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.set_reading_status(PaperId(paper_id), status).map_err(err_str)
}

#[tauri::command]
fn toggle_starred(
    state: State<'_, ManagedWorkbench>,
    paper_id: String,
) -> Result<Paper, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.toggle_starred(PaperId(paper_id)).map_err(err_str)
}

#[tauri::command]
fn toggle_in_reading(
    state: State<'_, ManagedWorkbench>,
    paper_id: String,
) -> Result<Paper, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.toggle_in_reading(PaperId(paper_id)).map_err(err_str)
}

#[tauri::command]
fn toggle_in_deep_read(
    state: State<'_, ManagedWorkbench>,
    paper_id: String,
) -> Result<Paper, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.toggle_in_deep_read(PaperId(paper_id)).map_err(err_str)
}

#[tauri::command]
async fn import_local_paper(
    state: State<'_, ManagedWorkbench>,
    pdf_path: String,
) -> Result<Paper, String> {
    let workspace_dir = {
        let ctrl = lock_ctrl(&state)?;
        ctrl.workspace_dir.clone()
    };
    let source_path = PathBuf::from(pdf_path);
    let prepared = tauri::async_runtime::spawn_blocking(move || {
        prepare_local_paper_import(&workspace_dir, &source_path)
    })
    .await
    .map_err(|e| {
        err_str(RlaError::new(
            ErrorCode::IoError,
            format!("导入 PDF 后台任务异常：{e}"),
            "Retry importing the PDF file.",
        ))
    })?
    .map_err(err_str)?;
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.finalize_local_paper_import(prepared).map_err(err_str)
}

#[tauri::command]
fn upsert_highlight(
    state: State<'_, ManagedWorkbench>,
    highlight: PdfHighlight,
) -> Result<PdfHighlight, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.upsert_highlight(highlight).map_err(err_str)
}

#[tauri::command]
fn delete_highlight(
    state: State<'_, ManagedWorkbench>,
    highlight_id: String,
) -> Result<(), String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.delete_highlight(highlight_id).map_err(err_str)
}

#[tauri::command]
fn record_reading_activity(
    state: State<'_, ManagedWorkbench>,
    date_ymd: String,
    add_minutes: u32,
    paper_id: Option<String>,
    add_annotations: u32,
) -> Result<ReadingActivityEntry, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.record_reading_activity(date_ymd, add_minutes, paper_id.map(PaperId), add_annotations)
        .map_err(err_str)
}

#[tauri::command]
fn save_preferences(
    app: tauri::AppHandle,
    state: State<'_, ManagedWorkbench>,
    preferences: AppPreferences,
) -> Result<AppPreferences, String> {
    let mut ctrl = lock_ctrl(&state)?;
    let saved = ctrl.save_preferences(preferences).map_err(err_str)?;
    tray_hibernation::sync_close_to_tray(&app, saved.close_to_tray);
    Ok(saved)
}

#[tauri::command]
fn import_custom_media(
    state: State<'_, ManagedWorkbench>,
    source_path: String,
) -> Result<CustomMediaMeta, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.import_custom_media(PathBuf::from(source_path))
        .map_err(err_str)
}

#[tauri::command]
fn read_custom_media_bytes(
    state: State<'_, ManagedWorkbench>,
    media_hash: String,
) -> Result<tauri::ipc::Response, String> {
    let ctrl = lock_ctrl(&state)?;
    let bytes = ctrl.read_custom_media_bytes(&media_hash).map_err(err_str)?;
    Ok(tauri::ipc::Response::new(bytes))
}

#[tauri::command]
fn upgrade_workspace_v1_to_v2(
    state: State<'_, ManagedWorkbench>,
    workspace_dir: String,
) -> Result<UpgradeWorkspaceResultDto, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.upgrade_workspace_v1_to_v2(PathBuf::from(workspace_dir))
        .map_err(err_str)
}

#[tauri::command]
fn update_handwritten_note(
    state: State<'_, ManagedWorkbench>,
    paper_id: String,
    note: String,
) -> Result<Paper, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.update_handwritten_note(PaperId(paper_id), note).map_err(err_str)
}

#[tauri::command]
fn update_paper_metadata(
    state: State<'_, ManagedWorkbench>,
    paper_id: String,
    patch: PaperMetadataPatch,
) -> Result<Paper, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.update_paper_metadata(PaperId(paper_id), patch)
        .map_err(err_str)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct AiInboxPlanDto {
    proposals: Vec<Proposal>,
    explanation: String,
    engine: String,
    model_id: String,
    thought_summary: String,
    cancelled: bool,
    acp_status: Option<acp::AcpSessionStatusDto>,
}

struct ResolvedHttpEndpoint {
    mode: String,
    local_engine: String,
    protocol: String,
    base_url: String,
    model_id: String,
    api_key: Option<String>,
    engine_label: String,
}

fn resolve_http_endpoint(
    ag_cfg: &rla_domain::AgentConfig,
    cfg_dir: Option<&Path>,
    ephemeral_api_key: Option<String>,
    model_override: Option<&str>,
) -> ResolvedHttpEndpoint {
    let resolved_cfg = cfg_dir
        .map(Path::to_path_buf)
        .unwrap_or_else(|| default_app_config_dir(None));
    let explicit_key = ephemeral_api_key
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());
    let override_m = model_override.map(str::trim).filter(|s| !s.is_empty());

    match ag_cfg.mode.as_str() {
        "gateway" => {
            let api_key = explicit_key.or_else(|| {
                secrets::load_secret(&resolved_cfg, "agent:gateway")
                    .ok()
                    .flatten()
            });
            let model_id = override_m
                .map(str::to_string)
                .unwrap_or_else(|| ag_cfg.gateway_model.trim().to_string());
            let label = match ag_cfg.gateway_kind.as_str() {
                "magpie" => "本地网关 · Magpie",
                "cc-switch" => "本地网关 · CC Switch",
                "ollama" => "本地网关 · Ollama",
                "lmstudio" => "本地网关 · LM Studio",
                "llamacpp" => "本地网关 · llama.cpp",
                _ => "本地网关",
            };
            ResolvedHttpEndpoint {
                mode: "gateway".to_string(),
                local_engine: if ag_cfg.gateway_protocol == "ollama" {
                    "ollama".to_string()
                } else {
                    String::new()
                },
                protocol: ag_cfg.gateway_protocol.clone(),
                base_url: ag_cfg.gateway_base_url.clone(),
                model_id,
                api_key,
                engine_label: label.to_string(),
            }
        }
        "local" => ResolvedHttpEndpoint {
            mode: "local".to_string(),
            local_engine: ag_cfg.local_engine.clone(),
            protocol: if ag_cfg.local_engine == "ollama" {
                "ollama".to_string()
            } else {
                "openai".to_string()
            },
            base_url: ag_cfg.local_endpoint_url.clone(),
            model_id: override_m
                .map(str::to_string)
                .unwrap_or_else(|| ag_cfg.local_model.trim().to_string()),
            api_key: None,
            engine_label: format!("本地模型 · {}", ag_cfg.local_engine),
        },
        _ => {
            let api_key = explicit_key.or_else(|| {
                secrets::load_secret(&resolved_cfg, "agent:custom")
                    .ok()
                    .flatten()
            });
            ResolvedHttpEndpoint {
                mode: "custom".to_string(),
                local_engine: String::new(),
                protocol: ag_cfg.custom_protocol.clone(),
                base_url: ag_cfg.custom_base_url.clone(),
                model_id: override_m
                    .map(str::to_string)
                    .unwrap_or_else(|| ag_cfg.custom_model.trim().to_string()),
                api_key,
                engine_label: format!("API · {}", ag_cfg.custom_protocol),
            }
        }
    }
}

fn validate_external_http_url(raw: &str) -> Result<String, RlaError> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "目标链接为空",
            "请先执行「在线补全」获取 DOI 或文章链接。",
        ));
    }
    if trimmed.len() > 2048 || trimmed.chars().any(|c| c.is_control() || c.is_whitespace()) {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "目标链接包含非法字符或长度超限",
            "请检查文献链接格式。",
        ));
    }
    let low = trimmed.to_ascii_lowercase();
    if !low.starts_with("https://") && !low.starts_with("http://") {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "出于安全限制，仅允许在浏览器中打开 http:// 或 https:// 链接",
            "拒绝打开本地文件或脚本协议。",
        ));
    }
    Ok(trimmed.to_string())
}

#[tauri::command]
fn open_external_url(url: String) -> Result<(), String> {
    let clean = validate_external_http_url(&url).map_err(err_str)?;
    #[cfg(target_os = "macos")]
    let mut cmd = {
        let mut c = std::process::Command::new("open");
        c.arg(&clean);
        c
    };
    #[cfg(target_os = "windows")]
    let mut cmd = {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let mut c = std::process::Command::new("rundll32.exe");
        c.args(["url.dll,FileProtocolHandler", &clean]);
        c.creation_flags(CREATE_NO_WINDOW);
        c
    };
    #[cfg(all(not(target_os = "macos"), not(target_os = "windows")))]
    let mut cmd = {
        let mut c = std::process::Command::new("xdg-open");
        c.arg(&clean);
        c
    };
    cmd.stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn()
        .map_err(|e| format!("无法唤起系统浏览器：{e}"))?;
    Ok(())
}

#[tauri::command]
async fn probe_local_gateways(
    state: State<'_, ManagedWorkbench>,
    ephemeral_token: Option<String>,
) -> Result<gateway_probe::LocalGatewayProbeReportDto, String> {
    let (saved_urls, cfg_dir) = {
        let ctrl = lock_ctrl(&state)?;
        let prefs = ctrl.app.storage.get_preferences().map_err(err_str)?;
        let urls = vec![
            prefs.agent_config.gateway_base_url,
            prefs.agent_config.local_endpoint_url,
            prefs.agent_config.custom_base_url,
        ];
        (
            urls,
            ctrl.config_dir
                .clone()
                .unwrap_or_else(|| default_app_config_dir(None)),
        )
    };
    let token = ephemeral_token
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .or_else(|| {
            secrets::load_secret(&cfg_dir, "agent:gateway")
                .ok()
                .flatten()
        });
    tauri::async_runtime::spawn_blocking(move || {
        gateway_probe::probe_local_gateways(&saved_urls, token.as_deref())
    })
    .await
    .map_err(|e| format!("本地网关探测线程异常：{e}"))
}

#[tauri::command]
fn http_cancel_turn(
    cancel_state: State<'_, ManagedHttpCancel>,
    turn_id: Option<String>,
) -> Result<bool, String> {
    Ok(cancel_state.0.cancel(turn_id.as_deref()))
}

#[tauri::command]
fn list_chat_sessions(
    state: State<'_, ManagedWorkbench>,
    scope_key: Option<String>,
) -> Result<Vec<ChatSessionSummary>, String> {
    let ctrl = lock_ctrl(&state)?;
    ctrl.app
        .storage
        .list_chat_sessions(scope_key.as_deref())
        .map_err(err_str)
}

#[tauri::command]
fn get_chat_session_messages(
    state: State<'_, ManagedWorkbench>,
    session_id: String,
) -> Result<Vec<StoredChatMessage>, String> {
    let ctrl = lock_ctrl(&state)?;
    ctrl.app
        .storage
        .list_chat_messages(&session_id)
        .map_err(err_str)
}

#[tauri::command]
fn save_chat_session(
    state: State<'_, ManagedWorkbench>,
    session: ChatSessionSummary,
    messages: Vec<StoredChatMessage>,
) -> Result<ChatSessionSummary, String> {
    let mut ctrl = lock_ctrl(&state)?;
    let mut saved = session;
    saved.message_count = messages.len();
    ctrl.app
        .storage
        .upsert_chat_session(&saved)
        .map_err(err_str)?;
    ctrl.app
        .storage
        .replace_chat_messages(&saved.id, &messages)
        .map_err(err_str)?;
    Ok(saved)
}

#[tauri::command]
fn delete_chat_session(
    state: State<'_, ManagedWorkbench>,
    session_id: String,
) -> Result<(), String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.app
        .storage
        .delete_chat_session(&session_id)
        .map_err(err_str)
}

#[tauri::command]
async fn ai_plan_inbox_classification(
    app: tauri::AppHandle,
    state: State<'_, ManagedWorkbench>,
    acp_state: State<'_, ManagedAcp>,
    cancel_state: State<'_, ManagedHttpCancel>,
    instruction: String,
    turn_id: Option<String>,
    ephemeral_api_key: Option<String>,
) -> Result<AiInboxPlanDto, String> {
    let (ws_dir, cfg_dir, ag_cfg, categories, safe_existing, safe_inbox) = {
        let ctrl = lock_ctrl(&state)?;
        let prefs = ctrl.app.storage.get_preferences().map_err(err_str)?;
        let categories = ctrl.app.storage.list_categories().map_err(err_str)?;
        let raw_papers = ctrl.app.storage.list_papers().map_err(err_str)?;
        let inbox_id = CategoryId("inbox".to_string());
        // Enforce OutboundAllowlist: strip private handwritten notes & raw PDF paths before leaving storage lock
        let sanitized: Vec<Paper> = raw_papers
            .into_iter()
            .map(|mut p| {
                p.handwritten_note.clear();
                p.pdf_path = None;
                p.translated_pdf_path = None;
                p
            })
            .collect();
        let (safe_inbox, safe_existing): (Vec<_>, Vec<_>) = sanitized
            .into_iter()
            .partition(|p| p.categories.contains(&inbox_id));
        (
            ctrl.workspace_dir.clone(),
            ctrl.config_dir.clone(),
            prefs.agent_config,
            categories,
            safe_existing,
            safe_inbox,
        )
    };

    if safe_inbox.is_empty() {
        return Ok(AiInboxPlanDto {
            proposals: Vec::new(),
            explanation: "待整理区当前没有需要归类的文献。".to_string(),
            engine: ag_cfg.mode,
            model_id: String::new(),
            thought_summary: String::new(),
            cancelled: false,
            acp_status: None,
        });
    }

    let policy = TaxonomyPolicy {
        min_cluster_for_new_category: ag_cfg.min_cluster.max(2) as usize,
        max_categories_per_paper: ag_cfg.max_categories.clamp(1, 3) as usize,
        allow_free_tags: true,
    };
    let batch_input = rla_ai::ClassificationBatchInput {
        existing_categories: categories,
        existing_papers: safe_existing,
        inbox_papers: safe_inbox,
        policy,
    };
    let prompt =
        rla_ai::build_ai_classification_prompt(&batch_input, &instruction, ag_cfg.anti_fragment);

    let acp_mgr = acp_state.0.clone();
    let cancel_reg = cancel_state.0.clone();
    let tid = turn_id.unwrap_or_else(|| format!("triage-{}", now_epoch_millis()));
    let http_ep = if ag_cfg.mode != "acp" {
        let model_override = (!ag_cfg.triage_model.trim().is_empty())
            .then_some(ag_cfg.triage_model.as_str());
        Some(resolve_http_endpoint(
            &ag_cfg,
            cfg_dir.as_deref(),
            ephemeral_api_key,
            model_override,
        ))
    } else {
        None
    };

    tauri::async_runtime::spawn_blocking(move || -> Result<AiInboxPlanDto, RlaError> {
        let (raw_text, engine_label, model_used, thought_summary, cancelled, acp_status) =
            if ag_cfg.mode == "acp" {
                let res = acp_mgr.send_raw_prompt(
                    &ag_cfg.acp_command,
                    &ws_dir,
                    cfg_dir.as_deref(),
                    &ag_cfg.acp_model,
                    ag_cfg.thinking_effort,
                    &ag_cfg.approval_mode,
                    &prompt,
                    std::time::Duration::from_secs(120),
                    &tid,
                    &mut |ev| {
                        let _ = app.emit("acp://stream", ev);
                    },
                )?;
                (
                    res.raw_text,
                    format!("ACP · {}", res.agent_name),
                    res.model_id,
                    res.thought_summary,
                    res.cancelled,
                    Some(res.status),
                )
            } else {
                let ep = http_ep.expect("http_ep resolved for non-acp mode");
                let _ = app.emit(
                    "acp://stream",
                    acp::AcpStreamEventDto {
                        turn_id: tid.clone(),
                        session_id: String::new(),
                        kind: "status".to_string(),
                        text: format!("正在通过 {} 整理待整理文献…", ep.engine_label),
                        stop_reason: None,
                    },
                );
                let msgs = vec![ai_http::ChatTurnMessage {
                    role: "user".to_string(),
                    content: prompt.clone(),
                    image_data_url: None,
                }];
                let res = ai_http::invoke_http_chat_stream(
                    &ai_http::HttpChatStreamRequest {
                        mode: &ep.mode,
                        local_engine: &ep.local_engine,
                        protocol: &ep.protocol,
                        base_url: &ep.base_url,
                        model_id: &ep.model_id,
                        api_key: ep.api_key.as_deref(),
                        system_prompt: "你是科研文献分类助手，严禁调用工具，仅按要求的 JSON Schema 输出归类方案。",
                        messages: &msgs,
                        turn_id: &tid,
                    },
                    &cancel_reg,
                    &mut |ev| {
                        let _ = app.emit(
                            "acp://stream",
                            acp::AcpStreamEventDto {
                                turn_id: tid.clone(),
                                session_id: String::new(),
                                kind: ev.kind.to_string(),
                                text: ev.text,
                                stop_reason: None,
                            },
                        );
                    },
                )?;
                (
                    res.text,
                    ep.engine_label,
                    res.model_id,
                    res.thought_summary,
                    res.cancelled,
                    None,
                )
            };

        if cancelled {
            return Ok(AiInboxPlanDto {
                proposals: Vec::new(),
                explanation: "已手动停止本次 AI 整理请求。".to_string(),
                engine: engine_label,
                model_id: model_used,
                thought_summary,
                cancelled: true,
                acp_status,
            });
        }

        let (proposals, explanation) = rla_ai::TaxonomyOrganizer::parse_ai_plan_to_proposals(
            &batch_input,
            &raw_text,
            ag_cfg.anti_fragment,
        )?;
        diagnostics::SessionDiagnostics::global().record(
            "acp",
            "info",
            format!(
                "AI 整理待整理文献完成：engine={engine_label} model={model_used} proposals={}",
                proposals.len()
            ),
            None,
        );

        Ok(AiInboxPlanDto {
            proposals,
            explanation,
            engine: engine_label,
            model_id: model_used,
            thought_summary,
            cancelled: false,
            acp_status,
        })
    })
    .await
    .map_err(|e| format!("AI 归类线程异常：{e}"))?
    .map_err(err_str)
}

#[tauri::command]
fn attach_local_pdf(
    state: State<'_, ManagedWorkbench>,
    paper_id: String,
    pdf_path: String,
) -> Result<Paper, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.attach_local_pdf(PaperId(paper_id), PathBuf::from(pdf_path))
        .map_err(err_str)
}

#[tauri::command]
fn read_pdf_bytes(
    state: State<'_, ManagedWorkbench>,
    paper_id: String,
) -> Result<tauri::ipc::Response, String> {
    let ctrl = lock_ctrl(&state)?;
    let bytes = ctrl.read_pdf_bytes(&PaperId(paper_id)).map_err(err_str)?;
    Ok(tauri::ipc::Response::new(bytes))
}

#[tauri::command]
fn plan_inbox_classification(state: State<'_, ManagedWorkbench>) -> Result<Vec<Proposal>, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.plan_inbox_classification().map_err(err_str)
}

#[tauri::command]
fn apply_proposal(
    state: State<'_, ManagedWorkbench>,
    proposal: Proposal,
    explicit_outbound_confirmed: bool,
) -> Result<ExecutionReceiptDto, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.apply_proposal(proposal, explicit_outbound_confirmed)
        .map_err(err_str)
}

#[tauri::command]
fn undo_operation(state: State<'_, ManagedWorkbench>, op_id: String) -> Result<(), String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.undo_operation(OpId(op_id)).map_err(err_str)
}

#[tauri::command]
fn ask_ai_grounded(
    state: State<'_, ManagedWorkbench>,
    question: String,
    paper_ids: Vec<String>,
) -> Result<AiAnswerDto, String> {
    let mut ctrl = lock_ctrl(&state)?;
    let ids = paper_ids.into_iter().map(PaperId).collect();
    ctrl.ask_ai_grounded(question, ids).map_err(err_str)
}

#[tauri::command]
fn preview_export(
    state: State<'_, ManagedWorkbench>,
    paper_ids: Vec<String>,
    format: ExportFormat,
    ownership: ExportOwnership,
    obsidian_links: bool,
) -> Result<ExportPreviewDto, String> {
    let mut ctrl = lock_ctrl(&state)?;
    let ids = paper_ids.into_iter().map(PaperId).collect();
    ctrl.preview_export(ids, format, ownership, obsidian_links)
        .map_err(err_str)
}

#[tauri::command]
fn export_notes_to_file(
    state: State<'_, ManagedWorkbench>,
    paper_ids: Vec<String>,
    format: ExportFormat,
    ownership: ExportOwnership,
    obsidian_links: bool,
    output_path: String,
) -> Result<ExportReceipt, String> {
    let mut ctrl = lock_ctrl(&state)?;
    let ids = paper_ids.into_iter().map(PaperId).collect();
    ctrl.export_notes_to_file(
        ids,
        format,
        ownership,
        obsidian_links,
        PathBuf::from(output_path),
    )
    .map_err(err_str)
}

const MAX_EXPORT_PNG_BYTES: usize = 16 * 1024 * 1024;
const PNG_SIGNATURE: [u8; 8] = [0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A];

fn write_png_exclusively(output_path: &Path, png_bytes: &[u8]) -> Result<ExportReceipt, RlaError> {
    if output_path.as_os_str().is_empty() {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "PNG 导出路径不能为空",
            "请选择新建的 PNG 文件路径。",
        ));
    }
    if png_bytes.is_empty() || png_bytes.len() > MAX_EXPORT_PNG_BYTES {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            format!("PNG 文件大小超出允许范围（{} 字节）", png_bytes.len()),
            "请重新生成阅读简报后再保存。",
        ));
    }
    if png_bytes.len() < PNG_SIGNATURE.len() || png_bytes[..8] != PNG_SIGNATURE {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "待写入字节不是有效的 PNG 图片格式",
            "请重新生成阅读简报后再保存。",
        ));
    }
    if let Some(parent) = output_path.parent() {
        if !parent.as_os_str().is_empty() && !parent.exists() {
            fs::create_dir_all(parent).map_err(|e| {
                RlaError::new(
                    ErrorCode::IoError,
                    format!("创建导出目录失败：{e}"),
                    "检查目标目录权限。",
                )
            })?;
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
                    format!("目标文件已存在，拒绝覆盖：{}", output_path.display()),
                    "请更换新的文件名保存简报 PNG。",
                )
            } else {
                RlaError::new(
                    ErrorCode::IoError,
                    format!("创建 PNG 文件失败：{e}"),
                    "检查目标目录写入权限。",
                )
            }
        })?;
    file.write_all(png_bytes).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("写入 PNG 字节失败：{e}"),
            "检查磁盘空间。",
        )
    })?;
    file.sync_all().map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("同步 PNG 文件到磁盘失败：{e}"),
            "检查存储状态。",
        )
    })?;
    let sha256_hex = compute_sha256_hex(png_bytes);
    diagnostics::SessionDiagnostics::global().record(
        "app",
        "info",
        format!(
            "已导出阅读简报 PNG：{} 字节",
            png_bytes.len()
        ),
        Some(&sha256_hex[..12]),
    );
    Ok(ExportReceipt {
        format: ExportFormat::PrintHtml,
        ownership: ExportOwnership::GeneratedOnly,
        paper_count: 0,
        byte_len: png_bytes.len(),
        sha256_hex,
        output_path: Some(output_path.to_string_lossy().into_owned()),
    })
}

#[tauri::command]
fn export_png_to_file(output_path: String, png_bytes: Vec<u8>) -> Result<ExportReceipt, String> {
    let trimmed = output_path.trim();
    if trimmed.is_empty() {
        return Err(err_str(RlaError::new(
            ErrorCode::InvalidInput,
            "PNG 导出路径不能为空",
            "请选择新建的 PNG 文件路径。",
        )));
    }
    write_png_exclusively(Path::new(trimmed), &png_bytes).map_err(err_str)
}

#[tauri::command]
fn run_doctor(state: State<'_, ManagedWorkbench>) -> Result<DoctorStorageStatus, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.run_doctor().map_err(err_str)
}

#[tauri::command]
fn load_demo_data(state: State<'_, ManagedWorkbench>) -> Result<WorkspaceSnapshotDto, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.load_demo_data().map_err(err_str)
}

#[tauri::command]
fn attach_translated_pdf(
    state: State<'_, ManagedWorkbench>,
    paper_id: String,
    pdf_path: String,
) -> Result<Paper, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.attach_translated_pdf(PaperId(paper_id), PathBuf::from(pdf_path))
        .map_err(err_str)
}

#[tauri::command]
fn read_translated_pdf_bytes(
    state: State<'_, ManagedWorkbench>,
    paper_id: String,
) -> Result<tauri::ipc::Response, String> {
    let ctrl = lock_ctrl(&state)?;
    let bytes = ctrl
        .read_translated_pdf_bytes(&PaperId(paper_id))
        .map_err(err_str)?;
    Ok(tauri::ipc::Response::new(bytes))
}

#[tauri::command]
async fn detect_translator_sidecar(
    state: State<'_, ManagedWorkbench>,
    custom_cli_path: Option<String>,
) -> Result<translator::TranslatorSidecarProbeDto, String> {
    let (cli_path, cfg_dir) = {
        let ctrl = lock_ctrl(&state)?;
        let cli = match custom_cli_path {
            Some(p) => p,
            None => ctrl
                .app
                .storage
                .get_preferences()
                .map_err(err_str)?
                .translator_config
                .custom_cli_path,
        };
        (cli, ctrl.config_dir.clone())
    };
    tauri::async_runtime::spawn_blocking(move || {
        translator::detect_translator_sidecar(&cli_path, cfg_dir.as_deref())
    })
    .await
    .map_err(|e| format!("Sidecar 探测线程异常：{e}"))
}

#[tauri::command]
async fn probe_translator_service(
    state: State<'_, ManagedWorkbench>,
    service: Option<String>,
) -> Result<translator::TranslatorServiceProbeDto, String> {
    let (svc, cli_path, cfg_dir) = {
        let ctrl = lock_ctrl(&state)?;
        let tr = ctrl
            .app
            .storage
            .get_preferences()
            .map_err(err_str)?
            .translator_config;
        (
            service.unwrap_or(tr.service),
            tr.custom_cli_path,
            ctrl.config_dir.clone(),
        )
    };
    tauri::async_runtime::spawn_blocking(move || {
        translator::probe_translator_service(&svc, &cli_path, cfg_dir.as_deref())
    })
    .await
    .map_err(|e| format!("翻译通道实测线程异常：{e}"))
}

#[tauri::command]
fn get_saved_secrets(state: State<'_, ManagedWorkbench>) -> Result<secrets::SavedSecretsDto, String> {
    let cfg_dir = {
        let ctrl = lock_ctrl(&state)?;
        ctrl.config_dir
            .clone()
            .unwrap_or_else(|| default_app_config_dir(None))
    };
    secrets::load_all_secrets(&cfg_dir).map_err(err_str)
}

#[tauri::command]
fn save_secret_key(
    state: State<'_, ManagedWorkbench>,
    slot: String,
    value: String,
) -> Result<secrets::SecretSlotReceiptDto, String> {
    let cfg_dir = {
        let ctrl = lock_ctrl(&state)?;
        ctrl.config_dir
            .clone()
            .unwrap_or_else(|| default_app_config_dir(None))
    };
    secrets::save_secret(&cfg_dir, &slot, &value).map_err(err_str)
}

#[tauri::command]
fn clear_secret_key(
    state: State<'_, ManagedWorkbench>,
    slot: String,
) -> Result<secrets::SecretSlotReceiptDto, String> {
    let cfg_dir = {
        let ctrl = lock_ctrl(&state)?;
        ctrl.config_dir
            .clone()
            .unwrap_or_else(|| default_app_config_dir(None))
    };
    secrets::clear_secret(&cfg_dir, &slot).map_err(err_str)
}

#[tauri::command]
fn cancel_sidecar_install(
    sidecar_state: State<'_, ManagedSidecarInstaller>,
) -> Result<bool, String> {
    Ok(sidecar_state.0.cancel())
}

#[tauri::command]
async fn install_translator_sidecar(
    app: tauri::AppHandle,
    state: State<'_, ManagedWorkbench>,
    sidecar_state: State<'_, ManagedSidecarInstaller>,
    method: String,
    source_mode: Option<String>,
    local_zip_path: Option<String>,
) -> Result<translator::SidecarInstallResultDto, String> {
    let cfg_dir = {
        let ctrl = lock_ctrl(&state)?;
        ctrl.config_dir
            .clone()
            .unwrap_or_else(|| default_app_config_dir(None))
    };
    let installer = sidecar_state.0.clone();
    let _sidecar_guard = installer.begin_run();
    let src_mode = source_mode.unwrap_or_else(|| "auto".to_string());
    let local_zip = local_zip_path
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .map(PathBuf::from);
    tauri::async_runtime::spawn_blocking(move || {
        translator::install_translator_sidecar(
            &method,
            &src_mode,
            local_zip.as_deref(),
            &cfg_dir,
            Some(&installer),
            &mut |ev| {
                let _ = app.emit("sidecar://install-progress", ev);
            },
        )
    })
    .await
    .map_err(|e| format!("Sidecar 安装线程异常：{e}"))?
    .map_err(err_str)
}

#[tauri::command]
async fn fetch_remote_models(
    state: State<'_, ManagedWorkbench>,
    base_url: String,
    api_key: Option<String>,
    protocol: String,
    slot: Option<String>,
) -> Result<models::RemoteModelsResultDto, String> {
    let explicit_key = api_key
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());
    let effective_key = if explicit_key.is_some() {
        explicit_key
    } else if let Some(slot_name) = slot.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
        let cfg_dir = {
            let ctrl = lock_ctrl(&state)?;
            ctrl.config_dir
                .clone()
                .unwrap_or_else(|| default_app_config_dir(None))
        };
        secrets::load_secret(&cfg_dir, slot_name).ok().flatten()
    } else {
        None
    };

    tauri::async_runtime::spawn_blocking(move || {
        models::fetch_remote_models(&base_url, effective_key.as_deref(), &protocol)
    })
    .await
    .map_err(|e| format!("拉取模型列表线程异常：{e}"))
}

fn resolve_acp_bridge_target(prefs: &AppPreferences) -> (String, String, String) {
    let tr = &prefs.translator_config;
    let ag = &prefs.agent_config;
    let model_override = tr.acp_bridge_model.trim();
    match tr.acp_bridge_agent.as_str() {
        "dsh" => ("dsh --profile acp".to_string(), model_override.to_string(), "DSH".to_string()),
        "codex" => (
            "npx -y @agentclientprotocol/codex-acp".to_string(),
            model_override.to_string(),
            "Codex CLI".to_string(),
        ),
        "claude" => (
            "npx -y @agentclientprotocol/claude-agent-acp".to_string(),
            model_override.to_string(),
            "Claude Code".to_string(),
        ),
        "gemini" => (
            "gemini --experimental-acp".to_string(),
            model_override.to_string(),
            "Gemini CLI".to_string(),
        ),
        "custom" => (
            tr.acp_bridge_command.trim().to_string(),
            model_override.to_string(),
            "自定义 ACP".to_string(),
        ),
        _ => {
            let m = if !model_override.is_empty() {
                model_override.to_string()
            } else if ag.mode == "acp" {
                ag.acp_model.trim().to_string()
            } else {
                String::new()
            };
            (ag.acp_command.trim().to_string(), m, ag.acp_agent.to_ascii_uppercase())
        }
    }
}

#[tauri::command]
fn cancel_paper_translation(
    tr_state: State<'_, ManagedTranslator>,
) -> Result<bool, String> {
    Ok(tr_state.0.cancel())
}

#[tauri::command]
async fn translate_paper_pdf(
    app: tauri::AppHandle,
    state: State<'_, ManagedWorkbench>,
    tr_state: State<'_, ManagedTranslator>,
    paper_id: String,
    ephemeral_api_key: Option<String>,
) -> Result<TranslatePaperResultDto, String> {
    let pid = PaperId(paper_id.clone());
    let (ws_dir, cfg_dir, prefs, orig_pdf_str) = {
        let ctrl = lock_ctrl(&state)?;
        let paper = ctrl.app.storage.get_paper(&pid).map_err(err_str)?;
        let orig = paper.pdf_path.ok_or_else(|| {
            err_str(RlaError::new(
                ErrorCode::NotFound,
                "当前文献尚未关联本地原版 PDF，无法启动翻译",
                "请先关联本地 PDF 文件。",
            ))
        })?;
        let prefs = ctrl.app.storage.get_preferences().map_err(err_str)?;
        (ctrl.workspace_dir.clone(), ctrl.config_dir.clone(), prefs, orig)
    };

    let created = now_utc_iso_string();
    let job_id = format!("tr-{}-{}", paper_id, now_epoch_millis());
    let cfg = prefs.translator_config.clone();
    let resolved_cfg_dir = cfg_dir
        .clone()
        .unwrap_or_else(|| default_app_config_dir(None));
    let needs_secret_key = matches!(cfg.service.as_str(), "deepseek" | "openai" | "deepl");
    let effective_tr_key = if needs_secret_key {
        let explicit_tr_key = ephemeral_api_key
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty());
        if explicit_tr_key.is_some() {
            explicit_tr_key
        } else {
            let slot = format!("translator:{}", cfg.service.trim().to_ascii_lowercase());
            secrets::load_secret(&resolved_cfg_dir, &slot).ok().flatten()
        }
    } else {
        None
    };

    let tr_mgr = tr_state.0.clone();
    let _tr_guard = tr_mgr.begin_run();
    tr_mgr.reset_before_start();
    let cancel_flag = tr_mgr.cancel_flag_arc();
    let app_for_worker = app.clone();
    let pid_for_worker = paper_id.clone();
    let svc_for_worker = cfg.service.clone();
    let bridge_target = if cfg.service == "acp" {
        Some(resolve_acp_bridge_target(&prefs))
    } else {
        None
    };

    let _ = app.emit(
        "translator://progress",
        translator::TranslationProgressDto {
            paper_id: paper_id.clone(),
            stage: if cfg.service == "acp" {
                "connecting".to_string()
            } else {
                "layout".to_string()
            },
            service: cfg.service.clone(),
            translated_chunks: 0,
            elapsed_secs: 0,
            message: if cfg.service == "acp" {
                "正在连接订阅 ACP 桥接会话…".to_string()
            } else {
                "正在启动版面解析与翻译进程…".to_string()
            },
        },
    );

    let translation_out = tauri::async_runtime::spawn_blocking(move || {
        let probe = translator::detect_translator_sidecar(&cfg.custom_cli_path, cfg_dir.as_deref());
        let bridge_guard = if let Some((b_cmd, b_model, b_label)) = bridge_target {
            if b_cmd.trim().is_empty() {
                return Err(RlaError::new(
                    ErrorCode::InvalidInput,
                    "ACP 翻译桥接启动命令为空",
                    "请在「设置 · 翻译与集成」选择 ACP 代理端或填写自定义命令。",
                ));
            }
            let app_cb = app_for_worker.clone();
            let pid_cb = pid_for_worker.clone();
            let svc_cb = svc_for_worker.clone();
            let label_cb = b_label.clone();
            Some(acp_bridge::AcpTranslationBridge::start(
                &b_cmd,
                &ws_dir,
                cfg_dir.as_deref(),
                &b_model,
                cancel_flag,
                move |chunks, elapsed_secs| {
                    let _ = app_cb.emit(
                        "translator://progress",
                        translator::TranslationProgressDto {
                            paper_id: pid_cb.clone(),
                            stage: "translating".to_string(),
                            service: svc_cb.clone(),
                            translated_chunks: chunks,
                            elapsed_secs,
                            message: format!("ACP ({label_cb}) 已翻译 {chunks} 段 · {elapsed_secs}s"),
                        },
                    );
                },
            )?)
        } else {
            None
        };

        let res = translator::run_sidecar_translation(
            &probe,
            &cfg,
            Path::new(&orig_pdf_str),
            &ws_dir,
            &pid_for_worker,
            effective_tr_key.as_deref(),
            bridge_guard.as_ref().map(|b| &b.endpoint),
            Some(&tr_mgr),
            &mut |ev| {
                let _ = app_for_worker.emit("translator://progress", ev);
            },
        );
        drop(bridge_guard);
        res
    })
    .await
    .map_err(|e| format!("翻译工作线程异常：{e}"))?;

    let mut ctrl = lock_ctrl(&state)?;
    let now = now_utc_iso_string();
    match translation_out {
        Ok(dest_pdf) => {
            let paper = ctrl
                .attach_translated_pdf(pid.clone(), dest_pdf.clone())
                .map_err(err_str)?;
            let job = TranslationJob {
                id: job_id,
                paper_id: pid,
                service: prefs.translator_config.service,
                output_layout: prefs.translator_config.output_layout,
                status: TranslationJobStatus::Completed,
                output_pdf_path: Some(dest_pdf.to_string_lossy().into_owned()),
                error_message: None,
                created_at_utc: created,
                updated_at_utc: now,
            };
            ctrl.app
                .dispatch(AppCommand::UpsertTranslationJob { job: job.clone() })
                .map_err(err_str)?;
            Ok(TranslatePaperResultDto { job, paper })
        }
        Err(err) => {
            let cancelled = err.message.contains("取消");
            let job = TranslationJob {
                id: job_id,
                paper_id: pid,
                service: prefs.translator_config.service,
                output_layout: prefs.translator_config.output_layout,
                status: if cancelled {
                    TranslationJobStatus::Cancelled
                } else {
                    TranslationJobStatus::Failed
                },
                output_pdf_path: None,
                error_message: Some(err.message.clone()),
                created_at_utc: created,
                updated_at_utc: now,
            };
            let _ = ctrl
                .app
                .dispatch(AppCommand::UpsertTranslationJob { job });
            Err(err_str(err))
        }
    }
}

fn resolve_zotero_port_arg(
    state: &State<'_, ManagedWorkbench>,
    port: Option<u16>,
) -> Result<u16, String> {
    if let Some(p) = port {
        return Ok(p);
    }
    let ctrl = lock_ctrl(state)?;
    let port_str = ctrl
        .app
        .storage
        .get_preferences()
        .map_err(err_str)?
        .zotero_port;
    Ok(port_str.trim().parse::<u16>().unwrap_or(23119))
}

#[tauri::command]
async fn probe_zotero_local(
    state: State<'_, ManagedWorkbench>,
    port: Option<u16>,
) -> Result<zotero::ZoteroProbeDto, String> {
    let saved_port_opt = {
        let ctrl = lock_ctrl(&state)?;
        ctrl.app
            .storage
            .get_preferences()
            .ok()
            .and_then(|p| p.zotero_port.trim().parse::<u16>().ok())
            .filter(|p| *p > 0)
    };
    let explicit_port = port.filter(|p| *p > 0);
    let res = tauri::async_runtime::spawn_blocking(move || {
        let res = match explicit_port {
            Some(p) => zotero::probe_zotero_local(p),
            None => zotero::auto_detect_zotero(saved_port_opt),
        };
        diagnostics::SessionDiagnostics::global().record(
            "zotero",
            if res.running { "info" } else { "warn" },
            &res.message,
            Some(&format!("port={} kind={}", res.port, res.status_kind)),
        );
        res
    })
    .await
    .map_err(|e| format!("Zotero 探测线程异常：{e}"))?;

    if res.running {
        if let Ok(mut ctrl) = lock_ctrl(&state) {
            if let Ok(mut prefs) = ctrl.app.storage.get_preferences() {
                let port_str = res.port.to_string();
                if prefs.zotero_port != port_str {
                    prefs.zotero_port = port_str;
                    let _ = ctrl.save_preferences(prefs);
                }
            }
        }
    }

    Ok(res)
}

#[tauri::command]
async fn preview_zotero_library(
    state: State<'_, ManagedWorkbench>,
    port: Option<u16>,
) -> Result<zotero::ZoteroPreviewDto, String> {
    let resolved_port = resolve_zotero_port_arg(&state, port)?;
    tauri::async_runtime::spawn_blocking(move || {
        let res = zotero::preview_zotero_library(resolved_port);
        match &res {
            Ok(pv) => diagnostics::SessionDiagnostics::global().record(
                "zotero",
                "info",
                format!("Zotero 预览加载完成：{} 集合 / {} 条目", pv.collections.len(), pv.items.len()),
                Some(&format!("port={resolved_port}")),
            ),
            Err(e) => diagnostics::SessionDiagnostics::global().record(
                "zotero",
                "error",
                format!("Zotero 预览失败：{}", e.message),
                Some(&format!("port={resolved_port}")),
            ),
        }
        res
    })
    .await
    .map_err(|e| format!("Zotero 预览线程异常：{e}"))?
    .map_err(err_str)
}

#[tauri::command]
async fn import_zotero_selection(
    state: State<'_, ManagedWorkbench>,
    request: zotero::ZoteroImportRequestDto,
) -> Result<ZoteroImportReceiptDto, String> {
    let ws_dir = {
        let ctrl = lock_ctrl(&state)?;
        ctrl.workspace_dir.clone()
    };

    let ws_clone = ws_dir.clone();
    let batch = tauri::async_runtime::spawn_blocking(move || {
        let preview = zotero::preview_zotero_library(request.port)?;
        if !request.server_id.trim().is_empty() && preview.server_id != request.server_id {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "Zotero 实例 ID 在预览与导入之间发生变化，请刷新预览列表后重试",
                "重新打开 Zotero 预览导入窗口。",
            ));
        }
        zotero::prepare_zotero_batch_import(&preview, &request, &ws_clone)
    })
    .await
    .map_err(|e| format!("Zotero 导入线程异常：{e}"))?
    .map_err(err_str)?;

    let mut ctrl = lock_ctrl(&state)?;
    if ctrl.workspace_dir != ws_dir {
        return Err(err_str(RlaError::new(
            ErrorCode::InvalidInput,
            "导入期间工作区已切换，已取消写入",
            "在当前工作区重新执行 Zotero 导入。",
        )));
    }
    let (op_id, imported_categories, imported_papers, copied_pdfs, warnings) =
        zotero::execute_zotero_batch_import(&mut ctrl.app, batch).map_err(err_str)?;
    let snapshot = ctrl.snapshot().map_err(err_str)?;
    let receipt = ZoteroImportReceiptDto {
        op_id,
        imported_categories,
        imported_papers,
        copied_pdfs,
        warnings,
        snapshot,
    };
    diagnostics::SessionDiagnostics::global().record(
        "zotero",
        "info",
        format!(
            "Zotero 选择导入完成：{} 篇 / {} 专题 / {} 份 PDF",
            receipt.imported_papers, receipt.imported_categories, receipt.copied_pdfs
        ),
        Some(&receipt.op_id),
    );
    Ok(receipt)
}

#[tauri::command]
fn get_diagnostics_summary() -> Result<diagnostics::DiagnosticSummaryDto, String> {
    Ok(diagnostics::SessionDiagnostics::global().summary(40))
}

#[tauri::command]
fn record_frontend_diagnostic(
    module: String,
    level: String,
    message: String,
    detail: Option<String>,
) -> Result<(), String> {
    let target_mod = if module.trim().is_empty() {
        "frontend".to_string()
    } else {
        module
    };
    diagnostics::SessionDiagnostics::global().record(&target_mod, &level, &message, detail.as_deref());
    Ok(())
}

#[tauri::command]
fn clear_session_diagnostics() -> Result<(), String> {
    diagnostics::SessionDiagnostics::global().clear();
    Ok(())
}

#[tauri::command]
fn export_diagnostic_log(
    state: State<'_, ManagedWorkbench>,
    modules: Vec<String>,
    output_path: String,
) -> Result<diagnostics::DiagnosticExportReceiptDto, String> {
    let trimmed = output_path.trim();
    if trimmed.is_empty() {
        return Err(err_str(RlaError::new(
            ErrorCode::InvalidInput,
            "诊断日志导出路径不能为空",
            "请选择新建的 JSON 导出路径。",
        )));
    }
    let (ws_dir, cfg_dir, doctor, sidecar_cli, zotero_port) = {
        let mut ctrl = lock_ctrl(&state)?;
        let doctor = ctrl.run_doctor().map_err(err_str)?;
        let prefs = ctrl.app.storage.get_preferences().map_err(err_str)?;
        (
            ctrl.workspace_dir.clone(),
            ctrl.config_dir.clone(),
            doctor,
            prefs.translator_config.custom_cli_path,
            prefs.zotero_port.trim().parse::<u16>().unwrap_or(23119),
        )
    };
    let sidecar_probe = translator::detect_translator_sidecar(&sidecar_cli, cfg_dir.as_deref());
    let zotero_info = serde_json::json!({
        "configured_port": zotero_port,
        "notes": "导出快照仅包含会话状态与脱敏诊断条目，不含 handwritten_note 或原始 PDF",
    });
    let sidecar_val = serde_json::to_value(sidecar_probe).ok();
    diagnostics::SessionDiagnostics::global()
        .export_to_file(
            &modules,
            Path::new(trimmed),
            &ws_dir,
            &doctor,
            sidecar_val,
            Some(zotero_info),
        )
        .map_err(err_str)
}

#[tauri::command]
async fn acp_probe_and_list_models(
    state: State<'_, ManagedWorkbench>,
    acp_state: State<'_, ManagedAcp>,
    command: Option<String>,
    force_new: Option<bool>,
) -> Result<acp::AcpProbeResultDto, String> {
    let (cmd, ws_dir, cfg_dir) = {
        let ctrl = lock_ctrl(&state)?;
        let prefs = ctrl.app.storage.get_preferences().map_err(err_str)?;
        (
            command.unwrap_or(prefs.agent_config.acp_command),
            ctrl.workspace_dir.clone(),
            ctrl.config_dir.clone(),
        )
    };
    let acp_mgr = acp_state.0.clone();
    let force = force_new.unwrap_or(false);
    tauri::async_runtime::spawn_blocking(move || {
        acp_mgr.probe_or_reuse(&cmd, &ws_dir, cfg_dir.as_deref(), force)
    })
    .await
    .map_err(|e| format!("ACP 探测线程异常：{e}"))
}

#[tauri::command]
fn acp_get_session_status(acp_state: State<'_, ManagedAcp>) -> Result<acp::AcpSessionStatusDto, String> {
    Ok(acp_state.0.status())
}

#[tauri::command]
async fn acp_reset_session(acp_state: State<'_, ManagedAcp>) -> Result<(), String> {
    let acp_mgr = acp_state.0.clone();
    tauri::async_runtime::spawn_blocking(move || acp_mgr.reset_session())
        .await
        .map_err(|e| format!("重置 ACP 会话线程异常：{e}"))
}

#[tauri::command]
fn acp_cancel_turn(acp_state: State<'_, ManagedAcp>) -> Result<bool, String> {
    Ok(acp_state.0.cancel_active_turn())
}

#[tauri::command]
async fn acp_set_config_option(
    acp_state: State<'_, ManagedAcp>,
    config_id: String,
    value: String,
) -> Result<acp::AcpSessionStatusDto, String> {
    let acp_mgr = acp_state.0.clone();
    tauri::async_runtime::spawn_blocking(move || acp_mgr.set_config_option(&config_id, &value))
        .await
        .map_err(|e| format!("更新 ACP 会话参数线程异常：{e}"))?
        .map_err(err_str)
}

#[tauri::command]
async fn detect_acp_adapters(
    state: State<'_, ManagedWorkbench>,
) -> Result<Vec<acp::AcpAdapterStatusDto>, String> {
    let cfg_dir = {
        let ctrl = lock_ctrl(&state)?;
        Some(
            ctrl.config_dir
                .clone()
                .unwrap_or_else(|| default_app_config_dir(None)),
        )
    };
    tauri::async_runtime::spawn_blocking(move || acp::detect_acp_adapters(cfg_dir.as_deref()))
        .await
        .map_err(|e| format!("探测 ACP 适配器线程异常：{e}"))
}

#[tauri::command]
async fn install_acp_adapter(
    state: State<'_, ManagedWorkbench>,
    adapter_id: String,
) -> Result<acp::AcpAdapterInstallResultDto, String> {
    let cfg_dir = {
        let ctrl = lock_ctrl(&state)?;
        ctrl.config_dir
            .clone()
            .unwrap_or_else(|| default_app_config_dir(None))
    };
    tauri::async_runtime::spawn_blocking(move || acp::install_acp_adapter(&adapter_id, &cfg_dir))
        .await
        .map_err(|e| format!("安装 ACP 适配器线程异常：{e}"))?
        .map_err(err_str)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OnlineMetadataEnrichResultDto {
    pub updated: bool,
    pub source: String,
    pub updated_fields: Vec<String>,
    pub paper: Paper,
    pub message: String,
}

fn sanitize_papers_for_outbound(raw_papers: Vec<Paper>) -> Vec<Paper> {
    raw_papers
        .into_iter()
        .map(|mut p| {
            p.handwritten_note.clear();
            p.pdf_path = None;
            p.translated_pdf_path = None;
            p
        })
        .collect()
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn acp_ask_grounded(
    app: tauri::AppHandle,
    state: State<'_, ManagedWorkbench>,
    acp_state: State<'_, ManagedAcp>,
    question: String,
    paper_ids: Vec<String>,
    turn_id: Option<String>,
    extra_instructions: Option<String>,
    paper_full_text: Option<String>,
) -> Result<acp::AcpAnswerDto, String> {
    let (
        ws_dir,
        cfg_dir,
        cmd,
        model_id,
        effort,
        approval_mode,
        share_pdf_text,
        safe_papers,
        skills_prompt,
    ) = {
        let ctrl = lock_ctrl(&state)?;
        let prefs = ctrl.app.storage.get_preferences().map_err(err_str)?;
        let raw_papers = if paper_ids.is_empty() {
            ctrl.app.storage.list_papers().map_err(err_str)?
        } else {
            let mut out = Vec::with_capacity(paper_ids.len());
            for id in paper_ids {
                if let Ok(p) = ctrl.app.storage.get_paper(&PaperId(id)) {
                    out.push(p);
                }
            }
            out
        };
        let sanitized = sanitize_papers_for_outbound(raw_papers);
        let skills_section = science_skills::build_acp_skills_prompt_section(
            ctrl.config_dir.as_deref(),
            &prefs.agent_config,
        );
        (
            ctrl.workspace_dir.clone(),
            ctrl.config_dir.clone(),
            prefs.agent_config.acp_command,
            prefs.agent_config.acp_model,
            prefs.agent_config.thinking_effort,
            prefs.agent_config.approval_mode,
            prefs.agent_config.share_pdf_text_in_reading_ai,
            sanitized,
            skills_section,
        )
    };

    let effective_full_text: Option<String> = if share_pdf_text && safe_papers.len() == 1 {
        paper_full_text
            .map(|s| s.trim().chars().take(32_000).collect::<String>())
            .filter(|s| !s.is_empty())
    } else {
        None
    };

    let mut combined_parts: Vec<String> = Vec::new();
    if let Some(sk) = skills_prompt.filter(|s| !s.trim().is_empty()) {
        combined_parts.push(sk);
    }
    if let Some(ex) = extra_instructions.filter(|s| !s.trim().is_empty()) {
        combined_parts.push(ex);
    }
    let combined_extra = (!combined_parts.is_empty()).then(|| combined_parts.join("\n\n"));

    let acp_mgr = acp_state.0.clone();
    let tid = turn_id.unwrap_or_else(|| format!("turn-{}", now_epoch_millis()));
    tauri::async_runtime::spawn_blocking(move || {
        acp_mgr.send_grounded_prompt_with_instructions(
            &cmd,
            &ws_dir,
            cfg_dir.as_deref(),
            &model_id,
            effort,
            &approval_mode,
            &question,
            &safe_papers,
            effective_full_text.as_deref(),
            combined_extra.as_deref(),
            &tid,
            &mut |ev| {
                let _ = app.emit("acp://stream", ev);
            },
        )
    })
    .await
    .map_err(|e| format!("ACP 对话线程异常：{e}"))?
    .map_err(err_str)
}

#[tauri::command]
async fn http_ask_grounded(
    app: tauri::AppHandle,
    state: State<'_, ManagedWorkbench>,
    cancel_state: State<'_, ManagedHttpCancel>,
    question: String,
    paper_ids: Vec<String>,
    history: Option<Vec<ai_http::ChatTurnMessage>>,
    turn_id: Option<String>,
    extra_instructions: Option<String>,
    ephemeral_api_key: Option<String>,
    paper_full_text: Option<String>,
    page_image_data_url: Option<String>,
    pdf_context_note: Option<String>,
) -> Result<HttpAnswerDto, String> {
    let (cfg_dir, ag_cfg, safe_papers) = {
        let ctrl = lock_ctrl(&state)?;
        let prefs = ctrl.app.storage.get_preferences().map_err(err_str)?;
        let raw_papers = if paper_ids.is_empty() {
            ctrl.app.storage.list_papers().map_err(err_str)?
        } else {
            let mut out = Vec::with_capacity(paper_ids.len());
            for id in paper_ids {
                if let Ok(p) = ctrl.app.storage.get_paper(&PaperId(id)) {
                    out.push(p);
                }
            }
            out
        };
        (
            ctrl.config_dir.clone(),
            prefs.agent_config,
            sanitize_papers_for_outbound(raw_papers),
        )
    };

    let ep = resolve_http_endpoint(&ag_cfg, cfg_dir.as_deref(), ephemeral_api_key, None);
    let cited: Vec<PaperId> = safe_papers.iter().take(12).map(|p| p.id.clone()).collect();
    let mut ctx = String::new();
    for p in safe_papers.iter().take(12) {
        let abs: String = p.abstract_text.chars().take(1200).collect();
        ctx.push_str(&format!(
            "- [{}] {} ({}, {}) | DOI: {} | 作者: {}\n  摘要: {}\n",
            p.id.0, p.title, p.venue, p.year, p.doi, p.authors, abs
        ));
    }

    let effective_full_text: Option<String> =
        if ag_cfg.share_pdf_text_in_reading_ai && safe_papers.len() == 1 {
            paper_full_text
                .map(|s| s.trim().chars().take(100_000).collect::<String>())
                .filter(|s| !s.is_empty())
        } else {
            None
        };

    // Place bibliographic metadata + PDF page text inside the byte-stable system prompt
    // so multi-turn follow-ups hit Prefix Prompt Caching on gateways and upstream providers.
    let mut sys_prompt = if effective_full_text.is_some() {
        "你是科研文献工作台 RLA 的专业 AI 伴读助手。请基于下方文献书目、摘要及按页提取的 PDF 正文文本作答；引用具体页码时使用 [P3] 或 P3 标注，方便读者一键回跳；不要捏造未列出的实验数据。用户手写笔记严格保密未提供给你。".to_string()
    } else {
        "你是科研文献工作台 RLA 的专业 AI 伴读助手。仅基于下方允许共享的文献书目与摘要作答，引用文献时使用方括号编号（如 [p01]），不要捏造未列出的实验数据。手写笔记与原始 PDF 字节未提供给你。".to_string()
    };
    sys_prompt.push_str("\n\n## 文献上下文\n");
    sys_prompt.push_str(&ctx);
    if let Some(note) = pdf_context_note.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
        sys_prompt.push_str("\n## PDF 覆盖范围\n");
        sys_prompt.push_str(note);
        sys_prompt.push('\n');
    }
    if let Some(ft) = effective_full_text.as_deref() {
        sys_prompt.push_str("\n## 当前在读文献 PDF 正文文本（按页提取，不含手写笔记）\n");
        sys_prompt.push_str(ft);
        sys_prompt.push('\n');
    }
    if let Some(extra) = extra_instructions.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
        sys_prompt.push_str("\n\n");
        sys_prompt.push_str(extra);
    }

    let mut msgs: Vec<ai_http::ChatTurnMessage> = history
        .unwrap_or_default()
        .into_iter()
        .filter(|m| !m.content.trim().is_empty())
        .map(|mut m| {
            m.image_data_url = None;
            m
        })
        .collect();
    if msgs.len() > 24 {
        let keep_from = msgs.len() - 24;
        msgs.drain(..keep_from);
    }
    msgs.push(ai_http::ChatTurnMessage {
        role: "user".to_string(),
        content: question,
        image_data_url: page_image_data_url.filter(|s| !s.trim().is_empty()),
    });

    let tid = turn_id.unwrap_or_else(|| format!("http-{}", now_epoch_millis()));
    let cancel_reg = cancel_state.0.clone();

    tauri::async_runtime::spawn_blocking(move || {
        let _ = app.emit(
            "acp://stream",
            acp::AcpStreamEventDto {
                turn_id: tid.clone(),
                session_id: String::new(),
                kind: "status".to_string(),
                text: format!("正在通过 {} 流式生成…", ep.engine_label),
                stop_reason: None,
            },
        );
        let res = ai_http::invoke_http_chat_stream(
            &ai_http::HttpChatStreamRequest {
                mode: &ep.mode,
                local_engine: &ep.local_engine,
                protocol: &ep.protocol,
                base_url: &ep.base_url,
                model_id: &ep.model_id,
                api_key: ep.api_key.as_deref(),
                system_prompt: &sys_prompt,
                messages: &msgs,
                turn_id: &tid,
            },
            &cancel_reg,
            &mut |ev| {
                let _ = app.emit(
                    "acp://stream",
                    acp::AcpStreamEventDto {
                        turn_id: tid.clone(),
                        session_id: String::new(),
                        kind: ev.kind.to_string(),
                        text: ev.text,
                        stop_reason: None,
                    },
                );
            },
        )?;
        Ok::<HttpAnswerDto, RlaError>(HttpAnswerDto {
            answer: res.text,
            thought_summary: res.thought_summary,
            cited_papers: cited,
            model_id: res.model_id,
            cancelled: res.cancelled,
        })
    })
    .await
    .map_err(|e| format!("HTTP 流式对话线程异常：{e}"))?
    .map_err(err_str)
}

#[tauri::command]
fn detect_science_skills(
    state: State<'_, ManagedWorkbench>,
) -> Result<science_skills::ScienceSkillsStatusDto, String> {
    let ctrl = lock_ctrl(&state)?;
    let prefs = ctrl.app.storage.get_preferences().map_err(err_str)?;
    Ok(science_skills::detect_science_skills(
        ctrl.config_dir.as_deref(),
        &prefs.agent_config,
    ))
}

#[tauri::command]
async fn install_science_skills(
    state: State<'_, ManagedWorkbench>,
) -> Result<science_skills::ScienceSkillsInstallResultDto, String> {
    let (cfg_dir, ag_cfg) = {
        let ctrl = lock_ctrl(&state)?;
        let prefs = ctrl.app.storage.get_preferences().map_err(err_str)?;
        (
            ctrl.config_dir
                .clone()
                .unwrap_or_else(|| default_app_config_dir(None)),
            prefs.agent_config,
        )
    };
    tauri::async_runtime::spawn_blocking(move || {
        science_skills::install_or_update_science_skills(&cfg_dir, &ag_cfg)
    })
    .await
    .map_err(|e| format!("安装 Science Skills 线程异常：{e}"))?
    .map_err(err_str)
}

#[tauri::command]
async fn search_external_literature(
    state: State<'_, ManagedWorkbench>,
    query: String,
    source: Option<String>,
    limit: Option<u32>,
) -> Result<literature_search::ExternalSearchResultDto, String> {
    let cfg_dir = {
        let ctrl = lock_ctrl(&state)?;
        ctrl.config_dir
            .clone()
            .unwrap_or_else(|| default_app_config_dir(None))
    };
    let openalex_key = secrets::load_secret(&cfg_dir, "literature:openalex")
        .ok()
        .flatten();
    let src = source.unwrap_or_else(|| "all".to_string());
    let lim = limit.unwrap_or(12);
    tauri::async_runtime::spawn_blocking(move || {
        literature_search::search_external_literature(&query, &src, lim, openalex_key.as_deref())
    })
    .await
    .map_err(|e| format!("外部文献检索线程异常：{e}"))?
    .map_err(err_str)
}

#[tauri::command]
async fn enrich_paper_metadata_online(
    state: State<'_, ManagedWorkbench>,
    paper_id: String,
) -> Result<OnlineMetadataEnrichResultDto, String> {
    let (cfg_dir, existing) = {
        let ctrl = lock_ctrl(&state)?;
        let p = ctrl
            .app
            .storage
            .get_paper(&PaperId(paper_id.clone()))
            .map_err(err_str)?;
        (
            ctrl.config_dir
                .clone()
                .unwrap_or_else(|| default_app_config_dir(None)),
            p,
        )
    };
    let openalex_key = secrets::load_secret(&cfg_dir, "literature:openalex")
        .ok()
        .flatten();
    let doi_q = existing.doi.clone();
    let title_q = existing.title.clone();

    let lookup = tauri::async_runtime::spawn_blocking(move || {
        literature_search::lookup_paper_metadata_online(&doi_q, &title_q, openalex_key.as_deref())
    })
    .await
    .map_err(|e| format!("在线补全题录线程异常：{e}"))?
    .map_err(err_str)?;

    let Some((found, source_label)) = lookup else {
        return Ok(OnlineMetadataEnrichResultDto {
            updated: false,
            source: String::new(),
            updated_fields: Vec::new(),
            paper: existing,
            message: "未在 OpenAlex 或 arXiv 中匹配到可信文献记录".to_string(),
        });
    };

    let mut patch = PaperMetadataPatch::default();
    let mut updated_fields = Vec::new();
    let cur_authors = existing.authors.trim();
    if (cur_authors.is_empty() || cur_authors == "本地导入 · 待提取作者")
        && !found.authors.trim().is_empty()
    {
        patch.authors = Some(found.authors.clone());
        updated_fields.push("作者".to_string());
    }
    let cur_venue = existing.venue.trim();
    if (cur_venue.is_empty() || cur_venue == "Local PDF" || cur_venue == "未知期刊")
        && !found.venue.trim().is_empty()
    {
        patch.venue = Some(found.venue.clone());
        updated_fields.push("期刊".to_string());
    }
    if (existing.year == 0 || existing.year == 1970) && found.year > 1900 {
        patch.year = Some(found.year.min(u16::MAX as u32) as u16);
        updated_fields.push("年份".to_string());
    }
    if existing.doi.trim().is_empty() && !found.doi.trim().is_empty() {
        patch.doi = Some(found.doi.clone());
        updated_fields.push("DOI".to_string());
    }
    if existing.url.trim().is_empty() && !found.url.trim().is_empty() {
        patch.url = Some(found.url.clone());
        updated_fields.push("文章链接".to_string());
    }
    let cur_abs = existing.abstract_text.trim();
    if !rla_app::is_useful_abstract(cur_abs) && rla_app::is_useful_abstract(&found.abstract_text) {
        patch.abstract_text = Some(found.abstract_text.clone());
        updated_fields.push("摘要".to_string());
    }
    if existing.keywords.is_empty() && !found.keywords.is_empty() {
        patch.keywords = Some(found.keywords.clone());
        updated_fields.push("关键词".to_string());
    }

    if updated_fields.is_empty() {
        return Ok(OnlineMetadataEnrichResultDto {
            updated: false,
            source: source_label.clone(),
            updated_fields,
            paper: existing,
            message: format!("已在 {source_label} 匹配到文献，但本地已有完整字段，未做覆盖"),
        });
    }

    let mut ctrl = lock_ctrl(&state)?;
    let updated_paper = ctrl
        .update_paper_metadata(PaperId(paper_id), patch)
        .map_err(err_str)?;
    let msg = format!(
        "已通过 {source_label} 补全：{}（未改动笔记）",
        updated_fields.join("、")
    );
    Ok(OnlineMetadataEnrichResultDto {
        updated: true,
        source: source_label,
        updated_fields,
        paper: updated_paper,
        message: msg,
    })
}

#[tauri::command]
async fn import_external_paper(
    state: State<'_, ManagedWorkbench>,
    paper: literature_search::ExternalPaperDto,
    download_oa_pdf: bool,
) -> Result<Paper, String> {
    let (ws_dir, existing_papers) = {
        let ctrl = lock_ctrl(&state)?;
        (
            ctrl.workspace_dir.clone(),
            ctrl.app.storage.list_papers().map_err(err_str)?,
        )
    };
    let clean_doi = literature_search::normalize_doi(&paper.doi);
    if !clean_doi.is_empty() {
        if let Some(dup) = existing_papers.iter().find(|p| {
            literature_search::normalize_doi(&p.doi).eq_ignore_ascii_case(&clean_doi)
        }) {
            return Err(format!(
                "库中已存在相同 DOI 的文献：{}",
                if dup.title_zh.trim().is_empty() {
                    &dup.title
                } else {
                    &dup.title_zh
                }
            ));
        }
    }

    let mut downloaded_pdf_path: Option<String> = None;
    if download_oa_pdf {
        if let Some(pdf_url) = paper.pdf_url.clone().filter(|u| !u.trim().is_empty()) {
            let ws_clone = ws_dir.clone();
            let stem = format!(
                "{}_{}",
                paper.source,
                paper.external_id.replace([':', '/', '.'], "_")
            );
            if let Ok(path) = tauri::async_runtime::spawn_blocking(move || {
                literature_search::download_oa_pdf_to_workspace(&pdf_url, &ws_clone, &stem)
            })
            .await
            .map_err(|e| format!("下载 OA PDF 线程异常：{e}"))?
            {
                downloaded_pdf_path = Some(path.to_string_lossy().into_owned());
            }
        }
    }

    let id_suffix = rla_domain::compute_sha256_hex(
        format!("{}:{}:{}", paper.source, paper.external_id, paper.title).as_bytes(),
    );
    let paper_id = format!("ext-{}", id_suffix[..8].to_ascii_lowercase());
    let new_paper = Paper {
        id: PaperId(paper_id),
        title: paper.title.clone(),
        title_zh: paper.title,
        authors: paper.authors,
        venue: if paper.venue.trim().is_empty() {
            paper.source.clone()
        } else {
            paper.venue
        },
        year: if paper.year == 0 {
            2026
        } else {
            paper.year.min(u16::MAX as u32) as u16
        },
        doi: clean_doi,
        url: paper.url.trim().to_string(),
        categories: vec![CategoryId("inbox".to_string())],
        tags: vec![
            if paper.source == "arxiv" {
                "arXiv".to_string()
            } else {
                "OpenAlex".to_string()
            },
            "待分类".to_string(),
        ],
        reading: ReadingStatus::Unread,
        reading_confirmed_at: None,
        starred: false,
        in_reading: false,
        in_deep_read: false,
        pdf_path: downloaded_pdf_path,
        translated_pdf_path: None,
        abstract_text: paper.abstract_text,
        keywords: paper.keywords,
        handwritten_note: String::new(),
        evidence: Vec::new(),
    };

    let created_id = new_paper.id.clone();
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.app
        .dispatch(AppCommand::ImportPaper {
            paper: Box::new(new_paper),
        })
        .map_err(err_str)?;
    ctrl.app.storage.get_paper(&created_id).map_err(err_str)
}

#[tauri::command]
fn save_ui_session_state(
    ui_state: State<'_, ManagedUiSession>,
    state: serde_json::Value,
) -> Result<(), String> {
    ui_state.0.save(state)
}

#[tauri::command]
fn take_hibernated_ui_state(
    ui_state: State<'_, ManagedUiSession>,
) -> Result<Option<serde_json::Value>, String> {
    Ok(ui_state.0.take())
}

fn handle_window_event(window: &tauri::Window, event: &tauri::WindowEvent) {
    let app = window.app_handle();
    match event {
        tauri::WindowEvent::CloseRequested { api, .. } => {
            if window.label() != tray_hibernation::MAIN_WINDOW_LABEL {
                return;
            }
            let (quitting, close_to_tray) = app
                .try_state::<ManagedTrayHibernation>()
                .map(|s| (s.0.is_quitting(), s.0.close_to_tray()))
                .unwrap_or((false, false));
            if !quitting {
                if close_to_tray {
                    api.prevent_close();
                    if let Some(wv) = app.get_webview_window(window.label()) {
                        tray_hibernation::enter_tray_stage1(app, &wv);
                    }
                } else if let Some(tray_state) = app.try_state::<ManagedTrayHibernation>() {
                    tray_state.0.begin_quit();
                }
            }
        }
        tauri::WindowEvent::Destroyed => {
            if window.label() != tray_hibernation::MAIN_WINDOW_LABEL {
                return;
            }
            let quitting = app
                .try_state::<ManagedTrayHibernation>()
                .map(|s| s.0.is_quitting())
                .unwrap_or(false);
            if quitting {
                tray_hibernation::request_app_quit(app);
            }
        }
        tauri::WindowEvent::Focused(_focused) => {
            #[cfg(target_os = "windows")]
            {
                let is_active = app
                    .try_state::<ManagedTrayHibernation>()
                    .map(|s| s.0.phase() == tray_hibernation::TrayPhase::Active)
                    .unwrap_or(true);
                if is_active {
                    if let Some(wv) = app.get_webview_window(window.label()) {
                        tray_hibernation::set_windows_webview_memory_level(&wv, !*_focused);
                    }
                }
            }
        }
        _ => {}
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_process::init())
        .setup(|app| {
            #[cfg(desktop)]
            app.handle()
                .plugin(tauri_plugin_updater::Builder::new().build())?;
            let doc_dir = app.path().document_dir().ok();
            let app_data_dir = app.path().app_local_data_dir().ok();
            let default_ws = default_documents_workspace_dir(doc_dir);
            let config_dir = default_app_config_dir(app_data_dir);
            if tray_hibernation::try_wake_existing_instance(&config_dir) {
                std::process::exit(0);
            }
            let env_override = std::env::var("RLA_WORKSPACE_DIR")
                .ok()
                .filter(|v| !v.trim().is_empty())
                .map(PathBuf::from);
            let initial_ws = if let Some(override_dir) = env_override {
                override_dir
            } else if let Some(saved_ws) = load_active_workspace_pointer(&config_dir) {
                saved_ws
            } else {
                default_ws.clone()
            };
            let controller = match DesktopController::open_or_init_with_paths(
                initial_ws.clone(),
                default_ws.clone(),
                Some(config_dir.clone()),
            ) {
                Ok(ctrl) => ctrl,
                Err(_) if initial_ws != default_ws => DesktopController::open_or_init_with_paths(
                    default_ws.clone(),
                    default_ws,
                    Some(config_dir.clone()),
                )
                .map_err(|e| std::io::Error::other(err_str(e)))?,
                Err(err) => return Err(std::io::Error::other(err_str(err)).into()),
            };
            let initial_close_to_tray = controller
                .app
                .storage
                .get_preferences()
                .map(|p| p.close_to_tray)
                .unwrap_or(false);
            let tray_ctrl = Arc::new(tray_hibernation::TrayHibernationController::new());
            tray_ctrl.set_close_to_tray(initial_close_to_tray);
            app.manage(ManagedWorkbench(Mutex::new(controller)));
            app.manage(ManagedAcp(Arc::new(acp::AcpSessionManager::new())));
            app.manage(ManagedHttpCancel(Arc::new(
                ai_http::HttpStreamCancelRegistry::new(),
            )));
            app.manage(ManagedSidecarInstaller(Arc::new(
                translator::SidecarInstallManager::new(),
            )));
            app.manage(ManagedTranslator(Arc::new(
                translator::TranslationRunManager::new(),
            )));
            app.manage(ManagedTrayHibernation(tray_ctrl));
            app.manage(ManagedUiSession(Arc::new(
                tray_hibernation::UiSessionStore::new(),
            )));
            if let Some(guard) =
                tray_hibernation::SingleInstanceGuard::start(&config_dir, app.handle().clone())
            {
                app.manage(ManagedSingleInstance(Arc::new(guard)));
            }
            tray_hibernation::setup_system_tray(app, initial_close_to_tray)?;
            Ok(())
        })
        .on_window_event(handle_window_event)
        .invoke_handler(tauri::generate_handler![
            get_workspace_snapshot,
            preview_workspace_target,
            switch_workspace,
            upgrade_workspace_v1_to_v2,
            search_papers,
            set_reading_status,
            toggle_in_reading,
            toggle_in_deep_read,
            toggle_starred,
            update_handwritten_note,
            update_paper_metadata,
            attach_local_pdf,
            attach_translated_pdf,
            import_local_paper,
            read_pdf_bytes,
            read_translated_pdf_bytes,
            upsert_highlight,
            delete_highlight,
            record_reading_activity,
            save_preferences,
            import_custom_media,
            read_custom_media_bytes,
            plan_inbox_classification,
            ai_plan_inbox_classification,
            apply_proposal,
            undo_operation,
            ask_ai_grounded,
            preview_export,
            export_notes_to_file,
            export_png_to_file,
            run_doctor,
            load_demo_data,
            get_saved_secrets,
            save_secret_key,
            clear_secret_key,
            detect_translator_sidecar,
            probe_translator_service,
            install_translator_sidecar,
            cancel_sidecar_install,
            fetch_remote_models,
            translate_paper_pdf,
            cancel_paper_translation,
            probe_zotero_local,
            preview_zotero_library,
            import_zotero_selection,
            acp_probe_and_list_models,
            acp_get_session_status,
            acp_reset_session,
            acp_cancel_turn,
            acp_set_config_option,
            detect_acp_adapters,
            install_acp_adapter,
            acp_ask_grounded,
            http_ask_grounded,
            http_cancel_turn,
            probe_local_gateways,
            list_chat_sessions,
            get_chat_session_messages,
            save_chat_session,
            delete_chat_session,
            open_external_url,
            detect_science_skills,
            install_science_skills,
            search_external_literature,
            enrich_paper_metadata_online,
            import_external_paper,
            get_diagnostics_summary,
            record_frontend_diagnostic,
            clear_session_diagnostics,
            export_diagnostic_log,
            save_ui_session_state,
            take_hibernated_ui_state,
        ])
        .build(build_tauri_context())
        .expect("error while building RLA desktop workbench");

    app.run(|app_handle, event| {
        match event {
            tauri::RunEvent::ExitRequested { code, api, .. } => {
                if code.is_none() {
                    let keep_alive = app_handle
                        .try_state::<ManagedTrayHibernation>()
                        .map(|s| s.0.consume_hibernation_exit_guard())
                        .unwrap_or(false);
                    if keep_alive {
                        api.prevent_exit();
                    }
                }
            }
            #[cfg(target_os = "macos")]
            tauri::RunEvent::Reopen {
                has_visible_windows,
                ..
            } => {
                if !has_visible_windows {
                    tray_hibernation::restore_or_recreate_main_window(app_handle);
                }
            }
            tauri::RunEvent::Exit => {
                tray_hibernation::cleanup_before_exit(app_handle);
            }
            _ => {}
        }
    });
}

fn build_tauri_context() -> tauri::Context<tauri::Wry> {
    tauri::generate_context!()
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    #[test]
    fn desktop_controller_e2e_init_pdf_notes_classify_undo_export_and_doctor() {
        let dir = TempDir::new().unwrap();
        let ws = dir.path().join("desktop-ws");

        let mut ctrl = DesktopController::open_or_init_dir(ws.clone()).unwrap();
        let initial_snap = ctrl.snapshot().unwrap();
        assert_eq!(initial_snap.categories.len(), 1);
        assert_eq!(initial_snap.papers.len(), 0);
        assert!(initial_snap.doctor.integrity_ok);
        assert_eq!(initial_snap.doctor.schema_version, 2);

        let snap = ctrl.load_demo_data().unwrap();
        assert_eq!(snap.categories.len(), 6);
        assert_eq!(snap.papers.len(), 8);

        // Verify toggle_in_reading & save_preferences & custom media import/readback
        let toggled = ctrl.toggle_in_reading(PaperId("p03".to_string())).unwrap();
        assert!(toggled.in_reading);
        let mut prefs = snap.preferences.clone();
        prefs.visual_theme = "grad-blue-leak".to_string();
        prefs.onboarding_done = true;
        let saved_prefs = ctrl.save_preferences(prefs).unwrap();
        assert_eq!(saved_prefs.visual_theme, "grad-blue-leak");

        let png_src = dir.path().join("tiny.png");
        fs::write(&png_src, b"\x89PNG\r\n\x1a\ntest-bytes").unwrap();
        let media_meta = ctrl.import_custom_media(png_src).unwrap();
        let media_bytes = ctrl.read_custom_media_bytes(&media_meta.media_hash).unwrap();
        assert_eq!(media_bytes, b"\x89PNG\r\n\x1a\ntest-bytes");

        // Verify import_local_paper + undo
        let new_pdf = dir.path().join("Novel Catalyst Study.pdf");
        fs::write(&new_pdf, b"%PDF-1.4\n%%EOF\n").unwrap();
        let imported = ctrl.import_local_paper(new_pdf).unwrap();
        assert_eq!(imported.title, "Novel Catalyst Study");
        assert_eq!(ctrl.snapshot().unwrap().papers.len(), 9);
        let import_op = ctrl.snapshot().unwrap().op_logs[0].op_id.clone();
        ctrl.undo_operation(import_op).unwrap();
        assert_eq!(ctrl.snapshot().unwrap().papers.len(), 8);

        // Verify sample PDF attached to p01 is readable and valid %PDF-
        let pdf_bytes = ctrl.read_pdf_bytes(&PaperId("p01".to_string())).unwrap();
        assert!(pdf_bytes.starts_with(b"%PDF-1.4"));

        // Verify handwritten note persistence & FTS5 search
        ctrl.update_handwritten_note(
            PaperId("p01".to_string()),
            "DesktopTauriNotePhrase".to_string(),
        )
        .unwrap();
        let hits = ctrl.search_papers("DesktopTauriNotePhrase".to_string()).unwrap();
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].id.0, "p01");

        // Verify AI inbox organization + apply + undo
        let props = ctrl.plan_inbox_classification().unwrap();
        assert_eq!(props.len(), 1);
        let receipt = ctrl.apply_proposal(props[0].clone(), false).unwrap();
        assert!(receipt.verified);
        assert_eq!(ctrl.search_papers("$in:inbox".to_string()).unwrap().len(), 0);

        ctrl.undo_operation(receipt.op_id).unwrap();
        assert_eq!(ctrl.search_papers("$in:inbox".to_string()).unwrap().len(), 3);

        // Verify exclusive export & overwrite refusal
        let out_md = dir.path().join("desktop-export.md");
        let exp = ctrl
            .export_notes_to_file(
                vec![PaperId("p01".to_string())],
                ExportFormat::Markdown,
                ExportOwnership::Merged,
                true,
                out_md.clone(),
            )
            .unwrap();
        assert_eq!(exp.sha256_hex.len(), 64);
        assert!(fs::read_to_string(&out_md)
            .unwrap()
            .contains("DesktopTauriNotePhrase"));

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

        // Reopening existing directory works cleanly
        drop(ctrl);
        let reopened = DesktopController::open_or_init_dir(ws.clone()).unwrap();
        assert_eq!(reopened.app.storage.list_papers().unwrap().len(), 8);
        assert!(ws.join("logs").join("session-current.jsonl").exists());
    }

    #[test]
    fn embedded_frontend_assets_and_zero_dev_url_configured() {
        let ctx: tauri::Context<tauri::Wry> = build_tauri_context();
        assert!(
            ctx.config().build.dev_url.is_none(),
            "desktop binary must not depend on a localhost dev server"
        );
        assert_eq!(
            ctx.config().app.windows.len(),
            1,
            "platform config merge must replace rather than duplicate the main window"
        );
        let win = &ctx.config().app.windows[0];
        #[cfg(target_os = "macos")]
        {
            assert!(win.decorations, "macOS must use native decorated window for rounded corners and native traffic lights");
            assert_eq!(win.title_bar_style, tauri::TitleBarStyle::Overlay);
            assert!(win.hidden_title);
            let pos = win
                .traffic_light_position
                .as_ref()
                .expect("macOS Overlay window must configure traffic_light_position");
            assert!((pos.x - 18.0).abs() < f64::EPSILON);
            assert!((pos.y - 26.0).abs() < f64::EPSILON);
        }
        #[cfg(not(target_os = "macos"))]
        {
            assert!(!win.decorations);
        }
        let index = ctx
            .assets()
            .get(&"index.html".into())
            .expect("index.html must be embedded from ../dist");
        let html = String::from_utf8_lossy(index.as_ref());
        assert!(html.contains("RLA"));
        assert!(!html.contains("http://localhost"));
        assert!(!html.contains("fonts.googleapis.com"));
        assert!(!html.contains("fonts.gstatic.com"));
    }

    #[test]
    fn updater_config_embedded_with_valid_pubkey_and_safe_default_bundle() {
        let ctx: tauri::Context<tauri::Wry> = build_tauri_context();
        let conf_text = fs::read_to_string(
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tauri.conf.json"),
        )
        .unwrap();
        let conf_json: serde_json::Value = serde_json::from_str(&conf_text).unwrap();
        assert_eq!(
            conf_json["bundle"]["createUpdaterArtifacts"],
            serde_json::Value::Bool(false),
            "default tauri.conf.json must keep createUpdaterArtifacts=false so unsigned local builds succeed"
        );

        let updater_cfg = ctx
            .config()
            .plugins
            .0
            .get("updater")
            .expect("plugins.updater must be configured in tauri.conf.json");
        let endpoints = updater_cfg["endpoints"]
            .as_array()
            .expect("plugins.updater.endpoints must be an array");
        assert!(endpoints.iter().any(|v| {
            v.as_str()
                == Some("https://github.com/dlam12138/RLA/releases/latest/download/latest.json")
        }));
        let pubkey = updater_cfg["pubkey"]
            .as_str()
            .expect("plugins.updater.pubkey must be a string")
            .trim();
        assert!(
            pubkey.starts_with("dW50cnVzdGVkIGNvbW1lbnQ6"),
            "plugins.updater.pubkey must be a base64-encoded minisign public key"
        );

        let overlay_text = fs::read_to_string(
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tauri.updater.conf.json"),
        )
        .unwrap();
        let overlay_json: serde_json::Value = serde_json::from_str(&overlay_text).unwrap();
        assert_eq!(
            overlay_json["bundle"]["createUpdaterArtifacts"],
            serde_json::Value::Bool(true),
            "tauri.updater.conf.json must enable createUpdaterArtifacts=true for signed release builds"
        );
    }

    #[test]
    fn export_png_to_file_validates_signature_writes_exclusively_and_returns_sha256() {
        let dir = TempDir::new().unwrap();
        let target = dir.path().join("brief.png");

        let bad_err = write_png_exclusively(&target, b"not-a-png").unwrap_err();
        assert_eq!(bad_err.code, ErrorCode::InvalidInput);
        assert!(!target.exists());

        let fake_png: Vec<u8> = [
            PNG_SIGNATURE.as_slice(),
            b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00",
        ]
        .concat();
        let receipt = write_png_exclusively(&target, &fake_png).unwrap();
        assert_eq!(receipt.byte_len, fake_png.len());
        assert_eq!(receipt.sha256_hex.len(), 64);
        assert_eq!(fs::read(&target).unwrap(), fake_png);

        let dup_err = write_png_exclusively(&target, &fake_png).unwrap_err();
        assert_eq!(dup_err.code, ErrorCode::TargetAlreadyExists);
    }

    #[test]
    fn documents_workspace_defaults_cleanly_for_windows_and_mac_hints() {
        let win_ws = resolve_documents_workspace_from_hints(
            None,
            None,
            Some("C:\\Users\\Alice"),
            None,
            None,
        );
        assert_eq!(
            win_ws,
            PathBuf::from("C:\\Users\\Alice")
                .join("Documents")
                .join("RLA")
        );

        let mac_hint = resolve_documents_workspace_from_hints(
            None,
            Some(PathBuf::from("/Users/alice/Documents")),
            None,
            Some("/Users/alice"),
            None,
        );
        assert_eq!(mac_hint, PathBuf::from("/Users/alice/Documents").join("RLA"));
    }

    #[test]
    fn switch_workspace_resolution_creates_project_subfolder_without_double_nesting() {
        let temp = tempfile::tempdir().unwrap();
        let parent_dir = temp.path().join("Research");
        fs::create_dir_all(&parent_dir).unwrap();

        // Empty folder gets RLA subfolder
        let resolved = resolve_switch_workspace_dir(&parent_dir, true, None);
        assert_eq!(resolved, parent_dir.join("RLA"));

        // Folder already named RLA (case-insensitive) does not double-nest RLA\RLA
        let already_rla = temp.path().join("rla");
        fs::create_dir_all(&already_rla).unwrap();
        assert_eq!(
            resolve_switch_workspace_dir(&already_rla, true, Some("RLA")),
            already_rla
        );

        // Existing workspace containing rla.sqlite3 opens directly without nesting
        let existing_ws = temp.path().join("LegacyWs");
        fs::create_dir_all(&existing_ws).unwrap();
        fs::write(existing_ws.join(DB_FILENAME), b"sqlite").unwrap();
        assert_eq!(
            resolve_switch_workspace_dir(&existing_ws, true, Some("RLA")),
            existing_ws
        );

        // Custom subfolder name is sanitized and appended
        assert_eq!(
            resolve_switch_workspace_dir(&parent_dir, true, Some("Bio:Lab/01")),
            parent_dir.join("BioLab01")
        );

        // Disabling create_subfolder keeps selected_dir directly
        assert_eq!(
            resolve_switch_workspace_dir(&parent_dir, false, Some("RLA")),
            parent_dir
        );
    }

    #[test]
    fn active_workspace_pointer_persists_across_switch() {
        let temp = tempfile::tempdir().unwrap();
        let ws_a = temp.path().join("WsA");
        let ws_b_parent = temp.path().join("WsBParent");
        fs::create_dir_all(&ws_b_parent).unwrap();
        let cfg_dir = temp.path().join("config");
        let default_ws = temp.path().join("DefaultDocs").join("RLA");

        let mut ctrl = DesktopController::open_or_init_with_paths(
            ws_a,
            default_ws.clone(),
            Some(cfg_dir.clone()),
        )
        .unwrap();
        let ws_b_resolved = resolve_switch_workspace_dir(&ws_b_parent, true, Some("MyRLA"));
        let snap = ctrl.switch_workspace(ws_b_resolved.clone()).unwrap();
        assert_eq!(PathBuf::from(&snap.workspace_dir), ws_b_resolved);
        assert_eq!(
            PathBuf::from(&snap.default_workspace_dir),
            default_ws
        );
        assert_eq!(
            load_active_workspace_pointer(&cfg_dir),
            Some(ws_b_resolved)
        );
    }

    #[test]
    fn legacy_preferences_json_deserializes_with_new_agent_and_ui_defaults() {
        let legacy_json = r#"{
            "theme": "dark",
            "agent_config": {
                "mode": "acp",
                "acp_agent": "claude",
                "thinking_effort": 9
            }
        }"#;
        let mut prefs: AppPreferences = serde_json::from_str(legacy_json).unwrap();
        assert_eq!(prefs.agent_config.custom_protocol, "openai");
        assert!(prefs.agent_config.mcp_server_enabled);
        assert_eq!(prefs.agent_config.min_cluster, 3);
        assert_eq!(prefs.agent_config.max_categories, 2);
        assert!(!prefs.pdf_warm_paper_in_dark);
        assert!(prefs.diagnostic_session_logging);
        assert!(prefs.check_updates_on_startup);
        assert!(!prefs.close_to_tray);

        prefs.agent_config.custom_protocol = "invalid".to_string();
        prefs.agent_config.min_cluster = 0;
        prefs.agent_config.max_categories = 8;
        prefs.sanitize();

        assert_eq!(prefs.agent_config.custom_protocol, "openai");
        assert_eq!(prefs.agent_config.thinking_effort, 4);
        assert_eq!(prefs.agent_config.min_cluster, 2);
        assert_eq!(prefs.agent_config.max_categories, 3);
    }

    #[test]
    fn import_local_paper_extracts_xmp_and_metadata_patch_preserves_notes() {
        let dir = TempDir::new().unwrap();
        let ws = dir.path().join("meta-ws");
        let mut ctrl = DesktopController::open_or_init_dir(ws).unwrap();

        let pdf_path = dir.path().join("fallback_name.pdf");
        let xmp_pdf = br#"%PDF-1.7
1 0 obj << /Type /Metadata /Subtype /XML /Length 420 >> stream
<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
    <rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/">
      <dc:title><rdf:Alt><rdf:li>Isolated Rh-Co Sites for Alkene Hydroformylation</rdf:li></rdf:Alt></dc:title>
      <dc:creator><rdf:Seq><rdf:li>C. Li</rdf:li><rdf:li>M. Zhang</rdf:li></rdf:Seq></dc:creator>
      <prism:doi>10.1021/jacs.5c09999</prism:doi>
      <prism:coverDate>2025-11-02</prism:coverDate>
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta>
endstream endobj
%%EOF"#;
        fs::write(&pdf_path, xmp_pdf).unwrap();

        let imported = ctrl.import_local_paper(pdf_path).unwrap();
        assert_eq!(imported.title, "Isolated Rh-Co Sites for Alkene Hydroformylation");
        assert_eq!(imported.authors, "C. Li, M. Zhang");
        assert_eq!(imported.doi, "10.1021/jacs.5c09999");
        assert_eq!(imported.venue, "J. Am. Chem. Soc.");
        assert_eq!(imported.year, 2025);

        ctrl.update_handwritten_note(imported.id.clone(), "MY_PRIVATE_NOTE_KEEP".to_string())
            .unwrap();
        let updated = ctrl
            .update_paper_metadata(
                imported.id.clone(),
                PaperMetadataPatch {
                    abstract_text: Some("EnrichedUniqueAbstractPhrase for FTS5 indexing.".to_string()),
                    keywords: Some(vec!["Rh-Co".to_string(), "Hydroformylation".to_string()]),
                    ..PaperMetadataPatch::default()
                },
            )
            .unwrap();
        assert_eq!(updated.handwritten_note, "MY_PRIVATE_NOTE_KEEP");
        assert_eq!(updated.keywords, vec!["Rh-Co", "Hydroformylation"]);
        let hits = ctrl
            .search_papers("EnrichedUniqueAbstractPhrase".to_string())
            .unwrap();
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].id, imported.id);
    }

    #[test]
    fn import_local_paper_handles_binary_pdf_and_long_windows_filename() {
        let dir = TempDir::new().unwrap();
        let ws = dir.path().join("bin-ws");
        let mut ctrl = DesktopController::open_or_init_dir(ws.clone()).unwrap();

        let long_stem = "A_Very_Long_Academic_Paper_Filename_".repeat(6);
        assert!(long_stem.len() > 180);
        let pdf_path = dir.path().join(format!("{long_stem}.pdf"));

        let mut pdf = Vec::new();
        pdf.extend_from_slice(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n");
        pdf.extend_from_slice(
            b"1 0 obj << /Type /ObjStm /Filter /FlateDecode /Length 401 >>\nstream\n",
        );
        for i in 0..401u16 {
            pdf.push((0x80 + (i % 128)) as u8);
        }
        pdf.extend_from_slice(b"\nendstream\nendobj\n");
        pdf.extend_from_slice(
            b"2 0 obj << /Title (Binary Safe Import Test Paper) /Author (Alice Chen) /DOI (https://doi.org/10.48550/arXiv.2612.99999) >> endobj\n%%EOF\n",
        );
        fs::write(&pdf_path, &pdf).unwrap();

        // First import verifies bounded destination filename and binary-safe metadata extraction
        let imported = ctrl.import_local_paper(pdf_path.clone()).unwrap();
        assert_eq!(imported.title, "Binary Safe Import Test Paper");
        assert_eq!(imported.authors, "Alice Chen");
        assert_eq!(imported.doi, "10.48550/arXiv.2612.99999");
        assert_eq!(imported.venue, "arXiv");

        let dest_pdf = PathBuf::from(imported.pdf_path.as_ref().unwrap());
        let dest_name = dest_pdf.file_name().unwrap().to_str().unwrap();
        assert!(
            dest_name.len() <= 10 + 1 + MAX_DEST_PDF_STEM_CHARS + 4,
            "destination filename should stay bounded for Windows MAX_PATH, got len {}: {dest_name}",
            dest_name.len()
        );
        assert_eq!(fs::metadata(&dest_pdf).unwrap().len(), pdf.len() as u64);

        // Simulate a partial 0-byte leftover file and re-import; it should be repaired cleanly
        fs::write(&dest_pdf, b"").unwrap();
        assert_eq!(fs::metadata(&dest_pdf).unwrap().len(), 0);
        let reimported = ctrl.import_local_paper(pdf_path).unwrap();
        assert_ne!(reimported.id, imported.id);
        assert_eq!(fs::metadata(&dest_pdf).unwrap().len(), pdf.len() as u64);

        if let Ok(real_pdf) = std::env::var("RLA_VERIFY_REAL_PDF") {
            let real_path = PathBuf::from(real_pdf);
            let real_imported = ctrl.import_local_paper(real_path).unwrap();
            assert!(!real_imported.title.is_empty());
            assert_eq!(
                real_imported.title,
                "Chemically Grounded Agentic Molecular Structure Elucidation from Experimental NMR Data"
            );
            assert!(!real_imported.authors.is_empty());
            assert_eq!(real_imported.doi, "10.48550/arXiv.2612.28288");
            assert_eq!(real_imported.venue, "arXiv");
            assert_eq!(real_imported.year, 2026);
        }
    }

    #[test]
    fn real_ai_acp_inbox_plan_applies_via_gateway_and_undoes_cleanly() {
        let py = crate::proc_util::resolve_executable("python")
            .or_else(|| {
                let p = PathBuf::from(r"D:\anaconda\python.exe");
                p.is_file().then_some(p)
            });
        let Some(py) = py else {
            return;
        };

        let dir = TempDir::new().unwrap();
        let ws = dir.path().join("ai-triage-ws");
        let mut ctrl = DesktopController::open_or_init_dir(ws.clone()).unwrap();
        ctrl.load_demo_data().unwrap();
        ctrl.update_handwritten_note(
            PaperId("p05".to_string()),
            "PRIVATE_NOTE_MUST_NOT_LEAK".to_string(),
        )
        .unwrap();

        let script = dir.path().join("mock_ai_triage_acp.py");
        fs::write(
            &script,
            r#"import json, sys
for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    m = msg.get("method")
    if m == "initialize":
        resp = {"jsonrpc":"2.0","id":mid,"result":{"protocolVersion":1,"agentInfo":{"name":"mock-ai-triage","version":"1.0"}}}
    elif m == "session/new":
        resp = {"jsonrpc":"2.0","id":mid,"result":{"sessionId":"triage-s1"}}
    elif m == "session/prompt":
        prompt_text = msg["params"]["prompt"][0]["text"]
        assert "PRIVATE_NOTE_MUST_NOT_LEAK" not in prompt_text
        plan = 'AI 建议归入已有专题。\n```json\n{"summary":"归类 3 篇待整理文献","new_categories":[],"assignments":[{"paper_id":"p05","categories":["sac"],"tags":["ORR"],"reason":"双原子电催化"},{"paper_id":"p06","categories":["dft"],"tags":["MLIP"],"reason":"机器学习势"},{"paper_id":"p08","categories":["interface"],"tags":["Raman"],"reason":"原位拉曼界面"}]}\n```'
        print(json.dumps({"jsonrpc":"2.0","method":"session/update","params":{"sessionId":"triage-s1","update":{"sessionUpdate":"agent_message_chunk","content":{"type":"text","text":plan}}}}), flush=True)
        resp = {"jsonrpc":"2.0","id":mid,"result":{"stopReason":"end_turn"}}
    else:
        resp = {"jsonrpc":"2.0","id":mid,"error":{"code":-32601,"message":"unknown"}}
    print(json.dumps(resp), flush=True)
"#,
        )
        .unwrap();

        let categories = ctrl.app.storage.list_categories().unwrap();
        let all_papers: Vec<Paper> = ctrl
            .app
            .storage
            .list_papers()
            .unwrap()
            .into_iter()
            .map(|mut p| {
                p.handwritten_note.clear();
                p.pdf_path = None;
                p.translated_pdf_path = None;
                p
            })
            .collect();
        let inbox_id = CategoryId("inbox".to_string());
        let (safe_inbox, safe_existing): (Vec<_>, Vec<_>) = all_papers
            .into_iter()
            .partition(|p| p.categories.contains(&inbox_id));
        assert_eq!(safe_inbox.len(), 3);

        let batch = rla_ai::ClassificationBatchInput {
            existing_categories: categories,
            existing_papers: safe_existing,
            inbox_papers: safe_inbox,
            policy: TaxonomyPolicy::default(),
        };
        let prompt = rla_ai::build_ai_classification_prompt(&batch, "按主题归类", true);
        let cmd = format!("\"{}\" -u \"{}\"", py.display(), script.display());
        let mgr = acp::AcpSessionManager::new();
        let ai_res = mgr
            .send_raw_prompt(
                &cmd,
                &ws,
                None,
                "",
                2,
                "readonly",
                &prompt,
                std::time::Duration::from_secs(15),
                "triage-test-1",
                &mut |_| {},
            )
            .unwrap();
        assert_eq!(ai_res.turn_count, 1);

        let (proposals, explanation) =
            rla_ai::TaxonomyOrganizer::parse_ai_plan_to_proposals(&batch, &ai_res.raw_text, true)
                .unwrap();
        assert_eq!(proposals.len(), 1);
        assert!(explanation.contains("归类 3 篇待整理文献"));

        let receipt = ctrl.apply_proposal(proposals[0].clone(), false).unwrap();
        assert!(receipt.verified);
        assert_eq!(ctrl.search_papers("$in:inbox".to_string()).unwrap().len(), 0);
        // Ensure private note was preserved untouched
        assert_eq!(
            ctrl.app.storage.get_paper(&PaperId("p05".to_string())).unwrap().handwritten_note,
            "PRIVATE_NOTE_MUST_NOT_LEAK"
        );

        ctrl.undo_operation(receipt.op_id).unwrap();
        assert_eq!(ctrl.search_papers("$in:inbox".to_string()).unwrap().len(), 3);
        mgr.reset_session();
    }

    #[test]
    fn validate_external_http_url_allows_http_https_and_blocks_unsafe_schemes() {
        assert_eq!(
            validate_external_http_url("https://doi.org/10.48550/arXiv.2612.28288").unwrap(),
            "https://doi.org/10.48550/arXiv.2612.28288"
        );
        assert_eq!(
            validate_external_http_url("http://arxiv.org/abs/2501.12345").unwrap(),
            "http://arxiv.org/abs/2501.12345"
        );
        assert!(validate_external_http_url("file:///etc/passwd").is_err());
        assert!(validate_external_http_url("javascript:alert(1)").is_err());
        assert!(validate_external_http_url("https://example.com\nfoo").is_err());
        assert!(validate_external_http_url("https://example.com/a b").is_err());
        assert!(validate_external_http_url("").is_err());
    }
}
