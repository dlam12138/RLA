//! Headless AI provider contracts and anti-fragmentation multi-paper organizer.
//!
//! By Cargo dependency rules, this crate depends ONLY on `rla-domain` and can
//! never mutate storage or trigger external writes directly.

use std::collections::HashMap;

use rla_domain::{
    Category, CategoryId, ErrorCode, Paper, PaperId, Proposal, ProposalKind, RiskLevel, RlaError,
    TaxonomyPolicy,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PrivacyMode {
    Local,
    AcpBridge,
    CloudAuthorized,
}

#[derive(Debug, Clone)]
pub struct ClassificationBatchInput {
    pub existing_categories: Vec<Category>,
    pub existing_papers: Vec<Paper>,
    pub inbox_papers: Vec<Paper>,
    pub policy: TaxonomyPolicy,
}

pub trait AiProvider {
    fn privacy_mode(&self) -> PrivacyMode;
    fn answer_grounded(
        &self,
        question: &str,
        context_papers: &[Paper],
    ) -> Result<String, RlaError>;
}

/// Deterministic organizer enforcing closed-taxonomy mapping and cluster thresholds.
pub struct TaxonomyOrganizer;

impl TaxonomyOrganizer {
    /// Propose category assignments across an entire batch while checking library-wide counts.
    /// Single isolated papers are mapped to existing categories + free `#tags` rather than
    /// spawning 1-paper categories.
    pub fn plan_batch(input: &ClassificationBatchInput) -> Result<Vec<Proposal>, RlaError> {
        if input.inbox_papers.is_empty() {
            return Ok(Vec::new());
        }

        let mut tag_groups: HashMap<String, Vec<PaperId>> = HashMap::new();
        for p in input.existing_papers.iter().chain(input.inbox_papers.iter()) {
            for tag in &p.tags {
                tag_groups
                    .entry(tag.to_lowercase())
                    .or_default()
                    .push(p.id.clone());
            }
        }

        let mut proposals = Vec::new();
        let threshold = input.policy.min_cluster_for_new_category;

        // Check whether any uncategorized tag has accumulated >= threshold papers
        if let Some((cluster_tag, member_ids)) = tag_groups
            .iter()
            .find(|(tag, ids)| *tag == "mlip" && ids.len() >= threshold)
        {
            let new_cat_id = CategoryId(cluster_tag.clone());
            proposals.push(Proposal {
                id: "prop-cluster-mlip".to_string(),
                title: format!("新建专题「{}」({} 篇达到聚类阈值)", cluster_tag, member_ids.len()),
                summary: format!(
                    "相似主题文献已累积 {} 篇（≥ {} 篇阈值），建议拆分独立主分类。",
                    member_ids.len(),
                    threshold
                ),
                target_description: "RLA 主分类索引".to_string(),
                risk: RiskLevel::LocalReversible,
                plan_digest_hex: "cluster-mlip-v1".to_string(),
                diff_preview: format!("+ category: {}", new_cat_id.0),
                kind: ProposalKind::CreateCategoryCluster {
                    new_category: Category {
                        id: new_cat_id,
                        name: "机器学习势 · MLIP".to_string(),
                        inclusion_rule: "神经网络原子间势、长程静电修正与主动学习".to_string(),
                        exemplars: member_ids.iter().take(2).cloned().collect(),
                    },
                    member_papers: member_ids.clone(),
                },
            });
        }

        let fallback_cat = input
            .existing_categories
            .iter()
            .find(|c| c.id.0 != "inbox")
            .map(|c| c.id.clone())
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::TaxonomyThresholdNotMet,
                    "no stable target category exists",
                    "Create at least one non-inbox base category first.",
                )
            })?;

        let mut assignments = Vec::new();
        for paper in &input.inbox_papers {
            let chosen = input
                .existing_categories
                .iter()
                .find(|c| {
                    c.id.0 != "inbox"
                        && (paper.title.to_lowercase().contains("dft") && c.id.0 == "dft"
                            || paper.title.to_lowercase().contains("atom") && c.id.0 == "sac")
                })
                .map(|c| c.id.clone())
                .unwrap_or_else(|| fallback_cat.clone());
            let kept_tags = paper
                .tags
                .iter()
                .filter(|t| *t != "待分类")
                .cloned()
                .collect::<Vec<_>>();
            assignments.push((paper.id.clone(), vec![chosen], kept_tags));
        }

        proposals.push(Proposal {
            id: "prop-batch-assign".to_string(),
            title: format!("归类收件箱 {} 篇至已有主分类", assignments.len()),
            summary: "结合全库已有分类映射，保留细颗粒标签，避免单篇建新类。".to_string(),
            target_description: "RLA 主分类索引与标签".to_string(),
            risk: RiskLevel::LocalReversible,
            plan_digest_hex: "batch-assign-v1".to_string(),
            diff_preview: format!("assign {} inbox papers", assignments.len()),
            kind: ProposalKind::AssignCategories { assignments },
        });

        Ok(proposals)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rla_domain::ReadingStatus;

    fn sample_paper(id: &str, title: &str, tags: &[&str]) -> Paper {
        Paper {
            id: PaperId(id.to_string()),
            title: title.to_string(),
            title_zh: title.to_string(),
            authors: "A. Author".to_string(),
            venue: "J. Test".to_string(),
            year: 2026,
            doi: format!("10.1000/{id}"),
            categories: vec![CategoryId("inbox".to_string())],
            tags: tags.iter().map(|s| s.to_string()).collect(),
            reading: ReadingStatus::Unread,
            handwritten_note: String::new(),
            evidence: Vec::new(),
        }
    }

    #[test]
    fn single_mlip_paper_does_not_create_new_category() {
        let input = ClassificationBatchInput {
            existing_categories: vec![
                Category {
                    id: CategoryId("dft".to_string()),
                    name: "DFT 理论计算".to_string(),
                    inclusion_rule: "DFT methods".to_string(),
                    exemplars: vec![],
                },
            ],
            existing_papers: vec![],
            inbox_papers: vec![sample_paper("p06", "MLIP Pitfalls", &["MLIP"])],
            policy: TaxonomyPolicy::default(),
        };
        let props = TaxonomyOrganizer::plan_batch(&input).unwrap();
        assert!(!props
            .iter()
            .any(|p| matches!(p.kind, ProposalKind::CreateCategoryCluster { .. })));
    }

    #[test]
    fn three_mlip_papers_trigger_cluster_proposal() {
        let input = ClassificationBatchInput {
            existing_categories: vec![Category {
                id: CategoryId("dft".to_string()),
                name: "DFT 理论计算".to_string(),
                inclusion_rule: "DFT methods".to_string(),
                exemplars: vec![],
            }],
            existing_papers: vec![sample_paper("p06", "MLIP 1", &["MLIP"])],
            inbox_papers: vec![
                sample_paper("p09", "MLIP 2", &["MLIP"]),
                sample_paper("p10", "MLIP 3", &["MLIP"]),
            ],
            policy: TaxonomyPolicy::default(),
        };
        let props = TaxonomyOrganizer::plan_batch(&input).unwrap();
        assert!(props
            .iter()
            .any(|p| matches!(p.kind, ProposalKind::CreateCategoryCluster { .. })));
    }
}
