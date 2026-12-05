import test from 'node:test';
import assert from 'node:assert/strict';
import { algorithmKey, algorithmReadiness, catalogDetailMessage, installationLibrary } from '../src/lib/imagingLibraries.ts';
import { workflowDatasetKinds, workflowMethodSupported, workflowObservationLabel } from '../src/lib/workflowSelection.ts';
import { workflowAlgorithm } from '../src/lib/algorithmNames.ts';
import { diagnosticDisplayLabel } from '../src/lib/resultPresentation.ts';
import { draftPayload } from '../src/lib/workflowState.ts';

test('three imaging domains share one installation without collapsing algorithm identities', () => {
  const domains = ['ct','mri','deconvolution'];
  assert.deepEqual(domains.map(installationLibrary), ['ct','ct','ct']);
  assert.equal(installationLibrary('usct'),'usct');
  assert.equal(new Set(domains.map(library_id=>algorithmKey({library_id,algorithm_id:'fista'}))).size,3);
});
test('import verification never advertises every method as runnable', () => {
  assert.equal(algorithmReadiness({readiness:'configured_unverified',runnable:null}),'数据与运行条件待核验');
  assert.equal(algorithmReadiness({readiness:'configured_unverified',runnable:false}),'当前条件不满足');
  assert.equal(algorithmReadiness({readiness:'not_configured'}),'环境待配置');
});
test('catalog state stays separate from environment and per-method readiness', () => {
  const unsupported = {catalog_status:'index_only', availability:'unsupported_by_active_source', runnable:false};
  assert.match(catalogDetailMessage(unsupported), /关联 imaging-lab/);
  assert.equal(algorithmReadiness(unsupported), '当前源码待升级');
  assert.equal(algorithmReadiness({availability:'dependency_missing',detail_available:true}), '需补充运行依赖');
  assert.match(catalogDetailMessage({catalog_status:'index_only',detail_available:false}),/仅内置索引.*安装或关联/);
  assert.match(catalogDetailMessage({catalog_status:'missing',detail_available:false}),/详细目录待生成/);
  assert.match(catalogDetailMessage({catalog_status:'stale',detail_available:false}),/已过期.*重新关联/);
  assert.match(catalogDetailMessage({detail_available:false}),/暂不可用/);
  assert.equal(catalogDetailMessage({catalog_status:'ready',detail_available:true}),'');
  assert.equal(catalogDetailMessage(), '');
  assert.equal(algorithmReadiness({catalog_status:'stale',detail_available:false,runnable:true}),'详细目录已过期');
  assert.equal(algorithmReadiness({catalog_status:'index_only',runnable:false}),'环境待配置');
  assert.equal(algorithmReadiness({catalog_status:'ready',detail_available:true,runnable:null}),'数据与运行条件待核验');
  assert.equal(algorithmReadiness({catalog_status:'ready',detail_available:true,runnable:false,
    availability:'dependency_missing',missing_dependencies:['torchkbnufft']}), '缺少 torchkbnufft');
});
test('imaging workflows expose only their request type and preserve evaluation representation', () => {
  assert.deepEqual(workflowDatasetKinds({library_id:'mri',dataset:{kind:'synthetic'}}),['mri_case']);
  assert.deepEqual(workflowDatasetKinds({library_id:'deconvolution'}),['deconvolution_case']);
  assert.equal(workflowObservationLabel({library_id:'mri',observation:{strategy:'existing',domain:'kspace'}}),'已有 k-space 观测');
  assert.match(workflowObservationLabel({library_id:'mri',observation:{strategy:'kwave'}}),/不兼容/);
  assert.equal(draftPayload({evaluation_mode:'complex'}).evaluation_mode,'complex');
  assert.equal(workflowMethodSupported({task_type:'calibration'}),false);
  assert.equal(workflowMethodSupported({task_types:['calibration']}),false);
  assert.equal(workflowMethodSupported({task_types:['reconstruction'],deployment_blockers:['checkpoint staging']}),false);
  assert.equal(workflowMethodSupported({task_types:['reconstruction'],missing_dependencies:['torchkbnufft']}),false);
  assert.equal(workflowMethodSupported({task_type:'blind_deconvolution'}),true);
});

test('MRI preview scope is distinct from a full complex evaluation', () => {
  const label = diagnosticDisplayLabel({representation:'magnitude',selection:{batch:0,z:4,y:'all',x:'all'},evaluation_mode:'complex'});
  assert.match(label,/预览：幅值/);
  assert.match(label,/batch=0, z=4/);
  assert.match(label,/完整复数数组/);
  assert.match(label,/预览误差仅为当前幅值切片/);
  assert.equal(diagnosticDisplayLabel(), '');
});

test('MRI sampling and deconvolution boundary variants stay distinguishable', () => {
  assert.notEqual(workflowAlgorithm('mri','cg_sense','cartesian').compact_label,workflowAlgorithm('mri','cg_sense','noncartesian').compact_label);
  assert.match(workflowAlgorithm('deconvolution','richardson_lucy','zero').label_zh,/零边界/);
  assert.match(workflowAlgorithm('deconvolution','fista','periodic').label_zh,/周期边界/);
});
