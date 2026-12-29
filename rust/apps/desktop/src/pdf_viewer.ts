import type * as PdfJsType from "pdfjs-dist";
import { readPdfBytes, readTranslatedPdfBytes, type HighlightSide, type PdfHighlight } from "./ipc";

type PdfJsModule = typeof PdfJsType;

let pdfJsPromise: Promise<PdfJsModule> | null = null;

export async function loadPdfJs(): Promise<PdfJsModule> {
  if (!pdfJsPromise) {
    pdfJsPromise = Promise.all([
      import("pdfjs-dist"),
      import("pdfjs-dist/build/pdf.worker.min.mjs?url"),
    ])
      .then(([lib, workerMod]) => {
        lib.GlobalWorkerOptions.workerSrc = workerMod.default;
        return lib;
      })
      .catch((err) => {
        pdfJsPromise = null;
        throw err;
      });
  }
  return pdfJsPromise;
}

const MAX_CACHED_DOCS = 3;
const MAX_CACHED_AI_TEXTS = 4;
const MAX_AI_PAGES = 250;
const MAX_AI_PAGE_CHARS = 12000;
const MAX_RENDERED_PAGES = 6;
const EVICT_PAGE_DISTANCE = 3;

export interface PdfPageTextEntry {
  page: number;
  text: string;
  heading: string;
}

export interface SmartPdfContextResult {
  text: string;
  mode: "full" | "smart";
  includedPages: number[];
  totalPages: number;
  note: string;
}

interface DocCacheEntry {
  key: string;
  doc: PdfJsType.PDFDocumentProxy;
  pendingDestroy: boolean;
}

const docCache = new Map<string, DocCacheEntry>();
const docRefCounts = new Map<string, number>();
const aiTextCache = new Map<string, string>();
const aiPagesCache = new Map<string, PdfPageTextEntry[]>();

export const pdfViewerState = {
  paperId: "",
  pageNum: 1,
  numPages: 0,
  transPageNum: 1,
  transNumPages: 0,
  scale: 1.25,
  loading: false,
  error: "",
  transLoading: false,
  transError: "",
};

function cacheKey(paperId: string, side: HighlightSide): string {
  return `${paperId}::${side}`;
}

function destroyDocEntry(entry: DocCacheEntry): void {
  void entry.doc.loadingTask.destroy().catch(() => {});
}

function evictLruDocs(): void {
  while (docCache.size > MAX_CACHED_DOCS) {
    let evictedKey: string | null = null;
    for (const [k, entry] of docCache.entries()) {
      if ((docRefCounts.get(k) ?? 0) === 0) {
        evictedKey = k;
        docCache.delete(k);
        destroyDocEntry(entry);
        break;
      }
    }
    if (!evictedKey) break;
  }
}

export function invalidatePdfCache(paperId?: string, side?: HighlightSide): void {
  const dropKey = (key: string) => {
    const entry = docCache.get(key);
    if (!entry) return;
    docCache.delete(key);
    if ((docRefCounts.get(key) ?? 0) === 0) {
      destroyDocEntry(entry);
    } else {
      entry.pendingDestroy = true;
    }
  };
  if (!paperId) {
    for (const key of Array.from(docCache.keys())) {
      dropKey(key);
    }
    aiTextCache.clear();
    aiPagesCache.clear();
    return;
  }
  if (side) {
    dropKey(cacheKey(paperId, side));
    const prefix = `${paperId}::${side}::`;
    for (const k of Array.from(aiTextCache.keys())) {
      if (k.startsWith(prefix)) aiTextCache.delete(k);
    }
    aiPagesCache.delete(cacheKey(paperId, side));
  } else {
    dropKey(cacheKey(paperId, "Original"));
    dropKey(cacheKey(paperId, "Translated"));
    const prefix = `${paperId}::`;
    for (const k of Array.from(aiTextCache.keys())) {
      if (k.startsWith(prefix)) aiTextCache.delete(k);
    }
    aiPagesCache.delete(cacheKey(paperId, "Original"));
    aiPagesCache.delete(cacheKey(paperId, "Translated"));
  }
}

async function acquireDoc(
  pdfjsLib: PdfJsModule,
  paperId: string,
  side: HighlightSide,
): Promise<DocCacheEntry> {
  const key = cacheKey(paperId, side);
  const hit = docCache.get(key);
  if (hit) {
    // Refresh LRU position
    docCache.delete(key);
    docCache.set(key, hit);
    docRefCounts.set(key, (docRefCounts.get(key) ?? 0) + 1);
    return hit;
  }
  const rawBuf =
    side === "Translated" ? await readTranslatedPdfBytes(paperId) : await readPdfBytes(paperId);
  const loadingTask = pdfjsLib.getDocument({ data: new Uint8Array(rawBuf) });
  const doc = await loadingTask.promise;
  const existing = docCache.get(key);
  if (existing) {
    void doc.loadingTask.destroy().catch(() => {});
    docCache.delete(key);
    docCache.set(key, existing);
    docRefCounts.set(key, (docRefCounts.get(key) ?? 0) + 1);
    return existing;
  }
  const entry: DocCacheEntry = { key, doc, pendingDestroy: false };
  docCache.set(key, entry);
  docRefCounts.set(key, (docRefCounts.get(key) ?? 0) + 1);
  evictLruDocs();
  return entry;
}

function releaseDoc(entry: DocCacheEntry): void {
  const nextCount = Math.max(0, (docRefCounts.get(entry.key) ?? 0) - 1);
  if (nextCount === 0) {
    docRefCounts.delete(entry.key);
    if (entry.pendingDestroy) {
      destroyDocEntry(entry);
    } else {
      evictLruDocs();
    }
  } else {
    docRefCounts.set(entry.key, nextCount);
  }
}

export function paintHighlightsForContainer(
  container: HTMLElement,
  side: HighlightSide,
  highlights: PdfHighlight[],
  selectedHighlightId: string | null = null,
): void {
  const stages = container.querySelectorAll<HTMLElement>(`.pdf-page-stage[data-side="${side}"]`);
  stages.forEach((stage) => {
    const pageNum = Number(stage.dataset.page || "1");
    const layer = stage.querySelector<HTMLElement>(".pdf-hl-layer");
    if (!layer) return;
    layer.innerHTML = "";
    const pageHighlights = highlights.filter((h) => h.side === side && h.page === pageNum);
    for (const hl of pageHighlights) {
      for (const rect of hl.rects_norm) {
        const div = document.createElement("div");
        div.className = `pdf-hl-rect${selectedHighlightId === hl.id ? " selected" : ""}`;
        div.dataset.color = hl.color;
        div.dataset.hlId = hl.id;
        div.style.left = `${(rect.x * 100).toFixed(3)}%`;
        div.style.top = `${(rect.y * 100).toFixed(3)}%`;
        div.style.width = `${(rect.w * 100).toFixed(3)}%`;
        div.style.height = `${(rect.h * 100).toFixed(3)}%`;
        if (hl.comment) {
          div.title = hl.comment;
        }
        layer.appendChild(div);
      }
    }
  });
}

export interface MountedPdfHandle {
  scrollToPage: (page: number) => void;
  setScale: (nextScale: number, syncGlobal?: boolean) => Promise<void>;
  fitWidth: (syncGlobal?: boolean) => Promise<number>;
  getScale: () => number;
  getBasePageWidth: () => number;
  dispose: () => void;
  getContainer: () => HTMLElement;
}

export async function mountPdfDocument(opts: {
  container: HTMLElement;
  paperId: string;
  side: HighlightSide;
  scale: number;
  initialPage?: number;
  isPrimaryStage?: boolean;
  getHighlights: () => PdfHighlight[];
  getSelectedHighlightId?: () => string | null;
  onStatusUpdate?: () => void;
  onPageChange?: (visiblePage: number, numPages: number) => void;
}): Promise<MountedPdfHandle | null> {
  const { container, paperId, side, getHighlights, getSelectedHighlightId, onStatusUpdate, onPageChange } = opts;
  const usePrimaryCanvasId = opts.isPrimaryStage ?? (side === "Original");
  let currentScale = opts.scale;
  let basePageWidth = 612;
  let disposed = false;
  let buildGen = 0;
  let observer: IntersectionObserver | null = null;
  let docEntry: DocCacheEntry | null = null;
  let refAcquired = false;
  const visiblePages = new Set<number>();
  const renderedPages = new Set<number>();
  const renderingPages = new Set<number>();
  const activeRenderTasks = new Map<number, PdfJsType.RenderTask>();

  const setStatusState = (loading: boolean, err: string) => {
    if (side === "Original") {
      pdfViewerState.paperId = paperId;
      pdfViewerState.loading = loading;
      pdfViewerState.error = err;
    } else {
      pdfViewerState.transLoading = loading;
      pdfViewerState.transError = err;
    }
    onStatusUpdate?.();
  };

  setStatusState(true, "");

  let pdfjsLib: PdfJsModule;
  try {
    pdfjsLib = await loadPdfJs();
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    setStatusState(false, msg);
    return null;
  }

  if (disposed || !container.isConnected) return null;

  try {
    docEntry = await acquireDoc(pdfjsLib, paperId, side);
    refAcquired = true;
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    setStatusState(false, msg);
    return null;
  }

  if (disposed || !container.isConnected) {
    if (refAcquired && docEntry) {
      refAcquired = false;
      releaseDoc(docEntry);
    }
    return null;
  }

  const doc = docEntry.doc;
  const numPages = doc.numPages;
  if (side === "Original") {
    pdfViewerState.numPages = numPages;
    pdfViewerState.pageNum = Math.max(1, Math.min(opts.initialPage ?? pdfViewerState.pageNum, numPages));
  } else {
    pdfViewerState.transNumPages = numPages;
    pdfViewerState.transPageNum = Math.max(1, Math.min(opts.initialPage ?? 1, numPages));
  }

  setStatusState(false, "");

  const evictOffscreenPages = () => {
    if (renderedPages.size <= MAX_RENDERED_PAGES) return;
    const centerPage = side === "Original" ? pdfViewerState.pageNum : pdfViewerState.transPageNum;
    const candidates = Array.from(renderedPages)
      .filter(
        (p) =>
          !visiblePages.has(p) &&
          !renderingPages.has(p) &&
          Math.abs(p - centerPage) > EVICT_PAGE_DISTANCE,
      )
      .sort((a, b) => Math.abs(b - centerPage) - Math.abs(a - centerPage));

    for (const p of candidates) {
      if (renderedPages.size <= MAX_RENDERED_PAGES) break;
      const stage = container.querySelector<HTMLElement>(
        `.pdf-page-stage[data-side="${side}"][data-page="${p}"]`,
      );
      if (stage) {
        const canvas = stage.querySelector<HTMLCanvasElement>(".pdf-page-canvas");
        if (canvas) {
          canvas.width = 0;
          canvas.height = 0;
        }
        const textLayerEl = stage.querySelector<HTMLElement>(".textLayer");
        if (textLayerEl) {
          textLayerEl.innerHTML = "";
        }
      }
      renderedPages.delete(p);
    }
  };

  const renderSinglePage = async (pageNumber: number, expectedGen = buildGen) => {
    if (
      disposed ||
      expectedGen !== buildGen ||
      renderedPages.has(pageNumber) ||
      renderingPages.has(pageNumber)
    ) {
      return;
    }
    const stage = container.querySelector<HTMLElement>(
      `.pdf-page-stage[data-side="${side}"][data-page="${pageNumber}"]`,
    );
    if (!stage) return;
    renderingPages.add(pageNumber);
    try {
      const page = await doc.getPage(pageNumber);
      if (disposed || expectedGen !== buildGen) return;
      const viewport = page.getViewport({ scale: currentScale });
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const wCss = Math.floor(viewport.width);
      const hCss = Math.floor(viewport.height);

      stage.style.width = `${wCss}px`;
      stage.style.height = `${hCss}px`;

      const canvas = stage.querySelector<HTMLCanvasElement>(".pdf-page-canvas");
      if (canvas) {
        canvas.width = Math.floor(viewport.width * dpr);
        canvas.height = Math.floor(viewport.height * dpr);
        canvas.style.width = `${wCss}px`;
        canvas.style.height = `${hCss}px`;
        const ctx = canvas.getContext("2d");
        if (ctx) {
          ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
          activeRenderTasks.get(pageNumber)?.cancel();
          const task = page.render({ canvasContext: ctx, viewport, canvas });
          activeRenderTasks.set(pageNumber, task);
          await task.promise;
          if (disposed || expectedGen !== buildGen) return;
          activeRenderTasks.delete(pageNumber);
        }
      }

      if (disposed || expectedGen !== buildGen) return;

      const textLayerEl = stage.querySelector<HTMLElement>(".textLayer");
      if (textLayerEl) {
        textLayerEl.innerHTML = "";
        textLayerEl.style.setProperty("--total-scale-factor", String(viewport.scale));
        const tl = new pdfjsLib.TextLayer({
          textContentSource: page.streamTextContent(),
          container: textLayerEl,
          viewport,
        });
        await tl.render();
      }

      if (disposed || expectedGen !== buildGen) return;
      renderedPages.add(pageNumber);
      evictOffscreenPages();
      paintHighlightsForContainer(
        container,
        side,
        getHighlights(),
        getSelectedHighlightId?.() ?? null,
      );
      onStatusUpdate?.();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (expectedGen === buildGen && !msg.includes("RenderingCancelledException") && !disposed) {
        setStatusState(false, msg);
      }
    } finally {
      if (expectedGen === buildGen) {
        renderingPages.delete(pageNumber);
      }
    }
  };

  const buildSheets = async () => {
    buildGen += 1;
    const myGen = buildGen;
    observer?.disconnect();
    visiblePages.clear();
    renderedPages.clear();
    renderingPages.clear();
    const prevTasks = Array.from(activeRenderTasks.values());
    activeRenderTasks.clear();
    prevTasks.forEach((t) => t.cancel());
    if (prevTasks.length > 0) {
      await Promise.allSettled(prevTasks.map((t) => t.promise));
    }
    if (disposed || myGen !== buildGen) return;

    const firstPage = await doc.getPage(1);
    if (disposed || myGen !== buildGen) return;
    basePageWidth = firstPage.getViewport({ scale: 1 }).width || 612;
    const defaultVp = firstPage.getViewport({ scale: currentScale });
    const defW = Math.floor(defaultVp.width);
    const defH = Math.floor(defaultVp.height);

    container.querySelectorAll<HTMLCanvasElement>(".pdf-page-canvas").forEach((c) => {
      c.width = 0;
      c.height = 0;
    });
    container.innerHTML = "";
    for (let p = 1; p <= numPages; p++) {
      const sheet = document.createElement("div");
      sheet.className = "pdf-page-sheet pdf-canvas-sheet";
      sheet.dataset.page = String(p);
      sheet.dataset.side = side;

      const stage = document.createElement("div");
      stage.className = "pdf-page-stage";
      stage.dataset.page = String(p);
      stage.dataset.side = side;
      stage.style.width = `${defW}px`;
      stage.style.height = `${defH}px`;

      const canvas = document.createElement("canvas");
      canvas.className = "pdf-page-canvas";
      if (usePrimaryCanvasId && p === 1) {
        canvas.id = "rla-pdf-canvas";
      }
      canvas.width = 0;
      canvas.height = 0;
      canvas.style.width = `${defW}px`;
      canvas.style.height = `${defH}px`;

      const hlLayer = document.createElement("div");
      hlLayer.className = "pdf-hl-layer";

      const textLayer = document.createElement("div");
      textLayer.className = "textLayer";
      textLayer.style.setProperty("--total-scale-factor", String(currentScale));

      stage.appendChild(canvas);
      stage.appendChild(hlLayer);
      stage.appendChild(textLayer);

      const badge = document.createElement("div");
      badge.className = "pdf-page-badge";
      badge.textContent = `P${p} / ${numPages}`;

      sheet.appendChild(stage);
      sheet.appendChild(badge);
      container.appendChild(sheet);
    }

    paintHighlightsForContainer(
      container,
      side,
      getHighlights(),
      getSelectedHighlightId?.() ?? null,
    );

    observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const pNum = Number((entry.target as HTMLElement).dataset.page || "1");
          if (entry.isIntersecting) {
            visiblePages.add(pNum);
            void renderSinglePage(pNum, myGen);
          } else {
            visiblePages.delete(pNum);
          }
        }
        evictOffscreenPages();
      },
      { root: container, rootMargin: "420px 0px" },
    );
    container.querySelectorAll<HTMLElement>(`.pdf-page-sheet[data-side="${side}"]`).forEach((el) => {
      observer?.observe(el);
    });

    await renderSinglePage(1, myGen);
    if (numPages >= 2 && !disposed && myGen === buildGen) {
      // Eagerly render page 2 in background so multi-page view & selection work immediately
      void renderSinglePage(2, myGen);
    }
  };

  const handleScroll = () => {
    if (disposed || container.clientHeight < 20 || container.clientWidth < 20) return;
    const sheets = container.querySelectorAll<HTMLElement>(`.pdf-page-sheet[data-side="${side}"]`);
    if (!sheets.length) return;
    const targetY = container.scrollTop + 60;
    let current = 1;
    sheets.forEach((sEl) => {
      if (sEl.offsetTop <= targetY) {
        current = Number(sEl.dataset.page || "1");
      }
    });
    if (side === "Original") {
      if (pdfViewerState.pageNum !== current) {
        pdfViewerState.pageNum = current;
        evictOffscreenPages();
        onPageChange?.(current, numPages);
      }
    } else if (pdfViewerState.transPageNum !== current) {
      pdfViewerState.transPageNum = current;
      evictOffscreenPages();
      onPageChange?.(current, numPages);
    }
  };

  container.addEventListener("scroll", handleScroll, { passive: true });
  await buildSheets();
  if (disposed) {
    if (refAcquired && docEntry) {
      refAcquired = false;
      releaseDoc(docEntry);
    }
    return null;
  }

  const initialTarget = side === "Original" ? pdfViewerState.pageNum : pdfViewerState.transPageNum;
  if (initialTarget > 1) {
    const sheet = container.querySelector<HTMLElement>(
      `.pdf-page-sheet[data-side="${side}"][data-page="${initialTarget}"]`,
    );
    if (sheet) {
      sheet.scrollIntoView({ block: "start" });
      void renderSinglePage(initialTarget);
    }
  }

  const applyScale = async (nextScale: number, syncGlobal = true): Promise<number> => {
    const clamped = Math.min(2.4, Math.max(0.55, Number(nextScale.toFixed(2))));
    const prevMaxY = Math.max(1, container.scrollHeight - container.clientHeight);
    const prevMaxX = Math.max(1, container.scrollWidth - container.clientWidth);
    const ratioY = container.scrollTop > 4 ? container.scrollTop / prevMaxY : 0;
    const ratioX = container.scrollLeft > 4 ? container.scrollLeft / prevMaxX : 0;
    currentScale = clamped;
    if (syncGlobal) pdfViewerState.scale = clamped;
    await buildSheets();
    if (disposed) return clamped;
    const nextMaxY = Math.max(0, container.scrollHeight - container.clientHeight);
    const nextMaxX = Math.max(0, container.scrollWidth - container.clientWidth);
    container.scrollTop = ratioY * nextMaxY;
    container.scrollLeft = ratioX * nextMaxX;
    handleScroll();
    const visPage = side === "Original" ? pdfViewerState.pageNum : pdfViewerState.transPageNum;
    await renderSinglePage(visPage);
    if (visPage === 1 && numPages >= 2) {
      void renderSinglePage(2);
    }
    return clamped;
  };

  return {
    getContainer: () => container,
    scrollToPage: (page: number) => {
      const target = Math.max(1, Math.min(page, numPages));
      if (side === "Original") pdfViewerState.pageNum = target;
      else pdfViewerState.transPageNum = target;
      const sheet = container.querySelector<HTMLElement>(
        `.pdf-page-sheet[data-side="${side}"][data-page="${target}"]`,
      );
      if (sheet) {
        sheet.scrollIntoView({ behavior: "smooth", block: "start" });
        void renderSinglePage(target);
      }
      evictOffscreenPages();
      onPageChange?.(target, numPages);
    },
    setScale: async (nextScale: number, syncGlobal = true) => {
      await applyScale(nextScale, syncGlobal);
    },
    fitWidth: async (syncGlobal = true) => {
      const avail = Math.max(260, container.clientWidth - 44);
      const next = Math.min(2.4, Math.max(0.55, Number((avail / Math.max(200, basePageWidth)).toFixed(2))));
      return await applyScale(next, syncGlobal);
    },
    getScale: () => currentScale,
    getBasePageWidth: () => basePageWidth,
    dispose: () => {
      if (disposed) return;
      disposed = true;
      buildGen += 1;
      observer?.disconnect();
      observer = null;
      container.removeEventListener("scroll", handleScroll);
      activeRenderTasks.forEach((t) => t.cancel());
      activeRenderTasks.clear();
      container.querySelectorAll<HTMLCanvasElement>(".pdf-page-canvas").forEach((c) => {
        c.width = 0;
        c.height = 0;
      });
      visiblePages.clear();
      renderedPages.clear();
      renderingPages.clear();
      if (refAcquired && docEntry) {
        refAcquired = false;
        releaseDoc(docEntry);
      }
    },
  };
}

function extractHeadingFromPageText(cleaned: string): string {
  const lines = cleaned
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l.length >= 2 && l.length <= 96);
  return lines[0]?.slice(0, 64) ?? "";
}

/**
 * Extracts structured per-page plain text with heading hints from a local PDF
 * and caches it in an LRU map for fast multi-turn AI companion grounding.
 */
export async function extractPdfPagesForAi(
  paperId: string,
  side: HighlightSide,
): Promise<PdfPageTextEntry[]> {
  const key = cacheKey(paperId, side);
  const cached = aiPagesCache.get(key);
  if (cached !== undefined) {
    aiPagesCache.delete(key);
    aiPagesCache.set(key, cached);
    return cached;
  }

  const pdfjsLib = await loadPdfJs();
  const entry = await acquireDoc(pdfjsLib, paperId, side);
  try {
    const pages: PdfPageTextEntry[] = [];
    const total = Math.min(entry.doc.numPages, MAX_AI_PAGES);
    for (let pageNo = 1; pageNo <= total; pageNo += 1) {
      const page = await entry.doc.getPage(pageNo);
      const tc = await page.getTextContent();
      let pageRaw = "";
      for (const item of tc.items) {
        if (!item || typeof item !== "object" || !("str" in item)) continue;
        const t = item as { str?: unknown; hasEOL?: unknown };
        const str = typeof t.str === "string" ? t.str : "";
        if (str) {
          if (pageRaw && !pageRaw.endsWith("\n") && !pageRaw.endsWith(" ") && !str.startsWith(" ")) {
            pageRaw += " ";
          }
          pageRaw += str;
        }
        if (t.hasEOL) {
          pageRaw += "\n";
        }
      }
      const cleaned = pageRaw
        .replace(/[ \t]+\n/g, "\n")
        .replace(/\n[ \t]+/g, "\n")
        .replace(/[ \t]{2,}/g, " ")
        .replace(/\n{3,}/g, "\n\n")
        .trim()
        .slice(0, MAX_AI_PAGE_CHARS);
      if (!cleaned) continue;
      pages.push({
        page: pageNo,
        text: cleaned,
        heading: extractHeadingFromPageText(cleaned),
      });
    }

    aiPagesCache.set(key, pages);
    while (aiPagesCache.size > MAX_CACHED_AI_TEXTS) {
      const oldest = aiPagesCache.keys().next().value;
      if (!oldest) break;
      aiPagesCache.delete(oldest);
    }
    return pages;
  } finally {
    releaseDoc(entry);
  }
}

function tokenizeForPageSearch(input: string): string[] {
  const tokens: string[] = [];
  const low = input.toLowerCase();
  const latinMatches = low.match(/[a-z0-9][a-z0-9._-]{1,}/g) ?? [];
  tokens.push(...latinMatches);
  const cjkRuns = input.match(/[\u4e00-\u9fff]{2,}/g) ?? [];
  for (const run of cjkRuns) {
    if (run.length <= 3) {
      tokens.push(run);
    } else {
      for (let i = 0; i < run.length - 1; i += 1) {
        tokens.push(run.slice(i, i + 2));
      }
    }
  }
  return Array.from(new Set(tokens)).slice(0, 36);
}

function extractExplicitPageMentions(query: string, maxPage: number): number[] {
  const found = new Set<number>();
  const re = /(?:@?P(\d{1,3})|第\s*(\d{1,3})\s*页|page\s*(\d{1,3}))/gi;
  let match: RegExpExecArray | null;
  while ((match = re.exec(query)) !== null) {
    const num = Number(match[1] || match[2] || match[3] || "0");
    if (num >= 1 && num <= maxPage) found.add(num);
  }
  return Array.from(found);
}

/**
 * Builds a prompt-cache-friendly PDF context:
 * - Short/medium papers (`<= maxChars`): injects ALL pages in stable order (`mode: "full"`).
 * - Long papers (`> maxChars`): builds a full page heading index, pins P1–P2, `currentPage ± 1`,
 *   and any explicitly mentioned pages (`@P12`, `第12页`), then fills remaining budget with
 *   lightweight BM25/term-match top pages (`mode: "smart"`).
 */
export function buildSmartPdfContextForChat(
  pages: PdfPageTextEntry[],
  opts: { query: string; currentPage: number; maxChars?: number },
): SmartPdfContextResult {
  const maxChars = opts.maxChars ?? 100_000;
  if (pages.length === 0) {
    return {
      text: "",
      mode: "full",
      includedPages: [],
      totalPages: 0,
      note: "未提取到可选中文本（可能是扫描版 PDF，可点击「附带当前页图」让视觉模型阅读）",
    };
  }
  const fullBlocks = pages.map((p) => `[P${p.page}]\n${p.text}`);
  const fullJoined = fullBlocks.join("\n\n");
  if (fullJoined.length <= maxChars) {
    return {
      text: fullJoined,
      mode: "full",
      includedPages: pages.map((p) => p.page),
      totalPages: pages.length,
      note: `全文 ${pages.length}/${pages.length} 页（稳定前缀缓存）`,
    };
  }

  const maxPageNo = pages[pages.length - 1].page;
  const pageByNo = new Map<number, PdfPageTextEntry>();
  for (const p of pages) pageByNo.set(p.page, p);

  const indexLines = pages
    .map((p) => `P${p.page}: ${p.heading || "（正文页）"}`)
    .join("\n")
    .slice(0, 6000);
  const indexSection = `[全文页码索引 · 共 ${pages.length} 页]\n${indexLines}\n\n`;
  let budget = Math.max(8000, maxChars - indexSection.length);

  const chosen = new Set<number>();
  const tryAdd = (pageNo: number) => {
    if (chosen.has(pageNo)) return;
    const entry = pageByNo.get(pageNo);
    if (!entry) return;
    const len = entry.text.length + 10;
    if (chosen.size > 0 && len > budget) return;
    chosen.add(pageNo);
    budget -= len;
  };

  // Pin opening pages (title, abstract, intro), current viewport pages, and explicit mentions
  tryAdd(pages[0].page);
  if (pages.length > 1) tryAdd(pages[1].page);
  for (const mentioned of extractExplicitPageMentions(opts.query, maxPageNo)) {
    tryAdd(mentioned);
  }
  for (const offset of [0, -1, 1]) {
    const pno = opts.currentPage + offset;
    if (pno >= 1 && pno <= maxPageNo) tryAdd(pno);
  }

  // Score remaining pages with lightweight BM25-like TF/IDF term weighting
  const queryTerms = tokenizeForPageSearch(opts.query);
  if (queryTerms.length > 0 && budget > 0) {
    const avgLen =
      pages.reduce((sum, p) => sum + p.text.length, 0) / Math.max(1, pages.length);
    const df = new Map<string, number>();
    const lowerTexts = new Map<number, string>();
    for (const p of pages) {
      const low = p.text.toLowerCase();
      lowerTexts.set(p.page, low);
      for (const term of queryTerms) {
        if (low.includes(term)) df.set(term, (df.get(term) ?? 0) + 1);
      }
    }
    const scored: Array<{ page: number; score: number }> = [];
    for (const p of pages) {
      if (chosen.has(p.page)) continue;
      const low = lowerTexts.get(p.page) ?? "";
      let score = 0;
      for (const term of queryTerms) {
        const docFreq = df.get(term) ?? 0;
        if (docFreq === 0) continue;
        let tf = 0;
        let pos = 0;
        while ((pos = low.indexOf(term, pos)) !== -1 && tf < 12) {
          tf += 1;
          pos += term.length;
        }
        if (tf > 0) {
          const idf = Math.log(1 + (pages.length - docFreq + 0.5) / (docFreq + 0.5));
          const k1 = 1.2;
          const b = 0.75;
          const norm = tf + k1 * (1 - b + (b * p.text.length) / Math.max(1, avgLen));
          score += idf * ((tf * (k1 + 1)) / Math.max(0.01, norm));
        }
      }
      if (score > 0) scored.push({ page: p.page, score });
    }
    scored.sort((a, b) => b.score - a.score || a.page - b.page);
    for (const item of scored) {
      if (budget < 400) break;
      tryAdd(item.page);
    }
  }

  const includedPages = Array.from(chosen).sort((a, b) => a - b);
  const body = includedPages
    .map((pno) => {
      const entry = pageByNo.get(pno)!;
      return `[P${pno}]\n${entry.text}`;
    })
    .join("\n\n");

  return {
    text: `${indexSection}${body}`.trim(),
    mode: "smart",
    includedPages,
    totalPages: pages.length,
    note: `智能选页 ${includedPages.length}/${pages.length} 页（含 P${includedPages.slice(0, 6).join(",P")}${includedPages.length > 6 ? "…" : ""}）`,
  };
}

/**
 * Renders a single PDF page to a compressed JPEG data URL for multimodal Vision Chat.
 * Reuses `docCache` via refcounting and zeros the offscreen canvas immediately after export.
 */
export async function capturePdfPageImageForAi(
  paperId: string,
  side: HighlightSide,
  pageNo: number,
  maxWidth = 1280,
): Promise<string | null> {
  const pdfjsLib = await loadPdfJs();
  const entry = await acquireDoc(pdfjsLib, paperId, side);
  const canvas = document.createElement("canvas");
  try {
    const safePage = Math.max(1, Math.min(pageNo, entry.doc.numPages));
    const page = await entry.doc.getPage(safePage);
    const baseVp = page.getViewport({ scale: 1 });
    const targetScale = Math.min(2, Math.max(0.75, maxWidth / Math.max(1, baseVp.width)));
    const vp = page.getViewport({ scale: targetScale });
    canvas.width = Math.max(1, Math.floor(vp.width));
    canvas.height = Math.max(1, Math.floor(vp.height));
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    await page.render({ canvas, canvasContext: ctx, viewport: vp }).promise;
    return canvas.toDataURL("image/jpeg", 0.82);
  } catch {
    return null;
  } finally {
    canvas.width = 0;
    canvas.height = 0;
    releaseDoc(entry);
  }
}

/**
 * Extracts bounded plain text with `[P1]`, `[P2]`, ... page markers from the
 * currently open (or local) PDF for single-paper AI companion grounding.
 * Reuses `docCache` via refcounting and caches extracted text in memory.
 */
export async function extractPdfFullTextForAi(
  paperId: string,
  side: HighlightSide,
  maxChars = 100000,
): Promise<string | null> {
  const aiKey = `${paperId}::${side}::${maxChars}`;
  const cached = aiTextCache.get(aiKey);
  if (cached !== undefined) {
    aiTextCache.delete(aiKey);
    aiTextCache.set(aiKey, cached);
    return cached;
  }
  const pages = await extractPdfPagesForAi(paperId, side);
  if (pages.length === 0) return null;
  const ctx = buildSmartPdfContextForChat(pages, { query: "", currentPage: 1, maxChars });
  const finalText = ctx.text.trim();
  if (!finalText) return null;
  aiTextCache.set(aiKey, finalText);
  while (aiTextCache.size > MAX_CACHED_AI_TEXTS) {
    const oldest = aiTextCache.keys().next().value;
    if (!oldest) break;
    aiTextCache.delete(oldest);
  }
  return finalText;
}
