# Official imaging-lab CT integration

The imaging provider remains `ct`, supplying the `ct`, `mri`, and
`deconvolution` domains through one source snapshot and numerical environment.
The default recipe pins gdx's official imaging-lab commit
`5a0f353527127916d2540b31717c1fd0c542e06a` (industrial CT integration), on top of
Harness `a0e672e11cf29ca5b79f9e98f7f3a6acf94089df`. The earlier
`codex/xjb-ct-delivery` branch remains historical reference; its bundled library
copy is not required. Numerical implementations stay in imaging-lab. The
adapter contract is v2; explicit detail requests rediscover older snapshots.
Existing saved runs retain their original source bindings and embedded v1
contracts; those replay without regenerating their catalog.

## Methods and budgets

All 15 additions are discoverable in the existing scientific workflow:

| Methods | Native outer budget for `run_controls.max_iterations` |
| --- | --- |
| `dip`, `inr` | `num_iterations` |
| `dmplug` | `epochs` |
| `dps`, `mcg`, `pgdm`, `ddim_dds`, `reddiff`, `hybridreg`, `psld`, `resample`, `diffstategrad`, `pmf_dds`, `pmf_lora_dds`, `budgeted_dps` | `num_inference_steps` |

CG, SIRT, latent/pixel optimization and LoRA adaptation remain independent
native parameters. DMPlug's sampling steps remain separate from its epoch
budget. Parameters, choices, nullability, bounds and nested schedule arrays
come from the source capability metadata. Seeds come from `run.seed`.

`budgeted_dps` is experimental: supply a nonempty `schedule_actions`, for example
`[[0, 2], [1, 3]]`, selecting valid views for the actual acquisition. Only
unmasked `torch` `parallel_2d` is admitted by the native validator. No recommended
schedule or reconstruction-quality claim is supplied by Harness.

## Installation and local resources

Use the existing install/attach flow. `base` supplies the basic PyTorch stack;
`diffusion` adds the source's diffusion dependencies, and `nasn` adds its NaSn
runtime dependencies. An undeclared profile is rejected before dependency
installation. Reusing an environment checks it without installing into it;
choose a new environment or explicitly repair and reattach an incompatible one.
These profiles install dependencies, not model weights. No training UI is added.

`weights` and `model_config` are local data inputs. Place them under the selected
Harness `data_root`; relative paths resolve there, or under the case's optional
`model_resource_root`. Absolute paths must also stay inside `data_root`. For example:

```yaml
name: dps
parameters:
  weights: models/dm4ct-pixel
  scale: 0.1
```

Preserve the native directory layout (`unet`, `scheduler`, and `vqvae` for latent
methods). A pMF safetensors file's adjacent JSON is included automatically; an
explicit `model_config` is fingerprinted separately. No weights are downloaded
or included in the application package.

Preparation fingerprints all selected model files. Preflight and execution
verify those bytes and copy them into public numerical input `models/`.
Execution writes relocated parameters to `numeric/algorithm-staged.yaml`.
Local loading is enforced with offline environment flags; the numerical library
also uses local-only model loaders. Missing or incompatible models remain
explicit preflight failures. An explicitly requested research bundle includes
its selected model inputs, potentially making that bundle large; ordinary
software builds do not. Bundles preserve parameter values and content hashes,
relocate their resource map, and reject changed resources during export.

Selected source code comes first in the numerical `PYTHONPATH`. Startup-provided
numerical dependency paths and allowlisted CUDA build variables are retained;
credentials are excluded. Linux isolation additionally requires dependency
paths to lie under explicitly mounted `runtime_roots` or standard runtimes.
Runtime receipts retain dependency search paths and package versions.

## CT data

Catalog cases retain their existing format. Native `execution.backend` is used
unless the case explicitly sets `numerical_backend`; otherwise the fallback is
`torch`. Device and physics variant remain explicit. Public staging retains
industrial geometry, including voxel/detector spacing and offsets, center,
vectors, window and detector masks. Zero-valued measurements are not interpreted
as missing data. ASTRA/NaSn require their native runtime and CUDA deployment;
CPU acceptance below does not establish those paths. FDK remains blocked in
Linux isolation; trusted local preparation delegates to the public CT validator.
VarNet retains its existing deployment restriction.

`DataAssets.register(..., kind="ct_case", library_id="ct")` accepts an existing
catalog, an external public CT JSON/YAML request, or a source toy NPZ. The latter
two are converted to a private catalog using the selected numerical interpreter.
The existing workflow then consumes that catalog. The lower-level conversion
also supports an explicit truth unit:

```python
backend.import_ct_source(
    "experiment.yaml", "new-private-directory", "industrial-example",
    truth_unit="normalized_inverse_length",
)
```

External tasks declare `model.geometry`, `model.measurement`, and
`inputs.observation`, with optional `inputs.valid_measurement_mask` and
`evaluation.reference`. NPY/NPZ references resolve within the task directory;
arrays retain their values, dtype and batch/grid axes. The default reference
unit is `normalized_inverse_length`; use the lower-level API with the actual
unit for physical-unit cases. Toy NPZ interpretation reuses the source
`toy_experiment`, retaining its backend, geometry and image scale/offset.

Imported `image_scale`/`image_offset` are forwarded only to methods declaring
those fields. Precedence is native default, imported case, explicit request;
resolution records `imported_case` or the explicit origin. Generated workflow
defaults do not accidentally override imported scales.

References remain private. Public solver staging contains only a zero-valued
truth shape placeholder and observed-data compatibility placeholders. Native
placeholder image scores are excluded; the owned evaluator reads the original
private reference after reconstruction. Observation-only cases have unavailable
image metrics rather than fabricated scores. Fixed-budget completion retains
native `converged=false`, stopping reason and cost diagnostics; it does not
create a convergence trajectory.

## Validation

Reproducible commands (replace the two numerical runtime paths):

```sh
IMAGING_LAB_SOURCE=/path/to/imaging-lab \
IMAGING_LAB_PYTHON=/path/to/numerical/python \
python -m pytest -q tests/test_ct_upstream_integration.py

python scripts/accept_imaging_cpu.py \
  --imaging-source /path/to/imaging-lab \
  --backend-python /path/to/numerical/python \
  --output /new/acceptance-directory --with-replay
```

On 2026-11-16, with the pinned source and numerical Python 3.10.14 / PyTorch 2.5.1:

- All 33 CT methods discovered, including all 15 additions; their budget mapping,
  nested schedule constraints, geometry/backend, scaling and private staging
  were checked.
- DIP and INR completed one real CPU optimization iteration each through owned
  preparation, preflight, execution and independent evaluation.
- DPS completed a CPU step with a small randomly initialized local UNet fixture,
  exercising model fingerprinting, staging, local loading and evaluation. This
  is interface acceptance, not pretrained-model effectiveness evidence.
- Five complete existing scientific workflows passed: CT, MRI with/without a
  reference, deconvolution with/without a reference. Independent native baselines
  matched. Five clean-workspace bundle replays produced identical arrays.
- Model-resource bundle relocation passed after removing the original source
  data/model directory; mutation and adjacent-JSON checks reject drift.
- Source CT regression subset: 27 passed, 3 skipped for unavailable ASTRA/CUDA
  dependencies. No pretrained weights were downloaded or GPU jobs launched.

Local acceptance evidence is in
`/tmp/harness-ct-upstream-final-acceptance-20261116` (including `acceptance-summary.json`
and `bundle-replay-report.json`); the full regression passed 667 tests (4
optional-dependency skips), and frontend checks, 81 tests and the production build
passed. The final compatibility suite passed 98 tests, including embedded v1
catalog replay for CT and USCT. This run does not establish pretrained
reconstruction quality, ASTRA/NaSn GPU deployment or a real-model Agent
conversation. The current
preview configuration has API disabled and the shell has no configured API key;
no credentials or model usage are fabricated.
