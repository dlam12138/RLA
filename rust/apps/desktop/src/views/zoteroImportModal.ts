import {
  getWorkspaceSnapshot,
  importZoteroSelection,
  parseIpcError,
  previewZoteroLibrary,
  undoOperation,
} from "../ipc";
import { applyWorkspaceSnapshot, getState, showToast, SVG_CLOSE } from "../state/store";
import { clampPage, renderPagerHtml } from "../utils/pagination";
import { escapeAttr, escapeHtml } from "../utils/html";
import {
  persistPreferencesSafe,
  renderAll,
  updateGlobalBadges,
} from "./navigation";
import { renderFieldStageOnly } from "./studio";

const ZOTERO_PAGE_SIZE = 25;
let zoteroItemsPage = 1;

export function closeZoteroImportModal(): void {
  const s = getState();
  s.zoteroModalOpen = false;
  const el = document.getElementById("zotero-import-modal");
  if (el) {
    el.classList.remove("open");
    el.setAttribute("aria-hidden", "true");
  }
}

export async function openZoteroImportModal(explicitPort?: number): Promise<void> {
  const s = getState();
  const port =
    explicitPort ??
    (Number(s.preferences.zotero_port.trim()) > 0
      ? Number(s.preferences.zotero_port.trim())
      : 23119);
  s.zoteroModalOpen = true;
  s.zoteroPreview = null;
  zoteroItemsPage = 1;
  renderZoteroImportModal();

  try {
    const preview = await previewZoteroLibrary(port);
    s.zoteroPreview = preview;
    s.zoteroShowFiltered = false;
    s.zoteroSelectedCollections = preview.collections.map((c) => c.key);
    s.zoteroSelectedItems = preview.items
      .filter((it) => !it.non_paper_reason)
      .map((it) => it.key);
    renderZoteroImportModal();
  } catch (err) {
    s.zoteroModalOpen = false;
    renderZoteroImportModal();
    showToast(parseIpcError(err).message);
  }
}

export function renderZoteroImportModal(): void {
  const el = document.getElementById("zotero-import-modal");
  if (!el) return;
  const s = getState();
  if (!s.zoteroModalOpen) {
    el.classList.remove("open");
    el.setAttribute("aria-hidden", "true");
    return;
  }

  const pv = s.zoteroPreview;
  if (!pv) {
    el.innerHTML = `
      <div class="onboarding-card zotero-modal-card">
        <div class="onboarding-head">
          <span style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">Zotero 10 只读预览与选择导入</span>
          <button type="button" class="icon-btn" data-zot-action="close">${SVG_CLOSE}</button>
        </div>
        <div class="onboarding-body" style="text-align:center; padding:36px 20px; color:var(--ink-muted);">
          正在通过 127.0.0.1 回环只读拉取 Zotero 集合树与书目……
        </div>
      </div>
    `;
    el.classList.add("open");
    el.setAttribute("aria-hidden", "false");
    return;
  }

  const prevColsScroll = el.querySelector<HTMLElement>(".zotero-pane-collections")?.scrollTop ?? 0;

  const colSet = new Set(s.zoteroSelectedCollections);
  const itemSet = new Set(s.zoteroSelectedItems);
  const filteredCount =
    pv.filtered_out_count ?? pv.items.filter((it) => Boolean(it.non_paper_reason)).length;
  const cleanTotal = pv.items.length - filteredCount;
  const visibleItems = pv.items.filter(
    (it) =>
      (s.zoteroShowFiltered || !it.non_paper_reason) &&
      (colSet.size === 0 ||
        it.collection_keys.length === 0 ||
        it.collection_keys.some((k) => colSet.has(k))),
  );
  zoteroItemsPage = clampPage(zoteroItemsPage, visibleItems.length, ZOTERO_PAGE_SIZE);
  const isPaginated = visibleItems.length > ZOTERO_PAGE_SIZE;
  const pageItems = isPaginated
    ? visibleItems.slice(
        (zoteroItemsPage - 1) * ZOTERO_PAGE_SIZE,
        zoteroItemsPage * ZOTERO_PAGE_SIZE,
      )
    : visibleItems;
  const colNameMap = new Map(pv.collections.map((c) => [c.key, c.name]));

  el.innerHTML = `
    <div class="onboarding-card zotero-modal-card">
      <div class="onboarding-head">
        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
          <span class="pill sage">127.0.0.1:${pv.port} · v3</span>
          <span style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">预览并勾选要导入的 Zotero 文献</span>
        </div>
        <button type="button" class="icon-btn" id="zotero-modal-close-btn" data-zot-action="close">${SVG_CLOSE}</button>
      </div>
      <div class="onboarding-body">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
          <span style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted);">
            只读拉取集合与书目元数据；若勾选「复制 PDF 副本」，将原件按 SHA-256 复制到 RLA 工作区，绝不修改 Zotero 原库。
          </span>
          <div style="display:flex; gap:6px; align-items:center; flex-wrap:wrap;">
            ${
              filteredCount > 0
                ? `<span class="pill">已默认过滤 ${filteredCount} 条非论文/占位记录</span>
                   <button type="button" class="btn sm ghost" data-zot-action="toggle-show-filtered">${s.zoteroShowFiltered ? "隐藏已过滤项" : "显示已过滤项"}</button>`
                : ""
            }
          </div>
        </div>

        <div class="zotero-split-grid">
          <div class="zotero-pane zotero-pane-collections">
            <div style="font-size:calc(12px * var(--ui-scale, 1)); font-weight:600; margin-bottom:2px;">专题集合 (${pv.collections.length})</div>
            ${
              pv.collections.length === 0
                ? `<div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-faint);">未发现集合，将按条目导入待整理</div>`
                : pv.collections
                    .map(
                      (c) => `
                  <label class="zotero-check-row" style="${c.parent_key ? "padding-left:18px;" : ""}">
                    <input type="checkbox" data-zot-col="${escapeAttr(c.key)}" ${colSet.has(c.key) ? "checked" : ""} />
                    <span style="flex:1; min-width:0;">${escapeHtml(c.name)}</span>
                    <span class="pill">${c.item_count}</span>
                  </label>`,
                    )
                    .join("")
            }
          </div>

          <div class="zotero-pane zotero-pane-items">
            <div class="zotero-pane-head">
              <div style="font-size:calc(12px * var(--ui-scale, 1)); font-weight:600;">文献条目（可见 ${visibleItems.length} / 有效 ${cleanTotal}${filteredCount > 0 ? ` · 已过滤 ${filteredCount}` : ""} · 已选 ${itemSet.size}）</div>
              <div style="display:flex; gap:5px; align-items:center; flex-wrap:wrap;">
                ${
                  isPaginated
                    ? `<button type="button" class="btn sm ghost" data-zot-action="select-page">全选本页 (${pageItems.length})</button>`
                    : ""
                }
                <button type="button" class="btn sm ghost" data-zot-action="select-all">全选全部 (${visibleItems.length})</button>
                <button type="button" class="btn sm ghost" data-zot-action="select-none">清空</button>
              </div>
            </div>
            <div class="zotero-pane-body">
              ${
                pageItems.length === 0
                  ? `<div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-faint); padding:12px 4px;">当前勾选集合内暂无文献条目</div>`
                  : pageItems
                      .map(
                        (it) => `
                    <label class="zotero-check-row">
                      <input type="checkbox" data-zot-item="${escapeAttr(it.key)}" ${itemSet.has(it.key) ? "checked" : ""} />
                      <div style="flex:1; min-width:0;">
                        <div style="font-weight:600;">${escapeHtml(it.title)}</div>
                        <div style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px;">
                          ${escapeHtml(it.authors || "未知作者")} · ${escapeHtml(it.venue || "期刊未知")} (${it.year})
                          ${it.collection_keys.map((k) => ` · ${escapeHtml(colNameMap.get(k) ?? k)}`).join("")}
                        </div>
                      </div>
                      <div style="display:flex; gap:4px; flex-shrink:0; flex-wrap:wrap; justify-content:flex-end;">
                        ${
                          it.non_paper_reason
                            ? `<span class="pill" title="${escapeAttr(it.non_paper_reason)}">${escapeHtml(it.non_paper_reason)}</span>`
                            : ""
                        }
                        ${
                          it.pdf_attachments.length > 0
                            ? `<span class="pill sage">${it.pdf_attachments.length} PDF</span>`
                            : `<span class="pill">无 PDF</span>`
                        }
                      </div>
                    </label>`,
                      )
                      .join("")
              }
            </div>
            ${
              isPaginated
                ? renderPagerHtml({
                    currentPage: zoteroItemsPage,
                    totalItems: visibleItems.length,
                    pageSize: ZOTERO_PAGE_SIZE,
                    pageAttr: "data-zot-page",
                    navLabel: "Zotero 文献条目分页",
                    unitLabel: "篇",
                    compact: true,
                  })
                : ""
            }
          </div>
        </div>

        <div class="setting-row" style="margin-top:10px; border-top:1px solid var(--border); padding-top:10px;">
          <div>
            <div class="setting-label">同时复制选定条目的 PDF 副本到 RLA 工作区</div>
            <div class="setting-desc">保留 Zotero 原文件夹不动；重导同 DOI 条目时严格保留你已写的手写笔记</div>
          </div>
          <button type="button" class="switch ${s.zoteroCopyPdfs ? "on" : ""}" role="switch" aria-checked="${s.zoteroCopyPdfs}" aria-label="同时复制选定条目的 PDF 副本到 RLA 工作区" id="zotero-copy-pdf-switch" data-zot-action="toggle-copy-pdfs"></button>
        </div>
      </div>
      <div class="onboarding-foot">
        <button type="button" class="btn sm" data-zot-action="close">取消</button>
        <button type="button" class="btn sm primary" id="zotero-confirm-import-btn" ${s.zoteroImporting || itemSet.size === 0 ? "disabled" : ""} data-zot-action="confirm-import">
          ${s.zoteroImporting ? "正在导入……" : `确认导入已选 ${itemSet.size} 篇（可撤销）`}
        </button>
      </div>
    </div>
  `;

  el.classList.add("open");
  el.setAttribute("aria-hidden", "false");
  const nextColsPane = el.querySelector<HTMLElement>(".zotero-pane-collections");
  if (nextColsPane && prevColsScroll > 0) nextColsPane.scrollTop = prevColsScroll;
}

export function bindStaticZoteroModalEvents(): void {
  const el = document.getElementById("zotero-import-modal");
  if (!el) return;

  el.addEventListener("click", (e) => {
    if (e.target === el) {
      closeZoteroImportModal();
      return;
    }
    const pageBtn = (e.target as HTMLElement | null)?.closest<HTMLButtonElement>("[data-zot-page]");
    if (pageBtn && !pageBtn.disabled) {
      const nextPage = Number(pageBtn.dataset.zotPage || 1);
      if (Number.isFinite(nextPage) && nextPage >= 1 && nextPage !== zoteroItemsPage) {
        zoteroItemsPage = nextPage;
        renderZoteroImportModal();
        const body = el.querySelector<HTMLElement>(".zotero-pane-body");
        if (body) body.scrollTop = 0;
      }
      return;
    }
    const btn = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-zot-action]");
    if (!btn) return;
    const act = btn.dataset.zotAction;
    const s = getState();
    const pv = s.zoteroPreview;

    if (act === "close") {
      closeZoteroImportModal();
    } else if (act === "toggle-copy-pdfs") {
      s.zoteroCopyPdfs = !s.zoteroCopyPdfs;
      renderZoteroImportModal();
    } else if (act === "toggle-show-filtered" && pv) {
      s.zoteroShowFiltered = !s.zoteroShowFiltered;
      zoteroItemsPage = 1;
      if (!s.zoteroShowFiltered) {
        const filteredKeys = new Set(
          pv.items.filter((it) => Boolean(it.non_paper_reason)).map((it) => it.key),
        );
        s.zoteroSelectedItems = s.zoteroSelectedItems.filter((k) => !filteredKeys.has(k));
      }
      renderZoteroImportModal();
    } else if (act === "select-page" && pv) {
      const colSet = new Set(s.zoteroSelectedCollections);
      const visibleItems = pv.items.filter(
        (it) =>
          (s.zoteroShowFiltered || !it.non_paper_reason) &&
          (colSet.size === 0 ||
            it.collection_keys.length === 0 ||
            it.collection_keys.some((k) => colSet.has(k))),
      );
      const page = clampPage(zoteroItemsPage, visibleItems.length, ZOTERO_PAGE_SIZE);
      const pageItems = visibleItems.slice((page - 1) * ZOTERO_PAGE_SIZE, page * ZOTERO_PAGE_SIZE);
      const selected = new Set(s.zoteroSelectedItems);
      for (const it of pageItems) selected.add(it.key);
      s.zoteroSelectedItems = Array.from(selected);
      renderZoteroImportModal();
    } else if (act === "select-all" && pv) {
      const colSet = new Set(s.zoteroSelectedCollections);
      s.zoteroSelectedItems = pv.items
        .filter(
          (it) =>
            (s.zoteroShowFiltered || !it.non_paper_reason) &&
            (colSet.size === 0 ||
              it.collection_keys.length === 0 ||
              it.collection_keys.some((k) => colSet.has(k))),
        )
        .map((it) => it.key);
      renderZoteroImportModal();
    } else if (act === "select-none") {
      s.zoteroSelectedItems = [];
      renderZoteroImportModal();
    } else if (act === "confirm-import" && pv && !s.zoteroImporting) {
      s.zoteroImporting = true;
      renderZoteroImportModal();
      void (async () => {
        try {
          const res = await importZoteroSelection({
            port: pv.port,
            server_id: pv.server_id,
            selected_collection_keys: s.zoteroSelectedCollections,
            selected_item_keys: s.zoteroSelectedItems,
            copy_pdf_attachments: s.zoteroCopyPdfs,
          });
          applyWorkspaceSnapshot(res.snapshot);
          s.zoteroImporting = false;
          s.zoteroModalOpen = false;
          s.preferences.zotero_enabled = true;
          void persistPreferencesSafe();
          updateGlobalBadges();
          renderZoteroImportModal();
          if (s.onboardingOpen) renderAll();
          else if (s.view === "studio") renderFieldStageOnly();
          showToast(
            `已导入 ${res.imported_papers} 篇文献 / ${res.imported_categories} 个专题 / ${res.copied_pdfs} 份 PDF`,
            () => {
              void undoOperation(res.op_id).then(async () => {
                const snap = await getWorkspaceSnapshot();
                applyWorkspaceSnapshot(snap);
                updateGlobalBadges();
                if (getState().onboardingOpen) renderAll();
                else if (getState().view === "studio") renderFieldStageOnly();
                showToast("已通过写前快照撤销本次 Zotero 导入");
              });
            },
          );
        } catch (err) {
          s.zoteroImporting = false;
          renderZoteroImportModal();
          showToast(parseIpcError(err).message);
        }
      })();
    }
  });

  el.addEventListener("change", (e) => {
    const inp = e.target as HTMLInputElement | null;
    if (!inp) return;
    const s = getState();
    const pv = s.zoteroPreview;
    if (!pv) return;

    if (inp.dataset.zotCol) {
      const colKey = inp.dataset.zotCol;
      zoteroItemsPage = 1;
      if (inp.checked) {
        if (!s.zoteroSelectedCollections.includes(colKey)) {
          s.zoteroSelectedCollections.push(colKey);
        }
        // Automatically select valid items in newly checked collection
        for (const it of pv.items) {
          if (
            (s.zoteroShowFiltered || !it.non_paper_reason) &&
            it.collection_keys.includes(colKey) &&
            !s.zoteroSelectedItems.includes(it.key)
          ) {
            s.zoteroSelectedItems.push(it.key);
          }
        }
      } else {
        s.zoteroSelectedCollections = s.zoteroSelectedCollections.filter((k) => k !== colKey);
        const keepCols = new Set(s.zoteroSelectedCollections);
        s.zoteroSelectedItems = s.zoteroSelectedItems.filter((ik) => {
          const it = pv.items.find((x) => x.key === ik);
          return it
            ? it.collection_keys.length === 0 || it.collection_keys.some((ck) => keepCols.has(ck))
            : false;
        });
      }
      renderZoteroImportModal();
    } else if (inp.dataset.zotItem) {
      const itemKey = inp.dataset.zotItem;
      if (inp.checked) {
        if (!s.zoteroSelectedItems.includes(itemKey)) {
          s.zoteroSelectedItems.push(itemKey);
        }
      } else {
        s.zoteroSelectedItems = s.zoteroSelectedItems.filter((k) => k !== itemKey);
      }
      renderZoteroImportModal();
    }
  });
}
