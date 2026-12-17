use std::collections::HashSet;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::thread;
use std::time::{Duration, Instant};

use rla_app::read_bounded_pdf_bytes;
use rla_domain::{compute_sha256_hex, ErrorCode, RlaError, TranslatorConfig};
use serde::{Deserialize, Serialize};

use crate::proc_util::{build_background_command, resolve_executable, split_command_line};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TranslatorSidecarProbeDto {
    pub available: bool,
    pub resolved_path: Option<String>,
    pub engine_kind: String,
    pub message: String,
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

pub fn detect_translator_sidecar(custom_cli_path: &str) -> TranslatorSidecarProbeDto {
    let trimmed = custom_cli_path.trim();
    if !trimmed.is_empty() {
        let parts = split_command_line(trimmed);
        if let Some(first) = parts.first() {
            if let Some(found) = resolve_executable(first) {
                let kind = classify_engine_kind(&found);
                return TranslatorSidecarProbeDto {
                    available: true,
                    resolved_path: Some(found.display().to_string()),
                    engine_kind: kind.clone(),
                    message: format!("已检测自定义翻译引擎（{kind}）"),
                };
            }
        }
        return TranslatorSidecarProbeDto {
            available: false,
            resolved_path: None,
            engine_kind: "custom".to_string(),
            message: format!("未找到指定的自定义翻译命令：{trimmed}"),
        };
    }

    if let Ok(exe) = std::env::current_exe() {
        if let Some(parent) = exe.parent() {
            for candidate in ["rla-pdf-translator", "pdf2zh_next", "pdf2zh", "babeldoc"] {
                for suffix in ["", ".exe", ".cmd"] {
                    let p = parent.join(format!("{candidate}{suffix}"));
                    if p.is_file() {
                        let kind = classify_engine_kind(&p);
                        return TranslatorSidecarProbeDto {
                            available: true,
                            resolved_path: Some(p.display().to_string()),
                            engine_kind: kind.clone(),
                            message: format!("已检测同目录内置 Sidecar（{kind}）"),
                        };
                    }
                }
            }
        }
    }

    for candidate in ["pdf2zh_next", "pdf2zh", "babeldoc"] {
        if let Some(found) = resolve_executable(candidate) {
            let kind = classify_engine_kind(&found);
            return TranslatorSidecarProbeDto {
                available: true,
                resolved_path: Some(found.display().to_string()),
                engine_kind: kind.clone(),
                message: format!("已从本机 PATH 检测到 Sidecar 翻译引擎（{kind}）"),
            };
        }
    }

    TranslatorSidecarProbeDto {
        available: false,
        resolved_path: None,
        engine_kind: "none".to_string(),
        message: "尚未安装独立 Sidecar 翻译引擎；可在本机安装 pdf2zh / babeldoc 或指定路径，或在阅读器手动关联已有译文 PDF".to_string(),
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

fn build_sidecar_args(
    engine_kind: &str,
    config: &TranslatorConfig,
    input_pdf: &Path,
    output_dir: &Path,
) -> Vec<String> {
    let in_str = input_pdf.to_string_lossy().into_owned();
    let out_str = output_dir.to_string_lossy().into_owned();
    match engine_kind {
        "babeldoc" => vec![
            "--files".to_string(),
            in_str,
            "--output".to_string(),
            out_str,
            "--lang-in".to_string(),
            "en".to_string(),
            "--lang-out".to_string(),
            "zh".to_string(),
        ],
        "pdf2zh" | "pdf2zh_next" => {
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
                _ => {
                    args.push("-s".to_string());
                    args.push("deepl".to_string());
                }
            }
            args
        }
        _ => vec![
            "--input".to_string(),
            in_str,
            "--output-dir".to_string(),
            out_str,
            "--layout".to_string(),
            config.output_layout.clone(),
        ],
    }
}

pub fn run_sidecar_translation(
    probe: &TranslatorSidecarProbeDto,
    config: &TranslatorConfig,
    input_pdf: &Path,
    workspace_dir: &Path,
    paper_id: &str,
    ephemeral_api_key: Option<&str>,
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
    ));

    let mut cmd = build_background_command(exe_path, &args);
    cmd.current_dir(workspace_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    cmd.env("OLLAMA_HOST", config.ollama_url.trim());
    cmd.env("OLLAMA_MODEL", config.ollama_model.trim());
    if let Some(key) = ephemeral_api_key.map(str::trim).filter(|k| !k.is_empty()) {
        match config.service.as_str() {
            "deepseek" => {
                cmd.env("DEEPSEEK_API_KEY", key);
                cmd.env("OPENAI_API_KEY", key);
            }
            "deepl" => {
                cmd.env("DEEPL_AUTH_KEY", key);
            }
            _ => {
                cmd.env("OPENAI_API_KEY", key);
            }
        }
    }

    let mut child = cmd.spawn().map_err(|e| {
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("启动 Sidecar 翻译进程失败：{e}"),
            "确认外部翻译引擎可执行且与当前系统兼容。",
        )
    })?;

    let start = Instant::now();
    let timeout = Duration::from_secs(180);
    let exit_status = loop {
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
            let _ = child.kill();
            let _ = child.wait();
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "Sidecar 翻译进程超过 180 秒仍未结束，已安全终止",
                "检查本地模型服务是否过慢或更换服务后端后重试。",
            ));
        }
        thread::sleep(Duration::from_millis(120));
    };

    if !exit_status.success() {
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("Sidecar 翻译进程异常退出（退出码 {:?}）", exit_status.code()),
            "检查本地 Ollama / API Key 或 Sidecar 命令行参数设置。",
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
            RlaError::new(
                ErrorCode::NotFound,
                "Sidecar 进程结束但未在暂存目录发现输出 PDF",
                "确认 Sidecar 命令支持将译文输出到指定目录。",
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

        let probe = detect_translator_sidecar(&fake_cli.display().to_string());
        assert!(probe.available);
        let cfg = TranslatorConfig::default();
        let out = run_sidecar_translation(&probe, &cfg, &orig_pdf, &ws, "p01", None).unwrap();
        assert!(out.exists());
        let bytes = read_bounded_pdf_bytes(&out).unwrap();
        assert!(bytes.starts_with(b"%PDF-1.4"));
    }
}
