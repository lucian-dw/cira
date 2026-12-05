import pytest
from pathlib import Path
from types import SimpleNamespace
from cira.config import write_json
from cira.models import RunResult
from cira.experiments.native import collect_diagnostics


def test_ct_budget_stop_is_not_reported_as_convergence_or_native_image_score(tmp_path):
    path=tmp_path/'numeric/backend'
    path.mkdir(parents=True)
    write_json(path/'diagnostics.json',{
        'stopping_reason':'maximum_iterations_reached','reason_class':'iteration_budget',
        'reason_code':'maximum_iterations_reached','convergence_status':'max_iterations',
        'iterations_completed':3,'iterations_requested':3,'observation_domain':'line_integral',
        'final_residual':.1,'final_objective':.2,'metrics':{'image.rmse':999},
        'convergence':{'status':'max_iterations'}})
    run=SimpleNamespace(backend='ct',output_dir=str(tmp_path))
    result=RunResult(run_id='test',status='completed',metrics={'image.rmse':.01})
    collect_diagnostics(run,path/'reconstruction.npy',result)
    assert result.stop_reason=='maximum_iterations_reached'
    assert result.metrics=={'image.rmse':.01}
    assert result.validation['numerical_stopping']['actual_iterations']==3
    assert not result.validation['observation_diagnostics']['independently_verified']
    assert result.validation['observation_diagnostics']['statistics']=={'final_residual':.1,'final_objective':.2}


def test_missing_diagnostics_preserve_scientific_evaluation(tmp_path):
    result=RunResult(run_id='test',status='completed',evaluation_status='valid',metrics={'image.rmse':.01})
    collect_diagnostics(SimpleNamespace(backend='ct',output_dir=str(tmp_path)),tmp_path/'reconstruction.npy',result)
    assert result.evaluation_status=='valid' and result.metrics['image.rmse']==.01
    assert 'unavailable' in result.validation['diagnostics_note']


@pytest.mark.parametrize('payload', [[], {'convergence': ['not-an-object']}])
def test_malformed_ct_diagnostics_cannot_invalidate_independent_metrics(tmp_path, payload):
    write_json(tmp_path / 'diagnostics.json', payload)
    result = RunResult(run_id='test', status='completed', evaluation_status='valid',
                       metrics={'image.rmse': .01})
    collect_diagnostics(SimpleNamespace(backend='ct', output_dir=str(tmp_path)),
                        tmp_path / 'reconstruction.npy', result)
    assert result.evaluation_status == 'valid'
    assert result.metrics == {'image.rmse': .01}
    assert 'unavailable' in result.validation['diagnostics_note']


@pytest.mark.parametrize('fail_solver', [False, True])
def test_native_execution_records_phases_and_preserves_budget_stop(tmp_path, monkeypatch, fail_solver):
    from native_fixtures import run_spec
    from cira.experiments import native
    from cira.backends.io import read_json

    run = run_spec(tmp_path, {})
    directory = Path(run.output_dir)
    (directory / 'algorithm.yaml').write_text('parameters: {}\n')
    output = directory / 'numeric/backend'
    output.mkdir(parents=True)
    reconstruction = output / 'reconstruction.npy'
    reconstruction.touch()
    write_json(output / 'manifest.json', {'status': 'budget_exhausted'})

    def solve(*_):
        if fail_solver:
            raise RuntimeError('solver failed')
        return {'reconstruction': reconstruction, 'directory': output}

    backend = SimpleNamespace(root=tmp_path, run=solve)
    monkeypatch.setattr(native, 'validate_source_export', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(native, 'native_backend', lambda *_: backend)
    monkeypatch.setattr(native, 'stage_case', lambda *_: tmp_path / 'public')
    monkeypatch.setattr('cira.experiments.sandbox.executor', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(native, 'evaluate', lambda *_: (
        {'evaluation_status': 'valid', 'valid': True, 'metrics': {'image.rmse': .01}}, {}
    ))
    monkeypatch.setattr('cira.diagnostics.service.generate', lambda *_: {})
    settings = SimpleNamespace(data_root=tmp_path, execution='local-trusted')
    if fail_solver:
        with pytest.raises(RuntimeError, match='solver failed'):
            native.execute(settings, run)
    else:
        result = native.execute(settings, run)
        assert result.status == 'completed'
        assert result.stop_reason == 'budget_exhausted'
        assert result.metrics == {'image.rmse': .01}
        from cira.experiments.runner import attach_timings
        attach_timings(directory, result)
        assert result.artifacts['phase_timings'] == str(directory / 'timings.json')
        assert set(result.validation['phase_timings_seconds']) == {
            'prepare_public_input', 'native_process_and_export',
            'private_evaluation', 'diagnostics_and_panels',
        }
    timing = read_json(directory / 'timings.json')
    assert 'native_process_and_export' in timing['phases_seconds']
    assert all(value >= 0 for value in timing['phases_seconds'].values())
    assert abs(sum(timing['phases_seconds'].values()) - timing['total_seconds']) < 1e-8


@pytest.mark.parametrize(('raw', 'status'), [
    (None, 'missing'), ('{', 'invalid'), ('{"phases_seconds": {"solver": "slow"}}', 'invalid'),
    ('{"phases_seconds": {"solver": 0.25}}', 'available'),
])
def test_runner_writes_scientific_receipt_with_optional_timings(tmp_path, monkeypatch, raw, status):
    from cira.experiments import runner
    from native_fixtures import run_spec

    run = run_spec(tmp_path, {})
    output = Path(run.output_dir)
    if raw is not None:
        (output / 'timings.json').write_text(raw, encoding='utf-8')
    monkeypatch.setattr(runner.Settings, 'load', lambda _: SimpleNamespace(workspace=tmp_path))
    monkeypatch.setattr(runner, 'Store', lambda _: SimpleNamespace(job=lambda _: {'spec': run.model_dump_json()}))
    monkeypatch.setattr('sys.argv', ['runner', 'config.json', run.run_id, 'execute'])

    def solve(*_):
        raise RuntimeError('original solver error')

    monkeypatch.setattr('cira.experiments.native.execute', solve)
    runner.main()
    receipt = RunResult.model_validate_json((output / 'payload-result.json').read_text(encoding='utf-8'))
    assert receipt.error == 'RuntimeError: original solver error'
    assert receipt.stop_reason == 'execution_error'
    assert receipt.validation['telemetry_status'] == status
    assert ('phase_timings' in receipt.artifacts) == (status == 'available')
