"""Small persistent Optuna ask/tell bridge; never invent a loss for a failed job."""
import math

from .models import RunProposal


class OptunaSearch:
    def __init__(self, service, study_id):
        import optuna
        self.service = service
        self.spec = service.store.spec(study_id)
        for name, rule in self.spec.policy.parameters.items():
            if rule.kind != "choice" and (rule.low is None or rule.high is None or rule.low > rule.high):
                raise ValueError(f"Search requires finite ordered approved bounds: {name}")
        self.study = optuna.create_study(study_name=study_id, storage=f"sqlite:///{service.settings.workspace / 'optuna.sqlite3'}",
            direction=self.spec.evaluation.direction, load_if_exists=True, sampler=optuna.samplers.RandomSampler(seed=self.spec.seed))

    def ask(self):
        import optuna
        trial = self.study.ask()
        # A fresh CLI process must not repeat trial zero's random draw every time.
        self.study.sampler = optuna.samplers.RandomSampler(seed=self.spec.seed + trial.number)
        values = {}
        for name, rule in self.spec.policy.parameters.items():
            if rule.kind == "choice":
                values[name] = trial.suggest_categorical(name, rule.choices)
            elif rule.kind == "int":
                values[name] = trial.suggest_int(name, int(rule.low), int(rule.high))
            else:
                values[name] = trial.suggest_float(name, rule.low, rule.high)
        run_id = f"{self.spec.study_id}-trial-{trial.number}"
        trial.set_user_attr("run_id", run_id)
        try:
            job = self.service.submit(self.spec.study_id, RunProposal(run_id=run_id, parameters=values, seed=self.spec.seed, seconds=self.spec.run_seconds))
        except Exception:
            from optuna.trial import TrialState
            self.study.tell(trial, state=TrialState.FAIL)
            raise
        return {"trial": trial.number, "job": job}

    def tell(self, number):
        from optuna.trial import TrialState
        trial = next(trial for trial in self.study.trials if trial.number == number)
        job = self.service.get(trial.user_attrs["run_id"])
        if job["status"] not in {"completed", "failed", "cancelled"}:
            raise ValueError(f"Trial job is still {job['status']}")
        value = (job["result"] or {}).get("metrics", {}).get(self.spec.evaluation.metric)
        valid = job["status"] == "completed" and value is not None and math.isfinite(value)
        self.study.tell(number, value if valid else None, state=TrialState.COMPLETE if valid else TrialState.FAIL)
        return {"trial": number, "status": "complete" if valid else "failed", "value": value if valid else None}
