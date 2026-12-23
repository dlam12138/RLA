//! Zero-dependency OpenAlex & arXiv literature search, online DOI/title metadata enrichment,
//! and safe open-access PDF download via system `curl -K -`.
//!
//! Privacy invariant: only user-entered search queries, paper DOIs, or titles leave the machine.
//! Private `handwritten_note` text and local PDF bytes are never transmitted.

use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Stdio;

use rla_domain::{ErrorCode, RlaError};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::diagnostics::{scrub_sensitive_text, SessionDiagnostics};
use crate::proc_util::{build_background_command, detect_system_proxy, resolve_executable};

const MAX_OA_PDF_BYTES: u64 = 52_428_800; // 50 MB
const OPENALEX_SELECT: &str =
    "id,doi,title,authorships,primary_location,publication_year,abstract_inverted_index,cited_by_count,concepts,open_access,best_oa_location";

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExternalPaperDto {
    pub external_id: String,
    pub source: String,
    pub title: String,
    pub authors: String,
    pub venue: String,
    pub year: u32,
    pub doi: String,
    pub abstract_text: String,
    pub keywords: Vec<String>,
    pub url: String,
    pub pdf_url: Option<String>,
    pub cited_by_count: Option<u64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExternalSearchResultDto {
    pub query: String,
    pub source: String,
    pub papers: Vec<ExternalPaperDto>,
    pub warnings: Vec<String>,
}

fn sanitize_curl_val(raw: &str) -> String {
    raw.chars()
        .filter(|c| !c.is_control() && *c != '"')
        .collect::<String>()
        .trim()
        .to_string()
}

fn url_encode(input: &str) -> String {
    let mut out = String::with_capacity(input.len() * 2);
    for b in input.bytes() {
        if b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.' | b'~') {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{b:02X}"));
        }
    }
    out
}

fn validate_https_url(raw: &str) -> Result<String, RlaError> {
    let trimmed = raw.trim();
    if trimmed.is_empty()
        || !trimmed.to_ascii_lowercase().starts_with("https://")
        || trimmed.chars().any(char::is_control)
    {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "仅允许访问合法的 HTTPS 外部科研接口或开放获取 PDF 地址",
            "请检查 DOI 或链接格式。",
        ));
    }
    Ok(trimmed.to_string())
}

fn curl_get_text(url: &str, accept: &str, timeout_secs: u32) -> Result<String, RlaError> {
    let safe_url = validate_https_url(url)?;
    let curl = resolve_executable("curl").ok_or_else(|| {
        RlaError::new(
            ErrorCode::NotFound,
            "系统未检测到 curl 可执行文件，无法访问外部文献接口",
            "请确认系统 curl 可用后重试。",
        )
    })?;

    let mut cfg_lines = vec![
        format!("url = \"{}\"", sanitize_curl_val(&safe_url)),
        "location".to_string(),
        "fail-with-body".to_string(),
        format!("header = \"Accept: {}\"", sanitize_curl_val(accept)),
        "header = \"User-Agent: RLA-Workbench/0.1 (local-first research library)\"".to_string(),
        format!("max-time = {timeout_secs}"),
    ];
    if let Some(proxy) = detect_system_proxy() {
        cfg_lines.push(format!("proxy = \"{}\"", sanitize_curl_val(&proxy)));
        cfg_lines.push("noproxy = \"127.0.0.1,localhost,::1\"".to_string());
    }
    let cfg_data = cfg_lines.join("\n") + "\n";

    let mut cmd = build_background_command(
        &curl,
        &["-sS".to_string(), "-K".to_string(), "-".to_string()],
    );
    cmd.stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = cmd.spawn().map_err(|e| {
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("启动 curl 请求外部文献接口失败：{e}"),
            "请检查网络连接后重试。",
        )
    })?;
    if let Some(mut stdin) = child.stdin.take() {
        let _ = stdin.write_all(cfg_data.as_bytes());
    }
    let output = child.wait_with_output().map_err(|e| {
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("读取外部文献接口响应失败：{e}"),
            "请稍后重试。",
        )
    })?;
    if !output.status.success() {
        let stderr = scrub_sensitive_text(&String::from_utf8_lossy(&output.stderr));
        let stdout_snippet: String = scrub_sensitive_text(&String::from_utf8_lossy(&output.stdout))
            .trim()
            .chars()
            .take(180)
            .collect();
        let reason = if !stderr.trim().is_empty() {
            stderr.trim().chars().take(180).collect::<String>()
        } else {
            stdout_snippet
        };
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("外部文献接口请求失败：{reason}"),
            "请检查网络连接、代理设置或稍后重试（限流时可配置 OpenAlex API Key）。",
        ));
    }
    Ok(String::from_utf8_lossy(&output.stdout).into_owned())
}

pub fn normalize_doi(raw: &str) -> String {
    let s = raw.trim();
    let lower = s.to_ascii_lowercase();
    for prefix in [
        "https://doi.org/",
        "http://doi.org/",
        "https://dx.doi.org/",
        "http://dx.doi.org/",
        "doi:",
    ] {
        if lower.starts_with(prefix) {
            return s[prefix.len()..].trim().to_string();
        }
    }
    s.to_string()
}

pub fn reconstruct_openalex_abstract(inverted: Option<&Value>) -> String {
    let Some(map) = inverted.and_then(Value::as_object) else {
        return String::new();
    };
    let mut positions: BTreeMap<usize, &str> = BTreeMap::new();
    for (word, idx_val) in map {
        if let Some(arr) = idx_val.as_array() {
            for pos in arr {
                if let Some(i) = pos.as_u64() {
                    positions.insert(i as usize, word.as_str());
                }
            }
        }
    }
    let joined = positions.into_values().collect::<Vec<_>>().join(" ");
    joined.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn parse_openalex_work(work: &Value) -> Option<ExternalPaperDto> {
    let title = work
        .get("title")
        .and_then(Value::as_str)
        .map(|s| s.split_whitespace().collect::<Vec<_>>().join(" "))
        .filter(|s| !s.is_empty())?;
    let id_url = work
        .get("id")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let doi = work
        .get("doi")
        .and_then(Value::as_str)
        .map(normalize_doi)
        .unwrap_or_default();
    let authors = work
        .get("authorships")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(|a| {
                    a.get("author")
                        .and_then(|au| au.get("display_name"))
                        .and_then(Value::as_str)
                })
                .take(12)
                .collect::<Vec<_>>()
                .join(", ")
        })
        .unwrap_or_default();
    let venue = work
        .get("primary_location")
        .and_then(|loc| loc.get("source"))
        .and_then(|src| src.get("display_name"))
        .and_then(Value::as_str)
        .unwrap_or("OpenAlex")
        .to_string();
    let year = work
        .get("publication_year")
        .and_then(Value::as_u64)
        .unwrap_or(0) as u32;
    let abstract_text = reconstruct_openalex_abstract(work.get("abstract_inverted_index"));
    let keywords = work
        .get("concepts")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(|c| c.get("display_name").and_then(Value::as_str))
                .take(5)
                .map(ToString::to_string)
                .collect::<Vec<_>>()
        })
        .unwrap_or_default();
    let cited_by_count = work.get("cited_by_count").and_then(Value::as_u64);
    let pdf_url = work
        .get("best_oa_location")
        .and_then(|loc| loc.get("pdf_url"))
        .and_then(Value::as_str)
        .or_else(|| {
            work.get("primary_location")
                .and_then(|loc| loc.get("pdf_url"))
                .and_then(Value::as_str)
        })
        .filter(|u| u.to_ascii_lowercase().starts_with("https://"))
        .map(ToString::to_string);
    let landing_url = work
        .get("primary_location")
        .and_then(|loc| loc.get("landing_page_url"))
        .and_then(Value::as_str)
        .or_else(|| (!id_url.is_empty()).then_some(id_url.as_str()))
        .unwrap_or("")
        .to_string();
    let external_id = id_url
        .rsplit('/')
        .next()
        .filter(|s| !s.is_empty())
        .unwrap_or(&title)
        .to_string();

    let url = if !doi.is_empty() {
        format!("https://doi.org/{doi}")
    } else {
        landing_url
    };

    Some(ExternalPaperDto {
        external_id: format!("openalex:{external_id}"),
        source: "openalex".to_string(),
        title,
        authors,
        venue,
        year,
        doi,
        abstract_text,
        keywords,
        url,
        pdf_url,
        cited_by_count,
    })
}

pub fn parse_openalex_search_json(raw_json: &str) -> Result<Vec<ExternalPaperDto>, RlaError> {
    let val: Value = serde_json::from_str(raw_json).map_err(|e| {
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("解析 OpenAlex JSON 响应失败：{e}"),
            "请稍后重试。",
        )
    })?;
    let mut out = Vec::new();
    if let Some(results) = val.get("results").and_then(Value::as_array) {
        for item in results {
            if let Some(p) = parse_openalex_work(item) {
                out.push(p);
            }
        }
    }
    Ok(out)
}

fn decode_xml_entities(input: &str) -> String {
    input
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&apos;", "'")
        .replace("&#39;", "'")
        .replace("&amp;", "&")
}

fn extract_tag_inner(block: &str, tag: &str) -> Option<String> {
    let open_prefix = format!("<{tag}");
    let start_pos = block.find(&open_prefix)?;
    let rest = &block[start_pos + open_prefix.len()..];
    let gt = rest.find('>')?;
    let after_open = &rest[gt + 1..];
    let close_tag = format!("</{tag}>");
    let end_pos = after_open.find(&close_tag)?;
    let inner = decode_xml_entities(&after_open[..end_pos]);
    let collapsed = inner.split_whitespace().collect::<Vec<_>>().join(" ");
    (!collapsed.is_empty()).then_some(collapsed)
}

fn extract_all_tag_inner(block: &str, tag: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut cursor = block;
    let open_prefix = format!("<{tag}");
    let close_tag = format!("</{tag}>");
    while let Some(pos) = cursor.find(&open_prefix) {
        let rest = &cursor[pos + open_prefix.len()..];
        let Some(gt) = rest.find('>') else {
            break;
        };
        let after_open = &rest[gt + 1..];
        let Some(end_pos) = after_open.find(&close_tag) else {
            break;
        };
        let inner = decode_xml_entities(&after_open[..end_pos])
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ");
        if !inner.is_empty() {
            out.push(inner);
        }
        cursor = &after_open[end_pos + close_tag.len()..];
    }
    out
}

fn extract_xml_attr(tag_text: &str, attr: &str) -> Option<String> {
    let needle = format!("{attr}=\"");
    let pos = tag_text.find(&needle)?;
    let rest = &tag_text[pos + needle.len()..];
    let end = rest.find('"')?;
    Some(decode_xml_entities(&rest[..end]))
}

pub fn parse_arxiv_atom_xml(raw_xml: &str) -> Vec<ExternalPaperDto> {
    let mut papers = Vec::new();
    let mut cursor = raw_xml;
    while let Some(start) = cursor.find("<entry>") {
        let rest = &cursor[start + "<entry>".len()..];
        let Some(end) = rest.find("</entry>") else {
            break;
        };
        let entry = &rest[..end];
        cursor = &rest[end + "</entry>".len()..];

        let Some(title) = extract_tag_inner(entry, "title") else {
            continue;
        };
        let id_url = extract_tag_inner(entry, "id").unwrap_or_default();
        let arxiv_id = id_url
            .rsplit('/')
            .next()
            .unwrap_or(&title)
            .to_string();
        let authors = extract_all_tag_inner(entry, "name")
            .into_iter()
            .take(12)
            .collect::<Vec<_>>()
            .join(", ");
        let abstract_text = extract_tag_inner(entry, "summary").unwrap_or_default();
        let year = extract_tag_inner(entry, "published")
            .and_then(|s| s.get(0..4).and_then(|y| y.parse::<u32>().ok()))
            .unwrap_or(0);
        let doi = extract_tag_inner(entry, "arxiv:doi")
            .map(|d| normalize_doi(&d))
            .unwrap_or_default();
        let journal_ref = extract_tag_inner(entry, "arxiv:journal_ref");

        let mut pdf_url: Option<String> = None;
        let mut link_cursor = entry;
        while let Some(lp) = link_cursor.find("<link ") {
            let lrest = &link_cursor[lp..];
            let Some(lend) = lrest.find('>') else {
                break;
            };
            let tag = &lrest[..lend + 1];
            link_cursor = &lrest[lend + 1..];
            let is_pdf = extract_xml_attr(tag, "title").as_deref() == Some("pdf")
                || extract_xml_attr(tag, "type").as_deref() == Some("application/pdf");
            if is_pdf {
                if let Some(href) = extract_xml_attr(tag, "href") {
                    let https_href = if let Some(rest_http) = href.strip_prefix("http://") {
                        format!("https://{rest_http}")
                    } else {
                        href
                    };
                    if https_href.to_ascii_lowercase().starts_with("https://") {
                        pdf_url = Some(https_href);
                        break;
                    }
                }
            }
        }
        if pdf_url.is_none() && id_url.contains("arxiv.org/abs/") {
            let abs_id = id_url.rsplit("/abs/").next().unwrap_or("");
            if !abs_id.is_empty() {
                pdf_url = Some(format!("https://arxiv.org/pdf/{abs_id}.pdf"));
            }
        }

        let mut keywords = Vec::new();
        let mut cat_cursor = entry;
        while let Some(cp) = cat_cursor.find("<category ") {
            let crest = &cat_cursor[cp..];
            let Some(cend) = crest.find('>') else {
                break;
            };
            let tag = &crest[..cend + 1];
            cat_cursor = &crest[cend + 1..];
            if let Some(term) = extract_xml_attr(tag, "term") {
                if !keywords.contains(&term) && keywords.len() < 4 {
                    keywords.push(term);
                }
            }
        }

        let https_url = if let Some(rest_http) = id_url.strip_prefix("http://") {
            format!("https://{rest_http}")
        } else {
            id_url
        };

        papers.push(ExternalPaperDto {
            external_id: format!("arxiv:{arxiv_id}"),
            source: "arxiv".to_string(),
            title,
            authors,
            venue: journal_ref.unwrap_or_else(|| "arXiv".to_string()),
            year,
            doi,
            abstract_text,
            keywords,
            url: https_url,
            pdf_url,
            cited_by_count: None,
        });
    }
    papers
}

fn is_arxiv_id(q: &str) -> bool {
    let trimmed = q.trim();
    let body = trimmed.split('v').next().unwrap_or(trimmed);
    let Some((a, b)) = body.split_once('.') else {
        return false;
    };
    a.len() == 4
        && a.chars().all(|c| c.is_ascii_digit())
        && (4..=5).contains(&b.len())
        && b.chars().all(|c| c.is_ascii_digit())
}

fn search_openalex(
    query: &str,
    limit: u32,
    api_key: Option<&str>,
) -> Result<Vec<ExternalPaperDto>, RlaError> {
    let mut url = format!(
        "https://api.openalex.org/works?search={}&per-page={}&select={}",
        url_encode(query),
        limit.clamp(1, 25),
        OPENALEX_SELECT
    );
    if let Some(key) = api_key.map(str::trim).filter(|k| !k.is_empty()) {
        url.push_str("&api_key=");
        url.push_str(&url_encode(key));
    }
    let body = curl_get_text(&url, "application/json", 20)?;
    parse_openalex_search_json(&body)
}

fn search_arxiv(query: &str, limit: u32) -> Result<Vec<ExternalPaperDto>, RlaError> {
    let capped = limit.clamp(1, 25);
    let url = if is_arxiv_id(query) {
        format!(
            "https://export.arxiv.org/api/query?id_list={}&max_results={}",
            url_encode(query.trim()),
            capped
        )
    } else {
        format!(
            "https://export.arxiv.org/api/query?search_query=all:{}&start=0&max_results={}&sortBy=relevance",
            url_encode(query.trim()),
            capped
        )
    };
    let body = curl_get_text(&url, "application/atom+xml,text/xml", 20)?;
    Ok(parse_arxiv_atom_xml(&body))
}

fn normalize_title_tokens(title: &str) -> BTreeSet<String> {
    title
        .to_ascii_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|tok| tok.len() >= 2)
        .map(ToString::to_string)
        .collect()
}

pub fn title_similarity(a: &str, b: &str) -> f64 {
    let ta = normalize_title_tokens(a);
    let tb = normalize_title_tokens(b);
    if ta.is_empty() || tb.is_empty() {
        return 0.0;
    }
    let overlap = ta.intersection(&tb).count() as f64;
    let denom = ta.len().min(tb.len()) as f64;
    overlap / denom
}

pub fn search_external_literature(
    query: &str,
    source: &str,
    limit: u32,
    openalex_api_key: Option<&str>,
) -> Result<ExternalSearchResultDto, RlaError> {
    let trimmed = query.trim();
    if trimmed.is_empty() {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "检索关键词、DOI 或 arXiv ID 不能为空",
            "请输入要查询的学术关键词。",
        ));
    }
    let src = match source.trim().to_ascii_lowercase().as_str() {
        "openalex" => "openalex",
        "arxiv" => "arxiv",
        _ => "all",
    };

    let mut papers = Vec::new();
    let mut warnings = Vec::new();

    if src == "all" || src == "openalex" {
        match search_openalex(trimmed, limit, openalex_api_key) {
            Ok(mut list) => papers.append(&mut list),
            Err(err) => warnings.push(format!("OpenAlex 检索失败：{}", err.message)),
        }
    }
    if src == "all" || src == "arxiv" {
        match search_arxiv(trimmed, limit) {
            Ok(mut list) => papers.append(&mut list),
            Err(err) => warnings.push(format!("arXiv 检索失败：{}", err.message)),
        }
    }

    // Deduplicate by normalized DOI or lowercase alphanumeric title
    let mut seen_doi = BTreeSet::new();
    let mut seen_title = BTreeSet::new();
    let mut deduped = Vec::new();
    for p in papers {
        let doi_key = normalize_doi(&p.doi).to_ascii_lowercase();
        let title_key: String = p
            .title
            .to_ascii_lowercase()
            .chars()
            .filter(|c| c.is_alphanumeric())
            .collect();
        if !doi_key.is_empty() && !seen_doi.insert(doi_key) {
            continue;
        }
        if !title_key.is_empty() && !seen_title.insert(title_key) {
            continue;
        }
        deduped.push(p);
    }

    SessionDiagnostics::global().record(
        "app",
        "info",
        format!(
            "外部文献检索完成（source={src}, 返回 {} 篇, 警告 {}）",
            deduped.len(),
            warnings.len()
        ),
        None,
    );

    if deduped.is_empty() && !warnings.is_empty() && warnings.len() >= if src == "all" { 2 } else { 1 } {
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            warnings.join("；"),
            "请检查网络连接或稍后重试。",
        ));
    }

    Ok(ExternalSearchResultDto {
        query: trimmed.to_string(),
        source: src.to_string(),
        papers: deduped,
        warnings,
    })
}

pub fn lookup_paper_metadata_online(
    doi: &str,
    title: &str,
    openalex_api_key: Option<&str>,
) -> Result<Option<(ExternalPaperDto, String)>, RlaError> {
    let clean_doi = normalize_doi(doi);
    if !clean_doi.is_empty() {
        let mut url = format!(
            "https://api.openalex.org/works/https://doi.org/{}?select={}",
            url_encode(&clean_doi),
            OPENALEX_SELECT
        );
        if let Some(key) = openalex_api_key.map(str::trim).filter(|k| !k.is_empty()) {
            url.push_str("&api_key=");
            url.push_str(&url_encode(key));
        }
        if let Ok(raw) = curl_get_text(&url, "application/json", 18) {
            if let Ok(val) = serde_json::from_str::<Value>(&raw) {
                if let Some(found) = parse_openalex_work(&val) {
                    return Ok(Some((found, "OpenAlex (DOI)".to_string())));
                }
            }
        }
    }

    let clean_title = title.trim();
    if clean_title.len() < 8 {
        return Ok(None);
    }

    if let Ok(list) = search_openalex(clean_title, 5, openalex_api_key) {
        if let Some(best) = list
            .into_iter()
            .find(|cand| title_similarity(clean_title, &cand.title) >= 0.65)
        {
            return Ok(Some((best, "OpenAlex (标题匹配)".to_string())));
        }
    }

    if let Ok(list) = search_arxiv(clean_title, 5) {
        if let Some(best) = list
            .into_iter()
            .find(|cand| title_similarity(clean_title, &cand.title) >= 0.65)
        {
            return Ok(Some((best, "arXiv (标题匹配)".to_string())));
        }
    }

    Ok(None)
}

fn sanitize_filename_stem(raw: &str) -> String {
    let filtered: String = raw
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || matches!(c, '-' | '_') {
                c
            } else {
                '_'
            }
        })
        .take(56)
        .collect();
    let trimmed = filtered.trim_matches('_');
    if trimmed.is_empty() {
        "oa_paper".to_string()
    } else {
        trimmed.to_string()
    }
}

pub fn download_oa_pdf_to_workspace(
    pdf_url: &str,
    workspace_dir: &Path,
    stem: &str,
) -> Result<PathBuf, RlaError> {
    let safe_url = validate_https_url(pdf_url)?;
    let curl = resolve_executable("curl").ok_or_else(|| {
        RlaError::new(
            ErrorCode::NotFound,
            "系统未检测到 curl，无法下载开放获取 PDF",
            "可改为仅导入书目信息。",
        )
    })?;

    let pdf_dir = workspace_dir.join("pdfs");
    fs::create_dir_all(&pdf_dir).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("创建工作区 pdfs 目录失败：{e}"),
            "检查工作区写入权限。",
        )
    })?;

    let base_stem = sanitize_filename_stem(stem);
    let mut dest = pdf_dir.join(format!("{base_stem}.pdf"));
    let mut counter = 2u32;
    while dest.exists() {
        dest = pdf_dir.join(format!("{base_stem}_{counter}.pdf"));
        counter += 1;
    }

    let tmp_path = pdf_dir.join(format!(
        ".{base_stem}-{}-{}.tmp",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos()
    ));

    let mut cfg_lines = vec![
        format!("url = \"{}\"", sanitize_curl_val(&safe_url)),
        "location".to_string(),
        "fail".to_string(),
        format!("output = \"{}\"", sanitize_curl_val(&tmp_path.display().to_string())),
        "header = \"User-Agent: RLA-Workbench/0.1 (local-first research library)\"".to_string(),
        "max-time = 45".to_string(),
        format!("max-filesize = {MAX_OA_PDF_BYTES}"),
    ];
    if let Some(proxy) = detect_system_proxy() {
        cfg_lines.push(format!("proxy = \"{}\"", sanitize_curl_val(&proxy)));
        cfg_lines.push("noproxy = \"127.0.0.1,localhost,::1\"".to_string());
    }
    let cfg_data = cfg_lines.join("\n") + "\n";

    let mut cmd = build_background_command(
        &curl,
        &["-sS".to_string(), "-K".to_string(), "-".to_string()],
    );
    cmd.stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::piped());
    let mut child = cmd.spawn().map_err(|e| {
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("启动 OA PDF 下载失败：{e}"),
            "请检查网络连接后重试。",
        )
    })?;
    if let Some(mut stdin) = child.stdin.take() {
        let _ = stdin.write_all(cfg_data.as_bytes());
    }
    let output = child.wait_with_output().map_err(|e| {
        let _ = fs::remove_file(&tmp_path);
        RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("下载 OA PDF 异常：{e}"),
            "请重试。",
        )
    })?;
    if !output.status.success() {
        let _ = fs::remove_file(&tmp_path);
        let stderr = scrub_sensitive_text(&String::from_utf8_lossy(&output.stderr));
        return Err(RlaError::new(
            ErrorCode::ExternalConnectorOffline,
            format!("下载开放获取 PDF 失败：{}", stderr.trim()),
            "目标站点可能拦截自动下载，可取消勾选自动下载 PDF 后仅导入题录。",
        ));
    }

    let bytes_head = fs::read(&tmp_path).unwrap_or_default();
    if bytes_head.len() < 16 || !bytes_head.starts_with(b"%PDF-") {
        let _ = fs::remove_file(&tmp_path);
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            "下载内容不是有效的 PDF 文件（可能被重定向到了登录页或反爬页面）",
            "可改为仅导入题录，再手动关联 PDF。",
        ));
    }

    if fs::rename(&tmp_path, &dest).is_err() {
        let mut out = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&dest)
            .map_err(|e| {
                let _ = fs::remove_file(&tmp_path);
                RlaError::new(
                    ErrorCode::IoError,
                    format!("保存 PDF 到工作区失败：{e}"),
                    "检查磁盘空间和目录权限。",
                )
            })?;
        out.write_all(&bytes_head).map_err(|e| {
            let _ = fs::remove_file(&tmp_path);
            let _ = fs::remove_file(&dest);
            RlaError::new(
                ErrorCode::IoError,
                format!("写入 PDF 字节失败：{e}"),
                "检查磁盘空间。",
            )
        })?;
        let _ = fs::remove_file(&tmp_path);
    }

    Ok(dest)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reconstruct_openalex_abstract_orders_positions() {
        let inv: Value = serde_json::json!({
            "Single-atom": [0],
            "catalysts": [1],
            "boost": [2],
            "CO2": [3],
            "reduction.": [4]
        });
        assert_eq!(
            reconstruct_openalex_abstract(Some(&inv)),
            "Single-atom catalysts boost CO2 reduction."
        );
    }

    #[test]
    fn parse_openalex_search_json_extracts_fields_and_oa_pdf() {
        let raw = r#"{
            "results": [{
                "id": "https://openalex.org/W12345",
                "doi": "https://doi.org/10.1038/s41929-026-0001",
                "title": "Axial Ligand  Switching on Ni-N4",
                "authorships": [{"author":{"display_name":"L. Chen"}},{"author":{"display_name":"Y. Wang"}}],
                "primary_location": {"source":{"display_name":"Nat. Catal."},"landing_page_url":"https://nature.com/articles/1"},
                "best_oa_location": {"pdf_url":"https://example.org/paper.pdf"},
                "publication_year": 2026,
                "cited_by_count": 42,
                "concepts": [{"display_name":"Electrocatalysis"},{"display_name":"MOF"}],
                "abstract_inverted_index": {"Dynamic":[0],"axial":[1],"ligand.":[2]}
            }]
        }"#;
        let list = parse_openalex_search_json(raw).unwrap();
        assert_eq!(list.len(), 1);
        assert_eq!(list[0].doi, "10.1038/s41929-026-0001");
        assert_eq!(list[0].title, "Axial Ligand Switching on Ni-N4");
        assert_eq!(list[0].authors, "L. Chen, Y. Wang");
        assert_eq!(list[0].venue, "Nat. Catal.");
        assert_eq!(list[0].year, 2026);
        assert_eq!(list[0].cited_by_count, Some(42));
        assert_eq!(list[0].abstract_text, "Dynamic axial ligand.");
        assert_eq!(list[0].pdf_url.as_deref(), Some("https://example.org/paper.pdf"));
    }

    #[test]
    fn parse_arxiv_atom_xml_decodes_entities_and_builds_pdf_url() {
        let xml = r#"<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <id>http://arxiv.org/abs/2501.12345v1</id>
            <published>2025-01-20T00:00:00Z</published>
            <title>MOF &amp; Single-Atom Catalysis</title>
            <summary>Study of CO2 &lt;reduction&gt; kinetics.</summary>
            <author><name>A. Zhang</name></author>
            <author><name>B. Li</name></author>
            <category term="cond-mat.mtrl-sci" />
            <link title="pdf" href="http://arxiv.org/pdf/2501.12345v1" type="application/pdf" />
          </entry>
        </feed>"#;
        let papers = parse_arxiv_atom_xml(xml);
        assert_eq!(papers.len(), 1);
        assert_eq!(papers[0].title, "MOF & Single-Atom Catalysis");
        assert_eq!(papers[0].abstract_text, "Study of CO2 <reduction> kinetics.");
        assert_eq!(papers[0].authors, "A. Zhang, B. Li");
        assert_eq!(papers[0].year, 2025);
        assert_eq!(
            papers[0].pdf_url.as_deref(),
            Some("https://arxiv.org/pdf/2501.12345v1")
        );
        assert!(papers[0].url.starts_with("https://"));
    }

    #[test]
    fn title_similarity_and_https_guard_work() {
        assert!(title_similarity(
            "Dynamic Axial Ligand Switching on Ni-N4 Sites",
            "Dynamic Axial Ligand Switching on Atomically Dispersed Ni-N4 Sites"
        ) >= 0.65);
        assert!(title_similarity("Completely Unrelated Title", "MOF Catalysis Paper") < 0.3);
        assert!(validate_https_url("http://example.com/a.pdf").is_err());
        assert!(validate_https_url("https://example.com/a.pdf").is_ok());
        assert!(is_arxiv_id("2501.12345v2"));
        assert!(!is_arxiv_id("single atom catalyst"));
    }
}
