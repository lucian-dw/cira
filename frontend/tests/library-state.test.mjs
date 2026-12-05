import test from 'node:test';
import assert from 'node:assert/strict';
import { firstInstallHint, libraryState } from '../src/lib/libraryState.ts';

test('first install hint only appears while preparing a new environment', () => {
  for (const phase of ['prepare_python', 'create_environment', 'install_dependencies']) {
    assert.match(firstInstallHint({status:'running', environment_mode:'new', phase}), /首次安装.*耐心等待/);
    assert.equal(firstInstallHint({status:'running', environment_mode:'reuse', phase}), undefined);
  }
  for (const status of ['completed', 'failed', 'cancelled']) {
    assert.equal(firstInstallHint({status, environment_mode:'new', phase:'install_dependencies'}), undefined);
  }
  assert.equal(firstInstallHint({status:'running', environment_mode:'new', phase:'check_device'}), undefined);
  assert.equal(firstInstallHint(), undefined);
});

test('real stage and elapsed time remain visible during long installs', () => {
  const state = libraryState({status:'running', phase:'install_dependencies', started_at:100}, undefined, 260);
  assert.equal(state.detail, '安装依赖 · 已用 2 分 40 秒');
  assert.equal(state.status, 'running');
  assert.equal(libraryState({status:'running',phase:'generate_catalog',started_at:100},undefined,105).detail,'生成版本目录 · 已用 5 秒');
});
test('persistent binding restores ready; a failed update exposes its cause', () => {
  const binding = {status:'ready', checked_at:100};
  assert.equal(libraryState(undefined, binding).label, '已就绪');
  const state = libraryState({status:'failed', phase:'check_device', finished_at:200, error:'CUDA driver is unavailable'}, binding);
  assert.equal(state.status, 'failed');
  assert.equal(state.error, 'CUDA driver is unavailable');
  assert.equal(libraryState({status:'failed', finished_at:50}, binding).status, 'ready');
});
