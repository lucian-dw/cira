const test = require('node:test');
const assert = require('node:assert/strict');
const { mkdirSync, mkdtempSync, rmSync } = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'http://localhost/', pretendToBeVisual: true,
});
for (const name of ['window', 'document', 'location', 'history', 'localStorage', 'HTMLElement', 'Node', 'Event', 'MouseEvent', 'getComputedStyle', 'MutationObserver']) {
  global[name] = dom.window[name];
}
global.innerWidth = 1400;
global.innerHeight = 900;
global.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
HTMLElement.prototype.scrollIntoView = () => {};
const React = require('react');
const { render, screen, fireEvent, waitFor, act, cleanup } = require('@testing-library/react');
const cache = path.join(__dirname, '../.cache/tests');
mkdirSync(cache, { recursive: true });
const temp = mkdtempSync(path.join(cache, 'session-creation-'));
let App;
test.before(async () => {
  await require('esbuild').build({
    entryPoints: [path.join(__dirname, '../src/App.tsx')],
    outfile: path.join(temp, 'app.cjs'), bundle: true, platform: 'node', format: 'cjs',
    jsx: 'automatic', external: ['react', 'react-dom', 'react/jsx-runtime'],
    loader: { '.css': 'empty' },
    plugins: [{
      name: 'isolate-session-and-workflow-readers',
      setup(build) {
        build.onResolve({ filter: /^\.\/lib\/(events|useScientificWorkflows)$/ }, args => ({ path: args.path, namespace: 'readers' }));
        build.onLoad({ filter: /.*/, namespace: 'readers' }, args => ({
          contents: args.path.endsWith('/events')
            ? 'export function useSession() { return { snapshot: null, connected: true, refresh() {}, loadOlder() {} }; }'
            : 'const state = { drafts: [], flows: [], assets: [], refresh() {} }; export default function useScientificWorkflows() { return state; }',
          loader: 'js',
        }));
      },
    }],
  });
  App = require(path.join(temp, 'app.cjs')).default;
});
const originalFetch = global.fetch;
test.afterEach(() => { cleanup(); localStorage.clear(); history.replaceState(null, '', '/'); global.fetch = originalFetch; });
test.after(() => { rmSync(temp, { recursive: true, force: true }); dom.window.close(); });

const projects = ['a', 'b'].map(id => ({ id, name: 'Project ' + id, root_uri: '/research/' + id, executor_id: 'local', grants: {} }));
const session = (id, pid = 'a', pinned = false) => ({ id, project_id: pid, title: id, pinned, archived: false, settings: {} });
const response = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
function deferred() {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return { promise, resolve };
}
async function mount() {
  const receipt = deferred();
  const calls = [];
  global.fetch = async (url, options = {}) => {
    calls.push([url, options.method || 'GET']);
    if (options.method === 'POST') return receipt.promise;
    if (url === '/api/projects') return response(projects);
    if (url === '/api/projects/a/sessions?archived=false') return response([session('pinned', 'a', true), session('old')]);
    if (url === '/api/projects/b/sessions?archived=false') return response([session('other-project', 'b')]);
    if (url === '/api/model-capabilities') return response({ profiles: [], executors: ['local'] });
    if (url === '/api/system') return response({});
    if (url === '/api/onboarding') return response({ status: 'completed' });
    if (url === '/api/preferences/persona') return response({ persona_id: 'researcher' });
    throw Error('Unexpected request: ' + url);
  };
  const view = render(React.createElement(App));
  await waitFor(() => assert.equal(view.container.querySelector('.app-shell').dataset.ready, 'true'));
  calls.length = 0;
  return { ...view, receipt, calls };
}
const create = () => fireEvent.click(screen.getByRole('button', { name: '新建会话 Project a' }));

test('successful creation inserts and selects the receipt without waiting for or issuing global reload requests', async () => {
  const { container, receipt, calls } = await mount();
  create();
  assert.equal(location.hash, '');
  assert.equal(screen.queryByText('created'), null);
  await act(async () => receipt.resolve(response(session('created'))));
  await waitFor(() => assert.equal(location.hash, '#session/created'));
  assert.equal(localStorage.getItem('cira.session'), 'created');
  assert.ok(screen.getByText('created'));
  assert.deepEqual(calls, [['/api/projects/a/sessions', 'POST']]);
  const titles = [...container.querySelectorAll('.project-group:first-child .session-title')].map(el => el.textContent);
  assert.deepEqual(titles, ['pinned', 'created', 'old']);
  assert.ok(screen.getByText('other-project'));
});

test('failed creation preserves existing conversations and selection and reports the error', async () => {
  const { receipt, calls } = await mount();
  create();
  await act(async () => receipt.resolve(response({ error: '创建会话失败' }, 500)));
  await waitFor(() => assert.ok(screen.getAllByText(/创建会话失败/).length));
  assert.equal(location.hash, '');
  assert.ok(screen.getByText('old'));
  assert.ok(screen.getByText('other-project'));
  assert.deepEqual(calls, [['/api/projects/a/sessions', 'POST']]);
});
