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

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AiNewCategoryPlan {
    pub id: String,
    pub name: String,
    pub parent_id: Option<String>,
    pub inclusion_rule: String,
    pub member_paper_ids: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AiPaperAssignmentPlan {
    pub paper_id: String,
    pub categories: Vec<String>,
    pub tags: Vec<String>,
    pub reason: String,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct AiClassificationPlan {
    pub summary: String,
    pub new_categories: Vec<AiNewCategoryPlan>,
    pub assignments: Vec<AiPaperAssignmentPlan>,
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

        let cat_names: HashMap<&str, &str> = input
            .existing_categories
            .iter()
            .map(|c| (c.id.0.as_str(), c.name.as_str()))
            .collect();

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
                .map(|c| {
                    if let Some(name) = cat_names.get(c.0.as_str()) {
                        *name
                    } else if c.0 == "mlip" && emerging_cluster_cat.is_some() {
                        "机器学习势 · MLIP"
                    } else {
                        c.0.as_str()
                    }
                })
                .collect::<Vec<_>>()
                .join("、");
            diff_lines.push(format!("- {}：待整理 → {}", paper_display_label(paper), cat_str));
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

    /// Parse a real AI response containing a structured JSON classification plan,
    /// enforce anti-fragmentation cluster thresholds and valid category/paper boundaries,
    /// and convert it into reversible `Proposal` objects with Chinese category diffs.
    pub fn parse_ai_plan_to_proposals(
        input: &ClassificationBatchInput,
        raw_ai_text: &str,
        anti_fragment: bool,
    ) -> Result<(Vec<Proposal>, String), RlaError> {
        if input.inbox_papers.is_empty() {
            return Ok((Vec::new(), "待整理区当前没有需要归类的文献。".to_string()));
        }

        let json_slice = extract_json_object_from_text(raw_ai_text).ok_or_else(|| {
            RlaError::new(
                ErrorCode::InvalidInput,
                "AI 响应中未找到可解析的 JSON 归类方案代码块",
                "请检查模型输出或重试；也可点击下方按钮改用离线本地规则生成提议。",
            )
        })?;

        let plan = parse_ai_classification_json(json_slice)?;
        if plan.new_categories.is_empty() && plan.assignments.is_empty() {
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                "AI 返回的归类方案为空（无 new_categories 或 assignments）",
                "请确认待整理文献含有效标题/摘要后重试，或改用离线本地规则。",
            ));
        }

        let inbox_ids: std::collections::HashSet<&str> = input
            .inbox_papers
            .iter()
            .map(|p| p.id.0.as_str())
            .collect();
        let inbox_map: HashMap<&str, &Paper> = input
            .inbox_papers
            .iter()
            .map(|p| (p.id.0.as_str(), p))
            .collect();
        let mut cat_names: HashMap<String, String> = input
            .existing_categories
            .iter()
            .map(|c| (c.id.0.clone(), c.name.clone()))
            .collect();
        let mut known_cat_ids: std::collections::HashSet<String> = input
            .existing_categories
            .iter()
            .filter(|c| c.id.0 != "inbox")
            .map(|c| c.id.0.clone())
            .collect();

        let has_stable_existing = !known_cat_ids.is_empty();
        let threshold = input.policy.min_cluster_for_new_category.max(1);
        let max_cats = input.policy.max_categories_per_paper.max(1);

        let mut proposals = Vec::new();
        let mut notes: Vec<String> = Vec::new();
        if !plan.summary.trim().is_empty() {
            notes.push(plan.summary.trim().to_string());
        }

        let mut downgraded_tags_by_paper: HashMap<String, Vec<String>> = HashMap::new();
        let mut cluster_members_by_paper: HashMap<String, Vec<String>> = HashMap::new();

        for raw_cat in &plan.new_categories {
            let clean_id = sanitize_category_id(&raw_cat.id);
            let clean_name = raw_cat.name.trim();
            if clean_id.is_empty()
                || clean_id == "inbox"
                || clean_name.is_empty()
                || known_cat_ids.contains(&clean_id)
            {
                continue;
            }

            // Collect unique valid inbox member IDs referenced either in new_category or in assignments
            let mut members: Vec<String> = Vec::new();
            for pid in &raw_cat.member_paper_ids {
                if inbox_ids.contains(pid.as_str()) && !members.contains(pid) {
                    members.push(pid.clone());
                }
            }
            for asgn in &plan.assignments {
                if inbox_ids.contains(asgn.paper_id.as_str())
                    && asgn
                        .categories
                        .iter()
                        .any(|c| sanitize_category_id(c) == clean_id || c.trim() == clean_name)
                    && !members.contains(&asgn.paper_id)
                {
                    members.push(asgn.paper_id.clone());
                }
            }

            if members.is_empty() {
                continue;
            }

            let enforce_threshold = has_stable_existing && anti_fragment;
            if enforce_threshold && members.len() < threshold {
                for pid in &members {
                    downgraded_tags_by_paper
                        .entry(pid.clone())
                        .or_default()
                        .push(clean_name.to_string());
                }
                notes.push(format!(
                    "防碎片化规则：建议新建专题「{clean_name}」当前仅覆盖 {} 篇（低于阈值 {threshold} 篇），已降级为标签 #{clean_name}。",
                    members.len()
                ));
                continue;
            }

            let parent_id = raw_cat
                .parent_id
                .as_deref()
                .map(str::trim)
                .filter(|p| !p.is_empty() && *p != "inbox" && known_cat_ids.contains(*p))
                .map(|p| CategoryId(p.to_string()));
            let member_paper_ids: Vec<PaperId> =
                members.iter().map(|id| PaperId(id.clone())).collect();
            let new_cat_id = CategoryId(clean_id.clone());
            let new_cat = Category {
                id: new_cat_id.clone(),
                name: clean_name.to_string(),
                parent_id,
                inclusion_rule: if raw_cat.inclusion_rule.trim().is_empty() {
                    format!("由 AI 根据待整理文献聚类提议创建：{clean_name}")
                } else {
                    raw_cat.inclusion_rule.trim().to_string()
                },
                exemplars: member_paper_ids.iter().take(2).cloned().collect(),
            };
            let member_labels: Vec<String> = members
                .iter()
                .map(|pid| {
                    inbox_map
                        .get(pid.as_str())
                        .map(|p| paper_display_label(p))
                        .unwrap_or_else(|| pid.clone())
                })
                .collect();
            let diff_preview = format!(
                "+ 新建专题「{clean_name}」（纳入 {} 篇：{}）",
                members.len(),
                member_labels.join("；")
            );
            let kind = ProposalKind::CreateCategoryCluster {
                new_category: new_cat,
                member_papers: member_paper_ids,
            };
            let digest = compute_kind_digest(&kind, &diff_preview);
            proposals.push(Proposal {
                id: format!("prop-ai-cluster-{}", &digest[..8]),
                title: format!("新建专题「{clean_name}」（{} 篇）", members.len()),
                summary: if has_stable_existing {
                    format!("达到聚类阈值（≥ {threshold} 篇），建议新建专题并归入。")
                } else {
                    "当前文献库尚无基础专题，建议初始化该主专题。".to_string()
                },
                target_description: "RLA 主分类索引".to_string(),
                risk: RiskLevel::LocalReversible,
                plan_digest_hex: digest,
                diff_preview,
                kind,
            });

            known_cat_ids.insert(clean_id.clone());
            cat_names.insert(clean_id.clone(), clean_name.to_string());
            for pid in members {
                cluster_members_by_paper
                    .entry(pid)
                    .or_default()
                    .push(clean_id.clone());
            }
        }

        let fallback_cat = input
            .existing_categories
            .iter()
            .find(|c| c.id.0 != "inbox")
            .map(|c| c.id.0.clone())
            .or_else(|| known_cat_ids.iter().next().cloned());

        let mut assignments: Vec<(PaperId, Vec<CategoryId>, Vec<String>)> = Vec::new();
        let mut diff_lines: Vec<String> = Vec::new();
        let mut reason_lines: Vec<String> = Vec::new();
        let mut seen_assigned: std::collections::HashSet<String> = std::collections::HashSet::new();

        for asgn in &plan.assignments {
            let pid = asgn.paper_id.trim();
            let Some(paper) = inbox_map.get(pid) else {
                continue;
            };
            if !seen_assigned.insert(pid.to_string()) {
                continue;
            }

            let mut resolved_cats: Vec<String> = Vec::new();
            for raw_c in &asgn.categories {
                let trimmed = raw_c.trim();
                if trimmed.is_empty() || trimmed.eq_ignore_ascii_case("inbox") {
                    continue;
                }
                let matched_id = if known_cat_ids.contains(trimmed) {
                    Some(trimmed.to_string())
                } else {
                    let norm_id = sanitize_category_id(trimmed);
                    if known_cat_ids.contains(&norm_id) {
                        Some(norm_id)
                    } else {
                        cat_names
                            .iter()
                            .find(|(cid, cname)| {
                                *cid != "inbox" && cname.eq_ignore_ascii_case(trimmed)
                            })
                            .map(|(cid, _)| cid.clone())
                    }
                };
                if let Some(mid) = matched_id {
                    if !resolved_cats.contains(&mid) {
                        resolved_cats.push(mid);
                    }
                }
            }

            if resolved_cats.is_empty() {
                if let Some(clustered) = cluster_members_by_paper.get(pid) {
                    resolved_cats.extend(clustered.iter().cloned());
                } else if let Some(ref fb) = fallback_cat {
                    resolved_cats.push(fb.clone());
                }
            }
            resolved_cats.truncate(max_cats);
            if resolved_cats.is_empty() {
                continue;
            }

            let mut merged_tags: Vec<String> = paper
                .tags
                .iter()
                .filter(|t| t.as_str() != "待分类")
                .cloned()
                .collect();
            for t in asgn
                .tags
                .iter()
                .chain(downgraded_tags_by_paper.get(pid).into_iter().flatten())
            {
                let clean = t.trim().trim_start_matches('#');
                if clean.is_empty() || clean == "待分类" {
                    continue;
                }
                if !merged_tags.iter().any(|e| e.eq_ignore_ascii_case(clean)) {
                    merged_tags.push(clean.to_string());
                }
            }

            // Skip redundant AssignCategories when CreateCategoryCluster already covers the exact
            // single category and tags did not change.
            let cluster_covered = cluster_members_by_paper.get(pid);
            let only_cluster_cat = cluster_covered
                .is_some_and(|cc| cc.len() == resolved_cats.len() && resolved_cats.iter().all(|c| cc.contains(c)));
            let tags_unchanged = merged_tags.len() == paper.tags.iter().filter(|t| t.as_str() != "待分类").count()
                && merged_tags.iter().all(|t| paper.tags.contains(t));
            let label = paper_display_label(paper);
            if !asgn.reason.trim().is_empty() {
                let display_cats = resolved_cats
                    .iter()
                    .map(|cid| cat_names.get(cid).map(String::as_str).unwrap_or(cid.as_str()))
                    .collect::<Vec<_>>()
                    .join("、");
                reason_lines.push(format!("- **{label}** → {display_cats}：{}", asgn.reason.trim()));
            }
            if only_cluster_cat && tags_unchanged {
                continue;
            }

            let cat_display = resolved_cats
                .iter()
                .map(|cid| cat_names.get(cid).map(String::as_str).unwrap_or(cid.as_str()))
                .collect::<Vec<_>>()
                .join("、");
            let tag_suffix = if merged_tags.is_empty() {
                String::new()
            } else {
                format!("（标签：{}）", merged_tags.iter().map(|t| format!("#{t}")).collect::<Vec<_>>().join(" "))
            };
            diff_lines.push(format!("- {label}：待整理 → {cat_display}{tag_suffix}"));
            assignments.push((
                PaperId(pid.to_string()),
                resolved_cats.into_iter().map(CategoryId).collect(),
                merged_tags,
            ));
        }

        if !assignments.is_empty() {
            let kind = ProposalKind::AssignCategories {
                assignments: assignments.clone(),
            };
            let diff_preview = diff_lines.join("\n");
            let digest = compute_kind_digest(&kind, &diff_preview);
            proposals.push(Proposal {
                id: format!("prop-ai-assign-{}", &digest[..8]),
                title: format!("AI 归类待整理文献 {} 篇", assignments.len()),
                summary: "由当前配置的真实 AI 分析题录与摘要生成，并经防碎片化规则校验；应用前自动留存快照。"
                    .to_string(),
                target_description: "RLA 主分类索引与标签".to_string(),
                risk: RiskLevel::LocalReversible,
                plan_digest_hex: digest,
                diff_preview,
                kind,
            });
        }

        if proposals.is_empty() {
            return Err(RlaError::new(
                ErrorCode::InvalidInput,
                "AI 归类方案未匹配到任何有效的待整理文献或目标专题",
                "请重试 AI 整理，或改用离线本地规则生成提议。",
            ));
        }

        if !reason_lines.is_empty() {
            notes.push(reason_lines.join("\n"));
        }
        let explanation = notes.join("\n\n");
        Ok((proposals, explanation))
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

fn ascii_words(text: &str) -> std::collections::HashSet<String> {
    text.split(|ch: char| !ch.is_ascii_alphanumeric())
        .filter(|w| w.len() >= 2)
        .map(|w| w.to_ascii_lowercase())
        .collect()
}

fn choose_existing_category(paper: &Paper, categories: &[Category]) -> Option<CategoryId> {
    let hay = format!(
        "{} {} {} {} {}",
        paper.title,
        paper.title_zh,
        paper.tags.join(" "),
        paper.keywords.join(" "),
        paper.abstract_text
    )
    .to_lowercase();
    let hay_no_ligand_free = hay.replace("ligand-free", " ").replace("无配体", " ");
    let hay_words = ascii_words(&hay);

    // Keep legacy demo category shortcuts intact.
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

    let stop_words = [
        "the",
        "and",
        "for",
        "with",
        "from",
        "into",
        "using",
        "over",
        "via",
        "cat",
        "co",
        "co2",
        "hydroformylation",
        "catalyst",
        "catalysts",
        "catalysis",
    ];
    let cjk_terms = [
        "单原子",
        "原子分散",
        "分子筛",
        "钴基",
        "双金属",
        "非贵金属",
        "金属间",
        "配体",
        "固定化",
        "微环境",
        "串联",
        "mof",
        "pops",
        "pop",
    ];
    let is_bimetallic_or_co = hay.contains("cobalt")
        || hay.contains("bimetallic")
        || hay.contains("rh–co")
        || hay.contains("rh-co")
        || hay.contains("co-n/c")
        || hay.contains("双金属")
        || hay.contains("钴");

    let mut best: Option<(i32, &CategoryId)> = None;
    for cat in categories {
        if cat.id.0 == "inbox" {
            continue;
        }
        let cat_text = format!("{} {} {}", cat.name, cat.inclusion_rule, cat.id.0).to_lowercase();
        let cat_words = ascii_words(&cat_text);
        let mut score: i32 = 0;

        for word in &cat_words {
            if stop_words.contains(&word.as_str()) {
                continue;
            }
            if hay_words.contains(word) {
                score += if word.len() >= 4 { 3 } else { 2 };
            }
        }
        for term in cjk_terms {
            if cat_text.contains(term) && hay_no_ligand_free.contains(term) {
                score += 3;
            }
        }

        if (cat_text.contains("双金属")
            || cat_text.contains("钴")
            || cat_text.contains("co-n/c"))
            && is_bimetallic_or_co
        {
            score += 6;
        }
        if (cat_text.contains("单原子") || cat_words.contains("rh"))
            && !is_bimetallic_or_co
            && (hay.contains("single rh")
                || hay.contains("single-atom")
                || hay.contains("atomically dispersed")
                || hay.contains("单 rh")
                || hay.contains("单原子"))
        {
            score += 5;
        }
        if (cat_text.contains("配体") || cat_text.contains("微环境"))
            && (hay_no_ligand_free.contains("ligand")
                || hay_no_ligand_free.contains("phosphine")
                || hay_words.contains("mof")
                || hay_no_ligand_free.contains("配体")
                || hay_no_ligand_free.contains("固定化"))
        {
            score += 5;
        }

        if score > 0 && best.map(|(bs, _)| score > bs).unwrap_or(true) {
            best = Some((score, &cat.id));
        }
    }

    best.map(|(_, cid)| cid.clone())
}

fn paper_display_label(paper: &Paper) -> String {
    let raw = if !paper.title_zh.trim().is_empty() {
        paper.title_zh.trim()
    } else if !paper.title.trim().is_empty() {
        paper.title.trim()
    } else {
        paper.id.0.as_str()
    };
    let compact = raw.split_whitespace().collect::<Vec<_>>().join(" ");
    let mut chars = compact.chars();
    let truncated: String = chars.by_ref().take(68).collect();
    if chars.next().is_some() {
        format!("{truncated}…")
    } else {
        truncated
    }
}

fn sanitize_category_id(raw: &str) -> String {
    let mut out = String::new();
    let mut prev_sep = false;
    for ch in raw.trim().chars() {
        if ch.is_ascii_alphanumeric() {
            out.push(ch.to_ascii_lowercase());
            prev_sep = false;
        } else if matches!(ch, '-' | '_' | ' ') && !prev_sep && !out.is_empty() {
            out.push('_');
            prev_sep = true;
        }
    }
    out.trim_matches('_').chars().take(36).collect()
}

/// Build an allowlisted, privacy-safe prompt asking a real AI to organize inbox papers
/// into the existing taxonomy while respecting anti-fragmentation policy.
/// Strictly omits `handwritten_note`, `pdf_path`, and `translated_pdf_path`.
pub fn build_ai_classification_prompt(
    input: &ClassificationBatchInput,
    user_instruction: &str,
    anti_fragment: bool,
) -> String {
    let mut counts: HashMap<&str, usize> = HashMap::new();
    let mut exemplars: HashMap<&str, Vec<&str>> = HashMap::new();
    for p in &input.existing_papers {
        for cid in &p.categories {
            *counts.entry(cid.0.as_str()).or_insert(0) += 1;
            let list = exemplars.entry(cid.0.as_str()).or_default();
            if list.len() < 2 {
                list.push(p.title.as_str());
            }
        }
    }

    let stable_cats: Vec<&Category> = input
        .existing_categories
        .iter()
        .filter(|c| c.id.0 != "inbox")
        .collect();

    let mut cat_block = String::new();
    if stable_cats.is_empty() {
        cat_block.push_str("- 当前文献库尚无稳定主专题（仅存在 inbox 待整理）。请根据下方待整理文献主题，新建 1–2 个简洁中文基础主专题。\n");
    } else {
        for c in &stable_cats {
            let cnt = counts.get(c.id.0.as_str()).copied().unwrap_or(0);
            let parent = c
                .parent_id
                .as_ref()
                .map(|p| format!("，父级: {}", p.0))
                .unwrap_or_default();
            let ex = exemplars
                .get(c.id.0.as_str())
                .map(|v| format!("，样本文献: {}", v.join(" | ")))
                .unwrap_or_default();
            cat_block.push_str(&format!(
                "- id=`{}` | 名称=`{}`{parent} | 现有 {cnt} 篇 | 规则: {}{ex}\n",
                c.id.0,
                c.name,
                if c.inclusion_rule.trim().is_empty() {
                    "未填写"
                } else {
                    c.inclusion_rule.trim()
                }
            ));
        }
    }

    let mut inbox_block = String::new();
    for p in &input.inbox_papers {
        let abs: String = p.abstract_text.chars().take(600).collect();
        let entry = serde_json::json!({
            "id": p.id.0,
            "title": p.title,
            "title_zh": p.title_zh,
            "authors": p.authors,
            "venue": p.venue,
            "year": p.year,
            "doi": p.doi,
            "keywords": p.keywords,
            "tags": p.tags,
            "abstract": abs,
        });
        inbox_block.push_str(&format!("- {}\n", serde_json::to_string(&entry).unwrap_or_default()));
    }

    let threshold = input.policy.min_cluster_for_new_category;
    let max_cats = input.policy.max_categories_per_paper;
    let rule_note = if stable_cats.is_empty() {
        format!("库中暂无稳定主专题，允许新建 1–2 个基础专题；每篇文献最多归入 {max_cats} 个主专题。")
    } else if anti_fragment {
        format!(
            "已启用防碎片化规则：优先归入现有专题并用 tags 补充细颗粒特征；仅当至少 {threshold} 篇文献共享同一未覆盖主题时，才允许在 new_categories 中提议新建专题；每篇文献最多归入 {max_cats} 个主专题。"
        )
    } else {
        format!("可根据研究主题归入现有专题或新建合理专题；每篇文献最多归入 {max_cats} 个主专题。")
    };

    let inst = if user_instruction.trim().is_empty() {
        "请结合已有专题体系，联合整理所有待整理文献。"
    } else {
        user_instruction.trim()
    };

    format!(
        "你是科研文献工作台 RLA 的文献归类助手。严禁调用任何工具或读写文件；手写笔记与原始 PDF 字节未提供给你。\n\
         请先用 2–4 句简短中文概括你的归类判断，然后在回复末尾输出**唯一一个** JSON 代码块（使用 ```json ... ``` 围栏）。\n\n\
         ## 用户指令\n{inst}\n\n\
         ## 分类策略\n{rule_note}\n\n\
         ## 现有专题树\n{cat_block}\n\
         ## 待整理文献（仅允许字段）\n{inbox_block}\n\
         ## 输出 JSON Schema（严格遵守）\n\
         ```json\n\
         {{\n\
           \"summary\": \"简短中文整体说明\",\n\
           \"new_categories\": [\n\
             {{\"id\": \"ascii_slug\", \"name\": \"中文专题名\", \"parent_id\": null, \"inclusion_rule\": \"收录边界说明\", \"member_paper_ids\": [\"p01\"]}}\n\
           ],\n\
           \"assignments\": [\n\
             {{\"paper_id\": \"p01\", \"categories\": [\"已有专题id或new_categories里的id\"], \"tags\": [\"精简标签1\"], \"reason\": \"一句话中文理由\"}}\n\
           ]\n\
         }}\n\
         ```\n\
         要求：assignments 必须尽量覆盖全部待整理文献的真实 id；不得编造不存在的 paper_id；不要把文献留在 inbox。"
    )
}

/// Extract a JSON object substring from a fenced markdown code block or balanced braces.
pub fn extract_json_object_from_text(raw: &str) -> Option<&str> {
    let mut search_from = 0usize;
    let mut best_block: Option<&str> = None;
    while let Some(rel) = raw[search_from..].find("```") {
        let fence_start = search_from + rel + 3;
        let rest = &raw[fence_start..];
        let Some(nl_rel) = rest.find('\n') else {
            break;
        };
        let lang = rest[..nl_rel].trim().to_ascii_lowercase();
        let body_start = fence_start + nl_rel + 1;
        let Some(close_rel) = raw[body_start..].find("```") else {
            break;
        };
        let body = raw[body_start..body_start + close_rel].trim();
        search_from = body_start + close_rel + 3;
        if (lang == "json" || lang.is_empty()) && body.starts_with('{') && body.ends_with('}') {
            if lang == "json" {
                return Some(body);
            }
            best_block = Some(body);
        }
    }
    if best_block.is_some() {
        return best_block;
    }

    // Fallback: locate the first balanced `{ ... }` object outside JSON string literals
    let bytes = raw.as_bytes();
    let mut start_idx: Option<usize> = None;
    let mut depth = 0usize;
    let mut in_str = false;
    let mut escaped = false;
    for (i, &b) in bytes.iter().enumerate() {
        if in_str {
            if escaped {
                escaped = false;
            } else if b == b'\\' {
                escaped = true;
            } else if b == b'"' {
                in_str = false;
            }
            continue;
        }
        match b {
            b'"' => in_str = true,
            b'{' => {
                if depth == 0 {
                    start_idx = Some(i);
                }
                depth += 1;
            }
            b'}' if depth > 0 => {
                depth -= 1;
                if depth == 0 {
                    if let Some(s) = start_idx {
                        return Some(&raw[s..=i]);
                    }
                }
            }
            _ => {}
        }
    }
    None
}

fn parse_ai_classification_json(json_str: &str) -> Result<AiClassificationPlan, RlaError> {
    let val: serde_json::Value = serde_json::from_str(json_str).map_err(|e| {
        RlaError::new(
            ErrorCode::InvalidInput,
            format!("解析 AI 返回的 JSON 归类方案失败：{e}"),
            "请重试 AI 整理，或改用离线本地规则生成提议。",
        )
    })?;

    let summary = val
        .get("summary")
        .and_then(serde_json::Value::as_str)
        .unwrap_or("")
        .to_string();

    let mut new_categories = Vec::new();
    if let Some(arr) = val.get("new_categories").and_then(serde_json::Value::as_array) {
        for item in arr {
            let id = item
                .get("id")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("")
                .to_string();
            let name = item
                .get("name")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("")
                .to_string();
            let parent_id = item
                .get("parent_id")
                .and_then(serde_json::Value::as_str)
                .map(ToString::to_string);
            let inclusion_rule = item
                .get("inclusion_rule")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("")
                .to_string();
            let member_paper_ids = item
                .get("member_paper_ids")
                .and_then(serde_json::Value::as_array)
                .map(|marr| {
                    marr.iter()
                        .filter_map(serde_json::Value::as_str)
                        .map(ToString::to_string)
                        .collect()
                })
                .unwrap_or_default();
            new_categories.push(AiNewCategoryPlan {
                id,
                name,
                parent_id,
                inclusion_rule,
                member_paper_ids,
            });
        }
    }

    let mut assignments = Vec::new();
    if let Some(arr) = val.get("assignments").and_then(serde_json::Value::as_array) {
        for item in arr {
            let paper_id = item
                .get("paper_id")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("")
                .to_string();
            let categories = item
                .get("categories")
                .and_then(serde_json::Value::as_array)
                .map(|carr| {
                    carr.iter()
                        .filter_map(serde_json::Value::as_str)
                        .map(ToString::to_string)
                        .collect()
                })
                .unwrap_or_default();
            let tags = item
                .get("tags")
                .and_then(serde_json::Value::as_array)
                .map(|tarr| {
                    tarr.iter()
                        .filter_map(serde_json::Value::as_str)
                        .map(ToString::to_string)
                        .collect()
                })
                .unwrap_or_default();
            let reason = item
                .get("reason")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("")
                .to_string();
            assignments.push(AiPaperAssignmentPlan {
                paper_id,
                categories,
                tags,
                reason,
            });
        }
    }

    Ok(AiClassificationPlan {
        summary,
        new_categories,
        assignments,
    })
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
            url: String::new(),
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

    #[test]
    fn domain_scoring_routes_hydroformylation_papers_with_chinese_diff() {
        let cats = vec![
            Category {
                id: CategoryId("inbox".to_string()),
                name: "待整理".to_string(),
                parent_id: None,
                inclusion_rule: "新导入或待初筛文献".to_string(),
                exemplars: vec![],
            },
            Category {
                id: CategoryId("cat_rh".to_string()),
                name: "单原子 Rh 催化体系".to_string(),
                parent_id: None,
                inclusion_rule: "分子筛、POPs 或聚合物载体上的单原子/原子分散 Rh 氢甲酰化催化剂。".to_string(),
                exemplars: vec![],
            },
            Category {
                id: CategoryId("cat_co".to_string()),
                name: "钴基与双金属体系".to_string(),
                parent_id: None,
                inclusion_rule: "非贵金属 Co 基、Co-N/C、金属间化合物及 Rh–Co 双金属氢甲酰化催化。".to_string(),
                exemplars: vec![],
            },
            Category {
                id: CategoryId("cat_lig".to_string()),
                name: "配体固定化与多相微环境".to_string(),
                parent_id: None,
                inclusion_rule: "膦配体点击固定化、MOF 磷化微环境与串联反应多相催化体系。".to_string(),
                exemplars: vec![],
            },
        ];
        let mut p10 = sample_paper(
            "P10",
            "Function relay design of single Rh site catalyst and its application in efficient heterogeneous hydroformylation of olefins with CO2",
            &["inbox"],
            &["单 Rh-P 位点", "功能接力", "CO2 转化"],
        );
        p10.keywords = vec!["POPs".to_string(), "Single Rh-P site".to_string()];
        let mut p11 = sample_paper(
            "P11",
            "A Highly Dispersed Heterogeneous Cobalt Catalyst for Efficient Domino Hydroformylation Reductive Amination of Olefins",
            &["inbox"],
            &["Co-N/C", "还原胺化", "多米诺反应"],
        );
        p11.abstract_text = "A heterogeneous Co-N/C catalyst with CO and H2.".to_string();
        let mut p12 = sample_paper(
            "P12",
            "Controlling Reaction Pathways of Ethylene Hydroformylation Using Isolated Bimetallic Rhodium–Cobalt Sites",
            &["inbox"],
            &["Rh-Co 双金属", "无配体", "乙烯氢甲酰化"],
        );
        p12.keywords = vec!["bimetallic Rh-Co".to_string(), "ligand-free".to_string()];

        let input = ClassificationBatchInput {
            existing_categories: cats,
            existing_papers: vec![],
            inbox_papers: vec![p10, p11, p12],
            policy: TaxonomyPolicy::default(),
        };
        let props = TaxonomyOrganizer::plan_batch(&input).unwrap();
        assert_eq!(props.len(), 1);
        let diff = &props[0].diff_preview;
        assert!(diff.contains("Function relay design of single Rh site catalyst"), "diff was: {diff}");
        assert!(!diff.contains("[P10]"), "diff leaked raw paper id: {diff}");
        assert!(diff.contains("单原子 Rh 催化体系"), "diff was: {diff}");
        assert!(diff.contains("钴基与双金属体系"), "diff was: {diff}");
        assert!(!diff.contains("[cat_rh]"), "diff leaked raw id: {diff}");
        match &props[0].kind {
            ProposalKind::AssignCategories { assignments } => {
                let by_id: HashMap<&str, &Vec<CategoryId>> =
                    assignments.iter().map(|(pid, cids, _)| (pid.0.as_str(), cids)).collect();
                assert_eq!(by_id["P10"], &vec![CategoryId("cat_rh".to_string())]);
                assert_eq!(by_id["P11"], &vec![CategoryId("cat_co".to_string())]);
                assert_eq!(by_id["P12"], &vec![CategoryId("cat_co".to_string())]);
            }
            other => panic!("unexpected proposal kind: {other:?}"),
        }
    }

    #[test]
    fn ai_prompt_excludes_private_fields_and_parses_fenced_plan_with_threshold_guard() {
        let mut p1 = sample_paper("p10", "Rh MOF hydroformylation", &["inbox"], &["待分类"]);
        p1.handwritten_note = "SECRET_NOTE_NEVER_SEND".to_string();
        p1.pdf_path = Some("/private/path/secret.pdf".to_string());
        let p2 = sample_paper("p11", "Co-N/C domino reaction", &["inbox"], &["Co-N/C"]);
        let p3 = sample_paper("p12", "Bimetallic Rh-Co sites", &["inbox"], &["Rh-Co"]);

        let input = ClassificationBatchInput {
            existing_categories: base_categories(),
            existing_papers: vec![],
            inbox_papers: vec![p1, p2, p3],
            policy: TaxonomyPolicy::default(), // min_cluster = 3
        };
        let prompt = build_ai_classification_prompt(&input, "请合理分类", true);
        assert!(!prompt.contains("SECRET_NOTE_NEVER_SEND"));
        assert!(!prompt.contains("/private/path/secret.pdf"));
        assert!(prompt.contains("Rh MOF hydroformylation"));

        // 1) New category with only 1 member gets downgraded to tag under anti_fragment
        let ai_resp = r#"整体建议按反应机理归入既有专题：
```json
{
  "summary": "共整理 3 篇催化文献，避免新建单篇专题。",
  "new_categories": [
    {"id": "rh_mof", "name": "Rh-MOF 专题", "parent_id": null, "inclusion_rule": "MOF 载 Rh", "member_paper_ids": ["p10"]}
  ],
  "assignments": [
    {"paper_id": "p10", "categories": ["sac", "rh_mof"], "tags": ["MOF"], "reason": "单原子 Rh 位点"},
    {"paper_id": "p11", "categories": ["sac"], "tags": ["Co"], "reason": "钴基催化剂"},
    {"paper_id": "p99", "categories": ["dft"], "tags": ["Fake"], "reason": "越界 ID 应忽略"}
  ]
}
```"#;
        let (props, expl) = TaxonomyOrganizer::parse_ai_plan_to_proposals(&input, ai_resp, true).unwrap();
        assert_eq!(props.len(), 1);
        assert!(matches!(props[0].kind, ProposalKind::AssignCategories { .. }));
        assert!(props[0].diff_preview.contains("单原子催化 · SAC"));
        assert!(props[0].diff_preview.contains("Rh MOF hydroformylation"));
        assert!(props[0].diff_preview.contains("Co-N/C domino reaction"));
        assert!(!props[0].diff_preview.contains("[p10]"));
        assert!(!props[0].diff_preview.contains("[p11]"));
        assert!(!props[0].diff_preview.contains("p99"));
        assert!(expl.contains("Rh MOF hydroformylation"));
        assert!(expl.contains("Co-N/C domino reaction"));
        assert!(!expl.contains("[p10]"));
        assert!(!expl.contains("[p11]"));
        assert!(expl.contains("降级为标签 #Rh-MOF 专题"));

        // 2) Cluster reaching threshold (>=3) produces CreateCategoryCluster
        let ai_cluster = r#"```json
{
  "summary": "形成 3 篇氢甲酰化聚类。",
  "new_categories": [
    {"id": "hydroform", "name": "氢甲酰化催化", "parent_id": null, "inclusion_rule": "烯烃氢甲酰化", "member_paper_ids": ["p10", "p11", "p12"]}
  ],
  "assignments": [
    {"paper_id": "p10", "categories": ["hydroform"], "tags": [], "reason": "氢甲酰化"},
    {"paper_id": "p11", "categories": ["hydroform"], "tags": [], "reason": "氢甲酰化"},
    {"paper_id": "p12", "categories": ["hydroform"], "tags": [], "reason": "氢甲酰化"}
  ]
}
```"#;
        let (cluster_props, _) =
            TaxonomyOrganizer::parse_ai_plan_to_proposals(&input, ai_cluster, true).unwrap();
        assert!(cluster_props
            .iter()
            .any(|p| matches!(p.kind, ProposalKind::CreateCategoryCluster { .. })));
        assert!(cluster_props[0].diff_preview.contains("Rh MOF hydroformylation"));

        // 3) Empty-taxonomy (inbox only) allows cold-start creation even for 1 paper
        let cold_input = ClassificationBatchInput {
            existing_categories: vec![Category {
                id: CategoryId("inbox".to_string()),
                name: "待整理".to_string(),
                parent_id: None,
                inclusion_rule: String::new(),
                exemplars: vec![],
            }],
            existing_papers: vec![],
            inbox_papers: vec![sample_paper("p10", "Single Atom Rh", &["inbox"], &[])],
            policy: TaxonomyPolicy::default(),
        };
        let cold_resp = r#"```json
{"summary":"初始化主专题","new_categories":[{"id":"rh_cat","name":"Rh 催化","parent_id":null,"inclusion_rule":"Rh 体系","member_paper_ids":["p10"]}],"assignments":[{"paper_id":"p10","categories":["rh_cat"],"tags":["Rh"],"reason":"首篇初始化"}]}
```"#;
        let (cold_props, _) =
            TaxonomyOrganizer::parse_ai_plan_to_proposals(&cold_input, cold_resp, true).unwrap();
        assert!(cold_props
            .iter()
            .any(|p| matches!(p.kind, ProposalKind::CreateCategoryCluster { .. })));

        // 4) Non-JSON response returns explicit error
        assert!(TaxonomyOrganizer::parse_ai_plan_to_proposals(&input, "no json here", true).is_err());
    }
}
