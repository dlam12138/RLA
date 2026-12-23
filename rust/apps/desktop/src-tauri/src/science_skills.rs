//! Managed Google DeepMind `science-skills` pack for ACP agent sessions.
//!
//! Keeps skills strictly opt-in and grouped (default: `literature`) so the ACP prompt
//! stays compact and never leaks private local notes or raw PDFs outbound.

use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Stdio;

use rla_domain::{AgentConfig, ErrorCode, RlaError};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::diagnostics::SessionDiagnostics;
use crate::proc_util::{build_background_command, detect_system_proxy, resolve_executable};

const SCIENCE_SKILLS_REPO_URL: &str = "https://github.com/google-deepmind/science-skills.git";
const SCIENCE_SKILLS_TARBALL_URL: &str =
    "https://github.com/google-deepmind/science-skills/archive/refs/heads/main.tar.gz";

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScienceSkillItemDto {
    pub id: String,
    pub name: String,
    pub group: String,
    pub group_label: String,
    pub description: String,
    pub skill_md_path: String,
    pub enabled: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScienceSkillsStatusDto {
    pub installed: bool,
    pub source: String,
    pub install_dir: Option<String>,
    pub version: Option<String>,
    pub uv_available: bool,
    pub uv_path: Option<String>,
    pub git_available: bool,
    pub skill_count: usize,
    pub skills: Vec<ScienceSkillItemDto>,
    pub status_text: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScienceSkillsInstallResultDto {
    pub success: bool,
    pub status: ScienceSkillsStatusDto,
    pub message: String,
}

pub fn managed_science_skills_root(app_config_dir: &Path) -> PathBuf {
    app_config_dir.join("science-skills")
}

fn classify_skill_group(skill_id: &str) -> (&'static str, &'static str) {
    match skill_id {
        "literature_search_openalex"
        | "literature_search_arxiv"
        | "literature_search_biorxiv"
        | "literature_search_europepmc"
        | "pubmed_database"
        | "embl_ebi_ols" => ("literature", "文献检索与计量"),
        "pubchem_database" | "chembl_database" => ("chemistry", "化学与小分子"),
        "credentials" | "uv" | "workflow_skill_creator" | "predictingthepast" => {
            ("workflow", "工作流与工具")
        }
        _ => ("biology", "生物信息与结构"),
    }
}

fn parse_skill_frontmatter(raw: &str, fallback_id: &str) -> (String, String) {
    let normalized = raw.replace("\r\n", "\n");
    let Some(rest) = normalized.strip_prefix("---\n") else {
        return (fallback_id.to_string(), String::new());
    };
    let Some((front, _)) = rest.split_once("\n---") else {
        return (fallback_id.to_string(), String::new());
    };
    let mut name = fallback_id.to_string();
    let mut description = String::new();
    let mut reading_desc_block = false;
    for line in front.lines() {
        let trimmed = line.trim();
        if reading_desc_block {
            if line.starts_with(' ') || line.starts_with('\t') {
                if !trimmed.is_empty() {
                    if !description.is_empty() {
                        description.push(' ');
                    }
                    description.push_str(trimmed);
                }
                continue;
            }
            reading_desc_block = false;
        }
        if let Some(val) = trimmed.strip_prefix("name:") {
            let v = val.trim().trim_matches(|c| c == '"' || c == '\'');
            if !v.is_empty() {
                name = v.to_string();
            }
        } else if let Some(val) = trimmed.strip_prefix("description:") {
            let v = val.trim();
            if v == ">" || v == "|" || v == ">-" || v == "|-" {
                reading_desc_block = true;
                description.clear();
            } else {
                description = v.trim_matches(|c| c == '"' || c == '\'').to_string();
            }
        }
    }
    let desc_short: String = description.chars().take(180).collect();
    (name, desc_short)
}

fn read_plugin_version(root: &Path) -> Option<String> {
    let content = fs::read_to_string(root.join("plugin.json")).ok()?;
    let val: Value = serde_json::from_str(&content).ok()?;
    val.get("version")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(ToString::to_string)
}

fn locate_installed_root(app_config_dir: Option<&Path>) -> Option<(PathBuf, &'static str)> {
    if let Some(cfg_dir) = app_config_dir {
        let managed = managed_science_skills_root(cfg_dir);
        if managed.join("skills").is_dir() {
            return Some((managed, "managed"));
        }
    }
    if let Some(home) = std::env::var_os("HOME").or_else(|| std::env::var_os("USERPROFILE")) {
        let personal = PathBuf::from(home).join(".gemini").join("config").join("skills");
        if personal.is_dir() {
            let has_science = fs::read_dir(&personal)
                .ok()
                .map(|it| {
                    it.filter_map(Result::ok).any(|e| {
                        let name = e.file_name().to_string_lossy().to_string();
                        name.starts_with("literature_search_") || name == "pubchem_database"
                    })
                })
                .unwrap_or(false);
            if has_science {
                return Some((personal, "system"));
            }
        }
    }
    None
}

fn discover_skills_in_dir(skills_dir: &Path, enabled_groups: &BTreeSet<String>, enabled_ids: &BTreeSet<String>) -> Vec<ScienceSkillItemDto> {
    let Ok(entries) = fs::read_dir(skills_dir) else {
        return Vec::new();
    };
    let mut items = Vec::new();
    for entry in entries.filter_map(Result::ok) {
        let path = entry.path();
        if !path.is_dir() {
            continue;
        }
        let skill_md = path.join("SKILL.md");
        if !skill_md.is_file() {
            continue;
        }
        let id = entry.file_name().to_string_lossy().to_string();
        let (group, group_label) = classify_skill_group(&id);
        let raw = fs::read_to_string(&skill_md).unwrap_or_default();
        let (name, description) = parse_skill_frontmatter(&raw, &id);
        let enabled = if !enabled_ids.is_empty() {
            enabled_ids.contains(&id)
        } else {
            enabled_groups.contains(group)
        };
        items.push(ScienceSkillItemDto {
            id,
            name,
            group: group.to_string(),
            group_label: group_label.to_string(),
            description,
            skill_md_path: skill_md.to_string_lossy().into_owned(),
            enabled,
        });
    }
    items.sort_by(|a, b| a.group.cmp(&b.group).then_with(|| a.id.cmp(&b.id)));
    items
}

pub fn detect_science_skills(
    app_config_dir: Option<&Path>,
    cfg: &AgentConfig,
) -> ScienceSkillsStatusDto {
    let uv = resolve_executable("uv");
    let git_available = resolve_executable("git").is_some();
    let enabled_groups: BTreeSet<String> = cfg
        .enabled_science_skill_groups
        .iter()
        .map(|s| s.trim().to_ascii_lowercase())
        .filter(|s| !s.is_empty())
        .collect();
    let enabled_ids: BTreeSet<String> = cfg
        .enabled_science_skills
        .iter()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .collect();

    let Some((root, source)) = locate_installed_root(app_config_dir) else {
        return ScienceSkillsStatusDto {
            installed: false,
            source: "none".to_string(),
            install_dir: None,
            version: None,
            uv_available: uv.is_some(),
            uv_path: uv.map(|p| p.to_string_lossy().into_owned()),
            git_available,
            skill_count: 0,
            skills: Vec::new(),
            status_text: "未安装 Science Skills，可点击「安装 / 更新技能包」拉取至应用目录".to_string(),
        };
    };

    let skills_dir = if source == "managed" {
        root.join("skills")
    } else {
        root.clone()
    };
    let version = if source == "managed" {
        read_plugin_version(&root)
    } else {
        None
    };
    let skills = discover_skills_in_dir(&skills_dir, &enabled_groups, &enabled_ids);
    let enabled_count = skills.iter().filter(|s| s.enabled).count();
    let ver_label = version
        .as_deref()
        .map(|v| format!(" v{v}"))
        .unwrap_or_default();
    let status_text = format!(
        "已检测到 {} 个技能{}（当前已勾选启用 {} 个）",
        skills.len(),
        ver_label,
        enabled_count
    );

    ScienceSkillsStatusDto {
        installed: true,
        source: source.to_string(),
        install_dir: Some(root.to_string_lossy().into_owned()),
        version,
        uv_available: uv.is_some(),
        uv_path: uv.map(|p| p.to_string_lossy().into_owned()),
        git_available,
        skill_count: skills.len(),
        skills,
        status_text,
    }
}

fn copy_dir_recursive(src: &Path, dst: &Path) -> std::io::Result<()> {
    fs::create_dir_all(dst)?;
    for entry in fs::read_dir(src)? {
        let entry = entry?;
        let file_type = entry.file_type()?;
        let from = entry.path();
        let to = dst.join(entry.file_name());
        if file_type.is_dir() {
            copy_dir_recursive(&from, &to)?;
        } else if file_type.is_file() {
            fs::copy(&from, &to)?;
        }
    }
    Ok(())
}

fn apply_proxy_env(cmd: &mut std::process::Command) {
    if std::env::var_os("HTTPS_PROXY").is_none() && std::env::var_os("https_proxy").is_none() {
        if let Some(proxy) = detect_system_proxy() {
            cmd.env("HTTPS_PROXY", &proxy)
                .env("HTTP_PROXY", &proxy)
                .env("NO_PROXY", "127.0.0.1,localhost,::1");
        }
    }
}

pub fn install_or_update_science_skills(
    app_config_dir: &Path,
    cfg: &AgentConfig,
) -> Result<ScienceSkillsInstallResultDto, RlaError> {
    let diag = SessionDiagnostics::global();
    let target_dir = managed_science_skills_root(app_config_dir);

    if let Some(override_src) = std::env::var_os("RLA_SCIENCE_SKILLS_SOURCE_DIR") {
        let src = PathBuf::from(override_src);
        if !src.join("skills").is_dir() {
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                "RLA_SCIENCE_SKILLS_SOURCE_DIR 缺少 skills/ 目录",
                "检查本地测试技能包目录结构。",
            ));
        }
        if target_dir.exists() {
            let _ = fs::remove_dir_all(&target_dir);
        }
        copy_dir_recursive(&src, &target_dir).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("复制本地 Science Skills 失败：{e}"),
                "检查应用配置目录写入权限。",
            )
        })?;
        let status = detect_science_skills(Some(app_config_dir), cfg);
        let msg = format!("已从本地源安装 {} 个 Science Skills", status.skill_count);
        diag.record("acp", "info", &msg, Some(&target_dir.display().to_string()));
        return Ok(ScienceSkillsInstallResultDto {
            success: true,
            status,
            message: msg,
        });
    }

    if let Some(parent) = target_dir.parent() {
        fs::create_dir_all(parent).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("创建配置目录失败：{e}"),
                "检查应用配置目录权限。",
            )
        })?;
    }

    if let Some(git_bin) = resolve_executable("git") {
        let is_git_repo = target_dir.join(".git").is_dir();
        let args = if is_git_repo {
            vec![
                "-C".to_string(),
                target_dir.display().to_string(),
                "pull".to_string(),
                "--ff-only".to_string(),
            ]
        } else {
            if target_dir.exists() {
                let _ = fs::remove_dir_all(&target_dir);
            }
            vec![
                "clone".to_string(),
                "--depth".to_string(),
                "1".to_string(),
                SCIENCE_SKILLS_REPO_URL.to_string(),
                target_dir.display().to_string(),
            ]
        };
        let mut cmd = build_background_command(&git_bin, &args);
        cmd.stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        apply_proxy_env(&mut cmd);
        let out = cmd.output().map_err(|e| {
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("执行 git 同步 Science Skills 失败：{e}"),
                "请检查网络连接或代理设置后重试。",
            )
        })?;
        if !out.status.success() {
            let stderr = String::from_utf8_lossy(&out.stderr);
            let hint: String = stderr.trim().chars().take(240).collect();
            diag.record("acp", "error", "git 同步 Science Skills 失败", Some(&hint));
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("拉取 google-deepmind/science-skills 失败：{hint}"),
                "请确认可访问 GitHub 或已配置系统代理后重试。",
            ));
        }
    } else {
        let curl_bin = resolve_executable("curl").ok_or_else(|| {
            RlaError::new(
                ErrorCode::NotFound,
                "系统未检测到 git 或 curl，无法在线下载 Science Skills",
                "请安装 git 或 curl 后重试。",
            )
        })?;
        let tar_bin = resolve_executable("tar").ok_or_else(|| {
            RlaError::new(
                ErrorCode::NotFound,
                "系统未检测到 tar，无法解压 Science Skills 归档",
                "请安装 git 或 tar 后重试。",
            )
        })?;

        let tmp_tgz = app_config_dir.join("science-skills-download.tar.gz");
        let tmp_extract = app_config_dir.join("science-skills-extract-tmp");
        let _ = fs::remove_file(&tmp_tgz);
        let _ = fs::remove_dir_all(&tmp_extract);
        fs::create_dir_all(&tmp_extract).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("创建临时解压目录失败：{e}"),
                "检查磁盘空间和目录权限。",
            )
        })?;

        let mut curl_cmd = build_background_command(
            &curl_bin,
            &[
                "-fsSL".to_string(),
                "--max-time".to_string(),
                "90".to_string(),
                "-o".to_string(),
                tmp_tgz.display().to_string(),
                SCIENCE_SKILLS_TARBALL_URL.to_string(),
            ],
        );
        curl_cmd.stdin(Stdio::null()).stderr(Stdio::piped());
        apply_proxy_env(&mut curl_cmd);
        let curl_out = curl_cmd.output().map_err(|e| {
            let _ = fs::remove_dir_all(&tmp_extract);
            RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("下载 Science Skills 归档失败：{e}"),
                "请检查网络连接或代理设置。",
            )
        })?;
        if !curl_out.status.success() {
            let stderr = String::from_utf8_lossy(&curl_out.stderr);
            let _ = fs::remove_file(&tmp_tgz);
            let _ = fs::remove_dir_all(&tmp_extract);
            return Err(RlaError::new(
                ErrorCode::ExternalConnectorOffline,
                format!("下载 Science Skills 失败：{}", stderr.trim()),
                "请确认可访问 GitHub 后重试。",
            ));
        }

        let tar_out = build_background_command(
            &tar_bin,
            &[
                "-xzf".to_string(),
                tmp_tgz.display().to_string(),
                "-C".to_string(),
                tmp_extract.display().to_string(),
            ],
        )
        .stdin(Stdio::null())
        .stderr(Stdio::piped())
        .output()
        .map_err(|e| {
            let _ = fs::remove_file(&tmp_tgz);
            let _ = fs::remove_dir_all(&tmp_extract);
            RlaError::new(
                ErrorCode::IoError,
                format!("解压 Science Skills 失败：{e}"),
                "请检查磁盘空间。",
            )
        })?;
        let _ = fs::remove_file(&tmp_tgz);
        if !tar_out.status.success() {
            let _ = fs::remove_dir_all(&tmp_extract);
            return Err(RlaError::new(
                ErrorCode::IoError,
                "解压 Science Skills 归档失败",
                "请重试下载或改用 git 安装。",
            ));
        }

        let extracted_root = fs::read_dir(&tmp_extract)
            .ok()
            .and_then(|mut it| it.find_map(|e| e.ok().map(|x| x.path())))
            .filter(|p| p.join("skills").is_dir())
            .ok_or_else(|| {
                let _ = fs::remove_dir_all(&tmp_extract);
                RlaError::new(
                    ErrorCode::IoError,
                    "解压后的 Science Skills 归档缺少 skills/ 目录",
                    "请稍后重试。",
                )
            })?;
        if target_dir.exists() {
            let _ = fs::remove_dir_all(&target_dir);
        }
        if fs::rename(&extracted_root, &target_dir).is_err() {
            copy_dir_recursive(&extracted_root, &target_dir).map_err(|e| {
                let _ = fs::remove_dir_all(&tmp_extract);
                RlaError::new(
                    ErrorCode::IoError,
                    format!("迁移 Science Skills 目录失败：{e}"),
                    "检查配置目录权限。",
                )
            })?;
        }
        let _ = fs::remove_dir_all(&tmp_extract);
    }

    let status = detect_science_skills(Some(app_config_dir), cfg);
    let msg = format!(
        "Science Skills 已同步完成（{} 个技能{}）",
        status.skill_count,
        status
            .version
            .as_deref()
            .map(|v| format!(" · v{v}"))
            .unwrap_or_default()
    );
    diag.record("acp", "info", &msg, Some(&target_dir.display().to_string()));
    Ok(ScienceSkillsInstallResultDto {
        success: true,
        status,
        message: msg,
    })
}

pub fn build_acp_skills_prompt_section(
    app_config_dir: Option<&Path>,
    cfg: &AgentConfig,
) -> Option<String> {
    if !cfg.science_skills_enabled {
        return None;
    }
    let status = detect_science_skills(app_config_dir, cfg);
    if !status.installed {
        return None;
    }
    let enabled: Vec<&ScienceSkillItemDto> = status.skills.iter().filter(|s| s.enabled).collect();
    if enabled.is_empty() {
        return None;
    }

    let mut out = String::new();
    out.push_str("## 已启用的科研技能包（Google DeepMind Science Skills）\n");
    if status.uv_available {
        out.push_str("- 运行环境：`uv` 已就绪，可按对应 `SKILL.md` 指引执行本地科研脚本。\n");
    } else {
        out.push_str("- 运行环境：未检测到 `uv`，请仅参考 `SKILL.md` 规范说明并提醒用户按需安装 `uv`。\n");
    }
    out.push_str(
        "- 隐私红线：严禁将用户本地 `handwritten_note`、未公开私有 PDF 正文或本地 API Key 发送至外部数据库。\n",
    );
    out.push_str("- 可用技能清单（需要时再按路径读取对应 `SKILL.md`）：\n");
    for sk in enabled.iter().take(24) {
        let short_desc: String = sk.description.chars().take(96).collect();
        if short_desc.is_empty() {
            out.push_str(&format!("  * `{}`: `{}`\n", sk.name, sk.skill_md_path));
        } else {
            out.push_str(&format!(
                "  * `{}` — {} (`{}`)\n",
                sk.name, short_desc, sk.skill_md_path
            ));
        }
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    #[test]
    fn parse_skill_frontmatter_handles_folded_description() {
        let md = "---\nname: literature-search-openalex\ndescription: >\n  Query OpenAlex\n  for research papers.\n---\n# Body\n";
        let (name, desc) = parse_skill_frontmatter(md, "literature_search_openalex");
        assert_eq!(name, "literature-search-openalex");
        assert_eq!(desc, "Query OpenAlex for research papers.");
    }

    #[test]
    fn offline_install_detect_group_filter_and_prompt_section_work() {
        let tmp = TempDir::new().unwrap();
        let src = tmp.path().join("mock-skills-src");
        let cfg_dir = tmp.path().join("app-cfg");
        fs::create_dir_all(src.join("skills").join("literature_search_openalex")).unwrap();
        fs::create_dir_all(src.join("skills").join("pubchem_database")).unwrap();
        fs::write(src.join("plugin.json"), r#"{"name":"science","version":"1.4.0"}"#).unwrap();
        fs::write(
            src.join("skills").join("literature_search_openalex").join("SKILL.md"),
            "---\nname: literature-search-openalex\ndescription: Search OpenAlex papers.\n---\n",
        )
        .unwrap();
        fs::write(
            src.join("skills").join("pubchem_database").join("SKILL.md"),
            "---\nname: pubchem-database\ndescription: Query PubChem molecules.\n---\n",
        )
        .unwrap();

        std::env::set_var("RLA_SCIENCE_SKILLS_SOURCE_DIR", &src);
        let mut cfg = AgentConfig {
            science_skills_enabled: true,
            enabled_science_skill_groups: vec!["literature".to_string()],
            ..AgentConfig::default()
        };
        let res = install_or_update_science_skills(&cfg_dir, &cfg).unwrap();
        std::env::remove_var("RLA_SCIENCE_SKILLS_SOURCE_DIR");

        assert!(res.success);
        assert_eq!(res.status.version.as_deref(), Some("1.4.0"));
        assert_eq!(res.status.skill_count, 2);

        let prompt = build_acp_skills_prompt_section(Some(&cfg_dir), &cfg).unwrap();
        assert!(prompt.contains("literature-search-openalex"));
        assert!(!prompt.contains("pubchem-database"));
        assert!(prompt.contains("handwritten_note"));

        cfg.enabled_science_skills = vec!["pubchem_database".to_string()];
        let prompt2 = build_acp_skills_prompt_section(Some(&cfg_dir), &cfg).unwrap();
        assert!(prompt2.contains("pubchem-database"));
        assert!(!prompt2.contains("literature-search-openalex"));

        cfg.science_skills_enabled = false;
        assert!(build_acp_skills_prompt_section(Some(&cfg_dir), &cfg).is_none());
    }
}
