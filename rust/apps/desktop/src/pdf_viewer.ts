import * as pdfjsLib from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { readPdfBytes } from "./ipc";

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

export interface PdfViewerController {
  paperId: string;
  pageNum: number;
  numPages: number;
  scale: number;
  loadAndRender: (paperId: string, page?: number) => Promise<void>;
  setPage: (page: number) => Promise<void>;
  setScale: (nextScale: number) => Promise<void>;
}

let cachedPaperId: string | null = null;
let cachedDoc: pdfjsLib.PDFDocumentProxy | null = null;
let currentRenderTask: pdfjsLib.RenderTask | null = null;

export const pdfViewerState = {
  paperId: "",
  pageNum: 1,
  numPages: 0,
  scale: 1.25,
  loading: false,
  error: "" as string,
};

export async function renderPdfIntoCanvas(
  paperId: string,
  targetPage?: number,
  onStatusUpdate?: () => void,
): Promise<void> {
  pdfViewerState.paperId = paperId;
  pdfViewerState.error = "";
  if (typeof targetPage === "number" && targetPage >= 1) {
    pdfViewerState.pageNum = targetPage;
  }

  try {
    if (cachedPaperId !== paperId || !cachedDoc) {
      pdfViewerState.loading = true;
      onStatusUpdate?.();
      const rawBuf = await readPdfBytes(paperId);
      const loadingTask = pdfjsLib.getDocument({ data: new Uint8Array(rawBuf) });
      cachedDoc = await loadingTask.promise;
      cachedPaperId = paperId;
      pdfViewerState.numPages = cachedDoc.numPages;
      if (pdfViewerState.pageNum > cachedDoc.numPages) {
        pdfViewerState.pageNum = 1;
      }
      pdfViewerState.loading = false;
      onStatusUpdate?.();
    }

    const canvas = document.getElementById("rla-pdf-canvas") as HTMLCanvasElement | null;
    if (!canvas || !cachedDoc) return;

    const pageNumber = Math.max(1, Math.min(pdfViewerState.pageNum, cachedDoc.numPages));
    pdfViewerState.pageNum = pageNumber;
    const page = await cachedDoc.getPage(pageNumber);

    const dpr = window.devicePixelRatio || 1;
    const viewport = page.getViewport({ scale: pdfViewerState.scale });
    canvas.width = Math.floor(viewport.width * dpr);
    canvas.height = Math.floor(viewport.height * dpr);
    canvas.style.width = `${Math.floor(viewport.width)}px`;
    canvas.style.height = `${Math.floor(viewport.height)}px`;

    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    if (currentRenderTask) {
      currentRenderTask.cancel();
    }
    currentRenderTask = page.render({
      canvasContext: ctx,
      viewport,
      canvas,
    });
    await currentRenderTask.promise;
    currentRenderTask = null;
    onStatusUpdate?.();
  } catch (err) {
    pdfViewerState.loading = false;
    const msg = err instanceof Error ? err.message : String(err);
    if (!msg.includes("RenderingCancelledException")) {
      pdfViewerState.error = msg;
      onStatusUpdate?.();
    }
  }
}

export function invalidatePdfCache(paperId?: string): void {
  if (!paperId || cachedPaperId === paperId) {
    cachedPaperId = null;
    cachedDoc = null;
  }
}
