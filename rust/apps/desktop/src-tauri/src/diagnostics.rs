use std::collections::{BTreeMap, VecDeque};
use std::fmt;
use std::fs::{self, File, OpenOptions};
use std::io::Write;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, OnceLock};

use rla_domain::{compute_sha256_hex, DoctorStorageStatus, ErrorCode, RlaError};
use serde::{Deserialize, Serialize};
use tracing::field::{Field, Visit};
use tracing::{Event, Level, Subscriber};
use tracing_subscriber::layer::{Context, SubscriberExt};
use tracing_subscriber::util::SubscriberInitExt;
use tracing_subscriber::Layer;

pub const KNOWN_MODULES: [&str; 9] = [
    "app",
    "storage",
    "gateway",
    "pdf",
    "translator",
    "acp",
    "zotero",
    "models",
    "frontend",
];

const MAX_SESSION_ENTRIES: usize = 2000;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DiagnosticEntryDto {
    pub seq: u64,
    pub timestamp_utc: String,
    pub level: String,
    pub module: String,
    pub message: String,
    pub detail: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DiagnosticSummaryDto {
    pub session_id: String,
    pub started_at_utc: String,
    pub enabled: bool,
    pub total_entries: usize,
    pub module_counts: BTreeMap<String, usize>,
    pub recent_entries: Vec<DiagnosticEntryDto>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DiagnosticExportReceiptDto {
    pub output_path: String,
    pub sha256_hex: String,
    pub byte_len: usize,
    pub entry_count: usize,
    pub session_id: String,
    pub selected_modules: Vec<String>,
}

fn epoch_millis_and_utc_iso() -> (u128, String) {
    let dur = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default();
    let millis = dur.as_millis();
    let secs = dur.as_secs();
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
    (
        millis,
        format!("{year:04}-{m:02}-{d:02}T{hh:02}:{mm:02}:{ss:02}Z"),
    )
}

fn is_token_char(b: u8) -> bool {
    b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.' | b':' | b'/')
}

fn redact_after_prefix(input: &str, prefix: &str, preserve_prefix: bool) -> String {
    let lower = input.to_ascii_lowercase();
    let needle = prefix.to_ascii_lowercase();
    let mut out = String::with_capacity(input.len());
    let mut cursor = 0usize;

    while let Some(rel) = lower[cursor..].find(&needle) {
        let match_start = cursor + rel;
        let value_start = match_start + needle.len();
        if !lower.is_char_boundary(match_start) || !lower.is_char_boundary(value_start) {
            out.push_str(&input[cursor..]);
            return out;
        }
        out.push_str(&input[cursor..match_start]);
        if preserve_prefix {
            out.push_str(&input[match_start..value_start]);
        }

        let rest = &input[value_start..];
        let mut consumed = 0usize;
        let bytes = rest.as_bytes();
        while consumed < bytes.len() && bytes[consumed].is_ascii_whitespace() {
            if preserve_prefix {
                out.push(bytes[consumed] as char);
            }
            consumed += 1;
        }
        if consumed < bytes.len() && (bytes[consumed] == b'"' || bytes[consumed] == b'\'') {
            let quote = bytes[consumed];
            consumed += 1;
            while consumed < bytes.len() && bytes[consumed] != quote {
                consumed += 1;
            }
            if consumed < bytes.len() {
                consumed += 1;
            }
        } else {
            while consumed < bytes.len() && is_token_char(bytes[consumed]) {
                consumed += 1;
            }
        }
        out.push_str("[REDACTED]");
        cursor = value_start + consumed;
    }

    out.push_str(&input[cursor..]);
    out
}

pub fn scrub_sensitive_text(input: &str) -> String {
    let mut s = input.to_string();
    for (prefix, keep) in [
        ("Bearer ", true),
        ("bearer ", true),
        ("DEEPSEEK_API_KEY=", true),
        ("OPENAI_API_KEY=", true),
        ("DEEPL_AUTH_KEY=", true),
        ("ANTHROPIC_API_KEY=", true),
        ("PDF2ZH_OPENAI_COMPATIBLE_API_KEY=", true),
        ("PDF2ZH_DEEPSEEK_API_KEY=", true),
        ("PDF2ZH_OPENAI_API_KEY=", true),
        ("PDF2ZH_DEEPL_AUTH_KEY=", true),
        ("x-api-key:", true),
        ("api_key=", true),
        ("api_key:", true),
    ] {
        s = redact_after_prefix(&s, prefix, keep);
    }

    // Also scrub standalone `sk-...` tokens (>= 8 trailing token chars)
    let mut final_out = String::with_capacity(s.len());
    let mut idx = 0usize;
    while let Some(rel) = s[idx..].find("sk-") {
        let start = idx + rel;
        let prev_ok = start == 0
            || !s.as_bytes()[start - 1].is_ascii_alphanumeric();
        let after = start + 3;
        let mut end = after;
        while end < s.len() && (s.as_bytes()[end].is_ascii_alphanumeric() || matches!(s.as_bytes()[end], b'-' | b'_')) {
            end += 1;
        }
        if prev_ok && end - after >= 8 {
            final_out.push_str(&s[idx..start]);
            final_out.push_str("sk-[REDACTED]");
            idx = end;
        } else {
            final_out.push_str(&s[idx..after]);
            idx = after;
        }
    }
    final_out.push_str(&s[idx..]);
    final_out
}

pub fn normalize_module_name(raw: &str) -> String {
    let lower = raw.trim().to_ascii_lowercase();
    if KNOWN_MODULES.contains(&lower.as_str()) {
        lower
    } else {
        "app".to_string()
    }
}

pub fn map_tracing_target_to_module(target: &str) -> &'static str {
    let t = target.to_ascii_lowercase();
    if t.contains("zotero") {
        "zotero"
    } else if t.contains("translator") || t.contains("rla_connectors") {
        "translator"
    } else if t.contains("acp") || t.contains("rla_ai") {
        "acp"
    } else if t.contains("models") {
        "models"
    } else if t.contains("rla_storage") {
        "storage"
    } else if t.contains("rla_gateway") {
        "gateway"
    } else if t.contains("rla_pdf") {
        "pdf"
    } else if t.contains("frontend") {
        "frontend"
    } else {
        "app"
    }
}

struct InnerDiagnostics {
    next_seq: u64,
    entries: VecDeque<DiagnosticEntryDto>,
    file: Option<File>,
}

pub struct SessionDiagnostics {
    pub session_id: String,
    pub started_at_utc: String,
    enabled: AtomicBool,
    inner: Mutex<InnerDiagnostics>,
}

static GLOBAL_DIAGNOSTICS: OnceLock<SessionDiagnostics> = OnceLock::new();
static TRACING_INIT: OnceLock<()> = OnceLock::new();

impl Default for SessionDiagnostics {
    fn default() -> Self {
        Self::new()
    }
}

impl SessionDiagnostics {
    pub fn new() -> Self {
        let (millis, iso) = epoch_millis_and_utc_iso();
        Self {
            session_id: format!("sess-{millis}-{}", std::process::id()),
            started_at_utc: iso,
            enabled: AtomicBool::new(true),
            inner: Mutex::new(InnerDiagnostics {
                next_seq: 1,
                entries: VecDeque::with_capacity(256),
                file: None,
            }),
        }
    }

    pub fn global() -> &'static Self {
        GLOBAL_DIAGNOSTICS.get_or_init(Self::new)
    }

    pub fn is_enabled(&self) -> bool {
        self.enabled.load(Ordering::Relaxed)
    }

    pub fn set_enabled(&self, enabled: bool) {
        self.enabled.store(enabled, Ordering::Relaxed);
    }

    pub fn attach_workspace_session_log(&self, workspace_dir: &Path) -> Result<(), RlaError> {
        let logs_dir = workspace_dir.join("logs");
        fs::create_dir_all(&logs_dir).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("无法创建诊断日志目录 {}：{e}", logs_dir.display()),
                "确认当前工作区目录具备写权限。",
            )
        })?;

        let log_path = logs_dir.join("session-current.jsonl");
        let mut file = OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(true)
            .open(&log_path)
            .map_err(|e| {
                RlaError::new(
                    ErrorCode::IoError,
                    format!("无法初始化当前会话日志文件 {}：{e}", log_path.display()),
                    "检查文件权限或磁盘空间。",
                )
            })?;

        let Ok(mut guard) = self.inner.lock() else {
            return Ok(());
        };
        let header = serde_json::json!({
            "type": "session_start",
            "session_id": self.session_id,
            "started_at_utc": self.started_at_utc,
            "workspace_dir": workspace_dir.display().to_string(),
        });
        if let Ok(line) = serde_json::to_string(&header) {
            let _ = writeln!(file, "{line}");
        }
        for entry in &guard.entries {
            if let Ok(line) = serde_json::to_string(entry) {
                let _ = writeln!(file, "{line}");
            }
        }
        let _ = file.flush();
        guard.file = Some(file);
        Ok(())
    }

    pub fn record(&self, module: &str, level: &str, message: impl AsRef<str>, detail: Option<&str>) {
        if !self.is_enabled() {
            return;
        }
        let (_, ts) = epoch_millis_and_utc_iso();
        let mod_name = normalize_module_name(module);
        let lvl = match level.trim().to_ascii_lowercase().as_str() {
            "warn" | "warning" => "warn",
            "error" | "err" => "error",
            _ => "info",
        }
        .to_string();
        let msg = scrub_sensitive_text(message.as_ref().trim());
        let det = detail
            .map(|d| scrub_sensitive_text(d.trim()))
            .unwrap_or_default();

        let Ok(mut guard) = self.inner.lock() else {
            return;
        };
        let seq = guard.next_seq;
        guard.next_seq += 1;
        let entry = DiagnosticEntryDto {
            seq,
            timestamp_utc: ts,
            level: lvl,
            module: mod_name,
            message: msg,
            detail: det,
        };
        if let Some(f) = guard.file.as_mut() {
            if let Ok(line) = serde_json::to_string(&entry) {
                let _ = writeln!(f, "{line}");
                let _ = f.flush();
            }
        }
        if guard.entries.len() >= MAX_SESSION_ENTRIES {
            guard.entries.pop_front();
        }
        guard.entries.push_back(entry);
    }

    pub fn clear(&self) {
        let Ok(mut guard) = self.inner.lock() else {
            return;
        };
        guard.entries.clear();
        if let Some(f) = guard.file.as_mut() {
            let _ = f.set_len(0);
            let _ = std::io::Seek::seek(f, std::io::SeekFrom::Start(0));
            let header = serde_json::json!({
                "type": "session_cleared",
                "session_id": self.session_id,
                "cleared_at_utc": epoch_millis_and_utc_iso().1,
            });
            if let Ok(line) = serde_json::to_string(&header) {
                let _ = writeln!(f, "{line}");
            }
            let _ = f.flush();
        }
    }

    pub fn summary(&self, recent_limit: usize) -> DiagnosticSummaryDto {
        let mut counts: BTreeMap<String, usize> = KNOWN_MODULES
            .iter()
            .map(|m| ((*m).to_string(), 0usize))
            .collect();
        let Ok(guard) = self.inner.lock() else {
            return DiagnosticSummaryDto {
                session_id: self.session_id.clone(),
                started_at_utc: self.started_at_utc.clone(),
                enabled: self.is_enabled(),
                total_entries: 0,
                module_counts: counts,
                recent_entries: Vec::new(),
            };
        };
        for e in &guard.entries {
            *counts.entry(e.module.clone()).or_insert(0) += 1;
        }
        let total = guard.entries.len();
        let skip = total.saturating_sub(recent_limit);
        let recent_entries: Vec<DiagnosticEntryDto> = guard
            .entries
            .iter()
            .skip(skip)
            .cloned()
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect();

        DiagnosticSummaryDto {
            session_id: self.session_id.clone(),
            started_at_utc: self.started_at_utc.clone(),
            enabled: self.is_enabled(),
            total_entries: total,
            module_counts: counts,
            recent_entries,
        }
    }

    pub fn export_to_file(
        &self,
        selected_modules: &[String],
        output_path: &Path,
        workspace_dir: &Path,
        doctor: &DoctorStorageStatus,
        sidecar_summary: Option<serde_json::Value>,
        zotero_summary: Option<serde_json::Value>,
    ) -> Result<DiagnosticExportReceiptDto, RlaError> {
        let normalized_filter: Vec<String> = selected_modules
            .iter()
            .map(|m| normalize_module_name(m))
            .filter(|m| !m.is_empty())
            .collect();

        let entries: Vec<DiagnosticEntryDto> = {
            let guard = self.inner.lock().map_err(|_| {
                RlaError::new(
                    ErrorCode::StorageIntegrityError,
                    "诊断日志互斥锁异常",
                    "请重启应用后重试。",
                )
            })?;
            guard
                .entries
                .iter()
                .filter(|e| normalized_filter.is_empty() || normalized_filter.contains(&e.module))
                .cloned()
                .collect()
        };

        let mut module_counts: BTreeMap<String, usize> = BTreeMap::new();
        for e in &entries {
            *module_counts.entry(e.module.clone()).or_insert(0) += 1;
        }

        let effective_modules = if normalized_filter.is_empty() {
            KNOWN_MODULES.iter().map(|s| (*s).to_string()).collect()
        } else {
            normalized_filter
        };

        let payload = serde_json::json!({
            "schema": "rla-session-diagnostics-v1",
            "session_id": self.session_id,
            "started_at_utc": self.started_at_utc,
            "exported_at_utc": epoch_millis_and_utc_iso().1,
            "logging_enabled": self.is_enabled(),
            "app_version": env!("CARGO_PKG_VERSION"),
            "platform": format!("{}-{}", std::env::consts::OS, std::env::consts::ARCH),
            "workspace_dir": workspace_dir.display().to_string(),
            "selected_modules": effective_modules,
            "doctor": doctor,
            "sidecar": sidecar_summary,
            "zotero": zotero_summary,
            "module_counts": module_counts,
            "entry_count": entries.len(),
            "entries": entries,
        });

        let json_str = serde_json::to_string_pretty(&payload).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("序列化诊断日志失败：{e}"),
                "请重试导出。",
            )
        })?;
        let bytes = json_str.as_bytes();
        let sha = compute_sha256_hex(bytes);

        if let Some(parent) = output_path.parent() {
            if !parent.as_os_str().is_empty() {
                fs::create_dir_all(parent).map_err(|e| {
                    RlaError::new(
                        ErrorCode::IoError,
                        format!("无法创建导出目录 {}：{e}", parent.display()),
                        "请选择可写目录。",
                    )
                })?;
            }
        }

        let mut f = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(output_path)
            .map_err(|e| {
                let code = if e.kind() == std::io::ErrorKind::AlreadyExists {
                    ErrorCode::TargetAlreadyExists
                } else {
                    ErrorCode::IoError
                };
                RlaError::new(
                    code,
                    format!("导出诊断文件失败（仅支持新建排他文件）：{e}"),
                    "请选择尚不存在的新文件名进行导出。",
                )
            })?;
        f.write_all(bytes).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("写入诊断日志文件失败：{e}"),
                "检查磁盘空间后重试。",
            )
        })?;
        f.sync_all().map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("落盘诊断日志文件失败：{e}"),
                "检查文件系统状态。",
            )
        })?;

        Ok(DiagnosticExportReceiptDto {
            output_path: output_path.display().to_string(),
            sha256_hex: sha,
            byte_len: bytes.len(),
            entry_count: payload
                .get("entry_count")
                .and_then(serde_json::Value::as_u64)
                .unwrap_or(0) as usize,
            session_id: self.session_id.clone(),
            selected_modules: effective_modules,
        })
    }
}

struct EventFieldCollector {
    message: String,
    fields: Vec<String>,
}

impl Visit for EventFieldCollector {
    fn record_debug(&mut self, field: &Field, value: &dyn fmt::Debug) {
        let rendered = format!("{value:?}");
        if field.name() == "message" {
            self.message = rendered.trim_matches('"').to_string();
        } else {
            self.fields.push(format!("{}={rendered}", field.name()));
        }
    }

    fn record_str(&mut self, field: &Field, value: &str) {
        if field.name() == "message" {
            self.message = value.to_string();
        } else {
            self.fields.push(format!("{}={value}", field.name()));
        }
    }
}

struct SessionDiagnosticsLayer;

impl<S: Subscriber> Layer<S> for SessionDiagnosticsLayer {
    fn on_event(&self, event: &Event<'_>, _ctx: Context<'_, S>) {
        let meta = event.metadata();
        let level = match *meta.level() {
            Level::ERROR => "error",
            Level::WARN => "warn",
            _ => "info",
        };
        let module = map_tracing_target_to_module(meta.target());
        let mut collector = EventFieldCollector {
            message: String::new(),
            fields: Vec::new(),
        };
        event.record(&mut collector);
        let msg = if collector.message.is_empty() {
            meta.name().to_string()
        } else {
            collector.message
        };
        let det = if collector.fields.is_empty() {
            None
        } else {
            Some(collector.fields.join(" "))
        };
        SessionDiagnostics::global().record(module, level, msg, det.as_deref());
    }
}

pub fn init_workspace_session_diagnostics(
    workspace_dir: &Path,
    enabled: bool,
) -> Result<(), RlaError> {
    let diag = SessionDiagnostics::global();
    diag.set_enabled(enabled);
    TRACING_INIT.get_or_init(|| {
        let _ = tracing_subscriber::registry()
            .with(tracing_subscriber::EnvFilter::new("info"))
            .with(SessionDiagnosticsLayer)
            .try_init();
    });
    diag.attach_workspace_session_log(workspace_dir)
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    #[test]
    fn scrub_sensitive_text_redacts_api_keys_and_tokens() {
        let raw = "DEEPSEEK_API_KEY=sk-abc123456789xyz Bearer mySecretTok_999 x-api-key: sec-key-0001 PDF2ZH_OPENAI_COMPATIBLE_API_KEY=bridge_tok_777 PDF2ZH_DEEPSEEK_API_KEY=ds_key_888";
        let scrubbed = scrub_sensitive_text(raw);
        assert!(!scrubbed.contains("sk-abc123456789xyz"));
        assert!(!scrubbed.contains("mySecretTok_999"));
        assert!(!scrubbed.contains("sec-key-0001"));
        assert!(!scrubbed.contains("bridge_tok_777"));
        assert!(!scrubbed.contains("ds_key_888"));
        assert!(scrubbed.contains("[REDACTED]"));
    }

    #[test]
    fn session_log_truncates_on_new_session_filters_modules_and_exports_exclusively() {
        let dir = TempDir::new().unwrap();
        let ws = dir.path().join("ws");
        fs::create_dir_all(ws.join("logs")).unwrap();
        fs::write(ws.join("logs").join("session-current.jsonl"), "OLD_SESSION_LINE\n").unwrap();

        let diag = SessionDiagnostics::new();
        diag.attach_workspace_session_log(&ws).unwrap();
        let disk_after_attach = fs::read_to_string(ws.join("logs").join("session-current.jsonl")).unwrap();
        assert!(!disk_after_attach.contains("OLD_SESSION_LINE"));

        diag.record("acp", "error", "spawn failed sk-test1234567890", Some("cmd=dsh"));
        diag.record("translator", "info", "detected sidecar", None);

        let doctor = DoctorStorageStatus {
            backend: "sqlite".to_string(),
            schema_version: 2,
            integrity_ok: true,
            paper_count: 0,
            category_count: 1,
            op_log_count: 0,
        };
        let export_path = dir.path().join("diag-acp.json");
        let receipt = diag
            .export_to_file(&["acp".to_string()], &export_path, &ws, &doctor, None, None)
            .unwrap();
        assert_eq!(receipt.entry_count, 1);
        assert_eq!(receipt.selected_modules, vec!["acp".to_string()]);
        let exported = fs::read_to_string(&export_path).unwrap();
        assert!(!exported.contains("sk-test1234567890"));
        assert!(exported.contains("[REDACTED]"));
        assert!(!exported.contains("detected sidecar"));

        // Exclusive create refuses overwriting existing export file
        let err = diag
            .export_to_file(&[], &export_path, &ws, &doctor, None, None)
            .unwrap_err();
        assert_eq!(err.code, ErrorCode::TargetAlreadyExists);
    }
}
