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

use crate::diagnostics::SessionDiagnostics;
use crate::proc_util::{build_background_command, resolve_executable, split_command_line};

const PDF2ZH_V1_9_11_WITH_ASSETS_URL: &str =
    "https://github.com/PDFMathTranslate/PDFMathTranslate/releases/download/v1.9.11/pdf2zh-v1.9.11-with-assets-win64.zip";
const PDF2ZH_V1_9_11_LITE_URL: &str =
    "https://github.com/PDFMathTranslate/PDFMathTranslate/releases/download/v1.9.11/pdf2zh-v1.9.11-win64.zip";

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

pub fn install_sidecar_from_zip_source(
    method: &str,
    version_tag: &str,
    source_url_or_path: &str,
    app_config_dir: &Path,
) -> Result<SidecarInstallResultDto, RlaError> {
    let diag = SessionDiagnostics::global();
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
        let lower_src = source_url_or_path.trim().to_ascii_lowercase();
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
                format!("开始下载独立翻译引擎 ({method})：{source_url_or_path}"),
                None,
            );
            let out = build_background_command(
                &curl,
                &[
                    "-fL".to_string(),
                    "--retry".to_string(),
                    "2".to_string(),
                    "--connect-timeout".to_string(),
                    "20".to_string(),
                    "--max-time".to_string(),
                    "600".to_string(),
                    "-o".to_string(),
                    zip_path.display().to_string(),
                    source_url_or_path.trim().to_string(),
                ],
            )
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .output()
            .map_err(|e| {
                RlaError::new(
                    ErrorCode::ExternalConnectorOffline,
                    format!("启动 curl 下载 Sidecar 失败：{e}"),
                    "检查网络连接。",
                )
            })?;
            if !out.status.success() {
                let err_txt: String = String::from_utf8_lossy(&out.stderr).chars().take(240).collect();
                diag.record("translator", "error", "Sidecar 下载失败", Some(&err_txt));
                return Err(RlaError::new(
                    ErrorCode::ExternalConnectorOffline,
                    format!("下载翻译引擎压缩包失败：{err_txt}"),
                    "若当前网络受限，可在设置填写本机已有引擎路径，或切换 PyPI 独立环境安装。",
                ));
            }
        } else {
            let local_src = Path::new(source_url_or_path.trim());
            fs::copy(local_src, &zip_path).map_err(|e| {
                RlaError::new(
                    ErrorCode::IoError,
                    format!("复制本地 Sidecar 压缩包失败：{e}"),
                    "确认源文件可读。",
                )
            })?;
        }

        let zip_bytes = fs::read(&zip_path).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("读取下载的压缩包失败：{e}"),
                "重试下载。",
            )
        })?;
        let sha = compute_sha256_hex(&zip_bytes);
        let size_bytes = zip_bytes.len() as u64;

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
                extracted.display().to_string(),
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
            let err_txt: String = String::from_utf8_lossy(&tar_out.stderr).chars().take(240).collect();
            diag.record("translator", "error", "Sidecar 解压失败", Some(&err_txt));
            return Err(RlaError::new(
                ErrorCode::IoError,
                format!("解压翻译引擎压缩包失败：{err_txt}"),
                "压缩包可能不完整，请重新下载。",
            ));
        }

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
            format!("已下载并启用独立翻译引擎 {version_tag}（SHA-256 {}…）", &sha[..12])
        } else {
            "下载解压完成，但未能自动探测到入口二进制，请在高级设置核对路径".to_string()
        };
        diag.record("translator", "info", &msg, probe.resolved_path.as_deref());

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

fn install_sidecar_via_pypi_venv(app_config_dir: &Path) -> Result<SidecarInstallResultDto, RlaError> {
    let diag = SessionDiagnostics::global();
    let sidecars_root = managed_sidecar_root(app_config_dir);
    fs::create_dir_all(&sidecars_root).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("创建 Sidecar 目录失败：{e}"),
            "检查写入权限。",
        )
    })?;
    let venv_dir = sidecars_root.join("venv");

    if let Some(uv) = resolve_executable("uv") {
        diag.record("translator", "info", "使用 uv 在隔离 venv 安装 pdf2zh-next", None);
        if !venv_dir.exists() {
            let out = build_background_command(&uv, &["venv".to_string(), venv_dir.display().to_string()])
                .stdin(Stdio::null())
                .output()
                .map_err(|e| {
                    RlaError::new(ErrorCode::ExternalConnectorOffline, format!("uv venv 失败：{e}"), "检查 Python 环境。")
                })?;
            if !out.status.success() {
                let err_txt: String = String::from_utf8_lossy(&out.stderr).chars().take(240).collect();
                return Err(RlaError::new(ErrorCode::ExternalConnectorOffline, format!("创建隔离 venv 失败：{err_txt}"), "改用 GitHub 独立包下载。"));
            }
        }
        let venv_python = if cfg!(target_os = "windows") {
            venv_dir.join("Scripts").join("python.exe")
        } else {
            venv_dir.join("bin").join("python")
        };
        let inst = build_background_command(
            &uv,
            &[
                "pip".to_string(),
                "install".to_string(),
                "--python".to_string(),
                venv_python.display().to_string(),
                "pdf2zh-next".to_string(),
            ],
        )
        .stdin(Stdio::null())
        .output()
        .map_err(|e| {
            RlaError::new(ErrorCode::ExternalConnectorOffline, format!("uv pip install 失败：{e}"), "检查网络连接。")
        })?;
        if !inst.status.success() {
            let err_txt: String = String::from_utf8_lossy(&inst.stderr).chars().take(240).collect();
            diag.record("translator", "error", "uv 安装 pdf2zh-next 失败", Some(&err_txt));
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("安装 pdf2zh-next 失败：{err_txt}"),
                "检查网络连接，或使用 GitHub Windows 独立包。",
            ));
        }
    } else if let Some(py) = resolve_executable("python") {
        diag.record("translator", "info", "使用 python -m venv 在隔离目录安装 pdf2zh-next", None);
        if !venv_dir.exists() {
            let out = build_background_command(
                &py,
                &["-m".to_string(), "venv".to_string(), venv_dir.display().to_string()],
            )
            .stdin(Stdio::null())
            .output()
            .map_err(|e| {
                RlaError::new(ErrorCode::ExternalConnectorOffline, format!("python venv 失败：{e}"), "检查 Python 环境。")
            })?;
            if !out.status.success() {
                let err_txt: String = String::from_utf8_lossy(&out.stderr).chars().take(240).collect();
                return Err(RlaError::new(ErrorCode::ExternalConnectorOffline, format!("创建隔离 venv 失败：{err_txt}"), "改用 GitHub 独立包下载。"));
            }
        }
        let venv_python = if cfg!(target_os = "windows") {
            venv_dir.join("Scripts").join("python.exe")
        } else {
            venv_dir.join("bin").join("python")
        };
        let inst = build_background_command(
            &venv_python,
            &["-m".to_string(), "pip".to_string(), "install".to_string(), "pdf2zh-next".to_string()],
        )
        .stdin(Stdio::null())
        .output()
        .map_err(|e| {
            RlaError::new(ErrorCode::ExternalConnectorOffline, format!("pip install 失败：{e}"), "检查网络连接。")
        })?;
        if !inst.status.success() {
            let err_txt: String = String::from_utf8_lossy(&inst.stderr).chars().take(240).collect();
            diag.record("translator", "error", "pip 安装 pdf2zh-next 失败", Some(&err_txt));
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("pip 安装 pdf2zh-next 失败：{err_txt}"),
                "检查网络连接，或使用 GitHub Windows 独立包。",
            ));
        }
    } else {
        return Err(RlaError::new(
            ErrorCode::NotFound,
            "系统未检测到 uv 或 Python，无法安装独立 PyPI 环境",
            "Windows 推荐选择上方「独立便携包（含内置资源）」直接下载。",
        ));
    }

    let probe = detect_translator_sidecar("", Some(app_config_dir));
    let msg = if probe.available {
        "已在应用隔离虚拟环境中安装并启用 pdf2zh-next".to_string()
    } else {
        "PyPI 环境已安装，但未发现可执行入口，请在高级设置中确认路径".to_string()
    };
    diag.record("translator", "info", &msg, probe.resolved_path.as_deref());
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
    app_config_dir: &Path,
) -> Result<SidecarInstallResultDto, RlaError> {
    if method == "pypi-venv" {
        return install_sidecar_via_pypi_venv(app_config_dir);
    }
    let override_url = std::env::var("RLA_SIDECAR_ZIP_URL")
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());
    let (version, default_url) = match method {
        "github-lite" => ("v1.9.11-lite", PDF2ZH_V1_9_11_LITE_URL),
        _ => ("v1.9.11-with-assets", PDF2ZH_V1_9_11_WITH_ASSETS_URL),
    };
    let url = override_url.as_deref().unwrap_or(default_url);
    install_sidecar_from_zip_source(method, version, url, app_config_dir)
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

    let diag = SessionDiagnostics::global();
    diag.record(
        "translator",
        "info",
        format!("启动 Sidecar 翻译进程：{} ({})", exe_path.display(), config.service),
        Some(paper_id),
    );

    let mut child = cmd.spawn().map_err(|e| {
        let msg = format!("启动 Sidecar 翻译进程失败：{e}");
        diag.record("translator", "error", &msg, None);
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            msg,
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
            diag.record("translator", "error", "Sidecar 翻译进程超时终止 (>180s)", Some(paper_id));
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                "Sidecar 翻译进程超过 180 秒仍未结束，已安全终止",
                "检查本地模型服务是否过慢或更换服务后端后重试。",
            ));
        }
        thread::sleep(Duration::from_millis(120));
    };

    if !exit_status.success() {
        let msg = format!("Sidecar 翻译进程异常退出（退出码 {:?}）", exit_status.code());
        let mut stderr_snip = String::new();
        if let Some(mut err_pipe) = child.stderr.take() {
            use std::io::Read;
            let _ = err_pipe.read_to_string(&mut stderr_snip);
        }
        let clipped: String = stderr_snip.trim().chars().take(280).collect();
        diag.record("translator", "error", &msg, Some(&clipped));
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            msg,
            "检查本地 Ollama / API Key 或 Sidecar 命令行参数设置，或在诊断日志导出排查详情。",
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

        let probe = detect_translator_sidecar(&fake_cli.display().to_string(), None);
        assert!(probe.available);
        let cfg = TranslatorConfig::default();
        let out = run_sidecar_translation(&probe, &cfg, &orig_pdf, &ws, "p01", None).unwrap();
        assert!(out.exists());
        let bytes = read_bounded_pdf_bytes(&out).unwrap();
        assert!(bytes.starts_with(b"%PDF-1.4"));
    }

    #[test]
    fn install_sidecar_from_local_zip_verifies_sha256_and_detects_binary() {
        let Some(tar) = resolve_executable("tar") else {
            return;
        };
        let dir = TempDir::new().unwrap();
        let src_dir = dir.path().join("pkg-src");
        let cfg_dir = dir.path().join("app-cfg");
        fs::create_dir_all(&src_dir).unwrap();
        fs::create_dir_all(&cfg_dir).unwrap();

        let bin_name = if cfg!(target_os = "windows") {
            "pdf2zh.cmd"
        } else {
            "pdf2zh"
        };
        fs::write(src_dir.join(bin_name), "@echo off\r\n").unwrap();

        let zip_file = dir.path().join("fake-sidecar.zip");
        let tar_status = build_background_command(
            &tar,
            &[
                "-a".to_string(),
                "-cf".to_string(),
                zip_file.display().to_string(),
                "-C".to_string(),
                src_dir.display().to_string(),
                bin_name.to_string(),
            ],
        )
        .output()
        .unwrap();
        assert!(tar_status.status.success(), "tar archive creation failed");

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
}
