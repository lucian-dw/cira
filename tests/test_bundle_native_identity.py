"""Native request replay contracts; adapters are deterministic fixtures, not solvers."""
import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from cira.bundle import export_bundle, prepare_replay
from cira.config import Settings, write_json
from cira.experiments.service import ExperimentService
from cira.models import ParameterRule, RunProposal, RunSpec, StudyPolicy, StudySpec
from cira.state import Store


def native_fixture(tmp_path, monkeypatch, backend='ct'):
    from native_fixtures import ct_fixture, native_settings, protocol
    original = tmp_path / 'original'
    original.mkdir()
    case = ct_fixture(original) if backend == 'ct' else {
        'source':str(original / 'case.h5'), 'native_case_id':'test',
        'problem':{'modality':'usct', 'unknown':{'quantity':'sound_speed', 'units':'normalized'}}}
    if backend == 'usct':
        Path(case['source']).write_bytes(b'fixture input; no solver execution')
    case.update(parameters={'relaxation':0.125, 'min_value':None, 'max_value':0.5, 'reg_strength':0.007},
                evaluation=protocol().model_dump(mode='json'), run_controls={'max_iterations':3})
    root = original / 'code'
    code = root / ('inv_framework' if backend == 'ct' else 'src/usctbench')
    code.mkdir(parents=True)
    (code / ('ct_runtime.py' if backend == 'ct' else 'cli.py')).write_text('# frozen source fixture\n')
    (root / 'pyproject.toml').write_text('[project]\nname="fixture"\nversion="1"\n')
    settings = native_settings(original, backend_roots={backend:root},
                        cases={'test':case}, execution='local-trusted')
    # These remain legacy source-bound records, without a generated catalog.
    # New catalog-bearing records are covered in test_catalog_replay_contract.
    from cira.library_installer import export_source
    frozen, revision, manifest = export_source(root, settings.workspace / 'sources' / backend, backend)
    settings.cases['test']['backend_binding'] = {
        'library_id': backend, 'source_path': str(frozen), 'source_revision': revision,
        'python_executable': sys.executable,
        'source_manifest': {'path': str(frozen / 'source-manifest.json'), 'sha256': manifest['sha256']},
    }
    calls = []

    class Backend:
        current_api = True

        def defaults(self, algorithm):
            if algorithm == 'fbp':
                return {'filter_name':'ramp'}
            return {'relaxation':1.0, 'min_value':0.0, 'max_value':None,
                    'strength':0.01, 'step_size':0.25}

        def describe_algorithm(self, algorithm, *_):
            defaults = self.defaults(algorithm)
            names = list(defaults) + (['num_iterations'] if algorithm != 'fbp' and backend == 'ct' else [])
            return SimpleNamespace(model_dump=lambda: {
                'variant':'parallel_2d' if backend == 'ct' else 'straight_ray',
                'parameter_names':names, 'parameter_aliases':{'reg_strength':'strength'},
                'iteration_unit':'closed_form_reconstruction' if algorithm == 'fbp' else 'iteration',
                'config_schema':{'properties':{key:{'default':value} for key, value in defaults.items()}}})

        def resolve_config(self, algorithm, parameters, controls, *_):
            defaults = self.defaults(algorithm)
            assert not (parameters.keys() - defaults.keys() - {'num_iterations'}), parameters
            config = {'name':algorithm, 'parameters':{**defaults, **parameters}}
            if backend == 'ct':
                config['schema_version'] = 1
            else:
                config['run_controls'] = dict(controls)
            return config, 'parallel_2d' if backend == 'ct' else 'straight_ray'

    monkeypatch.setattr('cira.experiments.native.native_backend', lambda *_: Backend())
    monkeypatch.setattr('cira.experiments.native.preflight',
                        lambda settings, study, run: calls.append(run.run_id) or {'valid':True})
    return ExperimentService(settings), calls


def create_study(service, study_id='native-study', algorithm='sirt', policy=None):
    study = StudySpec(study_id=study_id, objective='Frozen native replay', backend=next(iter(service.settings.backend_roots)),
        algorithm=algorithm, case_id='test', evaluation=service.settings.cases['test']['evaluation'],
        policy=StudyPolicy(max_runs=4, total_seconds=120, per_run_seconds=30, approved_by='test',
                           parameters=policy or {}))
    service.store.create_study(study)
    return study


def saved_run(service, run_id):
    return RunSpec.model_validate_json(service.store.job(run_id)['spec'])


def replay_service(bundle, workspace, backend='ct'):
    result = prepare_replay(bundle, workspace, backend_pythons={backend:sys.executable})
    assert result['jobs'] > 0
    return ExperimentService(Settings.load(result['config']))


@pytest.mark.parametrize('backend', ['ct', 'usct'])
def test_native_fixed_nullable_alias_parameters_and_multiple_runs_roundtrip(tmp_path, monkeypatch, backend):
    service, calls = native_fixture(tmp_path, monkeypatch, backend)
    study = create_study(service, policy={'step_size':ParameterRule(low=0.01, high=1)})
    originals = []
    for index, (step, seconds) in enumerate([(0.2, 20), (0.7, 25)]):
        run_id = 'native-' + str(index)
        service.submit(study.study_id, RunProposal(run_id=run_id, parameters={'step_size':step}, seconds=seconds))
        originals.append(saved_run(service, run_id))
    bundle = tmp_path/'bundle'
    export_bundle(service, [study.study_id], bundle)
    payload = json.loads((bundle/'bundle.json').read_text())
    assert payload['cases']['test']['parameters'] == {}
    assert 'algorithm_parameters' not in payload['cases']['test']
    (tmp_path/'original').rename(tmp_path/'unavailable-original')
    assert not Path(originals[0].inputs['source']).exists()
    assert not Path(originals[0].inputs['backend_binding']['source_path']).exists()
    restored = replay_service(bundle, tmp_path/'replay', backend)
    assert len(restored.store.jobs()) == 2
    assert calls == ['native-0', 'native-1', 'native-0', 'native-1']  # No second preparation on submit.
    assert restored.store.spec(study.study_id).policy.parameters == study.policy.parameters
    for original in originals:
        replayed = saved_run(restored, original.run_id)
        assert replayed.parameters == original.parameters
        assert replayed.native_config == original.native_config
        assert replayed.parameters['relaxation'] == 0.125
        assert replayed.parameters['min_value'] is None
        assert replayed.parameters['max_value'] == 0.5
        assert replayed.parameters['strength'] == 0.007
        assert 'reg_strength' not in replayed.parameters
        assert replayed.seed == original.seed and replayed.evaluation == original.evaluation
        binding = replayed.inputs['backend_binding']
        assert Path(binding['source_path']).is_relative_to(bundle)
        assert binding['source_revision'] == original.inputs['backend_binding']['source_revision']
        assert binding['python_executable'] == sys.executable
        manifest = json.loads((Path(replayed.output_dir)/'manifest.json').read_text())
        assert manifest['input_identities'] == replayed.inputs['input_identities']
        assert manifest['parameter_resolution'] == replayed.inputs['parameter_resolution']
        # The persisted config must also reproduce the same snapshot at dispatch.
        repeated = restored.resolve(restored.store.spec(study.study_id), RunProposal.model_validate(replayed.request_identity))
        assert repeated == replayed


def test_selected_data_complete_snapshot_and_explicit_interpreter(tmp_path, monkeypatch):
    service, _ = native_fixture(tmp_path, monkeypatch)
    private = Path(service.settings.cases['test']['source']).parent
    (private/'unrelated-secret.txt').write_text('never copy a parent directory')
    catalog = json.loads((private/'catalog.json').read_text())
    catalog['cases'].append({'case_id':'unselected', 'path':'secret'})
    write_json(private/'catalog.json', catalog)
    study = create_study(service)
    service.submit(study.study_id, RunProposal(run_id='native-selected', seconds=20))
    bundle = tmp_path/'bundle'
    export_bundle(service, [study.study_id], bundle)
    payload = json.loads((bundle/'bundle.json').read_text())
    binding = payload['cases']['test']['backend_binding']
    assert (bundle/binding['source_path']/'inv_framework/ct_runtime.py').is_file()
    assert (bundle/binding['source_path']/'pyproject.toml').is_file()
    assert not list(bundle.rglob('unrelated-secret.txt'))
    assert json.loads((bundle/'data/test/catalog.json').read_text()) == {'cases':[{'case_id':'test', 'path':'case'}]}
    with pytest.raises(ValueError, match='Explicit replay Python'):
        prepare_replay(bundle, tmp_path/'replay-missing')
    replay_service(bundle, tmp_path/'replay')
    (bundle/'data/test/case/arrays.h5').write_bytes(b'changed after export')
    with pytest.raises(ValueError, match='identity mismatch'):
        prepare_replay(bundle, tmp_path/'corrupted-replay', backend_pythons={'ct':sys.executable})
    assert not (tmp_path/'corrupted-replay').exists()


def test_shared_case_does_not_mix_method_parameters_or_controls(tmp_path, monkeypatch):
    service, _ = native_fixture(tmp_path, monkeypatch)
    case = service.settings.cases['test']
    case['algorithm_parameters'] = {'sirt':copy.deepcopy(case['parameters']), 'fbp':{'filter_name':'hann'}}
    studies = [create_study(service, 'study-' + method, method) for method in ('fbp', 'sirt')]
    for study in studies:
        service.submit(study.study_id, RunProposal(run_id=study.study_id+'-run', seconds=20))
    bundle = tmp_path/'bundle'
    export_bundle(service, [study.study_id for study in studies], bundle)
    restored = replay_service(bundle, tmp_path/'replay')
    assert len(restored.store.jobs()) == 2
    for study in studies:
        run_id = study.study_id+'-run'
        assert saved_run(restored, run_id).native_config == saved_run(service, run_id).native_config
    assert saved_run(restored, 'study-fbp-run').parameters == {'filter_name':'hann'}
    assert 'max_iterations' not in saved_run(restored, 'study-fbp-run').inputs['run_controls']
    assert saved_run(restored, 'study-sirt-run').inputs['run_controls']['max_iterations'] == 3


def test_different_fixed_parameters_in_one_study_refuse_before_queue(tmp_path, monkeypatch):
    service, _ = native_fixture(tmp_path, monkeypatch)
    study = create_study(service)
    service.submit(study.study_id, RunProposal(run_id='native-first', seconds=20))
    service.settings.cases['test']['parameters']['relaxation'] = 0.5
    service.submit(study.study_id, RunProposal(run_id='native-second', seconds=20))
    bundle = tmp_path/'bundle'
    export_bundle(service, [study.study_id], bundle)
    with pytest.raises(ValueError, match='Incompatible fixed replay parameters'):
        replay_service(bundle, tmp_path/'replay')
    assert Store(tmp_path/'replay').jobs() == []


@pytest.mark.parametrize('field', ['parameters', 'native_config', 'seed', 'evaluation', 'resources', 'input', 'source'])
def test_any_study_drift_refuses_entire_bundle_before_queue(tmp_path, monkeypatch, field):
    service, _ = native_fixture(tmp_path, monkeypatch)
    studies = [create_study(service, 'study-' + str(index)) for index in range(2)]
    for study in studies:
        service.submit(study.study_id, RunProposal(run_id=study.study_id+'-run', seconds=20))
    bundle = tmp_path/'bundle'
    export_bundle(service, [study.study_id for study in studies], bundle)
    prepare = ExperimentService._prepare_batch

    def drift(self, study_id, proposals, purpose='search'):
        prepared = prepare(self, study_id, proposals, purpose)
        if study_id == 'study-1':
            run = next(iter(prepared['runs'].values()))
            if field == 'parameters':
                run.parameters['relaxation'] = 0.25
            elif field == 'native_config':
                run.native_config['parameters']['relaxation'] = 0.25
            elif field == 'seed':
                run.seed += 1
            elif field == 'evaluation':
                run.evaluation.units = 'changed'
            elif field == 'resources':
                run.resources.cpu_threads = 8
            elif field == 'input':
                run.inputs['input_identities'][1]['content_id'] = 'changed'
            else:
                run.inputs['backend_binding']['source_revision'] = 'changed'
        return prepared

    monkeypatch.setattr(ExperimentService, '_prepare_batch', drift)
    with pytest.raises(ValueError, match='Replay configuration drift'):
        replay_service(bundle, tmp_path/'replay')
    assert Store(tmp_path/'replay').jobs() == []


def test_normalized_requests_cannot_mutate_frozen_evidence(tmp_path, monkeypatch):
    from cira.bundle import _replay_requests
    service, _ = native_fixture(tmp_path, monkeypatch)
    study = create_study(service)
    service.submit(study.study_id, RunProposal(run_id='mutable-run', seconds=20))
    original = saved_run(service, 'mutable-run')
    original.parameters.update(fixed_nested={'weights':[1, 2]}, tuning={'weights':[3, 4]})
    study.policy.parameters['tuning'] = ParameterRule(kind='choice', choices=[{'weights':[3, 4]}])
    evidence = original.model_dump(mode='json')
    normalized, proposals = _replay_requests(study, [original])
    normalized.baseline_parameters['fixed_nested']['weights'].append(5)
    proposals[0].parameters['tuning']['weights'].append(6)
    proposals[0].resources.cpu_threads = 8
    assert original.model_dump(mode='json') == evidence


def test_policy_alias_uses_saved_request_without_expanding_policy(tmp_path, monkeypatch):
    service, _ = native_fixture(tmp_path, monkeypatch)
    study = create_study(service, policy={'reg_strength':ParameterRule(low=0.001, high=0.1)})
    proposals = [RunProposal(run_id=f'alias-run-{i}', parameters={'reg_strength':strength}, seconds=20)
                 for i, strength in enumerate((0.04, 0.08))]
    service.submit_batch(study.study_id, proposals)
    bundle = tmp_path/'bundle'
    export_bundle(service, [study.study_id], bundle)
    restored = replay_service(bundle, tmp_path/'replay')
    assert restored.store.spec(study.study_id).policy.parameters == study.policy.parameters
    for proposal in proposals:
        actual = saved_run(restored, proposal.run_id)
        assert actual.parameters == saved_run(service, proposal.run_id).parameters
        assert actual.request_identity['parameters'] == proposal.parameters


def test_unrecoverable_legacy_alias_policy_is_rejected(tmp_path, monkeypatch):
    from cira.bundle import _replay_requests
    service, _ = native_fixture(tmp_path, monkeypatch)
    study = create_study(service, policy={'reg_strength':ParameterRule(low=0.001, high=0.1)})
    service.submit(study.study_id, RunProposal(run_id='alias-run', parameters={'reg_strength':0.04}, seconds=20))
    original = saved_run(service, 'alias-run')
    original.request_identity = None
    with pytest.raises(ValueError, match='omitted policy fields without their saved request'):
        _replay_requests(study, [original])


def test_shared_case_same_method_keeps_fixed_values_per_study(tmp_path, monkeypatch):
    service, _ = native_fixture(tmp_path, monkeypatch)
    studies = [create_study(service, 'study-' + str(index)) for index in range(2)]
    for study, fixed in zip(studies, [0.125, 0.5]):
        service.settings.cases['test']['parameters']['relaxation'] = fixed
        service.submit(study.study_id, RunProposal(run_id=study.study_id+'-run', seconds=20))
    bundle = tmp_path/'bundle'
    export_bundle(service, [study.study_id for study in studies], bundle)
    restored = replay_service(bundle, tmp_path/'replay')
    for study, expected in zip(studies, [0.125, 0.5]):
        assert saved_run(restored, study.study_id+'-run').parameters['relaxation'] == expected
        assert restored.store.spec(study.study_id).policy.parameters == {}


def test_zero_run_bundle_does_not_claim_reproduction(tmp_path, monkeypatch):
    from cira.bundle import verify_replay
    service, _ = native_fixture(tmp_path, monkeypatch)
    study = create_study(service)
    bundle = tmp_path/'bundle'
    export_bundle(service, [study.study_id], bundle)
    report = verify_replay(service, bundle)
    assert report['rows'] == []
    assert report['all_reproduced'] is False


def test_partial_replay_continues_using_committed_jobs(tmp_path, monkeypatch):
    service, _ = native_fixture(tmp_path, monkeypatch)
    for sid in ('first', 'second'):
        create_study(service, sid)
        service.submit(sid, RunProposal(run_id=sid + '-run', seconds=20))
    bundle = tmp_path / 'bundle'
    workspace = tmp_path / 'replay'
    export_bundle(service, ['first', 'second'], bundle)
    submit = ExperimentService.submit_batch
    submissions = []

    def fail_second(self, sid, proposals, **kwargs):
        submissions.append(sid)
        if sid == 'second':
            raise OSError('dispatch unavailable')
        return submit(self, sid, proposals, **kwargs)

    monkeypatch.setattr(ExperimentService, 'submit_batch', fail_second)
    with pytest.raises(RuntimeError, match='--resume'):
        prepare_replay(bundle, workspace, backend_pythons={'ct': sys.executable})
    receipt = json.loads((workspace / 'replay-source.json').read_text())['replay_operation']
    assert receipt['status'] == 'partially_submitted'
    assert [row['status'] for row in receipt['studies']] == ['submitted', 'pending']

    # The DB receipt is authoritative even if an interruption lost the JSON update.
    receipt['studies'][0]['status'] = 'pending'
    write_json(workspace / 'replay-source.json', {
        'bundle': str(bundle.resolve()), 'config': str(workspace.parent.resolve() / 'replay-config.json'),
        'replay_operation': receipt,
    })
    monkeypatch.setattr(ExperimentService, 'submit_batch', submit)
    result = prepare_replay(bundle, workspace, resume=True)
    assert result['jobs'] == 2
    assert result['replay_operation']['operation_id'] == receipt['operation_id']
    assert [row['accepted_run_ids'] for row in result['replay_operation']['studies']] == [['first-run'], ['second-run']]
    assert {job['run_id'] for job in Store(workspace).jobs()} == {'first-run', 'second-run'}


def test_tuning_ignores_audit_metadata_and_unselected_ct_catalog_entry(tmp_path, monkeypatch):
    from cira.compare import compare
    from cira.domain_flows.research import ResearchController
    from cira.models import RunResult

    service, _ = native_fixture(tmp_path, monkeypatch)
    study = create_study(service, policy={'step_size': ParameterRule(low=.01, high=1)})
    source = Path(service.settings.cases['test']['source'])
    for rid, step, error in [('baseline', .2, .2), ('tuned', .4, .1)]:
        service.submit(study.study_id, RunProposal(run_id=rid, parameters={'step_size': step}, seconds=20))
        service.store.finish_job(rid, RunResult(run_id=rid, status='completed',
            evaluation_status='valid', metrics={'image.rmse': error}))
        if rid == 'baseline':
            catalog = json.loads(source.read_text())
            catalog['cases'].append({'case_id': 'unselected', 'path': 'unselected'})
            write_json(source, catalog)
    result = compare(service.store, ['baseline', 'tuned'])
    assert result['compatible'] and result['best_run_id'] == 'tuned'
    state = service.store.state(study.study_id)
    state.stage = 'VERIFY'
    service.store.save_state(state)
    ResearchController(service).advance(study.study_id)
    assert service.store.state(study.study_id).frozen_run_id == 'tuned'
    bundle = tmp_path / 'bundle'
    export_bundle(service, [study.study_id], bundle)
    replay_service(bundle, tmp_path / 'replay')


def test_model_resources_follow_frozen_bundle_after_original_is_removed(tmp_path, monkeypatch):
    from cira.experiments import native
    service, _ = native_fixture(tmp_path, monkeypatch)
    original_factory = native.native_backend

    def factory(*args):
        backend = original_factory(*args)
        describe = backend.describe_algorithm
        resolve = backend.resolve_config
        def with_resources(algorithm, *args):
            value = describe(algorithm, *args).model_dump()
            value['parameter_names'].append('weights')
            value['config_schema']['properties']['weights'] = {'type': 'string'}
            return SimpleNamespace(model_dump=lambda: value)
        def config(algorithm, parameters, *args):
            parameters = dict(parameters)
            weights = parameters.pop('weights')
            value, variant = resolve(algorithm, parameters, *args)
            value['parameters']['weights'] = weights
            return value, variant
        backend.describe_algorithm = with_resources
        backend.resolve_config = config
        return backend

    monkeypatch.setattr(native, 'native_backend', factory)
    model = tmp_path / 'original/weights/unet'
    model.mkdir(parents=True)
    (model / 'config.json').write_text('{}')
    (model / 'model.safetensors').write_bytes(b'fixture resource, not a trained model')
    service.settings.cases['test']['parameters']['weights'] = 'weights'
    study = create_study(service)
    service.submit(study.study_id, RunProposal(run_id='model-run', seconds=20))
    original = saved_run(service, 'model-run')
    assert len(original.inputs['model_resources']['weights']['files']) == 2
    assert any(item['path'].endswith('model.safetensors') for item in original.inputs['input_identities'])
    bundle = tmp_path / 'bundle'
    export_bundle(service, [study.study_id], bundle)
    (tmp_path / 'original').rename(tmp_path / 'unavailable-original')
    restored = replay_service(bundle, tmp_path / 'replay')
    replayed = saved_run(restored, 'model-run')
    resource = replayed.inputs['model_resources']['weights']
    assert Path(resource['path']).is_relative_to(bundle)
    assert replayed.native_config == original.native_config
    assert Path(resource['path'], 'unet/model.safetensors').read_bytes().startswith(b'fixture resource')


def test_replay_mounts_selected_interpreter_roots(tmp_path, monkeypatch):
    service, _ = native_fixture(tmp_path, monkeypatch)
    study = create_study(service)
    service.submit(study.study_id, RunProposal(run_id='runtime-roots', seconds=20))
    bundle = tmp_path / 'bundle'
    export_bundle(service, [study.study_id], bundle)
    replay = prepare_replay(bundle, tmp_path / 'replay', backend_pythons={'ct':sys.executable})
    restored = Settings.load(replay['config'])
    assert Path(sys.prefix).resolve() in restored.runtime_roots
    assert Path(sys.base_prefix).resolve() in restored.runtime_roots


def test_replay_keeps_python_directory_alias_and_its_target(tmp_path, monkeypatch):
    from cira.bundle import _replay_runtime_roots

    actual = tmp_path / 'python-versioned'
    actual.mkdir()
    alias = tmp_path / 'python-current'
    alias.symlink_to(actual, target_is_directory=True)
    monkeypatch.setattr('subprocess.run', lambda *a, **kw:
                        SimpleNamespace(stdout=json.dumps([str(alias)])))
    roots = _replay_runtime_roots({'ct': '/selected/python'})
    config = tmp_path / 'config.json'
    write_json(config, {'workspace':'state', 'data_root':'data', 'knowledge_root':'knowledge',
                        'runtime_roots':roots})
    settings = Settings.load(config)
    assert alias in settings.runtime_roots
    assert actual in settings.runtime_roots
