const test = require('node:test');
const assert = require('node:assert/strict');
const { mkdirSync, mkdtempSync, rmSync } = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'http://localhost/', pretendToBeVisual: true,
});
for (const name of ['window', 'document', 'HTMLElement', 'Node', 'Event', 'MouseEvent', 'getComputedStyle', 'MutationObserver']) {
  global[name] = dom.window[name];
}
HTMLElement.prototype.scrollIntoView = () => {};
const React = require('react');
const { render, screen, fireEvent, cleanup } = require('@testing-library/react');
const cache = path.join(__dirname, '../.cache/tests');
mkdirSync(cache, { recursive: true });
const temp = mkdtempSync(path.join(cache, 'select-'));
require('esbuild').buildSync({
  entryPoints: [path.join(__dirname, '../src/components/ui/Select.tsx')],
  outfile: path.join(temp, 'select.cjs'), bundle: true, platform: 'node', format: 'cjs',
  jsx: 'automatic', external: ['react', 'react-dom', 'react/jsx-runtime'],
});
const Select = require(path.join(temp, 'select.cjs')).default;
test.afterEach(cleanup);
test.after(() => { rmSync(temp, { recursive: true, force: true }); dom.window.close(); });

function mount() {
  const changes = [];
  render(React.createElement(Select, {
    'aria-label': 'Research role', value: 'researcher',
    options: [
      { value: 'explorer', label: 'Explorer' },
      { value: 'researcher', label: 'Researcher' },
      { value: 'evaluator', label: 'Evaluator' },
      { value: 'unavailable', label: 'Unavailable', disabled: true },
    ],
    onValueChange: value => changes.push(value),
  }));
  return { trigger: screen.getByRole('combobox'), changes };
}
const option = name => screen.getByRole('option', { name });
const highlighted = name => option(name).classList.contains('is-active');

function assertSelected() {
  assert.equal(option('Researcher').getAttribute('aria-selected'), 'true');
  assert.ok(option('Researcher').querySelector('svg'), 'selected check stays visible');
}

test('leaving a hovered option clears its highlight without selecting it or closing the menu', () => {
  const { trigger, changes } = mount();
  fireEvent.click(trigger);
  fireEvent.pointerMove(option('Explorer'));
  assert.equal(highlighted('Explorer'), true);
  fireEvent.pointerLeave(option('Explorer'));
  assert.equal(highlighted('Explorer'), false);
  assert.equal(screen.getAllByRole('option').some(row => row.classList.contains('is-active')), false);
  assert.equal(trigger.getAttribute('aria-expanded'), 'true');
  assertSelected();
  assert.deepEqual(changes, []);
});

test('moving between options and into menu padding leaves no stale hover highlight', () => {
  const { trigger, changes } = mount();
  fireEvent.click(trigger);
  fireEvent.pointerMove(option('Explorer'));
  fireEvent.pointerLeave(option('Explorer'));
  fireEvent.pointerMove(option('Evaluator'));
  assert.equal(highlighted('Explorer'), false);
  assert.equal(highlighted('Evaluator'), true);
  fireEvent.pointerLeave(option('Evaluator'), { relatedTarget: screen.getByRole('listbox') });
  assert.equal(highlighted('Evaluator'), false);
  fireEvent.pointerMove(option('Unavailable'));
  fireEvent.click(option('Unavailable'));
  assert.equal(highlighted('Unavailable'), false);
  assert.equal(trigger.getAttribute('aria-expanded'), 'true');
  assertSelected();
  assert.deepEqual(changes, []);
});

test('keyboard navigation keeps its highlight when a pointer leaves and Enter confirms that option', () => {
  const { trigger, changes } = mount();
  trigger.focus();
  fireEvent.keyDown(trigger, { key: 'ArrowDown' });
  fireEvent.keyDown(trigger, { key: 'ArrowUp' });
  assert.equal(highlighted('Explorer'), true);
  fireEvent.pointerLeave(option('Explorer'));
  assert.equal(highlighted('Explorer'), true);
  assert.equal(trigger.getAttribute('aria-activedescendant'), option('Explorer').id);
  assert.equal(document.activeElement, trigger);
  fireEvent.keyDown(trigger, { key: 'Enter' });
  assert.deepEqual(changes, ['explorer']);
  assert.equal(screen.queryByRole('listbox'), null);
  assert.equal(document.activeElement, trigger);
});

test('keyboard navigation resumes after pointer hover leaves, including Home, End and typeahead', () => {
  const { trigger, changes } = mount();
  fireEvent.click(trigger);
  fireEvent.pointerMove(option('Explorer'));
  fireEvent.pointerLeave(option('Explorer'));
  fireEvent.keyDown(trigger, { key: 'ArrowDown' });
  assert.equal(highlighted('Researcher'), true);
  fireEvent.keyDown(trigger, { key: 'End' });
  assert.equal(highlighted('Evaluator'), true);
  fireEvent.keyDown(trigger, { key: 'Home' });
  assert.equal(highlighted('Explorer'), true);
  fireEvent.keyDown(trigger, { key: 'r' });
  assert.equal(highlighted('Researcher'), true);
  fireEvent.keyDown(trigger, { key: ' ' });
  assert.deepEqual(changes, ['researcher']);
  assert.equal(screen.queryByRole('listbox'), null);
});

test('reopening with a mouse does not retain a previous keyboard highlight, and keyboard opening restores it', () => {
  const { trigger } = mount();
  fireEvent.keyDown(trigger, { key: 'Enter' });
  fireEvent.keyDown(trigger, { key: 'Home' });
  assert.equal(highlighted('Explorer'), true);
  fireEvent.keyDown(trigger, { key: 'Escape' });
  assert.equal(screen.queryByRole('listbox'), null);
  fireEvent.click(trigger);
  assert.equal(highlighted('Explorer'), false);
  assertSelected();
  fireEvent.keyDown(trigger, { key: 'Tab' });
  assert.equal(screen.queryByRole('listbox'), null);
  fireEvent.keyDown(trigger, { key: ' ' });
  assert.equal(highlighted('Researcher'), true);
  fireEvent.pointerDown(document.body);
  assert.equal(screen.queryByRole('listbox'), null);
});
