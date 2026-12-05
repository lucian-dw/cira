// DOM regression tests for the refactored 2-tab Right Sidebar and minimalist 「实验」 dashboard.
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
const temp = mkdtempSync(path.join(cache, 'exp-rail-'));

test.after(() => {
  rmSync(temp, { recursive: true, force: true });
  dom.window.close();
});

try {
  require('esbuild').buildSync({
    entryPoints: {
      app: path.join(__dirname, '../src/App.tsx'),
      runcard: path.join(__dirname, '../src/features/workflows/RunCard.tsx'),
      workflowpanel: path.join(__dirname, '../src/features/WorkflowPanel.tsx'),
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

const App = require(path.join(temp, 'app.cjs')).default;
const RunCardMod = require(path.join(temp, 'runcard.cjs'));
const RunCard = RunCardMod.default;
const { WorkflowRail } = require(path.join(temp, 'workflowpanel.cjs'));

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
    environment: { display_name: '本地 GPU 环境' },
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
});

test('RunCard active state renders compact 7-segment progress bar (collapsed by default), live NumericalProgress, and inline non-blocking stop confirm with zero details', async () => {
  let confirmCalled = false;
  global.window.confirm = () => {
    confirmCalled = true;
    return true;
  };

  const calls = [];
  let upserted = null;
  let editClicked = 0;

  const activeFlow = {
    id: 'flow-active-1',
    draft_id: 'draft-1',
    draft_revision: 1,
    status: 'running',
    paused: false,
    plan: {
      library_id: 'usct',
      metric: 'image.rmse',
      reuse: { stages: ['data', 'observation'] },
    },
    nodes: {
      data: { state: 'reused' },
      acquisition: { state: 'succeeded' },
      observation: { state: 'reused' },
      validate: { state: 'succeeded' },
      reconstruct: { state: 'running' },
      evaluate: { state: 'pending' },
      report: { state: 'pending' },
    },
  };

  const controller = makeController({
    numerics: {
      'flow-active-1': {
        runs: [
          {
            run_id: 'run-live-1',
            algorithm: 'bent_ray_gn',
            variant: 'bent_ray',
            iteration_unit: '外层迭代',
            records: [
              { iteration: 1, relative_residual: 0.42 },
              { iteration: 2, relative_residual: 0.18 },
              { iteration: 3, relative_residual: 0.065 },
            ],
          },
        ],
      },
    },
    upsertFlow(flow) {
      upserted = flow;
    },
  });

  global.fetch = async (url, options = {}) => {
    calls.push({ url, method: options.method || 'GET' });
    if (url.endsWith('/cancel')) {
      return jsonResponse({ ...activeFlow, status: 'cancelling' });
    }
    if (url.endsWith('/pause')) {
      return jsonResponse({ ...activeFlow, paused: true });
    }
    return jsonResponse({});
  };

  const { container } = render(
    React.createElement(RunCard, {
      flow: activeFlow,
      controller,
      onResult() {},
      onDraft() {},
      onEditConfig: () => editClicked++,
    }),
  );

  // Zero <details> anywhere in active state.
  assert.equal(container.querySelectorAll('details').length, 0);

  // Compact 1-line progress header & 7-segment horizontal bar.
  const progressHead = container.querySelector('.workflow-progress-head');
  assert.ok(progressHead);
  assert.ok(within(progressHead).getByText('执行中'));
  assert.ok(within(progressHead).getByText('第 5 / 7 阶段 · 反演计算'));
  const segments = container.querySelectorAll('.workflow-segment-bar .workflow-segment');
  assert.equal(segments.length, 7);
  assert.equal(container.querySelectorAll('.workflow-segment.is-complete').length, 4);
  assert.equal(container.querySelectorAll('.workflow-segment.is-current').length, 1);
  assert.equal(container.querySelectorAll('.workflow-segment.is-pending').length, 2);

  // 7-stage breakdown is collapsed by default via Wave 1 Disclosure and toggles on click.
  const toggleBtn = screen.getByRole('button', { name: '展开 7 阶段详情' });
  assert.equal(toggleBtn.getAttribute('aria-expanded'), 'false');
  const panelId = toggleBtn.getAttribute('aria-controls');
  const panel = document.getElementById(panelId);
  assert.ok(panel);
  assert.equal(panel.getAttribute('data-state'), 'closed');

  fireEvent.click(toggleBtn);
  assert.equal(toggleBtn.getAttribute('aria-expanded'), 'true');
  assert.equal(panel.getAttribute('data-state'), 'open');
  assert.equal(within(panel).getAllByRole('listitem').length, 7);

  fireEvent.click(toggleBtn);
  assert.equal(toggleBtn.getAttribute('aria-expanded'), 'false');
  assert.equal(panel.getAttribute('data-state'), 'closed');

  // Live NumericalProgress curve is directly visible above the fold.
  const chartSection = screen.getByRole('region', { name: '实时数值轨迹' }) || container.querySelector('.numerical-progress');
  assert.ok(chartSection);
  assert.ok(container.querySelector('svg.numerical-chart polyline'));
  assert.ok(screen.getByText('迭代 3'));

  // Return to config button works.
  fireEvent.click(screen.getByRole('button', { name: /返回对话配置/ }));
  assert.equal(editClicked, 1);

  // Inline non-blocking two-step stop confirmation (zero window.confirm).
  const stopBtn = screen.getByRole('button', { name: '停止实验' });
  fireEvent.click(stopBtn);
  assert.equal(confirmCalled, false);
  const confirmRegion = screen.getByRole('region', { name: '确认停止实验' });
  assert.match(confirmRegion.textContent, /确认停止实验？已完成结果会保留/);

  // Escape dismisses stop confirmation without calling API.
  fireEvent.keyDown(document, { key: 'Escape' });
  assert.equal(screen.queryByRole('region', { name: '确认停止实验' }), null);
  assert.equal(calls.length, 0);

  // Re-open and confirm stop -> calls POST /cancel.
  fireEvent.click(stopBtn);
  fireEvent.click(screen.getByRole('button', { name: '确认停止' }));
  await waitFor(() => assert.equal(calls.length, 1));
  assert.equal(calls[0].url, '/api/workflows/flow-active-1/cancel');
  assert.equal(calls[0].method, 'POST');
  assert.equal(upserted.status, 'cancelling');
  assert.equal(confirmCalled, false);
});

test('RunCard completed state renders compact metrics table, direct preview + curve switcher synced by row click, workbench/export actions, concise recommendation (no JSON), and zero details', async () => {
  const openedStudies = [];
  const acceptedDrafts = [];
  const apiCalls = [];

  const completedFlow = {
    id: 'flow-done-1',
    draft_id: 'draft-1',
    draft_revision: 2,
    status: 'completed',
    paused: false,
    run_ids: ['run-cgls-r2-1-run', 'run-gn-r2-2-run'],
    study_ids: ['study-cgls', 'study-gn'],
    plan: {
      library_id: 'usct',
      metric: 'image.rmse',
    },
    nodes: {
      data: { state: 'succeeded' },
      acquisition: { state: 'succeeded' },
      observation: { state: 'succeeded' },
      validate: { state: 'succeeded' },
      reconstruct: { state: 'succeeded' },
      evaluate: { state: 'succeeded' },
      report: { state: 'succeeded' },
    },
    report: {
      reference_metrics_count: 2,
      total_count: 2,
      markdown: '# 实验报告\n\n弯曲射线法在前景 RMSE 上更优。',
      results: [
        {
          run_id: 'run-cgls-r2-1-run',
          study_id: 'study-cgls',
          case_identity: 'OpenBreastUS-01',
          algorithm: 'straight_cgls',
          variant: 'straight',
          seed: 42,
          status: 'completed',
          evaluation_status: 'valid',
          stop_reason: 'max_iterations',
          elapsed_seconds: 12.4,
          protocol: {
            protocol_id: 'usct-fg-v1',
            region: 'foreground',
            units: 'm/s',
          },
          metrics: {
            'image.rmse': 28.5,
            'image.psnr': 29.1,
            'image.ssim': 0.842,
          },
          artifacts: {
            panels_image: 'panels/cgls.png',
          },
        },
        {
          run_id: 'run-gn-r2-2-run',
          study_id: 'study-gn',
          case_identity: 'OpenBreastUS-01',
          algorithm_id: 'bent_ray_gn',
          variant: 'bent_ray',
          seed: 42,
          status: 'completed',
          evaluation_status: 'valid',
          stop_reason: 'converged',
          elapsed_seconds: 19.8,
          protocol: {
            protocol_id: 'usct-fg-v1',
            region: 'foreground',
            units: 'm/s',
          },
          metrics: {
            'image.rmse': 16.2,
            'image.psnr': 34.4,
            'image.ssim': 0.918,
          },
          artifacts: {
            panels_image: 'panels/gn.png',
          },
        },
      ],
    },
  };

  const controller = makeController({
    numerics: {
      'flow-done-1': {
        runs: [
          {
            run_id: 'run-cgls-r2-1-run',
            algorithm: 'straight_cgls',
            variant: 'straight',
            records: [
              { iteration: 1, relative_residual: 0.5 },
              { iteration: 10, relative_residual: 0.123 },
            ],
          },
          {
            run_id: 'run-gn-r2-2-run',
            algorithm: 'bent_ray_gn',
            variant: 'bent_ray',
            records: [
              { iteration: 1, relative_residual: 0.45 },
              { iteration: 15, relative_residual: 0.031 },
            ],
          },
        ],
      },
    },
  });

  global.fetch = async (url, options = {}) => {
    apiCalls.push({ url, method: options.method || 'GET' });
    if (url.endsWith('/recommendations')) {
      return jsonResponse([
        {
          id: 'rec-1',
          status: 'proposed',
          hypothesis: '增大弯曲射线高斯牛顿法的平滑正则权重，进一步抑制边界伪影。',
          rationale: '弯曲射线法已显著降低前景 RMSE，但高频边界仍存在轻微波纹。',
          configuration_patch: {
            methods: [{ algorithm_id: 'bent_ray_gn', parameters: { reg_lambda: 0.08 } }],
          },
        },
      ]);
    }
    if (url.endsWith('/recommendations/rec-1/accept')) {
      return jsonResponse({ id: 'draft-next-3', revision: 1 });
    }
    return jsonResponse({});
  };

  const { container } = render(
    React.createElement(RunCard, {
      flow: completedFlow,
      controller,
      onResult: (id) => openedStudies.push(id),
      onDraft: (draft) => acceptedDrafts.push(draft),
    }),
  );

  // Zero <details> anywhere in completed state!
  assert.equal(container.querySelectorAll('details').length, 0);

  // Compact completed header + 7/7 completed segments + primary actions.
  const progressHead = container.querySelector('.workflow-progress-head');
  assert.ok(progressHead);
  assert.ok(within(progressHead).getByText('已完成'));
  assert.ok(within(progressHead).getByText('7/7 阶段 · 2/2 有效'));
  assert.equal(container.querySelectorAll('.workflow-segment.is-complete').length, 7);

  const exportLink = screen.getByRole('link', { name: /导出报告/ });
  assert.equal(exportLink.getAttribute('href'), '/api/workflows/flow-done-1/report');

  // Compact ScientificResultTable hides Seed column & raw run_id sub-text, preserves title tooltip & highlights best valid run (run-gn-r2-2-run).
  assert.equal(screen.queryByRole('columnheader', { name: 'Seed' }), null);
  assert.equal(container.querySelector('.result-record-id'), null);
  assert.ok(screen.getByRole('columnheader', { name: '评价状态' }));

  const rows = container.querySelectorAll('.scientific-results tbody tr');
  assert.equal(rows.length, 2);
  // Best valid run by RMSE (16.2 < 28.5) is row 2 (run-gn-r2-2-run), selected by default.
  assert.equal(rows[1].getAttribute('aria-current'), 'true');
  assert.equal(rows[1].getAttribute('data-selected'), 'true');
  assert.equal(rows[0].getAttribute('aria-current'), null);
  assert.equal(rows[1].querySelector('th').getAttribute('title'), 'run-gn-r2-2-run');

  // Directly visible reconstruction preview (zero clicks) matches default best run (study-gn / run-gn-r2-2-run).
  let previewImg = container.querySelector('.workflow-preview-frame img');
  assert.ok(previewImg);
  assert.match(previewImg.getAttribute('src'), /\/api\/studies\/study-gn\/panel-image\?run_id=run-gn-r2-2-run/);
  assert.equal(previewImg.getAttribute('alt').includes('undefined'), false);
  assert.match(previewImg.getAttribute('alt'), /重建预览$/);
  assert.ok(screen.getByText('求解器报告收敛'));

  // Primary CTA opens ResearchEvidence modal for currently selected study.
  fireEvent.click(screen.getByRole('button', { name: /打开完整工作台/ }));
  assert.deepEqual(openedStudies, ['study-gn']);

  // Clicking first row in ScientificResultTable immediately updates selectedRunId & preview image!
  fireEvent.click(rows[0]);
  assert.equal(rows[0].getAttribute('aria-current'), 'true');
  assert.equal(rows[1].getAttribute('aria-current'), null);
  previewImg = container.querySelector('.workflow-preview-frame img');
  assert.match(previewImg.getAttribute('src'), /\/api\/studies\/study-cgls\/panel-image\?run_id=run-cgls-r2-1-run/);
  assert.equal(previewImg.getAttribute('alt').includes('undefined'), false);
  assert.ok(screen.getByText('达到迭代上限'));

  // Switch segmented output tab to 「收敛曲线」 -> synced to first row (run-cgls-r2-1-run, iteration 10)!
  const curveTab = screen.getByRole('tab', { name: /收敛曲线/ });
  fireEvent.click(curveTab);
  assert.equal(curveTab.getAttribute('aria-selected'), 'true');
  const numSection = container.querySelector('.numerical-progress');
  assert.ok(numSection);
  assert.equal(numSection.getAttribute('data-run-id'), 'run-cgls-r2-1-run');
  assert.ok(screen.getByText('迭代 10'));

  // Clicking second row while on 「收敛曲线」 updates NumericalProgress live to run-gn-r2-2-run (iteration 15)!
  fireEvent.click(rows[1]);
  assert.equal(container.querySelector('.numerical-progress').getAttribute('data-run-id'), 'run-gn-r2-2-run');
  assert.ok(screen.getByText('迭代 15'));

  // Concise recommendation card: shows readable hypothesis text, NO raw JSON dump, ZERO details!
  await screen.findByText(/增大弯曲射线高斯牛顿法的平滑正则权重/);
  assert.equal(container.textContent.includes('reg_lambda'), false);
  assert.equal(container.textContent.includes('configuration_patch'), false);
  assert.equal(container.querySelectorAll('details').length, 0);

  fireEvent.click(screen.getByRole('button', { name: /在对话中配置下一版/ }));
  await waitFor(() => assert.equal(acceptedDrafts.length, 1));
  assert.equal(acceptedDrafts[0].id, 'draft-next-3');
});

test('WorkflowRail pending state renders compact summary without tall 7-step vertical list or details', () => {
  const edited = [];
  const draft = {
    id: 'draft-pending-1',
    revision: 1,
    library_id: 'ct',
    dataset: { kind: 'ct_case' },
    observation: { strategy: 'existing', domain: 'sinogram' },
    methods: [{ algorithm_id: 'fista', variant: 'parallel_2d' }],
  };

  const { container } = render(
    React.createElement(WorkflowRail, {
      draft,
      flows: [],
      controller: makeController(),
      onResult() {},
      onEdit: (id) => edited.push(id),
    }),
  );

  assert.ok(screen.getByText('待确认方案'));
  assert.equal(container.querySelectorAll('ol').length, 0);
  assert.equal(container.querySelectorAll('details').length, 0);
  fireEvent.click(screen.getByRole('button', { name: /返回对话配置/ }));
  assert.deepEqual(edited, ['draft-pending-1']);
});

test('App right sidebar exposes exactly 2 orthogonal tabs (实验 & 代码与命令) with zero 轨迹 tab and zero 关联实验 section', async () => {
  global.fetch = async (url) => {
    if (url === '/api/projects') return jsonResponse([]);
    if (url === '/api/model-capabilities')
      return jsonResponse({ profiles: [], executors: ['local'] });
    if (url === '/api/system')
      return jsonResponse({ api_configured: true, api_enabled: true });
    if (url === '/api/onboarding') return jsonResponse({ status: 'completed' });
    if (url === '/api/preferences/persona')
      return jsonResponse({ persona_id: 'researcher' });
    return jsonResponse({});
  };

  const { container } = render(React.createElement(App));

  await waitFor(() =>
    assert.equal(
      container.querySelector('.app-shell')?.getAttribute('data-ready'),
      'true',
    ),
  );

  const tablist = screen.getByRole('tablist', { name: '实验信息' });
  const tabs = within(tablist).getAllByRole('tab');
  assert.equal(tabs.length, 2);
  assert.equal(tabs[0].id, 'rail-tab-workbench');
  assert.match(tabs[0].textContent, /实验/);
  assert.equal(tabs[1].id, 'rail-tab-experiments');
  assert.match(tabs[1].textContent, /代码与命令/);
  assert.equal(document.getElementById('rail-tab-milestones'), null);

  // Keyboard ArrowRight switches cleanly to 「代码与命令」 with quiet empty state and zero 「关联实验」.
  tabs[0].focus();
  fireEvent.keyDown(tablist, { key: 'ArrowRight' });
  assert.equal(tabs[1].getAttribute('aria-selected'), 'true');
  assert.ok(screen.getByText('暂无记录'));
  assert.equal(screen.queryByText('关联实验'), null);
});

test('RunCard failed state and missing-image fallback stay flat with zero details', async () => {
  const resumed = [];
  const failedFlow = {
    id: 'flow-fail-1',
    draft_id: 'draft-fail',
    draft_revision: 1,
    status: 'failed',
    error: 'CUDA 显存不足，请降低网格分辨率或切换算法。',
    plan: { library_id: 'usct' },
    nodes: {
      data: { state: 'succeeded' },
      acquisition: { state: 'succeeded' },
      observation: { state: 'succeeded' },
      validate: { state: 'succeeded' },
      reconstruct: { state: 'failed' },
      evaluate: { state: 'pending' },
      report: { state: 'pending' },
    },
    report: {
      reference_metrics_count: 0,
      total_count: 1,
      results: [
        {
          run_id: 'run-no-img',
          study_id: 'study-no-img',
          case_identity: 'Case-A',
          algorithm: 'bent_ray_gn',
          variant: 'bent_ray',
          evaluation_status: 'unavailable',
          stop_reason: 'execution_error',
          metrics: {},
          artifacts: {},
        },
      ],
    },
  };

  global.fetch = async (url, options = {}) => {
    resumed.push({ url, method: options.method || 'GET' });
    return jsonResponse({ ...failedFlow, status: 'running' });
  };

  const { container } = render(
    React.createElement(RunCard, {
      flow: failedFlow,
      controller: makeController(),
      onResult() {},
      onDraft() {},
    }),
  );

  assert.equal(container.querySelectorAll('details').length, 0);
  assert.equal(container.querySelectorAll('.workflow-segment.is-failed').length, 1);
  assert.ok(screen.getByText('本轮执行遇到问题'));
  assert.ok(screen.getByText(/CUDA 显存不足/));
  assert.ok(screen.getByText('当前运行尚未发布可预览图像。'));

  fireEvent.click(screen.getByRole('button', { name: /重试失败阶段/ }));
  await waitFor(() => assert.equal(resumed.length, 1));
  assert.equal(resumed[0].url, '/api/workflows/flow-fail-1/resume');
});

test('confirmed timeline follows the saved route and surfaces grouped QC, observation-only evaluation and original runs', () => {
  const { summarizeFlowAnchor } = require(path.join(temp, 'workflowpanel.cjs'));
  const step = (id, label, extra = {}) => ({ id, label, node_ids: [id], mode: 'execute', ...extra });
  const tail = [step('validate', '算法预检'), step('reconstruct', '反演'), step('evaluate', '评价'), step('report', '报告')];
  const imported = [step('data', '导入并校验', { node_ids: ['data', 'acquisition', 'observation'] }), ...tail];
  const flow = { session_id: 's', status: 'completed', timeline_plan: { version: 1, steps: imported },
    nodes: Object.fromEntries(['data', 'acquisition', 'observation', ...tail.map(s => s.id)].map(id => [id, {state: 'succeeded'}])),
  };
  flow.nodes.evaluate.evaluations = [{ status: 'unavailable', reason_code: 'no_ground_truth' }];
  let opened;
  const timeline = current => React.createElement(RunCardMod.WorkflowTimeline, { flow: current, defaultExpanded: true, onSourceRun: id => { opened = id; } });
  const { container, rerender } = render(timeline(flow));
  assert.equal(container.querySelectorAll('li.workflow-stage-row').length, 5);
  assert.ok(screen.getByText('图像指标不可用：无真值'));
  assert.match(summarizeFlowAnchor(flow).label, /5 \/ 5/);

  const wave = { status: 'failed', timeline_plan: { version: 1, steps: [
    step('data', '准备模型'), step('acquisition', 'k-Wave 仿真', { mode: 'reuse', node_ids: [],
      per_case_node_ids: ['kwave-{index}-prepare', 'kwave-{index}-simulate'], detail_node_ids: ['acquisition'] }),
    step('observation', '提取观测与质检', { per_case_node_ids: ['kwave-{index}-extract'] }), ...tail,
  ] }, nodes: { data: { state: 'reused', receipt: { cases: [{}] } },
    'kwave-0-prepare': {state: 'reused'}, 'kwave-0-simulate': {state:'reused'},
    'kwave-0-extract': {state:'succeeded'}, observation: {state:'failed', error:'覆盖率未通过质检'},
  } };
  rerender(timeline(wave));
  assert.ok(within(screen.getByText('k-Wave 仿真').closest('li')).getByText('已复用'));
  assert.ok(within(screen.getByText('反演').closest('li')).getByText(/待执行/));
  assert.ok(screen.getByText('覆盖率未通过质检'));
  assert.match(summarizeFlowAnchor(wave).label, /3 \/ 7 阶段 · 提取观测与质检失败/);

  const review = { ...flow, nodes: { reconstruct: {state:'reused'}, evaluate: {state:'running'} },
    status: 'running', timeline_plan: { version:1, steps:[
      step('reconstruct','复用原重建',{mode:'reuse',source_run_ids:['original']}),step('evaluate','新评价'),step('report','报告'),
    ] } };
  rerender(timeline(review));
  assert.match(summarizeFlowAnchor(review).label, /2 \/ 3 阶段 · 新评价/);
  fireEvent.click(screen.getByRole('link',{name:'查看原运行'}));
  assert.equal(opened,'original');
});
