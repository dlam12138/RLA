import { invoke } from "@tauri-apps/api/core";
import { open, save } from "@tauri-apps/plugin-dialog";

export type ReadingStatus = "Unread" | "Read" | "DeepRead";
export type ExportFormat = "Markdown" | "PrintHtml" | "Bibtex" | "CslJson";
export type ExportOwnership = "Merged" | "HandwrittenOnly" | "GeneratedOnly";
export type RiskLevel = "LocalReversible" | "ExplicitReviewRequired";

export interface EvidenceAnchor {
  id: string;
  label: string;
  value: string;
  page: number;
  verified_by_human: boolean;
}

export interface Paper {
  id: string;
  title: string;
  title_zh: string;
  authors: string;
  venue: string;
  year: number;
  doi: string;
  categories: string[];
  tags: string[];
  reading: ReadingStatus;
  reading_confirmed_at: string | null;
  starred: boolean;
  pdf_path: string | null;
  handwritten_note: string;
  evidence: EvidenceAnchor[];
}

export interface Category {
  id: string;
  name: string;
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
  categories: Category[];
  papers: Paper[];
  op_logs: OpLogEntry[];
  doctor: DoctorStorageStatus;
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

export function getWorkspaceSnapshot(): Promise<WorkspaceSnapshot> {
  return invoke("get_workspace_snapshot");
}

export function switchWorkspace(workspaceDir: string): Promise<WorkspaceSnapshot> {
  return invoke("switch_workspace", { workspaceDir });
}

export function searchPapers(query: string): Promise<Paper[]> {
  return invoke("search_papers", { query });
}

export function setReadingStatus(paperId: string, status: ReadingStatus): Promise<Paper> {
  return invoke("set_reading_status", { paperId, status });
}

export function toggleStarred(paperId: string): Promise<Paper> {
  return invoke("toggle_starred", { paperId });
}

export function updateHandwrittenNote(paperId: string, note: string): Promise<Paper> {
  return invoke("update_handwritten_note", { paperId, note });
}

export function attachLocalPdf(paperId: string, pdfPath: string): Promise<Paper> {
  return invoke("attach_local_pdf", { paperId, pdfPath });
}

export function readPdfBytes(paperId: string): Promise<ArrayBuffer> {
  return invoke<ArrayBuffer>("read_pdf_bytes", { paperId });
}

export function planInboxClassification(): Promise<Proposal[]> {
  return invoke("plan_inbox_classification");
}

export function applyProposal(
  proposal: Proposal,
  explicitOutboundConfirmed: boolean,
): Promise<ExecutionReceipt> {
  return invoke("apply_proposal", { proposal, explicitOutboundConfirmed });
}

export function undoOperation(opId: string): Promise<void> {
  return invoke("undo_operation", { opId });
}

export function askAiGrounded(question: string, paperIds: string[]): Promise<AiAnswer> {
  return invoke("ask_ai_grounded", { question, paperIds });
}

export function previewExport(
  paperIds: string[],
  format: ExportFormat,
  ownership: ExportOwnership,
  obsidianLinks: boolean,
): Promise<ExportPreview> {
  return invoke("preview_export", { paperIds, format, ownership, obsidianLinks });
}

export function exportNotesToFile(
  paperIds: string[],
  format: ExportFormat,
  ownership: ExportOwnership,
  obsidianLinks: boolean,
  outputPath: string,
): Promise<ExportReceipt> {
  return invoke("export_notes_to_file", {
    paperIds,
    format,
    ownership,
    obsidianLinks,
    outputPath,
  });
}

export function runDoctor(): Promise<DoctorStorageStatus> {
  return invoke("run_doctor");
}

export async function pickLocalPdfDialog(): Promise<string | null> {
  const chosen = await open({
    multiple: false,
    directory: false,
    filters: [{ name: "PDF Documents", extensions: ["pdf"] }],
  });
  return typeof chosen === "string" ? chosen : null;
}

export async function pickWorkspaceDirDialog(): Promise<string | null> {
  const chosen = await open({
    multiple: false,
    directory: true,
  });
  return typeof chosen === "string" ? chosen : null;
}

export async function pickSaveExportDialog(
  defaultFilename: string,
  ext: string,
): Promise<string | null> {
  const chosen = await save({
    defaultPath: defaultFilename,
    filters: [{ name: ext.toUpperCase(), extensions: [ext] }],
  });
  return typeof chosen === "string" ? chosen : null;
}
