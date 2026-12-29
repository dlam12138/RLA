use std::collections::BTreeSet;
use std::io::Write;
use std::process::Stdio;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::diagnostics::SessionDiagnostics;
use crate::proc_util::{build_background_command, detect_system_proxy, resolve_executable};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RemoteModelsResultDto {
    pub ok: bool,
    pub source: String,
    pub models: Vec<String>,
    pub message: String,
}

fn is_allowed_model_endpoint(raw_url: &str) -> Result<String, String> {
    let trimmed = raw_url.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return Err("模型接口地址不能为空".to_string());
    }
    let lower = trimmed.to_ascii_lowercase();
    let is_https = lower.starts_with("https://");
    let is_loopback_http = lower.starts_with("http://127.0.0.1")
        || lower.starts_with("http://localhost");
    if !is_https && !is_loopback_http {
        return Err("出于安全边界限制，远端模型接口仅允许 HTTPS，或本机 127.0.0.1 / localhost 回环 HTTP".to_string());
    }
    if trimmed.chars().any(|c| c.is_control()) {
        return Err("模型接口地址包含非法控制字符".to_string());
    }
    Ok(trimmed.to_string())
}

fn build_models_endpoint_url(base_url: &str, protocol: &str) -> Result<String, String> {
    let clean = is_allowed_model_endpoint(base_url)?;
    let lower = clean.to_ascii_lowercase();
    match protocol.trim().to_ascii_lowercase().as_str() {
        "ollama" => {
            if lower.ends_with("/api/tags") {
                Ok(clean)
            } else {
                Ok(format!("{clean}/api/tags"))
            }
        }
        "anthropic" => {
            if lower.ends_with("/models") {
                Ok(clean)
            } else if lower.ends_with("/v1") {
                Ok(format!("{clean}/models"))
            } else {
                Ok(format!("{clean}/v1/models"))
            }
        }
        _ => {
            // OpenAI-compatible gateways often expose `/v1/models`; bare loopback host:port
            // (e.g. http://127.0.0.1:3425) maps to `/v1/models` first, with `/models` fallback.
            if lower.ends_with("/models") {
                Ok(clean)
            } else if lower.ends_with("/v1") {
                Ok(format!("{clean}/models"))
            } else if let Some(after_scheme) = lower.split_once("://").map(|(_, rest)| rest) {
                if !after_scheme.contains('/') {
                    if after_scheme.contains("deepseek.com") {
                        Ok(format!("{clean}/models"))
                    } else {
                        Ok(format!("{clean}/v1/models"))
                    }
                } else {
                    Ok(format!("{clean}/models"))
                }
            } else {
                Ok(format!("{clean}/models"))
            }
        }
    }
}

pub fn parse_models_payload(raw_json: &str) -> Result<Vec<String>, String> {
    let val: Value =
        serde_json::from_str(raw_json).map_err(|e| format!("解析模型列表 JSON 失败：{e}"))?;

    if let Some(err_msg) = val
        .get("error")
        .and_then(|e| e.get("message").or(Some(e)))
        .and_then(Value::as_str)
    {
        return Err(format!("接口返回错误：{err_msg}"));
    }

    let mut out = BTreeSet::new();
    if let Some(arr) = val.get("data").and_then(Value::as_array) {
        for item in arr {
            if let Some(id) = item
                .get("id")
                .or_else(|| item.get("name"))
                .and_then(Value::as_str)
            {
                let s = id.trim();
                if !s.is_empty() {
                    out.insert(s.to_string());
                }
            }
        }
    }
    if out.is_empty() {
        if let Some(arr) = val.get("models").and_then(Value::as_array) {
            for item in arr {
                if let Some(name) = item
                    .get("name")
                    .or_else(|| item.get("id"))
                    .and_then(Value::as_str)
                {
                    let s = name.trim();
                    if !s.is_empty() {
                        out.insert(s.to_string());
                    }
                }
            }
        }
    }

    Ok(out.into_iter().take(48).collect())
}

fn sanitize_curl_header_val(raw: &str) -> String {
    raw.chars()
        .filter(|c| !c.is_control() && *c != '"')
        .collect::<String>()
        .trim()
        .to_string()
}

fn execute_models_request(
    curl_path: &std::path::Path,
    target_url: &str,
    api_key: Option<&str>,
    proto_lower: &str,
) -> Result<(u16, String, String), String> {
    let mut cfg_lines = vec![
        format!("url = \"{}\"", sanitize_curl_header_val(target_url)),
        "header = \"Accept: application/json\"".to_string(),
    ];
    if target_url.to_ascii_lowercase().starts_with("https://") {
        if let Some(proxy) = detect_system_proxy() {
            cfg_lines.push(format!("proxy = \"{}\"", sanitize_curl_header_val(&proxy)));
            cfg_lines.push("noproxy = \"127.0.0.1,localhost,::1\"".to_string());
        }
    }
    if let Some(k) = api_key.map(str::trim).filter(|k| !k.is_empty()) {
        let clean_k = sanitize_curl_header_val(k);
        if proto_lower == "anthropic" {
            cfg_lines.push(format!("header = \"x-api-key: {clean_k}\""));
            cfg_lines.push("header = \"anthropic-version: 2023-06-01\"".to_string());
        } else {
            cfg_lines.push(format!("header = \"Authorization: Bearer {clean_k}\""));
        }
    }

    let args = vec![
        "--silent".to_string(),
        "--show-error".to_string(),
        "--max-time".to_string(),
        "12".to_string(),
        "--write-out".to_string(),
        "\n__RLA_STATUS__:%{http_code}".to_string(),
        "-K".to_string(),
        "-".to_string(),
    ];

    let mut cmd = build_background_command(curl_path, &args);
    cmd.stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("启动 curl 拉取模型目录失败：{e}"))?;

    if let Some(mut stdin) = child.stdin.take() {
        let cfg_blob = cfg_lines.join("\n") + "\n";
        let _ = stdin.write_all(cfg_blob.as_bytes());
    }

    let out = child
        .wait_with_output()
        .map_err(|e| format!("等待模型列表响应失败：{e}"))?;

    let raw_stdout = String::from_utf8_lossy(&out.stdout).to_string();
    let stderr_str = String::from_utf8_lossy(&out.stderr).trim().to_string();
    let (body, status_code) = if let Some((b, s)) = raw_stdout.rsplit_once("\n__RLA_STATUS__:") {
        (b.to_string(), s.trim().parse::<u16>().unwrap_or(0))
    } else {
        (raw_stdout, 0)
    };
    if !out.status.success() && status_code == 0 {
        let snippet: String = stderr_str.chars().take(180).collect();
        return Err(if snippet.is_empty() {
            format!("远端模型目录请求失败（退出码 {:?}）", out.status.code())
        } else {
            format!("远端模型目录请求失败：{snippet}")
        });
    }
    Ok((status_code, body, stderr_str))
}

pub fn fetch_remote_models(
    base_url: &str,
    api_key: Option<&str>,
    protocol: &str,
) -> RemoteModelsResultDto {
    let diag = SessionDiagnostics::global();
    let mut target_url = match build_models_endpoint_url(base_url, protocol) {
        Ok(u) => u,
        Err(msg) => {
            diag.record("models", "warn", &msg, Some(base_url));
            return RemoteModelsResultDto {
                ok: false,
                source: "invalid".to_string(),
                models: Vec::new(),
                message: msg,
            };
        }
    };

    let Some(curl_path) = resolve_executable("curl") else {
        let msg = "系统未检测到 curl 可执行文件，无法实时拉取模型列表".to_string();
        diag.record("models", "error", &msg, None);
        return RemoteModelsResultDto {
            ok: false,
            source: "no-curl".to_string(),
            models: Vec::new(),
            message: msg,
        };
    };

    let proto_lower = protocol.trim().to_ascii_lowercase();
    let (mut status_code, mut stdout_str, mut stderr_str) =
        match execute_models_request(&curl_path, &target_url, api_key, &proto_lower) {
            Ok(v) => v,
            Err(msg) => {
                diag.record("models", "error", &msg, Some(&target_url));
                return RemoteModelsResultDto {
                    ok: false,
                    source: "io-error".to_string(),
                    models: Vec::new(),
                    message: msg,
                };
            }
        };

    // Fallback: if bare host returned 404 on `/v1/models`, retry once on `/models`
    if status_code == 404 && target_url.ends_with("/v1/models") && proto_lower != "ollama" {
        let alt_url = format!("{}/models", &target_url[..target_url.len() - "/v1/models".len()]);
        if let Ok((alt_status, alt_body, alt_err)) =
            execute_models_request(&curl_path, &alt_url, api_key, &proto_lower)
        {
            if alt_status == 200 {
                target_url = alt_url;
                status_code = alt_status;
                stdout_str = alt_body;
                stderr_str = alt_err;
            }
        }
    }

    if status_code >= 400 || status_code == 0 {
        let snippet: String = if !stdout_str.trim().is_empty() {
            stdout_str.trim().chars().take(180).collect()
        } else {
            stderr_str.chars().take(180).collect()
        };
        let msg = if snippet.is_empty() {
            format!("远端模型目录请求失败（HTTP {status_code}）")
        } else {
            format!("远端模型目录请求失败（HTTP {status_code}）：{snippet}")
        };
        diag.record("models", "warn", &msg, Some(&target_url));
        return RemoteModelsResultDto {
            ok: false,
            source: "http-error".to_string(),
            models: Vec::new(),
            message: msg,
        };
    }

    match parse_models_payload(&stdout_str) {
        Ok(models) if !models.is_empty() => {
            let msg = format!("已从 {target_url} 同步 {} 个模型", models.len());
            diag.record("models", "info", &msg, None);
            RemoteModelsResultDto {
                ok: true,
                source: target_url,
                models,
                message: msg,
            }
        }
        Ok(_) => {
            let msg = format!("{target_url} 未返回可用模型列表");
            diag.record("models", "warn", &msg, None);
            RemoteModelsResultDto {
                ok: false,
                source: target_url,
                models: Vec::new(),
                message: msg,
            }
        }
        Err(err_msg) => {
            diag.record("models", "warn", &err_msg, Some(&target_url));
            RemoteModelsResultDto {
                ok: false,
                source: target_url,
                models: Vec::new(),
                message: err_msg,
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_models_payload_handles_deepseek_openai_and_ollama() {
        let deepseek_json = r#"{"object":"list","data":[{"id":"deepseek-flash","object":"model"},{"id":"deepseek-v4-pro","object":"model"}]}"#;
        let parsed = parse_models_payload(deepseek_json).unwrap();
        assert_eq!(
            parsed,
            vec!["deepseek-flash".to_string(), "deepseek-v4-pro".to_string()]
        );

        let ollama_json = r#"{"models":[{"name":"qwen3:14b"},{"name":"qwen2.5:14b"}]}"#;
        let ollama_parsed = parse_models_payload(ollama_json).unwrap();
        assert_eq!(
            ollama_parsed,
            vec!["qwen2.5:14b".to_string(), "qwen3:14b".to_string()]
        );
    }

    #[test]
    fn rejects_insecure_non_loopback_http_url() {
        let res = fetch_remote_models("http://example.com/v1", None, "openai");
        assert!(!res.ok);
        assert!(res.message.contains("HTTPS"));
    }

    #[test]
    fn normalizes_models_endpoint_urls_for_local_gateways_and_deepseek() {
        assert_eq!(
            build_models_endpoint_url("http://127.0.0.1:3425", "openai").unwrap(),
            "http://127.0.0.1:3425/v1/models"
        );
        assert_eq!(
            build_models_endpoint_url("http://127.0.0.1:3425/v1", "openai").unwrap(),
            "http://127.0.0.1:3425/v1/models"
        );
        assert_eq!(
            build_models_endpoint_url("http://127.0.0.1:15721", "anthropic").unwrap(),
            "http://127.0.0.1:15721/v1/models"
        );
        assert_eq!(
            build_models_endpoint_url("https://api.deepseek.com", "openai").unwrap(),
            "https://api.deepseek.com/models"
        );
        assert_eq!(
            build_models_endpoint_url("http://127.0.0.1:11434", "ollama").unwrap(),
            "http://127.0.0.1:11434/api/tags"
        );
    }
}
