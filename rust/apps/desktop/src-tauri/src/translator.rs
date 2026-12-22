use std::collections::HashSet;
use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use rla_app::read_bounded_pdf_bytes;
use rla_domain::{compute_sha256_hex, ErrorCode, RlaError, TranslatorConfig};
use serde::{Deserialize, Serialize};

use crate::acp_bridge::AcpBridgeEndpoint;
use crate::diagnostics::{scrub_sensitive_text, SessionDiagnostics};
use crate::proc_util::{
    build_background_command, detect_system_proxy, resolve_executable, split_command_line,
    terminate_process_tree,
};

const PDF2ZH_V1_9_11_WITH_ASSETS_URL: &str =
    "https://github.com/PDFMathTranslate/PDFMathTranslate/releases/download/v1.9.11/pdf2zh-v1.9.11-with-assets-win64.zip";
const PDF2ZH_V1_9_11_LITE_URL: &str =
    "https://github.com/PDFMathTranslate/PDFMathTranslate/releases/download/v1.9.11/pdf2zh-v1.9.11-win64.zip";

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SidecarInstallProgressDto {
    pub stage: String,
    pub method: String,
    pub source_label: String,
    pub downloaded_bytes: u64,
    pub total_bytes: Option<u64>,
    pub percent: Option<u8>,
    pub speed_bps: u64,
    pub eta_secs: Option<u64>,
    pub message: String,
}

#[derive(Default)]
pub struct SidecarInstallManager {
    cancel_flag: Arc<AtomicBool>,
    active_pid: Arc<Mutex<Option<u32>>>,
    in_progress: Arc<AtomicBool>,
}

pub struct SidecarRunGuard {
    flag: Arc<AtomicBool>,
}

impl Drop for SidecarRunGuard {
    fn drop(&mut self) {
        self.flag.store(false, Ordering::SeqCst);
    }
}

impl SidecarInstallManager {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn begin_run(&self) -> SidecarRunGuard {
        self.in_progress.store(true, Ordering::SeqCst);
        SidecarRunGuard {
            flag: self.in_progress.clone(),
        }
    }

    pub fn is_busy(&self) -> bool {
        self.in_progress.load(Ordering::SeqCst)
            || self
                .active_pid
                .lock()
                .map(|g| g.is_some())
                .unwrap_or(false)
    }

    pub fn reset_before_start(&self) {
        self.cancel_flag.store(false, Ordering::Relaxed);
        if let Ok(mut g) = self.active_pid.lock() {
            *g = None;
        }
    }

    fn set_pid(&self, pid: Option<u32>) {
        if let Ok(mut g) = self.active_pid.lock() {
            *g = pid;
        }
    }

    pub fn is_cancelled(&self) -> bool {
        self.cancel_flag.load(Ordering::Relaxed)
    }

    pub fn cancel(&self) -> bool {
        self.cancel_flag.store(true, Ordering::Relaxed);
        let pid_opt = self.active_pid.lock().ok().and_then(|mut g| g.take());
        if let Some(pid) = pid_opt {
            kill_process_tree(pid);
            SessionDiagnostics::global().record(
                "translator",
                "info",
                format!("用户取消翻译引擎安装，已终止子进程 PID {pid}"),
                None,
            );
            return true;
        }
        false
    }
}

fn kill_process_tree(pid: u32) {
    terminate_process_tree(pid);
}

pub fn parse_last_content_length(headers_text: &str) -> Option<u64> {
    let mut found = None;
    for line in headers_text.lines() {
        let trimmed = line.trim();
        let Some((k, v)) = trimmed.split_once(':') else {
            continue;
        };
        if k.trim().eq_ignore_ascii_case("content-length") {
            if let Ok(n) = v.trim().parse::<u64>() {
                if n > 0 {
                    found = Some(n);
                }
            }
        }
    }
    found
}

fn format_bytes_human(bytes: u64) -> String {
    if bytes >= 1024 * 1024 {
        format!("{:.1} MB", bytes as f64 / (1024.0 * 1024.0))
    } else if bytes >= 1024 {
        format!("{:.0} KB", bytes as f64 / 1024.0)
    } else {
        format!("{bytes} B")
    }
}

fn format_speed_human(bps: u64) -> String {
    if bps >= 1024 * 1024 {
        format!("{:.1} MB/s", bps as f64 / (1024.0 * 1024.0))
    } else if bps >= 1024 {
        format!("{:.0} KB/s", bps as f64 / 1024.0)
    } else {
        format!("{bps} B/s")
    }
}

fn build_zip_download_candidates(
    base_url: &str,
    source_mode: &str,
    has_proxy: bool,
) -> Vec<(String, String, bool)> {
    if let Ok(override_url) = std::env::var("RLA_SIDECAR_ZIP_URL") {
        let trimmed = override_url.trim();
        if !trimmed.is_empty() {
            return vec![("自定义下载地址".to_string(), trimmed.to_string(), has_proxy)];
        }
    }
    let gh_proxy = format!("https://gh-proxy.com/{base_url}");
    let gh_fast = format!("https://ghfast.top/{base_url}");
    match source_mode.trim().to_ascii_lowercase().as_str() {
        "direct" => vec![("GitHub 直连".to_string(), base_url.to_string(), has_proxy)],
        "mirror" => vec![
            ("国内镜像 gh-proxy".to_string(), gh_proxy, false),
            ("国内镜像 ghfast".to_string(), gh_fast, false),
            ("GitHub 直连".to_string(), base_url.to_string(), has_proxy),
        ],
        _ => {
            if has_proxy {
                vec![
                    ("GitHub（系统代理）".to_string(), base_url.to_string(), true),
                    ("国内镜像 gh-proxy".to_string(), gh_proxy, false),
                    ("国内镜像 ghfast".to_string(), gh_fast, false),
                ]
            } else {
                vec![
                    ("国内镜像 gh-proxy".to_string(), gh_proxy, false),
                    ("国内镜像 ghfast".to_string(), gh_fast, false),
                    ("GitHub 直连".to_string(), base_url.to_string(), false),
                ]
            }
        }
    }
}

struct PidGuard<'a> {
    mgr: Option<&'a SidecarInstallManager>,
}

impl Drop for PidGuard<'_> {
    fn drop(&mut self) {
        if let Some(m) = self.mgr {
            m.set_pid(None);
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SidecarInstallResultDto {
    pub ok: bool,
    pub method: String,
    pub version: String,
    pub resolved_path: Option<String>,
    pub sha256_hex: Option<String>,
    pub size_bytes: u64,
    pub probe: TranslatorSidecarProbeDto,
    pub message: String,
}

pub fn managed_sidecar_root(app_config_dir: &Path) -> PathBuf {
    app_config_dir.join("sidecars")
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TranslatorSidecarProbeDto {
    pub available: bool,
    pub resolved_path: Option<String>,
    pub engine_kind: String,
    pub message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TranslatorServiceProbeDto {
    pub available: bool,
    pub service: String,
    pub http_status: Option<u16>,
    pub latency_ms: u64,
    pub message: String,
    pub recommendation: String,
}

fn is_free_public_service(service: &str) -> bool {
    matches!(service, "google" | "bing" | "siliconflowfree")
}

/// Strip ANSI CSI / OSC escape sequences emitted by rich/tqdm loggers.
pub fn strip_ansi_codes(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let mut chars = input.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '\x1b' {
            match chars.peek().copied() {
                Some('[') => {
                    chars.next();
                    for c in chars.by_ref() {
                        if ('@'..='~').contains(&c) {
                            break;
                        }
                    }
                }
                Some(']') => {
                    chars.next();
                    while let Some(c) = chars.next() {
                        if c == '\x07' {
                            break;
                        }
                        if c == '\x1b' && chars.peek() == Some(&'\\') {
                            chars.next();
                            break;
                        }
                    }
                }
                _ => {}
            }
        } else if ch != '\x00' {
            out.push(ch);
        }
    }
    out
}

/// Extract a concise high-signal error summary from sanitized sidecar stdout/stderr tail.
pub fn extract_sidecar_error_summary(raw_log: &str) -> String {
    let clean = scrub_sensitive_text(&strip_ansi_codes(raw_log));
    let lines: Vec<&str> = clean
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty())
        .collect();
    if lines.is_empty() {
        return String::new();
    }
    let priority_keywords = [
        "rpm limit",
        "ratelimiterror",
        "rate limit",
        "429",
        "403",
        "sorry",
        "too many requests",
        "unauthorized",
        "401",
        "timeout",
        "timed out",
        "connectionerror",
        "connection refused",
        "indexerror",
        "traceback",
        "exception",
        "babeldocerror",
        "error",
        "failed",
    ];
    for kw in priority_keywords {
        if let Some(hit) = lines
            .iter()
            .rev()
            .find(|l| l.to_ascii_lowercase().contains(kw))
        {
            return hit.chars().take(220).collect();
        }
    }
    lines
        .last()
        .map(|l| l.chars().take(220).collect())
        .unwrap_or_default()
}

fn spawn_line_stream_reader<R: Read + Send + 'static>(
    pipe: Option<R>,
    tx: mpsc::Sender<String>,
) -> thread::JoinHandle<()> {
    thread::spawn(move || {
        let Some(mut reader) = pipe else {
            return;
        };
        let mut buf = [0u8; 4096];
        let mut pending = Vec::<u8>::new();
        loop {
            match reader.read(&mut buf) {
                Ok(0) => break,
                Ok(n) => {
                    for &b in &buf[..n] {
                        if b == b'\n' || b == b'\r' {
                            if !pending.is_empty() {
                                let line = String::from_utf8_lossy(&pending).into_owned();
                                pending.clear();
                                let clean = strip_ansi_codes(&line).trim().to_string();
                                if !clean.is_empty() {
                                    let _ = tx.send(clean);
                                }
                            }
                        } else {
                            pending.push(b);
                            if pending.len() >= 16_384 {
                                let line = String::from_utf8_lossy(&pending).into_owned();
                                pending.clear();
                                let clean = strip_ansi_codes(&line).trim().to_string();
                                if !clean.is_empty() {
                                    let _ = tx.send(clean);
                                }
                            }
                        }
                    }
                }
                Err(_) => break,
            }
        }
        if !pending.is_empty() {
            let line = String::from_utf8_lossy(&pending).into_owned();
            let clean = strip_ansi_codes(&line).trim().to_string();
            if !clean.is_empty() {
                let _ = tx.send(clean);
            }
        }
    })
}

fn append_tail_line(tail: &mut String, line: &str, max_bytes: usize) {
    if !tail.is_empty() {
        tail.push('\n');
    }
    tail.push_str(line);
    if tail.len() > max_bytes {
        let mut cut = tail.len() - max_bytes;
        while cut < tail.len() && !tail.is_char_boundary(cut) {
            cut += 1;
        }
        tail.drain(..cut);
    }
}

fn parse_progress_fraction(line: &str) -> Option<(u32, Option<u32>)> {
    let bytes = line.as_bytes();
    for (i, &b) in bytes.iter().enumerate() {
        if b == b'/' {
            let mut l = i;
            while l > 0 && bytes[l - 1].is_ascii_digit() {
                l -= 1;
            }
            let mut r = i + 1;
            while r < bytes.len() && bytes[r].is_ascii_digit() {
                r += 1;
            }
            if l < i && i + 1 < r {
                if let (Ok(done), Ok(total)) = (
                    line[l..i].parse::<u32>(),
                    line[i + 1..r].parse::<u32>(),
                ) {
                    if total > 0 && done <= total && total <= 50_000 {
                        return Some((done, Some(total)));
                    }
                }
            }
        }
    }
    None
}

fn line_looks_rate_limited(low: &str) -> bool {
    low.contains("429")
        || low.contains("ratelimiterror")
        || low.contains("rate limit")
        || low.contains("rpm limit exceeded")
        || low.contains("too many requests")
        || low.contains("403 forbidden")
        || low.contains("status code: 403")
        || low.contains("google.com/sorry")
}

struct SidecarStreamState {
    tail: String,
    stage: String,
    translated_chunks: u32,
    rate_limit_hits: u32,
    last_msg: String,
    last_progress_advance: Instant,
    progress_dirty: bool,
}

fn drain_sidecar_lines(rx: &Receiver<String>, state: &mut SidecarStreamState) {
    while let Ok(line) = rx.try_recv() {
        append_tail_line(&mut state.tail, &line, 8192);
        let low = line.to_ascii_lowercase();

        if line_looks_rate_limited(&low)
            || (low.contains("retrying")
                && (low.contains("google")
                    || low.contains("bing")
                    || low.contains("siliconflow")
                    || low.contains("http")))
        {
            state.rate_limit_hits += 1;
            state.stage = "retrying".to_string();
            let short: String = scrub_sensitive_text(&line).chars().take(140).collect();
            state.last_msg = format!(
                "公共接口限流或重试中（第 {} 次）：{short}",
                state.rate_limit_hits
            );
            state.progress_dirty = true;
            continue;
        }
        if low.contains("typesetting")
            || low.contains("saving")
            || low.contains("writing")
            || low.contains("output file")
            || low.contains("generate pdf")
        {
            state.stage = "typesetting".to_string();
            state.last_msg = "正在回填版面并生成译文 PDF…".to_string();
            state.last_progress_advance = Instant::now();
            state.progress_dirty = true;
            continue;
        }
        if low.contains("warmup")
            || low.contains("doclayout")
            || low.contains("parse")
            || low.contains("layout")
        {
            if state.stage == "layout" {
                state.last_msg = line.chars().take(120).collect();
                state.progress_dirty = true;
            }
            continue;
        }
        if let Some((done, total_opt)) = parse_progress_fraction(&line) {
            if done > state.translated_chunks {
                state.translated_chunks = done;
                state.last_progress_advance = Instant::now();
            }
            state.stage = "translating".to_string();
            state.last_msg = match total_opt {
                Some(total) => format!("正在分段翻译（{done} / {total}）…"),
                None => format!("正在分段翻译（已完成 {done} 段）…"),
            };
            state.progress_dirty = true;
            continue;
        }
        if low.contains("translat") || low.contains('%') {
            let short: String = line.chars().take(120).collect();
            if state.stage != "retrying" || low.contains('%') {
                state.stage = "translating".to_string();
                state.last_msg = short;
                state.progress_dirty = true;
            }
        }
    }
}

fn curl_probe_request(
    url: &str,
    post_json: Option<&str>,
) -> Result<(Option<u16>, String, u64), String> {
    let curl = resolve_executable("curl").ok_or_else(|| "未检测到系统 curl".to_string())?;
    let started = Instant::now();
    let mut cfg = vec![
        format!("url = \"{}\"", url.replace('"', "")),
        "user-agent = \"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36\"".to_string(),
    ];
    if let Some(proxy) = detect_system_proxy() {
        cfg.push(format!("proxy = \"{}\"", proxy.replace('"', "")));
        cfg.push("noproxy = \"127.0.0.1,localhost,::1\"".to_string());
    }
    let mut args = vec![
        "-sS".to_string(),
        "--max-time".to_string(),
        "8".to_string(),
        "-w".to_string(),
        "\n__RLA_HTTP_CODE__:%{http_code}".to_string(),
        "-K".to_string(),
        "-".to_string(),
    ];
    let temp_body = if let Some(body) = post_json {
        cfg.push("request = \"POST\"".to_string());
        cfg.push("header = \"Content-Type: application/json\"".to_string());
        let p = std::env::temp_dir().join(format!(
            "rla-probe-{}-{}.json",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default()
                .as_nanos()
        ));
        std::fs::write(&p, body.as_bytes()).map_err(|e| e.to_string())?;
        args.push("--data-binary".to_string());
        args.push(format!("@{}", p.display()));
        Some(p)
    } else {
        None
    };

    let res = (|| {
        let mut cmd = build_background_command(&curl, &args);
        cmd.stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        let mut child = cmd.spawn().map_err(|e| e.to_string())?;
        if let Some(mut stdin) = child.stdin.take() {
            let blob = cfg.join("\n") + "\n";
            let _ = stdin.write_all(blob.as_bytes());
        }
        let out = child.wait_with_output().map_err(|e| e.to_string())?;
        let latency_ms = started.elapsed().as_millis() as u64;
        let stdout = String::from_utf8_lossy(&out.stdout).into_owned();
        let stderr = String::from_utf8_lossy(&out.stderr).trim().to_string();
        if let Some((body_part, code_part)) = stdout.rsplit_once("\n__RLA_HTTP_CODE__:") {
            let code = code_part.trim().parse::<u16>().ok().filter(|c| *c > 0);
            if code.is_none() && !stderr.is_empty() {
                return Err(stderr);
            }
            Ok((code, body_part.to_string(), latency_ms))
        } else if !out.status.success() {
            Err(if stderr.is_empty() { stdout } else { stderr })
        } else {
            Ok((None, stdout, latency_ms))
        }
    })();

    if let Some(p) = temp_body {
        let _ = std::fs::remove_file(p);
    }
    res
}

/// Real lightweight connectivity probe for translation backends (especially free keyless channels).
pub fn probe_translator_service(
    service: &str,
    custom_cli_path: &str,
    app_config_dir: Option<&Path>,
) -> TranslatorServiceProbeDto {
    let svc = service.trim().to_ascii_lowercase();
    let diag = SessionDiagnostics::global();
    let sidecar = detect_translator_sidecar(custom_cli_path, app_config_dir);

    if svc == "siliconflowfree" && sidecar.available && sidecar.engine_kind == "pdf2zh" {
        let dto = TranslatorServiceProbeDto {
            available: false,
            service: svc,
            http_status: None,
            latency_ms: 0,
            message: "旧版 pdf2zh (v1.9.11) 不支持硅基免费通道".to_string(),
            recommendation: "请在下方安装 pdf2zh-next，或切换至 ACP 订阅桥 / Ollama 本地模型。".to_string(),
        };
        diag.record("translator", "warn", &dto.message, None);
        return dto;
    }

    let dto = match svc.as_str() {
        "google" => match curl_probe_request(
            "https://translate.google.com/m?sl=en&tl=zh-CN&q=Single+atom+catalyst",
            None,
        ) {
            Ok((Some(200), body, ms))
                if body.contains("result-container") || body.contains("class=\"t0\"") =>
            {
                TranslatorServiceProbeDto {
                    available: true,
                    service: svc,
                    http_status: Some(200),
                    latency_ms: ms,
                    message: format!("Google 网页翻译通道当前可达（{ms}ms）"),
                    recommendation: "公共通道仍可能在长论文翻页时触发 429 限流，已自动限制为 QPS 1。".to_string(),
                }
            }
            Ok((status, body, ms)) => {
                let reason = if status == Some(429)
                    || status == Some(302)
                    || body.to_ascii_lowercase().contains("/sorry")
                {
                    "当前 IP 被 Google 限流或触发验证码拦截"
                } else {
                    "返回页面未包含预期译文结构"
                };
                TranslatorServiceProbeDto {
                    available: false,
                    service: svc,
                    http_status: status,
                    latency_ms: ms,
                    message: format!("Google 免费通道不可用：{reason}（HTTP {:?}）", status),
                    recommendation: "建议改用 ACP 订阅桥、Ollama 本地模型或 DeepSeek/OpenAI API。".to_string(),
                }
            }
            Err(err) => TranslatorServiceProbeDto {
                available: false,
                service: svc,
                http_status: None,
                latency_ms: 0,
                message: format!("Google 免费通道连接失败：{}", scrub_sensitive_text(&err)),
                recommendation: "请检查系统代理，或改用 ACP 订阅桥 / Ollama 本地模型。".to_string(),
            },
        },
        "siliconflowfree" => {
            let payload = serde_json::json!({
                "text": "You are a professional,authentic machine translation engine.\n\n;; Treat next line as plain text input and translate it into zh, output translation ONLY. Input:\n\nSingle-atom catalysis enables high selectivity."
            })
            .to_string();
            match curl_probe_request("https://api1.pdf2zh-next.com/chatproxy", Some(&payload)) {
                Ok((Some(200), body, ms)) if body.contains("\"content\"") => {
                    TranslatorServiceProbeDto {
                        available: true,
                        service: svc,
                        http_status: Some(200),
                        latency_ms: ms,
                        message: format!("硅基免费公共池当前可用（{ms}ms）"),
                        recommendation: "公共池易拥挤限流，已自动限制为 QPS 1。".to_string(),
                    }
                }
                Ok((status, body, ms)) => {
                    let snippet: String = scrub_sensitive_text(&body).chars().take(120).collect();
                    let note = if status == Some(429) || body.to_ascii_lowercase().contains("rpm") {
                        "公共免费池当前拥挤限流（RPM limit exceeded）"
                    } else {
                        snippet.as_str()
                    };
                    TranslatorServiceProbeDto {
                        available: false,
                        service: svc,
                        http_status: status,
                        latency_ms: ms,
                        message: format!("硅基免费通道暂不可用：{note}（HTTP {:?}）", status),
                        recommendation: "建议改用 ACP 订阅桥、Ollama 本地模型或自有 API Key。".to_string(),
                    }
                }
                Err(err) => TranslatorServiceProbeDto {
                    available: false,
                    service: svc,
                    http_status: None,
                    latency_ms: 0,
                    message: format!("硅基免费通道连接失败：{}", scrub_sensitive_text(&err)),
                    recommendation: "建议改用 ACP 订阅桥或 Ollama 本地模型。".to_string(),
                },
            }
        }
        "bing" => match curl_probe_request("https://www.bing.com/translator", None) {
            Ok((Some(200), body, ms))
                if body.contains("\"ig\":") && body.contains("params_AbusePreventionHelper") =>
            {
                TranslatorServiceProbeDto {
                    available: true,
                    service: svc,
                    http_status: Some(200),
                    latency_ms: ms,
                    message: format!("Bing 网页入口可达（{ms}ms）；注：实际翻译 POST 仍可能返回 403"),
                    recommendation: "若实际翻译报 403，请切换至 ACP 订阅桥、Ollama 或自有 API Key。".to_string(),
                }
            }
            Ok((status, _, ms)) => TranslatorServiceProbeDto {
                available: false,
                service: svc,
                http_status: status,
                latency_ms: ms,
                message: format!("Bing 免费通道异常（HTTP {:?}）", status),
                recommendation: "微软网页端常拒绝无头请求，建议改用 ACP 订阅桥 / Ollama / DeepSeek。".to_string(),
            },
            Err(err) => TranslatorServiceProbeDto {
                available: false,
                service: svc,
                http_status: None,
                latency_ms: 0,
                message: format!("Bing 免费通道连接失败：{}", scrub_sensitive_text(&err)),
                recommendation: "请检查网络或改用 ACP 订阅桥 / Ollama 本地模型。".to_string(),
            },
        },
        other => TranslatorServiceProbeDto {
            available: sidecar.available,
            service: other.to_string(),
            http_status: None,
            latency_ms: 0,
            message: if sidecar.available {
                format!("Sidecar 已就绪（{}）", sidecar.engine_kind)
            } else {
                sidecar.message
            },
            recommendation: String::new(),
        },
    };

    diag.record(
        "translator",
        if dto.available { "info" } else { "warn" },
        &dto.message,
        Some(&dto.recommendation),
    );
    dto
}

fn classify_engine_kind(path: &Path) -> String {
    let name = path
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    if name.contains("pdf2zh_next") {
        "pdf2zh_next".to_string()
    } else if name.contains("pdf2zh") {
        "pdf2zh".to_string()
    } else if name.contains("babeldoc") {
        "babeldoc".to_string()
    } else {
        "custom".to_string()
    }
}

fn find_binary_in_dir(dir: &Path) -> Option<PathBuf> {
    for candidate in ["rla-pdf-translator", "pdf2zh_next", "pdf2zh", "babeldoc"] {
        #[cfg(target_os = "windows")]
        let suffixes = [".exe", ".cmd", ".bat"];
        #[cfg(not(target_os = "windows"))]
        let suffixes = ["", ".sh"];
        for suffix in suffixes {
            let p = dir.join(format!("{candidate}{suffix}"));
            if p.is_file() {
                return Some(p);
            }
        }
    }
    None
}

fn scan_dir_for_sidecar(dir: &Path, depth: usize) -> Option<PathBuf> {
    if !dir.is_dir() || depth > 3 {
        return None;
    }
    if let Some(found) = find_binary_in_dir(dir) {
        return Some(found);
    }
    let Ok(entries) = fs::read_dir(dir) else {
        return None;
    };
    let mut subdirs: Vec<PathBuf> = entries
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            p.is_dir()
                && p.file_name()
                    .and_then(|s| s.to_str())
                    .is_some_and(|n| !n.starts_with('.'))
        })
        .collect();
    subdirs.sort();
    for sub in subdirs {
        if let Some(found) = scan_dir_for_sidecar(&sub, depth + 1) {
            return Some(found);
        }
    }
    None
}

pub fn detect_translator_sidecar(
    custom_cli_path: &str,
    app_config_dir: Option<&Path>,
) -> TranslatorSidecarProbeDto {
    let diag = SessionDiagnostics::global();
    let trimmed = custom_cli_path.trim();
    if !trimmed.is_empty() {
        let parts = split_command_line(trimmed);
        if let Some(first) = parts.first() {
            if let Some(found) = resolve_executable(first) {
                let kind = classify_engine_kind(&found);
                let res = TranslatorSidecarProbeDto {
                    available: true,
                    resolved_path: Some(found.display().to_string()),
                    engine_kind: kind.clone(),
                    message: format!("已检测自定义翻译引擎（{kind}）"),
                };
                diag.record("translator", "info", &res.message, res.resolved_path.as_deref());
                return res;
            }
        }
        let res = TranslatorSidecarProbeDto {
            available: false,
            resolved_path: None,
            engine_kind: "custom".to_string(),
            message: format!("未找到指定的自定义翻译命令：{trimmed}"),
        };
        diag.record("translator", "warn", &res.message, None);
        return res;
    }

    if let Some(cfg_dir) = app_config_dir {
        let managed = managed_sidecar_root(cfg_dir);
        if let Some(found) = scan_dir_for_sidecar(&managed, 0) {
            let kind = classify_engine_kind(&found);
            let res = TranslatorSidecarProbeDto {
                available: true,
                resolved_path: Some(found.display().to_string()),
                engine_kind: kind.clone(),
                message: format!("已检测应用内置 Sidecar（{kind}）"),
            };
            diag.record("translator", "info", &res.message, res.resolved_path.as_deref());
            return res;
        }
    }

    if let Ok(exe) = std::env::current_exe() {
        if let Some(parent) = exe.parent() {
            if let Some(found) = find_binary_in_dir(parent) {
                let kind = classify_engine_kind(&found);
                let res = TranslatorSidecarProbeDto {
                    available: true,
                    resolved_path: Some(found.display().to_string()),
                    engine_kind: kind.clone(),
                    message: format!("已检测同目录内置 Sidecar（{kind}）"),
                };
                diag.record("translator", "info", &res.message, res.resolved_path.as_deref());
                return res;
            }
        }
    }

    for candidate in ["pdf2zh_next", "pdf2zh", "babeldoc"] {
        if let Some(found) = resolve_executable(candidate) {
            let kind = classify_engine_kind(&found);
            let res = TranslatorSidecarProbeDto {
                available: true,
                resolved_path: Some(found.display().to_string()),
                engine_kind: kind.clone(),
                message: format!("已从本机 PATH 检测到 Sidecar 翻译引擎（{kind}）"),
            };
            diag.record("translator", "info", &res.message, res.resolved_path.as_deref());
            return res;
        }
    }

    let res = TranslatorSidecarProbeDto {
        available: false,
        resolved_path: None,
        engine_kind: "none".to_string(),
        message: "尚未安装独立 Sidecar 翻译引擎；可在本机下载应用托管引擎、填写路径，或在阅读器手动关联已有译文 PDF".to_string(),
    };
    diag.record("translator", "info", &res.message, None);
    res
}

fn replace_dir_clean(src: &Path, dst: &Path) -> Result<(), RlaError> {
    if dst.exists() {
        let backup = dst.with_file_name(format!(
            "{}.old-{}",
            dst.file_name().and_then(|s| s.to_str()).unwrap_or("sidecar"),
            Instant::now().elapsed().as_nanos()
        ));
        fs::rename(dst, &backup).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("替换旧 Sidecar 目录失败：{e}"),
                "请关闭正在运行的翻译进程后重试。",
            )
        })?;
        if let Err(e) = fs::rename(src, dst) {
            let _ = fs::rename(&backup, dst);
            return Err(RlaError::new(
                ErrorCode::IoError,
                format!("激活新 Sidecar 目录失败：{e}"),
                "请检查写入权限或磁盘空间。",
            ));
        }
        let _ = fs::remove_dir_all(&backup);
    } else {
        fs::rename(src, dst).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("落盘 Sidecar 目录失败：{e}"),
                "检查目录写入权限。",
            )
        })?;
    }
    Ok(())
}

#[cfg(test)]
pub fn install_sidecar_from_zip_source(
    method: &str,
    version_tag: &str,
    source_url_or_path: &str,
    app_config_dir: &Path,
) -> Result<SidecarInstallResultDto, RlaError> {
    let proxy_present = detect_system_proxy().is_some();
    let candidates = vec![(
        "指定来源".to_string(),
        source_url_or_path.trim().to_string(),
        proxy_present,
    )];
    install_sidecar_from_zip_candidates(
        method,
        version_tag,
        &candidates,
        app_config_dir,
        None,
        &mut |_| {},
    )
}

#[allow(clippy::too_many_arguments)]
fn download_zip_with_progress(
    curl: &Path,
    method: &str,
    source_label: &str,
    url: &str,
    proxy_opt: Option<&str>,
    zip_path: &Path,
    headers_path: &Path,
    cancel_mgr: Option<&SidecarInstallManager>,
    on_progress: &mut dyn FnMut(SidecarInstallProgressDto),
) -> Result<(), RlaError> {
    let _ = fs::remove_file(zip_path);
    let _ = fs::remove_file(headers_path);

    let mut args = vec![
        "-fL".to_string(),
        "--retry".to_string(),
        "2".to_string(),
        "--connect-timeout".to_string(),
        "15".to_string(),
        "--max-time".to_string(),
        "600".to_string(),
        "-D".to_string(),
        headers_path.display().to_string(),
        "-o".to_string(),
        zip_path.display().to_string(),
    ];
    if let Some(proxy) = proxy_opt {
        args.push("--proxy".to_string());
        args.push(proxy.to_string());
        args.push("--noproxy".to_string());
        args.push("127.0.0.1,localhost,::1".to_string());
    }
    args.push(url.to_string());

    on_progress(SidecarInstallProgressDto {
        stage: "connecting".to_string(),
        method: method.to_string(),
        source_label: source_label.to_string(),
        downloaded_bytes: 0,
        total_bytes: None,
        percent: None,
        speed_bps: 0,
        eta_secs: None,
        message: format!("正在连接 {source_label}…"),
    });

    let mut child = build_background_command(curl, &args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("启动 curl 下载 Sidecar 失败：{e}"),
                "检查网络连接。",
            )
        })?;

    let child_pid = child.id();
    if let Some(mgr) = cancel_mgr {
        mgr.set_pid(Some(child_pid));
    }
    let _pid_guard = PidGuard { mgr: cancel_mgr };

    let started = Instant::now();
    let mut last_emit = Instant::now() - Duration::from_secs(1);
    let mut prev_bytes = 0u64;
    let mut prev_sample = Instant::now();

    let status = loop {
        if cancel_mgr.is_some_and(SidecarInstallManager::is_cancelled) {
            kill_process_tree(child_pid);
            let _ = child.kill();
            let _ = child.wait();
            on_progress(SidecarInstallProgressDto {
                stage: "cancelled".to_string(),
                method: method.to_string(),
                source_label: source_label.to_string(),
                downloaded_bytes: prev_bytes,
                total_bytes: None,
                percent: None,
                speed_bps: 0,
                eta_secs: None,
                message: "已取消下载翻译引擎".to_string(),
            });
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                "已取消下载翻译引擎",
                "可切换下载源或改用「隔离 Python 环境安装」。",
            ));
        }

        if let Some(st) = child.try_wait().map_err(|e| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("监控 curl 下载进程失败：{e}"),
                "请重试下载。",
            )
        })? {
            break st;
        }

        if last_emit.elapsed() >= Duration::from_millis(260) {
            let downloaded = fs::metadata(zip_path).map(|m| m.len()).unwrap_or(0);
            let total = fs::read_to_string(headers_path)
                .ok()
                .and_then(|txt| parse_last_content_length(&txt));
            let dt = prev_sample.elapsed().as_secs_f64();
            let inst_bps = if dt > 0.05 && downloaded >= prev_bytes {
                ((downloaded - prev_bytes) as f64 / dt) as u64
            } else {
                let total_dt = started.elapsed().as_secs_f64().max(0.25);
                (downloaded as f64 / total_dt) as u64
            };
            prev_bytes = downloaded;
            prev_sample = Instant::now();
            last_emit = Instant::now();

            let percent = total
                .and_then(|t| downloaded.saturating_mul(100).checked_div(t))
                .map(|pct| pct.min(99) as u8);
            let eta_secs = match (total, inst_bps) {
                (Some(t), bps) if bps > 0 && t > downloaded => Some((t - downloaded) / bps),
                _ => None,
            };
            let msg = match (total, percent) {
                (Some(t), Some(pct)) => format!(
                    "{source_label} · {pct}% · {} / {} · {}",
                    format_bytes_human(downloaded),
                    format_bytes_human(t),
                    format_speed_human(inst_bps)
                ),
                _ => format!(
                    "{source_label} · 已下载 {} · {}",
                    format_bytes_human(downloaded),
                    format_speed_human(inst_bps)
                ),
            };
            on_progress(SidecarInstallProgressDto {
                stage: "downloading".to_string(),
                method: method.to_string(),
                source_label: source_label.to_string(),
                downloaded_bytes: downloaded,
                total_bytes: total,
                percent,
                speed_bps: inst_bps,
                eta_secs,
                message: msg,
            });
        }

        thread::sleep(Duration::from_millis(200));
    };

    if cancel_mgr.is_some_and(SidecarInstallManager::is_cancelled) {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "已取消下载翻译引擎",
            "可切换下载源或改用「隔离 Python 环境安装」。",
        ));
    }

    if !status.success() {
        let mut stderr_snip = String::new();
        if let Some(mut err_pipe) = child.stderr.take() {
            use std::io::Read;
            let _ = err_pipe.read_to_string(&mut stderr_snip);
        }
        let clipped: String = stderr_snip.trim().chars().take(220).collect();
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("{source_label} 下载失败：{clipped}"),
            "自动尝试下一可用源，或切换国内镜像/代理。",
        ));
    }

    Ok(())
}

pub fn install_sidecar_from_zip_candidates(
    method: &str,
    version_tag: &str,
    candidates: &[(String, String, bool)],
    app_config_dir: &Path,
    cancel_mgr: Option<&SidecarInstallManager>,
    on_progress: &mut dyn FnMut(SidecarInstallProgressDto),
) -> Result<SidecarInstallResultDto, RlaError> {
    let diag = SessionDiagnostics::global();
    if let Some(mgr) = cancel_mgr {
        mgr.reset_before_start();
    }

    let sidecars_root = managed_sidecar_root(app_config_dir);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis();
    let staging = sidecars_root.join(format!(".staging-{nanos}"));
    let extracted = staging.join("extracted");
    fs::create_dir_all(&extracted).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("创建翻译引擎暂存目录失败：{e}"),
            "检查应用配置目录写权限。",
        )
    })?;

    let result = (|| -> Result<SidecarInstallResultDto, RlaError> {
        let zip_path = staging.join("sidecar.zip");
        let headers_path = staging.join("headers.txt");
        let sys_proxy = detect_system_proxy();

        let mut last_err: Option<RlaError> = None;
        let mut downloaded_from = String::from("本地文件");

        for (source_label, src, use_proxy) in candidates {
            let trimmed = src.trim();
            let lower_src = trimmed.to_ascii_lowercase();
            if lower_src.starts_with("http://") || lower_src.starts_with("https://") {
                let curl = resolve_executable("curl").ok_or_else(|| {
                    RlaError::new(
                        ErrorCode::NotFound,
                        "未在系统 PATH 找到 curl，无法下载 Sidecar 压缩包",
                        "请确认 Windows curl 可用，或使用 PyPI 独立环境安装。",
                    )
                })?;
                diag.record(
                    "translator",
                    "info",
                    format!("尝试下载翻译引擎 ({method} / {source_label})：{trimmed}"),
                    None,
                );
                let proxy_arg = if *use_proxy {
                    sys_proxy.as_deref()
                } else {
                    None
                };
                match download_zip_with_progress(
                    &curl,
                    method,
                    source_label,
                    trimmed,
                    proxy_arg,
                    &zip_path,
                    &headers_path,
                    cancel_mgr,
                    on_progress,
                ) {
                    Ok(()) => {
                        downloaded_from = source_label.clone();
                        last_err = None;
                        break;
                    }
                    Err(e) => {
                        let cancelled = cancel_mgr.is_some_and(SidecarInstallManager::is_cancelled);
                        diag.record("translator", "warn", &e.message, None);
                        last_err = Some(e);
                        if cancelled {
                            break;
                        }
                    }
                }
            } else {
                let local_src = Path::new(trimmed);
                fs::copy(local_src, &zip_path).map_err(|e| {
                    RlaError::new(
                        ErrorCode::IoError,
                        format!("复制本地 Sidecar 压缩包失败：{e}"),
                        "确认源文件可读。",
                    )
                })?;
                downloaded_from = "本地 ZIP 文件".to_string();
                last_err = None;
                break;
            }
        }

        if let Some(err) = last_err {
            on_progress(SidecarInstallProgressDto {
                stage: if cancel_mgr.is_some_and(SidecarInstallManager::is_cancelled) {
                    "cancelled".to_string()
                } else {
                    "error".to_string()
                },
                method: method.to_string(),
                source_label: downloaded_from,
                downloaded_bytes: 0,
                total_bytes: None,
                percent: None,
                speed_bps: 0,
                eta_secs: None,
                message: err.message.clone(),
            });
            return Err(err);
        }

        on_progress(SidecarInstallProgressDto {
            stage: "verifying".to_string(),
            method: method.to_string(),
            source_label: downloaded_from.clone(),
            downloaded_bytes: 0,
            total_bytes: None,
            percent: Some(95),
            speed_bps: 0,
            eta_secs: None,
            message: "正在校验压缩包 SHA-256 摘要…".to_string(),
        });

        let zip_bytes = fs::read(&zip_path).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("读取下载的压缩包失败：{e}"),
                "重试下载。",
            )
        })?;
        let sha = compute_sha256_hex(&zip_bytes);
        let size_bytes = zip_bytes.len() as u64;

        on_progress(SidecarInstallProgressDto {
            stage: "extracting".to_string(),
            method: method.to_string(),
            source_label: downloaded_from.clone(),
            downloaded_bytes: size_bytes,
            total_bytes: Some(size_bytes),
            percent: Some(98),
            speed_bps: 0,
            eta_secs: None,
            message: "正在解压并部署翻译引擎…".to_string(),
        });

        extract_zip_archive(&zip_path, &extracted).inspect_err(|err| {
            diag.record("translator", "error", "Sidecar 解压失败", Some(&err.message));
        })?;

        if scan_dir_for_sidecar(&extracted, 0).is_none() {
            return Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "压缩包解压后未发现 pdf2zh / babeldoc 可执行文件",
                "请换用完整资源包或手动填写二进制路径。",
            ));
        }

        let target_dir = sidecars_root.join("pdf2zh");
        replace_dir_clean(&extracted, &target_dir)?;

        let probe = detect_translator_sidecar("", Some(app_config_dir));
        let msg = if probe.available {
            format!(
                "已启用独立翻译引擎 {version_tag}（来源：{downloaded_from} · SHA-256 {}…）",
                &sha[..12]
            )
        } else {
            "下载解压完成，但未能自动探测到入口二进制，请在高级设置核对路径".to_string()
        };
        diag.record("translator", "info", &msg, probe.resolved_path.as_deref());

        on_progress(SidecarInstallProgressDto {
            stage: "done".to_string(),
            method: method.to_string(),
            source_label: downloaded_from,
            downloaded_bytes: size_bytes,
            total_bytes: Some(size_bytes),
            percent: Some(100),
            speed_bps: 0,
            eta_secs: Some(0),
            message: msg.clone(),
        });

        Ok(SidecarInstallResultDto {
            ok: probe.available,
            method: method.to_string(),
            version: version_tag.to_string(),
            resolved_path: probe.resolved_path.clone(),
            sha256_hex: Some(sha),
            size_bytes,
            probe,
            message: msg,
        })
    })();

    let _ = fs::remove_dir_all(&staging);
    result
}

fn run_watched_install_command(
    mut cmd: std::process::Command,
    method: &str,
    source_label: &str,
    step_label: &str,
    cancel_mgr: Option<&SidecarInstallManager>,
    on_progress: &mut dyn FnMut(SidecarInstallProgressDto),
) -> Result<std::process::Output, RlaError> {
    cmd.stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = cmd.spawn().map_err(|e| {
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("启动 {step_label} 失败：{e}"),
            "检查 Python / uv 环境与网络。",
        )
    })?;
    let child_pid = child.id();
    if let Some(mgr) = cancel_mgr {
        mgr.set_pid(Some(child_pid));
    }
    let _pid_guard = PidGuard { mgr: cancel_mgr };

    let mut last_tick = Instant::now() - Duration::from_secs(1);
    loop {
        if cancel_mgr.is_some_and(SidecarInstallManager::is_cancelled) {
            kill_process_tree(child_pid);
            let _ = child.kill();
            let _ = child.wait();
            on_progress(SidecarInstallProgressDto {
                stage: "cancelled".to_string(),
                method: method.to_string(),
                source_label: source_label.to_string(),
                downloaded_bytes: 0,
                total_bytes: None,
                percent: None,
                speed_bps: 0,
                eta_secs: None,
                message: "已取消安装 pdf2zh-next".to_string(),
            });
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                "已取消安装 pdf2zh-next",
                "可随时重试。",
            ));
        }
        if child.try_wait().map_err(|e| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("监控 {step_label} 失败：{e}"),
                "重试安装。",
            )
        })?
        .is_some()
        {
            return child.wait_with_output().map_err(|e| {
                RlaError::new(
                    ErrorCode::ExternalConnectorOffline,
                    format!("读取 {step_label} 输出失败：{e}"),
                    "重试安装。",
                )
            });
        }
        if last_tick.elapsed() >= Duration::from_millis(700) {
            last_tick = Instant::now();
            on_progress(SidecarInstallProgressDto {
                stage: "installing".to_string(),
                method: method.to_string(),
                source_label: source_label.to_string(),
                downloaded_bytes: 0,
                total_bytes: None,
                percent: None,
                speed_bps: 0,
                eta_secs: None,
                message: format!("{source_label} · {step_label}…"),
            });
        }
        thread::sleep(Duration::from_millis(200));
    }
}

fn apply_proxy_env_if_present(cmd: &mut std::process::Command, proxy: Option<&str>) {
    if std::env::var_os("HTTPS_PROXY").is_none() && std::env::var_os("https_proxy").is_none() {
        if let Some(p) = proxy {
            cmd.env("HTTPS_PROXY", p)
                .env("HTTP_PROXY", p)
                .env("NO_PROXY", "127.0.0.1,localhost,::1");
        }
    }
}

fn install_sidecar_via_pypi_venv(
    app_config_dir: &Path,
    source_mode: &str,
    cancel_mgr: Option<&SidecarInstallManager>,
    on_progress: &mut dyn FnMut(SidecarInstallProgressDto),
) -> Result<SidecarInstallResultDto, RlaError> {
    let diag = SessionDiagnostics::global();
    if let Some(mgr) = cancel_mgr {
        mgr.reset_before_start();
    }
    let sidecars_root = managed_sidecar_root(app_config_dir);
    fs::create_dir_all(&sidecars_root).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("创建 Sidecar 目录失败：{e}"),
            "检查写入权限。",
        )
    })?;
    let venv_dir = sidecars_root.join("venv");
    let sys_proxy = detect_system_proxy();
    let mode_low = source_mode.trim().to_ascii_lowercase();
    let prefer_tuna = mode_low == "mirror" || (mode_low != "direct" && sys_proxy.is_none());
    let source_label = if prefer_tuna {
        "清华 PyPI 镜像"
    } else if sys_proxy.is_some() {
        "PyPI 官方（系统代理）"
    } else {
        "PyPI 官方源"
    };

    if let Some(uv) = resolve_executable("uv") {
        diag.record("translator", "info", "使用 uv 在隔离 venv 安装 pdf2zh-next", None);
        if !venv_dir.exists() {
            let mut vcmd = build_background_command(&uv, &["venv".to_string(), venv_dir.display().to_string()]);
            apply_proxy_env_if_present(&mut vcmd, sys_proxy.as_deref());
            let out = run_watched_install_command(
                vcmd,
                "pypi-venv",
                source_label,
                "正在创建隔离虚拟环境",
                cancel_mgr,
                on_progress,
            )?;
            if !out.status.success() {
                let err_txt: String = String::from_utf8_lossy(&out.stderr).chars().take(240).collect();
                return Err(RlaError::new(
                    ErrorCode::ExternalConnectorOffline,
                    format!("创建隔离 venv 失败：{err_txt}"),
                    "可改用 GitHub 独立包或本地导入 ZIP。",
                ));
            }
        }
        let venv_python = if cfg!(target_os = "windows") {
            venv_dir.join("Scripts").join("python.exe")
        } else {
            venv_dir.join("bin").join("python")
        };
        let mut args = vec![
            "pip".to_string(),
            "install".to_string(),
            "--python".to_string(),
            venv_python.display().to_string(),
        ];
        if prefer_tuna {
            args.push("-i".to_string());
            args.push("https://pypi.tuna.tsinghua.edu.cn/simple".to_string());
        }
        args.push("pdf2zh-next".to_string());
        let mut icmd = build_background_command(&uv, &args);
        apply_proxy_env_if_present(&mut icmd, sys_proxy.as_deref());
        let inst = run_watched_install_command(
            icmd,
            "pypi-venv",
            source_label,
            "正在安装 pdf2zh-next",
            cancel_mgr,
            on_progress,
        )?;
        if !inst.status.success() {
            let err_txt: String = String::from_utf8_lossy(&inst.stderr).chars().take(240).collect();
            diag.record("translator", "error", "uv 安装 pdf2zh-next 失败", Some(&err_txt));
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("安装 pdf2zh-next 失败：{err_txt}"),
                "可切换下载源或下载便携包 / 本地导入 ZIP。",
            ));
        }
    } else if let Some(py) = resolve_executable("python") {
        diag.record("translator", "info", "使用 python -m venv 在隔离目录安装 pdf2zh-next", None);
        if !venv_dir.exists() {
            let mut vcmd = build_background_command(
                &py,
                &["-m".to_string(), "venv".to_string(), venv_dir.display().to_string()],
            );
            apply_proxy_env_if_present(&mut vcmd, sys_proxy.as_deref());
            let out = run_watched_install_command(
                vcmd,
                "pypi-venv",
                source_label,
                "正在创建隔离虚拟环境",
                cancel_mgr,
                on_progress,
            )?;
            if !out.status.success() {
                let err_txt: String = String::from_utf8_lossy(&out.stderr).chars().take(240).collect();
                return Err(RlaError::new(
                    ErrorCode::ExternalConnectorOffline,
                    format!("创建隔离 venv 失败：{err_txt}"),
                    "改用 GitHub 独立包或本地导入 ZIP。",
                ));
            }
        }
        let venv_python = if cfg!(target_os = "windows") {
            venv_dir.join("Scripts").join("python.exe")
        } else {
            venv_dir.join("bin").join("python")
        };
        let mut args = vec![
            "-m".to_string(),
            "pip".to_string(),
            "install".to_string(),
        ];
        if prefer_tuna {
            args.push("-i".to_string());
            args.push("https://pypi.tuna.tsinghua.edu.cn/simple".to_string());
        }
        args.push("pdf2zh-next".to_string());
        let mut icmd = build_background_command(&venv_python, &args);
        apply_proxy_env_if_present(&mut icmd, sys_proxy.as_deref());
        let inst = run_watched_install_command(
            icmd,
            "pypi-venv",
            source_label,
            "正在安装 pdf2zh-next",
            cancel_mgr,
            on_progress,
        )?;
        if !inst.status.success() {
            let err_txt: String = String::from_utf8_lossy(&inst.stderr).chars().take(240).collect();
            diag.record("translator", "error", "pip 安装 pdf2zh-next 失败", Some(&err_txt));
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("pip 安装 pdf2zh-next 失败：{err_txt}"),
                "可切换下载源或下载便携包 / 本地导入 ZIP。",
            ));
        }
    } else {
        return Err(RlaError::new(
            ErrorCode::NotFound,
            "系统未检测到 uv 或 Python，无法安装独立 PyPI 环境",
            "Windows 可使用轻量便携包或直接导入本地下载的 ZIP。",
        ));
    }

    let probe = detect_translator_sidecar("", Some(app_config_dir));
    let msg = if probe.available {
        format!("已在应用隔离环境中安装并启用 pdf2zh-next（{source_label}）")
    } else {
        "PyPI 环境已安装，但未发现可执行入口，请在高级设置中确认路径".to_string()
    };
    diag.record("translator", "info", &msg, probe.resolved_path.as_deref());
    on_progress(SidecarInstallProgressDto {
        stage: "done".to_string(),
        method: "pypi-venv".to_string(),
        source_label: source_label.to_string(),
        downloaded_bytes: 0,
        total_bytes: None,
        percent: Some(100),
        speed_bps: 0,
        eta_secs: Some(0),
        message: msg.clone(),
    });
    Ok(SidecarInstallResultDto {
        ok: probe.available,
        method: "pypi-venv".to_string(),
        version: "pdf2zh-next".to_string(),
        resolved_path: probe.resolved_path.clone(),
        sha256_hex: None,
        size_bytes: 0,
        probe,
        message: msg,
    })
}

pub fn install_translator_sidecar(
    method: &str,
    source_mode: &str,
    local_zip_path: Option<&Path>,
    app_config_dir: &Path,
    cancel_mgr: Option<&SidecarInstallManager>,
    on_progress: &mut dyn FnMut(SidecarInstallProgressDto),
) -> Result<SidecarInstallResultDto, RlaError> {
    if let Some(zip_p) = local_zip_path {
        let candidates = vec![(
            "本地 ZIP 文件".to_string(),
            zip_p.display().to_string(),
            false,
        )];
        return install_sidecar_from_zip_candidates(
            "local-zip",
            "local-zip",
            &candidates,
            app_config_dir,
            cancel_mgr,
            on_progress,
        );
    }
    if method == "pypi-venv" {
        return install_sidecar_via_pypi_venv(app_config_dir, source_mode, cancel_mgr, on_progress);
    }
    if !cfg!(target_os = "windows")
        && (method == "github-lite" || method == "github-with-assets")
    {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "GitHub 便携包仅提供 Windows (win64) 构建，macOS / Linux 请改用「隔离 Python 安装 pdf2zh-next（推荐）」或导入本平台 ZIP",
            "点击上方「隔离 Python 安装 pdf2zh-next（推荐）」按钮即可跨平台安装。",
        ));
    }
    let (version, default_url) = match method {
        "github-lite" => ("v1.9.11-lite", PDF2ZH_V1_9_11_LITE_URL),
        _ => ("v1.9.11-with-assets", PDF2ZH_V1_9_11_WITH_ASSETS_URL),
    };
    let has_proxy = detect_system_proxy().is_some();
    let candidates = build_zip_download_candidates(default_url, source_mode, has_proxy);
    install_sidecar_from_zip_candidates(
        method,
        version,
        &candidates,
        app_config_dir,
        cancel_mgr,
        on_progress,
    )
}

#[cfg(unix)]
fn ensure_sidecar_executable_bits(dir: &Path, depth: usize) {
    use std::os::unix::fs::PermissionsExt;
    if !dir.is_dir() || depth > 3 {
        return;
    }
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            ensure_sidecar_executable_bits(&path, depth + 1);
        } else if path.is_file() {
            let name = path
                .file_name()
                .and_then(|s| s.to_str())
                .unwrap_or("")
                .to_ascii_lowercase();
            let is_target = matches!(
                name.as_str(),
                "rla-pdf-translator" | "pdf2zh_next" | "pdf2zh" | "babeldoc"
            ) || name.ends_with(".sh");
            if is_target {
                if let Ok(meta) = fs::metadata(&path) {
                    let mut perms = meta.permissions();
                    perms.set_mode(perms.mode() | 0o111);
                    let _ = fs::set_permissions(&path, perms);
                }
            }
        }
    }
}

fn extract_zip_archive(zip_path: &Path, dest_dir: &Path) -> Result<(), RlaError> {
    #[cfg(target_os = "windows")]
    {
        let tar = resolve_executable("tar").ok_or_else(|| {
            RlaError::new(
                ErrorCode::NotFound,
                "未找到系统解压工具 tar，无法解压 Sidecar 压缩包",
                "请手动解压至应用侧边目录并在设置填写路径。",
            )
        })?;
        let tar_out = build_background_command(
            &tar,
            &[
                "-xf".to_string(),
                zip_path.display().to_string(),
                "-C".to_string(),
                dest_dir.display().to_string(),
            ],
        )
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .output()
        .map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("解压翻译引擎失败：{e}"),
                "重试下载。",
            )
        })?;
        if !tar_out.status.success() {
            let err_txt: String = String::from_utf8_lossy(&tar_out.stderr)
                .chars()
                .take(240)
                .collect();
            return Err(RlaError::new(
                ErrorCode::IoError,
                format!("解压翻译引擎压缩包失败：{err_txt}"),
                "压缩包可能不完整，请重新下载。",
            ));
        }
        Ok(())
    }
    #[cfg(not(target_os = "windows"))]
    {
        let zip_s = zip_path.display().to_string();
        let dest_s = dest_dir.display().to_string();
        let attempts: Vec<(&str, Vec<String>)> = vec![
            (
                "unzip",
                vec!["-oq".to_string(), zip_s.clone(), "-d".to_string(), dest_s.clone()],
            ),
            (
                "python3",
                vec![
                    "-m".to_string(),
                    "zipfile".to_string(),
                    "-e".to_string(),
                    zip_s.clone(),
                    dest_s.clone(),
                ],
            ),
            (
                "python",
                vec![
                    "-m".to_string(),
                    "zipfile".to_string(),
                    "-e".to_string(),
                    zip_s.clone(),
                    dest_s.clone(),
                ],
            ),
            ("ditto", vec!["-xk".to_string(), zip_s.clone(), dest_s.clone()]),
            (
                "bsdtar",
                vec!["-xf".to_string(), zip_s, "-C".to_string(), dest_s],
            ),
        ];
        let mut last_err = String::new();
        for (tool, args) in attempts {
            let Some(bin) = resolve_executable(tool) else {
                continue;
            };
            match build_background_command(&bin, &args)
                .stdin(Stdio::null())
                .stdout(Stdio::piped())
                .stderr(Stdio::piped())
                .output()
            {
                Ok(out) if out.status.success() => {
                    #[cfg(unix)]
                    ensure_sidecar_executable_bits(dest_dir, 0);
                    return Ok(());
                }
                Ok(out) => {
                    let msg: String = String::from_utf8_lossy(&out.stderr)
                        .chars()
                        .take(200)
                        .collect();
                    last_err = format!("{tool} 失败：{msg}");
                }
                Err(e) => {
                    last_err = format!("调用 {tool} 失败：{e}");
                }
            }
        }
        Err(RlaError::new(
            ErrorCode::NotFound,
            if last_err.is_empty() {
                "未找到可用的 ZIP 解压工具（unzip / python3 / ditto / bsdtar）".to_string()
            } else {
                format!("解压翻译引擎压缩包失败：{last_err}")
            },
            "请安装 unzip 或 python3 后重试，或手动解压并填写二进制路径。",
        ))
    }
}

pub fn find_sibling_translated_pdf(orig_pdf: &Path) -> Option<PathBuf> {
    let parent = orig_pdf.parent()?;
    let stem = orig_pdf.file_stem()?.to_str()?;
    for suffix in ["-dual.pdf", "-mono.pdf", "-zh.pdf", ".zh.pdf"] {
        let cand = parent.join(format!("{stem}{suffix}"));
        if cand.is_file() {
            return Some(cand);
        }
    }
    None
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TranslationProgressDto {
    pub paper_id: String,
    pub stage: String,
    pub service: String,
    pub translated_chunks: u32,
    pub elapsed_secs: u64,
    pub message: String,
}

#[derive(Default)]
pub struct TranslationRunManager {
    cancel_flag: Arc<AtomicBool>,
    active_pid: Arc<Mutex<Option<u32>>>,
    in_progress: Arc<AtomicBool>,
}

pub struct TranslationRunGuard {
    flag: Arc<AtomicBool>,
}

impl Drop for TranslationRunGuard {
    fn drop(&mut self) {
        self.flag.store(false, Ordering::SeqCst);
    }
}

impl TranslationRunManager {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn begin_run(&self) -> TranslationRunGuard {
        self.in_progress.store(true, Ordering::SeqCst);
        TranslationRunGuard {
            flag: self.in_progress.clone(),
        }
    }

    pub fn is_busy(&self) -> bool {
        self.in_progress.load(Ordering::SeqCst)
            || self
                .active_pid
                .lock()
                .map(|g| g.is_some())
                .unwrap_or(false)
    }

    pub fn reset_before_start(&self) {
        self.cancel_flag.store(false, Ordering::Relaxed);
        if let Ok(mut g) = self.active_pid.lock() {
            *g = None;
        }
    }

    pub fn cancel_flag_arc(&self) -> Arc<AtomicBool> {
        self.cancel_flag.clone()
    }

    pub fn is_cancelled(&self) -> bool {
        self.cancel_flag.load(Ordering::Relaxed)
    }

    fn set_pid(&self, pid: Option<u32>) {
        if let Ok(mut g) = self.active_pid.lock() {
            *g = pid;
        }
    }

    pub fn cancel(&self) -> bool {
        self.cancel_flag.store(true, Ordering::Relaxed);
        let pid_opt = self.active_pid.lock().ok().and_then(|mut g| g.take());
        if let Some(pid) = pid_opt {
            kill_process_tree(pid);
            SessionDiagnostics::global().record(
                "translator",
                "info",
                format!("用户取消翻译任务，已终止子进程 PID {pid}"),
                None,
            );
            return true;
        }
        false
    }
}

struct TranslationPidGuard<'a> {
    mgr: Option<&'a TranslationRunManager>,
}

impl Drop for TranslationPidGuard<'_> {
    fn drop(&mut self) {
        if let Some(m) = self.mgr {
            m.set_pid(None);
        }
    }
}

fn merge_loopback_no_proxy(existing: &str) -> String {
    let mut parts: Vec<String> = existing
        .split(',')
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(ToString::to_string)
        .collect();
    for required in ["127.0.0.1", "localhost", "::1"] {
        if !parts.iter().any(|p| p.eq_ignore_ascii_case(required)) {
            parts.push(required.to_string());
        }
    }
    parts.join(",")
}

fn ensure_loopback_no_proxy(cmd: &mut std::process::Command) {
    let existing = std::env::var("NO_PROXY")
        .or_else(|_| std::env::var("no_proxy"))
        .unwrap_or_default();
    let merged = merge_loopback_no_proxy(&existing);
    cmd.env("NO_PROXY", &merged).env("no_proxy", &merged);
}

fn build_sidecar_args(
    engine_kind: &str,
    config: &TranslatorConfig,
    input_pdf: &Path,
    output_dir: &Path,
    acp_bridge: Option<&AcpBridgeEndpoint>,
) -> Result<Vec<String>, RlaError> {
    let in_str = input_pdf.to_string_lossy().into_owned();
    let out_str = output_dir.to_string_lossy().into_owned();
    match engine_kind {
        "babeldoc" => Ok(vec![
            "--files".to_string(),
            in_str,
            "--output".to_string(),
            out_str,
            "--lang-in".to_string(),
            "en".to_string(),
            "--lang-out".to_string(),
            "zh".to_string(),
        ]),
        "pdf2zh_next" => {
            let mut args = vec![
                "--lang-in".to_string(),
                "en".to_string(),
                "--lang-out".to_string(),
                "zh".to_string(),
                "--output".to_string(),
                out_str,
                "--disable-config-auto-save".to_string(),
                "--watermark-output-mode".to_string(),
                "no_watermark".to_string(),
                "--report-interval".to_string(),
                "1".to_string(),
                if config.output_layout == "dual" {
                    "--no-mono".to_string()
                } else {
                    "--no-dual".to_string()
                },
            ];
            if config.skip_auto_glossary || config.service == "acp" {
                args.push("--no-auto-extract-glossary".to_string());
            }
            match config.service.as_str() {
                "acp" => {
                    let ep = acp_bridge.ok_or_else(|| {
                        RlaError::new(
                            ErrorCode::InvalidInput,
                            "ACP 订阅翻译桥接尚未初始化",
                            "请确认已选择有效的 ACP 代理端后重试。",
                        )
                    })?;
                    let qps = config.acp_bridge_qps.clamp(1, 2);
                    args.push("--openaicompatible".to_string());
                    args.push("--openai-compatible-base-url".to_string());
                    args.push(ep.base_url.clone());
                    args.push("--openai-compatible-model".to_string());
                    args.push(ep.model_tag.clone());
                    args.push("--openai-compatible-timeout".to_string());
                    args.push("180".to_string());
                    args.push("--qps".to_string());
                    args.push(qps.to_string());
                    args.push("--pool-max-workers".to_string());
                    args.push("1".to_string());
                }
                "deepseek" => {
                    let ds_base = config.deepseek_url.trim().trim_end_matches('/');
                    let is_official = ds_base.is_empty()
                        || ds_base.eq_ignore_ascii_case("https://api.deepseek.com")
                        || ds_base.eq_ignore_ascii_case("https://api.deepseek.com/v1");
                    let ds_model = if config.deepseek_model.trim().is_empty() {
                        "deepseek-flash"
                    } else {
                        config.deepseek_model.trim()
                    };
                    if is_official {
                        args.push("--deepseek".to_string());
                        args.push("--deepseek-model".to_string());
                        args.push(ds_model.to_string());
                        if config.deepseek_disable_thinking {
                            args.push("--deepseek-thinking-mode".to_string());
                            args.push("disabled".to_string());
                        }
                    } else {
                        args.push("--openai".to_string());
                        args.push("--openai-model".to_string());
                        args.push(ds_model.to_string());
                        args.push("--openai-base-url".to_string());
                        args.push(ds_base.to_string());
                    }
                }
                "openai" => {
                    let oa_model = if config.openai_model.trim().is_empty() {
                        "gpt-4.1-mini"
                    } else {
                        config.openai_model.trim()
                    };
                    args.push("--openai".to_string());
                    args.push("--openai-model".to_string());
                    args.push(oa_model.to_string());
                    let oa_base = config.openai_url.trim();
                    if !oa_base.is_empty() {
                        args.push("--openai-base-url".to_string());
                        args.push(oa_base.to_string());
                    }
                }
                "ollama" => {
                    let ol_model = if config.ollama_model.trim().is_empty() {
                        "qwen2.5:14b"
                    } else {
                        config.ollama_model.trim()
                    };
                    let ol_host = if config.ollama_url.trim().is_empty() {
                        "http://127.0.0.1:11434"
                    } else {
                        config.ollama_url.trim()
                    };
                    args.push("--ollama".to_string());
                    args.push("--ollama-model".to_string());
                    args.push(ol_model.to_string());
                    args.push("--ollama-host".to_string());
                    args.push(ol_host.to_string());
                }
                "siliconflowfree" => {
                    args.push("--siliconflowfree".to_string());
                    args.push("--qps".to_string());
                    args.push("1".to_string());
                    args.push("--pool-max-workers".to_string());
                    args.push("1".to_string());
                }
                "google" => {
                    args.push("--google".to_string());
                    args.push("--qps".to_string());
                    args.push("1".to_string());
                    args.push("--pool-max-workers".to_string());
                    args.push("1".to_string());
                }
                "bing" => {
                    args.push("--bing".to_string());
                    args.push("--qps".to_string());
                    args.push("1".to_string());
                    args.push("--pool-max-workers".to_string());
                    args.push("1".to_string());
                }
                _ => {
                    args.push("--deepl".to_string());
                }
            }
            args.push(in_str);
            Ok(args)
        }
        "pdf2zh" => {
            let mut args = vec![
                in_str,
                "-li".to_string(),
                "en".to_string(),
                "-lo".to_string(),
                "zh".to_string(),
                "-o".to_string(),
                out_str,
            ];
            match config.service.as_str() {
                "acp" => {
                    let ep = acp_bridge.ok_or_else(|| {
                        RlaError::new(
                            ErrorCode::InvalidInput,
                            "ACP 订阅翻译桥接尚未初始化",
                            "请确认已选择有效的 ACP 代理端后重试。",
                        )
                    })?;
                    args.push("-s".to_string());
                    args.push(format!("openai:{}", ep.model_tag));
                    args.push("-t".to_string());
                    args.push("1".to_string());
                }
                "ollama" => {
                    args.push("-s".to_string());
                    args.push(format!("ollama:{}", config.ollama_model));
                }
                "deepseek" => {
                    args.push("-s".to_string());
                    args.push(format!("deepseek:{}", config.deepseek_model));
                }
                "openai" => {
                    args.push("-s".to_string());
                    args.push(format!("openai:{}", config.openai_model));
                }
                "google" => {
                    args.push("-s".to_string());
                    args.push("google".to_string());
                }
                "bing" => {
                    args.push("-s".to_string());
                    args.push("bing".to_string());
                }
                "siliconflowfree" => {
                    return Err(RlaError::new(
                        ErrorCode::InvalidInput,
                        "旧版 pdf2zh (v1.9.11) 不支持 SiliconFlow 免费后端",
                        "请在「设置 · 翻译与集成 -> 下载翻译引擎到应用」安装 pdf2zh-next。",
                    ));
                }
                _ => {
                    args.push("-s".to_string());
                    args.push("deepl".to_string());
                }
            }
            Ok(args)
        }
        _ => Ok(vec![
            "--input".to_string(),
            in_str,
            "--output-dir".to_string(),
            out_str,
            "--layout".to_string(),
            config.output_layout.clone(),
        ]),
    }
}

#[allow(clippy::too_many_arguments)]
pub fn run_sidecar_translation(
    probe: &TranslatorSidecarProbeDto,
    config: &TranslatorConfig,
    input_pdf: &Path,
    workspace_dir: &Path,
    paper_id: &str,
    ephemeral_api_key: Option<&str>,
    acp_bridge: Option<&AcpBridgeEndpoint>,
    cancel_mgr: Option<&TranslationRunManager>,
    on_progress: &mut dyn FnMut(TranslationProgressDto),
) -> Result<PathBuf, RlaError> {
    let exe_str = probe.resolved_path.as_deref().ok_or_else(|| {
        RlaError::new(
            ErrorCode::NotFound,
            probe.message.clone(),
            "请在「设置 · 翻译与集成 -> 高级」填写外部翻译引擎路径，或直接点击「关联已有译文 PDF」。",
        )
    })?;
    let exe_path = Path::new(exe_str);
    let staging_dir = workspace_dir.join("pdfs").join("sidecar-staging");
    let final_dir = workspace_dir.join("pdfs").join("translated");
    fs::create_dir_all(&staging_dir).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("创建翻译暂存目录失败：{e}"),
            "检查工作区写入权限。",
        )
    })?;
    fs::create_dir_all(&final_dir).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("创建译文目录失败：{e}"),
            "检查工作区写入权限。",
        )
    })?;

    let before: HashSet<PathBuf> = fs::read_dir(&staging_dir)
        .ok()
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .collect();

    let extra_parts = split_command_line(&config.custom_cli_path);
    let mut args = if extra_parts.len() > 1 {
        extra_parts[1..].to_vec()
    } else {
        Vec::new()
    };
    args.extend(build_sidecar_args(
        &probe.engine_kind,
        config,
        input_pdf,
        &staging_dir,
        acp_bridge,
    )?);

    let mut cmd = build_background_command(exe_path, &args);
    cmd.current_dir(workspace_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8");

    apply_proxy_env_if_present(&mut cmd, detect_system_proxy().as_deref());
    ensure_loopback_no_proxy(&mut cmd);

    let ol_host = config.ollama_url.trim();
    let ol_model = config.ollama_model.trim();
    cmd.env("OLLAMA_HOST", ol_host)
        .env("OLLAMA_MODEL", ol_model)
        .env("PDF2ZH_OLLAMA_HOST", ol_host)
        .env("PDF2ZH_OLLAMA_MODEL", ol_model);

    if config.service == "acp" {
        if let Some(ep) = acp_bridge {
            cmd.env("PDF2ZH_OPENAI_COMPATIBLE_API_KEY", &ep.bearer_token)
                .env("OPENAI_API_KEY", &ep.bearer_token)
                .env("OPENAI_BASE_URL", &ep.base_url);
        }
    } else if let Some(key) = ephemeral_api_key.map(str::trim).filter(|k| !k.is_empty()) {
        match config.service.as_str() {
            "deepseek" => {
                cmd.env("DEEPSEEK_API_KEY", key)
                    .env("OPENAI_API_KEY", key)
                    .env("PDF2ZH_DEEPSEEK_API_KEY", key)
                    .env("PDF2ZH_OPENAI_API_KEY", key);
            }
            "deepl" => {
                cmd.env("DEEPL_AUTH_KEY", key)
                    .env("PDF2ZH_DEEPL_AUTH_KEY", key);
            }
            "openai" => {
                cmd.env("OPENAI_API_KEY", key)
                    .env("PDF2ZH_OPENAI_API_KEY", key);
            }
            _ => {}
        }
    }

    let diag = SessionDiagnostics::global();
    diag.record(
        "translator",
        "info",
        format!("启动 Sidecar 翻译进程：{} ({})", exe_path.display(), config.service),
        Some(paper_id),
    );

    on_progress(TranslationProgressDto {
        paper_id: paper_id.to_string(),
        stage: "layout".to_string(),
        service: config.service.clone(),
        translated_chunks: 0,
        elapsed_secs: 0,
        message: "正在识别 PDF 版面、图表与公式…".to_string(),
    });

    let mut child = cmd.spawn().map_err(|e| {
        let msg = format!("启动 Sidecar 翻译进程失败：{e}");
        diag.record("translator", "error", &msg, None);
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            msg,
            "确认外部翻译引擎可执行且与当前系统兼容。",
        )
    })?;

    if let Some(mgr) = cancel_mgr {
        mgr.set_pid(Some(child.id()));
    }
    let _pid_guard = TranslationPidGuard { mgr: cancel_mgr };

    let (line_tx, line_rx) = mpsc::channel::<String>();
    let stdout_handle = spawn_line_stream_reader(child.stdout.take(), line_tx.clone());
    let stderr_handle = spawn_line_stream_reader(child.stderr.take(), line_tx);

    let start = Instant::now();
    let timeout = if config.service == "acp" {
        Duration::from_secs(1200)
    } else {
        Duration::from_secs(600)
    };
    let is_free_svc = is_free_public_service(&config.service);
    let mut stream_state = SidecarStreamState {
        tail: String::new(),
        stage: "layout".to_string(),
        translated_chunks: 0,
        rate_limit_hits: 0,
        last_msg: "正在识别 PDF 版面、图表与公式…".to_string(),
        last_progress_advance: Instant::now(),
        progress_dirty: false,
    };
    let mut last_emit = Instant::now();

    let exit_status = loop {
        drain_sidecar_lines(&line_rx, &mut stream_state);

        if stream_state.progress_dirty || last_emit.elapsed() >= Duration::from_secs(1) {
            stream_state.progress_dirty = false;
            last_emit = Instant::now();
            on_progress(TranslationProgressDto {
                paper_id: paper_id.to_string(),
                stage: stream_state.stage.clone(),
                service: config.service.clone(),
                translated_chunks: stream_state.translated_chunks,
                elapsed_secs: start.elapsed().as_secs(),
                message: stream_state.last_msg.clone(),
            });
        }

        if cancel_mgr.is_some_and(TranslationRunManager::is_cancelled) {
            let pid = child.id();
            kill_process_tree(pid);
            let _ = child.kill();
            let _ = child.wait();
            let _ = stdout_handle.join();
            let _ = stderr_handle.join();
            on_progress(TranslationProgressDto {
                paper_id: paper_id.to_string(),
                stage: "cancelled".to_string(),
                service: config.service.clone(),
                translated_chunks: stream_state.translated_chunks,
                elapsed_secs: start.elapsed().as_secs(),
                message: "已取消翻译任务".to_string(),
            });
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                "已取消翻译任务",
                "可随时重新发起翻译或切换后端。",
            ));
        }

        if is_free_svc
            && stream_state.rate_limit_hits >= 4
            && stream_state.last_progress_advance.elapsed() > Duration::from_secs(45)
        {
            let pid = child.id();
            kill_process_tree(pid);
            let _ = child.kill();
            let _ = child.wait();
            let _ = stdout_handle.join();
            let _ = stderr_handle.join();
            drain_sidecar_lines(&line_rx, &mut stream_state);
            let detail = extract_sidecar_error_summary(&stream_state.tail);
            let log_clip: String = scrub_sensitive_text(&stream_state.tail)
                .chars()
                .take(800)
                .collect();
            let msg = format!(
                "免费公共通道（{}）持续返回限流或拒绝响应（累计 {} 次），已提前终止避免空等{}",
                config.service,
                stream_state.rate_limit_hits,
                if detail.is_empty() {
                    String::new()
                } else {
                    format!("：{detail}")
                }
            );
            diag.record("translator", "error", &msg, Some(&log_clip));
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                msg,
                "建议切换至 ACP 订阅桥、Ollama 本地模型或自有 API Key（如 DeepSeek）。",
            ));
        }

        if let Some(st) = child.try_wait().map_err(|e| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("监控 Sidecar 翻译进程失败：{e}"),
                "重试翻译任务。",
            )
        })? {
            break st;
        }
        if start.elapsed() > timeout {
            let pid = child.id();
            kill_process_tree(pid);
            let _ = child.kill();
            let _ = child.wait();
            let _ = stdout_handle.join();
            let _ = stderr_handle.join();
            drain_sidecar_lines(&line_rx, &mut stream_state);
            let log_clip: String = scrub_sensitive_text(&stream_state.tail)
                .chars()
                .take(800)
                .collect();
            diag.record(
                "translator",
                "error",
                format!("Sidecar 翻译进程超时终止 (>{}s)", timeout.as_secs()),
                Some(&log_clip),
            );
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("Sidecar 翻译进程超过 {} 秒仍未结束，已安全终止", timeout.as_secs()),
                "检查网络代理、模型服务响应速度或更换翻译后端后重试。",
            ));
        }
        thread::sleep(Duration::from_millis(120));
    };

    let _ = stdout_handle.join();
    let _ = stderr_handle.join();
    drain_sidecar_lines(&line_rx, &mut stream_state);
    let combined_tail = stream_state.tail;

    if !exit_status.success() {
        let base_msg = format!("Sidecar 翻译进程异常退出（退出码 {:?}）", exit_status.code());
        let sanitized = scrub_sensitive_text(&combined_tail);
        let log_clip: String = sanitized.chars().take(800).collect();
        let ui_clip = extract_sidecar_error_summary(&combined_tail);
        diag.record("translator", "error", &base_msg, Some(&log_clip));
        let user_msg = if ui_clip.is_empty() {
            base_msg
        } else {
            format!("{base_msg}：{ui_clip}")
        };
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            user_msg,
            "请确认已填写并保存对应服务 API Key / Ollama 状态正常；可在诊断日志导出完整堆栈。",
        ));
    }

    let after_pdfs: Vec<PathBuf> = fs::read_dir(&staging_dir)
        .ok()
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            p.extension()
                .and_then(|s| s.to_str())
                .is_some_and(|e| e.eq_ignore_ascii_case("pdf"))
        })
        .collect();

    let preferred_tag = if config.output_layout == "dual" {
        "dual"
    } else {
        "mono"
    };
    let candidate = after_pdfs
        .iter()
        .filter(|p| !before.contains(*p))
        .find(|p| p.to_string_lossy().to_ascii_lowercase().contains(preferred_tag))
        .or_else(|| after_pdfs.iter().find(|p| !before.contains(*p)))
        .or_else(|| after_pdfs.first())
        .cloned()
        .ok_or_else(|| {
            // pdf2zh_next uses `ignore_error=True` and returns exit code 0 even on fatal failures.
            // Always capture & surface the scrubbed stdout/stderr error summary here.
            let sanitized = scrub_sensitive_text(&combined_tail);
            let log_clip: String = sanitized.chars().take(800).collect();
            let ui_clip = extract_sidecar_error_summary(&combined_tail);
            let msg = if ui_clip.is_empty() {
                "Sidecar 进程退出（码 0）但未在暂存目录生成输出 PDF".to_string()
            } else {
                format!("Sidecar 退出（码 0）但未生成译文 PDF：{ui_clip}")
            };
            diag.record(
                "translator",
                "error",
                &msg,
                Some(if log_clip.is_empty() { paper_id } else { &log_clip }),
            );
            RlaError::new(
                ErrorCode::NotFound,
                msg,
                if is_free_svc {
                    "免费公共通道常因 429/403 失败；建议切换至 ACP 订阅桥、Ollama 本地模型或自有 API Key。"
                } else {
                    "请查看「设置 · 工作区体检」中的诊断日志详情后重试。"
                },
            )
        })?;

    let pdf_bytes = read_bounded_pdf_bytes(&candidate)?;
    let sha = compute_sha256_hex(&pdf_bytes);
    let final_dest = final_dir.join(format!("{paper_id}-{preferred_tag}-{}.pdf", &sha[..8]));
    if !final_dest.exists() {
        let mut f = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&final_dest)
            .map_err(|e| {
                RlaError::new(
                    ErrorCode::IoError,
                    format!("保存译文 PDF 副本失败：{e}"),
                    "检查磁盘空间和权限。",
                )
            })?;
        f.write_all(&pdf_bytes).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("写入译文 PDF 失败：{e}"),
                "检查磁盘空间。",
            )
        })?;
        f.sync_all().map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("落盘译文 PDF 失败：{e}"),
                "检查文件系统健康。",
            )
        })?;
    }
    let _ = fs::remove_file(&candidate);

    Ok(final_dest)
}

#[cfg(test)]
mod tests {
    use super::*;
    use rla_app::write_sample_demo_pdf;
    use tempfile::TempDir;

    #[test]
    fn fake_sidecar_subprocess_produces_valid_translated_pdf() {
        let dir = TempDir::new().unwrap();
        let ws = dir.path().join("ws");
        fs::create_dir_all(&ws).unwrap();
        let orig_pdf = ws.join("orig.pdf");
        write_sample_demo_pdf(&orig_pdf).unwrap();

        let fake_cli = if cfg!(target_os = "windows") {
            let p = dir.path().join("fake_sidecar.cmd");
            // Accepts `--input ... --output-dir <dir> --layout ...`
            fs::write(
                &p,
                "@echo off\r\nsetlocal\r\nset OUTDIR=%~4\r\ncopy /Y \"%~2\" \"%OUTDIR%\\orig-mono.pdf\" >nul\r\n",
            )
            .unwrap();
            p
        } else {
            let p = dir.path().join("fake_sidecar.sh");
            fs::write(&p, "#!/bin/sh\ncp \"$2\" \"$4/orig-mono.pdf\"\n").unwrap();
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let mut perms = fs::metadata(&p).unwrap().permissions();
                perms.set_mode(0o755);
                fs::set_permissions(&p, perms).unwrap();
            }
            p
        };

        let probe = detect_translator_sidecar(&fake_cli.display().to_string(), None);
        assert!(probe.available);
        let cfg = TranslatorConfig::default();
        let out = run_sidecar_translation(
            &probe,
            &cfg,
            &orig_pdf,
            &ws,
            "p01",
            None,
            None,
            None,
            &mut |_| {},
        )
        .unwrap();
        assert!(out.exists());
        let bytes = read_bounded_pdf_bytes(&out).unwrap();
        assert!(bytes.starts_with(b"%PDF-1.4"));
    }

    fn crc32_ieee(data: &[u8]) -> u32 {
        let mut crc: u32 = 0xFFFF_FFFF;
        for &b in data {
            crc ^= u32::from(b);
            for _ in 0..8 {
                let mask = (crc & 1).wrapping_neg() & 0xEDB8_8320;
                crc = (crc >> 1) ^ mask;
            }
        }
        !crc
    }

    fn write_single_file_stored_zip(zip_path: &Path, entry_name: &str, content: &[u8]) {
        let name = entry_name.as_bytes();
        let name_len = name.len() as u16;
        let data_len = content.len() as u32;
        let crc = crc32_ieee(content);
        let mut buf = Vec::new();

        // Local file header (30 bytes + name + content)
        buf.extend_from_slice(&0x0403_4b50u32.to_le_bytes());
        buf.extend_from_slice(&20u16.to_le_bytes()); // version needed
        buf.extend_from_slice(&0u16.to_le_bytes()); // flags
        buf.extend_from_slice(&0u16.to_le_bytes()); // store
        buf.extend_from_slice(&0u16.to_le_bytes()); // mod time
        buf.extend_from_slice(&0u16.to_le_bytes()); // mod date
        buf.extend_from_slice(&crc.to_le_bytes());
        buf.extend_from_slice(&data_len.to_le_bytes());
        buf.extend_from_slice(&data_len.to_le_bytes());
        buf.extend_from_slice(&name_len.to_le_bytes());
        buf.extend_from_slice(&0u16.to_le_bytes()); // extra len
        buf.extend_from_slice(name);
        buf.extend_from_slice(content);

        let cd_offset = buf.len() as u32;

        // Central directory header (46 bytes + name)
        buf.extend_from_slice(&0x0201_4b50u32.to_le_bytes());
        buf.extend_from_slice(&0x0314u16.to_le_bytes()); // made by Unix v2.0
        buf.extend_from_slice(&20u16.to_le_bytes()); // version needed
        buf.extend_from_slice(&0u16.to_le_bytes()); // flags
        buf.extend_from_slice(&0u16.to_le_bytes()); // store
        buf.extend_from_slice(&0u16.to_le_bytes()); // mod time
        buf.extend_from_slice(&0u16.to_le_bytes()); // mod date
        buf.extend_from_slice(&crc.to_le_bytes());
        buf.extend_from_slice(&data_len.to_le_bytes());
        buf.extend_from_slice(&data_len.to_le_bytes());
        buf.extend_from_slice(&name_len.to_le_bytes());
        buf.extend_from_slice(&0u16.to_le_bytes()); // extra len
        buf.extend_from_slice(&0u16.to_le_bytes()); // comment len
        buf.extend_from_slice(&0u16.to_le_bytes()); // disk start
        buf.extend_from_slice(&0u16.to_le_bytes()); // internal attr
        buf.extend_from_slice(&(0o100755u32 << 16).to_le_bytes()); // external attr
        buf.extend_from_slice(&0u32.to_le_bytes()); // local header offset
        buf.extend_from_slice(name);

        let cd_size = (buf.len() as u32) - cd_offset;

        // End of central directory (22 bytes)
        buf.extend_from_slice(&0x0605_4b50u32.to_le_bytes());
        buf.extend_from_slice(&0u16.to_le_bytes()); // disk num
        buf.extend_from_slice(&0u16.to_le_bytes()); // cd disk
        buf.extend_from_slice(&1u16.to_le_bytes()); // entries on disk
        buf.extend_from_slice(&1u16.to_le_bytes()); // total entries
        buf.extend_from_slice(&cd_size.to_le_bytes());
        buf.extend_from_slice(&cd_offset.to_le_bytes());
        buf.extend_from_slice(&0u16.to_le_bytes()); // comment len

        fs::write(zip_path, buf).unwrap();
    }

    #[test]
    fn install_sidecar_from_local_zip_verifies_sha256_and_detects_binary() {
        let dir = TempDir::new().unwrap();
        let cfg_dir = dir.path().join("app-cfg");
        fs::create_dir_all(&cfg_dir).unwrap();

        let (bin_name, body): (&str, &[u8]) = if cfg!(target_os = "windows") {
            ("pdf2zh.cmd", b"@echo off\r\n")
        } else {
            ("pdf2zh", b"#!/bin/sh\necho ok\n")
        };
        let zip_file = dir.path().join("fake-sidecar.zip");
        write_single_file_stored_zip(&zip_file, bin_name, body);

        let receipt = install_sidecar_from_zip_source(
            "github-with-assets",
            "v-test",
            &zip_file.display().to_string(),
            &cfg_dir,
        )
        .unwrap();
        assert!(receipt.ok);
        assert!(receipt.sha256_hex.as_ref().is_some_and(|s| s.len() == 64));
        assert!(receipt.size_bytes > 0);
        let probe = detect_translator_sidecar("", Some(&cfg_dir));
        assert!(probe.available);
        assert_eq!(probe.engine_kind, "pdf2zh");
    }

    #[test]
    fn parse_last_content_length_skips_redirect_zero_header() {
        let headers = "\
HTTP/1.1 302 Found\r\n\
Location: https://cdn.example/file.zip\r\n\
Content-Length: 0\r\n\r\n\
HTTP/1.1 200 OK\r\n\
Content-Length: 52428800\r\n\r\n";
        assert_eq!(parse_last_content_length(headers), Some(52_428_800));
    }

    #[test]
    fn build_sidecar_args_separates_pdf2zh_next_and_legacy_pdf2zh_flags() {
        let in_pdf = Path::new("E:/papers/sample.pdf");
        let out_dir = Path::new("E:/ws/pdfs/staging");

        let mut ds_cfg = TranslatorConfig {
            service: "deepseek".to_string(),
            output_layout: "mono".to_string(),
            deepseek_url: "https://api.deepseek.com/v1".to_string(),
            deepseek_model: "deepseek-flash".to_string(),
            ..TranslatorConfig::default()
        };
        let next_ds = build_sidecar_args("pdf2zh_next", &ds_cfg, in_pdf, out_dir, None).unwrap();
        assert!(next_ds.contains(&"--deepseek".to_string()));
        assert!(next_ds.contains(&"--deepseek-model".to_string()));
        assert!(next_ds.contains(&"deepseek-flash".to_string()));
        assert!(next_ds.contains(&"--no-dual".to_string()));
        assert!(next_ds.contains(&"--no-auto-extract-glossary".to_string()));
        assert!(next_ds.contains(&"--deepseek-thinking-mode".to_string()));
        assert!(next_ds.contains(&"disabled".to_string()));
        assert!(next_ds.contains(&"--disable-config-auto-save".to_string()));
        assert_eq!(next_ds.last().map(String::as_str), Some("E:/papers/sample.pdf"));
        assert!(!next_ds.contains(&"-li".to_string()));
        assert!(!next_ds.iter().any(|a| a.contains("sk-")));

        // Opting out of cost-saving flags omits them cleanly
        ds_cfg.skip_auto_glossary = false;
        ds_cfg.deepseek_disable_thinking = false;
        let next_ds_full = build_sidecar_args("pdf2zh_next", &ds_cfg, in_pdf, out_dir, None).unwrap();
        assert!(!next_ds_full.contains(&"--no-auto-extract-glossary".to_string()));
        assert!(!next_ds_full.contains(&"--deepseek-thinking-mode".to_string()));

        // Custom DeepSeek proxy routes via --openai and never passes --deepseek-thinking-mode
        ds_cfg.deepseek_url = "https://proxy.example.org/v1".to_string();
        ds_cfg.deepseek_disable_thinking = true;
        ds_cfg.output_layout = "dual".to_string();
        let next_ds_proxy = build_sidecar_args("pdf2zh_next", &ds_cfg, in_pdf, out_dir, None).unwrap();
        assert!(next_ds_proxy.contains(&"--openai".to_string()));
        assert!(next_ds_proxy.contains(&"--openai-base-url".to_string()));
        assert!(next_ds_proxy.contains(&"https://proxy.example.org/v1".to_string()));
        assert!(next_ds_proxy.contains(&"--no-mono".to_string()));
        assert!(!next_ds_proxy.contains(&"--deepseek-thinking-mode".to_string()));

        // ACP loopback bridge forces glossary skip, qps=1..2, pool-max-workers=1, no raw token in argv
        let ep = AcpBridgeEndpoint {
            base_url: "http://127.0.0.1:43210/v1".to_string(),
            bearer_token: "SECRET_EPHEMERAL_TOKEN_SHOULD_NOT_BE_IN_ARGV".to_string(),
            model_tag: "acp-bridge".to_string(),
        };
        let acp_cfg = TranslatorConfig {
            service: "acp".to_string(),
            skip_auto_glossary: false,
            acp_bridge_qps: 1,
            ..TranslatorConfig::default()
        };
        let next_acp = build_sidecar_args("pdf2zh_next", &acp_cfg, in_pdf, out_dir, Some(&ep)).unwrap();
        assert!(next_acp.contains(&"--openaicompatible".to_string()));
        assert!(next_acp.contains(&"http://127.0.0.1:43210/v1".to_string()));
        assert!(next_acp.contains(&"--no-auto-extract-glossary".to_string()));
        assert!(next_acp.contains(&"--qps".to_string()));
        assert!(next_acp.contains(&"--pool-max-workers".to_string()));
        assert!(!next_acp.iter().any(|a| a.contains("SECRET_EPHEMERAL_TOKEN")));

        // Free backends emit report intervals and throttle concurrency to avoid instant 429 bans
        for (svc, flag) in [
            ("siliconflowfree", "--siliconflowfree"),
            ("google", "--google"),
            ("bing", "--bing"),
        ] {
            let f_cfg = TranslatorConfig {
                service: svc.to_string(),
                ..TranslatorConfig::default()
            };
            let f_args = build_sidecar_args("pdf2zh_next", &f_cfg, in_pdf, out_dir, None).unwrap();
            assert!(f_args.contains(&flag.to_string()), "{svc} missing {flag}");
            assert!(f_args.contains(&"--report-interval".to_string()), "{svc} missing --report-interval");
            assert!(f_args.contains(&"--qps".to_string()), "{svc} missing --qps");
            assert!(f_args.contains(&"--pool-max-workers".to_string()), "{svc} missing --pool-max-workers");
        }

        let oa_cfg = TranslatorConfig {
            service: "openai".to_string(),
            openai_url: "https://api.openai.com/v1".to_string(),
            openai_model: "gpt-4.1-mini".to_string(),
            ..TranslatorConfig::default()
        };
        let next_oa = build_sidecar_args("pdf2zh_next", &oa_cfg, in_pdf, out_dir, None).unwrap();
        assert!(next_oa.contains(&"--openai".to_string()));
        assert!(next_oa.contains(&"--openai-model".to_string()));
        assert!(next_oa.contains(&"gpt-4.1-mini".to_string()));

        let ol_cfg = TranslatorConfig {
            service: "ollama".to_string(),
            ollama_url: "http://127.0.0.1:11434".to_string(),
            ollama_model: "qwen2.5:14b".to_string(),
            ..TranslatorConfig::default()
        };
        let next_ol = build_sidecar_args("pdf2zh_next", &ol_cfg, in_pdf, out_dir, None).unwrap();
        assert!(next_ol.contains(&"--ollama".to_string()));
        assert!(next_ol.contains(&"--ollama-host".to_string()));

        let dl_cfg = TranslatorConfig {
            service: "deepl".to_string(),
            ..TranslatorConfig::default()
        };
        let next_dl = build_sidecar_args("pdf2zh_next", &dl_cfg, in_pdf, out_dir, None).unwrap();
        assert!(next_dl.contains(&"--deepl".to_string()));

        let legacy = build_sidecar_args("pdf2zh", &ds_cfg, in_pdf, out_dir, None).unwrap();
        assert_eq!(legacy[0], "E:/papers/sample.pdf");
        assert!(legacy.contains(&"-li".to_string()));
        assert!(legacy.contains(&"-lo".to_string()));
        assert!(legacy.contains(&"-s".to_string()));

        let sf_legacy = TranslatorConfig {
            service: "siliconflowfree".to_string(),
            ..TranslatorConfig::default()
        };
        assert!(build_sidecar_args("pdf2zh", &sf_legacy, in_pdf, out_dir, None).is_err());
    }

    #[test]
    fn merge_loopback_no_proxy_preserves_existing_and_adds_loopbacks() {
        assert_eq!(
            merge_loopback_no_proxy("internal.corp,127.0.0.1"),
            "internal.corp,127.0.0.1,localhost,::1"
        );
        assert_eq!(merge_loopback_no_proxy(""), "127.0.0.1,localhost,::1");
    }

    #[test]
    fn legacy_translator_config_json_deserializes_with_cost_saving_defaults() {
        let legacy_json = r#"{
            "enabled": true,
            "service": "deepseek",
            "output_layout": "mono",
            "sidecar_mode": "builtin-sidecar-r4",
            "custom_cli_path": "",
            "auto_detect_sibling": true,
            "ollama_url": "http://127.0.0.1:11434",
            "ollama_model": "qwen2.5:14b",
            "deepseek_url": "https://api.deepseek.com/v1",
            "deepseek_model": "deepseek-flash",
            "openai_url": "https://api.openai.com/v1",
            "openai_model": "gpt-4.1-mini",
            "deepl_tier": "free"
        }"#;
        let legacy: TranslatorConfig = serde_json::from_str(legacy_json).unwrap();
        assert!(legacy.skip_auto_glossary);
        assert!(legacy.deepseek_disable_thinking);
        assert_eq!(legacy.acp_bridge_agent, "inherit");
        assert_eq!(legacy.acp_bridge_qps, 1);
    }

    #[test]
    fn strip_ansi_and_extract_error_summary_handle_noisy_logs() {
        let noisy = "\x1b[32mINFO\x1b[0m starting\n\x1b[31mWARNING: 429 Too Many Requests - RPM limit exceeded\x1b[0m\nINFO done";
        assert_eq!(strip_ansi_codes("\x1b[32mOK\x1b[0m"), "OK");
        let summary = extract_sidecar_error_summary(noisy);
        assert!(summary.contains("429") || summary.contains("RPM limit exceeded"), "got: {summary}");
    }

    #[test]
    fn zero_exit_without_output_pdf_surfaces_error_and_logs_diagnostics() {
        let dir = TempDir::new().unwrap();
        let ws = dir.path().join("ws-zero-exit");
        fs::create_dir_all(&ws).unwrap();
        let orig_pdf = ws.join("orig.pdf");
        write_sample_demo_pdf(&orig_pdf).unwrap();

        let fake_cli = if cfg!(target_os = "windows") {
            let p = dir.path().join("fake_zero_err.cmd");
            fs::write(
                &p,
                "@echo off\r\necho Translating 1/10...\r\necho HTTP 429 Too Many Requests: RPM limit exceeded 1>&2\r\nexit /b 0\r\n",
            )
            .unwrap();
            p
        } else {
            let p = dir.path().join("fake_zero_err.sh");
            fs::write(
                &p,
                "#!/bin/sh\necho 'Translating 1/10...'\necho 'HTTP 429 Too Many Requests: RPM limit exceeded' >&2\nexit 0\n",
            )
            .unwrap();
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let mut perms = fs::metadata(&p).unwrap().permissions();
                perms.set_mode(0o755);
                fs::set_permissions(&p, perms).unwrap();
            }
            p
        };

        let probe = detect_translator_sidecar(&fake_cli.display().to_string(), None);
        let cfg = TranslatorConfig {
            service: "siliconflowfree".to_string(),
            ..TranslatorConfig::default()
        };
        let mut events = Vec::new();
        let err = run_sidecar_translation(
            &probe,
            &cfg,
            &orig_pdf,
            &ws,
            "p-zero",
            None,
            None,
            None,
            &mut |ev| events.push(ev),
        )
        .unwrap_err();
        assert!(
            err.message.contains("429") || err.message.contains("RPM"),
            "expected 429 in zero-exit error message, got: {}",
            err.message
        );
        let diag = SessionDiagnostics::global().summary(40);
        assert!(
            diag.recent_entries
                .iter()
                .any(|e| e.module == "translator" && e.level == "error" && (e.message.contains("429") || e.detail.contains("429"))),
            "expected translator error diagnostic entry"
        );
    }

    #[test]
    fn streaming_progress_parses_chunk_fraction_and_produces_pdf() {
        let dir = TempDir::new().unwrap();
        let ws = dir.path().join("ws-stream-ok");
        fs::create_dir_all(&ws).unwrap();
        let orig_pdf = ws.join("orig.pdf");
        write_sample_demo_pdf(&orig_pdf).unwrap();

        let fake_cli = if cfg!(target_os = "windows") {
            let p = dir.path().join("fake_stream_ok.cmd");
            fs::write(
                &p,
                "@echo off\r\necho Translating 3/6\r\ncopy /Y \"%~2\" \"%~4\\orig-mono.pdf\" >nul\r\n",
            )
            .unwrap();
            p
        } else {
            let p = dir.path().join("fake_stream_ok.sh");
            fs::write(
                &p,
                "#!/bin/sh\necho 'Translating 3/6'\ncp \"$2\" \"$4/orig-mono.pdf\"\n",
            )
            .unwrap();
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let mut perms = fs::metadata(&p).unwrap().permissions();
                perms.set_mode(0o755);
                fs::set_permissions(&p, perms).unwrap();
            }
            p
        };

        let probe = detect_translator_sidecar(&fake_cli.display().to_string(), None);
        let cfg = TranslatorConfig::default();
        let mut events = Vec::new();
        let out = run_sidecar_translation(
            &probe,
            &cfg,
            &orig_pdf,
            &ws,
            "p-stream",
            None,
            None,
            None,
            &mut |ev| events.push(ev),
        )
        .unwrap();
        assert!(out.exists());
        assert!(
            events.iter().any(|e| e.stage == "translating" && e.translated_chunks == 3),
            "expected translating progress event with chunk 3, got: {:?}",
            events
        );
    }
}
