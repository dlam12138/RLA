import "./styles.css";
import {
  applyProposal,
  askAiGrounded,
  attachLocalPdf,
  Category,
  DoctorStorageStatus,
  exportNotesToFile,
  ExportFormat,
  ExportOwnership,
  getWorkspaceSnapshot,
  OpLogEntry,
  Paper,
  pickLocalPdfDialog,
  pickSaveExportDialog,
  pickWorkspaceDirDialog,
  planInboxClassification,
  previewExport,
  Proposal,
  ReadingStatus,
  runDoctor,
  searchPapers,
  setReadingStatus,
  switchWorkspace,
  toggleStarred,
  undoOperation,
  updateHandwrittenNote,
} from "./ipc";
import { invalidatePdfCache, pdfViewerState, renderPdfIntoCanvas } from "./pdf_viewer";

type ViewName = "field" | "ai" | "list" | "reader" | "split" | "connectors";

interface ChatMsg {
  role: "user" | "assistant";
  text: string;
  proposals?: Proposal[];
}

const ui = {
  theme: "light" as "light" | "dark",
  view: "field" as ViewName,
  workspaceDir: "",
  categories: [] as Category[],
  papers: [] as Paper[],
  filteredPapers: [] as Paper[],
  opLogs: [] as OpLogEntry[],
  doctor: null as DoctorStorageStatus | null,
  search: "",
  starredOnly: false,
  isComposingSearch: false,
  selectedIds: [] as string[],
  activePaperId: "p01",
  readerTab: "pdf" as "pdf" | "notes",
  companionTab: "ai" as "ai" | "evidence",
  companionCollapsed: false,
  deskIds: ["p01", "p02"],
  trayIds: ["p05", "p06"],
  drawerOpen: false,
  drawerPinned: false,
  drawerTab: "desk" as "desk" | "tray",
  aiScope: "inbox" as string,
  globalChat: [
    {
      role: "assistant",
      text: "已连接本地 Rust 核心（SQLite WAL + FTS5）。点击下方「✨ AI 联合整理收件箱」可调用无头 rla-ai 引擎在不碎片化建类的前提下批量归纳；或直接针对选中范围提问。",
    },
  ] as ChatMsg[],
  paperChat: {} as Record<string, ChatMsg[]>,
  appliedProposals: {} as Record<string, boolean>,
  exportCfg: {
    scope: "all" as string,
    format: "Markdown" as ExportFormat,
    ownership: "Merged" as ExportOwnership,
    obsidianLinks: true,
    previewText: "",
    previewSha: "",
    previewBytes: 0,
  },
  cmdIndex: 0,
  noteDirty: false,
};

function esc(s: unknown): string {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatBackendError(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err);
  try {
    const parsed = JSON.parse(raw) as { code?: string; message?: string; remediation?: string };
    if (parsed.message) {
      return `[${parsed.code ?? "Error"}] ${parsed.message}${parsed.remediation ? ` (${parsed.remediation})` : ""}`;
    }
  } catch {
    // Plain error string
  }
  return raw;
}

function showToast(msg: string, undoOpId?: string): void {
  const wrap = document.getElementById("toast-wrap");
  if (!wrap) return;
  const el = document.createElement("div");
  el.className = "toast";
  const span = document.createElement("span");
  span.textContent = msg;
  el.appendChild(span);
  if (undoOpId) {
    const btn = document.createElement("button");
    btn.className = "toast-undo";
    btn.textContent = "撤销";
    btn.onclick = () => {
      void handleUndo(undoOpId);
      el.remove();
    };
    el.appendChild(btn);
  }
  wrap.appendChild(el);
  window.setTimeout(() => {
    el.remove();
  }, 3800);
}

function getPaper(id: string): Paper | undefined {
  return ui.papers.find((p) => p.id === id) ?? ui.papers[0];
}

function readingLabel(r: ReadingStatus): string {
  if (r === "DeepRead") return "精读";
  if (r === "Read") return "已读";
  return "未读";
}

function readingPillCls(r: ReadingStatus): string {
  if (r === "DeepRead") return "pill-sage";
  if (r === "Read") return "pill-plum";
  return "";
}

function inboxCount(): number {
  return ui.papers.filter((p) => p.categories.includes("inbox")).length;
}

async function refreshSnapshot(): Promise<void> {
  const snap = await getWorkspaceSnapshot();
  ui.workspaceDir = snap.workspace_dir;
  ui.categories = snap.categories;
  ui.papers = snap.papers;
  ui.opLogs = snap.op_logs;
  ui.doctor = snap.doctor;
  await applySearchFilter();
}

async function applySearchFilter(): Promise<void> {
  const q = ui.search.trim();
  const base = q ? await searchPapers(q) : [...ui.papers];
  ui.filteredPapers = ui.starredOnly ? base.filter((p) => p.starred) : base;
}

function setView(v: ViewName, paperId?: string): void {
  if (paperId) {
    ui.activePaperId = paperId;
    ui.noteDirty = false;
  }
  ui.view = v;
  renderAll();
}

function renderChrome(): void {
  (["field", "ai", "list", "connectors"] as const).forEach((v) => {
    const el = document.getElementById(`nav-${v}`);
    if (el) {
      const active =
        ui.view === v || (v === "field" && (ui.view === "reader" || ui.view === "split"));
      el.classList.toggle("active", active);
    }
  });

  const ib = inboxCount();
  const aiBadge = document.getElementById("ai-inbox-badge");
  if (aiBadge) {
    aiBadge.textContent = String(ib);
    aiBadge.style.display = ib > 0 ? "flex" : "none";
  }

  const hBadge = document.getElementById("history-badge");
  if (hBadge) {
    hBadge.textContent = String(ui.opLogs.length);
    hBadge.style.display = ui.opLogs.length > 0 ? "flex" : "none";
  }

  document.getElementById("starred-edge-tab")?.classList.toggle("active", ui.starredOnly);
  const deskN = document.getElementById("desk-count");
  const trayN = document.getElementById("tray-count");
  const dDeskN = document.getElementById("dtab-desk-n");
  const dTrayN = document.getElementById("dtab-tray-n");
  if (deskN) deskN.textContent = String(ui.deskIds.length);
  if (trayN) trayN.textContent = String(ui.trayIds.length);
  if (dDeskN) dDeskN.textContent = String(ui.deskIds.length);
  if (dTrayN) dTrayN.textContent = String(ui.trayIds.length);

  document
    .getElementById("handle-desk")
    ?.classList.toggle("active", ui.drawerOpen && ui.drawerTab === "desk");
  document
    .getElementById("handle-tray")
    ?.classList.toggle("active", ui.drawerOpen && ui.drawerTab === "tray");
  document.getElementById("right-drawer")?.classList.toggle("open", ui.drawerOpen);
  document
    .getElementById("main-stage")
    ?.classList.toggle("dock-pinned", ui.drawerOpen && ui.drawerPinned);
  document.getElementById("drawer-pin-btn")?.classList.toggle("pinned", ui.drawerPinned);
  document.getElementById("dtab-desk")?.classList.toggle("active", ui.drawerTab === "desk");
  document.getElementById("dtab-tray")?.classList.toggle("active", ui.drawerTab === "tray");

  renderDrawerContent();
}

function renderDrawerContent(): void {
  const body = document.getElementById("drawer-body");
  const foot = document.getElementById("drawer-footer");
  if (!body || !foot) return;

  const ids = ui.drawerTab === "desk" ? ui.deskIds : ui.trayIds;
  const items = ids
    .map((id) => ui.papers.find((p) => p.id === id))
    .filter((p): p is Paper => Boolean(p));

  if (!items.length) {
    body.innerHTML = `<div style="color:var(--text-3);font-size:12.5px;padding:18px 8px;text-align:center;">${
      ui.drawerTab === "desk"
        ? "「书桌」暂存当前正在精读的论文，支持双篇并排对照。"
        : "「托盘」是 AI 上下文篮子，可将多篇文献打包提问或导出。"
    }</div>`;
  } else {
    body.innerHTML = items
      .map(
        (p) => `
      <div class="paper-mini-row" data-reading="${p.reading}" data-open-paper="${esc(p.id)}">
        <div class="pmr-top">
          <div class="pmr-title">${esc(p.title_zh)}</div>
          <button class="icon-sm-btn" data-remove-dock="${esc(p.id)}" title="移除">×</button>
        </div>
        <div class="pmr-bottom">
          <span class="mono" style="font-size:11px;color:var(--text-3);">${esc(p.venue)} · ${readingLabel(p.reading)}</span>
          <span class="pill">打开</span>
        </div>
      </div>`,
      )
      .join("");
  }

  if (ui.drawerTab === "desk") {
    foot.innerHTML = `<button class="btn btn-primary btn-block" id="btn-open-split" ${
      items.length < 2 ? "disabled" : ""
    }>双篇并排研读</button>`;
    document.getElementById("btn-open-split")?.addEventListener("click", () => setView("split"));
  } else {
    foot.innerHTML = `
      <button class="btn btn-primary btn-block" id="btn-tray-to-ai" ${
        !items.length ? "disabled" : ""
      }>带入全局 AI 助手 (${items.length})</button>
      <button class="btn btn-sm btn-block" id="btn-tray-export" ${
        !items.length ? "disabled" : ""
      }>导出托盘文献笔记</button>`;
    document.getElementById("btn-tray-to-ai")?.addEventListener("click", () => {
      ui.aiScope = "tray";
      setView("ai");
    });
    document.getElementById("btn-tray-export")?.addEventListener("click", () => {
      void openExportModal("tray");
    });
  }

  body.querySelectorAll<HTMLElement>("[data-open-paper]").forEach((el) => {
    el.addEventListener("click", () => {
      const pid = el.dataset.openPaper;
      if (pid) setView("reader", pid);
    });
  });
  body.querySelectorAll<HTMLElement>("[data-remove-dock]").forEach((el) => {
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      const pid = el.dataset.removeDock;
      if (!pid) return;
      if (ui.drawerTab === "desk") ui.deskIds = ui.deskIds.filter((x) => x !== pid);
      else ui.trayIds = ui.trayIds.filter((x) => x !== pid);
      renderChrome();
    });
  });
}

function renderFieldView(): void {
  const stage = document.getElementById("main-stage");
  if (!stage) return;

  const deepCount = ui.papers.filter((p) => p.reading === "DeepRead").length;
  const ib = inboxCount();

  stage.innerHTML = `
    <div class="field-wrap">
      <div class="field-hero">
        <div class="hero-search-row">
          <div class="brand-wordmark">RLA.</div>
          <div class="search-pill-box">
            <input class="search-pill-input" id="field-search-input" value="${esc(ui.search)}"
              placeholder="FTS5 检索或 $in: $status: #标签" />
          </div>
          <div class="hero-telemetry">
            ${ui.papers.length} 篇文献 · ${deepCount} 篇精读 · ${ib} 篇待整理
          </div>
        </div>
        <div class="syntax-chips" id="field-syntax-chips"></div>
        <div class="hero-action-strip">
          <button class="hero-pill-action primary" id="hero-organize-btn">✨ AI 整理收件箱${ib ? ` (${ib})` : ""}</button>
          <button class="hero-pill-action" id="hero-ai-btn">💬 全局问 AI</button>
          <button class="hero-pill-action" id="hero-export-btn">📤 导出笔记</button>
        </div>
      </div>
      <div class="field-grid" id="field-grid"></div>
    </div>`;

  const inp = document.getElementById("field-search-input") as HTMLInputElement | null;
  if (inp) {
    inp.addEventListener("compositionstart", () => {
      ui.isComposingSearch = true;
    });
    inp.addEventListener("compositionend", () => {
      ui.isComposingSearch = false;
      ui.search = inp.value;
      void applySearchFilter().then(renderFieldGridOnly);
    });
    inp.addEventListener("input", () => {
      if (!ui.isComposingSearch) {
        ui.search = inp.value;
        void applySearchFilter().then(renderFieldGridOnly);
      }
    });
  }

  document.getElementById("hero-organize-btn")?.addEventListener("click", () => {
    ui.aiScope = "inbox";
    setView("ai");
  });
  document.getElementById("hero-ai-btn")?.addEventListener("click", () => {
    ui.aiScope = "all";
    setView("ai");
  });
  document.getElementById("hero-export-btn")?.addEventListener("click", () => {
    void openExportModal("all");
  });

  renderFieldGridOnly();
}

function renderFieldGridOnly(): void {
  const chipsEl = document.getElementById("field-syntax-chips");
  const grid = document.getElementById("field-grid");
  if (!chipsEl || !grid) return;

  const chips = [
    { label: "$in:inbox", token: "$in:inbox" },
    { label: "$status:精读", token: "$status:精读" },
    { label: "#Ni-N4", token: "#Ni-N4" },
    { label: "#MLIP", token: "#MLIP" },
  ];
  chipsEl.innerHTML =
    chips
      .map(
        (c) =>
          `<button class="syntax-chip ${ui.search.includes(c.token) ? "active" : ""}" data-chip="${esc(c.token)}">${esc(c.label)}</button>`,
      )
      .join("") +
    (ui.search || ui.starredOnly
      ? `<button class="syntax-chip" data-chip="">清除筛选</button>`
      : "");

  chipsEl.querySelectorAll<HTMLElement>("[data-chip]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tok = btn.dataset.chip ?? "";
      if (!tok) {
        ui.search = "";
        ui.starredOnly = false;
      } else {
        ui.search = ui.search.includes(tok)
          ? ui.search.replace(tok, "").trim()
          : `${ui.search} ${tok}`.trim();
      }
      const inp = document.getElementById("field-search-input") as HTMLInputElement | null;
      if (inp) inp.value = ui.search;
      void applySearchFilter().then(() => {
        renderChrome();
        renderFieldGridOnly();
      });
    });
  });

  grid.innerHTML = ui.categories
    .map((cat) => {
      const catPapers = ui.filteredPapers.filter((p) => p.categories.includes(cat.id));
      const rows = catPapers.length
        ? catPapers
            .map((p) => {
              const inDesk = ui.deskIds.includes(p.id);
              const inTray = ui.trayIds.includes(p.id);
              return `
          <div class="paper-mini-row" data-reading="${p.reading}" data-paper="${esc(p.id)}">
            <div class="pmr-top">
              <div class="pmr-title">${esc(p.title_zh)}</div>
              <span class="mono" style="font-size:11px;color:var(--text-3);">${esc(p.year)}</span>
            </div>
            <div class="pmr-bottom">
              <div class="pmr-meta-left">
                <span>${esc(p.venue)}</span>
                ${p.pdf_path ? `<span class="pill pill-sage">PDF</span>` : ""}
                ${(p.tags ?? []).slice(0, 2).map((t) => `<span style="color:var(--text-3);">#${esc(t)}</span>`).join("")}
              </div>
              <div class="pmr-hover-actions">
                <button class="pmr-action-btn ${inDesk ? "active" : ""}" data-desk="${esc(p.id)}" title="书桌">📌</button>
                <button class="pmr-action-btn ${inTray ? "active" : ""}" data-tray="${esc(p.id)}" title="托盘">📥</button>
                <button class="pmr-action-btn ${p.starred ? "active" : ""}" data-star="${esc(p.id)}" title="收藏">★</button>
              </div>
            </div>
          </div>`;
            })
            .join("")
        : `<div style="padding:14px 10px;text-align:center;color:var(--text-3);font-size:12px;">当前筛选下暂无文献</div>`;

      return `
      <section class="cat-card">
        <div class="cat-card-header">
          <div class="cat-title-group"><span>${esc(cat.name)}</span></div>
          <span class="cat-count">${catPapers.length}</span>
        </div>
        <div class="cat-rows">${rows}</div>
      </section>`;
    })
    .join("");

  grid.querySelectorAll<HTMLElement>("[data-paper]").forEach((row) => {
    row.addEventListener("click", () => {
      const pid = row.dataset.paper;
      if (pid) setView("reader", pid);
    });
  });
  grid.querySelectorAll<HTMLElement>("[data-desk]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const pid = btn.dataset.desk;
      if (!pid) return;
      if (ui.deskIds.includes(pid)) ui.deskIds = ui.deskIds.filter((x) => x !== pid);
      else ui.deskIds.push(pid);
      renderChrome();
      renderFieldGridOnly();
    });
  });
  grid.querySelectorAll<HTMLElement>("[data-tray]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const pid = btn.dataset.tray;
      if (!pid) return;
      if (ui.trayIds.includes(pid)) ui.trayIds = ui.trayIds.filter((x) => x !== pid);
      else ui.trayIds.push(pid);
      renderChrome();
      renderFieldGridOnly();
    });
  });
  grid.querySelectorAll<HTMLElement>("[data-star]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const pid = btn.dataset.star;
      if (!pid) return;
      void toggleStarred(pid)
        .then(() => refreshSnapshot())
        .then(() => renderAll())
        .catch((err) => showToast(formatBackendError(err)));
    });
  });
}

function getAiScopePaperIds(): string[] {
  if (ui.aiScope === "inbox") {
    return ui.papers.filter((p) => p.categories.includes("inbox")).map((p) => p.id);
  }
  if (ui.aiScope === "tray") return [...ui.trayIds];
  if (ui.aiScope.startsWith("cat:")) {
    const cid = ui.aiScope.slice(4);
    return ui.papers.filter((p) => p.categories.includes(cid)).map((p) => p.id);
  }
  return ui.papers.map((p) => p.id);
}

function renderProposalCardHtml(prop: Proposal): string {
  const applied = Boolean(ui.appliedProposals[prop.id]);
  return `
    <div class="proposal-card ${applied ? "applied" : ""}">
      <div class="kv-row">
        <strong style="font-size:12.5px;">${esc(prop.title)}</strong>
        <span class="pill ${applied ? "pill-sage" : "pill-plum"}">${applied ? "✓ 已应用" : "AI 提议"}</span>
      </div>
      <div style="font-size:12px;color:var(--text-2);">${esc(prop.summary)}</div>
      <details>
        <summary style="font-size:11.5px;color:var(--text-3);cursor:pointer;">查看 SHA-256 与改动详情</summary>
        <div class="proposal-details" style="margin-top:6px;">目标：${esc(prop.target_description)}
SHA-256：${esc(prop.plan_digest_hex.slice(0, 24))}...
${esc(prop.diff_preview)}</div>
      </details>
      ${
        !applied
          ? `<div style="display:flex;justify-content:flex-end;">
          <button class="btn btn-sm btn-primary" data-apply-prop="${esc(prop.id)}">一键应用（自动备份快照）</button>
        </div>`
          : ""
      }
    </div>`;
}

function renderAiView(): void {
  const stage = document.getElementById("main-stage");
  if (!stage) return;
  const scopeIds = getAiScopePaperIds();

  const proposalMap = new Map<string, Proposal>();
  ui.globalChat.forEach((m) => m.proposals?.forEach((pr) => proposalMap.set(pr.id, pr)));

  stage.innerHTML = `
    <div class="ai-workspace-wrap">
      <aside class="ai-context-rail">
        <div class="kv-row">
          <strong style="font-size:13px;">全局分类约束 (Rust rla-ai)</strong>
          <span class="pill pill-sage">防碎片化</span>
        </div>
        <div style="font-size:11.5px;color:var(--text-2);line-height:1.55;">
          rla-ai 在编译期仅依赖 rla-domain，不具备直接写库权限；联合全库分类与代表文献推理，单篇方向不单独建类（聚类阈值 ≥ 3 篇）。
        </div>
        ${ui.categories
          .filter((c) => c.id !== "inbox")
          .map((c) => {
            const cnt = ui.papers.filter((p) => p.categories.includes(c.id)).length;
            return `<div class="plan-box" style="padding:9px 11px;gap:4px;">
              <div class="kv-row"><strong style="font-size:12px;">${esc(c.name)}</strong><span class="mono" style="font-size:11px;color:var(--text-3);">${cnt} 篇</span></div>
              <div style="font-size:11px;color:var(--text-2);">${esc(c.inclusion_rule)}</div>
            </div>`;
          })
          .join("")}
      </aside>
      <section class="ai-chat-main">
        <div class="ai-chat-top">
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
            <strong style="font-size:15px;">✨ 全局 AI 助手</strong>
            <select class="field-select" id="ai-scope-sel" style="width:auto;padding:4px 10px;font-size:12px;">
              <option value="inbox" ${ui.aiScope === "inbox" ? "selected" : ""}>范围：收件箱 (${inboxCount()} 篇)</option>
              <option value="tray" ${ui.aiScope === "tray" ? "selected" : ""}>范围：托盘篮子 (${ui.trayIds.length} 篇)</option>
              <option value="all" ${ui.aiScope === "all" ? "selected" : ""}>范围：全库 (${ui.papers.length} 篇)</option>
              ${ui.categories
                .filter((c) => c.id !== "inbox")
                .map(
                  (c) =>
                    `<option value="cat:${esc(c.id)}" ${ui.aiScope === `cat:${c.id}` ? "selected" : ""}>范围：${esc(c.name)}</option>`,
                )
                .join("")}
            </select>
            <span class="pill">上下文 ${scopeIds.length} 篇</span>
          </div>
          <span class="pill pill-sage">纯本地 · 零外发</span>
        </div>

        <div class="ai-chat-scroll" id="global-ai-scroll">
          ${ui.globalChat
            .map(
              (m) => `
            <div class="ai-msg ${m.role}">
              <div>${esc(m.text)}</div>
              ${(m.proposals ?? []).map((pr) => renderProposalCardHtml(pr)).join("")}
            </div>`,
            )
            .join("")}
        </div>

        <div class="ai-chat-compose">
          <div class="ai-compose-inner">
            <div class="ai-quick-chips">
              <button class="ai-chip" id="btn-ai-plan-inbox">✨ AI 联合整理收件箱（调用 Rust rla-ai）</button>
              <button class="ai-chip" id="btn-ai-vaspsol">📊 查询 VASPsol 与 PBE-D3 文献证据</button>
            </div>
            <div style="display:flex;gap:8px;">
              <input class="field-input" id="global-ai-input" placeholder="对当前范围的 ${scopeIds.length} 篇文献提问..." />
              <button class="btn btn-primary" id="btn-ai-send">发送</button>
            </div>
          </div>
        </div>
      </section>
    </div>`;

  document.getElementById("ai-scope-sel")?.addEventListener("change", (e) => {
    ui.aiScope = (e.target as HTMLSelectElement).value;
    renderAiView();
  });

  document.getElementById("btn-ai-plan-inbox")?.addEventListener("click", () => {
    void handlePlanInbox();
  });
  document.getElementById("btn-ai-vaspsol")?.addEventListener("click", () => {
    void handleAskGlobal("VASPsol PBE-D3");
  });
  const inp = document.getElementById("global-ai-input") as HTMLInputElement | null;
  inp?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && inp.value.trim()) void handleAskGlobal(inp.value.trim());
  });
  document.getElementById("btn-ai-send")?.addEventListener("click", () => {
    if (inp?.value.trim()) void handleAskGlobal(inp.value.trim());
  });

  stage.querySelectorAll<HTMLElement>("[data-apply-prop]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const pid = btn.dataset.applyProp;
      const prop = pid ? proposalMap.get(pid) : undefined;
      if (prop) void handleApplyProposal(prop);
    });
  });

  const sc = document.getElementById("global-ai-scroll");
  if (sc) sc.scrollTop = sc.scrollHeight;
}

async function handlePlanInbox(): Promise<void> {
  try {
    ui.globalChat.push({ role: "user", text: "请结合全库已有分类体系整理收件箱。" });
    const props = await planInboxClassification();
    if (!props.length) {
      ui.globalChat.push({
        role: "assistant",
        text: "收件箱当前为空，没有需要归类的待整理文献。",
      });
    } else {
      ui.globalChat.push({
        role: "assistant",
        text: `Rust rla-ai 已结合全库已有分类生成 ${props.length} 份提议卡片（单篇新方向不建新类）：`,
        proposals: props,
      });
    }
    renderAiView();
  } catch (err) {
    showToast(formatBackendError(err));
  }
}

async function handleApplyProposal(prop: Proposal): Promise<void> {
  try {
    const receipt = await applyProposal(prop, prop.risk === "ExplicitReviewRequired");
    ui.appliedProposals[prop.id] = true;
    await refreshSnapshot();
    showToast(`已应用并完成读回校验：${prop.title}`, receipt.op_id);
    renderAll();
  } catch (err) {
    showToast(formatBackendError(err));
  }
}

async function handleUndo(opId: string): Promise<void> {
  try {
    await undoOperation(opId);
    ui.appliedProposals = {};
    await refreshSnapshot();
    showToast(`已一键撤销操作 ${opId}`);
    renderAll();
  } catch (err) {
    showToast(formatBackendError(err));
  }
}

async function handleAskGlobal(question: string): Promise<void> {
  try {
    ui.globalChat.push({ role: "user", text: question });
    const res = await askAiGrounded(question, getAiScopePaperIds());
    ui.globalChat.push({ role: "assistant", text: res.answer });
    renderAiView();
  } catch (err) {
    showToast(formatBackendError(err));
  }
}

function renderListView(): void {
  const stage = document.getElementById("main-stage");
  if (!stage) return;
  const rows = ui.filteredPapers;

  stage.innerHTML = `
    <div class="page-wrap">
      <div class="page-header">
        <div>
          <div class="page-title">文献清单视图 <span class="pill mono">${rows.length} / ${ui.papers.length}</span></div>
          <div class="page-subtitle">SQLite WAL + FTS5 持久化索引</div>
        </div>
        <div style="display:flex;gap:8px;align-items:center;">
          <input class="field-input" id="list-search-inp" style="width:220px;" value="${esc(ui.search)}" placeholder="过滤标题、标签..." />
          ${
            ui.selectedIds.length
              ? `<button class="btn btn-primary btn-sm" id="btn-list-tray">送入托盘 (${ui.selectedIds.length})</button>
                 <button class="btn btn-sm" id="btn-list-export">导出所选</button>`
              : `<button class="btn btn-sm" id="btn-list-export-all">📤 导出全部</button>`
          }
        </div>
      </div>
      <div class="table-card">
        <table class="rla-table">
          <thead>
            <tr>
              <th style="width:32px;"><input type="checkbox" id="list-check-all" ${rows.length && ui.selectedIds.length === rows.length ? "checked" : ""} /></th>
              <th>标题 / DOI</th>
              <th>分类与标签</th>
              <th>阅读确认</th>
              <th>PDF</th>
              <th style="text-align:right;">操作</th>
            </tr>
          </thead>
          <tbody>
            ${rows
              .map(
                (p) => `
              <tr>
                <td><input type="checkbox" data-sel="${esc(p.id)}" ${ui.selectedIds.includes(p.id) ? "checked" : ""} /></td>
                <td style="cursor:pointer;" data-open="${esc(p.id)}">
                  <div style="font-weight:600;">${esc(p.title_zh)}</div>
                  <div class="mono" style="font-size:11px;color:var(--text-3);">${esc(p.venue)} (${p.year}) · ${esc(p.doi)}</div>
                </td>
                <td>${p.categories.map((cid) => `<span class="pill">${esc(cid)}</span>`).join(" ")}</td>
                <td><span class="pill ${readingPillCls(p.reading)}">${readingLabel(p.reading)}</span></td>
                <td>${p.pdf_path ? `<span class="pill pill-sage">已关联</span>` : `<span class="pill">未关联</span>`}</td>
                <td style="text-align:right;"><button class="btn btn-sm" data-open="${esc(p.id)}">研读</button></td>
              </tr>`,
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>`;

  const inp = document.getElementById("list-search-inp") as HTMLInputElement | null;
  inp?.addEventListener("input", () => {
    ui.search = inp.value;
    void applySearchFilter().then(() => renderListView());
  });
  document.getElementById("list-check-all")?.addEventListener("change", (e) => {
    const checked = (e.target as HTMLInputElement).checked;
    ui.selectedIds = checked ? rows.map((p) => p.id) : [];
    renderListView();
  });
  stage.querySelectorAll<HTMLInputElement>("[data-sel]").forEach((cb) => {
    cb.addEventListener("change", () => {
      const pid = cb.dataset.sel ?? "";
      if (cb.checked && !ui.selectedIds.includes(pid)) ui.selectedIds.push(pid);
      if (!cb.checked) ui.selectedIds = ui.selectedIds.filter((x) => x !== pid);
      renderListView();
    });
  });
  stage.querySelectorAll<HTMLElement>("[data-open]").forEach((el) => {
    el.addEventListener("click", () => {
      const pid = el.dataset.open;
      if (pid) setView("reader", pid);
    });
  });
  document.getElementById("btn-list-tray")?.addEventListener("click", () => {
    ui.selectedIds.forEach((id) => {
      if (!ui.trayIds.includes(id)) ui.trayIds.push(id);
    });
    ui.selectedIds = [];
    ui.drawerTab = "tray";
    ui.drawerOpen = true;
    renderAll();
  });
  document.getElementById("btn-list-export")?.addEventListener("click", () => {
    void openExportModal("selected");
  });
  document.getElementById("btn-list-export-all")?.addEventListener("click", () => {
    void openExportModal("all");
  });
}

function renderReaderView(): void {
  const stage = document.getElementById("main-stage");
  const p = getPaper(ui.activePaperId);
  if (!stage || !p) return;

  const inDesk = ui.deskIds.includes(p.id);
  const inTray = ui.trayIds.includes(p.id);

  let mainBody = "";
  if (ui.readerTab === "pdf") {
    mainBody = p.pdf_path
      ? `
      <div class="pdf-toolbar">
        <div style="display:flex;align-items:center;gap:8px;">
          <button class="btn btn-sm" id="pdf-prev-btn">上一页</button>
          <span class="mono" id="pdf-page-label" style="font-size:12px;">第 ${pdfViewerState.pageNum} / ${pdfViewerState.numPages || "?"} 页</span>
          <button class="btn btn-sm" id="pdf-next-btn">下一页</button>
        </div>
        <div class="mono" style="font-size:11px;color:var(--text-3);max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(p.pdf_path)}">${esc(p.pdf_path)}</div>
        <div style="display:flex;align-items:center;gap:6px;">
          <button class="btn btn-sm" id="pdf-zoom-out">-</button>
          <span class="mono" style="font-size:12px;">${Math.round(pdfViewerState.scale * 100)}%</span>
          <button class="btn btn-sm" id="pdf-zoom-in">+</button>
          <button class="btn btn-sm" id="pdf-reattach-btn">更换 PDF</button>
        </div>
      </div>
      <div class="pdf-canvas-host">
        <div id="pdf-status-msg" style="font-size:12px;color:var(--text-3);"></div>
        <canvas class="pdf-canvas" id="rla-pdf-canvas"></canvas>
      </div>`
      : `
      <div class="card" style="max-width:520px;margin:40px auto;text-align:center;padding:28px;">
        <strong>本篇尚未关联本机 PDF 文件</strong>
        <div style="font-size:12.5px;color:var(--text-2);">点击下方按钮选择硬盘上的 PDF 原文，RLA 将只读校验 %PDF- 文件头后直接通过离线 PDF.js 渲染。</div>
        <div><button class="btn btn-primary" id="pdf-attach-empty-btn">选择并关联本机 PDF</button></div>
      </div>`;
  } else {
    mainBody = `
      <div class="notes-dual-grid">
        <div class="note-zone">
          <div class="kv-row">
            <strong>我的手写笔记（SQLite 实时持久化）</strong>
            <span class="pill pill-sage">手写所有权 · 永不覆盖</span>
          </div>
          <textarea class="note-textarea" id="handwritten-textarea" placeholder="记录实验计划、灵感与质疑...">${esc(p.handwritten_note)}</textarea>
          <div class="kv-row">
            <span id="note-save-status" style="font-size:11.5px;color:var(--text-3);">${ui.noteDirty ? "有未保存修改" : "已与 SQLite 同步"}</span>
            <button class="btn btn-primary btn-sm" id="btn-save-note">保存到 SQLite</button>
          </div>
        </div>
        <div class="note-zone">
          <div class="kv-row">
            <strong>RLA 派生整理区</strong>
            <span class="pill pill-plum">自动生成 · 独立区</span>
          </div>
          <pre class="generated-pre" id="reader-generated-pre">正在从 Rust NoteExporter 生成...</pre>
          <button class="btn btn-sm" id="btn-reader-export-one">📤 导出本篇笔记 (MD / PDF / BibTeX)</button>
        </div>
      </div>`;
  }

  const msgs = ui.paperChat[p.id] ?? [
    {
      role: "assistant",
      text: `已装载《${p.title_zh}》。你可以询问本文方法参数，或在「科研证据」页点击页码直接跳转 PDF 页面。`,
    },
  ];

  const companionHtml =
    ui.companionTab === "ai"
      ? msgs.map((m) => `<div class="ai-msg ${m.role}">${esc(m.text)}</div>`).join("")
      : `
      <div style="font-size:12px;font-weight:600;color:var(--text-2);">P4 科研证据锚点</div>
      ${
        p.evidence.length
          ? p.evidence
              .map(
                (ev) => `
          <div class="plan-box">
            <div class="kv-row"><strong>${esc(ev.label)}</strong><span class="pill ${ev.verified_by_human ? "pill-sage" : "pill-amber"}">${ev.verified_by_human ? "已确认" : "待核实"}</span></div>
            <div class="mono" style="font-size:12px;">${esc(ev.value)}</div>
            <button class="btn btn-sm" data-jump-page="${ev.page}">定位 PDF 第 ${ev.page} 页</button>
          </div>`,
              )
              .join("")
          : `<div style="color:var(--text-3);font-size:12px;">暂无已标注证据锚点</div>`
      }`;

  stage.innerHTML = `
    <div class="reader-shell">
      <div class="reader-topbar">
        <div class="reader-topbar-left">
          <button class="btn btn-sm" id="btn-back-field">← 工作台</button>
          <span class="mono" style="font-size:11.5px;color:var(--text-3);">${esc(p.id.toUpperCase())}</span>
          <span style="font-weight:600;max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(p.title_zh)}</span>
        </div>
        <div class="reader-topbar-right">
          <div class="segmented">
            <button class="seg-btn ${p.reading === "Unread" ? "active" : ""}" data-read-st="Unread">未读</button>
            <button class="seg-btn ${p.reading === "Read" ? "active" : ""}" data-read-st="Read">已读</button>
            <button class="seg-btn ${p.reading === "DeepRead" ? "active-sage" : ""}" data-read-st="DeepRead">精读</button>
          </div>
          <button class="btn btn-sm" id="btn-attach-pdf">📎 关联 PDF</button>
          <button class="btn btn-sm" id="btn-reader-export">📤 导出笔记</button>
          <button class="btn btn-sm ${inDesk ? "btn-primary" : ""}" id="btn-reader-desk">📌 ${inDesk ? "在书桌" : "书桌"}</button>
          <button class="btn btn-sm ${inTray ? "btn-primary" : ""}" id="btn-reader-tray">📥 ${inTray ? "在托盘" : "托盘"}</button>
        </div>
      </div>

      <div class="reader-body">
        <div class="reader-main">
          <div class="reader-subtabs">
            <div class="segmented">
              <button class="seg-btn ${ui.readerTab === "pdf" ? "active" : ""}" id="rtab-pdf">原文 PDF (PDF.js)</button>
              <button class="seg-btn ${ui.readerTab === "notes" ? "active" : ""}" id="rtab-notes">双所有权笔记</button>
            </div>
            <span style="font-size:11.5px;color:var(--text-3);">${p.reading_confirmed_at ? `确认时间：${esc(p.reading_confirmed_at.slice(0, 19))}` : "尚未人工确认阅读"}</span>
          </div>
          <div class="reader-scroll">${mainBody}</div>
        </div>

        <aside class="companion-pane ${ui.companionCollapsed ? "collapsed" : ""}">
          <div class="companion-header">
            <div class="segmented">
              <button class="seg-btn ${ui.companionTab === "ai" ? "active" : ""}" id="ctab-ai">伴读 AI</button>
              <button class="seg-btn ${ui.companionTab === "evidence" ? "active" : ""}" id="ctab-ev">科研证据 (${p.evidence.length})</button>
            </div>
            <button class="icon-sm-btn" id="btn-collapse-comp">✕</button>
          </div>
          <div class="companion-scroll" id="companion-scroll">${companionHtml}</div>
          ${
            ui.companionTab === "ai"
              ? `<div class="ai-chat-input-bar">
              <div style="display:flex;gap:6px;">
                <input class="field-input" id="paper-ai-inp" placeholder="针对本文向本地引擎提问..." />
                <button class="btn btn-primary btn-sm" id="paper-ai-send">发送</button>
              </div>
            </div>`
              : ""
          }
        </aside>
      </div>
    </div>`;

  document.getElementById("btn-back-field")?.addEventListener("click", () => setView("field"));
  document.getElementById("rtab-pdf")?.addEventListener("click", () => {
    ui.readerTab = "pdf";
    renderReaderView();
  });
  document.getElementById("rtab-notes")?.addEventListener("click", () => {
    ui.readerTab = "notes";
    renderReaderView();
  });
  document.getElementById("ctab-ai")?.addEventListener("click", () => {
    ui.companionTab = "ai";
    renderReaderView();
  });
  document.getElementById("ctab-ev")?.addEventListener("click", () => {
    ui.companionTab = "evidence";
    renderReaderView();
  });
  document.getElementById("btn-collapse-comp")?.addEventListener("click", () => {
    ui.companionCollapsed = true;
    renderReaderView();
  });
  document.getElementById("btn-reader-export")?.addEventListener("click", () => {
    void openExportModal(`paper:${p.id}`);
  });
  document.getElementById("btn-reader-desk")?.addEventListener("click", () => {
    if (ui.deskIds.includes(p.id)) ui.deskIds = ui.deskIds.filter((x) => x !== p.id);
    else ui.deskIds.push(p.id);
    renderChrome();
    renderReaderView();
  });
  document.getElementById("btn-reader-tray")?.addEventListener("click", () => {
    if (ui.trayIds.includes(p.id)) ui.trayIds = ui.trayIds.filter((x) => x !== p.id);
    else ui.trayIds.push(p.id);
    renderChrome();
    renderReaderView();
  });

  stage.querySelectorAll<HTMLElement>("[data-read-st]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const st = btn.dataset.readSt as ReadingStatus;
      void setReadingStatus(p.id, st)
        .then(() => refreshSnapshot())
        .then(() => {
          showToast(`已记录阅读状态：${readingLabel(st)}`);
          renderAll();
        })
        .catch((err) => showToast(formatBackendError(err)));
    });
  });

  const attachFn = () => {
    void pickLocalPdfDialog().then((chosen) => {
      if (!chosen) return;
      void attachLocalPdf(p.id, chosen)
        .then(() => {
          invalidatePdfCache(p.id);
          return refreshSnapshot();
        })
        .then(() => {
          showToast("已关联并校验本机 PDF");
          renderAll();
        })
        .catch((err) => showToast(formatBackendError(err)));
    });
  };
  document.getElementById("btn-attach-pdf")?.addEventListener("click", attachFn);
  document.getElementById("pdf-reattach-btn")?.addEventListener("click", attachFn);
  document.getElementById("pdf-attach-empty-btn")?.addEventListener("click", attachFn);

  if (ui.readerTab === "pdf" && p.pdf_path) {
    const updatePdfLabels = () => {
      const lbl = document.getElementById("pdf-page-label");
      const msg = document.getElementById("pdf-status-msg");
      if (lbl) lbl.textContent = `第 ${pdfViewerState.pageNum} / ${pdfViewerState.numPages || "?"} 页`;
      if (msg) {
        msg.textContent = pdfViewerState.error
          ? `PDF 读取失败：${pdfViewerState.error}`
          : pdfViewerState.loading
            ? "正在通过 PDF.js 渲染页面..."
            : "";
      }
    };
    void renderPdfIntoCanvas(p.id, undefined, updatePdfLabels);

    document.getElementById("pdf-prev-btn")?.addEventListener("click", () => {
      if (pdfViewerState.pageNum > 1) {
        void renderPdfIntoCanvas(p.id, pdfViewerState.pageNum - 1, updatePdfLabels);
      }
    });
    document.getElementById("pdf-next-btn")?.addEventListener("click", () => {
      if (pdfViewerState.pageNum < pdfViewerState.numPages) {
        void renderPdfIntoCanvas(p.id, pdfViewerState.pageNum + 1, updatePdfLabels);
      }
    });
    document.getElementById("pdf-zoom-out")?.addEventListener("click", () => {
      pdfViewerState.scale = Math.max(0.6, pdfViewerState.scale - 0.2);
      renderReaderView();
    });
    document.getElementById("pdf-zoom-in")?.addEventListener("click", () => {
      pdfViewerState.scale = Math.min(2.5, pdfViewerState.scale + 0.2);
      renderReaderView();
    });
  }

  if (ui.readerTab === "notes") {
    const ta = document.getElementById("handwritten-textarea") as HTMLTextAreaElement | null;
    ta?.addEventListener("input", () => {
      ui.noteDirty = true;
      const st = document.getElementById("note-save-status");
      if (st) st.textContent = "有未保存修改";
    });
    document.getElementById("btn-save-note")?.addEventListener("click", () => {
      if (!ta) return;
      void updateHandwrittenNote(p.id, ta.value)
        .then(() => refreshSnapshot())
        .then(() => {
          ui.noteDirty = false;
          showToast("手写笔记已保存至 SQLite（并更新 FTS5 索引）");
          renderReaderView();
        })
        .catch((err) => showToast(formatBackendError(err)));
    });
    document.getElementById("btn-reader-export-one")?.addEventListener("click", () => {
      void openExportModal(`paper:${p.id}`);
    });
    void previewExport([p.id], "Markdown", "GeneratedOnly", true).then((res) => {
      const pre = document.getElementById("reader-generated-pre");
      if (pre) pre.textContent = res.content;
    });
  }

  stage.querySelectorAll<HTMLElement>("[data-jump-page]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const pageNum = Number(btn.dataset.jumpPage || "1");
      ui.readerTab = "pdf";
      pdfViewerState.pageNum = pageNum;
      renderReaderView();
    });
  });

  const pInp = document.getElementById("paper-ai-inp") as HTMLInputElement | null;
  const sendPaperAi = () => {
    const q = pInp?.value.trim() ?? "";
    if (!q) return;
    if (!ui.paperChat[p.id]) ui.paperChat[p.id] = [];
    ui.paperChat[p.id].push({ role: "user", text: q });
    void askAiGrounded(q, [p.id]).then((res) => {
      ui.paperChat[p.id].push({ role: "assistant", text: res.answer });
      renderReaderView();
    });
  };
  pInp?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") sendPaperAi();
  });
  document.getElementById("paper-ai-send")?.addEventListener("click", sendPaperAi);
}

function renderSplitDeskView(): void {
  const stage = document.getElementById("main-stage");
  if (!stage) return;
  const left = getPaper(ui.deskIds[0]);
  const right = getPaper(ui.deskIds[1] ?? ui.deskIds[0]);
  if (!left || !right) return;

  stage.innerHTML = `
    <div class="reader-shell">
      <div class="reader-topbar">
        <div class="reader-topbar-left">
          <button class="btn btn-sm" id="split-back">← 工作台</button>
          <strong>书桌双篇对照</strong>
          <span class="pill pill-plum">${esc(left.id.toUpperCase())} vs ${esc(right.id.toUpperCase())}</span>
        </div>
      </div>
      <div class="split-desk-grid">
        ${[left, right]
          .map(
            (p) => `
          <div class="split-col">
            <div class="reader-subtabs">
              <strong>${esc(p.id.toUpperCase())} · ${esc(p.title_zh)}</strong>
              <span class="mono" style="font-size:11px;color:var(--text-3);">${esc(p.venue)}</span>
            </div>
            <div class="reader-scroll">
              <div class="plan-box"><strong>手写笔记</strong><div style="white-space:pre-wrap;font-size:13px;">${esc(p.handwritten_note || "（暂无）")}</div></div>
              <div class="plan-box" style="margin-top:10px;"><strong>科研证据</strong>
                ${p.evidence.map((e) => `<div><strong>${esc(e.label)}:</strong> <span class="mono">${esc(e.value)}</span> (p.${e.page})</div>`).join("") || "（暂无）"}
              </div>
            </div>
          </div>`,
          )
          .join("")}
      </div>
    </div>`;
  document.getElementById("split-back")?.addEventListener("click", () => setView("field"));
}

function renderConnectorsView(): void {
  const stage = document.getElementById("main-stage");
  if (!stage) return;
  const doc = ui.doctor;

  stage.innerHTML = `
    <div class="page-wrap">
      <div class="page-header">
        <div>
          <div class="page-title">工作区、连接器与导出中心</div>
          <div class="page-subtitle">当前运行于原生 Tauri 2 Typed IPC 模式（零 localhost HTTP 端口暴露）</div>
        </div>
        <button class="btn btn-primary" id="conn-open-export">📤 多格式导出</button>
      </div>
      <div class="cards-2col">
        <section class="card">
          <div class="kv-row">
            <strong>本地 SQLite 工作区与自检</strong>
            <span class="pill ${doc?.integrity_ok ? "pill-sage" : "pill-red"}">${doc?.integrity_ok ? "完整性正常" : "待检查"}</span>
          </div>
          <div class="mono" style="font-size:11.5px;color:var(--text-2);word-break:break-all;">${esc(ui.workspaceDir)}</div>
          <div style="font-size:12px;color:var(--text-2);">
            后端：${esc(doc?.backend ?? "-")} · Schema v${doc?.schema_version ?? "-"} · ${doc?.paper_count ?? 0} 篇 · ${doc?.op_log_count ?? 0} 条日志
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <button class="btn btn-primary btn-sm" id="btn-switch-ws">切换 / 新建工作区目录</button>
            <button class="btn btn-sm" id="btn-run-doctor">运行 rla doctor</button>
          </div>
        </section>

        <section class="card">
          <div class="kv-row"><strong>对齐 Incipit 的多格式导出</strong><span class="pill pill-plum">排他写盘</span></div>
          <div style="font-size:12.5px;color:var(--text-2);">调用 Rust WriteGateway 排他创建 Markdown / 暖纸打印 HTML / BibTeX / CSL JSON，并在写入后回读校验 SHA-256。</div>
          <div><button class="btn btn-primary btn-sm" id="conn-open-export-2">打开导出中心</button></div>
        </section>
      </div>
    </div>`;

  document.getElementById("conn-open-export")?.addEventListener("click", () => {
    void openExportModal("all");
  });
  document.getElementById("conn-open-export-2")?.addEventListener("click", () => {
    void openExportModal("all");
  });
  document.getElementById("btn-run-doctor")?.addEventListener("click", () => {
    void runDoctor()
      .then((d) => {
        ui.doctor = d;
        showToast(`Doctor 通过：Schema v${d.schema_version}，完整性=${d.integrity_ok}`);
        renderConnectorsView();
      })
      .catch((err) => showToast(formatBackendError(err)));
  });
  document.getElementById("btn-switch-ws")?.addEventListener("click", () => {
    void pickWorkspaceDirDialog().then((dir) => {
      if (!dir) return;
      void switchWorkspace(dir)
        .then((snap) => {
          ui.workspaceDir = snap.workspace_dir;
          ui.categories = snap.categories;
          ui.papers = snap.papers;
          ui.opLogs = snap.op_logs;
          ui.doctor = snap.doctor;
          invalidatePdfCache();
          return applySearchFilter();
        })
        .then(() => {
          showToast(`已切换工作区：${ui.workspaceDir}`);
          renderAll();
        })
        .catch((err) => showToast(formatBackendError(err)));
    });
  });
}

function resolveExportPaperIds(): string[] {
  const sc = ui.exportCfg.scope;
  if (sc.startsWith("paper:")) return [sc.slice(6)];
  if (sc === "tray") return [...ui.trayIds];
  if (sc === "selected") return [...ui.selectedIds];
  return ui.papers.map((p) => p.id);
}

function extForFormat(fmt: ExportFormat): string {
  if (fmt === "Markdown") return "md";
  if (fmt === "PrintHtml") return "html";
  if (fmt === "Bibtex") return "bib";
  return "json";
}

async function openExportModal(scope?: string): Promise<void> {
  if (scope) ui.exportCfg.scope = scope;
  await refreshExportModal();
}

async function refreshExportModal(): Promise<void> {
  const ids = resolveExportPaperIds();
  const prev = await previewExport(
    ids,
    ui.exportCfg.format,
    ui.exportCfg.ownership,
    ui.exportCfg.obsidianLinks,
  );
  ui.exportCfg.previewText = prev.content;
  ui.exportCfg.previewSha = prev.receipt.sha256_hex;
  ui.exportCfg.previewBytes = prev.receipt.byte_len;

  const body = `
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
      <div>
        <label style="font-size:11.5px;color:var(--text-2);display:block;margin-bottom:4px;">导出范围 (${ids.length} 篇)</label>
        <select class="field-select" id="exp-scope">
          <option value="all" ${ui.exportCfg.scope === "all" ? "selected" : ""}>全部文献 (${ui.papers.length})</option>
          <option value="paper:${esc(ui.activePaperId)}" ${ui.exportCfg.scope.startsWith("paper:") ? "selected" : ""}>当前文献 (${esc(ui.activePaperId.toUpperCase())})</option>
          <option value="tray" ${ui.exportCfg.scope === "tray" ? "selected" : ""}>AI 托盘 (${ui.trayIds.length})</option>
          ${ui.exportCfg.scope === "selected" ? `<option value="selected" selected>列表已勾选 (${ui.selectedIds.length})</option>` : ""}
        </select>
      </div>
      <div>
        <label style="font-size:11.5px;color:var(--text-2);display:block;margin-bottom:4px;">格式</label>
        <select class="field-select" id="exp-format">
          <option value="Markdown" ${ui.exportCfg.format === "Markdown" ? "selected" : ""}>Markdown (.md)</option>
          <option value="PrintHtml" ${ui.exportCfg.format === "PrintHtml" ? "selected" : ""}>暖纸打印 HTML (.html)</option>
          <option value="Bibtex" ${ui.exportCfg.format === "Bibtex" ? "selected" : ""}>BibTeX (.bib)</option>
          <option value="CslJson" ${ui.exportCfg.format === "CslJson" ? "selected" : ""}>CSL JSON (.json)</option>
        </select>
      </div>
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
      <div>
        <label style="font-size:11.5px;color:var(--text-2);display:block;margin-bottom:4px;">所有权模式</label>
        <select class="field-select" id="exp-own">
          <option value="Merged" ${ui.exportCfg.ownership === "Merged" ? "selected" : ""}>合并：手写置顶 + RLA 证据</option>
          <option value="HandwrittenOnly" ${ui.exportCfg.ownership === "HandwrittenOnly" ? "selected" : ""}>仅手写笔记</option>
          <option value="GeneratedOnly" ${ui.exportCfg.ownership === "GeneratedOnly" ? "selected" : ""}>仅 RLA 派生证据</option>
        </select>
      </div>
      <div style="display:flex;align-items:flex-end;padding-bottom:6px;font-size:12px;">
        <label><input type="checkbox" id="exp-links" ${ui.exportCfg.obsidianLinks ? "checked" : ""} /> Obsidian [[双链]]</label>
      </div>
    </div>
    <div class="kv-row" style="font-size:11.5px;color:var(--text-3);">
      <span class="mono">SHA-256: ${esc(ui.exportCfg.previewSha.slice(0, 24))}...</span>
      <span class="mono">${ui.exportCfg.previewBytes} B</span>
    </div>
    <pre class="generated-pre" style="max-height:220px;">${esc(ui.exportCfg.previewText.slice(0, 2400))}</pre>`;

  const foot = `<button class="btn" id="exp-close">关闭</button><button class="btn btn-primary" id="exp-save">选择保存位置并排他导出</button>`;
  openModal("导出笔记（Rust WriteGateway 排他落盘）", body, foot, true);

  document.getElementById("exp-scope")?.addEventListener("change", (e) => {
    ui.exportCfg.scope = (e.target as HTMLSelectElement).value;
    void refreshExportModal();
  });
  document.getElementById("exp-format")?.addEventListener("change", (e) => {
    ui.exportCfg.format = (e.target as HTMLSelectElement).value as ExportFormat;
    void refreshExportModal();
  });
  document.getElementById("exp-own")?.addEventListener("change", (e) => {
    ui.exportCfg.ownership = (e.target as HTMLSelectElement).value as ExportOwnership;
    void refreshExportModal();
  });
  document.getElementById("exp-links")?.addEventListener("change", (e) => {
    ui.exportCfg.obsidianLinks = (e.target as HTMLInputElement).checked;
    void refreshExportModal();
  });
  document.getElementById("exp-close")?.addEventListener("click", closeModal);
  document.getElementById("exp-save")?.addEventListener("click", () => {
    const ext = extForFormat(ui.exportCfg.format);
    void pickSaveExportDialog(`rla-export-${ids.length}.${ext}`, ext).then((outPath) => {
      if (!outPath) return;
      void exportNotesToFile(
        ids,
        ui.exportCfg.format,
        ui.exportCfg.ownership,
        ui.exportCfg.obsidianLinks,
        outPath,
      )
        .then((rcpt) => {
          closeModal();
          showToast(`已导出 ${rcpt.byte_len} 字节并核验 SHA-256 (${rcpt.sha256_hex.slice(0, 8)})`);
        })
        .catch((err) => showToast(formatBackendError(err)));
    });
  });
}

function openHistoryModal(): void {
  const body = ui.opLogs.length
    ? ui.opLogs
        .map(
          (log) => `
      <div class="plan-box">
        <div class="kv-row">
          <strong>${esc(log.title)}</strong>
          <span class="pill ${log.status === "Undone" ? "" : "pill-sage"}">${log.status === "Undone" ? "已撤销" : "✓ 已生效"}</span>
        </div>
        <div class="mono" style="font-size:11px;color:var(--text-3);">${esc(log.op_id)} · ${esc(log.created_at_utc)}</div>
        <details><summary style="font-size:11.5px;color:var(--text-3);cursor:pointer;">SHA-256 与 Diff</summary><div class="proposal-details">${esc(log.plan_digest_hex)}\n${esc(log.diff_preview)}</div></details>
        ${
          log.status === "Applied" && log.snapshot_id
            ? `<div style="display:flex;justify-content:flex-end;"><button class="btn btn-sm btn-danger" data-undo="${esc(log.op_id)}">一键撤销</button></div>`
            : ""
        }
      </div>`,
        )
        .join("")
    : `<div style="text-align:center;color:var(--text-3);padding:20px;">暂无网关写入记录。</div>`;

  openModal("操作历史与一键撤销（SQLite op_log）", body, `<button class="btn btn-primary" id="hist-close">关闭</button>`);
  document.getElementById("hist-close")?.addEventListener("click", closeModal);
  document.getElementById("modal-body")?.querySelectorAll<HTMLElement>("[data-undo]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const opId = btn.dataset.undo;
      if (opId) {
        closeModal();
        void handleUndo(opId);
      }
    });
  });
}

function openModal(title: string, bodyHtml: string, footHtml: string, wide = false): void {
  const t = document.getElementById("modal-title");
  const b = document.getElementById("modal-body");
  const f = document.getElementById("modal-foot");
  const c = document.getElementById("modal-card");
  if (t) t.textContent = title;
  if (b) b.innerHTML = bodyHtml;
  if (f) f.innerHTML = footHtml;
  if (c) c.classList.toggle("wide", wide);
  document.getElementById("modal-backdrop")?.classList.add("open");
}

function closeModal(): void {
  document.getElementById("modal-backdrop")?.classList.remove("open");
}

function getCommands(): Array<{ title: string; hint: string; run: () => void }> {
  const cmds: Array<{ title: string; hint: string; run: () => void }> = [
    { title: "前往：工作台 (Field)", hint: "视图", run: () => setView("field") },
    { title: "前往：全局 AI 助手", hint: "分类/问答", run: () => setView("ai") },
    { title: "操作：导出笔记 (MD/HTML/BibTeX)", hint: "导出", run: () => void openExportModal("all") },
    { title: "操作：操作历史与撤销", hint: `${ui.opLogs.length} 条`, run: () => openHistoryModal() },
    { title: "前往：工作区与诊断", hint: "Doctor", run: () => setView("connectors") },
    {
      title: "操作：切换 暖纸 / 暗夜 主题",
      hint: ui.theme,
      run: () => {
        ui.theme = ui.theme === "light" ? "dark" : "light";
        document.documentElement.setAttribute("data-theme", ui.theme);
      },
    },
  ];
  ui.papers.forEach((p) => {
    cmds.push({
      title: `阅读：${p.id.toUpperCase()} · ${p.title_zh}`,
      hint: p.venue,
      run: () => setView("reader", p.id),
    });
  });
  return cmds;
}

let activeCmds: Array<{ title: string; hint: string; run: () => void }> = [];

function renderCmdList(): void {
  const inp = document.getElementById("cmd-input") as HTMLInputElement | null;
  const list = document.getElementById("cmd-list");
  if (!list) return;
  const q = (inp?.value ?? "").trim().toLowerCase();
  activeCmds = getCommands()
    .filter((c) => !q || c.title.toLowerCase().includes(q) || c.hint.toLowerCase().includes(q))
    .slice(0, 12);
  if (ui.cmdIndex >= activeCmds.length) ui.cmdIndex = 0;
  list.innerHTML = activeCmds
    .map(
      (c, i) =>
        `<div class="cmd-item ${i === ui.cmdIndex ? "selected" : ""}" data-cmd="${i}"><span>${esc(c.title)}</span><span class="pill mono">${esc(c.hint)}</span></div>`,
    )
    .join("");
  list.querySelectorAll<HTMLElement>("[data-cmd]").forEach((el) => {
    el.addEventListener("click", () => {
      const idx = Number(el.dataset.cmd ?? "0");
      document.getElementById("cmd-backdrop")?.classList.remove("open");
      activeCmds[idx]?.run();
    });
  });
}

function openCmdPalette(): void {
  ui.cmdIndex = 0;
  document.getElementById("cmd-backdrop")?.classList.add("open");
  const inp = document.getElementById("cmd-input") as HTMLInputElement | null;
  if (inp) {
    inp.value = "";
    inp.focus();
  }
  renderCmdList();
}

function renderAll(): void {
  renderChrome();
  if (ui.view === "field") renderFieldView();
  else if (ui.view === "ai") renderAiView();
  else if (ui.view === "list") renderListView();
  else if (ui.view === "reader") renderReaderView();
  else if (ui.view === "split") renderSplitDeskView();
  else if (ui.view === "connectors") renderConnectorsView();
}

function bindStaticChrome(): void {
  document.getElementById("nav-field")?.addEventListener("click", () => setView("field"));
  document.getElementById("nav-ai")?.addEventListener("click", () => setView("ai"));
  document.getElementById("nav-list")?.addEventListener("click", () => setView("list"));
  document.getElementById("nav-connectors")?.addEventListener("click", () => setView("connectors"));
  document.getElementById("btn-history")?.addEventListener("click", openHistoryModal);
  document.getElementById("btn-cmd")?.addEventListener("click", openCmdPalette);
  document.getElementById("btn-theme")?.addEventListener("click", () => {
    ui.theme = ui.theme === "light" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", ui.theme);
  });
  document.getElementById("starred-edge-tab")?.addEventListener("click", () => {
    ui.starredOnly = !ui.starredOnly;
    void applySearchFilter().then(renderAll);
  });
  document.getElementById("handle-desk")?.addEventListener("click", () => {
    if (ui.drawerOpen && ui.drawerTab === "desk") ui.drawerOpen = false;
    else {
      ui.drawerTab = "desk";
      ui.drawerOpen = true;
    }
    renderChrome();
  });
  document.getElementById("handle-tray")?.addEventListener("click", () => {
    if (ui.drawerOpen && ui.drawerTab === "tray") ui.drawerOpen = false;
    else {
      ui.drawerTab = "tray";
      ui.drawerOpen = true;
    }
    renderChrome();
  });
  document.getElementById("dtab-desk")?.addEventListener("click", () => {
    ui.drawerTab = "desk";
    renderChrome();
  });
  document.getElementById("dtab-tray")?.addEventListener("click", () => {
    ui.drawerTab = "tray";
    renderChrome();
  });
  document.getElementById("drawer-pin-btn")?.addEventListener("click", () => {
    ui.drawerPinned = !ui.drawerPinned;
    renderChrome();
  });
  document.getElementById("drawer-close-btn")?.addEventListener("click", () => {
    ui.drawerOpen = false;
    ui.drawerPinned = false;
    renderChrome();
  });
  document.getElementById("modal-close-btn")?.addEventListener("click", closeModal);
  document.getElementById("modal-backdrop")?.addEventListener("click", (e) => {
    if (e.target === e.currentTarget) closeModal();
  });
  document.getElementById("cmd-backdrop")?.addEventListener("click", (e) => {
    if (e.target === e.currentTarget) {
      document.getElementById("cmd-backdrop")?.classList.remove("open");
    }
  });
  document.getElementById("cmd-input")?.addEventListener("input", renderCmdList);

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      const bd = document.getElementById("cmd-backdrop");
      if (bd?.classList.contains("open")) bd.classList.remove("open");
      else openCmdPalette();
      return;
    }
    if (document.getElementById("cmd-backdrop")?.classList.contains("open")) {
      if (e.key === "Escape") document.getElementById("cmd-backdrop")?.classList.remove("open");
      else if (e.key === "ArrowDown") {
        e.preventDefault();
        ui.cmdIndex = Math.min(activeCmds.length - 1, ui.cmdIndex + 1);
        renderCmdList();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        ui.cmdIndex = Math.max(0, ui.cmdIndex - 1);
        renderCmdList();
      } else if (e.key === "Enter") {
        e.preventDefault();
        document.getElementById("cmd-backdrop")?.classList.remove("open");
        activeCmds[ui.cmdIndex]?.run();
      }
      return;
    }
    if (e.key === "Escape") closeModal();
  });
}

async function bootstrap(): Promise<void> {
  bindStaticChrome();
  try {
    await refreshSnapshot();
    renderAll();
  } catch (err) {
    const stage = document.getElementById("main-stage");
    if (stage) {
      stage.innerHTML = `<div class="page-wrap"><div class="card"><strong>无法加载 RLA 本地核心</strong><div>${esc(formatBackendError(err))}</div></div></div>`;
    }
  }
}

void bootstrap();
