//! Headless application facade (`AppCommand -> AppEvent`).
//!
//! Both Tauri 2 (`apps/desktop`) and future GPUI (`apps/gpui-future`) as well as
//! `rla-cli` drive the workbench exclusively through this crate.

use rla_ai::{ClassificationBatchInput, TaxonomyOrganizer};
use rla_connectors::NoteExporter;
use rla_domain::{
    CategoryId, ExportFormat, ExportOwnership, OpId, PaperId, Proposal, RlaError, TaxonomyPolicy,
};
use rla_gateway::{ExecutionReceipt, WriteGateway};
use rla_storage::{InMemoryStorage, StoragePort};

#[derive(Debug, Clone)]
pub enum AppCommand {
    PlanInboxClassification,
    ApplyProposal {
        proposal: Proposal,
        explicit_outbound_confirmed: bool,
    },
    UndoOperation {
        op_id: OpId,
    },
    ExportNotes {
        paper_ids: Vec<PaperId>,
        format: ExportFormat,
        ownership: ExportOwnership,
        obsidian_links: bool,
    },
    RunDoctor,
}

#[derive(Debug, Clone)]
pub enum AppEvent {
    ProposalsGenerated(Vec<Proposal>),
    ProposalApplied(ExecutionReceipt),
    OperationUndone(OpId),
    NotesExported(String),
    DoctorReport(String),
}

pub struct WorkbenchApp<S: StoragePort = InMemoryStorage> {
    pub storage: S,
    pub policy: TaxonomyPolicy,
}

impl<S: StoragePort> WorkbenchApp<S> {
    pub fn new(storage: S) -> Self {
        Self {
            storage,
            policy: TaxonomyPolicy::default(),
        }
    }

    pub fn dispatch(&mut self, cmd: AppCommand) -> Result<Vec<AppEvent>, RlaError> {
        match cmd {
            AppCommand::PlanInboxClassification => {
                let categories = self.storage.list_categories()?;
                let all_papers = self.storage.list_papers()?;
                let inbox_id = CategoryId("inbox".to_string());
                let (inbox_papers, existing_papers): (Vec<_>, Vec<_>) = all_papers
                    .into_iter()
                    .partition(|p| p.categories.contains(&inbox_id));

                let proposals = TaxonomyOrganizer::plan_batch(&ClassificationBatchInput {
                    existing_categories: categories,
                    existing_papers,
                    inbox_papers,
                    policy: self.policy.clone(),
                })?;
                Ok(vec![AppEvent::ProposalsGenerated(proposals)])
            }
            AppCommand::ApplyProposal {
                proposal,
                explicit_outbound_confirmed,
            } => {
                let receipt = WriteGateway::apply_proposal(
                    &mut self.storage,
                    &proposal,
                    explicit_outbound_confirmed,
                )?;
                Ok(vec![AppEvent::ProposalApplied(receipt)])
            }
            AppCommand::UndoOperation { op_id } => {
                WriteGateway::undo_operation(&mut self.storage, &op_id)?;
                Ok(vec![AppEvent::OperationUndone(op_id)])
            }
            AppCommand::ExportNotes {
                paper_ids,
                format,
                ownership,
                obsidian_links,
            } => {
                let mut papers = Vec::with_capacity(paper_ids.len());
                for id in &paper_ids {
                    papers.push(self.storage.get_paper(id)?);
                }
                let rendered = NoteExporter::render(&papers, format, ownership, obsidian_links);
                Ok(vec![AppEvent::NotesExported(rendered)])
            }
            AppCommand::RunDoctor => {
                let schema_ver = self.storage.schema_version();
                let paper_count = self.storage.list_papers()?.len();
                let log_count = self.storage.list_op_logs()?.len();
                Ok(vec![AppEvent::DoctorReport(format!(
                    "schema_v={schema_ver}; papers={paper_count}; op_logs={log_count}; status=ok"
                ))])
            }
        }
    }
}
