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

/// Deterministic integer-point page layout classifier (fail-closed on overlaps or >2 columns).
pub fn classify_page_blocks(page_width: i32, blocks: &[TextBlock]) -> LayoutClass {
    let non_empty: Vec<&TextBlock> = blocks
        .iter()
        .filter(|b| !b.text.trim().is_empty())
        .collect();
    if non_empty.is_empty() {
        return LayoutClass::Blank;
    }
    if page_width <= 0 {
        return LayoutClass::MixedTextImageGap;
    }

    let mid = page_width / 2;
    let gutter_half = page_width / 40; // ~2.5% page gutter tolerance
    let mut left_count = 0usize;
    let mut right_count = 0usize;
    let mut spanning_count = 0usize;

    for i in 0..non_empty.len() {
        let a = non_empty[i].bbox;
        if a.x0 >= a.x1 || a.y0 >= a.y1 {
            return LayoutClass::MixedTextImageGap;
        }
        // Fail closed on overlapping blocks
        for other in non_empty.iter().skip(i + 1) {
            let b = other.bbox;
            let x_overlap = a.x0 < b.x1 && b.x0 < a.x1;
            let y_overlap = a.y0 < b.y1 && b.y0 < a.y1;
            if x_overlap && y_overlap {
                return LayoutClass::MixedTextImageGap;
            }
        }
        if a.x1 <= mid - gutter_half {
            left_count += 1;
        } else if a.x0 >= mid + gutter_half {
            right_count += 1;
        } else {
            spanning_count += 1;
        }
    }

    if left_count > 0 && right_count > 0 {
        // Detect likely 3-column or chaotic mix if too many blocks span across the center gutter
        if spanning_count > 2 && spanning_count >= left_count.min(right_count) {
            LayoutClass::MixedTextImageGap
        } else {
            LayoutClass::TwoColumn
        }
    } else if spanning_count > 0 && left_count == 0 && right_count == 0 {
        LayoutClass::SingleColumn
    } else {
        LayoutClass::MixedTextImageGap
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn blk(x0: i32, y0: i32, x1: i32, y1: i32, text: &str) -> TextBlock {
        TextBlock {
            text: text.to_string(),
            bbox: BoundingBox { x0, y0, x1, y1 },
        }
    }

    #[test]
    fn classifies_blank_single_two_and_overlap_fail_closed() {
        assert_eq!(classify_page_blocks(600, &[]), LayoutClass::Blank);

        let single = vec![
            blk(60, 100, 540, 140, "Paragraph 1"),
            blk(60, 160, 540, 200, "Paragraph 2"),
        ];
        assert_eq!(classify_page_blocks(600, &single), LayoutClass::SingleColumn);

        let two_col = vec![
            blk(50, 100, 270, 200, "Left col"),
            blk(330, 100, 550, 200, "Right col"),
        ];
        assert_eq!(classify_page_blocks(600, &two_col), LayoutClass::TwoColumn);

        let overlapping = vec![
            blk(50, 100, 350, 200, "Box A"),
            blk(300, 150, 550, 240, "Box B overlaps A"),
        ];
        assert_eq!(
            classify_page_blocks(600, &overlapping),
            LayoutClass::MixedTextImageGap
        );
    }
}
