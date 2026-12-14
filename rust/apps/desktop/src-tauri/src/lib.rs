//! Tauri 2 desktop host binding typed IPC commands directly to the headless `rla-app` facade.
//!
//! Zero localhost HTTP server is started; all frontend-to-Rust calls flow through Tauri IPC.

use std::fs::{self, File, OpenOptions};
use std::io;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};

use rla_app::{
    read_bounded_pdf_bytes, write_sample_demo_pdf, AppCommand, AppEvent, WorkbenchApp,
};
use rla_domain::{
    Category, DoctorStorageStatus, ErrorCode, ExportFormat, ExportOwnership, ExportReceipt, OpId,
    Paper, PaperId, Proposal, ReadingStatus, RlaError,
};
use rla_gateway::ExecutionReceipt;
use rla_storage::{OpLogEntry, SqliteStorage, StoragePort};
use serde::{Deserialize, Serialize};
use tauri::State;
use tracing::{error, info};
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

pub fn default_workspace_dir() -> PathBuf {
    if let Ok(explicit) = std::env::var("RLA_WORKSPACE_DIR") {
        let trimmed = explicit.trim();
        if !trimmed.is_empty() {
            return PathBuf::from(trimmed);
        }
    }
    if let Ok(local_app) = std::env::var("LOCALAPPDATA") {
        if !local_app.trim().is_empty() {
            return PathBuf::from(local_app).join("RLA").join("demo-workbench");
        }
    }
    std::env::temp_dir().join("rla-demo-workbench")
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WorkspaceSnapshotDto {
    pub workspace_dir: String,
    pub categories: Vec<Category>,
    pub papers: Vec<Paper>,
    pub op_logs: Vec<OpLogEntry>,
    pub doctor: DoctorStorageStatus,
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
pub struct ExportPreviewDto {
    pub content: String,
    pub receipt: ExportReceipt,
}

pub struct DesktopController {
    pub workspace_dir: PathBuf,
    pub app: WorkbenchApp<SqliteStorage>,
}

impl DesktopController {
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
            let storage = SqliteStorage::init_new(&db_path, "rla-desktop-workbench")?;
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
        info!(workspace = %workspace_dir.display(), "desktop workbench initialized");
        Ok(Self { workspace_dir, app })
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
        let op_logs = match self.app.dispatch(AppCommand::ListOpLogs)?.into_iter().next() {
            Some(AppEvent::OpLogsListed(l)) => l,
            _ => Vec::new(),
        };
        let doctor = self.run_doctor()?;
        Ok(WorkspaceSnapshotDto {
            workspace_dir: self.workspace_dir.display().to_string(),
            categories,
            papers,
            op_logs,
            doctor,
        })
    }

    pub fn switch_workspace(&mut self, new_dir: PathBuf) -> Result<WorkspaceSnapshotDto, RlaError> {
        let mut next = Self::open_or_init_dir(new_dir)?;
        let snap = next.snapshot()?;
        *self = next;
        Ok(snap)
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

fn err_str(err: RlaError) -> String {
    error!(code = ?err.code, message = %err.message, "desktop command error");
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
fn switch_workspace(
    state: State<'_, ManagedWorkbench>,
    workspace_dir: String,
) -> Result<WorkspaceSnapshotDto, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.switch_workspace(PathBuf::from(workspace_dir)).map_err(err_str)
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
fn update_handwritten_note(
    state: State<'_, ManagedWorkbench>,
    paper_id: String,
    note: String,
) -> Result<Paper, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.update_handwritten_note(PaperId(paper_id), note).map_err(err_str)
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

#[tauri::command]
fn run_doctor(state: State<'_, ManagedWorkbench>) -> Result<DoctorStorageStatus, String> {
    let mut ctrl = lock_ctrl(&state)?;
    ctrl.run_doctor().map_err(err_str)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let ws = default_workspace_dir();
    let controller = DesktopController::open_or_init_dir(ws)
        .expect("failed to initialize RLA desktop workspace");

    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(ManagedWorkbench(Mutex::new(controller)))
        .invoke_handler(tauri::generate_handler![
            get_workspace_snapshot,
            switch_workspace,
            search_papers,
            set_reading_status,
            toggle_starred,
            update_handwritten_note,
            attach_local_pdf,
            read_pdf_bytes,
            plan_inbox_classification,
            apply_proposal,
            undo_operation,
            ask_ai_grounded,
            preview_export,
            export_notes_to_file,
            run_doctor,
        ])
        .run(tauri::generate_context!())
        .expect("error while running RLA desktop workbench");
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
        let snap = ctrl.snapshot().unwrap();
        assert_eq!(snap.categories.len(), 4);
        assert_eq!(snap.papers.len(), 8);
        assert!(snap.doctor.integrity_ok);
        assert_eq!(snap.doctor.schema_version, 1);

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
        assert!(ws.join("logs").join("rla.jsonl").exists());
    }

    #[test]
    fn embedded_frontend_assets_and_zero_dev_url_configured() {
        let ctx: tauri::Context<tauri::Wry> = tauri::generate_context!();
        assert!(
            ctx.config().build.dev_url.is_none(),
            "desktop binary must not depend on a localhost dev server"
        );
        let index = ctx
            .assets()
            .get(&"index.html".into())
            .expect("index.html must be embedded from ../dist");
        let html = String::from_utf8_lossy(index.as_ref());
        assert!(html.contains("RLA."));
        assert!(!html.contains("http://localhost"));
    }
}
