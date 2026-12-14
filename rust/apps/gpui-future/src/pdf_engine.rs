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

const HIT_MAX_DIST_X: f32 = 0.015;
const HIT_MAX_DIST_Y: f32 = 0.012;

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
    pub fn right(&self) -> f32 {
        self.x + self.w
    }

    pub fn bottom(&self) -> f32 {
        self.y + self.h
    }

    pub fn center_y(&self) -> f32 {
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

    /// Returns `true` when `p` falls directly on or closely adjacent to non-whitespace text.
    pub fn hit_test_text(&self, p: NormPoint) -> bool {
        self.runs.iter().any(|run| {
            if run.text.chars().all(char::is_whitespace) {
                return false;
            }
            let r = run.rect;
            let dx = (r.x - p.x).max(p.x - r.right()).max(0.0);
            let dy = (r.y - p.y).max(p.y - r.bottom()).max(0.0);
            dx <= HIT_MAX_DIST_X && dy <= HIT_MAX_DIST_Y
        })
    }

    /// Returns `true` when `p` hits any normalized highlight rectangle.
    pub fn hit_rects(p: NormPoint, rects: &[NormRect]) -> bool {
        const PAD_X: f32 = 0.004;
        const PAD_Y: f32 = 0.004;
        rects.iter().any(|r| {
            p.x >= r.x - PAD_X
                && p.x <= r.right() + PAD_X
                && p.y >= r.y - PAD_Y
                && p.y <= r.bottom() + PAD_Y
        })
    }

    /// Reconstructs clean reading lines in natural stream order while skipping
    /// narrow rotated left-margin watermarks.
    fn clean_lines(&self) -> Vec<String> {
        let filtered: Vec<GlyphCell> = self
            .runs
            .iter()
            .filter(|run| !(run.rect.x < 0.08 && run.rect.h > run.rect.w * 2.2))
            .cloned()
            .collect();
        Self::join_runs(&filtered, true)
            .lines()
            .map(normalize_line_spaces)
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect()
    }

    /// Reconstructs top-to-bottom visual lines with approximate normalized `(center_y, max_height, text)`.
    fn visual_lines(&self) -> Vec<(f32, f32, String)> {
        let mut lines: Vec<(f32, f32, Vec<&GlyphCell>)> = Vec::new();
        for run in &self.runs {
            if run.text == " " {
                continue;
            }
            if run.rect.x < 0.08 && run.rect.h > run.rect.w * 2.2 {
                continue;
            }
            let cy = run.rect.center_y();
            let lh = run.rect.h.max(0.008);
            if let Some(line) = lines
                .iter_mut()
                .rev()
                .take(8)
                .find(|(ly, lmax_h, _)| (cy - *ly).abs() <= lh.max(*lmax_h) * 0.75)
            {
                line.1 = line.1.max(run.rect.h);
                line.2.push(run);
            } else {
                lines.push((cy, run.rect.h, vec![run]));
            }
        }

        let mut out = Vec::with_capacity(lines.len());
        for (cy, max_h, mut cells) in lines {
            cells.sort_by(|a, b| a.rect.x.total_cmp(&b.rect.x));
            let owned: Vec<GlyphCell> = cells.into_iter().cloned().collect();
            let text = Self::join_runs(&owned, false);
            let cleaned = normalize_line_spaces(&text);
            if !cleaned.is_empty() {
                out.push((cy, max_h, cleaned));
            }
        }
        out.sort_by(|a, b| a.0.total_cmp(&b.0));
        out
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
    /// Returns `None` when `from` started on blank margins rather than over text.
    pub fn select(&self, from: NormPoint, to: NormPoint) -> Option<TextSelection> {
        if !self.hit_test_text(from) {
            return None;
        }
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

/// Structured bibliographic metadata automatically extracted offline from PDF Info + Page 1.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ExtractedPdfMetadata {
    pub title: String,
    pub authors: String,
    pub venue: String,
    pub year: Option<u16>,
    pub doi: String,
    pub abstract_text: String,
    pub keywords: Vec<String>,
    pub language: String,
    pub source: String,
}

fn decode_pdf_string(bytes: &[u8]) -> String {
    let decoded = if let Some(rest) = bytes.strip_prefix(&[0xFE, 0xFF]) {
        let units: Vec<u16> = rest
            .as_chunks::<2>()
            .0
            .iter()
            .map(|c| u16::from_be_bytes([c[0], c[1]]))
            .collect();
        String::from_utf16_lossy(&units)
    } else if let Some(rest) = bytes.strip_prefix(&[0xFF, 0xFE]) {
        let units: Vec<u16> = rest
            .as_chunks::<2>()
            .0
            .iter()
            .map(|c| u16::from_le_bytes([c[0], c[1]]))
            .collect();
        String::from_utf16_lossy(&units)
    } else if let Ok(utf8) = std::str::from_utf8(bytes) {
        utf8.to_string()
    } else {
        bytes.iter().map(|&b| b as char).collect()
    };

    decoded
        .replace('\0', "")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

fn is_cjk_char(ch: char) -> bool {
    matches!(
        ch as u32,
        0x4E00..=0x9FFF | 0x3400..=0x4DBF | 0xF900..=0xFAFF
    )
}

fn normalize_line_spaces(raw: &str) -> String {
    let mut out = String::new();
    for tok in raw.split_whitespace() {
        if let (Some(prev_last), Some(next_first)) = (out.chars().last(), tok.chars().next())
            && !(is_cjk_char(prev_last) && is_cjk_char(next_first))
        {
            out.push(' ');
        }
        out.push_str(tok);
    }
    out
}

fn looks_like_junk_title(s: &str) -> bool {
    let trimmed = s.trim();
    let lower = trimmed.to_ascii_lowercase();
    if lower.chars().count() < 6 {
        return true;
    }
    let bad_prefixes = [
        "microsoft word",
        "untitled",
        "document",
        "powerpoint",
        "adobe ",
        "acrobat",
    ];
    if bad_prefixes.iter().any(|p| lower.starts_with(p)) {
        return true;
    }
    let bad_substrings = ["无命题", "未命名", "终稿", "初稿", "定稿", "修改稿", "清样"];
    if bad_substrings.iter().any(|p| trimmed.contains(p)) {
        return true;
    }
    if lower.ends_with(".pdf") || lower.ends_with(".doc") || lower.ends_with(".docx") {
        return true;
    }
    if !lower.contains(' ') && lower.is_ascii() && lower.len() < 24 {
        return true;
    }
    false
}

fn looks_like_junk_author(s: &str) -> bool {
    let trimmed = s.trim();
    let lower = trimmed.to_ascii_lowercase();
    trimmed.chars().count() < 2
        || lower.contains("admin")
        || lower.contains("user")
        || lower.contains("lenovo")
        || matches!(lower.as_str(), "author" | "hp" | "dell")
}

fn extract_doi_from_str(text: &str) -> Option<String> {
    let bytes = text.as_bytes();
    let mut i = 0;
    while i + 8 < bytes.len() {
        if &bytes[i..i + 3] == b"10." {
            let boundary_ok = i == 0
                || matches!(
                    bytes[i - 1],
                    b' ' | b'\n' | b'\r' | b'\t' | b':' | b'/' | b'(' | b'[' | b'<' | b'"' | b'\''
                );
            if boundary_ok {
                let mut j = i + 3;
                let mut digits = 0;
                while j < bytes.len() && bytes[j].is_ascii_digit() {
                    digits += 1;
                    j += 1;
                }
                if (4..=9).contains(&digits) && j < bytes.len() && bytes[j] == b'/' {
                    j += 1;
                    let suffix_start = j;
                    while j < bytes.len()
                        && bytes[j].is_ascii_graphic()
                        && !matches!(bytes[j], b'"' | b'\'' | b'<' | b'>' | b']' | b')' | b',')
                    {
                        j += 1;
                    }
                    if j > suffix_start + 1 {
                        let candidate =
                            text[i..j].trim_end_matches(&['.', ',', ';', ')', ']', '>'][..]);
                        if candidate.len() >= 10 {
                            return Some(candidate.to_string());
                        }
                    }
                }
            }
        }
        i += 1;
    }
    None
}

fn extract_year_from_str(text: &str) -> Option<u16> {
    let bytes = text.as_bytes();
    if bytes.len() < 4 {
        return None;
    }
    for i in 0..=bytes.len() - 4 {
        if bytes[i..i + 4].iter().all(u8::is_ascii_digit) {
            let left_ok = i == 0 || !bytes[i - 1].is_ascii_digit();
            let right_ok = i + 4 == bytes.len() || !bytes[i + 4].is_ascii_digit();
            if left_ok
                && right_ok
                && let Ok(y) = text[i..i + 4].parse::<u16>()
                && (1985..=2035).contains(&y)
            {
                return Some(y);
            }
        }
    }
    None
}

fn is_header_boilerplate(line: &str) -> bool {
    let lower = line.to_ascii_lowercase();
    let trimmed = line.trim();
    if trimmed.chars().count() <= 3 {
        return true;
    }
    let prefixes = [
        "cite this:",
        "published on",
        "downloaded on",
        "open access",
        "received",
        "accepted",
        "check for updates",
        "http://",
        "https://",
        "doi:",
        "www.",
        "article",
        "communication",
        "review",
        "perspective",
        "contents lists",
        "journal homepage",
        "中图分类号",
        "文献标识码",
        "文章编号",
        "收稿日期",
        "基金项目",
        "作者简介",
        "编者按",
    ];
    if prefixes.iter().any(|p| lower.starts_with(p)) {
        return true;
    }
    if trimmed.starts_with('*')
        || trimmed.starts_with('＊')
        || trimmed.starts_with('·')
        || trimmed.contains("国家社会科学基金")
        || trimmed.contains("国家自然科学基金")
    {
        return true;
    }
    if (trimmed.contains("第") && trimmed.ends_with("期") && trimmed.chars().count() <= 16)
        || (trimmed.starts_with("Vol.") && trimmed.chars().count() <= 24)
    {
        return true;
    }
    trimmed.contains("ISSN") || trimmed.contains("CN ") || trimmed.contains('©')
}

fn is_section_boundary(line: &str) -> bool {
    let trimmed = line.trim();
    let lower = trimmed.to_ascii_lowercase();
    lower == "abstract"
        || lower.starts_with("abstract:")
        || lower.starts_with("abstract ")
        || lower.starts_with("keywords")
        || lower.starts_with("key words")
        || lower.starts_with("1 introduction")
        || lower.starts_with("1. introduction")
        || lower == "introduction"
        || trimmed.starts_with("摘要")
        || trimmed.starts_with("摘 要")
        || trimmed.starts_with("【摘要】")
        || trimmed.starts_with("关键词")
        || trimmed.starts_with("关 键 词")
        || trimmed.starts_with("【关键词】")
}

fn is_affiliation_or_meta_line(line: &str) -> bool {
    let lower = line.to_ascii_lowercase();
    lower.contains('@')
        || lower.contains("university")
        || lower.contains("institute")
        || lower.contains("department")
        || lower.contains("laboratory")
        || lower.contains("college")
        || lower.contains("school of")
        || line.contains("大学")
        || line.contains("学院")
        || line.contains("研究所")
        || line.contains("实验室")
        || line.contains("邮编")
}

fn split_keywords(raw: &str) -> Vec<String> {
    let cleaned = raw
        .trim_start_matches(|c: char| {
            c.is_whitespace() || matches!(c, ':' | '：' | '】' | ']')
        })
        .trim();
    cleaned
        .split(&[';', '；', ',', '，', '、', '·', '|'][..])
        .map(normalize_line_spaces)
        .map(|s| s.trim_matches(&['.', '。', ' '][..]).to_string())
        .filter(|s| s.chars().count() >= 2 && s.chars().count() <= 48)
        .take(8)
        .collect()
}

fn infer_venue_from_lines(subject: &str, lines: &[String]) -> String {
    let known = [
        ("Nature Communications", "Nature Communications"),
        ("Nat. Commun.", "Nature Communications"),
        ("Materials Advances", "Materials Advances"),
        ("Mater. Adv.", "Materials Advances"),
        ("Journal of the American Chemical Society", "J. Am. Chem. Soc."),
        ("Angewandte Chemie", "Angew. Chem. Int. Ed."),
        ("ACS Catalysis", "ACS Catal."),
        ("Energy & Environmental Science", "Energy Environ. Sci."),
        ("图书与情报", "图书与情报"),
        ("情报学报", "情报学报"),
        ("中国图书馆学报", "中国图书馆学报"),
    ];
    for text in std::iter::once(subject).chain(lines.iter().take(24).map(String::as_str)) {
        for (needle, canonical) in known {
            if text.contains(needle) {
                return canonical.to_string();
            }
        }
        if let Some(pos) = text.find("Cite this:") {
            let rest = &text[pos + "Cite this:".len()..];
            let candidate = rest.split(',').next().unwrap_or("").trim();
            if !candidate.is_empty() && candidate.chars().count() <= 60 {
                return candidate.to_string();
            }
        }
    }
    if !subject.is_empty()
        && subject.chars().count() <= 72
        && !subject.contains("10.")
        && !subject.contains("无命题")
        && !subject.eq_ignore_ascii_case("untitled")
    {
        return subject.to_string();
    }
    String::new()
}

fn extract_abstract_and_keywords(lines: &[String]) -> (String, Vec<String>) {
    let mut abstract_parts: Vec<String> = Vec::new();
    let mut keywords: Vec<String> = Vec::new();
    let mut in_abstract = false;

    for line in lines {
        let trimmed = line.trim();
        let lower = trimmed.to_ascii_lowercase();

        if let Some(pos) = ["【关键词】", "关键词", "关 键 词"]
            .iter()
            .find_map(|m| trimmed.find(m).map(|idx| idx + m.len()))
        {
            keywords = split_keywords(&trimmed[pos..]);
            in_abstract = false;
            continue;
        }
        if lower.starts_with("keywords") || lower.starts_with("key words") {
            let after = trimmed
                .split_once(':')
                .or_else(|| trimmed.split_once(' '))
                .map(|(_, r)| r)
                .unwrap_or("");
            keywords = split_keywords(after);
            in_abstract = false;
            continue;
        }

        if !in_abstract {
            let abs_rest = if trimmed.get(..8).is_some_and(|p| p.eq_ignore_ascii_case("abstract"))
                && trimmed.get(8..9).is_none_or(|c| c == ":" || c == " ")
            {
                Some(
                    trimmed[8..].trim_start_matches(&[':', ' ', '\u{2003}'][..]),
                )
            } else {
                trimmed
                    .strip_prefix("【摘要】")
                    .or_else(|| trimmed.strip_prefix("摘要"))
                    .or_else(|| trimmed.strip_prefix("摘 要"))
                    .map(|rest| rest.trim_start_matches(&[':', '：', ' ', ']', '】'][..]))
            };

            if let Some(rest) = abs_rest {
                in_abstract = true;
                if !rest.is_empty() {
                    abstract_parts.push(rest.to_string());
                }
                continue;
            }
        } else {
            if is_section_boundary(trimmed)
                || lower.starts_with("中图分类号")
                || lower.starts_with("doi:")
                || lower.starts_with("received")
            {
                in_abstract = false;
                continue;
            }
            let cjk_so_far: usize = abstract_parts
                .iter()
                .flat_map(|s| s.chars())
                .filter(|&c| is_cjk_char(c))
                .count();
            let line_cjk = trimmed.chars().filter(|&c| is_cjk_char(c)).count();
            if cjk_so_far >= 60 && line_cjk == 0 && trimmed.chars().count() > 25 {
                in_abstract = false;
                continue;
            }
            abstract_parts.push(trimmed.to_string());
            let total_len: usize = abstract_parts.iter().map(|s| s.chars().count()).sum();
            if total_len >= 520 {
                break;
            }
        }
    }

    let joined = normalize_line_spaces(&abstract_parts.join(" "));
    let truncated: String = joined.chars().take(540).collect();
    (truncated, keywords)
}

/// Automatically extracts bibliographic metadata (Jasminum-style) from PDF Info & Page 1 text.
pub fn extract_pdf_metadata(
    doc: &PdfDocument,
    page0_text: Option<&PageText>,
) -> ExtractedPdfMetadata {
    let raw_meta = doc.pdf.metadata();
    let meta_title = raw_meta
        .title
        .as_deref()
        .map(decode_pdf_string)
        .unwrap_or_default();
    let meta_author = raw_meta
        .author
        .as_deref()
        .map(decode_pdf_string)
        .unwrap_or_default();
    let meta_subject = raw_meta
        .subject
        .as_deref()
        .map(decode_pdf_string)
        .unwrap_or_default();
    let meta_keywords = raw_meta
        .keywords
        .as_deref()
        .map(decode_pdf_string)
        .unwrap_or_default();

    let owned_p0;
    let p0 = match page0_text {
        Some(t) => Some(t),
        None => {
            owned_p0 = extract_page_text(doc, 0);
            owned_p0.as_ref()
        }
    };

    let full_text = p0.map(PageText::text).unwrap_or_default();
    let vlines = p0.map(PageText::visual_lines).unwrap_or_default();
    let stream_lines = p0.map(PageText::clean_lines).unwrap_or_default();

    let non_ws_chars = full_text.chars().filter(|c| !c.is_whitespace()).count();
    let cjk_chars = full_text.chars().filter(|&c| is_cjk_char(c)).count();
    let language = if cjk_chars >= 15 || (non_ws_chars > 0 && cjk_chars * 8 >= non_ws_chars) {
        "zh-CN".to_string()
    } else {
        "en".to_string()
    };

    let doi = extract_doi_from_str(&full_text)
        .or_else(|| extract_doi_from_str(&meta_subject))
        .or_else(|| extract_doi_from_str(&meta_keywords))
        .unwrap_or_default();

    let top_lines: Vec<(f32, f32, String)> = vlines
        .into_iter()
        .filter(|(cy, _, l)| *cy < 0.68 && !is_header_boilerplate(l))
        .collect();
    let max_top_h = top_lines
        .iter()
        .map(|(_, h, _)| *h)
        .fold(0.0f32, f32::max);

    let filtered_stream_lines: Vec<String> = stream_lines
        .into_iter()
        .filter(|l| !is_header_boilerplate(l))
        .collect();
    let (abstract_text, mut keywords) = extract_abstract_and_keywords(&filtered_stream_lines);
    if keywords.is_empty() && !meta_keywords.is_empty() && !meta_keywords.contains("10.") {
        keywords = split_keywords(&meta_keywords);
    }

    let plain_lines: Vec<String> = if language == "zh-CN" {
        filtered_stream_lines.clone()
    } else {
        top_lines.iter().map(|(_, _, l)| l.clone()).collect()
    };

    let mut title_end_idx = 0usize;
    let inferred_title = {
        let mut chosen: Vec<String> = Vec::new();
        for (idx, (_, h, line)) in top_lines.iter().enumerate() {
            if is_section_boundary(line) || is_affiliation_or_meta_line(line) {
                if !chosen.is_empty() {
                    break;
                }
                continue;
            }
            let is_prominent = if max_top_h > 0.012 {
                *h >= max_top_h * 0.85
            } else {
                true
            };
            if is_prominent && line.chars().count() >= 4 {
                chosen.push(line.clone());
                title_end_idx = idx + 1;
                if chosen.len() >= 2
                    || chosen.iter().map(|s| s.chars().count()).sum::<usize>() >= 95
                {
                    break;
                }
            } else if !chosen.is_empty() {
                break;
            }
        }
        normalize_line_spaces(&chosen.join(" "))
            .trim_end_matches('*')
            .to_string()
    };

    let title = if !looks_like_junk_title(&meta_title) {
        meta_title
    } else {
        inferred_title
    };

    let inferred_authors = {
        let start = if !title.is_empty() {
            plain_lines
                .iter()
                .rposition(|l| {
                    let clean = l.trim_end_matches(&['*', '†', '‡'][..]).trim();
                    !clean.is_empty() && (clean.contains(&title) || title.contains(clean))
                })
                .map(|idx| idx + 1)
                .unwrap_or(title_end_idx)
        } else {
            title_end_idx
        };
        let mut author_lines = Vec::new();
        for line in plain_lines.iter().skip(start).take(4) {
            if is_section_boundary(line) || is_affiliation_or_meta_line(line) {
                break;
            }
            if line.starts_with('（')
                || line.starts_with('(')
                || line.starts_with('*')
                || line.starts_with('＊')
            {
                break;
            }
            let clean_l = line.trim_end_matches(&['*', '†', '‡'][..]).trim();
            if title.contains(clean_l) {
                continue;
            }
            let prose_sentence =
                line.ends_with('.') && line.split_whitespace().count() > 8;
            if prose_sentence {
                break;
            }
            if line.chars().count() <= 110 {
                author_lines.push(line.clone());
                if !author_lines.is_empty() && (line.contains(',') || line.contains('&')) {
                    break;
                }
            }
        }
        author_lines.join(", ")
    };

    let authors = if !looks_like_junk_author(&meta_author) {
        if !inferred_authors.is_empty()
            && inferred_authors.contains(&meta_author)
            && inferred_authors.contains(',')
        {
            inferred_authors
        } else {
            meta_author
        }
    } else {
        inferred_authors
    };

    let venue = infer_venue_from_lines(&meta_subject, &filtered_stream_lines);

    let header_slice: String = filtered_stream_lines
        .iter()
        .take(14)
        .cloned()
        .collect::<Vec<_>>()
        .join(" ");
    let year = extract_year_from_str(&full_text)
        .filter(|_| full_text.contains("第") && full_text.contains("期"))
        .or_else(|| extract_year_from_str(&header_slice))
        .or_else(|| extract_year_from_str(&meta_subject))
        .or_else(|| {
            raw_meta
                .creation_date
                .as_ref()
                .map(|d| d.year)
                .filter(|y| (1985..=2035).contains(y))
        });

    ExtractedPdfMetadata {
        title,
        authors,
        venue,
        year,
        doi,
        abstract_text,
        keywords,
        language,
        source: "PDF 自动识别".to_string(),
    }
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
            let meta = extract_pdf_metadata(&doc, Some(&text));
            assert!(!meta.title.is_empty(), "{path_str} metadata title missing");
            if path_str.contains("d2ma01076c") {
                assert!(
                    meta.doi.contains("10.1039/"),
                    "expected RSC DOI, got: {meta:?}"
                );
            } else if path_str.contains("107f4e02") {
                assert!(
                    meta.doi.contains("10.1038/"),
                    "expected Nature DOI, got: {meta:?}"
                );
            } else if path_str.contains("10.11968") {
                assert_eq!(meta.language, "zh-CN");
                assert!(
                    meta.title.contains("智能体驱动的情报工作变革"),
                    "expected real Chinese title, got: {meta:?}"
                );
                assert!(
                    meta.authors.contains("仵"),
                    "expected real Chinese authors, got: {meta:?}"
                );
                assert!(
                    !meta.abstract_text.is_empty(),
                    "expected Chinese abstract, got: {meta:?}"
                );
            }
            let char_count = extracted.chars().count();
            let snippet: String = extracted
                .split_whitespace()
                .take(18)
                .collect::<Vec<_>>()
                .join(" ");
            eprintln!(
                "REAL_PDF_OK: {} | pages={} | page0={}x{} | chars={} | meta={:?} | snippet={}",
                path.file_name().unwrap_or_default().to_string_lossy(),
                doc.page_count(),
                rendered.width,
                rendered.height,
                char_count,
                meta,
                snippet
            );
        }

        let pdf2zh_translated = Path::new(
            r"E:\RLA\.tools\pdf2zh-public-e2e-20261127\run-20261127T065811Z-ab27389d\server\server\translated\sample-1-page.no_watermark.zh-CN.mono.pdf",
        );
        if pdf2zh_translated.is_file() {
            let bytes = read_bounded_pdf_bytes(pdf2zh_translated).unwrap();
            let doc = PdfDocument::from_bytes(bytes).unwrap();
            assert!(doc.page_count() >= 1);
            let rendered = render_page_bgra(&doc, 0, 1.0).unwrap();
            let has_dark_ink = rendered
                .bgra
                .as_chunks::<4>()
                .0
                .iter()
                .any(|p| p[0] < 160 && p[1] < 160 && p[2] < 160 && p[3] == 255);
            assert!(has_dark_ink, "pdf2zh translated PDF rendered blank");
            let text = extract_page_text(&doc, 0).unwrap();
            let meta = extract_pdf_metadata(&doc, Some(&text));
            eprintln!(
                "PDF2ZH_OK: pages={} | {}x{} | lang={} | title={}",
                doc.page_count(),
                rendered.width,
                rendered.height,
                meta.language,
                meta.title
            );
        }
    }

    #[test]
    fn select_rejects_blank_margins_and_extracts_metadata() {
        let dir = TempDir::new().unwrap();
        let pdf_path = dir.path().join("sample-select.pdf");
        write_sample_demo_pdf(&pdf_path).unwrap();
        let bytes = read_bounded_pdf_bytes(&pdf_path).unwrap();
        let doc = PdfDocument::from_bytes(bytes).unwrap();

        let page0 = extract_page_text(&doc, 0).unwrap();

        assert!(!page0.hit_test_text(NormPoint { x: 0.99, y: 0.50 }));
        assert!(
            page0
                .select(
                    NormPoint { x: 0.96, y: 0.50 },
                    NormPoint { x: 0.99, y: 0.62 }
                )
                .is_none()
        );

        let line_hits = page0.locate("Atomically Dispersed Ni-N4", 0);
        assert!(!line_hits.is_empty());
        let first = line_hits[0];
        let hit_pt = NormPoint {
            x: first.x + first.w * 0.5,
            y: first.center_y(),
        };
        assert!(page0.hit_test_text(hit_pt));
        assert!(PageText::hit_rects(hit_pt, &line_hits));
        assert!(!PageText::hit_rects(
            NormPoint { x: 0.99, y: 0.99 },
            &line_hits
        ));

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

        let meta = extract_pdf_metadata(&doc, Some(&page0));
        assert!(!meta.title.is_empty(), "expected extracted title");
    }
}
