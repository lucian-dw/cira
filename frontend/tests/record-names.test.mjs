import test from 'node:test';
import assert from 'node:assert/strict';
import { runLabel, workflowLabel } from '../src/lib/recordNames.ts';

test('the same run has a readable label across archive, progress and result shapes', () => {
  const run_id = 'flow-cabb770e422d44bd-r2-3-run';
  const spec = { backend: 'usct', algorithm_id: 'straight_cgls', physics_variant: 'cgls' };
  const expected = 'CGLS · 第 2 版 · 运行 3';
  assert.equal(runLabel({run_id, spec}), expected);
  assert.equal(runLabel({run_id, ...spec}), expected);
  assert.equal(runLabel({run_id, algorithm: 'straight_cgls', variant: 'cgls'}, 'usct'), expected);
  assert.equal(run_id, 'flow-cabb770e422d44bd-r2-3-run');
});
test('revision labels and unnumbered records do not expose opaque identifiers', () => {
  assert.equal(workflowLabel({id: 'flow-opaque-r4', draft_revision: 4}), '方案第 4 版');
  assert.equal(runLabel({run_id: 'ad67ce2a', algorithm_id: 'fbp', backend: 'ct'}), 'FBP');
});
