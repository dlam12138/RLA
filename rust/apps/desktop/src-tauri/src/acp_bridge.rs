//! Ephemeral loopback-only OpenAI-compatible HTTP bridge forwarding `pdf2zh_next`
//! translation chunks to an isolated `AcpBridgeSession`.
//!
//! Uses only Rust `std::net` + existing `serde_json`; enforces loopback binding,
//! constant-time per-run bearer token authentication, `Connection: close`, and
//! deterministic subprocess teardown on drop.

use std::collections::hash_map::RandomState;
use std::hash::{BuildHasher, Hasher};
use std::io::{self, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use rla_domain::{compute_sha256_hex, ErrorCode, RlaError};
use serde_json::{json, Value};

use crate::acp::AcpBridgeSession;
use crate::diagnostics::SessionDiagnostics;

const MAX_HEADER_BYTES: usize = 32 * 1024;
const MAX_BODY_BYTES: usize = 2 * 1024 * 1024;
const TRANSLATION_SYSTEM_GUARD: &str = "你是科研论文保版面翻译引擎。严格遵循下方翻译指令，仅输出译文正文，完整保留所有 {v0}、{v1} 等公式与变量占位符；严禁调用任何工具、严禁读写文件、严禁输出多余解释或前后缀。";

#[derive(Debug, Clone)]
pub struct AcpBridgeEndpoint {
    pub base_url: String,
    pub bearer_token: String,
    pub model_tag: String,
}

pub struct AcpTranslationBridge {
    pub endpoint: AcpBridgeEndpoint,
    shutdown: Arc<AtomicBool>,
    worker: Option<thread::JoinHandle<()>>,
}

fn generate_ephemeral_token() -> String {
    let mut seed = String::with_capacity(160);
    for i in 0..4u64 {
        let mut h = RandomState::new().build_hasher();
        h.write_u64(i);
        seed.push_str(&format!("{:016x}", h.finish()));
    }
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    seed.push_str(&format!(":{nanos}:{}", std::process::id()));
    compute_sha256_hex(seed.as_bytes())
}

fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    let mut diff = 0u8;
    for (x, y) in a.iter().zip(b.iter()) {
        diff |= x ^ y;
    }
    diff == 0
}

fn decode_chunked_body(raw: &[u8]) -> Result<Vec<u8>, &'static str> {
    let mut out = Vec::new();
    let mut pos = 0usize;
    while pos < raw.len() {
        let Some(crlf_rel) = raw[pos..].windows(2).position(|w| w == b"\r\n") else {
            return Err("incomplete chunk size");
        };
        let size_line = std::str::from_utf8(&raw[pos..pos + crlf_rel])
            .map_err(|_| "invalid chunk size utf8")?;
        let hex_part = size_line.split(';').next().unwrap_or("").trim();
        let chunk_len =
            usize::from_str_radix(hex_part, 16).map_err(|_| "invalid chunk hex size")?;
        pos += crlf_rel + 2;
        if chunk_len == 0 {
            return Ok(out);
        }
        if out.len().saturating_add(chunk_len) > MAX_BODY_BYTES {
            return Err("chunked body exceeds limit");
        }
        if pos.saturating_add(chunk_len) > raw.len() {
            return Err("truncated chunk payload");
        }
        out.extend_from_slice(&raw[pos..pos + chunk_len]);
        pos += chunk_len;
        if raw.get(pos..pos + 2) == Some(b"\r\n") {
            pos += 2;
        }
    }
    Err("missing terminating chunk")
}

struct ParsedHttpRequest {
    method: String,
    path: String,
    auth_header: Option<String>,
    body: Vec<u8>,
}

fn read_http_request(stream: &mut TcpStream) -> Result<ParsedHttpRequest, &'static str> {
    let _ = stream.set_read_timeout(Some(Duration::from_secs(15)));
    let mut buf = Vec::with_capacity(4096);
    let mut chunk = [0u8; 4096];

    let header_end = loop {
        if let Some(pos) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
            break pos + 4;
        }
        if buf.len() >= MAX_HEADER_BYTES {
            return Err("headers too large");
        }
        match stream.read(&mut chunk) {
            Ok(0) => return Err("eof before headers"),
            Ok(n) => buf.extend_from_slice(&chunk[..n]),
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                thread::sleep(Duration::from_millis(10));
            }
            Err(_) => return Err("read header failed"),
        }
    };

    let head_str = std::str::from_utf8(&buf[..header_end - 4]).map_err(|_| "invalid header utf8")?;
    let mut lines = head_str.split("\r\n");
    let req_line = lines.next().ok_or("missing request line")?;
    let mut req_parts = req_line.split_whitespace();
    let method = req_parts.next().ok_or("missing method")?.to_ascii_uppercase();
    let full_target = req_parts.next().ok_or("missing target")?;
    let path = full_target
        .split('?')
        .next()
        .unwrap_or(full_target)
        .to_string();

    let mut content_length: Option<usize> = None;
    let mut is_chunked = false;
    let mut auth_header = None;

    for line in lines {
        let Some((k, v)) = line.split_once(':') else {
            continue;
        };
        let key = k.trim().to_ascii_lowercase();
        let val = v.trim();
        if key == "content-length" {
            if let Ok(n) = val.parse::<usize>() {
                if n > MAX_BODY_BYTES {
                    return Err("body too large");
                }
                content_length = Some(n);
            }
        } else if key == "transfer-encoding" && val.to_ascii_lowercase().contains("chunked") {
            is_chunked = true;
        } else if key == "authorization" {
            auth_header = Some(val.to_string());
        }
    }

    let mut body_buf = buf[header_end..].to_vec();
    if is_chunked {
        loop {
            if body_buf.windows(5).any(|w| w == b"0\r\n\r\n") {
                break;
            }
            if body_buf.len() >= MAX_BODY_BYTES {
                return Err("chunked body too large");
            }
            match stream.read(&mut chunk) {
                Ok(0) => break,
                Ok(n) => body_buf.extend_from_slice(&chunk[..n]),
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                    thread::sleep(Duration::from_millis(10));
                }
                Err(_) => return Err("read chunked body failed"),
            }
        }
        let decoded = decode_chunked_body(&body_buf)?;
        return Ok(ParsedHttpRequest {
            method,
            path,
            auth_header,
            body: decoded,
        });
    }

    let target_len = content_length.unwrap_or(0);
    while body_buf.len() < target_len {
        match stream.read(&mut chunk) {
            Ok(0) => return Err("eof before body complete"),
            Ok(n) => {
                let need = target_len - body_buf.len();
                body_buf.extend_from_slice(&chunk[..n.min(need)]);
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                thread::sleep(Duration::from_millis(10));
            }
            Err(_) => return Err("read body failed"),
        }
    }
    body_buf.truncate(target_len);

    Ok(ParsedHttpRequest {
        method,
        path,
        auth_header,
        body: body_buf,
    })
}

fn write_json_response(stream: &mut TcpStream, status_line: &str, payload: &Value) {
    let body = serde_json::to_vec(payload).unwrap_or_else(|_| b"{}".to_vec());
    let header = format!(
        "HTTP/1.1 {status_line}\r\n\
         Content-Type: application/json; charset=utf-8\r\n\
         Content-Length: {}\r\n\
         Connection: close\r\n\r\n",
        body.len()
    );
    let _ = stream.set_write_timeout(Some(Duration::from_secs(10)));
    let _ = stream.write_all(header.as_bytes());
    let _ = stream.write_all(&body);
    let _ = stream.flush();
}

fn extract_prompt_from_messages(val: &Value) -> Result<String, &'static str> {
    let Some(msgs) = val.get("messages").and_then(Value::as_array) else {
        return Err("missing messages array");
    };
    let mut parts = Vec::with_capacity(msgs.len() + 1);
    parts.push(TRANSLATION_SYSTEM_GUARD.to_string());
    for msg in msgs {
        let role = msg.get("role").and_then(Value::as_str).unwrap_or("user");
        let content_text = match msg.get("content") {
            Some(Value::String(s)) => s.clone(),
            Some(Value::Array(arr)) => arr
                .iter()
                .filter_map(|item| item.get("text").and_then(Value::as_str))
                .collect::<Vec<_>>()
                .join("\n"),
            _ => String::new(),
        };
        if !content_text.trim().is_empty() {
            if role.eq_ignore_ascii_case("system") {
                parts.push(format!("### 翻译指令\n{}", content_text.trim()));
            } else {
                parts.push(content_text.trim().to_string());
            }
        }
    }
    Ok(parts.join("\n\n"))
}

impl AcpTranslationBridge {
    pub fn start<F>(
        command_str: &str,
        workspace_dir: &Path,
        app_config_dir: Option<&Path>,
        preferred_model: &str,
        cancel_flag: Arc<AtomicBool>,
        mut on_chunk_progress: F,
    ) -> Result<Self, RlaError>
    where
        F: FnMut(u32, u64) + Send + 'static,
    {
        // Fail fast before launching pdf2zh_next layout parsing
        let acp_session =
            AcpBridgeSession::connect(command_str, workspace_dir, app_config_dir, preferred_model)?;
        let agent_name = acp_session.agent_name().to_string();
        Self::start_with_session(acp_session, agent_name, preferred_model, cancel_flag, move |n, s| {
            on_chunk_progress(n, s);
        })
    }

    fn start_with_session<F>(
        mut acp_session: AcpBridgeSession,
        agent_name: String,
        preferred_model: &str,
        cancel_flag: Arc<AtomicBool>,
        mut on_chunk_progress: F,
    ) -> Result<Self, RlaError>
    where
        F: FnMut(u32, u64) + Send + 'static,
    {
        let listener = match TcpListener::bind(("127.0.0.1", 0)) {
            Ok(l) => l,
            Err(e) => {
                acp_session.close_gracefully();
                return Err(RlaError::new(
                    ErrorCode::IoError,
                    format!("绑定本地 ACP 翻译桥接端口失败：{e}"),
                    "请检查本机回环网络限制。",
                ));
            }
        };
        if let Err(e) = listener.set_nonblocking(true) {
            acp_session.close_gracefully();
            return Err(RlaError::new(
                ErrorCode::IoError,
                format!("设置 ACP 桥接非阻塞模式失败：{e}"),
                "重试启动翻译。",
            ));
        }
        let port = match listener.local_addr() {
            Ok(addr) => addr.port(),
            Err(e) => {
                acp_session.close_gracefully();
                return Err(RlaError::new(
                    ErrorCode::IoError,
                    format!("读取 ACP 桥接监听地址失败：{e}"),
                    "重试启动翻译。",
                ));
            }
        };

        let token = generate_ephemeral_token();
        let expected_auth = format!("Bearer {token}");
        let model_tag = if preferred_model.trim().is_empty() {
            "acp-bridge".to_string()
        } else {
            preferred_model.trim().to_string()
        };
        let endpoint = AcpBridgeEndpoint {
            base_url: format!("http://127.0.0.1:{port}/v1"),
            bearer_token: token,
            model_tag: model_tag.clone(),
        };

        let shutdown = Arc::new(AtomicBool::new(false));
        let shutdown_bg = shutdown.clone();
        let started_at = Instant::now();

        SessionDiagnostics::global().record(
            "translator",
            "info",
            format!("已启动本地回环 ACP 翻译桥接（{agent_name} · 127.0.0.1:{port}）"),
            None,
        );

        let worker = thread::spawn(move || {
            let mut translated_chunks: u32 = 0;
            while !shutdown_bg.load(Ordering::Relaxed) && !cancel_flag.load(Ordering::Relaxed) {
                match listener.accept() {
                    Ok((mut stream, peer)) => {
                        if !peer.ip().is_loopback() {
                            write_json_response(
                                &mut stream,
                                "403 Forbidden",
                                &json!({ "error": { "message": "Loopback only", "type": "auth_error" } }),
                            );
                            continue;
                        }
                        let req = match read_http_request(&mut stream) {
                            Ok(r) => r,
                            Err(msg) => {
                                write_json_response(
                                    &mut stream,
                                    "400 Bad Request",
                                    &json!({ "error": { "message": msg, "type": "invalid_request_error" } }),
                                );
                                continue;
                            }
                        };
                        let auth_ok = req.auth_header.as_deref().is_some_and(|hdr| {
                            constant_time_eq(hdr.as_bytes(), expected_auth.as_bytes())
                        });
                        if !auth_ok {
                            write_json_response(
                                &mut stream,
                                "401 Unauthorized",
                                &json!({ "error": { "message": "Unauthorized bridge token", "type": "auth_error" } }),
                            );
                            continue;
                        }

                        if req.method == "GET" && req.path == "/v1/models" {
                            write_json_response(
                                &mut stream,
                                "200 OK",
                                &json!({
                                    "object": "list",
                                    "data": [{ "id": model_tag, "object": "model", "owned_by": "rla-acp-bridge" }]
                                }),
                            );
                            continue;
                        }

                        if req.method != "POST" || req.path != "/v1/chat/completions" {
                            write_json_response(
                                &mut stream,
                                "404 Not Found",
                                &json!({ "error": { "message": "Not found", "type": "invalid_request_error" } }),
                            );
                            continue;
                        }

                        let body_json: Value = match serde_json::from_slice(&req.body) {
                            Ok(v) => v,
                            Err(_) => {
                                write_json_response(
                                    &mut stream,
                                    "400 Bad Request",
                                    &json!({ "error": { "message": "Invalid JSON body", "type": "invalid_request_error" } }),
                                );
                                continue;
                            }
                        };

                        let prompt = match extract_prompt_from_messages(&body_json) {
                            Ok(p) => p,
                            Err(msg) => {
                                write_json_response(
                                    &mut stream,
                                    "400 Bad Request",
                                    &json!({ "error": { "message": msg, "type": "invalid_request_error" } }),
                                );
                                continue;
                            }
                        };

                        match acp_session.translate_prompt(&prompt, Some(&cancel_flag)) {
                            Ok(translated_text) => {
                                translated_chunks += 1;
                                let elapsed_secs = started_at.elapsed().as_secs();
                                on_chunk_progress(translated_chunks, elapsed_secs);
                                let prompt_chars = prompt.chars().count();
                                let out_chars = translated_text.chars().count();
                                write_json_response(
                                    &mut stream,
                                    "200 OK",
                                    &json!({
                                        "id": format!("chatcmpl-rla-acp-{translated_chunks}"),
                                        "object": "chat.completion",
                                        "created": SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs(),
                                        "model": model_tag,
                                        "choices": [{
                                            "index": 0,
                                            "message": {
                                                "role": "assistant",
                                                "content": translated_text
                                            },
                                            "finish_reason": "stop"
                                        }],
                                        "usage": {
                                            "prompt_tokens": (prompt_chars / 4).max(1),
                                            "completion_tokens": (out_chars / 4).max(1),
                                            "total_tokens": ((prompt_chars + out_chars) / 4).max(2)
                                        }
                                    }),
                                );
                            }
                            Err(err) => {
                                let status = if cancel_flag.load(Ordering::Relaxed)
                                    || shutdown_bg.load(Ordering::Relaxed)
                                {
                                    "503 Service Unavailable"
                                } else {
                                    "502 Bad Gateway"
                                };
                                SessionDiagnostics::global().record(
                                    "translator",
                                    "warn",
                                    format!("ACP 桥接翻译分段失败：{}", err.message),
                                    None,
                                );
                                write_json_response(
                                    &mut stream,
                                    status,
                                    &json!({
                                        "error": {
                                            "message": err.message,
                                            "type": "acp_bridge_error"
                                        }
                                    }),
                                );
                            }
                        }
                    }
                    Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                        thread::sleep(Duration::from_millis(25));
                    }
                    Err(_) => {
                        thread::sleep(Duration::from_millis(40));
                    }
                }
            }
            acp_session.close_gracefully();
        });

        Ok(Self {
            endpoint,
            shutdown,
            worker: Some(worker),
        })
    }
}

impl Drop for AcpTranslationBridge {
    fn drop(&mut self) {
        self.shutdown.store(true, Ordering::Relaxed);
        if let Some(handle) = self.worker.take() {
            let _ = handle.join();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::path::PathBuf;
    use std::sync::Mutex;
    use tempfile::TempDir;

    fn find_python_for_test() -> Option<PathBuf> {
        if let Some(p) = crate::proc_util::resolve_executable("python") {
            return Some(p);
        }
        let fallback = PathBuf::from(r"D:\anaconda\python.exe");
        if fallback.is_file() {
            return Some(fallback);
        }
        None
    }

    fn send_raw_http(addr: &str, req: &str) -> (u16, String) {
        let mut stream = TcpStream::connect(addr).unwrap();
        stream.set_read_timeout(Some(Duration::from_secs(10))).unwrap();
        stream.write_all(req.as_bytes()).unwrap();
        let mut resp = String::new();
        stream.read_to_string(&mut resp).unwrap();
        let status = resp
            .lines()
            .next()
            .and_then(|l| l.split_whitespace().nth(1))
            .and_then(|s| s.parse::<u16>().ok())
            .unwrap_or(0);
        let body = resp.split("\r\n\r\n").nth(1).unwrap_or("").to_string();
        (status, body)
    }

    #[test]
    fn acp_translation_bridge_enforces_token_preserves_placeholders_and_rotates_sessions() {
        let Some(py) = find_python_for_test() else {
            return;
        };
        let dir = TempDir::new().unwrap();
        let script = dir.path().join("fake_bridge_acp.py");
        let spawn_cnt = dir.path().join("spawns.txt");
        let sess_cnt = dir.path().join("sessions.txt");
        let closed_cnt = dir.path().join("closed.txt");

        fs::write(
            &script,
            r#"import json, pathlib, sys

base = pathlib.Path(sys.argv[1])
def inc(name):
    p = base / name
    n = int(p.read_text()) if p.exists() else 0
    p.write_text(str(n + 1))
    return n + 1

inc("spawns.txt")
sid = ""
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
                "agentInfo": {"name": "fake-bridge-acp", "version": "1.0"},
                "agentCapabilities": { "sessionCapabilities": { "close": {} } }
            }
        }
    elif m == "session/new":
        n = inc("sessions.txt")
        sid = f"bsess-{n}"
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"sessionId": sid}}
    elif m == "session/prompt":
        txt = msg["params"]["prompt"][0]["text"]
        assert "严禁调用任何工具" in txt
        reply = "<think>internal reasoning</think>ZH_OUT {v0} END"
        print(json.dumps({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": reply}}
            }
        }), flush=True)
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}}
    elif m == "session/close":
        inc("closed.txt")
        resp = {"jsonrpc": "2.0", "id": mid, "result": {}}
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
        let mut session = AcpBridgeSession::connect(&cmd, dir.path(), None, "").unwrap();
        session.set_rotate_every_for_test(2);
        let agent_name = session.agent_name().to_string();

        let progress_calls = Arc::new(Mutex::new(Vec::<u32>::new()));
        let pc_bg = progress_calls.clone();
        let cancel_flag = Arc::new(AtomicBool::new(false));
        let bridge = AcpTranslationBridge::start_with_session(
            session,
            agent_name,
            "",
            cancel_flag,
            move |n, _elapsed| {
                pc_bg.lock().unwrap().push(n);
            },
        )
        .unwrap();

        let addr = bridge
            .endpoint
            .base_url
            .strip_prefix("http://")
            .unwrap()
            .strip_suffix("/v1")
            .unwrap()
            .to_string();
        let token = bridge.endpoint.bearer_token.clone();

        // Missing/wrong bearer token must return 401
        let (unauth_code, _) = send_raw_http(
            &addr,
            "POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}",
        );
        assert_eq!(unauth_code, 401);

        let (bad_tok_code, _) = send_raw_http(
            &addr,
            "POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer wrong\r\nContent-Length: 2\r\n\r\n{}",
        );
        assert_eq!(bad_tok_code, 401);

        // 3 valid requests with rotate_every=2 should rotate session/new once while keeping 1 subprocess
        for i in 0..3 {
            let body = serde_json::to_string(&json!({
                "model": "acp-bridge",
                "messages": [
                    { "role": "system", "content": "Translate English to Chinese." },
                    { "role": "user", "content": format!("Paragraph {i} with {{v0}}.") }
                ]
            }))
            .unwrap();
            let req = format!(
                "POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {token}\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}",
                body.len()
            );
            let (code, resp_body) = send_raw_http(&addr, &req);
            assert_eq!(code, 200, "unexpected body: {resp_body}");
            let parsed: Value = serde_json::from_str(&resp_body).unwrap();
            let content = parsed["choices"][0]["message"]["content"].as_str().unwrap();
            assert_eq!(content, "ZH_OUT {v0} END");
        }

        // Chunked request support
        let chunk_payload = r#"{"model":"acp-bridge","messages":[{"role":"user","content":"Chunked {v0}"}]}"#;
        let chunked_req = format!(
            "POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {token}\r\nTransfer-Encoding: chunked\r\n\r\n{:x}\r\n{chunk_payload}\r\n0\r\n\r\n",
            chunk_payload.len()
        );
        let (chunk_code, chunk_resp) = send_raw_http(&addr, &chunked_req);
        assert_eq!(chunk_code, 200, "chunked resp: {chunk_resp}");
        assert!(chunk_resp.contains("ZH_OUT {v0} END"));

        assert_eq!(*progress_calls.lock().unwrap(), vec![1, 2, 3, 4]);
        assert_eq!(fs::read_to_string(&spawn_cnt).unwrap().trim(), "1");
        assert_eq!(fs::read_to_string(&sess_cnt).unwrap().trim(), "2");

        drop(bridge);
        assert_eq!(fs::read_to_string(&closed_cnt).unwrap().trim(), "2");
        assert!(TcpStream::connect(&addr).is_err(), "bridge port must be closed after drop");
    }
}
