import {
  attachLocalPdf,
  deleteHighlight,
  getWorkspaceSnapshot,
  parseIpcError,
  pickLocalPdfDialog,
  setReadingStatus,
  toggleInDeepRead,
  toggleInReading,
  toggleStarred,
  updateHandwrittenNote,
  type Paper,
  type ReadingStatus,
} from "../ipc";
import { invalidatePdfCache, pdfViewerState, renderPdfIntoCanvas } from "../pdf_viewer";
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
import type { ReadMode } from "../state/types";
import { escapeAttr, escapeHtml } from "../utils/html";
import {
  currentPaper,
  deskPapers,
  openPaperInReader,
  openSettingsDetail,
  openStudioFromReading,
  recordActivityDelta,
  selectFieldMode,
  updateGlobalBadges,
} from "./navigation";

let readingTimerId: number | null = null;
let lastLoadedCanvasPaperId: string | null = null;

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

function syncPdfStatusBadge(): void {
  const pageInd = document.getElementById("rla-pdf-page-ind");
  if (pageInd) {
    const total = pdfViewerState.numPages || 1;
    pageInd.textContent = `${pdfViewerState.pageNum} / ${total}`;
  }
  const zoomBtn = document.getElementById("rla-pdf-zoom-reset");
  if (zoomBtn) {
    zoomBtn.textContent = `${Math.round(pdfViewerState.scale * 100)}%`;
  }
  const statusEl = document.getElementById("rla-pdf-status");
  if (statusEl) {
    if (pdfViewerState.error) {
      statusEl.textContent = `PDF 渲染提示：${pdfViewerState.error}`;
      statusEl.style.color = "var(--terracotta, #b55d35)";
    } else if (pdfViewerState.loading) {
      statusEl.textContent = "正在加载 PDF 页面……";
      statusEl.style.color = "var(--ink-muted)";
    } else {
      statusEl.textContent = "";
    }
  }
}

function replacePaperInStore(updated: Paper): void {
  const s = getState();
  const idx = s.papers.findIndex((p) => p.id === updated.id);
  if (idx >= 0) s.papers[idx] = updated;
}

function buildOrigPdfStageHtml(p: Paper): string {
  const zoomPct = Math.round(pdfViewerState.scale * 100);
  const pageTotal = pdfViewerState.numPages || 1;
  return `
    <div class="pdf-stage">
      <div class="pdf-toolbar">
        <div style="display:flex; align-items:center; gap:5px;">
          <button type="button" class="btn sm" data-action="pdf-prev" title="上一页">${SVG_LEFT}</button>
          <span id="rla-pdf-page-ind" style="font-size:12px; font-family:var(--font-mono); padding:0 4px;">${pdfViewerState.pageNum} / ${pageTotal}</span>
          <button type="button" class="btn sm" data-action="pdf-next" title="下一页">${SVG_RIGHT}</button>
          <button type="button" class="btn sm" data-action="pdf-zoom-out" title="缩小">-</button>
          <button type="button" class="btn sm" id="rla-pdf-zoom-reset" data-action="pdf-zoom-reset" title="重置缩放">${zoomPct}%</button>
          <button type="button" class="btn sm" data-action="pdf-zoom-in" title="放大">+</button>
        </div>
        <div style="display:flex; align-items:center; gap:6px;">
          <span id="rla-pdf-status" style="font-size:11.5px; color:var(--ink-muted);"></span>
          <button type="button" class="btn sm" data-action="attach-pdf">${p.pdf_path ? "更换本地 PDF" : "关联本地 PDF"}</button>
        </div>
      </div>

      <div class="pdf-viewport-wrap">
        <div class="pdf-scroll" id="pdf-scroll-orig">
          ${
            p.pdf_path
              ? `<div class="pdf-page-sheet" style="width:auto; max-width:100%; padding:18px 20px;">
                   <canvas id="rla-pdf-canvas" style="display:block; margin:0 auto; max-width:100%;"></canvas>
                 </div>`
              : `<article class="pdf-page-sheet" style="display:flex; flex-direction:column; gap:10px; align-items:flex-start;">
                   <span class="pill">尚未关联本地 PDF</span>
                   <div style="font-size:15px; font-weight:600;">${escapeHtml(p.title)}</div>
                   <div style="font-size:12.5px; color:var(--ink-muted); line-height:1.6;">
                     当前样例条目仅包含摘要与指标；请关联本地 PDF 文件以在左侧画布阅读正文，或切换到含内置样本的文献 P01。
                   </div>
                   <div style="display:flex; gap:8px; margin-top:4px;">
                     <button type="button" class="btn primary sm" data-action="attach-pdf">选择本机 PDF</button>
                     ${p.id !== "p01" ? `<button type="button" class="btn sm" data-action="open-paper-switch" data-paper-id="p01">打开示例 PDF (P01)</button>` : ""}
                   </div>
                 </article>`
          }
        </div>
      </div>
    </div>
  `;
}

function buildBilingualSecondaryHtml(p: Paper): string {
  const s = getState();
  const tr = s.preferences.translator_config;
  return `
    <div class="reading-pane-anim" style="display:flex; flex-direction:column; flex:1; min-height:0; width:100%; height:100%;">
      <div class="pdf-stage">
        <div class="pdf-toolbar">
          <div style="display:flex; align-items:center; gap:6px;">
            <span style="font-size:12px; font-weight:600;">双语对照区域</span>
            <span class="pill">${escapeHtml(p.translated_pdf_path ? "已关联译文" : "等待 Phase R3 / R4")}</span>
          </div>
          <div style="display:flex; align-items:center; gap:6px;">
            <button type="button" class="btn sm" data-action="open-translator-settings">翻译引擎设置</button>
          </div>
        </div>
        <div class="pdf-viewport-wrap">
          <div class="pdf-scroll" id="pdf-scroll-mirror">
            <article class="pdf-page-sheet" style="display:flex; flex-direction:column; gap:10px; align-items:flex-start;">
              <span class="pill sage">独立 Sidecar 翻译接口 · ${tr.output_layout === "dual" ? "双语混排" : "纯中文对照"}</span>
              <div style="font-size:15px; font-weight:600;">${escapeHtml(p.title_zh || p.title)}</div>
              <div style="font-size:12.5px; color:var(--ink-muted); line-height:1.7;">
                ${
                  p.translated_pdf_path
                    ? `已登记本地译文路径：<span style="font-family:var(--font-mono);">${escapeHtml(p.translated_pdf_path)}</span>。`
                    : "自动解析与独立 Sidecar 版面保留翻译将在 Phase R3 / R4 交付。你可在右侧或工作台「设置 · 翻译与集成」预先配置模型服务。"
                }
              </div>
              ${
                p.abstract_text
                  ? `<div style="padding:10px 12px; border-radius:8px; background:var(--bg-canvas); border:1px solid var(--border); font-size:12.5px; line-height:1.7; width:100%;">
                       <strong>中文摘要参考：</strong>${escapeHtml(p.abstract_text)}
                     </div>`
                  : ""
              }
            </article>
          </div>
        </div>
      </div>
    </div>
  `;
}

function buildReadingSidebarHtml(p: Paper): string {
  const s = getState();
  const pHighlights = s.highlights.filter((h) => h.paper_id === p.id);
  const dotColor: Record<string, string> = {
    Amber: "#e5a918",
    Sage: "#3f9366",
    Terracotta: "#d8835a",
    Rose: "#d65173",
  };

  return `
    <div class="reading-pane-anim" style="display:flex; flex-direction:column; width:100%; height:100%; min-height:0;">
      <aside class="reading-sidebar">
        <div class="card">
          <div class="card-head">
            <span style="font-size:12.5px; font-weight:600;">文献信息</span>
            <span class="pill">${escapeHtml(p.id.toUpperCase())} · ${p.year}</span>
          </div>
          <div style="font-size:13.5px; font-weight:600; line-height:1.4;">${escapeHtml(p.title)}</div>
          ${p.title_zh ? `<div style="font-size:12px; color:var(--ink-muted);">${escapeHtml(p.title_zh)}</div>` : ""}
          <div style="font-size:12px; color:var(--ink-muted);">${escapeHtml(p.authors)}</div>
          <div style="font-size:12px; color:var(--ink-muted);">${escapeHtml(p.venue)} · ${p.year}</div>
          ${p.doi ? `<div style="font-size:12px; color:var(--accent); font-family:var(--font-mono);">DOI: ${escapeHtml(p.doi)}</div>` : ""}
          ${p.keywords.length ? `<div class="chip-row">${p.keywords.map((k) => `<span class="pill">${escapeHtml(k)}</span>`).join("")}</div>` : ""}
          ${p.abstract_text ? `<div style="padding:8px 10px; border-radius:8px; background:var(--bg-canvas); font-size:12px; line-height:1.6; color:var(--ink-muted);">${escapeHtml(p.abstract_text)}</div>` : ""}
        </div>

        <div class="card">
          <div class="card-head">
            <span style="font-size:12.5px; font-weight:600;">核验指标与高亮 (${p.evidence.length + pHighlights.length})</span>
          </div>
          ${
            p.evidence.length === 0 && pHighlights.length === 0
              ? `<div style="font-size:12px; color:var(--ink-faint);">当前文献暂无离线核验指标或高亮</div>`
              : `${p.evidence
                  .map(
                    (ev) => `
                  <div class="paper-item" style="padding:8px 10px;">
                    <div style="display:flex; justify-content:space-between; gap:6px; font-size:11.5px;">
                      <strong>${escapeHtml(ev.label)}</strong>
                      <span class="pill ${ev.verified_by_human ? "sage" : ""}">P${ev.page} · ${ev.verified_by_human ? "已人工核验" : "待核验"}</span>
                    </div>
                    <div style="font-size:12px; color:var(--ink-muted);">${escapeHtml(ev.value)}</div>
                  </div>`,
                  )
                  .join("")}
                ${pHighlights
                  .map(
                    (hl) => `
                  <div class="paper-item" style="padding:8px 10px;">
                    <div style="display:flex; justify-content:space-between; align-items:center;">
                      <div style="display:flex; align-items:center; gap:6px;">
                        <span style="width:8px;height:8px;border-radius:999px;background:${dotColor[hl.color] || "#e5a918"};"></span>
                        <span style="font-size:11px; color:var(--ink-muted); font-family:var(--font-mono);">P${hl.page}</span>
                      </div>
                      <button type="button" class="icon-btn" style="width:20px;height:20px;" data-action="del-hl" data-hl-id="${escapeAttr(hl.id)}">${SVG_CLOSE}</button>
                    </div>
                    <div style="font-size:12px; line-height:1.5;">${escapeHtml(hl.quote)}</div>
                    ${hl.comment ? `<div class="paper-item-quote">${escapeHtml(hl.comment)}</div>` : ""}
                  </div>`,
                  )
                  .join("")}`
          }
        </div>

        <div class="card">
          <div class="card-head">
            <span style="font-size:12.5px; font-weight:600;">手写笔记</span>
            <button type="button" class="btn sm primary" id="reading-save-note-btn" data-action="save-note">保存笔记</button>
          </div>
          <textarea class="note-area" id="reading-note-textarea" placeholder="记录阅读笔记（仅保存在本地，默认不外发）……">${escapeHtml(p.handwritten_note)}</textarea>
        </div>
      </aside>
    </div>
  `;
}

export function renderReadingView(): void {
  const s = getState();
  const el = document.getElementById("view-reading");
  const p = currentPaper();
  if (!el || !p) return;

  ensureReadingTimer();

  const deskSwitcher = deskPapers()
    .map(
      (dp) =>
        `<button type="button" class="btn sm ${dp.id === p.id ? "toggled" : ""}" data-action="open-paper-switch" data-paper-id="${escapeAttr(dp.id)}">${escapeHtml(dp.id.toUpperCase())}</button>`,
    )
    .join("");

  el.innerHTML = `
    <div class="reading-shell">
      <header class="reading-topbar">
        <div class="reading-top-left">
          <button type="button" class="btn sm" id="reading-back-btn" data-action="back-studio">← 返回工作台</button>
          <div class="reading-doc-title" title="${escapeAttr(p.title)}">${escapeHtml(p.title)}</div>
          ${deskSwitcher ? `<div style="display:flex; gap:4px; align-items:center;"><span style="font-size:11px;color:var(--ink-faint);">在读：</span>${deskSwitcher}</div>` : ""}
        </div>

        <div class="segmented has-thumb" id="reading-mode-segmented" role="tablist">
          <span class="seg-thumb" aria-hidden="true"></span>
          <button type="button" class="seg-btn ${s.readMode === "notes" ? "active" : ""}" data-action="set-read-mode" data-mode="notes">原文 + 笔记</button>
          <button type="button" class="seg-btn ${s.readMode === "bilingual" ? "active" : ""}" data-action="set-read-mode" data-mode="bilingual">双语对照</button>
          <button type="button" class="seg-btn ${s.readMode === "focus" ? "active" : ""}" data-action="set-read-mode" data-mode="focus">专注阅读</button>
        </div>

        <div class="reading-top-right">
          ${(
            [
              ["Unread", "未读"],
              ["Read", "已读"],
              ["DeepRead", "精读"],
            ] as const
          )
            .map(
              ([st, lbl]) =>
                `<button type="button" class="btn sm ${p.reading === st ? "primary" : ""}" data-action="set-status" data-status="${st}">${lbl}</button>`,
            )
            .join("")}
          <button type="button" class="btn sm ${p.starred ? "toggled" : ""}" data-action="toggle-star" title="收藏">${p.starred ? SVG_STAR_ON : SVG_STAR_OFF}</button>
          <button type="button" class="btn sm ${p.in_reading ? "toggled" : ""}" data-action="toggle-in-reading">在读</button>
          <button type="button" class="btn sm ${p.in_deep_read ? "toggled" : ""}" data-action="toggle-in-deep-read">精读</button>
          <button type="button" class="btn sm" data-action="goto-export">导出</button>
          <button type="button" class="btn sm" data-action="goto-settings">设置</button>
        </div>
      </header>

      <div class="reading-workspace" id="reading-workspace" data-read-mode="${s.readMode}">
        ${buildOrigPdfStageHtml(p)}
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

  syncSegmentedThumb(document.getElementById("reading-mode-segmented"), false);
  requestAnimationFrame(() => syncSegmentedThumb(document.getElementById("reading-mode-segmented"), false));

  if (p.pdf_path) {
    const targetPage = lastLoadedCanvasPaperId === p.id ? pdfViewerState.pageNum : 1;
    lastLoadedCanvasPaperId = p.id;
    void renderPdfIntoCanvas(p.id, targetPage, syncPdfStatusBadge);
  }
}

export function bindStaticReadingEvents(): void {
  const el = document.getElementById("view-reading");
  if (!el) return;

  el.addEventListener("input", (e) => {
    const t = e.target as HTMLTextAreaElement | null;
    if (t && t.id === "reading-note-textarea") {
      const p = currentPaper();
      if (p) p.handwritten_note = t.value;
    }
  });

  el.addEventListener("click", (e) => {
    const target = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-action]");
    if (!target) return;
    const action = target.dataset.action;
    const p = currentPaper();
    const s = getState();

    switch (action) {
      case "back-studio":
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
        s.readMode = mode;
        const seg = document.getElementById("reading-mode-segmented");
        const slot = document.getElementById("reading-secondary-slot");
        const ws = document.getElementById("reading-workspace");
        if (seg && slot && ws) {
          seg.querySelectorAll(".seg-btn[data-mode]").forEach((b) => {
            b.classList.toggle("active", b.getAttribute("data-mode") === mode);
          });
          syncSegmentedThumb(seg, true);
          ws.setAttribute("data-read-mode", mode);
          slot.className = `reading-secondary-slot mode-${mode}`;
          if (mode === "bilingual") slot.innerHTML = buildBilingualSecondaryHtml(p);
          else if (mode === "notes") slot.innerHTML = buildReadingSidebarHtml(p);
          else {
            window.setTimeout(() => {
              if (getState().readMode === "focus") slot.innerHTML = "";
            }, 320);
          }
        } else {
          renderReadingView();
        }
        break;
      }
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
              showToast(updated.in_deep_read ? "已标记精读" : "已取消精读");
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
      case "del-hl": {
        const hlId = target.dataset.hlId;
        if (hlId) {
          void (async () => {
            try {
              await deleteHighlight(hlId);
              s.highlights = s.highlights.filter((h) => h.id !== hlId);
              renderReadingView();
              showToast("已删除高亮");
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      }
      case "pdf-prev":
        if (p?.pdf_path && pdfViewerState.pageNum > 1) {
          void renderPdfIntoCanvas(p.id, pdfViewerState.pageNum - 1, syncPdfStatusBadge);
        }
        break;
      case "pdf-next":
        if (p?.pdf_path && pdfViewerState.pageNum < (pdfViewerState.numPages || 1)) {
          void renderPdfIntoCanvas(p.id, pdfViewerState.pageNum + 1, syncPdfStatusBadge);
        }
        break;
      case "pdf-zoom-in":
        if (p?.pdf_path) {
          pdfViewerState.scale = Math.min(2.4, Number((pdfViewerState.scale + 0.15).toFixed(2)));
          void renderPdfIntoCanvas(p.id, pdfViewerState.pageNum, syncPdfStatusBadge);
        }
        break;
      case "pdf-zoom-out":
        if (p?.pdf_path) {
          pdfViewerState.scale = Math.max(0.6, Number((pdfViewerState.scale - 0.15).toFixed(2)));
          void renderPdfIntoCanvas(p.id, pdfViewerState.pageNum, syncPdfStatusBadge);
        }
        break;
      case "pdf-zoom-reset":
        if (p?.pdf_path) {
          pdfViewerState.scale = 1.25;
          void renderPdfIntoCanvas(p.id, pdfViewerState.pageNum, syncPdfStatusBadge);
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
              invalidatePdfCache(p.id);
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
