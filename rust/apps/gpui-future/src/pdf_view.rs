//! Continuous-scroll pure-Rust GPUI PDF viewer with lookahead pre-rendering,
//! zero-jump floating selection/annotation overlays, hover cursor feedback,
//! and optional dual-PDF mirror mode (`pdf2zh` / `pdf2cn`).

use std::collections::HashMap;
use std::path::Path;
use std::sync::Arc;

use gpui_kit::component::button::{Button, ButtonVariant, ButtonVariants as _};
use gpui_kit::component::input::{Input, InputEvent, InputState};
use gpui_kit::component::scroll::ScrollableElement as _;
use gpui_kit::component::{ActiveTheme as _, IconName, Sizable as _};
use gpui_kit::prelude::FluentBuilder as _;
use gpui_kit::{
    App, AppContext as _, ClipboardItem, Context, CursorStyle, Entity, EventEmitter, FocusHandle,
    Focusable, FontWeight, InteractiveElement as _, IntoElement, KeyDownEvent, MouseButton,
    MouseDownEvent, MouseMoveEvent, MouseUpEvent, ParentElement as _, Pixels, Point, Render,
    RenderImage, ScrollHandle, SharedString, StatefulInteractiveElement as _, Styled as _,
    Subscription, Task, Window, div, hsla, img, px, relative,
};

use crate::controller::{HighlightColor, PdfHighlight, make_highlight};
use crate::pdf_engine::{
    ExtractedPdfMetadata, NormPoint, NormRect, PageText, PdfDocument, TextSelection,
    extract_page_text, extract_pdf_metadata, render_page_bgra,
};

const LOOKAHEAD_MARGIN: usize = 2;
const PAGE_GAP: f32 = 16.0;
const SCROLL_PAD_Y: f32 = 16.0;

#[derive(Clone, Debug)]
pub enum PdfViewEvent {
    AttachRequested(String),
    CurrentPageChanged(usize),
    HighlightCreated(PdfHighlight),
    HighlightUpdated(PdfHighlight),
    HighlightDeleted(String),
    AppendQuoteToNote {
        page_1based: usize,
        quote: String,
    },
    CopiedText(String),
    MetadataExtracted {
        paper_id: String,
        metadata: ExtractedPdfMetadata,
    },
}

pub struct LoadPdfRequest {
    pub paper_id: String,
    pub title: String,
    pub pdf_path: Option<String>,
    pub bytes: Vec<u8>,
    pub target_page_1based: Option<usize>,
    pub highlight_quote: Option<String>,
    pub highlights: Vec<PdfHighlight>,
}

pub struct PdfReaderView {
    mirror_mode: bool,
    paper_id: Option<String>,
    paper_title: String,
    pdf_path: Option<String>,
    doc: Option<Arc<PdfDocument>>,
    dims: Vec<(f32, f32)>,
    current_page: usize,
    zoom: f32,

    rendered_pages: HashMap<usize, (f32, Arc<RenderImage>)>,
    in_flight_renders: HashMap<usize, (f32, Task<()>)>,
    text_cache: HashMap<usize, PageText>,
    in_flight_text: HashMap<usize, Task<()>>,

    highlights: Vec<PdfHighlight>,
    highlight_query: String,

    drag_sel: Option<(usize, NormPoint, NormPoint)>,
    active_sel: Option<(usize, TextSelection)>,
    hover_cursor: CursorStyle,
    hover_highlight_id: Option<String>,
    mouse_down_highlight: Option<String>,
    selected_highlight_id: Option<String>,

    loading: bool,
    error: Option<String>,

    scroll: ScrollHandle,
    pending_sync_frames: u8,
    focus: FocusHandle,
    search_input: Entity<InputState>,
    hl_note_input: Entity<InputState>,
    _subs: Vec<Subscription>,
    _load_task: Option<Task<()>>,
}

impl Focusable for PdfReaderView {
    fn focus_handle(&self, _cx: &App) -> FocusHandle {
        self.focus.clone()
    }
}

impl EventEmitter<PdfViewEvent> for PdfReaderView {}

impl PdfReaderView {
    pub fn new(window: &mut Window, cx: &mut Context<Self>) -> Self {
        Self::new_with_mode(false, window, cx)
    }

    pub fn new_mirror(window: &mut Window, cx: &mut Context<Self>) -> Self {
        Self::new_with_mode(true, window, cx)
    }

    fn new_with_mode(mirror_mode: bool, window: &mut Window, cx: &mut Context<Self>) -> Self {
        let search_input = cx.new(|cx| InputState::new(window, cx).placeholder("页内搜索..."));
        let hl_note_input =
            cx.new(|cx| InputState::new(window, cx).placeholder("为这段高亮写注释..."));

        let sub_search =
            cx.subscribe_in(&search_input, window, |this, input, event, _window, cx| {
                if matches!(event, InputEvent::Change | InputEvent::PressEnter { .. }) {
                    this.highlight_query = input.read(cx).value().to_string();
                    cx.notify();
                }
            });
        let sub_hl_note =
            cx.subscribe_in(&hl_note_input, window, |this, _, event, _window, cx| {
                if matches!(event, InputEvent::PressEnter { .. }) {
                    this.save_selected_highlight_note(cx);
                }
            });

        Self {
            mirror_mode,
            paper_id: None,
            paper_title: String::new(),
            pdf_path: None,
            doc: None,
            dims: Vec::new(),
            current_page: 0,
            zoom: 1.15,
            rendered_pages: HashMap::new(),
            in_flight_renders: HashMap::new(),
            text_cache: HashMap::new(),
            in_flight_text: HashMap::new(),
            highlights: Vec::new(),
            highlight_query: String::new(),
            drag_sel: None,
            active_sel: None,
            hover_cursor: CursorStyle::Arrow,
            hover_highlight_id: None,
            mouse_down_highlight: None,
            selected_highlight_id: None,
            loading: false,
            error: None,
            scroll: ScrollHandle::new(),
            pending_sync_frames: 0,
            focus: cx.focus_handle(),
            search_input,
            hl_note_input,
            _subs: vec![sub_search, sub_hl_note],
            _load_task: None,
        }
    }

    pub fn set_highlights(&mut self, highlights: Vec<PdfHighlight>, cx: &mut Context<Self>) {
        if let Some(sel_id) = &self.selected_highlight_id
            && !highlights.iter().any(|h| &h.id == sel_id)
        {
            self.selected_highlight_id = None;
        }
        self.highlights = highlights;
        cx.notify();
    }

    pub fn extract_metadata_now(&self) -> Option<ExtractedPdfMetadata> {
        let doc = self.doc.as_ref()?;
        Some(extract_pdf_metadata(doc, self.text_cache.get(&0)))
    }

    pub fn select_highlight(
        &mut self,
        hl_id: String,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        let Some(hl) = self.highlights.iter().find(|h| h.id == hl_id).cloned() else {
            return;
        };
        self.active_sel = None;
        self.drag_sel = None;
        self.selected_highlight_id = Some(hl.id.clone());
        let note = hl.note.clone();
        self.hl_note_input
            .update(cx, |s, cx| s.set_value(note, window, cx));
        if hl.page_idx != self.current_page {
            self.scroll_to_page(hl.page_idx, cx);
        } else {
            cx.notify();
        }
    }

    pub fn clear(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.drop_all_textures(window);
        self.in_flight_renders.clear();
        self.in_flight_text.clear();
        self.paper_id = None;
        self.paper_title.clear();
        self.pdf_path = None;
        self.doc = None;
        self.dims.clear();
        self.current_page = 0;
        self.text_cache.clear();
        self.highlights.clear();
        self.highlight_query.clear();
        self.drag_sel = None;
        self.active_sel = None;
        self.hover_cursor = CursorStyle::Arrow;
        self.hover_highlight_id = None;
        self.mouse_down_highlight = None;
        self.selected_highlight_id = None;
        self.loading = false;
        self.error = None;
        self._load_task = None;
        self.search_input
            .update(cx, |s, cx| s.set_value("", window, cx));
        self.hl_note_input
            .update(cx, |s, cx| s.set_value("", window, cx));
        cx.notify();
    }

    pub fn set_paper_without_pdf(
        &mut self,
        paper_id: String,
        title: String,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        self.clear(window, cx);
        self.paper_id = Some(paper_id);
        self.paper_title = title;
        cx.notify();
    }

    pub fn load_pdf_bytes(
        &mut self,
        req: LoadPdfRequest,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        let LoadPdfRequest {
            paper_id,
            title,
            pdf_path,
            bytes,
            target_page_1based,
            highlight_quote,
            highlights,
        } = req;

        let same_doc = self.paper_id.as_deref() == Some(&paper_id)
            && self.pdf_path == pdf_path
            && self.doc.is_some();

        self.highlights = highlights;
        if same_doc {
            if let Some(q) = highlight_quote {
                self.search_input
                    .update(cx, |s, cx| s.set_value(q.clone(), window, cx));
                self.highlight_query = q;
            }
            if let Some(p1) = target_page_1based {
                let idx = p1.saturating_sub(1);
                self.scroll_to_page(idx, cx);
            }
            cx.notify();
            return;
        }

        self.drop_all_textures(window);
        self.in_flight_renders.clear();
        self.in_flight_text.clear();
        self.paper_id = Some(paper_id.clone());
        self.paper_title = title;
        self.pdf_path = pdf_path;
        self.doc = None;
        self.dims.clear();
        self.text_cache.clear();
        self.drag_sel = None;
        self.active_sel = None;
        self.hover_cursor = CursorStyle::Arrow;
        self.hover_highlight_id = None;
        self.mouse_down_highlight = None;
        self.selected_highlight_id = None;
        self.error = None;
        self.loading = true;

        let initial_target = target_page_1based.unwrap_or(1).saturating_sub(1);
        self.current_page = initial_target;
        if let Some(q) = highlight_quote {
            self.search_input
                .update(cx, |s, cx| s.set_value(q.clone(), window, cx));
            self.highlight_query = q;
        } else {
            self.search_input
                .update(cx, |s, cx| s.set_value("", window, cx));
            self.highlight_query.clear();
        }
        cx.notify();

        let extract_meta = !self.mirror_mode;
        let task = cx.spawn_in(window, async move |this, cx| {
            let parsed = cx
                .background_executor()
                .spawn(async move {
                    let doc = Arc::new(PdfDocument::from_bytes(bytes)?);
                    let mut dims = Vec::with_capacity(doc.page_count());
                    for i in 0..doc.page_count() {
                        dims.push(doc.page_dims(i).unwrap_or((612.0, 792.0)));
                    }
                    let (page0_text, extracted_meta) = if extract_meta {
                        let p0 = extract_page_text(&doc, 0);
                        let meta = extract_pdf_metadata(&doc, p0.as_ref());
                        (p0, Some(meta))
                    } else {
                        (None, None)
                    };
                    Ok::<_, String>((doc, dims, page0_text, extracted_meta))
                })
                .await;

            let _ = this.update_in(cx, |view, window, cx| match parsed {
                Ok((doc, dims, page0_text, extracted_meta)) => {
                    let count = dims.len().max(1);
                    let target = initial_target.min(count - 1);
                    view.dims = dims;
                    view.doc = Some(doc);
                    if let Some(p0) = page0_text {
                        view.text_cache.insert(0, p0);
                    }
                    view.loading = false;
                    view.current_page = target;
                    view.pending_sync_frames = 2;
                    view.scroll.scroll_to_top_of_item(target);
                    view.sync_visible_pages(window, cx);
                    view.emit_page_changed(target, cx);
                    if let Some(meta) = extracted_meta {
                        let pid_emit = paper_id.clone();
                        let entity = cx.entity();
                        cx.defer(move |cx| {
                            entity.update(cx, |_, cx| {
                                cx.emit(PdfViewEvent::MetadataExtracted {
                                    paper_id: pid_emit,
                                    metadata: meta,
                                });
                            });
                        });
                    }
                    cx.notify();
                }
                Err(err) => {
                    view.loading = false;
                    view.error = Some(err);
                    cx.notify();
                }
            });
        });
        self._load_task = Some(task);
    }

    pub fn scroll_to_page(&mut self, page_idx: usize, cx: &mut Context<Self>) {
        if self.dims.is_empty() {
            return;
        }
        let target = page_idx.min(self.dims.len() - 1);
        self.current_page = target;
        self.pending_sync_frames = 2;
        self.scroll.scroll_to_top_of_item(target);
        self.emit_page_changed(target, cx);
        cx.notify();
    }

    /// Synchronizes viewport to `page_idx` from the paired PDF pane without re-emitting an event loop.
    pub fn sync_to_page(&mut self, page_idx: usize, cx: &mut Context<Self>) {
        if self.dims.is_empty() {
            return;
        }
        let target = page_idx.min(self.dims.len() - 1);
        if target == self.current_page {
            return;
        }
        self.current_page = target;
        self.pending_sync_frames = 2;
        self.scroll.scroll_to_top_of_item(target);
        cx.notify();
    }

    fn emit_page_changed(&self, page_idx: usize, cx: &mut Context<Self>) {
        let entity = cx.entity();
        cx.defer(move |cx| {
            entity.update(cx, |_, cx| {
                cx.emit(PdfViewEvent::CurrentPageChanged(page_idx));
            });
        });
    }

    fn effective_render_scale(&self, window: &Window) -> f32 {
        (self.zoom * window.scale_factor()).clamp(0.75, 2.8)
    }

    fn drop_all_textures(&mut self, window: &mut Window) {
        for (_, (_, image)) in self.rendered_pages.drain() {
            let _ = window.drop_image(image);
        }
    }

    fn sync_visible_pages(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let Some(doc) = self.doc.clone() else {
            return;
        };
        if self.dims.is_empty() {
            return;
        }

        let scroll_y = (-f32::from(self.scroll.offset().y)).max(0.0);
        let vp_h = f32::from(self.scroll.bounds().size.height);
        let (mut keep_start, mut keep_end, mut center_page) =
            compute_visible_window(&self.dims, self.zoom, scroll_y, vp_h, LOOKAHEAD_MARGIN);

        if self.pending_sync_frames > 0 {
            self.pending_sync_frames -= 1;
            let tgt = self.current_page.min(self.dims.len() - 1);
            center_page = tgt;
            keep_start = tgt.saturating_sub(LOOKAHEAD_MARGIN);
            keep_end = (tgt + LOOKAHEAD_MARGIN).min(self.dims.len() - 1);
        } else if center_page != self.current_page {
            self.current_page = center_page;
            self.emit_page_changed(center_page, cx);
        }

        // Evict distant GPU textures beyond small buffer around keep window.
        let evict_lo = keep_start.saturating_sub(2);
        let evict_hi = (keep_end + 2).min(self.dims.len() - 1);
        let stale: Vec<usize> = self
            .rendered_pages
            .keys()
            .copied()
            .filter(|&k| k < evict_lo || k > evict_hi)
            .collect();
        for k in stale {
            if let Some((_, img_arc)) = self.rendered_pages.remove(&k) {
                let _ = window.drop_image(img_arc);
            }
        }
        self.in_flight_renders
            .retain(|&k, _| k >= evict_lo && k <= evict_hi);

        let target_scale = self.effective_render_scale(window);
        // Order pages starting from current_page outward so the viewed page renders first.
        let mut order: Vec<usize> = (keep_start..=keep_end).collect();
        order.sort_by_key(|&idx| idx.abs_diff(center_page));

        for idx in order {
            let needs_render = match self.rendered_pages.get(&idx) {
                Some((s, _)) => (s - target_scale).abs() > 0.05,
                None => true,
            };
            let already_rendering = self
                .in_flight_renders
                .get(&idx)
                .is_some_and(|(s, _)| (s - target_scale).abs() <= 0.05);

            if needs_render && !already_rendering {
                let doc_c = Arc::clone(&doc);
                let task = cx.spawn_in(window, async move |this, cx| {
                    let res = cx
                        .background_executor()
                        .spawn(async move {
                            render_page_bgra(&doc_c, idx, target_scale)
                                .and_then(crate::pdf_engine::RenderedPage::into_render_image)
                        })
                        .await;
                    let _ = this.update_in(cx, |view, window, cx| {
                        view.in_flight_renders.remove(&idx);
                        match res {
                            Ok(img_arc) => {
                                if let Some((_, old)) =
                                    view.rendered_pages.insert(idx, (target_scale, img_arc))
                                {
                                    let _ = window.drop_image(old);
                                }
                                view.error = None;
                            }
                            Err(err) => {
                                view.error = Some(err);
                            }
                        }
                        cx.notify();
                    });
                });
                self.in_flight_renders.insert(idx, (target_scale, task));
            }

            if !self.text_cache.contains_key(&idx) && !self.in_flight_text.contains_key(&idx) {
                let doc_t = Arc::clone(&doc);
                let task = cx.spawn_in(window, async move |this, cx| {
                    let extracted = cx
                        .background_executor()
                        .spawn(async move { extract_page_text(&doc_t, idx) })
                        .await;
                    let _ = this.update_in(cx, |view, _window, cx| {
                        view.in_flight_text.remove(&idx);
                        if let Some(page_text) = extracted {
                            view.text_cache.insert(idx, page_text);
                            cx.notify();
                        }
                    });
                });
                self.in_flight_text.insert(idx, task);
            }
        }
    }

    fn adjust_zoom(&mut self, next_zoom: f32, cx: &mut Context<Self>) {
        let clamped = next_zoom.clamp(0.65, 2.25);
        if (clamped - self.zoom).abs() > 0.02 {
            self.zoom = clamped;
            cx.notify();
        }
    }

    fn point_to_page(&self, pos: Point<Pixels>) -> Option<(usize, NormPoint)> {
        let sb = self.scroll.bounds();
        if sb.size.width > px(16.0)
            && sb.size.height > px(16.0)
            && (pos.x < sb.origin.x
                || pos.x > sb.origin.x + sb.size.width - px(12.0)
                || pos.y < sb.origin.y
                || pos.y > sb.origin.y + sb.size.height)
        {
            return None;
        }

        let probe_x = f32::from(pos.x) - f32::from(self.scroll.offset().x);
        let probe_y = f32::from(pos.y) - f32::from(self.scroll.offset().y);
        for i in 0..self.dims.len() {
            let Some(cb) = self.scroll.bounds_for_item(i) else {
                continue;
            };
            let top = f32::from(cb.origin.y);
            let h = f32::from(cb.size.height);
            let left = f32::from(cb.origin.x);
            let w = f32::from(cb.size.width);
            if h > 1.0
                && w > 1.0
                && probe_x >= left
                && probe_x <= left + w
                && probe_y >= top
                && probe_y <= top + h
            {
                return Some((
                    i,
                    NormPoint {
                        x: (probe_x - left) / w,
                        y: (probe_y - top) / h,
                    },
                ));
            }
        }
        None
    }

    fn hit_highlight_at(&self, page_idx: usize, norm: NormPoint) -> Option<String> {
        let pt = self.text_cache.get(&page_idx)?;
        self.highlights
            .iter()
            .rev()
            .filter(|h| h.page_idx == page_idx)
            .find_map(|h| {
                let rects = pt.locate(&h.quote, h.occurrence);
                PageText::hit_rects(norm, &rects).then(|| h.id.clone())
            })
    }

    fn copy_active_selection(&self, cx: &mut Context<Self>) {
        if let Some((_, sel)) = &self.active_sel {
            cx.write_to_clipboard(ClipboardItem::new_string(sel.copy_text.clone()));
            let snippet = sel.quote.chars().take(48).collect::<String>();
            cx.emit(PdfViewEvent::CopiedText(snippet));
        }
    }

    fn highlight_active_selection(&mut self, color: HighlightColor, cx: &mut Context<Self>) {
        if let Some((page_idx, sel)) = self.active_sel.take() {
            let hl = make_highlight(page_idx, sel.quote, sel.occurrence, color);
            self.highlights.push(hl.clone());
            cx.emit(PdfViewEvent::HighlightCreated(hl));
            cx.notify();
        }
    }

    fn send_selection_to_note(&mut self, cx: &mut Context<Self>) {
        if let Some((page_idx, sel)) = self.active_sel.take() {
            cx.emit(PdfViewEvent::AppendQuoteToNote {
                page_1based: page_idx + 1,
                quote: sel.quote,
            });
            cx.notify();
        }
    }

    fn recolor_selected_highlight(&mut self, color: HighlightColor, cx: &mut Context<Self>) {
        let Some(sel_id) = &self.selected_highlight_id else {
            return;
        };
        if let Some(hl) = self.highlights.iter_mut().find(|h| &h.id == sel_id) {
            hl.color = color;
            let updated = hl.clone();
            cx.emit(PdfViewEvent::HighlightUpdated(updated));
            cx.notify();
        }
    }

    fn save_selected_highlight_note(&mut self, cx: &mut Context<Self>) {
        let Some(sel_id) = self.selected_highlight_id.clone() else {
            return;
        };
        let note = self.hl_note_input.read(cx).value().trim().to_string();
        if let Some(hl) = self.highlights.iter_mut().find(|h| h.id == sel_id) {
            hl.note = note;
            let updated = hl.clone();
            self.selected_highlight_id = None;
            cx.emit(PdfViewEvent::HighlightUpdated(updated));
            cx.notify();
        }
    }

    fn delete_selected_highlight(&mut self, cx: &mut Context<Self>) {
        let Some(sel_id) = self.selected_highlight_id.take() else {
            return;
        };
        self.highlights.retain(|h| h.id != sel_id);
        cx.emit(PdfViewEvent::HighlightDeleted(sel_id));
        cx.notify();
    }

    fn copy_selected_highlight(&self, cx: &mut Context<Self>) {
        let Some(sel_id) = &self.selected_highlight_id else {
            return;
        };
        if let Some(hl) = self.highlights.iter().find(|h| &h.id == sel_id) {
            cx.write_to_clipboard(ClipboardItem::new_string(hl.quote.clone()));
            let snippet = hl.quote.chars().take(48).collect::<String>();
            cx.emit(PdfViewEvent::CopiedText(snippet));
        }
    }

    fn drag_preview_rects(&self, page_idx: usize) -> Vec<NormRect> {
        let Some((pg, from, to)) = self.drag_sel else {
            return Vec::new();
        };
        if pg != page_idx {
            return Vec::new();
        }
        self.text_cache
            .get(&page_idx)
            .and_then(|pt| pt.select(from, to))
            .map(|sel| sel.rects)
            .unwrap_or_default()
    }
}

impl Render for PdfReaderView {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        self.sync_visible_pages(window, cx);

        let total_pages = self.dims.len();
        let display_page = if total_pages == 0 {
            0
        } else {
            self.current_page + 1
        };

        let border = cx.theme().border;
        let muted_fg = cx.theme().muted_foreground;
        let fg = cx.theme().foreground;
        let bar_bg = cx.theme().secondary;
        let canvas_bg = if cx.theme().is_dark() {
            hsla(36.0 / 360.0, 0.08, 0.11, 1.0)
        } else {
            hsla(40.0 / 360.0, 0.28, 0.93, 1.0)
        };

        let total_search_hits: usize = if self.highlight_query.trim().is_empty() {
            0
        } else {
            self.text_cache
                .values()
                .map(|pt| pt.find_matches(&self.highlight_query).len())
                .sum()
        };

        let paper_id_for_attach = self.paper_id.clone();
        let active_sel_banner = if self.mirror_mode {
            None
        } else {
            self.active_sel.as_ref().map(|(pg, s)| (*pg, s.quote.clone()))
        };
        let selected_highlight = if self.mirror_mode {
            None
        } else {
            self.selected_highlight_id
                .as_ref()
                .and_then(|id| self.highlights.iter().find(|h| &h.id == id))
                .cloned()
        };
        let attach_label = if self.mirror_mode {
            "选择译文 PDF"
        } else {
            "关联 PDF"
        };
        let mirror_filename = self.pdf_path.as_deref().and_then(|p| {
            Path::new(p)
                .file_name()
                .and_then(|s| s.to_str())
                .map(str::to_string)
        });

        div()
            .id(if self.mirror_mode {
                "pdf-mirror-root"
            } else {
                "pdf-reader-root"
            })
            .track_focus(&self.focus)
            .on_key_down(cx.listener(|this, ev: &KeyDownEvent, _window, cx| {
                let key = ev.keystroke.key.as_str();
                if !this.mirror_mode
                    && ev.keystroke.modifiers.control
                    && key.eq_ignore_ascii_case("c")
                {
                    this.copy_active_selection(cx);
                } else if key == "escape" {
                    this.drag_sel = None;
                    this.active_sel = None;
                    this.selected_highlight_id = None;
                    cx.notify();
                } else if key == "pageup" {
                    let prev = this.current_page.saturating_sub(1);
                    this.scroll_to_page(prev, cx);
                } else if key == "pagedown" && !this.dims.is_empty() {
                    let next = (this.current_page + 1).min(this.dims.len() - 1);
                    this.scroll_to_page(next, cx);
                }
            }))
            .flex()
            .flex_col()
            .size_full()
            .border_1()
            .border_color(border)
            .rounded(px(10.0))
            .overflow_hidden()
            .child(
                div()
                    .flex()
                    .flex_wrap()
                    .items_center()
                    .justify_between()
                    .gap_2()
                    .px_3()
                    .py_2()
                    .bg(bar_bg)
                    .border_b_1()
                    .border_color(border)
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap_1()
                            .child(
                                Button::new(if self.mirror_mode {
                                    "mirror-pdf-prev"
                                } else {
                                    "pdf-prev"
                                })
                                .xsmall()
                                .ghost()
                                .icon(IconName::ChevronLeft)
                                .on_click(cx.listener(|this, _, _, cx| {
                                    let prev = this.current_page.saturating_sub(1);
                                    this.scroll_to_page(prev, cx);
                                })),
                            )
                            .child(
                                div()
                                    .px_2()
                                    .text_xs()
                                    .text_color(fg)
                                    .child(format!("{display_page} / {total_pages}")),
                            )
                            .child(
                                Button::new(if self.mirror_mode {
                                    "mirror-pdf-next"
                                } else {
                                    "pdf-next"
                                })
                                .xsmall()
                                .ghost()
                                .icon(IconName::ChevronRight)
                                .on_click(cx.listener(|this, _, _, cx| {
                                    if !this.dims.is_empty() {
                                        let next = (this.current_page + 1).min(this.dims.len() - 1);
                                        this.scroll_to_page(next, cx);
                                    }
                                })),
                            )
                            .child(
                                Button::new(if self.mirror_mode {
                                    "mirror-pdf-zoom-out"
                                } else {
                                    "pdf-zoom-out"
                                })
                                .xsmall()
                                .ghost()
                                .icon(IconName::Minus)
                                .on_click(cx.listener(|this, _, _, cx| {
                                    this.adjust_zoom(this.zoom - 0.15, cx);
                                })),
                            )
                            .child(
                                Button::new(if self.mirror_mode {
                                    "mirror-pdf-zoom-reset"
                                } else {
                                    "pdf-zoom-reset"
                                })
                                .xsmall()
                                .ghost()
                                .label(format!("{:.0}%", self.zoom * 100.0))
                                .on_click(cx.listener(|this, _, _, cx| {
                                    this.adjust_zoom(1.15, cx);
                                })),
                            )
                            .child(
                                Button::new(if self.mirror_mode {
                                    "mirror-pdf-zoom-in"
                                } else {
                                    "pdf-zoom-in"
                                })
                                .xsmall()
                                .ghost()
                                .icon(IconName::Plus)
                                .on_click(cx.listener(|this, _, _, cx| {
                                    this.adjust_zoom(this.zoom + 0.15, cx);
                                })),
                            ),
                    )
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap_2()
                            .when(self.mirror_mode, |d| {
                                d.when_some(mirror_filename, |inner, name| {
                                    inner.child(
                                        div()
                                            .max_w(px(210.0))
                                            .truncate()
                                            .text_xs()
                                            .text_color(muted_fg)
                                            .child(name),
                                    )
                                })
                            })
                            .when(!self.mirror_mode, |d| {
                                d.child(
                                    div()
                                        .w(px(180.0))
                                        .child(Input::new(&self.search_input).cleanable(true).xsmall()),
                                )
                                .when(total_search_hits > 0, |inner| {
                                    inner.child(
                                        div()
                                            .px_2()
                                            .py(px(2.0))
                                            .rounded(px(6.0))
                                            .bg(hsla(36.0 / 360.0, 0.92, 0.54, 0.22))
                                            .text_xs()
                                            .text_color(fg)
                                            .child(format!("{total_search_hits}")),
                                    )
                                })
                            })
                            .when_some(paper_id_for_attach.clone(), |d, pid| {
                                d.child(
                                    Button::new(if self.mirror_mode {
                                        "mirror-pdf-attach"
                                    } else {
                                        "pdf-attach"
                                    })
                                    .xsmall()
                                    .outline()
                                    .icon(IconName::FolderOpen)
                                    .label(attach_label)
                                    .on_click(cx.listener(move |_, _, _, cx| {
                                        cx.emit(PdfViewEvent::AttachRequested(pid.clone()));
                                    })),
                                )
                            }),
                    ),
            )
            .when_some(self.error.clone(), |d, err| {
                d.child(
                    div()
                        .px_3()
                        .py_1()
                        .bg(cx.theme().danger)
                        .text_color(cx.theme().danger_foreground)
                        .text_xs()
                        .child(err),
                )
            })
            .child(
                div()
                    .flex_1()
                    .min_h(px(0.0))
                    .relative()
                    .bg(canvas_bg)
                    .when(self.doc.is_none(), |d| {
                        d.flex().items_center().justify_center().child(if self.loading {
                            div()
                                .px_4()
                                .py_2()
                                .rounded(px(8.0))
                                .bg(bar_bg)
                                .text_xs()
                                .text_color(muted_fg)
                                .child("加载中...")
                                .into_any_element()
                        } else {
                            let pid_empty = paper_id_for_attach.clone();
                            div()
                                .p_6()
                                .max_w(px(360.0))
                                .rounded(px(10.0))
                                .bg(cx.theme().background)
                                .border_1()
                                .border_color(border)
                                .flex()
                                .flex_col()
                                .items_start()
                                .gap_3()
                                .child(
                                    div()
                                        .text_sm()
                                        .font_weight(FontWeight::SEMIBOLD)
                                        .text_color(fg)
                                        .child(if self.mirror_mode {
                                            "未关联译文 PDF"
                                        } else {
                                            "未关联 PDF"
                                        }),
                                )
                                .when(self.mirror_mode, |inner| {
                                    inner.child(
                                        div()
                                            .text_xs()
                                            .text_color(muted_fg)
                                            .child("选择 pdf2zh / pdf2cn 生成的中文 PDF 后，可与左侧原文同步对照阅读。"),
                                    )
                                })
                                .when_some(pid_empty, |inner, pid| {
                                    inner.child(
                                        Button::new(if self.mirror_mode {
                                            "empty-mirror-attach"
                                        } else {
                                            "empty-pdf-attach"
                                        })
                                        .small()
                                        .primary()
                                        .icon(IconName::FolderOpen)
                                        .label(attach_label)
                                        .on_click(cx.listener(move |_, _, _, cx| {
                                            cx.emit(PdfViewEvent::AttachRequested(pid.clone()));
                                        })),
                                    )
                                })
                                .into_any_element()
                        })
                    })
                    .when(self.doc.is_some(), |d| {
                        d.child(
                            div()
                                .id(if self.mirror_mode {
                                    "mirror-pdf-pages-scroll"
                                } else {
                                    "pdf-pages-scroll"
                                })
                                .size_full()
                                .overflow_scroll()
                                .track_scroll(&self.scroll)
                                .cursor(if self.mirror_mode {
                                    CursorStyle::Arrow
                                } else {
                                    self.hover_cursor
                                })
                                .when(!self.mirror_mode, |scroll_div| {
                                    scroll_div
                                        .on_mouse_down(
                                            MouseButton::Left,
                                            cx.listener(|this, ev: &MouseDownEvent, window, cx| {
                                                window.focus(&this.focus, cx);
                                                this.active_sel = None;
                                                this.drag_sel = None;
                                                this.mouse_down_highlight = None;
                                                if let Some((pg, norm)) =
                                                    this.point_to_page(ev.position)
                                                {
                                                    let hl_hit = this.hit_highlight_at(pg, norm);
                                                    this.mouse_down_highlight = hl_hit.clone();
                                                    if hl_hit.is_none() {
                                                        this.selected_highlight_id = None;
                                                    }
                                                    if this
                                                        .text_cache
                                                        .get(&pg)
                                                        .is_some_and(|pt| pt.hit_test_text(norm))
                                                    {
                                                        this.drag_sel = Some((pg, norm, norm));
                                                    }
                                                } else {
                                                    this.selected_highlight_id = None;
                                                }
                                                cx.notify();
                                            }),
                                        )
                                        .on_mouse_move(cx.listener(
                                            |this, ev: &MouseMoveEvent, _window, cx| {
                                                if ev.pressed_button == Some(MouseButton::Left) {
                                                    let Some((drag_pg, start, _)) = this.drag_sel
                                                    else {
                                                        return;
                                                    };
                                                    let Some((hit_pg, norm)) =
                                                        this.point_to_page(ev.position)
                                                    else {
                                                        return;
                                                    };
                                                    if hit_pg == drag_pg {
                                                        this.drag_sel =
                                                            Some((drag_pg, start, norm));
                                                        cx.notify();
                                                    }
                                                    return;
                                                }

                                                let (next_cursor, next_hover_hl) = match this
                                                    .point_to_page(ev.position)
                                                {
                                                    Some((pg, norm)) => {
                                                        if let Some(hl_id) =
                                                            this.hit_highlight_at(pg, norm)
                                                        {
                                                            (CursorStyle::PointingHand, Some(hl_id))
                                                        } else if this
                                                            .text_cache
                                                            .get(&pg)
                                                            .is_some_and(|pt| {
                                                                pt.hit_test_text(norm)
                                                            })
                                                        {
                                                            (CursorStyle::IBeam, None)
                                                        } else {
                                                            (CursorStyle::Arrow, None)
                                                        }
                                                    }
                                                    None => (CursorStyle::Arrow, None),
                                                };

                                                if next_cursor != this.hover_cursor
                                                    || next_hover_hl != this.hover_highlight_id
                                                {
                                                    this.hover_cursor = next_cursor;
                                                    this.hover_highlight_id = next_hover_hl;
                                                    cx.notify();
                                                }
                                            },
                                        ))
                                        .on_mouse_up(
                                            MouseButton::Left,
                                            cx.listener(|this, ev: &MouseUpEvent, window, cx| {
                                                let drag = this.drag_sel.take();
                                                let clicked_hl = this.mouse_down_highlight.take();

                                                let (pg, a, mut b) = match drag {
                                                    Some((pg, a, b)) => (pg, a, b),
                                                    None => {
                                                        if let Some(hl_id) = clicked_hl {
                                                            this.select_highlight(
                                                                hl_id, window, cx,
                                                            );
                                                        }
                                                        return;
                                                    }
                                                };

                                                if let Some((hit_pg, end)) =
                                                    this.point_to_page(ev.position)
                                                    && hit_pg == pg
                                                {
                                                    b = end;
                                                }
                                                let moved = (a.x - b.x).abs() > 0.005
                                                    || (a.y - b.y).abs() > 0.006;

                                                if !moved {
                                                    if let Some(hl_id) = clicked_hl {
                                                        this.select_highlight(hl_id, window, cx);
                                                    } else {
                                                        cx.notify();
                                                    }
                                                    return;
                                                }

                                                if let Some(pt) = this.text_cache.get(&pg)
                                                    && let Some(sel) = pt.select(a, b)
                                                {
                                                    this.selected_highlight_id = None;
                                                    this.active_sel = Some((pg, sel));
                                                }
                                                cx.notify();
                                            }),
                                        )
                                })
                                .flex()
                                .flex_col()
                                .items_center()
                                .gap(px(PAGE_GAP))
                                .py(px(SCROLL_PAD_Y))
                                .px_4()
                                // Direct children must remain 0..self.dims.len() before ScrollbarLayer
                                // so `ScrollHandle::bounds_for_item(i)` maps cleanly to page `i`.
                                .children((0..self.dims.len()).map(|i| {
                                    let (pt_w, pt_h) = self.dims[i];
                                    let disp_w = pt_w * self.zoom;
                                    let disp_h = pt_h * self.zoom;
                                    let page_text = self.text_cache.get(&i);

                                    let user_hls: Vec<(
                                        bool,
                                        bool,
                                        HighlightColor,
                                        Vec<NormRect>,
                                    )> = if self.mirror_mode {
                                        Vec::new()
                                    } else {
                                        match page_text {
                                            Some(pt) => self
                                                .highlights
                                                .iter()
                                                .filter(|h| h.page_idx == i)
                                                .filter_map(|h| {
                                                    let rects = pt.locate(&h.quote, h.occurrence);
                                                    if rects.is_empty() {
                                                        return None;
                                                    }
                                                    let active = self
                                                        .selected_highlight_id
                                                        .as_deref()
                                                        == Some(&h.id)
                                                        || self.hover_highlight_id.as_deref()
                                                            == Some(&h.id);
                                                    let has_note = !h.note.trim().is_empty();
                                                    Some((active, has_note, h.color, rects))
                                                })
                                                .collect(),
                                            None => Vec::new(),
                                        }
                                    };

                                    let search_rects: Vec<NormRect> = if !self.mirror_mode
                                        && !self.highlight_query.trim().is_empty()
                                    {
                                        page_text
                                            .map(|pt| pt.find_matches(&self.highlight_query))
                                            .unwrap_or_default()
                                    } else {
                                        Vec::new()
                                    };

                                    let sel_rects: Vec<NormRect> = if self.mirror_mode {
                                        Vec::new()
                                    } else if let Some((pg, sel)) = &self.active_sel
                                        && *pg == i
                                    {
                                        sel.rects.clone()
                                    } else {
                                        self.drag_preview_rects(i)
                                    };

                                    let page_prefix = if self.mirror_mode {
                                        "mirror-pdf-page"
                                    } else {
                                        "pdf-page"
                                    };

                                    div()
                                        .id(SharedString::from(format!("{page_prefix}-{i}")))
                                        .relative()
                                        .flex_shrink_0()
                                        .w(px(disp_w))
                                        .h(px(disp_h))
                                        .bg(gpui_kit::white())
                                        .border_1()
                                        .border_color(border)
                                        .shadow_md()
                                        .when_some(
                                            self.rendered_pages
                                                .get(&i)
                                                .map(|(_, img)| Arc::clone(img)),
                                            |d, image| d.child(img(image).w_full().h_full()),
                                        )
                                        .when(!self.rendered_pages.contains_key(&i), |d| {
                                            d.flex()
                                                .items_center()
                                                .justify_center()
                                                .child(
                                                    div()
                                                        .text_xs()
                                                        .text_color(muted_fg)
                                                        .child(format!("P{}", i + 1)),
                                                )
                                        })
                                        .children(user_hls.into_iter().flat_map(
                                            |(active, has_note, color, rects)| {
                                                let (fill, stroke) =
                                                    highlight_rgba(color, active);
                                                let note_badge = if has_note {
                                                    rects.first().map(|first| {
                                                        div()
                                                            .absolute()
                                                            .left(relative(
                                                                (first.right() - 0.004)
                                                                    .clamp(0.0, 0.99),
                                                            ))
                                                            .top(relative(
                                                                (first.y - 0.004).max(0.0),
                                                            ))
                                                            .w(px(7.0))
                                                            .h(px(7.0))
                                                            .rounded_full()
                                                            .bg(stroke)
                                                    })
                                                } else {
                                                    None
                                                };
                                                rects
                                                    .into_iter()
                                                    .map(move |r| {
                                                        let b = overlay_box(r, fill, stroke);
                                                        if active { b.border_2() } else { b }
                                                    })
                                                    .chain(note_badge)
                                            },
                                        ))
                                        .children(search_rects.into_iter().map(|r| {
                                            overlay_box(
                                                r,
                                                hsla(36.0 / 360.0, 0.96, 0.54, 0.36),
                                                hsla(28.0 / 360.0, 0.92, 0.44, 0.85),
                                            )
                                        }))
                                        .children(sel_rects.into_iter().map(|r| {
                                            overlay_box(
                                                r,
                                                hsla(212.0 / 360.0, 0.90, 0.56, 0.28),
                                                hsla(212.0 / 360.0, 0.85, 0.48, 0.65),
                                            )
                                        }))
                                        .child(
                                            div()
                                                .absolute()
                                                .right(px(8.0))
                                                .bottom(px(6.0))
                                                .px(px(6.0))
                                                .py(px(1.0))
                                                .rounded(px(4.0))
                                                .bg(hsla(36.0 / 360.0, 0.20, 0.14, 0.60))
                                                .text_xs()
                                                .text_color(gpui_kit::white())
                                                .child(format!("P{}", i + 1)),
                                        )
                                }))
                                .vertical_scrollbar(&self.scroll),
                        )
                    })
                    .when_some(active_sel_banner, |d, (_pg, _quote)| {
                        d.child(
                            div()
                                .absolute()
                                .top(px(10.0))
                                .left_0()
                                .right_0()
                                .flex()
                                .justify_center()
                                .child(
                                    div()
                                        .id("sel-float-bar")
                                        .occlude()
                                        .cursor_default()
                                        .px_2()
                                        .py_1()
                                        .rounded(px(10.0))
                                        .bg(cx.theme().background)
                                        .border_1()
                                        .border_color(border)
                                        .shadow_lg()
                                        .flex()
                                        .items_center()
                                        .gap_1()
                                        .child(
                                            Button::new("sel-copy")
                                                .xsmall()
                                                .primary()
                                                .icon(IconName::Copy)
                                                .label("复制")
                                                .on_click(cx.listener(|this, _, _, cx| {
                                                    this.copy_active_selection(cx);
                                                })),
                                        )
                                        .children(
                                            [
                                                HighlightColor::Amber,
                                                HighlightColor::Sage,
                                                HighlightColor::Sky,
                                                HighlightColor::Rose,
                                            ]
                                            .into_iter()
                                            .enumerate()
                                            .map(|(idx, c)| {
                                                Button::new(SharedString::from(format!("hl-{idx}")))
                                                    .xsmall()
                                                    .outline()
                                                    .label(c.label())
                                                    .on_click(cx.listener(move |this, _, _, cx| {
                                                        this.highlight_active_selection(c, cx);
                                                    }))
                                            }),
                                        )
                                        .child(
                                            Button::new("sel-note")
                                                .xsmall()
                                                .outline()
                                                .icon(IconName::FileText)
                                                .label("记入笔记")
                                                .on_click(cx.listener(|this, _, _, cx| {
                                                    this.send_selection_to_note(cx);
                                                })),
                                        )
                                        .child(
                                            Button::new("sel-clear")
                                                .xsmall()
                                                .ghost()
                                                .icon(IconName::Close)
                                                .on_click(cx.listener(|this, _, _, cx| {
                                                    this.active_sel = None;
                                                    cx.notify();
                                                })),
                                        ),
                                ),
                        )
                    })
                    .when_some(selected_highlight, |d, hl| {
                        let preview: String = hl.quote.chars().take(44).collect();
                        let ellipsis = if hl.quote.chars().count() > 44 {
                            "…"
                        } else {
                            ""
                        };
                        d.child(
                            div()
                                .absolute()
                                .top(px(10.0))
                                .left_0()
                                .right_0()
                                .flex()
                                .justify_center()
                                .child(
                                    div()
                                        .id("hl-float-popover")
                                        .occlude()
                                        .cursor_default()
                                        .w(px(430.0))
                                        .p_2()
                                        .rounded(px(10.0))
                                        .bg(cx.theme().background)
                                        .border_1()
                                        .border_color(border)
                                        .shadow_lg()
                                        .flex()
                                        .flex_col()
                                        .gap_2()
                                        .child(
                                            div()
                                                .flex()
                                                .items_center()
                                                .justify_between()
                                                .gap_1()
                                                .child(
                                                    div()
                                                        .flex()
                                                        .items_center()
                                                        .gap_1()
                                                        .children(
                                                            [
                                                                HighlightColor::Amber,
                                                                HighlightColor::Sage,
                                                                HighlightColor::Sky,
                                                                HighlightColor::Rose,
                                                            ]
                                                            .into_iter()
                                                            .enumerate()
                                                            .map(|(idx, c)| {
                                                                Button::new(SharedString::from(
                                                                    format!("pop-c-{idx}"),
                                                                ))
                                                                .xsmall()
                                                                .with_variant(if hl.color == c {
                                                                    ButtonVariant::Primary
                                                                } else {
                                                                    ButtonVariant::Secondary
                                                                })
                                                                .label(c.label())
                                                                .on_click(cx.listener(
                                                                    move |this, _, _, cx| {
                                                                        this.recolor_selected_highlight(
                                                                            c, cx,
                                                                        );
                                                                    },
                                                                ))
                                                            }),
                                                        ),
                                                )
                                                .child(
                                                    div()
                                                        .flex()
                                                        .items_center()
                                                        .gap_1()
                                                        .child(
                                                            Button::new("pop-copy")
                                                                .xsmall()
                                                                .ghost()
                                                                .icon(IconName::Copy)
                                                                .on_click(cx.listener(
                                                                    |this, _, _, cx| {
                                                                        this.copy_selected_highlight(
                                                                            cx,
                                                                        );
                                                                    },
                                                                )),
                                                        )
                                                        .child(
                                                            Button::new("pop-delete")
                                                                .xsmall()
                                                                .danger()
                                                                .label("取消高亮")
                                                                .on_click(cx.listener(
                                                                    |this, _, _, cx| {
                                                                        this.delete_selected_highlight(
                                                                            cx,
                                                                        );
                                                                    },
                                                                )),
                                                        )
                                                        .child(
                                                            Button::new("pop-close")
                                                                .xsmall()
                                                                .ghost()
                                                                .icon(IconName::Close)
                                                                .on_click(cx.listener(
                                                                    |this, _, _, cx| {
                                                                        this.selected_highlight_id =
                                                                            None;
                                                                        cx.notify();
                                                                    },
                                                                )),
                                                        ),
                                                ),
                                        )
                                        .child(
                                            div()
                                                .text_xs()
                                                .text_color(muted_fg)
                                                .child(format!("P{} · \"{preview}{ellipsis}\"", hl.page_idx + 1)),
                                        )
                                        .child(
                                            div()
                                                .flex()
                                                .items_center()
                                                .gap_2()
                                                .child(
                                                    div()
                                                        .flex_1()
                                                        .child(Input::new(&self.hl_note_input).xsmall()),
                                                )
                                                .child(
                                                    Button::new("pop-save-note")
                                                        .xsmall()
                                                        .primary()
                                                        .label("保存注释")
                                                        .on_click(cx.listener(|this, _, _, cx| {
                                                            this.save_selected_highlight_note(cx);
                                                        })),
                                                ),
                                        ),
                                ),
                        )
                    }),
            )
    }
}

fn overlay_box(rect: NormRect, fill: gpui_kit::Hsla, stroke: gpui_kit::Hsla) -> gpui_kit::Div {
    div()
        .absolute()
        .left(relative(rect.x))
        .top(relative(rect.y))
        .w(relative(rect.w.max(0.01)))
        .h(relative(rect.h.max(0.014)))
        .bg(fill)
        .border_1()
        .border_color(stroke)
        .rounded(px(2.0))
}

fn highlight_rgba(color: HighlightColor, emphasized: bool) -> (gpui_kit::Hsla, gpui_kit::Hsla) {
    let fill_a = if emphasized { 0.44 } else { 0.30 };
    let stroke_a = if emphasized { 0.96 } else { 0.70 };
    match color {
        HighlightColor::Amber => (
            hsla(44.0 / 360.0, 0.96, 0.56, fill_a),
            hsla(36.0 / 360.0, 0.90, 0.44, stroke_a),
        ),
        HighlightColor::Sage => (
            hsla(142.0 / 360.0, 0.58, 0.50, fill_a),
            hsla(142.0 / 360.0, 0.52, 0.38, stroke_a),
        ),
        HighlightColor::Sky => (
            hsla(204.0 / 360.0, 0.88, 0.58, fill_a),
            hsla(204.0 / 360.0, 0.80, 0.44, stroke_a),
        ),
        HighlightColor::Rose => (
            hsla(346.0 / 360.0, 0.86, 0.64, fill_a),
            hsla(346.0 / 360.0, 0.78, 0.48, stroke_a),
        ),
    }
}

fn compute_visible_window(
    dims: &[(f32, f32)],
    zoom: f32,
    scroll_y: f32,
    viewport_h: f32,
    margin: usize,
) -> (usize, usize, usize) {
    if dims.is_empty() {
        return (0, 0, 0);
    }
    let vh = if viewport_h > 1.0 { viewport_h } else { 860.0 };
    let top = scroll_y.max(0.0);
    let bottom = top + vh;
    let center_y = top + vh * 0.42;

    let mut y = SCROLL_PAD_Y;
    let mut first_vis: Option<usize> = None;
    let mut last_vis = 0usize;
    let mut center_page = 0usize;

    for (i, (_, pt_h)) in dims.iter().enumerate() {
        let p_top = y;
        let p_bot = y + pt_h * zoom;
        if p_bot >= top && p_top <= bottom {
            first_vis.get_or_insert(i);
            last_vis = i;
        }
        if center_y >= p_top && center_y <= p_bot + PAGE_GAP {
            center_page = i;
        }
        y = p_bot + PAGE_GAP;
    }

    let first = first_vis.unwrap_or(0);
    let last = last_vis.max(first);
    if y > 0.0 && center_y > y {
        center_page = dims.len() - 1;
    }
    let keep_start = first.saturating_sub(margin);
    let keep_end = (last + margin).min(dims.len() - 1);
    (keep_start, keep_end, center_page.min(dims.len() - 1))
}
