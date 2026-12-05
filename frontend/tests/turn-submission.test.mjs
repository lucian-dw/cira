import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { submitDurably, sameTurnPayload } from '../src/lib/turnSubmission.ts';
const payload = { instruction: 'Analyze this', resume: false, attachment_ids: ['old-a'] };
const receipt = p => ({ ...p, durable: true, status: 'accepted' });
const storage = () => {
  const values = new Map();
  return { getItem: k => values.get(k) ?? null, setItem: (k,v) => values.set(k,v), removeItem: k => values.delete(k) };
};
const deferred = () => { let resolve; const promise = new Promise(r => resolve = r); return { promise, resolve }; };
const pending = (s, p = payload) => s.setItem('cira.submission.s', JSON.stringify({...p, request_id: 'original'}));

test('lost accepted response reconciles the original payload without a new POST', async () => {
  const s = storage(); let accepted; const methods = [];
  const transport = async (_path, method, body) => {
    methods.push(method);
    if (method === 'POST') { accepted = receipt(body); throw Error('lost response'); }
    return { submission: accepted };
  };
  await assert.rejects(submitDurably('s', payload, transport, s, () => 'original'));
  const result = await submitDurably('s', {...payload, instruction:'new', resume:true, attachment_ids:['new-b']}, transport, s, () => assert.fail('new identity'));
  assert.deepEqual(methods, ['POST','GET']);
  assert.deepEqual(result.payload, {...payload, request_id:'original'});
  assert.equal(result.recovered, true);
  assert.equal(s.getItem('cira.submission.s'), null);
});

test('empty GET while first POST is delayed replays same identity and payload', async () => {
  const s = storage(), acceptance = deferred(); let accepted; const writes=[];
  const transport = async (_path, method, body) => {
    if (method === 'GET') return { submission: accepted ?? null };
    writes.push(structuredClone(body));
    if (writes.length === 1) {
      // The server continues after this client's response is lost.
      acceptance.promise.then(() => { accepted ??= receipt(body); });
      throw Error('timeout');
    }
    acceptance.resolve(); await acceptance.promise;
    accepted ??= receipt(body);
    return accepted;
  };
  await assert.rejects(submitDurably('s', payload, transport, s, () => 'original'));
  const result = await submitDurably('s', {...payload, instruction:'edited'}, transport, s, () => assert.fail('new identity'));
  assert.deepEqual(writes, [ {...payload,request_id:'original'}, {...payload,request_id:'original'} ]);
  assert.equal(result.receipt.request_id, 'original');
});

test('duplicate clicks share one in-flight operation and immutable payload', async () => {
  const s=storage(), barrier=deferred(); let posts=0;
  const draft=structuredClone(payload);
  const transport=async (_path,_method,body) => { posts++; await barrier.promise; return receipt(body); };
  const first=submitDurably('s',draft,transport,s,()=>'original');
  draft.attachment_ids.push('later');
  const second=submitDurably('s',{...payload,instruction:'edited'},transport,s,()=>assert.fail());
  assert.equal(first,second); barrier.resolve();
  assert.deepEqual((await first).payload.attachment_ids,['old-a']); assert.equal(posts,1);
});

test('unconfirmed, wrong identity or wrong complete payload never clears pending', async () => {
  for (const change of [{durable:false},{request_id:'wrong'},{instruction:'wrong'},{resume:true},{attachment_ids:['wrong']}]) {
    const s=storage();pending(s); const original=s.getItem('cira.submission.s');
    await assert.rejects(submitDurably('s',payload,async()=>({submission:{...receipt(JSON.parse(original)),...change}}),s,()=>assert.fail()));
    assert.equal(s.getItem('cira.submission.s'),original);
  }
});

test('complete payload comparison covers text, attachment selection and resume', () => {
  assert.equal(sameTurnPayload(payload,structuredClone(payload)),true);
  for (const change of [{instruction:'new'}, {resume:true}, {attachment_ids:[]}, {attachment_ids:['new-b']}])
    assert.equal(sameTurnPayload(payload,{...payload,...change}),false);
});

test('real HTTP lost connection, delayed acceptance and empty GET retain one identity', async t => {
  const s=storage(), delayed=deferred(), finished=deferred();
  const accepted=new Map(), writes=[]; let gets=0;
  const server=createServer(async(req,res)=>{
    if(req.method==='GET') { gets++; res.end(JSON.stringify({submission:accepted.get('original')??null})); return; }
    let raw='';for await(const chunk of req)raw+=chunk;
    const body=JSON.parse(raw);writes.push(body);
    if(writes.length===1) {
      req.socket.destroy(); await delayed.promise;
      if(!accepted.has(body.request_id))accepted.set(body.request_id,receipt(body));
      finished.resolve(); return;
    }
    if(!accepted.has(body.request_id))accepted.set(body.request_id,receipt(body));
    res.end(JSON.stringify(accepted.get(body.request_id)));
  });
  server.listen(0,'127.0.0.1');await once(server,'listening');
  t.after(()=>{ delayed.resolve();server.closeAllConnections();server.close(); });
  const base=`http://127.0.0.1:${server.address().port}`;
  const transport=async(path,method,body)=>(await fetch(base+path,{method,body:body?JSON.stringify(body):undefined})).json();
  await assert.rejects(submitDurably('s',payload,transport,s,()=>'original'));
  await submitDurably('s',{...payload,instruction:'new'},transport,s,()=>assert.fail());
  delayed.resolve();await finished.promise;
  assert.equal(gets,1); assert.equal(accepted.size,1);assert.equal(writes.length,2);assert.deepEqual(writes[0],writes[1]);
});
