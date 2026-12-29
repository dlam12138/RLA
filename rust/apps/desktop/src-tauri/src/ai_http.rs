//! Lightweight streaming HTTP chat client using system `curl --no-buffer -K -` (zero new Cargo deps).
//!
//! Strictly enforces HTTPS or loopback HTTP (`127.0.0.1` / `localhost`) and passes bearer /
//! API key credentials exclusively via stdin config (`-K -`), never on the process command line.

use std::collections::{HashMap, HashSet};
use std::io::{BufRead, BufReader, Read, Write};
use std::process::Stdio;
use std::sync::{Arc, Mutex};

use rla_domain::{ErrorCode, RlaError};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::diagnostics::{scrub_sensitive_text, SessionDiagnostics};
use crate::proc_util::{
    build_background_command, detect_system_proxy, resolve_executable, terminate_process_tree,
};

const MAX_IMAGE_DATA_URL_BYTES: usize = 4 * 1024 * 1024;
const ANTHROPIC_CACHE_THRESHOLD_CHARS: usize = 1_500;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ChatTurnMessage {
    pub role: String,
    pub content: String,
    #[serde(default)]
    pub image_data_url: Option<String>,
}

#[derive(Debug, Clone)]
pub struct HttpStreamEvent {
    pub kind: &'static str,
    pub text: String,
}

#[derive(Debug, Clone)]
pub struct HttpChatStreamResult {
    pub text: String,
    pub thought_summary: String,
    pub model_id: String,
    pub cancelled: bool,
}

#[derive(Default)]
struct CancelState {
    active_pids: HashMap<String, u32>,
    cancelled_turns: HashSet<String>,
}

/// Thread-safe registry tracking active streaming `curl` PIDs so the user can abort instantly.
#[derive(Clone, Default)]
pub struct HttpStreamCancelRegistry {
    inner: Arc<Mutex<CancelState>>,
}

impl HttpStreamCancelRegistry {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn register(&self, turn_id: &str, pid: u32) {
        if let Ok(mut g) = self.inner.lock() {
            g.active_pids.insert(turn_id.to_string(), pid);
        }
    }

    pub fn unregister(&self, turn_id: &str) {
        if let Ok(mut g) = self.inner.lock() {
            g.active_pids.remove(turn_id);
        }
    }

    pub fn take_cancelled(&self, turn_id: &str) -> bool {
        if let Ok(mut g) = self.inner.lock() {
            g.cancelled_turns.remove(turn_id)
        } else {
            false
        }
    }

    pub fn cancel(&self, turn_id: Option<&str>) -> bool {
        let pids_to_kill: Vec<u32> = if let Ok(mut g) = self.inner.lock() {
            if let Some(tid) = turn_id {
                if let Some(pid) = g.active_pids.remove(tid) {
                    g.cancelled_turns.insert(tid.to_string());
                    vec![pid]
                } else {
                    vec![]
                }
            } else {
                let drained: Vec<(String, u32)> = g.active_pids.drain().collect();
                let mut pids = Vec::with_capacity(drained.len());
                for (tid, pid) in drained {
                    g.cancelled_turns.insert(tid);
                    pids.push(pid);
                }
                pids
            }
        } else {
            vec![]
        };
        let killed = !pids_to_kill.is_empty();
        for pid in pids_to_kill {
            terminate_process_tree(pid);
        }
        killed
    }
}

/// Incremental `<think>...</think>` tag splitter safe across arbitrary chunk boundaries.
#[derive(Default)]
pub struct ThinkTagSplitter {
    in_think: bool,
    pending: String,
}

impl ThinkTagSplitter {
    const OPEN: &'static str = "<think>";
    const CLOSE: &'static str = "</think>";

    pub fn new() -> Self {
        Self::default()
    }

    fn longest_suffix_prefix(haystack: &str, needle: &str) -> usize {
        let max_len = haystack.len().min(needle.len().saturating_sub(1));
        for len in (1..=max_len).rev() {
            if haystack.is_char_boundary(haystack.len() - len)
                && needle.starts_with(&haystack[haystack.len() - len..])
            {
                return len;
            }
        }
        0
    }

    /// Returns `(thought_delta, text_delta)`.
    pub fn push(&mut self, chunk: &str) -> (String, String) {
        self.pending.push_str(chunk);
        let mut thought_out = String::new();
        let mut text_out = String::new();

        loop {
            let tag = if self.in_think {
                Self::CLOSE
            } else {
                Self::OPEN
            };
            if let Some(pos) = self.pending.find(tag) {
                let before = self.pending[..pos].to_string();
                self.pending.drain(..pos + tag.len());
                if self.in_think {
                    thought_out.push_str(&before);
                } else {
                    text_out.push_str(&before);
                }
                self.in_think = !self.in_think;
                continue;
            }

            let hold = Self::longest_suffix_prefix(&self.pending, tag);
            let flush_len = self.pending.len().saturating_sub(hold);
            if flush_len > 0 && self.pending.is_char_boundary(flush_len) {
                let emit = self.pending[..flush_len].to_string();
                self.pending.drain(..flush_len);
                if self.in_think {
                    thought_out.push_str(&emit);
                } else {
                    text_out.push_str(&emit);
                }
            }
            break;
        }
        (thought_out, text_out)
    }

    pub fn flush(&mut self) -> (String, String) {
        if self.pending.is_empty() {
            return (String::new(), String::new());
        }
        let rem = std::mem::take(&mut self.pending);
        if self.in_think {
            (rem, String::new())
        } else {
            (String::new(), rem)
        }
    }
}

fn validate_endpoint(raw_url: &str) -> Result<String, RlaError> {
    let trimmed = raw_url.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "模型接口地址不能为空",
            "请在「设置 · AI」填写有效的 Base URL。",
        ));
    }
    let low = trimmed.to_ascii_lowercase();
    let is_https = low.starts_with("https://");
    let is_loopback = low.starts_with("http://127.0.0.1") || low.starts_with("http://localhost");
    if !is_https && !is_loopback {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "出于安全边界限制，模型接口仅允许 HTTPS 或本机 127.0.0.1 / localhost 回环 HTTP",
            "请改用 HTTPS 地址或本机回环服务。",
        ));
    }
    if trimmed.chars().any(char::is_control) {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "模型接口地址包含非法控制字符",
            "请检查 Base URL 配置。",
        ));
    }
    Ok(trimmed.to_string())
}

fn sanitize_curl_val(raw: &str) -> String {
    raw.chars()
        .filter(|c| !c.is_control() && *c != '"')
        .collect::<String>()
        .trim()
        .to_string()
}

fn validate_image_data_url(raw: &str) -> Option<(String, String)> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.len() > MAX_IMAGE_DATA_URL_BYTES {
        return None;
    }
    let rest = trimmed.strip_prefix("data:")?;
    let (header, b64) = rest.split_once(',')?;
    let media_type = header.strip_suffix(";base64")?;
    if !matches!(media_type, "image/jpeg" | "image/png" | "image/webp") {
        return None;
    }
    if b64.is_empty() {
        return None;
    }
    Some((media_type.to_string(), b64.to_string()))
}

fn build_chat_url(
    base_url: &str,
    mode: &str,
    local_engine: &str,
    protocol: &str,
) -> Result<String, RlaError> {
    let clean = validate_endpoint(base_url)?;
    let low = clean.to_ascii_lowercase();
    let is_ollama = protocol == "ollama" || (mode == "local" && local_engine == "ollama");
    if is_ollama {
        if low.ends_with("/api/chat") {
            return Ok(clean);
        }
        return Ok(format!("{clean}/api/chat"));
    }
    if protocol == "anthropic" {
        if low.ends_with("/messages") {
            return Ok(clean);
        }
        if low.ends_with("/v1") {
            return Ok(format!("{clean}/messages"));
        }
        return Ok(format!("{clean}/v1/messages"));
    }
    if low.ends_with("/chat/completions") {
        Ok(clean)
    } else if low.ends_with("/v1") || mode == "custom" {
        Ok(format!("{clean}/chat/completions"))
    } else {
        Ok(format!("{clean}/v1/chat/completions"))
    }
}

fn extract_chat_response_text(
    val: &Value,
    is_ollama: bool,
    is_anthropic: bool,
) -> Result<String, RlaError> {
    if let Some(err_msg) = val
        .get("error")
        .and_then(|e| e.get("message").or(Some(e)))
        .and_then(Value::as_str)
    {
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("模型接口返回错误：{}", scrub_sensitive_text(err_msg)),
            "检查 API Key、模型名称与配额后重试。",
        ));
    }
    if is_ollama {
        if let Some(txt) = val
            .get("message")
            .and_then(|m| m.get("content"))
            .and_then(Value::as_str)
        {
            return Ok(txt.trim().to_string());
        }
    }
    if is_anthropic {
        if let Some(arr) = val.get("content").and_then(Value::as_array) {
            let mut out = String::new();
            for item in arr {
                if item.get("type").and_then(Value::as_str) == Some("text") {
                    if let Some(t) = item.get("text").and_then(Value::as_str) {
                        out.push_str(t);
                    }
                }
            }
            if !out.trim().is_empty() {
                return Ok(out.trim().to_string());
            }
        }
    }
    if let Some(content) = val
        .get("choices")
        .and_then(Value::as_array)
        .and_then(|arr| arr.first())
        .and_then(|c| c.get("message"))
        .and_then(|m| m.get("content"))
    {
        if let Some(s) = content.as_str() {
            return Ok(s.trim().to_string());
        }
        if let Some(arr) = content.as_array() {
            let joined: String = arr
                .iter()
                .filter_map(|it| it.get("text").and_then(Value::as_str))
                .collect::<Vec<_>>()
                .join("\n");
            if !joined.trim().is_empty() {
                return Ok(joined.trim().to_string());
            }
        }
    }
    Err(RlaError::new(
        ErrorCode::ExternalConnectorOffline,
        "模型接口响应中未找到有效文本内容",
        "检查端点协议是否与配置匹配（OpenAI 兼容 / Anthropic / Ollama）。",
    ))
}

fn build_stream_payload(
    model: &str,
    system_prompt: &str,
    messages: &[ChatTurnMessage],
    is_ollama: bool,
    is_anthropic: bool,
    use_anthropic_cache_control: bool,
) -> Value {
    if is_ollama {
        let mut msgs = Vec::with_capacity(messages.len() + 1);
        if !system_prompt.trim().is_empty() {
            msgs.push(json!({ "role": "system", "content": system_prompt }));
        }
        for m in messages {
            let role = if m.role == "assistant" {
                "assistant"
            } else {
                "user"
            };
            if role == "user" {
                if let Some(ref raw_img) = m.image_data_url {
                    if let Some((_, b64)) = validate_image_data_url(raw_img) {
                        msgs.push(json!({
                            "role": role,
                            "content": m.content,
                            "images": [b64],
                        }));
                        continue;
                    }
                }
            }
            msgs.push(json!({ "role": role, "content": m.content }));
        }
        json!({
            "model": model,
            "stream": true,
            "messages": msgs,
        })
    } else if is_anthropic {
        let mut msgs = Vec::with_capacity(messages.len());
        for m in messages {
            let role = if m.role == "assistant" {
                "assistant"
            } else {
                "user"
            };
            if role == "user" {
                if let Some(ref raw_img) = m.image_data_url {
                    if let Some((media_type, b64)) = validate_image_data_url(raw_img) {
                        msgs.push(json!({
                            "role": role,
                            "content": [
                                {
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": media_type,
                                        "data": b64,
                                    }
                                },
                                {
                                    "type": "text",
                                    "text": m.content,
                                }
                            ]
                        }));
                        continue;
                    }
                }
            }
            msgs.push(json!({ "role": role, "content": m.content }));
        }
        let system_val = if use_anthropic_cache_control
            && system_prompt.chars().count() >= ANTHROPIC_CACHE_THRESHOLD_CHARS
        {
            json!([
                {
                    "type": "text",
                    "text": system_prompt,
                    "cache_control": { "type": "ephemeral" }
                }
            ])
        } else {
            json!(system_prompt)
        };
        json!({
            "model": model,
            "max_tokens": 4096,
            "stream": true,
            "system": system_val,
            "messages": msgs,
        })
    } else {
        let mut msgs = Vec::with_capacity(messages.len() + 1);
        if !system_prompt.trim().is_empty() {
            msgs.push(json!({ "role": "system", "content": system_prompt }));
        }
        for m in messages {
            let role = if m.role == "assistant" {
                "assistant"
            } else {
                "user"
            };
            if role == "user" {
                if let Some(ref raw_img) = m.image_data_url {
                    if validate_image_data_url(raw_img).is_some() {
                        msgs.push(json!({
                            "role": role,
                            "content": [
                                { "type": "text", "text": m.content },
                                { "type": "image_url", "image_url": { "url": raw_img.trim() } }
                            ]
                        }));
                        continue;
                    }
                }
            }
            msgs.push(json!({ "role": role, "content": m.content }));
        }
        json!({
            "model": model,
            "temperature": 0.2,
            "stream": true,
            "messages": msgs,
        })
    }
}

#[derive(Debug, Clone)]
pub struct HttpChatStreamRequest<'a> {
    pub mode: &'a str,
    pub local_engine: &'a str,
    pub protocol: &'a str,
    pub base_url: &'a str,
    pub model_id: &'a str,
    pub api_key: Option<&'a str>,
    pub system_prompt: &'a str,
    pub messages: &'a [ChatTurnMessage],
    pub turn_id: &'a str,
}

fn process_openai_sse_data(
    data: &str,
    splitter: &mut ThinkTagSplitter,
    thought_acc: &mut String,
    text_acc: &mut String,
    on_event: &mut dyn FnMut(HttpStreamEvent),
) -> Result<(), RlaError> {
    let Ok(val) = serde_json::from_str::<Value>(data) else {
        return Ok(());
    };
    if let Some(err_msg) = val
        .get("error")
        .and_then(|e| e.get("message").or(Some(e)))
        .and_then(Value::as_str)
    {
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("模型接口返回错误：{}", scrub_sensitive_text(err_msg)),
            "检查模型名称、Token 与网关状态。",
        ));
    }
    let Some(choice) = val
        .get("choices")
        .and_then(Value::as_array)
        .and_then(|arr| arr.first())
    else {
        return Ok(());
    };
    if let Some(delta) = choice.get("delta") {
        if let Some(r) = delta
            .get("reasoning_content")
            .or_else(|| delta.get("reasoning"))
            .and_then(Value::as_str)
        {
            if !r.is_empty() {
                thought_acc.push_str(r);
                on_event(HttpStreamEvent {
                    kind: "thought_delta",
                    text: r.to_string(),
                });
            }
        }
        if let Some(c) = delta.get("content").and_then(Value::as_str) {
            if !c.is_empty() {
                let (th, tx) = splitter.push(c);
                if !th.is_empty() {
                    thought_acc.push_str(&th);
                    on_event(HttpStreamEvent {
                        kind: "thought_delta",
                        text: th,
                    });
                }
                if !tx.is_empty() {
                    text_acc.push_str(&tx);
                    on_event(HttpStreamEvent {
                        kind: "text_delta",
                        text: tx,
                    });
                }
            }
        }
    } else if let Some(msg_content) = choice
        .get("message")
        .and_then(|m| m.get("content"))
        .and_then(Value::as_str)
    {
        let (th, tx) = splitter.push(msg_content);
        if !th.is_empty() {
            thought_acc.push_str(&th);
            on_event(HttpStreamEvent {
                kind: "thought_delta",
                text: th,
            });
        }
        if !tx.is_empty() {
            text_acc.push_str(&tx);
            on_event(HttpStreamEvent {
                kind: "text_delta",
                text: tx,
            });
        }
    }
    Ok(())
}

fn process_anthropic_sse_data(
    event_name: &str,
    data: &str,
    thought_acc: &mut String,
    text_acc: &mut String,
    on_event: &mut dyn FnMut(HttpStreamEvent),
) -> Result<(), RlaError> {
    let Ok(val) = serde_json::from_str::<Value>(data) else {
        return Ok(());
    };
    if event_name == "error" || val.get("type").and_then(Value::as_str) == Some("error") {
        let err_msg = val
            .get("error")
            .and_then(|e| e.get("message").or(Some(e)))
            .and_then(Value::as_str)
            .unwrap_or("Anthropic SSE error");
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("模型接口返回错误：{}", scrub_sensitive_text(err_msg)),
            "检查网关状态、模型名称与 Token。",
        ));
    }
    if event_name == "content_block_delta"
        || val.get("type").and_then(Value::as_str) == Some("content_block_delta")
    {
        if let Some(delta) = val.get("delta") {
            let dtype = delta.get("type").and_then(Value::as_str).unwrap_or("");
            if dtype == "thinking_delta" {
                if let Some(th) = delta.get("thinking").and_then(Value::as_str) {
                    if !th.is_empty() {
                        thought_acc.push_str(th);
                        on_event(HttpStreamEvent {
                            kind: "thought_delta",
                            text: th.to_string(),
                        });
                    }
                }
            } else if dtype == "text_delta" {
                if let Some(tx) = delta.get("text").and_then(Value::as_str) {
                    if !tx.is_empty() {
                        text_acc.push_str(tx);
                        on_event(HttpStreamEvent {
                            kind: "text_delta",
                            text: tx.to_string(),
                        });
                    }
                }
            }
        }
    }
    Ok(())
}

fn process_ollama_ndjson_line(
    line: &str,
    splitter: &mut ThinkTagSplitter,
    thought_acc: &mut String,
    text_acc: &mut String,
    on_event: &mut dyn FnMut(HttpStreamEvent),
) -> Result<(), RlaError> {
    let Ok(val) = serde_json::from_str::<Value>(line) else {
        return Ok(());
    };
    if let Some(err_msg) = val.get("error").and_then(Value::as_str) {
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("Ollama 返回错误：{}", scrub_sensitive_text(err_msg)),
            "确认 Ollama 已启动并拉取对应模型。",
        ));
    }
    if let Some(msg) = val.get("message") {
        if let Some(th) = msg.get("thinking").and_then(Value::as_str) {
            if !th.is_empty() {
                thought_acc.push_str(th);
                on_event(HttpStreamEvent {
                    kind: "thought_delta",
                    text: th.to_string(),
                });
            }
        }
        if let Some(c) = msg.get("content").and_then(Value::as_str) {
            if !c.is_empty() {
                let (th, tx) = splitter.push(c);
                if !th.is_empty() {
                    thought_acc.push_str(&th);
                    on_event(HttpStreamEvent {
                        kind: "thought_delta",
                        text: th,
                    });
                }
                if !tx.is_empty() {
                    text_acc.push_str(&tx);
                    on_event(HttpStreamEvent {
                        kind: "text_delta",
                        text: tx,
                    });
                }
            }
        }
    }
    Ok(())
}

fn run_stream_attempt(
    req: &HttpChatStreamRequest<'_>,
    url: &str,
    is_ollama: bool,
    is_anthropic: bool,
    use_anthropic_cache_control: bool,
    cancel_registry: &HttpStreamCancelRegistry,
    on_event: &mut dyn FnMut(HttpStreamEvent),
) -> Result<HttpChatStreamResult, RlaError> {
    let model = req.model_id.trim();
    let curl = resolve_executable("curl").ok_or_else(|| {
        RlaError::new(
            ErrorCode::NotFound,
            "系统未检测到 curl 可执行文件，无法调用 HTTP 模型接口",
            "请确认系统 curl 可用。",
        )
    })?;

    let body_json = build_stream_payload(
        model,
        req.system_prompt,
        req.messages,
        is_ollama,
        is_anthropic,
        use_anthropic_cache_control,
    );
    let temp_dir = std::env::temp_dir();
    let req_id = format!(
        "rla-stream-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos()
    );
    let body_path = temp_dir.join(format!("{req_id}.json"));
    let payload = serde_json::to_vec(&body_json).map_err(|e| {
        RlaError::new(
            ErrorCode::InvalidInput,
            format!("序列化模型请求失败：{e}"),
            "重试请求。",
        )
    })?;
    std::fs::write(&body_path, &payload).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("创建临时请求载荷失败：{e}"),
            "检查系统临时目录写权限。",
        )
    })?;

    let mut cfg_lines = vec![
        format!("url = \"{}\"", sanitize_curl_val(url)),
        "request = \"POST\"".to_string(),
        "header = \"Content-Type: application/json\"".to_string(),
        format!(
            "header = \"Accept: {}\"",
            if is_ollama {
                "application/x-ndjson, application/json"
            } else {
                "text/event-stream, application/json"
            }
        ),
    ];
    if url.to_ascii_lowercase().starts_with("https://") {
        if let Some(proxy) = detect_system_proxy() {
            cfg_lines.push(format!("proxy = \"{}\"", sanitize_curl_val(&proxy)));
            cfg_lines.push("noproxy = \"127.0.0.1,localhost,::1\"".to_string());
        }
    }
    if let Some(k) = req.api_key.map(str::trim).filter(|s| !s.is_empty()) {
        let clean_k = sanitize_curl_val(k);
        if is_anthropic {
            cfg_lines.push(format!("header = \"x-api-key: {clean_k}\""));
            cfg_lines.push("header = \"anthropic-version: 2023-06-01\"".to_string());
        } else {
            cfg_lines.push(format!("header = \"Authorization: Bearer {clean_k}\""));
        }
    }

    let args = vec![
        "--silent".to_string(),
        "--show-error".to_string(),
        "--no-buffer".to_string(),
        "-N".to_string(),
        "--fail-with-body".to_string(),
        "--max-time".to_string(),
        "300".to_string(),
        "--data-binary".to_string(),
        format!("@{}", body_path.display()),
        "-K".to_string(),
        "-".to_string(),
    ];

    let attempt_res = (|| -> Result<HttpChatStreamResult, RlaError> {
        let mut cmd = build_background_command(&curl, &args);
        cmd.stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        let mut child = cmd.spawn().map_err(|e| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("启动 curl 流式请求失败：{e}"),
                "检查系统环境与网络连接。",
            )
        })?;
        let pid = child.id();
        cancel_registry.register(req.turn_id, pid);

        if let Some(mut stdin) = child.stdin.take() {
            let cfg_blob = cfg_lines.join("\n") + "\n";
            let _ = stdin.write_all(cfg_blob.as_bytes());
        }

        let stderr_handle = child.stderr.take().map(|mut err_stream| {
            std::thread::spawn(move || {
                let mut buf = String::new();
                let _ = err_stream.read_to_string(&mut buf);
                buf
            })
        });

        let mut text_acc = String::new();
        let mut thought_acc = String::new();
        let mut raw_non_sse = String::new();
        let mut current_sse_event = String::new();
        let mut saw_sse_data = false;
        let mut splitter = ThinkTagSplitter::new();
        let mut stream_err: Option<RlaError> = None;

        if let Some(stdout) = child.stdout.take() {
            let mut reader = BufReader::new(stdout);
            let mut line = String::new();
            loop {
                line.clear();
                match reader.read_line(&mut line) {
                    Ok(0) => break,
                    Ok(_) => {
                        let trimmed = line.trim_end_matches(&['\r', '\n'][..]);
                        if is_ollama {
                            if !trimmed.trim().is_empty() {
                                if raw_non_sse.len() < 32 * 1024 {
                                    raw_non_sse.push_str(trimmed);
                                    raw_non_sse.push('\n');
                                }
                                if let Err(e) = process_ollama_ndjson_line(
                                    trimmed.trim(),
                                    &mut splitter,
                                    &mut thought_acc,
                                    &mut text_acc,
                                    on_event,
                                ) {
                                    stream_err = Some(e);
                                    break;
                                }
                            }
                            continue;
                        }

                        if trimmed.is_empty() {
                            current_sse_event.clear();
                            continue;
                        }
                        if let Some(ev_name) = trimmed.strip_prefix("event:") {
                            current_sse_event = ev_name.trim().to_string();
                            saw_sse_data = true;
                            continue;
                        }
                        if let Some(data_raw) = trimmed.strip_prefix("data:") {
                            saw_sse_data = true;
                            let data = data_raw.trim();
                            if data == "[DONE]" {
                                continue;
                            }
                            let parse_res = if is_anthropic {
                                process_anthropic_sse_data(
                                    &current_sse_event,
                                    data,
                                    &mut thought_acc,
                                    &mut text_acc,
                                    on_event,
                                )
                            } else {
                                process_openai_sse_data(
                                    data,
                                    &mut splitter,
                                    &mut thought_acc,
                                    &mut text_acc,
                                    on_event,
                                )
                            };
                            if let Err(e) = parse_res {
                                stream_err = Some(e);
                                break;
                            }
                            continue;
                        }
                        if !saw_sse_data && raw_non_sse.len() < 64 * 1024 {
                            raw_non_sse.push_str(trimmed);
                            raw_non_sse.push('\n');
                        }
                    }
                    Err(_) => break,
                }
            }
        }

        let status = child.wait().ok();
        cancel_registry.unregister(req.turn_id);
        let stderr_s = stderr_handle
            .and_then(|h| h.join().ok())
            .unwrap_or_default();

        if cancel_registry.take_cancelled(req.turn_id) {
            on_event(HttpStreamEvent {
                kind: "cancelled",
                text: "已手动停止".to_string(),
            });
            return Ok(HttpChatStreamResult {
                text: text_acc.trim().to_string(),
                thought_summary: thought_acc.trim().to_string(),
                model_id: model.to_string(),
                cancelled: true,
            });
        }

        if let Some(e) = stream_err {
            return Err(e);
        }

        let (rem_th, rem_tx) = splitter.flush();
        if !rem_th.is_empty() {
            thought_acc.push_str(&rem_th);
            on_event(HttpStreamEvent {
                kind: "thought_delta",
                text: rem_th,
            });
        }
        if !rem_tx.is_empty() {
            text_acc.push_str(&rem_tx);
            on_event(HttpStreamEvent {
                kind: "text_delta",
                text: rem_tx,
            });
        }

        let exit_ok = status.map(|s| s.success()).unwrap_or(false);
        if !exit_ok {
            let snippet = scrub_sensitive_text(if !raw_non_sse.trim().is_empty() {
                raw_non_sse.trim()
            } else {
                stderr_s.trim()
            });
            let short: String = snippet.chars().take(280).collect();
            SessionDiagnostics::global().record("gateway", "error", "HTTP 流式调用失败", Some(&short));
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("模型接口调用失败：{short}"),
                "请确认网关/服务已启动、模型 ID 有效且 Token 正确。",
            ));
        }

        // Fallback: some local gateways ignore `stream: true` and return a single JSON object.
        if text_acc.trim().is_empty() && !raw_non_sse.trim().is_empty() {
            if let Ok(parsed) = serde_json::from_str::<Value>(raw_non_sse.trim()) {
                let extracted = extract_chat_response_text(&parsed, is_ollama, is_anthropic)?;
                let (th, tx) = {
                    let mut sp = ThinkTagSplitter::new();
                    let (a, b) = sp.push(&extracted);
                    let (c, d) = sp.flush();
                    (format!("{a}{c}"), format!("{b}{d}"))
                };
                if !th.is_empty() {
                    thought_acc.push_str(&th);
                    on_event(HttpStreamEvent {
                        kind: "thought_delta",
                        text: th,
                    });
                }
                if !tx.is_empty() {
                    text_acc.push_str(&tx);
                    on_event(HttpStreamEvent {
                        kind: "text_delta",
                        text: tx,
                    });
                }
            }
        }

        if text_acc.trim().is_empty() && thought_acc.trim().is_empty() {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "模型接口未返回有效文本内容",
                "检查端点协议是否与配置匹配（OpenAI 兼容 / Anthropic / Ollama）。",
            ));
        }

        on_event(HttpStreamEvent {
            kind: "done",
            text: String::new(),
        });

        Ok(HttpChatStreamResult {
            text: text_acc.trim().to_string(),
            thought_summary: thought_acc.trim().to_string(),
            model_id: model.to_string(),
            cancelled: false,
        })
    })();

    let _ = std::fs::remove_file(&body_path);
    attempt_res
}

pub fn invoke_http_chat_stream(
    req: &HttpChatStreamRequest<'_>,
    cancel_registry: &HttpStreamCancelRegistry,
    on_event: &mut dyn FnMut(HttpStreamEvent),
) -> Result<HttpChatStreamResult, RlaError> {
    let is_ollama = req.protocol == "ollama" || (req.mode == "local" && req.local_engine == "ollama");
    let is_anthropic = req.protocol == "anthropic";
    let url = build_chat_url(req.base_url, req.mode, req.local_engine, req.protocol)?;
    if req.model_id.trim().is_empty() {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "模型名称不能为空",
            "请在「设置 · AI」或对话浮层选择/填写模型 ID。",
        ));
    }

    let first = run_stream_attempt(
        req,
        &url,
        is_ollama,
        is_anthropic,
        is_anthropic,
        cancel_registry,
        on_event,
    );

    if let Err(ref err) = first {
        let low = err.message.to_ascii_lowercase();
        if is_anthropic && (low.contains("cache_control") || low.contains("extra inputs")) {
            return run_stream_attempt(
                req,
                &url,
                false,
                true,
                false,
                cancel_registry,
                on_event,
            );
        }
    }

    first
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_insecure_non_loopback_chat_endpoint() {
        let err = build_chat_url("http://example.com/v1", "custom", "", "openai").unwrap_err();
        assert_eq!(err.code, ErrorCode::InvalidInput);
        assert!(build_chat_url("http://127.0.0.1:11434", "local", "ollama", "openai")
            .unwrap()
            .ends_with("/api/chat"));
        assert!(build_chat_url("http://127.0.0.1:3425/v1", "gateway", "", "openai")
            .unwrap()
            .ends_with("/v1/chat/completions"));
        assert!(build_chat_url("http://127.0.0.1:15721", "gateway", "", "anthropic")
            .unwrap()
            .ends_with("/v1/messages"));
        assert!(build_chat_url("https://api.openai.com/v1", "custom", "", "openai")
            .unwrap()
            .ends_with("/v1/chat/completions"));
        assert!(build_chat_url("https://api.anthropic.com", "custom", "", "anthropic")
            .unwrap()
            .ends_with("/v1/messages"));
    }

    #[test]
    fn extracts_text_from_openai_anthropic_and_ollama_payloads() {
        let oa = json!({"choices":[{"message":{"content":"hello openai"}}]});
        assert_eq!(extract_chat_response_text(&oa, false, false).unwrap(), "hello openai");
        let ant = json!({"content":[{"type":"text","text":"hello anthropic"}]});
        assert_eq!(extract_chat_response_text(&ant, false, true).unwrap(), "hello anthropic");
        let ol = json!({"message":{"content":"hello ollama"}});
        assert_eq!(extract_chat_response_text(&ol, true, false).unwrap(), "hello ollama");
    }

    #[test]
    fn splits_think_tags_across_chunk_boundaries() {
        let mut sp = ThinkTagSplitter::new();
        let (th1, tx1) = sp.push("先分析<thi");
        assert_eq!(th1, "");
        assert_eq!(tx1, "先分析");
        let (th2, tx2) = sp.push("nk>内部推理</th");
        assert_eq!(th2, "内部推理");
        assert_eq!(tx2, "");
        let (th3, tx3) = sp.push("ink>最终答案");
        assert_eq!(th3, "");
        assert_eq!(tx3, "最终答案");
        let (th4, tx4) = sp.flush();
        assert_eq!(th4, "");
        assert_eq!(tx4, "");
    }

    #[test]
    fn parses_openai_anthropic_and_ollama_streaming_deltas() {
        let mut sp = ThinkTagSplitter::new();
        let mut th = String::new();
        let mut tx = String::new();
        let mut events = Vec::new();
        process_openai_sse_data(
            r#"{"choices":[{"delta":{"reasoning_content":"step1 "}}]}"#,
            &mut sp,
            &mut th,
            &mut tx,
            &mut |e| events.push(e.kind),
        )
        .unwrap();
        process_openai_sse_data(
            r#"{"choices":[{"delta":{"content":"answer"}}]}"#,
            &mut sp,
            &mut th,
            &mut tx,
            &mut |e| events.push(e.kind),
        )
        .unwrap();
        assert_eq!(th, "step1 ");
        assert_eq!(tx, "answer");
        assert_eq!(events, vec!["thought_delta", "text_delta"]);

        let mut ant_th = String::new();
        let mut ant_tx = String::new();
        process_anthropic_sse_data(
            "content_block_delta",
            r#"{"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"hm"}}"#,
            &mut ant_th,
            &mut ant_tx,
            &mut |_| {},
        )
        .unwrap();
        process_anthropic_sse_data(
            "content_block_delta",
            r#"{"type":"content_block_delta","delta":{"type":"text_delta","text":"ok"}}"#,
            &mut ant_th,
            &mut ant_tx,
            &mut |_| {},
        )
        .unwrap();
        assert_eq!(ant_th, "hm");
        assert_eq!(ant_tx, "ok");

        let mut ol_sp = ThinkTagSplitter::new();
        let mut ol_th = String::new();
        let mut ol_tx = String::new();
        process_ollama_ndjson_line(
            r#"{"message":{"thinking":"t","content":"hello"}}"#,
            &mut ol_sp,
            &mut ol_th,
            &mut ol_tx,
            &mut |_| {},
        )
        .unwrap();
        assert_eq!(ol_th, "t");
        assert_eq!(ol_tx, "hello");
    }

    #[test]
    fn builds_multimodal_payload_for_openai_anthropic_and_ollama() {
        let img = "data:image/jpeg;base64,AAECAw==".to_string();
        let msgs = vec![ChatTurnMessage {
            role: "user".to_string(),
            content: "解读图中曲线".to_string(),
            image_data_url: Some(img),
        }];
        let oa = build_stream_payload("gpt-4.1-mini", "sys", &msgs, false, false, false);
        assert_eq!(oa["messages"][1]["content"][1]["type"], "image_url");

        let long_sys = "x".repeat(ANTHROPIC_CACHE_THRESHOLD_CHARS + 10);
        let ant = build_stream_payload("claude-sonnet-4-5", &long_sys, &msgs, false, true, true);
        assert_eq!(ant["system"][0]["cache_control"]["type"], "ephemeral");
        assert_eq!(ant["messages"][0]["content"][0]["type"], "image");

        let ol = build_stream_payload("llava", "sys", &msgs, true, false, false);
        assert_eq!(ol["messages"][1]["images"][0], "AAECAw==");
    }
}
