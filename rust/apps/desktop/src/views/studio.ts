import {
  getWorkspaceSnapshot,
  importLocalPaper,
  loadDemoData,
  parseIpcError,
  pickLocalPdfDialog,
  searchPapers,
  setReadingStatus,
  toggleInDeepRead,
  toggleInReading,
  toggleStarred,
  undoOperation,
  type Paper,
  type ReadingStatus,
} from "../ipc";
import { enrichPaperMetadataOffline } from "../pdf_metadata";
import { syncPreviewAscii } from "../renderers/livingAscii";
import { syncAllThemeEngines } from "../renderers/themeManager";
import {
  applyWorkspaceSnapshot,
  getState,
  showToast,
  SVG_CLOSE,
  SVG_STAR_OFF,
  SVG_STAR_ON,
} from "../state/store";
import { escapeAttr, escapeHtml, readingStatusLabel } from "../utils/html";
import { attachRailHoverIntent } from "../utils/hoverIntent";
import {
  renderAuthorAvatarGroupHtml,
  renderEmptyStateHtml,
  renderProgressBarHtml,
  renderStatusSelectHtml,
} from "../utils/uiComponents";
import {
  backToSettingsOverview,
  countCategoryPapers,
  deskPapers,
  getCategoryById,
  getCategoryPath,
  getChildCategories,
  getRootCategoryId,
  inboxPapers,
  isFieldActive,
  openPaperInReader,
  paperMatchesCategory,
  returnToReadingFromStudio,
  selectFieldMode,
  syncAgentVisibility,
  trayPapers,
  triggerAgentPrompt,
  updateGlobalBadges,
} from "./navigation";
import {
  bindSettingsEvents,
  buildSettingsFieldHtml,
  patchSettingsTabContentInPlace,
  syncSettingsNavThumb,
} from "./settings";
import {
  bindToolsEvents,
  buildExportFieldHtml,
  buildHistoryFieldHtml,
  buildStatsFieldHtml,
  buildToolsFieldHtml,
  syncStatsPeriodThumb,
} from "./tools";
import { openLiteratureSearchModal } from "./literatureSearchModal";
import { openZoteroImportModal } from "./zoteroImportModal";

let lastFieldPaneKey = "";
let lastSearchUiMode: "idle" | "search" | "panel" = "idle";
let searchFlipTimer: number | null = null;
let heroReturnTimer: number | null = null;
let remoteSearchSeq = 0;

const COLLECTION_BATCH_SIZE = 48;
const COLLECTION_SHOW_ALL_THRESHOLD = 60;
const savedStudioScrollByKey = new Map<string, number>();
const savedSearchScrollByKey = new Map<string, number>();
const collectionVisibleCountByKey = new Map<string, number>();
let pendingScrollOverride: number | null = null;
let pendingFocusPaperIndex: number | null = null;
let pendingLiveAnnouncement = "";

function getStudioScrollKey(s = getState()): string {
  const q = s.search.trim().toLowerCase();
  if (s.fieldMode === "home" && q) return `home:search:${q}`;
  if (s.fieldMode === "library") return `library:${s.activeCategory}:${q}`;
  if (s.fieldMode === "settings") return `settings:${s.settingsTab ?? "overview"}`;
  return `${s.fieldMode}:${q}`;
}

export function captureStudioScroll(): void {
  const s = getState();
  if (!isFieldActive()) return;
  const key = getStudioScrollKey(s);
  const scrollEl = document.getElementById("studio-scroll");
  if (scrollEl) savedStudioScrollByKey.set(key, scrollEl.scrollTop);
  const searchScroll = document.getElementById("search-results-scroll");
  if (searchScroll) savedSearchScrollByKey.set(key, searchScroll.scrollTop);
}

export function scrollStudioToTop(): void {
  pendingScrollOverride = 0;
  savedStudioScrollByKey.set(getStudioScrollKey(), 0);
  const scrollEl = document.getElementById("studio-scroll");
  if (scrollEl) scrollEl.scrollTop = 0;
}

function getSpatialEnterClass(mode: string, isPureSearch: boolean): string {
  if (isPureSearch) return "enter-search";
  if (mode === "library" || mode === "inbox") return "enter-from-left";
  if (mode === "desk" || mode === "tray") return "enter-from-right";
  return "enter-from-bottom";
}

function renderCollectionStageHtml(poolOverride?: Paper[]): string {
  const s = getState();
  const q = s.search.trim().toLowerCase();
  let base = poolOverride ?? s.papers;
  if (s.fieldMode === "inbox") base = base.filter((p) => p.categories.includes("inbox"));
  else if (s.fieldMode === "desk") base = base.filter((p) => p.in_reading);
  else if (s.fieldMode === "tray") base = base.filter((p) => p.in_deep_read);

  const searchFiltered = poolOverride
    ? base
    : base.filter((p) => {
        if (!q) return true;
        const colPaths = p.categories.map((k) => getCategoryPath(k).toLowerCase()).join(" ");
        return (
          p.title.toLowerCase().includes(q) ||
          p.title_zh.toLowerCase().includes(q) ||
          p.authors.toLowerCase().includes(q) ||
          p.venue.toLowerCase().includes(q) ||
          p.doi.toLowerCase().includes(q) ||
          colPaths.includes(q) ||
          p.handwritten_note.toLowerCase().includes(q)
        );
      });

  const filtered = searchFiltered.filter(
    (p) => s.fieldMode !== "library" || paperMatchesCategory(p, s.activeCategory),
  );

  if (s.fieldMode === "home" && q) {
    return `
      <div class="search-results-drawer">
        <div class="search-results-head">
          <span style="font-size:calc(12.5px * var(--ui-scale, 1)); color:var(--ink-muted);">找到 <strong style="color:var(--ink);">${filtered.length}</strong> 篇匹配文献</span>
          <div style="display:flex; align-items:center; gap:8px;">
            <span style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-faint);">滚轮浏览</span>
            <button type="button" class="btn sm ghost" data-action="goto-library">文献库全览 →</button>
          </div>
        </div>
        ${
          filtered.length === 0
            ? renderEmptyStateHtml({
                size: "card",
                kind: "no-results",
                title: "没有找到匹配的文献",
                description: "试试更短的关键词、作者姓氏或 DOI",
                actions: [
                  { label: "清空搜索", action: "clear-search", variant: "primary" },
                  { label: "查看全部文献", action: "goto-library", variant: "ghost" },
                ],
              })
            : `<div class="search-results-scroll" id="search-results-scroll">
                 ${filtered
                   .map((p) => {
                     const colKeys = p.categories.filter((k) => k !== "inbox");
                     const colHtml = colKeys.length
                       ? `<button type="button" class="cat-chip-link" data-action="jump-category" data-cat-id="${escapeAttr(colKeys[0])}" title="按此专题分级筛选"><span class="cat-dot"></span><span>${escapeHtml(getCategoryPath(colKeys[0]))}</span></button>`
                       : `<span class="cat-chip-link" style="cursor:default;"><span class="cat-dot accent"></span><span>待整理</span></span>`;
                     return `
                       <div class="search-result-row">
                         <div class="search-result-main">
                           <div class="paper-item-title" data-action="open-reader" data-paper-id="${escapeAttr(p.id)}">${escapeHtml(p.title)}</div>
                           <div class="paper-card-meta-row" style="justify-content:flex-start;">
                             ${renderAuthorAvatarGroupHtml(p.authors, { maxVisible: 2, showText: true, compact: true })}
                             <span class="paper-venue-year">${escapeHtml(p.venue)} · ${p.year}</span>
                             ${colHtml}
                             <span style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-faint);">${escapeHtml(readingStatusLabel(p.reading))}</span>
                           </div>
                           ${p.handwritten_note ? `<div class="search-result-note">${escapeHtml(p.handwritten_note)}</div>` : ""}
                         </div>
                         <div class="search-result-actions">
                           <button type="button" class="btn sm ghost ${p.in_reading ? "toggled" : ""}" data-action="toggle-in-reading" data-paper-id="${escapeAttr(p.id)}">在读</button>
                           <button type="button" class="btn sm ghost ${p.in_deep_read ? "toggled" : ""}" data-action="toggle-in-deep-read" data-paper-id="${escapeAttr(p.id)}">精读架</button>
                           <button type="button" class="btn sm ghost" data-action="open-reader-bilingual" data-paper-id="${escapeAttr(p.id)}">双语</button>
                           <button type="button" class="btn sm primary" data-action="open-reader" data-paper-id="${escapeAttr(p.id)}">打开</button>
                         </div>
                       </div>`;
                   })
                   .join("")}
                 ${filtered.length > 10 ? `<div class="list-end-note compact">已显示全部 ${filtered.length} 篇匹配文献</div>` : ""}
               </div>`
        }
      </div>
    `;
  }

  const completedCount = filtered.filter((p) => p.reading !== "Unread").length;
  const progressBlock =
    filtered.length > 0
      ? `<div class="library-progress-inline">${renderProgressBarHtml({
          label: "已读进度",
          value: completedCount,
          max: filtered.length,
          displayText: `${completedCount}/${filtered.length}`,
          tone: "sage",
          compact: true,
        })}</div>`
      : "";

  const toolbarRight =
    s.fieldMode === "inbox"
      ? `<div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
           ${progressBlock}
           <button type="button" class="btn sm" data-action="import-pdf">+ 导入 PDF</button>
           <button type="button" class="btn sm accent" data-action="agent-classify-inbox">交给 Agent 整理</button>
         </div>`
      : s.fieldMode === "tray"
        ? `<div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
             ${progressBlock}
             <button type="button" class="btn sm" data-action="export-tray">导出 (${filtered.length})</button>
             <button type="button" class="btn sm accent" data-action="agent-compare-tray">发给 Agent 对比</button>
           </div>`
        : s.fieldMode === "library"
          ? `<div style="display:flex; gap:12px; align-items:center; flex-wrap:wrap;">
               ${progressBlock}
               <span style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted);" title="${s.preferences.zotero_enabled ? "目录结构映射自本机 Zotero 只读核对" : "本地独立多级专题树，无需安装 Zotero"}">${s.preferences.zotero_enabled ? "Zotero 只读" : "本地专题"} · ${filtered.length} 篇</span>
             </div>`
          : `<div style="display:flex; gap:12px; align-items:center; flex-wrap:wrap;">
               ${progressBlock}
               <span style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted);">${filtered.length} 篇</span>
             </div>`;

  let toolbarHtml = "";
  if (s.fieldMode === "library") {
    const roots = getChildCategories(null);
    const inboxCnt = countCategoryPapers("inbox", searchFiltered);
    const activeKey = s.activeCategory;
    const activeRootKey =
      activeKey !== "all" && activeKey !== "inbox" ? getRootCategoryId(activeKey) : null;
    const activeSubList = activeRootKey ? getChildCategories(activeRootKey) : [];

    const rootChipsHtml = [
      `<button type="button" class="chip ${activeKey === "all" ? "active" : ""}" data-action="set-category" data-cat-id="all">全部 (${searchFiltered.length})</button>`,
      ...roots.map((rc) => {
        const cnt = countCategoryPapers(rc.id, searchFiltered);
        const hasChildren = getChildCategories(rc.id).length > 0;
        const isSel = activeKey === rc.id || activeRootKey === rc.id;
        return `<button type="button" class="chip ${isSel ? "active" : ""}" data-action="set-category" data-cat-id="${escapeAttr(rc.id)}">${escapeHtml(rc.name)}${hasChildren ? " ▾" : ""} (${cnt})</button>`;
      }),
      inboxCnt > 0
        ? `<button type="button" class="chip ${activeKey === "inbox" ? "active" : ""}" data-action="set-category" data-cat-id="inbox">待整理 (${inboxCnt})</button>`
        : "",
    ].join("");

    const subRowHtml = activeSubList.length
      ? `<div class="sub-collection-row">
           <span class="tree-branch-prefix">↳ ${escapeHtml(getCategoryById(activeRootKey!)?.name ?? "")} /</span>
           <button type="button" class="chip ${activeKey === activeRootKey ? "active" : ""}" data-action="set-category" data-cat-id="${escapeAttr(activeRootKey!)}">全部子集 (${countCategoryPapers(activeRootKey!, searchFiltered)})</button>
           ${activeSubList
             .map((sc) => {
               const cnt = countCategoryPapers(sc.id, searchFiltered);
               return `<button type="button" class="chip ${activeKey === sc.id ? "active" : ""}" data-action="set-category" data-cat-id="${escapeAttr(sc.id)}">${escapeHtml(sc.name)} (${cnt})</button>`;
             })
             .join("")}
         </div>`
      : "";

    toolbarHtml = `
      <div class="field-toolbar library-tree-toolbar">
        <div class="library-toolbar-top">
          <div class="chip-row">${rootChipsHtml}</div>
          ${toolbarRight}
        </div>
        ${subRowHtml}
      </div>
    `;
  } else {
    toolbarHtml = `
      <div class="field-toolbar">
        <div class="chip-row">
          <span style="font-size:calc(12.5px * var(--ui-scale, 1)); color:var(--ink-muted);">显示 ${filtered.length} 篇文献</span>
        </div>
        ${toolbarRight}
      </div>
    `;
  }

  const hlCountByPaper = new Map<string, number>();
  for (const h of s.highlights) {
    hlCountByPaper.set(h.paper_id, (hlCountByPaper.get(h.paper_id) ?? 0) + 1);
  }

  return `
    ${toolbarHtml}
    ${
      s.papers.length === 0
        ? `<div class="ui-empty-state size-page kind-first-use" id="studio-empty-library-card">
            <svg class="ui-empty-svg" viewBox="0 0 64 48" fill="none" aria-hidden="true">
              <rect x="14" y="9" width="26" height="30" rx="4" fill="var(--bg-subtle)" stroke="var(--border-strong)" stroke-width="1.5"/>
              <rect x="24" y="13" width="26" height="26" rx="4" fill="var(--bg-paper)" stroke="var(--accent)" stroke-width="1.5"/>
              <path d="M30 22h14M30 28h10" stroke="var(--border-strong)" stroke-width="1.5" stroke-linecap="round"/>
            </svg>
            <div class="ui-empty-title">当前工作区尚无文献</div>
            <div class="ui-empty-desc">
              新建工作区保持干净。可导入本地 PDF、从正在运行的 Zotero 10 只读预览导入，或载入示例文献熟悉功能。
            </div>
            <div class="ui-empty-actions">
              <button type="button" class="btn sm primary" data-action="import-pdf">+ 导入本地 PDF</button>
              <button type="button" class="btn sm" id="studio-empty-lit-search-btn" data-action="open-lit-search">从 OpenAlex / arXiv 检索导入</button>
              <button type="button" class="btn sm" id="studio-empty-zotero-btn" data-action="open-zotero-import">${s.zoteroProbe?.running ? "从 Zotero 10 预览导入（已检测到运行）" : "从 Zotero 10 预览导入..."}</button>
              <button type="button" class="btn sm ghost" id="studio-empty-load-demo-btn" data-action="load-demo-data">载入 8 篇示例文献（可撤销）</button>
            </div>
          </div>`
        : filtered.length === 0
          ? q || (s.fieldMode === "library" && s.activeCategory !== "all")
            ? renderEmptyStateHtml({
                size: "card",
                kind: "no-results",
                title: "没有找到匹配的文献",
                description: "当前搜索或专题筛选下没有结果，可一键重置条件。",
                actions: [
                  { label: "重置筛选", action: "reset-filter", variant: "primary" },
                  { label: "查看全部文献", action: "goto-library", variant: "ghost" },
                ],
              })
            : s.fieldMode === "inbox"
              ? renderEmptyStateHtml({
                  size: "card",
                  kind: "all-done",
                  title: "待整理区已清空",
                  description: "新导入的文献会先落在这里，等待你或 Agent 给出归类建议。",
                  actions: [
                    { label: "导入 PDF", action: "import-pdf", variant: "primary" },
                    { label: "前往文献库", action: "goto-library", variant: "ghost" },
                  ],
                })
              : renderEmptyStateHtml({
                  size: "card",
                  kind: "empty-shelf",
                  title: s.fieldMode === "tray" ? "精读架暂时为空" : "在读书架暂时为空",
                  description: "在文献库卡片上点击「在读」或「精读架」，即可快速加入此处。",
                  actions: [{ label: "前往文献库", action: "goto-library", variant: "primary" }],
                })
          : (() => {
              const filterKey = getStudioScrollKey(s);
              const isBatched = filtered.length > COLLECTION_SHOW_ALL_THRESHOLD;
              const visibleLimit = isBatched
                ? (collectionVisibleCountByKey.get(filterKey) ?? COLLECTION_BATCH_SIZE)
                : filtered.length;
              const visiblePapers = isBatched ? filtered.slice(0, visibleLimit) : filtered;
              const remaining = Math.max(0, filtered.length - visiblePapers.length);
              const footerHtml =
                remaining > 0
                  ? `<div class="list-show-more-bar">
                       <button type="button" class="btn sm list-show-more-btn" data-action="collection-show-more" data-filter-key="${escapeAttr(filterKey)}" data-prev-count="${visiblePapers.length}" data-step="${Math.min(COLLECTION_BATCH_SIZE, remaining)}">显示更多（还有 ${remaining} 篇）</button>
                       <span class="list-show-more-meta">当前显示 ${visiblePapers.length} / 共 ${filtered.length} 篇</span>
                     </div>`
                  : filtered.length > 12
                    ? `<div class="list-end-note">已显示全部 ${filtered.length} 篇文献</div>`
                    : "";
              return `<div class="field-grid">
            ${visiblePapers
              .map((p) => {
                const colKeys = p.categories.filter((k) => k !== "inbox");
                const cornerTlHtml = colKeys.length
                  ? `<button type="button" class="cat-chip-link" data-action="jump-category" data-cat-id="${escapeAttr(colKeys[0])}" title="按此专题筛选${colKeys.length > 1 ? `（共 ${colKeys.length} 个专题）` : ""}"><span class="cat-dot"></span><span>${escapeHtml(getCategoryPath(colKeys[0]))}</span></button>${colKeys.length > 1 ? `<span class="cat-more-count">+${colKeys.length - 1}</span>` : ""}`
                  : `<span class="cat-chip-link" style="cursor:default;"><span class="cat-dot accent"></span><span>待整理</span></span>`;

                const hlCnt = hlCountByPaper.get(p.id) ?? 0;
                const signals: string[] = [];
                if (p.pdf_path) signals.push(`<span class="signal-tag"><span class="signal-dot sage"></span>PDF</span>`);
                if (p.translated_pdf_path) signals.push(`<span class="signal-tag"><span class="signal-dot accent"></span>双语</span>`);
                if (hlCnt > 0) signals.push(`<span class="signal-tag">高亮 ${hlCnt}</span>`);
                if (p.evidence.length > 0) signals.push(`<span class="signal-tag">证据 ${p.evidence.length}</span>`);
                if (signals.length === 0) signals.push(`<span class="signal-tag muted">仅题录</span>`);

                return `
                  <article class="paper-item" tabindex="-1" data-paper-card="${escapeAttr(p.id)}">
                    <div class="paper-card-top">
                      <div class="paper-corner-tl">${cornerTlHtml}</div>
                      <div class="paper-corner-tr">
                        ${renderStatusSelectHtml({ paperId: p.id, status: p.reading, action: "card-set-status", compact: true })}
                        <button type="button" class="btn sm ghost ${p.starred ? "toggled" : ""}" data-action="toggle-star" data-paper-id="${escapeAttr(p.id)}" title="${p.starred ? "取消收藏" : "收藏"}">${p.starred ? SVG_STAR_ON : SVG_STAR_OFF}</button>
                      </div>
                    </div>

                    <div class="paper-item-title" data-action="open-reader" data-paper-id="${escapeAttr(p.id)}" title="${escapeAttr(p.title)}">${escapeHtml(p.title)}</div>

                    <div class="paper-card-meta-row">
                      ${renderAuthorAvatarGroupHtml(p.authors, { maxVisible: 3, showText: true, compact: true })}
                      <span class="paper-venue-year">${escapeHtml(p.venue)} · ${p.year}</span>
                    </div>

                    ${p.handwritten_note ? `<div class="paper-item-quote">${escapeHtml(p.handwritten_note)}</div>` : ""}

                    <div class="paper-card-bottom">
                      <div class="paper-corner-bl">${signals.join("")}</div>
                      <div class="paper-corner-br">
                        <button type="button" class="btn sm ghost ${p.in_reading ? "toggled" : ""}" data-action="toggle-in-reading" data-paper-id="${escapeAttr(p.id)}">在读</button>
                        <button type="button" class="btn sm ghost ${p.in_deep_read ? "toggled" : ""}" data-action="toggle-in-deep-read" data-paper-id="${escapeAttr(p.id)}">精读架</button>
                        <button type="button" class="btn sm" data-action="open-reader-bilingual" data-paper-id="${escapeAttr(p.id)}">双语</button>
                        <button type="button" class="btn sm primary" data-action="open-reader" data-paper-id="${escapeAttr(p.id)}">打开</button>
                      </div>
                    </div>
                  </article>`;
              })
              .join("")}
          </div>
          ${footerHtml}
          <div class="sr-only" aria-live="polite" id="collection-live-status"></div>`;
            })()
    }
  `;
}

function replaceUpdatedPaper(updated: Paper): void {
  const s = getState();
  const idx = s.papers.findIndex((p) => p.id === updated.id);
  if (idx >= 0) s.papers[idx] = updated;
  else s.papers.unshift(updated);
}

export async function handleImportPaperClick(): Promise<void> {
  const s = getState();
  try {
    const picked = await pickLocalPdfDialog();
    const pathToUse = picked ?? (!("__TAURI_INTERNALS__" in window) ? "local-imported-sample.pdf" : null);
    if (!pathToUse) return;
    const imported = await importLocalPaper(pathToUse);
    let enriched: Paper | null = null;
    try {
      enriched = await enrichPaperMetadataOffline(imported);
    } catch {
      // Scanned or textless PDFs still import cleanly with filename/Rust metadata
    }
    const snap = await getWorkspaceSnapshot();
    applyWorkspaceSnapshot(snap);
    updateGlobalBadges();
    s.fieldMode = "inbox";
    renderStudioField();
    if (enriched) {
      showToast(`已导入并自动提取题录：${enriched.title.slice(0, 36)}`);
    } else if (imported.authors !== "本地导入 · 待提取作者" && imported.venue !== "Local PDF") {
      showToast(`已导入并解析内嵌元数据：${imported.title.slice(0, 36)}`);
    } else {
      showToast("已导入 1 篇本地 PDF 至待整理");
    }
  } catch (err) {
    showToast(parseIpcError(err).message);
  }
}

function bindCollectionStageEvents(root: HTMLElement): void {
  root.addEventListener("change", (e) => {
    const sel = (e.target as HTMLElement | null)?.closest<HTMLSelectElement>(
      'select[data-action="card-set-status"]',
    );
    if (!sel) return;
    const pid = sel.dataset.paperId || "";
    const nextStatus = sel.value as ReadingStatus;
    if (!pid || !nextStatus) return;
    void (async () => {
      try {
        const updated = await setReadingStatus(pid, nextStatus);
        replaceUpdatedPaper(updated);
        updateGlobalBadges();
        renderFieldStageOnly();
        showToast(`已更新阅读状态：${readingStatusLabel(updated.reading)}`);
      } catch (err) {
        showToast(parseIpcError(err).message);
      }
    })();
  });

  root.addEventListener("click", (e) => {
    const target = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-action]");
    if (!target || target.tagName === "SELECT") return;
    const action = target.dataset.action;
    const pid = target.dataset.paperId || "";
    const s = getState();

    switch (action) {
      case "open-reader":
        if (pid) openPaperInReader(pid, "notes");
        break;
      case "open-reader-bilingual":
        if (pid) openPaperInReader(pid, "bilingual");
        break;
      case "goto-library":
        selectFieldMode("library");
        break;
      case "clear-search": {
        s.search = "";
        pendingScrollOverride = 0;
        const inp = document.getElementById("field-search-input") as HTMLInputElement | null;
        if (inp) inp.value = "";
        renderFieldStageOnly();
        break;
      }
      case "reset-filter": {
        s.search = "";
        s.activeCategory = "all";
        pendingScrollOverride = 0;
        const inp = document.getElementById("field-search-input") as HTMLInputElement | null;
        if (inp) inp.value = "";
        renderFieldStageOnly();
        break;
      }
      case "set-category": {
        s.activeCategory = target.dataset.catId || "all";
        pendingScrollOverride = 0;
        renderFieldStageOnly();
        break;
      }
      case "jump-category": {
        e.stopPropagation();
        const catId = target.dataset.catId || "all";
        s.activeCategory = catId;
        s.fieldMode = "library";
        s.search = "";
        pendingScrollOverride = 0;
        const inp = document.getElementById("field-search-input") as HTMLInputElement | null;
        if (inp) inp.value = "";
        renderStudioField();
        break;
      }
      case "collection-show-more": {
        const filterKey = target.dataset.filterKey || getStudioScrollKey(s);
        const prevCount = Number(target.dataset.prevCount || COLLECTION_BATCH_SIZE);
        const step = Number(target.dataset.step || COLLECTION_BATCH_SIZE);
        captureStudioScroll();
        collectionVisibleCountByKey.set(filterKey, prevCount + COLLECTION_BATCH_SIZE);
        pendingFocusPaperIndex = prevCount;
        pendingLiveAnnouncement = `已再加载 ${step} 篇文献`;
        renderFieldStageOnly();
        break;
      }
      case "toggle-in-reading":
        if (pid) {
          void (async () => {
            try {
              const updated = await toggleInReading(pid);
              replaceUpdatedPaper(updated);
              updateGlobalBadges();
              renderFieldStageOnly();
              showToast(updated.in_reading ? "已加入在读" : "已移出在读");
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      case "toggle-in-deep-read":
        if (pid) {
          void (async () => {
            try {
              const updated = await toggleInDeepRead(pid);
              replaceUpdatedPaper(updated);
              updateGlobalBadges();
              renderFieldStageOnly();
              showToast(updated.in_deep_read ? "已标记精读" : "已取消精读");
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      case "toggle-star":
        if (pid) {
          void (async () => {
            try {
              const updated = await toggleStarred(pid);
              replaceUpdatedPaper(updated);
              updateGlobalBadges();
              renderFieldStageOnly();
              showToast(updated.starred ? "已收藏" : "已取消收藏");
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      case "import-pdf":
        void handleImportPaperClick();
        break;
      case "open-lit-search":
        openLiteratureSearchModal();
        break;
      case "open-zotero-import":
        void openZoteroImportModal(Number(s.preferences.zotero_port.trim()) || 23119);
        break;
      case "load-demo-data":
        void (async () => {
          try {
            const snap = await loadDemoData();
            const demoOpId = snap.op_logs[0]?.op_id;
            applyWorkspaceSnapshot(snap);
            updateGlobalBadges();
            renderStudioField();
            showToast(
              "已载入 8 篇示例文献（支持一键撤销）",
              demoOpId
                ? () => {
                    void undoOperation(demoOpId).then(async () => {
                      applyWorkspaceSnapshot(await getWorkspaceSnapshot());
                      updateGlobalBadges();
                      renderStudioField();
                      showToast("已通过写前快照撤销示例载入");
                    });
                  }
                : null,
            );
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "agent-classify-inbox":
        selectFieldMode("home");
        triggerAgentPrompt("请结合已有分类标准，联合整理待整理文献");
        break;
      case "export-tray":
        s.exportPaperScope = "tray";
        selectFieldMode("export");
        break;
      case "agent-compare-tray":
        selectFieldMode("home");
        s.agentScope = "tray";
        updateGlobalBadges();
        triggerAgentPrompt("对比精读文献的催化剂与核心机制");
        break;
    }
  });
}

export function renderFieldStageOnly(searchResultPool?: Paper[]): void {
  const s = getState();
  const active = isFieldActive();
  const isPureSearch = s.fieldMode === "home" && s.search.trim().length > 0;
  const nextSearchUiMode: "idle" | "search" | "panel" = !active
    ? "idle"
    : isPureSearch
      ? "search"
      : "panel";
  const modeChanged = nextSearchUiMode !== lastSearchUiMode;
  const searchBar = document.querySelector<HTMLElement>(".field-search-bar");
  let prevSearchRect: DOMRect | null = null;
  if (modeChanged && searchBar) {
    if (searchFlipTimer !== null) {
      window.clearTimeout(searchFlipTimer);
      searchFlipTimer = null;
    }
    searchBar.style.transition = "none";
    searchBar.style.transform = "";
    prevSearchRect = searchBar.getBoundingClientRect();
    searchBar.style.transition = "";
  }
  lastSearchUiMode = nextSearchUiMode;

  document.body.classList.toggle("field-active", active);
  document.body.classList.toggle("field-search-centered", isPureSearch);
  document.getElementById("view-studio")?.classList.toggle("home-stage", !active);

  if (modeChanged && nextSearchUiMode === "idle") {
    if (heroReturnTimer !== null) window.clearTimeout(heroReturnTimer);
    document.body.classList.remove("hero-returning");
    void document.body.offsetWidth;
    document.body.classList.add("hero-returning");
    heroReturnTimer = window.setTimeout(() => {
      document.body.classList.remove("hero-returning");
      heroReturnTimer = null;
    }, 400);
  } else if (active) {
    if (heroReturnTimer !== null) {
      window.clearTimeout(heroReturnTimer);
      heroReturnTimer = null;
    }
    document.body.classList.remove("hero-returning");
  }

  document.getElementById("tab-library")?.classList.toggle("active", s.fieldMode === "library");
  document.getElementById("tab-inbox")?.classList.toggle("active", s.fieldMode === "inbox");
  document.getElementById("tab-desk")?.classList.toggle("active", s.fieldMode === "desk");
  document.getElementById("tab-tray")?.classList.toggle("active", s.fieldMode === "tray");

  const chipsEl = document.getElementById("field-mode-chips");
  if (chipsEl) {
    const modeNames: Record<string, string> = {
      library: `文献库 (${s.papers.length})`,
      inbox: `待整理 (${inboxPapers().length})`,
      desk: `在读 (${deskPapers().length})`,
      tray: `精读 (${trayPapers().length})`,
      settings: "设置",
      tools: "工具箱",
      stats: "工具箱 · 阅读足迹统计",
      export: "工具箱 · 导出中心",
      history: "工具箱 · 操作历史",
    };
    const tabNames: Record<string, string> = {
      appearance: "外观与排版",
      ai: "Agent 接入与分类",
      connectors: "翻译与集成",
      doctor: "工作区体检",
      about: "关于",
    };
    const chips: string[] = [];
    if (s.fieldMode !== "home") {
      const lbl =
        s.fieldMode === "settings" && s.settingsTab !== null
          ? `设置 · ${tabNames[s.settingsTab] ?? ""}`
          : modeNames[s.fieldMode] ?? "";
      chips.push(
        `<button type="button" class="mode-filter-chip" data-chip-action="close-mode"><span>${escapeHtml(lbl)}</span>${SVG_CLOSE}</button>`,
      );
    }
    if (s.search.trim()) {
      chips.push(
        `<button type="button" class="mode-filter-chip" data-chip-action="clear-search"><span>检索：${escapeHtml(s.search.trim())}</span>${SVG_CLOSE}</button>`,
      );
    }
    chipsEl.innerHTML = chips.join("");
  }

  const stage = document.getElementById("field-stage-body");
  if (!stage) return;
  const scrollEl = document.getElementById("studio-scroll");
  const prevScrollTop = scrollEl ? scrollEl.scrollTop : 0;

  if (!active) {
    lastFieldPaneKey = "";
    s.toolsOpenBranch = null;
    s.toolsOpenPolarityFor = null;
    document.body.classList.remove("suppress-right-rail");
    stage.replaceChildren();
  } else {
    if (s.fieldMode !== "tools") {
      s.toolsOpenBranch = null;
      s.toolsOpenPolarityFor = null;
      document.body.classList.remove("suppress-right-rail");
    } else {
      const anyOpen = Boolean(s.toolsOpenBranch || s.toolsOpenPolarityFor);
      document.body.classList.toggle("suppress-right-rail", anyOpen);
    }

    const paneKey = isPureSearch
      ? "home:search"
      : s.fieldMode === "settings"
        ? `settings:${s.settingsTab === null ? "overview" : "detail"}`
        : s.fieldMode;
    const prevPaneKey = lastFieldPaneKey;
    const enterDir = getSpatialEnterClass(s.fieldMode, isPureSearch);
    const paneClass =
      paneKey !== lastFieldPaneKey ? `field-animated-pane ${enterDir}` : "field-static-pane";
    lastFieldPaneKey = paneKey;

    if (
      prevPaneKey === "settings:detail" &&
      paneKey === "settings:detail" &&
      !s.search.trim() &&
      patchSettingsTabContentInPlace()
    ) {
      if (scrollEl) scrollEl.scrollTop = prevScrollTop;
      syncPreviewAscii();
    } else {
      const currentKey = getStudioScrollKey(s);
      if (paneKey === prevPaneKey && pendingScrollOverride === null) {
        savedStudioScrollByKey.set(currentKey, prevScrollTop);
      }
      const wrapper = document.createElement("div");
      wrapper.className = paneClass;
      if (s.fieldMode === "settings") {
        wrapper.innerHTML = buildSettingsFieldHtml();
        bindSettingsEvents(wrapper, () => renderFieldStageOnly());
      } else if (s.fieldMode === "tools") {
        wrapper.innerHTML = buildToolsFieldHtml();
        bindToolsEvents(wrapper, () => renderFieldStageOnly());
      } else if (s.fieldMode === "stats") {
        wrapper.innerHTML = buildStatsFieldHtml();
        bindToolsEvents(wrapper, () => renderFieldStageOnly());
      } else if (s.fieldMode === "export") {
        wrapper.innerHTML = buildExportFieldHtml();
        bindToolsEvents(wrapper, () => renderFieldStageOnly());
      } else if (s.fieldMode === "history") {
        wrapper.innerHTML = buildHistoryFieldHtml();
        bindToolsEvents(wrapper, () => renderFieldStageOnly());
      } else {
        wrapper.innerHTML = renderCollectionStageHtml(searchResultPool);
        bindCollectionStageEvents(wrapper);
      }
      stage.replaceChildren(wrapper);

      let restoreTop: number;
      if (pendingScrollOverride !== null) {
        restoreTop = pendingScrollOverride;
        pendingScrollOverride = null;
      } else if (paneKey === prevPaneKey) {
        restoreTop = prevScrollTop;
      } else {
        restoreTop = savedStudioScrollByKey.get(currentKey) ?? 0;
      }
      if (scrollEl) {
        scrollEl.scrollTop = restoreTop;
      }
      const nextSearchScroll = document.getElementById("search-results-scroll");
      if (nextSearchScroll) {
        nextSearchScroll.scrollTop =
          restoreTop === 0 ? 0 : (savedSearchScrollByKey.get(currentKey) ?? 0);
      }
      if (pendingLiveAnnouncement) {
        const liveEl = document.getElementById("collection-live-status");
        if (liveEl) liveEl.textContent = pendingLiveAnnouncement;
        pendingLiveAnnouncement = "";
      }
      if (pendingFocusPaperIndex !== null) {
        const cards = wrapper.querySelectorAll<HTMLElement>(".field-grid .paper-item");
        const focusCard = cards[pendingFocusPaperIndex];
        focusCard?.focus({ preventScroll: true });
        pendingFocusPaperIndex = null;
      }

      if (s.fieldMode === "settings" && s.settingsTab !== null) {
        syncSettingsNavThumb(false);
        requestAnimationFrame(() => syncSettingsNavThumb(false));
      }
      if (s.fieldMode === "stats") {
        syncStatsPeriodThumb(false);
        requestAnimationFrame(() => syncStatsPeriodThumb(false));
      }
      syncPreviewAscii();
    }
  }

  if (modeChanged && prevSearchRect && searchBar && prevSearchRect.width > 0) {
    const nextRect = searchBar.getBoundingClientRect();
    const dx = prevSearchRect.left - nextRect.left;
    const dy = prevSearchRect.top - nextRect.top;
    if (Math.hypot(dx, dy) > 1.5) {
      searchBar.style.transition = "none";
      searchBar.style.transform = `translate3d(${dx.toFixed(1)}px, ${dy.toFixed(1)}px, 0)`;
      void searchBar.offsetWidth;
      searchBar.style.transition =
        "transform 440ms cubic-bezier(0.22, 1, 0.36, 1), width 380ms var(--ease-spring), padding 320ms ease, border-color 180ms ease, box-shadow 320ms ease";
      searchBar.style.transform = "translate3d(0, 0, 0)";
      searchFlipTimer = window.setTimeout(() => {
        searchBar.style.transition = "";
        searchBar.style.transform = "";
        searchFlipTimer = null;
      }, 480);
    }
  }
}

export function renderStudioField(): void {
  const s = getState();
  const input = document.getElementById("field-search-input") as HTMLInputElement | null;
  if (input && input.value !== s.search) input.value = s.search;
  if (input) {
    input.placeholder =
      s.fieldMode === "settings"
        ? "搜索设置项……"
        : s.fieldMode === "tools"
          ? "搜索工具与主题……"
          : "搜索文献、DOI、作者……";
  }
  renderFieldStageOnly();
  updateGlobalBadges();
  syncAgentVisibility();
  syncAllThemeEngines();
}

export function onFieldSearchInput(val: string): void {
  const s = getState();
  s.search = val;
  pendingScrollOverride = 0;
  renderFieldStageOnly();
  syncPreviewAscii();
  const trimmed = val.trim();
  if (
    trimmed.length >= 2 &&
    ["home", "library", "inbox", "desk", "tray"].includes(s.fieldMode)
  ) {
    const seq = ++remoteSearchSeq;
    void searchPapers(trimmed)
      .then((res) => {
        if (seq === remoteSearchSeq && getState().search.trim() === trimmed) {
          renderFieldStageOnly(res);
        }
      })
      .catch(() => {});
  }
}

export function bindStaticStudioShellEvents(): void {
  const studioScroll = document.getElementById("studio-scroll");
  studioScroll?.addEventListener(
    "scroll",
    () => {
      const s = getState();
      if (s.view === "studio" && isFieldActive()) {
        savedStudioScrollByKey.set(getStudioScrollKey(s), studioScroll.scrollTop);
      }
    },
    { passive: true },
  );

  document.getElementById("hero-whisper")?.addEventListener("click", (e) => {
    const btn = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-nav-mode]");
    const mode = btn?.dataset.navMode as
      | "library"
      | "desk"
      | "tray"
      | "inbox"
      | undefined;
    if (mode) selectFieldMode(mode);
  });

  document.getElementById("field-mode-chips")?.addEventListener("click", (e) => {
    const btn = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-chip-action]");
    if (!btn) return;
    const act = btn.dataset.chipAction;
    const s = getState();
    if (act === "clear-search") {
      s.search = "";
      const inp = document.getElementById("field-search-input") as HTMLInputElement | null;
      if (inp) inp.value = "";
      renderFieldStageOnly();
    } else if (act === "close-mode") {
      if (s.fieldMode === "settings" && s.settingsTab !== null) {
        backToSettingsOverview();
      } else if (
        s.returnToReading &&
        ["export", "settings", "tools", "stats"].includes(s.fieldMode)
      ) {
        returnToReadingFromStudio();
      } else if (
        s.fieldMode === "export" ||
        s.fieldMode === "history" ||
        s.fieldMode === "stats"
      ) {
        selectFieldMode("tools");
      } else {
        selectFieldMode("home");
      }
    }
  });

  const edgeConfigs: Array<[string, "library" | "inbox" | "desk" | "tray"]> = [
    ["tab-library", "library"],
    ["tab-inbox", "inbox"],
    ["tab-desk", "desk"],
    ["tab-tray", "tray"],
  ];
  document.querySelectorAll<HTMLElement>(".edge-rail").forEach((rail) => {
    attachRailHoverIntent(rail);
  });
  for (const [elId, mode] of edgeConfigs) {
    const slot = document.getElementById(elId);
    slot?.addEventListener("click", (e) => {
      const previewItem = (e.target as HTMLElement | null)?.closest<HTMLElement>(
        "[data-open-paper]",
      );
      if (previewItem?.dataset.openPaper) {
        e.stopPropagation();
        openPaperInReader(previewItem.dataset.openPaper);
        return;
      }
      selectFieldMode(mode);
    });
    slot?.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        selectFieldMode(mode);
      }
    });
  }
}
