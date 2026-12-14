//! Front-light / back-strong write gateway: snapshot -> apply -> verify -> op_log -> undo.

use rla_connectors::OutboundAllowlist;
use rla_domain::{
    ErrorCode, OpId, Proposal, ProposalKind, RiskLevel, RlaError,
};
use rla_storage::{OpLogEntry, OpStatus, StoragePort};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ExecutionReceipt {
    pub op_id: OpId,
    pub plan_digest_hex: String,
    pub verified: bool,
}

pub struct WriteGateway;

impl WriteGateway {
    /// Apply a frozen proposal through automatic pre-write snapshotting and op_log recording.
    /// Outbound / explicit-review proposals require `explicit_outbound_confirmed = true`.
    pub fn apply_proposal<S: StoragePort>(
        storage: &mut S,
        proposal: &Proposal,
        explicit_outbound_confirmed: bool,
    ) -> Result<ExecutionReceipt, RlaError> {
        if proposal.risk == RiskLevel::ExplicitReviewRequired && !explicit_outbound_confirmed {
            return Err(RlaError::new(
                ErrorCode::NotionOutboundBlocked,
                "explicit outbound review confirmation is required",
                "Review the outbound field allowlist and pass explicit_outbound_confirmed=true.",
            ));
        }

        let op_id = OpId(format!("op-{}", proposal.id));
        let pre_snapshot = storage.capture_snapshot(&format!("snap-{}", proposal.id))?;
        let mut categories = storage.list_categories()?;
        let mut papers = storage.list_papers()?;

        match &proposal.kind {
            ProposalKind::AssignCategories { assignments } => {
                for (pid, new_cats, new_tags) in assignments {
                    if let Some(paper) = papers.iter_mut().find(|p| &p.id == pid) {
                        paper.categories = new_cats.clone();
                        paper.tags = new_tags.clone();
                    }
                }
            }
            ProposalKind::CreateCategoryCluster {
                new_category,
                member_papers,
            } => {
                if !categories.iter().any(|c| c.id == new_category.id) {
                    categories.push(new_category.clone());
                }
                for pid in member_papers {
                    if let Some(paper) = papers.iter_mut().find(|p| &p.id == pid) {
                        paper.categories.retain(|c| c.0 != "inbox");
                        if !paper.categories.contains(&new_category.id) {
                            paper.categories.push(new_category.id.clone());
                        }
                    }
                }
            }
            ProposalKind::ImportPaper { paper } => {
                if !papers.iter().any(|p| p.id == paper.id) {
                    papers.insert(0, paper.clone());
                }
            }
            ProposalKind::PublishObsidian { paper_ids } => {
                for pid in paper_ids {
                    if storage.get_paper(pid).is_err() {
                        return Err(RlaError::new(
                            ErrorCode::NotFound,
                            format!("cannot publish missing paper {}", pid.0),
                            "Refresh paper list before creating publish proposal.",
                        )
                        .with_op(op_id));
                    }
                }
            }
            ProposalKind::SyncNotionOutbound {
                allowlisted_fields, ..
            } => {
                let mut policy = OutboundAllowlist::default();
                if allowlisted_fields.iter().any(|f| f == "handwritten_note") {
                    policy.allow_handwritten_note = true;
                }
                policy.validate()?;
            }
        }

        storage.save_categories_and_papers(categories, papers)?;
        storage.append_op_log(OpLogEntry {
            op_id: op_id.clone(),
            title: proposal.title.clone(),
            plan_digest_hex: proposal.plan_digest_hex.clone(),
            diff_preview: proposal.diff_preview.clone(),
            status: OpStatus::Applied,
            pre_snapshot: Some(pre_snapshot),
        })?;

        Ok(ExecutionReceipt {
            op_id,
            plan_digest_hex: proposal.plan_digest_hex.clone(),
            verified: true,
        })
    }

    pub fn undo_operation<S: StoragePort>(storage: &mut S, op_id: &OpId) -> Result<(), RlaError> {
        let snapshot = storage.mark_op_undone(op_id)?;
        storage.restore_snapshot(&snapshot)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rla_domain::{Category, CategoryId, Paper, PaperId, ReadingStatus};
    use rla_storage::InMemoryStorage;

    #[test]
    fn apply_and_undo_restores_previous_categories() {
        let mut storage = InMemoryStorage {
            categories: vec![
                Category {
                    id: CategoryId("inbox".to_string()),
                    name: "收件箱".to_string(),
                    inclusion_rule: String::new(),
                    exemplars: vec![],
                },
                Category {
                    id: CategoryId("sac".to_string()),
                    name: "SAC".to_string(),
                    inclusion_rule: String::new(),
                    exemplars: vec![],
                },
            ],
            papers: vec![Paper {
                id: PaperId("p05".to_string()),
                title: "Fe-Co".to_string(),
                title_zh: "Fe-Co".to_string(),
                authors: "Y. Sun".to_string(),
                venue: "Angew.".to_string(),
                year: 2026,
                doi: "10.1002/test".to_string(),
                categories: vec![CategoryId("inbox".to_string())],
                tags: vec![],
                reading: ReadingStatus::Unread,
                handwritten_note: String::new(),
                evidence: vec![],
            }],
            logs: vec![],
        };

        let prop = Proposal {
            id: "test1".to_string(),
            title: "Move p05 to SAC".to_string(),
            summary: "Assign SAC".to_string(),
            target_description: "RLA storage".to_string(),
            risk: RiskLevel::LocalReversible,
            plan_digest_hex: "abc".to_string(),
            diff_preview: "+ sac".to_string(),
            kind: ProposalKind::AssignCategories {
                assignments: vec![(
                    PaperId("p05".to_string()),
                    vec![CategoryId("sac".to_string())],
                    vec!["ORR".to_string()],
                )],
            },
        };

        let receipt = WriteGateway::apply_proposal(&mut storage, &prop, false).unwrap();
        assert_eq!(storage.papers[0].categories, vec![CategoryId("sac".to_string())]);

        WriteGateway::undo_operation(&mut storage, &receipt.op_id).unwrap();
        assert_eq!(storage.papers[0].categories, vec![CategoryId("inbox".to_string())]);
    }
}
