//! Pure domain types, policies, error codes, and proposal contracts for RLA.
//!
//! This crate performs zero filesystem, SQLite, or network IO.

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use thiserror::Error;

/// Compute lowercase hex SHA-256 digest of a byte slice.
pub fn compute_sha256_hex(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    let digest = hasher.finalize();
    let mut hex = String::with_capacity(digest.len() * 2);
    for b in digest {
        use std::fmt::Write as _;
        let _ = write!(&mut hex, "{b:02x}");
    }
    hex
}

#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct PaperId(pub String);

#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct CategoryId(pub String);

#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct OpId(pub String);

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ReadingStatus {
    Unread,
    Read,
    DeepRead,
}

impl ReadingStatus {
    pub fn label_zh(self) -> &'static str {
        match self {
            Self::Unread => "未读",
            Self::Read => "已读",
            Self::DeepRead => "精读",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum RiskLevel {
    /// Local reversible state updates (e.g. category tagging, derived note generation).
    LocalReversible,
    /// Outbound cloud transfer or overwriting existing user targets; requires explicit review.
    ExplicitReviewRequired,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ExportFormat {
    Markdown,
    PrintHtml,
    Bibtex,
    CslJson,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ExportOwnership {
    Merged,
    HandwrittenOnly,
    GeneratedOnly,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Category {
    pub id: CategoryId,
    pub name: String,
    #[serde(default)]
    pub parent_id: Option<CategoryId>,
    pub inclusion_rule: String,
    pub exemplars: Vec<PaperId>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct TaxonomyPolicy {
    pub min_cluster_for_new_category: usize,
    pub max_categories_per_paper: usize,
    pub allow_free_tags: bool,
}

impl Default for TaxonomyPolicy {
    fn default() -> Self {
        Self {
            min_cluster_for_new_category: 3,
            max_categories_per_paper: 2,
            allow_free_tags: true,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct EvidenceAnchor {
    pub id: String,
    pub label: String,
    pub value: String,
    pub page: u32,
    pub verified_by_human: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum HighlightSide {
    Original,
    Translated,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum HighlightColor {
    Amber,
    Terracotta,
    Sage,
    Rose,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NormRect {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PdfHighlight {
    pub id: String,
    pub paper_id: PaperId,
    pub side: HighlightSide,
    pub page: u32,
    pub color: HighlightColor,
    #[serde(default)]
    pub rects_norm: Vec<NormRect>,
    pub quote: String,
    #[serde(default)]
    pub comment: String,
    pub created_at_utc: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ReadingActivityEntry {
    pub date_ymd: String,
    pub minutes: u32,
    #[serde(default)]
    pub paper_ids: Vec<PaperId>,
    pub annotations: u32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct CustomMediaMeta {
    pub media_hash: String,
    pub media_name: String,
    pub media_type: String,
    pub mime_type: String,
    pub byte_len: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum TranslationJobStatus {
    Queued,
    Running,
    Completed,
    Failed,
    Cancelled,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct TranslationJob {
    pub id: String,
    pub paper_id: PaperId,
    pub service: String,
    pub output_layout: String,
    pub status: TranslationJobStatus,
    pub output_pdf_path: Option<String>,
    pub error_message: Option<String>,
    pub created_at_utc: String,
    pub updated_at_utc: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CustomThemeConfig {
    pub media_type: String,
    pub media_hash: Option<String>,
    pub media_name: String,
    pub gradient_preset: String,
    pub filter_mode: String,
    pub grain: u32,
    pub blur_px: u32,
    pub veil_opacity: u32,
    pub accent_hex: String,
    pub detected_luma: Option<f64>,
    pub persisted_local: bool,
}

impl Default for CustomThemeConfig {
    fn default() -> Self {
        Self {
            media_type: "gradient".to_string(),
            media_hash: None,
            media_name: String::new(),
            gradient_preset: "blueleak".to_string(),
            filter_mode: "veil".to_string(),
            grain: 18,
            blur_px: 0,
            veil_opacity: 14,
            accent_hex: "#18688c".to_string(),
            detected_luma: None,
            persisted_local: false,
        }
    }
}

fn default_agent_mode() -> String {
    "gateway".to_string()
}

fn default_gateway_kind() -> String {
    "auto".to_string()
}

fn default_gateway_protocol() -> String {
    "openai".to_string()
}

fn default_gateway_base_url() -> String {
    "http://127.0.0.1:3425/v1".to_string()
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct AgentConfig {
    pub mode: String,
    pub gateway_kind: String,
    pub gateway_protocol: String,
    pub gateway_base_url: String,
    pub gateway_model: String,
    pub triage_model: String,
    pub acp_agent: String,
    pub acp_command: String,
    pub acp_model: String,
    pub local_engine: String,
    pub local_endpoint_url: String,
    pub local_model: String,
    pub custom_protocol: String,
    pub custom_base_url: String,
    pub custom_model: String,
    pub thinking_effort: u32,
    pub approval_mode: String,
    pub anti_fragment: bool,
    pub mcp_server_enabled: bool,
    pub min_cluster: u32,
    pub max_categories: u32,
    pub intelligent_ui_enabled: bool,
    pub science_skills_enabled: bool,
    pub enabled_science_skill_groups: Vec<String>,
    pub enabled_science_skills: Vec<String>,
    #[serde(default = "default_true")]
    pub share_pdf_text_in_reading_ai: bool,
}

impl Default for AgentConfig {
    fn default() -> Self {
        Self {
            mode: default_agent_mode(),
            gateway_kind: default_gateway_kind(),
            gateway_protocol: default_gateway_protocol(),
            gateway_base_url: default_gateway_base_url(),
            gateway_model: String::new(),
            triage_model: String::new(),
            acp_agent: "dsh".to_string(),
            acp_command: "dsh --profile acp".to_string(),
            acp_model: "claude-sonnet-4-5".to_string(),
            local_engine: "ollama".to_string(),
            local_endpoint_url: "http://127.0.0.1:11434".to_string(),
            local_model: "qwen2.5:14b".to_string(),
            custom_protocol: "openai".to_string(),
            custom_base_url: "https://api.openai.com/v1".to_string(),
            custom_model: "gpt-4.1-mini".to_string(),
            thinking_effort: 2,
            approval_mode: "propose".to_string(),
            anti_fragment: true,
            mcp_server_enabled: true,
            min_cluster: 3,
            max_categories: 2,
            intelligent_ui_enabled: false,
            science_skills_enabled: false,
            enabled_science_skill_groups: vec!["literature".to_string()],
            enabled_science_skills: Vec::new(),
            share_pdf_text_in_reading_ai: true,
        }
    }
}

fn default_acp_bridge_agent() -> String {
    "inherit".to_string()
}

fn default_one() -> u32 {
    1
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct TranslatorConfig {
    pub enabled: bool,
    pub service: String,
    pub output_layout: String,
    pub sidecar_mode: String,
    pub custom_cli_path: String,
    pub auto_detect_sibling: bool,
    pub ollama_url: String,
    pub ollama_model: String,
    pub deepseek_url: String,
    pub deepseek_model: String,
    pub openai_url: String,
    pub openai_model: String,
    pub deepl_tier: String,
    #[serde(default = "default_true")]
    pub skip_auto_glossary: bool,
    #[serde(default = "default_true")]
    pub deepseek_disable_thinking: bool,
    #[serde(default = "default_acp_bridge_agent")]
    pub acp_bridge_agent: String,
    #[serde(default)]
    pub acp_bridge_command: String,
    #[serde(default)]
    pub acp_bridge_model: String,
    #[serde(default = "default_one")]
    pub acp_bridge_qps: u32,
}

impl Default for TranslatorConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            service: "ollama".to_string(),
            output_layout: "mono".to_string(),
            sidecar_mode: "builtin-sidecar-r4".to_string(),
            custom_cli_path: String::new(),
            auto_detect_sibling: true,
            ollama_url: "http://127.0.0.1:11434".to_string(),
            ollama_model: "qwen2.5:14b".to_string(),
            deepseek_url: "https://api.deepseek.com/v1".to_string(),
            deepseek_model: "deepseek-flash".to_string(),
            openai_url: "https://api.openai.com/v1".to_string(),
            openai_model: "gpt-4.1-mini".to_string(),
            deepl_tier: "free".to_string(),
            skip_auto_glossary: true,
            deepseek_disable_thinking: true,
            acp_bridge_agent: default_acp_bridge_agent(),
            acp_bridge_command: String::new(),
            acp_bridge_model: String::new(),
            acp_bridge_qps: 1,
        }
    }
}

fn default_true() -> bool {
    true
}

/// Non-secret user preferences persisted in SQLite (`preferences` table).
/// API keys are intentionally excluded and reserved for OS credential storage in Phase R4.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct AppPreferences {
    pub theme: String,
    pub follow_system_theme: bool,
    pub visual_theme: String,
    pub bg_motion: f64,
    pub latin_font: String,
    pub cjk_font: String,
    pub ui_size: u32,
    pub read_leading: f64,
    pub pangu_spacing: bool,
    pub pdf_warm_paper_in_dark: bool,
    pub custom_theme: CustomThemeConfig,
    pub agent_config: AgentConfig,
    pub translator_config: TranslatorConfig,
    pub zotero_enabled: bool,
    pub zotero_port: String,
    pub auto_jasminum: bool,
    pub obsidian_vault: String,
    pub onboarding_done: bool,
    #[serde(default = "default_true")]
    pub diagnostic_session_logging: bool,
    #[serde(default = "default_true")]
    pub check_updates_on_startup: bool,
    #[serde(default)]
    pub close_to_tray: bool,
}

impl Default for AppPreferences {
    fn default() -> Self {
        Self {
            theme: "light".to_string(),
            follow_system_theme: false,
            visual_theme: "ascii-grass".to_string(),
            bg_motion: 0.22,
            latin_font: "Source Serif 4".to_string(),
            cjk_font: "Noto Serif SC".to_string(),
            ui_size: 14,
            read_leading: 1.75,
            pangu_spacing: true,
            pdf_warm_paper_in_dark: false,
            custom_theme: CustomThemeConfig::default(),
            agent_config: AgentConfig::default(),
            translator_config: TranslatorConfig::default(),
            zotero_enabled: false,
            zotero_port: "23119".to_string(),
            auto_jasminum: true,
            obsidian_vault: String::new(),
            onboarding_done: false,
            diagnostic_session_logging: true,
            check_updates_on_startup: true,
            close_to_tray: false,
        }
    }
}

impl AppPreferences {
    pub fn sanitize(&mut self) {
        if self.theme != "dark" && self.theme != "light" {
            self.theme = "light".to_string();
        }
        self.bg_motion = self.bg_motion.clamp(0.0, 1.0);
        self.ui_size = self.ui_size.clamp(12, 20);
        self.read_leading = self.read_leading.clamp(1.3, 2.4);
        self.custom_theme.grain = self.custom_theme.grain.min(100);
        self.custom_theme.blur_px = self.custom_theme.blur_px.min(48);
        self.custom_theme.veil_opacity = self.custom_theme.veil_opacity.min(95);
        if !matches!(
            self.agent_config.mode.as_str(),
            "gateway" | "custom" | "local" | "acp"
        ) {
            self.agent_config.mode = default_agent_mode();
        }
        if !matches!(
            self.agent_config.gateway_protocol.as_str(),
            "openai" | "anthropic" | "ollama"
        ) {
            self.agent_config.gateway_protocol = default_gateway_protocol();
        }
        if !matches!(
            self.agent_config.gateway_kind.as_str(),
            "auto" | "magpie" | "cc-switch" | "ollama" | "lmstudio" | "llamacpp" | "generic"
        ) {
            self.agent_config.gateway_kind = default_gateway_kind();
        }
        if self.agent_config.custom_protocol != "anthropic" {
            self.agent_config.custom_protocol = "openai".to_string();
        }
        self.agent_config.thinking_effort = self.agent_config.thinking_effort.min(4);
        self.agent_config.min_cluster = self.agent_config.min_cluster.clamp(2, 5);
        self.agent_config.max_categories = self.agent_config.max_categories.clamp(1, 3);
        self.translator_config.acp_bridge_qps = self.translator_config.acp_bridge_qps.clamp(1, 2);
        if !matches!(
            self.translator_config.acp_bridge_agent.as_str(),
            "inherit" | "dsh" | "codex" | "claude" | "gemini" | "custom"
        ) {
            self.translator_config.acp_bridge_agent = default_acp_bridge_agent();
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Paper {
    pub id: PaperId,
    pub title: String,
    pub title_zh: String,
    pub authors: String,
    pub venue: String,
    pub year: u16,
    pub doi: String,
    #[serde(default)]
    pub url: String,
    pub categories: Vec<CategoryId>,
    pub tags: Vec<String>,
    pub reading: ReadingStatus,
    pub reading_confirmed_at: Option<String>,
    #[serde(default)]
    pub starred: bool,
    #[serde(default)]
    pub in_reading: bool,
    #[serde(default)]
    pub in_deep_read: bool,
    #[serde(default)]
    pub pdf_path: Option<String>,
    #[serde(default)]
    pub translated_pdf_path: Option<String>,
    #[serde(default)]
    pub abstract_text: String,
    #[serde(default)]
    pub keywords: Vec<String>,
    pub handwritten_note: String,
    pub evidence: Vec<EvidenceAnchor>,
}

/// Safe bibliographic patch for offline/user-initiated metadata enrichment.
/// Explicitly excludes `handwritten_note`, `pdf_path`, `categories`, and reading state.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct PaperMetadataPatch {
    pub title: Option<String>,
    pub title_zh: Option<String>,
    pub authors: Option<String>,
    pub venue: Option<String>,
    pub year: Option<u16>,
    pub doi: Option<String>,
    pub url: Option<String>,
    pub abstract_text: Option<String>,
    pub keywords: Option<Vec<String>>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum ProposalKind {
    AssignCategories {
        assignments: Vec<(PaperId, Vec<CategoryId>, Vec<String>)>,
    },
    CreateCategoryCluster {
        new_category: Category,
        member_papers: Vec<PaperId>,
    },
    ImportPaper {
        paper: Box<Paper>,
    },
    BatchImport {
        categories: Vec<Category>,
        papers: Vec<Paper>,
    },
    PublishObsidian {
        paper_ids: Vec<PaperId>,
    },
    SyncNotionOutbound {
        paper_ids: Vec<PaperId>,
        allowlisted_fields: Vec<String>,
    },
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Proposal {
    pub id: String,
    pub title: String,
    pub summary: String,
    pub target_description: String,
    pub risk: RiskLevel,
    pub plan_digest_hex: String,
    pub diff_preview: String,
    pub kind: ProposalKind,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ErrorCode {
    NotFound,
    InvalidInput,
    StorageSchemaMismatch,
    StorageIntegrityError,
    IoError,
    TargetAlreadyExists,
    HandwrittenOwnershipProtected,
    NotionOutboundBlocked,
    TaxonomyThresholdNotMet,
    UndoUnavailable,
    ExternalConnectorOffline,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, Error)]
#[error("[{code:?}] {message} (remediation: {remediation})")]
pub struct RlaError {
    pub code: ErrorCode,
    pub op_id: Option<OpId>,
    pub message: String,
    pub remediation: String,
}

impl RlaError {
    pub fn new(code: ErrorCode, message: impl Into<String>, remediation: impl Into<String>) -> Self {
        Self {
            code,
            op_id: None,
            message: message.into(),
            remediation: remediation.into(),
        }
    }

    pub fn with_op(mut self, op_id: OpId) -> Self {
        self.op_id = Some(op_id);
        self
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DoctorStorageStatus {
    pub backend: String,
    pub schema_version: u32,
    pub integrity_ok: bool,
    pub paper_count: usize,
    pub category_count: usize,
    pub op_log_count: usize,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ExportReceipt {
    pub format: ExportFormat,
    pub ownership: ExportOwnership,
    pub paper_count: usize,
    pub byte_len: usize,
    pub sha256_hex: String,
    pub output_path: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ChatSessionSummary {
    pub id: String,
    pub scope_key: String,
    pub title: String,
    #[serde(default)]
    pub model_id: String,
    pub created_at_utc: String,
    pub updated_at_utc: String,
    #[serde(default)]
    pub message_count: usize,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct StoredChatMessage {
    pub id: String,
    pub session_id: String,
    pub role: String,
    pub content: String,
    #[serde(default)]
    pub thought_summary: String,
    #[serde(default)]
    pub cited_papers: Vec<String>,
    #[serde(default)]
    pub proposal_json: Option<String>,
    #[serde(default)]
    pub applied_op_id: Option<String>,
    #[serde(default)]
    pub iui_mode: bool,
    #[serde(default)]
    pub elapsed_secs: u32,
    #[serde(default)]
    pub has_image: bool,
    pub created_at_utc: String,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_taxonomy_policy_prevents_single_paper_category_explosion() {
        let policy = TaxonomyPolicy::default();
        assert_eq!(policy.min_cluster_for_new_category, 3);
        assert_eq!(policy.max_categories_per_paper, 2);
        assert!(policy.allow_free_tags);
    }

    #[test]
    fn compute_sha256_hex_matches_known_vector() {
        assert_eq!(
            compute_sha256_hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn agent_config_and_preferences_sanitize_clamp_ranges() {
        let mut prefs = AppPreferences::default();
        assert_eq!(prefs.agent_config.mode, "gateway");
        assert_eq!(prefs.agent_config.gateway_kind, "auto");
        assert_eq!(prefs.agent_config.gateway_protocol, "openai");
        assert_eq!(prefs.agent_config.custom_protocol, "openai");
        assert!(prefs.agent_config.mcp_server_enabled);
        assert_eq!(prefs.agent_config.min_cluster, 3);
        assert_eq!(prefs.agent_config.max_categories, 2);
        assert!(prefs.agent_config.share_pdf_text_in_reading_ai);
        assert!(!prefs.pdf_warm_paper_in_dark);
        assert!(prefs.diagnostic_session_logging);
        assert!(!prefs.close_to_tray);
        assert_eq!(prefs.translator_config.deepseek_model, "deepseek-flash");
        assert!(prefs.translator_config.skip_auto_glossary);
        assert!(prefs.translator_config.deepseek_disable_thinking);
        assert_eq!(prefs.translator_config.acp_bridge_agent, "inherit");
        assert_eq!(prefs.translator_config.acp_bridge_qps, 1);

        prefs.agent_config.mode = "legacy-invalid".to_string();
        prefs.agent_config.gateway_kind = "unknown".to_string();
        prefs.agent_config.gateway_protocol = "unknown".to_string();
        prefs.agent_config.custom_protocol = "unknown".to_string();
        prefs.agent_config.thinking_effort = 9;
        prefs.agent_config.min_cluster = 0;
        prefs.agent_config.max_categories = 9;
        prefs.translator_config.acp_bridge_agent = "invalid-runner".to_string();
        prefs.translator_config.acp_bridge_qps = 9;
        prefs.sanitize();

        assert_eq!(prefs.agent_config.mode, "gateway");
        assert_eq!(prefs.agent_config.gateway_kind, "auto");
        assert_eq!(prefs.agent_config.gateway_protocol, "openai");
        assert_eq!(prefs.agent_config.custom_protocol, "openai");
        assert_eq!(prefs.agent_config.thinking_effort, 4);
        assert_eq!(prefs.agent_config.min_cluster, 2);
        assert_eq!(prefs.agent_config.max_categories, 3);
        assert_eq!(prefs.translator_config.acp_bridge_agent, "inherit");
        assert_eq!(prefs.translator_config.acp_bridge_qps, 2);
    }
}
