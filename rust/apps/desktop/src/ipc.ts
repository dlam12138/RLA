import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { open, save } from "@tauri-apps/plugin-dialog";
import { fallbackInvoke, isBrowserFallbackMode } from "./ipc_browser_fallback";

export type ReadingStatus = "Unread" | "Read" | "DeepRead";
export type ExportFormat = "Markdown" | "PrintHtml" | "Bibtex" | "CslJson";
export type ExportOwnership = "Merged" | "HandwrittenOnly" | "GeneratedOnly";
export type RiskLevel = "LocalReversible" | "ExplicitReviewRequired";
export type HighlightSide = "Original" | "Translated";
export type HighlightColor = "Amber" | "Terracotta" | "Sage" | "Rose";
export type TranslationJobStatus = "Queued" | "Running" | "Completed" | "Failed" | "Cancelled";

export interface EvidenceAnchor {
  id: string;
  label: string;
  value: string;
  page: number;
  verified_by_human: boolean;
}

export interface NormRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface PdfHighlight {
  id: string;
  paper_id: string;
  side: HighlightSide;
  page: number;
  color: HighlightColor;
  rects_norm: NormRect[];
  quote: string;
  comment: string;
  created_at_utc: string;
}

export interface ReadingActivityEntry {
  date_ymd: string;
  minutes: number;
  paper_ids: string[];
  annotations: number;
}

export interface CustomMediaMeta {
  media_hash: string;
  media_name: string;
  media_type: string;
  mime_type: string;
  byte_len: number;
}

export interface TranslationJob {
  id: string;
  paper_id: string;
  service: string;
  output_layout: string;
  status: TranslationJobStatus;
  output_pdf_path: string | null;
  error_message: string | null;
  created_at_utc: string;
  updated_at_utc: string;
}

export interface CustomThemeConfig {
  media_type: string;
  media_hash: string | null;
  media_name: string;
  gradient_preset: string;
  filter_mode: string;
  grain: number;
  blur_px: number;
  veil_opacity: number;
  accent_hex: string;
  detected_luma: number | null;
  persisted_local: boolean;
}

export interface AgentConfig {
  mode: string;
  gateway_kind: string;
  gateway_protocol: string;
  gateway_base_url: string;
  gateway_model: string;
  triage_model: string;
  acp_agent: string;
  acp_command: string;
  acp_model: string;
  local_engine: string;
  local_endpoint_url: string;
  local_model: string;
  custom_protocol: string;
  custom_base_url: string;
  custom_model: string;
  thinking_effort: number;
  approval_mode: string;
  anti_fragment: boolean;
  mcp_server_enabled: boolean;
  min_cluster: number;
  max_categories: number;
  intelligent_ui_enabled: boolean;
  science_skills_enabled: boolean;
  enabled_science_skill_groups: string[];
  enabled_science_skills: string[];
  share_pdf_text_in_reading_ai: boolean;
}

export interface TranslatorConfig {
  enabled: boolean;
  service: string;
  output_layout: string;
  sidecar_mode: string;
  custom_cli_path: string;
  auto_detect_sibling: boolean;
  ollama_url: string;
  ollama_model: string;
  deepseek_url: string;
  deepseek_model: string;
  openai_url: string;
  openai_model: string;
  deepl_tier: string;
  skip_auto_glossary: boolean;
  deepseek_disable_thinking: boolean;
  acp_bridge_agent: string;
  acp_bridge_command: string;
  acp_bridge_model: string;
  acp_bridge_qps: number;
}

export interface TranslationProgressDto {
  paper_id: string;
  stage: string;
  service: string;
  translated_chunks: number;
  elapsed_secs: number;
  message: string;
}

export interface AppPreferences {
  theme: string;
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
  agent_config: AgentConfig;
  translator_config: TranslatorConfig;
  zotero_enabled: boolean;
  zotero_port: string;
  auto_jasminum: boolean;
  obsidian_vault: string;
  onboarding_done: boolean;
  diagnostic_session_logging: boolean;
  check_updates_on_startup: boolean;
  close_to_tray: boolean;
}

export interface Paper {
  id: string;
  title: string;
  title_zh: string;
  authors: string;
  venue: string;
  year: number;
  doi: string;
  url?: string;
  categories: string[];
  tags: string[];
  reading: ReadingStatus;
  reading_confirmed_at: string | null;
  starred: boolean;
  in_reading: boolean;
  in_deep_read: boolean;
  pdf_path: string | null;
  translated_pdf_path: string | null;
  abstract_text: string;
  keywords: string[];
  handwritten_note: string;
  evidence: EvidenceAnchor[];
}

export interface Category {
  id: string;
  name: string;
  parent_id: string | null;
  inclusion_rule: string;
  exemplars: string[];
}

export interface OpLogEntry {
  op_id: string;
  title: string;
  plan_digest_hex: string;
  diff_preview: string;
  status: "Applied" | "Undone";
  snapshot_id: string | null;
  created_at_utc: string;
  undone_at_utc: string | null;
}

export interface DoctorStorageStatus {
  backend: string;
  schema_version: number;
  integrity_ok: boolean;
  paper_count: number;
  category_count: number;
  op_log_count: number;
}

export interface WorkspaceSnapshot {
  workspace_dir: string;
  default_workspace_dir: string;
  categories: Category[];
  papers: Paper[];
  highlights: PdfHighlight[];
  reading_activity: ReadingActivityEntry[];
  preferences: AppPreferences;
  translation_jobs: TranslationJob[];
  op_logs: OpLogEntry[];
  doctor: DoctorStorageStatus;
}

export interface UpgradeWorkspaceResult {
  backup_path: string;
  snapshot: WorkspaceSnapshot;
}

export interface Proposal {
  id: string;
  title: string;
  summary: string;
  target_description: string;
  risk: RiskLevel;
  plan_digest_hex: string;
  diff_preview: string;
  kind: unknown;
}

export interface ExecutionReceipt {
  op_id: string;
  plan_digest_hex: string;
  verified: boolean;
}

export interface AiAnswer {
  answer: string;
  cited_papers: string[];
}

export interface ExportReceipt {
  format: ExportFormat;
  ownership: ExportOwnership;
  paper_count: number;
  byte_len: number;
  sha256_hex: string;
  output_path: string | null;
}

export interface ExportPreview {
  content: string;
  receipt: ExportReceipt;
}

export interface RlaIpcError {
  code: string;
  op_id?: string | null;
  message: string;
  remediation: string;
}

export interface ZoteroProbeDto {
  running: boolean;
  port: number;
  status_kind: string;
  detected_automatically: boolean;
  api_version: string | null;
  server_id: string | null;
  item_count_hint: number | null;
  message: string;
  setup_hint: string;
}

export interface ZoteroCollectionDto {
  key: string;
  name: string;
  parent_key: string | null;
  item_count: number;
}

export interface ZoteroAttachmentDto {
  key: string;
  filename: string;
  link_mode: string;
}

export interface ZoteroItemPreviewDto {
  key: string;
  item_type?: string;
  title: string;
  authors: string;
  venue: string;
  year: number;
  doi: string;
  abstract_text: string;
  tags: string[];
  collection_keys: string[];
  pdf_attachments: ZoteroAttachmentDto[];
  non_paper_reason?: string | null;
}

export interface ZoteroPreviewDto {
  server_id: string;
  port: number;
  collections: ZoteroCollectionDto[];
  items: ZoteroItemPreviewDto[];
  filtered_out_count?: number;
}

export interface ZoteroImportRequestDto {
  port: number;
  server_id: string;
  selected_collection_keys: string[];
  selected_item_keys: string[];
  copy_pdf_attachments: boolean;
}

export interface ZoteroImportReceiptDto {
  op_id: string;
  imported_categories: number;
  imported_papers: number;
  copied_pdfs: number;
  warnings: string[];
  snapshot: WorkspaceSnapshot;
}

export interface AcpModelDto {
  id: string;
  name: string;
  description: string;
}

export interface AcpConfigValueOptionDto {
  value: string;
  name: string;
  description: string;
}

export interface AcpConfigOptionDto {
  id: string;
  name: string;
  category: string;
  current_value: string | null;
  options: AcpConfigValueOptionDto[];
}

export interface AcpProbeResultDto {
  available: boolean;
  command: string;
  resolved_path: string | null;
  agent_name: string;
  agent_version: string;
  protocol_version: number | null;
  models: AcpModelDto[];
  current_model_id: string | null;
  session_id: string | null;
  reused_session: boolean;
  turn_count: number;
  supports_close: boolean;
  config_options: AcpConfigOptionDto[];
  message: string;
  stderr_excerpt: string;
}

export interface AcpSessionStatusDto {
  active: boolean;
  command: string;
  resolved_path: string | null;
  workspace_dir: string | null;
  session_id: string | null;
  agent_name: string;
  agent_version: string;
  protocol_version: number | null;
  turn_count: number;
  supports_close: boolean;
  models: AcpModelDto[];
  current_model_id: string | null;
  config_options: AcpConfigOptionDto[];
}

export interface AcpAnswerDto {
  answer: string;
  thought_summary: string;
  agent_name: string;
  model_id: string;
  cited_papers: string[];
  cancelled: boolean;
  session_id: string;
  turn_count: number;
  config_options: AcpConfigOptionDto[];
}

export interface AcpStreamEventDto {
  turn_id: string;
  session_id: string;
  kind: string;
  text: string;
  stop_reason: string | null;
}

export interface AcpAdapterStatusDto {
  id: string;
  label: string;
  package_name: string;
  preset_command: string;
  installed_managed: boolean;
  installed_version: string | null;
  managed_path: string | null;
  system_path: string | null;
  host_cli_available: boolean;
  npm_available: boolean;
  status_text: string;
}

export interface AcpAdapterInstallResultDto {
  ok: boolean;
  adapter_id: string;
  package_name: string;
  installed_version: string | null;
  resolved_path: string | null;
  adapters: AcpAdapterStatusDto[];
  message: string;
}

export interface PaperMetadataPatch {
  title?: string | null;
  title_zh?: string | null;
  authors?: string | null;
  venue?: string | null;
  year?: number | null;
  doi?: string | null;
  abstract_text?: string | null;
  keywords?: string[] | null;
}

export interface AiInboxPlanDto {
  proposals: Proposal[];
  explanation: string;
  engine: string;
  model_id: string;
  thought_summary: string;
  cancelled: boolean;
  acp_status?: AcpSessionStatusDto | null;
}

export interface TranslatorServiceProbeDto {
  available: boolean;
  service: string;
  http_status: number | null;
  latency_ms: number;
  message: string;
  recommendation: string;
}

export interface TranslatorSidecarProbeDto {
  available: boolean;
  resolved_path: string | null;
  engine_kind: string;
  message: string;
}

export interface TranslatePaperResultDto {
  job: TranslationJob;
  paper: Paper;
}

export interface SavedSecretsDto {
  cipher_label: string;
  secrets: Record<string, string>;
}

export interface SecretSlotReceiptDto {
  slot: string;
  saved: boolean;
  cipher_label: string;
  message: string;
}

export interface SidecarInstallProgressDto {
  stage: string;
  method: string;
  source_label: string;
  downloaded_bytes: number;
  total_bytes: number | null;
  percent: number | null;
  speed_bps: number;
  eta_secs: number | null;
  message: string;
}

export interface SidecarInstallResultDto {
  ok: boolean;
  method: string;
  version: string;
  resolved_path: string | null;
  sha256_hex: string | null;
  size_bytes: number;
  probe: TranslatorSidecarProbeDto;
  message: string;
}

export interface RemoteModelsResultDto {
  ok: boolean;
  source: string;
  models: string[];
  message: string;
}

export interface DiagnosticEntryDto {
  seq: number;
  timestamp_utc: string;
  level: string;
  module: string;
  message: string;
  detail: string;
}

export interface DiagnosticSummaryDto {
  session_id: string;
  started_at_utc: string;
  enabled: boolean;
  total_entries: number;
  module_counts: Record<string, number>;
  recent_entries: DiagnosticEntryDto[];
}

export interface DiagnosticExportReceiptDto {
  output_path: string;
  sha256_hex: string;
  byte_len: number;
  entry_count: number;
  session_id: string;
  selected_modules: string[];
}

export function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

export function parseIpcError(err: unknown): RlaIpcError {
  if (typeof err === "string") {
    try {
      const parsed = JSON.parse(err) as RlaIpcError;
      if (parsed && parsed.message) return parsed;
    } catch {
      return { code: "UnknownError", message: err, remediation: "请重试或检查工作区日志。" };
    }
  }
  if (err && typeof err === "object" && "message" in err) {
    const obj = err as { message: unknown; code?: unknown; remediation?: unknown };
    return {
      code: String(obj.code ?? "UnknownError"),
      message: String(obj.message),
      remediation: String(obj.remediation ?? "请查看 rla.jsonl 运行日志。"),
    };
  }
  return { code: "UnknownError", message: String(err), remediation: "请查看 rla.jsonl 运行日志。" };
}

async function callCmd<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  if (isBrowserFallbackMode()) {
    return fallbackInvoke<T>(cmd, args);
  }
  return invoke<T>(cmd, args);
}

export async function getWorkspaceSnapshot(): Promise<WorkspaceSnapshot> {
  return callCmd("get_workspace_snapshot");
}

export async function previewWorkspaceTarget(
  workspaceDir: string,
  options?: { createSubfolder?: boolean; subfolderName?: string },
): Promise<string> {
  return callCmd("preview_workspace_target", {
    workspaceDir,
    createSubfolder: options?.createSubfolder,
    subfolderName: options?.subfolderName,
  });
}

export async function switchWorkspace(
  workspaceDir: string,
  options?: { createSubfolder?: boolean; subfolderName?: string },
): Promise<WorkspaceSnapshot> {
  return callCmd("switch_workspace", {
    workspaceDir,
    createSubfolder: options?.createSubfolder,
    subfolderName: options?.subfolderName,
  });
}

export async function upgradeWorkspaceV1ToV2(workspaceDir: string): Promise<UpgradeWorkspaceResult> {
  return callCmd("upgrade_workspace_v1_to_v2", { workspaceDir });
}

export async function searchPapers(query: string): Promise<Paper[]> {
  return callCmd("search_papers", { query });
}

export async function setReadingStatus(paperId: string, status: ReadingStatus): Promise<Paper> {
  return callCmd("set_reading_status", { paperId, status });
}

export async function toggleInReading(paperId: string): Promise<Paper> {
  return callCmd("toggle_in_reading", { paperId });
}

export async function toggleInDeepRead(paperId: string): Promise<Paper> {
  return callCmd("toggle_in_deep_read", { paperId });
}

export async function toggleStarred(paperId: string): Promise<Paper> {
  return callCmd("toggle_starred", { paperId });
}

export async function updateHandwrittenNote(paperId: string, note: string): Promise<Paper> {
  return callCmd("update_handwritten_note", { paperId, note });
}

export async function updatePaperMetadata(
  paperId: string,
  patch: PaperMetadataPatch,
): Promise<Paper> {
  return callCmd("update_paper_metadata", { paperId, patch });
}

export async function attachLocalPdf(paperId: string, pdfPath: string): Promise<Paper> {
  return callCmd("attach_local_pdf", { paperId, pdfPath });
}

export async function importLocalPaper(pdfPath: string): Promise<Paper> {
  return callCmd("import_local_paper", { pdfPath });
}

export async function readPdfBytes(paperId: string): Promise<ArrayBuffer> {
  return callCmd("read_pdf_bytes", { paperId });
}

export async function upsertHighlight(highlight: PdfHighlight): Promise<PdfHighlight> {
  return callCmd("upsert_highlight", { highlight });
}

export async function deleteHighlight(highlightId: string): Promise<void> {
  return callCmd("delete_highlight", { highlightId });
}

export async function recordReadingActivity(
  dateYmd: string,
  addMinutes: number,
  paperId: string | null,
  addAnnotations: number,
): Promise<ReadingActivityEntry> {
  return callCmd("record_reading_activity", { dateYmd, addMinutes, paperId, addAnnotations });
}

export async function savePreferences(preferences: AppPreferences): Promise<AppPreferences> {
  return callCmd("save_preferences", { preferences });
}

export async function importCustomMedia(sourcePath: string): Promise<CustomMediaMeta> {
  return callCmd("import_custom_media", { sourcePath });
}

export async function readCustomMediaBytes(mediaHash: string): Promise<ArrayBuffer> {
  return callCmd("read_custom_media_bytes", { mediaHash });
}

export async function planInboxClassification(): Promise<Proposal[]> {
  return callCmd("plan_inbox_classification");
}

export async function aiPlanInboxClassification(
  instruction: string,
  turnId?: string | null,
  ephemeralApiKey?: string | null,
): Promise<AiInboxPlanDto> {
  return callCmd("ai_plan_inbox_classification", {
    instruction,
    turnId: turnId ?? null,
    ephemeralApiKey: ephemeralApiKey ?? null,
  });
}

export async function applyProposal(
  proposal: Proposal,
  explicitOutboundConfirmed = false,
): Promise<ExecutionReceipt> {
  return callCmd("apply_proposal", { proposal, explicitOutboundConfirmed });
}

export async function undoOperation(opId: string): Promise<void> {
  return callCmd("undo_operation", { opId });
}

export async function askAiGrounded(question: string, paperIds: string[]): Promise<AiAnswer> {
  return callCmd("ask_ai_grounded", { question, paperIds });
}

export async function previewExport(
  paperIds: string[],
  format: ExportFormat,
  ownership: ExportOwnership,
  obsidianLinks: boolean,
): Promise<ExportPreview> {
  return callCmd("preview_export", { paperIds, format, ownership, obsidianLinks });
}

export async function exportNotesToFile(
  paperIds: string[],
  format: ExportFormat,
  ownership: ExportOwnership,
  obsidianLinks: boolean,
  outputPath: string,
): Promise<ExportReceipt> {
  return callCmd("export_notes_to_file", {
    paperIds,
    format,
    ownership,
    obsidianLinks,
    outputPath,
  });
}

export async function exportPngToFile(
  outputPath: string,
  pngBytes: Uint8Array,
): Promise<ExportReceipt> {
  return callCmd("export_png_to_file", {
    outputPath,
    pngBytes: Array.from(pngBytes),
  });
}

export async function runDoctor(): Promise<DoctorStorageStatus> {
  return callCmd("run_doctor");
}

export async function loadDemoData(): Promise<WorkspaceSnapshot> {
  return callCmd("load_demo_data");
}

export async function attachTranslatedPdf(paperId: string, pdfPath: string): Promise<Paper> {
  return callCmd("attach_translated_pdf", { paperId, pdfPath });
}

export async function readTranslatedPdfBytes(paperId: string): Promise<ArrayBuffer> {
  return callCmd("read_translated_pdf_bytes", { paperId });
}

export async function detectTranslatorSidecar(
  customCliPath?: string,
): Promise<TranslatorSidecarProbeDto> {
  return callCmd("detect_translator_sidecar", { customCliPath });
}

export async function probeTranslatorService(
  service?: string | null,
): Promise<TranslatorServiceProbeDto> {
  return callCmd("probe_translator_service", { service: service ?? null });
}

export async function getSavedSecrets(): Promise<SavedSecretsDto> {
  return callCmd("get_saved_secrets");
}

export async function saveSecretKey(slot: string, value: string): Promise<SecretSlotReceiptDto> {
  return callCmd("save_secret_key", { slot, value });
}

export async function clearSecretKey(slot: string): Promise<SecretSlotReceiptDto> {
  return callCmd("clear_secret_key", { slot });
}

export async function installTranslatorSidecar(
  method: string,
  sourceMode = "auto",
  localZipPath?: string | null,
): Promise<SidecarInstallResultDto> {
  return callCmd("install_translator_sidecar", {
    method,
    sourceMode,
    localZipPath: localZipPath ?? null,
  });
}

export async function cancelSidecarInstall(): Promise<boolean> {
  return callCmd("cancel_sidecar_install");
}

export async function subscribeSidecarProgress(
  handler: (ev: SidecarInstallProgressDto) => void,
): Promise<() => void> {
  if (!isBrowserFallbackMode() && isTauriRuntime()) {
    return listen<SidecarInstallProgressDto>("sidecar://install-progress", (event) => {
      handler(event.payload);
    });
  }
  const onDom = (ev: Event) => {
    const custom = ev as CustomEvent<SidecarInstallProgressDto>;
    if (custom.detail) handler(custom.detail);
  };
  window.addEventListener("rla-sidecar-progress", onDom);
  return () => {
    window.removeEventListener("rla-sidecar-progress", onDom);
  };
}

export async function fetchRemoteModels(
  baseUrl: string,
  apiKey: string | null | undefined,
  protocol: string,
  slot?: string | null,
): Promise<RemoteModelsResultDto> {
  return callCmd("fetch_remote_models", {
    baseUrl,
    apiKey: apiKey ?? null,
    protocol,
    slot: slot ?? null,
  });
}

export async function translatePaperPdf(
  paperId: string,
  ephemeralApiKey?: string | null,
): Promise<TranslatePaperResultDto> {
  return callCmd("translate_paper_pdf", { paperId, ephemeralApiKey });
}

export async function cancelPaperTranslation(): Promise<boolean> {
  return callCmd("cancel_paper_translation");
}

export async function subscribeTranslationProgress(
  handler: (ev: TranslationProgressDto) => void,
): Promise<() => void> {
  if (!isBrowserFallbackMode() && isTauriRuntime()) {
    return listen<TranslationProgressDto>("translator://progress", (event) => {
      handler(event.payload);
    });
  }
  const onDom = (ev: Event) => {
    const custom = ev as CustomEvent<TranslationProgressDto>;
    if (custom.detail) handler(custom.detail);
  };
  window.addEventListener("rla-translation-progress", onDom);
  return () => {
    window.removeEventListener("rla-translation-progress", onDom);
  };
}

export async function probeZoteroLocal(port?: number): Promise<ZoteroProbeDto> {
  return callCmd("probe_zotero_local", { port });
}

export async function previewZoteroLibrary(port?: number): Promise<ZoteroPreviewDto> {
  return callCmd("preview_zotero_library", { port });
}

export async function importZoteroSelection(
  request: ZoteroImportRequestDto,
): Promise<ZoteroImportReceiptDto> {
  return callCmd("import_zotero_selection", { request });
}

export async function acpProbeAndListModels(
  command?: string,
  forceNew = false,
): Promise<AcpProbeResultDto> {
  return callCmd("acp_probe_and_list_models", { command, forceNew });
}

export async function acpGetSessionStatus(): Promise<AcpSessionStatusDto> {
  return callCmd("acp_get_session_status");
}

export async function acpResetSession(): Promise<void> {
  return callCmd("acp_reset_session");
}

export async function acpCancelTurn(): Promise<boolean> {
  return callCmd("acp_cancel_turn");
}

export async function acpSetConfigOption(
  configId: string,
  value: string,
): Promise<AcpSessionStatusDto> {
  return callCmd("acp_set_config_option", { configId, value });
}

export async function detectAcpAdapters(): Promise<AcpAdapterStatusDto[]> {
  return callCmd("detect_acp_adapters");
}

export async function installAcpAdapter(adapterId: string): Promise<AcpAdapterInstallResultDto> {
  return callCmd("install_acp_adapter", { adapterId });
}

export interface ScienceSkillItemDto {
  id: string;
  name: string;
  group: string;
  group_label: string;
  description: string;
  skill_md_path: string;
  enabled: boolean;
}

export interface ScienceSkillsStatusDto {
  installed: boolean;
  source: string;
  install_dir: string | null;
  version: string | null;
  uv_available: boolean;
  uv_path: string | null;
  git_available: boolean;
  skill_count: number;
  skills: ScienceSkillItemDto[];
  status_text: string;
}

export interface ScienceSkillsInstallResultDto {
  success: boolean;
  status: ScienceSkillsStatusDto;
  message: string;
}

export interface ExternalPaperDto {
  external_id: string;
  source: "openalex" | "arxiv";
  title: string;
  authors: string;
  venue: string;
  year: number;
  doi: string;
  abstract_text: string;
  keywords: string[];
  url: string;
  pdf_url: string | null;
  cited_by_count: number | null;
}

export interface ExternalSearchResultDto {
  query: string;
  source: string;
  papers: ExternalPaperDto[];
  warnings: string[];
}

export interface OnlineMetadataEnrichResultDto {
  updated: boolean;
  source: string;
  updated_fields: string[];
  paper: Paper;
  message: string;
}

export async function detectScienceSkills(): Promise<ScienceSkillsStatusDto> {
  return callCmd("detect_science_skills");
}

export async function installScienceSkills(): Promise<ScienceSkillsInstallResultDto> {
  return callCmd("install_science_skills");
}

export async function searchExternalLiterature(
  query: string,
  source: "all" | "openalex" | "arxiv" = "all",
  limit = 12,
): Promise<ExternalSearchResultDto> {
  return callCmd("search_external_literature", { query, source, limit });
}

export async function enrichPaperMetadataOnline(
  paperId: string,
): Promise<OnlineMetadataEnrichResultDto> {
  return callCmd("enrich_paper_metadata_online", { paperId });
}

export async function importExternalPaper(
  paper: ExternalPaperDto,
  downloadOaPdf = true,
): Promise<Paper> {
  return callCmd("import_external_paper", { paper, downloadOaPdf });
}

export async function acpAskGrounded(
  question: string,
  paperIds: string[],
  turnId?: string,
  extraInstructions?: string | null,
  paperFullText?: string | null,
): Promise<AcpAnswerDto> {
  return callCmd("acp_ask_grounded", {
    question,
    paperIds,
    turnId,
    extraInstructions: extraInstructions ?? null,
    paperFullText: paperFullText ?? null,
  });
}

export interface ChatTurnMessageDto {
  role: "user" | "assistant";
  content: string;
  image_data_url?: string | null;
}

export interface HttpAnswerDto {
  answer: string;
  thought_summary: string;
  cited_papers: string[];
  model_id: string;
  cancelled: boolean;
}

export interface LocalGatewayItemDto {
  id: string;
  kind: string;
  label: string;
  base_url: string;
  protocol: string;
  supported_protocols: string[];
  port: number;
  pid: number | null;
  process_name: string | null;
  detected_via: "process_socket" | "config_file" | "saved" | "port_probe" | string;
  running: boolean;
  requires_auth: boolean;
  latency_ms: number | null;
  models: string[];
  model_count: number;
  status_message: string;
}

export interface LocalGatewayProbeReportDto {
  scanned_at_ms: number;
  gateways: LocalGatewayItemDto[];
  message: string;
}

export interface ChatSessionSummary {
  id: string;
  scope_key: string;
  title: string;
  model_id: string;
  created_at_utc: string;
  updated_at_utc: string;
  message_count: number;
}

export interface StoredChatMessage {
  id: string;
  session_id: string;
  role: string;
  content: string;
  thought_summary: string;
  cited_papers: string[];
  proposal_json: string | null;
  applied_op_id: string | null;
  iui_mode: boolean;
  elapsed_secs: number;
  has_image: boolean;
  created_at_utc: string;
}

export async function openExternalUrl(url: string): Promise<void> {
  if (!isTauriRuntime() || isBrowserFallbackMode()) {
    window.open(url, "_blank", "noopener,noreferrer");
    return;
  }
  return callCmd("open_external_url", { url });
}

export async function probeLocalGateways(
  ephemeralToken?: string | null,
): Promise<LocalGatewayProbeReportDto> {
  return callCmd("probe_local_gateways", {
    ephemeralToken: ephemeralToken ?? null,
  });
}

export async function httpCancelTurn(turnId?: string | null): Promise<boolean> {
  return callCmd("http_cancel_turn", { turnId: turnId ?? null });
}

export async function listChatSessions(scopeKey?: string | null): Promise<ChatSessionSummary[]> {
  return callCmd("list_chat_sessions", { scopeKey: scopeKey ?? null });
}

export async function getChatSessionMessages(sessionId: string): Promise<StoredChatMessage[]> {
  return callCmd("get_chat_session_messages", { sessionId });
}

export async function saveChatSession(
  session: ChatSessionSummary,
  messages: StoredChatMessage[],
): Promise<ChatSessionSummary> {
  return callCmd("save_chat_session", { session, messages });
}

export async function deleteChatSession(sessionId: string): Promise<void> {
  return callCmd("delete_chat_session", { sessionId });
}

export async function httpAskGrounded(
  question: string,
  paperIds: string[],
  extraInstructions?: string | null,
  ephemeralApiKey?: string | null,
  paperFullText?: string | null,
  opts?: {
    history?: ChatTurnMessageDto[];
    turnId?: string | null;
    pageImageDataUrl?: string | null;
    pdfContextNote?: string | null;
  },
): Promise<HttpAnswerDto> {
  return callCmd("http_ask_grounded", {
    question,
    paperIds,
    history: opts?.history ?? [],
    turnId: opts?.turnId ?? null,
    extraInstructions: extraInstructions ?? null,
    ephemeralApiKey: ephemeralApiKey ?? null,
    paperFullText: paperFullText ?? null,
    pageImageDataUrl: opts?.pageImageDataUrl ?? null,
    pdfContextNote: opts?.pdfContextNote ?? null,
  });
}

export async function subscribeAcpStream(
  handler: (ev: AcpStreamEventDto) => void,
): Promise<() => void> {
  if (!isBrowserFallbackMode() && isTauriRuntime()) {
    return listen<AcpStreamEventDto>("acp://stream", (event) => {
      handler(event.payload);
    });
  }
  const onDom = (ev: Event) => {
    const custom = ev as CustomEvent<AcpStreamEventDto>;
    if (custom.detail) handler(custom.detail);
  };
  window.addEventListener("rla-acp-stream", onDom);
  return () => {
    window.removeEventListener("rla-acp-stream", onDom);
  };
}

export async function getDiagnosticsSummary(): Promise<DiagnosticSummaryDto> {
  return callCmd("get_diagnostics_summary");
}

export async function recordFrontendDiagnostic(
  module: string,
  level: string,
  message: string,
  detail?: string | null,
): Promise<void> {
  return callCmd("record_frontend_diagnostic", {
    module,
    level,
    message,
    detail: detail ?? null,
  });
}

export async function clearSessionDiagnostics(): Promise<void> {
  return callCmd("clear_session_diagnostics");
}

export async function exportDiagnosticLog(
  modules: string[],
  outputPath: string,
): Promise<DiagnosticExportReceiptDto> {
  return callCmd("export_diagnostic_log", { modules, outputPath });
}

export async function saveUiSessionState(state: Record<string, unknown>): Promise<void> {
  return callCmd("save_ui_session_state", { state });
}

export async function takeHibernatedUiState(): Promise<Record<string, unknown> | null> {
  return callCmd("take_hibernated_ui_state");
}

export async function pickLocalPdfDialog(): Promise<string | null> {
  if (!isTauriRuntime()) return null;
  const selected = await open({
    multiple: false,
    title: "选择本机 PDF 文献",
    filters: [{ name: "PDF 文档", extensions: ["pdf"] }],
  });
  return typeof selected === "string" ? selected : null;
}

export async function pickLocalZipDialog(): Promise<string | null> {
  if (!isTauriRuntime()) return null;
  const selected = await open({
    multiple: false,
    title: "选择本地 PDFMathTranslate / pdf2zh 压缩包",
    filters: [{ name: "ZIP 压缩包", extensions: ["zip"] }],
  });
  return typeof selected === "string" ? selected : null;
}

export async function pickCustomMediaDialog(): Promise<string | null> {
  if (!isTauriRuntime()) return null;
  const selected = await open({
    multiple: false,
    title: "导入本地背景图片或视频",
    filters: [{ name: "图片或视频", extensions: ["png", "jpg", "jpeg", "webp", "gif", "mp4", "webm"] }],
  });
  return typeof selected === "string" ? selected : null;
}

export async function pickWorkspaceDirDialog(): Promise<string | null> {
  if (!isTauriRuntime()) return null;
  const selected = await open({
    directory: true,
    multiple: false,
    title: "切换或新建本地 RLA 工作区目录",
  });
  return typeof selected === "string" ? selected : null;
}

export async function pickSaveExportDialog(
  defaultFileName: string,
  ext: string,
): Promise<string | null> {
  if (!isTauriRuntime()) return null;
  const selected = await save({
    title: "导出笔记至新文件（不覆盖已有文件）",
    defaultPath: defaultFileName,
    filters: [{ name: ext.toUpperCase(), extensions: [ext] }],
  });
  return typeof selected === "string" ? selected : null;
}

export async function pickSaveDiagnosticDialog(defaultFileName: string): Promise<string | null> {
  if (!isTauriRuntime()) return null;
  const selected = await save({
    title: "导出本次会话诊断日志（新建排他 JSON 文件）",
    defaultPath: defaultFileName,
    filters: [{ name: "JSON", extensions: ["json"] }],
  });
  return typeof selected === "string" ? selected : null;
}
