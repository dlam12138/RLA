import {
  attachLocalPdf,
  attachTranslatedPdf,
  cancelPaperTranslation,
  deleteHighlight,
  enrichPaperMetadataOnline,
  getWorkspaceSnapshot,
  openExternalUrl,
  parseIpcError,
  pickLocalPdfDialog,
  setReadingStatus,
  subscribeTranslationProgress,
  toggleInDeepRead,
  toggleInReading,
  toggleStarred,
  translatePaperPdf,
  updateHandwrittenNote,
  upsertHighlight,
  type HighlightColor,
  type HighlightSide,
  type NormRect,
  type Paper,
  type PdfHighlight,
  type ReadingStatus,
} from "../ipc";
import {
  invalidatePdfCache,
  mountPdfDocument,
  paintHighlightsForContainer,
  pdfViewerState,
  type MountedPdfHandle,
} from "../pdf_viewer";
import { enrichPaperMetadataOffline } from "../pdf_metadata";
import { scheduleSaveUiSessionState } from "../state/sessionSync";
import {
  applyWorkspaceSnapshot,
  getState,
  showToast,
  SVG_CLOSE,
  SVG_LEFT,
  SVG_RIGHT,
  SVG_STAR_OFF,
  SVG_STAR_ON,
} from "../state/store";
import type { BilingualPaneMode, ReadMode } from "../state/types";
import { syncMountedAgentLoaders } from "../utils/agentLoader";
import { escapeAttr, escapeHtml, readingStatusLabel } from "../utils/html";
import {
  renderAuthorAvatarGroupHtml,
  renderPdfSkeletonHtml,
  renderProgressBarHtml,
  renderStatusSelectHtml,
  renderTranslationStageCardHtml,
} from "../utils/uiComponents";
import {
  currentPaper,
  deskPapers,
  formatPaperShortLabel,
  openPaperInReader,
  openSettingsDetail,
  openStudioFromReading,
  recordActivityDelta,
  selectFieldMode,
  toggleReadingAiViaHost,
  updateGlobalBadges,
} from "./navigation";

interface PendingTextSelection {
  side: HighlightSide;
  page: number;
  quote: string;
  rects_norm: NormRect[];
  anchorX: number;
  anchorY: number;
  wrapEl: HTMLElement;
}

const HL_COLOR_OPTIONS: Array<{ key: HighlightColor; label: string; bg: string }> = [
  { key: "Amber", label: "琥珀", bg: "#f5c242" },
  { key: "Sage", label: "青绿", bg: "#72c292" },
  { key: "Terracotta", label: "陶土", bg: "#d8835a" },
  { key: "Rose", label: "玫瑰", bg: "#e06c8e" },
];

let readingTimerId: number | null = null;
let lastLoadedPaperId: string | null = null;
let origHandle: MountedPdfHandle | null = null;
let transHandle: MountedPdfHandle | null = null;
let pendingSel: PendingTextSelection | null = null;
let selectedHighlightId: string | null = null;
let scrollSyncLock = false;
let spaceHeld = false;
let wheelZoomTimer: number | null = null;
let pendingWheelZoomSteps = 0;
let lastPrimaryMountedSide: HighlightSide = "Original";
let staticReadingBound = false;
let bilingualDisposeTimer: number | null = null;
let focusClearTimer: number | null = null;
const expandedAbstractPaperIds = new Set<string>();

function buildReadingAbstractHtml(p: Paper): string {
  if (!p.abstract_text) return "";
  const expanded = expandedAbstractPaperIds.has(p.id);
  return `
    <div class="rs-abstract-wrap${expanded ? " is-expanded" : ""}" id="rs-abstract-wrap" data-paper-id="${escapeAttr(p.id)}">
      <div class="rs-abstract" id="rs-abstract-content">${escapeHtml(p.abstract_text)}</div>
      <button type="button" class="rs-abstract-toggle" id="rs-abstract-toggle" data-action="toggle-reading-abstract" aria-expanded="${expanded}" aria-controls="rs-abstract-content" hidden>
        <span>${expanded ? "收起摘要" : "展开完整摘要"}</span>
        <svg class="rs-collapse-chevron" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg>
      </button>
    </div>
  `;
}

export function syncReadingAbstractFold(): void {
  const wrap = document.getElementById("rs-abstract-wrap");
  const content = document.getElementById("rs-abstract-content");
  const toggle = document.getElementById("rs-abstract-toggle") as HTMLButtonElement | null;
  if (!wrap || !content || !toggle) return;
  const uiScale = Math.max(12, Math.min(20, getState().preferences.ui_size || 14)) / 14;
  const foldPx = Math.round(118 * uiScale);
  const minOverflowPx = Math.round(42 * uiScale);
  content.style.maxHeight = "none";
  const fullH = content.scrollHeight;
  content.style.maxHeight = "";
  const foldable = fullH > foldPx + minOverflowPx;
  wrap.classList.toggle("is-foldable", foldable);
  wrap.style.setProperty("--rs-abstract-collapsed-h", `${foldPx}px`);
  wrap.style.setProperty("--rs-abstract-full-h", `${fullH}px`);
  toggle.hidden = !foldable;
}

export function toggleReadingNotesFocusMode(): void {
  const s = getState();
  if (s.view !== "reading") return;
  const targetMode: ReadMode = s.readMode === "focus" ? "notes" : "focus";
  const btn = document.querySelector<HTMLButtonElement>(
    `#reading-mode-segmented .seg-btn[data-mode="${targetMode}"]`,
  );
  btn?.click();
}

export function stopReadingTimer(): void {
  if (readingTimerId !== null) {
    window.clearInterval(readingTimerId);
    readingTimerId = null;
  }
}

function ensureReadingTimer(): void {
  if (readingTimerId !== null) return;
  readingTimerId = window.setInterval(() => {
    const s = getState();
    if (s.view !== "reading" || document.hidden) {
      stopReadingTimer();
      return;
    }
    const p = currentPaper();
    if (p) {
      void recordActivityDelta(1, p.id, 0);
    }
  }, 60_000);
}

function syncSegmentedThumb(container: HTMLElement | null, animate = true): void {
  if (!container) return;
  const thumb = container.querySelector<HTMLElement>(".seg-thumb");
  const activeBtn = container.querySelector<HTMLElement>(".seg-btn.active");
  if (!thumb || !activeBtn) {
    if (thumb) thumb.style.opacity = "0";
    return;
  }
  if (!animate) thumb.style.transition = "none";
  thumb.style.width = `${activeBtn.offsetWidth}px`;
  thumb.style.transform = `translate3d(${activeBtn.offsetLeft}px, 0, 0)`;
  thumb.style.opacity = "1";
  if (!animate) {
    void thumb.offsetWidth;
    thumb.style.transition = "";
  }
}

function syncSegmentedThumbsIn(container: HTMLElement | null, animate = false): void {
  if (!container) return;
  container.querySelectorAll<HTMLElement>(".segmented.has-thumb").forEach((seg) => {
    syncSegmentedThumb(seg, animate);
  });
}

export function syncAllReadingSegmentedThumbs(animate = false): void {
  const root = document.getElementById("view-reading");
  if (!root) return;
  syncSegmentedThumbsIn(root, animate);
}

function animateSegmentedThumbFrom(
  seg: HTMLElement | null,
  fromSelector: string,
  toSelector: string,
): void {
  if (!seg) return;
  const thumb = seg.querySelector<HTMLElement>(".seg-thumb");
  const fromBtn = seg.querySelector<HTMLElement>(fromSelector);
  const toBtn = seg.querySelector<HTMLElement>(toSelector);
  if (!thumb || !toBtn) {
    syncSegmentedThumb(seg, true);
    return;
  }
  seg.querySelectorAll<HTMLElement>(".seg-btn").forEach((b) => {
    b.classList.toggle("active", b === toBtn);
  });
  if (fromBtn && fromBtn !== toBtn && fromBtn.offsetWidth > 0) {
    thumb.style.transition = "none";
    thumb.style.width = `${fromBtn.offsetWidth}px`;
    thumb.style.transform = `translate3d(${fromBtn.offsetLeft}px, 0, 0)`;
    thumb.style.opacity = "1";
    void thumb.offsetWidth;
    thumb.style.transition = "";
  }
  requestAnimationFrame(() => {
    if (!seg.isConnected) return;
    if (fromBtn && fromBtn !== toBtn && fromBtn.offsetWidth > 0) {
      thumb.style.transition = "none";
      thumb.style.width = `${fromBtn.offsetWidth}px`;
      thumb.style.transform = `translate3d(${fromBtn.offsetLeft}px, 0, 0)`;
      thumb.style.opacity = "1";
      void thumb.offsetWidth;
      thumb.style.transition = "";
    }
    requestAnimationFrame(() => {
      if (!seg.isConnected) return;
      syncSegmentedThumb(seg, true);
    });
  });
}

function getPrimarySideForCurrentMode(p: Paper): HighlightSide {
  const s = getState();
  return s.readMode !== "bilingual" && p.translated_pdf_path ? s.primaryPdfSide : "Original";
}

function syncPdfStatusBadge(): void {
  const s = getState();
  const pageInd = document.getElementById("rla-pdf-page-ind");
  if (pageInd) {
    const useTransCount = s.readMode !== "bilingual" && lastPrimaryMountedSide === "Translated";
    const cur = useTransCount ? pdfViewerState.transPageNum : pdfViewerState.pageNum;
    const total = (useTransCount ? pdfViewerState.transNumPages : pdfViewerState.numPages) || 1;
    pageInd.textContent = `${cur} / ${total}`;
  }
  const transInd = document.getElementById("rla-trans-page-ind");
  if (transInd) {
    const total = pdfViewerState.transNumPages || 1;
    transInd.textContent = `${pdfViewerState.transPageNum} / ${total}`;
  }
  const origScale = origHandle?.getScale() ?? pdfViewerState.scale;
  const transScale = transHandle?.getScale() ?? pdfViewerState.scale;
  const zoomBtn = document.getElementById("rla-pdf-zoom-reset");
  if (zoomBtn) {
    zoomBtn.textContent = `${Math.round(origScale * 100)}%`;
  }
  const transZoomBtn = document.getElementById("rla-trans-zoom-ind");
  if (transZoomBtn) {
    transZoomBtn.textContent = `${Math.round(transScale * 100)}%`;
  }
  const statusEl = document.getElementById("rla-pdf-status");
  if (statusEl) {
    if (pdfViewerState.error) {
      statusEl.textContent = `PDF 提示：${pdfViewerState.error}`;
      statusEl.style.color = "var(--terracotta, #b55d35)";
    } else if (pdfViewerState.loading) {
      statusEl.textContent = "正在渲染 PDF……";
      statusEl.style.color = "var(--ink-muted)";
    } else {
      statusEl.textContent = "";
    }
  }
  scheduleSaveUiSessionState();
}

function replacePaperInStore(updated: Paper): void {
  const s = getState();
  const idx = s.papers.findIndex((p) => p.id === updated.id);
  if (idx >= 0) s.papers[idx] = updated;
}

function clearFloatingOverlays(): void {
  document.querySelectorAll(".pdf-viewport-wrap .float-overlay").forEach((n) => n.remove());
  pendingSel = null;
}

function refreshHighlightLayersAndSidebar(p: Paper): void {
  const s = getState();
  const paperHighlights = s.highlights.filter((h) => h.paper_id === p.id);
  const primarySide = getPrimarySideForCurrentMode(p);
  const origEl = document.getElementById("pdf-scroll-orig");
  if (origEl) paintHighlightsForContainer(origEl, primarySide, paperHighlights, selectedHighlightId);
  const transEl = document.getElementById("pdf-scroll-mirror");
  if (transEl) paintHighlightsForContainer(transEl, "Translated", paperHighlights, selectedHighlightId);

  const slot = document.getElementById("reading-secondary-slot");
  if (slot && s.readMode === "notes") {
    const prevScroll = slot.querySelector<HTMLElement>(".reading-sidebar")?.scrollTop ?? 0;
    const noteTa = document.getElementById("reading-note-textarea") as HTMLTextAreaElement | null;
    if (noteTa) p.handwritten_note = noteTa.value;
    slot.innerHTML = buildReadingSidebarHtml(p, false);
    const nextSide = slot.querySelector<HTMLElement>(".reading-sidebar");
    if (nextSide) nextSide.scrollTop = prevScroll;
    syncReadingAbstractFold();
  }
}

function computeDisplayScaleForMode(mode: ReadMode): number {
  const s = getState();
  if (mode === "bilingual") {
    const ws = document.getElementById("reading-workspace");
    const sideReserve = s.view === "reading" && s.readingAiOpen ? 454 : 12;
    const availTotal = Math.max(480, (ws?.clientWidth || window.innerWidth) - 12 - sideReserve);
    if (s.bilingualPaneMode === "split") {
      const ratio = Math.min(s.bilingualSplitRatio, 1 - s.bilingualSplitRatio);
      const colAvail = Math.max(300, availTotal * ratio - 48);
      return Math.min(pdfViewerState.scale, Math.max(0.6, Number((colAvail / 612).toFixed(2))));
    }
    const colAvail = Math.max(360, availTotal - 52);
    return Math.min(1.45, Math.max(0.75, Number((colAvail / 612).toFixed(2))));
  }
  return pdfViewerState.scale;
}

export function syncReadingAiButtons(): void {
  const s = getState();
  const active = s.view === "reading" && s.readingAiOpen;
  document.getElementById("reading-ai-toggle-btn")?.classList.toggle("toggled", active);
  document.getElementById("reading-tab-notes")?.classList.toggle("active", !active);
  document.getElementById("reading-tab-ai")?.classList.toggle("active", active);
  const sideTabs = document.getElementById("reading-side-tabs");
  if (sideTabs) {
    sideTabs.setAttribute("data-active-tab", active ? "ai" : "notes");
  }
  const sidebar = document.querySelector<HTMLElement>("#view-reading .reading-sidebar");
  if (sidebar) {
    sidebar.setAttribute("aria-hidden", active && s.readMode === "notes" ? "true" : "false");
  }
}

export function resyncReadingPdfLayout(): void {
  const s = getState();
  if (s.view !== "reading" || s.readMode !== "bilingual") return;
  const fitScale = computeDisplayScaleForMode("bilingual");
  if (s.bilingualPaneMode !== "translated") {
    void origHandle?.setScale(fitScale, s.bilingualPaneMode === "original");
  }
  if (s.bilingualPaneMode !== "original") {
    void transHandle?.setScale(fitScale, s.bilingualPaneMode === "translated");
  }
  syncPdfStatusBadge();
}

function mergeLineRects(rects: NormRect[]): NormRect[] {
  if (rects.length <= 1) return rects;
  const sorted = [...rects].sort((a, b) => a.y - b.y || a.x - b.x);
  const merged: NormRect[] = [];
  for (const r of sorted) {
    const last = merged[merged.length - 1];
    if (last && Math.abs(last.y - r.y) < 0.008 && Math.abs(last.h - r.h) < 0.01) {
      const minX = Math.min(last.x, r.x);
      const maxX = Math.max(last.x + last.w, r.x + r.w);
      last.x = minX;
      last.w = maxX - minX;
      last.h = Math.max(last.h, r.h);
    } else {
      merged.push({ ...r });
    }
  }
  return merged;
}

function clampOverlayPos(
  wrap: HTMLElement,
  anchorX: number,
  anchorY: number,
  boxW: number,
  boxH: number,
): { left: number; top: number; placedAbove: boolean } {
  const wRect = wrap.getBoundingClientRect();
  const left = Math.max(10, Math.min(anchorX - boxW / 2, wRect.width - boxW - 10));
  const preferTop = anchorY - boxH - 12;
  const placedAbove = preferTop >= 10;
  const top = placedAbove ? preferTop : Math.min(anchorY + 14, wRect.height - boxH - 10);
  return { left, top: Math.max(8, top), placedAbove };
}

function showSelectionToolbar(sel: PendingTextSelection): void {
  clearFloatingOverlays();
  pendingSel = sel;
  const bar = document.createElement("div");
  bar.className = "float-overlay sel-bar";
  bar.innerHTML = `
    ${HL_COLOR_OPTIONS.map(
      (c) =>
        `<button type="button" class="hl-dot-btn" style="background:${c.bg};" title="以${c.label}高亮" data-sel-action="hl" data-color="${c.key}"></button>`,
    ).join("")}
    <button type="button" class="btn sm" data-sel-action="comment">注释</button>
    <button type="button" class="btn sm" data-sel-action="copy">复制</button>
  `;
  const pos = clampOverlayPos(sel.wrapEl, sel.anchorX, sel.anchorY, 240, 38);
  bar.style.left = `${pos.left}px`;
  bar.style.top = `${pos.top}px`;
  bar.style.transformOrigin = pos.placedAbove ? "bottom center" : "top center";
  sel.wrapEl.appendChild(bar);
}

function showHighlightCommentPopover(opts: {
  wrap: HTMLElement;
  anchorX: number;
  anchorY: number;
  existing?: PdfHighlight;
  pending?: PendingTextSelection;
}): void {
  document.querySelectorAll(".pdf-viewport-wrap .float-overlay").forEach((n) => n.remove());
  const { wrap, anchorX, anchorY, existing, pending } = opts;
  let activeColor: HighlightColor = existing?.color ?? "Amber";
  const initialComment = existing?.comment ?? "";
  const quoteText = existing?.quote ?? pending?.quote ?? "";

  const pop = document.createElement("div");
  pop.className = "float-overlay hl-popover comment-composer";
  pop.innerHTML = `
    <div style="display:flex; align-items:center; justify-content:space-between; gap:8px;">
      <div style="display:flex; align-items:center; gap:6px;">
        <span style="font-size:calc(12px * var(--ui-scale, 1)); font-weight:600;">${existing ? `P${existing.page} 批注` : `新建 P${pending?.page ?? 1} 批注`}</span>
        <div style="display:flex; gap:5px;">
          ${HL_COLOR_OPTIONS.map(
            (c) =>
              `<button type="button" class="hl-dot-btn ${c.key === activeColor ? "active" : ""}" style="background:${c.bg};" data-pop-color="${c.key}" title="${c.label}"></button>`,
          ).join("")}
        </div>
      </div>
      <button type="button" class="icon-btn" style="width:22px;height:22px;" data-pop-close>${SVG_CLOSE}</button>
    </div>
    ${
      quoteText
        ? `<div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted); max-height:48px; overflow:hidden; text-overflow:ellipsis;">「${escapeHtml(quoteText.slice(0, 140))}」</div>`
        : ""
    }
    <textarea class="field-input" rows="2" placeholder="输入批注说明（本地保存，默认不外发）……" style="resize:vertical;">${escapeHtml(initialComment)}</textarea>
    <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
      ${existing ? `<button type="button" class="btn sm" style="color:var(--terracotta, #b55d35);" data-pop-delete>删除高亮</button>` : `<span></span>`}
      <button type="button" class="btn sm primary" data-pop-save>保存高亮</button>
    </div>
  `;

  const pos = clampOverlayPos(wrap, anchorX, anchorY, 340, 160);
  pop.style.left = `${pos.left}px`;
  pop.style.top = `${pos.top}px`;
  pop.style.transformOrigin = pos.placedAbove ? "bottom center" : "top center";
  wrap.appendChild(pop);

  const ta = pop.querySelector("textarea");
  ta?.focus();

  pop.querySelectorAll<HTMLElement>("[data-pop-color]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeColor = (btn.dataset.popColor as HighlightColor) || "Amber";
      pop.querySelectorAll("[data-pop-color]").forEach((b) =>
        b.classList.toggle("active", b === btn),
      );
    });
  });

  pop.querySelector("[data-pop-close]")?.addEventListener("click", () => pop.remove());

  pop.querySelector("[data-pop-delete]")?.addEventListener("click", () => {
    if (!existing) return;
    const p = currentPaper();
    if (!p) return;
    void (async () => {
      try {
        await deleteHighlight(existing.id);
        const s = getState();
        s.highlights = s.highlights.filter((h) => h.id !== existing.id);
        selectedHighlightId = null;
        pop.remove();
        refreshHighlightLayersAndSidebar(p);
        showToast("已删除高亮");
      } catch (err) {
        showToast(parseIpcError(err).message);
      }
    })();
  });

  pop.querySelector("[data-pop-save]")?.addEventListener("click", () => {
    const p = currentPaper();
    if (!p) return;
    const comment = ta?.value.trim() ?? "";
    const now = new Date().toISOString();
    const hl: PdfHighlight = existing
      ? { ...existing, color: activeColor, comment }
      : {
          id: `hl-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
          paper_id: p.id,
          side: pending?.side ?? "Original",
          page: pending?.page ?? 1,
          color: activeColor,
          rects_norm: pending?.rects_norm ?? [],
          quote: quoteText,
          comment,
          created_at_utc: now,
        };
    void (async () => {
      try {
        const saved = await upsertHighlight(hl);
        const s = getState();
        const idx = s.highlights.findIndex((h) => h.id === saved.id);
        if (idx >= 0) s.highlights[idx] = saved;
        else s.highlights.push(saved);
        selectedHighlightId = saved.id;
        window.getSelection()?.removeAllRanges();
        pop.remove();
        pendingSel = null;
        await recordActivityDelta(1, p.id, existing ? 0 : 1);
        refreshHighlightLayersAndSidebar(p);
        showToast("高亮与批注已保存至本机工作区");
      } catch (err) {
        showToast(parseIpcError(err).message);
      }
    })();
  });
}

function attachScrollSync(origEl: HTMLElement, transEl: HTMLElement): void {
  const sync = (src: HTMLElement, dst: HTMLElement) => {
    if (scrollSyncLock || !getState().bilingualSyncScroll) return;
    const srcMaxY = Math.max(1, src.scrollHeight - src.clientHeight);
    const dstMaxY = Math.max(1, dst.scrollHeight - dst.clientHeight);
    const srcMaxX = Math.max(0, src.scrollWidth - src.clientWidth);
    const dstMaxX = Math.max(0, dst.scrollWidth - dst.clientWidth);
    scrollSyncLock = true;
    dst.scrollTop = (src.scrollTop / srcMaxY) * dstMaxY;
    if (srcMaxX > 0 && dstMaxX > 0) {
      dst.scrollLeft = (src.scrollLeft / srcMaxX) * dstMaxX;
    }
    requestAnimationFrame(() => {
      scrollSyncLock = false;
    });
  };
  origEl.addEventListener("scroll", () => sync(origEl, transEl), { passive: true });
  transEl.addEventListener("scroll", () => sync(transEl, origEl), { passive: true });
}

function buildBilingualPaneToggleHtml(activeMode: BilingualPaneMode, idAttr = ""): string {
  return `
    <div class="segmented segmented-compact has-thumb bilingual-pane-seg"${idAttr ? ` id="${idAttr}"` : ""} role="group" aria-label="视图模式">
      <span class="seg-thumb" aria-hidden="true"></span>
      <button type="button" class="seg-btn ${activeMode === "split" ? "active" : ""}" data-action="set-bilingual-pane" data-pane="split">双栏</button>
      <button type="button" class="seg-btn ${activeMode === "translated" ? "active" : ""}" data-action="set-bilingual-pane" data-pane="translated">仅译文</button>
      <button type="button" class="seg-btn ${activeMode === "original" ? "active" : ""}" data-action="set-bilingual-pane" data-pane="original">仅原文</button>
    </div>
  `;
}

function buildOrigPdfToolbarHtml(p: Paper): string {
  const s = getState();
  const activeSide = getPrimarySideForCurrentMode(p);
  const zoomPct = Math.round((origHandle?.getScale() ?? pdfViewerState.scale) * 100);
  const pageCur = activeSide === "Translated" ? pdfViewerState.transPageNum : pdfViewerState.pageNum;
  const pageTotal = (activeSide === "Translated" ? pdfViewerState.transNumPages : pdfViewerState.numPages) || 1;
  const showSideToggle = s.readMode !== "bilingual" && Boolean(p.translated_pdf_path);
  const showOrigPaneToggle = s.readMode === "bilingual" && s.bilingualPaneMode === "original";

  return `
    <div class="pdf-toolbar" id="orig-pdf-toolbar">
      <div class="pdf-toolbar-group">
        ${
          showOrigPaneToggle
            ? buildBilingualPaneToggleHtml("original", "bilingual-pane-seg-orig")
            : showSideToggle
              ? `<div class="segmented segmented-compact has-thumb" id="primary-side-seg" role="group" aria-label="显示版本">
                   <span class="seg-thumb" aria-hidden="true"></span>
                   <button type="button" class="seg-btn ${activeSide === "Original" ? "active" : ""}" data-action="set-primary-side" data-side="Original">原文</button>
                   <button type="button" class="seg-btn ${activeSide === "Translated" ? "active" : ""}" data-action="set-primary-side" data-side="Translated">译文</button>
                 </div>`
              : ""
        }
        <button type="button" class="btn sm ghost" data-action="pdf-prev" title="上一页">${SVG_LEFT}</button>
        <span id="rla-pdf-page-ind" class="pdf-num-ind">${pageCur} / ${pageTotal}</span>
        <button type="button" class="btn sm ghost" data-action="pdf-next" title="下一页">${SVG_RIGHT}</button>
        <span class="topbar-divider" aria-hidden="true"></span>
        <button type="button" class="btn sm ghost" data-action="pdf-zoom-out" title="缩小">-</button>
        <button type="button" class="btn sm ghost pdf-zoom-ind" id="rla-pdf-zoom-reset" data-action="pdf-zoom-reset" title="重置为 125%">${zoomPct}%</button>
        <button type="button" class="btn sm ghost" data-action="pdf-zoom-in" title="放大">+</button>
        <button type="button" class="btn sm ghost" data-action="pdf-fit-width" title="按当前栏宽自适应缩放">适宽</button>
        <button type="button" class="btn sm ghost ${s.pdfPanMode ? "toggled" : ""}" data-action="toggle-pdf-pan" title="抓手拖拽平移（也可按住空格或鼠标中键拖动）">抓手</button>
      </div>
      <div class="pdf-toolbar-group shrink-right">
        <span id="rla-pdf-status" style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted);"></span>
        <button type="button" class="btn sm" data-action="attach-pdf" title="${p.pdf_path ? "更换本地 PDF" : "关联本地 PDF"}">${p.pdf_path ? "换 PDF" : "关联 PDF"}</button>
      </div>
    </div>
  `;
}

function buildOrigPdfStageHtml(p: Paper): string {
  const s = getState();
  const activeSide = getPrimarySideForCurrentMode(p);
  const hasFile = activeSide === "Translated" ? Boolean(p.translated_pdf_path) : Boolean(p.pdf_path);

  return `
    <div class="pdf-stage">
      ${buildOrigPdfToolbarHtml(p)}

      <div class="pdf-viewport-wrap" id="pdf-wrap-orig">
        <div class="pdf-scroll${s.pdfPanMode ? " pan-mode" : ""}" id="pdf-scroll-orig">
          ${
            hasFile
              ? renderPdfSkeletonHtml("正在渲染多页 PDF 文档…")
              : `<article class="pdf-page-sheet" style="display:flex; flex-direction:column; gap:10px; align-items:flex-start;">
                   <span class="pill">尚未关联本地 PDF</span>
                   <div style="font-size:calc(15px * var(--ui-scale, 1)); font-weight:600;">${escapeHtml(p.title)}</div>
                   <div style="font-size:calc(12.5px * var(--ui-scale, 1)); color:var(--ink-muted); line-height:1.6;">
                     当前条目尚未关联本机 PDF 文件；点击下方选择本机 PDF 后即可连续滚动阅读与划词高亮。
                   </div>
                   <div style="display:flex; gap:8px; margin-top:4px;">
                     <button type="button" class="btn primary sm" data-action="attach-pdf">选择本机 PDF</button>
                   </div>
                 </article>`
          }
        </div>
      </div>
    </div>
  `;
}

function buildBilingualToolbarDynamicHtml(p: Paper): string {
  const s = getState();
  const sidecarAvailable = Boolean(s.sidecarProbe?.available);
  const transTotal = pdfViewerState.transNumPages || 1;
  const transZoomPct = Math.round((transHandle?.getScale() ?? pdfViewerState.scale) * 100);
  const isTranslatedOnly = s.bilingualPaneMode === "translated";

  return isTranslatedOnly
    ? `<button type="button" class="btn sm ghost" data-action="pdf-prev" title="上一页">${SVG_LEFT}</button>
       <span id="rla-trans-page-ind" class="pdf-num-ind">${pdfViewerState.transPageNum} / ${transTotal}</span>
       <button type="button" class="btn sm ghost" data-action="pdf-next" title="下一页">${SVG_RIGHT}</button>
       <span class="topbar-divider" aria-hidden="true"></span>
       <button type="button" class="btn sm ghost" data-action="pdf-zoom-out" title="缩小">-</button>
       <button type="button" class="btn sm ghost pdf-zoom-ind" id="rla-trans-zoom-ind" data-action="pdf-zoom-reset" title="重置为 125%">${transZoomPct}%</button>
       <button type="button" class="btn sm ghost" data-action="pdf-zoom-in" title="放大">+</button>
       <button type="button" class="btn sm ghost" data-action="pdf-fit-width" title="按当前栏宽自适应缩放">适宽</button>
       <button type="button" class="btn sm ghost ${s.pdfPanMode ? "toggled" : ""}" data-action="toggle-pdf-pan" title="抓手拖拽平移（也可按住空格或鼠标中键拖动）">抓手</button>`
    : `${
        p.translated_pdf_path
          ? `<span id="rla-trans-page-ind" class="pdf-num-ind">${pdfViewerState.transPageNum} / ${transTotal}</span>`
          : `<span class="pill ${sidecarAvailable ? "sage" : ""}">${sidecarAvailable ? "Sidecar 就绪" : "未关联译文"}</span>`
      }
      <button type="button" class="btn sm ghost ${s.bilingualSyncScroll ? "toggled" : ""}" data-action="toggle-sync-scroll" title="双栏同步滚动与翻页">同步</button>`;
}

function buildBilingualToolbarHtml(p: Paper): string {
  const s = getState();
  const translating = s.translatingPaperId === p.id;

  return `
    <div class="pdf-toolbar" id="bilingual-pdf-toolbar">
      <div class="pdf-toolbar-group">
        ${buildBilingualPaneToggleHtml(s.bilingualPaneMode, "bilingual-pane-seg-trans")}
        <div class="pdf-toolbar-group bilingual-toolbar-dynamic" id="bilingual-toolbar-dynamic">
          ${buildBilingualToolbarDynamicHtml(p)}
        </div>
      </div>
      <div class="pdf-toolbar-group shrink-right">
        <button type="button" class="btn sm ghost" data-action="open-translator-settings" title="翻译引擎设置">设置</button>
        <button type="button" class="btn sm ghost" data-action="attach-translated-pdf" title="关联已有本地译文 PDF">${p.translated_pdf_path ? "换译文" : "关联译文"}</button>
        <button type="button" class="btn sm primary" id="reading-translate-btn" ${!p.pdf_path || translating ? "disabled" : ""} data-action="translate-paper" title="调用本地 Sidecar 保留版式翻译">${translating ? "翻译中…" : p.translated_pdf_path ? "重译" : "翻译"}</button>
      </div>
    </div>
  `;
}

function buildBilingualSecondaryHtml(p: Paper, animate = true): string {
  const s = getState();
  const tr = s.preferences.translator_config;
  const sidecarAvailable = Boolean(s.sidecarProbe?.available);
  const translatingThis = s.translatingPaperId === p.id;
  const prog =
    s.translationProgress && s.translationProgress.paper_id === p.id
      ? s.translationProgress
      : null;

  return `
    <div class="${animate ? "reading-pane-anim" : ""}" style="display:flex; flex-direction:column; flex:1; min-height:0; width:100%; height:100%;">
      <div class="pdf-stage">
        ${buildBilingualToolbarHtml(p)}
        <div class="pdf-viewport-wrap" id="pdf-wrap-mirror">
          <div class="pdf-scroll${s.pdfPanMode ? " pan-mode" : ""}" id="pdf-scroll-mirror">
            ${
              translatingThis
                ? renderTranslationStageCardHtml({
                    service: prog?.service || tr.service,
                    stage: prog?.stage || (tr.service === "acp" ? "bridge" : "layout"),
                    message:
                      prog?.message ||
                      (tr.service === "acp"
                        ? "正在启动本机回环 ACP 翻译会话…"
                        : "正在准备翻译引擎与版面解析…"),
                    translatedChunks: prog?.translated_chunks ?? 0,
                    elapsedSecs: prog?.elapsed_secs ?? 0,
                    outputLayout: tr.output_layout,
                  })
                : p.translated_pdf_path
                  ? renderPdfSkeletonHtml("正在渲染译文 PDF…")
                  : `<article class="pdf-page-sheet" style="display:flex; flex-direction:column; gap:10px; align-items:flex-start;">
                     <span class="pill ${sidecarAvailable ? "sage" : ""}">${escapeHtml(s.sidecarProbe?.message || "Sidecar 独立进程翻译")} · ${tr.output_layout === "dual" ? "双语混排" : "纯中文对照"}</span>
                     <div style="font-size:calc(15px * var(--ui-scale, 1)); font-weight:600;">${escapeHtml(p.title_zh || p.title)}</div>
                     <div style="font-size:calc(12.5px * var(--ui-scale, 1)); color:var(--ink-muted); line-height:1.7;">
                       点击右上角「翻译」调用本地 Sidecar 保留版式翻译（或在「设置」配置外部引擎路径），也可点击「关联译文」直接打开本地双语/中文 PDF 同步对比。
                     </div>
                     ${
                       p.abstract_text
                         ? `<div class="callout-soft"><strong>摘要参考：</strong>${escapeHtml(p.abstract_text)}</div>`
                         : ""
                     }
                   </article>`
            }
          </div>
        </div>
      </div>
    </div>
  `;
}

function buildReadingSidebarHtml(p: Paper, animate = true): string {
  const s = getState();
  const pHighlights = s.highlights.filter((h) => h.paper_id === p.id);
  const dotColor: Record<string, string> = {
    Amber: "#f5c242",
    Sage: "#72c292",
    Terracotta: "#d8835a",
    Rose: "#e06c8e",
  };
  const verifiedEvidenceCount = p.evidence.filter((ev) => ev.verified_by_human).length;
  const totalChecksAndHls = p.evidence.length + pHighlights.length;
  const hlCollapsed = Boolean(s.readingHighlightsCollapsed);

  return `
    <div class="reading-side-inner${animate ? " reading-pane-anim" : ""}">
      <div class="reading-side-tabs" id="reading-side-tabs" data-active-tab="${s.readingAiOpen ? "ai" : "notes"}" role="tablist">
        <span class="reading-side-tab-thumb" aria-hidden="true"></span>
        <button type="button" class="reading-side-tab ${!s.readingAiOpen ? "active" : ""}" id="reading-tab-notes" data-action="reading-side-tab" data-tab="notes">笔记与摘要</button>
        <button type="button" class="reading-side-tab ${s.readingAiOpen ? "active" : ""}" id="reading-tab-ai" data-action="reading-side-tab" data-tab="ai">AI 伴读</button>
      </div>
      <aside class="reading-sidebar reading-sidebar-surface" aria-hidden="${s.readingAiOpen && s.readMode === "notes" ? "true" : "false"}">
        <section class="rs-section">
          <div class="rs-section-head">
            <span class="rs-section-title">文献信息</span>
            <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap; justify-content:flex-end;">
              ${(() => {
                const hp = resolvePaperHomepageUrl(p);
                return hp
                  ? `<button type="button" class="btn sm ghost" id="reading-open-homepage-btn" data-action="open-paper-homepage" title="${escapeAttr(hp.isFallbackSearch ? "未录入 DOI/链接，将在浏览器检索文章主页" : `在默认浏览器打开：${hp.url}`)}">${escapeHtml(hp.label)} ↗</button>`
                  : "";
              })()}
              ${
                p.pdf_path
                  ? `<button type="button" class="btn sm ghost" id="reading-extract-meta-btn" data-action="extract-paper-metadata" title="离线从本地 PDF 提取标题、作者、DOI 与摘要（不改动笔记）">提取题录</button>`
                  : ""
              }
              <button type="button" class="btn sm ghost" id="reading-enrich-online-btn" data-action="enrich-paper-online" title="通过 OpenAlex / arXiv 在线补全题录与摘要（仅外发 DOI/标题，不改动笔记）">在线补全</button>
              <span class="pill" style="font-family:var(--font-mono);">${escapeHtml(p.id.toUpperCase())}</span>
            </div>
          </div>
          <div style="font-size:calc(13.5px * var(--ui-scale, 1)); font-weight:600; line-height:1.42;">${escapeHtml(p.title)}</div>
          ${p.title_zh ? `<div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted); line-height:1.45;">${escapeHtml(p.title_zh)}</div>` : ""}
          ${renderAuthorAvatarGroupHtml(p.authors, { maxVisible: 4, showText: true })}
          <div class="kv-grid-2">
            <div class="kv-cell" style="padding-right:0;">
              <span class="kv-label">来源与年份</span>
              <span class="kv-val">${escapeHtml(p.venue)} · ${p.year}</span>
            </div>
            <div class="kv-cell" style="padding-right:0;">
              <span class="kv-label">阅读状态</span>
              <span class="kv-val" id="reading-sidebar-status">${escapeHtml(readingStatusLabel(p.reading))}</span>
            </div>
          </div>
          ${p.doi ? `<div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--accent); font-family:var(--font-mono); word-break:break-all;"><button type="button" class="rs-doi-link" data-action="open-paper-doi" title="在默认浏览器打开 DOI 链接">DOI: ${escapeHtml(p.doi)} ↗</button></div>` : ""}
          ${p.keywords.length ? `<div class="chip-row">${p.keywords.map((k) => `<span class="pill">${escapeHtml(k)}</span>`).join("")}</div>` : ""}
          ${buildReadingAbstractHtml(p)}
        </section>

        <section class="rs-section">
          <button type="button" class="rs-collapse-toggle" id="rs-highlights-toggle" data-action="toggle-reading-highlights" aria-expanded="${!hlCollapsed}" aria-controls="rs-highlights-body">
            <span class="rs-section-title">核验指标与高亮 (${totalChecksAndHls})</span>
            <span class="rs-collapse-meta">
              <span class="rs-collapse-hint" id="rs-highlights-hint">${hlCollapsed && totalChecksAndHls > 0 ? "已折叠" : ""}</span>
              <svg class="rs-collapse-chevron" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg>
            </span>
          </button>
          <div class="rs-collapse-wrap ${hlCollapsed ? "collapsed" : ""}" id="rs-highlights-body" aria-hidden="${hlCollapsed}">
            <div class="rs-collapse-inner">
              ${
                p.evidence.length > 0
                  ? renderProgressBarHtml({
                      label: "人工核验进度",
                      value: verifiedEvidenceCount,
                      max: p.evidence.length,
                      displayText: `${verifiedEvidenceCount} / ${p.evidence.length} 已核验`,
                      tone: "sage",
                      compact: true,
                    })
                  : ""
              }
              ${
                p.evidence.length === 0 && pHighlights.length === 0
                  ? `<div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-faint);">在左侧 PDF 中划选文本即可添加 4 色持久高亮与批注</div>`
                  : `${p.evidence
                      .map(
                        (ev) => `
                      <div class="rs-evidence-item">
                        <div style="display:flex; justify-content:space-between; gap:6px; font-size:calc(11.5px * var(--ui-scale, 1)); align-items:center;">
                          <strong>${escapeHtml(ev.label)}</strong>
                          <span class="pill ${ev.verified_by_human ? "sage" : ""}">P${ev.page} · ${ev.verified_by_human ? "已人工核验" : "待核验"}</span>
                        </div>
                        <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted); line-height:1.5;">${escapeHtml(ev.value)}</div>
                      </div>`,
                      )
                      .join("")}
                    ${pHighlights
                      .map(
                        (hl) => `
                      <div class="rs-hl-item" style="--hl-bar:${dotColor[hl.color] || "#f5c242"};" data-action="jump-hl" data-hl-id="${escapeAttr(hl.id)}" data-hl-page="${hl.page}" data-hl-side="${hl.side}">
                        <div style="display:flex; justify-content:space-between; align-items:center;">
                          <span style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-muted); font-family:var(--font-mono);">${hl.side === "Translated" ? "译" : "原"} · P${hl.page}</span>
                          <button type="button" class="icon-btn" style="width:20px;height:20px;" data-action="del-hl" data-hl-id="${escapeAttr(hl.id)}" title="删除高亮">${SVG_CLOSE}</button>
                        </div>
                        <div style="font-size:calc(12px * var(--ui-scale, 1)); line-height:1.5;">${escapeHtml(hl.quote)}</div>
                        ${hl.comment ? `<div class="paper-item-quote">${escapeHtml(hl.comment)}</div>` : ""}
                      </div>`,
                      )
                      .join("")}`
              }
            </div>
          </div>
        </section>

        <section class="rs-section">
          <div class="rs-section-head">
            <span class="rs-section-title">手写笔记</span>
            <button type="button" class="btn sm primary" id="reading-save-note-btn" data-action="save-note">保存笔记</button>
          </div>
          <textarea class="note-area" id="reading-note-textarea" placeholder="记录阅读笔记（仅保存在本地，默认不外发）……">${escapeHtml(p.handwritten_note)}</textarea>
        </section>
      </aside>
    </div>
  `;
}

async function mountSidePdfs(p: Paper, mountOriginal: boolean, mountTranslated: boolean): Promise<void> {
  const s = getState();
  const primarySide = getPrimarySideForCurrentMode(p);
  const fitScale = computeDisplayScaleForMode(s.readMode);
  const primaryHasFile = primarySide === "Translated" ? Boolean(p.translated_pdf_path) : Boolean(p.pdf_path);
  if (mountOriginal && primaryHasFile) {
    origHandle?.dispose();
    origHandle = null;
    const container = document.getElementById("pdf-scroll-orig");
    if (container) {
      lastPrimaryMountedSide = primarySide;
      origHandle = await mountPdfDocument({
        container,
        paperId: p.id,
        side: primarySide,
        isPrimaryStage: true,
        scale: fitScale,
        initialPage:
          lastLoadedPaperId === p.id
            ? primarySide === "Translated"
              ? pdfViewerState.transPageNum
              : pdfViewerState.pageNum
            : 1,
        getHighlights: () => getState().highlights.filter((h) => h.paper_id === p.id),
        getSelectedHighlightId: () => selectedHighlightId,
        onStatusUpdate: syncPdfStatusBadge,
        onPageChange: () => syncPdfStatusBadge(),
      });
    }
  }

  if (mountTranslated && p.translated_pdf_path) {
    transHandle?.dispose();
    transHandle = null;
    const mirror = document.getElementById("pdf-scroll-mirror");
    if (mirror) {
      transHandle = await mountPdfDocument({
        container: mirror,
        paperId: p.id,
        side: "Translated",
        isPrimaryStage: false,
        scale: fitScale,
        initialPage: pdfViewerState.pageNum,
        getHighlights: () => getState().highlights.filter((h) => h.paper_id === p.id),
        getSelectedHighlightId: () => selectedHighlightId,
        onStatusUpdate: syncPdfStatusBadge,
        onPageChange: () => syncPdfStatusBadge(),
      });
      const origEl = document.getElementById("pdf-scroll-orig");
      if (origEl && s.readMode === "bilingual") {
        attachScrollSync(origEl, mirror);
      }
    }
  }
  lastLoadedPaperId = p.id;
  syncPdfStatusBadge();
}

export function disposeReadingViewPdfs(clearDom = false): void {
  origHandle?.dispose();
  origHandle = null;
  transHandle?.dispose();
  transHandle = null;
  pendingSel = null;
  if (clearDom) {
    const el = document.getElementById("view-reading");
    if (el) el.innerHTML = "";
  }
}

export function renderReadingView(): void {
  const s = getState();
  const el = document.getElementById("view-reading");
  const p = currentPaper();
  if (!el) return;
  disposeReadingViewPdfs(false);
  document.body.dataset.readMode = s.readMode;
  if (!p) {
    el.innerHTML = `<div style="display:flex;align-items:center;justify-content:center;height:100%;gap:12px;"><span class="pill">当前文献库为空</span><button type="button" class="btn sm primary" data-action="back-studio">返回工作台</button></div>`;
    return;
  }

  if (!p.translated_pdf_path && s.primaryPdfSide === "Translated") {
    s.primaryPdfSide = "Original";
  }

  ensureReadingTimer();

  const deskList = deskPapers();
  const deskSwitcher = deskList
    .map(
      (dp) =>
        `<button type="button" class="btn sm ghost ${dp.id === p.id ? "toggled" : ""}" title="${escapeAttr(dp.title || dp.id)}" data-action="open-paper-switch" data-paper-id="${escapeAttr(dp.id)}">${escapeHtml(formatPaperShortLabel(dp, 18))}</button>`,
    )
    .join("");
  const deskCollapsed = s.readingDeskCollapsed;

  el.innerHTML = `
    <div class="reading-shell">
      <header class="reading-topbar">
        <div class="reading-top-left">
          <button type="button" class="btn sm ghost" id="reading-back-btn" data-action="back-studio">← 返回工作台</button>
          <div class="reading-doc-title" title="${escapeAttr(p.title)}">${escapeHtml(p.title)}</div>
          ${
            deskList.length > 0
              ? `<div class="reading-desk-switcher${deskCollapsed ? " collapsed" : ""}" id="reading-desk-switcher">
                   <button type="button" class="btn sm ghost reading-desk-toggle" id="reading-desk-toggle-btn" data-action="toggle-reading-desk" aria-expanded="${!deskCollapsed}" aria-controls="reading-desk-strip-wrap" title="${deskCollapsed ? "展开在读文献栏" : "收起在读文献栏"}">
                     <span>在读</span>
                     <span class="reading-desk-count">${deskList.length}</span>
                     <svg class="reading-desk-chevron" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 18 15 12 9 6"/></svg>
                   </button>
                   <div class="reading-desk-strip-wrap" id="reading-desk-strip-wrap" aria-hidden="${deskCollapsed}">
                     <div class="reading-desk-strip">${deskSwitcher}</div>
                   </div>
                 </div>`
              : ""
          }
        </div>

        <div class="segmented has-thumb" id="reading-mode-segmented" role="tablist">
          <span class="seg-thumb" aria-hidden="true"></span>
          <button type="button" class="seg-btn ${s.readMode === "notes" ? "active" : ""}" data-action="set-read-mode" data-mode="notes" title="原文与笔记分栏 (⌘\\ / Ctrl+\\ 折叠侧栏)">原文 + 笔记</button>
          <button type="button" class="seg-btn ${s.readMode === "bilingual" ? "active" : ""}" data-action="set-read-mode" data-mode="bilingual">双语对照</button>
          <button type="button" class="seg-btn ${s.readMode === "focus" ? "active" : ""}" data-action="set-read-mode" data-mode="focus" title="专注全宽阅读 (⌘\\ / Ctrl+\\ 切换侧栏)">专注阅读</button>
        </div>

        <div class="reading-top-right">
          ${renderStatusSelectHtml({ id: "reading-status-select", paperId: p.id, status: p.reading, action: "set-status-select" })}
          <button type="button" class="btn sm ghost ${p.starred ? "toggled" : ""}" data-action="toggle-star" title="${p.starred ? "取消收藏" : "收藏"}">${p.starred ? SVG_STAR_ON : SVG_STAR_OFF}</button>
          <button type="button" class="btn sm ghost ${p.in_reading ? "toggled" : ""}" data-action="toggle-in-reading">在读</button>
          <button type="button" class="btn sm ghost ${p.in_deep_read ? "toggled" : ""}" data-action="toggle-in-deep-read">精读架</button>
          <span class="topbar-divider" aria-hidden="true"></span>
          <button type="button" class="btn sm ghost" data-action="goto-export">导出</button>
          <button type="button" class="btn sm ghost" data-action="goto-settings">设置</button>
          <button type="button" class="btn sm ${s.readingAiOpen ? "toggled" : ""}" id="reading-ai-toggle-btn" data-action="toggle-reading-ai" title="打开/收起右侧 AI 伴读 (/)">AI 伴读</button>
        </div>
      </header>

      <div class="reading-workspace" id="reading-workspace" data-read-mode="${s.readMode}" data-bilingual-pane="${s.readMode === "bilingual" ? s.bilingualPaneMode : "split"}" style="--bilingual-split:${Math.round(s.bilingualSplitRatio * 1000) / 10}%;">
        ${buildOrigPdfStageHtml(p)}
        <div class="reading-pane-resizer" id="reading-pane-resizer" role="separator" aria-orientation="vertical" title="拖动调整左右宽度，双击恢复均分"></div>
        <div class="reading-secondary-slot mode-${s.readMode}" id="reading-secondary-slot">
          ${
            s.readMode === "bilingual"
              ? buildBilingualSecondaryHtml(p)
              : s.readMode === "notes"
                ? buildReadingSidebarHtml(p)
                : ""
          }
        </div>
      </div>
    </div>
  `;

  syncAllReadingSegmentedThumbs(false);
  syncReadingAbstractFold();
  requestAnimationFrame(() => {
    syncAllReadingSegmentedThumbs(false);
    syncReadingAbstractFold();
  });
  syncReadingAiButtons();

  const shouldMountOrig = !(s.readMode === "bilingual" && s.bilingualPaneMode === "translated");
  const shouldMountTrans =
    s.readMode === "bilingual" &&
    s.bilingualPaneMode !== "original" &&
    Boolean(p.translated_pdf_path);
  void mountSidePdfs(p, shouldMountOrig, shouldMountTrans);
}

async function applyExactPdfScale(nextScale: number): Promise<void> {
  const s = getState();
  const clamped = Math.min(2.4, Math.max(0.55, Number(nextScale.toFixed(2))));
  pdfViewerState.scale = clamped;
  syncPdfStatusBadge();
  if (s.readMode === "bilingual" && s.bilingualPaneMode === "translated") {
    if (transHandle) await transHandle.setScale(clamped, true);
  } else if (s.readMode === "bilingual" && s.bilingualPaneMode === "original") {
    if (origHandle) await origHandle.setScale(clamped, true);
  } else {
    const ops: Array<Promise<void>> = [];
    if (origHandle) ops.push(origHandle.setScale(clamped, true));
    if (transHandle) ops.push(transHandle.setScale(clamped, false));
    await Promise.all(ops);
  }
  syncPdfStatusBadge();
}

async function fitActivePdfWidth(): Promise<void> {
  const s = getState();
  if (s.readMode === "bilingual" && s.bilingualPaneMode === "translated") {
    if (transHandle) {
      await transHandle.fitWidth(true);
      syncPdfStatusBadge();
    }
    return;
  }
  if (origHandle) {
    const fitted = await origHandle.fitWidth(true);
    if (s.readMode === "bilingual" && s.bilingualPaneMode === "split" && transHandle) {
      await transHandle.setScale(fitted, false);
    }
    syncPdfStatusBadge();
  }
}

function resolvePaperHomepageUrl(
  p: Paper,
): { url: string; label: string; isFallbackSearch: boolean } | null {
  const rawUrl = (p.url ?? "").trim();
  if (/^https?:\/\/\S+$/i.test(rawUrl)) {
    return { url: rawUrl, label: "文章主页", isFallbackSearch: false };
  }
  const rawDoi = (p.doi ?? "").trim();
  if (rawDoi) {
    const cleanDoi = rawDoi
      .replace(/^https?:\/\/(?:dx\.)?doi\.org\//i, "")
      .replace(/^doi:\s*/i, "")
      .trim();
    if (cleanDoi) {
      const arxivMatch = /^10\.48550\/arxiv\.(.+)$/i.exec(cleanDoi);
      if (arxivMatch?.[1]) {
        return {
          url: `https://arxiv.org/abs/${arxivMatch[1]}`,
          label: "arXiv 主页",
          isFallbackSearch: false,
        };
      }
      return {
        url: `https://doi.org/${cleanDoi}`,
        label: "文章主页",
        isFallbackSearch: false,
      };
    }
  }
  const title = (p.title ?? "").trim();
  if (title) {
    return {
      url: `https://scholar.google.com/scholar?q=${encodeURIComponent(title)}`,
      label: "检索主页",
      isFallbackSearch: true,
    };
  }
  return null;
}

export function getCurrentReadingPdfPage(): number {
  const s = getState();
  if (s.readMode === "bilingual" && s.bilingualPaneMode === "translated") {
    return Math.max(1, pdfViewerState.transPageNum || 1);
  }
  if (s.readMode !== "bilingual" && lastPrimaryMountedSide === "Translated") {
    return Math.max(1, pdfViewerState.transPageNum || 1);
  }
  return Math.max(1, pdfViewerState.pageNum || 1);
}

export function jumpToReadingPdfPage(page: number): void {
  const s = getState();
  const safePage = Math.max(1, Math.floor(page) || 1);
  if (s.readMode === "bilingual" && s.bilingualPaneMode === "translated") {
    const max = Math.max(1, pdfViewerState.transNumPages || safePage);
    transHandle?.scrollToPage(Math.min(safePage, max));
    return;
  }
  if (s.readMode !== "bilingual" && lastPrimaryMountedSide === "Translated") {
    const max = Math.max(1, pdfViewerState.transNumPages || safePage);
    origHandle?.scrollToPage(Math.min(safePage, max));
    return;
  }
  const max = Math.max(1, pdfViewerState.numPages || safePage);
  const target = Math.min(safePage, max);
  origHandle?.scrollToPage(target);
  if (s.readMode === "bilingual" && s.bilingualSyncScroll) {
    const tMax = Math.max(1, pdfViewerState.transNumPages || target);
    transHandle?.scrollToPage(Math.min(target, tMax));
  }
}

export function bindStaticReadingEvents(): void {
  const el = document.getElementById("view-reading");
  if (!el || staticReadingBound) return;
  staticReadingBound = true;

  void subscribeTranslationProgress((ev) => {
    const s = getState();
    s.translationProgress = ev;
    if (s.translatingPaperId !== ev.paper_id) return;
    if (s.view !== "reading" || s.readMode !== "bilingual") return;
    const mirror = document.getElementById("pdf-scroll-mirror");
    if (!mirror) return;
    const p = currentPaper();
    if (!p || p.id !== ev.paper_id) return;
    mirror.innerHTML = renderTranslationStageCardHtml({
      service: ev.service || s.preferences.translator_config.service,
      stage: ev.stage,
      message: ev.message,
      translatedChunks: ev.translated_chunks,
      elapsedSecs: ev.elapsed_secs,
      outputLayout: s.preferences.translator_config.output_layout,
    });
    syncMountedAgentLoaders(mirror);
  });

  const isTypingTarget = (node: EventTarget | null): boolean => {
    const t = node as HTMLElement | null;
    if (!t) return false;
    const tag = t.tagName;
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || t.isContentEditable;
  };

  window.addEventListener("keydown", (e) => {
    if (e.code !== "Space" || getState().view !== "reading" || isTypingTarget(e.target)) return;
    if (!spaceHeld) {
      spaceHeld = true;
      document.body.classList.add("pdf-space-pan");
    }
    e.preventDefault();
  });

  window.addEventListener("keyup", (e) => {
    if (e.code !== "Space" || !spaceHeld) return;
    spaceHeld = false;
    document.body.classList.remove("pdf-space-pan");
  });

  window.addEventListener("blur", () => {
    if (spaceHeld) {
      spaceHeld = false;
      document.body.classList.remove("pdf-space-pan");
    }
  });

  // Drag-to-pan (when Pan mode active, Spacebar held, or middle mouse button) + Resizable bilingual splitter
  el.addEventListener("mousedown", (e) => {
    const rawTarget = e.target as HTMLElement | null;
    if (!rawTarget) return;

    const resizer = rawTarget.closest<HTMLElement>("#reading-pane-resizer");
    if (resizer && e.button === 0) {
      e.preventDefault();
      const ws = document.getElementById("reading-workspace");
      if (!ws) return;
      resizer.classList.add("dragging");
      document.body.classList.add("resizing-bilingual");
      const wsRect = ws.getBoundingClientRect();
      const onMove = (ev: MouseEvent) => {
        const nextRatio = Math.min(0.72, Math.max(0.28, (ev.clientX - wsRect.left) / Math.max(240, wsRect.width)));
        getState().bilingualSplitRatio = nextRatio;
        ws.style.setProperty("--bilingual-split", `${(nextRatio * 100).toFixed(1)}%`);
      };
      const onUp = () => {
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        resizer.classList.remove("dragging");
        document.body.classList.remove("resizing-bilingual");
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
      return;
    }

    const scrollEl = rawTarget.closest<HTMLElement>(".pdf-scroll");
    if (!scrollEl) return;
    const s = getState();
    const wantPan = e.button === 1 || (e.button === 0 && (s.pdfPanMode || spaceHeld));
    if (!wantPan || rawTarget.closest(".float-overlay")) return;
    e.preventDefault();
    const startX = e.clientX;
    const startY = e.clientY;
    const baseLeft = scrollEl.scrollLeft;
    const baseTop = scrollEl.scrollTop;
    scrollEl.classList.add("panning");
    const onMove = (ev: MouseEvent) => {
      scrollEl.scrollLeft = baseLeft - (ev.clientX - startX);
      scrollEl.scrollTop = baseTop - (ev.clientY - startY);
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      scrollEl.classList.remove("panning");
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  });

  el.addEventListener("dblclick", (e) => {
    const resizer = (e.target as HTMLElement | null)?.closest<HTMLElement>("#reading-pane-resizer");
    if (!resizer) return;
    getState().bilingualSplitRatio = 0.5;
    document.getElementById("reading-workspace")?.style.setProperty("--bilingual-split", "50%");
    resyncReadingPdfLayout();
  });

  // Ctrl/Cmd + Wheel zoom inside PDF viewports
  el.addEventListener(
    "wheel",
    (e) => {
      if (!(e.ctrlKey || e.metaKey)) return;
      const wrap = (e.target as HTMLElement | null)?.closest<HTMLElement>(".pdf-viewport-wrap");
      if (!wrap) return;
      e.preventDefault();
      pendingWheelZoomSteps += e.deltaY < 0 ? 1 : -1;
      const preview = Math.min(2.4, Math.max(0.55, Number((pdfViewerState.scale + pendingWheelZoomSteps * 0.1).toFixed(2))));
      const zb = document.getElementById("rla-pdf-zoom-reset");
      if (zb) zb.textContent = `${Math.round(preview * 100)}%`;
      const tzb = document.getElementById("rla-trans-zoom-ind");
      if (tzb) tzb.textContent = `${Math.round(preview * 100)}%`;
      if (wheelZoomTimer !== null) window.clearTimeout(wheelZoomTimer);
      wheelZoomTimer = window.setTimeout(() => {
        const steps = pendingWheelZoomSteps;
        pendingWheelZoomSteps = 0;
        wheelZoomTimer = null;
        if (steps !== 0) {
          void applyExactPdfScale(pdfViewerState.scale + steps * 0.1);
        }
      }, 90);
    },
    { passive: false },
  );

  el.addEventListener("change", (e) => {
    const sel = (e.target as HTMLElement | null)?.closest<HTMLSelectElement>(
      'select[data-action="set-status-select"]',
    );
    if (!sel) return;
    const p = currentPaper();
    const st = sel.value as ReadingStatus;
    if (!p || !st) return;
    void (async () => {
      try {
        const updated = await setReadingStatus(p.id, st);
        replacePaperInStore(updated);
        sel.className = `status-select status-${updated.reading.toLowerCase()}`;
        const statusCell = document.getElementById("reading-sidebar-status");
        if (statusCell) statusCell.textContent = readingStatusLabel(updated.reading);
        await recordActivityDelta(st === "DeepRead" ? 15 : 5, p.id, 0);
        updateGlobalBadges();
        showToast(`已更新阅读状态：${readingStatusLabel(updated.reading)}`);
      } catch (err) {
        showToast(parseIpcError(err).message);
      }
    })();
  });

  el.addEventListener("input", (e) => {
    const t = e.target as HTMLTextAreaElement | null;
    if (t && t.id === "reading-note-textarea") {
      const p = currentPaper();
      if (p) p.handwritten_note = t.value;
    }
  });

  // Text selection inside PDF.js .textLayer -> floating highlight/comment bar
  el.addEventListener("mouseup", (e) => {
    const target = e.target as HTMLElement | null;
    if (target?.closest(".float-overlay")) return;
    const p = currentPaper();
    if (!p) return;

    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
      if (!target?.closest(".pdf-hl-rect")) {
        clearFloatingOverlays();
      }
      return;
    }

    const range = sel.getRangeAt(0);
    const quote = sel.toString().trim();
    if (!quote) {
      clearFloatingOverlays();
      return;
    }

    const anchorNode =
      range.commonAncestorContainer.nodeType === Node.ELEMENT_NODE
        ? (range.commonAncestorContainer as HTMLElement)
        : range.commonAncestorContainer.parentElement;
    const stage = anchorNode?.closest<HTMLElement>(".pdf-page-stage[data-page][data-side]");
    const wrap = anchorNode?.closest<HTMLElement>(".pdf-viewport-wrap");
    if (!stage || !wrap) return;

    const stageRect = stage.getBoundingClientRect();
    const wrapRect = wrap.getBoundingClientRect();
    if (stageRect.width < 10 || stageRect.height < 10) return;

    const clientRects = Array.from(range.getClientRects()).filter((r) => r.width >= 2 && r.height >= 2);
    const rawNorm: NormRect[] = clientRects.map((r) => ({
      x: Math.max(0, Math.min(1, (r.left - stageRect.left) / stageRect.width)),
      y: Math.max(0, Math.min(1, (r.top - stageRect.top) / stageRect.height)),
      w: Math.max(0.005, Math.min(1, r.width / stageRect.width)),
      h: Math.max(0.008, Math.min(1, r.height / stageRect.height)),
    }));
    const rects_norm = mergeLineRects(rawNorm);
    if (!rects_norm.length) return;

    const firstRect = clientRects[0];
    const anchorX = firstRect.left + firstRect.width / 2 - wrapRect.left;
    const anchorY = firstRect.top - wrapRect.top;

    showSelectionToolbar({
      side: (stage.dataset.side as HighlightSide) || "Original",
      page: Number(stage.dataset.page || "1"),
      quote,
      rects_norm,
      anchorX,
      anchorY,
      wrapEl: wrap,
    });
  });

  el.addEventListener("click", (e) => {
    const rawTarget = e.target as HTMLElement | null;
    if (!rawTarget) return;

    // Selection toolbar quick actions
    const selAct = rawTarget.closest<HTMLElement>("[data-sel-action]");
    if (selAct && pendingSel) {
      const p = currentPaper();
      if (!p) return;
      const act = selAct.dataset.selAction;
      if (act === "copy") {
        void navigator.clipboard?.writeText(pendingSel.quote);
        clearFloatingOverlays();
        window.getSelection()?.removeAllRanges();
        showToast("已复制选中文本");
      } else if (act === "comment") {
        const snapPending = { ...pendingSel };
        showHighlightCommentPopover({
          wrap: snapPending.wrapEl,
          anchorX: snapPending.anchorX,
          anchorY: snapPending.anchorY,
          pending: snapPending,
        });
      } else if (act === "hl") {
        const color = (selAct.dataset.color as HighlightColor) || "Amber";
        const hl: PdfHighlight = {
          id: `hl-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
          paper_id: p.id,
          side: pendingSel.side,
          page: pendingSel.page,
          color,
          rects_norm: pendingSel.rects_norm,
          quote: pendingSel.quote,
          comment: "",
          created_at_utc: new Date().toISOString(),
        };
        clearFloatingOverlays();
        window.getSelection()?.removeAllRanges();
        void (async () => {
          try {
            const saved = await upsertHighlight(hl);
            getState().highlights.push(saved);
            selectedHighlightId = saved.id;
            await recordActivityDelta(1, p.id, 1);
            refreshHighlightLayersAndSidebar(p);
            showToast("已添加高亮");
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
      }
      return;
    }

    // Clicking an existing highlight rectangle on the page
    const hlRect = rawTarget.closest<HTMLElement>(".pdf-hl-rect[data-hl-id]");
    if (hlRect) {
      const hlId = hlRect.dataset.hlId;
      const hl = getState().highlights.find((h) => h.id === hlId);
      const wrap = hlRect.closest<HTMLElement>(".pdf-viewport-wrap");
      if (hl && wrap) {
        selectedHighlightId = hl.id;
        const p = currentPaper();
        if (p) refreshHighlightLayersAndSidebar(p);
        const rRect = hlRect.getBoundingClientRect();
        const wRect = wrap.getBoundingClientRect();
        showHighlightCommentPopover({
          wrap,
          anchorX: rRect.left + rRect.width / 2 - wRect.left,
          anchorY: rRect.top - wRect.top,
          existing: hl,
        });
      }
      return;
    }

    const target = rawTarget.closest<HTMLElement>("[data-action]");
    if (!target || target.tagName === "SELECT") return;
    const action = target.dataset.action;
    const p = currentPaper();
    const s = getState();

    switch (action) {
      case "back-studio":
        clearFloatingOverlays();
        s.returnToReading = null;
        selectFieldMode(s.lastSpatialMode || "home");
        break;
      case "open-paper-switch": {
        const pid = target.dataset.paperId;
        if (pid) openPaperInReader(pid, s.readMode);
        break;
      }
      case "set-read-mode": {
        const mode = (target.dataset.mode || "notes") as ReadMode;
        if (s.readMode === mode || !p) return;
        if (focusClearTimer !== null) {
          window.clearTimeout(focusClearTimer);
          focusClearTimer = null;
        }
        clearFloatingOverlays();
        s.readMode = mode;
        document.body.dataset.readMode = mode;
        const seg = document.getElementById("reading-mode-segmented");
        const slot = document.getElementById("reading-secondary-slot");
        const ws = document.getElementById("reading-workspace");
        if (seg && slot && ws) {
          seg.querySelectorAll(".seg-btn[data-mode]").forEach((b) => {
            b.classList.toggle("active", b.getAttribute("data-mode") === mode);
          });
          syncSegmentedThumb(seg, true);
          ws.setAttribute("data-read-mode", mode);
          ws.setAttribute("data-bilingual-pane", mode === "bilingual" ? s.bilingualPaneMode : "split");
          slot.className = `reading-secondary-slot mode-${mode}`;
          const desiredPrimarySide = getPrimarySideForCurrentMode(p);
          const needPrimaryRemount =
            desiredPrimarySide !== lastPrimaryMountedSide ||
            (mode === "bilingual" && s.bilingualPaneMode !== "translated" && !origHandle) ||
            (mode !== "bilingual" && !origHandle);
          const origToolbarEl = document.getElementById("orig-pdf-toolbar");
          if (origToolbarEl) {
            origToolbarEl.outerHTML = buildOrigPdfToolbarHtml(p);
          }
          if (mode === "bilingual") {
            slot.innerHTML = buildBilingualSecondaryHtml(p);
            requestAnimationFrame(() => {
              syncSegmentedThumbsIn(slot, false);
              syncSegmentedThumbsIn(document.getElementById("orig-pdf-toolbar"), false);
            });
            if (needPrimaryRemount && s.bilingualPaneMode !== "translated") {
              void mountSidePdfs(p, true, s.bilingualPaneMode !== "original" && Boolean(p.translated_pdf_path));
            } else {
              if (s.bilingualPaneMode !== "translated") {
                void origHandle?.setScale(computeDisplayScaleForMode("bilingual"), false).then(() => syncPdfStatusBadge());
              }
              if (p.translated_pdf_path && s.bilingualPaneMode !== "original") {
                void mountSidePdfs(p, false, true);
              }
            }
          } else {
            transHandle?.dispose();
            transHandle = null;
            if (needPrimaryRemount) {
              void mountSidePdfs(p, true, false);
            } else {
              void origHandle?.setScale(pdfViewerState.scale, false).then(() => syncPdfStatusBadge());
            }
            if (mode === "notes") {
              slot.innerHTML = buildReadingSidebarHtml(p, false);
              syncReadingAbstractFold();
              requestAnimationFrame(() => syncReadingAbstractFold());
            } else {
              focusClearTimer = window.setTimeout(() => {
                focusClearTimer = null;
                if (getState().readMode === "focus") slot.innerHTML = "";
              }, 450);
            }
            requestAnimationFrame(() => {
              syncSegmentedThumbsIn(slot, false);
              syncSegmentedThumbsIn(document.getElementById("orig-pdf-toolbar"), false);
            });
          }
          toggleReadingAiViaHost(s.readingAiOpen);
        } else {
          renderReadingView();
        }
        break;
      }
      case "set-bilingual-pane": {
        const nextPane = (target.dataset.pane || "split") as BilingualPaneMode;
        if (!p || s.bilingualPaneMode === nextPane) return;
        const prevPane = s.bilingualPaneMode;
        clearFloatingOverlays();
        if (bilingualDisposeTimer !== null) {
          window.clearTimeout(bilingualDisposeTimer);
          bilingualDisposeTimer = null;
        }
        s.bilingualPaneMode = nextPane;
        const ws = document.getElementById("reading-workspace");
        const slot = document.getElementById("reading-secondary-slot");
        if (ws && slot) {
          ws.setAttribute("data-bilingual-pane", nextPane);

          const origMoved = prevPane === "original" || nextPane === "original";
          const transSeg = document.getElementById("bilingual-pane-seg-trans");
          const transDyn = document.getElementById("bilingual-toolbar-dynamic");

          if (!origMoved && transSeg && transDyn) {
            // Keep #bilingual-pane-seg-trans mounted so the thumb glides smoothly (Tip 015 g)
            transSeg.querySelectorAll<HTMLElement>(".seg-btn[data-pane]").forEach((b) => {
              b.classList.toggle("active", b.getAttribute("data-pane") === nextPane);
            });
            syncSegmentedThumb(transSeg, true);
            transDyn.innerHTML = buildBilingualToolbarDynamicHtml(p);
          } else {
            const origToolbarEl = document.getElementById("orig-pdf-toolbar");
            if (origToolbarEl) origToolbarEl.outerHTML = buildOrigPdfToolbarHtml(p);
            const transToolbarEl = document.getElementById("bilingual-pdf-toolbar");
            if (transToolbarEl) {
              const curDyn = document.getElementById("bilingual-toolbar-dynamic");
              const curSeg = document.getElementById("bilingual-pane-seg-trans");
              if (curSeg && curDyn) {
                curDyn.innerHTML = buildBilingualToolbarDynamicHtml(p);
                curSeg.querySelectorAll<HTMLElement>(".seg-btn[data-pane]").forEach((b) => {
                  b.classList.toggle("active", b.getAttribute("data-pane") === nextPane);
                });
              } else {
                transToolbarEl.outerHTML = buildBilingualToolbarHtml(p);
              }
            } else {
              slot.innerHTML = buildBilingualSecondaryHtml(p);
            }
            const destSeg =
              nextPane === "original"
                ? document.getElementById("bilingual-pane-seg-orig")
                : document.getElementById("bilingual-pane-seg-trans");
            animateSegmentedThumbFrom(
              destSeg,
              `[data-pane="${prevPane}"]`,
              `[data-pane="${nextPane}"]`,
            );
          }

          if (nextPane === "original") {
            if (!origHandle) {
              void mountSidePdfs(p, true, false);
            } else {
              void origHandle.setScale(computeDisplayScaleForMode("bilingual"), false).then(() => syncPdfStatusBadge());
            }
            bilingualDisposeTimer = window.setTimeout(() => {
              bilingualDisposeTimer = null;
              if (getState().bilingualPaneMode === "original") {
                transHandle?.dispose();
                transHandle = null;
              }
            }, 320);
          } else if (nextPane === "translated") {
            if (!transHandle && p.translated_pdf_path) {
              void mountSidePdfs(p, false, true);
            } else {
              void transHandle?.setScale(computeDisplayScaleForMode("bilingual"), false).then(() => syncPdfStatusBadge());
            }
            bilingualDisposeTimer = window.setTimeout(() => {
              bilingualDisposeTimer = null;
              if (getState().bilingualPaneMode === "translated") {
                origHandle?.dispose();
                origHandle = null;
              }
            }, 320);
          } else {
            const needOrig = !origHandle;
            const needTrans = !transHandle && Boolean(p.translated_pdf_path);
            if (needOrig || needTrans) {
              void mountSidePdfs(p, needOrig, needTrans);
            }
            if (!needOrig) {
              void origHandle?.setScale(computeDisplayScaleForMode("bilingual"), false).then(() => syncPdfStatusBadge());
            }
            if (!needTrans) {
              void transHandle?.setScale(computeDisplayScaleForMode("bilingual"), false).then(() => syncPdfStatusBadge());
            }
          }
        } else {
          renderReadingView();
        }
        break;
      }
      case "set-primary-side": {
        const sideChoice = target.dataset.side === "Translated" ? "Translated" : "Original";
        if (!p || s.primaryPdfSide === sideChoice) return;
        clearFloatingOverlays();
        s.primaryPdfSide = sideChoice;
        const sideSeg = document.getElementById("primary-side-seg");
        if (sideSeg) {
          sideSeg.querySelectorAll<HTMLElement>(".seg-btn[data-side]").forEach((b) => {
            b.classList.toggle("active", b.getAttribute("data-side") === sideChoice);
          });
          syncSegmentedThumb(sideSeg, true);
          void mountSidePdfs(p, true, false);
        } else {
          const origToolbarEl = document.getElementById("orig-pdf-toolbar");
          if (origToolbarEl) {
            origToolbarEl.outerHTML = buildOrigPdfToolbarHtml(p);
            requestAnimationFrame(() => {
              syncSegmentedThumbsIn(document.getElementById("orig-pdf-toolbar"), false);
            });
            void mountSidePdfs(p, true, false);
          } else {
            renderReadingView();
          }
        }
        break;
      }
      case "toggle-reading-abstract": {
        if (!p) break;
        const wrap = document.getElementById("rs-abstract-wrap");
        const toggle = document.getElementById("rs-abstract-toggle");
        const label = toggle?.querySelector("span");
        const sidebar = wrap?.closest<HTMLElement>(".reading-sidebar");
        const expanded = !expandedAbstractPaperIds.has(p.id);
        if (expanded) expandedAbstractPaperIds.add(p.id);
        else expandedAbstractPaperIds.delete(p.id);
        syncReadingAbstractFold();
        wrap?.classList.toggle("is-expanded", expanded);
        toggle?.setAttribute("aria-expanded", String(expanded));
        if (label) label.textContent = expanded ? "收起摘要" : "展开完整摘要";
        if (!expanded && sidebar && wrap && sidebar.scrollTop > wrap.offsetTop) {
          sidebar.scrollTop = Math.max(0, wrap.offsetTop - 8);
        }
        break;
      }
      case "toggle-reading-highlights": {
        s.readingHighlightsCollapsed = !s.readingHighlightsCollapsed;
        const collapsed = s.readingHighlightsCollapsed;
        const btn = document.getElementById("rs-highlights-toggle");
        const body = document.getElementById("rs-highlights-body");
        const hint = document.getElementById("rs-highlights-hint");
        const count = p ? p.evidence.length + s.highlights.filter((h) => h.paper_id === p.id).length : 0;
        btn?.setAttribute("aria-expanded", String(!collapsed));
        body?.classList.toggle("collapsed", collapsed);
        body?.setAttribute("aria-hidden", String(collapsed));
        if (hint) hint.textContent = collapsed && count > 0 ? "已折叠" : "";
        break;
      }
      case "toggle-pdf-pan":
        s.pdfPanMode = !s.pdfPanMode;
        document.querySelectorAll<HTMLElement>('[data-action="toggle-pdf-pan"]').forEach((btn) =>
          btn.classList.toggle("toggled", s.pdfPanMode),
        );
        document.querySelectorAll<HTMLElement>(".pdf-scroll").forEach((sc) =>
          sc.classList.toggle("pan-mode", s.pdfPanMode),
        );
        showToast(s.pdfPanMode ? "已开启抓手拖拽（可用鼠标左键拖动画布）" : "已切回文本划选模式");
        break;
      case "toggle-reading-ai":
        toggleReadingAiViaHost(!s.readingAiOpen);
        break;
      case "reading-side-tab": {
        const wantAi = target.dataset.tab === "ai";
        if (s.readingAiOpen !== wantAi) {
          toggleReadingAiViaHost(wantAi);
        }
        break;
      }
      case "toggle-sync-scroll":
        s.bilingualSyncScroll = !s.bilingualSyncScroll;
        target.classList.toggle("toggled", s.bilingualSyncScroll);
        showToast(s.bilingualSyncScroll ? "已开启双语同步滚动/翻页" : "已切换为双栏独立翻页");
        break;
      case "translate-paper":
        if (p && p.pdf_path) {
          const svc = s.preferences.translator_config.service;
          s.translatingPaperId = p.id;
          s.translationProgress = {
            paper_id: p.id,
            stage: svc === "acp" ? "bridge" : "layout",
            service: svc,
            translated_chunks: 0,
            elapsed_secs: 0,
            message:
              svc === "acp"
                ? "正在启动本机回环 ACP 翻译会话（无工具只读）…"
                : `正在调用 ${svc.toUpperCase()} 准备版面解析…`,
          };
          const slot = document.getElementById("reading-secondary-slot");
          if (slot && s.readMode === "bilingual") {
            slot.innerHTML = buildBilingualSecondaryHtml(p, false);
            syncMountedAgentLoaders(slot);
          }
          void (async () => {
            try {
              const res = await translatePaperPdf(p.id, s.sessionTranslatorKey || null);
              replacePaperInStore(res.paper);
              invalidatePdfCache(p.id, "Translated");
              s.translatingPaperId = null;
              s.translationProgress = null;
              if (s.readMode === "bilingual") {
                const mSlot = document.getElementById("reading-secondary-slot");
                if (mSlot) mSlot.innerHTML = buildBilingualSecondaryHtml(res.paper, false);
                await mountSidePdfs(res.paper, false, true);
              }
              showToast("译文 PDF 生成完成");
            } catch (err) {
              s.translatingPaperId = null;
              s.translationProgress = null;
              const mSlot = document.getElementById("reading-secondary-slot");
              if (mSlot && s.readMode === "bilingual") {
                mSlot.innerHTML = buildBilingualSecondaryHtml(p, false);
                if (p.translated_pdf_path) await mountSidePdfs(p, false, true);
              }
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      case "cancel-translate":
        void cancelPaperTranslation().then(() => {
          showToast("已请求取消翻译");
        });
        break;
      case "attach-translated-pdf":
        if (p) {
          void (async () => {
            try {
              const path = await pickLocalPdfDialog();
              const resolved = path ?? (!("__TAURI_INTERNALS__" in window) ? "attached-translated.pdf" : null);
              if (!resolved) return;
              const updated = await attachTranslatedPdf(p.id, resolved);
              replacePaperInStore(updated);
              invalidatePdfCache(p.id, "Translated");
              renderReadingView();
              showToast("已关联本地译文 PDF");
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      case "set-status":
        if (p && target.dataset.status) {
          const st = target.dataset.status as ReadingStatus;
          void (async () => {
            try {
              const updated = await setReadingStatus(p.id, st);
              replacePaperInStore(updated);
              await recordActivityDelta(st === "DeepRead" ? 15 : 5, p.id, 0);
              updateGlobalBadges();
              renderReadingView();
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      case "toggle-star":
        if (p) {
          void (async () => {
            try {
              const updated = await toggleStarred(p.id);
              replacePaperInStore(updated);
              updateGlobalBadges();
              renderReadingView();
              showToast(updated.starred ? "已收藏" : "已取消收藏");
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      case "toggle-in-reading":
        if (p) {
          void (async () => {
            try {
              const updated = await toggleInReading(p.id);
              replacePaperInStore(updated);
              updateGlobalBadges();
              renderReadingView();
              showToast(updated.in_reading ? "已加入在读" : "已移出在读");
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      case "toggle-in-deep-read":
        if (p) {
          void (async () => {
            try {
              const updated = await toggleInDeepRead(p.id);
              replacePaperInStore(updated);
              updateGlobalBadges();
              renderReadingView();
              showToast(updated.in_deep_read ? "已加入精读架" : "已移出精读架");
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      case "goto-export":
        openStudioFromReading("export");
        break;
      case "goto-settings":
        openStudioFromReading("settings");
        break;
      case "open-translator-settings":
        openStudioFromReading("settings");
        openSettingsDetail("connectors");
        break;
      case "save-note":
        if (p) {
          const ta = document.getElementById("reading-note-textarea") as HTMLTextAreaElement | null;
          const noteText = ta ? ta.value : p.handwritten_note;
          void (async () => {
            try {
              const updated = await updateHandwrittenNote(p.id, noteText);
              replacePaperInStore(updated);
              await recordActivityDelta(6, p.id, 1);
              showToast("笔记已保存至本地工作区");
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      case "jump-hl": {
        const hlId = target.dataset.hlId ?? null;
        const page = Number(target.dataset.hlPage || "1");
        const side = (target.dataset.hlSide as HighlightSide) || "Original";
        if (!p) break;
        if (side === "Translated" && !p.translated_pdf_path) {
          showToast("当前文献尚未生成译文 PDF");
          break;
        }
        selectedHighlightId = hlId;
        if (s.readMode !== "bilingual") {
          const curPrimary = getPrimarySideForCurrentMode(p);
          if (side !== curPrimary) {
            clearFloatingOverlays();
            s.primaryPdfSide = side;
            const sideSeg = document.getElementById("primary-side-seg");
            if (sideSeg) {
              sideSeg.querySelectorAll<HTMLElement>(".seg-btn[data-side]").forEach((b) => {
                b.classList.toggle("active", b.getAttribute("data-side") === side);
              });
              syncSegmentedThumb(sideSeg, true);
            } else {
              const origToolbarEl = document.getElementById("orig-pdf-toolbar");
              if (origToolbarEl) {
                origToolbarEl.outerHTML = buildOrigPdfToolbarHtml(p);
                requestAnimationFrame(() => {
                  syncSegmentedThumbsIn(document.getElementById("orig-pdf-toolbar"), false);
                });
              }
            }
            void (async () => {
              await mountSidePdfs(p, true, false);
              refreshHighlightLayersAndSidebar(p);
              origHandle?.scrollToPage(page);
            })();
          } else {
            refreshHighlightLayersAndSidebar(p);
            origHandle?.scrollToPage(page);
          }
        } else if (
          (side === "Translated" && s.bilingualPaneMode === "original") ||
          (side === "Original" && s.bilingualPaneMode === "translated")
        ) {
          const prevPane = s.bilingualPaneMode;
          if (bilingualDisposeTimer !== null) {
            window.clearTimeout(bilingualDisposeTimer);
            bilingualDisposeTimer = null;
          }
          s.bilingualPaneMode = "split";
          const ws = document.getElementById("reading-workspace");
          const slot = document.getElementById("reading-secondary-slot");
          if (ws) ws.setAttribute("data-bilingual-pane", "split");
          const origToolbarEl = document.getElementById("orig-pdf-toolbar");
          if (origToolbarEl) origToolbarEl.outerHTML = buildOrigPdfToolbarHtml(p);
          if (slot) {
            const transToolbarEl = document.getElementById("bilingual-pdf-toolbar");
            if (transToolbarEl) {
              const curDyn = document.getElementById("bilingual-toolbar-dynamic");
              const curSeg = document.getElementById("bilingual-pane-seg-trans");
              if (curSeg && curDyn) {
                curDyn.innerHTML = buildBilingualToolbarDynamicHtml(p);
                curSeg.querySelectorAll<HTMLElement>(".seg-btn[data-pane]").forEach((b) => {
                  b.classList.toggle("active", b.getAttribute("data-pane") === "split");
                });
              } else {
                transToolbarEl.outerHTML = buildBilingualToolbarHtml(p);
              }
            } else {
              slot.innerHTML = buildBilingualSecondaryHtml(p);
            }
          }
          animateSegmentedThumbFrom(
            document.getElementById("bilingual-pane-seg-trans"),
            `[data-pane="${prevPane}"]`,
            `[data-pane="split"]`,
          );
          const needOrig = !origHandle;
          const needTrans = !transHandle && Boolean(p.translated_pdf_path);
          void (async () => {
            if (needOrig || needTrans) {
              await mountSidePdfs(p, needOrig, needTrans);
            }
            refreshHighlightLayersAndSidebar(p);
            if (side === "Translated") transHandle?.scrollToPage(page);
            else origHandle?.scrollToPage(page);
          })();
        } else {
          refreshHighlightLayersAndSidebar(p);
          if (side === "Translated") transHandle?.scrollToPage(page);
          else origHandle?.scrollToPage(page);
        }
        break;
      }
      case "del-hl": {
        const hlId = target.dataset.hlId;
        if (hlId) {
          void (async () => {
            try {
              await deleteHighlight(hlId);
              s.highlights = s.highlights.filter((h) => h.id !== hlId);
              if (selectedHighlightId === hlId) selectedHighlightId = null;
              if (p) refreshHighlightLayersAndSidebar(p);
              showToast("已删除高亮");
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      }
      case "pdf-prev":
        if (s.readMode === "bilingual" && s.bilingualPaneMode === "translated") {
          if (transHandle && pdfViewerState.transPageNum > 1) {
            transHandle.scrollToPage(pdfViewerState.transPageNum - 1);
          }
        } else if (origHandle) {
          const isPrimaryTrans = s.readMode !== "bilingual" && lastPrimaryMountedSide === "Translated";
          const cur = isPrimaryTrans ? pdfViewerState.transPageNum : pdfViewerState.pageNum;
          if (cur > 1) {
            origHandle.scrollToPage(cur - 1);
            if (s.readMode === "bilingual" && s.bilingualSyncScroll) transHandle?.scrollToPage(cur - 1);
          }
        }
        break;
      case "pdf-next":
        if (s.readMode === "bilingual" && s.bilingualPaneMode === "translated") {
          if (transHandle && pdfViewerState.transPageNum < (pdfViewerState.transNumPages || 1)) {
            transHandle.scrollToPage(pdfViewerState.transPageNum + 1);
          }
        } else if (origHandle) {
          const isPrimaryTrans = s.readMode !== "bilingual" && lastPrimaryMountedSide === "Translated";
          const cur = isPrimaryTrans ? pdfViewerState.transPageNum : pdfViewerState.pageNum;
          const total = (isPrimaryTrans ? pdfViewerState.transNumPages : pdfViewerState.numPages) || 1;
          if (cur < total) {
            origHandle.scrollToPage(cur + 1);
            if (s.readMode === "bilingual" && s.bilingualSyncScroll) transHandle?.scrollToPage(cur + 1);
          }
        }
        break;
      case "pdf-zoom-in":
        void applyExactPdfScale(pdfViewerState.scale + 0.15);
        break;
      case "pdf-zoom-out":
        void applyExactPdfScale(pdfViewerState.scale - 0.15);
        break;
      case "pdf-zoom-reset":
        void applyExactPdfScale(1.25);
        break;
      case "pdf-fit-width":
        void fitActivePdfWidth();
        break;
      case "toggle-reading-desk": {
        s.readingDeskCollapsed = !s.readingDeskCollapsed;
        const collapsed = s.readingDeskCollapsed;
        const sw = document.getElementById("reading-desk-switcher");
        const btn = document.getElementById("reading-desk-toggle-btn");
        const wrap = document.getElementById("reading-desk-strip-wrap");
        sw?.classList.toggle("collapsed", collapsed);
        btn?.setAttribute("aria-expanded", String(!collapsed));
        btn?.setAttribute("title", collapsed ? "展开在读文献栏" : "收起在读文献栏");
        wrap?.setAttribute("aria-hidden", String(collapsed));
        scheduleSaveUiSessionState();
        break;
      }
      case "open-paper-homepage":
        if (p) {
          const hp = resolvePaperHomepageUrl(p);
          if (!hp) {
            showToast("当前文献缺少 DOI 或文章链接，请先点击「在线补全」");
            break;
          }
          void openExternalUrl(hp.url).catch((err) => {
            showToast(`打开文章主页失败：${parseIpcError(err).message}`);
          });
        }
        break;
      case "open-paper-doi":
        if (p && p.doi) {
          const clean = p.doi
            .trim()
            .replace(/^https?:\/\/(?:dx\.)?doi\.org\//i, "")
            .replace(/^doi:\s*/i, "");
          if (clean) {
            void openExternalUrl(`https://doi.org/${clean}`).catch((err) => {
              showToast(`打开 DOI 链接失败：${parseIpcError(err).message}`);
            });
          }
        }
        break;
      case "enrich-paper-online":
        if (p) {
          const btn = document.getElementById("reading-enrich-online-btn") as HTMLButtonElement | null;
          if (btn) btn.disabled = true;
          showToast("正在通过 OpenAlex / arXiv 在线补全题录…");
          void (async () => {
            try {
              const res = await enrichPaperMetadataOnline(p.id);
              replacePaperInStore(res.paper);
              updateGlobalBadges();
              refreshHighlightLayersAndSidebar(res.paper);
              showToast(res.message);
            } catch (err) {
              showToast(`在线补全失败：${parseIpcError(err).message}`);
            } finally {
              const curBtn = document.getElementById("reading-enrich-online-btn") as HTMLButtonElement | null;
              if (curBtn) curBtn.disabled = false;
            }
          })();
        }
        break;
      case "extract-paper-metadata":
        if (p && p.pdf_path) {
          showToast("正在离线提取 PDF 题录与摘要…");
          void (async () => {
            try {
              const updated = await enrichPaperMetadataOffline(p);
              if (updated) {
                replacePaperInStore(updated);
                updateGlobalBadges();
                refreshHighlightLayersAndSidebar(updated);
                showToast(`已更新题录信息：${updated.title.slice(0, 32)}`);
              } else {
                showToast("未发现新的可补充题录字段（可能是扫描版 PDF 或信息已完整）");
              }
            } catch (err) {
              showToast(`提取题录失败：${parseIpcError(err).message}`);
            }
          })();
        }
        break;
      case "attach-pdf":
        if (p) {
          void (async () => {
            try {
              const path = await pickLocalPdfDialog();
              const resolved = path ?? (!("__TAURI_INTERNALS__" in window) ? "attached-local.pdf" : null);
              if (!resolved) return;
              await attachLocalPdf(p.id, resolved);
              invalidatePdfCache(p.id, "Original");
              const snap = await getWorkspaceSnapshot();
              applyWorkspaceSnapshot(snap);
              renderReadingView();
              showToast("已安全关联本地 PDF 副本");
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
    }
  });
}
