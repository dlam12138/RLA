import {
  exportNotesToFile,
  exportPngToFile,
  getWorkspaceSnapshot,
  parseIpcError,
  pickSaveExportDialog,
  previewExport,
  undoOperation,
  type ExportFormat,
  type Paper,
  type ReadingActivityEntry,
} from "../ipc";
import { buildExportPdfFontCss } from "../fonts";
import { ASCII_THEME_KEYS } from "../renderers/livingAscii";
import { GRADIENT_THEME_KEYS } from "../renderers/livingGradient";
import { THEME_TOKENS } from "../renderers/themeTokens";
import {
  applyWorkspaceSnapshot,
  getState,
  showToast,
  SVG_CHEVRON_SM,
  SVG_CLOSE,
  SVG_MOON,
  SVG_SKETCH_BRANCH,
  SVG_SKETCH_BRANCH_3,
  SVG_SKETCH_BRANCH_SM,
  SVG_SUN,
} from "../state/store";
import type { ExportUiFormat } from "../state/types";
import { escapeAttr, escapeHtml, formatLocalYmd, readingStatusLabel } from "../utils/html";
import { clampPage, renderPagerHtml } from "../utils/pagination";
import { generateShareReportPng, type GeneratedShareReport } from "../utils/shareReportPng";
import { openLiteratureSearchModal } from "./literatureSearchModal";
import { scrollStudioToTop } from "./studio";
import { renderProgressBarHtml, renderStackedBarHtml } from "../utils/uiComponents";
import {
  closeToolsThemeBranch,
  currentPaper,
  deskPapers,
  formatPaperShortLabel,
  formatPaperShortLabelById,
  getCategoryPath,
  onToolsAsciiSubClick,
  openOnboardingAt,
  openPaperInReader,
  openSettingsDetail,
  returnToReadingFromStudio,
  selectFieldMode,
  selectVisualThemeWithPolarity,
  toggleFollowSystemTheme,
  toggleToolsThemeBranch,
  trayPapers,
  updateGlobalBadges,
} from "./navigation";

const EXPORT_PDF_FONT_LABELS: Record<string, string> = {
  serif: "思源宋体 + Source Serif 4",
  sans: "思源黑体 + Geist",
  kai: "楷体手札",
  mono: "等宽学术",
};

function activityMap(): Map<string, ReadingActivityEntry> {
  const m = new Map<string, ReadingActivityEntry>();
  for (const e of getState().readingActivity) {
    m.set(e.date_ymd, e);
  }
  return m;
}

function getActivityLevel(minutes: number): number {
  if (!minutes || minutes <= 0) return 0;
  if (minutes < 20) return 1;
  if (minutes < 45) return 2;
  if (minutes < 75) return 3;
  return 4;
}

export function computeReadingStreaks() {
  const s = getState();
  const map = activityMap();
  const today = new Date();
  today.setHours(0, 0, 0, 0);

  let current = 0;
  for (let i = 0; i < 365; i++) {
    const d = new Date(today);
    d.setDate(today.getDate() - i);
    const rec = map.get(formatLocalYmd(d));
    if (rec && rec.minutes > 0) current++;
    else if (i === 0) continue;
    else break;
  }

  let longest = 0;
  let run = 0;
  let totalMinutes = 0;
  let totalDays = 0;
  let totalAnnotations = 0;
  for (let back = 364; back >= 0; back--) {
    const d = new Date(today);
    d.setDate(today.getDate() - back);
    const rec = map.get(formatLocalYmd(d));
    if (rec && rec.minutes > 0) {
      run++;
      longest = Math.max(longest, run);
      totalMinutes += rec.minutes;
      totalDays++;
      totalAnnotations += rec.annotations || 0;
    } else {
      run = 0;
    }
  }
  const completedPapers = s.papers.filter(
    (p) => p.reading === "Read" || p.reading === "DeepRead",
  ).length;
  const intensivePapers = s.papers.filter((p) => p.reading === "DeepRead").length;
  return {
    current,
    longest,
    totalMinutes,
    totalDays,
    totalAnnotations,
    completedPapers,
    intensivePapers,
  };
}

export function getStatsPeriodData(period: "week" | "month" | "year", offset = 0) {
  const s = getState();
  const map = activityMap();
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const safeOffset = Math.min(0, Math.round(offset || 0));
  const bars: Array<{ label: string; minutes: number }> = [];
  let totalMinutes = 0;
  let activeDays = 0;
  let totalAnnotations = 0;
  const paperSet = new Set<string>();
  let title = "";

  if (period === "week") {
    const dow = (today.getDay() + 6) % 7;
    const mon = new Date(today);
    mon.setDate(today.getDate() - dow + safeOffset * 7);
    const sun = new Date(mon);
    sun.setDate(mon.getDate() + 6);
    title =
      safeOffset === 0
        ? `本周 (${mon.getMonth() + 1}/${mon.getDate()} - ${sun.getMonth() + 1}/${sun.getDate()})`
        : `${mon.getFullYear()} · ${mon.getMonth() + 1}/${mon.getDate()} - ${sun.getMonth() + 1}/${sun.getDate()}`;
    const dayNames = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
    for (let i = 0; i < 7; i++) {
      const d = new Date(mon);
      d.setDate(mon.getDate() + i);
      const rec = map.get(formatLocalYmd(d));
      const mins = rec ? rec.minutes : 0;
      if (mins > 0) activeDays++;
      totalMinutes += mins;
      totalAnnotations += rec ? rec.annotations : 0;
      rec?.paper_ids.forEach((pid) => paperSet.add(pid));
      bars.push({ label: dayNames[i], minutes: mins });
    }
  } else if (period === "month") {
    const ref = new Date(today.getFullYear(), today.getMonth() + safeOffset, 1);
    const y = ref.getFullYear();
    const m = ref.getMonth();
    const daysInMonth = new Date(y, m + 1, 0).getDate();
    title = `${y} 年 ${m + 1} 月总结`;
    const bins = [
      { label: "1-7日", start: 1, end: 7, minutes: 0 },
      { label: "8-14日", start: 8, end: 14, minutes: 0 },
      { label: "15-21日", start: 15, end: 21, minutes: 0 },
      { label: "22-28日", start: 22, end: 28, minutes: 0 },
      { label: "29-末", start: 29, end: daysInMonth, minutes: 0 },
    ].filter((b) => b.start <= daysInMonth);
    for (let day = 1; day <= daysInMonth; day++) {
      const d = new Date(y, m, day);
      const rec = map.get(formatLocalYmd(d));
      const mins = rec ? rec.minutes : 0;
      if (mins > 0) activeDays++;
      totalMinutes += mins;
      totalAnnotations += rec ? rec.annotations : 0;
      rec?.paper_ids.forEach((pid) => paperSet.add(pid));
      const b = bins.find((it) => day >= it.start && day <= it.end);
      if (b) b.minutes += mins;
    }
    bins.forEach((b) => bars.push({ label: b.label, minutes: b.minutes }));
  } else {
    const y = today.getFullYear() + safeOffset;
    title = `${y} 年度阅读报告`;
    for (let m = 0; m < 12; m++) {
      const dim = new Date(y, m + 1, 0).getDate();
      let mMins = 0;
      for (let day = 1; day <= dim; day++) {
        const d = new Date(y, m, day);
        const rec = map.get(formatLocalYmd(d));
        const mins = rec ? rec.minutes : 0;
        if (mins > 0) activeDays++;
        mMins += mins;
        totalMinutes += mins;
        totalAnnotations += rec ? rec.annotations : 0;
        rec?.paper_ids.forEach((pid) => paperSet.add(pid));
      }
      bars.push({ label: `${m + 1}月`, minutes: mMins });
    }
  }

  const topicCounts: Record<string, number> = {};
  paperSet.forEach((pid) => {
    const p = s.papers.find((x) => x.id === pid);
    if (!p) return;
    const label = (p.categories[0] ? getCategoryPath(p.categories[0]) : "") || "待整理";
    topicCounts[label] = (topicCounts[label] || 0) + 1;
  });
  const topics = Object.entries(topicCounts).sort((a, b) => b[1] - a[1]);
  const hoursStr = (totalMinutes / 60).toFixed(1);
  const topTopic = topics[0] ? topics[0][0] : "催化与表面化学";
  const periodLabel = period === "week" ? "周" : period === "month" ? "月" : "年";
  const insight = `本${periodLabel}累计阅读 ${hoursStr} 小时（${activeDays} 天活跃），阅读 ${paperSet.size} 篇文献并记录 ${totalAnnotations} 条高亮/注释，主要集中在「${topTopic}」。`;

  return {
    title,
    bars,
    totalMinutes,
    hoursStr,
    activeDays,
    paperCount: paperSet.size,
    paperIds: Array.from(paperSet),
    totalAnnotations,
    topics,
    insight,
  };
}

export function buildToolsFieldHtml(): string {
  const s = getState();
  const prefs = s.preferences;
  const q = s.search.trim().toLowerCase();
  const streaks = computeReadingStreaks();
  const weekRep = getStatsPeriodData("week", 0);
  const branchKey = s.toolsOpenBranch;
  const subBranchKey = s.toolsOpenPolarityFor;
  const isAsciiActive = ASCII_THEME_KEYS.includes(prefs.visual_theme);
  const activeAsciiLabel = isAsciiActive ? THEME_TOKENS[prefs.visual_theme]?.label ?? "" : "";
  const isGradActive = GRADIENT_THEME_KEYS.includes(prefs.visual_theme);
  const activeGradLabel = isGradActive ? THEME_TOKENS[prefs.visual_theme]?.label ?? "" : "";

  const exportItems = [
    {
      title: "Markdown 笔记导出",
      desc: "Obsidian [[双链]] 与归属过滤",
      badge: "MD",
      fmt: "Markdown" as ExportUiFormat,
      active: false,
    },
    {
      title: "PDF 排版导出",
      desc: "分页预览与自定义字体",
      badge: "PDF",
      fmt: "Pdf" as ExportUiFormat,
      active: false,
    },
    {
      title: "HTML / BibTeX / CSL JSON",
      desc: "离线打印与书目格式",
      badge: "3 种",
      fmt: "PrintHtml" as ExportUiFormat,
      active: false,
    },
  ];

  const statsItems = [
    {
      title: "阅读热力图与周期总结",
      desc: `近 365 天记录 · 本周已读 ${weekRep.hoursStr} 小时（${weekRep.paperCount} 篇）`,
      badge: `${streaks.current} 天连读`,
      active: true,
    },
  ];

  const historyItems = [
    {
      id: "lit-search",
      title: "外部科研文献检索",
      desc: "OpenAlex / arXiv 检索与 OA 导入",
      badge: "在线",
    },
    {
      id: "science-skills",
      title: "ACP 科研技能包",
      desc: "Google DeepMind Science Skills",
      badge: s.scienceSkillsStatus?.installed ? `${s.scienceSkillsStatus.skill_count} 项` : "按需",
    },
    {
      id: "history",
      title: "操作记录与撤销",
      desc: "写前 SHA-256 快照与记录",
      badge: `${s.opLogs.length} 条`,
    },
    {
      id: "onboarding",
      title: "使用引导",
      desc: "基础操作与独立边界",
      badge: "5 步",
    },
  ];

  const asciiSubItems = [
    { key: "ascii-grass", label: "草丝微风" },
    { key: "ascii-ocean", label: "潮涌海洋" },
    { key: "ascii-koi", label: "墨池游鲤" },
  ];

  const gradientSubItems = [
    { key: "grad-blue-leak", label: "沧蓝漏光" },
    { key: "grad-fractal-glass", label: "棱镜玻璃" },
    { key: "grad-amber-satin", label: "暮色琥珀" },
  ];

  const themeItems = [
    {
      key: "meadow",
      title: THEME_TOKENS.meadow.label,
      desc: "彩铅草坡与动态微风",
      badge: prefs.visual_theme === "meadow" ? "当前" : "",
      active: prefs.visual_theme === "meadow",
      groupSubs: null as Array<{ key: string; label: string }> | null,
    },
    {
      key: "paper",
      title: THEME_TOKENS.paper.label,
      desc: "静态暖色纸面",
      badge: prefs.visual_theme === "paper" ? "当前" : "",
      active: prefs.visual_theme === "paper",
      groupSubs: null,
    },
    {
      key: "ascii-group",
      title: "ASCII 风格",
      desc: "草丝微风 / 潮涌海洋 / 墨池游鲤",
      badge: isAsciiActive ? activeAsciiLabel : "",
      active: isAsciiActive,
      groupSubs: asciiSubItems,
    },
    {
      key: "gradient-group",
      title: "流光渐变",
      desc: "沧蓝漏光 / 棱镜玻璃 / 暮色琥珀",
      badge: isGradActive ? activeGradLabel : "",
      active: isGradActive,
      groupSubs: gradientSubItems,
    },
    {
      key: "custom",
      title: THEME_TOKENS.custom.label,
      desc: prefs.custom_theme.media_name
        ? `已载入 ${prefs.custom_theme.media_name}`
        : "本地图片、视频与渐变滤镜",
      badge: prefs.visual_theme === "custom" ? "当前" : "配置",
      active: prefs.visual_theme === "custom",
      groupSubs: null,
    },
  ];

  const filterByQuery = <T extends { title: string; desc: string }>(groupTitle: string, items: T[]) =>
    q ? items.filter((it) => `${groupTitle} ${it.title} ${it.desc}`.toLowerCase().includes(q)) : items;

  const visExport = filterByQuery("导出中心", exportItems);
  const visStats = filterByQuery("阅读统计", statsItems);
  const visHistory = filterByQuery("操作历史", historyItems);
  const visThemes = q
    ? themeItems.filter((it) => `视觉主题 ${it.title} ${it.desc}`.toLowerCase().includes(q))
    : themeItems;

  const columns: string[] = [];
  if (visExport.length > 0) {
    columns.push(`
      <div class="overview-card">
        <div class="overview-card-head">
          <span>导出中心</span>
          <span class="tab-badge">${visExport.length}</span>
        </div>
        ${visExport
          .map(
            (it) => `
          <button type="button" class="overview-item" data-action="tools-export" data-fmt="${it.fmt}">
            <div style="min-width:0;">
              <div style="font-size:calc(13px * var(--ui-scale, 1)); font-weight:500;">${it.title}</div>
              <div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px;">${it.desc}</div>
            </div>
            <div style="display:flex; align-items:center; gap:6px; flex-shrink:0;">
              ${it.badge ? `<span class="pill ${it.active ? "sage" : ""}">${it.badge}</span>` : ""}
              ${SVG_CHEVRON_SM}
            </div>
          </button>`,
          )
          .join("")}
      </div>`);
  }

  if (visStats.length > 0 || visHistory.length > 0) {
    columns.push(`
      <div class="overview-card">
        ${
          visStats.length > 0
            ? `<div class="overview-card-head">
                <span>阅读统计</span>
                <span class="tab-badge">${visStats.length}</span>
              </div>
              ${visStats
                .map(
                  (it) => `
                <button type="button" class="overview-item" data-action="tools-stats">
                  <div style="min-width:0;">
                    <div style="font-size:calc(13px * var(--ui-scale, 1)); font-weight:500;">${it.title}</div>
                    <div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px;">${it.desc}</div>
                  </div>
                  <div style="display:flex; align-items:center; gap:6px; flex-shrink:0;">
                    <span class="pill sage">${it.badge}</span>
                    ${SVG_CHEVRON_SM}
                  </div>
                </button>`,
                )
                .join("")}`
            : ""
        }
        ${visStats.length > 0 && visHistory.length > 0 ? `<div class="overview-section-divider"></div>` : ""}
        ${
          visHistory.length > 0
            ? `<div class="overview-card-head ${visStats.length > 0 ? "overview-card-subhead" : ""}">
                <span>操作历史</span>
                <span class="tab-badge">${visHistory.length}</span>
              </div>
              ${visHistory
                .map(
                  (it) => `
                <button type="button" class="overview-item" data-action="${
                  it.id === "onboarding"
                    ? "open-onboarding"
                    : it.id === "lit-search"
                      ? "open-lit-search"
                      : it.id === "science-skills"
                        ? "open-science-skills"
                        : "goto-history"
                }">
                  <div style="min-width:0;">
                    <div style="font-size:calc(13px * var(--ui-scale, 1)); font-weight:500;">${it.title}</div>
                    <div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px;">${it.desc}</div>
                  </div>
                  <div style="display:flex; align-items:center; gap:6px; flex-shrink:0;">
                    <span class="pill">${it.badge}</span>
                    ${SVG_CHEVRON_SM}
                  </div>
                </button>`,
                )
                .join("")}`
            : ""
        }
      </div>`);
  }

  if (visThemes.length > 0 || !q) {
    columns.push(`
      <div class="overview-card theme-overview-card">
        <div class="overview-card-head">
          <span>视觉主题</span>
          <span class="tab-badge">${visThemes.length}</span>
        </div>
        <div class="sys-theme-row">
          <div style="min-width:0;">
            <div style="font-weight:500;">跟随系统明暗</div>
            <div style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-muted);">${prefs.follow_system_theme ? `已同步（${prefs.theme === "dark" ? "暗夜" : "日间"}）` : "手动切换日间 / 暗夜"}</div>
          </div>
          <button type="button" class="switch ${prefs.follow_system_theme ? "on" : ""}" role="switch" aria-checked="${prefs.follow_system_theme}" aria-label="跟随系统明暗" id="tools-follow-sys-switch" data-action="toggle-follow-sys"></button>
        </div>
        ${visThemes
          .map((it) => {
            const hasSubs = Array.isArray(it.groupSubs) && it.groupSubs.length > 0;
            const isBranchOpen = hasSubs
              ? branchKey === it.key
              : !prefs.follow_system_theme && branchKey === it.key;
            const branchHtml = hasSubs
              ? `<div class="theme-polarity-branch">
                   ${SVG_SKETCH_BRANCH_3}
                   <div class="branch-ascii-col">
                     ${it.groupSubs!
                       .map((sub) => {
                         const isSubActive = prefs.visual_theme === sub.key;
                         const isSubOpen = !prefs.follow_system_theme && subBranchKey === sub.key;
                         return `
                           <div class="ascii-branch-item ${isSubOpen ? "sub-open" : ""}" data-ascii-key="${sub.key}">
                             <button type="button" class="branch-polarity-btn ${isSubActive ? "active" : ""}" data-action="ascii-sub" data-theme-key="${sub.key}">
                               <span>${sub.label}</span>
                             </button>
                             ${
                               prefs.follow_system_theme
                                 ? ""
                                 : `<div class="theme-sub-polarity-branch">
                                     ${SVG_SKETCH_BRANCH_SM}
                                     <div class="branch-polarity-col compact">
                                       <button type="button" class="branch-polarity-btn sm ${isSubActive && prefs.theme === "light" ? "active" : ""}" data-action="select-theme-pol" data-theme-key="${sub.key}" data-pol="light">
                                         ${SVG_SUN}<span>日间</span>
                                       </button>
                                       <button type="button" class="branch-polarity-btn sm ${isSubActive && prefs.theme === "dark" ? "active" : ""}" data-action="select-theme-pol" data-theme-key="${sub.key}" data-pol="dark">
                                         ${SVG_MOON}<span>暗夜</span>
                                       </button>
                                     </div>
                                   </div>`
                             }
                           </div>`;
                       })
                       .join("")}
                   </div>
                 </div>`
              : prefs.follow_system_theme
                ? ""
                : `<div class="theme-polarity-branch">
                    ${SVG_SKETCH_BRANCH}
                    <div class="branch-polarity-col">
                      <button type="button" class="branch-polarity-btn ${it.active && prefs.theme === "light" ? "active" : ""}" data-action="select-theme-pol" data-theme-key="${it.key}" data-pol="light">
                        ${SVG_SUN}<span>日间</span>
                      </button>
                      <button type="button" class="branch-polarity-btn ${it.active && prefs.theme === "dark" ? "active" : ""}" data-action="select-theme-pol" data-theme-key="${it.key}" data-pol="dark">
                        ${SVG_MOON}<span>暗夜</span>
                      </button>
                    </div>
                  </div>`;

            return `
              <div class="theme-branch-row ${isBranchOpen ? "branch-open" : ""}" data-theme-key="${it.key}">
                <button type="button" class="overview-item ${it.active ? "active-theme-row" : ""}" data-action="toggle-theme-branch" data-row-key="${it.key}">
                  <div style="min-width:0;">
                    <div style="font-size:calc(13px * var(--ui-scale, 1)); font-weight:500;">${it.title}</div>
                    <div style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted); margin-top:2px;">${it.desc}</div>
                  </div>
                  <div style="display:flex; align-items:center; gap:6px; flex-shrink:0;">
                    ${it.key === "custom" ? `<span class="pill" data-action="open-custom-settings" title="打开外观自定义面板">自定义</span>` : ""}
                    ${it.badge && it.key !== "custom" ? `<span class="pill ${it.active ? "sage" : ""}">${it.badge}</span>` : it.active ? `<span class="pill sage">当前</span>` : ""}
                    ${SVG_CHEVRON_SM}
                  </div>
                </button>
                ${branchHtml}
              </div>`;
          })
          .join("")}
      </div>`);
  }

  return `
    <div class="tools-stage-wrap">
      <div class="field-toolbar">
        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
          ${s.returnToReading ? `<button type="button" class="btn sm primary" data-action="return-reading">← 返回文献 (${escapeHtml(formatPaperShortLabelById(s.returnToReading.paperId, 16))})</button>` : ""}
          <span style="font-size:calc(12.5px * var(--ui-scale, 1)); color:var(--ink-muted);">当前主题：${escapeHtml(THEME_TOKENS[prefs.visual_theme]?.label ?? prefs.visual_theme)}</span>
        </div>
        <button type="button" class="btn sm ghost" data-action="goto-home">回到主页</button>
      </div>
      ${
        columns.length === 0
          ? `<div class="card" style="text-align:center; padding:28px; color:var(--ink-muted);">未找到匹配的工具项</div>`
          : `<div class="tools-overview-grid">${columns.join("")}</div>`
      }
    </div>
  `;
}

let statsCountRafId: number | null = null;
let currentShareReport: GeneratedShareReport | null = null;

export function syncStatsPeriodThumb(animate = true): void {
  const seg = document.getElementById("stats-period-segmented");
  if (!seg) return;
  const thumb = seg.querySelector<HTMLElement>(".seg-thumb");
  const activeBtn = seg.querySelector<HTMLElement>(".seg-btn.active");
  if (!thumb || !activeBtn) {
    if (thumb) thumb.style.opacity = "0";
    return;
  }
  if (!animate) thumb.style.transition = "none";
  thumb.style.width = `${activeBtn.offsetWidth}px`;
  thumb.style.transform = `translate3d(${activeBtn.offsetLeft}px, 0, 0)`;
  thumb.style.opacity = "1";
  if (!animate) {
    void thumb.offsetWidth;
    thumb.style.transition = "";
  }
}

function animateStatsCountUps(root: HTMLElement): void {
  if (statsCountRafId !== null) {
    cancelAnimationFrame(statsCountRafId);
    statsCountRafId = null;
  }
  const nodes = Array.from(root.querySelectorAll<HTMLElement | SVGTextElement>("[data-count-target]"));
  if (nodes.length === 0) return;

  const reduceMotion =
    typeof window !== "undefined" &&
    window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const targets = nodes.map((el) => ({
    el,
    end: Number(el.getAttribute("data-count-target") || "0"),
    decimals: Number(el.getAttribute("data-count-decimals") || "0"),
  }));
  if (reduceMotion) {
    targets.forEach(({ el, end, decimals }) => {
      el.textContent = decimals > 0 ? end.toFixed(decimals) : String(Math.round(end));
    });
    return;
  }

  // Tip 035 Count up: expo-out (1 - 2^-10t), snappy desktop duration (480ms)
  const durationMs = 480;
  const startMs = performance.now();
  const tick = (now: number) => {
    const t = Math.min(1, (now - startMs) / durationMs);
    const eased = t >= 1 ? 1 : 1 - Math.pow(2, -10 * t);
    for (const { el, end, decimals } of targets) {
      const val = end * eased;
      el.textContent = decimals > 0 ? val.toFixed(decimals) : String(Math.round(val));
    }
    if (t < 1) {
      statsCountRafId = requestAnimationFrame(tick);
    } else {
      statsCountRafId = null;
    }
  };
  statsCountRafId = requestAnimationFrame(tick);
}

function formatInsightWithCountTargets(
  period: "week" | "month" | "year",
  rep: ReturnType<typeof getStatsPeriodData>,
): string {
  const periodLabel = period === "week" ? "周" : period === "month" ? "月" : "年";
  const topTopic = rep.topics[0] ? rep.topics[0][0] : "催化与表面化学";
  return `本${periodLabel}累计阅读 <span class="stats-num" data-count-target="${rep.hoursStr}" data-count-decimals="1">${escapeHtml(rep.hoursStr)}</span> 小时（<span class="stats-num" data-count-target="${rep.activeDays}" data-count-decimals="0">${rep.activeDays}</span> 天活跃），阅读 <span class="stats-num" data-count-target="${rep.paperCount}" data-count-decimals="0">${rep.paperCount}</span> 篇文献并记录 <span class="stats-num" data-count-target="${rep.totalAnnotations}" data-count-decimals="0">${rep.totalAnnotations}</span> 条高亮/注释，主要集中在「${escapeHtml(topTopic)}」。`;
}

function buildStatsPeriodBodyHtml(
  period: "week" | "month" | "year",
  rep: ReturnType<typeof getStatsPeriodData>,
): string {
  const s = getState();
  const maxBarMin = Math.max(15, ...rep.bars.map((b) => b.minutes));
  const svgW = 540;
  const svgH = 164;
  const slotW = svgW / Math.max(1, rep.bars.length);
  const barW = Math.min(28, Math.max(12, slotW * 0.56));
  const barChartSvg = `
    <svg viewBox="0 0 ${svgW} ${svgH}" style="width:100%; height:172px; overflow:visible;" aria-label="阅读时长分布图">
      ${[0.25, 0.5, 0.75, 1.0]
        .map((frac) => {
          const y = 128 - frac * 102;
          return `<line x1="0" y1="${y}" x2="${svgW}" y2="${y}" stroke="var(--border)" stroke-dasharray="3 3" stroke-width="1"/>`;
        })
        .join("")}
      ${rep.bars
        .map((b, idx) => {
          const h = Math.max(b.minutes > 0 ? 4 : 1.5, (b.minutes / maxBarMin) * 102);
          const x = idx * slotW + (slotW - barW) * 0.5;
          const y = 128 - h;
          return `
            <g>
              <rect class="stats-bar-rect" style="--bar-idx:${idx};" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="4" fill="${b.minutes > 0 ? "var(--accent)" : "var(--border)"}" opacity="${b.minutes > 0 ? "0.88" : "0.45"}"/>
              ${b.minutes > 0 ? `<text class="stats-bar-val" data-count-target="${b.minutes}" data-count-decimals="0" x="${(x + barW * 0.5).toFixed(1)}" y="${(y - 5).toFixed(1)}" text-anchor="middle" font-size="10" fill="var(--ink-muted)" font-family="var(--font-mono)">${b.minutes}</text>` : ""}
              <text x="${(x + barW * 0.5).toFixed(1)}" y="148" text-anchor="middle" font-size="10.5" fill="var(--ink-faint)">${escapeHtml(b.label)}</text>
            </g>`;
        })
        .join("")}
    </svg>
  `;

  const touchedList = rep.paperIds
    .map((pid) => s.papers.find((p) => p.id === pid))
    .filter((x): x is Paper => Boolean(x));
  const maxTopicCnt = Math.max(1, ...rep.topics.map((t) => t[1]));

  return `
    <div style="display:flex; flex-direction:column; gap:8px;">
      <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted);">阅读时长分布（分钟）</div>
      ${barChartSvg}
    </div>
    <div style="display:flex; flex-direction:column; gap:10px;">
      <div class="callout-soft">
        ${formatInsightWithCountTargets(period, rep)}
      </div>
      <div style="font-size:calc(12px * var(--ui-scale, 1)); font-weight:600;">专题阅读比重</div>
      ${
        rep.topics.length === 0
          ? `<div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-faint);">该周期暂无专题阅读记录</div>`
          : rep.topics
              .slice(0, 4)
              .map(
                ([topic, cnt], idx) => `
            <div style="display:flex; flex-direction:column; gap:3px;">
              <div style="display:flex; justify-content:space-between; font-size:calc(11.5px * var(--ui-scale, 1));">
                <span>${escapeHtml(topic)}</span>
                <span style="color:var(--ink-muted); font-family:var(--font-mono);"><span class="stats-num" data-count-target="${cnt}" data-count-decimals="0">${cnt}</span> 篇</span>
              </div>
              <div class="stats-topic-track"><div class="stats-topic-fill" style="--topic-idx:${idx}; width:${Math.round((cnt / maxTopicCnt) * 100)}%;"></div></div>
            </div>`,
              )
              .join("")
      }
      ${touchedList.length ? `<div style="display:flex; flex-wrap:wrap; gap:6px; margin-top:2px;">${touchedList.slice(0, 4).map((tp) => `<button type="button" class="btn sm" title="${escapeAttr(tp.title || tp.id)}" data-action="open-paper" data-paper-id="${escapeAttr(tp.id)}">${escapeHtml(formatPaperShortLabel(tp, 20))} · ${escapeHtml(readingStatusLabel(tp.reading))}</button>`).join("")}</div>` : ""}
    </div>
  `;
}

function buildHeatmapSelectedInfoHtml(ymd: string): string {
  const s = getState();
  const map = activityMap();
  const selRec = map.get(ymd) ?? {
    date_ymd: ymd,
    minutes: 0,
    paper_ids: [],
    annotations: 0,
  };
  const selPapers = selRec.paper_ids
    .map((pid) => s.papers.find((p) => p.id === pid))
    .filter((x): x is Paper => Boolean(x));
  return `
    <span class="pill" style="font-family:var(--font-mono);">${escapeHtml(ymd)}</span>
    <span>阅读 <strong>${selRec.minutes}</strong> 分钟 · 批注 <strong>${selRec.annotations}</strong> 条</span>
    ${selPapers
      .map(
        (sp) =>
          `<button type="button" class="btn sm" title="${escapeAttr(sp.title || sp.id)}" data-action="open-paper" data-paper-id="${escapeAttr(sp.id)}">${escapeHtml(formatPaperShortLabel(sp, 20))}${sp.venue ? ` · ${escapeHtml(sp.venue)}` : ""}</button>`,
      )
      .join("")}
  `;
}

export function closeShareReportModal(): void {
  const s = getState();
  s.shareReportModalOpen = false;
  const el = document.getElementById("share-report-modal");
  if (el) {
    el.classList.remove("open");
    el.setAttribute("aria-hidden", "true");
  }
}

function renderShareReportModal(loading = false, errMsg = ""): void {
  const el = document.getElementById("share-report-modal");
  if (!el) return;
  const s = getState();
  if (!s.shareReportModalOpen) {
    el.classList.remove("open");
    el.setAttribute("aria-hidden", "true");
    return;
  }

  const themeLabel = THEME_TOKENS[s.preferences.visual_theme]?.label ?? s.preferences.visual_theme;
  const polarityLabel = s.preferences.theme === "dark" ? "暗夜" : "日间";

  el.innerHTML = `
    <div class="onboarding-card share-report-card">
      <div class="onboarding-head">
        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
          <span style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">分享阅读简报</span>
          <span class="pill sage">${escapeHtml(themeLabel)} · ${polarityLabel}</span>
        </div>
        <button type="button" class="icon-btn" id="share-report-close-btn" data-sr-action="close" aria-label="关闭">${SVG_CLOSE}</button>
      </div>
      <div class="onboarding-body" style="gap:10px;">
        <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted);">
          已按当前所选视觉主题渲染高清 PNG 简报（含 RLA 图标与名称），仅在本地生成，不上传任何数据。
        </div>
        <div class="share-report-preview-wrap">
          ${
            loading
              ? `<div style="padding:48px 16px; font-size:calc(12.5px * var(--ui-scale, 1)); color:var(--ink-muted);">正在合成主题背景与 PNG 简报……</div>`
              : errMsg
                ? `<div style="padding:36px 16px; font-size:calc(12.5px * var(--ui-scale, 1)); color:var(--accent);">${escapeHtml(errMsg)}</div>`
                : currentShareReport
                  ? `<img class="share-report-preview-img" src="${escapeAttr(currentShareReport.dataUrl)}" alt="RLA 阅读简报预览" />`
                  : ""
          }
        </div>
      </div>
      <div class="onboarding-foot">
        <button type="button" class="btn sm ghost" data-sr-action="copy-md">复制文字版 (.md)</button>
        <div style="display:flex; gap:8px;">
          <button type="button" class="btn sm" data-sr-action="close">关闭</button>
          <button type="button" class="btn sm primary" id="share-report-save-btn" data-sr-action="save-png" ${loading || !currentShareReport ? "disabled" : ""}>保存 PNG 简报</button>
        </div>
      </div>
    </div>
  `;
  el.classList.add("open");
  el.setAttribute("aria-hidden", "false");
}

async function openShareReportModal(): Promise<void> {
  const s = getState();
  s.shareReportModalOpen = true;
  currentShareReport = null;
  renderShareReportModal(true);

  try {
    const map = activityMap();
    const streaks = computeReadingStreaks();
    const rep = getStatsPeriodData(s.statsPeriod, s.statsOffset);
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const heatmapLevels: number[] = [];
    for (let back = 181; back >= 0; back--) {
      const d = new Date(today);
      d.setDate(today.getDate() - back);
      const rec = map.get(formatLocalYmd(d));
      heatmapLevels.push(getActivityLevel(rec ? rec.minutes : 0));
    }
    const report = await generateShareReportPng({
      periodTitle: rep.title,
      insight: rep.insight,
      bars: rep.bars,
      topics: rep.topics,
      totalMinutes: streaks.totalMinutes,
      totalDays: streaks.totalDays,
      currentStreak: streaks.current,
      longestStreak: streaks.longest,
      completedPapers: streaks.completedPapers,
      intensivePapers: streaks.intensivePapers,
      totalAnnotations: streaks.totalAnnotations,
      heatmapLevels,
      generatedDateYmd: formatLocalYmd(today),
    });
    currentShareReport = report;
    if (getState().shareReportModalOpen) {
      renderShareReportModal(false);
    }
  } catch (err) {
    renderShareReportModal(false, `生成 PNG 简报失败：${err instanceof Error ? err.message : String(err)}`);
  }
}

export function bindStaticShareReportModalEvents(): void {
  const el = document.getElementById("share-report-modal");
  if (!el) return;
  el.addEventListener("click", (e) => {
    if (e.target === el) {
      closeShareReportModal();
      return;
    }
    const btn = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-sr-action]");
    if (!btn) return;
    const act = btn.dataset.srAction;
    const s = getState();
    if (act === "close") {
      closeShareReportModal();
    } else if (act === "copy-md") {
      const streaks = computeReadingStreaks();
      const rep = getStatsPeriodData(s.statsPeriod, s.statsOffset);
      const md = `# RLA 阅读足迹统计报告 (${rep.title})\n\n- 累计阅读：${(streaks.totalMinutes / 60).toFixed(1)} 小时（近 365 天活跃 ${streaks.totalDays} 天）\n- 连读记录：当前 ${streaks.current} 天 / 历史最长 ${streaks.longest} 天\n- 周期摘要：${rep.insight}\n`;
      navigator.clipboard?.writeText(md).catch(() => {});
      showToast("已复制文字版阅读简报至剪贴板");
    } else if (act === "save-png" && currentShareReport) {
      const report = currentShareReport;
      void (async () => {
        try {
          const outPath = await pickSaveExportDialog(report.filename, "png");
          if (outPath) {
            const receipt = await exportPngToFile(outPath, report.bytes);
            showToast(`已保存 PNG 简报（${Math.round(receipt.byte_len / 1024)} KB）`);
            closeShareReportModal();
            return;
          }
          if (!("__TAURI_INTERNALS__" in window)) {
            const url = URL.createObjectURL(report.blob);
            const a = document.createElement("a");
            a.href = url;
            a.download = report.filename;
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            setTimeout(() => URL.revokeObjectURL(url), 1000);
            showToast(`已下载 ${report.filename}`);
            closeShareReportModal();
          }
        } catch (err) {
          showToast(parseIpcError(err).message);
        }
      })();
    }
  });
}

function updateStatsPeriodInPlace(swapDir: "left" | "right"): void {
  const s = getState();
  const rep = getStatsPeriodData(s.statsPeriod, s.statsOffset);
  const seg = document.getElementById("stats-period-segmented");
  if (seg) {
    seg.querySelectorAll<HTMLElement>(".seg-btn[data-period]").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-period") === s.statsPeriod);
    });
    syncStatsPeriodThumb(true);
  }
  const titleEl = document.getElementById("stats-period-title");
  if (titleEl) {
    titleEl.textContent = rep.title;
    titleEl.classList.remove("stats-swap-left", "stats-swap-right");
    void titleEl.offsetWidth;
    titleEl.classList.add(swapDir === "left" ? "stats-swap-left" : "stats-swap-right");
  }
  const nextBtn = document.getElementById("stats-period-next-btn") as HTMLButtonElement | null;
  if (nextBtn) {
    const disabled = s.statsOffset >= 0;
    nextBtn.disabled = disabled;
    nextBtn.style.opacity = disabled ? "0.4" : "";
    nextBtn.style.cursor = disabled ? "not-allowed" : "";
  }
  const gridEl = document.getElementById("stats-report-grid");
  if (gridEl) {
    gridEl.innerHTML = buildStatsPeriodBodyHtml(s.statsPeriod, rep);
    gridEl.classList.remove("is-updating");
    void gridEl.offsetWidth;
    gridEl.classList.add("is-updating");
    animateStatsCountUps(gridEl);
  }
}

export function buildStatsFieldHtml(): string {
  const s = getState();
  const map = activityMap();
  const streaks = computeReadingStreaks();
  const rep = getStatsPeriodData(s.statsPeriod, s.statsOffset);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const totalDaysSpan = 365;
  const start = new Date(today);
  start.setDate(today.getDate() - (totalDaysSpan - 1));
  const padFront = (start.getDay() + 6) % 7;

  interface Cell {
    empty: boolean;
    ymd?: string;
    lv?: number;
    mins?: number;
    ann?: number;
    dateObj?: Date;
  }
  const cells: Cell[] = [];
  for (let i = 0; i < padFront; i++) cells.push({ empty: true });
  for (let i = 0; i < totalDaysSpan; i++) {
    const d = new Date(start);
    d.setDate(start.getDate() + i);
    const ymd = formatLocalYmd(d);
    const rec = map.get(ymd);
    const mins = rec ? rec.minutes : 0;
    cells.push({
      empty: false,
      ymd,
      lv: getActivityLevel(mins),
      mins,
      ann: rec ? rec.annotations : 0,
      dateObj: d,
    });
  }

  const colsCount = Math.ceil(cells.length / 7);
  const monthLabels = Array<string>(colsCount).fill("");
  let prevM = -1;
  for (let c = 0; c < colsCount; c++) {
    for (let r = 0; r < 7; r++) {
      const item = cells[c * 7 + r];
      if (item && !item.empty && item.dateObj) {
        const m = item.dateObj.getMonth();
        if (m !== prevM) {
          monthLabels[c] = `${m + 1}月`;
          prevM = m;
        }
        break;
      }
    }
  }

  const selYmd = s.selectedHeatmapDay ?? formatLocalYmd(today);
  const thisWeekRep = getStatsPeriodData("week", 0);
  const unreadCnt = s.papers.filter((p) => p.reading === "Unread").length;
  const readOnlyCnt = s.papers.filter((p) => p.reading === "Read").length;
  const deepReadCnt = s.papers.filter((p) => p.reading === "DeepRead").length;

  return `
    <div class="field-toolbar">
      <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
        ${s.returnToReading ? `<button type="button" class="btn sm primary" data-action="return-reading">← 返回文献 (${escapeHtml(formatPaperShortLabelById(s.returnToReading.paperId, 16))})</button>` : ""}
        <button type="button" class="btn sm ghost" data-action="goto-tools">← 工具箱</button>
        <span style="font-size:calc(12.5px * var(--ui-scale, 1)); color:var(--ink-muted);">阅读统计（仅存本地）</span>
      </div>
      <div style="display:flex; gap:6px;">
        <button type="button" class="btn sm primary" id="stats-share-brief-btn" data-action="share-stats-brief">分享简报</button>
        <button type="button" class="btn sm ghost" data-action="goto-home">回到主页</button>
      </div>
    </div>

    <div style="display:flex; flex-direction:column; gap:14px;">
      <div class="stats-kpi-strip">
        <div class="stats-kpi-cell">
          <span style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted);">近 365 天累计阅读</span>
          <span class="stats-kpi-val">${(streaks.totalMinutes / 60).toFixed(1)} h</span>
          <span class="stats-kpi-sub">活跃 ${streaks.totalDays} 天</span>
        </div>
        <div class="stats-kpi-cell">
          <span style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted);">连续阅读</span>
          <span class="stats-kpi-val">${streaks.current} 天</span>
          <span class="stats-kpi-sub">历史最长 ${streaks.longest} 天</span>
        </div>
        <div class="stats-kpi-cell">
          <span style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted);">已读 / 精读文献</span>
          <span class="stats-kpi-val">${streaks.completedPapers} 篇</span>
          <span class="stats-kpi-sub">其中精读 ${streaks.intensivePapers} 篇</span>
        </div>
        <div class="stats-kpi-cell">
          <span style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted);">高亮与注释</span>
          <span class="stats-kpi-val">${streaks.totalAnnotations} 条</span>
          <span class="stats-kpi-sub">含批注与随笔记录</span>
        </div>
      </div>

      <div class="card">
        <div class="progress-grid-2">
          ${renderStackedBarHtml({
            label: "文献阅读状态分布",
            segments: [
              { label: "精读", value: deepReadCnt, tone: "accent" },
              { label: "已读", value: readOnlyCnt, tone: "sage" },
              { label: "未读", value: unreadCnt, tone: "muted" },
            ],
          })}
          ${renderProgressBarHtml({
            label: "本周阅读目标（300 分钟）",
            value: thisWeekRep.totalMinutes,
            max: 300,
            displayText: `${thisWeekRep.totalMinutes} / 300 分钟`,
            tone: "accent",
          })}
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <div>
            <span style="font-size:calc(14px * var(--ui-scale, 1)); font-weight:600;">年度阅读热力图</span>
            <span style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted); margin-left:8px;">点击日期查看详情</span>
          </div>
          <span class="pill sage">${streaks.totalDays} / 365 活跃日</span>
        </div>
        <div class="heatmap-scroll">
          <div class="heatmap-wrap">
            <div class="heatmap-months">${monthLabels.map((lbl) => `<span>${lbl}</span>`).join("")}</div>
            <div class="heatmap-body">
              <div class="heatmap-weekdays"><span>一</span><span></span><span>三</span><span></span><span>五</span><span></span><span>日</span></div>
              <div class="heatmap-grid" id="reading-heatmap-grid">
                ${cells
                  .map((c) =>
                    c.empty
                      ? `<span class="hm-cell empty"></span>`
                      : `<button type="button" class="hm-cell hm-lv-${c.lv ?? 0} ${c.ymd === selYmd ? "selected" : ""}" title="${c.ymd} · ${c.mins} 分钟 · ${c.ann} 条批注" data-action="heatmap-day" data-ymd="${c.ymd}"></button>`,
                  )
                  .join("")}
              </div>
            </div>
          </div>
        </div>
        <div class="heatmap-legend">
          <div id="stats-heatmap-selected-info" style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
            ${buildHeatmapSelectedInfoHtml(selYmd)}
          </div>
          <div style="display:flex; align-items:center; gap:4px;">
            <span>少</span>
            <span class="hm-cell hm-lv-0"></span><span class="hm-cell hm-lv-1"></span><span class="hm-cell hm-lv-2"></span><span class="hm-cell hm-lv-3"></span><span class="hm-cell hm-lv-4"></span>
            <span>多</span>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head" style="flex-wrap:wrap; gap:8px;">
          <div class="segmented has-thumb" id="stats-period-segmented" role="tablist">
            <span class="seg-thumb" aria-hidden="true"></span>
            ${(
              [
                ["week", "周总结"],
                ["month", "月总结"],
                ["year", "年总结"],
              ] as const
            )
              .map(
                ([pk, pl]) =>
                  `<button type="button" class="seg-btn ${s.statsPeriod === pk ? "active" : ""}" data-action="stats-period" data-period="${pk}">${pl}</button>`,
              )
              .join("")}
          </div>
          <div style="display:flex; align-items:center; gap:6px;">
            <button type="button" class="btn sm ghost" data-action="stats-offset" data-delta="-1">‹ 上一期</button>
            <span class="stats-period-title" id="stats-period-title">${escapeHtml(rep.title)}</span>
            <button type="button" class="btn sm ghost" id="stats-period-next-btn" ${s.statsOffset >= 0 ? 'disabled style="opacity:0.4; cursor:not-allowed;"' : ""} data-action="stats-offset" data-delta="1">下一期 ›</button>
          </div>
        </div>

        <div class="stats-report-grid" id="stats-report-grid">
          ${buildStatsPeriodBodyHtml(s.statsPeriod, rep)}
        </div>
      </div>
    </div>
  `;
}

function getExportTargetPapers(): Paper[] {
  const s = getState();
  if (s.exportPaperScope === "current") {
    const cur = currentPaper();
    return cur ? [cur] : s.papers;
  }
  if (s.exportPaperScope === "tray") {
    const t = trayPapers();
    return t.length ? t : s.papers;
  }
  if (s.exportPaperScope === "desk") {
    const d = deskPapers();
    return d.length ? d : s.papers;
  }
  return s.papers;
}

function buildLocalFallbackExportText(list: Paper[]): string {
  const s = getState();
  const fmt = s.exportFormat;
  if (fmt === "Bibtex") {
    return list
      .map((p) => `@article{${p.id},\n  title = {${p.title}},\n  author = {${p.authors}},\n  journal = {${p.venue}},\n  year = {${p.year}},\n  doi = {${p.doi}}\n}`)
      .join("\n\n");
  }
  if (fmt === "CslJson") {
    return JSON.stringify(
      list.map((p) => ({ id: p.id, type: "article-journal", title: p.title, container_title: p.venue, DOI: p.doi, issued: { "date-parts": [[p.year]] } })),
      null,
      2,
    );
  }
  return list
    .map((p) => {
      const link = s.exportObsidianLinks ? `[[${p.id}-${p.venue}]]` : p.title;
      const hw = s.exportOwnership === "GeneratedOnly" ? "" : `\n### 手写笔记\n${p.handwritten_note || "（无）"}`;
      const gen =
        s.exportOwnership === "HandwrittenOnly"
          ? ""
          : `\n### 摘要与核验指标\n${p.abstract_text || ""}\n${p.evidence.map((e) => `- ${e.label}: ${e.value} (P${e.page})`).join("\n")}`;
      return `# ${link}\n- 作者：${p.authors} · ${p.venue} (${p.year})\n- DOI：${p.doi}${hw}${gen}`;
    })
    .join("\n\n---\n\n");
}

function buildPdfExportPreviewHtml(list: Paper[]): string {
  const s = getState();
  const fontCss = escapeAttr(buildExportPdfFontCss(s.exportPdfFont));
  const dotColor: Record<string, string> = {
    Amber: "#c98f0c",
    Terracotta: "#b55d35",
    Sage: "#368258",
    Rose: "#be425f",
  };
  const showHandwritten = s.exportOwnership !== "GeneratedOnly";
  const showGenerated = s.exportOwnership !== "HandwrittenOnly";

  return `
    <div class="pdf-export-preview-stage" id="pdf-export-preview-stage">
      ${list
        .map((p, idx) => {
          const topicText = p.categories.map((k) => getCategoryPath(k)).filter(Boolean).join(" · ") || "待整理";
          const pHighlights = s.highlights.filter((h) => h.paper_id === p.id);
          return `
            <article class="pdf-export-sheet" style="font-family:${fontCss}; font-size:${s.exportPdfFontSize}pt;">
              <div style="display:flex; justify-content:space-between; font-size:0.78em; color:#787067; margin-bottom:6px;">
                <span>RLA 离线学术导出 · ${escapeHtml(s.exportPdfPaper)}</span>
                <span>第 ${idx + 1} / ${list.length} 页</span>
              </div>
              <h1>${escapeHtml(p.title)}</h1>
              <div class="pdf-exp-meta">
                ${escapeHtml(p.authors)} · ${escapeHtml(p.venue)} (${p.year}) · DOI: ${escapeHtml(p.doi)}<br/>
                专题归档：${escapeHtml(topicText)} · 状态：${escapeHtml(readingStatusLabel(p.reading))}
              </div>
              ${showHandwritten && p.handwritten_note ? `<h2>手写研究笔记</h2><p style="white-space:pre-wrap;">${escapeHtml(p.handwritten_note)}</p>` : ""}
              ${
                showGenerated && pHighlights.length
                  ? `<h2>高亮摘录与注释 (${pHighlights.length})</h2>${pHighlights
                      .map(
                        (h) => `
                  <div class="pdf-export-quote" style="border-left-color:${dotColor[h.color] || "#c98f0c"};">
                    <div style="font-size:0.8em; color:#6b635a; margin-bottom:2px;">P${h.page} 原文引文</div>
                    <div>"${escapeHtml(h.quote)}"</div>
                    ${h.comment ? `<div style="margin-top:4px; color:#2b211a; font-weight:500;">注释：${escapeHtml(h.comment)}</div>` : ""}
                  </div>`,
                      )
                      .join("")}`
                  : ""
              }
              ${
                showGenerated && p.evidence.length
                  ? `<h2>关键量化指标 (${p.evidence.length})</h2><ul>${p.evidence.map((ev) => `<li><strong>${escapeHtml(ev.label)}</strong>：${escapeHtml(ev.value)}（P${ev.page}）</li>`).join("")}</ul>`
                  : ""
              }
              ${(!showHandwritten || !p.handwritten_note) && (!showGenerated || (!pHighlights.length && !p.evidence.length)) ? `<p style="color:#787067;">（当前所有权过滤下该文献暂无笔记或高亮摘要）</p>` : ""}
            </article>`;
        })
        .join("")}
    </div>
  `;
}

export async function refreshExportPreviewAsync(): Promise<void> {
  const s = getState();
  if (s.fieldMode !== "export" || s.exportFormat === "Pdf") return;
  const targets = getExportTargetPapers();
  try {
    const res = await previewExport(
      targets.map((p) => p.id),
      s.exportFormat as ExportFormat,
      s.exportOwnership,
      s.exportObsidianLinks,
    );
    s.exportPreviewText = res.content;
  } catch {
    s.exportPreviewText = buildLocalFallbackExportText(targets);
  }
  const pre = document.getElementById("export-preview-pre");
  if (pre) pre.textContent = s.exportPreviewText;
}

export function buildExportFieldHtml(): string {
  const s = getState();
  const targetPapers = getExportTargetPapers();
  const isPdf = s.exportFormat === "Pdf";
  const curP = currentPaper();
  const preview = isPdf ? "" : s.exportPreviewText || buildLocalFallbackExportText(targetPapers);

  return `
    <div class="field-toolbar">
      <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
        ${s.returnToReading ? `<button type="button" class="btn sm primary" data-action="return-reading">← 返回文献 (${escapeHtml(formatPaperShortLabelById(s.returnToReading.paperId, 16))})</button>` : ""}
        <button type="button" class="btn sm ghost" data-action="goto-tools">← 工具箱</button>
        <span style="font-size:calc(12.5px * var(--ui-scale, 1)); color:var(--ink-muted);">仅新建文件，不覆盖已有文件</span>
      </div>
      <div style="display:flex; gap:6px;">
        <button type="button" class="btn sm ghost" data-action="goto-home">回到主页</button>
        <button type="button" class="btn sm primary" data-action="execute-export">${isPdf ? "打印或保存 PDF" : "导出新文件"}</button>
      </div>
    </div>
    <div style="display:flex; flex-direction:column; gap:14px;">
      <div class="card">
        <div class="setting-row">
          <div class="setting-label">导出范围</div>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            ${curP ? `<button type="button" class="btn sm ${s.exportPaperScope === "current" ? "primary" : ""}" title="${escapeAttr(curP.title || curP.id)}" data-action="exp-scope" data-val="current">当前文献 (${escapeHtml(formatPaperShortLabel(curP, 16))})</button>` : ""}
            <button type="button" class="btn sm ${s.exportPaperScope === "tray" ? "primary" : ""}" data-action="exp-scope" data-val="tray">精读 (${trayPapers().length})</button>
            <button type="button" class="btn sm ${s.exportPaperScope === "desk" ? "primary" : ""}" data-action="exp-scope" data-val="desk">在读 (${deskPapers().length})</button>
            <button type="button" class="btn sm ${s.exportPaperScope === "all" ? "primary" : ""}" data-action="exp-scope" data-val="all">全库 (${s.papers.length})</button>
          </div>
        </div>
        <div class="setting-row">
          <div class="setting-label">目标格式</div>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            ${(
              [
                ["Markdown", "Markdown (.md)"],
                ["Pdf", "PDF 排版 (.pdf)"],
                ["PrintHtml", "打印排版 (.html)"],
                ["Bibtex", "BibTeX (.bib)"],
                ["CslJson", "CSL JSON (.json)"],
              ] as const
            )
              .map(
                ([k, l]) =>
                  `<button type="button" class="btn sm ${s.exportFormat === k ? "primary" : ""}" data-action="exp-fmt" data-val="${k}">${l}</button>`,
              )
              .join("")}
          </div>
        </div>
        ${
          isPdf
            ? `<div class="setting-row">
                <div class="setting-label">PDF 排版字体</div>
                <div style="display:flex; gap:6px; flex-wrap:wrap;">
                  ${Object.entries(EXPORT_PDF_FONT_LABELS)
                    .map(
                      ([fk, lbl]) =>
                        `<button type="button" class="btn sm ${s.exportPdfFont === fk ? "primary" : ""}" data-action="exp-pdf-font" data-val="${fk}">${lbl}</button>`,
                    )
                    .join("")}
                </div>
              </div>
              <div class="setting-row">
                <div class="setting-label">纸张与正文字号</div>
                <div style="display:flex; gap:6px; flex-wrap:wrap; align-items:center;">
                  ${(["A4", "Letter"] as const).map((sz) => `<button type="button" class="btn sm ${s.exportPdfPaper === sz ? "primary" : ""}" data-action="exp-pdf-size" data-val="${sz}">${sz}</button>`).join("")}
                  ${[10.5, 11.5, 12.5].map((pt) => `<button type="button" class="btn sm ${Math.abs(s.exportPdfFontSize - pt) < 0.01 ? "primary" : ""}" data-action="exp-pdf-pt" data-val="${pt}">${pt} pt</button>`).join("")}
                </div>
              </div>`
            : ""
        }
        <div class="setting-row">
          <div class="setting-label">所有权过滤</div>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            ${(
              [
                ["Merged", "全部合并（笔记置顶）"],
                ["HandwrittenOnly", "仅手写笔记"],
                ["GeneratedOnly", "仅自动整理与高亮"],
              ] as const
            )
              .map(
                ([k, l]) =>
                  `<button type="button" class="btn sm ${s.exportOwnership === k ? "primary" : ""}" data-action="exp-own" data-val="${k}">${l}</button>`,
              )
              .join("")}
          </div>
        </div>
        ${
          !isPdf && s.exportFormat === "Markdown"
            ? `<div class="setting-row">
                <div class="setting-label">使用 Obsidian [[双链]] 格式</div>
                <button type="button" class="switch ${s.exportObsidianLinks ? "on" : ""}" role="switch" aria-checked="${s.exportObsidianLinks}" aria-label="使用 Obsidian 双链格式" data-action="exp-obsidian"></button>
              </div>`
            : ""
        }
      </div>
      <div class="card">
        <div class="card-head">
          <span style="font-size:calc(13px * var(--ui-scale, 1)); font-weight:600;">${isPdf ? `PDF 分页预览（${targetPapers.length} 篇 · ${escapeHtml(EXPORT_PDF_FONT_LABELS[s.exportPdfFont] ?? "思源宋体")}）` : `实时预览（${targetPapers.length} 篇）`}</span>
          ${isPdf ? `<span class="pill sage">${escapeHtml(s.exportPdfPaper)} · ${s.exportPdfFontSize}pt</span>` : `<button type="button" class="btn sm" data-action="copy-export-preview">复制预览</button>`}
        </div>
        ${isPdf ? buildPdfExportPreviewHtml(targetPapers) : `<pre class="code-preview" id="export-preview-pre">${escapeHtml(preview)}</pre>`}
      </div>
    </div>
  `;
}

const HISTORY_PAGE_SIZE = 25;
let historyPage = 1;

export function buildHistoryFieldHtml(): string {
  const s = getState();
  const total = s.opLogs.length;
  historyPage = clampPage(historyPage, total, HISTORY_PAGE_SIZE);
  const isPaginated = total > HISTORY_PAGE_SIZE;
  const pageLogs = isPaginated
    ? s.opLogs.slice((historyPage - 1) * HISTORY_PAGE_SIZE, historyPage * HISTORY_PAGE_SIZE)
    : s.opLogs;
  return `
    <div class="field-toolbar">
      <div style="display:flex; align-items:center; gap:8px;">
        <button type="button" class="btn sm ghost" data-action="goto-tools">← 工具箱</button>
        <span style="font-size:calc(12.5px * var(--ui-scale, 1)); color:var(--ink-muted);">写前生成 SHA-256 快照，支持撤销</span>
      </div>
      <button type="button" class="btn sm ghost" data-action="goto-home">回到主页</button>
    </div>
    ${
      total === 0
        ? `<div class="card" style="text-align:center; padding:28px; color:var(--ink-muted);">当前工作区暂无写操作审计记录</div>`
        : `<div class="card">
            ${pageLogs
              .map(
                (log) => `
              <div class="history-row">
                <div class="card-head">
                  <div>
                    <span style="font-size:calc(13.5px * var(--ui-scale, 1)); font-weight:600;">${escapeHtml(log.title)}</span>
                    <span style="font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-faint); margin-left:8px;">${escapeHtml(log.created_at_utc.slice(0, 19).replace("T", " "))}</span>
                  </div>
                  <div style="display:flex; gap:6px; align-items:center;">
                    <span class="pill ${log.status === "Applied" ? "sage" : ""}">${log.status === "Applied" ? "已应用" : "已撤销"}</span>
                    ${log.snapshot_id && log.status === "Applied" ? `<button type="button" class="btn sm primary" data-action="undo-op" data-op-id="${escapeAttr(log.op_id)}">撤销</button>` : ""}
                  </div>
                </div>
                <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted);">${escapeHtml(log.diff_preview || "工作区状态变更")}</div>
                <div style="font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-faint); font-family:var(--font-mono);">op_id: ${escapeHtml(log.op_id)} · digest: ${escapeHtml(log.plan_digest_hex.slice(0, 16))}…</div>
              </div>`,
              )
              .join("")}
          </div>
          ${
            isPaginated
              ? renderPagerHtml({
                  currentPage: historyPage,
                  totalItems: total,
                  pageSize: HISTORY_PAGE_SIZE,
                  pageAttr: "data-history-page",
                  navLabel: "操作历史分页",
                  unitLabel: "条",
                })
              : total > 10
                ? `<div class="list-end-note">已显示全部 ${total} 条审计记录</div>`
                : ""
          }`
    }
  `;
}

export function bindToolsEvents(root: HTMLElement, rerenderStage: () => void): void {
  root.addEventListener("click", (e) => {
    const pageBtn = (e.target as HTMLElement | null)?.closest<HTMLButtonElement>("[data-history-page]");
    if (pageBtn && !pageBtn.disabled) {
      const nextPage = Number(pageBtn.dataset.historyPage || 1);
      if (Number.isFinite(nextPage) && nextPage >= 1 && nextPage !== historyPage) {
        historyPage = nextPage;
        scrollStudioToTop();
        rerenderStage();
      }
      return;
    }
    const target = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-action]");
    if (!target) return;
    const action = target.dataset.action;
    const s = getState();

    switch (action) {
      case "return-reading":
        returnToReadingFromStudio();
        break;
      case "goto-home":
        s.returnToReading = null;
        selectFieldMode("home");
        break;
      case "goto-tools":
        selectFieldMode("tools");
        break;
      case "goto-history":
        selectFieldMode("history");
        break;
      case "open-onboarding":
        openOnboardingAt(0);
        break;
      case "tools-stats":
        s.statsPeriod = "week";
        s.statsOffset = 0;
        selectFieldMode("stats");
        break;
      case "tools-export": {
        const fmt = (target.dataset.fmt || "Markdown") as ExportUiFormat;
        s.exportFormat = fmt;
        selectFieldMode("export");
        void refreshExportPreviewAsync();
        break;
      }
      case "toggle-follow-sys":
        e.stopPropagation();
        toggleFollowSystemTheme(!s.preferences.follow_system_theme);
        break;
      case "toggle-theme-branch": {
        e.stopPropagation();
        const rk = target.dataset.rowKey || "";
        toggleToolsThemeBranch(rk);
        break;
      }
      case "open-custom-settings":
        e.stopPropagation();
        closeToolsThemeBranch();
        openSettingsDetail("appearance");
        s.draftAppearance.visual_theme = "custom";
        rerenderStage();
        break;
      case "ascii-sub": {
        e.stopPropagation();
        const tk = target.dataset.themeKey || "";
        if (tk) onToolsAsciiSubClick(tk);
        break;
      }
      case "select-theme-pol": {
        e.stopPropagation();
        const tk = target.dataset.themeKey || "";
        const pol = (target.dataset.pol === "dark" ? "dark" : "light") as "light" | "dark";
        if (tk) selectVisualThemeWithPolarity(tk, pol);
        break;
      }
      case "heatmap-day": {
        const ymd = target.dataset.ymd;
        if (ymd) {
          s.selectedHeatmapDay = ymd;
          const hmGrid = document.getElementById("reading-heatmap-grid");
          if (hmGrid) {
            hmGrid.querySelectorAll<HTMLElement>(".hm-cell[data-ymd]").forEach((cell) => {
              cell.classList.toggle("selected", cell.getAttribute("data-ymd") === ymd);
            });
            const infoEl = document.getElementById("stats-heatmap-selected-info");
            if (infoEl) infoEl.innerHTML = buildHeatmapSelectedInfoHtml(ymd);
          } else {
            rerenderStage();
          }
        }
        break;
      }
      case "open-lit-search":
        openLiteratureSearchModal();
        break;
      case "open-science-skills":
        openSettingsDetail("ai");
        break;
      case "open-paper": {
        const pid = target.dataset.paperId;
        if (pid) openPaperInReader(pid);
        break;
      }
      case "stats-period": {
        const p = target.dataset.period as "week" | "month" | "year" | undefined;
        if (p && p !== s.statsPeriod) {
          const order = ["week", "month", "year"] as const;
          const oldIdx = order.indexOf(s.statsPeriod);
          const newIdx = order.indexOf(p);
          s.statsPeriod = p;
          s.statsOffset = 0;
          if (document.getElementById("stats-report-grid")) {
            updateStatsPeriodInPlace(newIdx >= oldIdx ? "left" : "right");
          } else {
            rerenderStage();
          }
        }
        break;
      }
      case "stats-offset": {
        const delta = Number(target.dataset.delta || "0");
        const nextOffset = Math.min(0, s.statsOffset + delta);
        if (nextOffset !== s.statsOffset) {
          s.statsOffset = nextOffset;
          if (document.getElementById("stats-report-grid")) {
            updateStatsPeriodInPlace(delta < 0 ? "right" : "left");
          } else {
            rerenderStage();
          }
        }
        break;
      }
      case "share-stats-brief":
        void openShareReportModal();
        break;
      case "exp-scope":
        s.exportPaperScope = (target.dataset.val || "tray") as typeof s.exportPaperScope;
        rerenderStage();
        void refreshExportPreviewAsync();
        break;
      case "exp-fmt":
        s.exportFormat = (target.dataset.val || "Markdown") as ExportUiFormat;
        rerenderStage();
        void refreshExportPreviewAsync();
        break;
      case "exp-pdf-font":
        s.exportPdfFont = (target.dataset.val || "serif") as typeof s.exportPdfFont;
        rerenderStage();
        break;
      case "exp-pdf-size":
        s.exportPdfPaper = (target.dataset.val === "Letter" ? "Letter" : "A4") as "A4" | "Letter";
        rerenderStage();
        break;
      case "exp-pdf-pt":
        s.exportPdfFontSize = Number(target.dataset.val || "11.5");
        rerenderStage();
        break;
      case "exp-own":
        s.exportOwnership = (target.dataset.val || "Merged") as typeof s.exportOwnership;
        rerenderStage();
        void refreshExportPreviewAsync();
        break;
      case "exp-obsidian":
        s.exportObsidianLinks = !s.exportObsidianLinks;
        rerenderStage();
        void refreshExportPreviewAsync();
        break;
      case "copy-export-preview": {
        const text = s.exportPreviewText || buildLocalFallbackExportText(getExportTargetPapers());
        navigator.clipboard?.writeText(text).catch(() => {});
        showToast("已复制导出预览内容至剪贴板");
        break;
      }
      case "execute-export":
        void executeExportAction();
        break;
      case "undo-op": {
        const opId = target.dataset.opId;
        if (opId) {
          void (async () => {
            try {
              await undoOperation(opId);
              const snap = await getWorkspaceSnapshot();
              applyWorkspaceSnapshot(snap);
              updateGlobalBadges();
              rerenderStage();
              showToast("已通过写前快照撤销操作");
            } catch (err) {
              showToast(parseIpcError(err).message);
            }
          })();
        }
        break;
      }
    }
  });
}

async function executeExportAction(): Promise<void> {
  const s = getState();
  const targetPapers = getExportTargetPapers();

  if (s.exportFormat === "Pdf") {
    const htmlEl = document.getElementById("pdf-export-preview-stage");
    const fontCss = buildExportPdfFontCss(s.exportPdfFont);
    const w = window.open("", "_blank", "width=860,height=920");
    if (w && htmlEl) {
      w.document.write(
        `<!DOCTYPE html><html><head><meta charset="utf-8"><title>RLA Export PDF</title><style>@page{size:${s.exportPdfPaper};margin:16mm;}body{font-family:${fontCss};font-size:${s.exportPdfFontSize}pt;color:#1c1917;line-height:1.72;}article{page-break-after:always;margin-bottom:24px;}article:last-child{page-break-after:auto;}h1{font-size:1.45em;margin-bottom:4px;}.pdf-exp-meta{font-size:0.85em;color:#666;border-bottom:1px solid #ddd;padding-bottom:8px;margin-bottom:12px;}.pdf-export-quote{border-left:3px solid #c98f0c;padding:6px 10px;margin:8px 0;background:#faf7f2;}</style></head><body>${htmlEl.innerHTML}</body></html>`,
      );
      w.document.close();
      w.focus();
      w.print();
    }
    showToast(`已准备 ${targetPapers.length} 篇 PDF 排版打印输出`);
    return;
  }

  const extMap: Record<ExportFormat, string> = {
    Markdown: "md",
    PrintHtml: "html",
    Bibtex: "bib",
    CslJson: "json",
  };
  const fmt = s.exportFormat as ExportFormat;
  const ext = extMap[fmt] ?? "md";
  const defaultName = `rla-export-${Date.now()}.${ext}`;

  try {
    const outPath = await pickSaveExportDialog(defaultName, ext);
    if (outPath) {
      const receipt = await exportNotesToFile(
        targetPapers.map((p) => p.id),
        fmt,
        s.exportOwnership,
        s.exportObsidianLinks,
        outPath,
      );
      showToast(`已安全新建文件（${receipt.byte_len} 字节，SHA-256: ${receipt.sha256_hex.slice(0, 8)}）`);
      return;
    }
    // Browser preview fallback: trigger browser download
    const res = await previewExport(
      targetPapers.map((p) => p.id),
      fmt,
      s.exportOwnership,
      s.exportObsidianLinks,
    );
    const blob = new Blob([res.content], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = defaultName;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast(`已导出 ${defaultName}（不覆盖已有文件）`);
  } catch (err) {
    showToast(parseIpcError(err).message);
  }
}
