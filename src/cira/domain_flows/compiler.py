"""Compile a validated scientific workflow plan into concrete authorized studies and runs."""

import json
from pathlib import Path
import time

from ..models import EvaluationProtocol, ParameterRule, RunProposal, StudyPolicy, StudySpec


def compile_studies(flows, row, cases, *, metrics):
    from .evaluation import protocol_options
    from ..benchmarks import study_contract
    from ..policy import approve, current_approval
    from ..provenance import save_contract
    from ..scientific_contracts import StudyApproval

    plan = row["plan"]
    ids = []
    runs = []
    proposals = {}
    entries = []
    if (
        len(cases)
        * len(plan["methods"])
        * len(plan["seeds"])
        * plan["per_run_seconds"]
        + plan["preparation_seconds"]
        > plan["total_seconds"]
    ):
        raise ValueError(
            "Prepared case matrix exceeds the confirmed total wall-time allocation"
        )

    # Publish deterministic child identities before compilation. Cancellation
    # and restart can then fence even a partially created study, without
    # authorizing or launching any of its proposed runs.
    count = len(cases) * len(plan["methods"]) * len(plan["seeds"])
    row.update(
        study_ids=[row["id"] + "-" + str(i) for i in range(1, count + 1)],
        run_ids=[row["id"] + "-" + str(i) + "-run" for i in range(1, count + 1)],
        compilation_complete=False,
    )
    flows.save(row)
    index = 0
    for data in cases:
        for method in plan["methods"]:
            for seed in plan["seeds"]:
                flows._dispatch_check(row)
                index += 1
                sid = row["id"] + "-" + str(index)
                rid = sid + "-run"
                case_id = sid + "-case"
                evaluation = EvaluationProtocol(
                    protocol_id=row["id"] + "-evaluation",
                    partition="validation",
                    metric=plan["metric"],
                    definition=metrics[plan["metric"]],
                    # The evaluator checks image units, not the metric's dB
                    # or dimensionless output.
                    units="V" if plan["library_id"] == "eit" else data["problem"]["unknown"]["units"],
                    data_range=plan["data_range"],
                    grid=data.get("grid"),
                    direction="minimize"
                    if plan["metric"] in {"image.rmse", "voltage.rmse"}
                    else "maximize",
                    **protocol_options(plan, data),
                )
                required = method["native_description"].get(
                    "required_observation_domains"
                ) or [plan["observation"]["domain"]]
                views = data.get("views", {})
                domain = next((value for value in required if value in views), required[0])
                source = views.get(domain, data["source"])
                if data["problem"]["observation"]["domain"] != domain and domain not in views:
                    raise ValueError(
                        "Prepared acquisition has no compatible "
                        + domain
                        + " observation view"
                    )
                case = {
                    **data,
                    "problem": {
                        **data["problem"],
                        "observation": {**data["problem"]["observation"], "domain": domain},
                    },
                    "source": str(Path(source).relative_to(flows.settings.data_root)),
                    "backend": plan["library_id"],
                    "evaluation": evaluation.model_dump(mode="json"),
                    "parameters": method["parameters"],
                    "parameter_origins": method["origin_by_field"],
                    "run_controls": method["run_controls"],
                    "device": method["device"],
                    "deployment": {
                        **(
                            {"runtime_root": method["runtime_root"]}
                            if method["runtime_root"]
                            else {}
                        ),
                        **(
                            {"matlab_executable": method["matlab_executable"]}
                            if method["matlab_executable"]
                            else {}
                        ),
                        **(
                            {"green_device": 0}
                            if method["algorithm_id"] == "born"
                            and method["device"].startswith("cuda")
                            else {}
                        ),
                    },
                    "backend_binding": plan["binding"],
                    "data_class": (plan["asset"] or {}).get("visibility", "synthetic_public"),
                    **(
                        {"public_calibration": ["source_spectrum", "water_reference"]}
                        if plan["library_id"] == "usct"
                        else {}
                    ),
                }
                flows.records.put("workflow_case", case_id, case)
                flows.settings.cases[case_id] = case
                rules = {
                    k: ParameterRule(
                        kind="choice",
                        choices=[v],
                        permission="advanced" if k in method["advanced"] else "agent",
                    )
                    for k, v in method["parameters"].items()
                }
                spec = StudySpec(
                    study_id=sid,
                    objective=plan["objective"],
                    backend=plan["library_id"],
                    algorithm=method["algorithm_id"],
                    physics_variant=method["variant"],
                    candidate_code_revision=method["candidate_revision"],
                    case_id=case_id,
                    evaluation=evaluation,
                    baseline_parameters=method["parameters"],
                    seed=seed,
                    run_seconds=plan["per_run_seconds"],
                    research_intent="benchmark"
                    if plan["task_mode"] == "compare"
                    else "reproduce",
                    policy=StudyPolicy(
                        parameters=rules,
                        max_runs=1,
                        total_seconds=plan["per_run_seconds"],
                        per_run_seconds=plan["per_run_seconds"],
                        approved_by=plan["authorization_ref"],
                    ),
                )
                proposal = RunProposal(
                    run_id=rid,
                    seconds=spec.run_seconds,
                    seed=seed,
                    candidate_revision=method["candidate_revision"],
                    suite_id=row["id"] if plan["task_mode"] == "compare" else None,
                    suite_entry=str(index) if plan["task_mode"] == "compare" else None,
                    design={
                        "hypothesis_id": row["id"],
                        "intent": "reproduce",
                        "expected_observations": [
                            "Evaluate the frozen method on the declared observation view"
                        ],
                        "comparison_plan": plan["comparison"],
                        "controlled_factors": [
                            "acquisition",
                            "evaluation_protocol",
                            "seed",
                        ],
                        "fidelity": "pilot",
                    },
                )
                proposals[rid] = proposal.model_dump(mode="json")
                entries.append(
                    {
                        "entry_id": str(index),
                        "study_id": sid,
                        "case_id": case_id,
                        "method": {
                            "id": method["algorithm_id"],
                            "algorithm": method["algorithm_id"],
                        },
                        "seed": seed,
                        "proposal": proposals[rid],
                    }
                )
                # Establish ownership before publishing a study that the
                # workbench's background readers can discover.
                flows.projects.bind_study(row["session_id"], sid, row["task_id"])
                with flows.service.store.connect() as db:
                    exists = db.execute(
                        "SELECT 1 FROM studies WHERE study_id=?", (sid,)
                    ).fetchone()
                if not exists:
                    flows.service.store.create_study(spec)
                contract = save_contract(
                    flows.service.store,
                    study_contract(
                        spec,
                        flows.settings,
                        plan["authorization_ref"],
                        spec.research_intent,
                    ),
                )
                approval = StudyApproval(
                    contract_revision=contract.revision,
                    actor=plan["authorization_ref"],
                    datasets=[case_id],
                    executors=["local"],
                    candidate_revisions=[method["candidate_revision"]]
                    if method["candidate_revision"]
                    else [],
                    data_classes=[case["data_class"]],
                    compute_budget={
                        "max_runs": 1,
                        "total_seconds": plan["per_run_seconds"],
                        "per_run_seconds": plan["per_run_seconds"],
                    },
                )
                if current_approval(flows.service.store, sid) is None:
                    approve(flows.service.store, sid, approval)
                state = flows.service.store.state(sid)
                state.workflow_id = row["id"]
                state.goal_authorized = True
                state.stage = "VERIFY"
                state.baseline_run_id = rid
                flows.service.store.save_state(state)
                ids.append(sid)
                runs.append(rid)
    if plan["task_mode"] == "compare":
        with flows.service.store.connect() as db:
            body = {
                "suite_id": row["id"],
                "entries": entries,
                "comparison": plan["comparison"],
                "approved_by": plan["authorization_ref"],
                "rationale": plan["objective"],
                "reserved_walltime_ceiling": len(entries) * plan["per_run_seconds"],
            }
            db.execute(
                "INSERT OR IGNORE INTO benchmark_suites VALUES(?,?,?)",
                (row["id"], json.dumps(body), time.time()),
            )
    row.update(
        study_ids=ids,
        run_ids=runs,
        proposals=proposals,
        status="running",
        compilation_complete=True,
    )
    flows.save(row)
