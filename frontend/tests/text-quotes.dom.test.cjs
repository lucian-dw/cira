const test = require('node:test');
const assert = require('node:assert/strict');
const { mkdirSync, mkdtempSync, rmSync } = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/', pretendToBeVisual: true });
for (const name of ['window', 'document', 'HTMLElement', 'Element', 'Node', 'localStorage', 'Event', 'MouseEvent', 'CustomEvent', 'getComputedStyle', 'MutationObserver']) global[name] = dom.window[name];
global.requestAnimationFrame = cb => setTimeout(cb, 0);
global.cancelAnimationFrame = clearTimeout;
HTMLElement.prototype.scrollIntoView = () => {};
dom.window.Range.prototype.getBoundingClientRect = () => ({ left: 40, right: 240, top: 80, bottom: 110, width: 200, height: 30 });
const React = require('react');
const { render, screen, fireEvent, waitFor, act, cleanup } = require('@testing-library/react');
const directory = path.join(__dirname, '../.cache/tests');
mkdirSync(directory, { recursive: true });
const temporary = mkdtempSync(path.join(directory, 'text-quotes-'));
require('esbuild').buildSync({
  stdin: { contents: `export {default as Composer} from './src/features/Composer.tsx';
    export {default as Conversation} from './src/features/Conversation.tsx';
    export {selectedQuote} from './src/features/textQuotes/QuoteSelection.tsx';
    export {quoteInstruction} from './src/features/textQuotes/quoteDraft.ts';`,
    resolveDir: path.join(__dirname, '..'), loader: 'tsx' },
  outfile: path.join(temporary, 'test.cjs'), bundle: true, platform: 'node', format: 'cjs',
  jsx: 'automatic', external: ['react', 'react-dom', 'react/jsx-runtime'],
});
const { Composer, Conversation, selectedQuote, quoteInstruction } = require(path.join(temporary, 'test.cjs'));
const originalFetch = global.fetch;
test.afterEach(() => { cleanup(); localStorage.clear(); window.getSelection().removeAllRanges(); global.fetch = originalFetch; });
test.after(() => { rmSync(temporary, { recursive: true, force: true }); dom.window.close(); });
const snapshot = sid => ({ metadata: { id: sid, settings_revision: 1, settings: { permission_mode: 'ask_me' } },
  session: null, turns: [], approvals: [], capabilities: { vision: true }, window: { input_limit: 10000 }, budget: {}, context: null });
const response = body => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } });
const deferred = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; };
const saved = (id, text, comment = '') => ({ id, text, comment });
const persist = (sid, quotes) => localStorage.setItem('cira.quotes.' + sid, JSON.stringify(quotes));

function select(start, end = start) {
  const range = document.createRange();
  range.setStart(start, 0);
  range.setEnd(end, end.childNodes.length);
  window.getSelection().removeAllRanges();
  window.getSelection().addRange(range);
  fireEvent(document, new Event('selectionchange'));
}

async function mount(transport = async (_url, options) => ({ ...JSON.parse(options.body), durable: true }), attachments = []) {
  const calls = [], errors = [];
  let sent = 0;
  global.fetch = async (url, options = {}) => {
    if (url.endsWith('/attachments')) return response(attachments);
    calls.push({ url, ...options });
    return response(await transport(url, options));
  };
  const tree = sid => React.createElement(React.Fragment, null,
    React.createElement('div', { 'data-quote-session': sid },
      React.createElement('div', { 'data-quote-source': 'true', 'data-testid': 'source' },
        React.createElement('p', null, '第一段研究结论'), React.createElement('p', null, 'Second paragraph.'),
        React.createElement('button', null, '复制控件')),
      React.createElement('div', { 'data-testid': 'tool' }, 'Tool log text'),
      React.createElement('div', { 'data-quote-source': 'true', 'data-testid': 'other-source' }, '另一条消息')),
    React.createElement(Composer, { key: sid, snapshot: snapshot(sid), profiles: [], apiConfigured: true,
      onError: error => errors.push(error), refresh: async () => {}, openDetail() {}, onSent: () => { sent++; } }));
  const view = render(tree('s'));
  await waitFor(() => assert.equal(screen.getByRole('button', { name: '添加聊天附件' }).disabled, false));
  return { ...view, calls, errors, get sent() { return sent; }, switch: sid => view.rerender(tree(sid)) };
}
const message = () => screen.getByRole('textbox', { name: '消息' });
const send = () => fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
async function openQuote() {
  select(screen.getByTestId('source'));
  fireEvent.click(await screen.findByRole('button', { name: '引用文本' }));
  return screen.getByRole('textbox', { name: '可选评论' });
}

test('selection preserves paragraph breaks, omits controls, and refuses logs, cross-message and other-session ranges', async () => {
  await mount();
  select(screen.getByTestId('source'));
  assert.equal(selectedQuote('s').text, '第一段研究结论\n\nSecond paragraph.');
  assert.equal(selectedQuote('other-session'), null);
  select(screen.getByTestId('tool'));
  assert.equal(selectedQuote('s'), null);
  select(screen.getByTestId('source'), screen.getByTestId('other-source'));
  assert.equal(selectedQuote('s'), null);
  select(screen.getByRole('button', { name: '复制控件' }));
  assert.equal(selectedQuote('s'), null);
});

test('selection opens an optional comment editor then adds an expandable card without changing the question', async () => {
  await mount();
  fireEvent.change(message(), { target: { value: '继续讨论这个问题' } });
  const comment = await openQuote();
  assert.equal(document.activeElement, comment);
  fireEvent.change(comment, { target: { value: '这里为什么成立？' } });
  fireEvent.click(screen.getByRole('button', { name: '添加引用' }));
  const shelf = screen.getByRole('region', { name: '待发送的引用' });
  assert.match(shelf.textContent, /这里为什么成立/);
  assert.equal(message().value, '继续讨论这个问题');
  const detail = shelf.querySelector('details');
  assert.equal(detail.open, false);
  fireEvent.click(detail.querySelector('summary'));
  assert.equal(detail.open, true);
  const quotes = JSON.parse(localStorage.getItem('cira.quotes.s'));
  assert.equal(quotes[0].comment, '这里为什么成立？');
  assert.equal(quotes[0].text, '第一段研究结论\n\nSecond paragraph.');
  assert.deepEqual(Object.keys(quotes[0]).sort(), ['comment', 'id', 'text']);
  assert.equal(screen.queryByRole('dialog', { name: '添加文本引用' }), null);
});

test('Enter can add a quote without a comment; IME Enter and Shift+Enter do not confirm', async () => {
  await mount();
  const input = await openQuote();
  fireEvent.keyDown(input, { key: 'Enter', isComposing: true });
  assert.equal(screen.queryByRole('region', { name: '待发送的引用' }), null);
  fireEvent.keyDown(input, { key: 'Enter', shiftKey: true });
  assert.ok(screen.getByRole('dialog', { name: '添加文本引用' }));
  fireEvent.keyDown(input, { key: 'Enter' });
  assert.ok(screen.getByRole('button', { name: '移除引用 1' }));
  assert.equal(JSON.parse(localStorage.getItem('cira.quotes.s'))[0].comment, '');
});

test('Escape, outside press and user scroll dismiss without adding a quote', async () => {
  await mount();
  await openQuote();
  fireEvent.keyDown(document, { key: 'Escape' });
  assert.equal(screen.queryByRole('dialog'), null);
  await openQuote();
  fireEvent.pointerDown(message());
  assert.equal(screen.queryByRole('dialog'), null);
  await openQuote();
  fireEvent.wheel(screen.getByTestId('source'));
  assert.equal(screen.queryByRole('dialog'), null);
  assert.equal(localStorage.getItem('cira.quotes.s'), null);
});

test('streaming answers can be quoted; DOM replacement and automatic scroll preserve the captured text and comment', async () => {
  global.fetch = async () => response([]);
  const tree = text => {
    const state = { ...snapshot('s'), project: { name: 'Test' }, messages: [], intents: [],
      turns: [{ turn_id: 'streaming', session_id: 's', finish_reason: null, partial_text: text, started: 1, steps: 0 }] };
    return React.createElement(React.Fragment, null,
      React.createElement(Conversation, { snapshot: state, workflow: { drafts: [], flows: [] }, connected: true,
        openDetail() {}, refresh: async () => {}, onError: assert.fail, loadOlder: async () => {}, onSetup() {}, onResult() {} }),
      React.createElement(Composer, { snapshot: state, profiles: [], apiConfigured: true,
        onError: assert.fail, refresh: async () => {}, openDetail() {}, onSent() {} }));
  };
  const view = render(tree('A partial answer already visible.'));
  const source = view.container.querySelector('.assistant-provisional[data-quote-source=true]');
  assert.equal(view.container.querySelector('.assistant-prose'), null);
  assert.ok(source, 'Streaming assistant text is admitted as a quote source');
  select(source);
  await screen.findByRole('button', { name: '引用文本' });
  view.rerender(tree('A partial answer already visible. More streamed text.'));
  window.getSelection().removeAllRanges();
  fireEvent(document, new Event('selectionchange'));
  fireEvent.scroll(view.container.querySelector('.conversation-scroll'));
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 100)); });
  fireEvent.click(screen.getByRole('button', { name: '引用文本' }));
  fireEvent.change(screen.getByRole('textbox', { name: '可选评论' }), { target: { value: 'Explain this part.' } });
  view.rerender(tree('A partial answer already visible. More streamed text. Another update.'));
  fireEvent.scroll(view.container.querySelector('.conversation-scroll'));
  assert.equal(screen.getByRole('textbox', { name: '可选评论' }).value, 'Explain this part.');
  fireEvent.click(screen.getByRole('button', { name: '添加引用' }));
  const quotes = JSON.parse(localStorage.getItem('cira.quotes.s'));
  assert.equal(quotes[0].text, 'A partial answer already visible.');
  assert.equal(quotes[0].comment, 'Explain this part.');
  assert.equal(screen.getByRole('button', { name: '发送消息' }).disabled, true);
});

test('multiple quotes restore by session and reload, with independent removal and literal preview', async () => {
  persist('s', [saved('one', '<script>alert(1)</script>', 'first'), saved('two', 'another', 'second')]);
  persist('other', [saved('other', 'another session')]);
  const view = await mount();
  assert.equal(screen.getByRole('region', { name: '待发送的引用' }).querySelector('script'), null);
  fireEvent.click(screen.getByRole('button', { name: '移除引用 1' }));
  assert.deepEqual(JSON.parse(localStorage.getItem('cira.quotes.s')).map(q => q.id), ['two']);
  view.switch('other');
  await waitFor(() => assert.match(screen.getByRole('region', { name: '待发送的引用' }).textContent, /another session/));
  view.switch('s');
  await screen.findByText('second');
  assert.equal(screen.queryByText('another session'), null);
  view.unmount();
  await mount();
  assert.ok(screen.getByText('second'));
});

test('quotes and comments send as ordinary text alongside question and attachments, then clear on matched receipt', async () => {
  persist('s', [saved('one', 'line one\n\nline two', '解释这一点')]);
  const view = await mount(undefined, [{ attachment_id: 'a', name: 'a.npy', kind: 'array' }]);
  fireEvent.change(message(), { target: { value: '比较一下。' } });
  send();
  await waitFor(() => assert.equal(view.sent, 1));
  const payload = JSON.parse(view.calls[0].body);
  assert.equal(payload.instruction, '引用 1：\n> line one\n> \n> line two\n\n评论：解释这一点\n\n比较一下。');
  assert.deepEqual(payload.attachment_ids, ['a']);
  assert.deepEqual(Object.keys(payload).sort(), ['attachment_ids', 'instruction', 'request_id', 'resume']);
  assert.equal(localStorage.getItem('cira.quotes.s'), null);
  assert.equal(message().value, '');
  assert.equal(screen.queryByRole('region', { name: '待发送的引用' }), null);
});

test('quote-only message is sendable and preserves literal command-like content inside a blockquote', async () => {
  persist('s', [saved('one', '/goal do something\n> nested quote')]);
  const view = await mount();
  assert.equal(screen.getByRole('button', { name: '发送消息' }).disabled, false);
  send();
  await waitFor(() => assert.equal(view.sent, 1));
  assert.equal(JSON.parse(view.calls[0].body).instruction, '引用 1：\n> /goal do something\n> > nested quote');
  assert.equal(quoteInstruction([], '/goal original command'), '/goal original command');
});

test('failed submission retains quotes and question in recovery card across remount', async () => {
  persist('s', [saved('one', 'retained excerpt', 'comment')]);
  const view = await mount(async () => { throw new Error('connection lost'); });
  fireEvent.change(message(), { target: { value: 'question' } });send();
  await screen.findByRole('button', { name: '核对并重试' });
  const record = JSON.parse(localStorage.getItem('cira.submission-feedback.s'));
  assert.equal(record.quotes[0].comment, 'comment');assert.equal(record.draft, 'question');
  assert.equal(localStorage.getItem('cira.quotes.s'), null);
  assert.ok(localStorage.getItem('cira.submission.s'));
  view.unmount();await mount();assert.equal(message().value, '');
  fireEvent.click(screen.getByRole('button', { name: '编辑' }));
  fireEvent.click(screen.getByRole('button', { name: '放入输入框' }));
  assert.equal(message().value, 'question');assert.ok(screen.getByText('comment'));
});

test('recovering earlier request does not consume current quote draft', async () => {
  const old = { request_id: 'old', instruction: 'earlier question', resume: false, attachment_ids: [] };
  localStorage.setItem('cira.submission.s', JSON.stringify(old));persist('s', [saved('one', 'new excerpt')]);
  const view = await mount(async () => ({ submission: { ...old, durable: true } }));
  fireEvent.click(screen.getByRole('button', { name: '核对并重试' }));
  await waitFor(() => assert.equal(view.sent, 1));
  assert.equal(view.calls[0].method, 'GET');assert.ok(localStorage.getItem('cira.quotes.s'));
});

test('new question during submission survives while sent quotes leave composer', async () => {
  persist('s', [saved('one', 'source')]);const barrier = deferred();
  const view = await mount(async (_url, options) => { await barrier.promise; return { ...JSON.parse(options.body), durable: true }; });
  send();send();fireEvent.change(message(), { target: { value: 'new question' } });
  assert.equal(screen.queryByRole('button', { name: '移除引用 1' }), null);
  const comment = await openQuote();
  fireEvent.change(comment, { target: { value: 'next comment' } });
  fireEvent.click(screen.getByRole('button', { name: '添加引用' }));
  await act(async () => barrier.resolve());await waitFor(() => assert.equal(view.sent, 1));
  assert.equal(view.calls.length, 1);assert.equal(message().value, 'new question');
  assert.equal(JSON.parse(localStorage.getItem('cira.quotes.s'))[0].comment, 'next comment');
});

test('conversation keeps provisional output gray, then files tool text under the trace and shows the confirmed answer', async () => {
  const snapshotBase = { ...snapshot('s'), project: { name: 'Test', trusted: false } };
  const opened = [];
  const step = {
    intent_id: 'i', turn_id: 'turn', group_id: 'model-1', call_id: 'call-1',
    tool: 'list_files', arguments: {}, created: 1, status: 'denied',
    result: { error: 'Project trust is required for file access' },
  };
  const mixed = {
    turn_id: 'turn', group_id: 'model-1',
    message: { role: 'assistant', text: 'Checking the files.', tool_calls: [{ id: 'call-1', name: 'list_files' }] },
  };
  const view = (text, finish, messages = [], intents = []) => React.createElement(Conversation, {
    snapshot: { ...snapshotBase, messages, intents, turns: [{
      turn_id: 'turn', partial_text: text, finish_reason: finish, started: 1, steps: intents.length,
    }] },
    workflow: { drafts: [], flows: [] }, connected: true, openDetail: value => opened.push(value),
    refresh: async () => {}, onError: assert.fail, loadOlder: async () => {}, onSetup() {}, onResult() {},
  });
  const rendered = render(view('Checking the files.', null));
  assert.match(rendered.container.querySelector('.assistant-provisional').textContent, /Checking the files/);
  assert.equal(rendered.container.querySelector('.assistant-prose'), null);

  rendered.rerender(view('Checking the files.', null, [mixed], [step]));
  assert.equal(rendered.container.querySelector('.assistant-provisional'), null);
  assert.equal(rendered.container.querySelector('.assistant-prose'), null);
  fireEvent.click(screen.getByRole('button', { name: '打开项目设置' }));
  assert.equal(opened[0].kind, 'project-settings');
  assert.equal(opened[0].data.project, snapshotBase.project);
  assert.equal(opened[0].data.openAccess, true);

  rendered.rerender(view('Final answer.', 'completed', [mixed, {
    turn_id: 'turn', group_id: 'model-2',
    message: { role: 'assistant', text: 'Final answer.', tool_calls: [] },
  }], [step]));
  assert.match(rendered.container.querySelector('.assistant-prose').textContent, /Final answer/);
  assert.equal(rendered.container.querySelector('.assistant-provisional'), null);
});
