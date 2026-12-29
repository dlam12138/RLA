//! Dynamic local LLM gateway detector (zero new Cargo deps).
//!
//! Discovery order:
//! 1. Live OS listening sockets + process names (`lsof` / `ss` on Unix, `tasklist` + `netstat` on Windows)
//! 2. Read-only config files (`settings.json` port/listen fields only — NEVER reads API keys/secrets)
//! 3. Well-known fallback ports (`port_probe`) when not already discovered by layers 1–2.

use std::collections::{BTreeMap, HashSet};
#[cfg(any(target_os = "windows", test))]
use std::collections::HashMap;
use std::net::{IpAddr, Ipv4Addr, SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::Stdio;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::diagnostics::SessionDiagnostics;
use crate::models::parse_models_payload;
use crate::proc_util::{build_background_command, resolve_executable};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LocalGatewayItemDto {
    pub id: String,
    pub kind: String,
    pub label: String,
    pub base_url: String,
    pub protocol: String,
    pub supported_protocols: Vec<String>,
    pub port: u16,
    pub pid: Option<u32>,
    pub process_name: Option<String>,
    /// `"process_socket"` | `"config_file"` | `"saved"` | `"port_probe"`
    pub detected_via: String,
    pub running: bool,
    pub requires_auth: bool,
    pub latency_ms: Option<u32>,
    pub models: Vec<String>,
    pub model_count: usize,
    pub status_message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LocalGatewayProbeReportDto {
    pub scanned_at_ms: u64,
    pub gateways: Vec<LocalGatewayItemDto>,
    pub message: String,
}

#[derive(Debug, Clone)]
struct GatewayClassification {
    kind: &'static str,
    label: &'static str,
    default_protocol: &'static str,
    supported_protocols: &'static [&'static str],
}

fn classify_gateway_process(proc_name: &str) -> Option<GatewayClassification> {
    let low = proc_name.trim().to_ascii_lowercase();
    if low.is_empty() {
        return None;
    }
    if low.contains("magpie") {
        return Some(GatewayClassification {
            kind: "magpie",
            label: "Magpie",
            default_protocol: "openai",
            supported_protocols: &["openai", "anthropic"],
        });
    }
    if low.contains("cc-switch") || low.contains("ccswitch") {
        return Some(GatewayClassification {
            kind: "cc-switch",
            label: "CC Switch",
            default_protocol: "anthropic",
            supported_protocols: &["anthropic", "openai"],
        });
    }
    if low.contains("ollama") {
        return Some(GatewayClassification {
            kind: "ollama",
            label: "Ollama",
            default_protocol: "ollama",
            supported_protocols: &["ollama", "openai"],
        });
    }
    if low.contains("lmstudio") || low.contains("lm-studio") || low == "lms" || low == "lms.exe" {
        return Some(GatewayClassification {
            kind: "lmstudio",
            label: "LM Studio",
            default_protocol: "openai",
            supported_protocols: &["openai"],
        });
    }
    if low.contains("llama-server") || low.contains("llama_server") {
        return Some(GatewayClassification {
            kind: "llamacpp",
            label: "llama.cpp Server",
            default_protocol: "openai",
            supported_protocols: &["openai"],
        });
    }
    let generics: &[(&str, &str)] = &[
        ("cliproxy", "CLIProxyAPI"),
        ("one-api", "One API"),
        ("new-api", "New API"),
        ("litellm", "LiteLLM"),
        ("vllm", "vLLM"),
        ("sglang", "SGLang"),
        ("mlx_lm", "MLX LM"),
        ("sub2api", "Sub2API"),
        ("claude-code-router", "Claude Code Router"),
        ("bifrost", "Bifrost"),
    ];
    for (needle, label) in generics {
        if low.contains(needle) {
            return Some(GatewayClassification {
                kind: "generic",
                label,
                default_protocol: "openai",
                supported_protocols: &["openai", "anthropic"],
            });
        }
    }
    None
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct DiscoveredSocket {
    pub process_name: String,
    pub pid: u32,
    pub port: u16,
}

fn parse_host_port_to_loopback_port(addr: &str) -> Option<u16> {
    let trimmed = addr.trim();
    let port_str = trimmed
        .strip_prefix("127.0.0.1:")
        .or_else(|| trimmed.strip_prefix("[::1]:"))
        .or_else(|| trimmed.strip_prefix("localhost:"))
        .or_else(|| trimmed.strip_prefix("0.0.0.0:"))
        .or_else(|| trimmed.strip_prefix("[::]:"))
        .or_else(|| trimmed.strip_prefix("*:"))?;
    let port: u16 = port_str.parse().ok()?;
    (port > 0).then_some(port)
}

#[cfg(any(not(target_os = "windows"), test))]
pub(crate) fn parse_lsof_gateway_listeners(raw: &str) -> Vec<DiscoveredSocket> {
    let mut out = Vec::new();
    let mut seen = HashSet::new();
    for line in raw.lines().skip(1) {
        let trimmed = line.trim();
        if trimmed.is_empty() || !trimmed.contains("(LISTEN)") {
            continue;
        }
        let tokens: Vec<&str> = trimmed.split_whitespace().collect();
        if tokens.len() < 9 {
            continue;
        }
        let proc_name = tokens[0].to_string();
        let Ok(pid) = tokens[1].parse::<u32>() else {
            continue;
        };
        let Some(listen_idx) = tokens.iter().position(|t| *t == "(LISTEN)") else {
            continue;
        };
        if listen_idx == 0 {
            continue;
        }
        let Some(port) = parse_host_port_to_loopback_port(tokens[listen_idx - 1]) else {
            continue;
        };
        if seen.insert((pid, port)) {
            out.push(DiscoveredSocket {
                process_name: proc_name,
                pid,
                port,
            });
        }
    }
    out
}

#[cfg(any(not(target_os = "windows"), test))]
pub(crate) fn parse_ss_gateway_listeners(raw: &str) -> Vec<DiscoveredSocket> {
    let mut out = Vec::new();
    let mut seen = HashSet::new();
    for line in raw.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() || !trimmed.contains("LISTEN") {
            continue;
        }
        let tokens: Vec<&str> = trimmed.split_whitespace().collect();
        if tokens.len() < 5 {
            continue;
        }
        let Some(port) = parse_host_port_to_loopback_port(tokens[3]) else {
            continue;
        };
        let mut proc_name = String::new();
        let mut pid = 0u32;
        if let Some(users_start) = trimmed.find("users:((") {
            let sub = &trimmed[users_start + 8..];
            if let Some(q1) = sub.find('"') {
                if let Some(q2) = sub[q1 + 1..].find('"') {
                    proc_name = sub[q1 + 1..q1 + 1 + q2].to_string();
                }
            }
            if let Some(pidx) = sub.find("pid=") {
                let digits: String = sub[pidx + 4..]
                    .chars()
                    .take_while(|c| c.is_ascii_digit())
                    .collect();
                pid = digits.parse().unwrap_or(0);
            }
        }
        if !proc_name.is_empty() && seen.insert((pid, port)) {
            out.push(DiscoveredSocket {
                process_name: proc_name,
                pid,
                port,
            });
        }
    }
    out
}

#[cfg(any(target_os = "windows", test))]
pub(crate) fn parse_windows_gateway_listeners(
    tasklist_csv: &str,
    netstat_out: &str,
) -> Vec<DiscoveredSocket> {
    let mut pid_to_name: HashMap<u32, String> = HashMap::new();
    for line in tasklist_csv.lines() {
        let trimmed = line.trim();
        if !trimmed.starts_with('"') {
            continue;
        }
        let cols: Vec<&str> = trimmed.split("\",\"").collect();
        if cols.len() >= 2 {
            let exe = cols[0].trim_matches('"').to_string();
            if let Ok(pid) = cols[1].trim_matches('"').parse::<u32>() {
                pid_to_name.insert(pid, exe);
            }
        }
    }
    let mut out = Vec::new();
    let mut seen = HashSet::new();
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
        let Some(proc_name) = pid_to_name.get(&pid) else {
            continue;
        };
        let Some(port) = parse_host_port_to_loopback_port(tokens[1]) else {
            continue;
        };
        if seen.insert((pid, port)) {
            out.push(DiscoveredSocket {
                process_name: proc_name.clone(),
                pid,
                port,
            });
        }
    }
    out
}

fn discover_os_gateway_listeners() -> Vec<DiscoveredSocket> {
    #[cfg(target_os = "windows")]
    {
        let (Some(tasklist), Some(netstat)) = (
            resolve_executable("tasklist"),
            resolve_executable("netstat"),
        ) else {
            return Vec::new();
        };
        let Ok(tl_out) = build_background_command(
            &tasklist,
            &["/FO".to_string(), "CSV".to_string(), "/NH".to_string()],
        )
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output() else {
            return Vec::new();
        };
        let Ok(ns_out) = build_background_command(
            &netstat,
            &["-ano".to_string(), "-p".to_string(), "TCP".to_string()],
        )
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output() else {
            return Vec::new();
        };
        parse_windows_gateway_listeners(
            &String::from_utf8_lossy(&tl_out.stdout),
            &String::from_utf8_lossy(&ns_out.stdout),
        )
    }
    #[cfg(not(target_os = "windows"))]
    {
        if let Some(lsof) = resolve_executable("lsof") {
            if let Ok(out) = build_background_command(
                &lsof,
                &[
                    "-nP".to_string(),
                    "-iTCP".to_string(),
                    "-sTCP:LISTEN".to_string(),
                ],
            )
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .output()
            {
                let parsed = parse_lsof_gateway_listeners(&String::from_utf8_lossy(&out.stdout));
                if !parsed.is_empty() {
                    return parsed;
                }
            }
        }
        if let Some(ss) = resolve_executable("ss") {
            if let Ok(out) = build_background_command(&ss, &["-tlnp".to_string()])
                .stdin(Stdio::null())
                .stdout(Stdio::piped())
                .stderr(Stdio::null())
                .output()
            {
                if out.status.success() {
                    return parse_ss_gateway_listeners(&String::from_utf8_lossy(&out.stdout));
                }
            }
        }
        Vec::new()
    }
}

fn parse_port_from_value(v: &Value) -> Option<u16> {
    if let Some(n) = v.as_u64() {
        return u16::try_from(n).ok().filter(|p| *p > 0);
    }
    if let Some(s) = v.as_str() {
        let trimmed = s.trim();
        if let Ok(p) = trimmed.parse::<u16>() {
            return (p > 0).then_some(p);
        }
        // Handle listen strings like "127.0.0.1:3425" or ":3425"
        if let Some(idx) = trimmed.rfind(':') {
            if let Ok(p) = trimmed[idx + 1..].parse::<u16>() {
                return (p > 0).then_some(p);
            }
        }
    }
    None
}

/// Read-only extraction of non-sensitive port field from Magpie `settings.json`.
pub(crate) fn parse_magpie_settings_json(raw: &str) -> Option<u16> {
    let val: Value = serde_json::from_str(raw).ok()?;
    val.get("port")
        .or_else(|| val.get("server").and_then(|s| s.get("port")))
        .or_else(|| val.get("gateway").and_then(|g| g.get("port")))
        .or_else(|| val.get("listen"))
        .and_then(parse_port_from_value)
}

/// Read-only extraction of non-sensitive port field from CC Switch `settings.json`.
pub(crate) fn parse_cc_switch_settings_json(raw: &str) -> Option<u16> {
    let val: Value = serde_json::from_str(raw).ok()?;
    val.get("proxyPort")
        .or_else(|| val.get("proxy").and_then(|p| p.get("port")))
        .or_else(|| val.get("localProxy").and_then(|p| p.get("port")))
        .or_else(|| val.get("listen_port"))
        .or_else(|| val.get("port"))
        .and_then(parse_port_from_value)
}

fn user_home_dir() -> Option<PathBuf> {
    std::env::var_os("HOME")
        .or_else(|| std::env::var_os("USERPROFILE"))
        .map(PathBuf::from)
}

fn read_bounded_json_file(path: &PathBuf) -> Option<String> {
    let meta = std::fs::metadata(path).ok()?;
    if !meta.is_file() || meta.len() > 256 * 1024 {
        return None;
    }
    std::fs::read_to_string(path).ok()
}

fn extract_loopback_port_from_url(raw_url: &str) -> Option<u16> {
    let trimmed = raw_url.trim();
    let lower = trimmed.to_ascii_lowercase();
    let rest = lower
        .strip_prefix("http://127.0.0.1:")
        .or_else(|| lower.strip_prefix("http://localhost:"))?;
    let port_str: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
    let port: u16 = port_str.parse().ok()?;
    (port > 0).then_some(port)
}

fn default_base_url_for(port: u16, protocol: &str) -> String {
    match protocol {
        "ollama" | "anthropic" => format!("http://127.0.0.1:{port}"),
        _ => format!("http://127.0.0.1:{port}/v1"),
    }
}

#[derive(Debug, Clone)]
struct ProbeCandidate {
    kind: String,
    label: String,
    port: u16,
    protocol: String,
    supported_protocols: Vec<String>,
    base_url: String,
    pid: Option<u32>,
    process_name: Option<String>,
    detected_via: String,
}

fn detection_rank(via: &str) -> u8 {
    match via {
        "process_socket" => 0,
        "config_file" => 1,
        "saved" => 2,
        _ => 3,
    }
}

fn upsert_candidate(map: &mut BTreeMap<u16, ProbeCandidate>, cand: ProbeCandidate) {
    match map.get(&cand.port) {
        Some(existing) if detection_rank(&existing.detected_via) <= detection_rank(&cand.detected_via) => {}
        _ => {
            map.insert(cand.port, cand);
        }
    }
}

fn tcp_port_open(port: u16, timeout: Duration) -> bool {
    let addr = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), port);
    TcpStream::connect_timeout(&addr, timeout).is_ok()
}

fn curl_get_with_status(url: &str, token: Option<&str>, anthropic_headers: bool) -> Option<(u16, String)> {
    let curl = resolve_executable("curl")?;
    let mut cfg = vec![
        format!(
            "url = \"{}\"",
            url.chars()
                .filter(|c| !c.is_control() && *c != '"')
                .collect::<String>()
        ),
        "header = \"Accept: application/json\"".to_string(),
    ];
    if let Some(tok) = token.map(str::trim).filter(|s| !s.is_empty()) {
        let clean: String = tok.chars().filter(|c| !c.is_control() && *c != '"').collect();
        if anthropic_headers {
            cfg.push(format!("header = \"x-api-key: {clean}\""));
            cfg.push("header = \"anthropic-version: 2023-06-01\"".to_string());
        } else {
            cfg.push(format!("header = \"Authorization: Bearer {clean}\""));
        }
    }
    let args = vec![
        "--silent".to_string(),
        "--max-time".to_string(),
        "2".to_string(),
        "--write-out".to_string(),
        "\n__RLA_STATUS__:%{http_code}".to_string(),
        "-K".to_string(),
        "-".to_string(),
    ];
    let mut cmd = build_background_command(&curl, &args);
    cmd.stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    let mut child = cmd.spawn().ok()?;
    if let Some(mut stdin) = child.stdin.take() {
        use std::io::Write as _;
        let _ = stdin.write_all((cfg.join("\n") + "\n").as_bytes());
    }
    let out = child.wait_with_output().ok()?;
    let combined = String::from_utf8_lossy(&out.stdout).to_string();
    let (body, status_str) = combined.rsplit_once("\n__RLA_STATUS__:")?;
    let status = status_str.trim().parse::<u16>().ok()?;
    if status == 0 {
        return None;
    }
    Some((status, body.trim().to_string()))
}

fn probe_single_candidate(cand: ProbeCandidate, token: Option<&str>) -> LocalGatewayItemDto {
    let started = Instant::now();
    if !tcp_port_open(cand.port, Duration::from_millis(180)) {
        return LocalGatewayItemDto {
            id: format!("{}-{}", cand.kind, cand.port),
            kind: cand.kind,
            label: cand.label,
            base_url: cand.base_url,
            protocol: cand.protocol,
            supported_protocols: cand.supported_protocols,
            port: cand.port,
            pid: cand.pid,
            process_name: cand.process_name,
            detected_via: cand.detected_via,
            running: false,
            requires_auth: false,
            latency_ms: None,
            models: Vec::new(),
            model_count: 0,
            status_message: format!("未监听端口 :{}", cand.port),
        };
    }

    let mut running = false;
    let mut requires_auth = false;
    let mut models: Vec<String> = Vec::new();
    let mut effective_protocol = cand.protocol.clone();
    let mut effective_base = cand.base_url.clone();
    let mut status_msg = String::new();

    if cand.kind == "ollama" || cand.protocol == "ollama" {
        let tags_url = format!("http://127.0.0.1:{}/api/tags", cand.port);
        if let Some((status, body)) = curl_get_with_status(&tags_url, None, false) {
            if status == 200 {
                if let Ok(parsed) = parse_models_payload(&body) {
                    models = parsed;
                    running = true;
                    effective_protocol = "ollama".to_string();
                    effective_base = format!("http://127.0.0.1:{}", cand.port);
                    status_msg = format!("Ollama 运行中 · {} 个模型", models.len());
                }
            } else if status == 401 || status == 403 {
                running = true;
                requires_auth = true;
                status_msg = "端口在线，需要鉴权 Token".to_string();
            }
        }
    }

    if !running {
        let models_url = format!("http://127.0.0.1:{}/v1/models", cand.port);
        if let Some((status, body)) = curl_get_with_status(&models_url, token, false) {
            if status == 200 {
                if let Ok(parsed) = parse_models_payload(&body) {
                    models = parsed;
                    running = true;
                    if effective_protocol == "ollama" {
                        effective_protocol = "openai".to_string();
                    }
                    if effective_protocol == "openai" {
                        effective_base = format!("http://127.0.0.1:{}/v1", cand.port);
                    }
                    status_msg = if models.is_empty() {
                        "网关在线（模型列表为空）".to_string()
                    } else {
                        format!("运行中 · {} 个可用模型", models.len())
                    };
                }
            } else if status == 401 || status == 403 {
                running = true;
                requires_auth = true;
                status_msg = "网关在线 · 需要本地 Token".to_string();
            }
        }
    }

    if !running {
        // Fallback probe for Anthropic-style proxies (e.g. CC Switch) or gateways exposing /health
        let health_url = format!("http://127.0.0.1:{}/health", cand.port);
        if let Some((status, body)) = curl_get_with_status(&health_url, token, true) {
            if status == 200 || status == 401 || status == 403 || body.starts_with('{') {
                running = true;
                requires_auth = status == 401 || status == 403;
                status_msg = if requires_auth {
                    "网关在线 · 需要本地 Token".to_string()
                } else {
                    "网关在线（健康检查通过）".to_string()
                };
            }
        }
    }

    if !running {
        let msg_url = format!("http://127.0.0.1:{}/v1/messages", cand.port);
        if let Some((status, body)) = curl_get_with_status(&msg_url, token, true) {
            if matches!(status, 200 | 400 | 401 | 403 | 405)
                && (body.starts_with('{') || status == 401 || status == 403 || status == 405)
            {
                running = true;
                requires_auth = status == 401 || status == 403;
                effective_protocol = "anthropic".to_string();
                effective_base = format!("http://127.0.0.1:{}", cand.port);
                status_msg = if requires_auth {
                    "Anthropic 网关在线 · 需要 Token".to_string()
                } else {
                    "Anthropic 网关在线".to_string()
                };
            }
        }
    }

    let latency_ms = Some(started.elapsed().as_millis().min(u32::MAX as u128) as u32);
    if !running {
        status_msg = "端口已开启但未识别为 LLM HTTP 网关".to_string();
    }

    let model_count = models.len();
    LocalGatewayItemDto {
        id: format!("{}-{}", cand.kind, cand.port),
        kind: cand.kind,
        label: cand.label,
        base_url: effective_base,
        protocol: effective_protocol,
        supported_protocols: cand.supported_protocols,
        port: cand.port,
        pid: cand.pid,
        process_name: cand.process_name,
        detected_via: cand.detected_via,
        running,
        requires_auth,
        latency_ms,
        models,
        model_count,
        status_message: status_msg,
    }
}

pub fn probe_local_gateways(
    saved_urls: &[String],
    token: Option<&str>,
) -> LocalGatewayProbeReportDto {
    let mut candidates: BTreeMap<u16, ProbeCandidate> = BTreeMap::new();

    // Layer 1: Live OS process + listening socket discovery (handles ANY custom port)
    for sock in discover_os_gateway_listeners() {
        if let Some(cls) = classify_gateway_process(&sock.process_name) {
            upsert_candidate(
                &mut candidates,
                ProbeCandidate {
                    kind: cls.kind.to_string(),
                    label: cls.label.to_string(),
                    port: sock.port,
                    protocol: cls.default_protocol.to_string(),
                    supported_protocols: cls
                        .supported_protocols
                        .iter()
                        .map(|s| (*s).to_string())
                        .collect(),
                    base_url: default_base_url_for(sock.port, cls.default_protocol),
                    pid: Some(sock.pid),
                    process_name: Some(sock.process_name),
                    detected_via: "process_socket".to_string(),
                },
            );
        }
    }

    // Layer 2: Read-only config files (port/listen fields only; never reads keys/secrets)
    let mut magpie_paths: Vec<PathBuf> = Vec::new();
    if let Some(xdg) = std::env::var_os("XDG_CONFIG_HOME").filter(|v| !v.is_empty()) {
        magpie_paths.push(PathBuf::from(xdg).join("magpie").join("settings.json"));
    }
    if let Some(home) = user_home_dir() {
        magpie_paths.push(home.join(".config").join("magpie").join("settings.json"));
        magpie_paths.push(
            home.join("Library")
                .join("Application Support")
                .join("magpie")
                .join("settings.json"),
        );
    }
    for p in magpie_paths {
        if let Some(raw) = read_bounded_json_file(&p) {
            if let Some(port) = parse_magpie_settings_json(&raw) {
                upsert_candidate(
                    &mut candidates,
                    ProbeCandidate {
                        kind: "magpie".to_string(),
                        label: "Magpie".to_string(),
                        port,
                        protocol: "openai".to_string(),
                        supported_protocols: vec!["openai".to_string(), "anthropic".to_string()],
                        base_url: default_base_url_for(port, "openai"),
                        pid: None,
                        process_name: None,
                        detected_via: "config_file".to_string(),
                    },
                );
                break;
            }
        }
    }

    if let Some(home) = user_home_dir() {
        let cc_path = home.join(".cc-switch").join("settings.json");
        if let Some(raw) = read_bounded_json_file(&cc_path) {
            if let Some(port) = parse_cc_switch_settings_json(&raw) {
                upsert_candidate(
                    &mut candidates,
                    ProbeCandidate {
                        kind: "cc-switch".to_string(),
                        label: "CC Switch".to_string(),
                        port,
                        protocol: "anthropic".to_string(),
                        supported_protocols: vec!["anthropic".to_string(), "openai".to_string()],
                        base_url: default_base_url_for(port, "anthropic"),
                        pid: None,
                        process_name: None,
                        detected_via: "config_file".to_string(),
                    },
                );
            }
        }
    }

    // Include user-saved loopback URLs
    for raw_url in saved_urls {
        if let Some(port) = extract_loopback_port_from_url(raw_url) {
            upsert_candidate(
                &mut candidates,
                ProbeCandidate {
                    kind: "generic".to_string(),
                    label: "已配置本地网关".to_string(),
                    port,
                    protocol: "openai".to_string(),
                    supported_protocols: vec!["openai".to_string(), "anthropic".to_string()],
                    base_url: raw_url.trim().trim_end_matches('/').to_string(),
                    pid: None,
                    process_name: None,
                    detected_via: "saved".to_string(),
                },
            );
        }
    }

    // Layer 3: Well-known fallback ports (only added if not already discovered above)
    let fallbacks: &[(&str, &str, u16, &str, &[&str])] = &[
        ("magpie", "Magpie", 3425, "openai", &["openai", "anthropic"]),
        ("cc-switch", "CC Switch", 15721, "anthropic", &["anthropic", "openai"]),
        ("ollama", "Ollama", 11434, "ollama", &["ollama", "openai"]),
        ("lmstudio", "LM Studio", 1234, "openai", &["openai"]),
        ("llamacpp", "llama.cpp Server", 8080, "openai", &["openai"]),
        ("generic", "LiteLLM", 4000, "openai", &["openai", "anthropic"]),
        ("generic", "CLIProxyAPI", 8317, "openai", &["openai", "anthropic"]),
    ];
    for (kind, label, port, proto, supported) in fallbacks {
        candidates.entry(*port).or_insert_with(|| ProbeCandidate {
            kind: (*kind).to_string(),
            label: (*label).to_string(),
            port: *port,
            protocol: (*proto).to_string(),
            supported_protocols: supported.iter().map(|s| (*s).to_string()).collect(),
            base_url: default_base_url_for(*port, proto),
            pid: None,
            process_name: None,
            detected_via: "port_probe".to_string(),
        });
    }

    let cand_list: Vec<ProbeCandidate> = candidates.into_values().collect();
    let mut results: Vec<LocalGatewayItemDto> = std::thread::scope(|scope| {
        let handles: Vec<_> = cand_list
            .into_iter()
            .map(|c| scope.spawn(move || probe_single_candidate(c, token)))
            .collect();
        handles
            .into_iter()
            .filter_map(|h| h.join().ok())
            .collect()
    });

    // Keep live gateways plus entries backed by explicit process/config discovery
    results.retain(|item| {
        item.running || matches!(item.detected_via.as_str(), "process_socket" | "config_file")
    });
    results.sort_by(|a, b| {
        b.running
            .cmp(&a.running)
            .then_with(|| detection_rank(&a.detected_via).cmp(&detection_rank(&b.detected_via)))
            .then_with(|| a.port.cmp(&b.port))
    });

    let live_count = results.iter().filter(|g| g.running).count();
    let message = if live_count > 0 {
        format!("已检测到 {live_count} 个运行中的本地网关/模型服务")
    } else if !results.is_empty() {
        format!("发现 {} 个本地网关配置/进程，但暂未响应 HTTP", results.len())
    } else {
        "暂未检测到运行中的本地网关（如 Magpie、CC Switch、Ollama 等），你仍可手动填写地址".to_string()
    };
    SessionDiagnostics::global().record("gateway", "info", &message, None);

    let scanned_at_ms = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64;

    LocalGatewayProbeReportDto {
        scanned_at_ms,
        gateways: results,
        message,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn classifies_known_and_generic_gateway_processes() {
        assert_eq!(classify_gateway_process("magpie").unwrap().kind, "magpie");
        assert_eq!(classify_gateway_process("Magpie.exe").unwrap().kind, "magpie");
        assert_eq!(classify_gateway_process("cc-switch").unwrap().kind, "cc-switch");
        assert_eq!(classify_gateway_process("ollama").unwrap().kind, "ollama");
        assert_eq!(classify_gateway_process("LM-Studio").unwrap().kind, "lmstudio");
        assert_eq!(classify_gateway_process("llama-server").unwrap().kind, "llamacpp");
        assert_eq!(classify_gateway_process("litellm").unwrap().kind, "generic");
        assert!(classify_gateway_process("Safari").is_none());
    }

    #[test]
    fn parses_lsof_ss_and_windows_listeners_on_custom_ports() {
        let lsof = "\
COMMAND   PID USER   FD   TYPE DEVICE SIZE/OFF NODE NAME
magpie  12345 user   10u  IPv4 0x1234      0t0  TCP 127.0.0.1:43425 (LISTEN)
ollama  23456 user   11u  IPv6 0x5678      0t0  TCP *:11434 (LISTEN)
";
        let lsof_parsed = parse_lsof_gateway_listeners(lsof);
        assert_eq!(lsof_parsed.len(), 2);
        assert_eq!(lsof_parsed[0].process_name, "magpie");
        assert_eq!(lsof_parsed[0].port, 43425);
        assert_eq!(lsof_parsed[1].port, 11434);

        let ss = "\
LISTEN 0 128 127.0.0.1:19876 0.0.0.0:* users:((\"cc-switch\",pid=889,fd=9))
";
        let ss_parsed = parse_ss_gateway_listeners(ss);
        assert_eq!(ss_parsed.len(), 1);
        assert_eq!(ss_parsed[0].process_name, "cc-switch");
        assert_eq!(ss_parsed[0].pid, 889);
        assert_eq!(ss_parsed[0].port, 19876);

        let tasklist = "\"magpie.exe\",\"4012\",\"Console\",\"1\",\"40,000 K\"\n\"other.exe\",\"999\",\"Console\",\"1\",\"10,000 K\"\n";
        let netstat = "  TCP    127.0.0.1:3499    0.0.0.0:0    LISTENING    4012\n";
        let win_parsed = parse_windows_gateway_listeners(tasklist, netstat);
        assert_eq!(win_parsed.len(), 1);
        assert_eq!(win_parsed[0].process_name, "magpie.exe");
        assert_eq!(win_parsed[0].port, 3499);
    }

    #[test]
    fn parses_magpie_and_cc_switch_settings_ports_only() {
        assert_eq!(
            parse_magpie_settings_json(r#"{"port": 4425, "api_key": "ignored"}"#),
            Some(4425)
        );
        assert_eq!(
            parse_magpie_settings_json(r#"{"listen": "127.0.0.1:5425"}"#),
            Some(5425)
        );
        assert_eq!(
            parse_cc_switch_settings_json(r#"{"proxyPort": 16721}"#),
            Some(16721)
        );
        assert_eq!(
            parse_cc_switch_settings_json(r#"{"localProxy": {"port": "17721"}}"#),
            Some(17721)
        );
    }
}
