// DOM tests for Wave 5 experiment workbench modal, multi-algorithm tabs,
// 2-column localized parameter grid, and proactive "新建实验" entry.
const test = require('node:test');
const assert = require('node:assert/strict');
const { mkdirSync, mkdtempSync, rmSync } = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'http://localhost/',
  pretendToBeVisual: true,
});

for (const name of [
  'window',
  'document',
  'location',
  'history',
  'HTMLElement',
  'SVGElement',
  'Node',
  'localStorage',
  'sessionStorage',
  'Event',
  'MouseEvent',
  'KeyboardEvent',
  'CustomEvent',
  'getComputedStyle',
  'MutationObserver',
  'ResizeObserver',
]) {
  if (dom.window[name]) global[name] = dom.window[name];
}
if (!global.ResizeObserver) {
  global.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}
if (!global.matchMedia) {
  global.matchMedia = () => ({
    matches: false,
    media: '',
    onchange: null,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {
      return false;
    },
  });
}
if (!global.EventSource) {
  global.EventSource = class {
    constructor() {}
    addEventListener() {}
    removeEventListener() {}
    close() {}
  };
}
global.innerWidth = 1440;
dom.window.innerWidth = 1440;
global.requestAnimationFrame = (cb) => setTimeout(cb, 0);
global.cancelAnimationFrame = clearTimeout;
if (!global.HTMLElement.prototype.scrollIntoView) {
  global.HTMLElement.prototype.scrollIntoView = () => {};
}

const React = require('react');
const {
  render,
  screen,
  fireEvent,
  waitFor,
  within,
  cleanup,
} = require('@testing-library/react');

const cache = path.join(__dirname, '../.cache/tests');
mkdirSync(cache, { recursive: true });
const temp = mkdtempSync(path.join(cache, 'exp-workbench-'));

test.after(() => {
  rmSync(temp, { recursive: true, force: true });
  dom.window.close();
});

try {
  require('esbuild').buildSync({
    entryPoints: {
      workflow: path.join(__dirname, '../src/features/WorkflowPanel.tsx'),
      composer: path.join(__dirname, '../src/features/Composer.tsx'),
      app: path.join(__dirname, '../src/App.tsx'),
    },
    outdir: temp,
    outExtension: { '.js': '.cjs' },
    bundle: true,
    platform: 'node',
    format: 'cjs',
    jsx: 'automatic',
    external: ['react', 'react-dom', 'react/jsx-runtime'],
    loader: { '.css': 'empty' },
  });
} catch (error) {
  rmSync(temp, { recursive: true, force: true });
  throw error;
}

const WorkflowPanel = require(path.join(temp, 'workflow.cjs')).default;
const Composer = require(path.join(temp, 'composer.cjs')).default;
const App = require(path.join(temp, 'app.cjs')).default;

const jsonResponse = (body, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });

function makeController(overrides = {}) {
  return {
    drafts: [],
    flows: [],
    numerics: {},
    assets: [],
    catalog: [],
    environment: { environment_id: 'local', display_name: '本地 GPU 环境' },
    loading: false,
    stale: false,
    error: '',
    catalogError: '',
    refresh: async () => {},
    refreshCapabilities: async () => {},
    upsertDraft() {},
    upsertFlow() {},
    ...overrides,
  };
}

test.afterEach(() => {
  cleanup();
  localStorage.clear();
  sessionStorage.clear();
  window.location.hash = '';
});

test('compact summary anchor card stays quiet until "配置实验" opens the centered role=dialog modal, and Escape / backdrop close it', async () => {
  global.fetch = async () =>
    jsonResponse({
      config_schema: {
        properties: {
          reg_strength: { type: 'number', default: 0.01, exclusiveMinimum: 0 },
        },
      },
      default_parameters: { reg_strength: 0.01 },
    });

  const draft = {
    id: 'draft-ct-anchor',
    revision: 1,
    project_id: 'p1',
    library_id: 'ct',
    dataset: { kind: 'ct_case', asset_id: 'ct-1' },
    observation: { strategy: 'existing', domain: 'line_integral' },
    methods: [
      {
        algorithm_id: 'tv_fista',
        variant: 'parallel_2d',
        parameters: { reg_strength: 0.005 },
        run_controls: { max_iterations: 100 },
      },
    ],
    seeds: [0],
    metric: 'image.rmse',
    data_range: 1,
    per_run_seconds: 60,
    preparation_seconds: 30,
    total_seconds: 120,
  };

  const controller = makeController({
    assets: [{ id: 'ct-1', library_id: 'ct', kind: 'ct_case', name: 'Sparse-60 Views' }],
    catalog: [
      { library_id: 'ct', algorithm_id: 'tv_fista', variant: 'parallel_2d', task_types: ['reconstruction'] },
      { library_id: 'ct', algorithm_id: 'fbp', variant: 'parallel_2d', task_types: ['reconstruction'] },
    ],
  });

  const { container } = render(
    React.createElement(WorkflowPanel, {
      draft,
      flows: [],
      controller,
      persona: 'researcher',
      autoEdit: false,
      onSetup() {},
      onResult() {},
      onDraft() {},
    }),
  );

  // Initially only the compact summary anchor card renders; modal is closed.
  assert.equal(screen.queryByRole('dialog'), null);
  assert.ok(screen.getByText('CT'));
  assert.ok(screen.getByText(/Sparse-60 Views · 线积分投影/));
  assert.ok(screen.getByText('TV-FISTA'));
  assert.ok(screen.getByText(/K_max = 100 · λ = 0.005 · 评价 RMSE/));
  assert.ok(screen.getByRole('button', { name: /直接运行/ }));

  // Clicking "配置实验" opens the centered ~880px dialog.
  fireEvent.click(screen.getByRole('button', { name: /配置实验/ }));
  const dialog = screen.getByRole('dialog', { name: 'CT 实验配置' });
  assert.equal(dialog.getAttribute('aria-modal'), 'true');
  assert.ok(within(dialog).getByRole('button', { name: '保存草稿' }));
  assert.ok(within(dialog).getByRole('button', { name: /检查并运行/ }));
  await waitFor(() => assert.ok(!screen.queryByText('读取原生参数…')));

  // Pressing Escape closes the dialog cleanly.
  fireEvent.keyDown(document, { key: 'Escape' });
  assert.equal(screen.queryByRole('dialog'), null);

  // Re-open and verify backdrop click closes the dialog.
  fireEvent.click(screen.getByRole('button', { name: /配置实验/ }));
  assert.ok(screen.getByRole('dialog'));
  const backdrop = container.querySelector('.experiment-modal-backdrop');
  assert.ok(backdrop);
  fireEvent.mouseDown(backdrop);
  assert.equal(screen.queryByRole('dialog'), null);
});

test('running/completed anchor card routes to right-rail progress, modal config adjustment, and study result', () => {
  const openedRail = [];
  const openedStudies = [];
  global.fetch = async () =>
    jsonResponse({ config_schema: { properties: {} }, default_parameters: {} });

  const draft = {
    id: 'draft-done-anchor',
    revision: 2,
    project_id: 'p1',
    library_id: 'usct',
    dataset: { kind: 'synthetic', shape: [32, 32], transducers: 16 },
    observation: { strategy: 'surrogate_tof', domain: 'features' },
    methods: [
      { algorithm_id: 'bent_ray_gn', variant: 'eikonal_gn', parameters: {}, run_controls: { max_iterations: 20 } },
    ],
    seeds: [0],
    metric: 'image.rmse',
    data_range: 100,
    per_run_seconds: 60,
    preparation_seconds: 30,
    total_seconds: 120,
  };
  const flow = {
    id: 'flow-done-anchor',
    draft_id: 'draft-done-anchor',
    draft_revision: 2,
    status: 'completed',
    study_ids: ['study-usct-1'],
    report: { reference_metrics_count: 1, total_count: 1, results: [{}] },
    nodes: {},
  };

  render(
    React.createElement(WorkflowPanel, {
      draft,
      flows: [flow],
      controller: makeController(),
      persona: 'researcher',
      autoEdit: false,
      onSetup() {},
      onResult: (id) => openedStudies.push(id),
      onDraft() {},
      onOpenRail: (id) => openedRail.push(id),
    }),
  );

  fireEvent.click(screen.getByRole('button', { name: /查看进度/ }));
  assert.deepEqual(openedRail, ['draft-done-anchor']);

  fireEvent.click(screen.getByRole('button', { name: /查看结果/ }));
  assert.deepEqual(openedStudies, ['study-usct-1']);

  fireEvent.click(screen.getByRole('button', { name: /调整配置/ }));
  assert.ok(screen.getByRole('dialog', { name: 'USCT 实验配置' }));
});

test('multi-algorithm tab bar adds, switches, configures via AlgorithmPicker, and removes comparator algorithms', async () => {
  global.fetch = async () =>
    jsonResponse({
      config_schema: {
        properties: {
          reg_strength: { type: 'number', default: 0.01, exclusiveMinimum: 0 },
        },
      },
      default_parameters: { reg_strength: 0.01 },
    });

  const draft = {
    id: 'draft-ct-tabs',
    revision: 1,
    project_id: 'p1',
    library_id: 'ct',
    dataset: { kind: 'ct_case', asset_id: 'ct-1' },
    observation: { strategy: 'existing', domain: 'line_integral' },
    methods: [
      {
        algorithm_id: 'tv_fista',
        variant: 'parallel_2d',
        parameters: {},
        run_controls: { max_iterations: 80 },
      },
    ],
    seeds: [0],
    metric: 'image.rmse',
    data_range: 1,
    per_run_seconds: 60,
    preparation_seconds: 30,
    total_seconds: 120,
  };

  const controller = makeController({
    assets: [{ id: 'ct-1', library_id: 'ct', kind: 'ct_case', name: 'CT Case' }],
    catalog: [
      { library_id: 'ct', algorithm_id: 'tv_fista', variant: 'parallel_2d', task_types: ['reconstruction'], supported_devices: ['cpu', 'cuda'] },
      { library_id: 'ct', algorithm_id: 'tv_fista', variant: 'fan_2d', task_types: ['reconstruction'], supported_devices: ['cpu', 'cuda'] },
      { library_id: 'ct', algorithm_id: 'fbp', variant: 'parallel_2d', task_types: ['reconstruction'], supported_devices: ['cpu'] },
      { library_id: 'ct', algorithm_id: 'cgls', variant: 'parallel_2d', task_types: ['reconstruction'], supported_devices: ['cpu'] },
    ],
  });

  render(
    React.createElement(WorkflowPanel, {
      draft,
      flows: [],
      controller,
      persona: 'researcher',
      autoEdit: true,
      onSetup() {},
      onResult() {},
      onDraft() {},
    }),
  );

  const tablist = screen.getByRole('tablist', { name: '重建算法列表' });
  assert.equal(within(tablist).getAllByRole('tab').length, 1);

  // Add comparator algorithm directly from the prominent tab bar button.
  fireEvent.click(within(tablist).getByRole('button', { name: /添加对照算法/ }));
  const tabs = within(tablist).getAllByRole('tab');
  assert.equal(tabs.length, 2);
  assert.equal(tabs[1].getAttribute('aria-selected'), 'true');
  assert.match(tabs[1].textContent, /FBP/);

  // Switch algorithm 2 to CGLS via AlgorithmPicker combobox.
  fireEvent.click(screen.getByRole('combobox', { name: '重建算法 2' }));
  fireEvent.click(screen.getByRole('option', { name: /CGLS/ }));
  await waitFor(() => assert.match(within(tablist).getAllByRole('tab')[1].textContent, /CGLS/));

  // Switch back to Tab 1 (TV-FISTA) and toggle geometry variant via segmented switcher.
  fireEvent.click(within(tablist).getAllByRole('tab')[0]);
  assert.equal(within(tablist).getAllByRole('tab')[0].getAttribute('aria-selected'), 'true');
  const fanBtn = screen.getByRole('button', { name: '扇束 2D' });
  fireEvent.click(fanBtn);
  assert.equal(screen.getByRole('button', { name: '扇束 2D' }).getAttribute('aria-pressed'), 'true');

  // Remove algorithm 2 and confirm only Tab 1 remains selected.
  fireEvent.click(screen.getByRole('button', { name: '移除算法 2' }));
  const remainingTabs = within(tablist).getAllByRole('tab');
  assert.equal(remainingTabs.length, 1);
  assert.equal(remainingTabs[0].getAttribute('aria-selected'), 'true');
});

test('2-column parameter grid localizes MRI/Deconvolution keys in Simplified Chinese, flags modified values with one-click reset, and folds advanced keys into Disclosure', async () => {
  global.fetch = async () =>
    jsonResponse({
      detail_available: true,
      catalog_status: 'ready',
      config_schema: {
        properties: {
          reg_weight: { type: 'number', default: 0.01, exclusiveMinimum: 0 },
          tolerance: { type: 'number', default: 0.0001, exclusiveMinimum: 0, description: '原始可行性容差' },
          kernel_shape: { type: 'array', items: { type: 'integer', minimum: 1 }, minItems: 2, maxItems: 2, default: [9, 9] },
          weight_source: { type: 'string', enum: ['none', 'configured'], default: 'none' },
          nonnegative: { type: 'boolean', default: true },
          power_iterations: { type: 'integer', default: 20, minimum: 1 },
          cg_tolerance: { type: 'number', default: 1e-5, exclusiveMinimum: 0 },
          custom_internal_flag: { type: 'number', default: 0.5, x_advanced: true },
        },
      },
      default_parameters: {
        reg_weight: 0.01,
        tolerance: 0.0001,
        kernel_shape: [9, 9],
        weight_source: 'none',
        nonnegative: true,
        power_iterations: 20,
        cg_tolerance: 1e-5,
        custom_internal_flag: 0.5,
      },
    });

  const draft = {
    id: 'draft-deconv-params',
    revision: 1,
    project_id: 'p1',
    library_id: 'deconvolution',
    dataset: { kind: 'deconvolution_case', asset_id: 'd1' },
    observation: { strategy: 'existing', domain: 'image' },
    methods: [
      {
        algorithm_id: 'tv_admm',
        variant: 'periodic',
        parameters: {},
        run_controls: { max_iterations: 50 },
      },
    ],
    seeds: [0],
    metric: 'image.rmse',
    data_range: 1,
    evaluation_mode: 'real',
    per_run_seconds: 30,
    preparation_seconds: 30,
    total_seconds: 60,
  };

  const controller = makeController({
    assets: [{ id: 'd1', library_id: 'deconvolution', kind: 'deconvolution_case', name: 'Deconv Task' }],
    catalog: [
      { library_id: 'deconvolution', algorithm_id: 'tv_admm', variant: 'periodic', task_types: ['reconstruction'] },
    ],
  });

  const { container } = render(
    React.createElement(WorkflowPanel, {
      draft,
      flows: [],
      controller,
      persona: 'researcher',
      autoEdit: true,
      onSetup() {},
      onResult() {},
      onDraft() {},
    }),
  );

  // Wait for native parameters to load into the 2-column grid.
  await screen.findByText('正则化权重');
  assert.ok(container.querySelector('.experiment-param-grid'));
  assert.ok(screen.getByText('原始可行性容差'));
  assert.ok(screen.getByText('PSF 卷积核尺寸'));
  assert.ok(screen.getByText('统计权重来源')); // Simplified Chinese typo fix verified
  assert.equal(screen.queryByText('統計权重来源'), null);
  assert.ok(screen.getByText('非负约束'));
  assert.equal(screen.queryByText('reg_weight'), null);
  assert.equal(screen.queryByText('kernel_shape'), null);

  // Low-frequency / x_advanced parameters are folded into Wave 1 Disclosure "高级参数 (3)".
  const advTrigger = screen.getByRole('button', { name: '高级参数 (3)' });
  assert.equal(advTrigger.getAttribute('aria-expanded'), 'false');
  const advPanel = document.getElementById(advTrigger.getAttribute('aria-controls'));
  assert.equal(advPanel.getAttribute('data-state'), 'closed');
  fireEvent.click(advTrigger);
  assert.equal(advTrigger.getAttribute('aria-expanded'), 'true');
  assert.equal(advPanel.getAttribute('data-state'), 'open');
  assert.ok(within(advPanel).getByText('算子范数幂迭代步数'));
  assert.ok(within(advPanel).getByText('内层 CG 收敛容差'));
  assert.ok(within(advPanel).getByText('custom_internal_flag'));

  // Editing a core parameter displays the "已修改" badge and one-click "恢复默认" button.
  const regInput = container.querySelector('input[name="methods.0.parameters.reg_weight"]');
  assert.ok(regInput);
  assert.equal(regInput.value, '0.01');
  assert.equal(screen.queryByText('已修改'), null);

  fireEvent.change(regInput, { target: { value: '0.05' } });
  assert.ok(screen.getByText('已修改'));
  const resetBtn = screen.getByRole('button', { name: /恢复默认 正则化权重/ });
  fireEvent.click(resetBtn);
  assert.equal(screen.queryByText('已修改'), null);
  assert.equal(container.querySelector('input[name="methods.0.parameters.reg_weight"]').value, '0.01');
});

test('Composer "新建实验" menu offers all 4 modalities and App creates a draft via POST /api/workflow-drafts and opens the config modal', async () => {
  const createdCalls = [];
  const snapshot = {
    cursor: 1,
    live_cursor: 0,
    metadata: {
      id: 'sess-new-exp',
      project_id: 'proj-1',
      title: 'MRI 测试会话',
      settings: {
        permission_mode: 'ask_me',
        persona_id: 'researcher',
        working_window_tokens: 131072,
      },
    },
    project: { id: 'proj-1', name: '反问题项目', executor_id: 'local', root_uri: '/tmp/p' },
    turns: [],
    messages: [],
    intents: [],
    approvals: [],
    events: [],
    submissions: [],
    capabilities: { vision: true, model_alias: 'test-model', reasoning_modes: ['default'] },
    window: { current_input_tokens: 100, input_limit: 131072, output_reserve: 4096 },
    budget: { requests: 0, spent_tokens: 0, cost: 0 },
    inspector: { counts: { actions: 0, files: 0, commands: 0 }, changes: [], commands: [] },
  };

  global.fetch = async (url, options = {}) => {
    const method = options.method || 'GET';
    const body = options.body ? JSON.parse(options.body) : undefined;
    if (url === '/api/projects') return jsonResponse([snapshot.project]);
    if (url.startsWith('/api/projects/proj-1/sessions')) return jsonResponse([snapshot.metadata]);
    if (url === '/api/sessions/sess-new-exp') return jsonResponse(snapshot);
    if (url === '/api/sessions/sess-new-exp/attachments') return jsonResponse([]);
    if (url === '/api/model-capabilities') return jsonResponse({ profiles: [], executors: ['local'] });
    if (url === '/api/system') return jsonResponse({ api_configured: true, api_enabled: true });
    if (url === '/api/onboarding') return jsonResponse({ status: 'completed' });
    if (url === '/api/preferences/persona') return jsonResponse({ persona_id: 'researcher' });
    if (url.startsWith('/api/workflows')) return jsonResponse([]);
    if (url === '/api/catalog/algorithms') {
      return jsonResponse({
        algorithms: [
          { library_id: 'mri', algorithm_id: 'cg_sense', variant: 'cartesian', task_types: ['reconstruction'] },
          { library_id: 'usct', algorithm_id: 'straight_cgls', variant: 'cgls', task_types: ['reconstruction'] },
        ],
      });
    }
    if (url.startsWith('/api/catalog/algorithms?')) {
      return jsonResponse({ config_schema: { properties: {} }, default_parameters: {} });
    }
    if (url.startsWith('/api/catalog/datasets')) {
      return jsonResponse({
        datasets: [
          { id: 'asset-mri-1', library_id: 'mri', kind: 'mri_case', name: 'Knee k-space', visibility: 'local_sensitive' },
        ],
      });
    }
    if (url.startsWith('/api/environments')) {
      return jsonResponse({ current: { environment_id: 'local', display_name: '本地环境' } });
    }
    if (url.startsWith('/api/workflow-drafts') && method === 'GET') {
      return jsonResponse([]);
    }
    if (url === '/api/workflow-drafts' && method === 'POST') {
      createdCalls.push(body);
      const isMri = body.library_id === 'mri';
      return jsonResponse({
        id: `draft-created-${createdCalls.length}`,
        revision: 1,
        session_id: body.session_id,
        project_id: 'proj-1',
        library_id: body.library_id,
        objective: body.objective,
        dataset: isMri
          ? { kind: 'mri_case', asset_id: body.dataset?.asset_id ?? null }
          : { kind: 'synthetic', shape: [32, 32], transducers: 16 },
        observation: isMri
          ? { strategy: 'existing', domain: 'kspace' }
          : { strategy: 'surrogate_tof', domain: 'features' },
        methods: [
          isMri
            ? { algorithm_id: 'cg_sense', variant: 'cartesian', parameters: {}, run_controls: { max_iterations: 20 } }
            : { algorithm_id: 'straight_cgls', variant: 'cgls', parameters: {}, run_controls: { max_iterations: 20 } },
        ],
        seeds: [0],
        metric: 'image.rmse',
        data_range: 1,
        evaluation_mode: isMri ? 'magnitude' : 'real',
        per_run_seconds: 60,
        preparation_seconds: 30,
        total_seconds: 120,
      });
    }
    return jsonResponse({});
  };

  localStorage.setItem('cira.session', 'sess-new-exp');
  render(React.createElement(App));

  // Wait for Composer "新建实验" button to appear and datasets to finish loading.
  const newExpBtn = await screen.findByRole('button', { name: /新建实验/ });
  await waitFor(() => assert.ok(document.querySelector('.app-shell')?.getAttribute('data-ready') === 'true'));
  fireEvent.click(newExpBtn);

  const menu = screen.getByRole('menu', { name: '新建实验模态' });
  const items = within(menu).getAllByRole('menuitem');
  assert.equal(items.length, 6);
  assert.ok(within(menu).getByRole('menuitem', { name: /电阻抗层析/ }));
  assert.ok(within(menu).getByRole('menuitem', { name: /首达走时层析/ }));
  assert.ok(within(menu).getByRole('menuitem', { name: /CT 重建/ }));
  assert.ok(within(menu).getByRole('menuitem', { name: /MRI 重建/ }));
  assert.ok(within(menu).getByRole('menuitem', { name: /图像反卷积/ }));
  assert.ok(within(menu).getByRole('menuitem', { name: /超声 CT \(USCT\)/ }));

  // Trigger MRI creation -> POST /api/workflow-drafts with matched mri_case asset_id & opens dialog.
  fireEvent.click(within(menu).getByRole('menuitem', { name: /MRI 重建/ }));
  await waitFor(() => assert.equal(createdCalls.length, 1));
  assert.equal(createdCalls[0].library_id, 'mri');
  assert.equal(createdCalls[0].session_id, 'sess-new-exp');
  assert.deepEqual(createdCalls[0].dataset, { asset_id: 'asset-mri-1' });

  const dialog = await screen.findByRole('dialog', { name: 'MRI 实验配置' });
  assert.ok(dialog);
  fireEvent.keyDown(document, { key: 'Escape' });
  await waitFor(() => assert.ok(!screen.queryByRole('dialog')));

  // Trigger USCT creation -> POST /api/workflow-drafts without forcing a dataset asset.
  fireEvent.click(screen.getByRole('button', { name: /新建实验/ }));
  fireEvent.click(screen.getByRole('menuitem', { name: /超声 CT \(USCT\)/ }));
  await waitFor(() => assert.equal(createdCalls.length, 2));
  assert.equal(createdCalls[1].library_id, 'usct');
  assert.equal(createdCalls[1].dataset, undefined);
  await screen.findByRole('dialog', { name: 'USCT 实验配置' });
});

test('Composer standalone "新建实验" menu supports Escape dismissal and calls onCreateExperiment', async () => {
  const picked = [];
  global.fetch = async () => jsonResponse([]);
  const snapshot = {
    metadata: { id: 's-standalone', settings: { permission_mode: 'ask_me' } },
    session: null,
    turns: [],
    approvals: [],
    capabilities: { vision: true },
    window: { input_limit: 10000 },
    budget: {},
    context: null,
  };
  render(
    React.createElement(Composer, {
      snapshot,
      profiles: [],
      apiConfigured: true,
      onError() {},
      refresh: async () => {},
      openDetail() {},
      onSent() {},
      onCreateExperiment: (lib) => picked.push(lib),
    }),
  );

  const trigger = screen.getByRole('button', { name: /新建实验/ });
  fireEvent.click(trigger);
  assert.ok(screen.getByRole('menu', { name: '新建实验模态' }));
  fireEvent.keyDown(document, { key: 'Escape' });
  assert.equal(screen.queryByRole('menu', { name: '新建实验模态' }), null);

  fireEvent.click(trigger);
  fireEvent.click(screen.getByRole('menuitem', { name: /图像反卷积/ }));
  assert.deepEqual(picked, ['deconvolution']);
});
