"""Project the EIT BenchLab contract and validate cases in its bound interpreter."""
import json


def description(record, variant=None):
    selected = variant or record["default_parameters"]["variant"]
    if selected not in record["variants"]:
        raise ValueError(f"Unknown EIT boundary model: {selected}")
    # The upstream schema describes the whole run; Harness edits its parameter block.
    schema = record["config_schema"]["$defs"]["Parameters"]
    fields = {**schema["properties"], "variant": {
        **schema["properties"]["variant"], "const": selected, "enum": [selected], "default": selected,
    }}
    return {**record, "library_id": "eit", "variant": selected,
            "display_name": f"L-BFGS-B + TV · {selected.upper() if selected == 'cem' else selected}",
            "task_types": ["reconstruction"], "outputs": ["conductivity_S_m"],
            "supported_devices": ["cpu"], "implemented": True, "iteration_unit": "L-BFGS-B update",
            "default_parameters": {**record["default_parameters"], "variant": selected},
            "config_schema": {**schema, "properties": fields}}


def resolve(backend, algorithm, parameters, controls, variant):
    selected = variant or parameters.get("variant", "cem")
    if parameters.get("variant", selected) != selected:
        raise ValueError("EIT parameter variant conflicts with the selected boundary model")
    value = {"name": algorithm, "parameters": {**parameters, "variant": selected}, "run_controls": controls}
    probe = ("import json, sys\nfrom eitbench import prepare_config\n"
             "print(prepare_config(json.loads(sys.argv[1])).model_dump_json())")
    return backend.query([json.dumps(value)], probe=probe), selected


def capability(backend, source, config, device):
    if device != "cpu":
        raise ValueError("EIT BenchLab supports CPU execution")
    probe = ("import json, sys\nfrom eitbench import load_case, prepare_config\n"
             "case = load_case(sys.argv[1]); config = prepare_config(sys.argv[2])\n"
             "print(json.dumps(dict(executable=True, device='cpu', case_id=case.case_id, "
             "variant=config.parameters.variant, mode=config.parameters.mode)))")
    return backend.query([str(source), str(config)], probe=probe)
