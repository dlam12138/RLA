import type { ReadingStatus } from "../ipc";
import { escapeAttr, escapeHtml } from "./html";

const CJK_CHAR_RE = /[\u4e00-\u9fff\u3400-\u4dbf]/;
const ET_AL_RE = /^(?:et\s+al\.?|等|and\s+others)$/i;
const AVATAR_TONE_COUNT = 6;

/** Splits an author line on common academic delimiters while ignoring trailing "et al." tokens. */
export function parseAuthorNames(authors: string): string[] {
  const raw = String(authors || "").trim();
  if (!raw || raw === "-" || raw === "未知作者") return [];
  const parts = raw
    .split(/[;；、]|,\s+|\s+and\s+/i)
    .map((part) => part.replace(/\s+(?:et\s+al\.?|等)$/i, "").trim())
    .filter((part) => part.length > 0 && !ET_AL_RE.test(part));
  return parts;
}

/** Derives a compact 1–2 character monogram from a CJK or Latin author name. */
export function getAuthorInitials(name: string): string {
  const trimmed = name.trim();
  if (!trimmed) return "?";
  for (const ch of trimmed) {
    if (CJK_CHAR_RE.test(ch)) {
      return ch;
    }
  }
  const tokens = trimmed
    .replace(/[.,]/g, " ")
    .split(/\s+/)
    .filter((t) => t.length > 0);
  if (tokens.length === 0) return "?";
  if (tokens.length === 1) {
    return tokens[0].slice(0, 1).toUpperCase();
  }
  const first = tokens[0][0] ?? "";
  const last = tokens[tokens.length - 1][0] ?? "";
  return `${first}${last}`.toUpperCase();
}

function hashToneIndex(text: string): number {
  let acc = 0;
  for (let i = 0; i < text.length; i += 1) {
    acc = (acc * 31 + text.charCodeAt(i)) >>> 0;
  }
  return acc % AVATAR_TONE_COUNT;
}

/** Renders overlapping author initials avatars plus an optional concise name summary. */
export function renderAuthorAvatarGroupHtml(
  authors: string,
  opts?: { maxVisible?: number; showText?: boolean; compact?: boolean },
): string {
  const maxVisible = Math.max(1, opts?.maxVisible ?? 3);
  const showText = opts?.showText ?? true;
  const compact = opts?.compact ?? false;
  const names = parseAuthorNames(authors);
  if (names.length === 0) {
    return `<span class="author-avatars-empty">未知作者</span>`;
  }

  const visible = names.slice(0, maxVisible);
  const overflow = names.length - visible.length;
  const circlesHtml = visible
    .map((name) => {
      const tone = hashToneIndex(name);
      const initials = getAuthorInitials(name);
      return `<span class="author-avatar avatar-tone-${tone}" title="${escapeAttr(name)}">${escapeHtml(initials)}</span>`;
    })
    .join("");
  const moreHtml =
    overflow > 0
      ? `<span class="author-avatar author-avatar-more" title="另有 ${overflow} 位作者">+${overflow}</span>`
      : "";
  const summaryText =
    names.length <= 2 ? names.join(", ") : `${names.slice(0, 2).join(", ")} 等`;
  const textHtml = showText
    ? `<span class="author-avatars-text">${escapeHtml(summaryText)}</span>`
    : "";

  return `<span class="author-avatars${compact ? " compact" : ""}" title="${escapeAttr(authors)}"><span class="author-avatar-stack">${circlesHtml}${moreHtml}</span>${textHtml}</span>`;
}

/** Renders a hairline proportional progress bar with tabular count/percentage readout. */
export function renderProgressBarHtml(opts: {
  label: string;
  value: number;
  max: number;
  displayText?: string;
  tone?: "accent" | "sage" | "muted";
  compact?: boolean;
}): string {
  const pct =
    opts.max > 0
      ? Math.round(Math.min(100, Math.max(0, (opts.value / opts.max) * 100)))
      : 0;
  const tone = opts.tone ?? "accent";
  const rightText = opts.displayText ?? `${pct}%`;
  return `
    <div class="ui-progress${opts.compact ? " compact" : ""}">
      <div class="ui-progress-head">
        <span class="ui-progress-label">${escapeHtml(opts.label)}</span>
        <span class="ui-progress-value">${escapeHtml(rightText)}</span>
      </div>
      <div class="ui-progress-track" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100" aria-label="${escapeAttr(opts.label)}">
        <div class="ui-progress-fill tone-${tone}" style="width:${pct}%;"></div>
      </div>
    </div>`;
}

/** Renders a proportional multi-segment stacked distribution bar with dot legend. */
export function renderStackedBarHtml(opts: {
  label: string;
  segments: Array<{ label: string; value: number; tone: "accent" | "sage" | "muted" }>;
}): string {
  const total = opts.segments.reduce((sum, seg) => sum + Math.max(0, seg.value), 0);
  const segsHtml =
    total > 0
      ? opts.segments
          .filter((seg) => seg.value > 0)
          .map((seg) => {
            const pct = ((seg.value / total) * 100).toFixed(2);
            return `<span class="ui-stacked-seg tone-${seg.tone}" style="width:${pct}%;" title="${escapeAttr(`${seg.label}: ${seg.value}`)}"></span>`;
          })
          .join("")
      : `<span class="ui-stacked-seg tone-muted" style="width:100%; opacity:0.35;"></span>`;

  const legendHtml = opts.segments
    .map(
      (seg) => `
      <span class="ui-stacked-leg-item">
        <span class="ui-stacked-dot tone-${seg.tone}"></span>
        <span>${escapeHtml(seg.label)}</span>
        <strong>${seg.value}</strong>
      </span>`,
    )
    .join("");

  return `
    <div class="ui-stacked-wrap">
      <div class="ui-progress-head">
        <span class="ui-progress-label">${escapeHtml(opts.label)}</span>
        <span class="ui-progress-value">共 ${total} 篇</span>
      </div>
      <div class="ui-stacked-bar">${segsHtml}</div>
      <div class="ui-stacked-legend">${legendHtml}</div>
    </div>`;
}

/** Renders a mutable inline reading-status selector matching Unread / Read / DeepRead states. */
export function renderStatusSelectHtml(opts: {
  id?: string;
  paperId: string;
  status: ReadingStatus;
  action: string;
  compact?: boolean;
}): string {
  const statusClass = opts.status.toLowerCase();
  const options: Array<[ReadingStatus, string]> = [
    ["Unread", "未读"],
    ["Read", "已读"],
    ["DeepRead", "精读"],
  ];
  return `<select class="status-select status-${statusClass}${opts.compact ? " compact" : ""}"${opts.id ? ` id="${escapeAttr(opts.id)}"` : ""} data-action="${escapeAttr(opts.action)}" data-paper-id="${escapeAttr(opts.paperId)}" aria-label="阅读状态">
    ${options
      .map(
        ([val, lbl]) =>
          `<option value="${val}"${opts.status === val ? " selected" : ""}>${lbl}</option>`,
      )
      .join("")}
  </select>`;
}
