//! External source/sink connector traits and Incipit-aligned multi-format note exporter.

use rla_domain::{ErrorCode, ExportFormat, ExportOwnership, Paper, RlaError};

/// Explicit field allowlist enforced before any outbound cloud transfer (e.g. Notion).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OutboundAllowlist {
    pub allow_title_and_venue: bool,
    pub allow_doi: bool,
    pub allow_verified_evidence: bool,
    /// Hard-locked false by policy: user handwritten notes never leave local storage silently.
    pub allow_handwritten_note: bool,
}

impl Default for OutboundAllowlist {
    fn default() -> Self {
        Self {
            allow_title_and_venue: true,
            allow_doi: true,
            allow_verified_evidence: true,
            allow_handwritten_note: false,
        }
    }
}

impl OutboundAllowlist {
    pub fn validate(&self) -> Result<(), RlaError> {
        if self.allow_handwritten_note {
            return Err(RlaError::new(
                ErrorCode::NotionOutboundBlocked,
                "handwritten notes are blocked from outbound cloud sync",
                "Disable handwritten note outbound flag to comply with ownership policy.",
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

/// Deterministic exporter aligned with Incipit's Markdown / Print-HTML / BibTeX / CSL output.
pub struct NoteExporter;

impl NoteExporter {
    pub fn render(
        papers: &[Paper],
        format: ExportFormat,
        ownership: ExportOwnership,
        obsidian_links: bool,
    ) -> String {
        match format {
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
                let items = papers
                    .iter()
                    .map(|p| {
                        format!(
                            "  {{\"id\":\"{}\",\"type\":\"article-journal\",\"title\":\"{}\",\"DOI\":\"{}\"}}",
                            p.id.0,
                            p.title.replace('"', "\\\""),
                            p.doi
                        )
                    })
                    .collect::<Vec<_>>()
                    .join(",\n");
                format!("[\n{}\n]", items)
            }
            ExportFormat::PrintHtml => {
                let body = papers
                    .iter()
                    .map(|p| format!("<article><h1>{}</h1><p>{}</p></article>", p.title_zh, p.doi))
                    .collect::<Vec<_>>()
                    .join("\n");
                format!("<!DOCTYPE html><html><meta charset=\"utf-8\"><body>{}</body></html>", body)
            }
        }
    }

    fn render_markdown_one(
        p: &Paper,
        ownership: ExportOwnership,
        obsidian_links: bool,
    ) -> String {
        let mut out = String::new();
        out.push_str(&format!("# {}\n> {} · {} ({}) · `{}`\n\n", p.title_zh, p.title, p.venue, p.year, p.doi));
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
            for ev in &p.evidence {
                out.push_str(&format!("- **{}**: `{}` (p.{})\n", ev.label, ev.value, ev.page));
            }
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rla_domain::{CategoryId, PaperId, ReadingStatus};

    #[test]
    fn outbound_allowlist_rejects_handwritten_export() {
        let mut policy = OutboundAllowlist::default();
        assert!(policy.validate().is_ok());
        policy.allow_handwritten_note = true;
        assert_eq!(
            policy.validate().unwrap_err().code,
            ErrorCode::NotionOutboundBlocked
        );
    }

    #[test]
    fn markdown_export_respects_ownership_modes() {
        let paper = Paper {
            id: PaperId("p01".to_string()),
            title: "Test Paper".to_string(),
            title_zh: "测试论文".to_string(),
            authors: "L. Chen".to_string(),
            venue: "Nat. Catal.".to_string(),
            year: 2026,
            doi: "10.1000/test".to_string(),
            categories: vec![CategoryId("sac".to_string())],
            tags: vec![],
            reading: ReadingStatus::DeepRead,
            handwritten_note: "SECRET_HANDWRITTEN".to_string(),
            evidence: vec![],
        };
        let gen_only = NoteExporter::render(&[paper.clone()], ExportFormat::Markdown, ExportOwnership::GeneratedOnly, true);
        assert!(!gen_only.contains("SECRET_HANDWRITTEN"));
        let merged = NoteExporter::render(&[paper], ExportFormat::Markdown, ExportOwnership::Merged, true);
        assert!(merged.contains("SECRET_HANDWRITTEN"));
        assert!(merged.contains("[[sac]]"));
    }
}
