import {
  getWorkspaceSnapshot,
  isTauriRuntime,
  loadDemoData,
  parseIpcError,
  pickWorkspaceDirDialog,
  previewWorkspaceTarget,
  savePreferences,
  switchWorkspace,
  undoOperation,
  upgradeWorkspaceV1ToV2,
} from "../ipc";
import { applyGlobalAppearanceVars } from "../renderers/themeManager";
import { getSystemPolarity, THEME_TOKENS } from "../renderers/themeTokens";
import {
  applyWorkspaceSnapshot,
  getState,
  showToast,
  SVG_CLOSE,
  SVG_MOON,
  SVG_SUN,
  syncDraftFromApplied,
} from "../state/store";
import { escapeAttr, escapeHtml } from "../utils/html";
import { openSettingsDetail, selectFieldMode, updateGlobalBadges } from "./navigation";
import { renderFieldStageOnly } from "./studio";
import { openZoteroImportModal } from "./zoteroImportModal";

const ONBOARDING_THEMES = [
  { key: "ascii-grass", name: "草丝微风（默认）", desc: "动态字符微风拂过草坡", color: "#589836" },
  {
    key: "grad-blue-leak",
    name: "沧蓝漏光",
    desc: "光学横纹与深海柔光漏光",
    color: "linear-gradient(135deg, #06719b, #7fd4ff)",
  },
  { key: "meadow", name: "晴日草地", desc: "彩铅草坡与草地割字", color: "#4c8233" },
  { key: "paper", name: "静默暖纸", desc: "无动态背景，纯净纸面专注", color: "#b55d35" },
  { key: "ascii-koi", name: "墨池游鲤", desc: "像素格网光影与池面波纹", color: "#d64e1c" },
  {
    key: "grad-fractal-glass",
    name: "棱镜玻璃",
    desc: "竖向分形折射与紫蓝光穹",
    color: "linear-gradient(135deg, #1b31c8, #8c82ff)",
  },
];

async function markOnboardingDone(after?: () => void): Promise<void> {
  const s = getState();
  s.onboardingOpen = false;
  s.preferences.onboarding_done = true;
  const overlay = document.getElementById("onboarding-overlay");
  if (overlay) {
    overlay.classList.remove("open");
    overlay.setAttribute("aria-hidden", "true");
  }
  try {
    s.preferences = await savePreferences(s.preferences);
  } catch {
    // Non-fatal in preview mode
  }
  after?.();
}

export function goOnboardingStep(nextStep: number): void {
  const s = getState();
  const clamped = Math.max(0, Math.min(4, nextStep));
  if (clamped === s.onboardingStep) return;
  s.onboardingDir = clamped > s.onboardingStep ? "next" : "prev";
  s.onboardingStep = clamped;
  renderOnboardingOverlay(true);
}

export function closeOnboarding(after?: () => void): void {
  void markOnboardingDone(after);
}

export function renderOnboardingOverlay(animateStep = false): void {
  const overlay = document.getElementById("onboarding-overlay");
  if (!overlay) return;
  const s = getState();
  if (!s.onboardingOpen) {
    overlay.classList.remove("open");
    overlay.setAttribute("aria-hidden", "true");
    return;
  }

  const step = s.onboardingStep;
  const stepLabel = `0${step + 1} / 05`;
  const dirClass = s.onboardingDir === "prev" ? "step-backward" : "step-forward";
  const paneCls = animateStep ? `onboarding-step-pane ${dirClass}` : "onboarding-step-pane";

  let bodyHtml = "";
  if (step === 0) {
    bodyHtml = `
      <div class="${paneCls}">
        <div>
          <div class="ob-hero-brand">RLA</div>
          <div class="ob-hero-tag">Keep what you read.</div>
        </div>
        <div>
          <h2 class="ob-title" id="onboarding-title">本地优先的科研文献研究工作台</h2>
          <p class="ob-desc" style="margin-top:6px;">
            在这里管理文献、阅读 PDF 原文与个人批注。核心能力独立运行，无需预先安装其他文献软件或命令行工具。
          </p>
        </div>
        <div class="ob-feature-grid">
          <div class="ob-feature-card">
            <div class="ob-feature-icon">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20"/></svg>
            </div>
            <div class="ob-feature-title">本地独立文献库</div>
            <div class="ob-feature-desc">本地建库、多级专题与 PDF 导入独立运行，Zotero 仅作按需只读连接。</div>
          </div>
          <div class="ob-feature-card">
            <div class="ob-feature-icon">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="16" rx="2"/><line x1="12" y1="4" x2="12" y2="20"/></svg>
            </div>
            <div class="ob-feature-title">双语对照预留接口</div>
            <div class="ob-feature-desc">已预留独立 Sidecar 版面保留翻译接口，可预先配置模型引擎与输出版式。</div>
          </div>
          <div class="ob-feature-card">
            <div class="ob-feature-icon">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
            </div>
            <div class="ob-feature-title">笔记归属严格隔离</div>
            <div class="ob-feature-desc">原始 PDF、高亮与手写笔记留在本地；写前生成 SHA-256 快照并支持撤销。</div>
          </div>
        </div>
      </div>`;
  } else if (step === 1) {
    const isDefaultWs = s.workspaceDir === s.defaultWorkspaceDir;
    bodyHtml = `
      <div class="${paneCls}">
        <div>
          <h2 class="ob-title" id="onboarding-title">设置本地工作区位置</h2>
          <p class="ob-desc" style="margin-top:4px;">Windows 与 macOS 均默认置于用户「文档」目录下的 RLA 文件夹；切换其他位置时默认新建项目子文件夹，避免散落文件。</p>
        </div>
        <div class="dynamic-subpanel">
          <div class="setting-row" style="border-top:none; padding-top:0;">
            <div style="min-width:0; flex:1;">
              <div class="setting-label">当前工作区路径</div>
              <div id="ob-workspace-path" style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink); font-family:var(--font-mono); margin-top:3px; word-break:break-all;">${escapeHtml(s.workspaceDir)}</div>
              <div style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-muted); font-family:var(--font-mono); margin-top:2px; word-break:break-all;">系统默认文档目录：${escapeHtml(s.defaultWorkspaceDir)}</div>
            </div>
            <div style="display:flex; gap:6px; flex-wrap:wrap; flex-shrink:0;">
              ${isTauriRuntime() ? `<button type="button" class="btn sm primary" id="ob-pick-workspace-btn" data-ob-action="pick-workspace">选择其他目录</button>` : ""}
              ${
                isDefaultWs
                  ? `<span class="pill sage">已使用默认文档位置</span>`
                  : `<button type="button" class="btn sm" id="ob-restore-workspace-btn" data-ob-action="restore-workspace">恢复默认文档目录</button>`
              }
            </div>
          </div>
          <div class="setting-row">
            <div>
              <div class="setting-label">切换工作区时默认新建项目子文件夹</div>
              <div class="setting-desc">若所选目录已包含 rla.sqlite3 或同名目录，则直接打开，不再重复嵌套</div>
            </div>
            <button type="button" class="switch ${s.workspaceCreateSubfolder ? "on" : ""}" role="switch" aria-checked="${s.workspaceCreateSubfolder}" aria-label="切换工作区时默认新建项目子文件夹" id="ob-ws-subfolder-switch" data-ob-action="ws-toggle-subfolder"></button>
          </div>
          ${
            s.workspaceCreateSubfolder
              ? `<div class="form-field">
                  <label class="form-label">项目子文件夹名称</label>
                  <input type="text" class="field-input" id="ob-ws-subfolder-input" spellcheck="false" style="max-width:240px;" placeholder="RLA" value="${escapeAttr(s.workspaceSubfolderName)}" data-ob-input="ws-subfolder-name" />
                </div>`
              : ""
          }
          ${
            !isTauriRuntime()
              ? `<div class="form-field">
                  <label class="form-label">切换目标目录（浏览器预览验证）</label>
                  <div class="secret-wrap">
                    <input type="text" class="field-input" id="ob-preview-dir-input" spellcheck="false" placeholder="例如 D:\\Research" value="" />
                    <button type="button" class="btn sm primary" id="ob-apply-preview-dir-btn" data-ob-action="apply-preview-dir">切换测试目录</button>
                  </div>
                </div>`
              : ""
          }
          <div class="setting-row">
            <div style="min-width:0; flex:1;">
              <div class="setting-label">当前文献库（${s.papers.length} 篇）</div>
              <div class="setting-desc">当前工作区共 ${s.papers.length} 篇文献（新建工作区默认为空库，可随时导入本地 PDF 或按需载入示例）</div>
            </div>
            <button type="button" class="btn sm" id="ob-load-demo-btn" ${s.papers.some((p) => p.id === "p01") ? "disabled" : ""} data-ob-action="load-demo-data">${s.papers.some((p) => p.id === "p01") ? "已载入示例文献" : "载入 8 篇示例文献（可撤销）"}</button>
          </div>
          ${
            s.zoteroProbe?.running
              ? `<div class="setting-row" id="ob-zotero-banner">
                  <div style="min-width:0; flex:1;">
                    <div class="setting-label">检测到本机 Zotero 10 正在运行（127.0.0.1:${s.zoteroProbe.port}）</div>
                    <div class="setting-desc">仅只读预览并由你勾选专题与文献，不修改 Zotero 原库</div>
                  </div>
                  <button type="button" class="btn sm primary" id="ob-zotero-preview-btn" data-ob-action="open-zotero-import">预览并勾选导入...</button>
                </div>`
              : ""
          }
          ${
            s.pendingMigrationDir
              ? `<div class="dynamic-subpanel" style="margin-top:6px;">
                  <div style="font-size:calc(12.5px * var(--ui-scale, 1)); font-weight:600;">检测到旧版 v1 工作区，需要显式备份升级</div>
                  <div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px;">${escapeHtml(s.pendingMigrationError)}</div>
                  <div style="display:flex; gap:8px; margin-top:6px;">
                    <button type="button" class="btn sm primary" data-ob-action="confirm-upgrade-v2">先自动备份并升级到 v2</button>
                    <button type="button" class="btn sm" data-ob-action="cancel-upgrade-v2">取消</button>
                  </div>
                </div>`
              : ""
          }
        </div>
      </div>`;
  } else if (step === 2) {
    const prefs = s.preferences;
    const polarityMode = prefs.follow_system_theme ? "system" : prefs.theme;
    bodyHtml = `
      <div class="${paneCls}">
        <div>
          <h2 class="ob-title" id="onboarding-title">选择全局视觉主题</h2>
          <p class="ob-desc" style="margin-top:4px;">选择主题或切换日夜极性，背景画布立即更新，也可稍后在工具箱或设置中微调。</p>
        </div>
        <div class="ob-theme-grid">
          ${ONBOARDING_THEMES.map((t) => {
            const isSel = prefs.visual_theme === t.key;
            return `
              <button type="button" class="ob-theme-card ${isSel ? "active" : ""}" data-ob-action="theme" data-val="${t.key}">
                <div style="min-width:0;">
                  <div style="font-size:calc(13px * var(--ui-scale, 1)); font-weight:600; display:flex; align-items:center; gap:6px;">
                    <span>${t.name}</span>
                    ${isSel ? `<span class="pill sage">当前</span>` : ""}
                  </div>
                  <div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:3px;">${t.desc}</div>
                </div>
                <span class="ob-swatch" style="background:${t.color};"></span>
              </button>`;
          }).join("")}
        </div>
        <div class="ob-polarity-bar">
          <div>
            <div style="font-size:calc(12.5px * var(--ui-scale, 1)); font-weight:600;">明暗极性</div>
            <div style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-muted);">支持固定日间或暗夜，或跟随系统切换</div>
          </div>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            <button type="button" class="btn sm ${polarityMode === "light" ? "primary" : ""}" data-ob-action="pol" data-val="light">${SVG_SUN} 日间晴朗</button>
            <button type="button" class="btn sm ${polarityMode === "dark" ? "primary" : ""}" data-ob-action="pol" data-val="dark">${SVG_MOON} 暗夜微光</button>
            <button type="button" class="btn sm ${polarityMode === "system" ? "primary" : ""}" data-ob-action="pol" data-val="system">跟随系统</button>
          </div>
        </div>
      </div>`;
  } else if (step === 3) {
    bodyHtml = `
      <div class="${paneCls}">
        <div>
          <h2 class="ob-title" id="onboarding-title">四边空间与工作区导航</h2>
          <p class="ob-desc" style="margin-top:4px;">主界面保持留白：左右边缘收纳不同阅读阶段的文献，悬停或点击展开。</p>
        </div>
        <div class="ob-spatial-map">
          <div class="ob-spatial-grid">
            <div class="ob-spatial-rail">
              <div class="ob-spatial-zone">
                <strong>文献库 · 全部归档</strong>
                <span>按多级专题浏览全库，本地独立筛选。</span>
              </div>
              <div class="ob-spatial-zone">
                <strong>待整理 · 新导入区</strong>
                <span>存放待分类 PDF 与新入库文献，支持由 Agent 生成可撤销归档方案。</span>
              </div>
            </div>
            <div class="ob-spatial-center">
              <div style="font-family:var(--font-display); font-size:calc(18px * var(--ui-scale, 1)); letter-spacing:0.16em;">RLA</div>
              <div style="padding:4px 10px; border-radius:999px; background:var(--bg-canvas); border:1px solid var(--border); font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted);">居中搜索文献、DOI 与作者</div>
              <div style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-faint); line-height:1.45;">悬停边缘标签预览前 3 篇摘要；点击空白处或按 Esc 逐级回到主页。</div>
            </div>
            <div class="ob-spatial-rail">
              <div class="ob-spatial-zone">
                <strong>在读 · 案头阅读</strong>
                <span>存放正在研读的文献，阅读顶栏支持快速切换。</span>
              </div>
              <div class="ob-spatial-zone">
                <strong>精读 · 重点对比</strong>
                <span>存放重点研读的文献，支持批量导出或发起对比问答。</span>
              </div>
            </div>
          </div>
          <div class="ob-spatial-bottom">
            <span>左下角：齿轮打开「设置」 · 三点打开「工具箱（导出 / 统计 / 历史 / 主题）」</span>
            <span>底边把手 / 快捷键 <span style="font-family:var(--font-mono);">/</span>：可收纳 Agent 对话台</span>
          </div>
        </div>
      </div>`;
  } else {
    bodyHtml = `
      <div class="${paneCls}">
        <div>
          <h2 class="ob-title" id="onboarding-title">阅读工作台、批注与安全边界</h2>
          <p class="ob-desc" style="margin-top:4px;">应用内完成 PDF 阅读、手写笔记与合规导出，随时可在设置「关于」重开本引导。</p>
        </div>
        <div class="ob-pillar-list">
          <div class="ob-pillar-row">
            <div class="ob-feature-icon" style="flex-shrink:0;">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="16" rx="2"/><line x1="12" y1="4" x2="12" y2="20"/></svg>
            </div>
            <div>
              <div class="ob-feature-title">三模式阅读工作台</div>
              <div class="ob-feature-desc">切换「原文 + 笔记 / 双语对照 / 专注阅读」，右侧显示元数据、核验指标与手写笔记。</div>
            </div>
          </div>
          <div class="ob-pillar-row">
            <div class="ob-feature-icon" style="flex-shrink:0;">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="m12 19 7-7 3 3-7 7-3-3z"/><path d="m18 13-1.5-7.5L2 2l3.5 14.5L13 18l5-5z"/></svg>
            </div>
            <div>
              <div class="ob-feature-title">所有权与导出过滤</div>
              <div class="ob-feature-desc">手写笔记与原始 PDF 默认禁止外发；导出中心仅排他创建新文件，不覆写已有文件。</div>
            </div>
          </div>
          <div class="ob-pillar-row">
            <div class="ob-feature-icon" style="flex-shrink:0;">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33"/></svg>
            </div>
            <div>
              <div class="ob-feature-title">按需接入本地模型或 Zotero</div>
              <div class="ob-feature-desc">在「设置 · 翻译与集成」配置 Ollama 或模型接口，也可按需开启 Zotero Local API 只读核对。</div>
            </div>
          </div>
        </div>
      </div>`;
  }

  const dotsHtml = [0, 1, 2, 3, 4]
    .map(
      (i) =>
        `<button type="button" class="ob-dot ${step === i ? "active" : ""}" aria-label="第 ${i + 1} 步" data-ob-action="step" data-val="${i}"></button>`,
    )
    .join("");

  const rightBtnsHtml =
    step < 4
      ? `${step > 0 ? `<button type="button" class="btn" id="onboarding-prev-btn" data-ob-action="prev">上一步</button>` : ""}
         <button type="button" class="btn primary" id="onboarding-next-btn" data-ob-action="next">下一步</button>`
      : `<button type="button" class="btn" id="onboarding-prev-btn" data-ob-action="prev">上一步</button>
         <button type="button" class="btn" id="onboarding-config-btn" data-ob-action="goto-connectors">先配置翻译引擎</button>
         <button type="button" class="btn primary" id="onboarding-finish-btn" data-ob-action="finish">开始使用 RLA</button>`;

  overlay.innerHTML = `
    <div class="onboarding-card">
      <div class="onboarding-head">
        <div style="display:flex; align-items:center; gap:8px;">
          <span class="pill sage" id="onboarding-step-pill">${stepLabel}</span>
          <span style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted);">首次使用引导</span>
        </div>
        <button type="button" class="icon-btn" id="onboarding-close-btn" aria-label="关闭引导" data-ob-action="close">${SVG_CLOSE}</button>
      </div>
      <div class="onboarding-body">${bodyHtml}</div>
      <div class="onboarding-foot">
        <button type="button" class="btn sm" id="onboarding-skip-btn" data-ob-action="close">跳过引导</button>
        <div class="ob-dots">${dotsHtml}</div>
        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap; justify-content:flex-end;">
          ${rightBtnsHtml}
        </div>
      </div>
    </div>
  `;

  overlay.classList.add("open");
  overlay.setAttribute("aria-hidden", "false");
}

export function bindStaticOnboardingEvents(): void {
  const overlay = document.getElementById("onboarding-overlay");
  if (!overlay) return;

  overlay.addEventListener("click", (e) => {
    const target = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-ob-action]");
    if (!target) return;
    const act = target.dataset.obAction;
    const s = getState();

    switch (act) {
      case "close":
        closeOnboarding();
        break;
      case "prev":
        goOnboardingStep(s.onboardingStep - 1);
        break;
      case "next":
        goOnboardingStep(s.onboardingStep + 1);
        break;
      case "step":
        goOnboardingStep(Number(target.dataset.val || "0"));
        break;
      case "goto-connectors":
        closeOnboarding(() => openSettingsDetail("connectors"));
        break;
      case "finish":
        closeOnboarding(() => selectFieldMode("home"));
        break;
      case "theme": {
        const k = target.dataset.val || "ascii-grass";
        if (THEME_TOKENS[k]) {
          s.preferences.visual_theme = k;
          syncDraftFromApplied();
          applyGlobalAppearanceVars();
          updateGlobalBadges();
          if (s.view === "studio" && ["settings", "tools"].includes(s.fieldMode)) {
            renderFieldStageOnly();
          }
          renderOnboardingOverlay(false);
          showToast(`已切换主题：${THEME_TOKENS[k].label}`);
        }
        break;
      }
      case "ws-toggle-subfolder":
        s.workspaceCreateSubfolder = !s.workspaceCreateSubfolder;
        renderOnboardingOverlay(false);
        break;
      case "restore-workspace":
        void (async () => {
          try {
            const snap = await switchWorkspace(s.defaultWorkspaceDir, { createSubfolder: false });
            applyWorkspaceSnapshot(snap);
            applyGlobalAppearanceVars();
            updateGlobalBadges();
            if (s.view === "studio") renderFieldStageOnly();
            renderOnboardingOverlay(false);
            showToast(`已恢复默认文档工作区：${snap.workspace_dir}`);
          } catch (err) {
            showToast(parseIpcError(err).message);
          }
        })();
        break;
      case "pick-workspace":
      case "apply-preview-dir":
        void (async () => {
          try {
            const dir =
              act === "pick-workspace"
                ? await pickWorkspaceDirDialog()
                : (document.getElementById("ob-preview-dir-input") as HTMLInputElement | null)?.value.trim() || null;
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
              if (s.view === "studio") renderFieldStageOnly();
              renderOnboardingOverlay(false);
              showToast(`已设置工作区：${snap.workspace_dir}`);
            } catch (err) {
              const parsed = parseIpcError(err);
              if (parsed.code === "SchemaVersionMismatch") {
                s.pendingMigrationDir = resolvedDir;
                s.pendingMigrationError = parsed.message;
                renderOnboardingOverlay(false);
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
              if (s.view === "studio") renderFieldStageOnly();
              renderOnboardingOverlay(false);
              showToast(`已备份至 ${res.backup_path} 并升级到 Schema v2`);
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      case "open-zotero-import":
        void openZoteroImportModal(Number(s.preferences.zotero_port.trim()) || 23119);
        break;
      case "load-demo-data":
        void (async () => {
          try {
            const snap = await loadDemoData();
            const demoOpId = snap.op_logs[0]?.op_id;
            applyWorkspaceSnapshot(snap);
            updateGlobalBadges();
            if (getState().view === "studio") renderFieldStageOnly();
            renderOnboardingOverlay(false);
            showToast(
              "已载入 8 篇示例文献（支持一键撤销）",
              demoOpId
                ? () => {
                    void undoOperation(demoOpId).then(async () => {
                      applyWorkspaceSnapshot(await getWorkspaceSnapshot());
                      updateGlobalBadges();
                      if (getState().view === "studio") renderFieldStageOnly();
                      if (getState().onboardingOpen) renderOnboardingOverlay(false);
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
      case "cancel-upgrade-v2":
        s.pendingMigrationDir = null;
        s.pendingMigrationError = "";
        renderOnboardingOverlay(false);
        break;
      case "pol": {
        const mode = target.dataset.val || "light";
        s.preferences.follow_system_theme = mode === "system";
        s.preferences.theme = mode === "system" ? getSystemPolarity() : mode === "dark" ? "dark" : "light";
        syncDraftFromApplied();
        applyGlobalAppearanceVars();
        updateGlobalBadges();
        if (s.view === "studio" && ["settings", "tools"].includes(s.fieldMode)) {
          renderFieldStageOnly();
        }
        renderOnboardingOverlay(false);
        break;
      }
    }
  });

  overlay.addEventListener("input", (e) => {
    const inp = e.target as HTMLInputElement | null;
    if (inp?.dataset.obInput === "ws-subfolder-name") {
      getState().workspaceSubfolderName = inp.value;
    }
  });
}
