//! Headless application facade (`AppCommand -> AppEvent`).
//!
//! Both Tauri 2 (`apps/desktop`) and future GPUI (`apps/gpui-future`) as well as
//! `rla-cli` drive the workbench exclusively through this crate.

use std::path::PathBuf;

use chrono::Utc;
use rla_ai::{ClassificationBatchInput, TaxonomyOrganizer};
use rla_connectors::NoteExporter;
use rla_domain::{
    Category, CategoryId, DoctorStorageStatus, EvidenceAnchor, ExportFormat, ExportOwnership,
    ExportReceipt, OpId, Paper, PaperId, Proposal, ReadingStatus, RlaError, TaxonomyPolicy,
};
use rla_gateway::{ExecutionReceipt, WriteGateway};
use rla_pdf::{classify_page_blocks, LayoutClass, TextBlock};
use rla_storage::{InMemoryStorage, OpLogEntry, StoragePort};
use tracing::info_span;

#[derive(Debug, Clone)]
pub enum AppCommand {
    InitDemoData,
    SearchPapers {
        query: String,
    },
    SetReadingStatus {
        paper_id: PaperId,
        status: ReadingStatus,
    },
    PlanInboxClassification,
    ApplyProposal {
        proposal: Box<Proposal>,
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
        output_path: Option<PathBuf>,
    },
    ListOpLogs,
    ClassifyPageBlocks {
        page_width: i32,
        blocks: Vec<TextBlock>,
    },
    RunDoctor,
}

#[derive(Debug, Clone)]
pub enum AppEvent {
    DemoInitialized {
        category_count: usize,
        paper_count: usize,
    },
    PapersFound(Vec<Paper>),
    ReadingStatusUpdated(Paper),
    ProposalsGenerated(Vec<Proposal>),
    ProposalApplied(ExecutionReceipt),
    OperationUndone(OpId),
    NotesExported {
        content: Option<String>,
        receipt: ExportReceipt,
    },
    OpLogsListed(Vec<OpLogEntry>),
    PageLayoutClassified(LayoutClass),
    DoctorReport(DoctorStorageStatus),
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
        let cmd_name = match &cmd {
            AppCommand::InitDemoData => "init_demo_data",
            AppCommand::SearchPapers { .. } => "search_papers",
            AppCommand::SetReadingStatus { .. } => "set_reading_status",
            AppCommand::PlanInboxClassification => "plan_inbox_classification",
            AppCommand::ApplyProposal { .. } => "apply_proposal",
            AppCommand::UndoOperation { .. } => "undo_operation",
            AppCommand::ExportNotes { .. } => "export_notes",
            AppCommand::ListOpLogs => "list_op_logs",
            AppCommand::ClassifyPageBlocks { .. } => "classify_page_blocks",
            AppCommand::RunDoctor => "run_doctor",
        };
        let span = info_span!("rla_dispatch", command = cmd_name);
        let _entered = span.enter();

        match cmd {
            AppCommand::InitDemoData => {
                let (categories, papers) = seed_demo_library();
                let category_count = categories.len();
                let paper_count = papers.len();
                self.storage.save_categories_and_papers(categories, papers)?;
                Ok(vec![AppEvent::DemoInitialized {
                    category_count,
                    paper_count,
                }])
            }
            AppCommand::SearchPapers { query } => {
                let papers = self.storage.search_papers(&query)?;
                Ok(vec![AppEvent::PapersFound(papers)])
            }
            AppCommand::SetReadingStatus { paper_id, status } => {
                let ts = if status == ReadingStatus::Unread {
                    None
                } else {
                    Some(Utc::now().to_rfc3339())
                };
                let paper = self.storage.set_reading_status(&paper_id, status, ts)?;
                Ok(vec![AppEvent::ReadingStatusUpdated(paper)])
            }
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
                output_path,
            } => {
                let papers = if paper_ids.is_empty() {
                    self.storage.list_papers()?
                } else {
                    let mut selected = Vec::with_capacity(paper_ids.len());
                    for id in &paper_ids {
                        selected.push(self.storage.get_paper(id)?);
                    }
                    selected
                };
                if let Some(path) = output_path {
                    let receipt = WriteGateway::export_to_new_file(
                        &papers,
                        format,
                        ownership,
                        obsidian_links,
                        &path,
                    )?;
                    Ok(vec![AppEvent::NotesExported {
                        content: None,
                        receipt,
                    }])
                } else {
                    let (content, receipt) = NoteExporter::export_with_manifest(
                        &papers,
                        format,
                        ownership,
                        obsidian_links,
                    )?;
                    Ok(vec![AppEvent::NotesExported {
                        content: Some(content),
                        receipt,
                    }])
                }
            }
            AppCommand::ListOpLogs => {
                let logs = self.storage.list_op_logs()?;
                Ok(vec![AppEvent::OpLogsListed(logs)])
            }
            AppCommand::ClassifyPageBlocks { page_width, blocks } => {
                let layout = classify_page_blocks(page_width, &blocks);
                Ok(vec![AppEvent::PageLayoutClassified(layout)])
            }
            AppCommand::RunDoctor => {
                let integrity_ok = self.storage.integrity_check()?;
                let status = DoctorStorageStatus {
                    backend: self.storage.backend_name().to_string(),
                    schema_version: self.storage.schema_version(),
                    integrity_ok,
                    paper_count: self.storage.list_papers()?.len(),
                    category_count: self.storage.list_categories()?.len(),
                    op_log_count: self.storage.list_op_logs()?.len(),
                };
                Ok(vec![AppEvent::DoctorReport(status)])
            }
        }
    }
}

pub fn seed_demo_library() -> (Vec<Category>, Vec<Paper>) {
    let categories = vec![
        Category {
            id: CategoryId("inbox".to_string()),
            name: "收件箱 · Zotero".to_string(),
            inclusion_rule: "新导入或待初筛文献，整理后移入稳定专题。".to_string(),
            exemplars: vec![],
        },
        Category {
            id: CategoryId("sac".to_string()),
            name: "单原子催化 · SAC".to_string(),
            inclusion_rule: "M-N-C / 单原子及双原子电还原与氧化性能、失活与原位表征。".to_string(),
            exemplars: vec![PaperId("p01".to_string()), PaperId("p07".to_string())],
        },
        Category {
            id: CategoryId("dft".to_string()),
            name: "DFT 理论计算".to_string(),
            inclusion_rule: "第一性原理反应能垒、溶剂化基准、恒电位 AIMD 与 MLIP 方法学。".to_string(),
            exemplars: vec![PaperId("p02".to_string()), PaperId("p03".to_string())],
        },
        Category {
            id: CategoryId("interface".to_string()),
            name: "电催化界面机理".to_string(),
            inclusion_rule: "双电层微环境、局部 pH 与原位谱学动力学。".to_string(),
            exemplars: vec![PaperId("p04".to_string())],
        },
    ];

    let papers = vec![
        demo_paper(
            "p01",
            "Dynamic Axial Ligand Switching on Atomically Dispersed Ni-N4 Sites",
            "原子分散 Ni-N4 位点动态轴向配体切换调控 CO2 电还原选择性",
            "L. Chen, Y. Wang*",
            "Nat. Catal.",
            2026,
            "10.1038/s41929-026-01482-w",
            &["sac", "dft"],
            &["Ni-N4", "CO2RR", "PBE-D3"],
            ReadingStatus::DeepRead,
            "核心启发：轴向 *OH 配位抬高 d_z2 轨道，降低 *COOH 势垒。",
            vec![EvidenceAnchor {
                id: "e1".to_string(),
                label: "FE_CO & 能垒".to_string(),
                value: "98.4% @ -0.68 V vs. RHE (0.34 eV)".to_string(),
                page: 1,
                verified_by_human: true,
            }],
        ),
        demo_paper(
            "p02",
            "Explicit Water-Layer Dynamics Modulate PCET on Cu(100)",
            "Cu(100) 表面显式水层动力学调控质子耦合电子转移",
            "R. K. Patel, J. Liu*",
            "J. Am. Chem. Soc.",
            2026,
            "10.1021/jacs.6c04129",
            &["dft", "interface"],
            &["AIMD", "Cu(100)"],
            ReadingStatus::DeepRead,
            "注意 RPBE-D3 与组内 PBE-D3 基准的参考态差异。",
            vec![EvidenceAnchor {
                id: "e1".to_string(),
                label: "AIMD 二聚能垒".to_string(),
                value: "*OCCO 势垒 0.41 eV (48 H2O, 18 ps)".to_string(),
                page: 1,
                verified_by_human: true,
            }],
        ),
        demo_paper(
            "p03",
            "Benchmarking Implicit vs. Hybrid Solvation for Electrocatalysis",
            "电催化巨正则吸附能计算中隐式与混合溶剂化模型基准评测",
            "T. Lindqvist, A. Novak*",
            "J. Chem. Theory Comput.",
            2026,
            "10.1021/acs.jctc.6c00918",
            &["dft"],
            &["VASPsol", "溶剂化基准"],
            ReadingStatus::Read,
            "涉及 *OH / *COOH 固定补 3 个显式氢键水。",
            vec![EvidenceAnchor {
                id: "e1".to_string(),
                label: "溶剂化偏差".to_string(),
                value: "纯 VASPsol 偏差 0.18 eV；+3 H2O MAE 0.04 eV".to_string(),
                page: 1,
                verified_by_human: true,
            }],
        ),
        demo_paper(
            "p04",
            "Operando Raman Fingerprints of Carbonate Equilibrium Near Fe-N-C",
            "Fe-N-C 阴极附近碳酸盐平衡的原位表面增强拉曼指纹",
            "W. Zhou, K. Tan*",
            "ACS Catal.",
            2026,
            "10.1021/acscatal.6c02711",
            &["interface", "sac"],
            &["原位Raman", "局部pH"],
            ReadingStatus::Read,
            "",
            vec![],
        ),
        demo_paper(
            "p05",
            "Coordination Microenvironment of Dual-Atom Fe-Co Sites for Acidic ORR",
            "双原子 Fe-Co 位点配位微环境工程提升酸性氧还原性能",
            "Y. Sun, C. Li*",
            "Angew. Chem. Int. Ed.",
            2026,
            "10.1002/anie.202611043",
            &["inbox"],
            &["Fe-Co双原子", "ORR", "待分类"],
            ReadingStatus::Unread,
            "",
            vec![],
        ),
        demo_paper(
            "p06",
            "Machine-Learning Interatomic Potentials for Aqueous Electrochemical Interfaces",
            "机器学习原子间势用于水溶液电化学界面的常见陷阱与验证标准",
            "E. Gomez, B. Choi*",
            "Chem. Sci.",
            2026,
            "10.1039/d6sc01920a",
            &["inbox"],
            &["MLIP", "待分类"],
            ReadingStatus::Unread,
            "",
            vec![],
        ),
        demo_paper(
            "p07",
            "Degradation Pathways of Zn-N4 Single-Atom Catalysts in High-Current MEA",
            "高电流密度膜电极工况下 Zn-N4 单原子催化剂的失活路径",
            "Q. Lin, F. Weber*",
            "Energy Environ. Sci.",
            2025,
            "10.1039/d5ee04401k",
            &["sac", "interface"],
            &["Zn-N4", "MEA"],
            ReadingStatus::Read,
            "",
            vec![],
        ),
        demo_paper(
            "p08",
            "Standardized Reporting Checklist for DFT Reaction Pathways",
            "非均相电催化 DFT 反应路径计算的标准化报告核对清单",
            "H. Kim, N. Brooks*",
            "ACS Energy Lett.",
            2026,
            "10.1021/acsenergylett.6c00315",
            &["inbox"],
            &["DFT核对清单", "待分类"],
            ReadingStatus::Unread,
            "",
            vec![],
        ),
    ];

    (categories, papers)
}

#[allow(clippy::too_many_arguments)]
fn demo_paper(
    id: &str,
    title: &str,
    title_zh: &str,
    authors: &str,
    venue: &str,
    year: u16,
    doi: &str,
    categories: &[&str],
    tags: &[&str],
    reading: ReadingStatus,
    handwritten_note: &str,
    evidence: Vec<EvidenceAnchor>,
) -> Paper {
    let confirmed_at = if reading == ReadingStatus::Unread {
        None
    } else {
        Some("2026-12-12T10:00:00Z".to_string())
    };
    Paper {
        id: PaperId(id.to_string()),
        title: title.to_string(),
        title_zh: title_zh.to_string(),
        authors: authors.to_string(),
        venue: venue.to_string(),
        year,
        doi: doi.to_string(),
        categories: categories.iter().map(|c| CategoryId(c.to_string())).collect(),
        tags: tags.iter().map(|t| t.to_string()).collect(),
        reading,
        reading_confirmed_at: confirmed_at,
        handwritten_note: handwritten_note.to_string(),
        evidence,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rla_storage::SqliteStorage;
    use tempfile::TempDir;

    #[test]
    fn full_headless_app_workflow_on_sqlite() {
        let dir = TempDir::new().unwrap();
        let db = dir.path().join("rla.sqlite3");
        let storage = SqliteStorage::init_new(&db, "ws-app-e2e").unwrap();
        let mut app = WorkbenchApp::new(storage);

        let init_ev = app.dispatch(AppCommand::InitDemoData).unwrap();
        assert!(matches!(
            init_ev.as_slice(),
            [AppEvent::DemoInitialized {
                category_count: 4,
                paper_count: 8
            }]
        ));

        let plan_ev = app.dispatch(AppCommand::PlanInboxClassification).unwrap();
        let proposals = match &plan_ev[0] {
            AppEvent::ProposalsGenerated(p) => p.clone(),
            _ => panic!("expected proposals"),
        };
        assert_eq!(proposals.len(), 1);

        let apply_ev = app
            .dispatch(AppCommand::ApplyProposal {
                proposal: Box::new(proposals[0].clone()),
                explicit_outbound_confirmed: false,
            })
            .unwrap();
        let op_id = match &apply_ev[0] {
            AppEvent::ProposalApplied(r) => r.op_id.clone(),
            _ => panic!("expected receipt"),
        };

        // Inbox should now be empty
        let inbox_after = app
            .dispatch(AppCommand::SearchPapers {
                query: "$in:inbox".to_string(),
            })
            .unwrap();
        match &inbox_after[0] {
            AppEvent::PapersFound(list) => assert_eq!(list.len(), 0),
            _ => panic!("expected search results"),
        }

        // Undo restores 3 inbox papers
        app.dispatch(AppCommand::UndoOperation { op_id }).unwrap();
        let inbox_restored = app
            .dispatch(AppCommand::SearchPapers {
                query: "$in:inbox".to_string(),
            })
            .unwrap();
        match &inbox_restored[0] {
            AppEvent::PapersFound(list) => assert_eq!(list.len(), 3),
            _ => panic!("expected search results"),
        }
    }
}
