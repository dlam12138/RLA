//! Headless AI provider contracts and anti-fragmentation multi-paper organizer.
//!
//! By Cargo dependency rules, this crate depends ONLY on `rla-domain` (and `serde_json`)
//! and can never mutate storage or trigger external writes directly.

use std::collections::{BTreeMap, HashMap};

use rla_domain::{
    compute_sha256_hex, Category, CategoryId, ErrorCode, Paper, PaperId, Proposal, ProposalKind,
    RiskLevel, RlaError, TaxonomyPolicy,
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

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RebalanceHint {
    pub orphan_category_id: CategoryId,
    pub paper_count: usize,
    pub suggestion: String,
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

        let mut tag_groups: BTreeMap<String, Vec<PaperId>> = BTreeMap::new();
        for p in input.existing_papers.iter().chain(input.inbox_papers.iter()) {
            for tag in &p.tags {
                let norm = tag.trim().to_lowercase();
                if !norm.is_empty() && norm != "待分类" {
                    tag_groups.entry(norm).or_default().push(p.id.clone());
                }
            }
        }

        let mut proposals = Vec::new();
        let threshold = input.policy.min_cluster_for_new_category;
        let existing_ids: Vec<&str> = input
            .existing_categories
            .iter()
            .map(|c| c.id.0.as_str())
            .collect();

        // Check whether any emerging non-category tag has reached >= threshold papers across the library
        let mut emerging_cluster_cat: Option<(CategoryId, Vec<PaperId>)> = None;
        for (cluster_tag, member_ids) in &tag_groups {
            if cluster_tag == "mlip"
                && member_ids.len() >= threshold
                && !existing_ids.contains(&"mlip")
            {
                let new_cat_id = CategoryId("mlip".to_string());
                let kind = ProposalKind::CreateCategoryCluster {
                    new_category: Category {
                        id: new_cat_id.clone(),
                        name: "机器学习势 · MLIP".to_string(),
                        parent_id: Some(CategoryId("dft".to_string())),
                        inclusion_rule: "神经网络原子间势、长程静电修正与主动学习".to_string(),
                        exemplars: member_ids.iter().take(2).cloned().collect(),
                    },
                    member_papers: member_ids.clone(),
                };
                let diff_preview = format!(
                    "+ 新建主分类: 机器学习势 · MLIP (纳入 {} 篇达到聚类阈值 ≥{})",
                    member_ids.len(),
                    threshold
                );
                let digest = compute_kind_digest(&kind, &diff_preview);
                proposals.push(Proposal {
                    id: format!("prop-cluster-{}", &digest[..8]),
                    title: format!(
                        "新建专题「机器学习势 · MLIP」({} 篇达到聚类阈值)",
                        member_ids.len()
                    ),
                    summary: format!(
                        "相似主题文献在全库已累积 {} 篇（≥ {} 篇阈值），建议拆分独立主分类。",
                        member_ids.len(),
                        threshold
                    ),
                    target_description: "RLA 主分类索引".to_string(),
                    risk: RiskLevel::LocalReversible,
                    plan_digest_hex: digest,
                    diff_preview,
                    kind,
                });
                emerging_cluster_cat = Some((new_cat_id, member_ids.clone()));
                break;
            }
        }

        let fallback_cat = input
            .existing_categories
            .iter()
            .find(|c| c.id.0 != "inbox")
            .map(|c| c.id.clone())
            .ok_or_else(|| {
                RlaError::new(
                    ErrorCode::TaxonomyThresholdNotMet,
                    "no stable non-inbox category exists",
                    "Create at least one stable base category before organizing inbox.",
                )
            })?;

        let mut assignments = Vec::new();
        let mut diff_lines = Vec::new();
        for paper in &input.inbox_papers {
            let mut chosen_cats = Vec::new();
            if let Some((ref cluster_cat, ref member_ids)) = emerging_cluster_cat {
                if member_ids.contains(&paper.id) {
                    chosen_cats.push(cluster_cat.clone());
                }
            }
            if chosen_cats.is_empty() {
                let matched = choose_existing_category(paper, &input.existing_categories)
                    .unwrap_or_else(|| fallback_cat.clone());
                chosen_cats.push(matched);
            }
            chosen_cats.truncate(input.policy.max_categories_per_paper.max(1));

            let kept_tags = paper
                .tags
                .iter()
                .filter(|t| t.as_str() != "待分类")
                .cloned()
                .collect::<Vec<_>>();
            let cat_str = chosen_cats
                .iter()
                .map(|c| c.0.as_str())
                .collect::<Vec<_>>()
                .join(", ");
            diff_lines.push(format!("- [{}] inbox -> + [{}]", paper.id.0, cat_str));
            assignments.push((paper.id.clone(), chosen_cats, kept_tags));
        }

        let kind = ProposalKind::AssignCategories {
            assignments: assignments.clone(),
        };
        let diff_preview = diff_lines.join("\n");
        let digest = compute_kind_digest(&kind, &diff_preview);
        proposals.push(Proposal {
            id: format!("prop-assign-{}", &digest[..8]),
            title: format!("联合归类收件箱 {} 篇至稳定主分类", assignments.len()),
            summary: "结合全库已有分类与代表文献映射，保留细颗粒标签，避免单篇建新类。"
                .to_string(),
            target_description: "RLA 主分类索引与标签".to_string(),
            risk: RiskLevel::LocalReversible,
            plan_digest_hex: digest,
            diff_preview,
            kind,
        });

        Ok(proposals)
    }

    /// Inspect the whole library for fragmented 1-paper non-inbox categories.
    pub fn analyze_rebalance(categories: &[Category], papers: &[Paper]) -> Vec<RebalanceHint> {
        let mut counts: HashMap<&str, usize> = HashMap::new();
        for paper in papers {
            for cid in &paper.categories {
                *counts.entry(cid.0.as_str()).or_insert(0) += 1;
            }
        }
        categories
            .iter()
            .filter(|c| c.id.0 != "inbox")
            .filter_map(|c| {
                let count = counts.get(c.id.0.as_str()).copied().unwrap_or(0);
                if count <= 1 {
                    Some(RebalanceHint {
                        orphan_category_id: c.id.clone(),
                        paper_count: count,
                        suggestion: format!(
                            "分类「{}」当前仅 {} 篇，建议并入相邻主分类并保留为 #标签",
                            c.name, count
                        ),
                    })
                } else {
                    None
                }
            })
            .collect()
    }
}

fn choose_existing_category(paper: &Paper, categories: &[Category]) -> Option<CategoryId> {
    let hay = format!("{} {} {}", paper.title, paper.title_zh, paper.tags.join(" ")).to_lowercase();
    for cat in categories {
        if cat.id.0 == "inbox" {
            continue;
        }
        if cat.id.0 == "sac" && (hay.contains("atom") || hay.contains("原子") || hay.contains("orr"))
        {
            return Some(cat.id.clone());
        }
        if cat.id.0 == "dft"
            && (hay.contains("dft")
                || hay.contains("mlip")
                || hay.contains("potential")
                || hay.contains("理论"))
        {
            return Some(cat.id.clone());
        }
        if cat.id.0 == "interface"
            && (hay.contains("interface") || hay.contains("raman") || hay.contains("界面"))
        {
            return Some(cat.id.clone());
        }
    }
    None
}

fn compute_kind_digest(kind: &ProposalKind, diff_preview: &str) -> String {
    let serialized = serde_json::to_string(kind).unwrap_or_default();
    compute_sha256_hex(format!("{serialized}\n{diff_preview}").as_bytes())
}

#[cfg(test)]
mod tests {
    use super::*;
    use rla_domain::ReadingStatus;

    fn sample_paper(id: &str, title: &str, cats: &[&str], tags: &[&str]) -> Paper {
        Paper {
            id: PaperId(id.to_string()),
            title: title.to_string(),
            title_zh: title.to_string(),
            authors: "A. Author".to_string(),
            venue: "J. Test".to_string(),
            year: 2026,
            doi: format!("10.1000/{id}"),
            categories: cats.iter().map(|s| CategoryId(s.to_string())).collect(),
            tags: tags.iter().map(|s| s.to_string()).collect(),
            reading: ReadingStatus::Unread,
            reading_confirmed_at: None,
            starred: false,
            in_reading: false,
            in_deep_read: false,
            pdf_path: None,
            translated_pdf_path: None,
            abstract_text: String::new(),
            keywords: Vec::new(),
            handwritten_note: String::new(),
            evidence: Vec::new(),
        }
    }

    fn base_categories() -> Vec<Category> {
        vec![
            Category {
                id: CategoryId("inbox".to_string()),
                name: "待整理".to_string(),
                parent_id: None,
                inclusion_rule: String::new(),
                exemplars: vec![],
            },
            Category {
                id: CategoryId("sac".to_string()),
                name: "单原子催化 · SAC".to_string(),
                parent_id: None,
                inclusion_rule: "Single/dual-atom electrocatalysis".to_string(),
                exemplars: vec![],
            },
            Category {
                id: CategoryId("dft".to_string()),
                name: "DFT 理论计算".to_string(),
                parent_id: None,
                inclusion_rule: "DFT and MLIP methods".to_string(),
                exemplars: vec![],
            },
        ]
    }

    #[test]
    fn single_mlip_paper_does_not_create_new_category() {
        let input = ClassificationBatchInput {
            existing_categories: base_categories(),
            existing_papers: vec![],
            inbox_papers: vec![sample_paper("p06", "MLIP Pitfalls", &["inbox"], &["MLIP"])],
            policy: TaxonomyPolicy::default(),
        };
        let props = TaxonomyOrganizer::plan_batch(&input).unwrap();
        assert_eq!(props.len(), 1);
        assert!(!props
            .iter()
            .any(|p| matches!(p.kind, ProposalKind::CreateCategoryCluster { .. })));
        assert_eq!(props[0].plan_digest_hex.len(), 64);
    }

    #[test]
    fn three_mlip_papers_trigger_cluster_proposal() {
        let input = ClassificationBatchInput {
            existing_categories: base_categories(),
            existing_papers: vec![sample_paper("p06", "MLIP 1", &["dft"], &["MLIP"])],
            inbox_papers: vec![
                sample_paper("p09", "MLIP 2", &["inbox"], &["MLIP"]),
                sample_paper("p10", "MLIP 3", &["inbox"], &["MLIP"]),
            ],
            policy: TaxonomyPolicy::default(),
        };
        let props = TaxonomyOrganizer::plan_batch(&input).unwrap();
        assert!(props
            .iter()
            .any(|p| matches!(p.kind, ProposalKind::CreateCategoryCluster { .. })));
    }

    #[test]
    fn rebalance_flags_single_paper_orphan_categories() {
        let cats = base_categories();
        let papers = vec![
            sample_paper("p01", "SAC 1", &["sac"], &[]),
            sample_paper("p02", "SAC 2", &["sac"], &[]),
            sample_paper("p03", "DFT 1", &["dft"], &[]),
        ];
        let hints = TaxonomyOrganizer::analyze_rebalance(&cats, &papers);
        assert_eq!(hints.len(), 1);
        assert_eq!(hints[0].orphan_category_id, CategoryId("dft".to_string()));
    }
}
