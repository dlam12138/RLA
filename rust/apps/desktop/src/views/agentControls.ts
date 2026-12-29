import {
  acpProbeAndListModels,
  acpSetConfigOption,
  fetchRemoteModels,
  isTauriRuntime,
  type AcpConfigOptionDto,
  type AcpProbeResultDto,
} from "../ipc";
import { getState, showToast } from "../state/store";
import { escapeAttr, escapeHtml } from "../utils/html";
import {
  getActiveAgentBucket,
  getActiveAgentModelId,
  persistPreferencesSafe,
  syncDockPrivacyBadgeText,
  updateGlobalBadges,
} from "./navigation";

export interface ModelCatalogItem {
  id: string;
  label: string;
  ctx: string;
  reasoning: boolean;
}

export const EFFORT_STOPS = [
  { key: "off", label: "关闭", param: "none" },
  { key: "low", label: "低", param: "low" },
  { key: "medium", label: "均衡", param: "medium" },
  { key: "high", label: "深度", param: "high" },
  { key: "max", label: "极深", param: "max" },
] as const;

export const OFFICIAL_MODEL_CATALOGS: Record<string, ModelCatalogItem[]> = {
  "acp:dsh": [
    { id: "deepseek-flash", label: "deepseek-flash", ctx: "1M", reasoning: true },
    { id: "deepseek-v4-pro", label: "deepseek-v4-pro", ctx: "1M", reasoning: true },
    { id: "claude-sonnet-4-5", label: "claude-sonnet-4-5", ctx: "200K", reasoning: true },
    { id: "gpt-5.4", label: "gpt-5.4", ctx: "272K", reasoning: true },
    { id: "gemini-2.5-pro", label: "gemini-2.5-pro", ctx: "1M", reasoning: true },
  ],
  "acp:claude": [
    { id: "claude-opus-4-6", label: "claude-opus-4-6", ctx: "200K", reasoning: true },
    { id: "claude-sonnet-4-5", label: "claude-sonnet-4-5", ctx: "200K", reasoning: true },
    { id: "claude-haiku-4-5", label: "claude-haiku-4-5", ctx: "200K", reasoning: true },
    {
      id: "claude-3-7-sonnet-latest",
      label: "claude-3-7-sonnet-latest",
      ctx: "200K",
      reasoning: true,
    },
  ],
  "acp:codex": [
    { id: "gpt-5.4", label: "gpt-5.4", ctx: "272K", reasoning: true },
    { id: "gpt-5.3-codex", label: "gpt-5.3-codex", ctx: "272K", reasoning: true },
    { id: "o3", label: "o3", ctx: "200K", reasoning: true },
    { id: "o4-mini", label: "o4-mini", ctx: "200K", reasoning: true },
    { id: "gpt-4.1", label: "gpt-4.1", ctx: "1M", reasoning: false },
  ],
  "acp:gemini": [
    { id: "gemini-2.5-pro", label: "gemini-2.5-pro", ctx: "1M", reasoning: true },
    { id: "gemini-2.5-flash", label: "gemini-2.5-flash", ctx: "1M", reasoning: true },
    { id: "gemini-2.0-flash", label: "gemini-2.0-flash", ctx: "1M", reasoning: false },
  ],
  "acp:custom": [
    { id: "deepseek-flash", label: "deepseek-flash", ctx: "1M", reasoning: true },
    { id: "deepseek-v4-pro", label: "deepseek-v4-pro", ctx: "1M", reasoning: true },
    { id: "claude-sonnet-4-5", label: "claude-sonnet-4-5", ctx: "200K", reasoning: true },
    { id: "gpt-5.4", label: "gpt-5.4", ctx: "272K", reasoning: true },
    { id: "qwen3-235b-a22b", label: "qwen3-235b-a22b", ctx: "128K", reasoning: true },
  ],
  "local:ollama": [
    { id: "qwen2.5:14b", label: "qwen2.5:14b", ctx: "32K", reasoning: false },
    { id: "qwen3:14b", label: "qwen3:14b", ctx: "128K", reasoning: true },
    { id: "deepseek-r1:14b", label: "deepseek-r1:14b", ctx: "64K", reasoning: true },
    { id: "gemma3:12b", label: "gemma3:12b", ctx: "128K", reasoning: false },
    { id: "llama3.3:70b", label: "llama3.3:70b", ctx: "128K", reasoning: false },
  ],
  "local:llamacpp": [
    {
      id: "qwen2.5-14b-instruct.gguf",
      label: "qwen2.5-14b-instruct.gguf",
      ctx: "32K",
      reasoning: false,
    },
    {
      id: "deepseek-r1-distill-14b.gguf",
      label: "deepseek-r1-distill-14b.gguf",
      ctx: "64K",
      reasoning: true,
    },
    { id: "gemma-3-12b-it.gguf", label: "gemma-3-12b-it.gguf", ctx: "128K", reasoning: false },
  ],
  "local:lmstudio": [
    { id: "qwen2.5-14b-instruct", label: "qwen2.5-14b-instruct", ctx: "32K", reasoning: false },
    {
      id: "deepseek-r1-distill-qwen-14b",
      label: "deepseek-r1-distill-qwen-14b",
      ctx: "64K",
      reasoning: true,
    },
    { id: "llama-3.3-70b-instruct", label: "llama-3.3-70b-instruct", ctx: "128K", reasoning: false },
  ],
  "custom:deepseek": [
    { id: "deepseek-flash", label: "deepseek-flash (V4.1)", ctx: "1M", reasoning: true },
    { id: "deepseek-v4-pro", label: "deepseek-v4-pro", ctx: "1M", reasoning: true },
    { id: "deepseek-v4-flash", label: "deepseek-v4-flash", ctx: "1M", reasoning: true },
  ],
  "custom:openai": [
    { id: "gpt-4.1-mini", label: "gpt-4.1-mini", ctx: "1M", reasoning: false },
    { id: "gpt-4o-mini", label: "gpt-4o-mini", ctx: "128K", reasoning: false },
    { id: "gpt-5-mini", label: "gpt-5-mini", ctx: "272K", reasoning: true },
    { id: "gpt-4.1", label: "gpt-4.1", ctx: "1M", reasoning: false },
    { id: "gpt-5.4", label: "gpt-5.4", ctx: "272K", reasoning: true },
    { id: "o4-mini", label: "o4-mini", ctx: "200K", reasoning: true },
  ],
  "custom:anthropic": [
    { id: "claude-sonnet-4-5", label: "claude-sonnet-4-5", ctx: "200K", reasoning: true },
    { id: "claude-opus-4-6", label: "claude-opus-4-6", ctx: "200K", reasoning: true },
    { id: "claude-haiku-4-5", label: "claude-haiku-4-5", ctx: "200K", reasoning: true },
  ],
  "gateway:auto": [
    { id: "gpt-4.1-mini", label: "gpt-4.1-mini", ctx: "1M", reasoning: false },
    { id: "claude-sonnet-4-5", label: "claude-sonnet-4-5", ctx: "200K", reasoning: true },
    { id: "deepseek-chat", label: "deepseek-chat", ctx: "128K", reasoning: false },
    { id: "deepseek-reasoner", label: "deepseek-reasoner", ctx: "128K", reasoning: true },
  ],
  "gateway:magpie": [
    { id: "gpt-4.1-mini", label: "gpt-4.1-mini", ctx: "1M", reasoning: false },
    { id: "claude-sonnet-4-5", label: "claude-sonnet-4-5", ctx: "200K", reasoning: true },
    { id: "deepseek-chat", label: "deepseek-chat", ctx: "128K", reasoning: false },
  ],
  "gateway:cc-switch": [
    { id: "claude-sonnet-4-5", label: "claude-sonnet-4-5", ctx: "200K", reasoning: true },
    { id: "claude-opus-4-6", label: "claude-opus-4-6", ctx: "200K", reasoning: true },
    { id: "claude-haiku-4-5", label: "claude-haiku-4-5", ctx: "200K", reasoning: true },
  ],
  "gateway:ollama": [
    { id: "qwen3:14b", label: "qwen3:14b", ctx: "128K", reasoning: true },
    { id: "qwen2.5:14b", label: "qwen2.5:14b", ctx: "32K", reasoning: false },
    { id: "deepseek-r1:14b", label: "deepseek-r1:14b", ctx: "64K", reasoning: true },
  ],
  "gateway:lmstudio": [
    { id: "qwen2.5-14b-instruct", label: "qwen2.5-14b-instruct", ctx: "32K", reasoning: false },
  ],
  "gateway:llamacpp": [
    { id: "qwen2.5-14b-instruct.gguf", label: "qwen2.5-14b-instruct.gguf", ctx: "32K", reasoning: false },
  ],
  "gateway:generic": [
    { id: "gpt-4.1-mini", label: "gpt-4.1-mini", ctx: "1M", reasoning: false },
    { id: "claude-sonnet-4-5", label: "claude-sonnet-4-5", ctx: "200K", reasoning: true },
  ],
  "translator:ollama": [
    { id: "qwen2.5:14b", label: "qwen2.5:14b", ctx: "32K", reasoning: false },
    { id: "qwen3:14b", label: "qwen3:14b", ctx: "128K", reasoning: true },
    { id: "gemma3:12b", label: "gemma3:12b", ctx: "128K", reasoning: false },
    { id: "deepseek-r1:14b", label: "deepseek-r1:14b", ctx: "64K", reasoning: true },
  ],
  "translator:deepseek": [
    { id: "deepseek-chat", label: "deepseek-chat（推荐·低成本非推理）", ctx: "128K", reasoning: false },
    { id: "deepseek-flash", label: "deepseek-flash (V4.1)", ctx: "1M", reasoning: true },
    { id: "deepseek-v4-pro", label: "deepseek-v4-pro", ctx: "1M", reasoning: true },
    { id: "deepseek-v4-flash", label: "deepseek-v4-flash", ctx: "1M", reasoning: true },
  ],
  "translator:openai": [
    { id: "gpt-4.1-mini", label: "gpt-4.1-mini", ctx: "1M", reasoning: false },
    { id: "gpt-4o-mini", label: "gpt-4o-mini", ctx: "128K", reasoning: false },
    { id: "gpt-4.1", label: "gpt-4.1", ctx: "1M", reasoning: false },
    { id: "gpt-5-mini", label: "gpt-5-mini", ctx: "272K", reasoning: true },
  ],
};

function nowClock(): string {
  const d = new Date();
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function isLoopbackUrl(url: string): boolean {
  const lower = url.trim().toLowerCase();
  return lower.startsWith("http://127.0.0.1") || lower.startsWith("http://localhost");
}

export function getBucketModels(bucket: string): ModelCatalogItem[] {
  const s = getState();
  const baseCatalog = OFFICIAL_MODEL_CATALOGS[bucket] ?? OFFICIAL_MODEL_CATALOGS["acp:dsh"];
  const customIds = s.fetchedModels[bucket];
  if (!customIds || customIds.length === 0) return baseCatalog;
  const labelsMap = s.fetchedModelLabels[bucket] ?? {};
  const isLocal = bucket.startsWith("local:") || bucket === "translator:ollama";
  return customIds.map((id) => {
    const known = baseCatalog.find((m) => m.id === id);
    if (known) {
      return labelsMap[id] ? { ...known, label: labelsMap[id] } : known;
    }
    return {
      id,
      label: labelsMap[id] || id,
      ctx: isLocal ? "本地" : "端点",
      reasoning: /reason|r1|o1|o3|o4|gpt-5|sonnet-4|opus-4|qwen3|think|flash|pro/i.test(id),
    };
  });
}

export function getModelMeta(bucket: string, modelId: string): ModelCatalogItem {
  const list = getBucketModels(bucket);
  return (
    list.find((m) => m.id === modelId) ?? {
      id: modelId,
      label: modelId,
      ctx: "未知",
      reasoning: true,
    }
  );
}

function syncSessionStatusFromProbe(probe: AcpProbeResultDto): void {
  const s = getState();
  if (!probe.available) return;
  s.acpSessionStatus = {
    active: true,
    command: probe.command,
    resolved_path: probe.resolved_path,
    workspace_dir: s.workspaceDir,
    session_id: probe.session_id,
    agent_name: probe.agent_name,
    agent_version: probe.agent_version,
    protocol_version: probe.protocol_version,
    turn_count: probe.turn_count,
    supports_close: probe.supports_close,
    models: probe.models,
    current_model_id: probe.current_model_id,
    config_options: probe.config_options,
  };
}

export function findNegotiatedThoughtOption(opts: AcpConfigOptionDto[]): AcpConfigOptionDto | undefined {
  return opts.find(
    (o) =>
      o.category === "thought_level" ||
      ["reasoning_effort", "thought_level", "effort", "thinking"].includes(o.id.toLowerCase()),
  );
}

function findNegotiatedModeOption(opts: AcpConfigOptionDto[]): AcpConfigOptionDto | undefined {
  return opts.find(
    (o) =>
      o.category === "mode" ||
      ["mode", "permission_mode", "approval_mode"].includes(o.id.toLowerCase()),
  );
}

function mapEffortToNegotiatedValue(effort: number, opt: AcpConfigOptionDto): string | null {
  const prefTable: Record<number, string[]> = {
    0: ["off", "none", "disabled", "0", "minimal"],
    1: ["low", "minimal", "fast"],
    2: ["medium", "balanced", "default", "normal", "high", "low"],
    3: ["high", "deep", "xhigh", "medium"],
    4: ["max", "xhigh", "highest", "high"],
  };
  const candidates = prefTable[Math.max(0, Math.min(4, Math.round(effort)))] ?? prefTable[2];
  for (const cand of candidates) {
    const hit = opt.options.find((v) => v.value.trim().toLowerCase() === cand);
    if (hit) return hit.value;
  }
  return null;
}

function mapApprovalToNegotiatedValue(approvalMode: string, opt: AcpConfigOptionDto): string | null {
  const forbidden = ["bypass", "yolo", "danger", "full-auto", "never"];
  const safe = opt.options.filter(
    (v) => !forbidden.some((bad) => v.value.toLowerCase().includes(bad)),
  );
  const candidates =
    approvalMode === "readonly"
      ? ["plan", "read-only", "readonly", "ask", "default"]
      : ["plan", "default", "ask", "suggest"];
  for (const cand of candidates) {
    const hit = safe.find((v) => v.value.trim().toLowerCase() === cand);
    if (hit) return hit.value;
  }
  return null;
}

function stripEffortBracketSuffix(modelId: string): string {
  const trimmed = modelId.trim();
  if (trimmed.endsWith("]")) {
    const idx = trimmed.lastIndexOf("[");
    if (idx > 0) {
      const base = trimmed.slice(0, idx).trim();
      if (base) return base;
    }
  }
  return trimmed;
}

export function pushActiveAcpConfigOption(
  kind: "model" | "effort" | "mode",
  rawVal: string | number,
): void {
  const s = getState();
  if (s.preferences.agent_config.mode !== "acp" || !s.acpSessionStatus?.active) return;
  const opts = s.acpSessionStatus.config_options;
  if (!opts.length) return;

  let cfgId: string | null = null;
  let valueToSend: string | null = null;
  let currentValue: string | null = null;
  if (kind === "model") {
    const mOpt = opts.find((o) => o.category === "model" || o.id === "model");
    if (mOpt) {
      const req = String(rawVal).trim();
      if (!req) return;
      if (mOpt.options.length > 0) {
        const base = stripEffortBracketSuffix(req);
        const match =
          mOpt.options.find((v) => v.value === req) ??
          mOpt.options.find((v) => v.value.toLowerCase() === req.toLowerCase()) ??
          mOpt.options.find((v) => v.value === base) ??
          mOpt.options.find((v) => v.value.toLowerCase() === base.toLowerCase());
        if (!match) return;
        valueToSend = match.value;
      } else {
        valueToSend = req;
      }
      cfgId = mOpt.id;
      currentValue = mOpt.current_value;
    }
  } else if (kind === "effort") {
    const tOpt = findNegotiatedThoughtOption(opts);
    if (tOpt) {
      cfgId = tOpt.id;
      valueToSend = mapEffortToNegotiatedValue(Number(rawVal), tOpt);
      currentValue = tOpt.current_value;
    }
  } else {
    const pOpt = findNegotiatedModeOption(opts);
    if (pOpt) {
      cfgId = pOpt.id;
      valueToSend = mapApprovalToNegotiatedValue(String(rawVal), pOpt);
      currentValue = pOpt.current_value;
    }
  }

  if (!cfgId || !valueToSend || currentValue === valueToSend) return;
  void acpSetConfigOption(cfgId, valueToSend)
    .then((nextStatus) => {
      getState().acpSessionStatus = nextStatus;
    })
    .catch(() => {});
}

export function alignModelToBucket(currentModel: string, bucket: string): string {
  const list = getBucketModels(bucket);
  if (list.some((m) => m.id === currentModel)) return currentModel;
  return list[0]?.id ?? currentModel;
}

export function setModelForTargetField(targetField: string, value: string): void {
  const s = getState();
  const ag = s.preferences.agent_config;
  const tr = s.preferences.translator_config;
  if (targetField === "agent") {
    if (ag.mode === "gateway") ag.gateway_model = value;
    else if (ag.mode === "local") ag.local_model = value;
    else if (ag.mode === "custom") ag.custom_model = value;
    else ag.acp_model = value;
  } else if (targetField === "triage-model") {
    ag.triage_model = value;
  } else if (targetField === "tr-ollama") {
    tr.ollama_model = value;
  } else if (targetField === "tr-deepseek") {
    tr.deepseek_model = value;
  } else if (targetField === "tr-openai") {
    tr.openai_model = value;
  }
}

export async function refreshBucketModels(
  bucket: string,
  onAfterRefresh: () => void,
): Promise<void> {
  const s = getState();
  s.fetchingBucket = bucket;
  onAfterRefresh();

  const fallback = OFFICIAL_MODEL_CATALOGS[bucket] ?? OFFICIAL_MODEL_CATALOGS["acp:dsh"];
  let loadedIds: string[] | null = null;
  let sourceLabel = "";

  const isAcp = bucket.startsWith("acp:");
  const isGateway = bucket.startsWith("gateway:");
  const isOllama = bucket === "local:ollama" || bucket === "translator:ollama";
  const isLocalOpenAi = bucket === "local:llamacpp" || bucket === "local:lmstudio";

  let toastText = "";
  if (isGateway) {
    const ag = s.preferences.agent_config;
    const baseUrl = ag.gateway_base_url.trim();
    const proto = ag.gateway_protocol || "openai";
    const tok = s.sessionGatewayToken.trim() || null;
    if (baseUrl) {
      try {
        const res = await fetchRemoteModels(baseUrl, tok, proto, "agent:gateway");
        if (res.ok && res.models.length > 0) {
          loadedIds = res.models;
          sourceLabel = `网关实时拉取 (${loadedIds.length} 项 · ${nowClock()})`;
        } else {
          toastText = res.message;
        }
      } catch {
        // Fallback below
      }
    }
    if (!loadedIds) {
      loadedIds = fallback.map((m) => m.id);
      sourceLabel = `网关参考列表（未连网关 · ${nowClock()}）`;
    }
  } else if (isAcp) {
    const runnerNames: Record<string, string> = {
      dsh: "DSH ACP",
      claude: "Claude Code ACP",
      codex: "Codex CLI ACP",
      gemini: "Gemini CLI ACP",
      custom: "自定义 ACP",
    };
    const runnerKey = bucket.split(":")[1] || "dsh";
    try {
      const probe = await acpProbeAndListModels(
        s.preferences.agent_config.acp_command.trim() || undefined,
        false,
      );
      s.acpLiveProbe = probe;
      syncSessionStatusFromProbe(probe);
      if (probe.available && probe.models.length > 0) {
        loadedIds = probe.models.map((m) => m.id);
        s.fetchedModelLabels[bucket] = Object.fromEntries(
          probe.models.map((m) => [m.id, m.name || m.id]),
        );
        sourceLabel = `${probe.agent_name || runnerNames[runnerKey]} 常驻会话 (${loadedIds.length} 项 · ${nowClock()})`;
      } else {
        loadedIds = fallback.map((m) => m.id);
        sourceLabel = `ACP 未连接 · 参考目录 (${loadedIds.length} 项 · ${nowClock()})`;
        toastText = probe.message;
      }
    } catch {
      loadedIds = fallback.map((m) => m.id);
      sourceLabel = `ACP 未连接 · 参考目录 (${loadedIds.length} 项 · ${nowClock()})`;
    }
  } else if (isOllama || isLocalOpenAi) {
    const base = (
      bucket === "translator:ollama"
        ? s.preferences.translator_config.ollama_url
        : s.preferences.agent_config.local_endpoint_url
    ).replace(/\/$/, "");
    if (isLoopbackUrl(base)) {
      const ctrl = new AbortController();
      const timer = window.setTimeout(() => ctrl.abort(), 1200);
      try {
        const probeUrl = isOllama
          ? `${base}/api/tags`
          : base.endsWith("/v1")
            ? `${base}/models`
            : `${base}/v1/models`;
        const res = await fetch(probeUrl, { signal: ctrl.signal });
        if (res.ok) {
          const data = (await res.json()) as {
            models?: Array<{ name?: string }>;
            data?: Array<{ id?: string }>;
          };
          const names = isOllama
            ? (data.models ?? []).map((m) => m.name).filter((x): x is string => Boolean(x))
            : (data.data ?? []).map((m) => m.id).filter((x): x is string => Boolean(x));
          if (names.length > 0) {
            loadedIds = names.slice(0, 24);
            sourceLabel = `本机实时拉取 (${loadedIds.length} 项 · ${nowClock()})`;
          }
        }
      } catch {
        // Offline / loopback service not running: cleanly fall back to curated list
      } finally {
        window.clearTimeout(timer);
      }
    }
    if (!loadedIds) {
      loadedIds = fallback.map((m) => m.id);
      sourceLabel = `本地预设列表（未连本机服务 · ${nowClock()}）`;
    }
  } else {
    const isTranslator = bucket.startsWith("translator:");
    const baseUrl = isTranslator
      ? bucket === "translator:deepseek"
        ? s.preferences.translator_config.deepseek_url
        : s.preferences.translator_config.openai_url
      : s.preferences.agent_config.custom_base_url;
    const apiKey = isTranslator ? s.sessionTranslatorKey : s.sessionCustomApiKey;
    const proto =
      bucket === "custom:anthropic"
        ? "anthropic"
        : bucket.includes("deepseek")
          ? "deepseek"
          : "openai";
    const slot = isTranslator ? bucket : "agent:custom";

    if (isTauriRuntime() && (apiKey.trim().length > 0 || Boolean(s.savedSecrets[slot]))) {
      try {
        const res = await fetchRemoteModels(baseUrl, apiKey.trim() || null, proto, slot);
        if (res.ok && res.models.length > 0) {
          loadedIds = res.models;
          sourceLabel = `接口实时拉取 (${loadedIds.length} 项 · ${nowClock()})`;
        } else {
          toastText = res.message;
        }
      } catch {
        // Fallback below
      }
    }

    if (!loadedIds) {
      loadedIds = fallback.map((m) => m.id);
      sourceLabel = apiKey.trim()
        ? `官方目录快照 (${loadedIds.length} 项 · ${nowClock()})`
        : `官方目录快照 (${loadedIds.length} 项 · 填 Key 可实时拉取)`;
    }
  }

  s.fetchedModels[bucket] = loadedIds;
  s.modelFetchMeta[bucket] = sourceLabel;
  s.fetchingBucket = null;
  updateGlobalBadges();
  onAfterRefresh();
  showToast(toastText || sourceLabel);
}

export function buildModelPickerHtml(opts: {
  bucket: string;
  selectedId: string;
  targetField: "agent" | "triage-model" | "tr-ollama" | "tr-deepseek" | "tr-openai";
  buttonText?: string;
}): string {
  const s = getState();
  const { bucket, selectedId, targetField, buttonText } = opts;
  const models = getBucketModels(bucket);
  const inList = models.some((m) => m.id === selectedId);
  const isFetching = s.fetchingBucket === bucket;
  const isAcp = bucket.startsWith("acp:");
  const isGateway = bucket.startsWith("gateway:");
  const isLocal = bucket.startsWith("local:") || bucket === "translator:ollama";
  const btnLbl =
    buttonText || (isAcp ? "同步 Agent 模型" : isGateway ? "拉取网关模型" : isLocal ? "拉取本地列表" : "同步模型");
  const metaText =
    s.modelFetchMeta[bucket] ||
    (isAcp
      ? "由当前 ACP Agent 运行时提供（点击同步）"
      : isGateway
        ? "由当前本地网关提供（可先点击「探测本机网关」）"
        : "内置官方目录（填 Key 可实时拉取）");
  const curMeta = getModelMeta(bucket, selectedId);
  const manualOpen = Boolean(s.customModelInputOpen[bucket]);

  return `
    <div>
      <div class="model-picker-row">
        <select class="field-select" data-model-select="${escapeAttr(targetField)}" data-bucket="${escapeAttr(bucket)}">
          ${inList ? "" : `<option value="${escapeAttr(selectedId)}" selected>${escapeHtml(selectedId)}（当前）</option>`}
          ${models
            .map(
              (m) =>
                `<option value="${escapeAttr(m.id)}" ${selectedId === m.id ? "selected" : ""}>${escapeHtml(m.label || m.id)}${m.ctx ? ` · ${escapeHtml(m.ctx)}` : ""}${m.reasoning ? " · 推理" : ""}</option>`,
            )
            .join("")}
        </select>
        <button type="button" class="btn sm" style="flex-shrink:0;" ${isFetching ? "disabled" : ""} data-model-refresh="${escapeAttr(bucket)}">${isFetching ? (isAcp ? "同步中..." : "拉取中...") : btnLbl}</button>
      </div>
      ${
        manualOpen
          ? `<div style="margin-top:6px;">
              <input type="text" class="field-input" spellcheck="false" placeholder="手动输入模型 ID" value="${escapeAttr(selectedId)}" data-model-manual-input="${escapeAttr(targetField)}" data-bucket="${escapeAttr(bucket)}" />
            </div>`
          : ""
      }
      <div class="model-meta-row">
        <div style="display:flex; gap:5px; flex-wrap:wrap; align-items:center;">
          <span class="pill ${curMeta.reasoning ? "sage" : ""}">${curMeta.reasoning ? "支持思考强度" : "标准对话"}</span>
          <span class="pill">${escapeHtml(metaText)}</span>
        </div>
        <button type="button" class="btn sm" data-model-toggle-manual="${escapeAttr(bucket)}">${manualOpen ? "收起手动输入" : "手动 ID"}</button>
      </div>
    </div>
  `;
}

export function buildEffortSliderHtml(idPrefix: "popover" | "settings"): string {
  const s = getState();
  const idx = Math.max(0, Math.min(4, s.preferences.agent_config.thinking_effort));
  const stop = EFFORT_STOPS[idx] ?? EFFORT_STOPS[2];
  const bucket = getActiveAgentBucket();
  const modelId = getActiveAgentModelId();
  const curMeta = getModelMeta(bucket, modelId);
  const negotiatedOpts = s.acpSessionStatus?.active
    ? s.acpSessionStatus.config_options
    : (s.acpLiveProbe?.config_options ?? []);
  const acpManaged =
    s.preferences.agent_config.mode === "acp" && Boolean(findNegotiatedThoughtOption(negotiatedOpts));

  return `
    <div class="effort-slider-wrap">
      <div class="effort-slider-head">
        <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
          <span class="form-label" style="margin:0; font-weight:600; color:var(--ink);">思考强度</span>
          <span class="pill ${curMeta.reasoning ? "sage" : ""}">${curMeta.reasoning ? "支持推理" : "透传提示"}</span>
          ${acpManaged ? '<span class="pill sage">ACP 已接管</span>' : ""}
        </div>
        <span class="effort-readout" id="${idPrefix}-effort-val">${stop.label} · reasoning_effort=${stop.param}</span>
      </div>
      <div class="effort-track-shell">
        <div class="effort-notches" aria-hidden="true">
          <span class="effort-notch"></span><span class="effort-notch"></span><span class="effort-notch"></span><span class="effort-notch"></span><span class="effort-notch"></span>
        </div>
        <input
          type="range"
          id="${idPrefix}-effort-range"
          class="effort-slider"
          data-effort-range="${idPrefix}"
          min="0"
          max="4"
          step="0.01"
          value="${idx}"
          style="--pct:${idx * 25}%;"
        />
      </div>
      <div class="effort-ticks" id="${idPrefix}-effort-ticks">
        ${EFFORT_STOPS.map(
          (st, i) =>
            `<button type="button" class="effort-tick ${i === idx ? "active" : ""}" data-effort-tick="${i}">${st.label}</button>`,
        ).join("")}
      </div>
    </div>
  `;
}

let effortSettleRaf: number | null = null;

export function syncEffortVisuals(
  val: number,
  sourcePrefix: "popover" | "settings" | null = null,
  updateStateValue = true,
): void {
  const s = getState();
  const clamped = Math.max(0, Math.min(EFFORT_STOPS.length - 1, Number(val) || 0));
  const idx = Math.round(clamped);
  const stop = EFFORT_STOPS[idx] ?? EFFORT_STOPS[2];
  if (updateStateValue) {
    s.preferences.agent_config.thinking_effort = idx;
  }
  const pct = (clamped / (EFFORT_STOPS.length - 1)) * 100;

  (["popover", "settings"] as const).forEach((prefix) => {
    const range = document.getElementById(`${prefix}-effort-range`) as HTMLInputElement | null;
    if (range) {
      if (sourcePrefix !== prefix) range.value = String(clamped);
      range.style.setProperty("--pct", `${pct.toFixed(2)}%`);
    }
    const readout = document.getElementById(`${prefix}-effort-val`);
    if (readout) {
      readout.textContent = `${stop.label} · reasoning_effort=${stop.param}`;
    }
    const ticks = document.getElementById(`${prefix}-effort-ticks`);
    if (ticks) {
      ticks.querySelectorAll<HTMLElement>(".effort-tick").forEach((btn) => {
        btn.classList.toggle("active", Number(btn.dataset.effortTick) === idx);
      });
    }
  });
  syncDockPrivacyBadgeText();
}

export function animateEffortToStop(fromVal: number, targetIdx: number): void {
  if (effortSettleRaf !== null) {
    window.cancelAnimationFrame(effortSettleRaf);
    effortSettleRaf = null;
  }
  const clampedTarget = Math.max(0, Math.min(EFFORT_STOPS.length - 1, Math.round(targetIdx)));
  getState().preferences.agent_config.thinking_effort = clampedTarget;
  syncDockPrivacyBadgeText();
  const startVal = Number(fromVal);
  if (!Number.isFinite(startVal) || Math.abs(startVal - clampedTarget) < 0.005) {
    syncEffortVisuals(clampedTarget, null, true);
    return;
  }
  const startTime = performance.now();
  const duration = 150;
  const stepFrame = (now: number) => {
    const p = Math.min(1, (now - startTime) / duration);
    const eased = 1 - Math.pow(1 - p, 3);
    const cur = startVal + (clampedTarget - startVal) * eased;
    syncEffortVisuals(cur, null, false);
    if (p < 1) {
      effortSettleRaf = window.requestAnimationFrame(stepFrame);
    } else {
      effortSettleRaf = null;
      syncEffortVisuals(clampedTarget, null, true);
    }
  };
  effortSettleRaf = window.requestAnimationFrame(stepFrame);
}

export function bindModelAndEffortEvents(
  container: HTMLElement,
  onStructureRender: () => void,
): void {
  container.addEventListener("click", (e) => {
    const el = e.target as HTMLElement | null;
    if (!el) return;

    const refreshBtn = el.closest<HTMLElement>("[data-model-refresh]");
    if (refreshBtn?.dataset.modelRefresh) {
      void refreshBucketModels(refreshBtn.dataset.modelRefresh, onStructureRender);
      return;
    }

    const manualBtn = el.closest<HTMLElement>("[data-model-toggle-manual]");
    if (manualBtn?.dataset.modelToggleManual) {
      const b = manualBtn.dataset.modelToggleManual;
      const s = getState();
      s.customModelInputOpen[b] = !s.customModelInputOpen[b];
      onStructureRender();
      return;
    }

    const tickBtn = el.closest<HTMLElement>("[data-effort-tick]");
    if (tickBtn && tickBtn.dataset.effortTick !== undefined) {
      const targetIdx = Math.max(0, Math.min(4, Number(tickBtn.dataset.effortTick) || 0));
      const wrap = tickBtn.closest(".effort-slider-wrap");
      const range = wrap?.querySelector<HTMLInputElement>("[data-effort-range]");
      const fromVal = range ? Number(range.value) : getState().preferences.agent_config.thinking_effort;
      animateEffortToStop(fromVal, targetIdx);
      pushActiveAcpConfigOption("effort", targetIdx);
      void persistPreferencesSafe();
    }
  });

  container.addEventListener("change", (e) => {
    const target = e.target as HTMLSelectElement | HTMLInputElement | null;
    if (!target) return;

    if (target.dataset.modelSelect) {
      setModelForTargetField(target.dataset.modelSelect, target.value);
      if (target.dataset.modelSelect === "agent") {
        pushActiveAcpConfigOption("model", target.value);
      }
      updateGlobalBadges();
      onStructureRender();
      void persistPreferencesSafe();
      return;
    }

    if (target.dataset.effortRange) {
      const raw = Number(target.value);
      const rounded = Math.round(raw);
      animateEffortToStop(raw, rounded);
      pushActiveAcpConfigOption("effort", rounded);
      void persistPreferencesSafe();
    }
  });

  container.addEventListener("input", (e) => {
    const target = e.target as HTMLInputElement | null;
    if (!target) return;

    if (target.dataset.modelManualInput) {
      setModelForTargetField(target.dataset.modelManualInput, target.value);
      updateGlobalBadges();
      void persistPreferencesSafe();
      return;
    }

    if (target.dataset.effortRange) {
      if (effortSettleRaf !== null) {
        window.cancelAnimationFrame(effortSettleRaf);
        effortSettleRaf = null;
      }
      const prefix = target.dataset.effortRange as "popover" | "settings";
      syncEffortVisuals(Number(target.value), prefix);
    }
  });

  container.addEventListener("pointerup", (e) => {
    const target = (e.target as HTMLElement | null)?.closest<HTMLInputElement>(
      "[data-effort-range]",
    );
    if (!target) return;
    const raw = Number(target.value);
    const rounded = Math.round(raw);
    animateEffortToStop(raw, rounded);
    pushActiveAcpConfigOption("effort", rounded);
    void persistPreferencesSafe();
  });
}
