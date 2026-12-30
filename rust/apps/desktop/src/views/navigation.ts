import {
  acpGetSessionStatus,
  detectAcpAdapters,
  getDiagnosticsSummary,
  recordReadingActivity as recordReadingActivityIpc,
  savePreferences,
  type Category,
  type Paper,
} from "../ipc";
import { autoSyncActiveModels } from "./agentControls";
import { getSystemPolarity, THEME_TOKENS } from "../renderers/themeTokens";
import { applyGlobalAppearanceVars, syncAllThemeEngines } from "../renderers/themeManager";
import { ASCII_THEME_KEYS, syncPreviewAscii } from "../renderers/livingAscii";
import { GRADIENT_THEME_KEYS } from "../renderers/livingGradient";
import {
  getState,
  showToast,
  syncDraftFromApplied,
} from "../state/store";
import { scheduleSaveUiSessionState } from "../state/sessionSync";
import type { FieldMode, ReadMode, SettingsTab, ViewKind } from "../state/types";
import { escapeAttr, escapeHtml, formatLocalYmd, readingStatusLabel } from "../utils/html";

export interface ViewCallbacks {
  renderStudioField: () => void;
  renderFieldStageOnly: () => void;
  captureStudioScroll: () => void;
  renderReadingView: () => void;
  disposeReadingViewPdfs: (clearDom?: boolean) => void;
  renderAgentConfigPopover: () => void;
  renderOnboardingOverlay: (animateStep?: boolean) => void;
  collapseAgentDock: () => void;
  closeAgentChatOnly: () => void;
  closeAgentConfigPopover: () => void;
  stopReadingTimer: () => void;
  triggerAgentPrompt: (text: string) => void;
  syncAgentLayout: () => void;
  setReadingAiOpen: (open: boolean) => void;
  syncReadingAiButtons: () => void;
  resyncReadingPdfLayout: () => void;
  syncChatScope: () => void;
}

let callbacks: Partial<ViewCallbacks> = {};

export function registerViewCallbacks(cb: Partial<ViewCallbacks>): void {
  callbacks = { ...callbacks, ...cb };
}

export function currentPaper(): Paper | null {
  const s = getState();
  return s.papers.find((p) => p.id === s.readingPaperId) ?? s.papers[0] ?? null;
}

export function inboxPapers(): Paper[] {
  return getState().papers.filter((p) => p.categories.includes("inbox"));
}

export function deskPapers(): Paper[] {
  return getState().papers.filter((p) => p.in_reading);
}

export function trayPapers(): Paper[] {
  return getState().papers.filter((p) => p.in_deep_read);
}

export function getCategoryById(id: string): Category | undefined {
  return getState().categories.find((c) => c.id === id);
}

export function getChildCategories(parentId: string | null): Category[] {
  return getState().categories.filter((c) => c.id !== "inbox" && c.parent_id === parentId);
}

export function getCategoryPath(id: string): string {
  const parts: string[] = [];
  let cur: Category | undefined = getCategoryById(id);
  let guard = 0;
  while (cur && guard < 6) {
    parts.unshift(cur.name);
    cur = cur.parent_id ? getCategoryById(cur.parent_id) : undefined;
    guard++;
  }
  return parts.join(" / ");
}

export function getRootCategoryId(id: string): string | null {
  let cur = getCategoryById(id);
  let guard = 0;
  while (cur?.parent_id && guard < 6) {
    cur = getCategoryById(cur.parent_id);
    guard++;
  }
  return cur?.id ?? null;
}

export function paperMatchesCategory(p: Paper, activeKey: string): boolean {
  if (!activeKey || activeKey === "all") return true;
  if (activeKey === "inbox") return p.categories.includes("inbox");
  const childIds = getChildCategories(activeKey).map((c) => c.id);
  return p.categories.some((cid) => cid === activeKey || childIds.includes(cid));
}

export function countCategoryPapers(key: string, pool: Paper[]): number {
  return pool.filter((p) => paperMatchesCategory(p, key)).length;
}

export function isFieldActive(): boolean {
  const s = getState();
  return s.fieldMode !== "home" || s.search.trim().length > 0;
}

export async function recordActivityDelta(
  minutes: number,
  paperId: string | null,
  annotations = 0,
): Promise<void> {
  const s = getState();
  const ymd = formatLocalYmd(new Date());
  let entry = s.readingActivity.find((a) => a.date_ymd === ymd);
  if (!entry) {
    entry = { date_ymd: ymd, minutes: 0, paper_ids: [], annotations: 0 };
    s.readingActivity.push(entry);
  }
  entry.minutes += Math.max(0, minutes);
  entry.annotations += Math.max(0, annotations);
  if (paperId && !entry.paper_ids.includes(paperId)) {
    entry.paper_ids.push(paperId);
  }
  try {
    await recordReadingActivityIpc(ymd, Math.max(0, minutes), paperId, Math.max(0, annotations));
  } catch {
    // Non-fatal in preview or background heartbeat
  }
}

export async function persistPreferencesSafe(): Promise<void> {
  try {
    const saved = await savePreferences(getState().preferences);
    getState().preferences = saved;
  } catch {
    // Non-blocking save; explicit Settings actions handle visible errors
  }
}

export function getActiveAgentBucket(): string {
  const ag = getState().preferences.agent_config;
  if (ag.mode === "gateway") return `gateway:${ag.gateway_kind || "auto"}`;
  if (ag.mode === "acp") return `acp:${ag.acp_agent}`;
  if (ag.mode === "local") return `local:${ag.local_engine}`;
  if (ag.custom_protocol === "anthropic") return "custom:anthropic";
  if ((ag.custom_base_url || "").toLowerCase().includes("deepseek")) return "custom:deepseek";
  return "custom:openai";
}

export function getActiveAgentModelId(): string {
  const ag = getState().preferences.agent_config;
  if (ag.mode === "gateway") return ag.gateway_model;
  if (ag.mode === "acp") return ag.acp_model;
  if (ag.mode === "local") return ag.local_model;
  return ag.custom_model;
}

export function formatDockModelLabel(rawModelId: string): string {
  const trimmed = rawModelId.trim();
  if (trimmed.startsWith("[") && trimmed.endsWith("]")) {
    try {
      const parsed = JSON.parse(trimmed) as unknown;
      if (Array.isArray(parsed) && parsed.length > 0) {
        const last = parsed[parsed.length - 1];
        if (typeof last === "string" && last.trim()) {
          return last.trim();
        }
      }
    } catch {
      // Keep raw fallback
    }
  }
  return trimmed;
}

export function syncDockPrivacyBadgeText(): void {
  const s = getState();
  const ag = s.preferences.agent_config;
  const runnerLabels: Record<string, string> = {
    dsh: "DSH",
    claude: "Claude",
    codex: "Codex",
    custom: "ACP",
  };
  const gatewayLabels: Record<string, string> = {
    auto: "网关",
    magpie: "Magpie",
    "cc-switch": "CC Switch",
    ollama: "Ollama",
    lmstudio: "LM Studio",
    llamacpp: "llama.cpp",
    generic: "网关",
  };
  const effortLabels = ["关闭", "低", "均衡", "深度", "极深"];
  const permLabels: Record<string, string> = {
    readonly: "只读",
    propose: "提议",
    propose_mcp: "提议+MCP",
  };
  const modelLabel = formatDockModelLabel(getActiveAgentModelId()) || "未选模型";
  const badgeEl = document.getElementById("dock-privacy-badge");
  if (!badgeEl) return;
  if (ag.mode === "acp") {
    const backendLabel = runnerLabels[ag.acp_agent] ?? "ACP";
    const effortLbl = effortLabels[ag.thinking_effort] ?? "均衡";
    const permLbl = permLabels[ag.approval_mode] ?? "提议";
    const fullText = `${backendLabel} · ${modelLabel} · ${effortLbl} · ${permLbl}`;
    badgeEl.title = `${fullText}（点击配置）`;
    badgeEl.innerHTML = `<span class="dock-model-label">${escapeHtml(fullText)}</span><svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="flex-shrink:0;"><polyline points="6 9 12 15 18 9"/></svg>`;
  } else {
    const backendLabel =
      ag.mode === "gateway"
        ? (gatewayLabels[ag.gateway_kind] ?? "网关")
        : ag.mode === "local"
          ? "本地"
          : ag.custom_protocol === "anthropic"
            ? "Anthropic"
            : "API";
    const fullText = `${backendLabel} · ${modelLabel}`;
    badgeEl.title = `${fullText}（点击切换模型与配置）`;
    badgeEl.innerHTML = `<span class="dock-model-label">${escapeHtml(fullText)}</span><svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="flex-shrink:0;"><polyline points="6 9 12 15 18 9"/></svg>`;
  }
}

export function resolveActivePaperPool(): Paper[] {
  const s = getState();
  if (s.view === "reading") {
    const cur = currentPaper();
    if (cur && s.readingAgentScope === "current") {
      return [cur];
    }
    if (s.readingAgentScope === "tray" && trayPapers().length > 0) {
      return trayPapers();
    }
    return s.papers;
  }
  return s.agentScope === "tray" && trayPapers().length > 0 ? trayPapers() : s.papers;
}

function shortTitleForBadge(title: string, maxChars = 18): string {
  const compact = title.replace(/\s+/g, " ").trim();
  if (compact.length <= maxChars) return compact;
  return `${compact.slice(0, maxChars - 1)}…`;
}

export function formatPaperShortLabel(
  paper: { id: string; title: string; title_zh?: string },
  maxChars = 22,
): string {
  const preferred = (paper.title_zh || paper.title || paper.id).trim();
  return shortTitleForBadge(preferred, maxChars);
}

export function formatPaperShortLabelById(paperId: string, maxChars = 18): string {
  const found = getState().papers.find((p) => p.id === paperId);
  return found ? formatPaperShortLabel(found, maxChars) : paperId;
}

export function updateGlobalBadges(): void {
  const s = getState();
  const total = s.papers.length;
  const inbox = inboxPapers().length;
  const desk = deskPapers().length;
  const tray = trayPapers().length;

  const setTxt = (id: string, val: string) => {
    const el = document.getElementById(id);
    if (el) el.textContent = val;
  };
  setTxt("badge-library", total > 0 ? String(total) : "");
  setTxt("badge-desk", desk > 0 ? String(desk) : "");
  setTxt("badge-tray", tray > 0 ? String(tray) : "");

  const inboxBadge = document.getElementById("badge-inbox");
  if (inboxBadge) {
    inboxBadge.textContent = inbox > 0 ? String(inbox) : "";
    inboxBadge.className = inbox > 0 ? "edge-slot-count accent" : "edge-slot-count";
  }

  const mkEdgePreview = (arr: Paper[], emptyMsg: string): string =>
    arr.length
      ? `${arr
          .slice(0, 3)
          .map((p) => {
            const meta = [p.venue, p.year, readingStatusLabel(p.reading)].filter(Boolean).join(" · ");
            return `<div class="edge-preview-item" data-open-paper="${escapeAttr(p.id)}" title="${escapeAttr(p.title)}">
              <div class="edge-preview-title">${escapeHtml(p.title)}</div>
              <div class="edge-preview-meta">${escapeHtml(meta)}</div>
            </div>`;
          })
          .join("")}
        <div class="edge-card-foot"><span>共 ${arr.length} 篇</span><span>展开全部</span></div>`
      : `<div class="edge-preview-empty">${emptyMsg}</div>`;

  const setHtml = (id: string, html: string) => {
    const el = document.getElementById(id);
    if (el) el.innerHTML = html;
  };
  setHtml("preview-edge-library", mkEdgePreview(s.papers, "暂无文献"));
  setHtml("preview-edge-inbox", mkEdgePreview(inboxPapers(), "暂无待整理"));
  setHtml("preview-edge-desk", mkEdgePreview(deskPapers(), "暂无在读"));
  setHtml("preview-edge-tray", mkEdgePreview(trayPapers(), "暂无精读"));

  const whisper = document.getElementById("hero-whisper");
  if (whisper) {
    whisper.innerHTML = `
      <button type="button" class="whisper-link" data-nav-mode="library">${total} 篇文献</button>
      <span>·</span>
      <button type="button" class="whisper-link" data-nav-mode="desk">${desk} 篇在读</button>
      <span>·</span>
      <button type="button" class="whisper-link" data-nav-mode="tray">${tray} 篇精读</button>
      <span>·</span>
      <button type="button" class="whisper-link" data-nav-mode="inbox">${inbox} 篇待整理</button>
    `;
  }

  let scopeText: string;
  let scopeShort: string;
  const curPaper = currentPaper();
  if (s.view === "reading" && curPaper) {
    if (s.readingAgentScope === "current") {
      scopeText = `当前文献 · ${shortTitleForBadge(curPaper.title_zh || curPaper.title, 28)}`;
      scopeShort = "本文";
    } else if (s.readingAgentScope === "tray") {
      scopeText = `精读 ${tray} 篇`;
      scopeShort = `精读 ${tray}`;
    } else {
      scopeText = `全库 ${total} 篇`;
      scopeShort = `全库 ${total}`;
    }
  } else {
    scopeText = s.agentScope === "tray" ? `精读 ${tray} 篇` : `全库 ${total} 篇`;
    scopeShort = s.agentScope === "tray" ? `精读 ${tray}` : `全库 ${total}`;
  }
  const scopeBtn = document.getElementById("scope-toggle");
  if (scopeBtn) {
    scopeBtn.textContent = scopeShort;
    scopeBtn.title = `上下文范围：${scopeText}（点击切换）`;
  }
  setTxt("flap-ctx-badge", scopeText);

  const quickChips = document.querySelectorAll<HTMLElement>(".agent-quick-prompt");
  const readingPrompts: Array<[string, string]> = [
    ["总结本文核心", "请基于当前在读文献提炼核心研究问题、主要方法与关键结论"],
    ["解读方法与数据", "请分析当前文献的实验/计算方法设计与主要结果指标"],
    ["梳理阅读要点", "请列出阅读这篇文献时应重点核查的关键证据与潜在局限"],
  ];
  const studioPrompts: Array<[string, string]> = [
    ["整理待整理", "请结合已有分类标准，联合整理待整理文献"],
    ["对比文献", "对比精读文献的催化剂与核心机制"],
    ["查关键证据", "总结过电位与反应能垒证据"],
  ];
  const presetList = s.view === "reading" && curPaper ? readingPrompts : studioPrompts;
  quickChips.forEach((chip, i) => {
    const pair = presetList[i];
    if (pair) {
      chip.textContent = pair[0];
      chip.dataset.prompt = pair[1];
    }
  });
  const agentInp = document.getElementById("agent-input") as HTMLInputElement | null;
  if (agentInp) {
    agentInp.placeholder =
      s.view === "reading" && curPaper
        ? "围绕当前文献提问，支持 @P12 指定页码…"
        : "基于本地文献提问、对比或整理…";
  }

  syncDockPrivacyBadgeText();

  document.getElementById("corner-settings-btn")?.classList.toggle("active", s.fieldMode === "settings");
  document
    .getElementById("corner-tools-btn")
    ?.classList.toggle("active", ["tools", "export", "history", "stats"].includes(s.fieldMode));
  if (s.agentConfigOpen) {
    callbacks.renderAgentConfigPopover?.();
  }
}

export function getToolsThemeGroupKey(themeKey: string): string | null {
  if (ASCII_THEME_KEYS.includes(themeKey)) return "ascii-group";
  if (GRADIENT_THEME_KEYS.includes(themeKey)) return "gradient-group";
  return null;
}

export function syncToolsBranchDomClasses(): void {
  const s = getState();
  const follow = s.preferences.follow_system_theme;
  document.querySelectorAll(".theme-branch-row[data-theme-key]").forEach((row) => {
    const key = row.getAttribute("data-theme-key");
    row.classList.toggle("branch-open", key === s.toolsOpenBranch);
  });
  document.querySelectorAll(".ascii-branch-item[data-ascii-key]").forEach((item) => {
    const akey = item.getAttribute("data-ascii-key");
    item.classList.toggle("sub-open", !follow && akey === s.toolsOpenPolarityFor);
  });
  const anyOpen = Boolean(s.toolsOpenBranch || s.toolsOpenPolarityFor);
  document.body.classList.toggle(
    "suppress-right-rail",
    s.view === "studio" && s.fieldMode === "tools" && anyOpen,
  );
}

export function closeToolsThemeBranch(): void {
  const s = getState();
  if (!s.toolsOpenBranch && !s.toolsOpenPolarityFor) return;
  s.toolsOpenBranch = null;
  s.toolsOpenPolarityFor = null;
  syncToolsBranchDomClasses();
}

export function toggleToolsThemeBranch(rowKey: string): void {
  const s = getState();
  if (rowKey === "ascii-group" || rowKey === "gradient-group") {
    s.toolsOpenBranch = s.toolsOpenBranch === rowKey ? null : rowKey;
    s.toolsOpenPolarityFor = null;
    syncToolsBranchDomClasses();
    return;
  }
  if (s.preferences.follow_system_theme) {
    s.toolsOpenBranch = null;
    s.toolsOpenPolarityFor = null;
    selectVisualThemeWithPolarity(rowKey);
    return;
  }
  s.toolsOpenBranch = s.toolsOpenBranch === rowKey ? null : rowKey;
  s.toolsOpenPolarityFor = null;
  syncToolsBranchDomClasses();
}

export function onToolsAsciiSubClick(themeKey: string): void {
  const s = getState();
  s.preferences.visual_theme = themeKey;
  s.toolsOpenBranch = getToolsThemeGroupKey(themeKey) ?? "ascii-group";
  if (!s.preferences.follow_system_theme) {
    s.toolsOpenPolarityFor = s.toolsOpenPolarityFor === themeKey ? null : themeKey;
  } else {
    s.toolsOpenPolarityFor = null;
  }
  syncDraftFromApplied();
  applyGlobalAppearanceVars();
  updateGlobalBadges();
  void persistPreferencesSafe();
  if (s.view === "studio" && s.fieldMode === "tools") {
    callbacks.renderFieldStageOnly?.();
  }
  showToast(`已切换：${THEME_TOKENS[themeKey]?.label ?? themeKey}`);
}

export function selectVisualThemeWithPolarity(themeKey: string, polarity?: "light" | "dark"): void {
  const s = getState();
  s.preferences.visual_theme = themeKey;
  const grp = getToolsThemeGroupKey(themeKey);
  if (grp) {
    s.toolsOpenBranch = grp;
    s.toolsOpenPolarityFor = s.preferences.follow_system_theme ? null : themeKey;
  } else {
    s.toolsOpenBranch = s.preferences.follow_system_theme ? null : themeKey;
    s.toolsOpenPolarityFor = null;
  }
  if (!s.preferences.follow_system_theme && polarity) {
    s.preferences.theme = polarity;
  }
  syncDraftFromApplied();
  applyGlobalAppearanceVars();
  updateGlobalBadges();
  void persistPreferencesSafe();
  if (s.view === "studio" && ["settings", "tools"].includes(s.fieldMode)) {
    callbacks.renderFieldStageOnly?.();
  }
  const polLabel = s.preferences.theme === "dark" ? "暗夜" : "日间";
  showToast(`已切换：${THEME_TOKENS[themeKey]?.label ?? themeKey} · ${polLabel}`);
}

export function toggleFollowSystemTheme(nextVal: boolean, fromSettings = false): void {
  const s = getState();
  s.preferences.follow_system_theme = nextVal;
  s.toolsOpenBranch = null;
  s.toolsOpenPolarityFor = null;
  if (nextVal) {
    s.preferences.theme = getSystemPolarity();
  }
  if (fromSettings) {
    s.draftAppearance.follow_system_theme = nextVal;
    if (nextVal) s.draftAppearance.theme = getSystemPolarity();
  } else {
    syncDraftFromApplied();
  }
  applyGlobalAppearanceVars();
  updateGlobalBadges();
  void persistPreferencesSafe();
  if (s.view === "studio") {
    callbacks.renderFieldStageOnly?.();
  }
  showToast(
    nextVal
      ? `已开启跟随系统明暗（当前：${s.preferences.theme === "dark" ? "暗夜" : "日间"}）`
      : "已切换为手动控制日间 / 暗夜",
  );
}

export function syncAgentVisibility(): void {
  const s = getState();
  const hideStudio =
    s.view === "studio" &&
    ["settings", "tools", "export", "history", "stats"].includes(s.fieldMode);
  const hideReadingClosed = s.view === "reading" && !s.readingAiOpen;
  const hide = hideStudio || hideReadingClosed;
  document.body.classList.toggle("agent-hidden", hide);
  if (hide && (s.agentExpanded || s.agentChatOpen || s.agentConfigOpen)) {
    callbacks.collapseAgentDock?.();
  }
  callbacks.syncAgentLayout?.();
}

export function switchView(next: ViewKind | FieldMode): void {
  const s = getState();
  if (s.view === "studio") {
    callbacks.captureStudioScroll?.();
  }
  let targetView: ViewKind;
  if (next !== "reading" && next !== "studio") {
    if (next === "settings") syncDraftFromApplied();
    s.fieldMode = next;
    targetView = "studio";
  } else {
    targetView = next;
  }
  if (s.view === "reading" && targetView !== "reading") {
    callbacks.stopReadingTimer?.();
    callbacks.disposeReadingViewPdfs?.(true);
    if (s.readingAiOpen) {
      s.readingAiOpen = false;
      s.agentExpanded = false;
      s.agentChatOpen = false;
      s.agentConfigOpen = false;
      document.body.classList.remove("agent-dock-open", "agent-chat-open", "agent-side-docked", "reading-ai-open");
      document.getElementById("agent-sheet")?.classList.remove("open");
      document.getElementById("agent-config-popover")?.classList.remove("open");
    }
    window.setTimeout(() => callbacks.syncChatScope?.(), 0);
  }
  s.view = targetView;
  document.body.classList.toggle("view-reading", targetView === "reading");
  document.body.dataset.readMode = targetView === "reading" ? s.readMode : "";
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
  document.getElementById(`view-${targetView}`)?.classList.add("active");
  if (targetView === "reading") {
    callbacks.renderReadingView?.();
  } else {
    callbacks.renderStudioField?.();
  }
  updateGlobalBadges();
  syncAgentVisibility();
  syncAllThemeEngines();
  scheduleSaveUiSessionState();
}

export function selectFieldMode(mode: FieldMode): void {
  const s = getState();
  if (s.view === "studio") {
    callbacks.captureStudioScroll?.();
  }
  if (["home", "library", "inbox", "desk", "tray"].includes(mode)) {
    s.returnToReading = null;
  }
  if (mode === "library" || mode === "inbox" || mode === "desk" || mode === "tray") {
    s.lastSpatialMode = mode;
  }
  if (
    ["library", "inbox", "desk", "tray"].includes(mode) &&
    s.fieldMode === mode &&
    s.view === "studio"
  ) {
    s.fieldMode = "home";
  } else if (mode === "settings" && s.fieldMode === "settings" && s.view === "studio") {
    s.fieldMode = "home";
    s.settingsTab = null;
  } else if (mode === "tools" && s.fieldMode === "tools" && s.view === "studio") {
    s.fieldMode = "home";
  } else {
    if (mode === "settings" && (s.fieldMode !== "settings" || s.view !== "studio")) {
      s.settingsTab = null;
      syncDraftFromApplied();
    }
    if (mode === "tools") {
      s.toolsOpenBranch = null;
      s.toolsOpenPolarityFor = null;
    }
    s.fieldMode = mode;
  }
  if (s.view !== "studio") {
    switchView("studio");
  } else {
    callbacks.renderStudioField?.();
    scheduleSaveUiSessionState();
  }
}

export function openSettingsDetail(tab: SettingsTab): void {
  const s = getState();
  if (tab === "appearance") syncDraftFromApplied();
  s.fieldMode = "settings";
  s.settingsTab = tab;
  if (tab === "doctor") {
    void getDiagnosticsSummary()
      .then((sum) => {
        getState().diagnosticsSummary = sum;
        const cur = getState();
        if (cur.view === "studio" && cur.fieldMode === "settings" && cur.settingsTab === "doctor") {
          callbacks.renderFieldStageOnly?.();
        }
      })
      .catch(() => {});
  } else if (tab === "ai") {
    const curState = getState();
    void autoSyncActiveModels(
      () => {
        const st = getState();
        if (st.view === "studio" && st.fieldMode === "settings" && st.settingsTab === "ai") {
          callbacks.renderFieldStageOnly?.();
        }
      },
      { force: !curState.gatewayProbe },
    );
    void Promise.all([detectAcpAdapters(), acpGetSessionStatus()])
      .then(([adapters, sess]) => {
        const cur = getState();
        cur.acpAdapters = adapters;
        cur.acpSessionStatus = sess;
        if (cur.view === "studio" && cur.fieldMode === "settings" && cur.settingsTab === "ai") {
          callbacks.renderFieldStageOnly?.();
        }
      })
      .catch(() => {});
  }
  if (s.view !== "studio") switchView("studio");
  else callbacks.renderStudioField?.();
}

export function backToSettingsOverview(): void {
  const s = getState();
  s.fieldMode = "settings";
  s.settingsTab = null;
  callbacks.renderStudioField?.();
}

export function openStudioFromReading(targetMode: FieldMode): void {
  const s = getState();
  const cur = currentPaper();
  if (cur) {
    s.returnToReading = { paperId: cur.id, readMode: s.readMode };
  }
  if (targetMode === "export") {
    s.exportPaperScope = "current";
  } else if (targetMode === "settings") {
    s.settingsTab = null;
    syncDraftFromApplied();
  }
  switchView(targetMode);
}

export function returnToReadingFromStudio(): void {
  const s = getState();
  const ctx = s.returnToReading;
  s.returnToReading = null;
  if (!ctx) {
    selectFieldMode("home");
    return;
  }
  s.readingPaperId = ctx.paperId;
  s.readMode = ctx.readMode || "notes";
  s.readingAgentScope = "current";
  switchView("reading");
}

export function openPaperInReader(paperId: string, mode: ReadMode = "notes"): void {
  const s = getState();
  s.returnToReading = null;
  if (s.readingPaperId !== paperId) {
    s.readingAgentScope = "current";
  }
  s.readingPaperId = paperId;
  s.readMode = mode;
  void recordActivityDelta(8, paperId, 0);
  switchView("reading");
  callbacks.syncChatScope?.();
}

export function navigateStudioBack(): void {
  const s = getState();
  if (s.view === "reading") {
    if (s.agentConfigOpen) {
      callbacks.closeAgentConfigPopover?.();
      return;
    }
    if (s.readingAiOpen) {
      callbacks.setReadingAiOpen?.(false);
    }
    return;
  }
  if (s.agentConfigOpen) {
    callbacks.closeAgentConfigPopover?.();
    return;
  }
  if (s.agentChatOpen) {
    callbacks.closeAgentChatOnly?.();
    return;
  }
  if (s.agentExpanded) {
    callbacks.collapseAgentDock?.();
    return;
  }
  if (s.view !== "studio" || !isFieldActive()) return;
  if (s.fieldMode === "tools" && (s.toolsOpenBranch || s.toolsOpenPolarityFor)) {
    closeToolsThemeBranch();
    return;
  }
  if (s.fieldMode === "settings" && s.settingsTab !== null) {
    backToSettingsOverview();
  } else if (
    s.returnToReading &&
    ["export", "settings", "tools", "stats"].includes(s.fieldMode)
  ) {
    returnToReadingFromStudio();
  } else if (s.fieldMode === "export" || s.fieldMode === "history" || s.fieldMode === "stats") {
    selectFieldMode("tools");
  } else {
    s.returnToReading = null;
    s.search = "";
    const inp = document.getElementById("field-search-input") as HTMLInputElement | null;
    if (inp) inp.value = "";
    selectFieldMode("home");
  }
}

export function handleStudioBackdropClick(e: MouseEvent): void {
  const s = getState();
  if (s.view !== "studio") return;
  const scrollEl = document.getElementById("studio-scroll");
  if (scrollEl && e.target === scrollEl && e.offsetX > scrollEl.clientWidth) return;
  if (!isFieldActive() && !s.agentExpanded && !s.agentChatOpen && !s.agentConfigOpen) return;
  if (s.fieldMode === "tools" && (s.toolsOpenBranch || s.toolsOpenPolarityFor)) {
    closeToolsThemeBranch();
    return;
  }
  const activeSel = window.getSelection();
  if (activeSel && activeSel.toString().trim().length > 0) return;
  const target = e.target as HTMLElement | null;
  if (!target) return;
  const blocker = target.closest(
    ".paper-item, .card, .overview-card, .stats-kpi-card, .theme-polarity-branch, .theme-sub-polarity-branch, .ascii-branch-item, .hm-cell, .pdf-export-sheet, .custom-theme-panel, .field-toolbar, .settings-nav, .apply-bar, .hero-wordmark, .field-search-bar, .mode-filter-chip, .hero-whisper, .edge-slot, .edge-card, .corner-toggle-btn, .agent-flap-wrap, .agent-dock, .agent-sheet, .agent-config-popover, button, input, textarea, select, a, label",
  );
  if (blocker) return;
  navigateStudioBack();
}

export function openOnboardingAt(step = 0): void {
  const s = getState();
  if (s.agentConfigOpen) callbacks.closeAgentConfigPopover?.();
  if (s.agentExpanded || s.agentChatOpen) callbacks.collapseAgentDock?.();
  s.onboardingDir = "next";
  s.onboardingStep = Math.max(0, Math.min(4, step));
  s.onboardingOpen = true;
  callbacks.renderOnboardingOverlay?.(true);
}

export function refreshAgentConfigPopoverUi(): void {
  if (getState().agentConfigOpen) {
    callbacks.renderAgentConfigPopover?.();
  }
}

export function triggerAgentPrompt(text: string): void {
  callbacks.triggerAgentPrompt?.(text);
}

export function notifyReadingAiToggled(): void {
  callbacks.syncReadingAiButtons?.();
  callbacks.resyncReadingPdfLayout?.();
}

export function toggleReadingAiViaHost(open: boolean): void {
  callbacks.setReadingAiOpen?.(open);
}

export function renderAll(): void {
  const s = getState();
  if (s.view === "reading") {
    callbacks.renderReadingView?.();
  } else {
    callbacks.renderStudioField?.();
  }
  updateGlobalBadges();
  syncAgentVisibility();
  syncAllThemeEngines();
  syncPreviewAscii();
  if (s.onboardingOpen) {
    callbacks.renderOnboardingOverlay?.(false);
  }
}
