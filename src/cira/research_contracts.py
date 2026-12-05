"""Small shared contracts for evidence, working understanding and research decisions."""
from typing import Any, Literal
from pydantic import Field, model_validator
from .models import Model, RunProposal, Clarification, ExperienceCard


class EvidenceRef(Model):
    kind: Literal['run', 'artifact', 'history', 'memory', 'source', 'attachment', 'decision', 'evaluation', 'playbook', 'workflow', 'dataset', 'acquisition', 'observation']
    id: str = Field(min_length=1)
    detail: str | None = None
    version: str | int | None = None
    manifest_id: str | None = None
    location: str | None = None
    visibility: str | None = None
    source_status: str | None = None

    @model_validator(mode='before')
    @classmethod
    def source_identity(cls, value):
        # Publication metadata stays in the knowledge card/SourceLibrary. The
        # shared reference carries identity; readers resolve registered sources.
        if isinstance(value, dict) and value.get('kind') == 'source':
            return {k:v for k,v in value.items() if k not in {'source_url', 'local_path', 'path', 'title'}}
        return value


class FactorChange(Model):
    name: str
    old: Any = None
    new: Any
    reason: str


class ExperimentDesign(Model):
    hypothesis_id: str
    parent_run_ids: list[str] = Field(default_factory=list)
    intent: Literal['diagnose', 'reproduce', 'improve', 'verify', 'replicate']
    changed_factors: list[FactorChange] = Field(default_factory=list)
    controlled_factors: list[str] = Field(default_factory=list)
    expected_observations: list[str] = Field(min_length=1)
    comparison_plan: str = Field(min_length=1)
    fidelity: Literal['unit', 'pilot', 'full', 'heldout'] = 'pilot'
    estimated_cost: dict[str, float] = Field(default_factory=dict)
    replicate_group: str | None = None


class ResearchNote(Model):
    text: str = Field(min_length=1)
    references: list[EvidenceRef] = Field(default_factory=list)


class ResearchUnderstanding(Model):
    hypotheses: list[ResearchNote] = Field(default_factory=list)
    findings: list[ResearchNote] = Field(default_factory=list)
    counterexamples: list[ResearchNote] = Field(default_factory=list)
    rationale: list[ResearchNote] = Field(default_factory=list)
    open_questions: list[ResearchNote] = Field(default_factory=list)
    comparison_run_ids: list[str] = Field(default_factory=list)


class Rating(Model):
    level: float = Field(ge=0,le=1)
    reason: str = Field(min_length=1)


class Alternative(Model):
    id: str
    proposal: RunProposal
    design: ExperimentDesign
    predictions: dict[str,str] = Field(min_length=2)
    ratings: dict[Literal['D','R','U','C','N'],Rating]
    risks: list[str]
    equivalent_evidence: list[str] = Field(default_factory=list)
    score: float | None = None
    weights: dict[str,float] = Field(default_factory=dict)
    admissible: bool | None = None
    admission_notes: list[str] = Field(default_factory=list)


class ResearchDecision(Model):
    action: Literal['experiment', 'stop', 'clarify']
    rationale: str = Field(min_length=1)
    hypothesis: str = ''
    evidence: list[EvidenceRef] = Field(min_length=1)
    proposal: RunProposal | None = None
    questions: list[Clarification] = Field(default_factory=list, max_length=3)
    understanding: ResearchUnderstanding = Field(default_factory=ResearchUnderstanding)
    memory_candidates: list[ExperienceCard] = Field(default_factory=list, max_length=3)
    decision_id: str | None = None
    selected_candidate_id: str | None = None
    design: ExperimentDesign | None = None
    alternatives: list[Alternative] = Field(default_factory=list, max_length=4)

    def references(self):
        notes=[note for key in ('hypotheses','findings','counterexamples','rationale','open_questions') for note in getattr(self.understanding,key)]
        return [*self.evidence,*[ref for note in notes for ref in note.references]]

    @model_validator(mode='after')
    def action_payload(self):
        if self.action == 'experiment' and self.proposal is None:
            raise ValueError('An experiment decision requires a proposal')
        if self.action == 'clarify' and not self.questions:
            raise ValueError('A clarification decision requires questions')
        if self.action != 'experiment' and self.proposal is not None:
            raise ValueError('Only experiment decisions may propose a run')
        return self


def decision_schema(*, exploration=False):
    """A compact projection of the same validator; experience extraction is separate."""
    def compact(value):
        if isinstance(value,dict):return {k:compact(v) for k,v in value.items() if k not in {'title','description','default'}}
        if isinstance(value,list):return [compact(v) for v in value]
        return value
    schema=compact(ResearchDecision.model_json_schema())
    for key in ('memory_candidates','decision_id','selected_candidate_id'):
        schema['properties'].pop(key)
    definitions=schema.pop('$defs');needed=set()
    for key in ('score','weights','admissible','admission_notes'):
        definitions['Alternative']['properties'].pop(key)
    definitions['Alternative']['properties']['ratings'] = {
        'type':'object','properties':{key:{'$ref':'#/$defs/Rating'} for key in ('D','R','U','C','N')},
        'required':['D','R','U','C','N'],'additionalProperties':False}
    if exploration:
        alternatives={**schema['properties']['alternatives'],'minItems':2}
        schema['anyOf']=[
            {'properties':{'action':{'const':'experiment'},'alternatives':alternatives},'required':['proposal','design','alternatives']},
            {'properties':{'action':{'const':'stop'}}},
            {'properties':{'action':{'const':'clarify'}},'required':['questions']}]
    def visit(value):
        if isinstance(value,dict):
            ref=value.get('$ref','').removeprefix('#/$defs/')
            if ref in definitions and ref not in needed:needed.add(ref);visit(definitions[ref])
            for child in value.values():visit(child)
        elif isinstance(value,list):
            for child in value:visit(child)
    visit(schema);schema['$defs']={key:definitions[key] for key in definitions if key in needed}
    return schema
