//! Native GPUI GPU-accelerated PDF viewer entity backed by `pdf_engine` (`hayro 0.10`).

use std::collections::HashMap;
use std::sync::Arc;

use gpui_kit::component::scroll::ScrollableElement as _;
use gpui_kit::component::button::{Button, ButtonVariants as _};
use gpui_kit::component::input::{Input, InputEvent, InputState};
use gpui_kit::component::{ActiveTheme as _, IconName, Sizable as _};
use gpui_kit::prelude::FluentBuilder as _;
use gpui_kit::{
    AppContext as _, Context, Entity, EventEmitter, FontWeight, IntoElement,
    ParentElement as _, Render, RenderImage, Styled as _, Subscription, Task, Window, div, hsla,
    img, px, relative,
};

use crate::pdf_engine::{NormRect, PageText, PdfDocument, extract_page_text, render_page_bgra};

const MAX_CACHED_PAGES: usize = 5;

#[derive(Clone, Debug)]
pub enum PdfViewEvent {
    AttachRequested(String),
}

pub struct LoadPdfRequest {
    pub paper_id: String,
    pub title: String,
    pub pdf_path: Option<String>,
    pub bytes: Vec<u8>,
    pub target_page_1based: Option<usize>,
    pub highlight_quote: Option<String>,
}

pub struct PdfReaderView {
    paper_id: Option<String>,
    paper_title: String,
    pdf_path: Option<String>,
    doc: Option<Arc<PdfDocument>>,
    page_idx: usize,
    zoom: f32,
    rendered_pages: HashMap<usize, Arc<RenderImage>>,
    rendered_scale: f32,
    text_cache: HashMap<usize, PageText>,
    highlight_query: String,
    highlight_rects: Vec<NormRect>,
    loading: bool,
    error: Option<String>,
    search_input: Entity<InputState>,
    _search_sub: Subscription,
    _render_task: Option<Task<()>>,
}

impl EventEmitter<PdfViewEvent> for PdfReaderView {}

impl PdfReaderView {
    pub fn new(window: &mut Window, cx: &mut Context<Self>) -> Self {
        let search_input =
            cx.new(|cx| InputState::new(window, cx).placeholder("页内搜索 / 证据高亮..."));
        let _search_sub =
            cx.subscribe_in(&search_input, window, |this, input, event, window, cx| {
                match event {
                    InputEvent::Change | InputEvent::PressEnter { .. } => {
                        let q = input.read(cx).value().to_string();
                        this.apply_highlight_query(q, window, cx);
                    }
                    _ => {}
                }
            });

        Self {
            paper_id: None,
            paper_title: String::new(),
            pdf_path: None,
            doc: None,
            page_idx: 0,
            zoom: 1.15,
            rendered_pages: HashMap::new(),
            rendered_scale: 0.0,
            text_cache: HashMap::new(),
            highlight_query: String::new(),
            highlight_rects: Vec::new(),
            loading: false,
            error: None,
            search_input,
            _search_sub,
            _render_task: None,
        }
    }

    pub fn clear(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.drop_all_textures(window);
        self.paper_id = None;
        self.paper_title.clear();
        self.pdf_path = None;
        self.doc = None;
        self.page_idx = 0;
        self.text_cache.clear();
        self.highlight_query.clear();
        self.highlight_rects.clear();
        self.loading = false;
        self.error = None;
        self._render_task = None;
        self.search_input.update(cx, |s, cx| s.set_value("", window, cx));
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
        } = req;
        let same_doc = self.paper_id.as_deref() == Some(&paper_id)
            && self.pdf_path == pdf_path
            && self.doc.is_some();

        if same_doc {
            if let Some(p1) = target_page_1based {
                let count = self.doc.as_ref().map_or(1, |d| d.page_count().max(1));
                self.page_idx = p1.saturating_sub(1).min(count - 1);
            }
            if let Some(q) = highlight_quote {
                self.search_input
                    .update(cx, |s, cx| s.set_value(q.clone(), window, cx));
                self.highlight_query = q;
            }
            self.schedule_page_work(window, cx);
            return;
        }

        self.drop_all_textures(window);
        self.paper_id = Some(paper_id);
        self.paper_title = title;
        self.pdf_path = pdf_path;
        self.doc = None;
        self.text_cache.clear();
        self.highlight_rects.clear();
        self.error = None;
        self.loading = true;

        let target_idx = target_page_1based.unwrap_or(1).saturating_sub(1);
        self.page_idx = target_idx;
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

        let scale = self.effective_render_scale(window);
        let task = cx.spawn_in(window, async move |this, cx| {
            let parsed = cx
                .background_executor()
                .spawn(async move { PdfDocument::from_bytes(bytes).map(Arc::new) })
                .await;

            let _ = this.update_in(cx, |view, window, cx| match parsed {
                Ok(doc) => {
                    let count = doc.page_count().max(1);
                    view.page_idx = view.page_idx.min(count - 1);
                    view.doc = Some(doc);
                    view.rendered_scale = scale;
                    view.loading = false;
                    view.schedule_page_work(window, cx);
                }
                Err(err) => {
                    view.loading = false;
                    view.error = Some(err);
                    cx.notify();
                }
            });
        });
        self._render_task = Some(task);
    }

    pub fn jump_to_page_and_highlight(
        &mut self,
        page_1based: usize,
        quote: &str,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        if let Some(doc) = &self.doc {
            let count = doc.page_count().max(1);
            self.page_idx = page_1based.saturating_sub(1).min(count - 1);
            self.highlight_query = quote.to_string();
            self.search_input
                .update(cx, |s, cx| s.set_value(quote.to_string(), window, cx));
            self.schedule_page_work(window, cx);
        }
    }

    fn apply_highlight_query(
        &mut self,
        query: String,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        self.highlight_query = query;
        if let Some(text) = self.text_cache.get(&self.page_idx) {
            self.highlight_rects = text.find_matches(&self.highlight_query);
            cx.notify();
        } else if self.doc.is_some() {
            self.schedule_page_work(window, cx);
        }
    }

    fn effective_render_scale(&self, window: &Window) -> f32 {
        (self.zoom * window.scale_factor()).clamp(0.75, 3.0)
    }

    fn drop_all_textures(&mut self, window: &mut Window) {
        for (_, image) in self.rendered_pages.drain() {
            let _ = window.drop_image(image);
        }
    }

    fn evict_distant_pages(&mut self, window: &mut Window) {
        if self.rendered_pages.len() <= MAX_CACHED_PAGES {
            return;
        }
        let current = self.page_idx;
        let mut keys: Vec<usize> = self.rendered_pages.keys().copied().collect();
        keys.sort_by_key(|k| std::cmp::Reverse(k.abs_diff(current)));
        while self.rendered_pages.len() > MAX_CACHED_PAGES {
            if let Some(evict) = keys.pop()
                && let Some(img) = self.rendered_pages.remove(&evict)
            {
                let _ = window.drop_image(img);
            } else {
                break;
            }
        }
    }

    fn schedule_page_work(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let Some(doc) = self.doc.clone() else {
            return;
        };
        let scale = self.effective_render_scale(window);
        if (self.rendered_scale - scale).abs() > 0.05 {
            self.drop_all_textures(window);
            self.rendered_scale = scale;
        }

        let idx = self.page_idx;
        let need_render = !self.rendered_pages.contains_key(&idx);
        let need_text = !self.text_cache.contains_key(&idx);

        if let Some(text) = self.text_cache.get(&idx) {
            self.highlight_rects = text.find_matches(&self.highlight_query);
        } else {
            self.highlight_rects.clear();
        }

        if !need_render && !need_text {
            cx.notify();
            return;
        }

        self.loading = need_render;
        cx.notify();

        let task = cx.spawn_in(window, async move |this, cx| {
            let result = cx
                .background_executor()
                .spawn(async move {
                    let rendered = if need_render {
                        Some(render_page_bgra(&doc, idx, scale).and_then(|r| r.into_render_image()))
                    } else {
                        None
                    };
                    let text = if need_text {
                        extract_page_text(&doc, idx)
                    } else {
                        None
                    };
                    (rendered, text)
                })
                .await;

            let _ = this.update_in(cx, |view, window, cx| {
                if view.page_idx != idx {
                    view.loading = false;
                    cx.notify();
                    return;
                }
                view.loading = false;
                if let (Some(img_res), _) = &result {
                    match img_res {
                        Ok(image) => {
                            view.rendered_pages.insert(idx, Arc::clone(image));
                            view.evict_distant_pages(window);
                            view.error = None;
                        }
                        Err(err) => {
                            view.error = Some(err.clone());
                        }
                    }
                }
                if let (_, Some(page_text)) = result {
                    view.highlight_rects = page_text.find_matches(&view.highlight_query);
                    view.text_cache.insert(idx, page_text);
                }
                cx.notify();
            });
        });
        self._render_task = Some(task);
    }

    fn step_page(&mut self, delta: isize, window: &mut Window, cx: &mut Context<Self>) {
        let Some(doc) = &self.doc else {
            return;
        };
        let count = doc.page_count().max(1);
        let next = if delta < 0 {
            self.page_idx.saturating_sub(delta.unsigned_abs())
        } else {
            (self.page_idx + delta as usize).min(count - 1)
        };
        if next != self.page_idx {
            self.page_idx = next;
            self.schedule_page_work(window, cx);
        }
    }

    fn adjust_zoom(&mut self, next_zoom: f32, window: &mut Window, cx: &mut Context<Self>) {
        let clamped = next_zoom.clamp(0.7, 2.2);
        if (clamped - self.zoom).abs() > 0.02 {
            self.zoom = clamped;
            self.schedule_page_work(window, cx);
        }
    }
}

impl Render for PdfReaderView {
    fn render(&mut self, _window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let total_pages = self.doc.as_ref().map_or(0, |d| d.page_count());
        let current_page_num = if total_pages == 0 { 0 } else { self.page_idx + 1 };
        let (pt_w, pt_h) = self
            .doc
            .as_ref()
            .and_then(|d| d.page_dims(self.page_idx))
            .unwrap_or((612.0, 792.0));
        let disp_w = pt_w * self.zoom;
        let disp_h = pt_h * self.zoom;

        let border = cx.theme().border;
        let muted_fg = cx.theme().muted_foreground;
        let fg = cx.theme().foreground;
        let canvas_bg = if cx.theme().is_dark() {
            hsla(36.0 / 360.0, 0.08, 0.11, 1.0)
        } else {
            hsla(40.0 / 360.0, 0.28, 0.93, 1.0)
        };
        let bar_bg = cx.theme().secondary;

        let paper_id_for_attach = self.paper_id.clone();

        div()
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
                                    .on_click(cx.listener(|this, _, window, cx| {
                                        this.step_page(-1, window, cx);
                                    })),
                            )
                            .child(
                                div()
                                    .px_2()
                                    .text_xs()
                                    .text_color(fg)
                                    .child(format!("{current_page_num} / {total_pages}")),
                            )
                            .child(
                                Button::new("pdf-next")
                                    .xsmall()
                                    .ghost()
                                    .icon(IconName::ChevronRight)
                                    .on_click(cx.listener(|this, _, window, cx| {
                                        this.step_page(1, window, cx);
                                    })),
                            )
                            .child(
                                Button::new("pdf-zoom-out")
                                    .xsmall()
                                    .ghost()
                                    .icon(IconName::Minus)
                                    .on_click(cx.listener(|this, _, window, cx| {
                                        this.adjust_zoom(this.zoom - 0.15, window, cx);
                                    })),
                            )
                            .child(
                                Button::new("pdf-zoom-reset")
                                    .xsmall()
                                    .ghost()
                                    .label(format!("{:.0}%", self.zoom * 100.0))
                                    .on_click(cx.listener(|this, _, window, cx| {
                                        this.adjust_zoom(1.15, window, cx);
                                    })),
                            )
                            .child(
                                Button::new("pdf-zoom-in")
                                    .xsmall()
                                    .ghost()
                                    .icon(IconName::Plus)
                                    .on_click(cx.listener(|this, _, window, cx| {
                                        this.adjust_zoom(this.zoom + 0.15, window, cx);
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
                            .when(!self.highlight_rects.is_empty(), |d| {
                                d.child(
                                    div()
                                        .px_2()
                                        .py(px(2.0))
                                        .rounded(px(6.0))
                                        .bg(hsla(42.0 / 360.0, 0.88, 0.54, 0.22))
                                        .text_xs()
                                        .text_color(fg)
                                        .child(format!("{} 处命中", self.highlight_rects.len())),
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
            .child(
                div()
                    .flex_1()
                    .bg(canvas_bg)
                    .child(
                        div()
                            .w_full()
                            .min_h_full()
                            .p_4()
                            .flex()
                            .flex_col()
                            .items_center()
                            .gap_3()
                            .when_some(self.error.clone(), |d, err| {
                                d.child(
                                    div()
                                        .p_3()
                                        .rounded(px(8.0))
                                        .bg(cx.theme().danger)
                                        .text_color(cx.theme().danger_foreground)
                                        .text_sm()
                                        .child(err),
                                )
                            })
                            .when(self.loading, |d| {
                                d.child(
                                    div()
                                        .px_3()
                                        .py_1()
                                        .rounded(px(6.0))
                                        .bg(bar_bg)
                                        .text_xs()
                                        .text_color(muted_fg)
                                        .child("正在以纯 Rust (hayro 0.10) 光栅化 PDF 页面..."),
                                )
                            })
                            .when(self.doc.is_none() && !self.loading && self.error.is_none(), |d| {
                                d.child(
                                    div()
                                        .mt_8()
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
                                                .child(
                                                    "点击上方「关联本地 PDF」选择任意本地 .pdf 文件即可原生渲染与页内高亮。示例文献 p01 已默认内置两页演示 PDF。",
                                                ),
                                        ),
                                )
                            })
                            .when_some(self.rendered_pages.get(&self.page_idx).cloned(), |d, image| {
                                let highlights = self.highlight_rects.clone();
                                d.child(
                                    div()
                                        .relative()
                                        .w(px(disp_w))
                                        .h(px(disp_h))
                                        .bg(gpui_kit::white())
                                        .border_1()
                                        .border_color(border)
                                        .shadow_md()
                                        .child(img(image).w_full().h_full())
                                        .children(highlights.into_iter().map(|r| {
                                            div()
                                                .absolute()
                                                .left(relative(r.x))
                                                .top(relative(r.y))
                                                .w(relative(r.w.max(0.01)))
                                                .h(relative(r.h.max(0.015)))
                                                .bg(hsla(44.0 / 360.0, 0.96, 0.56, 0.34))
                                                .border_1()
                                                .border_color(hsla(36.0 / 360.0, 0.92, 0.45, 0.72))
                                                .rounded(px(2.0))
                                        })),
                                )
                            }),
                    )
                    .overflow_scrollbar(),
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
                        "纯 Rust hayro 0.10 原生 GPU 渲染 · 零 WebView · {}",
                        self.pdf_path.as_deref().unwrap_or("未关联 PDF")
                    ))
                    .child(if self.highlight_query.is_empty() {
                        match self.text_cache.get(&self.page_idx) {
                            Some(t) if !t.is_empty() => format!(
                                "已提取可检索文本 ({} 字符) · 点击右侧「页码依据」直达高亮",
                                t.text().chars().count()
                            ),
                            Some(_) => "当前页无内嵌文本层（纯扫描图像）".to_string(),
                            None => "可从右侧点击「页码依据」一键跳转定位".to_string(),
                        }
                    } else {
                        format!("当前高亮: \"{}\"", self.highlight_query)
                    }),
            )
    }
}
