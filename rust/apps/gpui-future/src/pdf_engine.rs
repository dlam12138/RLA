//! Pure-Rust PDF rasterizer & text/highlight extractor powered by `hayro 0.10`.
//!
//! Combines Route 1A's pure-Rust `hayro` rendering + normalized `(0..1)` glyph
//! text layer (for in-PDF search & quote-anchored evidence highlights) without
//! any C/C++ native `.dll` or WebView runtime.

use std::path::Path;
use std::sync::{Arc, OnceLock};

use gpui_kit::RenderImage;
use hayro::hayro_interpret::font::{FontData, FontQuery, Glyph};
use hayro::hayro_interpret::hayro_cmap::{BfString, CidFamily};
use hayro::hayro_interpret::util::TransformExt;
use hayro::hayro_interpret::{
    BlendMode, ClipPath, Context, Device, DrawMode, DrawProps, Image as PdfImage,
    ImageDrawProps, InterpreterCache, InterpreterSettings, SoftMask, font::GlyphRun,
    interpret_page,
};
use hayro::hayro_syntax::Pdf;
use hayro::kurbo::{BezPath, Point, Rect, Shape};
use hayro::{RenderSettings, render_pdf};
use image::{Frame, RgbaImage};

fn windows_cjk_font() -> Option<&'static FontData> {
    static CJK_FONT: OnceLock<Option<FontData>> = OnceLock::new();
    CJK_FONT
        .get_or_init(|| {
            let candidates = [
                r"C:\Windows\Fonts\msyh.ttc",
                r"C:\Windows\Fonts\simsun.ttc",
                r"C:\Windows\Fonts\simhei.ttf",
            ];
            for candidate in candidates {
                if let Ok(bytes) = std::fs::read(Path::new(candidate)) {
                    let data: FontData = Arc::new(bytes);
                    return Some(data);
                }
            }
            None
        })
        .as_ref()
}

fn build_interpreter_settings() -> InterpreterSettings {
    InterpreterSettings {
        font_resolver: Arc::new(|query| match query {
            FontQuery::Standard(s) => Some(s.get_font_data()),
            FontQuery::Fallback(f) => {
                if let Some(cc) = &f.character_collection
                    && matches!(cc.family, CidFamily::AdobeGB1 | CidFamily::AdobeCNS1)
                    && let Some(data) = windows_cjk_font()
                {
                    return Some((Arc::clone(data), 0));
                }
                Some(f.pick_standard_font().get_font_data())
            }
        }),
        ..Default::default()
    }
}

/// Normalized `(0.0..=1.0)` page point with top-left origin.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct NormPoint {
    pub x: f32,
    pub y: f32,
}

/// Resolved drag selection on a single PDF page.
#[derive(Clone, Debug, PartialEq)]
pub struct TextSelection {
    pub quote: String,
    pub copy_text: String,
    pub occurrence: usize,
    pub rects: Vec<NormRect>,
}

/// Normalized `(0.0..=1.0)` page rectangle with top-left origin.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct NormRect {
    pub x: f32,
    pub y: f32,
    pub w: f32,
    pub h: f32,
}

impl NormRect {
    fn right(&self) -> f32 {
        self.x + self.w
    }

    fn bottom(&self) -> f32 {
        self.y + self.h
    }

    fn center_y(&self) -> f32 {
        self.y + self.h * 0.5
    }
}

/// Thread-safe handle to a parsed PDF document.
pub struct PdfDocument {
    pdf: Arc<Pdf>,
}

impl PdfDocument {
    pub fn from_bytes(bytes: Vec<u8>) -> Result<Self, String> {
        let pdf = Pdf::new(Arc::new(bytes))
            .map_err(|err| format!("failed to parse PDF with hayro: {err:?}"))?;
        Ok(Self { pdf: Arc::new(pdf) })
    }

    pub fn page_count(&self) -> usize {
        self.pdf.pages().len()
    }

    /// Returns `(width, height)` of `page_idx` in PDF points.
    pub fn page_dims(&self, page_idx: usize) -> Option<(f32, f32)> {
        self.pdf
            .pages()
            .get(page_idx)
            .map(|p| p.render_dimensions())
    }
}

/// Rasterized CPU page buffer in premultiplied BGRA order expected by `gpui::RenderImage`.
#[derive(Clone, Debug)]
pub struct RenderedPage {
    pub width: u32,
    pub height: u32,
    pub bgra: Vec<u8>,
}

impl RenderedPage {
    pub fn into_render_image(self) -> Result<Arc<RenderImage>, String> {
        let img = RgbaImage::from_raw(self.width, self.height, self.bgra)
            .ok_or_else(|| "invalid BGRA pixel buffer dimensions".to_string())?;
        Ok(Arc::new(RenderImage::new(vec![Frame::new(img)])))
    }
}

/// Rasterizes a single 0-based page to an opaque white-backed BGRA buffer.
pub fn render_page_bgra(
    doc: &PdfDocument,
    page_idx: usize,
    scale: f32,
) -> Result<RenderedPage, String> {
    if page_idx >= doc.page_count() {
        return Err(format!(
            "page index {page_idx} out of range ({})",
            doc.page_count()
        ));
    }
    let scale = scale.clamp(0.4, 3.0);
    let pixmaps = render_pdf(
        &doc.pdf,
        scale,
        build_interpreter_settings(),
        &RenderSettings::default(),
        Some(page_idx..=page_idx),
    )
    .ok_or_else(|| format!("hayro failed rendering page {page_idx}"))?;

    let pixmap = pixmaps
        .into_iter()
        .next()
        .ok_or_else(|| format!("no rendered pixmap returned for page {page_idx}"))?;

    let width = u32::from(pixmap.width());
    let height = u32::from(pixmap.height());
    let src = pixmap.data_as_u8_slice();

    // Composite premultiplied RGBA8 over opaque white and swap RGBA -> BGRA for GPUI RenderImage.
    let mut bgra = vec![0u8; src.len()];
    for (out, px) in bgra
        .as_chunks_mut::<4>()
        .0
        .iter_mut()
        .zip(src.as_chunks::<4>().0.iter())
    {
        let add = 255u8.saturating_sub(px[3]);
        out[0] = px[2].saturating_add(add);
        out[1] = px[1].saturating_add(add);
        out[2] = px[0].saturating_add(add);
        out[3] = 255;
    }

    Ok(RenderedPage {
        width,
        height,
        bgra,
    })
}

#[derive(Clone, Debug)]
struct GlyphCell {
    text: String,
    rect: NormRect,
}

struct TextCollector {
    runs: Vec<GlyphCell>,
    page_w: f32,
    page_h: f32,
}

impl<'a> Device<'a> for TextCollector {
    fn draw_path(&mut self, _: &BezPath, _: DrawProps<'a>, _: &DrawMode) {}

    fn push_clip_path(&mut self, _: &ClipPath) {}

    fn push_transparency_group(
        &mut self,
        _: f32,
        _: Option<SoftMask<'a>>,
        _: BlendMode,
        _: bool,
        _: bool,
    ) {
    }

    fn draw_glyph_run(
        &mut self,
        glyph_run: &GlyphRun<'_, 'a>,
        props: DrawProps<'a>,
        _: &DrawMode,
    ) {
        for glyph in glyph_run.glyphs() {
            self.push_glyph(glyph, props.transform * glyph.transform());
        }
    }

    fn draw_image(&mut self, _: PdfImage<'a, '_>, _: ImageDrawProps<'a>) {}

    fn pop_clip(&mut self) {}

    fn pop_transparency_group(&mut self) {}
}

impl TextCollector {
    fn push_glyph(&mut self, glyph: &Glyph<'_>, matrix: hayro::kurbo::Affine) {
        if self.page_w <= 0.0 || self.page_h <= 0.0 {
            return;
        }
        let raw_text = match glyph.as_unicode() {
            Some(BfString::Char(ch)) => ch.to_string(),
            Some(BfString::String(s)) => s,
            None => return,
        };

        let (text, bbox) = if raw_text.chars().all(char::is_whitespace) {
            let pt = matrix.translation();
            (" ".to_string(), Rect::new(pt.x, pt.y - 6.0, pt.x + 2.0, pt.y))
        } else {
            let bbox = match glyph {
                Glyph::Outline(outline_glyph) => {
                    let gb = outline_glyph.outline().bounding_box();
                    let corners = [
                        matrix * Point::new(gb.x0, gb.y0),
                        matrix * Point::new(gb.x1, gb.y0),
                        matrix * Point::new(gb.x1, gb.y1),
                        matrix * Point::new(gb.x0, gb.y1),
                    ];
                    let mut min = corners[0];
                    let mut max = corners[0];
                    for corner in &corners[1..] {
                        min.x = min.x.min(corner.x);
                        min.y = min.y.min(corner.y);
                        max.x = max.x.max(corner.x);
                        max.y = max.y.max(corner.y);
                    }
                    Rect::new(min.x, min.y, max.x, max.y)
                }
                Glyph::Type3(_) => {
                    let pt = matrix.translation();
                    Rect::new(pt.x, pt.y - 8.0, pt.x + 4.0, pt.y)
                }
            };
            (raw_text, bbox)
        };

        let x = (bbox.x0 as f32 / self.page_w).clamp(0.0, 1.0);
        let y = (bbox.y0 as f32 / self.page_h).clamp(0.0, 1.0);
        let max_x = (bbox.x1 as f32 / self.page_w).clamp(x, 1.0);
        let max_y = (bbox.y1 as f32 / self.page_h).clamp(y, 1.0);
        let rect = NormRect {
            x,
            y,
            w: (max_x - x).max(0.004),
            h: (max_y - y).max(0.008),
        };
        self.runs.push(GlyphCell { text, rect });
    }
}

/// Extracted text and normalized glyph geometry for one PDF page.
#[derive(Clone, Debug)]
pub struct PageText {
    runs: Vec<GlyphCell>,
    letters: String,
    owner: Vec<usize>,
}

impl PageText {
    fn from_runs(runs: Vec<GlyphCell>) -> Self {
        let mut letters = String::new();
        let mut owner = Vec::new();
        for (idx, run) in runs.iter().enumerate() {
            for ch in run.text.chars() {
                if ch.is_whitespace() {
                    continue;
                }
                for lc in ch.to_lowercase() {
                    let before = letters.len();
                    letters.push(lc);
                    for _ in before..letters.len() {
                        owner.push(idx);
                    }
                }
            }
        }
        Self {
            runs,
            letters,
            owner,
        }
    }

    pub fn is_empty(&self) -> bool {
        self.runs.is_empty()
    }

    fn normalize_key(query: &str) -> String {
        query
            .chars()
            .filter(|c| !c.is_whitespace())
            .flat_map(|c| c.to_lowercase())
            .collect()
    }

    /// Reconstructs readable page text by inferring gaps and line breaks.
    pub fn text(&self) -> String {
        Self::join_runs(&self.runs, true)
    }

    fn join_runs(runs: &[GlyphCell], newlines: bool) -> String {
        let mut out = String::new();
        let mut prev: Option<&GlyphCell> = None;
        for run in runs {
            if let Some(p) = prev
                && run.text != " "
                && p.text != " "
            {
                let line_h = run.rect.h.max(p.rect.h).max(0.001);
                let new_line = (run.rect.center_y() - p.rect.center_y()).abs() > line_h * 0.65;
                let gap = run.rect.x - p.rect.right() > line_h * 0.45;
                if newlines {
                    if new_line {
                        out.push('\n');
                    } else if gap && !out.ends_with(char::is_whitespace) {
                        out.push(' ');
                    }
                } else if (new_line || gap) && !out.ends_with(char::is_whitespace) {
                    out.push(' ');
                }
            }
            out.push_str(&run.text);
            prev = Some(run);
        }
        out
    }

    /// Segments page text into readable paragraphs split on large vertical gaps.
    pub fn paragraphs(&self) -> Vec<String> {
        let mut paragraphs = Vec::new();
        let mut current = String::new();
        let mut prev: Option<&GlyphCell> = None;

        for run in &self.runs {
            if let Some(p) = prev
                && run.text != " "
                && p.text != " "
            {
                let line_h = run.rect.h.max(p.rect.h).max(0.004);
                let dy = run.rect.center_y() - p.rect.center_y();
                if dy.abs() > line_h * 1.45 {
                    let trimmed = current.split_whitespace().collect::<Vec<_>>().join(" ");
                    if !trimmed.is_empty() {
                        paragraphs.push(trimmed);
                    }
                    current.clear();
                } else if (dy.abs() > line_h * 0.65 || run.rect.x - p.rect.right() > line_h * 0.45)
                    && !current.ends_with(char::is_whitespace)
                {
                    current.push(' ');
                }
            }
            current.push_str(&run.text);
            prev = Some(run);
        }
        let tail = current.split_whitespace().collect::<Vec<_>>().join(" ");
        if !tail.is_empty() {
            paragraphs.push(tail);
        }
        paragraphs
    }

    /// Finds every non-overlapping match of `needle` (whitespace- and case-insensitive)
    /// and merges glyph boxes into one highlight `NormRect` per line.
    pub fn find_matches(&self, needle: &str) -> Vec<NormRect> {
        let key = Self::normalize_key(needle);
        if key.is_empty() {
            return Vec::new();
        }
        let mut rects = Vec::new();
        let mut from = 0;
        while let Some(rel) = self.letters[from..].find(&key) {
            let start = from + rel;
            let end = start + key.len();
            let mut run_ids = self.owner[start..end].to_vec();
            run_ids.dedup();
            rects.extend(self.merge_line_rects(&run_ids));
            from = end;
        }
        rects
    }

    /// Locates the `occurrence`-th (0-based) match of `needle` as one rect per spanned line.
    pub fn locate(&self, needle: &str, occurrence: usize) -> Vec<NormRect> {
        let key = Self::normalize_key(needle);
        if key.is_empty() {
            return Vec::new();
        }
        let mut from = 0;
        let mut hit = None;
        for _ in 0..=occurrence {
            match self.letters[from..].find(&key) {
                Some(rel) => {
                    let start = from + rel;
                    hit = Some(start);
                    from = start + 1;
                }
                None => {
                    hit = None;
                    break;
                }
            }
        }
        let Some(start) = hit else {
            return Vec::new();
        };
        let end = start + key.len();
        let mut run_ids = self.owner[start..end].to_vec();
        run_ids.dedup();
        self.merge_line_rects(&run_ids)
    }

    fn nearest_run(&self, p: NormPoint) -> Option<usize> {
        self.runs
            .iter()
            .enumerate()
            .min_by(|(_, a), (_, b)| dist2(p, a.rect).total_cmp(&dist2(p, b.rect)))
            .map(|(i, _)| i)
    }

    fn occurrence_at(&self, lo: usize, quote: &str) -> usize {
        let key = Self::normalize_key(quote);
        if key.is_empty() {
            return 0;
        }
        let start = self.owner.iter().position(|&r| r == lo).unwrap_or(0);
        self.letters
            .get(..start)
            .map_or(0, |s| s.matches(&key).count())
    }

    /// Resolves a normalized drag between `from` and `to` into copyable text + highlight boxes.
    pub fn select(&self, from: NormPoint, to: NormPoint) -> Option<TextSelection> {
        let i0 = self.nearest_run(from)?;
        let i1 = self.nearest_run(to)?;
        let (lo, hi) = (i0.min(i1), i0.max(i1));
        let quote = Self::join_runs(&self.runs[lo..=hi], false)
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ");
        if quote.trim().is_empty() {
            return None;
        }
        let copy_text = Self::join_runs(&self.runs[lo..=hi], true)
            .lines()
            .map(|l| l.split_whitespace().collect::<Vec<_>>().join(" "))
            .collect::<Vec<_>>()
            .join("\n");
        let occurrence = self.occurrence_at(lo, &quote);
        let ids: Vec<usize> = (lo..=hi).collect();
        let rects = self.merge_line_rects(&ids);
        Some(TextSelection {
            quote,
            copy_text,
            occurrence,
            rects,
        })
    }

    fn merge_line_rects(&self, run_ids: &[usize]) -> Vec<NormRect> {
        let mut rects: Vec<NormRect> = run_ids.iter().map(|&i| self.runs[i].rect).collect();
        rects.sort_by(|a, b| {
            a.y.total_cmp(&b.y).then(a.x.total_cmp(&b.x))
        });
        let mut merged: Vec<NormRect> = Vec::new();
        for r in rects {
            if let Some(last) = merged.last_mut() {
                let line_h = last.h.max(r.h).max(0.001);
                if (r.center_y() - last.center_y()).abs() <= line_h * 0.65 {
                    let x = last.x.min(r.x);
                    let y = last.y.min(r.y);
                    let right = last.right().max(r.right());
                    let bottom = last.bottom().max(r.bottom());
                    *last = NormRect {
                        x,
                        y,
                        w: (right - x).min(1.0 - x),
                        h: (bottom - y).min(1.0 - y),
                    };
                    continue;
                }
            }
            merged.push(r);
        }
        merged
    }
}

fn dist2(p: NormPoint, r: NormRect) -> f32 {
    let dx = (r.x - p.x).max(p.x - r.right()).max(0.0);
    let dy = (r.y - p.y).max(p.y - r.bottom()).max(0.0);
    dx * dx + dy * dy
}

/// Extracts searchable normalized text + glyph bounds from `page_idx`.
pub fn extract_page_text(doc: &PdfDocument, page_idx: usize) -> Option<PageText> {
    let page = doc.pdf.pages().get(page_idx)?;
    let (page_w, page_h) = page.render_dimensions();
    let initial = page.initial_transform(true).to_kurbo();
    let cache = InterpreterCache::new();
    let mut ctx = Context::new(
        initial,
        Rect::new(0.0, 0.0, page_w as f64, page_h as f64),
        &cache,
        page.xref(),
        build_interpreter_settings(),
    );
    let mut collector = TextCollector {
        runs: Vec::new(),
        page_w,
        page_h,
    };
    interpret_page(page, &mut ctx, &mut collector);
    Some(PageText::from_runs(collector.runs))
}

#[cfg(test)]
mod tests {
    use super::*;
    use rla_app::{read_bounded_pdf_bytes, write_sample_demo_pdf};
    use tempfile::TempDir;

    #[test]
    fn renders_sample_demo_pdf_to_nonempty_bgra_and_extracts_text_highlights() {
        let dir = TempDir::new().unwrap();
        let pdf_path = dir.path().join("sample.pdf");
        write_sample_demo_pdf(&pdf_path).unwrap();
        let bytes = read_bounded_pdf_bytes(&pdf_path).unwrap();

        let doc = PdfDocument::from_bytes(bytes).unwrap();
        assert_eq!(doc.page_count(), 2);
        let (pw, ph) = doc.page_dims(0).unwrap();
        assert!(pw > 500.0 && ph > 700.0);

        for page_idx in 0..2 {
            let rendered = render_page_bgra(&doc, page_idx, 1.0).unwrap();
            assert!(rendered.width > 0 && rendered.height > 0);
            assert_eq!(
                rendered.bgra.len(),
                (rendered.width * rendered.height * 4) as usize
            );
            let has_white = rendered
                .bgra
                .as_chunks::<4>()
                .0
                .contains(&[255, 255, 255, 255]);
            let has_dark_ink = rendered
                .bgra
                .as_chunks::<4>()
                .0
                .iter()
                .any(|p| p[0] < 120 && p[1] < 120 && p[2] < 120 && p[3] == 255);
            assert!(has_white, "page {page_idx} missing white paper background");
            assert!(has_dark_ink, "page {page_idx} missing rendered text pixels");
        }

        let page0_text = extract_page_text(&doc, 0).unwrap();
        assert!(!page0_text.is_empty());
        let plain0 = page0_text.text();
        assert!(
            plain0.contains("Dynamic") && plain0.contains("Ni-N4"),
            "unexpected page 0 text: {plain0}"
        );

        let hits0 = page0_text.find_matches("Dynamic Axial Ligand Switching");
        assert!(!hits0.is_empty(), "expected highlight rects on page 0");
        for rect in &hits0 {
            assert!(rect.x >= 0.0 && rect.x <= 1.0);
            assert!(rect.y >= 0.0 && rect.y <= 1.0);
            assert!(rect.w > 0.0 && rect.h > 0.0);
            assert!(rect.x + rect.w <= 1.0001);
            assert!(rect.y + rect.h <= 1.0001);
        }

        let page1_text = extract_page_text(&doc, 1).unwrap();
        let hits1 = page1_text.find_matches("VASPsol solvation");
        assert!(!hits1.is_empty(), "expected highlight rects on page 1");
    }

    #[test]
    fn verify_optional_local_public_pdfs_when_present() {
        let samples = [
            r"E:\RLA\.tools\p3-p4-public-source-research-e3f00e4a53a5\d2ma01076c-lsbu.pdf",
            r"E:\RLA\.tools\b-p3-p4-auto-handoff-107f4e02\paper.pdf",
            r"E:\RLA\.tools\jasminum-ncpssd-e2e-20261127\assets\10.11968-tsyqb.1003-6938.2026039.pdf",
            r"E:\RLA\.tools\p3-native-tester-20261125T014804Z-107ed13b\samples\controlled-6page.pdf",
        ];

        for path_str in samples {
            let path = Path::new(path_str);
            if !path.is_file() {
                continue;
            }
            let bytes = read_bounded_pdf_bytes(path).unwrap();
            let doc = PdfDocument::from_bytes(bytes).unwrap();
            assert!(doc.page_count() >= 1, "{path_str} should have pages");

            let rendered = render_page_bgra(&doc, 0, 1.0).unwrap();
            assert!(rendered.width > 0 && rendered.height > 0);
            let has_dark_ink = rendered
                .bgra
                .as_chunks::<4>()
                .0
                .iter()
                .any(|p| p[0] < 160 && p[1] < 160 && p[2] < 160 && p[3] == 255);
            assert!(has_dark_ink, "{path_str} page 0 rendered blank");

            let text = extract_page_text(&doc, 0).unwrap();
            let extracted = text.text();
            let char_count = extracted.chars().count();
            let snippet: String = extracted
                .split_whitespace()
                .take(18)
                .collect::<Vec<_>>()
                .join(" ");
            eprintln!(
                "REAL_PDF_OK: {} | pages={} | page0={}x{} | chars={} | snippet={}",
                path.file_name().unwrap_or_default().to_string_lossy(),
                doc.page_count(),
                rendered.width,
                rendered.height,
                char_count,
                snippet
            );
        }
    }

    #[test]
    fn select_locate_occurrence_and_paragraphs_work() {
        let dir = TempDir::new().unwrap();
        let pdf_path = dir.path().join("sample-select.pdf");
        write_sample_demo_pdf(&pdf_path).unwrap();
        let bytes = read_bounded_pdf_bytes(&pdf_path).unwrap();
        let doc = PdfDocument::from_bytes(bytes).unwrap();

        let page0 = extract_page_text(&doc, 0).unwrap();
        let paragraphs = page0.paragraphs();
        assert!(
            paragraphs.len() >= 3,
            "expected >= 3 segmented paragraphs on page 0, got {}",
            paragraphs.len()
        );

        let line_hits = page0.locate("Atomically Dispersed Ni-N4", 0);
        assert!(!line_hits.is_empty());
        let first = line_hits[0];
        let sel = page0
            .select(
                NormPoint {
                    x: first.x,
                    y: first.center_y(),
                },
                NormPoint {
                    x: first.right(),
                    y: first.center_y(),
                },
            )
            .expect("drag across heading should select text");
        assert!(sel.quote.contains("Ni-N4"));
        assert!(!sel.copy_text.is_empty());
        assert!(!sel.rects.is_empty());

        let relocated = page0.locate(&sel.quote, sel.occurrence);
        assert!(!relocated.is_empty(), "stored quote+occurrence must re-locate");
    }
}
