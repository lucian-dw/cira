// Run with npm test after npm ci in frontend.
// No browser, model connection or paid API is used.
const test = require('node:test');
const assert = require('node:assert/strict');
const { mkdirSync, mkdtempSync, rmSync } = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');
const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/', pretendToBeVisual:true});
for (const name of ['window','document','HTMLElement','Node','localStorage','sessionStorage','Event','MouseEvent','CustomEvent','getComputedStyle','MutationObserver','File','Blob']) global[name] = dom.window[name];
global.requestAnimationFrame = cb => setTimeout(cb,0);
global.cancelAnimationFrame = clearTimeout;
const React = require('react');
const { render, screen, fireEvent, waitFor, cleanup, act } = require('@testing-library/react');
const cache = path.join(__dirname, '../.cache/tests');
mkdirSync(cache, { recursive: true });
const temp = mkdtempSync(path.join(cache, 'submission-'));
test.after(() => {
  rmSync(temp, { recursive: true, force: true });
  dom.window.close();
});
try {
  require('esbuild').buildSync({
    entryPoints: {
      composer: path.join(__dirname, '../src/features/Composer.tsx'),
      conversation: path.join(__dirname, '../src/features/Conversation.tsx'),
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
const Composer = require(path.join(temp, 'composer.cjs')).default;
const Conversation = require(path.join(temp, 'conversation.cjs')).default;
HTMLElement.prototype.scrollIntoView = () => {};
test.afterEach(()=>{cleanup();localStorage.clear();sessionStorage.clear();});
const old = {request_id:'old-request',instruction:'Analyze this',resume:false,attachment_ids:['old-a']};
const receipt = p => ({...p,durable:true,status:'completed'});
const response = body => new Response(JSON.stringify(body),{headers:{'Content-Type':'application/json'}});
const deferred = () => { let resolve; const promise=new Promise(r=>resolve=r); return {promise,resolve}; };
const snapshot = {metadata:{id:'s',settings:{permission_mode:'ask_me'}},session:null,turns:[],approvals:[],capabilities:{vision:true},window:{input_limit:10000},budget:{},context:null};
async function mount(transport, attachments=[], state=snapshot) {
  const calls=[],errors=[];let sent=0, refreshed=0;
  global.fetch=async(url,options={})=>{
    if(url.endsWith('/attachments'))return response(attachments);
    calls.push({url,method:options.method,body:options.body?JSON.parse(options.body):undefined});
    return response(await transport(url,options));
  };
  render(React.createElement(Composer,{snapshot:state,profiles:[],apiConfigured:true,onError:e=>errors.push(e),refresh:async()=>{refreshed++;},openDetail:()=>{},onSent:()=>sent++}), {wrapper:({children})=>React.createElement('main',null,children)});
  await waitFor(()=>assert.equal(screen.getByRole('button',{name:'添加聊天附件'}).disabled,false));
  return {calls,errors,get sent(){return sent;},get refreshed(){return refreshed;}};
}
const text = () => screen.getByRole('textbox',{name:'消息'});
const send = () => fireEvent.keyDown(text(),{key:'Enter',code:'Enter'});

test('old unresolved receipt uses explicit retry and preserves newer draft and attachment', async()=>{
  localStorage.setItem('cira.draft.s',old.instruction);
  localStorage.setItem('cira.submission.s',JSON.stringify(old));
  const view=await mount(async()=>({submission:receipt(old)}),[{attachment_id:'new-b',name:'new-b.csv',kind:'file'}]);
  assert.equal(screen.getByRole('button',{name:'发送消息'}).disabled,true);
  fireEvent.click(screen.getByRole('button',{name:'核对并重试'}));
  await waitFor(()=>assert.equal(view.sent,1));
  assert.equal(text().value,old.instruction);assert.ok(screen.getByText('new-b.csv'));
  assert.deepEqual(view.calls.map(c=>c.method),['GET']);
});

test('delayed send clears immediately, permits next draft and suppresses duplicates', async()=>{
  const barrier=deferred();
  const view=await mount(async(_url,options)=>{await barrier.promise;return receipt(JSON.parse(options.body));});
  fireEvent.change(text(),{target:{value:'first'}});send();send();
  assert.equal(text().value,'');
  assert.equal(JSON.parse(localStorage.getItem('cira.submission-feedback.s')).status,'sending');
  fireEvent.change(text(),{target:{value:'next'}});send();
  assert.equal(screen.getByRole('button',{name:'发送消息'}).disabled,true);
  await act(async()=>barrier.resolve());await waitFor(()=>assert.equal(view.sent,1));
  assert.equal(text().value,'next');assert.equal(view.calls.length,1);
});

test('sent attachments leave composer immediately and remain in recovery record', async()=>{
  const barrier=deferred();
  const view=await mount(async(_url,options)=>{await barrier.promise;return receipt(JSON.parse(options.body));},[{attachment_id:'old-a',name:'old.csv',kind:'file'}]);
  fireEvent.change(text(),{target:{value:'first'}});send();
  assert.equal(screen.queryByText('old.csv'),null);
  assert.equal(JSON.parse(localStorage.getItem('cira.submission-feedback.s')).attachments[0].name,'old.csv');
  assert.equal(screen.getByRole('button',{name:'添加聊天附件'}).disabled,false);
  fireEvent.change(text(),{target:{value:'next'}});
  await act(async()=>barrier.resolve());await waitFor(()=>assert.equal(view.sent,1));
  assert.equal(text().value,'next');
});

test('first durable receipt clears an unchanged complete draft exactly once', async()=>{
  const view=await mount(async(_url,options)=>receipt(JSON.parse(options.body)),[{attachment_id:'old-a',name:'old.csv',kind:'file'}]);
  fireEvent.change(text(),{target:{value:'first'}});send();
  await waitFor(()=>assert.equal(view.sent,1));assert.equal(text().value,'');assert.equal(screen.queryByText('old.csv'),null);
  assert.deepEqual(view.calls[0].body.attachment_ids,['old-a']);assert.equal(view.calls[0].body.resume,false);
});

test('image-only send includes image identity and supports local preview', async()=>{
  const view=await mount(async(_url,options)=>receipt(JSON.parse(options.body)),[
    {attachment_id:'plot',name:'plot.png',kind:'image',bytes:512},
  ]);
  assert.ok(screen.getByRole('button',{name:'放大查看：plot.png'}));
  assert.match(screen.getByRole('img',{name:'plot.png'}).src,/attachments\/plot\/preview$/);
  assert.equal(screen.getByRole('button',{name:'发送消息'}).disabled,false);
  send();await waitFor(()=>assert.equal(view.sent,1));
  assert.equal(view.calls[0].body.instruction,'');
  assert.deepEqual(view.calls[0].body.attachment_ids,['plot']);
});

test('image preview can open and close repeatedly without leaving a dialog', async()=>{
  const proto=dom.window.HTMLDialogElement.prototype;
  const show=proto.showModal,close=proto.close;
  proto.showModal=function(){this.setAttribute('open','');};
  proto.close=function(){this.removeAttribute('open');};
  try {
    await mount(async()=>({}),[{attachment_id:'plot',name:'plot.png',kind:'image',bytes:512}]);
    for(let i=0;i<2;i++){
      fireEvent.click(screen.getByRole('button',{name:'放大查看：plot.png'}));
      assert.ok(screen.getByRole('dialog',{name:'plot.png'}));
      fireEvent.click(screen.getByRole('button',{name:'关闭大图'}));
      assert.equal(screen.queryByRole('dialog'),null);
    }
  } finally {proto.showModal=show;proto.close=close;}
});

test('text-only model blocks image send and keeps the draft until removal', async()=>{
  const view=await mount(async(_url,options)=>receipt(JSON.parse(options.body)),[
    {attachment_id:'plot',name:'plot.png',kind:'image',bytes:512},
  ],{...snapshot,capabilities:{vision:null}});
  fireEvent.change(text(),{target:{value:'Analyze this plot'}});
  send();assert.equal(view.calls.length,0);assert.match(screen.getByRole('alert').textContent,/图片能力未确认/);
  assert.equal(text().value,'Analyze this plot');
  fireEvent.click(screen.getByRole('button',{name:'移除附件'}));
  send();await waitFor(()=>assert.equal(view.sent,1));
  assert.deepEqual(view.calls[0].body.attachment_ids,[]);
});

test('screenshot paste and drop share the existing upload path', async()=>{
  const previous=global.XMLHttpRequest;let uploads=0;
  class UploadRequest {
    upload={};status=201;open(_method,url){assert.match(url,/\/attachments$/);}setRequestHeader(){}
    send(file){this.responseText=JSON.stringify({attachment_id:`image-${++uploads}`,name:file.name,kind:'image',bytes:file.size});queueMicrotask(()=>{this.onload();this.onloadend();});}
    abort(){this.onabort();this.onloadend();}
  }
  global.XMLHttpRequest=UploadRequest;
  try {
    await mount(async(_url,options)=>receipt(JSON.parse(options.body)));
    const png=new File(['png'],'pasted.png',{type:'image/png'});
    fireEvent.paste(text(),{clipboardData:{items:[{kind:'file',getAsFile:()=>png}],files:[png],getData:()=>''}});
    await screen.findByRole('img',{name:'pasted.png'});
    await waitFor(()=>assert.equal(screen.getByRole('button',{name:'添加聊天附件'}).disabled,false));
    const dropped=new File(['png'],'dropped.png',{type:'image/png'});
    fireEvent.drop(screen.getByRole('main'),{dataTransfer:{types:['Files'],files:[dropped]}});
    await screen.findByRole('img',{name:'dropped.png'});
    assert.equal(uploads,2);
  } finally {global.XMLHttpRequest=previous;}
});

test('lost POST recovery retries original identity and protects newer draft', async()=>{
  let posts=0;
  const view=await mount(async(_url,options)=>{
    if(options.method==='GET')return {submission:null};
    if(++posts===1)throw Error('lost response');
    return receipt(JSON.parse(options.body));
  });
  fireEvent.change(text(),{target:{value:'original'}});send();
  await screen.findByRole('button',{name:'核对并重试'});
  fireEvent.change(text(),{target:{value:'new draft'}});send();
  assert.equal(view.calls.length,1);
  fireEvent.click(screen.getByRole('button',{name:'编辑'}));
  assert.equal(screen.getByRole('button',{name:'放入输入框'}).disabled,true);
  fireEvent.change(screen.getByRole('textbox',{name:'编辑消息副本'}),{target:{value:'edited copy'}});
  fireEvent.click(screen.getByRole('button',{name:'核对并重试'}));
  await waitFor(()=>assert.equal(view.sent,1));
  assert.deepEqual(view.calls.map(c=>c.method),['POST','GET','POST']);
  assert.deepEqual(view.calls[0].body,view.calls[2].body);assert.equal(text().value,'new draft');
});

test('remount retains unresolved message without automatically retrying', async()=>{
  await mount(async()=>{throw Error('offline');});
  fireEvent.change(text(),{target:{value:'original'}});send();
  await screen.findByRole('button',{name:'核对并重试'});
  cleanup();
  const reloaded=await mount(async()=>assert.fail('must not retry automatically'));
  assert.ok(screen.getByText('original'));assert.equal(text().value,'');
  assert.equal(reloaded.calls.length,0);
});

test('terminal pre-turn receipts stay visible beside unrelated null-turn user messages', ()=>{
  const submissions=['cancelled','interrupted','failed'].map((status,index)=>({...receipt(old),request_id:`receipt-${index}`,turn_id:null,status}));
  render(React.createElement(Conversation,{
    snapshot:{...snapshot,project:{name:"Test"},intents:[],messages:[{turn_id:null,message:{role:'user',content:'Imported'}}],submissions},
    workflow:{drafts:[],flows:[]},connected:true,openDetail:()=>{},refresh:async()=>{},onError:()=>{},loadOlder:async()=>{},onSetup:()=>{},onResult:()=>{},
  }));
  assert.ok(screen.getByText('请求已保存，但已取消。'));
  assert.ok(screen.getByText('请求已保存，但执行已中断。'));
  assert.ok(screen.getByText('请求已保存，但执行失败。'));
  assert.equal(screen.queryByText('请求已持久化，等待创建对话轮次。'),null);
});

test('conversation renders durable boundary text and private computation notices after reload', ()=>{
  const turn={turn_id:'waiting',session_id:'s',finish_reason:'waiting_for_configuration',
    partial_text:'草案已保存，请确认配置。',started:1,ended:2,steps:1};
  const props={snapshot:{...snapshot,project:{name:'Test'},turns:[turn],intents:[],messages:[],
    delivery_notices:[{inbox_id:'private',text:'计算已完成，外部模型分析已暂停。'}]},
    workflow:{drafts:[],flows:[]},connected:true,openDetail:()=>{},refresh:async()=>{},onError:()=>{},loadOlder:async()=>{},onSetup:()=>{},onResult:()=>{}};
  const view=render(React.createElement(Conversation,props));
  assert.ok(screen.getByText('草案已保存，请确认配置。'));
  assert.ok(screen.getByText('计算已完成，外部模型分析已暂停。'));
  view.unmount();render(React.createElement(Conversation,props));
  assert.ok(screen.getByText('草案已保存，请确认配置。'));
});

test('an approval outside the visible steps stays actionable and shows the decision returned by the server', async()=>{
  const approval={id:'approval-a',intent_id:'mcp-standalone',status:'awaiting_user',scope:null,
    body:{risk:'R1',tool:'edit_file',args:{path:'sample.py'},targets:['sample.py']}};
  global.fetch=async(url)=>response(String(url).endsWith('/decide')
    ? {...approval,status:'denied',changed:false} : {});
  render(React.createElement(Conversation,{
    snapshot:{...snapshot,project:{name:'Test'},intents:[],messages:[],approvals:[approval]},
    workflow:{drafts:[],flows:[]},connected:true,refresh:async()=>{},onError:assert.fail,
  }));
  fireEvent.click(screen.getByRole('button',{name:'批准并继续'}));
  assert.ok(await screen.findByText('已拒绝此操作'));
  assert.equal(screen.queryByRole('button',{name:'批准并继续'}),null);
});

test('unresolved message hides new-session shortcuts without submitting anything', ()=>{
  localStorage.setItem('cira.submission.s',JSON.stringify(old));
  global.fetch=async()=>assert.fail('rendering must not send or retry');
  render(React.createElement(Conversation,{
    snapshot:{...snapshot,project:{name:'Test'},intents:[],messages:[],submissions:[]},
    workflow:{drafts:[],flows:[]},connected:true,openDetail:()=>{},refresh:async()=>{},onError:()=>{},loadOlder:async()=>{},onSetup:()=>{},onResult:()=>{},
  }));
  assert.equal(screen.queryByRole('button',{name:/复现 CT 全变分/}),null);
});

test('conversation echoes before delayed response, then hands off once to server receipt', async()=>{
  const barrier=deferred();let submitted;
  const state={...snapshot,project:{name:'Test'},intents:[],messages:[],submissions:[]};
  const props={snapshot:state,workflow:{drafts:[],flows:[]},connected:true,openDetail:()=>{},refresh:async()=>{},onError:assert.fail,loadOlder:async()=>{},onSetup:()=>{},onResult:()=>{}};
  const conversation=render(React.createElement(Conversation,props));
  const view=await mount(async(_url,options)=>{submitted=JSON.parse(options.body);await barrier.promise;return receipt(submitted);});
  fireEvent.change(text(),{target:{value:'Immediate echo'}});send();
  assert.ok(screen.getByText('正在发送…'));
  assert.equal(screen.getAllByText('Immediate echo').length,1);assert.equal(text().value,'');
  fireEvent.change(text(),{target:{value:'Next draft'}});
  const accepted={...receipt(submitted),status:'accepted',turn_id:null};
  conversation.rerender(React.createElement(Conversation,{...props,snapshot:{...state,submissions:[accepted]}}));
  assert.equal(screen.getAllByText('Immediate echo').length,1);
  assert.equal(screen.queryByText('正在发送…'),null);
  assert.equal(localStorage.getItem('cira.submission.s'),null);
  await act(async()=>barrier.resolve());await waitFor(()=>assert.equal(view.sent,1));
  assert.equal(text().value,'Next draft');
  assert.equal(screen.queryByRole('region',{name:'待核对的消息'}),null);
  assert.equal(screen.getAllByText('Immediate echo').length,1);
});

test('server failure after acceptance stays execution failure despite lost POST response', async()=>{
  const barrier=deferred();let submitted;
  const state={...snapshot,project:{name:'Test'},intents:[],messages:[],submissions:[]};
  const props={snapshot:state,workflow:{drafts:[],flows:[]},connected:true,openDetail:()=>{},refresh:async()=>{},onError:()=>{},loadOlder:async()=>{},onSetup:()=>{},onResult:()=>{}};
  const conversation=render(React.createElement(Conversation,props));
  const view=await mount(async(_url,options)=>{submitted=JSON.parse(options.body);await barrier.promise;throw Error('response lost');});
  fireEvent.change(text(),{target:{value:'Already received'}});send();
  conversation.rerender(React.createElement(Conversation,{...props,snapshot:{...state,submissions:[{...receipt(submitted),status:'failed',turn_id:null}]}}));
  await act(async()=>barrier.resolve());await waitFor(()=>assert.equal(view.refreshed,1));
  assert.ok(screen.getByText('请求已保存，但执行失败。'));
  assert.equal(screen.queryByRole('region',{name:'待核对的消息'}),null);
  assert.equal(screen.getAllByText('Already received').length,1);
});

test('page reload converts saved sending to manual recovery and excludes sent attachments from new draft', async()=>{
  const pending={...old,request_id:'reload-request'};
  localStorage.setItem('cira.submission.reloaded',JSON.stringify(pending));
  localStorage.setItem('cira.submission-feedback.reloaded',JSON.stringify({payload:pending,draft:'Analyze this',quotes:[],attachments:[{attachment_id:'old-a',name:'old.csv'}],status:'sending'}));
  localStorage.setItem('cira.attachments.removed.reloaded',JSON.stringify(['old-a']));
  const state={...snapshot,metadata:{...snapshot.metadata,id:'reloaded'}};
  const view=await mount(async()=>assert.fail('reload must not retry'),[{attachment_id:'old-a',name:'old.csv',kind:'file'}],state);
  assert.ok(screen.getByRole('button',{name:'核对并重试'}));assert.equal(view.calls.length,0);
  assert.equal(screen.queryByRole('button',{name:'移除附件'}),null);
  assert.equal(JSON.parse(localStorage.getItem('cira.submission-feedback.reloaded')).status,'unknown');
});

test('copying a sent message preserves the visible lines and excludes the attachment manifest', async () => {
  const copied = [];
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: async value => { copied.push(value); } },
  });
  try {
    const text = '第一段\n\n第二段';
    const attachments = [{ attachment_id: 'sample', name: 'sample.csv' }];
    const turn = { turn_id: 'copy-turn', finish_reason: 'completed', partial_text: '收到。', started: 1, steps: 0 };
    render(React.createElement(Conversation, {
      snapshot: { ...snapshot, project: { name: 'Test' }, intents: [], turns: [turn], messages: [{
        turn_id: turn.turn_id, group_id: 'user-1',
        message: { role: 'user', text: text + '\nSelected attachments (source data):\n' + JSON.stringify(attachments) },
      }] },
      workflow: { drafts: [], flows: [] }, connected: true, openDetail() {}, refresh: async () => {}, onError: assert.fail,
    }));
    assert.ok(screen.getByRole('link', { name: 'sample.csv' }));
    fireEvent.click(screen.getByRole('button', { name: '复制消息' }));
    await screen.findByRole('button', { name: '已复制' });
    assert.deepEqual(copied, [text]);
  } finally {
    delete navigator.clipboard;
  }
});

test('active turn supports queued steering, explicit 409 draft restore, and withdraw releasing attachments', async () => {
  const activeState = {
    ...snapshot,
    turns: [{ turn_id: 'turn-1', session_id: 's', finish_reason: null, partial_text: '', started: 1, steps: 0 }],
    steering: { task_id: 'task-1', turn_id: 'turn-1', approval_id: null, actions: ['steer'], pending: null },
  };
  const view = await mount(async (_url, options) => {
    const parsed = JSON.parse(options.body);
    assert.equal(parsed.mode, 'steer');
    assert.equal(parsed.expected_task_id, 'task-1');
    assert.equal(parsed.expected_turn_id, 'turn-1');
    return { ...parsed, durable: true, status: 'queued_steer', task_id: 'task-1', turn_id: null };
  }, [{ attachment_id: 'att-1', name: 'note.csv', kind: 'file' }], activeState);
  fireEvent.change(text(), { target: { value: '先别提交实验' } });
  send();
  await waitFor(() => assert.equal(view.sent, 1));
  assert.equal(view.calls[0].body.mode, 'steer');
  assert.deepEqual(view.calls[0].body.attachment_ids, ['att-1']);

  cleanup();
  const queuedState = {
    ...activeState,
    steering: {
      task_id: 'task-1',
      turn_id: 'turn-1',
      approval_id: null,
      actions: ['withdraw'],
      pending: {
        request_id: 'steer-req-1',
        status: 'queued_steer',
        instruction: '先别提交实验',
        attachment_ids: ['att-1'],
      },
    },
  };
  localStorage.setItem('cira.attachments.removed.s', JSON.stringify(['att-1']));
  const withdrawView = await mount(async (url, options) => {
    assert.equal(options.method, 'DELETE');
    assert.match(url, /\/submissions\/steer-req-1$/);
    return { submission: { request_id: 'steer-req-1', status: 'withdrawn', durable: true } };
  }, [{ attachment_id: 'att-1', name: 'note.csv', kind: 'file' }], queuedState);
  assert.ok(screen.getByText(/已排队/));
  fireEvent.click(screen.getByRole('button', { name: '撤回' }));
  await waitFor(() => assert.equal(withdrawView.refreshed, 1));
  assert.equal(text().value, '');
  assert.deepEqual(JSON.parse(localStorage.getItem('cira.attachments.removed.s')), []);
});

test('explicit 409 steer rejection clears pending feedback and preserves editable draft', async () => {
  const activeState = {
    ...snapshot,
    turns: [{ turn_id: 'turn-1', session_id: 's', finish_reason: null, partial_text: '', started: 1, steps: 0 }],
    steering: { task_id: 'task-1', turn_id: 'turn-1', approval_id: null, actions: ['steer'], pending: null },
  };
  const errors = [];
  global.fetch = async (url, options = {}) => {
    if (url.endsWith('/attachments')) return response([]);
    if (options.method === 'POST') {
      return new Response(JSON.stringify({ error: '目标轮次已变化', code: 'target_changed' }), {
        status: 409,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    return response({});
  };
  render(React.createElement(Composer, {
    snapshot: activeState,
    profiles: [],
    apiConfigured: true,
    onError: (e) => errors.push(e),
    refresh: async () => {},
    openDetail: () => {},
    onSent: () => {},
  }), { wrapper: ({ children }) => React.createElement('main', null, children) });
  await waitFor(() => assert.equal(screen.getByRole('button', { name: '添加聊天附件' }).disabled, false));
  fireEvent.change(text(), { target: { value: '改用对比表格' } });
  send();
  await waitFor(() => assert.equal(errors.length, 1));
  assert.match(errors[0], /目标轮次已变化/);
  assert.equal(text().value, '改用对比表格');
  assert.equal(localStorage.getItem('cira.submission.s'), null);
  assert.equal(screen.queryByRole('region', { name: '待核对的消息' }), null);
});

test('phase 2 explicit interrupt button, promote button, and approval reject-and-steer send exact contracts', async () => {
  // 1) Explicit interrupt button during active turn sends mode="interrupt".
  const activeState = {
    ...snapshot,
    turns: [{ turn_id: 'turn-1', session_id: 's', finish_reason: null, partial_text: '', started: 1, steps: 0 }],
    steering: { task_id: 'task-1', turn_id: 'turn-1', approval_id: null, actions: ['steer', 'interrupt'], pending: null },
  };
  const intView = await mount(async (_url, options) => {
    const parsed = JSON.parse(options.body);
    assert.equal(parsed.mode, 'interrupt');
    assert.equal(parsed.expected_task_id, 'task-1');
    assert.equal(parsed.expected_turn_id, 'turn-1');
    assert.equal(parsed.expected_approval_id, undefined);
    return { ...parsed, durable: true, status: 'queued_interrupt', task_id: 'task-1', turn_id: null };
  }, [], activeState);
  fireEvent.change(text(), { target: { value: '立刻换方法' } });
  fireEvent.click(screen.getByRole('button', { name: /立即转向/ }));
  await waitFor(() => assert.equal(intView.sent, 1));
  assert.equal(intView.calls[0].body.mode, 'interrupt');

  // 2) Queued steer bar exposes promote button calling POST /submissions/{id}/promote.
  cleanup();
  localStorage.clear();
  sessionStorage.clear();
  const queuedState = {
    ...activeState,
    steering: {
      task_id: 'task-1',
      turn_id: 'turn-1',
      approval_id: null,
      actions: ['withdraw', 'promote'],
      pending: { request_id: 'steer-req-2', status: 'queued_steer', instruction: '排队中的修正', attachment_ids: [] },
    },
  };
  const promoteView = await mount(async (url, options) => {
    assert.equal(options.method, 'POST');
    assert.match(url, /\/submissions\/steer-req-2\/promote$/);
    return { submission: { request_id: 'steer-req-2', status: 'queued_interrupt', durable: true } };
  }, [], queuedState);
  fireEvent.click(screen.getByRole('button', { name: /立即转向/ }));
  await waitFor(() => assert.equal(promoteView.refreshed, 1));

  // 3) Waiting approval exposes explicit reject-and-steer sending expected_approval_id.
  cleanup();
  localStorage.clear();
  sessionStorage.clear();
  const approvalState = {
    ...snapshot,
    metadata: { id: 's-ap', settings: { permission_mode: 'ask_me' } },
    turns: [{ turn_id: 'turn-7', session_id: 's-ap', finish_reason: 'waiting_approval', partial_text: '', started: 1, steps: 1 }],
    approvals: [{ id: 'approval-42', intent_id: 'intent-1', status: 'awaiting_user', body: { tool: 'edit_file', risk: 'R2' } }],
    steering: { task_id: 'task-7', turn_id: 'turn-7', approval_id: 'approval-42', actions: ['reject_and_steer'], pending: null },
  };
  const rejectView = await mount(async (_url, options) => {
    const parsed = JSON.parse(options.body);
    assert.equal(parsed.mode, 'interrupt');
    assert.equal(parsed.expected_task_id, 'task-7');
    assert.equal(parsed.expected_turn_id, 'turn-7');
    assert.equal(parsed.expected_approval_id, 'approval-42');
    return { ...parsed, durable: true, status: 'accepted', task_id: 'task-7', turn_id: null };
  }, [], approvalState);
  fireEvent.change(text(), { target: { value: '不要改代码，改为只读对比' } });
  fireEvent.click(screen.getByRole('button', { name: /拒绝并转向/ }));
  await waitFor(() => assert.equal(rejectView.sent, 1));
  assert.equal(rejectView.calls[0].body.expected_approval_id, 'approval-42');
});

test('abandoned stream fragment renders notice with think blocks stripped and no copy button', async () => {
  const abandonedSnap = {
    ...snapshot,
    project: { id: 'p1', name: 'P1', root_uri: '/tmp', executor_id: 'local' },
    intents: [],
    turns: [{ turn_id: 'turn-1', session_id: 's', task_id: 'task-1', origin: 'user', finish_reason: 'preempted', partial_text: '', started: 1, steps: 1 }],
    messages: [{ seq: 1, turn_id: 'turn-1', group_id: 'turn-1-user', message: { role: 'user', text: '旧问题', tool_calls: [] } }],
    events: [
      { seq: 2, type: 'text_delta', turn_id: 'turn-1', group_id: 'turn-1-step-0', delta: '<think>隐藏思考不应展示</think>先分析第一段内容' },
      { seq: 3, type: 'stream.abandoned', turn_id: 'turn-1', group_id: 'turn-1-step-0', reason: 'user_interrupt' },
    ],
  };
  render(React.createElement(Conversation, {
    snapshot: abandonedSnap,
    workflow: { drafts: [], flows: [], stale: false, catalogError: null, refresh: async () => {}, refreshCapabilities: async () => {} },
    persona: null,
    editingDraft: null,
    focusedDraftId: null,
    draftFocusRequest: null,
    refresh: async () => {},
    onError: () => {},
    openDetail: () => {},
    openConnections: () => {},
    openEvidence: () => {},
    openProjectReport: () => {},
    loadOlder: async () => {},
    onSetup: () => {},
    onResult: () => {},
    onDraft: () => {},
    onOpenRail: () => {},
  }));
  assert.ok(screen.getByText('生成已中断，未加入模型历史'));
  assert.ok(screen.getByText(/先分析第一段内容/));
  assert.equal(screen.queryByText(/隐藏思考不应展示/), null);
  assert.equal(screen.queryByRole('button', { name: '复制回答' }), null);
});
