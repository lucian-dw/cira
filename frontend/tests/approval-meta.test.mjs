import test from 'node:test';
import assert from 'node:assert/strict';
import {
  APPROVAL_SCOPE_OPTIONS,
  formatApprovalEffect,
  formatApprovalExecutor,
  formatApprovalScope,
  formatApprovalStatus,
  formatApprovalTool,
  getRiskMeta,
  isApprovalPending,
  isRemoteExecutor,
} from '../src/features/conversation/approvalMeta.ts';

test('maps R0-R4 risk codes to human-readable labels and severities', () => {
  assert.deepEqual(
    ['R0', 'R1', 'R2', 'R3', 'R4'].map((code) => {
      const meta = getRiskMeta(code);
      return [meta.code, meta.label, meta.severity];
    }),
    [
      ['R0', '只读检查', 'neutral'],
      ['R1', '工作区编辑', 'info'],
      ['R2', '写入或命令执行', 'warning'],
      ['R3', '高影响变更', 'danger'],
      ['R4', '高风险系统操作', 'danger'],
    ],
  );
  assert.equal(getRiskMeta(' r2 ').code, 'R2');
  assert.equal(getRiskMeta('r3').severity, 'danger');
});

test('falls back safely for unknown or missing risk codes', () => {
  const unknown = getRiskMeta('R9');
  assert.equal(unknown.code, 'R9');
  assert.equal(unknown.severity, 'warning');
  assert.match(unknown.label, /未分级/);

  const missing = getRiskMeta(undefined);
  assert.equal(missing.code, '未分级');
  assert.equal(missing.severity, 'warning');
  assert.match(missing.label, /待核验/);
});

test('formats execution environment cleanly for local and remote hosts', () => {
  assert.equal(formatApprovalExecutor('local'), '本地工作台');
  assert.equal(formatApprovalExecutor('local', 'localhost'), '本地工作台');
  assert.equal(formatApprovalExecutor('local', '本地工作台'), '本地工作台');
  assert.equal(formatApprovalExecutor(undefined, undefined), '本地工作台');
  assert.equal(isRemoteExecutor('local', '本地工作台'), false);

  assert.equal(formatApprovalExecutor('im2'), '远程 · im2');
  assert.equal(formatApprovalExecutor('ssh:im2', '本地工作台'), '远程 · im2');
  assert.equal(formatApprovalExecutor('local', 'im2'), '远程 · im2');
  assert.equal(formatApprovalExecutor(undefined, 'remote:gpu-02'), '远程 · gpu-02');
  assert.equal(isRemoteExecutor('local', 'im2'), true);
  assert.equal(isRemoteExecutor('ssh:im2'), true);
});

test('formats approval scopes, tools, and effects cleanly', () => {
  assert.deepEqual(
    APPROVAL_SCOPE_OPTIONS.map((o) => o.value),
    ['once', 'session', 'project'],
  );
  assert.equal(formatApprovalScope('once').label, '仅允许这一次');
  assert.equal(formatApprovalScope('session').label, '本会话内同类动作免审');
  assert.equal(formatApprovalScope('project').label, '本项目内同类动作免审');
  assert.equal(formatApprovalScope(null).shortLabel, '仅这一次');

  assert.equal(formatApprovalTool('run_command'), '执行命令');
  assert.equal(formatApprovalTool('edit_file'), '编辑文件');
  assert.equal(formatApprovalEffect('read'), '只读访问');
  assert.equal(formatApprovalEffect('state', 'edit_file'), '文件写入');
  assert.equal(formatApprovalEffect('state', 'run_command'), '命令执行');
  assert.equal(formatApprovalEffect('experiment'), '科学实验执行');
});

test('formats pending and resolved approval receipt states', () => {
  assert.equal(isApprovalPending('awaiting_user'), true);
  assert.equal(isApprovalPending('awaiting_review'), true);
  assert.equal(isApprovalPending('approved'), false);
  assert.equal(isApprovalPending('denied'), false);

  const approvedOnce = formatApprovalStatus('approved', 'once');
  assert.equal(approvedOnce.resolved, true);
  assert.equal(approvedOnce.tone, 'accent');
  assert.equal(approvedOnce.label, '已批准（仅这一次）');

  const allowedSession = formatApprovalStatus('allowed', 'session');
  assert.equal(allowedSession.resolved, true);
  assert.equal(allowedSession.label, '已批准（本会话免审）');

  const denied = formatApprovalStatus('denied');
  assert.equal(denied.resolved, true);
  assert.equal(denied.tone, 'danger');
  assert.equal(denied.label, '已拒绝此操作');

  const cancelled = formatApprovalStatus('cancelled');
  assert.equal(cancelled.resolved, true);
  assert.equal(cancelled.tone, 'neutral');
  assert.equal(cancelled.label, '已取消审批');

  const expired = formatApprovalStatus('expired');
  assert.equal(expired.resolved, true);
  assert.equal(expired.tone, 'warning');
  assert.equal(expired.label, '审批已过期');
});
