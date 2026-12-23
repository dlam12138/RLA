import {
  importExternalPaper,
  parseIpcError,
  searchExternalLiterature,
  type ExternalPaperDto,
} from "../ipc";
import { getState, showToast, SVG_CLOSE } from "../state/store";
import { escapeAttr, escapeHtml } from "../utils/html";
import { updateGlobalBadges } from "./navigation";
import { renderFieldStageOnly } from "./studio";

function normalizeDoiKey(raw: string): string {
  return raw
    .trim()
    .toLowerCase()
    .replace(/^https?:\/\/(?:dx\.)?doi\.org\//, "")
    .replace(/^doi:/, "")
    .trim();
}

export function closeLiteratureSearchModal(): void {
  const s = getState();
  s.litSearchModalOpen = false;
  const el = document.getElementById("lit-search-modal");
  if (el) {
    el.classList.remove("open");
    el.setAttribute("aria-hidden", "true");
  }
}

export function openLiteratureSearchModal(initialQuery?: string): void {
  const s = getState();
  s.litSearchModalOpen = true;
  if (typeof initialQuery === "string" && initialQuery.trim()) {
    s.litSearchQuery = initialQuery.trim();
  }
  s.litSearchError = "";
  renderLiteratureSearchModal();
  window.setTimeout(() => {
    const inp = document.getElementById("lit-search-input") as HTMLInputElement | null;
    inp?.focus({ preventScroll: true });
    inp?.select();
  }, 40);
}

async function runSearch(): Promise<void> {
  const s = getState();
  const q = s.litSearchQuery.trim();
  if (!q) {
    s.litSearchError = "请输入关键词、DOI 或 arXiv ID";
    renderLiteratureSearchModal();
    return;
  }
  s.litSearchLoading = true;
  s.litSearchError = "";
  renderLiteratureSearchModal();
  try {
    const res = await searchExternalLiterature(q, s.litSearchSource, 12);
    s.litSearchResults = res.papers;
    if (res.warnings.length > 0) {
      s.litSearchError = res.warnings.join("；");
    }
  } catch (err) {
    s.litSearchError = parseIpcError(err).message;
  } finally {
    s.litSearchLoading = false;
    renderLiteratureSearchModal();
  }
}

export function renderLiteratureSearchModal(): void {
  const el = document.getElementById("lit-search-modal");
  if (!el) return;
  const s = getState();
  if (!s.litSearchModalOpen) {
    el.classList.remove("open");
    el.setAttribute("aria-hidden", "true");
    return;
  }

  const existingDois = new Set(
    s.papers.map((p) => normalizeDoiKey(p.doi)).filter((d) => d.length > 0),
  );

  const listHtml = s.litSearchLoading
    ? `<div style="text-align:center; padding:32px 16px; color:var(--ink-muted); font-size:calc(12.5px * var(--ui-scale, 1));">正在向 OpenAlex / arXiv 检索公开题录…</div>`
    : s.litSearchResults.length === 0
      ? `<div style="text-align:center; padding:28px 16px; color:var(--ink-faint); font-size:calc(12.5px * var(--ui-scale, 1));">输入关键词、DOI（如 10.1038/...）或 arXiv ID（如 2501.12345）后按回车检索</div>`
      : `<div class="lit-search-results">${s.litSearchResults
          .map((item, idx) => {
            const dk = normalizeDoiKey(item.doi);
            const alreadyInLib = Boolean(dk && existingDois.has(dk));
            const importing = Boolean(s.litSearchImportingIds[item.external_id]);
            const absShort =
              item.abstract_text.length > 260
                ? `${item.abstract_text.slice(0, 260)}…`
                : item.abstract_text;
            return `
              <div class="lit-search-row">
                <div class="lit-search-row-main">
                  <div class="lit-search-title">${escapeHtml(item.title)}</div>
                  <div class="lit-search-meta">
                    <span class="pill">${item.source === "arxiv" ? "arXiv" : "OpenAlex"}</span>
                    ${item.year ? `<span>${item.year}</span>` : ""}
                    ${item.venue ? `<span>${escapeHtml(item.venue)}</span>` : ""}
                    ${item.cited_by_count != null ? `<span class="pill sage">被引 ${item.cited_by_count}</span>` : ""}
                    ${item.pdf_url ? `<span class="pill sage">OA PDF</span>` : ""}
                  </div>
                  ${item.authors ? `<div class="lit-search-authors">${escapeHtml(item.authors)}</div>` : ""}
                  ${item.doi ? `<div class="lit-search-doi">DOI: ${escapeHtml(item.doi)}</div>` : ""}
                  ${
                    absShort
                      ? `<details class="lit-search-abs"><summary>摘要预览</summary><div>${escapeHtml(absShort)}</div></details>`
                      : ""
                  }
                </div>
                <div class="lit-search-row-act">
                  ${
                    alreadyInLib
                      ? `<span class="pill sage">已在库中</span>`
                      : `<button type="button" class="btn sm primary" ${importing ? "disabled" : ""} data-lit-action="import" data-idx="${idx}">${importing ? "导入中…" : "导入待整理"}</button>`
                  }
                </div>
              </div>`;
          })
          .join("")}</div>`;

  el.innerHTML = `
    <div class="onboarding-card zotero-modal-card lit-search-card">
      <div class="onboarding-head">
        <span style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">外部科研文献检索导入（OpenAlex / arXiv）</span>
        <button type="button" class="icon-btn" data-lit-action="close" aria-label="关闭">${SVG_CLOSE}</button>
      </div>
      <div class="onboarding-body" style="display:flex; flex-direction:column; gap:10px;">
        <div class="lit-search-bar">
          <div style="display:flex; gap:4px; flex-shrink:0;">
            ${(
              [
                ["all", "全部"],
                ["openalex", "OpenAlex"],
                ["arxiv", "arXiv"],
              ] as const
            )
              .map(
                ([k, lbl]) =>
                  `<button type="button" class="btn sm ${s.litSearchSource === k ? "primary" : "ghost"}" data-lit-action="source" data-source="${k}">${lbl}</button>`,
              )
              .join("")}
          </div>
          <input type="text" class="field-input" id="lit-search-input" placeholder="输入关键词、DOI 或 arXiv ID…" value="${escapeAttr(s.litSearchQuery)}" style="flex:1; min-width:160px;" />
          <button type="button" class="btn sm primary" id="lit-search-submit-btn" data-lit-action="search" ${s.litSearchLoading ? "disabled" : ""}>${s.litSearchLoading ? "检索中…" : "检索"}</button>
        </div>
        <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;">
          <label style="display:inline-flex; align-items:center; gap:6px; font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted); cursor:pointer;">
            <input type="checkbox" id="lit-search-oa-pdf" ${s.litSearchDownloadPdf ? "checked" : ""} />
            <span>若有开放获取 PDF（OA）自动下载至工作区</span>
          </label>
          <span style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-faint);">仅外发检索词/DOI，不上传本地笔记</span>
        </div>
        ${s.litSearchError ? `<div class="callout-soft" style="font-size:calc(12px * var(--ui-scale, 1));">${escapeHtml(s.litSearchError)}</div>` : ""}
        <div class="lit-search-scroll">${listHtml}</div>
      </div>
    </div>
  `;

  el.classList.add("open");
  el.setAttribute("aria-hidden", "false");
}

export function bindStaticLiteratureSearchModalEvents(): void {
  const modal = document.getElementById("lit-search-modal");
  if (!modal) return;

  modal.addEventListener("click", (e) => {
    if (e.target === modal) {
      closeLiteratureSearchModal();
      return;
    }
    const btn = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-lit-action]");
    if (!btn) return;
    const act = btn.dataset.litAction;
    const s = getState();
    if (act === "close") {
      closeLiteratureSearchModal();
    } else if (act === "source") {
      const next = btn.dataset.source;
      if (next === "all" || next === "openalex" || next === "arxiv") {
        s.litSearchSource = next;
        renderLiteratureSearchModal();
      }
    } else if (act === "search") {
      void runSearch();
    } else if (act === "import") {
      const idx = Number(btn.dataset.idx ?? "-1");
      const item: ExternalPaperDto | undefined = s.litSearchResults[idx];
      if (!item || s.litSearchImportingIds[item.external_id]) return;
      s.litSearchImportingIds[item.external_id] = true;
      renderLiteratureSearchModal();
      void (async () => {
        try {
          const imported = await importExternalPaper(item, s.litSearchDownloadPdf);
          if (!s.papers.some((p) => p.id === imported.id)) {
            s.papers.unshift(imported);
          }
          updateGlobalBadges();
          if (s.view === "studio") renderFieldStageOnly();
          showToast(
            imported.pdf_path
              ? `已导入并附带 OA PDF：${imported.title.slice(0, 28)}`
              : `已导入待整理：${imported.title.slice(0, 28)}`,
          );
        } catch (err) {
          showToast(parseIpcError(err).message);
        } finally {
          delete s.litSearchImportingIds[item.external_id];
          renderLiteratureSearchModal();
        }
      })();
    }
  });

  modal.addEventListener("input", (e) => {
    const target = e.target as HTMLInputElement | null;
    if (target?.id === "lit-search-input") {
      getState().litSearchQuery = target.value;
    }
  });

  modal.addEventListener("change", (e) => {
    const target = e.target as HTMLInputElement | null;
    if (target?.id === "lit-search-oa-pdf") {
      getState().litSearchDownloadPdf = target.checked;
    }
  });

  modal.addEventListener("keydown", (e) => {
    const target = e.target as HTMLInputElement | null;
    if (target?.id === "lit-search-input" && e.key === "Enter") {
      e.preventDefault();
      getState().litSearchQuery = target.value;
      void runSearch();
    }
  });
}
