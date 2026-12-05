import json
import time
from contextlib import contextmanager
from pathlib import Path

from .models import RunResult, RunSpec, StudySpec, StudyState, TERMINAL
from .database import database, initialize


class Store:
    def __init__(self, workspace: Path):
        self.workspace = workspace
        workspace.mkdir(parents=True, exist_ok=True)
        self.path = workspace / "research.sqlite3"
        initialize(self.path)

    @contextmanager
    def connect(self):
        with database(self.path) as db:
            yield db

    def memory_revision(self):
        with self.connect() as db:
            return db.execute('SELECT revision FROM memory_state WHERE id=1').fetchone()[0]

    def create_study(self, spec: StudySpec) -> StudyState:
        state = StudyState(study_id=spec.study_id)
        if any(item.lower().replace('_', '-').startswith(("final-test", "private-test", "test-report")) for item in spec.deliverables):
            spec = spec.model_copy(deep=True)
            spec.policy.final_test_reserved = True
        with self.connect() as db:
            db.execute("INSERT INTO studies VALUES (?, ?, ?)", (spec.study_id, spec.model_dump_json(), state.model_dump_json()))
            self.reserve_final_test(db, spec)
        return self.state(spec.study_id)

    @staticmethod
    def reserve_final_test(db, spec):
        if spec.policy.final_test_reserved:
            if spec.run_seconds > spec.policy.per_run_seconds or spec.run_seconds > spec.policy.total_seconds:
                raise ValueError("Final-test budget exceeds approved ceiling")
            db.execute("INSERT OR IGNORE INTO experiment_budget(reservation_id,study_id,ledger_version,reserved_runs,reserved_seconds) VALUES(?,?,?,?,?)",
                       (f"final-test:{spec.study_id}", spec.study_id, spec.policy.ledger_version, 1, spec.run_seconds))

    @staticmethod
    def reserve_run(db, run, version):
        if run.purpose == "test":
            reserved = db.execute("SELECT * FROM experiment_budget WHERE reservation_id=? AND run_id IS NULL", (f"final-test:{run.study_id}",)).fetchone()
            if reserved:
                db.execute("UPDATE experiment_budget SET run_id=?,reserved_seconds=?,ledger_version=? WHERE reservation_id=?", (run.run_id, run.seconds, version, reserved["reservation_id"]))
                return
        db.execute("INSERT INTO experiment_budget(reservation_id,study_id,run_id,ledger_version,reserved_runs,reserved_seconds) VALUES(?,?,?,?,?,?)",
                   (f"run:{run.run_id}", run.study_id, run.run_id, version, 1, run.seconds))

    @staticmethod
    def create_watch(db, run, *, interval=30, now=None, session_id=None, turn_id=None):
        now = time.time() if now is None else now
        db.execute("INSERT INTO watches(watch_id,run_id,study_id,session_id,turn_id,created,next_check_at,interval_seconds) VALUES(?,?,?,?,?,?,?,?)",
                   (f"watch-{run.run_id}", run.run_id, run.study_id, session_id or f"research-{run.study_id}", turn_id, now, now, interval))

    def spec(self, study_id: str) -> StudySpec:
        with self.connect() as db:
            row = db.execute("SELECT spec FROM studies WHERE study_id=?", (study_id,)).fetchone()
        if row is None:
            raise KeyError(f"Unknown study: {study_id}")
        return StudySpec.model_validate_json(row[0])

    def studies(self) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT study_id,spec,state FROM studies ORDER BY rowid DESC").fetchall()
            jobs_by_study: dict[str, list[str]] = {}
            for job in db.execute("SELECT study_id,job_id,status FROM jobs"):
                if job["status"] in {"queued", "running", "cancelling", "unknown"}:
                    jobs_by_study.setdefault(job["study_id"], []).append(job["job_id"])
            result = []
            for row in rows:
                sid = row["study_id"]
                spec = StudySpec.model_validate_json(row["spec"])
                state = StudyState.model_validate_json(row["state"])
                budget = self.budget_snapshot(sid, db=db)
                state.running_job_ids = jobs_by_study.get(sid, [])
                state.remaining_runs = budget["remaining"]["runs"]
                state.remaining_seconds = budget["remaining"]["seconds"]
                result.append({"spec": spec.model_dump(mode="json"), "state": state.model_dump(mode="json")})
        return result

    def budget_snapshot(self, study_id, *, db=None):
        if db is None:
            with self.connect() as connection:
                return self.budget_snapshot(study_id, db=connection)
        row = db.execute("SELECT spec FROM studies WHERE study_id=?", (study_id,)).fetchone()
        if row is None:
            raise KeyError(study_id)
        spec = StudySpec.model_validate_json(row[0])
        entries = [dict(row) for row in db.execute("SELECT * FROM experiment_budget WHERE study_id=?", (study_id,))]
        reserved_runs = sum(e["reserved_runs"] for e in entries)
        reserved_seconds = sum(e["reserved_seconds"] for e in entries)
        spent_runs = sum(e["spent_runs"] for e in entries)
        spent_seconds = sum(e["spent_seconds"] for e in entries)
        final = next((e for e in entries if e["reservation_id"] == f"final-test:{study_id}" and e["run_id"] is None), None)
        return {"ledger_version": spec.policy.ledger_version, "approved": {"runs": spec.policy.max_runs, "seconds": spec.policy.total_seconds},
                "reserved": {"runs": reserved_runs, "seconds": reserved_seconds}, "spent": {"runs": spent_runs, "seconds": spent_seconds},
                "remaining": {"runs": max(0, spec.policy.max_runs-reserved_runs-spent_runs), "seconds": max(0, spec.policy.total_seconds-reserved_seconds-spent_seconds)},
                "final_test_reserved": {"runs": final["reserved_runs"], "seconds": final["reserved_seconds"]} if final else {"runs": 0, "seconds": 0},
                "historical_reserved": any(e["ledger_version"] == "reserved-v1" for e in entries),
                "charging_rule": "elapsed-v2: terminal runs charge capped elapsed wall seconds; unstarted cancellation releases reservation. Historical reserved-v1 remains charged at its full ceiling.",
                "entries": entries}

    def state(self, study_id: str) -> StudyState:
        with self.connect() as db:
            row = db.execute("SELECT state FROM studies WHERE study_id=?", (study_id,)).fetchone()
            jobs = db.execute("SELECT job_id,status FROM jobs WHERE study_id=?", (study_id,)).fetchall()
            budget = self.budget_snapshot(study_id, db=db)
        if row is None:
            raise KeyError(study_id)
        state = StudyState.model_validate_json(row[0])
        state.running_job_ids = [j["job_id"] for j in jobs if j["status"] in {"queued", "running", "cancelling", "unknown"}]
        state.remaining_runs = budget["remaining"]["runs"]
        state.remaining_seconds = budget["remaining"]["seconds"]
        return state

    def save_state(self, state: StudyState, *, event=None) -> None:
        with self.connect() as db:
            db.execute("UPDATE studies SET state=? WHERE study_id=?", (state.model_dump_json(), state.study_id))
            if event:
                from .events import commit_event
                commit_event(db, event['event_id'], event['kind'], event['payload'],study_id=state.study_id,project_memory=True)

    def set_paused(self, study_id, paused=True):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            state = StudyState.model_validate_json(db.execute("SELECT state FROM studies WHERE study_id=?", (study_id,)).fetchone()[0])
            state.paused = paused
            db.execute("UPDATE studies SET state=? WHERE study_id=?", (state.model_dump_json(), study_id))
        return self.state(study_id)

    def set_policy(self, study_id, policy) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            spec = StudySpec.model_validate_json(db.execute("SELECT spec FROM studies WHERE study_id=?", (study_id,)).fetchone()[0])
            spec.policy = policy
            db.execute("UPDATE studies SET spec=? WHERE study_id=?", (spec.model_dump_json(), study_id))
            self.reserve_final_test(db, spec)

    @staticmethod
    def settle_budget(db, job, result):
        entry = db.execute("SELECT * FROM experiment_budget WHERE run_id=?", (job["run_id"],)).fetchone()
        if not entry or entry["ledger_version"] == "reserved-v1" or entry["status"] != "reserved":
            return
        unstarted = job["started"] is None and result.stop_reason in {"cancelled_before_start", "admission_revoked"}
        spent = 0 if unstarted else min(entry["reserved_seconds"], max(0, result.elapsed_seconds))
        db.execute("UPDATE experiment_budget SET reserved_runs=0,reserved_seconds=0,spent_runs=?,spent_seconds=?,released_seconds=?,status=? WHERE run_id=?",
                   (0 if unstarted else 1, spent, entry["reserved_seconds"]-spent, "released" if unstarted else "spent", job["run_id"]))

    def finish_job(self, job_or_run_id, result: RunResult):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT * FROM jobs WHERE job_id=? OR run_id=?", (job_or_run_id, job_or_run_id)).fetchone()
            if job is None:
                raise KeyError(job_or_run_id)
            return self.finish_in_transaction(db, job, result)

    def finish_in_transaction(self, db, job, result):
        """One terminal commit path, including cancellation and late receipts."""
        if job['status'] in TERMINAL:
            return False
        if result.run_id != job['run_id'] or result.status not in TERMINAL:
            raise ValueError('Final receipt does not match the job')
        db.execute('UPDATE jobs SET status=?,result=? WHERE job_id=?',
                   (result.status, result.model_dump_json(), job['job_id']))
        self.settle_budget(db, job, result)
        from .events import commit_event
        commit_event(db, 'evaluation:'+job['run_id'], 'evaluation.completed',
                     {'result':result.model_dump(mode='json'), 'spec':json.loads(job['spec'])},
                     study_id=job['study_id'], run_id=job['run_id'], project_memory=True)
        db.execute("UPDATE resource_leases SET status='released',receipt=? WHERE run_id=?",
                   (result.model_dump_json(), job['run_id']))
        return True

    def jobs(self, study_id: str | None = None) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM jobs" + (" WHERE study_id=?" if study_id else "") + " ORDER BY created", (study_id,) if study_id else ()).fetchall()
        return [dict(row) for row in rows]

    def job(self, job_or_run_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE job_id=? OR run_id=?", (job_or_run_id, job_or_run_id)).fetchone()
        if row is None:
            raise KeyError(f"Unknown job/run: {job_or_run_id}")
        return dict(row)

    @staticmethod
    def _watch(row):
        result = dict(row)
        for key in ("progress", "eta", "cursor", "anomaly", "receipt"):
            result[key] = json.loads(result[key]) if result[key] else None
        return result

    def watches(self, study_id=None):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM watches" + (" WHERE study_id=?" if study_id else "") + " ORDER BY created", (study_id,) if study_id else ()).fetchall()
        return [self._watch(row) for row in rows]

    def watch(self, run_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM watches WHERE run_id=? OR watch_id=?", (run_id, run_id)).fetchone()
        if row is None:
            raise KeyError(run_id)
        return self._watch(row)

    def events(self, study_id=None, status=None, limit=100):
        clauses, values = [], []
        for key, value in (("study_id", study_id), ("status", status)):
            if value is not None:
                clauses.append(f"{key}=?")
                values.append(value)
        with self.connect() as db:
            rows = db.execute("SELECT * FROM watch_events" + (" WHERE " + " AND ".join(clauses) if clauses else "") + " ORDER BY created DESC LIMIT ?", (*values, min(max(int(limit), 1), 1000))).fetchall()
        return [{**dict(row), "payload": json.loads(row["payload"])} for row in rows]
