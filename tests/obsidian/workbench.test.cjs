'use strict';

/*
 * Minimal Node regression for the directly sideloaded RLA Workbench plugin.
 *
 * Run from the repository root:
 *   node --test tests/obsidian/workbench.test.cjs
 *
 * The `obsidian` module is replaced by small stand-ins before the plugin is
 * required, so no Obsidian, Vault, service, token, or user data is involved.
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const Module = require('node:module');

const ROOT = path.resolve(__dirname, '..', '..');
const PLUGIN_DIR = path.join(ROOT, 'obsidian', 'rla-workbench');
const MAIN_PATH = path.join(PLUGIN_DIR, 'main.js');
const MANIFEST_PATH = path.join(PLUGIN_DIR, 'manifest.json');

class FakePlugin {
  constructor(app, manifest) {
    this.app = app;
    this.manifest = manifest;
  }

  registerView() {}

  addRibbonIcon() {
    return { classList: { add() {} } };
  }

  addCommand() {}

  registerInterval() {}
}

class FakeItemView {
  constructor(leaf) {
    this.leaf = leaf;
    this.contentEl = fakeDomElement('div');
  }
}

class FakeModal {
  constructor(app) {
    this.app = app;
    this.titleEl = { setText() {} };
    this.modalEl = fakeDomElement('div');
    this.contentEl = {
      empty() {},
      classList: fakeDomElement('div').classList,
      createEl(tag, options) { return fakeDomElement(tag, options); },
      createDiv(options) { return fakeDomElement('div', options); },
    };
  }
}

class FakeNotice {
  constructor(message) {
    this.message = message;
  }
}

class FakeTFile {
  constructor(filePath) {
    this.path = filePath;
  }
}

const originalLoad = Module._load;
Module._load = function patchedLoad(request, parent, isMain) {
  if (request === 'obsidian') {
    return {
      Plugin: FakePlugin,
      ItemView: FakeItemView,
      Modal: FakeModal,
      Notice: FakeNotice,
      TFile: FakeTFile,
    };
  }
  return originalLoad.call(this, request, parent, isMain);
};

const pluginModule = require(MAIN_PATH);
Module._load = originalLoad;

const {
  RlaWorkbenchPlugin,
  __test: T,
} = pluginModule;

const SHA_A = 'a'.repeat(64);
const SHA_B = 'b'.repeat(64);
const SHA_C = 'c'.repeat(64);
const SHA_D = 'd'.repeat(64);
const INTAKE_RECORD_ID = '1'.repeat(32);
const BATCH_ID = 'd'.repeat(32);
const DASHBOARD_BYTES = Buffer.from('synthetic generated Dashboard', 'utf8');
const DASHBOARD_SHA256 = crypto.createHash('sha256').update(DASHBOARD_BYTES).digest('hex');
const TOKEN = 'test-token-abcdef';

/* ------------------------------------------------------------------ */
/* Fixtures                                                            */
/* ------------------------------------------------------------------ */

function makePaper(overrides = {}) {
  return {
    id: 'p1',
    title: '合成论文',
    authors: 'RLA 合成作者',
    year: '2026',
    doi: null,
    citationKey: null,
    type: null,
    categories: ['合成分类'],
    note: { path: 'Handwritten/p1.md', status: 'available', sha256: SHA_B },
    attachments: [
      {
        role: 'original',
        path: 'Assets/p1.pdf',
        status: 'available',
        sha256: SHA_A,
        bytes: 1024,
      },
    ],
    provenance: { exportSha256: SHA_A, index: 0 },
    partial: false,
    ...overrides,
  };
}

function makeSnapshot(overrides = {}) {
  return {
    version: SHA_A,
    source: { sha256: SHA_A, manifestSha256: SHA_B, label: '合成源' },
    counts: { papers: 1, notes: 1, attachments: 1 },
    categories: [{ name: '合成分类', paperIds: ['p1'] }],
    papers: [makePaper()],
    ...overrides,
  };
}

function makeEnvelope(overrides = {}) {
  return {
    workspaceId: 'workspace-1',
    sourceStatus: 'fresh',
    refreshedAt: '2026-11-23T00:00:00Z',
    attemptedAt: '2026-11-23T00:00:00Z',
    error: null,
    snapshot: makeSnapshot(),
    reading: {},
    activeBatch: null,
    activeBatchState: 'empty',
    conflicts: [],
    warnings: [],
    ...overrides,
  };
}

function makeTask(overrides = {}) {
  return {
    id: 'task-1',
    kind: 'publish',
    paperId: null,
    status: 'awaiting_approval',
    attemptId: 'attempt-1',
    inputSha256: SHA_A,
    planSha256: SHA_B,
    plan: {
      kind: 'rla_workbench_publish_plan',
      batch_id: 'batch-2',
      source_version: SHA_A,
      previous_batch: BATCH_ID,
      changes: [],
      conflicts: [],
      recovery: { target_dir: 'Generated/batch-2' },
    },
    approval: null,
    events: [],
    effects: [],
    handoff: null,
    error: null,
    ...overrides,
  };
}

function rawTaskResponse(task, overrides = {}) {
  return {
    id: task.id,
    kind: task.kind,
    paper_id: task.paperId,
    status: task.status,
    attempt_id: task.attemptId,
    input_sha256: task.inputSha256,
    plan_sha256: task.planSha256,
    plan: task.plan,
    approval: task.approval,
    events: task.events,
    effects: task.effects,
    handoff: task.handoff,
    error: task.error,
    ...overrides,
  };
}

function makePlugin(overrides = {}) {
  const app = {
    vault: {
      adapter: null,
      getAbstractFileByPath: () => null,
    },
    workspace: {
      getLeavesOfType: () => [],
      getLeaf: () => null,
      revealLeaf: () => {},
    },
  };
  const plugin = new RlaWorkbenchPlugin(app, { id: 'rla-workbench', version: '0.1.0' });
  plugin.session = {
    port: 1,
    token: TOKEN,
    workspaceId: 'workspace-1',
    markerPath: 'vault/RLA-Workbench.json',
    authFailed: false,
    lastSuccessAt: null,
  };
  plugin.state = 'online';
  plugin.markerOk = true;
  plugin.contentPrefix = 'vault/';
  plugin.lastSuccessAt = '2026-11-23T00:00:00Z';
  plugin.data = {
    envelope: makeEnvelope(),
    tasks: [makeTask()],
    taskWarnings: [],
  };
  Object.assign(plugin, overrides);
  return plugin;
}

function makeIntake(overrides = {}) {
  return {
    availability: 'bound',
    workspaceId: 'workspace-1',
    intakeId: 'intake-1',
    categories: ['合成分类'],
    planOperations: ['create'],
    paused: false,
    restoreState: 'none',
    inputs: {
      pdfNames: ['来源.pdf'],
      cslNames: ['书目快照.json'],
      attachmentNames: ['来源.pdf'],
      truncated: false,
    },
    records: [],
    recordsNextAfter: null,
    recordsError: null,
    selectedRecord: null,
    plans: [],
    plansTruncated: false,
    planDetails: new Map(),
    candidate: null,
    error: null,
    refreshedAt: null,
    ...overrides,
    inputs: {
      pdfNames: ['来源.pdf'],
      cslNames: ['书目快照.json'],
      attachmentNames: ['来源.pdf'],
      truncated: false,
      ...(overrides.inputs || {}),
    },
  };
}

function bindIntake(plugin, overrides = {}) {
  plugin.intake = makeIntake(overrides);
  plugin.session.intakeId = plugin.intake.intakeId;
  return plugin.intake;
}

function makeIntakeRecord(overrides = {}) {
  return {
    workspace_id: 'workspace-1',
    intake_id: 'intake-1',
    record_id: INTAKE_RECORD_ID,
    revision: 2,
    record_sha256: SHA_C,
    title: '已有合成论文',
    doi: '10.5555/same-paper',
    category: '合成分类',
    attachment_count: 1,
    version: { kind: 'published', edition: null },
    fields: { title: '已有合成论文', DOI: '10.5555/same-paper' },
    attachments: [
      {
        attachment_id: '2'.repeat(32),
        role: 'si',
        source_name: 'existing-data.xlsx',
        bytes: 17,
        sha256: SHA_B,
        package_path: 'Library/Packages/existing/r2/attachment/existing-data.xlsx',
      },
    ],
    ...overrides,
  };
}

function makeIntakePlan(operation, overrides = {}) {
  const isUpdate = operation === 'update';
  const isLink = operation === 'link-attachment';
  return {
    workspace_id: 'workspace-1',
    intake_id: 'intake-1',
    plan_id: '3'.repeat(64),
    plan_sha256: SHA_A,
    operation,
    candidate_id: isLink ? null : SHA_B,
    record_id: INTAKE_RECORD_ID,
    revision_before: 2,
    revision_after: isLink ? 3 : 3,
    category: '合成分类',
    category_before: '合成分类',
    fields_before: { title: '已有合成论文', DOI: '10.5555/same-paper' },
    fields_after: isUpdate
      ? { title: '已更新合成论文', DOI: '10.5555/same-paper' }
      : { title: '已有合成论文', DOI: '10.5555/same-paper' },
    record_sha256_before: SHA_C,
    record_sha256_after: SHA_D,
    ...(isUpdate ? {
      candidate_evidence_sha256: SHA_D,
      sources: [{
        kind: 'pdf',
        name: 'source.pdf',
        bytes: 17,
        sha256: SHA_B,
        status: 'verified',
      }],
    } : { candidate_evidence_sha256: null, sources: null }),
    ...(isLink ? {
      attachment: {
        role: 'si',
        name: 'supplement.xlsx',
        bytes: 17,
        sha256: SHA_B,
        package_path: 'Library/Packages/record/r3/attachment/supplement.xlsx',
        plan_sha256: SHA_C,
      },
    } : { attachment: null }),
    changed: true,
    no_op: null,
    changes: isUpdate
      ? [{ field: 'title', before: '已有合成论文', after: '已更新合成论文' }]
      : [],
    target: `Library/Records/${INTAKE_RECORD_ID}/r3.json`,
    backup: `Plans/Backups/${'3'.repeat(64)}`,
    status: 'planned',
    approval: null,
    execution: null,
    ...overrides,
  };
}

function intakePlanRequest(operation) {
  if (operation === 'create') {
    return {
      workspace_id: 'workspace-1',
      operation,
      candidate_id: SHA_B,
      category: '合成分类',
    };
  }
  if (operation === 'update') {
    return {
      workspace_id: 'workspace-1',
      operation,
      candidate_id: SHA_B,
      candidate_evidence_sha256: SHA_D,
      category: '合成分类',
      record_id: INTAKE_RECORD_ID,
      expected_revision: 2,
      expected_record_sha256: SHA_C,
    };
  }
  return {
    workspace_id: 'workspace-1',
    operation,
    record_id: INTAKE_RECORD_ID,
    expected_revision: 2,
    expected_record_sha256: SHA_C,
    file_name: 'supplement.xlsx',
    role: 'si',
  };
}

function normalizeIntakePlanForTest(plugin, operation, overrides = {}, bodyOverrides = {}) {
  const body = { ...intakePlanRequest(operation), ...bodyOverrides };
  const value = plugin.intakeMutationValue(
    makeIntakePlan(operation, overrides),
    operation,
    'workspace-1',
    'intake-1',
    { body },
  );
  return value;
}

function rememberPendingRun(plugin, task) {
  const path = T.buildApiPath('tasks', task.id, 'run');
  const body = { plan_sha256: task.planSha256 };
  const signature = T.actionSignature('POST', path, body);
  const key = plugin.keys.keyFor(signature);
  plugin.pendingWorkspaceId = plugin.session.workspaceId;
  plugin.pending.set(signature, {
    signature,
    key,
    path,
    body,
    action: 'run',
    label: '执行计划',
    taskId: task.id,
    workspaceId: plugin.session.workspaceId,
    createdAt: '2026-11-30T00:00:00Z',
    lastError: '网络中断，执行响应未收到。',
    attemptId: task.attemptId,
    previousAttemptId: null,
    baselineTaskIds: null,
  });
  return signature;
}

function fakeMarkerAdapter(files) {
  const map = new Map(Object.entries(files));
  return {
    async exists(filePath) {
      return map.has(filePath) || map.has(`${filePath}/`) || hasDirectory(map, filePath);
    },
    async stat(filePath) {
      if (hasDirectory(map, filePath)) return { type: 'folder' };
      if (!map.has(filePath)) return null;
      const text = map.get(filePath);
      return { type: 'file', size: Buffer.byteLength(text, 'utf8') };
    },
    async read(filePath) {
      if (!map.has(filePath)) throw new Error('missing');
      return map.get(filePath);
    },
  };
}

function hasDirectory(map, dirPath) {
  const prefix = dirPath.endsWith('/') ? dirPath : `${dirPath}/`;
  for (const key of map.keys()) {
    if (key.startsWith(prefix)) return true;
  }
  return false;
}

function markerText(workspaceId) {
  return JSON.stringify({ kind: T.MARKER_KIND, workspace_id: workspaceId });
}

async function withServer(handler, fn) {
  const server = http.createServer(handler);
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  try {
    const { port } = server.address();
    return await fn(port);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

// A tiny element tree sufficient for the view helpers used by these tests.
// It models text, classes, listeners, disabled buttons, and child traversal;
// it is not a browser DOM.
function fakeDomElement(tag = 'div', options = {}) {
  const classes = typeof options.cls === 'string' ? options.cls.split(/\s+/).filter(Boolean) : [];
  const attrs = Object.assign({}, options.attr || {});
  const node = {
    tag,
    tagName: String(tag).toUpperCase(),
    children: [],
    classes,
    attrs,
    dataset: {},
    style: {},
    rect: { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 },
    text: typeof options.text === 'string' ? options.text : '',
    title: '',
    disabled: false,
    tabIndex: 0,
    listeners: {},
    value: '',
    parent: null,
    focused: false,
    ownerDocument: null,
    classList: {
      add(...names) {
        for (const name of names) if (!classes.includes(name)) classes.push(name);
      },
      remove(...names) {
        for (const name of names) {
          let index = classes.indexOf(name);
          while (index >= 0) {
            classes.splice(index, 1);
            index = classes.indexOf(name);
          }
        }
      },
      contains(name) { return classes.includes(name); },
      toggle(name, force) {
        const shouldAdd = force === undefined ? !classes.includes(name) : !!force;
        if (shouldAdd && !classes.includes(name)) classes.push(name);
        else if (!shouldAdd) this.remove(name);
        return shouldAdd;
      },
    },
    empty() {
      const active = this.ownerDocument && this.ownerDocument.activeElement;
      if (active && this.contains(active)) {
        this.ownerDocument.activeElement = this.ownerDocument.body || null;
      }
      this.children = [];
    },
    createEl(childTag, options = {}) {
      const child = fakeDomElement(childTag, options);
      child.parent = this;
      child.ownerDocument = this.ownerDocument;
      this.children.push(child);
      return child;
    },
    createDiv(options = {}) {
      return this.createEl('div', options);
    },
    createSpan(options = {}) {
      return this.createEl('span', options);
    },
    createSvg(childTag, options = {}) {
      return this.createEl(childTag, options);
    },
    setText(value) {
      this.text = String(value);
      this.children = [];
    },
    setAttribute(name, value) {
      this.attrs[name] = String(value);
    },
    getAttribute(name) {
      return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null;
    },
    removeAttribute(name) {
      delete this.attrs[name];
    },
    addEventListener(type, listener) {
      if (!this.listeners[type]) this.listeners[type] = [];
      this.listeners[type].push(listener);
    },
    removeEventListener(type, listener) {
      if (!this.listeners[type]) return;
      this.listeners[type] = this.listeners[type].filter((item) => item !== listener);
    },
    dispatch(type, event = {}) {
      const payload = {
        key: '',
        clientX: 0,
        clientY: 0,
        relatedTarget: null,
        preventDefault() { this.defaultPrevented = true; },
        ...event,
      };
      for (const listener of [...(this.listeners[type] || [])]) listener(payload);
      return payload;
    },
    click() { this.dispatch('click'); },
    focus() {
      this.focused = true;
      if (this.ownerDocument) this.ownerDocument.activeElement = this;
    },
    contains(target) {
      if (target === this) return true;
      return this.children.some((child) => child.contains(target));
    },
    getBoundingClientRect() {
      return { ...this.rect };
    },
  };
  Object.defineProperty(node, 'className', {
    get() { return classes.join(' '); },
    set(value) {
      classes.splice(0, classes.length, ...String(value).split(/\s+/).filter(Boolean));
    },
  });
  return node;
}

function fakeDocumentFor(view) {
  const body = fakeDomElement('body');
  const documentElement = fakeDomElement('html');
  const document = { activeElement: body, body, documentElement };
  body.ownerDocument = document;
  documentElement.ownerDocument = document;
  view.contentEl.ownerDocument = document;
  return document;
}

function domTextNodes(node, out = []) {
  if (node.text) out.push(node.text);
  for (const child of node.children) domTextNodes(child, out);
  return out;
}

function domNodesByTag(node, tag, out = []) {
  if (node.tag === tag) out.push(node);
  for (const child of node.children) domNodesByTag(child, tag, out);
  return out;
}

function domNodesByClass(node, className, out = []) {
  if (node.classes.includes(className)) out.push(node);
  for (const child of node.children) domNodesByClass(child, className, out);
  return out;
}

function domNodesByAttribute(node, name, value, out = []) {
  if (node && typeof node.getAttribute === 'function' && node.getAttribute(name) === value) out.push(node);
  for (const child of node.children || []) domNodesByAttribute(child, name, value, out);
  return out;
}

/* ------------------------------------------------------------------ */
/* Manifest and static safety                                          */
/* ------------------------------------------------------------------ */

test('manifest is a desktop-only plugin compatible with Obsidian 1.15.1', () => {
  const manifest = JSON.parse(fs.readFileSync(MANIFEST_PATH, 'utf8'));
  assert.equal(manifest.id, 'rla-workbench');
  assert.equal(manifest.name, 'RLA Workbench');
  assert.equal(manifest.minAppVersion, '1.15.1');
  assert.equal(manifest.isDesktopOnly, true);
  assert.equal(typeof manifest.version, 'string');
  assert.ok(manifest.version.length > 0);
  assert.equal(manifest.author, 'RLA');
});

test('plugin source stays on the loopback-bound, read-only boundary', () => {
  const source = fs.readFileSync(MAIN_PATH, 'utf8');
  assert.match(source, /hostname: HOST/);
  assert.match(source, /agent: false/);
  assert.match(source, /family: 4/);
  assert.match(source, /method,/);
  assert.doesNotMatch(source, /requestUrl/);
  assert.doesNotMatch(source, /innerHTML|outerHTML|insertAdjacentHTML/);
  assert.doesNotMatch(source, /localStorage|sessionStorage/);
  assert.doesNotMatch(source, /saveData|loadData/);
  assert.doesNotMatch(source, /https?:\/\/(?!doi\.org\/)/);
  assert.doesNotMatch(source, /child_process|\beval\(/);
  assert.doesNotMatch(source, /adapter\.(write|append|create|modify|remove|rename|trash)/);
  assert.doesNotMatch(source, /vault\.(create|createFolder|modify|delete|rename|trash)/);
});

/* ------------------------------------------------------------------ */
/* Inputs, paths, marker                                               */
/* ------------------------------------------------------------------ */

test('port and token validation reject unsafe credentials', () => {
  assert.equal(T.validatePort(18765), 18765);
  assert.equal(T.validatePort('18765'), 18765);
  for (const bad of [0, 65536, -1, 1.5, 'abc', null, undefined]) {
    assert.throws(() => T.validatePort(bad), (error) => error.code === 'invalid_request');
  }
  assert.equal(T.validateToken(TOKEN), TOKEN);
  for (const bad of ['', 'has space', 'line\nbreak', 'tab\tchar', 42, null]) {
    assert.throws(() => T.validateToken(bad), (error) => error.code === 'invalid_request');
  }
  assert.throws(() => T.validateToken('x'.repeat(4097)), (error) => error.code === 'invalid_request');
});

test('API paths are built from encoded segments and reject traversal', () => {
  assert.equal(T.buildApiPath('tasks'), '/v1/tasks');
  assert.equal(T.buildApiPath('tasks', 'a b'), '/v1/tasks/a%20b');
  assert.throws(() => T.encodePathSegment('..'), (error) => error.code === 'invalid_request');
  assert.throws(() => T.encodePathSegment('a/b'), (error) => error.code === 'invalid_request');
  assert.throws(() => T.assertApiPath('/v1/../etc'), (error) => error.code === 'invalid_request');
  assert.throws(() => T.assertApiPath('/v1/%2e%2e/x'), (error) => error.code === 'invalid_request');
  assert.throws(() => T.assertApiPath('http://example.com'), (error) => error.code === 'invalid_request');
});

test('content paths stay inside RLA ownership directories', () => {
  assert.equal(T.normalizeVaultPath(`Generated/${BATCH_ID}/a.md`), `Generated/${BATCH_ID}/a.md`);
  assert.equal(T.normalizeVaultPath('Handwritten/p1.md'), 'Handwritten/p1.md');
  assert.equal(T.normalizeVaultPath('Assets/p1.pdf'), 'Assets/p1.pdf');
  for (const bad of [
    '../secret.md',
    'Generated/../secret.md',
    '/Generated/a.md',
    'Generated\\a.md',
    'C:/Generated/a.md',
    'Other/a.md',
    'Generated/%2e%2e/secret.md',
    'Generated//a.md',
    'Generated/a.md?x=1',
    '',
  ]) {
    assert.throws(() => T.normalizeVaultPath(bad), (error) => error.code === 'invalid_path', bad);
  }
  assert.equal(T.resolveContentPath('Generated/a.md', 'vault/'), 'vault/Generated/a.md');
  assert.equal(T.resolveContentPath('Generated/a.md', ''), 'Generated/a.md');
});

test('file navigation requires an indexed TFile with the exact path', () => {
  const app = {
    vault: {
      getAbstractFileByPath(p) {
        if (p === 'vault/Assets/ok.pdf') return new FakeTFile(p);
        if (p === 'vault/Assets/mismatch.pdf') return new FakeTFile('vault/Assets/other.pdf');
        return { path: p };
      },
    },
  };
  assert.equal(T.fileForPath(app, 'vault/Assets/ok.pdf').path, 'vault/Assets/ok.pdf');
  assert.equal(T.fileForPath(app, 'vault/Assets/mismatch.pdf'), null);
  assert.equal(T.fileForPath(app, 'vault/Assets/missing.pdf'), null);
});

test('marker inspection accepts the Vault-relative layout and rejects mismatches', async () => {
  const vaultFiles = {
    'vault/RLA-Workbench.json': markerText('workspace-1'),
    'vault/Generated/keep': '',
    'vault/Handwritten/keep': '',
    'vault/Assets/keep': '',
  };
  const inspect = await T.inspectVaultMarker(fakeMarkerAdapter(vaultFiles));
  assert.equal(inspect.workspaceId, 'workspace-1');
  assert.equal(inspect.markerPath, 'vault/RLA-Workbench.json');
  assert.equal(inspect.contentPrefix, 'vault/');
  assert.equal(inspect.hasContentLayout, true);

  const rootFiles = {
    'RLA-Workbench.json': markerText('workspace-2'),
    'Generated/keep': '',
    'Handwritten/keep': '',
    'Assets/keep': '',
  };
  const rootInspect = await T.inspectVaultMarker(fakeMarkerAdapter(rootFiles));
  assert.equal(rootInspect.contentPrefix, '');

  await assert.rejects(
    () => T.inspectVaultMarker(fakeMarkerAdapter({ 'Generated/keep': '' })),
    (error) => error.code === 'marker_missing',
  );
  await assert.rejects(
    () => T.inspectVaultMarker(fakeMarkerAdapter({
      'RLA-Workbench.json': markerText('workspace-1'),
      'vault/RLA-Workbench.json': markerText('workspace-2'),
    })),
    (error) => error.code === 'marker_conflict',
  );
  await assert.rejects(
    () => T.inspectVaultMarker(fakeMarkerAdapter({
      'vault/RLA-Workbench.json': JSON.stringify({ kind: 'other', workspace_id: 'x' }),
    })),
    (error) => error.code === 'marker_invalid',
  );
  await assert.rejects(
    () => T.inspectVaultMarker(fakeMarkerAdapter({
      'vault/RLA-Workbench.json': 'x'.repeat(64 * 1024 + 1),
    })),
    (error) => error.code === 'marker_invalid',
  );
});

/* ------------------------------------------------------------------ */
/* Snapshot and task normalization                                     */
/* ------------------------------------------------------------------ */

test('snapshot normalization binds workspace identity and never invents values', () => {
  const envelope = T.normalizeSnapshotPayload(
    {
      workspace_id: 'workspace-1',
      source_status: 'fresh',
      snapshot: {
        version: SHA_A,
        source: { sha256: SHA_A },
        counts: { papers: 1 },
        categories: [{ name: 'C', paper_ids: ['p1', 'missing'] }],
        papers: [
          {
            id: 'p1',
            title: 'T',
            authors: 'A',
            year: '2026',
            note: null,
            attachments: [{ role: 'original', path: 'Assets/p1.pdf', status: 'available' }],
          },
        ],
      },
      reading: { p1: 'deep_read', p2: 'unknown-status' },
      active_batch: BATCH_ID,
      conflicts: ['example conflict'],
    },
    'workspace-1',
  );
  assert.equal(envelope.workspaceId, 'workspace-1');
  assert.equal(envelope.snapshot.papers[0].note, null);
  assert.equal(envelope.snapshot.papers[0].attachments[0].status, 'available');
  assert.equal(envelope.reading.p1, 'deep_read');
  assert.equal(Object.prototype.hasOwnProperty.call(envelope.reading, 'p2'), false);
  assert.equal(envelope.activeBatch, BATCH_ID);
  assert.equal(envelope.activeBatchState, 'present');
  assert.ok(envelope.warnings.some((warning) => warning.includes('p2')));
  assert.ok(envelope.warnings.some((warning) => warning.includes('不存在')));

  const normalizeActiveBatch = (include, value) => {
    const raw = { workspace_id: 'workspace-1', snapshot: null };
    if (include) raw.active_batch = value;
    return T.normalizeSnapshotPayload(raw, 'workspace-1');
  };
  assert.equal(normalizeActiveBatch(true, null).activeBatchState, 'empty');
  const missingBatch = normalizeActiveBatch(false);
  assert.equal(missingBatch.activeBatchState, 'missing');
  assert.equal(missingBatch.activeBatch, null);
  assert.ok(missingBatch.warnings.some((warning) => warning.includes('active_batch')));
  for (const value of [
    {},
    '',
    'batch-1',
    'a'.repeat(31),
    'g'.repeat(32),
    'A'.repeat(32),
    'a'.repeat(33),
  ]) {
    const invalidBatch = normalizeActiveBatch(true, value);
    assert.equal(invalidBatch.activeBatchState, 'invalid', String(value));
    assert.equal(invalidBatch.activeBatch, null, String(value));
  }
  assert.equal(normalizeActiveBatch(true, BATCH_ID).activeBatchState, 'present');

  assert.throws(
    () => T.normalizeSnapshotPayload({ workspace_id: 'other', snapshot: null }, 'workspace-1'),
    (error) => error.code === 'workspace_mismatch',
  );

  const unknown = T.normalizeSnapshotPayload({
    workspace_id: 'workspace-1',
    source_status: 'mystery',
    snapshot: null,
  });
  assert.equal(unknown.sourceStatus, 'unknown');
  assert.ok(unknown.warnings.some((warning) => warning.includes('mystery')));
});

test('task normalization keeps missing values distinct from empty values', () => {
  const task = T.normalizeTask({
    id: 'task-1',
    kind: 'publish',
    status: 'awaiting_approval',
    plan_sha256: SHA_A,
    plan: { conflicts: [] },
    effects: [],
    events: [],
  });
  assert.deepEqual(task.effects, []);
  assert.deepEqual(task.events, []);
  assert.equal(task.handoff, null);
  assert.equal(task.approval, null);

  const missing = T.normalizeTask({ id: 'task-2', status: 'failed' });
  assert.equal(missing.effects, null);
  assert.equal(missing.events, null);
  assert.equal(missing.plan, null);

  assert.throws(() => T.normalizeTask({}), (error) => error.code === 'invalid_response');
});

test('task normalization keeps the newest 500 records and reports older records omitted', () => {
  const tasks = Array.from({ length: 501 }, (_, index) => rawTaskResponse(makeTask({
    id: `task-${String(index + 1).padStart(3, '0')}`,
    status: index === 500 ? 'succeeded' : 'failed',
  })));
  const normalized = T.normalizeTasksPayload({ tasks });
  assert.equal(normalized.tasks.length, 500);
  assert.equal(normalized.tasks[0].id, 'task-002');
  assert.equal(normalized.tasks.at(-1).id, 'task-501');
  assert.equal(normalized.tasks.at(-1).status, 'succeeded');
  assert.ok(normalized.warnings.some((warning) => /501 项任务.*最新 500 项/.test(warning)));

  const plugin = makePlugin({
    data: {
      envelope: makeEnvelope(),
      tasks: normalized.tasks,
      taskWarnings: normalized.warnings,
    },
  });
  const view = Object.create(pluginModule.RlaWorkbenchView.prototype);
  view.plugin = plugin;
  const root = fakeDomElement();
  view.renderTasks(root);
  assert.ok(domTextNodes(root).some((text) => /已保留最新 500 项/.test(text)));
});

test('handoff binding requires task, attempt, input, and artifact agreement', () => {
  const task = T.normalizeTask({
    id: 'task-1',
    status: 'waiting_for_acp',
    attempt_id: 'attempt-1',
    handoff: {
      task_id: 'task-1',
      attempt_id: 'attempt-1',
      input_sha256: SHA_A,
      artifact_path: 'results/task-1/attempt-1/out.md',
    },
  });
  assert.equal(T.handoffBinding(task).ok, true);
  const mismatch = T.normalizeTask({
    id: 'task-1',
    status: 'waiting_for_acp',
    attempt_id: 'attempt-1',
    handoff: {
      task_id: 'task-1',
      attempt_id: 'attempt-2',
      input_sha256: SHA_A,
      artifact_path: 'results/x',
    },
  });
  assert.equal(T.handoffBinding(mismatch).ok, false);
});

/* ------------------------------------------------------------------ */
/* Plan presentation and task controls                                 */
/* ------------------------------------------------------------------ */

test('plan helpers expose server-shaped before/after, batching, and conflicts', () => {
  const plan = {
    target: 'Generated/batch-2',
    batch_id: 'batch-2',
    previous_batch: BATCH_ID,
    source_version: SHA_A,
    changes: [
      {
        path: 'Generated/batch-2/a.md',
        before_path: `Generated/${BATCH_ID}/a.md`,
        before_sha256: SHA_B,
        after_sha256: SHA_A,
        before: 'old',
        after: 'new',
      },
    ],
    conflicts: [
      {
        path: `Generated/${BATCH_ID}/a.md`,
        area: 'generated',
        kind: 'digest_mismatch',
        expected_sha256: SHA_B,
        observed_sha256: SHA_A,
        diff: '-old\n+new',
      },
    ],
    recovery: { backup_dir: 'backups/batch-2', restore_dir: 'restores/batch-2' },
  };
  const files = T.extractPlanFiles(plan);
  assert.equal(files.length, 1);
  assert.equal(files[0].before, SHA_B);
  assert.equal(files[0].after, SHA_A);
  const conflicts = T.planConflicts(plan);
  assert.equal(conflicts.length, 1);
  assert.equal(conflicts[0].kind, 'digest_mismatch');
  assert.equal(conflicts[0].expected, SHA_B);
  assert.equal(T.planSourceVersionValue(plan), SHA_A);
  assert.equal(T.planSourceVersionValue({ snapshot_version: SHA_A }), SHA_A);
  assert.deepEqual(T.planConflicts(null), []);
  const summary = T.planSummaryText(plan);
  assert.match(summary, /目标：Generated\/batch-2/);
  assert.match(summary, /批次：batch-2/);
  assert.match(summary, /文件数：1 项/);
  assert.match(summary, /冲突：1 项/);
  assert.doesNotMatch(summary, /digest_mismatch|before_sha256|Generated\/batch-2\/a\.md/);
  const sections = T.planSections(plan);
  assert.equal(sections.some((section) => section.label === '批次'), true);
  assert.equal(
    sections.some((section) => section.value.includes('digest_mismatch')),
    false,
    'conflicts are rendered by the dedicated conflict table, not the generic dump',
  );
});

test('approval summaries follow actual publish and paper-audit plan shapes', () => {
  const publish = {
    kind: 'rla_workbench_publish_plan',
    batch_id: 'batch-2',
    source_version: SHA_A,
    previous_batch: BATCH_ID,
    previous_plan_sha256: SHA_A,
    changes: Array.from({ length: 28 }, (_, index) => {
      const path = `Generated/batch-2/file-${index + 1}.md`;
      return {
        path,
        before_path: null,
        before_sha256: null,
        after_sha256: SHA_B,
        before: null,
        after: 'generated content',
        diff: `--- /dev/null\n+++ ${path}\n@@ -0,0 +1 @@\n+generated content`,
      };
    }),
    conflicts: [],
    recovery: {
      target_dir: 'Generated/batch-2',
      backup_dir: 'backups/batch-2',
      restore_dir: 'restores/batch-2',
      baseline: [],
    },
  };
  const publishSummary = T.planSummaryText(publish);
  assert.match(publishSummary, /目标目录：Generated\/batch-2/);
  assert.match(publishSummary, /批次：batch-2/);
  assert.match(publishSummary, /文件数：28 项/);
  assert.match(publishSummary, /冲突：0 项/);
  assert.doesNotMatch(publishSummary, /目标：未提供/);

  const manualAudit = {
    kind: 'paper_audit',
    task_id: 'task-paper-1',
    attempt_id: 'attempt-1',
    paper_id: 'p01',
    snapshot_version: SHA_A,
    input_sha256: SHA_B,
    artifact_path: 'results/task-paper-1/attempt-1/paper-audit.json',
    artifact_kind: 'rla-paper-audit-v1',
  };
  const manualSummary = T.planSummaryText(manualAudit);
  assert.match(manualSummary, /论文：p01/);
  assert.match(manualSummary, /预留产物路径：results\/task-paper-1\/attempt-1\/paper-audit\.json/);
  assert.match(manualSummary, /结果模式：人工回传/);
  assert.doesNotMatch(manualSummary, /批次：|文件数：|冲突：|目标目录：/);

  const automaticSummary = T.planSummaryText({
    ...manualAudit,
    executor: 'synthetic-stdio-v1',
    result_policy: 'create-exclusive-v1',
    artifact_sha256: SHA_A,
  });
  assert.match(automaticSummary, /论文：p01/);
  assert.match(automaticSummary, /synthetic-stdio-v1/);
  assert.doesNotMatch(automaticSummary, /批次：|文件数：|冲突：|目标目录：/);

  const unknownExecutor = T.planSummaryText({ ...manualAudit, executor: 'custom-worker' });
  assert.match(unknownExecutor, /执行模式：未识别/);
  assert.doesNotMatch(unknownExecutor, /custom-worker|synthetic-stdio-v1/);
});

test('full plan data label scopes hiding to sensitive field names and preserves body text', () => {
  const root = fakeDomElement();
  const details = T.renderPlanJsonDetails(root, {
    api_token: 'test-secret-value',
    body: 'original file body text',
  });
  const summary = domNodesByTag(details, 'summary')[0];
  const pre = domNodesByTag(details, 'pre')[0];
  assert.equal(summary.text, '查看原始计划数据（按字段名隐藏敏感值，正文按服务返回显示）');
  const parsed = JSON.parse(pre.text);
  assert.equal(parsed.api_token, '[已隐藏]');
  assert.equal(parsed.body, 'original file body text');
  assert.doesNotMatch(pre.text, /test-secret-value/);
});

test('empty file diff is content-same only when both bodies verify against the same SHA-256', () => {
  const content = 'unchanged generated text\n';
  const digest = crypto.createHash('sha256').update(content, 'utf8').digest('hex');
  const unchanged = T.extractPlanFiles({ changes: [{
    path: 'Generated/batch-2/same.md',
    before_path: `Generated/${BATCH_ID}/same.md`,
    before_sha256: digest,
    after_sha256: digest,
    before: content,
    after: content,
    diff: '',
  }] })[0];
  assert.equal(T.planDiffConfidence(unchanged).unchanged, true);

  const view = Object.create(pluginModule.RlaWorkbenchView.prototype);
  const card = view.renderPlanFileCard(fakeDomElement(), unchanged, 0, null);
  assert.ok(domTextNodes(card).includes('内容相同'));
  assert.equal(domNodesByClass(card, 'rla-wb-diff-count').length, 0);

  const missingEvidence = T.extractPlanFiles({ changes: [{
    path: 'Generated/batch-2/unknown.md',
    before_path: `Generated/${BATCH_ID}/unknown.md`,
    before_sha256: SHA_A,
    after_sha256: SHA_A,
    before: 'body does not match its declared digest',
    after: null,
    diff: '',
  }] })[0];
  const confidence = T.planDiffConfidence(missingEvidence);
  assert.equal(confidence.ok, false);
  assert.match(confidence.reason, /证据不足/);
  const unknownCard = view.renderPlanFileCard(fakeDomElement(), missingEvidence, 0, null);
  assert.ok(domTextNodes(unknownCard).some((text) => text.includes('证据不足')));
  assert.equal(domTextNodes(unknownCard).includes('内容相同'), false);
});

test('raw frozen plan JSON stays complete above 20 KiB and hides credential fields', () => {
  const before = 'before-line\n'.repeat(1800);
  const after = 'after-line\n'.repeat(1800);
  const normalized = T.normalizeTask({
    id: 'task-large-plan',
    status: 'awaiting_approval',
    plan: {
      batch_id: 'batch-large',
      changes: [{
        path: 'Generated/batch-large/long.md',
        before,
        after,
        diff: `--- a/long.md\n+++ b/long.md\n${after}`,
      }],
      api_token: 'do-not-display-this-value',
    },
  });

  const result = T.formatPlanJson(normalized.plan);
  assert.equal(result.complete, true);
  assert.ok(result.bytes > 20 * 1024);
  assert.equal(Buffer.byteLength(result.text, 'utf8'), result.bytes);
  const parsed = JSON.parse(result.text);
  assert.equal(parsed.changes[0].before, before);
  assert.equal(parsed.changes[0].after, after);
  assert.equal(parsed.api_token, '[已隐藏]');
  assert.doesNotMatch(result.text, /do-not-display-this-value/);
});

test('diff header prefixes are colored as file headers only outside hunks', () => {
  const diff = [
    '--- a/example.md',
    '+++ b/example.md',
    '@@ -1 +1 @@',
    '--- heading',
    '+++ heading',
    '--- c/next.md',
    '+++ d/next.md',
  ].join('\n');
  const parsed = T.parseUnifiedDiff(diff);
  assert.equal(parsed.ok, true);
  assert.equal(parsed.additions, 1);
  assert.equal(parsed.deletions, 1);

  const root = fakeDomElement();
  T.renderUnifiedDiffLines(root, diff);
  const rendered = domNodesByClass(root, 'rla-wb-diff-line');
  assert.equal(rendered.find((line) => line.text === '--- heading').classList.contains('is-removed'), true);
  assert.equal(rendered.find((line) => line.text === '+++ heading').classList.contains('is-added'), true);
  assert.equal(rendered.find((line) => line.text === '--- c/next.md').classList.contains('is-header'), true);
  assert.equal(rendered.find((line) => line.text === '+++ d/next.md').classList.contains('is-header'), true);
});

test('mixed historical change arrays retain entries with valid paths', () => {
  const files = T.extractPlanFiles({
    changes: [
      { path: 'Generated/valid-a.md', before_sha256: SHA_A },
      { action: 'metadata-only' },
      null,
      { target: 'Generated/valid-b.md', after_sha256: SHA_B },
    ],
  });
  assert.deepEqual(files.map((file) => file.path), [
    'Generated/valid-a.md',
    'Generated/valid-b.md',
  ]);
});

test('approval confirmation stays concise, includes the full plan hash, and records approval only', async () => {
  const plugin = makePlugin();
  const files = Array.from({ length: 28 }, (_, index) => ({
    path: `Generated/batch-2/file-${index + 1}.md`,
    before_sha256: SHA_A,
    after_sha256: SHA_B,
    diff: `--- old ${index}\n+++ new ${index}`,
  }));
  const task = makeTask({
    plan: {
      target: 'Generated/batch-2',
      batch_id: 'batch-2',
      changes: files,
      conflicts: [{ path: 'Generated/batch-2/conflict.md', kind: 'digest_mismatch' }],
    },
  });
  plugin.previews.set(task.id, { planSha: task.planSha256, sourceVersion: SHA_A });
  const calls = [];
  plugin.approveTask = async (...args) => { calls.push(['approve', ...args]); };
  plugin.runTask = async (...args) => { calls.push(['run', ...args]); };
  const view = Object.create(pluginModule.RlaWorkbenchView.prototype);
  view.plugin = plugin;
  view.notice = null;
  view.render = () => {};
  let confirmation;
  view.openConfirm = (options) => { confirmation = options; };

  view.openApprove(task);
  assert.equal(calls.length, 0);
  assert.match(confirmation.details, new RegExp(`计划 SHA-256：${SHA_B}`));
  assert.match(confirmation.details, /目标：Generated\/batch-2/);
  assert.match(confirmation.details, /批次：batch-2/);
  assert.match(confirmation.details, /文件数：28 项/);
  assert.match(confirmation.details, /冲突：1 项/);
  assert.doesNotMatch(confirmation.details, /"path"|--- old|\+\+\+ new/);

  await confirmation.onConfirm();
  assert.deepEqual(calls, [['approve', task.id, task.planSha256]]);
});

test('publish approval and execution confirmations keep the full digest and separate callbacks', async () => {
  const plugin = makePlugin();
  const task = makeTask({
    plan: {
      kind: 'rla_workbench_publish_plan',
      batch_id: 'batch-2',
      source_version: SHA_A,
      changes: [{ path: 'Generated/batch-2/a.md', after_sha256: SHA_B }],
      conflicts: [],
      recovery: { target_dir: 'Generated/batch-2' },
    },
  });
  plugin.previews.set(task.id, { planSha: task.planSha256, sourceVersion: SHA_A });
  const calls = [];
  plugin.approveTask = async (...args) => { calls.push(['approve', ...args]); };
  plugin.runTask = async (...args) => { calls.push(['run', ...args]); };
  const view = Object.create(pluginModule.RlaWorkbenchView.prototype);
  view.plugin = plugin;
  view.notice = null;
  view.render = () => {};
  let confirmation;
  view.openConfirm = (options) => { confirmation = options; };

  view.openApprove(task);
  assert.equal(calls.length, 0);
  assert.match(confirmation.details, new RegExp(`计划 SHA-256：${task.planSha256}`));
  assert.match(confirmation.details, /目标目录：Generated\/batch-2/);
  await confirmation.onConfirm();
  assert.deepEqual(calls, [['approve', task.id, task.planSha256]]);

  view.openRun({ ...task, status: 'approved' });
  assert.equal(calls.length, 1);
  assert.match(confirmation.details, new RegExp(`计划 SHA-256：${task.planSha256}`));
  assert.match(confirmation.details, /目标目录：Generated\/batch-2/);
  await confirmation.onConfirm();
  assert.deepEqual(calls, [
    ['approve', task.id, task.planSha256],
    ['run', task.id, task.planSha256],
  ]);
});

test('matching plan preview shows one summary group while approval status stays warning', () => {
  const plugin = makePlugin();
  const task = makeTask({ plan: {
    target: 'Generated/batch-2',
    batch_id: 'batch-2',
    source_version: SHA_A,
    changes: [{ path: 'Generated/batch-2/a.md', before_sha256: SHA_A, after_sha256: SHA_B }],
    conflicts: [],
  } });
  plugin.data.tasks = [task];
  plugin.previews.set(task.id, { planSha: task.planSha256, sourceVersion: SHA_A });
  const view = Object.create(pluginModule.RlaWorkbenchView.prototype);
  view.plugin = plugin;
  const root = fakeDomElement();

  view.renderTask(root, { taskId: task.id });

  const planCard = domNodesByClass(root, 'rla-wb-plan-card')[0];
  const banner = domNodesByClass(planCard, 'rla-wb-preview-banner')[0];
  assert.ok(banner);
  assert.equal(banner.classList.contains('is-success'), true);
  assert.match(domTextNodes(banner).join(' '), /匹配/);
  assert.equal(domNodesByClass(planCard, 'rla-wb-plan-preview-comparison').length, 0);
  const versionGroup = domNodesByClass(planCard, 'rla-wb-plan-version-group')[0];
  assert.ok(versionGroup);
  assert.equal(domNodesByClass(versionGroup, 'rla-wb-hash-chip').length, 2);
  assert.equal(
    domNodesByClass(planCard, 'rla-wb-plan-section')
      .some((block) => domNodesByTag(block, 'h4').some((heading) => heading.text === '来源版本')),
    false,
  );
  const waiting = domNodesByClass(root, 'rla-wb-badge').find((badge) => badge.text === '等待批准');
  assert.ok(waiting);
  assert.equal(waiting.classList.contains('is-warning'), true);
  assert.equal(root.children.at(-1).classList.contains('rla-wb-task-actions-card'), true);
});

test('preview success is shown by the plan card without a duplicate notice banner', async () => {
  const plugin = makePlugin();
  let previews = 0;
  plugin.previewTask = async () => { previews += 1; };
  const view = Object.create(pluginModule.RlaWorkbenchView.prototype);
  view.plugin = plugin;
  view.notice = null;
  let pending;
  view.runAction = (fn) => {
    pending = Promise.resolve().then(fn).then((message) => {
      if (message) view.notice = { kind: 'success', text: message };
    });
    return pending;
  };
  const controls = Object.fromEntries(['preview', 'approve', 'run', 'retry', 'cancel'].map((key) => [key, {
    enabled: true,
    reason: '',
  }]));
  const root = fakeDomElement();
  view.renderTaskActions(root, makeTask(), controls);
  const preview = domNodesByTag(root, 'button').find((button) => button.text === '获取/刷新预览');
  preview.click();
  await pending;
  assert.equal(previews, 1);
  assert.equal(view.notice, null);

  const noticeRoot = fakeDomElement();
  view.notice = { kind: 'success', text: 'Other success feedback.' };
  view.renderNotice(noticeRoot);
  const wrapper = domNodesByClass(noticeRoot, 'rla-wb-notice-wrap')[0];
  assert.ok(wrapper);
  assert.equal(domNodesByClass(wrapper, 'rla-wb-banner').length, 1);
});

test('header keeps connection details private and dashboard shows readable reading and missing counts', async () => {
  const paper = makePaper({
    attachments: [
      { role: 'original', path: 'Assets/available.pdf', status: 'available', sha256: SHA_A, bytes: 1024 },
      { role: 'supplement', path: 'Assets/missing.pdf', status: 'missing', sha256: null, bytes: null },
    ],
  });
  const plugin = makePlugin();
  plugin.data.envelope.snapshot = makeSnapshot({ papers: [paper] });
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.render();

  const connection = domNodesByClass(view.contentEl, 'rla-wb-connection-details')[0];
  assert.ok(connection);
  assert.equal(domTextNodes(connection).some((value) => value.includes(TOKEN)), false);
  assert.ok(domTextNodes(connection).includes('会话令牌保留于内存'));
  assert.equal(domNodesByClass(view.contentEl, 'rla-wb-stat').length, 7);
  const stats = domNodesByClass(view.contentEl, 'rla-wb-stat');
  const readStat = stats.find((stat) => domNodesByClass(stat, 'rla-wb-stat-label')[0].text === '已确认阅读');
  const progress = domNodesByClass(readStat, 'rla-wb-stat-progress')[0];
  assert.equal(progress.attrs['aria-valuenow'], '0');
  assert.equal(progress.attrs['aria-valuemax'], '1');
  const attachmentStat = stats.find((stat) => domNodesByClass(stat, 'rla-wb-stat-label')[0].text === '可用附件');
  assert.match(domNodesByClass(attachmentStat, 'rla-wb-stat-hint')[0].text, /缺失 1/);
  await view.onClose();
});

test('category paper tables ignore the dashboard query and retain it on return', () => {
  const papers = Array.from({ length: 24 }, (_, index) => {
    const id = `p${String(index + 1).padStart(2, '0')}`;
    return makePaper({
      id,
      title: `合成论文 ${id}`,
      categories: [index < 9 ? '理论设计' : '其他'],
    });
  });
  const plugin = makePlugin();
  plugin.data.envelope.snapshot = makeSnapshot({
    papers,
    categories: [
      { name: '理论设计', paperIds: papers.slice(0, 9).map((paper) => paper.id) },
      { name: '其他', paperIds: papers.slice(9).map((paper) => paper.id) },
    ],
    counts: { papers: 24, notes: 24, attachments: 24 },
  });
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.search = 'p24';
  view.routes = [{ name: 'category', index: 0 }];
  view.render();

  let tableRows = domNodesByTag(view.contentEl, 'tbody')[0].children
    .filter((row) => domNodesByClass(row, 'rla-wb-title-button').length > 0);
  assert.equal(tableRows.length, 9);
  assert.equal(tableRows.filter((row) => row.classList.contains('is-hidden')).length, 0);

  view.routes = [{ name: 'dashboard' }];
  view.render();
  const search = domNodesByTag(view.contentEl, 'input').find((input) => input.type === 'search');
  assert.equal(search.value, 'p24');
  tableRows = domNodesByTag(view.contentEl, 'tbody')[0].children
    .filter((row) => domNodesByClass(row, 'rla-wb-title-button').length > 0);
  assert.equal(tableRows.length, 24);
  assert.equal(tableRows.filter((row) => !row.classList.contains('is-hidden')).length, 1);
  assert.equal(domNodesByClass(tableRows.find((row) => !row.classList.contains('is-hidden')), 'rla-wb-title-button')[0].text,
    '合成论文 p24');
});

test('background poll preserves paper provenance state and its summary focus without stealing modal focus', async () => {
  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter();
  plugin.getJson = async (requestPath) => {
    if (requestPath === '/v1/snapshot') return apiSnapshotBody();
    if (requestPath === '/v1/tasks') return { tasks: [] };
    throw new Error(`Unexpected path ${requestPath}`);
  };
  const leaf = {};
  const view = new pluginModule.RlaWorkbenchView(leaf, plugin);
  const document = fakeDocumentFor(view);
  const leaves = [{ view }];
  plugin.app.workspace.getLeavesOfType = () => leaves;
  view.routes = [{ name: 'paper', paperId: 'p1' }];
  view.render();

  let provenance = domNodesByClass(view.contentEl, 'rla-wb-provenance')[0];
  provenance.open = true;
  const summary = domNodesByTag(provenance, 'summary')[0];
  summary.focus();
  assert.equal(document.activeElement, summary);

  await plugin.poll();
  provenance = domNodesByClass(view.contentEl, 'rla-wb-provenance')[0];
  const restoredSummary = domNodesByTag(provenance, 'summary')[0];
  assert.equal(provenance.open, true);
  assert.equal(document.activeElement, restoredSummary);

  const provenanceCopy = domNodesByClass(provenance, 'rla-wb-hash-chip')[0];
  assert.equal(provenanceCopy.attrs['data-review-paper-control'], 'source-export-sha256');
  provenanceCopy.focus();
  await plugin.poll();
  provenance = domNodesByClass(view.contentEl, 'rla-wb-provenance')[0];
  const restoredCopy = domNodesByClass(provenance, 'rla-wb-hash-chip')
    .find((button) => button.attrs['data-review-paper-control'] === 'source-export-sha256');
  assert.equal(provenance.open, true);
  assert.ok(restoredCopy);
  assert.equal(document.activeElement, restoredCopy, 'poll should restore focus to the same provenance copy control');

  const modal = fakeDomElement('div');
  modal.ownerDocument = document;
  document.activeElement = modal;
  await plugin.poll();
  provenance = domNodesByClass(view.contentEl, 'rla-wb-provenance')[0];
  assert.equal(document.activeElement, modal, 'a poll must not take focus from an open modal');

  document.activeElement = domNodesByTag(provenance, 'summary')[0];
  view.routes = [{ name: 'dashboard' }];
  view.render();
  assert.equal(document.activeElement, document.body, 'route changes must not restore Paper focus');
});

test('hash chip shows the short code and local success or failure feedback', () => {
  const successRoot = fakeDomElement();
  const copied = [];
  const chip = T.createHashChip(successRoot, SHA_A, (value) => copied.push(value));
  assert.equal(chip.text, 'aaaaaaaa…aaaa');
  assert.equal(chip.attrs['data-full'], SHA_A);
  assert.equal(chip.title, SHA_A);
  chip.click();
  assert.deepEqual(copied, [SHA_A]);
  assert.equal(successRoot.children[1].text, '已复制');
  assert.equal(successRoot.children[1].classList.contains('is-success'), true);

  const failureRoot = fakeDomElement();
  const failureChip = T.createHashChip(failureRoot, SHA_B, () => { throw new Error('isolated failure'); });
  const originalError = console.error;
  console.error = () => {};
  try {
    failureChip.click();
  } finally {
    console.error = originalError;
  }
  assert.equal(failureRoot.children[1].text, '复制失败');
  assert.equal(failureRoot.children[1].classList.contains('is-error'), true);
});

test('empty workbench state uses an inline SVG and task timeline keeps warning state visible', () => {
  const emptyView = Object.create(pluginModule.RlaWorkbenchView.prototype);
  emptyView.plugin = makePlugin({ data: null });
  const emptyRoot = fakeDomElement();
  emptyView.renderDashboard(emptyRoot);
  assert.equal(domNodesByClass(emptyRoot, 'rla-wb-empty').length, 1);
  assert.equal(domNodesByTag(emptyRoot, 'svg').length, 1);

  const task = makeTask({ events: [{ type: 'created', at: '2026-11-29T00:00:00Z' }] });
  const plugin = makePlugin();
  plugin.data.tasks = [task];
  const taskView = Object.create(pluginModule.RlaWorkbenchView.prototype);
  taskView.plugin = plugin;
  taskView.routes = [];
  const tasksRoot = fakeDomElement();
  taskView.renderTasks(tasksRoot);
  const item = domNodesByClass(tasksRoot, 'rla-wb-timeline-item')[0];
  assert.ok(item);
  assert.equal(item.dataset.tone, 'warning');
  assert.equal(domNodesByClass(item, 'rla-wb-badge').some((badge) => badge.classList.contains('is-warning')), true);
  const time = domNodesByTag(item, 'time')[0];
  assert.equal(time.attrs.datetime, '2026-11-29T00:00:00Z');
  assert.ok(time.text.length > 0);
});

test('publish creation treats an active batch as the normal next baseline', () => {
  const withActiveBatch = T.computeCreateControls(
    { online: true, busy: false, hasSnapshot: true, activeBatch: BATCH_ID },
    null,
  );
  assert.equal(withActiveBatch.publish.enabled, true);
  assert.equal(withActiveBatch.publish.reason, '');

  const firstBatch = T.computeCreateControls(
    { online: true, busy: false, hasSnapshot: true, activeBatch: null },
    null,
  );
  assert.equal(firstBatch.publish.enabled, true);

  const noSnapshot = T.computeCreateControls(
    { online: true, busy: false, hasSnapshot: false, activeBatch: BATCH_ID },
    null,
  );
  assert.equal(noSnapshot.publish.enabled, false);
  assert.match(noSnapshot.publish.reason, /来源不可用/);

  const offline = T.computeCreateControls(
    { online: false, busy: false, hasSnapshot: true, activeBatch: null },
    null,
  );
  assert.equal(offline.publish.enabled, false);
  assert.match(offline.publish.reason, /连接已断开/);
});

test('task controls require fresh source, current preview, and a conflict-free plan', () => {
  const context = {
    online: true,
    busy: false,
    screenFresh: true,
    preview: { planSha: SHA_B, sourceVersion: SHA_A },
  };
  const task = makeTask({ status: 'approved', planSha256: SHA_B });
  const ok = T.computeTaskControls(task, context);
  assert.equal(ok.preview.enabled, true);
  assert.equal(ok.run.enabled, true);
  assert.equal(ok.approve.enabled, false);

  const conflicted = makeTask({
    status: 'approved',
    planSha256: SHA_B,
    plan: { ...task.plan, conflicts: [{ path: 'Generated/x', kind: 'target_exists' }] },
  });
  const blocked = T.computeTaskControls(conflicted, context);
  assert.equal(blocked.run.enabled, false);
  assert.match(blocked.run.reason, /冲突/);

  const awaiting = makeTask({ status: 'awaiting_approval', planSha256: SHA_B });
  assert.equal(T.computeTaskControls(awaiting, context).approve.enabled, true);
  const awaitingConflict = makeTask({
    status: 'awaiting_approval',
    planSha256: SHA_B,
    plan: { ...task.plan, conflicts: [{ path: 'Generated/x', kind: 'target_exists' }] },
  });
  assert.equal(T.computeTaskControls(awaitingConflict, context).approve.enabled, false);

  const noPreview = T.computeTaskControls(task, { ...context, preview: null });
  assert.equal(noPreview.run.enabled, false);
  assert.match(noPreview.run.reason, /预览/);

  const stale = T.computeTaskControls(task, { ...context, screenFresh: false });
  assert.equal(stale.run.enabled, false);
  assert.match(stale.run.reason, /来源/);

  const running = T.computeTaskControls(makeTask({ status: 'running' }), context);
  assert.equal(running.preview.enabled, false);
  assert.match(running.preview.reason, /任务状态/);

  const needsReview = T.computeTaskControls(makeTask({ status: 'needs_review' }), context);
  assert.equal(needsReview.preview.enabled, true);
  assert.equal(needsReview.approve.enabled, false);
});

test('retry controls match every status the service accepts', () => {
  assert.deepEqual(
    [...T.RETRYABLE_TASK_STATUSES].slice().sort(),
    ['cancelled', 'failed', 'needs_review', 'partial', 'waiting_for_acp'],
  );
  const context = { online: true, busy: false, screenFresh: true, preview: null };
  for (const status of ['failed', 'partial', 'needs_review', 'cancelled', 'waiting_for_acp']) {
    const controls = T.computeTaskControls(makeTask({ status }), context);
    assert.equal(controls.retry.enabled, true, status);
    assert.equal(controls.retry.reason, '', status);
  }
  for (const status of ['awaiting_approval', 'approved', 'running', 'succeeded']) {
    const controls = T.computeTaskControls(makeTask({ status }), context);
    assert.equal(controls.retry.enabled, false, status);
    assert.match(controls.retry.reason, /任务状态/, status);
  }
  const offline = T.computeTaskControls(makeTask({ status: 'cancelled' }), {
    ...context,
    online: false,
  });
  assert.equal(offline.retry.enabled, false);
  assert.match(offline.retry.reason, /连接已断开/);
});

test('an enabled retry shows the existing confirmation for a newly retryable status', () => {
  const { RlaWorkbenchView } = pluginModule;
  const view = Object.create(RlaWorkbenchView.prototype);
  view.plugin = makePlugin();
  const opened = [];
  view.openConfirm = (options) => opened.push(options);
  view.openRetry(makeTask({ status: 'cancelled' }));
  assert.equal(opened.length, 1);
  assert.equal(opened[0].title, '重试任务');
  assert.equal(opened[0].confirmText, '请求重试');
  assert.match(opened[0].message, /新的尝试/);
  assert.equal(typeof opened[0].onConfirm, 'function');
});

test('reading controls keep user confirmation separate from task state', () => {
  const context = { online: true, busy: false };
  const fresh = T.computeReadingControls('p1', null, context);
  assert.equal(fresh.read.enabled, true);
  assert.equal(fresh.deepRead.enabled, true);
  const read = T.computeReadingControls('p1', 'read', context);
  assert.equal(read.read.enabled, false);
  assert.equal(read.deepRead.enabled, true);
  const deep = T.computeReadingControls('p1', 'deep_read', context);
  assert.equal(deep.read.enabled, false);
  assert.equal(deep.deepRead.enabled, false);
  const offline = T.computeReadingControls('p1', null, { online: false, busy: false });
  assert.equal(offline.read.enabled, false);
});

/* ------------------------------------------------------------------ */
/* Loopback HTTP client                                                */
/* ------------------------------------------------------------------ */

test('HTTP client sends bearer auth, idempotency key, and bounded JSON', async () => {
  let captured = null;
  await withServer((request, response) => {
    const chunks = [];
    request.on('data', (chunk) => chunks.push(chunk));
    request.on('end', () => {
      captured = {
        method: request.method,
        url: request.url,
        authHeader: request.headers['authorization'],
        contentType: request.headers['content-type'],
        idempotencyKey: request.headers['idempotency-key'],
        body: Buffer.concat(chunks).toString('utf8'),
      };
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify({ ok: true }));
    });
  }, async (port) => {
    const result = await T.httpRequest({
      port,
      token: TOKEN,
      method: 'POST',
      path: '/v1/tasks/task-1/preview',
      body: {},
      idempotencyKey: 'key-0123456789',
    });
    assert.deepEqual(result.body, { ok: true });
  });
  assert.equal(captured.method, 'POST');
  assert.equal(captured.url, '/v1/tasks/task-1/preview');
  assert.equal(captured.authHeader, `Bearer ${TOKEN}`);
  assert.equal(captured.contentType, 'application/json');
  assert.equal(captured.idempotencyKey, 'key-0123456789');
  assert.equal(captured.body, '{}');
});

test('HTTP client rejects redirects, oversized responses, and HTTP errors', async () => {
  await withServer((request, response) => {
    response.writeHead(302, { Location: 'http://example.com/' });
    response.end();
  }, async (port) => {
    await assert.rejects(
      () => T.httpRequest({ port, token: TOKEN, method: 'GET', path: '/v1/snapshot' }),
      (error) => error.code === 'redirect',
    );
  });

  await withServer((request, response) => {
    response.writeHead(200, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({ data: 'x'.repeat(4096) }));
  }, async (port) => {
    await assert.rejects(
      () => T.httpRequest({
        port,
        token: TOKEN,
        method: 'GET',
        path: '/v1/snapshot',
        maxBytes: 1024,
      }),
      (error) => error.code === 'response_too_large',
    );
  });

  await withServer((request, response) => {
    response.writeHead(401, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({ error: 'unauthorized' }));
  }, async (port) => {
    await assert.rejects(
      () => T.httpRequest({ port, token: TOKEN, method: 'GET', path: '/v1/snapshot' }),
      (error) => {
        assert.equal(error.code, 'unauthorized');
        assert.match(error.message, /unauthorized/);
        assert.doesNotMatch(error.message, new RegExp(TOKEN));
        return true;
      },
    );
  });

  await withServer((request, response) => {
    response.writeHead(200, { 'Content-Type': 'application/json' });
    response.end('not-json');
  }, async (port) => {
    await assert.rejects(
      () => T.httpRequest({ port, token: TOKEN, method: 'GET', path: '/v1/snapshot' }),
      (error) => error.code === 'invalid_json',
    );
  });
});

test('HTTP client enforces a timeout without exposing the token', async () => {
  await withServer((request, response) => {
    // Intentionally never finish the response.
    request.on('close', () => {});
  }, async (port) => {
    await assert.rejects(
      () => T.httpRequest({
        port,
        token: TOKEN,
        method: 'GET',
        path: '/v1/snapshot',
        timeoutMs: 150,
      }),
      (error) => {
        assert.equal(error.code, 'timeout');
        assert.doesNotMatch(error.message, new RegExp(TOKEN));
        return true;
      },
    );
  });
});

test('postJson forwards an explicit timeout budget and keeps the key on timeout', async () => {
  await withServer((request, response) => {
    // Intentionally never finish the response.
    request.on('close', () => {});
  }, async (port) => {
    const plugin = makePlugin();
    plugin.session.port = port;
    const requestPath = '/v1/tasks/task-1/run';
    const requestBody = { plan_sha256: SHA_B };
    const signature = T.actionSignature('POST', requestPath, requestBody);
    const started = Date.now();
    await assert.rejects(
      () => plugin.postJson(requestPath, requestBody, { timeoutMs: 150 }),
      (error) => {
        assert.equal(error.code, 'timeout');
        assert.doesNotMatch(error.message, new RegExp(TOKEN));
        return true;
      },
    );
    assert.ok(Date.now() - started < 5000);
    // A lost response is recoverable, so the original key must survive.
    assert.equal(plugin.keys.has(signature), true);
  });
});

test('idempotency keys are stable until an outcome settles', () => {
  let counter = 0;
  const ring = new T.KeyRing(() => `key-${++counter}-0123456789`);
  const signature = 'POST /v1/tasks {}';
  const first = ring.keyFor(signature);
  assert.equal(ring.keyFor(signature), first);
  assert.equal(ring.size, 1);
  assert.equal(ring.has(signature), true);
  assert.equal(ring.has('POST /v1/other {}'), false);
  ring.settle(signature, true);
  assert.equal(ring.size, 0);
  assert.equal(ring.has(signature), false);
  assert.notEqual(ring.keyFor(signature), first);

  assert.equal(T.shouldRetainKeyAfterError(new T.WorkbenchError('network', 'x')), true);
  assert.equal(T.shouldRetainKeyAfterError(new T.WorkbenchError('http_error', 'x', { status: 409 })), false);
  assert.equal(T.shouldRetainKeyAfterError(new T.WorkbenchError('http_error', 'x', { status: 503 })), true);
  assert.equal(T.shouldRetainKeyAfterError(new T.WorkbenchError('unauthorized', 'x', { status: 401 })), false);
  // The service is still working under this key; only the identical request
  // can recover its recorded outcome.
  assert.equal(T.shouldRetainKeyAfterError(new T.WorkbenchError('http_error', 'x', {
    status: 409,
    serverCode: 'idempotency_in_progress',
  })), true);
  assert.equal(T.shouldRetainKeyAfterError(new T.WorkbenchError('http_error', 'x', {
    status: 409,
    serverCode: 'idempotency_conflict',
  })), false);
  assert.equal(T.shouldRetainKeyAfterError(new T.WorkbenchError('http_error', 'x', {
    status: 409,
    serverCode: 'attempt_superseded',
  })), false);
});

test('a 409 idempotency_in_progress receipt blocks ordinary resend until explicit replay', async () => {
  const seen = [];
  const approved = makeTask({
    status: 'approved',
    approval: { plan_sha256: SHA_B, input_sha256: SHA_A },
    events: [{
      type: 'approved',
      at: '2026-11-23T00:00:00Z',
      details: { type: 'approved', attempt_id: 'attempt-1', plan_sha256: SHA_B },
    }],
  });
  await withServer((request, response) => {
    if (request.method === 'GET' && request.url === '/v1/tasks/task-1') {
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify(rawTaskResponse(approved)));
      return;
    }
    let body = '';
    request.on('data', (chunk) => { body += chunk; });
    request.on('end', () => {
      seen.push({
        method: request.method,
        url: request.url,
        key: request.headers['idempotency-key'],
        body,
      });
      if (seen.length === 1) {
        response.writeHead(409, { 'Content-Type': 'application/json' });
        response.end(JSON.stringify({ error: 'idempotency_in_progress' }));
        return;
      }
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify(rawTaskResponse(approved)));
    });
  }, async (port) => {
    const plugin = makePlugin();
    plugin.session.port = port;
    const requestPath = '/v1/tasks/task-1/approve';
    const requestBody = { plan_sha256: SHA_B };
    const signature = T.actionSignature('POST', requestPath, requestBody);

    await assert.rejects(
      () => plugin.postJson(requestPath, requestBody),
      (error) => {
        assert.equal(error.code, 'http_error');
        assert.equal(error.status, 409);
        assert.equal(error.serverCode, 'idempotency_in_progress');
        assert.match(error.message, /idempotency_in_progress/);
        return true;
      },
    );
    assert.equal(seen.length, 1);
    assert.equal(plugin.keys.has(signature), true);
    const record = plugin.pending.get(signature);
    assert.equal(record.key, seen[0].key);

    // The ordinary send path must not resend the request or rotate the key.
    await assert.rejects(
      () => plugin.postJson(requestPath, requestBody),
      (error) => error.code === 'pending_receipt',
    );
    assert.equal(seen.length, 1);
    assert.equal(plugin.pending.get(signature).key, record.key);
    assert.equal(plugin.keys.has(signature), true);

    // Only the confirmed, dedicated replay sends the same key and bytes.
    const result = await plugin.replayPendingReceipt(signature);
    assert.equal(result.task.status, 'approved');
    assert.equal(seen.length, 2);
    assert.equal(seen[1].key, seen[0].key);
    assert.equal(seen[1].body, JSON.stringify(requestBody));
    assert.equal(plugin.pending.size, 0);
    assert.equal(plugin.keys.has(signature), false);
  });
});

/* ------------------------------------------------------------------ */
/* Connection against a loopback fixture                               */
/* ------------------------------------------------------------------ */

function apiSnapshotBody(workspaceId = 'workspace-1') {
  return {
    workspace_id: workspaceId,
    source_status: 'fresh',
    refreshed_at: '2026-11-23T00:00:00Z',
    attempted_at: '2026-11-23T00:00:00Z',
    error: null,
    snapshot: {
      version: SHA_A,
      source: { sha256: SHA_A, manifest_sha256: SHA_B, label: '合成源' },
      counts: { papers: 1, notes: 1, attachments: 1 },
      categories: [{ name: '合成分类', paper_ids: ['p1'] }],
      papers: [
        {
          id: 'p1',
          title: '合成论文',
          authors: 'RLA 合成作者',
          year: '2026',
          doi: null,
          citation_key: null,
          type: null,
          categories: ['合成分类'],
          note: { path: 'Handwritten/p1.md', status: 'available', sha256: SHA_B },
          attachments: [
            {
              role: 'original',
              path: 'Assets/p1.pdf',
              status: 'available',
              sha256: SHA_A,
              bytes: 1024,
            },
          ],
          provenance: { export_sha256: SHA_A, index: 0 },
          partial: false,
        },
      ],
    },
    reading: {},
    active_batch: BATCH_ID,
    conflicts: [],
  };
}

function rootLayoutAdapter(workspaceId = 'workspace-1') {
  return fakeMarkerAdapter({
    'RLA-Workbench.json': markerText(workspaceId),
    'Generated/keep': '',
    'Handwritten/keep': '',
    'Assets/keep': '',
  });
}

test('P2 scan availability updates on file, DOI, CSL, and index user events without replacing focused inputs', () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { restoreState: 'complete' });
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  const document = fakeDocumentFor(view);
  view.renderIntakeForm(view.contentEl, intake);

  const control = (name) => domNodesByAttribute(view.contentEl, 'data-intake-control', name)[0];
  const scan = control('scan');
  const pdf = control('rla-wb-intake-pdf');
  const doi = control('rla-wb-intake-doi');
  const csl = control('rla-wb-intake-csl');
  const index = control('rla-wb-intake-index');
  assert.ok(scan && pdf && doi && csl && index);
  assert.equal(scan.disabled, true, 'an empty source draft starts disabled');
  assert.equal(index.disabled, true, 'the CSL index is disabled until a CSL file is selected');
  assert.match(scan.getAttribute('aria-label'), /选择一个当前 Inbox PDF/);

  pdf.value = '来源.pdf';
  pdf.dispatch('change');
  assert.equal(scan.disabled, false, 'selecting an Inbox PDF immediately enables scanning');
  assert.equal(view.intakeDraft.pdfName, '来源.pdf');

  doi.focus();
  doi.value = '10.5555/example';
  doi.dispatch('input');
  assert.equal(scan.disabled, true, 'PDF plus DOI is rejected immediately');
  assert.match(scan.title, /请选择一个当前 Inbox PDF/);
  assert.equal(document.activeElement, doi, 'updating availability does not steal focus');

  doi.value = '';
  doi.dispatch('change');
  assert.equal(scan.disabled, false, 'clearing DOI restores the selected PDF source');
  pdf.value = '';
  pdf.dispatch('input');
  doi.value = '10.5555/example';
  doi.dispatch('input');
  assert.equal(scan.disabled, false, 'a DOI can replace the PDF source');

  csl.value = '书目快照.json';
  csl.dispatch('change');
  assert.equal(index.disabled, false, 'selecting a CSL file enables its index input');
  assert.equal(scan.disabled, true, 'CSL selection requires a zero-based index');
  assert.match(scan.getAttribute('aria-label'), /CSL 文件和非负零基索引/);
  index.focus();
  index.value = '0';
  index.dispatch('input');
  assert.equal(scan.disabled, false, 'a valid CSL filename and index restore scanning');
  assert.equal(document.activeElement, index, 'index validation leaves keyboard focus in place');
  index.value = '0.5';
  index.dispatch('change');
  assert.equal(scan.disabled, true, 'fractional CSL indices stay blocked');

  csl.focus();
  csl.value = '';
  csl.dispatch('change');
  assert.equal(view.intakeDraft.cslName, '');
  assert.equal(view.intakeDraft.index, '', 'cancelling CSL clears the saved zero-based index');
  assert.equal(index.value, '', 'cancelling CSL clears the visible index');
  assert.equal(index.disabled, true, 'the index cannot be edited without a selected CSL file');
  assert.equal(scan.disabled, false, 'a DOI scan no longer carries an unpaired CSL index');
  assert.equal(document.activeElement, csl, 'cancelling CSL preserves keyboard focus');

  csl.value = '书目快照.json';
  csl.dispatch('change');
  assert.equal(index.disabled, false, 'reselecting CSL makes the index editable again');
  assert.equal(index.value, '', 'reselecting CSL requires a fresh index');
  assert.equal(scan.disabled, true, 'CSL cannot be submitted until a new valid index is entered');
  index.value = '0';
  index.dispatch('input');
  assert.equal(scan.disabled, false);

  const emptyPlugin = makePlugin();
  const emptyIntake = bindIntake(emptyPlugin, {
    categories: [],
    inputs: { pdfNames: [], cslNames: [] },
  });
  const emptyView = new pluginModule.RlaWorkbenchView({}, emptyPlugin);
  emptyView.renderIntakeForm(emptyView.contentEl, emptyIntake);
  const emptyControl = (name) => domNodesByAttribute(emptyView.contentEl, 'data-intake-control', name)[0];
  assert.equal(emptyControl('rla-wb-intake-pdf').disabled, true);
  assert.equal(emptyControl('rla-wb-intake-csl').disabled, true);
  emptyControl('rla-wb-intake-doi').value = '10.5555/doi-only';
  emptyControl('rla-wb-intake-doi').dispatch('input');
  assert.equal(emptyControl('scan').disabled, false, 'an empty Inbox still permits an explicit DOI scan');

  const emptyCandidate = {
    candidateId: SHA_A,
    status: 'ready',
    fields: { title: '合成论文' },
    fieldDifferences: [],
    duplicateCandidates: [],
    categoryCandidates: [],
    reviewReasons: [],
    blockingReasons: [],
    sources: [],
    canFreeze: true,
  };
  emptyView.renderIntakeCandidate(emptyView.contentEl, emptyIntake, emptyCandidate);
  assert.equal(
    domNodesByAttribute(emptyView.contentEl, 'data-intake-control', 'create-plan')[0].disabled,
    true,
    'an empty category list cannot create an actionable freeze plan',
  );
});

test('P2 duplicate candidates remain review evidence when the server allows freezing', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { restoreState: 'complete' });
  const candidate = {
    candidateId: SHA_A,
    status: 'needs_review',
    fields: { title: '合成论文' },
    fieldDifferences: [],
    duplicateCandidates: [{ record_id: 'record-similar', reason: 'similar_title' }],
    categoryCandidates: [],
    reviewReasons: ['请核对相似记录'],
    blockingReasons: [],
    sources: [],
    canFreeze: true,
  };
  intake.candidate = candidate;
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.renderIntakeCandidate(view.contentEl, intake, candidate);
  const create = domNodesByAttribute(view.contentEl, 'data-intake-control', 'create-plan')[0];
  assert.ok(create, 'duplicate evidence alone does not suppress the server-approved freeze action');
  assert.equal(create.disabled, false);
  assert.ok(domTextNodes(view.contentEl).some((text) => text.includes('重复与版本候选是人工复核证据')));

  let posted = null;
  plugin.postIntakeJson = async (...args) => { posted = args; return { planId: 'plan-1' }; };
  await plugin.createIntakePlan(candidate.candidateId, '合成分类');
  assert.equal(posted[1].operation, 'create');
  assert.equal(posted[1].candidate_id, candidate.candidateId);
  assert.equal(posted[1].category, '合成分类');

  const hardDuplicate = { ...candidate, status: 'duplicate', canFreeze: true };
  const duplicateView = new pluginModule.RlaWorkbenchView({}, plugin);
  duplicateView.renderIntakeCandidate(duplicateView.contentEl, intake, hardDuplicate);
  assert.equal(
    domNodesByAttribute(duplicateView.contentEl, 'data-intake-control', 'create-plan').length,
    0,
    'a server-marked duplicate state has no freeze action',
  );
});

test('P2 writes allow completed recovery and block pause, active restore, unknown state, and busy state', () => {
  const cases = [
    { paused: false, restoreState: 'none', allowed: true },
    { paused: false, restoreState: 'complete', allowed: true },
    { paused: true, restoreState: 'complete', allowed: false },
    { paused: false, restoreState: 'staged', allowed: false },
    { paused: false, restoreState: 'in_progress', allowed: false },
    { paused: false, restoreState: 'partial', allowed: false },
    { paused: false, restoreState: 'unexpected', allowed: false },
  ];
  for (const state of cases) {
    const plugin = makePlugin();
    const intake = bindIntake(plugin, state);
    const candidate = {
      candidateId: SHA_A,
      status: 'ready',
      fields: { title: '合成论文' },
      fieldDifferences: [],
      duplicateCandidates: [],
      categoryCandidates: [],
      reviewReasons: [],
      blockingReasons: [],
      sources: [],
      canFreeze: true,
    };
    const view = new pluginModule.RlaWorkbenchView({}, plugin);
    view.renderIntakeCandidate(view.contentEl, intake, candidate);
    const create = domNodesByAttribute(view.contentEl, 'data-intake-control', 'create-plan')[0];
    assert.ok(create, 'the state explanation remains visible');
    assert.equal(create.disabled, !state.allowed, `write gate for ${state.paused}/${state.restoreState}`);
  }

  const busyPlugin = makePlugin({ busy: 1 });
  const busyIntake = bindIntake(busyPlugin, { restoreState: 'none' });
  const busyCandidate = {
    candidateId: SHA_A,
    status: 'ready',
    fields: { title: '合成论文' },
    fieldDifferences: [],
    duplicateCandidates: [],
    categoryCandidates: [],
    reviewReasons: [],
    blockingReasons: [],
    sources: [],
    canFreeze: true,
  };
  const busyView = new pluginModule.RlaWorkbenchView({}, busyPlugin);
  busyView.renderIntakeCandidate(busyView.contentEl, busyIntake, busyCandidate);
  assert.equal(domNodesByAttribute(busyView.contentEl, 'data-intake-control', 'create-plan')[0].disabled, true);
});

test('P2 update and attachment controls bind to a read-back record and filter Inbox files by role', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, {
    planOperations: ['create', 'update', 'link-attachment'],
    inputs: {
      pdfNames: ['source.pdf'],
      cslNames: [],
      attachmentNames: ['source.pdf', 'supplement.xlsx', 'notes.txt'],
    },
  });
  const row = makeIntakeRecord({ attachments: undefined });
  const { attachments: ignoredAttachments, fields: ignoredFields, ...recordRow } = row;
  plugin.intakeGetJson = async (path) => {
    if (path === '/v1/intake/intake-1/records') {
      return {
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        records: [recordRow],
        next_after: null,
      };
    }
    if (path === `/v1/intake/intake-1/records/${INTAKE_RECORD_ID}`) {
      return makeIntakeRecord();
    }
    throw new Error(`Unexpected intake GET ${path}`);
  };
  await plugin.readIntakeRecordsPageInternal(plugin.session, intake.intakeId);
  assert.equal(plugin.intake.records[0].version.kind, 'published');
  assert.equal(plugin.intake.records[0].attachmentCount, 1);
  await plugin.selectIntakeRecord(INTAKE_RECORD_ID);
  assert.equal(plugin.intake.selectedRecord.detail.displayComplete, true);
  assert.equal(plugin.intake.selectedRecord.detail.attachments[0].package_path,
    'Library/Packages/existing/r2/attachment/existing-data.xlsx');

  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.renderIntakeRecordSelection(view.contentEl, plugin.intake);
  const control = (name) => domNodesByAttribute(view.contentEl, 'data-intake-control', name)[0];
  const recordSelect = control('record');
  const roleSelect = control('attachment-role');
  const fileSelect = control('attachment-file');
  const linkButton = control('link-attachment-plan');
  assert.ok(recordSelect && roleSelect && fileSelect && linkButton);
  assert.equal(recordSelect.value, INTAKE_RECORD_ID);
  assert.equal(control('records-refresh').disabled, false);
  assert.equal(control('record-refresh').disabled, false);
  assert.deepEqual(fileSelect.children.map((option) => option.value), ['', 'source.pdf']);
  assert.equal(linkButton.disabled, true, 'a role needs an explicitly selected file');
  roleSelect.value = 'si';
  roleSelect.dispatch('change');
  assert.deepEqual(fileSelect.children.map((option) => option.value), [
    '', 'source.pdf', 'supplement.xlsx', 'notes.txt',
  ]);
  fileSelect.value = 'supplement.xlsx';
  fileSelect.dispatch('change');
  assert.equal(linkButton.disabled, false, 'SI accepts a current non-PDF Inbox file');

  let posted = null;
  plugin.postIntakeJson = async (...args) => { posted = args; return null; };
  await plugin.linkIntakeAttachmentPlan(INTAKE_RECORD_ID, 'supplement.xlsx', 'si');
  assert.equal(posted[1].operation, 'link-attachment');
  assert.equal(posted[1].record_id, INTAKE_RECORD_ID);
  assert.equal(posted[1].expected_revision, 2);
  assert.equal(posted[1].expected_record_sha256, SHA_C);
  assert.equal(posted[1].file_name, 'supplement.xlsx');
  assert.equal(posted[1].role, 'si');

  const candidate = plugin.intakeMutationValue({
    workspace_id: 'workspace-1',
    intake_id: 'intake-1',
    candidate_id: SHA_B,
    status: 'needs_review',
    fields: { title: '候选同 DOI 修订', DOI: '10.5555/same-paper' },
    field_differences: [],
    duplicate_candidates: [],
    category_candidates: [{ name: '合成分类' }],
    review_reasons: [],
    blocking_reasons: ['duplicate_conflict'],
    review_projection: {
      status: 'needs_review',
      duplicate_candidates: [{ record_id: INTAKE_RECORD_ID, reason: 'same_doi' }],
      category_candidates: [],
      review_reasons: ['与所选当前记录 DOI 一致'],
      blocking_reasons: ['duplicate_conflict'],
    },
    update_blocking_reasons: [],
    sources: [{ kind: 'pdf', name: 'source.pdf', bytes: 17, sha256: SHA_B, status: 'verified' }],
    can_freeze: false,
    can_update: true,
    candidate_evidence_sha256: SHA_D,
  }, 'scan', 'workspace-1', 'intake-1', {
    body: { workspace_id: 'workspace-1', pdf_name: 'source.pdf' },
  });
  assert.equal(candidate.canUpdate, true);
  assert.equal(candidate.candidateEvidenceSha256, SHA_D);
  assert.deepEqual(candidate.duplicateCandidates, []);
  assert.equal(candidate.categoryCandidates[0].name, '合成分类');
  assert.equal(candidate.reviewProjection.duplicateCandidates[0].record_id, INTAKE_RECORD_ID);
  plugin.intake.candidate = candidate;
  view.contentEl.empty();
  view.renderIntakeCandidate(view.contentEl, plugin.intake, candidate);
  assert.ok(domTextNodes(view.contentEl).some((text) =>
    text.includes('本次复扫复核线索（不属于已准入候选摘要）')));
  const updateButton = control('update-plan');
  assert.ok(control('update-category') && updateButton);
  assert.equal(updateButton.disabled, false,
    'the server-admitted same-DOI candidate remains available for the selected target');
  assert.ok(domNodesByAttribute(view.contentEl, 'data-intake-control', 'create-plan').length === 0,
    'the update-only candidate does not expose a create action');

  plugin.intake.records[0] = { ...plugin.intake.records[0], revision: 3, recordSha256: SHA_D };
  await assert.rejects(
    () => plugin.updateIntakePlan(candidate.candidateId),
    (error) => error.code === 'record_selection_stale',
  );
  plugin.intake.records[0] = plugin.intake.selectedRecord.row;
  await plugin.updateIntakePlan(candidate.candidateId);
  assert.equal(posted[1].operation, 'update');
  assert.equal(posted[1].candidate_id, candidate.candidateId);
  assert.equal(posted[1].candidate_evidence_sha256, SHA_D);
  assert.equal(posted[1].record_id, INTAKE_RECORD_ID);
  assert.equal(posted[1].expected_revision, 2);
  assert.equal(posted[1].expected_record_sha256, SHA_C);
  assert.throws(
    () => plugin.intakeMutationValue(
      makeIntakePlan('update', { candidate_evidence_sha256: SHA_C }),
      'update',
      'workspace-1',
      'intake-1',
      { body: intakePlanRequest('update') },
    ),
    (error) => error.code === 'invalid_response',
    'the frozen response must preserve the same HTTP-admitted candidate digest',
  );
});

test('P2 update and attachment previews require the complete frozen evidence and separate confirmations', async () => {
  for (const operation of ['update', 'link-attachment']) {
    const plugin = makePlugin();
    const intake = bindIntake(plugin, {
      restoreState: 'complete',
      planOperations: ['create', 'update', 'link-attachment'],
    });
    const plan = normalizeIntakePlanForTest(plugin, operation);
    assert.equal(plan.displayComplete, true, `${operation} uses the current server projection`);
    const view = new pluginModule.RlaWorkbenchView({}, plugin);
    assert.equal(view.intakePlanSummary(plan).complete, true);
    if (operation === 'update') {
      assert.equal(plan.candidateEvidenceSha256, SHA_D);
      assert.equal(plan.sources[0].name, 'source.pdf');
      assert.equal(plan.recordSha256Before, SHA_C);
    } else {
      assert.deepEqual(plan.attachment, {
        role: 'si',
        name: 'supplement.xlsx',
        bytes: 17,
        sha256: SHA_B,
        packagePath: 'Library/Packages/record/r3/attachment/supplement.xlsx',
        planSha256: SHA_C,
      });
    }
    intake.plans = [plan];
    intake.planDetails.set(plan.planId, plan);
    let confirmation = null;
    view.openConfirm = (options) => { confirmation = options; };
    let approvals = 0;
    let applications = 0;
    plugin.approveIntakePlan = async (planId, planSha256) => {
      approvals += 1;
      assert.equal(planId, plan.planId);
      assert.equal(planSha256, SHA_A);
    };
    plugin.applyIntakePlan = async (planId, planSha256) => {
      applications += 1;
      assert.equal(planId, plan.planId);
      assert.equal(planSha256, SHA_A);
    };

    view.renderIntakePlans(view.contentEl, intake);
    const approve = domNodesByAttribute(view.contentEl, 'data-intake-control', `approve:${plan.planId}`)[0];
    assert.ok(approve);
    approve.click();
    assert.equal(approvals, 0, `${operation} approval waits for its own confirmation`);
    assert.match(confirmation.details, /"plan_sha256"/);
    if (operation === 'update') {
      assert.match(confirmation.details, /"candidate_evidence_sha256"/);
      assert.match(confirmation.details, /source\.pdf/);
    } else {
      assert.match(confirmation.details, /"role": "si"/);
      assert.match(confirmation.details, /supplement\.xlsx/);
      assert.match(confirmation.details, /"plan_sha256"/);
    }
    await confirmation.onConfirm();
    assert.equal(approvals, 1);

    plan.status = 'approved';
    plan.approval = { planSha256: SHA_A, approvedAt: '2026-12-01T00:00:00Z' };
    view.contentEl.empty();
    view.renderIntakePlans(view.contentEl, intake);
    const apply = domNodesByAttribute(view.contentEl, 'data-intake-control', `apply:${plan.planId}`)[0];
    assert.ok(apply);
    confirmation = null;
    apply.click();
    assert.equal(applications, 0, `${operation} execution needs a separate confirmation`);
    assert.equal(confirmation.confirmText, '执行此计划');
    assert.match(confirmation.details, /"plan_sha256"/);
    if (operation === 'update') {
      assert.match(confirmation.message, /已有书目写入新修订/);
      assert.doesNotMatch(confirmation.message, /新建书目|不会关联附件/);
    } else {
      assert.match(confirmation.message, /SI 补充材料“supplement\.xlsx”/);
      assert.doesNotMatch(confirmation.message, /新建书目|不会关联附件/);
    }
    await confirmation.onConfirm();
    assert.equal(applications, 1);
  }
});

test('P2 incomplete update or attachment evidence disables approval and execution', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { planOperations: ['update', 'link-attachment'] });
  const incompletePlans = [
    normalizeIntakePlanForTest(plugin, 'update', {
      sources: [{ name: '../source.pdf', bytes: 17, sha256: SHA_B, status: 'verified' }],
    }),
    normalizeIntakePlanForTest(plugin, 'link-attachment', {
      attachment: {
        role: 'si',
        name: 'supplement.xlsx',
        bytes: 17,
        sha256: SHA_B,
        package_path: 'Library/Packages/record/r3/attachment/supplement.xlsx',
        plan_sha256: null,
      },
    }),
  ];
  for (const plan of incompletePlans) {
    assert.equal(plan.displayComplete, false);
    intake.plans = [plan];
    intake.planDetails = new Map([[plan.planId, plan]]);
    const view = new pluginModule.RlaWorkbenchView({}, plugin);
    view.renderIntakePlans(view.contentEl, intake);
    const approve = domNodesByAttribute(view.contentEl, 'data-intake-control', `approve:${plan.planId}`)[0];
    assert.ok(approve);
    assert.equal(approve.disabled, true);
    assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `apply:${plan.planId}`).length, 0);
    assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `reconcile:${plan.planId}`).length, 0);
  }

  const corruptEffect = normalizeIntakePlanForTest(plugin, 'link-attachment', {
    status: 'applied',
    approval: { plan_sha256: SHA_A, approved_at: '2026-12-01T00:00:00Z' },
    execution: {
      status: 'applied',
      reconcile: {
        status: 'applied',
        link_effect: {
          payload_sha256: SHA_D,
          package_path: 'Library/Packages/record/r3/attachment/supplement.xlsx',
        },
      },
    },
  });
  assert.equal(corruptEffect.displayComplete, true);
  const effectView = new pluginModule.RlaWorkbenchView({}, plugin);
  assert.equal(effectView.intakePlanSummary(corruptEffect).complete, false,
    'a successful receipt with a payload digest that differs from the frozen source is not actionable');
  intake.plans = [corruptEffect];
  intake.planDetails = new Map([[corruptEffect.planId, corruptEffect]]);
  await assert.rejects(
    () => plugin.approveIntakePlan(corruptEffect.planId, SHA_A),
    (error) => error.code === 'plan_incomplete',
  );

  const verifiedPlanDetail = normalizeIntakePlanForTest(plugin, 'link-attachment', {
    status: 'applied',
    approval: { plan_sha256: SHA_A, approved_at: '2026-12-01T00:00:00Z' },
    execution: {
      status: 'applied',
      link_effect: {
        payload_sha256: SHA_B,
        package_path: 'Library/Packages/record/r3/attachment/supplement.xlsx',
      },
    },
  });
  assert.equal(verifiedPlanDetail.displayComplete, true);
  assert.equal(new pluginModule.RlaWorkbenchView({}, plugin)
    .intakePlanSummary(verifiedPlanDetail).complete, true,
  'a plan GET with gateway verified link_effect is consumable');
});

test('P2 no-op update and attachment plans stay readable but never allow writes', async () => {
  for (const operation of ['update', 'link-attachment']) {
    const plugin = makePlugin();
    const intake = bindIntake(plugin, {
      restoreState: 'complete',
      planOperations: [operation],
    });
    const plan = normalizeIntakePlanForTest(plugin, operation, {
      revision_after: 2,
      fields_after: { title: '已有合成论文', DOI: '10.5555/same-paper' },
      ...(operation === 'link-attachment' ? {
        attachment: {
          role: 'si',
          name: 'supplement.xlsx',
          bytes: 17,
          sha256: SHA_B,
          package_path: 'Library/Packages/record/r2/attachment/supplement.xlsx',
          plan_sha256: null,
        },
        target: `Library/Records/${INTAKE_RECORD_ID}/r2.json`,
        no_op: 'already_linked',
      } : { no_op: 'unchanged' }),
      changed: false,
      changes: [],
      status: 'unchanged',
    });
    assert.equal(plan.displayComplete, true);
    intake.plans = [plan];
    intake.planDetails.set(plan.planId, plan);
    let posts = 0;
    plugin.postIntakeJson = async () => { posts += 1; };
    plugin.intakeGetJson = async () => assert.fail('a no-op action must fail before issuing a GET');
    const view = new pluginModule.RlaWorkbenchView({}, plugin);
    view.renderIntakePlans(view.contentEl, intake);
    assert.ok(domNodesByAttribute(view.contentEl, 'data-intake-plan-id', plan.planId)[0]);
    const reason = operation === 'update' ? 'unchanged' : 'already_linked';
    assert.ok(domTextNodes(view.contentEl).some((text) => text.includes(`changed:false / ${reason}`)));
    assert.ok(domTextNodes(view.contentEl).some((text) => text.includes('记录状态')));
    assert.ok(domTextNodes(view.contentEl).some((text) => text.includes('完整计划 SHA-256')));
    assert.ok(domTextNodes(view.contentEl).some((text) => text.includes('冻结后的完整书目值')));
    assert.ok(domTextNodes(view.contentEl).some((text) => text.includes('已有合成论文')));
    assert.ok(domNodesByAttribute(view.contentEl, 'data-intake-control', `read-plan:${plan.planId}`)[0],
      'a complete no-op stays refreshable');
    if (operation === 'link-attachment') {
      assert.ok(domTextNodes(view.contentEl).some((text) => text.includes('supplement.xlsx')));
      assert.ok(domTextNodes(view.contentEl).some((text) => text.includes('Library/Packages/record/r2/attachment/supplement.xlsx')));
    }
    let confirmation = null;
    view.openConfirm = (options) => { confirmation = options; };
    view.openIntakeApprove(plan);
    view.openIntakeApply({
      ...plan,
      approval: { planSha256: SHA_A, approvedAt: '2026-12-01T00:00:00Z' },
    });
    view.openIntakeReconcile(plan);
    assert.equal(confirmation, null, 'no-op plans cannot open any write confirmation');
    for (const action of ['approveIntakePlan', 'applyIntakePlan', 'reconcileIntakePlan']) {
      await assert.rejects(
        () => plugin[action](plan.planId, SHA_A),
        (error) => error.code === 'no_changes',
      );
    }
    assert.equal(posts, 0);
    for (const control of ['approve', 'apply', 'reconcile']) {
      assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `${control}:${plan.planId}`).length, 0);
    }
  }
});

test('P2 binding without plan_operations keeps the dev23 create contract and hides record controls', async () => {
  const plugin = makePlugin();
  const gets = [];
  const legacyCreatePlan = {
    workspace_id: 'workspace-1',
    intake_id: 'intake-1',
    plan_id: '4'.repeat(64),
    plan_sha256: SHA_A,
    operation: 'create',
    candidate_id: SHA_B,
    record_id: INTAKE_RECORD_ID,
    revision_before: 0,
    revision_after: 1,
    fields_after: { title: 'dev23 合成论文' },
    category: '合成分类',
    changes: [{ field: 'title', before: null, after: 'dev23 合成论文' }],
    target: `Library/Records/${INTAKE_RECORD_ID}/r1.json`,
    backup: `Plans/Backups/${'4'.repeat(64)}`,
    status: 'planned',
    approval: null,
    execution: null,
  };
  plugin.intakeGetJson = async (path) => {
    gets.push(path);
    if (path === '/v1/intake') {
      return {
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        categories: ['合成分类'],
        paused: false,
        restore_state: 'none',
      };
    }
    if (path === '/v1/intake/intake-1/inputs') {
      return {
        workspace_id: 'workspace-1', intake_id: 'intake-1',
        pdf_names: ['source.pdf'], csl_names: [], truncated: false,
      };
    }
    if (path === '/v1/intake/intake-1/plans') {
      return { workspace_id: 'workspace-1', intake_id: 'intake-1', plans: [], truncated: false };
    }
    throw new Error(`Unexpected legacy service GET ${path}`);
  };
  await plugin.loadIntake(plugin.session);
  assert.deepEqual(plugin.intake.planOperations, ['create']);
  assert.deepEqual(gets, ['/v1/intake', '/v1/intake/intake-1/inputs', '/v1/intake/intake-1/plans']);

  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.renderIntakeRecordSelection(view.contentEl, plugin.intake);
  assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', 'record').length, 0);
  assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', 'records-refresh').length, 0);

  const candidate = plugin.intakeMutationValue({
    workspace_id: 'workspace-1',
    intake_id: 'intake-1',
    candidate_id: SHA_B,
    status: 'ready',
    fields: { title: 'dev23 合成论文' },
    field_differences: [],
    duplicate_candidates: [],
    category_candidates: [],
    review_reasons: [],
    blocking_reasons: [],
    sources: [],
    can_freeze: true,
  }, 'scan', 'workspace-1', 'intake-1', { body: { workspace_id: 'workspace-1' } });
  assert.equal(candidate.canFreeze, true);
  assert.equal(candidate.canUpdate, false);
  assert.equal(candidate.candidateEvidenceSha256, null);
  plugin.intake.candidate = candidate;
  let posted = null;
  plugin.postIntakeJson = async (path, body) => {
    posted = { path, body };
    return plugin.intakeMutationValue(
      legacyCreatePlan,
      'create',
      'workspace-1',
      'intake-1',
      { body },
    );
  };
  const plan = await plugin.createIntakePlan(candidate.candidateId, null);
  assert.deepEqual(posted, {
    path: '/v1/intake/intake-1/plans',
    body: {
      workspace_id: 'workspace-1',
      operation: 'create',
      candidate_id: SHA_B,
      category: null,
    },
  });
  assert.equal(plan.displayComplete, true, 'the older complete create projection remains actionable');
  assert.equal(plan.sources, null);
  assert.equal(plan.attachment, null);

  const modernCreate = normalizeIntakePlanForTest(plugin, 'create', {
    fields_before: null,
    category_before: null,
    record_sha256_before: null,
    candidate_evidence_sha256: null,
    sources: null,
    attachment: null,
    changed: true,
    no_op: null,
  });
  assert.equal(modernCreate.displayComplete, true,
    'the full dev24 create projection accepts explicit null before fields');
  assert.equal(modernCreate.fieldsBeforeProvided, true);
  assert.equal(modernCreate.fieldsBefore, null);
  assert.equal(modernCreate.categoryBeforeProvided, true);
  assert.equal(modernCreate.recordSha256BeforeProvided, true);
  assert.equal(modernCreate.attachmentProvided, true);
  const malformedCreate = normalizeIntakePlanForTest(plugin, 'create', {
    fields_before: ['not', 'a', 'book-field object'],
  });
  assert.equal(malformedCreate.displayComplete, false,
    'a malformed non-null before projection remains blocked');

  modernCreate.approval = { planSha256: SHA_A, approvedAt: '2026-12-01T00:00:00Z' };
  const createView = new pluginModule.RlaWorkbenchView({}, plugin);
  let confirmation = null;
  createView.openConfirm = (options) => { confirmation = options; };
  createView.openIntakeApply(modernCreate);
  assert.ok(confirmation);
  assert.match(confirmation.message, /P2 合成库新建书目/);
  assert.match(confirmation.message, /PDF 仅作为来源证据；不会关联附件/);
});

test('P2 PDF attachment execution confirmation names its role and source', () => {
  const plugin = makePlugin();
  bindIntake(plugin, { restoreState: 'complete' });
  const plan = normalizeIntakePlanForTest(plugin, 'link-attachment', {
    attachment: {
      role: 'pdf',
      name: 'article.pdf',
      bytes: 17,
      sha256: SHA_B,
      package_path: 'Library/Packages/record/r3/attachment/article.pdf',
      plan_sha256: SHA_C,
    },
  }, { file_name: 'article.pdf', role: 'pdf' });
  plan.approval = { planSha256: SHA_A, approvedAt: '2026-12-01T00:00:00Z' };
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  let confirmation = null;
  view.openConfirm = (options) => { confirmation = options; };
  view.openIntakeApply(plan);
  assert.ok(confirmation);
  assert.match(confirmation.message, /PDF 原文“article\.pdf”/);
  assert.doesNotMatch(confirmation.message, /新建书目|不会关联附件/);
});

test('P2 lost link apply response is recovered by GET of the original key and retains nested package proof', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, {
    planOperations: ['link-attachment'],
  });
  const link = makeIntakePlan('link-attachment', {
    status: 'applied',
    approval: { plan_sha256: SHA_A, approved_at: '2026-12-01T00:00:00Z' },
    execution: {
      status: 'applied',
      reconcile: {
        status: 'applied',
        link_effect: {
          payload_sha256: SHA_B,
          package_path: 'Library/Packages/record/r3/attachment/supplement.xlsx',
        },
      },
    },
  });
  const key = 'original-link-apply-key';
  const signature = 'pending-link-apply';
  const record = {
    signature,
    key,
    path: `/v1/intake/intake-1/plans/${link.plan_id}/apply`,
    body: { workspace_id: 'workspace-1', plan_sha256: SHA_A },
    action: 'apply',
    label: '执行附件关联计划',
    planId: link.plan_id,
    workspaceId: 'workspace-1',
    intakeId: 'intake-1',
    requestStatus: 'unqueried',
    recoveryAction: null,
    planStatus: null,
    result: null,
  };
  plugin.intakePending.set(signature, record);
  const rawPlan = {
    ...link,
    execution: {
      status: 'applied',
      reconcile: {
        status: 'applied',
        link_effect: {
          payload_sha256: SHA_B,
          package_path: 'Library/Packages/record/r3/attachment/supplement.xlsx',
        },
      },
    },
  };
  const gets = [];
  plugin.intakeGetJson = async (path) => {
    gets.push(path);
    if (path === `/v1/intake/intake-1/requests/${key}`) {
      return {
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        request_status: 'recorded',
        operation: 'apply',
        plan_id: link.plan_id,
        result: {
          workspace_id: 'workspace-1',
          intake_id: 'intake-1',
          plan_id: link.plan_id,
          plan_sha256: SHA_A,
          status: 'applied',
          execution: {
            status: 'applied',
            reconcile: {
              status: 'applied',
              link_effect: {
                payload_sha256: SHA_B,
                package_path: 'Library/Packages/record/r3/attachment/supplement.xlsx',
              },
            },
          },
        },
      };
    }
    if (path === `/v1/intake/intake-1/plans/${link.plan_id}`) return rawPlan;
    throw new Error(`Unexpected recovery GET ${path}`);
  };
  plugin.postIntakeJson = async () => assert.fail('a recorded apply receipt must never be recovered by POST');

  const receipt = await plugin.queryIntakeReceiptInternal(record);
  assert.equal(receipt.requestStatus, 'recorded');
  assert.deepEqual(gets, [
    `/v1/intake/intake-1/requests/${key}`,
    `/v1/intake/intake-1/plans/${link.plan_id}`,
  ]);
  assert.equal(plugin.intakePending.has(signature), false);
  const recovered = plugin.intake.planDetails.get(link.plan_id);
  assert.equal(recovered.displayComplete, true);
  assert.deepEqual(recovered.execution.reconcile.link_effect, {
    payload_sha256: SHA_B,
    package_path: 'Library/Packages/record/r3/attachment/supplement.xlsx',
  });
});

test('P2 redraw preserves draft values, expanded plans, and keyboard focus in the same library', () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { restoreState: 'complete' });
  const plan = {
    planId: 'plan-open',
    planSha256: SHA_A,
    operation: 'create',
    candidateId: SHA_B,
    recordId: 'record-synthetic',
    revisionBefore: 0,
    revisionAfter: 1,
    fieldsAfter: { title: '合成论文' },
    category: '合成分类',
    changes: [{ field: 'title', before: null, after: '合成论文' }],
    target: 'Records/record-synthetic/rev-1.json',
    backup: 'Backups/plan-open',
    status: 'planned',
    approval: null,
    execution: null,
    duplicate: false,
  };
  intake.plans = [plan];
  intake.planDetails.set(plan.planId, plan);
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  const document = fakeDocumentFor(view);
  view.routes = [{ name: 'intake' }];
  view.render();

  const findControl = (name) => domNodesByAttribute(view.contentEl, 'data-intake-control', name)[0];
  let doi = findControl('rla-wb-intake-doi');
  doi.value = '10.5555/draft';
  doi.dispatch('input');
  doi.focus();
  let details = domNodesByAttribute(view.contentEl, 'data-intake-plan-id', plan.planId)[0];
  details.open = true;

  view.render();
  doi = findControl('rla-wb-intake-doi');
  details = domNodesByAttribute(view.contentEl, 'data-intake-plan-id', plan.planId)[0];
  assert.equal(view.intakeDraft.doi, '10.5555/draft');
  assert.equal(doi.value, '10.5555/draft');
  assert.equal(details.open, true, 'an expanded plan remains expanded after redraw');
  assert.equal(document.activeElement, doi, 'keyboard focus returns to the same intake control');
});

test('a late P2 list response from another intake library is discarded', async () => {
  const plugin = makePlugin();
  const intakeA = bindIntake(plugin, { inputs: { pdfNames: ['library-a.pdf'] } });
  let resolveInputs;
  let resolvePlans;
  plugin.intakeGetJson = (path) => new Promise((resolve) => {
    if (path.endsWith('/inputs')) resolveInputs = resolve;
    else if (path.endsWith('/plans')) resolvePlans = resolve;
    else throw new Error(`Unexpected intake GET ${path}`);
  });
  const pendingRead = plugin.readIntakeLists(plugin.session, intakeA.intakeId);

  plugin.session.intakeId = 'intake-2';
  plugin.intake = makeIntake({ intakeId: 'intake-2', inputs: { pdfNames: ['library-b.pdf'] } });
  resolveInputs({
    workspace_id: 'workspace-1', intake_id: 'intake-1', pdf_names: ['stale.pdf'], csl_names: [], truncated: false,
  });
  resolvePlans({ workspace_id: 'workspace-1', intake_id: 'intake-1', plans: [], truncated: false });

  assert.equal(await pendingRead, false);
  assert.equal(plugin.intake.intakeId, 'intake-2');
  assert.deepEqual(plugin.intake.inputs.pdfNames, ['library-b.pdf']);
});

test('P2 replay requires a fresh GET unknown after every lost response and always reuses the original key', async () => {
  const plugin = makePlugin();
  bindIntake(plugin, { restoreState: 'none' });
  const seenPosts = [];
  let getCount = 0;
  await withServer((request, response) => {
    if (request.method === 'POST') {
      const chunks = [];
      request.on('data', (chunk) => chunks.push(chunk));
      request.on('end', () => {
        seenPosts.push({
          path: request.url,
          key: request.headers['idempotency-key'],
          body: Buffer.concat(chunks).toString('utf8'),
        });
        if (seenPosts.length < 3) {
          response.destroy();
          return;
        }
        response.writeHead(200, { 'Content-Type': 'application/json' });
        response.end(JSON.stringify({
          workspace_id: 'workspace-1',
          intake_id: 'intake-1',
          candidate_id: SHA_A,
          status: 'ready',
          fields: { title: '合成论文' },
          field_differences: [],
          duplicate_candidates: [],
          category_candidates: [],
          review_reasons: [],
          blocking_reasons: [],
          sources: [],
          can_freeze: true,
        }));
      });
      return;
    }
    if (request.method === 'GET' && seenPosts[0]
        && request.url === `/v1/intake/intake-1/requests/${seenPosts[0].key}`) {
      getCount += 1;
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify({
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        request_status: getCount === 1 ? 'in_progress' : 'unknown',
        ...(getCount === 1
          ? { operation: 'scan', plan_id: null, recovery_action: 'retry_same_request', plan_status: null }
          : { operation: null, plan_id: null }),
        result: null,
      }));
      return;
    }
    response.writeHead(404, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({ error: 'not_found' }));
  }, async (port) => {
    plugin.session.port = port;
    await assert.rejects(
      () => plugin.scanIntake({ pdfName: '来源.pdf', cslName: '', index: '', version: 'unknown' }),
      (error) => error.code === 'network',
    );
    const record = Array.from(plugin.intakePending.values())[0];
    assert.ok(record);
    assert.equal(record.requestStatus, 'unqueried');
    assert.equal(plugin.keys.has(record.signature), true);

    const view = new pluginModule.RlaWorkbenchView({}, plugin);
    let confirmation = null;
    view.openConfirm = (options) => { confirmation = options; };
    view.renderIntakePending(view.contentEl);
    assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `replay:${record.signature}`).length, 0);
    assert.ok(domTextNodes(view.contentEl).includes('待查询'));
    assert.equal(seenPosts.length, 1);
    assert.equal(getCount, 0);

    await plugin.queryIntakeReceipt(record.signature);
    assert.equal(record.requestStatus, 'in_progress');
    assert.equal(record.recoveryAction, 'retry_same_request');
    view.contentEl.empty();
    view.renderIntakePending(view.contentEl);
    const serviceRetry = domNodesByAttribute(view.contentEl, 'data-intake-control', `replay:${record.signature}`)[0];
    assert.ok(serviceRetry, 'in_progress exposes a retry only when the service says retry_same_request');
    assert.ok(domTextNodes(view.contentEl).includes('按服务指示重试原请求'));
    assert.ok(domTextNodes(view.contentEl).some((text) => text.includes('in_progress')));
    serviceRetry.click();
    assert.equal(confirmation.confirmText, '重试原请求');
    assert.match(confirmation.message, /retry_same_request/);
    assert.equal(seenPosts.length, 1, 'opening a service-authorized retry confirmation does not POST');

    await plugin.queryIntakeReceipt(record.signature);
    assert.equal(record.requestStatus, 'unknown');
    assert.equal(getCount, 2, 'the original key is queried until the service confirms unknown');
    view.contentEl.empty();
    view.renderIntakePending(view.contentEl);
    const replay = domNodesByAttribute(view.contentEl, 'data-intake-control', `replay:${record.signature}`)[0];
    assert.ok(replay, 'a GET unknown result exposes the explicit replay control');

    replay.click();
    assert.equal(confirmation.confirmText, '重放原请求');
    assert.match(confirmation.message, /回执查询返回 unknown/);
    assert.equal(seenPosts.length, 1, 'opening the confirmation does not issue a second POST');
    await assert.rejects(() => confirmation.onConfirm(), (error) => error.code === 'network');
    assert.equal(seenPosts.length, 2);
    assert.equal(seenPosts[1].key, seenPosts[0].key, 'explicit replay uses the original idempotency key');
    assert.equal(seenPosts[1].body, seenPosts[0].body, 'explicit replay sends the exact original body');
    assert.equal(record.requestStatus, 'unqueried', 'a lost replay invalidates the earlier unknown receipt');
    view.contentEl.empty();
    view.renderIntakePending(view.contentEl);
    assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `replay:${record.signature}`).length, 0);

    await plugin.queryIntakeReceipt(record.signature);
    assert.equal(record.requestStatus, 'unknown');
    assert.equal(getCount, 3, 'a new GET is required after the failed replay');
    view.contentEl.empty();
    view.renderIntakePending(view.contentEl);
    const retry = domNodesByAttribute(view.contentEl, 'data-intake-control', `replay:${record.signature}`)[0];
    assert.ok(retry);
    retry.click();
    await confirmation.onConfirm();
    assert.equal(seenPosts.length, 3);
    assert.equal(seenPosts[2].key, seenPosts[0].key);
    assert.equal(seenPosts[2].body, seenPosts[0].body);
    assert.equal(plugin.intakePending.size, 0);
    assert.equal(plugin.intake.candidate.candidateId, SHA_A);
  });
});

test('P2 verify_effect stays read-only under the same key until a later recorded receipt arrives', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { restoreState: 'complete' });
  const planId = 'd'.repeat(64);
  const plan = {
    planId,
    planSha256: SHA_A,
    operation: 'create',
    candidateId: SHA_B,
    recordId: 'record-verify-effect',
    revisionBefore: 0,
    revisionAfter: 1,
    fieldsAfter: { title: '提交后只读核验的合成记录' },
    category: '合成分类',
    changes: [{ field: 'title', before: null, after: '提交后只读核验的合成记录' }],
    target: 'Records/record-verify-effect/rev-1.json',
    backup: 'Backups/plan-verify-effect',
    status: 'partial',
    approval: { planSha256: SHA_A, approvedAt: '2026-12-01T00:00:00Z' },
    execution: { status: 'partial' },
    duplicate: false,
  };
  intake.plans = [plan];
  intake.planDetails.set(planId, plan);
  const signature = 'request-verify-effect';
  const record = {
    signature,
    key: 'original-verify-effect-key',
    path: `/v1/intake/intake-1/plans/${planId}/apply`,
    body: { workspace_id: 'workspace-1', plan_sha256: SHA_A },
    action: 'apply',
    label: '执行已批准导入计划',
    planId,
    workspaceId: 'workspace-1',
    intakeId: 'intake-1',
    requestStatus: 'unqueried',
    recoveryAction: null,
    planStatus: null,
    result: null,
  };
  plugin.intakePending.set(signature, record);
  const requestPath = `/v1/intake/intake-1/requests/${record.key}`;
  const planResponse = {
    workspace_id: 'workspace-1',
    intake_id: 'intake-1',
    plan_id: planId,
    plan_sha256: SHA_A,
    operation: 'create',
    candidate_id: SHA_B,
    record_id: 'record-verify-effect',
    revision_before: 0,
    revision_after: 1,
    fields_after: plan.fieldsAfter,
    category: '合成分类',
    changes: plan.changes,
    target_path: plan.target,
    backup_path: plan.backup,
    status: 'applied',
    approval: { plan_sha256: SHA_A, approved_at: '2026-12-01T00:00:00Z' },
    execution: { status: 'applied', revision_after: 1, record_sha256: SHA_C },
  };
  let receiptReads = 0;
  const getPaths = [];
  plugin.intakeGetJson = async (path) => {
    getPaths.push(path);
    if (path === requestPath) {
      receiptReads += 1;
      if (receiptReads === 1) {
        return {
          workspace_id: 'workspace-1',
          intake_id: 'intake-1',
          request_status: 'in_progress',
          operation: 'apply',
          plan_id: planId,
          recovery_action: 'verify_effect',
          plan_status: 'applying',
          result: null,
        };
      }
      return {
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        request_status: 'recorded',
        operation: 'apply',
        plan_id: planId,
        result: {
          workspace_id: 'workspace-1',
          intake_id: 'intake-1',
          plan_id: planId,
          plan_sha256: SHA_A,
          status: 'applied',
          revision_after: 1,
          record_sha256: SHA_C,
          relative_backup: 'Backups/plan-verify-effect',
        },
      };
    }
    if (path === `/v1/intake/intake-1/plans/${planId}`) return planResponse;
    if (path === '/v1/intake/intake-1/inputs') {
      return {
        workspace_id: 'workspace-1', intake_id: 'intake-1',
        pdf_names: [], csl_names: [], truncated: false,
      };
    }
    if (path === '/v1/intake/intake-1/plans') {
      return {
        workspace_id: 'workspace-1', intake_id: 'intake-1',
        plans: [{
          workspace_id: 'workspace-1', intake_id: 'intake-1',
          plan_id: planId, plan_sha256: SHA_A, operation: 'create',
          candidate_id: SHA_B, record_id: 'record-verify-effect',
          status: 'applied', approval: planResponse.approval, execution_status: 'applied',
        }],
        truncated: false,
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  };

  const attemptedPosts = [];
  await withServer((request, response) => {
    if (request.method === 'POST') attemptedPosts.push(request.url);
    request.resume();
    response.writeHead(503, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({ error: 'unexpected_post' }));
  }, async (port) => {
    plugin.session.port = port;
    const message = await plugin.queryIntakeReceipt(signature);
    assert.match(message, /只读核验/);
    assert.equal(record.requestStatus, 'in_progress');
    assert.equal(record.recoveryAction, 'verify_effect');
    assert.equal(plugin.intakePending.get(signature), record);

    const view = new pluginModule.RlaWorkbenchView({}, plugin);
    view.renderIntakePending(view.contentEl);
    assert.ok(domNodesByAttribute(view.contentEl, 'data-intake-control', `query:${signature}`)[0]);
    assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `replay:${signature}`).length, 0);
    assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `inspect-plan:${signature}`).length, 0);
    assert.ok(domTextNodes(view.contentEl).some((text) => text.includes('继续查询同一原键')));

    view.contentEl.empty();
    view.renderIntakePlans(view.contentEl, intake);
    const reconcile = domNodesByAttribute(view.contentEl, 'data-intake-control', `reconcile:${planId}`)[0];
    assert.ok(reconcile);
    assert.equal(reconcile.disabled, true, 'verify_effect does not authorize a new reconciliation write');
    await assert.rejects(
      () => plugin.replayIntakeReceipt(signature),
      (error) => error.code === 'invalid_request',
    );
    await assert.rejects(
      () => plugin.reconcileIntakePlan(planId, SHA_A),
      (error) => error.code === 'pending_receipt',
    );
    assert.deepEqual(attemptedPosts, []);

    const laterMessage = await plugin.queryIntakeReceipt(signature);
    assert.match(laterMessage, /记录的回执/);
    assert.equal(receiptReads, 2, 'the follow-up GET queries the same original key');
    assert.equal(plugin.intakePending.has(signature), false, 'only the later recorded result settles the key');
    assert.equal(plugin.intake.planDetails.get(planId).status, 'applied');
    assert.deepEqual(attemptedPosts, [], 'both verification queries and receipt adoption are GET-only');
    assert.ok(getPaths.filter((path) => path === requestPath).length === 2);
  });
});

test('P2 in-progress requests without a service recovery action remain read-only', () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin);
  const signature = 'request-without-recovery-action';
  plugin.intakePending.set(signature, {
    signature,
    key: 'original-key',
    path: '/v1/intake/intake-1/scan',
    body: { workspace_id: 'workspace-1', doi: '10.5555/example' },
    action: 'scan',
    label: '生成导入候选',
    planId: null,
    workspaceId: 'workspace-1',
    intakeId: 'intake-1',
    requestStatus: 'in_progress',
    recoveryAction: null,
    planStatus: null,
  });

  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.renderIntakePending(view.contentEl);
  assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `replay:${signature}`).length, 0);
  assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `inspect-plan:${signature}`).length, 0);
  assert.ok(domNodesByAttribute(view.contentEl, 'data-intake-control', `query:${signature}`)[0]);
  assert.equal(intake.intakeId, 'intake-1');
});

test('P2 5xx apply failures retain the original key and accept only the service recovery direction', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { restoreState: 'complete' });
  const planId = 'plan-http-error';
  const plan = {
    planId,
    planSha256: SHA_A,
    operation: 'create',
    candidateId: SHA_B,
    recordId: 'record-http-error',
    revisionBefore: 0,
    revisionAfter: 1,
    fieldsAfter: { title: '合成论文' },
    category: '合成分类',
    changes: [{ field: 'title', before: null, after: '合成论文' }],
    target: 'Records/record-http-error/rev-1.json',
    backup: 'Backups/plan-http-error',
    status: 'approved',
    approval: { planSha256: SHA_A },
    execution: null,
  };
  intake.plans = [plan];
  intake.planDetails.set(planId, plan);
  const path = `/v1/intake/intake-1/plans/${planId}/apply`;
  const body = { workspace_id: 'workspace-1', plan_sha256: SHA_A };
  await withServer((request, response) => {
    if (request.method === 'POST' && request.url === path) {
      request.resume();
      request.on('end', () => {
        response.writeHead(503, { 'Content-Type': 'application/json' });
        response.end(JSON.stringify({ error: 'partial_error' }));
      });
      return;
    }
    response.writeHead(404, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({ error: 'not_found' }));
  }, async (port) => {
    plugin.session.port = port;
    await assert.rejects(
      () => plugin.postIntakeJson(path, body, { action: 'apply', label: '执行计划', planId }),
      (error) => error.code === 'http_error' && error.status === 503,
    );
    const record = Array.from(plugin.intakePending.values())[0];
    assert.ok(record);
    assert.equal(plugin.keys.has(record.signature), true, 'an uncertain 5xx keeps its idempotency key');
    assert.equal(record.requestStatus, 'unqueried');

    plugin.intakeGetJson = async (requestPath) => {
      assert.equal(requestPath, `/v1/intake/intake-1/requests/${record.key}`);
      return {
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        request_status: 'in_progress',
        operation: 'apply',
        plan_id: planId,
        recovery_action: 'reconcile_plan',
        plan_status: 'partial',
        result: null,
      };
    };
    await plugin.queryIntakeReceipt(record.signature);
    assert.equal(record.requestStatus, 'in_progress');
    assert.equal(record.recoveryAction, 'reconcile_plan');
    assert.equal(record.planStatus, 'partial');
    assert.equal(plugin.keys.has(record.signature), true);
  });
});

test('P2 recorded plan creation matches service operation plan.create and adopts its exact plan', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin);
  const planId = '1'.repeat(64);
  const requestPath = '/v1/intake/intake-1/plans';
  const body = {
    workspace_id: 'workspace-1',
    operation: 'create',
    candidate_id: SHA_B,
    category: '合成分类',
  };
  const signature = T.actionSignature('POST', requestPath, body);
  const result = {
    workspace_id: 'workspace-1',
    intake_id: 'intake-1',
    plan_id: planId,
    plan_sha256: SHA_A,
    operation: 'create',
    candidate_id: SHA_B,
    record_id: 'record-synthetic',
    revision_before: 0,
    revision_after: 1,
    fields_after: { title: '合成论文' },
    category: '合成分类',
    changes: [{ field: 'title', before: null, after: '合成论文' }],
    target: 'Records/record-synthetic/rev-1.json',
    backup: 'Backups/plan-create',
    status: 'planned',
    approval: null,
    execution: null,
  };
  const record = {
    signature,
    key: plugin.keys.keyFor(signature),
    path: requestPath,
    body,
    action: 'create',
    label: '冻结新建计划',
    planId: null,
    workspaceId: 'workspace-1',
    intakeId: 'intake-1',
    requestStatus: 'unqueried',
    recoveryAction: null,
    planStatus: null,
    result: null,
  };
  plugin.intakePending.set(signature, record);
  plugin.intakeGetJson = async (path) => {
    if (path === `/v1/intake/intake-1/requests/${record.key}`) {
      return {
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        request_status: 'recorded',
        operation: 'plan.create',
        plan_id: planId,
        result,
      };
    }
    if (path === `/v1/intake/intake-1/plans/${planId}`) return result;
    throw new Error(`Unexpected GET ${path}`);
  };

  await plugin.queryIntakeReceiptInternal(record);
  assert.equal(plugin.intakePending.has(signature), false);
  assert.equal(plugin.keys.has(signature), false);
  assert.equal(record.planId, planId);
  assert.equal(plugin.intake.planDetails.get(planId).operation, 'create');
  assert.equal(plugin.intake.planDetails.get(planId).category, '合成分类');
});

test('P2 plan detail preserves all 201 authors through HTTP, preview, and approval confirmation', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { restoreState: 'complete' });
  const planId = 'e'.repeat(64);
  const authors = Array.from({ length: 201 }, (_, index) => `合成作者 ${String(index + 1).padStart(3, '0')}`);
  const rawPlan = {
    workspace_id: 'workspace-1',
    intake_id: 'intake-1',
    plan_id: planId,
    plan_sha256: SHA_A,
    operation: 'create',
    candidate_id: SHA_B,
    record_id: 'record-201-authors',
    revision_before: 0,
    revision_after: 1,
    fields_after: {
      title: '201 位作者的合成书目',
      author: authors,
      abstract: '长摘要'.repeat(8000),
    },
    category: '合成分类',
    changes: [{ field: 'author', before: [], after: authors }],
    target_path: 'Records/record-201-authors/rev-1.json',
    backup_path: 'Backups/plan-201-authors',
    status: 'planned',
    approval: null,
    execution: null,
  };

  await withServer((request, response) => {
    if (request.method === 'GET' && request.url === `/v1/intake/intake-1/plans/${planId}`) {
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify(rawPlan));
      return;
    }
    response.writeHead(404, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({ error: 'not_found' }));
  }, async (port) => {
    plugin.session.port = port;
    const plan = await plugin.readIntakePlan(planId);
    assert.equal(plan.displayComplete, true);
    assert.equal(plan.fieldsAfter.author.length, 201);
    assert.equal(plan.fieldsAfter.author[200], authors[200]);
    assert.equal(plan.fieldsAfter.abstract.length, '长摘要'.length * 8000);
    assert.equal(plan.changes[0].after.length, 201);
    assert.equal(plan.changes[0].after[200], authors[200]);

    const view = new pluginModule.RlaWorkbenchView({}, plugin);
    let confirmation = null;
    view.openConfirm = (options) => { confirmation = options; };
    view.openIntakeApprove(plan);
    assert.ok(confirmation, 'a complete full-sized plan can open its confirmation');
    const confirmationPlan = JSON.parse(confirmation.details);
    assert.deepEqual(confirmationPlan.fields_after.author, authors);
    assert.equal(confirmationPlan.fields_after.abstract, rawPlan.fields_after.abstract);
    assert.deepEqual(confirmationPlan.changes[0].after, authors);
    assert.equal(confirmationPlan.category, '合成分类');

    view.renderIntakePlans(view.contentEl, plugin.intake);
    const fieldPreviews = domNodesByClass(view.contentEl, 'rla-wb-intake-json');
    assert.equal(fieldPreviews.length, 1);
    assert.deepEqual(JSON.parse(fieldPreviews[0].text).author, authors);
    const changeDetails = domNodesByClass(view.contentEl, 'rla-wb-plan-raw-data')
      .find((details) => details.getAttribute('data-complete') === 'true');
    assert.ok(changeDetails, 'the complete change preview avoids the generic JSON truncation');
    assert.deepEqual(JSON.parse(domNodesByTag(changeDetails, 'pre')[0].text), rawPlan.changes);
  });

  const requestKey = 'original-create-with-201-authors';
  const requestPath = `/v1/intake/intake-1/requests/${requestKey}`;
  const record = {
    signature: 'request-create-201-authors',
    key: requestKey,
    path: '/v1/intake/intake-1/plans',
    body: { workspace_id: 'workspace-1', operation: 'create', candidate_id: SHA_B, category: '合成分类' },
    action: 'create',
    label: '冻结新建计划',
    planId: null,
    workspaceId: 'workspace-1',
    intakeId: 'intake-1',
    requestStatus: 'unqueried',
    recoveryAction: null,
    planStatus: null,
    result: null,
  };
  plugin.intakePending.set(record.signature, record);
  plugin.intakeGetJson = async (path) => {
    if (path === requestPath) {
      return {
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        request_status: 'recorded',
        operation: 'plan.create',
        plan_id: planId,
        result: JSON.parse(JSON.stringify(rawPlan)),
      };
    }
    throw new Error('synthetic follow-up plan GET unavailable');
  };
  await assert.rejects(() => plugin.queryIntakeReceiptInternal(record));
  const receiptPlan = plugin.intake.planDetails.get(planId);
  assert.equal(receiptPlan.displayComplete, true);
  assert.deepEqual(receiptPlan.fieldsAfter.author, authors);
  assert.deepEqual(receiptPlan.changes[0].after, authors);
  assert.equal(receiptPlan.fieldsAfter.abstract, rawPlan.fields_after.abstract);
});

test('P2 mismatched recorded request metadata leaves the pending request untouched', async () => {
  const plugin = makePlugin();
  bindIntake(plugin);
  const planId = 'c'.repeat(64);
  const path = `/v1/intake/intake-1/plans/${planId}/apply`;
  const body = { workspace_id: 'workspace-1', plan_sha256: SHA_A };
  const signature = T.actionSignature('POST', path, body);
  const record = {
    signature,
    key: plugin.keys.keyFor(signature),
    path,
    body,
    action: 'apply',
    label: '执行计划',
    planId,
    workspaceId: 'workspace-1',
    intakeId: 'intake-1',
    requestStatus: 'unqueried',
    recoveryAction: null,
    planStatus: null,
    result: null,
  };
  plugin.intakePending.set(signature, record);
  const base = {
    workspace_id: 'workspace-1',
    intake_id: 'intake-1',
    request_status: 'recorded',
    operation: 'apply',
    plan_id: planId,
    result: {
      workspace_id: 'workspace-1',
      intake_id: 'intake-1',
      plan_id: planId,
      plan_sha256: SHA_A,
      status: 'applied',
      revision_after: 1,
      record_sha256: SHA_C,
    },
  };
  const mismatches = [
    { ...base, operation: 'reconcile' },
    { ...base, plan_id: 'd'.repeat(64) },
    { ...base, result: { ...base.result, plan_sha256: SHA_B } },
  ];
  for (const response of mismatches) {
    plugin.intakeGetJson = async () => response;
    await assert.rejects(
      () => plugin.queryIntakeReceiptInternal(record),
      (error) => error.code === 'invalid_response',
    );
    assert.equal(record.requestStatus, 'unqueried');
    assert.equal(record.recoveryAction, null);
    assert.equal(record.planStatus, null);
    assert.equal(record.result, null);
    assert.equal(plugin.intakePending.get(signature), record);
    assert.equal(plugin.keys.has(signature), true);
  }
});

test('P2 inspect_plan reads the final plan but leaves the original request unconfirmed', async () => {
  const plugin = makePlugin();
  bindIntake(plugin, { restoreState: 'complete' });
  const planId = 'plan-inspect';
  const signature = 'request-inspect-plan';
  const record = {
    signature,
    key: 'original-apply-key',
    path: `/v1/intake/intake-1/plans/${planId}/apply`,
    body: { workspace_id: 'workspace-1', plan_sha256: SHA_A },
    action: 'apply',
    label: '执行已批准导入计划',
    planId,
    workspaceId: 'workspace-1',
    intakeId: 'intake-1',
    requestStatus: 'unqueried',
    recoveryAction: null,
    planStatus: null,
    result: null,
  };
  plugin.intakePending.set(signature, record);
  const gets = [];
  plugin.intakeGetJson = async (path) => {
    gets.push(path);
    if (path === `/v1/intake/intake-1/requests/${record.key}`) {
      return {
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        request_status: 'in_progress',
        operation: 'apply',
        plan_id: planId,
        recovery_action: 'inspect_plan',
        plan_status: 'applied',
        result: null,
      };
    }
    if (path === `/v1/intake/intake-1/plans/${planId}`) {
      return {
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        plan_id: planId,
        plan_sha256: SHA_A,
        operation: 'create',
        candidate_id: SHA_B,
        record_id: 'record-synthetic',
        fields_after: { title: '另一客户端创建的合成记录' },
        category: '合成分类',
        changes: [],
        target_path: 'Records/record-synthetic/rev-1.json',
        backup_path: 'Backups/plan-inspect',
        status: 'applied',
        approval: { plan_sha256: SHA_A, approved_at: '2026-12-01T00:00:00Z' },
        execution: { status: 'applied', revision_after: 1, record_sha256: SHA_C },
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  };

  await plugin.queryIntakeReceipt(signature);
  assert.equal(record.requestStatus, 'in_progress');
  assert.equal(record.recoveryAction, 'inspect_plan');
  assert.equal(plugin.intakePending.get(signature), record);

  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  let pendingAction = null;
  view.runAction = (fn) => { pendingAction = fn(); return pendingAction; };
  view.renderIntakePending(view.contentEl);
  const inspect = domNodesByAttribute(view.contentEl, 'data-intake-control', `inspect-plan:${signature}`)[0];
  assert.ok(inspect);
  assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `replay:${signature}`).length, 0);
  assert.ok(domTextNodes(view.contentEl).some((text) => text.includes('只有原键 GET 返回 recorded')));
  inspect.click();
  await pendingAction;

  assert.deepEqual(gets, [
    `/v1/intake/intake-1/requests/${record.key}`,
    `/v1/intake/intake-1/plans/${planId}`,
  ]);
  assert.equal(plugin.intake.planDetails.get(planId).status, 'applied');
  assert.equal(plugin.intakePending.get(signature), record, 'reading another client’s final plan does not settle the original request');
  assert.equal(record.requestStatus, 'in_progress');
  view.contentEl.empty();
  view.renderIntakePlans(view.contentEl, plugin.intake);
  assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `reconcile:${planId}`).length, 0);
  assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `apply:${planId}`).length, 0);
});

test('P2 reconcile recovery requires the original apply request to match the frozen plan digest', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { restoreState: 'complete' });
  const planId = 'b'.repeat(64);
  const plan = {
    planId,
    planSha256: SHA_A,
    operation: 'create',
    candidateId: SHA_B,
    recordId: 'record-synthetic',
    revisionBefore: 0,
    revisionAfter: 1,
    fieldsAfter: { title: '合成论文' },
    category: '合成分类',
    changes: [],
    target: 'Records/record-synthetic/rev-1.json',
    backup: 'Backups/plan-digest-mismatch',
    status: 'partial',
    approval: { planSha256: SHA_A, approvedAt: '2026-12-01T00:00:00Z' },
    execution: { status: 'partial' },
    duplicate: false,
  };
  intake.plans = [plan];
  intake.planDetails.set(planId, plan);
  const signature = 'pending-wrong-plan-digest';
  plugin.intakePending.set(signature, {
    signature,
    key: 'original-apply-key',
    path: `/v1/intake/intake-1/plans/${planId}/apply`,
    body: { workspace_id: 'workspace-1', plan_sha256: SHA_B },
    action: 'apply',
    label: '执行计划',
    planId,
    workspaceId: 'workspace-1',
    intakeId: 'intake-1',
    requestStatus: 'in_progress',
    recoveryAction: 'reconcile_plan',
    planStatus: 'partial',
  });
  let reads = 0;
  plugin.intakeGetJson = async () => { reads += 1; throw new Error('unexpected GET'); };

  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.renderIntakePlans(view.contentEl, intake);
  const reconcile = domNodesByAttribute(view.contentEl, 'data-intake-control', `reconcile:${planId}`)[0];
  assert.ok(reconcile);
  assert.equal(reconcile.disabled, true);
  await assert.rejects(
    () => plugin.reconcileIntakePlan(planId, SHA_A),
    (error) => error.code === 'pending_receipt',
  );
  assert.equal(reads, 0, 'a pending apply for another digest cannot reach the reconciliation request');
});

test('P2 post-reconcile inspect_plan remains visible as an unresolved original apply', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { restoreState: 'complete' });
  const planId = 'd'.repeat(64);
  const plan = {
    planId,
    planSha256: SHA_A,
    operation: 'create',
    candidateId: SHA_B,
    recordId: 'record-synthetic',
    revisionBefore: 0,
    revisionAfter: 1,
    fieldsAfter: { title: '合成论文' },
    category: '合成分类',
    changes: [],
    target: 'Records/record-synthetic/rev-1.json',
    backup: 'Backups/plan-inspect-after-reconcile',
    status: 'partial',
    approval: { planSha256: SHA_A, approvedAt: '2026-12-01T00:00:00Z' },
    execution: { status: 'partial' },
    duplicate: false,
  };
  intake.plans = [plan];
  intake.planDetails.set(planId, plan);
  const signature = 'original-apply-unresolved';
  const record = {
    signature,
    key: 'original-apply-key',
    path: `/v1/intake/intake-1/plans/${planId}/apply`,
    body: { workspace_id: 'workspace-1', plan_sha256: SHA_A },
    action: 'apply',
    label: '执行计划',
    planId,
    workspaceId: 'workspace-1',
    intakeId: 'intake-1',
    requestStatus: 'in_progress',
    recoveryAction: 'reconcile_plan',
    planStatus: 'partial',
  };
  plugin.intakePending.set(signature, record);

  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  let confirmation = null;
  view.openConfirm = (options) => { confirmation = options; };
  plugin.reconcileIntakePlan = async () => {
    plan.status = 'applied';
    plan.execution = { status: 'applied', record_sha256: SHA_C };
    record.recoveryAction = 'inspect_plan';
    record.planStatus = 'applied';
  };
  view.openIntakeReconcile(plan);
  await confirmation.onConfirm();

  assert.equal(view.notice.kind, 'warning');
  assert.match(view.notice.text, /inspect_plan/);
  assert.match(view.notice.text, /尚未得到匹配的 recorded 回执/);
  assert.equal(plugin.intakePending.get(signature), record);
  view.contentEl.empty();
  view.renderIntakePending(view.contentEl);
  assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `replay:${signature}`).length, 0);
  assert.ok(domNodesByAttribute(view.contentEl, 'data-intake-control', `inspect-plan:${signature}`)[0]);
});

test('P2 reconcile_plan requires confirmation, then settles only from the original apply key receipt', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { restoreState: 'complete' });
  const planId = 'e'.repeat(64);
  const plan = {
    planId,
    planSha256: SHA_A,
    operation: 'create',
    candidateId: SHA_B,
    recordId: 'record-synthetic',
    revisionBefore: 0,
    revisionAfter: 1,
    fieldsAfter: { title: '部分执行的合成论文' },
    category: '合成分类',
    changes: [{ field: 'title', before: null, after: '部分执行的合成论文' }],
    target: 'Records/record-synthetic/rev-1.json',
    backup: 'Backups/plan-reconcile-request',
    status: 'partial',
    approval: { planSha256: SHA_A, approvedAt: '2026-12-01T00:00:00Z' },
    execution: { status: 'partial', relative_backup: 'Backups/plan-reconcile-request' },
    duplicate: false,
  };
  intake.plans = [plan];
  intake.planDetails.set(planId, plan);
  const applyPath = `/v1/intake/intake-1/plans/${planId}/apply`;
  const applyBody = { workspace_id: 'workspace-1', plan_sha256: SHA_A };
  const signature = T.actionSignature('POST', applyPath, applyBody);
  const pending = {
    signature,
    key: 'original-apply-key',
    path: applyPath,
    body: applyBody,
    action: 'apply',
    label: '执行已批准导入计划',
    planId,
    workspaceId: 'workspace-1',
    intakeId: 'intake-1',
    requestStatus: 'in_progress',
    recoveryAction: 'reconcile_plan',
    planStatus: 'partial',
    result: null,
  };
  plugin.intakePending.set(signature, pending);

  let planStatus = 'partial';
  const requests = [];
  const rawPlan = () => ({
    workspace_id: 'workspace-1',
    intake_id: 'intake-1',
    plan_id: planId,
    plan_sha256: SHA_A,
    operation: 'create',
    candidate_id: SHA_B,
    record_id: 'record-synthetic',
    revision_before: 0,
    revision_after: 1,
    fields_after: plan.fieldsAfter,
    category: '合成分类',
    changes: plan.changes,
    target_path: plan.target,
    backup_path: plan.backup,
    status: planStatus,
    approval: { plan_sha256: SHA_A, approved_at: '2026-12-01T00:00:00Z' },
    execution: {
      status: planStatus,
      revision_after: 1,
      record_sha256: planStatus === 'applied' ? SHA_C : null,
      relative_backup: plan.backup,
    },
  });
  await withServer((request, response) => {
    const chunks = [];
    request.on('data', (chunk) => chunks.push(chunk));
    request.on('end', () => {
      const body = Buffer.concat(chunks).toString('utf8');
      requests.push({ method: request.method, url: request.url, key: request.headers['idempotency-key'], body });
      response.writeHead(200, { 'Content-Type': 'application/json' });
      if (request.method === 'GET' && request.url === `/v1/intake/intake-1/plans/${planId}`) {
        response.end(JSON.stringify(rawPlan()));
      } else if (request.method === 'GET' && request.url === '/v1/intake/intake-1/inputs') {
        response.end(JSON.stringify({
          workspace_id: 'workspace-1', intake_id: 'intake-1', pdf_names: [], csl_names: [], truncated: false,
        }));
      } else if (request.method === 'GET' && request.url === '/v1/intake/intake-1/plans') {
        response.end(JSON.stringify({
          workspace_id: 'workspace-1',
          intake_id: 'intake-1',
          plans: [{
            workspace_id: 'workspace-1',
            intake_id: 'intake-1',
            plan_id: planId,
            plan_sha256: SHA_A,
            operation: 'create',
            candidate_id: SHA_B,
            record_id: 'record-synthetic',
            status: planStatus,
            approval: { plan_sha256: SHA_A, approved_at: '2026-12-01T00:00:00Z' },
            execution_status: planStatus,
          }],
          truncated: false,
        }));
      } else if (request.method === 'POST' && request.url === `/v1/intake/intake-1/plans/${planId}/reconcile`) {
        assert.deepEqual(JSON.parse(body), { workspace_id: 'workspace-1', plan_sha256: SHA_A });
        assert.notEqual(request.headers['idempotency-key'], pending.key, 'reconcile has its own request key');
        planStatus = 'applied';
        response.end(JSON.stringify({
          workspace_id: 'workspace-1',
          intake_id: 'intake-1',
          plan_id: planId,
          plan_sha256: SHA_A,
          status: 'applied',
          execution: { status: 'applied', revision_after: 1, record_sha256: SHA_C, relative_backup: plan.backup },
        }));
      } else if (request.method === 'GET' && request.url === `/v1/intake/intake-1/requests/${pending.key}`) {
        response.end(JSON.stringify({
          workspace_id: 'workspace-1',
          intake_id: 'intake-1',
          request_status: 'recorded',
          operation: 'apply',
          plan_id: planId,
          result: {
            workspace_id: 'workspace-1',
            intake_id: 'intake-1',
            plan_id: planId,
            plan_sha256: SHA_A,
            status: 'applied',
            revision_after: 1,
            record_sha256: SHA_C,
            relative_backup: plan.backup,
          },
        }));
      } else {
        response.writeHead(404, { 'Content-Type': 'application/json' });
        response.end(JSON.stringify({ error: 'not_found' }));
      }
    });
  }, async (port) => {
    plugin.session.port = port;
    const view = new pluginModule.RlaWorkbenchView({}, plugin);
    let confirmation = null;
    view.openConfirm = (options) => { confirmation = options; };
    view.renderIntakePlans(view.contentEl, intake);
    const reconcile = domNodesByAttribute(view.contentEl, 'data-intake-control', `reconcile:${planId}`)[0];
    assert.ok(reconcile, 'the service-authorized plan reconciliation is reachable');
    assert.equal(reconcile.disabled, false);
    reconcile.click();
    assert.equal(confirmation.confirmText, '确认对账');
    assert.match(confirmation.details, /"category": "合成分类"/);
    assert.equal(requests.length, 0, 'opening the confirmation issues no HTTP request');

    await confirmation.onConfirm();
    assert.equal(plugin.intakePending.size, 0, 'the original apply key settles only after its GET returns recorded');
    assert.equal(plugin.keys.has(signature), false);
    assert.equal(plugin.intake.planDetails.get(planId).status, 'applied');
    assert.equal(plugin.intake.planDetails.get(planId).execution.record_sha256, SHA_C);
    assert.deepEqual(requests.filter((item) => item.method === 'POST').map((item) => item.url), [
      `/v1/intake/intake-1/plans/${planId}/reconcile`,
    ]);
    assert.ok(requests.some((item) => item.method === 'GET' && item.url === `/v1/intake/intake-1/requests/${pending.key}`));
    assert.equal(requests.some((item) => item.method === 'POST' && item.url === applyPath), false);
  });
});

test('a recorded P2 apply receipt is adopted without resending an already written request', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { restoreState: 'complete' });
  const planId = 'f'.repeat(64);
  const planSha = SHA_A;
  const initialPlan = {
    planId,
    planSha256: planSha,
    operation: 'create',
    candidateId: SHA_B,
    recordId: 'record-synthetic',
    revisionBefore: 0,
    revisionAfter: 1,
    fieldsAfter: { title: '已冻结论文' },
    category: '合成分类',
    changes: [{ field: 'title', before: null, after: '已冻结论文' }],
    target: 'Records/record-synthetic/rev-1.json',
    backup: 'Backups/plan-recorded',
    status: 'approved',
    approval: { planSha256: planSha, approvedAt: '2026-12-01T00:00:00Z' },
    execution: null,
    duplicate: false,
  };
  intake.plans = [initialPlan];
  intake.planDetails.set(planId, initialPlan);
  const posts = [];
  let receiptKey = null;
  await withServer((request, response) => {
    if (request.method === 'POST') {
      request.resume();
      request.on('end', () => {
        posts.push({ path: request.url, key: request.headers['idempotency-key'] });
        receiptKey = request.headers['idempotency-key'];
        response.destroy();
      });
      return;
    }
    if (request.method === 'GET' && request.url === `/v1/intake/intake-1/requests/${receiptKey}`) {
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify({
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        request_status: 'recorded',
        operation: 'apply',
        plan_id: planId,
        result: {
          workspace_id: 'workspace-1',
          intake_id: 'intake-1',
          plan_id: planId,
          plan_sha256: planSha,
          status: 'applied',
          revision_after: 1,
          record_sha256: SHA_C,
          relative_backup: 'Backups/plan-recorded',
        },
      }));
      return;
    }
    if (request.method === 'GET' && request.url === `/v1/intake/intake-1/plans/${planId}`) {
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify({
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        plan_id: planId,
        plan_sha256: planSha,
        operation: 'create',
        candidate_id: SHA_B,
        record_id: 'record-synthetic',
        revision_before: 0,
        revision_after: 1,
        fields_after: { title: '已冻结论文' },
        category: '合成分类',
        changes: [{ field: 'title', before: null, after: '已冻结论文' }],
        target_path: 'Records/record-synthetic/rev-1.json',
        backup_path: 'Backups/plan-recorded',
        status: 'applied',
        approval: { plan_sha256: planSha, approved_at: '2026-12-01T00:00:00Z' },
        execution: {
          status: 'applied',
          revision_after: 1,
          record_sha256: SHA_C,
          relative_backup: 'Backups/plan-recorded',
        },
      }));
      return;
    }
    response.writeHead(404, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({ error: 'not_found' }));
  }, async (port) => {
    plugin.session.port = port;
    const path = '/v1/intake/intake-1/plans/plan-recorded/apply';
    const body = { workspace_id: 'workspace-1', plan_sha256: planSha };
    await assert.rejects(
      () => plugin.postIntakeJson(path, body, { action: 'apply', label: '执行计划', planId }),
      (error) => error.code === 'network',
    );
    const record = Array.from(plugin.intakePending.values())[0];
    assert.ok(record);
    assert.equal(record.requestStatus, 'unqueried');

    await plugin.queryIntakeReceipt(record.signature);
    assert.equal(posts.length, 1, 'recorded success is recovered with GET and never replayed');
    assert.equal(plugin.intakePending.size, 0);
    assert.equal(plugin.keys.has(record.signature), false);
    const recovered = plugin.intake.planDetails.get(planId);
    assert.equal(recovered.status, 'applied');
    assert.equal(recovered.execution.record_sha256, SHA_C);
    assert.equal(recovered.execution.relative_backup, 'Backups/plan-recorded');

    const view = new pluginModule.RlaWorkbenchView({}, plugin);
    view.renderIntakePlans(view.contentEl, plugin.intake);
    assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `reconcile:${planId}`).length, 0);
    assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `apply:${planId}`).length, 0);
  });
});

test('P2 incomplete or unsafe frozen plan content stays visible as incomplete and blocks every write gate', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { restoreState: 'complete' });
  const planId = 'c'.repeat(64);
  const planSha = SHA_A;
  const rawBase = {
    workspace_id: 'workspace-1',
    intake_id: 'intake-1',
    plan_id: planId,
    plan_sha256: planSha,
    operation: 'create',
    candidate_id: SHA_B,
    record_id: 'record-incomplete',
    revision_before: 0,
    revision_after: 1,
    fields_after: { title: '合成标题' },
    category: '合成分类',
    changes: [{ field: 'title', before: null, after: '合成标题' }],
    target_path: 'Records/record-incomplete/rev-1.json',
    backup_path: 'Backups/plan-incomplete',
    status: 'planned',
    approval: null,
    execution: null,
  };
  const tooLong = {
    ...rawBase,
    fields_after: { title: 'x'.repeat(T.MAX_RESPONSE_BYTES + 1024) },
  };
  const unsafe = {
    ...rawBase,
    fields_after: { title: '安全合成标题', api_token: 'synthetic-secret-value' },
  };
  const omit = (value, key) => {
    const copy = { ...value };
    delete copy[key];
    return copy;
  };
  const missingReviewFields = [
    omit(rawBase, 'fields_after'),
    omit(rawBase, 'changes'),
    omit(rawBase, 'category'),
    omit(rawBase, 'operation'),
    omit(rawBase, 'candidate_id'),
    omit(rawBase, 'record_id'),
    omit(rawBase, 'revision_before'),
    omit(rawBase, 'revision_after'),
    omit(rawBase, 'status'),
    omit(rawBase, 'approval'),
    omit(rawBase, 'execution'),
  ];
  const invalidTargetPaths = [
    '',
    '   ',
    'Records/record./rev-1.json',
    'Records/record /rev-1.json',
    'Records/record:stream/rev-1.json',
    'Records/con.txt/rev-1.json',
    'Records/COM1/rev-1.json',
    'Records/COM¹/rev-1.json',
    'Records/LPT².txt/rev-1.json',
    'Records/a?b/rev-1.json',
    'Records//record/rev-1.json',
  ];
  const invalidBackupPaths = [
    '',
    '   ',
    'Backups/plan.',
    'Backups/plan ',
    'Backups/plan:metadata',
    'Backups/NUL.json',
    'Backups/COM³',
    'Backups/LPT1',
    'Backups/a|b',
    'Backups//plan',
  ];
  const anomalies = [
    tooLong,
    unsafe,
    { ...rawBase, fields_after: { title: Number.POSITIVE_INFINITY } },
    { ...rawBase, fields_after: { title: '合成标题' }, target_path: '../outside/record.json' },
    { ...rawBase, target_path: null },
    omit(rawBase, 'target_path'),
    { ...rawBase, target_path: 'C:\\outside\\record.json' },
    { ...rawBase, backup_path: null },
    omit(rawBase, 'backup_path'),
    { ...rawBase, backup_path: '../outside/backup' },
    ...missingReviewFields,
    ...invalidTargetPaths.map((target_path) => ({ ...rawBase, target_path })),
    ...invalidBackupPaths.map((backup_path) => ({ ...rawBase, backup_path })),
  ];
  const incompletePlans = [];
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.render = () => {};
  view.openConfirm = () => assert.fail('incomplete plan data must not open a write confirmation');

  for (const [anomalyIndex, rawPlan] of anomalies.entries()) {
    plugin.intakeGetJson = async () => rawPlan;
    const plan = await plugin.readIntakePlan(planId);
    incompletePlans.push(plan);
    assert.equal(plan.displayComplete, false);
    const preview = view.intakePlanSummary(plan);
    assert.equal(preview.complete, false);
    assert.match(preview.error, /完整|缺失|异常|敏感|上限/);
    if (rawPlan === unsafe) {
      assert.doesNotMatch(JSON.stringify(plan.fieldsAfter), /synthetic-secret-value/);
      assert.match(JSON.stringify(plan.fieldsAfter), /已隐藏/);
    }

    view.openIntakeApprove(plan);
    const approved = { ...plan, status: 'approved', approval: { planSha256: planSha } };
    view.openIntakeApply(approved);
    view.openIntakeReconcile({ ...approved, status: 'partial', execution: { status: 'partial' } });

    intake.plans = [plan];
    intake.planDetails = new Map([[planId, plan]]);
    view.contentEl.empty();
    view.renderIntakePlans(view.contentEl, intake);
    const approve = domNodesByAttribute(view.contentEl, 'data-intake-control', `approve:${planId}`)[0];
    if (approve) {
      assert.equal(approve.disabled, true, 'the card disables approval when frozen content is incomplete');
    }

    intake.plans = [approved];
    intake.planDetails = new Map([[planId, approved]]);
    view.contentEl.empty();
    view.renderIntakePlans(view.contentEl, intake);
    const apply = domNodesByAttribute(view.contentEl, 'data-intake-control', `apply:${planId}`)[0];
    assert.ok(apply);
    assert.equal(apply.disabled, true, 'the card disables execution when frozen content is incomplete');

    const partial = { ...approved, status: 'partial', execution: { status: 'partial' } };
    intake.plans = [partial];
    intake.planDetails = new Map([[planId, partial]]);
    view.contentEl.empty();
    view.renderIntakePlans(view.contentEl, intake);
    const reconcile = domNodesByAttribute(view.contentEl, 'data-intake-control', `reconcile:${planId}`)[0];
    assert.ok(reconcile);
    assert.equal(reconcile.disabled, true, 'the card disables reconciliation when the full plan cannot be reviewed');
    assert.ok(domNodesByAttribute(view.contentEl, 'data-intake-control', `read-plan:${planId}`)[0], 'incomplete details retain a read-only refresh path');

    const withoutCompletenessMarker = { ...plan, displayComplete: undefined, displayProblem: null };
    if (anomalyIndex >= 4) {
      view.openConfirm = () => assert.fail(`incomplete required plan data ${anomalyIndex} must not open approval confirmation`);
      view.openIntakeApprove(withoutCompletenessMarker);
    }
    view.openConfirm = () => assert.fail('incomplete plan data must not open a write confirmation');
  }

  for (const invalidIdentity of [
    omit(rawBase, 'plan_id'),
    omit(rawBase, 'plan_sha256'),
  ]) {
    plugin.intakeGetJson = async () => invalidIdentity;
    await assert.rejects(
      () => plugin.readIntakePlan(planId),
      (error) => error.code === 'invalid_response',
      'a plan without its identity or digest is rejected before it can be reviewed',
    );
  }

  const completePlan = {
    planId,
    planSha256: planSha,
    operation: 'create',
    candidateId: SHA_B,
    recordId: 'record-incomplete',
    revisionBefore: 0,
    revisionAfter: 1,
    fieldsAfter: { title: '完整缓存计划' },
    category: '合成分类',
    changes: [{ field: 'title', before: null, after: '完整缓存计划' }],
    target: 'Records/record-incomplete/rev-1.json',
    backup: 'Backups/plan-incomplete',
    status: 'planned',
    approval: null,
    execution: null,
  };
  plugin.intakeGetJson = async () => tooLong;
  const attemptedRequests = [];
  await withServer((request, response) => {
    attemptedRequests.push({ method: request.method, url: request.url });
    request.resume();
    response.writeHead(503, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({ error: 'unexpected_request' }));
  }, async (port) => {
    plugin.session.port = port;
    for (const operation of ['approve', 'apply', 'reconcile']) {
      const cachedPlan = {
        ...completePlan,
        status: operation === 'reconcile' ? 'partial' : 'approved',
        approval: operation === 'approve' ? null : { planSha256: planSha },
        execution: operation === 'reconcile' ? { status: 'partial' } : null,
      };
      intake.plans = [cachedPlan];
      intake.planDetails = new Map([[planId, cachedPlan]]);
      await assert.rejects(
        () => operation === 'approve'
          ? plugin.approveIntakePlan(planId, planSha)
          : operation === 'apply'
            ? plugin.applyIntakePlan(planId, planSha)
            : plugin.reconcileIntakePlan(planId, planSha),
        (error) => error.code === 'plan_incomplete',
      );
    }

    await assert.rejects(
      () => plugin.postIntakeJson(
        `/v1/intake/intake-1/plans/${planId}/apply`,
        { workspace_id: 'workspace-1', plan_sha256: planSha },
        { action: 'apply', label: '执行计划', planId },
      ),
      (error) => error.code === 'plan_incomplete',
    );
    for (const [index, plan] of incompletePlans.entries()) {
      if (index < 4) continue;
      const unmarkedPlan = { ...plan, displayComplete: undefined, displayProblem: null };
      intake.planDetails = new Map([[planId, unmarkedPlan]]);
      for (const action of ['approve', 'apply', 'reconcile']) {
        await assert.rejects(
          () => plugin.postIntakeJson(
            `/v1/intake/intake-1/plans/${planId}/${action}`,
            { workspace_id: 'workspace-1', plan_sha256: planSha },
            { action, label: action, planId },
          ),
          (error) => error.code === 'plan_incomplete',
          `the shared POST gate rejects incomplete review data for ${action} before HTTP`,
        );
      }
    }
    assert.ok(incompletePlans.every((plan) => plan.displayComplete === false));
    assert.deepEqual(attemptedRequests, [], 'the centralized POST boundary rejects before HTTP');
  });
});

test('P2 complete frozen plans with safe target and backup paths can open approval confirmation', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { restoreState: 'complete' });
  const planId = 'b'.repeat(64);
  const rawPlan = {
    workspace_id: 'workspace-1',
    intake_id: 'intake-1',
    plan_id: planId,
    plan_sha256: SHA_A,
    operation: 'create',
    candidate_id: SHA_B,
    record_id: 'record-complete',
    revision_before: 0,
    revision_after: 1,
    fields_after: { title: '完整合成书目' },
    changes: [{ field: 'title', before: null, after: '完整合成书目' }],
    category: '合成分类',
    target_path: 'Records\\中文 研究/rev-1.json',
    backup_path: 'Backups\\计划 2',
    status: 'planned',
    approval: null,
    execution: null,
  };
  plugin.intakeGetJson = async () => rawPlan;
  const plan = await plugin.readIntakePlan(planId);
  assert.equal(plan.displayComplete, true);
  assert.equal(plan.target, 'Records/中文 研究/rev-1.json');
  assert.equal(plan.backup, 'Backups/计划 2');

  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  let confirmation = null;
  view.openConfirm = (options) => { confirmation = options; };
  view.openIntakeApprove(plan);
  assert.ok(confirmation, 'a complete plan with safe target and backup paths remains approvable');
  assert.match(confirmation.details, /Records\/中文 研究\/rev-1\.json/);
  assert.match(confirmation.details, /Backups\/计划 2/);

  intake.plans = [plan];
  intake.planDetails = new Map([[planId, plan]]);
  view.renderIntakePlans(view.contentEl, intake);
  assert.ok(domNodesByAttribute(view.contentEl, 'data-intake-control', `read-plan:${planId}`)[0], 'complete plans retain refresh details');
});

test('P2 applied receipt fields are retained and a successful plan has no reconcile action', () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin);
  const plan = {
    planId: 'plan-applied',
    planSha256: SHA_A,
    operation: 'create',
    candidateId: SHA_B,
    recordId: 'record-synthetic',
    revisionBefore: 0,
    revisionAfter: 1,
    fieldsAfter: { title: '合成论文' },
    category: '合成分类',
    changes: [{ field: 'title', before: null, after: '合成论文' }],
    target: 'Records/record-synthetic/rev-1.json',
    backup: 'Backups/plan-applied',
    status: 'approved',
    approval: { planSha256: SHA_A, approvedAt: '2026-12-01T00:00:00Z' },
    execution: null,
    duplicate: false,
  };
  intake.plans = [plan];
  intake.planDetails.set(plan.planId, plan);
  const receipt = plugin.intakeMutationValue({
    workspace_id: 'workspace-1',
    intake_id: 'intake-1',
    plan_id: plan.planId,
    plan_sha256: SHA_A,
    status: 'applied',
    revision_after: 1,
    record_sha256: SHA_C,
    relative_backup: 'Backups/plan-applied',
  }, 'apply', 'workspace-1', 'intake-1', {
    planId: plan.planId,
    body: { plan_sha256: SHA_A },
  });
  assert.equal(receipt.status, 'applied');
  assert.equal(receipt.execution.status, 'applied');
  assert.equal(receipt.execution.revision_after, 1);
  assert.equal(receipt.execution.record_sha256, SHA_C);
  assert.equal(receipt.execution.relative_backup, 'Backups/plan-applied');
  plugin.storeIntakeMutation({
    action: 'apply',
    workspaceId: 'workspace-1',
    intakeId: 'intake-1',
  }, receipt);

  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  let confirmation = null;
  view.openConfirm = (options) => { confirmation = options; };
  view.openIntakeApply(plan);
  assert.match(confirmation.details, /"category": "合成分类"/);
  view.renderIntakePlans(view.contentEl, plugin.intake);
  assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `reconcile:${plan.planId}`).length, 0);
  assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `approve:${plan.planId}`).length, 0);
  assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `apply:${plan.planId}`).length, 0);
  assert.ok(domTextNodes(view.contentEl).includes('applied'));
  assert.ok(domTextNodes(view.contentEl).some((text) => text.includes('执行回执')));
});

test('P2 list refresh keeps frozen fields and category while applying newer approval and execution state', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin);
  const detail = {
    planId: 'plan-refresh',
    planSha256: SHA_A,
    operation: 'create',
    candidateId: SHA_B,
    recordId: 'record-synthetic',
    revisionBefore: 0,
    revisionAfter: 1,
    fieldsAfter: { title: '冻结标题', DOI: '10.5555/example' },
    category: '合成分类',
    changes: [{ field: 'title', before: null, after: '冻结标题' }],
    target: 'Records/record-synthetic/rev-1.json',
    backup: 'Backups/plan-refresh',
    status: 'planned',
    approval: null,
    execution: null,
    duplicate: false,
  };
  intake.plans = [detail];
  intake.planDetails.set(detail.planId, detail);
  plugin.intakeGetJson = async (path) => {
    if (path === '/v1/intake/intake-1/inputs') {
      return {
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        pdf_names: [],
        csl_names: [],
        truncated: false,
      };
    }
    if (path === '/v1/intake/intake-1/plans') {
      return {
        workspace_id: 'workspace-1',
        intake_id: 'intake-1',
        plans: [{
          workspace_id: 'workspace-1',
          intake_id: 'intake-1',
          plan_id: detail.planId,
          plan_sha256: SHA_A,
          operation: 'create',
          candidate_id: SHA_B,
          record_id: 'record-synthetic',
          status: 'applied',
          approval: { plan_sha256: SHA_A, approved_at: '2026-12-01T00:00:00Z' },
          execution_status: 'applied',
        }],
        truncated: false,
      };
    }
    throw new Error(`Unexpected intake GET ${path}`);
  };

  assert.equal(await plugin.readIntakeLists(plugin.session, intake.intakeId), true);
  const refreshed = plugin.intake.planDetails.get(detail.planId);
  assert.ok(refreshed);
  assert.deepEqual(refreshed.fieldsAfter, detail.fieldsAfter, 'frozen values survive list refresh');
  assert.deepEqual(refreshed.changes, detail.changes);
  assert.equal(refreshed.category, '合成分类', 'the chosen category survives a summary without category projection');
  assert.equal(refreshed.status, 'applied', 'the newer list status replaces the stale detail status');
  assert.equal(refreshed.approval.planSha256, SHA_A, 'the current list approval replaces stale approval state');
  assert.equal(refreshed.execution.status, 'applied', 'execution_status is retained as the latest execution state');

  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.renderIntakePlans(view.contentEl, plugin.intake);
  assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `reconcile:${detail.planId}`).length, 0);
  assert.match(view.intakePlanSummary(refreshed).text, /"category": "合成分类"/);

  const refresh = domNodesByAttribute(view.contentEl, 'data-intake-control', `read-plan:${detail.planId}`)[0];
  assert.ok(refresh, 'a complete plan still has a read-only refresh action');
  assert.equal(refresh.disabled, false);
  const reads = [];
  plugin.intakeGetJson = async (path) => {
    reads.push(path);
    return {
      workspace_id: 'workspace-1',
      intake_id: 'intake-1',
      plan_id: detail.planId,
      plan_sha256: SHA_A,
      operation: 'create',
      candidate_id: SHA_B,
      record_id: 'record-synthetic',
      revision_before: 0,
      revision_after: 1,
      fields_after: detail.fieldsAfter,
      category: '合成分类',
      changes: detail.changes,
      target_path: detail.target,
      backup_path: detail.backup,
      status: 'applied',
      approval: { plan_sha256: SHA_A, approved_at: '2026-12-01T00:00:00Z' },
      execution: { status: 'applied', revision_after: 1, record_sha256: SHA_C },
    };
  };
  plugin.postIntakeJson = async () => assert.fail('refreshing a plan must never POST');
  let readAction = null;
  view.runAction = (fn) => { readAction = fn(); return readAction; };
  refresh.click();
  await readAction;
  assert.deepEqual(reads, ['/v1/intake/intake-1/plans/plan-refresh']);
  assert.equal(plugin.intake.planDetails.get(detail.planId).status, 'applied');

  plugin.busy = 1;
  view.contentEl.empty();
  view.renderIntakePlans(view.contentEl, plugin.intake);
  assert.equal(
    domNodesByAttribute(view.contentEl, 'data-intake-control', `read-plan:${detail.planId}`)[0].disabled,
    true,
    'plan detail refresh is disabled while another request is busy',
  );
  plugin.busy = 0;
  plugin.state = 'offline';
  view.contentEl.empty();
  view.renderIntakePlans(view.contentEl, plugin.intake);
  assert.equal(
    domNodesByAttribute(view.contentEl, 'data-intake-control', `read-plan:${detail.planId}`)[0].disabled,
    true,
    'plan detail refresh is disabled while disconnected',
  );
});

test('P2 partial execution exposes only the separately confirmed reconcile action', async () => {
  const plugin = makePlugin();
  const intake = bindIntake(plugin, { restoreState: 'complete' });
  const plan = {
    planId: 'plan-partial',
    planSha256: SHA_A,
    operation: 'create',
    candidateId: SHA_B,
    recordId: 'record-synthetic',
    revisionBefore: 0,
    revisionAfter: 1,
    fieldsAfter: { title: '合成论文' },
    category: '合成分类',
    changes: [{ field: 'title', before: null, after: '合成论文' }],
    target: 'Records/record-synthetic/rev-1.json',
    backup: 'Backups/plan-partial',
    status: 'partial',
    approval: { planSha256: SHA_A, approvedAt: '2026-12-01T00:00:00Z' },
    execution: { status: 'partial', relative_backup: 'Backups/plan-partial' },
    duplicate: false,
  };
  intake.plans = [plan];
  intake.planDetails.set(plan.planId, plan);
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  let confirmation = null;
  view.openConfirm = (options) => { confirmation = options; };
  let reconcileCalls = 0;
  plugin.reconcileIntakePlan = async (planId, planSha256) => {
    reconcileCalls += 1;
    assert.equal(planId, plan.planId);
    assert.equal(planSha256, SHA_A);
  };
  view.renderIntakePlans(view.contentEl, intake);
  const reconcile = domNodesByAttribute(view.contentEl, 'data-intake-control', `reconcile:${plan.planId}`)[0];
  assert.ok(reconcile);
  assert.equal(reconcile.disabled, false);
  assert.equal(domNodesByAttribute(view.contentEl, 'data-intake-control', `apply:${plan.planId}`).length, 0);
  reconcile.click();
  assert.equal(reconcileCalls, 0, 'opening the confirmation cannot write');
  assert.equal(confirmation.confirmText, '确认对账');
  assert.match(confirmation.details, /"category": "合成分类"/);
  await confirmation.onConfirm();
  assert.equal(reconcileCalls, 1, 'the separate confirmation invokes exactly one reconcile action');
});

test('connect verifies the Vault marker and reads snapshot and tasks', async () => {
  const plugin = makePlugin();
  plugin.state = 'offline';
  plugin.data = null;
  plugin.session = null;
  plugin.app.vault.adapter = rootLayoutAdapter();
  const seen = [];
  await withServer((request, response) => {
    seen.push({ url: request.url, authHeader: request.headers['authorization'] });
    if (request.url === '/v1/intake') {
      response.writeHead(404, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify({ error: 'not_found' }));
      return;
    }
    response.writeHead(200, { 'Content-Type': 'application/json' });
    if (request.url === '/v1/snapshot') response.end(JSON.stringify(apiSnapshotBody()));
    else if (request.url === '/v1/tasks') response.end(JSON.stringify({ tasks: [] }));
    else response.end(JSON.stringify({ error: 'not_found' }));
  }, async (port) => {
    await plugin.connect({ port, token: TOKEN });
  });
  assert.equal(plugin.state, 'online');
  assert.equal(plugin.markerOk, true);
  assert.equal(plugin.contentPrefix, '');
  assert.equal(plugin.session.workspaceId, 'workspace-1');
  assert.equal(plugin.session.token, TOKEN);
  assert.equal(plugin.intake.availability, 'unbound', 'a legacy service 404 leaves P2 unavailable and the P1 connection intact');
  assert.equal(plugin.data.envelope.activeBatch, BATCH_ID);
  assert.equal(plugin.data.envelope.snapshot.papers[0].id, 'p1');
  assert.deepEqual(plugin.data.tasks, []);
  assert.deepEqual(seen.map((entry) => entry.url).sort(), ['/v1/intake', '/v1/snapshot', '/v1/tasks']);
  for (const entry of seen) assert.equal(entry.authHeader, `Bearer ${TOKEN}`);
});

test('connect reconciles a pending publication check only for the authenticated workspace', async () => {
  for (const checkWorkspaceId of ['workspace-1', 'workspace-other']) {
    const plugin = makePlugin();
    plugin.state = 'offline';
    plugin.session = null;
    plugin.app.vault.adapter = rootLayoutAdapter('workspace-1');
    const pendingCheck = {
      workspaceId: checkWorkspaceId,
      taskId: 'publish-task',
      attemptId: 'attempt-1',
      batchId: BATCH_ID,
      status: 'pending',
      observedBatch: null,
      lastError: 'read failed',
    };
    plugin.storePublicationCheck(pendingCheck);
    const cachedPublish = makeTask({
      id: 'publish-task',
      kind: 'publish',
      status: 'succeeded',
      attemptId: 'attempt-1',
    });
    plugin.data.tasks = [cachedPublish];

    await withServer((request, response) => {
      response.writeHead(200, { 'Content-Type': 'application/json' });
      if (request.url === '/v1/snapshot') {
        const snapshot = apiSnapshotBody('workspace-1');
        snapshot.active_batch = 'f'.repeat(32);
        response.end(JSON.stringify(snapshot));
      } else if (request.url === '/v1/tasks') {
        response.end(JSON.stringify({ tasks: [] }));
      } else {
        response.end(JSON.stringify({ error: 'not_found' }));
      }
    }, async (port) => {
      await plugin.connect({ port, token: TOKEN });
    });

    assert.equal(plugin.data.envelope.activeBatch, 'f'.repeat(32));
    if (checkWorkspaceId === 'workspace-1') {
      assert.equal(plugin.publicationCheck, null);
      assert.equal(plugin.taskById('publish-task').status, 'succeeded');
      assert.ok(plugin.data.taskWarnings.some((warning) => /已保留其本机成功回执/.test(warning)));
    } else {
      assert.equal(plugin.getPublicationCheck(checkWorkspaceId), pendingCheck, 'a successful read in another workspace cannot clear this check');
      assert.equal(plugin.taskById('publish-task'), null, 'a check for another workspace cannot preserve its cached task');
    }
  }
});

test('connect settles a lost publish run only after reading the latest identity-bound snapshot', async () => {
  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter();
  const approved = makeTask({
    status: 'approved',
    plan: { ...makeTask().plan, batch_id: BATCH_ID },
  });
  const succeeded = makeTask({ status: 'succeeded', plan: approved.plan });
  plugin.data.tasks = [approved];
  const signature = rememberPendingRun(plugin, approved);
  plugin.state = 'offline';
  plugin.session = null;

  const reads = [];
  let snapshotReads = 0;
  await withServer((request, response) => {
    reads.push(request.url);
    if (request.url === '/v1/intake') {
      response.writeHead(404, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify({ error: 'not_found' }));
      return;
    }
    response.writeHead(200, { 'Content-Type': 'application/json' });
    if (request.url === '/v1/snapshot') {
      const snapshot = apiSnapshotBody();
      snapshot.active_batch = snapshotReads++ === 0 ? 'a'.repeat(32) : 'e'.repeat(32);
      response.end(JSON.stringify(snapshot));
    } else if (request.url === '/v1/tasks') {
      response.end(JSON.stringify({ tasks: [rawTaskResponse(succeeded)] }));
    } else {
      response.end(JSON.stringify({ error: 'not_found' }));
    }
  }, async (port) => {
    await plugin.connect({ port, token: TOKEN });
  });

  assert.deepEqual(reads, ['/v1/snapshot', '/v1/tasks', '/v1/snapshot', '/v1/intake']);
  assert.equal(plugin.data.envelope.activeBatch, 'e'.repeat(32));
  assert.equal(plugin.taskById('task-1').status, 'succeeded');
  assert.equal(plugin.publicationCheck, null);
  assert.equal(plugin.pending.has(signature), false);
  assert.equal(plugin.keys.has(signature), false);
});

test('failed connect keeps a cached publication check visible and same-workspace reconnect clears it', async () => {
  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter();
  const approved = makeTask({
    status: 'approved',
    plan: { ...makeTask().plan, batch_id: BATCH_ID },
  });
  const succeeded = makeTask({ status: 'succeeded', plan: approved.plan });
  plugin.data.tasks = [approved];
  const signature = rememberPendingRun(plugin, approved);
  assert.equal(plugin.disconnect(), true);

  let snapshotReads = 0;
  let failFinalSnapshot = true;
  const requests = [];
  await withServer((request, response) => {
    requests.push({ method: request.method, url: request.url });
    if (request.url === '/v1/intake') {
      response.writeHead(404, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify({ error: 'not_found' }));
      return;
    }
    if (request.url === '/v1/snapshot') {
      snapshotReads += 1;
      if (failFinalSnapshot && snapshotReads === 2) {
        response.writeHead(503, { 'Content-Type': 'application/json' });
        response.end(JSON.stringify({ error: 'snapshot_unavailable' }));
        return;
      }
      const snapshot = apiSnapshotBody();
      snapshot.active_batch = snapshotReads % 2 === 1 ? 'a'.repeat(32) : 'e'.repeat(32);
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify(snapshot));
      return;
    }
    response.writeHead(200, { 'Content-Type': 'application/json' });
    if (request.url === '/v1/tasks') response.end(JSON.stringify({ tasks: [rawTaskResponse(succeeded)] }));
    else response.end(JSON.stringify({ error: 'not_found' }));
  }, async (port) => {
    await assert.rejects(
      () => plugin.connect({ port, token: TOKEN }),
      (error) => error.code === 'http_error',
    );
    assert.equal(plugin.session, null, 'a failed final snapshot does not retain the token or session');
    assert.equal(plugin.state, 'offline');
    assert.equal(plugin.taskById('task-1').status, 'succeeded');
    assert.equal(plugin.publicationCheck.workspaceId, 'workspace-1');
    assert.equal(plugin.publicationCheck.taskId, 'task-1');
    assert.equal(plugin.pending.has(signature), false, 'the proven run receipt is settled');
    assert.equal(plugin.keys.has(signature), false);

    const view = new pluginModule.RlaWorkbenchView({}, plugin);
    view.render();
    const offlineText = domTextNodes(view.contentEl).join('\n');
    assert.match(offlineText, /活动批次待核对/);
    assert.match(offlineText, /task-1/);
    assert.match(offlineText, /attempt-1/);
    assert.match(offlineText, new RegExp(BATCH_ID));
    assert.match(offlineText, /请使用上方连接表单重新连接同一工作区/);
    assert.equal(
      domNodesByTag(view.contentEl, 'button').some((button) => button.text === '只读刷新批次'),
      false,
      'without a session the banner offers no refresh operation',
    );

    const cachedEnvelope = plugin.data.envelope;
    plugin.data.envelope = { ...cachedEnvelope, workspaceId: 'workspace-other' };
    view.render();
    assert.ok(
      domTextNodes(view.contentEl).some((text) => text.includes('活动批次待核对')),
      'the matching marker and verified success record remain sufficient when another workspace replaced the shared cache',
    );
    plugin.data.envelope = cachedEnvelope;

    failFinalSnapshot = false;
    await plugin.connect({ port, token: TOKEN });
    assert.equal(plugin.session.workspaceId, 'workspace-1');
    assert.equal(plugin.data.envelope.activeBatch, 'e'.repeat(32));
    assert.equal(plugin.publicationCheck, null);
    view.render();
    assert.equal(
      domTextNodes(view.contentEl).some((text) => text.includes('活动批次待核对')),
      false,
      'a same-workspace reconnect with a verified latest batch clears the warning',
    );
  });

  assert.deepEqual(requests, [
    { method: 'GET', url: '/v1/snapshot' },
    { method: 'GET', url: '/v1/tasks' },
    { method: 'GET', url: '/v1/snapshot' },
    { method: 'GET', url: '/v1/snapshot' },
    { method: 'GET', url: '/v1/tasks' },
    { method: 'GET', url: '/v1/snapshot' },
    { method: 'GET', url: '/v1/intake' },
  ]);
});

test('a different Vault marker hides another workspace publication check after failed reconnect', async () => {
  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter('workspace-1');
  const approved = makeTask({
    status: 'approved',
    plan: { ...makeTask().plan, batch_id: BATCH_ID },
  });
  const succeeded = makeTask({ status: 'succeeded', plan: approved.plan });
  plugin.data.tasks = [approved];
  const signature = rememberPendingRun(plugin, approved);
  assert.equal(plugin.disconnect(), true);

  const requests = [];
  let snapshotReads = 0;
  await withServer((request, response) => {
    requests.push({ method: request.method, url: request.url });
    if (request.url === '/v1/snapshot' && snapshotReads++ === 0) {
      const snapshot = apiSnapshotBody('workspace-1');
      snapshot.active_batch = 'a'.repeat(32);
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify(snapshot));
      return;
    }
    if (request.url === '/v1/tasks') {
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify({ tasks: [rawTaskResponse(succeeded)] }));
      return;
    }
    response.writeHead(503, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({ error: 'snapshot_unavailable' }));
  }, async (port) => {
    await assert.rejects(
      () => plugin.connect({ port, token: TOKEN }),
      (error) => error.code === 'http_error',
    );
    assert.equal(plugin.publicationCheck.workspaceId, 'workspace-1');
    assert.equal(plugin.taskById('task-1').status, 'succeeded');
    assert.equal(plugin.pending.has(signature), false, 'the read task settles the lost run receipt');

    plugin.app.vault.adapter = rootLayoutAdapter('workspace-2');
    await assert.rejects(
      () => plugin.connect({ port, token: TOKEN }),
      (error) => error.code === 'http_error',
    );
    assert.equal(plugin.session, null, 'a failed connection to the newly marked workspace keeps no token');
    assert.equal(plugin.getPublicationCheck('workspace-1').workspaceId, 'workspace-1', 'the old workspace receipt stays in memory');
    assert.equal(plugin.data.envelope.workspaceId, 'workspace-1');

    const view = new pluginModule.RlaWorkbenchView({}, plugin);
    view.render();
    assert.equal(
      domTextNodes(view.contentEl).some((text) => text.includes('活动批次待核对')),
      false,
      'the confirmed workspace-2 marker masks workspace-1 receipt details',
    );

    plugin.app.vault.adapter = rootLayoutAdapter('workspace-1');
    await assert.rejects(
      () => plugin.connect({ port, token: TOKEN }),
      (error) => error.code === 'http_error',
    );
    view.render();
    const returnedToWorkspaceText = domTextNodes(view.contentEl).join('\n');
    assert.match(returnedToWorkspaceText, /活动批次待核对/);
    assert.match(returnedToWorkspaceText, /task-1/);
    assert.equal(plugin.getPublicationCheck('workspace-1').workspaceId, 'workspace-1');
  });

  assert.deepEqual(requests, [
    { method: 'GET', url: '/v1/snapshot' },
    { method: 'GET', url: '/v1/tasks' },
    { method: 'GET', url: '/v1/snapshot' },
    { method: 'GET', url: '/v1/snapshot' },
    { method: 'GET', url: '/v1/snapshot' },
  ], 'failed reconnect reconciliation uses GET only and never resends the publish POST');
});

test('readAll marker mismatch masks the old workspace publication check', async () => {
  const plugin = makePlugin();
  plugin.storePublicationCheck({
    workspaceId: 'workspace-1',
    taskId: 'task-1',
    attemptId: 'attempt-1',
    batchId: BATCH_ID,
    status: 'pending',
    observedBatch: null,
    lastError: 'snapshot unavailable',
  });
  plugin.data.tasks = [makeTask({ status: 'succeeded', plan: { ...makeTask().plan, batch_id: BATCH_ID } })];
  plugin.app.vault.adapter = rootLayoutAdapter('workspace-2');

  await assert.rejects(
    () => plugin.readAll(false),
    (error) => error.code === 'workspace_mismatch',
  );

  assert.equal(plugin.publicationCheck.workspaceId, 'workspace-1', 'marker mismatch does not discard the cached receipt');
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.render();
  assert.equal(
    domTextNodes(view.contentEl).some((text) => text.includes('活动批次待核对')),
    false,
    'a live session for workspace-1 cannot show its receipt after workspace-2 was observed in the Vault',
  );
});

test('unverified publish receipts stay scoped to their workspace across successful and failed reconnects', async () => {
  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter('workspace-1');
  plugin.app.vault.getAbstractFileByPath = (path) => new FakeTFile(path);
  const batchA = 'a'.repeat(32);
  const batchB = 'b'.repeat(32);
  const latestBatchA = 'f'.repeat(32);
  const approvedA = makeTask({
    id: 'publish-a',
    attemptId: 'attempt-a',
    status: 'approved',
    plan: { ...makeTask().plan, batch_id: batchA },
  });
  const dashboardPathA = `Generated/${batchA}/Dashboard.md`;
  const succeededA = makeTask({
    ...approvedA,
    status: 'succeeded',
    plan: {
      ...approvedA.plan,
      changes: [{ path: dashboardPathA, after_sha256: DASHBOARD_SHA256 }],
    },
    effects: [`vault/${dashboardPathA}`],
    events: [
      {
        type: 'publication_verified',
        at: '2026-11-30T00:00:00Z',
        attempt_id: 'attempt-a',
        plan_sha256: approvedA.planSha256,
      },
      {
        type: 'succeeded',
        at: '2026-11-30T00:00:01Z',
        attempt_id: 'attempt-a',
        plan_sha256: approvedA.planSha256,
        error: null,
        effect_count: 1,
      },
    ],
  });
  const currentTaskA = makeTask({
    id: 'publish-a',
    attemptId: 'attempt-a-current',
    kind: 'publish',
    status: 'running',
  });
  const newerATasks = Array.from({ length: 500 }, (_, index) => rawTaskResponse(makeTask({
    id: `newer-a-${String(index + 1).padStart(3, '0')}`,
    kind: 'paper_audit',
    status: 'failed',
  })));
  let succeededB = null;
  plugin.data.tasks = [approvedA];
  rememberPendingRun(plugin, approvedA);
  assert.equal(plugin.disconnect(), true);

  let mode = 'a-first-read';
  let snapshotReads = 0;
  const requests = [];
  const changeMode = (next) => {
    mode = next;
    snapshotReads = 0;
  };
  await withServer((request, response) => {
    requests.push({ method: request.method, url: request.url, mode });
    if (request.url === '/v1/snapshot') {
      snapshotReads += 1;
      const fails = (mode === 'a-first-read' && snapshotReads === 2)
        || (mode === 'b-publish-read' && snapshotReads === 2)
        || mode === 'a-return-fails';
      if (fails) {
        response.writeHead(503, { 'Content-Type': 'application/json' });
        response.end(JSON.stringify({ error: 'snapshot_unavailable' }));
        return;
      }
      const workspaceId = mode.startsWith('b-') ? 'workspace-2' : 'workspace-1';
      const activeBatch = mode.startsWith('b-') ? batchB : latestBatchA;
      const snapshot = apiSnapshotBody(workspaceId);
      snapshot.active_batch = activeBatch;
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify(snapshot));
      return;
    }
    if (request.url === '/v1/tasks') {
      const tasks = mode === 'a-first-read'
        ? [rawTaskResponse(succeededA)]
        : mode === 'a-verify'
          ? [rawTaskResponse(succeededA), ...newerATasks]
          : mode === 'a-current-task'
            ? [...newerATasks, rawTaskResponse(currentTaskA)]
            : mode === 'b-connect'
              ? []
              : [rawTaskResponse(succeededB)];
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify({ tasks }));
      return;
    }
    response.writeHead(404, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({ error: 'not_found' }));
  }, async (port) => {
    await assert.rejects(
      () => plugin.connect({ port, token: TOKEN }),
      (error) => error.code === 'http_error',
    );
    assert.equal(plugin.publicationCheck.workspaceId, 'workspace-1');
    assert.deepEqual(
      plugin.getPublicationCheck('workspace-1').successfulTask.dashboardReceipt,
      { path: dashboardPathA, sha256: DASHBOARD_SHA256 },
      'the workspace receipt retains its normalized successful task and Dashboard proof',
    );

    plugin.app.vault.adapter = rootLayoutAdapter('workspace-2');
    changeMode('b-connect');
    await plugin.connect({ port, token: TOKEN });
    assert.equal(plugin.data.envelope.workspaceId, 'workspace-2');
    assert.equal(plugin.publicationCheck, null, 'the compatibility getter is scoped to online workspace-2');
    const view = new pluginModule.RlaWorkbenchView({}, plugin);
    view.render();
    assert.equal(
      domTextNodes(view.contentEl).some((text) => text.includes('publish-a')),
      false,
      'an online workspace-2 session never renders workspace-1 receipt details',
    );
    assert.equal(
      domTextNodes(view.contentEl).some((text) => text.includes('活动批次待核对')),
      false,
      'workspace-2 has no pending banner until its own run is reconciled',
    );

    const approvedB = makeTask({
      id: 'publish-b',
      attemptId: 'attempt-b',
      status: 'approved',
      plan: { ...makeTask().plan, batch_id: batchB },
    });
    succeededB = makeTask({ ...approvedB, status: 'succeeded' });
    plugin.data.tasks = [approvedB];
    rememberPendingRun(plugin, approvedB);
    assert.equal(plugin.disconnect(), true);
    changeMode('b-publish-read');
    await assert.rejects(
      () => plugin.connect({ port, token: TOKEN }),
      (error) => error.code === 'http_error',
    );
    assert.equal(plugin.publicationCheck.workspaceId, 'workspace-2');
    view.render();
    const bOfflineText = domTextNodes(view.contentEl).join('\n');
    assert.match(bOfflineText, /publish-b/);
    assert.doesNotMatch(bOfflineText, /publish-a/);

    plugin.app.vault.adapter = rootLayoutAdapter('workspace-1');
    changeMode('a-return-fails');
    await assert.rejects(
      () => plugin.connect({ port, token: TOKEN }),
      (error) => error.code === 'http_error',
    );
    view.render();
    const aOfflineText = domTextNodes(view.contentEl).join('\n');
    assert.equal(plugin.publicationCheck.workspaceId, 'workspace-1', 'the offline getter follows the most recently read marker');
    assert.match(aOfflineText, /publish-a/);
    assert.doesNotMatch(aOfflineText, /publish-b/);

    changeMode('a-verify');
    await plugin.connect({ port, token: TOKEN });
    assert.equal(plugin.data.envelope.workspaceId, 'workspace-1');
    assert.equal(plugin.data.envelope.activeBatch, latestBatchA, 'the latest verified A snapshot remains authoritative');
    assert.equal(plugin.getPublicationCheck('workspace-1'), null, 'the verified workspace-1 snapshot clears its own check');
    assert.equal(
      plugin.publicationChecks.get('workspace-1').status,
      'verified',
      'the successful task proof remains in the workspace record after batch verification',
    );
    assert.equal(plugin.publicationCheck, null, 'the read-only getter follows the connected workspace after verification');
    assert.ok(plugin.getPublicationCheck('workspace-2'), 'checking workspace-1 leaves workspace-2 pending');
    assert.equal(plugin.data.tasks.length, 500, 'retaining A stays within the service task display cap');
    const recoveredA = plugin.taskById('publish-a');
    assert.ok(recoveredA, 'the verified A publication task survives the service newest-500 window');
    assert.deepEqual(recoveredA.dashboardReceipt, { path: dashboardPathA, sha256: DASHBOARD_SHA256 });
    assert.equal(plugin.taskById('newer-a-500').id, 'newer-a-500', 'the newest service task remains in the capped list');
    assert.ok(plugin.data.taskWarnings.some((warning) => /501 项任务.*最新 500 项/.test(warning)));
    assert.ok(plugin.data.taskWarnings.some((warning) => /已保留其本机成功回执/.test(warning)));
    view.render();
    const aOnlineText = domTextNodes(view.contentEl).join('\n');
    assert.doesNotMatch(aOnlineText, /活动批次待核对/);
    assert.doesNotMatch(aOnlineText, /publish-b/);
    view.routes = [{ name: 'task', taskId: 'publish-a' }];
    view.render();
    assert.ok(
      domNodesByTag(view.contentEl, 'button').some((button) => button.text === '打开生成总览'),
      'the restored successful task retains its indexed Dashboard entry',
    );

    const assertRecoveredA = (phase) => {
      assert.equal(plugin.data.tasks.length, 500, `${phase}: the task list remains bounded`);
      assert.equal(plugin.taskById('publish-a').status, 'succeeded', `${phase}: the successful A task remains available`);
      assert.deepEqual(
        plugin.taskById('publish-a').dashboardReceipt,
        { path: dashboardPathA, sha256: DASHBOARD_SHA256 },
        `${phase}: the Dashboard proof remains available`,
      );
      assert.equal(plugin.getPublicationRecord('workspace-1').status, 'verified');
      view.routes = [{ name: 'task', taskId: 'publish-a' }];
      view.render();
      assert.ok(
        domNodesByTag(view.contentEl, 'button').some((button) => button.text === '打开生成总览'),
        `${phase}: the generated Dashboard action remains available`,
      );
      assert.doesNotMatch(domTextNodes(view.contentEl).join('\n'), /活动批次待核对/);
      assert.ok(plugin.getPublicationCheck('workspace-2'), `${phase}: workspace B remains independently pending`);
    };

    const requestsBeforePoll = requests.length;
    plugin.app.workspace.getLeavesOfType = () => [{ view }];
    await plugin.poll();
    assert.deepEqual(
      requests.slice(requestsBeforePoll).map((request) => request.url),
      ['/v1/snapshot', '/v1/tasks', '/v1/intake'],
      'background polling reads the P1 snapshot, task list, and optional P2 binding',
    );
    assertRecoveredA('background poll');

    const requestsBeforeManualRefresh = requests.length;
    await plugin.refreshTasks();
    assert.deepEqual(
      requests.slice(requestsBeforeManualRefresh).map((request) => request.url),
      ['/v1/tasks'],
      'direct task refresh uses only the existing task list request',
    );
    assertRecoveredA('manual task refresh');

    changeMode('a-current-task');
    const currentTaskList = await plugin.refreshTasks();
    assert.equal(currentTaskList.length, 500);
    assert.equal(
      plugin.taskById('publish-a').attemptId,
      'attempt-a-current',
      'a current service task with the same ID takes precedence over the remembered success',
    );
    assert.equal(plugin.taskById('publish-a').status, 'running');
  });

  assert.equal(requests.every((request) => request.method === 'GET'), true, 'all reconnect and reconciliation requests are read-only');
  assert.equal(requests.some((request) => request.method === 'POST'), false, 'no second publish POST is sent');
});

test('a later successful publish replaces only that workspace publication proof', () => {
  const plugin = makePlugin();
  const oldSuccess = makeTask({
    id: 'publish-old',
    kind: 'publish',
    status: 'succeeded',
    attemptId: 'attempt-old',
    plan: { ...makeTask().plan, batch_id: 'a'.repeat(32) },
  });
  const newSuccess = makeTask({
    id: 'publish-new',
    kind: 'publish',
    status: 'succeeded',
    attemptId: 'attempt-new',
    plan: { ...makeTask().plan, batch_id: 'b'.repeat(32) },
  });
  const otherWorkspaceRecord = {
    workspaceId: 'workspace-2',
    taskId: 'publish-b',
    attemptId: 'attempt-b',
    status: 'pending',
    successfulTask: makeTask({
      id: 'publish-b',
      kind: 'publish',
      status: 'succeeded',
      attemptId: 'attempt-b',
    }),
  };
  plugin.storePublicationCheck({
    workspaceId: 'workspace-1',
    taskId: oldSuccess.id,
    attemptId: oldSuccess.attemptId,
    status: 'verified',
    successfulTask: oldSuccess,
  });
  plugin.storePublicationCheck(otherWorkspaceRecord);

  assert.equal(plugin.setPublicationCheck(newSuccess, 'workspace-1'), true);

  const latest = plugin.getPublicationRecord('workspace-1');
  assert.equal(latest.status, 'pending');
  assert.equal(latest.taskId, 'publish-new');
  assert.equal(latest.attemptId, 'attempt-new');
  assert.equal(latest.successfulTask, newSuccess);
  assert.equal(plugin.getPublicationRecord('workspace-2'), otherWorkspaceRecord);
});

test('connect rejects a service workspace that does not match the marker', async () => {
  const plugin = makePlugin();
  plugin.state = 'offline';
  plugin.data = null;
  plugin.session = null;
  plugin.app.vault.adapter = rootLayoutAdapter();
  await withServer((request, response) => {
    response.writeHead(200, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify(apiSnapshotBody('other-workspace')));
  }, async (port) => {
    await assert.rejects(
      () => plugin.connect({ port, token: TOKEN }),
      (error) => error.code === 'workspace_mismatch',
    );
  });
  assert.equal(plugin.state, 'offline');
  assert.equal(plugin.session, null);
  assert.equal(plugin.markerOk, false);
  assert.equal(plugin.data, null);
});

/* ------------------------------------------------------------------ */
/* Plugin workflow regressions                                         */
/* ------------------------------------------------------------------ */

test('createTask publishes with an active batch present', async () => {
  const plugin = makePlugin();
  plugin.data.envelope.activeBatch = BATCH_ID;
  const calls = [];
  plugin.postJson = async (requestPath, body) => {
    calls.push({ requestPath, body });
    return {
      id: 'task-2',
      kind: 'publish',
      status: 'awaiting_approval',
      plan_sha256: SHA_B,
      plan: { source_version: SHA_A, previous_batch: BATCH_ID, conflicts: [] },
    };
  };
  const task = await plugin.createTask('publish', null);
  assert.equal(task.id, 'task-2');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].requestPath, '/v1/tasks');
  assert.deepEqual(calls[0].body, { kind: 'publish' });
});

test('createTask sends the exact fixed automatic paper-audit request', async () => {
  const plugin = makePlugin();
  const calls = [];
  plugin.postJson = async (requestPath, body) => {
    calls.push({ requestPath, body });
    return rawTaskResponse(makeTask({
      id: 'task-2',
      kind: 'paper_audit',
      paperId: 'p1',
      plan: { executor: 'synthetic-stdio-v1' },
    }));
  };

  await plugin.createTask('paper_audit', 'p01', 'synthetic-stdio-v1');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].requestPath, '/v1/tasks');
  assert.deepEqual(calls[0].body, {
    kind: 'paper_audit',
    paper_id: 'p01',
    executor: 'synthetic-stdio-v1',
  });
  await assert.rejects(
    () => plugin.createTask('paper_audit', 'p01', 'arbitrary-command'),
    (error) => error.code === 'invalid_request',
  );
});

test('createTask blocks publish only when no source snapshot exists', async () => {
  const plugin = makePlugin();
  plugin.data.envelope = makeEnvelope({
    sourceStatus: 'unavailable',
    snapshot: null,
    activeBatch: BATCH_ID,
  });
  let called = false;
  plugin.postJson = async () => {
    called = true;
    return {};
  };
  await assert.rejects(
    () => plugin.createTask('publish', null),
    (error) => error.code === 'source_unavailable',
  );
  assert.equal(called, false);
});

test('previewTask asks the service to re-freeze the plan', async () => {
  const plugin = makePlugin();
  const calls = [];
  plugin.data.tasks = [makeTask({ status: 'awaiting_approval', planSha256: SHA_B })];
  plugin.postJson = async (requestPath, body) => {
    calls.push({ requestPath, body });
    return {
      id: 'task-1',
      kind: 'publish',
      status: 'awaiting_approval',
      attempt_id: 'attempt-1',
      input_sha256: SHA_A,
      plan_sha256: SHA_B,
      plan: {
        source_version: SHA_A,
        previous_batch: BATCH_ID,
        changes: [
          {
            path: 'Generated/batch-2/a.md',
            before_path: `Generated/${BATCH_ID}/a.md`,
            before_sha256: SHA_B,
            after_sha256: SHA_A,
          },
        ],
        conflicts: [],
      },
      events: [],
      effects: [],
    };
  };
  const preview = await plugin.previewTask('task-1');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].requestPath, '/v1/tasks/task-1/preview');
  assert.deepEqual(calls[0].body, {});
  assert.equal(preview.planSha, SHA_B);
  assert.equal(preview.sourceVersion, SHA_A);
  assert.equal(preview.conflicts, 0);
  assert.equal(plugin.previews.get('task-1'), preview);
  const task = plugin.taskById('task-1');
  assert.equal(plugin.previewStillValid(task, preview), true);
});

test('previewTask records conflicts and a mismatched frozen source version', async () => {
  const plugin = makePlugin();
  plugin.postJson = async () => ({
    id: 'task-1',
    kind: 'publish',
    status: 'needs_review',
    plan_sha256: SHA_B,
    plan: {
      source_version: SHA_B,
      previous_batch: BATCH_ID,
      conflicts: [{ path: `Generated/${BATCH_ID}/a.md`, kind: 'digest_mismatch' }],
    },
    events: [],
    effects: [],
  });
  const preview = await plugin.previewTask('task-1');
  assert.equal(preview.conflicts, 1);
  assert.equal(preview.sourceVersion, SHA_B);
  assert.equal(plugin.previewStillValid(plugin.taskById('task-1'), preview), false);
});

test('runTask refuses a conflicted frozen plan before calling the service', async () => {
  const plugin = makePlugin();
  const task = makeTask({
    status: 'approved',
    planSha256: SHA_B,
    plan: {
      ...makeTask().plan,
      conflicts: [{ path: `Generated/${BATCH_ID}/a.md`, kind: 'digest_mismatch' }],
    },
  });
  plugin.data.tasks = [task];
  plugin.previews.set('task-1', { planSha: SHA_B, sourceVersion: SHA_A });
  plugin.getJson = async () => rawTaskResponse(task);
  let called = false;
  plugin.postJson = async () => {
    called = true;
    return rawTaskResponse(task);
  };
  await assert.rejects(
    () => plugin.runTask('task-1', SHA_B),
    (error) => error.code === 'plan_conflicts',
  );
  assert.equal(called, false);
});

test('runTask executes an approved, previewed, conflict-free plan', async () => {
  const plugin = makePlugin();
  const task = makeTask({ status: 'approved', planSha256: SHA_B });
  plugin.data.tasks = [task];
  plugin.previews.set('task-1', { planSha: SHA_B, sourceVersion: SHA_A });
  plugin.getJson = async () => rawTaskResponse(task);
  const calls = [];
  plugin.postJson = async (requestPath, body) => {
    calls.push({ requestPath, body });
    return rawTaskResponse(task, { status: 'succeeded' });
  };
  const updated = await plugin.runTask('task-1', SHA_B);
  assert.equal(updated.status, 'succeeded');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].requestPath, '/v1/tasks/task-1/run');
  assert.deepEqual(calls[0].body, { plan_sha256: SHA_B });
});

test('successful publish run reads back the active batch and the next confirmation uses it', async () => {
  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter();
  const currentBatch = 'e'.repeat(32);
  const approved = makeTask({
    status: 'approved',
    plan: { ...makeTask().plan, batch_id: BATCH_ID },
  });
  const succeeded = makeTask({
    status: 'succeeded',
    plan: approved.plan,
    effects: [`vault/Generated/${BATCH_ID}/Dashboard.md`],
  });
  plugin.data.tasks = [approved];
  plugin.previews.set('task-1', { planSha: SHA_B, attemptId: 'attempt-1', sourceVersion: SHA_A });
  const reads = [];
  const posts = [];
  let snapshotReads = 0;
  const concurrentSuccess = makeTask({
    id: 'task-from-other-client',
    status: 'succeeded',
    plan: { ...makeTask().plan, batch_id: currentBatch },
  });
  plugin.getJson = async (requestPath) => {
    reads.push(requestPath);
    if (requestPath === '/v1/tasks/task-1') return rawTaskResponse(approved);
    if (requestPath === '/v1/snapshot') {
      const snapshot = apiSnapshotBody();
      // The first snapshot is stale; another client's success is visible in
      // GET /tasks, and the final identity-bound snapshot carries its batch.
      snapshot.active_batch = snapshotReads++ === 0 ? 'a'.repeat(32) : currentBatch;
      return snapshot;
    }
    if (requestPath === '/v1/tasks') {
      return { tasks: [rawTaskResponse(succeeded), rawTaskResponse(concurrentSuccess)] };
    }
    throw new Error(`Unexpected path ${requestPath}`);
  };
  plugin.postJson = async (requestPath, body) => {
    posts.push({ requestPath, body });
    return rawTaskResponse(succeeded);
  };

  const result = await plugin.runTask('task-1', SHA_B);
  assert.equal(result.status, 'succeeded');
  assert.deepEqual(posts, [{
    requestPath: '/v1/tasks/task-1/run',
    body: { plan_sha256: SHA_B },
  }]);
  assert.deepEqual(reads, ['/v1/tasks/task-1', '/v1/snapshot', '/v1/tasks', '/v1/snapshot']);
  assert.equal(plugin.data.envelope.activeBatch, currentBatch);
  assert.equal(plugin.taskById('task-1').status, 'succeeded');
  assert.equal(plugin.taskById('task-from-other-client').status, 'succeeded');
  assert.equal(plugin.publicationCheck, null);

  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  let confirmation = null;
  view.openConfirm = (options) => { confirmation = options; };
  view.openCreateTask('publish', null);
  assert.match(confirmation.details, new RegExp(`基线：活动批次 ${currentBatch}`));
});

test('publish success survives a failed snapshot read and exposes a read-only retry', async () => {
  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter();
  const approved = makeTask({
    status: 'approved',
    plan: { ...makeTask().plan, batch_id: BATCH_ID },
  });
  const succeeded = makeTask({
    status: 'succeeded',
    plan: approved.plan,
    effects: [`vault/Generated/${BATCH_ID}/Dashboard.md`],
  });
  plugin.data.tasks = [approved];
  plugin.previews.set('task-1', { planSha: SHA_B, attemptId: 'attempt-1', sourceVersion: SHA_A });
  let failSnapshot = true;
  const reads = [];
  const posts = [];
  plugin.getJson = async (requestPath) => {
    reads.push(requestPath);
    if (requestPath === '/v1/tasks/task-1') return rawTaskResponse(approved);
    if (requestPath === '/v1/snapshot') {
      if (failSnapshot) throw new T.WorkbenchError('network', 'isolated GET failure');
      const snapshot = apiSnapshotBody();
      snapshot.active_batch = BATCH_ID;
      return snapshot;
    }
    if (requestPath === '/v1/tasks') return { tasks: [rawTaskResponse(succeeded)] };
    throw new Error(`Unexpected path ${requestPath}`);
  };
  plugin.postJson = async (requestPath, body) => {
    posts.push({ requestPath, body });
    return rawTaskResponse(succeeded);
  };

  const result = await plugin.runTask('task-1', SHA_B);
  assert.equal(result.status, 'succeeded');
  assert.equal(plugin.taskById('task-1').status, 'succeeded');
  assert.equal(plugin.publicationCheck.status, 'pending');
  assert.equal(plugin.publicationCheck.batchId, BATCH_ID);
  assert.equal(plugin.data.envelope.activeBatch, null);
  assert.equal(posts.length, 1);
  assert.deepEqual(reads, ['/v1/tasks/task-1', '/v1/snapshot']);

  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.render();
  assert.ok(domTextNodes(view.contentEl).some((text) => /活动批次待核对/.test(text)));
  let refresh;
  view.runAction = (fn) => {
    refresh = Promise.resolve().then(fn);
    return refresh;
  };
  plugin.state = 'online';
  failSnapshot = false;
  const bannerRoot = fakeDomElement();
  view.renderBanners(bannerRoot);
  const refreshButton = domNodesByTag(bannerRoot, 'button')
    .find((button) => button.text === '只读刷新批次');
  assert.ok(refreshButton);
  refreshButton.dispatch('click');
  await refresh;

  assert.equal(plugin.data.envelope.activeBatch, BATCH_ID);
  assert.equal(plugin.publicationCheck, null);
  assert.equal(posts.length, 1, 'read-only recovery must not repeat the successful POST');
  assert.deepEqual(reads, [
    '/v1/tasks/task-1',
    '/v1/snapshot',
    '/v1/snapshot',
    '/v1/tasks',
    '/v1/snapshot',
  ]);
});

test('publish read-back keeps its successful task and cached baseline for missing, empty, or invalid active_batch', async () => {
  const cases = [
    {
      label: 'missing',
      cachedBatch: null,
      cachedState: 'missing',
      omitFromTaskList: true,
      update(snapshot) { delete snapshot.active_batch; },
    },
    {
      label: 'explicit null',
      cachedBatch: null,
      cachedState: 'empty',
      update(snapshot) { snapshot.active_batch = null; },
    },
    {
      label: 'invalid type',
      cachedBatch: 'prior-batch',
      cachedState: 'present',
      update(snapshot) { snapshot.active_batch = { id: 'unexpected' }; },
    },
    {
      label: 'blank string',
      cachedBatch: 'prior-batch',
      cachedState: 'present',
      update(snapshot) { snapshot.active_batch = ''; },
    },
  ];

  for (const testCase of cases) {
    const plugin = makePlugin();
    plugin.app.vault.adapter = rootLayoutAdapter();
    plugin.data.envelope.activeBatch = testCase.cachedBatch;
    plugin.data.envelope.activeBatchState = testCase.cachedState;
    const cachedEnvelope = plugin.data.envelope;
    const approved = makeTask({
      status: 'approved',
      plan: { ...makeTask().plan, batch_id: BATCH_ID },
    });
    const succeeded = makeTask({ status: 'succeeded', plan: approved.plan });
    plugin.data.tasks = [approved];
    plugin.previews.set('task-1', { planSha: SHA_B, attemptId: 'attempt-1', sourceVersion: SHA_A });
    const reads = [];
    plugin.getJson = async (requestPath) => {
      reads.push(requestPath);
      if (requestPath === '/v1/tasks/task-1') return rawTaskResponse(approved);
      if (requestPath === '/v1/tasks') {
        return { tasks: testCase.omitFromTaskList ? [] : [rawTaskResponse(succeeded)] };
      }
      if (requestPath === '/v1/snapshot') {
        const snapshot = apiSnapshotBody();
        testCase.update(snapshot);
        return snapshot;
      }
      throw new Error(`Unexpected path ${requestPath}`);
    };
    let posts = 0;
    plugin.postJson = async () => {
      posts += 1;
      return rawTaskResponse(succeeded);
    };

    const result = await plugin.runTask('task-1', SHA_B);
    assert.equal(result.status, 'succeeded', testCase.label);
    assert.equal(plugin.taskById('task-1').status, 'succeeded', testCase.label);
    assert.equal(plugin.publicationCheck.status, 'pending', testCase.label);
    assert.equal(plugin.data.envelope, cachedEnvelope, `${testCase.label}: unverified snapshot must not replace the cache`);
    assert.deepEqual(reads, ['/v1/tasks/task-1', '/v1/snapshot', '/v1/tasks', '/v1/snapshot']);
    assert.equal(posts, 1, `${testCase.label}: read-back never repeats the successful POST`);
    if (testCase.omitFromTaskList) {
      assert.ok(plugin.data.taskWarnings.some((warning) => /已保留其本机成功回执/.test(warning)));
    }

    const view = new pluginModule.RlaWorkbenchView({}, plugin);
    let confirmation = null;
    view.openConfirm = (options) => { confirmation = options; };
    view.openCreateTask('publish', null);
    if (testCase.label === 'missing') {
      assert.match(confirmation.details, /活动批次待核对/);
      assert.doesNotMatch(confirmation.details, /尚无活动批次（首批发布）/);
    }
    if (testCase.label === 'explicit null') {
      assert.match(confirmation.details, /活动批次待核对/);
      assert.doesNotMatch(confirmation.details, /尚无活动批次（首批发布）/);
    }
  }
});

test('read-only run reconciliation sees the service task before retaining a verified historical publish', async () => {
  for (const entrypoint of ['connect', 'queryPendingReceipt', 'refreshTasks']) {
    const plugin = makePlugin();
    plugin.app.vault.adapter = rootLayoutAdapter();
    const oldSuccess = makeTask({
      id: 'publish-old',
      kind: 'publish',
      status: 'succeeded',
      attemptId: 'attempt-old',
      plan: { ...makeTask().plan, batch_id: BATCH_ID },
    });
    plugin.setPublicationCheck(oldSuccess, 'workspace-1');
    plugin.storePublicationCheck({
      ...plugin.getPublicationRecord('workspace-1'),
      status: 'verified',
    });
    const otherWorkspaceRecord = {
      workspaceId: 'workspace-2',
      taskId: 'publish-b',
      attemptId: 'attempt-b',
      status: 'verified',
      successfulTask: makeTask({
        id: 'publish-b',
        kind: 'publish',
        status: 'succeeded',
        attemptId: 'attempt-b',
      }),
    };
    plugin.storePublicationCheck(otherWorkspaceRecord);

    const approved = makeTask({
      id: 'publish-current',
      kind: 'publish',
      status: 'approved',
      attemptId: 'attempt-current',
      planSha256: SHA_C,
      plan: { ...makeTask().plan, batch_id: 'e'.repeat(32) },
    });
    const succeeded = makeTask({
      ...approved,
      status: 'succeeded',
      events: [{
        type: 'succeeded',
        at: '2026-11-30T00:00:01Z',
        attempt_id: approved.attemptId,
        plan_sha256: approved.planSha256,
      }],
    });
    plugin.data.tasks = [oldSuccess, approved];
    const signature = rememberPendingRun(plugin, approved);
    const serviceTasks = [rawTaskResponse(oldSuccess), rawTaskResponse(succeeded), ...Array.from({ length: 499 }, (_, index) => (
      rawTaskResponse(makeTask({
        id: `later-${String(index + 1).padStart(3, '0')}`,
        kind: 'paper_audit',
        status: 'failed',
      }))
    ))];
    assert.equal(serviceTasks.length, 501);
    assert.equal(serviceTasks[0].id, 'publish-old');
    assert.equal(serviceTasks[1].id, 'publish-current', 'the current attempt is first in the normalized newest 500');

    const requests = [];
    let snapshotReads = 0;
    let posts = 0;
    await withServer((request, response) => {
      requests.push({ method: request.method, url: request.url });
      if (request.method !== 'GET') {
        posts += 1;
        response.writeHead(405);
        response.end();
        return;
      }
      if (request.url === '/v1/intake') {
        response.writeHead(404, { 'Content-Type': 'application/json' });
        response.end(JSON.stringify({ error: 'not_found' }));
        return;
      }
      response.writeHead(200, { 'Content-Type': 'application/json' });
      if (request.url === '/v1/snapshot') {
        const snapshot = apiSnapshotBody('workspace-1');
        snapshot.active_batch = snapshotReads++ === 0 ? 'a'.repeat(32) : 'f'.repeat(32);
        response.end(JSON.stringify(snapshot));
      } else if (request.url === '/v1/tasks') {
        response.end(JSON.stringify({ tasks: serviceTasks }));
      } else {
        response.writeHead(404);
        response.end(JSON.stringify({ error: 'not_found' }));
      }
    }, async (port) => {
      if (entrypoint === 'connect') {
        assert.equal(plugin.disconnect(), true);
        await plugin.connect({ port, token: TOKEN });
      } else {
        plugin.session.port = port;
        if (entrypoint === 'queryPendingReceipt') {
          const result = await plugin.queryPendingReceipt(signature);
          assert.equal(result.settled, true, 'the exact pending run is settled by its service task');
        } else {
          const refreshed = await plugin.refreshTasks();
          assert.equal(refreshed.length, 500);
        }
      }
    });

    const expectedReads = [
      ['GET', '/v1/snapshot'],
      ['GET', '/v1/tasks'],
      ['GET', '/v1/snapshot'],
    ];
    expectedReads.push(['GET', '/v1/intake']);
    assert.deepEqual(
      requests.map(({ method, url }) => [method, url]),
      expectedReads,
      `${entrypoint}: reconcile against the original service list and read the latest snapshot last`,
    );
    assert.equal(snapshotReads, 2, `${entrypoint}: latest snapshot follows the task list`);
    assert.equal(plugin.data.envelope.activeBatch, 'f'.repeat(32), `${entrypoint}: the final snapshot is authoritative`);
    assert.equal(plugin.data.tasks.length, 500, `${entrypoint}: the displayed task list stays bounded`);
    assert.equal(plugin.data.tasks[0].id, 'publish-current', `${entrypoint}: the service's current success remains visible`);
    assert.equal(plugin.taskById('publish-current').status, 'succeeded');
    assert.equal(plugin.taskById('publish-old'), null, `${entrypoint}: older success yields its slot to the current service task`);
    assert.equal(plugin.getPublicationRecord('workspace-1').taskId, 'publish-current');
    assert.equal(plugin.getPublicationRecord('workspace-1').status, 'verified');
    assert.equal(plugin.pending.has(signature), false, `${entrypoint}: the original receipt is settled`);
    assert.equal(
      plugin.getPublicationRecord('workspace-2'),
      otherWorkspaceRecord,
      `${entrypoint}: another workspace record remains untouched`,
    );
    assert.equal(posts, 0, `${entrypoint}: reconciliation is read-only`);
  }
});

test('read-only pending cancellation reconciliation uses the service list before historical task retention', async () => {
  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter();
  const oldSuccess = makeTask({
    id: 'publish-old',
    kind: 'publish',
    status: 'succeeded',
    attemptId: 'attempt-old',
    plan: { ...makeTask().plan, batch_id: BATCH_ID },
  });
  plugin.setPublicationCheck(oldSuccess, 'workspace-1');
  plugin.storePublicationCheck({
    ...plugin.getPublicationRecord('workspace-1'),
    status: 'verified',
  });
  const cancelled = makeTask({
    id: 'cancel-current',
    kind: 'paper_audit',
    status: 'cancelled',
  });
  const cancelPath = T.buildApiPath('tasks', cancelled.id, 'cancel');
  const cancelBody = {};
  const signature = T.actionSignature('POST', cancelPath, cancelBody);
  plugin.keys.keyFor(signature);
  plugin.pendingWorkspaceId = plugin.session.workspaceId;
  plugin.rememberPendingOperation(signature, cancelPath, cancelBody, plugin.session, {});
  plugin.data.tasks = [oldSuccess, makeTask({ ...cancelled, status: 'running' })];

  const serviceTasks = [rawTaskResponse(oldSuccess), rawTaskResponse(cancelled), ...Array.from({ length: 499 }, (_, index) => (
    rawTaskResponse(makeTask({
      id: `later-cancel-${String(index + 1).padStart(3, '0')}`,
      kind: 'paper_audit',
      status: 'failed',
    }))
  ))];
  const requests = [];
  let posts = 0;
  await withServer((request, response) => {
    requests.push({ method: request.method, url: request.url });
    if (request.method !== 'GET') posts += 1;
    if (request.url === '/v1/intake') {
      response.writeHead(404, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify({ error: 'not_found' }));
      return;
    }
    response.writeHead(200, { 'Content-Type': 'application/json' });
    if (request.url === '/v1/snapshot') {
      const snapshot = apiSnapshotBody('workspace-1');
      snapshot.active_batch = 'f'.repeat(32);
      response.end(JSON.stringify(snapshot));
    } else if (request.url === '/v1/tasks') {
      response.end(JSON.stringify({ tasks: serviceTasks }));
    } else {
      response.end(JSON.stringify({ error: 'not_found' }));
    }
  }, async (port) => {
    plugin.session.port = port;
    const result = await plugin.queryPendingReceipt(signature);
    assert.equal(result.settled, true, 'the cancelled task is checked before the historical success is inserted');
  });

  assert.deepEqual(requests, [
    { method: 'GET', url: '/v1/snapshot' },
    { method: 'GET', url: '/v1/tasks' },
    { method: 'GET', url: '/v1/intake' },
  ]);
  assert.equal(plugin.pending.has(signature), false);
  assert.equal(posts, 0, 'read-only cancellation reconciliation never repeats the POST');
  assert.equal(plugin.data.tasks.length, 500);
  assert.equal(plugin.taskById('publish-old').status, 'succeeded');
});

test('querying a lost publish run reads the current batch after the successful task list', async () => {
  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter();
  const approved = makeTask({
    status: 'approved',
    plan: { ...makeTask().plan, batch_id: BATCH_ID },
  });
  const succeeded = makeTask({ status: 'succeeded', plan: approved.plan });
  plugin.data.tasks = [approved];
  const signature = rememberPendingRun(plugin, approved);
  let snapshotReads = 0;
  const reads = [];
  plugin.getJson = async (requestPath) => {
    reads.push(requestPath);
    if (requestPath === '/v1/snapshot') {
      const snapshot = apiSnapshotBody();
      snapshot.active_batch = snapshotReads++ === 0 ? 'a'.repeat(32) : 'e'.repeat(32);
      return snapshot;
    }
    if (requestPath === '/v1/tasks') return { tasks: [rawTaskResponse(succeeded)] };
    throw new Error(`Unexpected path ${requestPath}`);
  };
  let posts = 0;
  plugin.postJson = async () => {
    posts += 1;
    throw new Error('read-only reconciliation must not POST');
  };

  const result = await plugin.queryPendingReceipt(signature);

  assert.deepEqual(reads, ['/v1/snapshot', '/v1/tasks', '/v1/snapshot']);
  assert.equal(result.settled, true);
  assert.equal(plugin.data.envelope.activeBatch, 'e'.repeat(32));
  assert.equal(plugin.taskById('task-1').status, 'succeeded');
  assert.equal(plugin.publicationCheck, null);
  assert.equal(plugin.pending.has(signature), false);
  assert.equal(plugin.keys.has(signature), false);
  assert.equal(posts, 0);
});

test('lost publish success stays visible when the final snapshot fails or has an invalid batch id', async () => {
  for (const finalRead of ['failed', 'invalid']) {
    const plugin = makePlugin();
    plugin.app.vault.adapter = rootLayoutAdapter();
    const approved = makeTask({
      status: 'approved',
      plan: { ...makeTask().plan, batch_id: BATCH_ID },
    });
    const succeeded = makeTask({ status: 'succeeded', plan: approved.plan });
    plugin.data.tasks = [approved];
    const cachedEnvelope = plugin.data.envelope;
    const signature = rememberPendingRun(plugin, approved);
    let snapshotReads = 0;
    plugin.getJson = async (requestPath) => {
      if (requestPath === '/v1/snapshot') {
        snapshotReads += 1;
        if (snapshotReads === 2 && finalRead === 'failed') {
          throw new T.WorkbenchError('network', 'latest snapshot read failed');
        }
        const snapshot = apiSnapshotBody();
        snapshot.active_batch = snapshotReads === 1 ? 'a'.repeat(32) : 'batch-1';
        return snapshot;
      }
      if (requestPath === '/v1/tasks') return { tasks: [rawTaskResponse(succeeded)] };
      throw new Error(`Unexpected path ${requestPath}`);
    };
    let posts = 0;
    plugin.postJson = async () => { posts += 1; };

    if (finalRead === 'failed') {
      await assert.rejects(
        () => plugin.queryPendingReceipt(signature),
        (error) => error.code === 'network',
      );
      assert.match(plugin.publicationCheck.lastError, /latest snapshot read failed/);
    } else {
      const result = await plugin.queryPendingReceipt(signature);
      assert.equal(result.settled, true);
      assert.equal(plugin.publicationCheck.lastError, null);
    }

    assert.equal(snapshotReads, 2, finalRead);
    assert.equal(plugin.data.envelope, cachedEnvelope, `${finalRead}: the earlier snapshot is not promoted`);
    assert.equal(plugin.data.envelope.activeBatch, null, `${finalRead}: the cached baseline remains intact`);
    assert.equal(plugin.taskById('task-1').status, 'succeeded', `${finalRead}: task success is retained`);
    assert.equal(plugin.publicationCheck.status, 'pending', `${finalRead}: the batch remains unverified`);
    assert.equal(plugin.publicationCheck.taskId, 'task-1');
    assert.equal(plugin.pending.has(signature), false, `${finalRead}: the task receipt is settled by its exact attempt`);
    assert.equal(plugin.keys.has(signature), false);
    assert.equal(posts, 0);
  }
});

test('refreshTasks preserves a pending successful publish omitted from the newest 500 tasks', async () => {
  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter();
  const oldSuccess = makeTask({
    id: 'publish-old',
    status: 'succeeded',
    attemptId: 'attempt-old',
    plan: { ...makeTask().plan, batch_id: BATCH_ID },
  });
  plugin.data.tasks = [oldSuccess];
  plugin.storePublicationCheck({
    workspaceId: 'workspace-1',
    taskId: oldSuccess.id,
    attemptId: oldSuccess.attemptId,
    batchId: BATCH_ID,
    status: 'pending',
    observedBatch: null,
    lastError: null,
  });

  const freshTasks = Array.from({ length: 501 }, (_, index) => rawTaskResponse(makeTask({
    id: `fresh-${String(index + 1).padStart(3, '0')}`,
    kind: 'paper_audit',
    status: 'failed',
  })));
  const reads = [];
  let snapshotReads = 0;
  plugin.getJson = async (requestPath) => {
    reads.push(requestPath);
    if (requestPath === '/v1/snapshot') {
      const snapshot = apiSnapshotBody();
      snapshot.active_batch = snapshotReads++ === 0 ? 'a'.repeat(32) : 'batch-1';
      return snapshot;
    }
    if (requestPath === '/v1/tasks') return { tasks: freshTasks };
    throw new Error(`Unexpected path ${requestPath}`);
  };
  let posts = 0;
  plugin.postJson = async () => { posts += 1; };

  const tasks = await plugin.refreshTasks();

  assert.deepEqual(reads, ['/v1/snapshot', '/v1/tasks', '/v1/snapshot']);
  assert.equal(tasks.length, 500);
  assert.equal(tasks.at(-1).id, 'publish-old');
  assert.equal(plugin.taskById('publish-old').status, 'succeeded');
  assert.ok(plugin.data.taskWarnings.some((warning) => /501 项任务.*最新 500 项/.test(warning)));
  assert.ok(plugin.data.taskWarnings.some((warning) => /已保留其本机成功回执/.test(warning)));
  assert.equal(plugin.publicationCheck.status, 'pending', 'invalid final active_batch cannot clear the check');
  assert.equal(plugin.data.envelope.activeBatch, null, 'snapshot A is not promoted over the cached baseline');
  assert.equal(posts, 0, 'the shared task refresh remains read-only');
});

test('a synchronous publish run gets its own bounded budget', async () => {
  assert.ok(T.PUBLISH_RUN_TIMEOUT_MS > T.REQUEST_TIMEOUT_MS);
  assert.ok(T.PUBLISH_RUN_TIMEOUT_MS <= 60000);
  assert.deepEqual(T.runRequestOptions(makeTask()), { timeoutMs: T.PUBLISH_RUN_TIMEOUT_MS });
  assert.deepEqual(
    T.runRequestOptions(makeTask({ kind: 'paper_audit' })),
    null,
  );
  assert.equal(T.runRequestOptions(null), null);

  const plugin = makePlugin();
  const task = makeTask({ kind: 'publish', status: 'approved', planSha256: SHA_B });
  plugin.data.tasks = [task];
  plugin.previews.set('task-1', { planSha: SHA_B, attemptId: 'attempt-1', sourceVersion: SHA_A });
  plugin.getJson = async () => rawTaskResponse(task);
  const calls = [];
  plugin.postJson = async (requestPath, body, options) => {
    calls.push({ requestPath, body, options });
    return rawTaskResponse(task, { status: 'succeeded' });
  };
  const updated = await plugin.runTask('task-1', SHA_B);
  assert.equal(updated.status, 'succeeded');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].options.timeoutMs, T.PUBLISH_RUN_TIMEOUT_MS);
  assert.deepEqual(calls[0].options.pending, { attemptId: 'attempt-1' });
});

test('other task kinds keep the default request budget', async () => {
  const plugin = makePlugin();
  const task = makeTask({
    kind: 'paper_audit',
    paperId: 'p1',
    status: 'approved',
    planSha256: SHA_B,
  });
  plugin.data.tasks = [task];
  plugin.previews.set('task-1', { planSha: SHA_B, attemptId: 'attempt-1', sourceVersion: SHA_A });
  plugin.getJson = async () => rawTaskResponse(task);
  const calls = [];
  plugin.postJson = async (requestPath, body, options) => {
    calls.push({ requestPath, body, options });
    return rawTaskResponse(task, { status: 'waiting_for_acp' });
  };
  const updated = await plugin.runTask('task-1', SHA_B);
  assert.equal(updated.status, 'waiting_for_acp');
  assert.equal(calls.length, 1);
  // No explicit budget: the request keeps REQUEST_TIMEOUT_MS. Only the run
  // attempt metadata travels alongside it.
  assert.equal(calls[0].options.timeoutMs, undefined);
  assert.deepEqual(calls[0].options.pending, { attemptId: 'attempt-1' });
});

test('retryTask requests a new attempt for every service-retryable status', async () => {
  for (const status of T.RETRYABLE_TASK_STATUSES) {
    const plugin = makePlugin();
    const task = makeTask({ status });
    plugin.data.tasks = [task];
    plugin.previews.set(task.id, { planSha: SHA_B, attemptId: 'attempt-1', sourceVersion: SHA_A });
    const retried = makeTask({ status: 'awaiting_approval', attemptId: 'attempt-2' });
    let fetched = 0;
    let posted = null;
    plugin.getJson = async () => {
      fetched += 1;
      return rawTaskResponse(task);
    };
    plugin.postJson = async (requestPath, body) => {
      posted = { requestPath, body };
      return rawTaskResponse(retried);
    };
    const updated = await plugin.retryTask(task.id);
    assert.equal(fetched, 1, status);
    assert.equal(posted.requestPath, '/v1/tasks/task-1/retry', status);
    assert.deepEqual(posted.body, {}, status);
    assert.equal(updated.status, 'awaiting_approval', status);
    assert.equal(updated.attemptId, 'attempt-2', status);
    assert.equal(plugin.taskById(task.id).attemptId, 'attempt-2', status);
    // A new attempt invalidates the previous attempt's preview.
    assert.equal(plugin.previews.has(task.id), false, status);
  }
});

test('retryTask rejects a status the service will not retry', async () => {
  const plugin = makePlugin();
  const task = makeTask({ status: 'running' });
  plugin.getJson = async () => rawTaskResponse(task);
  let posted = 0;
  plugin.postJson = async () => {
    posted += 1;
    return rawTaskResponse(task);
  };
  await assert.rejects(
    () => plugin.retryTask(task.id),
    (error) => error.code === 'task_state' && /不能重试/.test(error.message),
  );
  assert.equal(posted, 0);
});

test('cancel controls match every status the service accepts', () => {
  assert.deepEqual(
    [...T.CANCELABLE_TASK_STATUSES].slice().sort(),
    ['approved', 'awaiting_approval', 'failed', 'needs_review', 'partial', 'waiting_for_acp'],
  );
  const context = { online: true, busy: false, screenFresh: true, preview: null };
  for (const status of T.CANCELABLE_TASK_STATUSES) {
    const controls = T.computeTaskControls(makeTask({ status }), context);
    assert.equal(controls.cancel.enabled, true, status);
    assert.equal(controls.cancel.reason, '', status);
  }
  // The service returns 409 for these statuses, so the UI must not offer them.
  for (const status of ['running', 'succeeded', 'cancelled']) {
    const controls = T.computeTaskControls(makeTask({ status }), context);
    assert.equal(controls.cancel.enabled, false, status);
    assert.match(controls.cancel.reason, /任务状态/, status);
  }
});

test('cancelTask posts only for service-cancelable statuses', async () => {
  for (const status of T.CANCELABLE_TASK_STATUSES) {
    const plugin = makePlugin();
    const task = makeTask({ status });
    let posted = null;
    plugin.getJson = async () => rawTaskResponse(task);
    plugin.postJson = async (requestPath, body) => {
      posted = { requestPath, body };
      return rawTaskResponse(task, { status: 'cancelled' });
    };
    const updated = await plugin.cancelTask(task.id);
    assert.equal(updated.status, 'cancelled', status);
    assert.equal(posted.requestPath, '/v1/tasks/task-1/cancel', status);
    assert.deepEqual(posted.body, {}, status);
  }
  for (const status of ['running', 'succeeded', 'cancelled']) {
    const plugin = makePlugin();
    const task = makeTask({ status });
    plugin.getJson = async () => rawTaskResponse(task);
    let posted = 0;
    plugin.postJson = async () => {
      posted += 1;
      return rawTaskResponse(task);
    };
    await assert.rejects(
      () => plugin.cancelTask(task.id),
      (error) => error.code === 'task_state' && /不能取消/.test(error.message),
      status,
    );
    assert.equal(posted, 0, status);
  }
});

test('the original cancel confirmation is preserved', () => {
  const { RlaWorkbenchView } = pluginModule;
  const view = Object.create(RlaWorkbenchView.prototype);
  view.plugin = makePlugin();
  const opened = [];
  view.openConfirm = (options) => opened.push(options);
  view.openCancel(makeTask({ status: 'partial' }));
  assert.equal(opened.length, 1);
  assert.equal(opened[0].title, '取消任务');
  assert.equal(opened[0].confirmText, '请求取消');
  assert.match(opened[0].message, /不会删除、覆盖或回滚/);
  assert.equal(typeof opened[0].onConfirm, 'function');
});

test('disconnect clears credentials but retains the last successful snapshot', () => {
  const plugin = makePlugin();
  const before = plugin.data;
  const session = plugin.session;
  assert.equal(plugin.disconnect(), true);
  assert.equal(plugin.session, null);
  assert.equal(session.token, null);
  assert.equal(plugin.state, 'offline');
  assert.equal(plugin.markerOk, false);
  assert.equal(plugin.data, before);
  assert.equal(plugin.lastSuccessAt, '2026-11-23T00:00:00Z');
});

/* ------------------------------------------------------------------ */
/* Pending requests across disconnect and reconnect                    */
/* ------------------------------------------------------------------ */

test('a lost create response survives reconnect and settles only through the original key', async () => {
  let posts = 0;
  const seen = [];
  const created = makeTask({ id: 'task-created' });
  await withServer((request, response) => {
    if (request.method === 'POST' && request.url === '/v1/tasks') {
      let body = '';
      request.on('data', (chunk) => { body += chunk; });
      request.on('end', () => {
        posts += 1;
        seen.push({ key: request.headers['idempotency-key'], body });
        if (posts === 1) {
          // The service accepted the request, but the reply never arrives.
          request.socket.destroy();
          return;
        }
        response.writeHead(200, { 'Content-Type': 'application/json' });
        response.end(JSON.stringify(rawTaskResponse(created)));
      });
      return;
    }
    response.writeHead(200, { 'Content-Type': 'application/json' });
    if (request.url === '/v1/snapshot') response.end(JSON.stringify(apiSnapshotBody()));
    else if (request.url === '/v1/tasks') {
      response.end(JSON.stringify({ tasks: [rawTaskResponse(created)] }));
    } else response.end(JSON.stringify({ error: 'not_found' }));
  }, async (port) => {
    const plugin = makePlugin();
    plugin.session.port = port;
    plugin.app.vault.adapter = rootLayoutAdapter();
    const signature = T.actionSignature('POST', '/v1/tasks', { kind: 'publish' });

    await assert.rejects(
      () => plugin.createTask('publish', null),
      (error) => error.code === 'network',
    );
    assert.equal(posts, 1);
    assert.equal(plugin.pending.size, 1);
    assert.equal(plugin.keys.has(signature), true);
    const record = plugin.pending.get(signature);
    assert.equal(record.workspaceId, 'workspace-1');
    assert.equal(record.key, seen[0].key);
    assert.deepEqual(record.body, { kind: 'publish' });
    assert.deepEqual(record.baselineTaskIds, ['task-1']);

    const oldSession = plugin.session;
    assert.equal(plugin.disconnect(), true);
    assert.equal(oldSession.token, null);
    assert.equal(plugin.pending.size, 1);
    assert.equal(plugin.keys.has(signature), true);

    await plugin.connect({ port, token: TOKEN });
    assert.equal(plugin.state, 'online');
    // A read-only list match may belong to another client, so it stays a
    // clue: no settle, no second create, and the original key is retained.
    assert.equal(posts, 1);
    assert.equal(plugin.pending.size, 1);
    assert.equal(plugin.keys.has(signature), true);
    assert.deepEqual(plugin.pending.get(signature).candidates, ['task-created']);
    assert.equal(plugin.taskById('task-created').id, 'task-created');

    // Confirming an ordinary create again must not produce a second POST or
    // a replacement key; the pending record stays authoritative.
    await assert.rejects(
      () => plugin.createTask('publish', null),
      (error) => error.code === 'pending_receipt',
    );
    assert.equal(posts, 1);
    assert.equal(plugin.pending.size, 1);
    assert.equal(plugin.pending.get(signature).key, record.key);

    const result = await plugin.replayPendingReceipt(signature);
    assert.equal(posts, 2);
    assert.equal(seen[0].key, seen[1].key);
    assert.equal(seen[0].body, seen[1].body);
    assert.equal(result.task.id, 'task-created');
    assert.equal(plugin.pending.size, 0);
    assert.equal(plugin.keys.size, 0);
  });
});

test('a task created by another client is only a clue, not a create receipt', async () => {
  const other = makeTask({ id: 'task-other-client' });
  const ours = makeTask({ id: 'task-ours' });
  let posts = 0;
  const seen = [];
  await withServer((request, response) => {
    if (request.method === 'POST' && request.url === '/v1/tasks') {
      let body = '';
      request.on('data', (chunk) => { body += chunk; });
      request.on('end', () => {
        posts += 1;
        seen.push({ key: request.headers['idempotency-key'], body });
        response.writeHead(200, { 'Content-Type': 'application/json' });
        response.end(JSON.stringify(rawTaskResponse(ours)));
      });
      return;
    }
    response.writeHead(200, { 'Content-Type': 'application/json' });
    if (request.url === '/v1/snapshot') {
      response.end(JSON.stringify(apiSnapshotBody()));
      return;
    }
    if (request.url === '/v1/tasks') {
      // Another client created a same-kind task while our response was lost.
      response.end(JSON.stringify({
        tasks: [rawTaskResponse(makeTask()), rawTaskResponse(other)],
      }));
      return;
    }
    response.end(JSON.stringify({ error: 'not_found' }));
  }, async (port) => {
    const plugin = makePlugin();
    plugin.session.port = port;
    plugin.app.vault.adapter = rootLayoutAdapter();
    const requestPath = '/v1/tasks';
    const requestBody = { kind: 'publish' };
    const signature = T.actionSignature('POST', requestPath, requestBody);
    const key = plugin.keys.keyFor(signature);
    plugin.pendingWorkspaceId = 'workspace-1';
    plugin.pending.set(signature, {
      signature,
      key,
      path: requestPath,
      body: requestBody,
      action: 'create',
      label: '创建任务',
      taskId: null,
      workspaceId: 'workspace-1',
      createdAt: '2026-11-23T00:00:00Z',
      lastError: '请求超时（15000 毫秒）。',
      attemptId: null,
      previousAttemptId: null,
      baselineTaskIds: ['task-1'],
    });

    // The other client's task is already visible in the local task list.
    plugin.data.tasks = [makeTask(), other];

    assert.equal(plugin.reconcilePendingReceipts(), 0);
    assert.equal(plugin.pending.size, 1);
    assert.equal(plugin.keys.has(signature), true);
    assert.deepEqual(plugin.pending.get(signature).candidates, ['task-other-client']);

    const outcome = await plugin.queryPendingReceipt(signature);
    assert.equal(outcome.settled, false);
    assert.deepEqual(outcome.candidates, ['task-other-client']);
    assert.match(outcome.detail, /其他客户端/);
    assert.equal(plugin.pending.size, 1);
    assert.equal(plugin.keys.has(signature), true);
    assert.equal(plugin.taskById('task-other-client').id, 'task-other-client');

    const { RlaWorkbenchView } = pluginModule;
    const view = Object.create(RlaWorkbenchView.prototype);
    view.plugin = plugin;
    const root = fakeDomElement();
    view.renderPendingReceipts(root, { interactive: true });
    const texts = domTextNodes(root);
    assert.ok(texts.some((text) => text.includes('候选线索')));
    assert.ok(texts.some((text) => text.includes('task-other-client')));
    assert.ok(texts.some((text) => text.includes('只有使用原键重放得到确切回执才结案')));

    // Only replaying the original request under the original key settles it.
    const result = await plugin.replayPendingReceipt(signature);
    assert.equal(posts, 1);
    assert.equal(seen[0].key, key);
    assert.equal(seen[0].body, JSON.stringify(requestBody));
    assert.equal(result.task.id, 'task-ours');
    assert.equal(plugin.pending.size, 0);
    assert.equal(plugin.keys.size, 0);
    // The other client's task is untouched.
    assert.equal(plugin.taskById('task-other-client').id, 'task-other-client');
  });
});

test('ordinary retry and handoff entries are blocked while a receipt is pending', async () => {
  let posts = 0;
  const failed = makeTask({ status: 'failed' });
  await withServer((request, response) => {
    if (request.method === 'GET' && request.url === '/v1/tasks/task-1') {
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify(rawTaskResponse(failed)));
      return;
    }
    posts += 1;
    response.writeHead(200, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify(rawTaskResponse(failed)));
  }, async (port) => {
    const plugin = makePlugin();
    plugin.session.port = port;
    const retryPath = '/v1/tasks/task-1/retry';
    const retrySignature = T.actionSignature('POST', retryPath, {});
    const retryKey = plugin.keys.keyFor(retrySignature);
    plugin.pendingWorkspaceId = 'workspace-1';
    plugin.pending.set(retrySignature, {
      signature: retrySignature,
      key: retryKey,
      path: retryPath,
      body: {},
      action: 'retry',
      label: '重试任务',
      taskId: 'task-1',
      workspaceId: 'workspace-1',
      createdAt: '2026-11-23T00:00:00Z',
      lastError: '请求超时（15000 毫秒）。',
      attemptId: null,
      previousAttemptId: 'attempt-1',
      baselineTaskIds: null,
    });

    await assert.rejects(
      () => plugin.retryTask('task-1'),
      (error) => error.code === 'pending_receipt',
    );

    const handoffPath = '/v1/tasks/task-1/handoff';
    const handoffSignature = T.actionSignature('POST', handoffPath, {});
    const handoffKey = plugin.keys.keyFor(handoffSignature);
    plugin.pending.set(handoffSignature, {
      signature: handoffSignature,
      key: handoffKey,
      path: handoffPath,
      body: {},
      action: 'handoff',
      label: '生成交接载荷',
      taskId: 'task-1',
      workspaceId: 'workspace-1',
      createdAt: '2026-11-23T00:00:00Z',
      lastError: '请求超时（15000 毫秒）。',
      attemptId: null,
      previousAttemptId: null,
      baselineTaskIds: null,
    });

    await assert.rejects(
      () => plugin.handoffTask('task-1'),
      (error) => error.code === 'pending_receipt',
    );

    assert.equal(posts, 0);
    assert.equal(plugin.pending.size, 2);
    assert.equal(plugin.pending.get(retrySignature).key, retryKey);
    assert.equal(plugin.pending.get(handoffSignature).key, handoffKey);
  });
});

test('an evicted pending key still blocks ordinary sends and replays with the saved key', async () => {
  let posts = 0;
  const seen = [];
  const created = makeTask({ id: 'task-created' });
  await withServer((request, response) => {
    if (request.method === 'POST' && request.url === '/v1/tasks') {
      let body = '';
      request.on('data', (chunk) => { body += chunk; });
      request.on('end', () => {
        posts += 1;
        seen.push({ key: request.headers['idempotency-key'], body });
        response.writeHead(200, { 'Content-Type': 'application/json' });
        response.end(JSON.stringify(rawTaskResponse(created)));
      });
      return;
    }
    response.writeHead(200, { 'Content-Type': 'application/json' });
    if (request.url === '/v1/snapshot') response.end(JSON.stringify(apiSnapshotBody()));
    else if (request.url === '/v1/tasks') response.end(JSON.stringify({ tasks: [] }));
    else if (request.url === '/v1/tasks/task-created') {
      response.end(JSON.stringify(rawTaskResponse(created)));
    } else response.end(JSON.stringify({ error: 'not_found' }));
  }, async (port) => {
    const plugin = makePlugin();
    plugin.session.port = port;
    plugin.app.vault.adapter = rootLayoutAdapter();
    plugin.data.tasks = [];
    const requestPath = '/v1/tasks';
    const requestBody = { kind: 'publish' };
    const signature = T.actionSignature('POST', requestPath, requestBody);
    const key = plugin.keys.keyFor(signature);
    plugin.pendingWorkspaceId = 'workspace-1';
    plugin.pending.set(signature, {
      signature,
      key,
      path: requestPath,
      body: requestBody,
      action: 'create',
      label: '创建任务',
      taskId: null,
      workspaceId: 'workspace-1',
      createdAt: '2026-11-23T00:00:00Z',
      lastError: '请求超时（15000 毫秒）。',
      attemptId: null,
      previousAttemptId: null,
      baselineTaskIds: [],
    });

    // The 200-entry KeyRing eviction removes the pending key from memory.
    for (let index = 0; index < 200; index += 1) {
      plugin.keys.keyFor(`evict-${index}-0123456789`);
    }
    assert.equal(plugin.keys.has(signature), false);
    assert.equal(plugin.pending.get(signature).key, key);

    // A normal create is refused without sending or minting a new key.
    await assert.rejects(
      () => plugin.createTask('publish', null),
      (error) => error.code === 'pending_receipt',
    );
    assert.equal(posts, 0);
    assert.equal(plugin.pending.size, 1);
    assert.equal(plugin.pending.get(signature).key, key);
    assert.equal(plugin.keys.has(signature), false);

    // The saved record still carries the exact original key for replay.
    const result = await plugin.replayPendingReceipt(signature);
    assert.equal(posts, 1);
    assert.equal(seen[0].key, key);
    assert.equal(seen[0].body, JSON.stringify(requestBody));
    assert.equal(result.task.id, 'task-created');
    assert.equal(plugin.pending.size, 0);
  });
});

test('switching workspaces clears pending requests and their idempotency keys', async () => {
  const plugin = makePlugin();
  plugin.state = 'offline';
  plugin.session = null;
  plugin.app.vault.adapter = fakeMarkerAdapter({
    'RLA-Workbench.json': markerText('workspace-2'),
    'Generated/keep': '',
    'Handwritten/keep': '',
    'Assets/keep': '',
  });
  const signature = T.actionSignature('POST', '/v1/tasks/task-1/run', { plan_sha256: SHA_B });
  const key = plugin.keys.keyFor(signature);
  plugin.pendingWorkspaceId = 'workspace-1';
  plugin.pending.set(signature, {
    signature,
    key,
    path: '/v1/tasks/task-1/run',
    body: { plan_sha256: SHA_B },
    action: 'run',
    label: '执行计划',
    taskId: 'task-1',
    workspaceId: 'workspace-1',
    createdAt: '2026-11-23T00:00:00Z',
    lastError: '请求超时。',
    attemptId: 'attempt-1',
    previousAttemptId: null,
    baselineTaskIds: null,
  });

  await withServer((request, response) => {
    response.writeHead(200, { 'Content-Type': 'application/json' });
    if (request.url === '/v1/snapshot') response.end(JSON.stringify(apiSnapshotBody('workspace-2')));
    else if (request.url === '/v1/tasks') response.end(JSON.stringify({ tasks: [] }));
    else response.end(JSON.stringify({ error: 'not_found' }));
  }, async (port) => {
    await plugin.connect({ port, token: TOKEN });
  });

  assert.equal(plugin.session.workspaceId, 'workspace-2');
  assert.equal(plugin.pending.size, 0);
  assert.equal(plugin.keys.size, 0);
  assert.equal(plugin.pendingWorkspaceId, null);
});

test('an unconfirmed approval reconnects and replays only through the explicit control', async () => {
  let posts = 0;
  const seen = [];
  const awaiting = makeTask({ status: 'awaiting_approval' });
  const approved = makeTask({
    status: 'approved',
    approval: { plan_sha256: SHA_B, input_sha256: SHA_A },
    events: [{
      type: 'approved',
      at: '2026-11-23T00:00:00Z',
      details: { type: 'approved', attempt_id: 'attempt-1', plan_sha256: SHA_B },
    }],
  });
  await withServer((request, response) => {
    if (request.method === 'POST' && request.url === '/v1/tasks/task-1/approve') {
      let body = '';
      request.on('data', (chunk) => { body += chunk; });
      request.on('end', () => {
        posts += 1;
        seen.push({ key: request.headers['idempotency-key'], body });
        if (posts === 1) {
          request.socket.destroy();
          return;
        }
        response.writeHead(200, { 'Content-Type': 'application/json' });
        response.end(JSON.stringify(rawTaskResponse(approved)));
      });
      return;
    }
    if (request.url === '/v1/snapshot') {
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify(apiSnapshotBody()));
      return;
    }
    if (request.url === '/v1/tasks' || request.url === '/v1/tasks/task-1') {
      response.writeHead(200, { 'Content-Type': 'application/json' });
      const task = posts >= 2 ? approved : awaiting;
      response.end(JSON.stringify(
        request.url === '/v1/tasks'
          ? { tasks: [rawTaskResponse(task)] }
          : rawTaskResponse(task),
      ));
      return;
    }
    response.writeHead(404, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({ error: 'not_found' }));
  }, async (port) => {
    const plugin = makePlugin();
    plugin.session.port = port;
    plugin.app.vault.adapter = rootLayoutAdapter();
    plugin.previews.set('task-1', { planSha: SHA_B, attemptId: 'attempt-1', sourceVersion: SHA_A });
    const signature = T.actionSignature('POST', '/v1/tasks/task-1/approve', { plan_sha256: SHA_B });

    await assert.rejects(
      () => plugin.approveTask('task-1', SHA_B),
      (error) => error.code === 'network',
    );
    assert.equal(posts, 1);
    assert.equal(plugin.pending.size, 1);
    assert.equal(plugin.keys.has(signature), true);

    assert.equal(plugin.disconnect(), true);
    assert.equal(plugin.pending.size, 1);
    await plugin.connect({ port, token: TOKEN });
    // The task is still awaiting approval, so read-only reconciliation must
    // leave the request pending and the key in memory.
    assert.equal(plugin.pending.size, 1);
    assert.equal(plugin.keys.has(signature), true);
    assert.equal(posts, 1);

    const result = await plugin.replayPendingReceipt(signature);
    assert.equal(posts, 2);
    assert.equal(seen[0].key, seen[1].key);
    assert.equal(seen[0].body, seen[1].body);
    assert.equal(seen[0].body, JSON.stringify({ plan_sha256: SHA_B }));
    assert.equal(result.task.status, 'approved');
    assert.equal(plugin.pending.size, 0);
    assert.equal(plugin.keys.size, 0);
    assert.equal(plugin.taskById('task-1').status, 'approved');
  });
});

test('the pending receipt entry stays visible when the latest task already succeeded', () => {
  const { RlaWorkbenchView } = pluginModule;
  const plugin = makePlugin();
  plugin.data.tasks = [makeTask({ status: 'succeeded' })];
  const requestPath = '/v1/tasks/task-1/run';
  const requestBody = { plan_sha256: SHA_B };
  const signature = T.actionSignature('POST', requestPath, requestBody);
  const key = plugin.keys.keyFor(signature);
  plugin.pendingWorkspaceId = 'workspace-1';
  plugin.pending.set(signature, {
    signature,
    key,
    path: requestPath,
    body: requestBody,
    action: 'run',
    label: '执行计划',
    taskId: 'task-1',
    workspaceId: 'workspace-1',
    createdAt: '2026-11-23T00:00:00Z',
    lastError: '请求超时（15000 毫秒）。',
    attemptId: 'attempt-1',
    previousAttemptId: null,
    baselineTaskIds: null,
  });

  const view = Object.create(RlaWorkbenchView.prototype);
  view.plugin = plugin;
  view.notice = null;
  const opened = [];
  view.openConfirm = (options) => opened.push(options);
  const root = fakeDomElement();
  view.renderPendingReceipts(root, { interactive: true });

  const texts = domTextNodes(root);
  assert.ok(texts.some((text) => text.includes('待核对操作（1）')));
  assert.ok(texts.some((text) => text.includes('执行计划') && text.includes('task-1')));
  assert.ok(texts.some((text) => text.includes('不会自动重发')));
  const buttons = domNodesByTag(root, 'button');
  const query = buttons.find((button) => button.text === '查询回执');
  const replay = buttons.find((button) => button.text === '使用原键重放');
  assert.ok(query);
  assert.ok(replay);
  assert.equal(query.disabled, false);
  assert.equal(replay.disabled, false);

  replay.listeners.click[0]();
  assert.equal(opened.length, 1);
  assert.equal(opened[0].title, '使用原键重放待核对操作');
  assert.equal(opened[0].confirmText, '重放原请求');
  assert.match(opened[0].message, /不会重复执行/);

  // A connection to another workspace cannot act on this receipt.
  plugin.session.workspaceId = 'workspace-2';
  const otherRoot = fakeDomElement();
  view.renderPendingReceipts(otherRoot, { interactive: true });
  const otherButtons = domNodesByTag(otherRoot, 'button');
  assert.equal(otherButtons.find((button) => button.text === '查询回执').disabled, true);
  assert.equal(otherButtons.find((button) => button.text === '使用原键重放').disabled, true);
});

test('both the connected view and the connect screen render the pending entry', () => {
  const { RlaWorkbenchView } = pluginModule;
  const view = Object.create(RlaWorkbenchView.prototype);
  view.plugin = makePlugin();
  view.notice = null;
  view.routes = [{ name: 'dashboard' }];
  view.contentEl = {
    scrollTop: 0,
    classList: { toggle() {} },
    contains() { return false; },
    empty() {},
    createDiv() { return fakeDomElement(); },
  };
  const calls = [];
  view.renderPendingReceipts = (parent, options) => calls.push(options);
  view.renderHeader = () => {};
  view.renderBanners = () => {};
  view.renderNotice = () => {};
  view.renderDashboard = () => {};
  view.renderConnect = () => {};

  // The latest task is succeeded; the entry must still be rendered.
  view.plugin.data.tasks = [makeTask({ status: 'succeeded' })];
  view.render();
  assert.deepEqual(calls, [{ interactive: true }]);

  view.plugin.session = null;
  view.render();
  assert.deepEqual(calls, [{ interactive: true }, { interactive: false }]);
});

test('pending receipts sit at the top of the scrollable main area', () => {
  const { RlaWorkbenchView } = pluginModule;
  const makeView = () => {
    const view = Object.create(RlaWorkbenchView.prototype);
    view.plugin = makePlugin();
    view.notice = null;
    view.routes = [{ name: 'dashboard' }];
    view.contentEl = fakeDomElement();
    view.closed = false;
    return view;
  };

  const connected = makeView();
  const calls = [];
  connected.renderHeader = () => {};
  connected.renderBanners = () => {};
  connected.renderNotice = () => {};
  connected.renderPendingReceipts = (parent, options) => {
    calls.push({ kind: 'pending', parent, options });
    parent.createDiv({ cls: 'pending-stub' });
  };
  connected.renderDashboard = (parent) => {
    calls.push({ kind: 'route', parent });
    parent.createDiv({ cls: 'route-stub' });
  };
  connected.render();

  const connectedMains = connected.contentEl.children.filter(
    (child) => child.classes.includes('rla-wb-main'),
  );
  assert.equal(connectedMains.length, 1);
  assert.equal(calls[0].kind, 'pending');
  assert.equal(calls[0].parent, connectedMains[0]);
  assert.deepEqual(calls[0].options, { interactive: true });
  assert.equal(calls[1].kind, 'route');
  assert.equal(calls[1].parent, connectedMains[0]);
  assert.deepEqual(
    connectedMains[0].children.map((child) => child.classes[0]),
    ['pending-stub', 'route-stub'],
  );

  const disconnected = makeView();
  const offlineCalls = [];
  disconnected.plugin.session = null;
  disconnected.plugin.state = 'offline';
  disconnected.renderConnect = (parent) => {
    offlineCalls.push({ kind: 'connect', parent });
    parent.createDiv({ cls: 'connect-stub' });
  };
  disconnected.renderPendingReceipts = (parent, options) => {
    offlineCalls.push({ kind: 'pending', parent, options });
    parent.createDiv({ cls: 'pending-stub' });
  };
  disconnected.render();

  const offlineMains = disconnected.contentEl.children.filter(
    (child) => child.classes.includes('rla-wb-main'),
  );
  assert.equal(offlineMains.length, 1);
  assert.deepEqual(offlineCalls.map((call) => call.kind), ['connect', 'pending']);
  assert.equal(offlineCalls[0].parent, offlineMains[0]);
  assert.equal(offlineCalls[1].parent, offlineMains[0]);
  assert.deepEqual(offlineCalls[1].options, { interactive: false });
  assert.deepEqual(
    offlineMains[0].children.map((child) => child.classes[0]),
    ['connect-stub', 'pending-stub'],
  );
});

/* ------------------------------------------------------------------ */
/* Lost responses and retained idempotency keys                        */
/* ------------------------------------------------------------------ */

test('recorded approval evidence binds the same attempt and plan hash', () => {
  const approval = { plan_sha256: SHA_B, input_sha256: SHA_A };
  const matching = makeTask({
    status: 'approved',
    approval,
    events: [{
      type: 'approved',
      at: '2026-11-23T00:00:00Z',
      details: { type: 'approved', attempt_id: 'attempt-1', plan_sha256: SHA_B },
    }],
  });
  assert.equal(T.approvalRecorded(matching, SHA_B), true);
  assert.equal(T.approvalRecorded(matching, SHA_A), false);

  const otherAttempt = makeTask({
    status: 'approved',
    approval,
    events: [{
      type: 'approved',
      at: '2026-11-23T00:00:00Z',
      details: { type: 'approved', attempt_id: 'attempt-2', plan_sha256: SHA_B },
    }],
  });
  assert.equal(T.approvalRecorded(otherAttempt, SHA_B), false);
  assert.equal(T.approvalRecorded(makeTask({ status: 'approved' }), SHA_B), false);
});

test('run reconciliation accepts only the same attempt, plan, and recorded result', () => {
  assert.equal(T.runRecordedForAttempt(makeTask({ status: 'succeeded' }), SHA_B, 'attempt-1'), true);
  assert.equal(T.runRecordedForAttempt(makeTask({ status: 'failed' }), SHA_B, 'attempt-1'), true);
  assert.equal(T.runRecordedForAttempt(makeTask({ status: 'waiting_for_acp', kind: 'paper_audit' }), SHA_B, 'attempt-1'), true);
  assert.equal(T.runRecordedForAttempt(makeTask({ status: 'running' }), SHA_B, 'attempt-1'), false);
  assert.equal(T.runRecordedForAttempt(makeTask({ status: 'approved' }), SHA_B, 'attempt-1'), false);
  assert.equal(T.runRecordedForAttempt(makeTask({ status: 'succeeded', attemptId: 'attempt-2' }), SHA_B, 'attempt-1'), false);
  assert.equal(T.runRecordedForAttempt(makeTask({ status: 'succeeded' }), SHA_A, 'attempt-1'), false);
});

test('approveTask reconciles a retained key although local state moved on', async () => {
  const plugin = makePlugin();
  const requestPath = '/v1/tasks/task-1/approve';
  const requestBody = { plan_sha256: SHA_B };
  const signature = T.actionSignature('POST', requestPath, requestBody);
  plugin.keys.keyFor(signature);
  plugin.data.envelope.sourceStatus = 'stale';
  plugin.data.tasks = [makeTask({ status: 'awaiting_approval' })];

  const approved = makeTask({
    status: 'approved',
    approval: { plan_sha256: SHA_B, input_sha256: SHA_A },
    events: [{
      type: 'approved',
      at: '2026-11-23T00:00:00Z',
      details: { type: 'approved', attempt_id: 'attempt-1', plan_sha256: SHA_B },
    }],
  });
  plugin.fetchTask = async () => approved;
  let posted = 0;
  plugin.postJson = async () => {
    posted += 1;
    return rawTaskResponse(approved);
  };

  const result = await plugin.approveTask('task-1', SHA_B);
  assert.equal(result.status, 'approved');
  assert.equal(posted, 0);
  assert.equal(plugin.keys.has(signature), false);
  assert.equal(plugin.taskById('task-1').status, 'approved');
});

test('runTask reconciles a retained key when the same attempt already ran', async () => {
  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter();
  const requestPath = '/v1/tasks/task-1/run';
  const requestBody = { plan_sha256: SHA_B };
  const signature = T.actionSignature('POST', requestPath, requestBody);
  plugin.keys.keyFor(signature);
  plugin.previews.set('task-1', { planSha: SHA_B, attemptId: 'attempt-1', sourceVersion: SHA_A });
  plugin.data.envelope.sourceStatus = 'stale';

  const succeeded = makeTask({ status: 'succeeded' });
  plugin.fetchTask = async () => succeeded;
  plugin.getJson = async (requestPath) => {
    if (requestPath === '/v1/snapshot') {
      const snapshot = apiSnapshotBody();
      snapshot.active_batch = BATCH_ID;
      return snapshot;
    }
    if (requestPath === '/v1/tasks') return { tasks: [rawTaskResponse(succeeded)] };
    throw new Error(`Unexpected path ${requestPath}`);
  };
  let posted = 0;
  plugin.postJson = async () => {
    posted += 1;
    return rawTaskResponse(succeeded);
  };

  const result = await plugin.runTask('task-1', SHA_B);
  assert.equal(result.status, 'succeeded');
  assert.equal(posted, 0);
  assert.equal(plugin.keys.has(signature), false);
  assert.equal(plugin.data.envelope.activeBatch, BATCH_ID);
  assert.equal(plugin.publicationCheck, null);
});

test('runTask never resends an unrecorded retained request automatically', async () => {
  const plugin = makePlugin();
  const requestPath = '/v1/tasks/task-1/run';
  const requestBody = { plan_sha256: SHA_B };
  const signature = T.actionSignature('POST', requestPath, requestBody);
  plugin.keys.keyFor(signature);
  plugin.previews.set('task-1', { planSha: SHA_B, attemptId: 'attempt-1', sourceVersion: SHA_A });

  const approved = makeTask({ status: 'approved' });
  plugin.fetchTask = async () => approved;
  let posted = 0;
  plugin.postJson = async () => {
    posted += 1;
    return rawTaskResponse(makeTask({ status: 'succeeded' }));
  };

  await assert.rejects(
    () => plugin.runTask('task-1', SHA_B),
    (error) => error.code === 'pending_receipt'
      && /待核对操作/.test(error.message)
      && /原键重放/.test(error.message),
  );
  // A lost response must be reconciled read-only; the explicit view control
  // owns any replay.
  assert.equal(posted, 0);
  assert.equal(plugin.keys.has(signature), true);
});

test('result_verified events are clues, not exact result receipts', async () => {
  const plugin = makePlugin();
  const task = makeTask({
    status: 'waiting_for_acp',
    events: [{
      type: 'result_verified',
      at: '2026-11-23T00:00:00Z',
      details: {
        type: 'result_verified',
        attempt_id: 'attempt-1',
        plan_sha256: SHA_B,
      },
    }],
  });
  plugin.data.tasks = [task];
  const requestPath = '/v1/tasks/task-1/result';
  const requestBody = {
    task_id: 'task-1',
    attempt_id: 'attempt-1',
    input_sha256: SHA_A,
    artifact_sha256: SHA_B,
  };
  const signature = T.actionSignature('POST', requestPath, requestBody);
  const key = plugin.keys.keyFor(signature);
  plugin.pendingWorkspaceId = 'workspace-1';
  plugin.pending.set(signature, {
    signature,
    key,
    path: requestPath,
    body: requestBody,
    action: 'result',
    label: '提交产物摘要',
    taskId: 'task-1',
    workspaceId: 'workspace-1',
    createdAt: '2026-11-23T00:00:00Z',
    lastError: '请求超时（15000 毫秒）。',
    attemptId: null,
    previousAttemptId: null,
    baselineTaskIds: null,
  });

  const outcome = plugin.evaluatePendingReceipt(plugin.pending.get(signature));
  assert.equal(outcome.settled, false);
  assert.equal(outcome.clues.length, 1);
  assert.match(outcome.clues[0], /result_verified/);
  assert.match(outcome.detail, /不含产物摘要/);

  assert.equal(plugin.reconcilePendingReceipts(), 0);
  assert.equal(plugin.pending.size, 1);
  assert.equal(plugin.keys.has(signature), true);
  assert.deepEqual(plugin.pending.get(signature).clues, outcome.clues);

  const { RlaWorkbenchView } = pluginModule;
  const view = Object.create(RlaWorkbenchView.prototype);
  view.plugin = plugin;
  const root = fakeDomElement();
  view.renderPendingReceipts(root, { interactive: true });
  const texts = domTextNodes(root);
  assert.ok(texts.some((text) => text.includes('候选线索')));
  assert.ok(texts.some((text) => text.includes('result_verified')));
  assert.ok(texts.some((text) => text.includes('不证明本次产物')));

  // Only the exact request under the original key settles the receipt.
  const pendingRecord = plugin.pending.get(signature);
  let captured = null;
  plugin.postJson = async (path, body, options) => {
    captured = { path, body, options };
    return rawTaskResponse(makeTask({ status: 'succeeded', events: [] }));
  };
  plugin.fetchTask = async () => makeTask({ status: 'succeeded', events: [] });
  const result = await plugin.replayPendingReceipt(signature);
  assert.equal(captured.path, requestPath);
  assert.deepEqual(captured.body, requestBody);
  assert.equal(captured.options.pendingReplay, pendingRecord);
  assert.equal(captured.options.timeoutMs, undefined);
  assert.equal(result.task.status, 'succeeded');
  assert.equal(plugin.pending.size, 0);
  assert.equal(plugin.keys.size, 0);
});

test('replaying a publish run keeps its dedicated synchronous budget', async () => {
  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter();
  const requestPath = '/v1/tasks/task-1/run';
  const requestBody = { plan_sha256: SHA_B };
  const signature = T.actionSignature('POST', requestPath, requestBody);
  const key = plugin.keys.keyFor(signature);
  plugin.data.tasks = [makeTask({ kind: 'publish', status: 'approved' })];
  plugin.pendingWorkspaceId = 'workspace-1';
  plugin.pending.set(signature, {
    signature,
    key,
    path: requestPath,
    body: requestBody,
    action: 'run',
    label: '执行计划',
    taskId: 'task-1',
    workspaceId: 'workspace-1',
    createdAt: '2026-11-23T00:00:00Z',
    lastError: '请求超时（60000 毫秒）。',
    attemptId: 'attempt-1',
    previousAttemptId: null,
    baselineTaskIds: null,
  });

  let captured = null;
  plugin.postJson = async (path, body, options) => {
    captured = { path, body, options };
    return rawTaskResponse(makeTask({ status: 'succeeded' }));
  };
  plugin.fetchTask = async () => makeTask({ status: 'succeeded' });
  plugin.getJson = async (path) => {
    if (path === '/v1/snapshot') {
      const snapshot = apiSnapshotBody();
      snapshot.active_batch = BATCH_ID;
      return snapshot;
    }
    if (path === '/v1/tasks') return { tasks: [rawTaskResponse(makeTask({ status: 'succeeded' }))] };
    throw new Error(`Unexpected path ${path}`);
  };

  const result = await plugin.replayPendingReceipt(signature);
  assert.equal(captured.options.timeoutMs, T.PUBLISH_RUN_TIMEOUT_MS);
  assert.equal(captured.options.timeoutMs, 60000);
  assert.equal(result.task.status, 'succeeded');
  assert.equal(plugin.pending.size, 0);
  assert.equal(plugin.data.envelope.activeBatch, BATCH_ID);
  assert.equal(plugin.publicationCheck, null);
});

test('replaying a completed create or reading keeps the current record', async () => {
  const plugin = makePlugin();
  const createPath = '/v1/tasks';
  const createBody = { kind: 'publish' };
  const createSignature = T.actionSignature('POST', createPath, createBody);
  const createKey = plugin.keys.keyFor(createSignature);
  plugin.data.tasks = [makeTask({ id: 'task-created', status: 'succeeded' })];
  plugin.pendingWorkspaceId = 'workspace-1';
  plugin.pending.set(createSignature, {
    signature: createSignature,
    key: createKey,
    path: createPath,
    body: createBody,
    action: 'create',
    label: '创建任务',
    taskId: null,
    workspaceId: 'workspace-1',
    createdAt: '2026-11-23T00:00:00Z',
    lastError: '请求超时（15000 毫秒）。',
    attemptId: null,
    previousAttemptId: null,
    baselineTaskIds: ['task-1'],
  });
  plugin.postJson = async () => rawTaskResponse(makeTask({
    id: 'task-created',
    status: 'awaiting_approval',
  }));
  plugin.fetchTask = async (taskId) => {
    assert.equal(taskId, 'task-created');
    return makeTask({ id: 'task-created', status: 'succeeded' });
  };

  const createResult = await plugin.replayPendingReceipt(createSignature);
  assert.equal(createResult.task.status, 'succeeded');
  assert.equal(plugin.taskById('task-created').status, 'succeeded');

  const readingPath = '/v1/reading-events';
  const existingBody = { paper_id: 'p01', status: 'read' };
  const existingSignature = T.actionSignature('POST', readingPath, existingBody);
  const existingKey = plugin.keys.keyFor(existingSignature);
  plugin.pending.set(existingSignature, {
    signature: existingSignature,
    key: existingKey,
    path: readingPath,
    body: existingBody,
    action: 'reading',
    label: '记录阅读状态',
    taskId: null,
    workspaceId: 'workspace-1',
    createdAt: '2026-11-23T00:00:00Z',
    lastError: '请求超时（15000 毫秒）。',
    attemptId: null,
    previousAttemptId: null,
    baselineTaskIds: null,
  });
  plugin.data.envelope.reading.p01 = 'deep_read';
  plugin.postJson = async () => ({ ok: true });
  await plugin.replayPendingReceipt(existingSignature);
  // A historical receipt must not regress the current snapshot status.
  assert.equal(plugin.data.envelope.reading.p01, 'deep_read');

  const absentBody = { paper_id: 'p02', status: 'deep_read' };
  const absentSignature = T.actionSignature('POST', readingPath, absentBody);
  const absentKey = plugin.keys.keyFor(absentSignature);
  plugin.pending.set(absentSignature, {
    signature: absentSignature,
    key: absentKey,
    path: readingPath,
    body: absentBody,
    action: 'reading',
    label: '记录阅读状态',
    taskId: null,
    workspaceId: 'workspace-1',
    createdAt: '2026-11-23T00:00:00Z',
    lastError: '请求超时（15000 毫秒）。',
    attemptId: null,
    previousAttemptId: null,
    baselineTaskIds: null,
  });
  await plugin.replayPendingReceipt(absentSignature);
  assert.equal(plugin.data.envelope.reading.p02, 'deep_read');
  assert.equal(plugin.pending.size, 0);
  assert.equal(plugin.keys.size, 0);
});

test('drift conflicts keep the real API shape and the appended edit', () => {
  const diffLines = [
    `--- a/Generated/${BATCH_ID}/Dashboard.md`,
    `+++ b/Generated/${BATCH_ID}/Dashboard.md`,
    '@@ -1,3 +1,4 @@',
  ];
  for (let index = 0; index < 120; index += 1) diffLines.push(` line ${index}`);
  diffLines.push('+External P1 fixture edit.');
  const diff = diffLines.join('\n');

  const envelope = T.normalizeSnapshotPayload({
    workspace_id: 'workspace-1',
    source_status: 'fresh',
    snapshot: null,
    conflicts: [
      {
        path: `Generated/${BATCH_ID}/Dashboard.md`,
        area: 'generated',
        kind: 'modified',
        expected_sha256: SHA_A,
        observed_sha256: SHA_B,
        diff,
      },
      {
        path: `Generated/${BATCH_ID}/Missing.md`,
        area: 'generated',
        kind: 'deleted',
        expected_sha256: SHA_A,
        observed_sha256: null,
        diff: '',
      },
    ],
  }, 'workspace-1');

  assert.equal(envelope.conflicts.length, 2);
  const conflict = envelope.conflicts[0];
  assert.equal(conflict.structured, true);
  assert.equal(conflict.path, `Generated/${BATCH_ID}/Dashboard.md`);
  assert.equal(conflict.area, 'generated');
  assert.equal(conflict.kind, 'modified');
  assert.equal(conflict.expected, SHA_A);
  assert.equal(conflict.observed, SHA_B);
  assert.equal(envelope.conflicts[1].observed, '');

  const excerpt = T.diffExcerpt(conflict.diff);
  assert.equal(excerpt.truncated, true);
  assert.ok(excerpt.totalLines > T.DIFF_EXCERPT_MAX_LINES);
  assert.ok(excerpt.text.includes('+External P1 fixture edit.'));
});

test('diff excerpts expose long-line and line-count truncation with full returned text', () => {
  const longLineDiff = `@@ -0,0 +1 @@\n+${'x'.repeat(1200)}`;
  const longLineExcerpt = T.diffExcerpt(longLineDiff);
  assert.equal(longLineExcerpt.truncated, true);
  assert.ok(longLineExcerpt.text.includes('已截断'));

  const shortLineDiff = Array.from({ length: 80 }, (_, index) => ` context-${index}`).join('\n');
  assert.ok(shortLineDiff.length < 4000);
  const excerpt = T.diffExcerpt(shortLineDiff);
  assert.equal(excerpt.truncated, true);
  assert.equal(excerpt.totalLines, 80);

  const root = fakeDomElement();
  T.renderConflictDiff(root, shortLineDiff);
  const details = domNodesByTag(root, 'details')[0];
  const summary = domNodesByTag(details, 'summary')[0];
  assert.equal(summary.text, '查看全部服务返回文本（服务端上限 262,144 字符）');
  details.open = true;
  details.dispatch('toggle');
  const returnedText = domNodesByTag(details, 'pre')[0];
  assert.equal(returnedText.text, shortLineDiff);
});

test('rendered drift conflicts expose structured fields and the visible diff', () => {
  const { RlaWorkbenchView } = pluginModule;
  const diffLines = ['--- a/Dashboard.md', '+++ b/Dashboard.md', '@@ -1 +1,2 @@', ' unchanged'];
  for (let index = 0; index < 90; index += 1) diffLines.push(` line ${index}`);
  diffLines.push('+External P1 fixture edit.');
  const view = Object.create(RlaWorkbenchView.prototype);
  const root = fakeDomElement();
  view.renderConflicts(root, [
    T.conflictRecord({
      path: `Generated/${BATCH_ID}/Dashboard.md`,
      area: 'generated',
      kind: 'modified',
      expected_sha256: SHA_A,
      observed_sha256: SHA_B,
      diff: diffLines.join('\n'),
    }),
    T.conflictRecord('legacy conflict text'),
  ]);

  const texts = domTextNodes(root);
  assert.ok(texts.some((text) => text.includes('服务报告冲突')));
  assert.ok(texts.some((text) => text.includes(
    `generated · Generated/${BATCH_ID}/Dashboard.md · modified`,
  )));
  assert.ok(texts.some((text) => text.includes('期望 SHA-256')));
  assert.ok(texts.some((text) => text.includes('实际 SHA-256')));
  const hashes = domNodesByClass(root, 'rla-wb-hash-chip').map((chip) => chip.attrs['data-full']);
  assert.ok(hashes.includes(SHA_A));
  assert.ok(hashes.includes(SHA_B));
  assert.ok(texts.some((text) => text.includes('legacy conflict text')));

  const pres = domNodesByTag(root, 'pre');
  assert.ok(pres.some((pre) => pre.text.includes('+External P1 fixture edit.')));
  const summaries = domNodesByTag(root, 'summary');
  assert.equal(summaries.length, 1);
  assert.equal(summaries[0].text, '查看全部服务返回文本（服务端上限 262,144 字符）');
});

test('snapshot normalization and snapshot/plan views retain and page all 101 conflicts', () => {
  const longDiff = `+${'x'.repeat(21000)}-TAIL-CONFLICT-EVIDENCE`;
  const rawConflicts = Array.from({ length: 101 }, (_, index) => ({
    path: `Generated/conflict-${index + 1}.md`,
    area: 'generated',
    kind: 'modified',
    expected_sha256: SHA_A,
    observed_sha256: SHA_B,
    diff: index === 100 ? longDiff : '',
  }));
  const snapshotBody = apiSnapshotBody();
  snapshotBody.conflicts = rawConflicts;
  const normalized = T.normalizeSnapshotPayload(snapshotBody, 'workspace-1');
  assert.equal(normalized.conflicts.length, 101);
  assert.equal(normalized.conflicts[100].path, 'Generated/conflict-101.md');
  assert.equal(normalized.conflicts[100].diff, longDiff);

  const snapshotView = Object.create(pluginModule.RlaWorkbenchView.prototype);
  snapshotView.copyText = () => {};
  const snapshotRoot = fakeDomElement();
  snapshotView.renderConflicts(snapshotRoot, normalized.conflicts);
  const bannerText = domTextNodes(snapshotRoot).join(' ');
  assert.match(bannerText, /101 项只读对账冲突/);
  const list = domNodesByClass(snapshotRoot, 'rla-wb-conflict-list')[0];
  assert.equal(list.children.length, 50);
  const snapshotMore = domNodesByClass(snapshotRoot, 'rla-wb-snapshot-conflict-pagination-button')[0];
  assert.ok(snapshotMore);
  snapshotMore.click();
  snapshotMore.click();
  assert.equal(list.children.length, 101);
  assert.match(domTextNodes(list.children[100]).join(' '), /Generated\/conflict-101\.md/);
  const conflictDiffDetails = domNodesByTag(list.children[100], 'details')[0];
  assert.ok(conflictDiffDetails);
  conflictDiffDetails.open = true;
  conflictDiffDetails.dispatch('toggle');
  assert.equal(domNodesByTag(conflictDiffDetails, 'pre')[0].text, longDiff);

  const plan = {
    kind: 'rla_workbench_publish_plan',
    batch_id: 'batch-2',
    changes: [],
    conflicts: rawConflicts,
    recovery: { target_dir: 'Generated/batch-2' },
  };
  assert.equal(T.planConflicts(plan).length, 101);
  assert.match(T.planSummaryText(plan), /冲突：101 项/);
  const gated = T.computeTaskControls(makeTask({ status: 'approved', plan }), {
    online: true,
    busy: false,
    screenFresh: true,
    preview: { planSha: SHA_B, sourceVersion: SHA_A },
  });
  assert.equal(gated.run.enabled, false);
  assert.match(gated.run.reason, /冲突/);

  const planView = Object.create(pluginModule.RlaWorkbenchView.prototype);
  planView.plugin = makePlugin();
  planView.copyText = () => {};
  const planRoot = fakeDomElement();
  planView.renderPlanCard(planRoot, makeTask({ plan }), null);
  const tbody = domNodesByTag(planRoot, 'tbody')[0];
  assert.equal(tbody.children.length, 50);
  const planMore = domNodesByClass(planRoot, 'rla-wb-plan-conflict-pagination-button')[0];
  assert.ok(planMore);
  planMore.click();
  planMore.click();
  assert.equal(tbody.children.length, 101);
  assert.match(domTextNodes(tbody.children[100]).join(' '), /Generated\/conflict-101\.md/);
});

test('background polling preserves snapshot conflict review only for matching route, workspace, and evidence', async () => {
  const firstDiff = `+tail-evidence-${'x'.repeat(21000)}`;
  const revisedDiff = `+revised-tail-evidence-${'y'.repeat(21000)}`;
  const makeConflicts = (tailPath, tailDiff) => Array.from({ length: 101 }, (_, index) => ({
    path: index === 100 ? tailPath : `Generated/conflict-${index + 1}.md`,
    area: 'generated',
    kind: 'modified',
    expected_sha256: SHA_A,
    observed_sha256: SHA_B,
    diff: index === 100 ? tailDiff : '',
  }));
  let conflicts = makeConflicts('Generated/conflict-101.md', firstDiff);
  let currentSnapshot = apiSnapshotBody();
  currentSnapshot.conflicts = conflicts;
  currentSnapshot.snapshot.version = SHA_A;

  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter();
  plugin.session.workspaceId = 'workspace-1';
  plugin.getJson = async (requestPath) => {
    if (requestPath === '/v1/snapshot') return currentSnapshot;
    if (requestPath === '/v1/tasks') return { tasks: [] };
    throw new Error(`Unexpected path ${requestPath}`);
  };
  const leaf = {};
  const view = new pluginModule.RlaWorkbenchView(leaf, plugin);
  plugin.app.workspace.getLeavesOfType = () => [{ view }];
  view.render();

  const list = () => domNodesByClass(view.contentEl, 'rla-wb-conflict-list')[0];
  const loadAllConflicts = () => {
    const more = domNodesByClass(view.contentEl, 'rla-wb-snapshot-conflict-pagination-button')[0];
    assert.ok(more);
    while (!more.disabled) more.click();
  };
  const openTailDiff = (expectedDiff) => {
    const tail = list().children[100];
    assert.ok(tail);
    const details = domNodesByTag(tail, 'details')[0];
    assert.ok(details);
    details.open = true;
    details.dispatch('toggle');
    assert.equal(domNodesByTag(details, 'pre')[0].text, expectedDiff);
    return details;
  };

  await plugin.poll();
  assert.equal(plugin.data.envelope.conflicts.length, 101, `${plugin.state}: ${plugin.lastError || 'poll did not refresh conflicts'}`);
  assert.equal(list().children.length, 50);
  loadAllConflicts();
  const expandedTail = openTailDiff(firstDiff);
  assert.equal(expandedTail.open, true);
  assert.deepEqual(Object.keys(view.snapshotConflictProgress).sort(), [
    'displayedConflicts', 'identity', 'openConflictDiffs',
  ]);
  assert.deepEqual(Object.keys(view.snapshotConflictProgress.identity).sort(), [
    'evidenceSha256', 'leaf', 'routeKey', 'workspaceId',
  ]);

  currentSnapshot = apiSnapshotBody();
  currentSnapshot.snapshot.version = SHA_C;
  currentSnapshot.conflicts = conflicts;
  await plugin.poll();
  assert.equal(plugin.data.envelope.snapshot.version, SHA_C, 'poll renders the newest snapshot');
  assert.equal(list().children.length, 101);
  const preservedTail = list().children[100];
  const preservedDetails = domNodesByTag(preservedTail, 'details')[0];
  assert.equal(preservedDetails.open, true);
  assert.equal(domNodesByTag(preservedDetails, 'pre')[0].text, firstDiff);

  conflicts = makeConflicts('Generated/conflict-101-revised.md', revisedDiff);
  currentSnapshot = apiSnapshotBody();
  currentSnapshot.snapshot.version = SHA_B;
  currentSnapshot.conflicts = conflicts;
  await plugin.poll();
  assert.equal(list().children.length, 50, 'changed evidence resets the page on the same route');
  assert.equal(view.snapshotConflictProgress.displayedConflicts, 50);
  loadAllConflicts();
  assert.match(domTextNodes(list().children[100]).join(' '), /conflict-101-revised\.md/);
  const revisedTailDetails = domNodesByTag(list().children[100], 'details')[0];
  assert.equal(!!revisedTailDetails.open, false);
  revisedTailDetails.open = true;
  revisedTailDetails.dispatch('toggle');
  assert.equal(domNodesByTag(revisedTailDetails, 'pre')[0].text, revisedDiff);

  view.routes = [{ name: 'tasks' }];
  await plugin.poll();
  assert.equal(view.snapshotConflictProgress.identity.routeKey, 'tasks');
  assert.equal(list().children.length, 50, 'switching the visible route resets snapshot review progress');
  loadAllConflicts();
  const taskCenterTail = list().children[100];
  const taskCenterDetails = domNodesByTag(taskCenterTail, 'details')[0];
  taskCenterDetails.open = true;
  taskCenterDetails.dispatch('toggle');
  assert.equal(domNodesByTag(taskCenterDetails, 'pre')[0].text, revisedDiff);

  await plugin.poll();
  assert.equal(list().children.length, 101, 'the task center also preserves pages across background broadcasts');
  assert.equal(domNodesByTag(list().children[100], 'details')[0].open, true);

  plugin.session.workspaceId = 'workspace-2';
  plugin.app.vault.adapter = rootLayoutAdapter('workspace-2');
  currentSnapshot = apiSnapshotBody('workspace-2');
  currentSnapshot.conflicts = conflicts;
  await plugin.poll();
  assert.equal(plugin.data.envelope.workspaceId, 'workspace-2');
  assert.equal(view.snapshotConflictProgress.identity.workspaceId, 'workspace-2');
  assert.equal(list().children.length, 50, 'changing workspaces resets snapshot review progress');
});

test('task-detail diff rendering keeps short diffs fully visible', () => {
  const root = fakeDomElement();
  const excerpt = T.renderConflictDiff(root, '-old\n+external');
  assert.equal(excerpt.truncated, false);
  const pres = domNodesByTag(root, 'pre');
  assert.equal(pres.length, 1);
  assert.ok(pres[0].text.includes('+external'));
  assert.equal(domNodesByTag(root, 'summary').length, 0);
});

test('file diff expansion reads the full returned text above the former 8000-character limit', () => {
  const filePath = 'Generated/batch-2/large.md';
  const diff = [
    '--- /dev/null',
    `+++ ${filePath}`,
    '@@ -0,0 +1 @@',
    `+${'x'.repeat(10000)}`,
  ].join('\n');
  assert.ok(diff.length > 8000);
  const task = makeTask({
    plan: {
      kind: 'rla_workbench_publish_plan',
      batch_id: 'batch-2',
      changes: [{
        path: filePath,
        before_path: null,
        after_sha256: SHA_A,
        diff,
      }],
      conflicts: [],
      recovery: { target_dir: 'Generated/batch-2' },
    },
  });
  const view = Object.create(pluginModule.RlaWorkbenchView.prototype);
  view.plugin = makePlugin();
  const root = fakeDomElement();

  view.renderPlanCard(root, task, null);
  const details = domNodesByClass(root, 'rla-wb-file-diff-details')[0];
  assert.ok(details);
  assert.equal(domNodesByClass(root, 'rla-wb-diff-line').length, 0, 'collapsed file diffs do not eagerly create line nodes');
  details.open = true;
  details.dispatch('toggle');

  const full = domNodesByClass(details, 'rla-wb-full-diff')[0];
  assert.ok(full);
  full.open = true;
  full.dispatch('toggle');
  const fullText = domNodesByTag(full, 'pre')[0];
  assert.equal(fullText.text, diff);
  assert.equal(fullText.text.length, diff.length);
});

test('all plan files remain accessible in pages above 200 while 28-file plans stay unpaged', () => {
  const makePlanTask = (count) => makeTask({
    plan: {
      kind: 'rla_workbench_publish_plan',
      batch_id: 'batch-2',
      changes: Array.from({ length: count }, (_, index) => ({
        path: `Generated/batch-2/file-${index + 1}.md`,
        before_sha256: SHA_A,
        after_sha256: SHA_B,
      })),
      conflicts: [],
      recovery: { target_dir: 'Generated/batch-2' },
    },
  });
  const view = Object.create(pluginModule.RlaWorkbenchView.prototype);
  view.plugin = makePlugin();

  const largeRoot = fakeDomElement();
  const largeTask = makePlanTask(205);
  assert.equal(T.extractPlanFiles(largeTask.plan).length, 205);
  view.renderPlanCard(largeRoot, largeTask, null);
  assert.equal(domNodesByClass(largeRoot, 'rla-wb-diff-card').length, 50);
  const more = domNodesByClass(largeRoot, 'rla-wb-file-pagination-button')[0];
  assert.ok(more);
  while (!more.disabled) more.click();
  assert.equal(domNodesByClass(largeRoot, 'rla-wb-diff-card').length, 205);
  assert.match(more.text, /已显示全部 205 项/);
  assert.ok(domTextNodes(largeRoot).includes('Generated/batch-2/file-205.md'));

  const standardRoot = fakeDomElement();
  view.renderPlanCard(standardRoot, makePlanTask(28), null);
  assert.equal(domNodesByClass(standardRoot, 'rla-wb-diff-card').length, 28);
  assert.equal(domNodesByClass(standardRoot, 'rla-wb-file-pagination-button').length, 0);
});

test('poll redraw preserves same-plan file pages and expansions, then resets for a new plan', async () => {
  const longDiff = [
    '--- /dev/null',
    '+++ Generated/batch-2/file-1.md',
    '@@ -0,0 +1,80 @@',
    ...Array.from({ length: 80 }, (_, index) => `+line-${index} ${'x'.repeat(80)}`),
  ].join('\n');
  const buildTask = (planSha256, status = 'awaiting_approval', attemptId = 'attempt-1') => makeTask({
    status,
    attemptId,
    planSha256,
    plan: {
      kind: 'rla_workbench_publish_plan',
      batch_id: planSha256 === SHA_C ? 'batch-3' : 'batch-2',
      changes: Array.from({ length: 75 }, (_, index) => {
        const path = `Generated/batch-2/file-${index + 1}.md`;
        return {
          path,
          before_path: null,
          after_sha256: SHA_A,
          diff: index === 0 ? longDiff : null,
        };
      }),
      conflicts: [],
      evidence: { source: 'synthetic fixture' },
      recovery: {
        target_dir: 'Generated/batch-2',
        rollback: { instruction: 'restore the preserved synthetic batch' },
      },
    },
  });

  const plugin = makePlugin();
  plugin.app.vault.adapter = rootLayoutAdapter();
  plugin.session.workspaceId = 'workspace-1';
  let currentTask = buildTask(SHA_B);
  plugin.data.tasks = [currentTask];
  plugin.getJson = async (path) => {
    if (path === '/v1/snapshot') return apiSnapshotBody();
    if (path === '/v1/tasks') return { tasks: [rawTaskResponse(currentTask)] };
    throw new Error(`Unexpected path ${path}`);
  };

  const leaf = {};
  const view = new pluginModule.RlaWorkbenchView(leaf, plugin);
  const document = fakeDocumentFor(view);
  const leaves = [{ view }];
  plugin.app.workspace.getLeavesOfType = () => leaves;
  view.routes = [{ name: 'task', taskId: currentTask.id }];
  view.render();

  let more = domNodesByClass(view.contentEl, 'rla-wb-file-pagination-button')[0];
  assert.ok(more);
  assert.equal(more.attrs['data-review-plan-control'], 'plan:file-pagination');
  more.focus();
  await plugin.poll();
  more = domNodesByClass(view.contentEl, 'rla-wb-file-pagination-button')[0];
  assert.equal(document.activeElement, more, 'poll should restore focus to the matching plan pagination control');
  more.click();
  assert.equal(domNodesByClass(view.contentEl, 'rla-wb-diff-card').length, 75);
  const firstDiff = domNodesByClass(view.contentEl, 'rla-wb-file-diff-details')[0];
  firstDiff.open = true;
  firstDiff.dispatch('toggle');
  const firstDiffSummary = domNodesByTag(firstDiff, 'summary')[0];
  firstDiffSummary.focus();
  const fullDiff = domNodesByClass(firstDiff, 'rla-wb-full-diff')[0];
  assert.ok(fullDiff);
  fullDiff.open = true;
  fullDiff.dispatch('toggle');
  const rawPlan = domNodesByClass(view.contentEl, 'rla-wb-plan-raw-data')[0];
  rawPlan.open = true;
  const recoveryDetails = domNodesByTag(view.contentEl, 'details')
    .find((details) => details.attrs['data-review-plan-detail'] === 'recovery-rollback');
  const evidenceDetails = domNodesByTag(view.contentEl, 'details')
    .find((details) => details.attrs['data-review-plan-detail'] === 'section:证据');
  assert.ok(recoveryDetails);
  assert.ok(evidenceDetails);
  recoveryDetails.open = true;
  evidenceDetails.open = true;

  currentTask = buildTask(SHA_B, 'approved');
  await plugin.poll();
  assert.equal(plugin.taskById('task-1').status, 'approved');
  assert.equal(domNodesByClass(view.contentEl, 'rla-wb-diff-card').length, 75);
  const restoredDiff = domNodesByClass(view.contentEl, 'rla-wb-file-diff-details')[0];
  assert.equal(restoredDiff.open, true);
  assert.equal(document.activeElement, domNodesByTag(restoredDiff, 'summary')[0]);
  const restoredFull = domNodesByClass(restoredDiff, 'rla-wb-full-diff')[0];
  assert.equal(restoredFull.open, true);
  assert.equal(domNodesByTag(restoredFull, 'pre')[0].text, longDiff);
  assert.equal(domNodesByClass(view.contentEl, 'rla-wb-plan-raw-data')[0].open, true);
  assert.equal(domNodesByTag(view.contentEl, 'details')
    .find((details) => details.attrs['data-review-plan-detail'] === 'recovery-rollback').open, true);
  assert.equal(domNodesByTag(view.contentEl, 'details')
    .find((details) => details.attrs['data-review-plan-detail'] === 'section:证据').open, true);
  assert.ok(domTextNodes(view.contentEl).includes('已批准（未执行）'));

  const planCopy = domNodesByClass(view.contentEl, 'rla-wb-hash-chip')
    .find((button) => button.attrs['data-review-plan-control'] === 'plan:sha256');
  assert.ok(planCopy);
  planCopy.focus();
  await plugin.poll();
  const restoredPlanCopy = domNodesByClass(view.contentEl, 'rla-wb-hash-chip')
    .find((button) => button.attrs['data-review-plan-control'] === 'plan:sha256');
  assert.equal(document.activeElement, restoredPlanCopy, 'poll should restore focus to the matching plan copy control');

  currentTask = buildTask(SHA_C, 'awaiting_approval');
  await plugin.poll();
  assert.equal(domNodesByClass(view.contentEl, 'rla-wb-diff-card').length, 50);
  const resetDiff = domNodesByClass(view.contentEl, 'rla-wb-file-diff-details')[0];
  assert.equal(!!resetDiff.open, false);
  assert.equal(document.activeElement, document.body, 'a replacement plan must not inherit focus');
  assert.equal(domNodesByClass(view.contentEl, 'rla-wb-full-diff').length, 0);
  assert.equal(domNodesByClass(view.contentEl, 'rla-wb-plan-raw-data')[0].open, false);
  assert.equal(domNodesByTag(view.contentEl, 'details')
    .find((details) => details.attrs['data-review-plan-detail'] === 'recovery-rollback').open, false);
  assert.equal(domNodesByTag(view.contentEl, 'details')
    .find((details) => details.attrs['data-review-plan-detail'] === 'section:证据').open, false);

  const planChangedMore = domNodesByClass(view.contentEl, 'rla-wb-file-pagination-button')[0];
  planChangedMore.click();
  const expandedAfterPlanChange = domNodesByClass(view.contentEl, 'rla-wb-file-diff-details')[0];
  expandedAfterPlanChange.open = true;
  expandedAfterPlanChange.dispatch('toggle');
  domNodesByClass(expandedAfterPlanChange, 'rla-wb-full-diff')[0].open = true;
  domNodesByClass(view.contentEl, 'rla-wb-plan-raw-data')[0].open = true;

  plugin.session.workspaceId = 'workspace-2';
  plugin.data.envelope.workspaceId = 'workspace-2';
  currentTask = buildTask(SHA_C, 'approved');
  plugin.data.tasks = [currentTask];
  plugin.broadcast();
  assert.equal(domNodesByClass(view.contentEl, 'rla-wb-diff-card').length, 50);
  assert.equal(domNodesByClass(view.contentEl, 'rla-wb-plan-raw-data')[0].open, false);

  const workspaceMore = domNodesByClass(view.contentEl, 'rla-wb-file-pagination-button')[0];
  workspaceMore.click();
  domNodesByClass(view.contentEl, 'rla-wb-plan-raw-data')[0].open = true;
  currentTask = buildTask(SHA_C, 'approved', 'attempt-2');
  plugin.data.tasks = [currentTask];
  plugin.broadcast();
  assert.equal(domNodesByClass(view.contentEl, 'rla-wb-diff-card').length, 50);
  assert.equal(domNodesByClass(view.contentEl, 'rla-wb-plan-raw-data')[0].open, false);
});

test('successful publish exposes only the indexed Dashboard whose binary digest matches the plan', async () => {
  const path = `Generated/${BATCH_ID}/Dashboard.md`;
  const succeeded = T.normalizeTask(rawTaskResponse(makeTask({
    status: 'succeeded',
    plan: {
      ...makeTask().plan,
      batch_id: BATCH_ID,
      changes: [{ path, after_sha256: DASHBOARD_SHA256 }],
    },
    effects: [`vault/${path}`],
    events: [
      {
        type: 'publication_verified',
        at: '2026-11-30T00:00:00Z',
        attempt_id: 'attempt-1',
        plan_sha256: SHA_B,
      },
      {
        type: 'succeeded',
        at: '2026-11-30T00:00:01Z',
        attempt_id: 'attempt-1',
        plan_sha256: SHA_B,
        error: null,
        effect_count: 1,
      },
    ],
  })));
  assert.deepEqual(succeeded.dashboardReceipt, { path, sha256: DASHBOARD_SHA256 });
  assert.equal(succeeded.events[0].details.attempt_id, 'attempt-1', 'the event remains available in its existing JSON detail');
  const plugin = makePlugin();
  plugin.data.tasks = [succeeded];
  plugin.app.vault.getAbstractFileByPath = (vaultPath) => new FakeTFile(vaultPath);
  plugin.app.vault.readBinary = async () => Buffer.from(DASHBOARD_BYTES);
  const opened = [];
  plugin.app.workspace.getLeaf = () => ({ openFile: async (file) => opened.push(file.path) });
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.routes = [{ name: 'task', taskId: succeeded.id }];
  view.render();

  let action;
  view.runAction = (fn) => {
    action = Promise.resolve().then(fn);
    return action;
  };
  const entry = domNodesByTag(view.contentEl, 'button')
    .find((button) => button.text === '打开生成总览');
  assert.ok(entry);
  entry.click();
  await action;
  assert.deepEqual(opened, [`vault/${path}`]);
  const binaryReads = [];
  plugin.app.vault.readBinary = async (file) => {
    binaryReads.push(file.path);
    return Buffer.from(DASHBOARD_BYTES);
  };
  await plugin.openVaultFile('Assets/p1.pdf');
  assert.deepEqual(binaryReads, [], 'ordinary indexed file opens keep the existing no-hash-read path');
  assert.deepEqual(opened, [`vault/${path}`, 'vault/Assets/p1.pdf']);

  const rejected = [
    makeTask({ ...succeeded, status: 'awaiting_approval' }),
    makeTask({ ...succeeded, kind: 'paper_audit' }),
    makeTask({ ...succeeded, effects: [`vault/Generated/${BATCH_ID}/manifest.json`] }),
    makeTask({
      ...succeeded,
      plan: { ...succeeded.plan, changes: [{ path: `Generated/${BATCH_ID}/Paper-p01.md` }] },
    }),
    makeTask({
      ...succeeded,
      plan: { ...succeeded.plan, batch_id: '../outside' },
    }),
  ];
  for (const task of rejected) {
    const root = fakeDomElement();
    view.renderEffects(root, T.normalizeTask(rawTaskResponse(task)));
    assert.equal(domNodesByTag(root, 'button').some((button) => button.text === '打开生成总览'), false);
  }

  plugin.app.vault.readBinary = async () => Buffer.from('modified Dashboard');
  view.runAction = pluginModule.RlaWorkbenchView.prototype.runAction.bind(view);
  const openedBeforeMismatch = opened.length;
  await view.handleOpenFile(path, DASHBOARD_SHA256);
  assert.equal(view.notice.kind, 'error');
  assert.match(view.notice.text, /SHA-256 不符/);
  assert.equal(opened.length, openedBeforeMismatch, 'a modified Dashboard is never opened');
  await assert.rejects(
    () => plugin.openVaultFile(path, DASHBOARD_SHA256),
    (error) => error.code === 'file_changed' && /SHA-256 不符/.test(error.message),
  );
  plugin.app.vault.readBinary = async () => { throw new Error('read denied'); };
  await assert.rejects(
    () => plugin.openVaultFile(path, DASHBOARD_SHA256),
    (error) => error.code === 'file_unavailable' && /无法读取/.test(error.message),
  );

  plugin.app.vault.getAbstractFileByPath = () => null;
  const unindexed = fakeDomElement();
  view.renderEffects(unindexed, succeeded);
  assert.equal(domNodesByTag(unindexed, 'button').some((button) => button.text === '打开生成总览'), false);
  await assert.rejects(
    () => plugin.openVaultFile(path, DASHBOARD_SHA256),
    (error) => error.code === 'file_unavailable' && /索引中没有/.test(error.message),
  );
});

test('reconciled publish receipt exposes Dashboard proof beyond the event and effect display caps', async () => {
  const path = `Generated/${BATCH_ID}/Dashboard.md`;
  const effects = Array.from({ length: 201 }, (_, index) => `vault/Generated/${BATCH_ID}/extra-${index}.md`);
  effects[200] = `vault/${path}`;
  const events = Array.from({ length: 500 }, (_, index) => ({
    type: 'progress',
    at: `2026-11-30T00:${String(Math.floor(index / 60)).padStart(2, '0')}:${String(index % 60).padStart(2, '0')}Z`,
    progress_index: index,
  }));
  events.push({
    type: 'reconciled',
    at: '2026-11-30T01:00:00Z',
    attempt_id: 'attempt-1',
    outcome: 'succeeded',
  });
  events.push({
    type: 'succeeded',
    at: '2026-11-30T01:00:01Z',
    attempt_id: 'attempt-1',
    plan_sha256: SHA_B,
    error: null,
    effect_count: effects.length,
  });
  const raw = rawTaskResponse(makeTask({
    status: 'succeeded',
    plan: {
      ...makeTask().plan,
      batch_id: BATCH_ID,
      changes: [{ path, after_sha256: DASHBOARD_SHA256 }],
    },
    effects,
    events,
  }));
  const normalized = T.normalizeTask(raw);
  assert.equal(normalized.events.length, 500, 'event display normalization keeps its existing cap');
  assert.equal(normalized.effects.length, 200, 'effect display normalization keeps its existing cap');
  assert.equal(normalized.effects.includes(`vault/${path}`), false, 'the dashboard effect falls beyond the display cap');
  assert.deepEqual(normalized.dashboardReceipt, { path, sha256: DASHBOARD_SHA256 }, 'proof is selected from the complete raw receipt');
  assert.equal(normalized.events[0].details.progress_index, 0, 'the bounded event JSON remains available');

  const plugin = makePlugin();
  plugin.app.vault.getAbstractFileByPath = (vaultPath) => new FakeTFile(vaultPath);
  plugin.app.vault.readBinary = async () => Buffer.from(DASHBOARD_BYTES);
  const opened = [];
  plugin.app.workspace.getLeaf = () => ({ openFile: async (file) => opened.push(file.path) });
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  const root = fakeDomElement();
  view.renderEffects(root, normalized);
  const entry = domNodesByTag(root, 'button').find((button) => button.text === '打开生成总览');
  assert.ok(entry, 'the verified recovered Dashboard remains available beyond display caps');
  assert.equal(domNodesByTag(root, 'li').length, 200, 'the effects UI itself remains capped');
  await plugin.openVaultFile(path, normalized.dashboardReceipt.sha256);
  assert.deepEqual(opened, [`vault/${path}`], 'a recovered publication opens after its planned digest matches');

  const invalidReceipts = [];
  const needsReview = JSON.parse(JSON.stringify(raw));
  needsReview.status = 'needs_review';
  invalidReceipts.push(needsReview);
  const wrongAttempt = JSON.parse(JSON.stringify(raw));
  wrongAttempt.events[500].attempt_id = 'other-attempt';
  invalidReceipts.push(wrongAttempt);
  const wrongDigest = JSON.parse(JSON.stringify(raw));
  wrongDigest.events[501].plan_sha256 = SHA_C;
  invalidReceipts.push(wrongDigest);
  const wrongEffectCount = JSON.parse(JSON.stringify(raw));
  wrongEffectCount.events[501].effect_count -= 1;
  invalidReceipts.push(wrongEffectCount);
  for (const invalid of invalidReceipts) {
    const invalidRoot = fakeDomElement();
    view.renderEffects(invalidRoot, T.normalizeTask(invalid));
    assert.equal(
      domNodesByTag(invalidRoot, 'button').some((button) => button.text === '打开生成总览'),
      false,
    );
  }
});

test('task responses accept the frozen handoff envelope around task_body', () => {
  const task = T.normalizeTaskResponse({
    task_id: 'task-1',
    kind: 'paper_audit',
    attempt_id: 'attempt-1',
    task_body: rawTaskResponse(makeTask({ kind: 'paper_audit', status: 'waiting_for_acp' })),
  });
  assert.equal(task.id, 'task-1');
  assert.equal(task.status, 'waiting_for_acp');
  assert.equal(T.normalizeTaskResponse(rawTaskResponse(makeTask())).id, 'task-1');
});

test('automatic handoff normalization retains the lease deadline', () => {
  const normalized = T.normalizeTask(rawTaskResponse(makeTask({
    kind: 'paper_audit',
    status: 'waiting_for_acp',
    handoff: {
      task_id: 'task-1',
      attempt_id: 'attempt-1',
      input_sha256: SHA_A,
      artifact_path: 'results/task/attempt/paper-audit.json',
      instructions: 'synthetic handoff',
      input: {},
      lease_expires_at: '2026-11-26T12:05:00Z',
    },
  })));
  assert.equal(normalized.handoff.leaseExpiresAt, '2026-11-26T12:05:00Z');
});

/* ------------------------------------------------------------------ */
/* Leaf reuse and focus restoration                                    */
/* ------------------------------------------------------------------ */

function makeFocusLeaf() {
  const calls = [];
  const leaf = {
    view: { containerEl: { focus: (options) => calls.push({ target: 'focus', options }) } },
  };
  const workspace = {
    getLeavesOfType: (type) => {
      calls.push({ target: 'leaves', type });
      return [leaf];
    },
    getLeaf: (create) => {
      calls.push({ target: 'getLeaf', create });
      return null;
    },
    revealLeaf: (target) => {
      calls.push({ target: 'reveal', leaf: target });
      return Promise.resolve();
    },
    setActiveLeaf: (target, options) => {
      calls.push({ target: 'active', leaf: target, options });
    },
  };
  return { leaf, workspace, calls };
}

function makeFocusPlugin(workspace) {
  return makePlugin({
    app: { vault: { adapter: null, getAbstractFileByPath: () => null }, workspace },
  });
}

test('activating the workbench reveals and focuses the reused leaf', async () => {
  const { leaf, workspace, calls } = makeFocusLeaf();
  const plugin = makeFocusPlugin(workspace);
  await plugin.activateView();
  assert.equal(calls.filter((call) => call.target === 'getLeaf').length, 0);
  assert.equal(calls.find((call) => call.target === 'leaves').type, T.VIEW_TYPE);
  assert.equal(calls.find((call) => call.target === 'reveal').leaf, leaf);
  const active = calls.find((call) => call.target === 'active');
  assert.equal(active.leaf, leaf);
  assert.deepEqual(active.options, { focus: true });
  assert.ok(calls.some((call) => call.target === 'focus'));
});

test('activating the workbench creates the view before revealing it', async () => {
  const calls = [];
  const leaf = {
    setViewState: async (state) => calls.push({ target: 'viewState', state }),
    view: { containerEl: { focus: () => calls.push({ target: 'focus' }) } },
  };
  const workspace = {
    getLeavesOfType: () => [],
    getLeaf: (create) => {
      calls.push({ target: 'getLeaf', create });
      return leaf;
    },
    revealLeaf: (target) => {
      calls.push({ target: 'reveal', leaf: target });
      return Promise.resolve();
    },
    setActiveLeaf: (target, options) => {
      calls.push({ target: 'active', leaf: target, options });
    },
  };
  const plugin = makeFocusPlugin(workspace);
  await plugin.activateView();
  assert.deepEqual(calls[0], { target: 'getLeaf', create: true });
  assert.deepEqual(calls[1], { target: 'viewState', state: { type: T.VIEW_TYPE, active: true } });
  assert.equal(calls.find((call) => call.target === 'reveal').leaf, leaf);
  assert.equal(calls.find((call) => call.target === 'active').leaf, leaf);
});

test('closing a confirmation returns focus to the existing workbench leaf', async () => {
  const { leaf, workspace, calls } = makeFocusLeaf();
  const plugin = makeFocusPlugin(workspace);
  const view = new pluginModule.RlaWorkbenchView(leaf, plugin);
  view.app = plugin.app;

  let closedCallback = null;
  pluginModule.RlaConfirmModal.prototype.open = function openStub() {
    closedCallback = this.options.onClosed;
  };
  try {
    view.openConfirm({ title: '确认', onConfirm: async () => {} });
  } finally {
    delete pluginModule.RlaConfirmModal.prototype.open;
  }
  assert.equal(typeof closedCallback, 'function');
  closedCallback();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(calls.find((call) => call.target === 'reveal').leaf, leaf);
  assert.equal(calls.find((call) => call.target === 'active').leaf, leaf);
});

test('focus restoration respects a closed or detached workbench view', async () => {
  const { leaf, workspace, calls } = makeFocusLeaf();
  const plugin = makeFocusPlugin(workspace);
  const view = new pluginModule.RlaWorkbenchView(leaf, plugin);
  view.app = plugin.app;

  view.closed = true;
  view.restoreInteractionFocus();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(calls.length, 0);

  view.closed = false;
  workspace.getLeavesOfType = () => [];
  view.restoreInteractionFocus();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(calls.length, 0);
});

test('the confirmation modal notifies its owner after closing', () => {
  let closed = 0;
  const modal = new pluginModule.RlaConfirmModal({}, { onClosed: () => { closed += 1; } });
  modal.onClose();
  assert.equal(closed, 1);
});

/* ------------------------------------------------------------------ */
/* Offline visual assets and interaction state                         */

test('offline Geist font bytes, OFL notice, and 4px spacing grid are intact', () => {
  const cssPath = path.join(PLUGIN_DIR, 'styles.css');
  const css = fs.readFileSync(cssPath, 'utf8');
  const fontMatch = css.match(/src:\s*url\(data:font\/woff2;base64,([A-Za-z0-9+/=]+)\)\s*format\('woff2'\)/);
  assert.ok(fontMatch, 'the Geist font must be embedded as a data URL');
  assert.equal((css.match(/@font-face\b/g) || []).length, 1);
  const font = Buffer.from(fontMatch[1], 'base64');
  assert.equal(font.length, 69488);
  assert.equal(
    crypto.createHash('sha256').update(font).digest('hex'),
    '3626eba547294501c8a4d662c7d9ea3b49734409a4c5a1ccf12fa86429b1687e',
  );
  assert.match(css, /Copyright \(c\) 2023 Vercel, in collaboration with basement\.studio/);
  assert.match(css, /SIL OPEN FONT LICENSE Version 1\.1/);
  assert.match(css, /Reserved Font Name/);
  assert.doesNotMatch(css, /https?:\/\//);

  const spacingRules = [...css.matchAll(/^\s*(margin(?:-[\w-]+)?|padding(?:-[\w-]+)?|gap|row-gap|column-gap)\s*:\s*([^;]+);/gm)];
  assert.ok(spacingRules.length > 40);
  for (const [, property, value] of spacingRules) {
    for (const token of value.matchAll(/(-?\d+(?:\.\d+)?)px/g)) {
      const pixels = Number(token[1]);
      assert.equal(pixels % 4, 0, `${property}: ${value}`);
    }
  }
  for (const size of [12, 13, 14, 16, 20, 28]) {
    assert.match(css, new RegExp(`font-size:\\s*${size}px`), `${size}px type scale`);
  }
  assert.match(css, /\.rla-wb-view \.is-hidden/);
  assert.match(css, /\.rla-wb-modal-shell \.is-hidden/);
  assert.doesNotMatch(css, /^\.is-hidden\s*\{/m);
  assert.match(css, /box-shadow:\s*none(?:\s*!important)?;/);
  assert.doesNotMatch(css, /(?:linear|radial)-gradient|border-style:\s*dashed/i);
  assert.match(css, /\.rla-wb-category-button\s*\{[^}]*border-left: 4px solid/s);
  assert.match(css, /\.rla-wb-stat-progress\s*\{/);
  const iconBox = css.match(/\.rla-wb-icon-box\s*\{([^}]+)\}/);
  assert.ok(iconBox);
  assert.match(iconBox[1], /width:\s*24px/);
  assert.match(iconBox[1], /height:\s*24px/);
});

test('host theme tokens and scoped button overrides keep the interface readable', () => {
  const css = fs.readFileSync(path.join(PLUGIN_DIR, 'styles.css'), 'utf8');
  assert.match(css, /\.workspace-leaf-content \.view-content\.rla-wb-view/);
  assert.match(css, /--rla-bg:\s*var\(--background-primary/);
  assert.match(css, /--rla-muted:\s*var\(--text-normal/);
  assert.match(css, /color-mix\(in srgb/);
  assert.doesNotMatch(css, /--color-[\w-]+-rgb/);
  assert.doesNotMatch(css, /\.theme-dark\s/);
  assert.match(css, /\.workspace-leaf-content \.view-content\.rla-wb-view \.rla-wb-title-cell button\.rla-wb-title-button[\s\S]*?white-space: normal !important/);
  assert.match(css, /\.workspace-leaf-content \.view-content\.rla-wb-view \.rla-wb-nav button\.rla-wb-nav-button[\s\S]*?background: transparent !important[\s\S]*?box-shadow: none !important/);
  assert.match(css, /\.workspace-leaf-content \.view-content\.rla-wb-view \.rla-wb-category button\.rla-wb-category-button[\s\S]*?border-left: 4px solid/);
  assert.match(css, /@container rla-view \(max-width: 480px\)/);
  assert.doesNotMatch(css, /@container rla-content \(max-width: (?:480|340)px\)/);
  assert.match(css, /\.rla-wb-task-actions-card\s*\{[^}]*position: static/s);
  assert.match(css, /prefers-reduced-motion: reduce/);
  assert.match(css, /\.rla-wb-menu-layer\s*\{[\s\S]*?position: absolute;[\s\S]*?top: 0;[\s\S]*?right: 0;[\s\S]*?bottom: 0;[\s\S]*?left: 0;/);
});

test('Reicon outline SVGs use native strokes and the required transparent container', () => {
  const source = fs.readFileSync(MAIN_PATH, 'utf8');
  assert.match(source, /Copyright \(c\) 2025 REICON/);
  assert.match(source, /MIT License/);
  assert.match(source, /vector-effect/);
  assert.match(source, /createSvg\('svg'/);
  assert.doesNotMatch(source, /innerHTML|outerHTML|insertAdjacentHTML/);
  assert.doesNotMatch(source, /https?:\/\/(?!doi\.org\/)/);
  assert.match(source, /https:\/\/doi\.org\//);

  const host = fakeDomElement();
  const box = T.createIcon(host, 'Book6');
  assert.ok(box.classList.contains('rla-wb-icon-box'));
  const svg = box.children[0];
  assert.equal(svg.tag, 'svg');
  assert.equal(svg.getAttribute('width'), '18');
  assert.equal(svg.getAttribute('height'), '18');
  assert.equal(svg.getAttribute('viewBox'), '0 0 24 24');
  assert.equal(svg.getAttribute('fill'), 'none');
  assert.ok(svg.children.length > 0);
  for (const shape of svg.children) {
    assert.equal(shape.getAttribute('stroke'), 'currentColor');
    assert.equal(shape.getAttribute('stroke-width'), '1.5');
    assert.equal(shape.getAttribute('stroke-linecap'), 'round');
    assert.equal(shape.getAttribute('stroke-linejoin'), 'round');
    assert.equal(shape.getAttribute('vector-effect'), 'non-scaling-stroke');
    const hasGeometry = shape.getAttribute('d') || shape.getAttribute('points')
      || (shape.tag === 'line'
        && ['x1', 'y1', 'x2', 'y2'].every((attribute) => shape.getAttribute(attribute) !== null))
      || (shape.tag === 'circle'
        && ['cx', 'cy', 'r'].every((attribute) => shape.getAttribute(attribute) !== null));
    assert.ok(hasGeometry, `${shape.tag} must include its native geometry`);
  }
  assert.equal(T.REICON_OUTLINE_PATHS.Refresh3.length > 0, true);
  assert.equal(T.REICON_OUTLINE_PATHS.Folder4.length > 0, true);
  for (const [name, shapes] of Object.entries(T.REICON_OUTLINE_PATHS)) {
    assert.ok(shapes.length > 0, name);
    for (const shape of shapes) {
      assert.equal(shape.attrs.stroke, 'currentColor', name);
      assert.doesNotMatch(shape.attrs.fill || '', /^(?!none$).+/i, name);
      assert.ok(
        shape.attrs.d || shape.attrs.points
          || (shape.tag === 'line' && shape.attrs.x1 && shape.attrs.y1 && shape.attrs.x2 && shape.attrs.y2)
          || (shape.tag === 'circle' && shape.attrs.cx && shape.attrs.cy && shape.attrs.r),
        `${name} ${shape.tag} must carry native geometry`,
      );
    }
  }
  assert.equal(T.REICON_OUTLINE_PATHS.EyeOpen.length, 6);
  assert.equal(T.REICON_OUTLINE_PATHS.Xmark.length, 2);
});

test('createButton binds once and honors a live disabled value after SHA input', () => {
  const host = fakeDomElement();
  let opened = null;
  const task = {
    id: 'task-1',
    attemptId: 'attempt-1',
    handoff: {
      taskId: 'task-1',
      attemptId: 'attempt-1',
      inputSha256: SHA_A,
      artifactPath: 'results/task-1/attempt-1/paper-audit.json',
    },
  };
  const view = Object.create(pluginModule.RlaWorkbenchView.prototype);
  view.resultDrafts = new Map();
  view.openConfirm = (options) => { opened = options; };
  const form = fakeDomElement();
  view.renderResultForm(form, task, { result: { enabled: true, reason: '' } }, { ok: true });
  const input = domNodesByTag(form, 'input')[0];
  const submit = domNodesByTag(form, 'button').find((button) => button.text === '提交产物摘要');
  assert.ok(input);
  assert.ok(submit);
  assert.equal(submit.disabled, true);
  input.value = SHA_B;
  input.dispatch('input');
  assert.equal(submit.disabled, false);
  submit.click();
  assert.equal(opened.title, '提交产物摘要');
  assert.match(opened.message, /独立核验产物/);
});

test('menu reducer applies the 120ms open and 220ms close deadlines', () => {
  let state = T.reduceMenu(T.initialMenuState(), { type: 'OPEN' }, 0);
  state = T.reduceMenu(state, { type: 'ENTER_PARENT', parent: 'categories' }, 0);
  const openGeneration = state.generation;
  assert.equal(state.openDueAt, 120);
  assert.equal(T.reduceMenu(state, { type: 'OPEN_DUE', generation: openGeneration }, 119).activeParent, null);
  state = T.reduceMenu(state, { type: 'OPEN_DUE', generation: openGeneration }, 120);
  assert.equal(state.activeParent, 'categories');

  state = T.reduceMenu(state, { type: 'LEAVE_PARENT', parent: 'categories' }, 0);
  const closeGeneration = state.generation;
  assert.equal(state.closeDueAt, 220);
  assert.equal(T.reduceMenu(state, { type: 'CLOSE_DUE', generation: closeGeneration }, 219).activeParent, 'categories');
  state = T.reduceMenu(state, { type: 'CLOSE_DUE', generation: closeGeneration }, 220);
  assert.equal(state.activeParent, null);
  assert.equal(state.open, true);
});

test('menu reducer cancels a delayed parent after the pointer leaves before 120ms', () => {
  let state = T.reduceMenu(T.initialMenuState(), { type: 'OPEN' }, 0);
  state = T.reduceMenu(state, { type: 'ENTER_PARENT', parent: 'categories' }, 0);
  const scheduledOpenGeneration = state.generation;
  assert.equal(state.openDueAt, 120);

  state = T.reduceMenu(state, {
    type: 'LEAVE_PARENT',
    parent: 'categories',
    point: { x: 24, y: 28 },
  }, 25);
  assert.equal(state.pendingParent, null);
  assert.equal(state.openDueAt, null);

  state = T.reduceMenu(state, {
    type: 'LEAVE_MENU',
    point: { x: 10, y: 20 },
  }, 30);
  const leaveGeneration = state.generation;
  state = T.reduceMenu(state, {
    type: 'OPEN_DUE',
    generation: leaveGeneration,
  }, 120);
  assert.equal(state.activeParent, null);
  assert.equal(state.pendingParent, null);
  assert.equal(state.open, true);
  assert.notEqual(state.generation, scheduledOpenGeneration);

  state = T.reduceMenu(state, { type: 'CLOSE_DUE', generation: leaveGeneration }, 250);
  assert.equal(state.open, false);
});

test('menu reducer rejects stale timer generations after a parent change', () => {
  let state = T.reduceMenu(T.initialMenuState(), { type: 'OPEN' }, 0);
  state = T.reduceMenu(state, { type: 'ENTER_PARENT', parent: 'categories' }, 0);
  const staleGeneration = state.generation;
  state = T.reduceMenu(state, { type: 'ENTER_PARENT', parent: 'actions' }, 10);
  const currentGeneration = state.generation;
  assert.notEqual(currentGeneration, staleGeneration);
  const stale = T.reduceMenu(state, { type: 'OPEN_DUE', generation: staleGeneration }, 120);
  assert.equal(stale.activeParent, null);
  state = T.reduceMenu(state, { type: 'OPEN_DUE', generation: currentGeneration }, 130);
  assert.equal(state.activeParent, 'actions');
});

test('menu placement flips left and right and clamps to the viewport', () => {
  const viewport = { width: 400, height: 300 };
  const panel = { left: 0, top: 0, right: 180, bottom: 100, width: 180, height: 100 };
  const right = T.menuPanelPlacement(
    { left: 20, top: 40, right: 48, bottom: 76 }, panel, viewport, 'submenu',
  );
  assert.equal(right.side, 'right');
  assert.equal(right.left, 56);
  const left = T.menuPanelPlacement(
    { left: 340, top: 270, right: 380, bottom: 296 }, panel, viewport, 'submenu',
  );
  assert.equal(left.side, 'left');
  assert.equal(left.left, 152);
  assert.equal(left.top, 192);
  const root = T.menuPanelPlacement(
    { left: 360, top: 268, right: 392, bottom: 296 }, panel, viewport, 'root',
  );
  assert.ok(root.left + panel.width <= viewport.width - 8);
  assert.ok(root.top + panel.height <= viewport.height - 8);
});

test('menu placement stacks when a narrow leaf cannot fit both panels and clamps short panels', () => {
  const panel = { left: 0, top: 0, right: 224, bottom: 120, width: 224, height: 120 };
  const stacked = T.menuPanelPlacement(
    { left: 190, top: 32, right: 414, bottom: 96 },
    panel,
    { width: 432, height: 240 },
    'submenu',
  );
  assert.equal(stacked.stacked, true);
  assert.equal(stacked.side, 'below');
  assert.equal(stacked.left, 8);

  const shortPanel = T.menuPanelPlacement(
    { left: 300, top: 200, right: 524, bottom: 230 },
    { ...panel, height: 520, bottom: 520 },
    { width: 900, height: 240 },
    'submenu',
  );
  assert.equal(shortPanel.stacked, false);
  assert.equal(shortPanel.top, 8);
});

test('safe triangle includes edges, supports both sides, and rejects degeneracy', () => {
  const rect = { left: 100, top: 0, right: 220, bottom: 100 };
  const apex = { x: 20, y: 50 };
  assert.equal(T.isPointInSafeTriangle({ x: 60, y: 50 }, apex, rect, 'right'), true);
  assert.equal(T.isPointInSafeTriangle({ x: 100, y: 0 }, apex, rect, 'right'), true);
  assert.equal(T.isPointInSafeTriangle({ x: 100, y: 100 }, apex, rect, 'right'), true);
  assert.equal(T.isPointInSafeTriangle({ x: 60, y: 5 }, apex, rect, 'right'), false);
  assert.equal(T.isPointInSafeTriangle({ x: 250, y: 50 }, { x: 300, y: 50 }, rect, 'left'), true);
  assert.equal(T.isPointInSafeTriangle({ x: 100, y: 50 }, { x: 100, y: 50 }, rect, 'right'), false);
  assert.equal(T.isPointInSafeTriangle({ x: 120, y: 10 }, apex, { left: 100, top: 10, right: 200, bottom: 10 }, 'right'), false);
  assert.equal(T.isPointInSafeTriangle({ x: 60, y: 50 }, apex, rect, 'above'), false);
});

test('safe triangle protects vertical travel into a stacked submenu', () => {
  const child = { left: 40, top: 100, right: 200, bottom: 220 };
  const apex = { x: 100, y: 40 };
  assert.equal(T.isPointInSafeTriangle({ x: 104, y: 80 }, apex, child, 'below'), true);
  assert.equal(T.isPointInSafeTriangle({ x: 12, y: 80 }, apex, child, 'below'), false);
  assert.equal(T.isPointInSafeTriangle({ x: 104, y: 240 }, apex, child, 'below'), false);
});

test('safe triangle delays diagonal sibling switching, then switches on exit or pause', () => {
  const triangle = {
    apex: { x: 20, y: 50 },
    childRect: { left: 100, top: 0, right: 220, bottom: 100 },
    side: 'right',
  };
  let state = T.reduceMenu(T.initialMenuState(), { type: 'OPEN' }, 0);
  state = T.reduceMenu(state, { type: 'ENTER_PARENT', parent: 'categories', immediate: true }, 0);
  state = T.reduceMenu(state, { type: 'LEAVE_PARENT', parent: 'categories', ...triangle }, 0);
  state = T.reduceMenu(state, {
    type: 'ENTER_PARENT', parent: 'actions', point: { x: 60, y: 50 },
  }, 10);
  const firstOpenGeneration = state.generation;
  state = T.reduceMenu(state, { type: 'POINTER_MOVE', point: { x: 62, y: 48 } }, 100);
  state = T.reduceMenu(state, { type: 'OPEN_DUE', generation: firstOpenGeneration }, 130);
  assert.equal(state.activeParent, 'categories');
  assert.equal(state.openDueAt, 220);
  const pauseGeneration = state.generation;
  state = T.reduceMenu(state, { type: 'OPEN_DUE', generation: pauseGeneration }, 220);
  assert.equal(state.activeParent, 'actions');

  state = T.reduceMenu(state, { type: 'LEAVE_PARENT', parent: 'actions', ...triangle }, 300);
  state = T.reduceMenu(state, { type: 'ENTER_PARENT', parent: 'categories', point: { x: 60, y: 50 } }, 310);
  state = T.reduceMenu(state, { type: 'POINTER_MOVE', point: { x: 60, y: 5 } }, 350);
  const exitGeneration = state.generation;
  assert.equal(state.openDueAt, 470);
  assert.equal(T.reduceMenu(state, { type: 'OPEN_DUE', generation: exitGeneration }, 469).activeParent, 'actions');
  state = T.reduceMenu(state, { type: 'OPEN_DUE', generation: exitGeneration }, 470);
  assert.equal(state.activeParent, 'categories');
});

test('reverse movement and entering the submenu cancel pending closes and switches', () => {
  const triangle = {
    apex: { x: 20, y: 50 },
    childRect: { left: 100, top: 0, right: 220, bottom: 100 },
    side: 'right',
  };
  let state = T.reduceMenu(T.initialMenuState(), { type: 'OPEN' }, 0);
  state = T.reduceMenu(state, { type: 'ENTER_PARENT', parent: 'categories', immediate: true }, 0);
  state = T.reduceMenu(state, { type: 'LEAVE_PARENT', parent: 'categories', ...triangle }, 10);
  const closeGeneration = state.generation;
  state = T.reduceMenu(state, { type: 'ENTER_PARENT', parent: 'actions', point: { x: 60, y: 50 } }, 20);
  const switchGeneration = state.generation;
  state = T.reduceMenu(state, { type: 'ENTER_PARENT', parent: 'categories', point: { x: 50, y: 50 } }, 30);
  assert.equal(state.pendingParent, null);
  assert.equal(T.reduceMenu(state, { type: 'OPEN_DUE', generation: switchGeneration }, 140).activeParent, 'categories');

  state = T.reduceMenu(state, { type: 'LEAVE_PARENT', parent: 'categories', ...triangle }, 150);
  const latestCloseGeneration = state.generation;
  state = T.reduceMenu(state, { type: 'ENTER_CHILD', parent: 'categories' }, 180);
  assert.equal(state.closeDueAt, null);
  assert.equal(T.reduceMenu(state, { type: 'CLOSE_DUE', generation: latestCloseGeneration }, 370).activeParent, 'categories');
  assert.notEqual(closeGeneration, latestCloseGeneration);
});

test('menu keyboard navigation, ARIA state, redraw scroll, and cleanup work together', async () => {
  const snapshot = makeSnapshot({
    categories: [
      { name: '分类一', paperIds: ['p1'] },
      { name: '分类二', paperIds: ['p1', 'p2'] },
    ],
  });
  const plugin = makePlugin({ data: { envelope: makeEnvelope({ snapshot }), tasks: [], taskWarnings: [] } });
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.render();
  const oldMain = view.mainEl;
  oldMain.scrollTop = 143;
  const oldTrigger = domNodesByTag(view.contentEl, 'button')
    .find((button) => button.classes.includes('rla-wb-menu-toggle'));
  assert.ok(oldTrigger);
  assert.equal(oldTrigger.getAttribute('aria-haspopup'), 'menu');
  oldTrigger.click();
  const primary = view.menuPanels.get('primary');
  assert.equal(primary.getAttribute('role'), 'menu');
  assert.equal(primary.children[0].tabIndex, -1);
  assert.equal(view.menuState.open, true);
  const categoryParent = view.menuParentButtons.get('categories');
  const actionsParent = view.menuParentButtons.get('actions');
  assert.equal(categoryParent.getAttribute('aria-haspopup'), 'menu');
  primary.children[0].dispatch('keydown', { key: 'ArrowDown' });
  assert.equal(actionsParent.focused, true);
  actionsParent.dispatch('keydown', { key: 'Home' });
  assert.equal(categoryParent.focused, true);
  categoryParent.dispatch('keydown', { key: 'ArrowRight' });
  assert.equal(categoryParent.getAttribute('aria-expanded'), 'true');
  const categoryPanel = view.menuPanels.get('categories');
  assert.equal(categoryPanel.classList.contains('is-hidden'), false);
  assert.equal(categoryPanel.children.length, 2);
  categoryPanel.children[1].dispatch('keydown', { key: 'End' });
  assert.equal(categoryPanel.children[1].focused, true);
  categoryPanel.children[1].dispatch('keydown', { key: 'Escape' });
  assert.equal(view.menuState.activeParent, null);
  assert.equal(categoryParent.focused, true);
  categoryParent.dispatch('keydown', { key: 'Escape' });
  assert.equal(view.menuState.open, false);
  assert.equal(oldTrigger.focused, true);

  oldTrigger.click();
  categoryParent.dispatch('keydown', { key: 'Enter' });
  assert.equal(view.menuState.activeParent, 'categories');
  categoryPanel.children[0].dispatch('keydown', { key: 'ArrowLeft' });
  assert.equal(view.menuState.activeParent, null);
  assert.equal(categoryParent.focused, true);
  categoryParent.dispatch('keydown', { key: ' ' });
  assert.equal(view.menuState.activeParent, 'categories');
  const tabEvent = categoryParent.dispatch('keydown', { key: 'Tab' });
  assert.equal(tabEvent.defaultPrevented, undefined);
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(view.menuState.open, false);

  view.render();
  assert.equal(view.mainEl.scrollTop, 143);
  assert.equal(oldTrigger.listeners.click.length, 0);
  const nextMain = view.mainEl;
  nextMain.scrollTop = 91;
  view.routes = [{ name: 'tasks' }];
  view.render();
  assert.equal(view.mainEl.scrollTop, 0);
  const finalTrigger = domNodesByTag(view.contentEl, 'button')
    .find((button) => button.classes.includes('rla-wb-menu-toggle'));
  finalTrigger.click();
  view.menuParentButtons.get('actions').dispatch('keydown', { key: 'Tab' });
  assert.notEqual(view.menuExitTimer, null);
  await view.onClose();
  assert.equal(view.menuExitTimer, null);
  assert.equal(finalTrigger.listeners.click.length, 0);
});

test('menu keyboard focus accepts HTMLCollection-like children without array methods', async () => {
  const snapshot = makeSnapshot({
    categories: [{ name: '分类一', paperIds: ['p1'] }],
  });
  const plugin = makePlugin({ data: { envelope: makeEnvelope({ snapshot }), tasks: [], taskWarnings: [] } });
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.render();
  const trigger = domNodesByTag(view.contentEl, 'button')
    .find((button) => button.classes.includes('rla-wb-menu-toggle'));
  trigger.click();

  const parent = view.menuParentButtons.get('categories');
  const panel = view.menuPanels.get('categories');
  const items = panel.children;
  const collection = Object.create(null);
  Object.defineProperty(collection, 'length', { value: items.length, enumerable: true });
  items.forEach((item, index) => { collection[index] = item; });
  Object.defineProperty(collection, Symbol.iterator, {
    value: function* iterateCollection() {
      for (let index = 0; index < items.length; index += 1) yield items[index];
    },
  });
  assert.equal(Array.isArray(collection), false);
  assert.equal(collection.find, undefined);

  for (const key of ['ArrowRight', 'Enter', ' ']) {
    items.forEach((item) => { item.focused = false; });
    panel.children = collection;
    const event = parent.dispatch('keydown', { key });
    assert.equal(event.defaultPrevented, true);
    assert.equal(view.menuState.activeParent, 'categories');
    assert.equal(items[0].focused, true);
    panel.children = items;
  }

  await view.onClose();
});

test('menu positioning converts nonzero layer offsets and separates submenu horizontally', () => {
  const previousWindow = Object.getOwnPropertyDescriptor(globalThis, 'window');
  Object.defineProperty(globalThis, 'window', {
    configurable: true,
    writable: true,
    value: { innerWidth: 1440, innerHeight: 900 },
  });
  try {
    const view = Object.create(pluginModule.RlaWorkbenchView.prototype);
    const layer = fakeDomElement();
    layer.rect = { left: 344, top: 78, right: 1320, bottom: 880, width: 976, height: 802 };
    const trigger = fakeDomElement('button');
    trigger.rect = { left: 595.5, top: 100, right: 675.5, bottom: 140, width: 80, height: 40 };
    const root = fakeDomElement();
    root.rect = { left: 595.5, top: 148, right: 819.5, bottom: 348, width: 224, height: 200 };
    const child = fakeDomElement();
    child.rect = { left: 0, top: 0, right: 180, bottom: 120, width: 180, height: 120 };
    const parent = fakeDomElement('button');
    parent.rect = { left: 611.5, top: 188, right: 803.5, bottom: 228, width: 192, height: 40 };

    view.menuState = { open: true, activeParent: 'categories' };
    view.menuTrigger = trigger;
    view.menuLayer = layer;
    view.menuPanels = new Map([
      ['primary', root],
      ['categories', child],
    ]);
    view.menuParentButtons = new Map([['categories', parent]]);
    view.menuSides = Object.create(null);
    view.positionMenuPanels();

    const rootLeft = layer.rect.left + Number.parseFloat(root.style.left);
    const rootTop = layer.rect.top + Number.parseFloat(root.style.top);
    assert.equal(rootLeft, trigger.rect.left);
    assert.equal(rootTop, trigger.rect.bottom + 8);
    assert.equal(view.menuSides.categories, 'right');
    const childLeft = layer.rect.left + Number.parseFloat(child.style.left);
    const childRight = childLeft + child.rect.width;
    const rootRight = rootLeft + root.rect.width;
    assert.ok(childLeft >= rootRight || childRight <= rootLeft);
  } finally {
    if (previousWindow) Object.defineProperty(globalThis, 'window', previousWindow);
    else delete globalThis.window;
  }
});

test('menu positioning stacks at a 432px leaf and bounds tall panels to a short leaf', () => {
  const previousWindow = Object.getOwnPropertyDescriptor(globalThis, 'window');
  Object.defineProperty(globalThis, 'window', {
    configurable: true,
    writable: true,
    value: { innerWidth: 1440, innerHeight: 900 },
  });
  try {
    const view = Object.create(pluginModule.RlaWorkbenchView.prototype);
    const layer = fakeDomElement();
    layer.rect = { left: 400, top: 120, right: 832, bottom: 360, width: 432, height: 240 };
    const trigger = fakeDomElement('button');
    trigger.rect = { left: 590, top: 130, right: 670, bottom: 170, width: 80, height: 40 };
    const root = fakeDomElement();
    root.rect = { left: 590, top: 178, right: 814, bottom: 318, width: 224, height: 140 };
    const child = fakeDomElement();
    child.rect = { left: 0, top: 0, right: 224, bottom: 520, width: 224, height: 520 };
    const parent = fakeDomElement('button');
    parent.rect = { left: 600, top: 206, right: 790, bottom: 246, width: 190, height: 40 };

    view.menuState = { open: true, activeParent: 'categories' };
    view.menuTrigger = trigger;
    view.menuLayer = layer;
    view.menuPanels = new Map([['primary', root], ['categories', child]]);
    view.menuParentButtons = new Map([['categories', parent]]);
    view.menuSides = Object.create(null);
    view.menuStackParent = null;
    view.positionMenuPanels();

    assert.equal(layer.classList.contains('is-stacked'), true);
    assert.equal(view.menuSides.categories, 'below');
    assert.match(layer.style.paddingTop, /^\d+px$/);
    assert.equal(root.style.left, '');
    assert.equal(child.style.left, '');
    assert.equal(root.style.maxHeight, '');
    assert.equal(child.style.maxHeight, '');

    const css = fs.readFileSync(path.join(PLUGIN_DIR, 'styles.css'), 'utf8');
    assert.match(css, /\.rla-wb-menu-layer\.is-stacked\s*\{[^}]*overflow-y:\s*auto/s);
    assert.match(css, /\.rla-wb-menu-layer\.is-stacked \.rla-wb-menu-panel\s*\{[^}]*overflow:\s*visible/s);

    layer.rect = { left: 400, top: 120, right: 1300, bottom: 360, width: 900, height: 240 };
    view.positionMenuPanels();
    assert.equal(layer.classList.contains('is-stacked'), false);
    assert.equal(view.menuSides.categories, 'right');
    assert.equal(child.style.maxHeight, '224px');
    const rootRight = Number.parseFloat(root.style.left) + root.rect.width;
    assert.ok(Number.parseFloat(child.style.left) >= rootRight + 8);
  } finally {
    if (previousWindow) Object.defineProperty(globalThis, 'window', previousWindow);
    else delete globalThis.window;
  }
});

test('narrow-leaf styles query the outer view and keep dashboard text wrap-ready', () => {
  const css = fs.readFileSync(path.join(PLUGIN_DIR, 'styles.css'), 'utf8');
  const outerQuery = css.match(/@container rla-view \(max-width: 760px\)([\s\S]*?)@container rla-content/);
  assert.ok(outerQuery);
  assert.match(outerQuery[0], /\.rla-wb-main\s*\{/);

  const contentQuery = css.match(/@container rla-content \(max-width: 760px\)\s*\{([^}]*)\}/);
  assert.ok(contentQuery);
  assert.doesNotMatch(contentQuery[1], /\.rla-wb-main\s*\{/);
  assert.match(css, /@container rla-view \(max-width: 480px\)[\s\S]*?\.rla-wb-summary-grid\s*\{\s*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/);
  assert.match(css, /@container rla-view \(max-width: 480px\)[\s\S]*?\.rla-wb-intake-plan-actions,[\s\S]*?grid-template-columns:\s*minmax\(0,\s*1fr\)/);
  assert.match(css, /\.rla-wb-intake-plan-actions\s*>\s*\.rla-wb-button,[\s\S]*?width:\s*100%;[\s\S]*?white-space:\s*normal;/);
  assert.match(css, /@container rla-view \(max-width: 340px\)[\s\S]*?\.rla-wb-summary-grid\s*\{\s*grid-template-columns:\s*minmax\(0,\s*1fr\)/);
  assert.match(css, /@container rla-view \(max-width: 480px\)[\s\S]*?\.rla-wb-table-wrap\s*\{\s*overflow: visible;/);
  assert.match(css, /\.rla-wb-table tbody td:first-child\s*\{[^}]*grid-column: 1 \/ -1;/s);
  assert.match(css, /\.rla-wb-table tbody td:first-child::before\s*\{[^}]*display: none;/s);
  assert.match(css, /\.rla-wb-table tbody td\s*\{[^}]*width: auto;[^}]*max-width: 100%;/s);
  assert.match(css, /\.rla-wb-table tbody td > \.rla-wb-badge\s*\{\s*justify-self: start;/);
  assert.match(css, /\.rla-wb-title-cell \.rla-wb-title-button\s*\{[^}]*width: 100%;[^}]*white-space: normal;/s);
  assert.match(css, /\.rla-wb-paper-table th:nth-child\(1\)\s*\{\s*width: 32%;/);
  assert.doesNotMatch(css, /\.rla-wb-paper-table td:nth-child\(\d\)\s*\{[^}]*width:/s);
  assert.match(css, /\.rla-wb-reading-control\s*\{[^}]*justify-content: flex-end;/s);
  assert.match(css, /\.rla-wb-reading-control\s*\{[^}]*justify-content: flex-start;/s);
  assert.match(css, /\.workspace-leaf-content \.view-content\.rla-wb-view,\s*\.view-content\.rla-wb-view\s*\{[^}]*overflow: hidden !important;[^}]*padding: 0 !important;/s);
  assert.match(css, /\.rla-wb-notice-wrap\s*\{\s*min-width: 0;\s*padding: 12px 20px 0;/);
  assert.match(css, /\.rla-wb-notice-wrap\s*\{\s*padding-right: 16px;\s*padding-left: 16px;/);
  assert.match(css, /\.rla-wb-meta,[\s\S]*?\.rla-wb-stat-label,[\s\S]*?\.rla-wb-stat-hint,[\s\S]*?\.rla-wb-diff-before-path\s*\{[^}]*overflow-wrap:\s*anywhere;/);
});

test('secondary controls wait for intent while offline recovery stays visible', async () => {
  const onlinePlugin = makePlugin();
  const onlineView = new pluginModule.RlaWorkbenchView({}, onlinePlugin);
  onlineView.routes = [{ name: 'paper', paperId: 'p1' }];
  onlineView.render();
  const onlineButtons = domNodesByTag(onlineView.contentEl, 'button');
  for (const label of ['刷新数据', '刷新来源', '断开', '新建人工审计任务', '新建自动审计任务']) {
    const button = onlineButtons.find((item) => item.text === label);
    assert.ok(button, label);
    assert.ok(button.classList.contains('rla-wb-intent-action'), label);
  }
  onlineView.routes = [{ name: 'tasks' }];
  onlineView.render();
  const taskCenterButtons = domNodesByTag(onlineView.contentEl, 'button');
  for (const label of ['文献', '任务中心', '菜单', '新建生成发布任务', '查看']) {
    const button = taskCenterButtons.find((item) => item.text === label);
    assert.ok(button, label);
    assert.equal(button.classList.contains('rla-wb-intent-action'), false, label);
  }
  await onlineView.onClose();

  const offlinePlugin = makePlugin({ state: 'offline' });
  const offlineView = new pluginModule.RlaWorkbenchView({}, offlinePlugin);
  offlineView.render();
  const retry = domNodesByTag(offlineView.contentEl, 'button')
    .find((button) => button.text === '重试连接');
  assert.ok(retry);
  assert.equal(retry.classList.contains('rla-wb-intent-action'), false);
  await offlineView.onClose();
});

test('paper head, DOI, reading control, and files stay distinct and visible', async () => {
  const paper = makePaper({
    title: '独立保留的页首标题',
    year: '2025',
    type: 'journalArticle',
    doi: '10.1234/example',
  });
  const snapshot = makeSnapshot({ papers: [paper], counts: { papers: 1, notes: 1, attachments: 1 } });
  const task = makeTask({ kind: 'paper_audit', paperId: 'p1', status: 'needs_review' });
  const plugin = makePlugin({
    data: { envelope: makeEnvelope({ snapshot }), tasks: [task], taskWarnings: [] },
  });
  const view = new pluginModule.RlaWorkbenchView({}, plugin);

  view.render();
  const tableSummary = domNodesByClass(view.contentEl, 'rla-wb-task-summary')
    .find((node) => node.text.startsWith('1 项'));
  assert.ok(tableSummary);
  assert.equal(tableSummary.text, '1 项 · 待人工核验');
  const tableAction = domNodesByTag(view.contentEl, 'button').find((button) => button.text === '查看');
  assert.ok(tableAction);
  assert.equal(tableAction.classList.contains('rla-wb-intent-action'), true);
  assert.equal(domTextNodes(view.contentEl).includes('服务计数 1'), false);

  view.routes = [{ name: 'paper', paperId: 'p1' }];
  view.render();
  const heading = domNodesByTag(view.contentEl, 'h2').find((node) => node.text === paper.title);
  assert.ok(heading);
  assert.equal(domTextNodes(view.contentEl).filter((value) => value === paper.title).length, 1);
  assert.equal(heading.parent.classList.contains('rla-wb-paper-heading'), true);
  const paperHead = domNodesByClass(view.contentEl, 'rla-wb-paper-head-card')[0];
  assert.ok(paperHead);
  assert.ok(domTextNodes(paperHead).includes('2025'));
  assert.ok(domTextNodes(paperHead).some((value) => value.includes('RLA 合成作者')));
  const doiLink = domNodesByClass(view.contentEl, 'rla-wb-paper-doi')[0];
  assert.ok(doiLink);
  assert.equal(doiLink.attrs.href, 'https://doi.org/10.1234/example');
  assert.equal(doiLink.attrs.rel, 'noopener noreferrer');
  const segments = domNodesByClass(view.contentEl, 'rla-wb-reading-segments')[0];
  assert.ok(segments);
  assert.equal(domTextNodes(segments).filter((value) => value === '未确认').length, 1);
  assert.equal(domNodesByClass(paperHead, 'rla-wb-badge').some((badge) => badge.text === '未确认'), false);

  const paperSections = domNodesByTag(view.contentEl, 'h3').map((node) => node.text);
  assert.ok(paperSections.indexOf('附件') < paperSections.indexOf('手写笔记'));
  assert.ok(paperSections.indexOf('手写笔记') < paperSections.indexOf('Agent 任务'));
  assert.ok(paperSections.indexOf('Agent 任务') < paperSections.indexOf('书目信息'));
  const fileRows = domNodesByClass(view.contentEl, 'rla-wb-file-row');
  assert.equal(fileRows.length, 2);
  assert.ok(domTextNodes(fileRows[0]).includes('Assets/p1.pdf'));
  assert.ok(domTextNodes(fileRows[1]).includes('Handwritten/p1.md'));
  const bibliography = domNodesByTag(view.contentEl, 'h3').find((node) => node.text === '书目信息');
  assert.ok(bibliography);
  const bibliographyBody = bibliography.parent.parent.children.find((node) => node.classes.includes('rla-wb-card-body'));
  assert.ok(bibliographyBody);
  assert.equal(domNodesByClass(bibliographyBody, 'rla-wb-kv-label').some((node) => node.text === '标题'), false);
  assert.equal(domNodesByClass(bibliographyBody, 'rla-wb-kv-label').some((node) => ['作者', '年份', 'DOI', '分类'].includes(node.text)), false);
  const detailSummary = domNodesByClass(view.contentEl, 'rla-wb-task-summary')
    .find((node) => node.text.startsWith('论文审计'));
  assert.ok(detailSummary);
  assert.equal(detailSummary.text, `${T.kindLabel(task.kind)} · ${T.taskStatusLabel(task.status)}`);
  assert.equal(detailSummary.classList.contains('rla-wb-intent-action'), false);
  const detailAction = domNodesByTag(view.contentEl, 'button').find((button) => button.text === '查看');
  assert.ok(detailAction);
  assert.equal(detailAction.classList.contains('rla-wb-intent-action'), true);
  await view.onClose();
});

test('task-center primary action shares its heading row and matching service counts stay quiet', async () => {
  const plugin = makePlugin();
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.routes = [{ name: 'tasks' }];
  view.render();

  const headingRow = domNodesByClass(view.contentEl, 'rla-wb-task-center-heading')[0];
  assert.ok(headingRow);
  assert.equal(headingRow.children.some((node) => node.tag === 'h2' && node.text === '任务中心'), true);
  const primary = headingRow.children.find((node) => node.tag === 'button' && node.text === '新建生成发布任务');
  assert.ok(primary);
  assert.equal(primary.classList.contains('rla-wb-intent-action'), false);
  assert.equal(domNodesByTag(view.contentEl, 'h3').some((node) => node.text === '新建任务'), false);

  view.routes = [{ name: 'dashboard' }];
  view.render();
  assert.equal(domTextNodes(view.contentEl).includes('服务计数 1'), false);
  plugin.data.envelope.snapshot.counts.papers = 2;
  view.render();
  assert.equal(domTextNodes(view.contentEl).includes('服务计数 2'), true);
  await view.onClose();
});

test('successful connection is represented by the connected status without a duplicate banner', async () => {
  const plugin = makePlugin();
  plugin.connect = async () => {
    plugin.state = 'online';
  };
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  view.draftToken = TOKEN;
  await view.handleConnect();
  assert.equal(view.notice, null);
  assert.equal(domNodesByClass(view.contentEl, 'rla-wb-badge').some((node) => node.text === '已连接'), true);
  assert.equal(domNodesByClass(view.contentEl, 'rla-wb-banner').some((node) => node.classes.includes('is-success')), false);
  await view.onClose();
});

test('intent-only hover, focus, and scroll events never call business actions', () => {
  const plugin = makePlugin();
  let requests = 0;
  plugin.readAll = () => { requests += 1; };
  plugin.refreshTasks = () => { requests += 1; };
  const view = new pluginModule.RlaWorkbenchView({}, plugin);
  const main = fakeDomElement();
  main.rect = { left: 0, top: 0, right: 400, bottom: 200, width: 400, height: 200 };
  const region = T.createIntentRegion(main);
  region.rect = { left: 0, top: 80, right: 300, bottom: 120, width: 300, height: 40 };
  T.createButton(region, '刷新数据', () => plugin.readAll(), { intent: true });
  assert.equal(region.classList.contains('is-intent-active'), false);
  view.setupIntentObservers(main);
  region.dispatch('pointerenter');
  region.dispatch('focusin');
  region.dispatch('pointerdown');
  region.dispatch('pointerup');
  main.dispatch('scroll');
  assert.equal(region.classList.contains('is-intent-active'), true);
  assert.equal(requests, 0);
  view.cleanupIntentObservers();
  assert.equal(region.classList.contains('is-intent-active'), false);
  assert.equal(requests, 0);
});
