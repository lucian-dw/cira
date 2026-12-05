import test from 'node:test';
import assert from 'node:assert/strict';
import { uploadAttachment, imageAttachmentError, clipboardImages } from '../src/lib/attachments.ts';

const MiB = 1024 * 1024;
class UploadRequest {
  upload = {};
  status = 201;
  responseText = '{"kind":"array"}';
  open() {}
  setRequestHeader() {}
  send() { queueMicrotask(() => { this.onload(); this.onloadend(); }); }
}

test('NPZ uses the existing scientific array limit, case-insensitively', async () => {
  const original = globalThis.XMLHttpRequest;
  globalThis.XMLHttpRequest = UploadRequest;
  try {
    for (const name of ['kspace.npz', 'KSPACE.NPZ', 'image.npy']) {
      const receipt = await uploadAttachment('session', {name, size: 512 * MiB});
      assert.equal(receipt.kind, 'array');
      await assert.rejects(uploadAttachment('session', {name, size: 512 * MiB + 1}), /512 MiB/);
    }
    for (const name of ['request.json', 'archive.zip', 'data.npz.txt'])
      await assert.rejects(uploadAttachment('session', {name, size: 20 * MiB + 1}), /20 MiB/);
  } finally {
    if (original === undefined) delete globalThis.XMLHttpRequest;
    else globalThis.XMLHttpRequest = original;
  }
});

test('images have the same 5 MiB upload preflight as model input', async () => {
  const previous = globalThis.XMLHttpRequest;
  globalThis.XMLHttpRequest = UploadRequest;
  try {
    for (const name of ['result.PNG', 'photo.jpeg', 'preview.webp', 'frame.gif']) {
      await uploadAttachment('session', {name, size:5 * MiB});
      await assert.rejects(uploadAttachment('session', {name, size:5 * MiB + 1}), /5 MiB/);
    }
  } finally { globalThis.XMLHttpRequest = previous; }
});

test('image capability and count gate sends without changing scientific files', () => {
  const image = {kind:'image', bytes:1024};
  assert.equal(imageAttachmentError([image], true), '');
  for (const vision of [null, false, undefined]) assert.match(imageAttachmentError([image], vision), /未确认/);
  assert.match(imageAttachmentError(Array(5).fill(image), true), /4 张/);
  assert.match(imageAttachmentError([{...image,bytes:5 * MiB + 1}], true), /5 MiB/);
  assert.equal(imageAttachmentError([{kind:'array',bytes:512 * MiB}], false), '');
});

test('clipboard images use one source and preserve ordinary paste', () => {
  const image = {type:'image/png',name:'image.png'};
  assert.deepEqual(clipboardImages({items:[{kind:'file',getAsFile:()=>image}],files:[image]}), [image]);
  assert.deepEqual(clipboardImages({items:[],files:[image]}), [image]);
  assert.deepEqual(clipboardImages({items:[],files:[]}), []);
  assert.deepEqual(clipboardImages({items:[],files:[{type:'image/svg+xml'}]}), []);
});
