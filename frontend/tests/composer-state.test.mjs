import test from 'node:test';
import assert from 'node:assert/strict';
import { composerState } from '../src/lib/composerState.ts';

const snapshot = (finish_reason, approvals = []) => ({
  turns: finish_reason === undefined ? [] : [{ finish_reason }],
  approvals,
});

test('a live model reply only enables steering when server steering contract exposes it', () => {
  const legacy = composerState(snapshot(null));
  assert.equal(legacy.canSubmit, false);
  assert.equal(legacy.canSteer, false);
  assert.equal(legacy.canStopReply, true);

  const steerable = composerState({
    ...snapshot(null),
    steering: { task_id: 'task-1', turn_id: 'turn-1', approval_id: null, actions: ['steer'], pending: null },
  });
  assert.equal(steerable.canSubmit, false);
  assert.equal(steerable.canSteer, true);
  assert.equal(steerable.canWithdrawSteer, false);

  const queued = composerState({
    ...snapshot(null),
    steering: {
      task_id: 'task-1',
      turn_id: 'turn-1',
      approval_id: null,
      actions: ['withdraw'],
      pending: { request_id: 'req-1', status: 'queued_steer', instruction: '先比较误差' },
    },
  });
  assert.equal(queued.canSteer, false);
  assert.equal(queued.canWithdrawSteer, true);
});

test('active-turn auto_review does not lock out steering', () => {
  const state = composerState({
    ...snapshot(null, [{ status: 'awaiting_review' }]),
    steering: { task_id: 'task-1', turn_id: 'turn-1', approval_id: null, actions: ['steer'], pending: null },
  });
  assert.equal(state.awaitingApproval, false);
  assert.equal(state.canSteer, true);
});

test('independent long-running experiment does not lock the composer', () => {
  for (const status of ['completed', 'waiting_for_experiment']) {
    const state = composerState(snapshot(status));
    assert.equal(state.canSubmit, true, status);
    assert.equal(state.canStopReply, false, status);
  }
});

test('approval remains blocking until genuinely resolved', () => {
  for (const status of ['awaiting_user', 'awaiting_review', 'approved']) {
    assert.equal(composerState(snapshot('completed', [{ status }])).canSubmit, false);
  }
  assert.equal(composerState(snapshot('waiting_approval')).canSubmit, false);
  assert.equal(composerState(snapshot('cancelled', [{status:'cancelled'}])).canSubmit, true);
});

test('empty conversation can submit without an unrelated experiment controller', () => {
  assert.deepEqual(composerState(snapshot()), {
    stopping: false,
    replying: false,
    awaitingApproval: false,
    canSubmit: true,
    canSteer: false,
    canInterrupt: false,
    canWithdrawSteer: false,
    canPromoteSteer: false,
    canRejectAndSteer: false,
    rejectApprovalId: null,
    pendingSteer: null,
    canStopReply: false,
    canResume: false,
  });
});

test('phase 2 steering actions expose interrupt, promote, and single-approval reject_and_steer', () => {
  const active = composerState({
    ...snapshot(null),
    steering: { task_id: 'task-1', turn_id: 'turn-1', approval_id: null, actions: ['steer', 'interrupt'], pending: null },
  });
  assert.equal(active.canSteer, true);
  assert.equal(active.canInterrupt, true);

  const queued = composerState({
    ...snapshot(null),
    steering: {
      task_id: 'task-1',
      turn_id: 'turn-1',
      approval_id: null,
      actions: ['withdraw', 'promote'],
      pending: { request_id: 'req-1', status: 'queued_steer', instruction: '先比较误差' },
    },
  });
  assert.equal(queued.canPromoteSteer, true);
  assert.equal(queued.canWithdrawSteer, true);
  assert.equal(queued.canInterrupt, false);

  const waiting = composerState({
    ...snapshot('waiting_approval', [{ status: 'awaiting_user' }]),
    steering: { task_id: 'task-1', turn_id: 'turn-1', approval_id: 'approval-9', actions: ['reject_and_steer'], pending: null },
  });
  assert.equal(waiting.awaitingApproval, true);
  assert.equal(waiting.canSubmit, false);
  assert.equal(waiting.canRejectAndSteer, true);
  assert.equal(waiting.rejectApprovalId, 'approval-9');
});

test('background commands stay stoppable and interrupted tasks can continue', () => {
  for (const status of ['waiting_for_command', 'waiting_for_ssh']) {
    const state = composerState(snapshot(status));
    assert.equal(state.canSubmit, true);
    assert.equal(state.canStopReply, true);
  }
  for (const status of ['step_limit', 'deadline', 'cancelled', 'interrupted', 'model_error']) {
    assert.equal(composerState(snapshot(status)).canResume, true);
  }
  assert.equal(composerState(snapshot(null)).canResume, false);
});

test('cancelled turn remains blocked until the synchronous execution has actually stopped', () => {
  const value = { ...snapshot('cancelled'), session: { status: 'stopping' } };
  assert.equal(composerState(value).canSubmit, false);
  assert.equal(composerState(value).stopping, true);
  value.session.status = 'cancelled';
  assert.equal(composerState(value).canSubmit, true);
});
