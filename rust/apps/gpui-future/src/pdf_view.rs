//! Continuous-scroll pure-Rust GPUI PDF viewer with lookahead pre-rendering,
//! mouse-drag text selection/copy, and persistent multi-color highlights.

use std::collections::HashMap;
use std::sync::Arc;

use gpui_kit::component::button::{Button, ButtonVariants as _};
use gpui_kit::component::input::{Input, InputEvent, InputState};
use gpui_kit::component::scroll::ScrollableElement as _;
use gpui_kit::component::{ActiveTheme as _, IconName, Sizable as _};
use gpui_kit::prelude::FluentBuilder as _;
use gpui_kit::{
    App, AppContext as _, ClipboardItem, Context, Entity, EventEmitter, FocusHandle, Focusable,
    FontWeight, InteractiveElement as _, IntoElement, KeyDownEvent, MouseButton, MouseDownEvent,
    MouseMoveEvent, MouseUpEvent, ParentElement as _, Pixels, Point, Render, RenderImage,
    ScrollHandle, SharedString, StatefulInteractiveElement as _, Styled as _, Subscription, Task,
    Window, div, hsla, img, px, relative,
};

use crate::controller::{HighlightColor, PdfHighlight, make_highlight};
use crate::pdf_engine::{
    NormPoint, NormRect, PageText, PdfDocument, TextSelection, extract_page_text, render_page_bgra,
};

const LOOKAHEAD_MARGIN: usize = 2;
const PAGE_GAP: f32 = 16.0;
const SCROLL_PAD_Y: f32 = 16.0;

#[derive(Clone, Debug)]
pub enum PdfViewEvent {
    AttachRequested(String),
    CurrentPageChanged(usize),
    HighlightCreated(PdfHighlight),
    AppendQuoteToNote { page_1based: usize, quote: String },
    CopiedText(String),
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

    loading: bool,
    error: Option<String>,

    scroll: ScrollHandle,
    focus: FocusHandle,
    search_input: Entity<InputState>,
    _search_sub: Subscription,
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
        let search_input =
            cx.new(|cx| InputState::new(window, cx).placeholder("页内搜索 / 证据定位..."));
        let _search_sub =
            cx.subscribe_in(&search_input, window, |this, input, event, _window, cx| {
                if matches!(event, InputEvent::Change | InputEvent::PressEnter { .. }) {
                    this.highlight_query = input.read(cx).value().to_string();
                    cx.notify();
                }
            });

        Self {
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
            loading: false,
            error: None,
            scroll: ScrollHandle::new(),
            focus: cx.focus_handle(),
            search_input,
            _search_sub,
            _load_task: None,
        }
    }

    pub fn page_count(&self) -> usize {
        self.dims.len()
    }

    pub fn page_paragraphs(&self, page_idx: usize) -> Option<Vec<String>> {
        self.text_cache.get(&page_idx).map(PageText::paragraphs)
    }

    pub fn set_highlights(&mut self, highlights: Vec<PdfHighlight>, cx: &mut Context<Self>) {
        self.highlights = highlights;
        cx.notify();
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
        self.loading = false;
        self.error = None;
        self._load_task = None;
        self.search_input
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
        self.paper_id = Some(paper_id);
        self.paper_title = title;
        self.pdf_path = pdf_path;
        self.doc = None;
        self.dims.clear();
        self.text_cache.clear();
        self.drag_sel = None;
        self.active_sel = None;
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

        let task = cx.spawn_in(window, async move |this, cx| {
            let parsed = cx
                .background_executor()
                .spawn(async move {
                    let doc = Arc::new(PdfDocument::from_bytes(bytes)?);
                    let mut dims = Vec::with_capacity(doc.page_count());
                    for i in 0..doc.page_count() {
                        dims.push(doc.page_dims(i).unwrap_or((612.0, 792.0)));
                    }
                    Ok::<_, String>((doc, dims))
                })
                .await;

            let _ = this.update_in(cx, |view, window, cx| match parsed {
                Ok((doc, dims)) => {
                    let count = dims.len().max(1);
                    let target = initial_target.min(count - 1);
                    view.dims = dims;
                    view.doc = Some(doc);
                    view.loading = false;
                    view.current_page = target;
                    view.scroll.scroll_to_top_of_item(target);
                    view.sync_visible_pages(window, cx);
                    view.emit_page_changed(target, cx);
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
        self.scroll.scroll_to_top_of_item(target);
        self.emit_page_changed(target, cx);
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

    pub fn jump_to_page_and_highlight(
        &mut self,
        page_1based: usize,
        quote: &str,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        if self.dims.is_empty() {
            return;
        }
        let target = page_1based.saturating_sub(1).min(self.dims.len() - 1);
        self.highlight_query = quote.to_string();
        self.search_input
            .update(cx, |s, cx| s.set_value(quote.to_string(), window, cx));
        self.scroll_to_page(target, cx);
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
        let (keep_start, keep_end, center_page) =
            compute_visible_window(&self.dims, self.zoom, scroll_y, vp_h, LOOKAHEAD_MARGIN);

        if center_page != self.current_page {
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
            if h > 1.0 && w > 1.0 && probe_y >= top && probe_y <= top + h {
                return Some((
                    i,
                    NormPoint {
                        x: ((probe_x - left) / w).clamp(0.0, 1.0),
                        y: ((probe_y - top) / h).clamp(0.0, 1.0),
                    },
                ));
            }
        }
        None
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
        let active_sel_banner = self.active_sel.as_ref().map(|(pg, s)| (*pg, s.quote.clone()));

        div()
            .id("pdf-reader-root")
            .track_focus(&self.focus)
            .on_key_down(cx.listener(|this, ev: &KeyDownEvent, _window, cx| {
                let key = ev.keystroke.key.as_str();
                if ev.keystroke.modifiers.control && key.eq_ignore_ascii_case("c") {
                    this.copy_active_selection(cx);
                } else if key == "escape" {
                    this.drag_sel = None;
                    this.active_sel = None;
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
                                Button::new("pdf-prev")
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
                                Button::new("pdf-next")
                                    .xsmall()
                                    .ghost()
                                    .icon(IconName::ChevronRight)
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        if !this.dims.is_empty() {
                                            let next =
                                                (this.current_page + 1).min(this.dims.len() - 1);
                                            this.scroll_to_page(next, cx);
                                        }
                                    })),
                            )
                            .child(
                                Button::new("pdf-zoom-out")
                                    .xsmall()
                                    .ghost()
                                    .icon(IconName::Minus)
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.adjust_zoom(this.zoom - 0.15, cx);
                                    })),
                            )
                            .child(
                                Button::new("pdf-zoom-reset")
                                    .xsmall()
                                    .ghost()
                                    .label(format!("{:.0}%", self.zoom * 100.0))
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.adjust_zoom(1.15, cx);
                                    })),
                            )
                            .child(
                                Button::new("pdf-zoom-in")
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
                            .child(
                                div()
                                    .w(px(190.0))
                                    .child(Input::new(&self.search_input).cleanable(true).xsmall()),
                            )
                            .when(total_search_hits > 0, |d| {
                                d.child(
                                    div()
                                        .px_2()
                                        .py(px(2.0))
                                        .rounded(px(6.0))
                                        .bg(hsla(36.0 / 360.0, 0.92, 0.54, 0.22))
                                        .text_xs()
                                        .text_color(fg)
                                        .child(format!("{total_search_hits} 处命中")),
                                )
                            })
                            .when_some(paper_id_for_attach, |d, pid| {
                                d.child(
                                    Button::new("pdf-attach")
                                        .xsmall()
                                        .outline()
                                        .icon(IconName::FolderOpen)
                                        .label("关联本地 PDF")
                                        .on_click(cx.listener(move |_, _, _, cx| {
                                            cx.emit(PdfViewEvent::AttachRequested(pid.clone()));
                                        })),
                                )
                            }),
                    ),
            )
            .when_some(active_sel_banner, |d, (pg, quote)| {
                let preview: String = quote.chars().take(46).collect();
                let suffix = if quote.chars().count() > 46 { "…" } else { "" };
                d.child(
                    div()
                        .px_3()
                        .py_1()
                        .bg(cx.theme().background)
                        .border_b_1()
                        .border_color(border)
                        .flex()
                        .flex_wrap()
                        .items_center()
                        .justify_between()
                        .gap_2()
                        .child(
                            div()
                                .text_xs()
                                .text_color(fg)
                                .child(format!("已选中 P{} · \"{preview}{suffix}\"", pg + 1)),
                        )
                        .child(
                            div()
                                .flex()
                                .flex_wrap()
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
                                .child(
                                    Button::new("sel-hl-amber")
                                        .xsmall()
                                        .outline()
                                        .label("黄高亮")
                                        .on_click(cx.listener(|this, _, _, cx| {
                                            this.highlight_active_selection(
                                                HighlightColor::Amber,
                                                cx,
                                            );
                                        })),
                                )
                                .child(
                                    Button::new("sel-hl-sage")
                                        .xsmall()
                                        .outline()
                                        .label("绿高亮")
                                        .on_click(cx.listener(|this, _, _, cx| {
                                            this.highlight_active_selection(
                                                HighlightColor::Sage,
                                                cx,
                                            );
                                        })),
                                )
                                .child(
                                    Button::new("sel-hl-sky")
                                        .xsmall()
                                        .outline()
                                        .label("蓝高亮")
                                        .on_click(cx.listener(|this, _, _, cx| {
                                            this.highlight_active_selection(
                                                HighlightColor::Sky,
                                                cx,
                                            );
                                        })),
                                )
                                .child(
                                    Button::new("sel-hl-rose")
                                        .xsmall()
                                        .outline()
                                        .label("粉高亮")
                                        .on_click(cx.listener(|this, _, _, cx| {
                                            this.highlight_active_selection(
                                                HighlightColor::Rose,
                                                cx,
                                            );
                                        })),
                                )
                                .child(
                                    Button::new("sel-note")
                                        .xsmall()
                                        .outline()
                                        .icon(IconName::FileText)
                                        .label("引用到笔记")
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
                                .child("正在加载并解析 PDF 页面结构...")
                                .into_any_element()
                        } else {
                            div()
                                .p_6()
                                .max_w(px(420.0))
                                .rounded(px(10.0))
                                .bg(cx.theme().background)
                                .border_1()
                                .border_color(border)
                                .flex()
                                .flex_col()
                                .gap_2()
                                .child(
                                    div()
                                        .text_sm()
                                        .font_weight(FontWeight::SEMIBOLD)
                                        .text_color(fg)
                                        .child("该文献尚未关联本地 PDF"),
                                )
                                .child(
                                    div()
                                        .text_xs()
                                        .text_color(muted_fg)
                                        .child("点击上方「关联本地 PDF」选择任意 .pdf 文件，支持上下连续滚动、后台预渲染、鼠标拖选复制与多色高亮。"),
                                )
                                .into_any_element()
                        })
                    })
                    .when(self.doc.is_some(), |d| {
                        d.child(
                            div()
                                .id("pdf-pages-scroll")
                                .size_full()
                                .overflow_scroll()
                                .track_scroll(&self.scroll)
                                .on_mouse_down(
                                    MouseButton::Left,
                                    cx.listener(|this, ev: &MouseDownEvent, window, cx| {
                                        window.focus(&this.focus, cx);
                                        this.active_sel = None;
                                        if let Some((pg, norm)) = this.point_to_page(ev.position) {
                                            this.drag_sel = Some((pg, norm, norm));
                                        }
                                        cx.notify();
                                    }),
                                )
                                .on_mouse_move(cx.listener(
                                    |this, ev: &MouseMoveEvent, _window, cx| {
                                        if ev.pressed_button != Some(MouseButton::Left) {
                                            return;
                                        }
                                        let Some((drag_pg, start, _)) = this.drag_sel else {
                                            return;
                                        };
                                        let Some((hit_pg, norm)) = this.point_to_page(ev.position)
                                        else {
                                            return;
                                        };
                                        if hit_pg == drag_pg {
                                            this.drag_sel = Some((drag_pg, start, norm));
                                            cx.notify();
                                        }
                                    },
                                ))
                                .on_mouse_up(
                                    MouseButton::Left,
                                    cx.listener(|this, ev: &MouseUpEvent, _window, cx| {
                                        let Some((pg, a, mut b)) = this.drag_sel.take() else {
                                            return;
                                        };
                                        if let Some((hit_pg, end)) = this.point_to_page(ev.position)
                                            && hit_pg == pg
                                        {
                                            b = end;
                                        }
                                        let moved = (a.x - b.x).abs() > 0.005
                                            || (a.y - b.y).abs() > 0.006;
                                        if moved
                                            && let Some(pt) = this.text_cache.get(&pg)
                                            && let Some(sel) = pt.select(a, b)
                                        {
                                            this.active_sel = Some((pg, sel));
                                        }
                                        cx.notify();
                                    }),
                                )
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

                                    let user_hls: Vec<(HighlightColor, Vec<NormRect>)> =
                                        match page_text {
                                            Some(pt) => self
                                                .highlights
                                                .iter()
                                                .filter(|h| h.page_idx == i)
                                                .filter_map(|h| {
                                                    let rects = pt.locate(&h.quote, h.occurrence);
                                                    (!rects.is_empty()).then_some((h.color, rects))
                                                })
                                                .collect(),
                                            None => Vec::new(),
                                        };

                                    let search_rects: Vec<NormRect> =
                                        if !self.highlight_query.trim().is_empty() {
                                            page_text
                                                .map(|pt| pt.find_matches(&self.highlight_query))
                                                .unwrap_or_default()
                                        } else {
                                            Vec::new()
                                        };

                                    let sel_rects: Vec<NormRect> = if let Some((pg, sel)) =
                                        &self.active_sel
                                        && *pg == i
                                    {
                                        sel.rects.clone()
                                    } else {
                                        self.drag_preview_rects(i)
                                    };

                                    div()
                                        .id(SharedString::from(format!("pdf-page-{i}")))
                                        .relative()
                                        .flex_shrink_0()
                                        .w(px(disp_w))
                                        .h(px(disp_h))
                                        .bg(gpui_kit::white())
                                        .border_1()
                                        .border_color(border)
                                        .shadow_md()
                                        .when_some(
                                            self.rendered_pages.get(&i).map(|(_, img)| Arc::clone(img)),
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
                                                        .child(format!("第 {} 页预渲染中...", i + 1)),
                                                )
                                        })
                                        .children(user_hls.into_iter().flat_map(|(color, rects)| {
                                            let (fill, stroke) = highlight_rgba(color);
                                            rects.into_iter().map(move |r| {
                                                overlay_box(r, fill, stroke)
                                            })
                                        }))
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
                                                .bg(hsla(36.0 / 360.0, 0.20, 0.14, 0.65))
                                                .text_xs()
                                                .text_color(gpui_kit::white())
                                                .child(format!("P{}", i + 1)),
                                        )
                                }))
                                .vertical_scrollbar(&self.scroll),
                        )
                    }),
            )
            .child(
                div()
                    .px_3()
                    .py_1()
                    .bg(bar_bg)
                    .border_t_1()
                    .border_color(border)
                    .flex()
                    .items_center()
                    .justify_between()
                    .text_xs()
                    .text_color(muted_fg)
                    .child(format!(
                        "连续滚动 · 后台提前 ±{LOOKAHEAD_MARGIN} 页预渲染 · 已缓存 {}/{} 页 · {}",
                        self.rendered_pages.len(),
                        total_pages,
                        self.pdf_path.as_deref().unwrap_or("未关联 PDF")
                    ))
                    .child(if self.drag_sel.is_some() || self.active_sel.is_some() {
                        "拖选文字后可点上方「复制 / 高亮 / 引用到笔记」，或按 Ctrl+C 复制".to_string()
                    } else if let Some(t) = self.text_cache.get(&self.current_page) {
                        if t.is_empty() {
                            "当前页无内嵌文本层（纯扫描图像）".to_string()
                        } else {
                            format!(
                                "P{} 可拖拽划词 ({} 字符) · Ctrl+C 复制 · 已存 {} 条高亮",
                                self.current_page + 1,
                                t.text().chars().count(),
                                self.highlights.len()
                            )
                        }
                    } else {
                        "鼠标左键拖拽可划词选区与持久化高亮".to_string()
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

fn highlight_rgba(color: HighlightColor) -> (gpui_kit::Hsla, gpui_kit::Hsla) {
    match color {
        HighlightColor::Amber => (
            hsla(44.0 / 360.0, 0.96, 0.56, 0.34),
            hsla(36.0 / 360.0, 0.90, 0.44, 0.72),
        ),
        HighlightColor::Sage => (
            hsla(142.0 / 360.0, 0.58, 0.50, 0.30),
            hsla(142.0 / 360.0, 0.52, 0.38, 0.70),
        ),
        HighlightColor::Sky => (
            hsla(204.0 / 360.0, 0.88, 0.58, 0.30),
            hsla(204.0 / 360.0, 0.80, 0.44, 0.70),
        ),
        HighlightColor::Rose => (
            hsla(346.0 / 360.0, 0.86, 0.64, 0.30),
            hsla(346.0 / 360.0, 0.78, 0.48, 0.70),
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
