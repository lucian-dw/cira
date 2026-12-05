# MRI and deconvolution workflows

MRI and deconvolution share the pinned imaging-lab installation with CT. Their
workflow inputs are registered request files, not CT catalogs or USCT cases.
The public solver runner executes one algorithm; the harness owns frozen inputs,
wall-time, output collection and independent evaluation.

## Register a case

Choose `mri_case` with library `mri`, or `deconvolution_case` with library
`deconvolution`. Register a JSON/YAML request using imaging-lab's native
`modality`, `inputs`, and `model` fields. Every array is an explicit NPY reference
`{path: image.npy}` or NPZ reference `{path: input.npz, key: observation}`.
References resolve relative to the request file and must remain within its
containing directory, including after symlink resolution. No downloads, pickle
arrays or implicit broadcasting are supported. An absolute path within that
same directory is accepted and canonicalized when frozen.

For chat uploads, `register_attachment_dataset` accepts the request attachment ID
and an `array_attachments` mapping from its relative filenames to same-session
uploaded array IDs, for example `{"input.npz": "attachment-..."}`. It materializes
a private case without exposing reference arrays to the solver. An existing
request inside a trusted local project can instead be registered with
`register_project_dataset`; arbitrary host paths are not accepted by that tool.

The request's `task_type` (default `reconstruction`), optional `fidelity`, and
`problem_constraints` describe the scientific problem. Select algorithms,
parameters, device and iteration budget in the workflow, which owns these
choices rather than inheriting `algorithm`, `params`, `device`, or
`stopping_policy` from the request. Native capability metadata remains the source
of parameter validation and runtime availability.

MRI uses observation strategy `existing` and domain `kspace`. Deconvolution uses
`existing` and `image`. The request's sampling or boundary selects the default
physics variant; an explicit workflow selection must agree. Calibration methods
remain discoverable, but require a dedicated calibration workflow and cannot be
submitted as image reconstruction. Blind deconvolution uses an explicit
`task_type: blind_deconvolution`, `model.kernel_shape`, and observation plus
optional initial PSF. A known-PSF request cannot silently become a blind task.

## Preserve scientific meaning

- MRI k-space is finite native complex data, with explicit batch and coil axes.
  Cartesian masks match its shape and are binary. Non-Cartesian data requires
  a trajectory and declared units. Spatial shape and axis order are explicit.
  Only centered, orthonormal FFT conventions are accepted. Sensitivity maps,
  weighting and object scale are not normalized by the harness.
- Deconvolution observations are finite real arrays with explicit 2D/3D spatial
  axes and optional last channel. A known PSF has spatial axes only and an
  explicit zero-displacement origin. Declare periodic/zero boundary and
  Gaussian/Poisson noise. Known PSFs are never normalized automatically.
- Optional `data_weights` are finite, real, nonnegative inverse variances with
  exactly the observation shape. They pass unchanged to methods supporting WLS
  or Gaussian weighting; the numerical library rejects unsupported objectives.
- Poisson reconstruction follows `mean = gain * H(x) + background`. The output is
  the object `x`; the harness neither divides it by gain nor subtracts background.
  Declared gain and background pass unchanged to the numerical library.
- Preparation and staging preserve array dtype and values. Reconstruction files
  retain complex phase. Native output metadata records each named output's
  shape, dtype, axes, representation and scale; execution success is separate
  from convergence and from availability of reference metrics.

## Independent evaluation

An optional request section identifies the evaluator-only reference:

```yaml
evaluation:
  reference: {path: input.npz, key: reference}
  data_range: 0.9
  mode: magnitude  # MRI: magnitude or complex. Deconvolution: real.
```

The initial workflow defaults to that range/mode. Explicit workflow settings are
authoritative and are frozen in the evaluation protocol.
New drafts retain which evaluation fields were explicitly set. Changing datasets
updates only untouched defaults; saved historical drafts without this information
keep their existing settings. If saving changes the displayed evaluation settings,
the editor requires reviewing them before a second run confirmation.

Reference files remain in the private prepared case. Solver staging extracts only allowlisted input
arrays into separate NPY files, even when observations and reference share one
NPZ archive. It never passes `evaluation` or an archive's unrelated members to
the numerical runner. All selected inputs and references participate in content
identity and reuse checks.

The independent `inverse.evaluation.imaging.v1` evaluator performs no intensity
fitting, clipping or phase alignment. Magnitude MRI compares absolute values;
complex MRI uses squared absolute differences and does not report SSIM. Real
SSIM averages valid local population-moment windows up to seven spatial pixels
or voxels, independently across batches/channels. The declared data range is
required for PSNR/SSIM. Perfect PSNR is recorded as an explicit `+infinity`
sentinel, never nonstandard JSON Infinity. Without a reference, reconstruction
still succeeds and image metrics are marked unavailable.

Two-dimensional diagnostic panels show magnitude for MRI, labeled in their
metadata, without changing the stored output or complex-mode scores. For batched,
multichannel or 3D output the display selects the first batch/channel and central
z slice, with that selection recorded. Scoring still covers the full declared
array. CT and USCT retain their existing evaluator contracts.


## Comparison and bundle boundaries

Single-result panels and `render_diagnostics` use the same display projection.
Comparisons accept an optional axis `selection`, such as `{"batch": 1}`,
`{"channel": 1}` or `{"z": 1}`. Each figure records representation, original and
display axes, selection, units and evaluation mode in `diagnostics.json`, together
with one common color scale. Three scientific channels are selected explicitly,
without RGB interpretation. Slice RMSE is labeled as a display statistic; the
saved independent evaluation continues to cover the full array.

Native dimensional contracts also apply at configuration and execution admission.
For example, shared CG deconvolution declares scalar `y,x` observations;
Richardson–Lucy declares 2D/3D with an optional last channel. The selected native
contract supplies these rules and remains available through algorithm details.

Raw NPZ bundle export checks the member names declared by the request, including
its exportable evaluation reference. Extra members produce an error before the
bundle directory is created. Prepare a normalized case and create a new experiment
to export those selected arrays. A legal archive is copied once per case with its
original bytes and request unchanged. Standard prepared workflows already export
separate selected NPY files. Existing data-class and private-evaluation rules apply.

For the official industrial/deep CT upgrade, installation profiles, local model
inputs and acceptance results, see [CT integration](ct-upstream-integration.md).
