//! Headless application facade (`AppCommand -> AppEvent`).
//!
//! Both Tauri 2 (`apps/desktop`) and future GPUI (`apps/gpui-future`) as well as
//! `rla-cli` drive the workbench exclusively through this crate.

use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

use chrono::Utc;
use rla_ai::{ClassificationBatchInput, TaxonomyOrganizer};
use rla_connectors::NoteExporter;
use rla_domain::{
    compute_sha256_hex, AppPreferences, Category, CategoryId, DoctorStorageStatus, ErrorCode,
    EvidenceAnchor, ExportFormat, ExportOwnership, ExportReceipt, OpId, Paper, PaperId,
    PaperMetadataPatch, PdfHighlight, Proposal, ProposalKind, ReadingActivityEntry, ReadingStatus,
    RiskLevel, RlaError, TaxonomyPolicy, TranslationJob,
};
use rla_gateway::{ExecutionReceipt, WriteGateway};
use rla_pdf::{classify_page_blocks, LayoutClass, TextBlock};
pub use rla_pdf::{extract_pdf_metadata, is_useful_abstract, ExtractedPdfMetadata};
use rla_storage::{InMemoryStorage, OpLogEntry, StoragePort};
use tracing::info_span;

pub const MAX_PDF_BYTES: u64 = 64 * 1024 * 1024;

#[derive(Debug, Clone)]
pub enum AppCommand {
    InitDemoData,
    EnsureBaseInboxCategory,
    ListCategories,
    ListPapers,
    SearchPapers {
        query: String,
    },
    SetReadingStatus {
        paper_id: PaperId,
        status: ReadingStatus,
    },
    ToggleInReading {
        paper_id: PaperId,
    },
    ToggleInDeepRead {
        paper_id: PaperId,
    },
    UpdateHandwrittenNote {
        paper_id: PaperId,
        note: String,
    },
    UpdatePaperMetadata {
        paper_id: PaperId,
        patch: PaperMetadataPatch,
    },
    ToggleStarred {
        paper_id: PaperId,
    },
    AttachLocalPdf {
        paper_id: PaperId,
        pdf_path: PathBuf,
    },
    AttachTranslatedPdf {
        paper_id: PaperId,
        pdf_path: PathBuf,
    },
    ImportPaper {
        paper: Box<Paper>,
    },
    BatchImport {
        title: String,
        summary: String,
        categories: Vec<Category>,
        papers: Vec<Paper>,
    },
    AnswerQuestion {
        question: String,
        paper_ids: Vec<PaperId>,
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
    ListHighlights {
        paper_id: Option<PaperId>,
    },
    UpsertHighlight {
        highlight: PdfHighlight,
    },
    DeleteHighlight {
        highlight_id: String,
    },
    RecordReadingActivity {
        date_ymd: String,
        add_minutes: u32,
        paper_id: Option<PaperId>,
        add_annotations: u32,
    },
    ListReadingActivity,
    GetPreferences,
    SavePreferences {
        preferences: Box<AppPreferences>,
    },
    ListTranslationJobs,
    UpsertTranslationJob {
        job: TranslationJob,
    },
    RunDoctor,
}

#[derive(Debug, Clone)]
pub enum AppEvent {
    DemoInitialized {
        category_count: usize,
        paper_count: usize,
    },
    BaseInboxEnsured,
    CategoriesListed(Vec<Category>),
    PapersListed(Vec<Paper>),
    PapersFound(Vec<Paper>),
    ReadingStatusUpdated(Paper),
    PaperUpdated(Paper),
    AiAnswerGenerated {
        answer: String,
        cited_papers: Vec<PaperId>,
    },
    ProposalsGenerated(Vec<Proposal>),
    ProposalApplied(ExecutionReceipt),
    OperationUndone(OpId),
    NotesExported {
        content: Option<String>,
        receipt: ExportReceipt,
    },
    OpLogsListed(Vec<OpLogEntry>),
    PageLayoutClassified(LayoutClass),
    HighlightsListed(Vec<PdfHighlight>),
    HighlightUpdated(PdfHighlight),
    HighlightDeleted(String),
    ReadingActivityUpdated(ReadingActivityEntry),
    ReadingActivityListed(Vec<ReadingActivityEntry>),
    PreferencesLoaded(Box<AppPreferences>),
    TranslationJobsListed(Vec<TranslationJob>),
    TranslationJobUpdated(TranslationJob),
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
            AppCommand::EnsureBaseInboxCategory => "ensure_base_inbox_category",
            AppCommand::ListCategories => "list_categories",
            AppCommand::ListPapers => "list_papers",
            AppCommand::SearchPapers { .. } => "search_papers",
            AppCommand::SetReadingStatus { .. } => "set_reading_status",
            AppCommand::ToggleInReading { .. } => "toggle_in_reading",
            AppCommand::ToggleInDeepRead { .. } => "toggle_in_deep_read",
            AppCommand::UpdateHandwrittenNote { .. } => "update_handwritten_note",
            AppCommand::UpdatePaperMetadata { .. } => "update_paper_metadata",
            AppCommand::ToggleStarred { .. } => "toggle_starred",
            AppCommand::AttachLocalPdf { .. } => "attach_local_pdf",
            AppCommand::AttachTranslatedPdf { .. } => "attach_translated_pdf",
            AppCommand::ImportPaper { .. } => "import_paper",
            AppCommand::BatchImport { .. } => "batch_import",
            AppCommand::AnswerQuestion { .. } => "answer_question",
            AppCommand::PlanInboxClassification => "plan_inbox_classification",
            AppCommand::ApplyProposal { .. } => "apply_proposal",
            AppCommand::UndoOperation { .. } => "undo_operation",
            AppCommand::ExportNotes { .. } => "export_notes",
            AppCommand::ListOpLogs => "list_op_logs",
            AppCommand::ClassifyPageBlocks { .. } => "classify_page_blocks",
            AppCommand::ListHighlights { .. } => "list_highlights",
            AppCommand::UpsertHighlight { .. } => "upsert_highlight",
            AppCommand::DeleteHighlight { .. } => "delete_highlight",
            AppCommand::RecordReadingActivity { .. } => "record_reading_activity",
            AppCommand::ListReadingActivity => "list_reading_activity",
            AppCommand::GetPreferences => "get_preferences",
            AppCommand::SavePreferences { .. } => "save_preferences",
            AppCommand::ListTranslationJobs => "list_translation_jobs",
            AppCommand::UpsertTranslationJob { .. } => "upsert_translation_job",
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
                let today = Utc::now().date_naive();
                let seed_activity: &[(i64, u32, &str, u32)] = &[
                    (0, 36, "p01", 2),
                    (1, 24, "p02", 1),
                    (2, 45, "p01", 2),
                    (3, 18, "p03", 1),
                    (5, 30, "p04", 0),
                    (7, 42, "p02", 1),
                    (9, 28, "p01", 1),
                    (12, 34, "p07", 0),
                ];
                for (days_ago, mins, pid, ann) in seed_activity {
                    if let Some(d) = today.checked_sub_days(chrono::Days::new(*days_ago as u64)) {
                        let ymd = d.format("%Y-%m-%d").to_string();
                        self.storage.record_reading_activity(
                            &ymd,
                            *mins,
                            Some(&PaperId((*pid).to_string())),
                            *ann,
                        )?;
                    }
                }
                Ok(vec![AppEvent::DemoInitialized {
                    category_count,
                    paper_count,
                }])
            }
            AppCommand::EnsureBaseInboxCategory => {
                if self.storage.list_categories()?.is_empty() {
                    let inbox = Category {
                        id: CategoryId("inbox".to_string()),
                        name: "待整理".to_string(),
                        parent_id: None,
                        inclusion_rule: "新导入或待初筛文献，整理后移入稳定专题。".to_string(),
                        exemplars: vec![],
                    };
                    self.storage.save_categories_and_papers(vec![inbox], vec![])?;
                }
                Ok(vec![AppEvent::BaseInboxEnsured])
            }
            AppCommand::ListCategories => {
                let cats = self.storage.list_categories()?;
                Ok(vec![AppEvent::CategoriesListed(cats)])
            }
            AppCommand::ListPapers => {
                let papers = self.storage.list_papers()?;
                Ok(vec![AppEvent::PapersListed(papers)])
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
            AppCommand::ToggleInReading { paper_id } => {
                let paper = self.storage.toggle_in_reading(&paper_id)?;
                Ok(vec![AppEvent::PaperUpdated(paper)])
            }
            AppCommand::ToggleInDeepRead { paper_id } => {
                let paper = self.storage.toggle_in_deep_read(&paper_id)?;
                Ok(vec![AppEvent::PaperUpdated(paper)])
            }
            AppCommand::UpdateHandwrittenNote { paper_id, note } => {
                let paper = self.storage.update_handwritten_note(&paper_id, &note)?;
                Ok(vec![AppEvent::PaperUpdated(paper)])
            }
            AppCommand::UpdatePaperMetadata { paper_id, patch } => {
                let paper = self.storage.update_paper_metadata(&paper_id, &patch)?;
                Ok(vec![AppEvent::PaperUpdated(paper)])
            }
            AppCommand::ToggleStarred { paper_id } => {
                let paper = self.storage.toggle_starred(&paper_id)?;
                Ok(vec![AppEvent::PaperUpdated(paper)])
            }
            AppCommand::AttachLocalPdf { paper_id, pdf_path } => {
                let _ = read_bounded_pdf_bytes(&pdf_path)?;
                let path_str = pdf_path.to_string_lossy().into_owned();
                let paper = self.storage.set_pdf_path(&paper_id, Some(path_str))?;
                Ok(vec![AppEvent::PaperUpdated(paper)])
            }
            AppCommand::AttachTranslatedPdf { paper_id, pdf_path } => {
                let _ = read_bounded_pdf_bytes(&pdf_path)?;
                let path_str = pdf_path.to_string_lossy().into_owned();
                let paper = self
                    .storage
                    .set_translated_pdf_path(&paper_id, Some(path_str))?;
                Ok(vec![AppEvent::PaperUpdated(paper)])
            }
            AppCommand::ImportPaper { paper } => {
                let title = format!("导入本地文献：{}", paper.title);
                let diff_preview = format!("+ 新增文献 {} ({})", paper.id.0, paper.title);
                let digest_input = format!("import:{}:{}\n{}", paper.id.0, paper.title, diff_preview);
                let prop = Proposal {
                    id: format!("import-{}", paper.id.0),
                    title,
                    summary: "将本地 PDF 导入待整理列表".to_string(),
                    target_description: "RLA 本地文献库".to_string(),
                    risk: RiskLevel::LocalReversible,
                    plan_digest_hex: compute_sha256_hex(digest_input.as_bytes()),
                    diff_preview,
                    kind: ProposalKind::ImportPaper { paper },
                };
                let receipt = WriteGateway::apply_proposal(&mut self.storage, &prop, false)?;
                Ok(vec![AppEvent::ProposalApplied(receipt)])
            }
            AppCommand::BatchImport {
                title,
                summary,
                categories,
                papers,
            } => {
                let diff_preview = format!(
                    "+ 批量导入 {} 个专题 / {} 篇文献",
                    categories.len(),
                    papers.len()
                );
                let digest_input = format!("batch:{}:{}:{}", title, categories.len(), papers.len());
                let digest = compute_sha256_hex(digest_input.as_bytes());
                let prop = Proposal {
                    id: format!("batch-{}", &digest[..8]),
                    title,
                    summary,
                    target_description: "RLA 本地文献库".to_string(),
                    risk: RiskLevel::LocalReversible,
                    plan_digest_hex: digest,
                    diff_preview,
                    kind: ProposalKind::BatchImport { categories, papers },
                };
                let receipt = WriteGateway::apply_proposal(&mut self.storage, &prop, false)?;
                Ok(vec![AppEvent::ProposalApplied(receipt)])
            }
            AppCommand::AnswerQuestion {
                question,
                paper_ids,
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
                let (answer, cited_papers) = synthesize_local_answer(&question, &papers);
                Ok(vec![AppEvent::AiAnswerGenerated {
                    answer,
                    cited_papers,
                }])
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
            AppCommand::ListHighlights { paper_id } => {
                let list = self.storage.list_highlights(paper_id.as_ref())?;
                Ok(vec![AppEvent::HighlightsListed(list)])
            }
            AppCommand::UpsertHighlight { highlight } => {
                let saved = self.storage.upsert_highlight(highlight)?;
                Ok(vec![AppEvent::HighlightUpdated(saved)])
            }
            AppCommand::DeleteHighlight { highlight_id } => {
                self.storage.delete_highlight(&highlight_id)?;
                Ok(vec![AppEvent::HighlightDeleted(highlight_id)])
            }
            AppCommand::RecordReadingActivity {
                date_ymd,
                add_minutes,
                paper_id,
                add_annotations,
            } => {
                let entry = self.storage.record_reading_activity(
                    &date_ymd,
                    add_minutes,
                    paper_id.as_ref(),
                    add_annotations,
                )?;
                Ok(vec![AppEvent::ReadingActivityUpdated(entry)])
            }
            AppCommand::ListReadingActivity => {
                let entries = self.storage.list_reading_activity()?;
                Ok(vec![AppEvent::ReadingActivityListed(entries)])
            }
            AppCommand::GetPreferences => {
                let prefs = self.storage.get_preferences()?;
                Ok(vec![AppEvent::PreferencesLoaded(Box::new(prefs))])
            }
            AppCommand::SavePreferences { preferences } => {
                let saved = self.storage.save_preferences(&preferences)?;
                Ok(vec![AppEvent::PreferencesLoaded(Box::new(saved))])
            }
            AppCommand::ListTranslationJobs => {
                let jobs = self.storage.list_translation_jobs()?;
                Ok(vec![AppEvent::TranslationJobsListed(jobs)])
            }
            AppCommand::UpsertTranslationJob { job } => {
                let saved = self.storage.upsert_translation_job(job)?;
                Ok(vec![AppEvent::TranslationJobUpdated(saved)])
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
            name: "待整理".to_string(),
            parent_id: None,
            inclusion_rule: "新导入或待初筛文献，整理后移入稳定专题。".to_string(),
            exemplars: vec![],
        },
        Category {
            id: CategoryId("sac".to_string()),
            name: "单原子催化 · SAC".to_string(),
            parent_id: None,
            inclusion_rule: "M-N-C / 单原子及双原子电还原与氧化性能、失活与原位表征。".to_string(),
            exemplars: vec![PaperId("p01".to_string()), PaperId("p07".to_string())],
        },
        Category {
            id: CategoryId("sac-co2".to_string()),
            name: "Ni/Fe-N-C 电还原".to_string(),
            parent_id: Some(CategoryId("sac".to_string())),
            inclusion_rule: "轴向配体调控、M-N4 位点局域电子结构与 CO2 还原选择性。".to_string(),
            exemplars: vec![PaperId("p01".to_string())],
        },
        Category {
            id: CategoryId("dft".to_string()),
            name: "DFT 理论计算".to_string(),
            parent_id: None,
            inclusion_rule: "第一性原理反应能垒、溶剂化基准、恒电位 AIMD 与 MLIP 方法学。".to_string(),
            exemplars: vec![PaperId("p02".to_string()), PaperId("p03".to_string())],
        },
        Category {
            id: CategoryId("dft-aimd".to_string()),
            name: "恒电位 AIMD 与 MLIP".to_string(),
            parent_id: Some(CategoryId("dft".to_string())),
            inclusion_rule: "显式溶剂化动力学、C-C 偶联能垒及神经网络势能面采样。".to_string(),
            exemplars: vec![PaperId("p02".to_string())],
        },
        Category {
            id: CategoryId("interface".to_string()),
            name: "电催化界面机理".to_string(),
            parent_id: None,
            inclusion_rule: "双电层微环境、局部 pH 与原位谱学动力学。".to_string(),
            exemplars: vec![PaperId("p04".to_string())],
        },
    ];

    let mut p01 = demo_paper(
        "p01",
        "Dynamic Axial Ligand Switching on Atomically Dispersed Ni-N4 Sites",
        "原子分散 Ni-N4 位点动态轴向配体切换调控 CO2 电还原选择性",
        "L. Chen, Y. Wang*",
        "Nat. Catal.",
        2026,
        "10.1038/s41929-026-01482-w",
        &["sac", "sac-co2", "dft"],
        &["Ni-N4", "CO2RR", "PBE-D3"],
        ReadingStatus::DeepRead,
        true,
        true,
        "动态轴向 *OH 配位抬高 Ni dz2 轨道能级，将 *COOH 生成自由能垒降至 0.34 eV，在 -0.68 V vs. RHE 下实现 98.4% CO 法拉第效率。",
        "核心启发：轴向 *OH 配位抬高 d_z2 轨道，降低 *COOH 势垒。",
        vec![EvidenceAnchor {
            id: "e1".to_string(),
            label: "FE_CO & 能垒".to_string(),
            value: "98.4% @ -0.68 V vs. RHE (0.34 eV)".to_string(),
            page: 1,
            verified_by_human: true,
        }],
    );
    p01.keywords = vec!["Ni-N4".to_string(), "轴向配体".to_string(), "CO2RR".to_string()];

    let mut p02 = demo_paper(
        "p02",
        "Explicit Water-Layer Dynamics Modulate PCET on Cu(100)",
        "Cu(100) 表面显式水层动力学调控质子耦合电子转移",
        "R. K. Patel, J. Liu*",
        "J. Am. Chem. Soc.",
        2026,
        "10.1021/jacs.6c04129",
        &["dft", "dft-aimd", "interface"],
        &["AIMD", "Cu(100)"],
        ReadingStatus::Read,
        true,
        false,
        "通过 48 水分子层 18 ps 恒电位 AIMD 模拟，揭示界面氢键网络重构对 *OCCO 二聚能垒（0.41 eV）及 PCET 决速步的影响。",
        "注意 RPBE-D3 与组内 PBE-D3 基准的参考态差异。",
        vec![EvidenceAnchor {
            id: "e1".to_string(),
            label: "AIMD 二聚能垒".to_string(),
            value: "*OCCO 势垒 0.41 eV (48 H2O, 18 ps)".to_string(),
            page: 1,
            verified_by_human: true,
        }],
    );
    p02.keywords = vec!["AIMD".to_string(), "PCET".to_string(), "Cu(100)".to_string()];

    let mut p03 = demo_paper(
        "p03",
        "Benchmarking Implicit vs. Hybrid Solvation for Electrocatalysis",
        "电催化巨正则吸附能计算中隐式与混合溶剂化模型基准评测",
        "T. Lindqvist, A. Novak*",
        "J. Chem. Theory Comput.",
        2026,
        "10.1021/acs.jctc.6c00918",
        &["dft"],
        &["VASPsol", "溶剂化基准"],
        ReadingStatus::DeepRead,
        false,
        true,
        "系统对比纯隐式 VASPsol 与补充 3 个显式氢键水的混合溶剂化方案，发现后者对 *OH/*COOH 吸附能偏差平均误差可收敛至 0.04 eV。",
        "涉及 *OH / *COOH 固定补 3 个显式氢键水。",
        vec![EvidenceAnchor {
            id: "e1".to_string(),
            label: "溶剂化偏差".to_string(),
            value: "纯 VASPsol 偏差 0.18 eV；+3 H2O MAE 0.04 eV".to_string(),
            page: 1,
            verified_by_human: true,
        }],
    );
    p03.keywords = vec!["VASPsol".to_string(), "混合溶剂化".to_string(), "基准".to_string()];

    let papers = vec![
        p01,
        p02,
        p03,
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
            false,
            false,
            "利用原位表面增强拉曼光谱量化 Fe-N-C 催化界面碳酸氢根/碳酸根局域转化与局部 pH 梯度演化。",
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
            false,
            false,
            "构建邻位 Fe-Co 双核氮配位中心以优化 *OOH 解离与抗 Fenton 失活稳定性。",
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
            false,
            false,
            "分析长程静电截断、电荷转移分布与质子跳跃采样不足对水溶液 MLIP 稳定性的影响，提出标准验证清单。",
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
            false,
            false,
            "追踪 200 mA/cm2 MEA 电解工况下 Zn-N4 配位脱金属与基底碳腐蚀的耦合失活机制。",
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
            false,
            false,
            "提出非均相电催化反应自由能、零点能矫正与标准参考电位统一报告格式。",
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
    in_reading: bool,
    in_deep_read: bool,
    abstract_text: &str,
    handwritten_note: &str,
    evidence: Vec<EvidenceAnchor>,
) -> Paper {
    let confirmed_at = if reading == ReadingStatus::Unread {
        None
    } else {
        Some("2026-12-12T10:00:00Z".to_string())
    };
    let starred = matches!(id, "p01" | "p02" | "p06");
    Paper {
        id: PaperId(id.to_string()),
        title: title.to_string(),
        title_zh: title_zh.to_string(),
        authors: authors.to_string(),
        venue: venue.to_string(),
        year,
        doi: doi.to_string(),
        url: String::new(),
        categories: categories.iter().map(|c| CategoryId(c.to_string())).collect(),
        tags: tags.iter().map(|t| t.to_string()).collect(),
        reading,
        reading_confirmed_at: confirmed_at,
        starred,
        in_reading,
        in_deep_read,
        pdf_path: None,
        translated_pdf_path: None,
        abstract_text: abstract_text.to_string(),
        keywords: Vec::new(),
        handwritten_note: handwritten_note.to_string(),
        evidence,
    }
}

/// Read an ordinary local PDF file bounded to 64 MiB and check the `%PDF-` signature.
pub fn read_bounded_pdf_bytes(path: &Path) -> Result<Vec<u8>, RlaError> {
    let meta = fs::symlink_metadata(path).map_err(|e| {
        RlaError::new(
            ErrorCode::NotFound,
            format!("unable to stat PDF {}: {e}", path.display()),
            "Select an existing ordinary PDF file.",
        )
    })?;
    if meta.file_type().is_symlink() || !meta.is_file() {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            format!("PDF path must be a regular non-symlink file: {}", path.display()),
            "Choose an ordinary PDF file on a local drive.",
        ));
    }
    if meta.len() > MAX_PDF_BYTES {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            format!("PDF exceeds 64 MiB limit ({} bytes)", meta.len()),
            "Select a smaller PDF document.",
        ));
    }
    let bytes = fs::read(path).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("failed reading PDF {}: {e}", path.display()),
            "Verify read permissions on the selected PDF.",
        )
    })?;
    if bytes.len() as u64 > MAX_PDF_BYTES || !bytes.starts_with(b"%PDF-") {
        return Err(RlaError::new(
            ErrorCode::InvalidInput,
            format!("file does not have a valid %PDF- signature: {}", path.display()),
            "Select a valid PDF file.",
        ));
    }
    Ok(bytes)
}

/// Exclusively write a valid 2-page synthetic sample PDF for out-of-the-box PDF.js demo viewing.
pub fn write_sample_demo_pdf(dest: &Path) -> Result<(), RlaError> {
    if dest.exists() {
        return Ok(());
    }
    if let Some(parent) = dest.parent() {
        fs::create_dir_all(parent).map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed creating PDF directory {}: {e}", parent.display()),
                "Verify workspace directory permissions.",
            )
        })?;
    }

    let page1_stream = concat!(
        "BT\n",
        "/F1 11 Tf\n",
        "54 756 Td (Nature Catalysis (2026)  |  DOI: 10.1038/s41929-026-01482-w  |  Page 1/2) Tj\n",
        "/F1 16 Tf\n",
        "0 -30 Td (Dynamic Axial Ligand Switching on Atomically Dispersed Ni-N4 Sites) Tj\n",
        "0 -20 Td (Governs CO2 Electroreduction Selectivity) Tj\n",
        "/F1 11 Tf\n",
        "0 -24 Td (Authors: L. Chen, M. Zhang, Y. Wang*, H. Sato*) Tj\n",
        "/F1 12 Tf\n",
        "0 -28 Td (1. Abstract) Tj\n",
        "/F1 10.5 Tf\n",
        "0 -18 Td (Atomically dispersed Ni-N4 catalysts exhibit near-unity CO selectivity in CO2) Tj\n",
        "0 -15 Td (electroreduction (CO2RR), yet the dynamic evolution of axial coordination under) Tj\n",
        "0 -15 Td (working potentials remains elusive. Combining operando X-ray absorption spectroscopy) Tj\n",
        "0 -15 Td (with grand-canonical DFT (PBE-D3, ENCUT = 520 eV), we demonstrate that reversible) Tj\n",
        "0 -15 Td (*OH axial binding lowers the *COOH formation barrier by 0.34 eV and delivers) Tj\n",
        "0 -15 Td (98.4% FE_CO at -0.68 V vs. RHE.) Tj\n",
        "ET\n"
    );

    let page2_stream = concat!(
        "BT\n",
        "/F1 11 Tf\n",
        "54 756 Td (RLA Workbench Demo Paper p01  |  Page 2/2) Tj\n",
        "/F1 12 Tf\n",
        "0 -30 Td (2. Electrocatalytic Performance & Computational Details) Tj\n",
        "/F1 10.5 Tf\n",
        "0 -18 Td (In 0.5 M KHCO3 H-cell measurements, the Ni-N4-OH motif achieved a partial) Tj\n",
        "0 -15 Td (current density j_CO of 142 mA cm^-2 with an overpotential of 570 mV and) Tj\n",
        "0 -15 Td (stable operation over 120 h.) Tj\n",
        "0 -22 Td (Spin-polarized DFT calculations used VASP 6.4.2 with PAW pseudopotentials, PBE) Tj\n",
        "0 -15 Td (functional, Grimme D3 dispersion, 4x4x1 Monkhorst-Pack k-mesh, and implicit) Tj\n",
        "0 -15 Td (VASPsol solvation (epsilon = 78.4) with 3 explicit H-bond donors.) Tj\n",
        "ET\n"
    );

    let objects: Vec<String> = vec![
        "1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n".to_string(),
        "2 0 obj\n<< /Type /Pages /Kids [3 0 R 6 0 R] /Count 2 >>\nendobj\n".to_string(),
        "3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>\nendobj\n".to_string(),
        format!("4 0 obj\n<< /Length {} >>\nstream\n{}endstream\nendobj\n", page1_stream.len(), page1_stream),
        "5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n".to_string(),
        "6 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 7 0 R >>\nendobj\n".to_string(),
        format!("7 0 obj\n<< /Length {} >>\nstream\n{}endstream\nendobj\n", page2_stream.len(), page2_stream),
    ];

    let mut pdf = Vec::new();
    pdf.extend_from_slice(b"%PDF-1.4\n");
    let mut offsets = Vec::with_capacity(objects.len());
    for obj in &objects {
        offsets.push(pdf.len());
        pdf.extend_from_slice(obj.as_bytes());
    }
    let xref_offset = pdf.len();
    pdf.extend_from_slice(format!("xref\n0 {}\n0000000000 65535 f \n", objects.len() + 1).as_bytes());
    for off in offsets {
        pdf.extend_from_slice(format!("{off:010} 00000 n \n").as_bytes());
    }
    pdf.extend_from_slice(
        format!(
            "trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n",
            objects.len() + 1
        )
        .as_bytes(),
    );

    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(dest)
        .map_err(|e| {
            RlaError::new(
                ErrorCode::IoError,
                format!("failed creating sample PDF {}: {e}", dest.display()),
                "Verify write permissions in workspace.",
            )
        })?;
    file.write_all(&pdf).map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("failed writing sample PDF: {e}"),
            "Check disk space.",
        )
    })?;
    file.sync_all().map_err(|e| {
        RlaError::new(
            ErrorCode::IoError,
            format!("failed syncing sample PDF: {e}"),
            "Check filesystem health.",
        )
    })?;
    Ok(())
}

fn synthesize_local_answer(question: &str, papers: &[Paper]) -> (String, Vec<PaperId>) {
    let tokens: Vec<String> = question
        .split_whitespace()
        .map(|s| s.to_lowercase())
        .collect();
    let mut scored: Vec<(&Paper, usize)> = papers
        .iter()
        .map(|p| {
            let hay = format!(
                "{} {} {} {} {}",
                p.title,
                p.title_zh,
                p.tags.join(" "),
                p.handwritten_note,
                p.evidence
                    .iter()
                    .map(|e| format!("{} {}", e.label, e.value))
                    .collect::<Vec<_>>()
                    .join(" ")
            )
            .to_lowercase();
            let hits = tokens.iter().filter(|t| hay.contains(t.as_str())).count();
            (p, hits)
        })
        .collect();
    scored.sort_by_key(|a| std::cmp::Reverse(a.1));

    let chosen: Vec<&Paper> = scored.into_iter().take(4).map(|(p, _)| p).collect();
    if chosen.is_empty() {
        return (
            "当前范围暂无可用文献，请先选中文献或导入资料。".to_string(),
            Vec::new(),
        );
    }

    let mut out = format!(
        "【本地只读检索汇总 · 范围 {} 篇】针对问题「{}」：\n",
        papers.len(),
        question.trim()
    );
    let mut cited = Vec::with_capacity(chosen.len());
    for p in chosen {
        cited.push(p.id.clone());
        let ev_str = if p.evidence.is_empty() {
            format!("{} ({}, {})", p.title_zh, p.venue, p.year)
        } else {
            p.evidence
                .iter()
                .map(|e| format!("{}: {} [p.{}]", e.label, e.value, e.page))
                .collect::<Vec<_>>()
                .join("；")
        };
        out.push_str(&format!("• {} ({})：{}\n", p.id.0.to_uppercase(), p.venue, ev_str));
    }
    out.push_str("\n（提示：以上内容全部基于本地 SQLite 与已锚定证据生成，零外发，不修改任何文献与手写笔记。）");
    (out, cited)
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
                category_count: 6,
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

    #[test]
    fn sample_pdf_generation_bounded_read_and_local_qa_work() {
        let dir = TempDir::new().unwrap();
        let pdf_path = dir.path().join("pdfs").join("p01-sample.pdf");
        write_sample_demo_pdf(&pdf_path).unwrap();
        let bytes = read_bounded_pdf_bytes(&pdf_path).unwrap();
        assert!(bytes.starts_with(b"%PDF-1.4"));

        let bad_file = dir.path().join("not-a-pdf.txt");
        fs::write(&bad_file, b"hello").unwrap();
        assert_eq!(
            read_bounded_pdf_bytes(&bad_file).unwrap_err().code,
            ErrorCode::InvalidInput
        );

        let db = dir.path().join("rla.sqlite3");
        let storage = SqliteStorage::init_new(&db, "ws-qa").unwrap();
        let mut app = WorkbenchApp::new(storage);
        app.dispatch(AppCommand::InitDemoData).unwrap();

        app.dispatch(AppCommand::AttachLocalPdf {
            paper_id: PaperId("p01".to_string()),
            pdf_path: pdf_path.clone(),
        })
        .unwrap();
        let updated = app
            .dispatch(AppCommand::UpdateHandwrittenNote {
                paper_id: PaperId("p01".to_string()),
                note: "Added desktop insight".to_string(),
            })
            .unwrap();
        match &updated[0] {
            AppEvent::PaperUpdated(p) => {
                assert_eq!(p.handwritten_note, "Added desktop insight");
                assert!(p.pdf_path.is_some());
            }
            _ => panic!("expected PaperUpdated"),
        }

        let qa = app
            .dispatch(AppCommand::AnswerQuestion {
                question: "VASPsol PBE-D3".to_string(),
                paper_ids: vec![],
            })
            .unwrap();
        match &qa[0] {
            AppEvent::AiAnswerGenerated {
                answer,
                cited_papers,
            } => {
                assert!(answer.contains("本地只读检索汇总"));
                assert!(!cited_papers.is_empty());
            }
            _ => panic!("expected AiAnswerGenerated"),
        }
    }
}
