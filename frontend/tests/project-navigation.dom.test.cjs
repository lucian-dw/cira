const test = require('node:test');
const assert = require('node:assert/strict');
const { mkdirSync, mkdtempSync, rmSync } = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'http://localhost/', pretendToBeVisual: true,
});
for (const name of ['window', 'document', 'HTMLElement', 'Node', 'Event', 'MouseEvent', 'getComputedStyle', 'MutationObserver', 'innerWidth', 'innerHeight']) {
  global[name] = dom.window[name];
}
HTMLElement.prototype.scrollIntoView = () => {};
dom.window.HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
dom.window.HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); };
const React = require('react');
const { render, screen, fireEvent, cleanup } = require('@testing-library/react');
const cache = path.join(__dirname, '../.cache/tests');
mkdirSync(cache, { recursive: true });
const temp = mkdtempSync(path.join(cache, 'project-navigation-'));
require('esbuild').buildSync({
  entryPoints: [path.join(__dirname, '../src/features/ProjectNavigation.tsx')],
  outfile: path.join(temp, 'navigation.cjs'), bundle: true, platform: 'node', format: 'cjs',
  jsx: 'automatic', external: ['react', 'react-dom', 'react/jsx-runtime'],
});
const ProjectNavigation = require(path.join(temp, 'navigation.cjs')).default;
test.afterEach(cleanup);
test.after(() => { rmSync(temp, { recursive: true, force: true }); dom.window.close(); });

const project = {
  id: 'imaging', name: 'imaging-lab', root_uri: '/research/imaging-lab',
  executor_id: 'local', archived: false, pinned: false, grants: {},
};
function mount(overrides = {}) {
  const created = [];
  const cleared = [];
  const props = {
    projects: [project], byProject: {}, query: '', sid: null, archived: false,
    onSelect() {}, onCreate: id => created.push(id), onDetail() {},
    onChange() {}, onError: error => assert.fail(error),
    onClearQuery: () => cleared.push(true), ...overrides,
  };
  const view = render(React.createElement(ProjectNavigation, props));
  return { ...view, created, cleared, props };
}
const createButton = () => screen.getByRole('button', { name: '新建会话 imaging-lab' });
const projectButton = () => document.querySelector('.project-title');

test('project header creates in the correct project and the lower creation box is removed', () => {
  const { container, created, cleared } = mount();
  assert.equal(createButton().title, '新建会话');
  assert.equal(container.querySelector('.new-session'), null);
  fireEvent.click(createButton());
  assert.deepEqual(created, ['imaging']);
  assert.deepEqual(cleared, []);
  assert.equal(screen.queryByRole('dialog'), null);
});

test('creating from a collapsed project leaves it collapsed', () => {
  const { created } = mount();
  fireEvent.click(projectButton());
  assert.equal(projectButton().getAttribute('aria-expanded'), 'false');
  fireEvent.click(createButton());
  assert.deepEqual(created, ['imaging']);
  assert.equal(projectButton().getAttribute('aria-expanded'), 'false');
});

test('creating clears search while preserving the stored collapsed state', () => {
  const { props, rerender, created, cleared } = mount();
  fireEvent.click(projectButton());
  rerender(React.createElement(ProjectNavigation, { ...props, query: 'imaging' }));
  assert.equal(projectButton().getAttribute('aria-expanded'), 'true');
  fireEvent.click(createButton());
  assert.deepEqual(created, ['imaging']);
  assert.deepEqual(cleared, [true]);
  rerender(React.createElement(ProjectNavigation, props));
  assert.equal(projectButton().getAttribute('aria-expanded'), 'false');
});

test('archived view has no creation entry', () => {
  const { container } = mount({ archived: true, projects: [{ ...project, archived: true }] });
  assert.equal(screen.queryByRole('button', { name: /新建会话/ }), null);
  assert.equal(container.querySelector('.new-session'), null);
  assert.ok(screen.getByRole('button', { name: '项目操作 imaging-lab' }));
});

test('project editing remains available through the three-dot menu', () => {
  const { created } = mount();
  fireEvent.click(screen.getByRole('button', { name: '项目操作 imaging-lab' }));
  fireEvent.click(screen.getByRole('menuitem', { name: '编辑' }));
  assert.ok(screen.getByRole('dialog', { name: '编辑项目' }));
  assert.ok(screen.getByDisplayValue('imaging-lab'));
  assert.deepEqual(created, []);
});

test('right-clicking an inactive conversation copies its URL without selecting it', async () => {
  const session = { id: 'session-123', title: '未打开的会话', project_id: project.id };
  const copied = [];
  const selected = [];
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: async text => { copied.push(text); } },
  });
  try {
    mount({ byProject: { [project.id]: [session] }, onSelect: id => selected.push(id) });
    const target = screen.getByRole('button', { name: session.title });
    assert.equal(screen.queryByText('复制会话链接'), null);
    fireEvent.contextMenu(target, { clientX: 20, clientY: 40 });
    fireEvent.click(screen.getByRole('menuitem', { name: '复制会话链接' }));
    assert.deepEqual(copied, ['http://localhost/#session/session-123']);
    assert.deepEqual(selected, []);
  } finally {
    delete navigator.clipboard;
  }
});
