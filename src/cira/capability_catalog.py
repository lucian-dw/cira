"""Release discovery hints and source-bound native capability snapshots.

The packaged index is deliberately not a parameter contract. Full contracts are
collected in the selected interpreter only when a library is installed, attached,
or explicitly inspected for the first time after upgrading an older binding.
"""

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from .backends.adapters import Benchlab, legacy_ct_description
from .backends.imaging import description, provider_id, variants

ADAPTER_VERSION = "v2"
RESOURCES = Path(__file__).parent / "resources"
# USCT v1 does not expose device metadata. These are the existing adapter's
# admitted device paths, not a claim that a device/runtime has been verified.
USCT_DEVICES = {
    ("bent_ray_gn", "eikonal_gn"): ["cpu"],
    ("born", "wkb_nonlinear"): ["cpu"],
    ("born", "wkb_fixed"): ["cpu"],
    ("born", "full_green_nonlinear"): ["cpu", "cuda"],
    ("born", "full_green_fixed"): ["cpu", "cuda"],
    ("fwi_wust", "wust"): ["cuda"],
    ("straight_cgls", "cgls"): ["cpu"],
    ("straight_sart", "sart"): ["cpu"],
    ("straight_sirt", "sirt"): ["cpu"],
}
INDEX_FIELDS = (
    "library_id", "algorithm_id", "variant", "display_name", "family", "description",
    "objective", "task_types", "outputs", "required_observation_domains", "required_inputs",
    "model_requirements", "runtime_requirements", "supported_devices", "implemented",
    "deployment_blockers",
)
READINESS_FIELDS = ("implemented", "dependency_installed", "runnable", "runtime_status", "dependencies")


def release_catalog():
    index = json.loads((RESOURCES / "algorithm-index.json").read_text(encoding="utf-8"))
    providers = json.loads((RESOURCES / "library-providers.lock.json").read_text(encoding="utf-8"))
    return {**index, "libraries": providers["libraries"]}


def index_row(row):
    return {key: row[key] for key in INDEX_FIELDS if key in row}


def discovery_receipt(row):
    """Keep runtime evidence in bindings; parameter contracts live in snapshots.

    This projection applies to new installations only. Older persisted receipts
    remain readable and keep their original comparison and replay identity.
    """
    fields = ("name", "modality", "geometry_types", "supported_physics_models", "variant") + READINESS_FIELDS
    return {**{key: row[key] for key in fields if key in row},
            "algorithm_id": row.get("algorithm_id", row.get("name")),
            "variants": row.get("variants", row.get("geometry_types", row.get("sampling", row.get("boundaries", []))))}


def catalog_metadata(binding, snapshot, release_revision):
    """Describe contract availability independently of runtime readiness."""
    if snapshot:
        status = "ready"
    elif not binding:
        status = "index_only"
    else:
        status = "stale" if binding.get("catalog_snapshot_id") else "missing"
    return {"catalog_status": status, "detail_available": bool(snapshot),
            "catalog_revision": snapshot["id"] if snapshot else release_revision,
            "catalog_snapshot_id": snapshot["id"] if snapshot else None,
            "source_revision": (binding or {}).get("source_revision"),
            "source": "generated_snapshot" if snapshot else "release_index"}


def snapshot_id(binding):
    return f"{provider_id(binding['library_id'])}:{binding['source_revision']}:{ADAPTER_VERSION}"


def matches(snapshot, binding, *, allow_legacy=False):
    return bool(isinstance(snapshot, dict) and snapshot.get("provider_id") == provider_id(binding["library_id"])
                and snapshot.get("source_revision") == binding.get("source_revision")
                and snapshot.get("adapter_version") in ({ADAPTER_VERSION, "v1"} if allow_legacy else {ADAPTER_VERSION}))


def validate_snapshot(snapshot):
    seen = set()
    if not snapshot.get("algorithms"):
        raise ValueError("Native capability discovery returned an empty catalog")
    for row in snapshot["algorithms"]:
        key = row["library_id"], row["algorithm_id"], row["variant"]
        if key in seen or provider_id(row["library_id"]) != snapshot["provider_id"]:
            raise ValueError("Duplicate or mismatched native capability: " + str(key))
        seen.add(key)
        schema = row["config_schema"]
        Draft202012Validator.check_schema(schema)
        # Defaults may omit parameters the user must supply. Validate every
        # provided value without pretending this is a complete run configuration.
        for error in Draft202012Validator(schema).iter_errors(row["default_parameters"]):
            if error.validator != "required" or error.absolute_path:
                raise error
    return snapshot


IMAGING_DISCOVERY = '''
import json
from inv_framework.capabilities import list_capabilities
print(json.dumps(list_capabilities(), allow_nan=False))
'''

USCT_DISCOVERY = '''
import json
from usctbench import list_algorithms
rows = []
for entry in list_algorithms():
    for variant in entry.variants:
        row = entry.describe(variant.id)
        row['configuration_schema'] = entry.parameter_model(
            {**row['default_parameters'], **variant.selectors}).model_json_schema()
        rows.append(row)
print(json.dumps(rows, allow_nan=False))
'''


def generate(binding, *, native_algorithms=None):
    """Read the exact frozen source with its selected runtime; never import it here."""
    if binding.get("source_manifest"):
        from .libraries import verify_binding_source
        verify_binding_source(binding)
    provider = provider_id(binding["library_id"])
    backend = Benchlab(binding["source_path"], provider,
                       python_executable=binding["python_executable"])
    rows = []
    if backend.imaging_api:
        records = native_algorithms
        if records is None:
            records = [dict(row, modality=domain)
                       for domain, value in backend.query([], probe=IMAGING_DISCOVERY).items()
                       for row in value["algorithms"]]
        for record in records:
            domain = record["modality"]
            rows.extend(description(domain, record, variant)
                        for variant in variants(domain, record))
    elif provider == "eit":
        from .backends.eit import description as eit_description
        records = native_algorithms if native_algorithms is not None else backend.query(["list", "--json"])
        rows = [eit_description(record, variant) for record in records for variant in record["variants"]]
    elif provider == "fttt":
        from .backends.fttt import description as fttt_description
        records = native_algorithms if native_algorithms is not None else backend.query(["list-algorithms", "--json"])
        rows = [fttt_description(record) for record in records]
    elif provider == "usct" and backend.current_api:
        rows = backend.query([], probe=USCT_DISCOVERY)
    else:
        # Preserve the older Benchlab adapter for existing, explicitly attached sources.
        records = native_algorithms
        if records is None:
            records = backend.query(["list-algorithms" if provider == "usct" else "list-solvers", "--json"])
        for record in records:
            choices = record.get("variants", record.get("geometry_types", []))
            for variant in choices:
                selected = variant["id"] if isinstance(variant, dict) else variant
                algorithm = record.get("algorithm_id") or record["name"]
                if provider == "usct":
                    row = backend.describe_algorithm(algorithm, selected).model_dump()
                    row["configuration_schema"] = backend.parameter_schema(row["algorithm_id"], row["default_parameters"])
                else:
                    row = legacy_ct_description(records, algorithm, selected)
                rows.append(row)
    for row in rows:
        row.setdefault("library_id", provider)
        row.setdefault("provider_id", provider)
        row.setdefault("family", row["algorithm_id"])
        if provider == "ct":
            row.setdefault("required_observation_domains", ["line_integral"])
        if provider == "usct":
            row.setdefault("supported_devices", USCT_DEVICES.get((row["algorithm_id"], row["variant"]), []))
        else:
            row.setdefault("supported_devices", ["cpu"])
        # Runtime observations belong to the install receipt, not this reusable contract.
        for field in ("dependency_installed", "runnable", "native_runnable", "runtime_status", "dependencies"):
            row.pop(field, None)
    return validate_snapshot({
        "id": snapshot_id(binding), "provider_id": provider,
        "source_revision": binding["source_revision"],
        "upstream_revision": binding.get("upstream_revision"),
        "adapter_version": ADAPTER_VERSION, "algorithms": rows,
    })
