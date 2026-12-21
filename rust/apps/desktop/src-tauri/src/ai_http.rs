//! Lightweight HTTP chat-completion client using system `curl -K -` (zero new Cargo deps).
//!
//! Strictly enforces HTTPS or loopback HTTP (`127.0.0.1` / `localhost`) and passes bearer
//! credentials exclusively via stdin config (`-K -`), never on the process command line.

use std::io::Write;
use std::process::Stdio;

use rla_domain::{ErrorCode, RlaError};
use serde_json::{json, Value};

use crate::diagnostics::{scrub_sensitive_text, SessionDiagnostics};
use crate::proc_util::{build_background_command, detect_system_proxy, resolve_executable};

#[derive(Debug, Clone)]
pub struct HttpChatResult {
    pub text: String,
    pub model_id: String,
}

fn validate_endpoint(raw_url: &str) -> Result<String, RlaError> {
    let trimmed = raw_url.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "模型接口地址不能为空",
            "请在「设置 · Agent」填写有效的 Base URL。",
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

fn build_chat_url(base_url: &str, mode: &str, local_engine: &str, protocol: &str) -> Result<String, RlaError> {
    let clean = validate_endpoint(base_url)?;
    let low = clean.to_ascii_lowercase();
    if mode == "local" && local_engine == "ollama" {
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

fn extract_chat_response_text(val: &Value, is_ollama: bool, is_anthropic: bool) -> Result<String, RlaError> {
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

#[derive(Debug, Clone)]
pub struct HttpChatRequest<'a> {
    pub mode: &'a str,
    pub local_engine: &'a str,
    pub protocol: &'a str,
    pub base_url: &'a str,
    pub model_id: &'a str,
    pub api_key: Option<&'a str>,
    pub system_prompt: &'a str,
    pub user_prompt: &'a str,
}

pub fn invoke_http_chat_completion(req: &HttpChatRequest<'_>) -> Result<HttpChatResult, RlaError> {
    let diag = SessionDiagnostics::global();
    let is_ollama = req.mode == "local" && req.local_engine == "ollama";
    let is_anthropic = req.mode == "custom" && req.protocol == "anthropic";
    let url = build_chat_url(req.base_url, req.mode, req.local_engine, req.protocol)?;
    let model = req.model_id.trim();
    let api_key = req.api_key;
    let system_prompt = req.system_prompt;
    let user_prompt = req.user_prompt;
    if model.is_empty() {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "模型名称不能为空",
            "请在「设置 · Agent」选择或填写模型 ID。",
        ));
    }

    let curl = resolve_executable("curl").ok_or_else(|| {
        RlaError::new(
            ErrorCode::NotFound,
            "系统未检测到 curl 可执行文件，无法调用 HTTP 模型接口",
            "请确认系统 curl 可用或改用 ACP 接入模式。",
        )
    })?;

    let body_json = if is_ollama {
        json!({
            "model": model,
            "stream": false,
            "messages": [
                { "role": "system", "content": system_prompt },
                { "role": "user", "content": user_prompt }
            ]
        })
    } else if is_anthropic {
        json!({
            "model": model,
            "max_tokens": 2048,
            "system": system_prompt,
            "messages": [
                { "role": "user", "content": user_prompt }
            ]
        })
    } else {
        json!({
            "model": model,
            "temperature": 0.2,
            "messages": [
                { "role": "system", "content": system_prompt },
                { "role": "user", "content": user_prompt }
            ]
        })
    };

    let temp_dir = std::env::temp_dir();
    let req_id = format!(
        "rla-chat-{}-{}",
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
        format!("url = \"{}\"", sanitize_curl_val(&url)),
        "request = \"POST\"".to_string(),
        "header = \"Content-Type: application/json\"".to_string(),
        "header = \"Accept: application/json\"".to_string(),
    ];
    if url.to_ascii_lowercase().starts_with("https://") {
        if let Some(proxy) = detect_system_proxy() {
            cfg_lines.push(format!("proxy = \"{}\"", sanitize_curl_val(&proxy)));
            cfg_lines.push("noproxy = \"127.0.0.1,localhost,::1\"".to_string());
        }
    }
    if let Some(k) = api_key.map(str::trim).filter(|s| !s.is_empty()) {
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
        "--fail-with-body".to_string(),
        "--max-time".to_string(),
        "90".to_string(),
        "--data-binary".to_string(),
        format!("@{}", body_path.display()),
        "-K".to_string(),
        "-".to_string(),
    ];

    let call_res = (|| -> Result<HttpChatResult, RlaError> {
        let mut cmd = build_background_command(&curl, &args);
        cmd.stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        let mut child = cmd.spawn().map_err(|e| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("启动 curl 调用模型接口失败：{e}"),
                "检查系统环境与网络连接。",
            )
        })?;
        if let Some(mut stdin) = child.stdin.take() {
            let cfg_blob = cfg_lines.join("\n") + "\n";
            let _ = stdin.write_all(cfg_blob.as_bytes());
        }
        let out = child.wait_with_output().map_err(|e| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("等待模型接口响应失败：{e}"),
                "重试请求或检查网络代理。",
            )
        })?;
        let stdout_s = String::from_utf8_lossy(&out.stdout).to_string();
        let stderr_s = String::from_utf8_lossy(&out.stderr).to_string();
        if !out.status.success() {
            let snippet = scrub_sensitive_text(if !stdout_s.trim().is_empty() {
                stdout_s.trim()
            } else {
                stderr_s.trim()
            });
            let short: String = snippet.chars().take(240).collect();
            diag.record("acp", "error", "HTTP 模型归类调用失败", Some(&short));
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("模型接口调用失败：{short}"),
                "请确认服务已启动、API Key 已正确保存或切换为 ACP 模式。",
            ));
        }
        let parsed: Value = serde_json::from_str(&stdout_s).map_err(|e| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("解析模型接口 JSON 失败：{e}"),
                "确认接口返回标准 OpenAI / Anthropic / Ollama JSON。",
            )
        })?;
        let text = extract_chat_response_text(&parsed, is_ollama, is_anthropic)?;
        Ok(HttpChatResult {
            text,
            model_id: model.to_string(),
        })
    })();

    let _ = std::fs::remove_file(&body_path);
    call_res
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
}
