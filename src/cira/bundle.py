"""Portable synthetic/public research bundles and clean-workspace replay."""
import copy
import json
from pathlib import Path
import shutil
import uuid
from .config import Settings, write_json
from .models import RunProposal, RunSpec, StudySpec
from .provenance import selected_input_identities
from .backends.imaging import provider_id


def _input_contract(run):
    """Compare consumed inputs, allowing only documented bundle relocation.

    The CT catalog is a selector, not numerical input: export rewrites its one
    selected path. Its selected case ID, arrays and case.json remain identical.
    Parameter templates and their resolution history are replaced by the frozen
    canonical parameters, which are checked separately.
    """
    inputs = copy.deepcopy(run.inputs)
    for key in ('source', 'parameters', 'algorithm_parameters', 'parameter_origins',
                'parameter_resolution', 'iteration_unit', 'test_source', 'test_source_identity'):
        inputs.pop(key, None)
    inputs.pop('model_resource_paths', None)
    inputs.pop('model_resource_root', None)
    resources = inputs.get('model_resources', {})
    for resource in resources.values():
        resource.pop('path', None)
        resource['files'] = [{key: value for key, value in item.items() if key != 'path'}
                             for item in resource['files']]
    inputs.pop('input_identities', None)
    identities = selected_input_identities(run)
    if run.backend != 'fake' and not identities:
        raise ValueError('Native replay requires frozen input identities: ' + run.run_id)
    inputs['input_identities'] = [
        {key: value for key, value in identity.items() if key != 'path'}
        for identity in identities
    ]
    binding = inputs.get('backend_binding')
    if run.backend != 'fake' and not (binding or {}).get('source_manifest', {}).get('sha256'):
        raise ValueError('Native replay requires a frozen source snapshot: ' + run.run_id)
    if binding:
        for key in ('source_path', 'source_checkout', 'python_executable'):
            binding.pop(key, None)
        binding['source_manifest'].pop('path', None)
    return inputs


def _frozen_case(runs):
    """Recover shared case settings without leaking one method's parameters.

    Native normalization may omit iteration controls for a closed-form method.
    Merge only compatible controls and validate every regenerated run later.
    USCT's run-derived time limit is regenerated from each frozen run's seconds.
    """
    case = copy.deepcopy(runs[0].inputs)
    expected = _input_contract(runs[0])
    expected.pop('run_controls', None)
    catalog = expected.get('backend_binding', {}).get('catalog_snapshot')
    if catalog:
        catalog.pop('algorithms')
    contracts = {}
    controls = {}
    derived_time = all(run.backend == 'usct' and
                       run.inputs.get('run_controls', {}).get('max_elapsed_s') == run.seconds
                       for run in runs)
    for run in runs:
        current = _input_contract(run)
        current_controls = current.pop('run_controls', {})
        catalog = current.get('backend_binding', {}).get('catalog_snapshot')
        if catalog:
            for row in catalog.pop('algorithms'):
                key = row['library_id'], row['algorithm_id'], row['variant']
                if key in contracts and contracts[key] != row:
                    raise ValueError('Incompatible frozen capability contract: ' + '/'.join(key))
                contracts[key] = row
        if current != expected:
            raise ValueError('Incompatible frozen inputs for shared case: ' + run.case_id)
        if derived_time:
            current_controls.pop('max_elapsed_s', None)
        for name, value in current_controls.items():
            if name in controls and controls[name] != value:
                raise ValueError('Incompatible fixed run control: ' + name)
            controls[name] = value
    for key in ('algorithm_parameters', 'parameter_origins', 'parameter_resolution', 'iteration_unit',
                'test_source', 'test_source_identity'):
        case.pop(key, None)
    case['parameters'] = {}
    case['run_controls'] = controls
    if contracts:
        case['backend_binding']['catalog_snapshot']['algorithms'] = list(contracts.values())
    return case


def _replay_requests(spec, runs, aliases=None):
    """Pure normalization of saved runs; never widen agent parameter permission."""
    study = spec.model_copy(deep=True)
    first = runs[0]
    fixed_fields = ('backend', 'algorithm', 'algorithm_id', 'physics_variant',
                    'case_id', 'seed', 'evaluation')
    for field in fixed_fields:
        if any(getattr(run, field) != getattr(first, field) for run in runs):
            raise ValueError('Incompatible fixed replay configuration: ' + field)
        setattr(study, field, copy.deepcopy(getattr(first, field)))
    tunable_fields = {(aliases or {}).get(key, key) for key in study.policy.parameters}
    fixed = [{key: value for key, value in run.parameters.items()
              if key not in tunable_fields} for run in runs]
    if any(parameters != fixed[0] for parameters in fixed):
        raise ValueError('Incompatible fixed replay parameters; split the study or resolve its legacy aliases')
    study.baseline_parameters = copy.deepcopy(fixed[0])
    study.candidate_code_revision = None  # Each proposal restores its own frozen revision.
    study.contract_id = study.contract_revision = None
    study.research_intent = 'reproduce'
    study.research_mode = 'sequential'
    study.policy.max_runs = len(runs)
    study.policy.total_seconds = sum(run.seconds for run in runs)
    study.policy.final_test_reserved = False
    study.policy.ledger_version = 'elapsed-v2'
    proposals = []
    for run in runs:
        # Saved request keys preserve approved aliases, while canonical values
        # take precedence when the policy already uses canonical names.
        requested = (run.request_identity or {}).get('parameters', {})
        unresolved = study.policy.parameters.keys() - run.parameters.keys() - requested.keys()
        if run.backend != 'fake' and unresolved:
            raise ValueError('Native replay cannot recover omitted policy fields without their saved request (including aliases): '
                             + ', '.join(sorted(unresolved)))
        parameters = {key: run.parameters[key] if key in run.parameters else requested[key]
                      for key in study.policy.parameters if key in run.parameters or key in requested}
        proposals.append(RunProposal(
            run_id=run.run_id, parameters=copy.deepcopy(parameters), seconds=run.seconds, seed=run.seed,
            candidate_revision=run.candidate_code_revision,
            resources=run.resources.model_copy(deep=True) if run.resources else None,
            design={'hypothesis_id':'bundle-replay', 'intent':'reproduce',
                    'expected_observations':['Reproduce frozen numerical result within tolerance'],
                    'comparison_plan':'Compare with bundle evidence/' + run.run_id, 'fidelity':'pilot'}))
    return study, proposals


def _assert_replay_equivalent(original, regenerated):
    fields = ('backend', 'algorithm', 'algorithm_id', 'physics_variant',
              'candidate_code_revision', 'case_id', 'parameters', 'native_config',
              'seed', 'seconds', 'evaluation', 'resources')
    different = [field for field in fields if getattr(original, field) != getattr(regenerated, field)]
    if _input_contract(original) != _input_contract(regenerated):
        different.append('inputs/source identity')
    if original.backend != 'fake' and original.versions.get(original.backend) != regenerated.versions.get(original.backend):
        different.append('backend version')
    if different:
        raise ValueError('Replay configuration drift for ' + original.run_id + ': ' + ', '.join(different))


def _imaging_files(source, backend):
    """Approve declared archive members before copying any source data."""
    import zipfile
    from collections import Counter
    from .resources.imaging_data import read_request, array_path

    request = read_request(source, backend)
    references = list(request['inputs'].values())
    if request.get('evaluation'):
        references.append(request['evaluation']['reference'])
    files, keys = {}, {}
    for reference in references:
        relative = Path(reference['path'])
        if relative.is_absolute():
            raise ValueError('Portable imaging bundles require relative array references; prepare a workflow dataset first')
        original = array_path(reference, source.parent)
        files[relative] = original
        if original.suffix.lower() == '.npz':
            keys.setdefault(original, set()).add(reference['key'])
    for original, references in keys.items():
        with zipfile.ZipFile(original) as archive:
            members = Counter(archive.namelist())
        duplicates = [name for name, count in members.items() if count > 1]
        if duplicates:
            raise ValueError(f'{original.name} contains duplicate NPZ members: {", ".join(duplicates)}. '
                             'Create a new archive with unique member names before exporting.')
        declared = set()
        for key in references:
            # NumPy prefers an exact ZIP member, then tries the .npy suffix.
            member = key if key in members else key + '.npy'
            if member not in members:
                raise ValueError(f'{original.name}: NPZ reference {key!r} does not identify a member')
            declared.add(member)
        extra = members.keys() - declared
        if extra:
            raise ValueError(f'{original.name} contains undeclared NPZ members: {", ".join(sorted(extra))}. '
                             'Prepare a normalized workflow dataset, then create a new experiment and bundle.')
    return files


def _copy_case(settings,case,backend,target):
    """Export only the selected numerical input, not its surrounding directory."""
    source=settings.input_path(case['source'])
    files = _imaging_files(source, backend) if backend in {'mri', 'deconvolution'} else {}
    target.mkdir(parents=True)
    if backend=='ct':
        from .backends.staging import ct_source
        arrays,_=ct_source(case,settings.data_root)
        (target/'case').mkdir()
        shutil.copy2(arrays,target/'case/arrays.h5')
        shutil.copy2(arrays.parent/'case.json',target/'case/case.json')
        write_json(target/'catalog.json',{'cases':[{'case_id':case['native_case_id'],'path':'case'}]})
        return 'catalog.json'
    if backend in {'mri', 'deconvolution'}:
        # Preserve frozen bytes and request identity after checking the member scope.
        for relative, original in files.items():
            copied = (target / relative).resolve()
            if not copied.is_relative_to(target.resolve()):
                raise ValueError('Imaging bundle reference escapes its case directory')
            copied.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, copied)
    shutil.copy2(source,target/source.name)
    return source.name


def _verify_bundle_files(root):
    from .backends.io import contained
    from .provenance import file_identity

    manifest = root / 'bundle-files.json'
    entries = json.loads(contained(manifest, root).read_text(encoding='utf-8'))['files'] if manifest.exists() else []
    bundle_identity = None
    for entry in entries:
        path = (root / entry['path']).resolve()
        if not path.is_relative_to(root) or not path.is_file() or file_identity(path)['content_id'] != entry['sha256']:
            raise ValueError('Bundle file identity mismatch: ' + entry['path'])
        if path == root / 'bundle.json':
            bundle_identity = entry['sha256']
    return bundle_identity or file_identity(contained(root / 'bundle.json', root))['content_id']


def _bundle_directory(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_dir():
        raise ValueError('Missing directory or path escaping bundle: ' + str(relative))
    return path


def export_bundle(service,study_ids,destination):
    from .knowledge.cards import Knowledge
    from .provenance import read_contract
    destination=Path(destination).resolve()
    checked_requests = set()
    for sid in study_ids:
        study = service.store.spec(sid)
        if study.backend not in {'mri', 'deconvolution'}:
            continue
        cases = [RunSpec.model_validate_json(job['spec']).inputs for job in service.store.jobs(sid)]
        for case in cases or [service.settings.cases[study.case_id]]:
            source = service.settings.input_path(case['source'])
            if source not in checked_requests:
                _imaging_files(source, study.backend)
                checked_requests.add(source)
    destination.mkdir(parents=True,exist_ok=False)
    studies=[]; runs=[]; cases={}; backends={}; candidates={}; evaluations=[]
    for sid in study_ids:
        study=service.store.spec(sid)
        study_jobs=service.store.jobs(sid)
        for job in study_jobs:
            run=RunSpec.model_validate_json(job['spec'])
            if run.evaluation.partition=='private_test' or run.inputs.get('data_class','synthetic_public') not in {'synthetic_public','approved_external'}:
                raise PermissionError('Bundle export requires an explicitly exportable data class')
            result=json.loads(job['result']) if job['result'] else None
            if run.candidate_code_revision and ':' in run.candidate_code_revision:
                from .experiments.candidates import Candidates
                root, candidate = Candidates(service).resolve(run.candidate_code_revision)
                if run.candidate_code_revision not in candidates:
                    target = destination/'candidates'/candidate['candidate_id']/str(candidate['revision'])
                    shutil.copytree(root,target,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
                    candidates[run.candidate_code_revision] = {**candidate,'bundle_path':str(target.relative_to(destination))}
            with service.store.connect() as db:
                evaluations.extend(json.loads(row[0]) for row in db.execute('SELECT body FROM evaluation_revisions WHERE run_id=? ORDER BY revision',(run.run_id,)))
            files={}
            for name,path in (result or {}).get('artifacts',{}).items():
                source=Path(path)
                if source.is_file() and source.is_relative_to(Path(run.output_dir)):
                    target=destination/'evidence'/run.run_id/source.relative_to(run.output_dir)
                    target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(source,target)
                    files[name]=str(target.relative_to(destination))
            for name in ('spec.json','manifest.json','result.json'):
                source=Path(run.output_dir)/name
                if source.is_file():
                    target=destination/'evidence'/run.run_id/name; target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(source,target)
            runs.append({'spec':run.model_dump(mode='json'),'result':result,'files':files})
        studies.append({'spec':study.model_dump(mode='json'),'state':service.store.state(sid).model_dump(mode='json'),
                        'contract':read_contract(service.store,sid)})
    for entry in studies:
        study = StudySpec.model_validate(entry['spec'])
        if study.backend == 'fake' or study.case_id in cases:
            continue
        selected = [RunSpec.model_validate(row['spec']) for row in runs
                    if row['spec']['case_id'] == study.case_id]
        case = _frozen_case(selected) if selected else copy.deepcopy(service.settings.cases[study.case_id])
        if case.get('data_class', 'synthetic_public') not in {'synthetic_public', 'approved_external'}:
            raise PermissionError('Case cannot be exported')
        # Verify every frozen source, not only the first run sharing a case.
        from .provenance import file_identity
        checked = {}
        for run in selected:
            for identity in selected_input_identities(run):
                path = service.settings.input_path(identity['path'])
                if path not in checked:
                    checked[path] = file_identity(path)
                if checked[path] != identity:
                    raise ValueError('Input changed since its run; cannot export it as reproducible evidence')
        if selected and study.backend == 'ct':
            from .backends.staging import ct_source
            arrays, _ = ct_source(case, service.settings.data_root)
            if arrays not in checked:
                raise ValueError('CT catalog no longer selects the frozen array file')
        target = destination / 'data' / study.case_id
        name = _copy_case(service.settings, case, study.backend, target)
        case['source'] = str(Path(study.case_id) / name)
        if case.get('model_resources'):
            from .backends.model_resources import stage_resources
            staged = stage_resources(case['model_resources'], target / 'models')
            case['model_resource_paths'] = {resource['value']: str(Path(staged[field]).relative_to(destination / 'data'))
                                            for field, resource in case['model_resources'].items()}
            case.pop('model_resources')
        for key in ('test_source', 'test_source_identity', 'input_identities', 'parameter_resolution'):
            case.pop(key, None)
        from .libraries import Libraries, verify_binding_source
        libraries = Libraries(service.settings)
        binding = case.get('backend_binding') or libraries.freeze_binding(libraries.binding(study.backend))
        verify_binding_source(binding)
        from .library_installer import export_source
        provider = provider_id(study.backend)
        snapshot, revision, manifest = export_source(binding['source_path'], destination / 'backends' / provider, provider)
        relative = str(snapshot.relative_to(destination))
        case['backend_binding'] = {**binding, 'library_id': provider, 'source_path':relative, 'source_revision':revision,
            'source_manifest':{'path':relative + '/source-manifest.json', 'sha256':manifest['sha256']}}
        case['backend_binding'].pop('source_checkout', None)
        cases[study.case_id] = case
        backends.setdefault(provider, relative)
    # Export only cards relevant to these studies, never the entire database of other projects.
    memory=Knowledge(service.store,service.settings)
    selected_memory={}
    from .knowledge.cards import conditions_for_study
    for sid in study_ids:
        for card in memory.recall(conditions=conditions_for_study(service.store.spec(sid),service.settings),limit=10):
            selected_memory[card['card_id']]=card
    value={'schema_version':'irh.bundle.v1','studies':studies,'runs':runs,'cases':cases,'backends':backends,
           'candidates':candidates,'evaluations':evaluations,
           'memory':list(selected_memory.values()),'execution':service.settings.execution,
           'environment':{'required_package':'cira','api_required':False},
           'replay_scope':'independent numerical replay of saved requests; original analyst decisions remain evidence, not regenerated API decisions'}
    write_json(destination/'bundle.json',value)
    write_json(destination/'contract.json',[entry['contract'] for entry in studies])
    write_json(destination/'manifest.json',{
        'schema_version':'irh.bundle.manifest.v1',
        'runs':[{'run_id':entry['spec']['run_id'],'manifest_id':entry['spec'].get('manifest_id'),
                 'frozen_manifest':'evidence/'+entry['spec']['run_id']+'/manifest.json'} for entry in runs],
        'candidate_revisions':list(candidates),'cases':list(cases),'backends':backends,
        'api_required':False})
    write_json(destination/'memory_delta.json',value['memory'])
    write_json(destination/'report.json',{'studies':[entry['state'] for entry in studies],'runs':len(runs)})
    lines=['# Research Bundle', '', 'Numerical replay package. Original analyst decisions remain evidence; no model API is required.', '',
           '| Run | Execution | Metrics | Scientific stop |', '| --- | --- | --- | --- |']
    for entry in runs:
        result=entry['result'] or {}
        lines.append(f"| {entry['spec']['run_id']} | {result.get('status','pending')} | {json.dumps(result.get('metrics',{}))} | {result.get('stop_reason','unknown')} |")
    lines += ['', '## Research conclusions', '']
    for entry in studies:
        lines += [entry['spec']['study_id']+': '+str(entry['state'].get('stop_reason') or 'See recorded decisions'), '']
    (destination/'report.md').write_text('\n'.join(lines), encoding='utf-8', newline='\n')
    (destination/'decisions.jsonl').write_text(''.join(json.dumps({'study_id':entry['spec']['study_id'],**decision},ensure_ascii=False)+'\n' for entry in studies for decision in entry['state'].get('decisions',[])), encoding='utf-8', newline='\n')
    (destination/'reproduce.sh').write_text('#!/bin/sh\nset -eu\nbundle_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\nreplay_workspace=$1\nshift\ncira bundle replay --path "$bundle_dir" --workspace "$replay_workspace" "$@"\nprintf "Run worker with the generated config, then bundle verify.\\n"\n', encoding='utf-8', newline='\n')
    (destination/'README.md').write_text('Research Bundle\n\nRun `cira --config CONFIG bundle replay --path BUNDLE --workspace NEW_WORKSPACE --backend-python ct=/path/to/ct/python --backend-python usct=/path/to/usct/python` (only include the backends present), then run the worker with the generated config and `bundle verify`. Native numerical environments must already be installed; their explicit interpreter paths replace original-machine bindings. Source snapshots and selected input files are copied, and bundle-files.json is checked before replay. Original manifests and decisions are retained in bundle.json and evidence/. Replay does not call a model API. CT catalogs are relocated selectors; the selected arrays and case metadata retain their exact byte identities. Native replay requires frozen input identities and a content-addressed source manifest; legacy native records lacking these are rejected. Legacy fake bundles remain supported. Native policy fields must appear in saved canonical parameters or the original request. Unresolved policy fields, ambiguous variable aliases or incompatible fixed configurations must be split or migrated explicitly, never widened silently.\n', encoding='utf-8', newline='\n')
    from .provenance import file_identity
    write_json(destination/'bundle-files.json',{'schema_version':'irh.bundle-files.v1','files':[
        {'path':str(path.relative_to(destination)),'sha256':file_identity(path)['content_id']}
        for path in sorted(destination.rglob('*')) if path.is_file()]})
    return {'bundle':str(destination),'studies':len(studies),'runs':len(runs),'api_required':False}


def _replay_runtime_roots(backend_pythons):
    """Use the selected machine's Python roots, never the exporting host's mounts."""
    import subprocess

    roots = []
    probe = ("import json,sys; from pathlib import Path; "
             "print(json.dumps([sys.prefix,sys.base_prefix,str(Path(sys._base_executable).parent.parent)]))")
    for executable in dict.fromkeys(backend_pythons.values()):
        completed = subprocess.run([executable, '-c', probe], check=True,
                                   capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
        for value in json.loads(completed.stdout):
            # A venv executable can link through a stable Python directory alias.
            # Its lexical path and real target must both exist inside the sandbox.
            for root in (Path(value).absolute(), Path(value).resolve()):
                if not root.is_dir() or root.resolve() == Path(root.anchor):
                    raise ValueError('Invalid replay interpreter runtime root: ' + str(root))
                if str(root) not in roots:
                    roots.append(str(root))
    return roots


def _initialize_replay(bundle, workspace, config, value, backend_pythons):
    from .experiments.service import ExperimentService

    verified_sources = set()
    for case in value['cases'].values():
        binding=case.get('backend_binding')
        if binding:
            source=_bundle_directory(bundle,binding['source_path'])
            binding['source_path']=str(source)
            binding['source_manifest']['path']=str(source/'source-manifest.json')
            binding['python_executable']=backend_pythons[binding['library_id']]
            from .libraries import verify_binding_source
            identity = (source, binding['source_manifest']['sha256'])
            if identity not in verified_sources:
                verify_binding_source(binding)
                verified_sources.add(identity)
    settings={'workspace':str(workspace),'data_root':str(bundle/'data'),'knowledge_root':str(bundle/'knowledge'),
              'backend_roots':{k:str(_bundle_directory(bundle,v)) for k,v in value['backends'].items()},'cases':value['cases'],
              'backend_pythons':backend_pythons,
              'runtime_roots':_replay_runtime_roots(backend_pythons),
              'execution':value['execution'],'source_layout':'export','api_enabled':False,'watch_interval_seconds':1,'max_concurrent':2}
    write_json(config,settings)
    service = ExperimentService(Settings.load(config))
    # Bring frozen code and its numerical receipt with the bundle; never replay
    # a candidate name against whatever source happens to be installed today.
    from .experiments.candidates import Candidates
    for reference,candidate in value.get('candidates',{}).items():
        target=workspace/'candidates'/candidate['candidate_id']/f"revision-{candidate['revision']}"
        if not target.resolve().is_relative_to(workspace/'candidates'):
            raise ValueError('Candidate destination escapes replay workspace')
        shutil.copytree(_bundle_directory(bundle,candidate['bundle_path']),target)
        imported={**candidate,'frozen_root':str(target),'base_root':str(bundle/value['backends'][candidate['backend']]),'worktree':None}
        write_json(target/'candidate-manifest.json',imported)
        Candidates(service)._save(imported)
    return service


def prepare_replay(bundle, workspace, *, backend_pythons=None, resume=False):
    from .filelock import lock_file

    bundle, workspace = Path(bundle).resolve(), Path(workspace).resolve()
    bundle_identity = _verify_bundle_files(bundle)
    value = json.loads((bundle / 'bundle.json').read_text(encoding='utf-8'))
    workspace.mkdir(parents=True, exist_ok=True)
    lock_path = workspace / 'replay.lock'
    with lock_path.open('a') as lock:
        lock_file(lock)
        return _submit_replay(bundle, workspace, bundle_identity, value, backend_pythons or {}, resume)


def _submit_replay(bundle, workspace, bundle_identity, value, backend_pythons, resume):
    from .benchmarks import study_contract
    from .domain_flows.research import ResearchController
    from .experiments.service import ExperimentService
    from .policy import approve
    from .provenance import save_contract

    config = workspace.parent / (workspace.name + '-config.json')
    receipt = workspace / 'replay-source.json'
    if resume:
        saved = json.loads(receipt.read_text(encoding='utf-8'))
        operation = saved.get('replay_operation')
        if (not operation or saved['bundle'] != str(bundle) or saved['config'] != str(config)
                or operation['bundle_identity'] != bundle_identity):
            raise ValueError('Replay operation does not match this bundle and workspace')
        service = ExperimentService(Settings.load(config))
        if service.settings.workspace != workspace or service.settings.data_root != bundle / 'data':
            raise ValueError('Saved replay config points to another workspace or bundle')
        if any(service.settings.backend_pythons.get(key) != path for key, path in backend_pythons.items()):
            raise ValueError('Resume uses the interpreters saved with the replay operation')
    else:
        if config.exists() or any(path.name != 'replay.lock' for path in workspace.iterdir()):
            raise ValueError('Replay requires a new, empty workspace and config path')
        if value['backends'].keys() - backend_pythons.keys():
            raise ValueError('Explicit replay Python required for each native backend: ' + ', '.join(value['backends']))
        service = _initialize_replay(bundle, workspace, config, value, backend_pythons)
    plans = []
    for entry in value['studies']:
        spec = StudySpec.model_validate(entry['spec'])
        originals = [RunSpec.model_validate(row['spec']) for row in value['runs']
                     if row['spec']['study_id'] == spec.study_id and row['spec']['purpose'] == 'search']
        if not originals:
            continue
        first = originals[0]
        aliases = None
        if first.backend != 'fake' and spec.policy.parameters.keys() - first.parameters.keys():
            from .experiments.native import frozen_settings, native_backend
            case = service.settings.cases[first.case_id]
            settings = frozen_settings(service.settings, case)
            binding = case.get('backend_binding')
            if binding and binding.get('catalog_snapshot'):
                from .libraries import Libraries
                description = Libraries(settings).describe(
                    first.backend, first.algorithm_id or first.algorithm,
                    first.physics_variant, binding=binding)
            else:
                description = native_backend(settings, first.backend).describe_algorithm(
                    first.algorithm_id or first.algorithm, first.physics_variant).model_dump()
            aliases = description.get('parameter_aliases')
        study, proposals = _replay_requests(spec, originals, aliases)
        plans.append((study, proposals, originals))

    if not resume:
        for study, _, originals in plans:
            if study.backend != 'fake':
                case = service.settings.cases[study.case_id]
                case['parameters'] = {}
                case.pop('algorithm_parameters', None)
                case.pop('parameter_origins', None)
            service.store.create_study(study)
            contract = save_contract(service.store, study_contract(
                study, service.settings, 'authorized bundle replay', 'reproduce'))
            approve(service.store, study.study_id, {
                'actor': 'authorized bundle replay', 'contract_revision': 1,
                'datasets': [study.case_id], 'data_classes': [contract.data_class],
                'candidate_revisions': sorted({run.candidate_code_revision for run in originals
                                               if run.candidate_code_revision}),
            })
            ResearchController(service).authorize_goal(study.study_id)
        settings = json.loads(config.read_text(encoding='utf-8'))
        write_json(config, {**settings, 'cases': service.settings.cases})
        operation = {
            'operation_id': 'replay-' + uuid.uuid4().hex,
            'bundle_identity': bundle_identity,
            'status': 'preparing',
            'studies': [],
        }

    rows = [{'study_id': study.study_id, 'run_ids': [p.run_id for p in proposals], 'status': 'pending'}
            for study, proposals, _ in plans]
    operation['studies'] = rows

    def save(status):
        operation['status'] = status
        write_json(receipt, {'bundle': str(bundle), 'config': str(config), 'replay_operation': operation})

    def accepted(row, proposals, originals):
        jobs = {job['run_id']: job for job in service.store.jobs(row['study_id'])}
        count = 0
        for proposal, original in zip(proposals, originals):
            job = jobs.get(proposal.run_id)
            if job is None:
                continue
            run = RunSpec.model_validate_json(job['spec'])
            if run.request_identity != proposal.model_dump(mode='json', exclude_none=True):
                raise ValueError('Replay job request differs from its frozen identity: ' + run.run_id)
            _assert_replay_equivalent(original, run)
            count += 1
        row['accepted_run_ids'] = [p.run_id for p in proposals if p.run_id in jobs]
        row['status'] = 'submitted' if count == len(proposals) else 'pending'

    save('preparing')
    batches = []
    for row, (study, proposals, originals) in zip(rows, plans):
        try:
            accepted(row, proposals, originals)
            if row['status'] == 'submitted':
                continue
            prepared = service._prepare_batch(study.study_id, proposals)
            for original in originals:
                if original.run_id in prepared['runs']:
                    _assert_replay_equivalent(original, prepared['runs'][original.run_id])
            batches.append((row, proposals, originals, prepared))
        except Exception as error:
            row['error'] = str(error)
            save('preflight_failed')
            raise
    save('submitting')
    for row, proposals, originals, prepared in batches:
        try:
            service.submit_batch(row['study_id'], proposals, _prepared=prepared)
            accepted(row, proposals, originals)
            if row['status'] != 'submitted':
                raise ValueError('Submission did not record all frozen requests')
        except Exception as error:
            accepted(row, proposals, originals)
            row['error'] = str(error)
            save('partially_submitted')
            raise RuntimeError(f'{error}. Continue with bundle replay --resume using the same workspace.') from error
        save('submitting')
    save('submitted')
    return {'config': str(config), 'workspace': str(workspace),
            'jobs': sum(len(row['accepted_run_ids']) for row in rows),
            'status': 'submitted', 'replay_operation': operation}


def verify_replay(service,bundle,*,atol=1e-6,rtol=1e-6):
    import math
    value=json.loads((Path(bundle)/'bundle.json').read_text(encoding='utf-8')); rows=[]
    for entry in value['runs']:
        if entry['spec']['purpose']!='search':continue
        run_id=entry['spec']['run_id']; expected=entry.get('result') or {}
        actual=service.get(run_id); result=actual.get('result') or {}
        differences={}
        for metric,number in expected.get('metrics',{}).items():
            observed=result.get('metrics',{}).get(metric)
            differences[metric]={'expected':number,'actual':observed,'within_tolerance':isinstance(observed,(int,float)) and math.isclose(number,observed,abs_tol=atol,rel_tol=rtol)}
        rows.append({'run_id':run_id,'execution_status':actual['status'],'evaluation_status':result.get('evaluation_status'),
                     'metrics':differences,'reproduced':bool(differences) and result.get('evaluation_status')=='valid' and all(v['within_tolerance'] for v in differences.values())})
    report={'rows':rows,'all_reproduced':bool(rows) and all(r['reproduced'] for r in rows),'absolute_tolerance':atol,'relative_tolerance':rtol,'api_used':False}
    write_json(service.settings.workspace/'replay-report.json',report)
    return report
