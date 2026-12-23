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
            "当用户希望对比文献参数、探索变量关系、查看图表、筛选指标或使用小工具时，请直接用 ```iui 代码块包裹完整的 IUI 标记输出（或直接输出 IUI 标记）；短问答仍可只用精炼 Markdown。",
            "严禁使用 <script>、<iframe> 或外链图片；不要使用 emoji 当图标；如需引导继续追问或打开某篇文献，可使用 send(\"问题文本\")。",
            "配色会自动继承宿主 RLA 主题变量，不要写死深浅背景色。",
          ].join("\n"),
        });
        return `## 交互界面模式（Open Intelligent UI）\n请将交互界面内容放在 \`\`\`iui ... \`\`\` 代码块中返回；若只是简短文字解释，可直接回复 Markdown。\n\n${base}`;
      })
      .catch((err) => {
        promptPromise = null;
        throw err;
      });
  }
  return promptPromise;
}

const IUI_TAG_HINT_RE =
  /<(?:state|derive|card|row|col|box|grid|stack|spacer|text|divider|Chart|Stat|DataTable|Tabs|TabList|TabPanel|Slider|Button|Switch|Checkbox|Select|Input|Progress|Badge|svg)\b/;

export interface ExtractedIui {
  isIui: boolean;
  source: string;
}

/**
 * Detects explicit ```iui fenced replies (including unclosed streaming fences)
 * or raw IUI markup when `iuiModeHint` is enabled for the turn.
 */
export function extractIuiSource(rawText: string, iuiModeHint: boolean): ExtractedIui {
  const normalized = (rawText ?? "").replace(/\r\n/g, "\n");
  const openFence = /```iui[ \t]*\n/i.exec(normalized);
  if (openFence) {
    const afterOpen = normalized.slice(openFence.index + openFence[0].length);
    const closeIdx = afterOpen.indexOf("```");
    const body = closeIdx >= 0 ? afterOpen.slice(0, closeIdx) : afterOpen;
    return { isIui: true, source: body.trim() };
  }
  if (iuiModeHint && IUI_TAG_HINT_RE.test(normalized)) {
    return { isIui: true, source: normalized.trim() };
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
    const msg = messages[msgIdx];
    if (!key || !msg) return;
    const extracted = extractIuiSource(msg.text, Boolean(msg.iuiMode));
    if (!extracted.isIui) return;
    activeKeys.add(key);

    const existing = mountedMap.get(key);
    if (existing && existing.hostEl === hostEl) {
      if (
        existing.source !== extracted.source ||
        existing.streaming !== Boolean(msg.streaming) ||
        existing.scheme !== scheme
      ) {
        existing.source = extracted.source;
        existing.streaming = Boolean(msg.streaming);
        existing.scheme = scheme;
        existing.mounted.update({
          source: extracted.source,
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
      source: extracted.source,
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
