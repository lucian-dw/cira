import json
from pathlib import Path
from types import SimpleNamespace

import h5py
import numpy as np
import pytest

from cira.evaluation import evaluate
from cira.evaluation_regions import foreground_mask, regional_evaluation, region_scores
from cira.models import EvaluationProtocol


def protocol(**kwargs):
    return EvaluationProtocol(protocol_id='regions-v2', evaluator='inverse.evaluation.v2',
                              units='m/s', background_value=1500, data_range=100, **kwargs)


def phantom():
    truth = np.full((40, 40), 1500.)
    truth[8:32, 8:32] = 1450
    truth[15:25, 15:25] = 1530
    truth[18:21, 18:21] = 1500
    return truth


def test_foreground_matches_benchlab_without_water_dilution():
    benchlab = pytest.importorskip('usctbench.metrics')
    truth = phantom()
    mask = foreground_mask(truth, 1500, .1)
    assert mask[19, 19] and mask.sum() == 24 ** 2
    for water_error in (0, 100):
        image = truth + np.where(mask, 2., water_error)
        ours, _ = regional_evaluation(image, truth, protocol())
        native = benchlab.compute_regional_image_metrics(image, truth, data_range_mps=100)
        for region, prefix in [('foreground', 'tissue'), ('full_image', 'full_image')]:
            for metric in ('rmse', 'psnr', 'ssim'):
                assert ours[region]['metrics']['image.' + metric] == pytest.approx(native[prefix + '_' + metric])
        assert ours['foreground']['metrics']['image.rmse'] == 2
        assert ours['background']['metrics']['image.rmse'] == water_error


@pytest.mark.parametrize('truth', [None, np.full((12, 12), 1500.)])
def test_missing_truth_or_empty_foreground_never_fabricates_primary_scores(tmp_path, truth):
    source = tmp_path / 'case.h5'
    with h5py.File(source, 'w') as handle:
        handle.create_group('grid').attrs['shape'] = [12, 12]
        if truth is not None:
            handle['ground_truth/sound_speed_mps'] = truth
    run = SimpleNamespace(output_dir=str(tmp_path), backend='usct',
                          evaluation=protocol(region='foreground'),
                          inputs={'source': str(source), 'problem': {'unknown': {'units': 'm/s'}}})
    reconstruction = tmp_path / 'reconstruction.npy'
    np.save(reconstruction, np.full((12, 12), 1501.))
    report, artifacts = evaluate(run, reconstruction, tmp_path)
    assert report['evaluation_status'] == 'unavailable' and not report['metrics']
    assert Path(artifacts['diagnostic_array']).is_file()
    json.dumps(report, allow_nan=False)
    if truth is not None:
        assert report['regional_metrics']['full_image']['metrics']['image.rmse'] == 1


def test_small_regions_do_not_invent_ssim_or_finite_perfect_psnr():
    truth = np.zeros((8, 8))
    mask = np.zeros_like(truth, dtype=bool)
    mask[3:5, 3:5] = True
    result = region_scores(truth, truth, mask, 1)
    assert result['metric_special_values']['image.psnr'] == '+infinity'
    assert result['metric_status']['image.ssim'] == 'unavailable_no_complete_window'
    assert 'image.ssim' not in result['metrics']


def test_new_usct_defaults_foreground_and_historical_plan_keeps_full_image():
    from cira.domain_flows.evaluation import protocol_options
    from cira.domain_flows.models import WorkflowDraft
    usct = WorkflowDraft(session_id='s').model_dump()
    assert protocol_options(usct)['region'] == 'foreground'
    assert protocol_options(usct, {'reference_sound_speed_mps': 1480})['background_value'] == 1480
    assert protocol_options(usct, {})['region'] == 'full_image'
    assert protocol_options({**usct, 'library_id': 'ct'})['region'] == 'full_image'
    usct.pop('evaluation_region')
    assert protocol_options(usct) == {'evaluator': 'inverse.evaluation.v1', 'region': 'full_image'}
    usct.pop('water_tolerance_mps')
    restored = WorkflowDraft.model_validate(WorkflowDraft.saved_fields(usct))
    assert restored.evaluation_region == 'full_image'
    assert restored.water_tolerance_mps == .1


def test_unavailable_diagnostics_do_not_plot_zero_convergence(tmp_path):
    from cira.diagnostics.panels import panels
    paths = panels(np.ones((8, 8)), trajectory=[{'iter': 1, 'residual_norm': None}], output=tmp_path)
    result = json.loads(Path(paths['panels']).read_text())
    assert result['capabilities']['reference_error']['reason'] == 'ground_truth_unavailable'
    assert result['residual']['status'] == 'unavailable'
    assert result['dynamics']['plotted_points'] == 0


def test_report_number_precision():
    from cira.number_display import format_number
    assert format_number(31.234567, 'image.psnr') == '31.23'
    assert format_number(.9876543, 'image.ssim') == '0.9877'
    assert format_number(1.234567e-8) == '1.23457e-8'
    assert format_number('LLM said 1.234567') == 'LLM said 1.234567'


def test_reevaluation_owns_panels_and_leaves_parent_unchanged(tmp_path):
    from cira.config import Settings
    from cira.experiments.service import ExperimentService
    from cira.models import StudySpec, RunSpec, RunResult
    from cira.evaluation import reevaluate
    from cira.diagnostics.service import generate, read_panels
    from cira.diagnostics.views import view

    service = ExperimentService(Settings(workspace=tmp_path/'work', data_root=tmp_path, knowledge_root=tmp_path/'knowledge'))
    study = StudySpec.model_validate_json((Path(__file__).parents[1]/'examples/fake-study.json').read_text())
    study.backend, study.algorithm, study.evaluation = 'usct', 'bent_ray_gn', protocol(region='full_image')
    service.store.create_study(study)
    source = tmp_path/'case.h5'
    with h5py.File(source, 'w') as handle:
        grid = handle.create_group('grid')
        grid.attrs['shape'] = [40, 40]
        grid.attrs['spacing_m'] = [.001, .001]
        handle['ground_truth/sound_speed_mps'] = phantom()
    output = tmp_path/'run'
    output.mkdir()
    reconstruction = output/'reconstruction.npy'
    np.save(reconstruction, phantom() + 2.)
    run = RunSpec(run_id='region-run', study_id=study.study_id, backend='usct', algorithm=study.algorithm,
                  case_id='phantom', parameters={}, seed=0, seconds=10, evaluation=study.evaluation,
                  versions={}, output_dir=str(output), inputs={'source': str(source),
                  'problem': {'unknown': {'units': 'm/s'}}})
    report, artifacts = evaluate(run, reconstruction, tmp_path)
    result = RunResult(run_id=run.run_id, status='completed', validation=report,
                       artifacts={'reconstruction': str(reconstruction), **artifacts})
    result.artifacts.update(generate(service.settings, run, result))
    with service.store.connect() as db:
        db.execute('INSERT INTO jobs(job_id,run_id,study_id,spec,status,created,result) VALUES(?,?,?,?,?,?,?)',
                   ('job-region', run.run_id, study.study_id, run.model_dump_json(), 'completed', 0, result.model_dump_json()))
    original = {path: Path(path).read_bytes() for path in result.artifacts.values()}
    revised = reevaluate(service, run.run_id, protocol(region='foreground'))
    assert revised['evaluation']['protocol']['region'] == 'foreground'
    assert all(Path(path).read_bytes() == data for path, data in original.items())
    descriptor = read_panels(service, study.study_id, run.run_id, revised['record_id'])
    assert descriptor['evaluation']['primary_region'] == 'foreground'
    assert read_panels(service, study.study_id, run.run_id)['evaluation']['primary_region'] == 'full_image'
    assert Path(revised['artifacts']['panels_image']).is_relative_to(output/'evaluations'/revised['record_id'])
    assert view(service, study.study_id, {'run_id': run.run_id, 'evaluation_id': revised['record_id']})['evaluation']['region'] == 'foreground'
    assert len(service.store.jobs()) == 1
