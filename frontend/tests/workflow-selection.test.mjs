import test from 'node:test';
import assert from 'node:assert/strict';
import { selectWorkflowDataset, selectWorkflowMethod } from '../src/lib/workflowSelection.ts';

test('Born selection retains the attachment and requests real waveform acquisition', () => {
  const draft = {dataset:{kind:'nbpslice2d',asset_id:'uploaded'}, observation:{strategy:'surrogate_tof',domain:'features'},methods:[{algorithm_id:'bent_ray_gn'}]};
  const result = selectWorkflowMethod(draft,0,{algorithm_id:'born',variant:'wkb',required_observation_domains:['frequency']}, {kwave_path:'/kwave',matlab_executable:'/matlab'});
  assert.equal(result.observation.strategy,'kwave');
  assert.equal(result.observation.domain,'frequency');
  assert.equal(result.observation.kwave_path,'/kwave');
  assert.equal(draft.dataset.asset_id,'uploaded');
  assert.equal(draft.observation.strategy,'surrogate_tof');
});

test('FWI uses the linked runtime and preserves existing frequency observations', () => {
  const draft = {dataset:{kind:'case',asset_id:'case'},observation:{strategy:'existing',domain:'frequency'},methods:[{algorithm_id:'born'}]};
  const result = selectWorkflowMethod(draft,0,{algorithm_id:'fwi_wust',supported_devices:['cuda'],required_observation_domains:['frequency']},{runtime_root:'/wust',matlab_executable:'/matlab'});
  assert.equal(result.methods[0].device,'cuda');
  assert.equal(result.observation.strategy,'existing');
  assert.equal(result.methods[0].runtime_root,'/wust');
  assert.equal(result.methods[0].matlab_executable,'/matlab');
});

test('CT data and closed-form switching keep the projection and restore the iteration control', () => {
  const draft = {library_id:'ct',dataset:{kind:'synthetic'},observation:{strategy:'surrogate_tof',domain:'features'},methods:[{algorithm_id:'cgls',run_controls:{max_iterations:7}}, {algorithm_id:'sirt',parameters:{relaxation:.2}}]};
  Object.assign(draft, selectWorkflowDataset(draft, 'ct_case', [{library_id:'ct',kind:'ct_case',id:'registered'}]));
  assert.deepEqual(draft.observation,{strategy:'existing',domain:'line_integral'});
  assert.equal(draft.dataset.asset_id,'registered');
  Object.assign(draft,selectWorkflowMethod(draft,0,{algorithm_id:'fbp',iteration_unit:'closed_form_reconstruction'},{}));
  assert.equal(draft.methods[0].run_controls.max_iterations,undefined);
  assert.equal(selectWorkflowMethod(draft,0,{algorithm_id:'cgls'},{}).methods[0].run_controls.max_iterations,20);
  assert.equal(draft.methods[1].parameters.relaxation,.2);
});

test('existing case selection records Born domain without relabeling the asset', () => {
  const draft={library_id:'usct',dataset:{kind:'case',asset_id:'tof'},observation:{strategy:'existing',domain:'features'},methods:[{algorithm_id:'straight_cgls'}]};
  const result=selectWorkflowMethod(draft,0,{algorithm_id:'born',required_observation_domains:['frequency']},{});
  assert.deepEqual(result.observation,{strategy:'existing',domain:'frequency'});
  assert.equal(draft.dataset.asset_id,'tof');
});

test('MRI and deconvolution select registered array requests without USCT observation defaults', () => {
  for (const [library, kind, domain] of [['mri', 'mri_case', 'kspace'], ['deconvolution', 'deconvolution_case', 'image']]) {
    const draft = {library_id:library,dataset:{kind:'case'},observation:{strategy:'surrogate_tof',domain:'features'}};
    const result = selectWorkflowDataset(draft, kind, [
      {library_id:library,kind,id:'private',visibility:'private_test'},
      {library_id:'usct',kind,id:'wrong-domain'},
      {library_id:library,kind,id:'request'},
    ]);
    assert.deepEqual(result.observation,{strategy:'existing',domain});
    assert.equal(result.dataset.asset_id,'request');
    assert.equal(draft.observation.strategy,'surrogate_tof');
  }
});
