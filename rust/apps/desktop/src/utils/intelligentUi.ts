import type { MountedUI, Scheme } from "@open-intelligent-ui/web";
import type { AgentChatMessage } from "../state/types";
import { getState, showToast } from "../state/store";

type WebModule = typeof import("@open-intelligent-ui/web");

let webRuntimePromise: Promise<WebModule> | null = null;
let promptPromise: Promise<string> | null = null;

async function loadIntelligentUiRuntime(): Promise<WebModule> {
  if (!webRuntimePromise) {
    webRuntimePromise = Promise.all([
      import("@open-intelligent-ui/web"),
      import("@open-intelligent-ui/web/styles.css"),
    ])
      .then(([mod]) => mod)
      .catch((err) => {
        webRuntimePromise = null;
        throw err;
      });
  }
  return webRuntimePromise;
}

/**
 * Lazily builds RLA-tailored authoring instructions using `@open-intelligent-ui/core/prompt`
 * so the main startup bundle never pays the cost of the UI SDK catalog.
 */
export async function buildRlaIuiInstructions(): Promise<string> {
  if (!promptPromise) {
    promptPromise = import("@open-intelligent-ui/core/prompt")
      .then(({ buildSystemPrompt }) => {
        const base = buildSystemPrompt({
          components: "core",
          motion: true,
          tools: [
            {
              name: "getCurrentPaper",
              kind: "read",
              description: "获取当前阅读文献的公开题录、摘要与已核验指标（不含手写笔记）。",
              output: "{ id, title, title_zh, authors, venue, year, doi, keywords, abstract_text, evidence }",
            },
            {
              name: "listContextPapers",
              kind: "read",
              description: "获取当前对话上下文中的文献列表。",
              output: "[{ id, title, venue, year, doi, keywords }]",
            },
          ],
          instructions: [
            "你运行在本地科研文献工作台 RLA 的 AI 伴读侧栏（宽度约 400px，空间紧凑）。",
            "请采用「精炼 Markdown 正文 + 按需内联 ```iui 交互块」的混排模式：",
            "1) 论文综述、核心观点总结、实验对比、公式推导与引用分析请直接用高质量 Markdown 输出（支持 GFM 表格、KaTeX `$...$` / `$$...$$` / `\\ce{...}` 化学式、代码块与可点击 `[P2]` 页码角标），切勿把普通文字总结硬塞进大图标 PPT 卡片。",
            "2) 仅当确实需要可交互视图时（如分子结构视图切换、变量滑块探索、交互图表/筛选器/计算小工具），在正文合适位置插入 ```iui ... ``` 代码块，前后文字照常保留。",
            "3) 静态机理路线图或流程图优先使用 ```mermaid 代码块。",
            "严禁使用 <script>、<iframe> 或外链图片；不要使用 emoji 当图标；如需引导继续追问或打开某篇文献，可使用 send(\"问题文本\")。",
            "配色会自动继承宿主 RLA 主题变量，不要写死深浅背景色。",
          ].join("\n"),
        });
        return `## 混排交互界面模式（Markdown + Open Intelligent UI）\n正文分析请用精炼 Markdown / KaTeX / 表格 / Mermaid；仅将可交互组件放在 \`\`\`iui ... \`\`\` 代码块中内联嵌入，不要用 IUI 包裹整篇回答。\n\n${base}`;
      })
      .catch((err) => {
        promptPromise = null;
        throw err;
      });
  }
  return promptPromise;
}

const IUI_ROOT_TAG_RE =
  /^\s*<(?:state|derive|card|row|col|box|grid|stack|spacer|text|divider|Chart|Stat|DataTable|Tabs|TabList|TabPanel|Slider|Button|Switch|Checkbox|Select|Input|Progress|Badge|svg)\b/;

export type MessageSegment =
  | { kind: "markdown"; text: string }
  | { kind: "iui"; source: string; index: number };

export interface ExtractedIui {
  isIui: boolean;
  source: string;
}

/**
 * Splits an assistant message into alternating Markdown segments and inline ```iui blocks
 * (supporting multiple blocks per turn as well as an unclosed trailing streaming fence).
 */
export function splitMessageSegments(rawText: string, iuiModeHint: boolean): MessageSegment[] {
  const normalized = (rawText ?? "").replace(/\r\n/g, "\n");
  if (!normalized) return [];

  const segments: MessageSegment[] = [];
  const openRe = /```iui[ \t]*\n/gi;
  let cursor = 0;
  let iuiIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = openRe.exec(normalized)) !== null) {
    if (match.index > cursor) {
      const before = normalized.slice(cursor, match.index);
      if (before.trim()) {
        segments.push({ kind: "markdown", text: before });
      }
    }
    const contentStart = match.index + match[0].length;
    const closeIdx = normalized.indexOf("```", contentStart);
    if (closeIdx >= 0) {
      const body = normalized.slice(contentStart, closeIdx).trim();
      if (body) {
        segments.push({ kind: "iui", source: body, index: iuiIndex++ });
      }
      let nextCursor = closeIdx + 3;
      if (normalized[nextCursor] === "\n") nextCursor += 1;
      cursor = nextCursor;
      openRe.lastIndex = cursor;
    } else {
      const body = normalized.slice(contentStart).trim();
      if (body) {
        segments.push({ kind: "iui", source: body, index: iuiIndex++ });
      }
      cursor = normalized.length;
      break;
    }
  }

  if (cursor < normalized.length) {
    const rest = normalized.slice(cursor);
    if (rest.trim()) {
      segments.push({ kind: "markdown", text: rest });
    }
  }

  if (iuiIndex === 0 && iuiModeHint && IUI_ROOT_TAG_RE.test(normalized)) {
    return [{ kind: "iui", source: normalized.trim(), index: 0 }];
  }

  return segments.length > 0 ? segments : [{ kind: "markdown", text: normalized }];
}

/**
 * Backward-compatible helper returning the first IUI block source if present.
 */
export function extractIuiSource(rawText: string, iuiModeHint: boolean): ExtractedIui {
  const first = splitMessageSegments(rawText, iuiModeHint).find((seg) => seg.kind === "iui");
  if (first && first.kind === "iui") {
    return { isIui: true, source: first.source };
  }
  return { isIui: false, source: "" };
}

interface MountedRecord {
  mounted: MountedUI;
  hostEl: HTMLElement;
  source: string;
  streaming: boolean;
  scheme: Scheme;
}

const mountedMap = new Map<string, MountedRecord>();

export interface IuiFeedCallbacks {
  onSendFollowup: (text: string) => void;
  onOpenPaper: (paperId: string) => void;
}

function currentScheme(): Scheme {
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
}

function buildReadOnlyTools() {
  return {
    getCurrentPaper: () => {
      const s = getState();
      const p = s.papers.find((item) => item.id === s.readingPaperId);
      if (!p) return null;
      return {
        id: p.id,
        title: p.title,
        title_zh: p.title_zh,
        authors: p.authors,
        venue: p.venue,
        year: p.year,
        doi: p.doi,
        keywords: p.keywords,
        abstract_text: p.abstract_text,
        evidence: p.evidence,
      };
    },
    listContextPapers: () => {
      const s = getState();
      return s.papers.slice(0, 24).map((p) => ({
        id: p.id,
        title: p.title,
        venue: p.venue,
        year: p.year,
        doi: p.doi,
        keywords: p.keywords,
      }));
    },
  };
}

export function unmountAllIuiSurfaces(): void {
  for (const rec of mountedMap.values()) {
    try {
      rec.mounted.unmount();
    } catch {
      // Ignore already unmounted nodes
    }
  }
  mountedMap.clear();
}

export function syncIuiMountsInFeed(
  feed: HTMLElement,
  messages: AgentChatMessage[],
  callbacks: IuiFeedCallbacks,
): void {
  const hosts = feed.querySelectorAll<HTMLElement>(".agent-iui-host[data-iui-key]");
  if (hosts.length === 0) {
    if (mountedMap.size > 0) unmountAllIuiSurfaces();
    return;
  }

  const activeKeys = new Set<string>();
  const scheme = currentScheme();
  const pendingMounts: Array<{
    key: string;
    hostEl: HTMLElement;
    source: string;
    streaming: boolean;
  }> = [];

  hosts.forEach((hostEl) => {
    const key = hostEl.dataset.iuiKey || "";
    const msgIdx = Number(hostEl.dataset.msgIdx || "-1");
    const iuiIdx = Number(hostEl.dataset.iuiIndex || "0");
    const msg = messages[msgIdx];
    if (!key || !msg) return;
    const segs = splitMessageSegments(msg.text, Boolean(msg.iuiMode));
    const matched = segs.find((seg) => seg.kind === "iui" && seg.index === iuiIdx);
    if (!matched || matched.kind !== "iui") return;
    const source = matched.source;
    activeKeys.add(key);

    const existing = mountedMap.get(key);
    if (existing && existing.hostEl === hostEl) {
      if (
        existing.source !== source ||
        existing.streaming !== Boolean(msg.streaming) ||
        existing.scheme !== scheme
      ) {
        existing.source = source;
        existing.streaming = Boolean(msg.streaming);
        existing.scheme = scheme;
        existing.mounted.update({
          source,
          streaming: Boolean(msg.streaming),
          scheme,
        });
      }
      return;
    }

    if (existing) {
      try {
        existing.mounted.unmount();
      } catch {
        // ignore
      }
      mountedMap.delete(key);
    }
    pendingMounts.push({
      key,
      hostEl,
      source,
      streaming: Boolean(msg.streaming),
    });
  });

  // Unmount stale surfaces no longer present in feed
  for (const [k, rec] of mountedMap.entries()) {
    if (!activeKeys.has(k)) {
      try {
        rec.mounted.unmount();
      } catch {
        // ignore
      }
      mountedMap.delete(k);
    }
  }

  if (pendingMounts.length === 0) return;

  void loadIntelligentUiRuntime()
    .then(({ mount }) => {
      for (const item of pendingMounts) {
        if (!item.hostEl.isConnected) continue;
        if (mountedMap.has(item.key)) continue;
        item.hostEl.innerHTML = "";
        const mounted = mount(item.hostEl, {
          source: item.source,
          streaming: item.streaming,
          scheme: currentScheme(),
          tools: buildReadOnlyTools(),
          allowUrl: () => false,
          onAction: (action) => {
            if (action.type === "send" && typeof action.text === "string" && action.text.trim()) {
              callbacks.onSendFollowup(action.text.trim());
              return true;
            }
            if (action.type === "copy" && typeof action.text === "string") {
              void navigator.clipboard
                ?.writeText(action.text)
                .then(() => showToast("已复制交互卡片内容"))
                .catch(() => {});
              return true;
            }
            if (action.type === "open" && typeof action.url === "string") {
              const paperMatch = /^rla:\/\/paper\/([a-zA-Z0-9._-]+)$/.exec(action.url);
              if (paperMatch) {
                callbacks.onOpenPaper(paperMatch[1]);
                return true;
              }
              showToast("安全策略已阻止外部链接跳转");
              return true;
            }
            return undefined;
          },
          onWarning: () => {
            // Keep UI quiet on partial streaming expressions
          },
        });
        mountedMap.set(item.key, {
          mounted,
          hostEl: item.hostEl,
          source: item.source,
          streaming: item.streaming,
          scheme: currentScheme(),
        });
      }
    })
    .catch((err) => {
      for (const item of pendingMounts) {
        if (item.hostEl.isConnected && !mountedMap.has(item.key)) {
          item.hostEl.textContent = `交互界面渲染模块加载失败：${err instanceof Error ? err.message : String(err)}`;
        }
      }
    });
}
