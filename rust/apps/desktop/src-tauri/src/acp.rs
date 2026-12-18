use std::io::{BufRead, BufReader, Write};
use std::path::Path;
use std::process::{Child, ChildStdin, Stdio};
use std::sync::mpsc::{self, Receiver};
use std::thread;
use std::time::{Duration, Instant};

use rla_domain::{ErrorCode, Paper, RlaError};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::diagnostics::SessionDiagnostics;
use crate::proc_util::{build_background_command, resolve_executable, split_command_line};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AcpModelDto {
    pub id: String,
    pub name: String,
    pub description: String,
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
    pub message: String,
    pub stderr_excerpt: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AcpAnswerDto {
    pub answer: String,
    pub thought_summary: String,
    pub agent_name: String,
    pub model_id: String,
    pub cited_papers: Vec<String>,
}

struct AcpSession {
    child: Child,
    stdin: Option<ChildStdin>,
    rx: Receiver<String>,
    stderr_rx: Receiver<String>,
    next_id: u64,
}

impl AcpSession {
    fn spawn(command_str: &str, workspace_dir: &Path) -> Result<(Self, String, bool), RlaError> {
        let diag = SessionDiagnostics::global();
        let parts = split_command_line(command_str);
        if parts.is_empty() {
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                "ACP 启动命令不能为空",
                "请在「设置 · Agent」填写可执行启动命令，例如 dsh --profile acp。",
            ));
        }

        let program_lower = parts[0].to_ascii_lowercase();
        let mut is_npx_launch = program_lower == "npx" || program_lower.ends_with("\\npx") || program_lower.ends_with("/npx");
        let (resolved, spawn_args): (std::path::PathBuf, Vec<String>) =
            if let Some(found) = resolve_executable(&parts[0]) {
                (found, parts[1..].to_vec())
            } else if matches!(
                program_lower.as_str(),
                "claude-code-acp" | "claude-agent-acp" | "codex-acp"
            ) {
                let pkg = if program_lower == "codex-acp" {
                    "@agentclientprotocol/codex-acp"
                } else {
                    "@agentclientprotocol/claude-agent-acp"
                };
                if let Some(npx_path) = resolve_executable("npx") {
                    is_npx_launch = true;
                    let mut a = vec!["-y".to_string(), pkg.to_string()];
                    a.extend_from_slice(&parts[1..]);
                    diag.record(
                        "acp",
                        "info",
                        format!("未在 PATH 找到 '{}'，自动回退为 npx {pkg}", parts[0]),
                        Some(&npx_path.display().to_string()),
                    );
                    (npx_path, a)
                } else {
                    let msg = format!(
                        "未在 PATH 找到 '{}'，且系统未安装 Node.js / npx（官方包名：{pkg}）",
                        parts[0]
                    );
                    diag.record("acp", "warn", &msg, None);
                    return Err(RlaError::new(
                        ErrorCode::NotFound,
                        msg,
                        "请先安装 Node.js（含 npx）或对应 ACP 可执行文件，或填写自定义启动命令。",
                    ));
                }
            } else {
                let msg = format!("在本机 PATH 或指定路径未找到 ACP 可执行文件 '{}'", parts[0]);
                diag.record("acp", "warn", &msg, None);
                return Err(RlaError::new(
                    ErrorCode::NotFound,
                    msg,
                    "请先安装对应 ACP Agent 并加入 PATH，或填写完整可执行文件路径。",
                ));
            };

        let mut cmd = build_background_command(&resolved, &spawn_args);
        cmd.current_dir(workspace_dir)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        let mut child = cmd.spawn().map_err(|e| {
            let msg = format!("启动 ACP 进程 '{}' 失败：{e}", resolved.display());
            diag.record("acp", "error", &msg, Some(command_str));
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                msg,
                "检查命令参数与工作区权限。",
            )
        })?;
        let stdin = child.stdin.take();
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

    fn collect_stderr(&self) -> String {
        let mut lines = Vec::new();
        while let Ok(l) = self.stderr_rx.try_recv() {
            lines.push(l);
        }
        let joined = lines.join(" | ");
        joined.chars().take(280).collect()
    }

    fn send_json(&mut self, msg: &Value) -> Result<(), RlaError> {
        let Some(stdin) = self.stdin.as_mut() else {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "ACP stdin 通道已关闭",
                "重新建立 ACP 会话。",
            ));
        };
        let mut payload = serde_json::to_string(msg).map_err(|e| {
            RlaError::new(
                ErrorCode::InvalidInput,
                format!("序列化 ACP 请求失败：{e}"),
                "重试对话请求。",
            )
        })?;
        payload.push('\n');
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

    fn call_method(
        &mut self,
        method: &str,
        params: Value,
        timeout: Duration,
        on_update: &mut dyn FnMut(&Value),
    ) -> Result<Value, RlaError> {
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
        loop {
            let rem = deadline.saturating_duration_since(Instant::now());
            if rem.is_zero() {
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
            let line = match self.rx.recv_timeout(rem) {
                Ok(l) => l,
                Err(_) => {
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
                return Ok(msg.get("result").cloned().unwrap_or(Value::Null));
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
        self.stdin.take();
        for _ in 0..4 {
            if let Ok(Some(_)) = self.child.try_wait() {
                return;
            }
            thread::sleep(Duration::from_millis(30));
        }
        #[cfg(target_os = "windows")]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            let pid = self.child.id().to_string();
            let _ = std::process::Command::new("taskkill.exe")
                .args(["/PID", &pid, "/T", "/F"])
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .creation_flags(CREATE_NO_WINDOW)
                .output();
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn push_option_entries(
    arr: &[Value],
    group_prefix: &str,
    out: &mut Vec<AcpModelDto>,
) {
    for entry in arr {
        if let Some(nested) = entry.get("options").and_then(Value::as_array) {
            let group_label = entry
                .get("name")
                .or_else(|| entry.get("group"))
                .and_then(Value::as_str)
                .unwrap_or("")
                .trim();
            push_option_entries(nested, group_label, out);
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
            out.push(AcpModelDto {
                id: id.to_string(),
                name: display_name,
                description: desc,
            });
        }
    }
}

fn extract_models_from_session_result(
    result: &Value,
) -> (Vec<AcpModelDto>, Option<String>, Option<String>) {
    let mut models = Vec::new();
    let mut current_id = None;
    let mut model_config_id = None;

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

    if let Some(cfg_opts) = result.get("configOptions").and_then(Value::as_array) {
        for opt in cfg_opts {
            let opt_id = opt.get("id").and_then(Value::as_str);
            let is_model = opt.get("category").and_then(Value::as_str) == Some("model")
                || opt_id == Some("model");
            if !is_model {
                continue;
            }
            if model_config_id.is_none() {
                model_config_id = opt_id.map(ToString::to_string);
            }
            if current_id.is_none() {
                current_id = opt
                    .get("currentValue")
                    .and_then(Value::as_str)
                    .map(ToString::to_string);
            }
            if models.is_empty() {
                if let Some(arr) = opt.get("options").and_then(Value::as_array) {
                    push_option_entries(arr, "", &mut models);
                }
            }
        }
    }

    (models, current_id, model_config_id)
}

pub fn probe_and_list_models(command_str: &str, workspace_dir: &Path) -> AcpProbeResultDto {
    let diag = SessionDiagnostics::global();
    let (mut session, resolved_path, is_npx_launch) =
        match AcpSession::spawn(command_str, workspace_dir) {
            Ok(tup) => tup,
            Err(err) => {
                return AcpProbeResultDto {
                    available: false,
                    command: command_str.to_string(),
                    resolved_path: None,
                    agent_name: String::new(),
                    agent_version: String::new(),
                    protocol_version: None,
                    models: Vec::new(),
                    current_model_id: None,
                    message: err.message,
                    stderr_excerpt: String::new(),
                };
            }
        };

    let init_timeout = if is_npx_launch {
        Duration::from_secs(45)
    } else {
        Duration::from_secs(20)
    };
    let init_res = session.call_method(
        "initialize",
        json!({
            "protocolVersion": 1,
            "clientCapabilities": {},
            "clientInfo": { "name": "rla-desktop", "version": "0.1.0-alpha.2" }
        }),
        init_timeout,
        &mut |_| {},
    );

    let init_val = match init_res {
        Ok(v) => v,
        Err(err) => {
            let stderr_excerpt = session.collect_stderr();
            diag.record(
                "acp",
                "error",
                format!("ACP initialize 失败：{}", err.message),
                Some(&stderr_excerpt),
            );
            return AcpProbeResultDto {
                available: false,
                command: command_str.to_string(),
                resolved_path: Some(resolved_path),
                agent_name: String::new(),
                agent_version: String::new(),
                protocol_version: None,
                models: Vec::new(),
                current_model_id: None,
                message: err.message,
                stderr_excerpt,
            };
        }
    };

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

    let sess_res = session.call_method(
        "session/new",
        json!({
            "cwd": workspace_dir.display().to_string(),
            "mcpServers": []
        }),
        Duration::from_secs(20),
        &mut |_| {},
    );

    match sess_res {
        Ok(sess_val) => {
            let (models, current_model_id, _) = extract_models_from_session_result(&sess_val);
            let msg = if models.is_empty() {
                format!("ACP 握手成功（{agent_name}），当前会话未额外声明模型列表")
            } else {
                format!("ACP 会话已连通（{agent_name}，提供 {} 个模型）", models.len())
            };
            let stderr_excerpt = session.collect_stderr();
            diag.record("acp", "info", &msg, Some(&stderr_excerpt));
            AcpProbeResultDto {
                available: true,
                command: command_str.to_string(),
                resolved_path: Some(resolved_path),
                agent_name,
                agent_version,
                protocol_version,
                models,
                current_model_id,
                message: msg,
                stderr_excerpt,
            }
        }
        Err(err) => {
            let stderr_excerpt = session.collect_stderr();
            diag.record(
                "acp",
                "error",
                format!("ACP session/new 失败：{}", err.message),
                Some(&stderr_excerpt),
            );
            AcpProbeResultDto {
                available: false,
                command: command_str.to_string(),
                resolved_path: Some(resolved_path),
                agent_name,
                agent_version,
                protocol_version,
                models: Vec::new(),
                current_model_id: None,
                message: err.message,
                stderr_excerpt,
            }
        }
    }
}

fn build_safe_grounded_prompt(
    question: &str,
    safe_papers: &[Paper],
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
    let diag = SessionDiagnostics::global();
    let (mut session, _, is_npx_launch) = AcpSession::spawn(command_str, workspace_dir)?;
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
    let agent_name = init_val
        .get("agentInfo")
        .and_then(|a| a.get("name"))
        .and_then(Value::as_str)
        .unwrap_or("ACP Agent")
        .to_string();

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

    let (parsed_models, _, model_config_id) = extract_models_from_session_result(&sess_val);
    let trimmed_model = model_id.trim();
    if !trimmed_model.is_empty() {
        let matched = parsed_models.is_empty() || parsed_models.iter().any(|m| m.id == trimmed_model);
        if matched {
            if let Some(cfg_id) = model_config_id {
                let _ = session.call_method(
                    "session/set_config_option",
                    json!({ "sessionId": session_id, "configId": cfg_id, "value": trimmed_model }),
                    Duration::from_secs(8),
                    &mut |_| {},
                );
            } else {
                let _ = session.call_method(
                    "session/set_model",
                    json!({ "sessionId": session_id, "modelId": trimmed_model }),
                    Duration::from_secs(8),
                    &mut |_| {},
                );
            }
        }
    }

    let (prompt_text, default_cited) =
        build_safe_grounded_prompt(question, safe_papers, thinking_effort, approval_mode);
    let mut answer_chunks = String::new();
    let mut thought_chunks = String::new();

    let prompt_res = session.call_method(
        "session/prompt",
        json!({
            "sessionId": session_id,
            "prompt": [{ "type": "text", "text": prompt_text }]
        }),
        Duration::from_secs(90),
        &mut |params| {
            let upd = params.get("update").unwrap_or(params);
            let kind = upd
                .get("sessionUpdate")
                .and_then(Value::as_str)
                .unwrap_or("");
            if let Some(txt) = upd
                .get("content")
                .and_then(|c| c.get("text"))
                .and_then(Value::as_str)
            {
                if kind == "agent_message_chunk" {
                    answer_chunks.push_str(txt);
                } else if kind == "agent_thought_chunk" {
                    thought_chunks.push_str(txt);
                }
            }
        },
    )?;

    if answer_chunks.trim().is_empty() {
        if let Some(stop_reason) = prompt_res.get("stopReason").and_then(Value::as_str) {
            answer_chunks = format!("ACP 会话已完成（stopReason={stop_reason}，未返回文本内容）。");
        }
    }

    let cited_papers: Vec<String> = safe_papers
        .iter()
        .filter(|p| answer_chunks.contains(&p.id.0))
        .map(|p| p.id.0.clone())
        .collect();

    diag.record(
        "acp",
        "info",
        format!("ACP 问答完成（{} / 引用 {} 篇）", agent_name, cited_papers.len()),
        Some(&session.collect_stderr()),
    );

    Ok(AcpAnswerDto {
        answer: answer_chunks.trim().to_string(),
        thought_summary: thought_chunks.trim().chars().take(600).collect(),
        agent_name,
        model_id: if trimmed_model.is_empty() {
            "default".to_string()
        } else {
            trimmed_model.to_string()
        },
        cited_papers: if cited_papers.is_empty() {
            default_cited.into_iter().take(3).collect()
        } else {
            cited_papers
        },
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::path::PathBuf;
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

        let safe_paper = Paper {
            id: rla_domain::PaperId("p01".to_string()),
            title: "Ni-N4 Catalysis".to_string(),
            title_zh: "单原子催化".to_string(),
            authors: "L. Wang".to_string(),
            venue: "Nat. Catal.".to_string(),
            year: 2026,
            doi: "10.1038/test".to_string(),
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
        };

        let ans = send_grounded_prompt(
            &cmd,
            dir.path(),
            "claude-opus-live",
            3,
            "propose",
            "Explain mechanism",
            &[safe_paper],
        )
        .unwrap();
        assert_eq!(ans.answer, "Based on [p01], Ni-N4-OH reduces the barrier.");
        assert_eq!(ans.cited_papers, vec!["p01".to_string()]);
    }

    #[test]
    fn extract_models_parses_grouped_dsh_config_options() {
        let payload = serde_json::json!({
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
    #[ignore = "requires live dsh CLI on host"]
    fn live_host_dsh_acp_handshake_smoke() {
        let dir = TempDir::new().unwrap();
        let probe = probe_and_list_models("dsh --profile acp", dir.path());
        assert!(probe.available, "live dsh ACP probe failed: {} ({})", probe.message, probe.stderr_excerpt);
        assert!(!probe.models.is_empty(), "expected grouped models from dsh --profile acp");
        println!(
            "LIVE_DSH_ACP: resolved={:?} agent={} models={}",
            probe.resolved_path,
            probe.agent_name,
            probe.models.len()
        );
    }
}
