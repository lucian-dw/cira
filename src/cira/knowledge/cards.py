"""Evidence-linked memory with immutable versions and explicit applicability.

This is a small retain/recall/revise lifecycle, not a transcript summarizer. A
candidate is an observation to examine, never a promoted scientific conclusion.
"""
import json
import time
import uuid
import re
from ..database import database
from pathlib import Path

from ..config import write_json
from ..models import ExperienceCard, RunResult, RunSpec, TERMINAL
from ..state import Store

ACTIVE = {"candidate", "reviewed"}
SCIENTIFIC_SCOPE = {"modality", "algorithm", "case_id", "physics_model", "physics_variant",
                    "observation_domain", "observation_units", "units", "protocol_id", "partition"}


def study_project(workspace,study_id):
    with database(Path(workspace)/'research.sqlite3') as db:
        row=db.execute('SELECT project_id FROM session_studies WHERE study_id=?',(study_id,)).fetchone()
    return row[0] if row else 'legacy'


def conditions_for_study(spec, settings=None) -> dict[str, str]:
    """Use actual study/case facts; never infer physics from an algorithm's name."""
    from ..experiments.service import VERSIONS
    conditions = {"modality": spec.backend, "algorithm": spec.algorithm_id or spec.algorithm,
                  "case_id": spec.case_id, "physics_variant": spec.physics_variant or "default",
                  "units": spec.evaluation.units, "protocol_id": spec.evaluation.protocol_id,
                  "partition": spec.evaluation.partition, "version": VERSIONS.get(spec.backend, "unknown")}
    if settings and (root := settings.backend_roots.get(spec.backend)) and (root/'UPSTREAM_VERSION').exists():
        conditions['version']=(root/'UPSTREAM_VERSION').read_text(encoding='utf-8').strip()
    if settings:conditions['project_id']=study_project(settings.workspace,spec.study_id)
    problem = (settings.cases.get(spec.case_id, {}).get("problem", {}) if settings else {})
    for key, value in (("observation_domain", problem.get("observation", {}).get("domain")),
                       ("observation_units", problem.get("observation", {}).get("units")),
                       ("physics_model", problem.get("forward_model", {}).get("model_id"))):
        if value:
            conditions[key] = str(value)
    return conditions


class Knowledge:
    def __init__(self, store: Store, settings=None):
        self.store, self.settings = store, settings

    def _validate(self, card):
        card = ExperienceCard.model_validate(card.model_dump() if isinstance(card, ExperienceCard) else card)
        if not any(str(item).strip() for item in card.evidence) and not card.references:
            raise ValueError("Retained memory requires evidence or source references")
        if card.conflicts and card.status == "reviewed":
            raise ValueError("Resolve explicit conflicts before marking a memory reviewed")
        if card.conflicts and card.status == "candidate":
            card = card.model_copy(update={"status": "conflicted"})
        # Derived memory cannot weaken its source classification. This applies
        # to both initial retention and later revisions, preserving old versions.
        rank = {"synthetic_public":0, "approved_external":1, "local_sensitive":2, "private_test":3}
        classes = [card.data_class]
        if card.conditions.get("partition") == "private_test":
            classes.append("private_test")
        if self.settings and card.conditions.get("case_id") in self.settings.cases:
            classes.append(self.settings.cases[card.conditions["case_id"]].get("data_class", "local_sensitive"))
        refs = list(card.references)
        refs += [{"kind":"run", "id":item[4:]} for item in card.evidence if item.startswith("run:")]
        for ref in refs:
            if ref.get("kind") in {"run", "artifact"}:
                try:
                    run = RunSpec.model_validate_json(self.store.job(ref["id"].split(":",1)[0])["spec"])
                    classes.append("private_test" if run.evaluation.partition == "private_test" else run.inputs.get("data_class", "synthetic_public"))
                except KeyError:
                    if ref.get("kind") == "artifact":
                        with self.store.connect() as db:
                            artifact = db.execute("SELECT data_class FROM artifact_records WHERE artifact_id=?", (ref["id"],)).fetchone()
                        if artifact:
                            classes.append(artifact[0])
            elif ref.get("kind") == "memory":
                with self.store.connect() as db:
                    source = db.execute("SELECT card FROM experience WHERE card_id=?", (ref["id"],)).fetchone()
                if source:
                    classes.append(json.loads(source[0]).get("data_class", "local_sensitive"))
        return card.model_copy(update={"data_class":max(classes, key=lambda value:rank.get(value,2))})

    @staticmethod
    def _insert(db, card, reason):
        db.execute("INSERT INTO experience_versions VALUES(?,?,?,?,?)",
                   (card.card_id, card.version, card.model_dump_json(), time.time(), reason))
        db.execute("INSERT INTO experience(card_id,card) VALUES(?,?) ON CONFLICT(card_id) DO UPDATE SET card=excluded.card",
                   (card.card_id, card.model_dump_json()))

    def _persist(self, card):
        # SQLite is authoritative; the file is only a readable current-card export.
        write_json(self.store.workspace / "knowledge-candidates" / f"{card.card_id}.json", card.model_dump(mode="json"))

    def import_directory(self, directory: Path) -> None:
        for path in sorted(Path(directory).glob("*.json")):
            card = ExperienceCard.model_validate_json(path.read_text(encoding="utf-8"))
            try:
                current = self.read(card.card_id)
            except KeyError:
                self.retain(card, persist_file=False)
                continue
            # Upgrade only the three untouched, incomplete shipped v1 candidates.
            # User reviews/revisions and event-derived cards are never reimported.
            legacy_physics = {"usct-parameter-permission": "*", "usct-stopping": "ray", "usct-observation-scale": "eikonal"}
            original_fields = ("topic", "action", "observation", "hypothesis", "evidence", "counterexamples")
            untouched = (card.card_id in legacy_physics and current["version"] == 1 and current["status"] == "candidate"
                         and not current["source_event"] and not current["revision_reason"] and not current["references"]
                         and not {"algorithm", "protocol_id", "units"}.intersection(current["conditions"])
                         and current["conditions"].get("physics_model") == legacy_physics[card.card_id]
                         and all(current[key] == getattr(card, key) for key in original_fields)
                         and card.interpretation.startswith(current["interpretation"])
                         and all(key == "physics_model" or card.conditions.get(key) == value for key, value in current["conditions"].items()))
            if untouched:
                self.revise(card.card_id, {"conditions": card.conditions, "references": card.references,
                                          "interpretation": card.interpretation},
                            "Installed seed applicability and pinned-source metadata; original v1 preserved",
                            expected_version=1, persist_file=False)

    def retain(self, card: ExperienceCard | dict, source_event: str | None = None, *, persist_file=True) -> dict:
        card = self._validate(card)
        event = source_event or card.source_event
        card = card.model_copy(update={"source_event": event})
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if event:
                old = db.execute("SELECT v.card FROM experience_events e JOIN experience_versions v USING(card_id,version) WHERE e.source_event=?", (event,)).fetchone()
                if old:
                    return json.loads(old[0])
            old = db.execute("SELECT card FROM experience WHERE card_id=?", (card.card_id,)).fetchone()
            if old:
                current = ExperienceCard.model_validate_json(old[0])
                if current == card:
                    return current.model_dump(mode="json")
                raise ValueError(f"Memory {card.card_id} already exists; use revise with a reason")
            if card.version != 1:
                raise ValueError("New memory must start at version 1")
            if card.supersedes:
                self._supersede(db, card)
            self._insert(db, card, card.revision_reason or "Retained source-linked candidate")
            if event:
                db.execute("INSERT INTO experience_events VALUES(?,?,?)", (event, card.card_id, card.version))
            from ..events import commit_event
            commit_event(db, f'memory:{card.card_id}:v1', 'memory.retained',
                         {'card': card.model_dump(mode='json'), 'data_class': card.data_class}, project_memory=not bool(event))
        if persist_file:
            self._persist(card)
            if card.supersedes:
                self._persist(ExperienceCard.model_validate(self.read(card.supersedes)))
        return card.model_dump(mode="json")

    def save(self, card: ExperienceCard, *, persist_file=True) -> None:
        """Compatibility API: updates append a version with an explicit API reason."""
        card = self._validate(card)
        try:
            current = self.read(card.card_id)
        except KeyError:
            self.retain(card, persist_file=persist_file)
            return
        changes = card.model_dump(mode="json")
        for key in ("card_id", "version", "source_event", "revision_reason"):
            changes.pop(key)
        if all(current[key] == value for key, value in changes.items()):
            return
        self.revise(card.card_id, changes, card.revision_reason or "Updated through compatibility save API",
                    expected_version=current["version"], persist_file=persist_file)

    def read(self, card_id: str, version: int | None = None) -> dict:
        with self.store.connect() as db:
            if version is None:
                row = db.execute("SELECT card FROM experience WHERE card_id=?", (card_id,)).fetchone()
            else:
                row = db.execute("SELECT card FROM experience_versions WHERE card_id=? AND version=?", (card_id, version)).fetchone()
        if row is None:
            raise KeyError(f"Unknown memory: {card_id}" + (f" version {version}" if version else ""))
        return ExperienceCard.model_validate_json(row[0]).model_dump(mode="json")

    def versions(self, card_id: str) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute("SELECT version,created,reason FROM experience_versions WHERE card_id=? ORDER BY version", (card_id,)).fetchall()
        return [dict(row) for row in rows]

    def _supersede(self, db, card):
        if card.supersedes == card.card_id:
            raise ValueError("A memory cannot supersede itself")
        row = db.execute("SELECT card FROM experience WHERE card_id=?", (card.supersedes,)).fetchone()
        if row is None:
            raise KeyError(f"Unknown superseded memory: {card.supersedes}")
        previous = ExperienceCard.model_validate_json(row[0])
        reason = f"Superseded by {card.card_id}: {card.revision_reason or 'explicit replacement'}"
        replacement = previous.model_copy(update={"version": previous.version + 1, "status": "superseded", "revision_reason": reason})
        self._insert(db, replacement, reason)

    def revise(self, card_id: str, changes: dict, reason: str, expected_version: int | None = None, *, persist_file=True) -> dict:
        if not reason.strip():
            raise ValueError("A memory revision requires an explicit reason")
        forbidden = {"card_id", "version", "source_event", "revision_reason"} & changes.keys()
        if forbidden:
            raise ValueError(f"Revision cannot change identity/version/source event: {sorted(forbidden)}")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT card FROM experience WHERE card_id=?", (card_id,)).fetchone()
            if row is None:
                raise KeyError(card_id)
            current = ExperienceCard.model_validate_json(row[0])
            if expected_version is not None and current.version != expected_version:
                raise ValueError(f"Memory version conflict: expected {expected_version}, current {current.version}")
            card = self._validate({**current.model_dump(), **changes, "version": current.version + 1, "revision_reason": reason})
            privacy_rank = {"synthetic_public":0, "approved_external":1, "local_sensitive":2, "private_test":3}
            if privacy_rank[card.data_class] < privacy_rank[current.data_class]:
                raise PermissionError("Memory revision cannot weaken source visibility")
            if changes.get('status')=='reviewed' and not card.review_actor:
                raise ValueError('Reviewed memory requires a named review actor')
            if card.supersedes and card.supersedes != current.supersedes:
                self._supersede(db, card)
            self._insert(db, card, reason)
            from ..events import commit_event
            commit_event(db,f'memory:{card_id}:v{card.version}','memory.revised',
                {'card':card.model_dump(mode='json'),'data_class':card.data_class,'withdraw':card.status in {'invalidated','superseded'},
                 'previous_source_event':current.source_event},project_memory=True,revision=card.version)
        if persist_file:
            self._persist(card)
            if card.supersedes:
                self._persist(ExperienceCard.model_validate(self.read(card.supersedes)))
        return card.model_dump(mode="json")

    def review(self,card_id,actor,reason):
        if not actor.strip():
            raise ValueError('Review actor is required')
        card=self.read(card_id)
        if card.get('layer')=='L3' and len({ref['id'] for ref in card.get('supported_by',[]) if ref.get('kind')=='run'})<2:
            raise ValueError('Method-level review needs at least two independent supporting runs')
        return self.revise(card_id,{'status':'reviewed','review_actor':actor},reason,card['version'])

    def allowed_in_project(self,card,project_id):
        card=ExperienceCard.model_validate(card)
        owner=card.conditions.get('project_id')
        if owner:return owner==project_id
        if project_id=='legacy':return True
        if card.references and all(r.get('kind')=='source' for r in card.references):return True
        runs=[r['id'] for r in card.references if r.get('kind')=='run']
        try:return bool(runs) and all(study_project(self.store.workspace,self.store.job(r)['study_id'])==project_id for r in runs)
        except KeyError:return False

    @staticmethod
    def _matches(card, conditions):
        if any(key!='project_id' and card.conditions.get(key) not in (value, "*") for key, value in conditions.items()):
            return False
        # A requested situation must supply the scientific constraints of a card.
        # Version/symptom are optional provenance/search filters, not guessed facts.
        if not SCIENTIFIC_SCOPE.intersection(conditions):
            return True  # Project recall preserves conditions without asserting applicability.
        return not any(key in SCIENTIFIC_SCOPE and value != "*" and key not in conditions
                       for key, value in card.conditions.items())

    def recall(self, query: str = "", conditions: dict[str, str] | None = None, limit: int = 5, *, cutoff=None, preferred_sources=()) -> list[dict]:
        if limit <= 0:
            return []
        with self.store.connect() as db:
            rows = db.execute("SELECT card FROM experience") if cutoff is None else db.execute(
                'SELECT v.card FROM experience_versions v WHERE v.created<=? AND v.version=(SELECT MAX(x.version) FROM experience_versions x WHERE x.card_id=v.card_id AND x.created<=?)', (cutoff, cutoff))
            cards = [ExperienceCard.model_validate_json(row[0]) for row in rows]
        blocked = {conflict for card in cards if card.status not in {"invalidated", "superseded"} for conflict in card.conflicts}
        terms = set(re.findall(r'[a-z0-9_]+',query.casefold()))
        for phrase in re.findall(r'[\u4e00-\u9fff]+',query):
            terms.update(phrase[i:i+2] for i in range(max(1,len(phrase)-1)))
        terms -= {'the', 'and', 'for', 'with', 'this', 'from', 'before', 'after', 'a', 'an', 'in', 'of', 'to'}
        scored = []
        for card in cards:
            if card.status not in ACTIVE or card.conflicts or card.card_id in blocked or card.conditions.get("partition") == "private_test" or card.data_class=='private_test':
                continue
            if conditions and conditions.get('project_id') and not self.allowed_in_project(card,conditions['project_id']):continue
            if conditions is not None and not self._matches(card, conditions):
                continue
            body = " ".join((card.topic, card.action, card.observation, card.interpretation, card.hypothesis)).casefold()
            # Repeated words in long native logs must not outrank a relevant
            # concise experience. Topic matches help the analyst find its lesson.
            topic = card.topic.casefold()
            score = sum((3 if term in topic else 0) + (1 if term in body else 0) for term in terms)
            if card.source_event in preferred_sources:
                score += 5
            if terms and not score and (conditions is None or not SCIENTIFIC_SCOPE.intersection(conditions)):
                continue
            scored.append((score, card))
        return [card.model_dump(mode="json") for _, card in sorted(scored, key=lambda item: (-item[0], item[1].status != "reviewed", item[1].card_id))[:min(limit, 10)]]

    def search(self, query: str = "", conditions: dict[str, str] | None = None, limit: int = 5) -> list[dict]:
        return self.recall(query, conditions, limit)


def _refs(refs):
    return [item.model_dump(mode="json") if hasattr(item, "model_dump") else dict(item) for item in (refs or [])]


def _includes_private_test(store, refs):
    for ref in refs:
        if ref.get("kind") in {"run", "artifact"}:
            try:
                identifier = ref["id"].split(":", 1)[0] if ref["kind"] == "artifact" else ref["id"]
                run = RunSpec.model_validate_json(store.job(identifier)["spec"])
            except KeyError:
                continue
            if run.purpose == "test" or run.evaluation.partition == "private_test":
                return True
    return False


def retain_run(service, run_id: str) -> dict | None:
    job = service.store.job(run_id)
    run = RunSpec.model_validate_json(job["spec"])
    if not job["result"] or run.purpose != "search" or run.evaluation.partition == "private_test":
        return None
    result = RunResult.model_validate_json(job["result"])
    if result.status not in TERMINAL or result.evaluation_status == "not_evaluated" and result.status == "completed":
        return None
    spec = service.store.spec(run.study_id)
    conditions = conditions_for_study(spec,service.settings)
    conditions.update({"algorithm": run.algorithm_id or run.algorithm, "case_id": run.case_id,
                       "physics_variant": run.physics_variant or "default", "units": run.evaluation.units,
                       "protocol_id": run.evaluation.protocol_id, "partition": run.evaluation.partition,
                       "version": run.versions.get(run.backend, "unknown")})
    # A later settings edit must not relabel the physics of an immutable run.
    problem = run.inputs.get("problem", {})
    for key, value in (("observation_domain", problem.get("observation", {}).get("domain")),
                       ("observation_units", problem.get("observation", {}).get("units")),
                       ("physics_model", problem.get("forward_model", {}).get("model_id"))):
        if value:
            conditions[key] = str(value)
    valid = result.status == "completed" and result.evaluation_status == "valid"
    if result.status == "completed" and not valid:
        interpretation = "Execution completed but evaluation is invalid or unavailable; this is not reconstruction-quality evidence."
    elif valid:
        interpretation = "One independently evaluated run under the listed conditions; does not establish causality, convergence or a general rule."
    else:
        interpretation = "A failed or interrupted run is failure evidence only; metrics are not accepted as reconstruction-quality evidence."
    observation = json.dumps({"execution": result.status, "evaluation": result.evaluation_status,
                              "simulated": result.simulated, "stop_reason": result.stop_reason,
                              "metrics": result.metrics if valid else {}, "error": result.error}, ensure_ascii=False)
    card = ExperienceCard(card_id=f"run-{run.run_id}" if len(run.run_id) <= 76 else f"run-{uuid.uuid4().hex}",
                          topic=f"{run.backend} run observation: {run.run_id}", conditions=conditions,
                          action=json.dumps({"parameters": run.parameters, "seed": run.seed}, ensure_ascii=False),
                          observation=observation, interpretation=interpretation,
                          hypothesis="A controlled repeat or comparison is required before interpreting a parameter effect.",
                          evidence=[f"run:{run.run_id}"], references=[{"kind": "run", "id": run.run_id}],
                          counterexamples=[] if valid else [result.error or result.stop_reason or result.evaluation_status],
                          layer='L1', data_class=run.inputs.get('data_class','synthetic_public'),
                          supported_by=[{'kind':'run','id':run.run_id,'manifest_id':run.manifest_id}],
                          source_event_ids=[f'evaluation:{run.run_id}'])
    return Knowledge(service.store, service.settings).retain(card, source_event=f"evaluation:{run.run_id}")


def retain_decision(service, study_id: str, decision_id: str, decision) -> list[dict]:
    value = decision.model_dump(mode="json") if hasattr(decision, "model_dump") else dict(decision)
    refs = _refs(value.get("evidence"))
    if _includes_private_test(service.store, refs):
        return []
    refs.append({"kind": "decision", "id": decision_id})
    conditions = conditions_for_study(service.store.spec(study_id), service.settings)
    knowledge = Knowledge(service.store, service.settings)
    card = ExperienceCard(card_id=f"decision-{uuid.uuid4().hex}", topic=f"Research decision for {study_id}",
                          conditions=conditions, action=value.get("action", "unspecified"),
                          observation=value.get("rationale", ""), interpretation="Persisted research decision; the rationale is a candidate interpretation, not a verified finding.",
                          hypothesis=value.get("hypothesis", ""), evidence=[f"decision:{decision_id}"], references=refs)
    result = [knowledge.retain(card, source_event=decision_id)]
    for index, candidate in enumerate(value.get("memory_candidates", [])):
        candidate = candidate.model_dump(mode="json") if hasattr(candidate, "model_dump") else dict(candidate)
        candidate_refs = _refs(candidate.get("references"))
        candidate_refs.extend({"kind": "run", "id": item[4:]} for item in candidate.get("evidence", []) if item.startswith("run:"))
        if _includes_private_test(service.store, candidate_refs):
            continue
        # Automatic retention cannot broaden scope or promote an analyst's claim.
        candidate.update({"card_id": f"candidate-{uuid.uuid4().hex}", "version": 1, "status": "candidate",
                          "conditions": {**candidate.get("conditions", {}), **conditions},
                          "references": [*candidate_refs, *refs], "source_event": None,
                          "supersedes": None, "revision_reason": None})
        result.append(knowledge.retain(candidate, source_event=f"{decision_id}:memory:{index}"))
    return result


def retain_correction(service, study_id: str, text: str, refs) -> dict:
    references = _refs(refs)
    if not text.strip() or not references:
        raise ValueError("A correction needs text and a persisted source reference")
    event_ref = next((ref for ref in references if ref.get("kind") == "history"), references[0])
    conditions = conditions_for_study(service.store.spec(study_id), service.settings)
    if _includes_private_test(service.store, references):
        conditions["partition"] = "private_test"  # Retained for audit; excluded from ordinary recall.
    card = ExperienceCard(card_id=f"correction-{uuid.uuid4().hex}", topic=f"Researcher correction for {study_id}",
                          conditions=conditions,
                          action="Reconsider the working interpretation against the researcher's correction",
                          observation=text, interpretation="Explicit researcher correction, retained with provenance; scientific generality remains unverified.",
                          hypothesis="Check the correction against the linked evidence before revising other memories.",
                          evidence=[f"{ref.get('kind', 'source')}:{ref['id']}" for ref in references], references=references)
    return Knowledge(service.store, service.settings).retain(card, source_event=f"correction:{study_id}:{event_ref['kind']}:{event_ref['id']}")
