import {
  readPdfBytes,
  updatePaperMetadata,
  type Paper,
  type PaperMetadataPatch,
} from "./ipc";
import { loadPdfJs } from "./pdf_viewer";

const PLACEHOLDER_AUTHORS = "本地导入 · 待提取作者";
const PLACEHOLDER_VENUE = "Local PDF";
const PLACEHOLDER_ABSTRACT = "通过本机 PDF 对话框导入到「待整理」列表。";

const DOI_RE = /\b(10\.\d{4,9}\/[^\s<>"'()[\]{}]+)\b/i;

const JUNK_TITLE_RE = /^(?:untitled|document|pdf|arxiv|microsoft\s+word.*|presentation|slide\s*\d+|.*\.docx?)$/i;

interface TextRun {
  str: string;
  x: number;
  y: number;
  h: number;
}

interface GroupedLine {
  text: string;
  y: number;
  maxH: number;
  avgH: number;
}

/** Returns `true` when `raw` looks like a substantive paper abstract rather than a placeholder or journal citation string. */
export function isUsefulAbstract(raw: string): boolean {
  const clean = cleanText(raw);
  if (!clean || clean === PLACEHOLDER_ABSTRACT) return false;
  const cjkCount = (clean.match(/[\u4E00-\u9FFF]/g) ?? []).length;
  const wordCount = clean
    .split(/\s+/)
    .filter((tok) => /[A-Za-z]/.test(tok)).length;
  if (cjkCount < 18 && (clean.length < 40 || wordCount < 5)) {
    return false;
  }
  const lower = clean.toLowerCase();
  for (const prefix of [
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
  ]) {
    if (lower.startsWith(prefix)) return false;
  }
  if (cjkCount < 18 && wordCount < 18) {
    if (
      /\b(?:19|20)\d{2}[.,;\s]+\d{1,4}\s*[:,]\s*(?:e?\d{2,}|\d+[-–]\d+)/i.test(clean) ||
      /\be20\d{5,}\b/i.test(clean) ||
      /\b(?:issn|isbn|vol\.|pp\.)\b/i.test(lower) ||
      clean.includes("©") ||
      (wordCount < 14 && DOI_RE.test(clean))
    ) {
      return false;
    }
  }
  return true;
}

/** Returns true when a paper has a local PDF attached and still carries placeholder or fake citation metadata. */
export function paperNeedsMetadataExtraction(paper: Paper): boolean {
  if (!paper.pdf_path) return false;
  return (
    paper.authors.trim() === PLACEHOLDER_AUTHORS ||
    paper.authors.trim() === "" ||
    paper.venue.trim() === PLACEHOLDER_VENUE ||
    paper.venue.trim() === "" ||
    !isUsefulAbstract(paper.abstract_text)
  );
}

function cleanText(raw: string): string {
  return raw.replace(/\s+/g, " ").trim();
}

function isUsefulTitle(raw: string): boolean {
  const c = cleanText(raw);
  if (c.length < 6) return false;
  if (JUNK_TITLE_RE.test(c)) return false;
  return true;
}

function isUsefulAuthor(raw: string): boolean {
  const c = cleanText(raw);
  if (c.length < 3) return false;
  if (/^(?:unknown|author|admin|administrator|user)$/i.test(c)) return false;
  return true;
}

function inferVenueFromDoi(doi: string): string | undefined {
  const low = doi.trim().toLowerCase();
  if (low.startsWith("10.1021/jacs")) return "J. Am. Chem. Soc.";
  if (low.startsWith("10.1021/acscatal")) return "ACS Catal.";
  if (low.startsWith("10.1021/acsnano")) return "ACS Nano";
  if (low.startsWith("10.1021/acs.")) return "ACS Journals";
  if (low.startsWith("10.1002/anie")) return "Angew. Chem. Int. Ed.";
  if (low.startsWith("10.1002/adma")) return "Adv. Mater.";
  if (low.startsWith("10.1038/s41929")) return "Nat. Catal.";
  if (low.startsWith("10.1038/s41467")) return "Nat. Commun.";
  if (low.startsWith("10.1038/")) return "Nature Portfolio";
  if (low.startsWith("10.1016/j.cej")) return "Chem. Eng. J.";
  if (low.startsWith("10.1016/j.apcatb")) return "Appl. Catal. B";
  if (low.startsWith("10.1016/j.jcat")) return "J. Catal.";
  if (low.startsWith("10.1016/")) return "Elsevier";
  if (low.startsWith("10.1039/")) return "RSC";
  if (low.startsWith("10.1126/science")) return "Science";
  if (low.startsWith("10.1126/sciadv")) return "Sci. Adv.";
  if (low.startsWith("10.48550/arxiv")) return "arXiv";
  return undefined;
}

function normalizeDoi(raw: string): string | undefined {
  const m = DOI_RE.exec(raw);
  if (!m) return undefined;
  const cleaned = m[1].replace(/[.,;:!?/]+$/, "");
  return cleaned.length > 9 ? cleaned : undefined;
}

function extractValidYear(raw: string): number | undefined {
  const matches = raw.match(/\b(19\d{2}|20\d{2}|2100)\b/g);
  if (!matches) return undefined;
  for (const m of matches) {
    const n = Number(m);
    if (n >= 1900 && n <= 2100) return n;
  }
  return undefined;
}

function groupTextItemsIntoLines(items: Array<unknown>): GroupedLine[] {
  const runs: TextRun[] = [];
  for (const raw of items) {
    if (!raw || typeof raw !== "object" || !("str" in raw)) continue;
    const item = raw as { str?: unknown; transform?: unknown; height?: unknown };
    const text = typeof item.str === "string" ? item.str : "";
    if (!text.trim()) continue;
    const tr = Array.isArray(item.transform) ? (item.transform as number[]) : [10, 0, 0, 10, 0, 0];
    const h = Math.max(
      Math.abs(Number(item.height) || 0),
      Math.hypot(Number(tr[0]) || 0, Number(tr[1]) || 0),
      Math.hypot(Number(tr[2]) || 0, Number(tr[3]) || 0),
    );
    runs.push({
      str: text,
      x: Number(tr[4]) || 0,
      y: Number(tr[5]) || 0,
      h: h > 0 ? h : 10,
    });
  }

  // Sort top-to-bottom (descending PDF y), then left-to-right
  runs.sort((a, b) => b.y - a.y || a.x - b.x);

  const lines: Array<{ runs: TextRun[]; y: number }> = [];
  for (const run of runs) {
    const tol = Math.max(2.5, Math.min(run.h * 0.45, 7));
    const bucket = lines.find((ln) => Math.abs(ln.y - run.y) <= tol);
    if (bucket) {
      bucket.runs.push(run);
    } else {
      lines.push({ runs: [run], y: run.y });
    }
  }

  return lines
    .map((ln) => {
      ln.runs.sort((a, b) => a.x - b.x);
      let joined = "";
      let prevEndX = -Infinity;
      for (const r of ln.runs) {
        if (joined && r.x - prevEndX > r.h * 0.18 && !joined.endsWith(" ") && !r.str.startsWith(" ")) {
          joined += " ";
        }
        joined += r.str;
        prevEndX = r.x + r.str.length * r.h * 0.48;
      }
      const maxH = Math.max(...ln.runs.map((r) => r.h));
      const avgH = ln.runs.reduce((s, r) => s + r.h, 0) / ln.runs.length;
      return {
        text: cleanText(joined),
        y: ln.y,
        maxH,
        avgH,
      };
    })
    .filter((ln) => ln.text.length > 0);
}

function splitKeywords(raw: string): string[] {
  const out: string[] = [];
  for (const part of raw.split(/[,;，；\n]/)) {
    const clean = cleanText(part).replace(/^[•·\-–—]+\s*/, "");
    if (!clean || clean.length > 64) continue;
    if (!out.some((e) => e.toLowerCase() === clean.toLowerCase())) {
      out.push(clean);
      if (out.length >= 16) break;
    }
  }
  return out;
}

function looksLikeHeaderNoise(line: string): boolean {
  if (line.length < 4) return true;
  if (/^(?:received|accepted|published|available online|copyright|©|page \d+|downloaded from|see discussions)/i.test(line)) {
    return true;
  }
  if (/^https?:\/\//i.test(line)) return true;
  return false;
}

function looksLikeAffiliationOrBodyStart(line: string): boolean {
  return /^(?:abstract|摘要|keywords?|key\s+words?|关键词|introduction|1\.\s+introduction|correspond|email|e-mail|department|university|institute|school|college|laboratory|center for|key laboratory|a\s+college)/i.test(
    line,
  );
}

function inferVenueFromText(text: string): string | undefined {
  const candidates: Array<[RegExp, string]> = [
    [/journal of the american chemical society|\bj\.?\s*am\.?\s*chem\.?\s*soc\.?/i, "J. Am. Chem. Soc."],
    [/angewandte chemie|\bangew\.?\s*chem\.?/i, "Angew. Chem. Int. Ed."],
    [/\bnature catalysis\b|\bnat\.?\s*catal\.?/i, "Nat. Catal."],
    [/\bnature communications\b|\bnat\.?\s*commun\.?/i, "Nat. Commun."],
    [/\bacs catalysis\b|\bacs catal\.?/i, "ACS Catal."],
    [/\bacs nano\b/i, "ACS Nano"],
    [/chemical engineering journal|\bchem\.?\s*eng\.?\s*j\.?/i, "Chem. Eng. J."],
    [/applied catalysis b|\bappl\.?\s*catal\.?\s*b/i, "Appl. Catal. B"],
    [/journal of catalysis|\bj\.?\s*catal\.?/i, "J. Catal."],
    [/advanced materials|\badv\.?\s*mater\.?/i, "Adv. Mater."],
    [/\bscience advances\b|\bsci\.?\s*adv\.?/i, "Sci. Adv."],
    [/\barxiv:\s*\d{4}\.\d{4,5}/i, "arXiv"],
  ];
  for (const [re, name] of candidates) {
    if (re.test(text)) return name;
  }
  return undefined;
}

function extractAbstractFromLines(lines: GroupedLine[]): string | undefined {
  const absIdx = lines.findIndex((ln) => /^(?:abstract|摘要)\b[:.\s—–-]*/i.test(ln.text));
  if (absIdx >= 0) {
    const collected: string[] = [];
    const firstRemainder = lines[absIdx].text.replace(/^(?:abstract|摘要)\b[:.\s—–-]*/i, "").trim();
    if (firstRemainder) collected.push(firstRemainder);
    for (let i = absIdx + 1; i < Math.min(lines.length, absIdx + 24); i += 1) {
      const t = lines[i].text;
      if (/^(?:keywords?|key\s+words?|关键词|1[.\s]+introduction|introduction|toc|graphical abstract|©|\*corresponding)/i.test(t)) {
        break;
      }
      if (t.length < 3) continue;
      collected.push(t);
      if (collected.join(" ").length >= 1100) break;
    }
    const joined = cleanText(collected.join(" "));
    if (isUsefulAbstract(joined)) return joined.slice(0, 1200);
  }
  // Fallback: collect largest-body text block skipping obvious header noise
  const bodyLines = lines
    .filter((ln) => !looksLikeHeaderNoise(ln.text) && ln.text.length >= 28)
    .slice(0, 12)
    .map((ln) => ln.text);
  const fallback = cleanText(bodyLines.join(" "));
  return isUsefulAbstract(fallback) ? fallback.slice(0, 1000) : undefined;
}

function extractKeywordsFromLines(lines: GroupedLine[]): string[] | undefined {
  const kwIdx = lines.findIndex((ln) => /^(?:keywords?|key\s+words?|关键词)\s*[:：]/i.test(ln.text));
  if (kwIdx < 0) return undefined;
  let combined = lines[kwIdx].text.replace(/^(?:keywords?|key\s+words?|关键词)\s*[:：]/i, "");
  if (combined.length < 32 && kwIdx + 1 < lines.length && lines[kwIdx + 1].text.length < 120) {
    if (!/^(?:1[.\s]+introduction|introduction|abstract)/i.test(lines[kwIdx + 1].text)) {
      combined += `, ${lines[kwIdx + 1].text}`;
    }
  }
  const parsed = splitKeywords(combined);
  return parsed.length > 0 ? parsed : undefined;
}

/**
 * Extract bibliographic metadata and abstract excerpt completely offline using bundled `pdfjs-dist`.
 * Covers compressed `/ObjStm`, CIDFont / ToUnicode CMaps, and PDFs without XMP packets.
 */
export async function extractPdfMetadataWithPdfJs(rawBuf: ArrayBuffer): Promise<PaperMetadataPatch> {
  const pdfjsLib = await loadPdfJs();
  const loadingTask = pdfjsLib.getDocument({ data: new Uint8Array(rawBuf.slice(0)) });
  const doc = await loadingTask.promise;
  try {
    const patch: PaperMetadataPatch = {};

    // 1. Document Info & XMP metadata
    try {
      const md = await doc.getMetadata();
      const info = (md.info ?? {}) as Record<string, unknown>;
      const infoTitle = typeof info.Title === "string" ? cleanText(info.Title) : "";
      if (isUsefulTitle(infoTitle)) patch.title = infoTitle;

      const infoAuthor = typeof info.Author === "string" ? cleanText(info.Author) : "";
      if (isUsefulAuthor(infoAuthor)) patch.authors = infoAuthor;

      const infoSubj = typeof info.Subject === "string" ? cleanText(info.Subject) : "";
      if (infoSubj) {
        const subjDoi = normalizeDoi(infoSubj);
        if (subjDoi) patch.doi = subjDoi;
        const cleanedSubj = /^doi:/i.test(infoSubj) && subjDoi
          ? infoSubj.slice(infoSubj.toLowerCase().indexOf(subjDoi.toLowerCase()) + subjDoi.length).replace(/^[.,;:\s]+/, "")
          : infoSubj;
        if (isUsefulAbstract(cleanedSubj)) {
          patch.abstract_text = cleanedSubj.slice(0, 1200);
        }
      }

      const infoKw = typeof info.Keywords === "string" ? splitKeywords(info.Keywords) : [];
      if (infoKw.length > 0) patch.keywords = infoKw;

      for (const dateVal of [info.CreationDate, info.ModDate]) {
        if (!patch.year && typeof dateVal === "string") {
          const yr = extractValidYear(dateVal);
          if (yr) patch.year = yr;
        }
      }

      const xmp = md.metadata as { get?: (name: string) => unknown } | null;
      if (xmp && typeof xmp.get === "function") {
        const xmpTitle = xmp.get("dc:title");
        if (!patch.title && typeof xmpTitle === "string" && isUsefulTitle(xmpTitle)) {
          patch.title = cleanText(xmpTitle);
        }
        const xmpCreator = xmp.get("dc:creator");
        if (!patch.authors) {
          if (Array.isArray(xmpCreator)) {
            const joined = cleanText(xmpCreator.map(String).join(", "));
            if (isUsefulAuthor(joined)) patch.authors = joined;
          } else if (typeof xmpCreator === "string" && isUsefulAuthor(xmpCreator)) {
            patch.authors = cleanText(xmpCreator);
          }
        }
        const xmpVenue = xmp.get("prism:publicationname") ?? xmp.get("prism:publicationName");
        if (!patch.venue && typeof xmpVenue === "string" && cleanText(xmpVenue)) {
          patch.venue = cleanText(xmpVenue);
        }
        for (const k of ["prism:doi", "pdfx:doi", "dc:identifier"]) {
          if (!patch.doi) {
            const rawId = xmp.get(k);
            if (typeof rawId === "string") {
              const found = normalizeDoi(rawId);
              if (found) patch.doi = found;
            }
          }
        }
        for (const k of ["prism:coverdate", "xmp:createdate", "dc:date"]) {
          if (!patch.year) {
            const rawD = xmp.get(k);
            if (typeof rawD === "string") {
              const yr = extractValidYear(rawD);
              if (yr) patch.year = yr;
            }
          }
        }
        const xmpDesc = xmp.get("dc:description");
        if (!patch.abstract_text && typeof xmpDesc === "string" && isUsefulAbstract(xmpDesc)) {
          patch.abstract_text = cleanText(xmpDesc).slice(0, 1200);
        }
      }
    } catch {
      // Proceed with text-layer extraction even if embedded metadata is missing/malformed
    }

    // 2. First 2 pages text layer extraction
    const pagesToRead = Math.min(doc.numPages, 2);
    const page1Lines: GroupedLine[] = [];
    const allLines: GroupedLine[] = [];
    for (let pageNo = 1; pageNo <= pagesToRead; pageNo += 1) {
      const page = await doc.getPage(pageNo);
      const tc = await page.getTextContent();
      const lines = groupTextItemsIntoLines(tc.items);
      if (pageNo === 1) page1Lines.push(...lines);
      allLines.push(...lines);
    }

    const joinedAll = allLines.map((ln) => ln.text).join("\n");

    // Largest font lines on page 1 -> title candidate
    if (!patch.title && page1Lines.length > 0) {
      const topCandidates = page1Lines.slice(0, 16).filter((ln) => !looksLikeHeaderNoise(ln.text));
      if (topCandidates.length > 0) {
        const maxFont = Math.max(...topCandidates.map((ln) => ln.maxH));
        const titleLines: GroupedLine[] = [];
        for (const ln of topCandidates) {
          if (ln.maxH >= maxFont * 0.86) {
            titleLines.push(ln);
          } else if (titleLines.length > 0) {
            break;
          }
        }
        const candidateTitle = cleanText(titleLines.map((ln) => ln.text).join(" "));
        if (isUsefulTitle(candidateTitle)) {
          patch.title = candidateTitle.slice(0, 260);
        }
      }
    }

    // Authors: lines immediately below title and before affiliation / abstract
    if (!patch.authors && page1Lines.length > 1) {
      const titleLower = (patch.title ?? "").toLowerCase();
      let startIdx = 0;
      if (titleLower) {
        for (let i = 0; i < Math.min(page1Lines.length, 16); i += 1) {
          if (titleLower.includes(page1Lines[i].text.toLowerCase().slice(0, 18))) {
            startIdx = i + 1;
          }
        }
      }
      const authorLines: string[] = [];
      for (let i = startIdx; i < Math.min(page1Lines.length, startIdx + 5); i += 1) {
        const t = page1Lines[i].text;
        if (looksLikeHeaderNoise(t)) continue;
        if (looksLikeAffiliationOrBodyStart(t) || t.length > 160) break;
        if (/[,;，]|and\s+[A-Z]|[*†‡§\d]/i.test(t) || (t.split(" ").length >= 2 && t.split(" ").length <= 8)) {
          authorLines.push(t);
          if (authorLines.join(" ").length > 180) break;
        }
      }
      const candidateAuthors = cleanText(authorLines.join(", "))
        .replace(/[*†‡§]+/g, "")
        .replace(/\s+,/g, ",");
      if (isUsefulAuthor(candidateAuthors)) {
        patch.authors = candidateAuthors.slice(0, 240);
      }
    }

    if (!patch.doi) {
      const doi = normalizeDoi(joinedAll);
      if (doi) patch.doi = doi;
    }

    if (!patch.venue) {
      const fromText = inferVenueFromText(joinedAll);
      const fromDoi = patch.doi ? inferVenueFromDoi(patch.doi) : undefined;
      if (fromDoi) patch.venue = fromDoi;
      else if (fromText) patch.venue = fromText;
    }

    if (!patch.year) {
      const yr = extractValidYear(page1Lines.slice(0, 18).map((l) => l.text).join(" ")) ?? extractValidYear(joinedAll);
      if (yr) patch.year = yr;
    }

    if (!patch.keywords) {
      const kws = extractKeywordsFromLines(allLines);
      if (kws) patch.keywords = kws;
    }

    if (!patch.abstract_text) {
      const abs = extractAbstractFromLines(allLines);
      if (abs) patch.abstract_text = abs;
    }

    return patch;
  } finally {
    await loadingTask.destroy();
  }
}

function hasAnyPatchField(patch: PaperMetadataPatch): boolean {
  return Boolean(
    patch.title?.trim() ||
      patch.title_zh?.trim() ||
      patch.authors?.trim() ||
      patch.venue?.trim() ||
      patch.year ||
      patch.doi?.trim() ||
      patch.abstract_text?.trim() ||
      (patch.keywords && patch.keywords.length > 0),
  );
}

/**
 * Reads a paper's local PDF bytes, extracts metadata offline via `pdfjs-dist`,
 * and persists bibliographic updates (never touching `handwritten_note` or `categories`).
 */
export async function enrichPaperMetadataOffline(paper: Paper): Promise<Paper | null> {
  if (!paper.pdf_path) return null;
  const rawBuf = await readPdfBytes(paper.id);
  const extracted = await extractPdfMetadataWithPdfJs(rawBuf);
  if (!hasAnyPatchField(extracted)) return null;

  // Keep existing rich fields unless they are missing or still placeholders
  const patch: PaperMetadataPatch = {};
  if (extracted.title && (!paper.title.trim() || paper.title.startsWith("导入文献 ") || paper.authors === PLACEHOLDER_AUTHORS)) {
    patch.title = extracted.title;
    if (!paper.title_zh.trim() || paper.title_zh === paper.title) {
      patch.title_zh = extracted.title;
    }
  }
  if (extracted.authors && (!paper.authors.trim() || paper.authors === PLACEHOLDER_AUTHORS)) {
    patch.authors = extracted.authors;
  }
  if (extracted.venue && (!paper.venue.trim() || paper.venue === PLACEHOLDER_VENUE)) {
    patch.venue = extracted.venue;
  }
  if (extracted.year && (paper.venue === PLACEHOLDER_VENUE || paper.authors === PLACEHOLDER_AUTHORS || !paper.year)) {
    patch.year = extracted.year;
  }
  if (extracted.doi && !paper.doi.trim()) {
    patch.doi = extracted.doi;
  }
  if (
    extracted.abstract_text &&
    isUsefulAbstract(extracted.abstract_text) &&
    !isUsefulAbstract(paper.abstract_text)
  ) {
    patch.abstract_text = extracted.abstract_text;
  }
  if (extracted.keywords && extracted.keywords.length > 0 && paper.keywords.length === 0) {
    patch.keywords = extracted.keywords;
  }

  if (!hasAnyPatchField(patch)) return null;
  return await updatePaperMetadata(paper.id, patch);
}
