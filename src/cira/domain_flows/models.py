from typing import Any, Literal
from pydantic import Field
from ..models import Model

EvaluationOverrides = list[Literal["data_range", "evaluation_mode"]] | None


class DatasetPlan(Model):
    kind: Literal["synthetic", "case", "openbreastus", "nbpslice2d", "property_map", "ct_case", "eit_case", "fttt_case", "mri_case", "deconvolution_case"] = (
        "synthetic"
    )
    asset_id: str | None = None
    shape: list[int] = Field(
        default_factory=lambda: [32, 32], min_length=2, max_length=2
    )
    transducers: int = Field(default=16, ge=4)
    files: list[str] = Field(default_factory=list)
    sample_indices: list[int] = Field(default_factory=lambda: [0])
    sample_axis: int = Field(default=2, ge=0, le=2)
    spacing_m: list[float] | None = None
    source_spacing_m: tuple[float, float] | None = None
    field_of_view_m: tuple[float, float] | None = None
    sample_index: int | None = Field(default=None, ge=0)
    ring_radius_m: float | None = Field(default=None, gt=0)
    ring_center_m: tuple[float, float] = (0.0, 0.0)
    ring_start_angle_deg: float = 0.0
    crop_pixels: tuple[int, int, int, int] | None = None
    water_padding_pixels: tuple[int, int] = (0, 0)
    flip_y: bool = False
    flip_x: bool = False
    anti_alias: bool = True
    dataset_name: str | None = None
    image_axes: Literal["yx", "xy"] = "yx"
    sound_speed_units: Literal["m/s", "km/s"] = "m/s"
    reference_sound_speed_mps: float = Field(default=1500, gt=0)
    public_image_bounds: tuple[float, float] | None = Field(
        default=None, description="Optional public CT data range metadata, independent of evaluation data_range and solver min_value/max_value constraints."
    )


class ObservationPlan(Model):
    strategy: Literal["surrogate_tof", "existing", "kwave", "import_pressure"] = (
        "surrogate_tof"
    )
    domain: Literal["features", "frequency", "line_integral", "boundary_voltage", "kspace", "image"] = "features"
    frequencies_hz: list[float] = Field(
        default_factory=lambda: [150000, 200000, 250000]
    )
    picker: Literal["xcorr", "envelope", "aic"] = "xcorr"
    matlab: str = "matlab"
    kwave_path: str = ""
    kwave_backend: Literal["cpu", "gpu"] = "cpu"
    source_frequency_hz: float = Field(default=200000, gt=0)
    maximum_frequency_hz: float = Field(default=250000, gt=0)
    density_kg_per_m3: float = Field(default=1000, gt=0)
    speed_bounds_mps: list[float] = Field(default_factory=lambda: [1300, 1700], min_length=2, max_length=2)
    channel_axes: str = "tx,rx,time"
    water_dataset: str | None = None
    grid_file: str | None = None
    pulse_duration_s: float | None = Field(default=None, gt=0)


class MethodPlan(Model):
    algorithm_id: str = "straight_cgls"
    variant: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    advanced: list[str] = Field(default_factory=list, description="Advanced parameter names explicitly specified or confirmed by the user.")
    run_controls: dict[str, Any] = Field(default_factory=lambda: {"max_iterations": 20})
    device: Literal["cpu", "cuda"] = "cpu"
    candidate_revision: str | None = None
    runtime_root: str | None = None
    matlab_executable: str | None = None
    origin_by_field: dict[str, str] = Field(default_factory=dict)


class WorkflowSpec(Model):
    """User-editable scientific plan, shared by tools and the configuration card."""

    environment_id: str = "local"
    library_id: Literal["usct", "fttt", "eit", "ct", "mri", "deconvolution"] = "usct"
    task_mode: Literal["reproduce", "compare", "explore"] = "reproduce"
    objective: str = "Run a reproducible USCT baseline"
    dataset: DatasetPlan = Field(default_factory=DatasetPlan)
    observation: ObservationPlan = Field(default_factory=ObservationPlan)
    methods: list[MethodPlan] = Field(
        default_factory=lambda: [MethodPlan()], min_length=1, max_length=12
    )
    seeds: list[int] = Field(default_factory=lambda: [0], min_length=1)
    per_run_seconds: float = Field(default=120, gt=0)
    preparation_seconds: float = Field(default=600, gt=0)
    total_seconds: float = Field(default=1800, gt=0)
    concurrency: int = Field(default=1, ge=1)
    comparison: Literal[
        "same_acquisition", "matched_model_validation", "resource_tradeoff"
    ] = "matched_model_validation"
    metric: Literal["image.rmse", "image.psnr", "image.ssim", "voltage.rmse"] = "image.rmse"
    data_range: float = Field(default=100, gt=0)
    evaluation_mode: Literal["real", "magnitude", "complex"] = "real"
    evaluation_overrides: EvaluationOverrides = Field(
        default=None, description="Explicit evaluation choices; null preserves legacy saved values."
    )
    evaluation_region: Literal["auto", "foreground", "full_image", "measurement_mask"] = "auto"
    water_tolerance_mps: float = Field(default=0.1, ge=0)
    regeneration: Literal["none", "observations", "all"] = "none"
    parent_workflow_id: str | None = None
    parent_run_ids: list[str] = Field(default_factory=list)


class WorkflowDraft(WorkflowSpec):
    session_id: str
    persona_id: Literal["guided", "researcher", "evaluator"] = "researcher"

    @classmethod
    def saved_fields(cls, value):
        """Read saved plans using their original evaluation protocol."""
        fields = {key: value[key] for key in cls.model_fields if key in value}
        fields.setdefault("evaluation_region", "full_image")
        return fields
