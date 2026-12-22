import type { CustomThemeConfig } from "../ipc";
import { getState } from "../state/store";
import {
  canAnimateBackground,
  getBgFrameIntervalMs,
  isWebGLDeferred,
  isWindowVisible,
} from "./renderPower";
import { CUSTOM_GRADIENT_PRESETS, getCustomSurfaceState } from "./themeTokens";

let customGrainPatternCanvas: HTMLCanvasElement | null = null;
let customLoadedMediaEl: HTMLImageElement | HTMLVideoElement | null = null;
let customLoadedMediaUrl = "";
let customSrcOffscreen: HTMLCanvasElement | null = null;
let customAsciiSampleCanvas: HTMLCanvasElement | null = null;
let customBgRafId: number | null = null;
let customLastFrameMs = 0;

function createCustomGrainCanvas(): HTMLCanvasElement {
  if (customGrainPatternCanvas) return customGrainPatternCanvas;
  const cv = document.createElement("canvas");
  cv.width = 128;
  cv.height = 128;
  const ctx = cv.getContext("2d");
  if (ctx) {
    const img = ctx.createImageData(128, 128);
    let seed = 20261217;
    for (let i = 0; i < img.data.length; i += 4) {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      const v = (seed >>> 24) & 255;
      img.data[i] = v;
      img.data[i + 1] = v;
      img.data[i + 2] = v;
      img.data[i + 3] = 56;
    }
    ctx.putImageData(img, 0, 0);
  }
  customGrainPatternCanvas = cv;
  return cv;
}

export function analyzeCustomImageColors(
  imgEl: HTMLImageElement,
): { accentHex: string; luma: number } | null {
  try {
    const size = 48;
    const cv = document.createElement("canvas");
    cv.width = size;
    cv.height = size;
    const ctx = cv.getContext("2d", { willReadFrequently: true });
    if (!ctx) return null;
    ctx.drawImage(imgEl, 0, 0, size, size);
    const data = ctx.getImageData(0, 0, size, size).data;
    let lumaSum = 0;
    let wSum = 0;
    let bestScore = -1;
    let bestRgb: [number, number, number] = [13, 110, 158];
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const idx = (y * size + x) * 4;
        const r = data[idx];
        const g = data[idx + 1];
        const b = data[idx + 2];
        const a = data[idx + 3] / 255;
        if (a < 0.2) continue;
        const lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
        const inHeroOrEdge = y < size * 0.45 || x < size * 0.22 || x > size * 0.78;
        const wt = inHeroOrEdge ? 1.45 : 0.8;
        lumaSum += lum * wt;
        wSum += wt;

        const rf = r / 255;
        const gf = g / 255;
        const bf = b / 255;
        const mx = Math.max(rf, gf, bf);
        const mn = Math.min(rf, gf, bf);
        const sat = mx > 0.01 ? (mx - mn) / mx : 0;
        const midL = (mx + mn) * 0.5;
        const score = sat * (1.0 - Math.abs(midL - 0.5) * 1.15) * (0.4 + 0.6 * mx);
        if (score > bestScore && mx > 0.18 && mn < 0.92) {
          bestScore = score;
          bestRgb = [r, g, b];
        }
      }
    }
    const toHex = (n: number) =>
      Math.max(0, Math.min(255, Math.round(n)))
        .toString(16)
        .padStart(2, "0");
    const accentHex =
      bestScore > 0.08
        ? `#${toHex(bestRgb[0])}${toHex(bestRgb[1])}${toHex(bestRgb[2])}`
        : "#0d6e9e";
    return {
      accentHex,
      luma: wSum > 0 ? lumaSum / wSum : 0.5,
    };
  } catch {
    return null;
  }
}

function getActiveMediaUrl(isDraft: boolean): string {
  const s = getState();
  return (isDraft ? s.draftCustomMediaBlobUrl : s.customMediaBlobUrl) ?? "";
}

function ensureCustomMediaElement(
  cfg: CustomThemeConfig,
  mediaUrl: string,
  onColorDetected?: () => void,
): HTMLImageElement | HTMLVideoElement | null {
  if (!cfg || !mediaUrl || cfg.media_type === "gradient") {
    customLoadedMediaEl = null;
    customLoadedMediaUrl = "";
    return null;
  }
  if (customLoadedMediaUrl === mediaUrl && customLoadedMediaEl) return customLoadedMediaEl;
  customLoadedMediaUrl = mediaUrl;
  if (cfg.media_type === "video") {
    const v = document.getElementById("custom-theme-video") as HTMLVideoElement | null;
    if (v) {
      if (v.src !== mediaUrl) v.src = mediaUrl;
      v.play().catch(() => {});
      customLoadedMediaEl = v;
    }
  } else {
    const im = new Image();
    im.onload = () => {
      if (cfg.detected_luma === null) {
        const res = analyzeCustomImageColors(im);
        if (res) {
          cfg.detected_luma = Number(res.luma.toFixed(3));
          cfg.accent_hex = res.accentHex;
        }
      }
      onColorDetected?.();
    };
    im.src = mediaUrl;
    customLoadedMediaEl = im;
  }
  return customLoadedMediaEl;
}

export function drawCustomSceneToCtx(
  canvas: HTMLCanvasElement,
  cfg: CustomThemeConfig,
  polarity: "light" | "dark",
  ts: number,
  isPreview = false,
  onColorDetected?: () => void,
): void {
  const dpr = Math.min(window.devicePixelRatio || 1, 1.25);
  const w = canvas.clientWidth || (isPreview ? 320 : window.innerWidth);
  const h = canvas.clientHeight || (isPreview ? 180 : window.innerHeight);
  if (w <= 0 || h <= 0) return;
  if (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr)) {
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
  }
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const dark = polarity === "dark";
  const t = (ts || performance.now()) * 0.001;
  const preset =
    CUSTOM_GRADIENT_PRESETS[cfg.gradient_preset] ?? CUSTOM_GRADIENT_PRESETS.blueleak;
  const meshPal = dark ? preset.dark : preset.light;
  const mediaUrl = getActiveMediaUrl(isPreview);
  const mediaEl = ensureCustomMediaElement(cfg, mediaUrl, onColorDetected);
  const hasReadyMedia = Boolean(
    mediaEl &&
      ((cfg.media_type === "image" &&
        mediaEl instanceof HTMLImageElement &&
        mediaEl.complete &&
        mediaEl.naturalWidth > 0) ||
        (cfg.media_type === "video" &&
          mediaEl instanceof HTMLVideoElement &&
          mediaEl.readyState >= 2)),
  );

  if (!customSrcOffscreen) customSrcOffscreen = document.createElement("canvas");
  const srcW = Math.max(1, Math.floor(w));
  const srcH = Math.max(1, Math.floor(h));
  if (customSrcOffscreen.width !== srcW || customSrcOffscreen.height !== srcH) {
    customSrcOffscreen.width = srcW;
    customSrcOffscreen.height = srcH;
  }
  const sctx = customSrcOffscreen.getContext("2d");

  const paintSourceTo = (targetCtx: CanvasRenderingContext2D, tw: number, th: number) => {
    if (hasReadyMedia && mediaEl) {
      targetCtx.save();
      if (cfg.blur_px > 0) {
        const blurVal = isPreview ? Math.min(8, cfg.blur_px * 0.65) : cfg.blur_px;
        if (blurVal > 0.2) targetCtx.filter = `blur(${blurVal.toFixed(1)}px)`;
      }
      const nw =
        mediaEl instanceof HTMLImageElement ? mediaEl.naturalWidth : mediaEl.videoWidth || tw;
      const nh =
        mediaEl instanceof HTMLImageElement ? mediaEl.naturalHeight : mediaEl.videoHeight || th;
      const ar = nw / Math.max(1, nh);
      const car = tw / th;
      const over = cfg.blur_px > 0 ? 1.06 : 1.0;
      let dw = tw * over;
      let dh = th * over;
      if (ar > car) dw = dh * ar;
      else dh = dw / ar;
      const dx = (tw - dw) * 0.5;
      const dy = (th - dh) * 0.5;
      targetCtx.drawImage(mediaEl, dx, dy, dw, dh);
      targetCtx.restore();
    } else {
      const baseG = targetCtx.createLinearGradient(0, 0, tw, th);
      baseG.addColorStop(0, meshPal.base[0]);
      baseG.addColorStop(1, meshPal.base[1]);
      targetCtx.fillStyle = baseG;
      targetCtx.fillRect(0, 0, tw, th);
      const maxDim = Math.max(tw, th);
      meshPal.blobs.forEach((b, idx) => {
        const bx = (b.x + Math.sin(t * (0.28 + idx * 0.07) + idx * 1.4) * 0.04) * tw;
        const by = (b.y + Math.cos(t * (0.24 + idx * 0.06) + idx * 1.1) * 0.03) * th;
        const br = Math.max(20, b.r * maxDim);
        const rg = targetCtx.createRadialGradient(bx, by, 0, bx, by, br);
        rg.addColorStop(0, b.color);
        rg.addColorStop(1, "rgba(0,0,0,0)");
        targetCtx.fillStyle = rg;
        targetCtx.fillRect(0, 0, tw, th);
      });
    }
  };

  if (sctx) paintSourceTo(sctx, srcW, srcH);

  ctx.save();
  ctx.scale(dpr, dpr);

  if (cfg.filter_mode === "ascii") {
    const cell = isPreview ? 9 : 12;
    const cols = Math.max(1, Math.ceil(w / cell));
    const rows = Math.max(1, Math.ceil(h / cell));
    if (!customAsciiSampleCanvas) customAsciiSampleCanvas = document.createElement("canvas");
    if (customAsciiSampleCanvas.width !== cols || customAsciiSampleCanvas.height !== rows) {
      customAsciiSampleCanvas.width = cols;
      customAsciiSampleCanvas.height = rows;
    }
    const octx = customAsciiSampleCanvas.getContext("2d");
    let pxData: Uint8ClampedArray | null = null;
    if (octx && sctx) {
      octx.drawImage(customSrcOffscreen, 0, 0, cols, rows);
      pxData = octx.getImageData(0, 0, cols, rows).data;
    }
    ctx.fillStyle = dark ? "#07090d" : "#f6f2ea";
    ctx.fillRect(0, 0, w, h);
    const glyphs = " .':;!toxX%S8#@W";
    ctx.font = `500 ${Math.max(7, cell - 3)}px "JetBrains Mono Variable", "JetBrains Mono", monospace`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const i = (r * cols + c) * 4;
        const cr = pxData ? pxData[i] : 120;
        const cg = pxData ? pxData[i + 1] : 110;
        const cb = pxData ? pxData[i + 2] : 100;
        const wave = 0.06 * Math.sin(c * 0.28 + r * 0.19 - t * 1.1);
        const lum = Math.max(
          0,
          Math.min(1, (0.299 * cr + 0.587 * cg + 0.114 * cb) / 255 + wave),
        );
        const gCh = glyphs[Math.min(glyphs.length - 1, Math.max(1, Math.floor(lum * (glyphs.length - 1))))];
        ctx.fillStyle = dark
          ? `rgba(${cr},${cg},${cb},${(0.32 + lum * 0.62).toFixed(2)})`
          : `rgba(${Math.round(cr * 0.62)},${Math.round(cg * 0.62)},${Math.round(cb * 0.62)},${(0.38 + (1 - lum) * 0.48).toFixed(2)})`;
        ctx.fillText(gCh, (c + 0.5) * cell, (r + 0.5) * cell);
      }
    }
  } else if (cfg.filter_mode === "fractal" && sctx) {
    const flutes = isPreview ? 14 : 28;
    const dw = w / flutes;
    const sw = srcW / flutes;
    for (let i = 0; i < flutes; i++) {
      const sx = Math.max(0, Math.min(srcW - sw, i * sw + Math.sin(i * 0.7) * sw * 0.18));
      ctx.drawImage(customSrcOffscreen, sx, 0, Math.max(1, sw), srcH, i * dw, 0, dw + 0.6, h);
      const bevel = ctx.createLinearGradient(i * dw, 0, (i + 1) * dw, 0);
      bevel.addColorStop(0, "rgba(255,255,255,0.14)");
      bevel.addColorStop(0.24, "rgba(255,255,255,0)");
      bevel.addColorStop(0.78, "rgba(0,0,0,0.12)");
      bevel.addColorStop(1, "rgba(255,255,255,0.08)");
      ctx.fillStyle = bevel;
      ctx.fillRect(i * dw, 0, dw + 0.5, h);
    }
  } else {
    if (sctx) ctx.drawImage(customSrcOffscreen, 0, 0, w, h);
    else paintSourceTo(ctx, w, h);

    if (cfg.filter_mode === "ribbed") {
      const pitch = isPreview ? 3 : 3.2;
      ctx.fillStyle = "rgba(255,255,255,0.068)";
      for (let y = 0; y < h; y += pitch) ctx.fillRect(0, y, w, 1.1);
      ctx.fillStyle = "rgba(0,0,0,0.072)";
      for (let y = pitch * 0.5; y < h; y += pitch) ctx.fillRect(0, y, w, 1.0);
      ctx.save();
      ctx.globalCompositeOperation = "screen";
      const leak = ctx.createRadialGradient(
        w * 0.88,
        h * 0.5,
        0,
        w * 0.88,
        h * 0.5,
        Math.max(w, h) * 0.34,
      );
      leak.addColorStop(0, "rgba(220, 244, 255, 0.36)");
      leak.addColorStop(0.45, "rgba(120, 204, 248, 0.14)");
      leak.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = leak;
      ctx.fillRect(0, 0, w, h);
      ctx.save();
      ctx.translate(w * 0.78, h * 0.52);
      ctx.scale(2.8, 0.22);
      const rStreak = Math.max(w, h) * 0.26;
      const streak = ctx.createRadialGradient(0, 0, 0, 0, 0, rStreak);
      streak.addColorStop(0, "rgba(235, 248, 255, 0.34)");
      streak.addColorStop(0.42, "rgba(165, 224, 252, 0.16)");
      streak.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = streak;
      ctx.beginPath();
      ctx.arc(0, 0, rStreak, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      ctx.restore();
    } else if (cfg.filter_mode === "crayon") {
      ctx.fillStyle = dark ? "rgba(255,255,255,0.04)" : "rgba(60,44,28,0.045)";
      for (let i = 0; i < (isPreview ? 90 : 320); i++) {
        const gx = (((i * 73 + Math.sin(i * 1.7) * 41) % w) + w) % w;
        const gy = (((i * 137 + Math.cos(i * 2.3) * 53) % h) + h) % h;
        ctx.fillRect(gx, gy, 1.5, 1.5);
      }
    }
  }

  const grainAmt = Math.max(0, Math.min(0.4, (cfg.grain / 100) * 0.55));
  if (grainAmt > 0.005) {
    const pat = ctx.createPattern(createCustomGrainCanvas(), "repeat");
    if (pat) {
      ctx.save();
      ctx.globalAlpha = grainAmt;
      ctx.fillStyle = pat;
      ctx.fillRect(0, 0, w, h);
      ctx.restore();
    }
  }

  if (isPreview) {
    const surf = getCustomSurfaceState(cfg, polarity);
    ctx.fillStyle = surf.veilCss;
    ctx.fillRect(0, 0, w, h);
  }
  ctx.restore();
}

export function syncCustomThemeBg(onColorDetected?: () => void): void {
  const wrap = document.getElementById("custom-theme-bg");
  if (!wrap) return;
  const s = getState();
  const isCustomTheme = s.preferences.visual_theme === "custom";
  const active = isCustomTheme && isWindowVisible();
  wrap.classList.toggle("active", isCustomTheme);
  const imgEl = document.getElementById("custom-theme-img") as HTMLImageElement | null;
  const vidEl = document.getElementById("custom-theme-video") as HTMLVideoElement | null;
  const cvEl = document.getElementById("custom-theme-ascii-canvas") as HTMLCanvasElement | null;
  const veilEl = document.getElementById("custom-theme-veil") as HTMLElement | null;

  if (!isCustomTheme) {
    if (customBgRafId !== null) {
      cancelAnimationFrame(customBgRafId);
      customBgRafId = null;
    }
    customLastFrameMs = 0;
    if (vidEl && !vidEl.paused) vidEl.pause();
    customLoadedMediaEl = null;
    customLoadedMediaUrl = "";
    if (cvEl) {
      cvEl.width = 0;
      cvEl.height = 0;
    }
    if (customSrcOffscreen) {
      customSrcOffscreen.width = 0;
      customSrcOffscreen.height = 0;
      customSrcOffscreen = null;
    }
    if (customAsciiSampleCanvas) {
      customAsciiSampleCanvas.width = 0;
      customAsciiSampleCanvas.height = 0;
      customAsciiSampleCanvas = null;
    }
    return;
  }

  if (!active) {
    if (customBgRafId !== null) {
      cancelAnimationFrame(customBgRafId);
      customBgRafId = null;
    }
    if (vidEl && !vidEl.paused) vidEl.pause();
    return;
  }

  const cfg = s.preferences.custom_theme;
  const polarity = s.preferences.theme === "dark" ? "dark" : "light";
  const mediaUrl = s.customMediaBlobUrl ?? "";
  const isAscii = cfg.filter_mode === "ascii";
  const hasGrain = cfg.grain > 1;
  const useRawMediaTag =
    !isAscii &&
    cfg.filter_mode === "veil" &&
    !hasGrain &&
    cfg.media_type !== "gradient" &&
    Boolean(mediaUrl);
  const canAnimate = canAnimateBackground(s.preferences.bg_motion, s.view);
  const needAnimLoop =
    canAnimate &&
    !useRawMediaTag &&
    (cfg.media_type === "gradient" || cfg.media_type === "video" || isAscii);

  if (imgEl) {
    imgEl.style.display = useRawMediaTag && cfg.media_type === "image" ? "block" : "none";
    if (useRawMediaTag && cfg.media_type === "image") {
      if (imgEl.src !== mediaUrl) imgEl.src = mediaUrl;
      imgEl.style.filter = cfg.blur_px > 0 ? `blur(${cfg.blur_px}px)` : "none";
      imgEl.style.transform = cfg.blur_px > 0 ? "scale(1.04)" : "none";
    }
  }
  if (vidEl) {
    vidEl.style.display = useRawMediaTag && cfg.media_type === "video" ? "block" : "none";
    if (cfg.media_type === "video" && mediaUrl) {
      if (vidEl.src !== mediaUrl) vidEl.src = mediaUrl;
      if (useRawMediaTag) {
        vidEl.style.filter = cfg.blur_px > 0 ? `blur(${cfg.blur_px}px)` : "none";
        vidEl.style.transform = cfg.blur_px > 0 ? "scale(1.04)" : "none";
      }
      if (canAnimate) vidEl.play().catch(() => {});
      else if (!vidEl.paused) vidEl.pause();
    } else if (!vidEl.paused) {
      vidEl.pause();
    }
  }
  if (cvEl) {
    cvEl.style.display = useRawMediaTag ? "none" : "block";
  }
  if (veilEl) {
    const surf = getCustomSurfaceState(cfg, polarity);
    const vAlpha = isAscii ? Math.min(0.45, surf.veilAlpha * 0.55) : surf.veilAlpha;
    veilEl.style.background = surf.darkVeil
      ? `rgba(8, 14, 22, ${vAlpha.toFixed(2)})`
      : `rgba(250, 246, 240, ${vAlpha.toFixed(2)})`;
  }

  if (!useRawMediaTag && isWebGLDeferred()) {
    if (customBgRafId !== null) {
      cancelAnimationFrame(customBgRafId);
      customBgRafId = null;
    }
    return;
  }

  if (!useRawMediaTag && cvEl) {
    drawCustomSceneToCtx(cvEl, cfg, polarity, performance.now(), false, onColorDetected);
  }

  if (needAnimLoop && customBgRafId === null) {
    const loop = (ts: number) => {
      const cur = getState();
      if (
        cur.preferences.visual_theme !== "custom" ||
        !canAnimateBackground(cur.preferences.bg_motion, cur.view)
      ) {
        customBgRafId = null;
        const v = document.getElementById("custom-theme-video") as HTMLVideoElement | null;
        if (v && !v.paused) v.pause();
        return;
      }
      const isHome = cur.view === "studio" && cur.fieldMode === "home" && !cur.search.trim();
      const kind = cur.preferences.custom_theme.media_type === "video" ? "custom-video" : "custom-static";
      const intervalMs = getBgFrameIntervalMs(kind, { isHome, pointerActive: false });
      if (customLastFrameMs > 0 && ts - customLastFrameMs < intervalMs) {
        customBgRafId = requestAnimationFrame(loop);
        return;
      }
      customLastFrameMs = ts;
      const c = document.getElementById("custom-theme-ascii-canvas") as HTMLCanvasElement | null;
      if (c && c.style.display !== "none") {
        drawCustomSceneToCtx(
          c,
          cur.preferences.custom_theme,
          cur.preferences.theme === "dark" ? "dark" : "light",
          ts,
          false,
          onColorDetected,
        );
      }
      customBgRafId = requestAnimationFrame(loop);
    };
    customBgRafId = requestAnimationFrame(loop);
  } else if (!needAnimLoop && customBgRafId !== null) {
    cancelAnimationFrame(customBgRafId);
    customBgRafId = null;
  }
}
