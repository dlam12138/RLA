import appIconUrl from "../../src-tauri/icons/128x128@2x.png";
import { drawCustomSceneToCtx } from "../renderers/customTheme";
import { getThemePalette, THEME_TOKENS, type ThemePalette } from "../renderers/themeTokens";
import { getState } from "../state/store";

export interface ShareReportInput {
  periodTitle: string;
  insight: string;
  bars: Array<{ label: string; minutes: number }>;
  topics: Array<[string, number]>;
  totalMinutes: number;
  totalDays: number;
  currentStreak: number;
  longestStreak: number;
  completedPapers: number;
  intensivePapers: number;
  totalAnnotations: number;
  heatmapLevels: number[];
  generatedDateYmd: string;
}

export interface GeneratedShareReport {
  blob: Blob;
  bytes: Uint8Array;
  dataUrl: string;
  filename: string;
}

function drawRoundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
): void {
  const rad = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rad, y);
  ctx.arcTo(x + w, y, x + w, y + h, rad);
  ctx.arcTo(x + w, y + h, x, y + h, rad);
  ctx.arcTo(x, y + h, x, y, rad);
  ctx.arcTo(x, y, x + w, y, rad);
  ctx.closePath();
}

function drawCoverImage(
  ctx: CanvasRenderingContext2D,
  src: HTMLCanvasElement,
  dx: number,
  dy: number,
  dw: number,
  dh: number,
): boolean {
  if (!src.width || !src.height) return false;
  const scale = Math.max(dw / src.width, dh / src.height);
  const sw = dw / scale;
  const sh = dh / scale;
  const sx = (src.width - sw) / 2;
  const sy = (src.height - sh) / 2;
  try {
    ctx.drawImage(src, sx, sy, sw, sh, dx, dy, dw, dh);
    return true;
  } catch {
    return false;
  }
}

function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.replace("#", "").trim();
  if (clean.length === 6) {
    const r = Number.parseInt(clean.slice(0, 2), 16);
    const g = Number.parseInt(clean.slice(2, 4), 16);
    const b = Number.parseInt(clean.slice(4, 6), 16);
    if (!Number.isNaN(r) && !Number.isNaN(g) && !Number.isNaN(b)) {
      return `rgba(${r}, ${g}, ${b}, ${alpha})`;
    }
  }
  return `rgba(128, 128, 128, ${alpha})`;
}

function loadAppIcon(): Promise<HTMLImageElement | null> {
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = appIconUrl;
  });
}

function wrapTextLines(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number,
  maxLines: number,
): string[] {
  const lines: string[] = [];
  let current = "";
  for (const ch of text) {
    if (ch === "\n") {
      lines.push(current);
      current = "";
      if (lines.length >= maxLines) break;
      continue;
    }
    const candidate = current + ch;
    if (ctx.measureText(candidate).width > maxWidth && current.length > 0) {
      lines.push(current);
      current = ch;
      if (lines.length >= maxLines) break;
    } else {
      current = candidate;
    }
  }
  if (current && lines.length < maxLines) {
    lines.push(current);
  }
  return lines;
}

function paintThemeBackground(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  visualTheme: string,
  polarity: "light" | "dark",
  pal: ThemePalette,
): void {
  const dark = polarity === "dark";
  ctx.fillStyle = pal.canvas;
  ctx.fillRect(0, 0, w, h);

  let paintedLive = false;
  if (visualTheme === "custom") {
    const off = document.createElement("canvas");
    off.width = 1024;
    off.height = 1280;
    try {
      drawCustomSceneToCtx(
        off,
        getState().preferences.custom_theme,
        polarity,
        performance.now(),
        true,
      );
      paintedLive = drawCoverImage(ctx, off, 0, 0, w, h);
    } catch {
      paintedLive = false;
    }
  } else if (visualTheme !== "paper") {
    const liveId = visualTheme.startsWith("ascii-")
      ? "living-ascii-canvas"
      : visualTheme.startsWith("grad-")
        ? "living-gradient-canvas"
        : visualTheme === "meadow"
          ? "living-meadow-canvas"
          : "";
    if (liveId) {
      const liveCanvas = document.getElementById(liveId) as HTMLCanvasElement | null;
      if (liveCanvas) {
        paintedLive = drawCoverImage(ctx, liveCanvas, 0, 0, w, h);
      }
    }
  }

  if (!paintedLive) {
    const grad = ctx.createLinearGradient(0, 0, w, h);
    grad.addColorStop(0, pal.canvas);
    grad.addColorStop(1, dark ? "#10141c" : pal.paper);
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, w, h);

    const glow = ctx.createRadialGradient(w * 0.82, h * 0.16, 40, w * 0.82, h * 0.16, w * 0.72);
    glow.addColorStop(0, `rgba(${pal.rgb}, ${dark ? 0.34 : 0.24})`);
    glow.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, w, h);
  }

  // Subtle paper/grain warmth + gentle readability scrim
  const scrim = ctx.createLinearGradient(0, 0, 0, h);
  scrim.addColorStop(0, dark ? "rgba(8, 10, 14, 0.24)" : "rgba(255, 252, 245, 0.16)");
  scrim.addColorStop(1, dark ? "rgba(8, 10, 14, 0.42)" : "rgba(250, 246, 238, 0.28)");
  ctx.fillStyle = scrim;
  ctx.fillRect(0, 0, w, h);
}

export async function generateShareReportPng(
  data: ShareReportInput,
): Promise<GeneratedShareReport> {
  try {
    await document.fonts?.ready;
  } catch {
    // Proceed cleanly with available fonts
  }

  const s = getState();
  const prefs = s.preferences;
  const polarity: "light" | "dark" = prefs.theme === "dark" ? "dark" : "light";
  const dark = polarity === "dark";
  const pal = getThemePalette(prefs.visual_theme, polarity, prefs.custom_theme);
  const themeLabel = THEME_TOKENS[prefs.visual_theme]?.label ?? prefs.visual_theme;
  const uiFont = `"${prefs.latin_font}", "${prefs.cjk_font}", system-ui, sans-serif`;
  const monoFont = `"JetBrains Mono", ui-monospace, monospace`;

  const W = 1200;
  const H = 1480;
  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    throw new Error("无法创建绘图上下文以生成 PNG 简报");
  }

  paintThemeBackground(ctx, W, H, prefs.visual_theme, polarity, pal);

  // Outer frosted editorial card
  const padX = 76;
  const cardX = padX;
  const cardY = 178;
  const cardW = W - padX * 2;
  const cardH = H - cardY - 102;

  // Header brand bar (RLA icon + name + period pill)
  const icon = await loadAppIcon();
  const iconSize = 68;
  const iconX = padX;
  const iconY = 68;

  ctx.save();
  ctx.shadowColor = dark ? "rgba(0,0,0,0.45)" : "rgba(0,0,0,0.16)";
  ctx.shadowBlur = 22;
  ctx.shadowOffsetY = 8;
  drawRoundedRect(ctx, iconX, iconY, iconSize, iconSize, 16);
  ctx.fillStyle = dark ? "#14161a" : "#1c1917";
  ctx.fill();
  ctx.restore();

  ctx.save();
  drawRoundedRect(ctx, iconX, iconY, iconSize, iconSize, 16);
  ctx.clip();
  if (icon) {
    ctx.drawImage(icon, iconX, iconY, iconSize, iconSize);
  } else {
    ctx.fillStyle = "#1c1917";
    ctx.fillRect(iconX, iconY, iconSize, iconSize);
    ctx.fillStyle = "#f7f4ec";
    ctx.font = `700 24px ${uiFont}`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("RLA", iconX + iconSize / 2, iconY + iconSize / 2);
  }
  ctx.restore();

  const headerInk = dark ? "#f5f4ef" : pal.ink;
  const headerMuted = dark ? "rgba(245, 244, 239, 0.78)" : pal.inkMuted;

  // Frosted pill backing behind brand title if theme has busy texture
  ctx.textAlign = "left";
  ctx.textBaseline = "alphabetic";
  ctx.save();
  ctx.shadowColor = dark ? "rgba(0,0,0,0.5)" : "rgba(255,255,255,0.65)";
  ctx.shadowBlur = 12;
  ctx.fillStyle = headerInk;
  ctx.font = `700 40px ${uiFont}`;
  ctx.fillText("RLA", iconX + iconSize + 20, iconY + 38);
  ctx.fillStyle = headerMuted;
  ctx.font = `500 18px ${uiFont}`;
  ctx.fillText("Keep what you read. · 阅读足迹简报", iconX + iconSize + 20, iconY + 66);
  ctx.restore();

  // Period pill on right side of header
  ctx.font = `600 18px ${uiFont}`;
  const pillText = data.periodTitle;
  const pillW = Math.min(440, ctx.measureText(pillText).width + 44);
  const pillH = 44;
  const pillX = W - padX - pillW;
  const pillY = iconY + 12;
  drawRoundedRect(ctx, pillX, pillY, pillW, pillH, 22);
  ctx.fillStyle = dark ? "rgba(20, 24, 30, 0.80)" : "rgba(255, 253, 248, 0.88)";
  ctx.fill();
  ctx.strokeStyle = hexToRgba(pal.accent, 0.45);
  ctx.lineWidth = 1.5;
  ctx.stroke();
  ctx.fillStyle = pal.ink;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(pillText, pillX + pillW / 2, pillY + pillH / 2 + 1, pillW - 26);

  // Main frosted sheet
  ctx.save();
  ctx.shadowColor = dark ? "rgba(0,0,0,0.42)" : "rgba(20, 24, 28, 0.12)";
  ctx.shadowBlur = 42;
  ctx.shadowOffsetY = 16;
  drawRoundedRect(ctx, cardX, cardY, cardW, cardH, 28);
  ctx.fillStyle = dark ? hexToRgba(pal.paper, 0.90) : hexToRgba(pal.paper, 0.93);
  ctx.fill();
  ctx.restore();

  drawRoundedRect(ctx, cardX, cardY, cardW, cardH, 28);
  ctx.strokeStyle = hexToRgba(pal.border, dark ? 0.9 : 0.85);
  ctx.lineWidth = 1.5;
  ctx.stroke();

  const innerX = cardX + 52;
  const innerW = cardW - 104;
  let curY = cardY + 52;

  // 4 KPI Cards
  const kpis = [
    {
      label: "近 365 天累计阅读",
      val: `${(data.totalMinutes / 60).toFixed(1)} h`,
      sub: `活跃 ${data.totalDays} 天`,
    },
    {
      label: "连续阅读",
      val: `${data.currentStreak} 天`,
      sub: `历史最长 ${data.longestStreak} 天`,
    },
    {
      label: "已读 / 精读文献",
      val: `${data.completedPapers} 篇`,
      sub: `其中精读 ${data.intensivePapers} 篇`,
    },
    {
      label: "高亮与注释",
      val: `${data.totalAnnotations} 条`,
      sub: "本地批注与随笔",
    },
  ];
  const kpiGap = 18;
  const kpiW = (innerW - kpiGap * 3) / 4;
  const kpiH = 142;

  kpis.forEach((kpi, idx) => {
    const kx = innerX + idx * (kpiW + kpiGap);
    drawRoundedRect(ctx, kx, curY, kpiW, kpiH, 18);
    ctx.fillStyle = dark ? "rgba(255,255,255,0.045)" : hexToRgba(pal.canvas, 0.78);
    ctx.fill();
    ctx.strokeStyle = hexToRgba(pal.border, 0.8);
    ctx.lineWidth = 1;
    ctx.stroke();

    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    ctx.fillStyle = pal.inkMuted;
    ctx.font = `500 16px ${uiFont}`;
    ctx.fillText(kpi.label, kx + 22, curY + 38);

    ctx.fillStyle = pal.ink;
    ctx.font = `700 38px ${uiFont}`;
    ctx.fillText(kpi.val, kx + 22, curY + 90);

    ctx.fillStyle = pal.inkMuted;
    ctx.font = `400 15px ${uiFont}`;
    ctx.fillText(kpi.sub, kx + 22, curY + 120);
  });

  curY += kpiH + 34;

  // Insight callout box
  ctx.font = `400 21px ${uiFont}`;
  const insightLines = wrapTextLines(ctx, data.insight, innerW - 56, 3);
  const calloutH = Math.max(88, 36 + insightLines.length * 32);
  drawRoundedRect(ctx, innerX, curY, innerW, calloutH, 16);
  ctx.fillStyle = `rgba(${pal.rgb}, ${dark ? 0.16 : 0.09})`;
  ctx.fill();
  drawRoundedRect(ctx, innerX, curY, 6, calloutH, 3);
  ctx.fillStyle = pal.accent;
  ctx.fill();

  ctx.textAlign = "left";
  ctx.textBaseline = "alphabetic";
  ctx.fillStyle = pal.ink;
  ctx.font = `400 21px ${uiFont}`;
  insightLines.forEach((line, i) => {
    ctx.fillText(line, innerX + 28, curY + 42 + i * 32);
  });

  curY += calloutH + 40;

  // Bar Chart Section
  ctx.fillStyle = pal.ink;
  ctx.font = `600 22px ${uiFont}`;
  ctx.textAlign = "left";
  ctx.fillText("阅读时长分布（分钟）", innerX, curY);
  curY += 22;

  const chartH = 264;
  const chartBaseY = curY + 216;
  const chartMaxH = 176;
  drawRoundedRect(ctx, innerX, curY, innerW, chartH, 18);
  ctx.fillStyle = dark ? "rgba(255,255,255,0.03)" : hexToRgba(pal.canvas, 0.52);
  ctx.fill();

  ctx.save();
  ctx.strokeStyle = hexToRgba(pal.border, 0.8);
  ctx.setLineDash([6, 6]);
  ctx.lineWidth = 1;
  [0.25, 0.5, 0.75, 1].forEach((f) => {
    const gy = chartBaseY - f * chartMaxH;
    ctx.beginPath();
    ctx.moveTo(innerX + 28, gy);
    ctx.lineTo(innerX + innerW - 28, gy);
    ctx.stroke();
  });
  ctx.restore();

  const maxBar = Math.max(15, ...data.bars.map((b) => b.minutes));
  const chartInnerW = innerW - 56;
  const slotW = chartInnerW / Math.max(1, data.bars.length);
  const barW = Math.min(54, Math.max(20, slotW * 0.56));
  data.bars.forEach((b, i) => {
    const bh = Math.max(b.minutes > 0 ? 8 : 3, (b.minutes / maxBar) * chartMaxH);
    const bx = innerX + 28 + i * slotW + (slotW - barW) / 2;
    const by = chartBaseY - bh;
    drawRoundedRect(ctx, bx, by, barW, bh, 8);
    ctx.fillStyle = b.minutes > 0 ? pal.accent : hexToRgba(pal.border, 0.65);
    ctx.fill();
    if (b.minutes > 0) {
      ctx.fillStyle = pal.inkMuted;
      ctx.font = `500 15px ${monoFont}`;
      ctx.textAlign = "center";
      ctx.fillText(String(b.minutes), bx + barW / 2, by - 10);
    }
    ctx.fillStyle = pal.inkMuted;
    ctx.font = `500 15px ${uiFont}`;
    ctx.textAlign = "center";
    ctx.fillText(b.label, bx + barW / 2, chartBaseY + 28);
  });

  curY += chartH + 38;

  // Compact Heatmap (last 26 weeks = 182 days)
  ctx.textAlign = "left";
  ctx.fillStyle = pal.ink;
  ctx.font = `600 22px ${uiFont}`;
  ctx.fillText("近期阅读热力图（26 周）", innerX, curY);
  curY += 20;

  const hmCols = 26;
  const hmRows = 7;
  const hmLevels = data.heatmapLevels.slice(-(hmCols * hmRows));
  const padZero = Math.max(0, hmCols * hmRows - hmLevels.length);
  const hmGap = 6;
  const hmCellSize = Math.floor((innerW - hmGap * (hmCols - 1)) / hmCols);
  const hmGridW = hmCols * hmCellSize + (hmCols - 1) * hmGap;
  const hmOffsetX = innerX + Math.floor((innerW - hmGridW) / 2);

  for (let c = 0; c < hmCols; c++) {
    for (let r = 0; r < hmRows; r++) {
      const flatIdx = c * hmRows + r;
      const lv = flatIdx < padZero ? 0 : (hmLevels[flatIdx - padZero] ?? 0);
      const cx = hmOffsetX + c * (hmCellSize + hmGap);
      const cy = curY + r * (hmCellSize + hmGap);
      drawRoundedRect(ctx, cx, cy, hmCellSize, hmCellSize, 6);
      const alpha = lv <= 0 ? (dark ? 0.08 : 0.09) : [0, 0.24, 0.44, 0.68, 0.94][Math.min(4, lv)];
      ctx.fillStyle = lv <= 0 ? hexToRgba(pal.ink, alpha) : `rgba(${pal.rgb}, ${alpha})`;
      ctx.fill();
    }
  }
  curY += hmRows * (hmCellSize + hmGap) + 34;

  // Top Topics Progress Bars
  ctx.fillStyle = pal.ink;
  ctx.font = `600 22px ${uiFont}`;
  ctx.textAlign = "left";
  ctx.fillText("专题阅读比重", innerX, curY);
  curY += 24;

  const topTopics = data.topics.slice(0, 4);
  if (topTopics.length === 0) {
    ctx.fillStyle = pal.inkMuted;
    ctx.font = `400 18px ${uiFont}`;
    ctx.fillText("本周期暂无专题阅读记录，开始阅读后会自动汇聚在这里。", innerX, curY + 24);
  } else {
    const maxTopic = Math.max(1, ...topTopics.map((t) => t[1]));
    topTopics.forEach(([name, cnt], idx) => {
      const ty = curY + idx * 52;
      ctx.textAlign = "left";
      ctx.fillStyle = pal.ink;
      ctx.font = `500 18px ${uiFont}`;
      const label = name.length > 36 ? `${name.slice(0, 35)}…` : name;
      ctx.fillText(label, innerX, ty + 16);

      ctx.textAlign = "right";
      ctx.fillStyle = pal.inkMuted;
      ctx.font = `500 16px ${monoFont}`;
      ctx.fillText(`${cnt} 篇`, innerX + innerW, ty + 16);

      drawRoundedRect(ctx, innerX, ty + 26, innerW, 11, 6);
      ctx.fillStyle = dark ? "rgba(255,255,255,0.09)" : hexToRgba(pal.ink, 0.08);
      ctx.fill();

      const fw = Math.max(18, Math.round((cnt / maxTopic) * innerW));
      drawRoundedRect(ctx, innerX, ty + 26, fw, 11, 6);
      ctx.fillStyle = pal.accent;
      ctx.fill();
    });
  }

  // Footer
  const footerY = H - 54;
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  ctx.fillStyle = headerMuted;
  ctx.font = `500 17px ${uiFont}`;
  ctx.fillText(`RLA · 本地优先科研文献工作台 · ${data.generatedDateYmd}`, padX + 4, footerY);

  ctx.textAlign = "right";
  ctx.fillText(`主题：${themeLabel} · ${dark ? "暗夜" : "日间"}`, W - padX - 4, footerY);

  const blob = await new Promise<Blob>((resolve, reject) => {
    canvas.toBlob(
      (b) => {
        if (b) resolve(b);
        else reject(new Error("生成 PNG 图片失败"));
      },
      "image/png",
    );
  });
  const arrBuf = await blob.arrayBuffer();
  const bytes = new Uint8Array(arrBuf);
  const dataUrl = canvas.toDataURL("image/png");
  const stamp = data.generatedDateYmd.replace(/[^0-9]/g, "") || "brief";
  const filename = `RLA-reading-brief-${stamp}-${Date.now().toString().slice(-4)}.png`;

  return { blob, bytes, dataUrl, filename };
}
