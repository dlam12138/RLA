//! Thin CLI entry calling the headless `rla-app` facade with structured JSONL `tracing` logs.

use std::fs::{self, File, OpenOptions};
use std::io;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::{Arc, Mutex};

use rla_app::{AppCommand, AppEvent, WorkbenchApp};
use rla_domain::{ErrorCode, ExportFormat, ExportOwnership, OpId, PaperId, RlaError};
use rla_storage::SqliteStorage;
use tracing::{error, info};
use tracing_subscriber::fmt::writer::MakeWriter;
use tracing_subscriber::layer::SubscriberExt;
use tracing_subscriber::util::SubscriberInitExt;

const DB_FILENAME: &str = "rla.sqlite3";

#[derive(Clone)]
struct JsonlFileWriter {
    file: Arc<Mutex<File>>,
}

struct LockedFileGuard(Arc<Mutex<File>>);

impl io::Write for LockedFileGuard {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        self.0
            .lock()
            .map_err(|_| io::Error::other("log mutex poisoned"))?
            .write(buf)
    }

    fn flush(&mut self) -> io::Result<()> {
        self.0
            .lock()
            .map_err(|_| io::Error::other("log mutex poisoned"))?
            .flush()
    }
}

impl<'a> MakeWriter<'a> for JsonlFileWriter {
    type Writer = LockedFileGuard;

    fn make_writer(&'a self) -> Self::Writer {
        LockedFileGuard(Arc::clone(&self.file))
    }
}

fn init_jsonl_tracing(workspace: &Path) -> Result<(), RlaError> {
    let logs_dir = workspace.join("logs");
    fs::create_dir_all(&logs_dir).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("unable to create logs directory {}: {e}", logs_dir.display()),
            "Ensure workspace path is writable.",
        )
    })?;
    let log_file_path = logs_dir.join("rla.jsonl");
    let file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_file_path)
        .map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("unable to open log file {}: {e}", log_file_path.display()),
                "Check workspace log directory permissions.",
            )
        })?;

    let writer = JsonlFileWriter {
        file: Arc::new(Mutex::new(file)),
    };

    let json_layer = tracing_subscriber::fmt::layer()
        .json()
        .with_writer(writer)
        .with_current_span(true)
        .with_span_list(false);

    let _ = tracing_subscriber::registry()
        .with(tracing_subscriber::EnvFilter::new("info"))
        .with(json_layer)
        .try_init();
    Ok(())
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.is_empty() || matches!(args.first().map(String::as_str), Some("-h" | "--help" | "help"))
    {
        print_usage();
        return ExitCode::SUCCESS;
    }

    let subcmd = args[0].as_str();
    let rest = &args[1..];

    let workspace = match take_required_flag(rest, "--workspace") {
        Ok(p) => PathBuf::from(p),
        Err(msg) => {
            eprintln!("usage_error: {msg}");
            return ExitCode::from(2);
        }
    };

    if subcmd != "init" && !workspace.exists() {
        eprintln!(
            "runtime_error [NotFound]: workspace does not exist: {}",
            workspace.display()
        );
        return ExitCode::from(1);
    }

    if let Err(err) = init_jsonl_tracing(&workspace) {
        eprintln!("runtime_error [{:?}]: {}", err.code, err.message);
        return ExitCode::from(1);
    }

    let db_path = workspace.join(DB_FILENAME);

    let res = match subcmd {
        "init" => run_init(&db_path),
        "doctor" => run_doctor(&db_path),
        "search" => run_search(&db_path, rest),
        "organize-inbox" => run_organize(&db_path, rest),
        "history" => run_history(&db_path),
        "undo" => run_undo(&db_path, rest),
        "export" => run_export(&db_path, rest),
        "attach-pdf" => run_attach_pdf(&db_path, rest),
        "migrate-v1-to-v2" => run_migrate_v1_to_v2(&db_path),
        _ => {
            eprintln!("usage_error: unknown subcommand '{subcmd}'");
            return ExitCode::from(2);
        }
    };

    match res {
        Ok(code) => code,
        Err(err) => {
            error!(code = ?err.code, message = %err.message, "command failed");
            eprintln!("runtime_error [{:?}]: {} ({})", err.code, err.message, err.remediation);
            ExitCode::from(1)
        }
    }
}

fn run_init(db_path: &Path) -> Result<ExitCode, RlaError> {
    let storage = SqliteStorage::init_new(db_path, "rla-local-workspace")?;
    let mut app = WorkbenchApp::new(storage);
    let events = app.dispatch(AppCommand::InitDemoData)?;
    if let Some(AppEvent::DemoInitialized {
        category_count,
        paper_count,
    }) = events.first()
    {
        let out = serde_json::json!({
            "status": "initialized",
            "db_path": db_path.display().to_string(),
            "category_count": category_count,
            "paper_count": paper_count
        });
        info!(db = %db_path.display(), papers = paper_count, "initialized demo workspace");
        println!("{}", serde_json::to_string_pretty(&out).unwrap_or_default());
    }
    Ok(ExitCode::SUCCESS)
}

fn run_doctor(db_path: &Path) -> Result<ExitCode, RlaError> {
    let storage = SqliteStorage::open_existing(db_path)?;
    let mut app = WorkbenchApp::new(storage);
    let events = app.dispatch(AppCommand::RunDoctor)?;
    if let Some(AppEvent::DoctorReport(report)) = events.first() {
        info!(schema = report.schema_version, integrity = report.integrity_ok, "doctor checked");
        println!("{}", serde_json::to_string_pretty(report).unwrap_or_default());
    }
    Ok(ExitCode::SUCCESS)
}

fn run_search(db_path: &Path, args: &[String]) -> Result<ExitCode, RlaError> {
    let query = take_optional_flag(args, "--query").unwrap_or_default();
    let storage = SqliteStorage::open_existing(db_path)?;
    let mut app = WorkbenchApp::new(storage);
    let events = app.dispatch(AppCommand::SearchPapers { query })?;
    if let Some(AppEvent::PapersFound(papers)) = events.first() {
        println!("{}", serde_json::to_string_pretty(papers).unwrap_or_default());
    }
    Ok(ExitCode::SUCCESS)
}

fn run_organize(db_path: &Path, args: &[String]) -> Result<ExitCode, RlaError> {
    let apply = has_flag(args, "--apply");
    let storage = SqliteStorage::open_existing(db_path)?;
    let mut app = WorkbenchApp::new(storage);
    let events = app.dispatch(AppCommand::PlanInboxClassification)?;
    let proposals = match events.into_iter().next() {
        Some(AppEvent::ProposalsGenerated(p)) => p,
        _ => Vec::new(),
    };

    if !apply {
        let out = serde_json::json!({ "mode": "preview", "proposals": proposals });
        println!("{}", serde_json::to_string_pretty(&out).unwrap_or_default());
        return Ok(ExitCode::SUCCESS);
    }

    let mut receipts = Vec::new();
    for prop in proposals {
        let evs = app.dispatch(AppCommand::ApplyProposal {
            proposal: Box::new(prop),
            explicit_outbound_confirmed: false,
        })?;
        if let Some(AppEvent::ProposalApplied(r)) = evs.into_iter().next() {
            receipts.push(serde_json::json!({
                "op_id": r.op_id.0,
                "plan_digest_hex": r.plan_digest_hex,
                "verified": r.verified
            }));
        }
    }
    let out = serde_json::json!({ "mode": "applied", "receipts": receipts });
    println!("{}", serde_json::to_string_pretty(&out).unwrap_or_default());
    Ok(ExitCode::SUCCESS)
}

fn run_history(db_path: &Path) -> Result<ExitCode, RlaError> {
    let storage = SqliteStorage::open_existing(db_path)?;
    let mut app = WorkbenchApp::new(storage);
    let events = app.dispatch(AppCommand::ListOpLogs)?;
    if let Some(AppEvent::OpLogsListed(logs)) = events.first() {
        println!("{}", serde_json::to_string_pretty(logs).unwrap_or_default());
    }
    Ok(ExitCode::SUCCESS)
}

fn run_undo(db_path: &Path, args: &[String]) -> Result<ExitCode, RlaError> {
    let op_id = match take_required_flag(args, "--op-id") {
        Ok(v) => OpId(v),
        Err(msg) => {
            eprintln!("usage_error: {msg}");
            return Ok(ExitCode::from(2));
        }
    };
    let storage = SqliteStorage::open_existing(db_path)?;
    let mut app = WorkbenchApp::new(storage);
    app.dispatch(AppCommand::UndoOperation {
        op_id: op_id.clone(),
    })?;
    let out = serde_json::json!({ "status": "undone", "op_id": op_id.0 });
    println!("{}", serde_json::to_string_pretty(&out).unwrap_or_default());
    Ok(ExitCode::SUCCESS)
}

fn run_export(db_path: &Path, args: &[String]) -> Result<ExitCode, RlaError> {
    let format_raw = take_optional_flag(args, "--format").unwrap_or_else(|| "markdown".to_string());
    let format = match format_raw.as_str() {
        "markdown" | "md" => ExportFormat::Markdown,
        "html" => ExportFormat::PrintHtml,
        "bibtex" | "bib" => ExportFormat::Bibtex,
        "csl" => ExportFormat::CslJson,
        other => {
            eprintln!("usage_error: unsupported --format '{other}'");
            return Ok(ExitCode::from(2));
        }
    };

    let own_raw = take_optional_flag(args, "--ownership").unwrap_or_else(|| "merged".to_string());
    let ownership = match own_raw.as_str() {
        "merged" => ExportOwnership::Merged,
        "handwritten" => ExportOwnership::HandwrittenOnly,
        "generated" => ExportOwnership::GeneratedOnly,
        other => {
            eprintln!("usage_error: unsupported --ownership '{other}'");
            return Ok(ExitCode::from(2));
        }
    };

    let output_path = take_optional_flag(args, "--output").map(PathBuf::from);
    let storage = SqliteStorage::open_existing(db_path)?;
    let mut app = WorkbenchApp::new(storage);
    let events = app.dispatch(AppCommand::ExportNotes {
        paper_ids: Vec::new(),
        format,
        ownership,
        obsidian_links: true,
        output_path,
    })?;

    if let Some(AppEvent::NotesExported { content, receipt }) = events.into_iter().next() {
        if let Some(text) = content {
            println!("{text}");
        } else {
            println!("{}", serde_json::to_string_pretty(&receipt).unwrap_or_default());
        }
    }
    Ok(ExitCode::SUCCESS)
}

fn run_attach_pdf(db_path: &Path, args: &[String]) -> Result<ExitCode, RlaError> {
    let paper_id = match take_required_flag(args, "--paper-id") {
        Ok(v) => PaperId(v),
        Err(msg) => {
            eprintln!("usage_error: {msg}");
            return Ok(ExitCode::from(2));
        }
    };
    let pdf_path = match take_required_flag(args, "--pdf") {
        Ok(v) => PathBuf::from(v),
        Err(msg) => {
            eprintln!("usage_error: {msg}");
            return Ok(ExitCode::from(2));
        }
    };

    let storage = SqliteStorage::open_existing(db_path)?;
    let mut app = WorkbenchApp::new(storage);
    let events = app.dispatch(AppCommand::AttachLocalPdf {
        paper_id: paper_id.clone(),
        pdf_path: pdf_path.clone(),
    })?;

    if let Some(AppEvent::PaperUpdated(paper)) = events.into_iter().next() {
        let out = serde_json::json!({
            "status": "attached",
            "paper_id": paper.id.0,
            "pdf_path": paper.pdf_path,
        });
        info!(paper_id = %paper.id.0, pdf_path = %pdf_path.display(), "attached local pdf");
        println!("{}", serde_json::to_string_pretty(&out).unwrap_or_default());
    }
    Ok(ExitCode::SUCCESS)
}

fn run_migrate_v1_to_v2(db_path: &Path) -> Result<ExitCode, RlaError> {
    let backup_path = SqliteStorage::backup_and_upgrade_v1_to_v2(db_path)?;
    let out = serde_json::json!({
        "status": "upgraded",
        "from_version": 1,
        "to_version": 2,
        "db_path": db_path.display().to_string(),
        "backup_path": backup_path.display().to_string(),
    });
    info!(db = %db_path.display(), backup = %backup_path.display(), "upgraded sqlite v1 -> v2");
    println!("{}", serde_json::to_string_pretty(&out).unwrap_or_default());
    Ok(ExitCode::SUCCESS)
}

fn take_required_flag(args: &[String], flag: &str) -> Result<String, String> {
    take_optional_flag(args, flag).ok_or_else(|| format!("missing required flag {flag}"))
}

fn take_optional_flag(args: &[String], flag: &str) -> Option<String> {
    let mut idx = 0;
    while idx + 1 < args.len() {
        if args[idx] == flag {
            return Some(args[idx + 1].clone());
        }
        idx += 1;
    }
    None
}

fn has_flag(args: &[String], flag: &str) -> bool {
    args.iter().any(|a| a == flag)
}

fn print_usage() {
    println!(
        "rla-cli — RLA M1 headless workbench CLI\n\n\
         Subcommands:\n\
           init --workspace <DIR>\n\
           doctor --workspace <DIR>\n\
           search --workspace <DIR> [--query <TEXT>]\n\
           organize-inbox --workspace <DIR> [--apply]\n\
           history --workspace <DIR>\n\
           undo --workspace <DIR> --op-id <OP_ID>\n\
           export --workspace <DIR> --format markdown|html|bibtex|csl [--ownership merged|handwritten|generated] [--output <NEW_FILE>]\n\
           attach-pdf --workspace <DIR> --paper-id <ID> --pdf <LOCAL_PDF_PATH>\n\
           migrate-v1-to-v2 --workspace <DIR>"
    );
}
