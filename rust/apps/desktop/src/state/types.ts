import type {
  AcpAdapterStatusDto,
  AcpProbeResultDto,
  AcpSessionStatusDto,
  AppPreferences,
  Category,
  ChatSessionSummary,
  CustomThemeConfig,
  DiagnosticExportReceiptDto,
  DiagnosticSummaryDto,
  DoctorStorageStatus,
  ExportFormat,
  ExportOwnership,
  LocalGatewayProbeReportDto,
  OpLogEntry,
  Paper,
  PdfHighlight,
  Proposal,
  ReadingActivityEntry,
  ScienceSkillsStatusDto,
  ExternalPaperDto,
  SidecarInstallProgressDto,
  SidecarInstallResultDto,
  TranslationJob,
  TranslationProgressDto,
  TranslatorSidecarProbeDto,
  WorkspaceSnapshot,
  ZoteroPreviewDto,
  ZoteroProbeDto,
} from "../ipc";

export type ViewKind = "studio" | "reading";

export type FieldMode =
  | "home"
  | "library"
  | "inbox"
  | "desk"
  | "tray"
  | "tools"
  | "stats"
  | "export"
  | "history"
  | "settings";

export type SettingsTab = "appearance" | "ai" | "connectors" | "doctor" | "about";
export type ReadMode = "notes" | "bilingual" | "focus";
export type BilingualPaneMode = "split" | "translated" | "original";
export type ExportUiFormat = ExportFormat | "Pdf";

export interface AppearanceDraft {
  theme: "light" | "dark";
  follow_system_theme: boolean;
  visual_theme: string;
  bg_motion: number;
  latin_font: string;
  cjk_font: string;
  ui_size: number;
  read_leading: number;
  pangu_spacing: boolean;
  pdf_warm_paper_in_dark: boolean;
  custom_theme: CustomThemeConfig;
}

export interface AgentChatMessage {
  role: "user" | "assistant";
  text: string;
  citedPapers?: string[];
  proposal?: Proposal;
  appliedOpId?: string;
  thoughtSummary?: string;
  thoughtExpanded?: boolean;
  fallbackQuestion?: string;
  fallbackInboxPlan?: boolean;
  turnId?: string;
  streaming?: boolean;
  statusText?: string;
  cancelled?: boolean;
  startedAtMs?: number;
  elapsedSecs?: number;
  loaderPhase?: "thinking" | "working" | "waiting" | "done" | "error";
  toolSteps?: Array<{ label: string; elapsedSecs: number; status: "done" | "error" }>;
  iuiMode?: boolean;
  hasImage?: boolean;
  attachedPage?: number;
}

export interface DesktopState {
  workspaceDir: string;
  defaultWorkspaceDir: string;
  workspaceSubfolderName: string;
  workspaceCreateSubfolder: boolean;
  categories: Category[];
  papers: Paper[];
  highlights: PdfHighlight[];
  readingActivity: ReadingActivityEntry[];
  translationJobs: TranslationJob[];
  opLogs: OpLogEntry[];
  doctor: DoctorStorageStatus;
  preferences: AppPreferences;
  draftAppearance: AppearanceDraft;

  customMediaBlobUrl: string | null;
  draftCustomMediaBlobUrl: string | null;

  view: ViewKind;
  fieldMode: FieldMode;
  lastSpatialMode: FieldMode;
  settingsTab: SettingsTab | null;
  activeCategory: string;
  activeSubCategory: string | null;
  search: string;

  readingPaperId: string | null;
  readMode: ReadMode;
  bilingualPaneMode: BilingualPaneMode;
  primaryPdfSide: "Original" | "Translated";
  pdfPanMode: boolean;
  bilingualSplitRatio: number;
  returnToReading: { paperId: string; readMode: ReadMode } | null;

  agentExpanded: boolean;
  agentChatOpen: boolean;
  agentConfigOpen: boolean;
  agentScope: "tray" | "all";
  readingAgentScope: "current" | "tray" | "all";
  readingAiOpen: boolean;
  readingHighlightsCollapsed: boolean;
  readingDeskCollapsed: boolean;
  shareReportModalOpen: boolean;
  agentLayoutMode: "bottom" | "side";
  messages: AgentChatMessage[];

  toolsOpenBranch: string | null;
  toolsOpenPolarityFor: string | null;

  statsPeriod: "week" | "month" | "year";
  statsOffset: number;
  selectedHeatmapDay: string | null;

  exportPaperScope: "current" | "tray" | "desk" | "all";
  exportFormat: ExportUiFormat;
  exportOwnership: ExportOwnership;
  exportObsidianLinks: boolean;
  exportPdfFont: "serif" | "sans" | "kai" | "mono";
  exportPdfPaper: "A4" | "Letter";
  exportPdfFontSize: number;
  exportPreviewText: string;

  onboardingOpen: boolean;
  onboardingStep: number;
  onboardingDir: "next" | "prev";

  pendingMigrationDir: string | null;
  pendingMigrationError: string;
  showAdvancedTranslatorCli: boolean;
  showPdf2zhKey: boolean;
  showCustomApiKey: boolean;

  fetchedModels: Record<string, string[]>;
  fetchedModelLabels: Record<string, Record<string, string>>;
  modelFetchMeta: Record<string, string>;
  fetchingBucket: string | null;
  customModelInputOpen: Record<string, boolean>;
  sessionCustomApiKey: string;
  sessionGatewayToken: string;
  showGatewayToken: boolean;
  gatewayProbe: LocalGatewayProbeReportDto | null;
  probingGateways: boolean;
  chatSessions: ChatSessionSummary[];
  activeChatSessionId: string | null;
  activeChatScopeKey: string;
  chatHistoryMenuOpen: boolean;
  attachCurrentPdfPageImage: boolean;
  lastPdfContextBadge: string;
  sessionTranslatorKey: string;
  savedSecrets: Record<string, string>;
  secretCipherLabel: string;
  testStatusAgent: string;
  testStatusMcp: string;
  testStatusTranslator: string;
  testStatusZotero: string;

  zoteroProbe: ZoteroProbeDto | null;
  zoteroPreview: ZoteroPreviewDto | null;
  zoteroModalOpen: boolean;
  zoteroSelectedCollections: string[];
  zoteroSelectedItems: string[];
  zoteroCopyPdfs: boolean;
  zoteroShowFiltered: boolean;
  zoteroImporting: boolean;
  showAdvancedZoteroPort: boolean;
  sidecarProbe: TranslatorSidecarProbeDto | null;
  translatingPaperId: string | null;
  translationProgress: TranslationProgressDto | null;
  showAdvancedAcpBridgeCmd: boolean;
  bilingualSyncScroll: boolean;
  acpLiveProbe: AcpProbeResultDto | null;
  acpSessionStatus: AcpSessionStatusDto | null;
  acpStreamingTurnId: string | null;
  acpAdapters: AcpAdapterStatusDto[];
  installingAcpAdapterId: string | null;
  scienceSkillsStatus: ScienceSkillsStatusDto | null;
  installingScienceSkills: boolean;
  scienceSkillsListOpen: boolean;
  litSearchModalOpen: boolean;
  litSearchSource: "all" | "openalex" | "arxiv";
  litSearchQuery: string;
  litSearchLoading: boolean;
  litSearchResults: ExternalPaperDto[];
  litSearchDownloadPdf: boolean;
  litSearchError: string;
  litSearchImportingIds: Record<string, boolean>;
  showSidecarInstaller: boolean;
  sidecarSourceMode: "auto" | "mirror" | "direct";
  installingSidecarMethod: string | null;
  sidecarProgress: SidecarInstallProgressDto | null;
  lastSidecarInstall: SidecarInstallResultDto | null;
  diagnosticsSummary: DiagnosticSummaryDto | null;
  diagnosticExportModules: string[];
  lastDiagnosticExport: DiagnosticExportReceiptDto | null;

  appVersion: string;
  updaterStatus:
    | "idle"
    | "checking"
    | "up-to-date"
    | "available"
    | "downloading"
    | "installed"
    | "error";
  updaterMessage: string;
  updaterVersion: string | null;
  updaterDate: string | null;
  updaterNotes: string | null;
  updaterDownloadedBytes: number;
  updaterTotalBytes: number | null;
  aboutChangelogHistoryOpen: boolean;

  loadedSnapshot?: WorkspaceSnapshot;
}
