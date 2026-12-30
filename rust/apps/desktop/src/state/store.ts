import { readCustomMediaBytes, type WorkspaceSnapshot } from "../ipc";
import type { AppearanceDraft, DesktopState } from "./types";

let stateRef: DesktopState | null = null;
let toastTimer: number | null = null;
let toastRemainingMs = 0;
let toastDeadlineMs = 0;
let toastPaused = false;
let toastActiveDurationMs = 0;
let toastElWired = false;
let toastToken = 0;

export const SVG_CLOSE =
  '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>';
export const SVG_STAR_ON =
  '<svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1.6"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>';
export const SVG_STAR_OFF =
  '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>';
export const SVG_SUN =
  '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/></svg>';
export const SVG_MOON =
  '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>';
export const SVG_LEFT =
  '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="15 18 9 12 15 6"/></svg>';
export const SVG_RIGHT =
  '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="9 18 15 12 9 6"/></svg>';
export const SVG_CHEVRON_SM =
  '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="9 18 15 12 9 6"/></svg>';
export const SVG_SKETCH_BRANCH =
  '<svg class="sketch-branch-svg" viewBox="0 0 44 64" fill="none" aria-hidden="true"><path d="M 2 32 C 14 31, 20 15, 42 14" stroke="var(--accent)" stroke-width="2" stroke-linecap="round" stroke-dasharray="5 4.2" opacity="0.92"/><path d="M 2 32 C 15 33, 21 49, 42 50" stroke="var(--accent)" stroke-width="2" stroke-linecap="round" stroke-dasharray="5 4.2" opacity="0.88"/><circle cx="3" cy="32" r="2.2" fill="var(--accent)" opacity="0.95"/></svg>';
export const SVG_SKETCH_BRANCH_3 =
  '<svg class="sketch-branch-svg three-way" viewBox="0 0 42 104" fill="none" aria-hidden="true"><path d="M 3 52 C 15 49, 20 19, 40 16" stroke="var(--accent)" stroke-width="2" stroke-linecap="round" stroke-dasharray="5 4.2" opacity="0.92"/><path d="M 3 52 C 16 51, 26 53, 40 52" stroke="var(--accent)" stroke-width="2" stroke-linecap="round" stroke-dasharray="5 4.2" opacity="0.88"/><path d="M 3 52 C 15 55, 20 85, 40 88" stroke="var(--accent)" stroke-width="2" stroke-linecap="round" stroke-dasharray="5 4.2" opacity="0.90"/><circle cx="3.5" cy="52" r="2.3" fill="var(--accent)" opacity="0.95"/></svg>';
export const SVG_SKETCH_BRANCH_SM =
  '<svg class="sketch-branch-svg compact" viewBox="0 0 30 54" fill="none" aria-hidden="true"><path d="M 2 27 C 10 26, 15 13, 29 12" stroke="var(--accent)" stroke-width="1.8" stroke-linecap="round" stroke-dasharray="4 3.5" opacity="0.92"/><path d="M 2 27 C 10 28, 15 41, 29 42" stroke="var(--accent)" stroke-width="1.8" stroke-linecap="round" stroke-dasharray="4 3.5" opacity="0.88"/><circle cx="2.5" cy="27" r="2" fill="var(--accent)" opacity="0.95"/></svg>';

export function extractAppearanceDraft(snap: WorkspaceSnapshot): AppearanceDraft {
  const p = snap.preferences;
  return {
    theme: p.theme === "dark" ? "dark" : "light",
    follow_system_theme: p.follow_system_theme,
    visual_theme: p.visual_theme,
    bg_motion: p.bg_motion,
    latin_font: p.latin_font,
    cjk_font: p.cjk_font,
    ui_size: p.ui_size,
    read_leading: p.read_leading,
    pangu_spacing: p.pangu_spacing,
    pdf_warm_paper_in_dark: p.pdf_warm_paper_in_dark,
    custom_theme: structuredClone(p.custom_theme),
  };
}

export function createInitialState(snap: WorkspaceSnapshot): DesktopState {
  return {
    workspaceDir: snap.workspace_dir,
    defaultWorkspaceDir: snap.default_workspace_dir || snap.workspace_dir,
    workspaceSubfolderName: "RLA",
    workspaceCreateSubfolder: true,
    categories: snap.categories,
    papers: snap.papers,
    highlights: snap.highlights,
    readingActivity: snap.reading_activity,
    translationJobs: snap.translation_jobs,
    opLogs: snap.op_logs,
    doctor: snap.doctor,
    preferences: structuredClone(snap.preferences),
    draftAppearance: extractAppearanceDraft(snap),
    customMediaBlobUrl: null,
    draftCustomMediaBlobUrl: null,
    view: "studio",
    fieldMode: "home",
    lastSpatialMode: "library",
    settingsTab: null,
    activeCategory: "all",
    activeSubCategory: null,
    search: "",
    readingPaperId: snap.papers[0]?.id ?? null,
    readMode: "notes",
    bilingualPaneMode: "split",
    primaryPdfSide: "Original",
    pdfPanMode: false,
    bilingualSplitRatio: 0.5,
    returnToReading: null,
    agentExpanded: false,
    agentChatOpen: false,
    agentConfigOpen: false,
    agentScope: "tray",
    readingAgentScope: "current",
    readingAiOpen: false,
    readingHighlightsCollapsed: false,
    readingDeskCollapsed: true,
    shareReportModalOpen: false,
    agentLayoutMode: "bottom",
    messages: [],
    toolsOpenBranch: null,
    toolsOpenPolarityFor: null,
    statsPeriod: "week",
    statsOffset: 0,
    selectedHeatmapDay: null,
    exportPaperScope: "tray",
    exportFormat: "Markdown",
    exportOwnership: "Merged",
    exportObsidianLinks: true,
    exportPdfFont: "serif",
    exportPdfPaper: "A4",
    exportPdfFontSize: 11.5,
    exportPreviewText: "",
    onboardingOpen: !snap.preferences.onboarding_done,
    onboardingStep: 0,
    onboardingDir: "next",
    pendingMigrationDir: null,
    pendingMigrationError: "",
    showAdvancedTranslatorCli: false,
    showPdf2zhKey: false,
    showCustomApiKey: false,
    fetchedModels: {},
    fetchedModelLabels: {},
    modelFetchMeta: {},
    fetchingBucket: null,
    customModelInputOpen: {},
    sessionCustomApiKey: "",
    sessionGatewayToken: "",
    showGatewayToken: false,
    gatewayProbe: null,
    probingGateways: false,
    chatSessions: [],
    activeChatSessionId: null,
    activeChatScopeKey: "workspace",
    chatHistoryMenuOpen: false,
    attachCurrentPdfPageImage: false,
    lastPdfContextBadge: "",
    sessionTranslatorKey: "",
    savedSecrets: {},
    secretCipherLabel: "本机加密存储",
    testStatusAgent: "",
    testStatusMcp: "",
    testStatusTranslator: "",
    testStatusZotero: "",
    zoteroProbe: null,
    zoteroPreview: null,
    zoteroModalOpen: false,
    zoteroSelectedCollections: [],
    zoteroSelectedItems: [],
    zoteroCopyPdfs: true,
    zoteroShowFiltered: false,
    zoteroImporting: false,
    showAdvancedZoteroPort: false,
    sidecarProbe: null,
    translatingPaperId: null,
    translationProgress: null,
    showAdvancedAcpBridgeCmd: false,
    bilingualSyncScroll: true,
    acpLiveProbe: null,
    acpSessionStatus: null,
    acpStreamingTurnId: null,
    acpAdapters: [],
    installingAcpAdapterId: null,
    scienceSkillsStatus: null,
    installingScienceSkills: false,
    scienceSkillsListOpen: false,
    litSearchModalOpen: false,
    litSearchSource: "all",
    litSearchQuery: "",
    litSearchLoading: false,
    litSearchResults: [],
    litSearchDownloadPdf: true,
    litSearchError: "",
    litSearchImportingIds: {},
    showSidecarInstaller: false,
    sidecarSourceMode: "auto",
    installingSidecarMethod: null,
    sidecarProgress: null,
    lastSidecarInstall: null,
    diagnosticsSummary: null,
    diagnosticExportModules: [],
    lastDiagnosticExport: null,
    appVersion: "0.1.28",
    updaterStatus: "idle",
    updaterMessage: "",
    updaterVersion: null,
    updaterDate: null,
    updaterNotes: null,
    updaterDownloadedBytes: 0,
    updaterTotalBytes: null,
    aboutChangelogHistoryOpen: false,
    loadedSnapshot: snap,
  };
}

export function setAppState(s: DesktopState): void {
  stateRef = s;
}

export function getState(): DesktopState {
  if (!stateRef) {
    throw new Error("DesktopState accessed before initialization");
  }
  return stateRef;
}

export function applyWorkspaceSnapshot(snap: WorkspaceSnapshot): void {
  const s = getState();
  s.workspaceDir = snap.workspace_dir;
  s.defaultWorkspaceDir = snap.default_workspace_dir || s.defaultWorkspaceDir || snap.workspace_dir;
  s.categories = snap.categories;
  s.papers = snap.papers;
  s.highlights = snap.highlights;
  s.readingActivity = snap.reading_activity;
  s.translationJobs = snap.translation_jobs;
  s.opLogs = snap.op_logs;
  s.doctor = snap.doctor;
  s.preferences = structuredClone(snap.preferences);
  s.draftAppearance = extractAppearanceDraft(snap);
  s.pendingMigrationDir = null;
  s.pendingMigrationError = "";
  if (s.readingPaperId && !s.papers.some((p) => p.id === s.readingPaperId)) {
    s.readingPaperId = s.papers[0]?.id ?? null;
  }
}

export async function hydrateStoredCustomMedia(): Promise<void> {
  const s = getState();
  const cfg = s.preferences.custom_theme;
  if (!cfg.media_hash || cfg.media_type === "gradient") return;
  try {
    const buf = await readCustomMediaBytes(cfg.media_hash);
    const lowerName = cfg.media_name.toLowerCase();
    let mime = "image/png";
    if (cfg.media_type === "video") {
      mime = lowerName.endsWith(".webm") ? "video/webm" : "video/mp4";
    } else if (lowerName.endsWith(".jpg") || lowerName.endsWith(".jpeg")) {
      mime = "image/jpeg";
    } else if (lowerName.endsWith(".webp")) {
      mime = "image/webp";
    } else if (lowerName.endsWith(".gif")) {
      mime = "image/gif";
    }
    const blob = new Blob([buf], { type: mime });
    const url = URL.createObjectURL(blob);
    s.customMediaBlobUrl = url;
    s.draftCustomMediaBlobUrl = url;
  } catch {
    // Graceful fallback to mesh gradient if media file missing on disk
    s.preferences.custom_theme.media_type = "gradient";
    s.draftAppearance.custom_theme.media_type = "gradient";
  }
}

export function syncDraftFromApplied(): void {
  const s = getState();
  s.draftAppearance = {
    theme: s.preferences.theme === "dark" ? "dark" : "light",
    follow_system_theme: s.preferences.follow_system_theme,
    visual_theme: s.preferences.visual_theme,
    bg_motion: s.preferences.bg_motion,
    latin_font: s.preferences.latin_font,
    cjk_font: s.preferences.cjk_font,
    ui_size: s.preferences.ui_size,
    read_leading: s.preferences.read_leading,
    pangu_spacing: s.preferences.pangu_spacing,
    pdf_warm_paper_in_dark: s.preferences.pdf_warm_paper_in_dark,
    custom_theme: structuredClone(s.preferences.custom_theme),
  };
  s.draftCustomMediaBlobUrl = s.customMediaBlobUrl;
}

export function isAppearanceDirty(): boolean {
  const s = getState();
  const a = s.preferences;
  const d = s.draftAppearance;
  return (
    a.theme !== d.theme ||
    a.follow_system_theme !== d.follow_system_theme ||
    a.visual_theme !== d.visual_theme ||
    Math.abs(a.bg_motion - d.bg_motion) > 0.001 ||
    a.latin_font !== d.latin_font ||
    a.cjk_font !== d.cjk_font ||
    a.ui_size !== d.ui_size ||
    Math.abs(a.read_leading - d.read_leading) > 0.001 ||
    a.pangu_spacing !== d.pangu_spacing ||
    a.pdf_warm_paper_in_dark !== d.pdf_warm_paper_in_dark ||
    JSON.stringify(a.custom_theme) !== JSON.stringify(d.custom_theme)
  );
}

const TOAST_ICON_CHECK =
  '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>';
const TOAST_ICON_UNDO =
  '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/></svg>';
const TOAST_ICON_CLOSE =
  '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>';

function clearToastTimer(): void {
  if (toastTimer !== null) {
    window.clearTimeout(toastTimer);
    toastTimer = null;
  }
}

function dismissToast(el: HTMLElement): void {
  clearToastTimer();
  toastPaused = false;
  toastRemainingMs = 0;
  el.classList.remove("show", "is-paused", "is-action", "is-undone");
  el.style.removeProperty("--toast-duration");
}

function scheduleToastDismiss(el: HTMLElement, ms: number, token: number): void {
  clearToastTimer();
  toastRemainingMs = Math.max(0, ms);
  toastDeadlineMs = performance.now() + toastRemainingMs;
  toastTimer = window.setTimeout(() => {
    if (token !== toastToken) return;
    dismissToast(el);
  }, toastRemainingMs);
}

function pauseToastTimer(el: HTMLElement): void {
  if (!el.classList.contains("show") || toastPaused || toastTimer === null) return;
  toastPaused = true;
  toastRemainingMs = Math.max(400, toastDeadlineMs - performance.now());
  clearToastTimer();
  el.classList.add("is-paused");
}

function resumeToastTimer(el: HTMLElement): void {
  if (!el.classList.contains("show") || !toastPaused) return;
  toastPaused = false;
  el.classList.remove("is-paused");
  scheduleToastDismiss(el, toastRemainingMs, toastToken);
}

function wireToastElement(el: HTMLElement): void {
  if (toastElWired) return;
  toastElWired = true;
  el.addEventListener("mouseenter", () => pauseToastTimer(el));
  el.addEventListener("mouseleave", () => {
    if (!el.contains(document.activeElement)) resumeToastTimer(el);
  });
  el.addEventListener("focusin", () => pauseToastTimer(el));
  el.addEventListener("focusout", (ev) => {
    const next = (ev as FocusEvent).relatedTarget as Node | null;
    if (!next || !el.contains(next)) {
      if (!el.matches(":hover")) resumeToastTimer(el);
    }
  });
  el.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      ev.stopPropagation();
      dismissToast(el);
    }
  });
}

export function showToast(
  msg: string,
  actionCb: (() => void) | null = null,
  actionLabel?: string,
): void {
  const el = document.getElementById("toast");
  if (!el) return;
  wireToastElement(el);
  toastToken += 1;
  const myToken = toastToken;
  clearToastTimer();
  toastPaused = false;
  toastActiveDurationMs = actionCb ? 5600 : 3400;
  const isCustomAction = Boolean(actionCb && actionLabel);

  el.classList.remove("is-paused", "is-action", "is-undone");
  el.classList.toggle("is-action", Boolean(actionCb));
  el.style.setProperty("--toast-duration", `${toastActiveDurationMs}ms`);
  el.textContent = "";

  const iconTile = document.createElement("span");
  iconTile.className = "toast-icon";
  iconTile.innerHTML = actionCb && !isCustomAction ? TOAST_ICON_UNDO : TOAST_ICON_CHECK;
  el.appendChild(iconTile);

  const textSpan = document.createElement("span");
  textSpan.className = "toast-msg";
  textSpan.textContent = msg;
  el.appendChild(textSpan);

  if (actionCb) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "toast-undo-btn";
    btn.textContent = actionLabel ?? "撤销";
    btn.addEventListener("click", () => {
      if (myToken !== toastToken) return;
      if (isCustomAction) {
        dismissToast(el);
        actionCb();
        return;
      }
      actionCb();
      // Transition in place to a short confirmation toast (Tip 016)
      iconTile.innerHTML = TOAST_ICON_CHECK;
      textSpan.textContent = "已撤销刚才的操作";
      btn.remove();
      const oldBar = el.querySelector(".toast-progress");
      if (oldBar) oldBar.remove();
      el.classList.remove("is-action", "is-paused");
      el.classList.add("is-undone");
      const sheen = document.createElement("span");
      sheen.className = "toast-sheen";
      sheen.setAttribute("aria-hidden", "true");
      el.appendChild(sheen);
      toastActiveDurationMs = 1600;
      toastPaused = false;
      scheduleToastDismiss(el, 1600, myToken);
    });
    el.appendChild(btn);
  }

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close-btn";
  closeBtn.setAttribute("aria-label", "关闭提示");
  closeBtn.innerHTML = TOAST_ICON_CLOSE;
  closeBtn.addEventListener("click", () => dismissToast(el));
  el.appendChild(closeBtn);

  const sheen = document.createElement("span");
  sheen.className = "toast-sheen";
  sheen.setAttribute("aria-hidden", "true");
  el.appendChild(sheen);

  if (actionCb) {
    const bar = document.createElement("span");
    bar.className = "toast-progress";
    bar.setAttribute("aria-hidden", "true");
    el.appendChild(bar);
  }

  // Restart CSS animations cleanly when updating an already visible toast
  el.classList.remove("show");
  void el.offsetWidth;
  el.classList.add("show");
  if (el.matches(":hover") || el.contains(document.activeElement)) {
    toastPaused = true;
    toastRemainingMs = toastActiveDurationMs;
    el.classList.add("is-paused");
  } else {
    scheduleToastDismiss(el, toastActiveDurationMs, myToken);
  }
}
