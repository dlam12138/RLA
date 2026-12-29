import type {
  AcpAdapterInstallResultDto,
  AcpAdapterStatusDto,
  AcpAnswerDto,
  AcpConfigOptionDto,
  AcpProbeResultDto,
  AcpSessionStatusDto,
  AcpStreamEventDto,
  AiAnswer,
  AiInboxPlanDto,
  AppPreferences,
  Category,
  CustomMediaMeta,
  DiagnosticEntryDto,
  DiagnosticExportReceiptDto,
  DiagnosticSummaryDto,
  DoctorStorageStatus,
  ExecutionReceipt,
  ExportFormat,
  ExportOwnership,
  ExportPreview,
  ExportReceipt,
  ExternalPaperDto,
  ExternalSearchResultDto,
  OnlineMetadataEnrichResultDto,
  OpLogEntry,
  Paper,
  PaperMetadataPatch,
  PdfHighlight,
  Proposal,
  ReadingActivityEntry,
  ReadingStatus,
  RemoteModelsResultDto,
  SavedSecretsDto,
  ScienceSkillsInstallResultDto,
  ScienceSkillsStatusDto,
  SecretSlotReceiptDto,
  SidecarInstallProgressDto,
  SidecarInstallResultDto,
  TranslatePaperResultDto,
  TranslationProgressDto,
  TranslatorServiceProbeDto,
  TranslatorSidecarProbeDto,
  WorkspaceSnapshot,
  ZoteroImportReceiptDto,
  ZoteroImportRequestDto,
  ZoteroPreviewDto,
  ZoteroProbeDto,
} from "./ipc";

export function isBrowserFallbackMode(): boolean {
  return typeof window !== "undefined" && !("__TAURI_INTERNALS__" in window);
}

const DEFAULT_PREFS: AppPreferences = {
  theme: "light",
  follow_system_theme: false,
  visual_theme: "ascii-grass",
  bg_motion: 0.22,
  latin_font: "Source Serif 4",
  cjk_font: "Noto Serif SC",
  ui_size: 14,
  read_leading: 1.75,
  pangu_spacing: true,
  pdf_warm_paper_in_dark: false,
  custom_theme: {
    media_type: "gradient",
    media_hash: null,
    media_name: "",
    gradient_preset: "blueleak",
    filter_mode: "veil",
    grain: 18,
    blur_px: 0,
    veil_opacity: 14,
    accent_hex: "#18688c",
    detected_luma: null,
    persisted_local: false,
  },
  agent_config: {
    mode: "gateway",
    gateway_kind: "auto",
    gateway_protocol: "openai",
    gateway_base_url: "http://127.0.0.1:3425/v1",
    gateway_model: "gpt-4.1-mini",
    triage_model: "",
    acp_agent: "dsh",
    acp_command: "dsh --profile acp",
    acp_model: "claude-sonnet-4-5",
    local_engine: "ollama",
    local_endpoint_url: "http://127.0.0.1:11434",
    local_model: "qwen2.5:14b",
    custom_protocol: "openai",
    custom_base_url: "https://api.openai.com/v1",
    custom_model: "gpt-4.1-mini",
    thinking_effort: 2,
    approval_mode: "propose",
    anti_fragment: true,
    mcp_server_enabled: true,
    min_cluster: 3,
    max_categories: 2,
    intelligent_ui_enabled: false,
    science_skills_enabled: false,
    enabled_science_skill_groups: ["literature"],
    enabled_science_skills: [],
    share_pdf_text_in_reading_ai: true,
  },
  translator_config: {
    enabled: true,
    service: "ollama",
    output_layout: "mono",
    sidecar_mode: "builtin-sidecar-r4",
    custom_cli_path: "",
    auto_detect_sibling: true,
    ollama_url: "http://127.0.0.1:11434",
    ollama_model: "qwen2.5:14b",
    deepseek_url: "https://api.deepseek.com/v1",
    deepseek_model: "deepseek-flash",
    openai_url: "https://api.openai.com/v1",
    openai_model: "gpt-4.1-mini",
    deepl_tier: "free",
    skip_auto_glossary: true,
    deepseek_disable_thinking: true,
    acp_bridge_agent: "inherit",
    acp_bridge_command: "",
    acp_bridge_model: "",
    acp_bridge_qps: 1,
  },
  zotero_enabled: false,
  zotero_port: "23119",
  auto_jasminum: true,
  obsidian_vault: "",
  onboarding_done: false,
  diagnostic_session_logging: true,
  check_updates_on_startup: true,
  close_to_tray: false,
};

let mockScienceSkillsInstalled = false;

const mockAcpState: {
  active: boolean;
  reusedOnce: boolean;
  command: string;
  session_id: string;
  turn_count: number;
  cancel_requested: boolean;
  installedManaged: Record<string, boolean>;
  config_options: AcpConfigOptionDto[];
} = {
  active: false,
  reusedOnce: false,
  command: "dsh --profile acp",
  session_id: "preview-sess-1",
  turn_count: 0,
  cancel_requested: false,
  installedManaged: { dsh: true, claude: false, codex: false },
  config_options: [
    {
      id: "model",
      name: "Model",
      category: "model",
      current_value: "deepseek-flash",
      options: [
        { value: "deepseek-flash", name: "DeepSeek-V4.1-Flash", description: "1M" },
        { value: "deepseek-v4-pro", name: "DeepSeek-V4-Pro", description: "Reasoning" },
        { value: "claude-sonnet-4-5", name: "Claude Sonnet 4.5", description: "200K" },
      ],
    },
    {
      id: "reasoning_effort",
      name: "Reasoning effort",
      category: "thought_level",
      current_value: "high",
      options: [
        { value: "off", name: "Off", description: "" },
        { value: "low", name: "Low", description: "" },
        { value: "high", name: "High", description: "" },
        { value: "max", name: "Max", description: "" },
      ],
    },
    {
      id: "mode",
      name: "Mode",
      category: "mode",
      current_value: "plan",
      options: [
        { value: "plan", name: "Plan Mode", description: "" },
        { value: "default", name: "Ask Before Edits", description: "" },
      ],
    },
  ],
};

function emitPreviewAcpStream(ev: AcpStreamEventDto): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent<AcpStreamEventDto>("rla-acp-stream", { detail: ev }));
}

function buildPreviewAdapterStatuses(): AcpAdapterStatusDto[] {
  const specs = [
    { id: "dsh", label: "DSH", pkg: "@deepseek-ai/dsh", cmd: "dsh --profile acp", sys: "dsh.cmd" },
    { id: "claude", label: "Claude Code", pkg: "@agentclientprotocol/claude-agent-acp", cmd: "npx -y @agentclientprotocol/claude-agent-acp", sys: null },
    { id: "codex", label: "Codex CLI", pkg: "@agentclientprotocol/codex-acp", cmd: "npx -y @agentclientprotocol/codex-acp", sys: null },
    { id: "gemini", label: "Gemini CLI", pkg: "@google/gemini-cli", cmd: "gemini --experimental-acp", sys: null },
  ];
  return specs.map((sp) => {
    const managed = Boolean(mockAcpState.installedManaged[sp.id]);
    return {
      id: sp.id,
      label: sp.label,
      package_name: sp.pkg,
      preset_command: sp.cmd,
      installed_managed: managed,
      installed_version: managed ? "preview-1.0" : null,
      managed_path: managed ? `browser-preview://acp-adapters/${sp.id}/${sp.id}` : null,
      system_path: sp.sys,
      host_cli_available: true,
      npm_available: true,
      status_text: managed
        ? "已托管到应用（预览模式，直连本地入口）"
        : "未安装托管包（可一键安装到应用，告别 npx 拉包）",
    };
  });
}

function buildPreviewAcpSessionStatus(): AcpSessionStatusDto {
  const modelOpt = mockAcpState.config_options.find((c) => c.id === "model");
  return {
    active: mockAcpState.active,
    command: mockAcpState.command,
    resolved_path: mockAcpState.active ? "browser-preview://acp" : null,
    workspace_dir: memStore.workspaceDir,
    session_id: mockAcpState.active ? mockAcpState.session_id : null,
    agent_name: mockAcpState.active ? "preview-acp" : "",
    agent_version: mockAcpState.active ? "0.1.0" : "",
    protocol_version: mockAcpState.active ? 1 : null,
    turn_count: mockAcpState.turn_count,
    supports_close: true,
    models: (modelOpt?.options ?? []).map((o) => ({
      id: o.value,
      name: o.name,
      description: o.description,
    })),
    current_model_id: modelOpt?.current_value ?? null,
    config_options: structuredClone(mockAcpState.config_options),
  };
}

const mockSecretsStore: Record<string, string> = {};
let mockSidecarCancelled = false;
let mockTranslationCancelled = false;

function emitPreviewTranslationProgress(ev: TranslationProgressDto): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent<TranslationProgressDto>("rla-translation-progress", { detail: ev }));
}

function emitPreviewSidecarProgress(ev: SidecarInstallProgressDto): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent<SidecarInstallProgressDto>("rla-sidecar-progress", { detail: ev }));
}

const mockSessionDiag = {
  session_id: "sess-browser-preview",
  started_at_utc: new Date().toISOString(),
  seq: 4,
  entries: [
    {
      seq: 1,
      timestamp_utc: new Date().toISOString(),
      level: "info",
      module: "app",
      message: "工作台会话初始化完成（浏览器预览）",
      detail: "",
    },
    {
      seq: 2,
      timestamp_utc: new Date().toISOString(),
      level: "info",
      module: "storage",
      message: "SQLite Schema v2 就绪",
      detail: "",
    },
    {
      seq: 3,
      timestamp_utc: new Date().toISOString(),
      level: "info",
      module: "translator",
      message: "Sidecar 状态探测就绪",
      detail: "",
    },
  ] as DiagnosticEntryDto[],
};

function createDemoPdfBytes(variant: "original" | "translated" = "original"): ArrayBuffer {
  const page1Stream =
    variant === "translated"
      ? "BT\n/F1 17 Tf\n54 756 Td\n(RLA Bilingual Sidecar PDF Preview - Page 1/2) Tj\n0 -26 Td\n/F1 11 Tf\n(Shuangyu DuiZhao Shuanglan Yulan - Translated Layout Edition) Tj\n0 -18 Td\n(Dynamic axial *OH binding raises Ni dz2 orbital and cuts *COOH barrier by 0.34 eV.) Tj\nET\n"
      : "BT\n/F1 17 Tf\n54 756 Td\n(RLA Demo Sample PDF - Real Reader Verification | Page 1/2) Tj\n0 -26 Td\n/F1 11 Tf\n(Dynamic Axial Ligand Switching on Atomically Dispersed Ni-N4 Sites) Tj\n0 -18 Td\n(Selectable TextLayer enables 4-color highlights and anchored notes across pages.) Tj\nET\n";
  const page2Stream =
    variant === "translated"
      ? "BT\n/F1 11 Tf\n54 756 Td\n(RLA Bilingual Sidecar PDF Preview | Page 2/2) Tj\n0 -22 Td\n(In 0.5 M KHCO3 H-cell tests: 98.4% FE_CO at -0.68 V vs RHE, stable 120 h.) Tj\n0 -18 Td\n(VASP 6.4.2 PBE-D3 with VASPsol implicit solvation and 3 explicit water molecules.) Tj\nET\n"
      : "BT\n/F1 11 Tf\n54 756 Td\n(RLA Demo Sample PDF - Performance & DFT Section | Page 2/2) Tj\n0 -22 Td\n(Electrocatalytic j_CO reaches 142 mA cm^-2 with 570 mV overpotential over 120 h.) Tj\n0 -18 Td\n(DFT calculations used VASP 6.4.2, PAW-PBE-D3, and hybrid VASPsol solvation.) Tj\nET\n";

  const objs = [
    "1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
    "2 0 obj\n<< /Type /Pages /Kids [3 0 R 6 0 R] /Count 2 >>\nendobj\n",
    "3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
    "4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    `5 0 obj\n<< /Length ${page1Stream.length} >>\nstream\n${page1Stream}endstream\nendobj\n`,
    "6 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 7 0 R >>\nendobj\n",
    `7 0 obj\n<< /Length ${page2Stream.length} >>\nstream\n${page2Stream}endstream\nendobj\n`,
  ];
  let pdf = "%PDF-1.4\n";
  const offsets: number[] = [0];
  for (const obj of objs) {
    offsets.push(pdf.length);
    pdf += obj;
  }
  const xrefPos = pdf.length;
  pdf += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n`;
  for (let i = 1; i < offsets.length; i++) {
    pdf += `${String(offsets[i]).padStart(10, "0")} 00000 n \n`;
  }
  pdf += `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xrefPos}\n%%EOF\n`;
  return new TextEncoder().encode(pdf).buffer;
}

const INBOX_CATEGORY: Category = {
  id: "inbox",
  name: "待整理",
  parent_id: null,
  inclusion_rule: "新导入或待初筛文献。",
  exemplars: [],
};

const DEMO_CATEGORIES: Category[] = [
  { id: "inbox", name: "待整理", parent_id: null, inclusion_rule: "新导入或待初筛文献。", exemplars: [] },
  { id: "sac", name: "单原子催化 · SAC", parent_id: null, inclusion_rule: "M-N-C 与单原子电催化体系。", exemplars: ["p01", "p07"] },
  { id: "sac-co2", name: "Ni/Fe-N-C 电还原", parent_id: "sac", inclusion_rule: "轴向配体调控与 CO2 还原。", exemplars: ["p01"] },
  { id: "dft", name: "DFT 理论计算", parent_id: null, inclusion_rule: "反应能垒、溶剂化与 AIMD。", exemplars: ["p02", "p03"] },
  { id: "dft-aimd", name: "恒电位 AIMD 与 MLIP", parent_id: "dft", inclusion_rule: "显式水层动力学与机器学习势。", exemplars: ["p02"] },
  { id: "interface", name: "电催化界面机理", parent_id: null, inclusion_rule: "双电层与原位谱学动力学。", exemplars: ["p04"] },
];

function makeInitialPapers(): Paper[] {
  return [
    {
      id: "p01",
      title: "Dynamic Axial Ligand Switching on Atomically Dispersed Ni-N4 Sites",
      title_zh: "原子分散 Ni-N4 位点动态轴向配体切换调控 CO2 电还原选择性",
      authors: "L. Chen, Y. Wang*",
      venue: "Nat. Catal.",
      year: 2026,
      doi: "10.1038/s41929-026-01482-w",
      categories: ["sac", "sac-co2", "dft"],
      tags: ["Ni-N4", "CO2RR", "PBE-D3"],
      reading: "DeepRead",
      reading_confirmed_at: "2026-12-12T10:00:00Z",
      starred: true,
      in_reading: true,
      in_deep_read: true,
      pdf_path: "pdfs/p01-sample.pdf",
      translated_pdf_path: null,
      abstract_text: "动态轴向 *OH 配位抬高 Ni dz2 轨道能级，将 *COOH 生成能垒降至 0.34 eV。",
      keywords: ["Ni-N4", "轴向配体", "CO2RR"],
      handwritten_note: "核心启发：轴向 *OH 配位抬高 d_z2 轨道，降低 *COOH 势垒。",
      evidence: [{ id: "e1", label: "FE_CO & 能垒", value: "98.4% @ -0.68 V vs. RHE (0.34 eV)", page: 1, verified_by_human: true }],
    },
    {
      id: "p02",
      title: "Explicit Water-Layer Dynamics Modulate PCET on Cu(100)",
      title_zh: "Cu(100) 表面显式水层动力学调控质子耦合电子转移",
      authors: "R. K. Patel, J. Liu*",
      venue: "J. Am. Chem. Soc.",
      year: 2026,
      doi: "10.1021/jacs.6c04129",
      categories: ["dft", "dft-aimd", "interface"],
      tags: ["AIMD", "Cu(100)"],
      reading: "Read",
      reading_confirmed_at: "2026-12-12T10:00:00Z",
      starred: true,
      in_reading: true,
      in_deep_read: false,
      pdf_path: null,
      translated_pdf_path: null,
      abstract_text: "通过 48 水分子层 18 ps 恒电位 AIMD 模拟界面氢键重构对 *OCCO 二聚能垒的影响。",
      keywords: ["AIMD", "PCET", "Cu(100)"],
      handwritten_note: "注意 RPBE-D3 与组内 PBE-D3 基准的参考态差异。",
      evidence: [{ id: "e1", label: "AIMD 二聚能垒", value: "*OCCO 势垒 0.41 eV", page: 1, verified_by_human: true }],
    },
    {
      id: "p03",
      title: "Benchmarking Implicit vs. Hybrid Solvation for Electrocatalysis",
      title_zh: "电催化巨正则吸附能计算中隐式与混合溶剂化模型基准评测",
      authors: "T. Lindqvist, A. Novak*",
      venue: "J. Chem. Theory Comput.",
      year: 2026,
      doi: "10.1021/acs.jctc.6c00918",
      categories: ["dft"],
      tags: ["VASPsol", "溶剂化基准"],
      reading: "DeepRead",
      reading_confirmed_at: "2026-12-12T10:00:00Z",
      starred: false,
      in_reading: false,
      in_deep_read: true,
      pdf_path: null,
      translated_pdf_path: null,
      abstract_text: "对比纯隐式 VASPsol 与 +3 H2O 混合溶剂化对 *OH/*COOH 吸附能的系统偏差。",
      keywords: ["VASPsol", "混合溶剂化"],
      handwritten_note: "涉及 *OH / *COOH 固定补 3 个显式氢键水。",
      evidence: [],
    },
    {
      id: "p04",
      title: "Operando Raman Fingerprints of Carbonate Equilibrium Near Fe-N-C",
      title_zh: "Fe-N-C 阴极附近碳酸盐平衡的原位表面增强拉曼指纹",
      authors: "W. Zhou, K. Tan*",
      venue: "ACS Catal.",
      year: 2026,
      doi: "10.1021/acscatal.6c02711",
      categories: ["interface", "sac"],
      tags: ["原位Raman", "局部pH"],
      reading: "Read",
      reading_confirmed_at: "2026-12-12T10:00:00Z",
      starred: false,
      in_reading: false,
      in_deep_read: false,
      pdf_path: null,
      translated_pdf_path: null,
      abstract_text: "量化 Fe-N-C 催化界面碳酸氢根/碳酸根局域转化与局部 pH 演化。",
      keywords: [],
      handwritten_note: "",
      evidence: [],
    },
    {
      id: "p05",
      title: "Coordination Microenvironment of Dual-Atom Fe-Co Sites for Acidic ORR",
      title_zh: "双原子 Fe-Co 位点配位微环境工程提升酸性氧还原性能",
      authors: "Y. Sun, C. Li*",
      venue: "Angew. Chem. Int. Ed.",
      year: 2026,
      doi: "10.1002/anie.202611043",
      categories: ["inbox"],
      tags: ["Fe-Co双原子", "ORR", "待分类"],
      reading: "Unread",
      reading_confirmed_at: null,
      starred: false,
      in_reading: false,
      in_deep_read: false,
      pdf_path: null,
      translated_pdf_path: null,
      abstract_text: "构建邻位 Fe-Co 双核氮配位中心优化 *OOH 解离与稳定性。",
      keywords: [],
      handwritten_note: "",
      evidence: [],
    },
    {
      id: "p06",
      title: "Machine-Learning Interatomic Potentials for Aqueous Electrochemical Interfaces",
      title_zh: "机器学习原子间势用于水溶液电化学界面的常见陷阱与验证标准",
      authors: "E. Gomez, B. Choi*",
      venue: "Chem. Sci.",
      year: 2026,
      doi: "10.1039/d6sc01920a",
      categories: ["inbox"],
      tags: ["MLIP", "待分类"],
      reading: "Unread",
      reading_confirmed_at: null,
      starred: true,
      in_reading: false,
      in_deep_read: false,
      pdf_path: null,
      translated_pdf_path: null,
      abstract_text: "分析长程静电截断、电荷转移与质子跳跃对水溶液 MLIP 的影响。",
      keywords: [],
      handwritten_note: "",
      evidence: [],
    },
    {
      id: "p07",
      title: "Degradation Pathways of Zn-N4 Single-Atom Catalysts in High-Current MEA",
      title_zh: "高电流密度膜电极工况下 Zn-N4 单原子催化剂的失活路径",
      authors: "Q. Lin, F. Weber*",
      venue: "Energy Environ. Sci.",
      year: 2025,
      doi: "10.1039/d5ee04401k",
      categories: ["sac", "interface"],
      tags: ["Zn-N4", "MEA"],
      reading: "Read",
      reading_confirmed_at: "2026-12-12T10:00:00Z",
      starred: false,
      in_reading: false,
      in_deep_read: false,
      pdf_path: null,
      translated_pdf_path: null,
      abstract_text: "追踪高电流 MEA 工况下 Zn-N4 脱金属与基底碳腐蚀机制。",
      keywords: [],
      handwritten_note: "",
      evidence: [],
    },
    {
      id: "p08",
      title: "Standardized Reporting Checklist for DFT Reaction Pathways",
      title_zh: "非均相电催化 DFT 反应路径计算的标准化报告核对清单",
      authors: "H. Kim, N. Brooks*",
      venue: "ACS Energy Lett.",
      year: 2026,
      doi: "10.1021/acsenergylett.6c00315",
      categories: ["inbox"],
      tags: ["DFT核对清单", "待分类"],
      reading: "Unread",
      reading_confirmed_at: null,
      starred: false,
      in_reading: false,
      in_deep_read: false,
      pdf_path: null,
      translated_pdf_path: null,
      abstract_text: "提出电催化自由能、零点能与参考电位统一报告格式。",
      keywords: [],
      handwritten_note: "",
      evidence: [],
    },
  ];
}

function makeSeedActivity(): ReadingActivityEntry[] {
  const out: ReadingActivityEntry[] = [];
  const today = new Date();
  const sample = [
    [0, 36, ["p01"], 2],
    [1, 24, ["p02"], 1],
    [2, 45, ["p01"], 2],
    [4, 20, ["p03"], 1],
    [7, 38, ["p02"], 1],
    [11, 30, ["p04"], 0],
  ] as const;
  for (const [daysAgo, mins, pids, ann] of sample) {
    const d = new Date(today);
    d.setDate(today.getDate() - daysAgo);
    const ymd = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    out.push({ date_ymd: ymd, minutes: mins, paper_ids: [...pids], annotations: ann });
  }
  return out;
}

const DEFAULT_FALLBACK_WORKSPACE = "C:\\Users\\Demo\\Documents\\RLA";

function sanitizeFallbackSubfolder(raw: string): string {
  const cleaned = raw
    .trim()
    .replace(/[<>:"/\\|?*\x00-\x1f]/g, "")
    .replace(/^[.\s]+|[.\s]+$/g, "");
  return !cleaned || cleaned === "." || cleaned === ".." ? "RLA" : cleaned;
}

function resolveFallbackWorkspaceTarget(
  dir: string,
  createSubfolder = true,
  subfolderName = "RLA",
): string {
  const trimmed = dir.trim().replace(/[\\/]+$/, "");
  if (!trimmed || !createSubfolder) return trimmed || DEFAULT_FALLBACK_WORKSPACE;
  const folder = sanitizeFallbackSubfolder(subfolderName);
  const parts = trimmed.split(/[\\/]/).filter(Boolean);
  const last = parts[parts.length - 1] ?? "";
  if (last.toLowerCase() === folder.toLowerCase()) return trimmed;
  const sep = trimmed.includes("/") && !trimmed.includes("\\") ? "/" : "\\";
  return `${trimmed}${sep}${folder}`;
}

const memStore: {
  workspaceDir: string;
  categories: Category[];
  papers: Paper[];
  highlights: PdfHighlight[];
  activity: ReadingActivityEntry[];
  preferences: AppPreferences;
  opLogs: OpLogEntry[];
  snapshots: Map<string, { categories: Category[]; papers: Paper[] }>;
  uiSessionSnapshot: Record<string, unknown> | null;
} = {
  workspaceDir: DEFAULT_FALLBACK_WORKSPACE,
  categories: [structuredClone(INBOX_CATEGORY)],
  papers: [],
  highlights: [],
  activity: [],
  preferences: structuredClone(DEFAULT_PREFS),
  opLogs: [],
  snapshots: new Map(),
  uiSessionSnapshot: null as Record<string, unknown> | null,
};
const mockChatSessions = new Map<string, { id: string; scope_key: string; updated_at_utc: string; message_count: number }>();
const mockChatMessages = new Map<string, unknown[]>();

function snapshot(): WorkspaceSnapshot {
  const doctor: DoctorStorageStatus = {
    backend: "browser-preview-fallback",
    schema_version: 2,
    integrity_ok: true,
    paper_count: memStore.papers.length,
    category_count: memStore.categories.length,
    op_log_count: memStore.opLogs.length,
  };
  return {
    workspace_dir: memStore.workspaceDir,
    default_workspace_dir: DEFAULT_FALLBACK_WORKSPACE,
    categories: structuredClone(memStore.categories),
    papers: structuredClone(memStore.papers),
    highlights: structuredClone(memStore.highlights),
    reading_activity: structuredClone(memStore.activity),
    preferences: structuredClone(memStore.preferences),
    translation_jobs: [],
    op_logs: structuredClone(memStore.opLogs),
    doctor,
  };
}

function buildFallbackZoteroPreview(port: number): ZoteroPreviewDto {
  return {
    server_id: "DEMO12345678",
    port,
    collections: [
      { key: "ZCOL0001", name: "单原子电催化（Zotero）", parent_key: null, item_count: 1 },
      { key: "ZCOL0002", name: "Ni-N-C 界面机理", parent_key: "ZCOL0001", item_count: 1 },
    ],
    items: [
      {
        key: "ZITM0001",
        item_type: "journalArticle",
        title: "Dynamic Axial Ligand Switching on Atomically Dispersed Ni-N4 Sites",
        authors: "L. Chen, Y. Wang*",
        venue: "Nat. Catal.",
        year: 2026,
        doi: "10.1038/s41929-026-01482-w",
        abstract_text: "动态轴向 *OH 配位抬高 Ni dz2 轨道能级，降低 *COOH 势垒。",
        tags: ["Ni-N4", "CO2RR"],
        collection_keys: ["ZCOL0002"],
        pdf_attachments: [{ key: "ZATT0001", filename: "ni-n4-sample.pdf", link_mode: "imported_file" }],
        non_paper_reason: null,
      },
      {
        key: "ZITM0002",
        item_type: "journalArticle",
        title: "Explicit Water-Layer Dynamics Modulate PCET on Cu(100)",
        authors: "R. K. Patel, J. Liu*",
        venue: "J. Am. Chem. Soc.",
        year: 2026,
        doi: "10.1021/jacs.6c04129",
        abstract_text: "48 水分子层恒电位 AIMD 模拟界面氢键重构。",
        tags: ["AIMD", "Cu(100)"],
        collection_keys: ["ZCOL0001"],
        pdf_attachments: [],
        non_paper_reason: null,
      },
    ],
    filtered_out_count: 0,
  };
}

export async function fallbackInvoke<T>(cmd: string, args: Record<string, unknown> = {}): Promise<T> {
  switch (cmd) {
    case "get_workspace_snapshot":
      return snapshot() as T;
    case "save_ui_session_state":
      memStore.uiSessionSnapshot = structuredClone((args.state ?? null) as Record<string, unknown> | null);
      return undefined as T;
    case "take_hibernated_ui_state": {
      const saved = memStore.uiSessionSnapshot;
      memStore.uiSessionSnapshot = null;
      return saved as T;
    }
    case "preview_workspace_target":
      return resolveFallbackWorkspaceTarget(
        String(args.workspaceDir ?? DEFAULT_FALLBACK_WORKSPACE),
        args.createSubfolder !== false,
        String(args.subfolderName ?? "RLA"),
      ) as T;
    case "switch_workspace": {
      mockAcpState.active = false;
      mockAcpState.turn_count = 0;
      const target = String(args.workspaceDir ?? "").trim();
      if (target) {
        memStore.workspaceDir = resolveFallbackWorkspaceTarget(
          target,
          args.createSubfolder !== false,
          String(args.subfolderName ?? "RLA"),
        );
      }
      return snapshot() as T;
    }
    case "search_papers": {
      const q = String(args.query ?? "").trim().toLowerCase();
      if (!q) return structuredClone(memStore.papers) as T;
      return memStore.papers.filter((p) => {
        if (q.startsWith("$in:")) {
          const cat = q.slice(4);
          return p.categories.some((c) => c.toLowerCase().includes(cat));
        }
        return `${p.title} ${p.title_zh} ${p.authors} ${p.doi} ${p.tags.join(" ")} ${p.handwritten_note}`
          .toLowerCase()
          .includes(q);
      }) as T;
    }
    case "set_reading_status": {
      const pid = String(args.paperId ?? "");
      const st = String(args.status ?? "Read") as ReadingStatus;
      const p = memStore.papers.find((x) => x.id === pid);
      if (!p) throw new Error(`paper ${pid} not found`);
      p.reading = st;
      p.in_deep_read = st === "DeepRead";
      p.reading_confirmed_at = st === "Unread" ? null : new Date().toISOString();
      return structuredClone(p) as T;
    }
    case "toggle_in_reading": {
      const pid = String(args.paperId ?? "");
      const p = memStore.papers.find((x) => x.id === pid);
      if (!p) throw new Error(`paper ${pid} not found`);
      p.in_reading = !p.in_reading;
      return structuredClone(p) as T;
    }
    case "toggle_in_deep_read": {
      const pid = String(args.paperId ?? "");
      const p = memStore.papers.find((x) => x.id === pid);
      if (!p) throw new Error(`paper ${pid} not found`);
      p.in_deep_read = !p.in_deep_read;
      p.reading = p.in_deep_read ? "DeepRead" : p.reading === "DeepRead" ? "Read" : p.reading;
      return structuredClone(p) as T;
    }
    case "toggle_starred": {
      const pid = String(args.paperId ?? "");
      const p = memStore.papers.find((x) => x.id === pid);
      if (!p) throw new Error(`paper ${pid} not found`);
      p.starred = !p.starred;
      return structuredClone(p) as T;
    }
    case "update_handwritten_note": {
      const pid = String(args.paperId ?? "");
      const p = memStore.papers.find((x) => x.id === pid);
      if (!p) throw new Error(`paper ${pid} not found`);
      p.handwritten_note = String(args.note ?? "");
      return structuredClone(p) as T;
    }
    case "update_paper_metadata": {
      const pid = String(args.paperId ?? "");
      const p = memStore.papers.find((x) => x.id === pid);
      if (!p) throw new Error(`paper ${pid} not found`);
      const patch = (args.patch ?? {}) as PaperMetadataPatch;
      if (patch.title?.trim()) p.title = patch.title.trim();
      if (patch.title_zh?.trim()) p.title_zh = patch.title_zh.trim();
      if (patch.authors?.trim()) p.authors = patch.authors.trim();
      if (patch.venue?.trim()) p.venue = patch.venue.trim();
      if (typeof patch.year === "number" && patch.year >= 1900 && patch.year <= 2100) p.year = patch.year;
      if (patch.doi?.trim()) p.doi = patch.doi.trim();
      if (patch.abstract_text?.trim()) p.abstract_text = patch.abstract_text.trim();
      if (Array.isArray(patch.keywords) && patch.keywords.length > 0) {
        p.keywords = patch.keywords.map((k) => String(k).trim()).filter(Boolean).slice(0, 16);
      }
      return structuredClone(p) as T;
    }
    case "import_local_paper": {
      const pdfPath = String(args.pdfPath ?? "local-sample.pdf");
      const stem = pdfPath.split(/[/\\]/).pop()?.replace(/\.pdf$/i, "") || "本地导入文献";
      const nextId = `p${String(memStore.papers.length + 1).padStart(2, "0")}`;
      const created: Paper = {
        id: nextId,
        title: stem,
        title_zh: `本地导入：${stem}`,
        authors: "本地导入",
        venue: "Local PDF",
        year: new Date().getFullYear(),
        doi: "",
        categories: ["inbox"],
        tags: ["待分类"],
        reading: "Unread",
        reading_confirmed_at: null,
        starred: false,
        in_reading: false,
        in_deep_read: false,
        pdf_path: `pdfs/${nextId}.pdf`,
        translated_pdf_path: null,
        abstract_text: "",
        keywords: [],
        handwritten_note: "",
        evidence: [],
      };
      memStore.papers.unshift(created);
      return structuredClone(created) as T;
    }
    case "attach_local_pdf": {
      const pid = String(args.paperId ?? "");
      const pdfPath = String(args.pdfPath ?? "");
      const p = memStore.papers.find((x) => x.id === pid);
      if (!p) throw new Error(`paper ${pid} not found`);
      p.pdf_path = pdfPath || `pdfs/${pid}.pdf`;
      return structuredClone(p) as T;
    }
    case "read_pdf_bytes":
      return createDemoPdfBytes() as T;
    case "upsert_highlight": {
      const hl = structuredClone(args.highlight as PdfHighlight);
      const idx = memStore.highlights.findIndex((h) => h.id === hl.id);
      if (idx >= 0) memStore.highlights[idx] = hl;
      else memStore.highlights.push(hl);
      return structuredClone(hl) as T;
    }
    case "delete_highlight": {
      const hlId = String(args.highlightId ?? "");
      memStore.highlights = memStore.highlights.filter((h) => h.id !== hlId);
      return undefined as T;
    }
    case "upgrade_workspace_v1_to_v2": {
      const dir = String(args.workspaceDir ?? "browser-preview://workbench-v2");
      return {
        backup_path: `${dir}/workbench.sqlite3.v1.bak`,
        snapshot: snapshot(),
      } as T;
    }
    case "save_preferences":
      memStore.preferences = structuredClone(args.preferences as AppPreferences);
      return structuredClone(memStore.preferences) as T;
    case "record_reading_activity": {
      const ymd = String(args.dateYmd ?? "");
      const addM = Number(args.addMinutes ?? 0);
      const pid = args.paperId ? String(args.paperId) : null;
      const addA = Number(args.addAnnotations ?? 0);
      let entry = memStore.activity.find((a) => a.date_ymd === ymd);
      if (!entry) {
        entry = { date_ymd: ymd, minutes: 0, paper_ids: [], annotations: 0 };
        memStore.activity.push(entry);
      }
      entry.minutes += addM;
      entry.annotations += addA;
      if (pid && !entry.paper_ids.includes(pid)) entry.paper_ids.push(pid);
      return structuredClone(entry) as T;
    }
    case "plan_inbox_classification": {
      const inbox = memStore.papers.filter((p) => p.categories.includes("inbox"));
      if (!inbox.length) return [] as T;
      const prop: Proposal = {
        id: "prop-preview-1",
        title: "整理待整理文献（浏览预览）",
        summary: `将 ${inbox.length} 篇待整理文献归入匹配专题`,
        target_description: "RLA 浏览器演示存储",
        risk: "LocalReversible",
        plan_digest_hex: "0".repeat(64),
        diff_preview: inbox.map((p) => `${p.id} -> dft`).join("\n"),
        kind: { type: "preview" },
      };
      return [prop] as T;
    }
    case "apply_proposal": {
      const prop = args.proposal as Proposal;
      const snapId = `snap-${Date.now()}`;
      memStore.snapshots.set(snapId, {
        categories: structuredClone(memStore.categories),
        papers: structuredClone(memStore.papers),
      });
      memStore.papers.forEach((p) => {
        if (p.categories.includes("inbox")) p.categories = [memStore.categories.find((c) => c.id !== "inbox")?.id ?? "inbox"];
      });
      const opId = `op-${Date.now()}`;
      memStore.opLogs.unshift({
        op_id: opId,
        title: prop.title,
        plan_digest_hex: prop.plan_digest_hex,
        diff_preview: prop.diff_preview,
        status: "Applied",
        snapshot_id: snapId,
        created_at_utc: new Date().toISOString(),
        undone_at_utc: null,
      });
      const receipt: ExecutionReceipt = { op_id: opId, plan_digest_hex: prop.plan_digest_hex, verified: true };
      return receipt as T;
    }
    case "undo_operation": {
      const opId = String(args.opId ?? "");
      const log = memStore.opLogs.find((l) => l.op_id === opId);
      if (log?.snapshot_id && memStore.snapshots.has(log.snapshot_id)) {
        const snapState = memStore.snapshots.get(log.snapshot_id)!;
        memStore.categories = structuredClone(snapState.categories);
        memStore.papers = structuredClone(snapState.papers);
        log.status = "Undone";
        log.undone_at_utc = new Date().toISOString();
      }
      return undefined as T;
    }
    case "load_demo_data": {
      const snapId = `snap-${Date.now()}`;
      memStore.snapshots.set(snapId, {
        categories: structuredClone(memStore.categories),
        papers: structuredClone(memStore.papers),
      });
      for (const dc of DEMO_CATEGORIES) {
        if (!memStore.categories.some((c) => c.id === dc.id)) {
          memStore.categories.push(structuredClone(dc));
        }
      }
      for (const dp of makeInitialPapers()) {
        if (!memStore.papers.some((p) => p.id === dp.id)) {
          memStore.papers.push(dp);
        }
      }
      if (!memStore.activity.length) memStore.activity = makeSeedActivity();
      memStore.opLogs.unshift({
        op_id: `op-demo-${Date.now()}`,
        title: "载入 8 篇示例文献与 6 个专题",
        plan_digest_hex: "d".repeat(64),
        diff_preview: "+ 6 个专题 / 8 篇演示文献",
        status: "Applied",
        snapshot_id: snapId,
        created_at_utc: new Date().toISOString(),
        undone_at_utc: null,
      });
      return snapshot() as T;
    }
    case "attach_translated_pdf": {
      const pid = String(args.paperId ?? "");
      const pdfPath = String(args.pdfPath ?? "");
      const p = memStore.papers.find((x) => x.id === pid);
      if (!p) throw new Error(`paper ${pid} not found`);
      p.translated_pdf_path = pdfPath || `pdfs/translated/${pid}-mono.pdf`;
      return structuredClone(p) as T;
    }
    case "read_translated_pdf_bytes": {
      return createDemoPdfBytes("translated") as T;
    }
    case "detect_translator_sidecar": {
      const res: TranslatorSidecarProbeDto = {
        available: true,
        resolved_path: "browser-preview://sidecar-mock",
        engine_kind: "preview-mock",
        message: "浏览器预览模式：可模拟 Sidecar 翻译与双栏 PDF 对照",
      };
      return res as T;
    }
    case "cancel_paper_translation":
      mockTranslationCancelled = true;
      return true as T;
    case "translate_paper_pdf": {
      const pid = String(args.paperId ?? "");
      const p = memStore.papers.find((x) => x.id === pid);
      if (!p) throw new Error(`paper ${pid} not found`);
      const cfg = memStore.preferences.translator_config;
      const service = cfg.service;
      mockTranslationCancelled = false;
      const steps: Array<{ stage: string; chunks: number; elapsed: number; message: string }> =
        service === "acp"
          ? [
              { stage: "bridge", chunks: 0, elapsed: 0, message: `正在启动本机回环 ACP 桥（${cfg.acp_bridge_agent}，无工具只读会话）…` },
              { stage: "layout", chunks: 2, elapsed: 1, message: "正在解析版面与公式占位符（跳过术语表提取）…" },
              { stage: "translating", chunks: 5, elapsed: 2, message: `正在经由 ACP 会话分段翻译（QPS ${cfg.acp_bridge_qps}，复用单会话）…` },
            ]
          : [
              { stage: "layout", chunks: 0, elapsed: 0, message: `正在准备 ${service} 引擎与 PDF 版面解析…` },
              { stage: "translating", chunks: 4, elapsed: 1, message: `正在分段翻译正文与公式占位符${cfg.skip_auto_glossary ? "（已跳过术语表提取）" : ""}…` },
            ];
      for (const st of steps) {
        if (mockTranslationCancelled) {
          emitPreviewTranslationProgress({
            paper_id: pid,
            stage: "cancelled",
            service,
            translated_chunks: st.chunks,
            elapsed_secs: st.elapsed,
            message: "已取消翻译",
          });
          throw new Error("已取消翻译");
        }
        emitPreviewTranslationProgress({
          paper_id: pid,
          stage: st.stage,
          service,
          translated_chunks: st.chunks,
          elapsed_secs: st.elapsed,
          message: st.message,
        });
        await new Promise((r) => setTimeout(r, 160));
      }
      if (mockTranslationCancelled) {
        throw new Error("已取消翻译");
      }
      const outPath = `pdfs/translated/${pid}-${cfg.output_layout}.pdf`;
      p.translated_pdf_path = outPath;
      const now = new Date().toISOString();
      emitPreviewTranslationProgress({
        paper_id: pid,
        stage: "done",
        service,
        translated_chunks: service === "acp" ? 8 : 6,
        elapsed_secs: 2,
        message: "翻译完成（预览模拟）",
      });
      const res: TranslatePaperResultDto = {
        job: {
          id: `tr-preview-${Date.now()}`,
          paper_id: pid,
          service,
          output_layout: cfg.output_layout,
          status: "Completed",
          output_pdf_path: outPath,
          error_message: null,
          created_at_utc: now,
          updated_at_utc: now,
        },
        paper: structuredClone(p),
      };
      return res as T;
    }
    case "probe_zotero_local": {
      const port = Number(args.port ?? 23119);
      const res: ZoteroProbeDto = {
        running: true,
        port,
        status_kind: "connected",
        detected_automatically: args.port === undefined || args.port === null,
        api_version: "3",
        server_id: "DEMO12345678",
        item_count_hint: 2,
        message: `浏览器预览：已自动连接 Zotero（2 条可导入示例记录）`,
        setup_hint: "",
      };
      return res as T;
    }
    case "preview_zotero_library": {
      const port = Number(args.port ?? 23119);
      return buildFallbackZoteroPreview(port) as T;
    }
    case "import_zotero_selection": {
      const req = args.request as ZoteroImportRequestDto;
      const preview = buildFallbackZoteroPreview(req.port);
      const snapId = `snap-${Date.now()}`;
      memStore.snapshots.set(snapId, {
        categories: structuredClone(memStore.categories),
        papers: structuredClone(memStore.papers),
      });
      let importedCats = 0;
      for (const col of preview.collections) {
        if (!req.selected_collection_keys.includes(col.key) && !preview.items.some((it) => req.selected_item_keys.includes(it.key) && it.collection_keys.includes(col.key))) {
          continue;
        }
        const cid = `zot_${col.key}`;
        if (!memStore.categories.some((c) => c.id === cid)) {
          memStore.categories.push({
            id: cid,
            name: col.name,
            parent_id: col.parent_key ? `zot_${col.parent_key}` : null,
            inclusion_rule: "从 Zotero 10 Local API 只读导入。",
            exemplars: [],
          });
          importedCats++;
        }
      }
      let importedPapers = 0;
      let copiedPdfs = 0;
      for (const it of preview.items) {
        if (!req.selected_item_keys.includes(it.key)) continue;
        const pid = `zot_${it.key}`;
        if (!memStore.papers.some((p) => p.id === pid)) {
          const hasPdf = req.copy_pdf_attachments && it.pdf_attachments.length > 0;
          if (hasPdf) copiedPdfs++;
          memStore.papers.push({
            id: pid,
            title: it.title,
            title_zh: "",
            authors: it.authors,
            venue: it.venue,
            year: it.year,
            doi: it.doi,
            categories: it.collection_keys.map((k) => `zot_${k}`),
            tags: it.tags,
            reading: "Unread",
            reading_confirmed_at: null,
            starred: false,
            in_reading: false,
            in_deep_read: false,
            pdf_path: hasPdf ? `pdfs/${pid}.pdf` : null,
            translated_pdf_path: null,
            abstract_text: it.abstract_text,
            keywords: [],
            handwritten_note: "",
            evidence: [],
          });
          importedPapers++;
        }
      }
      const opId = `op-zot-${Date.now()}`;
      memStore.opLogs.unshift({
        op_id: opId,
        title: `从 Zotero 导入 ${importedPapers} 篇文献 / ${importedCats} 个专题`,
        plan_digest_hex: "z".repeat(64),
        diff_preview: `+ ${importedPapers} papers`,
        status: "Applied",
        snapshot_id: snapId,
        created_at_utc: new Date().toISOString(),
        undone_at_utc: null,
      });
      const receipt: ZoteroImportReceiptDto = {
        op_id: opId,
        imported_categories: importedCats,
        imported_papers: importedPapers,
        copied_pdfs: copiedPdfs,
        warnings: [],
        snapshot: snapshot(),
      };
      return receipt as T;
    }
    case "acp_probe_and_list_models": {
      const cmd = String(args.command ?? "dsh --profile acp");
      const forceNew = Boolean(args.forceNew);
      const wasSame = mockAcpState.active && mockAcpState.command === cmd && !forceNew;
      mockAcpState.active = true;
      mockAcpState.command = cmd;
      if (!wasSame) {
        mockAcpState.turn_count = 0;
      }
      const modelOpt = mockAcpState.config_options.find((c) => c.id === "model");
      const models = (modelOpt?.options ?? []).map((o) => ({
        id: o.value,
        name: o.name,
        description: o.description,
      }));
      const res: AcpProbeResultDto = {
        available: true,
        command: cmd,
        resolved_path: "browser-preview://acp-managed",
        agent_name: "preview-acp",
        agent_version: "0.1.0",
        protocol_version: 1,
        models,
        current_model_id: modelOpt?.current_value ?? null,
        session_id: mockAcpState.session_id,
        reused_session: wasSame,
        turn_count: mockAcpState.turn_count,
        supports_close: true,
        config_options: structuredClone(mockAcpState.config_options),
        message: wasSame
          ? `ACP 常驻会话就绪（preview-acp，提供 ${models.length} 个模型）`
          : `ACP 会话已连通（preview-acp，提供 ${models.length} 个模型）`,
        stderr_excerpt: "",
      };
      return res as T;
    }
    case "acp_get_session_status":
      return buildPreviewAcpSessionStatus() as T;
    case "acp_reset_session":
      mockAcpState.active = false;
      mockAcpState.turn_count = 0;
      mockAcpState.cancel_requested = false;
      return undefined as T;
    case "acp_cancel_turn":
      mockAcpState.cancel_requested = true;
      return true as T;
    case "acp_set_config_option": {
      const cid = String(args.configId ?? "");
      const val = String(args.value ?? "");
      const target = mockAcpState.config_options.find((c) => c.id === cid);
      if (target) target.current_value = val;
      return buildPreviewAcpSessionStatus() as T;
    }
    case "detect_acp_adapters":
      return buildPreviewAdapterStatuses() as T;
    case "install_acp_adapter": {
      const adapterId = String(args.adapterId ?? "claude");
      mockAcpState.installedManaged[adapterId] = true;
      const adapters = buildPreviewAdapterStatuses();
      const matched = adapters.find((a) => a.id === adapterId);
      const res: AcpAdapterInstallResultDto = {
        ok: true,
        adapter_id: adapterId,
        package_name: matched?.package_name ?? "",
        installed_version: "preview-1.0",
        resolved_path: matched?.managed_path ?? null,
        adapters,
        message: `浏览器预览：已模拟将 ${matched?.label ?? adapterId} 安装到应用目录`,
      };
      return res as T;
    }
    case "acp_ask_grounded": {
      const q = String(args.question ?? "");
      const pids = Array.isArray(args.paperIds) ? args.paperIds.map(String) : [];
      const pdfText = typeof args.paperFullText === "string" ? args.paperFullText.trim() : "";
      const targetPapers = pids.length ? memStore.papers.filter((p) => pids.includes(p.id)) : memStore.papers;
      const singlePaper = targetPapers.length === 1 ? targetPapers[0] : null;
      const turnId = String(args.turnId ?? `turn-${Date.now()}`);
      const delayMs = q.includes("中断") ? 350 : 45;
      mockAcpState.active = true;
      mockAcpState.cancel_requested = false;
      const nextTurn = mockAcpState.turn_count + 1;
      const pdfNote = pdfText.length > 0 ? `，已附带 PDF 正文 ${pdfText.length} 字` : "";
      emitPreviewAcpStream({
        turn_id: turnId,
        session_id: mockAcpState.session_id,
        kind: "status",
        text: `已连接常驻 ACP 会话（第 ${nextTurn} 轮）`,
        stop_reason: null,
      });
      await new Promise((r) => setTimeout(r, delayMs));
      if (!mockAcpState.cancel_requested) {
        emitPreviewAcpStream({
          turn_id: turnId,
          session_id: mockAcpState.session_id,
          kind: "thought_delta",
          text: singlePaper
            ? `聚焦单篇在读文献 [${singlePaper.id}]《${singlePaper.title}》只读上下文（已隔离手写笔记${pdfNote}）…`
            : `检索本地只读上下文（${targetPapers.length} 篇，已隔离手写笔记）…`,
          stop_reason: null,
        });
      }
      const isIui = Boolean(args.extraInstructions);
      const chunks = isIui
        ? [
            "```iui\n",
            "<state metric={\"效率\"} threshold={80} />\n",
            `<derive label={metric === "效率" ? "催化效率 (%)" : "选择性 (%)"} />\n`,
            `**${singlePaper ? singlePaper.title : `当前范围 ${targetPapers.length} 篇文献`} — 交互对比视图**\n\n`,
            `<card padding={3}>\n`,
            `  <row gap={2} wrap>\n`,
            `    <Button variant={metric === "效率" ? "solid" : "outline"} on:click={metric = "效率"}>催化效率</Button>\n`,
            `    <Button variant={metric === "选择性" ? "solid" : "outline"} on:click={metric = "选择性"}>选择性</Button>\n`,
            `  </row>\n`,
            `  <box gap={2}>\n`,
            `    <row><text size="sm" color="muted">{label} · 筛选阈值</text><spacer /><text size="sm" weight="medium" tabular>{threshold}%</text></row>\n`,
            `    <Slider min={50} max={100} step={1} bind:value={threshold}><SliderControl><SliderTrack><SliderIndicator /><SliderThumb aria-label="阈值" /></SliderTrack></SliderControl></Slider>\n`,
            `  </box>\n`,
            `  <text size="xs" color="muted">预览交互组件已由 @open-intelligent-ui/web 离线渲染（不含私密笔记${pdfNote}）。</text>\n`,
            `</card>\n`,
            "```",
          ]
        : singlePaper
          ? [
              `### 单篇伴读分析 · [${singlePaper.id.toUpperCase()}] ${singlePaper.title}\n\n`,
              `已完成常驻 ACP 流式分析「${q}」（聚焦 **${singlePaper.venue} · ${singlePaper.year}**，共索引 ${targetPapers.length} 篇${pdfNote}）：\n\n- 核心主题：${singlePaper.abstract_text.slice(0, 140) || singlePaper.title}\n- 说明：支持继续追问或对比原文页码与已记录核验指标。`,
            ]
          : [
              `已完成常驻 ACP 流式分析「${q}」，`,
              `共索引 ${targetPapers.length} 篇文献。`,
            ];
      let acc = "";
      for (const ch of chunks) {
        if (mockAcpState.cancel_requested) break;
        await new Promise((r) => setTimeout(r, delayMs));
        if (mockAcpState.cancel_requested) break;
        acc += ch;
        emitPreviewAcpStream({
          turn_id: turnId,
          session_id: mockAcpState.session_id,
          kind: "text_delta",
          text: ch,
          stop_reason: null,
        });
      }
      mockAcpState.turn_count = nextTurn;
      const cancelled = mockAcpState.cancel_requested;
      emitPreviewAcpStream({
        turn_id: turnId,
        session_id: mockAcpState.session_id,
        kind: cancelled ? "cancelled" : "done",
        text: "",
        stop_reason: cancelled ? "cancelled" : "end_turn",
      });
      const cited = (singlePaper ? [singlePaper] : targetPapers.slice(0, 2)).map((p) => p.id);
      const res: AcpAnswerDto = {
        answer: acc || (cancelled ? "已手动停止本次 ACP 生成。" : ""),
        thought_summary: singlePaper
          ? `聚焦单篇文献 [${singlePaper.id}] 只读上下文`
          : `检索本地只读上下文（${targetPapers.length} 篇）`,
        agent_name: "preview-acp",
        model_id: memStore.preferences.agent_config.acp_model,
        cited_papers: cited,
        cancelled,
        session_id: mockAcpState.session_id,
        turn_count: mockAcpState.turn_count,
        config_options: structuredClone(mockAcpState.config_options),
      };
      return res as T;
    }
    case "ask_ai_grounded": {
      const q = String(args.question ?? "");
      const pids = Array.isArray(args.paperIds) ? args.paperIds.map(String) : [];
      const targetPapers = pids.length ? memStore.papers.filter((p) => pids.includes(p.id)) : memStore.papers;
      const singlePaper = targetPapers.length === 1 ? targetPapers[0] : null;
      const cited = (singlePaper ? [singlePaper] : targetPapers.slice(0, 2)).map((p) => p.id);
      const res: AiAnswer = {
        answer: singlePaper
          ? `### 单篇离线问答 · ${singlePaper.title}\n\n收到问题「${q}」（共索引 ${targetPapers.length} 篇）。`
          : `本地只读检索汇总（浏览器预览）：收到问题「${q}」，当前索引 ${targetPapers.length} 篇文献。`,
        cited_papers: cited,
      };
      return res as T;
    }
    case "preview_export": {
      const fmt = String(args.format ?? "Markdown") as ExportFormat;
      const own = String(args.ownership ?? "Merged") as ExportOwnership;
      const ids = (args.paperIds as string[]) ?? [];
      const list = ids.length ? memStore.papers.filter((p) => ids.includes(p.id)) : memStore.papers;
      const content = list.map((p) => `# ${p.title}\n- DOI: ${p.doi}\n${own === "GeneratedOnly" ? "" : p.handwritten_note}`).join("\n\n");
      const receipt: ExportReceipt = { format: fmt, ownership: own, paper_count: list.length, byte_len: content.length, sha256_hex: "a".repeat(64), output_path: null };
      const preview: ExportPreview = { content, receipt };
      return preview as T;
    }
    case "run_doctor":
      return snapshot().doctor as T;
    case "import_custom_media": {
      const meta: CustomMediaMeta = { media_hash: "0".repeat(64), media_name: "local-preview", media_type: "image", mime_type: "image/png", byte_len: 0 };
      return meta as T;
    }
    case "get_saved_secrets": {
      const res: SavedSecretsDto = {
        cipher_label: "Windows DPAPI（预览模拟本机加密）",
        secrets: structuredClone(mockSecretsStore),
      };
      return res as T;
    }
    case "save_secret_key": {
      const slot = String(args.slot ?? "");
      const value = String(args.value ?? "").trim();
      if (value) mockSecretsStore[slot] = value;
      else delete mockSecretsStore[slot];
      const res: SecretSlotReceiptDto = {
        slot,
        saved: Boolean(value),
        cipher_label: "Windows DPAPI（预览模拟本机加密）",
        message: value ? "已加密保存，下次打开自动复用" : "已清除本地加密凭据",
      };
      return res as T;
    }
    case "clear_secret_key": {
      const slot = String(args.slot ?? "");
      delete mockSecretsStore[slot];
      const res: SecretSlotReceiptDto = {
        slot,
        saved: false,
        cipher_label: "Windows DPAPI（预览模拟本机加密）",
        message: "已清除本机保存的 API Key",
      };
      return res as T;
    }
    case "cancel_sidecar_install":
      mockSidecarCancelled = true;
      return true as T;
    case "install_translator_sidecar": {
      const method = String(args.method ?? "github-with-assets");
      const sourceMode = String(args.sourceMode ?? "auto");
      mockSidecarCancelled = false;
      emitPreviewSidecarProgress({
        stage: "connecting",
        method,
        source_label: sourceMode === "mirror" ? "国内镜像 gh-proxy" : "自动优选镜像",
        downloaded_bytes: 0,
        total_bytes: 100 * 1024 * 1024,
        percent: 0,
        speed_bps: 0,
        eta_secs: null,
        message: "正在连接下载源…",
      });
      await new Promise((r) => setTimeout(r, 40));
      if (mockSidecarCancelled) throw new Error("已取消下载翻译引擎");
      emitPreviewSidecarProgress({
        stage: "downloading",
        method,
        source_label: sourceMode === "mirror" ? "国内镜像 gh-proxy" : "自动优选镜像",
        downloaded_bytes: 50 * 1024 * 1024,
        total_bytes: 100 * 1024 * 1024,
        percent: 50,
        speed_bps: 12 * 1024 * 1024,
        eta_secs: 4,
        message: "国内镜像 gh-proxy · 50% · 50.0 MB / 100.0 MB · 12.0 MB/s",
      });
      await new Promise((r) => setTimeout(r, 40));
      const probe: TranslatorSidecarProbeDto = {
        available: true,
        resolved_path: `browser-preview://sidecars/${method}/pdf2zh.exe`,
        engine_kind: "pdf2zh",
        message: "浏览器预览模式：已模拟下载并启用独立翻译引擎",
      };
      emitPreviewSidecarProgress({
        stage: "done",
        method,
        source_label: sourceMode,
        downloaded_bytes: 100 * 1024 * 1024,
        total_bytes: 100 * 1024 * 1024,
        percent: 100,
        speed_bps: 0,
        eta_secs: 0,
        message: probe.message,
      });
      const res: SidecarInstallResultDto = {
        ok: true,
        method,
        version: "v1.9.11",
        resolved_path: probe.resolved_path,
        sha256_hex: "f".repeat(64),
        size_bytes: 0,
        probe,
        message: probe.message,
      };
      return res as T;
    }
    case "fetch_remote_models": {
      const proto = String(args.protocol ?? "deepseek");
      const models =
        proto === "deepseek"
          ? ["deepseek-flash", "deepseek-v4-pro", "deepseek-v4-flash"]
          : ["gpt-4.1-mini", "gpt-5.4"];
      const res: RemoteModelsResultDto = {
        ok: true,
        source: String(args.baseUrl ?? ""),
        models,
        message: `浏览器预览：返回 ${models.length} 个模型目录`,
      };
      return res as T;
    }
    case "ai_plan_inbox_classification": {
      const inbox = memStore.papers.filter((p) => p.categories.includes("inbox"));
      const props = await fallbackInvoke<Proposal[]>("plan_inbox_classification");
      const res: AiInboxPlanDto = {
        proposals: props,
        explanation:
          inbox.length === 0
            ? "待整理区当前没有需要归类的文献。"
            : `浏览器预览模式：已基于当前 ${inbox.length} 篇待整理文献生成模拟 AI 归类提议。`,
        engine: "browser-preview",
        model_id: "preview",
        thought_summary: "",
        cancelled: false,
        acp_status: buildPreviewAcpSessionStatus(),
      };
      return res as T;
    }
    case "probe_translator_service": {
      const svc = String(args.service ?? memStore.preferences.translator_config.service ?? "ollama");
      const res: TranslatorServiceProbeDto = {
        available: svc !== "google" && svc !== "siliconflowfree",
        service: svc,
        http_status: svc === "siliconflowfree" ? 429 : 200,
        latency_ms: 42,
        message:
          svc === "siliconflowfree"
            ? "浏览器预览：硅基免费公共池模拟限流 (HTTP 429)"
            : `浏览器预览：${svc} 通道探测模拟完成`,
        recommendation:
          svc === "siliconflowfree" ? "建议改用 ACP 订阅桥或 Ollama 本地模型。" : "",
      };
      return res as T;
    }
    case "get_diagnostics_summary": {
      const counts: Record<string, number> = {
        app: 0,
        storage: 0,
        gateway: 0,
        pdf: 0,
        translator: 0,
        acp: 0,
        zotero: 0,
        models: 0,
        frontend: 0,
      };
      for (const e of mockSessionDiag.entries) {
        counts[e.module] = (counts[e.module] ?? 0) + 1;
      }
      const res: DiagnosticSummaryDto = {
        session_id: mockSessionDiag.session_id,
        started_at_utc: mockSessionDiag.started_at_utc,
        enabled: memStore.preferences.diagnostic_session_logging,
        total_entries: mockSessionDiag.entries.length,
        module_counts: counts,
        recent_entries: [...mockSessionDiag.entries].reverse().slice(0, 20),
      };
      return res as T;
    }
    case "record_frontend_diagnostic": {
      if (memStore.preferences.diagnostic_session_logging) {
        mockSessionDiag.entries.push({
          seq: mockSessionDiag.seq++,
          timestamp_utc: new Date().toISOString(),
          level: String(args.level ?? "info"),
          module: String(args.module ?? "frontend"),
          message: String(args.message ?? ""),
          detail: String(args.detail ?? ""),
        });
      }
      return undefined as T;
    }
    case "clear_session_diagnostics": {
      mockSessionDiag.entries = [];
      return undefined as T;
    }
    case "export_png_to_file": {
      const pngBytes = (args.pngBytes as number[]) ?? [];
      return {
        format: "PrintHtml",
        ownership: "GeneratedOnly",
        paper_count: 0,
        byte_len: pngBytes.length,
        sha256_hex: "f".repeat(64),
        output_path: String(args.outputPath ?? "rla-brief.png"),
      } as T;
    }
    case "http_ask_grounded": {
      const q = String(args.question ?? "");
      const pids = Array.isArray(args.paperIds) ? args.paperIds.map(String) : [];
      const pdfText = typeof args.paperFullText === "string" ? args.paperFullText.trim() : "";
      const pdfNote = pdfText.length > 0 ? `，已附带 PDF 正文 ${pdfText.length} 字` : "";
      const isIui = Boolean(args.extraInstructions);
      const safeQ = q.replace(/["<>]/g, "");
      const answer = isIui
        ? [
            `### 核心结论与反应机理`,
            ``,
            `针对「${safeQ}」，本文围绕**配体电子效应**与**双金属协同限域**实现高选择性丙烯活化 [P2]，结论汇总见 [P21–P22]${pdfNote}。`,
            ``,
            `典型加氢转化反应（支持 \`mhchem\` 化学式与 \`KaTeX\`）：`,
            ``,
            `$$\\ce{C3H6 + H2 ->[Pd-Zn/SiO2][323\\,K] C3H8}, \\qquad \\Delta G^\\ddagger = RT \\ln\\!\\left(\\frac{k_B T}{h k}\\right)$$`,
            ``,
            `| 调控策略 | 转化率 | 区域选择性 | 稳定性 | 出处 |`,
            `| :--- | :---: | :---: | :---: | :---: |`,
            `| 配体工程 | 94.2% | 96.5% | 120 h | [P8] |`,
            `| 载体限域 | 89.7% | 98.1% | 200 h | [P14] |`,
            `| 双金属协同 | 96.8% | 99.0% | 240 h | [P19] |`,
            ``,
            `\`\`\`mermaid`,
            `flowchart LR`,
            `  A[配体电子调控] --> C[活性位点优化]`,
            `  B[双金属协同] --> C`,
            `  C --> D[高选择性 C3H6 转化]`,
            `\`\`\``,
            ``,
            `\`\`\`python`,
            `def tof(rate_mol_s: float, active_sites: float) -> float:`,
            `    return rate_mol_s / max(active_sites, 1e-12)`,
            `\`\`\``,
            ``,
            `以下交互组件内联嵌入在 Markdown 正文中，并自动继承当前 RLA 主题配色：`,
            ``,
            `\`\`\`iui`,
            `<card padding={3}>`,
            `  <row justify="between" align="center">`,
            `    <text weight="medium">催化策略交互对比</text>`,
            `    <Badge tone="accent">C3H6</Badge>`,
            `  </row>`,
            `  <Tabs defaultValue="synergy">`,
            `    <TabsList aria-label="策略切换">`,
            `      <TabsTab value="ligand">配体工程</TabsTab>`,
            `      <TabsTab value="synergy">双金属协同</TabsTab>`,
            `    </TabsList>`,
            `    <TabsPanel value="ligand">`,
            `      <text size="sm" color="muted">配体位阻调控可显著抑制过度加氢副反应，选择性提升至 96.5%。</text>`,
            `    </TabsPanel>`,
            `    <TabsPanel value="synergy">`,
            `      <text size="sm" color="muted">双金属协同可使活化能降低约 14 kJ/mol，稳定性提升 2×（240 h）。</text>`,
            `    </TabsPanel>`,
            `  </Tabs>`,
            `</card>`,
            `\`\`\``,
            ``,
            `> 提示：点击正文中的 \`P2\`、\`P21–P22\` 角标可跳转左侧 PDF 对应页面。`,
          ].join("\n")
        : `已完成 HTTP 模型问答预览「${safeQ}」（共引用 ${pids.length} 篇文献，已隔离私密笔记${pdfNote}）。`;
      return {
        answer,
        thought_summary: "浏览器预览：已检索上下文并定位关键页码。",
        cited_papers: pids.slice(0, 6),
        grounding_mode: "browser-preview",
        model_id: "gpt-4.1-mini",
        cancelled: false,
      } as T;
    }
    case "detect_science_skills": {
      const res: ScienceSkillsStatusDto = {
        installed: mockScienceSkillsInstalled,
        source: mockScienceSkillsInstalled ? "managed" : "none",
        install_dir: mockScienceSkillsInstalled ? "~/.rla/science-skills" : null,
        version: mockScienceSkillsInstalled ? "1.4.0" : null,
        uv_available: true,
        uv_path: "/usr/local/bin/uv",
        git_available: true,
        skill_count: mockScienceSkillsInstalled ? 3 : 0,
        skills: mockScienceSkillsInstalled
          ? [
              {
                id: "literature_search_openalex",
                name: "literature-search-openalex",
                group: "literature",
                group_label: "文献检索与计量",
                description: "Query OpenAlex scholarly database for papers, DOIs, and citations.",
                skill_md_path: "~/.rla/science-skills/skills/literature_search_openalex/SKILL.md",
                enabled: true,
              },
              {
                id: "literature_search_arxiv",
                name: "literature-search-arxiv",
                group: "literature",
                group_label: "文献检索与计量",
                description: "Search arXiv preprints and fetch open-access PDFs.",
                skill_md_path: "~/.rla/science-skills/skills/literature_search_arxiv/SKILL.md",
                enabled: true,
              },
              {
                id: "pubchem_database",
                name: "pubchem-database",
                group: "chemistry",
                group_label: "化学与小分子",
                description: "Query chemical structures and properties from PubChem.",
                skill_md_path: "~/.rla/science-skills/skills/pubchem_database/SKILL.md",
                enabled: false,
              },
            ]
          : [],
        status_text: mockScienceSkillsInstalled
          ? "已检测到 3 个技能 v1.4.0（浏览器预览模拟）"
          : "未安装 Science Skills，可点击「安装 / 更新技能包」",
      };
      return res as T;
    }
    case "install_science_skills": {
      mockScienceSkillsInstalled = true;
      const status = await fallbackInvoke<ScienceSkillsStatusDto>("detect_science_skills", {});
      const res: ScienceSkillsInstallResultDto = {
        success: true,
        status,
        message: "浏览器预览：Science Skills 已模拟安装完成（v1.4.0）",
      };
      return res as T;
    }
    case "search_external_literature": {
      const q = String(args.query ?? "").trim();
      const src = String(args.source ?? "all");
      const allMock: ExternalPaperDto[] = [
        {
          external_id: "openalex:W9001",
          source: "openalex",
          title: `Single-Atom Catalysts for ${q || "CO2 Reduction"}: Mechanistic Insights`,
          authors: "W. Zhang, H. Liu, K. Sun",
          venue: "Nat. Catal.",
          year: 2026,
          doi: "10.1038/s41929-026-09999",
          abstract_text:
            "Operando XAS and DFT reveal dynamic coordination switching lowering the rate-determining barrier.",
          keywords: ["Single-atom", "Operando", "DFT"],
          url: "https://doi.org/10.1038/s41929-026-09999",
          pdf_url: "https://example.org/oa-sample.pdf",
          cited_by_count: 58,
        },
        {
          external_id: "arxiv:2601.04567v1",
          source: "arxiv",
          title: `Machine Learning Potentials for ${q || "Catalytic Interfaces"}`,
          authors: "M. Chen, R. Zhao",
          venue: "arXiv",
          year: 2026,
          doi: "",
          abstract_text:
            "Equivariant graph neural network potentials accelerate explicit-solvent AIMD sampling by 100x.",
          keywords: ["cond-mat.mtrl-sci", "physics.chem-ph"],
          url: "https://arxiv.org/abs/2601.04567v1",
          pdf_url: "https://arxiv.org/pdf/2601.04567v1.pdf",
          cited_by_count: null,
        },
      ];
      const filtered = src === "all" ? allMock : allMock.filter((p) => p.source === src);
      const res: ExternalSearchResultDto = {
        query: q,
        source: src,
        papers: filtered,
        warnings: [],
      };
      return res as T;
    }
    case "enrich_paper_metadata_online": {
      const pid = String(args.paperId ?? "");
      const target = memStore.papers.find((p) => p.id === pid);
      if (!target) {
        throw new Error("未找到指定文献");
      }
      target.venue = target.venue || "Nat. Commun.";
      if (!target.keywords.includes("OpenAlex")) {
        target.keywords = [...target.keywords, "OpenAlex"];
      }
      const res: OnlineMetadataEnrichResultDto = {
        updated: true,
        source: "OpenAlex (DOI 模拟)",
        updated_fields: ["关键词"],
        paper: structuredClone(target),
        message: "浏览器预览：已通过 OpenAlex 模拟补全题录信息（未改动笔记）",
      };
      return res as T;
    }
    case "import_external_paper": {
      const ext = (args.paper ?? {}) as ExternalPaperDto;
      const newId = `ext-${Math.random().toString(36).slice(2, 8)}`;
      const paper: Paper = {
        id: newId,
        title: ext.title || "Imported Paper",
        title_zh: ext.title || "Imported Paper",
        authors: ext.authors || "",
        venue: ext.venue || ext.source,
        year: ext.year || 2026,
        doi: ext.doi || "",
        url: ext.url || "",
        categories: ["inbox"],
        tags: [ext.source === "arxiv" ? "arXiv" : "OpenAlex"],
        reading: "Unread",
        reading_confirmed_at: null,
        starred: false,
        in_reading: false,
        in_deep_read: false,
        pdf_path: null,
        translated_pdf_path: null,
        abstract_text: ext.abstract_text || "",
        keywords: ext.keywords || [],
        handwritten_note: "",
        evidence: [],
      };
      memStore.papers.unshift(paper);
      return structuredClone(paper) as T;
    }
    case "probe_local_gateways": {
      return {
        scanned_at_ms: Date.now(),
        gateways: [
          {
            id: "magpie-3425",
            kind: "magpie",
            label: "Magpie",
            base_url: "http://127.0.0.1:3425/v1",
            protocol: "openai",
            supported_protocols: ["openai", "anthropic"],
            port: 3425,
            pid: 42100,
            process_name: "magpie",
            detected_via: "process_socket",
            running: true,
            requires_auth: false,
            latency_ms: 12,
            models: ["gpt-4.1-mini", "claude-sonnet-4-5", "deepseek-chat"],
            model_count: 3,
            status_message: "运行中 · 3 个可用模型",
          },
        ],
        message: "浏览器预览：模拟检测到 1 个运行中的本地网关",
      } as T;
    }
    case "http_cancel_turn":
      return true as T;
    case "list_chat_sessions": {
      const scope = args.scopeKey ? String(args.scopeKey) : null;
      const list = Array.from(mockChatSessions.values())
        .filter((s) => !scope || s.scope_key === scope)
        .sort((a, b) => b.updated_at_utc.localeCompare(a.updated_at_utc));
      return structuredClone(list) as T;
    }
    case "get_chat_session_messages": {
      const sid = String(args.sessionId ?? "");
      return structuredClone(mockChatMessages.get(sid) ?? []) as T;
    }
    case "save_chat_session": {
      const sess = args.session as { id: string; message_count: number };
      const msgs = (args.messages as unknown[]) ?? [];
      sess.message_count = msgs.length;
      mockChatSessions.set(sess.id, structuredClone(sess) as never);
      mockChatMessages.set(sess.id, structuredClone(msgs) as never);
      return structuredClone(sess) as T;
    }
    case "delete_chat_session": {
      const sid = String(args.sessionId ?? "");
      mockChatSessions.delete(sid);
      mockChatMessages.delete(sid);
      return undefined as T;
    }
    case "export_diagnostic_log": {
      const mods = (args.modules as string[]) ?? [];
      const filtered =
        mods.length === 0
          ? mockSessionDiag.entries
          : mockSessionDiag.entries.filter((e) => mods.includes(e.module));
      const res: DiagnosticExportReceiptDto = {
        output_path: String(args.outputPath ?? "rla-diagnostics-session.json"),
        sha256_hex: "e".repeat(64),
        byte_len: JSON.stringify(filtered).length,
        entry_count: filtered.length,
        session_id: mockSessionDiag.session_id,
        selected_modules: mods.length
          ? mods
          : ["app", "storage", "gateway", "pdf", "translator", "acp", "zotero", "models", "frontend"],
      };
      return res as T;
    }
    default:
      return snapshot() as T;
  }
}
