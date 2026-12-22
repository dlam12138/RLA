import changelogRaw from "../../../../../CHANGELOG.md?raw";
import { escapeHtml } from "./html";

export interface ChangelogEntry {
  version: string;
  date: string;
  body: string;
}

let cachedEntries: ChangelogEntry[] | null = null;

/**
 * Parses versioned `## [x.y.z] - YYYY-MM-DD` sections from CHANGELOG.md.
 * Skips unbracketed headings like `## Unreleased`.
 */
export function parseChangelogEntries(raw: string): ChangelogEntry[] {
  const normalized = raw.replace(/\r\n/g, "\n");
  const headingRe = /^##\s+\[([^\]]+)\](?:\s*-\s*([^\n]+))?$/gm;
  const entries: ChangelogEntry[] = [];
  let match: RegExpExecArray | null;

  while ((match = headingRe.exec(normalized)) !== null) {
    const version = match[1].trim();
    const date = (match[2] ?? "").trim();
    const bodyStart = match.index + match[0].length;
    const after = normalized.slice(bodyStart);
    const nextHeading = /^##\s+/m.exec(after);
    const body = (nextHeading ? after.slice(0, nextHeading.index) : after).trim();
    entries.push({ version, date, body });
  }

  return entries;
}

export function getBundledChangelogEntries(): ChangelogEntry[] {
  if (!cachedEntries) {
    cachedEntries = parseChangelogEntries(changelogRaw);
  }
  return cachedEntries;
}

function formatPlainInlineNotes(escaped: string): string {
  return escaped
    .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
    .replace(
      /https:\/\/[^\s<>"'，。；：、（）)]+/g,
      '<span class="updater-notes-url">$&</span>',
    );
}

function formatInlineNotes(rawLine: string): string {
  // Strip Markdown links to plain label text so the Tauri webview never navigates away.
  const withoutLinks = rawLine.replace(/\[([^\]]+)\]\([^)\n]+\)/g, "$1");
  const escaped = escapeHtml(withoutLinks);
  const codeRe = /`([^`\n]+)`/g;
  const parts: string[] = [];
  let cursor = 0;
  let match: RegExpExecArray | null;

  while ((match = codeRe.exec(escaped)) !== null) {
    if (match.index > cursor) {
      parts.push(formatPlainInlineNotes(escaped.slice(cursor, match.index)));
    }
    parts.push(`<code>${match[1]}</code>`);
    cursor = match.index + match[0].length;
  }
  if (cursor < escaped.length) {
    parts.push(formatPlainInlineNotes(escaped.slice(cursor)));
  }
  return parts.join("");
}

/**
 * Safely converts release-notes Markdown into static HTML without emitting external links.
 */
export function renderReleaseNotesHtml(raw: string): string {
  const lines = raw.replace(/\r\n/g, "\n").split("\n");
  const html: string[] = [];
  let inList = false;
  let paraLines: string[] = [];

  const flushPara = () => {
    if (!paraLines.length) return;
    html.push(
      `<p class="updater-notes-para">${paraLines.map((l) => formatInlineNotes(l)).join("<br />")}</p>`,
    );
    paraLines = [];
  };
  const flushList = () => {
    if (!inList) return;
    html.push("</ul>");
    inList = false;
  };

  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) {
      flushPara();
      flushList();
      continue;
    }

    const headingMatch = /^#{1,4}\s+(.+)$/.exec(trimmed);
    if (headingMatch) {
      flushPara();
      flushList();
      html.push(`<div class="updater-notes-heading">${formatInlineNotes(headingMatch[1])}</div>`);
      continue;
    }

    const bulletMatch = /^[-*•]\s+(.+)$/.exec(trimmed);
    if (bulletMatch) {
      flushPara();
      if (!inList) {
        inList = true;
        html.push('<ul class="updater-notes-list">');
      }
      html.push(`<li>${formatInlineNotes(bulletMatch[1])}</li>`);
      continue;
    }

    flushList();
    paraLines.push(trimmed);
  }

  flushPara();
  flushList();
  return html.join("");
}
