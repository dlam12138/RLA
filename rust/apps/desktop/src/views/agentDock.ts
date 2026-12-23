import {
  acpAskGrounded,
  acpCancelTurn,
  acpResetSession,
  aiPlanInboxClassification,
  applyProposal,
  askAiGrounded,
  getWorkspaceSnapshot,
  httpAskGrounded,
  parseIpcError,
  planInboxClassification,
  subscribeAcpStream,
  undoOperation,
  type HighlightSide,
  type Paper,
} from "../ipc";
import { enrichPaperMetadataOffline, paperNeedsMetadataExtraction } from "../pdf_metadata";
import { extractPdfFullTextForAi } from "../pdf_viewer";
import { scheduleSaveUiSessionState } from "../state/sessionSync";
import { applyWorkspaceSnapshot, getState, showToast, SVG_CLOSE } from "../state/store";
import { syncMountedAgentLoaders, type AgentLoaderPhase } from "../utils/agentLoader";
import { escapeAttr, escapeHtml } from "../utils/html";
import {
  buildRlaIuiInstructions,
  extractIuiSource,
  syncIuiMountsInFeed,
  unmountAllIuiSurfaces,
} from "../utils/intelligentUi";
import { healStreamingMarkdown, StreamPaceBuffer } from "../utils/streamRenderer";
import {
  alignModelToBucket,
  bindModelAndEffortEvents,
  buildEffortSliderHtml,
  buildModelPickerHtml,
  pushActiveAcpConfigOption,
} from "./agentControls";
import {
  formatPaperShortLabel,
  getActiveAgentBucket,
  getActiveAgentModelId,
  notifyReadingAiToggled,
  openPaperInReader,
  persistPreferencesSafe,
  refreshAgentConfigPopoverUi,
  resolveActivePaperPool,
  updateGlobalBadges,
} from "./navigation";
import { renderFieldStageOnly } from "./studio";

let acpStreamBound = false;
let agentFeedScrollBound = false;
let agentUserScrolledUp = false;
let activeStreamPace: StreamPaceBuffer | null = null;
let activeStreamTurnId: string | null = null;
let elapsedTickTimer: number | null = null;

function stopElapsedTick(): void {
  if (elapsedTickTimer !== null) {
    window.clearInterval(elapsedTickTimer);
    elapsedTickTimer = null;
  }
}

function ensureElapsedTick(): void {
  if (elapsedTickTimer !== null) return;
  elapsedTickTimer = window.setInterval(() => {
    const s = getState();
    const tid = s.acpStreamingTurnId;
    if (!tid) {
      stopElapsedTick();
      return;
    }
    const msg = s.messages.find((m) => m.turnId === tid);
    if (!msg?.startedAtMs) return;
    const secs = Math.max(0, Math.floor((Date.now() - msg.startedAtMs) / 1000));
    msg.elapsedSecs = secs;
    const el = document.querySelector<HTMLElement>(`[data-streaming-turn="${tid}"] .agent-elapsed`);
    if (el) el.textContent = `${secs}s`;
  }, 1000);
}

function updateJumpLatestBtn(): void {
  const btn = document.getElementById("agent-jump-latest");
  const feed = document.getElementById("agent-feed");
  if (!btn || !feed) return;
  btn.hidden = !agentUserScrolledUp || feed.scrollHeight <= feed.clientHeight + 24;
}

function maybeStickFeedToBottom(feed: HTMLElement, force = false): void {
  if (force || !agentUserScrolledUp) {
    feed.scrollTop = feed.scrollHeight;
    agentUserScrolledUp = false;
  }
  updateJumpLatestBtn();
}

function resolveTurnLoaderPhase(m: {
  streaming?: boolean;
  cancelled?: boolean;
  loaderPhase?: AgentLoaderPhase;
  proposal?: unknown;
  statusText?: string;
}): AgentLoaderPhase {
  if (m.loaderPhase) return m.loaderPhase;
  if (m.cancelled) return "error";
  if (m.proposal && !m.streaming) return "waiting";
  if (m.streaming) {
    if (m.statusText?.includes("工具")) return "working";
    return "thinking";
  }
  return "done";
}

function ensureStreamPace(turnId: string): StreamPaceBuffer {
  if (activeStreamPace && activeStreamTurnId === turnId) return activeStreamPace;
  activeStreamPace?.stop();
  activeStreamTurnId = turnId;
  activeStreamPace = new StreamPaceBuffer((displayed, fullyDrained) => {
    const feed = document.getElementById("agent-feed");
    const bodyEl = feed?.querySelector<HTMLElement>(
      `[data-streaming-turn="${turnId}"] .agent-md-body`,
    );
    if (bodyEl) {
      const msg = getState().messages.find((m) => m.turnId === turnId);
      const iuiCheck = extractIuiSource(displayed, Boolean(msg?.iuiMode));
      if (iuiCheck.isIui) {
        if (msg) msg.iuiMode = true;
        let host = bodyEl.querySelector<HTMLElement>(".agent-iui-host");
        if (!host) {
          bodyEl.innerHTML = `<div class="agent-iui-host" data-iui-key="${escapeAttr(turnId)}" data-msg-idx="${getState().messages.findIndex((m) => m.turnId === turnId)}"></div>`;
          host = bodyEl.querySelector<HTMLElement>(".agent-iui-host");
        }
        if (host && feed) {
          syncIuiMountsInFeed(feed, getState().messages, {
            onSendFollowup: (text) => {
              void submitAgentPrompt(text);
            },
            onOpenPaper: (paperId) => {
              openPaperInReader(paperId);
            },
          });
        }
      } else {
        const rendered = fullyDrained ? displayed : healStreamingMarkdown(displayed);
        bodyEl.innerHTML = rendered
          ? renderSafeAgentMarkdown(rendered)
          : '<span style="color:var(--ink-faint);">正在等待 Agent 输出…</span>';
      }
      bodyEl.setAttribute("aria-busy", fullyDrained ? "false" : "true");
      if (feed) maybeStickFeedToBottom(feed);
    }
  });
  return activeStreamPace;
}

export function syncAgentStreamingControls(): void {
  const s = getState();
  const isStreaming = Boolean(s.acpStreamingTurnId);
  const sendBtn = document.getElementById("agent-send-btn") as HTMLButtonElement | null;
  const stopBtn = document.getElementById("agent-stop-btn") as HTMLButtonElement | null;
  const statusEl = document.getElementById("agent-sheet-status");
  if (sendBtn) {
    sendBtn.disabled = isStreaming;
    sendBtn.textContent = isStreaming ? "生成中…" : "发送";
  }
  if (stopBtn) {
    stopBtn.style.display = isStreaming ? "" : "none";
  }
  if (statusEl) {
    const activeMsg = s.acpStreamingTurnId
      ? s.messages.find((m) => m.turnId === s.acpStreamingTurnId)
      : undefined;
    if (isStreaming) {
      statusEl.textContent = activeMsg?.statusText || "ACP 正在流式生成…";
    } else if (s.preferences.agent_config.mode === "acp" && s.acpSessionStatus?.active) {
      const name = s.acpSessionStatus.agent_name || "ACP Agent";
      statusEl.textContent = `RLA 助手 · ${name} · 常驻会话 · ${s.acpSessionStatus.turn_count} 轮`;
    } else {
      statusEl.textContent = "RLA 助手";
    }
  }
}

export function syncAgentLayout(): void {
  const s = getState();
  const sideDocked =
    (s.view === "reading" && s.readingAiOpen) ||
    (s.view === "studio" && s.agentLayoutMode === "side" && s.agentExpanded);
  document.body.classList.toggle("agent-side-docked", sideDocked);
  document.body.classList.toggle("reading-ai-open", s.view === "reading" && s.readingAiOpen);
  const iuiToggle = document.getElementById("dock-iui-toggle");
  if (iuiToggle) {
    const iuiOn = Boolean(s.preferences.agent_config.intelligent_ui_enabled);
    iuiToggle.classList.toggle("toggled", iuiOn);
    iuiToggle.setAttribute("aria-pressed", String(iuiOn));
  }
  if (sideDocked) {
    document.body.classList.add("agent-dock-open", "agent-chat-open");
    document.getElementById("agent-sheet")?.classList.add("open");
    s.agentExpanded = true;
    s.agentChatOpen = true;
  }
  const modeBtn = document.getElementById("agent-dock-mode-btn");
  if (modeBtn) {
    if (s.view === "reading") {
      modeBtn.style.display = "none";
    } else {
      modeBtn.style.display = "";
      modeBtn.textContent = s.agentLayoutMode === "side" ? "底部浮动" : "停靠右侧";
    }
  }
  const closeBtn = document.getElementById("agent-close-chat-btn");
  if (closeBtn) {
    closeBtn.textContent =
      s.view === "reading"
        ? s.readMode === "notes"
          ? "切回笔记"
          : "收起伴读"
        : "仅收起对话";
  }
}

export function setReadingAiOpen(open: boolean): void {
  const s = getState();
  s.readingAiOpen = open;
  if (open) {
    s.agentExpanded = true;
    s.agentChatOpen = true;
  } else {
    s.agentExpanded = false;
    s.agentChatOpen = false;
    s.agentConfigOpen = false;
    document.body.classList.remove("agent-dock-open", "agent-chat-open");
    document.getElementById("agent-sheet")?.classList.remove("open");
    document.getElementById("agent-config-popover")?.classList.remove("open");
  }
  if (s.view === "reading") {
    document.body.classList.toggle("agent-hidden", !open);
  }
  syncAgentLayout();
  updateGlobalBadges();
  notifyReadingAiToggled();
  if (open) {
    window.setTimeout(() => {
      (document.getElementById("agent-input") as HTMLInputElement | null)?.focus({ preventScroll: true });
    }, 140);
  }
}

export function expandAgentDock(): void {
  const s = getState();
  if (s.view === "reading") {
    setReadingAiOpen(true);
    return;
  }
  if (document.body.classList.contains("agent-hidden")) return;
  s.agentExpanded = true;
  document.body.classList.add("agent-dock-open");
  syncAgentLayout();
  window.setTimeout(() => {
    (document.getElementById("agent-input") as HTMLInputElement | null)?.focus();
  }, 140);
}

export function collapseAgentDock(): void {
  const s = getState();
  if (s.view === "reading" && s.readingAiOpen) {
    setReadingAiOpen(false);
    return;
  }
  s.agentExpanded = false;
  s.agentChatOpen = false;
  s.agentConfigOpen = false;
  document.body.classList.remove("agent-dock-open", "agent-chat-open");
  document.getElementById("agent-sheet")?.classList.remove("open");
  document.getElementById("agent-config-popover")?.classList.remove("open");
  syncAgentLayout();
}

export function closeAgentChatOnly(): void {
  const s = getState();
  if (s.view === "reading") {
    setReadingAiOpen(false);
    return;
  }
  if (s.view === "studio" && s.agentLayoutMode === "side") {
    s.agentLayoutMode = "bottom";
  }
  s.agentChatOpen = false;
  document.body.classList.remove("agent-chat-open");
  document.getElementById("agent-sheet")?.classList.remove("open");
  syncAgentLayout();
}

export function closeAgentConfigPopover(): void {
  const s = getState();
  if (!s.agentConfigOpen) return;
  s.agentConfigOpen = false;
  document.getElementById("agent-config-popover")?.classList.remove("open");
}

function openAgentChat(): void {
  expandAgentDock();
  getState().agentChatOpen = true;
  document.body.classList.add("agent-chat-open");
  document.getElementById("agent-sheet")?.classList.add("open");
}

export function renderAgentConfigPopover(): void {
  const pop = document.getElementById("agent-config-popover");
  if (!pop) return;
  const s = getState();
  pop.classList.toggle("open", s.agentConfigOpen);
  if (!s.agentConfigOpen) return;

  const ag = s.preferences.agent_config;
  const activeBucket = getActiveAgentBucket();
  const activeModel = getActiveAgentModelId();

  pop.innerHTML = `
    <div style="display:flex; align-items:center; justify-content:space-between;">
      <span style="font-size:calc(13px * var(--ui-scale, 1)); font-weight:600;">Agent 运行配置</span>
      <button type="button" class="icon-btn" style="width:24px;height:24px;" data-pop-action="close">${SVG_CLOSE}</button>
    </div>
    <div>
      <div class="popover-sec-label">接入端</div>
      <div class="chip-row">
        <button type="button" class="chip ${ag.mode === "acp" && ag.acp_agent === "dsh" ? "active" : ""}" data-pop-action="acp" data-agent="dsh" data-cmd="dsh --profile acp">ACP · DSH</button>
        <button type="button" class="chip ${ag.mode === "acp" && ag.acp_agent === "claude" ? "active" : ""}" data-pop-action="acp" data-agent="claude" data-cmd="npx -y @agentclientprotocol/claude-agent-acp">ACP · Claude</button>
        <button type="button" class="chip ${ag.mode === "acp" && ag.acp_agent === "codex" ? "active" : ""}" data-pop-action="acp" data-agent="codex" data-cmd="npx -y @agentclientprotocol/codex-acp">ACP · Codex</button>
        <button type="button" class="chip ${ag.mode === "acp" && ag.acp_agent === "gemini" ? "active" : ""}" data-pop-action="acp" data-agent="gemini" data-cmd="gemini --experimental-acp">ACP · Gemini</button>
        <button type="button" class="chip ${ag.mode === "local" ? "active" : ""}" data-pop-action="local">本地模型</button>
        <button type="button" class="chip ${ag.mode === "custom" ? "active" : ""}" data-pop-action="custom">自定义端点</button>
      </div>
    </div>
    <div>
      <div class="popover-sec-label">${activeBucket.startsWith("acp:") ? "Agent 提供模型（ACP 会话能力）" : "模型选择（官方 / 端点列表）"}</div>
      ${buildModelPickerHtml({
        bucket: activeBucket,
        selectedId: activeModel,
        targetField: "agent",
      })}
    </div>
    <div>
      ${buildEffortSliderHtml("popover")}
    </div>
    <div>
      <div class="popover-sec-label">操作权限（手写笔记始终锁定禁止外发）</div>
      <div class="chip-row">
        ${(
          [
            ["readonly", "只读问答"],
            ["propose", "提议修改（需快照确认）"],
            ["propose_mcp", "提议 + 本地 MCP 检索"],
          ] as const
        )
          .map(
            ([k, l]) =>
              `<button type="button" class="chip ${ag.approval_mode === k ? "active" : ""}" data-pop-action="perm" data-perm="${k}">${l}</button>`,
          )
          .join("")}
      </div>
    </div>
    <div>
      <div class="popover-sec-label">伴读上下文与界面（手写笔记始终锁定）</div>
      <div class="chip-row">
        <button type="button" class="chip ${ag.share_pdf_text_in_reading_ai !== false ? "active" : ""}" data-pop-action="toggle-share-pdf-text">单篇伴读附带 PDF 正文</button>
        <button type="button" class="chip ${ag.intelligent_ui_enabled ? "active" : ""}" data-pop-action="toggle-iui">交互界面（按需懒加载）</button>
      </div>
    </div>
    ${
      ag.mode === "acp"
        ? `<div style="display:flex; align-items:center; justify-content:space-between; gap:8px; padding-top:4px; border-top:1px solid var(--border); flex-wrap:wrap;">
            <span class="pill ${s.acpSessionStatus?.active ? "sage" : ""}">
              ${
                s.acpSessionStatus?.active
                  ? `常驻会话 · ${escapeHtml(s.acpSessionStatus.agent_name || "ACP")} · ${s.acpSessionStatus.turn_count} 轮`
                  : "下次发送将自动建立常驻会话"
              }
            </span>
            <button type="button" class="btn sm" data-pop-action="reset-acp-session" ${s.acpSessionStatus?.active ? "" : 'disabled style="opacity:0.45;"'}>重置会话</button>
          </div>`
        : ""
    }
  `;
}

function formatInlineAgentMd(escaped: string): string {
  return escaped
    .replace(/`([^`\n]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
}

function renderMarkdownLinesSegment(rawSeg: string): string {
  const lines = rawSeg.replace(/\r\n/g, "\n").split("\n");
  const html: string[] = [];
  let listType: "ul" | "ol" | null = null;
  let paraLines: string[] = [];

  const flushPara = () => {
    if (!paraLines.length) return;
    html.push(`<p>${paraLines.map((l) => formatInlineAgentMd(escapeHtml(l))).join("<br />")}</p>`);
    paraLines = [];
  };
  const flushList = () => {
    if (!listType) return;
    html.push(`</${listType}>`);
    listType = null;
  };

  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) {
      flushPara();
      flushList();
      continue;
    }
    const hMatch = /^(#{1,4})\s+(.+)$/.exec(trimmed);
    if (hMatch) {
      flushPara();
      flushList();
      const tag = hMatch[1].length <= 2 ? "h3" : "h4";
      html.push(`<${tag}>${formatInlineAgentMd(escapeHtml(hMatch[2]))}</${tag}>`);
      continue;
    }
    const ulMatch = /^[-*•]\s+(.+)$/.exec(trimmed);
    if (ulMatch) {
      flushPara();
      if (listType !== "ul") {
        flushList();
        listType = "ul";
        html.push("<ul>");
      }
      html.push(`<li>${formatInlineAgentMd(escapeHtml(ulMatch[1]))}</li>`);
      continue;
    }
    const olMatch = /^\d+\.\s+(.+)$/.exec(trimmed);
    if (olMatch) {
      flushPara();
      if (listType !== "ol") {
        flushList();
        listType = "ol";
        html.push("<ol>");
      }
      html.push(`<li>${formatInlineAgentMd(escapeHtml(olMatch[1]))}</li>`);
      continue;
    }
    flushList();
    paraLines.push(line);
  }
  flushPara();
  flushList();
  return html.join("");
}

function renderSafeAgentMarkdown(raw: string): string {
  const normalized = raw.replace(/\r\n/g, "\n");
  const fenceRe = /```[a-zA-Z0-9_-]*\n([\s\S]*?)```/g;
  const parts: string[] = [];
  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = fenceRe.exec(normalized)) !== null) {
    if (match.index > cursor) {
      parts.push(renderMarkdownLinesSegment(normalized.slice(cursor, match.index)));
    }
    parts.push(`<pre><code>${escapeHtml(match[1])}</code></pre>`);
    cursor = match.index + match[0].length;
  }
  if (cursor < normalized.length) {
    parts.push(renderMarkdownLinesSegment(normalized.slice(cursor)));
  }
  return parts.join("");
}

export function renderChat(): void {
  const feed = document.getElementById("agent-feed");
  if (!feed) return;
  const s = getState();
  scheduleSaveUiSessionState();
  feed.innerHTML = s.messages
    .map((m, idx) => {
      if (m.role === "user") {
        return `<div class="msg-user">${escapeHtml(m.text)}</div>`;
      }
      let extra = "";
      if (m.proposal) {
        const applied = Boolean(m.appliedOpId);
        extra += `
          <div class="proposal-box">
            <div style="font-size:calc(12.5px * var(--ui-scale, 1)); font-weight:600;">${escapeHtml(m.proposal.title)}</div>
            <div style="font-size:calc(12px * var(--ui-scale, 1)); color:var(--ink-muted);">${escapeHtml(m.proposal.summary)}</div>
            <pre style="margin:6px 0 0; font-size:calc(11px * var(--ui-scale, 1)); color:var(--ink-muted); font-family:var(--font-mono); white-space:pre-wrap;">${escapeHtml(m.proposal.diff_preview)}</pre>
            <div style="display:flex; justify-content:flex-end; margin-top:8px;">
              <button type="button" class="btn sm primary" ${applied ? 'disabled style="opacity:0.5"' : ""} data-chat-action="apply-proposal" data-msg-idx="${idx}">${applied ? "已应用" : "批准并应用"}</button>
            </div>
          </div>`;
      }
      if (m.fallbackQuestion) {
        extra += `<div style="margin-top:8px;"><button type="button" class="btn sm" data-chat-action="fallback-local-qa" data-msg-idx="${idx}">改用离线本地检索回答</button></div>`;
      }
      if (m.fallbackInboxPlan) {
        extra += `<div style="margin-top:8px;"><button type="button" class="btn sm" data-chat-action="fallback-local-inbox-plan" data-msg-idx="${idx}">改用离线本地规则生成提议</button></div>`;
      }
      if (m.citedPapers && m.citedPapers.length > 0) {
        extra += `<div style="margin-top:8px;display:flex;gap:6px;flex-wrap:wrap;">${m.citedPapers
          .map((cid) => {
            const cp = s.papers.find((p) => p.id === cid);
            if (!cp) return "";
            const venue = cp.venue?.trim();
            const venueSuffix =
              venue && venue !== "本地导入" && venue !== "未知期刊" ? ` · ${venue}` : "";
            return `<button type="button" class="btn sm" title="${escapeAttr(cp.title || cp.id)}" data-chat-action="open-cited" data-paper-id="${escapeAttr(cp.id)}">${escapeHtml(formatPaperShortLabel(cp, 26))}${escapeHtml(venueSuffix)}</button>`;
          })
          .join("")}</div>`;
      }
      const phase = resolveTurnLoaderPhase(m);
      const isLive = Boolean(m.streaming);
      const isError = phase === "error";
      const elapsedVal =
        m.elapsedSecs ?? (m.startedAtMs ? Math.max(0, Math.floor((Date.now() - m.startedAtMs) / 1000)) : 0);
      const liveStatusLabel =
        m.statusText ||
        (m.cancelled ? "已手动停止" : isLive ? "正在流式生成…" : isError ? "执行未完成" : "");
      const statusHtml =
        isLive || m.cancelled || (isError && m.statusText)
          ? `<div class="agent-live-status${isError ? " is-error" : ""}">
               <canvas class="agent-loader-canvas" data-loader-phase="${phase}" data-loader-size="18" aria-hidden="true"></canvas>
               <span class="${isLive ? "loader-shimmer" : ""}">${escapeHtml(liveStatusLabel)}</span>
               ${isLive || elapsedVal > 0 ? `<span class="agent-elapsed">${elapsedVal}s</span>` : ""}
             </div>`
          : "";
      const toolStepsHtml =
        m.toolSteps && m.toolSteps.length > 0
          ? `<div class="agent-tool-steps">${m.toolSteps
              .map(
                (st) =>
                  `<div class="agent-tool-step-row"><span>${escapeHtml(st.label)}</span><span class="agent-elapsed">${st.elapsedSecs}s</span></div>`,
              )
              .join("")}</div>`
          : "";
      const thoughtHtml = m.thoughtSummary
        ? `<details style="margin-bottom:6px; font-size:calc(11.5px * var(--ui-scale, 1)); color:var(--ink-muted);" ${m.streaming ? "open" : ""}><summary style="cursor:pointer;">思考过程摘要</summary><div style="margin-top:4px; white-space:pre-wrap;">${escapeHtml(m.thoughtSummary)}</div></details>`
        : "";
      const iuiCheck = extractIuiSource(m.text, Boolean(m.iuiMode));
      const iuiKey = m.turnId || `msg-${idx}`;
      const displayMd = m.streaming ? healStreamingMarkdown(m.text) : m.text;
      const bodyHtml = iuiCheck.isIui
        ? `<div class="agent-iui-host" data-iui-key="${escapeAttr(iuiKey)}" data-msg-idx="${idx}"></div>`
        : displayMd
          ? renderSafeAgentMarkdown(displayMd)
          : m.streaming
            ? '<span style="color:var(--ink-faint);">正在等待 Agent 输出…</span>'
            : "";
      const turnMetaHtml =
        !isLive && m.text
          ? `<div class="agent-turn-meta">
               <span>${elapsedVal > 0 ? `耗时 ${elapsedVal}s` : m.cancelled ? "已手动停止" : "已完成"}</span>
               <button type="button" class="btn sm ghost" data-chat-action="copy-msg" data-msg-idx="${idx}">复制</button>
             </div>`
          : "";
      const turnAttr = m.turnId ? ` data-streaming-turn="${escapeAttr(m.turnId)}"` : "";
      return `<div class="msg-agent"${turnAttr}>${statusHtml}${toolStepsHtml}${thoughtHtml}<div class="agent-md-body" aria-busy="${isLive ? "true" : "false"}">${bodyHtml}</div>${extra}${turnMetaHtml}</div>`;
    })
    .join("");
  syncMountedAgentLoaders(feed);
  syncIuiMountsInFeed(feed, s.messages, {
    onSendFollowup: (text) => {
      void submitAgentPrompt(text);
    },
    onOpenPaper: (paperId) => {
      openPaperInReader(paperId);
    },
  });
  maybeStickFeedToBottom(feed);
}

function pickSinglePaperPdfSideForAi(paper: Paper): HighlightSide | null {
  const s = getState();
  if (s.readMode !== "bilingual" && s.primaryPdfSide === "Translated" && paper.translated_pdf_path) {
    return "Translated";
  }
  if (paper.pdf_path) return "Original";
  if (paper.translated_pdf_path) return "Translated";
  return null;
}

async function resolveSinglePaperPdfTextForAi(pool: Paper[]): Promise<string | null> {
  const s = getState();
  if (
    s.view !== "reading" ||
    s.readingAgentScope !== "current" ||
    pool.length !== 1 ||
    s.preferences.agent_config.share_pdf_text_in_reading_ai === false
  ) {
    return null;
  }
  const preferredSide = pickSinglePaperPdfSideForAi(pool[0]);
  if (!preferredSide) return null;
  try {
    return await extractPdfFullTextForAi(pool[0].id, preferredSide);
  } catch {
    return null;
  }
}

export async function submitAgentPrompt(explicitQuery?: string): Promise<void> {
  const s = getState();
  if (s.acpStreamingTurnId) {
    showToast("当前对话仍在生成中，请先点击停止或等待完成");
    return;
  }
  const input = document.getElementById("agent-input") as HTMLInputElement | null;
  const query = (explicitQuery ?? input?.value ?? "").trim();
  if (!query) return;
  if (!explicitQuery && input) input.value = "";

  openAgentChat();
  agentUserScrolledUp = false;
  s.messages.push({ role: "user", text: query });
  renderChat();

  const lower = query.toLowerCase();
  const isSingleReading = s.view === "reading" && s.readingAgentScope === "current";
  const isExplicitInboxTriage =
    !isSingleReading &&
    (lower.includes("待整理") ||
      lower.includes("收件箱") ||
      lower.includes("归类") ||
      lower.includes("整理文献"));
  try {
    if (isExplicitInboxTriage) {
      const inboxList = s.papers.filter((p) => p.categories.includes("inbox"));
      if (inboxList.length === 0) {
        s.messages.push({
          role: "assistant",
          text: "待整理区当前没有需要归类的文献，保持现有专题树结构。",
        });
      } else {
        const turnId = `triage-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
        s.acpStreamingTurnId = turnId;
        const placeholderIdx = s.messages.length;
        const startedAtMs = Date.now();
        s.messages.push({
          role: "assistant",
          text: "",
          thoughtSummary: "",
          statusText: "正在检查待整理文献题录…",
          turnId,
          streaming: true,
          startedAtMs,
          elapsedSecs: 0,
          loaderPhase: "thinking",
          toolSteps: [],
        });
        ensureStreamPace(turnId).reset("");
        ensureElapsedTick();
        renderChat();
        syncAgentStreamingControls();

        try {
          // Enrich placeholder local PDFs offline before asking AI to classify them
          const pendingMeta = inboxList.filter(paperNeedsMetadataExtraction);
          if (pendingMeta.length > 0) {
            const targetMsg = s.messages[placeholderIdx];
            if (targetMsg) {
              targetMsg.statusText = `正在离线提取 ${pendingMeta.length} 篇待整理 PDF 题录与摘要…`;
              renderChat();
            }
            let enrichedCount = 0;
            for (const p of pendingMeta) {
              try {
                const updated = await enrichPaperMetadataOffline(p);
                if (updated) {
                  const idx = s.papers.findIndex((item) => item.id === updated.id);
                  if (idx >= 0) s.papers[idx] = updated;
                  enrichedCount += 1;
                }
              } catch {
                // Keep existing metadata when PDF has no readable text layer
              }
            }
            if (enrichedCount > 0 && s.view === "studio") {
              renderFieldStageOnly();
            }
          }

          const targetBeforeAi = s.messages[placeholderIdx];
          if (targetBeforeAi) {
            targetBeforeAi.statusText =
              s.preferences.agent_config.mode === "acp"
                ? "正在调用常驻 ACP Agent 分析待整理文献…"
                : "正在调用真实 AI 模型分析待整理文献…";
            renderChat();
          }

          const planRes = await aiPlanInboxClassification(
            query,
            turnId,
            s.sessionCustomApiKey || null,
          );
          activeStreamPace?.flushNow();
          stopElapsedTick();

          if (planRes.acp_status) {
            s.acpSessionStatus = planRes.acp_status;
            if (s.acpLiveProbe && planRes.acp_status.active) {
              s.acpLiveProbe.config_options = planRes.acp_status.config_options;
              s.acpLiveProbe.turn_count = planRes.acp_status.turn_count;
              s.acpLiveProbe.session_id = planRes.acp_status.session_id;
            }
          }

          const targetMsg = s.messages[placeholderIdx];
          const headerTag = `已由 **${planRes.engine}**（\`${planRes.model_id}\`）生成归类方案：`;
          const explanationText = planRes.explanation?.trim()
            ? `${headerTag}\n\n${planRes.explanation.trim()}`
            : headerTag;
          if (targetMsg && targetMsg.turnId === turnId) {
            targetMsg.text = planRes.cancelled
              ? "已手动停止本次 AI 整理请求。"
              : explanationText;
            targetMsg.thoughtSummary =
              planRes.thought_summary || targetMsg.thoughtSummary || undefined;
            targetMsg.streaming = false;
            targetMsg.cancelled = planRes.cancelled;
            targetMsg.elapsedSecs = Math.max(0, Math.floor((Date.now() - startedAtMs) / 1000));
            targetMsg.loaderPhase = planRes.cancelled ? "error" : "waiting";
            targetMsg.statusText = planRes.cancelled ? "已手动停止（常驻会话保留）" : undefined;
            targetMsg.proposal = planRes.proposals[0];
          }
          for (const extraProp of planRes.proposals.slice(1)) {
            s.messages.push({
              role: "assistant",
              text: "配套可执行提议（按顺序批准并应用，均自动留存写前快照）：",
              proposal: extraProp,
            });
          }
        } catch (aiErr) {
          activeStreamPace?.stop();
          stopElapsedTick();
          const targetMsg = s.messages[placeholderIdx];
          if (targetMsg && targetMsg.turnId === turnId) {
            targetMsg.text = `真实 AI 整理失败：${parseIpcError(aiErr).message}\n\n为避免误导，未自动切换为本地规则。可检查 Agent 连接后重试，或点击下方按钮显式改用离线本地规则。`;
            targetMsg.streaming = false;
            targetMsg.elapsedSecs = Math.max(0, Math.floor((Date.now() - startedAtMs) / 1000));
            targetMsg.loaderPhase = "error";
            targetMsg.statusText = "AI 整理失败";
            targetMsg.fallbackInboxPlan = true;
          }
        } finally {
          activeStreamPace?.stop();
          stopElapsedTick();
          if (s.acpStreamingTurnId === turnId) {
            s.acpStreamingTurnId = null;
          }
          syncAgentStreamingControls();
          refreshAgentConfigPopoverUi();
        }
      }
    } else {
      const pool = resolveActivePaperPool();
      const poolIds = pool.map((p) => p.id);
      const useIui = Boolean(s.preferences.agent_config.intelligent_ui_enabled);
      let extraInstructions: string | null = null;
      if (useIui) {
        try {
          extraInstructions = await buildRlaIuiInstructions();
        } catch {
          extraInstructions = null;
        }
      }
      const shouldExtractPdfText =
        s.view === "reading" &&
        s.readingAgentScope === "current" &&
        pool.length === 1 &&
        s.preferences.agent_config.share_pdf_text_in_reading_ai !== false &&
        pickSinglePaperPdfSideForAi(pool[0]) !== null;
      if (s.preferences.agent_config.mode === "acp") {
        const turnId = `turn-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
        s.acpStreamingTurnId = turnId;
        const placeholderIdx = s.messages.length;
        const startedAtMs = Date.now();
        const connectStatus = useIui
          ? "正在连接常驻 ACP 会话（交互界面模式）…"
          : "正在连接常驻 ACP 会话…";
        s.messages.push({
          role: "assistant",
          text: "",
          thoughtSummary: "",
          statusText: shouldExtractPdfText ? "正在提取当前 PDF 正文供伴读…" : connectStatus,
          turnId,
          streaming: true,
          startedAtMs,
          elapsedSecs: 0,
          loaderPhase: "thinking",
          toolSteps: [],
          iuiMode: useIui,
        });
        ensureStreamPace(turnId).reset("");
        ensureElapsedTick();
        renderChat();
        syncAgentStreamingControls();
        try {
          const paperFullText = shouldExtractPdfText
            ? await resolveSinglePaperPdfTextForAi(pool)
            : null;
          const prepMsg = s.messages[placeholderIdx];
          if (prepMsg && prepMsg.turnId === turnId && prepMsg.streaming) {
            prepMsg.statusText = connectStatus;
            syncAgentStreamingControls();
          }
          const res = await acpAskGrounded(
            query,
            poolIds,
            turnId,
            extraInstructions,
            paperFullText,
          );
          activeStreamPace?.flushNow();
          stopElapsedTick();
          const targetMsg = s.messages[placeholderIdx];
          if (targetMsg && targetMsg.turnId === turnId) {
            targetMsg.text = res.answer;
            targetMsg.thoughtSummary = res.thought_summary || targetMsg.thoughtSummary || undefined;
            targetMsg.citedPapers = res.cited_papers;
            targetMsg.streaming = false;
            targetMsg.cancelled = res.cancelled;
            targetMsg.elapsedSecs = Math.max(0, Math.floor((Date.now() - startedAtMs) / 1000));
            targetMsg.loaderPhase = res.cancelled ? "error" : "done";
            targetMsg.statusText = res.cancelled ? "已手动停止（常驻会话保留）" : undefined;
          }
          s.acpSessionStatus = {
            active: true,
            command: s.preferences.agent_config.acp_command,
            resolved_path: s.acpSessionStatus?.resolved_path ?? null,
            workspace_dir: s.workspaceDir,
            session_id: res.session_id,
            agent_name: res.agent_name,
            agent_version: s.acpSessionStatus?.agent_version ?? "",
            protocol_version: s.acpSessionStatus?.protocol_version ?? 1,
            turn_count: res.turn_count,
            supports_close: s.acpSessionStatus?.supports_close ?? false,
            models: s.acpSessionStatus?.models ?? [],
            current_model_id: res.model_id,
            config_options: res.config_options,
          };
          if (s.acpLiveProbe) {
            s.acpLiveProbe.config_options = res.config_options;
            s.acpLiveProbe.turn_count = res.turn_count;
            s.acpLiveProbe.session_id = res.session_id;
          }
        } catch (acpErr) {
          activeStreamPace?.stop();
          stopElapsedTick();
          const targetMsg = s.messages[placeholderIdx];
          if (targetMsg && targetMsg.turnId === turnId) {
            targetMsg.text = `ACP Agent 调用失败：${parseIpcError(acpErr).message}`;
            targetMsg.streaming = false;
            targetMsg.elapsedSecs = Math.max(0, Math.floor((Date.now() - startedAtMs) / 1000));
            targetMsg.loaderPhase = "error";
            targetMsg.statusText = "ACP 调用失败";
            targetMsg.fallbackQuestion = query;
          }
        } finally {
          activeStreamPace?.stop();
          stopElapsedTick();
          if (s.acpStreamingTurnId === turnId) {
            s.acpStreamingTurnId = null;
          }
          syncAgentStreamingControls();
          refreshAgentConfigPopoverUi();
        }
      } else if (
        s.preferences.agent_config.mode === "custom" ||
        s.preferences.agent_config.mode === "local"
      ) {
        try {
          const paperFullText = shouldExtractPdfText
            ? await resolveSinglePaperPdfTextForAi(pool)
            : null;
          const res = await httpAskGrounded(
            query,
            poolIds,
            extraInstructions,
            s.sessionCustomApiKey || null,
            paperFullText,
          );
          s.messages.push({
            role: "assistant",
            text: res.answer,
            citedPapers: res.cited_papers,
            iuiMode: useIui,
          });
        } catch (httpErr) {
          s.messages.push({
            role: "assistant",
            text: `模型接口调用失败：${parseIpcError(httpErr).message}\n\n可检查 Agent 配置后重试，或点击下方按钮改用离线本地检索回答。`,
            fallbackQuestion: query,
            loaderPhase: "error",
            statusText: "调用失败",
          });
        }
      } else {
        const res = await askAiGrounded(query, poolIds);
        s.messages.push({
          role: "assistant",
          text: res.answer,
          citedPapers: res.cited_papers,
        });
      }
    }
  } catch (err) {
    s.messages.push({
      role: "assistant",
      text: `执行出错：${parseIpcError(err).message}`,
    });
  }
  renderChat();
  syncAgentStreamingControls();
}

export function triggerPrompt(text: string): void {
  expandAgentDock();
  void submitAgentPrompt(text);
}

export function bindAgentDockEvents(): void {
  if (!acpStreamBound) {
    acpStreamBound = true;
    void subscribeAcpStream((ev) => {
      const s = getState();
      if (!s.acpStreamingTurnId || ev.turn_id !== s.acpStreamingTurnId) return;
      const msg = s.messages.find((m) => m.turnId === ev.turn_id);
      if (!msg) return;
      if (ev.kind === "status") {
        msg.statusText = ev.text;
        msg.loaderPhase = "thinking";
        const statusSpan = document.querySelector<HTMLElement>(
          `[data-streaming-turn="${ev.turn_id}"] .agent-live-status span`,
        );
        if (statusSpan) statusSpan.textContent = ev.text;
      } else if (ev.kind === "thought_delta") {
        msg.thoughtSummary = `${msg.thoughtSummary ?? ""}${ev.text}`;
        msg.loaderPhase = "thinking";
        renderChat();
      } else if (ev.kind === "text_delta") {
        msg.text += ev.text;
        msg.statusText = "正在流式回复…";
        msg.loaderPhase = "working";
        const pace = ensureStreamPace(ev.turn_id);
        pace.pushFullText(msg.text);
        const turnCard = document.querySelector<HTMLElement>(
          `[data-streaming-turn="${ev.turn_id}"]`,
        );
        if (turnCard) {
          const canvas = turnCard.querySelector<HTMLCanvasElement>(".agent-loader-canvas");
          if (canvas) {
            canvas.dataset.loaderPhase = "working";
            syncMountedAgentLoaders(turnCard);
          }
          const lbl = turnCard.querySelector<HTMLElement>(".agent-live-status span");
          if (lbl) lbl.textContent = "正在流式回复…";
        } else {
          renderChat();
        }
      } else if (ev.kind === "tool_call") {
        const elapsed = msg.startedAtMs
          ? Math.max(0, Math.floor((Date.now() - msg.startedAtMs) / 1000))
          : 0;
        msg.statusText = `工具调用：${ev.text}`;
        msg.loaderPhase = "working";
        msg.toolSteps = [...(msg.toolSteps ?? []), { label: ev.text, elapsedSecs: elapsed, status: "done" }];
        renderChat();
      } else if (ev.kind === "cancelled") {
        activeStreamPace?.markFinished();
        stopElapsedTick();
        msg.cancelled = true;
        msg.streaming = false;
        msg.loaderPhase = "error";
        msg.statusText = "已停止生成";
        renderChat();
      } else if (ev.kind === "done") {
        activeStreamPace?.markFinished();
        stopElapsedTick();
        msg.streaming = false;
        msg.loaderPhase = "done";
        renderChat();
      } else if (ev.kind === "error") {
        activeStreamPace?.stop();
        stopElapsedTick();
        msg.streaming = false;
        msg.loaderPhase = "error";
        msg.statusText = ev.text;
        renderChat();
      }
      syncAgentStreamingControls();
    });
  }

  if (!agentFeedScrollBound) {
    agentFeedScrollBound = true;
    const feedEl = document.getElementById("agent-feed");
    feedEl?.addEventListener("scroll", () => {
      const dist = feedEl.scrollHeight - feedEl.scrollTop - feedEl.clientHeight;
      agentUserScrolledUp = dist > 60;
      updateJumpLatestBtn();
    });
    document.getElementById("agent-jump-latest")?.addEventListener("click", () => {
      const feed = document.getElementById("agent-feed");
      if (feed) maybeStickFeedToBottom(feed, true);
    });
  }

  document.getElementById("agent-flap")?.addEventListener("click", expandAgentDock);
  document.getElementById("agent-collapse-btn")?.addEventListener("click", collapseAgentDock);
  document.getElementById("agent-close-chat-btn")?.addEventListener("click", closeAgentChatOnly);
  document.getElementById("agent-dock-mode-btn")?.addEventListener("click", () => {
    const s = getState();
    if (s.view === "reading") return;
    s.agentLayoutMode = s.agentLayoutMode === "side" ? "bottom" : "side";
    s.agentExpanded = true;
    s.agentChatOpen = true;
    syncAgentLayout();
  });
  document.getElementById("agent-stop-btn")?.addEventListener("click", () => {
    const s = getState();
    const msg = s.acpStreamingTurnId
      ? s.messages.find((m) => m.turnId === s.acpStreamingTurnId)
      : undefined;
    if (msg) msg.statusText = "正在中断生成…";
    renderChat();
    syncAgentStreamingControls();
    void acpCancelTurn();
  });
  document.getElementById("agent-clear-btn")?.addEventListener("click", () => {
    const s = getState();
    if (s.acpStreamingTurnId) {
      void acpCancelTurn();
      s.acpStreamingTurnId = null;
    }
    s.messages = [];
    s.acpSessionStatus = null;
    unmountAllIuiSurfaces();
    void acpResetSession().catch(() => {});
    renderChat();
    syncAgentStreamingControls();
    refreshAgentConfigPopoverUi();
    closeAgentChatOnly();
    showToast("已新建对话并重置常驻会话");
  });

  document.getElementById("scope-toggle")?.addEventListener("click", () => {
    const s = getState();
    if (s.view === "reading") {
      const order: Array<"current" | "tray" | "all"> = ["current", "tray", "all"];
      const idx = order.indexOf(s.readingAgentScope);
      s.readingAgentScope = order[(idx + 1) % order.length];
    } else {
      s.agentScope = s.agentScope === "tray" ? "all" : "tray";
    }
    updateGlobalBadges();
  });

  document.getElementById("dock-iui-toggle")?.addEventListener("click", () => {
    const s = getState();
    const next = !s.preferences.agent_config.intelligent_ui_enabled;
    s.preferences.agent_config.intelligent_ui_enabled = next;
    syncAgentLayout();
    void persistPreferencesSafe();
    showToast(
      next
        ? "已开启交互界面模式（Open Intelligent UI 按需渲染）"
        : "已切回精简 Markdown 回复模式",
    );
  });

  document.getElementById("dock-privacy-badge")?.addEventListener("click", (e) => {
    e.stopPropagation();
    const s = getState();
    s.agentConfigOpen = !s.agentConfigOpen;
    renderAgentConfigPopover();
  });

  document.getElementById("agent-send-btn")?.addEventListener("click", () => {
    void submitAgentPrompt();
  });

  document.getElementById("agent-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void submitAgentPrompt();
    }
  });

  document.querySelectorAll<HTMLElement>(".agent-quick-prompt").forEach((chip) => {
    chip.addEventListener("click", () => {
      const p = chip.dataset.prompt;
      if (p) triggerPrompt(p);
    });
  });

  document.getElementById("agent-feed")?.addEventListener("click", (e) => {
    const btn = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-chat-action]");
    if (!btn) return;
    const act = btn.dataset.chatAction;
    if (act === "open-cited" && btn.dataset.paperId) {
      openPaperInReader(btn.dataset.paperId);
    } else if (act === "copy-msg") {
      const idx = Number(btn.dataset.msgIdx || "-1");
      const msg = getState().messages[idx];
      if (!msg?.text) return;
      void navigator.clipboard
        ?.writeText(msg.text)
        .then(() => showToast("已复制回复内容"))
        .catch(() => showToast("当前环境不支持自动复制"));
    } else if (act === "fallback-local-qa") {
      const idx = Number(btn.dataset.msgIdx || "-1");
      const s = getState();
      const msg = s.messages[idx];
      const fq = msg?.fallbackQuestion;
      if (!fq) return;
      msg.fallbackQuestion = undefined;
      void (async () => {
        try {
          const pool = resolveActivePaperPool();
          const res = await askAiGrounded(
            fq,
            pool.map((p) => p.id),
          );
          s.messages.push({
            role: "assistant",
            text: res.answer,
            citedPapers: res.cited_papers,
          });
        } catch (err) {
          s.messages.push({
            role: "assistant",
            text: `离线本地检索出错：${parseIpcError(err).message}`,
          });
        }
        renderChat();
      })();
    } else if (act === "fallback-local-inbox-plan") {
      const idx = Number(btn.dataset.msgIdx || "-1");
      const s = getState();
      const msg = s.messages[idx];
      if (!msg?.fallbackInboxPlan) return;
      msg.fallbackInboxPlan = false;
      void (async () => {
        try {
          const proposals = await planInboxClassification();
          if (proposals.length === 0) {
            s.messages.push({
              role: "assistant",
              text: "待整理区当前没有需要归类的文献。",
            });
          } else {
            for (const prop of proposals) {
              s.messages.push({
                role: "assistant",
                text: "以下由离线本地规则生成（非 AI 模型推理）：",
                proposal: prop,
              });
            }
          }
        } catch (err) {
          s.messages.push({
            role: "assistant",
            text: `离线本地规则生成提议失败：${parseIpcError(err).message}`,
          });
        }
        renderChat();
      })();
    } else if (act === "apply-proposal") {
      const idx = Number(btn.dataset.msgIdx || "-1");
      const msg = getState().messages[idx];
      if (!msg?.proposal || msg.appliedOpId) return;
      void (async () => {
        try {
          const receipt = await applyProposal(msg.proposal!, false);
          msg.appliedOpId = receipt.op_id;
          const snap = await getWorkspaceSnapshot();
          applyWorkspaceSnapshot(snap);
          updateGlobalBadges();
          if (getState().view === "studio") renderFieldStageOnly();
          renderChat();
          showToast("已应用提议（已留写前快照）", () => {
            void undoOperation(receipt.op_id).then(async () => {
              const s2 = await getWorkspaceSnapshot();
              applyWorkspaceSnapshot(s2);
              msg.appliedOpId = undefined;
              updateGlobalBadges();
              if (getState().view === "studio") renderFieldStageOnly();
              renderChat();
              showToast("已通过写前快照撤销操作");
            });
          });
        } catch (err) {
          showToast(parseIpcError(err).message);
        }
      })();
    }
  });

  const pop = document.getElementById("agent-config-popover");
  const syncAfterPopoverChange = () => {
    renderAgentConfigPopover();
    if (getState().view === "studio" && getState().fieldMode === "settings" && getState().settingsTab === "ai") {
      renderFieldStageOnly();
    }
  };
  pop?.addEventListener("click", (e) => {
    const btn = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-pop-action]");
    if (!btn) return;
    const s = getState();
    const ag = s.preferences.agent_config;
    const act = btn.dataset.popAction;
    if (act === "close") {
      closeAgentConfigPopover();
      return;
    } else if (act === "reset-acp-session") {
      void acpResetSession()
        .then(() => {
          getState().acpSessionStatus = null;
          syncAgentStreamingControls();
          syncAfterPopoverChange();
          showToast("已关闭并重置常驻 ACP 会话");
        })
        .catch(() => {});
      return;
    } else if (act === "acp") {
      const nextCmd = btn.dataset.cmd || "dsh --profile acp";
      if (ag.acp_command !== nextCmd) {
        s.acpSessionStatus = null;
        void acpResetSession().catch(() => {});
      }
      ag.mode = "acp";
      ag.acp_agent = btn.dataset.agent || "dsh";
      ag.acp_command = nextCmd;
      ag.acp_model = alignModelToBucket(ag.acp_model, `acp:${ag.acp_agent}`);
    } else if (act === "local") {
      ag.mode = "local";
      ag.local_model = alignModelToBucket(ag.local_model, `local:${ag.local_engine}`);
    } else if (act === "custom") {
      ag.mode = "custom";
      ag.custom_model = alignModelToBucket(ag.custom_model, getActiveAgentBucket());
    } else if (act === "perm" && btn.dataset.perm) {
      ag.approval_mode = btn.dataset.perm;
      ag.mcp_server_enabled = ag.approval_mode === "propose_mcp";
      pushActiveAcpConfigOption("mode", ag.approval_mode);
    } else if (act === "toggle-share-pdf-text") {
      ag.share_pdf_text_in_reading_ai = !(ag.share_pdf_text_in_reading_ai !== false);
      showToast(
        ag.share_pdf_text_in_reading_ai
          ? "已开启单篇伴读附带 PDF 正文（手写笔记仍严格锁定）"
          : "已关闭 PDF 正文附带，仅发送题录与摘要",
      );
    } else if (act === "toggle-iui") {
      ag.intelligent_ui_enabled = !ag.intelligent_ui_enabled;
      syncAgentLayout();
      showToast(
        ag.intelligent_ui_enabled
          ? "已开启交互界面模式（Open Intelligent UI）"
          : "已切回精简 Markdown 回复模式",
      );
    }
    updateGlobalBadges();
    syncAfterPopoverChange();
    void persistPreferencesSafe();
  });

  if (pop) {
    bindModelAndEffortEvents(pop, syncAfterPopoverChange);
  }
}
