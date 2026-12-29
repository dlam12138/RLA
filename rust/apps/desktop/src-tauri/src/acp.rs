use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use rla_domain::{compute_sha256_hex, ErrorCode, Paper, RlaError};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::diagnostics::SessionDiagnostics;
use crate::proc_util::{
    build_background_command, detect_system_proxy, resolve_executable, split_command_line,
};

const SESSION_IDLE_TTL: Duration = Duration::from_secs(30 * 60);

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AcpModelDto {
    pub id: String,
    pub name: String,
    pub description: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AcpConfigValueOptionDto {
    pub value: String,
    pub name: String,
    pub description: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AcpConfigOptionDto {
    pub id: String,
    pub name: String,
    pub category: String,
    pub current_value: Option<String>,
    pub options: Vec<AcpConfigValueOptionDto>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AcpProbeResultDto {
    pub available: bool,
    pub command: String,
    pub resolved_path: Option<String>,
    pub agent_name: String,
    pub agent_version: String,
    pub protocol_version: Option<u32>,
    pub models: Vec<AcpModelDto>,
    pub current_model_id: Option<String>,
    pub session_id: Option<String>,
    pub reused_session: bool,
    pub turn_count: u32,
    pub supports_close: bool,
    pub config_options: Vec<AcpConfigOptionDto>,
    pub message: String,
    pub stderr_excerpt: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AcpSessionStatusDto {
    pub active: bool,
    pub command: String,
    pub resolved_path: Option<String>,
    pub workspace_dir: Option<String>,
    pub session_id: Option<String>,
    pub agent_name: String,
    pub agent_version: String,
    pub protocol_version: Option<u32>,
    pub turn_count: u32,
    pub supports_close: bool,
    pub models: Vec<AcpModelDto>,
    pub current_model_id: Option<String>,
    pub config_options: Vec<AcpConfigOptionDto>,
}

impl AcpSessionStatusDto {
    fn inactive() -> Self {
        Self {
            active: false,
            command: String::new(),
            resolved_path: None,
            workspace_dir: None,
            session_id: None,
            agent_name: String::new(),
            agent_version: String::new(),
            protocol_version: None,
            turn_count: 0,
            supports_close: false,
            models: Vec::new(),
            current_model_id: None,
            config_options: Vec::new(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AcpAnswerDto {
    pub answer: String,
    pub thought_summary: String,
    pub agent_name: String,
    pub model_id: String,
    pub cited_papers: Vec<String>,
    pub cancelled: bool,
    pub session_id: String,
    pub turn_count: u32,
    pub config_options: Vec<AcpConfigOptionDto>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AcpStreamEventDto {
    pub turn_id: String,
    pub session_id: String,
    pub kind: String,
    pub text: String,
    pub stop_reason: Option<String>,
}

#[derive(Debug, Clone)]
pub struct AcpRawPromptResult {
    pub raw_text: String,
    pub thought_summary: String,
    pub agent_name: String,
    pub model_id: String,
    pub cancelled: bool,
    pub session_id: String,
    pub turn_count: u32,
    pub config_options: Vec<AcpConfigOptionDto>,
    pub status: AcpSessionStatusDto,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AcpAdapterStatusDto {
    pub id: String,
    pub label: String,
    pub package_name: String,
    pub preset_command: String,
    pub installed_managed: bool,
    pub installed_version: Option<String>,
    pub managed_path: Option<String>,
    pub system_path: Option<String>,
    pub host_cli_available: bool,
    pub npm_available: bool,
    pub status_text: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AcpAdapterInstallResultDto {
    pub ok: bool,
    pub adapter_id: String,
    pub package_name: String,
    pub installed_version: Option<String>,
    pub resolved_path: Option<String>,
    pub adapters: Vec<AcpAdapterStatusDto>,
    pub message: String,
}

struct AcpAdapterSpec {
    id: &'static str,
    label: &'static str,
    package_name: &'static str,
    bin_name: &'static str,
    preset_command: &'static str,
    host_cli_bin: &'static str,
}

const ACP_ADAPTER_SPECS: [AcpAdapterSpec; 4] = [
    AcpAdapterSpec {
        id: "dsh",
        label: "DSH",
        package_name: "@deepseek-ai/dsh",
        bin_name: "dsh",
        preset_command: "dsh --profile acp",
        host_cli_bin: "dsh",
    },
    AcpAdapterSpec {
        id: "claude",
        label: "Claude Code",
        package_name: "@agentclientprotocol/claude-agent-acp",
        bin_name: "claude-agent-acp",
        preset_command: "npx -y @agentclientprotocol/claude-agent-acp",
        host_cli_bin: "claude",
    },
    AcpAdapterSpec {
        id: "codex",
        label: "Codex CLI",
        package_name: "@agentclientprotocol/codex-acp",
        bin_name: "codex-acp",
        preset_command: "npx -y @agentclientprotocol/codex-acp",
        host_cli_bin: "codex",
    },
    AcpAdapterSpec {
        id: "gemini",
        label: "Gemini CLI",
        package_name: "@google/gemini-cli",
        bin_name: "gemini",
        preset_command: "gemini --experimental-acp",
        host_cli_bin: "gemini",
    },
];

pub fn managed_acp_adapters_root(app_config_dir: &Path) -> PathBuf {
    app_config_dir.join("acp-adapters")
}

fn find_managed_adapter_bin(
    app_config_dir: &Path,
    adapter_id: &str,
    bin_name: &str,
) -> Option<PathBuf> {
    let bin_dir = managed_acp_adapters_root(app_config_dir)
        .join(adapter_id)
        .join("node_modules")
        .join(".bin");
    #[cfg(target_os = "windows")]
    let suffixes = [".exe", ".cmd", ".bat"];
    #[cfg(not(target_os = "windows"))]
    let suffixes = [""];
    for suffix in suffixes {
        let candidate = bin_dir.join(format!("{bin_name}{suffix}"));
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    None
}

fn read_managed_adapter_version(
    app_config_dir: &Path,
    adapter_id: &str,
    package_name: &str,
) -> Option<String> {
    let mut pkg_dir = managed_acp_adapters_root(app_config_dir)
        .join(adapter_id)
        .join("node_modules");
    for seg in package_name.split('/') {
        pkg_dir = pkg_dir.join(seg);
    }
    let raw = fs::read_to_string(pkg_dir.join("package.json")).ok()?;
    let val: Value = serde_json::from_str(&raw).ok()?;
    val.get("version")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(ToString::to_string)
}

fn detect_known_adapter_target(parts: &[String]) -> Option<(&'static str, usize)> {
    let first = parts.first()?.trim().to_ascii_lowercase();
    let stem = Path::new(&first)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or(&first);
    if stem == "dsh" {
        return Some(("dsh", 1));
    }
    if matches!(stem, "claude-code-acp" | "claude-agent-acp") {
        return Some(("claude", 1));
    }
    if stem == "codex-acp" {
        return Some(("codex", 1));
    }
    if stem == "gemini" {
        return Some(("gemini", 1));
    }
    if stem == "npx" {
        for (idx, arg) in parts.iter().enumerate().skip(1) {
            let lower = arg.trim().to_ascii_lowercase();
            if lower == "@agentclientprotocol/claude-agent-acp"
                || lower.starts_with("@agentclientprotocol/claude-agent-acp@")
            {
                return Some(("claude", idx + 1));
            }
            if lower == "@agentclientprotocol/codex-acp"
                || lower.starts_with("@agentclientprotocol/codex-acp@")
            {
                return Some(("codex", idx + 1));
            }
            if lower == "@deepseek-ai/dsh" || lower.starts_with("@deepseek-ai/dsh@") {
                return Some(("dsh", idx + 1));
            }
            if lower == "@google/gemini-cli" || lower.starts_with("@google/gemini-cli@") {
                return Some(("gemini", idx + 1));
            }
        }
    }
    None
}

pub fn resolve_acp_command(
    command_str: &str,
    app_config_dir: Option<&Path>,
) -> Result<(PathBuf, Vec<String>, bool), RlaError> {
    let diag = SessionDiagnostics::global();
    let parts = split_command_line(command_str);
    if parts.is_empty() {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "ACP 启动命令不能为空",
            "请在「设置 · Agent」填写可执行启动命令，例如 dsh --profile acp。",
        ));
    }

    if let Some((adapter_id, extra_start)) = detect_known_adapter_target(&parts) {
        let extra_args = parts.get(extra_start..).unwrap_or(&[]).to_vec();
        match adapter_id {
            "dsh" => {
                if let Some(sys_bin) = resolve_executable("dsh") {
                    return Ok((sys_bin, extra_args, false));
                }
                if let Some(managed) =
                    app_config_dir.and_then(|dir| find_managed_adapter_bin(dir, "dsh", "dsh"))
                {
                    diag.record(
                        "acp",
                        "info",
                        "使用应用内置托管 DSH 适配器",
                        Some(&managed.display().to_string()),
                    );
                    return Ok((managed, extra_args, false));
                }
                let msg = "未在系统 PATH 或应用托管目录找到 'dsh'".to_string();
                diag.record("acp", "warn", &msg, None);
                return Err(RlaError::new(
                    ErrorCode::NotFound,
                    msg,
                    "可在设置页「应用托管 ACP 适配器」安装 DSH，或确认全局 dsh 已加入 PATH。",
                ));
            }
            "gemini" => {
                if let Some(sys_bin) = resolve_executable("gemini") {
                    return Ok((sys_bin, extra_args, false));
                }
                if let Some(managed) =
                    app_config_dir.and_then(|dir| find_managed_adapter_bin(dir, "gemini", "gemini"))
                {
                    diag.record(
                        "acp",
                        "info",
                        "使用应用内置托管 Gemini CLI 适配器",
                        Some(&managed.display().to_string()),
                    );
                    return Ok((managed, extra_args, false));
                }
                let msg = "未在系统 PATH 或应用托管目录找到 'gemini'".to_string();
                diag.record("acp", "warn", &msg, None);
                return Err(RlaError::new(
                    ErrorCode::NotFound,
                    msg,
                    "可在设置页「应用托管 ACP 适配器」安装 Gemini CLI，或确认全局 gemini 已加入 PATH。",
                ));
            }
            "claude" | "codex" => {
                let spec = ACP_ADAPTER_SPECS
                    .iter()
                    .find(|s| s.id == adapter_id)
                    .expect("adapter spec exists");
                if let Some(managed) = app_config_dir
                    .and_then(|dir| find_managed_adapter_bin(dir, spec.id, spec.bin_name))
                {
                    diag.record(
                        "acp",
                        "info",
                        format!("使用应用内置托管 {} ACP 适配器（免 npx 冷启动）", spec.label),
                        Some(&managed.display().to_string()),
                    );
                    return Ok((managed, extra_args, false));
                }
                let sys_candidates: &[&str] = if adapter_id == "claude" {
                    &["claude-agent-acp", "claude-code-acp"]
                } else {
                    &["codex-acp"]
                };
                for cand in sys_candidates {
                    if let Some(sys_bin) = resolve_executable(cand) {
                        return Ok((sys_bin, extra_args, false));
                    }
                }
                if let Some(npx_path) = resolve_executable("npx") {
                    let mut args = vec!["-y".to_string(), spec.package_name.to_string()];
                    args.extend(extra_args);
                    if !parts[0].eq_ignore_ascii_case("npx") {
                        diag.record(
                            "acp",
                            "info",
                            format!("未在 PATH 找到 '{}'，自动回退为 npx {}", parts[0], spec.package_name),
                            Some(&npx_path.display().to_string()),
                        );
                    }
                    return Ok((npx_path, args, true));
                }
                let msg = format!(
                    "未找到 {} ACP 适配器，且系统未安装 Node.js / npx（包名：{}）",
                    spec.label, spec.package_name
                );
                diag.record("acp", "warn", &msg, None);
                return Err(RlaError::new(
                    ErrorCode::NotFound,
                    msg,
                    "请安装 Node.js（含 npx）并在设置页安装应用托管适配器，或填写自定义启动命令。",
                ));
            }
            _ => {}
        }
    }

    let first = &parts[0];
    if let Some(found) = resolve_executable(first) {
        let lower = first.to_ascii_lowercase();
        let is_npx = lower == "npx" || lower.ends_with("\\npx") || lower.ends_with("/npx");
        return Ok((found, parts[1..].to_vec(), is_npx));
    }

    let msg = format!("在本机 PATH 或指定路径未找到 ACP 可执行文件 '{first}'");
    diag.record("acp", "warn", &msg, None);
    Err(RlaError::new(
        ErrorCode::NotFound,
        msg,
        "请先安装对应 ACP Agent 并加入 PATH，或填写完整可执行文件路径。",
    ))
}

pub fn detect_acp_adapters(app_config_dir: Option<&Path>) -> Vec<AcpAdapterStatusDto> {
    let npm_available = resolve_executable("npm").is_some();
    ACP_ADAPTER_SPECS
        .iter()
        .map(|spec| {
            let managed = app_config_dir
                .and_then(|dir| find_managed_adapter_bin(dir, spec.id, spec.bin_name));
            let version = app_config_dir
                .and_then(|dir| read_managed_adapter_version(dir, spec.id, spec.package_name));
            let sys_bin = if spec.id == "claude" {
                resolve_executable("claude-agent-acp").or_else(|| resolve_executable("claude-code-acp"))
            } else {
                resolve_executable(spec.bin_name)
            };
            let host_cli_available = resolve_executable(spec.host_cli_bin).is_some();
            let installed_managed = managed.is_some();

            let status_text = if installed_managed {
                let ver_label = version.as_deref().unwrap_or("已安装");
                if spec.id == "dsh" || spec.id == "gemini" || host_cli_available {
                    format!("已托管到应用（{ver_label}，直连本地入口）")
                } else {
                    format!(
                        "已托管到应用（{ver_label}；若握手失败请确认本机已登录 {} CLI）",
                        spec.host_cli_bin
                    )
                }
            } else if sys_bin.is_some() {
                "系统 PATH 已安装全局入口".to_string()
            } else if npm_available {
                "未安装托管包（当前运行依赖 npx 首次拉包；可一键安装到应用）".to_string()
            } else {
                "未检测到托管包，且系统未找到 npm / Node.js".to_string()
            };

            AcpAdapterStatusDto {
                id: spec.id.to_string(),
                label: spec.label.to_string(),
                package_name: spec.package_name.to_string(),
                preset_command: spec.preset_command.to_string(),
                installed_managed,
                installed_version: version,
                managed_path: managed.map(|p| p.display().to_string()),
                system_path: sys_bin.map(|p| p.display().to_string()),
                host_cli_available,
                npm_available,
                status_text,
            }
        })
        .collect()
}

pub fn install_acp_adapter(
    adapter_id: &str,
    app_config_dir: &Path,
) -> Result<AcpAdapterInstallResultDto, RlaError> {
    let diag = SessionDiagnostics::global();
    let normalized_id = adapter_id.trim().to_ascii_lowercase();
    let spec = ACP_ADAPTER_SPECS
        .iter()
        .find(|s| s.id == normalized_id)
        .ok_or_else(|| {
            RlaError::new(
                ErrorCode::InvalidInput,
                format!("未知的 ACP 适配器标识：{adapter_id}"),
                "请选择 dsh、claude、codex 或 gemini。",
            )
        })?;

    let npm = resolve_executable("npm").ok_or_else(|| {
        RlaError::new(
            ErrorCode::NotFound,
            "系统未检测到 npm，无法在应用内安装 ACP 适配器",
            "请先安装 Node.js（附带 npm），或继续填写自定义本地可执行路径。",
        )
    })?;

    let prefix_dir = managed_acp_adapters_root(app_config_dir).join(spec.id);
    fs::create_dir_all(&prefix_dir).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("创建 ACP 适配器目录失败：{e}"),
            "检查应用配置目录写入权限。",
        )
    })?;

    let override_key = format!("RLA_ACP_ADAPTER_SPEC_{}", spec.id.to_ascii_uppercase());
    let package_spec = std::env::var(&override_key)
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| spec.package_name.to_string());

    diag.record(
        "acp",
        "info",
        format!("开始在应用目录安装 {} ACP 适配器 ({package_spec})", spec.label),
        Some(&prefix_dir.display().to_string()),
    );

    let mut npm_cmd = build_background_command(
        &npm,
        &[
            "install".to_string(),
            "--prefix".to_string(),
            prefix_dir.display().to_string(),
            "--no-audit".to_string(),
            "--no-fund".to_string(),
            package_spec,
        ],
    );
    npm_cmd
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    if std::env::var_os("HTTPS_PROXY").is_none() && std::env::var_os("https_proxy").is_none() {
        if let Some(proxy) = detect_system_proxy() {
            npm_cmd
                .env("HTTPS_PROXY", &proxy)
                .env("HTTP_PROXY", &proxy)
                .env("NO_PROXY", "127.0.0.1,localhost,::1");
        }
    }

    let out = npm_cmd.output().map_err(|e| {
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("启动 npm 安装 ACP 适配器失败：{e}"),
            "检查 Node.js 与 npm 环境。",
        )
    })?;

    if !out.status.success() {
        let err_txt: String = String::from_utf8_lossy(&out.stderr)
            .chars()
            .take(260)
            .collect();
        diag.record(
            "acp",
            "error",
            format!("安装 {} ACP 适配器失败", spec.label),
            Some(&err_txt),
        );
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("安装 {} 适配器失败：{err_txt}", spec.label),
            "请检查 npm 网络或代理配置后重试。",
        ));
    }

    let managed = find_managed_adapter_bin(app_config_dir, spec.id, spec.bin_name);
    let version = read_managed_adapter_version(app_config_dir, spec.id, spec.package_name);
    let adapters = detect_acp_adapters(Some(app_config_dir));
    let ok = managed.is_some();
    let msg = if ok {
        format!(
            "已在应用内安装并启用 {} ACP 适配器{}",
            spec.label,
            version
                .as_deref()
                .map(|v| format!(" (v{v})"))
                .unwrap_or_default()
        )
    } else {
        format!("npm 已完成 {} 安装，但未定位到 .bin 入口，请检查系统环境", spec.label)
    };
    diag.record(
        "acp",
        if ok { "info" } else { "warn" },
        &msg,
        managed.as_ref().map(|p| p.display().to_string()).as_deref(),
    );

    Ok(AcpAdapterInstallResultDto {
        ok,
        adapter_id: spec.id.to_string(),
        package_name: spec.package_name.to_string(),
        installed_version: version,
        resolved_path: managed.map(|p| p.display().to_string()),
        adapters,
        message: msg,
    })
}

enum CallOutcome {
    Completed(Value),
    CancelledByStop,
}

struct AcpSession {
    child: Child,
    stdin: Arc<Mutex<Option<ChildStdin>>>,
    rx: Receiver<String>,
    stderr_rx: Receiver<String>,
    next_id: u64,
}

impl AcpSession {
    fn spawn(
        command_str: &str,
        workspace_dir: &Path,
        app_config_dir: Option<&Path>,
    ) -> Result<(Self, String, bool), RlaError> {
        let diag = SessionDiagnostics::global();
        let (resolved, spawn_args, is_npx_launch) =
            resolve_acp_command(command_str, app_config_dir)?;

        let mut cmd = build_background_command(&resolved, &spawn_args);
        cmd.current_dir(workspace_dir)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        if std::env::var_os("HTTPS_PROXY").is_none() && std::env::var_os("https_proxy").is_none() {
            if let Some(proxy) = detect_system_proxy() {
                cmd.env("HTTPS_PROXY", &proxy)
                    .env("HTTP_PROXY", &proxy)
                    .env("NO_PROXY", "127.0.0.1,localhost,::1")
                    .env("no_proxy", "127.0.0.1,localhost,::1");
            }
        }

        let mut child = cmd.spawn().map_err(|e| {
            let msg = format!("启动 ACP 进程 '{}' 失败：{e}", resolved.display());
            diag.record("acp", "error", &msg, Some(command_str));
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                msg,
                "检查命令参数与工作区权限。",
            )
        })?;
        let stdin = Arc::new(Mutex::new(child.stdin.take()));
        let stdout = child.stdout.take().ok_or_else(|| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "ACP 子进程未提供 stdout 管道",
                "确认命令按 stdio 运行 ACP。",
            )
        })?;
        let stderr = child.stderr.take();

        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            let reader = BufReader::new(stdout);
            for line in reader.lines().map_while(Result::ok) {
                let t = line.trim();
                if !t.is_empty() {
                    let _ = tx.send(t.to_string());
                }
            }
        });

        let (err_tx, stderr_rx) = mpsc::channel();
        if let Some(err_pipe) = stderr {
            thread::spawn(move || {
                let reader = BufReader::new(err_pipe);
                for line in reader.lines().map_while(Result::ok) {
                    let _ = err_tx.send(line);
                }
            });
        }

        diag.record(
            "acp",
            "info",
            format!("已启动 ACP 子进程：{}", resolved.display()),
            Some(&spawn_args.join(" ")),
        );

        Ok((
            Self {
                child,
                stdin,
                rx,
                stderr_rx,
                next_id: 1,
            },
            resolved.display().to_string(),
            is_npx_launch,
        ))
    }

    fn is_alive(&mut self) -> bool {
        matches!(self.child.try_wait(), Ok(None))
    }

    fn collect_stderr(&self) -> String {
        let mut lines = Vec::new();
        while let Ok(l) = self.stderr_rx.try_recv() {
            lines.push(l);
        }
        let joined = lines.join(" | ");
        joined.chars().take(280).collect()
    }

    fn write_json_to_stdin(
        stdin_arc: &Arc<Mutex<Option<ChildStdin>>>,
        msg: &Value,
    ) -> Result<(), RlaError> {
        let mut payload = serde_json::to_string(msg).map_err(|e| {
            RlaError::new(
                ErrorCode::InvalidInput,
                format!("序列化 ACP 请求失败：{e}"),
                "重试对话请求。",
            )
        })?;
        payload.push('\n');

        let mut guard = stdin_arc.lock().map_err(|_| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "ACP stdin 锁异常",
                "请重置 ACP 会话。",
            )
        })?;
        let Some(stdin) = guard.as_mut() else {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "ACP stdin 通道已关闭",
                "重新建立 ACP 会话。",
            ));
        };
        stdin.write_all(payload.as_bytes()).map_err(|e| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("写入 ACP stdin 失败：{e}"),
                "检查 ACP 进程是否提前退出。",
            )
        })?;
        let _ = stdin.flush();
        Ok(())
    }

    fn send_json(&self, msg: &Value) -> Result<(), RlaError> {
        Self::write_json_to_stdin(&self.stdin, msg)
    }

    fn call_method(
        &mut self,
        method: &str,
        params: Value,
        timeout: Duration,
        on_update: &mut dyn FnMut(&Value),
    ) -> Result<Value, RlaError> {
        match self.call_method_with_cancel(method, params, timeout, None, on_update)? {
            CallOutcome::Completed(val) => Ok(val),
            CallOutcome::CancelledByStop => Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("ACP 方法 '{method}' 被中断"),
                "请重新发送或重置会话。",
            )),
        }
    }

    fn call_method_with_cancel(
        &mut self,
        method: &str,
        params: Value,
        timeout: Duration,
        cancel_flag: Option<&AtomicBool>,
        on_update: &mut dyn FnMut(&Value),
    ) -> Result<CallOutcome, RlaError> {
        let id = self.next_id;
        self.next_id += 1;
        let req = json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": method,
            "params": params
        });
        self.send_json(&req)?;

        let deadline = Instant::now() + timeout;
        let mut cancel_deadline: Option<Instant> = None;

        loop {
            if cancel_flag.is_some_and(|f| f.load(Ordering::Relaxed)) && cancel_deadline.is_none() {
                cancel_deadline = Some(Instant::now() + Duration::from_secs(3));
            }
            if cancel_deadline.is_some_and(|cd| Instant::now() >= cd) {
                return Ok(CallOutcome::CancelledByStop);
            }

            let now = Instant::now();
            if now >= deadline {
                return Err(RlaError::new(
                    ErrorCode::ExternalConnectorOffline,
                    format!(
                        "ACP 方法 '{method}' 超时（{} 秒）{}",
                        timeout.as_secs(),
                        self.format_stderr_hint()
                    ),
                    "请检查命令是否支持 ACP stdio JSON-RPC（注意部分 CLI 需加 `--acp` 子参数）。",
                ));
            }

            let effective_end = match cancel_deadline {
                Some(cd) if cd < deadline => cd,
                _ => deadline,
            };
            let poll_wait = effective_end
                .saturating_duration_since(now)
                .min(Duration::from_millis(200));

            let line = match self.rx.recv_timeout(poll_wait) {
                Ok(l) => l,
                Err(RecvTimeoutError::Timeout) => continue,
                Err(RecvTimeoutError::Disconnected) => {
                    if cancel_flag.is_some_and(|f| f.load(Ordering::Relaxed)) {
                        return Ok(CallOutcome::CancelledByStop);
                    }
                    return Err(RlaError::new(
                        ErrorCode::ExternalConnectorOffline,
                        format!(
                            "ACP 子进程在响应 '{method}' 前关闭或超时{}",
                            self.format_stderr_hint()
                        ),
                        "请在「检查 ACP 启动配置」查看命令诊断信息。",
                    ));
                }
            };

            let Ok(msg) = serde_json::from_str::<Value>(&line) else {
                continue;
            };

            if msg.get("id").and_then(Value::as_u64) == Some(id) && msg.get("method").is_none() {
                if let Some(err_obj) = msg.get("error") {
                    if cancel_flag.is_some_and(|f| f.load(Ordering::Relaxed)) {
                        return Ok(CallOutcome::Completed(json!({ "stopReason": "cancelled" })));
                    }
                    let err_msg = err_obj
                        .get("message")
                        .and_then(Value::as_str)
                        .unwrap_or("ACP returned error");
                    return Err(RlaError::new(
                        ErrorCode::ExternalConnectorOffline,
                        format!("ACP 返回错误 ({method})：{err_msg}"),
                        "检查 ACP 账号登录态或命令行参数。",
                    ));
                }
                return Ok(CallOutcome::Completed(
                    msg.get("result").cloned().unwrap_or(Value::Null),
                ));
            }

            if let Some(inc_method) = msg.get("method").and_then(Value::as_str) {
                if inc_method == "session/update" {
                    if let Some(p) = msg.get("params") {
                        on_update(p);
                    }
                } else if let Some(req_id) = msg.get("id").cloned() {
                    // Safely decline incoming permission/side-effect requests
                    let reply = if inc_method == "session/request_permission" {
                        json!({
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": { "outcome": { "outcome": "cancelled" } }
                        })
                    } else {
                        json!({
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": { "code": -32601, "message": "Method not supported by RLA host" }
                        })
                    };
                    let _ = self.send_json(&reply);
                }
            }
        }
    }

    fn format_stderr_hint(&self) -> String {
        let ex = self.collect_stderr();
        if ex.is_empty() {
            String::new()
        } else {
            format!(" | stderr: {ex}")
        }
    }
}

impl Drop for AcpSession {
    fn drop(&mut self) {
        if let Ok(mut g) = self.stdin.lock() {
            g.take();
        }
        for _ in 0..4 {
            if let Ok(Some(_)) = self.child.try_wait() {
                return;
            }
            thread::sleep(Duration::from_millis(25));
        }
        crate::proc_util::terminate_process_tree(self.child.id());
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

struct ActiveTurnCancelHandle {
    stdin: Arc<Mutex<Option<ChildStdin>>>,
    session_id: String,
    cancel_requested: Arc<AtomicBool>,
}

struct ManagedAcpSession {
    command: String,
    resolved_path: String,
    workspace_dir: PathBuf,
    session_id: String,
    agent_name: String,
    agent_version: String,
    protocol_version: Option<u32>,
    supports_close: bool,
    models: Vec<AcpModelDto>,
    current_model_id: Option<String>,
    config_options: Vec<AcpConfigOptionDto>,
    turn_count: u32,
    last_paper_digest: String,
    last_used: Instant,
    session: AcpSession,
}

impl ManagedAcpSession {
    fn to_status(&self) -> AcpSessionStatusDto {
        AcpSessionStatusDto {
            active: true,
            command: self.command.clone(),
            resolved_path: Some(self.resolved_path.clone()),
            workspace_dir: Some(self.workspace_dir.display().to_string()),
            session_id: Some(self.session_id.clone()),
            agent_name: self.agent_name.clone(),
            agent_version: self.agent_version.clone(),
            protocol_version: self.protocol_version,
            turn_count: self.turn_count,
            supports_close: self.supports_close,
            models: self.models.clone(),
            current_model_id: self.current_model_id.clone(),
            config_options: self.config_options.clone(),
        }
    }

    fn close_gracefully(mut self) {
        if self.supports_close && self.session.is_alive() {
            let _ = self.session.call_method(
                "session/close",
                json!({ "sessionId": self.session_id }),
                Duration::from_millis(1200),
                &mut |_| {},
            );
        }
        drop(self);
    }
}

pub struct AcpSessionManager {
    slot: Mutex<Option<ManagedAcpSession>>,
    cancel_slot: Mutex<Option<ActiveTurnCancelHandle>>,
}

impl Default for AcpSessionManager {
    fn default() -> Self {
        Self::new()
    }
}

struct CancelSlotGuard<'a> {
    cancel_slot: &'a Mutex<Option<ActiveTurnCancelHandle>>,
}

impl Drop for CancelSlotGuard<'_> {
    fn drop(&mut self) {
        if let Ok(mut g) = self.cancel_slot.lock() {
            *g = None;
        }
    }
}

impl AcpSessionManager {
    pub fn new() -> Self {
        Self {
            slot: Mutex::new(None),
            cancel_slot: Mutex::new(None),
        }
    }

    pub fn status(&self) -> AcpSessionStatusDto {
        let Ok(mut guard) = self.slot.lock() else {
            return AcpSessionStatusDto::inactive();
        };
        if let Some(m) = guard.as_mut() {
            if m.session.is_alive() && m.last_used.elapsed() < SESSION_IDLE_TTL {
                return m.to_status();
            }
            if let Some(dead) = guard.take() {
                dead.close_gracefully();
            }
        }
        AcpSessionStatusDto::inactive()
    }

    pub fn reset_session(&self) {
        let _ = self.cancel_active_turn();
        if let Ok(mut guard) = self.slot.lock() {
            if let Some(old) = guard.take() {
                old.close_gracefully();
                SessionDiagnostics::global().record(
                    "acp",
                    "info",
                    "已关闭并清理常驻 ACP 会话",
                    None,
                );
            }
        }
    }

    pub fn has_active_turn(&self) -> bool {
        self.cancel_slot
            .lock()
            .map(|g| g.is_some())
            .unwrap_or(false)
    }

    pub fn cancel_active_turn(&self) -> bool {
        let handle = {
            let Ok(guard) = self.cancel_slot.lock() else {
                return false;
            };
            let Some(h) = guard.as_ref() else {
                return false;
            };
            (h.stdin.clone(), h.session_id.clone(), h.cancel_requested.clone())
        };

        handle.2.store(true, Ordering::Relaxed);
        let cancel_notif = json!({
            "jsonrpc": "2.0",
            "method": "session/cancel",
            "params": { "sessionId": handle.1 }
        });
        let sent = AcpSession::write_json_to_stdin(&handle.0, &cancel_notif).is_ok();
        SessionDiagnostics::global().record(
            "acp",
            if sent { "info" } else { "warn" },
            "已发送 ACP session/cancel 中断请求",
            Some(&handle.1),
        );
        sent
    }

    fn ensure_session_locked(
        &self,
        slot_guard: &mut Option<ManagedAcpSession>,
        command_str: &str,
        workspace_dir: &Path,
        app_config_dir: Option<&Path>,
        force_new: bool,
    ) -> Result<(bool, String), RlaError> {
        let normalized_cmd = command_str.trim();
        if !force_new {
            if let Some(existing) = slot_guard.as_mut() {
                let same_target = existing.command == normalized_cmd
                    && existing.workspace_dir == workspace_dir;
                if same_target
                    && existing.last_used.elapsed() < SESSION_IDLE_TTL
                    && existing.session.is_alive()
                {
                    existing.last_used = Instant::now();
                    return Ok((true, String::new()));
                }
            }
        }

        if let Some(old) = slot_guard.take() {
            old.close_gracefully();
        }

        let (mut session, resolved_path, is_npx_launch) =
            AcpSession::spawn(normalized_cmd, workspace_dir, app_config_dir)?;
        let init_timeout = if is_npx_launch {
            Duration::from_secs(45)
        } else {
            Duration::from_secs(20)
        };
        let init_val = session.call_method(
            "initialize",
            json!({
                "protocolVersion": 1,
                "clientCapabilities": {},
                "clientInfo": { "name": "rla-desktop", "version": "0.1.0-alpha.2" }
            }),
            init_timeout,
            &mut |_| {},
        )?;

        let protocol_version = init_val
            .get("protocolVersion")
            .and_then(Value::as_u64)
            .and_then(|n| u32::try_from(n).ok());
        let agent_name = init_val
            .get("agentInfo")
            .and_then(|a| a.get("name"))
            .and_then(Value::as_str)
            .unwrap_or("ACP Agent")
            .to_string();
        let agent_version = init_val
            .get("agentInfo")
            .and_then(|a| a.get("version"))
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        let supports_close = init_val
            .get("agentCapabilities")
            .and_then(|c| c.get("sessionCapabilities"))
            .and_then(|s| s.get("close"))
            .is_some();

        let sess_val = session.call_method(
            "session/new",
            json!({
                "cwd": workspace_dir.display().to_string(),
                "mcpServers": []
            }),
            Duration::from_secs(20),
            &mut |_| {},
        )?;

        let session_id = sess_val
            .get("sessionId")
            .and_then(Value::as_str)
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::ExternalConnectorOffline,
                    "ACP session/new 响应缺少 sessionId",
                    "检查 ACP Agent 版本兼容性。",
                )
            })?
            .to_string();

        let (models, current_model_id, _, config_options) =
            extract_session_capabilities(&sess_val);
        let stderr_excerpt = session.collect_stderr();

        *slot_guard = Some(ManagedAcpSession {
            command: normalized_cmd.to_string(),
            resolved_path,
            workspace_dir: workspace_dir.to_path_buf(),
            session_id,
            agent_name,
            agent_version,
            protocol_version,
            supports_close,
            models,
            current_model_id,
            config_options,
            turn_count: 0,
            last_paper_digest: String::new(),
            last_used: Instant::now(),
            session,
        });

        Ok((false, stderr_excerpt))
    }

    pub fn probe_or_reuse(
        &self,
        command_str: &str,
        workspace_dir: &Path,
        app_config_dir: Option<&Path>,
        force_new: bool,
    ) -> AcpProbeResultDto {
        let diag = SessionDiagnostics::global();
        let Ok(mut slot_guard) = self.slot.lock() else {
            return AcpProbeResultDto {
                available: false,
                command: command_str.to_string(),
                resolved_path: None,
                agent_name: String::new(),
                agent_version: String::new(),
                protocol_version: None,
                models: Vec::new(),
                current_model_id: None,
                session_id: None,
                reused_session: false,
                turn_count: 0,
                supports_close: false,
                config_options: Vec::new(),
                message: "ACP 会话管理器锁不可用".to_string(),
                stderr_excerpt: String::new(),
            };
        };

        match self.ensure_session_locked(
            &mut slot_guard,
            command_str,
            workspace_dir,
            app_config_dir,
            force_new,
        ) {
            Ok((reused, stderr_excerpt)) => {
                let Some(m) = slot_guard.as_ref() else {
                    unreachable!("ensure_session_locked succeeded");
                };
                let msg = if m.models.is_empty() {
                    format!(
                        "ACP 握手成功（{}{}），当前会话未额外声明模型列表",
                        m.agent_name,
                        if reused { " · 复用常驻会话" } else { "" }
                    )
                } else {
                    format!(
                        "ACP {}（{}，提供 {} 个模型{}）",
                        if reused { "常驻会话就绪" } else { "会话已连通" },
                        m.agent_name,
                        m.models.len(),
                        if m.turn_count > 0 {
                            format!(" · 第 {} 轮", m.turn_count)
                        } else {
                            String::new()
                        }
                    )
                };
                diag.record("acp", "info", &msg, Some(&stderr_excerpt));
                AcpProbeResultDto {
                    available: true,
                    command: m.command.clone(),
                    resolved_path: Some(m.resolved_path.clone()),
                    agent_name: m.agent_name.clone(),
                    agent_version: m.agent_version.clone(),
                    protocol_version: m.protocol_version,
                    models: m.models.clone(),
                    current_model_id: m.current_model_id.clone(),
                    session_id: Some(m.session_id.clone()),
                    reused_session: reused,
                    turn_count: m.turn_count,
                    supports_close: m.supports_close,
                    config_options: m.config_options.clone(),
                    message: msg,
                    stderr_excerpt,
                }
            }
            Err(err) => {
                diag.record("acp", "error", &err.message, Some(command_str));
                AcpProbeResultDto {
                    available: false,
                    command: command_str.to_string(),
                    resolved_path: None,
                    agent_name: String::new(),
                    agent_version: String::new(),
                    protocol_version: None,
                    models: Vec::new(),
                    current_model_id: None,
                    session_id: None,
                    reused_session: false,
                    turn_count: 0,
                    supports_close: false,
                    config_options: Vec::new(),
                    message: err.message,
                    stderr_excerpt: String::new(),
                }
            }
        }
    }

    pub fn set_config_option(
        &self,
        config_id: &str,
        value: &str,
    ) -> Result<AcpSessionStatusDto, RlaError> {
        let diag = SessionDiagnostics::global();
        let Ok(mut slot_guard) = self.slot.lock() else {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "ACP 会话管理器锁异常",
                "请重试或重置会话。",
            ));
        };
        let Some(m) = slot_guard.as_mut() else {
            return Err(RlaError::new(
                ErrorCode::NotFound,
                "当前尚未建立活跃 ACP 常驻会话",
                "请先发起对话或测试 ACP 握手。",
            ));
        };
        if !m.session.is_alive() {
            slot_guard.take();
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "ACP 子进程已退出",
                "请重新连接 ACP 会话。",
            ));
        }

        let trimmed_cfg = config_id.trim();
        let trimmed_val = value.trim();
        if let Some(opt) = m.config_options.iter().find(|o| o.id == trimmed_cfg).cloned() {
            let Some(valid_val) = resolve_config_option_value(&opt, trimmed_val) else {
                let msg = format!(
                    "ACP 会话选项 '{trimmed_cfg}' 不支持值 '{trimmed_val}'，已跳过以避免 Invalid params"
                );
                diag.record("acp", "warn", &msg, None);
                return Err(RlaError::new(
                    ErrorCode::InvalidInput,
                    msg,
                    "请先同步 ACP 会话提供的合法选项列表。",
                ));
            };
            if opt.current_value.as_deref() == Some(valid_val.as_str()) {
                m.last_used = Instant::now();
                return Ok(m.to_status());
            }
            let res = m.session.call_method(
                "session/set_config_option",
                json!({
                    "sessionId": m.session_id,
                    "configId": trimmed_cfg,
                    "value": valid_val,
                }),
                Duration::from_secs(8),
                &mut |_| {},
            )?;
            apply_config_option_update(
                &mut m.config_options,
                &mut m.current_model_id,
                trimmed_cfg,
                &valid_val,
                &res,
            );
            m.last_used = Instant::now();
            return Ok(m.to_status());
        }

        if trimmed_cfg == "model" && m.models.iter().any(|item| item.id == trimmed_val) {
            if m.current_model_id.as_deref() == Some(trimmed_val) {
                m.last_used = Instant::now();
                return Ok(m.to_status());
            }
            m.session.call_method(
                "session/set_model",
                json!({ "sessionId": m.session_id, "modelId": trimmed_val }),
                Duration::from_secs(8),
                &mut |_| {},
            )?;
            m.current_model_id = Some(trimmed_val.to_string());
            m.last_used = Instant::now();
            return Ok(m.to_status());
        }

        let msg = format!(
            "当前 ACP 会话未声明配置项 '{trimmed_cfg}'（或模型 '{trimmed_val}' 不在可选列表中）"
        );
        diag.record("acp", "warn", &msg, None);
        Err(RlaError::new(
            ErrorCode::InvalidInput,
            msg,
            "请先刷新 ACP 模型与配置选项列表。",
        ))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn send_raw_prompt(
        &self,
        command_str: &str,
        workspace_dir: &Path,
        app_config_dir: Option<&Path>,
        model_id: &str,
        thinking_effort: u32,
        approval_mode: &str,
        prompt_text: &str,
        timeout: Duration,
        turn_id: &str,
        on_stream: &mut dyn FnMut(AcpStreamEventDto),
    ) -> Result<AcpRawPromptResult, RlaError> {
        let diag = SessionDiagnostics::global();
        let Ok(mut slot_guard) = self.slot.lock() else {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "ACP 会话管理器锁异常",
                "请重试对话。",
            ));
        };

        on_stream(AcpStreamEventDto {
            turn_id: turn_id.to_string(),
            session_id: String::new(),
            kind: "status".to_string(),
            text: "正在连接 ACP 会话…".to_string(),
            stop_reason: None,
        });

        let (reused, _) = match self.ensure_session_locked(
            &mut slot_guard,
            command_str,
            workspace_dir,
            app_config_dir,
            false,
        ) {
            Ok(v) => v,
            Err(e) => {
                on_stream(AcpStreamEventDto {
                    turn_id: turn_id.to_string(),
                    session_id: String::new(),
                    kind: "error".to_string(),
                    text: e.message.clone(),
                    stop_reason: None,
                });
                return Err(e);
            }
        };

        let Some(m) = slot_guard.as_mut() else {
            unreachable!("ensure_session_locked succeeded");
        };

        on_stream(AcpStreamEventDto {
            turn_id: turn_id.to_string(),
            session_id: m.session_id.clone(),
            kind: "status".to_string(),
            text: if reused {
                format!("已复用 {} 常驻会话（第 {} 轮）", m.agent_name, m.turn_count + 1)
            } else {
                format!("已完成 {} ACP 握手（新建常驻会话）", m.agent_name)
            },
            stop_reason: None,
        });

        let trimmed_model = model_id.trim();
        apply_negotiated_session_options(
            &mut m.session,
            &m.session_id,
            &m.models,
            &mut m.config_options,
            &mut m.current_model_id,
            trimmed_model,
            thinking_effort,
            approval_mode,
        );

        let cancel_flag = Arc::new(AtomicBool::new(false));
        if let Ok(mut cg) = self.cancel_slot.lock() {
            *cg = Some(ActiveTurnCancelHandle {
                stdin: m.session.stdin.clone(),
                session_id: m.session_id.clone(),
                cancel_requested: cancel_flag.clone(),
            });
        }
        let _cancel_guard = CancelSlotGuard {
            cancel_slot: &self.cancel_slot,
        };

        let mut answer_chunks = String::new();
        let mut thought_chunks = String::new();
        let turn_id_owned = turn_id.to_string();
        let session_id_owned = m.session_id.clone();

        let prompt_call = m.session.call_method_with_cancel(
            "session/prompt",
            json!({
                "sessionId": m.session_id,
                "prompt": [{ "type": "text", "text": prompt_text }]
            }),
            timeout,
            Some(&cancel_flag),
            &mut |params| {
                let upd = params.get("update").unwrap_or(params);
                let kind = upd
                    .get("sessionUpdate")
                    .and_then(Value::as_str)
                    .unwrap_or("");
                match kind {
                    "agent_message_chunk" => {
                        for txt in extract_update_text_fragments(upd) {
                            answer_chunks.push_str(&txt);
                            on_stream(AcpStreamEventDto {
                                turn_id: turn_id_owned.clone(),
                                session_id: session_id_owned.clone(),
                                kind: "text_delta".to_string(),
                                text: txt,
                                stop_reason: None,
                            });
                        }
                    }
                    "agent_thought_chunk" => {
                        for txt in extract_update_text_fragments(upd) {
                            thought_chunks.push_str(&txt);
                            on_stream(AcpStreamEventDto {
                                turn_id: turn_id_owned.clone(),
                                session_id: session_id_owned.clone(),
                                kind: "thought_delta".to_string(),
                                text: txt,
                                stop_reason: None,
                            });
                        }
                    }
                    "tool_call" | "tool_call_update" => {
                        let label = upd
                            .get("title")
                            .or_else(|| upd.get("toolName"))
                            .and_then(Value::as_str)
                            .unwrap_or("工具调用");
                        let st = upd
                            .get("status")
                            .and_then(Value::as_str)
                            .unwrap_or("");
                        let summary = if st.is_empty() {
                            label.to_string()
                        } else {
                            format!("{label} ({st})")
                        };
                        on_stream(AcpStreamEventDto {
                            turn_id: turn_id_owned.clone(),
                            session_id: session_id_owned.clone(),
                            kind: "tool_call".to_string(),
                            text: summary,
                            stop_reason: None,
                        });
                    }
                    "config_option_update" => {
                        on_stream(AcpStreamEventDto {
                            turn_id: turn_id_owned.clone(),
                            session_id: session_id_owned.clone(),
                            kind: "config_update".to_string(),
                            text: "配置已更新".to_string(),
                            stop_reason: None,
                        });
                    }
                    _ => {}
                }
            },
        );

        drop(_cancel_guard);

        match prompt_call {
            Ok(CallOutcome::Completed(prompt_res)) => {
                let stop_reason = prompt_res
                    .get("stopReason")
                    .and_then(Value::as_str)
                    .map(ToString::to_string);
                let was_cancelled = stop_reason.as_deref() == Some("cancelled")
                    || cancel_flag.load(Ordering::Relaxed);
                m.turn_count += 1;
                m.last_used = Instant::now();
                let effective_model = m
                    .current_model_id
                    .clone()
                    .unwrap_or_else(|| {
                        if trimmed_model.is_empty() {
                            "default".to_string()
                        } else {
                            trimmed_model.to_string()
                        }
                    });
                let status = m.to_status();

                diag.record(
                    "acp",
                    "info",
                    format!(
                        "ACP 结构化请求{}（{} · 第 {} 轮）",
                        if was_cancelled { "已中断" } else { "完成" },
                        m.agent_name,
                        m.turn_count
                    ),
                    Some(&m.session.collect_stderr()),
                );

                on_stream(AcpStreamEventDto {
                    turn_id: turn_id.to_string(),
                    session_id: m.session_id.clone(),
                    kind: if was_cancelled {
                        "cancelled".to_string()
                    } else {
                        "done".to_string()
                    },
                    text: String::new(),
                    stop_reason,
                });

                Ok(AcpRawPromptResult {
                    raw_text: answer_chunks.trim().to_string(),
                    thought_summary: thought_chunks.trim().chars().take(1200).collect(),
                    agent_name: m.agent_name.clone(),
                    model_id: effective_model,
                    cancelled: was_cancelled,
                    session_id: m.session_id.clone(),
                    turn_count: m.turn_count,
                    config_options: m.config_options.clone(),
                    status,
                })
            }
            Ok(CallOutcome::CancelledByStop) => {
                let agent_name = m.agent_name.clone();
                let sess_id = m.session_id.clone();
                let turn_no = m.turn_count + 1;
                let config_snapshot = m.config_options.clone();
                if let Some(tainted) = slot_guard.take() {
                    tainted.close_gracefully();
                }
                on_stream(AcpStreamEventDto {
                    turn_id: turn_id.to_string(),
                    session_id: sess_id.clone(),
                    kind: "cancelled".to_string(),
                    text: String::new(),
                    stop_reason: Some("cancelled".to_string()),
                });
                Ok(AcpRawPromptResult {
                    raw_text: answer_chunks.trim().to_string(),
                    thought_summary: thought_chunks.trim().chars().take(1200).collect(),
                    agent_name,
                    model_id: if trimmed_model.is_empty() {
                        "default".to_string()
                    } else {
                        trimmed_model.to_string()
                    },
                    cancelled: true,
                    session_id: sess_id,
                    turn_count: turn_no,
                    config_options: config_snapshot,
                    status: AcpSessionStatusDto::inactive(),
                })
            }
            Err(err) => {
                if let Some(dead) = slot_guard.take() {
                    dead.close_gracefully();
                }
                on_stream(AcpStreamEventDto {
                    turn_id: turn_id.to_string(),
                    session_id: session_id_owned,
                    kind: "error".to_string(),
                    text: err.message.clone(),
                    stop_reason: None,
                });
                Err(err)
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    pub fn send_grounded_prompt(
        &self,
        command_str: &str,
        workspace_dir: &Path,
        app_config_dir: Option<&Path>,
        model_id: &str,
        thinking_effort: u32,
        approval_mode: &str,
        question: &str,
        safe_papers: &[Paper],
        turn_id: &str,
        on_stream: &mut dyn FnMut(AcpStreamEventDto),
    ) -> Result<AcpAnswerDto, RlaError> {
        self.send_grounded_prompt_with_instructions(
            command_str,
            workspace_dir,
            app_config_dir,
            model_id,
            thinking_effort,
            approval_mode,
            question,
            safe_papers,
            None,
            None,
            turn_id,
            on_stream,
        )
    }

    #[allow(clippy::too_many_arguments)]
    pub fn send_grounded_prompt_with_instructions(
        &self,
        command_str: &str,
        workspace_dir: &Path,
        app_config_dir: Option<&Path>,
        model_id: &str,
        thinking_effort: u32,
        approval_mode: &str,
        question: &str,
        safe_papers: &[Paper],
        paper_full_text: Option<&str>,
        extra_instructions: Option<&str>,
        turn_id: &str,
        on_stream: &mut dyn FnMut(AcpStreamEventDto),
    ) -> Result<AcpAnswerDto, RlaError> {
        let diag = SessionDiagnostics::global();
        let Ok(mut slot_guard) = self.slot.lock() else {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "ACP 会话管理器锁异常",
                "请重试对话。",
            ));
        };

        on_stream(AcpStreamEventDto {
            turn_id: turn_id.to_string(),
            session_id: String::new(),
            kind: "status".to_string(),
            text: "正在连接 ACP 会话…".to_string(),
            stop_reason: None,
        });

        let (reused, _) = match self.ensure_session_locked(
            &mut slot_guard,
            command_str,
            workspace_dir,
            app_config_dir,
            false,
        ) {
            Ok(v) => v,
            Err(e) => {
                on_stream(AcpStreamEventDto {
                    turn_id: turn_id.to_string(),
                    session_id: String::new(),
                    kind: "error".to_string(),
                    text: e.message.clone(),
                    stop_reason: None,
                });
                return Err(e);
            }
        };

        let Some(m) = slot_guard.as_mut() else {
            unreachable!("ensure_session_locked succeeded");
        };

        on_stream(AcpStreamEventDto {
            turn_id: turn_id.to_string(),
            session_id: m.session_id.clone(),
            kind: "status".to_string(),
            text: if reused {
                format!("已复用 {} 常驻会话（第 {} 轮）", m.agent_name, m.turn_count + 1)
            } else {
                format!("已完成 {} ACP 握手（新建常驻会话）", m.agent_name)
            },
            stop_reason: None,
        });

        // 1-3. Safely apply negotiated model, thinking_effort, and approval_mode
        let trimmed_model = model_id.trim();
        apply_negotiated_session_options(
            &mut m.session,
            &m.session_id,
            &m.models,
            &mut m.config_options,
            &mut m.current_model_id,
            trimmed_model,
            thinking_effort,
            approval_mode,
        );

        // 4. Build full or follow-up prompt (always excluding handwritten_note and raw PDF paths)
        let bounded_full_text: Option<String> = if safe_papers.len() == 1 {
            paper_full_text
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .map(|s| s.chars().take(32_000).collect())
        } else {
            None
        };
        let paper_digest =
            compute_safe_papers_digest(safe_papers, bounded_full_text.as_deref());
        let send_full_context = m.turn_count == 0 || m.last_paper_digest != paper_digest;
        let (mut prompt_text, default_cited) = if send_full_context {
            build_safe_grounded_prompt(
                question,
                safe_papers,
                bounded_full_text.as_deref(),
                thinking_effort,
                approval_mode,
            )
        } else {
            build_followup_grounded_prompt(
                question,
                safe_papers,
                bounded_full_text.is_some(),
                thinking_effort,
                approval_mode,
            )
        };
        if let Some(extra) = extra_instructions.map(str::trim).filter(|s| !s.is_empty()) {
            prompt_text.push_str("\n\n");
            prompt_text.push_str(extra);
        }

        let cancel_flag = Arc::new(AtomicBool::new(false));
        if let Ok(mut cg) = self.cancel_slot.lock() {
            *cg = Some(ActiveTurnCancelHandle {
                stdin: m.session.stdin.clone(),
                session_id: m.session_id.clone(),
                cancel_requested: cancel_flag.clone(),
            });
        }
        let _cancel_guard = CancelSlotGuard {
            cancel_slot: &self.cancel_slot,
        };

        let mut answer_chunks = String::new();
        let mut thought_chunks = String::new();
        let turn_id_owned = turn_id.to_string();
        let session_id_owned = m.session_id.clone();

        let prompt_call = m.session.call_method_with_cancel(
            "session/prompt",
            json!({
                "sessionId": m.session_id,
                "prompt": [{ "type": "text", "text": prompt_text }]
            }),
            Duration::from_secs(120),
            Some(&cancel_flag),
            &mut |params| {
                let upd = params.get("update").unwrap_or(params);
                let kind = upd
                    .get("sessionUpdate")
                    .and_then(Value::as_str)
                    .unwrap_or("");
                match kind {
                    "agent_message_chunk" => {
                        for txt in extract_update_text_fragments(upd) {
                            answer_chunks.push_str(&txt);
                            on_stream(AcpStreamEventDto {
                                turn_id: turn_id_owned.clone(),
                                session_id: session_id_owned.clone(),
                                kind: "text_delta".to_string(),
                                text: txt,
                                stop_reason: None,
                            });
                        }
                    }
                    "agent_thought_chunk" => {
                        for txt in extract_update_text_fragments(upd) {
                            thought_chunks.push_str(&txt);
                            on_stream(AcpStreamEventDto {
                                turn_id: turn_id_owned.clone(),
                                session_id: session_id_owned.clone(),
                                kind: "thought_delta".to_string(),
                                text: txt,
                                stop_reason: None,
                            });
                        }
                    }
                    "tool_call" | "tool_call_update" => {
                        let label = upd
                            .get("title")
                            .or_else(|| upd.get("toolName"))
                            .and_then(Value::as_str)
                            .unwrap_or("工具调用");
                        let st = upd
                            .get("status")
                            .and_then(Value::as_str)
                            .unwrap_or("");
                        let summary = if st.is_empty() {
                            label.to_string()
                        } else {
                            format!("{label} ({st})")
                        };
                        on_stream(AcpStreamEventDto {
                            turn_id: turn_id_owned.clone(),
                            session_id: session_id_owned.clone(),
                            kind: "tool_call".to_string(),
                            text: summary,
                            stop_reason: None,
                        });
                    }
                    "config_option_update" => {
                        on_stream(AcpStreamEventDto {
                            turn_id: turn_id_owned.clone(),
                            session_id: session_id_owned.clone(),
                            kind: "config_update".to_string(),
                            text: "配置已更新".to_string(),
                            stop_reason: None,
                        });
                    }
                    _ => {}
                }
            },
        );

        drop(_cancel_guard);

        match prompt_call {
            Ok(CallOutcome::Completed(prompt_res)) => {
                let stop_reason = prompt_res
                    .get("stopReason")
                    .and_then(Value::as_str)
                    .map(ToString::to_string);
                let was_cancelled = stop_reason.as_deref() == Some("cancelled")
                    || cancel_flag.load(Ordering::Relaxed);
                if answer_chunks.trim().is_empty() {
                    if let Some(sr) = stop_reason.as_deref() {
                        answer_chunks = if sr == "cancelled" {
                            "已停止本次 ACP 生成。".to_string()
                        } else {
                            format!("ACP 会话已完成（stopReason={sr}，未返回文本内容）。")
                        };
                    }
                }
                m.turn_count += 1;
                m.last_paper_digest = paper_digest;
                m.last_used = Instant::now();

                let cited_papers: Vec<String> = safe_papers
                    .iter()
                    .filter(|p| answer_chunks.contains(&p.id.0))
                    .map(|p| p.id.0.clone())
                    .collect();

                diag.record(
                    "acp",
                    "info",
                    format!(
                        "ACP 问答{}（{} · 第 {} 轮 / 引用 {} 篇）",
                        if was_cancelled { "已中断" } else { "完成" },
                        m.agent_name,
                        m.turn_count,
                        cited_papers.len()
                    ),
                    Some(&m.session.collect_stderr()),
                );

                on_stream(AcpStreamEventDto {
                    turn_id: turn_id.to_string(),
                    session_id: m.session_id.clone(),
                    kind: if was_cancelled {
                        "cancelled".to_string()
                    } else {
                        "done".to_string()
                    },
                    text: String::new(),
                    stop_reason,
                });

                Ok(AcpAnswerDto {
                    answer: answer_chunks.trim().to_string(),
                    thought_summary: thought_chunks.trim().chars().take(1200).collect(),
                    agent_name: m.agent_name.clone(),
                    model_id: if trimmed_model.is_empty() {
                        m.current_model_id
                            .clone()
                            .unwrap_or_else(|| "default".to_string())
                    } else {
                        trimmed_model.to_string()
                    },
                    cited_papers: if cited_papers.is_empty() {
                        default_cited.into_iter().take(3).collect()
                    } else {
                        cited_papers
                    },
                    cancelled: was_cancelled,
                    session_id: m.session_id.clone(),
                    turn_count: m.turn_count,
                    config_options: m.config_options.clone(),
                })
            }
            Ok(CallOutcome::CancelledByStop) => {
                // Subprocess did not acknowledge cancel in time; drop tainted stream and clean up
                let agent_name = m.agent_name.clone();
                let sess_id = m.session_id.clone();
                let turn_no = m.turn_count + 1;
                let config_snapshot = m.config_options.clone();
                if let Some(tainted) = slot_guard.take() {
                    tainted.close_gracefully();
                }
                if answer_chunks.trim().is_empty() {
                    answer_chunks = "已强制停止本次 ACP 生成，并在下次提问时重连干净会话。".to_string();
                }
                on_stream(AcpStreamEventDto {
                    turn_id: turn_id.to_string(),
                    session_id: sess_id.clone(),
                    kind: "cancelled".to_string(),
                    text: String::new(),
                    stop_reason: Some("cancelled".to_string()),
                });
                Ok(AcpAnswerDto {
                    answer: answer_chunks.trim().to_string(),
                    thought_summary: thought_chunks.trim().chars().take(1200).collect(),
                    agent_name,
                    model_id: if trimmed_model.is_empty() {
                        "default".to_string()
                    } else {
                        trimmed_model.to_string()
                    },
                    cited_papers: Vec::new(),
                    cancelled: true,
                    session_id: sess_id,
                    turn_count: turn_no,
                    config_options: config_snapshot,
                })
            }
            Err(err) => {
                if let Some(dead) = slot_guard.take() {
                    dead.close_gracefully();
                }
                on_stream(AcpStreamEventDto {
                    turn_id: turn_id.to_string(),
                    session_id: session_id_owned,
                    kind: "error".to_string(),
                    text: err.message.clone(),
                    stop_reason: None,
                });
                Err(err)
            }
        }
    }
}

fn extract_update_text_fragments(upd: &Value) -> Vec<String> {
    let mut out = Vec::new();
    let Some(content) = upd.get("content") else {
        return out;
    };
    if let Some(t) = content.get("text").and_then(Value::as_str) {
        if !t.is_empty() {
            out.push(t.to_string());
        }
        return out;
    }
    if let Some(arr) = content.as_array() {
        for item in arr {
            if let Some(t) = item.get("text").and_then(Value::as_str) {
                if !t.is_empty() {
                    out.push(t.to_string());
                }
            }
        }
    }
    out
}

fn push_config_value_entries(
    arr: &[Value],
    group_prefix: &str,
    out: &mut Vec<AcpConfigValueOptionDto>,
) {
    for entry in arr {
        if let Some(nested) = entry.get("options").and_then(Value::as_array) {
            let group_label = entry
                .get("name")
                .or_else(|| entry.get("group"))
                .and_then(Value::as_str)
                .unwrap_or("")
                .trim();
            push_config_value_entries(nested, group_label, out);
            continue;
        }
        if let Some(val) = entry.get("value").and_then(Value::as_str) {
            let id = val.trim();
            if id.is_empty() {
                continue;
            }
            let raw_name = entry
                .get("name")
                .and_then(Value::as_str)
                .unwrap_or(id)
                .trim();
            let display_name = if group_prefix.is_empty() || raw_name == group_prefix {
                raw_name.to_string()
            } else {
                format!("{group_prefix} · {raw_name}")
            };
            let desc = entry
                .get("description")
                .and_then(Value::as_str)
                .unwrap_or("")
                .trim()
                .to_string();
            out.push(AcpConfigValueOptionDto {
                value: id.to_string(),
                name: display_name,
                description: desc,
            });
        }
    }
}

pub fn extract_config_options_from_session_result(result: &Value) -> Vec<AcpConfigOptionDto> {
    let mut parsed = Vec::new();
    let Some(cfg_opts) = result.get("configOptions").and_then(Value::as_array) else {
        return parsed;
    };
    for opt in cfg_opts {
        let Some(id) = opt
            .get("id")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
        else {
            continue;
        };
        let name = opt
            .get("name")
            .and_then(Value::as_str)
            .unwrap_or(id)
            .trim()
            .to_string();
        let category = opt
            .get("category")
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_string();
        let current_value = opt
            .get("currentValue")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(ToString::to_string);
        let mut options = Vec::new();
        if let Some(arr) = opt.get("options").and_then(Value::as_array) {
            push_config_value_entries(arr, "", &mut options);
        }
        parsed.push(AcpConfigOptionDto {
            id: id.to_string(),
            name,
            category,
            current_value,
            options,
        });
    }
    parsed
}

fn apply_config_option_update(
    opts: &mut Vec<AcpConfigOptionDto>,
    current_model_id: &mut Option<String>,
    config_id: &str,
    applied_value: &str,
    response: &Value,
) {
    let fresh = extract_config_options_from_session_result(response);
    if !fresh.is_empty() {
        *opts = fresh;
    } else if let Some(entry) = opts.iter_mut().find(|o| o.id == config_id) {
        entry.current_value = Some(applied_value.to_string());
    }
    if opts
        .iter()
        .any(|o| o.id == config_id && (o.category == "model" || o.id == "model"))
    {
        *current_model_id = Some(applied_value.to_string());
    }
}

fn strip_effort_bracket_suffix(model_id: &str) -> &str {
    let trimmed = model_id.trim();
    if trimmed.ends_with(']') {
        if let Some(idx) = trimmed.rfind('[') {
            let base = trimmed[..idx].trim();
            if !base.is_empty() {
                return base;
            }
        }
    }
    trimmed
}

fn resolve_config_option_value(opt: &AcpConfigOptionDto, requested: &str) -> Option<String> {
    let trimmed = requested.trim();
    if trimmed.is_empty() {
        return None;
    }
    if opt.options.is_empty() {
        return Some(trimmed.to_string());
    }
    if let Some(hit) = opt.options.iter().find(|v| v.value == trimmed) {
        return Some(hit.value.clone());
    }
    if let Some(hit) = opt
        .options
        .iter()
        .find(|v| v.value.eq_ignore_ascii_case(trimmed))
    {
        return Some(hit.value.clone());
    }
    if opt.category == "model" || opt.id == "model" {
        let base = strip_effort_bracket_suffix(trimmed);
        if base != trimmed {
            if let Some(hit) = opt
                .options
                .iter()
                .find(|v| v.value == base || v.value.eq_ignore_ascii_case(base))
            {
                return Some(hit.value.clone());
            }
        }
    }
    None
}

fn apply_session_model_selection(
    session: &mut AcpSession,
    session_id: &str,
    models: &[AcpModelDto],
    config_options: &mut Vec<AcpConfigOptionDto>,
    current_model_id: &mut Option<String>,
    requested_model: &str,
) {
    let trimmed_model = requested_model.trim();
    if trimmed_model.is_empty() {
        return;
    }
    if let Some(model_opt) = config_options
        .iter()
        .find(|o| o.category == "model" || o.id == "model")
        .cloned()
    {
        if let Some(valid_val) = resolve_config_option_value(&model_opt, trimmed_model) {
            if model_opt.current_value.as_deref() != Some(valid_val.as_str()) {
                match session.call_method(
                    "session/set_config_option",
                    json!({
                        "sessionId": session_id,
                        "configId": model_opt.id,
                        "value": valid_val,
                    }),
                    Duration::from_secs(8),
                    &mut |_| {},
                ) {
                    Ok(res) => apply_config_option_update(
                        config_options,
                        current_model_id,
                        &model_opt.id,
                        &valid_val,
                        &res,
                    ),
                    Err(err) => SessionDiagnostics::global().record(
                        "acp",
                        "warn",
                        format!(
                            "ACP 设置模型选项 '{}' = '{}' 失败：{}",
                            model_opt.id, valid_val, err.message
                        ),
                        None,
                    ),
                }
            }
            return;
        }
        if !model_opt.options.is_empty() {
            // Do not send unsupported static catalog IDs or mismatched bracketed IDs to configOptions agents.
            return;
        }
    }

    let model_known = models.is_empty() || models.iter().any(|item| item.id == trimmed_model);
    if model_known
        && current_model_id.as_deref() != Some(trimmed_model)
        && session
            .call_method(
                "session/set_model",
                json!({ "sessionId": session_id, "modelId": trimmed_model }),
                Duration::from_secs(8),
                &mut |_| {},
            )
            .is_ok()
    {
        *current_model_id = Some(trimmed_model.to_string());
    }
}

#[allow(clippy::too_many_arguments)]
fn apply_negotiated_session_options(
    session: &mut AcpSession,
    session_id: &str,
    models: &[AcpModelDto],
    config_options: &mut Vec<AcpConfigOptionDto>,
    current_model_id: &mut Option<String>,
    model_id: &str,
    thinking_effort: u32,
    approval_mode: &str,
) {
    apply_session_model_selection(
        session,
        session_id,
        models,
        config_options,
        current_model_id,
        model_id,
    );

    if let Some(thought_opt) = find_thought_level_option(config_options).cloned() {
        if let Some(mapped_val) = map_effort_to_acp_option(thinking_effort, &thought_opt) {
            if thought_opt.current_value.as_deref() != Some(mapped_val.as_str()) {
                match session.call_method(
                    "session/set_config_option",
                    json!({
                        "sessionId": session_id,
                        "configId": thought_opt.id,
                        "value": mapped_val,
                    }),
                    Duration::from_secs(8),
                    &mut |_| {},
                ) {
                    Ok(res) => apply_config_option_update(
                        config_options,
                        current_model_id,
                        &thought_opt.id,
                        &mapped_val,
                        &res,
                    ),
                    Err(err) => SessionDiagnostics::global().record(
                        "acp",
                        "warn",
                        format!(
                            "ACP 设置思考强度选项 '{}' = '{}' 失败：{}",
                            thought_opt.id, mapped_val, err.message
                        ),
                        None,
                    ),
                }
            }
        }
    }

    if let Some(mode_opt) = find_mode_option(config_options).cloned() {
        if let Some(mapped_mode) = map_approval_to_acp_option(approval_mode, &mode_opt) {
            if mode_opt.current_value.as_deref() != Some(mapped_mode.as_str()) {
                match session.call_method(
                    "session/set_config_option",
                    json!({
                        "sessionId": session_id,
                        "configId": mode_opt.id,
                        "value": mapped_mode,
                    }),
                    Duration::from_secs(8),
                    &mut |_| {},
                ) {
                    Ok(res) => apply_config_option_update(
                        config_options,
                        current_model_id,
                        &mode_opt.id,
                        &mapped_mode,
                        &res,
                    ),
                    Err(err) => SessionDiagnostics::global().record(
                        "acp",
                        "warn",
                        format!(
                            "ACP 设置权限模式选项 '{}' = '{}' 失败：{}",
                            mode_opt.id, mapped_mode, err.message
                        ),
                        None,
                    ),
                }
            }
        }
    }
}

fn extract_session_capabilities(
    result: &Value,
) -> (
    Vec<AcpModelDto>,
    Option<String>,
    Option<String>,
    Vec<AcpConfigOptionDto>,
) {
    let config_options = extract_config_options_from_session_result(result);

    // Prefer canonical `configOptions[category="model"|"id=model"]` whenever it exposes options
    // (codex-acp 2.16+ returns bracketed `[effort]` IDs in legacy `models.availableModels` that
    // fail validation when passed to `session/set_config_option`).
    if let Some(m_opt) = config_options
        .iter()
        .find(|o| (o.category == "model" || o.id == "model") && !o.options.is_empty())
    {
        let models: Vec<AcpModelDto> = m_opt
            .options
            .iter()
            .map(|v| AcpModelDto {
                id: v.value.clone(),
                name: v.name.clone(),
                description: v.description.clone(),
            })
            .collect();
        let current_id = m_opt.current_value.clone();
        return (models, current_id, Some(m_opt.id.clone()), config_options);
    }

    let mut models = Vec::new();
    let mut current_id = None;

    if let Some(models_obj) = result.get("models") {
        current_id = models_obj
            .get("currentModelId")
            .and_then(Value::as_str)
            .map(ToString::to_string);
        if let Some(arr) = models_obj.get("availableModels").and_then(Value::as_array) {
            for item in arr {
                let id = item
                    .get("modelId")
                    .or_else(|| item.get("id"))
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .trim();
                if id.is_empty() {
                    continue;
                }
                let name = item
                    .get("name")
                    .and_then(Value::as_str)
                    .unwrap_or(id)
                    .trim()
                    .to_string();
                let desc = item
                    .get("description")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .trim()
                    .to_string();
                models.push(AcpModelDto {
                    id: id.to_string(),
                    name,
                    description: desc,
                });
            }
        }
    }

    let mut model_config_id = None;
    for opt in &config_options {
        let is_model = opt.category == "model" || opt.id == "model";
        if !is_model {
            continue;
        }
        if model_config_id.is_none() {
            model_config_id = Some(opt.id.clone());
        }
        if current_id.is_none() {
            current_id = opt.current_value.clone();
        }
    }

    (models, current_id, model_config_id, config_options)
}

#[cfg(test)]
fn extract_models_from_session_result(
    result: &Value,
) -> (Vec<AcpModelDto>, Option<String>, Option<String>) {
    let (models, current_id, model_config_id, _) = extract_session_capabilities(result);
    (models, current_id, model_config_id)
}

pub fn find_thought_level_option(opts: &[AcpConfigOptionDto]) -> Option<&AcpConfigOptionDto> {
    opts.iter().find(|o| {
        o.category == "thought_level"
            || matches!(
                o.id.to_ascii_lowercase().as_str(),
                "reasoning_effort" | "thought_level" | "effort" | "thinking"
            )
    })
}

pub fn map_effort_to_acp_option(effort: u32, opt: &AcpConfigOptionDto) -> Option<String> {
    let preferred: &[&str] = match effort {
        0 => &["off", "none", "disabled", "0", "minimal"],
        1 => &["low", "minimal", "fast"],
        2 => &["medium", "balanced", "default", "normal", "high", "low"],
        3 => &["high", "deep", "xhigh", "medium"],
        _ => &["max", "xhigh", "highest", "high"],
    };
    for cand in preferred {
        if let Some(found) = opt
            .options
            .iter()
            .find(|v| v.value.trim().eq_ignore_ascii_case(cand))
        {
            return Some(found.value.clone());
        }
    }
    None
}

pub fn find_mode_option(opts: &[AcpConfigOptionDto]) -> Option<&AcpConfigOptionDto> {
    opts.iter().find(|o| {
        o.category == "mode"
            || matches!(
                o.id.to_ascii_lowercase().as_str(),
                "mode" | "permission_mode" | "approval_mode"
            )
    })
}

pub fn map_approval_to_acp_option(approval_mode: &str, opt: &AcpConfigOptionDto) -> Option<String> {
    const FORBIDDEN: [&str; 5] = ["bypass", "yolo", "danger", "full-auto", "never"];
    let safe_options: Vec<&AcpConfigValueOptionDto> = opt
        .options
        .iter()
        .filter(|v| {
            let low = v.value.to_ascii_lowercase();
            !FORBIDDEN.iter().any(|bad| low.contains(bad))
        })
        .collect();

    let preferred: &[&str] = match approval_mode {
        "readonly" => &["plan", "read-only", "readonly", "ask", "default"],
        _ => &["plan", "default", "ask", "suggest"],
    };
    for cand in preferred {
        if let Some(found) = safe_options
            .iter()
            .find(|v| v.value.trim().eq_ignore_ascii_case(cand))
        {
            return Some(found.value.clone());
        }
    }
    None
}

pub struct AcpBridgeSession {
    session: AcpSession,
    workspace_dir: PathBuf,
    session_id: String,
    agent_name: String,
    supports_close: bool,
    preferred_model: String,
    requests_in_session: u32,
    rotate_every: u32,
}

impl AcpBridgeSession {
    pub fn connect(
        command_str: &str,
        workspace_dir: &Path,
        app_config_dir: Option<&Path>,
        preferred_model: &str,
    ) -> Result<Self, RlaError> {
        let normalized_cmd = command_str.trim();
        let (mut session, _resolved, is_npx_launch) =
            AcpSession::spawn(normalized_cmd, workspace_dir, app_config_dir)?;
        let init_timeout = if is_npx_launch {
            Duration::from_secs(45)
        } else {
            Duration::from_secs(20)
        };
        let init_val = session.call_method(
            "initialize",
            json!({
                "protocolVersion": 1,
                "clientCapabilities": {},
                "clientInfo": { "name": "rla-desktop-bridge", "version": "0.1.0-alpha.2" }
            }),
            init_timeout,
            &mut |_| {},
        )?;
        let agent_name = init_val
            .get("agentInfo")
            .and_then(|a| a.get("name"))
            .and_then(Value::as_str)
            .unwrap_or("ACP Agent")
            .to_string();
        let supports_close = init_val
            .get("agentCapabilities")
            .and_then(|c| c.get("sessionCapabilities"))
            .and_then(|s| s.get("close"))
            .is_some();

        let session_id =
            Self::open_and_configure_session(&mut session, workspace_dir, preferred_model)?;

        Ok(Self {
            session,
            workspace_dir: workspace_dir.to_path_buf(),
            session_id,
            agent_name,
            supports_close,
            preferred_model: preferred_model.trim().to_string(),
            requests_in_session: 0,
            rotate_every: 16,
        })
    }

    fn open_and_configure_session(
        session: &mut AcpSession,
        workspace_dir: &Path,
        preferred_model: &str,
    ) -> Result<String, RlaError> {
        let sess_val = session.call_method(
            "session/new",
            json!({
                "cwd": workspace_dir.display().to_string(),
                "mcpServers": []
            }),
            Duration::from_secs(25),
            &mut |_| {},
        )?;
        let session_id = sess_val
            .get("sessionId")
            .and_then(Value::as_str)
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::ExternalConnectorOffline,
                    "ACP 翻译桥接 session/new 响应缺少 sessionId",
                    "请检查所选 ACP Agent 版本兼容性。",
                )
            })?
            .to_string();

        let (models, mut current_model_id, _, mut config_options) =
            extract_session_capabilities(&sess_val);

        apply_negotiated_session_options(
            session,
            &session_id,
            &models,
            &mut config_options,
            &mut current_model_id,
            preferred_model.trim(),
            0,
            "readonly",
        );

        Ok(session_id)
    }

    pub fn agent_name(&self) -> &str {
        &self.agent_name
    }

    #[cfg(test)]
    pub fn set_rotate_every_for_test(&mut self, every: u32) {
        self.rotate_every = every.max(1);
    }

    fn rotate_session(&mut self) -> Result<(), RlaError> {
        if self.supports_close && self.session.is_alive() {
            let _ = self.session.call_method(
                "session/close",
                json!({ "sessionId": self.session_id }),
                Duration::from_millis(1200),
                &mut |_| {},
            );
        }
        let new_sid = Self::open_and_configure_session(
            &mut self.session,
            &self.workspace_dir,
            &self.preferred_model,
        )?;
        self.session_id = new_sid;
        self.requests_in_session = 0;
        Ok(())
    }

    pub fn translate_prompt(
        &mut self,
        prompt: &str,
        cancel_flag: Option<&AtomicBool>,
    ) -> Result<String, RlaError> {
        if cancel_flag.is_some_and(|f| f.load(Ordering::Relaxed)) {
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                "已取消本次翻译",
                "可随时重新发起翻译。",
            ));
        }
        if !self.session.is_alive() {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "ACP 翻译桥接子进程已意外退出",
                "请检查对应 CLI 登录态或诊断日志后重试。",
            ));
        }
        if self.requests_in_session >= self.rotate_every {
            self.rotate_session()?;
        }

        let mut answer_chunks = String::new();
        let outcome = self.session.call_method_with_cancel(
            "session/prompt",
            json!({
                "sessionId": self.session_id,
                "prompt": [{ "type": "text", "text": prompt }]
            }),
            Duration::from_secs(150),
            cancel_flag,
            &mut |params| {
                let upd = params.get("update").unwrap_or(params);
                if upd.get("sessionUpdate").and_then(Value::as_str) == Some("agent_message_chunk") {
                    for txt in extract_update_text_fragments(upd) {
                        answer_chunks.push_str(&txt);
                    }
                }
            },
        )?;

        match outcome {
            CallOutcome::CancelledByStop => Err(RlaError::new(
                ErrorCode::InvalidInput,
                "已取消本次 ACP 桥接翻译",
                "可随时重新发起翻译。",
            )),
            CallOutcome::Completed(prompt_res) => {
                if prompt_res.get("stopReason").and_then(Value::as_str) == Some("cancelled") {
                    return Err(RlaError::new(
                        ErrorCode::InvalidInput,
                        "ACP 翻译请求已中断",
                        "可随时重新发起翻译。",
                    ));
                }
                self.requests_in_session += 1;
                Ok(strip_think_tags(&answer_chunks))
            }
        }
    }

    pub fn close_gracefully(mut self) {
        if self.supports_close && self.session.is_alive() {
            let _ = self.session.call_method(
                "session/close",
                json!({ "sessionId": self.session_id }),
                Duration::from_millis(1200),
                &mut |_| {},
            );
        }
        drop(self);
    }
}

pub fn strip_think_tags(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let mut rest = raw;
    while let Some(open_rel) = rest.find("<think>") {
        out.push_str(&rest[..open_rel]);
        let after_open = &rest[open_rel + "<think>".len()..];
        if let Some(close_rel) = after_open.find("</think>") {
            rest = &after_open[close_rel + "</think>".len()..];
        } else {
            return out.trim().to_string();
        }
    }
    out.push_str(rest);
    out.trim().to_string()
}

fn compute_safe_papers_digest(safe_papers: &[Paper], paper_full_text: Option<&str>) -> String {
    let mut acc = format!("count={}\n", safe_papers.len());
    for p in safe_papers.iter().take(12) {
        acc.push_str(&p.id.0);
        acc.push('|');
        acc.push_str(&p.doi);
        acc.push('|');
        acc.push_str(&p.title);
        acc.push('|');
        acc.push_str(&p.abstract_text);
        acc.push('\n');
    }
    match paper_full_text.map(str::trim).filter(|s| !s.is_empty()) {
        Some(ft) => {
            acc.push_str("full_text=");
            acc.push_str(&compute_sha256_hex(ft.as_bytes()));
            acc.push('\n');
        }
        None => acc.push_str("full_text=none\n"),
    }
    compute_sha256_hex(acc.as_bytes())
}

fn build_safe_grounded_prompt(
    question: &str,
    safe_papers: &[Paper],
    paper_full_text: Option<&str>,
    thinking_effort: u32,
    approval_mode: &str,
) -> (String, Vec<String>) {
    let effort_name = match thinking_effort {
        0 => "none",
        1 => "low",
        2 => "medium",
        3 => "high",
        _ => "max",
    };
    if let [p] = safe_papers {
        let mut ctx = String::new();
        ctx.push_str(&format!("- 文献标识: [{}]\n", p.id.0));
        ctx.push_str(&format!("- 英文标题: {}\n", p.title));
        if !p.title_zh.trim().is_empty() {
            ctx.push_str(&format!("- 中文标题: {}\n", p.title_zh));
        }
        if !p.authors.trim().is_empty() {
            ctx.push_str(&format!("- 作者: {}\n", p.authors));
        }
        ctx.push_str(&format!("- 发表载体: {} ({})\n", p.venue, p.year));
        if !p.doi.trim().is_empty() {
            ctx.push_str(&format!("- DOI: {}\n", p.doi));
        }
        if !p.keywords.is_empty() {
            ctx.push_str(&format!("- 关键词: {}\n", p.keywords.join(", ")));
        }
        let abs: String = p.abstract_text.chars().take(2400).collect();
        if !abs.trim().is_empty() {
            ctx.push_str(&format!("- 完整摘要: {abs}\n"));
        }
        if !p.evidence.is_empty() {
            ctx.push_str("- 已记录核验指标与证据:\n");
            for ev in p.evidence.iter().take(12) {
                let st = if ev.verified_by_human { "已人工核验" } else { "待核验" };
                ctx.push_str(&format!(
                    "  * [P{}] {}: {} ({st})\n",
                    ev.page, ev.label, ev.value
                ));
            }
        }
        let clean_ft = paper_full_text.map(str::trim).filter(|s| !s.is_empty());
        let prompt = if let Some(ft) = clean_ft {
            format!(
                "你正在为科研文献工作台 RLA 提供单篇文献伴读问答。用户当前正在阅读单篇文献 [{}]，请直接围绕该篇文献回答，引用时使用方括号编号（如 [{}]）。\n\
                 权限模式：{approval_mode}；推理强度提示：{effort_name}。不要捏造未列出的实验指标；当前在读文献的 PDF 正文文本已按页附在下方（手写笔记仍严格隔离、未提供给你）。引用正文数据或结论时请标注页码（如 P3）和文献编号 [{}]。\n\n\
                 ## 当前在读文献信息\n{ctx}\n## 当前在读文献 PDF 正文文本（按页提取，不含手写笔记）\n{ft}\n\n## 用户问题\n{question}",
                p.id.0, p.id.0, p.id.0
            )
        } else {
            format!(
                "你正在为科研文献工作台 RLA 提供单篇文献伴读问答。用户当前正在阅读单篇文献 [{}]，请直接围绕该篇文献回答，引用时使用方括号编号（如 [{}]）。\n\
                 权限模式：{approval_mode}；推理强度提示：{effort_name}。不要捏造未列出的实验指标；手写笔记未提供给你，本次未附带 PDF 正文文本（仅提供上方题录与摘要）。\n\n\
                 ## 当前在读文献信息\n{ctx}\n## 用户问题\n{question}",
                p.id.0, p.id.0
            )
        };
        return (prompt, vec![p.id.0.clone()]);
    }

    let mut ctx = String::new();
    let mut cited = Vec::new();
    for p in safe_papers.iter().take(12) {
        cited.push(p.id.0.clone());
        let cats = p
            .categories
            .iter()
            .map(|c| c.0.as_str())
            .collect::<Vec<_>>()
            .join(",");
        let abs: String = p.abstract_text.chars().take(400).collect();
        ctx.push_str(&format!(
            "- [{}] {} ({}, {}) | DOI: {} | 专题: [{}]\n  摘要: {}\n",
            p.id.0, p.title, p.venue, p.year, p.doi, cats, abs
        ));
    }

    let prompt = format!(
        "你正在为科研文献工作台 RLA 提供只读文献问答。请基于下方允许共享的文献书目与摘要作答，引用时使用方括号编号（如 [p01]）。\n\
         权限模式：{approval_mode}；推理强度提示：{effort_name}。不要捏造未列出的实验指标；手写笔记与原始 PDF 正文未提供给你。\n\n\
         ## 可用文献上下文\n{ctx}\n## 用户问题\n{question}"
    );
    (prompt, cited)
}

fn build_followup_grounded_prompt(
    question: &str,
    safe_papers: &[Paper],
    has_full_text: bool,
    thinking_effort: u32,
    approval_mode: &str,
) -> (String, Vec<String>) {
    let effort_name = match thinking_effort {
        0 => "none",
        1 => "low",
        2 => "medium",
        3 => "high",
        _ => "max",
    };
    let cited: Vec<String> = safe_papers.iter().take(12).map(|p| p.id.0.clone()).collect();
    let ids_joined = cited.join(", ");
    let focus_line = if let [p] = safe_papers {
        format!("继续围绕当前在读单篇文献 [{}] 作答，引用时使用方括号编号 [{}]。", p.id.0, p.id.0)
    } else {
        format!("继续基于本会话已有文献范围 [{ids_joined}] 作答，引用时使用方括号编号（如 [p01]）。")
    };
    let privacy_line = if has_full_text && safe_papers.len() == 1 {
        "手写笔记仍未提供给你；可继续引用上文已提供的 PDF 正文页码作答。"
    } else {
        "手写笔记与原始 PDF 字节仍未提供给你。"
    };
    let prompt = format!(
        "{focus_line}\n\
         当前权限模式：{approval_mode}；推理强度提示：{effort_name}。{privacy_line}\n\n\
         ## 追问问题\n{question}"
    );
    (prompt, cited)
}

#[cfg(test)]
pub fn probe_and_list_models(command_str: &str, workspace_dir: &Path) -> AcpProbeResultDto {
    let mgr = AcpSessionManager::new();
    let res = mgr.probe_or_reuse(command_str, workspace_dir, None, true);
    mgr.reset_session();
    res
}

#[cfg(test)]
#[allow(clippy::too_many_arguments)]
pub fn send_grounded_prompt(
    command_str: &str,
    workspace_dir: &Path,
    model_id: &str,
    thinking_effort: u32,
    approval_mode: &str,
    question: &str,
    safe_papers: &[Paper],
) -> Result<AcpAnswerDto, RlaError> {
    let mgr = AcpSessionManager::new();
    let res = mgr.send_grounded_prompt(
        command_str,
        workspace_dir,
        None,
        model_id,
        thinking_effort,
        approval_mode,
        question,
        safe_papers,
        "oneshot",
        &mut |_| {},
    );
    mgr.reset_session();
    res
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use tempfile::TempDir;

    fn find_python_for_test() -> Option<PathBuf> {
        if let Some(p) = resolve_executable("python") {
            return Some(p);
        }
        let fallback = PathBuf::from(r"D:\anaconda\python.exe");
        if fallback.is_file() {
            return Some(fallback);
        }
        None
    }

    fn make_sample_paper() -> Paper {
        Paper {
            id: rla_domain::PaperId("p01".to_string()),
            title: "Ni-N4 Catalysis".to_string(),
            title_zh: "单原子催化".to_string(),
            authors: "L. Wang".to_string(),
            venue: "Nat. Catal.".to_string(),
            year: 2026,
            doi: "10.1038/test".to_string(),
            url: String::new(),
            categories: vec![rla_domain::CategoryId("sac".to_string())],
            tags: vec![],
            reading: rla_domain::ReadingStatus::Read,
            reading_confirmed_at: None,
            starred: false,
            in_reading: false,
            in_deep_read: false,
            pdf_path: None,
            translated_pdf_path: None,
            abstract_text: "Dynamic axial coordination.".to_string(),
            keywords: vec![],
            handwritten_note: "SECRET_HANDWRITTEN_DO_NOT_SEND".to_string(),
            evidence: vec![],
        }
    }

    #[test]
    fn acp_stdio_probe_models_and_prompt_work_with_real_subprocess() {
        let Some(py) = find_python_for_test() else {
            return;
        };
        let dir = TempDir::new().unwrap();
        let script = dir.path().join("fake_acp.py");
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
        resp = {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": 1,
                "agentInfo": {"name": "fake-claude-acp", "version": "1.2.3"}
            }
        }
    elif m == "session/new":
        resp = {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "sessionId": "sess-1",
                "models": {
                    "currentModelId": "claude-sonnet-live",
                    "availableModels": [
                        {"modelId": "claude-sonnet-live", "name": "Sonnet Live", "description": "fast"},
                        {"modelId": "claude-opus-live", "name": "Opus Live", "description": "deep"}
                    ]
                }
            }
        }
    elif m == "session/set_model":
        resp = {"jsonrpc": "2.0", "id": mid, "result": {}}
    elif m == "session/prompt":
        prompt_text = msg["params"]["prompt"][0]["text"]
        assert "SECRET_HANDWRITTEN_DO_NOT_SEND" not in prompt_text
        for chunk in ["Based on [p01], ", "Ni-N4-OH reduces the barrier."]:
            print(json.dumps({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": "sess-1",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": chunk}
                    }
                }
            }), flush=True)
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}}
    else:
        resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "unknown"}}
    print(json.dumps(resp), flush=True)
"#,
        )
        .unwrap();

        let cmd = format!("\"{}\" -u \"{}\"", py.display(), script.display());
        let probe = probe_and_list_models(&cmd, dir.path());
        assert!(probe.available, "probe failed: {}", probe.message);
        assert_eq!(probe.agent_name, "fake-claude-acp");
        assert_eq!(probe.models.len(), 2);
        assert_eq!(probe.models[0].id, "claude-sonnet-live");

        let ans = send_grounded_prompt(
            &cmd,
            dir.path(),
            "claude-opus-live",
            3,
            "propose",
            "Explain mechanism",
            &[make_sample_paper()],
        )
        .unwrap();
        assert_eq!(ans.answer, "Based on [p01], Ni-N4-OH reduces the barrier.");
        assert_eq!(ans.cited_papers, vec!["p01".to_string()]);
    }

    #[test]
    fn extract_models_parses_grouped_dsh_config_options() {
        let payload = json!({
            "sessionId": "3aa083ec",
            "configOptions": [{
                "id": "model",
                "name": "Model",
                "category": "model",
                "type": "select",
                "currentValue": r#"["deepseek-official","deepseek-v4-flash"]"#,
                "options": [
                    {
                        "group": "deepseek-account",
                        "name": "DeepSeek Account",
                        "options": [
                            {
                                "value": r#"["deepseek-account","deepseek-flash"]"#,
                                "name": "DeepSeek-V4.1-Flash"
                            },
                            {
                                "value": r#"["deepseek-account","deepseek-v4-pro"]"#,
                                "name": "DeepSeek-V4-Pro",
                                "description": "Reasoning model"
                            }
                        ]
                    }
                ]
            }]
        });
        let (models, cur, cfg_id) = extract_models_from_session_result(&payload);
        assert_eq!(cfg_id.as_deref(), Some("model"));
        assert_eq!(cur.as_deref(), Some(r#"["deepseek-official","deepseek-v4-flash"]"#));
        assert_eq!(models.len(), 2);
        assert_eq!(models[0].id, r#"["deepseek-account","deepseek-flash"]"#);
        assert_eq!(models[0].name, "DeepSeek Account · DeepSeek-V4.1-Flash");
        assert_eq!(models[1].name, "DeepSeek Account · DeepSeek-V4-Pro");
    }

    #[test]
    fn acp_config_options_map_thought_level_and_approval_safely() {
        let payload = json!({
            "sessionId": "s-opts",
            "configOptions": [
                {
                    "id": "reasoning_effort",
                    "name": "Reasoning effort",
                    "category": "thought_level",
                    "type": "select",
                    "currentValue": "high",
                    "options": [
                        { "value": "off", "name": "Off", "description": "" },
                        { "value": "low", "name": "Low", "description": "" },
                        { "value": "high", "name": "High", "description": "" },
                        { "value": "max", "name": "Max", "description": "" }
                    ]
                },
                {
                    "id": "mode",
                    "name": "Mode",
                    "category": "mode",
                    "type": "select",
                    "currentValue": "default",
                    "options": [
                        { "value": "plan", "name": "Plan Mode", "description": "" },
                        { "value": "default", "name": "Ask Before Edits", "description": "" },
                        { "value": "bypassPermissions", "name": "Bypass All", "description": "" },
                        { "value": "yolo", "name": "YOLO", "description": "" }
                    ]
                }
            ]
        });
        let opts = extract_config_options_from_session_result(&payload);
        assert_eq!(opts.len(), 2);

        let thought_opt = find_thought_level_option(&opts).unwrap();
        assert_eq!(map_effort_to_acp_option(0, thought_opt).as_deref(), Some("off"));
        assert_eq!(map_effort_to_acp_option(1, thought_opt).as_deref(), Some("low"));
        assert_eq!(map_effort_to_acp_option(2, thought_opt).as_deref(), Some("high"));
        assert_eq!(map_effort_to_acp_option(4, thought_opt).as_deref(), Some("max"));

        let mode_opt = find_mode_option(&opts).unwrap();
        assert_eq!(map_approval_to_acp_option("readonly", mode_opt).as_deref(), Some("plan"));
        assert_eq!(map_approval_to_acp_option("propose_mcp", mode_opt).as_deref(), Some("plan"));

        let dangerous_only = AcpConfigOptionDto {
            id: "mode".to_string(),
            name: "Mode".to_string(),
            category: "mode".to_string(),
            current_value: None,
            options: vec![
                AcpConfigValueOptionDto {
                    value: "bypassPermissions".to_string(),
                    name: "Bypass".to_string(),
                    description: String::new(),
                },
                AcpConfigValueOptionDto {
                    value: "yolo".to_string(),
                    name: "YOLO".to_string(),
                    description: String::new(),
                },
            ],
        };
        assert_eq!(map_approval_to_acp_option("propose", &dangerous_only), None);
    }

    #[test]
    fn managed_acp_adapter_resolution_prefers_local_bin_over_npx() {
        let dir = TempDir::new().unwrap();
        let cfg_dir = dir.path();
        let bin_dir = managed_acp_adapters_root(cfg_dir)
            .join("claude")
            .join("node_modules")
            .join(".bin");
        fs::create_dir_all(&bin_dir).unwrap();
        #[cfg(target_os = "windows")]
        let bin_path = bin_dir.join("claude-agent-acp.cmd");
        #[cfg(not(target_os = "windows"))]
        let bin_path = bin_dir.join("claude-agent-acp");
        fs::write(&bin_path, "@echo off\r\n").unwrap();

        let (resolved, args, is_npx) = resolve_acp_command(
            "npx -y @agentclientprotocol/claude-agent-acp --verbose",
            Some(cfg_dir),
        )
        .unwrap();
        assert_eq!(resolved, bin_path);
        assert_eq!(args, vec!["--verbose".to_string()]);
        assert!(!is_npx);

        let statuses = detect_acp_adapters(Some(cfg_dir));
        let claude_st = statuses.iter().find(|s| s.id == "claude").unwrap();
        assert!(claude_st.installed_managed);
        assert_eq!(
            claude_st.managed_path.as_deref(),
            Some(bin_path.to_string_lossy().as_ref())
        );
    }

    #[test]
    fn persistent_acp_session_reuses_subprocess_across_turns_and_resets_cleanly() {
        let Some(py) = find_python_for_test() else {
            return;
        };
        let dir = TempDir::new().unwrap();
        let script = dir.path().join("persistent_acp.py");
        let spawn_counter = dir.path().join("spawns.txt");
        let cfg_log = dir.path().join("configs.txt");
        let close_marker = dir.path().join("closed.txt");
        fs::write(
            &script,
            r#"import json, pathlib, sys

base = pathlib.Path(sys.argv[1])
count_file = base / "spawns.txt"
prev = int(count_file.read_text()) if count_file.exists() else 0
count_file.write_text(str(prev + 1))

turn = 0
for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    m = msg.get("method")
    if m == "initialize":
        resp = {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": 1,
                "agentInfo": {"name": "persistent-test-acp", "version": "1.0"},
                "agentCapabilities": { "sessionCapabilities": { "close": {} } }
            }
        }
    elif m == "session/new":
        resp = {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "sessionId": "persist-sess-1",
                "configOptions": [
                    {
                        "id": "model",
                        "name": "Model",
                        "category": "model",
                        "currentValue": "m-fast",
                        "options": [
                            {"value": "m-fast", "name": "Fast"},
                            {"value": "m-deep", "name": "Deep"}
                        ]
                    },
                    {
                        "id": "reasoning_effort",
                        "name": "Effort",
                        "category": "thought_level",
                        "currentValue": "low",
                        "options": [
                            {"value": "off", "name": "Off"},
                            {"value": "low", "name": "Low"},
                            {"value": "high", "name": "High"},
                            {"value": "max", "name": "Max"}
                        ]
                    },
                    {
                        "id": "mode",
                        "name": "Mode",
                        "category": "mode",
                        "currentValue": "default",
                        "options": [
                            {"value": "plan", "name": "Plan"},
                            {"value": "default", "name": "Default"}
                        ]
                    }
                ]
            }
        }
    elif m == "session/set_config_option":
        with open(base / "configs.txt", "a", encoding="utf-8") as f:
            f.write(f"{msg['params']['configId']}={msg['params']['value']}\n")
        resp = {"jsonrpc": "2.0", "id": mid, "result": {}}
    elif m == "session/prompt":
        turn += 1
        print(json.dumps({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "persist-sess-1",
                "update": {
                    "sessionUpdate": "agent_thought_chunk",
                    "content": {"type": "text", "text": f"thought-{turn}"}
                }
            }
        }), flush=True)
        print(json.dumps({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "persist-sess-1",
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f"answer-turn-{turn} [p01]"}
                }
            }
        }), flush=True)
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}}
    elif m == "session/close":
        (base / "closed.txt").write_text("closed")
        resp = {"jsonrpc": "2.0", "id": mid, "result": {}}
        print(json.dumps(resp), flush=True)
        break
    else:
        resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "unknown"}}
    print(json.dumps(resp), flush=True)
"#,
        )
        .unwrap();

        let cmd = format!(
            "\"{}\" -u \"{}\" \"{}\"",
            py.display(),
            script.display(),
            dir.path().display()
        );
        let mgr = AcpSessionManager::new();

        let mut events = Vec::new();
        let ans1 = mgr
            .send_grounded_prompt(
                &cmd,
                dir.path(),
                None,
                "m-deep",
                4,
                "readonly",
                "First question",
                &[make_sample_paper()],
                "turn-1",
                &mut |ev| events.push(ev),
            )
            .unwrap();
        assert_eq!(ans1.turn_count, 1);
        assert_eq!(ans1.session_id, "persist-sess-1");
        assert!(ans1.answer.contains("answer-turn-1"));
        assert!(events.iter().any(|e| e.kind == "text_delta"));
        assert!(events.iter().any(|e| e.kind == "done"));

        let probe2 = mgr.probe_or_reuse(&cmd, dir.path(), None, false);
        assert!(probe2.available);
        assert!(probe2.reused_session);
        assert_eq!(probe2.turn_count, 1);
        assert!(probe2.supports_close);

        let ans2 = mgr
            .send_grounded_prompt(
                &cmd,
                dir.path(),
                None,
                "m-deep",
                4,
                "readonly",
                "Followup question",
                &[make_sample_paper()],
                "turn-2",
                &mut |_| {},
            )
            .unwrap();
        assert_eq!(ans2.turn_count, 2);
        assert!(ans2.answer.contains("answer-turn-2"));

        assert_eq!(fs::read_to_string(&spawn_counter).unwrap().trim(), "1");
        let cfg_txt = fs::read_to_string(&cfg_log).unwrap();
        assert!(cfg_txt.contains("model=m-deep"));
        assert!(cfg_txt.contains("reasoning_effort=max"));
        assert!(cfg_txt.contains("mode=plan"));

        mgr.reset_session();
        assert!(!mgr.status().active);
        assert_eq!(fs::read_to_string(&close_marker).unwrap(), "closed");
    }

    #[test]
    fn acp_cancel_turn_sends_session_cancel_and_stops_active_prompt() {
        let Some(py) = find_python_for_test() else {
            return;
        };
        let dir = TempDir::new().unwrap();
        let script = dir.path().join("cancel_acp.py");
        fs::write(
            &script,
            r#"import json, sys, threading

active_prompt_id = None
lock = threading.Lock()

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    m = msg.get("method")
    if m == "initialize":
        print(json.dumps({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {"protocolVersion": 1, "agentInfo": {"name": "cancel-test", "version": "1.0"}}
        }), flush=True)
    elif m == "session/new":
        print(json.dumps({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {"sessionId": "sess-cancel-1"}
        }), flush=True)
    elif m == "session/prompt":
        active_prompt_id = mid
        print(json.dumps({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "sess-cancel-1",
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "partial "}}
            }
        }), flush=True)
    elif m == "session/cancel":
        if active_prompt_id is not None:
            print(json.dumps({
                "jsonrpc": "2.0",
                "id": active_prompt_id,
                "result": {"stopReason": "cancelled"}
            }), flush=True)
            active_prompt_id = None
"#,
        )
        .unwrap();

        let cmd = format!("\"{}\" -u \"{}\"", py.display(), script.display());
        let mgr = Arc::new(AcpSessionManager::new());
        let (delta_tx, delta_rx) = mpsc::channel();
        let mgr_bg = mgr.clone();
        let ws = dir.path().to_path_buf();
        let handle = thread::spawn(move || {
            mgr_bg.send_grounded_prompt(
                &cmd,
                &ws,
                None,
                "",
                2,
                "readonly",
                "Long answer",
                &[],
                "turn-cancel",
                &mut |ev| {
                    if ev.kind == "text_delta" {
                        let _ = delta_tx.send(ev.text);
                    }
                },
            )
        });

        let first_delta = delta_rx.recv_timeout(Duration::from_secs(5)).unwrap();
        assert_eq!(first_delta, "partial ");
        assert!(mgr.cancel_active_turn());

        let ans = handle.join().unwrap().unwrap();
        assert!(ans.cancelled);
        assert_eq!(ans.answer, "partial");
        mgr.reset_session();
    }

    #[test]
    #[ignore = "requires live dsh CLI on host"]
    fn live_host_dsh_acp_handshake_smoke() {
        let dir = TempDir::new().unwrap();
        let mgr = AcpSessionManager::new();
        let probe = mgr.probe_or_reuse("dsh --profile acp", dir.path(), None, false);
        assert!(
            probe.available,
            "live dsh ACP probe failed: {} ({})",
            probe.message, probe.stderr_excerpt
        );
        assert!(
            !probe.models.is_empty(),
            "expected grouped models from dsh --profile acp"
        );
        assert!(
            find_thought_level_option(&probe.config_options).is_some(),
            "expected thought_level configOption from dsh --profile acp"
        );
        let probe2 = mgr.probe_or_reuse("dsh --profile acp", dir.path(), None, false);
        assert!(probe2.reused_session, "second probe should reuse warm session");
        println!(
            "LIVE_DSH_ACP: resolved={:?} agent={} models={} reused_session={} config_options={}",
            probe.resolved_path,
            probe.agent_name,
            probe.models.len(),
            probe2.reused_session,
            probe.config_options.len()
        );
        mgr.reset_session();
    }

    #[test]
    fn single_paper_grounded_prompt_includes_full_abstract_authors_and_excludes_private_fields() {
        let mut paper = make_sample_paper();
        paper.keywords = vec!["MLIP".to_string(), "Hydroformylation".to_string()];
        paper.evidence = vec![rla_domain::EvidenceAnchor {
            id: "ev1".to_string(),
            label: "MAE".to_string(),
            value: "0.33 kcal/mol".to_string(),
            page: 4,
            verified_by_human: true,
        }];
        let long_abs = "A".repeat(900);
        paper.abstract_text = long_abs.clone();

        let (prompt, cited) =
            build_safe_grounded_prompt("总结本文核心方法", &[paper.clone()], None, 3, "propose");
        assert_eq!(cited, vec!["p01".to_string()]);
        assert!(prompt.contains("正在阅读单篇文献 [p01]"));
        assert!(prompt.contains("Ni-N4 Catalysis"));
        assert!(prompt.contains("单原子催化"));
        assert!(prompt.contains("L. Wang"));
        assert!(prompt.contains("MLIP, Hydroformylation"));
        assert!(prompt.contains("MAE: 0.33 kcal/mol"));
        assert!(prompt.contains(&long_abs));
        assert!(!prompt.contains("SECRET_HANDWRITTEN_DO_NOT_SEND"));
    }

    #[test]
    fn single_paper_grounded_prompt_attaches_pdf_text_and_still_excludes_handwritten_note() {
        let paper = make_sample_paper();
        let pdf_text = "[P1]\nPersistent challenges in hydroformylation of olefins include controlling regioselectivity.";
        let (prompt, cited) = build_safe_grounded_prompt(
            "提取本文的 regioselectivity 指标",
            std::slice::from_ref(&paper),
            Some(pdf_text),
            2,
            "propose",
        );
        assert_eq!(cited, vec!["p01".to_string()]);
        assert!(prompt.contains("## 当前在读文献 PDF 正文文本"));
        assert!(prompt.contains("Persistent challenges in hydroformylation"));
        assert!(!prompt.contains("原始 PDF 字节未提供给你"));
        assert!(!prompt.contains("SECRET_HANDWRITTEN_DO_NOT_SEND"));

        let d_none = compute_safe_papers_digest(std::slice::from_ref(&paper), None);
        let d_orig = compute_safe_papers_digest(std::slice::from_ref(&paper), Some("orig text"));
        let d_trans = compute_safe_papers_digest(&[paper], Some("translated text"));
        assert_ne!(d_none, d_orig);
        assert_ne!(d_orig, d_trans);
    }

    #[test]
    fn codex_acp_config_options_override_bracketed_available_models_and_skip_invalid() {
        let payload = json!({
            "sessionId": "codex-sess-1",
            "models": {
                "currentModelId": "gpt-6.2-sol[high]",
                "availableModels": [
                    { "modelId": "gpt-6-luna[low]", "name": "6 Luna (low)" },
                    { "modelId": "gpt-6-luna[medium]", "name": "6 Luna (medium)" }
                ]
            },
            "configOptions": [
                {
                    "id": "model",
                    "name": "Model",
                    "category": "model",
                    "currentValue": "gpt-6.2-sol",
                    "options": [
                        { "value": "gpt-6.2-sol", "name": "6.2 Sol" },
                        { "value": "gpt-6-luna", "name": "6 Luna" }
                    ]
                }
            ]
        });

        let (models, cur_id, cfg_id, opts) = extract_session_capabilities(&payload);
        assert_eq!(cfg_id.as_deref(), Some("model"));
        assert_eq!(cur_id.as_deref(), Some("gpt-6.2-sol"));
        assert_eq!(models.len(), 2);
        assert_eq!(models[0].id, "gpt-6.2-sol");
        assert_eq!(models[1].id, "gpt-6-luna");

        let model_opt = &opts[0];
        assert_eq!(
            resolve_config_option_value(model_opt, "gpt-6-luna[low]").as_deref(),
            Some("gpt-6-luna")
        );
        assert_eq!(resolve_config_option_value(model_opt, "gpt-5.4"), None);
        assert_eq!(strip_effort_bracket_suffix("gpt-6.2-sol[high]"), "gpt-6.2-sol");

        let Some(py) = find_python_for_test() else {
            return;
        };
        let dir = TempDir::new().unwrap();
        let script = dir.path().join("mock_codex_acp.py");
        let log_file = dir.path().join("cfg_calls.log");
        fs::write(
            &script,
            r#"import json, pathlib, sys
log_path = pathlib.Path(sys.argv[1])
for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    m = msg.get("method")
    if m == "initialize":
        resp = {"jsonrpc":"2.0","id":mid,"result":{"protocolVersion":1,"agentInfo":{"name":"@agentclientprotocol/codex-acp","version":"2.16.1"}}}
    elif m == "session/new":
        resp = {
            "jsonrpc":"2.0","id":mid,
            "result":{
                "sessionId":"codex-s1",
                "models":{"currentModelId":"gpt-6.2-sol[high]","availableModels":[{"modelId":"gpt-6-luna[low]","name":"6 Luna (low)"}]},
                "configOptions":[{"id":"model","name":"Model","category":"model","currentValue":"gpt-6.2-sol","options":[{"value":"gpt-6.2-sol","name":"6.2 Sol"},{"value":"gpt-6-luna","name":"6 Luna"}]}]
            }
        }
    elif m == "session/set_config_option":
        val = msg["params"]["value"]
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(val + "\n")
        if val not in ("gpt-6.2-sol", "gpt-6-luna"):
            resp = {"jsonrpc":"2.0","id":mid,"error":{"code":-32602,"message":"Invalid params"}}
        else:
            resp = {"jsonrpc":"2.0","id":mid,"result":{"configOptions":[{"id":"model","name":"Model","category":"model","currentValue":val,"options":[{"value":"gpt-6.2-sol","name":"6.2 Sol"},{"value":"gpt-6-luna","name":"6 Luna"}]}]}}
    elif m == "session/prompt":
        print(json.dumps({"jsonrpc":"2.0","method":"session/update","params":{"sessionId":"codex-s1","update":{"sessionUpdate":"agent_message_chunk","content":{"type":"text","text":"ok"}}}}), flush=True)
        resp = {"jsonrpc":"2.0","id":mid,"result":{"stopReason":"end_turn"}}
    else:
        resp = {"jsonrpc":"2.0","id":mid,"error":{"code":-32601,"message":"unknown"}}
    print(json.dumps(resp), flush=True)
"#,
        )
        .unwrap();

        let cmd = format!(
            "\"{}\" -u \"{}\" \"{}\"",
            py.display(),
            script.display(),
            log_file.display()
        );
        let mgr = AcpSessionManager::new();
        // Unknown static catalog ID should be skipped without triggering Invalid params
        let _ = mgr
            .send_grounded_prompt(
                &cmd,
                dir.path(),
                None,
                "gpt-5.4",
                2,
                "readonly",
                "hi",
                &[],
                "t1",
                &mut |_| {},
            )
            .unwrap();
        assert!(!log_file.exists() || fs::read_to_string(&log_file).unwrap().trim().is_empty());

        // Bracketed ID should normalize cleanly to base ID `gpt-6-luna`
        let _ = mgr
            .send_grounded_prompt(
                &cmd,
                dir.path(),
                None,
                "gpt-6-luna[low]",
                2,
                "readonly",
                "hi again",
                &[],
                "t2",
                &mut |_| {},
            )
            .unwrap();
        let logged = fs::read_to_string(&log_file).unwrap();
        assert_eq!(logged.trim(), "gpt-6-luna");
        mgr.reset_session();
    }
}
