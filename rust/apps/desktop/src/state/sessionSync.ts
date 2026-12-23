import { isTauriRuntime, saveUiSessionState } from "../ipc";
import { pdfViewerState } from "../pdf_viewer";
import { getState } from "./store";
import type {
  AgentChatMessage,
  BilingualPaneMode,
  FieldMode,
  ReadMode,
  SettingsTab,
  ViewKind,
} from "./types";

const SAVE_DEBOUNCE_MS = 600;
const MAX_SAVED_MESSAGES = 60;

const VALID_FIELD_MODES: ReadonlySet<string> = new Set([
  "home",
  "library",
  "inbox",
  "desk",
  "tray",
  "tools",
  "stats",
  "export",
  "history",
  "settings",
]);
const VALID_SETTINGS_TABS: ReadonlySet<string> = new Set([
  "appearance",
  "ai",
  "connectors",
  "doctor",
  "about",
]);
const VALID_READ_MODES: ReadonlySet<string> = new Set(["notes", "bilingual", "focus"]);
const VALID_BILINGUAL_MODES: ReadonlySet<string> = new Set(["split", "translated", "original"]);

let debounceTimer: number | null = null;
let lastSavedJson = "";

export interface RestoredDomHints {
  agentDraftInput: string;
  studioScrollTop: number;
  hasMessages: boolean;
}

export function captureUiSessionSnapshot(): Record<string, unknown> {
  const s = getState();
  const agentInp = document.getElementById("agent-input") as HTMLInputElement | null;
  const scrollEl = document.getElementById("studio-scroll");
  const messages: AgentChatMessage[] = s.messages.slice(-MAX_SAVED_MESSAGES).map((m) => ({
    ...m,
    streaming: false,
  }));

  return {
    view: s.view,
    fieldMode: s.fieldMode,
    lastSpatialMode: s.lastSpatialMode,
    settingsTab: s.settingsTab,
    activeCategory: s.activeCategory,
    activeSubCategory: s.activeSubCategory,
    search: s.search,
    readingPaperId: s.readingPaperId,
    readMode: s.readMode,
    bilingualPaneMode: s.bilingualPaneMode,
    primaryPdfSide: s.primaryPdfSide,
    bilingualSplitRatio: s.bilingualSplitRatio,
    returnToReading: s.returnToReading,
    pdfPageNum: pdfViewerState.pageNum,
    pdfTransPageNum: pdfViewerState.transPageNum,
    pdfScale: pdfViewerState.scale,
    agentExpanded: s.agentExpanded,
    agentChatOpen: s.agentChatOpen,
    agentScope: s.agentScope,
    readingAgentScope: s.readingAgentScope,
    readingAiOpen: s.readingAiOpen,
    readingDeskCollapsed: s.readingDeskCollapsed,
    agentLayoutMode: s.agentLayoutMode,
    messages,
    agentDraftInput: agentInp?.value ?? "",
    studioScrollTop: scrollEl?.scrollTop ?? 0,
  };
}

function flushUiSessionSnapshot(): void {
  if (!isTauriRuntime()) return;
  let snap: Record<string, unknown>;
  try {
    snap = captureUiSessionSnapshot();
  } catch {
    return;
  }
  const serialized = JSON.stringify(snap);
  if (serialized === lastSavedJson) return;
  lastSavedJson = serialized;
  void saveUiSessionState(snap).catch(() => {});
}

export function scheduleSaveUiSessionState(immediate = false): void {
  if (!isTauriRuntime()) return;
  if (debounceTimer !== null) {
    window.clearTimeout(debounceTimer);
    debounceTimer = null;
  }
  if (immediate) {
    flushUiSessionSnapshot();
    return;
  }
  debounceTimer = window.setTimeout(() => {
    debounceTimer = null;
    flushUiSessionSnapshot();
  }, SAVE_DEBOUNCE_MS);
}

export function applyRestoredUiSessionSnapshot(
  raw: Record<string, unknown> | null | undefined,
): RestoredDomHints | null {
  if (!raw || typeof raw !== "object") return null;
  const s = getState();

  if (typeof raw.fieldMode === "string" && VALID_FIELD_MODES.has(raw.fieldMode)) {
    s.fieldMode = raw.fieldMode as FieldMode;
  }
  if (typeof raw.lastSpatialMode === "string" && VALID_FIELD_MODES.has(raw.lastSpatialMode)) {
    s.lastSpatialMode = raw.lastSpatialMode as FieldMode;
  }
  if (raw.settingsTab === null) {
    s.settingsTab = null;
  } else if (typeof raw.settingsTab === "string" && VALID_SETTINGS_TABS.has(raw.settingsTab)) {
    s.settingsTab = raw.settingsTab as SettingsTab;
  }
  if (typeof raw.activeCategory === "string" && raw.activeCategory) {
    s.activeCategory = raw.activeCategory;
  }
  if (raw.activeSubCategory === null || typeof raw.activeSubCategory === "string") {
    s.activeSubCategory = raw.activeSubCategory;
  }
  if (typeof raw.search === "string") {
    s.search = raw.search;
  }

  if (
    typeof raw.readingPaperId === "string" &&
    s.papers.some((p) => p.id === raw.readingPaperId)
  ) {
    s.readingPaperId = raw.readingPaperId;
  }
  if (typeof raw.readMode === "string" && VALID_READ_MODES.has(raw.readMode)) {
    s.readMode = raw.readMode as ReadMode;
  }
  if (
    typeof raw.bilingualPaneMode === "string" &&
    VALID_BILINGUAL_MODES.has(raw.bilingualPaneMode)
  ) {
    s.bilingualPaneMode = raw.bilingualPaneMode as BilingualPaneMode;
  }
  if (raw.primaryPdfSide === "Original" || raw.primaryPdfSide === "Translated") {
    s.primaryPdfSide = raw.primaryPdfSide;
  }
  if (typeof raw.bilingualSplitRatio === "number" && Number.isFinite(raw.bilingualSplitRatio)) {
    s.bilingualSplitRatio = Math.min(0.75, Math.max(0.25, raw.bilingualSplitRatio));
  }
  if (raw.returnToReading && typeof raw.returnToReading === "object") {
    const r = raw.returnToReading as { paperId?: unknown; readMode?: unknown };
    if (
      typeof r.paperId === "string" &&
      s.papers.some((p) => p.id === r.paperId) &&
      typeof r.readMode === "string" &&
      VALID_READ_MODES.has(r.readMode)
    ) {
      s.returnToReading = { paperId: r.paperId, readMode: r.readMode as ReadMode };
    }
  }

  if (typeof raw.pdfPageNum === "number" && Number.isFinite(raw.pdfPageNum) && raw.pdfPageNum >= 1) {
    pdfViewerState.pageNum = Math.floor(raw.pdfPageNum);
  }
  if (
    typeof raw.pdfTransPageNum === "number" &&
    Number.isFinite(raw.pdfTransPageNum) &&
    raw.pdfTransPageNum >= 1
  ) {
    pdfViewerState.transPageNum = Math.floor(raw.pdfTransPageNum);
  }
  if (typeof raw.pdfScale === "number" && Number.isFinite(raw.pdfScale)) {
    pdfViewerState.scale = Math.min(2.4, Math.max(0.55, raw.pdfScale));
  }

  if (raw.view === "reading" && s.readingPaperId && s.papers.some((p) => p.id === s.readingPaperId)) {
    s.view = "reading" as ViewKind;
    document.body.classList.add("view-reading");
    document.body.dataset.readMode = s.readMode;
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
    document.getElementById("view-reading")?.classList.add("active");
  } else {
    s.view = "studio";
  }

  if (typeof raw.agentExpanded === "boolean") s.agentExpanded = raw.agentExpanded;
  if (typeof raw.agentChatOpen === "boolean") s.agentChatOpen = raw.agentChatOpen;
  if (raw.agentScope === "tray" || raw.agentScope === "all") s.agentScope = raw.agentScope;
  if (
    raw.readingAgentScope === "current" ||
    raw.readingAgentScope === "tray" ||
    raw.readingAgentScope === "all"
  ) {
    s.readingAgentScope = raw.readingAgentScope;
  }
  if (typeof raw.readingAiOpen === "boolean") s.readingAiOpen = raw.readingAiOpen;
  if (typeof raw.readingDeskCollapsed === "boolean") {
    s.readingDeskCollapsed = raw.readingDeskCollapsed;
  }
  if (raw.agentLayoutMode === "bottom" || raw.agentLayoutMode === "side") {
    s.agentLayoutMode = raw.agentLayoutMode;
  }
  if (Array.isArray(raw.messages)) {
    s.messages = raw.messages
      .filter((m): m is AgentChatMessage => Boolean(m && typeof m === "object" && "role" in m && "text" in m))
      .slice(-MAX_SAVED_MESSAGES)
      .map((m) => ({ ...m, streaming: false }));
  }

  return {
    agentDraftInput: typeof raw.agentDraftInput === "string" ? raw.agentDraftInput : "",
    studioScrollTop:
      typeof raw.studioScrollTop === "number" && Number.isFinite(raw.studioScrollTop)
        ? Math.max(0, raw.studioScrollTop)
        : 0,
    hasMessages: s.messages.length > 0,
  };
}
