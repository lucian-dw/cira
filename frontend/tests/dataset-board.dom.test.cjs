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
  'HTMLElement',
  'HTMLDialogElement',
  'Node',
  'localStorage',
  'Event',
  'MouseEvent',
  'getComputedStyle',
  'MutationObserver',
]) {
  if (dom.window[name]) global[name] = dom.window[name];
}
global.requestAnimationFrame = (cb) => setTimeout(cb, 0);
global.cancelAnimationFrame = clearTimeout;
HTMLElement.prototype.scrollIntoView = () => {};
if (!HTMLElement.prototype.showModal) {
  HTMLElement.prototype.showModal = function showModal() {
    this.setAttribute('open', '');
  };
}
if (!HTMLElement.prototype.close) {
  HTMLElement.prototype.close = function close() {
    this.removeAttribute('open');
  };
}

const React = require('react');
const { render, screen, fireEvent, waitFor, cleanup, within } = require('@testing-library/react');

const cache = path.join(__dirname, '../.cache/tests');
mkdirSync(cache, { recursive: true });
const temp = mkdtempSync(path.join(cache, 'dataset-board-'));
require('esbuild').buildSync({
  entryPoints: {
    board: path.join(__dirname, '../src/features/datasetBoard/DatasetBoard.tsx'),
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
const DatasetBoard = require(path.join(temp, 'board.cjs')).default;

const jsonResponse = (body, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });

test.afterEach(cleanup);
test.after(() => {
  rmSync(temp, { recursive: true, force: true });
  dom.window.close();
});

test('DatasetBoard renders deep highlights, protects GT, refreshes details, and keeps modal open on draft failure', async () => {
  const created = [];
  let overviewCalls = 0;
  let shouldSucceed = false;

  global.fetch = async (url) => {
    if (String(url).includes('/data-assets/asset-fttt/overview')) {
      overviewCalls += 1;
      return jsonResponse({
        kind: 'arrays',
        file_format: 'H5',
        file_bytes: 8192,
        source_name: 'ring12.h5',
        source_path: '/data/ring12.h5',
        dataset_kind: 'fttt_case',
        dataset_kind_label: 'FTTT 首达走时算例',
        library_id: 'fttt',
        data_role: 'simulated_observation',
        data_role_label: '模拟首达走时观测',
        reference_status: 'available',
        highlights: [
          { label: '案例 ID', value: `ring12_demo_v${overviewCalls}` },
          { label: '换能器阵列', value: '12 发射 · 12 接收 · 半径 6.8 mm' },
        ],
        columns: [
          { key: 'name', label: '数组名称' },
          { key: 'shape', label: '形状' },
          { key: 'dtype', label: '数据类型' },
        ],
        rows: [
          { name: 'measurement/tof_s', shape: [12, 12], dtype: 'float32' },
          { name: 'ground_truth/sound_speed_mps', shape: [16, 16], dtype: 'float32' },
        ],
        array_details: [
          {
            name: 'measurement/tof_s',
            role: 'observation',
            role_label: '观测数据',
            estimated_bytes: 576,
            summary: '范围 0.004 ~ 0.012 · 有限值正常',
            protected: false,
          },
          {
            name: 'ground_truth/sound_speed_mps',
            role: 'truth',
            role_label: '参考真值（受保护）',
            estimated_bytes: 1024,
            summary: '已隔离，不读取数值',
            protected: true,
          },
        ],
        compatibility: {
          library_ready: true,
          provider_id: 'fttt',
          provider_label: 'FTTT BenchLab',
          can_create_draft: true,
          suggested_workflows: ['首达走时声速层析（INR / 迭代层析）'],
          draft_preset: {
            library_id: 'fttt',
            dataset: { kind: 'fttt_case', asset_id: 'asset-fttt' },
            observation: { strategy: 'existing', domain: 'features' },
          },
          notes: [],
        },
        warnings: [],
        truncated: false,
      });
    }
    throw new Error('Unexpected fetch: ' + url);
  };

  render(
    React.createElement(DatasetBoard, {
      projectId: 'proj-1',
      projectName: 'USCT 实验室',
      assets: [
        { id: 'asset-fttt', project_id: 'proj-1', name: 'ring12.h5', library_id: 'fttt', kind: 'fttt_case' },
      ],
      loading: false,
      stale: false,
      onRefresh: async () => {},
      onCreateExperimentFromAsset: async (preset, name) => {
        created.push({ preset, name, ok: shouldSucceed });
        return shouldSucceed;
      },
    }),
  );

  fireEvent.click(screen.getByRole('button', { name: '数据看板' }));
  await screen.findByText('ring12_demo_v1');
  assert.ok(screen.getByText('已隔离，不读取数值'));

  // Clicking Refresh reloads DatasetDetails
  fireEvent.click(screen.getByRole('button', { name: '刷新' }));
  await screen.findByText('ring12_demo_v2');

  // Filter by truth role pill
  fireEvent.click(screen.getByRole('button', { name: '真值' }));
  assert.equal(screen.queryByText('measurement/tof_s'), null);
  assert.ok(screen.getByText('ground_truth/sound_speed_mps'));

  // Failed draft creation keeps dialog open
  fireEvent.click(screen.getByRole('button', { name: '用此数据新建实验' }));
  await waitFor(() => assert.equal(created.length, 1));
  assert.ok(screen.getByRole('dialog', { name: '数据看板' }));

  // Successful draft creation closes dialog
  shouldSucceed = true;
  fireEvent.click(screen.getByRole('button', { name: '用此数据新建实验' }));
  await waitFor(() => assert.equal(created.length, 2));
  await waitFor(() => assert.equal(screen.queryByRole('dialog', { name: '数据看板' }), null));
});

test('CT case drill-down surfaces errors and allows retrying the same row', async () => {
  let case2Attempts = 0;
  global.fetch = async (url) => {
    const str = String(url);
    if (str.includes('case_id=scan-2')) {
      case2Attempts += 1;
      if (case2Attempts === 1) {
        return jsonResponse({ error: '读取超时' }, 400);
      }
      return jsonResponse({
        kind: 'cases',
        file_format: 'JSON',
        file_bytes: 300,
        case_count: 2,
        columns: [{ key: 'case_id', label: '案例 ID' }],
        rows: [{ case_id: 'scan-1' }, { case_id: 'scan-2' }],
        truncated: false,
        case_detail_supported: true,
        case_detail: {
          case_id: 'scan-2',
          geometry_summary: [{ label: '投影角数', value: '500 视角' }],
          measurement_summary: [],
          reference_summary: { available: true, truth_protected: true },
          arrays: [],
        },
      });
    }
    if (str.includes('/data-assets/asset-ct/overview')) {
      return jsonResponse({
        kind: 'cases',
        file_format: 'JSON',
        file_bytes: 300,
        case_count: 2,
        columns: [{ key: 'case_id', label: '案例 ID' }],
        rows: [{ case_id: 'scan-1' }, { case_id: 'scan-2' }],
        truncated: false,
        case_detail_supported: true,
        case_detail: {
          case_id: 'scan-1',
          geometry_summary: [{ label: '投影角数', value: '1000 视角' }],
          measurement_summary: [],
          reference_summary: { available: true, truth_protected: true },
          arrays: [],
        },
      });
    }
    throw new Error('Unexpected fetch: ' + url);
  };

  render(
    React.createElement(DatasetBoard, {
      projectId: 'proj-ct',
      projectName: 'CT 项目',
      assets: [{ id: 'asset-ct', project_id: 'proj-ct', name: 'CT Catalog', library_id: 'ct', kind: 'ct_case' }],
      loading: false,
      stale: false,
      onRefresh: async () => {},
    }),
  );

  fireEvent.click(screen.getByRole('button', { name: '数据看板' }));
  await screen.findByText('1000 视角');

  // Click scan-2 button -> fails first time -> error alert with retry
  fireEvent.click(screen.getByRole('button', { name: 'scan-2' }));
  await screen.findByText(/无法读取所选案例详情/);
  fireEvent.click(screen.getByRole('button', { name: '重试' }));
  await screen.findByText('500 视角');
});

test('DatasetBoard empty state links to PublicDatasetCatalog with DisclosurePanel expansion and domain filter', async () => {
  global.fetch = async (url) => {
    if (String(url).endsWith('/catalog/public-datasets')) {
      return jsonResponse({
        schema_version: '1.0',
        domains: [
          { id: 'usct', label: 'USCT · 超声 CT' },
          { id: 'eit', label: 'EIT · 电阻抗层析' },
        ],
        datasets: [
          {
            id: 'nbpslice2d',
            name: 'NBPSlice2D',
            full_name: '2D Acoustic Numerical Breast Phantoms',
            domain: 'usct',
            data_role: 'mixed',
            data_role_label: '参考模体 + 模拟测量',
            access_mode: 'open_download',
            access_label: '公开下载',
            summary: '二维声学乳腺模体切片集。',
            highlights: [
              { label: '规模', emphasis: '1,089 张二维声学切片', detail: '含 52 张模拟测量子集' },
              { label: '格式', emphasis: 'HDF5 .mat', detail: 'sos / den / att' },
              { label: '分类', emphasis: '4 类乳腺密度', detail: 'Type A–D' },
            ],
            scale: '1,089 张切片',
            format: 'HDF5 .mat',
            taxonomy: [
              { label: '乳腺分类', values: ['Type A', 'Type B'] },
              { label: '附加属性', values: ['sos', 'den'] },
            ],
            mount_guide: '下载 .mat 后选择 NBPSlice2D 登记。',
            license: 'Harvard Dataverse',
            links: [
              { label: 'Harvard Dataverse', url: 'https://doi.org/10.7910/DVN/CUFVKE' },
              { label: 'USCT BenchLab 算法库', url: 'https://github.com/lucian-dw/usct-benchlab' },
            ],
          },
          {
            id: 'ktc-2023',
            name: 'KTC 2023',
            full_name: 'Kuopio Tomography Challenge 2023',
            domain: 'eit',
            data_role: 'measured_observation',
            data_role_label: '实测有限边界观测',
            access_mode: 'open_download',
            access_label: '公开下载',
            summary: '7 个难度等级的有限角 EIT 实测集。',
            highlights: [
              { label: '规模', emphasis: '7 档难度实测集' },
              { label: '格式', emphasis: 'MATLAB .mat' },
              { label: '分级', emphasis: 'Level 1–7' },
            ],
            scale: '7 档难度',
            format: 'MATLAB .mat',
            taxonomy: [],
            mount_guide: '按 EIT BenchLab 格式转换后挂载。',
            license: 'Zenodo',
            links: [{ label: 'Zenodo 挑战赛页', url: 'https://zenodo.org/records/10986692' }],
          },
        ],
      });
    }
    throw new Error('Unexpected fetch: ' + url);
  };

  render(
    React.createElement(DatasetBoard, {
      projectId: 'proj-empty',
      projectName: '空项目',
      assets: [],
      loading: false,
      stale: false,
      onRefresh: async () => {},
    }),
  );

  fireEvent.click(screen.getByRole('button', { name: '数据看板' }));
  fireEvent.click(await screen.findByRole('button', { name: '浏览公开数据集参考' }));

  await screen.findByText('NBPSlice2D');
  assert.ok(screen.getByText('1,089 张二维声学切片'));
  assert.ok(screen.getByText('KTC 2023'));
  const link = screen.getByRole('link', { name: /Harvard Dataverse/ });
  assert.equal(link.getAttribute('href'), 'https://doi.org/10.7910/DVN/CUFVKE');
  assert.equal(link.getAttribute('target'), '_blank');
  assert.equal(link.getAttribute('rel'), 'noopener noreferrer');

  // DisclosurePanel is collapsed (aria-expanded=false, panel aria-hidden=true) until toggled
  const expandBtn = screen.getAllByRole('button', { name: /接入与许可/ })[0];
  assert.equal(expandBtn.getAttribute('aria-expanded'), 'false');
  const drawerId = expandBtn.getAttribute('aria-controls');
  assert.ok(drawerId);
  assert.equal(document.getElementById(drawerId).getAttribute('aria-hidden'), 'true');

  fireEvent.click(expandBtn);
  assert.equal(expandBtn.getAttribute('aria-expanded'), 'true');
  assert.equal(document.getElementById(drawerId).getAttribute('aria-hidden'), 'false');
  assert.ok(screen.getByText('下载 .mat 后选择 NBPSlice2D 登记。'));
  assert.ok(screen.getByText('sos · den'));
  assert.ok(screen.getByRole('link', { name: /USCT BenchLab 算法库/ }));

  // Filter to EIT only
  fireEvent.click(screen.getByRole('button', { name: /EIT/ }));
  assert.equal(screen.queryByText('NBPSlice2D'), null);
  assert.ok(screen.getByText('KTC 2023'));
});

test('catalog-only CT case opens a visible summary when the overview has no case detail', async () => {
  const overview = {
    kind: 'cases', file_format: 'JSON', file_bytes: 300, case_count: 1,
    columns: [{ key: 'case_id', label: '案例 ID' }, { key: 'geometry_type', label: '采集几何' }],
    rows: [{ case_id: 'phantom-07', geometry_type: 'fan_2d' }],
    truncated: false, case_detail_supported: true, case_detail: null,
  };
  const requests = [];
  global.fetch = async (url) => {
    requests.push(String(url));
    return jsonResponse(overview);
  };
  const previousScroll = HTMLElement.prototype.scrollIntoView;
  const scrolled = [];
  HTMLElement.prototype.scrollIntoView = function () { scrolled.push(this); };
  try {
    render(React.createElement(DatasetBoard, {
      projectId: 'proj-ct', projectName: 'CT 项目',
      assets: [{ id: 'asset-ct', project_id: 'proj-ct', name: 'CT Catalog', library_id: 'ct', kind: 'ct_case' }],
      loading: false, stale: false, onRefresh: async () => {},
    }));
    fireEvent.click(screen.getByRole('button', { name: '数据看板' }));
    const rowButton = await screen.findByRole('button', { name: 'phantom-07' });
    assert.equal(scrolled.length, 0);
    fireEvent.click(rowButton);
    const panel = await screen.findByRole('region', { name: '案例 phantom-07 目录摘要' });
    assert.match(panel.textContent, /没有可读取的 case\.json/);
    assert.match(panel.textContent, /fan_2d/);
    assert.ok(requests.some(url => url.includes('case_id=phantom-07')));
    assert.ok(scrolled.some(element => element.contains(panel)));
  } finally {
    HTMLElement.prototype.scrollIntoView = previousScroll;
  }
});

test('rename, archive, and restore update the same dataset in the board', async () => {
  let record = { id: 'asset-ct', project_id: 'proj-ct', name: 'Old catalog', library_id: 'ct', revision: 1 };
  global.fetch = async (url, init) => {
    if (String(url).includes('/overview')) return jsonResponse({ kind: 'metadata', rows: [], columns: [], file_format: 'JSON', file_bytes: 100 });
    if (String(url).includes('/references')) return jsonResponse({ drafts: 1, workflows: 2 });
    assert.equal(init.method, 'PATCH');
    const { revision, ...change } = JSON.parse(init.body);
    assert.equal(revision, record.revision);
    record = { ...record, ...change, revision: revision + 1 };
    return jsonResponse(record);
  };
  function Board() {
    const [asset, setAsset] = React.useState(record);
    return React.createElement(DatasetBoard, {
      projectId: 'proj-ct', projectName: 'CT 项目', assets: [asset], loading: false,
      stale: false, onRefresh: async () => {}, onAssetChange: setAsset,
    });
  }
  render(React.createElement(Board));
  fireEvent.click(screen.getByRole('button', { name: '数据看板' }));
  const chooseAction = (name) => {
    fireEvent.click(screen.getByLabelText('数据集操作'));
    fireEvent.click(screen.getByRole('button', { name, exact: true }));
  };
  chooseAction('重命名');
  fireEvent.change(screen.getByRole('textbox', { name: '数据集名称' }), { target: { value: 'CT 对照' } });
  fireEvent.click(screen.getByRole('button', { name: '保存' }));
  await screen.findByRole('heading', { name: 'CT 对照' });

  chooseAction('移出看板');
  await screen.findByText('当前关联 1 份草案、2 个已确认的实验。');
  fireEvent.click(within(screen.getByRole('dialog', { name: '移出看板' })).getByRole('button', { name: '移出看板', exact: true }));
  await screen.findByRole('heading', { name: '当前项目尚未挂载数据集' });
  fireEvent.click(screen.getByRole('button', { name: '已归档' }));
  await screen.findByRole('heading', { name: 'CT 对照' });
  chooseAction('恢复到看板');
  fireEvent.click(within(screen.getByRole('dialog', { name: '恢复到看板' })).getByRole('button', { name: '恢复到看板', exact: true }));
  await screen.findByRole('heading', { name: '暂无已归档数据集' });
  fireEvent.click(screen.getByRole('button', { name: '返回已挂载' }));
  await screen.findByRole('heading', { name: 'CT 对照' });
  assert.equal(record.id, 'asset-ct');
});
