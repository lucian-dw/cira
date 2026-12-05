"""Standalone contracts: PYTHONPATH=src pytest -q tests/test_answer_presentation_v2.py."""
import copy
import hashlib
import json
from pathlib import Path

import pytest
from cira.number_display import format_number, metric_cell, metric_unit
from cira.agent.facts_projection import project_facts_for_model
from cira.agent.response_contract import choose_intent, response_contract
from cira.agent.answer_quality import assess_answer, answer_artifact
from cira.domain_flows.presentation import (clean_scientific_prose, result_summary,
    report_markdown, workflow_summary, primary_metrics, comparison_key)
from cira.personas import snapshot, REVISION


@pytest.mark.parametrize('value,metric,expected', [
    (.9841, 'image.ssim', '0.9841'), (.9811, 'image.ssim', '0.9811'),
    (1.004, 'image.rmse', '1.004'), (.996, 'image.rmse', '0.996'),
    (31.234567, 'image.psnr', '31.23'), (1.234567e-8, '', '1.23457e-8'),
    (0, 'image.rmse', '0'), (0, 'image.ssim', '0.0000'),
    ('+infinity', 'image.psnr', '∞'), (None, '', '—'), (float('nan'), '', '—'),
    (1e7, '', '1e+7'), (1584, 'pixels', '1584'), ('original prose 1.234567', '', 'original prose 1.234567'),
])
def test_number_display(value, metric, expected):
    assert format_number(value, metric) == expected


def test_error_unit_follows_the_declared_image_quantity():
    assert metric_unit('image.rmse', {'metric': 'other', 'units': 'm/s'}) is None
    assert metric_unit('image.mse', {'metric': 'image.rmse', 'units': 'm/s'}) == '(m/s)²'


@pytest.mark.parametrize('value', [0., .984123456789, 1.004000000001, -1.9827134456, 1e-20])
def test_metric_cells_preserve_raw_precision(value):
    cell = metric_cell(value, 'image.rmse', {'units': 'm/s'})
    assert cell['value'] == value
    assert cell['unit'] == 'm/s'
    json.dumps(cell, allow_nan=False)


@pytest.mark.parametrize('value,status', [(None,'missing'),(float('nan'),'nonfinite'),(float('inf'),'nonfinite'),('+infinity','positive_infinity'),('-infinity','negative_infinity'),('nan','undefined'),('bad','non_numeric')])
def test_exceptional_metric_states(value, status):
    cell=metric_cell(value, 'image.psnr')
    assert cell['status']==status and cell['value'] is None
    json.dumps(cell, allow_nan=False)


def fixture(**changes):
    return {'run_id':'run-a', 'case_identity':'case-one', 'algorithm':'straight_cgls', 'seed':0,
            'status':'completed', 'evaluation_status':'valid', 'metrics':{'image.rmse':1.00400000001,'image.ssim':.98412345678},
            'elapsed_seconds':0., 'protocol':{'protocol_id':'eval-v1','region':'foreground','units':'m/s'}, **changes}


def test_result_projection_keeps_numbers_identity_status():
    row=fixture();original=copy.deepcopy(row)
    value=result_summary(row)
    assert value['metrics']['RMSE']==row['metrics']['image.rmse']
    assert value['raw_metrics']['SSIM']==row['metrics']['image.ssim']
    assert value['metric_display']['SSIM']=='0.9841'
    assert value['seed']==0 and value['case_identity']=='case-one' and value['elapsed_seconds']==0.
    assert value['protocol']==row['protocol']
    assert row==original


def test_primary_region_wins_over_global_and_old_infinity():
    row=fixture(metric_special_values={'image.rmse':'+infinity'}, regional_metrics={'foreground':{'metrics':{'image.rmse':.1234567}}})
    assert primary_metrics(row)['image.rmse']==.1234567
    assert result_summary(row)['metrics']['RMSE']==.1234567


def test_report_groups_cases_and_protocols_preserves_invalid_and_zero():
    rows=[fixture(),fixture(run_id='run-b',case_identity='case-two',evaluation_status='invalid',evaluation_reason='未达到指定协议要求'),fixture(run_id='run-c',protocol={'protocol_id':'eval-v2','units':'m/s','region':'foreground'})]
    report=report_markdown({'id':'flow-a','plan':{'library_id':'usct','methods':[{'algorithm_id':'straight_cgls'}]}},rows)
    assert report.count('## ')==3
    assert '未通过' in report and '1.004' in report and '0.9841' in report
    assert '| 0 |' in report and '| 0 |\n' in report
    assert 'evidence:run/run-a' in report and 'evidence:run/run-c' in report
    assert '协议：eval-v2' in report


def test_missing_units_and_regions_stay_explicit():
    assert metric_unit('image.rmse', {}) is None
    assert metric_unit('image.ssim', {}) == '无量纲'
    summary=result_summary(fixture(protocol={}))
    assert summary['units'] is None and summary['region']=='区域待确认'
    report=report_markdown({'id':'flow','library_id':'usct'},[fixture(protocol={})])
    assert '单位待确认' in report


def test_evaluation_revision_is_retained():
    row=fixture(evaluation_ref={'kind':'evaluation','id':'eval-new'})
    assert result_summary(row)['evaluation_ref']==row['evaluation_ref']


def test_comparison_keys_require_same_case_and_protocol():
    assert comparison_key(fixture())==comparison_key(fixture(run_id='new'))
    assert comparison_key(fixture())!=comparison_key(fixture(case_identity='other'))
    assert comparison_key(fixture())!=comparison_key(fixture(protocol={'region':'full_image'}))


def test_workflow_projection_preserves_group_mapping():
    summary=workflow_summary({'id':'flow','status':'completed','plan':{'library_id':'usct'},'nodes':{},'report':{'results':[fixture()],'comparison_groups':{'g':['run-a']}}})
    assert summary['comparison_groups']=={'g':['run-a']}
    assert summary['results'][0]['metrics']['RMSE']==1.00400000001


@pytest.mark.parametrize('source', [
    '标题\n---\n\n正文', '不是测试通过，而是尚未运行。', r'$$\boxed{\frac{a}{b}}$$',
    '````python\ntext="\\(x\\)"\n```\n---\n````', '    ---\n    \\(a\\)\n',
    '1. 步骤\n\n   $$\n   x=y\n   $$\n\n   接着解释。',
])
def test_cleanup_preserves_source(source):
    assert clean_scientific_prose(source)==source


def test_fact_projection_preserves_execution_semantics_and_redacts_credentials():
    facts={'authority':{'allowed_paths':['src'],'budget':7200},'project':{'id':'p','root_uri':'/work'},
           'task_checkpoint':{'constraints':['保持评价协议'],'completed_work':['基线完成'],'next_step':'候选B'},
           'parameter_projection':{'max_iterations':100},'memory_status':{'status':'indexing'},
           'connection':{'api_key':'secret','url':'https://example.test'},'facts_source':{'version':3}}
    original=copy.deepcopy(facts);projected=project_facts_for_model(facts)
    assert projected['task_checkpoint']==facts['task_checkpoint']
    assert projected['authority']==facts['authority']
    assert projected['project']==facts['project']
    assert projected['parameter_projection']==facts['parameter_projection']
    assert projected['connection']['api_key']=='[credential redacted]'
    assert facts==original


@pytest.mark.parametrize('text,intent', [
    ('为什么 TV 会保留边缘？','explain'),('推导伴随梯度，并说明假设。','derive'),
    ('帮我修改 regularization.py 的梯度','implement'),('分析这组实验结果','analyze'),
    ('设计一个条件先验方案','design'),('运行一次基线','execute'),('接下来呢？','auto'),
])
def test_response_intent(text,intent):
    assert choose_intent(text)==intent
    assert response_contract(text)['intent']==intent


def test_structured_role_uses_machine_contract():
    assert choose_intent('解释一下',structured=True)=='structured'
    assert choose_intent('解释一下',role='analysis')=='structured'
    assert choose_intent('anything',role='workflow')=='analyze'


def test_answer_quality_observes_without_rewriting():
    source='不是梯度错误，而是尺度失配。\n\n$$\n\\boxed{\\frac{a}{b}}\n$$'
    artifact=answer_artifact(source,session_id='s',turn_id='t')
    assert artifact['markdown']==source
    assert artifact['source_sha256']==hashlib.sha256(source.encode()).hexdigest()
    assert artifact['quality']['findings'] and artifact['quality']['mutated'] is False


@pytest.mark.parametrize('source', [
    '```text\n不是甲，而是乙\n```', '`不是甲，而是乙`',
    '$\\text{不是甲，而是乙}$', '> 不是甲，而是乙',
    '“不是甲，而是乙”是引文。', '[记录](https://example.test/不能说)',
])
def test_quality_protected_regions(source):
    assert assess_answer(source)['findings']==[]


def test_prompts_versioned_and_assembled():
    from cira.branding import render_persona

    root=Path(__file__).parents[1]/'src/cira/resources/prompts'
    for persona in ('guided','researcher','evaluator'):
        value=snapshot(persona)
        assert value['persona_revision']==REVISION
        expected=render_persona(value['persona_prompt'])+'\n'+(root/'presentation.zh.md').read_text()
        assert (root/'assembled'/f'system-{persona}.zh.md').read_text()==expected
    assert '保留两位小数' not in (root/'presentation.zh.md').read_text()


def test_structured_prompt_is_separate_in_context_source():
    path=Path(__file__).parents[1]/'src/cira/agent/context.py'
    source=path.read_text()
    assert "load('presentation-structured' if structured_output else 'presentation')" in source
    assert "pop(\"constraints\"" not in source and "pop(\"completed_work\"" not in source


def test_eit_report_compares_measured_voltage_residuals():
    protocol = {"metric": "voltage.rmse", "units": "V", "region": "measurement_mask"}
    row = fixture(algorithm="lbfgsb_tv", variant="cem", protocol=protocol,
                  metrics={"voltage.rmse": .003, "voltage.difference_rmse": .001},
                  parameter_resolution={"effective": {"mode": "absolute"}})
    report = report_markdown({"id": "eit-flow", "library_id": "eit"}, [row])
    assert "CEM · 绝对" in report
    assert "绝对电压 RMSE（V）" in report and "差分电压 RMSE（V）" in report
    assert "PSNR" not in report
