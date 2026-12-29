import {
  acpGetSessionStatus,
  acpProbeAndListModels,
  acpResetSession,
  cancelSidecarInstall,
  clearSecretKey,
  clearSessionDiagnostics,
  detectAcpAdapters,
  detectScienceSkills,
  detectTranslatorSidecar,
  exportDiagnosticLog,
  getDiagnosticsSummary,
  getWorkspaceSnapshot,
  importCustomMedia,
  installAcpAdapter,
  installScienceSkills,
  installTranslatorSidecar,
  isTauriRuntime,
  loadDemoData,
  parseIpcError,
  pickCustomMediaDialog,
  pickLocalZipDialog,
  pickSaveDiagnosticDialog,
  pickWorkspaceDirDialog,
  previewWorkspaceTarget,
  probeLocalGateways,
  probeTranslatorService,
  probeZoteroLocal,
  readCustomMediaBytes,
  runDoctor,
  savePreferences,
  saveSecretKey,
  subscribeSidecarProgress,
  switchWorkspace,
  undoOperation,
  upgradeWorkspaceV1ToV2,
} from "../ipc";
import { analyzeCustomImageColors, drawCustomSceneToCtx } from "../renderers/customTheme";
import { syncPreviewAscii } from "../renderers/livingAscii";
import { applyGlobalAppearanceVars } from "../renderers/themeManager";
import {
  CUSTOM_GRADIENT_PRESETS,
  getSystemPolarity,
  getThemePalette,
  THEME_TOKENS,
} from "../renderers/themeTokens";
import {
  applyWorkspaceSnapshot,
  getState,
  isAppearanceDirty,
  showToast,
  SVG_CHEVRON_SM,
  syncDraftFromApplied,
} from "../state/store";
import type { SettingsTab } from "../state/types";
import { openZoteroImportModal } from "./zoteroImportModal";
import {
  checkForAppUpdate,
  downloadAndInstallPendingUpdate,
  formatUpdaterProgressText,
  relaunchForUpdate,
} from "../updater";
import { escapeAttr, escapeHtml } from "../utils/html";
import { getBundledChangelogEntries, renderReleaseNotesHtml } from "../utils/releaseNotes";
import { renderProgressBarHtml } from "../utils/uiComponents";
import {
  alignModelToBucket,
  autoSyncActiveModels,
  bindModelAndEffortEvents,
  buildEffortSliderHtml,
  buildModelPickerHtml,
  getBucketModels,
  pushActiveAcpConfigOption,
  syncGatewayProbeToState,
} from "./agentControls";
import {
  backToSettingsOverview,
  formatPaperShortLabelById,
  getActiveAgentBucket,
  openOnboardingAt,
  openSettingsDetail,
  persistPreferencesSafe,
  refreshAgentConfigPopoverUi,
  returnToReadingFromStudio,
  selectFieldMode,
  toggleFollowSystemTheme,
  updateGlobalBadges,
} from "./navigation";

const SETTINGS_TAB_ORDER: SettingsTab[] = ["appearance", "ai", "connectors", "doctor", "about"];

let sidecarProgressSubscribed = false;

function getTranslatorSecretSlot(service: string): string | null {
  if (service === "deepseek") return "translator:deepseek";
  if (service === "openai") return "translator:openai";
  if (service === "deepl") return "translator:deepl";
  return null;
}

function renderSecretStatusPill(slot: string, idAttr: string): string {
  const s = getState();
  const hasSaved = Boolean((s.savedSecrets[slot] ?? "").trim());
  return `<span class="pill ${hasSaved ? "sage" : ""}" id="${idAttr}">${hasSaved ? "已本机加密保存" : "尚未保存"}</span>`;
}

async function persistEncryptedSecretSlot(
  slot: string,
  rawVal: string,
  rerenderStage: () => void,
  silent = false,
): Promise<void> {
  const trimmed = rawVal.trim();
  if (!trimmed) {
    if (!silent) showToast("请先输入 API Key 再保存");
    return;
  }
  try {
    const res = await saveSecretKey(slot, trimmed);
    const s = getState();
    s.savedSecrets[slot] = trimmed;
    s.secretCipherLabel = res.cipher_label;
    rerenderStage();
    if (!silent) showToast(res.message);
  } catch (err) {
    if (!silent) showToast(parseIpcError(err).message);
  }
}

async function clearEncryptedSecretSlot(
  slot: string,
  isAgent: boolean,
  rerenderStage: () => void,
): Promise<void> {
  try {
    const res = await clearSecretKey(slot);
    const s = getState();
    delete s.savedSecrets[slot];
    s.secretCipherLabel = res.cipher_label;
    if (isAgent) s.sessionCustomApiKey = "";
    else s.sessionTranslatorKey = "";
    rerenderStage();
    showToast(res.message);
  } catch (err) {
    showToast(parseIpcError(err).message);
  }
}

const TAB_LABELS: Record<SettingsTab, string> = {
  appearance: "外观与排版",
  ai: "Agent 接入与分类",
  connectors: "翻译与集成",
  doctor: "工作区体检",
  about: "关于",
};

export function syncSettingsNavThumb(animate = true): void {
  const nav = document.getElementById("settings-detail-nav");
  if (!nav) return;
  const thumb = nav.querySelector<HTMLElement>(".settings-nav-thumb");
  const activeBtn = nav.querySelector<HTMLElement>(".settings-nav-btn.active");
  if (!thumb || !activeBtn) {
    if (thumb) thumb.style.opacity = "0";
    return;
  }
  if (!animate) thumb.style.transition = "none";
  thumb.style.width = `${activeBtn.offsetWidth}px`;
  thumb.style.height = `${activeBtn.offsetHeight}px`;
  thumb.style.transform = `translate3d(${activeBtn.offsetLeft}px, ${activeBtn.offsetTop}px, 0)`;
  thumb.style.opacity = "1";
  if (!animate) {
    void thumb.offsetWidth;
    thumb.style.transition = "";
  }
}

export function patchSettingsTabContentInPlace(): boolean {
  const s = getState();
  if (s.fieldMode !== "settings" || s.settingsTab === null || s.search.trim().length > 0) {
    return false;
  }
  const nav = document.getElementById("settings-detail-nav");
  const content = document.getElementById("settings-content");
  if (!nav || !content || nav.offsetWidth === 0) return false;

  const hasReturnBtn = Boolean(
    document.querySelector('#field-stage-body [data-action="return-reading"]'),
  );
  if (Boolean(s.returnToReading) !== hasReturnBtn) return false;

  const activeBtn = nav.querySelector<HTMLElement>(".settings-nav-btn.active");
  const prevTab = (activeBtn?.getAttribute("data-settings-tab") || null) as SettingsTab | null;

  if (prevTab !== s.settingsTab) {
    nav.querySelectorAll(".settings-nav-btn[data-settings-tab]").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-settings-tab") === s.settingsTab);
    });
    syncSettingsNavThumb(true);
  }

  const chipSpan = document.querySelector("#field-mode-chips .mode-filter-chip span");
  if (chipSpan) chipSpan.textContent = `设置 · ${TAB_LABELS[s.settingsTab]}`;

  const existingPane = content.querySelector<HTMLElement>(":scope > .settings-tab-pane");
  if (prevTab === s.settingsTab && existingPane) {
    existingPane.innerHTML = buildSettingsTabBody(s.settingsTab);
  } else {
    const oldIdx = prevTab ? SETTINGS_TAB_ORDER.indexOf(prevTab) : 0;
    const newIdx = SETTINGS_TAB_ORDER.indexOf(s.settingsTab);
    const dir = newIdx >= oldIdx ? "forward" : "backward";
    content.innerHTML = `<div class="settings-tab-pane slide-${dir}">${buildSettingsTabBody(s.settingsTab)}</div>`;
  }

  if (s.settingsTab === "appearance") {
    refreshAppearancePreviewOnly();
  }
  return true;
}

export function refreshAppearancePreviewOnly(): void {
  const s = getState();
  const d = s.draftAppearance;
  const setTxt = (id: string, txt: string) => {
    const el = document.getElementById(id);
    if (el) el.textContent = txt;
  };
  const uiScale = (Math.max(12, Math.min(20, Math.round(d.ui_size || 14))) / 14).toFixed(4);
  setTxt("draft-opacity-label", `背景动态强度：${Math.round(d.bg_motion * 100)}%`);
  setTxt("draft-uisize-label", `界面字号：${d.ui_size} px（${Math.round((d.ui_size / 14) * 100)}%）`);
  setTxt("draft-leading-label", `正文行高：${d.read_leading.toFixed(2)}`);
  setTxt("custom-blur-label", `背景柔焦：${d.custom_theme.blur_px} px`);
  setTxt("custom-veil-label", `护眼薄纱浓度：${d.custom_theme.veil_opacity}%`);
  setTxt("custom-grain-label", `细腻颗粒噪点：${d.custom_theme.grain}%`);

  const stage = document.getElementById("appearance-preview-stage");
  if (stage) {
    stage.style.setProperty("--ui-scale", uiScale);
  }
  const excerpt = document.getElementById("preview-paper-excerpt");
  if (excerpt) {
    excerpt.style.fontSize = `${d.ui_size}px`;
    excerpt.style.lineHeight = String(d.read_leading);
  }
  document
    .querySelectorAll<HTMLButtonElement>('[data-action="draft-ui-size-preset"]')
    .forEach((btn) => {
      btn.classList.toggle("primary", Number(btn.dataset.val) === d.ui_size);
    });
  const dirty = isAppearanceDirty();
  const pill = document.getElementById("appearance-dirty-pill");
  if (pill) {
    pill.textContent = dirty ? "尚未应用" : "已同步";
    pill.className = `pill ${dirty ? "accent" : "sage"}`;
  }
  setTxt("appearance-apply-hint", dirty ? "预览尚未应用到全局" : "已同步到全局");
  const applyBtn = document.getElementById("appearance-apply-btn") as HTMLButtonElement | null;
  if (applyBtn) {
    applyBtn.disabled = !dirty;
    applyBtn.style.opacity = dirty ? "1" : "0.45";
    applyBtn.style.cursor = dirty ? "pointer" : "not-allowed";
  }
  const resetBtn = document.getElementById("appearance-reset-btn") as HTMLButtonElement | null;
  if (resetBtn) {
    resetBtn.disabled = !dirty;
    resetBtn.style.opacity = dirty ? "1" : "0.45";
    resetBtn.style.cursor = dirty ? "pointer" : "not-allowed";
  }
  if (d.visual_theme === "custom") {
    const cv = document.getElementById("preview-ascii-canvas") as HTMLCanvasElement | null;
    if (cv) {
      drawCustomSceneToCtx(cv, d.custom_theme, d.theme, performance.now(), true);
    }
  } else {
    syncPreviewAscii();
  }
}

export function buildSettingsFieldHtml(): string {
  const s = getState();
  const q = s.search.trim().toLowerCase();

  if (s.settingsTab === null || q) {
    const groups: Array<{
      title: string;
      tab: SettingsTab;
      items: Array<{ title: string; desc: string; targetTab?: SettingsTab; isOnboarding?: boolean }>;
    }> = [
      {
        title: "外观与主题",
        tab: "appearance",
        items: [
          { title: "明暗极性与全局主题", desc: "草地 / 暖纸 / ASCII / 流光渐变 / 自定义" },
          { title: "动态背景强度", desc: "画布动画强度与预览控制" },
          { title: "字体与排版", desc: "内置 Variable 字体族 + 字号与行高" },
        ],
      },
      {
        title: "Agent 与分类",
        tab: "ai",
        items: [
          { title: "ACP 协议接入", desc: "DSH / Claude Code / Codex CLI" },
          { title: "本地与自定义 API", desc: "Ollama 地址、思考强度与权限档位" },
          { title: "防碎片化阈值", desc: "统一分类规划与人工确认边界" },
        ],
      },
      {
        title: "翻译与可选集成",
        tab: "connectors",
        items: [
          { title: "内置双语翻译引擎", desc: "独立 Sidecar 预留接口，支持本地或在线模型" },
          { title: "Zotero 10 只读连接（可选）", desc: "默认关闭；按需通过 127.0.0.1 只读核对" },
          { title: "Obsidian 导出目录", desc: "派生笔记目录与外发白名单约束" },
        ],
      },
      {
        title: "工作区与关于",
        tab: "doctor",
        items: [
          { title: "存储体检与迁移", desc: "SQLite WAL + FTS5 + v1 备份升级至 v2" },
          { title: "窗口关闭与系统托盘", desc: "默认点击关闭直接退出；可按需开启托盘驻留与渐进休眠", targetTab: "about" },
          { title: "关于与开源致谢", desc: "版本号、应用内更新、字体许可与数据边界", targetTab: "about" },
          { title: "使用引导", desc: "重新查看五步使用引导", isOnboarding: true },
        ],
      },
    ];

    const visibleGroups = groups
      .map((g) => ({
        ...g,
        items: q
          ? g.items.filter((it) => `${g.title} ${it.title} ${it.desc}`.toLowerCase().includes(q))
          : g.items,
      }))
      .filter((g) => g.items.length > 0);

    return `
      <div class="field-toolbar">
        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
          ${s.returnToReading ? `<button type="button" class="btn sm primary" data-action="return-reading">← 返回文献 (${escapeHtml(formatPaperShortLabelById(s.returnToReading.paperId, 16))})</button>` : ""}
          <span style="font-size:calc(12.5px * var(--ui-scale, 1)); color:var(--ink-muted);">共 ${visibleGroups.length} 类设置</span>
        </div>
        <button type="button" class="btn sm ghost" data-action="goto-home">回到主页</button>
      </div>
      ${
        visibleGroups.length === 0
          ? `<div class="card" style="text-align:center; padding:28px; color:var(--ink-muted);">未找到匹配的设置项</div>`
          : `<div class="settings-overview-grid">
              ${visibleGroups
                .map(
                  (g) => `
                <div class="overview-card">
                  <div class="overview-card-head">
                    <span>${g.title}</span>
                    <span class="tab-badge">${g.items.length}</span>
                  </div>
                  ${g.items
                    .map(
                      (it) => `
                    <button type="button" class="overview-item" data-action="${it.isOnboarding ? "open-onboarding" : "open-tab"}" data-tab="${it.targetTab ?? g.tab}">
                      <div style="min-width:0;">
                        <div style="font-size:calc(13px * var(--ui-scale, 1)); font-weight:500;">${it.title}</div>
                        <div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px;">${it.desc}</div>
                      </div>
                      ${SVG_CHEVRON_SM}
                    </button>`,
                    )
                    .join("")}
                </div>`,
                )
                .join("")}
            </div>`
      }
    `;
  }

  return `
    <div class="field-toolbar settings-detail-toolbar">
      <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
        ${s.returnToReading ? `<button type="button" class="btn sm primary" data-action="return-reading">← 返回文献 (${escapeHtml(formatPaperShortLabelById(s.returnToReading.paperId, 16))})</button>` : ""}
        <button type="button" class="btn sm ghost" data-action="back-overview">← 全部设置</button>
      </div>
      <nav class="settings-nav" id="settings-detail-nav" role="tablist" aria-label="设置分类">
        <span class="settings-nav-thumb" aria-hidden="true"></span>
        ${SETTINGS_TAB_ORDER.map(
          (k) =>
            `<button type="button" class="settings-nav-btn ${s.settingsTab === k ? "active" : ""}" data-action="switch-tab" data-settings-tab="${k}">${TAB_LABELS[k]}</button>`,
        ).join("")}
      </nav>
      <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
        <button type="button" class="btn sm ghost" data-action="goto-home">回到主页</button>
      </div>
    </div>
    <div class="settings-detail-layout">
      <div class="settings-content" id="settings-content">
        <div class="settings-tab-pane">${buildSettingsTabBody(s.settingsTab)}</div>
      </div>
    </div>
  `;
}

function buildSettingsTabBody(tab: SettingsTab): string {
  const s = getState();

  if (tab === "appearance") {
    const d = s.draftAppearance;
    const pal = getThemePalette(d.visual_theme, d.theme, d.custom_theme);
    const fallback = d.latin_font === "Geist" && d.cjk_font === "Noto Sans SC" ? "sans-serif" : "serif";
    const previewFont = `"${d.latin_font}", "${d.cjk_font}", ${fallback}`;
    const dirty = isAppearanceDirty();
    const hasAnimPreview = d.visual_theme !== "paper";
    const previewBarBg = hasAnimPreview ? `color-mix(in srgb, ${pal.paper} 88%, transparent)` : pal.paper;
    const previewCardBg =
      d.theme === "dark" && d.pdf_warm_paper_in_dark
        ? "#f7f4ec"
        : hasAnimPreview
          ? `color-mix(in srgb, ${pal.sheet} 92%, transparent)`
          : pal.sheet;
    const previewSheetInk = d.theme === "dark" && d.pdf_warm_paper_in_dark ? "#1c1917" : pal.sheetInk;
    const previewFrost = hasAnimPreview ? " backdrop-filter:blur(8px);" : "";
    const ct = d.custom_theme;

    return `
      <div class="appearance-split">
        <div class="appearance-controls-col">
          <div class="card">
            <div style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">全局主题与自定义视觉</div>
            <div class="setting-row">
              <div>
                <div class="setting-label">跟随系统明暗</div>
                <div class="setting-desc">${d.follow_system_theme ? `当前跟随系统（${getSystemPolarity() === "dark" ? "暗夜" : "日间"}）` : "开启后自动匹配系统浅色或暗色主题"}</div>
              </div>
              <button type="button" class="switch ${d.follow_system_theme ? "on" : ""}" role="switch" aria-checked="${d.follow_system_theme}" aria-label="跟随系统明暗" id="settings-follow-sys-switch" data-action="draft-follow-sys"></button>
            </div>
            ${
              d.follow_system_theme
                ? ""
                : `<div class="setting-row">
                    <div class="setting-label">明暗极性</div>
                    <div style="display:flex; gap:6px;">
                      <button type="button" class="btn sm ${d.theme === "light" ? "primary" : ""}" data-action="draft-pol" data-val="light">日间</button>
                      <button type="button" class="btn sm ${d.theme === "dark" ? "primary" : ""}" data-action="draft-pol" data-val="dark">暗夜</button>
                    </div>
                  </div>`
            }
            <div class="setting-row" style="flex-direction:column; align-items:stretch; gap:8px;">
              <div class="setting-label">全局视觉主题</div>
              <div class="ascii-slot-grid">
                ${(
                  [
                    ["meadow", "晴日草地 / 月下草坡", "草坡割字 RLA 与日光/暗夜彩铅配色", false],
                    ["paper", "静默暖纸", "无背景动画，暖陶土纸面配色", false],
                    ["ascii-grass", "草丝微风 · Living-ASCII（默认）", "摆动草丝与转角字符画（日/夜）", true],
                    ["ascii-ocean", "潮涌海洋 · Living-ASCII", "Gerstner 涌浪、浪花碎沫与字符海面（日/夜）", false],
                    ["ascii-koi", "墨池游鲤 · Living-ASCII", "像素格网池塘与游鲤动态（日/夜）", false],
                    ["grad-blue-leak", "沧蓝漏光 · 流光渐变", "水平微棱横纹、深海明暗与右侧柔光漏光（日/夜）", true],
                    ["grad-fractal-glass", "棱镜玻璃 · 流光渐变", "竖向棱镜折射条纹与冰蓝紫罗兰光穹（日/夜）", false],
                    ["grad-amber-satin", "暮色琥珀 · 流光渐变", "暖琥珀地平线光晕、丝绒明暗与胶片颗粒（日/夜）", false],
                    ["custom", "+ 自定义视觉主题", "导入本地图片或视频，或使用多点网格渐变与光学滤镜", true],
                  ] as const
                )
                  .map(
                    ([k, t, desc, feat]) => `
                  <button type="button" class="radio-card ${feat ? "featured " : ""}${d.visual_theme === k ? "active" : ""}" data-action="draft-vtheme" data-val="${k}">
                    <span style="font-size:calc(13px * var(--ui-scale, 1)); font-weight:600;">${t}</span>
                    <span style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted);">${desc}</span>
                  </button>`,
                  )
                  .join("")}
              </div>
              ${
                d.visual_theme === "custom"
                  ? `<div class="dynamic-subpanel custom-theme-panel" style="margin-top:8px;">
                      <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;">
                        <span style="font-size:calc(12.5px * var(--ui-scale, 1)); font-weight:600;">自定义视觉工作台</span>
                        <span class="pill sage">${ct.media_type === "gradient" ? `流光网格 · ${CUSTOM_GRADIENT_PRESETS[ct.gradient_preset]?.label ?? ""}` : `本地${ct.media_type === "video" ? "视频" : "图片"} · ${escapeHtml(ct.media_name || "已载入")}`}</span>
                      </div>
                      <div class="form-field">
                        <label class="form-label">背景源（本地图片 / MP4 / WebM 或预设流光网格）</label>
                        <div style="display:flex; gap:6px; flex-wrap:wrap; align-items:center;">
                          ${
                            isTauriRuntime()
                              ? `<button type="button" class="btn sm primary" id="custom-media-pick-btn" data-action="pick-custom-media">导入本地图片/视频</button>`
                              : `<label class="btn sm primary" style="cursor:pointer;">导入本地图片/视频<input type="file" id="custom-theme-file-input" accept="image/*,video/mp4,video/webm" style="display:none;" data-action="upload-custom-file" /></label>`
                          }
                          ${Object.entries(CUSTOM_GRADIENT_PRESETS)
                            .map(
                              ([pk, pv]) =>
                                `<button type="button" class="btn sm ${ct.media_type === "gradient" && ct.gradient_preset === pk ? "primary" : ""}" data-action="custom-preset" data-val="${pk}">${pv.label}</button>`,
                            )
                            .join("")}
                          ${ct.media_type !== "gradient" ? `<button type="button" class="btn sm" data-action="custom-restore-gradient">恢复渐变</button>` : ""}
                        </div>
                      </div>
                      <div class="setting-row" style="padding:4px 0;">
                        <div class="setting-label" style="font-size:calc(12.5px * var(--ui-scale, 1));">背景渲染滤镜</div>
                        <div style="display:flex; gap:6px; flex-wrap:wrap;">
                          ${(
                            [
                              ["veil", "原图静谧薄纱"],
                              ["ribbed", "光学漏光横纹"],
                              ["fractal", "分形玻璃竖纹"],
                              ["ascii", "Living-ASCII 字符矩阵"],
                              ["crayon", "冷压彩铅纸纹"],
                            ] as const
                          )
                            .map(
                              ([mk, ml]) =>
                                `<button type="button" class="btn sm ${ct.filter_mode === mk ? "primary" : ""}" data-action="custom-filter" data-val="${mk}">${ml}</button>`,
                            )
                            .join("")}
                        </div>
                      </div>
                      <div class="setting-row" style="padding:4px 0; flex-wrap:wrap; gap:8px;">
                        <div class="setting-label" style="font-size:calc(12.5px * var(--ui-scale, 1));">全局强调色</div>
                        <div class="custom-swatch-row" style="flex-wrap:wrap;">
                          ${["#0d6e9e", "#3c4fc9", "#b55d35", "#4c8233", "#c93818", "#7b52ab", "#8c6d2c"]
                            .map(
                              (hex) =>
                                `<button type="button" class="custom-swatch-btn ${ct.accent_hex.toLowerCase() === hex ? "active" : ""}" style="background:${hex};" data-action="custom-accent" data-val="${hex}"></button>`,
                            )
                            .join("")}
                          <input type="color" value="${escapeAttr(ct.accent_hex)}" data-action="custom-accent-picker" title="自选任意十六进制强调色" style="width:28px; height:24px; border-radius:6px; cursor:pointer;" />
                        </div>
                      </div>
                      <div class="form-grid-2" style="grid-template-columns: repeat(3, minmax(0, 1fr));">
                        <div class="form-field">
                          <label class="form-label" id="custom-blur-label">背景柔焦：${ct.blur_px} px</label>
                          <input type="range" min="0" max="24" step="1" value="${ct.blur_px}" data-action="draft-custom-blur" />
                        </div>
                        <div class="form-field">
                          <label class="form-label" id="custom-veil-label">护眼薄纱浓度：${ct.veil_opacity}%</label>
                          <input type="range" min="5" max="85" step="1" value="${ct.veil_opacity}" data-action="draft-custom-veil" />
                        </div>
                        <div class="form-field">
                          <label class="form-label" id="custom-grain-label">细腻颗粒噪点：${ct.grain}%</label>
                          <input type="range" min="0" max="100" step="1" value="${ct.grain}" data-action="draft-custom-grain" />
                        </div>
                      </div>
                      <div style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-muted); line-height:1.45;">
                        导入的本地图片或 MP4/WebM 以 SHA-256 副本保存在本机工作区 media 目录，不上传云端。
                      </div>
                    </div>`
                  : ""
              }
            </div>
            <div class="setting-row">
              <div class="setting-label" id="draft-opacity-label">背景动态强度：${Math.round(d.bg_motion * 100)}%</div>
              <input type="range" min="0.06" max="0.44" step="0.02" value="${d.bg_motion}" data-action="draft-bg-motion" />
            </div>
            <div class="setting-row">
              <div class="setting-label">暗夜模式下保持 PDF 白纸底色</div>
              <button type="button" class="switch ${d.pdf_warm_paper_in_dark ? "on" : ""}" role="switch" aria-checked="${d.pdf_warm_paper_in_dark}" aria-label="暗夜模式下保持 PDF 白纸底色" data-action="draft-pdf-warm-paper"></button>
            </div>
          </div>

          <div class="card">
            <div style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">排版字体栈</div>
            <div class="setting-row">
              <div class="setting-label">西文字体</div>
              <div style="display:flex; gap:6px; flex-wrap:wrap;">
                ${(["Source Serif 4", "Geist", "JetBrains Mono"] as const)
                  .map(
                    (f) =>
                      `<button type="button" class="btn sm ${d.latin_font === f ? "primary" : ""}" data-action="draft-latin-font" data-val="${f}">${f}</button>`,
                  )
                  .join("")}
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-label">中文字体</div>
              <div style="display:flex; gap:6px;">
                <button type="button" class="btn sm ${d.cjk_font === "Noto Serif SC" ? "primary" : ""}" data-action="draft-cjk-font" data-val="Noto Serif SC">思源宋体</button>
                <button type="button" class="btn sm ${d.cjk_font === "Noto Sans SC" ? "primary" : ""}" data-action="draft-cjk-font" data-val="Noto Sans SC">思源黑体</button>
              </div>
            </div>
            <div class="setting-row" style="flex-direction:column; align-items:stretch; gap:8px;">
              <div style="display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap;">
                <div class="setting-label" id="draft-uisize-label">界面字号：${d.ui_size} px（${Math.round((d.ui_size / 14) * 100)}%）</div>
                <input type="range" min="12" max="20" step="1" value="${d.ui_size}" data-action="draft-ui-size" />
              </div>
              <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;">
                <div style="display:flex; gap:6px; flex-wrap:wrap;">
                  ${(
                    [
                      [12, "紧凑 12"],
                      [14, "标准 14"],
                      [16, "舒适 16"],
                      [18, "大字 18"],
                      [20, "特大 20"],
                    ] as const
                  )
                    .map(
                      ([sz, label]) =>
                        `<button type="button" class="btn sm ${d.ui_size === sz ? "primary" : ""}" data-action="draft-ui-size-preset" data-val="${sz}">${label}</button>`,
                    )
                    .join("")}
                </div>
                <span class="setting-desc" style="margin-top:0;">快捷键：Cmd/Ctrl + / - / 0</span>
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-label" id="draft-leading-label">正文行高：${d.read_leading.toFixed(2)}</div>
              <input type="range" min="1.45" max="1.95" step="0.05" value="${d.read_leading}" data-action="draft-leading" />
            </div>
            <div class="setting-row">
              <div class="setting-label">中西文混排自动留白</div>
              <button type="button" class="switch ${d.pangu_spacing ? "on" : ""}" role="switch" aria-checked="${d.pangu_spacing}" aria-label="中西文混排自动留白" data-action="draft-pangu"></button>
            </div>
          </div>
        </div>

        <div class="appearance-preview-col">
          <div class="card">
            <div class="card-head">
              <span style="font-size:calc(13.5px * var(--ui-scale, 1)); font-weight:600;">效果预览</span>
              <span class="pill ${dirty ? "accent" : "sage"}" id="appearance-dirty-pill">${dirty ? "尚未应用" : "已同步"}</span>
            </div>
            <div class="appearance-preview-stage" id="appearance-preview-stage" style="--ui-scale:${(Math.max(12, Math.min(20, Math.round(d.ui_size || 14))) / 14).toFixed(4)}; background:${pal.canvas}; border-color:${pal.border}; color:${pal.ink}; font-family:${escapeAttr(previewFont)};${hasAnimPreview ? " padding-top:76px;" : ""}">
              <canvas id="preview-ascii-canvas" class="preview-ascii-canvas" aria-hidden="true"></canvas>
              <div class="preview-foreground">
                <div class="preview-mini-bar" style="background:${previewBarBg}; border:1px solid ${pal.border};${previewFrost}; flex-wrap:wrap; gap:6px;">
                  <div style="display:flex; align-items:center; gap:8px; flex-shrink:0;">
                    <strong style="letter-spacing:0.14em; font-size:calc(14px * var(--ui-scale, 1)); white-space:nowrap;">RLA</strong>
                    <span style="font-size:calc(11.5px * var(--ui-scale, 1)); padding:2px 8px; border-radius:999px; background:${pal.tabBg}; color:${pal.tabFg}; white-space:nowrap;">文献库</span>
                  </div>
                  <div style="display:flex; align-items:center; gap:6px; flex-shrink:0;">
                    <span style="font-size:calc(11px * var(--ui-scale, 1)); color:${pal.inkMuted}; white-space:nowrap;">${escapeHtml(THEME_TOKENS[d.visual_theme]?.label ?? d.visual_theme)} · ${d.theme === "dark" ? "暗夜" : "日间"}</span>
                    <span style="font-size:calc(11.5px * var(--ui-scale, 1)); padding:3px 9px; border-radius:7px; background:${pal.btnBg}; color:${pal.btnFg}; font-weight:500; white-space:nowrap;">主按钮</span>
                  </div>
                </div>
                <div class="preview-mini-paper" style="background:${previewCardBg}; color:${previewSheetInk}; border:1px solid ${pal.border};${previewFrost}">
                  <div style="font-size:calc(11px * var(--ui-scale, 1)); color:${pal.inkMuted}; margin-bottom:4px; font-family:var(--font-mono);">${escapeHtml(d.latin_font)} + ${escapeHtml(d.cjk_font)}</div>
                  <div id="preview-paper-excerpt" style="font-size:${d.ui_size}px; line-height:${d.read_leading};">
                    Dynamic axial coordination modulates single-atom Ni-N<sub>4</sub> catalysis — 动态轴向配体调控单原子 Ni-N<sub>4</sub> 位点在 -0.68 V vs. RHE 下的吸附能垒。
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div class="apply-bar">
            <span id="appearance-apply-hint" style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted);">${dirty ? "预览尚未应用到全局" : "已同步到全局"}</span>
            <div style="display:flex; gap:8px;">
              <button type="button" class="btn sm" id="appearance-reset-btn" ${dirty ? "" : 'disabled style="opacity:0.45; cursor:not-allowed;"'} data-action="appearance-reset">重置</button>
              <button type="button" class="btn sm primary" id="appearance-apply-btn" ${dirty ? "" : 'disabled style="opacity:0.45; cursor:not-allowed;"'} data-action="appearance-apply">应用到全局</button>
            </div>
          </div>
        </div>
      </div>
    `;
  }

  if (tab === "ai") {
    const ag = s.preferences.agent_config;
    const activeBucket = getActiveAgentBucket();
    let subForm = "";
    if (ag.mode === "gateway") {
      const gwItems = s.gatewayProbe?.gateways ?? [];
      const viaLabel = (via: string, port: number) =>
        via === "process_socket"
          ? `进程监听 :${port}`
          : via === "config_file"
            ? `配置文件 :${port}`
            : via === "saved"
              ? `已保存 :${port}`
              : `端口探测 :${port}`;
      subForm = `
        <div class="dynamic-subpanel">
          <div class="setting-row" style="padding-top:0;">
            <div>
              <div class="setting-label">动态探测本机网关（Magpie / CC Switch / Ollama 等）</div>
              <div class="setting-desc">通过系统监听端口与只读配置自动发现真实端口（不读取任何密钥文件）</div>
            </div>
            <button type="button" class="btn sm primary" ${s.probingGateways ? "disabled" : ""} data-action="ai-probe-gateways">${s.probingGateways ? "探测中…" : "探测本机网关"}</button>
          </div>
          ${
            s.gatewayProbe?.message
              ? `<div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted);">${escapeHtml(s.gatewayProbe.message)}</div>`
              : ""
          }
          ${
            gwItems.length > 0
              ? `<div class="gateway-list">
                  ${gwItems
                    .map((g) => {
                      const isCur =
                        ag.gateway_base_url.trim().replace(/\/$/, "") ===
                        g.base_url.trim().replace(/\/$/, "");
                      return `
                        <div class="gateway-card${isCur ? " active" : ""}">
                          <div style="min-width:0; display:flex; flex-direction:column; gap:3px;">
                            <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                              <strong style="font-size:calc(12.5px * var(--ui-scale, 1));">${escapeHtml(g.label)}</strong>
                              <span class="pill ${g.running ? "sage" : ""}">${g.running ? (g.requires_auth ? "在线 · 需 Token" : "运行中") : "未响应"}</span>
                              <span class="pill">${escapeHtml(viaLabel(g.detected_via, g.port))}</span>
                              ${g.latency_ms !== null ? `<span class="pill">${g.latency_ms}ms</span>` : ""}
                              ${g.model_count > 0 ? `<span class="pill">${g.model_count} 模型</span>` : ""}
                            </div>
                            <div style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-muted); font-family:var(--font-mono);">${escapeHtml(g.base_url)} · ${escapeHtml(g.protocol)}</div>
                          </div>
                          <button type="button" class="btn sm ${isCur ? "" : "primary"}" data-action="ai-select-gateway" data-gw-id="${escapeAttr(g.id)}">${isCur ? "当前使用" : "一键选用"}</button>
                        </div>`;
                    })
                    .join("")}
                </div>`
              : ""
          }
          <div class="setting-row">
            <div class="setting-label">网关协议</div>
            <div style="display:flex; gap:6px; flex-wrap:wrap;">
              ${(
                [
                  ["openai", "OpenAI 兼容"],
                  ["anthropic", "Anthropic 兼容"],
                  ["ollama", "Ollama"],
                ] as const
              )
                .map(
                  ([k, lbl]) =>
                    `<button type="button" class="btn sm ${ag.gateway_protocol === k ? "primary" : ""}" data-action="ai-gateway-protocol" data-val="${k}">${lbl}</button>`,
                )
                .join("")}
            </div>
          </div>
          <div class="form-grid-2">
            <div class="form-field">
              <label class="form-label">网关 Base URL</label>
              <input type="text" class="field-input" spellcheck="false" placeholder="http://127.0.0.1:3425/v1" value="${escapeAttr(ag.gateway_base_url)}" data-action="ai-gateway-url" />
            </div>
            <div class="form-field">
              <label class="form-label">伴读主模型</label>
              ${buildModelPickerHtml({
                bucket: activeBucket,
                selectedId: ag.gateway_model || "gpt-4.1-mini",
                targetField: "agent",
              })}
            </div>
          </div>
          <div class="form-field">
            <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; margin-bottom:4px;">
              <label class="form-label" style="margin:0;">可选：论文整理专用模型（留空则复用主模型）</label>
              ${ag.triage_model ? `<button type="button" class="btn sm ghost" data-action="ai-triage-model-clear">清空（复用主模型）</button>` : ""}
            </div>
            <input type="text" class="field-input" list="gateway-models-datalist" spellcheck="false" placeholder="例如 gpt-4.1-mini / deepseek-chat（留空自动复用伴读主模型）" value="${escapeAttr(ag.triage_model)}" data-action="ai-triage-model" />
            <datalist id="gateway-models-datalist">
              ${getBucketModels(activeBucket)
                .map((m) => `<option value="${escapeAttr(m.id)}"></option>`)
                .join("")}
            </datalist>
          </div>
          <div class="form-field">
            <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; margin-bottom:4px;">
              <label class="form-label" style="margin:0;">可选：本地网关 Token（无鉴权可留空，本机加密保存）</label>
              ${renderSecretStatusPill("agent:gateway", "gateway-secret-status-pill")}
            </div>
            <div class="secret-wrap">
              <input type="${s.showGatewayToken ? "text" : "password"}" class="field-input" spellcheck="false" placeholder="留空表示免鉴权本地网关" value="${escapeAttr(s.sessionGatewayToken)}" data-action="ai-gateway-token" />
              <button type="button" class="btn sm ghost" data-action="ai-toggle-gateway-token">${s.showGatewayToken ? "隐藏" : "显示"}</button>
              <button type="button" class="btn sm" data-action="save-gateway-token">加密保存</button>
              ${s.savedSecrets["agent:gateway"] ? `<button type="button" class="btn sm ghost" data-action="clear-gateway-token">清除</button>` : ""}
            </div>
          </div>
          <div class="kv-grid-2" style="padding-top:4px;">
            <div class="kv-cell">
              <span class="kv-label">伴读 PDF 策略</span>
              <span class="kv-val">≤100k 字符全文稳定前缀缓存 · 超长文智能选页 + 可选页图</span>
            </div>
            <div class="kv-cell">
              <span class="kv-label">严格本地留存</span>
              <span class="kv-val">手写笔记（始终禁止外发）</span>
            </div>
          </div>
        </div>`;
    } else if (ag.mode === "acp") {
      subForm = `
        <div class="dynamic-subpanel">
          <div class="setting-row" style="padding-top:0;">
            <div class="setting-label">ACP 代理端预设</div>
            <div style="display:flex; gap:6px; flex-wrap:wrap;">
              ${(
                [
                  ["dsh", "DSH", "dsh --profile acp"],
                  ["claude", "Claude Code", "npx -y @agentclientprotocol/claude-agent-acp"],
                  ["codex", "Codex CLI", "npx -y @agentclientprotocol/codex-acp"],
                  ["gemini", "Gemini CLI", "gemini --experimental-acp"],
                  ["custom", "自定义命令", "custom-agent --acp"],
                ] as const
              )
                .map(
                  ([k, lbl, cmd]) =>
                    `<button type="button" class="btn sm ${ag.acp_agent === k ? "primary" : ""}" data-action="ai-acp-agent" data-val="${k}" data-cmd="${cmd}">${lbl}</button>`,
                )
                .join("")}
            </div>
          </div>
          <div class="form-grid-2">
            <div class="form-field">
              <label class="form-label">stdio 启动命令</label>
              <input type="text" class="field-input" spellcheck="false" value="${escapeAttr(ag.acp_command)}" data-action="ai-acp-command" />
            </div>
            <div class="form-field">
              <label class="form-label">Agent 提供模型（ACP 会话列表）</label>
              ${buildModelPickerHtml({
                bucket: `acp:${ag.acp_agent}`,
                selectedId: ag.acp_model,
                targetField: "agent",
              })}
            </div>
          </div>
          <div class="setting-row">
            <div>
              <div class="setting-label">RLA 本地 MCP Server</div>
              <div class="setting-desc">供外部 Lody / Claude / Codex 反调只读文献工具</div>
            </div>
            <button type="button" class="switch ${ag.mcp_server_enabled ? "on" : ""}" role="switch" aria-checked="${ag.mcp_server_enabled}" aria-label="RLA 本地 MCP Server" data-action="ai-mcp-toggle"></button>
          </div>
          <div style="display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap;">
            <div style="display:flex; flex-direction:column; gap:2px; min-width:0;">
              <span style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-faint);">只读工具列表 (${ag.mcp_server_enabled ? "已开启" : "已停用"})</span>
              <span class="inline-mono-list">search_library · get_highlights · get_paper_text · propose_categories</span>
            </div>
            <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
              <span class="pill ${s.acpSessionStatus?.active ? "sage" : ""}">
                ${
                  s.acpSessionStatus?.active
                    ? `常驻会话 · ${escapeHtml(s.acpSessionStatus.agent_name || "ACP")} · ${s.acpSessionStatus.turn_count} 轮`
                    : "尚未握手"
                }
              </span>
              ${s.testStatusAgent ? `<span class="pill ${s.testStatusAgent.includes("就绪") || s.testStatusAgent.includes("连通") ? "sage" : ""}">${escapeHtml(s.testStatusAgent)}</span>` : ""}
              <button type="button" class="btn sm ghost" id="acp-reset-session-btn" data-action="reset-acp-session" ${s.acpSessionStatus?.active ? "" : 'disabled style="opacity:0.45;"'}>重置常驻会话</button>
              <button type="button" class="btn sm" data-action="test-acp-handshake">测试 ACP 握手与模型列表</button>
            </div>
          </div>
          ${
            (s.acpSessionStatus?.config_options?.length ?? 0) > 0
              ? `<div class="kv-inline-strip" style="margin-top:4px;">
                  ${(s.acpSessionStatus?.config_options ?? [])
                    .map(
                      (opt) =>
                        `<span>${escapeHtml(opt.name || opt.id)}: <strong style="color:var(--ink); font-family:var(--font-mono); font-size:calc(11px * var(--ui-scale, 1));">${escapeHtml(opt.current_value || "默认")}</strong></span>`,
                    )
                    .join("")}
                </div>`
              : ""
          }
          <div id="acp-adapters-panel" style="margin-top:6px; padding-top:10px; border-top:1px solid color-mix(in srgb, var(--border) 72%, transparent); display:flex; flex-direction:column; gap:0;">
            <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; margin-bottom:6px;">
              <span class="form-label" style="margin:0;">应用托管 ACP 适配器（安装后直连本地入口，免每次 npx 联网拉包）</span>
              <button type="button" class="btn sm ghost" data-action="refresh-acp-adapters">刷新适配器状态</button>
            </div>
            ${(s.acpAdapters.length
              ? s.acpAdapters
              : [
                  { id: "dsh", label: "DSH", package_name: "@deepseek-ai/dsh", preset_command: "dsh --profile acp", installed_managed: false, installed_version: null, managed_path: null, system_path: null, host_cli_available: false, npm_available: true, status_text: "点击「刷新适配器状态」探测本机状态" },
                  { id: "claude", label: "Claude Code", package_name: "@agentclientprotocol/claude-agent-acp", preset_command: "npx -y @agentclientprotocol/claude-agent-acp", installed_managed: false, installed_version: null, managed_path: null, system_path: null, host_cli_available: false, npm_available: true, status_text: "点击「刷新适配器状态」探测本机状态" },
                  { id: "codex", label: "Codex CLI", package_name: "@agentclientprotocol/codex-acp", preset_command: "npx -y @agentclientprotocol/codex-acp", installed_managed: false, installed_version: null, managed_path: null, system_path: null, host_cli_available: false, npm_available: true, status_text: "点击「刷新适配器状态」探测本机状态" },
                  { id: "gemini", label: "Gemini CLI", package_name: "@google/gemini-cli", preset_command: "gemini --experimental-acp", installed_managed: false, installed_version: null, managed_path: null, system_path: null, host_cli_available: false, npm_available: true, status_text: "点击「刷新适配器状态」探测本机状态" },
                ]
            )
              .map((ad) => {
                const isBusy = Boolean(s.installingAcpAdapterId);
                const isThisBusy = s.installingAcpAdapterId === ad.id;
                return `
                  <div class="acp-adapter-row" data-adapter-row="${escapeAttr(ad.id)}">
                    <div class="acp-adapter-meta">
                      <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                        <span style="font-size:calc(12.5px * var(--ui-scale, 1)); font-weight:600;">${escapeHtml(ad.label)}</span>
                        <code style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-muted);">${escapeHtml(ad.package_name)}</code>
                        ${ad.installed_managed ? `<span class="pill sage">已托管${ad.installed_version ? ` v${escapeHtml(ad.installed_version)}` : ""}</span>` : ad.system_path ? `<span class="pill sage">系统 PATH</span>` : `<span class="pill">未托管</span>`}
                      </div>
                      <div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted);">${escapeHtml(ad.status_text)}</div>
                    </div>
                    <button type="button" class="btn sm ${ad.installed_managed ? "ghost" : "primary"}" ${isBusy ? "disabled" : ""} data-action="install-acp-adapter" data-adapter-id="${escapeAttr(ad.id)}">
                      ${isThisBusy ? "安装中…" : ad.installed_managed ? "重新安装" : "安装到应用"}
                    </button>
                  </div>`;
              })
              .join("")}
          </div>
          ${
            s.acpLiveProbe && !s.acpLiveProbe.available && s.acpLiveProbe.stderr_excerpt
              ? `<div class="callout-soft" style="margin-top:6px; font-size:calc(11.5px * var(--ui-scale, 1)); font-family:var(--font-mono); white-space:pre-wrap;">${escapeHtml(s.acpLiveProbe.stderr_excerpt)}</div>`
              : ""
          }
          <div id="science-skills-panel" class="science-skills-panel">
            <div class="science-skills-head">
              <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                <span class="form-label" style="margin:0;">科研技能包（Google DeepMind Science Skills）</span>
                <span class="pill ${s.scienceSkillsStatus?.installed ? "sage" : ""}">
                  ${
                    s.scienceSkillsStatus?.installed
                      ? `已安装${s.scienceSkillsStatus.version ? ` v${escapeHtml(s.scienceSkillsStatus.version)}` : ""} · ${s.scienceSkillsStatus.skill_count} 项`
                      : "未安装"
                  }
                </span>
                <span class="pill ${s.scienceSkillsStatus?.uv_available ? "sage" : ""}">
                  ${s.scienceSkillsStatus?.uv_available ? "uv 就绪" : "未检测到 uv"}
                </span>
              </div>
              <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                <button type="button" class="btn sm ghost" data-action="refresh-science-skills">刷新状态</button>
                <button type="button" class="btn sm ${s.scienceSkillsStatus?.installed ? "ghost" : "primary"}" id="install-science-skills-btn" ${s.installingScienceSkills ? "disabled" : ""} data-action="install-science-skills">
                  ${s.installingScienceSkills ? "同步中…" : s.scienceSkillsStatus?.installed ? "检查更新" : "安装技能包"}
                </button>
              </div>
            </div>
            <div class="setting-row" style="padding:6px 0;">
              <div>
                <div class="setting-label">启用 ACP 科研技能注入</div>
                <div class="setting-desc">仅在 ACP 对话模式按已选分组注入 SKILL.md 索引；严禁外发本地手写笔记与私有 PDF。</div>
              </div>
              <button type="button" class="switch ${ag.science_skills_enabled ? "on" : ""}" id="science-skills-switch" role="switch" aria-checked="${ag.science_skills_enabled}" aria-label="启用 ACP 科研技能注入" data-action="toggle-science-skills"></button>
            </div>
            <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;">
              <div class="chip-row">
                ${(
                  [
                    ["literature", "文献检索与计量"],
                    ["chemistry", "化学与小分子"],
                    ["biology", "生物信息与结构"],
                    ["workflow", "工作流与工具"],
                  ] as const
                )
                  .map(([gk, gl]) => {
                    const active = (ag.enabled_science_skill_groups ?? []).includes(gk);
                    return `<button type="button" class="chip ${active ? "active" : ""}" data-action="toggle-science-skill-group" data-group="${gk}">${gl}</button>`;
                  })
                  .join("")}
              </div>
              ${
                (s.scienceSkillsStatus?.skills.length ?? 0) > 0
                  ? `<button type="button" class="btn sm ghost" data-action="toggle-science-skills-list">${s.scienceSkillsListOpen ? "收起明细" : `展开明细 (${s.scienceSkillsStatus?.skills.length})`}</button>`
                  : ""
              }
            </div>
            ${s.scienceSkillsStatus?.status_text ? `<div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:4px;">${escapeHtml(s.scienceSkillsStatus.status_text)}</div>` : ""}
            ${
              s.scienceSkillsListOpen && (s.scienceSkillsStatus?.skills.length ?? 0) > 0
                ? `<div class="science-skills-list">
                    ${(s.scienceSkillsStatus?.skills ?? [])
                      .map(
                        (sk) => `
                          <div class="science-skill-row">
                            <div style="min-width:0;">
                              <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                                <code style="font-size:calc(11.5px * var(--ui-scale, 1)); font-weight:600;">${escapeHtml(sk.name)}</code>
                                <span class="pill">${escapeHtml(sk.group_label)}</span>
                                ${sk.enabled ? `<span class="pill sage">已启用</span>` : ""}
                              </div>
                              ${sk.description ? `<div style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-muted);">${escapeHtml(sk.description)}</div>` : ""}
                            </div>
                          </div>`,
                      )
                      .join("")}
                  </div>`
                : ""
            }
          </div>
        </div>`;
    } else if (ag.mode === "local") {
      subForm = `
        <div class="dynamic-subpanel">
          <div class="setting-row" style="padding-top:0;">
            <div class="setting-label">本地推理后端</div>
            <div style="display:flex; gap:6px; flex-wrap:wrap;">
              ${(
                [
                  ["ollama", "Ollama", "http://127.0.0.1:11434"],
                  ["llamacpp", "llama.cpp Server", "http://127.0.0.1:8080/v1"],
                  ["lmstudio", "LM Studio", "http://127.0.0.1:1234/v1"],
                ] as const
              )
                .map(
                  ([k, lbl, u]) =>
                    `<button type="button" class="btn sm ${ag.local_engine === k ? "primary" : ""}" data-action="ai-local-engine" data-val="${k}" data-url="${u}">${lbl}</button>`,
                )
                .join("")}
            </div>
          </div>
          <div class="form-grid-2">
            <div class="form-field">
              <label class="form-label">本机推理地址</label>
              <input type="text" class="field-input" spellcheck="false" value="${escapeAttr(ag.local_endpoint_url)}" data-action="ai-local-url" />
            </div>
            <div class="form-field">
              <label class="form-label">本地模型选择</label>
              ${buildModelPickerHtml({
                bucket: `local:${ag.local_engine}`,
                selectedId: ag.local_model,
                targetField: "agent",
                buttonText: "拉取本地模型",
              })}
            </div>
          </div>
          <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;">
            <span class="pill sage">纯离线本地推理 · 零外发</span>
            <div style="display:flex; align-items:center; gap:6px;">
              ${s.testStatusAgent ? `<span class="pill ${s.testStatusAgent.includes("连通") ? "sage" : ""}">${escapeHtml(s.testStatusAgent)}</span>` : ""}
              <button type="button" class="btn sm" data-action="test-local-agent">检测本地模型</button>
            </div>
          </div>
        </div>`;
    } else {
      subForm = `
        <div class="dynamic-subpanel">
          <div class="setting-row" style="padding-top:0;">
            <div class="setting-label">接口协议</div>
            <div style="display:flex; gap:6px;">
              <button type="button" class="btn sm ${ag.custom_protocol !== "anthropic" ? "primary" : ""}" data-action="ai-custom-protocol" data-val="openai">OpenAI 兼容</button>
              <button type="button" class="btn sm ${ag.custom_protocol === "anthropic" ? "primary" : ""}" data-action="ai-custom-protocol" data-val="anthropic">Anthropic 兼容</button>
            </div>
          </div>
          <div class="form-grid-2">
            <div class="form-field">
              <label class="form-label">API Base URL</label>
              <input type="text" class="field-input" spellcheck="false" placeholder="https://api.example.com/v1" value="${escapeAttr(ag.custom_base_url)}" data-action="ai-custom-url" />
            </div>
            <div class="form-field">
              <label class="form-label">模型名称（官方 / 端点列表）</label>
              ${buildModelPickerHtml({
                bucket: activeBucket,
                selectedId: ag.custom_model,
                targetField: "agent",
                buttonText: "同步模型",
              })}
            </div>
          </div>
          <div class="form-field">
            <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; margin-bottom:4px;">
              <label class="form-label" style="margin:0;">API Key（本机加密保存，下次打开自动复用）</label>
              ${renderSecretStatusPill("agent:custom", "agent-secret-status-pill")}
            </div>
            <div class="secret-wrap">
              <input type="${s.showCustomApiKey ? "text" : "password"}" class="field-input" spellcheck="false" placeholder="sk-..." value="${escapeAttr(s.sessionCustomApiKey)}" data-action="ai-custom-key" />
              <button type="button" class="btn sm ghost" data-action="ai-toggle-custom-key">${s.showCustomApiKey ? "隐藏" : "显示"}</button>
              <button type="button" class="btn sm" id="save-custom-key-btn" data-action="save-custom-key">加密保存</button>
              ${s.savedSecrets["agent:custom"] ? `<button type="button" class="btn sm ghost" id="clear-custom-key-btn" data-action="clear-custom-key">清除</button>` : ""}
              <button type="button" class="btn sm primary" data-action="test-custom-agent">验证配置</button>
            </div>
            <div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:4px;">采用 ${escapeHtml(s.secretCipherLabel)} 存于本机应用配置目录，不写入 workspace SQLite。</div>
          </div>
          <div class="kv-grid-2" style="padding-top:6px;">
            <div class="kv-cell">
              <span class="kv-label">默认外发字段</span>
              <span class="kv-val">标题 / DOI / 期刊 · 写前 SHA-256 快照</span>
            </div>
            <div class="kv-cell">
              <span class="kv-label">严格本地留存</span>
              <span class="kv-val">手写笔记 / 原始 PDF（禁止外发）</span>
            </div>
          </div>
          ${s.testStatusAgent ? `<div><span class="pill ${s.testStatusAgent.includes("就绪") ? "sage" : "accent"}">${escapeHtml(s.testStatusAgent)}</span></div>` : ""}
        </div>`;
    }

    return `
      <div class="card">
        <div class="card-head">
          <div style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">Agent 接入模式、模型列表与思考强度</div>
          <button type="button" class="btn sm primary" data-action="save-prefs-now">保存配置</button>
        </div>
        <div class="radio-grid">
          ${(
            [
              ["gateway", "本地网关（推荐）", "自动探测 Magpie / CC Switch / Ollama 等"],
              ["custom", "直连 API", "OpenAI / DeepSeek / Anthropic 兼容端点"],
              ["local", "本地离线模型", "Ollama / llama.cpp 纯离线推理"],
              ["acp", "高级：ACP 协议", "兼容旧版 stdio Agent 常驻会话"],
            ] as const
          )
            .map(
              ([k, t, desc]) => `
            <button type="button" class="radio-card ${ag.mode === k ? "active" : ""}" data-action="ai-mode" data-val="${k}">
              <span style="font-size:calc(13px * var(--ui-scale, 1)); font-weight:600;">${t}</span>
              <span style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted); line-height:1.45;">${desc}</span>
            </button>`,
            )
            .join("")}
        </div>
        ${subForm}
        ${buildEffortSliderHtml("settings")}
        <div class="setting-row">
          <div>
            <div class="setting-label">操作权限（手写笔记与原始 PDF 始终禁止外发）</div>
          </div>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            ${(
              [
                ["readonly", "只读问答"],
                ["propose", "提议修改（需快照确认）"],
                ["propose_mcp", "提议 + 本地 MCP 检索"],
              ] as const
            )
              .map(
                ([k, l]) =>
                  `<button type="button" class="btn sm ${ag.approval_mode === k ? "primary" : ""}" data-action="ai-approval" data-val="${k}">${l}</button>`,
              )
              .join("")}
          </div>
        </div>
      </div>
      <div class="card">
        <div style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">防碎片化分类规则</div>
        <div class="setting-row">
          <div>
            <div class="setting-label">启用防碎片化分类规则</div>
            <div class="setting-desc">优先匹配已有上位专题树与典型样本文献，避免单篇孤立分类</div>
          </div>
          <button type="button" class="switch ${ag.anti_fragment ? "on" : ""}" role="switch" aria-checked="${ag.anti_fragment}" aria-label="启用防碎片化分类规则" data-action="ai-anti-fragment"></button>
        </div>
        <div class="setting-row">
          <div>
            <div class="setting-label">新建专题最低聚类篇数</div>
            <div class="setting-desc">未达门槛优先归入已有主分类与标签</div>
          </div>
          <div style="display:flex; gap:6px; align-items:center;">
            ${[2, 3, 4, 5]
              .map(
                (n) =>
                  `<button type="button" class="btn sm ${ag.min_cluster === n ? "primary" : ""}" data-action="ai-min-cluster" data-val="${n}">${n} 篇</button>`,
              )
              .join("")}
          </div>
        </div>
        <div class="setting-row">
          <div class="setting-label">单篇最大主分类数</div>
          <div style="display:flex; gap:6px; align-items:center;">
            ${[1, 2, 3]
              .map(
                (n) =>
                  `<button type="button" class="btn sm ${ag.max_categories === n ? "primary" : ""}" data-action="ai-max-categories" data-val="${n}">${n} 个</button>`,
              )
              .join("")}
          </div>
        </div>
      </div>
    `;
  }

  if (tab === "connectors") {
    const tr = s.preferences.translator_config;
    const p = s.preferences;
    return `
      <div class="card">
        <div class="card-head">
          <div>
            <div style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">内置双语翻译引擎（独立 Sidecar）</div>
            <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px;">独立保留版式与公式翻译进程（AGPL-3.0 隔离）；支持应用内下载安装、自定义路径及输出版式设置。</div>
          </div>
          <button type="button" class="switch ${tr.enabled ? "on" : ""}" role="switch" aria-checked="${tr.enabled}" aria-label="启用内置双语翻译引擎" data-action="tr-enabled"></button>
        </div>
        <div class="setting-row" style="flex-direction:column; align-items:stretch; gap:10px;">
          <div class="setting-label">翻译服务后端</div>
          <div class="tr-service-groups" role="group" aria-label="翻译服务后端">
            <div class="tr-service-group">
              <span class="tr-service-group-label">订阅与免费</span>
              <div class="tr-service-chips">
                ${(
                  [
                    ["acp", "ACP 订阅桥"],
                    ["ollama", "Ollama 本地"],
                    ["siliconflowfree", "硅基免费"],
                    ["google", "Google"],
                    ["bing", "Bing"],
                  ] as const
                )
                  .map(
                    ([k, l]) =>
                      `<button type="button" class="btn sm ${tr.service === k ? "primary" : ""}" aria-pressed="${tr.service === k}" data-action="tr-service" data-val="${k}">${l}</button>`,
                  )
                  .join("")}
              </div>
            </div>
            <div class="tr-service-group">
              <span class="tr-service-group-label">按量 API</span>
              <div class="tr-service-chips">
                ${(
                  [
                    ["deepseek", "DeepSeek"],
                    ["openai", "OpenAI 兼容"],
                    ["deepl", "DeepL"],
                  ] as const
                )
                  .map(
                    ([k, l]) =>
                      `<button type="button" class="btn sm ${tr.service === k ? "primary" : ""}" aria-pressed="${tr.service === k}" data-action="tr-service" data-val="${k}">${l}</button>`,
                  )
                  .join("")}
              </div>
            </div>
          </div>
        </div>
        <div class="dynamic-subpanel">
          ${
            tr.service === "acp"
              ? `<div class="setting-row" style="border-top:none; padding-top:0; flex-wrap:wrap; gap:8px;">
                  <div>
                    <div class="setting-label">ACP 代理选择</div>
                    <div class="setting-desc">复用本机 CLI 登录态，单篇翻译期间启动一次性 127.0.0.1 回环桥并复用单一会话</div>
                  </div>
                  <div style="display:flex; gap:6px; flex-wrap:wrap;" role="group" aria-label="ACP 翻译代理">
                    ${(
                      [
                        ["inherit", "跟随主 Agent"],
                        ["dsh", "DSH"],
                        ["codex", "Codex"],
                        ["claude", "Claude"],
                        ["gemini", "Gemini"],
                        ["custom", "自定义"],
                      ] as const
                    )
                      .map(
                        ([k, l]) =>
                          `<button type="button" class="btn sm ${tr.acp_bridge_agent === k ? "primary" : ""}" aria-pressed="${tr.acp_bridge_agent === k}" data-action="tr-acp-agent" data-val="${k}">${l}</button>`,
                      )
                      .join("")}
                  </div>
                </div>
                <div class="form-grid-2">
                  <div class="form-field">
                    <label class="form-label">可选模型覆写（留空使用代理默认）</label>
                    <input type="text" class="field-input" spellcheck="false" placeholder="留空跟随代理当前模型" value="${escapeAttr(tr.acp_bridge_model)}" data-action="tr-acp-model" />
                  </div>
                  <div class="form-field">
                    <label class="form-label">并发限速（QPS，保护订阅配额）</label>
                    <div style="display:flex; gap:6px; align-items:center;" role="group" aria-label="ACP 翻译 QPS">
                      ${([1, 2] as const)
                        .map(
                          (q) =>
                            `<button type="button" class="btn sm ${tr.acp_bridge_qps === q ? "primary" : ""}" aria-pressed="${tr.acp_bridge_qps === q}" data-action="tr-acp-qps" data-val="${q}">QPS ${q}${q === 1 ? "（推荐）" : ""}</button>`,
                        )
                        .join("")}
                    </div>
                  </div>
                </div>
                ${
                  s.showAdvancedAcpBridgeCmd || tr.acp_bridge_agent === "custom"
                    ? `<div class="form-field">
                        <label class="form-label">自定义 ACP 启动命令（留空按所选代理自动解析）</label>
                        <input type="text" class="field-input" spellcheck="false" placeholder="例如 codex-acp 或 gemini --experimental-acp" value="${escapeAttr(tr.acp_bridge_command)}" data-action="tr-acp-command" />
                      </div>`
                    : ""
                }
                <div class="callout-soft" style="font-size:calc(11.5px * var(--ui-scale, 1)); line-height:1.6;">
                  <div style="font-weight:600; margin-bottom:2px;">隔离与配额说明</div>
                  <div>回环桥仅绑定 <code>127.0.0.1</code> 临时端口，每次运行生成随机 Bearer Token（仅经环境变量注入，不入命令行），强制 <code>mcpServers: []</code>、禁用思考与术语表提取，并跳过工具权限请求。翻译消耗你本机 CLI 订阅额度；若选择 DSH/Codex，请确认终端已登录。</div>
                </div>
                <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
                  <button type="button" class="btn sm ghost" id="tr-toggle-acp-cmd" data-action="tr-toggle-acp-cmd">${s.showAdvancedAcpBridgeCmd || tr.acp_bridge_agent === "custom" ? "收起自定义命令" : "高级：自定义命令"}</button>
                  <div style="display:flex; gap:6px; align-items:center;">
                    ${s.testStatusTranslator ? `<span class="pill ${s.testStatusTranslator.includes("就绪") || s.testStatusTranslator.includes("连通") ? "sage" : ""}">${escapeHtml(s.testStatusTranslator)}</span>` : ""}
                    <button type="button" class="btn sm" data-action="test-translator-service">测试 ACP 握手</button>
                  </div>
                </div>`
              : tr.service === "ollama"
                ? `<div class="form-grid-2">
                    <div class="form-field"><label class="form-label">Ollama 地址</label><input type="text" class="field-input" spellcheck="false" value="${escapeAttr(tr.ollama_url)}" data-action="tr-ollama-url" /></div>
                    <div class="form-field">
                      <label class="form-label">翻译模型（本地列表）</label>
                      ${buildModelPickerHtml({
                        bucket: "translator:ollama",
                        selectedId: tr.ollama_model,
                        targetField: "tr-ollama",
                        buttonText: "拉取本地列表",
                      })}
                    </div>
                  </div>
                  <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
                    <span class="pill sage">纯本地推理 · 无需外发 API Key</span>
                    <div style="display:flex; gap:6px; align-items:center;">
                      ${s.testStatusTranslator ? `<span class="pill ${s.testStatusTranslator.includes("连通") || s.testStatusTranslator.includes("就绪") ? "sage" : ""}">${escapeHtml(s.testStatusTranslator)}</span>` : ""}
                      <button type="button" class="btn sm" data-action="test-translator-service">测试服务</button>
                    </div>
                  </div>`
                : tr.service === "siliconflowfree" || tr.service === "google" || tr.service === "bing"
                  ? `<div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;">
                      <div style="display:flex; flex-direction:column; gap:4px; min-width:0; flex:1;">
                        <div class="setting-label">${tr.service === "siliconflowfree" ? "硅基流动免费接口（SiliconFlow Free）" : tr.service === "google" ? "Google 翻译（免 Key）" : "Bing 翻译（免 Key）"}</div>
                        <div class="setting-desc">${
                          tr.service === "siliconflowfree"
                            ? "由 pdf2zh-next 公共免费代理池驱动，无需 API Key；高峰期极易返回 429 限流（建议优先使用 ACP 订阅桥或 Ollama 本地）。"
                            : tr.service === "google"
                              ? "使用公共免 Key 网页翻译通道，易受 IP 限流/验证码拦截且术语一致性较弱（建议优先使用 ACP 订阅桥或 Ollama 本地）。"
                              : "使用微软公共免 Key 网页通道，部分网络环境可能返回 403 拒绝（建议优先使用 ACP 订阅桥或 Ollama 本地）。"
                        }</div>
                      </div>
                      <div style="display:flex; gap:6px; align-items:center; flex-shrink:0;">
                        <span class="pill">免 Key 公共池</span>
                        ${
                          s.testStatusTranslator
                            ? `<span class="pill ${s.testStatusTranslator.includes("可达") || s.testStatusTranslator.includes("可用") ? "sage" : "accent"}">${escapeHtml(s.testStatusTranslator)}</span>`
                            : ""
                        }
                        <button type="button" class="btn sm" data-action="test-translator-service">实测可用性</button>
                      </div>
                    </div>`
                  : tr.service === "deepseek"
                    ? `<div class="form-grid-2">
                        <div class="form-field"><label class="form-label">DeepSeek Base URL</label><input type="text" class="field-input" spellcheck="false" value="${escapeAttr(tr.deepseek_url)}" data-action="tr-deepseek-url" /></div>
                        <div class="form-field">
                          <label class="form-label">模型名称（建议非推理模型省 Token）</label>
                          ${buildModelPickerHtml({
                            bucket: "translator:deepseek",
                            selectedId: tr.deepseek_model,
                            targetField: "tr-deepseek",
                            buttonText: "同步模型",
                          })}
                        </div>
                      </div>
                      <div class="setting-row" style="padding:8px 0;">
                        <div>
                          <div class="setting-label">关闭深度思考模式（推荐，显著降低费用）</div>
                          <div class="setting-desc">仅对官方 api.deepseek.com 端点传入 --deepseek-thinking-mode disabled；推荐使用 deepseek-chat 等非推理模型</div>
                        </div>
                        <button type="button" class="switch ${tr.deepseek_disable_thinking ? "on" : ""}" id="tr-deepseek-no-thinking-switch" role="switch" aria-checked="${tr.deepseek_disable_thinking}" aria-label="关闭 DeepSeek 深度思考模式" data-action="tr-deepseek-no-thinking"></button>
                      </div>
                      <div class="form-field">
                        <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; margin-bottom:4px;">
                          <label class="form-label" style="margin:0;">DeepSeek API Key（本机加密保存，下次打开自动复用）</label>
                          ${renderSecretStatusPill("translator:deepseek", "tr-secret-status-pill")}
                        </div>
                        <div class="secret-wrap">
                          <input type="${s.showPdf2zhKey ? "text" : "password"}" class="field-input" spellcheck="false" placeholder="sk-..." value="${escapeAttr(s.sessionTranslatorKey)}" data-action="tr-session-key" />
                          <button type="button" class="btn sm ghost" data-action="tr-toggle-key">${s.showPdf2zhKey ? "隐藏" : "显示"}</button>
                          <button type="button" class="btn sm" id="save-tr-key-btn" data-action="save-tr-key">加密保存</button>
                          ${s.savedSecrets["translator:deepseek"] ? `<button type="button" class="btn sm ghost" id="clear-tr-key-btn" data-action="clear-tr-key">清除</button>` : ""}
                          <button type="button" class="btn sm primary" data-action="test-translator-service">验证配置</button>
                        </div>
                      </div>`
                    : tr.service === "openai"
                      ? `<div class="form-grid-2">
                          <div class="form-field"><label class="form-label">OpenAI 兼容 Base URL</label><input type="text" class="field-input" spellcheck="false" value="${escapeAttr(tr.openai_url)}" data-action="tr-openai-url" /></div>
                          <div class="form-field">
                            <label class="form-label">模型名称（官方目录）</label>
                            ${buildModelPickerHtml({
                              bucket: "translator:openai",
                              selectedId: tr.openai_model,
                              targetField: "tr-openai",
                              buttonText: "同步模型",
                            })}
                          </div>
                        </div>
                        <div class="form-field">
                          <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; margin-bottom:4px;">
                            <label class="form-label" style="margin:0;">API Key（本机加密保存，下次打开自动复用）</label>
                            ${renderSecretStatusPill("translator:openai", "tr-secret-status-pill")}
                          </div>
                          <div class="secret-wrap">
                            <input type="${s.showPdf2zhKey ? "text" : "password"}" class="field-input" spellcheck="false" placeholder="sk-..." value="${escapeAttr(s.sessionTranslatorKey)}" data-action="tr-session-key" />
                            <button type="button" class="btn sm ghost" data-action="tr-toggle-key">${s.showPdf2zhKey ? "隐藏" : "显示"}</button>
                            <button type="button" class="btn sm" id="save-tr-key-btn" data-action="save-tr-key">加密保存</button>
                            ${s.savedSecrets["translator:openai"] ? `<button type="button" class="btn sm ghost" id="clear-tr-key-btn" data-action="clear-tr-key">清除</button>` : ""}
                            <button type="button" class="btn sm primary" data-action="test-translator-service">验证配置</button>
                          </div>
                        </div>`
                      : `<div class="setting-row" style="border-top:none; padding-top:0;">
                          <div class="setting-label">DeepL API 等级</div>
                          <div style="display:flex; gap:6px;">
                            <button type="button" class="btn sm ${tr.deepl_tier === "free" ? "primary" : ""}" data-action="tr-deepl-tier" data-val="free">API Free</button>
                            <button type="button" class="btn sm ${tr.deepl_tier === "pro" ? "primary" : ""}" data-action="tr-deepl-tier" data-val="pro">API Pro</button>
                          </div>
                        </div>
                        <div class="form-field">
                          <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; margin-bottom:4px;">
                            <label class="form-label" style="margin:0;">DeepL Auth Key（本机加密保存，下次打开自动复用）</label>
                            ${renderSecretStatusPill("translator:deepl", "tr-secret-status-pill")}
                          </div>
                          <div class="secret-wrap">
                            <input type="${s.showPdf2zhKey ? "text" : "password"}" class="field-input" spellcheck="false" placeholder="xxxx:fx" value="${escapeAttr(s.sessionTranslatorKey)}" data-action="tr-session-key" />
                            <button type="button" class="btn sm ghost" data-action="tr-toggle-key">${s.showPdf2zhKey ? "隐藏" : "显示"}</button>
                            <button type="button" class="btn sm" id="save-tr-key-btn" data-action="save-tr-key">加密保存</button>
                            ${s.savedSecrets["translator:deepl"] ? `<button type="button" class="btn sm ghost" id="clear-tr-key-btn" data-action="clear-tr-key">清除</button>` : ""}
                            <button type="button" class="btn sm primary" data-action="test-translator-service">验证配置</button>
                          </div>
                        </div>`
          }
          ${
            ["deepseek", "openai", "deepl"].includes(tr.service)
              ? `<div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;">
                  <span style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted);">采用 ${escapeHtml(s.secretCipherLabel)} 存于应用配置目录（不写入 workspace SQLite），启动翻译或同步模型时自动注入。</span>
                  ${s.testStatusTranslator ? `<span class="pill ${s.testStatusTranslator.includes("就绪") || s.testStatusTranslator.includes("保存") ? "sage" : ""}">${escapeHtml(s.testStatusTranslator)}</span>` : ""}
                </div>`
              : ""
          }
        </div>
        <div class="setting-row">
          <div>
            <div class="setting-label">跳过自动术语表提取（省 Token，推荐开启）</div>
            <div class="setting-desc">${tr.service === "acp" ? "ACP 订阅桥模式下已强制开启（--no-auto-extract-glossary），避免额外消耗配额。" : "向 pdf2zh-next 传递 --no-auto-extract-glossary，显著减少前置扫描调用与 Token 消耗。"}</div>
          </div>
          <button type="button" class="switch ${tr.skip_auto_glossary || tr.service === "acp" ? "on" : ""}" id="tr-skip-glossary-switch" role="switch" aria-checked="${tr.skip_auto_glossary || tr.service === "acp"}" aria-label="跳过自动术语表提取" ${tr.service === "acp" ? 'disabled style="opacity:0.6; cursor:not-allowed;"' : ""} data-action="tr-skip-glossary"></button>
        </div>
        <div class="setting-row">
          <div class="setting-label">译文输出版式</div>
          <div style="display:flex; gap:6px;">
            <button type="button" class="btn sm ${tr.output_layout === "mono" ? "primary" : ""}" aria-pressed="${tr.output_layout === "mono"}" data-action="tr-layout" data-val="mono">纯中文对照</button>
            <button type="button" class="btn sm ${tr.output_layout === "dual" ? "primary" : ""}" aria-pressed="${tr.output_layout === "dual"}" data-action="tr-layout" data-val="dual">双语混排</button>
          </div>
        </div>
        <div class="setting-row">
          <div>
            <div class="setting-label">自动关联同目录已有译文 PDF</div>
          </div>
          <button type="button" class="switch ${tr.auto_detect_sibling ? "on" : ""}" role="switch" aria-checked="${tr.auto_detect_sibling}" aria-label="自动关联同目录已有译文 PDF" data-action="tr-auto-sibling"></button>
        </div>
        <div class="setting-row">
          <div style="min-width:0; flex:1;">
            <div class="setting-label">内置 Sidecar 翻译进程状态</div>
            <div class="setting-desc">${escapeHtml(s.sidecarProbe?.message || "独立进程边界（不静态链接 AGPL 组件）")}</div>
          </div>
          <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap; flex-shrink:0;">
            <span class="pill ${s.sidecarProbe?.available ? "sage" : ""}">${s.sidecarProbe ? (s.sidecarProbe.available ? `已检测到 ${escapeHtml(s.sidecarProbe.engine_kind)}` : "未检测到 Sidecar") : "尚未检测"}</span>
            <button type="button" class="btn sm ghost" data-action="detect-sidecar">检测 Sidecar</button>
            <button type="button" class="btn sm ${s.showSidecarInstaller ? "primary" : ""}" id="toggle-sidecar-installer-btn" data-action="toggle-sidecar-installer">下载翻译引擎到应用</button>
          </div>
        </div>
        ${
          s.showSidecarInstaller
            ? `<div class="dynamic-subpanel" id="sidecar-installer-panel">
                <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted); line-height:1.55;">
                  将 <span style="font-family:var(--font-mono);">PDFMathTranslate (pdf2zh v1.9.11 / pdf2zh-next)</span> 下载或导入至应用托管配置目录，仅作为独立外部子进程调用，不静态链接进 RLA 核心。
                </div>
                <div class="setting-row" style="padding:6px 0; border-top:none;">
                  <span style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted);">下载源</span>
                  <div style="display:flex; gap:6px; flex-wrap:wrap;">
                    ${(
                      [
                        ["auto", "自动优选（代理/镜像）"],
                        ["mirror", "国内加速镜像"],
                        ["direct", "GitHub 直连"],
                      ] as const
                    )
                      .map(
                        ([mk, ml]) =>
                          `<button type="button" class="btn sm ${s.sidecarSourceMode === mk ? "primary" : ""}" data-action="set-sidecar-source" data-val="${mk}">${ml}</button>`,
                      )
                      .join("")}
                  </div>
                </div>
                ${(() => {
                  const isWindowsHost = /Win/i.test(
                    `${navigator.platform || ""} ${navigator.userAgent || ""}`,
                  );
                  const winOnlyAttr = isWindowsHost
                    ? ""
                    : ' disabled title="仅提供 Windows x64 便携包；macOS / Linux 请使用隔离 Python 安装"';
                  const winOnlyTag = isWindowsHost ? "" : "（仅 Windows）";
                  return `<div style="display:flex; gap:8px; flex-wrap:wrap;">
                    <button type="button" class="btn sm primary" data-action="install-sidecar" data-method="pypi-venv" ${s.installingSidecarMethod ? "disabled" : ""}>
                      ${s.installingSidecarMethod === "pypi-venv" ? "正在安装虚拟环境……" : "隔离 Python 安装 pdf2zh-next（推荐）"}
                    </button>
                    <button type="button" class="btn sm" data-action="install-sidecar" data-method="github-lite" ${s.installingSidecarMethod ? "disabled" : winOnlyAttr}>
                      ${s.installingSidecarMethod === "github-lite" ? "正在下载轻量包……" : `下载轻量便携包 (win64)${winOnlyTag}`}
                    </button>
                    <button type="button" class="btn sm" data-action="install-sidecar" data-method="github-with-assets" ${s.installingSidecarMethod ? "disabled" : winOnlyAttr}>
                      ${s.installingSidecarMethod === "github-with-assets" ? "正在下载完整包……" : `下载完整便携包（约 500 MB）${winOnlyTag}`}
                    </button>
                    <button type="button" class="btn sm" id="import-sidecar-zip-btn" data-action="import-sidecar-zip" ${s.installingSidecarMethod ? "disabled" : ""}>导入本地 ZIP</button>
                  </div>`;
                })()}
                ${
                  s.installingSidecarMethod || s.sidecarProgress
                    ? `<div class="sidecar-progress-box" id="sidecar-progress-box">
                        <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;">
                          <span id="sidecar-progress-msg" style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink); font-family:var(--font-mono);">${escapeHtml(s.sidecarProgress?.message || "准备安装…")}</span>
                          ${
                            s.installingSidecarMethod
                              ? `<button type="button" class="btn sm danger" id="cancel-sidecar-install-btn" data-action="cancel-sidecar-install">取消下载</button>`
                              : ""
                          }
                        </div>
                        <div class="sidecar-progress-track">
                          <div class="sidecar-progress-fill" id="sidecar-progress-fill" style="width:${s.sidecarProgress?.percent ?? (s.installingSidecarMethod ? 8 : 100)}%;"></div>
                        </div>
                      </div>`
                    : ""
                }
                ${
                  s.lastSidecarInstall
                    ? `<div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted); font-family:var(--font-mono);">
                        ${escapeHtml(s.lastSidecarInstall.message)}${s.lastSidecarInstall.resolved_path ? ` · ${escapeHtml(s.lastSidecarInstall.resolved_path)}` : ""}
                      </div>`
                    : ""
                }
              </div>`
            : ""
        }
        <div style="padding-top:4px;">
          <button type="button" class="btn sm ghost" data-action="tr-toggle-cli">${s.showAdvancedTranslatorCli ? "收起自定义外部引擎路径" : "高级：自定义外部引擎路径"}</button>
          ${
            s.showAdvancedTranslatorCli
              ? `<div class="dynamic-subpanel" style="margin-top:8px;">
                  <div class="form-field">
                    <label class="form-label">外部翻译二进制路径（可选覆盖默认 Sidecar）</label>
                    <input type="text" class="field-input" spellcheck="false" value="${escapeAttr(tr.custom_cli_path)}" data-action="tr-custom-cli" />
                  </div>
                </div>`
              : ""
          }
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <div>
            <div style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">Zotero 只读连接（可选）</div>
            <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px;">自动发现本机运行中的 Zotero，无需手动记端口号，不读写 Zotero SQLite 文件。</div>
          </div>
          <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
            <span class="pill ${(p.zotero_enabled && s.testStatusZotero.includes("连接")) || s.zoteroProbe?.running ? "sage" : ""}">${s.zoteroProbe?.running ? escapeHtml(s.zoteroProbe.message) : p.zotero_enabled ? s.testStatusZotero || "已启用（等待检测）" : "独立运行（未启用）"}</span>
            <button type="button" class="switch ${p.zotero_enabled ? "on" : ""}" role="switch" aria-checked="${p.zotero_enabled}" aria-label="启用 Zotero 只读连接" id="zotero-enabled-switch" data-action="zotero-toggle"></button>
          </div>
        </div>
        ${
          p.zotero_enabled
            ? `<div class="dynamic-subpanel">
                <div class="setting-row" style="border-top:none; padding-top:0;">
                  <div>
                    <div class="setting-label">自动发现本机 Zotero 连接</div>
                    <div class="setting-desc">${escapeHtml(s.zoteroProbe?.message || "无需填写端口，自动识别本机 Zotero 桌面端（仅读 127.0.0.1 回环接口）")}</div>
                  </div>
                  <div style="display:flex; gap:6px; align-items:center; flex-wrap:wrap;">
                    <button type="button" class="btn sm" id="zotero-auto-detect-btn" data-action="test-zotero-conn">自动检测 Zotero</button>
                    <button type="button" class="btn sm primary" data-action="open-zotero-import">预览并勾选导入...</button>
                  </div>
                </div>
                ${
                  s.zoteroProbe && !s.zoteroProbe.running && s.zoteroProbe.setup_hint
                    ? `<div class="zotero-setup-hint-box" id="zotero-setup-hint-box">${escapeHtml(s.zoteroProbe.setup_hint)}</div>`
                    : ""
                }
                <div class="setting-row">
                  <div><div class="setting-label">支持多级专题与 Jasminum 元数据对齐</div></div>
                  <button type="button" class="switch ${p.auto_jasminum ? "on" : ""}" role="switch" aria-checked="${p.auto_jasminum}" aria-label="支持多级专题与 Jasminum 元数据对齐" data-action="zotero-jasminum"></button>
                </div>
                <div style="padding-top:4px;">
                  <button type="button" class="btn sm ghost" id="toggle-zotero-advanced-port" data-action="toggle-zotero-advanced-port">${s.showAdvancedZoteroPort ? "收起手动端口" : "高级：手动指定端口（默认自动检测）"}</button>
                  ${
                    s.showAdvancedZoteroPort
                      ? `<div class="setting-row" style="margin-top:8px; padding-bottom:0;">
                          <div><div class="setting-label">自定义回环端口</div><div class="setting-desc">仅在自动发现无法定位时覆盖默认端口</div></div>
                          <div style="display:flex; gap:6px; align-items:center;">
                            <input type="text" class="field-input" spellcheck="false" style="width:92px; text-align:center;" value="${escapeAttr(p.zotero_port)}" data-action="zotero-port" />
                            <button type="button" class="btn sm" data-action="test-zotero-explicit-port">按指定端口探测</button>
                          </div>
                        </div>`
                      : ""
                  }
                </div>
              </div>`
            : ""
        }
      </div>

      <div class="card">
        <div class="card-head">
          <div style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">Obsidian 导出与外发白名单</div>
          <button type="button" class="btn sm primary" data-action="save-prefs-now">保存集成配置</button>
        </div>
        <div class="form-field">
          <label class="form-label">Obsidian 派生笔记导出目录（Handwritten 目录只读不覆写）</label>
          <input type="text" class="field-input" spellcheck="false" placeholder="~/Vault/RLA/Generated" value="${escapeAttr(p.obsidian_vault)}" data-action="obsidian-vault" />
        </div>
        <div class="kv-grid-2" style="padding-top:4px;">
          <div class="kv-cell">
            <span class="kv-label">默认允许外发</span>
            <span class="kv-val">标题 / DOI / 期刊</span>
          </div>
          <div class="kv-cell">
            <span class="kv-label">严格禁止外发</span>
            <span class="kv-val">手写笔记 / 原始 PDF</span>
          </div>
        </div>
      </div>
    `;
  }

  if (tab === "doctor") {
    const doc = s.doctor;
    const diag = s.diagnosticsSummary;
    const pdfCount = s.papers.filter((p) => Boolean(p.pdf_path)).length;
    const completedCount = s.papers.filter((p) => p.reading !== "Unread").length;
    const totalPapers = s.papers.length;
    const diagModules: Array<[string, string]> = [
      ["app", "应用内核"],
      ["storage", "SQLite 存储"],
      ["gateway", "写入网关"],
      ["pdf", "PDF 阅读"],
      ["translator", "Sidecar 翻译"],
      ["acp", "ACP Agent"],
      ["zotero", "Zotero 连接"],
      ["models", "模型目录"],
      ["frontend", "前端界面"],
    ];
    const selectedSet = new Set(s.diagnosticExportModules);
    return `
      <div class="card">
        <div class="card-head">
          <div style="min-width:0;">
            <div style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">工作区与存储体检</div>
            <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px; font-family:var(--font-mono); word-break:break-all;">${escapeHtml(s.workspaceDir)}</div>
            <div style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-faint); margin-top:2px; font-family:var(--font-mono); word-break:break-all;">系统默认文档工作区：${escapeHtml(s.defaultWorkspaceDir)}</div>
          </div>
          <div style="display:flex; gap:6px; flex-wrap:wrap; flex-shrink:0;">
            ${isTauriRuntime() ? `<button type="button" class="btn sm ghost" data-action="pick-workspace">选择工作区目录</button>` : ""}
            ${s.workspaceDir !== s.defaultWorkspaceDir ? `<button type="button" class="btn sm ghost" data-action="restore-default-workspace">恢复默认文档目录</button>` : ""}
            <button type="button" class="btn sm ghost" id="doctor-load-demo-btn" data-action="load-demo-data">载入 8 篇示例文献（可撤销）</button>
            <button type="button" class="btn sm primary" data-action="run-doctor">运行体检</button>
          </div>
        </div>
        <div class="dynamic-subpanel">
          <div class="setting-row" style="border-top:none; padding-top:0;">
            <div>
              <div class="setting-label">切换目录时默认新建项目子文件夹</div>
              <div class="setting-desc">选择已有 RLA 工作区（含 rla.sqlite3）或同名目录时直接打开，避免重复嵌套</div>
            </div>
            <button type="button" class="switch ${s.workspaceCreateSubfolder ? "on" : ""}" role="switch" aria-checked="${s.workspaceCreateSubfolder}" aria-label="切换目录时默认新建项目子文件夹" data-action="ws-toggle-subfolder"></button>
          </div>
          ${
            s.workspaceCreateSubfolder
              ? `<div class="form-field">
                  <label class="form-label">项目子文件夹名称</label>
                  <input type="text" class="field-input" spellcheck="false" style="max-width:240px;" placeholder="RLA" value="${escapeAttr(s.workspaceSubfolderName)}" data-action="ws-subfolder-name" />
                </div>`
              : ""
          }
        </div>
        <div class="kv-grid-3">
          <div class="kv-cell">
            <span class="kv-label">数据库引擎</span>
            <span class="kv-val" style="color:${doc.integrity_ok ? "var(--sage)" : "var(--accent)"};">${escapeHtml(doc.backend)} · Schema v${doc.schema_version} · ${doc.integrity_ok ? "正常" : "异常"}</span>
          </div>
          <div class="kv-cell">
            <span class="kv-label">文献与专题记录</span>
            <span class="kv-val">${doc.paper_count} 篇文献 · ${doc.category_count} 个专题</span>
          </div>
          <div class="kv-cell">
            <span class="kv-label">写前审计日志</span>
            <span class="kv-val">${doc.op_log_count} 条记录</span>
          </div>
        </div>
        <div class="progress-grid-2">
          ${renderProgressBarHtml({
            label: "PDF 附件覆盖率",
            value: pdfCount,
            max: totalPapers,
            displayText: `${pdfCount} / ${totalPapers} 篇`,
            tone: "sage",
            compact: true,
          })}
          ${renderProgressBarHtml({
            label: "文献阅读完成率",
            value: completedCount,
            max: totalPapers,
            displayText: `${completedCount} / ${totalPapers} 篇`,
            tone: "accent",
            compact: true,
          })}
        </div>
        ${
          s.pendingMigrationDir
            ? `<div class="dynamic-subpanel" style="margin-top:6px;">
                <div style="font-size:calc(13px * var(--ui-scale, 1)); font-weight:600;">检测到旧版 v1 工作区，需要显式备份升级</div>
                <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted);">${escapeHtml(s.pendingMigrationError)}</div>
                <div style="display:flex; gap:8px; margin-top:6px;">
                  <button type="button" class="btn sm primary" data-action="confirm-upgrade-v2">先自动备份并升级到 v2</button>
                  <button type="button" class="btn sm ghost" data-action="cancel-upgrade-v2">取消</button>
                </div>
              </div>`
            : ""
        }
      </div>

      <div class="card" id="doctor-diagnostics-card">
        <div class="card-head">
          <div>
            <div style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">本次会话诊断日志（按模块分域）</div>
            <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px;">默认开启；仅记录本次打开后的独立会话（关闭重开即重建新会话），自动脱敏 API Key，严禁写入手写笔记与原始 PDF。</div>
          </div>
          <div style="display:flex; align-items:center; gap:8px;">
            <span class="pill ${s.preferences.diagnostic_session_logging ? "sage" : ""}">${s.preferences.diagnostic_session_logging ? "已开启" : "已关闭"}</span>
            <button type="button" class="switch ${s.preferences.diagnostic_session_logging ? "on" : ""}" role="switch" aria-checked="${s.preferences.diagnostic_session_logging}" aria-label="本次会话诊断日志" id="diag-logging-switch" data-action="diag-toggle-logging"></button>
          </div>
        </div>
        <div style="display:flex; align-items:center; justify-content:space-between; gap:14px; flex-wrap:wrap; padding:6px 0; border-bottom:1px solid color-mix(in srgb, var(--border) 72%, transparent);">
          <div style="display:flex; gap:14px; align-items:center; flex:1 1 280px; min-width:0; flex-wrap:wrap;">
            <span style="font-size:calc(11.5px * var(--ui-scale, 1)); font-family:var(--font-mono); color:var(--ink-muted);">会话 ${escapeHtml(diag?.session_id || "初始化中")}</span>
            <div style="flex:1 1 180px; max-width:260px;">
              ${renderProgressBarHtml({
                label: "本次会话记录缓冲",
                value: diag?.total_entries ?? 0,
                max: 2000,
                displayText: `${diag?.total_entries ?? 0} / 2000 条`,
                tone: "sage",
                compact: true,
              })}
            </div>
          </div>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            <button type="button" class="btn sm ghost" data-action="diag-refresh">刷新计数</button>
            <button type="button" class="btn sm ghost" data-action="diag-clear">清空本次缓冲</button>
          </div>
        </div>
        <div>
          <div class="form-label" style="margin-bottom:6px;">选择导出范围（不勾选子项时默认导出全部模块）</div>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            <button type="button" class="chip ${selectedSet.size === 0 ? "active" : ""}" data-action="diag-toggle-module" data-mod="">全部模块</button>
            ${diagModules
              .map(([k, lbl]) => {
                const cnt = diag?.module_counts?.[k] ?? 0;
                return `<button type="button" class="chip ${selectedSet.has(k) ? "active" : ""}" data-action="diag-toggle-module" data-mod="${k}">${lbl} (${cnt})</button>`;
              })
              .join("")}
          </div>
        </div>
        <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; margin-top:4px;">
          <button type="button" class="btn sm primary" id="diag-export-btn" data-action="diag-export">导出诊断日志 (.json)</button>
          ${
            s.lastDiagnosticExport
              ? `<span class="pill sage" style="font-family:var(--font-mono);">已导出 ${s.lastDiagnosticExport.entry_count} 条 · SHA-256 ${escapeHtml(s.lastDiagnosticExport.sha256_hex.slice(0, 10))}…</span>`
              : ""
          }
        </div>
        ${
          diag && diag.recent_entries.length > 0
            ? `<details style="margin-top:6px;">
                <summary style="cursor:pointer; font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted);">查看最近 ${Math.min(10, diag.recent_entries.length)} 条本次会话日志</summary>
                <div class="diag-log-console">
                  ${diag.recent_entries
                    .slice(0, 10)
                    .map(
                      (e) => `<div class="diag-log-line">[${escapeHtml(e.level.toUpperCase())}] [${escapeHtml(e.module)}] ${escapeHtml(e.message)}${e.detail ? ` — ${escapeHtml(e.detail)}` : ""}</div>`,
                    )
                    .join("")}
                </div>
              </details>`
            : ""
        }
      </div>
    `;
  }

  const updaterPill = (() => {
    switch (s.updaterStatus) {
      case "checking":
        return '<span class="pill">检查中…</span>';
      case "up-to-date":
        return '<span class="pill sage">已是最新</span>';
      case "available":
        return `<span class="pill accent">有新版本 v${escapeHtml(s.updaterVersion || "")}</span>`;
      case "downloading":
        return '<span class="pill accent">正在下载</span>';
      case "installed":
        return '<span class="pill sage">待重启生效</span>';
      case "error":
        return '<span class="pill">检查失败</span>';
      default:
        return `<span class="pill">v${escapeHtml(s.appVersion)}</span>`;
    }
  })();
  const updaterPct =
    s.updaterStatus === "installed"
      ? 100
      : s.updaterTotalBytes && s.updaterTotalBytes > 0
        ? Math.min(99, Math.round((s.updaterDownloadedBytes / s.updaterTotalBytes) * 100))
        : 18;
  const updaterBusy = s.updaterStatus === "checking" || s.updaterStatus === "downloading";
  const bundledChangelog = getBundledChangelogEntries();
  const currentChangelog =
    bundledChangelog.find((entry) => entry.version === s.appVersion) ?? bundledChangelog[0] ?? null;
  const olderChangelogEntries = currentChangelog
    ? bundledChangelog.filter((entry) => entry.version !== currentChangelog.version)
    : [];
  const changelogCardHtml = currentChangelog
    ? `<div class="card" id="about-changelog-card">
      <div class="card-head">
        <div>
          <div style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">更新日志</div>
          <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px;">当前版本更新内容（内置离线可读）</div>
        </div>
        <span class="pill">v${escapeHtml(currentChangelog.version)}${currentChangelog.date ? ` · ${escapeHtml(currentChangelog.date)}` : ""}</span>
      </div>
      <div class="updater-notes-box">${renderReleaseNotesHtml(currentChangelog.body)}</div>
      ${
        olderChangelogEntries.length > 0
          ? `<button type="button" class="rs-collapse-toggle about-changelog-toggle" id="about-changelog-history-toggle" data-action="toggle-about-changelog-history" aria-expanded="${s.aboutChangelogHistoryOpen}" aria-controls="about-changelog-history-body">
              <span>历史版本更新记录（${olderChangelogEntries.length}）</span>
              <span class="rs-collapse-meta">
                <span class="rs-collapse-hint">${s.aboutChangelogHistoryOpen ? "收起" : "展开"}</span>
                <span class="rs-collapse-chevron" aria-hidden="true">${SVG_CHEVRON_SM}</span>
              </span>
            </button>
            <div class="rs-collapse-wrap ${s.aboutChangelogHistoryOpen ? "" : "collapsed"}" id="about-changelog-history-body">
              <div class="rs-collapse-inner">
                <div class="about-changelog-history-list">
                  ${olderChangelogEntries
                    .map(
                      (entry) => `<div class="about-changelog-entry">
                        <div class="about-changelog-entry-head">
                          <span class="pill">v${escapeHtml(entry.version)}${entry.date ? ` · ${escapeHtml(entry.date)}` : ""}</span>
                        </div>
                        <div class="updater-notes-box">${renderReleaseNotesHtml(entry.body)}</div>
                      </div>`,
                    )
                    .join("")}
                </div>
              </div>
            </div>`
          : ""
      }
    </div>`
    : "";

  return `
    <div class="card" id="about-window-tray-card">
      <div class="card-head">
        <div>
          <div style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">窗口与后台驻留</div>
          <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px;">控制点击关闭按钮时的行为与系统托盘图标</div>
        </div>
        <span class="pill ${s.preferences.close_to_tray ? "sage" : ""}">${s.preferences.close_to_tray ? "托盘驻留" : "直接退出"}</span>
      </div>
      <div class="setting-row" style="padding-top:4px;">
        <div>
          <div class="setting-label">关闭窗口时最小化到系统托盘（两段式休眠）</div>
          <div class="setting-desc">默认关闭：点击右上角 × 直接彻底退出应用。开启后点击 × 会隐藏至系统托盘（先低内存挂起，10 分钟无任务自动销毁 WebView 压至 &lt; 5 MB），且再次启动将自动唤醒已有窗口。</div>
        </div>
        <button type="button" class="switch ${s.preferences.close_to_tray ? "on" : ""}" role="switch" aria-checked="${s.preferences.close_to_tray}" aria-label="关闭窗口时最小化到系统托盘" id="window-close-to-tray-switch" data-action="window-toggle-close-to-tray"></button>
      </div>
    </div>

    <div class="card" id="about-updater-card">
      <div class="card-head">
        <div>
          <div style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">应用更新</div>
          <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px;">当前版本 <span style="font-family:var(--font-mono);">v${escapeHtml(s.appVersion)}</span> · 更新包经 Ed25519 签名校验</div>
        </div>
        ${updaterPill}
      </div>
      <div class="setting-row" style="padding-top:4px;">
        <div>
          <div class="setting-label">启动时自动检查更新</div>
          <div class="setting-desc">开启后仅在启动 2 秒时静默请求公开的 latest.json，不会自动下载或重启；关闭后启动阶段零更新联网。</div>
        </div>
        <button type="button" class="switch ${s.preferences.check_updates_on_startup ? "on" : ""}" role="switch" aria-checked="${s.preferences.check_updates_on_startup}" aria-label="启动时自动检查更新" id="updater-auto-check-switch" data-action="updater-toggle-auto"></button>
      </div>
      <div class="setting-row">
        <div style="min-width:0; flex:1;">
          <div class="setting-label">检查 GitHub Releases 更新</div>
          <div class="setting-desc" id="updater-status-desc">${escapeHtml(s.updaterMessage || "仅拉取公开版本清单与签名安装包，不上传任何本地文献、笔记或凭据。")}</div>
        </div>
        <div style="display:flex; gap:6px; flex-wrap:wrap; flex-shrink:0;">
          <button type="button" class="btn sm ${s.updaterStatus === "available" ? "ghost" : "primary"}" id="updater-check-btn" data-action="updater-check" ${updaterBusy ? "disabled" : ""}>${s.updaterStatus === "checking" ? "检查中…" : "检查更新"}</button>
        </div>
      </div>
      ${
        s.updaterStatus === "available" && s.updaterVersion
          ? `<div class="dynamic-subpanel" id="updater-available-panel">
              <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;">
                <span style="font-size:calc(13px * var(--ui-scale, 1)); font-weight:600;">新版本 v${escapeHtml(s.updaterVersion)}${s.updaterDate ? ` · ${escapeHtml(s.updaterDate.slice(0, 10))}` : ""}</span>
                <button type="button" class="btn sm primary" id="updater-install-btn" data-action="updater-install">下载并安装 v${escapeHtml(s.updaterVersion)}</button>
              </div>
              ${
                s.updaterNotes
                  ? `<div class="updater-notes-label">更新内容</div>
                     <div class="updater-notes-box" id="updater-available-notes">${renderReleaseNotesHtml(s.updaterNotes)}</div>`
                  : `<div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted);">下载完成后会自动校验 minisign 签名并提示重启应用。</div>`
              }
            </div>`
          : ""
      }
      ${
        s.updaterStatus === "downloading"
          ? `<div class="sidecar-progress-box" id="updater-progress-box">
              <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;">
                <span id="updater-progress-msg" style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink); font-family:var(--font-mono);">${escapeHtml(s.updaterMessage || formatUpdaterProgressText(s.updaterDownloadedBytes, s.updaterTotalBytes))}</span>
              </div>
              <div class="sidecar-progress-track">
                <div class="sidecar-progress-fill" id="updater-progress-fill" style="width:${updaterPct}%;"></div>
              </div>
            </div>`
          : ""
      }
      ${
        s.updaterStatus === "installed"
          ? `<div class="dynamic-subpanel" id="updater-installed-panel" style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;">
              <span style="font-size:calc(12.5px * var(--ui-scale, 1)); color:var(--ink);">更新已校验并安装完成，重启后生效。</span>
              <button type="button" class="btn sm primary" id="updater-relaunch-btn" data-action="updater-relaunch">立即重启以完成更新</button>
            </div>`
          : ""
      }
      <div style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-faint); line-height:1.5; padding-top:4px;">
        安全说明：更新器通过 Tauri 2 官方插件（<span style="font-family:var(--font-mono);">tauri-plugin-updater</span>）向 <span style="font-family:var(--font-mono);">github.com/dlam12138/RLA</span> 读取签名清单并执行本地验签，绝不外发 <span style="font-family:var(--font-mono);">handwritten_note</span>、PDF 或 API Key。
      </div>
    </div>

    ${changelogCardHtml}

    <div class="card">
      <div style="font-size:calc(15px * var(--ui-scale, 1)); font-weight:600;">RLA — Keep what you read.</div>
      <div style="font-size:calc(13px * var(--ui-scale, 1)); color:var(--ink-muted); line-height:1.7;">
        Rust 多 crate 本地核 + Tauri 2 无边框桌面界面 + 离线 PDF.js + WebGL2 主题引擎（Living-ASCII / 流光渐变 / 彩铅草地）+ 内置 SIL OFL-1.1 可变字体包。
      </div>
      <div style="font-size:calc(12.5px * var(--ui-scale, 1)); color:var(--ink-muted); line-height:1.7;">
        数据边界：原始 PDF、高亮、阅读时长统计与手写笔记均仅保存在本机工作区；写操作经统一网关记录 SHA-256 写前快照并支持撤销；外发过滤默认拦截手写笔记与原始 PDF。
      </div>
      <div class="setting-row" style="margin-top:4px;">
        <div>
          <div class="setting-label">使用引导</div>
          <div class="setting-desc">重新查看五步使用引导</div>
        </div>
        <button type="button" class="btn sm primary" id="about-replay-onboarding-btn" data-action="open-onboarding">重温初次使用引导</button>
      </div>
    </div>
  `;
}

export function bindSettingsEvents(root: HTMLElement, rerenderStage: () => void): void {
  if (!sidecarProgressSubscribed) {
    sidecarProgressSubscribed = true;
    void subscribeSidecarProgress((ev) => {
      const st = getState();
      st.sidecarProgress = ev;
      const msgEl = document.getElementById("sidecar-progress-msg");
      const fillEl = document.getElementById("sidecar-progress-fill");
      if (msgEl && fillEl) {
        msgEl.textContent = ev.message;
        const pct = ev.percent ?? (st.installingSidecarMethod ? 15 : 100);
        fillEl.style.width = `${pct}%`;
      } else if (st.view === "studio" && st.fieldMode === "settings" && st.settingsTab === "connectors") {
        rerenderStage();
      }
    });
  }

  root.addEventListener("click", (e) => {
    const target = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-action]");
    if (!target) return;
    const action = target.dataset.action;
    const s = getState();
    const d = s.draftAppearance;

    switch (action) {
      case "return-reading":
        returnToReadingFromStudio();
        break;
      case "goto-home":
        s.returnToReading = null;
        selectFieldMode("home");
        break;
      case "open-onboarding":
        openOnboardingAt(0);
        break;
      case "open-tab": {
        const tab = (target.dataset.tab || "appearance") as SettingsTab;
        openSettingsDetail(tab);
        break;
      }
      case "back-overview":
        backToSettingsOverview();
        break;
      case "switch-tab": {
        const nextTab = (target.dataset.settingsTab || "appearance") as SettingsTab;
        if (s.settingsTab !== nextTab) {
          const oldIdx = s.settingsTab ? SETTINGS_TAB_ORDER.indexOf(s.settingsTab) : 0;
          const newIdx = SETTINGS_TAB_ORDER.indexOf(nextTab);
          const dir = newIdx >= oldIdx ? "forward" : "backward";
          s.settingsTab = nextTab;
          const nav = document.getElementById("settings-detail-nav");
          const content = document.getElementById("settings-content");
          if (nav && content) {
            nav.querySelectorAll(".settings-nav-btn[data-settings-tab]").forEach((btn) => {
              btn.classList.toggle("active", btn.getAttribute("data-settings-tab") === nextTab);
            });
            syncSettingsNavThumb(true);
            const chipSpan = document.querySelector("#field-mode-chips .mode-filter-chip span");
            if (chipSpan) chipSpan.textContent = `设置 · ${TAB_LABELS[nextTab]}`;
            content.innerHTML = `<div class="settings-tab-pane slide-${dir}">${buildSettingsTabBody(nextTab)}</div>`;
            if (nextTab === "appearance") refreshAppearancePreviewOnly();
          } else {
            rerenderStage();
          }
          if (nextTab === "doctor") {
            void getDiagnosticsSummary()
              .then((sum) => {
                getState().diagnosticsSummary = sum;
                if (getState().settingsTab === "doctor") rerenderStage();
              })
              .catch(() => {});
          } else if (nextTab === "ai") {
            void autoSyncActiveModels(
              () => {
                const st = getState();
                if (st.view === "studio" && st.fieldMode === "settings" && st.settingsTab === "ai") {
                  rerenderStage();
                }
              },
              { force: !getState().gatewayProbe },
            );
            void Promise.all([detectAcpAdapters(), acpGetSessionStatus(), detectScienceSkills()])
              .then(([adapters, sess, skStatus]) => {
                const cur = getState();
                cur.acpAdapters = adapters;
                cur.acpSessionStatus = sess;
                cur.scienceSkillsStatus = skStatus;
                if (cur.settingsTab === "ai") rerenderStage();
              })
              .catch(() => {});
          }
        }
        break;
      }
      case "draft-follow-sys":
        toggleFollowSystemTheme(!d.follow_system_theme, true);
        break;
      case "draft-pol":
        d.theme = target.dataset.val === "dark" ? "dark" : "light";
        rerenderStage();
        break;
      case "draft-vtheme":
        d.visual_theme = target.dataset.val || "ascii-grass";
        rerenderStage();
        break;
      case "draft-latin-font":
        d.latin_font = target.dataset.val || "Source Serif 4";
        rerenderStage();
        break;
      case "draft-cjk-font":
        d.cjk_font = target.dataset.val || "Noto Serif SC";
        rerenderStage();
        break;
      case "draft-ui-size-preset": {
        const next = Math.max(12, Math.min(20, Math.round(Number(target.dataset.val) || 14)));
        d.ui_size = next;
        const slider = document.querySelector<HTMLInputElement>(
          'input[data-action="draft-ui-size"]',
        );
        if (slider) slider.value = String(next);
        refreshAppearancePreviewOnly();
        break;
      }
      case "draft-pangu":
        d.pangu_spacing = !d.pangu_spacing;
        rerenderStage();
        break;
      case "draft-pdf-warm-paper":
        d.pdf_warm_paper_in_dark = !d.pdf_warm_paper_in_dark;
        rerenderStage();
        break;
      case "custom-preset": {
        const pk = target.dataset.val || "blueleak";
        d.custom_theme.media_type = "gradient";
        d.custom_theme.gradient_preset = pk;
        d.custom_theme.accent_hex = CUSTOM_GRADIENT_PRESETS[pk]?.defaultAccent ?? "#0d6e9e";
        rerenderStage();
        break;
      }
      case "custom-restore-gradient":
        d.custom_theme.media_type = "gradient";
        d.custom_theme.media_hash = null;
        d.custom_theme.media_name = "";
        d.custom_theme.detected_luma = null;
        s.draftCustomMediaBlobUrl = null;
        rerenderStage();
        break;
      case "custom-filter":
        d.custom_theme.filter_mode = target.dataset.val || "veil";
        rerenderStage();
        break;
      case "custom-accent":
        d.custom_theme.accent_hex = target.dataset.val || "#0d6e9e";
        rerenderStage();
        break;
      case "pick-custom-media":
        void (async () => {
          try {
            const path = await pickCustomMediaDialog();
            if (!path) return;
            const meta = await importCustomMedia(path);
            const buf = await readCustomMediaBytes(meta.media_hash);
            const url = URL.createObjectURL(new Blob([buf], { type: meta.mime_type }));
            d.custom_theme.media_type = meta.media_type;
            d.custom_theme.media_hash = meta.media_hash;
            d.custom_theme.media_name = meta.media_name;
            d.custom_theme.persisted_local = true;
            d.custom_theme.detected_luma = null;
            s.draftCustomMediaBlobUrl = url;
            if (meta.media_type === "image") {
              const im = new Image();
              im.onload = () => {
                const res = analyzeCustomImageColors(im);
                if (res) {
                  d.custom_theme.detected_luma = Number(res.luma.toFixed(3));
                  d.custom_theme.accent_hex = res.accentHex;
                }
                rerenderStage();
              };
              im.src = url;
            } else {
              rerenderStage();
            }
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "appearance-reset":
        syncDraftFromApplied();
        rerenderStage();
        break;
      case "appearance-apply":
        void applyAppearanceDraft(rerenderStage);
        break;
      case "ai-mode": {
        const nextMode = target.dataset.val || "gateway";
        const ag = s.preferences.agent_config;
        ag.mode = nextMode;
        if (nextMode === "gateway") {
          ag.gateway_model = alignModelToBucket(
            ag.gateway_model || "gpt-4.1-mini",
            `gateway:${ag.gateway_kind || "auto"}`,
          );
          void autoSyncActiveModels(
            () => {
              rerenderStage();
              refreshAgentConfigPopoverUi();
            },
            { force: !s.gatewayProbe },
          );
        } else if (nextMode === "acp") {
          ag.acp_model = alignModelToBucket(ag.acp_model, `acp:${ag.acp_agent}`);
        } else if (nextMode === "local") {
          ag.local_model = alignModelToBucket(ag.local_model, `local:${ag.local_engine}`);
          void autoSyncActiveModels(
            () => {
              rerenderStage();
              refreshAgentConfigPopoverUi();
            },
            { force: true },
          );
        } else {
          ag.custom_model = alignModelToBucket(ag.custom_model, getActiveAgentBucket());
          void autoSyncActiveModels(
            () => {
              rerenderStage();
              refreshAgentConfigPopoverUi();
            },
            { force: true },
          );
        }
        s.testStatusAgent = "";
        updateGlobalBadges();
        rerenderStage();
        refreshAgentConfigPopoverUi();
        void persistPreferencesSafe();
        break;
      }
      case "ai-probe-gateways": {
        s.probingGateways = true;
        rerenderStage();
        void probeLocalGateways(s.sessionGatewayToken.trim() || null)
          .then((report) => {
            getState().probingGateways = false;
            syncGatewayProbeToState(report, { autoSelectModel: true });
            updateGlobalBadges();
            rerenderStage();
            refreshAgentConfigPopoverUi();
            showToast(report.message);
          })
          .catch((err) => {
            getState().probingGateways = false;
            rerenderStage();
            showToast(`探测本地网关失败：${parseIpcError(err).message}`);
          });
        break;
      }
      case "ai-select-gateway": {
        const gwId = target.dataset.gwId || "";
        const item = s.gatewayProbe?.gateways.find((g) => g.id === gwId);
        if (!item) break;
        const ag = s.preferences.agent_config;
        ag.mode = "gateway";
        ag.gateway_kind = item.kind;
        ag.gateway_protocol = item.protocol;
        ag.gateway_base_url = item.base_url;
        if (item.models.length > 0) {
          s.fetchedModels[`gateway:${item.kind}`] = item.models;
          if (!ag.gateway_model || !item.models.includes(ag.gateway_model)) {
            ag.gateway_model = item.models[0];
          }
        }
        updateGlobalBadges();
        rerenderStage();
        refreshAgentConfigPopoverUi();
        void persistPreferencesSafe();
        showToast(`已切换至 ${item.label}（${item.base_url}）`);
        break;
      }
      case "ai-gateway-protocol": {
        const ag = s.preferences.agent_config;
        const proto = target.dataset.val || "openai";
        ag.gateway_protocol = proto === "anthropic" || proto === "ollama" ? proto : "openai";
        updateGlobalBadges();
        rerenderStage();
        refreshAgentConfigPopoverUi();
        void persistPreferencesSafe();
        void autoSyncActiveModels(
          () => {
            rerenderStage();
            refreshAgentConfigPopoverUi();
          },
          { force: true },
        );
        break;
      }
      case "ai-toggle-gateway-token":
        s.showGatewayToken = !s.showGatewayToken;
        rerenderStage();
        break;
      case "ai-triage-model-clear":
        s.preferences.agent_config.triage_model = "";
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "save-gateway-token":
        void persistEncryptedSecretSlot("agent:gateway", s.sessionGatewayToken, rerenderStage, false);
        break;
      case "clear-gateway-token":
        void clearSecretKey("agent:gateway")
          .then((res) => {
            const st = getState();
            delete st.savedSecrets["agent:gateway"];
            st.sessionGatewayToken = "";
            st.secretCipherLabel = res.cipher_label;
            rerenderStage();
            showToast(res.message);
          })
          .catch((err) => showToast(parseIpcError(err).message));
        break;
      case "ai-acp-agent": {
        const ag = s.preferences.agent_config;
        const nextCmd = target.dataset.cmd || "dsh --profile acp";
        if (ag.acp_command !== nextCmd) {
          s.acpSessionStatus = null;
          void acpResetSession().catch(() => {});
        }
        ag.acp_agent = target.dataset.val || "dsh";
        ag.acp_command = nextCmd;
        ag.acp_model = alignModelToBucket(ag.acp_model, `acp:${ag.acp_agent}`);
        s.testStatusAgent = "";
        updateGlobalBadges();
        rerenderStage();
        refreshAgentConfigPopoverUi();
        void persistPreferencesSafe();
        break;
      }
      case "ai-local-engine": {
        const ag = s.preferences.agent_config;
        ag.local_engine = target.dataset.val || "ollama";
        ag.local_endpoint_url = target.dataset.url || "http://127.0.0.1:11434";
        ag.local_model = alignModelToBucket(ag.local_model, `local:${ag.local_engine}`);
        s.testStatusAgent = "";
        updateGlobalBadges();
        rerenderStage();
        refreshAgentConfigPopoverUi();
        void persistPreferencesSafe();
        break;
      }
      case "ai-custom-protocol": {
        const ag = s.preferences.agent_config;
        ag.custom_protocol = target.dataset.val === "anthropic" ? "anthropic" : "openai";
        ag.custom_model = alignModelToBucket(ag.custom_model, getActiveAgentBucket());
        s.testStatusAgent = "";
        updateGlobalBadges();
        rerenderStage();
        refreshAgentConfigPopoverUi();
        void persistPreferencesSafe();
        break;
      }
      case "ai-toggle-custom-key":
        s.showCustomApiKey = !s.showCustomApiKey;
        rerenderStage();
        break;
      case "ai-mcp-toggle":
        s.preferences.agent_config.mcp_server_enabled = !s.preferences.agent_config.mcp_server_enabled;
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "ai-approval":
        s.preferences.agent_config.approval_mode = target.dataset.val || "propose";
        s.preferences.agent_config.mcp_server_enabled =
          s.preferences.agent_config.approval_mode === "propose_mcp";
        pushActiveAcpConfigOption("mode", s.preferences.agent_config.approval_mode);
        updateGlobalBadges();
        rerenderStage();
        refreshAgentConfigPopoverUi();
        void persistPreferencesSafe();
        break;
      case "ai-anti-fragment":
        s.preferences.agent_config.anti_fragment = !s.preferences.agent_config.anti_fragment;
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "ai-min-cluster":
        s.preferences.agent_config.min_cluster = Math.max(2, Math.min(5, Number(target.dataset.val || 3)));
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "ai-max-categories":
        s.preferences.agent_config.max_categories = Math.max(1, Math.min(3, Number(target.dataset.val || 2)));
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "test-acp-handshake": {
        const cmd = s.preferences.agent_config.acp_command.trim();
        if (!cmd) {
          s.testStatusAgent = "请先填写 stdio 启动命令";
          rerenderStage();
          showToast(s.testStatusAgent);
          break;
        }
        s.testStatusAgent = "正在测试握手…";
        rerenderStage();
        void (async () => {
          try {
            const probe = await acpProbeAndListModels(cmd, false);
            s.acpLiveProbe = probe;
            if (probe.available) {
              s.acpSessionStatus = {
                active: true,
                command: probe.command,
                resolved_path: probe.resolved_path,
                workspace_dir: s.workspaceDir,
                session_id: probe.session_id,
                agent_name: probe.agent_name,
                agent_version: probe.agent_version,
                protocol_version: probe.protocol_version,
                turn_count: probe.turn_count,
                supports_close: probe.supports_close,
                models: probe.models,
                current_model_id: probe.current_model_id,
                config_options: probe.config_options,
              };
            }
            const bucket = `acp:${s.preferences.agent_config.acp_agent}`;
            if (probe.available && probe.models.length > 0) {
              const ids = probe.models.map((m) => m.id);
              s.fetchedModels[bucket] = ids;
              s.fetchedModelLabels[bucket] = Object.fromEntries(
                probe.models.map((m) => [m.id, m.name || m.id]),
              );
              s.modelFetchMeta[bucket] = `${probe.agent_name || "ACP Agent"} 常驻会话 (${ids.length} 项)`;
              if (!ids.includes(s.preferences.agent_config.acp_model)) {
                s.preferences.agent_config.acp_model = probe.current_model_id || ids[0];
                void persistPreferencesSafe();
              }
            }
            s.testStatusAgent = probe.available
              ? `${probe.reused_session ? "已连通（复用）" : "已连通"} · ${probe.agent_name} (${probe.models.length} 模型)`
              : probe.message;
            updateGlobalBadges();
            rerenderStage();
            refreshAgentConfigPopoverUi();
            showToast(probe.message);
          } catch (err) {
            const msg = parseIpcError(err).message;
            s.testStatusAgent = msg;
            rerenderStage();
            showToast(msg);
          }
        })();
        break;
      }
      case "reset-acp-session":
        void (async () => {
          try {
            await acpResetSession();
            s.acpSessionStatus = null;
            s.testStatusAgent = "已重置常驻 ACP 会话";
            rerenderStage();
            refreshAgentConfigPopoverUi();
            showToast(s.testStatusAgent);
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "refresh-acp-adapters":
        void (async () => {
          try {
            s.acpAdapters = await detectAcpAdapters();
            rerenderStage();
            showToast("已刷新 ACP 适配器本地状态");
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "refresh-science-skills":
        void (async () => {
          try {
            s.scienceSkillsStatus = await detectScienceSkills();
            rerenderStage();
            showToast("已刷新 Science Skills 状态");
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "install-science-skills":
        if (s.installingScienceSkills) break;
        s.installingScienceSkills = true;
        rerenderStage();
        void (async () => {
          try {
            const res = await installScienceSkills();
            s.scienceSkillsStatus = res.status;
            showToast(res.message);
          } catch (err) {
            showToast(parseIpcError(err).message);
          } finally {
            s.installingScienceSkills = false;
            rerenderStage();
          }
        })();
        break;
      case "toggle-science-skills":
        s.preferences.agent_config.science_skills_enabled =
          !s.preferences.agent_config.science_skills_enabled;
        void persistPreferencesSafe().then(async () => {
          s.scienceSkillsStatus = await detectScienceSkills().catch(() => s.scienceSkillsStatus);
          rerenderStage();
        });
        showToast(
          s.preferences.agent_config.science_skills_enabled
            ? "已启用 ACP 科研技能注入"
            : "已停用 ACP 科研技能注入",
        );
        break;
      case "toggle-science-skill-group": {
        const grp = target.dataset.group || "";
        if (!grp) break;
        const curGroups = new Set(s.preferences.agent_config.enabled_science_skill_groups ?? []);
        if (curGroups.has(grp)) {
          curGroups.delete(grp);
        } else {
          curGroups.add(grp);
        }
        s.preferences.agent_config.enabled_science_skill_groups = Array.from(curGroups);
        s.preferences.agent_config.enabled_science_skills = [];
        void persistPreferencesSafe().then(async () => {
          s.scienceSkillsStatus = await detectScienceSkills().catch(() => s.scienceSkillsStatus);
          rerenderStage();
        });
        break;
      }
      case "toggle-science-skills-list":
        s.scienceSkillsListOpen = !s.scienceSkillsListOpen;
        rerenderStage();
        break;
      case "install-acp-adapter": {
        const adapterId = target.dataset.adapterId || "";
        if (!adapterId || s.installingAcpAdapterId) break;
        s.installingAcpAdapterId = adapterId;
        rerenderStage();
        void (async () => {
          try {
            const res = await installAcpAdapter(adapterId);
            s.acpAdapters = res.adapters;
            s.installingAcpAdapterId = null;
            s.testStatusAgent = res.message;
            rerenderStage();
            showToast(res.message);
          } catch (err) {
            s.installingAcpAdapterId = null;
            rerenderStage();
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      }
      case "test-local-agent":
        void (async () => {
          const base = s.preferences.agent_config.local_endpoint_url.trim().replace(/\/$/, "");
          const isLoopback =
            base.toLowerCase().startsWith("http://127.0.0.1") ||
            base.toLowerCase().startsWith("http://localhost");
          let reachable = false;
          if (isLoopback) {
            const ctrl = new AbortController();
            const timer = window.setTimeout(() => ctrl.abort(), 900);
            try {
              const probeUrl =
                s.preferences.agent_config.local_engine === "ollama"
                  ? `${base}/api/tags`
                  : base.endsWith("/v1")
                    ? `${base}/models`
                    : `${base}/v1/models`;
              const res = await fetch(probeUrl, { signal: ctrl.signal });
              reachable = res.ok;
            } catch {
              reachable = false;
            } finally {
              window.clearTimeout(timer);
            }
          }
          s.testStatusAgent = reachable ? "本机模型服务已连通" : "本机服务未启动（可使用离线目录）";
          rerenderStage();
          showToast(s.testStatusAgent);
        })();
        break;
      case "save-custom-key":
        void persistEncryptedSecretSlot("agent:custom", s.sessionCustomApiKey, rerenderStage, false);
        break;
      case "clear-custom-key":
        void clearEncryptedSecretSlot("agent:custom", true, rerenderStage);
        break;
      case "test-custom-agent": {
        const ag = s.preferences.agent_config;
        const okUrl = /^https?:\/\/.+/.test(ag.custom_base_url.trim());
        const okKey = s.sessionCustomApiKey.trim().length > 0;
        if (okKey) {
          void persistEncryptedSecretSlot("agent:custom", s.sessionCustomApiKey, rerenderStage, true);
        }
        s.testStatusAgent = !okUrl
          ? "请填写有效 Base URL"
          : !okKey
            ? "未填写 API Key"
            : "端点就绪（Key 已加密保存）";
        rerenderStage();
        showToast(s.testStatusAgent);
        break;
      }
      case "tr-enabled":
        s.preferences.translator_config.enabled = !s.preferences.translator_config.enabled;
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "tr-service": {
        const nextSvc = target.dataset.val || "ollama";
        s.preferences.translator_config.service = nextSvc;
        const slot = getTranslatorSecretSlot(nextSvc);
        s.sessionTranslatorKey = slot ? (s.savedSecrets[slot] ?? "") : "";
        s.testStatusTranslator = "";
        rerenderStage();
        void persistPreferencesSafe();
        break;
      }
      case "tr-toggle-key":
        s.showPdf2zhKey = !s.showPdf2zhKey;
        rerenderStage();
        break;
      case "save-tr-key": {
        const slot = getTranslatorSecretSlot(s.preferences.translator_config.service);
        if (slot) {
          void persistEncryptedSecretSlot(slot, s.sessionTranslatorKey, rerenderStage, false);
        }
        break;
      }
      case "clear-tr-key": {
        const slot = getTranslatorSecretSlot(s.preferences.translator_config.service);
        if (slot) {
          void clearEncryptedSecretSlot(slot, false, rerenderStage);
        }
        break;
      }
      case "tr-skip-glossary":
        if (s.preferences.translator_config.service === "acp") break;
        s.preferences.translator_config.skip_auto_glossary =
          !s.preferences.translator_config.skip_auto_glossary;
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "tr-deepseek-no-thinking":
        s.preferences.translator_config.deepseek_disable_thinking =
          !s.preferences.translator_config.deepseek_disable_thinking;
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "tr-acp-agent":
        s.preferences.translator_config.acp_bridge_agent = target.dataset.val || "inherit";
        s.testStatusTranslator = "";
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "tr-acp-qps":
        s.preferences.translator_config.acp_bridge_qps = Math.max(
          1,
          Math.min(2, Number(target.dataset.val) || 1),
        );
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "tr-toggle-acp-cmd":
        s.showAdvancedAcpBridgeCmd = !s.showAdvancedAcpBridgeCmd;
        rerenderStage();
        break;
      case "test-translator-service":
        void (async () => {
          const tr = s.preferences.translator_config;
          if (tr.service === "acp") {
            const cmdOverride =
              tr.acp_bridge_command.trim() ||
              (tr.acp_bridge_agent === "dsh"
                ? "dsh --profile acp"
                : tr.acp_bridge_agent === "codex"
                  ? "npx -y @agentclientprotocol/codex-acp"
                  : tr.acp_bridge_agent === "claude"
                    ? "npx -y @agentclientprotocol/claude-agent-acp"
                    : tr.acp_bridge_agent === "gemini"
                      ? "gemini --experimental-acp"
                      : s.preferences.agent_config.acp_command.trim() || "dsh --profile acp");
            s.testStatusTranslator = "正在测试 ACP 握手…";
            rerenderStage();
            try {
              const probe = await acpProbeAndListModels(cmdOverride, false);
              s.testStatusTranslator = probe.available
                ? `ACP 就绪 · ${probe.agent_name || "代理"}`
                : `握手未通过：${probe.message}`;
            } catch (err) {
              s.testStatusTranslator = `握手失败：${parseIpcError(err).message}`;
            }
          } else if (
            tr.service === "siliconflowfree" ||
            tr.service === "google" ||
            tr.service === "bing"
          ) {
            s.testStatusTranslator = "正在实测通道可用性…";
            rerenderStage();
            try {
              const probe = await probeTranslatorService(tr.service);
              s.testStatusTranslator = probe.message;
              rerenderStage();
              showToast(
                probe.recommendation ? `${probe.message} · ${probe.recommendation}` : probe.message,
              );
              return;
            } catch (err) {
              s.testStatusTranslator = `探测失败：${parseIpcError(err).message}`;
            }
          } else if (tr.service === "ollama") {
            const base = tr.ollama_url.trim().replace(/\/$/, "");
            let ok = false;
            if (
              base.toLowerCase().startsWith("http://127.0.0.1") ||
              base.toLowerCase().startsWith("http://localhost")
            ) {
              const ctrl = new AbortController();
              const timer = window.setTimeout(() => ctrl.abort(), 900);
              try {
                const res = await fetch(`${base}/api/tags`, { signal: ctrl.signal });
                ok = res.ok;
              } catch {
                ok = false;
              } finally {
                window.clearTimeout(timer);
              }
            }
            s.testStatusTranslator = ok ? "Ollama 本地已连通" : "本机 Ollama 未启动";
          } else {
            const hasKey = s.sessionTranslatorKey.trim().length > 0;
            const slot = getTranslatorSecretSlot(tr.service);
            if (hasKey && slot) {
              await persistEncryptedSecretSlot(slot, s.sessionTranslatorKey, rerenderStage, true);
            }
            s.testStatusTranslator = hasKey
              ? "配置就绪（Key 已本机加密保存）"
              : "未填写 API Key";
          }
          rerenderStage();
          showToast(s.testStatusTranslator);
        })();
        break;
      case "tr-layout":
        s.preferences.translator_config.output_layout = target.dataset.val || "mono";
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "tr-deepl-tier":
        s.preferences.translator_config.deepl_tier = target.dataset.val || "free";
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "tr-auto-sibling":
        s.preferences.translator_config.auto_detect_sibling =
          !s.preferences.translator_config.auto_detect_sibling;
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "tr-toggle-cli":
        s.showAdvancedTranslatorCli = !s.showAdvancedTranslatorCli;
        rerenderStage();
        break;
      case "detect-sidecar":
        void (async () => {
          try {
            const customPath = s.preferences.translator_config.custom_cli_path.trim();
            const res = await detectTranslatorSidecar(customPath || undefined);
            s.sidecarProbe = res;
            rerenderStage();
            showToast(res.message);
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "toggle-sidecar-installer":
        s.showSidecarInstaller = !s.showSidecarInstaller;
        rerenderStage();
        break;
      case "set-sidecar-source": {
        const val = target.dataset.val;
        if (val === "auto" || val === "mirror" || val === "direct") {
          s.sidecarSourceMode = val;
          rerenderStage();
        }
        break;
      }
      case "install-sidecar": {
        const method = target.dataset.method || "pypi-venv";
        if (s.installingSidecarMethod) break;
        s.installingSidecarMethod = method;
        s.sidecarProgress = {
          stage: "connecting",
          method,
          source_label: s.sidecarSourceMode,
          downloaded_bytes: 0,
          total_bytes: null,
          percent: 5,
          speed_bps: 0,
          eta_secs: null,
          message: "准备连接下载源…",
        };
        rerenderStage();
        void (async () => {
          try {
            const res = await installTranslatorSidecar(method, s.sidecarSourceMode, null);
            s.lastSidecarInstall = res;
            s.sidecarProbe = res.probe;
            s.installingSidecarMethod = null;
            rerenderStage();
            showToast(res.message);
          } catch (err) {
            s.installingSidecarMethod = null;
            rerenderStage();
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      }
      case "import-sidecar-zip":
        if (s.installingSidecarMethod) break;
        void (async () => {
          const zipPath = await pickLocalZipDialog();
          if (!zipPath) return;
          s.installingSidecarMethod = "local-zip";
          s.sidecarProgress = {
            stage: "verifying",
            method: "local-zip",
            source_label: "本地 ZIP 文件",
            downloaded_bytes: 0,
            total_bytes: null,
            percent: 60,
            speed_bps: 0,
            eta_secs: null,
            message: "正在校验并解压本地 ZIP 翻译引擎…",
          };
          rerenderStage();
          try {
            const res = await installTranslatorSidecar("local-zip", "direct", zipPath);
            s.lastSidecarInstall = res;
            s.sidecarProbe = res.probe;
            s.installingSidecarMethod = null;
            rerenderStage();
            showToast(res.message);
          } catch (err) {
            s.installingSidecarMethod = null;
            rerenderStage();
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "cancel-sidecar-install":
        void (async () => {
          try {
            await cancelSidecarInstall();
            showToast("正在取消翻译引擎下载…");
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "zotero-toggle":
        s.preferences.zotero_enabled = !s.preferences.zotero_enabled;
        updateGlobalBadges();
        rerenderStage();
        void persistPreferencesSafe();
        if (s.preferences.zotero_enabled) {
          void probeZoteroLocal()
            .then((probe) => {
              const cur = getState();
              cur.zoteroProbe = probe;
              cur.testStatusZotero = probe.message;
              if (probe.running) {
                cur.preferences.zotero_port = String(probe.port);
              }
              rerenderStage();
            })
            .catch(() => {});
        }
        break;
      case "toggle-zotero-advanced-port":
        s.showAdvancedZoteroPort = !s.showAdvancedZoteroPort;
        rerenderStage();
        break;
      case "test-zotero-conn":
        s.testStatusZotero = "正在自动检测 Zotero…";
        rerenderStage();
        void (async () => {
          try {
            const probe = await probeZoteroLocal();
            s.zoteroProbe = probe;
            s.testStatusZotero = probe.message;
            if (probe.running) {
              s.preferences.zotero_port = String(probe.port);
            }
            rerenderStage();
            showToast(probe.message);
          } catch (err) {
            const msg = parseIpcError(err).message;
            s.testStatusZotero = msg;
            rerenderStage();
            showToast(msg);
          }
        })();
        break;
      case "test-zotero-explicit-port":
        void (async () => {
          const port = Number(s.preferences.zotero_port.trim());
          if (!Number.isInteger(port) || port < 1 || port > 65535) {
            s.testStatusZotero = "端口号须在 1 到 65535 之间";
            rerenderStage();
            showToast(s.testStatusZotero);
            return;
          }
          try {
            const probe = await probeZoteroLocal(port);
            s.zoteroProbe = probe;
            s.testStatusZotero = probe.message;
            rerenderStage();
            showToast(probe.message);
          } catch (err) {
            const msg = parseIpcError(err).message;
            s.testStatusZotero = msg;
            rerenderStage();
            showToast(msg);
          }
        })();
        break;
      case "open-zotero-import":
        void openZoteroImportModal(Number(s.preferences.zotero_port.trim()) || 23119);
        break;
      case "zotero-jasminum":
        s.preferences.auto_jasminum = !s.preferences.auto_jasminum;
        rerenderStage();
        void persistPreferencesSafe();
        break;
      case "save-prefs-now":
        void (async () => {
          try {
            s.preferences = await savePreferences(s.preferences);
            updateGlobalBadges();
            refreshAgentConfigPopoverUi();
            showToast("设置已持久化保存");
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "run-doctor":
        void (async () => {
          try {
            s.doctor = await runDoctor();
            s.diagnosticsSummary = await getDiagnosticsSummary();
            rerenderStage();
            showToast(
              `存储体检通过：${s.doctor.backend} · Schema v${s.doctor.schema_version} · integrity_ok = ${s.doctor.integrity_ok}`,
            );
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "diag-toggle-logging":
        s.preferences.diagnostic_session_logging = !s.preferences.diagnostic_session_logging;
        void (async () => {
          try {
            s.preferences = await savePreferences(s.preferences);
            s.diagnosticsSummary = await getDiagnosticsSummary();
            rerenderStage();
            showToast(
              s.preferences.diagnostic_session_logging
                ? "已开启本次会话诊断日志"
                : "已暂停记录本次会话诊断日志",
            );
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "diag-refresh":
        void (async () => {
          try {
            s.diagnosticsSummary = await getDiagnosticsSummary();
            rerenderStage();
            showToast(`已刷新本次会话日志（共 ${s.diagnosticsSummary.total_entries} 条）`);
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "diag-clear":
        void (async () => {
          try {
            await clearSessionDiagnostics();
            s.diagnosticsSummary = await getDiagnosticsSummary();
            s.lastDiagnosticExport = null;
            rerenderStage();
            showToast("已清空当前会话内存与当前会话日志文件");
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "diag-toggle-module": {
        const mod = target.dataset.mod || "";
        if (!mod) {
          s.diagnosticExportModules = [];
        } else if (s.diagnosticExportModules.includes(mod)) {
          s.diagnosticExportModules = s.diagnosticExportModules.filter((m) => m !== mod);
        } else {
          s.diagnosticExportModules = [...s.diagnosticExportModules, mod];
        }
        rerenderStage();
        break;
      }
      case "diag-export":
        void (async () => {
          try {
            const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
            const mods = [...s.diagnosticExportModules];
            const scopeTag = mods.length > 0 ? mods.join("-") : "all";
            const fileName = `rla-diagnostics-${scopeTag}-${stamp}.json`;
            const targetPath = isTauriRuntime()
              ? await pickSaveDiagnosticDialog(fileName)
              : `browser-preview://${fileName}`;
            if (!targetPath) return;
            const receipt = await exportDiagnosticLog(mods, targetPath);
            s.lastDiagnosticExport = receipt;
            s.diagnosticsSummary = await getDiagnosticsSummary();
            rerenderStage();
            showToast(`诊断日志已导出（${receipt.entry_count} 条，SHA-256 ${receipt.sha256_hex.slice(0, 10)}…）`);
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "load-demo-data":
        void (async () => {
          try {
            const snap = await loadDemoData();
            const demoOpId = snap.op_logs[0]?.op_id;
            applyWorkspaceSnapshot(snap);
            updateGlobalBadges();
            rerenderStage();
            showToast(
              "已载入 8 篇示例文献（支持一键撤销）",
              demoOpId
                ? () => {
                    void undoOperation(demoOpId).then(async () => {
                      applyWorkspaceSnapshot(await getWorkspaceSnapshot());
                      updateGlobalBadges();
                      rerenderStage();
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
      case "ws-toggle-subfolder":
        s.workspaceCreateSubfolder = !s.workspaceCreateSubfolder;
        rerenderStage();
        break;
      case "restore-default-workspace":
        void (async () => {
          try {
            const snap = await switchWorkspace(s.defaultWorkspaceDir, {
              createSubfolder: false,
            });
            applyWorkspaceSnapshot(snap);
            applyGlobalAppearanceVars();
            updateGlobalBadges();
            rerenderStage();
            showToast(`已恢复默认文档工作区：${snap.workspace_dir}`);
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "pick-workspace":
        void (async () => {
          try {
            const dir = await pickWorkspaceDirDialog();
            if (!dir) return;
            const opts = {
              createSubfolder: s.workspaceCreateSubfolder,
              subfolderName: s.workspaceSubfolderName,
            };
            let resolvedDir = dir;
            try {
              resolvedDir = await previewWorkspaceTarget(dir, opts);
              const snap = await switchWorkspace(dir, opts);
              applyWorkspaceSnapshot(snap);
              applyGlobalAppearanceVars();
              updateGlobalBadges();
              rerenderStage();
              showToast(`已切换工作区：${snap.workspace_dir}`);
            } catch (err) {
              const parsed = parseIpcError(err);
              if (parsed.code === "SchemaVersionMismatch") {
                s.pendingMigrationDir = resolvedDir;
                s.pendingMigrationError = parsed.message;
                rerenderStage();
              } else {
                showToast(parsed.message);
              }
            }
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "confirm-upgrade-v2":
        if (s.pendingMigrationDir) {
          const targetDir = s.pendingMigrationDir;
          void (async () => {
            try {
              const res = await upgradeWorkspaceV1ToV2(targetDir);
              applyWorkspaceSnapshot(res.snapshot);
              applyGlobalAppearanceVars();
              updateGlobalBadges();
              rerenderStage();
              showToast(`已备份至 ${res.backup_path} 并升级到 Schema v2`);
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      case "cancel-upgrade-v2":
        s.pendingMigrationDir = null;
        s.pendingMigrationError = "";
        rerenderStage();
        break;
      case "window-toggle-close-to-tray":
        s.preferences.close_to_tray = !s.preferences.close_to_tray;
        rerenderStage();
        void persistPreferencesSafe();
        showToast(
          s.preferences.close_to_tray
            ? "已开启托盘驻留：点击 × 将隐藏至系统托盘并渐进休眠"
            : "已设为默认直接退出：点击 × 将彻底关闭应用",
        );
        break;
      case "updater-toggle-auto":
        s.preferences.check_updates_on_startup = !s.preferences.check_updates_on_startup;
        void (async () => {
          try {
            s.preferences = await savePreferences(s.preferences);
            rerenderStage();
            showToast(
              s.preferences.check_updates_on_startup
                ? "已开启启动时自动检查更新"
                : "已关闭启动时自动检查更新（保持启动阶段零更新联网）",
            );
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "updater-check":
        void checkForAppUpdate({
          silent: false,
          onStateChange: () => {
            if (getState().view === "studio" && getState().fieldMode === "settings" && getState().settingsTab === "about") {
              rerenderStage();
            }
          },
        });
        break;
      case "updater-install":
        void downloadAndInstallPendingUpdate(() => {
          if (getState().view === "studio" && getState().fieldMode === "settings" && getState().settingsTab === "about") {
            rerenderStage();
          }
        });
        break;
      case "updater-relaunch":
        void relaunchForUpdate();
        break;
      case "toggle-about-changelog-history": {
        s.aboutChangelogHistoryOpen = !s.aboutChangelogHistoryOpen;
        const btn = document.getElementById("about-changelog-history-toggle");
        const wrap = document.getElementById("about-changelog-history-body");
        if (btn) {
          btn.setAttribute("aria-expanded", String(s.aboutChangelogHistoryOpen));
          const hint = btn.querySelector(".rs-collapse-hint");
          if (hint) {
            hint.textContent = s.aboutChangelogHistoryOpen ? "收起" : "展开";
          }
        }
        if (wrap) {
          wrap.classList.toggle("collapsed", !s.aboutChangelogHistoryOpen);
        }
        break;
      }
    }
  });

  root.addEventListener("input", (e) => {
    const target = e.target as HTMLInputElement | null;
    if (!target) return;
    const action = target.dataset.action;
    if (!action) return;
    const s = getState();
    const d = s.draftAppearance;

    switch (action) {
      case "draft-bg-motion":
        d.bg_motion = Number(target.value);
        refreshAppearancePreviewOnly();
        break;
      case "draft-ui-size":
        d.ui_size = Number(target.value);
        refreshAppearancePreviewOnly();
        break;
      case "draft-leading":
        d.read_leading = Number(target.value);
        refreshAppearancePreviewOnly();
        break;
      case "draft-custom-blur":
        d.custom_theme.blur_px = Number(target.value);
        refreshAppearancePreviewOnly();
        break;
      case "draft-custom-veil":
        d.custom_theme.veil_opacity = Number(target.value);
        refreshAppearancePreviewOnly();
        break;
      case "draft-custom-grain":
        d.custom_theme.grain = Number(target.value);
        refreshAppearancePreviewOnly();
        break;
      case "ai-gateway-url":
        s.preferences.agent_config.gateway_base_url = target.value;
        break;
      case "ai-gateway-token":
        s.sessionGatewayToken = target.value;
        break;
      case "ai-triage-model":
        s.preferences.agent_config.triage_model = target.value;
        break;
      case "ai-acp-command":
        s.preferences.agent_config.acp_command = target.value;
        break;
      case "ai-local-url":
        s.preferences.agent_config.local_endpoint_url = target.value;
        break;
      case "ai-custom-url":
        s.preferences.agent_config.custom_base_url = target.value;
        break;
      case "ai-custom-key":
        s.sessionCustomApiKey = target.value;
        break;
      case "tr-ollama-url":
        s.preferences.translator_config.ollama_url = target.value;
        break;
      case "tr-deepseek-url":
        s.preferences.translator_config.deepseek_url = target.value;
        break;
      case "tr-openai-url":
        s.preferences.translator_config.openai_url = target.value;
        break;
      case "tr-session-key":
        s.sessionTranslatorKey = target.value;
        break;
      case "tr-acp-model":
        s.preferences.translator_config.acp_bridge_model = target.value;
        break;
      case "tr-acp-command":
        s.preferences.translator_config.acp_bridge_command = target.value;
        break;
      case "tr-custom-cli":
        s.preferences.translator_config.custom_cli_path = target.value;
        break;
      case "ws-subfolder-name":
        s.workspaceSubfolderName = target.value;
        break;
      case "zotero-port":
        s.preferences.zotero_port = target.value;
        break;
      case "obsidian-vault":
        s.preferences.obsidian_vault = target.value;
        break;
    }
  });

  bindModelAndEffortEvents(root, () => {
    rerenderStage();
    refreshAgentConfigPopoverUi();
  });

  root.addEventListener("change", (e) => {
    const target = e.target as HTMLInputElement | null;
    if (!target) return;
    const action = target.dataset.action;
    const s = getState();
    const d = s.draftAppearance;
    if (action === "custom-accent-picker") {
      d.custom_theme.accent_hex = target.value;
      rerenderStage();
    } else if (action === "upload-custom-file") {
      const file = target.files?.[0];
      if (!file) return;
      const isVid = file.type.startsWith("video/");
      const url = URL.createObjectURL(file);
      d.custom_theme.media_type = isVid ? "video" : "image";
      d.custom_theme.media_name = file.name;
      d.custom_theme.detected_luma = null;
      s.draftCustomMediaBlobUrl = url;
      if (!isVid) {
        const im = new Image();
        im.onload = () => {
          const res = analyzeCustomImageColors(im);
          if (res) {
            d.custom_theme.detected_luma = Number(res.luma.toFixed(3));
            d.custom_theme.accent_hex = res.accentHex;
          }
          rerenderStage();
        };
        im.src = url;
      } else {
        rerenderStage();
      }
    } else if (action === "ai-gateway-url") {
      updateGlobalBadges();
      refreshAgentConfigPopoverUi();
      void persistPreferencesSafe();
      void autoSyncActiveModels(
        () => {
          rerenderStage();
          refreshAgentConfigPopoverUi();
        },
        { force: true },
      );
    } else if (action === "ai-local-url") {
      updateGlobalBadges();
      refreshAgentConfigPopoverUi();
      void persistPreferencesSafe();
      void autoSyncActiveModels(
        () => {
          rerenderStage();
          refreshAgentConfigPopoverUi();
        },
        { force: true },
      );
    } else if (action === "ai-triage-model") {
      updateGlobalBadges();
      refreshAgentConfigPopoverUi();
      void persistPreferencesSafe();
    } else if (action === "ai-gateway-token") {
      void persistEncryptedSecretSlot("agent:gateway", target.value, rerenderStage, true);
    } else if (action === "ai-custom-url") {
      s.preferences.agent_config.custom_model = alignModelToBucket(
        s.preferences.agent_config.custom_model,
        getActiveAgentBucket(),
      );
      updateGlobalBadges();
      rerenderStage();
      refreshAgentConfigPopoverUi();
      void persistPreferencesSafe();
      void autoSyncActiveModels(
        () => {
          rerenderStage();
          refreshAgentConfigPopoverUi();
        },
        { force: true },
      );
    } else if (action === "ai-custom-key") {
      void persistEncryptedSecretSlot("agent:custom", target.value, rerenderStage, true);
    } else if (action === "tr-session-key") {
      const slot = getTranslatorSecretSlot(s.preferences.translator_config.service);
      if (slot) {
        void persistEncryptedSecretSlot(slot, target.value, rerenderStage, true);
      }
    }
  });
}

async function applyAppearanceDraft(rerenderStage: () => void): Promise<void> {
  const s = getState();
  const d = s.draftAppearance;
  s.preferences.theme = d.follow_system_theme ? getSystemPolarity() : d.theme;
  s.preferences.follow_system_theme = d.follow_system_theme;
  s.preferences.visual_theme = d.visual_theme;
  s.preferences.bg_motion = d.bg_motion;
  s.preferences.latin_font = d.latin_font;
  s.preferences.cjk_font = d.cjk_font;
  s.preferences.ui_size = d.ui_size;
  s.preferences.read_leading = d.read_leading;
  s.preferences.pangu_spacing = d.pangu_spacing;
  s.preferences.pdf_warm_paper_in_dark = d.pdf_warm_paper_in_dark;
  s.preferences.custom_theme = structuredClone(d.custom_theme);
  s.customMediaBlobUrl = s.draftCustomMediaBlobUrl;
  s.toolsOpenBranch = null;
  s.toolsOpenPolarityFor = null;

  applyGlobalAppearanceVars(() => {
    // Re-sync CSS surface polarity once background media luminance completes
    applyGlobalAppearanceVars();
  });
  updateGlobalBadges();
  try {
    s.preferences = await savePreferences(s.preferences);
    const snap = await getWorkspaceSnapshot();
    applyWorkspaceSnapshot(snap);
  } catch (err) {
    showToast(parseIpcError(err).message);
    return;
  }
  rerenderStage();
  showToast("外观与主题已应用到全局");
}
