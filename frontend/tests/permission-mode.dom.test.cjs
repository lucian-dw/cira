const test = require('node:test');
const assert = require('node:assert/strict');
const { mkdirSync, mkdtempSync, rmSync } = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'http://localhost/', pretendToBeVisual: true,
});
for (const name of ['window', 'document', 'HTMLElement', 'Node', 'localStorage', 'Event', 'MouseEvent', 'getComputedStyle', 'MutationObserver']) {
  global[name] = dom.window[name];
}
global.requestAnimationFrame = cb => setTimeout(cb, 0);
global.cancelAnimationFrame = clearTimeout;
HTMLElement.prototype.scrollIntoView = () => {};
const React = require('react');
const { render, screen, fireEvent, waitFor, act, cleanup } = require('@testing-library/react');
const cache = path.join(__dirname, '../.cache/tests');
mkdirSync(cache, { recursive: true });
const temp = mkdtempSync(path.join(cache, 'permission-mode-'));
require('esbuild').buildSync({
  entryPoints: [path.join(__dirname, '../src/features/Composer.tsx')],
  outfile: path.join(temp, 'composer.cjs'), bundle: true, platform: 'node', format: 'cjs',
  jsx: 'automatic', external: ['react', 'react-dom', 'react/jsx-runtime'],
});
const Composer = require(path.join(temp, 'composer.cjs')).default;
const originalFetch = global.fetch;
test.afterEach(() => { cleanup(); localStorage.clear(); global.fetch = originalFetch; });
test.after(() => { rmSync(temp, { recursive: true, force: true }); dom.window.close(); });
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
const metadata = (mode = 'ask_me', revision = 1) => ({ id: 's', settings_revision: revision, settings: { permission_mode: mode } });
const snapshot = (mode, revision) => ({ metadata: metadata(mode, revision), session: null, turns: [], approvals: [], capabilities: { vision: true }, window: { input_limit: 10000 }, budget: {}, context: null });
const response = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
async function mount(initialMode = 'ask_me') {
  const saved = deferred(), refreshed = deferred(), errors = [], writes = [];
  let refreshes = 0;
  global.fetch = async (url, options = {}) => {
    if (url.endsWith('/attachments')) return response([]);
    assert.equal(url, '/api/sessions/s/permissions');
    assert.equal(options.method, 'POST');
    writes.push(JSON.parse(options.body));
    return saved.promise;
  };
  const props = {
    snapshot: snapshot(initialMode, 1), profiles: [], apiConfigured: true, onError: e => errors.push(e),
    refresh: () => { refreshes++; return refreshed.promise; }, openDetail() {}, onSent() {},
  };
  const view = render(React.createElement(Composer, props));
  await waitFor(() => assert.equal(screen.getByRole('button', { name: '添加聊天附件' }).disabled, false));
  return { ...view, props, saved, refreshed, errors, writes, get refreshes() { return refreshes; } };
}
const trigger = mode => screen.getByRole('button', { name: '权限模式：' + mode });
function chooseAuto() {
  fireEvent.click(trigger('ask_me'));
  fireEvent.click(screen.getByRole('menuitemradio', { name: /Auto-review/ }));
}

test('mode changes only after save succeeds and closes without waiting for a slow snapshot', async () => {
  const view = await mount();
  chooseAuto();
  assert.ok(trigger('ask_me'));
  assert.equal(screen.getByRole('menuitemradio', { name: /Auto-review/ }).disabled, true);
  await act(async () => view.saved.resolve(response(metadata('auto_review', 2))));
  assert.ok(trigger('auto_review'));
  assert.equal(screen.queryByRole('menu'), null);
  assert.equal(view.refreshes, 1);
  assert.deepEqual(view.writes, [{ permission_mode: 'auto_review', confirmed: false }]);
  fireEvent.click(trigger('auto_review'));
  assert.equal(screen.getByRole('menuitemradio', { name: /Auto-review/ }).getAttribute('aria-checked'), 'true');
  assert.equal(screen.getByRole('menuitemradio', { name: /Ask-me/ }).disabled, false);
  view.rerender(React.createElement(Composer, { ...view.props, snapshot: snapshot('ask_me', 1) }));
  assert.ok(trigger('auto_review'), 'a stale snapshot must not undo the receipt');
  view.rerender(React.createElement(Composer, { ...view.props, snapshot: snapshot('ask_me', 3) }));
  assert.ok(trigger('ask_me'), 'a newer server revision is authoritative');
  await act(async () => view.refreshed.resolve());
});

test('save failure keeps the old mode and menu and reports the error without refreshing', async () => {
  const view = await mount();
  chooseAuto();
  await act(async () => view.saved.resolve(response({ error: '权限保存失败' }, 500)));
  assert.ok(trigger('ask_me'));
  assert.ok(screen.getByRole('menu'));
  assert.equal(view.refreshes, 0);
  assert.match(view.errors[0], /权限保存失败/);
  assert.equal(screen.getByRole('menuitemradio', { name: /Auto-review/ }).disabled, false);
});

test('a background refresh failure does not undo the confirmed mode or block the menu', async () => {
  const view = await mount();
  chooseAuto();
  await act(async () => view.saved.resolve(response(metadata('auto_review', 2))));
  await act(async () => view.refreshed.reject(Error('刷新失败')));
  assert.ok(trigger('auto_review'));
  assert.equal(screen.queryByRole('menu'), null);
  assert.match(view.errors[0], /刷新失败/);
});

test('Full access still requires explicit risk confirmation before saving', async () => {
  const view = await mount();
  fireEvent.click(trigger('ask_me'));
  fireEvent.click(screen.getByRole('menuitemradio', { name: /Full access/ }));
  assert.ok(screen.getByRole('alertdialog', { name: '确认 Full access' }));
  assert.equal(screen.getByRole('button', { name: '确认开启' }).disabled, true);
  assert.deepEqual(view.writes, []);
  fireEvent.click(screen.getByRole('checkbox', { name: '我了解风险并同意授权自动执行' }));
  fireEvent.click(screen.getByRole('button', { name: '确认开启' }));
  assert.ok(trigger('ask_me'));
  assert.deepEqual(view.writes, [{ permission_mode: 'full_access', confirmed: true }]);
  await act(async () => view.saved.resolve(response(metadata('full_access', 2))));
  assert.ok(trigger('full_access'));
  assert.equal(screen.queryByRole('alertdialog'), null);
  assert.equal(screen.queryByRole('menu'), null);
  await act(async () => view.refreshed.resolve());
});


test('returning to Ask-me also updates immediately after the server confirms it', async () => {
  const view = await mount('auto_review');
  fireEvent.click(trigger('auto_review'));
  fireEvent.click(screen.getByRole('menuitemradio', { name: /Ask-me/ }));
  assert.ok(trigger('auto_review'));
  await act(async () => view.saved.resolve(response(metadata('ask_me', 2))));
  assert.ok(trigger('ask_me'));
  assert.equal(screen.queryByRole('menu'), null);
  assert.deepEqual(view.writes, [{ permission_mode: 'ask_me', confirmed: false }]);
  await act(async () => view.refreshed.resolve());
});
