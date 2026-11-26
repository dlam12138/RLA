'use strict';

/*
 * RLA Workbench — desktop-only Obsidian plugin.
 *
 * This file is a directly loadable CommonJS plugin. It talks only to a
 * literal IPv4 loopback endpoint with Node's http module, keeps the bearer
 * token in memory, never writes to the Vault, and only navigates to files
 * that are already indexed by Obsidian inside the RLA-owned directories.
 */

const http = require('http');
const crypto = require('crypto');
const { Plugin, ItemView, Modal, Notice, TFile } = require('obsidian');

const VIEW_TYPE = 'rla-workbench-view';
const HOST = '127.0.0.1';
const DEFAULT_PORT = 18765;
const API_PREFIX = '/v1';
const MARKER_CANDIDATES = Object.freeze(['RLA-Workbench.json', 'vault/RLA-Workbench.json']);
const MARKER_KIND = 'rla-workbench-demo-v1';
const CONTENT_DIRS = Object.freeze(['Generated', 'Handwritten', 'Assets']);
const READING_STATUSES = Object.freeze(['read', 'deep_read']);
const SOURCE_STATUSES = Object.freeze(['fresh', 'stale', 'unavailable']);
// The service re-freezes a plan only for these statuses; an active batch is
// the normal baseline for the next publish plan, not a reason to block it.
const PREVIEW_TASK_STATUSES = Object.freeze([
  'awaiting_approval',
  'approved',
  'needs_review',
]);
// The service rejects cancel for succeeded, cancelled, and running tasks.
// `running` is deliberately absent: it returns 409 invalid_state.
const CANCELABLE_TASK_STATUSES = Object.freeze([
  'awaiting_approval',
  'approved',
  'waiting_for_acp',
  'needs_review',
  'partial',
  'failed',
]);
const HANDOFF_TASK_STATUSES = Object.freeze([
  'waiting_for_acp',
  'needs_review',
  'running',
  'partial',
  'failed',
]);
// The service accepts a new attempt for exactly these statuses. A cancelled
// task, an unverified manual result, and a conflicted plan can all be retried;
// the new attempt still requires its own preview and approval.
const RETRYABLE_TASK_STATUSES = Object.freeze([
  'failed',
  'partial',
  'needs_review',
  'cancelled',
  'waiting_for_acp',
]);
// Requests whose lost response leaves a user-visible write (or a task
// creation) that must be reconciled. Preview and refresh are intentionally
// excluded: they are safe to request again without a user-visible duplicate.
const PENDING_ACTION_LABELS = Object.freeze({
  create: '创建任务',
  approve: '批准计划',
  run: '执行计划',
  retry: '重试任务',
  cancel: '取消任务',
  handoff: '生成交接载荷',
  result: '提交产物摘要',
  reading: '记录阅读状态',
});
const DIFF_EXCERPT_MAX_LINES = 60;
const DIFF_EXCERPT_MAX_CHARS = 4000;
const DIFF_FULL_MAX_CHARS = 8000;

const MAX_RESPONSE_BYTES = 4 * 1024 * 1024;
const MAX_REQUEST_BYTES = 64 * 1024;
const REQUEST_TIMEOUT_MS = 15000;
// A publish run writes the whole batch before it replies. The regular request
// budget is too narrow for a 29-file batch on slower disks, and timing out
// would hide a successful publication. Only this request gets the longer
// budget; every other request keeps the default above.
const PUBLISH_RUN_TIMEOUT_MS = 60000;
const MAX_MARKER_BYTES = 64 * 1024;
const MAX_TOKEN_LENGTH = 4096;
const MAX_VAULT_PATH_LENGTH = 1024;
const POLL_INTERVAL_MS = 60000;

class WorkbenchError extends Error {
  constructor(code, message, extra) {
    super(message);
    this.name = 'WorkbenchError';
    this.code = code;
    if (extra && typeof extra === 'object') {
      for (const [key, value] of Object.entries(extra)) {
        if (key === 'name' || key === 'message' || key === 'stack') continue;
        this[key] = value;
      }
    }
  }
}

function fail(code, message, extra) {
  throw new WorkbenchError(code, message, extra);
}

function isPlainObject(value) {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function asString(value) {
  return typeof value === 'string' ? value : null;
}

function nonEmptyString(value) {
  return typeof value === 'string' && value.length > 0 ? value : null;
}

function asYearString(value) {
  if (typeof value === 'string' && value.length > 0) return value;
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  return null;
}

function asNonNegativeInteger(value) {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null;
}

function boundedText(value, max = 2000) {
  const text = typeof value === 'string' ? value : String(value == null ? '' : value);
  return text.length > max ? `${text.slice(0, max)}…（已截断）` : text;
}

function truncateText(value, max = 120) {
  if (typeof value !== 'string') return '';
  return value.length > max ? `${value.slice(0, max)}…` : value;
}

function isSha256(value) {
  return typeof value === 'string' && /^[0-9a-f]{64}$/i.test(value);
}

function shaEqual(left, right) {
  return isSha256(left) && isSha256(right) && left.toLowerCase() === right.toLowerCase();
}

function normalizeShaInput(value) {
  if (typeof value !== 'string') return null;
  const text = value.trim().toLowerCase();
  return isSha256(text) ? text : null;
}

function nowIso() {
  return new Date().toISOString();
}

function errorText(error) {
  if (error instanceof WorkbenchError) return error.message;
  if (error && typeof error.message === 'string' && error.message) {
    return boundedText(error.message, 500);
  }
  return '操作失败，请重试。';
}

function shortId(value) {
  if (typeof value !== 'string' || !value) return '未知';
  return value.length > 18 ? `${value.slice(0, 10)}…${value.slice(-4)}` : value;
}

function shortSha(value) {
  if (isSha256(value)) return `${value.slice(0, 12)}…`;
  return value ? boundedText(value, 24) : '未知';
}

function formatTimestamp(value) {
  if (typeof value !== 'string' || !value) return '未知';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return boundedText(value, 80);
  const pad = (part) => String(part).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

function formatByteCount(value) {
  if (!Number.isInteger(value) || value < 0) return '未知';
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KiB`;
  return `${(value / 1024 / 1024).toFixed(1)} MiB`;
}

/* ------------------------------------------------------------------ */
/* JSON display helpers                                                */
/* ------------------------------------------------------------------ */

function sanitizeJson(value, depth = 0, seen = new WeakSet()) {
  if (value === null || typeof value === 'boolean') return value;
  if (typeof value === 'number') return Number.isFinite(value) ? value : String(value);
  if (typeof value === 'string') return boundedText(value, 20000);
  if (typeof value !== 'object') return String(value);
  if (depth >= 6) return '[深度截断]';
  if (seen.has(value)) return '[循环引用]';
  seen.add(value);
  if (Array.isArray(value)) {
    const out = value.slice(0, 200).map((item) => sanitizeJson(item, depth + 1, seen));
    if (value.length > 200) out.push(`[… ${value.length - 200} 项截断]`);
    return out;
  }
  const out = Object.create(null);
  const keys = Object.keys(value);
  for (const key of keys.slice(0, 200)) {
    if (key === '__proto__' || key === 'constructor' || key === 'prototype') continue;
    out[key] = sanitizeJson(value[key], depth + 1, seen);
  }
  if (keys.length > 200) out['…'] = '字段截断';
  return out;
}

function formatJson(value) {
  if (value === undefined) return '未提供';
  try {
    const text = JSON.stringify(sanitizeJson(value), null, 2);
    if (text === undefined) return '未提供';
    return boundedText(text, 20000);
  } catch (error) {
    return boundedText(String(value), 2000);
  }
}

function formatTextValue(value) {
  if (value === null || value === undefined) return '未提供';
  if (typeof value === 'string') return boundedText(value, 20000);
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  if (Array.isArray(value) && value.every((item) => typeof item === 'string')) {
    if (value.length === 0) return '（空）';
    return value.map((item) => `• ${boundedText(item, 2000)}`).join('\n');
  }
  return formatJson(value);
}

/* ------------------------------------------------------------------ */
/* HTTP client                                                         */
/* ------------------------------------------------------------------ */

function validatePort(value) {
  let port;
  if (typeof value === 'number') {
    port = value;
  } else if (typeof value === 'string' && /^[0-9]{1,5}$/.test(value.trim())) {
    port = Number(value.trim());
  } else {
    fail('invalid_request', '端口必须是 1–65535 之间的整数。');
  }
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    fail('invalid_request', '端口必须是 1–65535 之间的整数。');
  }
  return port;
}

function validateToken(value) {
  if (typeof value !== 'string' || value.length === 0) {
    fail('invalid_request', '请输入本次服务令牌。');
  }
  if (value.length > MAX_TOKEN_LENGTH) {
    fail('invalid_request', '服务令牌过长。');
  }
  // Bearer credentials do not contain whitespace or control characters.
  if (/[\u0000- \u007f]/.test(value)) {
    fail('invalid_request', '服务令牌不能包含空白或控制字符。');
  }
  return value;
}

function makeIdempotencyKey() {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  return crypto.randomBytes(16).toString('hex');
}

function actionSignature(method, path, body) {
  return `${method} ${path} ${JSON.stringify(body)}`;
}

function pendingOperationFor(path, body) {
  if (path === '/v1/tasks') {
    return { action: 'create', label: PENDING_ACTION_LABELS.create, taskId: null };
  }
  if (path === '/v1/reading-events') {
    return { action: 'reading', label: PENDING_ACTION_LABELS.reading, taskId: null };
  }
  const match = /^\/v1\/tasks\/([^/]+)\/([a-z]+)$/.exec(path);
  if (!match) return null;
  const label = PENDING_ACTION_LABELS[match[2]];
  if (!label) return null;
  return { action: match[2], label, taskId: match[1] };
}

function encodePathSegment(segment) {
  if (typeof segment !== 'string' || segment.length === 0 || segment.length > 256) {
    fail('invalid_request', '请求路径片段无效。');
  }
  if (segment === '.' || segment === '..') {
    fail('invalid_request', '请求路径片段无效。');
  }
  if (/[\u0000-\u001f\u007f/\\?#]/.test(segment)) {
    fail('invalid_request', '请求路径片段包含不允许的字符。');
  }
  return encodeURIComponent(segment);
}

function buildApiPath(...segments) {
  const parts = [API_PREFIX.slice(1), ...segments.map(encodePathSegment)];
  return `/${parts.join('/')}`;
}

function assertApiPath(path) {
  if (typeof path !== 'string' || !path.startsWith(`${API_PREFIX}/`) || path.length > 2048) {
    fail('invalid_request', '请求路径无效。');
  }
  if (/[\u0000- \u007f\\?#]/.test(path) || path.includes('//')) {
    fail('invalid_request', '请求路径包含不允许的字符。');
  }
  if (/(?:^|\/)\.\.?(?:\/|$)/.test(path) || /%2e|%2f|%5c/i.test(path)) {
    fail('invalid_request', '请求路径包含不允许的片段。');
  }
}

function extractServerError(text) {
  try {
    const parsed = JSON.parse(text);
    if (isPlainObject(parsed) && typeof parsed.error === 'string' && parsed.error) {
      return {
        code: boundedText(parsed.error, 120),
        message: boundedText(parsed.error, 500),
      };
    }
  } catch (error) {
    return null;
  }
  return null;
}

function validateHttpOptions(options) {
  if (!isPlainObject(options)) fail('invalid_request', '请求参数无效。');
  const port = validatePort(options.port);
  const token = validateToken(options.token);
  const method = options.method;
  if (method !== 'GET' && method !== 'POST') fail('invalid_request', '请求方法无效。');
  const path = options.path;
  assertApiPath(path);

  let payload = null;
  let idempotencyKey = null;
  if (method === 'POST') {
    if (!isPlainObject(options.body)) fail('invalid_request', 'POST 请求需要 JSON 对象。');
    let text;
    try {
      text = JSON.stringify(options.body);
    } catch (error) {
      fail('invalid_request', 'POST 请求体无法序列化。');
    }
    payload = Buffer.from(text, 'utf8');
    if (payload.length > MAX_REQUEST_BYTES) fail('invalid_request', 'POST 请求体超过大小上限。');
    idempotencyKey = options.idempotencyKey;
    if (typeof idempotencyKey !== 'string' || !/^[A-Za-z0-9._:-]{8,200}$/.test(idempotencyKey)) {
      fail('invalid_request', 'POST 请求缺少有效的幂等键。');
    }
  } else if (options.body != null || options.idempotencyKey != null) {
    fail('invalid_request', 'GET 请求不能携带请求体或幂等键。');
  }

  const timeoutMs = options.timeoutMs == null ? REQUEST_TIMEOUT_MS : options.timeoutMs;
  if (!Number.isInteger(timeoutMs) || timeoutMs < 100 || timeoutMs > 60000) {
    fail('invalid_request', '请求超时设置无效。');
  }
  const maxBytes = options.maxBytes == null ? MAX_RESPONSE_BYTES : options.maxBytes;
  if (!Number.isInteger(maxBytes) || maxBytes < 1024 || maxBytes > 16 * 1024 * 1024) {
    fail('invalid_request', '响应大小上限设置无效。');
  }

  const headers = {
    Accept: 'application/json',
    Authorization: `Bearer ${token}`,
  };
  if (payload) {
    headers['Content-Type'] = 'application/json';
    headers['Content-Length'] = String(payload.length);
  }
  if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;

  return { port, method, path, headers, payload, timeoutMs, maxBytes };
}

function httpRequest(options) {
  return new Promise((resolve, reject) => {
    let validated;
    try {
      validated = validateHttpOptions(options);
    } catch (error) {
      reject(error);
      return;
    }

    const { port, method, path, headers, payload, timeoutMs, maxBytes } = validated;
    let settled = false;
    let request = null;
    let timer = null;

    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      if (error) reject(error);
      else resolve(value);
    };

    const abort = (error) => {
      finish(error);
      if (request) {
        try {
          request.destroy();
        } catch (ignored) {
          // The request may already be closed.
        }
      }
    };

    try {
      request = http.request({
        hostname: HOST,
        port,
        method,
        path,
        headers,
        agent: false,
        family: 4,
        timeout: timeoutMs,
      });
    } catch (error) {
      finish(new WorkbenchError('network', '无法创建本地服务请求。'));
      return;
    }

    timer = setTimeout(() => {
      abort(new WorkbenchError('timeout', `请求超时（${timeoutMs} 毫秒）。`));
    }, timeoutMs);

    request.on('timeout', () => {
      abort(new WorkbenchError('timeout', `请求超时（${timeoutMs} 毫秒）。`));
    });

    request.on('error', (error) => {
      if (settled) return;
      const causeCode = error && error.code ? String(error.code) : 'unknown';
      finish(new WorkbenchError('network', `无法连接本地服务（${causeCode}）。`, { causeCode }));
    });

    request.on('response', (response) => {
      const status = response.statusCode || 0;
      if (status >= 300 && status < 400) {
        try {
          response.destroy();
        } catch (ignored) {
          // Ignore teardown errors.
        }
        abort(new WorkbenchError('redirect', `服务返回重定向（HTTP ${status}），已拒绝。`, { status }));
        return;
      }

      const chunks = [];
      let total = 0;
      let stopped = false;

      response.on('data', (chunk) => {
        if (settled || stopped) return;
        total += chunk.length;
        if (total > maxBytes) {
          stopped = true;
          try {
            response.destroy();
          } catch (ignored) {
            // Ignore teardown errors.
          }
          abort(new WorkbenchError('response_too_large', `响应超过 ${maxBytes} 字节上限。`));
          return;
        }
        chunks.push(chunk);
      });

      response.on('end', () => {
        if (settled || stopped) return;
        const text = Buffer.concat(chunks, total).toString('utf8');
        if (status < 200 || status >= 300) {
          const serverError = extractServerError(text);
          const code = status === 401 ? 'unauthorized' : status === 403 ? 'forbidden' : 'http_error';
          const extra = { status };
          let message = `服务返回错误（HTTP ${status}）。`;
          if (serverError) {
            extra.serverCode = serverError.code;
            message = serverError.code === 'idempotency_in_progress'
              ? `服务仍在处理同一请求（HTTP ${status}: idempotency_in_progress）；请稍后重试，重试会沿用同一请求键。`
              : `服务返回错误（HTTP ${status}）：${boundedText(serverError.message, 300)}`;
          }
          finish(new WorkbenchError(code, message, extra));
          return;
        }
        if (!text.trim()) {
          finish(null, { status, body: {} });
          return;
        }
        let body;
        try {
          body = JSON.parse(text);
        } catch (error) {
          finish(new WorkbenchError('invalid_json', '服务响应不是有效 JSON。', { status }));
          return;
        }
        if (!isPlainObject(body)) {
          finish(new WorkbenchError('invalid_response', '服务响应不是 JSON 对象。', { status }));
          return;
        }
        finish(null, { status, body });
      });

      response.on('error', () => {
        abort(new WorkbenchError('network', '读取本地服务响应失败。'));
      });

      response.on('close', () => {
        if (!settled && !stopped) {
          finish(new WorkbenchError('network', '本地服务连接提前关闭。'));
        }
      });
    });

    request.end(payload || undefined);
  });
}

function shouldRetainKeyAfterError(error) {
  if (!(error instanceof WorkbenchError)) return true;
  if (error.code === 'invalid_request') return false;
  if (error.code === 'unauthorized' || error.code === 'forbidden') return false;
  if (error.code === 'http_error') {
    // The service has claimed this key and is still processing it. The
    // recorded outcome is recovered only by repeating the identical
    // request with the same key, so the key must not be discarded.
    if (error.serverCode === 'idempotency_in_progress') return true;
    return !(typeof error.status === 'number' && error.status >= 400 && error.status < 500);
  }
  return true;
}

class KeyRing {
  constructor(generate = makeIdempotencyKey) {
    this.generate = generate;
    this.entries = new Map();
  }

  keyFor(signature) {
    const existing = this.entries.get(signature);
    if (existing) {
      this.entries.delete(signature);
      this.entries.set(signature, existing);
      return existing.key;
    }
    const key = this.generate();
    this.entries.set(signature, { key, at: Date.now() });
    if (this.entries.size > 200) {
      const oldest = this.entries.keys().next().value;
      this.entries.delete(oldest);
    }
    return key;
  }

  has(signature) {
    return this.entries.has(signature);
  }

  settle(signature, success) {
    if (success) this.entries.delete(signature);
  }

  clear() {
    this.entries.clear();
  }

  get size() {
    return this.entries.size;
  }
}

/* ------------------------------------------------------------------ */
/* Workspace focus helpers                                             */
/* ------------------------------------------------------------------ */

async function revealAndFocusLeaf(workspace, leaf) {
  if (!workspace || !leaf) return false;
  if (typeof workspace.revealLeaf === 'function') {
    try {
      await workspace.revealLeaf(leaf);
    } catch (error) {
      // A stale leaf reference is the caller's responsibility.
    }
  }
  if (typeof workspace.setActiveLeaf === 'function') {
    try {
      // A reused leaf stays in the background unless it is activated; a
      // view rendered there has no client rects and cannot be clicked.
      workspace.setActiveLeaf(leaf, { focus: true });
    } catch (error) {
      // Older hosts may reject the focus option; try the container below.
    }
  }
  const view = leaf.view;
  const container = view && (view.containerEl || view.contentEl);
  if (container && typeof container.focus === 'function') {
    try {
      container.focus({ preventScroll: true });
    } catch (error) {
      try {
        container.focus();
      } catch (ignored) {
        // The host container itself is not focusable.
      }
    }
  }
  return true;
}

/* ------------------------------------------------------------------ */
/* Vault marker and path checks                                        */
/* ------------------------------------------------------------------ */

function parseMarkerText(text, source) {
  if (typeof text !== 'string' || !text) {
    fail('marker_invalid', `Vault 标记 ${source} 为空。`);
  }
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (error) {
    fail('marker_invalid', `Vault 标记 ${source} 不是有效 JSON。`);
  }
  if (!isPlainObject(parsed)) {
    fail('marker_invalid', `Vault 标记 ${source} 不是 JSON 对象。`);
  }
  if (parsed.kind !== MARKER_KIND) {
    fail('marker_invalid', `Vault 标记 ${source} 的类型不是 ${MARKER_KIND}。`);
  }
  const workspaceId = nonEmptyString(parsed.workspace_id);
  if (!workspaceId || workspaceId.length > 256 || /[\u0000-\u001f\u007f]/.test(workspaceId)) {
    fail('marker_invalid', `Vault 标记 ${source} 缺少有效的工作区标识。`);
  }
  return { workspaceId, source };
}

function chooseContentPrefix(flags) {
  const rootMarker = !!flags.rootMarker;
  const vaultMarker = !!flags.vaultMarker;
  const rootContent = !!flags.rootContent;
  const vaultContent = !!flags.vaultContent;
  if (rootMarker && rootContent) return '';
  if (vaultContent) return 'vault/';
  if (rootContent) return '';
  return vaultMarker ? 'vault/' : '';
}

async function statDirectory(adapter, path) {
  try {
    const stat = await adapter.stat(path);
    return !!stat && stat.type === 'folder';
  } catch (error) {
    return false;
  }
}

async function hasContentLayout(adapter, prefix) {
  for (const dir of CONTENT_DIRS) {
    if (!(await statDirectory(adapter, `${prefix}${dir}`))) return false;
  }
  return true;
}

async function readMarkerCandidate(adapter, path) {
  let exists;
  try {
    exists = await adapter.exists(path);
  } catch (error) {
    fail('marker_invalid', `无法检查 Vault 标记 ${path}。`);
  }
  if (!exists) return null;

  let stat;
  try {
    stat = await adapter.stat(path);
  } catch (error) {
    fail('marker_invalid', `无法读取 Vault 标记 ${path} 的文件信息。`);
  }
  if (!stat || stat.type !== 'file') {
    fail('marker_invalid', `Vault 标记 ${path} 不是普通文件。`);
  }
  if (typeof stat.size === 'number' && stat.size > MAX_MARKER_BYTES) {
    fail('marker_invalid', `Vault 标记 ${path} 超过大小上限。`);
  }

  let text;
  try {
    text = await adapter.read(path);
  } catch (error) {
    fail('marker_invalid', `无法读取 Vault 标记 ${path}。`);
  }
  if (typeof text === 'string' && Buffer.byteLength(text, 'utf8') > MAX_MARKER_BYTES) {
    fail('marker_invalid', `Vault 标记 ${path} 超过大小上限。`);
  }
  return parseMarkerText(text, path);
}

async function inspectVaultMarker(adapter) {
  if (!adapter || typeof adapter.exists !== 'function' || typeof adapter.stat !== 'function' || typeof adapter.read !== 'function') {
    fail('marker_unavailable', '无法访问当前 Vault 的文件适配器。');
  }

  const markers = [];
  for (const path of MARKER_CANDIDATES) {
    const marker = await readMarkerCandidate(adapter, path);
    if (marker) markers.push(marker);
  }
  if (markers.length === 0) {
    fail('marker_missing', '当前 Vault 未找到 RLA-Workbench.json 标记，连接已拒绝。');
  }

  const workspaceId = markers[0].workspaceId;
  for (const marker of markers) {
    if (marker.workspaceId !== workspaceId) {
      fail('marker_conflict', '当前 Vault 中存在不一致的 RLA 工作区标记。');
    }
  }

  const rootMarker = markers.some((marker) => marker.source === MARKER_CANDIDATES[0]);
  const vaultMarker = markers.some((marker) => marker.source === MARKER_CANDIDATES[1]);
  const rootContent = await hasContentLayout(adapter, '');
  const vaultContent = await hasContentLayout(adapter, 'vault/');
  const contentPrefix = chooseContentPrefix({ rootMarker, vaultMarker, rootContent, vaultContent });

  return {
    workspaceId,
    markerPath: markers[0].source,
    contentPrefix,
    hasContentLayout: contentPrefix === 'vault/' ? vaultContent : rootContent,
  };
}

function normalizeVaultPath(rawPath) {
  if (typeof rawPath !== 'string' || rawPath.length === 0) {
    fail('invalid_path', '文件路径未提供。');
  }
  if (rawPath.length > MAX_VAULT_PATH_LENGTH) {
    fail('invalid_path', '文件路径过长。');
  }
  if (/[\u0000-\u001f\u007f]/.test(rawPath)) {
    fail('invalid_path', '文件路径包含控制字符。');
  }
  if (rawPath.startsWith('/') || rawPath.includes('\\') || rawPath.includes(':')) {
    fail('invalid_path', '文件路径必须是 Vault 内的相对路径。');
  }
  if (/[?#]/.test(rawPath) || /%2e|%2f|%5c/i.test(rawPath)) {
    fail('invalid_path', '文件路径包含不允许的字符。');
  }
  const segments = rawPath.split('/');
  if (segments.some((segment) => !segment || segment === '.' || segment === '..')) {
    fail('invalid_path', '文件路径包含空片段或上级目录。');
  }
  if (!CONTENT_DIRS.includes(segments[0])) {
    fail('invalid_path', `文件路径不在允许的所有权目录（${CONTENT_DIRS.join('/')}）内。`);
  }
  return segments.join('/');
}

function resolveContentPath(rawPath, contentPrefix) {
  const normalized = normalizeVaultPath(rawPath);
  if (contentPrefix !== '' && contentPrefix !== 'vault/') {
    fail('invalid_path', 'Vault 内容前缀无效。');
  }
  return `${contentPrefix}${normalized}`;
}

function fileForPath(app, vaultPath) {
  if (!app || !app.vault || typeof app.vault.getAbstractFileByPath !== 'function') {
    fail('vault_unavailable', '当前 Vault 无法查询文件索引。');
  }
  const file = app.vault.getAbstractFileByPath(vaultPath);
  if (!(file instanceof TFile)) return null;
  if (file.path !== vaultPath) return null;
  return file;
}

/* ------------------------------------------------------------------ */
/* Snapshot normalization                                              */
/* ------------------------------------------------------------------ */

function normalizeSource(raw) {
  if (!isPlainObject(raw)) {
    return { sha256: null, manifestSha256: null, label: null };
  }
  return {
    sha256: asString(raw.sha256),
    manifestSha256: asString(raw.manifest_sha256),
    label: asString(raw.label),
  };
}

function normalizeCounts(raw) {
  const counts = { papers: null, notes: null, attachments: null };
  if (!isPlainObject(raw)) return counts;
  for (const key of Object.keys(counts)) {
    counts[key] = asNonNegativeInteger(raw[key]);
  }
  return counts;
}

function normalizeNote(raw, warnings) {
  if (raw === null || raw === undefined) return null;
  if (!isPlainObject(raw)) {
    warnings.push('论文的 note 字段不是对象，按状态未知处理。');
    return { path: null, status: null, sha256: null };
  }
  return {
    path: asString(raw.path),
    status: asString(raw.status),
    sha256: asString(raw.sha256),
  };
}

function normalizeAttachments(raw, warnings) {
  if (raw === null || raw === undefined) return null;
  if (!Array.isArray(raw)) {
    warnings.push('论文的 attachments 字段不是数组，按未提供处理。');
    return null;
  }
  return raw.slice(0, 100).map((item) => {
    if (!isPlainObject(item)) {
      warnings.push('附件记录不是对象，按状态未知处理。');
      return { role: null, path: null, status: null, sha256: null, bytes: null };
    }
    return {
      role: asString(item.role),
      path: asString(item.path),
      status: asString(item.status),
      sha256: asString(item.sha256),
      bytes: asNonNegativeInteger(item.bytes),
    };
  });
}

function normalizePaper(raw, warnings) {
  if (!isPlainObject(raw)) {
    warnings.push('论文记录不是对象，已跳过。');
    return null;
  }
  const id = nonEmptyString(raw.id);
  if (!id || id.length > 256 || /[\u0000-\u001f\u007f]/.test(id)) {
    warnings.push('论文记录缺少有效标识，已跳过。');
    return null;
  }
  let categories = null;
  if (Array.isArray(raw.categories)) {
    categories = raw.categories.filter((item) => typeof item === 'string' && item.length > 0).slice(0, 100);
  } else if (raw.categories !== undefined && raw.categories !== null) {
    warnings.push(`论文 ${id} 的 categories 字段不是数组，按未提供处理。`);
  }
  return {
    id,
    title: asString(raw.title),
    authors: asString(raw.authors),
    year: asYearString(raw.year),
    doi: asString(raw.doi),
    citationKey: asString(raw.citation_key),
    type: asString(raw.type),
    categories,
    note: normalizeNote(raw.note, warnings),
    attachments: normalizeAttachments(raw.attachments, warnings),
    provenance: raw.provenance == null ? null : sanitizeJson(raw.provenance),
    partial: raw.partial === true,
  };
}

function normalizeCategories(raw, warnings) {
  if (raw === null || raw === undefined) return null;
  if (!Array.isArray(raw)) {
    warnings.push('快照的 categories 字段不是数组，按未提供处理。');
    return null;
  }
  return raw.slice(0, 200).map((item) => {
    if (!isPlainObject(item)) {
      warnings.push('分类记录不是对象，按未命名分类处理。');
      return { name: null, paperIds: [] };
    }
    const name = asString(item.name);
    if (!Array.isArray(item.paper_ids)) {
      warnings.push(`分类 ${name || '（未命名）'} 缺少 paper_ids 数组。`);
      return { name, paperIds: [] };
    }
    const paperIds = item.paper_ids
      .filter((paperId) => typeof paperId === 'string' && paperId.length > 0 && paperId.length <= 256)
      .slice(0, 2000);
    if (paperIds.length !== item.paper_ids.length) {
      warnings.push(`分类 ${name || '（未命名）'} 含无效的论文标识，已忽略。`);
    }
    return { name, paperIds };
  });
}

function normalizeSnapshot(raw, warnings) {
  if (!isPlainObject(raw)) {
    fail('invalid_response', '快照内容不是 JSON 对象。');
  }
  const version = asString(raw.version);
  if (version && !isSha256(version)) {
    warnings.push('快照版本不是 64 位十六进制 SHA-256，界面按原值显示。');
  }
  const source = normalizeSource(raw.source);
  const counts = normalizeCounts(raw.counts);
  const categories = normalizeCategories(raw.categories, warnings);

  const papers = [];
  const seen = new Set();
  if (Array.isArray(raw.papers)) {
    for (const item of raw.papers.slice(0, 2000)) {
      const paper = normalizePaper(item, warnings);
      if (!paper) continue;
      if (seen.has(paper.id)) {
        warnings.push(`快照包含重复的论文标识 ${paper.id}，仅保留第一条。`);
        continue;
      }
      seen.add(paper.id);
      papers.push(paper);
    }
  } else {
    warnings.push('快照未提供 papers 数组。');
  }

  if (counts.papers !== null && counts.papers !== papers.length) {
    warnings.push(`服务计数 papers=${counts.papers}，与快照列表中的 ${papers.length} 篇不一致。`);
  }
  if (categories) {
    for (const category of categories) {
      let missing = 0;
      for (const paperId of category.paperIds) {
        if (!seen.has(paperId)) missing += 1;
      }
      if (missing > 0) {
        warnings.push(`分类 ${category.name || '（未命名）'} 引用了 ${missing} 个快照中不存在的论文标识。`);
      }
    }
  }

  return { version, source, counts, categories, papers };
}

function normalizeReading(raw, warnings) {
  const reading = Object.create(null);
  if (raw === null || raw === undefined) return reading;
  if (!isPlainObject(raw)) {
    warnings.push('reading 字段不是对象，阅读状态按未确认处理。');
    return reading;
  }
  for (const [paperId, status] of Object.entries(raw)) {
    if (typeof paperId !== 'string' || !paperId || paperId.length > 256) continue;
    if (!READING_STATUSES.includes(status)) {
      warnings.push(`论文 ${paperId} 的阅读状态无法识别，已忽略。`);
      continue;
    }
    reading[paperId] = status;
  }
  return reading;
}

function conflictRecord(item) {
  if (typeof item === 'string') {
    return {
      structured: false,
      path: '',
      area: '未提供',
      kind: '未提供',
      expected: '',
      observed: '',
      diff: '',
      text: boundedText(item, 2000),
    };
  }
  if (!isPlainObject(item)) {
    return {
      structured: false,
      path: '',
      area: '未提供',
      kind: '未提供',
      expected: '',
      observed: '',
      diff: '',
      text: boundedText(formatJson(item), 2000),
    };
  }
  return {
    structured: true,
    path: firstStringValue(item, ['path', 'target', 'file']),
    area: firstStringValue(item, ['area', 'scope']) || '未提供',
    kind: firstStringValue(item, ['kind', 'type', 'reason']) || '未提供',
    expected: firstStringValue(item, ['expected_sha256', 'expected', 'before_sha256']),
    observed: firstStringValue(item, ['observed_sha256', 'observed', 'actual_sha256']),
    diff: boundedText(firstStringValue(item, ['diff', 'detail', 'message']), 20000),
    text: '',
  };
}

function normalizeConflicts(raw) {
  if (!Array.isArray(raw)) return [];
  return raw.slice(0, 100).map(conflictRecord);
}

function isDiffHeaderLine(line) {
  return line.startsWith('--- ') || line.startsWith('+++ ');
}

function isDiffChangedLine(line) {
  return (line.startsWith('+') || line.startsWith('-')) && !isDiffHeaderLine(line);
}

// A drift diff can be large and the changed line is often at the very end
// (an appended edit). Keep the head, the tail, and the first/last changed
// lines, then apply a character cap to the joined excerpt.
function diffExcerpt(diff, options = {}) {
  const text = typeof diff === 'string' ? diff : '';
  if (!text.trim()) {
    return { text: '', truncated: false, totalLines: 0, changedLines: 0 };
  }
  const maxLines = Number.isInteger(options.maxLines) ? options.maxLines : DIFF_EXCERPT_MAX_LINES;
  const maxChars = Number.isInteger(options.maxChars) ? options.maxChars : DIFF_EXCERPT_MAX_CHARS;
  const lines = text.split(/\r?\n/);
  while (lines.length > 0 && lines[lines.length - 1] === '') lines.pop();
  const changed = [];
  for (let index = 0; index < lines.length; index += 1) {
    if (isDiffChangedLine(lines[index])) changed.push(index);
  }
  let truncated = lines.length > maxLines;
  const keep = new Set();
  if (lines.length <= maxLines) {
    for (let index = 0; index < lines.length; index += 1) keep.add(index);
  } else {
    const headCount = Math.max(1, Math.floor(maxLines / 2) - 1);
    const tailCount = Math.max(1, maxLines - headCount - 1);
    for (let index = 0; index < headCount; index += 1) keep.add(index);
    for (let index = lines.length - tailCount; index < lines.length; index += 1) keep.add(index);
    if (changed.length > 0) {
      keep.add(changed[0]);
      keep.add(changed[changed.length - 1]);
    }
  }
  const rendered = [];
  let previous = -1;
  for (const index of Array.from(keep).sort((left, right) => left - right)) {
    if (previous >= 0 && index > previous + 1) {
      rendered.push(`…（省略 ${index - previous - 1} 行）…`);
    }
    rendered.push(boundedText(lines[index], 1000));
    previous = index;
  }
  let excerpt = rendered.join('\n');
  if (excerpt.length > maxChars) {
    const half = Math.max(1, Math.floor((maxChars - 24) / 2));
    excerpt = `${excerpt.slice(0, half)}\n…（已截断）…\n${excerpt.slice(-half)}`;
    truncated = true;
  }
  return {
    text: excerpt,
    truncated,
    totalLines: lines.length,
    changedLines: changed.length,
  };
}

function normalizeSnapshotPayload(raw, expectedWorkspaceId) {
  if (!isPlainObject(raw)) {
    fail('invalid_response', '服务响应不是 JSON 对象。');
  }
  const workspaceId = nonEmptyString(raw.workspace_id);
  if (!workspaceId) {
    fail('invalid_response', '服务响应缺少 workspace_id。');
  }
  if (expectedWorkspaceId && workspaceId !== expectedWorkspaceId) {
    fail('workspace_mismatch', '服务工作区与当前 Vault 标记不一致，连接已拒绝。');
  }

  const warnings = [];
  let sourceStatus = asString(raw.source_status) || 'unknown';
  if (!SOURCE_STATUSES.includes(sourceStatus)) {
    warnings.push(`来源状态 ${sourceStatus} 无法识别，按未知显示。`);
    sourceStatus = 'unknown';
  }

  let snapshot = null;
  if (raw.snapshot !== null && raw.snapshot !== undefined) {
    snapshot = normalizeSnapshot(raw.snapshot, warnings);
  } else if (!Object.prototype.hasOwnProperty.call(raw, 'snapshot')) {
    warnings.push('服务响应未包含 snapshot 字段。');
  }

  return {
    workspaceId,
    sourceStatus,
    refreshedAt: asString(raw.refreshed_at),
    attemptedAt: asString(raw.attempted_at),
    error: raw.error == null
      ? null
      : typeof raw.error === 'string'
        ? boundedText(raw.error, 2000)
        : formatJson(raw.error),
    snapshot,
    reading: normalizeReading(raw.reading, warnings),
    activeBatch: asString(raw.active_batch),
    conflicts: normalizeConflicts(raw.conflicts),
    warnings,
  };
}

/* ------------------------------------------------------------------ */
/* Task normalization                                                  */
/* ------------------------------------------------------------------ */

function normalizeHandoff(raw) {
  if (raw === null || raw === undefined) return null;
  if (!isPlainObject(raw)) return null;
  return {
    taskId: asString(raw.task_id),
    attemptId: asString(raw.attempt_id),
    inputSha256: asString(raw.input_sha256),
    artifactPath: asString(raw.artifact_path),
    instructions: asString(raw.instructions),
    input: raw.input === undefined ? null : sanitizeJson(raw.input),
    leaseExpiresAt: asString(raw.lease_expires_at),
  };
}

function normalizeEvents(raw) {
  if (!Array.isArray(raw)) return null;
  return raw.slice(0, 500).map((event) => {
    if (!isPlainObject(event)) {
      return { type: null, at: null, details: sanitizeJson(event) };
    }
    return {
      type: asString(event.type),
      at: asString(event.at),
      details: sanitizeJson(event),
    };
  });
}

function normalizeTask(raw) {
  if (!isPlainObject(raw)) {
    fail('invalid_response', '任务记录不是 JSON 对象。');
  }
  const id = nonEmptyString(raw.id);
  if (!id || id.length > 256 || /[\u0000-\u001f\u007f]/.test(id)) {
    fail('invalid_response', '任务记录缺少有效标识。');
  }
  let effects = null;
  if (Array.isArray(raw.effects)) {
    effects = raw.effects.filter((item) => typeof item === 'string').slice(0, 200);
  } else if (raw.effects !== undefined && raw.effects !== null) {
    effects = null;
  }

  return {
    id,
    kind: asString(raw.kind),
    paperId: asString(raw.paper_id),
    status: asString(raw.status),
    attemptId: asString(raw.attempt_id),
    inputSha256: asString(raw.input_sha256),
    planSha256: asString(raw.plan_sha256),
    plan: raw.plan == null ? null : sanitizeJson(raw.plan),
    approval: raw.approval == null ? null : sanitizeJson(raw.approval),
    events: normalizeEvents(raw.events),
    effects,
    handoff: normalizeHandoff(raw.handoff),
    error: raw.error == null
      ? null
      : typeof raw.error === 'string'
        ? boundedText(raw.error, 2000)
        : formatJson(raw.error),
  };
}

function normalizeTasksPayload(raw) {
  if (!isPlainObject(raw) || !Array.isArray(raw.tasks)) {
    fail('invalid_response', '任务响应缺少 tasks 数组。');
  }
  const warnings = [];
  const tasks = [];
  const seen = new Set();
  for (const item of raw.tasks.slice(0, 500)) {
    let task;
    try {
      task = normalizeTask(item);
    } catch (error) {
      warnings.push('任务列表中有一条记录无效，已跳过。');
      continue;
    }
    if (seen.has(task.id)) {
      warnings.push(`任务列表包含重复标识 ${task.id}，仅保留第一条。`);
      continue;
    }
    seen.add(task.id);
    tasks.push(task);
  }
  return { tasks, warnings };
}

function handoffBinding(task) {
  const handoff = task && task.handoff;
  if (!handoff) return { ok: false, reason: '尚未获取交接信息。' };
  if (!handoff.taskId || handoff.taskId !== task.id) {
    return { ok: false, reason: '交接载荷的任务标识与当前任务不一致。' };
  }
  if (!handoff.attemptId || !task.attemptId || handoff.attemptId !== task.attemptId) {
    return { ok: false, reason: '交接载荷的尝试标识与当前任务不一致，请重新获取交接信息。' };
  }
  if (!isSha256(handoff.inputSha256)) {
    return { ok: false, reason: '交接载荷未提供有效的输入摘要。' };
  }
  if (!handoff.artifactPath) {
    return { ok: false, reason: '交接载荷未提供预留产物位置。' };
  }
  return { ok: true, reason: '' };
}

function approvalPlanHash(approval) {
  if (!isPlainObject(approval)) return null;
  for (const key of ['plan_sha256', 'planSha256', 'plan_hash']) {
    if (typeof approval[key] === 'string' && approval[key]) return approval[key];
  }
  return null;
}

// Statuses a completed run request can leave behind. `running` is not
// included: the recorded outcome does not exist yet and the identical
// request must be replayed later.
const RUN_RECORDED_STATUSES = Object.freeze([
  'succeeded',
  'failed',
  'partial',
  'needs_review',
  'waiting_for_acp',
]);

function eventMatchesAttempt(event, types, planSha, attemptId) {
  if (!isPlainObject(event) || !types.includes(event.type)) return false;
  const details = isPlainObject(event.details) ? event.details : {};
  if (!shaEqual(details.plan_sha256, planSha)) return false;
  if (attemptId && typeof details.attempt_id === 'string' && details.attempt_id !== attemptId) return false;
  return true;
}

function approvalRecorded(task, planSha) {
  if (!task || !isPlainObject(task.approval)) return false;
  if (!shaEqual(task.planSha256, planSha)) return false;
  if (!shaEqual(approvalPlanHash(task.approval), planSha)) return false;
  if (Array.isArray(task.events)) {
    return task.events.some((event) => eventMatchesAttempt(event, ['approved'], planSha, task.attemptId));
  }
  return true;
}

function runRecordedForAttempt(task, planSha, attemptId) {
  if (!task) return false;
  if (!shaEqual(task.planSha256, planSha)) return false;
  if (!attemptId || task.attemptId !== attemptId) return false;
  return RUN_RECORDED_STATUSES.includes(task.status);
}

function runRequestOptions(task) {
  return task && task.kind === 'publish'
    ? { timeoutMs: PUBLISH_RUN_TIMEOUT_MS }
    : null;
}

function taskLatestEventAt(task) {
  if (!task || !Array.isArray(task.events)) return null;
  let latest = null;
  let latestTime = -1;
  for (const event of task.events) {
    if (!event || typeof event.at !== 'string') continue;
    const time = Date.parse(event.at);
    if (!Number.isNaN(time) && time >= latestTime) {
      latestTime = time;
      latest = event.at;
    }
  }
  return latest;
}

/* ------------------------------------------------------------------ */
/* Plan presentation helpers                                           */
/* ------------------------------------------------------------------ */

const PLAN_SECTION_DEFS = Object.freeze([
  { label: '摘要', aliases: ['summary', 'description'] },
  { label: '目标', aliases: ['target', 'destination'] },
  { label: '来源版本', aliases: ['source_version', 'snapshot_version', 'sourceVersion', 'target_version', 'source'] },
  { label: '变更前', aliases: ['before', 'before_summary', 'baseline'] },
  { label: '变更后', aliases: ['after', 'after_summary', 'proposed'] },
  { label: '变更内容', aliases: ['changes', 'diff', 'files'] },
  { label: '证据', aliases: ['evidence'] },
  { label: '影响范围', aliases: ['impact', 'scope', 'affected'] },
  { label: '备份', aliases: ['backup', 'backup_summary'] },
  { label: '恢复', aliases: ['restore', 'restore_summary', 'recovery'] },
  { label: '批次', aliases: ['batch', 'batch_id', 'previous_batch', 'active_batch'] },
  { label: '说明', aliases: ['notes'] },
]);

// Rendered in a dedicated conflict table instead of the generic plan dump.
const PLAN_CONFLICT_KEYS = Object.freeze(['conflicts']);

function pickFirstAlias(source, aliases) {
  for (const alias of aliases) {
    if (Object.prototype.hasOwnProperty.call(source, alias) && source[alias] !== null && source[alias] !== undefined) {
      return { key: alias, value: source[alias] };
    }
  }
  return null;
}

function planSections(plan) {
  if (plan === null || plan === undefined) return [];
  if (!isPlainObject(plan)) {
    return [{ label: '计划内容', value: formatTextValue(plan) }];
  }
  const sections = [];
  const used = new Set();
  for (const definition of PLAN_SECTION_DEFS) {
    const found = pickFirstAlias(plan, definition.aliases);
    if (!found) continue;
    used.add(found.key);
    sections.push({ label: definition.label, value: formatTextValue(found.value) });
  }
  const rest = Object.create(null);
  for (const key of Object.keys(plan)) {
    if (used.has(key)) continue;
    if (PLAN_CONFLICT_KEYS.includes(key)) continue;
    rest[key] = plan[key];
  }
  if (Object.keys(rest).length > 0) {
    sections.push({ label: '其他计划字段', value: formatJson(rest) });
  }
  return sections;
}

function firstStringValue(source, keys) {
  for (const key of keys) {
    if (typeof source[key] === 'string' && source[key]) return source[key];
  }
  return '';
}

function extractPlanFiles(plan) {
  if (!isPlainObject(plan)) return [];
  let files = plan.files;
  if (!Array.isArray(files) && Array.isArray(plan.changes)) {
    const candidate = plan.changes;
    if (candidate.every((item) => isPlainObject(item) && (item.path || item.name || item.target))) {
      files = candidate;
    }
  }
  if (!Array.isArray(files)) return [];
  return files
    .slice(0, 200)
    .filter((item) => isPlainObject(item))
    .map((item, index) => ({
      path: firstStringValue(item, ['path', 'name', 'target', 'file']) || `（第 ${index + 1} 项）`,
      action: firstStringValue(item, ['action', 'change', 'kind', 'type', 'status']),
      before: firstStringValue(item, ['before_sha256', 'existing_sha256', 'baseline_sha256', 'old_sha256', 'before']),
      after: firstStringValue(item, ['after_sha256', 'new_sha256', 'proposed_sha256', 'sha256', 'after']),
    }));
}

function planSourceVersionValue(plan) {
  if (!isPlainObject(plan)) return null;
  for (const key of ['source_version', 'snapshot_version', 'sourceVersion', 'target_version']) {
    if (typeof plan[key] === 'string' && plan[key]) return plan[key];
  }
  if (typeof plan.source === 'string' && plan.source) return plan.source;
  return null;
}

function planSourceVersion(plan, envelope) {
  const value = planSourceVersionValue(plan);
  if (value) return value;
  if (envelope && envelope.snapshot && envelope.snapshot.source) {
    if (envelope.snapshot.source.label) return envelope.snapshot.source.label;
    if (envelope.snapshot.source.sha256) return `来源 SHA-256 ${envelope.snapshot.source.sha256}`;
  }
  return '未提供';
}

function planConflicts(plan) {
  if (!isPlainObject(plan) || !Array.isArray(plan.conflicts)) return [];
  return plan.conflicts
    .slice(0, 100)
    .filter((item) => isPlainObject(item))
    .map(conflictRecord);
}

function planSummaryText(plan, limit = 4) {
  const lines = [];
  const conflicts = planConflicts(plan);
  if (conflicts.length > 0) {
    lines.push(`冲突：${conflicts.length} 项（服务不会执行该计划）`);
  }
  const sections = planSections(plan);
  if (sections.length === 0) {
    if (lines.length > 0) return lines.join('\n');
    return '计划内容未提供。';
  }
  lines.push(
    ...sections
      .slice(0, limit)
      .map((section) => `${section.label}：${truncateText(section.value.replace(/\s+/g, ' '), 400)}`),
  );
  return lines.join('\n');
}

/* ------------------------------------------------------------------ */
/* Labels and action controls                                          */
/* ------------------------------------------------------------------ */

const TASK_STATUS_LABELS = Object.freeze({
  queued: '排队中',
  awaiting_approval: '等待批准',
  approved: '已批准（未执行）',
  running: '执行中',
  waiting_for_acp: '等待人工/ACP',
  needs_review: '待人工核验',
  succeeded: '已成功',
  partial: '部分完成',
  failed: '失败',
  cancel_requested: '已请求取消',
  cancelled: '已取消',
});

const KIND_LABELS = Object.freeze({
  publish: '生成发布',
  paper_audit: '论文审计',
});

const ROLE_LABELS = Object.freeze({
  original: '原文',
  translation: '译文',
  supplement: '补充材料',
});

const ATTACHMENT_STATUS_LABELS = Object.freeze({
  available: '可用',
  missing: '缺失',
  not_expected: '未预设（无需提供）',
  unavailable: '不可用',
});

const READING_LABELS = Object.freeze({
  read: '已读',
  deep_read: '精读',
});

const SOURCE_STATUS_LABELS = Object.freeze({
  fresh: '新鲜',
  stale: '已过期',
  unavailable: '不可用',
  unknown: '未知',
});

function statusLabel(map, value, fallback = '未知') {
  if (!value) return fallback;
  return map[value] || `未知状态（${boundedText(value, 60)}）`;
}

function taskStatusTone(status) {
  if (status === 'succeeded') return 'success';
  if (status === 'failed' || status === 'cancelled') return 'error';
  if (status === 'partial' || status === 'needs_review') return 'warning';
  if (status === 'awaiting_approval' || status === 'approved' || status === 'running' || status === 'waiting_for_acp' || status === 'queued' || status === 'cancel_requested') {
    return 'info';
  }
  return 'neutral';
}

function attachmentTone(status) {
  if (status === 'available') return 'success';
  if (status === 'missing') return 'error';
  if (status === 'unavailable') return 'warning';
  if (status === 'not_expected') return 'neutral';
  return 'neutral';
}

function noteTone(note) {
  if (!note) return 'neutral';
  return attachmentTone(note.status);
}

function readingTone(status) {
  if (status === 'deep_read') return 'success';
  if (status === 'read') return 'info';
  return 'neutral';
}

function sourceTone(status) {
  if (status === 'fresh') return 'success';
  if (status === 'stale') return 'warning';
  if (status === 'unavailable') return 'error';
  return 'neutral';
}

function computeTaskControls(task, context) {
  const online = !!context.online;
  const busy = !!context.busy;
  const screenFresh = !!context.screenFresh;
  const preview = context.preview || null;

  const disabledReason = !online
    ? '连接已断开，请先重试连接。'
    : busy
      ? '正在处理上一个请求。'
      : '';
  const base = online && !busy;
  const status = task && typeof task.status === 'string' ? task.status : null;
  const planSha = task && isSha256(task.planSha256) ? task.planSha256 : null;
  const previewMatches = !!(preview && planSha && shaEqual(preview.planSha, planSha));
  const conflicts = planConflicts(task && task.plan);
  const conflictReason = conflicts.length > 0
    ? `冻结计划记录了 ${conflicts.length} 项冲突，服务不会执行；请先处理冲突并重新预览。`
    : '';
  const screenFreshReason = screenFresh ? '' : '来源不是最新状态，请先刷新来源。';

  const notFound = task ? '' : '任务不存在。';
  const statusReason = () => `任务状态为“${taskStatusLabel(status)}”，当前不可执行该操作。`;

  const previewControl = {
    enabled: base && !!task && PREVIEW_TASK_STATUSES.includes(status),
    reason: disabledReason
      || notFound
      || (PREVIEW_TASK_STATUSES.includes(status) ? '' : statusReason()),
  };

  let approveReason = disabledReason || notFound || screenFreshReason;
  if (!approveReason && status !== 'awaiting_approval') approveReason = statusReason();
  if (!approveReason && !planSha) approveReason = '任务未提供有效的计划摘要，不能批准。';
  if (!approveReason && !previewMatches) approveReason = '请先在当前连接中预览并核对计划摘要。';
  if (!approveReason && conflictReason) approveReason = conflictReason;
  const approve = { enabled: !approveReason, reason: approveReason };

  let runReason = disabledReason || notFound || screenFreshReason;
  if (!runReason && status !== 'approved') runReason = statusReason();
  if (!runReason && !planSha) runReason = '任务未提供有效的计划摘要，不能执行。';
  if (!runReason && !previewMatches) runReason = '请先在当前连接中预览并核对计划摘要。';
  if (!runReason && conflictReason) runReason = conflictReason;
  const run = { enabled: !runReason, reason: runReason };

  const retry = {
    enabled: base && !!task && RETRYABLE_TASK_STATUSES.includes(status),
    reason: disabledReason || notFound || (RETRYABLE_TASK_STATUSES.includes(status) ? '' : statusReason()),
  };

  const cancel = {
    enabled: base && !!task && CANCELABLE_TASK_STATUSES.includes(status),
    reason: disabledReason || notFound || (CANCELABLE_TASK_STATUSES.includes(status) ? '' : statusReason()),
  };

  const handoff = {
    enabled: base && !!task && HANDOFF_TASK_STATUSES.includes(status),
    reason: disabledReason || notFound || (HANDOFF_TASK_STATUSES.includes(status) ? '' : statusReason()),
  };

  const binding = handoffBinding(task);
  let resultReason = disabledReason || notFound;
  if (!resultReason && !binding.ok) resultReason = binding.reason;
  if (!resultReason && !HANDOFF_TASK_STATUSES.includes(status)) resultReason = statusReason();
  const result = { enabled: !resultReason, reason: resultReason };

  return { preview: previewControl, approve, run, retry, cancel, handoff, result };
}

function computeCreateControls(context, paperId) {
  const disabledReason = !context.online
    ? '连接已断开，请先重试连接。'
    : context.busy
      ? '正在处理上一个请求。'
      : '';
  const base = context.online && !context.busy;
  // An existing active batch is the normal baseline for the next publish
  // plan. Only a missing source snapshot prevents freezing a plan at all.
  const sourceReason = context.hasSnapshot ? '' : '来源不可用，暂无可用快照；请先刷新来源。';
  return {
    publish: {
      enabled: base && !!context.hasSnapshot,
      reason: disabledReason || sourceReason,
    },
    paperAudit: {
      enabled: base && !!paperId,
      reason: disabledReason || (!paperId ? '论文缺少有效标识。' : ''),
    },
  };
}

function computeReadingControls(paperId, currentStatus, context) {
  const disabledReason = !context.online
    ? '连接已断开，请先重试连接。'
    : context.busy
      ? '正在处理上一个请求。'
      : '';
  const base = context.online && !context.busy && !!paperId;
  const readEnabled = base && currentStatus !== 'read' && currentStatus !== 'deep_read';
  const deepEnabled = base && currentStatus !== 'deep_read';
  return {
    read: {
      enabled: readEnabled,
      reason: disabledReason || (!paperId ? '论文缺少有效标识。' : readEnabled ? '' : '已记录为已读或精读。'),
    },
    deepRead: {
      enabled: deepEnabled,
      reason: disabledReason || (!paperId ? '论文缺少有效标识。' : deepEnabled ? '' : '已记录为精读。'),
    },
  };
}

function taskStatusLabel(status) {
  return statusLabel(TASK_STATUS_LABELS, status);
}

function kindLabel(kind) {
  return statusLabel(KIND_LABELS, kind);
}

function roleLabel(role) {
  return statusLabel(ROLE_LABELS, role);
}

function attachmentStatusLabel(status) {
  return statusLabel(ATTACHMENT_STATUS_LABELS, status);
}

function readingLabel(status) {
  return status ? statusLabel(READING_LABELS, status, '未确认') : '未确认';
}

function sourceStatusLabel(status) {
  return statusLabel(SOURCE_STATUS_LABELS, status);
}

/* ------------------------------------------------------------------ */
/* DOM helpers                                                         */
/* ------------------------------------------------------------------ */

function createBadge(parent, text, tone, title) {
  const badge = parent.createEl('span', { cls: `rla-wb-badge${tone ? ` is-${tone}` : ''}` });
  badge.setText(text);
  if (title) badge.title = title;
  return badge;
}

function createButton(parent, text, onClick, options = {}) {
  const button = parent.createEl('button', {
    cls: `rla-wb-button${options.cls ? ` ${options.cls}` : ''}`,
  });
  button.type = 'button';
  button.setText(text);
  button.disabled = !!options.disabled;
  if (options.title) {
    button.title = options.title;
    button.setAttribute('aria-label', options.title);
  }
  if (onClick && !options.disabled) {
    button.addEventListener('click', () => {
      try {
        const result = onClick();
        if (result && typeof result.catch === 'function') {
          result.catch((error) => {
            console.error('RLA Workbench action failed.', error && error.code ? error.code : 'unexpected');
          });
        }
      } catch (error) {
        console.error('RLA Workbench action failed.', error && error.code ? error.code : 'unexpected');
      }
    });
  }
  return button;
}

function createKvRow(parent, label, value, options = {}) {
  const row = parent.createDiv({ cls: 'rla-wb-kv-row' });
  row.createDiv({ cls: 'rla-wb-kv-label', text: label });
  if (options.pre) {
    const pre = row.createEl('pre', { cls: 'rla-wb-pre rla-wb-kv-value' });
    pre.setText(value == null || value === '' ? '未提供' : String(value));
    return pre;
  }
  const valueEl = row.createDiv({
    cls: `rla-wb-kv-value${options.code ? ' rla-wb-code' : ''}`,
  });
  valueEl.setText(value == null || value === '' ? '未提供' : String(value));
  return valueEl;
}

function renderConflictDiff(parent, diff) {
  const excerpt = diffExcerpt(diff);
  const pre = parent.createEl('pre', { cls: 'rla-wb-pre rla-wb-conflict-diff' });
  pre.setText(excerpt.text || '服务未提供文本差异。');
  if (excerpt.truncated) {
    const details = parent.createEl('details', { cls: 'rla-wb-details' });
    details.createEl('summary', { text: '查看完整差异' });
    const full = details.createEl('pre', { cls: 'rla-wb-pre' });
    full.setText(boundedText(diff, DIFF_FULL_MAX_CHARS));
  }
  return excerpt;
}

function renderConflictRecord(parent, conflict) {
  if (!conflict || conflict.structured === false) {
    parent.setText(conflict && conflict.text ? boundedText(conflict.text, 2000) : '未提供冲突详情。');
    return;
  }
  const title = parent.createDiv({ cls: 'rla-wb-conflict-title' });
  title.setText(`${conflict.area} · ${conflict.path || '路径未提供'} · ${conflict.kind}`);
  createKvRow(parent, '期望 SHA-256', conflict.expected || null, { code: true });
  createKvRow(parent, '实际 SHA-256', conflict.observed || null, { code: true });
  if (conflict.diff) renderConflictDiff(parent, conflict.diff);
  else parent.createDiv({ cls: 'rla-wb-muted', text: '服务未提供文本差异。' });
}

function createSection(parent, title, options = {}) {
  const section = parent.createDiv({ cls: `rla-wb-card${options.cls ? ` ${options.cls}` : ''}` });
  const header = section.createDiv({ cls: 'rla-wb-card-header' });
  const titleEl = header.createEl('h3', { cls: 'rla-wb-card-title' });
  titleEl.setText(title);
  let actionEl = null;
  if (options.action) actionEl = header.createDiv({ cls: 'rla-wb-card-action' });
  const body = section.createDiv({ cls: 'rla-wb-card-body' });
  return { section, header, body, actionEl };
}

function createTable(parent, headers) {
  const wrap = parent.createDiv({ cls: 'rla-wb-table-wrap' });
  const table = wrap.createEl('table', { cls: 'rla-wb-table' });
  const head = table.createEl('thead');
  const headRow = head.createEl('tr');
  for (const header of headers) {
    const th = headRow.createEl('th');
    th.setText(header);
  }
  const tbody = table.createEl('tbody');
  return { wrap, table, tbody };
}

function createStat(parent, label, value, hint, tone) {
  const card = parent.createDiv({ cls: `rla-wb-stat${tone ? ` is-${tone}` : ''}` });
  card.createDiv({ cls: 'rla-wb-stat-label', text: label });
  const valueEl = card.createDiv({ cls: 'rla-wb-stat-value' });
  valueEl.setText(String(value));
  if (hint) card.createDiv({ cls: 'rla-wb-stat-hint', text: hint });
}

function renderEmpty(parent, text) {
  const empty = parent.createDiv({ cls: 'rla-wb-empty' });
  empty.setText(text);
}

function renderWarnings(parent, title, warnings) {
  const list = (warnings || []).filter((item) => typeof item === 'string' && item);
  if (list.length === 0) return;
  const details = parent.createEl('details', { cls: 'rla-wb-warnings' });
  const summary = details.createEl('summary');
  summary.setText(`${title}（${list.length}）`);
  const ul = details.createEl('ul');
  for (const warning of list.slice(0, 100)) {
    const li = ul.createEl('li');
    li.setText(boundedText(warning, 1000));
  }
}

function renderJsonDetails(parent, summaryText, value) {
  const details = parent.createEl('details', { cls: 'rla-wb-details' });
  const summary = details.createEl('summary');
  summary.setText(summaryText);
  const pre = details.createEl('pre', { cls: 'rla-wb-pre' });
  pre.setText(formatJson(value));
}

function renderControlReasons(parent, controls, keys) {
  const reasons = [];
  for (const key of keys) {
    const control = controls[key];
    if (!control || control.enabled || !control.reason) continue;
    if (!reasons.includes(control.reason)) reasons.push(control.reason);
  }
  if (reasons.length === 0) return;
  const box = parent.createDiv({ cls: 'rla-wb-control-reasons' });
  for (const reason of reasons) {
    box.createDiv({ cls: 'rla-wb-control-reason', text: reason });
  }
}

function summarizeNotes(papers) {
  const stats = {
    available: 0,
    missing: 0,
    unavailable: 0,
    not_expected: 0,
    unknown: 0,
    unprovided: 0,
  };
  for (const paper of papers) {
    if (!paper.note) {
      stats.unprovided += 1;
      continue;
    }
    const status = paper.note.status;
    if (Object.prototype.hasOwnProperty.call(stats, status)) stats[status] += 1;
    else stats.unknown += 1;
  }
  return stats;
}

function summarizeAttachments(papers) {
  const stats = {
    available: 0,
    missing: 0,
    unavailable: 0,
    not_expected: 0,
    unknown: 0,
    unprovidedPapers: 0,
    noRecordPapers: 0,
    papersWithAvailable: 0,
  };
  for (const paper of papers) {
    if (paper.attachments === null) {
      stats.unprovidedPapers += 1;
      continue;
    }
    if (paper.attachments.length === 0) {
      stats.noRecordPapers += 1;
      continue;
    }
    let hasAvailable = false;
    for (const attachment of paper.attachments) {
      const status = attachment.status;
      if (Object.prototype.hasOwnProperty.call(stats, status)) stats[status] += 1;
      else stats.unknown += 1;
      if (status === 'available') hasAvailable = true;
    }
    if (hasAvailable) stats.papersWithAvailable += 1;
  }
  return stats;
}

function summarizeReading(reading, papers) {
  let read = 0;
  let deepRead = 0;
  for (const paper of papers) {
    const status = reading ? reading[paper.id] : null;
    if (status === 'read') read += 1;
    else if (status === 'deep_read') deepRead += 1;
  }
  return {
    read,
    deepRead,
    confirmed: read + deepRead,
    unconfirmed: Math.max(0, papers.length - read - deepRead),
  };
}

function countTasks(tasks) {
  const counts = {
    total: tasks.length,
    awaitingApproval: 0,
    running: 0,
    needsReview: 0,
    failed: 0,
    partial: 0,
    succeeded: 0,
    cancelled: 0,
    unknown: 0,
  };
  for (const task of tasks) {
    switch (task.status) {
      case 'awaiting_approval':
        counts.awaitingApproval += 1;
        break;
      case 'approved':
      case 'running':
      case 'waiting_for_acp':
        counts.running += 1;
        break;
      case 'needs_review':
        counts.needsReview += 1;
        break;
      case 'failed':
        counts.failed += 1;
        break;
      case 'partial':
        counts.partial += 1;
        break;
      case 'succeeded':
        counts.succeeded += 1;
        break;
      case 'cancelled':
      case 'cancel_requested':
        counts.cancelled += 1;
        break;
      default:
        counts.unknown += 1;
    }
  }
  return counts;
}

function noteStatusSummary(note) {
  if (!note) return { text: '未提供', tone: 'neutral' };
  if (note.status === 'available' && !note.path) {
    return { text: '可用但无路径', tone: 'warning' };
  }
  if (!note.status) return { text: '未知', tone: 'neutral' };
  return { text: attachmentStatusLabel(note.status), tone: noteTone(note) };
}

function attachmentStatusSummary(attachments) {
  if (attachments === null) return { text: '未提供', tone: 'neutral' };
  if (attachments.length === 0) return { text: '无', tone: 'neutral' };
  const counts = { available: 0, missing: 0, unavailable: 0, not_expected: 0, unknown: 0 };
  for (const attachment of attachments) {
    if (Object.prototype.hasOwnProperty.call(counts, attachment.status)) counts[attachment.status] += 1;
    else counts.unknown += 1;
  }
  const parts = [];
  if (counts.available) parts.push(`${counts.available} 可用`);
  if (counts.missing) parts.push(`${counts.missing} 缺失`);
  if (counts.unavailable) parts.push(`${counts.unavailable} 不可用`);
  if (counts.not_expected) parts.push(`${counts.not_expected} 未预设`);
  if (counts.unknown) parts.push(`${counts.unknown} 未知`);
  const tone = counts.missing > 0
    ? 'error'
    : counts.unavailable > 0 || counts.unknown > 0
      ? 'warning'
      : counts.available > 0
        ? 'success'
        : 'neutral';
  return { text: parts.join(' · ') || '无', tone };
}

function hasOwn(object, key) {
  return !!object && Object.prototype.hasOwnProperty.call(object, key);
}

/* ------------------------------------------------------------------ */
/* Confirmation modal                                                  */
/* ------------------------------------------------------------------ */

class RlaConfirmModal extends Modal {
  constructor(app, options) {
    super(app);
    this.options = options || {};
    this.busy = false;
    this.confirmLabel = this.options.confirmText || '确认';
    this.cancelButton = null;
    this.confirmButton = null;
    this.errorEl = null;
  }

  onOpen() {
    this.titleEl.setText(this.options.title || '确认操作');
    this.contentEl.classList.add('rla-wb-modal');

    const message = this.contentEl.createEl('p', { cls: 'rla-wb-modal-message' });
    message.setText(this.options.message || '请确认是否继续。');

    if (this.options.details) {
      const details = this.contentEl.createEl('pre', { cls: 'rla-wb-pre rla-wb-modal-details' });
      details.setText(this.options.details);
    }

    this.errorEl = this.contentEl.createDiv({ cls: 'rla-wb-modal-error' });

    const actions = this.contentEl.createDiv({ cls: 'rla-wb-button-row rla-wb-modal-actions' });
    this.cancelButton = createButton(actions, '取消', () => this.close(), {
      cls: 'rla-wb-secondary',
      disabled: this.busy,
    });
    this.confirmButton = createButton(actions, this.confirmLabel, () => this.handleConfirm(), {
      cls: this.options.confirmTone === 'danger' ? 'rla-wb-danger' : 'rla-wb-primary',
      disabled: this.busy,
    });
  }

  async handleConfirm() {
    if (this.busy) return;
    this.busy = true;
    this.errorEl.setText('');
    this.confirmButton.disabled = true;
    this.confirmButton.setText('处理中…');
    if (this.cancelButton) this.cancelButton.disabled = true;
    try {
      await this.options.onConfirm();
      this.close();
    } catch (error) {
      this.busy = false;
      this.confirmButton.disabled = false;
      this.confirmButton.setText(this.confirmLabel);
      if (this.cancelButton) this.cancelButton.disabled = false;
      this.errorEl.setText(errorText(error));
    }
  }

  onClose() {
    this.contentEl.empty();
    const notifyClosed = this.options && this.options.onClosed;
    if (typeof notifyClosed !== 'function') return;
    try {
      notifyClosed();
    } catch (error) {
      // Focus restoration must never prevent the modal from closing.
    }
    // The host restores its own focus target as part of closing; re-assert
    // on the next task so focus lands back in the owning workbench view.
    if (typeof window !== 'undefined' && typeof window.setTimeout === 'function') {
      window.setTimeout(() => {
        try {
          notifyClosed();
        } catch (error) {
          // The view may have been closed in the meantime.
        }
      }, 0);
    }
  }
}

/* ------------------------------------------------------------------ */
/* Workbench view                                                      */
/* ------------------------------------------------------------------ */

class RlaWorkbenchView extends ItemView {
  constructor(leaf, plugin) {
    super(leaf);
    this.plugin = plugin;
    this.routes = [{ name: 'dashboard' }];
    this.search = '';
    this.notice = null;
    this.draftPort = String(DEFAULT_PORT);
    this.draftToken = '';
    this.resultDrafts = new Map();
    this.pendingRender = false;
    this.focusOutHandler = null;
    this.closed = false;
  }

  getViewType() {
    return VIEW_TYPE;
  }

  getDisplayText() {
    return 'RLA 工作台';
  }

  getIcon() {
    return 'book-open';
  }

  async onOpen() {
    this.closed = false;
    this.contentEl.classList.add('rla-wb-view');
    this.focusOutHandler = () => {
      if (!this.pendingRender) return;
      window.setTimeout(() => {
        if (this.pendingRender && !this.isEditing()) {
          this.pendingRender = false;
          this.render();
        }
      }, 0);
    };
    this.contentEl.addEventListener('focusout', this.focusOutHandler);
    this.render();
    if (this.plugin.session) {
      try {
        await this.plugin.readAll(false, { background: true });
      } catch (error) {
        // The plugin records the failure and broadcasts the disconnected state.
      }
    }
  }

  async onClose() {
    this.closed = true;
    if (this.focusOutHandler) {
      this.contentEl.removeEventListener('focusout', this.focusOutHandler);
      this.focusOutHandler = null;
    }
    this.contentEl.empty();
  }

  currentRoute() {
    return this.routes[this.routes.length - 1] || { name: 'dashboard' };
  }

  isEditing() {
    if (typeof document === 'undefined') return false;
    const active = document.activeElement;
    if (!active || !this.contentEl.contains(active)) return false;
    return active.tagName === 'INPUT' || active.tagName === 'TEXTAREA' || active.tagName === 'SELECT';
  }

  requestRender(defer) {
    if (this.closed || !this.contentEl) return;
    if (defer && this.isEditing()) {
      this.pendingRender = true;
      return;
    }
    this.pendingRender = false;
    this.render();
  }

  render() {
    if (this.closed || !this.contentEl) return;
    const scrollTop = this.contentEl.scrollTop || 0;
    this.contentEl.empty();
    this.contentEl.classList.toggle('rla-wb-offline', this.plugin.state !== 'online');

    if (!this.plugin.session) {
      // Without a session the connect form comes first, but both it and the
      // read-only pending receipts must remain reachable by scrolling.
      const main = this.contentEl.createDiv({ cls: 'rla-wb-main' });
      this.renderConnect(main);
      this.renderPendingReceipts(main, { interactive: false });
      this.contentEl.scrollTop = scrollTop;
      return;
    }

    this.renderHeader(this.contentEl);
    this.renderBanners(this.contentEl);
    this.renderNotice(this.contentEl);

    const main = this.contentEl.createDiv({ cls: 'rla-wb-main' });
    // This entry is independent of every task status and route, so a lost
    // approval, run, retry, cancel, create, or reading response stays visible
    // even when the latest task already reads approved/running/succeeded. It
    // lives at the top of the scrollable main area so a dense route cannot
    // flex-shrink the card and clip its buttons.
    this.renderPendingReceipts(main, { interactive: true });

    const route = this.currentRoute();
    if (route.name === 'category') this.renderCategory(main, route);
    else if (route.name === 'paper') this.renderPaper(main, route);
    else if (route.name === 'tasks') this.renderTasks(main);
    else if (route.name === 'task') this.renderTask(main, route);
    else this.renderDashboard(main);

    this.contentEl.scrollTop = scrollTop;
  }

  renderNotice(parent) {
    if (!this.notice) return;
    const kind = ['error', 'success', 'warning', 'info'].includes(this.notice.kind)
      ? this.notice.kind
      : 'info';
    const banner = parent.createDiv({ cls: `rla-wb-banner is-${kind}` });
    const text = banner.createDiv({ cls: 'rla-wb-banner-text' });
    text.setText(this.notice.text || '');
    createButton(banner, '关闭', () => {
      this.notice = null;
      this.render();
    }, { cls: 'rla-wb-banner-dismiss', title: '关闭提示' });
  }

  renderHeader(root) {
    const session = this.plugin.session;
    if (!session) return;
    const plugin = this.plugin;
    const envelope = plugin.data ? plugin.data.envelope : null;
    const header = root.createDiv({ cls: 'rla-wb-header' });
    const top = header.createDiv({ cls: 'rla-wb-header-top' });
    const titles = top.createDiv({ cls: 'rla-wb-header-titles' });
    titles.createEl('h2', { cls: 'rla-wb-title', text: 'RLA 文献工作台' });

    const meta = titles.createDiv({ cls: 'rla-wb-meta' });
    meta.setText(
      `工作区 ${shortId(session.workspaceId)} · 服务 ${HOST}:${session.port} · 标记 ${session.markerPath || '未提供'}`,
    );

    const chips = top.createDiv({ cls: 'rla-wb-chips' });
    const stateLabel = plugin.state === 'online'
      ? '已连接'
      : plugin.state === 'connecting'
        ? '连接中'
        : '已断开';
    createBadge(
      chips,
      stateLabel,
      plugin.state === 'online' ? 'success' : plugin.state === 'connecting' ? 'info' : 'error',
    );
    if (plugin.busy > 0) createBadge(chips, '处理中', 'info');
    if (envelope) {
      createBadge(chips, `来源 ${sourceStatusLabel(envelope.sourceStatus)}`, sourceTone(envelope.sourceStatus));
      if (envelope.activeBatch) createBadge(chips, '活动批次', 'info');
      if (envelope.snapshot) {
        createBadge(chips, `快照 ${shortSha(envelope.snapshot.version)}`, 'neutral');
      }
    }

    const nav = header.createDiv({ cls: 'rla-wb-nav' });
    const routeName = this.currentRoute().name;
    const literatureActive = routeName === 'dashboard' || routeName === 'category' || routeName === 'paper';
    const tasksActive = routeName === 'tasks' || routeName === 'task';
    createButton(nav, '文献', () => {
      this.routes = [{ name: 'dashboard' }];
      this.notice = null;
      this.render();
    }, {
      cls: `rla-wb-nav-button${literatureActive ? ' is-active' : ''}`,
      disabled: plugin.busy > 0,
      title: plugin.busy > 0 ? '正在处理上一个请求。' : '',
    });
    createButton(nav, '任务中心', () => {
      this.routes = [{ name: 'tasks' }];
      this.notice = null;
      this.render();
    }, {
      cls: `rla-wb-nav-button${tasksActive ? ' is-active' : ''}`,
      disabled: plugin.busy > 0,
      title: plugin.busy > 0 ? '正在处理上一个请求。' : '',
    });

    const actions = header.createDiv({ cls: 'rla-wb-actions' });
    const refreshLabel = plugin.state === 'online' ? '刷新数据' : '重试连接';
    createButton(actions, refreshLabel, () => this.runAction(async () => {
      await plugin.readAll(false);
      return plugin.state === 'online' ? '快照与任务已刷新。' : '';
    }), {
      disabled: plugin.busy > 0,
      title: plugin.busy > 0 ? '正在处理上一个请求。' : '重新读取快照和任务，不刷新来源。',
    });
    createButton(actions, '刷新来源', () => this.runAction(async () => {
      await plugin.readAll(true);
      const status = plugin.data ? plugin.data.envelope.sourceStatus : 'unknown';
      return status === 'fresh' ? '来源已刷新。' : `刷新请求已返回，来源状态：${sourceStatusLabel(status)}。`;
    }), {
      disabled: plugin.busy > 0 || plugin.state !== 'online',
      title: plugin.busy > 0
        ? '正在处理上一个请求。'
        : plugin.state !== 'online'
          ? '连接断开时不能刷新来源，请先重试连接。'
          : '检查来源并保留最近一次成功快照。',
    });
    createButton(actions, '断开', () => this.handleDisconnect(), {
      cls: 'rla-wb-secondary',
      disabled: plugin.busy > 0,
      title: plugin.busy > 0 ? '请等待当前请求结束再断开。' : '清除内存中的令牌并断开连接。',
    });
  }

  renderBanners(root) {
    const plugin = this.plugin;
    const session = plugin.session;
    if (!session) return;

    if (plugin.state !== 'online') {
      const banner = root.createDiv({ cls: 'rla-wb-banner is-error' });
      const connectivityCodes = ['network', 'timeout', 'redirect', 'unauthorized', 'forbidden'];
      const disconnected = connectivityCodes.includes(plugin.lastErrorCode);
      const heading = session.authFailed
        ? '服务拒绝了本次令牌'
        : disconnected
          ? '连接已断开'
          : '数据刷新失败，操作已暂停';
      const strong = banner.createEl('strong');
      strong.setText(heading);
      const detail = banner.createDiv({ cls: 'rla-wb-banner-detail' });
      detail.setText(
        plugin.lastSuccessAt
          ? `保留 ${formatTimestamp(plugin.lastSuccessAt)} 的最后成功快照；审批、执行、阅读确认和文件打开已禁用。`
          : '尚无成功快照；审批、执行、阅读确认和文件打开已禁用。',
      );
      if (plugin.lastError) {
        const errorEl = banner.createDiv({ cls: 'rla-wb-banner-detail rla-wb-error-text' });
        errorEl.setText(plugin.lastError);
      }
      if (session.authFailed) {
        const hint = banner.createDiv({ cls: 'rla-wb-banner-detail' });
        hint.setText('令牌只保存在内存中。请断开后重新输入本次服务的令牌。');
      }
      const actions = banner.createDiv({ cls: 'rla-wb-banner-actions' });
      createButton(actions, '重试连接', () => this.runAction(async () => {
        await plugin.readAll(false);
        return '连接已恢复。';
      }), {
        disabled: plugin.busy > 0,
        title: plugin.busy > 0 ? '正在处理上一个请求。' : '重新校验 Vault 标记并读取快照与任务。',
      });
      createButton(actions, '断开并清除令牌', () => this.handleDisconnect(), {
        cls: 'rla-wb-secondary',
        disabled: plugin.busy > 0,
        title: plugin.busy > 0 ? '请等待当前请求结束再断开。' : '清除内存中的令牌；保留上一次成功快照供只读查看。',
      });
    }

    this.renderSourceBanner(root);
    if (plugin.contentLayoutAvailable === false) {
      const banner = root.createDiv({ cls: 'rla-wb-banner is-warning' });
      const strong = banner.createEl('strong');
      strong.setText('Vault 内容目录不完整');
      const detail = banner.createDiv({ cls: 'rla-wb-banner-detail' });
      detail.setText('未找到 Generated、Handwritten、Assets 三个目录，文件导航将不可用。');
    }
  }

  renderSourceBanner(root) {
    const data = this.plugin.data;
    if (!data) return;
    const envelope = data.envelope;
    const status = envelope.sourceStatus;
    if (status === 'fresh' && envelope.snapshot) return;

    const tone = status === 'fresh' ? 'warning' : sourceTone(status) === 'neutral' ? 'warning' : sourceTone(status);
    const banner = root.createDiv({ cls: `rla-wb-banner is-${tone}` });
    const strong = banner.createEl('strong');
    if (status === 'stale') strong.setText('来源已过期');
    else if (status === 'unavailable') strong.setText('来源不可用');
    else if (status === 'fresh') strong.setText('来源刷新成功，但未返回快照');
    else strong.setText('来源状态未知');

    const detail = banner.createDiv({ cls: 'rla-wb-banner-detail' });
    const facts = [];
    if (envelope.refreshedAt) facts.push(`刷新时间 ${formatTimestamp(envelope.refreshedAt)}`);
    if (envelope.attemptedAt) facts.push(`尝试时间 ${formatTimestamp(envelope.attemptedAt)}`);
    facts.push(envelope.snapshot ? '下方显示最近一次成功快照。' : '尚无成功快照。');
    detail.setText(facts.join(' · '));

    if (envelope.error) {
      const errorEl = banner.createDiv({ cls: 'rla-wb-banner-detail rla-wb-error-text' });
      errorEl.setText(envelope.error);
    }

    if (this.plugin.state === 'online') {
      const actions = banner.createDiv({ cls: 'rla-wb-banner-actions' });
      createButton(actions, '刷新来源', () => this.runAction(async () => {
        await this.plugin.readAll(true);
        const latest = this.plugin.data ? this.plugin.data.envelope.sourceStatus : 'unknown';
        return latest === 'fresh' ? '来源已刷新。' : `刷新请求已返回，来源状态：${sourceStatusLabel(latest)}。`;
      }), {
        disabled: this.plugin.busy > 0,
        title: this.plugin.busy > 0 ? '正在处理上一个请求。' : '重新检查来源。',
      });
    }
  }

  renderPendingReceipts(parent, options = {}) {
    const plugin = this.plugin;
    const records = plugin.pendingOperations();
    if (records.length === 0) return;
    const section = createSection(parent, `待核对操作（${records.length}）`);
    const note = section.body.createDiv({ cls: 'rla-wb-note' });
    note.setText(
      '这些请求的响应在本地丢失。原幂等键与请求体只保留在本次 Obsidian 会话内存中；'
      + '重连同一工作区后可先做只读对账，或显式使用原键重放。插件不会自动重发。',
    );
    for (const record of records) {
      const card = section.body.createDiv({ cls: 'rla-wb-pending-card' });
      const title = card.createDiv({ cls: 'rla-wb-conflict-title' });
      let subject;
      if (record.action === 'create') subject = '新任务';
      else if (record.action === 'reading') {
        const paperId = isPlainObject(record.body) && record.body.paper_id
          ? record.body.paper_id
          : '未提供';
        subject = `论文 ${shortId(paperId)}`;
      } else subject = `任务 ${shortId(record.taskId)}`;
      title.setText(`${record.label} · ${subject}`);

      createKvRow(card, '请求', `POST ${record.path}`, { code: true });
      createKvRow(card, '发起时间', formatTimestamp(record.createdAt));
      createKvRow(card, '幂等键', shortId(record.key), { code: true });
      createKvRow(card, '请求体', formatJson(record.body), { pre: true });
      if (Array.isArray(record.candidates) && record.candidates.length > 0) {
        createKvRow(
          card,
          '候选线索',
          `${record.candidates.map((id) => shortId(id)).join('、')}`
            + '（可能由其他客户端创建；只有使用原键重放得到确切回执才结案。）',
        );
      }
      if (Array.isArray(record.clues) && record.clues.length > 0) {
        createKvRow(
          card,
          '候选线索',
          `${record.clues.map((clue) => boundedText(clue, 200)).join('、')}`
            + '（历史事件，不证明本次产物；只有使用原键重放得到确切回执才结案。）',
        );
      }
      if (record.lastError) {
        createKvRow(card, '最后一次错误', boundedText(record.lastError, 500));
      }

      const workspaceMatches = !!(plugin.session
        && plugin.session.workspaceId === record.workspaceId);
      let disabledReason = '';
      if (options.interactive === false) disabledReason = '重新连接后可用。';
      else if (!plugin.session) disabledReason = '尚未连接工作区。';
      else if (!workspaceMatches) disabledReason = '该操作属于其他工作区，当前连接不能核对。';
      else if (plugin.state !== 'online') disabledReason = '连接未处于可用状态，请先重试连接。';
      else if (plugin.busy > 0) disabledReason = '正在处理上一个请求。';
      const enabled = !disabledReason;

      const actions = card.createDiv({ cls: 'rla-wb-button-row' });
      createButton(actions, '查询回执', () => this.runAction(async () => {
        const outcome = await plugin.queryPendingReceipt(record.signature);
        return outcome.settled
          ? '只读对账已确认该操作完成。'
          : `只读对账尚未确认：${outcome.detail}`;
      }), {
        cls: 'rla-wb-secondary',
        disabled: !enabled,
        title: disabledReason || '只读取最新快照与任务，不重发原请求。',
      });
      createButton(actions, '使用原键重放', () => this.openPendingReplay(record), {
        cls: 'rla-wb-danger',
        disabled: !enabled,
        title: disabledReason
          || '以相同方法、路径、请求体和原幂等键再次发送；服务已处理时只返回记录的回执。',
      });
    }
  }

  renderConnect(root) {
    this.renderNotice(root);

    const wrap = root.createDiv({ cls: 'rla-wb-connect' });
    const heading = wrap.createEl('h2', { cls: 'rla-wb-connect-title', text: 'RLA Workbench' });
    const intro = wrap.createEl('p', { cls: 'rla-wb-muted' });
    intro.setText('连接本机隔离工作台。连接信息只保存在本次 Obsidian 会话的内存中。');

    const card = wrap.createDiv({ cls: 'rla-wb-card' });
    const body = card.createDiv({ cls: 'rla-wb-card-body rla-wb-connect-body' });

    const portLabel = body.createEl('label', { cls: 'rla-wb-field-label', text: '服务端口' });
    const portInput = body.createEl('input', { cls: 'rla-wb-input' });
    portInput.type = 'text';
    portInput.inputMode = 'numeric';
    portInput.autocomplete = 'off';
    portInput.spellcheck = false;
    portInput.value = this.draftPort;
    portInput.setAttribute('aria-label', '服务端口');
    portLabel.setAttribute('for', 'rla-wb-port');
    portInput.id = 'rla-wb-port';
    portInput.addEventListener('input', () => {
      this.draftPort = portInput.value;
    });

    const tokenLabel = body.createEl('label', { cls: 'rla-wb-field-label', text: '本次服务令牌' });
    const tokenInput = body.createEl('input', { cls: 'rla-wb-input' });
    tokenInput.type = 'password';
    tokenInput.autocomplete = 'off';
    tokenInput.spellcheck = false;
    tokenInput.value = this.draftToken;
    tokenInput.setAttribute('aria-label', '本次服务令牌');
    tokenLabel.setAttribute('for', 'rla-wb-token');
    tokenInput.id = 'rla-wb-token';
    tokenInput.addEventListener('input', () => {
      this.draftToken = tokenInput.value;
    });

    const onEnter = (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        void this.handleConnect();
      }
    };
    portInput.addEventListener('keydown', onEnter);
    tokenInput.addEventListener('keydown', onEnter);

    const actions = body.createDiv({ cls: 'rla-wb-button-row' });
    createButton(actions, this.plugin.busy > 0 ? '连接中…' : '连接工作区', () => this.handleConnect(), {
      cls: 'rla-wb-primary',
      disabled: this.plugin.busy > 0,
      title: this.plugin.busy > 0 ? '正在连接。' : '校验 Vault 标记并连接 127.0.0.1 上的服务。',
    });

    const security = card.createDiv({ cls: 'rla-wb-card-body rla-wb-security' });
    const securityTitle = security.createEl('h3', { cls: 'rla-wb-card-title', text: '安全边界' });
    const list = security.createEl('ul', { cls: 'rla-wb-security-list' });
    for (const text of [
      '令牌只保存在内存中，不写入 Vault、插件数据或日志。',
      '只连接 127.0.0.1 的指定端口，不使用重定向、代理或云端回退。',
      '连接前核对当前 Vault 的 RLA-Workbench.json 标记。',
      '当前版本不写入 Vault，也不修改插件设置。',
    ]) {
      const li = list.createEl('li');
      li.setText(text);
    }

    if (heading && this.plugin.lastError && !this.notice) {
      const error = wrap.createDiv({ cls: 'rla-wb-banner is-error' });
      const errorTextEl = error.createDiv({ cls: 'rla-wb-banner-detail' });
      errorTextEl.setText(this.plugin.lastError);
    }

    if (this.plugin.data) this.renderRetainedSummary(wrap);
  }

  renderRetainedSummary(parent) {
    const data = this.plugin.data;
    const envelope = data ? data.envelope : null;
    if (!envelope) return;
    const snapshot = envelope.snapshot;
    const card = parent.createDiv({ cls: 'rla-wb-card rla-wb-retained' });
    const header = card.createDiv({ cls: 'rla-wb-card-header' });
    const title = header.createEl('h3', { cls: 'rla-wb-card-title', text: '上次成功快照（内存保留，只读）' });
    const body = card.createDiv({ cls: 'rla-wb-card-body' });
    createKvRow(body, '工作区', shortId(envelope.workspaceId));
    createKvRow(body, '最后成功时间', this.plugin.lastSuccessAt ? formatTimestamp(this.plugin.lastSuccessAt) : '未提供');
    createKvRow(body, '来源状态', sourceStatusLabel(envelope.sourceStatus));
    createKvRow(body, '快照版本', snapshot ? (snapshot.version || '未提供') : '未提供', { code: true });

    if (snapshot) {
      const stats = body.createDiv({ cls: 'rla-wb-summary-grid rla-wb-retained-grid' });
      createStat(stats, '论文', snapshot.papers.length, '快照内唯一记录');
      createStat(stats, '分类', snapshot.categories ? snapshot.categories.length : '未知', '成员可重叠');
      const notes = summarizeNotes(snapshot.papers);
      const attachments = summarizeAttachments(snapshot.papers);
      createStat(stats, '可读手写笔记', notes.available, `缺失 ${notes.missing} · 不可用 ${notes.unavailable} · 未提供 ${notes.unprovided}`);
      createStat(stats, '可用附件', attachments.available, `缺失 ${attachments.missing} · 不可用 ${attachments.unavailable}`);

      const details = body.createEl('details', { cls: 'rla-wb-details' });
      const summary = details.createEl('summary');
      summary.setText(`查看保留的论文列表（${snapshot.papers.length}）`);
      if (snapshot.papers.length === 0) renderEmpty(details, '快照未包含论文。');
      else {
        const ul = details.createEl('ul', { cls: 'rla-wb-retained-list' });
        for (const paper of snapshot.papers) {
          const li = ul.createEl('li');
          li.setText(paper.title || paper.id);
        }
      }
    } else {
      renderEmpty(body, '上次成功响应未包含快照。');
    }

    const note = body.createDiv({ cls: 'rla-wb-note' });
    note.setText('重新连接后可查看完整详情。审批、执行、阅读确认和文件打开在断开状态下不可用。');
  }

  async handleConnect() {
    if (this.plugin.busy > 0) return;
    this.notice = null;
    try {
      await this.plugin.connect({ port: this.draftPort, token: this.draftToken });
      this.draftToken = '';
      if (this.plugin.session) this.draftPort = String(this.plugin.session.port);
      this.routes = [{ name: 'dashboard' }];
      this.notice = { kind: 'success', text: '已连接工作区。令牌仅保存在本次会话内存中。' };
    } catch (error) {
      this.notice = { kind: 'error', text: errorText(error) };
    }
    this.render();
  }

  handleDisconnect() {
    const port = this.plugin.session ? this.plugin.session.port : null;
    if (!this.plugin.disconnect()) {
      this.notice = { kind: 'warning', text: '请等待当前请求结束再断开。' };
      this.render();
      return;
    }
    if (port) this.draftPort = String(port);
    this.draftToken = '';
    this.routes = [{ name: 'dashboard' }];
    this.notice = {
      kind: 'info',
      text: '已断开连接，内存中的令牌已清除；上一次成功快照仍只读保留在内存中。',
    };
    this.render();
  }

  async runAction(fn) {
    this.notice = null;
    try {
      const message = await fn();
      if (typeof message === 'string' && message) {
        this.notice = { kind: 'success', text: message };
      }
    } catch (error) {
      this.notice = { kind: 'error', text: errorText(error) };
    }
    this.requestRender(false);
  }

  actionContext() {
    const envelope = this.plugin.data ? this.plugin.data.envelope : null;
    return {
      online: this.plugin.state === 'online',
      busy: this.plugin.busy > 0,
      screenFresh: !!(envelope && envelope.sourceStatus === 'fresh'),
      hasSnapshot: !!(envelope && envelope.snapshot),
      activeBatch: envelope ? envelope.activeBatch : null,
    };
  }

  findPaper(paperId) {
    const snapshot = this.plugin.data ? this.plugin.data.envelope.snapshot : null;
    if (!snapshot) return null;
    return snapshot.papers.find((paper) => paper.id === paperId) || null;
  }

  renderDashboard(parent) {
    const data = this.plugin.data;
    if (!data) {
      const section = createSection(parent, '文献总览');
      renderEmpty(section.body, '尚无快照数据。');
      return;
    }
    const envelope = data.envelope;
    const snapshot = envelope.snapshot;
    const papers = snapshot ? snapshot.papers : [];
    const tasks = data.tasks;

    const headingRow = parent.createDiv({ cls: 'rla-wb-page-heading' });
    const heading = headingRow.createEl('h2', { text: '文献总览' });
    const sub = headingRow.createDiv({ cls: 'rla-wb-muted' });
    sub.setText(
      `最后成功更新 ${this.plugin.lastSuccessAt ? formatTimestamp(this.plugin.lastSuccessAt) : '未提供'}`,
    );

    if (!snapshot) {
      const section = createSection(parent, '尚无成功快照');
      renderEmpty(section.body, '服务尚未返回快照；不会显示推测的计数或论文。');
      if (envelope.error) {
        const errorEl = section.body.createDiv({ cls: 'rla-wb-error-text' });
        errorEl.setText(envelope.error);
      }
      this.renderTasksOverview(parent, data);
      renderWarnings(parent, '刷新与任务提示', envelope.warnings.concat(data.taskWarnings));
      return;
    }

    const notes = summarizeNotes(papers);
    const attachments = summarizeAttachments(papers);
    const reading = summarizeReading(envelope.reading, papers);
    const partialCount = papers.filter((paper) => paper.partial).length;
    const taskCounts = countTasks(tasks);

    const stats = parent.createDiv({ cls: 'rla-wb-summary-grid' });
    createStat(
      stats,
      '唯一论文',
      papers.length,
      snapshot.counts.papers === null ? '服务未提供计数' : `服务计数 ${snapshot.counts.papers}`,
      'neutral',
    );
    createStat(
      stats,
      '分类',
      snapshot.categories ? snapshot.categories.length : '未知',
      snapshot.categories ? '成员可重叠' : '服务未提供分类',
      'neutral',
    );
    const noteHintParts = [];
    if (notes.missing) noteHintParts.push(`缺失 ${notes.missing}`);
    if (notes.unavailable) noteHintParts.push(`不可用 ${notes.unavailable}`);
    if (notes.unknown) noteHintParts.push(`未知 ${notes.unknown}`);
    if (notes.unprovided) noteHintParts.push(`未提供 ${notes.unprovided}`);
    createStat(
      stats,
      '可读手写笔记',
      notes.available,
      noteHintParts.length ? noteHintParts.join(' · ') : '快照内逐项统计',
      notes.missing ? 'error' : notes.unavailable || notes.unknown ? 'warning' : notes.available ? 'success' : 'neutral',
    );
    const attachmentHintParts = [];
    if (attachments.missing) attachmentHintParts.push(`缺失 ${attachments.missing}`);
    if (attachments.unavailable) attachmentHintParts.push(`不可用 ${attachments.unavailable}`);
    if (attachments.unknown) attachmentHintParts.push(`未知 ${attachments.unknown}`);
    if (attachments.not_expected) attachmentHintParts.push(`未预设 ${attachments.not_expected}`);
    if (attachments.unprovidedPapers) attachmentHintParts.push(`未提供 ${attachments.unprovidedPapers} 篇`);
    createStat(
      stats,
      '可用附件',
      attachments.available,
      attachmentHintParts.length
        ? attachmentHintParts.join(' · ')
        : `覆盖 ${attachments.papersWithAvailable} 篇论文`,
      attachments.missing
        ? 'error'
        : attachments.unavailable || attachments.unknown
          ? 'warning'
          : attachments.available
            ? 'success'
            : 'neutral',
    );
    createStat(
      stats,
      '已确认阅读',
      reading.confirmed,
      `已读 ${reading.read} · 精读 ${reading.deepRead} · 未确认 ${reading.unconfirmed}`,
      reading.confirmed ? 'success' : 'neutral',
    );
    createStat(
      stats,
      '部分结果',
      partialCount,
      partialCount ? '这些论文被服务标记为部分' : '无部分标记',
      partialCount ? 'warning' : 'neutral',
    );
    createStat(
      stats,
      '任务',
      taskCounts.total,
      `待批准 ${taskCounts.awaitingApproval} · 待核验 ${taskCounts.needsReview} · 失败 ${taskCounts.failed}`,
      taskCounts.failed ? 'error' : taskCounts.needsReview || taskCounts.awaitingApproval ? 'warning' : 'neutral',
    );

    renderWarnings(parent, '刷新与任务提示', envelope.warnings.concat(data.taskWarnings));

    this.renderCategories(parent, snapshot);
    this.renderPapersSection(parent, papers);
    this.renderTasksOverview(parent, data);
  }

  renderCategories(parent, snapshot) {
    const section = createSection(parent, '分类');
    const categories = snapshot.categories;
    if (categories === null) {
      renderEmpty(section.body, '服务未提供分类。');
      return;
    }
    if (categories.length === 0) {
      renderEmpty(section.body, '快照未包含分类。');
      return;
    }
    const note = section.body.createDiv({ cls: 'rla-wb-note' });
    note.setText('分类成员可重叠；打开分类只筛选该分类直接引用的论文。');
    const grid = section.body.createDiv({ cls: 'rla-wb-category-grid' });
    const knownIds = new Set(snapshot.papers.map((paper) => paper.id));
    categories.forEach((category, index) => {
      const card = grid.createDiv({ cls: 'rla-wb-category' });
      const button = card.createEl('button', { cls: 'rla-wb-category-button' });
      button.type = 'button';
      const nameEl = button.createEl('span', { cls: 'rla-wb-category-name' });
      nameEl.setText(category.name || '未命名分类');
      const uniqueIds = new Set(category.paperIds);
      const countEl = button.createEl('span', { cls: 'rla-wb-category-count' });
      countEl.setText(`${uniqueIds.size} 篇`);
      button.addEventListener('click', () => {
        this.routes.push({ name: 'category', index });
        this.notice = null;
        this.render();
      });
      let missing = 0;
      for (const paperId of uniqueIds) {
        if (!knownIds.has(paperId)) missing += 1;
      }
      if (missing > 0) {
        createBadge(card, `含 ${missing} 个未知引用`, 'warning');
      }
    });
  }

  renderPapersSection(parent, papers) {
    const section = createSection(parent, `文献（${papers.length}）`);
    if (papers.length === 0) {
      renderEmpty(section.body, '快照未包含论文。');
      return;
    }
    this.renderPapersTable(section.body, papers, {
      search: true,
      emptyText: '快照未包含论文。',
    });
  }

  renderPapersTable(container, papers, options = {}) {
    if (options.search) {
      const searchRow = container.createDiv({ cls: 'rla-wb-search' });
      const label = searchRow.createEl('label', { cls: 'rla-wb-field-label', text: '筛选' });
      const input = searchRow.createEl('input', { cls: 'rla-wb-input' });
      input.type = 'search';
      input.placeholder = '标题、作者、年份、DOI、标识或分类';
      input.value = this.search;
      input.spellcheck = false;
      input.setAttribute('aria-label', '筛选论文');
      label.setAttribute('for', 'rla-wb-search');
      input.id = 'rla-wb-search';
      input.addEventListener('input', () => {
        this.search = input.value;
        applyFilter();
      });
    }

    const { tbody } = createTable(container, [
      '论文',
      '年份',
      '分类',
      '阅读',
      '手写笔记',
      '附件',
      '部分',
      'Agent 任务',
    ]);

    const rows = [];
    for (const paper of papers) {
      const row = tbody.createEl('tr');
      const searchParts = [
        paper.title || '',
        paper.id,
        paper.authors || '',
        paper.year || '',
        paper.doi || '',
        paper.citationKey || '',
        ...(paper.categories || []),
      ];
      row.dataset.search = searchParts.join(' ').toLowerCase();

      const titleCell = row.createEl('td', { cls: 'rla-wb-title-cell' });
      const titleButton = titleCell.createEl('button', { cls: 'rla-wb-link' });
      titleButton.type = 'button';
      titleButton.setText(paper.title || '（未提供标题）');
      titleButton.addEventListener('click', () => {
        this.routes.push({ name: 'paper', paperId: paper.id });
        this.notice = null;
        this.render();
      });
      const sub = titleCell.createDiv({ cls: 'rla-wb-row-sub' });
      const idCode = sub.createEl('code', { cls: 'rla-wb-code' });
      idCode.setText(paper.id);
      if (paper.authors) {
        const authors = sub.createDiv({ cls: 'rla-wb-row-authors' });
        authors.setText(boundedText(paper.authors, 180));
      }
      if (paper.partial) createBadge(sub, '部分', 'warning', '服务将此论文标记为部分结果');

      const yearCell = row.createEl('td');
      yearCell.setText(paper.year || '未知');

      const categoriesCell = row.createEl('td', { cls: 'rla-wb-categories-cell' });
      if (paper.categories === null) {
        const muted = categoriesCell.createSpan({ cls: 'rla-wb-muted', text: '未提供' });
      } else if (paper.categories.length === 0) {
        categoriesCell.createSpan({ cls: 'rla-wb-muted', text: '无' });
      } else {
        for (const category of paper.categories.slice(0, 3)) {
          createBadge(categoriesCell, category, 'neutral');
        }
        if (paper.categories.length > 3) {
          categoriesCell.createSpan({ cls: 'rla-wb-muted', text: `+${paper.categories.length - 3}` });
        }
      }

      const readingCell = row.createEl('td');
      const readingStatus = this.plugin.data ? this.plugin.data.envelope.reading[paper.id] : null;
      createBadge(readingCell, readingLabel(readingStatus), readingTone(readingStatus));

      const noteCell = row.createEl('td');
      const noteSummary = noteStatusSummary(paper.note);
      createBadge(noteCell, noteSummary.text, noteSummary.tone);

      const attachmentCell = row.createEl('td');
      const attachmentSummary = attachmentStatusSummary(paper.attachments);
      createBadge(attachmentCell, attachmentSummary.text, attachmentSummary.tone);

      const partialCell = row.createEl('td');
      if (paper.partial) createBadge(partialCell, '是', 'warning');
      else partialCell.createSpan({ cls: 'rla-wb-muted', text: '—' });

      const taskCell = row.createEl('td');
      const paperTasks = this.plugin.tasksForPaper(paper.id);
      if (paperTasks.length === 0) {
        taskCell.createSpan({ cls: 'rla-wb-muted', text: '无' });
      } else {
        const latest = paperTasks[0];
        createButton(taskCell, `${paperTasks.length} 项 · ${taskStatusLabel(latest.status)}`, () => {
          this.routes.push({ name: 'paper', paperId: paper.id });
          this.notice = null;
          this.render();
        }, {
          cls: 'rla-wb-link',
          title: '查看该论文的任务状态',
        });
      }

      rows.push(row);
    }

    const noDataRow = tbody.createEl('tr');
    const noDataCell = noDataRow.createEl('td', { attr: { colspan: '8' } });
    renderEmpty(noDataCell, options.emptyText || '没有可显示的论文。');
    const noMatchRow = tbody.createEl('tr', { cls: 'is-hidden' });
    const noMatchCell = noMatchRow.createEl('td', { attr: { colspan: '8' } });
    renderEmpty(noMatchCell, '没有匹配当前筛选的论文。');

    const applyFilter = () => {
      const query = (this.search || '').trim().toLowerCase();
      let visible = 0;
      for (const row of rows) {
        const matches = !query || row.dataset.search.includes(query);
        row.classList.toggle('is-hidden', !matches);
        if (matches) visible += 1;
      }
      const hasRows = rows.length > 0;
      noDataRow.classList.toggle('is-hidden', hasRows);
      noMatchRow.classList.toggle('is-hidden', !(hasRows && visible === 0));
    };
    applyFilter();
  }

  renderTasksOverview(parent, data) {
    const section = createSection(parent, '任务概览', { action: true });
    const tasks = data.tasks;
    const counts = countTasks(tasks);
    const envelope = data.envelope;
    if (envelope.activeBatch) {
      const batch = section.body.createDiv({ cls: 'rla-wb-note' });
      batch.setText(`活动批次：${envelope.activeBatch}（可作为下一批发布任务的基线）`);
    }
    if (tasks.length === 0) {
      renderEmpty(section.body, '尚无任务。');
    } else {
      const chips = section.body.createDiv({ cls: 'rla-wb-chips' });
      const pairs = [
        ['待批准', counts.awaitingApproval, 'warning'],
        ['执行中', counts.running, 'info'],
        ['待核验', counts.needsReview, 'warning'],
        ['失败', counts.failed, 'error'],
        ['部分', counts.partial, 'warning'],
        ['成功', counts.succeeded, 'success'],
        ['已取消', counts.cancelled, 'neutral'],
        ['未知', counts.unknown, 'neutral'],
      ];
      for (const [label, count, tone] of pairs) {
        if (count > 0) createBadge(chips, `${label} ${count}`, tone);
      }
      const list = section.body.createDiv({ cls: 'rla-wb-task-list' });
      const paperTitles = new Map();
      if (envelope.snapshot) {
        for (const paper of envelope.snapshot.papers) paperTitles.set(paper.id, paper.title || paper.id);
      }
      for (const task of tasks.slice(0, 5)) {
        const row = list.createDiv({ cls: 'rla-wb-task-row' });
        const button = row.createEl('button', { cls: 'rla-wb-link' });
        button.type = 'button';
        const paperLabel = task.paperId ? (paperTitles.get(task.paperId) || shortId(task.paperId)) : '无特定论文';
        button.setText(`${kindLabel(task.kind)} · ${taskStatusLabel(task.status)} · ${paperLabel}`);
        button.addEventListener('click', () => {
          this.routes.push({ name: 'task', taskId: task.id });
          this.notice = null;
          this.render();
        });
      }
      if (tasks.length > 5) {
        const more = section.body.createDiv({ cls: 'rla-wb-muted' });
        more.setText(`其余 ${tasks.length - 5} 项请在任务中心查看。`);
      }
    }
    createButton(section.actionEl, '打开任务中心', () => {
      this.routes = [{ name: 'tasks' }];
      this.notice = null;
      this.render();
    }, {
      cls: 'rla-wb-secondary',
      title: '查看全部任务',
    });
    if (envelope.conflicts.length > 0) {
      this.renderConflicts(section.body, envelope.conflicts);
    }
  }

  renderConflicts(parent, conflicts) {
    if (!conflicts || conflicts.length === 0) return;
    const banner = parent.createDiv({ cls: 'rla-wb-banner is-warning' });
    const strong = banner.createEl('strong');
    strong.setText('服务报告冲突');
    const detail = banner.createDiv({ cls: 'rla-wb-banner-detail' });
    detail.setText(`${conflicts.length} 项只读对账冲突；差异摘录会保留首尾与首末变更行。`);
    const list = banner.createEl('ul', { cls: 'rla-wb-conflict-list' });
    for (const conflict of conflicts.slice(0, 50)) {
      const li = list.createEl('li');
      renderConflictRecord(li, conflict);
    }
  }

  renderCategory(parent, route) {
    const backRow = parent.createDiv({ cls: 'rla-wb-back-row' });
    createButton(backRow, '← 返回总览', () => this.backRoute(), { cls: 'rla-wb-secondary' });

    const snapshot = this.plugin.data ? this.plugin.data.envelope.snapshot : null;
    const categories = snapshot ? snapshot.categories : null;
    const index = route.index;
    if (!snapshot || !categories || !Number.isInteger(index) || index < 0 || index >= categories.length) {
      const section = createSection(parent, '分类不可用');
      renderEmpty(section.body, '当前快照中没有这个分类。');
      return;
    }

    const category = categories[index];
    const heading = parent.createEl('h2', { text: category.name || '未命名分类' });
    const meta = parent.createDiv({ cls: 'rla-wb-muted' });
    meta.setText(`${new Set(category.paperIds).size} 个唯一论文引用 · 分类成员可重叠`);
    if (!category.name) {
      const warning = parent.createDiv({ cls: 'rla-wb-banner is-warning' });
      warning.createDiv({ cls: 'rla-wb-banner-detail', text: '服务未提供分类名称。' });
    }

    const byId = new Map(snapshot.papers.map((paper) => [paper.id, paper]));
    const seen = new Set();
    const papers = [];
    let missing = 0;
    for (const paperId of category.paperIds) {
      if (seen.has(paperId)) continue;
      seen.add(paperId);
      const paper = byId.get(paperId);
      if (paper) papers.push(paper);
      else missing += 1;
    }
    if (missing > 0) {
      const warning = parent.createDiv({ cls: 'rla-wb-banner is-warning' });
      const detail = warning.createDiv({ cls: 'rla-wb-banner-detail' });
      detail.setText(`${missing} 个分类引用不在当前快照中；界面不会为这些引用生成论文。`);
    }
    if (papers.length === 0) {
      const section = createSection(parent, '分类文献');
      renderEmpty(section.body, '该分类没有可显示的论文。');
      return;
    }
    const section = createSection(parent, `分类文献（${papers.length}）`);
    this.renderPapersTable(section.body, papers, {
      search: false,
      emptyText: '该分类没有可显示的论文。',
    });
  }

  renderPaper(parent, route) {
    const backRow = parent.createDiv({ cls: 'rla-wb-back-row' });
    createButton(backRow, '← 返回', () => this.backRoute(), { cls: 'rla-wb-secondary' });

    const paper = this.findPaper(route.paperId);
    const snapshot = this.plugin.data ? this.plugin.data.envelope.snapshot : null;
    if (!paper || !snapshot) {
      const section = createSection(parent, '论文不可用');
      renderEmpty(section.body, '当前快照中没有这篇论文。');
      return;
    }

    const envelope = this.plugin.data.envelope;
    const headingRow = parent.createDiv({ cls: 'rla-wb-page-heading' });
    const heading = headingRow.createEl('h2', { text: paper.title || '（未提供标题）' });
    const chips = headingRow.createDiv({ cls: 'rla-wb-chips' });
    if (paper.year) createBadge(chips, paper.year, 'neutral');
    if (paper.type) createBadge(chips, paper.type, 'neutral');
    const currentReading = envelope.reading[paper.id] || null;
    createBadge(chips, readingLabel(currentReading), readingTone(currentReading));
    if (paper.partial) createBadge(chips, '部分结果', 'warning');

    if (paper.partial) {
      const banner = parent.createDiv({ cls: 'rla-wb-banner is-warning' });
      const detail = banner.createDiv({ cls: 'rla-wb-banner-detail' });
      detail.setText('服务将此论文标记为部分结果；缺失或未知项不会被补全，请逐项核对。');
    }

    const grid = parent.createDiv({ cls: 'rla-wb-paper-grid' });
    this.renderBibliography(grid, paper);
    this.renderPaperProvenance(grid, paper, snapshot);
    this.renderPaperReading(grid, paper, currentReading);
    this.renderPaperTasks(grid, paper);
    this.renderPaperNote(grid, paper);
    this.renderPaperAttachments(grid, paper);
  }

  renderBibliography(parent, paper) {
    const section = createSection(parent, '书目信息');
    const body = section.body;
    createKvRow(body, '标题', paper.title);
    createKvRow(body, '作者', paper.authors);
    createKvRow(body, '年份', paper.year);
    createKvRow(body, '类型', paper.type);
    createKvRow(body, 'DOI', paper.doi);
    createKvRow(body, 'Citation key', paper.citationKey);
    createKvRow(body, '论文标识', paper.id, { code: true });
    const categoryRow = body.createDiv({ cls: 'rla-wb-kv-row' });
    categoryRow.createDiv({ cls: 'rla-wb-kv-label', text: '分类' });
    const categoryValue = categoryRow.createDiv({ cls: 'rla-wb-kv-value' });
    if (paper.categories === null) categoryValue.setText('未提供');
    else if (paper.categories.length === 0) categoryValue.setText('无');
    else {
      for (const category of paper.categories) createBadge(categoryValue, category, 'neutral');
    }
  }

  renderPaperProvenance(parent, paper, snapshot) {
    const section = createSection(parent, '来源与出处');
    const body = section.body;
    createKvRow(body, '来源标签', snapshot.source.label);
    createKvRow(body, '导出 SHA-256', snapshot.source.sha256, { code: true });
    createKvRow(body, '清单 SHA-256', snapshot.source.manifestSha256, { code: true });
    createKvRow(body, '快照版本', snapshot.version, { code: true });

    const provenance = paper.provenance;
    if (provenance === null) {
      const empty = body.createDiv({ cls: 'rla-wb-muted' });
      empty.setText('服务未提供单篇出处。');
      return;
    }
    if (isPlainObject(provenance)) {
      const known = new Set();
      if (hasOwn(provenance, 'export_sha256')) {
        known.add('export_sha256');
        createKvRow(body, '记录导出 SHA-256', formatTextValue(provenance.export_sha256), { code: true });
      }
      if (hasOwn(provenance, 'index')) {
        known.add('index');
        createKvRow(body, '记录索引', formatTextValue(provenance.index));
      }
      const rest = Object.create(null);
      for (const key of Object.keys(provenance)) {
        if (!known.has(key)) rest[key] = provenance[key];
      }
      if (Object.keys(rest).length > 0) renderJsonDetails(body, '其他出处字段', rest);
    } else {
      createKvRow(body, '单篇出处', formatTextValue(provenance), { pre: true });
    }
  }

  renderPaperReading(parent, paper, currentReading) {
    const section = createSection(parent, '阅读确认');
    const body = section.body;
    const current = body.createDiv({ cls: 'rla-wb-inline' });
    current.createSpan({ cls: 'rla-wb-muted', text: '当前状态：' });
    createBadge(current, readingLabel(currentReading), readingTone(currentReading));
    const note = body.createDiv({ cls: 'rla-wb-note' });
    note.setText('阅读确认只记录你的状态，不会打开或修改任何文件。打开文件不会自动改变状态。');

    const controls = computeReadingControls(paper.id, currentReading, this.actionContext());
    const actions = body.createDiv({ cls: 'rla-wb-button-row' });
    createButton(actions, '标记已读', () => this.openReading(paper, 'read'), {
      disabled: !controls.read.enabled,
      title: controls.read.reason || '记录为已读。',
    });
    createButton(actions, '标记精读', () => this.openReading(paper, 'deep_read'), {
      disabled: !controls.deepRead.enabled,
      title: controls.deepRead.reason || '记录为精读。',
      cls: 'rla-wb-secondary',
    });
    renderControlReasons(body, controls, ['read', 'deepRead']);
  }

  renderPaperTasks(parent, paper) {
    const section = createSection(parent, 'Agent 任务', { action: true });
    const body = section.body;
    const createControls = computeCreateControls(this.actionContext(), paper.id);
    createButton(section.actionEl, '新建人工审计任务', () => this.openCreateTask('paper_audit', paper.id), {
      cls: 'rla-wb-secondary',
      disabled: !createControls.paperAudit.enabled,
      title: createControls.paperAudit.reason || '创建一个需要人工或 ACP 交接的论文审计任务。',
    });
    createButton(section.actionEl, '新建自动审计任务', () => this.openCreateTask('paper_audit', paper.id, 'synthetic-stdio-v1'), {
      disabled: !createControls.paperAudit.enabled,
      title: createControls.paperAudit.reason || '创建一个由固定 synthetic-stdio-v1 worker 执行的合成论文审计任务。',
    });
    const tasks = this.plugin.tasksForPaper(paper.id);
    if (tasks.length === 0) {
      renderEmpty(body, '该论文尚无任务。');
    } else {
      const list = body.createDiv({ cls: 'rla-wb-task-list' });
      for (const task of tasks) {
        const row = list.createDiv({ cls: 'rla-wb-task-row' });
        const button = row.createEl('button', { cls: 'rla-wb-link' });
        button.type = 'button';
        button.setText(`${kindLabel(task.kind)} · ${taskStatusLabel(task.status)}`);
        button.addEventListener('click', () => {
          this.routes.push({ name: 'task', taskId: task.id });
          this.notice = null;
          this.render();
        });
        const attempt = row.createEl('code', { cls: 'rla-wb-code' });
        attempt.setText(task.attemptId ? shortId(task.attemptId) : '未提供尝试');
      }
    }
    const note = body.createDiv({ cls: 'rla-wb-note' });
    note.setText('新建任务只排队并准备计划；批准与执行在任务详情中分开进行。');
  }

  renderPaperNote(parent, paper) {
    const section = createSection(parent, '手写笔记');
    const body = section.body;
    const note = paper.note;
    if (!note) {
      const empty = body.createDiv({ cls: 'rla-wb-note' });
      empty.setText('快照未提供这篇论文的手写笔记；这不表示文件缺失。');
      return;
    }
    const summary = noteStatusSummary(note);
    const inline = body.createDiv({ cls: 'rla-wb-inline' });
    inline.createSpan({ cls: 'rla-wb-muted', text: '状态：' });
    createBadge(inline, summary.text, summary.tone);
    createKvRow(body, '路径', note.path, { code: true });
    createKvRow(body, 'SHA-256', note.sha256, { code: true });

    if (note.status === 'available') {
      if (!note.path) {
        const warning = body.createDiv({ cls: 'rla-wb-warning-text' });
        warning.setText('服务标记为可用但未提供路径，无法打开。');
        return;
      }
      const located = this.plugin.locateVaultFile(note.path);
      if (located.ok) {
        const verified = body.createDiv({ cls: 'rla-wb-success-text' });
        verified.setText('已通过当前 Vault 索引定位。');
        const actions = body.createDiv({ cls: 'rla-wb-button-row' });
        createButton(actions, '在当前 Vault 打开', () => this.handleOpenFile(note.path), {
          disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
          title: this.plugin.busy > 0 ? '正在处理上一个请求。' : '只打开已索引的当前 Vault 文件。',
        });
      } else {
        const warning = body.createDiv({ cls: 'rla-wb-warning-text' });
        warning.setText(`无法打开：${located.reason}`);
      }
    } else {
      const noteEl = body.createDiv({ cls: 'rla-wb-note' });
      noteEl.setText('状态由服务提供；插件没有打开或修改此文件。');
    }
  }

  renderPaperAttachments(parent, paper) {
    const section = createSection(parent, '附件', { cls: 'rla-wb-span-2' });
    const body = section.body;
    const attachments = paper.attachments;
    if (attachments === null) {
      renderEmpty(body, '快照未提供附件清单。');
      return;
    }
    if (attachments.length === 0) {
      renderEmpty(body, '该论文没有附件记录。');
      return;
    }
    const note = body.createDiv({ cls: 'rla-wb-note' });
    note.setText('仅状态为“可用”且路径位于所有权限定目录的已索引文件提供打开按钮；其他状态不会被当作可用。');
    const { tbody } = createTable(body, ['角色', '状态', '路径', '大小', 'SHA-256', '操作']);
    for (const attachment of attachments) {
      const row = tbody.createEl('tr');
      const roleCell = row.createEl('td');
      roleCell.setText(roleLabel(attachment.role));
      const statusCell = row.createEl('td');
      createBadge(statusCell, attachmentStatusLabel(attachment.status), attachmentTone(attachment.status));
      const pathCell = row.createEl('td');
      const pathCode = pathCell.createEl('code', { cls: 'rla-wb-code' });
      pathCode.setText(attachment.path || '未提供');
      const sizeCell = row.createEl('td');
      sizeCell.setText(formatByteCount(attachment.bytes));
      const shaCell = row.createEl('td');
      const shaCode = shaCell.createEl('code', { cls: 'rla-wb-code' });
      shaCode.setText(attachment.sha256 || '未提供');
      const actionCell = row.createEl('td');
      if (attachment.status === 'available') {
        if (!attachment.path) {
          actionCell.createSpan({ cls: 'rla-wb-warning-text', text: '无路径' });
        } else {
          const located = this.plugin.locateVaultFile(attachment.path);
          if (located.ok) {
            createButton(actionCell, '打开', () => this.handleOpenFile(attachment.path), {
              disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
              title: this.plugin.busy > 0 ? '正在处理上一个请求。' : '只打开已索引的当前 Vault 文件。',
            });
          } else {
            actionCell.createSpan({ cls: 'rla-wb-warning-text', text: `不可打开：${boundedText(located.reason, 160)}` });
          }
        }
      } else {
        actionCell.createSpan({ cls: 'rla-wb-muted', text: '—' });
      }
    }
  }

  handleOpenFile(rawPath) {
    return this.runAction(async () => {
      const opened = await this.plugin.openVaultFile(rawPath);
      return `已在当前 Vault 打开 ${opened}。`;
    });
  }

  renderTasks(parent) {
    const data = this.plugin.data;
    if (!data) {
      const section = createSection(parent, '任务中心');
      renderEmpty(section.body, '尚无任务数据。');
      return;
    }
    const envelope = data.envelope;
    const tasks = data.tasks;
    const heading = parent.createEl('h2', { text: '任务中心' });
    const meta = parent.createDiv({ cls: 'rla-wb-muted' });
    meta.setText('用户批准与 Agent 执行分开记录；创建任务不会执行写入。');

    if (envelope.activeBatch) {
      const banner = parent.createDiv({ cls: 'rla-wb-banner is-info' });
      const detail = banner.createDiv({ cls: 'rla-wb-banner-detail' });
      detail.setText(
        `活动批次：${envelope.activeBatch}。新发布任务会以该批次为基线冻结计划，预览将列出逐文件变更、冲突与恢复位置。`,
      );
    }
    this.renderConflicts(parent, envelope.conflicts);
    renderWarnings(parent, '任务提示', data.taskWarnings);

    const counts = countTasks(tasks);
    const stats = parent.createDiv({ cls: 'rla-wb-summary-grid' });
    createStat(stats, '任务总数', counts.total, `待批准 ${counts.awaitingApproval}`);
    createStat(stats, '待核验', counts.needsReview, `执行中 ${counts.running}`, counts.needsReview ? 'warning' : 'neutral');
    createStat(stats, '失败', counts.failed, `部分 ${counts.partial}`, counts.failed ? 'error' : 'neutral');
    createStat(stats, '已成功', counts.succeeded, `已取消 ${counts.cancelled}`, counts.succeeded ? 'success' : 'neutral');

    const createSectionCard = createSection(parent, '新建任务', { action: true });
    const createControls = computeCreateControls(this.actionContext(), null);
    createButton(createSectionCard.actionEl, '新建生成发布任务', () => this.openCreateTask('publish', null), {
      disabled: !createControls.publish.enabled,
      title: createControls.publish.reason || '创建任务后先预览冻结计划，再分别批准和执行。',
    });
    const createNote = createSectionCard.body.createDiv({ cls: 'rla-wb-note' });
    createNote.setText('创建任务只排队并准备计划，不执行写入。论文审计任务请从论文页面创建。');

    const listCard = createSection(parent, `任务列表（${tasks.length}）`, { action: true });
    createButton(listCard.actionEl, '刷新任务', () => this.runAction(async () => {
      await this.plugin.refreshTasks();
      return '任务列表已刷新。';
    }), {
      cls: 'rla-wb-secondary',
      disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
      title: this.plugin.state !== 'online' ? '连接断开时不能刷新任务。' : '只重新读取任务列表。',
    });

    if (tasks.length === 0) {
      renderEmpty(listCard.body, '尚无任务。');
      return;
    }

    const paperTitles = new Map();
    if (envelope.snapshot) {
      for (const paper of envelope.snapshot.papers) paperTitles.set(paper.id, paper.title || paper.id);
    }
    const { tbody } = createTable(listCard.body, [
      '状态',
      '类型',
      '论文',
      '尝试',
      '计划摘要',
      '最近事件',
      '错误',
      '操作',
    ]);
    for (const task of tasks) {
      const row = tbody.createEl('tr');
      const statusCell = row.createEl('td');
      createBadge(statusCell, taskStatusLabel(task.status), taskStatusTone(task.status));
      const kindCell = row.createEl('td');
      kindCell.setText(kindLabel(task.kind));
      const paperCell = row.createEl('td');
      if (!task.paperId) paperCell.createSpan({ cls: 'rla-wb-muted', text: '—' });
      else paperCell.setText(paperTitles.get(task.paperId) || `快照外标识 ${shortId(task.paperId)}`);
      const attemptCell = row.createEl('td');
      const attemptCode = attemptCell.createEl('code', { cls: 'rla-wb-code' });
      attemptCode.setText(task.attemptId || '未提供');
      const planCell = row.createEl('td');
      const planCode = planCell.createEl('code', { cls: 'rla-wb-code' });
      planCode.setText(task.planSha256 || '未提供');
      const eventCell = row.createEl('td');
      eventCell.setText(taskLatestEventAt(task) ? formatTimestamp(taskLatestEventAt(task)) : '未提供');
      const errorCell = row.createEl('td', { cls: 'rla-wb-error-cell' });
      errorCell.setText(task.error ? boundedText(task.error, 240) : '—');
      const actionCell = row.createEl('td');
      createButton(actionCell, '查看', () => {
        this.routes.push({ name: 'task', taskId: task.id });
        this.notice = null;
        this.render();
      }, { cls: 'rla-wb-link' });
    }
  }

  renderTask(parent, route) {
    const backRow = parent.createDiv({ cls: 'rla-wb-back-row' });
    createButton(backRow, '← 返回任务中心', () => this.backRoute(), { cls: 'rla-wb-secondary' });

    const task = this.plugin.taskById(route.taskId);
    if (!task) {
      const section = createSection(parent, '任务不可用');
      renderEmpty(section.body, '当前任务列表中没有这个任务。');
      return;
    }
    const data = this.plugin.data;
    const envelope = data ? data.envelope : null;
    const snapshot = envelope ? envelope.snapshot : null;
    const paper = task.paperId && snapshot
      ? snapshot.papers.find((item) => item.id === task.paperId) || null
      : null;
    const preview = this.plugin.previews.get(task.id) || null;
    const context = { ...this.actionContext(), preview };
    const controls = computeTaskControls(task, context);

    const headingRow = parent.createDiv({ cls: 'rla-wb-page-heading' });
    const heading = headingRow.createEl('h2', { text: `${kindLabel(task.kind)} · ${paper ? (paper.title || paper.id) : '无特定论文'}` });
    const chips = headingRow.createDiv({ cls: 'rla-wb-chips' });
    createBadge(chips, taskStatusLabel(task.status), taskStatusTone(task.status));
    if (preview && task.planSha256 && shaEqual(preview.planSha, task.planSha256)) {
      createBadge(chips, '计划已预览', 'success');
    }
    if (task.approval) createBadge(chips, '有批准记录', 'info');
    if (task.handoff) createBadge(chips, '有交接载荷', 'warning');
    const taskConflicts = planConflicts(task.plan);
    if (taskConflicts.length > 0) createBadge(chips, `${taskConflicts.length} 项冲突`, 'error');

    const idMeta = parent.createDiv({ cls: 'rla-wb-meta' });
    idMeta.setText(`任务 ${task.id} · 尝试 ${task.attemptId || '未提供'}`);

    if (task.error) {
      const banner = parent.createDiv({ cls: 'rla-wb-banner is-error' });
      const detail = banner.createDiv({ cls: 'rla-wb-banner-detail rla-wb-error-text' });
      detail.setText(task.error);
    }

    const grid = parent.createDiv({ cls: 'rla-wb-task-grid' });
    this.renderApproval(grid, task);
    this.renderExecution(grid, task);
    this.renderPlanCard(parent, task, preview);
    this.renderTaskActions(parent, task, controls);
    this.renderHandoffCard(parent, task, controls);
    this.renderEvents(parent, task);
    this.renderEffects(parent, task);
  }

  renderApproval(parent, task) {
    const section = createSection(parent, '用户批准（与执行分离）');
    const body = section.body;
    if (!task.approval) {
      const empty = body.createDiv({ cls: 'rla-wb-note' });
      empty.setText('服务记录为 null：尚未记录用户批准。');
    } else {
      const approvalHash = approvalPlanHash(task.approval);
      if (approvalHash && task.planSha256 && !shaEqual(approvalHash, task.planSha256)) {
        const warning = body.createDiv({ cls: 'rla-wb-warning-text' });
        warning.setText('批准记录的计划摘要与当前任务计划摘要不一致。');
      }
      const pre = body.createEl('pre', { cls: 'rla-wb-pre' });
      pre.setText(formatJson(task.approval));
    }
    const note = body.createDiv({ cls: 'rla-wb-note' });
    note.setText('批准只表示你确认了冻结计划；执行是另一个动作，成功或失败以 Agent 执行记录为准。');
  }

  renderExecution(parent, task) {
    const section = createSection(parent, 'Agent 执行状态');
    const body = section.body;
    createKvRow(body, '状态', taskStatusLabel(task.status));
    createKvRow(body, '尝试', task.attemptId, { code: true });
    createKvRow(body, '输入 SHA-256', task.inputSha256, { code: true });
    createKvRow(body, '计划 SHA-256', task.planSha256, { code: true });
    createKvRow(
      body,
      '最近事件',
      taskLatestEventAt(task) ? formatTimestamp(taskLatestEventAt(task)) : null,
    );
    createKvRow(body, '事件数', task.events === null ? '未提供' : String(task.events.length));
    createKvRow(body, '效果数', task.effects === null ? '未提供' : String(task.effects.length));
    const note = body.createDiv({ cls: 'rla-wb-note' });
    note.setText('执行状态和效果由服务记录；界面不会把批准当成执行成功。');
  }

  renderPlanCard(parent, task, preview) {
    const section = createSection(parent, '冻结计划与预览');
    const body = section.body;
    const currentVersion = this.plugin.data && this.plugin.data.envelope.snapshot
      ? this.plugin.data.envelope.snapshot.version
      : null;
    createKvRow(body, '计划来源版本', planSourceVersion(task.plan, this.plugin.data ? this.plugin.data.envelope : null));
    createKvRow(body, '计划 SHA-256', task.planSha256, { code: true });

    if (preview) {
      const matches = task.planSha256 && shaEqual(preview.planSha, task.planSha256);
      const versionMatches = preview.sourceVersion === currentVersion;
      const inline = body.createDiv({ cls: 'rla-wb-inline' });
      inline.createSpan({ cls: 'rla-wb-muted', text: '预览状态：' });
      createBadge(
        inline,
        matches && versionMatches ? '与当前计划匹配' : '已失效，请重新预览',
        matches && versionMatches ? 'success' : 'warning',
      );
      createKvRow(body, '预览计划摘要', preview.planSha, { code: true });
      createKvRow(body, '预览来源版本', preview.sourceVersion || '未提供');
    } else {
      const note = body.createDiv({ cls: 'rla-wb-note' });
      note.setText('尚未在当前连接中预览。批准和执行要求先获取并核对计划预览。');
    }

    if (task.plan === null || task.plan === undefined) {
      const empty = body.createDiv({ cls: 'rla-wb-note' });
      empty.setText('服务未提供冻结计划内容。');
      return;
    }

    const conflicts = planConflicts(task.plan);
    if (conflicts.length > 0) {
      const banner = body.createDiv({ cls: 'rla-wb-banner is-error' });
      const detail = banner.createDiv({ cls: 'rla-wb-banner-detail rla-wb-error-text' });
      detail.setText(
        `冻结计划记录了 ${conflicts.length} 项冲突；服务不会执行该计划。请先处理冲突，再重新预览。`,
      );
      const { tbody } = createTable(body, [
        '区域',
        '路径',
        '类型',
        '期望 SHA-256',
        '实际 SHA-256',
        '差异',
      ]);
      for (const conflict of conflicts) {
        const row = tbody.createEl('tr');
        row.createEl('td', { text: conflict.area });
        row.createEl('td').createEl('code', { cls: 'rla-wb-code' }).setText(conflict.path || '未提供');
        row.createEl('td', { text: conflict.kind });
        row.createEl('td').createEl('code', { cls: 'rla-wb-code' }).setText(conflict.expected || '未提供');
        row.createEl('td').createEl('code', { cls: 'rla-wb-code' }).setText(conflict.observed || '未提供');
        const diffCell = row.createEl('td');
        if (conflict.diff) renderConflictDiff(diffCell, conflict.diff);
        else diffCell.setText('未提供');
      }
    }

    const sections = planSections(task.plan);
    for (const planSection of sections) {
      const block = body.createDiv({ cls: 'rla-wb-plan-section' });
      const heading = block.createEl('h4');
      heading.setText(planSection.label);
      const pre = block.createEl('pre', { cls: 'rla-wb-pre' });
      pre.setText(planSection.value);
    }

    const files = extractPlanFiles(task.plan);
    if (files.length > 0) {
      const filesHeading = body.createEl('h4');
      filesHeading.setText('逐文件摘要');
      const { tbody } = createTable(body, ['路径', '动作', '变更前 SHA-256', '变更后 SHA-256']);
      for (const file of files) {
        const row = tbody.createEl('tr');
        const pathCell = row.createEl('td');
        pathCell.createEl('code', { cls: 'rla-wb-code' }).setText(file.path);
        const actionCell = row.createEl('td');
        actionCell.setText(file.action || '未提供');
        const beforeCell = row.createEl('td');
        beforeCell.createEl('code', { cls: 'rla-wb-code' }).setText(file.before || '未提供');
        const afterCell = row.createEl('td');
        afterCell.createEl('code', { cls: 'rla-wb-code' }).setText(file.after || '未提供');
      }
    }

    renderJsonDetails(body, '原始计划 JSON', task.plan);
  }

  renderTaskActions(parent, task, controls) {
    const section = createSection(parent, '任务操作');
    const body = section.body;
    const row = body.createDiv({ cls: 'rla-wb-button-row' });
    createButton(row, '获取/刷新预览', () => this.runAction(async () => {
      await this.plugin.previewTask(task.id);
      return '已获取计划预览，请核对计划摘要后再批准。';
    }), {
      disabled: !controls.preview.enabled,
      title: controls.preview.reason || '读取当前冻结计划并记录预览摘要。',
    });
    createButton(row, '批准计划', () => this.openApprove(task), {
      cls: 'rla-wb-primary',
      disabled: !controls.approve.enabled,
      title: controls.approve.reason || '只记录用户批准，不执行任务。',
    });
    createButton(row, '执行已批准计划', () => this.openRun(task), {
      disabled: !controls.run.enabled,
      title: controls.run.reason || '按当前冻结计划执行；执行状态以服务返回为准。',
    });
    createButton(row, '重试', () => this.openRetry(task), {
      cls: 'rla-wb-secondary',
      disabled: !controls.retry.enabled,
      title: controls.retry.reason || '为失败、部分完成、待人工核验、已取消或等待人工的任务请求新的尝试。',
    });
    createButton(row, '取消任务', () => this.openCancel(task), {
      cls: 'rla-wb-danger',
      disabled: !controls.cancel.enabled,
      title: controls.cancel.reason || '请求取消并查看服务回执效果；不会删除或回滚文件。',
    });
    renderControlReasons(body, controls, ['preview', 'approve', 'run', 'retry', 'cancel']);
    const note = body.createDiv({ cls: 'rla-wb-note' });
    note.setText('批准绑定当前预览计划摘要；来源不是最新状态时，批准和执行会被阻止。');
  }

  renderHandoffCard(parent, task, controls) {
    const section = createSection(parent, '人工交接与结果回传');
    const body = section.body;
    const handoff = task.handoff;
    const automatic = task.plan && task.plan.executor === 'synthetic-stdio-v1';

    if (!handoff) {
      const note = body.createDiv({ cls: 'rla-wb-note' });
      note.setText('尚未获取交接信息。服务准备好预留产物位置后，可获取交接载荷并人工处理。');
      const actions = body.createDiv({ cls: 'rla-wb-button-row' });
      createButton(actions, '获取交接信息', () => this.runAction(async () => {
        const received = await this.plugin.handoffTask(task.id);
        return received ? '已获取交接信息。' : '服务未返回交接信息。';
      }), {
        disabled: !controls.handoff.enabled,
        title: controls.handoff.reason || '获取预留产物位置和人工处理说明。',
      });
      renderControlReasons(body, controls, ['handoff']);
      return;
    }

    const binding = handoffBinding(task);
    if (!binding.ok) {
      const warning = body.createDiv({ cls: 'rla-wb-warning-text' });
      warning.setText(binding.reason);
    }
    createKvRow(body, '交接任务', handoff.taskId, { code: true });
    createKvRow(body, '交接尝试', handoff.attemptId, { code: true });
    createKvRow(body, '交接输入 SHA-256', handoff.inputSha256, { code: true });
    createKvRow(body, '预留产物位置', handoff.artifactPath, { code: true });
    if (automatic && handoff.leaseExpiresAt) {
      createKvRow(body, '执行租约截止', handoff.leaseExpiresAt, { code: true });
    }
    if (automatic) {
      const session = this.plugin.session;
      const command = session
        ? `python -m rla workbench drive-once --port ${session.port} --workspace-id ${session.workspaceId} --task-id ${task.id} --attempt-id ${task.attemptId} --input-sha256 ${task.inputSha256} --plan-sha256 ${task.planSha256} --executor synthetic-stdio-v1`
        : '';
      const instructions = body.createDiv({ cls: 'rla-wb-plan-section' });
      instructions.createEl('h4').setText('受限本机 worker 命令');
      const pre = instructions.createEl('pre', { cls: 'rla-wb-pre' });
      pre.setText(command || '请连接同一工作区后重新读取任务。');
      if (command) {
        const actions = body.createDiv({ cls: 'rla-wb-button-row' });
        createButton(actions, '复制命令', () => this.runAction(async () => {
          await this.copyText(command);
          return 'drive-once 命令已复制。';
        }), {
          cls: 'rla-wb-secondary',
          title: '复制只引用当前批准任务绑定的本机命令；令牌仍从服务环境读取。',
        });
      }
    } else if (handoff.instructions) {
      const instructions = body.createDiv({ cls: 'rla-wb-plan-section' });
      instructions.createEl('h4').setText('人工处理说明');
      const pre = instructions.createEl('pre', { cls: 'rla-wb-pre' });
      pre.setText(handoff.instructions);
      const actions = body.createDiv({ cls: 'rla-wb-button-row' });
      createButton(actions, '复制说明', () => this.runAction(async () => {
        await this.copyText(handoff.instructions);
        return '交接说明已复制到剪贴板。';
      }), {
        cls: 'rla-wb-secondary',
        title: '复制服务提供的交接说明。',
      });
    }
    if (handoff.input !== null && handoff.input !== undefined) {
      renderJsonDetails(body, '交接输入', handoff.input);
    }

    const refreshRow = body.createDiv({ cls: 'rla-wb-button-row' });
    createButton(refreshRow, '刷新交接信息', () => this.runAction(async () => {
      const received = await this.plugin.handoffTask(task.id);
      return received ? '已刷新交接信息。' : '服务未返回交接信息。';
    }), {
      cls: 'rla-wb-secondary',
      disabled: !controls.handoff.enabled,
      title: controls.handoff.reason || '重新读取当前尝试的交接载荷。',
    });
    renderControlReasons(body, controls, ['handoff']);

    if (!automatic) this.renderResultForm(body, task, controls, binding);
  }

  renderResultForm(parent, task, controls, binding) {
    const block = parent.createDiv({ cls: 'rla-wb-result-form' });
    const heading = block.createEl('h4');
    heading.setText('提交产物摘要');
    const note = block.createDiv({ cls: 'rla-wb-note' });
    note.setText('产物必须位于上述预留位置。服务会独立核验产物，插件不会写入该路径。');

    if (!binding.ok) {
      const warning = block.createDiv({ cls: 'rla-wb-warning-text' });
      warning.setText('交接载荷未通过任务/尝试/输入绑定，不能提交结果。');
      return;
    }

    const label = block.createEl('label', { cls: 'rla-wb-field-label', text: '实际产物 SHA-256' });
    const input = block.createEl('input', { cls: 'rla-wb-input rla-wb-code' });
    input.type = 'text';
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.placeholder = '64 位十六进制 SHA-256';
    input.value = this.resultDrafts.get(task.id) || '';
    input.setAttribute('aria-label', '实际产物 SHA-256');
    label.setAttribute('for', 'rla-wb-artifact-sha');
    input.id = 'rla-wb-artifact-sha';

    const feedback = block.createDiv({ cls: 'rla-wb-feedback is-neutral' });
    const actions = block.createDiv({ cls: 'rla-wb-button-row' });
    let submitButton = null;

    const update = () => {
      const raw = input.value;
      let normalized = normalizeShaInput(raw);
      if (raw.trim() === '') {
        feedback.setText('请输入服务核验后的 64 位 SHA-256。');
        feedback.className = 'rla-wb-feedback is-neutral';
      } else if (normalized) {
        feedback.setText('格式有效；提交前请核对任务、尝试、输入摘要和预留位置。');
        feedback.className = 'rla-wb-feedback is-success';
      } else {
        feedback.setText('摘要必须是 64 位十六进制字符。');
        feedback.className = 'rla-wb-feedback is-error';
      }
      if (submitButton) submitButton.disabled = !normalized || !controls.result.enabled;
    };

    input.addEventListener('input', () => {
      this.resultDrafts.set(task.id, input.value);
      update();
    });

    submitButton = createButton(actions, '提交产物摘要', () => {
      const normalized = normalizeShaInput(input.value);
      if (!normalized) {
        update();
        return;
      }
      this.resultDrafts.set(task.id, input.value);
      this.openResult(task, normalized);
    }, {
      cls: 'rla-wb-primary',
      disabled: !normalizeShaInput(input.value) || !controls.result.enabled,
      title: controls.result.reason || '提交实际产物摘要供服务独立核验。',
    });
    update();
    renderControlReasons(block, controls, ['result']);
  }

  renderEvents(parent, task) {
    const section = createSection(parent, '事件');
    const body = section.body;
    if (task.events === null) {
      renderEmpty(body, '服务未提供事件记录。');
      return;
    }
    if (task.events.length === 0) {
      renderEmpty(body, '尚无事件。');
      return;
    }
    const list = body.createDiv({ cls: 'rla-wb-event-list' });
    for (const event of task.events.slice(0, 200)) {
      const item = list.createDiv({ cls: 'rla-wb-event' });
      const head = item.createDiv({ cls: 'rla-wb-event-head' });
      const time = head.createEl('span', { cls: 'rla-wb-event-time' });
      time.setText(event.at ? formatTimestamp(event.at) : '时间未提供');
      const type = head.createEl('span', { cls: 'rla-wb-event-type' });
      type.setText(event.type || '未知事件');
      if (event.details !== null && event.details !== undefined) {
        const details = Object.assign({}, event.details);
        delete details.type;
        delete details.at;
        if (Object.keys(details).length > 0) renderJsonDetails(item, '查看事件字段', details);
      }
    }
    if (task.events.length > 200) {
      const more = body.createDiv({ cls: 'rla-wb-muted' });
      more.setText(`仅显示前 200 条事件，共 ${task.events.length} 条。`);
    }
  }

  renderEffects(parent, task) {
    const section = createSection(parent, '已记录效果');
    const body = section.body;
    if (task.effects === null) {
      renderEmpty(body, '服务未提供效果记录。');
      return;
    }
    if (task.effects.length === 0) {
      renderEmpty(body, '无已记录效果。');
      return;
    }
    const ul = body.createEl('ul', { cls: 'rla-wb-effect-list' });
    for (const effect of task.effects) {
      const li = ul.createEl('li');
      li.setText(boundedText(effect, 2000));
    }
  }

  backRoute() {
    if (this.routes.length > 1) this.routes.pop();
    else this.routes = [{ name: 'dashboard' }];
    this.notice = null;
    this.render();
  }

  openConfirm(options) {
    const modalOptions = Object.assign({}, options, {
      onClosed: () => this.restoreInteractionFocus(),
    });
    new RlaConfirmModal(this.app, modalOptions).open();
  }

  restoreInteractionFocus() {
    if (this.closed) return;
    const workspace = (this.app && this.app.workspace)
      || (this.plugin && this.plugin.app && this.plugin.app.workspace);
    const leaf = this.leaf;
    if (!workspace || !leaf || typeof workspace.getLeavesOfType !== 'function') return;
    const leaves = workspace.getLeavesOfType(VIEW_TYPE);
    // Respect a workbench closed or detached while the modal was open.
    if (!Array.isArray(leaves) || !leaves.includes(leaf)) return;
    if (typeof document !== 'undefined' && this.contentEl && document.activeElement
        && this.contentEl.contains(document.activeElement)) {
      return;
    }
    void revealAndFocusLeaf(workspace, leaf);
  }

  openApprove(task) {
    const preview = this.plugin.previews.get(task.id);
    if (!preview) {
      this.notice = { kind: 'error', text: '请先获取并核对计划预览。' };
      this.render();
      return;
    }
    this.openConfirm({
      title: '批准冻结计划',
      message: '批准只记录你对以下冻结计划的确认，不会立即执行。执行需要另一个明确动作。',
      confirmText: '批准此计划',
      details: `任务：${task.id}\n计划 SHA-256：${task.planSha256 || '未提供'}\n\n${planSummaryText(task.plan)}`,
      onConfirm: async () => {
        await this.plugin.approveTask(task.id, preview.planSha);
        this.notice = { kind: 'success', text: '已提交批准；执行状态以服务记录为准，任务尚未自动执行。' };
        this.render();
      },
    });
  }

  openRun(task) {
    const preview = this.plugin.previews.get(task.id);
    if (!preview) {
      this.notice = { kind: 'error', text: '请先获取并核对计划预览。' };
      this.render();
      return;
    }
    this.openConfirm({
      title: '执行已批准计划',
      message: '将按当前冻结计划请求执行。执行结果与效果由服务记录；请确认来源仍是最新状态。',
      confirmText: '执行此计划',
      details: `任务：${task.id}\n尝试：${task.attemptId || '未提供'}\n计划 SHA-256：${task.planSha256 || '未提供'}\n\n${planSummaryText(task.plan)}`,
      onConfirm: async () => {
        await this.plugin.runTask(task.id, preview.planSha);
        this.notice = { kind: 'success', text: '已提交执行请求；请以 Agent 执行状态和事件为准。' };
        this.render();
      },
    });
  }

  openRetry(task) {
    this.openConfirm({
      title: '重试任务',
      message: '重试会由服务创建新的尝试。之前的批准不会被当作新尝试的批准；请重新核对预览和计划摘要。',
      confirmText: '请求重试',
      details: `任务：${task.id}\n当前尝试：${task.attemptId || '未提供'}\n当前状态：${taskStatusLabel(task.status)}\n错误：${task.error || '未提供'}`,
      onConfirm: async () => {
        await this.plugin.retryTask(task.id);
        this.notice = { kind: 'success', text: '已请求重试；请重新预览新尝试的计划。' };
        this.render();
      },
    });
  }

  openCancel(task) {
    let effectText = '服务未提供效果记录。';
    if (task.effects !== null) {
      effectText = task.effects.length === 0
        ? '无已记录效果。'
        : task.effects.map((effect) => `• ${boundedText(effect, 400)}`).join('\n');
    }
    this.openConfirm({
      title: '取消任务',
      message: '取消请求由服务处理，取消回执会记录已观测的文件和状态。界面不会删除、覆盖或回滚任何文件。',
      confirmText: '请求取消',
      confirmTone: 'danger',
      details: `任务：${task.id}\n尝试：${task.attemptId || '未提供'}\n当前状态：${taskStatusLabel(task.status)}\n\n已记录效果：\n${effectText}`,
      onConfirm: async () => {
        await this.plugin.cancelTask(task.id);
        this.notice = { kind: 'success', text: '已提交取消请求；请查看任务回执和已记录效果。' };
        this.render();
      },
    });
  }

  openPendingReplay(record) {
    const workspaceMatches = !!(this.plugin.session
      && this.plugin.session.workspaceId === record.workspaceId);
    if (!workspaceMatches || this.plugin.state !== 'online') {
      this.notice = { kind: 'warning', text: '只能在原工作区的在线连接中重放该操作。' };
      this.render();
      return;
    }
    this.openConfirm({
      title: '使用原键重放待核对操作',
      message: '重放会以完全相同的方法、路径、请求体和本次会话内存中的原幂等键再次发送。'
        + '如果服务已经处理过，只会返回当时记录的回执，不会重复执行；原键已丢失时会拒绝重放。',
      confirmText: '重放原请求',
      confirmTone: 'danger',
      details: `操作：${record.label}\n原请求：POST ${record.path}\n`
        + `幂等键：${shortId(record.key)}\n请求体：${formatJson(record.body)}`
        + (Array.isArray(record.candidates) && record.candidates.length > 0
          ? `\n候选线索：${record.candidates.join('、')}（不视为本次请求的回执）`
          : '')
        + (Array.isArray(record.clues) && record.clues.length > 0
          ? `\n候选线索：${record.clues.join('、')}（历史事件，不证明本次产物）`
          : ''),
      onConfirm: async () => {
        await this.plugin.replayPendingReceipt(record.signature);
        this.notice = { kind: 'success', text: '重放已完成；服务返回的记录已合并，请刷新数据核对。' };
        this.render();
      },
    });
  }

  openCreateTask(kind, paperId, executor = null) {
    const controls = computeCreateControls(this.actionContext(), paperId);
    const control = kind === 'publish' ? controls.publish : controls.paperAudit;
    if (!control.enabled) {
      this.notice = { kind: 'warning', text: control.reason };
      this.render();
      return;
    }
    const paper = paperId ? this.findPaper(paperId) : null;
    const subject = kind === 'publish'
      ? '生成发布'
      : `论文审计：${paper ? (paper.title || paper.id) : paperId}`;
    const context = this.actionContext();
    const details = [`类型：${kindLabel(kind)}`, `对象：${subject}`];
    if (executor) details.push(`执行器：${executor}`);
    if (kind === 'publish') {
      details.push(
        context.activeBatch
          ? `基线：活动批次 ${context.activeBatch}（预览会展示逐文件变更与恢复位置）`
          : '基线：尚无活动批次（首批发布）',
      );
    }
    details.push('创建后仍需预览、批准，再单独执行。');
    this.openConfirm({
      title: '新建任务',
      message: '服务将创建任务并准备冻结计划；创建不会执行任何写入。之后需要预览、批准和执行。',
      confirmText: '创建任务',
      details: details.join('\n'),
      onConfirm: async () => {
        const created = await this.plugin.createTask(kind, paperId, executor);
        this.routes.push({ name: 'task', taskId: created.id });
        this.notice = { kind: 'success', text: '任务已创建；请先预览冻结计划。' };
        this.render();
      },
    });
  }

  openReading(paper, status) {
    const current = this.plugin.data ? this.plugin.data.envelope.reading[paper.id] || null : null;
    const controls = computeReadingControls(paper.id, current, this.actionContext());
    const control = status === 'read' ? controls.read : controls.deepRead;
    if (!control.enabled) {
      this.notice = { kind: 'warning', text: control.reason };
      this.render();
      return;
    }
    const label = readingLabel(status);
    this.openConfirm({
      title: `确认${label}`,
      message: '这是你的阅读确认，由 RLA 记录。它不会打开或修改文件，也不代表 Agent 任务状态。',
      confirmText: `记录为${label}`,
      details: `论文：${paper.title || paper.id}\n标识：${paper.id}\n状态：${label}`,
      onConfirm: async () => {
        await this.plugin.markReading(paper.id, status);
        this.notice = { kind: 'success', text: `已将阅读状态记录为${label}。` };
        this.render();
      },
    });
  }

  openResult(task, artifactSha) {
    const binding = handoffBinding(task);
    if (!binding.ok) {
      this.notice = { kind: 'error', text: binding.reason };
      this.render();
      return;
    }
    this.openConfirm({
      title: '提交产物摘要',
      message: '服务会读取预留位置并独立核验产物。请确认任务、尝试、输入摘要和实际产物摘要一致。',
      confirmText: '提交摘要',
      details: `任务：${task.id}\n尝试：${task.attemptId}\n输入 SHA-256：${task.handoff.inputSha256}\n产物位置：${task.handoff.artifactPath}\n产物 SHA-256：${artifactSha}`,
      onConfirm: async () => {
        await this.plugin.submitResult(task.id, artifactSha);
        this.resultDrafts.delete(task.id);
        this.notice = { kind: 'success', text: '已提交产物摘要；服务核验结果以任务记录为准。' };
        this.render();
      },
    });
  }

  async copyText(text) {
    if (!text) fail('nothing_to_copy', '没有可复制的文本。');
    if (typeof navigator === 'undefined' || !navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
      fail('clipboard_unavailable', '当前环境不支持剪贴板。');
    }
    try {
      await navigator.clipboard.writeText(text);
    } catch (error) {
      fail('clipboard_unavailable', '无法写入剪贴板。');
    }
  }
}

/* ------------------------------------------------------------------ */
/* Plugin                                                              */
/* ------------------------------------------------------------------ */

class RlaWorkbenchPlugin extends Plugin {
  constructor(app, manifest) {
    super(app, manifest);
    this.session = null;
    this.data = null;
    this.state = 'offline';
    this.busy = 0;
    this.lastError = null;
    this.lastErrorCode = null;
    this.lastSuccessAt = null;
    this.markerOk = false;
    this.markerPath = null;
    this.contentPrefix = '';
    this.contentLayoutAvailable = null;
    this.previews = new Map();
    this.keys = new KeyRing();
    // POSTs whose response was lost. The record holds the original key, path,
    // and request body in memory only, so a reconnect to the same workspace
    // can reconcile without guessing and without resending automatically.
    this.pending = new Map();
    this.pendingWorkspaceId = null;
  }

  async onload() {
    this.registerView(VIEW_TYPE, (leaf) => new RlaWorkbenchView(leaf, this));

    const ribbon = this.addRibbonIcon('book-open', '打开 RLA 工作台', () => {
      void this.activateView();
    });
    ribbon.classList.add('rla-wb-ribbon');

    this.addCommand({
      id: 'open-workbench',
      name: '打开 RLA 工作台',
      callback: () => {
        void this.activateView();
      },
    });

    if (typeof window !== 'undefined' && typeof window.setInterval === 'function') {
      const timer = window.setInterval(() => {
        void this.poll();
      }, POLL_INTERVAL_MS);
      this.registerInterval(timer);
    }
  }

  onunload() {
    this.disconnect();
  }

  async activateView() {
    try {
      const workspace = this.app.workspace;
      const leaves = workspace.getLeavesOfType(VIEW_TYPE);
      let leaf;
      if (leaves.length > 0) {
        // Reuse the existing tab, but bring it forward and focus it. A
        // background leaf renders without client rects and cannot be used.
        leaf = leaves[0];
      } else {
        leaf = workspace.getLeaf(true);
        if (!leaf) throw new WorkbenchError('vault_unavailable', '无法创建 Obsidian 视图。');
        await leaf.setViewState({ type: VIEW_TYPE, active: true });
      }
      await revealAndFocusLeaf(workspace, leaf);
    } catch (error) {
      new Notice(`无法打开 RLA 工作台：${errorText(error)}`);
    }
  }

  requireSession() {
    if (!this.session) fail('not_connected', '尚未连接工作区。');
    if (this.session.authFailed) fail('unauthorized', '服务拒绝了本次令牌，请断开后重新输入。');
    return this.session;
  }

  requireOnlineSession() {
    const session = this.requireSession();
    if (this.state !== 'online') {
      fail('disconnected', '连接未处于可用状态，请先重试连接。');
    }
    return session;
  }

  noteRequestError(error) {
    if (!(error instanceof WorkbenchError)) return;
    this.lastErrorCode = error.code;
    this.lastError = error.message;
    const offline = error.code === 'network'
      || error.code === 'timeout'
      || error.code === 'redirect'
      || error.code === 'unauthorized'
      || error.code === 'forbidden'
      || (error.code === 'http_error' && typeof error.status === 'number' && error.status >= 500);
    if (offline) {
      this.state = 'offline';
      if ((error.code === 'unauthorized' || error.code === 'forbidden') && this.session) {
        this.session.authFailed = true;
      }
    }
  }

  async getJson(path) {
    const session = this.requireSession();
    try {
      const response = await httpRequest({
        port: session.port,
        token: session.token,
        method: 'GET',
        path,
      });
      return response.body;
    } catch (error) {
      this.noteRequestError(error);
      throw error;
    }
  }

  rememberPendingOperation(signature, path, body, session, options) {
    const existing = this.pending.get(signature);
    if (existing) return existing;
    const operation = pendingOperationFor(path, body);
    if (!operation) return null;
    const meta = options && isPlainObject(options.pending) ? options.pending : {};
    let storedBody;
    try {
      storedBody = JSON.parse(JSON.stringify(body));
    } catch (error) {
      storedBody = { unavailable: true };
    }
    const record = {
      signature,
      key: this.keys.keyFor(signature),
      path,
      body: storedBody,
      action: operation.action,
      label: operation.label,
      taskId: operation.taskId,
      workspaceId: session.workspaceId,
      createdAt: nowIso(),
      lastError: null,
      attemptId: typeof meta.attemptId === 'string' ? meta.attemptId : null,
      previousAttemptId: typeof meta.previousAttemptId === 'string' ? meta.previousAttemptId : null,
      // Without a pre-request baseline a read-only task-list comparison could
      // mistake an older task for the one this request created.
      baselineTaskIds: operation.action === 'create'
        ? (this.data && Array.isArray(this.data.tasks)
          ? this.data.tasks.map((task) => task.id).filter((id) => typeof id === 'string').slice(0, 5000)
          : null)
        : null,
    };
    this.pending.set(signature, record);
    return record;
  }

  settlePendingOperation(signature) {
    this.keys.settle(signature, true);
    this.pending.delete(signature);
  }

  clearPendingOperations() {
    this.keys.clear();
    this.pending.clear();
    this.pendingWorkspaceId = null;
  }

  pendingOperations() {
    return Array.from(this.pending.values());
  }

  async postJson(path, body, options = {}) {
    const session = this.requireSession();
    // Pending requests belong to one authenticated workspace. A different
    // workspace must never see or replay them.
    if (this.pendingWorkspaceId !== null && this.pendingWorkspaceId !== session.workspaceId) {
      this.clearPendingOperations();
    }
    this.pendingWorkspaceId = session.workspaceId;
    const signature = actionSignature('POST', path, body);
    const replay = options && options.pendingReplay ? options.pendingReplay : null;
    let idempotencyKey;
    let pendingRecord = null;
    if (replay) {
      // Only the dedicated, user-confirmed replay passes this option. It must
      // still name the exact pending record and the exact saved request.
      if (this.pending.get(signature) !== replay
        || replay.signature !== signature
        || replay.workspaceId !== session.workspaceId
        || replay.path !== path) {
        fail('invalid_request', '重放请求与待核对记录不一致，已拒绝发送。');
      }
      if (typeof replay.key !== 'string' || !replay.key) {
        fail('pending_key_missing', '待核对记录未保留原幂等键，不能安全重放。');
      }
      idempotencyKey = replay.key;
      pendingRecord = replay;
    } else {
      // Every ordinary entry point is blocked while a receipt is pending.
      // This check runs before key generation, so a normal button can neither
      // resend the request nor create a replacement key (including after the
      // KeyRing evicted the pending key under capacity pressure).
      if (this.pending.has(signature)) {
        fail(
          'pending_receipt',
          '该请求的上一次回执尚未确认；普通入口不会重发，也不会生成新的幂等键。'
            + '请在“待核对操作”中查询回执或显式使用原键重放。',
        );
      }
      idempotencyKey = this.keys.keyFor(signature);
      pendingRecord = this.rememberPendingOperation(signature, path, body, session, options);
    }
    const requestOptions = {
      port: session.port,
      token: session.token,
      method: 'POST',
      path,
      // A replay sends exactly the bytes saved with the pending record.
      body: replay ? replay.body : body,
      idempotencyKey,
    };
    // Only an explicitly supplied budget replaces the default; the token and
    // destination stay fixed by this method.
    if (options && options.timeoutMs != null) requestOptions.timeoutMs = options.timeoutMs;
    let response;
    try {
      response = await httpRequest(requestOptions);
    } catch (error) {
      if (replay) {
        // A failed replay keeps the pending record and the exact same key so
        // another explicit attempt can be made; it never falls back to a new
        // key or an ordinary resend.
        pendingRecord.lastError = errorText(error);
        this.noteRequestError(error);
        throw error;
      }
      if (shouldRetainKeyAfterError(error)) {
        if (pendingRecord) pendingRecord.lastError = errorText(error);
      } else {
        this.settlePendingOperation(signature);
      }
      this.noteRequestError(error);
      throw error;
    }
    // The replay caller settles only after it has consumed the response, so
    // a malformed reply cannot silently discard the pending record.
    if (!replay) this.settlePendingOperation(signature);
    return response.body;
  }

  async connect({ port, token }) {
    if (this.busy > 0) fail('busy', '已有请求正在进行。');
    const validatedPort = validatePort(port);
    const validatedToken = validateToken(token);

    this.busy += 1;
    this.state = 'connecting';
    this.markerOk = false;
    this.markerPath = null;
    this.contentPrefix = '';
    this.contentLayoutAvailable = null;
    this.lastError = null;
    this.lastErrorCode = null;
    this.previews.clear();
    this.broadcast();

    try {
      const marker = await inspectVaultMarker(this.app.vault.adapter);
      // Keys and pending receipts survive a disconnect/reconnect only while
      // the marker identifies the same authenticated workspace.
      if (this.pendingWorkspaceId !== null && this.pendingWorkspaceId !== marker.workspaceId) {
        this.clearPendingOperations();
      }
      this.session = {
        port: validatedPort,
        token: validatedToken,
        workspaceId: marker.workspaceId,
        markerPath: marker.markerPath,
        authFailed: false,
        lastSuccessAt: null,
      };
      this.contentPrefix = marker.contentPrefix;
      this.contentLayoutAvailable = marker.hasContentLayout;

      const snapshotBody = await this.getJson(buildApiPath('snapshot'));
      const envelope = normalizeSnapshotPayload(snapshotBody, marker.workspaceId);
      const tasksBody = await this.getJson(buildApiPath('tasks'));
      const taskData = normalizeTasksPayload(tasksBody);

      this.data = {
        envelope,
        tasks: taskData.tasks,
        taskWarnings: taskData.warnings,
      };
      this.markerOk = true;
      this.markerPath = marker.markerPath;
      this.state = 'online';
      this.lastSuccessAt = nowIso();
      this.session.lastSuccessAt = this.lastSuccessAt;
      this.lastError = null;
      this.lastErrorCode = null;
      this.reconcilePreviews();
      // Read-only only: this settles receipts already present in the newly
      // read tasks and never resends a pending approval or write.
      this.reconcilePendingReceipts();
    } catch (error) {
      const finalError = error instanceof WorkbenchError
        ? error
        : new WorkbenchError('connect_failed', errorText(error));
      if (this.session) this.session.token = null;
      this.session = null;
      this.state = 'offline';
      this.markerOk = false;
      this.lastError = finalError.message;
      this.lastErrorCode = finalError.code;
      this.previews.clear();
      throw finalError;
    } finally {
      this.busy = Math.max(0, this.busy - 1);
      this.broadcast();
    }
  }

  disconnect() {
    if (this.busy > 0) return false;
    if (this.session) this.session.token = null;
    this.session = null;
    this.state = 'offline';
    this.markerOk = false;
    this.markerPath = null;
    this.contentPrefix = '';
    this.contentLayoutAvailable = null;
    this.lastError = null;
    this.lastErrorCode = null;
    this.previews.clear();
    // Idempotency keys and pending receipts stay in this plugin's memory: the
    // same workspace can reconnect without duplicating a lost request. The
    // bearer token itself is cleared above.
    // The last successful snapshot and timestamp intentionally remain in memory
    // for a read-only disconnected summary.
    this.broadcast();
    return true;
  }

  currentEnvelope() {
    return this.data ? this.data.envelope : null;
  }

  async readAll(useRefresh = true, options = {}) {
    if (this.busy > 0) fail('busy', '已有请求正在进行。');
    const session = this.requireSession();
    const background = !!options.background;
    const markerSession = session;

    this.busy += 1;
    if (!background) this.broadcast();
    let markerValidated = false;
    try {
      const marker = await inspectVaultMarker(this.app.vault.adapter);
      if (marker.workspaceId !== markerSession.workspaceId) {
        fail('workspace_mismatch', '当前 Vault 标记与服务连接的工作区不一致，操作已拒绝。');
      }
      markerValidated = true;
      this.markerOk = true;
      this.markerPath = marker.markerPath;
      this.contentPrefix = marker.contentPrefix;
      this.contentLayoutAvailable = marker.hasContentLayout;

      const path = buildApiPath('snapshot');
      let envelopeBody;
      if (useRefresh) {
        envelopeBody = await this.postJson(buildApiPath('refresh'), {});
      } else {
        envelopeBody = await this.getJson(path);
      }
      const envelope = normalizeSnapshotPayload(envelopeBody, markerSession.workspaceId);

      const tasksBody = await this.getJson(buildApiPath('tasks'));
      const taskData = normalizeTasksPayload(tasksBody);

      this.data = {
        envelope,
        tasks: taskData.tasks,
        taskWarnings: taskData.warnings,
      };
      this.state = 'online';
      this.lastSuccessAt = nowIso();
      this.markerSessionSuccess(markerSession);
      this.lastError = null;
      this.lastErrorCode = null;
      this.reconcilePreviews();
      this.reconcilePendingReceipts();
    } catch (error) {
      if (!markerValidated) this.markerOk = false;
      this.state = 'offline';
      this.lastError = errorText(error);
      this.lastErrorCode = error instanceof WorkbenchError ? error.code : 'read_failed';
      if (error instanceof WorkbenchError
        && (error.code === 'unauthorized' || error.code === 'forbidden')
        && this.session) {
        this.session.authFailed = true;
      }
      throw error;
    } finally {
      this.busy = Math.max(0, this.busy - 1);
      this.broadcast();
    }
  }

  markerSessionSuccess(session) {
    if (!session) return;
    session.lastSuccessAt = this.lastSuccessAt;
  }

  async poll() {
    if (!this.session || this.busy > 0 || this.session.authFailed) return;
    try {
      if (this.app.workspace.getLeavesOfType(VIEW_TYPE).length === 0) return;
    } catch (error) {
      return;
    }
    try {
      await this.readAll(false, { background: true });
    } catch (error) {
      // readAll already records and broadcasts the failure.
    }
  }

  async withBusy(fn) {
    if (this.busy > 0) fail('busy', '已有请求正在进行。');
    this.busy += 1;
    this.broadcast();
    try {
      return await fn();
    } finally {
      this.busy = Math.max(0, this.busy - 1);
      this.broadcast();
    }
  }

  broadcast() {
    try {
      if (!this.app || !this.app.workspace) return;
      const leaves = this.app.workspace.getLeavesOfType(VIEW_TYPE);
      for (const leaf of leaves) {
        const view = leaf.view;
        if (view && typeof view.requestRender === 'function') view.requestRender(true);
      }
    } catch (error) {
      // A closed workspace must not break plugin operations.
    }
  }

  upsertTask(task) {
    if (!this.data || !task) return;
    const index = this.data.tasks.findIndex((item) => item.id === task.id);
    if (index >= 0) this.data.tasks[index] = task;
    else this.data.tasks.unshift(task);
  }

  taskById(taskId) {
    if (!this.data) return null;
    return this.data.tasks.find((task) => task.id === taskId) || null;
  }

  tasksForPaper(paperId) {
    if (!this.data || !paperId) return [];
    return this.data.tasks.filter((task) => task.paperId === paperId);
  }

  reconcilePreviews() {
    if (!this.data) {
      this.previews.clear();
      return;
    }
    for (const [taskId, preview] of this.previews) {
      const task = this.data.tasks.find((item) => item.id === taskId);
      if (!task || !task.planSha256 || !shaEqual(preview.planSha, task.planSha256)) {
        this.previews.delete(taskId);
      }
    }
  }

  evaluatePendingReceipt(record) {
    if (!record || !this.data) return { settled: false, detail: '尚无最新快照与任务数据。' };
    const body = isPlainObject(record.body) ? record.body : {};
    if (record.action === 'create') {
      if (!Array.isArray(record.baselineTaskIds)) {
        return {
          settled: false,
          candidates: [],
          detail: '缺少创建前的任务基线，无法只读判断；请显式使用原键重放。',
        };
      }
      const baseline = new Set(record.baselineTaskIds);
      const candidates = this.data.tasks.filter((task) => {
        if (baseline.has(task.id)) return false;
        if (typeof body.kind === 'string' && task.kind !== body.kind) return false;
        if (body.kind === 'paper_audit'
          && typeof body.paper_id === 'string'
          && task.paperId !== body.paper_id) return false;
        return true;
      });
      // Another client can create a task of the same kind for the same paper,
      // so a read-only list match is only a clue, never an exact receipt.
      // Keep the pending record and its original key until the user replays
      // the original request and the service answers that exact key.
      if (candidates.length > 0) {
        const ids = candidates.map((task) => task.id).join('、');
        return {
          settled: false,
          candidates: candidates.map((task) => task.id),
          detail: `任务列表出现 ${candidates.length} 个候选任务（${ids}），可能来自其他客户端；`
            + '只有使用原键重放得到确切回执才结案。',
        };
      }
      return {
        settled: false,
        candidates: [],
        detail: '任务列表中尚未出现本次请求创建的任务；请显式使用原键重放核对。',
      };
    }
    if (record.action === 'reading') {
      const reading = this.data.envelope && isPlainObject(this.data.envelope.reading)
        ? this.data.envelope.reading
        : {};
      return reading[body.paper_id] === body.status
        ? { settled: true, detail: `快照已记录论文 ${body.paper_id} 的阅读状态。` }
        : { settled: false, detail: '快照尚未显示该阅读状态。' };
    }
    const task = record.taskId ? this.taskById(record.taskId) : null;
    if (!task) return { settled: false, detail: '该任务不在当前任务列表中。' };
    const planSha = typeof body.plan_sha256 === 'string' ? body.plan_sha256 : null;
    if (record.action === 'approve') {
      return approvalRecorded(task, planSha)
        ? { settled: true, detail: '已确认同一计划摘要的批准记录。', task }
        : { settled: false, detail: '尚未确认同一计划摘要的批准记录。', task };
    }
    if (record.action === 'run') {
      return runRecordedForAttempt(task, planSha, record.attemptId)
        ? { settled: true, detail: `已确认该尝试的执行结果：${taskStatusLabel(task.status)}。`, task }
        : { settled: false, detail: '尚未确认该尝试的执行结果。', task };
    }
    if (record.action === 'retry') {
      if (record.previousAttemptId && task.attemptId && task.attemptId !== record.previousAttemptId) {
        return { settled: true, detail: `服务已创建新尝试 ${task.attemptId}。`, task };
      }
      return { settled: false, detail: '尚未确认新的尝试。', task };
    }
    if (record.action === 'cancel') {
      return task.status === 'cancelled'
        ? { settled: true, detail: '已确认服务将任务记录为已取消。', task }
        : { settled: false, detail: '尚未确认取消回执。', task };
    }
    if (record.action === 'handoff') {
      return task.handoff
        ? { settled: true, detail: '已确认任务包含交接载荷。', task }
        : { settled: false, detail: '尚未确认交接载荷。', task };
    }
    if (record.action === 'result') {
      const attemptId = typeof body.attempt_id === 'string' ? body.attempt_id : null;
      const artifactSha = typeof body.artifact_sha256 === 'string'
        ? body.artifact_sha256.toLowerCase()
        : null;
      const verifiedEvents = (Array.isArray(task.events) ? task.events : []).filter((event) => {
        if (!isPlainObject(event) || event.type !== 'result_verified') return false;
        const details = isPlainObject(event.details) ? event.details : {};
        if (attemptId && details.attempt_id !== attemptId && event.attempt_id !== attemptId) {
          return false;
        }
        return true;
      });
      if (verifiedEvents.length > 0) {
        // The event carries only the attempt and plan, never the artifact
        // digest, so it cannot prove this request's artifact. Keep the key and
        // show the event as a clue; only the original-key replay is exact.
        return {
          settled: false,
          clues: verifiedEvents.slice(0, 5).map((event) => {
            const details = isPlainObject(event.details) ? event.details : {};
            const at = typeof event.at === 'string' && event.at ? `，${event.at}` : '';
            const plan = typeof details.plan_sha256 === 'string' && details.plan_sha256
              ? `，计划 ${shortSha(details.plan_sha256)}`
              : '';
            return `result_verified${at}${plan}`;
          }),
          detail: `历史 result_verified 事件不含产物摘要${artifactSha ? '，不能证明本次提交的产物' : ''}；`
            + '请显式使用原键重放核对。',
          task,
        };
      }
      return { settled: false, detail: '尚未确认产物核验事件；请显式使用原键重放核对。', task };
    }
    return { settled: false, detail: '无法只读确认该操作；请显式使用原键重放。', task };
  }

  // Read-only reconciliation over the latest snapshot and task list. It
  // settles a receipt when the service state proves the request took effect;
  // it never sends the original approval or write again.
  reconcilePendingReceipts() {
    if (!this.session || !this.data) return 0;
    let settled = 0;
    for (const record of Array.from(this.pending.values())) {
      if (record.workspaceId !== this.session.workspaceId) continue;
      const outcome = this.evaluatePendingReceipt(record);
      if (outcome.settled) {
        this.settlePendingOperation(record.signature);
        settled += 1;
      } else if (Array.isArray(outcome.candidates) || Array.isArray(outcome.clues)) {
        // Clues only; the record and its key stay pending.
        record.candidates = Array.isArray(outcome.candidates) ? outcome.candidates : [];
        record.clues = Array.isArray(outcome.clues) ? outcome.clues : [];
        record.lastDetail = outcome.detail;
      }
    }
    return settled;
  }

  async queryPendingReceipt(signature) {
    const record = this.pending.get(signature);
    if (!record) fail('not_found', '待核对操作不存在或已经结算。');
    const session = this.requireOnlineSession();
    if (record.workspaceId !== session.workspaceId) {
      fail('workspace_mismatch', '待核对操作属于其他工作区，当前连接不能核对。');
    }
    // readAll owns the busy counter; nesting this inside withBusy would fail.
    await this.readAll(false);
    const latest = this.pending.get(signature);
    if (!latest) return { settled: true, detail: '只读刷新已确认该操作完成。' };
    const outcome = this.evaluatePendingReceipt(latest);
    if (outcome.settled) {
      this.settlePendingOperation(signature);
      this.broadcast();
    } else if (Array.isArray(outcome.candidates) || Array.isArray(outcome.clues)) {
      latest.candidates = Array.isArray(outcome.candidates) ? outcome.candidates : [];
      latest.clues = Array.isArray(outcome.clues) ? outcome.clues : [];
      latest.lastDetail = outcome.detail;
      this.broadcast();
    }
    return {
      settled: outcome.settled,
      detail: outcome.detail,
      candidates: Array.isArray(outcome.candidates) ? outcome.candidates : [],
      clues: Array.isArray(outcome.clues) ? outcome.clues : [],
    };
  }

  async replayPendingReceipt(signature) {
    return this.withBusy(async () => {
      const session = this.requireOnlineSession();
      const record = this.pending.get(signature);
      if (!record) fail('not_found', '待核对操作不存在或已经结算。');
      if (record.workspaceId !== session.workspaceId) {
        fail('workspace_mismatch', '待核对操作属于其他工作区，当前连接不能重放。');
      }
      // The pending record owns the original key; the KeyRing may have
      // evicted it under capacity pressure. Never generate a replacement.
      if (typeof record.key !== 'string' || !record.key) {
        fail('pending_key_missing', '待核对记录未保留原幂等键，不能安全重放；请先查询回执。');
      }
      if (this.keys.has(signature) && this.keys.keyFor(signature) !== record.key) {
        fail('pending_key_missing', '幂等键与待核对记录不一致，已拒绝重放；请先查询回执。');
      }
      // A replayed publish run may be the write that timed out, so it keeps
      // the same dedicated budget as a normal synchronous execution. Other
      // requests keep the default budget.
      let replayOptions;
      if (record.action === 'run') {
        const known = record.taskId ? this.taskById(record.taskId) : null;
        // An unknown task could be a publish run; allow the bounded budget.
        replayOptions = known
          ? (runRequestOptions(known) || undefined)
          : { timeoutMs: PUBLISH_RUN_TIMEOUT_MS };
      }
      const response = await this.postJson(record.path, record.body, {
        ...(replayOptions || {}),
        pendingReplay: record,
      });
      let task = null;
      if (record.action !== 'reading') {
        const recorded = normalizeTaskResponse(response);
        task = recorded;
        // The recorded response predates any later progress. Prefer the
        // current task record and refresh it read-only instead of
        // overwriting the screen with the historical receipt.
        if (this.taskById(recorded.id)) {
          task = this.taskById(recorded.id);
        } else {
          this.upsertTask(recorded);
        }
        const refreshId = record.taskId || recorded.id;
        if (refreshId) {
          try {
            task = await this.fetchTask(refreshId);
            this.upsertTask(task);
          } catch (error) {
            // Keep the current or response-shaped task when the read fails.
          }
        }
      } else if (this.data && isPlainObject(record.body)
        && READING_STATUSES.includes(record.body.status)) {
        const paperId = record.body.paper_id;
        const current = this.data.envelope.reading[paperId];
        // Never let a historical receipt regress the current snapshot.
        if (!READING_STATUSES.includes(current)) {
          this.data.envelope.reading[paperId] = record.body.status;
        }
      }
      this.settlePendingOperation(signature);
      return { record, task };
    });
  }

  async fetchTask(taskId) {
    const path = buildApiPath('tasks', taskId);
    const body = await this.getJson(path);
    return normalizeTaskResponse(body);
  }

  async previewTask(taskId) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      const envelope = this.currentEnvelope();
      if (!envelope) fail('not_connected', '尚无可用快照。');
      // The service re-freezes the plan at preview time. Reading the task
      // alone would show a stale plan and skip the conflict re-check.
      const body = await this.postJson(buildApiPath('tasks', taskId, 'preview'), {});
      const task = normalizeTaskResponse(body);
      this.upsertTask(task);
      if (!task.planSha256 || !isSha256(task.planSha256)) {
        fail('preview_unavailable', '任务未提供有效的计划摘要，不能预览。');
      }
      if (task.plan === null || task.plan === undefined) {
        fail('preview_unavailable', '服务未提供冻结计划内容，不能预览或批准。');
      }
      const screenVersion = envelope.snapshot ? envelope.snapshot.version : null;
      const preview = {
        planSha: task.planSha256,
        attemptId: task.attemptId,
        // Bind the preview to the source version frozen into the plan, not
        // just the version this screen happened to load.
        sourceVersion: planSourceVersionValue(task.plan) || screenVersion,
        conflicts: planConflicts(task.plan).length,
        at: nowIso(),
      };
      this.previews.set(task.id, preview);
      return preview;
    });
  }

  previewStillValid(task, preview) {
    if (!preview) return false;
    if (!task.planSha256 || !shaEqual(preview.planSha, task.planSha256)) return false;
    const envelope = this.currentEnvelope();
    const currentVersion = envelope && envelope.snapshot ? envelope.snapshot.version : null;
    return preview.sourceVersion === currentVersion;
  }

  // Recover a request whose response was lost without resending it. The
  // latest task is read once; if it proves the request took effect the key is
  // settled. Otherwise the user must choose the explicit replay control.
  // Local state checks are deliberately skipped here: a task that already
  // moved past the requested state is exactly what a lost response leaves
  // behind, and it must not block reading the recorded outcome.
  async reconcilePendingTaskRequest(taskId, signature, recorded) {
    const task = await this.fetchTask(taskId);
    this.upsertTask(task);
    if (recorded(task)) {
      this.settlePendingOperation(signature);
      return task;
    }
    fail(
      'pending_receipt',
      '上一次请求的回执尚未确认；请在“待核对操作”中查询回执或显式使用原键重放。',
    );
  }

  async approveTask(taskId, planSha) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      if (!isSha256(planSha)) fail('invalid_request', '计划摘要无效。');
      const path = buildApiPath('tasks', taskId, 'approve');
      const requestBody = { plan_sha256: planSha };
      const signature = actionSignature('POST', path, requestBody);
      // A pending record still supports read-only reconciliation even when
      // the KeyRing evicted its key; only the dedicated replay may resend.
      if (this.pending.has(signature) || this.keys.has(signature)) {
        return this.reconcilePendingTaskRequest(
          taskId,
          signature,
          (task) => approvalRecorded(task, planSha),
        );
      }
      const envelope = this.currentEnvelope();
      if (!envelope || envelope.sourceStatus !== 'fresh') {
        fail('stale_source', '来源不是最新状态，请先刷新来源再批准。');
      }
      const task = await this.fetchTask(taskId);
      this.upsertTask(task);
      if (task.status !== 'awaiting_approval') {
        fail('task_state', `任务状态为“${taskStatusLabel(task.status)}”，不能批准。`);
      }
      if (!task.planSha256 || !shaEqual(task.planSha256, planSha)) {
        fail('plan_changed', '任务计划摘要已变化，请重新预览。');
      }
      const conflicts = planConflicts(task.plan);
      if (conflicts.length > 0) {
        fail('plan_conflicts', `冻结计划记录了 ${conflicts.length} 项冲突，不能批准；请先处理冲突并重新预览。`);
      }
      const preview = this.previews.get(task.id);
      if (!this.previewStillValid(task, preview)) {
        fail('preview_required', '请先预览当前计划，并确认来源版本没有变化。');
      }
      const body = await this.postJson(path, requestBody);
      const updated = normalizeTaskResponse(body);
      this.upsertTask(updated);
      return updated;
    });
  }

  async runTask(taskId, planSha) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      if (!isSha256(planSha)) fail('invalid_request', '计划摘要无效。');
      const path = buildApiPath('tasks', taskId, 'run');
      const requestBody = { plan_sha256: planSha };
      const signature = actionSignature('POST', path, requestBody);
      // A pending record still supports read-only reconciliation even when
      // the KeyRing evicted its key; only the dedicated replay may resend.
      if (this.pending.has(signature) || this.keys.has(signature)) {
        const preview = this.previews.get(taskId);
        const pendingRecord = this.pending.get(signature);
        // After a reconnect the preview is gone; the pending record still
        // remembers which attempt the lost request was for.
        const attemptId = pendingRecord && pendingRecord.attemptId
          ? pendingRecord.attemptId
          : (preview ? preview.attemptId : null);
        return this.reconcilePendingTaskRequest(
          taskId,
          signature,
          (task) => runRecordedForAttempt(task, planSha, attemptId),
        );
      }
      const envelope = this.currentEnvelope();
      if (!envelope || envelope.sourceStatus !== 'fresh') {
        fail('stale_source', '来源不是最新状态，请先刷新来源再执行。');
      }
      const task = await this.fetchTask(taskId);
      this.upsertTask(task);
      if (task.status !== 'approved') {
        fail('task_state', `任务状态为“${taskStatusLabel(task.status)}”，不能执行。`);
      }
      if (!task.planSha256 || !shaEqual(task.planSha256, planSha)) {
        fail('plan_changed', '任务计划摘要已变化，请重新预览。');
      }
      const conflicts = planConflicts(task.plan);
      if (conflicts.length > 0) {
        fail('plan_conflicts', `冻结计划记录了 ${conflicts.length} 项冲突，服务不会执行；请先处理冲突并重新预览。`);
      }
      const preview = this.previews.get(task.id);
      if (!this.previewStillValid(task, preview)) {
        fail('preview_required', '请先预览当前计划，并确认来源版本没有变化。');
      }
      const body = await this.postJson(path, requestBody, {
        ...(runRequestOptions(task) || {}),
        pending: { attemptId: preview.attemptId },
      });
      const updated = normalizeTaskResponse(body);
      this.upsertTask(updated);
      return updated;
    });
  }

  async retryTask(taskId) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      const task = await this.fetchTask(taskId);
      this.upsertTask(task);
      if (!RETRYABLE_TASK_STATUSES.includes(task.status)) {
        fail('task_state', `任务状态为“${taskStatusLabel(task.status)}”，不能重试。`);
      }
      const body = await this.postJson(buildApiPath('tasks', task.id, 'retry'), {}, {
        pending: { previousAttemptId: task.attemptId },
      });
      const updated = normalizeTaskResponse(body);
      this.upsertTask(updated);
      this.previews.delete(updated.id);
      return updated;
    });
  }

  async cancelTask(taskId) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      const task = await this.fetchTask(taskId);
      this.upsertTask(task);
      if (!CANCELABLE_TASK_STATUSES.includes(task.status)) {
        fail('task_state', `任务状态为“${taskStatusLabel(task.status)}”，不能取消。`);
      }
      const body = await this.postJson(buildApiPath('tasks', task.id, 'cancel'), {});
      const updated = normalizeTaskResponse(body);
      this.upsertTask(updated);
      this.previews.delete(updated.id);
      return updated;
    });
  }

  async handoffTask(taskId) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      const body = await this.postJson(buildApiPath('tasks', taskId, 'handoff'), {});
      const updated = normalizeTaskResponse(body);
      this.upsertTask(updated);
      return updated.handoff;
    });
  }

  async submitResult(taskId, artifactSha) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      if (!isSha256(artifactSha)) fail('invalid_request', '产物 SHA-256 无效。');
      const task = await this.fetchTask(taskId);
      this.upsertTask(task);
      const binding = handoffBinding(task);
      if (!binding.ok) fail('handoff_invalid', binding.reason);
      if (!HANDOFF_TASK_STATUSES.includes(task.status)) {
        fail('task_state', `任务状态为“${taskStatusLabel(task.status)}”，不能提交产物摘要。`);
      }
      const body = await this.postJson(buildApiPath('tasks', task.id, 'result'), {
        task_id: task.id,
        attempt_id: task.attemptId,
        input_sha256: task.handoff.inputSha256,
        artifact_sha256: artifactSha.toLowerCase(),
      });
      const updated = normalizeTaskResponse(body);
      this.upsertTask(updated);
      return updated;
    });
  }

  async createTask(kind, paperId, executor = null) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      if (kind !== 'publish' && kind !== 'paper_audit') {
        fail('invalid_request', '任务类型无效。');
      }
      const envelope = this.currentEnvelope();
      if (kind === 'publish' && (!envelope || !envelope.snapshot)) {
        fail('source_unavailable', '来源不可用，暂无可用快照；请先刷新来源。');
      }
      if (kind === 'paper_audit' && !paperId) {
        fail('invalid_request', '论文审计任务需要论文标识。');
      }
      if (executor !== null && (kind !== 'paper_audit' || executor !== 'synthetic-stdio-v1')) {
        fail('invalid_request', '执行器无效。');
      }
      const body = { kind };
      if (kind === 'paper_audit') body.paper_id = paperId;
      if (executor !== null) body.executor = executor;
      const response = await this.postJson(buildApiPath('tasks'), body);
      const task = normalizeTaskResponse(response);
      this.upsertTask(task);
      return task;
    });
  }

  async markReading(paperId, status) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      if (!paperId) fail('invalid_request', '论文标识无效。');
      if (!READING_STATUSES.includes(status)) fail('invalid_request', '阅读状态无效。');
      await this.postJson(buildApiPath('reading-events'), {
        paper_id: paperId,
        status,
      });
      if (this.data) this.data.envelope.reading[paperId] = status;
      return status;
    });
  }

  async refreshTasks() {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      const body = await this.getJson(buildApiPath('tasks'));
      const taskData = normalizeTasksPayload(body);
      if (!this.data) fail('not_connected', '尚无可用快照。');
      this.data.tasks = taskData.tasks;
      this.data.taskWarnings = taskData.warnings;
      this.reconcilePreviews();
      this.reconcilePendingReceipts();
      return taskData.tasks;
    });
  }

  locateVaultFile(rawPath) {
    if (!this.session) {
      return { ok: false, reason: '尚未连接工作区。' };
    }
    if (!this.markerOk) {
      return { ok: false, reason: 'Vault 标记尚未通过本次连接校验，文件导航已禁用。' };
    }
    try {
      const vaultPath = resolveContentPath(rawPath, this.contentPrefix);
      const file = fileForPath(this.app, vaultPath);
      if (!file) {
        return { ok: false, reason: `当前 Vault 索引中没有 ${vaultPath}。` };
      }
      return { ok: true, path: vaultPath, file };
    } catch (error) {
      return { ok: false, reason: errorText(error) };
    }
  }

  async openVaultFile(rawPath) {
    const located = this.locateVaultFile(rawPath);
    if (!located.ok) fail('file_unavailable', located.reason);
    const leaf = this.app.workspace.getLeaf(true);
    if (!leaf || typeof leaf.openFile !== 'function') {
      fail('vault_unavailable', '当前工作区无法打开文件。');
    }
    await leaf.openFile(located.file);
    return located.path;
  }
}

function normalizeTaskResponse(body) {
  if (isPlainObject(body) && isPlainObject(body.task)) return normalizeTask(body.task);
  // A paper-audit run returns the frozen handoff envelope around the task.
  if (isPlainObject(body) && isPlainObject(body.task_body)) return normalizeTask(body.task_body);
  return normalizeTask(body);
}

module.exports = RlaWorkbenchPlugin;
module.exports.RlaWorkbenchPlugin = RlaWorkbenchPlugin;
module.exports.RlaWorkbenchView = RlaWorkbenchView;
module.exports.RlaConfirmModal = RlaConfirmModal;
module.exports.__test = {
  WorkbenchError,
  fail,
  isPlainObject,
  isSha256,
  shaEqual,
  normalizeShaInput,
  shortId,
  shortSha,
  formatTimestamp,
  formatByteCount,
  sanitizeJson,
  formatJson,
  formatTextValue,
  validatePort,
  validateToken,
  makeIdempotencyKey,
  actionSignature,
  pendingOperationFor,
  encodePathSegment,
  buildApiPath,
  assertApiPath,
  shouldRetainKeyAfterError,
  extractServerError,
  validateHttpOptions,
  httpRequest,
  KeyRing,
  revealAndFocusLeaf,
  parseMarkerText,
  chooseContentPrefix,
  inspectVaultMarker,
  normalizeVaultPath,
  resolveContentPath,
  fileForPath,
  normalizeSnapshotPayload,
  normalizeSnapshot,
  normalizeConflicts,
  conflictRecord,
  diffExcerpt,
  renderConflictRecord,
  renderConflictDiff,
  normalizePaper,
  normalizeTask,
  normalizeTaskResponse,
  normalizeTasksPayload,
  handoffBinding,
  approvalPlanHash,
  approvalRecorded,
  runRecordedForAttempt,
  RUN_RECORDED_STATUSES,
  taskLatestEventAt,
  computeTaskControls,
  computeCreateControls,
  computeReadingControls,
  planSections,
  extractPlanFiles,
  planSourceVersion,
  planSourceVersionValue,
  planConflicts,
  planSummaryText,
  taskStatusLabel,
  kindLabel,
  roleLabel,
  attachmentStatusLabel,
  readingLabel,
  sourceStatusLabel,
  statusLabel,
  summarizeNotes,
  summarizeAttachments,
  summarizeReading,
  countTasks,
  noteStatusSummary,
  attachmentStatusSummary,
  TASK_STATUS_LABELS,
  KIND_LABELS,
  ROLE_LABELS,
  ATTACHMENT_STATUS_LABELS,
  READING_LABELS,
  SOURCE_STATUS_LABELS,
  READING_STATUSES,
  SOURCE_STATUSES,
  PREVIEW_TASK_STATUSES,
  CANCELABLE_TASK_STATUSES,
  HANDOFF_TASK_STATUSES,
  RETRYABLE_TASK_STATUSES,
  PENDING_ACTION_LABELS,
  DIFF_EXCERPT_MAX_LINES,
  DIFF_EXCERPT_MAX_CHARS,
  DIFF_FULL_MAX_CHARS,
  VIEW_TYPE,
  HOST,
  DEFAULT_PORT,
  MARKER_CANDIDATES,
  MARKER_KIND,
  CONTENT_DIRS,
  MAX_RESPONSE_BYTES,
  REQUEST_TIMEOUT_MS,
  PUBLISH_RUN_TIMEOUT_MS,
  runRequestOptions,
  POLL_INTERVAL_MS,
};
