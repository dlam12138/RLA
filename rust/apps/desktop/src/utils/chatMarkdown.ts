import { Idiomorph } from "idiomorph";
import hljs from "highlight.js/lib/core";
import bash from "highlight.js/lib/languages/bash";
import c from "highlight.js/lib/languages/c";
import cpp from "highlight.js/lib/languages/cpp";
import css from "highlight.js/lib/languages/css";
import diff from "highlight.js/lib/languages/diff";
import java from "highlight.js/lib/languages/java";
import javascript from "highlight.js/lib/languages/javascript";
import json from "highlight.js/lib/languages/json";
import latex from "highlight.js/lib/languages/latex";
import markdown from "highlight.js/lib/languages/markdown";
import matlab from "highlight.js/lib/languages/matlab";
import python from "highlight.js/lib/languages/python";
import r from "highlight.js/lib/languages/r";
import rust from "highlight.js/lib/languages/rust";
import sql from "highlight.js/lib/languages/sql";
import typescript from "highlight.js/lib/languages/typescript";
import xml from "highlight.js/lib/languages/xml";
import yaml from "highlight.js/lib/languages/yaml";
import katex from "katex";
import "katex/contrib/mhchem";
import "katex/dist/katex.min.css";
import MarkdownIt, { type Token } from "markdown-it";
import { escapeAttr, escapeHtml } from "./html";
import { splitMessageSegments } from "./intelligentUi";
import { healStreamingMarkdown } from "./streamRenderer";

hljs.registerLanguage("bash", bash);
hljs.registerLanguage("sh", bash);
hljs.registerLanguage("shell", bash);
hljs.registerLanguage("c", c);
hljs.registerLanguage("cpp", cpp);
hljs.registerLanguage("css", css);
hljs.registerLanguage("diff", diff);
hljs.registerLanguage("java", java);
hljs.registerLanguage("javascript", javascript);
hljs.registerLanguage("js", javascript);
hljs.registerLanguage("json", json);
hljs.registerLanguage("latex", latex);
hljs.registerLanguage("tex", latex);
hljs.registerLanguage("markdown", markdown);
hljs.registerLanguage("md", markdown);
hljs.registerLanguage("matlab", matlab);
hljs.registerLanguage("python", python);
hljs.registerLanguage("py", python);
hljs.registerLanguage("r", r);
hljs.registerLanguage("rust", rust);
hljs.registerLanguage("rs", rust);
hljs.registerLanguage("sql", sql);
hljs.registerLanguage("typescript", typescript);
hljs.registerLanguage("ts", typescript);
hljs.registerLanguage("xml", xml);
hljs.registerLanguage("html", xml);
hljs.registerLanguage("svg", xml);
hljs.registerLanguage("yaml", yaml);
hljs.registerLanguage("yml", yaml);

interface MdEnv {
  [key: string]: unknown;
  [key: symbol]: unknown;
  linkifyPages?: boolean;
  streaming?: boolean;
  unclosedMermaid?: boolean;
  mermaidBlockCount?: number;
  totalMermaidBlocks?: number;
}

const MATH_TOKEN_PREFIX = "\uE000RLAMATH_";
const MATH_TOKEN_SUFFIX = "\uE001";

function hashString(input: string): string {
  let h = 2166136261;
  for (let i = 0; i < input.length; i += 1) {
    h ^= input.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(36);
}

function renderKatexSafe(tex: string, displayMode: boolean): string {
  try {
    const html = katex.renderToString(tex.trim(), {
      displayMode,
      throwOnError: false,
      strict: "ignore",
      trust: false,
    });
    return displayMode
      ? `<div class="chat-math-block">${html}</div>`
      : `<span class="chat-math-inline">${html}</span>`;
  } catch {
    return displayMode
      ? `<pre class="chat-code-pre"><code>${escapeHtml(tex)}</code></pre>`
      : `<code>${escapeHtml(tex)}</code>`;
  }
}

/**
 * Extracts closed LaTeX/mhchem math expressions outside fenced code blocks and inline code spans,
 * replacing them with opaque placeholders so markdown-it never corrupts underscores or backslashes.
 */
function protectMathTokens(src: string): { text: string; tokens: string[] } {
  const tokens: string[] = [];
  const pushMath = (tex: string, displayMode: boolean): string => {
    const idx = tokens.length;
    tokens.push(renderKatexSafe(tex, displayMode));
    return `${MATH_TOKEN_PREFIX}${idx}${MATH_TOKEN_SUFFIX}`;
  };

  let out = "";
  let i = 0;
  const len = src.length;

  while (i < len) {
    // Preserve fenced code blocks ``` ... ```
    if (src[i] === "`" && src.startsWith("```", i) && (i === 0 || src[i - 1] === "\n")) {
      const closeFence = src.indexOf("```", i + 3);
      if (closeFence >= 0) {
        const end = closeFence + 3;
        out += src.slice(i, end);
        i = end;
        continue;
      }
      out += src.slice(i);
      break;
    }

    // Preserve inline code spans ` ... `
    if (src[i] === "`") {
      let tickLen = 1;
      while (i + tickLen < len && src[i + tickLen] === "`") tickLen += 1;
      const delim = "`".repeat(tickLen);
      const closeTick = src.indexOf(delim, i + tickLen);
      if (closeTick >= 0) {
        const end = closeTick + tickLen;
        out += src.slice(i, end);
        i = end;
        continue;
      }
      out += delim;
      i += tickLen;
      continue;
    }

    // Escaped dollar or backslash
    if (src[i] === "\\" && i + 1 < len) {
      // Display math \[ ... \]
      if (src[i + 1] === "[") {
        const closeIdx = src.indexOf("\\]", i + 2);
        if (closeIdx >= 0) {
          out += pushMath(src.slice(i + 2, closeIdx), true);
          i = closeIdx + 2;
          continue;
        }
      }
      // Inline math \( ... \)
      if (src[i + 1] === "(") {
        const closeIdx = src.indexOf("\\)", i + 2);
        if (closeIdx >= 0) {
          out += pushMath(src.slice(i + 2, closeIdx), false);
          i = closeIdx + 2;
          continue;
        }
      }
      if (src[i + 1] === "$") {
        out += "\\$";
        i += 2;
        continue;
      }
    }

    // Display math $$ ... $$
    if (src[i] === "$" && src[i + 1] === "$") {
      const closeIdx = src.indexOf("$$", i + 2);
      if (closeIdx >= 0) {
        const inner = src.slice(i + 2, closeIdx);
        if (inner.trim().length > 0) {
          out += pushMath(inner, true);
          i = closeIdx + 2;
          continue;
        }
      }
      out += "$$";
      i += 2;
      continue;
    }

    // Inline math $ ... $ (with currency guard)
    if (src[i] === "$") {
      const prev = i > 0 ? src[i - 1] : "";
      const next = i + 1 < len ? src[i + 1] : "";
      if (
        next &&
        !/\s/.test(next) &&
        prev !== "\\" &&
        !/[0-9A-Za-z]/.test(prev)
      ) {
        let j = i + 1;
        let found = -1;
        while (j < len && src[j] !== "\n") {
          if (src[j] === "\\" && j + 1 < len) {
            j += 2;
            continue;
          }
          if (src[j] === "$") {
            const beforeClose = src[j - 1];
            const afterClose = j + 1 < len ? src[j + 1] : "";
            if (!/\s/.test(beforeClose) && !/[0-9A-Za-z]/.test(afterClose)) {
              found = j;
              break;
            }
          }
          j += 1;
        }
        if (found > i + 1) {
          const inner = src.slice(i + 1, found);
          // Skip likely currency expressions like "$5 and $10" or pure numbers
          if (!/^\d[\d,.\s]*$/.test(inner.trim())) {
            out += pushMath(inner, false);
            i = found + 1;
            continue;
          }
        }
      }
    }

    out += src[i];
    i += 1;
  }

  return { text: out, tokens };
}

function restoreMathTokens(html: string, tokens: string[]): string {
  if (tokens.length === 0) return html;
  return html.replace(
    new RegExp(`${MATH_TOKEN_PREFIX}(\\d+)${MATH_TOKEN_SUFFIX}`, "g"),
    (_m, idxStr: string) => tokens[Number(idxStr)] ?? "",
  );
}

const PAGE_REF_RE =
  /\[P(\d{1,3})(?:\s*[–—\-~～]\s*P?(\d{1,3})|(?:\s*[,，、]\s*P?(\d{1,3}))+)?\]|(^|[\s(（，,。；;、])P(\d{1,3})(?=$|[\s)），,。；;、:：])/g;

function makePageRefButton(firstPage: string, label: string): string {
  const safePage = escapeAttr(firstPage);
  const safeLabel = escapeHtml(label);
  return `<button type="button" class="agent-page-ref" data-chat-action="jump-page" data-page="${safePage}" title="跳转到 PDF 第 ${safePage} 页">${safeLabel}</button>`;
}

function buildMdInstance() {
  const md = MarkdownIt({
    html: false,
    linkify: true,
    typographer: false,
    breaks: true,
  });

  md.validateLink = (url: string) => /^https?:\/\//i.test(url.trim());

  md.renderer.rules.link_open = (tokens, idx) => {
    const token = tokens[idx];
    const href = String(token.attrGet("href") ?? "");
    if (!/^https?:\/\//i.test(href)) {
      return '<span class="chat-blocked-link">';
    }
    const safeHref = escapeAttr(href);
    return `<a href="#" class="chat-ext-link" data-chat-action="open-ext-link" data-href="${safeHref}" title="${safeHref}">`;
  };

  md.renderer.rules.link_close = (tokens, idx) => {
    for (let i = idx - 1; i >= 0; i -= 1) {
      if (tokens[i].type === "link_open") {
        const href = String(tokens[i].attrGet("href") ?? "");
        return /^https?:\/\//i.test(href) ? "</a>" : "</span>";
      }
    }
    return "</a>";
  };

  md.renderer.rules.image = (tokens, idx) => {
    const alt = tokens[idx].content || "外链图片";
    return `<span class="chat-img-alt">[图片：${escapeHtml(alt)}]</span>`;
  };

  md.renderer.rules.table_open = () => '<div class="chat-table-wrap"><table>';
  md.renderer.rules.table_close = () => "</table></div>";

  md.renderer.rules.fence = (tokens, idx, _options, envRaw) => {
    const env = (envRaw ?? {}) as MdEnv;
    const token = tokens[idx];
    const rawInfo = (token.info || "").trim();
    const lang = rawInfo.split(/\s+/)[0].toLowerCase();
    const code = token.content.replace(/\n$/, "");

    if (lang === "mermaid") {
      env.mermaidBlockCount = (env.mermaidBlockCount ?? 0) + 1;
      const isTrailingStreaming = Boolean(
        env.unclosedMermaid && env.mermaidBlockCount === env.totalMermaidBlocks,
      );
      const hash = hashString(code.trim());
      const encoded = encodeURIComponent(code);
      const statusText = isTrailingStreaming ? "等待图表代码完成…" : "正在渲染图表…";
      return `<div class="chat-mermaid-card" data-mermaid-hash="${escapeAttr(hash)}" data-mermaid-src="${escapeAttr(encoded)}" data-mermaid-streaming="${isTrailingStreaming ? "true" : "false"}">
  <div class="chat-mermaid-head">
    <span class="chat-mermaid-title">Mermaid 图表</span>
    <div class="chat-mermaid-actions">
      <button type="button" class="chat-code-copy" data-chat-action="mermaid-toggle">源码</button>
      <button type="button" class="chat-code-copy" data-chat-action="mermaid-zoom">放大</button>
      <button type="button" class="chat-code-copy" data-chat-action="copy-mermaid">复制</button>
    </div>
  </div>
  <div class="chat-mermaid-stage"><span class="chat-mermaid-status">${statusText}</span></div>
  <pre class="chat-mermaid-source" hidden><code>${escapeHtml(code)}</code></pre>
</div>`;
    }

    let highlighted = "";
    if (lang && hljs.getLanguage(lang)) {
      try {
        highlighted = hljs.highlight(code, { language: lang, ignoreIllegals: true }).value;
      } catch {
        highlighted = escapeHtml(code);
      }
    } else {
      highlighted = escapeHtml(code);
    }
    const displayLang = lang || "text";
    return `<div class="chat-code-card">
  <div class="chat-code-head">
    <span class="chat-code-lang">${escapeHtml(displayLang)}</span>
    <button type="button" class="chat-code-copy" data-chat-action="copy-code">复制</button>
  </div>
  <pre class="chat-code-pre"><code class="hljs language-${escapeAttr(displayLang)}">${highlighted}</code></pre>
</div>`;
  };

  md.core.ruler.after("inline", "rla_page_refs", (state) => {
    const env = (state.env ?? {}) as MdEnv;
    if (!env.linkifyPages) return;

    for (const blockToken of state.tokens) {
      if (blockToken.type !== "inline" || !blockToken.children) continue;
      const nextChildren: Token[] = [];
      let insideLink = false;

      for (const child of blockToken.children) {
        if (child.type === "link_open") {
          insideLink = true;
          nextChildren.push(child);
          continue;
        }
        if (child.type === "link_close") {
          insideLink = false;
          nextChildren.push(child);
          continue;
        }
        if (child.type !== "text" || insideLink || !child.content.includes("P")) {
          nextChildren.push(child);
          continue;
        }

        const content = child.content;
        PAGE_REF_RE.lastIndex = 0;
        let lastIdx = 0;
        let match: RegExpExecArray | null;
        let replaced = false;

        while ((match = PAGE_REF_RE.exec(content)) !== null) {
          replaced = true;
          if (match.index > lastIdx) {
            const t = new state.Token("text", "", 0);
            t.content = content.slice(lastIdx, match.index);
            nextChildren.push(t);
          }

          if (match[1]) {
            const label = match[0].slice(1, -1).trim();
            const h = new state.Token("html_inline", "", 0);
            h.content = makePageRefButton(match[1], label);
            nextChildren.push(h);
          } else {
            const prefix = match[4] ?? "";
            const pageNo = match[5];
            if (prefix) {
              const pTok = new state.Token("text", "", 0);
              pTok.content = prefix;
              nextChildren.push(pTok);
            }
            const h = new state.Token("html_inline", "", 0);
            h.content = makePageRefButton(pageNo, `P${pageNo}`);
            nextChildren.push(h);
          }

          lastIdx = match.index + match[0].length;
        }

        if (!replaced) {
          nextChildren.push(child);
        } else if (lastIdx < content.length) {
          const tail = new state.Token("text", "", 0);
          tail.content = content.slice(lastIdx);
          nextChildren.push(tail);
        }
      }

      blockToken.children = nextChildren;
    }
  });

  return md;
}

const mdEngine = buildMdInstance();

function hasUnclosedTrailingMermaid(rawSeg: string): boolean {
  const fenceOpenRe = /^```([a-zA-Z0-9_-]*)/gm;
  let inside = false;
  let openLang = "";
  let m: RegExpExecArray | null;
  while ((m = fenceOpenRe.exec(rawSeg)) !== null) {
    if (!inside) {
      inside = true;
      openLang = (m[1] || "").toLowerCase();
    } else {
      inside = false;
      openLang = "";
    }
  }
  return inside && openLang === "mermaid";
}

function countMermaidFences(text: string): number {
  const matches = text.match(/^```mermaid[ \t]*$/gim);
  return matches ? matches.length : 0;
}

export function renderScientificMarkdown(
  rawText: string,
  opts: { streaming: boolean; linkifyPages: boolean },
): string {
  const normalized = rawText.replace(/\r\n/g, "\n");
  const unclosedMermaid = opts.streaming && hasUnclosedTrailingMermaid(normalized);
  const healed = opts.streaming ? healStreamingMarkdown(normalized) : normalized;
  const { text: protectedText, tokens } = protectMathTokens(healed);
  const env: MdEnv = {
    linkifyPages: opts.linkifyPages,
    streaming: opts.streaming,
    unclosedMermaid,
    mermaidBlockCount: 0,
    totalMermaidBlocks: countMermaidFences(protectedText),
  };
  const rendered = mdEngine.render(protectedText, env);
  return restoreMathTokens(rendered, tokens);
}

/**
 * Renders an assistant reply as alternating scientific Markdown segments and inline
 * theme-matched Open Intelligent UI surfaces.
 */
export function renderHybridMessageBodyHtml(
  rawText: string,
  opts: {
    msgKey: string;
    msgIdx: number;
    iuiMode: boolean;
    streaming: boolean;
    linkifyPages: boolean;
  },
): string {
  const segments = splitMessageSegments(rawText, opts.iuiMode);
  if (segments.length === 0) return "";
  return segments
    .map((seg) => {
      if (seg.kind === "iui") {
        const key = `${opts.msgKey}:iui:${seg.index}`;
        return `<div class="agent-iui-host" data-iui-key="${escapeAttr(key)}" data-iui-index="${seg.index}" data-msg-idx="${opts.msgIdx}"></div>`;
      }
      const mdHtml = renderScientificMarkdown(seg.text, {
        streaming: opts.streaming,
        linkifyPages: opts.linkifyPages,
      });
      return `<div class="chat-md-seg">${mdHtml}</div>`;
    })
    .join("");
}

/**
 * Incrementally morphs `.agent-md-body` children using Idiomorph so live streaming never
 * flickers, preserves text selection, and keeps mounted IUI / Mermaid nodes alive.
 */
export function patchMessageBodyInPlace(bodyEl: HTMLElement, nextInnerHtml: string): void {
  Idiomorph.morph(bodyEl, `<div class="agent-md-body">${nextInnerHtml}</div>`, {
    morphStyle: "innerHTML",
    callbacks: {
      beforeNodeMorphed(oldNode, newNode) {
        if (oldNode instanceof HTMLElement && newNode instanceof HTMLElement) {
          if (
            oldNode.classList.contains("agent-iui-host") &&
            newNode.classList.contains("agent-iui-host") &&
            oldNode.dataset.iuiKey &&
            oldNode.dataset.iuiKey === newNode.dataset.iuiKey
          ) {
            if (newNode.dataset.msgIdx) oldNode.dataset.msgIdx = newNode.dataset.msgIdx;
            if (newNode.dataset.iuiIndex) oldNode.dataset.iuiIndex = newNode.dataset.iuiIndex;
            return false;
          }
          if (
            oldNode.classList.contains("chat-mermaid-card") &&
            newNode.classList.contains("chat-mermaid-card") &&
            oldNode.dataset.mermaidHash &&
            oldNode.dataset.mermaidHash === newNode.dataset.mermaidHash &&
            oldNode.dataset.mermaidRendered === "1"
          ) {
            return false;
          }
        }
        return true;
      },
    },
  });
}

type MermaidModule = typeof import("mermaid").default;

let mermaidLoaderPromise: Promise<MermaidModule> | null = null;
let mermaidRenderSeq = 0;
let lastMermaidThemeKey = "";
const mermaidSvgCache = new Map<string, string>();

function readMermaidThemeVars() {
  const cs = getComputedStyle(document.documentElement);
  const v = (name: string, fallback: string) => cs.getPropertyValue(name).trim() || fallback;
  const isDark = document.documentElement.dataset.theme === "dark";
  const vtheme = document.documentElement.dataset.visualTheme || "paper";
  const themeKey = `${isDark ? "dark" : "light"}:${vtheme}`;
  return {
    themeKey,
    darkMode: isDark,
    vars: {
      background: "transparent",
      fontFamily: v("--font-ui", "sans-serif"),
      primaryColor: v("--bg-subtle", isDark ? "#1e2a35" : "#efebe2"),
      primaryTextColor: v("--ink", isDark ? "#eef3f8" : "#1d1a16"),
      primaryBorderColor: v("--accent", isDark ? "#5ec8f2" : "#b55d35"),
      secondaryColor: v("--bg-paper", isDark ? "#14202b" : "#fcfbf8"),
      secondaryTextColor: v("--ink", isDark ? "#eef3f8" : "#1d1a16"),
      secondaryBorderColor: v("--border-strong", isDark ? "#33485b" : "#ccc3b2"),
      tertiaryColor: v("--bg-canvas", isDark ? "#0d161f" : "#f7f5f0"),
      tertiaryTextColor: v("--ink-muted", isDark ? "#9cb0c4" : "#6c645b"),
      lineColor: v("--border-strong", isDark ? "#567089" : "#8c8274"),
      textColor: v("--ink", isDark ? "#eef3f8" : "#1d1a16"),
      nodeTextColor: v("--ink", isDark ? "#eef3f8" : "#1d1a16"),
      edgeLabelBackground: v("--bg-paper", isDark ? "#14202b" : "#fcfbf8"),
      clusterBkg: "transparent",
      clusterBorder: v("--border-strong", isDark ? "#33485b" : "#ccc3b2"),
    },
  };
}

async function ensureMermaid(themeCfg: ReturnType<typeof readMermaidThemeVars>): Promise<MermaidModule> {
  if (!mermaidLoaderPromise) {
    mermaidLoaderPromise = import("mermaid").then((m) => m.default);
  }
  const mermaid = await mermaidLoaderPromise;
  if (lastMermaidThemeKey !== themeCfg.themeKey) {
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: "strict",
      theme: "base",
      themeVariables: themeCfg.vars,
      fontSize: 13,
    });
    lastMermaidThemeKey = themeCfg.themeKey;
  }
  return mermaid;
}

export function syncMermaidDiagramsInFeed(feed: HTMLElement): void {
  const cards = Array.from(feed.querySelectorAll<HTMLElement>(".chat-mermaid-card"));
  if (cards.length === 0) return;

  const themeCfg = readMermaidThemeVars();
  const pending = cards.filter(
    (card) =>
      card.dataset.mermaidStreaming !== "true" &&
      (card.dataset.mermaidRendered !== "1" || card.dataset.mermaidThemeKey !== themeCfg.themeKey),
  );
  if (pending.length === 0) return;

  void ensureMermaid(themeCfg)
    .then(async (mermaid) => {
      for (const card of pending) {
        if (!card.isConnected) continue;
        const hash = card.dataset.mermaidHash || "";
        const rawEncoded = card.dataset.mermaidSrc || "";
        let src = "";
        try {
          src = decodeURIComponent(rawEncoded);
        } catch {
          src = rawEncoded;
        }
        const stage = card.querySelector<HTMLElement>(".chat-mermaid-stage");
        const srcPre = card.querySelector<HTMLElement>(".chat-mermaid-source");
        const toggleBtn = card.querySelector<HTMLElement>('[data-chat-action="mermaid-toggle"]');
        if (!stage || !src.trim()) continue;

        const cacheKey = `${themeCfg.themeKey}:${hash}`;
        let svg = mermaidSvgCache.get(cacheKey);
        if (!svg) {
          try {
            mermaidRenderSeq += 1;
            const out = await mermaid.render(`rla-mmd-${mermaidRenderSeq}`, src);
            svg = out.svg;
            mermaidSvgCache.set(cacheKey, svg);
          } catch {
            stage.innerHTML = `<span class="chat-mermaid-status is-error">图表语法暂无法渲染，已切至源码</span>`;
            if (srcPre) srcPre.hidden = false;
            if (toggleBtn) toggleBtn.textContent = "图表";
            card.dataset.mermaidRendered = "1";
            card.dataset.mermaidThemeKey = themeCfg.themeKey;
            continue;
          }
        }
        if (!card.isConnected) continue;
        stage.innerHTML = svg;
        stage.hidden = false;
        if (srcPre) srcPre.hidden = true;
        if (toggleBtn) toggleBtn.textContent = "源码";
        card.dataset.mermaidRendered = "1";
        card.dataset.mermaidThemeKey = themeCfg.themeKey;
      }
    })
    .catch(() => {
      for (const card of pending) {
        const stage = card.querySelector<HTMLElement>(".chat-mermaid-stage");
        const srcPre = card.querySelector<HTMLElement>(".chat-mermaid-source");
        if (stage) {
          stage.innerHTML = `<span class="chat-mermaid-status is-error">Mermaid 渲染模块加载失败，请查看源码</span>`;
        }
        if (srcPre) srcPre.hidden = false;
      }
    });
}

let mermaidLightboxEscapeBound = false;
let lightboxState: {
  svgEl: SVGSVGElement | null;
  baseW: number;
  baseH: number;
  scale: number;
  applyScale: (nextScale: number) => void;
  fitToViewport: () => void;
} | null = null;

function parseSvgIntrinsicSize(svgEl: SVGSVGElement): { width: number; height: number } {
  const vb = svgEl.viewBox?.baseVal;
  if (vb && vb.width > 0 && vb.height > 0) {
    return { width: vb.width, height: vb.height };
  }
  const attrW = parseFloat(svgEl.getAttribute("width") || "");
  const attrH = parseFloat(svgEl.getAttribute("height") || "");
  if (Number.isFinite(attrW) && attrW > 0 && Number.isFinite(attrH) && attrH > 0) {
    return { width: attrW, height: attrH };
  }
  const rect = svgEl.getBoundingClientRect();
  return {
    width: Math.max(120, rect.width || 640),
    height: Math.max(80, rect.height || 400),
  };
}

export function openMermaidLightbox(svgMarkup: string): void {
  if (!svgMarkup.trim()) return;
  let overlay = document.getElementById("chat-mermaid-lightbox");
  if (!overlay) {
    overlay = document.createElement("div");
    overlay.id = "chat-mermaid-lightbox";
    overlay.className = "chat-mermaid-lightbox";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-label", "Mermaid 图表预览");
    overlay.innerHTML = `
      <div class="chat-mermaid-lightbox-card">
        <div class="chat-mermaid-lightbox-head">
          <span>Mermaid 图表预览</span>
          <div class="chat-mermaid-lightbox-tools">
            <button type="button" class="btn sm ghost" data-lb-action="fit">自适应</button>
            <button type="button" class="btn sm ghost" data-lb-action="zoom-out" title="缩小">−</button>
            <button type="button" class="btn sm ghost chat-lb-zoom-readout" data-lb-action="zoom-100" title="恢复 100%">100%</button>
            <button type="button" class="btn sm ghost" data-lb-action="zoom-in" title="放大">+</button>
            <button type="button" class="btn sm ghost" data-lightbox-close>关闭</button>
          </div>
        </div>
        <div class="chat-mermaid-lightbox-body">
          <div class="chat-mermaid-lightbox-canvas"></div>
        </div>
      </div>`;

    const bodyEl = overlay.querySelector<HTMLElement>(".chat-mermaid-lightbox-body");

    overlay.addEventListener("click", (e) => {
      const target = e.target as HTMLElement | null;
      if (target === overlay || target?.closest("[data-lightbox-close]")) {
        overlay?.classList.remove("open");
        return;
      }
      const actBtn = target?.closest<HTMLElement>("[data-lb-action]");
      if (!actBtn || !lightboxState) return;
      const act = actBtn.dataset.lbAction;
      if (act === "fit") {
        lightboxState.fitToViewport();
      } else if (act === "zoom-in") {
        lightboxState.applyScale(lightboxState.scale * 1.25);
      } else if (act === "zoom-out") {
        lightboxState.applyScale(lightboxState.scale * 0.8);
      } else if (act === "zoom-100") {
        lightboxState.applyScale(1);
        if (bodyEl) {
          bodyEl.scrollTop = 0;
          bodyEl.scrollLeft = 0;
        }
      }
    });

    if (bodyEl) {
      bodyEl.addEventListener(
        "wheel",
        (e) => {
          if (!(e.ctrlKey || e.metaKey) || !lightboxState) return;
          e.preventDefault();
          const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
          lightboxState.applyScale(lightboxState.scale * factor);
        },
        { passive: false },
      );

      let dragging = false;
      let startX = 0;
      let startY = 0;
      let startScrollL = 0;
      let startScrollT = 0;

      bodyEl.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 || !bodyEl.classList.contains("is-pannable")) return;
        dragging = true;
        startX = e.clientX;
        startY = e.clientY;
        startScrollL = bodyEl.scrollLeft;
        startScrollT = bodyEl.scrollTop;
        bodyEl.classList.add("dragging");
        bodyEl.setPointerCapture(e.pointerId);
      });

      bodyEl.addEventListener("pointermove", (e) => {
        if (!dragging) return;
        bodyEl.scrollLeft = startScrollL - (e.clientX - startX);
        bodyEl.scrollTop = startScrollT - (e.clientY - startY);
      });

      const endDrag = (e: PointerEvent) => {
        if (!dragging) return;
        dragging = false;
        bodyEl.classList.remove("dragging");
        try {
          bodyEl.releasePointerCapture(e.pointerId);
        } catch {
          // ignore already released pointer
        }
      };
      bodyEl.addEventListener("pointerup", endDrag);
      bodyEl.addEventListener("pointercancel", endDrag);
    }

    document.body.appendChild(overlay);
  }

  if (!mermaidLightboxEscapeBound) {
    mermaidLightboxEscapeBound = true;
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        document.getElementById("chat-mermaid-lightbox")?.classList.remove("open");
      }
    });
  }

  const bodyEl = overlay.querySelector<HTMLElement>(".chat-mermaid-lightbox-body");
  const canvasEl = overlay.querySelector<HTMLElement>(".chat-mermaid-lightbox-canvas");
  const readoutEl = overlay.querySelector<HTMLElement>(".chat-lb-zoom-readout");
  if (!bodyEl || !canvasEl) return;

  canvasEl.innerHTML = svgMarkup;
  const svgEl = canvasEl.querySelector<SVGSVGElement>("svg");
  if (!svgEl) return;

  svgEl.style.maxWidth = "none";
  svgEl.style.maxHeight = "none";
  const size = parseSvgIntrinsicSize(svgEl);

  const state = {
    svgEl,
    baseW: size.width,
    baseH: size.height,
    scale: 1,
    applyScale(nextScale: number) {
      const clamped = Math.max(0.25, Math.min(3.0, nextScale));
      state.scale = clamped;
      svgEl.style.width = `${Math.round(state.baseW * clamped)}px`;
      svgEl.style.height = `${Math.round(state.baseH * clamped)}px`;
      if (readoutEl) readoutEl.textContent = `${Math.round(clamped * 100)}%`;
      const overflow =
        bodyEl.scrollWidth > bodyEl.clientWidth + 2 ||
        bodyEl.scrollHeight > bodyEl.clientHeight + 2;
      bodyEl.classList.toggle("is-pannable", overflow);
    },
    fitToViewport() {
      const availW = Math.max(120, bodyEl.clientWidth - 40);
      const availH = Math.max(120, bodyEl.clientHeight - 40);
      const fitScale = Math.max(0.25, Math.min(1.5, availW / state.baseW, availH / state.baseH));
      state.applyScale(fitScale);
      bodyEl.scrollTop = 0;
      bodyEl.scrollLeft = 0;
    },
  };
  lightboxState = state;

  overlay.classList.add("open");
  requestAnimationFrame(() => {
    if (!overlay?.classList.contains("open") || lightboxState !== state) return;
    state.fitToViewport();
  });
}
