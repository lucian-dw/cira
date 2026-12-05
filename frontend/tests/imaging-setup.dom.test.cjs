const test = require('node:test');
const assert = require('node:assert/strict');
const { mkdirSync, mkdtempSync, rmSync } = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');
const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/', pretendToBeVisual:true});
for (const name of ['window','document','HTMLElement','Node','localStorage','Event','MouseEvent','getComputedStyle','MutationObserver']) global[name] = dom.window[name];
global.requestAnimationFrame = cb => setTimeout(cb,0);
global.cancelAnimationFrame = clearTimeout;
HTMLElement.prototype.scrollIntoView = () => {};
const React = require('react');
const { render, screen, within, fireEvent, waitFor, waitForElementToBeRemoved, cleanup } = require('@testing-library/react');
const cache = path.join(__dirname, '../.cache/tests');
mkdirSync(cache, {recursive:true});
const temp = mkdtempSync(path.join(cache,'imaging-'));
require('esbuild').buildSync({
  entryPoints:{library:path.join(__dirname,'../src/features/setup/LibraryStep.tsx'),workflow:path.join(__dirname,'../src/features/WorkflowPanel.tsx'),result:path.join(__dirname,'../src/features/workflows/RunCard.tsx')},
  outdir:temp,outExtension:{'.js':'.cjs'},bundle:true,platform:'node',format:'cjs',jsx:'automatic',
  external:['react','react-dom','react/jsx-runtime'],loader:{'.css':'empty'},
});
const LibraryStep = require(path.join(temp,'library.cjs')).default;
const WorkflowPanel = require(path.join(temp,'workflow.cjs')).default;
const { ResultRow } = require(path.join(temp,'result.cjs'));
const response = body => new Response(JSON.stringify(body),{headers:{'Content-Type':'application/json'}});
const algorithms = [
  {library_id:'ct',algorithm_id:'fista',variant:'parallel_2d',name:'CT FISTA'},
  {library_id:'mri',algorithm_id:'fista',variant:'cartesian',name:'MRI FISTA',description:'MRI method',runnable:null},
  {library_id:'deconvolution',algorithm_id:'fista',variant:'known_psf',name:'Deconvolution FISTA'},
  {library_id:'usct',algorithm_id:'straight_cgls',variant:'straight',name:'USCT CGLS'},
];
test.afterEach(cleanup);
test.after(()=>{rmSync(temp,{recursive:true,force:true});dom.window.close();});

test('onboarding groups three domains under one install; switching domains never mixes duplicate method IDs', async()=>{
  const calls=[];
  global.fetch=async(url,options={})=>{
    const body=options.body?JSON.parse(options.body):undefined;
    calls.push({url,body});
    return response(url.endsWith('/capabilities')?{algorithms,bindings:[],runtimes:[],sources:[],install_jobs:[]}:{id:'plan',library_id:body?.library_id,environment_mode:'new',operations:[]});
  };
  render(React.createElement(LibraryStep,{environment:{environment_id:'local'},onChange(){}}));
  await screen.findByText('imaging-lab');
  assert.equal(screen.getAllByRole('button',{name:'新建环境'}).length,4);
  fireEvent.click(screen.getByRole('button',{name:'MRI 1'}));
  fireEvent.click(screen.getByRole('button',{name:/^FISTA/}));
  assert.match(screen.getByRole('region',{name:'算法说明'}).textContent,/MRI method.*待核验/);
  fireEvent.click(screen.getByRole('button',{name:'反卷积 1'}));
  assert.equal(screen.queryByRole('region',{name:'算法说明'}),null);
  fireEvent.click(screen.getByRole('button',{name:/^FISTA/}));
  assert.doesNotMatch(screen.getByRole('region',{name:'算法说明'}).textContent,/MRI method/);
  fireEvent.click(screen.getAllByRole('button',{name:'新建环境'})[0]);
  fireEvent.click(screen.getByRole('combobox',{name:'依赖配置'}));
  fireEvent.click(screen.getByRole('option',{name:'扩散模型 · 本地权重'}));
  fireEvent.click(screen.getByRole('button',{name:'检查配置'}));
  await screen.findByRole('button',{name:'确认并安装'});
  assert.equal(calls.find(call=>call.url.endsWith('/install-plan')).body.library_id,'ct');
  assert.equal(calls.find(call=>call.url.endsWith('/install-plan')).body.profile,'diffusion');
});

test('ready shared environment leaves pending algorithm readiness explicit', async()=>{
  global.fetch=async()=>response({algorithms,bindings:[{library_id:'ct',status:'ready'}]});
  render(React.createElement(LibraryStep,{environment:{},onChange(){}}));
  await screen.findByText('imaging-lab');
  fireEvent.click(screen.getByRole('button',{name:'MRI 1'}));
  fireEvent.click(screen.getByRole('button',{name:/^FISTA/}));
  assert.match(screen.getByRole('region',{name:'算法说明'}).textContent,/数据与运行条件待核验/);
  assert.equal(screen.queryByText('已就绪'),null);
});

test('known MRI dependency names the selected environment and installation command', async()=>{
  const python='/numerical/mri/bin/python';
  const missing={library_id:'mri',algorithm_id:'cg_sense',variant:'noncartesian',
    runnable:false,availability:'dependency_missing',missing_dependencies:['torchkbnufft'],
    python_executable:python,dependency_install_command:python+' -m pip install torchkbnufft'};
  global.fetch=async()=>response({algorithms:[missing],bindings:[{library_id:'ct',status:'ready'}]});
  render(React.createElement(LibraryStep,{environment:{},onChange(){}}));
  await screen.findByText('imaging-lab');
  fireEvent.click(screen.getByRole('button',{name:'MRI 1'}));
  fireEvent.click(screen.getByRole('button',{name:/SENSE/}));
  const detail=screen.getByRole('region',{name:'算法说明'}).textContent;
  assert.match(detail,/缺少 torchkbnufft/);
  assert.ok(detail.includes('Python · '+python));
  assert.ok(detail.includes(python+' -m pip install torchkbnufft'));
  assert.match(detail,/补装后重新关联/);
  assert.doesNotMatch(detail,/数据与运行条件待核验/);
});

function mountWorkflow(library, overrides = {}) {
  const kind=library==='mri'?'mri_case':'deconvolution_case';
  const algorithm=library==='mri'?'cg_sense':'richardson_lucy';
  global.fetch=overrides.fetch ?? (async()=>response({config_schema:{properties:{}},default_parameters:{}}));
  const draft={id:`draft-${library}`,revision:1,project_id:'p',library_id:library,dataset:{kind,asset_id:'data'},observation:{strategy:'existing',domain:library==='mri'?'kspace':'image'},methods:[{algorithm_id:algorithm,variant:'default',parameters:{},run_controls:{max_iterations:20}}],seeds:[0],metric:'image.rmse',data_range:1,evaluation_mode:library==='mri'?'magnitude':'real',per_run_seconds:30,preparation_seconds:30,total_seconds:60};
  Object.assign(draft, overrides.draft);
  const controller={assets:[{id:'data',library_id:library,kind,name:'Array request'}],catalog:[{library_id:library,algorithm_id:algorithm,variant:'default',task_type:'reconstruction'},{library_id:library,algorithm_id:'espirit',variant:'default',task_type:'calibration'},{library_id:library,algorithm_id:'varnet',variant:'cartesian',task_types:['reconstruction'],implemented:true,runnable:false,deployment_blockers:['Checkpoint staging unsupported']}],environment:{},refreshCapabilities:async()=>{},upsertDraft(){},upsertFlow(){}};
  Object.assign(controller, overrides.controller);
  const props={draft,flows:[],controller,persona:'',autoEdit:true,onSetup(){},onResult(){},onDraft(){}};
  return {...render(React.createElement(WorkflowPanel,props)),props};
}
test('FTTT installs the neural profile and lets users select the compute device', async()=>{
  let plan;
  global.fetch=async(url,options={})=>{
    if(url.endsWith('/capabilities')) return response({algorithms,bindings:[]});
    plan=JSON.parse(options.body);
    return response({id:'fttt-plan',operations:[]});
  };
  render(React.createElement(LibraryStep,{environment:{environment_id:'local'},onChange(){}}));
  const card=(await screen.findByText('FTTT 首达走时层析')).closest('.library-card');
  fireEvent.click(within(card).getByRole('button',{name:'新建环境'}));
  fireEvent.click(screen.getByRole('combobox',{name:'目标设备'}));
  fireEvent.click(screen.getByRole('option',{name:'CUDA GPU'}));
  fireEvent.click(screen.getByRole('button',{name:'检查配置'}));
  await screen.findByRole('button',{name:'确认并安装'});
  assert.deepEqual([plan.library_id,plan.profile,plan.target_device],['fttt','neural','cuda']);
});

test('FTTT editor accepts a travel-time HDF5 case and displays its fixed observation domain', async()=>{
  mountWorkflow('fttt',{
    draft:{dataset:{kind:'fttt_case'},observation:{strategy:'existing',domain:'features'},methods:[{algorithm_id:'inr',variant:'inr',parameters:{},run_controls:{max_iterations:8}}]},
    controller:{catalog:[{library_id:'fttt',algorithm_id:'inr',variant:'inr'}],assets:[]},
  });
  assert.ok(screen.getByText('FTTT 实验配置'));
  assert.ok(screen.getByText('首达走时观测'));
  assert.equal(screen.getByLabelText('选择数值数据文件').accept,'.h5,.hdf5');
  assert.equal(screen.queryByText('ToF'),null);
  await waitForElementToBeRemoved(()=>screen.queryByText('读取原生参数…'));
});

test('EIT selects an electrode NPZ and evaluates voltages on the measurement mask', async()=>{
  const methods=['cem','continuum'].map(variant=>({library_id:'eit',algorithm_id:'lbfgsb_tv',variant,supported_devices:['cpu']}));
  mountWorkflow('eit',{
    draft:{dataset:{kind:'eit_case',asset_id:'eit-example'},observation:{strategy:'existing',domain:'boundary_voltage'},metric:'voltage.rmse',methods:[{...methods[0],parameters:{},run_controls:{max_iterations:5}}]},
    controller:{catalog:methods,assets:[{id:'eit-example',name:'水槽测量',kind:'eit_case',library_id:'eit'}]},
  });
  assert.ok(screen.getByText('实测边界电压'));
  assert.ok(screen.getByText('水槽测量',{selector:'strong'}));
  assert.equal(screen.getByLabelText('选择数值数据文件').accept,'.npz,.h5,.hdf5');
  assert.equal(screen.queryByText('评价动态范围'),null);
  await waitForElementToBeRemoved(()=>screen.queryByText('读取原生参数…'));
  cleanup();
  render(React.createElement(ResultRow,{row:{run_id:'eit-1',algorithm:'lbfgsb_tv',variant:'cem',evaluation_status:'valid',protocol:{metric:'voltage.rmse',region:'measurement_mask'},metrics:{'voltage.rmse':0.00012,'voltage.difference_rmse':0.00007}},flow:{plan:{library_id:'eit',metric:'voltage.rmse'}}}));
  assert.ok(screen.getByText('电压 RMSE'));
  assert.ok(screen.getByText('差分电压 RMSE'));
  assert.equal(screen.getAllByText('V').length,2);
  assert.equal(screen.queryByText('PSNR'),null);
});

test('MRI editor retains array contracts and does not expose USCT physics', async()=>{
  const {container}=mountWorkflow('mri');
  assert.ok(screen.getByText('MRI 实验配置'));
  assert.ok(screen.getByText('已有 k-space 观测'));
  assert.equal(screen.queryByText('声速图'),null);
  assert.equal(screen.queryByText('换能器数'),null);
  assert.equal(screen.queryByText('ToF'),null);
  assert.ok(screen.getByText(/mask 必须与 k-space 同形/));
  fireEvent.click(screen.getByRole('combobox',{name:'重建算法 1'}));
  const calibration=screen.getByRole('option',{name:/ESPIRiT/});
  assert.equal(calibration.getAttribute('aria-disabled'),'true');
  const varnet=screen.getByRole('option',{name:/VarNet/});
  assert.equal(varnet.getAttribute('aria-disabled'),'true');
  assert.match(varnet.textContent,/Checkpoint staging unsupported/);
  await waitForElementToBeRemoved(()=>screen.queryByText('读取原生参数…'));
  assert.ok(container.querySelector('.experiment-parameters'));
});
test('deconvolution editor separates PSF task contract from USCT data generation', async()=>{
  const {container}=mountWorkflow('deconvolution');
  assert.ok(screen.getByText('反卷积 实验配置'));
  assert.ok(screen.getByText('已有退化图像'));
  assert.ok(screen.getByText(/kernel_shape/));
  assert.equal(screen.queryByText('声速图'),null);
  assert.equal(screen.queryByText('换能器数'),null);
  assert.equal(screen.queryByText('MRI 评价表示'),null);
  await waitForElementToBeRemoved(()=>screen.queryByText('读取原生参数…'));
  assert.ok(container.querySelector('.experiment-parameters'));
});

test('successful budget-limited blind result retains separate convergence, missing reference and PSF metadata', ()=>{
  render(React.createElement(ResultRow,{row:{run_id:'run',algorithm:'blind_l0',native_execution_status:'success',evaluation_status:'unavailable',evaluation_reason:'ground_truth_unavailable',stop_reason:'max_iterations',numerical_stopping:{converged:false},native_output_artifacts:{reconstruction:{shape:[16,20],dtype:'float64',axes:['y','x'],representation:'real',scale:'native object'},psf:{shape:[3,3],dtype:'float64',axes:['kernel_y','kernel_x'],units:'dimensionless',scale:'unit-sum PSF'}}},flow:{plan:{library_id:'deconvolution'}},onResult(){}}));
  assert.ok(screen.getByText(/执行成功.*未标记收敛.*达到迭代上限/));
  assert.ok(screen.getByText('参考指标不可用'));
  assert.ok(screen.getByText('估计 PSF'));
  assert.ok(screen.getByText(/kernel_y/));
  assert.ok(screen.getByText(/unit-sum PSF/));
});

test('native flat residual statistics keep values, solver-defined names and provenance without imaginary samples', ()=>{
  render(React.createElement(ResultRow,{row:{run_id:'run-flat',algorithm:'cg_sense',observation_diagnostics:{status:'available',source:'native diagnostics',domain:'kspace',units:'solver_defined',statistics:{data_residual:1.2,normal_residual:0.004,final_objective:2.5}}},flow:{plan:{library_id:'mri'}},onResult(){}}));
  assert.match(screen.getByText('data_residual').parentElement.textContent,/1.2/);
  assert.match(screen.getByText('normal_residual').parentElement.textContent,/0.004/);
  assert.match(screen.getByText('final_objective').parentElement.textContent,/2.5/);
  assert.ok(screen.getByText(/来源：native diagnostics/));
  assert.equal(screen.queryByText(/个有效观测/),null);
  assert.equal(screen.getAllByText(/单位由求解器定义/).length,3);
});

test('USCT grouped residual statistics preserve the reported sample count and physical units', ()=>{
  render(React.createElement(ResultRow,{row:{run_id:'run-split',algorithm:'straight_cgls',observation_diagnostics:{status:'available',independently_verified:true,domain:'features',units:'s',statistics:{fit:{num_samples:12,residual_norm:0.2,relative_residual:0.1,rmse:0.02},heldout:{residual_norm:0.3,relative_residual:0.15,rmse:0.03}}}},flow:{plan:{library_id:'usct'}},onResult(){}}));
  assert.ok(screen.getByText('fit · 12 个有效观测'));
  assert.ok(screen.getByText('heldout'));
  assert.equal(screen.queryByText(/0 个有效观测/),null);
  assert.match(screen.getAllByText('residual_norm')[0].parentElement.textContent,/0.2.*s/);
  assert.match(screen.getAllByText('relative_residual')[0].parentElement.textContent,/0.1.*无量纲/);
});

test('parameter values distinguish a prepared configuration from native execution receipts', ()=>{
  const props={row:{run_id:'params',algorithm:'tv_admm',parameter_resolution:{requested:{nonnegative:null},effective:{nonnegative:null}}},flow:{plan:{library_id:'deconvolution'}},onResult(){}};
  const {rerender}=render(React.createElement(ResultRow,props));
  assert.ok(screen.getByText('配置值'));
  assert.equal(screen.queryByText('实际值'),null);
  rerender(React.createElement(ResultRow,{...props,row:{...props.row,parameter_resolution:{...props.row.parameter_resolution,effective:{nonnegative:true},origin_by_field:{nonnegative:'native_execution'},effective_source:'native effective_params after constraints and execution'}}}));
  assert.ok(screen.getByText('实际值'));
  assert.ok(screen.getByText('true'));
  assert.ok(screen.getByText('求解器执行'));
});

test('algorithm details show the deployment-specific blocker without claiming the native method is missing', async()=>{
  global.fetch=async()=>response({algorithms:[{library_id:'mri',algorithm_id:'varnet',variant:'cartesian',implemented:true,runnable:false,deployment_blockers:['VarNet checkpoint freezing and sandbox staging are not supported by this deployment']}],bindings:[{library_id:'ct',status:'ready'}]});
  render(React.createElement(LibraryStep,{environment:{},onChange(){}}));
  await screen.findByText('imaging-lab');
  fireEvent.click(screen.getByRole('button',{name:'MRI 1'}));
  fireEvent.click(screen.getByRole('button',{name:/VarNet/}));
  assert.match(screen.getByRole('region',{name:'算法说明'}).textContent,/checkpoint freezing and sandbox staging/);
  assert.match(screen.getByRole('region',{name:'算法说明'}).textContent,/当前部署尚不支持/);
});

test('uninstalled libraries show an index and acquire newly discovered methods after linking', async()=>{
  let ready=false;
  let calls=0;
  global.fetch=async()=>{
    calls++;
    return response({
      algorithms:ready
        ? [{library_id:'mri',algorithm_id:'new_solver',variant:'cartesian',display_name:'New native solver',detail_available:true,catalog_status:'ready',catalog_revision:'catalog-2'}]
        : algorithms.map(row=>({...row,detail_available:false,catalog_status:'index_only'})),
      bindings:ready?[{library_id:'ct',status:'ready'}]:[],
    });
  };
  render(React.createElement(LibraryStep,{environment:{},onChange(){}}));
  await screen.findByText('imaging-lab');
  assert.equal(screen.getAllByText(/仅内置索引；安装或关联/).length,2);
  assert.ok(screen.getByText(/CT \/ MRI \/ 反卷积 · 3 种索引方法/));
  assert.equal(screen.queryByText('环境已验证'),null);
  fireEvent.click(screen.getByRole('button',{name:'MRI 1'}));
  fireEvent.click(screen.getByRole('button',{name:/^FISTA/}));
  assert.match(screen.getByRole('region',{name:'算法说明'}).textContent,/环境待配置/);
  ready=true;
  const refresh=screen.getByRole('button',{name:'重新读取状态'});
  fireEvent.click(refresh);
  fireEvent.click(refresh);
  await screen.findByRole('button',{name:'New native solver'});
  assert.equal(calls,2);
  assert.equal(screen.queryByRole('region',{name:'算法说明'}),null);
  assert.ok(screen.getByText(/已读取当前版本的详细目录/));
  fireEvent.click(screen.getByRole('button',{name:'New native solver'}));
  assert.match(screen.getByRole('region',{name:'算法说明'}).textContent,/数据与运行条件待核验/);
});

test('stale catalog is explicit even when the linked environment was verified', async()=>{
  global.fetch=async()=>response({algorithms:algorithms.map(row=>({...row,catalog_status:'stale',detail_available:false})),bindings:[{library_id:'ct',status:'ready'}]});
  render(React.createElement(LibraryStep,{environment:{},onChange(){}}));
  await screen.findByText('imaging-lab');
  assert.equal(screen.getAllByText(/详细目录已过期；请重新关联/).length,2);
  assert.equal(screen.queryByText(/已读取当前版本的详细目录/),null);
  assert.ok(screen.getByRole('button',{name:'管理源码与环境'}));
});

test('installed git library checks upstream updates and drafts an incremental update plan reusing the environment', async()=>{
  const requests=[];
  const oldSha='5a0f353527127916d2540b31717c1fd0c542e06a';
  const newSha='abcdef1234567890abcdef1234567890abcdef12';
  global.fetch=async(url,options={})=>{
    requests.push({url,method:options.method||'GET',body:options.body?JSON.parse(options.body):null});
    if(url.endsWith('/capabilities')){
      return response({
        algorithms:algorithms.map(row=>({...row,detail_available:true,catalog_status:'ready'})),
        bindings:[{library_id:'ct',status:'ready',profile:'base',python_executable:'/opt/ct/bin/python',upstream_revision:oldSha}],
      });
    }
    if(url.endsWith('/library-updates')){
      return response({
        environment_id:'local',
        updates:{ct:{library_id:'ct',installed_revision:oldSha,latest_revision:newSha,latest_message:'Add ADMM-PnP solver',has_update:true,status:'update_available'}},
      });
    }
    if(url.endsWith('/install-plan')){
      return response({
        id:'install-upd-1',
        library_id:'ct',
        mode:'update',
        environment_mode:'reuse',
        source_path:'/support/external/ct/upstream',
        python_executable:'/opt/ct/bin/python',
        operations:['update_source','snapshot_source','sync_dependencies','verify_dependencies','discover_algorithms','check_device','generate_catalog'],
      });
    }
    return response({});
  };
  render(React.createElement(LibraryStep,{environment:{environment_id:'local',display_name:'Local'},onChange(){}}));
  await screen.findByText(/发现上游算法库更新（abcdef1）/);
  assert.ok(screen.getByText(/Add ADMM-PnP solver/));
  fireEvent.click(screen.getByRole('button',{name:'增量更新'}));
  await screen.findByRole('button',{name:'确认增量更新'});
  const planReq=requests.find(r=>r.url.endsWith('/install-plan'));
  assert.deepEqual(planReq.body,{library_id:'ct',mode:'update',target_revision:newSha,profile:'base'});
  assert.ok(screen.getByText('增量补装新增依赖'));
});

test('an empty installation index never advertises zero available methods or a read failure', async()=>{
  global.fetch=async()=>response({algorithms:[],bindings:[]});
  render(React.createElement(LibraryStep,{environment:{},onChange(){}}));
  await screen.findByText('imaging-lab');
  assert.equal(screen.queryByText(/0 种方法/),null);
  assert.equal(screen.queryByText(/暂未读到.*重新读取/),null);
  assert.equal(screen.getAllByText('安装或关联算法库后，读取当前版本的方法与参数。').length,4);
});

test('parameter editor reloads a changed catalog and never shows a stale schema', async()=>{
  let requests=0;
  let complete;
  const {props,rerender}=mountWorkflow('mri',{
    controller:{catalog:[{library_id:'mri',algorithm_id:'cg_sense',variant:'default',catalog_status:'ready',catalog_revision:'first'}]},
    fetch:async()=>{
      requests++;
      if(requests===1) return response({detail_available:true,catalog_status:'ready',config_schema:{properties:{tolerance:{type:'number',default:0.01}}}});
      return await new Promise(resolve=>{complete=()=>resolve(response({detail_available:false,catalog_status:'stale',config_schema:{properties:{tolerance:{type:'number',default:0.99}}}}));});
    },
  });
  await screen.findByText('相对收敛容差');
  const next={...props,controller:{...props.controller,catalog:props.controller.catalog.map(row=>({...row,catalog_status:'stale',catalog_revision:'second'}))}};
  rerender(React.createElement(WorkflowPanel,next));
  await waitFor(()=>assert.equal(requests,2));
  assert.equal(screen.queryByText('相对收敛容差'),null);
  assert.ok(screen.getByText('读取原生参数…'));
  complete();
  await screen.findByText(/详细目录已过期；请重新关联/);
  assert.equal(screen.queryByText('相对收敛容差'),null);
  assert.equal(screen.queryByDisplayValue('0.99'),null);
});

test('uninstalled parameter details explain the required setup instead of inventing defaults', async()=>{
  mountWorkflow('mri',{fetch:async()=>response({catalog_status:'index_only',detail_available:false})});
  await screen.findByText(/仅内置索引；安装或关联/);
  assert.equal(screen.queryByText('更多算法参数'),null);
  assert.ok(!screen.queryByText('读取原生参数…'));
});


test('workflow choices use native labels for methods absent from the bundled presentation names', async()=>{
  mountWorkflow('mri',{controller:{catalog:[{library_id:'mri',algorithm_id:'new_solver',variant:'default',display_name:'New native solver',task_types:['reconstruction'],catalog_status:'ready',catalog_revision:'new'}]}});
  fireEvent.click(screen.getByRole('combobox',{name:'重建算法 1'}));
  const option=screen.getByRole('option',{name:'New native solver'});
  assert.notEqual(option.getAttribute('aria-disabled'),'true');
  await waitFor(()=>assert.ok(!screen.queryByText('读取原生参数…')));
});

test('dataset defaults are displayed for review before the editor confirms a changed evaluation', async()=>{
  const calls=[];
  let mounted;
  mounted=mountWorkflow('mri',{
    draft:{id:'draft-evaluation-defaults',evaluation_overrides:[]},
    controller:{
      assets:[{id:'new',library_id:'mri',kind:'mri_case',name:'Phase-sensitive request'}],
      upsertDraft(saved){
        mounted.props.draft=saved;
        mounted.rerender(React.createElement(WorkflowPanel,mounted.props));
      },
    },
    fetch:async(url,options={})=>{
      const body=options.body?JSON.parse(options.body):undefined;
      calls.push({url,body});
      if(options.method==='PATCH') return response({...mounted.props.draft,...body,revision:2,data_range:4,evaluation_mode:'complex'});
      if(url.endsWith('/confirm')) return response({id:'flow-defaults'});
      return response({config_schema:{properties:{}},default_parameters:{}});
    },
  });
  await waitFor(()=>assert.ok(!screen.queryByText('读取原生参数…')));
  fireEvent.click(screen.getByRole('combobox',{name:'数据文件'}));
  fireEvent.click(screen.getByRole('option',{name:'Phase-sensitive request'}));
  fireEvent.click(screen.getByRole('button',{name:'检查并运行'}));
  await screen.findByText(/已按数据文件更新未手动指定的评价设置/);
  assert.equal(calls.filter(call=>call.url.endsWith('/confirm')).length,0);
  assert.deepEqual(calls.find(call=>call.body?.dataset).body.evaluation_overrides,[]);
  assert.equal(mounted.container.querySelector('input[name="data_range"]').value,'4');
  assert.match(screen.getByRole('combobox',{name:'MRI 评价表示',hidden:true}).textContent,/复数/);
  fireEvent.click(screen.getByRole('button',{name:'检查并运行'}));
  await waitFor(()=>assert.equal(calls.filter(call=>call.url.endsWith('/confirm')).length,1));
  assert.equal(calls.find(call=>call.url.endsWith('/confirm')).body.revision,2);
});

test('explicit editor changes survive dataset selection even when restored to the original values', async()=>{
  let saved;
  const {props,container}=mountWorkflow('mri',{
    draft:{id:'draft-evaluation-explicit',evaluation_overrides:[]},
    controller:{assets:[{id:'new',library_id:'mri',kind:'mri_case',name:'Other request'}]},
    fetch:async(url,options={})=>{
      if(options.method==='PATCH') {
        saved=JSON.parse(options.body);
        return response({...props.draft,...saved,revision:2});
      }
      return response(url.endsWith('/confirm')?{id:'flow-explicit'}:{config_schema:{properties:{}},default_parameters:{}});
    },
  });
  await waitFor(()=>assert.ok(!screen.queryByText('读取原生参数…')));
  const range=container.querySelector('input[name="data_range"]');
  fireEvent.change(range,{target:{value:'2'}});
  fireEvent.change(range,{target:{value:'1'}});
  fireEvent.click(screen.getByRole('combobox',{name:'数据文件'}));
  fireEvent.click(screen.getByRole('option',{name:'Other request'}));
  fireEvent.click(screen.getByRole('button',{name:'检查并运行'}));
  await waitFor(()=>assert.ok(saved));
  assert.equal(saved.data_range,1);
  assert.deepEqual(saved.evaluation_overrides,['data_range']);
  assert.equal(screen.queryByText(/已按数据文件更新未手动指定/),null);
});
