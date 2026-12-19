import * as pdfjsLib from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { readPdfBytes, readTranslatedPdfBytes, type HighlightSide, type PdfHighlight } from "./ipc";

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

interface DocCacheEntry {
  key: string;
  doc: pdfjsLib.PDFDocumentProxy;
}

const docCache = new Map<string, DocCacheEntry>();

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

export function invalidatePdfCache(paperId?: string, side?: HighlightSide): void {
  if (!paperId) {
    docCache.clear();
    return;
  }
  if (side) {
    docCache.delete(cacheKey(paperId, side));
  } else {
    docCache.delete(cacheKey(paperId, "Original"));
    docCache.delete(cacheKey(paperId, "Translated"));
  }
}

async function getOrLoadPdfDoc(paperId: string, side: HighlightSide): Promise<pdfjsLib.PDFDocumentProxy> {
  const key = cacheKey(paperId, side);
  const hit = docCache.get(key);
  if (hit) return hit.doc;
  const rawBuf =
    side === "Translated" ? await readTranslatedPdfBytes(paperId) : await readPdfBytes(paperId);
  const loadingTask = pdfjsLib.getDocument({ data: new Uint8Array(rawBuf) });
  const doc = await loadingTask.promise;
  docCache.set(key, { key, doc });
  return doc;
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
  const renderedPages = new Set<number>();
  const renderingPages = new Set<number>();
  const activeRenderTasks = new Map<number, pdfjsLib.RenderTask>();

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

  let doc: pdfjsLib.PDFDocumentProxy;
  try {
    doc = await getOrLoadPdfDoc(paperId, side);
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    setStatusState(false, msg);
    return null;
  }

  if (disposed || !container.isConnected) return null;

  const numPages = doc.numPages;
  if (side === "Original") {
    pdfViewerState.numPages = numPages;
    pdfViewerState.pageNum = Math.max(1, Math.min(opts.initialPage ?? pdfViewerState.pageNum, numPages));
  } else {
    pdfViewerState.transNumPages = numPages;
    pdfViewerState.transPageNum = Math.max(1, Math.min(opts.initialPage ?? 1, numPages));
  }

  setStatusState(false, "");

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
      const dpr = window.devicePixelRatio || 1;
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
          if (expectedGen === buildGen) {
            activeRenderTasks.delete(pageNumber);
          }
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
      canvas.width = defW;
      canvas.height = defH;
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
          if (entry.isIntersecting) {
            const pNum = Number((entry.target as HTMLElement).dataset.page || "1");
            void renderSinglePage(pNum, myGen);
          }
        }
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
        onPageChange?.(current, numPages);
      }
    } else if (pdfViewerState.transPageNum !== current) {
      pdfViewerState.transPageNum = current;
      onPageChange?.(current, numPages);
    }
  };

  container.addEventListener("scroll", handleScroll, { passive: true });
  await buildSheets();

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
      disposed = true;
      buildGen += 1;
      observer?.disconnect();
      container.removeEventListener("scroll", handleScroll);
      activeRenderTasks.forEach((t) => t.cancel());
      activeRenderTasks.clear();
    },
  };
}
