//! Incipit-inspired native GPUI literature workbench.

use std::collections::HashSet;
use std::path::{Path, PathBuf};

use gpui_kit::component::button::{Button, ButtonVariant, ButtonVariants as _};
use gpui_kit::component::input::{Input, InputEvent, InputState, Textarea, TextareaState};
use gpui_kit::component::scroll::ScrollableElement as _;
use gpui_kit::component::{ActiveTheme as _, IconName, Sizable as _, Theme, ThemeMode, TitleBar};
use gpui_kit::prelude::FluentBuilder as _;
use gpui_kit::{
    AnyElement, AppContext as _, Context, Entity, FontWeight, InteractiveElement as _, IntoElement,
    ParentElement as _, Render, SharedString, StatefulInteractiveElement as _, Styled as _,
    Subscription, Window, div, hsla, px,
};
use rla_domain::{
    Category, DoctorStorageStatus, ErrorCode, ExportFormat, ExportOwnership, OpId, Paper, PaperId,
    Proposal, ReadingStatus, RiskLevel, RlaError,
};
use rla_storage::{OpLogEntry, OpStatus};

use crate::controller::{
    AiAnswer, GpuiController, HighlightColor, PaperAnnotations, PaperMetadata, default_workspace_dir,
};
use crate::pdf_view::{LoadPdfRequest, PdfReaderView, PdfViewEvent};

#[derive(Clone, Copy, PartialEq, Eq)]
enum ReadingMode {
    OriginalPdf,
    Bilingual,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum NavSection {
    Field,
    GlobalAi,
    List,
    Export,
    History,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum DrawerTab {
    Desk,
    Tray,
}

#[derive(Clone)]
struct QaEntry {
    question: String,
    answer: AiAnswer,
}

struct Palette {
    canvas: gpui_kit::Hsla,
    card: gpui_kit::Hsla,
    card_alt: gpui_kit::Hsla,
    rail: gpui_kit::Hsla,
    border: gpui_kit::Hsla,
    fg: gpui_kit::Hsla,
    muted: gpui_kit::Hsla,
    accent: gpui_kit::Hsla,
    sage: gpui_kit::Hsla,
    danger_bg: gpui_kit::Hsla,
}

impl Palette {
    fn from_app(cx: &gpui_kit::App) -> Self {
        if cx.theme().is_dark() {
            Self {
                canvas: hsla(36.0 / 360.0, 0.08, 0.10, 1.0),
                card: hsla(36.0 / 360.0, 0.08, 0.14, 1.0),
                card_alt: hsla(36.0 / 360.0, 0.07, 0.18, 1.0),
                rail: hsla(36.0 / 360.0, 0.08, 0.12, 1.0),
                border: hsla(36.0 / 360.0, 0.08, 0.24, 1.0),
                fg: hsla(40.0 / 360.0, 0.22, 0.91, 1.0),
                muted: hsla(38.0 / 360.0, 0.10, 0.65, 1.0),
                accent: hsla(30.0 / 360.0, 0.72, 0.56, 1.0),
                sage: hsla(142.0 / 360.0, 0.36, 0.52, 1.0),
                danger_bg: hsla(4.0 / 360.0, 0.55, 0.25, 1.0),
            }
        } else {
            Self {
                canvas: hsla(40.0 / 360.0, 0.36, 0.97, 1.0),
                card: hsla(40.0 / 360.0, 0.38, 0.99, 1.0),
                card_alt: hsla(38.0 / 360.0, 0.28, 0.94, 1.0),
                rail: hsla(38.0 / 360.0, 0.32, 0.95, 1.0),
                border: hsla(36.0 / 360.0, 0.18, 0.85, 1.0),
                fg: hsla(30.0 / 360.0, 0.16, 0.15, 1.0),
                muted: hsla(32.0 / 360.0, 0.10, 0.44, 1.0),
                accent: hsla(26.0 / 360.0, 0.74, 0.48, 1.0),
                sage: hsla(145.0 / 360.0, 0.34, 0.38, 1.0),
                danger_bg: hsla(4.0 / 360.0, 0.78, 0.94, 1.0),
            }
        }
    }
}

pub struct WorkbenchView {
    controller: GpuiController,
    categories: Vec<Category>,
    all_papers: Vec<Paper>,
    filtered_papers: Vec<Paper>,
    op_logs: Vec<OpLogEntry>,
    doctor: DoctorStorageStatus,

    section: NavSection,
    selected_paper_id: Option<PaperId>,
    reading_mode: ReadingMode,
    current_annotations: PaperAnnotations,
    current_pdf_page: usize,
    sync_bilingual_scroll: bool,
    abstract_expanded: bool,
    drawer: Option<DrawerTab>,
    desk_ids: Vec<PaperId>,
    tray_ids: Vec<PaperId>,

    search_query: String,
    search_input: Entity<InputState>,
    ai_input: Entity<InputState>,
    note_textarea: Entity<TextareaState>,
    pdf_view: Entity<PdfReaderView>,
    translated_pdf_view: Entity<PdfReaderView>,

    proposals: Vec<Proposal>,
    qa_history: Vec<QaEntry>,
    last_applied_op: Option<(OpId, String)>,

    export_format: ExportFormat,
    export_ownership: ExportOwnership,
    export_obsidian_links: bool,
    export_preview: String,

    banner_notice: Option<String>,
    banner_error: Option<String>,

    _subs: Vec<Subscription>,
}

impl WorkbenchView {
    pub fn new(window: &mut Window, cx: &mut Context<Self>) -> Self {
        let ws_dir = default_workspace_dir();
        let mut controller = GpuiController::open_or_init_dir(ws_dir)
            .expect("failed initializing RLA GPUI workspace");
        let snapshot = controller
            .snapshot()
            .expect("failed reading initial workspace snapshot");

        let desk_ids = snapshot
            .papers
            .iter()
            .filter(|p| matches!(p.reading, ReadingStatus::DeepRead))
            .map(|p| p.id.clone())
            .collect();
        let tray_ids = snapshot
            .papers
            .iter()
            .filter(|p| p.categories.is_empty())
            .take(3)
            .map(|p| p.id.clone())
            .collect();

        let search_input =
            cx.new(|cx| InputState::new(window, cx).placeholder("搜索文献 / $in:inbox / $starred..."));
        let ai_input = cx.new(|cx| InputState::new(window, cx).placeholder("输入检索问题..."));
        let note_textarea = cx.new(|cx| {
            TextareaState::new(window, cx)
                .placeholder("记录笔记（支持中文输入法）...")
                .rows(8)
                .soft_wrap(true)
        });
        let pdf_view = cx.new(|cx| PdfReaderView::new(window, cx));
        let translated_pdf_view = cx.new(|cx| PdfReaderView::new_mirror(window, cx));

        let sub_search =
            cx.subscribe_in(&search_input, window, |this, input, event, _window, cx| {
                if matches!(event, InputEvent::Change | InputEvent::PressEnter { .. }) {
                    let q = input.read(cx).value().to_string();
                    this.apply_search(q, cx);
                }
            });

        let sub_ai = cx.subscribe_in(&ai_input, window, |this, _, event, window, cx| {
            if matches!(event, InputEvent::PressEnter { .. }) {
                this.submit_ai_question(window, cx);
            }
        });

        let sub_pdf = cx.subscribe_in(&pdf_view, window, |this, _, event, window, cx| match event {
            PdfViewEvent::AttachRequested(pid) => {
                this.pick_and_attach_pdf(PaperId(pid.clone()), window, cx);
            }
            PdfViewEvent::CurrentPageChanged(pg) => {
                this.current_pdf_page = *pg;
                if this.sync_bilingual_scroll {
                    this.translated_pdf_view
                        .update(cx, |v, cx| v.sync_to_page(*pg, cx));
                }
            }
            PdfViewEvent::HighlightCreated(hl) => {
                this.current_annotations.highlights.push(hl.clone());
                if let Some(pid) = &this.selected_paper_id {
                    if let Err(err) = this.controller.save_annotations(pid, &this.current_annotations) {
                        this.set_error(err);
                    } else {
                        this.set_notice(format!("已高亮 P{}", hl.page_idx + 1));
                    }
                }
                cx.notify();
            }
            PdfViewEvent::HighlightUpdated(updated) => {
                if let Some(item) = this
                    .current_annotations
                    .highlights
                    .iter_mut()
                    .find(|h| h.id == updated.id)
                {
                    item.color = updated.color;
                    item.note = updated.note.clone();
                }
                let synced = this.current_annotations.highlights.clone();
                this.pdf_view.update(cx, |v, cx| v.set_highlights(synced, cx));
                if let Some(pid) = &this.selected_paper_id {
                    if let Err(err) = this.controller.save_annotations(pid, &this.current_annotations) {
                        this.set_error(err);
                    } else {
                        this.set_notice("已更新高亮");
                    }
                }
                cx.notify();
            }
            PdfViewEvent::HighlightDeleted(hl_id) => {
                this.delete_highlight(hl_id.clone(), cx);
            }
            PdfViewEvent::AppendQuoteToNote { page_1based, quote } => {
                let existing = this.note_textarea.read(cx).value().to_string();
                let next = if existing.trim().is_empty() {
                    format!("> \"{quote}\" (P{page_1based})\n")
                } else {
                    format!("{}\n\n> \"{quote}\" (P{page_1based})\n", existing.trim_end())
                };
                this.note_textarea
                    .update(cx, |s, cx| s.set_value(next, window, cx));
                this.save_handwritten_note(cx);
            }
            PdfViewEvent::CopiedText(snippet) => {
                this.set_notice(format!("已复制：\"{snippet}\""));
                cx.notify();
            }
            PdfViewEvent::MetadataExtracted { paper_id, metadata } => {
                if this
                    .selected_paper_id
                    .as_ref()
                    .is_some_and(|p| p.0 == *paper_id)
                    && this.current_annotations.metadata.is_none()
                    && (!metadata.title.is_empty() || !metadata.doi.is_empty())
                {
                    this.current_annotations.metadata = Some(PaperMetadata::from(metadata.clone()));
                    if let Some(pid) = &this.selected_paper_id {
                        let _ = this.controller.save_annotations(pid, &this.current_annotations);
                    }
                    cx.notify();
                }
            }
        });

        let sub_tr_pdf = cx.subscribe_in(
            &translated_pdf_view,
            window,
            |this, _, event, window, cx| match event {
                PdfViewEvent::AttachRequested(pid) => {
                    this.pick_and_attach_translated_pdf(PaperId(pid.clone()), window, cx);
                }
                PdfViewEvent::CurrentPageChanged(pg) => {
                    this.current_pdf_page = *pg;
                    if this.sync_bilingual_scroll {
                        this.pdf_view.update(cx, |v, cx| v.sync_to_page(*pg, cx));
                    }
                }
                _ => {}
            },
        );

        let all_papers = snapshot.papers;
        let filtered_papers = all_papers.clone();

        Self {
            controller,
            categories: snapshot.categories,
            all_papers,
            filtered_papers,
            op_logs: snapshot.op_logs,
            doctor: snapshot.doctor,
            section: NavSection::Field,
            selected_paper_id: None,
            reading_mode: ReadingMode::OriginalPdf,
            current_annotations: PaperAnnotations::default(),
            current_pdf_page: 0,
            sync_bilingual_scroll: true,
            abstract_expanded: false,
            drawer: None,
            desk_ids,
            tray_ids,
            search_query: String::new(),
            search_input,
            ai_input,
            note_textarea,
            pdf_view,
            translated_pdf_view,
            proposals: Vec::new(),
            qa_history: Vec::new(),
            last_applied_op: None,
            export_format: ExportFormat::Markdown,
            export_ownership: ExportOwnership::Merged,
            export_obsidian_links: true,
            export_preview: String::new(),
            banner_notice: None,
            banner_error: None,
            _subs: vec![sub_search, sub_ai, sub_pdf, sub_tr_pdf],
        }
    }

    fn set_error(&mut self, err: RlaError) {
        let msg = err.to_string();
        self.banner_error = Some(msg);
        self.banner_notice = None;
    }

    fn set_notice(&mut self, msg: impl Into<String>) {
        self.banner_notice = Some(msg.into());
        self.banner_error = None;
    }

    fn refresh_snapshot(&mut self, cx: &mut Context<Self>) {
        match self.controller.snapshot() {
            Ok(snap) => {
                self.categories = snap.categories;
                self.all_papers = snap.papers;
                self.op_logs = snap.op_logs;
                self.doctor = snap.doctor;
                self.apply_search(self.search_query.clone(), cx);
            }
            Err(err) => {
                self.set_error(err);
                cx.notify();
            }
        }
    }

    fn apply_search(&mut self, query: String, cx: &mut Context<Self>) {
        self.search_query = query.clone();
        let trimmed = query.trim();
        let res = if trimmed.is_empty() {
            Ok(self.all_papers.clone())
        } else {
            self.controller.search_papers(trimmed.to_string())
        };
        match res {
            Ok(list) => self.filtered_papers = list,
            Err(err) => self.set_error(err),
        }
        cx.notify();
    }

    fn set_quick_filter(&mut self, query: &str, window: &mut Window, cx: &mut Context<Self>) {
        self.search_input
            .update(cx, |s, cx| s.set_value(query.to_string(), window, cx));
        self.apply_search(query.to_string(), cx);
    }

    fn open_paper(
        &mut self,
        paper_id: PaperId,
        target_page: Option<usize>,
        highlight_quote: Option<String>,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        let paper = match self.controller.get_paper(&paper_id) {
            Ok(p) => p,
            Err(err) => {
                self.set_error(err);
                cx.notify();
                return;
            }
        };

        self.selected_paper_id = Some(paper_id.clone());
        self.abstract_expanded = false;
        let note = paper.handwritten_note.clone();
        self.note_textarea
            .update(cx, |s, cx| s.set_value(note, window, cx));

        let annotations = match self.controller.load_annotations(&paper_id) {
            Ok(ann) => ann,
            Err(err) => {
                self.set_error(err);
                PaperAnnotations::default()
            }
        };
        let target_idx = target_page.unwrap_or(1).saturating_sub(1);
        self.current_pdf_page = target_idx;
        let highlights_for_pdf = annotations.highlights.clone();
        let translated_path = annotations
            .translated_pdf_path
            .as_deref()
            .map(PathBuf::from)
            .filter(|p| p.is_file())
            .or_else(|| {
                paper
                    .pdf_path
                    .as_deref()
                    .and_then(|p| GpuiController::find_sibling_translated_pdf(Path::new(p)))
            });
        self.current_annotations = annotations;

        if !self.desk_ids.contains(&paper_id) {
            self.desk_ids.push(paper_id.clone());
        }

        if paper.pdf_path.is_some() {
            match self.controller.read_pdf_bytes(&paper_id) {
                Ok(bytes) => {
                    self.pdf_view.update(cx, |view, cx| {
                        view.load_pdf_bytes(
                            LoadPdfRequest {
                                paper_id: paper.id.0.clone(),
                                title: paper.title.clone(),
                                pdf_path: paper.pdf_path.clone(),
                                bytes,
                                target_page_1based: target_page,
                                highlight_quote,
                                highlights: highlights_for_pdf,
                            },
                            window,
                            cx,
                        );
                    });
                }
                Err(err) => {
                    self.set_error(err);
                    self.pdf_view.update(cx, |view, cx| {
                        view.set_paper_without_pdf(paper.id.0.clone(), paper.title.clone(), window, cx);
                    });
                }
            }
        } else {
            self.pdf_view.update(cx, |view, cx| {
                view.set_paper_without_pdf(paper.id.0.clone(), paper.title.clone(), window, cx);
            });
        }

        if let Some(tr_path) = translated_path {
            match GpuiController::read_pdf_path_bytes(&tr_path) {
                Ok(tr_bytes) => {
                    let tr_str = tr_path.to_string_lossy().into_owned();
                    self.translated_pdf_view.update(cx, |view, cx| {
                        view.load_pdf_bytes(
                            LoadPdfRequest {
                                paper_id: paper.id.0.clone(),
                                title: paper.title.clone(),
                                pdf_path: Some(tr_str),
                                bytes: tr_bytes,
                                target_page_1based: target_page,
                                highlight_quote: None,
                                highlights: Vec::new(),
                            },
                            window,
                            cx,
                        );
                    });
                }
                Err(_) => {
                    self.translated_pdf_view.update(cx, |view, cx| {
                        view.set_paper_without_pdf(paper.id.0.clone(), paper.title.clone(), window, cx);
                    });
                }
            }
        } else {
            self.translated_pdf_view.update(cx, |view, cx| {
                view.set_paper_without_pdf(paper.id.0.clone(), paper.title.clone(), window, cx);
            });
        }
        cx.notify();
    }

    fn pick_and_attach_pdf(
        &mut self,
        paper_id: PaperId,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        let picked = rfd::FileDialog::new()
            .set_title("选择本地 PDF")
            .add_filter("PDF 文件", &["pdf"])
            .pick_file();
        let Some(path) = picked else {
            return;
        };

        match self.controller.attach_local_pdf(paper_id.clone(), path.clone()) {
            Ok(_) => {
                self.set_notice(format!("已关联 PDF: {}", path.display()));
                self.refresh_snapshot(cx);
                self.open_paper(paper_id, Some(1), None, window, cx);
            }
            Err(err) => {
                self.set_error(err);
                cx.notify();
            }
        }
    }

    fn pick_and_attach_translated_pdf(
        &mut self,
        paper_id: PaperId,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        let picked = rfd::FileDialog::new()
            .set_title("选择译文 PDF（pdf2zh / pdf2cn）")
            .add_filter("PDF 文件", &["pdf"])
            .pick_file();
        let Some(path) = picked else {
            return;
        };

        match GpuiController::read_pdf_path_bytes(&path) {
            Ok(bytes) => {
                let path_str = path.to_string_lossy().into_owned();
                self.current_annotations.translated_pdf_path = Some(path_str.clone());
                if let Err(err) = self
                    .controller
                    .save_annotations(&paper_id, &self.current_annotations)
                {
                    self.set_error(err);
                    cx.notify();
                    return;
                }
                let page_1based = Some(self.current_pdf_page + 1);
                let title = self
                    .controller
                    .get_paper(&paper_id)
                    .map(|p| p.title)
                    .unwrap_or_default();
                self.translated_pdf_view.update(cx, |view, cx| {
                    view.load_pdf_bytes(
                        LoadPdfRequest {
                            paper_id: paper_id.0.clone(),
                            title,
                            pdf_path: Some(path_str),
                            bytes,
                            target_page_1based: page_1based,
                            highlight_quote: None,
                            highlights: Vec::new(),
                        },
                        window,
                        cx,
                    );
                });
                self.set_notice(format!("已关联译文 PDF: {}", path.display()));
            }
            Err(err) => self.set_error(err),
        }
        cx.notify();
    }

    fn detect_metadata_from_pdf(&mut self, cx: &mut Context<Self>) {
        let Some(pid) = self.selected_paper_id.clone() else {
            return;
        };
        let Some(extracted) = self.pdf_view.read(cx).extract_metadata_now() else {
            self.set_notice("请先关联 PDF");
            cx.notify();
            return;
        };
        self.current_annotations.metadata = Some(PaperMetadata::from(extracted));
        match self.controller.save_annotations(&pid, &self.current_annotations) {
            Ok(()) => self.set_notice("已自动识别文献信息"),
            Err(err) => self.set_error(err),
        }
        cx.notify();
    }

    fn import_jasminum_dialog(&mut self, cx: &mut Context<Self>) {
        let Some(pid) = self.selected_paper_id.clone() else {
            return;
        };
        let picked = rfd::FileDialog::new()
            .set_title("导入 Jasminum / Zotero JSON 信息")
            .add_filter("JSON 文件", &["json"])
            .pick_file();
        let Some(path) = picked else {
            return;
        };
        match GpuiController::import_jasminum_or_csl_json(&path) {
            Ok(meta) => {
                self.current_annotations.metadata = Some(meta);
                match self.controller.save_annotations(&pid, &self.current_annotations) {
                    Ok(()) => self.set_notice("已导入 Jasminum 信息"),
                    Err(err) => self.set_error(err),
                }
            }
            Err(err) => self.set_error(err),
        }
        cx.notify();
    }

    fn save_handwritten_note(&mut self, cx: &mut Context<Self>) {
        let Some(paper_id) = self.selected_paper_id.clone() else {
            return;
        };
        let note = self.note_textarea.read(cx).value().to_string();
        match self.controller.update_handwritten_note(paper_id, note) {
            Ok(_) => {
                self.set_notice("笔记已保存");
                self.refresh_snapshot(cx);
            }
            Err(err) => {
                self.set_error(err);
                cx.notify();
            }
        }
    }

    fn delete_highlight(&mut self, hl_id: String, cx: &mut Context<Self>) {
        self.current_annotations.highlights.retain(|h| h.id != hl_id);
        let highlights = self.current_annotations.highlights.clone();
        self.pdf_view.update(cx, |v, cx| v.set_highlights(highlights, cx));
        if let Some(pid) = &self.selected_paper_id {
            match self.controller.save_annotations(pid, &self.current_annotations) {
                Ok(()) => self.set_notice("已取消高亮"),
                Err(err) => self.set_error(err),
            }
        }
        cx.notify();
    }

    fn update_reading_status(&mut self, status: ReadingStatus, cx: &mut Context<Self>) {
        let Some(paper_id) = self.selected_paper_id.clone() else {
            return;
        };
        match self.controller.set_reading_status(paper_id, status) {
            Ok(_) => {
                self.set_notice(format!("阅读状态已更新为 {}", reading_label(status)));
                self.refresh_snapshot(cx);
            }
            Err(err) => {
                self.set_error(err);
                cx.notify();
            }
        }
    }

    fn toggle_star(&mut self, paper_id: PaperId, cx: &mut Context<Self>) {
        match self.controller.toggle_starred(paper_id) {
            Ok(p) => {
                self.set_notice(if p.starred { "已加入收藏" } else { "已取消收藏" });
                self.refresh_snapshot(cx);
            }
            Err(err) => {
                self.set_error(err);
                cx.notify();
            }
        }
    }

    fn toggle_in_list(list: &mut Vec<PaperId>, id: &PaperId) -> bool {
        if let Some(pos) = list.iter().position(|x| x == id) {
            list.remove(pos);
            false
        } else {
            list.push(id.clone());
            true
        }
    }

    fn plan_inbox(&mut self, cx: &mut Context<Self>) {
        match self.controller.plan_inbox_classification() {
            Ok(props) => {
                let count = props.len();
                self.proposals = props;
                self.set_notice(format!("已生成 {count} 条分类提议"));
            }
            Err(err) => self.set_error(err),
        }
        cx.notify();
    }

    fn apply_proposal(&mut self, proposal: Proposal, cx: &mut Context<Self>) {
        let explicit = proposal.risk == RiskLevel::ExplicitReviewRequired;
        let title = proposal.title.clone();
        match self.controller.apply_proposal(proposal.clone(), explicit) {
            Ok(receipt) => {
                self.proposals.retain(|p| p.id != proposal.id);
                self.last_applied_op = Some((receipt.op_id.clone(), title.clone()));
                self.set_notice(format!("已应用「{title}」"));
                self.refresh_snapshot(cx);
            }
            Err(err) => {
                self.set_error(err);
                cx.notify();
            }
        }
    }

    fn undo_op(&mut self, op_id: OpId, cx: &mut Context<Self>) {
        match self.controller.undo_operation(op_id.clone()) {
            Ok(()) => {
                if self
                    .last_applied_op
                    .as_ref()
                    .is_some_and(|(id, _)| id == &op_id)
                {
                    self.last_applied_op = None;
                }
                self.set_notice("已撤销");
                self.refresh_snapshot(cx);
            }
            Err(err) => {
                self.set_error(err);
                cx.notify();
            }
        }
    }

    fn submit_ai_question(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let q = self.ai_input.read(cx).value().trim().to_string();
        if q.is_empty() {
            return;
        }
        let scope_ids = if self.tray_ids.is_empty() {
            Vec::new()
        } else {
            self.tray_ids.clone()
        };
        match self.controller.ask_ai_grounded(q.clone(), scope_ids) {
            Ok(answer) => {
                self.qa_history.insert(
                    0,
                    QaEntry {
                        question: q,
                        answer,
                    },
                );
                self.ai_input
                    .update(cx, |s, cx| s.set_value("", window, cx));
                self.banner_error = None;
            }
            Err(err) => self.set_error(err),
        }
        cx.notify();
    }

    fn current_export_ids(&self) -> Vec<PaperId> {
        if let Some(pid) = &self.selected_paper_id {
            vec![pid.clone()]
        } else if !self.tray_ids.is_empty() {
            self.tray_ids.clone()
        } else {
            self.all_papers.iter().take(2).map(|p| p.id.clone()).collect()
        }
    }

    fn preview_export(&mut self, cx: &mut Context<Self>) {
        let ids = self.current_export_ids();
        match self.controller.preview_export(
            ids,
            self.export_format,
            self.export_ownership,
            self.export_obsidian_links,
        ) {
            Ok(prev) => {
                self.export_preview = prev.content;
                self.set_notice(format!(
                    "预览已生成（{} 篇，{} 字节，SHA-256: {}）",
                    prev.receipt.paper_count,
                    prev.receipt.byte_len,
                    &prev.receipt.sha256_hex[..12.min(prev.receipt.sha256_hex.len())]
                ));
            }
            Err(err) => self.set_error(err),
        }
        cx.notify();
    }

    fn export_with_dialog(
        &mut self,
        paper_ids: Vec<PaperId>,
        format: ExportFormat,
        ownership: ExportOwnership,
        cx: &mut Context<Self>,
    ) {
        let (ext, default_name) = match format {
            ExportFormat::Markdown => ("md", "rla-notes.md"),
            ExportFormat::PrintHtml => ("html", "rla-print.html"),
            ExportFormat::Bibtex => ("bib", "rla-library.bib"),
            ExportFormat::CslJson => ("json", "rla-library.csl.json"),
        };
        let dest = rfd::FileDialog::new()
            .set_title("排他导出笔记（不覆盖已有文件）")
            .set_file_name(default_name)
            .add_filter(ext.to_uppercase(), &[ext])
            .save_file();
        let Some(path) = dest else {
            return;
        };
        match self.controller.export_notes_to_file(
            paper_ids,
            format,
            ownership,
            self.export_obsidian_links,
            path.clone(),
        ) {
            Ok(receipt) => {
                self.set_notice(format!(
                    "已排他导出至 {}（{} 字节，SHA-256 {}）",
                    path.display(),
                    receipt.byte_len,
                    &receipt.sha256_hex[..12.min(receipt.sha256_hex.len())]
                ));
            }
            Err(err) => self.set_error(err),
        }
        cx.notify();
    }

    fn switch_workspace_dialog(&mut self, cx: &mut Context<Self>) {
        let picked = rfd::FileDialog::new()
            .set_title("选择或新建 RLA 独立工作区目录")
            .pick_folder();
        let Some(dir) = picked else {
            return;
        };
        match GpuiController::open_or_init_dir(dir.clone()) {
            Ok(next) => {
                self.controller = next;
                self.selected_paper_id = None;
                self.proposals.clear();
                self.qa_history.clear();
                self.last_applied_op = None;
                self.export_preview.clear();
                self.refresh_snapshot(cx);
                self.set_notice(format!("已切换至工作区: {}", dir.display()));
            }
            Err(err) => self.set_error(err),
        }
        cx.notify();
    }

    fn category_name(&self, id: &str) -> String {
        self.categories
            .iter()
            .find(|c| c.id.0 == id)
            .map(|c| c.name.clone())
            .unwrap_or_else(|| id.to_string())
    }

    fn inbox_count(&self) -> usize {
        self.all_papers.iter().filter(|p| p.categories.is_empty()).count()
    }

    fn render_title_bar(&self, pal: &Palette, cx: &mut Context<Self>) -> impl IntoElement {
        let is_dark = cx.theme().is_dark();

        TitleBar::new()
            .bg(pal.rail)
            .border_b_1()
            .border_color(pal.border)
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_between()
                    .w_full()
                    .pr_3()
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap_2()
                            .child(
                                div()
                                    .text_sm()
                                    .font_weight(FontWeight::BOLD)
                                    .text_color(pal.fg)
                                    .child("RLA."),
                            ),
                    )
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap_2()
                            .when_some(self.last_applied_op.clone(), |d, (op_id, label)| {
                                d.child(
                                    Button::new("title-undo-toast")
                                        .xsmall()
                                        .warning()
                                        .icon(IconName::Undo2)
                                        .label(format!("撤销: {label}"))
                                        .on_click(cx.listener(move |this, _, _, cx| {
                                            this.undo_op(op_id.clone(), cx);
                                        })),
                                )
                            })
                            .child(
                                Button::new("toggle-desk")
                                    .xsmall()
                                    .with_variant(if self.drawer == Some(DrawerTab::Desk) {
                                        gpui_kit::component::button::ButtonVariant::Primary
                                    } else {
                                        gpui_kit::component::button::ButtonVariant::Ghost
                                    })
                                    .icon(IconName::BookOpen)
                                    .label(format!("书桌 {}", self.desk_ids.len()))
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.drawer = if this.drawer == Some(DrawerTab::Desk) {
                                            None
                                        } else {
                                            Some(DrawerTab::Desk)
                                        };
                                        cx.notify();
                                    })),
                            )
                            .child(
                                Button::new("toggle-tray")
                                    .xsmall()
                                    .with_variant(if self.drawer == Some(DrawerTab::Tray) {
                                        gpui_kit::component::button::ButtonVariant::Primary
                                    } else {
                                        gpui_kit::component::button::ButtonVariant::Ghost
                                    })
                                    .icon(IconName::Inbox)
                                    .label(format!("托盘 {}", self.tray_ids.len()))
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.drawer = if this.drawer == Some(DrawerTab::Tray) {
                                            None
                                        } else {
                                            Some(DrawerTab::Tray)
                                        };
                                        cx.notify();
                                    })),
                            )
                            .child(
                                Button::new("toggle-theme")
                                    .xsmall()
                                    .ghost()
                                    .icon(if is_dark { IconName::Sun } else { IconName::Moon })
                                    .label(if is_dark { "暖纸" } else { "暗夜" })
                                    .on_click(cx.listener(|_, _, window, cx| {
                                        let next = if cx.theme().is_dark() {
                                            ThemeMode::Light
                                        } else {
                                            ThemeMode::Dark
                                        };
                                        Theme::change(next, Some(window), cx);
                                        cx.notify();
                                    })),
                            ),
                    ),
            )
    }

    fn render_rail(&self, pal: &Palette, cx: &mut Context<Self>) -> impl IntoElement {
        let nav_item = |id: &'static str,
                        icon: IconName,
                        tip: &'static str,
                        target: NavSection,
                        badge: Option<usize>| {
            let active = self.section == target && self.selected_paper_id.is_none();
            div()
                .flex()
                .flex_col()
                .items_center()
                .gap(px(2.0))
                .child(
                    Button::new(id)
                        .small()
                        .with_variant(if active {
                            gpui_kit::component::button::ButtonVariant::Primary
                        } else {
                            gpui_kit::component::button::ButtonVariant::Ghost
                        })
                        .icon(icon)
                        .tooltip(tip)
                        .on_click(cx.listener(move |this, _, _, cx| {
                            this.section = target;
                            this.selected_paper_id = None;
                            cx.notify();
                        })),
                )
                .when_some(badge.filter(|&n| n > 0), |d, n| {
                    d.child(
                        div()
                            .text_xs()
                            .font_weight(FontWeight::SEMIBOLD)
                            .text_color(pal.accent)
                            .child(format!("{n}")),
                    )
                })
        };

        div()
            .w(px(58.0))
            .h_full()
            .bg(pal.rail)
            .border_r_1()
            .border_color(pal.border)
            .py_3()
            .flex()
            .flex_col()
            .items_center()
            .justify_between()
            .child(
                div()
                    .flex()
                    .flex_col()
                    .items_center()
                    .gap_3()
                    .child(nav_item(
                        "nav-field",
                        IconName::LayoutDashboard,
                        "文献库",
                        NavSection::Field,
                        None,
                    ))
                    .child(nav_item(
                        "nav-ai",
                        IconName::Bot,
                        "AI 整理与问答",
                        NavSection::GlobalAi,
                        Some(self.inbox_count()),
                    ))
                    .child(nav_item(
                        "nav-list",
                        IconName::BookOpen,
                        "文献清单",
                        NavSection::List,
                        None,
                    ))
                    .child(nav_item(
                        "nav-export",
                        IconName::FolderOpen,
                        "导出与设置",
                        NavSection::Export,
                        None,
                    )),
            )
            .child(
                div().flex().flex_col().items_center().gap_2().child(nav_item(
                    "nav-history",
                    IconName::Undo2,
                    "操作历史",
                    NavSection::History,
                    Some(self.op_logs.len()),
                )),
            )
    }

    fn render_paper_card(
        &self,
        paper: &Paper,
        pal: &Palette,
        compact: bool,
        cx: &mut Context<Self>,
    ) -> AnyElement {
        let pid_open = paper.id.clone();
        let pid_star = paper.id.clone();
        let pid_desk = paper.id.clone();
        let pid_tray = paper.id.clone();
        let on_desk = self.desk_ids.contains(&paper.id);
        let on_tray = self.tray_ids.contains(&paper.id);

        let cats: Vec<String> = if paper.categories.is_empty() {
            vec!["收件箱".to_string()]
        } else {
            paper
                .categories
                .iter()
                .map(|c| self.category_name(&c.0))
                .collect()
        };

        div()
            .id(SharedString::from(format!("paper-card-{}", paper.id.0)))
            .p_3()
            .rounded(px(10.0))
            .bg(pal.card)
            .border_1()
            .border_color(pal.border)
            .flex()
            .flex_col()
            .gap_2()
            .cursor_pointer()
            .on_click(cx.listener(move |this, _, window, cx| {
                this.open_paper(pid_open.clone(), Some(1), None, window, cx);
            }))
            .child(
                div()
                    .flex()
                    .items_start()
                    .justify_between()
                    .gap_2()
                    .child(
                        div()
                            .flex_1()
                            .flex()
                            .flex_col()
                            .gap_1()
                            .child(
                                div()
                                    .text_sm()
                                    .font_weight(FontWeight::SEMIBOLD)
                                    .text_color(pal.fg)
                                    .child(paper.title.clone()),
                            )
                            .when(!compact && !paper.title_zh.is_empty(), |d| {
                                d.child(
                                    div()
                                        .text_xs()
                                        .text_color(pal.muted)
                                        .child(paper.title_zh.clone()),
                                )
                            }),
                    )
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap_1()
                            .child(
                                Button::new(SharedString::from(format!("star-{}", paper.id.0)))
                                    .xsmall()
                                    .ghost()
                                    .icon(if paper.starred {
                                        IconName::StarFill
                                    } else {
                                        IconName::Star
                                    })
                                    .tooltip("收藏")
                                    .on_click(cx.listener(move |this, _, _, cx| {
                                        cx.stop_propagation();
                                        this.toggle_star(pid_star.clone(), cx);
                                    })),
                            )
                            .child(
                                Button::new(SharedString::from(format!("desk-{}", paper.id.0)))
                                    .xsmall()
                                    .with_variant(if on_desk {
                                        gpui_kit::component::button::ButtonVariant::Primary
                                    } else {
                                        gpui_kit::component::button::ButtonVariant::Ghost
                                    })
                                    .label("书桌")
                                    .on_click(cx.listener(move |this, _, _, cx| {
                                        cx.stop_propagation();
                                        Self::toggle_in_list(&mut this.desk_ids, &pid_desk);
                                        cx.notify();
                                    })),
                            )
                            .child(
                                Button::new(SharedString::from(format!("tray-{}", paper.id.0)))
                                    .xsmall()
                                    .with_variant(if on_tray {
                                        gpui_kit::component::button::ButtonVariant::Primary
                                    } else {
                                        gpui_kit::component::button::ButtonVariant::Ghost
                                    })
                                    .label("托盘")
                                    .on_click(cx.listener(move |this, _, _, cx| {
                                        cx.stop_propagation();
                                        Self::toggle_in_list(&mut this.tray_ids, &pid_tray);
                                        cx.notify();
                                    })),
                            ),
                    ),
            )
            .child(
                div()
                    .flex()
                    .flex_wrap()
                    .items_center()
                    .gap_2()
                    .child(pill_badge(
                        &format!("{} · {}", paper.venue, paper.year),
                        pal.card_alt,
                        pal.muted,
                        pal.border,
                    ))
                    .child(pill_badge(
                        reading_label(paper.reading),
                        pal.card_alt,
                        pal.fg,
                        pal.border,
                    ))
                    .when(paper.pdf_path.is_some(), |d| {
                        d.child(pill_badge("PDF", pal.card_alt, pal.sage, pal.border))
                    })
                    .children(
                        cats.into_iter()
                            .map(|c| pill_badge(&c, pal.card_alt, pal.accent, pal.border)),
                    ),
            )
            .into_any_element()
    }

    fn render_field_view(&self, pal: &Palette, cx: &mut Context<Self>) -> impl IntoElement {
        let mut counts: std::collections::HashMap<String, usize> = std::collections::HashMap::new();
        for p in &self.all_papers {
            for c in &p.categories {
                *counts.entry(c.0.clone()).or_insert(0) += 1;
            }
        }
        let filters = [
            ("全部", ""),
            ("收件箱", "$in:inbox"),
            ("已收藏", "$starred"),
            ("未读", "$unread"),
            ("已读", "$read"),
            ("精读", "$deep"),
        ];

        div()
            .flex_1()
            .h_full()
            .child(
                div()
                    .p_5()
                    .flex()
                    .flex_col()
                    .gap_5()
                    .child(
                        div()
                            .flex()
                            .flex_col()
                            .gap_3()
                            .child(
                                div()
                                    .flex()
                                    .items_center()
                                    .justify_between()
                                    .child(
                                        div()
                                            .text_lg()
                                            .font_weight(FontWeight::BOLD)
                                            .text_color(pal.fg)
                                            .child("文献库"),
                                    )
                                    .when(self.inbox_count() > 0, |d| {
                                        d.child(
                                            Button::new("field-go-ai")
                                                .small()
                                                .primary()
                                                .icon(IconName::Bot)
                                                .label(format!("整理待分类 ({})", self.inbox_count()))
                                                .on_click(cx.listener(|this, _, _, cx| {
                                                    this.section = NavSection::GlobalAi;
                                                    this.plan_inbox(cx);
                                                })),
                                        )
                                    }),
                            )
                            .child(Input::new(&self.search_input).cleanable(true))
                            .child(
                                div()
                                    .flex()
                                    .flex_wrap()
                                    .gap_2()
                                    .children(filters.into_iter().map(|(label, q)| {
                                        let active = self.search_query.trim() == q;
                                        Button::new(SharedString::from(format!("flt-{label}")))
                                            .xsmall()
                                            .with_variant(if active {
                                                gpui_kit::component::button::ButtonVariant::Primary
                                            } else {
                                                ButtonVariant::Secondary
                                            })
                                            .label(label)
                                            .on_click(cx.listener(move |this, _, window, cx| {
                                                this.set_quick_filter(q, window, cx);
                                            }))
                                    })),
                            ),
                    )
                    .child(
                        div()
                            .flex()
                            .flex_col()
                            .gap_2()
                            .child(
                                div()
                                    .text_xs()
                                    .font_weight(FontWeight::SEMIBOLD)
                                    .text_color(pal.muted)
                                    .child("专题"),
                            )
                            .child(
                                div()
                                    .flex()
                                    .flex_wrap()
                                    .gap_3()
                                    .children(self.categories.iter().map(|cat| {
                                        let cnt = counts.get(&cat.id.0).copied().unwrap_or(0);
                                        let filter_cmd = format!("$cat:{}", cat.id.0);
                                        div()
                                            .id(SharedString::from(format!("cat-{}", cat.id.0)))
                                            .w(px(260.0))
                                            .p_3()
                                            .rounded(px(10.0))
                                            .bg(pal.card)
                                            .border_1()
                                            .border_color(pal.border)
                                            .flex()
                                            .flex_col()
                                            .gap_1()
                                            .cursor_pointer()
                                            .on_click(cx.listener(move |this, _, window, cx| {
                                                this.set_quick_filter(&filter_cmd, window, cx);
                                            }))
                                            .child(
                                                div()
                                                    .flex()
                                                    .items_center()
                                                    .justify_between()
                                                    .child(
                                                        div()
                                                            .text_sm()
                                                            .font_weight(FontWeight::SEMIBOLD)
                                                            .text_color(pal.fg)
                                                            .child(cat.name.clone()),
                                                    )
                                                    .child(pill_badge(
                                                        &format!("{cnt} 篇"),
                                                        pal.card_alt,
                                                        pal.accent,
                                                        pal.border,
                                                    )),
                                            )
                                            .child(
                                                div()
                                                    .text_xs()
                                                    .text_color(pal.muted)
                                                    .child(cat.inclusion_rule.clone()),
                                            )
                                    })),
                            ),
                    )
                    .child(
                        div()
                            .flex()
                            .flex_col()
                            .gap_2()
                            .child(
                                div()
                                    .text_xs()
                                    .font_weight(FontWeight::SEMIBOLD)
                                    .text_color(pal.muted)
                                    .child(format!("文献 ({})", self.filtered_papers.len())),
                            )
                            .children(
                                self.filtered_papers
                                    .iter()
                                    .map(|p| self.render_paper_card(p, pal, false, cx)),
                            ),
                    ),
            )
            .overflow_y_scrollbar()
    }

    fn render_list_view(&self, pal: &Palette, cx: &mut Context<Self>) -> impl IntoElement {
        div()
            .flex_1()
            .h_full()
            .child(
                div()
                    .p_5()
                    .flex()
                    .flex_col()
                    .gap_3()
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .justify_between()
                            .child(
                                div()
                                    .text_lg()
                                    .font_weight(FontWeight::BOLD)
                                    .text_color(pal.fg)
                                    .child(format!("文献清单（{} 篇）", self.filtered_papers.len())),
                            )
                            .child(div().w(px(320.0)).child(Input::new(&self.search_input).cleanable(true))),
                    )
                    .children(
                        self.filtered_papers
                            .iter()
                            .map(|p| self.render_paper_card(p, pal, true, cx)),
                    ),
            )
            .overflow_y_scrollbar()
    }

    fn render_reading_split_view(
        &self,
        paper_id: &PaperId,
        pal: &Palette,
        cx: &mut Context<Self>,
    ) -> AnyElement {
        let Some(paper) = self.all_papers.iter().find(|p| &p.id == paper_id) else {
            return div().p_6().child("未找到选中论文").into_any_element();
        };

        let on_desk = self.desk_ids.contains(paper_id);
        let on_tray = self.tray_ids.contains(paper_id);
        let pid_star = paper.id.clone();
        let pid_desk = paper.id.clone();
        let pid_tray = paper.id.clone();
        let pid_exp_md = paper.id.clone();
        let pid_exp_html = paper.id.clone();
        let header_title = self
            .current_annotations
            .metadata
            .as_ref()
            .map(|m| m.title.as_str())
            .filter(|t| !t.trim().is_empty())
            .unwrap_or(&paper.title)
            .to_string();

        div()
            .flex_1()
            .h_full()
            .flex()
            .flex_col()
            .child(
                div()
                    .px_4()
                    .py_2()
                    .bg(pal.card)
                    .border_b_1()
                    .border_color(pal.border)
                    .flex()
                    .flex_wrap()
                    .items_center()
                    .justify_between()
                    .gap_2()
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap_2()
                            .min_w(px(0.0))
                            .child(
                                Button::new("reading-back")
                                    .small()
                                    .ghost()
                                    .icon(IconName::ArrowLeft)
                                    .label("返回")
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.selected_paper_id = None;
                                        cx.notify();
                                    })),
                            )
                            .child(
                                div()
                                    .max_w(px(460.0))
                                    .truncate()
                                    .text_sm()
                                    .font_weight(FontWeight::SEMIBOLD)
                                    .text_color(pal.fg)
                                    .child(header_title),
                            ),
                    )
                    .child(
                        div()
                            .flex()
                            .flex_wrap()
                            .items_center()
                            .gap_1()
                            .child(
                                Button::new("mode-original")
                                    .xsmall()
                                    .with_variant(if self.reading_mode == ReadingMode::OriginalPdf {
                                        ButtonVariant::Primary
                                    } else {
                                        ButtonVariant::Secondary
                                    })
                                    .label("阅读 + 笔记")
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.reading_mode = ReadingMode::OriginalPdf;
                                        cx.notify();
                                    })),
                            )
                            .child(
                                Button::new("mode-bilingual")
                                    .xsmall()
                                    .with_variant(if self.reading_mode == ReadingMode::Bilingual {
                                        ButtonVariant::Primary
                                    } else {
                                        ButtonVariant::Secondary
                                    })
                                    .label("双语对照")
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.reading_mode = ReadingMode::Bilingual;
                                        cx.notify();
                                    })),
                            )
                            .when(self.reading_mode == ReadingMode::Bilingual, |d| {
                                d.child(
                                    Button::new("mode-sync-scroll")
                                        .xsmall()
                                        .with_variant(if self.sync_bilingual_scroll {
                                            ButtonVariant::Primary
                                        } else {
                                            ButtonVariant::Ghost
                                        })
                                        .label("同步翻页")
                                        .on_click(cx.listener(|this, _, _, cx| {
                                            this.sync_bilingual_scroll =
                                                !this.sync_bilingual_scroll;
                                            cx.notify();
                                        })),
                                )
                            })
                            .children([
                                (ReadingStatus::Unread, "未读"),
                                (ReadingStatus::Read, "已读"),
                                (ReadingStatus::DeepRead, "精读"),
                            ]
                            .into_iter()
                            .map(|(st, label)| {
                                Button::new(SharedString::from(format!("st-{label}")))
                                    .xsmall()
                                    .with_variant(if paper.reading == st {
                                        ButtonVariant::Primary
                                    } else {
                                        ButtonVariant::Secondary
                                    })
                                    .label(label)
                                    .on_click(cx.listener(move |this, _, _, cx| {
                                        this.update_reading_status(st, cx);
                                    }))
                            }))
                            .child(
                                Button::new("read-star")
                                    .xsmall()
                                    .ghost()
                                    .icon(if paper.starred {
                                        IconName::StarFill
                                    } else {
                                        IconName::Star
                                    })
                                    .on_click(cx.listener(move |this, _, _, cx| {
                                        this.toggle_star(pid_star.clone(), cx);
                                    })),
                            )
                            .child(
                                Button::new("read-desk")
                                    .xsmall()
                                    .with_variant(if on_desk {
                                        ButtonVariant::Primary
                                    } else {
                                        ButtonVariant::Ghost
                                    })
                                    .label("书桌")
                                    .on_click(cx.listener(move |this, _, _, cx| {
                                        Self::toggle_in_list(&mut this.desk_ids, &pid_desk);
                                        cx.notify();
                                    })),
                            )
                            .child(
                                Button::new("read-tray")
                                    .xsmall()
                                    .with_variant(if on_tray {
                                        ButtonVariant::Primary
                                    } else {
                                        ButtonVariant::Ghost
                                    })
                                    .label("托盘")
                                    .on_click(cx.listener(move |this, _, _, cx| {
                                        Self::toggle_in_list(&mut this.tray_ids, &pid_tray);
                                        cx.notify();
                                    })),
                            )
                            .child(
                                Button::new("read-exp-md")
                                    .xsmall()
                                    .outline()
                                    .icon(IconName::ExternalLink)
                                    .label("导出 .md")
                                    .on_click(cx.listener(move |this, _, _, cx| {
                                        this.export_with_dialog(
                                            vec![pid_exp_md.clone()],
                                            ExportFormat::Markdown,
                                            ExportOwnership::Merged,
                                            cx,
                                        );
                                    })),
                            )
                            .child(
                                Button::new("read-exp-html")
                                    .xsmall()
                                    .outline()
                                    .label("打印 HTML")
                                    .on_click(cx.listener(move |this, _, _, cx| {
                                        this.export_with_dialog(
                                            vec![pid_exp_html.clone()],
                                            ExportFormat::PrintHtml,
                                            ExportOwnership::Merged,
                                            cx,
                                        );
                                    })),
                            ),
                    ),
            )
            .child(if self.reading_mode == ReadingMode::Bilingual {
                div()
                    .flex_1()
                    .min_h(px(0.0))
                    .flex()
                    .gap_3()
                    .p_3()
                    .child(
                        div()
                            .flex_1()
                            .min_w(px(0.0))
                            .h_full()
                            .child(self.pdf_view.clone()),
                    )
                    .child(
                        div()
                            .flex_1()
                            .min_w(px(0.0))
                            .h_full()
                            .child(self.translated_pdf_view.clone()),
                    )
            } else {
                div()
                    .flex_1()
                    .min_h(px(0.0))
                    .flex()
                    .gap_3()
                    .p_3()
                    .child(
                        div()
                            .flex_1()
                            .min_w(px(0.0))
                            .h_full()
                            .child(self.pdf_view.clone()),
                    )
                    .child(self.render_notes_right_pane(paper, pal, cx))
            })
            .into_any_element()
    }

    fn render_notes_right_pane(
        &self,
        paper: &Paper,
        pal: &Palette,
        cx: &mut Context<Self>,
    ) -> AnyElement {
        div()
            .w(px(380.0))
            .h_full()
            .child(
                div()
                    .flex()
                    .flex_col()
                    .gap_3()
                    .pr_1()
                    .child(self.render_metadata_card(paper, pal, cx))
                    .child(self.render_highlights_card(pal, cx))
                    .child(
                        div()
                            .p_3()
                            .rounded(px(10.0))
                            .bg(pal.card)
                            .border_1()
                            .border_color(pal.border)
                            .flex()
                            .flex_col()
                            .gap_2()
                            .child(
                                div()
                                    .flex()
                                    .items_center()
                                    .justify_between()
                                    .child(
                                        div()
                                            .text_xs()
                                            .font_weight(FontWeight::SEMIBOLD)
                                            .text_color(pal.fg)
                                            .child("笔记"),
                                    )
                                    .child(
                                        Button::new("save-note-btn")
                                            .xsmall()
                                            .primary()
                                            .icon(IconName::Check)
                                            .label("保存")
                                            .on_click(cx.listener(|this, _, _, cx| {
                                                this.save_handwritten_note(cx);
                                            })),
                                    ),
                            )
                            .child(Textarea::new(&self.note_textarea).h(px(210.0))),
                    ),
            )
            .overflow_y_scrollbar()
            .into_any_element()
    }

    fn render_metadata_card(
        &self,
        paper: &Paper,
        pal: &Palette,
        cx: &mut Context<Self>,
    ) -> AnyElement {
        let extracted = self.current_annotations.metadata.as_ref();
        let title = extracted
            .map(|m| m.title.as_str())
            .filter(|s| !s.trim().is_empty())
            .unwrap_or(&paper.title)
            .to_string();
        let title_zh = extracted
            .map(|m| m.title_zh.as_str())
            .filter(|s| !s.trim().is_empty())
            .unwrap_or(&paper.title_zh)
            .to_string();
        let authors = extracted
            .map(|m| m.authors.as_str())
            .filter(|s| !s.trim().is_empty())
            .unwrap_or(&paper.authors)
            .to_string();
        let venue = extracted
            .map(|m| m.venue.as_str())
            .filter(|s| !s.trim().is_empty())
            .unwrap_or(&paper.venue)
            .to_string();
        let year = extracted.and_then(|m| m.year).unwrap_or(paper.year);
        let doi = extracted
            .map(|m| m.doi.as_str())
            .filter(|s| !s.trim().is_empty())
            .unwrap_or(&paper.doi)
            .to_string();
        let abstract_text = extracted
            .map(|m| m.abstract_text.as_str())
            .unwrap_or("")
            .trim()
            .to_string();
        let keywords: Vec<String> = extracted
            .map(|m| m.keywords.clone())
            .unwrap_or_default();
        let source_label = extracted
            .map(|m| m.source.as_str())
            .filter(|s| !s.is_empty())
            .unwrap_or("本地");

        let abs_preview = if abstract_text.is_empty() {
            String::new()
        } else if self.abstract_expanded || abstract_text.chars().count() <= 130 {
            abstract_text.clone()
        } else {
            let cut: String = abstract_text.chars().take(130).collect();
            format!("{cut}…")
        };
        let can_toggle_abs = abstract_text.chars().count() > 130;

        div()
            .p_3()
            .rounded(px(10.0))
            .bg(pal.card)
            .border_1()
            .border_color(pal.border)
            .flex()
            .flex_col()
            .gap_2()
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_between()
                    .gap_2()
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap_2()
                            .child(
                                div()
                                    .text_xs()
                                    .font_weight(FontWeight::SEMIBOLD)
                                    .text_color(pal.fg)
                                    .child("文献信息"),
                            )
                            .child(pill_badge(
                                source_label,
                                pal.card_alt,
                                pal.sage,
                                pal.border,
                            )),
                    )
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap_1()
                            .child(
                                Button::new("meta-detect-btn")
                                    .xsmall()
                                    .outline()
                                    .label("识别")
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.detect_metadata_from_pdf(cx);
                                    })),
                            )
                            .child(
                                Button::new("meta-import-btn")
                                    .xsmall()
                                    .outline()
                                    .label("导入")
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.import_jasminum_dialog(cx);
                                    })),
                            ),
                    ),
            )
            .child(
                div()
                    .text_sm()
                    .font_weight(FontWeight::SEMIBOLD)
                    .text_color(pal.fg)
                    .child(title.clone()),
            )
            .when(!title_zh.is_empty() && title_zh != title, |d| {
                d.child(div().text_xs().text_color(pal.muted).child(title_zh))
            })
            .when(!authors.is_empty(), |d| {
                d.child(div().text_xs().text_color(pal.muted).child(authors))
            })
            .when(!venue.is_empty() || year > 0, |d| {
                let line = if venue.is_empty() {
                    format!("{year}")
                } else {
                    format!("{venue} · {year}")
                };
                d.child(div().text_xs().text_color(pal.muted).child(line))
            })
            .when(!doi.is_empty(), |d| {
                d.child(
                    div()
                        .text_xs()
                        .text_color(pal.accent)
                        .child(format!("DOI: {doi}")),
                )
            })
            .when(!keywords.is_empty(), |d| {
                d.child(
                    div()
                        .flex()
                        .flex_wrap()
                        .gap_1()
                        .children(keywords.into_iter().map(|kw| {
                            pill_badge(&kw, pal.card_alt, pal.muted, pal.border)
                        })),
                )
            })
            .when(!abs_preview.is_empty(), |d| {
                d.child(
                    div()
                        .p_2()
                        .rounded(px(6.0))
                        .bg(pal.card_alt)
                        .flex()
                        .flex_col()
                        .gap_1()
                        .child(div().text_xs().text_color(pal.fg).child(abs_preview))
                        .when(can_toggle_abs, |inner| {
                            inner.child(
                                div()
                                    .flex()
                                    .justify_end()
                                    .child(
                                        Button::new("meta-abs-toggle")
                                            .xsmall()
                                            .ghost()
                                            .label(if self.abstract_expanded {
                                                "收起"
                                            } else {
                                                "展开摘要"
                                            })
                                            .on_click(cx.listener(|this, _, _, cx| {
                                                this.abstract_expanded = !this.abstract_expanded;
                                                cx.notify();
                                            })),
                                    ),
                            )
                        }),
                )
            })
            .into_any_element()
    }

    fn render_highlights_card(
        &self,
        pal: &Palette,
        cx: &mut Context<Self>,
    ) -> AnyElement {
        let items = self.current_annotations.highlights.clone();
        div()
            .p_3()
            .rounded(px(10.0))
            .bg(pal.card)
            .border_1()
            .border_color(pal.border)
            .flex()
            .flex_col()
            .gap_2()
            .child(
                div()
                    .text_xs()
                    .font_weight(FontWeight::SEMIBOLD)
                    .text_color(pal.fg)
                    .child(format!("高亮 ({})", items.len())),
            )
            .when(items.is_empty(), |d| {
                d.child(
                    div()
                        .text_xs()
                        .text_color(pal.muted)
                        .child("暂无高亮"),
                )
            })
            .children(items.into_iter().map(|hl| {
                let id_del = hl.id.clone();
                let id_sel = hl.id.clone();
                let dot_color = highlight_dot_hsla(hl.color);
                let page_1 = hl.page_idx + 1;
                div()
                    .id(SharedString::from(format!("hl-item-{}", hl.id)))
                    .p_2()
                    .rounded(px(8.0))
                    .bg(pal.card_alt)
                    .border_1()
                    .border_color(pal.border)
                    .cursor_pointer()
                    .on_click(cx.listener(move |this, _, window, cx| {
                        this.pdf_view.update(cx, |v, cx| {
                            v.select_highlight(id_sel.clone(), window, cx);
                        });
                    }))
                    .flex()
                    .items_start()
                    .justify_between()
                    .gap_2()
                    .child(
                        div()
                            .flex_1()
                            .flex()
                            .flex_col()
                            .gap_1()
                            .child(
                                div()
                                    .flex()
                                    .items_center()
                                    .gap_2()
                                    .child(div().w(px(8.0)).h(px(8.0)).rounded_full().bg(dot_color))
                                    .child(
                                        div()
                                            .text_xs()
                                            .text_color(pal.muted)
                                            .child(format!("P{page_1}")),
                                    ),
                            )
                            .child(div().text_xs().text_color(pal.fg).child(hl.quote.clone()))
                            .when(!hl.note.trim().is_empty(), |d| {
                                d.child(
                                    div()
                                        .pl_2()
                                        .border_l_2()
                                        .border_color(dot_color)
                                        .text_xs()
                                        .text_color(pal.muted)
                                        .child(hl.note.clone()),
                                )
                            }),
                    )
                    .child(
                        Button::new(SharedString::from(format!("hl-del-{}", hl.id)))
                            .xsmall()
                            .ghost()
                            .icon(IconName::Close)
                            .on_click(cx.listener(move |this, _, _, cx| {
                                cx.stop_propagation();
                                this.delete_highlight(id_del.clone(), cx);
                            })),
                    )
            }))
            .into_any_element()
    }

    fn render_global_ai_view(&self, pal: &Palette, cx: &mut Context<Self>) -> impl IntoElement {
        div()
            .flex_1()
            .h_full()
            .child(
                div()
                    .p_5()
                    .flex()
                    .flex_col()
                    .gap_4()
                    .child(
                        div()
                            .p_4()
                            .rounded(px(10.0))
                            .bg(pal.card)
                            .border_1()
                            .border_color(pal.border)
                            .flex()
                            .flex_col()
                            .gap_3()
                            .child(
                                div()
                                    .flex()
                                    .items_center()
                                    .justify_between()
                                    .child(
                                        div()
                                            .flex()
                                            .flex_col()
                                            .gap_1()
                                            .child(
                                                div()
                                                    .text_base()
                                                    .font_weight(FontWeight::BOLD)
                                                    .text_color(pal.fg)
                                                    .child("AI 文献整理"),
                                            )
                                            .child(
                                                div()
                                                    .text_xs()
                                                    .text_color(pal.muted)
                                                    .child(format!(
                                                        "收件箱共 {} 篇待归类文献",
                                                        self.inbox_count()
                                                    )),
                                            ),
                                    )
                                    .child(
                                        Button::new("ai-plan-btn")
                                            .small()
                                            .primary()
                                            .icon(IconName::Bot)
                                            .label("生成分类建议")
                                            .on_click(cx.listener(|this, _, _, cx| {
                                                this.plan_inbox(cx);
                                            })),
                                    ),
                            )
                            .children(self.proposals.iter().map(|prop| {
                                let prop_apply = prop.clone();
                                div()
                                    .p_3()
                                    .rounded(px(8.0))
                                    .bg(pal.card_alt)
                                    .border_1()
                                    .border_color(pal.border)
                                    .flex()
                                    .flex_col()
                                    .gap_2()
                                    .child(
                                        div()
                                            .flex()
                                            .items_center()
                                            .justify_between()
                                            .child(
                                                div()
                                                    .text_sm()
                                                    .font_weight(FontWeight::SEMIBOLD)
                                                    .text_color(pal.fg)
                                                    .child(prop.title.clone()),
                                            )
                                            .child(
                                                Button::new(SharedString::from(format!(
                                                    "apply-{}",
                                                    prop.id
                                                )))
                                                .xsmall()
                                                .primary()
                                                .icon(IconName::Check)
                                                .label("应用")
                                                .on_click(cx.listener(move |this, _, _, cx| {
                                                    this.apply_proposal(prop_apply.clone(), cx);
                                                })),
                                            ),
                                    )
                                    .child(div().text_xs().text_color(pal.fg).child(prop.summary.clone()))
                                    .child(
                                        div()
                                            .p_2()
                                            .rounded(px(6.0))
                                            .bg(pal.card)
                                            .text_xs()
                                            .text_color(pal.muted)
                                            .child(prop.diff_preview.clone()),
                                    )
                            })),
                    )
                    .child(
                        div()
                            .p_4()
                            .rounded(px(10.0))
                            .bg(pal.card)
                            .border_1()
                            .border_color(pal.border)
                            .flex()
                            .flex_col()
                            .gap_3()
                            .child(
                                div()
                                    .text_base()
                                    .font_weight(FontWeight::BOLD)
                                    .text_color(pal.fg)
                                    .child("AI 问答"),
                            )
                            .child(
                                div()
                                    .flex()
                                    .items_center()
                                    .gap_2()
                                    .child(div().flex_1().child(Input::new(&self.ai_input).cleanable(true)))
                                    .child(
                                        Button::new("ai-ask-btn")
                                            .small()
                                            .primary()
                                            .icon(IconName::Search)
                                            .label("检索提问")
                                            .on_click(cx.listener(|this, _, window, cx| {
                                                this.submit_ai_question(window, cx);
                                            })),
                                    ),
                            )
                            .children(self.qa_history.iter().map(|entry| {
                                div()
                                    .p_3()
                                    .rounded(px(8.0))
                                    .bg(pal.card_alt)
                                    .border_1()
                                    .border_color(pal.border)
                                    .flex()
                                    .flex_col()
                                    .gap_2()
                                    .child(
                                        div()
                                            .text_xs()
                                            .font_weight(FontWeight::SEMIBOLD)
                                            .text_color(pal.accent)
                                            .child(format!("问：{}", entry.question)),
                                    )
                                    .child(
                                        div()
                                            .text_xs()
                                            .text_color(pal.fg)
                                            .child(entry.answer.answer.clone()),
                                    )
                                    .when(!entry.answer.cited_papers.is_empty(), |d| {
                                        d.child(
                                            div()
                                                .flex()
                                                .flex_wrap()
                                                .gap_1()
                                                .children(entry.answer.cited_papers.iter().map(|pid| {
                                                    let open_id = pid.clone();
                                                    Button::new(SharedString::from(format!(
                                                        "cite-{}",
                                                        pid.0
                                                    )))
                                                    .xsmall()
                                                    .outline()
                                                    .label(format!("打开 {}", pid.0))
                                                    .on_click(cx.listener(
                                                        move |this, _, window, cx| {
                                                            this.open_paper(
                                                                open_id.clone(),
                                                                Some(1),
                                                                None,
                                                                window,
                                                                cx,
                                                            );
                                                        },
                                                    ))
                                                })),
                                        )
                                    })
                            })),
                    ),
            )
            .overflow_y_scrollbar()
    }

    fn render_export_view(&self, pal: &Palette, cx: &mut Context<Self>) -> impl IntoElement {
        div()
            .flex_1()
            .h_full()
            .child(
                div()
                    .p_5()
                    .flex()
                    .flex_col()
                    .gap_4()
                    .child(
                        div()
                            .p_4()
                            .rounded(px(10.0))
                            .bg(pal.card)
                            .border_1()
                            .border_color(pal.border)
                            .flex()
                            .flex_col()
                            .gap_2()
                            .child(
                                div()
                                    .flex()
                                    .items_center()
                                    .justify_between()
                                    .child(
                                        div()
                                            .text_base()
                                            .font_weight(FontWeight::BOLD)
                                            .text_color(pal.fg)
                                            .child("工作区与存储状态"),
                                    )
                                    .child(
                                        Button::new("ws-switch-btn")
                                            .small()
                                            .outline()
                                            .icon(IconName::FolderOpen)
                                            .label("切换目录")
                                            .on_click(cx.listener(|this, _, _, cx| {
                                                this.switch_workspace_dialog(cx);
                                            })),
                                    ),
                            )
                            .child(
                                div()
                                    .text_xs()
                                    .text_color(pal.muted)
                                    .child(format!("目录：{}", self.controller.workspace_dir().display())),
                            )
                            .child(
                                div()
                                    .text_xs()
                                    .text_color(pal.fg)
                                    .child(format!(
                                        "存储：{} · 状态：{} · 文献：{} · 分类：{}",
                                        self.doctor.backend,
                                        if self.doctor.integrity_ok { "正常" } else { "异常" },
                                        self.doctor.paper_count,
                                        self.doctor.category_count
                                    )),
                            ),
                    )
                    .child(
                        div()
                            .p_4()
                            .rounded(px(10.0))
                            .bg(pal.card)
                            .border_1()
                            .border_color(pal.border)
                            .flex()
                            .flex_col()
                            .gap_3()
                            .child(
                                div()
                                    .text_base()
                                    .font_weight(FontWeight::BOLD)
                                    .text_color(pal.fg)
                                    .child("导出笔记与书目"),
                            )
                            .child(
                                div()
                                    .flex()
                                    .flex_wrap()
                                    .gap_2()
                                    .children([
                                        (ExportFormat::Markdown, "Markdown (.md)"),
                                        (ExportFormat::PrintHtml, "HTML (.html)"),
                                        (ExportFormat::Bibtex, "BibTeX (.bib)"),
                                        (ExportFormat::CslJson, "CSL JSON (.json)"),
                                    ]
                                    .into_iter()
                                    .map(|(fmt, label)| {
                                        Button::new(SharedString::from(format!("fmt-{label}")))
                                            .xsmall()
                                            .with_variant(if self.export_format == fmt {
                                                ButtonVariant::Primary
                                            } else {
                                                ButtonVariant::Secondary
                                            })
                                            .label(label)
                                            .on_click(cx.listener(move |this, _, _, cx| {
                                                this.export_format = fmt;
                                                cx.notify();
                                            }))
                                    })),
                            )
                            .child(
                                div()
                                    .flex()
                                    .flex_wrap()
                                    .gap_2()
                                    .children([
                                        (ExportOwnership::Merged, "全部内容"),
                                        (ExportOwnership::HandwrittenOnly, "仅个人笔记"),
                                        (ExportOwnership::GeneratedOnly, "仅自动整理"),
                                    ]
                                    .into_iter()
                                    .map(|(own, label)| {
                                        Button::new(SharedString::from(format!("own-{label}")))
                                            .xsmall()
                                            .with_variant(if self.export_ownership == own {
                                                gpui_kit::component::button::ButtonVariant::Primary
                                            } else {
                                                ButtonVariant::Secondary
                                            })
                                            .label(label)
                                            .on_click(cx.listener(move |this, _, _, cx| {
                                                this.export_ownership = own;
                                                cx.notify();
                                            }))
                                    })),
                            )
                            .child(
                                div()
                                    .flex()
                                    .items_center()
                                    .gap_2()
                                    .child(
                                        Button::new("exp-preview-btn")
                                            .small()
                                            .outline()
                                            .label("生成导出预览")
                                            .on_click(cx.listener(|this, _, _, cx| {
                                                this.preview_export(cx);
                                            })),
                                    )
                                    .child(
                                        Button::new("exp-save-btn")
                                            .small()
                                            .primary()
                                            .icon(IconName::ExternalLink)
                                            .label("导出文件...")
                                            .on_click(cx.listener(|this, _, _, cx| {
                                                let ids = this.current_export_ids();
                                                this.export_with_dialog(
                                                    ids,
                                                    this.export_format,
                                                    this.export_ownership,
                                                    cx,
                                                );
                                            })),
                                    ),
                            )
                            .when(!self.export_preview.is_empty(), |d| {
                                d.child(
                                    div()
                                        .p_3()
                                        .rounded(px(8.0))
                                        .bg(pal.card_alt)
                                        .border_1()
                                        .border_color(pal.border)
                                        .text_xs()
                                        .text_color(pal.fg)
                                        .child(self.export_preview.clone()),
                                )
                            }),
                    ),
            )
            .overflow_y_scrollbar()
    }

    fn render_history_view(&self, pal: &Palette, cx: &mut Context<Self>) -> impl IntoElement {
        div()
            .flex_1()
            .h_full()
            .child(
                div()
                    .p_5()
                    .flex()
                    .flex_col()
                    .gap_3()
                    .child(
                        div()
                            .text_lg()
                            .font_weight(FontWeight::BOLD)
                            .text_color(pal.fg)
                            .child("操作历史"),
                    )
                    .when(self.op_logs.is_empty(), |d| {
                        d.child(
                            div()
                                .p_4()
                                .rounded(px(8.0))
                                .bg(pal.card)
                                .border_1()
                                .border_color(pal.border)
                                .text_xs()
                                .text_color(pal.muted)
                                .child("暂无操作记录"),
                        )
                    })
                    .children(self.op_logs.iter().map(|entry| {
                        let op_id = entry.op_id.clone();
                        let is_applied = entry.status == OpStatus::Applied;
                        div()
                            .p_3()
                            .rounded(px(10.0))
                            .bg(pal.card)
                            .border_1()
                            .border_color(pal.border)
                            .flex()
                            .flex_col()
                            .gap_1()
                            .child(
                                div()
                                    .flex()
                                    .items_center()
                                    .justify_between()
                                    .child(
                                        div()
                                            .text_sm()
                                            .font_weight(FontWeight::SEMIBOLD)
                                            .text_color(pal.fg)
                                            .child(entry.title.clone()),
                                    )
                                    .child(
                                        div()
                                            .flex()
                                            .items_center()
                                            .gap_2()
                                            .child(pill_badge(
                                                if is_applied { "已应用" } else { "已撤销" },
                                                pal.card_alt,
                                                if is_applied { pal.sage } else { pal.muted },
                                                pal.border,
                                            ))
                                            .when(is_applied, |d| {
                                                d.child(
                                                    Button::new(SharedString::from(format!(
                                                        "undo-{}",
                                                        entry.op_id.0
                                                    )))
                                                    .xsmall()
                                                    .warning()
                                                    .icon(IconName::Undo2)
                                                    .label("撤销")
                                                    .on_click(cx.listener(
                                                        move |this, _, _, cx| {
                                                            this.undo_op(op_id.clone(), cx);
                                                        },
                                                    )),
                                                )
                                            }),
                                    ),
                            )
                            .child(
                                div()
                                    .text_xs()
                                    .text_color(pal.muted)
                                    .child(format!(
                                        "op_id: {} · digest: {} · {}",
                                        entry.op_id.0,
                                        &entry.plan_digest_hex[..12.min(entry.plan_digest_hex.len())],
                                        entry.created_at_utc
                                    )),
                            )
                            .child(
                                div()
                                    .text_xs()
                                    .text_color(pal.fg)
                                    .child(entry.diff_preview.clone()),
                            )
                    })),
            )
            .overflow_y_scrollbar()
    }

    fn render_right_drawer(
        &self,
        tab: DrawerTab,
        pal: &Palette,
        cx: &mut Context<Self>,
    ) -> impl IntoElement {
        let ids: HashSet<&PaperId> = match tab {
            DrawerTab::Desk => self.desk_ids.iter().collect(),
            DrawerTab::Tray => self.tray_ids.iter().collect(),
        };
        let papers: Vec<&Paper> = self.all_papers.iter().filter(|p| ids.contains(&p.id)).collect();
        let title = match tab {
            DrawerTab::Desk => "书桌",
            DrawerTab::Tray => "托盘",
        };

        div()
            .w(px(290.0))
            .h_full()
            .bg(pal.rail)
            .border_l_1()
            .border_color(pal.border)
            .flex()
            .flex_col()
            .child(
                div()
                    .px_3()
                    .py_2()
                    .border_b_1()
                    .border_color(pal.border)
                    .flex()
                    .items_center()
                    .justify_between()
                    .child(
                        div()
                            .text_xs()
                            .font_weight(FontWeight::SEMIBOLD)
                            .text_color(pal.fg)
                            .child(title),
                    )
                    .child(
                        Button::new("close-drawer")
                            .xsmall()
                            .ghost()
                            .icon(IconName::Close)
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.drawer = None;
                                cx.notify();
                            })),
                    ),
            )
            .child(
                div()
                    .flex_1()
                    .child(
                        div()
                            .p_3()
                            .flex()
                            .flex_col()
                            .gap_2()
                            .children(papers.into_iter().map(|p| {
                                let pid_open = p.id.clone();
                                let pid_rm = p.id.clone();
                                div()
                                    .p_2()
                                    .rounded(px(8.0))
                                    .bg(pal.card)
                                    .border_1()
                                    .border_color(pal.border)
                                    .flex()
                                    .flex_col()
                                    .gap_1()
                                    .child(
                                        div()
                                            .text_xs()
                                            .font_weight(FontWeight::SEMIBOLD)
                                            .text_color(pal.fg)
                                            .child(p.title.clone()),
                                    )
                                    .child(
                                        div()
                                            .flex()
                                            .items_center()
                                            .justify_between()
                                            .child(
                                                Button::new(SharedString::from(format!(
                                                    "drw-open-{}",
                                                    p.id.0
                                                )))
                                                .xsmall()
                                                .outline()
                                                .label("阅读")
                                                .on_click(cx.listener(
                                                    move |this, _, window, cx| {
                                                        this.open_paper(
                                                            pid_open.clone(),
                                                            Some(1),
                                                            None,
                                                            window,
                                                            cx,
                                                        );
                                                    },
                                                )),
                                            )
                                            .child(
                                                Button::new(SharedString::from(format!(
                                                    "drw-rm-{}",
                                                    p.id.0
                                                )))
                                                .xsmall()
                                                .ghost()
                                                .label("移出")
                                                .on_click(cx.listener(move |this, _, _, cx| {
                                                    match tab {
                                                        DrawerTab::Desk => {
                                                            this.desk_ids.retain(|x| x != &pid_rm);
                                                        }
                                                        DrawerTab::Tray => {
                                                            this.tray_ids.retain(|x| x != &pid_rm);
                                                        }
                                                    }
                                                    cx.notify();
                                                })),
                                            ),
                                    )
                            })),
                    )
                    .overflow_y_scrollbar(),
            )
            .when(tab == DrawerTab::Tray && !self.tray_ids.is_empty(), |d| {
                d.child(
                    div()
                        .p_3()
                        .border_t_1()
                        .border_color(pal.border)
                        .flex()
                        .gap_2()
                        .child(
                            Button::new("tray-go-ai")
                                .xsmall()
                                .primary()
                                .label("带入 AI 问答")
                                .on_click(cx.listener(|this, _, _, cx| {
                                    this.selected_paper_id = None;
                                    this.section = NavSection::GlobalAi;
                                    cx.notify();
                                })),
                        )
                        .child(
                            Button::new("tray-exp")
                                .xsmall()
                                .outline()
                                .label("批量导出")
                                .on_click(cx.listener(|this, _, _, cx| {
                                    this.export_with_dialog(
                                        this.tray_ids.clone(),
                                        ExportFormat::Markdown,
                                        ExportOwnership::Merged,
                                        cx,
                                    );
                                })),
                        ),
                )
            })
    }
}

impl Render for WorkbenchView {
    fn render(&mut self, _window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let pal = Palette::from_app(cx);

        let main_area: AnyElement = if let Some(pid) = &self.selected_paper_id {
            self.render_reading_split_view(pid, &pal, cx)
        } else {
            match self.section {
                NavSection::Field => self.render_field_view(&pal, cx).into_any_element(),
                NavSection::List => self.render_list_view(&pal, cx).into_any_element(),
                NavSection::GlobalAi => self.render_global_ai_view(&pal, cx).into_any_element(),
                NavSection::Export => self.render_export_view(&pal, cx).into_any_element(),
                NavSection::History => self.render_history_view(&pal, cx).into_any_element(),
            }
        };

        div()
            .flex()
            .flex_col()
            .size_full()
            .bg(pal.canvas)
            .text_color(pal.fg)
            .child(self.render_title_bar(&pal, cx))
            .when_some(self.banner_error.clone(), |d, err| {
                d.child(
                    div()
                        .px_4()
                        .py_1()
                        .bg(pal.danger_bg)
                        .border_b_1()
                        .border_color(pal.border)
                        .flex()
                        .items_center()
                        .justify_between()
                        .text_xs()
                        .text_color(pal.fg)
                        .child(err)
                        .child(
                            Button::new("dismiss-err")
                                .xsmall()
                                .ghost()
                                .icon(IconName::Close)
                                .on_click(cx.listener(|this, _, _, cx| {
                                    this.banner_error = None;
                                    cx.notify();
                                })),
                        ),
                )
            })
            .when_some(self.banner_notice.clone(), |d, note| {
                d.child(
                    div()
                        .px_4()
                        .py_1()
                        .bg(pal.card_alt)
                        .border_b_1()
                        .border_color(pal.border)
                        .flex()
                        .items_center()
                        .justify_between()
                        .text_xs()
                        .text_color(pal.muted)
                        .child(note)
                        .child(
                            Button::new("dismiss-note")
                                .xsmall()
                                .ghost()
                                .icon(IconName::Close)
                                .on_click(cx.listener(|this, _, _, cx| {
                                    this.banner_notice = None;
                                    cx.notify();
                                })),
                        ),
                )
            })
            .child(
                div()
                    .flex_1()
                    .min_h(px(0.0))
                    .flex()
                    .child(self.render_rail(&pal, cx))
                    .child(main_area)
                    .when_some(self.drawer, |d, tab| {
                        d.child(self.render_right_drawer(tab, &pal, cx))
                    }),
            )
    }
}

fn pill_badge(
    text: &str,
    bg: gpui_kit::Hsla,
    fg: gpui_kit::Hsla,
    border: gpui_kit::Hsla,
) -> AnyElement {
    div()
        .px_2()
        .py(px(1.0))
        .rounded(px(6.0))
        .bg(bg)
        .border_1()
        .border_color(border)
        .text_xs()
        .text_color(fg)
        .child(text.to_string())
        .into_any_element()
}

fn reading_label(status: ReadingStatus) -> &'static str {
    match status {
        ReadingStatus::Unread => "未读",
        ReadingStatus::Read => "已读",
        ReadingStatus::DeepRead => "精读",
    }
}

fn highlight_dot_hsla(color: HighlightColor) -> gpui_kit::Hsla {
    match color {
        HighlightColor::Amber => hsla(42.0 / 360.0, 0.92, 0.50, 1.0),
        HighlightColor::Sage => hsla(142.0 / 360.0, 0.52, 0.42, 1.0),
        HighlightColor::Sky => hsla(204.0 / 360.0, 0.84, 0.48, 1.0),
        HighlightColor::Rose => hsla(346.0 / 360.0, 0.80, 0.54, 1.0),
    }
}

#[allow(dead_code)]
fn _keep_error_code_reachable(code: ErrorCode) -> ErrorCode {
    code
}
