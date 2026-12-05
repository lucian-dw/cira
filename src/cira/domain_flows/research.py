"""Bounded sequential and adaptive research within the scientific domain.

The experiment service owns execution and evaluation. This controller chooses
research steps; confirmed workflow children remain owned by their parent plan.
"""
from ..projects import resolve_session
import time
import json
from ..filelock import lock_file
from functools import wraps
from pathlib import Path

from ..compare import compare, render_diagnostics, suggest_diagnostic
from ..config import write_json
from ..experiments.service import ExperimentService
from ..knowledge.cards import Knowledge
from ..models import Clarification, ExperienceCard, RunProposal, TERMINAL


def serialized_control(method):
    @wraps(method)
    def locked(self, study_id, *args, **kwargs):
        directory = self.store.workspace / "study-locks"
        directory.mkdir(exist_ok=True)
        with (directory / f"{study_id}.lock").open("a") as lock:
            lock_file(lock)
            return method(self, study_id, *args, **kwargs)
    return locked


class ResearchController:
    def __init__(self, service: ExperimentService):
        self.service = service
        self.store = service.store

    def plan(self, study_id, host=None) -> dict:
        if self.store.state(study_id).workflow_id:
            raise ValueError("Edit a new workflow draft to change this confirmed plan")
        spec = self.store.spec(study_id)
        state = self.store.state(study_id)
        if state.plan and not state.plan_stale:
            return state.model_dump(mode="json")
        self.service.inspect_case(study_id)
        self.service.describe_algorithm(study_id)
        if host is None:
            from ..host import FakeHost
            host = FakeHost()
        proposal = host.plan(self.service, study_id)
        self.validate_plan(study_id, proposal)
        state = self.store.state(study_id)  # The planning tool may have saved clarification questions.
        self._archive_plan(study_id, state)
        state.plan_revision += 1
        state.plan_stale = False
        state.goal_authorized = False
        state.plan = proposal["plan"]
        state.proposed_candidates = proposal["candidates"]
        state.experience_refs = [card["card_id"] for card in Knowledge(self.store).search(conditions={"modality": spec.backend, "algorithm": spec.algorithm_id or spec.algorithm, "units": spec.evaluation.units, "protocol_id": spec.evaluation.protocol_id})]
        state.stage = "PREFLIGHT"
        self.store.save_state(state)
        write_json(self.store.workspace / "studies" / study_id / "plan.json", {"model_mode": host.mode, **state.model_dump(mode="json")})
        return state.model_dump(mode="json")

    def validate_plan(self, study_id, proposal):
        from ..host import ResearchPlan
        plan = ResearchPlan.model_validate(proposal)
        spec = self.store.spec(study_id)
        for candidate in plan.candidates:
            self.service.resolve(spec, RunProposal(run_id="plan-preview", parameters=candidate, seconds=spec.run_seconds))
        return plan

    @serialized_control
    def revise_plan(self, study_id, proposal):
        state = self.store.state(study_id)
        if state.stage not in {"INTAKE", "PREFLIGHT"} or self.store.jobs(study_id):
            raise ValueError("The plan can only be edited before experiments start")
        plan = self.validate_plan(study_id, proposal)
        self._archive_plan(study_id, state)
        state.plan_revision += 1
        state.plan_stale = False
        state.goal_authorized = False
        state.plan, state.proposed_candidates = plan.plan, plan.candidates
        state.stage = "PREFLIGHT"
        self.store.save_state(state)
        write_json(self.store.workspace / "studies" / study_id / "plan.json", {"model_mode": "researcher-reviewed", **state.model_dump(mode="json")})
        return state.model_dump(mode="json")

    @serialized_control
    def clarify(self, study_id, questions: list[Clarification]):
        if not 1 <= len(questions) <= 3 or len({q.question_id for q in questions}) != len(questions):
            raise ValueError("Provide one to three questions with distinct IDs")
        state = self.store.state(study_id)
        if state.stage == "REPORT":
            raise ValueError("This study has already reached REPORT")
        state.plan_stale = bool(state.plan) and self.store.spec(study_id).research_mode != 'adaptive'
        state.goal_authorized = False
        state.clarifications = questions
        for question in questions:
            state.answers.pop(question.question_id, None)
        self.store.save_state(state)
        return state.model_dump(mode="json")

    @serialized_control
    def answer(self, study_id, answers: dict[str, str]):
        state = self.store.state(study_id)
        known = {q.question_id for q in state.clarifications}
        if answers.keys() - known or any(not isinstance(v, str) or not v.strip() for v in answers.values()):
            raise ValueError("Answers must be non-empty text for existing questions")
        state.answers.update(answers)
        self.store.save_state(state)
        if answers:
            self._record_correction(study_id, 'Researcher answers: '+json.dumps(answers, ensure_ascii=False), [])
        return state.model_dump(mode="json")

    def _archive_plan(self, study_id, state):
        if state.plan:
            write_json(self.store.workspace / "studies" / study_id / "plans" / f"revision-{state.plan_revision}.json", state.model_dump(mode="json"))

    @serialized_control
    def pause(self, study_id, paused=True):
        state = self.store.state(study_id)
        if state.workflow_id:
            from .service import DomainFlows
            return DomainFlows(self.service).control(state.workflow_id, "pause" if paused else "resume")
        state.paused = paused
        self.store.save_state(state)
        return state.model_dump(mode="json")

    @serialized_control
    def authorize_goal(self, study_id):
        state = self.store.state(study_id)
        if state.plan_stale:
            raise ValueError("Review the revised plan before starting Goal")
        state.goal_authorized = True
        state.paused = False
        self.store.save_state(state)

    def advance(self, study_id) -> dict:
        state = self.store.state(study_id)
        if state.workflow_id:
            from .service import DomainFlows
            return DomainFlows(self.service).advance(state.workflow_id)
        # The worker and a foreground controller can both observe a completion.
        # Serialize their decisions, then re-read current durable facts.
        directory = self.store.workspace / "study-locks"
        directory.mkdir(exist_ok=True)
        with (directory / f"{study_id}.lock").open("a") as lock:
            lock_file(lock)
            return self._advance(study_id)

    def _advance(self, study_id) -> dict:
        spec = self.store.spec(study_id)
        state = self.store.state(study_id)
        if state.paused or state.plan_stale:
            return {"state": state.model_dump(mode="json"), "paused": state.paused, "plan_stale": state.plan_stale}
        if any(q.question_id not in state.answers for q in state.clarifications):
            return {"state": state.model_dump(mode="json"), "waiting_for_answers": True}
        if spec.research_mode == 'adaptive' and state.stage != 'REPORT':
            return self._adaptive_request(study_id, state)
        if state.stage == "INTAKE":
            return self.plan(study_id)
        if state.stage == "PREFLIGHT":
            proposal = RunProposal(run_id=f"{study_id}-baseline", seconds=spec.run_seconds, seed=spec.seed)
            self.service.validate(study_id, proposal)
            self.service.submit(study_id, proposal)
            state.baseline_run_id = proposal.run_id
            state.stage = "BASELINE"
        elif state.stage == "BASELINE":
            job = self.service.get(state.baseline_run_id)
            if job["status"] not in TERMINAL:
                return state.model_dump(mode="json")
            if job["status"] != "completed" or not compare(self.store, [state.baseline_run_id])["best_run_id"]:
                state.open_questions.append("Baseline execution or evaluation is invalid; inspect evidence before searching.")
                state.stage = "VERIFY"
            else:
                state.stage = "EXPLORE"
        elif state.stage == "EXPLORE":
            if any(self.service.get(run_id)["status"] not in TERMINAL for run_id in state.candidate_run_ids):
                return state.model_dump(mode="json")
            index = len(state.candidate_run_ids)
            if index >= len(state.proposed_candidates) or state.remaining_runs < 1 or state.remaining_seconds < spec.run_seconds:
                state.stage = "VERIFY"
            else:
                proposal = RunProposal(run_id=f"{study_id}-candidate-{index + 1}", parameters=state.proposed_candidates[index], seconds=spec.run_seconds, seed=spec.seed)
                evidence = compare(self.store, [state.baseline_run_id, *state.candidate_run_ids])
                state.decisions.append({"decision_id": proposal.run_id, "source": "bounded approved-candidate policy",
                    "hypothesis": "This approved parameter change may improve the fixed validation metric.",
                    "change": proposal.parameters, "comparison": state.baseline_run_id,
                    "expected_observation": f"A measurable change in {spec.evaluation.metric}",
                    "evidence": evidence, "stop_condition": "Exhaust approved candidates or budget; stop on invalid baseline."})
                self.service.submit(study_id, proposal)
                state.candidate_run_ids.append(proposal.run_id)
        elif state.stage == "VERIFY":
            import json
            jobs = [job for job in self.store.jobs(study_id) if json.loads(job["spec"])["purpose"] == "search"]
            if any(job["status"] not in TERMINAL for job in jobs):
                return state.model_dump(mode="json")
            state.candidate_run_ids = [job["run_id"] for job in jobs if job["run_id"] != state.baseline_run_id]
            comparison = compare(self.store, [job["run_id"] for job in jobs])
            state.frozen_run_id = comparison["best_run_id"]
            state.stage = "REPORT"
            self.store.save_state(state)
            return self.report(study_id)
        elif state.stage == "REPORT":
            return self.report(study_id)
        self.store.save_state(state)
        return self.store.state(study_id).model_dump(mode="json")

    def _adaptive_request(self, study_id, state):
        from ..analysis import AnalysisQueue
        if not state.goal_authorized:
            return {'state': state.model_dump(mode='json'), 'needs_authorization': True}
        if state.running_job_ids:
            return {'state': state.model_dump(mode='json'), 'finish_reason': 'waiting_for_experiment'}
        queue = AnalysisQueue(self.service)
        if state.analysis_waiting:
            current = queue.get(state.analysis_waiting)
            if current['status'] not in {'applied', 'needs_input'}:
                return {'analysis': current, 'state': state.model_dump(mode='json')}
            if current['status'] == 'needs_input':
                trigger = 'answers:'+current['analysis_id']+':'+str(len(state.decisions))
            else:
                trigger = None
        else:
            trigger = None
        jobs = [j for j in self.store.jobs(study_id) if json.loads(j['spec'])['purpose'] == 'search']
        if jobs:
            from ..knowledge.cards import retain_run
            retain_run(self.service, jobs[-1]['run_id'])
        trigger = trigger or ('result:'+jobs[-1]['run_id'] if jobs else 'initial')
        analysis = queue.request(study_id, trigger)
        state.analysis_waiting = analysis['analysis_id']
        state.stage = 'EXPLORE' if jobs else 'PREFLIGHT'
        if analysis['status'] == 'budget_exhausted':
            state.open_questions = ['The analysis-turn budget is exhausted; review the evidence before extending it.']
        self.store.save_state(state)
        return {'analysis': analysis, 'finish_reason': 'waiting_for_analysis', 'state': state.model_dump(mode='json')}

    def on_result(self, study_id, run_id):
        from ..knowledge.cards import retain_run
        retain_run(self.service, run_id)
        return self.advance(study_id)

    def _validate_evidence(self, study_id, references):
        from ..evidence import EvidenceResolver
        EvidenceResolver(self.service, study_id).require(references)

    def apply_decision(self, analysis_id):
        from ..analysis import AnalysisQueue
        queue = AnalysisQueue(self.service)
        item = queue.get(analysis_id)
        return self._apply_decision(item['study_id'], analysis_id)

    @serialized_control
    def _apply_decision(self, study_id, analysis_id):
        from ..analysis import AnalysisQueue
        from ..research_contracts import ResearchDecision, ResearchUnderstanding
        from ..agent.session import SessionStore
        from ..knowledge.cards import retain_decision
        queue = AnalysisQueue(self.service)
        item = queue.get(analysis_id)
        if item['status'] in {'applied', 'needs_input'}:
            return item
        state, spec = self.store.state(study_id), self.store.spec(study_id)
        recorded = next((d for d in state.decisions if d.get('decision_id') == analysis_id), None)
        if recorded:
            return self._finish_decision(item, ResearchDecision.model_validate(item['decision']), recorded)
        if item['status'] not in {'decision_ready','waiting_approval'}:
            raise ValueError('Analysis has no completed decision to apply')
        if state.paused or state.plan_stale or not state.goal_authorized or not spec.policy.enabled:
            return {'analysis_id': analysis_id, 'status': 'waiting_authorization'}
        if state.running_job_ids:
            return {'analysis_id': analysis_id, 'status': 'waiting_for_experiment'}
        decision = ResearchDecision.model_validate(item['decision'])
        self._validate_evidence(study_id, decision.references())
        for run_id in decision.understanding.comparison_run_ids:
            if self.store.job(run_id)['study_id'] != study_id:
                raise ValueError('Comparison run belongs to another study')
        # The analysis ID is the durable decision key, including after a crash
        # between submitting the job and updating the study record.
        index = len([d for d in state.decisions if d.get('decision_id') != analysis_id]) + 1
        run_id = f'{study_id[:54]}-decision-{index}'
        if decision.action == 'experiment':
            proposal = decision.proposal.model_copy(update={'run_id': run_id, 'decision_id': analysis_id,
                'design':decision.design.model_dump(mode='json') if decision.design else None})
            from ..research_actions import authorize,report_decision
            permit,gate=authorize(self.service,item,proposal)
            if permit['status']!='allow':
                queue.update(analysis_id,status='waiting_approval' if permit['status']=='ask' else 'needs_input',error=permit.get('reason'))
                report_decision(self.service,study_id,'waiting_approval' if permit['status']=='ask' else 'permission_denied')
                return queue.get(analysis_id)
            try:
                job = self.service.submit(study_id, proposal,session_id=resolve_session(self.service.settings,study_id),turn_id=item.get('turn_id'))
                if gate:gate.complete('workflow-'+analysis_id,True)
                run_id = job['run_id']
            except ValueError as exc:
                if gate:gate.complete('workflow-'+analysis_id,False)
                question = Clarification(question_id='approval-'+analysis_id[-12:],
                    question=f'The proposed experiment was not admitted: {exc}. Review the requested change and update the approved policy if appropriate.',
                    options=['Keep current scope and choose another experiment', 'Review and change the policy explicitly'])
                state.clarifications = [question]
                state.goal_authorized = False
                self.store.save_state(state)
                queue.update(analysis_id, status='needs_input', error=str(exc))
                return queue.get(analysis_id)
            baseline_failed = state.baseline_run_id and self.service.get(state.baseline_run_id)['status'] in {'failed', 'cancelled'}
            if not state.baseline_run_id or baseline_failed:
                if baseline_failed and state.baseline_run_id not in state.candidate_run_ids:
                    state.candidate_run_ids.append(state.baseline_run_id)
                state.baseline_run_id = run_id
                state.stage = 'BASELINE'
            else:
                if run_id not in state.candidate_run_ids:
                    state.candidate_run_ids.append(run_id)
                state.stage = 'EXPLORE'
        elif decision.action == 'clarify':
            state.clarifications = decision.questions
            state.goal_authorized = False
            for q in decision.questions:
                state.answers.pop(q.question_id, None)
        else:
            comparison = compare(self.store, [j['run_id'] for j in self.store.jobs(study_id) if json.loads(j['spec'])['purpose'] == 'search'])
            state.frozen_run_id = comparison['best_run_id']
            state.stage, state.stop_reason = 'REPORT', decision.rationale
            state.goal_authorized = False
        previous = ResearchUnderstanding.model_validate(state.understanding)
        updated = previous.model_dump(mode='json')
        for key, value in decision.understanding.model_dump(mode='json').items():
            if value:
                updated[key] = value
        state.understanding = updated
        record = {**decision.model_dump(mode='json'), 'decision_id': analysis_id,
                  'source': item['source'], 'trigger': item['trigger'],
                  'executed_run_id': run_id if decision.action == 'experiment' else None}
        if not any(d.get('decision_id') == analysis_id for d in state.decisions):
            state.decisions.append(record)
        state.analysis_waiting = analysis_id if decision.action == 'clarify' else None
        self.store.save_state(state,event={'event_id':analysis_id,'kind':'decision.committed','payload':record})
        return self._finish_decision(item, decision, record)

    def _finish_decision(self, item, decision, record):
        """Finish an already recorded action after a crash, without resubmission."""
        from ..analysis import AnalysisQueue
        from ..agent.session import SessionStore
        from ..knowledge.cards import retain_decision
        analysis_id, study_id = item['analysis_id'], item['study_id']
        queue = AnalysisQueue(self.service)
        queue.update(analysis_id, status='finalizing')
        retain_decision(self.service, study_id, analysis_id, decision.model_dump(mode='json'))
        SessionStore(self.service.settings.workspace).append_external(resolve_session(self.service.settings,study_id), study_id, analysis_id+'-decision',
            {'kind': 'research_decision', **{key:record.get(key) for key in
                ('decision_id','action','rationale','hypothesis','selected_candidate_id','executed_run_id','evidence')},
             'reference': {'kind':'decision','id':analysis_id}})
        if decision.action == 'stop':
            self.report(study_id)
        queue.update(analysis_id, status='needs_input' if decision.action == 'clarify' else 'applied')
        from ..research_actions import report_decision
        report_decision(self.service,study_id,'completed' if decision.action=='stop' else 'needs_input' if decision.action=='clarify' else 'waiting_for_experiment')
        return queue.get(analysis_id)

    def _record_correction(self, study_id, text, references):
        import uuid
        from ..agent.session import SessionStore
        from ..knowledge.cards import retain_correction
        event_id = 'correction-'+uuid.uuid4().hex
        SessionStore(self.service.settings.workspace).append_external(resolve_session(self.service.settings,study_id), study_id, event_id,
            {'kind': 'user_correction', 'text': text, 'references': references})
        return retain_correction(self.service, study_id, text, [{'kind': 'history', 'id': event_id}, *references])

    @serialized_control
    def correct(self, study_id, text, references=None):
        if not text.strip():
            raise ValueError('Correction text must not be empty')
        card = self._record_correction(study_id, text, references or [])
        state = self.store.state(study_id)
        understanding = dict(state.understanding)
        understanding.setdefault('counterexamples', []).append({'text': text, 'references': [{'kind': 'memory', 'id': card['card_id']}]})
        state.understanding = understanding
        self.store.save_state(state,event={'event_id':'corrected:'+card['card_id'],'kind':'researcher.correction',
                                          'payload':{'card':card,'data_class':card['data_class']}})
        return card

    def goal(self, study_id, *, wait_seconds=60):
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            result = self.advance(study_id)
            if "report" in result:
                return result
            if result.get("waiting_for_answers") or result.get("paused") or result.get("plan_stale"):
                return result
            time.sleep(0.2)
        return {"state": self.store.state(study_id).model_dump(mode="json"), "message": "Waiting for the independent worker. Run worker in another terminal, then continue goal."}

    def report(self, study_id):
        spec, state = self.store.spec(study_id), self.store.state(study_id)
        run_ids = [run_id for run_id in [state.baseline_run_id, *state.candidate_run_ids] if run_id]
        comparison = compare(self.store, run_ids)
        figures = render_diagnostics(self.store, study_id, run_ids)
        output = self.store.workspace / "studies" / study_id
        output.mkdir(parents=True, exist_ok=True)
        payload = {"decisions": state.decisions, "evidence_boundary": {"model_api": "see session usage", "backend": "mock" if spec.backend == "fake" else "native", "evaluator": spec.evaluation.evaluator}, "study": spec.model_dump(mode="json"), "state": state.model_dump(mode="json"),
                   "comparison": comparison, "figures": figures, "next_diagnostic": suggest_diagnostic(comparison),
                   "test": self.service.get(state.test_run_id) if state.test_run_id else "not evaluated",
                   "limitations": ["Simulated fixture, not real CT/USCT acceptance"] if spec.backend == "fake" else ["Single-case reproduction; no generalization claim", "Private test is opt-in after candidate freeze"]}
        if spec.research_mode == 'adaptive':
            from ..analysis import AnalysisQueue
            payload['analyses'] = [{k: a[k] for k in ('analysis_id', 'trigger', 'mode', 'status', 'source', 'decision', 'error', 'turn_id')} for a in AnalysisQueue(self.service).list(study_id)]
            for analysis in payload['analyses']:
                if analysis['status'] == 'finalizing':
                    analysis['status'] = 'applied'  # Study decision is already committed; this report finishes its handoff.
            payload['understanding'] = state.understanding
            write_json(output / 'trajectory.json', {'study_id': study_id, 'analyses': payload['analyses'], 'decisions': state.decisions,
                       'understanding': state.understanding, 'runs': [self.service.get(r) for r in run_ids]})
        write_json(output / "report.json", payload)
        lines = [f"# Study {study_id}", "", spec.objective, "", "**SIMULATED model/backend evidence**" if spec.backend == "fake" else "**Real numerical backend; see per-run status and validation**", "", f"Protocol: `{spec.evaluation.protocol_id}`; metric: `{spec.evaluation.metric}`; partition: `{spec.evaluation.partition}`.", "", "| Run | Execution | Metric | Native stop reason |", "| --- | --- | ---: | --- |"]
        for row in comparison["rows"]:
            lines.append(f"| {row['run_id']} | {row['status']} | {row['metric']} | {row['stop_reason']} |")
        lines += ["", f"Frozen candidate: {state.frozen_run_id or 'none'}", f"Remaining reserved budget: {state.remaining_runs} runs / {state.remaining_seconds:g}s", "", "Configurations and failures:"]
        for row in comparison["rows"]:
            lines += [f"- `{row['run_id']}`: `{row['parameters']}`; error: {row['error'] or 'none'}"]
        lines += ["", *[f"- {value}" for value in payload["limitations"]], "", payload["next_diagnostic"], ""]
        if state.test_run_id:
            test = payload["test"]
            lines += ["## Independent test (excluded from search ranking)", "", f"Run: {state.test_run_id}; status: {test['status']}", f"Result: {(test.get('result') or {}).get('metrics', {})}", ""]
        if spec.research_mode == 'adaptive':
            lines += ['', '## Evidence-driven decisions', '']
            for decision in state.decisions:
                evidence = ', '.join(ref['kind']+':'+ref['id'] for ref in decision.get('evidence', []))
                lines += [f"### {decision['decision_id']} — {decision['action']}",
                          f"Source: {decision['source']}; trigger: {decision['trigger']}", '',
                          decision['rationale'], '', f"Hypothesis: {decision.get('hypothesis', '')}",
                          f"Evidence: {evidence}", f"Executed run: {decision.get('executed_run_id') or 'none'}", '']
            lines += ['## Current understanding', '']
            for category, notes in state.understanding.items():
                if category != 'comparison_run_ids':
                    lines += [f"- **{category}**: {note['text']}" for note in notes]
            lines += ['', '[Machine-readable research trajectory](trajectory.json)', '']
        lines += [f"![{name}]({Path(path).name})" for name, path in figures.items()]
        (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        import uuid
        from ..knowledge.cards import conditions_for_study
        knowledge = Knowledge(self.store, self.service.settings)
        references = [{"kind": "run", "id": run_id} for run_id in run_ids]
        for run_id in run_ids:
            result = self.service.get(run_id).get("result") or {}
            references.extend({"kind": "artifact", "id": f"{run_id}:{name}"} for name in result.get("artifacts", {}))
        references.extend(ref for decision in state.decisions for ref in decision.get("evidence", []) if isinstance(ref, dict) and ref.get("kind") == "source")
        for card_id in state.experience_refs:
            try:
                memory = knowledge.read(card_id)
            except KeyError:
                continue
            references.extend(ref for ref in memory.get("references", []) if ref.get("kind") == "source")
        references = list({(ref["kind"], ref["id"]): ref for ref in references}.values())
        # A distinct event-backed card preserves any legacy report observation.
        # Re-rendering a report, including after private test, cannot alter memory.
        knowledge.retain(ExperienceCard(card_id=f"report-{uuid.uuid4().hex}", topic=spec.objective,
            conditions=conditions_for_study(spec, self.service.settings),
            action=("Evidence-driven experiment, stop or clarify decisions within the approved scope"
                    if spec.research_mode == "adaptive" else "Baseline followed by approved sequential candidates"),
            observation=json.dumps(comparison["rows"], ensure_ascii=False),
            interpretation="One study observation; does not establish a general rule.",
            hypothesis="A single-variable control can test whether the observed difference is reproducible.",
            evidence=[str(output / "report.json")], references=references,
            counterexamples=[row["run_id"] for row in comparison["rows"] if row["status"] != "completed" or row["evaluation_status"] != "valid"]),
            source_event=f"report:{study_id}")
        return {"report": str(output / "report.md"), "json": str(output / "report.json"), "comparison": comparison}
