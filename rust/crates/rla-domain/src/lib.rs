//! Pure domain types, policies, error codes, and proposal contracts for RLA.
//!
//! This crate performs zero filesystem, SQLite, or network IO.

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct PaperId(pub String);

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct CategoryId(pub String);

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct OpId(pub String);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReadingStatus {
    Unread,
    Read,
    DeepRead,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RiskLevel {
    /// Local reversible state updates (e.g. category tagging, derived note generation).
    LocalReversible,
    /// Outbound cloud transfer or overwriting existing user targets; requires explicit review.
    ExplicitReviewRequired,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExportFormat {
    Markdown,
    PrintHtml,
    Bibtex,
    CslJson,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExportOwnership {
    Merged,
    HandwrittenOnly,
    GeneratedOnly,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Category {
    pub id: CategoryId,
    pub name: String,
    pub inclusion_rule: String,
    pub exemplars: Vec<PaperId>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TaxonomyPolicy {
    pub min_cluster_for_new_category: usize,
    pub max_categories_per_paper: usize,
    pub allow_free_tags: bool,
}

impl Default for TaxonomyPolicy {
    fn default() -> Self {
        Self {
            min_cluster_for_new_category: 3,
            max_categories_per_paper: 2,
            allow_free_tags: true,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EvidenceAnchor {
    pub id: String,
    pub label: String,
    pub value: String,
    pub page: u32,
    pub verified_by_human: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Paper {
    pub id: PaperId,
    pub title: String,
    pub title_zh: String,
    pub authors: String,
    pub venue: String,
    pub year: u16,
    pub doi: String,
    pub categories: Vec<CategoryId>,
    pub tags: Vec<String>,
    pub reading: ReadingStatus,
    pub handwritten_note: String,
    pub evidence: Vec<EvidenceAnchor>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ProposalKind {
    AssignCategories {
        assignments: Vec<(PaperId, Vec<CategoryId>, Vec<String>)>,
    },
    CreateCategoryCluster {
        new_category: Category,
        member_papers: Vec<PaperId>,
    },
    ImportPaper {
        paper: Paper,
    },
    PublishObsidian {
        paper_ids: Vec<PaperId>,
    },
    SyncNotionOutbound {
        paper_ids: Vec<PaperId>,
        allowlisted_fields: Vec<String>,
    },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Proposal {
    pub id: String,
    pub title: String,
    pub summary: String,
    pub target_description: String,
    pub risk: RiskLevel,
    pub plan_digest_hex: String,
    pub diff_preview: String,
    pub kind: ProposalKind,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ErrorCode {
    NotFound,
    InvalidInput,
    StorageSchemaMismatch,
    HandwrittenOwnershipProtected,
    NotionOutboundBlocked,
    TaxonomyThresholdNotMet,
    UndoUnavailable,
    ExternalConnectorOffline,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RlaError {
    pub code: ErrorCode,
    pub op_id: Option<OpId>,
    pub message: String,
    pub remediation: String,
}

impl RlaError {
    pub fn new(code: ErrorCode, message: impl Into<String>, remediation: impl Into<String>) -> Self {
        Self {
            code,
            op_id: None,
            message: message.into(),
            remediation: remediation.into(),
        }
    }

    pub fn with_op(mut self, op_id: OpId) -> Self {
        self.op_id = Some(op_id);
        self
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_taxonomy_policy_prevents_single_paper_category_explosion() {
        let policy = TaxonomyPolicy::default();
        assert_eq!(policy.min_cluster_for_new_category, 3);
        assert_eq!(policy.max_categories_per_paper, 2);
        assert!(policy.allow_free_tags);
    }
}
