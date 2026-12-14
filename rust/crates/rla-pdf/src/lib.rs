//! PDF rendering, coordinate text blocks, and fail-closed two-column layout recovery.
//!
//! Mirrors the P3 auto-layout contract from ADR-0019; future milestone binds `pdfium-render`.

use rla_domain::RlaError;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BoundingBox {
    pub x0: i32,
    pub y0: i32,
    pub x1: i32,
    pub y1: i32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LayoutClass {
    SingleColumn,
    TwoColumn,
    Blank,
    MixedTextImageGap,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TextBlock {
    pub text: String,
    pub bbox: BoundingBox,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PageExtraction {
    pub page_number: u32,
    pub layout: LayoutClass,
    pub blocks: Vec<TextBlock>,
}

pub trait PdfEngine {
    fn extract_pages(&self, pdf_path: &str) -> Result<Vec<PageExtraction>, RlaError>;
}
