import {
  acpAskGrounded,
  acpCancelTurn,
  acpResetSession,
  applyProposal,
  askAiGrounded,
  getWorkspaceSnapshot,
  parseIpcError,
  planInboxClassification,
  subscribeAcpStream,
  undoOperation,
} from "../ipc";
import { applyWorkspaceSnapshot, getState, showToast, SVG_CLOSE } from "../state/store";
import { escapeAttr, escapeHtml } from "../utils/html";
import {
  alignModelToBucket,
  bindModelAndEffortEvents,
  buildEffortSliderHtml,
  buildModelPickerHtml,
  pushActiveAcpConfigOption,
} from "./agentControls";
import {
  getActiveAgentBucket,
  getActiveAgentModelId,
  openPaperInReader,
  persistPreferencesSafe,
  refreshAgentConfigPopoverUi,
  trayPapers,
  updateGlobalBadges,
} from "./navigation";
import { renderFieldStageOnly } from "./studio";

let acpStreamBound = false;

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

export function expandAgentDock(): void {
  if (document.body.classList.contains("agent-hidden")) return;
  const s = getState();
  s.agentExpanded = true;
  document.body.classList.add("agent-dock-open");
  window.setTimeout(() => {
    (document.getElementById("agent-input") as HTMLInputElement | null)?.focus();
  }, 140);
}

export function collapseAgentDock(): void {
  const s = getState();
  s.agentExpanded = false;
  s.agentChatOpen = false;
  s.agentConfigOpen = false;
  document.body.classList.remove("agent-dock-open", "agent-chat-open");
  document.getElementById("agent-sheet")?.classList.remove("open");
  document.getElementById("agent-config-popover")?.classList.remove("open");
}

export function closeAgentChatOnly(): void {
  getState().agentChatOpen = false;
  document.body.classList.remove("agent-chat-open");
  document.getElementById("agent-sheet")?.classList.remove("open");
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
      <span style="font-size:13px; font-weight:600;">Agent 运行配置</span>
      <button type="button" class="icon-btn" style="width:24px;height:24px;" data-pop-action="close">${SVG_CLOSE}</button>
    </div>
    <div>
      <div class="popover-sec-label">接入端</div>
      <div class="chip-row">
        <button type="button" class="chip ${ag.mode === "acp" && ag.acp_agent === "dsh" ? "active" : ""}" data-pop-action="acp" data-agent="dsh" data-cmd="dsh --profile acp">ACP · DSH</button>
        <button type="button" class="chip ${ag.mode === "acp" && ag.acp_agent === "claude" ? "active" : ""}" data-pop-action="acp" data-agent="claude" data-cmd="npx -y @agentclientprotocol/claude-agent-acp">ACP · Claude</button>
        <button type="button" class="chip ${ag.mode === "acp" && ag.acp_agent === "codex" ? "active" : ""}" data-pop-action="acp" data-agent="codex" data-cmd="npx -y @agentclientprotocol/codex-acp">ACP · Codex</button>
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
      <div class="popover-sec-label">操作权限（手写笔记与原始 PDF 始终锁定禁止外发）</div>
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

export function renderChat(): void {
  const feed = document.getElementById("agent-feed");
  if (!feed) return;
  const s = getState();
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
            <div style="font-size:12.5px; font-weight:600;">${escapeHtml(m.proposal.title)}</div>
            <div style="font-size:12px; color:var(--ink-muted);">${escapeHtml(m.proposal.summary)}</div>
            <pre style="margin:6px 0 0; font-size:11px; color:var(--ink-muted); font-family:var(--font-mono); white-space:pre-wrap;">${escapeHtml(m.proposal.diff_preview)}</pre>
            <div style="display:flex; justify-content:flex-end; margin-top:8px;">
              <button type="button" class="btn sm primary" ${applied ? 'disabled style="opacity:0.5"' : ""} data-chat-action="apply-proposal" data-msg-idx="${idx}">${applied ? "已应用" : "批准并应用"}</button>
            </div>
          </div>`;
      }
      if (m.fallbackQuestion) {
        extra += `<div style="margin-top:8px;"><button type="button" class="btn sm" data-chat-action="fallback-local-qa" data-msg-idx="${idx}">改用离线本地检索回答</button></div>`;
      }
      if (m.citedPapers && m.citedPapers.length > 0) {
        extra += `<div style="margin-top:8px;display:flex;gap:6px;flex-wrap:wrap;">${m.citedPapers
          .map((cid) => {
            const cp = s.papers.find((p) => p.id === cid);
            return cp
              ? `<button type="button" class="btn sm" data-chat-action="open-cited" data-paper-id="${escapeAttr(cp.id)}">${escapeHtml(cp.id.toUpperCase())} · ${escapeHtml(cp.venue)}</button>`
              : "";
          })
          .join("")}</div>`;
      }
      const statusHtml =
        m.statusText || m.streaming || m.cancelled
          ? `<div class="msg-streaming-status"><span class="pill ${m.cancelled ? "accent" : m.streaming ? "sage" : ""}">${escapeHtml(m.statusText || (m.cancelled ? "已手动停止" : "正在流式生成…"))}</span></div>`
          : "";
      const thoughtHtml = m.thoughtSummary
        ? `<details style="margin-bottom:6px; font-size:11.5px; color:var(--ink-muted);" ${m.streaming ? "open" : ""}><summary style="cursor:pointer;">思考过程摘要</summary><div style="margin-top:4px; white-space:pre-wrap;">${escapeHtml(m.thoughtSummary)}</div></details>`
        : "";
      const bodyText = m.text
        ? escapeHtml(m.text)
        : m.streaming
          ? '<span style="color:var(--ink-faint);">正在等待 Agent 输出…</span>'
          : "";
      return `<div class="msg-agent">${statusHtml}${thoughtHtml}<div style="white-space:pre-wrap;">${bodyText}</div>${extra}</div>`;
    })
    .join("");
  feed.scrollTop = feed.scrollHeight;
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
  s.messages.push({ role: "user", text: query });
  renderChat();

  const lower = query.toLowerCase();
  try {
    if (lower.includes("整理") || lower.includes("分类")) {
      const proposals = await planInboxClassification();
      if (proposals.length === 0) {
        s.messages.push({
          role: "assistant",
          text: "待整理区当前没有需要归类的文献，保持现有专题树结构。",
        });
      } else {
        for (const prop of proposals) {
          s.messages.push({
            role: "assistant",
            text: `已对照全库专题体系与防碎片化规则生成可执行归类方案：`,
            proposal: prop,
          });
        }
      }
    } else {
      const pool =
        s.agentScope === "tray" && trayPapers().length > 0 ? trayPapers() : s.papers;
      const poolIds = pool.map((p) => p.id);
      if (s.preferences.agent_config.mode === "acp") {
        const turnId = `turn-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
        s.acpStreamingTurnId = turnId;
        const placeholderIdx = s.messages.length;
        s.messages.push({
          role: "assistant",
          text: "",
          thoughtSummary: "",
          statusText: "正在连接常驻 ACP 会话…",
          turnId,
          streaming: true,
        });
        renderChat();
        syncAgentStreamingControls();
        try {
          const res = await acpAskGrounded(query, poolIds, turnId);
          const targetMsg = s.messages[placeholderIdx];
          if (targetMsg && targetMsg.turnId === turnId) {
            targetMsg.text = res.answer;
            targetMsg.thoughtSummary = res.thought_summary || targetMsg.thoughtSummary || undefined;
            targetMsg.citedPapers = res.cited_papers;
            targetMsg.streaming = false;
            targetMsg.cancelled = res.cancelled;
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
          const targetMsg = s.messages[placeholderIdx];
          if (targetMsg && targetMsg.turnId === turnId) {
            targetMsg.text = `ACP Agent 调用失败：${parseIpcError(acpErr).message}`;
            targetMsg.streaming = false;
            targetMsg.statusText = "ACP 调用失败";
            targetMsg.fallbackQuestion = query;
          }
        } finally {
          if (s.acpStreamingTurnId === turnId) {
            s.acpStreamingTurnId = null;
          }
          syncAgentStreamingControls();
          refreshAgentConfigPopoverUi();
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
      } else if (ev.kind === "thought_delta") {
        msg.thoughtSummary = `${msg.thoughtSummary ?? ""}${ev.text}`;
      } else if (ev.kind === "text_delta") {
        msg.text += ev.text;
        msg.statusText = "正在流式回复…";
      } else if (ev.kind === "tool_call") {
        msg.statusText = `工具调用：${ev.text}`;
      } else if (ev.kind === "cancelled") {
        msg.cancelled = true;
        msg.streaming = false;
        msg.statusText = "已停止生成";
      } else if (ev.kind === "done") {
        msg.streaming = false;
      } else if (ev.kind === "error") {
        msg.streaming = false;
        msg.statusText = ev.text;
      }
      renderChat();
      syncAgentStreamingControls();
    });
  }

  document.getElementById("agent-flap")?.addEventListener("click", expandAgentDock);
  document.getElementById("agent-collapse-btn")?.addEventListener("click", collapseAgentDock);
  document.getElementById("agent-close-chat-btn")?.addEventListener("click", closeAgentChatOnly);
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
    void acpResetSession().catch(() => {});
    renderChat();
    syncAgentStreamingControls();
    refreshAgentConfigPopoverUi();
    closeAgentChatOnly();
    showToast("已新建对话并重置常驻会话");
  });

  document.getElementById("scope-toggle")?.addEventListener("click", () => {
    const s = getState();
    s.agentScope = s.agentScope === "tray" ? "all" : "tray";
    updateGlobalBadges();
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
    } else if (act === "fallback-local-qa") {
      const idx = Number(btn.dataset.msgIdx || "-1");
      const s = getState();
      const msg = s.messages[idx];
      const fq = msg?.fallbackQuestion;
      if (!fq) return;
      msg.fallbackQuestion = undefined;
      void (async () => {
        try {
          const pool =
            s.agentScope === "tray" && trayPapers().length > 0 ? trayPapers() : s.papers;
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
    }
    updateGlobalBadges();
    syncAfterPopoverChange();
    void persistPreferencesSafe();
  });

  if (pop) {
    bindModelAndEffortEvents(pop, syncAfterPopoverChange);
  }
}
