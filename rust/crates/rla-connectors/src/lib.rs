//! External source/sink connector traits and Incipit-aligned multi-format note exporter.

use rla_domain::{
    compute_sha256_hex, ErrorCode, ExportFormat, ExportOwnership, ExportReceipt, Paper, RlaError,
};
use serde::Serialize;

/// Explicit field allowlist enforced before any outbound cloud transfer (e.g. Notion).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OutboundAllowlist {
    pub allow_title_and_venue: bool,
    pub allow_doi: bool,
    pub allow_verified_evidence: bool,
    /// Hard-locked false by policy: user handwritten notes never leave local storage silently.
    pub allow_handwritten_note: bool,
    /// Hard-locked false by policy: raw PDF binaries never upload via Notion sync.
    pub allow_raw_pdf: bool,
}

impl Default for OutboundAllowlist {
    fn default() -> Self {
        Self {
            allow_title_and_venue: true,
            allow_doi: true,
            allow_verified_evidence: true,
            allow_handwritten_note: false,
            allow_raw_pdf: false,
        }
    }
}

impl OutboundAllowlist {
    pub fn validate(&self) -> Result<(), RlaError> {
        if self.allow_handwritten_note || self.allow_raw_pdf {
            return Err(RlaError::new(
                ErrorCode::NotionOutboundBlocked,
                "handwritten notes and raw PDFs are blocked from outbound cloud sync",
                "Disable private field outbound flags to comply with ownership policy.",
            ));
        }
        Ok(())
    }
}

pub trait SourceConnector {
    fn name(&self) -> &'static str;
    fn fetch_candidates(&self) -> Result<Vec<Paper>, RlaError>;
}

pub trait NoteSinkConnector {
    fn name(&self) -> &'static str;
    fn publish_derived(&mut self, papers: &[Paper]) -> Result<String, RlaError>;
}

#[derive(Serialize)]
struct CslRecord<'a> {
    id: &'a str,
    #[serde(rename = "type")]
    kind: &'static str,
    title: &'a str,
    #[serde(rename = "container-title")]
    container_title: &'a str,
    #[serde(rename = "DOI")]
    doi: &'a str,
    year: u16,
}

/// Deterministic exporter aligned with Incipit's Markdown / Print-HTML / BibTeX / CSL output.
pub struct NoteExporter;

impl NoteExporter {
    pub fn export_with_manifest(
        papers: &[Paper],
        format: ExportFormat,
        ownership: ExportOwnership,
        obsidian_links: bool,
    ) -> Result<(String, ExportReceipt), RlaError> {
        let rendered = Self::render(papers, format, ownership, obsidian_links)?;
        let sha256_hex = compute_sha256_hex(rendered.as_bytes());
        let receipt = ExportReceipt {
            format,
            ownership,
            paper_count: papers.len(),
            byte_len: rendered.len(),
            sha256_hex,
            output_path: None,
        };
        Ok((rendered, receipt))
    }

    pub fn render(
        papers: &[Paper],
        format: ExportFormat,
        ownership: ExportOwnership,
        obsidian_links: bool,
    ) -> Result<String, RlaError> {
        let out = match format {
            ExportFormat::Markdown => papers
                .iter()
                .map(|p| Self::render_markdown_one(p, ownership, obsidian_links))
                .collect::<Vec<_>>()
                .join("\n\n---\n\n"),
            ExportFormat::Bibtex => papers
                .iter()
                .map(|p| {
                    format!(
                        "@article{{{}_{},\n  title = {{{}}},\n  author = {{{}}},\n  journal = {{{}}},\n  year = {},\n  doi = {{{}}}\n}}",
                        p.id.0, p.year, p.title, p.authors, p.venue, p.year, p.doi
                    )
                })
                .collect::<Vec<_>>()
                .join("\n\n"),
            ExportFormat::CslJson => {
                let records: Vec<CslRecord<'_>> = papers
                    .iter()
                    .map(|p| CslRecord {
                        id: &p.id.0,
                        kind: "article-journal",
                        title: &p.title,
                        container_title: &p.venue,
                        doi: &p.doi,
                        year: p.year,
                    })
                    .collect();
                serde_json::to_string_pretty(&records).map_err(|e| {
                    RlaError::new(
                        ErrorCode::InvalidInput,
                        format!("failed to serialize CSL JSON: {e}"),
                        "Check bibliographic metadata fields.",
                    )
                })?
            }
            ExportFormat::PrintHtml => Self::render_print_html(papers, ownership),
        };
        Ok(out)
    }

    fn render_markdown_one(
        p: &Paper,
        ownership: ExportOwnership,
        obsidian_links: bool,
    ) -> String {
        let mut out = String::new();
        out.push_str("---\n");
        out.push_str(&format!("id: {}\n", p.id.0));
        out.push_str(&format!("doi: \"{}\"\n", p.doi));
        out.push_str(&format!("venue: \"{}\"\n", p.venue));
        out.push_str(&format!("year: {}\n", p.year));
        out.push_str(&format!("reading_status: {}\n", p.reading.label_zh()));
        out.push_str("---\n\n");

        out.push_str(&format!(
            "# {}\n> {} · {} ({}) · `{}`\n\n",
            p.title_zh, p.title, p.venue, p.year, p.doi
        ));
        if obsidian_links {
            let cats = p
                .categories
                .iter()
                .map(|c| format!("[[{}]]", c.0))
                .collect::<Vec<_>>()
                .join(" ");
            out.push_str(&format!("分类：{}\n\n", cats));
        }
        if matches!(ownership, ExportOwnership::Merged | ExportOwnership::HandwrittenOnly) {
            out.push_str("## 我的手写笔记\n\n");
            if p.handwritten_note.is_empty() {
                out.push_str("_(暂无手写笔记)_\n\n");
            } else {
                out.push_str(&format!("{}\n\n", p.handwritten_note));
            }
        }
        if matches!(ownership, ExportOwnership::Merged | ExportOwnership::GeneratedOnly) {
            out.push_str("## RLA 科研证据\n\n");
            if p.evidence.is_empty() {
                out.push_str("_(暂无证据条目)_\n");
            } else {
                for ev in &p.evidence {
                    let badge = if ev.verified_by_human {
                        "已人工确认"
                    } else {
                        "待核实"
                    };
                    out.push_str(&format!(
                        "- **{}**: `{}` (p.{} · {})\n",
                        ev.label, ev.value, ev.page, badge
                    ));
                }
            }
        }
        out
    }

    fn render_print_html(papers: &[Paper], ownership: ExportOwnership) -> String {
        let mut articles = String::new();
        for (idx, p) in papers.iter().enumerate() {
            if idx > 0 {
                articles.push_str("<div class=\"pagebreak\"></div>\n");
            }
            articles.push_str("<article class=\"doc\">\n");
            articles.push_str(&format!(
                "  <div class=\"meta\">{} ({}) · DOI: {} · {}</div>\n",
                escape_html(&p.venue),
                p.year,
                escape_html(&p.doi),
                escape_html(p.reading.label_zh()),
            ));
            articles.push_str(&format!("  <h1>{}</h1>\n", escape_html(&p.title_zh)));
            articles.push_str(&format!("  <div class=\"sub\">{}</div>\n", escape_html(&p.title)));
            articles.push_str(&format!("  <div class=\"authors\">{}</div>\n", escape_html(&p.authors)));

            if matches!(ownership, ExportOwnership::Merged | ExportOwnership::HandwrittenOnly) {
                let body = if p.handwritten_note.is_empty() {
                    "（暂无手写笔记）".to_string()
                } else {
                    escape_html(&p.handwritten_note).replace('\n', "<br>")
                };
                articles.push_str(&format!(
                    "  <h2>我的手写笔记</h2>\n  <div class=\"box\">{body}</div>\n"
                ));
            }

            if matches!(ownership, ExportOwnership::Merged | ExportOwnership::GeneratedOnly) {
                articles.push_str("  <h2>RLA 科研证据与参数</h2>\n  <ul>\n");
                for ev in &p.evidence {
                    articles.push_str(&format!(
                        "    <li><strong>{}：</strong><code>{}</code> (p.{})</li>\n",
                        escape_html(&ev.label),
                        escape_html(&ev.value),
                        ev.page
                    ));
                }
                articles.push_str("  </ul>\n");
            }
            articles.push_str("</article>\n");
        }

        format!(
            "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"UTF-8\">\n<title>RLA 导出笔记 ({count} 篇)</title>\n<style>\nbody{{font-family:-apple-system,BlinkMacSystemFont,\"PingFang SC\",\"Microsoft YaHei\",sans-serif;background:#F5F3EE;color:#1F1E1C;margin:0;padding:32px;}}\n.doc{{max-width:740px;margin:0 auto 28px;background:#fff;border:1px solid #E5E1D8;border-radius:12px;padding:32px 38px;}}\n.meta{{font-size:12px;color:#6F6B63;font-family:monospace;border-bottom:1px solid #E5E1D8;padding-bottom:8px;margin-bottom:14px;}}\nh1{{font-size:20px;margin:0 0 6px;}}.sub{{color:#6F6B63;font-size:14px;margin-bottom:6px;}}.authors{{font-size:13px;color:#6F6B63;margin-bottom:18px;}}\nh2{{font-size:14px;margin-top:20px;border-left:3px solid #6E6985;padding-left:8px;}}\n.box{{background:#FAF9F5;padding:12px;border-radius:8px;line-height:1.7;font-size:13.5px;}}\nul{{line-height:1.7;font-size:13.5px;}}\n@media print{{body{{background:#fff;padding:0;}}.doc{{border:none;padding:0;}}.pagebreak{{page-break-after:always;}}}}\n</style>\n</head>\n<body>\n{articles}</body>\n</html>\n",
            count = papers.len()
        )
    }
}

fn escape_html(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#39;")
}

#[cfg(test)]
mod tests {
    use super::*;
    use rla_domain::{CategoryId, EvidenceAnchor, PaperId, ReadingStatus};

    fn sample_paper() -> Paper {
        Paper {
            id: PaperId("p01".to_string()),
            title: "Test <Paper> & \"Quote\"".to_string(),
            title_zh: "测试论文".to_string(),
            authors: "L. Chen".to_string(),
            venue: "Nat. Catal.".to_string(),
            year: 2026,
            doi: "10.1000/test".to_string(),
            url: String::new(),
            categories: vec![CategoryId("sac".to_string())],
            tags: vec!["Ni-N4".to_string()],
            reading: ReadingStatus::DeepRead,
            reading_confirmed_at: Some("2026-12-14".to_string()),
            starred: false,
            in_reading: false,
            in_deep_read: true,
            pdf_path: None,
            translated_pdf_path: None,
            abstract_text: String::new(),
            keywords: Vec::new(),
            handwritten_note: "SECRET_HANDWRITTEN".to_string(),
            evidence: vec![EvidenceAnchor {
                id: "e1".to_string(),
                label: "FE_CO".to_string(),
                value: "98.4%".to_string(),
                page: 1,
                verified_by_human: true,
            }],
        }
    }

    #[test]
    fn outbound_allowlist_rejects_handwritten_or_pdf_export() {
        let mut policy = OutboundAllowlist::default();
        assert!(policy.validate().is_ok());
        policy.allow_handwritten_note = true;
        assert_eq!(
            policy.validate().unwrap_err().code,
            ErrorCode::NotionOutboundBlocked
        );
    }

    #[test]
    fn all_four_formats_and_ownership_modes_work() {
        let paper = sample_paper();
        let gen_only = NoteExporter::render(
            std::slice::from_ref(&paper),
            ExportFormat::Markdown,
            ExportOwnership::GeneratedOnly,
            true,
        )
        .unwrap();
        assert!(!gen_only.contains("SECRET_HANDWRITTEN"));
        assert!(gen_only.contains("[[sac]]"));
        assert!(gen_only.contains("FE_CO"));

        let hw_only = NoteExporter::render(
            std::slice::from_ref(&paper),
            ExportFormat::Markdown,
            ExportOwnership::HandwrittenOnly,
            false,
        )
        .unwrap();
        assert!(hw_only.contains("SECRET_HANDWRITTEN"));
        assert!(!hw_only.contains("FE_CO"));

        let (html, receipt) = NoteExporter::export_with_manifest(
            std::slice::from_ref(&paper),
            ExportFormat::PrintHtml,
            ExportOwnership::Merged,
            true,
        )
        .unwrap();
        assert!(html.contains("&lt;Paper&gt; &amp; &quot;Quote&quot;"));
        assert!(!html.contains("<script"));
        assert_eq!(receipt.sha256_hex.len(), 64);

        let bib = NoteExporter::render(
            std::slice::from_ref(&paper),
            ExportFormat::Bibtex,
            ExportOwnership::Merged,
            false,
        )
        .unwrap();
        assert!(bib.contains("@article{p01_2026"));

        let csl = NoteExporter::render(
            &[paper],
            ExportFormat::CslJson,
            ExportOwnership::Merged,
            false,
        )
        .unwrap();
        let parsed: serde_json::Value = serde_json::from_str(&csl).unwrap();
        assert!(parsed.is_array());
    }
}
