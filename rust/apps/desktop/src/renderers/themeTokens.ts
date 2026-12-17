import type { CustomThemeConfig } from "../ipc";
import { getState } from "../state/store";

export interface ThemePalette {
  canvas: string;
  paper: string;
  sheet: string;
  sheetInk: string;
  ink: string;
  inkMuted: string;
  border: string;
  accent: string;
  tabBg: string;
  tabFg: string;
  btnBg: string;
  btnFg: string;
  rgb: string;
}

export interface ThemeTokenSet {
  label: string;
  light: ThemePalette;
  dark: ThemePalette;
}

export interface CustomGradientPreset {
  label: string;
  defaultAccent: string;
  light: { base: [string, string]; blobs: Array<{ x: number; y: number; r: number; color: string }> };
  dark: { base: [string, string]; blobs: Array<{ x: number; y: number; r: number; color: string }> };
}

export const CUSTOM_GRADIENT_PRESETS: Record<string, CustomGradientPreset> = {
  dusk: {
    label: "暮山暖霞",
    defaultAccent: "#b55d35",
    light: {
      base: ["#f7efe4", "#f0decb"],
      blobs: [
        { x: 0.18, y: 0.22, r: 0.68, color: "rgba(236, 180, 142, 0.72)" },
        { x: 0.82, y: 0.30, r: 0.62, color: "rgba(244, 208, 172, 0.66)" },
        { x: 0.52, y: 0.85, r: 0.72, color: "rgba(218, 154, 126, 0.52)" },
      ],
    },
    dark: {
      base: ["#0d111b", "#181d2c"],
      blobs: [
        { x: 0.20, y: 0.24, r: 0.66, color: "rgba(74, 48, 72, 0.76)" },
        { x: 0.80, y: 0.28, r: 0.58, color: "rgba(44, 62, 102, 0.68)" },
        { x: 0.54, y: 0.84, r: 0.70, color: "rgba(116, 56, 46, 0.56)" },
      ],
    },
  },
  pine: {
    label: "深林暮青",
    defaultAccent: "#4c8233",
    light: {
      base: ["#eef5ea", "#ddecd6"],
      blobs: [
        { x: 0.22, y: 0.18, r: 0.68, color: "rgba(176, 214, 156, 0.68)" },
        { x: 0.78, y: 0.42, r: 0.64, color: "rgba(146, 194, 144, 0.55)" },
        { x: 0.40, y: 0.88, r: 0.66, color: "rgba(218, 232, 178, 0.62)" },
      ],
    },
    dark: {
      base: ["#070f0b", "#0e1c15"],
      blobs: [
        { x: 0.24, y: 0.22, r: 0.66, color: "rgba(26, 74, 52, 0.74)" },
        { x: 0.82, y: 0.34, r: 0.58, color: "rgba(38, 92, 60, 0.62)" },
        { x: 0.46, y: 0.86, r: 0.64, color: "rgba(18, 48, 44, 0.68)" },
      ],
    },
  },
  terracotta: {
    label: "陶土书案",
    defaultAccent: "#c93818",
    light: {
      base: ["#f7efe6", "#ecdcc9"],
      blobs: [
        { x: 0.16, y: 0.26, r: 0.66, color: "rgba(232, 178, 140, 0.68)" },
        { x: 0.84, y: 0.22, r: 0.60, color: "rgba(242, 206, 168, 0.62)" },
        { x: 0.60, y: 0.84, r: 0.70, color: "rgba(206, 134, 108, 0.48)" },
      ],
    },
    dark: {
      base: ["#120c0a", "#1c120f"],
      blobs: [
        { x: 0.18, y: 0.24, r: 0.68, color: "rgba(110, 46, 28, 0.72)" },
        { x: 0.82, y: 0.28, r: 0.56, color: "rgba(74, 34, 30, 0.66)" },
        { x: 0.52, y: 0.86, r: 0.68, color: "rgba(148, 62, 32, 0.46)" },
      ],
    },
  },
  nebula: {
    label: "星云深海",
    defaultAccent: "#18688c",
    light: {
      base: ["#edf3fa", "#dae7f5"],
      blobs: [
        { x: 0.22, y: 0.20, r: 0.66, color: "rgba(164, 202, 238, 0.70)" },
        { x: 0.80, y: 0.36, r: 0.64, color: "rgba(182, 186, 236, 0.56)" },
        { x: 0.45, y: 0.86, r: 0.68, color: "rgba(144, 208, 224, 0.58)" },
      ],
    },
    dark: {
      base: ["#060a16", "#0e152b"],
      blobs: [
        { x: 0.22, y: 0.20, r: 0.66, color: "rgba(28, 64, 128, 0.74)" },
        { x: 0.80, y: 0.36, r: 0.62, color: "rgba(62, 46, 118, 0.62)" },
        { x: 0.44, y: 0.86, r: 0.66, color: "rgba(20, 92, 126, 0.64)" },
      ],
    },
  },
  blueleak: {
    label: "沧蓝漏光",
    defaultAccent: "#0d6e9e",
    light: {
      base: ["#e9f4fb", "#d2e9f8"],
      blobs: [
        { x: 0.76, y: 0.18, r: 0.72, color: "rgba(116, 198, 240, 0.74)" },
        { x: 0.12, y: 0.84, r: 0.56, color: "rgba(56, 152, 202, 0.54)" },
        { x: 0.86, y: 0.50, r: 0.48, color: "rgba(248, 253, 255, 0.92)" },
        { x: 0.18, y: 0.46, r: 0.46, color: "rgba(218, 238, 250, 0.60)" },
      ],
    },
    dark: {
      base: ["#02060b", "#05101b"],
      blobs: [
        { x: 0.76, y: 0.14, r: 0.72, color: "rgba(14, 116, 166, 0.84)" },
        { x: 0.10, y: 0.86, r: 0.52, color: "rgba(16, 134, 178, 0.74)" },
        { x: 0.14, y: 0.50, r: 0.44, color: "rgba(1, 3, 7, 0.94)" },
        { x: 0.56, y: 0.86, r: 0.52, color: "rgba(1, 3, 7, 0.96)" },
        { x: 0.88, y: 0.50, r: 0.40, color: "rgba(196, 238, 255, 0.88)" },
      ],
    },
  },
  prism: {
    label: "棱镜霜蓝",
    defaultAccent: "#3c4fc9",
    light: {
      base: ["#eef1fc", "#dce3fa"],
      blobs: [
        { x: 0.50, y: 0.78, r: 0.72, color: "rgba(126, 148, 242, 0.66)" },
        { x: 0.50, y: 0.14, r: 0.56, color: "rgba(146, 206, 238, 0.56)" },
        { x: 0.50, y: 0.48, r: 0.46, color: "rgba(248, 250, 255, 0.82)" },
      ],
    },
    dark: {
      base: ["#04050d", "#090c1c"],
      blobs: [
        { x: 0.50, y: 0.82, r: 0.74, color: "rgba(42, 68, 214, 0.84)" },
        { x: 0.50, y: 0.46, r: 0.54, color: "rgba(138, 128, 255, 0.62)" },
        { x: 0.50, y: 0.08, r: 0.48, color: "rgba(24, 128, 168, 0.56)" },
      ],
    },
  },
};

export const THEME_TOKENS: Record<string, ThemeTokenSet> = {
  meadow: {
    label: "晴日草地",
    light: { canvas: "#f7f9f1", paper: "#fcfef8", sheet: "#ffffff", sheetInk: "#1d2a16", ink: "#1d2b16", inkMuted: "#516747", border: "#d5e2c3", accent: "#4c8233", tabBg: "#e1f0cc", tabFg: "#2b5919", btnBg: "#467d2e", btnFg: "#f9fcf4", rgb: "86, 146, 52" },
    dark: { canvas: "#101710", paper: "#172017", sheet: "#161e16", sheetInk: "#e4efe0", ink: "#e4efe0", inkMuted: "#97b090", border: "#273726", accent: "#86c45e", tabBg: "rgba(134,196,94,0.22)", tabFg: "#cbf0ae", btnBg: "#6baa44", btnFg: "#0e160d", rgb: "134, 196, 94" },
  },
  paper: {
    label: "静默暖纸",
    light: { canvas: "#f7f5f0", paper: "#fcfbf8", sheet: "#ffffff", sheetInk: "#1c1917", ink: "#1d1a16", inkMuted: "#6c645b", border: "#e1dbd0", accent: "#b55d35", tabBg: "#f3e4da", tabFg: "#8c3f1e", btnBg: "#a9542e", btnFg: "#fffaf5", rgb: "120, 102, 86" },
    dark: { canvas: "#171512", paper: "#1f1c18", sheet: "#1d1a17", sheetInk: "#e6dfd5", ink: "#ede7dc", inkMuted: "#a69c8e", border: "#322d26", accent: "#d8835a", tabBg: "rgba(216,131,90,0.22)", tabFg: "#f4c4a8", btnBg: "#c67249", btnFg: "#1b1612", rgb: "214, 198, 176" },
  },
  "ascii-grass": {
    label: "草丝微风",
    light: { canvas: "#eff4e6", paper: "#fafcf6", sheet: "#ffffff", sheetInk: "#1a2614", ink: "#1a2614", inkMuted: "#506344", border: "#d2e0be", accent: "#3b6e28", tabBg: "#e1efce", tabFg: "#244e18", btnBg: "#346622", btnFg: "#f9fcf4", rgb: "88, 152, 54" },
    dark: { canvas: "#0c140e", paper: "#141f16", sheet: "#131c15", sheetInk: "#e4efe2", ink: "#e4efe2", inkMuted: "#95ad91", border: "#243627", accent: "#82bf5a", tabBg: "rgba(130,191,90,0.21)", tabFg: "#cff0b5", btnBg: "#619f3d", btnFg: "#0c140d", rgb: "130, 191, 90" },
  },
  "ascii-ocean": {
    label: "潮涌海洋",
    light: { canvas: "#edf5f8", paper: "#f8fcfd", sheet: "#ffffff", sheetInk: "#122430", ink: "#122430", inkMuted: "#466678", border: "#cbe0e8", accent: "#18688c", tabBg: "#daf0f6", tabFg: "#114e6b", btnBg: "#145e80", btnFg: "#f4fbfd", rgb: "28, 128, 168" },
    dark: { canvas: "#08131e", paper: "#101f2e", sheet: "#0f1d2b", sheetInk: "#e2f0f7", ink: "#e2f0f7", inkMuted: "#8fb2c7", border: "#1f354a", accent: "#5bb8d9", tabBg: "rgba(91,184,217,0.21)", tabFg: "#bfe8f7", btnBg: "#3e9ec2", btnFg: "#07121c", rgb: "91, 184, 217" },
  },
  "ascii-koi": {
    label: "墨池游鲤",
    light: { canvas: "#f6f2ea", paper: "#fcf9f3", sheet: "#ffffff", sheetInk: "#1f1714", ink: "#1f1714", inkMuted: "#69564b", border: "#e1d5c6", accent: "#c93818", tabBg: "#f9e3d7", tabFg: "#9a270e", btnBg: "#c43515", btnFg: "#fff9f5", rgb: "214, 78, 28" },
    dark: { canvas: "#06070a", paper: "#12141a", sheet: "#13151b", sheetInk: "#f2ede7", ink: "#f2ede7", inkMuted: "#a69d94", border: "#272b35", accent: "#ff6b26", tabBg: "rgba(255,107,38,0.22)", tabFg: "#ffd3b8", btnBg: "#e8561a", btnFg: "#fff8f3", rgb: "255, 118, 46" },
  },
  "grad-blue-leak": {
    label: "沧蓝漏光",
    light: { canvas: "#edf5fa", paper: "#f7fbfe", sheet: "#ffffff", sheetInk: "#0f2433", ink: "#0f2433", inkMuted: "#43647a", border: "#c9e0ee", accent: "#0d6e9e", tabBg: "#d9effa", tabFg: "#0a4c70", btnBg: "#0b5f8a", btnFg: "#f4fbff", rgb: "13, 110, 158" },
    dark: { canvas: "#040a11", paper: "#0c1722", sheet: "#0b1621", sheetInk: "#e8f5fc", ink: "#e8f5fc", inkMuted: "#8fb6cc", border: "#1a3044", accent: "#5ec8f2", tabBg: "rgba(94,200,242,0.21)", tabFg: "#cdefff", btnBg: "#2ea8dc", btnFg: "#040d15", rgb: "94, 200, 242" },
  },
  "grad-fractal-glass": {
    label: "棱镜玻璃",
    light: { canvas: "#f0f3fc", paper: "#fafbff", sheet: "#ffffff", sheetInk: "#171c36", ink: "#171c36", inkMuted: "#50587c", border: "#d2d9f2", accent: "#3c4fc9", tabBg: "#e0e6fd", tabFg: "#273594", btnBg: "#3547bc", btnFg: "#f7f9ff", rgb: "60, 79, 201" },
    dark: { canvas: "#050712", paper: "#0e1224", sheet: "#0d1122", sheetInk: "#eceeff", ink: "#eceeff", inkMuted: "#9aa3ce", border: "#202746", accent: "#8b9cff", tabBg: "rgba(139,156,255,0.22)", tabFg: "#d6ddff", btnBg: "#5d70f0", btnFg: "#f5f7ff", rgb: "139, 156, 255" },
  },
  "grad-amber-satin": {
    label: "暮色琥珀",
    light: { canvas: "#faf3ea", paper: "#fefaf5", sheet: "#ffffff", sheetInk: "#291812", ink: "#291812", inkMuted: "#705042", border: "#e8d5c4", accent: "#bd4d1c", tabBg: "#f9e4d4", tabFg: "#8c310d", btnBg: "#b34617", btnFg: "#fff9f3", rgb: "189, 77, 28" },
    dark: { canvas: "#120a09", paper: "#1d1210", sheet: "#1b110f", sheetInk: "#faece2", ink: "#faece2", inkMuted: "#ba9685", border: "#36211c", accent: "#f08b4e", tabBg: "rgba(240,139,78,0.22)", tabFg: "#ffd6bc", btnBg: "#d96b2b", btnFg: "#fff8f2", rgb: "240, 139, 78" },
  },
  custom: {
    label: "自定义主题",
    light: { canvas: "#f4efe6", paper: "#fcfaf5", sheet: "#ffffff", sheetInk: "#1d1a16", ink: "#1d1a16", inkMuted: "#6a5f54", border: "#ddd3c4", accent: "#b55d35", tabBg: "#f3e4da", tabFg: "#8c3f1e", btnBg: "#b55d35", btnFg: "#fffaf5", rgb: "181, 93, 53" },
    dark: { canvas: "#12161e", paper: "#191f2a", sheet: "#171c26", sheetInk: "#eae6df", ink: "#eae6df", inkMuted: "#9ba3b0", border: "#2c3442", accent: "#d8835a", tabBg: "rgba(216,131,90,0.22)", tabFg: "#f4c4a8", btnBg: "#d8835a", btnFg: "#14161a", rgb: "216, 131, 90" },
  },
};

export function getSystemPolarity(): "light" | "dark" {
  try {
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  } catch {
    return "light";
  }
}

export function hexToRgbTriplet(hex: string): [number, number, number] {
  const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || "").trim());
  if (!m) return [181, 93, 53];
  const v = parseInt(m[1], 16);
  return [(v >> 16) & 255, (v >> 8) & 255, v & 255];
}

export function getCustomSurfaceState(cfg: CustomThemeConfig | null | undefined, polarity: "light" | "dark") {
  const uiDark = polarity === "dark";
  const rawVeil = cfg ? Number(cfg.veil_opacity) / 100 : 0.34;
  const va = Math.max(0.05, Math.min(0.85, Number.isFinite(rawVeil) ? rawVeil : 0.34));
  if (!cfg || cfg.media_type === "gradient") {
    return {
      customSurface: uiDark ? ("dark" as const) : ("light" as const),
      darkVeil: uiDark,
      veilAlpha: va,
      veilCss: uiDark ? `rgba(10, 12, 18, ${va.toFixed(2)})` : `rgba(250, 246, 240, ${va.toFixed(2)})`,
    };
  }
  const hasLuma = typeof cfg.detected_luma === "number";
  const imgLuma = hasLuma ? cfg.detected_luma! : uiDark ? 0.25 : 0.65;
  const keepMoodyDarkVeil = uiDark || (hasLuma && imgLuma < 0.38 && va < 0.56);
  const effVa = !uiDark && keepMoodyDarkVeil ? va * 0.72 : va;
  const veilLuma = keepMoodyDarkVeil ? 0.05 : 0.96;
  const effLuma = imgLuma * (1 - effVa) + veilLuma * effVa;
  return {
    customSurface: effLuma < 0.48 ? ("dark" as const) : ("light" as const),
    darkVeil: keepMoodyDarkVeil,
    veilAlpha: effVa,
    veilCss: keepMoodyDarkVeil ? `rgba(8, 14, 22, ${effVa.toFixed(2)})` : `rgba(250, 246, 240, ${effVa.toFixed(2)})`,
  };
}

export function getThemePalette(
  visualTheme: string,
  polarity: "light" | "dark",
  customCfg?: CustomThemeConfig | null,
): ThemePalette {
  if (visualTheme === "custom") {
    const cfg = customCfg ?? getState().preferences.custom_theme;
    const base = THEME_TOKENS.custom[polarity];
    const [r, g, b] = hexToRgbTriplet(cfg.accent_hex || base.accent);
    const dark = polarity === "dark";
    return {
      ...base,
      accent: cfg.accent_hex || base.accent,
      btnBg: cfg.accent_hex || base.btnBg,
      btnFg: dark && r * 0.299 + g * 0.587 + b * 0.114 > 155 ? "#14161a" : "#ffffff",
      tabBg: `rgba(${r}, ${g}, ${b}, ${dark ? 0.24 : 0.15})`,
      tabFg: dark
        ? `rgb(${Math.min(255, r + 75)}, ${Math.min(255, g + 75)}, ${Math.min(255, b + 75)})`
        : `rgb(${Math.max(0, Math.round(r * 0.72))}, ${Math.max(0, Math.round(g * 0.72))}, ${Math.max(0, Math.round(b * 0.72))})`,
      rgb: `${r}, ${g}, ${b}`,
    };
  }
  return (THEME_TOKENS[visualTheme] || THEME_TOKENS.paper)[polarity];
}
