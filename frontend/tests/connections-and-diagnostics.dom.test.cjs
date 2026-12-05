// DOM regression tests for ConnectionsPanel, ErrorRecoveryCard routing, and TraceTimeline parity.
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
  'Node',
  'localStorage',
  'sessionStorage',
  'Event',
  'MouseEvent',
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
global.requestAnimationFrame = (cb) => setTimeout(cb, 0);
global.cancelAnimationFrame = clearTimeout;
if (!global.HTMLElement.prototype.scrollIntoView) {
  global.HTMLElement.prototype.scrollIntoView = () => {};
}

const React = require('react');
const { render, screen, fireEvent, waitFor, cleanup } = require('@testing-library/react');

const cache = path.join(__dirname, '../.cache/tests');
mkdirSync(cache, { recursive: true });
const temp = mkdtempSync(path.join(cache, 'conn-diag-'));

test.after(() => {
  rmSync(temp, { recursive: true, force: true });
  dom.window.close();
});

try {
  require('esbuild').buildSync({
    entryPoints: {
      sheets: path.join(__dirname, '../src/features/Sheets.tsx'),
      conversation: path.join(__dirname, '../src/features/Conversation.tsx'),
      trace: path.join(__dirname, '../src/features/conversation/TraceTimeline.tsx'),
    },
    outdir: temp,
    outExtension: { '.js': '.cjs' },
    bundle: true,
    platform: 'node',
    format: 'cjs',
    jsx: 'automatic',
    external: ['react', 'react-dom', 'react/jsx-runtime'],
  });
} catch (error) {
  rmSync(temp, { recursive: true, force: true });
  throw error;
}

const { ConnectionsPanel } = require(path.join(temp, 'sheets.cjs'));
const ConversationMod = require(path.join(temp, 'conversation.cjs'));
const Conversation = ConversationMod.default;
const { isConnectionOrAuthError } = ConversationMod;
const { formatStepTitle, groupTraceSteps } = require(path.join(temp, 'trace.cjs'));

const jsonResponse = (body, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });

test.afterEach(() => {
  cleanup();
  localStorage.clear();
  sessionStorage.clear();
});

test('ConnectionsPanel surfaces model_listed=false warning, preserves models across smoke test, and deletes via inline confirm without window.confirm', async () => {
  let confirmCalled = false;
  global.window.confirm = () => {
    confirmCalled = true;
    return true;
  };

  let profiles = [
    {
      id: 'ds-1',
      name: 'DeepSeek',
      provider: 'deepseek-official',
      api_format: 'openai-responses',
      base_url: 'https://api.deepseek.com',
      model: 'deepseek-custom-missing',
      api_key_env: 'DEEPSEEK_API_KEY',
      api_enabled: true,
      key_configured: true,
      key_source: 'saved',
    },
  ];
  let activeId = 'ds-1';
  const calls = [];
  let doneCount = 0;

  global.fetch = async (url, options = {}) => {
    const method = options.method || 'GET';
    const body = options.body ? JSON.parse(options.body) : undefined;
    calls.push({ url, method, body });
    if (url === '/api/connections' && method === 'GET') {
      return jsonResponse({
        active_id: activeId,
        profiles,
        presets: [
          {
            id: 'deepseek',
            name: 'DeepSeek',
            provider: 'deepseek-official',
            api_format: 'openai-responses',
            base_url: 'https://api.deepseek.com',
            model: 'deepseek-flash',
            models: ['deepseek-flash', 'deepseek-v4-pro'],
            api_key_env: 'DEEPSEEK_API_KEY',
          },
          {
            id: 'custom',
            name: '自定义兼容服务',
            provider: 'custom',
            api_format: 'chat-completions',
            base_url: '',
            model: '',
            models: [],
            api_key_env: 'CIRA_API_KEY',
          },
        ],
      });
    }
    if (url === '/api/connections/test') {
      return jsonResponse({
        ok: true,
        stage: 'models',
        models: ['deepseek-flash', 'deepseek-v4-pro', 'deepseek-extra-1'],
        model_listed: false,
        message: '连接、认证与模型列表检查通过；未发送生成请求。',
      });
    }
    if (url === '/api/connections/smoke') {
      return jsonResponse({
        ok: true,
        message: '真实生成、工具调用与结果回传已通过。',
        model: 'deepseek-custom-missing',
        requests: 2,
        tokens: 120,
        latency_ms: 340,
      });
    }
    if (url === '/api/connections/delete') {
      profiles = profiles.filter((p) => p.id !== body.id);
      if (activeId === body.id) activeId = null;
      return jsonResponse({ active_id: activeId, profiles, presets: [] });
    }
    return jsonResponse({ error: 'unexpected ' + url }, 404);
  };

  render(React.createElement(ConnectionsPanel, { onDone: () => doneCount++ }));

  // 1. Open saved profile editor.
  const profileButton = await screen.findByText('deepseek-custom-missing');
  fireEvent.click(profileButton);

  // 2. Run connectivity probe -> model_listed === false renders warning banner.
  fireEvent.click(screen.getByRole('button', { name: '检查连接' }));
  await screen.findByText('端点可达，但需核对模型 ID');
  assert.match(screen.getByRole('status').textContent, /返回 3 个模型/);

  // 3. Run smoke test -> shows "对话测试通过" and must not lose fetched models or error out.
  fireEvent.click(screen.getByRole('button', { name: '对话测试' }));
  await screen.findByText('对话测试通过');
  assert.match(screen.getByRole('status').textContent, /真实生成、工具调用与结果回传已通过/);
  assert.ok(calls.some((c) => c.url === '/api/connections/smoke'));

  // 4. Return to list and delete using inline two-step confirmation (no window.confirm).
  fireEvent.click(screen.getByRole('button', { name: '返回连接列表' }));
  const deleteTrigger = await screen.findByRole('button', { name: '删除连接 DeepSeek' });
  fireEvent.click(deleteTrigger);
  const confirmBtn = await screen.findByRole('button', { name: '确认删除' });
  fireEvent.click(confirmBtn);

  await waitFor(() => {
    assert.ok(calls.some((c) => c.url === '/api/connections/delete' && c.body.id === 'ds-1'));
    assert.equal(doneCount, 1);
  });
  assert.equal(confirmCalled, false);
});

test('isConnectionOrAuthError and Conversation separate RUNTIME_ERROR from AUTH_ERROR and isolate pre-turn error events by task_id', async () => {
  const runtimeDiag = {
    type: 'RUNTIME_ERROR',
    message: '本地文件编码读取失败',
    detail: "'gbk' codec can't decode byte 0xab in position 1004",
    suggestion: '这属于本地环境问题而非模型 API 故障；请查看技术详情后重试。',
  };
  const authDiag = {
    type: 'AUTH_ERROR',
    message: 'API 认证失败',
    detail: 'invalid api key',
    status: 401,
  };
  const requestDiag = {
    type: 'REQUEST_ERROR',
    message: '模型请求无效',
    detail: 'model not found',
    status: 400,
  };

  assert.equal(isConnectionOrAuthError(runtimeDiag), false);
  assert.equal(isConnectionOrAuthError({ type: 'TOOL_ERROR', message: '工具执行失败' }), false);
  assert.equal(isConnectionOrAuthError(authDiag), true);
  assert.equal(isConnectionOrAuthError(requestDiag), true);

  const snapshot = {
    session: { status: 'idle' },
    metadata: {
      id: 'sess-1',
      project_id: 'proj-1',
      title: '测试会话',
      settings: { persona_id: 'researcher', permission_mode: 'ask_me' },
    },
    project: { id: 'proj-1', name: '项目', executor_id: 'local', root_uri: 'C:\\proj' },
    turns: [
      {
        turn_id: 'turn-runtime',
        session_id: 'sess-1',
        started: 100,
        ended: 101,
        finish_reason: 'runtime_error',
        partial_text: '本地文件编码读取失败',
        steps: 1,
        provider: 'deepseek-official',
        model: 'deepseek-flash',
        error: runtimeDiag,
      },
    ],
    messages: [
      {
        seq: 1,
        turn_id: 'turn-runtime',
        group_id: 'turn-runtime-user',
        message: { role: 'user', text: '继续任务', tool_calls: [] },
      },
    ],
    intents: [],
    events: [
      {
        type: 'error',
        turn_id: null,
        task_id: 'task-A',
        diagnostic: authDiag,
        error: 'auth failed',
      },
    ],
    approvals: [],
    capabilities: {},
    window: {},
    context: null,
    budget: {},
    cursor: 1,
    live_cursor: 0,
    tasks: [],
    submissions: [
      {
        request_id: 'req-B',
        task_id: 'task-B',
        turn_id: null,
        status: 'failed',
        instruction: '另一个任务',
        error: 'plain local failure for task B',
      },
    ],
    report: null,
    linked_study_ids: [],
    inspector: { counts: { actions: 0, files: 0, commands: 0 }, commands: [], changes: [] },
  };

  render(
    React.createElement(Conversation, {
      snapshot,
      workflow: { drafts: [], flows: [], refresh: async () => {}, refreshCapabilities: async () => {} },
      openDetail: () => {},
      refresh: async () => {},
      onError: () => {},
      loadOlder: async () => {},
      onSetup: () => {},
      onResult: () => {},
      connected: true,
    }),
  );

  // RUNTIME_ERROR turn shows localized title + 继续任务, and MUST NOT show "检查 API 连接".
  assert.ok(screen.getByText('本地文件编码读取失败'));
  assert.ok(screen.getByRole('button', { name: '继续任务' }));
  assert.equal(screen.queryByRole('button', { name: '检查 API 连接' }), null);

  // Submission req-B (task-B) must NOT steal task-A's AUTH_ERROR diagnostic.
  assert.ok(screen.getByText('plain local failure for task B'));
  assert.equal(screen.queryByText('API 认证失败'), null);
});

test('TraceTimeline localizes backend discovery/catalog tools and collapses >=3 consecutive read-only steps', () => {
  const mkIntent = (id, tool, args = {}, status = 'completed') => ({
    intent_id: id,
    turn_id: 't1',
    call_id: 'c-' + id,
    tool,
    arguments: args,
    result: { ok: true, value: {} },
    status,
    created: 1,
  });

  const discoverySteps = [
    mkIntent('i1', 'discover_tools', { query: 'imaging' }),
    mkIntent('i2', 'discover_algorithms', { library_id: 'usct' }),
    mkIntent('i3', 'list_scientific_capabilities'),
    mkIntent('i4', 'describe_catalog_algorithm', { algorithm_id: 'tv-fista' }),
    mkIntent('i5', 'read_workflow', { view: 'results' }),
  ];

  assert.equal(formatStepTitle(discoverySteps[0], false).verb, '检索可用工具');
  assert.equal(formatStepTitle(discoverySteps[1], false).verb, '检索算法目录');
  assert.equal(formatStepTitle(discoverySteps[2], false).verb, '读取科学能力');
  assert.equal(formatStepTitle(discoverySteps[3], false).verb, '查阅算法说明');
  assert.equal(formatStepTitle(mkIntent('i6', 'draft_study', { study_id: 's1' }), false).verb, '起草研究方案');

  const failedCmd = mkIntent('i7', 'run_command', { command: 'echo ok' }, 'failed');
  const entries = groupTraceSteps([...discoverySteps, failedCmd], {
    approvals: [],
    inspector: { counts: { actions: 0, files: 0, commands: 0 }, commands: [], changes: [] },
  });

  assert.equal(entries.length, 2);
  assert.equal(entries[0].kind, 'readonly-group');
  assert.equal(entries[0].steps.length, 5);
  assert.equal(entries[1].kind, 'step');
  assert.equal(entries[1].step.intent_id, 'i7');
});
