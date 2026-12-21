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

export type EmptyStateSize = "page" | "card" | "row";
export type EmptyStateKind = "first-use" | "no-results" | "all-done" | "empty-shelf";

export interface EmptyStateAction {
  id?: string;
  label: string;
  action: string;
  variant?: "primary" | "default" | "ghost";
}

function renderEmptyStateSvg(kind: EmptyStateKind): string {
  if (kind === "no-results") {
    return `<svg class="ui-empty-svg" viewBox="0 0 64 48" fill="none" aria-hidden="true">
      <circle cx="27" cy="22" r="12" fill="var(--bg-subtle)" stroke="var(--border-strong)" stroke-width="1.6"/>
      <circle cx="27" cy="22" r="6" stroke="var(--accent)" stroke-width="1.5" stroke-dasharray="3 2.5"/>
      <path d="m36 31 9 9" stroke="var(--accent)" stroke-width="2" stroke-linecap="round"/>
      <path d="M46 14h10M49 20h7" stroke="var(--border-strong)" stroke-width="1.5" stroke-linecap="round"/>
    </svg>`;
  }
  if (kind === "all-done") {
    return `<svg class="ui-empty-svg" viewBox="0 0 64 48" fill="none" aria-hidden="true">
      <rect x="14" y="10" width="36" height="28" rx="6" fill="var(--sage-soft)" stroke="var(--sage)" stroke-width="1.5"/>
      <path d="m24 24 6 6 12-13" stroke="var(--sage)" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M8 22h4M52 22h4" stroke="var(--border-strong)" stroke-width="1.5" stroke-linecap="round"/>
    </svg>`;
  }
  if (kind === "empty-shelf") {
    return `<svg class="ui-empty-svg" viewBox="0 0 64 48" fill="none" aria-hidden="true">
      <path d="M12 34h40" stroke="var(--border-strong)" stroke-width="2" stroke-linecap="round"/>
      <rect x="18" y="14" width="10" height="20" rx="2" fill="var(--bg-subtle)" stroke="var(--border-strong)" stroke-width="1.4"/>
      <rect x="31" y="18" width="10" height="16" rx="2" fill="var(--accent-soft)" stroke="var(--accent)" stroke-width="1.4" stroke-dasharray="3 2"/>
      <path d="M44 26h4v8h-4z" fill="var(--bg-subtle)" stroke="var(--border-strong)" stroke-width="1.2"/>
    </svg>`;
  }
  return `<svg class="ui-empty-svg" viewBox="0 0 64 48" fill="none" aria-hidden="true">
    <rect x="14" y="9" width="26" height="30" rx="4" fill="var(--bg-subtle)" stroke="var(--border-strong)" stroke-width="1.5"/>
    <rect x="24" y="13" width="26" height="26" rx="4" fill="var(--bg-paper)" stroke="var(--accent)" stroke-width="1.5"/>
    <path d="M30 22h14M30 28h10" stroke="var(--border-strong)" stroke-width="1.5" stroke-linecap="round"/>
  </svg>`;
}

/** Renders a structured empty state with two-tone CSS-var SVG and up to 2 verb actions (Tip 022). */
export function renderEmptyStateHtml(opts: {
  id?: string;
  size?: EmptyStateSize;
  kind: EmptyStateKind;
  title: string;
  description?: string;
  actions?: EmptyStateAction[];
}): string {
  const size = opts.size ?? "card";
  const actions = (opts.actions ?? []).slice(0, 2);
  const liveAttr = opts.kind === "no-results" ? ' role="status" aria-live="polite"' : "";
  const idAttr = opts.id ? ` id="${escapeAttr(opts.id)}"` : "";
  const actionsHtml = actions.length
    ? `<div class="ui-empty-actions">${actions
        .map((a) => {
          const variant =
            a.variant === "primary" ? " primary" : a.variant === "ghost" ? " ghost" : "";
          const aid = a.id ? ` id="${escapeAttr(a.id)}"` : "";
          return `<button type="button" class="btn sm${variant}"${aid} data-action="${escapeAttr(a.action)}">${escapeHtml(a.label)}</button>`;
        })
        .join("")}</div>`
    : "";
  return `<div class="ui-empty-state size-${size} kind-${opts.kind}"${idAttr}${liveAttr}>
    ${size === "row" ? "" : renderEmptyStateSvg(opts.kind)}
    <div class="ui-empty-title">${escapeHtml(opts.title)}</div>
    ${opts.description ? `<div class="ui-empty-desc">${escapeHtml(opts.description)}</div>` : ""}
    ${actionsHtml}
  </div>`;
}

/** Renders a document-shaped skeleton placeholder while a PDF renders (Tip 017). */
export function renderPdfSkeletonHtml(label = "正在渲染 PDF 页面…"): string {
  return `<div class="pdf-skeleton" role="status" aria-live="polite" aria-label="${escapeAttr(label)}">
    <div class="pdf-skeleton-page">
      <div class="pdf-skeleton-line title"></div>
      <div class="pdf-skeleton-line sub"></div>
      <div class="pdf-skeleton-gap"></div>
      <div class="pdf-skeleton-line"></div>
      <div class="pdf-skeleton-line"></div>
      <div class="pdf-skeleton-line short"></div>
      <div class="pdf-skeleton-gap"></div>
      <div class="pdf-skeleton-block"></div>
      <div class="pdf-skeleton-gap"></div>
      <div class="pdf-skeleton-line"></div>
      <div class="pdf-skeleton-line medium"></div>
      <div class="pdf-skeleton-line short"></div>
    </div>
    <div class="pdf-skeleton-caption">${escapeHtml(label)}</div>
  </div>`;
}

/** Renders a live translation progress card using the Rose Canvas loader (Tip 017 + Tip 031). */
export function renderTranslationStageCardHtml(opts: {
  service: string;
  stage: string;
  message: string;
  translatedChunks: number;
  elapsedSecs: number;
  outputLayout: string;
}): string {
  const stageLabels: Record<string, string> = {
    bridge: "连接 ACP 回环会话",
    layout: "版面与公式解析",
    translating: "分段翻译正文",
    retrying: "公共接口限流重试中",
    typesetting: "回填排版生成译文 PDF",
    cancelled: "正在取消翻译",
    done: "翻译完成",
  };
  const phase =
    opts.stage === "bridge" || opts.stage === "layout" || opts.stage === "retrying"
      ? "thinking"
      : "working";
  const stageTitle = stageLabels[opts.stage] ?? "正在调用翻译引擎";
  const metaParts: string[] = [opts.service.toUpperCase(), opts.outputLayout === "dual" ? "双语混排" : "纯中文对照"];
  if (opts.translatedChunks > 0) metaParts.push(`已完成 ${opts.translatedChunks} 段`);
  metaParts.push(`已耗时 ${opts.elapsedSecs}s`);
  return `<div class="tr-stage-card" id="reading-tr-stage-card" role="status" aria-live="polite">
    <div class="tr-stage-head">
      <canvas class="agent-loader-canvas" data-loader-phase="${phase}" data-loader-size="22" aria-hidden="true"></canvas>
      <div class="tr-stage-title-wrap">
        <div class="tr-stage-title loader-shimmer">${escapeHtml(stageTitle)}</div>
        <div class="tr-stage-meta">${escapeHtml(metaParts.join(" · "))}</div>
      </div>
      <button type="button" class="btn sm danger" id="reading-cancel-translate-btn" data-action="cancel-translate">取消翻译</button>
    </div>
    <div class="tr-stage-msg">${escapeHtml(opts.message || "正在保持版面与公式占位符安全翻译…")}</div>
    <div class="tr-stage-bar"><span class="tr-stage-bar-fill"></span></div>
  </div>`;
}
