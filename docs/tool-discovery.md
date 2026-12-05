# On-demand tools and algorithm discovery

The owned runtime exposes a small stable core instead of sending every tool
schema on every request. This is provider-neutral progressive disclosure, not
an automatic task router or an additional permission system.

## Flow

1. `discover_algorithms` with no filters returns the catalog's domain/task index.
   Filter by `library_id`, exact `task_type`, or metadata words for bounded
   candidates. The default page contains six variants. Missing task labels and
   runtime blockers remain explicit; discovery does not recommend a method or
   certify that it can run. Before a library is connected, entries are release
   index hints, not parameter contracts.
2. `discover_tools` lists capability groups, then compact names, descriptions and
   effects in a selected group. It does not generate deferred JSON schemas.
3. `load_tools` accepts exact names and exposes their complete schemas on the next
   model request. A selected algorithm's full contract is available through
   `describe_catalog_algorithm` after installing or attaching its library.
   Native defaults and scientific validation remain authoritative.

The fresh workspace catalog has 13 tools, including discovery.
`list_scientific_capabilities` retains the complete list of compact method rows;
`list_capabilities` returns an `algorithm_domains` index instead of repeating
every algorithm. Neither listing eagerly generates detailed parameter schemas.

## Installed-library catalogs

- `library-providers.lock.json` contains repository versions and installation
  metadata. `algorithm-index.json` contains compact method/variant hints for CT,
  USCT, MRI and deconvolution, without full schemas or default parameter sets.
  The former bundled `capability-catalog.lock.json` is no longer used.
- Installing or attaching a library freezes its source, then queries native
  capabilities through the selected Python interpreter. The resulting validated
  snapshot contains defaults, configuration schemas and scientific contracts.
  imaging-lab provides CT, MRI and deconvolution through the existing `ct`
  installation key; USCT remains separate.
- Snapshots are `capability_snapshot` records in `scientific_records`. Their ID
  combines provider, the existing frozen source content identity and adapter
  version (`<provider>:<source_revision>:v1`). Bindings reference them with
  `catalog_snapshot_id`; `catalog_revision` allows views to reload when that
  contract changes. This reuses source identity rather than introducing a second
  content-hash system.
- An installed snapshot replaces that provider's release index, including methods
  newly added by the connected source. Uninstalled libraries return
  `catalog_status: index_only` and `detail_available: false`. Missing or outdated
  snapshots are explicit (`missing` or `stale`) and browse views fall back to
  labeled index entries, never stale parameter defaults.
- An explicit detail request can generate a missing snapshot for an older
  binding. Normal startup and list/discovery calls do not import native libraries
  or regenerate snapshots. A failed generation reports the error and does not
  replace the previous stored snapshot. Reattach the library to update its source
  and directory together; refreshing the UI alone only rereads status.
- A valid snapshot is `ready` with `detail_available: true`; this describes
  metadata availability, not numerical acceptance. Dependency, device, input,
  task and deployment blockers still apply. Parameter forms reload when catalog
  identity or status changes and do not render unavailable schema details.
- Confirmed experiments retain their selected method contracts with the frozen
  source binding. They do not copy every method or switch to a later global
  catalog during execution. Updating a library affects subsequent experiments.

## Availability in the current task

The shared installation remains `ct`; `library_id` retains CT/MRI/deconvolution
modality. The catalog and algorithm detail responses expose `availability` alongside
the existing readiness/blocker fields. It distinguishes unconfigured libraries,
unavailable catalogs, missing dependencies, deployment blockers, unmet conditions,
conditions satisfied and unverified runtime. Discovery's top-level
`execution_status: not_verified_for_current_task` applies to every returned row.
Numerical evidence continues to come from the saved Run and its conditions.

Conditional native dependencies are evaluated for the selected variant. For
non-Cartesian MRI, a missing `torchkbnufft` is reported as `dependency_missing`,
with `missing_dependencies`, the bound `python_executable` and its
`dependency_install_command` in discovery, Agent detail and the library card.
Install into that environment, then reattach it to refresh the native receipt.
Other unresolved task conditions remain pending; Cartesian MRI does not inherit
the non-Cartesian dependency.

An installed CT-only source exposes MRI/deconvolution as release-index hints with
`unsupported_by_active_source`. Detail requests return the same status and an
attach-imaging-lab next step, with no borrowed parameter schema. Attaching the
pinned source replaces the active catalog for new work; historical Runs retain
original source/contract snapshots. List and startup reads stay passive.

Native details include spatial dimensions, input axes and applicability. Exact
axis/dimension contracts are checked both when validating an experiment card and
at native admission. Symbolic/coupled rules continue through the native runner.
For example, CG deconvolution accepts scalar 2D observations; Richardson–Lucy
accepts supported 2D/3D and channel layouts. VarNet checkpoint staging, FDK CUDA
isolation and calibration-only tasks retain their specific blockers.

## State, compatibility and caching

- `ToolSpec` accepts an existing schema dictionary or a lazy schema factory.
  `schema` materializes and caches the concrete contract on that spec.
- `snapshot()` retains every binding in the current execution scope for MCP and
  compatible remembered calls. `provider_snapshot()` controls only schema
  disclosure. Existing live admission and action-policy checks still run.
- Selected names are session-scoped and durable in the additive v7 table
  `agent_tool_loads`. An unavailable name cannot be loaded. Invalid mixed batches
  are atomic, repeated loads are idempotent, and restored names are intersected
  with the current registry.
- Loading is an R0 state change. The existing response barrier prevents a
  rejected, truncated or cancelled stream from persisting a speculative load.
  It grants no execution permission and needs no new approval by default.
- Registry order and all four provider serializers preserve the stable core and
  append selected schemas. Token measurement follows the same order. A changed
  catalog resets native continuation once; repeated loads preserve it.
  Anthropic retains its existing cache breakpoint on the current tail. These
  tests verify content prefixes, not live provider cache hits or billing.
- Explicit narrow analysis/tool-name packs stay immediately available without
  an extra discovery round trip. No provider-specific tool-search API, new
  dependency, or keyword-based intent router was added.

## Design references

The design follows the compact-index/selected-contract pattern documented by
[Claude Code MCP tool search](https://code.claude.com/docs/en/mcp#scale-with-mcp-tool-search)
and [OpenAI tool search](https://developers.openai.com/api/docs/guides/tools-tool-search).
It keeps the existing standard function-tool adapters so older and compatible
providers need no new server feature. This implementation does not vendor their
code.

## Verification

Run `python -m pytest -q -ra`. Focused regression files include
`tests/test_lazy_tools.py`, `tests/test_algorithm_discovery.py`,
`tests/test_capability_catalog.py` and `tests/test_catalog_replay_contract.py`.
Frontend state and interrupted reload coverage is in
`frontend/tests/imaging-libraries.test.mjs` and
`frontend/tests/imaging-setup.dom.test.cjs`. Run `npm run check`, `npm test` and
`npm run build` from `frontend` after changes.

The earlier tool-disclosure baseline measured actual HTTP request tool arrays
using deterministic mock responses. Their size
fell by 68.81–69.32% for a fresh workspace session versus the previous 25-tool
catalog. These are UTF-8 byte measurements, not model-token or cost savings.
Previously loaded schemas remain available, so a long session's catalog can grow.


## Real-model task acceptance — 2026-11-11

All tasks used the configured official DeepSeek `deepseek-flash` through
OpenAI Responses, requested effort `low`, 32,000-token window and 2,048-token
output reserve. The model chose discovery, loading, native-description, dataset
registration and experiment-card calls. An operator handled existing action
approvals and the product confirmation endpoint. Execution used the pinned CPU
backend and the normal worker/evaluator/report chain.

The first MRI trace searched five tool groups to find the scientific workflow
operations. The local change adds compact group descriptions and suggests batch
loading the relevant science tools. No routing layer or additional permission
was introduced. Constant execution-evidence status is returned once per discovery
page, keeping all default six-row pages within the existing inline-output limit.

| Task / pass | Model requests | Tool calls | Discover / load calls | Input / output tokens | Cached tokens | Estimated USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| D1 MRI before group guidance | 12 | 21 | 6 / 2 | 137,465 / 3,290 | 87,296 | 0.009761 |
| D1 MRI first improved pass | 11 | 12 | 3 / 1 | 89,827 / 2,018 | Partial: 9/11 requests reported | 0.004223 |
| D1 MRI final bounded-output pass | 13 | 23 | 6 / 1 | 170,877 / 3,396 | 109,824 | 0.011525 |
| D2 WLS comparison + final contract query | 25 | 32 | 7 / 2 | 321,449 / 8,190 | Partial: 23/25 requests reported | 0.021953 |
| D3 VarNet + final capability query | 12 | 20 | 3 / 1 | 138,905 / 4,553 | 111,872 | 0.007122 |

D1 completed the CG-SENSE card → explicit confirmation → real reconstruction →
result/diagnostic/report analysis. D2 compared strengths 0.04 and 0.08 on the same
8×12 weighted Gaussian observation: RMSE 0.01602/0.02866, PSNR 35.91/30.85 dB,
SSIM 0.99724/0.99314. It reused loaded tools and retained native stopping reasons.
A separate ordinary study reproduced the same model-selected configurations for
public common-scale rendering and raw-NPZ export/replay. D3 read the deployment
blocker and explained the checkpoint/integration requirements; it created no Run.
The final contract query also distinguished scalar CG from multichannel/3D RL.

The first improved MRI pass reduced group browsing from five calls to two; the
final pass needed three group calls, including one invalid group correction, and
more input/report reads. Its total cost exceeded the baseline. These individual
traces support retaining clearer group descriptions and batch-load guidance;
they provide no general cost-savings estimate. Prices, cache coverage, histories,
operator waits and the final pass's explicit Task ownership differ and are recorded.
No repeated/invalid `load_tools` batch occurred in the successful tasks.

D1 and D2 each needed one dataset-registration approval and one workflow
confirmation. D2's analysis hit the 2,048-token output limit once, then completed
after a short continuation request. The initial test driver also attempted project
commands before creating an owning Task; that driver was corrected. The initial
WLS request used an invalid `weights` input name; correcting the acceptance input
to native `data_weights` allowed the real comparison to complete. The failed
attempt remains in the evidence and is excluded from the successful-task table.

Total estimated API cost, including the initial failed WLS attempt and all
continuations/queries, was USD 0.066555. Amounts use each request's saved
`deepseek-flash-20261031` pricing snapshot (source:
`https://api-docs.deepseek.com/quick_start/pricing/`); the provider reported token
usage. Missing cache buckets remain unknown. `llm-summary.json` records complete
usage, per-request cache coverage, pricing, wire tool-array bytes, elapsed model
time, approvals, corrections and turn endings (archived externally with credentials omitted).
