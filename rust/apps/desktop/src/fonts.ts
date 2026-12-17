import "@fontsource-variable/source-serif-4";
import "@fontsource-variable/source-serif-4/wght-italic.css";
import "@fontsource-variable/noto-serif-sc";
import "@fontsource-variable/geist";
import "@fontsource-variable/noto-sans-sc";
import "@fontsource-variable/jetbrains-mono";

export const LATIN_FONT_STACK_MAP: Record<string, string> = {
  "Source Serif 4": '"Source Serif 4 Variable", "Source Serif 4", Georgia, serif',
  "Geist": '"Geist Variable", "Geist", system-ui, sans-serif',
  "JetBrains Mono": '"JetBrains Mono Variable", "JetBrains Mono", monospace',
};

export const CJK_FONT_STACK_MAP: Record<string, string> = {
  "Noto Serif SC": '"Noto Serif SC Variable", "Noto Serif SC", serif',
  "Noto Sans SC": '"Noto Sans SC Variable", "Noto Sans SC", sans-serif',
};

export function resolveLatinFontStack(name: string): string {
  return LATIN_FONT_STACK_MAP[name] ?? LATIN_FONT_STACK_MAP["Source Serif 4"];
}

export function resolveCjkFontStack(name: string): string {
  return CJK_FONT_STACK_MAP[name] ?? CJK_FONT_STACK_MAP["Noto Serif SC"];
}

export function buildExportPdfFontCss(fontMode: string): string {
  if (fontMode === "sans") {
    return '"Geist Variable", "Geist", "Noto Sans SC Variable", "Noto Sans SC", sans-serif';
  }
  if (fontMode === "mono") {
    return '"JetBrains Mono Variable", "JetBrains Mono", "Noto Sans SC Variable", "Noto Sans SC", monospace';
  }
  if (fontMode === "kai") {
    return '"Kaiti SC", "STKaiti", "KaiTi", "Noto Serif SC Variable", "Noto Serif SC", serif';
  }
  return '"Source Serif 4 Variable", "Source Serif 4", "Noto Serif SC Variable", "Noto Serif SC", serif';
}
