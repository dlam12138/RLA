import { escapeAttr, escapeHtml } from "./html";

export function clampPage(page: number, totalItems: number, pageSize: number): number {
  const safeSize = Math.max(1, Math.floor(pageSize));
  const totalPages = Math.max(1, Math.ceil(Math.max(0, totalItems) / safeSize));
  if (!Number.isFinite(page)) return 1;
  return Math.max(1, Math.min(totalPages, Math.floor(page)));
}

export function buildStablePageSlots(
  currentPage: number,
  totalPages: number,
): Array<number | "ellipsis"> {
  const total = Math.max(1, Math.floor(totalPages));
  if (total <= 7) {
    return Array.from({ length: total }, (_, i) => i + 1);
  }
  const page = Math.max(1, Math.min(total, Math.floor(currentPage)));
  if (page <= 4) {
    return [1, 2, 3, 4, 5, "ellipsis", total];
  }
  if (page >= total - 3) {
    return [1, "ellipsis", total - 4, total - 3, total - 2, total - 1, total];
  }
  return [1, "ellipsis", page - 1, page, page + 1, "ellipsis", total];
}

export interface PagerOptions {
  currentPage: number;
  totalItems: number;
  pageSize: number;
  pageAttr: string;
  navLabel: string;
  unitLabel: string;
  compact?: boolean;
}

export function renderPagerHtml(opts: PagerOptions): string {
  const safeSize = Math.max(1, Math.floor(opts.pageSize));
  const total = Math.max(0, Math.floor(opts.totalItems));
  const totalPages = Math.max(1, Math.ceil(total / safeSize));
  const page = clampPage(opts.currentPage, total, safeSize);
  const start = total === 0 ? 0 : (page - 1) * safeSize + 1;
  const end = Math.min(total, page * safeSize);
  const slots = buildStablePageSlots(page, totalPages);
  const unit = escapeHtml(opts.unitLabel);

  const slotsHtml = slots
    .map((slot) => {
      if (slot === "ellipsis") {
        return `<span class="list-pager-ellipsis" aria-hidden="true">…</span>`;
      }
      const isCurrent = slot === page;
      return `<button type="button" class="list-pager-num${isCurrent ? " active" : ""}" ${isCurrent ? 'aria-current="page"' : ""} ${opts.pageAttr}="${slot}">${slot}</button>`;
    })
    .join("");

  return `
    <nav class="list-pager${opts.compact ? " compact" : ""}" aria-label="${escapeAttr(opts.navLabel)}">
      <span class="list-pager-range">第 ${start}–${end} ${unit} / 共 ${total} ${unit}</span>
      <div class="list-pager-controls">
        <button type="button" class="list-pager-nav" aria-label="上一页" ${page <= 1 ? "disabled" : ""} ${opts.pageAttr}="${Math.max(1, page - 1)}">‹</button>
        ${slotsHtml}
        <button type="button" class="list-pager-nav" aria-label="下一页" ${page >= totalPages ? "disabled" : ""} ${opts.pageAttr}="${Math.min(totalPages, page + 1)}">›</button>
      </div>
    </nav>
  `;
}
