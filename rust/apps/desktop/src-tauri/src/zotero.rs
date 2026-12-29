use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::time::Duration;

use rla_app::{read_bounded_pdf_bytes, AppCommand, AppEvent, WorkbenchApp};
use rla_domain::{
    compute_sha256_hex, Category, CategoryId, ErrorCode, Paper, PaperId, ReadingStatus, RlaError,
};
use rla_storage::SqliteStorage;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::proc_util::{build_background_command, resolve_executable};

const MAX_HTTP_BODY_BYTES: usize = 8 * 1024 * 1024;
const MAX_HTTP_HEADER_BYTES: usize = 64 * 1024;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ZoteroProbeDto {
    pub running: bool,
    pub port: u16,
    pub status_kind: String,
    pub detected_automatically: bool,
    pub api_version: Option<String>,
    pub server_id: Option<String>,
    pub item_count_hint: Option<usize>,
    pub message: String,
    pub setup_hint: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ZoteroCollectionDto {
    pub key: String,
    pub name: String,
    pub parent_key: Option<String>,
    pub item_count: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ZoteroAttachmentDto {
    pub key: String,
    pub filename: String,
    pub link_mode: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ZoteroItemPreviewDto {
    pub key: String,
    #[serde(default)]
    pub item_type: String,
    pub title: String,
    pub authors: String,
    pub venue: String,
    pub year: u16,
    pub doi: String,
    pub abstract_text: String,
    pub tags: Vec<String>,
    pub collection_keys: Vec<String>,
    pub pdf_attachments: Vec<ZoteroAttachmentDto>,
    #[serde(default)]
    pub non_paper_reason: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ZoteroPreviewDto {
    pub server_id: String,
    pub port: u16,
    pub collections: Vec<ZoteroCollectionDto>,
    pub items: Vec<ZoteroItemPreviewDto>,
    #[serde(default)]
    pub filtered_out_count: usize,
}

struct ZoteroFilterInput<'a> {
    item_type: &'a str,
    title: &'a str,
    authors: &'a str,
    venue: &'a str,
    doi: &'a str,
    abstract_text: &'a str,
    extra: &'a str,
    tags: &'a [String],
    pdf_count: usize,
}

fn classify_non_paper_zotero_item(input: &ZoteroFilterInput<'_>) -> Option<String> {
    let title_l = input.title.trim().to_ascii_lowercase();
    let extra_l = input.extra.trim().to_ascii_lowercase();
    let has_tag = |candidates: &[&str]| {
        input.tags.iter().any(|t| {
            let norm = t.trim().to_ascii_lowercase();
            candidates.iter().any(|c| norm == *c)
        })
    };

    if title_l.contains("chartero")
        || extra_l.contains("chartero")
        || extra_l.contains("readinghistory")
        || has_tag(&["chartero", "#chartero"])
    {
        return Some("Chartero 插件阅读历史记录".to_string());
    }

    if title_l.starts_with("[better notes]")
        || title_l.starts_with("[template]")
        || title_l.starts_with("better notes")
        || has_tag(&["_better_notes", "zotero-plugin-data", "#better-notes"])
    {
        return Some("Zotero 插件配置或模板记录".to_string());
    }

    let bare_no_metadata = input.pdf_count == 0
        && input.doi.trim().is_empty()
        && input.authors.trim().is_empty()
        && input.venue.trim().is_empty();

    let trimmed_abs = input.abstract_text.trim();
    let trimmed_title = input.title.trim();
    let looks_json = |s: &str| s.starts_with('{') && s.ends_with('}');
    if bare_no_metadata && (looks_json(trimmed_abs) || looks_json(trimmed_title)) {
        return Some("插件 JSON 数据记录".to_string());
    }

    if input.pdf_count == 0 && input.doi.trim().is_empty() && input.venue.trim().is_empty() {
        const NON_SCHOLARLY_TYPES: &[&str] = &[
            "computerProgram",
            "instantMessage",
            "email",
            "artwork",
            "podcast",
            "radioBroadcast",
            "tvBroadcast",
            "audioRecording",
            "videoRecording",
            "map",
            "bill",
            "statute",
            "hearing",
        ];
        if NON_SCHOLARLY_TYPES.contains(&input.item_type) {
            return Some(format!("非论文条目类型（{}）", input.item_type));
        }
    }

    if bare_no_metadata {
        const PLACEHOLDER_TITLES: &[&str] = &[
            "未命名文献",
            "untitled",
            "new item",
            "snapshot",
            "full text",
            "full text pdf",
            "attachment",
            "supplementary",
            "supplementary material",
        ];
        if title_l.is_empty() || PLACEHOLDER_TITLES.contains(&title_l.as_str()) {
            return Some("空标题或附件占位记录".to_string());
        }
        if trimmed_abs.is_empty() {
            return Some("无作者/期刊/DOI/摘要且无 PDF 的占位记录".to_string());
        }
    }

    None
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ZoteroImportRequestDto {
    pub port: u16,
    pub server_id: String,
    pub selected_collection_keys: Vec<String>,
    pub selected_item_keys: Vec<String>,
    pub copy_pdf_attachments: bool,
}

struct LoopbackHttpResponse {
    status: u16,
    headers: BTreeMap<String, String>,
    body: Vec<u8>,
}

fn find_header_end(buf: &[u8]) -> Option<usize> {
    buf.windows(4).position(|w| w == b"\r\n\r\n")
}

fn decode_chunked_body(raw: &[u8]) -> Result<Vec<u8>, RlaError> {
    let mut out = Vec::new();
    let mut pos = 0usize;
    loop {
        let Some(crlf_rel) = raw[pos..].windows(2).position(|w| w == b"\r\n") else {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "Zotero Local API chunked header incomplete",
                "Retry querying Zotero Local API.",
            ));
        };
        let size_line = std::str::from_utf8(&raw[pos..pos + crlf_rel]).map_err(|_| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "invalid UTF-8 in chunked size",
                "Retry querying Zotero Local API.",
            )
        })?;
        let hex_part = size_line.split(';').next().unwrap_or("").trim();
        let chunk_len = usize::from_str_radix(hex_part, 16).map_err(|_| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "invalid HTTP chunk length from Zotero Local API",
                "Retry querying Zotero Local API.",
            )
        })?;
        pos += crlf_rel + 2;
        if chunk_len == 0 {
            break;
        }
        if pos + chunk_len + 2 > raw.len() || out.len() + chunk_len > MAX_HTTP_BODY_BYTES {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "Zotero Local API response truncated or exceeds size limit",
                "Retry or narrow selected Zotero library query.",
            ));
        }
        out.extend_from_slice(&raw[pos..pos + chunk_len]);
        pos += chunk_len + 2;
    }
    Ok(out)
}

fn loopback_get_with_timeout(
    port: u16,
    path: &str,
    read_body: bool,
    connect_timeout: Duration,
) -> Result<LoopbackHttpResponse, RlaError> {
    if port == 0 {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "Zotero Local API 端口号无效",
            "Zotero 通常自动监听 23119 等本机回环端口。",
        ));
    }
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = TcpStream::connect_timeout(&addr, connect_timeout).map_err(|_| {
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("未在端口 {port} 连接到 Zotero Local API"),
            "请先打开 Zotero 桌面端并在「设置 → 高级」勾选允许其他应用通信。",
        )
    })?;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(4)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(4)));

    let req = format!(
        "GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nZotero-API-Version: 3\r\nAccept: application/json\r\nConnection: close\r\n\r\n"
    );
    stream.write_all(req.as_bytes()).map_err(|e| {
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("向 Zotero Local API 发送请求失败：{e}"),
            "确认 Zotero 10 仍在运行。",
        )
    })?;

    let mut raw = Vec::with_capacity(4096);
    let mut chunk = [0u8; 4096];
    let head_end;
    loop {
        let n = stream.read(&mut chunk).map_err(|e| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("读取 Zotero Local API 响应失败：{e}"),
                "重试探测 Zotero。",
            )
        })?;
        if n == 0 {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "Zotero Local API 未返回完整 HTTP 响应头",
                "确认 Zotero 已启用 Local API。",
            ));
        }
        raw.extend_from_slice(&chunk[..n]);
        if let Some(pos) = find_header_end(&raw) {
            head_end = pos;
            break;
        }
        if raw.len() > MAX_HTTP_HEADER_BYTES {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "Zotero Local API 响应头过大",
                "确认目标端口确为 Zotero 10 服务。",
            ));
        }
    }

    let head_str = std::str::from_utf8(&raw[..head_end]).map_err(|_| {
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            "Zotero Local API 响应头编码无效",
            "检查目标端口是否为 Zotero。",
        )
    })?;
    let mut lines = head_str.split("\r\n");
    let status_line = lines.next().unwrap_or("");
    let status = status_line
        .split_whitespace()
        .nth(1)
        .and_then(|s| s.parse::<u16>().ok())
        .ok_or_else(|| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "Zotero Local API HTTP 状态行无效",
                "确认本地端口运行的是 Zotero 10。",
            )
        })?;

    let mut headers = BTreeMap::new();
    for line in lines {
        if let Some((k, v)) = line.split_once(':') {
            headers.insert(k.trim().to_ascii_lowercase(), v.trim().to_string());
        }
    }

    if !read_body {
        return Ok(LoopbackHttpResponse {
            status,
            headers,
            body: Vec::new(),
        });
    }

    let mut body_raw = raw[head_end + 4..].to_vec();
    let is_chunked = headers
        .get("transfer-encoding")
        .is_some_and(|v| v.to_ascii_lowercase().contains("chunked"));
    let content_len = headers
        .get("content-length")
        .and_then(|v| v.parse::<usize>().ok());

    if let Some(expected) = content_len {
        if expected > MAX_HTTP_BODY_BYTES {
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                "Zotero Local API 响应体超出 8 MiB 上限",
                "请分批次勾选导入文献。",
            ));
        }
        while body_raw.len() < expected {
            let n = stream.read(&mut chunk).map_err(|e| {
                RlaError::new(
                    ErrorCode::ExternalConnectorOffline,
                    format!("读取 Zotero 响应正文中断：{e}"),
                    "重试拉取。",
                )
            })?;
            if n == 0 {
                return Err(RlaError::new(
                    ErrorCode::ExternalConnectorOffline,
                    "Zotero 响应正文提前结束",
                    "重试拉取。",
                ));
            }
            body_raw.extend_from_slice(&chunk[..n]);
        }
        body_raw.truncate(expected);
        return Ok(LoopbackHttpResponse {
            status,
            headers,
            body: body_raw,
        });
    }

    while body_raw.len() < MAX_HTTP_BODY_BYTES {
        let n = stream.read(&mut chunk).map_err(|e| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("读取 Zotero 响应正文失败：{e}"),
                "重试拉取。",
            )
        })?;
        if n == 0 {
            break;
        }
        body_raw.extend_from_slice(&chunk[..n]);
    }

    let body = if is_chunked {
        decode_chunked_body(&body_raw)?
    } else {
        body_raw
    };

    Ok(LoopbackHttpResponse {
        status,
        headers,
        body,
    })
}

fn loopback_get(port: u16, path: &str, read_body: bool) -> Result<LoopbackHttpResponse, RlaError> {
    loopback_get_with_timeout(port, path, read_body, Duration::from_secs(2))
}

fn check_zotero_headers(
    headers: &BTreeMap<String, String>,
    expected_server_id: Option<&str>,
) -> Result<String, RlaError> {
    let api_ver = headers
        .get("zotero-api-version")
        .map(String::as_str)
        .unwrap_or("");
    if api_ver != "3" {
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("Zotero Local API 版本不兼容（期望 v3，收到 '{api_ver}'）"),
            "请使用 Zotero 10（API v3）并启用 Local API。",
        ));
    }
    let server_id = headers
        .get("zotero-server-id")
        .map(String::as_str)
        .unwrap_or("")
        .trim();
    if server_id.is_empty() {
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            "响应缺少 Zotero-Server-ID 头",
            "确认目标端口为本机 Zotero 10 实例。",
        ));
    }
    if let Some(exp) = expected_server_id {
        if server_id != exp {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "检测到 Zotero 实例标识已变更，已中止本次导入",
                "重新探测并打开预览后重试。",
            ));
        }
    }
    Ok(server_id.to_string())
}

#[cfg(any(target_os = "windows", test))]
pub fn parse_windows_zotero_listening_ports(
    tasklist_csv: &str,
    netstat_out: &str,
) -> (bool, Vec<u16>) {
    let mut pids = HashSet::new();
    for line in tasklist_csv.lines() {
        let trimmed = line.trim();
        if !trimmed.starts_with('"') {
            continue;
        }
        let cols: Vec<&str> = trimmed.split("\",\"").collect();
        if cols.len() >= 2 {
            let exe = cols[0].trim_matches('"').to_ascii_lowercase();
            if exe == "zotero.exe" {
                if let Ok(pid) = cols[1].trim_matches('"').parse::<u32>() {
                    pids.insert(pid);
                }
            }
        }
    }
    let process_running = !pids.is_empty();
    let mut ports = BTreeSet::new();
    for line in netstat_out.lines() {
        let tokens: Vec<&str> = line.split_whitespace().collect();
        if tokens.len() < 4 {
            continue;
        }
        if !tokens.iter().any(|t| t.eq_ignore_ascii_case("LISTENING")) {
            continue;
        }
        let Some(pid) = tokens.last().and_then(|s| s.parse::<u32>().ok()) else {
            continue;
        };
        if !pids.contains(&pid) {
            continue;
        }
        let local_addr = tokens[1];
        if let Some(port_str) = local_addr
            .strip_prefix("127.0.0.1:")
            .or_else(|| local_addr.strip_prefix("[::1]:"))
        {
            if let Ok(port) = port_str.parse::<u16>() {
                if port > 0 {
                    ports.insert(port);
                }
            }
        }
    }
    (process_running, ports.into_iter().collect())
}

#[cfg(any(not(target_os = "windows"), test))]
pub fn parse_lsof_listening_ports(raw: &str) -> Vec<u16> {
    let mut ports = BTreeSet::new();
    for line in raw.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() || !trimmed.contains("(LISTEN)") {
            continue;
        }
        let tokens: Vec<&str> = trimmed.split_whitespace().collect();
        let Some(listen_idx) = tokens.iter().position(|t| *t == "(LISTEN)") else {
            continue;
        };
        if listen_idx == 0 {
            continue;
        }
        let addr = tokens[listen_idx - 1];
        if let Some(port_str) = addr
            .strip_prefix("127.0.0.1:")
            .or_else(|| addr.strip_prefix("[::1]:"))
            .or_else(|| addr.strip_prefix("localhost:"))
            .or_else(|| addr.strip_prefix("*:"))
        {
            if let Ok(port) = port_str.parse::<u16>() {
                if port > 0 {
                    ports.insert(port);
                }
            }
        }
    }
    ports.into_iter().collect()
}

#[cfg(any(not(target_os = "windows"), test))]
pub fn parse_ss_listening_ports(raw: &str, pids: &HashSet<u32>) -> Vec<u16> {
    let mut ports = BTreeSet::new();
    for line in raw.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() || !trimmed.contains("LISTEN") {
            continue;
        }
        let matches_pid = pids.iter().any(|pid| {
            let needle = format!("pid={pid},");
            let needle_end = format!("pid={pid})");
            trimmed.contains(&needle) || trimmed.contains(&needle_end)
        });
        if !matches_pid {
            continue;
        }
        let tokens: Vec<&str> = trimmed.split_whitespace().collect();
        if tokens.len() < 4 {
            continue;
        }
        let local_addr = tokens[3];
        if let Some(port_str) = local_addr
            .strip_prefix("127.0.0.1:")
            .or_else(|| local_addr.strip_prefix("[::1]:"))
        {
            if let Ok(port) = port_str.parse::<u16>() {
                if port > 0 {
                    ports.insert(port);
                }
            }
        }
    }
    ports.into_iter().collect()
}

fn discover_running_zotero_ports() -> (bool, Vec<u16>) {
    #[cfg(target_os = "windows")]
    {
        let Some(tasklist) = resolve_executable("tasklist") else {
            return (false, Vec::new());
        };
        let Ok(tl_out) = build_background_command(
            &tasklist,
            &[
                "/FI".to_string(),
                "IMAGENAME eq zotero.exe".to_string(),
                "/FO".to_string(),
                "CSV".to_string(),
                "/NH".to_string(),
            ],
        )
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output() else {
            return (false, Vec::new());
        };
        let tl_txt = String::from_utf8_lossy(&tl_out.stdout);
        let (has_pid, _) = parse_windows_zotero_listening_ports(&tl_txt, "");
        if !has_pid {
            return (false, Vec::new());
        }
        let Some(netstat) = resolve_executable("netstat") else {
            return (true, Vec::new());
        };
        let Ok(ns_out) = build_background_command(
            &netstat,
            &["-ano".to_string(), "-p".to_string(), "TCP".to_string()],
        )
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output() else {
            return (true, Vec::new());
        };
        let ns_txt = String::from_utf8_lossy(&ns_out.stdout);
        parse_windows_zotero_listening_ports(&tl_txt, &ns_txt)
    }
    #[cfg(not(target_os = "windows"))]
    {
        let mut pids = HashSet::new();
        if let Some(pg) = resolve_executable("pgrep") {
            for proc_name in ["zotero", "zotero-bin"] {
                if let Ok(out) = build_background_command(
                    &pg,
                    &["-ix".to_string(), proc_name.to_string()],
                )
                .stdin(Stdio::null())
                .stdout(Stdio::piped())
                .stderr(Stdio::null())
                .output()
                {
                    if out.status.success() {
                        for tok in String::from_utf8_lossy(&out.stdout).split_whitespace() {
                            if let Ok(pid) = tok.parse::<u32>() {
                                if pid > 0 {
                                    pids.insert(pid);
                                }
                            }
                        }
                    }
                }
            }
        }
        if pids.is_empty() {
            return (false, Vec::new());
        }
        let mut pid_list: Vec<String> = pids.iter().map(|p| p.to_string()).collect();
        pid_list.sort();
        let pid_csv = pid_list.join(",");

        let mut ports = Vec::new();
        if let Some(lsof) = resolve_executable("lsof") {
            if let Ok(out) = build_background_command(
                &lsof,
                &[
                    "-nP".to_string(),
                    "-a".to_string(),
                    "-p".to_string(),
                    pid_csv,
                    "-iTCP".to_string(),
                    "-sTCP:LISTEN".to_string(),
                ],
            )
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .output()
            {
                if out.status.success() {
                    ports = parse_lsof_listening_ports(&String::from_utf8_lossy(&out.stdout));
                }
            }
        }
        if ports.is_empty() {
            if let Some(ss) = resolve_executable("ss") {
                if let Ok(out) = build_background_command(&ss, &["-tlnp".to_string()])
                    .stdin(Stdio::null())
                    .stdout(Stdio::piped())
                    .stderr(Stdio::null())
                    .output()
                {
                    if out.status.success() {
                        ports = parse_ss_listening_ports(
                            &String::from_utf8_lossy(&out.stdout),
                            &pids,
                        );
                    }
                }
            }
        }
        (true, ports)
    }
}

pub fn probe_zotero_port(
    port: u16,
    detected_automatically: bool,
    process_running: Option<bool>,
) -> ZoteroProbeDto {
    let connect_res = loopback_get_with_timeout(port, "/api/", false, Duration::from_millis(700));
    let res = match connect_res {
        Ok(r) => r,
        Err(_) => {
            let (msg, hint) = if process_running == Some(true) {
                (
                    "检测到 Zotero 正在运行，但尚未开放本机只读接口".to_string(),
                    "请在 Zotero 中打开「编辑 → 设置 → 高级」，勾选「允许此计算机上的其他应用与 Zotero 通信」，然后点击「自动检测 Zotero」。".to_string(),
                )
            } else {
                (
                    "未检测到运行中的 Zotero，请先打开 Zotero 桌面端".to_string(),
                    "开启方式：1）启动 Zotero 7/10 桌面端；2）进入「编辑 → 设置 → 高级」勾选「允许此计算机上的其他应用与 Zotero 通信」；3）回到 RLA 点击「自动检测 Zotero」。".to_string(),
                )
            };
            return ZoteroProbeDto {
                running: false,
                port,
                status_kind: "not_running".to_string(),
                detected_automatically,
                api_version: None,
                server_id: None,
                item_count_hint: None,
                message: msg,
                setup_hint: hint,
            };
        }
    };

    let ping_ok = res.status != 200
        && (400..500).contains(&res.status)
        && loopback_get_with_timeout(port, "/connector/ping", false, Duration::from_millis(450))
            .is_ok_and(|r| (200..300).contains(&r.status));

    if res.status == 403 || ping_ok {
        return ZoteroProbeDto {
            running: false,
            port,
            status_kind: "local_api_disabled".to_string(),
            detected_automatically,
            api_version: None,
            server_id: None,
            item_count_hint: None,
            message: format!("已发现运行中的 Zotero（端口 {port}），但本机通信开关未开启"),
            setup_hint: "请在 Zotero 中打开「编辑 → 设置 → 高级」，勾选「允许此计算机上的其他应用与 Zotero 通信」，然后点击「自动检测 Zotero」。".to_string(),
        };
    }

    if !(200..300).contains(&res.status) {
        return ZoteroProbeDto {
            running: false,
            port,
            status_kind: "error".to_string(),
            detected_automatically,
            api_version: res.headers.get("zotero-api-version").cloned(),
            server_id: res.headers.get("zotero-server-id").cloned(),
            item_count_hint: None,
            message: format!("端口 {port} 返回状态 HTTP {}，请确认是否为 Zotero 服务", res.status),
            setup_hint: "若本机有其他软件占用该端口，可在「高级」展开后指定 Zotero 端口。".to_string(),
        };
    }

    let server_id = match check_zotero_headers(&res.headers, None) {
        Ok(sid) => sid,
        Err(e) => {
            return ZoteroProbeDto {
                running: false,
                port,
                status_kind: "error".to_string(),
                detected_automatically,
                api_version: res.headers.get("zotero-api-version").cloned(),
                server_id: None,
                item_count_hint: None,
                message: e.message,
                setup_hint: "请升级至 Zotero 7/10（支持 Local API v3）并在设置中启用本机通信。".to_string(),
            };
        }
    };

    let item_count_hint =
        loopback_get_with_timeout(port, "/api/users/0/items?limit=1", false, Duration::from_millis(700))
            .ok()
            .filter(|r| (200..300).contains(&r.status))
            .and_then(|r| {
                r.headers
                    .get("total-results")
                    .and_then(|v| v.parse::<usize>().ok())
            });

    let hint_msg = match item_count_hint {
        Some(n) => format!(
            "已{}连接 Zotero（约 {n} 条记录）",
            if detected_automatically { "自动" } else { "" }
        ),
        None => format!(
            "已{}连接 Zotero（端口 {port}）",
            if detected_automatically { "自动" } else { "" }
        ),
    };

    ZoteroProbeDto {
        running: true,
        port,
        status_kind: "connected".to_string(),
        detected_automatically,
        api_version: Some("3".to_string()),
        server_id: Some(server_id),
        item_count_hint,
        message: hint_msg,
        setup_hint: String::new(),
    }
}

pub fn probe_zotero_local(port: u16) -> ZoteroProbeDto {
    probe_zotero_port(port, false, None)
}

pub fn auto_detect_zotero(preferred_port: Option<u16>) -> ZoteroProbeDto {
    let (process_running, live_ports) = discover_running_zotero_ports();
    let mut candidates = Vec::new();
    for p in live_ports {
        if !candidates.contains(&p) {
            candidates.push(p);
        }
    }
    if !candidates.contains(&23119) {
        candidates.push(23119);
    }
    if let Some(pref) = preferred_port.filter(|p| *p > 0) {
        if !candidates.contains(&pref) {
            candidates.push(pref);
        }
    }

    let mut disabled_hit: Option<ZoteroProbeDto> = None;
    for cand in &candidates {
        let probe = probe_zotero_port(*cand, true, Some(process_running));
        if probe.running {
            return probe;
        }
        if probe.status_kind == "local_api_disabled" && disabled_hit.is_none() {
            disabled_hit = Some(probe);
        }
    }

    if let Some(disabled) = disabled_hit {
        return disabled;
    }

    let fallback_port = preferred_port.filter(|p| *p > 0).unwrap_or(23119);
    probe_zotero_port(fallback_port, true, Some(process_running))
}

fn fetch_json_list(
    port: u16,
    base_path: &str,
    expected_server_id: &str,
    max_records: usize,
) -> Result<Vec<Value>, RlaError> {
    let mut all = Vec::new();
    let mut start = 0usize;
    let limit = 100usize;

    while all.len() < max_records {
        let sep = if base_path.contains('?') { '&' } else { '?' };
        let path = format!("{base_path}{sep}start={start}&limit={limit}");
        let res = loopback_get(port, &path, true)?;
        if res.status == 403 {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "Zotero Local API 拒绝只读请求（HTTP 403）",
                "在 Zotero 设置 -> 高级开启「允许此计算机上的其他应用与 Zotero 通信」。",
            ));
        }
        if !(200..300).contains(&res.status) {
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("拉取 {path} 失败（HTTP {}）", res.status),
                "确认 Zotero 个人库可正常访问。",
            ));
        }
        check_zotero_headers(&res.headers, Some(expected_server_id))?;
        let batch: Vec<Value> = serde_json::from_slice(&res.body).map_err(|e| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("解析 Zotero JSON 响应失败：{e}"),
                "确认本机运行的是 Zotero 10。",
            )
        })?;
        let fetched = batch.len();
        all.extend(batch);
        if fetched < limit {
            break;
        }
        start += fetched;
    }

    Ok(all)
}

fn parse_year(raw_date: &str) -> u16 {
    let chars: Vec<char> = raw_date.chars().collect();
    for win in chars.windows(4) {
        if win.iter().all(|c| c.is_ascii_digit()) {
            let s: String = win.iter().collect();
            if let Ok(y) = s.parse::<u16>() {
                if (1900..=2100).contains(&y) {
                    return y;
                }
            }
        }
    }
    2026
}

fn format_creators(creators: Option<&Vec<Value>>) -> String {
    let Some(list) = creators else {
        return String::new();
    };
    let names: Vec<String> = list
        .iter()
        .filter_map(|c| {
            if let Some(name) = c.get("name").and_then(Value::as_str) {
                let t = name.trim();
                if !t.is_empty() {
                    return Some(t.to_string());
                }
            }
            let first = c.get("firstName").and_then(Value::as_str).unwrap_or("").trim();
            let last = c.get("lastName").and_then(Value::as_str).unwrap_or("").trim();
            let joined = match (first.is_empty(), last.is_empty()) {
                (false, false) => format!("{first} {last}"),
                (true, false) => last.to_string(),
                (false, true) => first.to_string(),
                (true, true) => String::new(),
            };
            if joined.is_empty() {
                None
            } else {
                Some(joined)
            }
        })
        .collect();
    names.join(", ")
}

pub fn preview_zotero_library(port: u16) -> Result<ZoteroPreviewDto, RlaError> {
    let probe = probe_zotero_local(port);
    if !probe.running {
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            probe.message,
            "请确认 Zotero 10 正在运行且已开启 Local API。",
        ));
    }
    let server_id = probe.server_id.unwrap_or_default();

    let raw_collections = fetch_json_list(port, "/api/users/0/collections", &server_id, 500)?;
    let raw_items = fetch_json_list(port, "/api/users/0/items", &server_id, 1000)?;

    let mut collections_map: BTreeMap<String, ZoteroCollectionDto> = BTreeMap::new();
    for entry in &raw_collections {
        let Some(data) = entry.get("data") else {
            continue;
        };
        if data.get("deleted").and_then(Value::as_bool) == Some(true) {
            continue;
        }
        let Some(key) = data.get("key").and_then(Value::as_str) else {
            continue;
        };
        let name = data
            .get("name")
            .and_then(Value::as_str)
            .unwrap_or(key)
            .trim()
            .to_string();
        let parent_key = data
            .get("parentCollection")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(ToString::to_string);
        collections_map.insert(
            key.to_string(),
            ZoteroCollectionDto {
                key: key.to_string(),
                name,
                parent_key,
                item_count: 0,
            },
        );
    }

    let mut pdf_by_parent: BTreeMap<String, Vec<ZoteroAttachmentDto>> = BTreeMap::new();
    let mut regular_items = Vec::new();

    for entry in &raw_items {
        let Some(data) = entry.get("data") else {
            continue;
        };
        if data.get("deleted").and_then(Value::as_bool) == Some(true) {
            continue;
        }
        let Some(key) = data.get("key").and_then(Value::as_str) else {
            continue;
        };
        let item_type = data.get("itemType").and_then(Value::as_str).unwrap_or("");
        if item_type == "attachment" {
            let parent = data
                .get("parentItem")
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|s| !s.is_empty());
            let content_type = data
                .get("contentType")
                .and_then(Value::as_str)
                .unwrap_or("");
            let filename = data
                .get("filename")
                .and_then(Value::as_str)
                .or_else(|| data.get("title").and_then(Value::as_str))
                .unwrap_or("attachment.pdf")
                .trim()
                .to_string();
            let link_mode = data
                .get("linkMode")
                .and_then(Value::as_str)
                .unwrap_or("imported_file")
                .to_string();
            let is_pdf = content_type.eq_ignore_ascii_case("application/pdf")
                || filename.to_ascii_lowercase().ends_with(".pdf");
            if is_pdf {
                if let Some(parent_key) = parent {
                    pdf_by_parent
                        .entry(parent_key.to_string())
                        .or_default()
                        .push(ZoteroAttachmentDto {
                            key: key.to_string(),
                            filename,
                            link_mode,
                        });
                }
            }
            continue;
        }

        if matches!(item_type, "note" | "annotation") {
            continue;
        }
        if data
            .get("parentItem")
            .and_then(Value::as_str)
            .is_some_and(|s| !s.trim().is_empty())
        {
            continue;
        }

        let title = data
            .get("title")
            .and_then(Value::as_str)
            .unwrap_or("未命名文献")
            .trim()
            .to_string();
        let authors = format_creators(data.get("creators").and_then(Value::as_array));
        let venue = data
            .get("publicationTitle")
            .or_else(|| data.get("proceedingsTitle"))
            .or_else(|| data.get("bookTitle"))
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_string();
        let year = data
            .get("date")
            .and_then(Value::as_str)
            .map(parse_year)
            .unwrap_or(2026);
        let doi = data
            .get("DOI")
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_string();
        let abstract_text = data
            .get("abstractNote")
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_string();
        let extra = data
            .get("extra")
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_string();
        let tags: Vec<String> = data
            .get("tags")
            .and_then(Value::as_array)
            .map(|arr| {
                arr.iter()
                    .filter_map(|t| t.get("tag").and_then(Value::as_str))
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .map(ToString::to_string)
                    .collect()
            })
            .unwrap_or_default();
        let collection_keys: Vec<String> = data
            .get("collections")
            .and_then(Value::as_array)
            .map(|arr| {
                arr.iter()
                    .filter_map(Value::as_str)
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .map(ToString::to_string)
                    .collect()
            })
            .unwrap_or_default();

        regular_items.push((
            key.to_string(),
            item_type.to_string(),
            title,
            authors,
            venue,
            year,
            doi,
            abstract_text,
            extra,
            tags,
            collection_keys,
        ));
    }

    let items: Vec<ZoteroItemPreviewDto> = regular_items
        .into_iter()
        .map(
            |(
                key,
                item_type,
                title,
                authors,
                venue,
                year,
                doi,
                abstract_text,
                extra,
                tags,
                collection_keys,
            )| {
                let pdf_attachments = pdf_by_parent.remove(&key).unwrap_or_default();
                let non_paper_reason = classify_non_paper_zotero_item(&ZoteroFilterInput {
                    item_type: &item_type,
                    title: &title,
                    authors: &authors,
                    venue: &venue,
                    doi: &doi,
                    abstract_text: &abstract_text,
                    extra: &extra,
                    tags: &tags,
                    pdf_count: pdf_attachments.len(),
                });
                if non_paper_reason.is_none() {
                    for ck in &collection_keys {
                        if let Some(col) = collections_map.get_mut(ck) {
                            col.item_count += 1;
                        }
                    }
                }
                ZoteroItemPreviewDto {
                    key,
                    item_type,
                    title,
                    authors,
                    venue,
                    year,
                    doi,
                    abstract_text,
                    tags,
                    collection_keys,
                    pdf_attachments,
                    non_paper_reason,
                }
            },
        )
        .collect();
    let filtered_out_count = items.iter().filter(|it| it.non_paper_reason.is_some()).count();

    Ok(ZoteroPreviewDto {
        server_id,
        port,
        collections: collections_map.into_values().collect(),
        items,
        filtered_out_count,
    })
}

fn percent_decode_utf8(input: &str) -> Result<String, RlaError> {
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0usize;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            let hex = std::str::from_utf8(&bytes[i + 1..i + 3]).unwrap_or("");
            if let Ok(val) = u8::from_str_radix(hex, 16) {
                out.push(val);
                i += 3;
                continue;
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8(out).map_err(|e| {
        RlaError::new(
            ErrorCode::InvalidInput,
            format!("Zotero file URI UTF-8 解码失败：{e}"),
            "检查附件文件名编码。",
        )
    })
}

pub fn decode_file_uri_for_platform(uri: &str, windows_style: bool) -> Result<PathBuf, RlaError> {
    let trimmed = uri.trim();
    let rest = trimmed
        .strip_prefix("file://")
        .ok_or_else(|| {
            RlaError::new(
                ErrorCode::InvalidInput,
                "Zotero 附件未返回本地 file:// 路径",
                "仅支持导入本机已下载的 PDF 附件（链接型网页条目不包含本地文件）。",
            )
        })?;
    let path_part = if let Some(after_local) = rest.strip_prefix("localhost/") {
        format!("/{after_local}")
    } else if rest.starts_with('/') {
        rest.to_string()
    } else {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "不支持远程 UNC 或非本机 file:// URI",
            "请确认附件已缓存至本机 Zotero 存储目录。",
        ));
    };

    let decoded = percent_decode_utf8(&path_part)?;
    if windows_style {
        let bytes = decoded.as_bytes();
        if bytes.len() >= 3
            && bytes[0] == b'/'
            && bytes[1].is_ascii_alphabetic()
            && bytes[2] == b':'
        {
            return Ok(PathBuf::from(&decoded[1..]));
        }
    }
    Ok(PathBuf::from(decoded))
}

pub fn decode_file_uri(uri: &str) -> Result<PathBuf, RlaError> {
    decode_file_uri_for_platform(uri, cfg!(target_os = "windows"))
}

fn is_safe_zotero_key(key: &str) -> bool {
    !key.is_empty() && key.len() <= 32 && key.chars().all(|c| c.is_ascii_alphanumeric())
}

pub fn fetch_and_copy_attachment_pdf(
    port: u16,
    expected_server_id: &str,
    attachment_key: &str,
    workspace_dir: &Path,
) -> Result<PathBuf, RlaError> {
    if !is_safe_zotero_key(attachment_key) {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            format!("无效 Zotero 附件键 '{attachment_key}'"),
            "请重新拉取 Zotero 预览。",
        ));
    }

    let path = format!("/api/users/0/items/{attachment_key}/file");
    let res = loopback_get(port, &path, false)?;
    check_zotero_headers(&res.headers, Some(expected_server_id))?;
    if res.status != 302 {
        return Err(RlaError::new(
            ErrorCode::NotFound,
            format!("Zotero 附件 {attachment_key} 未提供本地文件跳转（HTTP {}）", res.status),
            "请先在 Zotero 内确认该文献 PDF 原件已下载到本机。",
        ));
    }
    let location = res.headers.get("location").ok_or_else(|| {
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            "Zotero /file 302 响应缺少 Location 头",
            "检查 Zotero 附件完整性。",
        )
    })?;
    let src_path = decode_file_uri(location)?;
    let meta = fs::symlink_metadata(&src_path).map_err(|e| {
        RlaError::new(
            ErrorCode::NotFound,
            format!("找不到 Zotero 本地附件文件 {}: {e}", src_path.display()),
            "确认 Zotero 文件未移动或尚未同步下载。",
        )
    })?;
    if meta.file_type().is_symlink() || !meta.is_file() {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            format!("拒绝读取符号链接或非普通文件：{}", src_path.display()),
            "仅支持常规本机 PDF 文件。",
        ));
    }

    let bytes = read_bounded_pdf_bytes(&src_path)?;
    let sha = compute_sha256_hex(&bytes);
    let pdfs_dir = workspace_dir.join("pdfs");
    fs::create_dir_all(&pdfs_dir).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("创建工作区 pdfs 目录失败：{e}"),
            "检查工作区写入权限。",
        )
    })?;
    let dest = pdfs_dir.join(format!("zot-{attachment_key}-{}.pdf", &sha[..8]));
    if dest.exists() {
        let existing = fs::read(&dest).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("读取工作区已有 PDF 副本失败：{e}"),
                "检查磁盘状态。",
            )
        })?;
        if compute_sha256_hex(&existing) == sha {
            return Ok(dest);
        }
    } else {
        let mut f = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&dest)
            .map_err(|e| {
                RlaError::new(
                    ErrorCode::IoError,
                    format!("写入工作区 PDF 副本失败：{e}"),
                    "检查磁盘权限和空间。",
                )
            })?;
        f.write_all(&bytes).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("写入 PDF 字节失败：{e}"),
                "检查磁盘空间。",
            )
        })?;
        f.sync_all().map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("落盘同步 PDF 副本失败：{e}"),
                "检查存储健康状态。",
            )
        })?;
    }
    Ok(dest)
}

pub struct PreparedZoteroBatch {
    pub title: String,
    pub summary: String,
    pub categories: Vec<Category>,
    pub papers: Vec<Paper>,
    pub imported_categories: usize,
    pub imported_papers: usize,
    pub copied_pdfs: usize,
    pub warnings: Vec<String>,
}

pub fn prepare_zotero_batch_import(
    preview: &ZoteroPreviewDto,
    req: &ZoteroImportRequestDto,
    workspace_dir: &Path,
) -> Result<PreparedZoteroBatch, RlaError> {
    let selected_item_set: HashSet<&str> = req.selected_item_keys.iter().map(String::as_str).collect();
    let selected_col_set: HashSet<&str> = req
        .selected_collection_keys
        .iter()
        .map(String::as_str)
        .collect();

    let chosen_items: Vec<&ZoteroItemPreviewDto> = preview
        .items
        .iter()
        .filter(|it| {
            if !selected_item_set.is_empty() {
                selected_item_set.contains(it.key.as_str())
            } else {
                it.non_paper_reason.is_none()
                    && it
                        .collection_keys
                        .iter()
                        .any(|ck| selected_col_set.contains(ck.as_str()))
            }
        })
        .collect();

    if chosen_items.is_empty() && selected_col_set.is_empty() {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "请至少勾选一个 Zotero 专题或文献条目后再导入",
            "在预览列表中勾选条目，或按专题全选。",
        ));
    }

    let mut needed_col_keys: HashSet<String> = selected_col_set.iter().map(|s| (*s).to_string()).collect();
    for it in &chosen_items {
        for ck in &it.collection_keys {
            needed_col_keys.insert(ck.clone());
        }
    }
    // Include ancestor collections so multi-level parent_id hierarchy stays valid
    let col_lookup: BTreeMap<&str, &ZoteroCollectionDto> = preview
        .collections
        .iter()
        .map(|c| (c.key.as_str(), c))
        .collect();
    let mut added_parent = true;
    while added_parent {
        added_parent = false;
        let snapshot_keys: Vec<String> = needed_col_keys.iter().cloned().collect();
        for ck in snapshot_keys {
            if let Some(col) = col_lookup.get(ck.as_str()) {
                if let Some(pk) = &col.parent_key {
                    if col_lookup.contains_key(pk.as_str()) && !needed_col_keys.contains(pk) {
                        needed_col_keys.insert(pk.clone());
                        added_parent = true;
                    }
                }
            }
        }
    }

    let categories: Vec<Category> = preview
        .collections
        .iter()
        .filter(|c| needed_col_keys.contains(&c.key))
        .map(|c| Category {
            id: CategoryId(format!("zot_{}", c.key)),
            name: c.name.clone(),
            parent_id: c
                .parent_key
                .as_ref()
                .filter(|pk| needed_col_keys.contains(pk.as_str()))
                .map(|pk| CategoryId(format!("zot_{pk}"))),
            inclusion_rule: "从 Zotero 10 Local API 只读映射导入。".to_string(),
            exemplars: Vec::new(),
        })
        .collect();

    let mut papers = Vec::with_capacity(chosen_items.len());
    let mut copied_pdfs = 0usize;
    let mut warnings = Vec::new();

    for it in chosen_items {
        let mut pdf_path: Option<String> = None;
        if req.copy_pdf_attachments {
            if let Some(att) = it.pdf_attachments.first() {
                match fetch_and_copy_attachment_pdf(
                    req.port,
                    &req.server_id,
                    &att.key,
                    workspace_dir,
                ) {
                    Ok(copied) => {
                        pdf_path = Some(copied.to_string_lossy().into_owned());
                        copied_pdfs += 1;
                    }
                    Err(e) => {
                        warnings.push(format!("「{}」未复制 PDF：{}", it.title, e.message));
                    }
                }
            }
        }

        let cats: Vec<CategoryId> = if it.collection_keys.is_empty() {
            vec![CategoryId("inbox".to_string())]
        } else {
            it.collection_keys
                .iter()
                .filter(|ck| needed_col_keys.contains(ck.as_str()))
                .map(|ck| CategoryId(format!("zot_{ck}")))
                .collect()
        };

        papers.push(Paper {
            id: PaperId(format!("zot_{}", it.key)),
            title: it.title.clone(),
            title_zh: String::new(),
            authors: if it.authors.is_empty() {
                "Zotero 导入".to_string()
            } else {
                it.authors.clone()
            },
            venue: it.venue.clone(),
            year: it.year,
            doi: it.doi.clone(),
            url: String::new(),
            categories: if cats.is_empty() {
                vec![CategoryId("inbox".to_string())]
            } else {
                cats
            },
            tags: it.tags.clone(),
            reading: ReadingStatus::Unread,
            reading_confirmed_at: None,
            starred: false,
            in_reading: false,
            in_deep_read: false,
            pdf_path,
            translated_pdf_path: None,
            abstract_text: it.abstract_text.clone(),
            keywords: Vec::new(),
            handwritten_note: String::new(),
            evidence: Vec::new(),
        });
    }

    let imported_categories = categories.len();
    let imported_papers = papers.len();
    Ok(PreparedZoteroBatch {
        title: format!("从 Zotero 10 导入 {imported_papers} 篇文献 / {imported_categories} 个专题"),
        summary: format!("经 Local API 只读拉取并复制 {copied_pdfs} 份 PDF 副本至 RLA 工作区。"),
        categories,
        papers,
        imported_categories,
        imported_papers,
        copied_pdfs,
        warnings,
    })
}

pub fn execute_zotero_batch_import(
    app: &mut WorkbenchApp<SqliteStorage>,
    batch: PreparedZoteroBatch,
) -> Result<(String, usize, usize, usize, Vec<String>), RlaError> {
    let op_id = match app
        .dispatch(AppCommand::BatchImport {
            title: batch.title,
            summary: batch.summary,
            categories: batch.categories,
            papers: batch.papers,
        })?
        .into_iter()
        .next()
    {
        Some(AppEvent::ProposalApplied(receipt)) => receipt.op_id.0,
        _ => {
            return Err(RlaError::new(
                ErrorCode::StorageIntegrityError,
                "unexpected response from BatchImport",
                "Inspect workspace SQLite state.",
            ))
        }
    };
    Ok((
        op_id,
        batch.imported_categories,
        batch.imported_papers,
        batch.copied_pdfs,
        batch.warnings,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;
    use std::thread;
    use tempfile::TempDir;

    #[test]
    fn decode_file_uri_handles_windows_and_unix_utf8_paths() {
        let win = decode_file_uri_for_platform(
            "file:///C:/Users/Alice/Zotero/storage/ABCD1234/%E8%AE%BA%E6%96%87%201.pdf",
            true,
        )
        .unwrap();
        assert_eq!(
            win,
            PathBuf::from(r"C:/Users/Alice/Zotero/storage/ABCD1234/论文 1.pdf")
        );

        let unix = decode_file_uri_for_platform(
            "file:///Users/alice/Zotero/storage/ABCD1234/paper%201.pdf",
            false,
        )
        .unwrap();
        assert_eq!(
            unix,
            PathBuf::from("/Users/alice/Zotero/storage/ABCD1234/paper 1.pdf")
        );

        assert!(decode_file_uri_for_platform("https://example.com/a.pdf", true).is_err());
    }

    fn path_to_file_uri(p: &Path) -> String {
        let s = p.to_string_lossy().replace('\\', "/");
        if s.starts_with('/') {
            format!("file://{s}")
        } else {
            format!("file:///{s}")
        }
    }

    #[test]
    fn mock_zotero_local_api_probe_preview_import_and_undo_work() {
        let temp = TempDir::new().unwrap();
        let zot_pdf = temp.path().join("sample.pdf");
        fs::write(&zot_pdf, b"%PDF-1.4\n%%EOF\n").unwrap();
        let file_uri = path_to_file_uri(&zot_pdf);

        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let server_id = "TESTZOT12345";

        let collections_json = serde_json::json!([
            { "key": "COLROOT1", "data": { "key": "COLROOT1", "name": "Electrocatalysis", "parentCollection": false } },
            { "key": "COLCHLD1", "data": { "key": "COLCHLD1", "name": "Single-Atom", "parentCollection": "COLROOT1" } }
        ])
        .to_string();
        let items_json = serde_json::json!([
            {
                "key": "ITEM0001",
                "data": {
                    "key": "ITEM0001",
                    "itemType": "journalArticle",
                    "title": "Real Zotero Study",
                    "creators": [{"firstName": "H.", "lastName": "Chen"}],
                    "publicationTitle": "Nat. Catal.",
                    "date": "2025-04-01",
                    "DOI": "10.1038/zotero-mock",
                    "abstractNote": "Mock abstract text.",
                    "tags": [{"tag": "Ni-N4"}],
                    "collections": ["COLCHLD1"]
                }
            },
            {
                "key": "ATT00001",
                "data": {
                    "key": "ATT00001",
                    "itemType": "attachment",
                    "parentItem": "ITEM0001",
                    "contentType": "application/pdf",
                    "filename": "sample.pdf",
                    "linkMode": "imported_file"
                }
            }
        ])
        .to_string();

        let handle = thread::spawn(move || {
            for _ in 0..10 {
                let Ok((mut sock, _)) = listener.accept() else {
                    break;
                };
                let mut buf = [0u8; 2048];
                let n = sock.read(&mut buf).unwrap_or(0);
                let req = String::from_utf8_lossy(&buf[..n]);
                let target = req.lines().next().unwrap_or("").split_whitespace().nth(1).unwrap_or("");
                let resp = if target == "/api/" {
                    format!(
                        "HTTP/1.1 200 OK\r\nZotero-API-Version: 3\r\nZotero-Server-ID: {server_id}\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{{}}"
                    )
                } else if target.starts_with("/api/users/0/items?limit=1") {
                    format!(
                        "HTTP/1.1 200 OK\r\nZotero-API-Version: 3\r\nZotero-Server-ID: {server_id}\r\nTotal-Results: 1\r\nContent-Length: 2\r\nConnection: close\r\n\r\n[]"
                    )
                } else if target.starts_with("/api/users/0/collections") {
                    format!(
                        "HTTP/1.1 200 OK\r\nZotero-API-Version: 3\r\nZotero-Server-ID: {server_id}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{collections_json}",
                        collections_json.len()
                    )
                } else if target == "/api/users/0/items/ATT00001/file" {
                    format!(
                        "HTTP/1.1 302 Found\r\nZotero-API-Version: 3\r\nZotero-Server-ID: {server_id}\r\nLocation: {file_uri}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                    )
                } else {
                    format!(
                        "HTTP/1.1 200 OK\r\nZotero-API-Version: 3\r\nZotero-Server-ID: {server_id}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{items_json}",
                        items_json.len()
                    )
                };
                let _ = sock.write_all(resp.as_bytes());
            }
        });

        let probe = probe_zotero_local(port);
        assert!(probe.running);
        assert_eq!(probe.server_id.as_deref(), Some(server_id));
        assert_eq!(probe.item_count_hint, Some(1));

        let preview = preview_zotero_library(port).unwrap();
        assert_eq!(preview.collections.len(), 2);
        assert_eq!(preview.items.len(), 1);
        assert_eq!(preview.items[0].pdf_attachments.len(), 1);

        let ws_dir = temp.path().join("rla-ws");
        fs::create_dir_all(&ws_dir).unwrap();
        let storage = SqliteStorage::init_new(&ws_dir.join("rla.sqlite3"), "ws-zot").unwrap();
        let mut app = WorkbenchApp::new(storage);
        app.dispatch(AppCommand::EnsureBaseInboxCategory).unwrap();

        let req = ZoteroImportRequestDto {
            port,
            server_id: server_id.to_string(),
            selected_collection_keys: vec!["COLCHLD1".to_string()],
            selected_item_keys: vec!["ITEM0001".to_string()],
            copy_pdf_attachments: true,
        };
        let batch = prepare_zotero_batch_import(&preview, &req, &ws_dir).unwrap();
        let (op_id, cats_n, papers_n, pdfs_n, warnings) =
            execute_zotero_batch_import(&mut app, batch).unwrap();
        assert_eq!(cats_n, 2); // child + auto-included parent!
        assert_eq!(papers_n, 1);
        assert_eq!(pdfs_n, 1);
        assert!(warnings.is_empty());

        let listed = match app.dispatch(AppCommand::ListPapers).unwrap().into_iter().next() {
            Some(AppEvent::PapersListed(p)) => p,
            _ => panic!("expected PapersListed"),
        };
        assert_eq!(listed.len(), 1);
        let copied_pdf = listed[0].pdf_path.as_deref().unwrap();
        assert!(Path::new(copied_pdf).exists());
        // Original Zotero PDF remains untouched
        assert!(zot_pdf.exists());

        // 1-click Undo removes imported Zotero papers cleanly
        app.dispatch(AppCommand::UndoOperation {
            op_id: rla_domain::OpId(op_id),
        })
        .unwrap();
        let after_undo = match app.dispatch(AppCommand::ListPapers).unwrap().into_iter().next() {
            Some(AppEvent::PapersListed(p)) => p,
            _ => panic!("expected PapersListed"),
        };
        assert!(after_undo.is_empty());
        drop(handle);
    }

    #[test]
    fn parse_windows_zotero_listening_ports_extracts_exact_pid_port() {
        let tasklist_csv = r#""zotero.exe","4812","Console","1","312,000 K""#;
        let netstat_out = "\
  TCP    127.0.0.1:23119        0.0.0.0:0              LISTENING       4812\n\
  TCP    127.0.0.1:29016        0.0.0.0:0              LISTENING       9416\n\
  TCP    127.0.0.1:24501        0.0.0.0:0              LISTENING       4812\n";
        let (running, ports) = parse_windows_zotero_listening_ports(tasklist_csv, netstat_out);
        assert!(running);
        assert_eq!(ports, vec![23119, 24501]);

        let (not_running, empty_ports) = parse_windows_zotero_listening_ports("INFO: No tasks", netstat_out);
        assert!(!not_running);
        assert!(empty_ports.is_empty());
    }

    #[test]
    fn parse_lsof_and_ss_listening_ports_extract_loopback_ports() {
        let lsof_out = "\
COMMAND   PID USER   FD   TYPE DEVICE SIZE/OFF NODE NAME\n\
zotero   4120 user   52u  IPv4 0xabc      0t0  TCP 127.0.0.1:23119 (LISTEN)\n\
zotero   4120 user   53u  IPv6 0xdef      0t0  TCP [::1]:24502 (LISTEN)\n\
zotero   4120 user   54u  IPv4 0x111      0t0  TCP 192.168.1.5:8080 (LISTEN)\n";
        assert_eq!(parse_lsof_listening_ports(lsof_out), vec![23119, 24502]);

        let ss_out = "\
State   Recv-Q  Send-Q  Local Address:Port   Peer Address:Port  Process\n\
LISTEN  0       128     127.0.0.1:23119      0.0.0.0:*          users:((\"zotero-bin\",pid=4120,fd=52))\n\
LISTEN  0       128     127.0.0.1:29999      0.0.0.0:*          users:((\"other\",pid=9999,fd=12))\n\
LISTEN  0       128     [::1]:24503          [::]:*             users:((\"zotero-bin\",pid=4120,fd=55))\n";
        let mut pids = HashSet::new();
        pids.insert(4120);
        assert_eq!(parse_ss_listening_ports(ss_out, &pids), vec![23119, 24503]);
    }

    #[test]
    fn probe_detects_local_api_disabled_via_connector_ping() {
        use std::net::TcpListener;
        use std::thread;

        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let handle = thread::spawn(move || {
            for _ in 0..2 {
                let Ok((mut sock, _)) = listener.accept() else {
                    break;
                };
                let mut buf = [0u8; 1024];
                let n = sock.read(&mut buf).unwrap_or(0);
                let req = String::from_utf8_lossy(&buf[..n]);
                let target = req.lines().next().unwrap_or("").split_whitespace().nth(1).unwrap_or("");
                let resp = if target == "/connector/ping" {
                    "HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}"
                } else {
                    "HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                };
                let _ = sock.write_all(resp.as_bytes());
            }
        });

        let probe = probe_zotero_port(port, true, Some(true));
        assert!(!probe.running);
        assert_eq!(probe.status_kind, "local_api_disabled");
        assert!(probe.setup_hint.contains("允许此计算机上的其他应用与 Zotero 通信"));
        let _ = handle.join();
    }

    #[test]
    fn non_paper_zotero_filter_skips_chartero_and_empty_placeholders_while_keeping_real_papers() {
        let chartero = ZoteroFilterInput {
            item_type: "journalArticle",
            title: "Chartero",
            authors: "",
            venue: "",
            doi: "",
            abstract_text: "{\"history\":[]}",
            extra: "",
            tags: &[],
            pdf_count: 0,
        };
        assert!(classify_non_paper_zotero_item(&chartero)
            .is_some_and(|r| r.contains("Chartero")));

        let better_notes = ZoteroFilterInput {
            item_type: "note",
            title: "[Better Notes] Default Template",
            authors: "",
            venue: "",
            doi: "",
            abstract_text: "",
            extra: "",
            tags: &[],
            pdf_count: 0,
        };
        assert!(classify_non_paper_zotero_item(&better_notes).is_some());

        let json_blob = ZoteroFilterInput {
            item_type: "webpage",
            title: "Plugin Data",
            authors: "",
            venue: "",
            doi: "",
            abstract_text: "{\"k\":1}",
            extra: "",
            tags: &[],
            pdf_count: 0,
        };
        assert!(classify_non_paper_zotero_item(&json_blob)
            .is_some_and(|r| r.contains("JSON")));

        let stub = ZoteroFilterInput {
            item_type: "journalArticle",
            title: "Import Stub",
            authors: "",
            venue: "",
            doi: "",
            abstract_text: "",
            extra: "",
            tags: &[],
            pdf_count: 0,
        };
        assert!(classify_non_paper_zotero_item(&stub).is_some());

        let pdf_only = ZoteroFilterInput {
            item_type: "journalArticle",
            title: "Scanned Study",
            authors: "",
            venue: "",
            doi: "",
            abstract_text: "",
            extra: "",
            tags: &[],
            pdf_count: 1,
        };
        assert_eq!(classify_non_paper_zotero_item(&pdf_only), None);

        let meta_only = ZoteroFilterInput {
            item_type: "journalArticle",
            title: "Single-Atom Rh Catalysis",
            authors: "A. Author",
            venue: "JACS",
            doi: "10.1021/jacs.0001",
            abstract_text: "Real abstract.",
            extra: "",
            tags: &[],
            pdf_count: 0,
        };
        assert_eq!(classify_non_paper_zotero_item(&meta_only), None);

        let temp = TempDir::new().unwrap();
        let preview = ZoteroPreviewDto {
            server_id: "SID".to_string(),
            port: 23119,
            collections: vec![ZoteroCollectionDto {
                key: "C1".to_string(),
                name: "Col 1".to_string(),
                parent_key: None,
                item_count: 1,
            }],
            items: vec![
                ZoteroItemPreviewDto {
                    key: "REAL1".to_string(),
                    item_type: "journalArticle".to_string(),
                    title: "Real Paper".to_string(),
                    authors: "A. Author".to_string(),
                    venue: "Nat. Catal.".to_string(),
                    year: 2026,
                    doi: "10.1038/x".to_string(),
                    abstract_text: "Abstract".to_string(),
                    tags: vec![],
                    collection_keys: vec!["C1".to_string()],
                    pdf_attachments: vec![],
                    non_paper_reason: None,
                },
                ZoteroItemPreviewDto {
                    key: "STUB1".to_string(),
                    item_type: "journalArticle".to_string(),
                    title: "Chartero".to_string(),
                    authors: String::new(),
                    venue: String::new(),
                    year: 2026,
                    doi: String::new(),
                    abstract_text: String::new(),
                    tags: vec![],
                    collection_keys: vec!["C1".to_string()],
                    pdf_attachments: vec![],
                    non_paper_reason: Some("Chartero 插件阅读历史记录".to_string()),
                },
            ],
            filtered_out_count: 1,
        };
        let req = ZoteroImportRequestDto {
            port: 23119,
            server_id: "SID".to_string(),
            selected_collection_keys: vec!["C1".to_string()],
            selected_item_keys: vec![],
            copy_pdf_attachments: false,
        };
        let batch = prepare_zotero_batch_import(&preview, &req, temp.path()).unwrap();
        assert_eq!(batch.papers.len(), 1);
        assert_eq!(batch.papers[0].id.0, "zot_REAL1");
    }
}
