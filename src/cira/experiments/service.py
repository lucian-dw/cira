import json
import copy
import time
from pathlib import Path

from ..config import Settings
from ..models import ResourceRequest, RunProposal, RunResult, RunSpec, StudySpec, StudyState, TERMINAL
from ..state import Store
from .. import __version__
from ..backends.imaging import DOMAINS

VERSIONS = {
    "harness": __version__, "tools": "research-tools-v4", "evaluator": "inverse.evaluation.v1",
    **dict.fromkeys(DOMAINS, "7db81d213fe4f5c7b97c62114b8e5c3c5f63a0e8"),
    "usct": "bb1e326a2d6ba7c9695236538f59f7e0a165f6c0", "fake": "fake-phantom-v1",
}
FAKE_DEFAULTS = {"noise": 0.2, "delay": 0.05}


class ExperimentService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.store = Store(settings.workspace)

    def describe_algorithm(self, study_id: str) -> dict:
        spec = self.store.spec(study_id)
        if spec.backend == "fake":
            return {"algorithm": "fake-reconstruction", "simulated": True, "parameters": FAKE_DEFAULTS, "resume": False}
        from .native import frozen_settings, native_backend
        case = self.settings.cases.get(spec.case_id, {})
        settings = frozen_settings(self.settings, case)
        backend = native_backend(settings, spec.backend)
        algorithm = spec.algorithm_id or spec.algorithm
        binding = case.get('backend_binding')
        parameters = {**case.get('parameters', {}), **spec.baseline_parameters}
        if binding and binding.get('catalog_snapshot'):
            from ..libraries import Libraries
            result = Libraries(settings).configuration(
                spec.backend, algorithm, spec.physics_variant, parameters, binding=binding)
            result['case_capability'] = backend.describe_case(algorithm, result['variant'], case)
        else:
            result = backend.describe_algorithm(algorithm, variant=spec.physics_variant, case=case).model_dump(mode="json")
        if spec.backend == 'usct':
            fields = (result['config_schema'] if binding and binding.get('catalog_snapshot')
                      else backend.parameter_schema(algorithm, parameters))['properties']
            result['approved_parameters'] = {name: {**fields[name], 'approval': rule.permission}
                for name, rule in spec.policy.parameters.items() if name in fields}
        return result

    def inspect_case(self, study_id: str) -> dict:
        spec = self.store.spec(study_id)
        if spec.backend == "fake":
            return {"case_id": spec.case_id, "simulated": True, "shape": [32, 32], "units": "normalized", "observation_domain": "synthetic"}
        case = self.settings.cases[spec.case_id]
        # The model sees scientific metadata only, never private source arrays.
        return {"case_id": spec.case_id, "backend": spec.backend, "problem": case["problem"], "partition": case["partition"]}

    def resolve(self, study: StudySpec, proposal: RunProposal, purpose="search", *, binding=None, input_cache=None) -> RunSpec:
        policy = study.policy
        if not policy.enabled:
            raise ValueError("Study permission has been revoked")
        if proposal.seconds > policy.per_run_seconds:
            raise ValueError("Per-run time budget exceeded")
        if proposal.seed is not None and proposal.seed != study.seed:
            raise ValueError("Unapproved seed; this study fixes the seed")
        unknown = proposal.parameters.keys() - policy.parameters.keys()
        if unknown:
            raise ValueError(f"Unapproved parameters: {sorted(unknown)}")
        defaults = FAKE_DEFAULTS if study.backend == "fake" else self.settings.cases[study.case_id]["parameters"]
        if study.backend!='fake':
            defaults=self.settings.cases[study.case_id].get('algorithm_parameters',{}).get(study.algorithm_id or study.algorithm,defaults)
        parameters = {**defaults, **study.baseline_parameters, **proposal.parameters}
        for name, rule in policy.parameters.items():
            if name in parameters:
                rule.check(name, parameters[name])
        if study.backend == "fake":
            if (study.algorithm_id or study.algorithm) != "fake-reconstruction" or parameters.keys() - FAKE_DEFAULTS.keys():
                raise ValueError("Unknown fake algorithm or parameter")
            if not 0 <= parameters["noise"] <= 1 or not 0 <= parameters["delay"] <= 60:
                raise ValueError("Invalid fake parameters")
        evaluation = study.evaluation.model_copy(deep=True)
        if purpose == "test":
            evaluation.partition = "private_test"
        elif evaluation.partition == "private_test":
            raise ValueError("Private test is only available after candidate freeze")
        output = (self.settings.workspace / "runs" / proposal.run_id).resolve()
        if not output.is_relative_to(self.settings.workspace / "runs"):
            raise ValueError("Output escapes workspace/runs")
        run = RunSpec(run_id=proposal.run_id, study_id=study.study_id, backend=study.backend,
                       algorithm=study.algorithm, algorithm_id=study.algorithm_id, physics_variant=study.physics_variant,
                       candidate_code_revision=proposal.candidate_revision or study.candidate_code_revision, case_id=study.case_id, parameters=parameters,
                       seed=study.seed, seconds=proposal.seconds, evaluation=evaluation,
                       versions={**VERSIONS, 'evaluator': evaluation.evaluator}, output_dir=str(output), purpose=purpose,
                       contract_id=study.contract_id, contract_revision=study.contract_revision,
                       decision_id=proposal.decision_id, manifest_id='manifest-'+proposal.run_id,
                       request_identity=proposal.model_dump(mode='json', exclude_none=True), resources=proposal.resources)
        if run.backend != "fake":
            from ..libraries import Libraries
            from ..backends.registry import registry
            binding = binding or self.settings.cases[study.case_id].get("backend_binding")
            if not binding:
                libraries = Libraries(self.settings)
                binding = libraries.freeze_binding(libraries.binding(run.backend))
            run.inputs["backend_binding"] = binding
            registry.get(run.backend).prepare(self.settings, study, run, input_cache=input_cache)
        if run.resources is None:
            gpu = str(run.inputs.get('device', 'cpu')).startswith('cuda')
            run.resources = ResourceRequest(gpu_count=int(gpu), device_class='cuda' if gpu else 'cpu',
                cpu_threads=run.inputs.get('cpu_threads', 1), walltime_s=run.seconds)
        if run.resources.walltime_s and run.resources.walltime_s > run.seconds:
            raise ValueError('Resource wall-time exceeds the approved run deadline')
        from ..policy import admit
        admit(self.store, study, run)
        if run.candidate_code_revision and ':' in run.candidate_code_revision:
            from .candidates import Candidates
            Candidates(self).resolve(run.candidate_code_revision,study.study_id,verify=False)
        from ..research_scheduler import ExperimentAdmission
        ExperimentAdmission(self).check(study, proposal, run)
        return run

    @staticmethod
    def _admit_state(state, purpose):
        if state.paused:
            raise ValueError("Study is paused")
        if state.plan_stale:
            raise ValueError("Study plan is stale; revise and approve before submitting")
        if purpose == "search" and state.frozen_run_id:
            raise ValueError("Search is closed after candidate freeze")

    def validate(self, study_id: str, proposal: RunProposal) -> dict:
        study, state = self.store.spec(study_id), self.store.state(study_id)
        self._admit_state(state, "search")
        run = self.resolve(study, proposal)
        if state.remaining_runs < 1 or state.remaining_seconds < proposal.seconds:
            raise ValueError("Study experiment/time budget exceeded")
        native = {"valid": True, "simulated": True}
        if run.backend != "fake":
            from .native import preflight
            native = preflight(self.settings, study, run)
        return {"valid": True, "run": run.model_dump(mode="json"), "backend_validation": native}

    def submit(self, study_id: str, proposal: RunProposal, *, purpose="search", session_id=None, turn_id=None, _prepared=None) -> dict:
        return self.submit_batch(study_id, [proposal], purpose=purpose, session_id=session_id, turn_id=turn_id, _prepared=_prepared)[0]

    def _prepare_batch(self, study_id, proposals, purpose="search"):
        """Potentially slow native inspection runs before any reservation lock.

        This is a private, in-process optimization, not an authorization receipt.
        Every authority/configuration snapshot is rechecked at commit below.
        """
        study = self.store.spec(study_id)
        case = copy.deepcopy(self.settings.cases.get(study.case_id))
        execution = self.settings.execution
        from ..policy import current_approval
        approval = current_approval(self.store, study_id)
        with self.store.connect() as db:
            existing = {r[0] for r in db.execute("SELECT run_id FROM jobs WHERE study_id=?", (study_id,))}
        prepared = {}
        input_cache = {}
        binding = None
        if study.backend != "fake" and any(p.run_id not in existing for p in proposals):
            from ..libraries import Libraries
            libraries = Libraries(self.settings)
            binding = (case or {}).get("backend_binding") or libraries.freeze_binding(libraries.binding(study.backend))
        for proposal in proposals:
            if proposal.run_id in existing:
                continue
            run = self.resolve(study, proposal, purpose, binding=binding, input_cache=input_cache)
            if run.backend != "fake":
                from .native import preflight
                preflight(self.settings, study, run)
            prepared[proposal.run_id] = run
        return {"study": study, "case": case, "execution": execution, "approval": approval,
                "runs": prepared, "purpose": purpose,
                "requests": [p.model_dump(mode="json") for p in proposals]}

    def submit_batch(self, study_id: str, proposals: list[RunProposal], *, purpose="search", session_id=None, turn_id=None, _prepared=None) -> list[dict]:
        """All job, watch and budget reservations in a batch commit together."""
        if purpose not in {"search", "test"} or not proposals or len({p.run_id for p in proposals}) != len(proposals):
            raise ValueError("A batch requires distinct runs and a valid purpose")
        if purpose == "test" and len(proposals) != 1:
            raise ValueError("Only one final test is permitted")
        prepared = _prepared or self._prepare_batch(study_id, proposals, purpose)
        if prepared["purpose"] != purpose or prepared["requests"] != [p.model_dump(mode="json") for p in proposals]:
            raise ValueError("Prepared request identity changed; validate again")
        created = []
        reused = {}
        try:
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM studies WHERE study_id=?", (study_id,)).fetchone()
                if row is None:
                    raise KeyError(study_id)
                study = StudySpec.model_validate_json(row["spec"])
                state = StudyState.model_validate_json(row["state"])
                for proposal in proposals:
                    existing = db.execute("SELECT * FROM jobs WHERE run_id=?", (proposal.run_id,)).fetchone()
                    if existing:
                        original = RunSpec.model_validate_json(existing["spec"])
                        if original.request_identity is not None and original.request_identity != proposal.model_dump(mode='json', exclude_none=True):
                            raise ValueError('run_id already belongs to a different immutable request')
                        if (original.study_id != study_id or original.purpose != purpose or original.seconds != proposal.seconds
                                or (proposal.seed is not None and proposal.seed != original.seed)
                                or any(original.parameters.get(k) != v for k, v in proposal.parameters.items())):
                            raise ValueError("run_id already belongs to a different immutable configuration")
                        continue  # Idempotent recovery does not need renewed execution authority.
                    self._admit_state(state, purpose)
                    if (study != prepared["study"]
                            or self.settings.cases.get(study.case_id) != prepared["case"]
                            or self.settings.execution != prepared["execution"]):
                        raise ValueError("Study/configuration changed during preflight; validate again")
                    from ..policy import admit, budget_after_admission, current_approval
                    if current_approval(self.store, study_id, db=db) != prepared["approval"]:
                        raise ValueError("Approval changed during preflight; validate again")
                    if proposal.run_id not in prepared["runs"]:
                        raise ValueError("Job identity changed during preflight; inspect before retrying")
                    run = prepared["runs"][proposal.run_id]
                    totals = budget_after_admission(self.store, run, db=db)
                    admit(self.store, study, run, db=db, totals=totals)
                    if study.contract_id and purpose!='test':
                        from ..repeats import assess
                        repeat=assess(self.store,study_id,run)
                        if repeat['exact'] and not repeat['replicate_intent']:
                            reused[proposal.run_id]=repeat['exact'][-1]['run_id']
                            continue
                    if purpose == "test":
                        if not state.frozen_run_id or state.test_run_id:
                            raise ValueError("Test requires a frozen candidate and is evaluated once")
                        frozen = RunSpec.model_validate_json(db.execute("SELECT spec FROM jobs WHERE run_id=? AND study_id=?", (state.frozen_run_id, study_id)).fetchone()[0])
                        frozen_fields = ("backend", "algorithm", "algorithm_id", "physics_variant", "candidate_code_revision", "case_id", "parameters", "seed", "seconds", "native_config", "resources")
                        if any(getattr(run, field) != getattr(frozen, field) for field in frozen_fields) or run.evaluation.model_dump(exclude={"partition"}) != frozen.evaluation.model_dump(exclude={"partition"}):
                            raise ValueError("Test must use the frozen candidate configuration and protocol")
                    if totals["max_runs"] > study.policy.max_runs or totals["total_seconds"] > study.policy.total_seconds:
                        raise ValueError("Study experiment/time budget exceeded")
                    output = Path(run.output_dir)
                    if output.exists():
                        # A crash before SQLite commit may leave only the immutable spec.
                        saved = output / "spec.json"
                        if (not saved.is_file() or RunSpec.model_validate_json(saved.read_text(encoding="utf-8")) != run
                                or any(path.name not in {"spec.json", "algorithm.yaml", "manifest.json"} for path in output.iterdir())):
                            raise ValueError("Run output already exists with a different or executed configuration")
                    else:
                        output.mkdir(parents=True)
                        created.append(output)
                        with (output / "spec.json").open("x", encoding="utf-8") as handle:
                            handle.write(run.model_dump_json(indent=2) + "\n")
                    if run.native_config:
                        import yaml
                        (output / "algorithm.yaml").write_text(yaml.safe_dump(run.native_config, sort_keys=False), encoding="utf-8")
                    from ..provenance import freeze_manifest
                    freeze_manifest(db, self.settings, run)
                    now = time.time()
                    db.execute("INSERT INTO jobs(job_id,run_id,study_id,spec,status,created) VALUES(?,?,?,?,?,?)",
                               ("job-" + run.run_id, run.run_id, study_id, run.model_dump_json(), "queued", now))
                    self.store.reserve_run(db, run, study.policy.ledger_version)
                    self.store.create_watch(db, run, interval=self.settings.watch_interval_seconds, now=now, session_id=session_id, turn_id=turn_id)
                    from ..events import commit_event
                    commit_event(db, 'submitted:'+run.run_id, 'run.submitted', {'manifest_id':run.manifest_id},
                                 study_id=study_id, run_id=run.run_id, session_id=session_id, turn_id=turn_id)
                    if purpose == "test":
                        state.test_run_id = run.run_id
                        db.execute("UPDATE studies SET state=? WHERE study_id=?", (state.model_dump_json(), study_id))
        except Exception:
            for output in created:
                for name in ("spec.json", "algorithm.yaml", "manifest.json"):
                    (output / name).unlink(missing_ok=True)
                output.rmdir()
            raise
        return [dict(self.get(reused.get(proposal.run_id,proposal.run_id)),**({'repeat_assessment':'reused_existing_evidence'} if proposal.run_id in reused else {})) for proposal in proposals]

    def get(self, job_or_run_id: str) -> dict:
        return self.summary(self.store.job(job_or_run_id))

    def reconcile_unknown(self, run_id: str, reason: str) -> dict:
        """Researcher-only resolution after inspecting a lost runner; never replay."""
        from .worker import matching_process
        job = self.store.job(run_id)
        if job['status'] != 'unknown' or matching_process(job) is not None:
            raise ValueError('Only an unknown job with no matching live runner can be reconciled')
        run = RunSpec.model_validate_json(job['spec'])
        path = Path(run.output_dir)/'result.json'
        if path.exists():
            self.store.finish_job(run_id, RunResult.model_validate_json(path.read_text(encoding="utf-8")))
        else:
            if not reason.strip():
                raise ValueError('Record the inspected evidence and resolution reason')
            result = RunResult(run_id=run_id, status='failed', simulated=run.backend=='fake',
                stop_reason='researcher_reconciled_missing_receipt', error=reason,
                elapsed_seconds=run.seconds,
                validation={'receipt_origin':'researcher_reconciliation', 'elapsed_time_known':False,
                            'budget_charge':'full approved reservation; actual elapsed unknown'},
                artifacts={'worker_log':str(Path(run.output_dir)/'worker.log')})
            from ..config import write_json
            write_json(path, result.model_dump(mode='json'))
            self.store.finish_job(run_id, result)
        return self.get(run_id)

    def final_test(self, study_id: str) -> dict:
        state = self.store.state(study_id)
        if not state.frozen_run_id:
            raise ValueError("No frozen candidate")
        frozen = RunSpec.model_validate_json(self.store.job(state.frozen_run_id)["spec"])
        spec = self.store.spec(study_id)
        proposal = RunProposal(
            run_id=f"{study_id}-test",
            parameters={k: v for k, v in frozen.parameters.items() if k in spec.policy.parameters},
            seconds=frozen.seconds, seed=frozen.seed,
            candidate_revision=frozen.candidate_code_revision, resources=frozen.resources,
        )
        return self.submit(study_id, proposal, purpose="test")

    @staticmethod
    def summary(job: dict) -> dict:
        run = RunSpec.model_validate_json(job["spec"])
        result = RunResult.model_validate_json(job["result"]) if job["result"] else None
        return {"job_id": job["job_id"], "run_id": job["run_id"], "study_id": job["study_id"],
                "status": job["status"], "created": job["created"],
                "algorithm_id": run.algorithm_id or run.algorithm, "variant": run.physics_variant, "backend": run.backend,
                "simulated": run.backend == "fake", "result": result.model_dump(mode="json") if result else None,
                "spec_path": str(Path(run.output_dir) / "spec.json")}

    def cancel(self, job_or_run_id: str) -> dict:
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE job_id=? OR run_id=?", (job_or_run_id, job_or_run_id)).fetchone()
            if row is None:
                raise KeyError(job_or_run_id)
            job = dict(row)
            run = RunSpec.model_validate_json(job["spec"])
            receipt = Path(run.output_dir) / "result.json"
            if job["status"] in TERMINAL:
                pass
            elif receipt.is_file():
                result = RunResult.model_validate_json(receipt.read_text(encoding="utf-8"))
                if result.run_id != run.run_id or result.status not in TERMINAL:
                    raise ValueError("Final receipt does not match the job")
                self.store.finish_in_transaction(db, job, result)
            elif job["status"] == "queued":
                result = RunResult(run_id=run.run_id, status="cancelled", simulated=run.backend == "fake", stop_reason="cancelled_before_start")
                self.store.finish_in_transaction(db, job, result)
            elif job["status"] in {"running", "unknown"}:
                db.execute("UPDATE jobs SET status='cancelling' WHERE job_id=?", (job["job_id"],))
        # Supervisor/runner confirms actual exit. A late request cannot rewrite a receipt.
        return self.get(job_or_run_id)

    def read_artifact(self, study_id: str, run_id: str, name: str, limit: int = 8000, offset: int = 0) -> dict:
        job = self.store.job(run_id)
        if job["study_id"] != study_id:
            raise ValueError("Artifact belongs to another study")
        result = RunResult.model_validate_json(job["result"]) if job["result"] else None
        run = RunSpec.model_validate_json(job["spec"])
        # No arbitrary filesystem access, private source/staging, native manifests or credentials.
        allowed = {"spec": str(Path(run.output_dir) / "spec.json")}
        if result:
            allowed.update(result.artifacts)
        if name not in allowed:
            raise ValueError(f"Artifact is not published: {name}")
        path = Path(allowed[name]).resolve()
        if not path.is_relative_to(Path(run.output_dir).resolve()):
            raise ValueError("Artifact escapes the run directory")
        if path.suffix.lower() not in {".json", ".txt", ".log", ".md", ".csv"}:
            return {"path": str(path), "kind": "binary", "bytes": path.stat().st_size}
        offset = max(0, int(offset))
        with path.open("rb") as handle:
            handle.seek(offset)
            content = handle.read(min(max(int(limit), 1), 16000))
            next_offset = handle.tell()
        return {"artifact_id": f"{run_id}:{name}", "study_id": study_id, "run_id": run_id,
                "path": str(path), "media_type": "text/plain", "bytes": path.stat().st_size,
                "text": content.decode("utf-8", errors="replace"), "offset": offset, "next_offset": next_offset,
                "eof": next_offset >= path.stat().st_size, "bounded": True}
