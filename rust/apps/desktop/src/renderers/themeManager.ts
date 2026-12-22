import { getCurrentWindow } from "@tauri-apps/api/window";
import { resolveCjkFontStack, resolveLatinFontStack } from "../fonts";
import { isTauriRuntime } from "../ipc";
import { getState } from "../state/store";
import { syncCustomThemeBg } from "./customTheme";
import {
  ASCII_THEME_KEYS,
  resetAsciiSmoothing,
  syncLivingAscii,
  syncPreviewAscii,
  updateAsciiPtr,
} from "./livingAscii";
import { GRADIENT_THEME_KEYS, syncLivingGradient, updateGradientPtr } from "./livingGradient";
import { syncMeadowHero, updateMeadowPtr } from "./meadow";
import {
  canAnimateBackground,
  setReducedMotion,
  setWindowFocused,
} from "./renderPower";
import { getCustomSurfaceState, getSystemPolarity, getThemePalette } from "./themeTokens";

let resizeSyncRafId: number | null = null;

export function applyGlobalAppearanceVars(onCustomColorDetected?: () => void): void {
  const s = getState();
  const prefs = s.preferences;
  const root = document.documentElement;
  if (prefs.follow_system_theme) {
    prefs.theme = getSystemPolarity();
  }
  const polarity = prefs.theme === "dark" ? "dark" : "light";
  root.setAttribute("data-theme", polarity);
  root.setAttribute("data-visual-theme", prefs.visual_theme);
  root.classList.toggle("has-global-ascii", prefs.visual_theme !== "paper");
  root.classList.toggle("pdf-warm-paper", Boolean(prefs.pdf_warm_paper_in_dark));

  const customProps = [
    "--accent",
    "--accent-soft",
    "--tab-active-bg",
    "--tab-active-fg",
    "--tab-active-bd",
    "--btn-primary-bg",
    "--btn-primary-hover",
    "--btn-primary-fg",
    "--chip-active-bg",
    "--chip-active-fg",
    "--chip-active-bd",
    "--bg-canvas",
  ];
  if (prefs.visual_theme === "custom") {
    const pal = getThemePalette("custom", polarity, prefs.custom_theme);
    const surf = getCustomSurfaceState(prefs.custom_theme, polarity);
    root.setAttribute("data-custom-surface", surf.customSurface);
    root.style.setProperty("--accent", pal.accent);
    root.style.setProperty(
      "--accent-soft",
      `rgba(${pal.rgb}, ${polarity === "dark" ? 0.18 : 0.12})`,
    );
    root.style.setProperty("--tab-active-bg", pal.tabBg);
    root.style.setProperty("--tab-active-fg", pal.tabFg);
    root.style.setProperty("--tab-active-bd", `rgba(${pal.rgb}, 0.50)`);
    root.style.setProperty("--btn-primary-bg", pal.btnBg);
    root.style.setProperty("--btn-primary-hover", pal.accent);
    root.style.setProperty("--btn-primary-fg", pal.btnFg);
    root.style.setProperty("--chip-active-bg", pal.tabBg);
    root.style.setProperty("--chip-active-fg", pal.tabFg);
    root.style.setProperty("--chip-active-bd", `rgba(${pal.rgb}, 0.48)`);
    root.style.setProperty("--bg-canvas", pal.canvas);
  } else {
    root.removeAttribute("data-custom-surface");
    customProps.forEach((p) => root.style.removeProperty(p));
  }

  const latinStack = resolveLatinFontStack(prefs.latin_font);
  const cjkStack = resolveCjkFontStack(prefs.cjk_font);
  const fallback =
    prefs.latin_font === "Geist" && prefs.cjk_font === "Noto Sans SC" ? "sans-serif" : "serif";
  root.style.setProperty("--font-ui", `${latinStack}, ${cjkStack}, ${fallback}`);
  root.style.setProperty("--font-display", `${latinStack}, ${cjkStack}, ${fallback}`);
  const uiSize = Math.max(12, Math.min(20, Math.round(prefs.ui_size || 14)));
  root.style.setProperty("--ui-size", `${uiSize}px`);
  root.style.setProperty("--ui-scale", (uiSize / 14).toFixed(4));
  root.style.setProperty("--read-leading", String(prefs.read_leading));

  syncAllThemeEngines(onCustomColorDetected);
}

export function syncAllThemeEngines(onCustomColorDetected?: () => void): void {
  const s = getState();
  document.documentElement.classList.toggle(
    "rla-bg-paused",
    !canAnimateBackground(s.preferences.bg_motion, s.view),
  );
  syncLivingAscii();
  syncLivingGradient();
  syncMeadowHero();
  syncCustomThemeBg(onCustomColorDetected);
  syncPreviewAscii();
}

export function initThemeRuntimeListeners(onSystemChange: () => void): void {
  window.addEventListener(
    "pointermove",
    (e) => {
      const vt = getState().preferences.visual_theme;
      if (vt === "meadow") updateMeadowPtr(e.clientX, e.clientY, false);
      else if (ASCII_THEME_KEYS.includes(vt)) updateAsciiPtr(e.clientX, e.clientY, false);
      else if (GRADIENT_THEME_KEYS.includes(vt)) updateGradientPtr(e.clientX, e.clientY, false);
    },
    { passive: true },
  );

  window.addEventListener(
    "pointerdown",
    (e) => {
      const vt = getState().preferences.visual_theme;
      if (vt === "meadow") updateMeadowPtr(e.clientX, e.clientY, true);
      else if (ASCII_THEME_KEYS.includes(vt)) updateAsciiPtr(e.clientX, e.clientY, true);
      else if (GRADIENT_THEME_KEYS.includes(vt)) updateGradientPtr(e.clientX, e.clientY, true);
    },
    { passive: true },
  );

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) resetAsciiSmoothing();
    syncAllThemeEngines();
  });

  window.addEventListener("focus", () => {
    if (setWindowFocused(true)) {
      resetAsciiSmoothing();
      syncAllThemeEngines();
    }
  });

  window.addEventListener("blur", () => {
    if (setWindowFocused(false)) {
      syncAllThemeEngines();
    }
  });

  if (isTauriRuntime()) {
    void getCurrentWindow()
      .onFocusChanged(({ payload }) => {
        if (setWindowFocused(payload)) {
          if (payload) resetAsciiSmoothing();
          syncAllThemeEngines();
        }
      })
      .catch(() => {
        // Ignore listener errors in restricted WebViews
      });
  }

  window.addEventListener("resize", () => {
    if (resizeSyncRafId !== null) return;
    resizeSyncRafId = requestAnimationFrame(() => {
      resizeSyncRafId = null;
      syncAllThemeEngines();
    });
  });

  try {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    mq.addEventListener("change", () => {
      const s = getState();
      if (s.preferences.follow_system_theme) {
        s.preferences.theme = getSystemPolarity();
        applyGlobalAppearanceVars();
        onSystemChange();
      }
    });
  } catch {
    // Ignore matchMedia listener errors in restricted WebViews
  }

  try {
    const motionMq = window.matchMedia("(prefers-reduced-motion: reduce)");
    setReducedMotion(motionMq.matches);
    motionMq.addEventListener("change", () => {
      if (setReducedMotion(motionMq.matches)) {
        syncAllThemeEngines();
      }
    });
  } catch {
    // Ignore matchMedia listener errors in restricted WebViews
  }
}
