"""Freeze new region choices without reinterpreting historical full-image plans."""

from pydantic import TypeAdapter

from .models import EvaluationOverrides

EVALUATION_FIELDS = ("data_range", "evaluation_mode")
_EVALUATION_OVERRIDES = TypeAdapter(EvaluationOverrides)


def explicit_evaluation_fields(spec, changes):
    """Keep legacy values and explicit edits, including edits equal to a default."""
    # Normalize only after applying the same field contract as WorkflowSpec.
    fields = _EVALUATION_OVERRIDES.validate_python(spec.get("evaluation_overrides"))
    if fields is None:
        fields = [name for name in EVALUATION_FIELDS if name in spec]
    return sorted(set(fields) | (set(changes) & set(EVALUATION_FIELDS)))


def apply_imaging_defaults(spec, evaluation, previous=None):
    overrides = explicit_evaluation_fields(spec, ())
    if previous:
        overrides = sorted(set(overrides) | {
            name for name in EVALUATION_FIELDS
            if name in spec and spec[name] != previous.get(name)
        })
    defaults = {"data_range": evaluation.get("data_range", 1.0),
                "evaluation_mode": evaluation.get("mode", "magnitude" if spec["library_id"] == "mri" else "real")}
    for name, value in defaults.items():
        if name not in overrides:
            spec[name] = value
        else:
            spec.setdefault(name, value)
    spec["evaluation_overrides"] = overrides


def protocol_options(plan, case=None):
    if plan['library_id'] == 'eit':
        return {'evaluator': 'inverse.evaluation.eit.v1', 'region': 'measurement_mask'}
    if plan['library_id'] in {'mri', 'deconvolution'}:
        return {'evaluator': 'inverse.evaluation.imaging.v1', 'region': 'full_image',
                'mode': plan.get('evaluation_mode', 'magnitude' if plan['library_id'] == 'mri' else 'real'),
                'spatial_axes': case.get('spatial_axes') if case else None}
    if 'evaluation_region' not in plan:
        return {'evaluator': 'inverse.evaluation.v1', 'region': 'full_image'}
    usct = plan['library_id'] == 'usct'
    background = (case.get('reference_sound_speed_mps') if case is not None
                  else plan['dataset']['reference_sound_speed_mps']) if usct else None
    region = plan['evaluation_region']
    if region == 'auto':
        region = 'foreground' if usct and background is not None else 'full_image'
    if region == 'foreground' and not usct:
        raise ValueError('Non-USCT foreground evaluation requires a declared foreground mask; choose full_image')
    if region == 'foreground' and background is None:
        raise ValueError('Foreground evaluation requires a declared case background speed; choose full_image')
    return {
        'evaluator': 'inverse.evaluation.v2', 'region': region,
        'background_value': background,
        'background_tolerance': plan.get('water_tolerance_mps', 0.1),
    }
