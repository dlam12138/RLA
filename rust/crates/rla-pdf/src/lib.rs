//! PDF rendering, coordinate text blocks, and fail-closed two-column layout recovery.
//!
//! Mirrors the P3 auto-layout contract from ADR-0019; future milestone binds `pdfium-render`.

use rla_domain::RlaError;

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ExtractedPdfMetadata {
    pub title: String,
    pub authors: String,
    pub venue: String,
    pub year: Option<u16>,
    pub doi: String,
    pub abstract_text: String,
    pub keywords: Vec<String>,
    pub source_method: String,
}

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

/// Pure-Rust offline PDF metadata and fallback excerpt extractor (zero external crates).
///
/// Scans raw PDF bytes directly so binary/compressed `/ObjStm` streams cannot trigger UTF-8
/// boundary panics or offset mismatches. Parses uncompressed XMP XML packets, PDF Info
/// dictionaries (literal escapes, octal escapes, UTF-16BE BOM, hex strings), DOI patterns
/// with journal prefix inference, and uncompressed `Tj`/`TJ` content stream text as fallback
/// excerpt. Compressed `/ObjStm` or CIDFont PDFs are further enriched by the desktop
/// frontend's bundled `pdfjs-dist` worker.
const MAX_XMP_SCAN_BYTES: usize = 2 * 1024 * 1024;
const MAX_PDF_STRING_BYTES: usize = 65_536;
const MAX_UNCOMPRESSED_STREAM_SCAN_BYTES: usize = 512 * 1024;

pub fn extract_pdf_metadata(bytes: &[u8]) -> ExtractedPdfMetadata {
    let mut meta = ExtractedPdfMetadata::default();
    if bytes.is_empty() {
        return meta;
    }

    let mut sources: Vec<&'static str> = Vec::new();

    // 1. Parse uncompressed XMP metadata packet (`<x:xmpmeta>...</x:xmpmeta>`)
    if let Some(xmp_xml) = extract_xmp_slice(bytes) {
        let mut hit_xmp = false;
        if let Some(t) = extract_xml_tag_text(&xmp_xml, "dc:title") {
            let clean = clean_meta_text(&t);
            if is_useful_title(&clean) {
                meta.title = clean;
                hit_xmp = true;
            }
        }
        if let Some(authors) = extract_xml_list_text(&xmp_xml, "dc:creator") {
            let clean = clean_meta_text(&authors.join(", "));
            if !clean.is_empty() {
                meta.authors = clean;
                hit_xmp = true;
            }
        }
        if let Some(venue) = extract_xml_tag_text(&xmp_xml, "prism:publicationName") {
            let clean = clean_meta_text(&venue);
            if !clean.is_empty() {
                meta.venue = clean;
                hit_xmp = true;
            }
        }
        for doi_tag in ["prism:doi", "pdfx:doi", "pdfx:DOI", "dc:identifier"] {
            if meta.doi.is_empty() {
                if let Some(raw_id) = extract_xml_tag_text(&xmp_xml, doi_tag) {
                    if let Some(doi) = find_doi(&raw_id) {
                        meta.doi = doi;
                        hit_xmp = true;
                    }
                }
            }
        }
        for date_tag in [
            "prism:coverDate",
            "xmp:CreateDate",
            "dc:date",
            "xmp:ModifyDate",
            "xmp:MetadataDate",
        ] {
            if meta.year.is_none() {
                if let Some(raw_date) = extract_xml_tag_text(&xmp_xml, date_tag) {
                    if let Some(yr) = extract_valid_year(&raw_date) {
                        meta.year = Some(yr);
                        hit_xmp = true;
                    }
                }
            }
        }
        if let Some(desc) = extract_xml_tag_text(&xmp_xml, "dc:description") {
            let clean = clean_meta_text(&desc);
            if is_useful_abstract(&clean) {
                meta.abstract_text = truncate_chars(&clean, 1200);
                hit_xmp = true;
            }
        }
        if let Some(kw_list) = extract_xml_list_text(&xmp_xml, "dc:subject") {
            push_keywords(&mut meta.keywords, &kw_list.join(", "));
            if !meta.keywords.is_empty() {
                hit_xmp = true;
            }
        }
        if meta.keywords.is_empty() {
            if let Some(raw_kw) = extract_xml_tag_text(&xmp_xml, "pdf:Keywords") {
                push_keywords(&mut meta.keywords, &raw_kw);
                if !meta.keywords.is_empty() {
                    hit_xmp = true;
                }
            }
        }
        if hit_xmp {
            sources.push("xmp");
        }
    }

    // 2. Parse classic PDF Info dictionary entries
    let mut hit_info = false;
    if meta.title.is_empty() {
        if let Some(val) = extract_pdf_info_field(bytes, "Title") {
            let clean = clean_meta_text(&val);
            if is_useful_title(&clean) {
                meta.title = clean;
                hit_info = true;
            }
        }
    }
    if meta.authors.is_empty() {
        if let Some(val) = extract_pdf_info_field(bytes, "Author") {
            let clean = clean_meta_text(&val);
            if is_useful_author(&clean) {
                meta.authors = clean;
                hit_info = true;
            }
        }
    }
    if meta.doi.is_empty() {
        if let Some(val) = extract_pdf_info_field(bytes, "DOI") {
            if let Some(doi) = find_doi(&val) {
                meta.doi = doi;
                hit_info = true;
            }
        }
    }
    if meta.abstract_text.is_empty() {
        if let Some(val) = extract_pdf_info_field(bytes, "Subject") {
            let clean = clean_meta_text(&val);
            if meta.doi.is_empty() {
                if let Some(doi) = find_doi(&clean) {
                    meta.doi = doi;
                    hit_info = true;
                }
            }
            let without_doi_prefix = if clean.to_ascii_lowercase().starts_with("doi:") {
                if let Some(pos) = find_doi(&clean).and_then(|d| {
                    clean.find(&d).map(|idx| idx + d.len())
                }) {
                    clean[pos..].trim_start_matches(['.', ',', ';', ':', ' '])
                } else {
                    ""
                }
            } else {
                clean.as_str()
            };
            if is_useful_abstract(without_doi_prefix) {
                meta.abstract_text = truncate_chars(without_doi_prefix, 1200);
                hit_info = true;
            }
        }
    }
    if meta.keywords.is_empty() {
        if let Some(val) = extract_pdf_info_field(bytes, "Keywords") {
            push_keywords(&mut meta.keywords, &val);
            if !meta.keywords.is_empty() {
                hit_info = true;
            }
        }
    }
    if meta.year.is_none() {
        if let Some(val) = extract_pdf_info_field(bytes, "CreationDate") {
            if let Some(yr) = extract_valid_year(&val) {
                meta.year = Some(yr);
                hit_info = true;
            }
        }
    }
    if meta.year.is_none() {
        if let Some(val) = extract_pdf_info_field(bytes, "ModDate") {
            if let Some(yr) = extract_valid_year(&val) {
                meta.year = Some(yr);
                hit_info = true;
            }
        }
    }
    if hit_info {
        sources.push("info");
    }

    // 3. Scan uncompressed content streams for DOI / fallback abstract excerpt
    let stream_text = extract_uncompressed_stream_text(bytes);
    if meta.doi.is_empty() {
        if let Some(doi) = find_doi(&stream_text).or_else(|| find_doi_in_bytes(bytes)) {
            meta.doi = doi;
            sources.push("doi-scan");
        }
    }
    if meta.venue.is_empty() && !meta.doi.is_empty() {
        if let Some(inferred) = infer_venue_from_doi(&meta.doi) {
            meta.venue = inferred.to_string();
        }
    }
    if meta.abstract_text.is_empty() && !stream_text.trim().is_empty() {
        let excerpt = extract_abstract_or_excerpt(&stream_text);
        if is_useful_abstract(&excerpt) {
            meta.abstract_text = truncate_chars(&excerpt, 1000);
            sources.push("stream-text");
        }
    }

    meta.source_method = if sources.is_empty() {
        "none".to_string()
    } else {
        sources.join("+")
    };
    meta
}

fn has_citation_year_vol_pattern(s: &str) -> bool {
    let bytes = s.as_bytes();
    if bytes.len() < 8 {
        return false;
    }
    let mut i = 0usize;
    while i + 4 <= bytes.len() {
        let is_year = (bytes[i] == b'1' && bytes[i + 1] == b'9' || bytes[i] == b'2' && bytes[i + 1] == b'0')
            && bytes[i + 2].is_ascii_digit()
            && bytes[i + 3].is_ascii_digit();
        let prev_ok = i == 0 || !bytes[i - 1].is_ascii_alphanumeric();
        if is_year && prev_ok {
            let mut j = i + 4;
            let mut saw_sep = false;
            while j < bytes.len() && matches!(bytes[j], b'.' | b',' | b';' | b' ' | b'\t') {
                saw_sep = true;
                j += 1;
            }
            if saw_sep && j < bytes.len() && bytes[j].is_ascii_digit() {
                while j < bytes.len() && bytes[j].is_ascii_digit() {
                    j += 1;
                }
                while j < bytes.len() && matches!(bytes[j], b' ' | b'\t') {
                    j += 1;
                }
                if j < bytes.len() && matches!(bytes[j], b':' | b',') {
                    j += 1;
                    while j < bytes.len() && matches!(bytes[j], b' ' | b'\t') {
                        j += 1;
                    }
                    if j < bytes.len() && (bytes[j].is_ascii_digit() || matches!(bytes[j], b'e' | b'E')) {
                        let rem = &bytes[j..];
                        if rem[0].is_ascii_digit()
                            || (rem.len() >= 3 && rem[1].is_ascii_digit() && rem[2].is_ascii_digit())
                        {
                            return true;
                        }
                    }
                }
            }
        }
        i += 1;
    }
    false
}

fn has_electronic_article_id_token(s: &str) -> bool {
    s.split(|c: char| !c.is_ascii_alphanumeric()).any(|tok| {
        let lower = tok.to_ascii_lowercase();
        lower.len() >= 8
            && lower.starts_with("e20")
            && lower[1..].bytes().all(|b| b.is_ascii_digit())
    })
}

/// Returns `true` when `raw` looks like a substantive paper abstract rather than
/// a placeholder, DOI header, or journal citation string (e.g. Wiley `/Subject`).
pub fn is_useful_abstract(raw: &str) -> bool {
    let clean = clean_meta_text(raw);
    if clean.is_empty() || clean == "通过本机 PDF 对话框导入到「待整理」列表。" {
        return false;
    }
    let cjk_count = clean
        .chars()
        .filter(|&c| ('\u{4E00}'..='\u{9FFF}').contains(&c))
        .count();
    let char_count = clean.chars().count();
    let word_count = clean
        .split_whitespace()
        .filter(|tok| tok.chars().any(|c| c.is_ascii_alphabetic()))
        .count();
    if cjk_count < 18 && (char_count < 40 || word_count < 5) {
        return false;
    }

    let lower = clean.to_ascii_lowercase();
    for prefix in [
        "doi:",
        "http://",
        "https://",
        "arxiv:",
        "zitierweise:",
        "how to cite",
        "citation:",
        "cite this:",
        "copyright",
        "©",
        "all rights reserved",
    ] {
        if lower.starts_with(prefix) {
            return false;
        }
    }

    if cjk_count < 18 && word_count < 18 {
        if has_citation_year_vol_pattern(&clean)
            || has_electronic_article_id_token(&clean)
            || lower.contains("issn")
            || lower.contains("isbn")
            || lower.contains("vol.")
            || lower.contains("pp.")
            || clean.contains('©')
            || (word_count < 14 && find_doi(&clean).is_some())
        {
            return false;
        }
    }
    true
}

/// Infer a concise journal/publisher name from a normalized DOI string.
pub fn infer_venue_from_doi(doi: &str) -> Option<&'static str> {
    let low = doi.trim().to_ascii_lowercase();
    if low.starts_with("10.1021/jacs") {
        Some("J. Am. Chem. Soc.")
    } else if low.starts_with("10.1021/acscatal") {
        Some("ACS Catal.")
    } else if low.starts_with("10.1021/acsnano") {
        Some("ACS Nano")
    } else if low.starts_with("10.1021/acs.") {
        Some("ACS Journals")
    } else if low.starts_with("10.1002/anie") {
        Some("Angew. Chem. Int. Ed.")
    } else if low.starts_with("10.1002/adma") {
        Some("Adv. Mater.")
    } else if low.starts_with("10.1038/s41929") {
        Some("Nat. Catal.")
    } else if low.starts_with("10.1038/s41467") {
        Some("Nat. Commun.")
    } else if low.starts_with("10.1038/") {
        Some("Nature Portfolio")
    } else if low.starts_with("10.1016/j.cej") {
        Some("Chem. Eng. J.")
    } else if low.starts_with("10.1016/j.apcatb") {
        Some("Appl. Catal. B")
    } else if low.starts_with("10.1016/j.jcat") {
        Some("J. Catal.")
    } else if low.starts_with("10.1016/") {
        Some("Elsevier")
    } else if low.starts_with("10.1039/") {
        Some("RSC")
    } else if low.starts_with("10.1126/science") {
        Some("Science")
    } else if low.starts_with("10.1126/sciadv") {
        Some("Sci. Adv.")
    } else if low.starts_with("10.48550/arxiv") {
        Some("arXiv")
    } else {
        None
    }
}

fn find_bytes(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    let (&first, rest) = needle.split_first()?;
    if needle.len() > haystack.len() {
        return None;
    }
    let limit = haystack.len() - needle.len();
    let mut i = 0usize;
    while i <= limit {
        let rel = haystack[i..=limit].iter().position(|&b| b == first)?;
        let pos = i + rel;
        if haystack[pos + 1..pos + needle.len()] == *rest {
            return Some(pos);
        }
        i = pos + 1;
    }
    None
}

fn bytes_to_latin1(bytes: &[u8]) -> String {
    bytes.iter().map(|&b| char::from(b)).collect()
}

fn extract_xmp_slice(bytes: &[u8]) -> Option<String> {
    let start = find_bytes(bytes, b"<x:xmpmeta")
        .or_else(|| find_bytes(bytes, b"<xmpmeta"))?;
    let rest_end = start.saturating_add(MAX_XMP_SCAN_BYTES).min(bytes.len());
    let rest = &bytes[start..rest_end];
    let end = find_bytes(rest, b"</x:xmpmeta>")
        .map(|i| i + b"</x:xmpmeta>".len())
        .or_else(|| find_bytes(rest, b"</xmpmeta>").map(|i| i + b"</xmpmeta>".len()))?;
    Some(String::from_utf8_lossy(&rest[..end]).into_owned())
}

fn extract_xml_tag_body<'a>(xml: &'a str, tag: &str) -> Option<&'a str> {
    let open_pat = format!("<{tag}");
    let close_pat = format!("</{tag}>");
    let mut search_from = 0usize;
    while let Some(rel) = xml[search_from..].find(&open_pat) {
        let start = search_from + rel;
        let after_name = start + open_pat.len();
        let next_ch = xml[after_name..].chars().next()?;
        if !matches!(next_ch, '>' | ' ' | '\t' | '\r' | '\n' | '/') {
            search_from = after_name;
            continue;
        }
        let open_end_rel = xml[after_name..].find('>')?;
        let open_end = after_name + open_end_rel;
        if xml[..open_end].trim_end().ends_with('/') {
            search_from = open_end + 1;
            continue;
        }
        let body_start = open_end + 1;
        let body_end_rel = xml[body_start..].find(&close_pat)?;
        return Some(&xml[body_start..body_start + body_end_rel]);
    }
    // Also check attribute form: `prism:doi="10.xxxx/..."`
    let attr_pat = format!("{tag}=\"");
    if let Some(pos) = xml.find(&attr_pat) {
        let v_start = pos + attr_pat.len();
        if let Some(v_end_rel) = xml[v_start..].find('"') {
            return Some(&xml[v_start..v_start + v_end_rel]);
        }
    }
    None
}

fn extract_xml_list_text(xml: &str, tag: &str) -> Option<Vec<String>> {
    let body = extract_xml_tag_body(xml, tag)?;
    let mut items = Vec::new();
    let mut rest = body;
    while let Some(li_pos) = rest.find("<rdf:li") {
        let after_name = &rest[li_pos + "<rdf:li".len()..];
        let Some(gt) = after_name.find('>') else {
            break;
        };
        let inner_start = &after_name[gt + 1..];
        let Some(close) = inner_start.find("</rdf:li>") else {
            break;
        };
        let decoded = decode_xml_entities(&strip_xml_tags(&inner_start[..close]));
        let trimmed = decoded.trim();
        if !trimmed.is_empty() {
            items.push(trimmed.to_string());
        }
        rest = &inner_start[close + "</rdf:li>".len()..];
    }
    if items.is_empty() {
        let plain = decode_xml_entities(&strip_xml_tags(body));
        let trimmed = plain.trim();
        if !trimmed.is_empty() {
            items.push(trimmed.to_string());
        }
    }
    if items.is_empty() {
        None
    } else {
        Some(items)
    }
}

fn extract_xml_tag_text(xml: &str, tag: &str) -> Option<String> {
    let items = extract_xml_list_text(xml, tag)?;
    Some(items.join(" "))
}

fn strip_xml_tags(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut in_tag = false;
    for ch in s.chars() {
        if ch == '<' {
            in_tag = true;
        } else if ch == '>' {
            in_tag = false;
        } else if !in_tag {
            out.push(ch);
        }
    }
    out
}

fn decode_xml_entities(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut rest = s;
    while let Some(amp) = rest.find('&') {
        out.push_str(&rest[..amp]);
        let after = &rest[amp + 1..];
        if let Some(semi) = after.find(';') {
            let ent = &after[..semi];
            let decoded = match ent {
                "amp" => Some('&'),
                "lt" => Some('<'),
                "gt" => Some('>'),
                "quot" => Some('"'),
                "apos" => Some('\''),
                _ if ent.starts_with("#x") || ent.starts_with("#X") => {
                    u32::from_str_radix(&ent[2..], 16).ok().and_then(char::from_u32)
                }
                _ if ent.starts_with('#') => ent[1..].parse::<u32>().ok().and_then(char::from_u32),
                _ => None,
            };
            if let Some(ch) = decoded {
                out.push(ch);
                rest = &after[semi + 1..];
                continue;
            }
        }
        out.push('&');
        rest = after;
    }
    out.push_str(rest);
    out
}

fn extract_pdf_info_field(bytes: &[u8], key: &str) -> Option<String> {
    let needle = format!("/{key}");
    let needle_bytes = needle.as_bytes();
    let mut search_from = 0usize;
    while let Some(rel) = find_bytes(&bytes[search_from..], needle_bytes) {
        let start = search_from + rel;
        let after = start + needle_bytes.len();
        if let Some(next_b) = bytes.get(after) {
            // Ensure we matched the exact key name, not `/TitleFoo`
            if !matches!(*next_b, b' ' | b'\t' | b'\r' | b'\n' | b'(' | b'<') {
                search_from = after;
                continue;
            }
        }
        let mut idx = after;
        while idx < bytes.len() && matches!(bytes[idx], b' ' | b'\t' | b'\r' | b'\n') {
            idx += 1;
        }
        if idx >= bytes.len() {
            return None;
        }
        let parsed = if bytes[idx] == b'(' {
            parse_pdf_literal_string(bytes, idx)
        } else if bytes[idx] == b'<' && bytes.get(idx + 1) != Some(&b'<') {
            parse_pdf_hex_string(bytes, idx)
        } else {
            search_from = after;
            continue;
        };
        let Some((raw, _)) = parsed else {
            search_from = after;
            continue;
        };
        let decoded = decode_pdf_string_bytes(&raw);
        if !decoded.trim().is_empty() {
            return Some(decoded);
        }
        search_from = after;
    }
    None
}

fn parse_pdf_literal_string(bytes: &[u8], start: usize) -> Option<(Vec<u8>, usize)> {
    if bytes.get(start) != Some(&b'(') {
        return None;
    }
    let mut out = Vec::new();
    let mut depth = 1usize;
    let mut i = start + 1;
    while i < bytes.len() {
        if out.len() > MAX_PDF_STRING_BYTES {
            return None;
        }
        let b = bytes[i];
        if b == b'\\' {
            i += 1;
            if i >= bytes.len() {
                break;
            }
            match bytes[i] {
                b'n' => out.push(b'\n'),
                b'r' => out.push(b'\r'),
                b't' => out.push(b'\t'),
                b'b' => out.push(0x08),
                b'f' => out.push(0x0c),
                b'(' => out.push(b'('),
                b')' => out.push(b')'),
                b'\\' => out.push(b'\\'),
                b'\r' => {
                    if bytes.get(i + 1) == Some(&b'\n') {
                        i += 1;
                    }
                }
                b'\n' => {}
                d @ b'0'..=b'7' => {
                    let mut val = (d - b'0') as u16;
                    for _ in 0..2 {
                        if let Some(nd @ b'0'..=b'7') = bytes.get(i + 1).copied() {
                            val = val * 8 + (nd - b'0') as u16;
                            i += 1;
                        } else {
                            break;
                        }
                    }
                    out.push((val & 0xff) as u8);
                }
                other => out.push(other),
            }
            i += 1;
            continue;
        }
        if b == b'(' {
            depth += 1;
            out.push(b);
        } else if b == b')' {
            depth -= 1;
            if depth == 0 {
                return Some((out, i + 1));
            }
            out.push(b);
        } else {
            out.push(b);
        }
        i += 1;
    }
    None
}

fn parse_pdf_hex_string(bytes: &[u8], start: usize) -> Option<(Vec<u8>, usize)> {
    if bytes.get(start) != Some(&b'<') {
        return None;
    }
    let mut hex_digits = Vec::new();
    let mut i = start + 1;
    while i < bytes.len() && bytes[i] != b'>' {
        let b = bytes[i];
        if !matches!(b, b' ' | b'\t' | b'\r' | b'\n') {
            if b.is_ascii_hexdigit() {
                if hex_digits.len() >= MAX_PDF_STRING_BYTES * 2 {
                    return None;
                }
                hex_digits.push(b);
            } else {
                return None;
            }
        }
        i += 1;
    }
    if i >= bytes.len() {
        return None;
    }
    if hex_digits.len() % 2 == 1 {
        hex_digits.push(b'0');
    }
    let mut out = Vec::with_capacity(hex_digits.len() / 2);
    for pair in hex_digits.as_chunks::<2>().0 {
        let hi = hex_nibble(pair[0])?;
        let lo = hex_nibble(pair[1])?;
        out.push((hi << 4) | lo);
    }
    Some((out, i + 1))
}

fn hex_nibble(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

fn decode_pdf_string_bytes(raw: &[u8]) -> String {
    if raw.len() >= 2 && raw[0] == 0xfe && raw[1] == 0xff {
        let u16s: Vec<u16> = raw[2..]
            .as_chunks::<2>()
            .0
            .iter()
            .map(|c| u16::from_be_bytes([c[0], c[1]]))
            .collect();
        return String::from_utf16_lossy(&u16s);
    }
    if raw.len() >= 3 && raw[0] == 0xef && raw[1] == 0xbb && raw[2] == 0xbf {
        return String::from_utf8_lossy(&raw[3..]).into_owned();
    }
    if let Ok(s) = std::str::from_utf8(raw) {
        return s.to_string();
    }
    // PDFDocEncoding fallback: map bytes directly via Latin-1
    bytes_to_latin1(raw)
}

fn extract_uncompressed_stream_text(bytes: &[u8]) -> String {
    const SKIP_MARKERS: [&[u8]; 10] = [
        b"/FlateDecode",
        b"/DCTDecode",
        b"/JPXDecode",
        b"/JBIG2Decode",
        b"/CCITTFaxDecode",
        b"/LZWDecode",
        b"/ASCII85Decode",
        b"/ObjStm",
        b"/XRef",
        b"/Metadata",
    ];
    let mut out = String::new();
    let mut pos = 0usize;
    let mut streams_scanned = 0usize;
    while streams_scanned < 12 && out.len() < 8000 {
        let Some(rel) = find_bytes(&bytes[pos..], b"stream") else {
            break;
        };
        let kw = pos + rel;
        // Skip false matches like `endstream` or words ending in `stream`
        if (kw >= 3 && &bytes[kw - 3..kw] == b"end")
            || (kw > 0 && bytes[kw - 1].is_ascii_alphanumeric())
        {
            pos = kw + 6;
            continue;
        }
        let dict_head = &bytes[kw.saturating_sub(260)..kw];
        let mut s_start = kw + 6;
        if bytes.get(s_start) == Some(&b'\r') && bytes.get(s_start + 1) == Some(&b'\n') {
            s_start += 2;
        } else if bytes.get(s_start) == Some(&b'\n') || bytes.get(s_start) == Some(&b'\r') {
            s_start += 1;
        } else {
            pos = kw + 6;
            continue;
        }
        let Some(end_rel) = find_bytes(&bytes[s_start..], b"endstream") else {
            break;
        };
        let s_end = s_start + end_rel;
        pos = s_end + 9;
        streams_scanned += 1;
        if SKIP_MARKERS
            .iter()
            .any(|marker| find_bytes(dict_head, marker).is_some())
        {
            continue;
        }
        let slice_end = s_end.min(s_start.saturating_add(MAX_UNCOMPRESSED_STREAM_SCAN_BYTES));
        let slice = &bytes[s_start..slice_end];
        let mut i = 0usize;
        while i < slice.len() && out.len() < 8000 {
            if slice[i] == b'(' {
                if let Some((raw, next_i)) = parse_pdf_literal_string(slice, i) {
                    let mut j = next_i;
                    while j < slice.len() && matches!(slice[j], b' ' | b'\t' | b'\r' | b'\n') {
                        j += 1;
                    }
                    if slice.get(j..j + 2) == Some(b"Tj")
                        || slice.get(j..j + 2) == Some(b"TJ")
                        || slice.get(j) == Some(&b'\'')
                    {
                        let decoded = decode_pdf_string_bytes(&raw);
                        if !decoded.trim().is_empty() {
                            out.push_str(decoded.trim());
                            out.push('\n');
                        }
                    }
                    i = next_i;
                    continue;
                }
            }
            if slice[i] == b'[' {
                let mut arr_text = String::new();
                let mut j = i + 1;
                while j < slice.len() && slice[j] != b']' {
                    if slice[j] == b'(' {
                        if let Some((raw, next_j)) = parse_pdf_literal_string(slice, j) {
                            arr_text.push_str(&decode_pdf_string_bytes(&raw));
                            j = next_j;
                            continue;
                        }
                    }
                    j += 1;
                }
                if j < slice.len() && slice[j] == b']' {
                    let mut k = j + 1;
                    while k < slice.len() && matches!(slice[k], b' ' | b'\t' | b'\r' | b'\n') {
                        k += 1;
                    }
                    if slice.get(k..k + 2) == Some(b"TJ") && !arr_text.trim().is_empty() {
                        out.push_str(arr_text.trim());
                        out.push('\n');
                    }
                    i = j + 1;
                    continue;
                }
            }
            i += 1;
        }
    }
    out
}

fn extract_abstract_or_excerpt(text: &str) -> String {
    let low = text.to_ascii_lowercase();
    if let Some(pos) = low.find("abstract") {
        let after = text[pos + "abstract".len()..].trim_start_matches([':', '.', ' ', '\n', '\r', '\t']);
        let cleaned = clean_meta_text(after);
        if cleaned.len() >= 20 {
            return cleaned;
        }
    }
    clean_meta_text(text)
}

fn find_doi(text: &str) -> Option<String> {
    find_doi_in_bytes(text.as_bytes())
}

fn find_doi_in_bytes(bytes: &[u8]) -> Option<String> {
    let mut i = 0usize;
    while i + 8 < bytes.len() {
        let prev_ok = i == 0 || !bytes[i - 1].is_ascii_digit();
        if prev_ok && bytes[i] == b'1' && bytes[i + 1] == b'0' && bytes[i + 2] == b'.' {
            let mut j = i + 3;
            while j < bytes.len() && bytes[j].is_ascii_digit() {
                j += 1;
            }
            let reg_len = j - (i + 3);
            if (4..=9).contains(&reg_len) && bytes.get(j) == Some(&b'/') {
                let mut k = j + 1;
                while k < bytes.len() && k - i < 160 {
                    let b = bytes[k];
                    if !b.is_ascii_graphic()
                        || matches!(
                            b,
                            b'<' | b'>' | b'"' | b'\'' | b'(' | b')' | b'[' | b']' | b'{' | b'}' | b'\\'
                        )
                    {
                        break;
                    }
                    k += 1;
                }
                if let Ok(slice_str) = std::str::from_utf8(&bytes[i..k]) {
                    let raw = slice_str.trim_end_matches(['.', ',', ';', ':', '!', '?', '/']);
                    if raw.len() > (j + 1 - i) + 2 {
                        return Some(raw.to_string());
                    }
                }
            }
        }
        i += 1;
    }
    None
}

fn extract_valid_year(raw: &str) -> Option<u16> {
    let bytes = raw.as_bytes();
    for i in 0..bytes.len().saturating_sub(3) {
        let slice = &bytes[i..i + 4];
        if slice.iter().all(u8::is_ascii_digit) {
            if let Ok(s) = std::str::from_utf8(slice) {
                if let Ok(yr) = s.parse::<u16>() {
                    if (1900..=2100).contains(&yr) {
                        return Some(yr);
                    }
                }
            }
        }
    }
    None
}

fn clean_meta_text(raw: &str) -> String {
    raw.split_whitespace()
        .filter(|tok| !tok.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
        .trim()
        .to_string()
}

fn truncate_chars(s: &str, max_chars: usize) -> String {
    s.chars().take(max_chars).collect()
}

fn push_keywords(target: &mut Vec<String>, raw: &str) {
    for part in raw.split([',', ';', '，', '；', '\n']) {
        let clean = clean_meta_text(part);
        if clean.is_empty() || clean.len() > 64 {
            continue;
        }
        if !target.iter().any(|existing| existing.eq_ignore_ascii_case(&clean)) {
            target.push(clean);
            if target.len() >= 16 {
                break;
            }
        }
    }
}

fn is_useful_title(t: &str) -> bool {
    let trimmed = t.trim();
    if trimmed.len() < 4 {
        return false;
    }
    let low = trimmed.to_ascii_lowercase();
    if matches!(
        low.as_str(),
        "untitled" | "document" | "pdf" | "arxiv" | "microsoft word" | "presentation" | "slide 1"
    ) {
        return false;
    }
    if low.starts_with("microsoft word -") || low.ends_with(".doc") || low.ends_with(".docx") {
        return false;
    }
    true
}

fn is_useful_author(a: &str) -> bool {
    let trimmed = a.trim();
    if trimmed.len() < 2 {
        return false;
    }
    let low = trimmed.to_ascii_lowercase();
    !matches!(low.as_str(), "unknown" | "author" | "admin" | "administrator" | "user")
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

    #[test]
    fn extracts_xmp_metadata_with_doi_venue_and_keywords() {
        let pdf = br#"%PDF-1.7
1 0 obj << /Type /Metadata /Subtype /XML /Length 500 >> stream
<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
    <rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/" xmlns:pdf="http://ns.adobe.com/pdf/1.3/">
      <dc:title><rdf:Alt><rdf:li xml:lang="x-default">Single-Atom Rh &amp; Co Hydroformylation</rdf:li></rdf:Alt></dc:title>
      <dc:creator><rdf:Seq><rdf:li>Alice Chen</rdf:li><rdf:li>Bob Wang</rdf:li></rdf:Seq></dc:creator>
      <prism:publicationName>Journal of the American Chemical Society</prism:publicationName>
      <prism:doi>10.1021/jacs.5c07586</prism:doi>
      <prism:coverDate>2025-07-14</prism:coverDate>
      <dc:description><rdf:Alt><rdf:li>We demonstrate isolated Rh-Co dual-atom sites with remarkable selectivity for olefin hydroformylation.</rdf:li></rdf:Alt></dc:description>
      <pdf:Keywords>hydroformylation; single-atom, Rh-Co</pdf:Keywords>
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta>
endstream endobj
%%EOF"#;

        let meta = extract_pdf_metadata(pdf);
        assert_eq!(meta.title, "Single-Atom Rh & Co Hydroformylation");
        assert_eq!(meta.authors, "Alice Chen, Bob Wang");
        assert_eq!(meta.venue, "Journal of the American Chemical Society");
        assert_eq!(meta.doi, "10.1021/jacs.5c07586");
        assert_eq!(meta.year, Some(2025));
        assert!(meta.abstract_text.contains("isolated Rh-Co dual-atom"));
        assert_eq!(meta.keywords, vec!["hydroformylation", "single-atom", "Rh-Co"]);
        assert!(meta.source_method.contains("xmp"));
    }

    #[test]
    fn extracts_info_dict_utf16be_and_infers_venue_from_doi() {
        let mut pdf = Vec::new();
        pdf.extend_from_slice(b"%PDF-1.5\n1 0 obj << ");
        // UTF-16BE for "Catalysis\nReview"
        pdf.extend_from_slice(b"/Title <FEFF0043006100740061006C00790073006900730020005200650076006900650077> ");
        pdf.extend_from_slice(b"/Author (L. Chen\\054 Y. Wang) ");
        pdf.extend_from_slice(b"/Subject (DOI: 10.1002/anie.202601234. Study of cobalt catalysts in hydroformylation.) ");
        pdf.extend_from_slice(b"/CreationDate (D:20260301120000Z) >> endobj\n%%EOF");

        let meta = extract_pdf_metadata(&pdf);
        assert_eq!(meta.title, "Catalysis Review");
        assert_eq!(meta.authors, "L. Chen, Y. Wang");
        assert_eq!(meta.doi, "10.1002/anie.202601234");
        assert_eq!(meta.venue, "Angew. Chem. Int. Ed.");
        assert_eq!(meta.year, Some(2026));
        assert!(meta.abstract_text.contains("Study of cobalt catalysts"));
    }

    #[test]
    fn falls_back_to_uncompressed_stream_text_and_handles_empty_pdf() {
        let pdf = br#"%PDF-1.4
1 0 obj << /Title (Untitled) >> endobj
2 0 obj << /Length 120 >>
stream
BT (Abstract) Tj (This paper investigates heterogeneous rhodium catalysis for selective alkene conversion.) Tj ET
endstream
endobj
%%EOF"#;
        let meta = extract_pdf_metadata(pdf);
        assert!(meta.title.is_empty(), "junk title Untitled should be filtered");
        assert!(meta.abstract_text.contains("heterogeneous rhodium catalysis"));
        assert!(meta.source_method.contains("stream-text"));

        let empty = extract_pdf_metadata(b"");
        assert_eq!(empty.title, "");
        assert_eq!(empty.year, None);
    }

    #[test]
    fn rejects_citation_strings_as_fake_abstracts() {
        for fake in [
            "Angewandte Chemie 2024.136:e202411086",
            "Angewandte Chemie International Edition 2024.63:e202411086",
            "J. Am. Chem. Soc. 2025, 147, 12345-12356",
            "Zitierweise: Angew. Chem. Int. Ed. 2024, 63, e202411086",
            "DOI: 10.1002/ange.202411086",
            "通过本机 PDF 对话框导入到「待整理」列表。",
        ] {
            assert!(!is_useful_abstract(fake), "should reject fake abstract: {fake}");
        }

        for real in [
            "Study of cobalt catalysts in hydroformylation.",
            "We demonstrate isolated Rh-Co dual-atom sites with remarkable selectivity for olefin hydroformylation.",
            "本文报道了通过锆基框架限域双膦配体构建单膦铑活性位点实现温和条件下烯烃高效氢甲酰化的催化机制。",
        ] {
            assert!(is_useful_abstract(real), "should accept real abstract: {real}");
        }

        let wiley_pdf = br#"%PDF-1.7
1 0 obj << /Type /Metadata /Subtype /XML /Length 300 >> stream
<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
    <rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/">
      <dc:description><rdf:Alt><rdf:li>Angewandte Chemie 2024.136:e202411086</rdf:li></rdf:Alt></dc:description>
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta>
endstream endobj
2 0 obj << /Subject (Angewandte Chemie 2024.136:e202411086) >> endobj
%%EOF"#;
        let meta = extract_pdf_metadata(wiley_pdf);
        assert!(
            meta.abstract_text.is_empty(),
            "Wiley citation string must not become abstract_text, got: {}",
            meta.abstract_text
        );
    }

    #[test]
    fn handles_binary_streams_objstm_and_utf8_xmp_without_panicking() {
        let mut pdf = Vec::new();
        // Standard binary PDF header marker with bytes >= 0x80
        pdf.extend_from_slice(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n");
        // FlateDecode ObjStm containing an odd run of high bytes (>= 0x80) so legacy
        // UTF-8 Latin-1 slicing (`kw - 260` / `kw - 3`) lands inside a continuation byte.
        pdf.extend_from_slice(
            b"1 0 obj << /Type /ObjStm /Filter /FlateDecode /Length 401 >>\nstream\n",
        );
        for i in 0..401u16 {
            pdf.push((0x80 + (i % 128)) as u8);
        }
        pdf.extend_from_slice(b"\nendstream\nendobj\n");
        // Fake stream keyword right after high bytes to trigger the legacy `kw - 260` panic
        pdf.extend_from_slice(b"2 0 obj << /Filter /FlateDecode >>\nstream\n");
        pdf.extend_from_slice(&[0xc5, 0xb5, 0x8a, 0xa2, 0xfe]);
        pdf.extend_from_slice(b"\nendstream\nendobj\n");
        // Info dictionary positioned after binary bytes (legacy offset mismatch broke extraction)
        pdf.extend_from_slice(
            b"86 0 obj\n<< /Author (Hadi Tavassol; Wujing Xian) /DOI (https://doi.org/10.48550/arXiv.2612.28288) /Title (Chemically Grounded Agentic Molecular Structure Elucidation) >>\nendobj\n",
        );
        // UTF-8 XMP packet with non-ASCII character (em-dash) and xmp:MetadataDate
        let xmp = "<x:xmpmeta xmlns:x=\"adobe:ns:meta/\"><rdf:RDF xmlns:rdf=\"http://www.w3.org/1999/02/22-rdf-syntax-ns#\">\
<rdf:Description xmlns:dc=\"http://purl.org/dc/elements/1.1/\" xmlns:xmp=\"http://ns.adobe.com/xap/1.0/\" xmp:MetadataDate=\"2026-12-21T02:13:40.838807+00:00\">\
<dc:title><rdf:Alt><rdf:li xml:lang=\"x-default\">Chemically Grounded \u{2014} Agentic NMR Elucidation</rdf:li></rdf:Alt></dc:title>\
</rdf:Description></rdf:RDF></x:xmpmeta>";
        pdf.extend_from_slice(
            format!("87 0 obj << /Type /Metadata /Subtype /XML /Length {} >>\nstream\n", xmp.len())
                .as_bytes(),
        );
        pdf.extend_from_slice(xmp.as_bytes());
        pdf.extend_from_slice(b"\nendstream\nendobj\n");
        // Trailing uncompressed content stream after >400 high bytes (latin.len() > bytes.len())
        pdf.extend_from_slice(b"88 0 obj << /Length 140 >>\nstream\nBT (Abstract) Tj (We present a chemically grounded agentic nuclear magnetic resonance pipeline for molecular structure elucidation.) Tj ET\nendstream\nendobj\n%%EOF\n");

        let meta = extract_pdf_metadata(&pdf);
        assert_eq!(meta.title, "Chemically Grounded \u{2014} Agentic NMR Elucidation");
        assert_eq!(meta.authors, "Hadi Tavassol; Wujing Xian");
        assert_eq!(meta.doi, "10.48550/arXiv.2612.28288");
        assert_eq!(meta.venue, "arXiv");
        assert_eq!(meta.year, Some(2026));
        assert!(meta
            .abstract_text
            .contains("chemically grounded agentic nuclear magnetic resonance"));
    }
}
